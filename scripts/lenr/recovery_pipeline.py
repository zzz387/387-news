"""Plan bounded independent recovery batches and merge only their public findings."""
import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit

from . import discovery, fast_audit, monitor, network, routes, source_recovery as recovery, sources

SHARDS = 4
PER_SHARD = 10
SECONDS = 85
OPEN_ACCESS = {'HTTP_401','HTTP_403','ROBOTS_DENIED','ROBOTS_UNVERIFIED'}
TRANSIENT = {'TIMEOUT','TimeoutError','gaierror','HTTP_429','HTTP_503','CRAWL_DELAY','DNS_ERROR'}


def digest(row):
    return sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()


def inventory(state):
    return routes.inventory(monitor.registry(),state)


def attempts(state, sid):
    audit = state.get('route_audit',{})
    return [test for phase in ('results','alternative_results') for test in
            audit.get(phase,{}).get(sid,{}).get('test_evidence',[])]+state.get(
                'source_recovery',{}).get('checks',{}).get(sid,{}).get('attempts',[])


def owned_catalogue(endpoint, host, shared):
    return dict(endpoint=endpoint,scope='official',identity=host,
                article_path=r'/(?:.+/)?(?:articles?|publications?|press(?:-releases)?|news|posts?|\d{4})/.+',
                discover_feed=True,research_only=shared)


def candidates(row, config, previous, prior_tasks, shared):
    observed = {sources.safe_url(test['endpoint']) for test in previous if test.get('endpoint')}
    exact = []
    for entry in config.get('routes',[]):
        activity = entry.get('activity_endpoint')
        pending_control = activity and sources.safe_url(activity) not in observed and any(
            sources.safe_url(test['endpoint'])==sources.safe_url(entry['endpoint'])
            and test.get('sample',{}).get('adapter') in ('API','RSS') for test in previous if test.get('endpoint'))
        revised_parser = entry.get('parser') and not any(
            sources.safe_url(test.get('endpoint'))==sources.safe_url(entry['endpoint'])
            and test.get('parser')==entry['parser'] for test in previous)
        if sources.safe_url(entry['endpoint']) not in observed or digest(entry) in prior_tasks or pending_control or revised_parser:
            exact.append(entry)
    host = row.get('canonical_domain')
    if not host or row.get('duplicate_domain') or config.get('owner_action'):
        return exact
    for test in previous:
        for link in test.get('discovered',[]):
            endpoint = sources.safe_url(link.get('endpoint'))
            if not endpoint or sources.host(endpoint)!=host:
                continue
            recipe = owned_catalogue(endpoint,host,shared)
            recipe.update(discovery_version=discovery.VERSION,discovered_from=test['endpoint'],
                          discovery_kind=link['kind'])
            if link['kind'] in ('RSS','JSON_FEED','WORDPRESS','OAI_PMH','SITEMAP'):
                recipe['article_path'] = r'^/.+'
            if endpoint not in observed or digest(recipe) in prior_tasks:
                exact.append(recipe)
    for issn in row.get('issn',[]):
        query = urlencode({'rows':20,'query.title':'low energy nuclear reactions cold fusion',
                           'sort':'published','order':'desc'})
        endpoint = f'https://api.crossref.org/journals/{issn}/works?{query}'
        recipe = dict(endpoint=endpoint,scope='issn',identity=issn)
        if sources.safe_url(endpoint) not in observed or digest(recipe) in prior_tasks:
            exact.append(recipe)
    probes = []
    endpoints = row.get('candidate_endpoints',[])
    official = next((urlsplit(url) for url in endpoints if sources.host(url)==host),None)
    homepage = urlunsplit(official._replace(scheme='https',path='/',query='')) if official else None
    blocked_host = any(str(test.get('result','')).startswith('ROBOTS_') for test in previous
                       if sources.host(test.get('endpoint'))==host)
    if homepage and not blocked_host and row.get('stage') not in ('MANUAL','OUT_OF_SCOPE','REFERENCE_ONLY'):
        endpoints = [*endpoints,homepage]
    for endpoint in dict.fromkeys(endpoints):
        if not endpoint.startswith('https://') or sources.host(endpoint)!=host:
            continue
        path = urlsplit(endpoint).path
        if path.lower().endswith(('.pdf','.jpg','.png','.zip')) or not routes.listing_endpoint(endpoint):
            continue
        prior = [item for item in previous if sources.safe_url(item.get('endpoint'))==endpoint]
        if any(item['result'] in OPEN_ACCESS or item['result'].startswith('ROBOTS_') for item in prior):
            continue
        old_recipe = owned_catalogue(endpoint,host,shared)
        if digest(old_recipe) in prior_tasks and prior_tasks[digest(old_recipe)]['status']=='TEMPORARY_FAILURE':
            probes.append(old_recipe)
        elif not prior or any(item['result'] in ('NO_PUBLICATION_METADATA','NO_RELEVANT_SAMPLE')
                              for item in prior):
            recipe = {**old_recipe,'discovery_version':discovery.VERSION}
            revised = not any(item.get('discovery_version')==discovery.VERSION for item in prior)
            if revised or digest(recipe) in prior_tasks:
                probes.append(recipe)
        if len(probes)>=2:
            break
    unique = {}
    for recipe in exact+probes:
        unique.setdefault(recipe['endpoint'],recipe)
    return list(unique.values())


