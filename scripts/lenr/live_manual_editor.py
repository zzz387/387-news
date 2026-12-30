"""Read-only browser verification of the deployed Pages surface."""
import json
import shutil
from playwright.sync_api import expect, sync_playwright

base='https://387.su'
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=shutil.which('google-chrome'))
    page=browser.new_page(viewport={'width':390,'height':844})
    manifest=page.request.get(base+'/lenr/data/manifest.json').json()
    assert manifest['total']>=578 and len(manifest['entries'])==manifest['total']
    indexed=next(x for x in manifest['entries'] if x.get('url'))
    assert page.goto(base+'/lenr/?id='+indexed['id']).ok
    expect(page.locator('#results article')).to_have_count(1)
    page.get_by_text('Предложить материал',exact=True).click()
    expect(page.get_by_label('Ссылка на публикацию')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    gateway=page.request.get(base+'/api/lenr/health')
    assert page.goto(base+'/adm/#lenr-editor').ok
    expect(page.get_by_role('heading',name='Редактор LENR')).to_be_visible()
    expect(page.get_by_role('button',name='Войти в редактор')).to_be_visible()
    assert page.goto(base+'/status/').ok
    assert page.goto(base+'/').ok
    edition=page.locator('[data-issue-date]').first.get_attribute('data-issue-date')
    assert edition and edition>='2026-12-30'
    print(json.dumps(dict(version=manifest['version'],published=manifest['total'],
                          gateway_http=gateway.status,newspaper_issue=edition)))
