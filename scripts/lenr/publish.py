"""Generate read-only pages from the public projection of the monitoring state."""
from collections import Counter
from html import escape
import argparse
import json
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from .monitor import registry,source_rows,atomic,ROOT
from . import archive, routes, source_recovery, sources as directory, retry
from hashlib import sha256
import shutil
import re
from copy import deepcopy
import time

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
<link rel="stylesheet" href="/assets/lenr.css"><script defer src="/assets/lenr.js"></script><script defer src="/assets/lenr-sources.js"></script><script defer src="/assets/lenr-editor.js"></script></head>
<body><header class="mast wrap"><a class="logo" href="/">387 <span>NEWS</span></a></header>
<main class="wrap lenr">{nav}<h1>{escape(title)}</h1>{body}</main></body></html>''',encoding='utf-8')


SUGGEST = """<details id="lenr-suggest"><summary>Предложить материал</summary>
<form method="post" action="/api/lenr/suggest">
<label>Ссылка на публикацию <input name="url" type="url" maxlength="2000" required></label>
<label>Комментарий <textarea name="comment" rows="2" maxlength="800"></textarea></label>
<label hidden>Сайт <input name="website" type="text" tabindex="-1" autocomplete="off"></label>
<button type="submit">Отправить</button>
</form><p role="status" aria-live="polite"></p></details>"""

EDITOR = """<section id="lenr-editor" aria-labelledby="lenr-editor-heading">
<h2 id="lenr-editor-heading">Редактор LENR</h2>
<p><button id="lenr-editor-login" type="button">Войти в редактор</button></p>
<nav class="editor-bar" aria-label="Вкладки редактора"></nav>
<div class="editor-settings"></div><p role="status" aria-live="polite"></p>
<div class="editor-panel"></div></section>"""


FILTERS = '''<form id="filters">
<div class="lenr-query"><input name="q" type="search" aria-label="Поиск по публикациям" placeholder="Поиск по публикациям">
<button type="button" aria-controls="advanced" aria-expanded="false" id="toggle">Фильтры ▾</button></div>
<div id="advanced" hidden><div id="facets">
<label>Дата публикации с <input name="from" type="date"></label><label>По дату <input name="to" type="date"></label>
<label>Размещено с <input name="added_from" type="date"></label><label>По дату <input name="added_to" type="date"></label>
<label>Порядок <select name="sort"><option value="">По дате публикации</option><option value="added">По дате размещения</option></select></label>
</div><button type="submit">Применить</button> <button type="reset">Сбросить</button>
<button type="button" id="close">Закрыть</button></div></form>'''
RESULTS = '''<p id="result-count" aria-live="polite"></p><p id="missing" role="status"></p><div id="results"></div>
<button id="more" hidden>Показать ещё</button> <button id="csv">CSV</button> <button id="json">JSON</button>
<noscript>Для поиска и фильтров нужен JavaScript.</noscript>'''


def research_summary(rows):
    counts=Counter()
    for entry in rows.values():
        status=entry.get('research_status',entry.get('status'))
        if entry.get('status')=='complete':
            status='complete'
        elif (entry.get('published') or entry.get('reviewed_metadata') or entry.get('seen')
              or entry.get('survey_sample',{}).get('seen')):
            status='partial'
        elif entry.get('status')=='unavailable' and not entry.get('pages'):
            status='unavailable'
        counts[status]+=1
        if entry.get('survey_status') or entry.get('pages') or entry.get('errors') or entry.get('reviewed_metadata'):
            counts['attempted']+=1
    return counts


def research_table(coverage):
    rows=[]
    for year,entries in sorted(coverage.items()):
        c=research_summary(entries)
        rows.append((year,len(entries),c['attempted'],c['complete'],c['partial'],c['unavailable'],
                     c['unconfirmed'],c['individual_review'],c['out_of_scope']))
    return table(['Год','В реестре','Была попытка доступа','Полностью','Частично','Недоступно',
                  'Охват не подтверждён','Индивидуальная проверка','Вне тематики'],rows)


def source_panel(hidden=False):
    return '<section id="source-panel"'+(' hidden' if hidden else '')+''' aria-label="Каталог источников">
