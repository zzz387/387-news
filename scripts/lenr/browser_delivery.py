"""Reconcile an assembled snapshot with all cards rendered by the public browser."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlencode

from .monitor import atomic


def expected_rows(directory, manifest):
    rows = []
    for period in manifest['files']:
        rows.extend(json.loads((directory / f'{period}.json').read_text()))
    return sorted(rows, key=lambda row: (row.get('date_kind') == 'discovery',
                                         -row['timestamp'], row['id']))


def without_ai(row):
    return row.get('editorial_method') == 'non_ai' and row.get('ai_used') is False


def card_fields(expected):
    return dict(
        id=expected['id'], date=expected['date'],
        title=expected.get('title_ru') or expected['title'],
        teaser=expected.get('teaser_ru') or expected.get('description') or '',
        url=expected['url'],
        metadata=' · '.join(filter(None, [expected.get('source'), expected.get('country'),
            expected.get('type'), expected.get('scientific_status'), expected.get('topic_status'),
            *expected.get('tags', [])])),
        without_ai=without_ai(expected),
    )


def inspect(page, base, manifest, rows, receipt):
    from playwright.sync_api import expect

    errors = []
    page.on('pageerror', lambda error: errors.append(type(error).__name__))
    assert page.goto(base + '/lenr/').ok, 'LENR_BROWSER_ROUTE_FAILED'
    expect(page.locator('#results')).to_have_attribute('data-version', manifest['version'])
    cards = page.locator('#results article')
    for count in range(24, len(rows), 24):
        expect(cards).to_have_count(count)
        page.locator('#more').click()
    expect(cards).to_have_count(len(rows))
    expect(page.locator('#more')).to_be_hidden()
    expect(page.locator('#missing')).to_be_empty()
    actual = cards.evaluate_all("""cards => cards.map(card => ({
        id: card.dataset.id,
        date: card.querySelector('time').dateTime,
        title: card.querySelector('h2').textContent,
        teaser: card.querySelector('.lenr-card-teaser')?.textContent || '',
        url: card.querySelector('.lenr-card-source').getAttribute('href'),
        metadata: card.querySelector('.lenr-card-meta').textContent,
        without_ai: [...card.querySelectorAll('details')].some(d =>
            d.querySelector('summary')?.textContent === 'О материале' && d.textContent.includes('Без ИИ'))
    }))""")
    observed = {card['id']: card for card in actual}
    expected_cards = [card_fields(row) for row in rows]
    canonical = page.evaluate('(urls) => urls.map(url => new URL(url).href)',
                              [card['url'] for card in expected_cards])
    receipt['mismatched_fields'] = {}
    for fields, href in zip(expected_cards, canonical, strict=True):
        uid = fields['id']
        fields['url'] = href
        if uid not in observed:
            continue
        different = [key for key, value in fields.items() if observed[uid].get(key) != value]
        if different:
            receipt['mismatched_fields'][uid] = different
        else:
            receipt['confirmed_ids'].append(uid)
    receipt['missing_ids'] = sorted({row['id'] for row in rows} - observed.keys())
    receipt['extra_ids'] = sorted(observed.keys() - {row['id'] for row in rows})
    assert len(receipt['confirmed_ids']) == len(rows), 'LENR_BROWSER_CARD_MISMATCH'
    assert [row['id'] for row in actual] == [row['id'] for row in rows], 'LENR_BROWSER_SORT_MISMATCH'
    annotated = next((row for row in rows if without_ai(row)), None)
    if annotated:
        page.goto(base + '/lenr/?' + urlencode({'tags': 'Без ИИ'}))
        expect(page.locator('#result-count')).to_have_text(
            'Найдено публикаций · ' + str(sum(map(without_ai, rows))))
        expect(cards.first.locator('details', has_text='О материале').get_by_text('Без ИИ', exact=False)).to_be_hidden()
        page.goto(base + '/lenr/?' + urlencode({'id': annotated['id']}))
        expect(cards).to_have_count(1)
        expect(cards.first).to_have_attribute('data-id', annotated['id'])
        page.get_by_text('О материале', exact=True).click()
        expect(cards.first.get_by_text('Без ИИ', exact=False).last).to_be_visible()
    if rows:
        first = rows[0]
        page.goto(base + '/lenr/?' + urlencode({'q': first['title']}))
        expect(page.locator(f'#results [data-id="{first["id"]}"]')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'LENR_BROWSER_MOBILE_OVERFLOW'
    for route in ('/adm/', '/status/', '/'):
        assert page.goto(base + route).ok, 'LENR_BROWSER_ROUTE_FAILED ' + route
        if route == '/adm/':
            expect(page.get_by_role('button', name='Войти в редактор')).to_be_visible()
        elif route == '/':
            expect(page.locator('[data-issue-date]').first).to_be_attached()
    assert not errors, 'LENR_BROWSER_SCRIPT_ERROR'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--base', default='https://387.su')
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    directory = args.root / 'lenr/data'
    manifest = json.loads((directory / 'manifest.json').read_text())
    rows = expected_rows(directory, manifest)
    receipt = dict(state_version=manifest['version'], snapshot=manifest['snapshot'],
                   code_version=os.getenv('LENR_CODE_SHA') or os.getenv('GITHUB_SHA'),
                   deployment_run=os.getenv('GITHUB_RUN_ID'), attempt=os.getenv('GITHUB_RUN_ATTEMPT'),
                   confirmed_ids=[], out_of_scope='Hidden records excluded by publication projection',
                   expected_total=len(rows), status='UNCONFIRMED')
    try:
        with sync_playwright() as playwright:
            chrome = shutil.which('google-chrome') or shutil.which('chromium')
            browser = playwright.chromium.launch(executable_path=chrome)
            inspect(browser.new_page(viewport={'width': 390, 'height': 844}), args.base, manifest, rows, receipt)
        receipt['status'] = 'BROWSER_VERIFIED'
    except Exception as exc:
        receipt['reason'] = str(exc).splitlines()[0][:240]
        raise
    finally:
        receipt['checked_at'] = datetime.now(timezone.utc).isoformat()
        receipt['unconfirmed_ids'] = sorted({row['id'] for row in rows} - set(receipt['confirmed_ids']))
        atomic(args.receipt, receipt)
        print(json.dumps({key: receipt[key] for key in ('state_version','snapshot','status','expected_total','checked_at')}),
              flush=True)


if __name__ == '__main__':
    main()
