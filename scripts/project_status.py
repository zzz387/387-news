"""Generate and package a public, reproducible snapshot of 387 News metrics."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from scripts import news
from scripts.lenr import enrichment, monitor, sources

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / 'scripts/status_ui'
MOSCOW = ZoneInfo('Europe/Moscow')
SCHEMA = 1
DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')
TOPICS = (
    ('Теория и гипотезы', ('Гипотезы', 'Теоретические исследования')),
    ('Эксперименты', ('Экспериментальные исследования', 'Воспроизводимость')),
    ('Технологии и установки', ('Технологические разработки', 'Материалы и диагностика', 'Патенты')),
    ('Финансирование', ('Финансирование', 'Коммерциализация')),
    ('Конференции и мероприятия', ('Конференции и семинары', 'Организации и исследователи')),
    ('Смежная физика', ('Смежная физика', 'Холодная трансмутация')),
    ('Работы и обзоры', ('Научные публикации', 'Аналитика и дискуссии')),
)
SOURCE_TYPES = (
    ('Научные журналы и исследования', r'(^|\.)(pubmed\.ncbi\.nlm\.nih\.gov|nature\.com|science\.org|springer\.com|sciencedirect\.com|doi\.org|frontiersin\.org|bmj\.com|nejm\.org|plos\.org|jamanetwork\.com|arxiv\.org|zenodo\.org)$'),
    ('Образовательные организации', r'(\.edu(?:\.[a-z]+)?|\.ac\.[a-z]+)$'),
    ('Медицинские учреждения', r'(^|\.)(mayoclinic\.org|clevelandclinic\.org|nhs\.uk|who\.int|hopkinsmedicine\.org)$'),
    ('Официальные ресурсы', r'(\.gov(?:\.[a-z]+)?|\.gov\.ru|\.gouv\.fr|\.mil|europa\.eu)$'),
    ('Культурные учреждения', r'(^|\.)(metmuseum\.org|tate\.org\.uk|moma\.org|britishmuseum\.org|hermitagemuseum\.org|tretyakovgallery\.ru|pushkinmuseum\.art|culture\.ru)$'),
    ('СМИ', r'(^|\.)(bbc\.com|bbc\.co\.uk|reuters\.com|theguardian\.com|tass\.ru|interfax\.ru|ria\.ru|wallpaper\.com|moskvichmag\.ru|nytimes\.com)$'),
)


def read(path, default=None):
    if path and Path(path).exists():
        return json.loads(Path(path).read_text(encoding='utf-8'))
    return default


def exact_day(value):
    if not isinstance(value, str) or not DAY.fullmatch(value[:10]):
        return None
    try:
        if len(value) > 10:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo:
                return stamp.astimezone(MOSCOW).date().isoformat()
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def clean(text, maximum):
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', str(text or ''))).split())[:maximum]


def first(text, pattern):
    match = re.search(pattern, text, re.S)
    return match[1] if match else ''


def external(value):
    return sources.safe_url(unescape(value or ''))


def source_type(host):
    return next((label for label, pattern in SOURCE_TYPES if re.search(pattern, host)), 'Другие источники')


def published_press(root, observed):
    archive = (root/'archive/index.html').read_text(encoding='utf-8')
    paths = sorted(set(re.findall(r'href="(/issues/[\w-]+/)"', archive)))
    issues = []
    for path in paths:
        base = root/path.strip('/')
        index = base/'index.html'
        if not index.is_file():
            continue
        meta = read(base/'release.json', {})
        issue_date = exact_day(meta.get('date') or base.name[:10])
        if not issue_date or meta.get('preview'):
            continue
        issue_html = index.read_text(encoding='utf-8')
        articles = []
        slugs = set(re.findall(r'href="' + re.escape(path) + r'articles/([\w-]+)/"', issue_html))
        for slug in sorted(slugs):
            article = base/'articles'/slug/'index.html'
            if not article.is_file():
                continue
            html = article.read_text(encoding='utf-8')
            title = clean(first(html, r'<h1(?:\s[^>]*)?>(.*?)</h1>'), 220)
            if not title:
                continue
            topic = clean(first(html, r'<div class="meta">(.*?)</div>'), 130).split(' · ')[0]
            links = []
            for block in re.findall(r'<(?:aside|section)[^>]+class="[^"]*\b(?:source-primary|sources)\b[^"]*"[^>]*>(.*?)</(?:aside|section)>', html, re.S):
                original = re.findall(r'<a[^>]*class="[^"]*source-original[^"]*"[^>]*href="([^"]+)"', block)
                for link in original or re.findall(r'href="(https?://[^"]+)"', block):
                    link = external(link)
                    if link and sources.host(link) not in {'translate.google.com','translate.yandex.ru','387.su'} and link not in links:
                        links.append(link)
            article_body = first(html,r'(<article\b.*?</article>)') or html
            illustrated = False
            for src in re.findall(r'<img\b[^>]+src="(/[^"]+)"', article_body):
                if (src.startswith(('/assets/illustrations/','/assets/art/','/assets/images/'))
                        and '..' not in src and (root/src.lstrip('/')).is_file()):
                    illustrated = True
                    break
            articles.append(dict(title=title, topic=topic or 'Не классифицировано',
                                 summary=clean(first(html,r'<p class="dek">(.*?)</p>'), 220),
                                 url=path+'articles/'+slug+'/', illustrated=illustrated, sources=links))
        # Two variants can share an issue date. Their paths identify distinct public editions.
        delivered = observed.get(issue_date) if not base.name.endswith(('-v41','-r')) else None
        observed_day = exact_day(delivered)
        issues.append(dict(date=observed_day or issue_date, issue_date=issue_date, url=path,
                           kind=meta.get('kind') or ('articles' if articles else 'brief'),
                           schedule=on_time(issue_date, delivered), articles=articles))
    return issues


def on_time(issue_date, actual):
    if not actual:
        return None
    start = datetime.fromisoformat(issue_date+'T06:00:00').replace(tzinfo=MOSCOW)
    return start <= datetime.fromisoformat(actual) <= start+timedelta(minutes=15)


def snapshot(state):
    queue = state.get('metadata_queue', {})
    ready = sum(enrichment.evidence_for(state, uid).get('status') == 'EVIDENCE_READY' for uid in queue)
    jobs = state.get('backfill', {}).get('jobs', {})
    active = {uid for uid,row in state.get('sources',{}).items() if row.get('active') is True}
    endpoints = {state['sources'][uid].get('verified_endpoint') for uid in active}
    return dict(items=sum(not row.get('editor_hidden') for row in state.get('items',{}).values()), active=len(active), channels=len(state.get('channels',{})),
                verified_channels=len(endpoints & set(state.get('channels',{}))),
                queue=len(queue), ready=ready, waiting=len(queue)-ready,
                archive_total=len(jobs),
                archive_complete=sum(j.get('status')=='complete' and j.get('finished') is True for j in jobs.values()))


def states_from_git(ref, cursor):
    params = ['git','log','--first-parent','--format=%H%x09%cI',ref]
    if cursor:
        params[-1] = cursor+'..'+ref
    result = subprocess.run(params, check=True, capture_output=True, text=True).stdout.splitlines()
    for line in reversed(result):
        commit, stamp = line.split('\t',1)
        raw = subprocess.run(['git','show',commit+':state.json'], check=True, capture_output=True).stdout
        yield commit, stamp, json.loads(raw)


def update_ledger(ledger, states):
    dates = ledger.setdefault('days', {})
    first_seen = ledger.setdefault('first_seen', {})
    for sha,stamp,state in states:
        when = exact_day(stamp)
        anchored = bool(ledger.get('cursor'))
        for uid in state.get('items',{}):
            first_seen.setdefault(uid,when if anchored else None)
        current = snapshot(state)
        dates[when] = dict(current, as_of=stamp)
        ledger['cursor'] = sha
        ledger.setdefault('coverage_start',when)


def topic(item):
    if item.get('grant') or item.get('funding_kind'):
        return 'Финансирование'
    tags = set(item.get('tags',[]))
    return next((label for label, options in TOPICS if tags.intersection(options)), 'Не классифицировано')


def aggregate(root, state, ledger, now):
    items = {key:row for key,row in state['items'].items() if not row.get('editor_hidden')}
    directory = {row['source_id']:row for row in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
    geo = read(ROOT/'config/status/geography.json',{})
    links = geo['evidence']
    orgs = geo['organizations']
    public_sources = {}
    lenr = []
    for uid,row in sorted(items.items()):
        url = external(row.get('url'))
        if not url:
            continue
        # The analytics index includes only the editorial card and allowlisted metadata.
        # It never copies abstracts, queue rows or credentials from the state.
        sid = row['source']
        source = directory.get(sid,{})
        public_sources[sid] = dict(name=clean(source.get('name') or sid, 130), url=external(source.get('url')))
        link = links.get(uid,{})
        organizations = [key for key in link.get('orgs',[]) if key in orgs]
        lenr.append(dict(id=uid, title=clean(row.get('title_ru') or row.get('title'),230),
                         summary=clean(row.get('teaser_ru') or row.get('description'),200),
                         date=exact_day(row.get('published_at') or row.get('date')) if row.get('date_kind')!='discovery' else None,
                         added=ledger['first_seen'].get(uid),
                         url=url, source=sid, topic=topic(row),
                         tags=[clean(tag,90) for tag in row.get('tags',[])[:12]],
                         historical=row.get('historical') is True or row.get('origin')=='RETROSPECTIVE',
                         editorial=row.get('editorial_method') if row.get('editorial_method') in {'gemini','non_ai'} else None,
                         processed=exact_day(row.get('editorial_processed_at')), organizations=organizations))
    press = published_press(root, ledger.get('publications',{}))
    current = snapshot(state)
    from scripts.lenr.radar import metrics as radar_metrics
    current['radar'] = radar_metrics(state)
    latest_cycle = state.get('cycles',[])[-1] if state.get('cycles') else {}
    jobs = state.get('backfill',{}).get('jobs',{})
    batches = state.get('source_recovery',{}).get('v2',{}).get('batches',{}).values()
    last_recovery = max((b['checked'] for b in batches if b.get('checked') and b.get('completed')), default=None)
    recovered = sum(b.get('completed',0) for b in batches if b.get('checked') == last_recovery)
    current.update(recovery_date=last_recovery, recovery_checked=recovered)
    current.update(as_of=state.get('updated_at'), cycle=latest_cycle.get('completed_at'),
                   checked_sources=latest_cycle.get('checked'),
                   archive_from=min((j['left'] for j in jobs.values() if j.get('left')),default=None),
                   archive_to=max((j['right'] for j in jobs.values() if j.get('right')),default=None))
    through = (now.astimezone(MOSCOW).date()-timedelta(days=1)).isoformat()
    public_history = ledger.get('days',{})
    current_day = now.astimezone(MOSCOW).date().isoformat()
    public_history.setdefault(current_day,dict(snapshot(state),as_of=state.get('updated_at')))
    public_history = dict(sorted(public_history.items()))
    for day, point in public_history.items():
        additions = [row for row in lenr if row['added']==day]
        day_issues = [issue for issue in press if issue['date']==day]
        articles = [a for issue in day_issues for a in issue['articles']]
        known = [row for row in lenr if row['date']==day]
        point.update(added=len(additions) if day>ledger['coverage_start'] else None,
                     historical=sum(row['historical'] for row in additions) if day>ledger['coverage_start'] else None,
                     press_issues=len(day_issues),press_articles=len(articles),press_illustrated=sum(a['illustrated'] for a in articles),
                     lenr_topics=dict(Counter(row['topic'] for row in known)),
                     lenr_sources=dict(Counter(row['source'] for row in known)),
                     lenr_geography=dict(Counter(code for row in known
                                                for code in {orgs[k]['country'] for k in row['organizations']})),
                     press_topics=dict(Counter(row['topic'] for row in articles)),
                     recovery_checked=recovered if day==last_recovery else None,
                     press_sources=dict(Counter(source_type(sources.host(link)) for row in articles for link in row['sources'])))
    return dict(schema=SCHEMA, updated_at=now.isoformat(), through=through,
                coverage_start=ledger.get('coverage_start'), lenr=lenr, press=press,
                sources=public_sources, organizations=orgs, current=current, history=public_history,
                source_types={sources.host(url):source_type(sources.host(url)) for issue in press
                              for article in issue['articles'] for url in article['sources']})


def write_report(args):
    ledger = read(args.output/'ledger.json', {'schema':SCHEMA})
    if ledger['schema']!=SCHEMA:
        raise ValueError('STATUS_SCHEMA_UNKNOWN')
    ledger.setdefault('publications',{}).update(read(args.delivery,{}))
    update_ledger(ledger,states_from_git(args.lenr_ref,ledger.get('cursor')))
    state = json.loads(subprocess.run(['git','show',args.lenr_ref+':state.json'],
                                      check=True,capture_output=True).stdout)
    report = aggregate(args.root,state,ledger,datetime.now(timezone.utc))
    monitor.atomic(args.output/'report.json',report)
    monitor.atomic(args.output/'ledger.json',ledger)
    print(f"Status report {len(report['lenr'])} LENR, {len(report['press'])} press editions, {len(report['history'])} dated snapshots")


def render(root, report):
    target = root/'status'
    target.mkdir(parents=True,exist_ok=True)
    data = read(report)
    if data:
        if data.get('schema')!=SCHEMA or not data.get('lenr') or not data.get('press'):
            raise ValueError('STATUS_REPORT_INVALID')
        shutil.copyfile(report,target/'report.json')
    shutil.copyfile(UI/'world.json',target/'world.json')
    dates = sorted((path.parent.name[:10] for path in (root/'issues').glob('*/index.html')
                    if DAY.fullmatch(path.parent.name[:10])),reverse=True)
    edition_day = date.fromisoformat(dates[0]) if dates else datetime.now(MOSCOW).date()
    edition = read(root/'issues'/str(edition_day)/'release.json',{})
    header = news.page_header('Статус','Мониторинг LENR и газета 387 News','/status/',edition_day,
                              edition.get('number',1),root=root)
    header = header.replace('</head>','<link rel="stylesheet" href="/assets/status.css">'
                            '<script type="module" src="/assets/status.js"></script></head>')
    header = header.replace('</nav>','<a href="/status/" aria-current="page">Статус</a></nav>',1)
    (target/'index.html').write_text(header+(UI/'body.html').read_text(encoding='utf-8')+
                                   news.page_footer(),encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['build','render'])
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--lenr-ref',default='refs/status-work/lenr')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--report',type=Path)
    parser.add_argument('--delivery',type=Path)
    args = parser.parse_args()
    if args.mode=='build':
        write_report(args)
    else:
        render(args.root,args.report)


if __name__=='__main__':
    main()
