from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from pathlib import Path
import json,re
from urllib.parse import urljoin,urlsplit
from . import network
CANDIDATES={
 'basis-foundation.ru':['https://basis-foundation.ru/news/contests','https://basis-foundation.ru/general-competitions/theorphysics/research-grants/application','https://basis-foundation.ru/news/itogi'],
 'www.rscf.ru':['https://www.rscf.ru/contests/?status=acceptance','https://www.rscf.ru/contests/velikhov/','https://www.rscf.ru/contests/'],
 'nti.fund':['https://nti.fund/about/news/','https://nti.fund/'],
 'fpi.gov.ru':['https://fpi.gov.ru/page154552536.html'],
 'asi.ru':['https://asi.ru/','https://asi.ru/news/207819/'],
 'solidstatefusion.org':['https://solidstatefusion.org/grants/'],
}
expected=re.compile(r'заяв|202[567]|грант|открыт|физик|соревнован|материал|funding|proposal|solicitation|deadline',re.I)
def clean(s, length=360):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}', '', ' '.join(s.split()))[:length]
def run(host):
    client=network.Client()
    results={}
    q=list(CANDIDATES[host])
    visited=set()
    while q and len(visited)<18:
        u=q.pop(0)
        if u in visited:continue
        visited.add(u)
        try:
            end,_,_,body=client.get(u)
            doc=BeautifulSoup(body,'html.parser')
            for n in doc.select('style,script,nav,header,footer,noscript,form'):n.decompose()
            paragraphs=[clean(x.get_text(' ',strip=True)) for x in doc.select('h1,h2,h3,p,td,li,time,article') if expected.search(x.get_text(' ',strip=True))][:32]
            links={}
            for a in doc.select('a[href]'):
                try:loc=network.url(urljoin(end,a['href']))
                except network.FetchError:continue
                if urlsplit(loc).hostname!=urlsplit(end).hostname:continue
                title=clean(a.get_text(' ',strip=True),170)
                parent=clean(a.parent.get_text(' ',strip=True),350)
                if expected.search(title) or expected.search(parent):
                    links[loc]=[title,parent]
                    if (host=='basis-foundation.ru' and re.search(r'/news/[^/]+/|^https://basis-foundation.ru/news/[^/]+\d',loc)
                            and re.search('физик|теор',parent,re.I) and not re.search('faq|application|math',loc)):
                        q.append(loc)
            results[u]={'status':'READ','title':clean(doc.title.get_text()) if doc.title else '',
                        'facts':list(dict.fromkeys(paragraphs)), 'links':dict(list(links.items())[:65])}
        except Exception as exc:
            results[u]={'status':str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__}
    return results
with ThreadPoolExecutor(4) as pool:
    results={url:r for batch in pool.map(run,CANDIDATES) for url,r in batch.items()}
Path('grants-dec18.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))

