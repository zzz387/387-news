"""Parallel discovery with one version-checked checkpoint writer."""
import argparse
from collections import Counter, OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit

from . import monitor, network, routes, sources

SUCCESS = {'DIRECT', 'BIBLIOGRAPHIC', 'API', 'RSS', 'INDIRECT', 'SEARCH', 'DOCUMENT', 'BROWSER'}
FINAL = SUCCESS | {'DUPLICATE_DOMAIN', 'OUT_OF_SCOPE_NO_SIGNAL', 'HISTORICAL_ONLY', 'REMOVED_FROM_REGISTRY'}


def now():
    return datetime.now(timezone.utc)


def domain(url):
    return (urlsplit(url).hostname or '').removeprefix('www.')


class AuditClient(network.Client):
    """Serial transport on each host, shared policy and bounded GET memo across workers."""
    def __init__(self):
        super().__init__(allow_pdf=True,max_crawl_wait=15)
        self.host_locks = defaultdict(threading.Lock)
        self.url_locks = defaultdict(threading.Lock)
        self.cache_lock = threading.Lock()
        self.cache = OrderedDict()
        self.cache_bytes = 0

    def request(self, target, headers):
        # request() is also used for redirects and robots.txt.
        with self.host_locks[domain(target)]:
            return super().request(target, headers)

    def get(self, target, headers=None, *, allow_http=False):
        target = network.url(target, allow_http=allow_http)
        with self.url_locks[target]:
            with self.cache_lock:
                if target in self.cache:
                    self.cache.move_to_end(target)
                    return self.cache[target]
            result = super().get(target, headers, allow_http=allow_http)
            size = len(result[-1])
            with self.cache_lock:
                self.cache[target] = result
                self.cache_bytes += size
                while self.cache_bytes > 24_000_000 or len(self.cache) > 160:
                    self.cache_bytes -= len(self.cache.popitem(last=False)[1][-1])
            return result


def partition(jobs, workers):
    groups = defaultdict(list)
    for job in jobs:
        groups[job[2]].append(job)
    lanes = [[] for _ in range(workers)]
    load = [0] * workers
    for group in sorted(groups.values(), key=lambda entries: -sum(job[3] for job in entries)):
        index = min(range(workers), key=load.__getitem__)
        lanes[index].extend(group)
        load[index] += sum(job[3] for job in group)
    return lanes


def alternative(row, previous):
    observed = {test['endpoint'] for test in previous.get('test_evidence',[]) if test.get('endpoint')}
    pending = row['candidate_endpoints'][:]
    for alias in row.get('alternative_domains', []):
        pending.extend(f'https://{alias}/{path}' for path in ('', 'news/', 'feed/', 'sitemap.xml'))
    for endpoint in row['candidate_endpoints']:
        parsed = urlsplit(endpoint)
        if routes.parse.is_europe_pmc(endpoint):
            pending.insert(0,routes.parse.europe_pmc_query(endpoint,str(now().year-1)+'-01-01'))
        if parsed.hostname:
            origin = f'https://{parsed.netloc}'
            segments = parsed.path.strip('/').split('/')
            if 'index.php' in segments:
                index = segments.index('index.php')
                if index+1<len(segments) and segments[index+1]:
                    journal = '/'.join(segments[:index+2])
                    pending.insert(0,origin+'/'+journal+'/oai?verb=ListRecords&metadataPrefix=oai_dc')
            pending.extend(origin+'/'+path for path in ('feed/', 'sitemap_index.xml', 'news/', 'wp-json/wp/v2/posts?per_page=20&_fields=date,link,title,excerpt'))
    pending = [endpoint for endpoint in dict.fromkeys(pending)
               if sources.safe_url(endpoint) not in observed]
    return {**row, 'candidate_endpoints': pending}


