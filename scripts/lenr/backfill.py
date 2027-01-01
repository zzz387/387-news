"""Resumable archive traversal. Collection and deduplication never call models."""
import argparse
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from . import monitor as mon, network, parse, sources as directory

START = date(2025, 1, 1)
END = date(2026, 12, 31)
MOSCOW = ZoneInfo('Europe/Moscow')


def query(loc, **updates):
    p = urlsplit(loc)
    params = dict(parse_qsl(p.query))
    params.update(updates)
    return urlunsplit(p._replace(query=urlencode(params)))


def initial_sources(registry):
    primary = mon.source_rows(registry)
    hosts = {directory.host(row.get('url')) for row in primary}
    return primary + [
        dict(source_id='RESERVE:'+r['host_group'], name=r['host_group'], url=r.get('url'),
             endpoint=r.get('example_url'), stage='REFERENCE_ONLY')
        for r in registry['reference_hosts'] if directory.host(r.get('url')) not in hosts
    ]


def historical_endpoints(source, start, end):
    sid = source['source_id']
    if source.get('stage') in ('OUT_OF_SCOPE','MANUAL','REFERENCE_ONLY'):
        return []
    if sid=='JCMNS':
        return [query('https://api.crossref.org/journals/2227-3123/works',rows=50,cursor='*',
                      select='title,DOI,author,published,abstract',filter=f'from-pub-date:{start},until-pub-date:{end}')]
    if sid=='OA':
        return [query('https://api.openalex.org/works',filter=f'from_publication_date:{start},to_publication_date:{end},title.search:{term}',
                      per_page=50,cursor='*') for term in ('LENR','cold fusion','lattice confinement fusion','low energy nuclear reactions')]
    if sid=='DC':
        return [query('https://api.datacite.org/dois',query=f'titles.title:("{term}") AND publicationYear:{start.year}',
                      **{'page[size]':50,'page[cursor]':'1'}) for term in ('LENR','cold fusion','low energy nuclear reactions')]
    if sid=='NTRS':
        return [query('https://ntrs.nasa.gov/api/citations/search',q=term,**{'page.size':50,'page.from':0})
                for term in ('lattice confinement fusion','low energy nuclear reactions')]
    if sid == 'CROSS':
        return [query('https://api.crossref.org/works', rows=50, cursor='*',
                      select='title,DOI,author,published,abstract',**{'query.title':'"'+term+'"'}, filter=f'from-pub-date:{start},until-pub-date:{end}')
                for term in ('cold fusion','low energy nuclear reactions','lattice confinement fusion','condensed matter nuclear science')]
    endpoints = []
    if sid in ('ENG8','NEWS','ISCMNS','JCF','SFS','ECW','BE'):
        endpoints.append(query(urljoin(source['url'],'/wp-json/wp/v2/posts'),after=str(start)+'T00:00:00',
                               before=str(end)+'T23:59:59',per_page=50,page=1,_fields='date,link,title,excerpt'))
    if sid in ('RSF','FUND-RSF'):
        endpoints.append('https://rscf.ru/news/found/')

    for field in ('api_url','archive_url','funding_endpoint','sitemap_url','endpoint','monitor_url','fallback_url','news_url','rss_url','url'):
        original = source.get(field)
        if not original:
            continue
        try:
            if original.startswith('http://'):
                loc=network.url(original,allow_http=True)
                secure='https://'+loc[7:]
                if secure not in endpoints:
                    endpoints.append(secure)
            else:
                loc = mon.channel_url(original,str(start),str(end))
            if parse.is_europe_pmc(original):
                loc = parse.europe_pmc_query(original,start,end)
            if urlsplit(loc).hostname == 'api.crossref.org':
                loc = query(loc,cursor='*')
            elif '/wp-json/wp/v2/posts' in loc or 'rest_route=' in loc:
                loc = query(loc,before=str(end)+'T23:59:59',per_page=50,page=1)
        except network.FetchError:
            continue
        if loc not in endpoints:
            endpoints.append(loc)
    return endpoints


