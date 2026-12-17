"""Read the deployed site in Chrome without editorial permissions."""
from playwright.sync_api import sync_playwright
from urllib.parse import urlsplit
import json,shutil
url='https://387.su'
with sync_playwright() as pw:
    chrome=shutil.which('google-chrome') or shutil.which('chromium')
    browser=pw.chromium.launch(executable_path=chrome)
    p=browser.new_page(viewport={'width':390,'height':844})
    errors=[]
    p.on('pageerror',lambda exc:errors.append(type(exc).__name__))
    p.set_default_timeout(20000)
    p.route('**/*',lambda route:route.continue_() if urlsplit(route.request.url).hostname=='387.su' else route.abort())
    def visit(path):
        dest=path if path.startswith('https://387.su/') else url+path
        response=p.goto(dest,wait_until='domcontentloaded')
        assert response.ok, response.status
        assert p.locator('meta[name=robots]').get_attribute('content')=='noindex, nofollow'
        assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
    m=p.request.get(url+'/lenr/data/manifest.json').json()
    assert m['total']>=210
    print(json.dumps({'live_version':m['version'],'manifest_count':m['total']}),flush=True)
    total=0
    for target in ('/lenr/','/lenr/grants/'):
        visit(target)
        p.wait_for_selector('article')
        assert p.locator('#advanced').is_hidden()
        p.click('#toggle')
        assert p.locator('#advanced').is_visible()
        assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
        p.click('#close')
        n=int(p.inner_text('#result-count').split()[-1])
        while p.locator('article').count()<n:
            prev=p.locator('article').count()
            p.click('#more')
            p.wait_for_function('n=>document.querySelectorAll("article").length>n',arg=prev)
        assert not p.inner_text('#missing')
        assert p.evaluate("Array.from(document.querySelectorAll('article')).every(x=>x.querySelectorAll('a').length===1 && x.lastElementChild.textContent==='Первоисточник →' && x.lastElementChild.href.startsWith('http'))")
        assert 'Тип публикации не устанавливает' not in p.inner_text('body')
        if target=='/lenr/':
            entries=sorted(m['entries'],key=lambda x:(-x['timestamp'],x['id']))
            assert p.locator('time').all_text_contents()==[e['date'][:10] for e in entries]
        else:
            assert n==sum(bool(x.get('grant') or x.get('funding_kind')) for x in m['entries'])
            assert 'Россия' in p.inner_text('main')
        links=p.locator('.lenr-archive a').evaluate_all('(links)=>links.map(a=>a.href)')
        print(json.dumps({'checked':target,'cards':n,'periods':len(links)}),flush=True)
        for link in links:
            assert '?' in link and '.json' not in link
            visit(link)
            p.wait_for_selector('article')
            assert p.evaluate('''() => {let p=new URLSearchParams(location.search);return [...document.querySelectorAll('time')].every(x=>p.get('year')?x.dateTime.startsWith(p.get('year')):x.dateTime.slice(0,10)>=p.get('from').slice(0,x.dateTime.length)&&x.dateTime.slice(0,10)<=p.get('to'))}''')
            total+=1
    p.set_viewport_size(dict(width=1440,height=960))
    visit('/lenr/?q=ниобий')
    p.wait_for_selector('article')
    visit('/lenr/stats/')
    assert 'Охват исследования' in p.inner_text('main')
    visit('/lenr/sources/')
    visit('/adm/')
    p.wait_for_function('document.querySelector("#publication").textContent.includes("Публикация проверена")')
    report=p.request.get(url+'/adm/lenr-coverage.json').json()
    assert all(len(report[y])>=1044 for y in ('2025','2026'))
    assert not errors,errors
    print(json.dumps(dict(live_periods_tested=total,read_only_routes=5,errors=len(errors),status='OK')),flush=True)
    browser.close()