def next_phase(check):
    focus = check.get('focus',{})
    if any(sid not in focus['results'] for sid in focus.get('ids',[])):
        return 'FOCUS'
    if any(sid not in check['results'] for sid in check['ids']):
        return 'PRIMARY'
    if any(sid not in check.get('alternative_results',{}) for sid in check.get('alternative_ids',[])):
        return 'ALTERNATIVE'
    if any(uid not in check['metadata'] for uid in check['metadata_ids']):
        return 'METADATA'
    return 'COMPLETE'


def prepare(state, rows, requested=False):
    check = state.get('route_audit')
    if check is None:
        if not requested:
            return None
        check = dict(started_at=now().isoformat(),ids=list(rows),metadata_ids=list(state.get('metadata_queue',{})),
                     results={},metadata={},requests=0)
    # A legacy completion covered only the primary pass.
    check = deepcopy(check)
    check.setdefault('alternative_results',{})
    if all(sid in check['results'] for sid in check['ids']) and 'alternative_ids' not in check:
        check['alternative_ids'] = [sid for sid in check['ids'] if check['results'][sid]['current_status'] not in FINAL]
    return check


def task_plan(check, rows, metadata, workers):
    phase = next_phase(check)
    jobs = []
    identifiers = check['ids'] if phase=='PRIMARY' else check.get('alternative_ids',[]) if phase=='ALTERNATIVE' else []
    done = check['results'] if phase=='PRIMARY' else check['alternative_results']
    if phase=='FOCUS':
        identifiers = check['focus']['ids']
        done = check['focus']['results']
    for sid in identifiers:
        if sid in done:
            continue
        row = rows.get(sid,{})
        urls = row.get('candidate_endpoints', [])
        bucket = row.get('canonical_domain') or (domain(urls[0]) if urls else sid)
        jobs.append((phase,sid,bucket,max(1,min(6,len(urls)))))
    # Every active lane services its metadata items periodically without a
    # fixed per-batch source limit.
    meta_jobs = [('METADATA', uid, domain(metadata.get(uid,{}).get('url') or '') or uid, 2)
                 for uid in check['metadata_ids'] if phase!='FOCUS' and uid not in check['metadata']]
    lanes = partition(jobs+meta_jobs,workers)
    for lane in lanes:
        source_jobs = [job for job in lane if job[0]!='METADATA']
        queue_jobs = iter([job for job in lane if job[0]=='METADATA'])
        lane.clear()
        for index, job in enumerate(source_jobs):
            if index%5==0 and (queued := next(queue_jobs,None)):
                lane.append(queued)
            lane.append(job)
        lane.extend(queue_jobs)
    return lanes


def focus_plan(rows, selector, batch_id):
    normalized = selector.casefold()
    ids = [sid for sid,row in rows.items()
           if normalized in {sid.casefold(),str(row.get('priority')).casefold(),str(row.get('canonical_domain')).casefold()}
           or normalized=='reserve' and sid.startswith('RESERVE:')]
    if not ids:
        raise ValueError('UNKNOWN_AUDIT_SCOPE')
    return dict(id=batch_id,selector=selector,ids=ids,results={})