def next_pages(loc,end,headers,body,method,count):
    host = urlsplit(end).hostname
    nxt = re.search(r'<([^>]+)>\s*;\s*rel="?next"?',headers.get('link',''))
    if nxt:
        candidate = urljoin(end,nxt[1])
        if urlsplit(candidate).hostname == host:
            return [candidate], False
    if method=='API' and host==parse.doaj.HOST:
        payload = json.loads(body)
        rows,total = parse.doaj.envelope(payload)
        params = dict(parse_qsl(urlsplit(loc).query))
        page = int(params.get('page',1))
        size = int(params.get('pageSize',20))
        if (page-1)*size+len(rows)>=total:
            return [],True
        if len(rows)==size and page*size<total:
            return [query(loc,page=page+1)],False
        return [],False
    if method=='API' and host in ('www.osti.gov','osti.gov') and urlsplit(end).path=='/api/v1/records':
        total=headers.get('x-total-count','')
        params=dict(parse_qsl(urlsplit(loc).query))
        page=int(params.get('page',1))
        size=int(params.get('rows',20))
        return [],total.isdecimal() and (page-1)*size+count>=int(total)
    if method=='API' and host==parse.openaire.HOST:
        _,total = parse.openaire.envelope(json.loads(body))
        page = int(dict(parse_qsl(urlsplit(loc).query)).get('page',1))
        size = int(dict(parse_qsl(urlsplit(loc).query)).get('size',10))
        if total and total.isdigit():
            return ([query(loc,page=page+1)],False) if page*size<int(total) else ([],True)
        return [],False
    if method=='API' and parse.is_europe_pmc(end):
        obj = json.loads(body)
        cursor = obj.get('nextCursorMark')
        current = dict(parse_qsl(urlsplit(loc).query)).get('cursorMark')
        total=obj.get('hitCount')
        if isinstance(total,int) and (total==0 or current=='*' and count==total):
            return [],True
        if count and isinstance(cursor,str) and cursor and cursor!=current:
            return [query(loc,cursorMark=cursor)],False
        return [],isinstance(total,int) and (count==0 and current not in ('*',None) or cursor==current and bool(cursor))
    if method=='API' and host in ('api.openalex.org','api.datacite.org','ntrs.nasa.gov'):
        obj=json.loads(body)
        vals=dict(parse_qsl(urlsplit(loc).query))
        if host=='api.openalex.org':
            cursor=obj.get('meta',{}).get('next_cursor')
            if cursor and cursor!=vals.get('cursor'):
                return [query(loc,cursor=cursor)],False
            return [],not cursor and 'meta' in obj
        if host=='api.datacite.org':
            nxt=obj.get('links',{}).get('next')
            if nxt and urlsplit(nxt).hostname==host:
                return [nxt],False
            return [],not nxt and 'links' in obj
        offset=int(vals.get('page.from',0))
        total=obj.get('stats',{}).get('total')
        if count and isinstance(total,int) and offset+count<total:
            return [query(loc,**{'page.from':offset+count})],False
        return [],isinstance(total,int) and offset+count>=total
    if host=='api.crossref.org' and method=='API':
        message = json.loads(body).get('message',{})
        cursor = message.get('next-cursor')
        vals = dict(parse_qsl(urlsplit(loc).query))
        full = count==int(vals.get('rows',50))
        if full and cursor and cursor!=vals.get('cursor'):
            return [query(loc,cursor=cursor)], False
        return [],not full
    if method=='API' and headers.get('x-wp-totalpages','').isdigit():
        total = int(headers['x-wp-totalpages'])
        current = int(dict(parse_qsl(urlsplit(loc).query)).get('page',1))
        return ([query(loc,page=current+1)],False) if current<total else ([],True)
    if method=='HTML':
        doc=parse.Document()
        doc.feed(body.decode('utf-8','replace'))
        if host in ('rscf.ru','www.rscf.ru') and urlsplit(end).path=='/news/found/':
            current=int(dict(parse_qsl(urlsplit(end).query)).get('PAGEN_2',1))
            doc.next=next((v for v in doc.links if 'PAGEN_2='+str(current+1) in v and
                           dict(parse_qsl(urlsplit(v).query)).get('PAGEN_2')==str(current+1)),None)
        if doc.next:
            candidate=urljoin(end,doc.next)
            if urlsplit(candidate).hostname==host:
                return [candidate],False
    return [],False