<form class="source-filters">
<label>Поиск <input type="search" name="query"></label>
<label>Категория <select name="category"><option value="">Все категории</option></select></label>
<label>Страна <select name="country"><option value="">Все страны</option></select></label>
<label>Статус <select name="status"><option value="">Все статусы</option>
<option value="Мониторинг работает">Рабочий мониторинг</option><option>Требует подключения</option>
<option>Ручная проверка</option><option>Справочный ресурс</option><option>Недоступен</option></select></label>
</form><p role="status">Загрузка каталога</p><div class="source-list"></div>
<details class="source-reserve" hidden><summary></summary><div></div></details></section>'''


def diagnostics(sources, statuses, items, state, coverage, today):
    queue = Counter(item['source'] for item in state.get('metadata_queue', {}).values())
    published = Counter(item['source'] for item in items)
    dates = {}
    for item in items:
        sid = item['source']
        dates[sid] = max(dates.get(sid, ''), item['date'])
    rows = []
    waiting = 0
    for source in sources:
        sid = source['source_id']
        status = statuses.get(sid, {})
        totals = status.get('totals', {})
        checked = status.get('checked')
        stale = False
        if source.get('stage') in ('QUALIFY','SHARED','READY_TO_TEST'):
            days = (date.fromisoformat(today)-date.fromisoformat(checked[:10])).days if checked else None
            stale = days is None or days >= (2 if status.get('active') else 14)
        waiting += bool(stale)
        channels = ', '.join(f"{directory.host(url)} · {entry['result']} · {entry['date']}"
                             for url, entry in status.get('channel_checks', {}).items())
        history = [next((key for key in research_summary({sid: coverage[year][sid]}) if key!='attempted'),None)
                   if sid in coverage.get(year,{}) else None for year in ('2025','2026')]
        rows.append((source['name'], status.get('last_success_at') or status.get('success'), status.get('last_publication'),
                     totals.get('parsed'), totals.get('detected'), totals.get('relevant'), totals.get('invalid_date_or_link'),
                     totals.get('out_of_scope'), totals.get('duplicates'), totals.get('saved'), queue[sid], published[sid],
                     dates.get(sid), *history, status.get('retry') or today if source.get('stage') in ('QUALIFY','SHARED','READY_TO_TEST') else None,
                     status.get('code'), channels, 'Требуется проверка' if stale else ''))
    return '<h2>Путь материала от источника до сайта</h2>'+f'<p>Источники, ожидающие первой или просрочившие очередную проверку · {waiting}</p>'+table(
        ['Источник','Последний успех','Последняя обнаруженная дата','Извлечено','Обнаружено в окне','Профильных',
         'Отклонено · дата или ссылка','Отклонено · тематика','Дубли','Сохранено в циклах','В очереди','В ленте',
         'Последняя дата в ленте','Архив 2025','Архив 2026','Следующая проверка','Последний результат','Проверки каналов','Ожидание'], rows)


def render(root, state):
    state = deepcopy(state)
    data = registry()
    directory.canonicalize(state,directory.publisher_registry()[1])
    sources = source_rows(data)+state.get('discovered',[])
    statuses = state.get('sources',{})
    from .editor_model import visible_items
    items = visible_items(state)
    cycles = state.get('cycles',[])
    source_names = {s['source_id']:s['name'] for s in sources}
    today = datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()
    target=root/'lenr'
    manifest=archive.build(target/'data',items,source_names)
    catalog=directory.directory(sources,data['reference_hosts'],items,statuses)
    routes_found = source_recovery.effective(state)
    for row in catalog['sources']:
        route = routes_found.get(row['id'])
        if route:
            row['route_status'] = route['current_status']
            row['route_checked'] = route.get('last_test')
            row['route_success'] = route.get('last_success')
            row['routes'] = [dict(method=proof['method'],url=directory.safe_url(proof['endpoint']))
                             for proof in [route.get('primary_route'),*route.get('fallback_routes',[])] if proof]
    atomic(target/'data/sources.json',catalog)
    directory.export(target/'data',catalog)
    data_root=target/'data'
    if state.get('editor_receipts'):
        manifest['editor_receipts'] = state['editor_receipts']
    manifest['catalog_sha256']=sha256((data_root/'sources.json').read_bytes()).hexdigest()
    manifest['snapshot']=sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()
    atomic(data_root/'manifest.json',manifest)
    snapshot=data_root/'snapshots'/manifest['snapshot']
    snapshot.mkdir(parents=True,exist_ok=True)
    for name in ('manifest.json','index.json','sources.json',*(period+'.json' for period in manifest['files'])):
        shutil.copyfile(data_root/name,snapshot/name)
    counts=Counter(i['date'][:7] for i in items)
    grants=[i for i in items if i.get('grant') or i.get('funding_kind')]
    source_button = f'<button type="button" id="source-toggle" data-count="{len(sources)}" aria-controls="source-panel" aria-expanded="false">Источники ({len(sources)}) ▾</button>'
    filters = SUGGEST + FILTERS.replace('Фильтры ▾</button></div>', 'Фильтры ▾</button>'+source_button+'</div>')
    page(target/'index.html','Мониторинг LENR',filters+source_panel(hidden=True)+
         '<p class="lenr-callout"><a href="/lenr/grants/">Возможности финансирования →</a></p>'+
         RESULTS+archive.links(counts,'/lenr/'))
    page(target/'grants/index.html','Возможности финансирования',
         '<div data-grants></div>'+FILTERS+RESULTS+
         archive.links(Counter(i['date'][:7] for i in grants),'/lenr/grants/'))
    page(target/'sources/index.html','Источники LENR',
         '<p><a download href="/lenr/data/sources.xlsx">Скачать XLSX</a> · '
         '<a download href="/lenr/data/sources.csv">Скачать CSV</a></p>'+source_panel())
    series = ''.join(f'<li>{m} <meter min="0" max="{max(counts.values(),default=1)}" value="{n}"></meter> {n}</li>' for m,n in sorted(counts.items()))
    dimensions = ''.join(f'<h2>{label}</h2>'+table([label,'Записи'],Counter(str(i.get(key) or 'Не установлено') for i in items).most_common())
                         for label,key in [('Страна','country'),('Язык','language'),('Источник','source'),('Тип','type'),('Релевантность','relevance')])
    year_rows = []
    for year in sorted({i['date'][:4] for i in items},reverse=True):
        rows=[i for i in items if i['date'].startswith(year)]
        for label,key in [('Рубрики','tags'),('Организации и компании','entities'),('Исследователи','researchers'),
                          ('Страны','country'),('Языки','language'),('Источники','source'),('Виды материалов','type'),
                          ('Участие АНО','ano'),('Валюта финансирования','currency')]:
            values=Counter()
            for item in rows:
                value=item.get(key)
                if key=='source': value=source_names.get(value,value)
                if value: values.update(value if isinstance(value,list) else [value])
            if values:
                dimensions+=f'<details><summary>{year} · {label}</summary>'+table([label,'Материалы'],values.most_common())+'</details>'

    for year in sorted({i['date'][:4] for i in items}):
        rows = [i for i in items if i['date'].startswith(year)]
        year_rows.append((year,len(rows),sum(i.get('grant') is True for i in rows),
                          sum(bool(i.get('funding_kind')) and not i.get('grant') for i in rows),
                          sum(i.get('grant') is True and i.get('country')=='RU' for i in rows)))
    yearly = '<h2>Публикации по годам</h2>'+table(['Год','Материалы','Конкурсы','Прочие события финансирования','Конкурсы в России'],year_rows)
    coverage = state.get('backfill',{}).get('coverage',{})
    page(target/'stats/index.html','Статистика LENR',
         yearly+'<h2>Публикации по месяцам</h2><ul>'+series+'</ul>'+dimensions+
         ('<h2>Охват исследования</h2>'+research_table(coverage) if coverage else '')+
         '<h2>Импортированная историческая статистика</h2><p>Библиографические выборки пересекаются. Числа отражают объём соответствующей выборки.</p>'+
         table(['Показатель','Значение'],list(data['stats'].items()))+
         table(['Код полноты','Значение'],[(x.get('code'),x.get('meaning') or x.get('definition')) for x in data['quality_codes']] if isinstance(data['quality_codes'],list) else list(data['quality_codes'].items())))
    releases = sorted((root/'issues').glob('????-??-??/release.json'))
    latest = json.loads(releases[-1].read_text()) if releases else {}
    art = root/'art/registry.json'
    collection = json.loads(art.read_text()).get('artworks',{}) if art.exists() else {}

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
    atomic(root/'adm/lenr-coverage.json',coverage)
    jobs=state.get('backfill',{}).get('jobs',{})
    phases=Counter(j.get('status','pending') for j in jobs.values())
    ann=sum(i.get('annotation')=='RUSSIAN_ATTRIBUTED' for i in items)
    body+='<h2>Снимок LENR</h2>'+table(['Этап','Результат'],[
        ('Версия базы', manifest['version'][:12]),
        ('Состояние сохранено',state.get('updated_at')),
        ('Очередь аннотаций · квота Gemini', 'До 6 запросов в сутки, подтверждённый свободный бюджет не установлен'),
        ('Даты без успешного обхода за последние 7 дней', ', '.join(
            str(datetime.fromisoformat(today).date()-timedelta(days=n)) for n in range(1,8)
            if cycles and str(datetime.fromisoformat(today).date()-timedelta(days=n))>=cycles[0]['date']
            and not any(c.get('checked') and c['date']==str(datetime.fromisoformat(today).date()-timedelta(days=n)) for c in cycles)) or 'Нет'),
('Данные собраны',state.get('updated_at') or (cycles[-1]['date'] if cycles else None)),
        ('Данные сохранены',len(items)),('Данные обработаны · русские аннотации',ann),('Ожидают аннотации',len(items)-ann),
        ('Требуют проверки первоисточника или аннотации',len(state.get('metadata_queue',{}))),
        ('Файлы проверены при сборке',len(counts)),('Российские конкурсы',sum(i.get('grant') and i.get('country')=='RU' or False for i in grants)),
        ('Последний успешный обход',next((c.get('completed_at') or c['date'] for c in reversed(cycles) if c.get('checked')),None)),
        ('Активные каналы без успешной проверки сегодня',sum(bool(v.get('active')) and v.get('success')!=today for v in activity))])
    from .editorial_inventory import summary as editorial_summary
    editorial = editorial_summary(state)
    body += '<h2>Редакционная воронка LENR</h2>' + table(['Показатель','Значение'], [
        (label, editorial.get(key, 0)) for label, key in (
            ('Уникальные материалы по DOI и ссылкам','discovered'),
            ('Идентичность подтверждена сохранёнными доказательствами','identified'),
            ('Есть оригинальная аннотация или выдержка','with_original_abstract'),
            ('Карточки в публичном наборе','visible'), ('Русские заголовки','russian_title'),
            ('Русские аннотации','russian_annotation'), ('Ожидают обогащения','pending_enrichment'),
            ('Вся очередь метаданных','queued'), ('Очередь уже в публичном наборе','queued_visible'),
            ('Доказательства готовы','ready_queue'), ('Ожидают доказательств','waiting_queue'),
            ('Открытые редакционные исключения','exceptions'), ('Действующие удержания','held'),
            ('Всего уникальных незавершённых','unique_pending'), ('Gemini','gemini'),
            ('Без ИИ','non_ai'), ('Способ неизвестен','unknown_method'),
            ('Подготовлено к размещению за 24 часа','added_24h'),
            ('Обогащено за 24 часа','processed_24h'),
            ('Впервые замечено в публичном индексе за 24 часа','observed_24h'),
            ('Возраст старейшей записи с готовыми доказательствами, ч','oldest_ready_hours'),
            ('Медиана от готовности карточки до обогащения, ч','median_editorial_hours'),
            ('Объём выборки для медианы','editorial_sample'))])
    body += '<p>Причины ожидания могут пересекаться. Итог по незавершённым материалам объединяет совпадения по идентификаторам, DOI и ссылкам.</p>'
    body+=f'<p id="publication" data-version="{manifest["version"]}" data-total="{len(items)}">Ожидается проверка опубликованных файлов</p>'
    if phases:
        labels={'partial':'Частично','complete':'Полностью','pending':'Ожидает','retry':'Повтор',
                'running':'В работе','individual_review':'Индивидуальная проверка','unavailable':'Недоступно','out_of_scope':'Вне тематики'}
        phases=Counter({labels.get(k,k):v for k,v in phases.items()})
        body+=table(['Состояние задания по источнику и периоду','Количество'],phases.most_common())
    if coverage:
        body += '<h2>Первичное наполнение LENR: 2025–2026</h2><p><a href="/adm/lenr-coverage.json">Отчёт по источникам и годам (JSON)</a></p>'
        body += research_table(coverage)
        body += table(['Год','Архивный парсер · просмотрено','Профильных','Дублей','Сохранено парсером',
                       'Опубликовано всего','Из них с аннотациями на русском'],
            [(year,*(sum(row.get(k,0) for row in rows.values()) for k in ('seen','relevant','duplicates','saved')),
              sum(i['date'].startswith(year) for i in items),
              sum(i['date'].startswith(year) and i.get('annotation')=='RUSSIAN_ATTRIBUTED' for i in items))
             for year,rows in sorted(coverage.items())])
    body += '<h2>Циклы мониторинга</h2>'+table(['Дата','Новые','Дубли','Ошибки','Секунды'],
        [(x['date'],x.get('new',0),x.get('duplicates',0),x.get('errors',0),x.get('seconds')) for x in reversed(cycles[-30:])])
    body += '<h2>Последние ошибки обхода</h2>'+table(['Источник','Код','Проверка','Следующая попытка'],
        [(source_names.get(k,k),v.get('code'),v.get('checked'),v.get('retry')) for k,v in statuses.items() if v.get('failures')])
    audit=directory.audit_rows(sources,statuses)
    atomic(root/'adm/lenr-sources.json',audit)
    body += '<h2>Состояние источников</h2>'+table(['Статус','Источники'],Counter(row['status'] for row in audit).most_common())
    body += '<p><a href="/adm/lenr-sources.json" download>Выгрузить аудит источников (JSON)</a></p>'
    body += '<section id="lenr-source-audit" class="source-filters"><label>Источник <input data-filter="name" type="search"></label><label>Страна <input data-filter="country" type="search"></label><label>Приоритет <input data-filter="priority" type="search"></label><label>Код <input data-filter="code" type="search"></label></section>'
    body += '<div id="lenr-source-audit-table">'+table(['Источник','Страна','Приоритет','Код','Статус','Последний успех','Повтор','Действие'],
        [(r['name'],r['country'],r['priority'],r['code'],r['status'],r['last_success'],r['retry'],r['recommendation']) for r in audit])+'</div>'
    body += '<h2>Последний цикл сбора</h2>'+table(['Показатель','Значение'],
        [(label,cycles[-1].get(key,0) if cycles else None) for label,key in
         [('Проверено','attempted'),('Новых','new'),('Дубли','duplicates'),('HTTP-запросы','requests'),('Запросы ИИ','ai_requests')]])
    if state.get('route_audit'):
        report = routes.export(root/'adm',state)
        totals = report['progress']
        body += '<h2>Проверка маршрутов LENR</h2>'
        body += table(['Показатель','Значение'],[
            ('Проверено', f"{totals['sources_tested']} из {totals['sources_total']}"),
            ('Запросы к источникам', totals['requests']),
            ('Полный проход завершён', totals['completed_at'] or 'В работе'),
        ])
        if totals.get('mode'):
            last = totals['last_batch']
            total = totals['sources_total']
            checked = totals['sources_accounted']
            rate = last['progress'] * 60 / max(1,last['seconds'])
            ready = sum(bool(item.get('teaser_ru')) or item.get('annotation')=='RUSSIAN_ATTRIBUTED'
                        for item in items)
            body += f'<progress aria-label="Первый этап" value="{checked}" max="{total}"></progress>'
            body += table(['Показатель','Значение'],[
                ('Режим', totals['mode']), ('Этап', totals['phase']),
                ('Первый этап', f"{checked} из {total}"),
                ('Оценка до окончания первого этапа, минут', totals['forecast_first_minutes']),
                ('Контроль прогресса', 'Три пакета без результата · повтор по расписанию' if totals['stalled'] else 'Продолжается по контрольной точке'),
                ('Второй этап', f"{totals['alternatives_checked']} из {totals['alternatives_total']}"),
                ('Проверены по сети', f"{100*totals['sources_tested']/max(1,total):.1f}%"),
                ('Подтверждён постоянный маршрут', f"{100*totals['routes_confirmed']/max(1,total):.1f}%"),
                ('Готовый русский тизер среди опубликованных', f"{ready} из {len(items)} · {100*ready/max(1,len(items)):.1f}%"),
                ('Ожидают обогащения', len(state.get('metadata_queue',{}))),
                ('Из них с подтверждённым основанием', totals['evidence_ready_pending']),
                ('Целевая переквалификация', f"{totals['focus_checked']} из {totals['focus_total']}" if totals['focus_total'] else None),
                ('Работали в последнем пакете', last['workers']),
                ('Скорость пакета, заданий/мин', round(rate,1)),
                ('Следующее окно UTC', '07, 22, 37, 52 минуты часа' if totals['mode']=='FAST_AUDIT' else 'Штатное расписание'),
                ('Последнее сохранение', last['saved_at']),
            ])
            body += table(['Причина','Проверки'],sorted(totals['errors'].items(),key=lambda entry:-entry[1])[:12])
        body += table(['Маршрут или результат проверки','Источники'],sorted(totals['by_status'].items()))
        body += '<p>Реестр маршрутов: ' + ' · '.join(
            f'<a href="/adm/lenr-routes.{ext}" download>{ext.upper()}</a>'
            for ext in ('json','csv','xlsx')) + '</p>'
    if state.get('route_audit',{}).get('initial_fast_completed_at'):
        recovery = source_recovery.reporting(root/'adm',state)
        from . import recovery_pipeline
        totals = recovery_pipeline.export(root/'adm',state,today)
        from .enrichment import evidence_for, queue_summary
        remaining_evidence = queue_summary(state)
        body += '<h2>Очередь подготовки тизеров</h2>'
        body += table(['Следующий шаг','Материалы'],[
            (label,remaining_evidence.get(key,0)) for key,label in (
                ('EDITORIAL_REVIEW','Редакционная проверка'),
                ('ABSTRACT_LOOKUP','Поиск аннотации по DOI'),
                ('PDF_TEXT_OR_OCR','Извлечение текста PDF или OCR'),
                ('ALTERNATIVE_EVIDENCE','Поиск альтернативного источника'),
                ('ALREADY_PUBLISHED','Совпадение с архивом'))])
        gemini = state.get('editorial_gemini',{})
        from . import editorial_policy
        evidence_ready = sum(1 for uid in state.get('metadata_queue',{})
                             if evidence_for(state,uid).get('status')=='EVIDENCE_READY')
        categories = Counter(item.get('editorial_category') for item in items)
        holds = state.get('editorial_withheld',{})
        body += '<h2>Редакционная политика LENR</h2>'
        body += table(['Показатель','Значение'],[
            ('Версия политики',editorial_policy.VERSION),
            ('Сохранено в базе',len(items)),
            ('Есть проверенные метаданные',evidence_ready),
            ('Ожидают подтверждения сведений',len(state.get('metadata_queue',{}))-evidence_ready),
            ('Материалов с тегом «Гипотезы»',sum(editorial_policy.HYPOTHESES in row.get('tags',[]) for row in items)),
            ('Пересмотрено тематических решений',sum(bool(row.get('policy_version')) for row in holds.values())),
            ('Восстановлено и опубликовано',sum(row.get('decision')=='PUBLISHED' for row in holds.values())),
            *[(category,categories[category]) for category in 'ABCDE'],
            ('Категория ещё не присвоена',categories[None]),
        ])

        body += table(['Способ редакционной обработки','Значение'],[
            ('Без ИИ',sum(row.get('editorial_method')=='non_ai' and row.get('ai_used') is False for row in items)),
            ('Gemini · опубликовано',sum(row.get('editorial_method')=='gemini' for row in items)),
            ('Способ обработки не установлен',sum(not row.get('editorial_method') for row in items)),
            ('Шаблонные заголовки',sum(editorial_policy.original_headline(row) for row in items)),
            ('Отправлено на дополнительную редакционную проверку',sum(row.get('decision')!='PUBLISHED' for row in holds.values())),
            ('Gemini · учтённые запросы LENR',gemini.get('requests',0)),
            ('Gemini · модель',gemini.get('model','Нет производственных данных')),
            ('Gemini · последний результат',gemini.get('status','Нет производственных данных')),
            ('Gemini · последняя обработка',gemini.get('time','Нет производственных данных')),
            ('ИИ · подтверждённая квота провайдера','Не раскрывается на публичной странице'),
        ])
        reasons = Counter(state.get('editorial_exceptions',{}).values())
        if reasons:
            body += table(['Причина редакционной проверки','Материалы'],[
                (label,reasons[key]) for key,label in (
                    ('EXISTING_PUBLICATION_MATCH','Совпадение с опубликованной записью'),
                    ('VERIFY_PUBLICATION_IDENTITY','Проверить дату, заголовок или прямую ссылку'),
                    ('TRANSLATION_OR_SUBJECT_NEEDED','Подготовить перевод или уточнить тему'),
                    ('REVIEW_SOURCE_AND_ABSTRACT','Проверить первоисточник и аннотацию'),
                    ('REVIEW_TOPIC','Уточнить тематическую связь'),
                    ('REVIEW_PUBLICATION_VERSION','Сопоставить версии материала в репозитории'),
                    ('EDITORIAL_HOLD','Возврат к отложенной редакционной проверке'),
                    ('REVIEW_CLASSIFICATION','Уточнить рубрику'),
                    ('REVIEW_INVALID_RECORD','Исправить метаданные')) if reasons[key]])
        body += '<h2>SOURCE_RECOVERY 2.0</h2>'
        body += table(['Состояние очереди','Источники'],[
            (label,totals.get(key,0)) for key,label in (
                ('WORKING','Работающие каналы'),('READY','Готовы к следующей проверке'),
                ('RETRY_PENDING','Повтор после временного сбоя'),('RESEARCH_REQUIRED','Нужно исследование или адаптер'),
                ('OWNER_ACTION','Нужно участие владельца'))])
        body += ('<p><a href="/adm/lenr-recovery-v2.json" download>Реестр (JSON)</a> · '
                 '<a href="/adm/lenr-recovery-v2.csv" download>Реестр (CSV)</a> · '
                 '<a href="/adm/lenr-recovery-v2.xlsx" download>Реестр (XLSX)</a> · '
                 '<a href="/adm/lenr-recovery-owner.xlsx" download>Действия владельца (XLSX)</a></p>')
        body += '<h2>Индивидуальное восстановление источников</h2>'
        body += table(['Показатель','Значение'],[
            ('Источник включён в реестр',recovery['total']),
            ('Работает',recovery['working']), ('Осталось',recovery['remaining']),
            ('Индивидуальных планов',recovery['configured']),
            ('Планов с результатом проверки',recovery['checked']),
            ('Новых подтверждённых маршрутов',recovery['recovered']),
            ('Ожидают тизеров',len(state.get('metadata_queue',{}))),
            ('Опубликовано',len(items)),
        ])
        body += table(['Метод','Работающих источников'],sorted(recovery['methods'].items()))
        body += ('<p><a href="/adm/lenr-recovery-problems.xlsx" download>Очередь восстановления (XLSX)</a> · '
                 '<a href="/adm/lenr-recovery-connected.xlsx" download>Работающие источники (XLSX)</a></p>')
    from .coverage_report import archive_rows, funnel, write_csv
    if jobs:
        write_csv(root/'adm/lenr-archive-coverage.csv',
                  ('source','month','proved_days','calendar_days','coverage','queued','published'),
                  archive_rows(state))
        body += '<p><a href="/adm/lenr-archive-coverage.csv" download>Покрытие архива по источникам и месяцам (CSV)</a></p>'
    body += '<h2>Проверки источников и новые кандидаты</h2>'
    body += table(['Период','Проверено источников','Успешно','Уникальные кандидаты','Попытки','Ошибки'],
                  funnel(state,date.fromisoformat(today)))
    from .radar import metrics
    radar_metrics=metrics(state)
    body += '<h2>Оперативное размещение LENR</h2>'
    body += table(['Показатель','Материалы'],[
        ('Размещено по минимальным требованиям',radar_metrics['listings']),
        ('Размещено и ожидает обогащения',radar_metrics['enriching'])])
    body += table(['Интервал','Измерено','В пределах цели','Медиана, ч','P90, ч','P95, ч','Максимум, ч'],[
        (label,row['samples'],row['within'],row.get('median'),row.get('p90'),row.get('p95'),row.get('maximum'))
        for label,row in (('Публикация → обнаружение (24 ч)',radar_metrics['discovered']),
                          ('Обнаружение → подготовка карточки (1 ч)',radar_metrics['prepared']),
                          ('Обнаружение → подтверждение в ленте (1 ч)',radar_metrics['visible']),
                          ('Публикация → подтверждение в ленте (25 ч)',radar_metrics['total_delay']),
                          ('Подтверждение в ленте → обогащение (24 ч)',radar_metrics['enriched']))])
    from .radar_search import archive_coverage, tasks
    search=state.get('radar',{}).get('search',{})
    planned=list(tasks())
    if search:
        relevant=Counter()
        for name,provider,_ in planned:
            record=search.get(name,{})
            status=record.get('result','Ожидает первого запуска')
            relevant[(provider,status)]+=1
        body += table(['Провайдер','Последний результат','Запросы'],[
            (provider,result,count) for (provider,result),count in sorted(relevant.items())])
    matrix=list(archive_coverage(state,datetime.now(timezone.utc)))
    if matrix:
        counts=Counter((row['provider'] or '—','Покрыто' if row['covered'] else
                        row.get('result','Ожидает начала')) for row in matrix)
        body += '<h2>Исторический поиск по индексам</h2>'
        body += table(['Индекс','Состояние окна','Интервалы'], [
            (provider,result,count) for (provider,result),count in sorted(counts.items())])
    body += EDITOR + diagnostics(sources,statuses,items,state,coverage,today)
    page(root/'adm/index.html','Диагностика 387 News',body,False)


ROUTES = ('/lenr/','/lenr/grants/','/lenr/stats/','/lenr/sources/','/adm/')


def verify_public(root=ROOT, fetch=None, attempts=7):
    from scripts import site_checks
    from urllib.error import HTTPError
    base = 'https://387.su'
    manifest=json.loads((root/'lenr/data/manifest.json').read_text())
    snapshot=manifest.get('snapshot')
    def read(path):
        url = base+path
        if not fetch and snapshot and not path.startswith('/lenr/data/snapshots/'):
            url += '?lenr_snapshot='+snapshot
        return retry.web(fetch or site_checks.fetch,url)
    prefix='/lenr/data/snapshots/'+snapshot+'/' if snapshot else '/lenr/data/'
    print('PUBLIC_VERIFICATION_PENDING',flush=True)
    for attempt in range(attempts):
        try:
            public=json.loads(read('/lenr/data/manifest.json'))
            if public != manifest:
                raise ValueError('LENR_SNAPSHOT_NOT_VISIBLE')
            home=read('/')
            sitemap=read('/sitemap.xml')
            for route in ROUTES:
                body=read(route)
                if 'content="noindex, nofollow"' not in body or route in home or route in sitemap:
                    raise RuntimeError('LENR_PUBLIC_ROUTE_INVALID')
                if route=='/adm/' and 'data-version="'+manifest['version']+'"' not in body:
                    raise ValueError('LENR_DIAGNOSTICS_NOT_VISIBLE')
            catalog=read(prefix+'sources.json')
            if snapshot and sha256(catalog.encode()).hexdigest()!=manifest['catalog_sha256']:
                raise ValueError('LENR_SOURCE_CATALOG_MISMATCH')
            if json.loads(catalog)!=json.loads((root/'lenr/data/sources.json').read_text()):
                raise ValueError('LENR_SOURCE_CATALOG_MISMATCH')
            count=archive.validate(lambda name:read(prefix+name),manifest)
            break
        except (ValueError,OSError,RuntimeError) as exc:
            if attempt+1==attempts or (isinstance(exc,HTTPError) and exc.code not in retry.TRANSIENT | {404}):
                print('PUBLIC_VERIFICATION_FAILED',flush=True)
                raise
            if isinstance(exc,HTTPError) and retry.retry_after(exc.headers.get('Retry-After','') if exc.headers else '')>30:
                print('PUBLIC_VERIFICATION_FAILED',flush=True)
                raise
            time.sleep(min(25,retry.delay(attempt)))
    print(json.dumps(dict(status='PUBLIC_VERIFIED',https='verified',routes=len(ROUTES),months=len(manifest['files']),
                          items=count,version=manifest['version'],snapshot=snapshot)))


def restore_live(root):
    """Reuse the last coherent public snapshot if fresh LENR assembly fails."""
    from scripts import site_checks
    from tempfile import TemporaryDirectory
    read = lambda rel: retry.web(site_checks.fetch,'https://387.su'+rel)
    manifest=json.loads(read('/lenr/data/manifest.json'))
    snapshot=manifest.get('snapshot')
    if snapshot and not re.fullmatch(r'[a-f0-9]{64}',snapshot):
        raise ValueError('INVALID_SNAPSHOT_PATH')
    if not all(re.fullmatch(r'\d{4}(?:-\d\d)?',period) for period in manifest['files']):
        raise ValueError('INVALID_ARCHIVE_PATH')
    prefix='/lenr/data/snapshots/'+snapshot+'/' if snapshot else '/lenr/data/'
    with TemporaryDirectory() as temp:
        staging=Path(temp)
        data=staging/'lenr/data'
        data.mkdir(parents=True)
        for name in ('manifest.json','index.json','sources.json',*(period+'.json' for period in manifest['files'])):
            (data/name).write_text(read(prefix+name),encoding='utf-8')
        archive.validate(lambda name:(data/name).read_text(encoding='utf-8'),manifest)
        if snapshot and sha256((data/'sources.json').read_bytes()).hexdigest()!=manifest['catalog_sha256']:
            raise ValueError('LENR_SOURCE_CATALOG_MISMATCH')
        if snapshot:
            destination=data/'snapshots'/snapshot
            destination.mkdir(parents=True)
            for path in data.glob('*.json'):
                shutil.copyfile(path,destination/path.name)
        directory.export(data,json.loads((data/'sources.json').read_text()))
        for route in ROUTES:
            path=staging/route.strip('/')/'index.html'
            path.parent.mkdir(parents=True,exist_ok=True)
            body=read(route)
            if 'content="noindex, nofollow"' not in body or (route=='/adm/' and 'data-version="'+manifest['version']+'"' not in body):
                raise ValueError('LENR_FALLBACK_ROUTE_MISMATCH')
            path.write_text(body,encoding='utf-8')
        try:
            audit=read('/adm/lenr-sources.json')
        except OSError:
            audit=None
        if audit is not None:
            json.loads(audit)
            (staging/'adm/lenr-sources.json').write_text(audit,encoding='utf-8')
        coverage=read('/adm/lenr-coverage.json')
        json.loads(coverage)
        (staging/'adm/lenr-coverage.json').write_text(coverage,encoding='utf-8')
        # Optional diagnostic downloads may be absent from an emergency copy.
        # Preserve their labels without a broken link that would stop newspaper packaging.
        diagnostics_path = staging/'adm/index.html'
        diagnostics_path.write_text(available_diagnostic_downloads(
            diagnostics_path.read_text(encoding='utf-8'),staging),encoding='utf-8')
        if json.loads(read('/lenr/data/manifest.json'))!=manifest:
            raise ValueError('LENR_FALLBACK_SNAPSHOT_CHANGED')
        for section in ('lenr','adm'):
            shutil.copytree(staging/section,root/section,dirs_exist_ok=True)
    print('LENR_FALLBACK_VERIFIED',manifest['version'])


def available_diagnostic_downloads(body, staging):
    return re.sub(r'<a href="(/adm/lenr-[a-z0-9-]+\.(?:csv|xlsx|json))"[^>]*>([^<]*)</a>',
                  lambda match: match[0] if (staging/match[1].lstrip('/')).is_file() else match[2],
                  body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path,nargs='?')
    parser.add_argument('--verify-public',action='store_true')
    parser.add_argument('--restore-live',action='store_true')
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--is-live')
    parser.add_argument('--check-archive',action='store_true')
    args = parser.parse_args()
    if args.is_live:
        from scripts import site_checks
        try:
            base='https://387.su/lenr/data/'
            suffix='?lenr_version='+args.is_live if args.check_archive else ''
            live=json.loads(retry.web(site_checks.fetch,base+'manifest.json'+suffix))
            if live['version']!=args.is_live:
                print('LENR_LIVE_VERSION_MISMATCH')
                raise SystemExit(1)
            if args.check_archive:
                snapshot=live.get('snapshot','')
                if not re.fullmatch(r'[0-9a-f]{64}',snapshot):
                    raise ValueError('LENR_LIVE_SNAPSHOT_MISSING')
                from urllib.error import HTTPError
                try:
                    archive.validate(lambda name: site_checks.fetch(base+'snapshots/'+snapshot+'/'+name),live)
                except HTTPError as exc:
                    if exc.code!=404:
                        raise
                    print('LENR_LIVE_ARCHIVE_MISSING')
                    raise SystemExit(1) from None
                except (ValueError, KeyError, TypeError):
                    print('LENR_LIVE_ARCHIVE_MISMATCH')
                    raise SystemExit(1) from None
        except (OSError,ValueError,RuntimeError,KeyError,TypeError):
            print('LENR_LIVE_CHECK_DEFERRED')
            raise SystemExit(2) from None
        print('LENR_LIVE_ARCHIVE_OK' if args.check_archive else 'LENR_LIVE_VERSION_OK')
        raise SystemExit(0)
    if args.restore_live:
        restore_live(args.root)
    elif args.verify_public:
        verify_public(args.root)
    else:
        render(args.root,json.loads(args.state.read_text()) if args.state and args.state.exists() else {})


if __name__=='__main__':
    main()
