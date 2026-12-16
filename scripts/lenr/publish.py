"""Generate read-only pages from the public projection of the monitoring state."""
from collections import Counter
from html import escape
import argparse
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from .monitor import registry,source_rows,atomic,ROOT
from .network import url,FetchError

NAV = [('Все публикации','/lenr/'),('Финансирование','/lenr/grants/'),
       ('Исследования','/lenr/?view=research'),('Разработки','/lenr/?view=development'),
       ('Патенты','/lenr/?view=patent'),('Конференции','/lenr/?view=event'),
       ('Статистика','/lenr/stats/'),('Источники','/lenr/sources/')]


def table(columns, rows):
    return '<div class="lenr-scroll"><table><thead><tr>'+''.join('<th scope="col">'+escape(c)+'</th>' for c in columns)+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+escape(str(v if v is not None else 'Не установлено'))+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>'


def page(path,title,body,section=True):
    path.parent.mkdir(parents=True,exist_ok=True)
    links = ''.join(f'<a href="{href}">{escape(label)}</a>' for label,href in NAV) if section else ''
    nav = f'<nav class="lenr-nav" aria-label="Разделы LENR">{links}</nav>' if section else ''
    path.write_text(f'''<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex, nofollow">
<title>{escape(title)} · 387 News</title><link rel="icon" href="/favicon.svg"><link rel="stylesheet" href="/assets/style.css">
<link rel="stylesheet" href="/assets/lenr.css"><script defer src="/assets/lenr.js"></script></head>
<body><header class="mast wrap"><a class="logo" href="/">387 <span>NEWS</span></a></header>
<main class="wrap lenr">{nav}<h1>{escape(title)}</h1>{body}</main></body></html>''',encoding='utf-8')


FILTERS = '''<form id="filters"><label>Поиск <input name="q" type="search"></label>
<label>С даты <input name="from" type="date"></label><label>По дату <input name="to" type="date"></label>
<label>Сортировка <select name="sort"><option value="date">По публикации</option><option value="detected">По обнаружению</option></select></label>
<div id="facets"></div><button type="submit">Применить</button> <button type="reset">Сбросить</button></form>
<p id="result-count" aria-live="polite"></p><div id="results"></div>
<button id="more" hidden>Ещё</button> <button id="csv">CSV</button> <button id="json">JSON</button>
<noscript>Для поиска и фильтров нужен JavaScript. Данные доступны по месяцам.</noscript>'''