def process(item, source, data, state, aliases, pending_aliases, report, today):
    try:
        item['url'] = network.url(item['url'],allow_http=item.get('verified_http') is True)
    except network.FetchError:
        return
    doi = str(item.get('doi') or '').strip().casefold().removeprefix('https://doi.org/')
    if mon.DOI.fullmatch(doi):
        try:
            item['url'] = network.url('https://doi.org/'+doi)
        except network.FetchError:
            return
    if not item.get('title'):
        return
    level = mon.relevance(item,data,source['source_id'])
    grant = mon.grant_candidate(item,source)
    investment=bool(item.get('funding_kind'))
    if not level and not grant and not investment:
        report['excluded'] += 1
        return
    report['relevant'] += 1
    tags = [label for label,pat in mon.TAGS.items() if re.search(pat,item['title']+' '+item['description'],re.I)]
    if grant or investment:
        tags = sorted(set(tags+['Финансирование']))
    keys=mon.keys(item)
    existing=next((aliases[k] for k in keys if k in aliases),None)
    if existing:
        report['duplicates'] += 1
        saved=state['items'][existing]
        saved['discovery_sources'] = sorted(set(saved.get('discovery_sources', [])) | {
            source['source_id'], saved.get('discovery_source') or saved['source']})
        if saved['url']!=item['url'] and 'alternatives' not in saved.get('editor_locks',()):
            saved['alternatives']=sorted(set(saved.get('alternatives',[])+[item['url']]))
        for key in keys:
            aliases[key]=existing
        return
    # Feed excerpts and abstracts are evidence. The title alone never becomes an annotation.
    identifier=hashlib.sha256(keys[0].encode()).hexdigest()[:24]
    kind = (item['funding_kind'] if investment else 'Грантовый конкурс' if grant else 'Патент' if 'Патенты' in tags else
            'Конференционный материал' if 'Конференции и семинары' in tags else
            'Научная публикация' if doi else 'Публикация источника')
    item.update(source=source['source_id'],country=source.get('country_code'),language=source.get('languages'),
                detected=today,discovery_source=source['source_id'],
                funding_scope=('LENR' if level in ('A','B') else 'RELATED') if grant else None,
                relevance=level or 'C',tags=tags,type=kind,grant=grant,historical=True,origin='RETROSPECTIVE')
    if any(key in pending_aliases for key in keys):
        report['duplicates'] += 1
    else:
        report['pending'] = report.get('pending',0)+1
    mon.queue_for_review(state,item,identifier,pending_aliases,keys,today)


def financing_record(item, url, data, body):
    """Match an issuer release against the separately curated funding register."""
    for entry in data['funding']:
        if entry.get('evidence_url')!=url or entry.get('type')!='Частный раунд':
            continue
        actor=entry['actor']
        if item['date'][:10]!=entry['date'] or actor.casefold() not in body.decode('utf-8','replace').casefold():
            continue
        amount=entry.get('amount')
        currency=entry.get('currency')
        names={'JPY':'японских иен','USD':'долларов США'}
        if currency not in names or not isinstance(amount,int):
            continue
        # The registry is evidence for the stated amount; preserve attribution.
        label=format(amount,',').replace(',',' ')
        item.update(original_title=item['title'],
                    title=f"{actor} объявила о частном раунде финансирования",
                    description=f"По сообщению {actor}, компания объявила о частном раунде финансирования на {label} {names[currency]}.",
                    funding_kind='Частный раунд',amount=amount,currency=currency,
                    annotation='RUSSIAN_ATTRIBUTED',ano='не применимо')
        return True
    return False


def reconcile_job(job, report, source):
    stage=source.get('stage')
    if stage in ('MANUAL','REFERENCE_ONLY','OUT_OF_SCOPE'):
        status='out_of_scope' if stage=='OUT_OF_SCOPE' else 'individual_review'
        job['reason']=stage
    elif job['queue']:
        status='retry' if job.get('retry') else 'pending'
    elif report.get('valid_pages') or report.get('seen'):
        status='partial'
        if report.get('endpoint_exhausted') and not report.get('errors') and source['source_id']=='JCMNS':
            status='complete'
    elif report.get('errors'):
        status='unavailable'
    else:
        status='individual_review'
        job['reason']='NO_DATED_RECORDS' if report.get('pages') else 'NO_VERIFIED_CHANNEL'
    job['status']=status
    job['finished']=status not in ('pending','retry')
    report['status']=status
    if job.get('reason'):
        report['reason']=job['reason']


def job_report(batch, job, default):
    if job['left']==job['year']+'-01-01' and job['right'] in (batch.get('default_end'),job['year']+'-12-31'):
        return batch['coverage'].setdefault(job['year'],{}).setdefault(job['source'],default)
    if 'default_end' not in batch:  # Older explicit, per-source runs use the annual display.
        return batch['coverage'].setdefault(job['year'],{}).setdefault(job['source'],default)
    return job.setdefault('report',default)


