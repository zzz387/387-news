"""Apply editor commands to the existing state. The private service owns the audit log."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import socket
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from . import archive, editor_model as model, monitor, network, parse, routes, sources

IDENTIFIER = re.compile(r'[a-zA-Z0-9:_-]{1,100}')
LIST_FIELDS = {'authors', 'tags', 'categories', 'alternatives'}


def public_url(value):
    safe = network.url(value, allow_http=True)
    host = urlsplit(safe).hostname
    if host.endswith(('.internal', '.local', '.localhost', '.lan', '.home', '.test', '.invalid', '.onion', '.arpa')):
        raise ValueError('INVALID_PUBLIC_URL')
    try:
        socket.inet_aton(host)
    except OSError:
        return safe
    raise ValueError('INVALID_PUBLIC_URL')


def clean(field, value):
    if value is None or value == '':
        return [] if field in LIST_FIELDS else None
    if field in LIST_FIELDS:
        if not isinstance(value, list) or len(value) > 24:
            raise ValueError('INVALID_LIST')
        return list(dict.fromkeys(public_url(entry) if field == 'alternatives' else text(entry, 160)
                                  for entry in value if isinstance(entry, str) and entry.strip()))
    if field == 'url':
        return public_url(value)
    value = text(value, 1600 if field == 'original_description' else 900 if field == 'teaser_ru' else 500)
    if field == 'doi' and not monitor.DOI.fullmatch(value):
        raise ValueError('INVALID_DOI')
    if field == 'published_at' and not parse.date(value):
        raise ValueError('INVALID_DATE')
    return parse.date(value) if field == 'published_at' else value


def text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('INVALID_TEXT')
    return value.strip()


def matches(state, row, exclude=None):
    def identities(item):
        keys = set(monitor.keys(item))
        for key in list(keys):
            if not key.startswith('url:'):
                continue
            try:
                url = urlsplit(public_url(key[4:]))
            except (ValueError,network.FetchError):
                continue
            keys.add('canonical:'+url.netloc+url.path+'?'+urlencode(sorted(parse_qsl(url.query))))
            if url.hostname in ('doi.org','dx.doi.org'):
                keys.add('doi:'+unquote(url.path).lstrip('/').casefold())
        reference=item.get('reference_id') or item.get('guid')
        if isinstance(reference,str) and reference:
            keys.add('reference:'+sources.host(item['url'])+':'+reference.casefold())
        return keys
    keys = identities(row)
    strong, similar = [], []
    for uid, item in state.get('items', {}).items():
        if uid == exclude:
            continue
        overlap = keys.intersection(identities(item))
        if any(not key.startswith('title:') for key in overlap):
            strong.append(uid)
        elif overlap or row['url'] in item.get('version_urls',[]) or (
                monitor.normal(row.get('original_title') or row['title']) == monitor.normal(item.get('original_title') or item['title'])
                and row.get('authors') and set(row['authors']).intersection(item.get('authors',[]))
                and row.get('date') and item.get('date','')[:4]==row['date'][:4]):
            similar.append(uid)
    return strong, similar


def doi_record(location, client):
    parsed=urlsplit(location)
    doi=unquote(parsed.path.lstrip('/'))
    if parsed.hostname not in ('doi.org','dx.doi.org') or not monitor.DOI.fullmatch(doi):
        return None
    endpoint=('https://api.datacite.org/dois/' if doi.startswith('10.5281/') else 'https://api.crossref.org/works/')
    try:
        _,_,items,_,_=routes.read(client,endpoint+quote(doi,safe=''))
        return next((row for row in items if row.get('title') and (row.get('doi') or '').casefold()==doi.casefold()),None)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,network.FetchError):
        return None


def metadata(state, location, client=None):
    location = public_url(location)
    client = client or network.Client(timeout=7, attempts=1)
    indexed=doi_record(location,client)
    doc = parse.Document()
    if indexed:
        row=indexed
        final_safe=location
    else:
        final, _, headers, body = client.get(location)
        mime = headers.get('content-type', '')
        records, _, _ = parse.parse(body, final, mime)
        final_safe = public_url(final)
        if 'html' in mime:
            doc.feed(parse.decode(body, mime))
        row = next((r for r in records if r.get('title') and sources.safe_url(r.get('url')) == final_safe), {})
    title = row.get('title') or doc.meta.get('citation_title') or doc.meta.get('og:title') or doc.meta.get('dc.title')
    if not title:
        raise ValueError('NO_METADATA')
    host=sources.host(final_safe)
    source=next((entry for entry in monitor.source_rows(monitor.registry())
                 if sources.host(entry.get('url'))==host),{})
    abstract=(row.get('description') or parse.plain(doc.meta.get('description')))[:1600]
    doi=row.get('doi') or doc.meta.get('citation_doi')
    result = dict(url=final_safe, original_title=parse.plain(title)[:500],
                  source=source.get('source_id'),source_display=parse.plain(doc.meta.get('og:site_name') or source.get('name') or host)[:180],
                  authors=row.get('authors') or doc.authors,
                  language=doc.meta.get('dc.language') or doc.meta.get('og:locale'),
                  original_description=abstract,doi=doi,
                  published_at=row.get('date') or parse.date(doc.meta.get('citation_publication_date') or doc.meta.get('article:published_time')),
                  type='Научная публикация' if doi else 'Материал источника',
                  tags=[tag for tag,pattern in monitor.TAGS.items() if re.search(pattern,title+' '+abstract,re.I)])
    for href in doc.russian[:2]:
        try:
            alternate=public_url(urljoin(final_safe,href))
            if sources.host(alternate)==host and alternate!=final_safe:
                result.setdefault('alternatives',[]).append(alternate)
        except (ValueError,network.FetchError):
            continue
    if result['original_title']:
        strong, similar = matches(state, dict(result, title=result['original_title'], date=result['published_at']))
    else:
        strong, similar = [], []
    return dict(fields=result, duplicates=strong, similar=similar)


def snapshot(row):
    return dict(fields=model.values(row), locks=row.get('editor_locks', []),
                hidden=bool(row.get('editor_hidden')))


def change(state, command, now=None):
    now = now or datetime.now(timezone.utc)
    operation, opid = command['operation'], command['id']
    uid = command.get('record_id')
    if not IDENTIFIER.fullmatch(opid) or uid and not IDENTIFIER.fullmatch(uid):
        raise ValueError('INVALID_ID')
    receipts = state.get('editor_receipts', {})
    if opid in receipts:
        return receipts[opid]
    if operation == 'metadata':
        return dict(status='preview', **metadata(state, command['url']))
    if operation == 'proposal_review':
        from .radar import category
        result=metadata(state,command['url'])
        fields=result['fields']
        if result['duplicates']:
            return dict(status='duplicate',matches=result['duplicates'])
        level,reason=category(fields['original_title'],fields['original_description'])
        if (command.get('may_publish') is True and fields['original_title']
                and level and reason!='TOPIC_LINK_PROVISIONAL'
                and sources.host(fields['url'])==sources.host(command['url'])):
            return change(state,dict(operation='publish',id=opid,relevant=True,
                                     fields={key:value for key,value in fields.items() if value is not None}),now)
        return dict(status='preview',**result)
    if operation == 'translate':
        return dict(status='translation_wait', reason='TRANSLATION_PROVIDER_UNAVAILABLE')
    if operation not in ('publish', 'update', 'hide', 'restore', 'revert', 'merge'):
        raise ValueError('INVALID_OPERATION')

    items = state['items']
    if (operation == 'publish') != (uid is None) or uid and uid not in items:
        raise ValueError('UNKNOWN_RECORD')
    old = items.get(uid, {})
    if old and command.get('expected') != model.revision(old):
        raise ValueError('REVISION_CONFLICT')
    row = dict(old)
    fields = command.get('fields', {})
    if not isinstance(fields, dict) or set(fields) - set(model.FIELDS):
        raise ValueError('INVALID_FIELDS')
    locks = set(old.get('editor_locks', ()))
    requested = command.get('locks', {})
    if not isinstance(requested,dict) or set(requested)-set(model.FIELDS):
        raise ValueError('INVALID_LOCKS')
    provenance = dict(old.get('editor_provenance', {}))
    accepted = set(command.get('verified_translation_fields', [])) & {'title_ru','teaser_ru'} & fields.keys()
    for field in command.get('auto', []):
        if field not in model.FIELDS or field not in old.get('editor_auto', {}):
            raise ValueError('AUTO_VALUE_MISSING')
        row[field] = old['editor_auto'][field]
        provenance.pop(field, None)
        locks.discard(field)
    for field, value in fields.items():
        row[field] = clean(field, value)
        locks.add(field)
        provenance[field] = 'gemini_preview_accepted' if field in accepted else 'manual'
    for field, locked in requested.items():
        if type(locked) is not bool:
            raise ValueError('INVALID_LOCKS')
        if locked:
            locks.add(field)
        else:
            locks.discard(field)
    if operation == 'merge':
        row['alternatives'] = sorted(set((old.get('alternatives') or []) + [public_url(command['url'])]) - {old['url']})
        provenance['alternatives'] = 'manual'
        locks.add('alternatives')

    if not old and command.get('relevant') is not True:
        raise ValueError('TOPIC_CONFIRMATION_REQUIRED')
    row['url'] = public_url(row.get('url'))
    if old and row['url'] != old['url']:
        row['alternatives'] = sorted(set((row.get('alternatives') or [])+[old['url']])-{row['url']})
    row['verified_http'] = row['url'].startswith('http:')
    row['original_title'] = text(row.get('original_title') or row.get('title'),500)
    row['title'] = row.get('title_ru') or row['original_title']
    if not row.get('source'):
        label = text(row.get('source_display') or sources.host(row['url']), 180)
        row.update(source_display=label, source='MANUAL-'+sha256(label.casefold().encode()).hexdigest()[:12])
    row.setdefault('type', 'Материал источника')
    row.setdefault('tags', [])
    if row.get('tags') is None:
        row['tags'] = []
    original = row.get('published_at')
    if old and 'published_at' not in fields and 'published_at' not in command.get('auto', []):
        original = model.values(old)['published_at']
    today = now.date().isoformat()
    if original and (not parse.date(original) or archive.stamp(original)>now.timestamp()):
        raise ValueError('INVALID_DATE')
    row.update(published_at=original, date=original or old.get('detected') or (old.get('date') if old.get('date_kind')=='discovery' else None) or today,
               date_kind='publication' if original else 'discovery',
               publication_date_precision={4:'year',7:'month',10:'day'}.get(len(original),'time') if original else None)
    if 'teaser_ru' in fields or 'teaser_ru' in command.get('auto', []):
        row['description'] = row.get('teaser_ru') or ''
    row.setdefault('description','')
    strong, similar = matches(state, row, uid)
    if strong:
        return dict(status='duplicate', matches=strong)
    if similar and not old and command.get('distinct') is not True:
        return dict(status='possible_duplicate', matches=similar)

    if operation in ('hide','restore','revert'):
        row['editor_hidden'] = (operation=='hide' or operation=='revert' and command.get('hidden') is True)
    row.update(editor_locks=sorted(locks), editor_provenance=provenance, editor_revision=opid,
               updated_at=now.isoformat())
    if not old:
        row.update(origin='MANUAL', detected=today, discovered_at=now.isoformat(), listing_ready_at=now.isoformat(),
                   relevance='C', editorial_method='manual', translation_method='original_language',
                   annotation='MANUAL')
    elif fields.keys() & {'original_title','title_ru','original_description','teaser_ru'}:
        row['editorial_method'] = 'manual'
    if accepted:
        row.update(editorial_method='gemini',editorial_provider='gemini',ai_used=True)
        if 'title_ru' in accepted:
            row['translation_method']='gemini'
        if 'teaser_ru' in accepted:
            row['annotation_method']='gemini'
    uid = uid or sha256(('manual:'+opid).encode()).hexdigest()[:24]
    row['id'] = uid
    event = dict(status='saved', record_id=uid, hidden=bool(row.get('editor_hidden')), revision=opid)
    stored = state.setdefault('editor_receipts', {})
    stored[opid] = event
    if len(stored)>500:
        stored.pop(next(iter(stored)))
    items[uid] = row
    state['updated_at'] = now.isoformat()
    return dict(event, before=snapshot(old) if old else None, after=snapshot(row))


def batch(state, commands):
    report=[]
    for command in commands[:8]:
        try:
            result = change(state, command)
        except (KeyError, ValueError, TypeError, OSError, network.FetchError, parse.XML.ParseError) as error:
            code = str(error)
            result = dict(status='error', reason=code if re.fullmatch(r'[A-Z0-9_]+', code) else 'OPERATION_FAILED')
        report.append(dict(id=command['id'], **result))
    return report


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def bridge(base, secret, route, payload=None):
    url = urlsplit(base)
    if url.scheme!='https' or url.username or url.password or url.query or url.fragment:
        raise ValueError('INVALID_BRIDGE')
    req = Request(base.rstrip('/')+'/'+route, headers={'Authorization':'Bearer '+secret,
                                                       'Content-Type':'application/json'},
                  data=json.dumps(payload).encode() if payload is not None else None)
    with build_opener(NoRedirect()).open(req, timeout=15) as result:
        response = result.read(350_001)
        if len(response)>350_000:
            raise ValueError('BRIDGE_RESPONSE_TOO_LARGE')
        return json.loads(response)


def main():
    import os
    parser = argparse.ArgumentParser()
    parser.add_argument('state', type=Path)
    parser.add_argument('results', type=Path, nargs='?')
    parser.add_argument('--commands', type=Path)
    parser.add_argument('--ack', action='store_true')
    args=parser.parse_args()
    base,secret = os.getenv('LENR_EDITOR_BRIDGE',''),os.getenv('LENR_EDITOR_BRIDGE_SECRET','')
    if args.ack:
        if base and secret and args.results.exists():
            bridge(base,secret,'ack',{'results':json.loads(args.results.read_text())})
        return
    if not args.commands and not (base and secret):
        return
    state = json.loads(args.state.read_text())
    commands = json.loads(args.commands.read_text()) if args.commands else bridge(base,secret,'pull')['commands']
    report = batch(state,commands)
    if not args.commands and any(row.get('before') or row.get('after') for row in report):
        bridge(base,secret,'prepare',{'results':report})
    if any(row['status']=='saved' for row in report):
        monitor.atomic(args.state,state)
    monitor.atomic(args.results,report)
    print('LENR_EDITOR_OPERATIONS',len(report))


if __name__=='__main__':
    main()
