import json
import shutil
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright

base='https://387.su'
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=shutil.which('google-chrome'))
    page=browser.new_page(viewport={'width':390,'height':844})
    manifest=page.request.get(base+'/lenr/data/manifest.json').json()
    added=[row for row in manifest['entries'] if row.get('listing_ready_at')]
    assert len({row['id'] for row in manifest['entries']})==manifest['total']
    assert manifest['total'] > 393
    latest=max(row['listing_ready_at'] for row in added)
    new=[row for row in added if row['listing_ready_at']==latest]
    assert new
    candidates={row['id'] for row in added if row['listing_ready_at']>'2026-12-29T22:00:00'}
    row=None
    for period in sorted({record['date'][:7] for record in added if record['id'] in candidates},reverse=True):
        path='/lenr/data/snapshots/'+manifest['snapshot']+'/'+period+'.json'
        row=next((record for record in page.request.get(base+path).json()
                  if record['id'] in candidates and record.get('topic_status')),None)
        if row:
            break
    assert row, 'No publicly marked provisional card'
    assert row['title'] and row['url'].startswith('https://')
    query=urlencode({'sort':'added','q':row['title'][:45]})
    assert page.goto(base+'/lenr/?'+query).ok
    card=page.locator('#results article').filter(has_text=row.get('title_ru') or row['title']).first
    expect(card).to_be_visible()
    expect(card.get_by_role('link',name='Первоисточник →')).to_have_attribute('href',row['url'])
    if row.get('date_kind')=='discovery':
        expect(card.locator('time')).to_contain_text('Обнаружено')
    expect(card).to_contain_text('Тематическая связь требует уточнения')
    if not row.get('description'):
        assert card.locator(':scope > p').count()==1
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.goto(base+'/').ok
    edition=page.locator('[data-issue-date]').first.get_attribute('data-issue-date')
    assert edition and edition >= '2026-12-29'
    assert page.goto(base+'/adm/').ok
    expect(page.get_by_role('heading',name='Оперативное размещение LENR')).to_be_visible()
    expect(page.locator('#publication')).to_contain_text('Публикация проверена',timeout=20000)
    report=page.request.get(base+'/status/report.json').json()
    assert report['current']['items']==manifest['total']
    assert (report['current']['active'],report['current']['channels'])==(40,66)
    print(json.dumps(dict(live=manifest['total'],version=manifest['version'],radar=len(added),
                          status_report=report['current']['items'],active=report['current']['active'],channels=report['current']['channels'],newspaper_issue=edition,title=row['title'][:100],description=bool(row.get('description'))),
                     ensure_ascii=False))