def collect(state, path, batch_id, seconds=600, workers=4, requested=False, focus=None):
    data = monitor.registry()
    rows = routes.inventory(data,state)
    check = prepare(state,rows,requested)
    if focus:
        if not check:
            raise ValueError('AUDIT_NOT_INITIALIZED')
        if next_phase(check)=='FOCUS':
            raise ValueError('FOCUSED_AUDIT_ALREADY_PENDING')
        check['focus'] = focus_plan(rows,focus,batch_id)
    if not check or next_phase(check)=='COMPLETE' and check.get('fast_completed_at'):
        return None
    queues = task_plan(check,rows,state.get('metadata_queue',{}),workers)
    client = AuditClient()
    client.restore_policy(state)
    raw = {s['source_id']:s for s in monitor.source_rows(data)+state.get('discovered',[])}
    start = time.monotonic()
    deadline = start+seconds
    today = now().date().isoformat()
    checkpoint = dict(id=batch_id,generation=check['started_at'],ids=check['ids'],metadata_ids=check['metadata_ids'],
                      results={},alternative_results={},metadata={},errors={},requests=0,
                      planned_workers=sum(bool(queue) for queue in queues),workers=0,seconds=0,policy={})
    if next_phase(check)=='FOCUS':
        checkpoint['focus'] = {**check['focus'],'results':{}}
    guard = threading.Lock()
    worker_ids = set()

    def save():
        checkpoint['requests'] = client.requests
        checkpoint['seconds'] = round(time.monotonic()-start,1)
        monitor.atomic(path,checkpoint)

    def work(index, queue):
        if not queue:
            return
        with guard:
            worker_ids.add(index)
            checkpoint['workers'] = len(worker_ids)
        for phase, key, _, _ in queue:
            if time.monotonic()>=deadline:
                break
            try:
                if phase=='METADATA':
                    record = state.get('metadata_queue',{}).get(key)
                    result = routes.metadata_evidence(record,client,today) if record else {'status':'RESOLVED'}
                    section = 'metadata'
                else:
                    section = {'PRIMARY':'results','ALTERNATIVE':'alternative_results','FOCUS':'focus'}[phase]
                    row = rows.get(key)
                    previous = check['results'].get(key,{})
                    if row and phase=='ALTERNATIVE':
                        row = alternative(row,previous)
                    if row is None:
                        result = {'current_status':'REMOVED_FROM_REGISTRY'}
                    elif not row['candidate_endpoints']:
                        result = {'current_status':'UNEXPLORED_ALTERNATIVES' if phase=='ALTERNATIVE' else 'NO_REGISTERED_URL'}
                    else:
                        result = routes.audit_source(key,row,data,raw.get(key,{'source_id':key}),
                                                     state.get('sources',{}).get(key,{}) if phase=='PRIMARY' else {},
                                                     client,today,deadline)
                if result and (result.get('test_evidence') is None or
                               any(t['result']!='CRAWL_DELAY' for t in result['test_evidence'])):
                    with guard:
                        if section=='focus':
                            checkpoint['focus']['results'][key] = result
                        else:
                            checkpoint[section][key] = result
                        save()
            except Exception as exc:
                # The unfinished task remains in the next plan.
                with guard:
                    code = type(exc).__name__
                    checkpoint['errors'][code] = checkpoint['errors'].get(code,0)+1
                    save()

    def execute(plan):
        checkpoint['planned_workers'] = max(checkpoint['planned_workers'],sum(bool(queue) for queue in plan))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for future in [pool.submit(work,index,queue) for index,queue in enumerate(plan)]:
                future.result()

    save()
    phase = next_phase(check)
    execute(queues)
    if phase=='PRIMARY' and deadline-time.monotonic()>=30:
        combined = check['results'] | checkpoint['results']
        if all(sid in combined for sid in check['ids']):
            check['results'] = combined
            check['metadata'].update(checkpoint['metadata'])
            check['alternative_ids'] = [sid for sid in check['ids'] if combined[sid]['current_status'] not in FINAL]
            execute(task_plan(check,rows,state.get('metadata_queue',{}),workers))
    client.save_policy(checkpoint['policy'])
    save()
    return checkpoint


