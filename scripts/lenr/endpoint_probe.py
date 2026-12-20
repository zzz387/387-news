from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
from urllib.parse import urlsplit
from . import monitor,network,parse
data=monitor.registry()
channels={
 'NAT':'https://api.crossref.org/journals/0028-0836/works?rows=35&select=title,DOI,URL,published,abstract&query.title=lattice+confinement+fusion',
 'NC':'https://api.crossref.org/journals/2041-1723/works?rows=35&select=title,DOI,URL,published,abstract&query.title=low+energy+nuclear+reactions',
 'JCMNS':'https://api.crossref.org/journals/2227-3123/works?rows=50&select=title,DOI,URL,published,abstract',
 'CROSS':'https://api.crossref.org/works?rows=35&select=title,DOI,URL,published,abstract&query.title=lattice+confinement+fusion',
 'NTRS':'https://ntrs.nasa.gov/api/citations/search?q=lattice%20confinement%20fusion&page.size=8',
 'JMT':'https://jcfrs.org/wp-json/wp/v2/posts?search=proceedings&per_page=15&_fields=date,link,title,excerpt',
 'SFS':'https://www.sfsnmc.org/index.php?rest_route=/wp/v2/posts&per_page=20&_fields=date,link,title,excerpt',
 'CP':'https://www.cleanplanet.co.jp/en/news/',
 'BE':'https://brillouinenergy.com/news',
 'AST':'https://www.astralsystems.com/news-and-media',
 'CHME':'https://cleanhme.eu/index.php?rest_route=/wp/v2/posts&per_page=20&_fields=date,link,title,excerpt',
 'FUND-BASIS':'https://basis-foundation.ru/news/contests',
 'FUND-ASI':'https://asi.ru/feeds/news.xml',
 'FUND-ROSATOM':'https://rosatom.ru/journalist/news/',
 'FUND-FPI':'https://fpi.gov.ru/page154552536.html',
 'FUND-NTI':'https://nti.fund/about/news/',
 'FUND-MOS':'https://i.moscow/pilot/grant',
}
groups=defaultdict(list)
for sid,loc in channels.items():groups[urlsplit(loc).hostname.removeprefix('www.')].append((sid,loc))
def inspect(group):
    c=network.Client()
    out={}
    for sid,loc in group:
        try:
            end,status,headers,body=c.get(loc)
            rows,children,kind=parse.parse(body,end,headers.get('content-type',''))
            valid=[r for r in rows if r.get('title') and r.get('date') and r.get('url')]
            selected=[]
            for row in valid:
                try:row['url']=network.url(row['url'])
                except network.FetchError:continue
                if monitor.relevance(row,data,sid):
                    selected.append({k:row[k] for k in ('title','url','date','description','doi') if k in row})
            out[sid]=dict(endpoint=loc,final=end,http=status,method=kind,valid=len(valid),sample=selected[:15])
        except Exception as exc:
            out[sid]=dict(endpoint=loc,error=str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__)
    return out
with ThreadPoolExecutor(5) as pool:
    result={k:v for group in pool.map(inspect,groups.values()) for k,v in group.items()}
Path('endpoint-proof.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))

