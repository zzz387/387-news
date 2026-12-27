from playwright.sync_api import sync_playwright
from urllib.parse import urlencode,urlsplit
from zipfile import ZipFile
from io import BytesIO
import json,shutil
URL='https://387.su'
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=shutil.which('google-chrome'))
    page=browser.new_page(viewport={'width':390,'height':844})
    errors=[]
    page.on('pageerror',lambda e: errors.append(type(e).__name__))
    page.route('**/*',lambda route:route.continue_() if urlsplit(route.request.url).hostname=='387.su' else route.abort())
    page.set_default_timeout(10000)
    def visit(path):
        result=page.goto(path if path.startswith(URL) else URL+path,wait_until='domcontentloaded')
        assert result.ok
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),path
    catalog=page.request.get(URL+'/lenr/data/sources.json').json()
    manifest=page.request.get(URL+'/lenr/data/manifest.json').json()
    assert manifest['total']>=264
    assert len({r['source_id'] for r in manifest['entries']} - {r['id'] for r in catalog['sources']})==0
    visit('/lenr/')
    assert page.locator('#source-panel').is_hidden()
    page.click('#source-toggle')
    assert page.locator('#source-toggle').inner_text()==f'Источники ({len(catalog["sources"])}) ▴'
    page.fill('#source-panel input','Российский научный фонд')
    page.wait_for_selector('.source-entry')
    assert page.locator('.source-entry a[target=_blank]').first.get_attribute('href').endswith('rscf.ru/')
    page.locator('.source-entry a').last.click()
    page.wait_for_selector('article')
    assert 'source_id=RSF' in page.url
    assert page.evaluate("Array.from(document.querySelectorAll('article')).every(x=>x.querySelectorAll('a').length===1 && x.lastElementChild.textContent==='Первоисточник →')")
    visit('/lenr/sources/')
    page.wait_for_selector('.source-list details')
    page.select_option('#source-panel [name=status]','Мониторинг работает')
    assert page.locator('.source-entry').count()==sum(x['status']=='Мониторинг работает' for x in catalog['sources'])
    with ZipFile(BytesIO(page.request.get(URL+'/lenr/data/sources.xlsx').body())) as z:
        assert 'Источники LENR' in z.read('xl/workbook.xml').decode()
    assert page.request.get(URL+'/lenr/data/sources.csv').ok
    count=0
    for route in ('/lenr/','/lenr/grants/'):
        visit(route)
        page.wait_for_selector('article')
        links=page.locator('.lenr-archive a').evaluate_all('(links)=>links.map(a=>a.href)')
        for link in links:
            visit(link)
            page.wait_for_selector('article')
        count+=len(links)
    for route in ('/lenr/stats/','/adm/','/lenr/sources/'):
        visit(route)
        assert page.locator('meta[name=robots]').get_attribute('content')=='noindex, nofollow'
    visit('/adm/')
    page.wait_for_function('document.querySelector("#publication").textContent.includes("Публикация проверена")')
    report=page.request.get(URL+'/adm/lenr-routes.json').json()
    assert report['progress']['sources_total']>=1058 and report['progress']['sources_tested']>=637
    assert report['progress']['mode']=='NORMAL_MONITORING'
    assert report['progress']['phase']=='COMPLETE'
    assert report['progress']['sources_accounted']==report['progress']['sources_total']
    assert report['progress']['alternatives_checked']==report['progress']['alternatives_total']
    assert 'NORMAL_MONITORING' in page.locator('body').inner_text()
    assert 1<=report['progress']['last_batch']['workers']<=4
    assert page.locator('progress[aria-label="Первый этап"]').count()==1
    assert page.request.get(URL+'/adm/lenr-routes.csv').ok
    assert page.get_by_role('heading',name='Индивидуальное восстановление источников').is_visible()
    assert page.get_by_role('heading',name='SOURCE_RECOVERY 2.0').is_visible()
    assert page.get_by_role('heading',name='Очередь подготовки тизеров').is_visible()
    directory=page.request.get(URL+'/adm/lenr-recovery-v2.json').json()
    assert len(directory)>=1058 and len({row['source_id'] for row in directory})==len(directory)
    assert all(isinstance(row.get('active_in_daily'),bool) for row in directory)
    for source_id, parser in (('BE','brillouin-card-v1'),('FUND-NTI','nti-news-card-v2')):
        channel=next(row for row in directory if row['source_id']==source_id)
        assert channel['qualified'] and channel['active_in_daily'] and channel['parser']==parser
    chme=next(row for row in directory if row['source_id']=='CHME')
    cross=next(row for row in directory if row['source_id']=='CROSS')
    assert chme['qualified'] and chme['active_in_daily'] and chme['parser']=='openaire-publications-v1'
    assert chme['endpoint'].startswith('https://api.openaire.eu/')
    assert sum(row.get('inventory_group')=='RESERVE' for row in directory)==372
    assert all(row.get('matched_source_ids') for row in directory if row['status']=='REGISTRY_ALIAS')
    print(json.dumps(dict(CROSS=cross['daily_status'],CHME=chme['daily_status'],
                          CHME_route=chme['endpoint'],published=manifest['total'],
                          coverage=sum(row['qualified'] for row in directory))))
    assert page.request.get(URL+'/adm/lenr-recovery-v2.csv').ok
    for book in ('v2','owner'):
        response=page.request.get(URL+f'/adm/lenr-recovery-{book}.xlsx')
        assert response.ok
        with ZipFile(BytesIO(response.body())) as workbook:
            assert workbook.testzip() is None
    for name in ('problems','connected'):
        rel=f'/adm/lenr-recovery-{name}.xlsx'
        assert page.locator(f'a[href="{rel}"]').count()==1
        response=page.request.get(URL+rel)
        assert response.ok
        with ZipFile(BytesIO(response.body())) as workbook:
            assert workbook.testzip() is None
            assert b'<row>' in workbook.read('xl/worksheets/sheet1.xml')
    with ZipFile(BytesIO(page.request.get(URL+'/adm/lenr-routes.xlsx').body())) as z:
        assert 'Источники LENR' in z.read('xl/workbook.xml').decode()
    for month,doi in [('2025-01','18172222'),('2026-02','18669383'),('2026-02','18672279'),('2026-07','20955035'),('2026-07','s41467-026-74421-1'),('2026-11','23933871'),('2026-12','/cold-fusions-next-frontier-engineering-the-nuclear-active-environment/')]:
        rows=page.request.get(URL+'/lenr/data/snapshots/'+manifest['snapshot']+'/'+month+'.json').json()
        match=next(row for row in rows if row['url'].endswith(doi))
        assert match['original_title'] and match['title_ru'] and match['teaser_ru'] and match['teaser_evidence_url']
    rows=page.request.get(URL+'/lenr/data/snapshots/'+manifest['snapshot']+'/2026-12.json').json()
    new = next(row for row in rows if '/could-electrons-be-trapped-light-marc-fleury-' in row['url'])
    assert 'Флёри' in new['title_ru'] and len(new['teaser_ru'])>=250
    assert new['teaser_evidence_url']==new['url']
    ruer=next(row for row in rows if '/engineering-cold-fusion-jacques-ruer-' in row['url'])
    assert 'Рюэ' in ruer['title_ru'] and len(ruer['teaser_ru'])>=250
    february=page.request.get(URL+'/lenr/data/snapshots/'+manifest['snapshot']+'/2026-02.json').json()
    preprint=next(row for row in february if row['url']=='https://doi.org/10.31224/6438')
    assert 'экранирования' in preprint['title_ru'] and len(preprint['teaser_ru'])>=250
    review=next(row for row in february if 'book-review-the-pico-physics-revolution' in row['url'])
    assert 'Бреши' in review['title_ru'] and len(review['teaser_ru'])>=250
    october=page.request.get(URL+'/lenr/data/snapshots/'+manifest['snapshot']+'/2026-10.json').json()
    recovered=[row for row in october if row['url']=='https://doi.org/10.1103/ycnn-yqbx']
    assert len(recovered)==1 and manifest['total']>=265
    article=recovered[0]
    assert article['original_title']=='Spontaneous nuclear fusion'
    assert article['title_ru']=='Эксперимент по синтезу дейтерия при тепловых энергиях'
    assert len(article['teaser_ru'])>=250
    assert article['source_id']=='PRRESEARCH' and article['teaser_evidence_url'].startswith('https://api.openaire.eu/')
    assert next(row for row in catalog['sources'] if row['id']=='PRRESEARCH')['name']=='Physical Review Research'
    for month,url,source in (
        ('2026-08','https://ntrs.nasa.gov/citations/20260007648','NTRS'),
        ('2026-01','https://doi.org/10.48550/arxiv.2601.09996','ARX'),
        ('2025-03','https://doi.org/10.3390/ma18061331','MATERIALSMDPI'),
        ('2025-07','https://prespacetime.com/index.php/pst/article/view/2039','PSTJ'),
        ('2026-04','https://doi.org/10.5281/zenodo.19456404','ZEN'),
        ('2025-09','https://doi.org/10.1016/j.physletb.2025.139816','PHYSLETB'),
        ('2026-12','https://www.altsci.net/does-ball-lightning-reveal-a-new-type-of-fusion-energy/','H68EC128D4E'),
    ):
        articles=page.request.get(URL+'/lenr/data/snapshots/'+manifest['snapshot']+'/'+month+'.json').json()
        matches=[row for row in articles if row['url']==url]
        assert len(matches)==1,(month,url,len(matches))
        assert matches[0]['source_id']==source and matches[0]['original_title']
        minimum=120 if source=='ZEN' else 250
        assert minimum<=len(matches[0]['teaser_ru'])<=500
    deterministic = [row for row in manifest['entries']
                     if row.get('editorial_method')=='non_ai' and row.get('ai_used') is False]
    for width in (390,1440):
        page.set_viewport_size(dict(width=width,height=900))
        if deterministic:
            wanted=deterministic[0]
            args=urlencode([('tags','Без ИИ'),('source_id',wanted['source_id']),('year',wanted['date'][:4])])
            visit('/lenr/?'+args)
            page.wait_for_selector('#results article')
            card=page.locator('#results article').first
            assert card.locator('a').count()==1
            badge=card.locator('details').get_by_text('Без ИИ',exact=False)
            assert not badge.is_visible()
            card.locator('summary').click()
            assert badge.is_visible()
        else:
            assert 'Без ИИ' not in manifest['entries'][0].get('tags',[])
    visit('/adm/')
    assert page.get_by_role('columnheader',name='Причина редакционной проверки').is_visible()
    assert page.get_by_role('columnheader',name='Способ редакционной обработки').is_visible()
    assert page.get_by_text('Отправлено на дополнительную редакционную проверку',exact=True).is_visible()
    assert page.get_by_text('LENR-2026-12-28',exact=True).is_visible()
    hypotheses=[row for row in manifest['entries'] if 'Гипотезы' in row.get('tags',[])]
    assert hypotheses
    for width in (390,1440):
        page.set_viewport_size(dict(width=width,height=900))
        args=urlencode([('tags','Гипотезы'),('tags','Без ИИ'),('editorial_category','D')])
        visit('/lenr/?'+args)
        page.wait_for_selector('#results article')
        assert page.locator('#results article h2').count()>0
        assert 'Гипотезы' in page.locator('#results article').first.inner_text()
        assert 'Материал по теме' not in page.locator('#results article h2').first.inner_text()
    visit('/adm/')
    visit('/lenr/sources/')
    page.fill('#source-panel input','Clean Planet')
    page.wait_for_selector('.source-entry a[href*="/en/news/"]')
    page.set_viewport_size(dict(width=1440,height=900))
    visit('/lenr/?q=ниобий')
    page.wait_for_selector('article')
    visit('/')
    assert 'LENR' not in page.locator('header').inner_text()
    assert not errors,errors
    print(json.dumps(dict(version=manifest['version'],rows=manifest['total'],non_ai=len(deterministic),sources=len(catalog['sources']),reserve=len(catalog['reserve']),period_links=count,browser='passed',route_progress={k:v for k,v in report['progress'].items() if k not in ('errors','by_status')})))
    browser.close()