def published_channel(recipe):
    return not recipe.get('research_only') and recipe.get('discovery_kind') in {
        'RSS','JSON_FEED','WORDPRESS','OAI_PMH','SITEMAP'}


def queue(state, today):
    found = recovery.effective(state)
    live = state.get('sources',{})
    checks = state.get('source_recovery',{}).get('checks',{})
    finished = state.get('source_recovery',{}).get('v2',{}).get('tasks',{})
    configured = recovery.plans()
    entries = []
    directory = inventory(state)
    domains = Counter(row.get('canonical_domain') for sid,row in directory.items()
                      if not sid.startswith('RESERVE:'))
    for sid,row in directory.items():
        config = configured.get(sid,{})
        routine = live.get(sid,{})
        if (routine.get('active') or found.get(sid,{}).get('current_status') in fast_audit.SUCCESS) and not (
                config.get('recover_active_failure') and routine.get('failures')):
            continue
        previous = attempts(state,sid)
        prior_tasks = finished.get(sid,{})
        host = row.get('canonical_domain')
        shared = domains[host]>1 or host in {'github.com','youtube.com','medium.com','substack.com'}
        recipes = candidates(row,config,previous,prior_tasks,shared)
        pending = []
        for recipe in recipes:
            key = digest(recipe)
            task = prior_tasks.get(key,{})
            if not task or (task.get('status')=='TEMPORARY_FAILURE' and
                            task.get('count',0)<4 and (task.get('next_check') or '')<=today):
                pending.append((key,recipe,task.get('count',0)))
        pending.sort(key=lambda task:(not published_channel(task[1]),task[2]))
        owner = config.get('owner_action')
        status = ('READY' if pending else 'OWNER_ACTION' if owner else
                  'REGISTRY_ALIAS' if row.get('matched_source_ids') else
                  'RETRY_PENDING' if any(r.get('status')=='TEMPORARY_FAILURE' and r.get('count',0)<4
                                         for r in prior_tasks.values()) else 'RESEARCH_REQUIRED')
        entries.append(dict(id=sid,name=row['source_name'],priority=config.get('priority',row['priority']),
                            status=status,task=pending[0] if pending else None,
                            previous=digest(checks.get(sid,{})),owner_action=owner,
                            recover_active_failure=bool(config.get('recover_active_failure') and routine.get('failures')),
                            manual=bool(config),attempted=len(prior_tasks),
                            legacy_status=found.get(sid,{}).get('current_status','NOT_YET_TESTED')))
    return sorted(entries,key=lambda row:(recovery.PRIORITY.get(row['priority'],3),
                                         not row['manual'],not (row['task'] and published_channel(row['task'][1])),
                                         row['attempted'],row['id']))


def plan(state, today, only=None):
    bins = [[] for _ in range(SHARDS)]
    placements = {}
    targets = {sid.strip() for sid in only.split(',') if sid.strip()} if only else None
    if targets is not None and not 1<=len(targets)<=8:
        raise ValueError('INVALID_SOURCE_BATCH_SIZE')
    ready = [row for row in queue(state,today) if row['task'] and (targets is None or row['id'] in targets)]
    for row in ready:
        host = sources.host(row['task'][1]['endpoint'])
        if host not in placements:
            placements[host] = min(range(SHARDS),key=lambda lane:len(bins[lane]))
        lane = bins[placements[host]]
        if len(lane)<PER_SHARD:
            lane.append(row)
    return {str(index):entries for index,entries in enumerate(bins) if entries}


