from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
import subprocess
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError

from scripts.lenr import backfill, network, parse, radar_search

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def public(route):
    req=Request('https://387.su'+route,headers={'Accept':'application/json' if route.startswith('/api') else 'text/html',
                                              'Origin':'https://387.su'})
    try:
        res=build_opener(NoRedirect()).open(req,timeout=12)
    except HTTPError as exc:
        res=exc
    with res:
        data=res.read(2048)
        return dict(route=route,status=res.status,server=res.headers.get('Server'),
                    cloudflare=bool(res.headers.get('CF-Ray')),redirect=bool(res.headers.get('Location')),
                    cors=res.headers.get('Access-Control-Allow-Origin'),content=res.headers.get('Content-Type'))

def provider(job):
    name,url=job
    try:
        final,status,headers,body=network.Client(timeout=7,attempts=1).get(url)
        rows,_,kind=parse.parse(body,final,headers.get('content-type',''))
        try:
            raw=json.loads(body)
            shape=sorted(raw)[:15] if isinstance(raw,dict) else type(raw).__name__
            if isinstance(raw,dict):
                meta={k:v for k,v in raw.items() if isinstance(v,int)}
                if isinstance(raw.get('stats'),dict): meta.update(raw['stats'])
            else: meta={}
        except ValueError:
            shape,meta=[],{}
        print(json.dumps(dict(provider=name,status=status,format=kind,rows=len(rows),
             dated=sum(bool(x.get('date')) for x in rows),years=sorted({x['date'][:4] for x in rows if x.get('date')}),
             shape=shape,meta=meta),ensure_ascii=False),flush=True)
    except (OSError,ValueError,TypeError) as exc:
        print(json.dumps(dict(provider=name,result=str(exc)[:110] or type(exc).__name__)),flush=True)

for record in ('NS','CNAME','A','AAAA'):
    result=subprocess.run(['dig','+short','387.su',record],capture_output=True,text=True,timeout=8)
    print('DNS',record,result.stdout.split(),flush=True)
print('FLAGS', {k:os.getenv(k) for k in ('EDITOR_BRIDGE_CONFIGURED','EDITOR_SECRET_CONFIGURED','GEMINI_ENABLED','GEMINI_FREE_VERIFIED')})
with ThreadPoolExecutor(max_workers=8) as pool:
    for row in pool.map(public, ('/','/lenr/','/adm/','/status/','/api/lenr/health','/api/lenr/admin/session','/api/lenr/bridge')):
        print(json.dumps(row),flush=True)
today=datetime.now(timezone.utc).date().isoformat()
q=backfill.query
targets={
 'Crossref 2027': radar_search.endpoint('CROSS','"cold fusion"','2027-01-01',today,'*'),
 'Europe PMC 2027': radar_search.endpoint('EPMC','"lattice confinement fusion"','2027-01-01',today,'*'),
 'OpenAlex 2027': radar_search.endpoint('OA','"cold fusion"','2027-01-01',today,'*'),
 'NTRS': q('https://ntrs.nasa.gov/api/citations/search',q='lattice confinement fusion',**{'page.size':5,'page.from':0}),
 'OSTI': q('https://www.osti.gov/api/v1/records',q='"lattice confinement fusion"',rows=5),
 'HAL': q('https://api.archives-ouvertes.fr/search/',q='abstract_t:"low energy nuclear reactions"',rows=5),
 'arXiv': q('https://export.arxiv.org/api/query',search_query='all:"lattice confinement fusion"',max_results=5),
 'CiNii': q('https://cir.nii.ac.jp/opensearch/all',q='低エネルギー核反応',count=5,format='json'),
 'J-STAGE': q('https://api.jstage.jst.go.jp/searchapi/do',service=3,article='低エネルギー核反応',count=5),
}
with ThreadPoolExecutor(max_workers=8) as pool:
    list(pool.map(provider,targets.items()))