def merge(state, patch):
    if not patch:
        return False
    check = state.setdefault('route_audit',dict(started_at=patch['generation'],ids=patch['ids'],
                            metadata_ids=patch['metadata_ids'],results={},metadata={},requests=0))
    if check['started_at'] != patch['generation']:
        raise ValueError('AUDIT_GENERATION_CHANGED')
    batches = check.setdefault('fast_batches',[])
    if any(batch['id']==patch['id'] for batch in batches):
        return False
    check.setdefault('alternative_results',{})
    counts = Counter()
    for section in ('results','metadata','alternative_results'):
        for key,row in patch[section].items():
            if key in check[section]:
                continue
            if section=='metadata' and key not in state.get('metadata_queue',{}):
                row = {'status':'RESOLVED'}
            check[section][key] = row
            counts[section] += 1
    scoped = patch.get('focus')
    if scoped:
        previous = check.get('focus')
        if not previous or previous['id']!=scoped['id']:
            if previous:
                if any(sid not in previous['results'] for sid in previous['ids']):
                    raise ValueError('AUDIT_FOCUS_CHANGED')
                check.setdefault('focus_history',[]).append(previous)
            check['focus'] = {**scoped,'results':{}}
        for key,row in scoped['results'].items():
            if key not in check['focus']['results']:
                check['focus']['results'][key] = row
                counts['focus'] += 1
    if all(sid in check['results'] for sid in check['ids']) and 'alternative_ids' not in check:
        check['alternative_ids'] = [sid for sid in check['ids'] if check['results'][sid]['current_status'] not in FINAL]
    # Promote only tested, independent reserve channels. Existing IDs and
    # discovery history remain stable.
    verified = [(key,row) for section in ('results','alternative_results') for key,row in patch[section].items()
                if key.startswith('RESERVE:') and row.get('current_status') in SUCCESS]
    if verified:
        known = {sources.host(row.get('url')) for row in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
        for key,row in verified:
            host = key.removeprefix('RESERVE:')
            if host in known or not sources.safe_url('https://'+host+'/'):
                continue
            sid = 'DISC-'+hashlib.sha256(host.encode()).hexdigest()[:16]
            state.setdefault('discovered',[]).append(dict(source_id=sid,name=host,url='https://'+host+'/',
                    endpoint=row['endpoint'],priority='P2',stage='QUALIFY',origin=row['sample_material_url']))
            known.add(host)
    check['requests'] += patch['requests']
    moment = now()
    batches.append({k:patch[k] for k in ('id','workers','planned_workers','seconds','requests','errors')}
                   | {'progress':sum(counts.values()),'counts':dict(counts),'saved_at':moment.isoformat()})
    phase = next_phase(check)
    if phase=='COMPLETE':
        check['fast_completed_at'] = moment.isoformat()
        check['completed_at'] = check['fast_completed_at']
        check.setdefault('initial_fast_completed_at',check['fast_completed_at'])
    else:
        check.pop('completed_at',None)
        check.pop('fast_completed_at',None)
    for key, stamp in (('deferred_domains','until'),('robots_cache','checked'),('last_requests','checked'),('observed_redirects','checked')):
        cache = state.setdefault(key,{})
        for host, row in patch['policy'].get(key,{}).items():
            if row[stamp]>cache.get(host,{}).get(stamp,0):
                cache[host]=row
        cutoff = moment.timestamp()-(network.REDIRECT_TTL if key=='observed_redirects' else 21600 if stamp=='checked' else 0)
        state[key] = {host:row for host,row in cache.items() if row[stamp]>cutoff}
    return True


def effective(check):
    results = dict(check.get('results',{}))
    for sid, row in check.get('alternative_results',{}).items():
        if row.get('current_status') in SUCCESS:
            results[sid]=row
    for focused in [*check.get('focus_history',[]),check.get('focus',{})]:
        for sid,row in focused.get('results',{}).items():
            if row.get('current_status') in SUCCESS:
                results[sid]=row
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('collect','merge'))
    parser.add_argument('state',type=Path)
    parser.add_argument('patch',type=Path)
    parser.add_argument('--batch-id',default='')
    parser.add_argument('--requested',action='store_true')
    parser.add_argument('--focus')
    parser.add_argument('--seconds',type=int,default=600)
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    if args.command=='collect':
        result = collect(state,args.patch,args.batch_id,args.seconds,requested=args.requested,focus=args.focus)
        if result:
            print(json.dumps({k:result[k] for k in ('workers','seconds','requests','errors')} |
                             {k:len(result[k]) for k in ('results','alternative_results','metadata')}),flush=True)
    elif merge(state,json.loads(args.patch.read_text())):
        monitor.atomic(args.state,state)


if __name__=='__main__':
    main()
