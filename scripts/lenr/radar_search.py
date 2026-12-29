"""Bounded public discovery by index date and via an independent news feed."""
import argparse
from collections import defaultdict
from itertools import zip_longest
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import parse_qsl, urlsplit

from . import backfill, monitor, network, parse, radar, sources

TERMS = (
    ('core','"low energy nuclear reactions" OR "cold fusion"'),
    ('lattice','"lattice confinement fusion" OR "condensed matter nuclear science"'),
    ('russian','"холодный ядерный синтез" OR "низкоэнергетические ядерные реакции"'),
    ('asia','"低エネルギー核反応" OR "凝聚态核反应"'),
    ('europe','"fusion froide" OR "kalte Fusion" OR "fusione fredda" OR "fusión fría"'),

)
CROSSREF='https://api.crossref.org/works'
EPMC='https://www.ebi.ac.uk/europepmc/webservices/rest/search'
NEWS='https://api.gdeltproject.org/api/v2/doc/doc'


def tasks():
    for key,terms in TERMS:
        for i,term in enumerate(terms.split(' OR '),1):
            yield f'crossref-{key}-{i}','CROSS',term
        yield 'europepmc-'+key,'EPMC',terms
    entities=json.loads((monitor.REGISTRY.parent/'entities.json').read_text())
    for entity in entities:
        name=entity['name']
        key=sha256(name.encode()).hexdigest()[:10]
        yield 'europepmc-entity-'+key,'EPMC',f'TITLE_ABS:"{name}" AND ("cold fusion" OR "low energy nuclear reactions" OR "quantum hydrogen energy" OR "LENR")'
    yield 'news-core','RADAR-NEWS',TERMS[0][1]
    yield 'news-russian','RADAR-NEWS',TERMS[2][1]


def due_tasks(history, now):
    by_provider=defaultdict(list)
    for task in tasks():
        name, provider, _ = task
        prior=history.get(name,{})
        last=prior.get('attempted_at')
        wait=1 if prior.get('result') in ('COMPLETE','PARTIAL') else 3
        if not last or now-datetime.fromisoformat(last)>=timedelta(hours=wait):
            by_provider[provider].append(task)
    for lane in by_provider.values():
        lane.sort(key=lambda task:history.get(task[0],{}).get('attempted_at',''))
    ordered=sorted(by_provider.values(),key=lambda lane:history.get(lane[0][0],{}).get('attempted_at',''))
    for batch in zip_longest(*ordered):
        yield from (task for task in batch if task)


def index_rows(source, body, final, content_type):
    payload=json.loads(body)
    if not isinstance(payload,dict):
        raise ValueError('EXPECTED_INDEX_RESPONSE')
    if source=='RADAR-NEWS':
        articles=payload.get('articles')
        if not isinstance(articles,list):
            raise ValueError('EXPECTED_NEWS_ARTICLES')
        return [parse.record(item.get('title'),item.get('url'),None) for item in articles if isinstance(item,dict)]
    if source=='CROSS':
        message=payload.get('message')
        if not isinstance(message,dict) or not isinstance(message.get('items'),list):
            raise ValueError('EXPECTED_CROSSREF_ITEMS')
    elif not isinstance(payload.get('hitCount'),int) or not isinstance(payload.get('resultList'),dict):
        raise ValueError('EXPECTED_EUROPE_PMC_RESULTS')
    rows,_,method=parse.parse(body,final,content_type)
    if method!='API':
        raise ValueError('EXPECTED_INDEX_RESPONSE')
    return rows


def endpoint(source, terms, left, right, cursor):
    if source=='CROSS':
        return backfill.query(CROSSREF,filter=f'from-index-date:{left},until-index-date:{right}',
                              rows=25,cursor=cursor,select='title,DOI,URL,published,abstract',
                              **{'query.title':terms.replace(' OR ',' ').replace(' AND ',' ')})
    if source=='EPMC':
        return backfill.query(EPMC,query=f'({terms}) AND FIRST_IDEX_DATE:[{left} TO {right}]',
                              resultType='core',format='json',pageSize=25,cursorMark=cursor)
    return backfill.query(NEWS,query='('+terms+')',format='json',mode='ArtList',maxrecords=30,
                          sort='DateDesc',timespan='72h')


