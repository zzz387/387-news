"""Verify direct publisher links and official programme notices with the project client."""
from pathlib import Path
import concurrent.futures,json,re
from bs4 import BeautifulSoup
from urllib.parse import urlsplit,urljoin
from . import network
b=json.load(open('bibliography.json'))
groups={}
def schedule(u):
    if u and u.startswith('https://'):groups.setdefault(urlsplit(u).hostname,set()).add(u)
for i,k in enumerate(b['literature:OA']['publications']):
    if i not in (13,21,22,24,26,27,32,36,42,44,47,53,54,56,58,63,64,65,82,108,109,110,113,115):continue
    url=b['oa_identified'][k][0]
    schedule(b['identifier:'+url[16:]].get('primary'))
for u in ('https://www.iccf-27.org/','https://iccf26.org/','https://fpi.gov.ru/page154552536.html','https://www.rvc.ru/press-service/news/','https://www.technopark.ru/','https://www.rscf.ru/contests/','https://www.misis.ru/university/news/','https://www.rscf.ru/contests/velikhov/','https://sfedu.ru/','https://www.basis-foundation.ru/competition/','https://basis-foundation.ru/competition/','https://basis-foundation.ru/news/','https://www.rusnano.com/press-centre/news/','https://grant.nsu.ru/','https://nauka.gov.ru/','https://rosatom.ru/journalist/news/','https://www.nti2035.ru/','https://www.nauka2030.ru/'):
    schedule(u)
for u in b['extra:https://brillouinenergy.com/news']['links']:
    if '/2026/' in u:schedule(u)
def safe(s,n=140):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(s.split()))[:n]
network.MIME+=('application/pdf',)
def check(urls):
    c=network.Client()
    for u in sorted(urls):
        try:
            end,code,head,body=c.get(u)
            info={'status':code}
            if 'html' in head.get('content-type',''):
                doc=BeautifulSoup(body,'html.parser')
                info['title']=safe(doc.title.get_text()) if doc.title else ''
                if urlsplit(u).hostname.endswith('.ru'):
                    urls={}
                    for a in doc.select('a[href]'):
                        if not re.search('конкурс|грант|заявок|финансировани|прототип|итоги|победители|202[56]',a.get_text(),re.I):continue
                        try:loc=network.url(urljoin(end,a['href']))
                        except network.FetchError:continue
                        if '?' in loc or urlsplit(loc).hostname!=urlsplit(end).hostname:continue
                        urls[loc]=safe(a.get_text(' ',strip=True))
                    info['links']=urls
            b['direct:'+u]=info
        except Exception as e:
            b['direct:'+u]={'status':str(e) if isinstance(e,network.FetchError) else type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(check,groups.values()))
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
