import json
import shutil
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright

base = 'https://387.su'
with sync_playwright() as pw:
    chrome=shutil.which('google-chrome')
    browser=pw.chromium.launch(executable_path=chrome)
    page=browser.new_page(viewport={'width':390,'height':844})
    manifest=page.request.get(base+'/lenr/data/manifest.json').json()
    entries=manifest['entries']
    assert len({row['id'] for row in entries})==manifest['total']
    assert all(a['timestamp']>=b['timestamp'] for a,b in zip(entries,entries[1:]))
    known='10.5281/zenodo.25692871'
    path='/lenr/data/snapshots/'+manifest['snapshot']+'/2026-12.json'
    december=page.request.get(base+path).json()
    matches=[row for row in december if known in row['url']]
    assert len(matches)==1 and matches[0]['date']=='2026-12-27'
    search=urlencode({'q':'гидридах металлов','from':'2026-12-27','to':'2026-12-27'})
    assert page.goto(base+'/lenr/?'+search).ok
    expect(page.locator('#results article').filter(has_text='как различить вклад топлива')).to_have_count(1)
    assert page.goto(base+'/adm/').ok
    expect(page.locator('#publication')).to_contain_text('Публикация проверена',timeout=20000)
    coverage=page.request.get(base+'/adm/lenr-archive-coverage.csv')
    assert coverage.ok and 'proved_days' in coverage.text().splitlines()[0]
    assert page.goto(base+'/status').ok
    expect(page.locator('#status-updated')).to_contain_text('Обновлено в')
    report=page.request.get(base+'/status/report.json').json()
    print(json.dumps(dict(live=manifest['total'],version=manifest['version'],
                          latest=entries[0]['date'],status_report=report['current']['items'],
                          coverage_rows=len(coverage.text().splitlines())-1)))