class WorkerClient(fast_audit.AuditClient):
    """Keep simultaneous runners on distinct initial and redirect domains."""
    def __init__(self, targets):
        super().__init__()
        self.targets = set(targets)

    def request(self,target,headers):
        if sources.host(target) not in self.targets:
            raise network.FetchError('CROSS_DOMAIN_REVIEW')
        return super().request(target,headers)


def scan(path, entries, output, batch, today):
    state = json.loads(path.read_text())
    patch = dict(batch=batch,checked=today,results={},policy={},requests=0)
    jobs = []
    lookup = {}
    for entry in entries:
        sid = entry['id']
        key, recipe, count = entry['task']
        lookup[sid] = (key,count,entry['previous'],entry.get('recover_active_failure',False))
        jobs.append((sid,dict(routes=[recipe]),key))
    client = WorkerClient(sources.host(config['routes'][0]['endpoint']) for _,config,_ in jobs)

    def checkpoint(sid, row, requests):
        key,count,previous,repair = lookup[sid]
        patch['results'][sid] = dict(key=key,count=count,previous=previous,check=row,repair=repair)
        patch['requests'] = requests
        monitor.atomic(output,patch)

    recovery.run(path,jobs=jobs,seconds=SECONDS,today=today,client=client,checkpoint=checkpoint)
    if patch['results']:
        client.save_policy(patch['policy'])
        patch['requests'] = client.requests
        monitor.atomic(output,patch)


def merge(state, patches):
    if not patches:
        return 0
    current = state.setdefault('source_recovery',{})
    checks = current.setdefault('checks',{})
    phase = current.setdefault('v2',{})
    completed = phase.setdefault('tasks',{})
    runs = phase.setdefault('batches',{})
    changes = 0
    for patch in patches:
        if patch['batch'] in runs:
            continue
        accepted = 0
        for sid,result in patch['results'].items():
            old = checks.get(sid,{})
            old_route = old.get('route')
            repairing = result.get('repair') and state.get('sources',{}).get(sid,{}).get('failures')
            if digest(old)!=result['previous'] or old_route and not repairing:
                continue
            row = result['check']
            new_tests = row['attempts'][len(old.get('attempts',[])):] or row['attempts'][-1:]
            codes = {entry['result'] for entry in new_tests}
            retry = bool(codes) and codes <= TRANSIENT
            next_check = (date.fromisoformat(patch['checked'])+
                          timedelta(days=min(7,2**result['count']))).isoformat() if retry else None
            completed.setdefault(sid,{})[result['key']] = dict(
                status='VERIFIED' if row.get('route') else 'TEMPORARY_FAILURE' if retry else 'TESTED',
                count=result['count']+1,checked=patch['checked'],next_check=next_check,
                reason=sorted(codes))
            saved = {**row,'next_check':next_check or row['next_check']}
            if old_route:
                new_route = row.get('route')
                if new_route:
                    old_candidates = [old_route['primary_route'],*old_route.get('fallback_routes',[])]
                    new_candidates = [new_route['primary_route'],*new_route.get('fallback_routes',[])]
                    for recipe in old_candidates:
                        if all(recipe['endpoint']!=candidate['endpoint'] for candidate in new_candidates):
                            new_candidates.append(recipe)
                    saved['route'] = {**new_route,'fallback_routes':new_candidates[1:]}
                else:
                    saved['route'] = old_route
            checks[sid] = saved
            if sid.startswith('RESERVE:') and row.get('route'):
                host = sid.removeprefix('RESERVE:')
                endpoint = row['route']['endpoint']
                discovered = state.setdefault('discovered',[])
                if sources.host(endpoint)==host and not any(entry['source_id']==sid for entry in discovered):
                    discovered.append(dict(source_id=sid,name=host,url='https://'+host+'/',endpoint=endpoint,
                        priority='P3',stage='QUALIFY',origin=row['route']['sample_material_url']))
            accepted += 1
        runs[patch['batch']] = dict(checked=patch['checked'],requests=patch['requests'],completed=accepted)
        for key, stamp in (('deferred_domains','until'),('robots_cache','checked'),('last_requests','checked'),
                           ('observed_redirects','checked')):
            current_policy = state.setdefault(key,{})
            for name,value in patch.get('policy',{}).get(key,{}).items():
                if value[stamp]>current_policy.get(name,{}).get(stamp,0):
                    current_policy[name] = value
        changes += accepted
    return changes


