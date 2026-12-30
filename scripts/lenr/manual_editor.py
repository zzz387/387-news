"""Trusted editorial mutations for the existing LENR items map.

This is a domain layer, NOT an HTTP endpoint or authorization mechanism.
Callers must authenticate/authorize, serialize the state transaction, and store
returned audit deltas in private durable storage. Never pass comments, drafts,
unapproved translations or personal data into the public lenr-data branch.
"""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from . import archive, monitor, network

TEXT_LIMITS = {
    'original_title': 500, 'title_ru': 500, 'original_description': 1600,
    'teaser_ru': 500, 'source': 200, 'language': 100, 'doi': 300,
    'type': 120, 'url': 2048, 'published_at': 40, 'editorial_category': 1,
}
LIST_LIMITS = {'tags': (30, 120), 'authors': (50, 200), 'alternatives': (20, 2048)}
EDITABLE = frozenset(TEXT_LIMITS.keys() | LIST_LIMITS.keys())
# Logical UI fields include the derived public aliases that the existing
# automatic import and rendering machinery depend on.
GROUPS = {
    'original_title': ('original_title',),
    'title_ru': ('title_ru', 'title', 'title_language', 'translation_method'),
    'original_description': ('original_description',),
    'teaser_ru': ('teaser_ru', 'description', 'annotation', 'annotation_method', 'annotation_origin'),
    'published_at': ('published_at', 'date', 'date_kind', 'publication_date_precision'),
    'editorial_category': ('editorial_category', 'relevance'),
}
for field in EDITABLE:
    GROUPS.setdefault(field, (field,))


class EditError(ValueError):
    """Machine-readable failure; caller must not leak internal state publicly."""


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def field_snapshot(row):
    fields = set(EDITABLE)
    for group in GROUPS.values():
        fields.update(group)
    return {key: deepcopy(row[key]) for key in sorted(fields) if key in row}


def revision(row):
    payload = {'fields': field_snapshot(row), 'locks': row.get('manual_locks', []),
               'publication': row.get('manual_publication', 'published')}
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def clean_url(value):
    # URL normalization is not a DNS or network check. Fetch through
    # network.Client only; it validates and pins public DNS on redirects.
    try:
        result = network.url(value, allow_http=False)
    except network.FetchError as exc:
        raise EditError('UNSAFE_URL') from exc
    host = urlsplit(result).hostname or ''
    if host.endswith(('.local', '.localhost', '.internal', '.lan', '.home.arpa', '.onion')):
        raise EditError('UNSAFE_URL')
    return result


def validated(fields):
    if not isinstance(fields, dict) or set(fields) - EDITABLE:
        raise EditError('UNKNOWN_FIELD')
    result = {}
    for key, value in fields.items():
        if key in TEXT_LIMITS:
            if value is None:
                value = ''
            if not isinstance(value, str) or len(value) > TEXT_LIMITS[key] or any(
                ord(c) < 32 and c not in '\n\t' for c in value
            ):
                raise EditError('INVALID_FIELD')
            result[key] = value.strip()
        else:
            count, size = LIST_LIMITS[key]
            if not isinstance(value, list) or len(value) > count or any(
                not isinstance(v, str) or not v.strip() or len(v) > size or any(ord(c) < 32 for c in v)
                for v in value
            ):
                raise EditError('INVALID_LIST')
            result[key] = list(dict.fromkeys(v.strip() for v in value))
    if 'url' in result:
        result['url'] = clean_url(result['url'])
    if 'alternatives' in result:
        result['alternatives'] = sorted(set(clean_url(v) for v in result['alternatives']))
    if result.get('doi'):
        result['doi'] = result['doi'].casefold().removeprefix('https://doi.org/')
        if not monitor.DOI.fullmatch(result['doi']):
            raise EditError('INVALID_DOI')
    if 'tags' in result and set(result['tags']) - monitor.TAGS.keys():
        raise EditError('INVALID_TAG')
    if 'editorial_category' in result and result['editorial_category'] not in ('A','B','C','D'):
        raise EditError('TOPIC_REQUIRED')
    if result.get('published_at'):
        value = result['published_at']
        if not re.fullmatch(r'\d{4}(?:-\d\d(?:-\d\d)?)?', value):
            raise EditError('INVALID_DATE')
        try:
            archive.stamp(value)
        except (ValueError, OverflowError) as exc:
            raise EditError('INVALID_DATE') from exc
        if value > now_iso()[:len(value)]:
            raise EditError('FUTURE_PUBLICATION')
    return result


def duplicates(state, candidate, exclude=None):
    """Existing identity rules, including URL/DOI/alternative URL/title-date."""
    keys = set(monitor.keys(candidate))
    return sorted(uid for uid, row in state.get('items', {}).items()
                  if uid != exclude and keys.intersection(monitor.keys(row)))


def preserve_manual_fields(previous, candidate):
    """Return a merged automatic candidate without overwriting locked values.

    A lock protects missing values too. Keep this function at every automatic
    mutation boundary; it is deliberately not a replacement for the shared Git
    write lock or compare-and-swap on the branch head.
    """
    result = deepcopy(candidate)
    for field in previous.get('manual_locks', []):
        for key in GROUPS.get(field, ()):
            if key in previous:
                result[key] = deepcopy(previous[key])
            else:
                result.pop(key, None)
    for key in ('manual_locks','manual_provenance','manual_publication'):
        if key in previous:
            result[key] = deepcopy(previous[key])
    return result