def render(root, state):
    data = registry()
    sources = source_rows(data)+state.get('discovered',[])
    statuses = state.get('sources',{})
    items = list(state.get('items',{}).values())
    cycles = state.get('cycles',[])
    source_names = {s['source_id']:s['name'] for s in sources}
    months = {}
    counts = Counter()
    today = datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()
    for raw in items:
        try:
            loc = url(raw['url'])
        except FetchError:
            continue
        item = {key:raw.get(key) for key in ('id','title','date','description','detected','country','language','relevance','tags','type','deadline','grant','historical','entities','annotation','changes','funding_kind','amount','currency','ano')}
        item.update(url=loc, source=source_names.get(raw['source'],raw['source']))
        month = item['date'][:7]
        if len(month)!=7 or not month.replace('-','').isdigit():
            continue
        months.setdefault(month,[]).append(item)
        counts[month]+=1
    target=root/'lenr'
    for month, rows in months.items():
        atomic(target/'data'/f'{month}.json',rows)
    atomic(target/'data/index.json',sorted(months,reverse=True))
    archive = ''.join(f'<li><a href="/lenr/data/{m}.json">{m}</a> · {counts[m]}</li>' for m in sorted(months,reverse=True))
    page(target/'index.html','Мониторинг LENR',
         '<p class="lenr-callout"><a href="/lenr/grants/">Возможности финансирования →</a></p>'
         +FILTERS+'<details><summary>Архив по месяцам</summary><ul>'+archive+'</ul></details>')
    page(target/'grants/index.html','Возможности финансирования',
         '<p>Россия показана первой. Условия участия АНО, суммы, сроки и статус следует сверять с официальной документацией. При отсутствии данных поле отмечено как неустановленное.</p>'
         '<div data-grants></div>'+FILTERS)
    page(target/'sources/index.html','Источники LENR',table(
        ['Источник','Страна','Очередь','Метод','Результат','Последняя проверка'],
        [(s['name'],s.get('country'),s['stage'],statuses.get(s['source_id'],{}).get('method'),
          statuses.get(s['source_id'],{}).get('code','Ожидает проверки'),statuses.get(s['source_id'],{}).get('checked')) for s in sources]))
    series = ''.join(f'<li>{m} <meter min="0" max="{max(counts.values(),default=1)}" value="{n}"></meter> {n}</li>' for m,n in sorted(counts.items()))
    dimensions = ''.join(f'<h2>{label}</h2>'+table([label,'Записи'],Counter(str(i.get(key) or 'Не установлено') for i in items).most_common())
                         for label,key in [('Страна','country'),('Язык','language'),('Источник','source'),('Тип','type'),('Релевантность','relevance')])
    year_rows = []
    for year in sorted({i['date'][:4] for i in items}):
        rows = [i for i in items if i['date'].startswith(year)]
        year_rows.append((year,len(rows),sum(i.get('grant') is True for i in rows),
                          sum(bool(i.get('funding_kind')) for i in rows),
                          sum(i.get('grant') is True and i.get('country')=='RU' for i in rows)))
    yearly = '<h2>Публикации по годам</h2>'+table(['Год','Материалы','Конкурсы','Инвестиции','Конкурсы в России'],year_rows)
    page(target/'stats/index.html','Статистика LENR',
         yearly+'<h2>Публикации по месяцам</h2><ul>'+series+'</ul>'+dimensions+
         '<h2>Импортированная историческая статистика</h2><p>Библиографические выборки пересекаются. Числа отражают объём соответствующей выборки.</p>'+
         table(['Показатель','Значение'],list(data['stats'].items()))+
         table(['Код полноты','Значение'],[(x.get('code'),x.get('meaning') or x.get('definition')) for x in data['quality_codes']] if isinstance(data['quality_codes'],list) else list(data['quality_codes'].items())))
    releases = sorted((root/'issues').glob('*/release.json'))
    latest = json.loads(releases[-1].read_text()) if releases else {}
    art = root/'art/registry.json'
    collection = json.loads(art.read_text()).get('artworks',{}) if art.exists() else {}
    grants = [i for i in items if i.get('grant')]
    activity = list(statuses.values())
    methods = Counter(v.get('method') for v in activity if v.get('active'))
    body = table(['Показатель','Значение'],[
        ('Последний выпуск в сборке',latest.get('date')),('Основные статьи',latest.get('article_count')),('Короткие новости',latest.get('light_count')),
        ('Иллюстрации выпуска',len(latest.get('illustrations',[]))),('Произведения в библиотеке',len(collection)),
        ('Исходные записи LENR',len(data['sources'])),('Дополнительные группы',len(data['reference_hosts'])),
        ('Активные источники',sum(bool(v.get('active')) for v in activity)),('Методы активных каналов',', '.join(f'{k}: {v}' for k,v in methods.items())),
        ('Проверены сегодня',sum(v.get('checked')==today for v in activity)),('С ошибками',sum(bool(v.get('failures')) for v in activity)),
        ('В очереди квалификации',sum(s['stage'] in ('READY_TO_TEST','QUALIFY','SHARED') and not statuses.get(s['source_id'],{}).get('active') for s in sources)),
        ('Уникальные материалы',len(items)),('В очереди аннотирования',sum(i.get('annotation')=='SOURCE_METADATA' for i in items)),('Карточки финансирования',len(grants)),
        ('Последний цикл LENR',cycles[-1]['date'] if cycles else None),('Запросы Gemini LENR',sum(x.get('ai_requests',0) for x in cycles)),
        ('Внутренний лимит газеты', '220/сутки, 24/запуск, интервал 6 с'),
        ('Подтверждённый остаток бесплатной квоты',None),('Состояние черновиков и квота газеты',None),
    ])
    coverage = state.get('backfill',{}).get('coverage',{})
    atomic(root/'adm/lenr-coverage.json',coverage)
    if coverage:
        body += '<h2>Первичное наполнение LENR: 2025–2026</h2><p><a href="/adm/lenr-coverage.json">Отчёт по источникам и годам (JSON)</a></p>'
        body += table(['Год','Источники с попыткой','Просмотрено','Профильных','Дублей','Сохранено'],
            [(year,len(rows),*(sum(row.get(k,0) for row in rows.values()) for k in ('seen','relevant','duplicates','saved')))
             for year,rows in sorted(coverage.items())])
    body += '<h2>Циклы мониторинга</h2>'+table(['Дата','Новые','Дубли','Ошибки','Секунды'],
        [(x['date'],x.get('new',0),x.get('duplicates',0),x.get('errors',0),x.get('seconds')) for x in reversed(cycles[-30:])])
    body += '<h2>Последние ошибки обхода</h2>'+table(['Источник','Код','Проверка','Следующая попытка'],
        [(source_names.get(k,k),v.get('code'),v.get('checked'),v.get('retry')) for k,v in statuses.items() if v.get('failures')])
    page(root/'adm/index.html','Диагностика 387 News',body,False)


def verify_public():
    from scripts import site_checks
    base = 'https://387.su'
    home = site_checks.fetch(base+'/')
    sitemap = site_checks.fetch(base+'/sitemap.xml')
    for route in ('/lenr/','/lenr/grants/','/lenr/stats/','/lenr/sources/','/adm/'):
        body = site_checks.fetch(base+route)
        if 'content="noindex, nofollow"' not in body or route in home or route in sitemap:
            raise RuntimeError('LENR_PUBLIC_ROUTE_INVALID')
    months = json.loads(site_checks.fetch(base+'/lenr/data/index.json'))
    recent = json.loads(site_checks.fetch(base+'/lenr/data/'+months[0]+'.json')) if months else []
    print(json.dumps({'https':'verified','routes':5,'months':len(months),'latest_month_items':len(recent)}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path,nargs='?')
    parser.add_argument('--verify-public',action='store_true')
    parser.add_argument('--root',type=Path,default=ROOT)
    args = parser.parse_args()
    if args.verify_public:
        verify_public()
    else:
        render(args.root,json.loads(args.state.read_text()) if args.state and args.state.exists() else {})


if __name__=='__main__':
    main()
