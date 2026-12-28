import os
import shutil
import re
from playwright.sync_api import sync_playwright, expect
base=os.environ.get('STATUS_TEST_URL','https://387.su')
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=shutil.which('chromium') or shutil.which('google-chrome'), args=['--no-sandbox'])
    from urllib.request import urlopen
    for path in ('/', '/lenr/', '/adm/'):
        with urlopen(base+path, timeout=20) as response:
            assert response.status == 200
    for size in ([1280,900],[390,844]):
        page=browser.new_page(viewport=dict(zip(('width','height'),size)),has_touch=size[0]<400,is_mobile=size[0]<400)
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        assert page.goto(base+'/status').ok
        expect(page.get_by_role('heading',name='Статус',exact=True)).to_be_visible()
        expect(page.locator('nav a[href="/status/"]')).to_have_count(1)
        expect(page.locator('#status-updated')).to_contain_text('Обновлено в')
        expect(page.locator('#status-periods [aria-pressed=true]')).to_have_text('7 дней')
        assert page.locator('#status-content section.status-section h2').all_text_contents()==['Мониторинг LENR','Газета 387 News','Состояние проекта']
        assert page.locator('#status-range').inner_text().endswith('7 дн.')
        for name,value in [('30 дней',30),('90 дней',90),('Год',365)]:
            page.get_by_role('button',name=name,exact=True).click()
            assert page.locator('#status-range').inner_text().endswith(f'{value} дн.')
        page.locator('#status-sections button[value=press]').click()
        expect(page.locator('#status-lenr')).not_to_be_visible()
        expect(page.locator('#status-press')).to_be_visible()
        page.locator('#status-sections button[value=lenr]').click()
        expect(page.locator('#status-press')).not_to_be_visible()
        page.locator('#status-periods button[value=custom]').click()
        page.locator('[name=from]').fill('2026-12-24')
        page.locator('[name=through]').fill('2026-12-25')
        page.get_by_role('button',name='Применить').click()
        expect(page.locator('#status-range')).to_have_text('24.12.2026 — 25.12.2026 · 2 дн.')
        page.locator('#status-periods button[value=all]').click()
        page.locator('#status-map').scroll_into_view_if_needed()
        expect(page.locator('#geo-total')).to_have_text(re.compile(r'Подтверждена география [1-9]'))
        page.get_by_role('button',name='Приблизить карту').click()
        page.locator('#geo-choice').select_option(index=1)
        page.locator('#geo-details summary').click()
        expect(page.locator('#geo-details a').first).to_be_visible()
        assert page.locator('#status-map').evaluate('(m) => m.width > 0 && m.height > 0')
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        assert not errors, errors
        print('Chromium',size,'periods, custom dates, navigation, map, layout verified')
