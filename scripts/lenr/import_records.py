"""Merge reviewed public bibliographic records into an existing LENR snapshot."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from . import editor_model, archive, monitor, network


def validate(record):
    required = ('original_title','title','description','date','source','url','type','relevance','annotation_origin')
    if any(not isinstance(record.get(k),str) or not record[k].strip() for k in required):
        raise ValueError('INCOMPLETE_PUBLICATION')
    if record['annotation_origin'] not in ('CODEX_GPT','BIBLIOGRAPHIC_RU','GEMINI') or not re.search('[а-яА-ЯёЁ]',record['description']):
        raise ValueError('INVALID_ANNOTATION')
    if not record.get('tags') or record['relevance'] not in ('A','B','C'):
        raise ValueError('MISSING_CLASSIFICATION')
    for key in ('entities','researchers','tags','alternatives'):
        values=record.get(key,[])
        if not isinstance(values,list) or not all(isinstance(v,str) and v for v in values):
            raise ValueError('INVALID_LIST')
    if set(record['tags'])-monitor.TAGS.keys():
        raise ValueError('INVALID_TAG')
    when=record['date']
    if not re.fullmatch(r'\d{4}(?:-\d\d(?:-\d\d(?:T.+)?)?)?',when):
        raise ValueError('INVALID_DATE')
    archive.stamp(when)
    if when[:10]>str(date.today()):
        raise ValueError('FUTURE_PUBLICATION')
    if record.get('deadline'):
        archive.stamp(record['deadline'])
    record['publication_date_precision']={4:'year',7:'month',10:'day'}.get(len(when),'time')
    record['url']=network.url(record['url'],allow_http=record.get('verified_http') is True)
    original = record.get('translation_method')=='original_language'
    if original and record['title']!=record['original_title']:
        raise ValueError('TITLE_ORIGINAL_MISMATCH')
    if not original and not re.search('[а-яА-ЯёЁ]',record['title']):
        raise ValueError('INVALID_ANNOTATION')
    record['title_ru']=None if original else record['title']
    record['teaser_ru']=record['description']
    for field in ('discovery_endpoint','teaser_evidence_url'):
        if record.get(field):
            record[field]=network.url(record[field])
    record['alternatives']=[network.url(x) for x in record.get('alternatives',[])]
    if record.get('doi') and not monitor.DOI.fullmatch(record['doi']):
        raise ValueError('INVALID_DOI')


def merge(state, entries, *, clean_queue=True, strong_identity=False):
    aliases={key:i for i,row in state['items'].items() for key in monitor.keys(row)}
    changes=0
    for incoming in entries:
        row=dict(incoming)
        validate(row)
        keys=monitor.keys(row)
        existing={aliases[k] for k in keys if k in aliases and
                  (not strong_identity or not k.startswith('title:'))}
        if len(existing)>1:
            raise ValueError('CONFLICTING_IDENTIFIERS')
        identifier=next(iter(existing),hashlib.sha256(keys[0].encode()).hexdigest()[:24])
        previous=state['items'].get(identifier,{})
        urls=set(previous.get('alternatives',[])+row['alternatives'])
        if previous:
            urls.add(previous['url'])
        urls.discard(row['url'])
        result={**previous,**row,'id':identifier,'annotation':'RUSSIAN_ATTRIBUTED',
                'title_language':(row.get('language') or 'und' if row.get('translation_method')=='original_language' else 'ru'),'alternatives':sorted(urls),
                'detected':previous.get('detected',row.get('detected',str(date.today()))),
                'origin':previous.get('origin',row.get('origin','RETROSPECTIVE')),
                'historical':previous.get('historical',row.get('historical',True))}
        if previous and previous.get('description') and previous['description']!=row['description']:
            result.setdefault('original_description',previous['description'])
        if result==previous:
            continue
        result['modified']=datetime.now(timezone.utc).isoformat()
        if previous.get('listing_ready_at'):
            result.update(enriched_at=result['modified'],updated_at=result['modified'],
                          published_at=row['date'],date_kind='publication')
            result['url']=previous['url']
            result['alternatives']=sorted(set(result['alternatives']+[row['url']])-{previous['url']})
        state['items'][identifier]=editor_model.preserve(previous,result)
        aliases.update({k:identifier for k in monitor.keys(result)})
        changes+=1
    # A primary DOI and the imported URL can differ from a pending catalogue URL.
    if clean_queue:
        for uid,record in list(state.get('metadata_queue',{}).items()):
            if not record.get('radar_listed') and any(key in aliases for key in monitor.keys(record)):
                del state['metadata_queue'][uid]
                changes+=1
    return changes


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('records',type=Path)
    args=parser.parse_args()
    state=json.loads(args.state.read_text())
    entries=json.loads(args.records.read_text())
    changes=merge(state,entries)
    if changes:
        state['updated_at']=datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    print(json.dumps(dict(processed=len(entries),changed=changes,total=len(state['items']))))


if __name__=='__main__':
    main()
