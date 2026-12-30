"""Opt-in public proposal entrypoint; no secret values in generated HTML."""
from html import escape
import re
from urllib.parse import urlsplit


def render(worker_origin=None, sitekey=None, *, enabled=False):
    if not enabled:
        return ''
    try:
        origin = urlsplit(worker_origin or '')
        if (origin.scheme != 'https' or not origin.hostname or origin.username or origin.password
                or origin.port or origin.path not in ('', '/') or origin.query or origin.fragment
                or not re.fullmatch(r'[A-Za-z0-9.-]+', origin.hostname)
                or not re.fullmatch(r'[A-Za-z0-9_-]{10,100}', sitekey or '')):
            raise ValueError('INVALID_EDITOR_PUBLIC_CONFIG')
    except (TypeError, ValueError):
        raise ValueError('INVALID_EDITOR_PUBLIC_CONFIG') from None
    endpoint=escape('https://'+origin.hostname+'/api/suggest',quote=True)
    key=escape(sitekey,quote=True)
    return (
        f'<div data-lenr-suggest data-endpoint="{endpoint}" data-sitekey="{key}">'
        '<button type="button" data-open>Предложить материал</button>'
        '<dialog aria-labelledby="suggest-heading"><h2 id="suggest-heading">Предложить материал</h2>'
        '<form><p><label>Ссылка на публикацию <input name="url" type="url" required maxlength="2048"></label></p>'
        '<p><label>Комментарий <textarea name="comment" maxlength="1000" rows="3"></textarea></label></p>'
        '<div data-challenge></div><p role="status" aria-live="polite"></p>'
        '<button type="submit" disabled>Отправить</button> <button type="button" data-close>Закрыть</button>'
        '</form></dialog><script defer src="/assets/lenr-suggest.js"></script></div>'
    )
