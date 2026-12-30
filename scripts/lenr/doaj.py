"""Public DOAJ article metadata and pagination."""
import re
from urllib.parse import urlsplit

HOST = 'doaj.org'


def envelope(payload):
    rows = payload.get('results')
    total = payload.get('total')
    if not isinstance(rows,list) or not isinstance(total,int) or total<0:
        raise ValueError('EXPECTED_DOAJ_RESULTS')
    return rows,total


def records(payload, record):
    rows,_ = envelope(payload)
    result = []
    for row in rows:
        meta = row.get('bibjson') if isinstance(row,dict) else None
        if not isinstance(meta,dict):
            continue
        identifiers = [value for value in (meta.get('identifier') or []) if isinstance(value,dict)]
        doi = next((value['id'] for value in identifiers if value.get('type')=='doi'
                    and isinstance(value.get('id'),str) and re.fullmatch(r'10\.\d{4,9}/\S+',value['id'],re.I)),None)
        links = [value.get('url') for value in (meta.get('link') or []) if isinstance(value,dict)
                 and value.get('type')=='fulltext' and isinstance(value.get('url'),str)]
        link = 'https://doi.org/'+doi if doi else next((url for url in links if urlsplit(url).scheme=='https'),None)
        year,month = str(meta.get('year','')),str(meta.get('month',''))
        published = year+'-'+str(int(month)).zfill(2) if month.isdigit() and 1<=int(month)<=12 else year
        if link and meta.get('title'):
            result.append(record(meta['title'],link,published,meta.get('abstract'),doi=doi))
    return result
