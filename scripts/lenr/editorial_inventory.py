"""Reconcile editorial queues and emit counts or a machine-readable working list."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from statistics import median

from . import editorial_policy, enrichment, monitor, radar

TERMINAL = {'PUBLISHED', 'EXCLUDED', 'DUPLICATE', 'CONSOLIDATED'}
NEXT_ACTION = {
    'VERIFY_LISTED_REVISION': 'Compare the current public record, date and identifiers before editing',
    'VERIFY_PUBLICATION_IDENTITY': 'Resolve the exact DOI or canonical publisher record and verify the date',
    'REVIEW_SOURCE_AND_ABSTRACT': 'Find an authoritative abstract or sufficient specifically attributable metadata',
    'REVIEW_PUBLICATION_VERSION': 'Compare canonical version IDs and abstract hashes',
    'REVIEW_TOPIC': 'Check substantive LENR context in the source evidence',
    'EDITORIAL_HOLD': 'Check the existing editorial decision and author attribution',
    'EXISTING_PUBLICATION_MATCH': 'Resolve conflicting identity before linking to the existing record',
    'REVIEW_INVALID_RECORD': 'Correct missing or invalid bibliographic metadata',
    'WAITING_FOR_EVIDENCE': 'Retry the verified metadata routes on the eligibility date',
    'READY': 'Run the editorial pass',
}


def timestamp(value):
    try:
        value = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return value.replace(tzinfo=value.tzinfo or timezone.utc)


def inventory(state):
    parents, sources, records = {}, defaultdict(list), defaultdict(list)

    def root(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            key = parents[key]
        return key

    def link(left, right):
        parents[root(right)] = root(left)

    for name in ('items', 'metadata_queue', 'metadata_evidence', 'route_audit.metadata',
                 'editorial_exceptions', 'editorial_withheld', 'editorial_revisions',
                 'editorial_decisions', 'reviewed_metadata', 'reviewed_annotations',
                 'radar.decisions', 'radar.identity', 'editorial_duplicates'):
        branch, _, nested = name.partition('.')
        values = state.get(branch, {})
        if nested:
            values = values.get(nested, {})
        for uid, value in values.items():
            sources[uid].append(name)
            if not isinstance(value, dict):
                root(uid)
                continue
            row = value.get('record', value)
            record = {**row, 'url': row.get('url') or row.get('canonical_url'),
                      'title': row.get('title') or row.get('original_title') or ''}
            if record['url']:
                records[uid].append(record)
                for key in monitor.keys(record):
                    if (not key.startswith('title:') and
                            (not key.startswith('url:') or key[4:])):
                        link(uid, key)
            if alias := value.get('radar_listed') or value.get('retained'):
                link(alias, uid)
            root(uid)
    groups = defaultdict(list)
    for uid in sources:
        groups[root(uid)].append(uid)
    items, queue = state.get('items', {}), state.get('metadata_queue', {})
    for ids in groups.values():
        stored = [uid for uid in ids if uid in items]
        queued = [uid for uid in ids if uid in queue]
        if not (stored or queued or any(records[uid] for uid in ids)
                or any(uid in state.get('editorial_withheld', {}) for uid in ids)):
            continue
        identified = []
        proofs = []
        for uid in ids:
            proof = enrichment.evidence_for(state, uid)
            identity = state.get('radar', {}).get('identity', {}).get(uid, {})
            proofs.extend((proof, identity))
            if any(radar.identity(row, candidate) for row in records[uid] for candidate in (proof, identity)):
                identified.append(uid)
        exceptions = state.get('editorial_exceptions', {})
        reasons = {exceptions[uid] for uid in ids if uid in exceptions}
        active_hold = [hold for uid in ids if (hold := state.get('editorial_withheld', {}).get(uid))
                       and hold.get('decision') not in TERMINAL and hold.get('reason') not in ('OUT_OF_SCOPE', 'DUPLICATE_VERSION')]
        reasons.update(str(hold.get('justification') or hold.get('reason')) for hold in active_hold)
        pending = [uid for uid in stored if items[uid].get('annotation') == 'PENDING_ENRICHMENT'
                   and not items[uid].get('editor_hidden')]
        ready = any(enrichment.evidence_for(state, uid).get('status') == 'EVIDENCE_READY' for uid in queued)
        if queued and not reasons:
            reasons.add('READY' if ready else 'WAITING_FOR_EVIDENCE')
        uid = min(stored or queued or ids)
        record = items.get(uid) or queue.get(uid) or next((r for aid in ids for r in records[aid]), {})
        title = record.get('original_title') or record.get('title') or ''
        next_checks = []
        for qid in queued:
            evidence = state.get('metadata_evidence', {}).get(qid, {})
            last = timestamp(evidence.get('excerpt_checked') or evidence.get('last_verified'))
            if last:
                next_checks.append((last + timedelta(days=2**min(3, evidence.get('attempts', 0))
                                        if evidence.get('attempts', 0)<3 else 7)).date().isoformat())
            retry = state.get('radar', {}).get('identity', {}).get(qid, {}).get('next_check')
            if retry:
                next_checks.append(retry)
        yield dict(id=uid, aliases=sorted(ids), card_ids=sorted(stored), queue_ids=sorted(queued),
                   title=title if not editorial_policy.RESTRICTED.search(title) else None,
                   url=record.get('url') if not editorial_policy.RESTRICTED.search(title) else None,
                   date=record.get('date'), statuses=sorted({name for aid in ids for name in sources[aid]}),
                   evidence_ready=ready, identity_confirmed=bool(identified),
                   original_abstract=any(bool(p.get('editorial_excerpt')) for p in proofs),
                   russian_title=bool(record.get('title_ru') or re.search('[а-яё]{3,}', record.get('title') or '', re.I)),
                   russian_annotation=record.get('annotation')=='RUSSIAN_ATTRIBUTED',
                   relevance=record.get('editorial_category'), method=record.get('editorial_method') or 'unknown',
                   visible_policy=any(not items[k].get('editor_hidden') for k in stored),
                   pending_enrichment=bool(pending), active_hold=bool(active_hold),
                   reasons=sorted(reasons), checks=sorted({p['status'] for p in proofs if p.get('status')}),
                   next_retry=min(next_checks, default=None),
                   next_action=sorted({NEXT_ACTION.get(r,'Review the recorded decision and missing evidence') for r in reasons}),
                   browser_display=None)


def summary(state, *, now=None):
    rows = list(inventory(state))
    queue = state.get('metadata_queue', {})
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=1)
    result = Counter()
    result.update(discovered=len(rows), identified=sum(row['identity_confirmed'] for row in rows),
                  ready=sum(row['evidence_ready'] for row in rows),
                  with_original_abstract=sum(row['original_abstract'] for row in rows),
                  unique_pending=sum(bool(row['pending_enrichment'] or row['queue_ids'] or row['active_hold']
                                          or row['reasons']) for row in rows),
                  queued=len(queue), queued_visible=sum(bool(row['queue_ids'] and row['visible_policy']) for row in rows),
                  ready_queue=sum(enrichment.evidence_for(state, uid).get('status')=='EVIDENCE_READY' for uid in queue),
                  pending_enrichment=sum(row.get('annotation')=='PENDING_ENRICHMENT' and not row.get('editor_hidden')
                                         for row in state.get('items', {}).values()),
                  exceptions=len(state.get('editorial_exceptions', {})),
                  held=sum(row['active_hold'] for row in rows))
    result['waiting_queue'] = result['queued'] - result['ready_queue']
    delays, ready_ages = [], []
    for item in state.get('items', {}).values():
        if item.get('editor_hidden'):
            continue
        result['visible'] += 1
        method = item.get('editorial_method') or 'unknown'
        result[method if method in ('gemini', 'non_ai') else 'unknown_method'] += 1
        result['russian_title'] += bool(item.get('title_ru') or re.search('[а-яё]{3,}', item.get('title') or '', re.I))
        result['russian_annotation'] += item.get('annotation') == 'RUSSIAN_ATTRIBUTED'
        ready = timestamp(item.get('listing_ready_at'))
        done = timestamp(item.get('editorial_processed_at') or item.get('enriched_at'))
        listed = timestamp(item.get('listed_at'))
        result['added_24h'] += bool(ready and ready >= cutoff)
        result['processed_24h'] += bool(done and done >= cutoff)
        result['observed_24h'] += bool(listed and listed >= cutoff)
        if ready and done and done >= ready:
            delays.append((done - ready).total_seconds() / 3600)
    for uid, item in queue.items():
        detected = timestamp(item.get('discovered_at') or item.get('detected'))
        if detected and enrichment.evidence_for(state, uid).get('status')=='EVIDENCE_READY':
            ready_ages.append((now - detected).total_seconds() / 3600)
    return dict(result, median_editorial_hours=round(median(delays), 2) if delays else None,
                oldest_ready_hours=round(max(ready_ages), 2) if ready_ages else None,
                editorial_sample=len(delays))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('state', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    print(json.dumps(summary(state), ensure_ascii=False))
    if args.output:
        monitor.atomic(args.output, list(inventory(state)))
