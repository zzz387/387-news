"""Reconcile editorial decisions and export the review without exposing source texts."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

from . import editorial_policy as policy, enrichment, monitor, sources

THEMATIC = {'REVIEW_TOPIC','REVIEW_TOPIC_EVIDENCE','OUT_OF_SCOPE','EDITORIAL_REVIEW'}
FIELDS = ('original_title','title_ru','authors','date','source','doi','url')
REPORT_FIELDS = ('id',*FIELDS,'previous_status','previous_reason','category','decision',
                 'justification','publication_status','method','checked','next_action')
NEXT_ACTION = {
    'REVIEW_SOURCE_AND_ABSTRACT':'Сверить первоисточник и аннотацию после окончания интервала повтора',
    'VERIFY_PUBLICATION_IDENTITY':'Сопоставить DOI, дату, название и каноническую ссылку',
    'EXISTING_PUBLICATION_MATCH':'Сравнить идентификаторы и редакции с записью архива',
    'REVIEW_PUBLICATION_VERSION':'Проверить связь версий и самостоятельность результатов',
    'EDITORIAL_HOLD':'Сверить с сохранённым редакционным решением',
    'REVIEW_TOPIC':'Проверить, раскрывает ли первоисточник содержательную связь с LENR',
}


def record_fields(row):
    title = row.get('original_title') or row.get('title','')
    if policy.RESTRICTED.search(title):
        return {}
    return {**{field:row.get(field) for field in FIELDS},'original_title':title}


def decision(state, uid, row, proof, category, reason, outcome):
    records = state.setdefault('editorial_decisions',{})
    previous = records.get(uid,{})
    metadata = record_fields(row)
    result = dict(record=metadata,category=category,justification=reason,decision=outcome,
                  policy_version=policy.VERSION,method='verified_metadata',
                  review_required=outcome in ('WAITING','EDITORIAL_REVIEW'),
                  evidence={key:proof.get(key) for key in ('status','last_verified',
                      'teaser_evidence_type','teaser_evidence_url')} if metadata else {})
    if any(previous.get(k)!=v for k,v in result.items()):
        history = previous.get('history',[])
        if previous:
            history = [*history,{k:v for k,v in previous.items() if k!='history'}]
        records[uid] = dict(result,checked=datetime.now(timezone.utc).isoformat(),history=history)
        return True
    return False


def recover(state, histories):
    archive = state['items']
    queue = state.setdefault('metadata_queue',{})
    evidence = state.setdefault('metadata_evidence',{})
    history_rows = {}
    for previous in histories:
        history_rows.update(previous.get('metadata_queue',{}))
        history_rows.update(previous.get('items',{}))
    by_title = defaultdict(list)
    for snapshot in [state,*histories]:
        for proofs in (snapshot.get('route_audit',{}).get('metadata',{}),snapshot.get('metadata_evidence',{})):
            for proof in proofs.values():
                title = proof.get('original_title')
                if title and not policy.RESTRICTED.search(title):
                    by_title[title].append(proof)
    for uid,hold in state.get('editorial_withheld',{}).items():
        if hold.get('policy_version')==policy.VERSION:
            continue
        row = dict(history_rows.get(uid,{}))
        row.update(hold.get('record',{}))
        meta = record_fields(row)
        hold.setdefault('history',[{k:v for k,v in hold.items() if k!='history'}])
        hold.update(policy_version=policy.VERSION,review_required=True,checked=datetime.now(timezone.utc).isoformat())
        if not meta:
            hold.update(category='E',decision='EXCLUDED',justification='TOPIC_OUTSIDE_EDITORIAL_SCOPE',review_required=False)
            continue
        hold['record'] = meta
        if not meta.get('url') or not meta.get('date') or not meta.get('source'):
            hold.update(decision='WAITING',justification='ORIGINAL_METADATA_NEEDED')
            continue
        proofs = [proof for proof in by_title[meta['original_title']] if
                  proof.get('publication_date')==meta['date'] and
                  enrichment.matching_location(meta['url'],proof.get('canonical_url'),meta.get('doi'))]
        proof = max(proofs,key=lambda p:(bool(p.get('editorial_excerpt')),p.get('last_verified','')),default={})
        category, reason = policy.classify(meta['original_title'],proof.get('editorial_excerpt'))
        hold.update(category=category,justification=reason,
                    evidence={key:proof.get(key) for key in ('status','last_verified',
                                'teaser_evidence_type','teaser_evidence_url')})
        if hold['reason'] not in THEMATIC:
            hold.update(decision='EDITORIAL_REVIEW',justification=hold['reason'])
        elif category=='E':
            hold.update(decision='EXCLUDED',review_required=False)
        elif category or hold['reason'] in THEMATIC:
            queue[uid] = dict(row,id=uid,title=meta['original_title'],
                              editorial_review_from=uid,detected=row.get('detected') or meta['date'])
            if proof:
                evidence[uid] = proof
            hold['decision'] = 'REOPENED'
        else:
            hold['decision'] = 'WAITING'
    # Existing title repairs are performed in place, keeping IDs and dates.
    for uid,row in archive.items():
        if not policy.original_headline(row):
            continue
        revisions = state.setdefault('editorial_revisions',{})
        revisions.setdefault(uid,[]).append({k:row.get(k) for k in ('title','title_ru','description','translation_method')})
        row.update(title=row['original_title'],title_ru=None,translation_method='original_language',
                   title_language=row.get('language') or 'und',
                   modified=datetime.now(timezone.utc).isoformat())


def export(state, before, output):
    output.mkdir(parents=True,exist_ok=True)
    old = before['items']
    recovered = []
    for uid,hold in state.get('editorial_withheld',{}).items():
        if hold.get('reason') not in THEMATIC:
            continue
        recovered.append(dict(id=uid,**hold.get('record',{}),previous_status='WITHHELD',
                              previous_reason=hold['reason'],category=hold.get('category'),
                              decision=hold.get('decision'),justification=hold.get('justification'),
                              publication_status=hold.get('decision'),method='verified_metadata',
                              checked=hold.get('checked')))
    for uid,record in state.get('editorial_decisions',{}).items():
        prior = before.get('editorial_exceptions',{}).get(uid)
        if prior in THEMATIC:
            recovered.append(dict(id=uid,**record['record'],previous_status='QUEUED',
                                  previous_reason=prior,category=record['category'],decision=record['decision'],
                                  justification=record['justification'],checked=record['checked'],
                                  publication_status=record['decision'],method=record['method']))
    remaining = []
    exceptions = state.get('editorial_exceptions',{})
    for uid,row in sorted(state.get('metadata_queue',{}).items()):
        cause = exceptions.get(uid) or 'WAITING_FOR_EVIDENCE'
        remaining.append(dict(id=uid,**record_fields(row),previous_reason=cause,
                              next_action=NEXT_ACTION.get(cause,'Повторить проверку доказательств по расписанию')))
    remaining.extend(row for row in recovered if row['decision']!='PUBLISHED')
    fresh = []
    improved = []
    for uid,row in sorted(state['items'].items()):
        summary = dict(id=uid,**record_fields(row),publication_status='PUBLISHED',method=row.get('editorial_method'),
                       category=row.get('editorial_category'),checked=row.get('modified'))
        if uid not in old:
            fresh.append(summary)
        elif any(row.get(k)!=old[uid].get(k) for k in ('title','description')):
            improved.append(dict(summary,previous_status=old[uid]['title']))
    for name,rows in (('thematic_review',recovered),('remaining_editorial_exceptions',remaining),
                      ('new_publications',fresh),('improved_publications',improved)):
        with (output/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as file:
            csv_writer = csv.DictWriter(file,fieldnames=REPORT_FIELDS,extrasaction='ignore')
            csv_writer.writeheader()
            for row in rows:
                csv_writer.writerow({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v)
                                     for k,v in row.items()})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--history',type=Path,action='append',default=[])
    parser.add_argument('--before',type=Path)
    parser.add_argument('--reports',type=Path)
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    if args.history:
        recover(state,[json.loads(path.read_text()) for path in args.history])
        enrichment.reconcile_queue(state,datetime.now(timezone.utc).date().isoformat())
        enrichment.automatic(state,limit=96)
        state['updated_at'] = datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    if args.before and args.reports:
        export(state,json.loads(args.before.read_text()),args.reports)


if __name__=='__main__':
    main()