def scan(state, seconds, *, now=None, client=None):
    now=now or datetime.now(timezone.utc)
    today=now.date().isoformat()
    client=client or network.Client()
    client.restore_policy(state)
    data=state.setdefault('radar',{}).setdefault('search',{})
    known={key for item in state['items'].values() for key in monitor.keys(item) if not key.startswith('title:')}
    state.setdefault('metadata_queue',{})
    pending={key:uid for uid,row in state['metadata_queue'].items() for key in monitor.keys(row) if not key.startswith('title:')}
    channels=state.setdefault('discovered',[])
    subscribed={row['source_id'] for row in channels}
    domains={sources.host(row.get('url')):row['source_id'] for row in monitor.source_rows(monitor.registry())+channels if row.get('url')}
    deadline=time.monotonic()+seconds
    new=0
    for name,source,terms in due_tasks(data,now):
        if time.monotonic()>=deadline:
            break
        prior=data.get(name,{})
        left=prior.get('left') if prior.get('cursor') else None
        if not left:
            watermark=datetime.fromisoformat(prior['through']) if prior.get('through') else now-timedelta(days=2)
            left=(watermark-timedelta(days=2)).date().isoformat()
        right=prior.get('right') if prior.get('cursor') else today
        location=endpoint(source,terms,left,right,prior.get('cursor') or '*')
        data[name]={**prior,'attempted_at':now.isoformat()}
        try:
            final,_,headers,body=client.get(location)
            records=index_rows(source,body,final,headers.get('content-type',''))
            if source=='RADAR-NEWS':
                following=[]
                complete=len(records)<30
            else:
                following,complete=backfill.next_pages(location,final,headers,body,'API',len(records))
            for row in records:
                direct=sources.safe_url(row.get('url'))
                if not direct or not radar.category(row['title'],row['description'])[0]:
                    continue
                dated=row.get('date')
                if dated and not '2025'<=dated[:10]<=today:
                    continue
                if source=='RADAR-NEWS':
                    domain=sources.host(direct)
                    sid=domains.get(domain) or 'DISC-'+sha256(domain.encode()).hexdigest()[:16]
                    if not domains.get(domain) and sid not in subscribed and len(channels)<500:
                        channels.append(dict(source_id=sid,name=domain,url='https://'+domain+'/',
                                             stage='QUALIFY',priority='P2',discovered=today,origin=direct))
                        subscribed.add(sid)
                        domains[domain]=sid
                    if domain not in domains:
                        continue
                else:
                    sid=source
                row.update(url=direct,source=sid,original_title=row['title'],detected=today,discovered_at=now.isoformat(),
                           origin='RADAR_DISCOVERY',historical=bool(dated and dated[:10]<(now-timedelta(days=14)).date().isoformat()),
                           discovery_method='INDEX',type='Научная публикация' if row.get('doi') else 'Публикация источника')
                if source!='RADAR-NEWS':
                    row.update(discovery_endpoint=location,last_verified=today,
                               teaser_evidence_type='API_ABSTRACT',teaser_evidence_url=location)
                keys=[key for key in monitor.keys(row) if not key.startswith('title:')]
                if known.intersection(keys):
                    continue
                if not any(key in pending for key in keys):
                    new+=1
                monitor.queue_for_review(state,row,sha256(keys[0].encode()).hexdigest()[:24],pending,keys,today)
            parameter='cursor' if source=='CROSS' else 'cursorMark'
            cursor=dict(parse_qsl(urlsplit(following[0]).query)).get(parameter) if following else None
            if complete:
                data[name].update(through=right,cursor=None)
            elif cursor:
                data[name].update(left=left,right=right,cursor=cursor)
            data[name].update(result='COMPLETE' if complete else 'PARTIAL',rows=len(records))
        except (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError) as error:
            data[name]['result']=str(error) if isinstance(error,network.FetchError) else str(error) if str(error).startswith('EXPECTED_') else type(error).__name__
    client.save_policy(state)
    return dict(new_candidates=new,requests=client.requests,queries=len(data))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--seconds',type=int,default=80)
    args=parser.parse_args()
    state=json.loads(args.state.read_text())
    print(json.dumps(scan(state,args.seconds)),flush=True)
    monitor.atomic(args.state,state)