def reconcile(batch, ids, recovered=None):
    for job in batch['jobs'].values():
        sid=job['source']
        if sid not in ids:
            if sid in directory.publisher_registry()[1]:
                job.update(status='superseded',finished=True,reason='SOURCE_ID_MERGED')
            continue
        source=ids[sid]
        recipe = (recovered or {}).get(sid)
        if recipe:
            endpoint = mon.channel_url(recipe['endpoint'],job['left'],job['right'])
            if urlsplit(endpoint).hostname=='api.crossref.org':
                endpoint = query(endpoint,cursor='*')
            previous = job.get('recovered_endpoint')
            if endpoint!=previous:
                job['recovered_endpoint'] = endpoint
                if endpoint not in job['seen_urls']:
                    job['queue'] = list(dict.fromkeys([endpoint,*job['queue']]))
                    job.pop('finished',None)
                    job.pop('retry',None)
        if not job.get('finished') and not job['queue'] and not job['seen_urls'] and sid!='XLSX':
            job['queue']=historical_endpoints(source,date.fromisoformat(job['left']),date.fromisoformat(job['right']))
        report=job_report(batch,job,{})
        reconcile_job(job,report,source)


def archive_windows(batch, today):
    """Keep the original windows and append closed intervals for missing dates."""
    end = min(today, END)
    anchor = date.fromisoformat(batch.setdefault('default_end', str(end)))
    windows = [(max(START, date(year, 1, 1)), min(anchor,end,date(year, 12, 31)), False)
               for year in range(START.year, min(anchor,end).year+1)]
    tail = batch.setdefault('additional_windows', [])
    covered = date.fromisoformat(tail[-1][1]) if tail else anchor
    if covered < end:
        tail.append([(covered+timedelta(days=1)).isoformat(),end.isoformat()])
    windows.extend((date.fromisoformat(left),date.fromisoformat(right),True) for left,right in tail)
    if today >= date(2027,1,8):
        windows.append((date(2026,12,1), END, True))
    return list(dict.fromkeys(windows))


