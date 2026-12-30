"""Shared public-card field definitions and manual overrides."""
import hashlib
import json

FIELDS = ('url', 'original_title', 'title_ru', 'original_description', 'teaser_ru', 'source',
          'source_display', 'published_at', 'authors', 'language', 'doi', 'reference_id', 'type',
          'categories', 'tags', 'alternatives')
DEPENDENCIES = {
    'original_title': ('title',),
    'title_ru': ('title', 'title_language', 'translation_method'),
    'teaser_ru': ('description', 'annotation', 'annotation_method'),
    'published_at': ('date', 'date_kind', 'publication_date_precision'),
    'source': ('source_display',),
}


def visible_items(state):
    return [row for row in state.get('items', {}).values() if not row.get('editor_hidden')]


def values(row):
    values = {key: row.get(key) for key in FIELDS}
    values['original_title'] = row.get('original_title') or row.get('title')
    values['teaser_ru'] = row.get('teaser_ru', row.get('description'))
    if values['published_at'] is None and row.get('date_kind') != 'discovery':
        values['published_at'] = row.get('date')
    return values


def revision(row):
    token = [list(values(row).values()), sorted(row.get('editor_locks', [])), bool(row.get('editor_hidden'))]
    return hashlib.sha256(json.dumps(token, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def preserve(previous, incoming):
    locks = set(previous.get('editor_locks', ()))
    if not locks:
        return incoming
    baseline = dict(previous.get('editor_auto', {}))
    for key in locks:
        keys = (key, *DEPENDENCIES.get(key, ()))
        if key in incoming and incoming.get(key) != previous.get(key):
            baseline[key] = incoming[key]
        for field in keys:
            if field in previous:
                incoming[field] = previous[field]
            else:
                incoming.pop(field, None)
    if baseline:
        incoming['editor_auto'] = baseline
    return incoming
