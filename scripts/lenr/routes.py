"""Resumable public route qualification, independent of the daily retry schedule."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import json
from math import ceil
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote, urlsplit

from . import monitor, network, parse, sources

CONFIG = monitor.REGISTRY.parent / 'source-routes.json'
FIELDS = ('rss_url', 'api_url', 'news_url', 'funding_endpoint', 'monitor_url',
          'endpoint', 'sitemap_url', 'archive_url', 'fallback_url', 'url')
BIBLIOGRAPHIC = {'api.crossref.org', 'api.openalex.org', 'api.datacite.org',
                 'www.ebi.ac.uk', 'export.arxiv.org', 'ntrs.nasa.gov', 'api.openaire.eu'}


def seed(data, state):
    rows = {}
    for source in monitor.source_rows(data) + state.get('discovered', []):
        sid = source['source_id']
        domain = sources.host(source.get('url'))
        endpoints = list(dict.fromkeys(url for value in (source.get(k) for k in FIELDS)
                                       if (url := sources.safe_url(value))))
        identifiers = {'JCMNS': ['2227-3123'], 'NC': ['2041-1723'], 'NAT': ['1476-4687']}.get(sid, [])
        queries = [f'site:{domain} "{term}"' for term in ('LENR', 'cold fusion', 'холодный синтез',
                                                          '低エネルギー核反応', '低能核反应')] if domain else []
        rows[sid] = dict(source_name=source['name'], canonical_domain=domain,
                         alternative_domains=sorted({sources.host(x) for x in source.get('historic_site_aliases', [])
                                                     if sources.host(x) and sources.host(x)!=domain}),
                         official_domains=sorted({host for value in (source.get('endpoint'),source.get('news_url'))
                                                  if (host:=sources.host(value))}),
                         source_type=source.get('source_type') or source.get('category'),
                         priority=source.get('priority') or 'P3', stage=source.get('stage'),
                         relevant_topics=source.get('specialization') or source.get('filter_query'),
                         primary_route=None, fallback_routes=[], adapter=None, endpoint=None,
                         search_queries=queries, author_queries=[], organization_queries=[],
                         issn=identifiers, doi_prefixes=[], monitoring_interval=source.get('cadence_days') or 7,
                         access_requirements=source.get('auth'), last_test=None, last_success=None,
                         test_evidence=[], sample_material_url=None, sample_material_title=None,
                         teaser_evidence=None, current_status='NOT_YET_TESTED',
                         candidate_endpoints=endpoints)
    return rows


def inventory(data, state):
    rows = seed(data, state)
    if CONFIG.exists():
        configured = json.loads(CONFIG.read_text())['sources']
        for sid, row in rows.items():
            manual = configured.get(sid, {})
            for key in ('search_queries','author_queries','organization_queries','issn','doi_prefixes'):
                row[key] = manual.get(key, row[key])
            row['candidate_endpoints'] = list(dict.fromkeys(
                row['candidate_endpoints'] + manual.get('candidate_endpoints', [])))
    known = {}
    for sid,row in rows.items():
        if not sid.startswith('RESERVE:'):
            known.setdefault(row['canonical_domain'],[]).append(sid)
    for reserve in data['reference_hosts']:
        domain = reserve['host_group']
        link = sources.safe_url(reserve.get('example_url'))
        loc = sources.safe_url(reserve.get('url'))
        matched = sorted(set(known.get(domain,[])+known.get(sources.host(loc) or '',[])))
        rows['RESERVE:'+domain] = dict(source_name=domain, canonical_domain=domain,
                                      priority='P3', stage='RESERVE',
                                      candidate_endpoints=[x for x in (loc, link) if x],
                                      duplicate_domain=bool(matched), matched_source_ids=matched, reference_url=link,
                                      reference_types=reserve.get('link_types',{}))
    return rows


def method_for(endpoint):
    return 'BIBLIOGRAPHIC' if urlsplit(endpoint).hostname in BIBLIOGRAPHIC else 'DIRECT'


def fetch(client, loc):
    # The daily client validates robots, every redirect, DNS and MIME.
    target = monitor.channel_url(loc, '2025-01-01') if loc.startswith('http://') else loc
    accept = network.accept_headers(target)
    return client.get(target,accept) if accept else client.get(target)


def read(client, loc, *, fetched=None):
    end, status, headers, body = fetched if fetched is not None else fetch(client,loc)
    content_type = headers.get('content-type','')
    if content_type.split(';')[0].lower()=='application/pdf':
        return end, status, [], [], 'PDF'
    found, children, adapter = parse.parse(body, end, content_type)
    return end, status, found, children, adapter


def candidate(item, today):
    return bool(item.get('title') and item.get('date') and item['date'][:10] <= today
                and sources.safe_url(item.get('url')))


def listing_endpoint(endpoint):
    path = urlsplit(endpoint).path.lower()
    return not re.search(r'/20\d\d/\d{1,2}/|/(?:articles?|citations|thread)/[^/]+/?$|\.pdf$',path)


def audit_source(sid, row, data, source, status, client, today, deadline):
    endpoints = row['candidate_endpoints']
    previous = status.get('verified_endpoint')
    repeats = [previous] if previous and listing_endpoint(previous) else []
    # Journal scope associates bibliographic records with the publisher by ISSN.
    for issn in row.get('issn',[]):
        query = '?rows=30&query.bibliographic=low+energy+nuclear+reactions'
        if sid=='JCMNS':
            query = '?rows=30'
        repeats.append(f'https://api.crossref.org/journals/{issn}/works{query}')
    queue = [(loc,None) for loc in dict.fromkeys(repeats+endpoints)]
    tests, verified, sample_proof = [], [], None
    redirected_reserve = False
    seen = set()
    while queue and len(seen)<6 and time.monotonic()<deadline:
        loc, parent = queue.pop(0)
        safe = sources.safe_url(loc)
        if not safe or safe in seen:
            continue
        seen.add(safe)
        try:
            end, http, found, children, adapter = read(client,safe)
            valid = [item for item in found if candidate(item,today)]
            canonical = row.get('canonical_domain')
            if canonical and method_for(end)=='DIRECT':
                verified_domains = {canonical,*row.get('alternative_domains',[]),*row.get('official_domains',[])}
                valid = [item for item in valid if sources.host(item['url']) in verified_domains]
            related = [item for item in valid if monitor.relevance(item,data,sid) or monitor.grant_candidate(item,source)]
            tests.append(dict(endpoint=safe,final_url=sources.safe_url(end),adapter=adapter,http=http,dated=len(valid),relevant=len(related),
                              result='RELEVANT_SAMPLE' if related else 'DATED_METADATA' if valid else 'NO_PUBLICATION_METADATA'))
            # A single HTML article qualifies its listing parent only if the
            # parent actually linked to it during this very audit.
            collection = adapter in ('RSS','API') or len({i['url'] for i in valid})>=2
            durable = safe if collection and (adapter in ('API','RSS') or listing_endpoint(safe)) else parent
            foreign_reserve = row['stage']=='RESERVE' and sources.host(end)!=row.get('canonical_domain')
            redirected_reserve |= foreign_reserve
            if foreign_reserve:
                durable = None
            if related:
                sample = max(related,key=lambda item: (bool(item.get('description')), item['date']))
                proof = dict(endpoint=durable or safe, adapter='HTML' if durable==parent and parent else adapter,
                             method=method_for(durable or safe), sample_material_url=sources.safe_url(sample['url']),
                             sample_material_title=sample['title'], sample_material_date=sample['date'],
                             latest_dated_record=max(record['date'] for record in valid),
                             teaser_evidence='SOURCE_DESCRIPTION' if sample.get('description') else None)
                if durable and proof['endpoint'] not in {p['endpoint'] for p in verified}:
                    verified.append(proof)
                sample_proof = sample_proof or proof
            if len(verified)>=2:
                break
            if not parent and listing_endpoint(safe) and not (adapter=='SITEMAP' and safe.endswith('.pdf')):
                same = [link for link in children if sources.host(link)==sources.host(end)
                        and sources.safe_url(link) and sources.safe_url(link)!=safe]
                # Prioritize feed/dated links. A generic home URL is not the
                # enduring route when it only links to a news landing page.
                same.sort(key=lambda link: not bool(re.search(r'/20\d\d/|feed|rss|\.xml',link,re.I)))
                queue = [(link,safe) for link in dict.fromkeys(same[:2])]+queue
        except network.FetchError as exc:
            tests.append(dict(endpoint=safe,result=str(exc)))
        except (OSError,ValueError,TypeError,AttributeError,KeyError,IndexError,parse.XML.ParseError,network.http.client.HTTPException) as exc:
            tests.append(dict(endpoint=safe,result=type(exc).__name__))
    result = dict(last_test=today,test_evidence=tests,primary_route=None,fallback_routes=[],
                  sample_material_url=None,sample_material_title=None,teaser_evidence=None,
                  current_status='ROUTE_UNCONFIRMED',last_success=None,adapter=None,endpoint=None)
    if not tests:
        return None
    if sample_proof:
        result.update({k:sample_proof[k] for k in ('sample_material_url','sample_material_title','teaser_evidence')})
    if row.get('duplicate_domain'):
        result['current_status']='DUPLICATE_DOMAIN'
    elif row['stage']=='OUT_OF_SCOPE':
        result['current_status']='OUT_OF_SCOPE_REVIEW' if sample_proof else 'OUT_OF_SCOPE_NO_SIGNAL'
    elif verified:
        latest = verified[0]['latest_dated_record']
        recent = (datetime.fromisoformat(today)-timedelta(days=365)).date().isoformat()
        recurring = latest[:10]>=recent[:min(len(latest),10)]
        result.update(primary_route=verified[0],fallback_routes=verified[1:],
                      endpoint=verified[0]['endpoint'],adapter=verified[0]['adapter'],
                      current_status=verified[0]['method'] if recurring else 'HISTORICAL_ONLY',
                      last_success=today)
    elif redirected_reserve:
        result['current_status']='RESERVE_REDIRECT_REVIEW'
        result['manual_task']=dict(url=endpoints[0],interval_days=30,
                                   instruction='Установить связь исходного домена с владельцем адреса перенаправления.')
    elif sample_proof:
        result['current_status']='MATERIAL_ONLY'
    elif all(t['result'] in ('HTTP_401','HTTP_403','ROBOTS_DENIED') for t in tests):
        result['current_status']='ACCESS_RESTRICTED'
    elif row.get('reference_url') and row['stage']=='RESERVE':
        result['current_status']='RESERVE_REFERENCE_UNCONFIRMED'
    else:
        result['manual_task']=dict(url=endpoints[0] if endpoints else None,
                                   interval_days=30, instruction='Проверить раздел публикаций и наличие датированной тематической записи. Сверить официальный канал и условия доступа.')
    return result


def bounded_ocr(body):
    """Render only page one from the already downloaded, validated PDF."""
    try:
        page = subprocess.run(['pdftoppm','-f','1','-l','1','-scale-to','1600','-png','-singlefile'],
                              input=body,capture_output=True,timeout=6,check=True)
        if not page.stdout.startswith(b'\x89PNG') or len(page.stdout)>6_000_000:
            return ''
        text = subprocess.run(['tesseract','stdin','stdout','-l','eng'],
                              input=page.stdout,capture_output=True,timeout=8,check=True,
                              env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    except (OSError,subprocess.SubprocessError):
        return ''
    return text.stdout[:100_000].decode('utf-8','replace')


def abstract_text(text, title):
    abstract = re.search(r'(?im)^\s*(?:abstract|аннотация)\s*[:.—-]?\s*(.{100,2000}?)(?=\n\s*\n|\Z)',
                         text,re.S)
    tokens = re.findall(r'\w+',monitor.normal(title))[:10]
    if abstract and len(tokens)>=3 and ' '.join(tokens) in ' '.join(re.findall(r'\w+',monitor.normal(text))):
        return ' '.join(abstract[1].split())
    return ''


def abstract_matches(text, title):
    return bool(abstract_text(text,title))


def pdf_excerpt(body, title, *, ocr=False):
    """Require a visible abstract and a title match before accepting a PDF."""
    if not body.startswith(b'%PDF-'):
        return None, ''
    try:
        result = subprocess.run(['pdftotext','-f','1','-l','2','-enc','UTF-8','-','-'],
                                input=body,capture_output=True,timeout=6,check=True)
    except (OSError,subprocess.SubprocessError):
        return None, ''
    text = result.stdout[:100_000].decode('utf-8','replace')
    excerpt = abstract_text(text,title)
    if excerpt:
        return 'OPEN_PDF_ABSTRACT', excerpt
    if ocr and not text.strip():
        excerpt = abstract_text(bounded_ocr(body),title)
        if excerpt:
            return 'OPEN_PDF_OCR_ABSTRACT', excerpt
    return None, ''


def pdf_evidence(body, title, *, ocr=False):
    return pdf_excerpt(body,title,ocr=ocr)[0]


def repository_version(body, endpoint, doi):
    if sources.host(endpoint) not in {'api.datacite.org','zenodo.org'} or not doi.startswith('10.5281/zenodo.'):
        return {}
    payload = json.loads(body)
    if sources.host(endpoint)=='api.datacite.org':
        attributes = payload.get('data',{}).get('attributes',{})
        descriptions = attributes.get('descriptions') or []
        abstract = next((entry.get('description') for entry in descriptions if isinstance(entry,dict)
                         and entry.get('descriptionType')=='Abstract'),None)
        related = attributes.get('relatedIdentifiers') or []
        parents = [entry.get('relatedIdentifier','').lower() for entry in related if isinstance(entry,dict)
                   and entry.get('relationType')=='IsVersionOf' and entry.get('relatedIdentifierType')=='DOI']
    else:
        parents = [payload.get('conceptdoi') or '']
        abstract = payload.get('metadata',{}).get('description')
    if not isinstance(abstract,str) or not parse.plain(abstract):
        return {}
    return dict(concept_dois=sorted({parent for parent in parents
                                    if parent!=doi and re.fullmatch(r'10\.5281/zenodo\.\d+',parent)}),
                abstract_sha256=sha256(monitor.normal(parse.plain(abstract)).encode()).hexdigest())


def metadata_evidence(record, client, today, *, ocr=False, minimal=False):
    loc = record.get('url')
    doi = record.get('doi')
    providers = []
    if isinstance(doi,str) and monitor.DOI.fullmatch(doi):
        zenodo_id = re.fullmatch(r'10\.5281/zenodo\.(\d+)',doi,re.I)
        if zenodo_id:
            providers.append(('https://api.datacite.org/dois/'+quote(doi,safe=''), 'BIBLIOGRAPHIC_ABSTRACT'))
            providers.append(('https://zenodo.org/api/records/'+zenodo_id[1], 'BIBLIOGRAPHIC_ABSTRACT'))
        else:
            providers.append(('https://api.crossref.org/works/'+quote(doi,safe=''), 'BIBLIOGRAPHIC_ABSTRACT'))
            providers.append(('https://api.datacite.org/dois/'+quote(doi,safe=''), 'BIBLIOGRAPHIC_ABSTRACT'))
    if sources.safe_url(loc):
        providers.append((loc,'PUBLISHER_METADATA'))
    for endpoint, evidence_type in providers:
        try:
            end, _, headers, body = client.get(endpoint)
            mime = headers.get('content-type','')
            if mime.split(';')[0].lower()=='application/pdf':
                if endpoint==loc and sources.host(endpoint)==sources.host(end) and candidate(record,today):
                    basis,excerpt = pdf_excerpt(body,record['title'],ocr=ocr)
                else:
                    basis = None
                if basis:
                    return dict(teaser_evidence_type=basis,teaser_evidence_url=sources.safe_url(end),
                                original_title=record['title'],publication_date=record['date'],
                                canonical_url=sources.safe_url(end),last_verified=today,status='EVIDENCE_READY',
                                editorial_excerpt=excerpt[:1600])
                continue
            rows, _, _ = parse.parse(body,end,mime)
            if minimal and endpoint==loc and sources.host(endpoint)==sources.host(end) and 'html' in mime:
                doc=parse.Document()
                doc.feed(parse.decode(body,mime))
                title=doc.meta.get('citation_title') or doc.meta.get('og:title') or doc.meta.get('dc.title')
                if title and not rows and urlsplit(end).path not in ('','/'):
                    rows=[parse.record(title,end,None,doc.meta.get('og:description',''))]
        except (network.FetchError,OSError,ValueError,TypeError,AttributeError,KeyError,parse.XML.ParseError,network.http.client.HTTPException):
            continue
        for item in rows:
            same_doi = doi and (item.get('doi') or '').lower()==doi.lower()
            same_title = monitor.normal(item['title']) == monitor.normal(record.get('original_title') or record['title'])
            match = same_title and (same_doi if evidence_type=='BIBLIOGRAPHIC_ABSTRACT' else
                                    (same_doi or not (doi and item.get('doi'))))
            if minimal and match and sources.safe_url(item.get('url')):
                if not same_doi and (endpoint!=loc or sources.host(loc)!=sources.host(item['url'])):
                    continue
                return dict(teaser_evidence_type='CATALOGUE_RECORD',teaser_evidence_url=sources.safe_url(endpoint),
                            original_title=item['title'], publication_date=item.get('date'),
                            canonical_url=loc if not same_doi else item['url'],
                            identity_doi=doi.casefold() if same_doi else None,
                            last_verified=today,status='IDENTITY_READY',editorial_excerpt=item['description'][:1600])
            if candidate(item,today) and match and len(item.get('description',''))>=100:
                version = repository_version(body,endpoint,doi) if same_doi and evidence_type=='BIBLIOGRAPHIC_ABSTRACT' else {}
                return dict(teaser_evidence_type=evidence_type,teaser_evidence_url=sources.safe_url(endpoint),
                            original_title=item['title'],publication_date=item['date'],
                            canonical_url=sources.safe_url(item['url']),last_verified=today,
                            status='EVIDENCE_READY',editorial_excerpt=item['description'][:1600],**version)
    return dict(status='WAITING_FOR_EVIDENCE',last_verified=today)


def run(path, *, seconds=420, batch=70, new=False):
    data = monitor.registry()
    state = json.loads(path.read_text())
    rows = inventory(data,state)
    check = state.get('route_audit')
    if new or not check:
        check = dict(started_at=datetime.now(timezone.utc).isoformat(),
                     ids=list(rows),metadata_ids=list(state.get('metadata_queue',{})),
                     results={},metadata={},requests=0)
        state['route_audit'] = check
    if check.get('completed_at'):
        return check
    client = network.Client(allow_pdf=True)
    client.restore_policy(state)
    deadline = time.monotonic()+seconds
    today = datetime.now(timezone.utc).date().isoformat()
    raw = {s['source_id']:s for s in monitor.source_rows(data)+state.get('discovered',[])}
    requests = 0
    def save():
        nonlocal requests
        check['requests'] += client.requests-requests
        requests = client.requests
        client.save_policy(state)
        monitor.atomic(path,state)
    remaining = [sid for sid in check['ids'] if sid not in check['results']]
    remaining.sort(key=lambda sid: (rows.get(sid,{}).get('stage')=='RESERVE',
                                    rows.get(sid,{}).get('priority')!='P1'))
    # Reserve time for the metadata backlog on each pass.
    source_deadline = deadline - min(90, seconds/5)
    for sid in remaining[:batch]:
        if time.monotonic()>=source_deadline:
            break
        if sid not in rows:
            check['results'][sid] = dict(current_status='REMOVED_FROM_REGISTRY',last_test=today)
        else:
            proof = audit_source(sid,rows[sid],data,raw.get(sid,{'source_id':sid}),
                                 state.get('sources',{}).get(sid,{}),client,today,source_deadline)
            if proof is None:
                if not rows[sid]['candidate_endpoints']:
                    check['results'][sid] = dict(current_status='NO_REGISTERED_URL')
                continue
            check['results'][sid] = proof
        save()
    pending = [uid for uid in check['metadata_ids'] if uid not in check['metadata']]
    for uid in pending[:20]:
        if time.monotonic()>=deadline:
            break
        record = state.get('metadata_queue',{}).get(uid)
        check['metadata'][uid] = metadata_evidence(record,client,today) if record else {'status':'RESOLVED'}
        save()
    if len(check['results'])==len(check['ids']) and len(check['metadata'])==len(check['metadata_ids']):
        check['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print(json.dumps(progress(check),ensure_ascii=False),flush=True)
    return check


def progress(check):
    return dict(sources_tested=sum(bool(row.get('test_evidence')) for row in check['results'].values()),
                sources_accounted=len(check['results']),sources_total=len(check['ids']),
                by_status=dict(Counter(r['current_status'] for r in check['results'].values())),
                metadata=dict(Counter(r['status'] for r in check['metadata'].values())),
                metadata_total=len(check['metadata_ids']),requests=check['requests'],
                completed_at=check.get('completed_at'))


def review_task(row, result, followup):
    status = result['current_status']
    if status in ('DIRECT','BIBLIOGRAPHIC') or status in ('DUPLICATE_DOMAIN','REMOVED_FROM_REGISTRY'):
        return None
    deferred = ('TIMEOUT','TimeoutError','gaierror','HTTP_429','HTTP_503','CRAWL_DELAY','TLS_ERROR')
    tests = followup.get('test_evidence') or result.get('test_evidence') or []
    limited = status=='ACCESS_RESTRICTED' or any(test['result'].startswith(('ROBOTS_', 'HTTP_401','HTTP_403')) for test in tests)
    schedule = 30
    if limited:
        note = 'Проверить условия доступа к указанному адресу. Для автоматического сбора нужен официально разрешённый RSS, API или согласие владельца источника.'
    elif status=='NO_REGISTERED_URL':
        note = 'Установить официальный адрес источника и документировать его связь с названием в реестре.'
    elif status=='HISTORICAL_ONLY':
        schedule = 90
        note = 'Проверить дату последней записи на архивном адресе и наличие официального нового раздела.'
    elif tests and all(test['result'] in deferred for test in tests):
        schedule = 7
        note = 'Повторить проверку в новом окне с учётом Retry-After и crawl delay.'
    elif status=='MATERIAL_ONLY':
        note = 'Проверить раздел публикаций первоисточника. Датированный отдельный материал найден, поток пока не подтверждён.'
    else:
        note = (followup.get('manual_task') or result.get('manual_task') or {}).get(
            'instruction','Проверить официальный раздел публикаций, его новые записи и разрешённые каналы обновления.')
    checked = followup.get('last_test') or result.get('last_test')
    due = (datetime.fromisoformat(checked)+timedelta(days=schedule)).date().isoformat() if checked else None
    loc = (followup.get('manual_task') or result.get('manual_task') or {}).get('url')
    if not loc:
        loc = next((v for v in row.get('candidate_endpoints',[]) if v),None)
    return dict(url=loc,interval_days=schedule,next_review=due,instruction=note)


def export(root, state):
    rows = inventory(monitor.registry(),state)
    audit = state.get('route_audit')
    from .fast_audit import next_phase
    from .source_recovery import effective
    effective_routes = effective(state)
    for sid, result in effective_routes.items():
        if sid in rows:
            rows[sid].update(result)
            alternative = audit.get('alternative_results',{}).get(sid)
            if alternative:
                rows[sid]['alternative_check'] = alternative
            reviewed = review_task(rows[sid],result,alternative or {})
            if reviewed:
                rows[sid]['manual_task'] = reviewed
            rows[sid]['monitoring_mode'] = (result.get('adapter') if result['current_status']=='DIRECT'
                                            and result.get('adapter') in ('RSS','API') else result['current_status'])
    root.mkdir(exist_ok=True,parents=True)
    report = dict(progress=progress(audit) if audit else None,sources=rows)
    if audit and audit.get('fast_batches'):
        last = audit['fast_batches'][-1]
        totals = report['progress']
        audited = [batch for batch in audit['fast_batches'][-4:] if batch.get('counts',{}).get('results')]
        first_per_batch = (sum(batch['counts']['results'] for batch in audited)/len(audited)) if audited else 0
        remaining = totals['sources_total']-totals['sources_accounted']
        from .enrichment import evidence_for
        queue = state.get('metadata_queue',{})
        focus = audit.get('focus',{})
        totals.update(evidence_ready_pending=sum(evidence_for(state,uid).get('status')=='EVIDENCE_READY' for uid in queue),
                      focus_total=len(focus.get('ids',[])),focus_checked=len(focus.get('results',{})),
                      by_status=dict(Counter(row['current_status'] for row in effective_routes.values())),
                      forecast_first_minutes=15*ceil(remaining/first_per_batch) if first_per_batch and remaining else None,
                      stalled=len(audit['fast_batches'])>=3 and not any(batch['progress'] for batch in audit['fast_batches'][-3:]),
                      mode='NORMAL_MONITORING' if audit.get('fast_completed_at') else 'FAST_AUDIT',
                      phase=next_phase(audit),last_batch=last,
                      alternatives_total=len(audit.get('alternative_ids',[])),
                      alternatives_checked=len(audit.get('alternative_results',{})),
                      routes_confirmed=sum(row['current_status'] in ('DIRECT','BIBLIOGRAPHIC')
                                           for row in effective_routes.values()),
                      errors=dict(Counter(t['result'] for row in (*audit['results'].values(),*audit.get('alternative_results',{}).values())
                                          for t in row.get('test_evidence',[]) if t['result'] not in
                                          ('RELEVANT_SAMPLE','DATED_METADATA'))))
    monitor.atomic(root/'lenr-routes.json',report)
    flattened = []
    fields = ['source_id'] + sorted(set().union(*(row.keys() for row in rows.values())))
    for sid, row in rows.items():
        values = [sid] + [json.dumps(row[k],ensure_ascii=False) if isinstance(row.get(k),(list,dict)) else row.get(k)
                          for k in fields[1:]]
        flattened.append(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in values])
    with (root/'lenr-routes.csv').open('w',newline='',encoding='utf-8-sig') as file:
        csv.writer(file).writerows([fields,*flattened])
    sources.write_xlsx(root/'lenr-routes.xlsx',[fields,*flattened])
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--seed',action='store_true')
    parser.add_argument('--new',action='store_true')
    parser.add_argument('--seconds',type=int,default=420)
    parser.add_argument('--batch',type=int,default=70)
    parser.add_argument('--export',type=Path)
    args = parser.parse_args()
    if args.seed:
        monitor.atomic(CONFIG,{'sources':seed(monitor.registry(),json.loads(args.state.read_text()))})
    elif args.export:
        export(args.export,json.loads(args.state.read_text()))
    else:
        run(args.state,seconds=args.seconds,batch=args.batch,new=args.new)


if __name__=='__main__':
    main()
