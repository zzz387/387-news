"""Qualify individually configured channels without replaying either FAST_AUDIT pass."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

from . import catalogue_cards, discovery, fast_audit, monitor, network, routes, sources

CONFIG = monitor.REGISTRY.parent/'source-recovery.json'
PRIORITY = {'P1': 0, 'P2': 1, 'P3': 2}


def plans():
    return json.loads(CONFIG.read_text())


def scope(item, recipe):
    """Check record attribution separately from topic matching."""
    kind = recipe['scope']
    if kind == 'issn':
        return recipe['identity'] in item.get('issns', ())
    if kind == 'ntrs':
        return sources.host(item['url']) == 'ntrs.nasa.gov' and bool(
            re.fullmatch(r'/citations/\d+', urlsplit(item['url']).path))
    if kind == 'award':
        return recipe['identity'] in item.get('awards', ())
    if kind == 'openaire_project':
        return recipe['identity'] in item.get('projects', ())
    if kind == 'repository':
        return sources.host(item['url'])==recipe['identity'] and bool(
            re.fullmatch(recipe['article_path'],urlsplit(item['url']).path))
    if kind == 'platform':
        return sources.host(item['url']) == recipe['identity'] and '/article/' in urlsplit(item['url']).path
    page = urlsplit(item['url'])
    query = recipe.get('query_key')
    return (sources.host(item['url']) == recipe['identity']
            and bool(re.search(recipe['article_path'],page.path))
            and (not query or bool(re.fullmatch(r'\d+',parse_qs(page.query).get(query,[''])[0]))))


def selected(state, recipe_by_id, today, limit):
    audit = state['route_audit']
    prior = fast_audit.effective(audit)
    checked = state.get('source_recovery', {}).get('checks', {})
    pending = []
    for sid, config in recipe_by_id.items():
        if not config['routes'] or checked.get(sid,{}).get('route'):
            continue
        if prior.get(sid, {}).get('current_status') in fast_audit.SUCCESS:
            continue
        if state.get('sources', {}).get(sid, {}).get('active'):
            continue
        previous = checked.get(sid, {})
        digest = sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()
        if previous.get('recipe') == digest and previous['next_check'] > today:
            continue
        pending.append((sid, config, digest))
    pending.sort(key=lambda entry:(PRIORITY.get(entry[1]['priority'],3),
                                   checked.get(entry[0],{}).get('next_check','')))
    return pending[:limit]


def official_links(body, base, content_type, recipe):
    document = routes.parse.Document()
    document.feed(routes.parse.decode(body,content_type))
    base_url = sources.safe_url(base)
    links = {}
    for href in document.links:
        try:
            link = sources.safe_url(urljoin(base,href))
        except ValueError:
            continue
        if link and link!=base_url and scope({'url':link},recipe):
            links[link] = None
    return list(links)


def confirm_activity(recipe, proof, client, today, deadline):
    """Distinguish a live catalogue with old topic hits from a historical archive."""
    control = recipe.get('activity_endpoint')
    if not control or not proof or time.monotonic()>=deadline:
        return None, None
    if sources.host(control)!=sources.host(proof['endpoint']) or recipe.get('research_only'):
        raise ValueError('INVALID_SOURCE_ACTIVITY_CONTROL')
    try:
        final, http, records, _, adapter = routes.read(client,control)
        cutoff = (date.fromisoformat(today)-timedelta(days=365)).isoformat()
        dates = [item['date'] for item in records if routes.candidate(item,today) and scope(item,recipe)
                 and item['date'][:10]>=cutoff[:min(10,len(item['date']))]]
        confirmed = http==200 and adapter in ('RSS','API') and dates and sources.host(final)==sources.host(control)
        test = dict(endpoint=control,http=http,dated=len(dates),
                    result='ACTIVE_CATALOGUE' if confirmed else 'RECENT_CATALOGUE_RECORD_UNCONFIRMED')
        return test, {**proof,'activity_endpoint':control,'activity_record_date':max(dates)} if confirmed else None
    except (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError,routes.parse.XML.ParseError) as exc:
        return dict(endpoint=control,result=error_code(exc)),None


def nti_details(records, client, data, source, deadline):
    candidates = [i for i in records if i.get('catalogue_adapter')==catalogue_cards.NTI]
    candidates.sort(key=lambda i:not (monitor.relevance(i,data,source['source_id']) or
                                      monitor.grant_candidate(i,source)))
    for item in candidates[:3]:
        if time.monotonic()>=deadline:
            break
        try:
            end, status, headers, body = client.get(item['url'])
            if status==200 and sources.safe_url(end)==sources.safe_url(item['url']):
                item['description'] = catalogue_cards.detail_description(end,body,headers.get('content-type',''))
        except (network.FetchError,OSError):
            continue


def check_route(sid, recipe, raw, data, client, today, deadline):
    endpoint = recipe['endpoint']
    method = routes.method_for(endpoint)
    if recipe['scope'] in ('award','platform','issn','ntrs','repository','openaire_project'):
        method = 'BIBLIOGRAPHIC'
    tests = []
    adapter = None
    samples = []
    try:
        fetched = routes.fetch(client,endpoint) if recipe.get('discovery_version') else None
        final, http, records, children, adapter = (routes.read(client,endpoint,fetched=fetched)
                                                  if fetched else routes.read(client,endpoint))
        if sources.host(final) != sources.host(endpoint):
            return [dict(endpoint=endpoint,final_url=sources.safe_url(final),result='OWNER_REDIRECT_REVIEW')], None
        discovered, platform = [], None
        if fetched and adapter=='HTML':
            _, _, meta, body = fetched
            p = urlsplit(final)
            origin = f'{p.scheme}://{p.netloc}'
            rules = getattr(client,'robots',{}).get(origin)
            sitemaps = network.public_sitemaps(rules,origin) if rules else ()
            discovered, platform = discovery.observations(body,final,meta.get('content-type',''),
                                                         recipe['identity'],sitemaps)
        elif fetched and adapter=='SITEMAP':
            discovered = [dict(endpoint=link,kind='SITEMAP') for link in children
                          if sources.safe_url(link) and sources.host(link)==recipe['identity'] and
                          re.search(r'(?:news|post|article|publication).*\.xml$',
                                    urlsplit(link).path,re.I)][:6]
        if not fetched and recipe.get('discover_feed') and adapter=='HTML':
            _, _, meta, body = client.get(final)
            document = routes.parse.Document()
            document.feed(routes.parse.decode(body,meta.get('content-type','')))
            for href in document.feeds[:2]:
                feed = sources.safe_url(urljoin(final,href))
                if not feed or feed==endpoint or sources.host(feed)!=recipe['identity']:
                    continue
                attempt, proof = check_route(sid,{**recipe,'endpoint':feed,'discover_feed':False},
                                             raw,data,client,today,deadline)
                tests.extend(attempt)
                if proof:
                    return [dict(endpoint=endpoint,result='ADVERTISED_FEED',feed=feed),*tests],proof
        parser = recipe.get('parser')
        if parser==catalogue_cards.NTI:
            nti_details(records,client,data,raw,deadline)
        if recipe['scope']=='official' and not parser:
            if adapter=='HTML':
                _, _, meta, body = fetched or client.get(final)
                links = official_links(body,final,meta.get('content-type',''),recipe)
            else:
                links = []
            for link in links:
                if time.monotonic()>=deadline:
                    break
                try:
                    article, _, items, _, _ = routes.read(client,link)
                    records.extend(item for item in items if sources.host(article)==recipe['identity'])
                    tests.append(dict(endpoint=link,result='ARTICLE_METADATA' if items else 'NO_PUBLICATION_METADATA'))
                except (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError,routes.parse.XML.ParseError) as exc:
                    tests.append(dict(endpoint=link,result=error_code(exc)))
                if len(tests)>=3:
                    break
        valid = [item for item in records if routes.candidate(item,today) and scope(item,recipe)]
        relevant = [item for item in valid if monitor.relevance(item,data,sid) or monitor.grant_candidate(item,raw)]
        samples = [item for item in relevant if len(item.get('description',''))>=100]
        if not samples:
            pdf = next((item for item in relevant if urlsplit(item['url']).path.lower().endswith('.pdf')),None)
            if pdf and time.monotonic()<deadline:
                try:
                    final_pdf, _, headers, body = client.get(pdf['url'])
                    if (scope({'url':final_pdf},recipe) and
                            headers.get('content-type','').split(';')[0]=='application/pdf'):
                        evidence = routes.pdf_evidence(body,pdf['title'],ocr=True)
                        if evidence:
                            samples.append({**pdf,'evidence':evidence})
                except (network.FetchError,OSError) as exc:
                    tests.append(dict(endpoint=pdf['url'],result=error_code(exc)))
        tests.insert(0,dict(endpoint=endpoint,final_url=sources.safe_url(final),http=http,
                           parser=parser,adapter=adapter,parsed=len(records),links_seen=len(children),
                           discovery_version=recipe.get('discovery_version'), discovered=discovered,
                           platform=platform, discovered_from=recipe.get('discovered_from'),
                           dated=len(valid),relevant=len(relevant),with_description=len(samples),
                           result='RELEVANT_SAMPLE' if samples else 'TEASER_EVIDENCE_MISSING' if relevant
                           else 'NO_RELEVANT_SAMPLE' if valid else 'NO_PUBLICATION_METADATA'))
    except (network.FetchError,OSError,ValueError,TypeError,KeyError,AttributeError,routes.parse.XML.ParseError) as exc:
        tests.append(dict(endpoint=endpoint,parser=recipe.get('parser'),
                          discovery_version=recipe.get('discovery_version'),result=error_code(exc)))
        return tests,None
    if not samples and recipe.get('discovery_version') and not recipe.get('research_only') and adapter in ('RSS','API','SITEMAP'):
        from .radar import category
        if len({item['url'] for item in valid})>=2:
            samples = [dict(item,evidence='VERIFIED_HEADLINE')
                       for item in relevant if category(item['title'],item.get('description',''))[0]]
            if samples:
                tests[0]['result']='VERIFIED_HEADLINE'
    if not samples:
        return tests,None
    cutoff = (date.fromisoformat(today)-timedelta(days=365)).isoformat()
    recent = [item for item in samples if item['date'][:10]>=cutoff[:min(10,len(item['date']))]]
    # Keep evidence for one-off and historical material without declaring an ongoing route.
    recurring = adapter in ('API','RSS') or len({item['url'] for item in valid})>=2
    sample = max(recent or samples,key=lambda item:item['date'])
    proof = dict(endpoint=endpoint,adapter=adapter,method=method,scope=recipe['scope'],
                 identity=recipe['identity'],article_path=recipe.get('article_path'),
                 parser=recipe.get('parser'),query_key=recipe.get('query_key'),
                 identity_evidence=recipe.get('identity_evidence'),
                 sample_material_url=sources.safe_url(sample['url']),
                 sample_material_title=sample['title'],sample_material_date=sample['date'],
                 teaser_evidence=sample.get('evidence','SOURCE_DESCRIPTION'))
    tests[0]['sample'] = proof
    if not recent or not recurring or recipe.get('research_only'):
        return tests,None
    if recipe.get('parser')==catalogue_cards.BRILLOUIN:
        try:
            document, status, headers, body = client.get(sample['url'])
            if (status!=200 or not scope({'url':document},recipe) or not body.startswith(b'%PDF-')
                    or headers.get('content-type','').split(';')[0]!='application/pdf'):
                tests.append(dict(endpoint=sample['url'],result='PDF_NOT_CONFIRMED'))
                return tests,None
            tests.append(dict(endpoint=sample['url'],result='OFFICIAL_PDF_VERIFIED',http=status))
        except (network.FetchError,OSError) as exc:
            tests.append(dict(endpoint=sample['url'],result=error_code(exc)))
            return tests,None
    return tests,proof


def error_code(exc):
    return str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__


def run(path, *, seconds=150, limit=24, client=None, today=None, jobs=None, checkpoint=None):
    state = json.loads(path.read_text())
    if not state.get('route_audit',{}).get('initial_fast_completed_at'):
        raise ValueError('FAST_AUDIT_NOT_COMPLETED')
    today = today or datetime.now(timezone.utc).date().isoformat()
    data = monitor.registry()
    raw = {source['source_id']:source for source in monitor.source_rows(data)+state.get('discovered',[])}
    jobs = jobs if jobs is not None else selected(state,plans(),today,limit)
    if not jobs:
        print('SOURCE_RECOVERY_NO_PLANNED_CHECKS',flush=True)
        return
    client = client or fast_audit.AuditClient()
    client.restore_policy(state)
    deadline = time.monotonic()+seconds
    recovery = state.setdefault('source_recovery',{})
    checks = recovery.setdefault('checks',{})
    recovery.setdefault('started',today)
    lanes = fast_audit.partition([(sid,config,sources.host(config['routes'][0]['endpoint']),1)
                                 for sid,config,_ in jobs],4)
    digests = {sid:digest for sid,_,digest in jobs}

    def work(lane):
        for sid,config,_,_ in lane:
            if time.monotonic()>=deadline:
                break
            tests = []
            verified = []
            for recipe in config['routes']:
                if time.monotonic()>=deadline:
                    break
                previous = next((test['sample'] for test in reversed(checks.get(sid,{}).get('attempts',[]))
                                 if test.get('endpoint')==recipe['endpoint'] and test.get('sample')
                                 and test['sample'].get('adapter') in ('API','RSS')
                                 and test['sample'].get('scope')==recipe['scope']
                                 and test['sample'].get('identity')==recipe['identity']),None)
                if previous and recipe.get('activity_endpoint'):
                    test, proof = confirm_activity(recipe,previous,client,today,deadline)
                    if test:
                        tests.append(test)
                else:
                    attempt, proof = check_route(sid,recipe,raw.get(sid,{'source_id':sid}),data,client,today,deadline)
                    tests.extend(attempt)
                    if not proof and attempt and attempt[0].get('sample',{}).get('adapter') in ('API','RSS'):
                        test, proof = confirm_activity(recipe,attempt[0]['sample'],client,today,deadline)
                        if test:
                            tests.append(test)
                if proof:
                    verified.append(proof)
            if tests:
                yield sid, tests, verified

    lock = Lock()

    def consume(lane):
        for sid, tests, verified in work(lane):
            with lock:
                old = checks.get(sid,{})
                transient = all(test['result'] in ('TIMEOUT','TimeoutError','gaierror','HTTP_429',
                                                    'HTTP_503','CRAWL_DELAY') for test in tests)
                checks[sid] = dict(recipe=digests[sid],checked=today,
                    next_check=(date.fromisoformat(today)+timedelta(days=14 if transient else 90)).isoformat(),
                    attempts=(old.get('attempts',[])+tests)[-40:],
                    status='VERIFIED' if verified else 'RESEARCH_CONTINUES')
                if verified:
                    proof = verified[0]
                    checks[sid]['route'] = dict(proof,current_status=proof['method'],
                        primary_route=proof,fallback_routes=verified[1:],last_test=today,last_success=today,
                        test_evidence=tests)
                if checkpoint is not None:
                    checkpoint(sid,checks[sid],client.requests)
                else:
                    monitor.atomic(path,state)

    with ThreadPoolExecutor(max_workers=4 if checkpoint is None else 2) as pool:
        futures = [pool.submit(consume,lane) for lane in lanes if lane]
        for future in futures:
            future.result()
    client.save_policy(state)
    recovery['requests'] = recovery.get('requests',0)+client.requests
    if checkpoint is None:
        monitor.atomic(path,state)
    print(json.dumps({'mode':'SOURCE_RECOVERY','batch':len(jobs),'checked':len(checks),
                      'confirmed':sum('route' in row for row in checks.values())}),flush=True)


def effective(state):
    result = fast_audit.effective(state.get('route_audit',{}))
    for sid, row in state.get('source_recovery',{}).get('checks',{}).items():
        if row.get('route') and result.get(sid,{}).get('current_status') not in fast_audit.SUCCESS:
            result[sid] = row['route']
    return result


def reporting(root, state):
    registry = routes.inventory(monitor.registry(),state)
    audit = state.get('route_audit',{})
    found = effective(state)
    checks = state.get('source_recovery',{}).get('checks',{})
    configured = plans()
    columns = ('ID','Название','Официальный адрес','Группа','Приоритет','Предыдущий статус',
               'Проверенные варианты и результаты','Следующий шаг','Следующая проверка',
               'Действие владельца','Платный сервис','Регистрация или разрешение')
    connected = [('ID','Название','Метод','Адрес','Проверочный материал')]
    problem = [columns]
    status = Counter()
    for sid,row in registry.items():
        saved = found.get(sid,{})
        live = state.get('sources',{}).get(sid,{})
        active = saved.get('current_status') in fast_audit.SUCCESS or live.get('active')
        if active:
            proof = saved.get('primary_route') or {}
            method = ('BIBLIOGRAPHIC' if proof.get('method')=='BIBLIOGRAPHIC'
                      else proof.get('adapter') or live.get('method') or saved.get('current_status'))
            status[method or 'OTHER'] += 1
            connected.append((sid,row['source_name'],method,proof.get('endpoint') or live.get('verified_endpoint'),
                              proof.get('sample_material_url')))
            continue
        check = checks.get(sid,{})
        recipe = configured.get(sid,{})
        attempts = [test for phase in ('results','alternative_results') for test in
                     audit.get(phase,{}).get(sid,{}).get('test_evidence',[])]+check.get('attempts',[])
        outcomes = list(dict.fromkeys(f"{test['endpoint']} [{test['result']}]" for test in attempts))
        code = saved.get('current_status','NOT_YET_TESTED')
        limited = any('ROBOTS' in t['result'] or t['result'] in ('HTTP_401','HTTP_403') for t in attempts)
        next_step = recipe.get('next_step') or {
            'NO_REGISTERED_URL':'Установить полный официальный адрес по исходной библиографической записи.',
            'DUPLICATE_DOMAIN':'Сопоставить идентификаторы с действующей записью владельца домена.',
            'HISTORICAL_ONLY':'Проверить преемника и дату последнего выпуска по архиву.',
            'MATERIAL_ONLY':'Найти оглавление или каталог, содержащий уже обнаруженную запись.',
            'OUT_OF_SCOPE_NO_SIGNAL':'Проверить по профильным публикациям принадлежность к тематике.',
        }.get(code,'Установить издателя и сопоставить известные публикации с оглавлением или репозиторием.')
        problem.append((sid,row['source_name'],next(iter(row.get('candidate_endpoints',[])),None),
                        recipe.get('group') or row.get('source_type') or row.get('stage'),row.get('priority'),
                        code,'\n'.join(outcomes),next_step,check.get('next_check'),
                        recipe.get('owner_action') or ('Запросить у владельца официальный открытый канал.' if limited else 'Уточняется'),
                        'Не установлен','Требует уточнения у владельца' if limited else 'Не установлено'))
    sources.write_xlsx(root/'lenr-recovery-problems.xlsx',problem)
    sources.write_xlsx(root/'lenr-recovery-connected.xlsx',connected)
    return dict(total=len(registry),working=len(connected)-1,remaining=len(problem)-1,
                configured=len(configured),checked=len(checks),
                recovered=sum('route' in check for check in checks.values()),methods=dict(status))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state',type=Path)
    parser.add_argument('--export',type=Path)
    args = parser.parse_args()
    if args.export:
        args.export.mkdir(parents=True,exist_ok=True)
        print(json.dumps(reporting(args.export,json.loads(args.state.read_text())),ensure_ascii=False))
    else:
        run(args.state)


if __name__=='__main__':
    main()
