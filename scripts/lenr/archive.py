"""One public archive contract for Pages, local validation and live verification."""
import calendar
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from .monitor import atomic
from .network import url

FIELDS = ('id','title','date','description','country','language','relevance','tags','type',
          'deadline','grant','entities','researchers','funding_kind','amount','currency',
          'ano','applicants','cofunding','status','cycle','publication_date_precision','funding_scope',
          'original_title','title_ru','teaser_ru','discovery_method','discovery_endpoint',
          'teaser_evidence_type','teaser_evidence_url','confidence','last_verified','editorial_method',
          'published_at','discovered_at','listed_at','listing_ready_at','enriched_at','updated_at','date_kind',
          'editor_revision','editorial_category','topic_status','scientific_status','version_urls','translation_method','annotation_method','ai_used','editorial_provider','editorial_model','editorial_processed_at')
MONTHS = 'Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь'.split()


def stamp(value):
    """Sort partial dates at the beginning of their period without displaying an invented day."""
    if re.fullmatch(r'\d{4}(-\d\d)?',value):
        value += '-01-01' if len(value)==4 else '-01'
    dt = datetime.fromisoformat(value.replace('Z','+00:00'))
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def validate(read, expected):
    manifest = json.loads(read('manifest.json'))
    periods = json.loads(read('index.json'))
    if manifest != expected or periods != sorted(expected['files'], reverse=True):
        raise ValueError('LENR_INDEX_MISMATCH')
    seen = set()
    for period in periods:
        meta = manifest['files'][period]
        body = read(period+'.json')
        rows = json.loads(body)
        if not rows or len(rows)!=meta['count'] or sha256(body.encode()).hexdigest()!=meta['sha256']:
            raise ValueError('LENR_FILE_MISMATCH '+period)
        for row in rows:
            if row['id'] in seen or row['date'][:7]!=period:
                raise ValueError('LENR_INVALID_ARCHIVE_ENTRY')
            seen.add(row['id'])
    if seen != {row['id'] for row in manifest['entries']} or len(seen)!=manifest['total']:
        raise ValueError('LENR_INVALID_COUNT')
    return len(seen)


def build(root, items, names):
    groups = {}
    for raw in items:
        entry = {k:raw[k] for k in FIELDS if raw.get(k) is not None}
        entry.update(url=url(raw['url'],allow_http=raw.get('verified_http') is True),
                     source=raw.get('source_display') or names.get(raw['source'],raw['source']), source_id=raw['source'], timestamp=stamp(raw['date']))
        groups.setdefault(entry['date'][:7],[]).append(entry)
    manifest = dict(version=os.getenv('LENR_SHA') or sha256(json.dumps(items,sort_keys=True).encode()).hexdigest(),
                    total=len(items),files={},entries=[])
    for period,rows in sorted(groups.items(),reverse=True):
        rows.sort(key=lambda i:(-i['timestamp'],i['id']))
        path = root/(period+'.json')
        atomic(path,rows)
        manifest['files'][period] = dict(count=len(rows),sha256=sha256(path.read_bytes()).hexdigest())
        manifest['entries'].extend({k:v for k,v in row.items() if k in
            ('id','date','timestamp','source','source_id','country','type','tags','entities','researchers','relevance',
             'grant','funding_kind','deadline','status','ano','editorial_category','editorial_method','ai_used','url','doi',
             'date_kind','published_at','discovered_at','listed_at','listing_ready_at','editor_revision')} for row in rows)
    atomic(root/'index.json',sorted(groups,reverse=True))
    atomic(root/'manifest.json',manifest)
    validate(lambda key:(root/key).read_text(encoding='utf-8'),manifest)
    return manifest


def links(counts, path):
    result = []
    for year in sorted({p[:4] for p in counts}, reverse=True):
        months = sorted([p for p in counts if p.startswith(year)], reverse=True)
        total = sum(counts[m] for m in months)
        result.append(f'<details><summary>{year} · {total}</summary><a href="{path}?year={year}">Весь год</a><ul>')
        for month in months:
            if len(month)==4:
                continue
            n = int(month[5:])
            last = calendar.monthrange(int(year),n)[1]
            result.append(f'<li><a href="{path}?from={month}-01&amp;to={month}-{last}">{MONTHS[n-1]}</a> · {counts[month]}</li>')
        result.append('</ul></details>')
    return '<aside class="lenr-archive"><h2>Архив</h2>'+''.join(result)+'</aside>' if result else ''
