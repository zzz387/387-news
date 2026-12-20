"""Canonical source identities and the safe reader-facing source directory."""
from collections import Counter
import csv
from html import escape
import json
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

from . import network

GROUPS = (
    ('Исследовательские организации и лаборатории', ('Университеты и институты', 'Лаборатории и группы', 'Смежная физика')),
    ('Коммерческие разработчики', ('Коммерческие разработчики',)),
    ('Научные журналы', ('Научные журналы',)),
    ('Библиографические базы и репозитории', ('Библиография и репозитории', 'Исторические архивы')),
    ('Профильные СМИ', ('Профильные новости', 'Научные и отраслевые СМИ')),
    ('Конференции и научные общества', ('Конференции', 'Научные общества')),
    ('Финансирование и гранты', ('Государственные программы', 'Частное финансирование')),
    ('Патентные базы', ('Патентные базы',)),
    ('Авторские ресурсы и сообщества', ('Авторские ресурсы', 'Форумы и сообщества', 'Соцсети, видео и подкасты')),
)
CONFIG = Path(__file__).resolve().parents[2] / 'config/lenr/publishers.json'


def publisher_registry():
    data = json.loads(CONFIG.read_text())
    aliases = dict(data['aliases'])
    rows = []
    for sid, legacy, name, url, country, category in data['publishers']:
        if legacy != sid:
            aliases[legacy] = sid
        rows.append(dict(source_id=sid, name=name, url=url, country_code=country, category=category,
                         stage='QUALIFY' if url else 'MANUAL', priority='P2', alternative_names=[legacy]))
    return rows, aliases


def host(value):
    return (urlsplit(value or '').hostname or '').removeprefix('www.')


def canonicalize(state, aliases):
    """Preserve article identifiers and history while merging obsolete source identifiers."""
    for collection in ('items', 'metadata_queue'):
        for item in state.get(collection, {}).values():
            sid = item['source']
            if sid in aliases:
                item.setdefault('legacy_source', sid)
                item['source'] = aliases[sid]
    for old, new in aliases.items():
        statuses = state.get('sources', {})
        if old in statuses:
            legacy = statuses.pop(old)
            current = statuses.setdefault(new, {})
            newest = max((current, legacy), key=lambda row: row.get('checked') or '')
            statuses[new] = {**legacy, **current, **newest,
                             'channel_checks': {**legacy.get('channel_checks', {}), **current.get('channel_checks', {})}}


def safe_url(value):
    try:
        return network.url(value, allow_http=True)
    except network.FetchError:
        return None


def monitoring_status(source, result):
    code = result.get('code','')
    if source.get('stage')=='OUT_OF_SCOPE':
        return 'NOT_RELEVANT'
    if result.get('archival_only') or source.get('stage')=='REFERENCE_ONLY':
        return 'HISTORICAL_ONLY'
    if source.get('stage')=='MANUAL':
        return 'MANUAL_REVIEW'
    if result.get('active'):
        if result.get('failures'):
            return 'ACTIVE_TEMPORARY_FAILURE'
        return 'ACTIVE_NO_NEW_ITEMS' if code=='NO_NEW_ITEMS' else 'ACTIVE'
    if not result.get('checked'):
        return 'NOT_YET_TESTED'
    if code.startswith(('ROBOTS_', 'HTTP_401','HTTP_403','HTTP_405')):
        return 'ACCESS_RESTRICTED'
    if code in ('HTTP_408','HTTP_429','HTTP_500','HTTP_502','HTTP_503','HTTP_504',
                'DNS_ERROR','CRAWL_DELAY','TLS_ERROR','TIMEOUT'):
        return 'TEMPORARILY_UNAVAILABLE'
    if code=='NO_RELEVANT_SAMPLE':
        return 'METADATA_ONLY'
    if code=='EMPTY_API':
        return 'NEEDS_API'
    if source.get('browser_required') is True:
        return 'NEEDS_BROWSER'
    return 'NEEDS_PARSER'


def audit_rows(sources, statuses):
    rows = []
    for source in sources:
        sid=source['source_id']
        status=statuses.get(sid,{})
        checks = [dict(url=safe_url(url), result=entry.get('result'), date=entry.get('date'),
                       method=entry.get('method'),error_type=entry.get('error_type'))
                  for url,entry in status.get('channel_checks',{}).items() if safe_url(url)]
        category=monitoring_status(source,status)
        alternate=[safe_url(source.get(key)) for key in ('rss_url','api_url','fallback_url','sitemap_url')]
        rows.append(dict(id=sid,name=source['name'],url=safe_url(source.get('url')),
                         country=source.get('country') or source.get('country_code') or 'Не установлена',
                         priority=source.get('priority') or 'P3',stage=source.get('stage'),
                         status=category,code=status.get('code'),last_success=status.get('last_success_at') or status.get('success'),
                         retry=status.get('retry'),checked=status.get('checked'),
                         channels=checks, alternatives=sorted({url for url in alternate if url}),
                         recommendation={
                             'ACCESS_RESTRICTED':'Проверить официальный разрешённый канал',
                             'NEEDS_PARSER':'Проверить извлечение датированных публикаций',
                             'NEEDS_API':'Проверить параметры API или резервную ленту',
                             'NEEDS_BROWSER':'Проверить разрешение на браузерный сбор',
                             'METADATA_ONLY':'Проверить тематическую выборку',
                             'TEMPORARILY_UNAVAILABLE':'Дождаться следующего окна',
                         }.get(category,'')))
    return rows


