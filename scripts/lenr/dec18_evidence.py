from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from pathlib import Path
import json,re
from urllib.parse import urljoin,urlsplit
from . import network
b = {}
def clean(s, length=480):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}', '', ' '.join(s.split()))[:length]
def lookup(task):
    name, urls = task
    client=network.Client()
    for url in urls:
        result={}
        try:
            end,_,head,body=client.get(url)
            if 'json' in head.get('content-type','') and 'datacite' in end:
                r=json.loads(body)['data']['attributes']
                result=dict(title=r['titles'][0]['title'], authors=[clean(v['name']) for v in r['creators']],
                            dates=r.get('dates'),year=r.get('publicationYear'),source=r.get('publisher'),
                            description=[clean(BeautifulSoup(a['description'],'html.parser').get_text(' '),950) for a in r.get('descriptions',[]) if a['descriptionType']=='Abstract'],
                            url=r['url'], related=r.get('relatedIdentifiers'))
            elif 'json' in head.get('content-type','') and 'crossref' in end:
                r=json.loads(body)['message']
                result=dict(title=r.get('title'),author=[clean(v.get('given','')+' '+v.get('family','')) for v in r.get('author',[])],
                            date=r.get('published'),journal=r.get('container-title'),url=r.get('resource',{}).get('primary',{}).get('URL'),
                            description=clean(BeautifulSoup(r.get('abstract',''),'html.parser').get_text(' '),950))
            else:
                doc=BeautifulSoup(body,'html.parser')
                for t in doc.select('style,script,nav,header,footer,noscript,form'):t.decompose()
                result=dict(title=clean(doc.title.get_text()) if doc.title else '', excerpt=clean(doc.get_text(' ',strip=True),840))
                links={}
                for a in doc.select('a[href]'):
                    loc=urljoin(end,a['href'])
                    label=clean(a.get_text(' ',strip=True),135)
                    if urlsplit(loc).hostname==urlsplit(end).hostname and (re.search(r'грант|конкурс|202[56]|приём|заяв|результат',label,re.I) or '/news/' in loc and len(label)>22):
                        try:links[network.url(loc)]=label
                        except network.FetchError:continue
                result['links']=links
                result['facts']=[clean(e.get_text(' ',strip=True),280) for e in doc.select('p,li,td') if re.search(r'до \d|deadline|202[567]|заявител|заявки|грант|млн|поддерж',e.get_text(' ',strip=True),re.I)][:20]
        except Exception as exc:
            result={'error':str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__}
        b[url]=result
tasks=[
('data',['https://api.datacite.org/dois/'+d for d in ['10.5281/zenodo.18848251','10.5281/zenodo.24517391','10.17605/osf.io/jg3qw','10.5281/zenodo.22694916','10.5281/zenodo.25123632','10.5281/zenodo.19779039','10.5281/zenodo.22850333','10.5281/zenodo.15292781','10.5281/zenodo.17396246','10.7910/dvn/yqfzh2','10.7910/dvn/ssqsif']]),
('cross',['https://api.crossref.org/works/'+d for d in ['10.35895/jpsi.1.1.61-75.2025','10.48165/jntas.2025.13.1.7','10.47363/jpsos/2025(7)297','10.1109/wsc68292.2025.11338954']]),
('basis',['https://basis-foundation.ru/general-competitions/theorphysics/research-grants/','https://basis-foundation.ru/news/contests','https://basis-foundation.ru/news/itogi']),
('rsf',['https://rscf.ru/contests/?status=acceptance','https://rscf.ru/contests/velikhov/']),
('ru',['https://fpi.gov.ru/page154552536.html','https://asi.ru/','https://nti.fund/','https://i.moscow/','https://sk.ru/foundation/grants/']),
('patents',['https://www.uspto.gov/patents/search/patent-public-search','https://www.epo.org/en/searching-for-patents/technical/espacenet'])
]
with ThreadPoolExecutor(max_workers=5) as pool:list(pool.map(lookup,tasks))
Path('dec18-results.json').write_text(json.dumps(b,ensure_ascii=False,indent=2))

