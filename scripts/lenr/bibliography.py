"""Verify competition deadlines, journal permalinks and newsletter sections."""
import json,re,concurrent.futures
from pathlib import Path
from bs4 import BeautifulSoup
from . import network
b=json.load(open('bibliography.json'))
def clean(s,n=180):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(s.split()))[:n]
def survey(task):
    client=network.Client()
    if task=='rscf':
        rs=[(u,r) for u,r in b.items() if 'title' in r]
        for i in [1,10,11,12,13,14,18,21,24,30,32,33,39,47,50,51,55,59,61,62,65,67,68,73,79,81,82,97,98,118,129,130,133]:
            u,r=rs[i]
            try:
                end,_,_,body=client.get(u)
                soup=BeautifulSoup(body,'html.parser')
                paragraphs=[clean(a.get_text(' ',strip=True),520) for a in soup.select('p,li') if re.search(r'до \d|заявк|заявок|проектов|софинанс|научных организаций|некоммерческ|представля|коллектив|финансировани|победител',a.get_text(),re.I)]
                r['facts']=list(dict.fromkeys([s for s in paragraphs if len(s)>68]))[:10]
            except Exception:continue
    elif task=='journal':
        papers=next(r['entries'] for r in b.values() if r.get('sid')=='JOURNAL')
        for d,u,t,e in papers:
            loc='https://jcmns.org/article/'+u.split('.')[-1]
            try:
                end,_,_,body=client.get(loc)
                soup=BeautifulSoup(body,'html.parser')
                doi=soup.select_one('meta[name=citation_doi]')
                title=soup.select_one('meta[name=citation_title]')
                if (doi and doi.get('content','').lower()==u[16:].lower()) or (title and title.get('content','')[:30]==t[:30]):
                    b[u[16:]]['link']=end
            except Exception:continue
    elif task=='news':
        u='https://lenr-news.com/wp-json/wp/v2/posts?after=2025-01-01T00:00:00&per_page=50&_fields=date,link,title,content'
        end,_,_,body=client.get(u)
        for r in json.loads(body):
            soup=BeautifulSoup(r['content']['rendered'],'html.parser')
            links=[clean(a.get_text(' ',strip=True),120) for a in soup.select('h2,h3,h4,b,strong,a') if len(clean(a.get_text()))>20]
            b['summary:'+r['link']]={'headings':list(dict.fromkeys(links))[:12],'excerpt':clean(soup.get_text(' ',strip=True),370)}
    elif task=='current':
        u='https://www.rscf.ru/contests/?status=acceptance'
        end,_,_,body=client.get(u)
        soup=BeautifulSoup(body,'html.parser')
        b['active_rsf']={'items':[clean(a.get_text(' ',strip=True),350) for a in soup.select('div') if 160<len(clean(a.get_text(' ',strip=True),800))<650 and 'до ' in a.get_text() and '202' in a.get_text()][:12]}
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    jobs=[pool.submit(survey,task) for task in ('rscf','current','journal','news')]
    for job in jobs:
        if job.exception():print(type(job.exception()).__name__)
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
