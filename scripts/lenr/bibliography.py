"""Read dated abstracts of scientific records, following explicit API pagination."""
from pathlib import Path
import concurrent.futures
import json,re,time
from . import monitor,backfill,network,parse
from urllib.parse import urlsplit
b=json.load(open('bibliography.json'))
data=monitor.registry()
def lookup(source):
    sid=source['source_id']
    client=network.Client()
    seen=set()
    entries={}
    errors=[]
    stop=time.monotonic()+500
    for year in (2025,2026):
        queries=backfill.historical_endpoints(source,backfill.date(year,1,1),min(backfill.date(year,12,31),backfill.date.today()))
        while queries and time.monotonic()<stop:
            loc=queries.pop(0)
            if loc in seen:continue
            seen.add(loc)
            try:
                end,_,head,body=client.get(loc)
                rows,_,kind=parse.parse(body,end,head.get('content-type',''),historical=True)
                links,complete=backfill.next_pages(loc,end,head,body,kind,len(rows))
                queries.extend(links)
                for r in rows:
                    if not r.get('date') or r['date'][:4]!=str(year) or not r.get('title') or not r['description']:continue
                    if not monitor.relevance(r,data,sid):continue
                    def safe(v):return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','',v)
                    url=network.url(r['url'])
                    entries[url]=[r['date'],safe(r['title'])[:200],safe(r['description'])[:410]]
            except Exception as exc:
                errors.append(str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__)
    b['literature:'+sid]={'publications':entries,'pages':len(seen),'errors':errors}
with concurrent.futures.ThreadPoolExecutor(3) as pool:
    list(pool.map(lookup,[s for s in data['sources'] if s['source_id'] in ('OA','DC','NTRS')]))
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