def directory(sources, reserve, items, statuses):
    totals = Counter((item['source'], item['date'][:4]) for item in items)
    all_years = Counter(item['source'] for item in items)
    main_hosts = {host(row.get('url')) for row in sources}
    rows = []
    for source in sources:
        sid = source['source_id']
        status = statuses.get(sid, {})
        stage = source.get('stage')
        if stage in ('REFERENCE_ONLY','OUT_OF_SCOPE') or status.get('archival_only'):
            label = 'Справочный ресурс'
        elif stage == 'MANUAL':
            label = 'Ручная проверка'
        elif status.get('failures') and (status.get('active') or status.get('code') in network.ACCESS_ERRORS):
            label = 'Недоступен'
        elif status.get('active') and status.get('success'):
            label = 'Мониторинг работает'
        else:
            label = 'Требует подключения'
        group = next((name for name, categories in GROUPS if source.get('category') in categories), 'Прочие')
        if source.get('funding_channel'):
            group = 'Финансирование и гранты'
        elif sid == 'YOKOHAMA':
            group = 'Прочие'
        description = source.get('specialization') or source.get('materials') or source.get('organization')
        if not description or description in ('Не установлено', 'Нет данных'):
            description = dict(GROUPS).get(group)
            description = 'Специализация уточняется.' if not description else 'Категория в реестре — ' + group.lower() + '.'
        observed = status.get('channel_checks', {})
        rows.append(dict(id=sid, name=source['name'], url=safe_url(source.get('url')), group=group,
                         country=source.get('country') or source.get('country_code') or 'Не установлена',
                         description=str(description)[:325], status=label, monitoring=monitoring_status(source,status), total=all_years[sid],
                         year2025=totals[sid, '2025'], year2026=totals[sid, '2026'],
                         priority=source.get('priority') or 'P3', checked=status.get('checked'),
                         news=safe_url(source.get('news_url') or source.get('funding_endpoint')),
                         aliases=source.get('alternative_names', []),
                         historical_domains=sorted({host(u) for u in source.get('historic_site_aliases', []) if u and host(u)}),
                         channels=[url for url, check in observed.items() if check.get('result') in ('VERIFIED', 'UNCHANGED', 'VERIFIED_EMPTY_WINDOW')]))
    extra = [dict(id='RESERVE:'+r['host_group'], name=r['host_group'],
                  url=safe_url(r.get('url')), group='Резервные источники', country='Не установлена',
                  description='Домен из списка сопутствующих ссылок. Самостоятельный поток проверяется.',
                  status='Справочный ресурс', total=0, year2025=0, year2026=0)
             for r in reserve if host(r.get('url')) not in main_hosts]
    return dict(sources=sorted(rows,key=lambda x:(x['group'],x['name'].casefold(),x['id'])),
                reserve=sorted(extra,key=lambda x:x['name']))


def export(root, directory):
    fields = ['id','name','url','description','group','country','status','total','year2025','year2026',
              'priority','checked','news','aliases','historical_domains','channels']
    records = [['ID','Название','Сайт','Описание','Категория','Страна','Статус','Всего','2025','2026',
                'Приоритет','Последняя проверка','Новости','Другие названия','Исторические домены','Каналы']]
    for row in directory['sources'] + directory['reserve']:
        records.append([', '.join(value) if isinstance(value, list) else str(value or '') if not isinstance(value, int) else str(value)
                        for value in (row.get(field) for field in fields)])
    with (root/'sources.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerows([("'" + v if v.lstrip().startswith(('=','+','-','@')) else v) for v in row] for row in records)
    write_xlsx(root/'sources.xlsx', records)


def write_xlsx(path, records):
    office = 'http://schemas.openxmlformats.org'
    spreadsheet = office + '/spreadsheetml/2006/main'
    relationships = office + '/officeDocument/2006/relationships'
    def rel(kind, target):
        return (f'<Relationships xmlns="{office}/package/2006/relationships">'
                f'<Relationship Id="rId1" Type="{relationships}/{kind}" Target="{target}"/></Relationships>')
    with ZipFile(path, 'w', ZIP_DEFLATED) as workbook:
        workbook.writestr('[Content_Types].xml', f'<Types xmlns="{office}/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        workbook.writestr('_rels/.rels', rel('officeDocument', 'xl/workbook.xml'))
        workbook.writestr('xl/_rels/workbook.xml.rels', rel('worksheet', 'worksheets/sheet1.xml'))
        workbook.writestr('xl/workbook.xml', f'<workbook xmlns="{spreadsheet}" xmlns:r="{relationships}">'
                          '<sheets><sheet name="Источники LENR" sheetId="1" r:id="rId1"/></sheets></workbook>')
        with workbook.open('xl/worksheets/sheet1.xml','w') as stream:
            stream.write(f'<worksheet xmlns="{spreadsheet}"><sheetData>'.encode())
            for row in records:
                cells = ''.join(f'<c t="inlineStr"><is><t>{escape(str(v if v is not None else ""))}</t></is></c>' for v in row)
                stream.write(f'<row>{cells}</row>'.encode())
            stream.write(b'</sheetData></worksheet>')

