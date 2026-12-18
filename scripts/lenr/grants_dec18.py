from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from pathlib import Path
import json,re
from urllib.parse import urljoin,urlsplit
from . import network,parse,monitor
file=Path('grants-dec18.json')
data=json.loads(file.read_text())
registry=monitor.registry()
groups=[
 ['https://iccf26.org/','https://iccf26.org/program/'],
 ['https://blogde-jeanpaulbiberian.blogspot.com/feeds/posts/default?alt=rss','https://blogde-jeanpaulbiberian.blogspot.com/'],
 ['https://www.lenr.net/feed/','https://www.lenr.net/'],
 ['https://eth21.ru/','https://eth21.ru/feed/'],
 ['https://hepcm.tilda.ws/'],
 ['https://www.wec24.org/'],
 ['https://www.coldfusion-power.com/'],
 ['https://iccf20.net/'],
 ['https://ais2014.ru/'],
 ['https://www.vixri.ru/'],
 ['https://indico.cern.ch/'],
 ['https://mospace.umsystem.edu/'],
]
def clean(s,n=450):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}', '', ' '.join(s.split()))[:n]
def survey(urls):
    c=network.Client()
    out={}
    for u in urls:
        try:
            end,_,head,body=c.get(u)
            rows,children,kind=parse.parse(body,end,head.get('content-type',''),historical=True)
            selected=[]
            for row in rows:
                if not row.get('date') or not (row['date'].startswith(('2025','2026'))):continue
                try:loc=network.url(row['url'])
                except network.FetchError:continue
                selected.append(dict(url=loc,date=row['date'],title=clean(row['title']),rel=monitor.relevance(row,registry),
                               description=clean(row['description'])))
            doc=BeautifulSoup(body,'html.parser') if kind=='HTML' else None
            out[u]={'status':'READ','url':end,'method':kind,'dated':len(selected),
                    'sample':selected[:18],'title':clean(doc.title.get_text()) if doc and doc.title else '',
                    'archive_links':[loc for loc in children if urlsplit(loc).hostname==urlsplit(end).hostname][:12]}
        except Exception as e:
            out[u]={'status':str(e) if isinstance(e,network.FetchError) else type(e).__name__}
    return out
with ThreadPoolExecutor(4) as pool:
    data['reserve_verification']={u:v for report in pool.map(survey, groups) for u,v in report.items()}
file.write_text(json.dumps(data,ensure_ascii=False,indent=2))