def apply(state, fields, *, uid=None, expected_revision=None, lock=(), unlock=(),
          publication=None, timestamp=None):
    """Apply one confirmed manual change in memory and return private audit delta.

    No draft, translation candidate, service comment or actor identity is
    stored in state. An authenticated transaction must commit state and audit
    together using private journal/outbox. Only published-safe changes belong here.
    """
    if set(lock) - EDITABLE or set(unlock) - EDITABLE or set(lock) & set(unlock):
        raise EditError('INVALID_LOCKS')
    if publication not in (None, 'published', 'withdrawn'):
        raise EditError('INVALID_STATUS')
    edits = validated(fields)
    items = state['items']
    when = timestamp or now_iso()
    if uid:
        if uid not in items:
            raise EditError('NOT_FOUND')
        before = deepcopy(items[uid])
        if not expected_revision or expected_revision != revision(before):
            raise EditError('REVISION_CONFLICT')
    else:
        if publication == 'withdrawn' or not edits.get('url') or not edits.get('original_title'):
            raise EditError('INCOMPLETE_PUBLICATION')
        if not edits.get('editorial_category'):
            raise EditError('TOPIC_REQUIRED')
        before = {}
    row = deepcopy(before)
    row.update(edits)
    if not before:
        row.setdefault('detected', when[:10])
        row.setdefault('discovered_at', when)
        row.setdefault('source', urlsplit(row['url']).hostname)
        row.setdefault('type', 'Публикация источника')
        row.setdefault('tags', ['Научные публикации'])
        row.setdefault('alternatives', [])
        row.setdefault('origin', 'MANUAL')
        row.setdefault('historical', False)
        row.setdefault('editorial_method', 'manual')
    if not row.get('url') or not (row.get('original_title') or row.get('title')) or not row.get('source'):
        raise EditError('INCOMPLETE_PUBLICATION')
    if not before or 'original_title' in edits or 'title_ru' in edits:
        row['original_title'] = row.get('original_title') or row.get('title')
        row['title'] = row.get('title_ru') or row['original_title']
        if 'title_ru' in edits or not before:
            row['title_language'] = 'ru' if row.get('title_ru') else (row.get('language') or 'und')
            row['translation_method'] = 'manual' if row.get('title_ru') else 'original_language'
    if 'teaser_ru' in edits or not before:
        row['description'] = row.get('teaser_ru') or ''
        row['annotation'] = 'RUSSIAN_ATTRIBUTED' if row['description'] else 'PENDING_ENRICHMENT'
        row['annotation_method'] = 'manual' if row['description'] else None
        row['annotation_origin'] = 'MANUAL' if row['description'] else None
    if 'published_at' in edits or not before:
        date = row.get('published_at') or None
        row['published_at'] = date
        row['date_kind'] = 'publication' if date else 'discovery'
        detected = row.get('discovered_at') or row.get('detected')
        if not date and not detected:
            raise EditError('DISCOVERY_DATE_REQUIRED')
        row['date'] = date or detected[:10]
        row['publication_date_precision'] = {4:'year',7:'month',10:'day'}.get(len(date)) if date else None
    if 'editorial_category' in edits:
        row['relevance'] = edits['editorial_category'] if edits['editorial_category'] != 'D' else 'B'
    if 'url' in edits and before.get('url') and before['url'] != row['url']:
        row['alternatives'] = sorted(set(row.get('alternatives', []) + [before['url']]) - {row['url']})
    if duplicates(state, row, exclude=uid):
        raise EditError('DUPLICATE')
    identifier = uid or sha256(monitor.keys(row)[0].encode()).hexdigest()[:24]
    if not uid and identifier in items:
        raise EditError('DUPLICATE')
    row['id'] = identifier
    locks = set(before.get('manual_locks', [])) | set(edits) | set(lock)
    row['manual_locks'] = sorted(locks - set(unlock))
    provenance = row.setdefault('manual_provenance', {})
    for field in edits:
        provenance[field] = 'manual'
    if publication is not None or not before:
        row['manual_publication'] = publication or 'published'
    row['modified'] = when
    row['updated_at'] = when
    old_fields, new_fields = field_snapshot(before), field_snapshot(row)
    changes = {key: {'old': old_fields.get(key), 'new': new_fields.get(key)}
               for key in old_fields.keys() | new_fields.keys()
               if old_fields.get(key) != new_fields.get(key)}
    items[identifier] = row
    state['updated_at'] = when
    return {'id':identifier, 'time':when, 'operation':'edit' if before else 'publish',
            'changes':changes, 'old_revision':revision(before) if before else None,
            'new_revision':revision(row), 'old_locks':before.get('manual_locks', []),
            'new_locks':row['manual_locks'],
            'old_publication':before.get('manual_publication', 'published') if before else None,
            'new_publication':row.get('manual_publication', 'published')}
