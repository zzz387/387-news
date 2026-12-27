"""Small normal-mode evidence batches and publication of reviewed annotations."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import time

from . import import_records, monitor, network, routes, sources

REVIEWS = monitor.REGISTRY.parent/'reviewed'


def evidence_for(state, uid):
    normal = state.get('metadata_evidence',{}).get(uid,{})
    audit = state.get('route_audit',{}).get('metadata',{}).get(uid,{})
    if normal.get('status')=='EVIDENCE_READY':
        return normal
    if audit.get('status')=='EVIDENCE_READY':
        return audit
    return max((normal,audit),key=lambda row:row.get('last_verified',''))


def matching_location(queued, verified, doi):
    a,b = sources.safe_url(queued),sources.safe_url(verified)
    if not a or not b:
        return False
    if a==b:
        return True
    identifier = doi.lower() if isinstance(doi,str) else ''
    match = re.fullmatch(r'10\.5281/zenodo\.(\d+)',identifier)
    if not match:
        return False
    allowed = {
        ('doi.org','/'+identifier),
        ('zenodo.org','/doi/'+identifier),
        ('zenodo.org','/record/'+match[1]),
        ('zenodo.org','/records/'+match[1]),
    }
    return all(loc.startswith('https://') and
               (sources.host(loc),urlsplit(loc).path.rstrip('/').lower()) in allowed for loc in (a,b))


def reconcile_queue(state, today):
    """Consolidate exact DOI matches and fill coarse dates from matching evidence."""
    groups = defaultdict(list)
    queue = state.get('metadata_queue',{})
    counts = Counter()
    for uid,item in queue.items():
        doi = str(item.get('doi') or '').strip().casefold()
        if not monitor.DOI.fullmatch(doi):
            continue
        groups[doi].append(uid)
        proof = evidence_for(state,uid)
        previous = item.get('date') or ''
        verified = proof.get('publication_date') or ''
        if (proof.get('status')=='EVIDENCE_READY' and len(previous) in (4,7)
                and re.fullmatch(r'\d{4}-\d{2}-\d{2}',verified)
                and verified.startswith(previous+'-') and verified<=today
                and proof.get('original_title')==(item.get('original_title') or item.get('title'))
                and matching_location(item.get('url'),proof.get('canonical_url'),doi)):
            try:
                date.fromisoformat(verified)
            except ValueError:
                continue
            item['queued_date_original'] = previous
            item['date'] = verified
            counts['dates_refined'] += 1
    for uids in groups.values():
        if len(uids)<2:
            continue
        items = [queue[uid] for uid in uids]
        titles = {monitor.normal(item.get('original_title') or item['title']) for item in items}
        dates = [item['date'][:10] for item in items]
        precise = max(dates,key=len)
        if len(titles)!=1 or not all(precise.startswith(stamp) for stamp in dates):
            continue
        preferred = max(uids,key=lambda uid:(
            evidence_for(state,uid).get('status')=='EVIDENCE_READY',
            evidence_for(state,uid).get('publication_date')==queue[uid]['date'],
            len(queue[uid]['date'][:10])))
        retained = queue[preferred]
        for uid in uids:
            if uid==preferred:
                continue
            removed = queue.pop(uid)
            alternatives = {removed['url'],*removed.get('alternatives',[]),*retained.get('alternatives',[])}
            retained['alternatives'] = sorted(alternatives-{retained['url']})
            retained['discovery_sources'] = sorted({removed['source'],retained['source'],
                *removed.get('discovery_sources',[]),*retained.get('discovery_sources',[])})
            state.setdefault('editorial_duplicates',{})[uid] = dict(retained=preferred,record=removed)
            counts['duplicates_consolidated'] += 1
    return counts


def queue_summary(state):
    known = {key for article in state.get('items',{}).values() for key in monitor.keys(article)}
    totals = Counter()
    for uid, item in state.get('metadata_queue',{}).items():
        if known.intersection(monitor.keys(item)):
            totals['ALREADY_PUBLISHED'] += 1
        elif evidence_for(state,uid).get('status')=='EVIDENCE_READY':
            totals['EDITORIAL_REVIEW'] += 1
        elif urlsplit(item['url']).path.lower().endswith('.pdf'):
            totals['PDF_TEXT_OR_OCR'] += 1
        elif item.get('doi'):
            totals['ABSTRACT_LOOKUP'] += 1
        else:
            totals['ALTERNATIVE_EVIDENCE'] += 1
    return totals


def poll(state, *, client=None, seconds=180, limit=36, today=None):
    if state.get('route_audit') and not state['route_audit'].get('fast_completed_at'):
        return 0
    today = today or datetime.now(timezone.utc).date()
    queue = state.get('metadata_queue',{})
    outcomes = state.get('metadata_evidence',{})
    pending = []
    for uid in queue:
        previous = evidence_for(state,uid)
        attempts = outcomes.get(uid,{}).get('attempts',0)
        cutoff = (today-timedelta(days=2**attempts if attempts<3 else 7)).isoformat()
        if previous.get('status')!='EVIDENCE_READY' and previous.get('last_verified','')<=cutoff:
            pending.append((previous.get('last_verified',''),queue[uid].get('detected') or '',uid))
    if not pending:
        return 0
    client = client or network.Client(allow_pdf=True)
    client.restore_policy(state)
    deadline = time.monotonic()+seconds
    checked = 0
    outcomes = state.setdefault('metadata_evidence',{})
    # Reserve part of the batch for recent arrivals while the oldest checks still advance.
    recent = max(1,limit//4)
    ordered = list(dict.fromkeys([*sorted(pending,key=lambda task:task[1],reverse=True)[:recent],
                                 *sorted(pending)]))
    for _,_,uid in ordered[:limit]:
        if time.monotonic()>=deadline:
            break
        attempts = outcomes.get(uid,{}).get('attempts',0)+1
        outcomes[uid] = {**routes.metadata_evidence(queue[uid],client,today.isoformat(),ocr=True),
                         'attempts':attempts}
        checked += 1
    client.save_policy(state)
    return checked


def automatic(state, *, limit=36):
    """Approve a narrow bibliographic format from verified Russian publisher metadata."""
    data = monitor.registry()
    directory = {row['source_id']:row for row in monitor.source_rows(data)+state.get('discovered',[])}
    queue = state.get('metadata_queue',{})
    ready = sorted((uid for uid in queue if evidence_for(state,uid).get('status')=='EVIDENCE_READY'),
                   key=lambda uid:(queue[uid].get('detected') or '',uid))
    newest = max(1,limit*3//4)
    ready = list(dict.fromkeys([*reversed(ready[-newest:]),*ready]))
    known = {key for row in state.get('items',{}).values() for key in monitor.keys(row)}
    exceptions = {}
    accepted = 0
    for uid in ready:
        item = queue.get(uid)
        if not item:
            continue
        proof = evidence_for(state,uid)
        source = directory.get(item.get('source'),{})
        title = item.get('original_title') or item.get('title','')
        url = sources.safe_url(item.get('url'))
        if not isinstance(title,str) or not isinstance(item.get('title'),str) or not url:
            exceptions[uid] = 'REVIEW_INVALID_RECORD'
            continue
        if known.intersection(monitor.keys(item)):
            exceptions[uid] = 'EXISTING_PUBLICATION_MATCH'
            continue
        if (not matching_location(url,proof.get('canonical_url'),item.get('doi')) or
                proof.get('original_title')!=title or not isinstance(item.get('date'),str) or
                proof.get('publication_date')!=item.get('date')):
            exceptions[uid] = 'VERIFY_PUBLICATION_IDENTITY'
            continue
        if len(re.findall('[а-яё]',title,re.I))<12 or len(re.findall('[а-яё]',title,re.I))<=len(re.findall('[a-z]',title,re.I)):
            exceptions[uid] = 'RUSSIAN_EDITORIAL_COPY_REQUIRED'
            continue
        if (item.get('grant') or not sources.host(source.get('url')) or
                sources.host(source.get('url'))!=sources.host(url) or
                proof.get('teaser_evidence_type')!='PUBLISHER_METADATA' or
                sources.safe_url(proof.get('teaser_evidence_url'))!=url):
            exceptions[uid] = 'REVIEW_SOURCE_AND_ABSTRACT'
            continue
        level = monitor.relevance({**item,'title':title,'description':''},data,item['source'])
        if level not in ('A','B'):
            exceptions[uid] = 'REVIEW_TOPIC'
            continue
        if accepted>=limit:
            continue
        tags = [label for label,pattern in monitor.TAGS.items() if re.search(pattern,title,re.I)]
        if not tags:
            exceptions[uid] = 'REVIEW_CLASSIFICATION'
            continue
        description = (f'Публикация источника «{source["name"]}» от {item["date"][:10]}. '
                       f'По заголовку материал относится к рубрикам «{", ".join(tags)}». '
                       'По ссылке доступны сведения издателя о публикации.')
        row = {**item,'original_title':title,'title':title,'description':description,'url':url,
               'type':item.get('type') or 'Публикация источника','tags':tags,'relevance':level,
               'teaser_evidence_type':proof['teaser_evidence_type'],'teaser_evidence_url':url,
               'last_verified':proof.get('last_verified'),'annotation_origin':'BIBLIOGRAPHIC_RU'}
        try:
            import_records.merge(state,[row],clean_queue=False)
        except (ValueError,TypeError,KeyError,network.FetchError):
            exceptions[uid] = 'REVIEW_INVALID_RECORD'
            continue
        known.update(monitor.keys(row))
        del queue[uid]
        accepted += 1
    changed = exceptions!=state.get('editorial_exceptions',{})
    if changed:
        state['editorial_exceptions'] = exceptions
    return accepted,changed


def approval_rows(path):
    raw = path.read_bytes()
    value = json.loads(raw)
    if isinstance(value,dict):
        yield path.name,sha256(raw).hexdigest(),value
        return
    if not isinstance(value,list) or len(value)>50:
        raise ValueError('INVALID_EDITORIAL_BATCH')
    for index,row in enumerate(value):
        raw_row = json.dumps(row,sort_keys=True,ensure_ascii=False).encode()
        yield f'{path.name}:{index+1}',sha256(raw_row).hexdigest(),row


def approved(state, directory=REVIEWS, *, paths=None, records=None):
    """Import only a reviewed commit with identity and evidence matching the queue."""
    imported = state.setdefault('reviewed_annotations',{})
    source_ids = {row['source_id'] for row in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
    accepted = []
    entries = []
    imported_uids = []
    pending = state.get('metadata_queue',{})
    if records is None:
        records = (entry for path in sorted(directory.glob('*.json') if paths is None else paths)
                   for entry in approval_rows(path))
    for name,digest,value in records:
        if name in imported:
            if imported[name]!=digest:
                raise ValueError(f'APPROVED_ANNOTATION_CHANGED {name}')
            continue
        if not isinstance(value,dict):
            raise ValueError(f'INVALID_ANNOTATION {name}')
        row = dict(value)
        uid = row.pop('queue_id',None)
        queued = pending.get(uid)
        proof = evidence_for(state,uid)
        if not queued or proof.get('status')!='EVIDENCE_READY' or row.get('source') not in source_ids:
            raise ValueError(f'UNVERIFIED_ANNOTATION {name}')
        expected = {'url':'canonical_url','original_title':'original_title',
                    'date':'publication_date','teaser_evidence_type':'teaser_evidence_type',
                    'teaser_evidence_url':'teaser_evidence_url'}
        if any(row.get(field)!=proof.get(ref) or not row.get(field) for field,ref in expected.items()):
            raise ValueError(f'EVIDENCE_MISMATCH {name}')
        common = set(monitor.keys(row)) & set(monitor.keys(queued))
        if not any(not key.startswith('title:') for key in common):
            raise ValueError(f'PUBLICATION_IDENTITY_MISMATCH {name}')
        if not row.get('description','').strip() or len(row['description'])>500:
            raise ValueError(f'INVALID_TEASER_SIZE {name}')
        provenance = ('country','language','discovery_source','discovery_sources','discovery_method',
                      'discovery_endpoint','historical','origin','detected','alternatives')
        entries.append({**{key:queued[key] for key in provenance if key in queued},**row})
        accepted.append((name,digest))
        imported_uids.append(uid)
    changes = import_records.merge(state,entries,clean_queue=False,strong_identity=True) if entries else 0
    for uid in set(imported_uids):
        del pending[uid]
        changes += 1
    imported.update(accepted)
    return len(accepted),changes


def import_approvals(state, directory=REVIEWS):
    """Keep a stale or malformed committed approval from stopping the batch."""
    counts = Counter()
    errors = {}
    for path in sorted(directory.glob('*.json')):
        try:
            entries = list(approval_rows(path))
        except (ValueError,TypeError,KeyError,AttributeError,OSError,network.FetchError) as exc:
            errors[path.name] = type(exc).__name__
            continue
        for entry in entries:
            try:
                received,changes = approved(state,records=[entry])
            except (ValueError,TypeError,KeyError,AttributeError,OSError,network.FetchError) as exc:
                errors[entry[0]] = type(exc).__name__
                continue
            counts.update(received=received,changes=changes)
    changed = errors!=state.get('editorial_approval_errors',{})
    if changed:
        state['editorial_approval_errors'] = errors
    return counts['received'],counts['changes'],changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--check-evidence',action='store_true')
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    received,changes,approval_errors_changed = import_approvals(state)
    reconciled = reconcile_queue(state,datetime.now(timezone.utc).date().isoformat())
    checked = poll(state) if args.check_evidence else 0
    automatic_count,exceptions_changed = automatic(state)
    if received or checked or reconciled or automatic_count or exceptions_changed or approval_errors_changed:
        state['updated_at'] = datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    print(json.dumps(dict(approved=received,automatic=automatic_count,changes=changes,evidence_checked=checked,
                          reconciled=reconciled,
                          pending=len(state.get('metadata_queue',{})))),flush=True)


if __name__=='__main__':
    main()
