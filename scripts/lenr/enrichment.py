"""Small normal-mode evidence batches and publication of reviewed annotations."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import time

from . import editorial_policy, import_records, monitor, network, routes, sources

REVIEWS = monitor.REGISTRY.parent/'reviewed'
EVIDENCE_ADAPTER = 'exact-doi-2026-12-28'
VERSION_ADAPTER = 'zenodo-concept-2026-12-29'
BIBLIOGRAPHIC_SUBJECTS = (
    (r'lattice[- ](?:confinement|assisted) fusion|格子閉じ込め核融合|格点约束聚变', 'синтез с удержанием в кристаллической решётке'),
    (r'cold (?:nuclear )?fusion|fusion froide|fusione fredda|核冷聚变', 'холодный ядерный синтез'),
    (r'low.energy nuclear reactions?|réactions nucléaires à basse énergie|低エネルギー核反応|低能核反应|\bLENR\b',
     'низкоэнергетические ядерные реакции'),
    (r'condensed matter nuclear science|\bCMNS\b', 'ядерные явления в конденсированных средах'),
    (r'quantum hydrogen energy|量子水素エネルギー|量子氢能', 'квантовая водородная энергетика'),
    (r'nuclear transmutation', 'ядерная трансмутация'),
    (r'solid[- ]state fusion', 'ядерный синтез в твёрдом теле'),
)


REPOSITORY_TERMS = (
    (r'calorimetr|калориметр', 'калориметрия'),
    (r'deuteri|дейтери', 'дейтерий'),
    (r'palladium|паллади', 'палладий'),
    (r'titanium|титан(?:а|ом|е)?\b', 'титан'),
    (r'lattice confinement|удержани[ея] в кристаллической', 'удержание в кристаллической решётке'),
    (r'electron screening|электронное экранирование', 'электронное экранирование'),
    (r'coulomb barrier|кулоновск[а-я]+ барьер', 'кулоновский барьер'),
    (r'quantum tunnel|квантов[а-я]+ туннел', 'квантовое туннелирование'),
    (r'activation memory', 'память об активации материала'),
    (r'localized thermalization', 'локальная термализация'),
    (r'poisson measurements', 'пуассоновская статистика измерений'),
    (r'fusion neutrons?|neutron emission|neutron yield', 'нейтронное излучение'),
    (r'proton[- ]boron', 'протон-борное топливо'),
    (r'metal hydrides?', 'гидриды металлов'),
    (r'hydrogen loading', 'насыщение водородом'),
    (r'deuterium loading', 'насыщение дейтерием'),
    (r'electroly[st]', 'электролиз'),
    (r'excess heat|anomalous heat', 'избыточное тепловыделение'),
    (r'beam[- ]target|deuteron beam', 'пучок и мишень'),
    (r'co[- ]?deposition', 'совместное осаждение'),
    (r'hydrogen permeation', 'проникновение водорода'),
    (r'bose.\s*einstein condens', 'конденсация Бозе — Эйнштейна'),
    (r'density functional theory', 'теория функционала плотности'),
    (r'phonon', 'фононы'),
    (r'muon[- ]cataly', 'мюонный катализ'),
    (r'neutron diffraction', 'нейтронная дифракция'),
    (r'x.ray diffraction', 'рентгеновская дифракция'),
    (r'crystal lattice|lattice structure', 'кристаллическая решётка'),
    (r'interstellar medium|interstellar matter', 'межзвёздная среда'),
    (r"earth.s crust|terrestrial crust", 'земная кора'),
    (r'nuclear structure|structure of (?:atomic )?nuclei', 'структура атомных ядер'),
    (r'nuclear fission', 'деление атомных ядер'),
    (r'circulating nucleons', 'циркуляция нуклонов'),
    (r'electron capture', 'электронный захват'),
    (r'element formation|formation of (?:chemical )?elements', 'образование химических элементов'),
    (r'isotope (?:ratio|analysis|distribution)|isotopic (?:composition|ratio)', 'изотопный состав'),
    (r'laser[- ]induced|laser irradiation|laser ablation', 'воздействие лазерного излучения'),
    (r'neutron detection|neutron detector', 'регистрация нейтронов'),
    (r'plasma discharge|glow discharge|electric discharge', 'электрический разряд'),
    (r'thermal desorption', 'термическая десорбция'),
    (r'proton accelerator|deuteron accelerator', 'ускорительная установка'),
    (r'metal nanoparticles|palladium nanoparticles|nickel nanoparticles', 'металлические наночастицы'),
    (r'nickel.hydrogen|hydrogen.nickel', 'система никель — водород'),
    (r'chemical reactions?', 'химические реакции'),
    (r'fusion cross.section|reaction cross.section', 'сечение реакции'),
    (r'thermal model|heat transfer', 'теплоперенос'),
    (r'molecular dynamics', 'молекулярная динамика'),
    (r'open quantum systems?', 'открытые квантовые системы'),
    (r'magnetic field', 'магнитное поле'),
    (r'dark matter', 'тёмная материя'),
    (r'quantum entanglement', 'квантовая запутанность'),
    (r'geothermal energy', 'геотермальная энергия'),
    (r'cosmic rays', 'космические лучи'),
    (r'binding energy', 'энергия связи'),
    (r'neutrino', 'нейтрино'),
)

INDEX_HOSTS = {
    'OA': 'api.openalex.org', 'OPENAIRE': 'api.openaire.eu', 'DOAJ': 'doaj.org',
    'DC': 'api.datacite.org', 'EPMC': 'www.ebi.ac.uk', 'CROSS': 'api.crossref.org',
    'NTRS': 'ntrs.nasa.gov',
}


def recover_listed_entries(state):
    queue = state.setdefault('metadata_queue', {})
    pending = {row.get('radar_listed') for row in queue.values()}
    aliases = {key for row in queue.values() for key in monitor.keys(row) if not key.startswith('title:')}
    recovered = 0
    for uid, row in state.get('items', {}).items():
        if (row.get('annotation') != 'PENDING_ENRICHMENT' or row.get('editor_hidden')
                or uid in queue or uid in pending or not row.get('published_at')
                or any(key in aliases for key in monitor.keys(row))):
            continue
        queue[uid] = {**row, 'radar_listed': uid}
        recovered += 1
    return recovered


def repository_title(title):
    # Numbered versions of a recurring title require editorial comparison.
    return re.split(r'\s+v(?:ersion)?[ .]*\d+(?:\.\d+)*\b',monitor.normal(title),maxsplit=1)[0].strip(' .:—-')


def review_identity(record):
    title = monitor.normal(record.get('original_title') or record.get('title',''))
    keys = {key for key in monitor.keys(dict(record,title=title)) if key.startswith(('url:','doi:'))}
    if len(title)>=28:
        keys.add('review-title:'+title)
    return keys


def withheld_keys(state):
    keys = set()
    for hold in state.get('editorial_withheld',{}).values():
        record = hold.get('record',{})
        if record.get('url') and hold.get('decision') not in ('PUBLISHED','REOPENED'):
            keys.update(review_identity(record))
    return keys


def evidence_for(state, uid):
    normal = state.get('metadata_evidence',{}).get(uid,{})
    audit = state.get('route_audit',{}).get('metadata',{}).get(uid,{})
    if audit.get('editorial_excerpt') and audit.get('status')=='EVIDENCE_READY' and not normal.get('editorial_excerpt'):
        return audit
    if normal.get('status')=='EVIDENCE_READY':
        return normal
    if audit.get('status')=='EVIDENCE_READY':
        return audit
    return max((normal,audit),key=lambda row:row.get('last_verified',''))


def matching_location(queued, verified, doi):
    a,b = sources.safe_url(queued),sources.safe_url(verified)
    if not a or not b:
        return False
    if a==b:
        return True
    identifier = doi.lower() if isinstance(doi,str) else ''
    match = re.fullmatch(r'10\.5281/zenodo\.(\d+)',identifier)
    if not match:
        return False
    allowed = {
        ('doi.org','/'+identifier),
        ('zenodo.org','/doi/'+identifier),
        ('zenodo.org','/record/'+match[1]),
        ('zenodo.org','/records/'+match[1]),
    }
    return all(loc.startswith('https://') and
               (sources.host(loc),urlsplit(loc).path.rstrip('/').lower()) in allowed for loc in (a,b))


def reconcile_queue(state, today):
    """Consolidate exact DOI matches and fill coarse dates from matching evidence."""
    from .radar import identity

    groups = defaultdict(list)
    queue = state.get('metadata_queue',{})
    counts = Counter()
    for uid,item in queue.items():
        proof = evidence_for(state,uid)
        previous = item.get('date') or ''
        verified = proof.get('publication_date') or ''
        displayed = state.get('items', {}).get(item.get('radar_listed'), {})
        if (previous != verified and verified and displayed.get('date') == verified
                and displayed.get('date_kind') != 'discovery' and proof.get('status') == 'EVIDENCE_READY'
                and identity(item, proof) and set(monitor.keys(displayed)).intersection(
                    key for key in monitor.keys(item) if key.startswith(('url:', 'doi:')))):
            item.setdefault('queued_date_original', previous)
            item['date'] = verified
            counts['dates_aligned_to_listed_record'] += 1
            previous = verified
        doi = str(item.get('doi') or '').strip().casefold()
        if not monitor.DOI.fullmatch(doi):
            continue
        groups[doi].append(uid)
        if (proof.get('status')=='EVIDENCE_READY' and len(previous) in (4,7)
                and re.fullmatch(r'\d{4}-\d{2}-\d{2}',verified)
                and verified.startswith(previous+'-') and verified<=today
                and proof.get('original_title')==(item.get('original_title') or item.get('title'))
                and matching_location(item.get('url'),proof.get('canonical_url'),doi)):
            try:
                date.fromisoformat(verified)
            except ValueError:
                continue
            item['queued_date_original'] = previous
            item['date'] = verified
            counts['dates_refined'] += 1
    for uids in groups.values():
        if len(uids)<2:
            continue
        items = [queue[uid] for uid in uids]
        titles = {monitor.normal(item.get('original_title') or item['title']) for item in items}
        dates = [item['date'][:10] for item in items]
        precise = max(dates,key=len)
        if len(titles)!=1 or not all(precise.startswith(stamp) for stamp in dates):
            continue
        preferred = max(uids,key=lambda uid:(
            bool(queue[uid].get('radar_listed')),
            evidence_for(state,uid).get('status')=='EVIDENCE_READY',
            evidence_for(state,uid).get('publication_date')==queue[uid]['date'],
            len(queue[uid]['date'][:10])))
        retained = queue[preferred]
        for uid in uids:
            if uid==preferred:
                continue
            removed = queue.pop(uid)
            alternatives = {removed['url'],*removed.get('alternatives',[]),*retained.get('alternatives',[])}
            retained['alternatives'] = sorted(alternatives-{retained['url']})
            retained['discovery_sources'] = sorted({removed['source'],retained['source'],
                *removed.get('discovery_sources',[]),*retained.get('discovery_sources',[])})
            state.setdefault('editorial_duplicates',{})[uid] = dict(retained=preferred,record=removed)
            counts['duplicates_consolidated'] += 1
    return counts


def queue_summary(state):
    known = {key for article in state.get('items',{}).values() for key in monitor.keys(article)}
    totals = Counter()
    for uid, item in state.get('metadata_queue',{}).items():
        if not item.get('radar_listed') and known.intersection(monitor.keys(item)):
            totals['ALREADY_PUBLISHED'] += 1
        elif evidence_for(state,uid).get('status')=='EVIDENCE_READY':
            totals['EDITORIAL_REVIEW'] += 1
        elif urlsplit(item['url']).path.lower().endswith('.pdf'):
            totals['PDF_TEXT_OR_OCR'] += 1
        elif item.get('doi'):
            totals['ABSTRACT_LOOKUP'] += 1
        else:
            totals['ALTERNATIVE_EVIDENCE'] += 1
    return totals


def poll(state, *, client=None, seconds=180, limit=36, today=None):
    if state.get('route_audit') and not state['route_audit'].get('fast_completed_at'):
        return 0
    today = today or datetime.now(timezone.utc).date()
    queue = state.get('metadata_queue',{})
    outcomes = state.get('metadata_evidence',{})
    pending = []
    review = {uid:row for uid,row in queue.items() if
              state.get('editorial_exceptions',{}).get(uid)=='REVIEW_PUBLICATION_VERSION'
              and str(row.get('doi','')).startswith('10.5281/zenodo.')}
    version_titles = {repository_title(row.get('original_title') or row['title']) for row in review.values()}
    version_records = {**review,**{uid:row for uid,row in state.get('items',{}).items() if
                       str(row.get('doi','')).startswith('10.5281/zenodo.') and
                       repository_title(row.get('original_title') or row['title']) in version_titles}}
    candidates = {**queue,**version_records}
    for uid,item in candidates.items():
        if editorial_policy.RESTRICTED.search(item.get('original_title') or item.get('title','')):
            continue
        previous = evidence_for(state,uid)
        attempts = outcomes.get(uid,{}).get('attempts',0)
        cutoff = (today-timedelta(days=2**attempts if attempts<3 else 7)).isoformat()
        text_due = (previous.get('status')=='EVIDENCE_READY' and not previous.get('editorial_excerpt')
                    and outcomes.get(uid,{}).get('excerpt_checked','')<=cutoff)
        new_route = (monitor.DOI.fullmatch(str(item.get('doi') or '')) and not previous.get('editorial_excerpt')
                     and outcomes.get(uid,{}).get('adapter')!=EVIDENCE_ADAPTER)
        version_due = uid in version_records and (
            outcomes.get(uid,{}).get('version_adapter') != VERSION_ADAPTER or
            not previous.get('concept_dois') and outcomes.get(uid,{}).get('excerpt_checked','') <= cutoff)
        if version_due or (uid in queue and (new_route or text_due or
                previous.get('status')!='EVIDENCE_READY' and previous.get('last_verified','')<=cutoff)):
            pending.append((outcomes.get(uid,{}).get('excerpt_checked',previous.get('last_verified','')),
                            item.get('detected') or '',uid))
    if not pending:
        return 0
    client = client or network.Client(allow_pdf=True)
    client.restore_policy(state)
    deadline = time.monotonic()+seconds
    checked = 0
    outcomes = state.setdefault('metadata_evidence',{})
    # Reserve part of the batch for recent arrivals while the oldest checks still advance.
    recent = max(1,limit//4)
    ordered = list(dict.fromkeys([*sorted(pending,key=lambda task:task[1],reverse=True)[:recent],
                                 *sorted(pending)]))
    for _,_,uid in ordered[:limit]:
        if time.monotonic()>=deadline:
            break
        attempts = outcomes.get(uid,{}).get('attempts',0)+1
        previous = evidence_for(state,uid)
        item = candidates[uid]
        result = routes.metadata_evidence(item,client,today.isoformat(),ocr=uid in queue)
        if previous.get('status')=='EVIDENCE_READY' and (
            result.get('status')!='EVIDENCE_READY' or
            not matching_location(item.get('url'),result.get('canonical_url'),item.get('doi')) or
            result.get('original_title')!=(item.get('original_title') or item.get('title')) or
            not result.get('publication_date','').startswith(item.get('date','')[:10])
        ):
            result = previous
        outcomes[uid] = {**result,'attempts':attempts,'excerpt_checked':today.isoformat(),'adapter':EVIDENCE_ADAPTER}
        if uid in version_records:
            outcomes[uid]['version_adapter'] = VERSION_ADAPTER
        checked += 1
    client.save_policy(state)
    return checked


def same_repository_version(state, proof, candidates):
    parents = set(proof.get('concept_dois',[]))
    digest = proof.get('abstract_sha256')
    if not parents or not digest:
        return None
    for uid in candidates:
        original = evidence_for(state,uid)
        if digest==original.get('abstract_sha256') and parents.intersection(original.get('concept_dois',[])):
            return uid
    return None


def automatic(state, *, limit=36):
    """Publish verified original headlines and attributed Russian annotations."""
    from .radar import identity
    data = monitor.registry()
    directory = {row['source_id']:row for row in monitor.source_rows(data)+state.get('discovered',[])}
    queue = state.get('metadata_queue',{})
    ready = sorted((uid for uid in queue if evidence_for(state,uid).get('status')=='EVIDENCE_READY'),
                   key=lambda uid:(queue[uid].get('detected') or '',uid))
    newest = max(1,limit*3//4)
    recent = sorted(ready,key=lambda uid:(
        not queue[uid].get('historical'), queue[uid].get('date') or '',queue[uid].get('detected') or '',uid),
        reverse=True)
    ready = list(dict.fromkeys([*recent[:newest],*ready]))
    from .policy_review import decision
    existing = {key:uid for uid,row in state.get('items',{}).items() for key in monitor.keys(row)
                if key.startswith(('url:','doi:'))}
    withheld = withheld_keys(state)
    repository_titles = defaultdict(list)
    for published_id,row in state.get('items',{}).items():
        if row.get('source')=='ZEN':
            repository_titles[repository_title(row.get('original_title') or row['title'])].append(published_id)
    exceptions = {}
    accepted = 0
    decisions_changed = False
    duplicates_changed = False
    for uid in ready:
        item = queue.get(uid)
        if not item:
            continue
        proof = evidence_for(state,uid)
        source = directory.get(item.get('source'),{})
        title = item.get('original_title') or item.get('title','')
        url = sources.safe_url(item.get('url'))
        if not isinstance(title,str) or not isinstance(item.get('title'),str) or not url:
            exceptions[uid] = 'REVIEW_INVALID_RECORD'
            continue
        keys = monitor.keys(item)
        if editorial_policy.RESTRICTED.search(title):
            decisions_changed |= decision(state,uid,item,{},'E','TOPIC_OUTSIDE_EDITORIAL_SCOPE','EXCLUDED')
            exceptions[uid] = 'REVIEW_TOPIC'
            continue
        if not (item.get('editorial_review_from') or item.get('radar_listed')) and withheld.intersection(review_identity(item)):
            exceptions[uid] = 'EDITORIAL_HOLD'
            continue
        matches = {existing[key] for key in keys if key in existing} - {item.get('radar_listed')}
        if matches:
            if len(matches)==1:
                retained = next(iter(matches))
                original = state['items'][retained]
                if monitor.normal(original.get('original_title') or original['title'])==monitor.normal(title):
                    state.setdefault('editorial_duplicates',{})[uid] = dict(retained=retained,record=queue.pop(uid))
                    duplicates_changed = True
                    continue
            exceptions[uid] = 'EXISTING_PUBLICATION_MATCH'
            continue
        if (not identity(item,proof) or
                proof.get('original_title')!=title or not isinstance(item.get('date'),str) or
                proof.get('publication_date')!=item.get('date')):
            exceptions[uid] = 'VERIFY_PUBLICATION_IDENTITY'
            continue
        listed = state.get('items', {}).get(item.get('radar_listed'))
        if listed and (listed.get('date') != item['date'] or listed.get('editor_hidden')
                       or not set(monitor.keys(listed)).intersection(
                           key for key in keys if key.startswith(('url:', 'doi:')))):
            exceptions[uid] = 'VERIFY_LISTED_REVISION'
            continue
        excerpt = proof.get('editorial_excerpt') or ''
        evidence_type = proof.get('teaser_evidence_type')
        evidence_url = sources.safe_url(proof.get('teaser_evidence_url'))
        owner = sources.host(source.get('url'))
        publisher = (source.get('name') if owner and sources.host(url)==owner and
                     ((evidence_type=='PUBLISHER_METADATA' and evidence_url==url) or
                      (evidence_type=='FEED_DESCRIPTION' and sources.host(evidence_url)==owner
                       and len(excerpt)>=100 and not re.match(r'^By:',title,re.I))) else None)
        repository_evidence = (
            evidence_type=='BIBLIOGRAPHIC_ABSTRACT' and sources.host(evidence_url) in {'api.datacite.org','zenodo.org'}
            or evidence_type=='API_ABSTRACT' and sources.host(evidence_url)=='api.datacite.org'
            or evidence_type=='PUBLISHER_METADATA' and matching_location(url,evidence_url,item.get('doi')))
        doi = str(item.get('doi') or '')
        repository = (not publisher and re.fullmatch(r'10\.5281/zenodo\.\d+',doi,re.I)
                      and matching_location('https://doi.org/'+doi,proof.get('canonical_url'),doi)
                      and repository_evidence and len(excerpt)>=100)
        index_abstract = (
            evidence_type == 'API_ABSTRACT' and item.get('discovery_method') == 'INDEX'
            and evidence_url and evidence_url == sources.safe_url(item.get('discovery_endpoint'))
            and sources.host(evidence_url) == INDEX_HOSTS.get(item.get('source')) and len(excerpt) >= 100
        )
        exact_abstract = (
            evidence_type == 'BIBLIOGRAPHIC_ABSTRACT' and len(excerpt) >= 100
            and monitor.DOI.fullmatch(doi) and proof.get('identity_doi') == doi.casefold()
            and sources.host(evidence_url) in {'api.crossref.org', 'api.datacite.org', 'zenodo.org'}
        )
        if item.get('grant') or not (publisher or repository or index_abstract or exact_abstract):
            exceptions[uid] = 'REVIEW_SOURCE_AND_ABSTRACT'
            continue
        level = monitor.relevance({**item,'title':title,'description':excerpt},data,item['source'])
        category, reason = editorial_policy.classify(title,excerpt)
        if not excerpt and publisher and level in ('A','B') and category is None:
            category, reason = 'A','VERIFIED_PUBLISHER_TITLE'
        if category not in ('A','B','C','D'):
            decisions_changed |= decision(state,uid,item,proof,category,reason,'EXCLUDED' if category=='E' else 'WAITING')
            exceptions[uid] = 'REVIEW_TOPIC'
            continue
        if accepted>=limit:
            continue
        tags = [label for label,pattern in monitor.TAGS.items() if re.search(pattern,title,re.I)]
        russian = len(re.findall('[а-яё]',title,re.I)) > len(re.findall('[a-z]',title,re.I))
        subject = next((label for pattern,label in BIBLIOGRAPHIC_SUBJECTS if re.search(pattern,title,re.I)),None)
        if editorial_policy.hypothesis(category,title,excerpt):
            tags.append(editorial_policy.HYPOTHESES)
        if not tags:
            tags = ['Научные публикации']
        if repository and repository_title(title) in repository_titles:
            versions = [version for version in repository_titles[repository_title(title)] if version!=item.get('radar_listed')]
            retained = same_repository_version(state,proof,versions)
            if retained and item.get('radar_listed'):
                exceptions[uid] = 'REVIEW_PUBLICATION_VERSION'
            elif retained:
                state.setdefault('editorial_duplicates',{})[uid] = dict(retained=retained,record=queue.pop(uid),
                                                                        reason='SAME_CONCEPT_AND_ABSTRACT')
                duplicates_changed = True
            elif versions and not item.get('radar_listed'):
                exceptions[uid] = 'REVIEW_PUBLICATION_VERSION'
            if retained or (versions and not item.get('radar_listed')):
                continue
        phrases = {
            'A':'Материал посвящён исследованию эффектов и систем LENR.',
            'B':'В работе авторы рассматривают модель или механизм LENR.',
            'C':'В публикации рассматривается физическая система, связанная с LENR.',
            'D':'В работе представлена междисциплинарная гипотеза, связывающая описываемое явление с LENR.',
        }
        description = phrases[category]
        if reason == 'VERIFIED_PUBLISHER_TITLE':
            description = f'Источник «{publisher}» опубликовал материал от {item["date"][:10]}. Тематика определена по оригинальному заголовку.'
        if subject:
            description += ' Предмет публикации — ' + subject + '.'
        terms = list(dict.fromkeys(label for pattern,label in REPOSITORY_TERMS
                                   if re.search(pattern,excerpt,re.I)))[:3]
        title_terms = [label for pattern,label in REPOSITORY_TERMS if re.search(pattern,title,re.I)]
        russian_excerpt=len(re.findall('[а-яё]',excerpt,re.I)) > len(re.findall('[a-z]',excerpt,re.I))
        if item.get('radar_listed') and not (russian_excerpt or terms or subject and title_terms):
            exceptions[uid] = 'REVIEW_SOURCE_AND_ABSTRACT'
            continue
        if repository and evidence_type!='BIBLIOGRAPHIC_ABSTRACT' and len(terms)<2:
            exceptions[uid] = 'REVIEW_SOURCE_AND_ABSTRACT'
            continue
        if publisher and evidence_type=='FEED_DESCRIPTION' and not terms and not subject and not (
                len(re.findall('[а-яё]',excerpt,re.I)) > len(re.findall('[a-z]',excerpt,re.I))):
            exceptions[uid] = 'REVIEW_SOURCE_AND_ABSTRACT'
            continue
        if terms:
            description += ' В аннотации упоминаются следующие объекты и методы: ' + ', '.join(terms) + '.'
        elif title_terms:
            description += ' В оригинальном заголовке упоминаются ' + ', '.join(title_terms[:2]) + '.'
        if russian_excerpt:
            sentences = re.split(r'(?<=[.!?])\s+',excerpt.strip())
            selected = []
            for sentence in sentences:
                if sentence and len(' '.join([*selected,sentence]))<=470:
                    selected.append(sentence)
                if len(selected)==2:
                    break
            if selected:
                description = 'По сообщению источника, ' + selected[0][0].lower()+selected[0][1:]
                if len(selected)>1:
                    description += ' ' + selected[1]

        headline = title
        if not russian and subject and (title_terms or terms) and (index_abstract or exact_abstract or repository):
            headline = subject.capitalize() + ' · ' + ', '.join((title_terms or terms)[:2])
        scientific_status = ('Отозванная публикация' if re.search(
            r'\b(withdrawn|retracted|ritrattato)\b|отозван',title,re.I) else
                             'Междисциплинарная гипотеза' if category=='D' else
                             'Теоретическая работа' if category=='B' else None)
        row = {**item,'original_title':title,'title':headline,'description':description,'url':url,
               'type':('Материал репозитория' if repository else item.get('type') or 'Публикация источника'),
               'tags':tags,'relevance':level or 'B','editorial_category':category,
               'editorial_policy_version':editorial_policy.VERSION,'scientific_status':scientific_status,
               'teaser_evidence_type':proof['teaser_evidence_type'],'teaser_evidence_url':proof['teaser_evidence_url'],
               'last_verified':proof.get('last_verified'),'annotation_origin':'BIBLIOGRAPHIC_RU',
               'editorial_method':'non_ai','translation_method':('original_ru' if russian else
                   'bibliographic_template' if headline!=title else 'original_language'),
               'annotation_method':'deterministic','ai_used':False,
               'editorial_processed_at':datetime.now(timezone.utc).isoformat()}
        if repository:
            row.update(source='ZEN',url=proof['canonical_url'],
                       discovery_source=item.get('discovery_source') or item['source'])
        try:
            import_records.merge(state,[row],clean_queue=False,strong_identity=True)
        except (ValueError,TypeError,KeyError,network.FetchError):
            exceptions[uid] = 'REVIEW_INVALID_RECORD'
            continue
        published_id = item.get('radar_listed') or sha256(monitor.keys(row)[0].encode()).hexdigest()[:24]
        existing.update({k:published_id for k in set(monitor.keys(item)+monitor.keys(row))
                         if k.startswith(('url:','doi:'))})
        decision(state,uid,row,proof,category,reason,'PUBLISHED')
        if repository:
            repository_titles[repository_title(title)].append(published_id)
        if review_id := item.get('editorial_review_from'):
            hold = state.get('editorial_withheld',{}).get(review_id)
            if hold is not None:
                hold.update(decision='PUBLISHED',policy_version=editorial_policy.VERSION,
                            category=category,justification=reason,review_required=False)
        del queue[uid]
        accepted += 1
    for uid,reason in exceptions.items():
        if reason in ('REVIEW_TOPIC','EDITORIAL_HOLD'):
            continue
        current = queue[uid]
        proof = evidence_for(state,uid)
        category, _ = editorial_policy.classify(current.get('original_title') or current['title'],
                                                proof.get('editorial_excerpt'))
        decisions_changed |= decision(state,uid,current,proof,category,reason,'EDITORIAL_REVIEW')
    changed = exceptions!=state.get('editorial_exceptions',{})
    if changed:
        state['editorial_exceptions'] = exceptions
    return accepted,changed or decisions_changed or duplicates_changed


def approval_rows(path):
    raw = path.read_bytes()
    value = json.loads(raw)
    if isinstance(value,dict):
        yield path.name,sha256(raw).hexdigest(),value
        return
    if not isinstance(value,list) or len(value)>50:
        raise ValueError('INVALID_EDITORIAL_BATCH')
    for index,row in enumerate(value):
        raw_row = json.dumps(row,sort_keys=True,ensure_ascii=False).encode()
        yield f'{path.name}:{index+1}',sha256(raw_row).hexdigest(),row


def approved(state, directory=REVIEWS, *, paths=None, records=None):
    """Import only a reviewed commit with identity and evidence matching the queue."""
    imported = state.setdefault('reviewed_annotations',{})
    source_ids = {row['source_id'] for row in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
    accepted = []
    entries = []
    imported_uids = []
    pending = state.get('metadata_queue',{})
    if records is None:
        records = (entry for path in sorted(directory.glob('*.json') if paths is None else paths)
                   for entry in approval_rows(path))
    for name,digest,value in records:
        if name in imported:
            if imported[name]!=digest:
                raise ValueError(f'APPROVED_ANNOTATION_CHANGED {name}')
            continue
        if not isinstance(value,dict):
            raise ValueError(f'INVALID_ANNOTATION {name}')
        row = dict(value)
        uid = row.pop('queue_id',None)
        queued = pending.get(uid)
        proof = evidence_for(state,uid)
        if not queued or proof.get('status')!='EVIDENCE_READY' or row.get('source') not in source_ids:
            raise ValueError(f'UNVERIFIED_ANNOTATION {name}')
        expected = {'url':'canonical_url','original_title':'original_title',
                    'date':'publication_date','teaser_evidence_type':'teaser_evidence_type',
                    'teaser_evidence_url':'teaser_evidence_url'}
        if any(row.get(field)!=proof.get(ref) or not row.get(field) for field,ref in expected.items()):
            raise ValueError(f'EVIDENCE_MISMATCH {name}')
        common = set(monitor.keys(row)) & set(monitor.keys(queued))
        if not any(not key.startswith('title:') for key in common):
            raise ValueError(f'PUBLICATION_IDENTITY_MISMATCH {name}')
        if not row.get('description','').strip() or len(row['description'])>500:
            raise ValueError(f'INVALID_TEASER_SIZE {name}')
        provenance = ('country','language','discovery_source','discovery_sources','discovery_method',
                      'discovery_endpoint','historical','origin','detected','alternatives')
        entries.append({**{key:queued[key] for key in provenance if key in queued},**row})
        accepted.append((name,digest))
        imported_uids.append(uid)
    changes = import_records.merge(state,entries,clean_queue=False,strong_identity=True) if entries else 0
    for uid in set(imported_uids):
        del pending[uid]
        changes += 1
    imported.update(accepted)
    return len(accepted),changes


def import_approvals(state, directory=REVIEWS):
    """Keep a stale or malformed committed approval from stopping the batch."""
    counts = Counter()
    errors = {}
    for path in sorted(directory.glob('*.json')):
        try:
            entries = list(approval_rows(path))
        except (ValueError,TypeError,KeyError,AttributeError,OSError,network.FetchError) as exc:
            errors[path.name] = type(exc).__name__
            continue
        for entry in entries:
            try:
                received,changes = approved(state,records=[entry])
            except (ValueError,TypeError,KeyError,AttributeError,OSError,network.FetchError) as exc:
                errors[entry[0]] = type(exc).__name__
                continue
            counts.update(received=received,changes=changes)
    changed = errors!=state.get('editorial_approval_errors',{})
    if changed:
        state['editorial_approval_errors'] = errors
    return counts['received'],counts['changes'],changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--check-evidence',action='store_true')
    parser.add_argument('--bulk',action='store_true',help='Process a larger bounded slice of the persistent editorial queue')
    args = parser.parse_args()
    state = json.loads(args.state.read_text())
    received,changes,approval_errors_changed = import_approvals(state)
    recovered = recover_listed_entries(state)
    reconciled = reconcile_queue(state,datetime.now(timezone.utc).date().isoformat())
    depth = len(state.get('metadata_queue', {}))
    limit = min(96, max(36, depth // 2)) if args.bulk or args.check_evidence else 36
    automatic_count, exceptions_changed = automatic(state, limit=limit)
    if received or recovered or reconciled or automatic_count or exceptions_changed or approval_errors_changed:
        state['updated_at'] = datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    checked = poll(state, seconds=min(480, 5*limit), limit=limit) if args.check_evidence or args.bulk else 0
    if checked:
        follow_up = reconcile_queue(state, datetime.now(timezone.utc).date().isoformat())
        reconciled.update(follow_up)
        additional, _ = automatic(state, limit=limit)
        automatic_count += additional
        state['updated_at'] = datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state, state)
    print(json.dumps(dict(approved=received,automatic=automatic_count,changes=changes,evidence_checked=checked,
                          reconciled=reconciled,recovered=recovered,
                          pending=len(state.get('metadata_queue',{})))),flush=True)


if __name__=='__main__':
    main()
