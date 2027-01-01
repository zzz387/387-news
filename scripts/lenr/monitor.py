"""Resumable LENR collection and qualification, independent of model quotas."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import network, parse, sources as directory

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT/'config/lenr/registry.json'
DUE = {'READY_TO_TEST','QUALIFY','SHARED'}
PUBLISHERS = {
    'RSF': ('Российский научный фонд','https://rscf.ru/contests/'),
    'MINOBR': ('Минобрнауки России','https://minobrnauki.gov.ru/'),
    'FASIE': ('Фонд содействия инновациям','https://fasie.ru/competitions/'),
    'SK': ('Сколково','https://sk.ru/'),
    'FPI': ('Фонд перспективных исследований','https://fpi.gov.ru/'),
    'FPG': ('Фонд президентских грантов','https://президентскиегранты.рф/'),
    'NTI': ('Фонд НТИ','https://nti.fund/'),
    'ASI': ('Агентство стратегических инициатив','https://asi.ru/'),
    'ROSATOM': ('Росатом','https://www.rosatom.ru/'),
    'MOS': ('Инновационная инфраструктура Москвы','https://i.moscow/'),
}
TAGS = {
    'Экспериментальные исследования':r'experiment|эксперимент',
    'Теоретические исследования':r'theor|теори',
    'Воспроизводимость':r'replicat|reproduc|null result|воспроизвод|нулевой результат',
    'Материалы и диагностика':r'calorimetr|hydride|калориметр|гидрид|diagnos',
    'Технологические разработки':r'prototype|technology|прототип|разработ',
    'Коммерциализация':r'commercial|pilot|коммерциализац|пилот',
    'Финансирование':r'funding|grant|investment|грант|финансирован',
    'Патенты':r'patent|патент',
    'Конференции и семинары':r'conference|symposium|workshop|конференц|семинар',
    'Научные публикации':r'publication|preprint|journal|препринт|журнал',
    'Холодная трансмутация':r'transmut|трансмутац',
    'Смежная физика':r'lattice|screening|экранирован',
    'Аналитика и дискуссии':r'review|critique|discussion|дискусс|обзор',
    'Гипотезы':r'(?!)',  # Assigned only by editorial policy using verified evidence.
    'Организации и исследователи':r'laboratory|university|лаборатор|университет',
}
GRANT = re.compile(r'call for (?:proposals|applications)|funding opportunit|грантовый конкурс|конкурс.{0,30}(?:грант|проект|исследован)|при[её]м заявок',re.I)
SCIENCE = re.compile(r'energy|research|scien|material|prototype|physic|науч|энерг|исследован|материал|прототип|физик',re.I)
DOI = re.compile(r'^10\.\d{4,9}/[^\s]+$',re.I)


RSF_CALL = re.compile(r'объявля(?:ет|ют|ется)|объявлен[ао]?|при[её]м заявок|откры(?:вает|вается|т) конкурс|начинает конкурс',re.I)


def grant_candidate(item, source):
    if not source.get('funding_channel'):
        return False
    title = item['title']
    text = title+' '+item['description']
    if source['source_id'] == 'RSF' and not RSF_CALL.search(title):
        return False
    return bool(GRANT.search(text) and SCIENCE.search(text))


def atomic(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n')
    temp.replace(path)


def registry():
    data = json.loads(REGISTRY.read_text())
    ids = [row['source_id'] for row in data['sources']]
    hosts = [row['host_group'] for row in data['reference_hosts']]
    if not ids or not all(isinstance(sid, str) and sid for sid in ids) or len(set(ids))!=len(ids) or len(set(hosts))!=len(hosts):
        raise ValueError('IMPORT_SCOPE_INVALID')
    return data


def source_rows(data):
    base = [dict(row) for row in data['sources']]
    if not any(row['source_id']=='OPENAIRE' for row in base):
        base.append(dict(source_id='OPENAIRE',name='OpenAIRE',url='https://explore.openaire.eu/',
                         source_type='Библиографический индекс',stage='REFERENCE_ONLY',priority='P2'))
    if not any(row['source_id']=='DOAJ' for row in base):
        base.append(dict(source_id='DOAJ',name='Directory of Open Access Journals',url='https://doaj.org/',
                         source_type='Библиографический индекс',stage='REFERENCE_ONLY',priority='P2'))
    funding_hosts = {urlsplit(s.get('url') or '').hostname for s in base if 'финанс' in str(s.get('category','')).lower()}
    for key,(name,loc) in PUBLISHERS.items():
        host = directory.host(loc)
        existing = next((s for s in base if directory.host(s.get('url'))==host),None)
        if existing:
            existing.update(funding_channel=True,funding_endpoint=loc)
        else:
            base.append(dict(source_id='FUND-'+key,name=name,country='Россия',country_code='RU',languages='ru',
                             url=loc,endpoint=loc,stage='QUALIFY',priority='P1',funding_channel=True))
    for row in base:
        row.setdefault('funding_channel',urlsplit(row.get('url') or '').hostname in funding_hosts)
    # Prefer the dated publisher feeds verified during the archive survey.
    for row in base:
        sid=row['source_id']
        if sid in ('ENG8','ISCMNS','NEWS','JCF'):
            host=urlsplit(row['url']).netloc
            row['api_url']='https://'+host+'/wp-json/wp/v2/posts?_fields=date,link,title,excerpt'
        if sid=='RSF':
            row.update(funding_channel=True,funding_endpoint='https://rscf.ru/news/found/',
                       historic_site_aliases=['https://rscf.ru/', 'https://www.rscf.ru/'])
    publishers, aliases = directory.publisher_registry()
    for row in base:
        row['alternative_names'] = sorted(set(row.get('alternative_names', [])) | {
            name for name, sid in aliases.items() if sid == row['source_id']})
    return base + publishers


def normal(text):
    return unicodedata.normalize('NFKC',text).casefold().replace('‑','-').replace('–','-')


def relevance(item, data, sid=None):
    title = normal(item.get('original_title') or item['title'])
    # An LENR phrase in a title does not make work on unrelated computing
    # or a general polemic a source on nuclear research.
    if re.search(r'\bsha[ -]?256\b|\bpreimage resistance\b|\bcryptanalysis\b',title):
        return None
    if 'quantum processor' in title and 'lenr power source' in title:
        return None
    text = normal(item['title']+' '+item['description'])
    path = urlsplit(item.get('url') or '').path.casefold()
    if sid=='MC' and '/mike-mckubre-archive/' not in path and not any(
            re.search(r'\b(?:mike|michael(?: c\.?)?) mckubre\b',author,re.I) for author in item.get('authors',[])):
        return None
    if sid=='ANT' and directory.host(item.get('url'))!='anthropoceneinstitute.com':
        return None
    if sid=='JMT' and not (re.search(r'/jcfmtg(?:-en)?/',path) or re.search(r'\bjcf[ -]?\d+',text)):
        return None
    # The host publishes events for multiple independent conference series.
    if sid=='IWA' and not re.search(r'\biwahlm\b|workshop on anomalies in hydrogen[- ]loaded metals',text):
        return None
    if re.search(r'adobe|\bcfml\b|coldfusion server',text):
        return None
    if re.search(r'epoxidized natural rubber|lady macbeth|superheavy (?:elements|nuclei)|lenr/pedot',text) and not re.search(
            r'low.energy nuclear reactions?|condensed matter nuclear|lattice confinement fusion',text):
        return None
    if re.search(r'\bdeuter\w+ fusion at thermal energ(?:y|ies)\b',text) and re.search(
            r'\b(?:palladium|deuterated metals?|metal (?:foil|lattice|target)s?)\b',text):
        return 'B'
    if sid in ('JCMNS','JCF','JMT','ISCMNS','NEWS','ENG8','CP','IKAR','CANR'):
        if re.search(r'\b(?:iccf|iwahlm|jcf|cmns)[- ]?\d+|deuter|hydrogen|energicell|\bqhe\b|трансмутац|водород|anomalous heat',text):
            return 'C' if 'lenr' not in text and 'cold fusion' not in text else 'A'
    for pattern, level in (
        (r'cold nuclear fusion|solid[- ]state fusion|lattice[- ]assisted fusion|格子閉じ込め核融合|格点约束聚变', 'B'),
        (r'低エネルギー核反応|低能核反应|核冷聚变|reacciones nucleares de baja energ[ií]a|'
         r'réactions nucléaires à basse énergie|reazioni nucleari a bassa energia|'
         r'niederenergetische kernreaktionen|quantum hydrogen energy|量子水素エネルギー|量子氢能', 'A'),
    ):
        if re.search(pattern,text):
            return level
    for level, indexes in (('A',(0,9)),('B',(1,))):
        for index in indexes:
            for term in data['topic_dictionary'][index]['terms'].split('; '):
                if term in ('классифицировать отдельно от классического LENR','экранирование','過剰熱'):
                    continue
                if re.search(r'(?<!\w)'+re.escape(normal(term))+r'(?!\w)',text):
                    if term in ('CANR','LANR','CMNS','ХЯС','ХТЯ','ТНЛТ') and not re.search(r'nuclear|fusion|research|ядер|синтез|трансмутац',text):
                        continue
                    return level
    from .editorial_policy import classify
    category, _ = classify(title,item['description'])
    return 'B' if category in {'B','C','D'} else category if category=='A' else None


def channel_url(value, since, until=None):
    # Legacy registries often record an HTTP address for a site that now serves HTTPS.
    # Upgrade only the scheme. Both the upgraded address and all redirects are validated.
    if value.startswith('http://'):
        value = 'https://' + value[len('http://'):]
    loc = network.url(value)
    p = urlsplit(loc)
    query = dict(parse_qsl(p.query))
    if parse.is_europe_pmc(loc):
        return parse.europe_pmc_query(loc,since)
    if p.hostname==parse.openaire.HOST:
        return parse.openaire.window(loc,since,until or datetime.now(timezone.utc).date())
    if p.hostname=='api.crossref.org':
        filters = [item for item in query.get('filter','').split(',')
                   if item and not item.startswith(('from-pub-date:', 'until-pub-date:'))]
        filters += ['from-pub-date:'+since, 'until-pub-date:'+(until or datetime.now(timezone.utc).date().isoformat())]
        fields = 'title,DOI,URL,published,abstract,ISSN'
        if any(item.startswith('award.') for item in filters):
            fields += ',funder'
        query.update(rows='20',filter=','.join(filters),sort='published',order='desc',select=fields)
        if p.path=='/works':
            if not any(key.startswith('query.') for key in query) and len(filters)==2:
                query.setdefault('query.bibliographic','low energy nuclear reactions cold fusion')
    if '/wp-json/wp/v2/posts' in p.path or query.get('rest_route')=='/wp/v2/posts':
        query.update(after=since+'T00:00:00',per_page='100',orderby='date',order='desc')
    return urlunsplit(p._replace(query=urlencode(query)))


def keys(item):
    result = ['url:'+item['url']]+['url:'+u for u in item.get('alternatives',[])]
    if item.get('guid') and str(item['guid']).startswith(('https://','urn:')):
        result.append('guid:'+str(item['guid']))
    if item.get('patent_family') and item.get('legal_event'):
        result.append('family:'+str(item['patent_family'])+'|'+str(item['legal_event']))
    doi = str(item.get('doi') or '').casefold().removeprefix('https://doi.org/')
    if DOI.fullmatch(doi):
        result.append('doi:'+doi)
    arxiv = re.search(r'arxiv\.org/(?:abs|pdf)/([\w./-]+)',item['url'])
    if arxiv:
        result.append('arxiv:'+re.sub(r'v\d+(?:\.pdf)?$','',arxiv[1]).removesuffix('.pdf'))
    titles = {item.get('original_title','')}
    if item.get('translation_method')!='bibliographic_template':
        titles.add(item['title'])
    for title in sorted(titles):
        if len(title)>=24 and item.get('date'):
            result.append('title:'+normal(title)+'|'+item['date'][:10])
    return result


def queue_for_review(state, item, identifier, pending_aliases, keys, today):
    queue = state.setdefault('metadata_queue',{})
    uid = next((pending_aliases[key] for key in keys if key in pending_aliases),identifier)
    fields = ('source','date','url','title','original_title','doi','discovery_source','discovery_method',
              'discovery_endpoint','country','language','relevance','tags','type','grant',
              'funding_scope','funding_kind','amount','currency','ano','deadline','status',
              'historical','origin','detected','discovered_at','discovery_review')
    record = queue.setdefault(uid,{'id':uid,'discovered_at':datetime.now(timezone.utc).isoformat()})
    for key in fields:
        if item.get(key) is not None:
            record.setdefault(key,item[key])
    record['discovery_sources'] = sorted(set(record.get('discovery_sources',())) | {item['source']})
    if record['url']!=item['url']:
        record['alternatives'] = sorted(set(record.get('alternatives',())) | {item['url']})
    pending_aliases.update({key:uid for key in keys})
    if item.get('discovery_endpoint') and item.get('last_verified') and item.get('title'):
        identity = state.setdefault('radar',{}).setdefault('identity',{})
        identity.setdefault(uid,dict(status='IDENTITY_READY',canonical_url=item['url'],
                                     original_title=item.get('original_title') or item['title'],
                                     publication_date=item.get('date'),last_verified=today,
                                     teaser_evidence_type='CATALOGUE_RECORD',
                                     teaser_evidence_url=item['discovery_endpoint'],
                                     editorial_excerpt=item.get('description','')[:1600]))
    if (len(item.get('description',''))>=100 and item.get('teaser_evidence_url')
            and item.get('teaser_evidence_type')):
        proof = state.setdefault('metadata_evidence',{})
        if proof.get(uid,{}).get('status')!='EVIDENCE_READY':
            proof[uid] = dict(status='EVIDENCE_READY',canonical_url=item['url'],
                              original_title=item.get('original_title') or item['title'],
                              publication_date=item['date'],last_verified=today,
                              teaser_evidence_type=item['teaser_evidence_type'],
                              teaser_evidence_url=item['teaser_evidence_url'],
                              editorial_excerpt=item['description'][:1600])


def active_interval(source):
    if source.get('source_id') in {'CROSS','DC','OA','ZEN','JCMNS','NTRS'}:
        return timedelta(hours=6)
    return timedelta(hours=12 if source.get('priority')=='P1' else 24)


def rotation(sources, statuses, today, candidate_limit, retry_limit, initial=False, now=None):
    active, activation, first, retries = [], [], [], []
    for source in sources:
        status = statuses.get(source['source_id'], {})
        checked = status.get('checked') or ''
        if source.get('stage') not in DUE:
            continue
        if not initial and (status.get('retry') or '') > today:
            continue
        if status.get('active'):
            attempted = status.get('attempted_at')
            if not initial and now and attempted:
                if now-datetime.fromisoformat(attempted) < active_interval(source):
                    continue
            elif not initial and status.get('success')==today:
                continue
            active.append(source)
        elif source.get('audited_channel') and checked<today:
            activation.append(source)
        elif not checked:
            first.append(source)
        elif checked < today:
            retries.append(source)
    priority = lambda row: (not row.get('audited_channel'), row.get('priority') not in ('P1', 'P2'), row.get('priority') != 'P1',
                            not row.get('funding_channel'), row['source_id'])
    first.sort(key=priority)
    activation.sort(key=priority)
    active.sort(key=lambda row: (statuses[row['source_id']].get('checked') or '', *priority(row)))
    retries.sort(key=lambda row: (statuses[row['source_id']].get('checked') or '', *priority(row)))
    # Reserve slots for rechecks without displacing all waiting new candidates.
    mixed = []
    for index in range(max(min(len(first),candidate_limit),min(len(retries),retry_limit))):
        if index < min(len(first),candidate_limit):
            mixed.append(first[index])
        if index < min(len(retries),retry_limit):
            mixed.append(retries[index])
    return active + activation[:retry_limit] + mixed


def remember_channel(status, candidate, today, **details):
    safe = directory.safe_url(candidate)
    if safe:
        status.setdefault('channel_checks', {})[safe] = dict(date=today, **details)


def collect(path, client=None, now=None, initial=False, maximum_seconds=1050, candidate_limit=36, retry_limit=12, source_id=None):
    data = registry()
    now = now or datetime.now(timezone.utc)
    from zoneinfo import ZoneInfo
    today = now.astimezone(ZoneInfo('Europe/Moscow')).date().isoformat()
    state = json.loads(path.read_text()) if path.exists() else {'sources':{},'channels':{},'items':{},'cycles':[]}
    directory.canonicalize(state, directory.publisher_registry()[1])
    client = client or network.Client()
    clock = time.monotonic()
    if isinstance(client,network.Client):
        client.restore_policy(state)
    memo = {}
    aliases = {k:i for i,row in state['items'].items() for k in keys(row)}
    pending_aliases = {k:i for i,row in state.get('metadata_queue',{}).items() for k in keys(row)}
    counters = Counter()
    attempted_sources, successful_sources = [], []
    failed_sources = {}
    sources = source_rows(data)+state.setdefault('discovered',[])
    entities = json.loads((REGISTRY.parent/'entities.json').read_text())
    researchers={name for row in state['items'].values() for name in row.get('researchers',[])}
    entities.extend(dict(name=name) for name in sorted(researchers) if len(name)>5)
    registered_hosts = {urlsplit(s.get('url') or '').hostname for s in sources}
    reference_hosts = {r['host_group'] for r in data['reference_hosts']}
    added = 0
    from .catalogue_cards import BRILLOUIN, NTI
    from .fast_audit import SUCCESS
    from .source_recovery import effective, nti_details, official_links, scope
    audited_routes = {sid:route for sid,route in effective(state).items()
                      if route.get('current_status') in SUCCESS and route.get('primary_route')}
    sources = [{**source,'audited_channel':True,
                'stage':'QUALIFY' if source.get('stage')=='MANUAL' else source.get('stage')}
               if source['source_id'] in audited_routes else source for source in sources]
    selected = rotation(sources,state['sources'],today,candidate_limit,retry_limit,initial,now=now)
    if source_id:
        requested = {name.strip() for name in source_id.split(',') if name.strip()}
        selected = [source for source in sources if source['source_id'] in requested and source.get('stage') in DUE]
        if not 1<=len(requested)<=8 or {source['source_id'] for source in selected}!=requested:
            raise ValueError('SOURCE_NOT_ELIGIBLE_FOR_AUTOMATIC_QUALIFICATION')
    for source in selected:
        if time.monotonic()-clock>maximum_seconds:
            break
        sid = source['source_id']
        status = state['sources'].setdefault(sid,{})
        metrics = Counter()
        days = 30 if now.weekday()==6 else 14 if not status.get('success') else 7
        floor = min((now-timedelta(days=days)).date().isoformat(),status.get('success') or today)
        endpoints = [source.get(k) for k in ('rss_url','api_url','sitemap_url','funding_endpoint','endpoint','monitor_url','fallback_url','news_url','url')]
        if sid in ('JCF','NEWS','ENG8','ISCMNS','JCMNS') and source.get('api_url'):
            endpoints.insert(0,source['api_url'])
        if sid=='RSF':
            endpoints.insert(0,source['funding_endpoint'])
        route = audited_routes.get(sid)
        scoped = {}
        if route:
            verified = [route['primary_route'],*route.get('fallback_routes',[])]
            endpoints[:0] = [entry['endpoint'] for entry in verified]
            scoped.update((entry['endpoint'],entry) for entry in verified if entry.get('scope'))
        if status.get('verified_endpoint') and status.get('method') in ('API','RSS') and sid!='RSF':
            endpoints.insert(0,status['verified_endpoint'])
        queue = [(v,0) for v in dict.fromkeys(v for v in endpoints if isinstance(v,str) and v)]
        seen = set()
        found = []
        rscf_sample = []
        method = None
        error = 'NO_PUBLICATION_METADATA'
        verified_endpoint = None
        errors = []
        while queue and len(seen)<6 and time.monotonic()-clock<maximum_seconds:
            candidate,depth = queue.pop(0)
            error = 'NO_PUBLICATION_METADATA'
            try:
                loc = channel_url(candidate,floor,today)
                if loc in seen:
                    continue
                seen.add(loc)
                old = state['channels'].get(loc,{})
                if loc not in memo:
                    hdr = network.accept_headers(loc)
                    hdr.update({h:old[k] for h,k in (('If-None-Match','etag'),('If-Modified-Since','last_modified')) if old.get(k)})
                    end,http,meta,body = client.get(loc,hdr)
                    parsed = parse.parse(body,end,meta.get('content-type','')) if http==200 else ([],[],old.get('method'))
                    memo[loc] = (end,http,meta,body,parsed)
                end,http,meta,body,(rows,children,kind) = memo[loc]
                recipe = scoped.get(candidate)
                if recipe:
                    if directory.host(end)!=directory.host(candidate):
                        continue
                    if http==200 and kind=='HTML' and recipe['scope']=='official' and not recipe.get('parser'):
                        children = official_links(body,end,meta.get('content-type',''),recipe)
                        scoped.update((child,recipe) for child in children)
                    rows = [item.copy() for item in rows if scope(item,recipe)]
                    if recipe.get('parser')==NTI:
                        nti_details(rows,client,data,source,clock+maximum_seconds)
                metrics['parsed'] += len(rows)
                valid = []
                for item in rows:
                    try:
                        item['url'] = network.url(item['url'])
                    except network.FetchError:
                        continue
                    if item['title'] and item.get('date') and item['date'][:10]<=today:
                        valid.append(item)
                metrics['invalid_date_or_link'] += len(rows)-len(valid)
                if sid=='RSF':
                    rscf_sample.extend(item for item in valid if directory.host(item['url'])=='rscf.ru')
                if valid:
                    error='NO_RELEVANT_SAMPLE'
                scoped_catalogue = (recipe and candidate==recipe.get('endpoint') and kind==recipe.get('adapter')
                                    and kind in ('API','RSS'))
                if not rows and kind in ('RSS','API'):
                    if (http==200 and (scoped_catalogue or status.get('active') and candidate==status.get('verified_endpoint')
                            and kind==status.get('method')) and parse.empty_collection(body,kind)):
                        method = kind
                        verified_endpoint = candidate
                        remember_channel(status,candidate,today,result='VERIFIED_EMPTY_WINDOW',method=kind,endpoint=end,records=0)
                        break
                    error='EMPTY_'+kind
                elif rows and not valid:
                    error='INVALID_DATE_OR_LINK'
                own_feed = (kind=='RSS' and directory.host(end)==directory.host(source.get('url'))
                            and len({item['url'] for item in valid if directory.host(item['url'])==directory.host(end)})>=2)
                if valid and (own_feed or any(relevance(i,data,sid) for i in valid) or
                              any(grant_candidate(i,source) for i in valid) or scoped_catalogue
                              or (recipe and recipe.get('parser') and kind=='HTML' and candidate==recipe['endpoint']
                                  and any(item.get('catalogue_adapter')==recipe['parser'] for item in valid))
                              or status.get('active') and kind in ('RSS','API') and candidate==status.get('verified_endpoint')):
                    state['channels'][loc] = {'end':end,'method':kind,'etag':meta.get('etag'),
                                              'last_modified':meta.get('last-modified'),
                                              'sha256':hashlib.sha256(body).hexdigest(),'checked':today}
                    evidence_url = directory.safe_url(candidate)
                    for item in valid:
                        item.update(discovery_method=kind,discovery_endpoint=evidence_url,
                                    original_title=item['title'],last_verified=today)
                        if item.get('description'):
                            from_list = item.get('catalogue_adapter')==BRILLOUIN
                            item.update(teaser_evidence_type={'RSS':'FEED_DESCRIPTION','API':'API_ABSTRACT'}.get(kind,'PUBLISHER_METADATA'),
                                        teaser_evidence_url=evidence_url if from_list or kind in ('RSS','API') else item['url'])
                    found.extend(valid)
                    method = kind
                    verified_endpoint = candidate
                    remember_channel(status,candidate,today,result='VERIFIED',method=kind,endpoint=end,records=len(valid))
                    # Follow only explicit same-origin next links, within the channel budget.
                    next_link = re.search(r'<([^>]+)>\s*;\s*rel="?next"?',meta.get('link',''))
                    if next_link and depth<2:
                        from urllib.parse import urljoin
                        next_url=urljoin(end,next_link[1])
                        if urlsplit(next_url).hostname==urlsplit(end).hostname:
                            queue.insert(0,(next_url,depth+1))
                            continue
                    break
                if http==304 and old.get('method') and status.get('active') and old.get('end'):
                    method = old['method']
                    verified_endpoint = candidate
                    remember_channel(status,candidate,today,result='UNCHANGED',method=method,endpoint=end)
                    break
                if depth < 2:
                    same = [c for c in children if directory.host(c)==directory.host(end)]
                    if sid=='RSF':
                        same=[c for c in same if '/news/found/' in c and c.rstrip('/').split('/')[-1]!='found']
                    queue = [(c,depth+1) for c in dict.fromkeys(same[:4])]+queue
            except network.FetchError as exc:
                error = str(exc)
            except (TimeoutError,network.socket.gaierror,parse.XML.ParseError) as exc:
                error='TIMEOUT' if isinstance(exc, TimeoutError) else 'DNS_ERROR' if isinstance(exc, network.socket.gaierror) else 'INVALID_XML'
            except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError,network.http.client.HTTPException) as exc:
                error = 'FETCH_OR_PARSE_FAILED'
                remember_channel(status,candidate,today,result=error,error_type=type(exc).__name__)
                errors.append(error)
                continue
            errors.append(error)
            remember_channel(status,candidate,today,result=error)
        if sid=='RSF' and not method and len({item['url'] for item in rscf_sample}) >= 2:
            # This official archive has a separate thematic gate. A current
            # sample can prove the parser even when it contains no open call.
            method = 'HTML'
            verified_endpoint = source['funding_endpoint']
            found = rscf_sample
            remember_channel(status,verified_endpoint,today,result='VERIFIED',method=method,
                             endpoint=verified_endpoint,records=len(rscf_sample))
        status['checked'] = today
        status['attempted_at'] = datetime.now(timezone.utc).isoformat()
        counters['attempted'] += 1
        attempted_sources.append(sid)
        if not method:
            error=next((code for code in errors if code in network.ACCESS_ERRORS or code.startswith('ROBOTS_UNVERIFIED')),error)
            failures = status.get('failures',0)+1
            status.update(code=error, failures=failures, retry=(now+timedelta(days=min(14,2**min(4,failures-1)))).date().isoformat())
            failed_sources[sid] = error
            counters['errors']+=1
        else:
            status.update(active=True,success=today,method=method,failures=0,retry='',code='NO_NEW_ITEMS')
            status.update(last_success_at=datetime.now(timezone.utc).isoformat(), verified_endpoint=verified_endpoint)
            counters['checked']+=1
            successful_sources.append(sid)
            for item in found:
                if item['date'][:10]<floor[:len(item['date'][:10])]:
                    metrics['before_window'] += 1
                    continue
                counters['detected']+=1
                metrics['detected'] += 1
                level = relevance(item,data,sid)
                grant = grant_candidate(item,source)
                if not level and not grant:
                    metrics['out_of_scope'] += 1
                    continue
                metrics['relevant'] += 1
                tags = [label for label,pattern in TAGS.items() if re.search(pattern,item['title']+' '+item['description'],re.I)]
                item.update(source=sid, discovery_source=sid, country=source.get('country_code'), language=source.get('languages'),
                            detected=today, origin='MONITORING', relevance=level or 'C',tags=tags,
                            type='Грантовый конкурс' if grant else 'Научная публикация' if item.get('doi') else 'Публикация источника',
                            entities=[e['name'] for e in entities if any(
                                re.search(r'(?<!\w)'+re.escape(normal(name))+r'(?!\w)',normal(item['title']+' '+item['description']))
                                for name in [e['name'],*e.get('aliases',[])])],
                            grant=bool(grant), annotation='SOURCE_METADATA', historical=item['date'][:10]<(now-timedelta(days=14)).date().isoformat())
                item['researchers']=[name for name in item['entities'] if name in researchers]
                item['entities']=[name for name in item['entities'] if name not in researchers]
                if grant:
                    item['tags'] = sorted(set(item['tags']) | {'Финансирование'})
                    item['funding_scope'] = 'LENR' if level in ('A','B') else 'RELATED'
                    item['status'] = 'завершён' if item.get('deadline') and item['deadline'][:10]<today else 'не установлено'
                choices = keys(item)
                existing = next((aliases[k] for k in choices if k in aliases),None)
                if existing:
                    counters['duplicates']+=1
                    metrics['duplicates'] += 1
                    saved=state['items'][existing]
                    saved['discovery_sources'] = sorted(set(saved.get('discovery_sources', [])) | {sid, saved.get('discovery_source') or saved['source']})
                    if item['url']!=saved['url'] and 'alternatives' not in saved.get('editor_locks',()):
                        saved['alternatives']=sorted(set(saved.get('alternatives',[])+[item['url']]))
                    if grant and saved.get('source')==sid and (
                        item.get('deadline') and saved.get('deadline')!=item['deadline'] or
                        saved.get('annotation')=='SOURCE_METADATA' and saved.get('description')!=item.get('description')
                    ):
                        saved.setdefault('changes',[]).append({'date':today,'previous_deadline':saved.get('deadline')})
                        if item.get('deadline'):
                            saved['deadline']=item['deadline']
                        if saved.get('annotation')=='SOURCE_METADATA' and 'teaser_ru' not in saved.get('editor_locks',()):
                            saved['description']=item['description']
                    continue
                identifier=hashlib.sha256(choices[0].encode()).hexdigest()[:24]
                if any(key in pending_aliases for key in choices):
                    counters['duplicates'] += 1
                    metrics['duplicates'] += 1
                else:
                    metrics['pending'] += 1
                    counters['unique_candidates'] += 1
                queue_for_review(state,item,identifier,pending_aliases,choices,today)
                host=urlsplit(item['url']).hostname
                if (level and added<5 and len(state['discovered'])<500 and host in reference_hosts and host not in registered_hosts
                        and host not in {'github.com','youtube.com','t.me','doi.org','x.com','facebook.com'}):
                    state['discovered'].append(dict(source_id='DISC-'+hashlib.sha256(host.encode()).hexdigest()[:16],
                        name=host,url='https://'+host+'/',endpoint=item['url'],stage='QUALIFY',priority='P2',
                        discovered=today,origin=item['url']))
                    registered_hosts.add(host)
                    added+=1
                status['code']='NEW_ITEMS'
            if found:
                status['last_publication']=max(status.get('last_publication') or '', *(r['date'] for r in found))
            last_publication = status.get('last_publication') or ''
            if last_publication and last_publication[:4] < '2025' and sid not in ('CROSS','DC','OA','JCMNS','NTRS'):
                status.update(active=False, archival_only=True, code='HISTORICAL_ONLY',
                              retry=(now+timedelta(days=30)).date().isoformat())
            else:
                status.pop('archival_only',None)
        if isinstance(client,network.Client):
            client.save_policy(state)
        status['metrics'] = dict(metrics)
        status['totals'] = dict(Counter(status.get('totals', {})) + metrics)
        atomic(path,state)
    state['updated_at']=datetime.now(timezone.utc).isoformat()
    state['cycles'].append(dict(counters,completed_at=state['updated_at'],date=today,
                                seconds=round(time.monotonic()-clock,1),requests=client.requests,ai_requests=0,
                                attempted_sources=attempted_sources,successful_sources=successful_sources,
                                failed_sources=failed_sources))
    state['cycles']=state['cycles'][-365:]
    atomic(path,state)
    print(json.dumps(state['cycles'][-1],ensure_ascii=False))
    return state


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--initial',action='store_true')
    parser.add_argument('--seconds',type=int,default=1050)
    parser.add_argument('--candidates',type=int,default=36)
    parser.add_argument('--retries',type=int,default=12)
    parser.add_argument('--source')
    args=parser.parse_args()
    collect(args.state,initial=args.initial,maximum_seconds=args.seconds,candidate_limit=args.candidates,retry_limit=args.retries,source_id=args.source)


if __name__=='__main__':
    main()
