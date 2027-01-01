"""Bounded public discovery by index date and via an independent news feed."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import parse_qsl, quote, urlsplit
from xml.etree.ElementTree import ParseError

from . import backfill, monitor, network, parse, radar, sources

CROSSREF = 'https://api.crossref.org/works'
EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
DATACITE = 'https://api.datacite.org/dois'
OPENALEX = 'https://api.openalex.org/works'
OPENAIRE = 'https://api.openaire.eu/search/publications'
OSTI = 'https://www.osti.gov/api/v1/records'
OSTI_TERMS = '"lattice confinement fusion"'
GDELT = 'https://api.gdeltproject.org/api/v2/doc/doc'
BING = 'https://www.bing.com/news/search'
REGIONAL_FEEDS = {
    'NEWS-YAHOO-JP': 'https://news.yahoo.co.jp/rss/topics/science.xml',
    'NEWS-SCIENCEDAILY': 'https://www.sciencedaily.com/rss/matter_energy/energy_and_resources.xml',
}
NEWS = {'RADAR-NEWS', 'NEWS-BING', *REGIONAL_FEEDS}
NETWORK_ERRORS = (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError,ParseError,
                  network.http.client.HTTPException)

ARCHIVE_START = date(2025, 1, 1)
ARCHIVE_END = date(2026, 12, 31)


def quoted(term):
    return ' AND '.join('"'+part+'"' for part in term.split('|'))


def tasks():
    groups = json.loads((monitor.REGISTRY.parent/'radar-terms.json').read_text())
    for group in groups:
        key = group['id']
        terms = [quoted(term) for _, term in group['terms']]
        for i, term in enumerate(terms, 1):
            yield f'crossref-{key}-{i}', 'CROSS', term
        yield 'europepmc-'+key, 'EPMC', ' OR '.join(f'({term})' if ' AND ' in term else term for term in terms)
        for provider in ('DC', 'OA', 'OPENAIRE', 'DOAJ'):
            for i, term in enumerate(terms, 1):
                yield f'{provider.lower()}-{key}-{i}', provider, term
    entities = json.loads((monitor.REGISTRY.parent/'entities.json').read_text())
    for entity in entities:
        name = entity['name']
        key = sha256(name.encode()).hexdigest()[:10]
        yield 'europepmc-entity-'+key, 'EPMC', f'TITLE_ABS:"{name}" AND ("cold fusion" OR "low energy nuclear reactions" OR "quantum hydrogen energy" OR "LENR")'
    for key, term in (('core', '"cold fusion"'), ('russian', '"холодный ядерный синтез"'),
                      ('lattice', '"lattice confinement fusion"'), ('japanese', '"低エネルギー核反応"'),
                      ('chinese', '"凝聚态核反应"')):
        yield 'bing-'+key, 'NEWS-BING', term
        # Google News search RSS is disallowed by the service's robots policy.
        if key in ('core', 'russian'):
            yield 'news-'+key, 'RADAR-NEWS', term

    for provider in REGIONAL_FEEDS:
        yield provider.lower(),provider,''
    yield 'osti-lattice-1', 'OSTI', OSTI_TERMS


def due_rounds(history, now, plans=None, *, historical=False):
    by_provider=defaultdict(list)
    for task in tasks() if plans is None else plans:
        name, provider, _ = task
        prior=history.get(name,{})
        last=prior.get('attempted_at')
        success = prior.get('result') in ('COMPLETE','PARTIAL','SPLIT')
        wait = (4 if name.startswith('fresh-') else 1) if success else min(168, 3 * 2**min(6, prior.get('failures',0)))
        if historical and prior.get('done'):
            continue
        revised = provider=='OPENAIRE' and prior.get('result')=='AttributeError' and not prior.get('attempted_radar3')
        revised |= provider=='OSTI' and prior.get('result')=='JSONDecodeError' and not prior.get('attempted_osti_json')
        if revised or not last or now-datetime.fromisoformat(last)>=timedelta(hours=wait):
            by_provider[provider].append(task)
    for lane in by_provider.values():
        lane.sort(key=lambda task:(
            not (task[1]=='OPENAIRE' and history.get(task[0],{}).get('result')=='AttributeError'
                 and not history[task[0]].get('attempted_radar3')),
            not task[0].startswith('fresh-'),
            history.get(task[0],{}).get('attempted_at','')))
        if historical:
            continued=[task for task in lane if history.get(task[0],{}).get('next_page')]
            other=[task for task in lane if not history.get(task[0],{}).get('next_page')]
            # Resume useful cursors first while reserving every third slot for other windows.
            lane[:] = [task for group in zip_longest(continued[::2],continued[1::2],other)
                       for task in group if task]
    ordered=sorted(by_provider.values(),key=lambda lane:history.get(lane[0][0],{}).get('attempted_at',''))
    for batch in zip_longest(*ordered):
        yield tuple(task for task in batch if task)


def due_tasks(history, now, plans=None, *, historical=False):
    for batch in due_rounds(history,now,plans,historical=historical):
        yield from batch


def openaire_envelope(payload):
    if not isinstance(payload.get('response'),dict):
        return False
    rows,total = parse.openaire.envelope(payload)
    return bool(total and total.isdigit() and (total=='0' or isinstance(rows,(list,dict)) and rows))


def index_rows(source, body, final, content_type):
    if source in NEWS - {'RADAR-NEWS'}:
        rows, _, method = parse.parse(body, final, content_type)
        if method not in ('RSS','ATOM') or not (rows or parse.empty_collection(body,method)):
            raise ValueError('EXPECTED_NEWS_FEED')
        for row in rows:
            loc = urlsplit(row['url'])
            if loc.hostname in ('www.bing.com','bing.com') and loc.path.startswith('/news/'):
                row['url'] = dict(parse_qsl(loc.query)).get('url','')
        return rows
    payload=json.loads(body)
    if source=='OSTI':
        if not isinstance(payload,list) or any(not isinstance(row,dict) or not str(row.get('osti_id','')).isdigit()
                                               for row in payload):
            raise ValueError('EXPECTED_OSTI_RECORDS')
        return parse.parse(body,final,content_type)[0]
    if not isinstance(payload,dict):
        raise ValueError('EXPECTED_INDEX_RESPONSE')
    if source=='RADAR-NEWS':
        articles=payload.get('articles')
        if not isinstance(articles,list):
            raise ValueError('EXPECTED_NEWS_ARTICLES')
        return [parse.record(item.get('title'),item.get('url'),None) for item in articles if isinstance(item,dict)]
    envelopes = {
        'CROSS': lambda p: isinstance(p.get('message'),dict) and isinstance(p['message'].get('items'),list),
        'EPMC': lambda p: isinstance(p.get('hitCount'),int) and isinstance(p.get('resultList'),dict)
                         and isinstance(p['resultList'].get('result',[]),list),
        'DC': lambda p: isinstance(p.get('data'),list) and isinstance(p.get('meta',{}).get('total'),int),
        'OA': lambda p: isinstance(p.get('results'),list) and isinstance(p.get('meta',{}).get('count'),int),
        'OPENAIRE': openaire_envelope,
        'DOAJ': lambda p: bool(parse.doaj.envelope(p)),
    }
    if not envelopes[source](payload):
        raise ValueError('EXPECTED_INDEX_ENVELOPE')
    rows,_,method=parse.parse(body,final,content_type)
    if method!='API':
        raise ValueError('EXPECTED_INDEX_RESPONSE')
    return rows


def endpoint(source, terms, left, right, cursor, *, historical=False):
    if source=='OSTI':
        # This route returns an unfiltered date range. Apply the requested dates to the parsed records.
        return backfill.query(OSTI,q=terms,rows=20)
    if source=='CROSS':
        dimension='pub' if historical else 'index'
        field='query.bibliographic' if historical or ' AND ' in terms else 'query.title'
        return backfill.query(CROSSREF,filter=f'from-{dimension}-date:{left},until-{dimension}-date:{right}',
                              rows=25,cursor=cursor,select='title,DOI,URL,published,abstract',
                              **{field:terms.replace(' OR ',' ').replace(' AND ',' ')})
    if source=='EPMC':
        dimension='FIRST_PDATE' if historical else 'FIRST_IDEX_DATE'
        return backfill.query(EPMC,query=f'({terms}) AND {dimension}:[{left} TO {right}]',
                              resultType='core',format='json',pageSize=25,cursorMark=cursor)
    if source=='DC':
        dimension='publicationYear' if historical else 'updated'
        window=f'{left[:4]} TO {right[:4]}' if historical else f'{left}T00:00:00Z TO {right}T23:59:59Z'
        return backfill.query(DATACITE,query=f'({terms}) AND {dimension}:[{window}]',
                              **{'page[size]':10,'page[cursor]':cursor})
    if source=='OA':
        dimension='publication_date'  # The unauthenticated API offers no updated-date filter.
        return backfill.query(OPENALEX,search=terms,filter=f'from_{dimension}:{left},to_{dimension}:{right}',
                              per_page=25,cursor=cursor,select='id,doi,title,publication_date,primary_location,abstract_inverted_index')
    if source=='OPENAIRE':
        return parse.openaire.window(backfill.query(OPENAIRE,keywords=terms.replace('"','').replace(' AND ',' '),
                                                     page=1),left,right)
    if source=='DOAJ':
        field = f'bibjson.year:[{left[:4]} TO {right[:4]}]' if historical else (
            f'last_updated:[{left}T00:00:00Z TO {right}T23:59:59Z]')
        search = quote(f'({terms}) AND {field}',safe='')
        return backfill.query('https://doaj.org/api/search/articles/'+search,page=1,pageSize=20)
    if source in REGIONAL_FEEDS:
        return REGIONAL_FEEDS[source]
    if source=='NEWS-BING':
        market = ('ja-JP' if '低エ' in terms else 'zh-CN' if '核反应' in terms
                  else 'ru-RU' if 'синтез' in terms else 'en-US')
        return backfill.query(BING,q=terms,format='rss',mkt=market,setlang=market.lower())
    return backfill.query(GDELT,query=terms,format='json',mode='ArtList',maxrecords=10,
                          sort='DateDesc',timespan='24h')


def review_tasks(now):
    today = now.date()
    sunday = today-timedelta(days=today.weekday()+1)
    previous = sunday-timedelta(days=7)
    for days in (7,30,90):
        if (days==30 and sunday.isocalendar().week%2) or (days==90 and sunday.month==previous.month):
            continue
        left=sunday-timedelta(days=days-1)
        for name,provider,terms in tasks():
            if name in ('crossref-lattice-1','europepmc-asia','oa-solid-1','openaire-lattice-1'):
                yield f'review-{days}-{name}:{left}:{sunday}',provider,terms
        yield (f'review-{days}-electrochemical:{left}:{sunday}','CROSS',
               '"condensed matter nuclear science" AND "calorimetry"')
        yield (f'review-{days}-deuterated-metals:{left}:{sunday}','EPMC',
               'TITLE_ABS:("deuterated palladium" OR "deuterated titanium") AND TITLE_ABS:("excess heat" OR "neutron emission")')
    if today >= date(2027,1,1):
        for name,provider,terms in tasks():
            if name in ('crossref-core-1','europepmc-core','openaire-core-1','doaj-core-1'):
                yield f'review-late-december-{name}:2026-12-01:2026-12-31',provider,terms
        yield ('review-radar4-rollover-electrochemical:2026-12-26:2027-01-01','CROSS',
               '"condensed matter nuclear science" AND "calorimetry"')
        yield ('review-radar4-rollover-deuterated-metals:2026-12-26:2027-01-01','EPMC',
               'TITLE_ABS:("deuterated palladium" OR "deuterated titanium") AND TITLE_ABS:("excess heat" OR "neutron emission")')


def archive_tasks(now):
    yield from review_tasks(now)
    end = min(now.date(), ARCHIVE_END)
    for name, provider, terms in tasks():
        if provider in NEWS:
            continue
        left = ARCHIVE_START
        while left <= end:
            if provider=='OSTI':
                yield f'{name}:{left}:{end}',provider,terms
                break
            months = 12 if provider in ('DC','DOAJ') else 3
            following=date(left.year+(left.month+months-1)//12,(left.month+months-1)%12+1,1)
            right=min(end,following-timedelta(days=1))
            yield f'{name}:{left}:{right}',provider,terms
            left=following


def window(prior, now, name, historical):
    if historical:
        _, left, right = name.rsplit(':',2)
        return left, right
    if name.startswith('fresh-'):
        return (now-timedelta(days=2)).date().isoformat(),now.date().isoformat()
    if prior.get('next_page') or prior.get('cursor'):
        return prior['left'], prior['right']
    watermark=datetime.fromisoformat(prior['through']) if prior.get('through') else now-timedelta(days=2)
    overlap = timedelta(days=30 if name.startswith('oa-') else 2)
    return (watermark-overlap).date().isoformat(),now.date().isoformat()


def archive_coverage(state, now):
    """Report all required windows, retaining dynamically split children and saved work."""
    history=state.get('radar',{}).get('history',{})
    planned={name:(provider,terms) for name,provider,terms in archive_tasks(now)}
    for name,row in history.items():
        planned.setdefault(name,(row.get('provider'),row.get('terms')))
        for child in row.get('children',()):
            planned.setdefault(child,(row.get('provider'),row.get('terms')))
    def covered(name, ancestors=()):
        if name in ancestors:
            return False
        row=history.get(name,{})
        if row.get('result')=='COMPLETE':
            return True
        children=row.get('children')
        return bool(children and all(covered(child,(*ancestors,name)) for child in children))
    for name,(provider,terms) in planned.items():
        row=history.get(name,{})
        _,left,right=name.rsplit(':',2)
        yield dict(row,name=name,provider=provider,terms=terms,left=left,right=right,
                   covered=covered(name),started=bool(row))


def fetch_rounds(data, now, plans, historical, client, deadline):
    """Fetch one page per provider in each round and apply results in order."""
    failures=defaultdict(int)
    stopped=set()
    with ThreadPoolExecutor(max_workers=8) as pool:
        for batch in due_rounds(data,now,plans,historical=historical):
            if time.monotonic()>=deadline:
                break
            requests=[]
            for name,source,terms in batch:
                if source in stopped:
                    continue
                prior=data.get(name,{})
                left,right=window(prior,now,name,historical)
                location=prior.get('next_page') or endpoint(source,terms,left,right,prior.get('cursor') or '*',
                                                             historical=historical)
                host=sources.host(location)
                if getattr(client,'cooldowns',{}).get(host,0)>time.monotonic():
                    stopped.add(source)
                    continue
                headers=network.accept_headers(location)
                arguments=(location,headers) if headers else (location,)
                requests.append((name,source,terms,left,right,location,pool.submit(client.get,*arguments)))
            for name,source,terms,left,right,location,job in requests:
                try:
                    response,error=job.result(),None
                    failures[source]=0
                except NETWORK_ERRORS as exc:
                    response,error=None,exc
                    failures[source]+=1
                    if failures[source]>=2 or str(exc).startswith(('HTTP_401','HTTP_429','ROBOTS_')):
                        stopped.add(source)
                yield name,source,terms,left,right,location,response,error


def scan(state, seconds, *, now=None, client=None, historical=False, plans=None, review=False):
    now=now or datetime.now(timezone.utc)
    today=now.date().isoformat()
    client=client or network.Client(timeout=6,attempts=1)
    client.restore_policy(state)
    data=state.setdefault('radar',{}).setdefault('history' if historical else 'search',{})
    known={key for item in state['items'].values() for key in monitor.keys(item) if not key.startswith('title:')}
    state.setdefault('metadata_queue',{})
    pending={key:uid for uid,row in state['metadata_queue'].items() for key in monitor.keys(row) if not key.startswith('title:')}
    channels=state.setdefault('discovered',[])
    subscribed={row['source_id'] for row in channels}
    domains={sources.host(row.get('url')):row['source_id'] for row in monitor.source_rows(monitor.registry())+channels if row.get('url')}
    deadline=time.monotonic()+seconds
    new=0
    run_counts=defaultdict(int)
    if historical and plans is None:
        plans = list(review_tasks(now) if review else archive_tasks(now))
        terms_by_name = {name:terms for name,_,terms in tasks()}
        terms_by_name.update((name.rsplit(':',2)[0],terms) for name,_,terms in review_tasks(now))
        for name, row in data.items():
            if name.startswith('review-') != review:
                continue
            task = name.rsplit(':',2)[0]
            term = row.get('terms') or terms_by_name.get(task)
            if row.get('children') and term:
                plans.extend((child,row['provider'],term) for child in row['children'])
            if not row.get('done') and term:
                plans.append((name,row['provider'],term))
        plans = dict.fromkeys(task for task in plans if task[0].startswith('review-') == review)
    if not historical and plans is None:
        plans = list(tasks())
        # A long traversal of an old window must not delay the first sight of new publications.
        plans.extend(('fresh-'+name,provider,terms) for name,provider,terms in list(plans)
                     if data.get(name,{}).get('next_page') and data[name]['right'] < today)
    if plans is not None:
        providers = state.setdefault('radar',{}).setdefault('provider_access',{})
        plans = [plan for plan in plans if providers.get(plan[1],{}).get('retry_after','')<=now.isoformat()]
    for name,source,terms,left,right,location,response,error in fetch_rounds(
            data,now,plans,historical,client,deadline):
        prior=data.get(name,{})
        data[name]={**prior,'attempted_at':now.isoformat(),'provider':source,'left':left,'right':right,
                    'terms':terms,'attempted_radar3':True}
        if source=='OSTI':
            data[name]['attempted_osti_json']=True
        try:
            if error:
                raise error
            final,_,headers,body=response
            records=index_rows(source,body,final,headers.get('content-type',''))
            if source in NEWS:
                following=[]
                complete=False  # These endpoints expose capped, rolling feeds.
            else:
                count=len(records)
                if source=='CROSS':
                    count=len(json.loads(body)['message']['items'])
                elif source=='EPMC':
                    count=len(json.loads(body)['resultList'].get('result',[]))
                elif source=='OSTI':
                    count=len(json.loads(body))
                following,complete=backfill.next_pages(location,final,headers,body,'API',count)
                if following and (following[0] == location or following[0] == final):
                    following,complete=[],False
            relevant,duplicates,unique=0,0,0
            for row in records:
                direct=sources.safe_url(row.get('url'))
                if not direct or not row.get('title') or not radar.category(row['title'],row['description'])[0]:
                    continue
                dated=row.get('date')
                if dated and not '2025'<=dated[:10]<=today:
                    continue
                if historical and (not dated or source!='OPENAIRE' and
                                   not (left[:len(dated[:10])] <= dated[:10] <= right[:len(dated[:10])])):
                    continue
                if historical and not name.startswith('review-') and dated[:10] > ARCHIVE_END.isoformat():
                    continue
                relevant+=1
                domain=sources.host(direct)
                if domain in ('news.google.com','google.com','www.bing.com','bing.com'):
                    continue
                if source in NEWS:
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
                if name.startswith('review-'):
                    row['discovery_review']=name
                if source not in NEWS:
                    row.update(discovery_endpoint=location,last_verified=today,
                               teaser_evidence_type='API_ABSTRACT',teaser_evidence_url=location)
                keys=[key for key in monitor.keys(row) if not key.startswith('title:')]
                if known.intersection(keys):
                    duplicates+=1
                    continue
                if not any(key in pending for key in keys):
                    new+=1
                    unique+=1
                monitor.queue_for_review(state,row,sha256(keys[0].encode()).hexdigest()[:24],pending,keys,today)
            outcome='COMPLETE' if complete else 'PARTIAL' if following or source in NEWS else 'PAGINATION_UNRESOLVED'
            if name.startswith('fresh-') and following:
                following=[]  # The regular search retains its independent cursor and completion proof.
            data[name].update(through=right if complete else prior.get('through'),
                              next_page=following[0] if following else None,cursor=None,
                              done=historical and complete,result=outcome,rows=len(records),
                              processed_rows=prior.get('processed_rows',0)+len(records),
                              last_success=now.isoformat(),failures=0,
                              pages=prior.get('pages',0)+1,relevant_rows=relevant,duplicate_rows=duplicates,
                              unique_rows=unique)
            if historical and not complete and left < right and source not in ('DC','DOAJ','OSTI') and (
                    not following or prior.get('processed_rows',0)>=225):
                first,last=date.fromisoformat(left),date.fromisoformat(right)
                middle=first+(last-first)//2
                task=name.rsplit(':',2)[0]
                data[name].update(done=True,result='SPLIT',children=[
                    f'{task}:{first}:{middle}', f'{task}:{middle+timedelta(days=1)}:{last}'])
                outcome='SPLIT'
            run_counts[f'{source}:{outcome}']+=1
        except NETWORK_ERRORS as error:
            result=str(error) if isinstance(error,network.FetchError) else str(error) if str(error).startswith('EXPECTED_') else type(error).__name__
            data[name].update(result=result,failures=prior.get('failures',0)+1)
            if result == 'HTTP_401':
                state.setdefault('radar',{}).setdefault('provider_access',{})[source] = {
                    'reason':result,'checked_at':now.isoformat(),
                    'retry_after':(now+timedelta(hours=6)).isoformat()}
            run_counts[f'{source}:{result}']+=1
    client.save_policy(state)
    return dict(new_candidates=new,requests=client.requests,queries=len(data),outcomes=dict(run_counts))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--seconds',type=int,default=80)
    parser.add_argument('--historical',action='store_true')
    parser.add_argument('--review',action='store_true',help='Run the bounded control search and late-index review')
    args=parser.parse_args()
    state=json.loads(args.state.read_text())
    print(json.dumps(scan(state,args.seconds,historical=args.historical or args.review,review=args.review)),flush=True)
    monitor.atomic(args.state,state)
