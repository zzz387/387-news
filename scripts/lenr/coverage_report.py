"""Public coverage matrix and compact operational exports from the saved state."""
import argparse
import calendar
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import json
from pathlib import Path

from . import enrichment, monitor, routes, source_recovery


def archive_rows(state):
    jobs = defaultdict(list)
    for job in state.get('backfill',{}).get('jobs',{}).values():
        jobs[job['source'],job['year']].append(job)
    publications = Counter((item['source'],item['date'][:7]) for item in state.get('items',{}).values())
    candidates = Counter((item['source'],item['date'][:7]) for item in state.get('metadata_queue',{}).values())
    for (sid,year), intervals in sorted(jobs.items()):
        for month in range(1,13):
            first = date(int(year),month,1)
            last = first.replace(day=calendar.monthrange(first.year,month)[1])
            covered = [job for job in intervals if job['left']<=last.isoformat() and job['right']>=first.isoformat()]
            completed = {first+timedelta(days=i) for i in range(last.day)
                         if any(job['left']<=(first+timedelta(days=i)).isoformat()<=job['right']
                                and job.get('finished') and job.get('status')=='complete' for job in covered)}
            statuses = sorted({job.get('status','pending') for job in covered})
            period = first.isoformat()[:7]
            yield (sid,period,len(completed),last.day,'COMPLETE' if len(completed)==last.day else
                   'PARTIAL' if completed else '|'.join(statuses) or 'UNSCHEDULED',
                   candidates[sid,period],publications[sid,period])


def write_csv(path, header, rows):
    with path.open('w',encoding='utf-8',newline='') as output:
        writer=csv.writer(output)
        writer.writerow(header)
        writer.writerows(rows)


def operational(state, directory, before=None):
    directory.mkdir(parents=True,exist_ok=True)
    by_source=routes.inventory(monitor.registry(),state)
    effective=source_recovery.effective(state)
    statuses=state.get('sources',{})
    published=Counter(row['source'] for row in state.get('items',{}).values())
    candidates=Counter(row['source'] for row in state.get('metadata_queue',{}).values())
    rows=[]
    for sid, source in sorted(by_source.items()):
        health=statuses.get(sid,{})
        route=effective.get(sid,{})
        primary=route.get('primary_route') or {}
        rows.append((sid,source['source_name'],source.get('endpoint') or source.get('canonical_domain'),bool(health.get('active')),
                     health.get('verified_endpoint') or primary.get('endpoint'),route.get('current_status'),
                     health.get('attempted_at') or health.get('checked'),health.get('last_success_at') or health.get('success'),
                     candidates[sid],published[sid],health.get('code'),health.get('retry') or None))
    write_csv(directory/'source_coverage.csv',
              ('id','name','registered_route','active','confirmed_route','route_status','checked','success',
               'queued','published','code','retry_date'),rows)
    write_csv(directory/'source_errors.csv',('id','name','code','retry_date'),
              ((row[0],row[1],row[-2],row[-1]) for row in rows
               if row[-2] and row[-2] not in {'NEW_ITEMS','NO_NEW_ITEMS'}))
    write_csv(directory/'archive_coverage.csv',('source','month','proved_days','calendar_days','coverage','queued','published'),
              archive_rows(state))
    queue=state.get('metadata_queue',{})
    decisions=state.get('editorial_exceptions',{})
    actions={'REVIEW_PUBLICATION_VERSION':'Compare repository relations and substantive changes',
             'REVIEW_SOURCE_AND_ABSTRACT':'Find an authoritative abstract or publisher description',
             'VERIFY_PUBLICATION_IDENTITY':'Compare canonical URL, original title and publication date',
             'EDITORIAL_HOLD':'Review the existing hold and supporting evidence','REVIEW_TOPIC':'Review substantive topical connection',
             'EXISTING_PUBLICATION_MATCH':'Compare DOI, canonical URL and the original title'}
    work=[]
    for uid,row in sorted(queue.items()):
        outcome=enrichment.evidence_for(state,uid)
        reason=decisions.get(uid) or outcome.get('status') or 'AWAITING_EVIDENCE_CHECK'
        work.append((uid,row.get('source'),row.get('date'),row.get('title'),row.get('url'),reason,
                     actions.get(reason,'Check exact DOI or original publisher evidence'),outcome.get('last_verified')))
    write_csv(directory/'remaining_editorial_exceptions.csv',
              ('id','source','date','title','url','reason','next_action','last_verified'),work)
    write_csv(directory/'remaining_manual_tasks.csv',('id','title','reason','next_action'),
              ((uid,row.get('title'),reason,actions.get(reason,'Confirm the editorial hold'))
               for uid,hold in sorted(state.get('editorial_withheld',{}).items())
               if hold.get('decision') not in ('PUBLISHED','REOPENED')
               for row in (hold.get('record',{}),) for reason in (hold.get('reason') or 'EDITORIAL_HOLD',)))
    if before is not None:
        write_csv(directory/'new_publications.csv',('id','date','title','url','source','editorial_method'),
                  ((uid,row['date'],row['title'],row['url'],row['source'],row.get('editorial_method'))
                   for uid,row in sorted(state['items'].items()) if uid not in before.get('items',{})))


def funnel(state, today):
    cycles=state.get('cycles',[])
    rows=[]
    for days in (1,7,None):
        batch=[row for row in cycles if days is None or
               row.get('date','')>=(today-timedelta(days=days-1)).isoformat()]
        complete = bool(batch) and all('attempted_sources' in row for row in batch)
        rows.append((f'{days} дн.' if days else 'Сохранённые циклы',
                     len({sid for row in batch for sid in row['attempted_sources']}) if complete else None,
                     len({sid for row in batch for sid in row['successful_sources']}) if complete else None,
                     sum(row.get('unique_candidates',0) for row in batch) if complete else None,
                     sum(row.get('attempted',0) for row in batch),
                     sum(row.get('errors',0) for row in batch)))
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--before',type=Path)
    args=parser.parse_args()
    operational(json.loads(args.state.read_text()),args.directory,
                json.loads(args.before.read_text()) if args.before else None)
