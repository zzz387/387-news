"""Validate migrated RSS/API and legacy public source endpoints without publishing."""
from collections import defaultdict
import concurrent.futures
import json
from pathlib import Path
from urllib.parse import urlsplit
from . import network,parse,monitor,backfill

data=monitor.registry()
inputs=defaultdict(list)
coverage={}
prior=json.load(open('bibliography.json'))
active={'ISCMNS','NEWS','JCF','ENG8','FP','CANR','OA','CHME','ANT','NET','RB6X3','IWA','JCMNS','CP','RSF','SEPLM','LSU','IKAR','LF','SFS','HYL','BE','ECW','NTRS','DC'}
for row in backfill.initial_sources(data):
    sid=row['source_id']
    if row['stage'] not in monitor.DUE:continue
    original=row.get('endpoint') or row.get('url')
    if sid in active:
        candidates=backfill.historical_endpoints(row,backfill.START,backfill.date.today())
        if sid=='RSF':candidates=['https://rscf.ru/news/found/']
        elif sid not in ('SEPLM','LSU','IKAR','LF','BE','HYL','ECW'):candidates=candidates[:1]
    elif original.startswith('http://'):
        candidates=['https://'+original[7:],original]
    elif original not in prior:
        candidates=[original]
    else:continue
    inputs[urlsplit(original).hostname].append((sid,candidates))
def check(group):
    client=network.Client()
    for sid,addresses in group:
        result={'errors':[]}
        coverage[sid]=result
        for address in addresses:
            try:
                end,_,headers,body=client.get(address,allow_http=address.startswith('http://'))
                rows,children,method=parse.parse(body,end,headers.get('content-type',''),historical=True)
                result.update(method=method,status='READ',years={})
                for year in ['2025','2026']:
                    dated=[x for x in rows if x.get('date','') and x['date'].startswith(year) and x.get('url') and x.get('title')]
                    matching=[x for x in dated if monitor.relevance(x,data,sid)]
                    result['years'][year]={'seen':len(dated),'relevant':len(matching)}
                if rows or address.startswith('https://') and sid not in active:break
            except Exception as exc:
                result['errors'].append(str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(8) as pool:list(pool.map(check,inputs.values()))
prior['survey']=coverage
Path('bibliography.json').write_text(json.dumps(prior,ensure_ascii=False))