def backfill(path,start,end,*,client=None,budget_seconds=180,group=None,rolling=False):
    today_date = datetime.now(MOSCOW).date()
    if not start<=end or end>min(today_date,END):
        raise ValueError('INVALID_ARCHIVE_PERIOD')
    data=mon.registry()
    state=json.loads(path.read_text()) if path.exists() else {'sources':{},'channels':{},'items':{},'cycles':[]}
    directory.canonicalize(state,directory.publisher_registry()[1])
    from .source_recovery import effective, scope
    from .fast_audit import SUCCESS
    known_routes = {sid:route['primary_route'] for sid,route in effective(state).items()
                    if route.get('current_status') in SUCCESS and route.get('primary_route',{}).get('endpoint')}
    recovered = {sid:route for sid,route in known_routes.items() if route.get('scope')}
    sources=initial_sources(data)+state.get('discovered',[])
    sources=[{**row,'stage':'QUALIFY'} if row['source_id'] in recovered and row.get('stage')=='MANUAL'
             else row for row in sources]
    eligible_ids={s['source_id'] for s in sources if s.get('stage') in mon.DUE}
    if group:
        sources=[r for r in sources if r.get('country_code')==group or r.get('stage')==group or r['source_id']==group]
    ids={s['source_id']:s for s in sources}
    rank=lambda s: (s['source_id'] not in ('CROSS','JCMNS'),not s.get('funding_channel'),
                    s.get('priority')!='P1',s['source_id'].startswith('RESERVE:'))
    sources.sort(key=rank)
    batch=state.setdefault('backfill',{'jobs':{},'coverage':{}})
    windows = archive_windows(batch,today_date) if rolling else [
        (max(start,date(year,1,1)),min(end,date(year,12,31)),False)
        for year in range(start.year,end.year+1)]
    jobs=batch['jobs']
    today=today_date.isoformat()
    eligible_windows = {(str(left),str(right)) for left,right,_ in windows}
    aliases={k:i for i,row in state['items'].items() for k in mon.keys(row)}
    pending_aliases={k:i for i,row in state.get('metadata_queue',{}).items() for k in mon.keys(row)}
    client=client or network.Client()
    if isinstance(client,network.Client):
        client.restore_policy(state)
    deadline=time.monotonic()+budget_seconds
    leads=json.loads((mon.REGISTRY.parent/'archive-leads.json').read_text())
    for left,right,extension in windows:
        year=left.year
        for source in sources:
            sid=source['source_id']
            if extension and (sid not in known_routes and not state['sources'].get(sid,{}).get('active')):
                continue
            key=f"{left}/{right}/{source['source_id']}"
            if key not in jobs:
                jobs[key]={'source':source['source_id'],'year':str(year),'queue':historical_endpoints(source,left,right),
                           'left':str(left),'right':str(right),'seen_urls':[]}
        if not group and not extension:
            key=f'{left}/{right}/XLSX'
            ids['XLSX']={'source_id':'XLSX'}
            jobs.setdefault(key,{'source':'XLSX','year':str(year),'left':str(left),'right':str(right),
                                 'queue':[x['url'] for x in leads if x['archive_year']==str(year)] + [r['evidence_url'] for r in data['funding'] if str(r.get('date','')).startswith(str(year)) and r.get('type')=='Частный раунд'],'seen_urls':[]})
    reconcile(batch,ids,recovered)
    memo={}
    touched=0
    by_host={urlsplit(s.get('url') or '').hostname:s for s in sources if not s['source_id'].startswith('RESERVE:')}
    while time.monotonic()<deadline:
        ready=[j for j in jobs.values() if j['source'] in ids and j['queue'] and j.get('retry','')<=today and not j.get('finished')
               and (j['left'],j['right']) in eligible_windows]
        if not ready:
            break
        # Rotate already visited channels, preserving their cursor across runs.
        def priority(j):
            sid=j['source']
            return (len(j['seen_urls']),sid not in ('JCMNS','XLSX') and not ids[sid].get('funding_channel'), j['year'])
        job=min(ready,key=priority)
        sid=job['source']
        report=job_report(batch,job,dict(seen=0,relevant=0,excluded=0,duplicates=0,saved=0,pages=0,errors=0,status='partial'))
        for metric in ('seen','relevant','excluded','duplicates','saved','pending','pages','errors'):
            report.setdefault(metric,0)
        job['status']='running'
        loc=job['queue'][0]
        if loc in job['seen_urls']:
            job['queue'].pop(0)
            mon.atomic(path,state)
            continue
        try:
            http=loc.startswith('http://') and any(str(ids[sid].get(k,'')).startswith('http://'+urlsplit(loc).netloc+'/') for k in ('url','endpoint','monitor_url','archive_url','rss_url'))
            loc=network.url(loc,allow_http=http)
            if loc not in memo:
                options={'allow_http':True} if http else {}
                if accept := network.accept_headers(loc):
                    options['headers']=accept
                final,_,headers,body=client.get(loc,**options)
                rows,children,method=parse.parse(body,final,headers.get('content-type',''),historical=True)
                if len(memo)>=12:
                    memo.pop(next(iter(memo)))
                memo[loc]=(final,headers,body,rows,children,method)
            final,headers,body,rows,children,method=memo[loc]
            verified = recovered.get(sid) if job.get('recovered_endpoint') and (
                urlsplit(loc)._replace(query='',fragment='')==
                urlsplit(job['recovered_endpoint'])._replace(query='',fragment='')) else None
            if verified and directory.host(final)!=directory.host(loc):
                raise network.FetchError('OWNER_REDIRECT_REVIEW')
            following,complete=next_pages(loc,final,headers,body,method,len(rows))
            if method=='API' and children:
                following += [link for link in children if urlsplit(link).netloc==urlsplit(final).netloc]
                complete = False
            if method in ('SITEMAP','HTML') and sid!='XLSX':
                same=[u for u in children if urlsplit(u).hostname==urlsplit(final).hostname]
                # Prioritize explicit archive pages in the requested year, RSS remains a partial view.
                remaining=[u for u in same if '/'+job['year']+'/' in u or method=='SITEMAP']
                if sid in ('JCMNS','JMT','JCF','RKC','IKAR','FUND-RSF','RSF','LF','SEPLM','CP','BE','HYL'):
                    remaining.extend(u for u in same if re.search(r'/article/|/issues?/|proceedings|/news/found/|/thread/|mis-rt',u))
                for link in remaining:
                    try:
                        link=network.url(link)
                    except network.FetchError:
                        continue
                    if re.search(r'/20[0-9]{2}/',link) and '/'+job['year']+'/' not in link:
                        continue
                    following.append(link)
            report['pages']+=1
            report['method']=method
            if rows:
                report['valid_pages']=report.get('valid_pages',0)+1
            for candidate in rows:
                if verified and not scope(candidate,verified):
                    continue
                item=dict(candidate)
                if final.startswith('http://') and item.get('url')==final:
                    item['verified_http']=True
                published=(item.get('date') or '')[:10]
                if not published or not job['left'][:len(published)]<=published<=job['right'][:len(published)]:
                    continue
                report['seen']+=1
                source=ids[sid]
                if sid=='XLSX':
                    host=urlsplit(item.get('url') or '').hostname
                    source=by_host.get(host,{'source_id':host or sid})
                    financing_record(item,loc,data,body)
                before=report['relevant']
                item.update(discovery_method=method,discovery_endpoint=directory.safe_url(loc))
                if item.get('description') and method in ('RSS','API','HTML'):
                    item.update(teaser_evidence_type={'RSS':'FEED_DESCRIPTION','API':'API_ABSTRACT',
                                                      'HTML':'PUBLISHER_METADATA'}[method],
                                teaser_evidence_url=directory.safe_url(loc if method!='HTML' else final))
                process(item,source,data,state,aliases,pending_aliases,report,today)
                if (report['relevant']>before and method in ('API','RSS')
                        and sid in eligible_ids
                        and not state['sources'].get(sid,{}).get('active')):
                    # Daily collection revalidates the channel without the archive cursor.
                    state['sources'].setdefault(sid,{})['archive_candidate']=True
            job['queue'].pop(0)
            job['seen_urls'].append(loc)
            job['queue']=list(dict.fromkeys([u for u in following+job['queue'] if u not in job['seen_urls']]))
            if complete:
                job['proved_end']=True
            if following:
                job.pop('reason',None)
            job.pop('retry',None)
            if not job['queue']:
                job['finished']=True
                # An exhausted date-bounded query is only proof for that endpoint.
                report['endpoint_exhausted']=bool(job.get('proved_end'))
                report['status']='partial' if report.get('valid_pages') else 'unconfirmed'
        except (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError,IndexError,network.http.client.HTTPException,parse.XML.ParseError) as exc:
            code=str(exc) if isinstance(exc,network.FetchError) else 'FETCH_OR_PARSE_FAILED'
            if isinstance(exc,network.socket.gaierror):
                code='DNS_ERROR'
            elif isinstance(exc,TimeoutError):
                code='TIMEOUT'
            elif isinstance(exc,parse.XML.ParseError):
                code='INVALID_XML'
            report['errors']+=1
            report['last_error']=code
            transient=code in ('HTTP_408','HTTP_429','HTTP_500','HTTP_502','HTTP_503','HTTP_504','CRAWL_DELAY','DNS_ERROR','TIMEOUT','FETCH_OR_PARSE_FAILED')
            attempts=job.setdefault('attempts',{})
            attempts[loc]=attempts.get(loc,0)+1
            if transient and attempts[loc]<3:
                from datetime import timedelta
                job['retry']=(date.fromisoformat(today)+timedelta(days=attempts[loc])).isoformat()
            else:
                job['queue'].pop(0)
                job['seen_urls'].append(loc)
                if not job['queue']:
                    job['finished']=True
                    report['status']='partial' if report.get('valid_pages') else 'unavailable'
        reconcile_job(job,report,ids[sid])
        touched+=1
        if isinstance(client,network.Client):
            client.save_policy(state)
        mon.atomic(path,state)
    reconcile(batch,ids)
    if touched:
        state['updated_at']=datetime.now(timezone.utc).isoformat()
        if rolling and not group:
            batch['last_pass_at']=state['updated_at']
    mon.atomic(path,state)
    print(json.dumps({'archive_requests':client.requests,'pages_attempted':touched,
                      'archive_items':sum(r.get('origin')=='RETROSPECTIVE' for r in state['items'].values()),
                      'pending':sum(bool(j['queue']) and not j.get('finished') for j in jobs.values()),
                      'ai_requests':0}))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--start',type=date.fromisoformat,default=START)
    parser.add_argument('--end',type=date.fromisoformat)
    parser.add_argument('--group')
    parser.add_argument('--seconds',type=int,default=180)
    args=parser.parse_args()
    scheduled = args.end is None and args.start==START
    end = args.end or min(datetime.now(MOSCOW).date(), END)
    backfill(args.state,args.start,end,group=args.group,rolling=scheduled,
             budget_seconds=min(2100,max(1,args.seconds)))


if __name__=='__main__':
    main()
