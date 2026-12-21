"""Small normal-mode evidence batches and publication of reviewed annotations."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
import time

from . import import_records, monitor, network, routes

REVIEWS = monitor.REGISTRY.parent/'reviewed'


def evidence_for(state, uid):
    normal = state.get('metadata_evidence',{}).get(uid,{})
    audit = state.get('route_audit',{}).get('metadata',{}).get(uid,{})
    if normal.get('status')=='EVIDENCE_READY':
        return normal
    if audit.get('status')=='EVIDENCE_READY':
        return audit
    return max((normal,audit),key=lambda row:row.get('last_verified',''))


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


def poll(state, *, client=None, seconds=45, limit=12, today=None):
    if state.get('route_audit') and not state['route_audit'].get('fast_completed_at'):
        return 0
    today = today or datetime.now(timezone.utc).date()
    cutoff = (today-timedelta(days=7)).isoformat()
    queue = state.get('metadata_queue',{})
    pending = []
    for uid in queue:
        previous = evidence_for(state,uid)
        if previous.get('status')!='EVIDENCE_READY' and previous.get('last_verified','')<=cutoff:
            pending.append((previous.get('last_verified',''),uid))
    if not pending:
        return 0
    client = client or network.Client(allow_pdf=True)
    client.restore_policy(state)
    deadline = time.monotonic()+seconds
    checked = 0
    outcomes = state.setdefault('metadata_evidence',{})
    for _,uid in sorted(pending)[:limit]:
        if time.monotonic()>=deadline:
            break
        outcomes[uid] = routes.metadata_evidence(queue[uid],client,today.isoformat(),ocr=True)
        checked += 1
    client.save_policy(state)
    return checked


def approved(state, directory=REVIEWS):
    """Import only a reviewed commit with identity and evidence matching the queue."""
    imported = state.setdefault('reviewed_annotations',{})
    source_ids = {row['source_id'] for row in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
    accepted = []
    entries = []
    pending = state.get('metadata_queue',{})
    for path in sorted(directory.glob('*.json')):
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if path.name in imported:
            if imported[path.name]!=digest:
                raise ValueError(f'APPROVED_ANNOTATION_CHANGED {path.name}')
            continue
        row = json.loads(raw)
        uid = row.pop('queue_id',None)
        queued = pending.get(uid)
        proof = evidence_for(state,uid)
        if not queued or proof.get('status')!='EVIDENCE_READY' or row.get('source') not in source_ids:
            raise ValueError(f'UNVERIFIED_ANNOTATION {path.name}')
        expected = {'url':'canonical_url','original_title':'original_title',
                    'date':'publication_date','teaser_evidence_type':'teaser_evidence_type',
                    'teaser_evidence_url':'teaser_evidence_url'}
        if any(row.get(field)!=proof.get(ref) or not row.get(field) for field,ref in expected.items()):
            raise ValueError(f'EVIDENCE_MISMATCH {path.name}')
        if not set(monitor.keys(row)) & set(monitor.keys(queued)):
            raise ValueError(f'PUBLICATION_IDENTITY_MISMATCH {path.name}')
        if not 250<=len(row.get('description',''))<=500:
            raise ValueError(f'INVALID_TEASER_SIZE {path.name}')
        provenance = ('country','language','discovery_source','discovery_sources','discovery_method',
                      'discovery_endpoint','historical','origin','detected','alternatives')
        entries.append({**{key:queued[key] for key in provenance if key in queued},**row})
        accepted.append((path.name,digest))
    changes = import_records.merge(state,entries) if entries else 0
    imported.update(accepted)
    return len(accepted),changes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--check-evidence',action='store_true')
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    received,changes = approved(state)
    checked = poll(state) if args.check_evidence else 0
    if received or checked:
        state['updated_at'] = datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    print(json.dumps(dict(approved=received,changes=changes,evidence_checked=checked,
                          pending=len(state.get('metadata_queue',{})))),flush=True)


if __name__=='__main__':
    main()