def export(root,state,today):
    waiting = {row['id']:row for row in queue(state,today)}
    base = inventory(state)
    found = recovery.effective(state)
    live = state.get('sources',{})
    checked = state.get('source_recovery',{}).get('checks',{})
    rows = []
    for sid, source in base.items():
        pending = waiting.get(sid,{})
        check = checked.get(sid,{})
        saved = found.get(sid,{})
        primary = saved.get('primary_route') or {}
        routine = live.get(sid,{})
        tests = attempts(state,sid)
        tasks = state.get('source_recovery',{}).get('v2',{}).get('tasks',{}).get(sid,{})
        next_dates = [row['next_check'] for row in tasks.values() if row.get('next_check')
                      and row.get('count',0)<4]
        task = pending.get('task')
        evidence = next((test for test in reversed(tests) if 'http' in test),{})
        platform = next((test['platform'] for test in reversed(tests) if test.get('platform')),None)
        advertised = [link for test in tests for link in test.get('discovered',[])]
        rows.append(dict(source_id=sid,name=source['source_name'],priority=source['priority'],
                         url=next(iter(source.get('candidate_endpoints',[])),None),
                         status=pending.get('status','WORKING'),previous_status=saved.get('current_status'),
                         endpoint=primary.get('endpoint') or routine.get('verified_endpoint'),
                         alternatives=saved.get('fallback_routes',[]),
                         adapter=primary.get('adapter') or routine.get('method'),
                         active_in_daily=bool(routine.get('active')),daily_status=routine.get('code'),
                         qualified=bool(primary),latest_http=evidence.get('http'),platform=platform,
                         inventory_group='RESERVE' if sid.startswith('RESERVE:') else 'MAIN',
                         matched_source_ids=source.get('matched_source_ids',[]),
                         reference_types=source.get('reference_types',{}),advertised_routes=advertised,
                         parser=primary.get('parser') or evidence.get('parser'),
                         parsed_records=evidence.get('parsed'),dated_records=evidence.get('dated'),
                         related_records=evidence.get('relevant'),records_with_description=evidence.get('with_description'),
                         tested=tests,reason=(evidence or (tests[-1] if tests else {})).get('result'),
                         next_method=task[1] if task else None,
                         last_checked=check.get('checked') or routine.get('checked') or saved.get('last_test'),
                         next_check=min(next_dates,default=None),
                         sample=primary.get('sample_material_url') or saved.get('sample_material_url'),
                         teaser_evidence=primary.get('teaser_evidence') or saved.get('teaser_evidence'),
                         owner_action=pending.get('owner_action')))
    monitor.atomic(root/'lenr-recovery-v2.json',rows)
    fields = list(rows[0])
    table = [fields]
    for row in rows:
        values = [json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for v in row.values()]
        table.append(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in values])
    with (root/'lenr-recovery-v2.csv').open('w',newline='',encoding='utf-8-sig') as file:
        csv.writer(file).writerows(table)
    sources.write_xlsx(root/'lenr-recovery-v2.xlsx',[[str(v)[:32700] if v is not None else '' for v in row] for row in table])
    owners = [('ID','Название','Адрес','Причина','Действие владельца','Ожидаемый результат')]
    owners.extend((r['source_id'],r['name'],r['url'],r['reason'],r['owner_action'],
                   'Проверка разрешённого канала по датированной публикации и основе тизера')
                  for r in rows if r['owner_action'])
    sources.write_xlsx(root/'lenr-recovery-owner.xlsx',owners)
    return Counter(row['status'] for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('plan','scan','merge'))
    parser.add_argument('state',type=Path)
    parser.add_argument('files',type=Path)
    parser.add_argument('--index')
    parser.add_argument('--only')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--batch',default='')
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date().isoformat()
    state = json.loads(args.state.read_text())
    if not state.get('route_audit',{}).get('initial_fast_completed_at'):
        raise ValueError('FAST_AUDIT_NOT_COMPLETED')
    if args.command=='plan':
        lanes = plan(state,today,args.only or None)
        monitor.atomic(args.files,lanes)
        print(json.dumps(list(lanes)))
    elif args.command=='scan':
        entries = json.loads(args.files.read_text())[args.index]
        scan(args.state,entries,args.output,args.batch,today)
    else:
        patches = [json.loads(p.read_text()) for p in sorted(args.files.glob('*/patch.json'))]
        print(json.dumps({'accepted':merge(state,patches),'patches':len(patches)}))
        if patches:
            monitor.atomic(args.state,state)


if __name__=='__main__':
    main()
