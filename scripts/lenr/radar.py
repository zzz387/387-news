"""Publish identity-checked links separately from language and editorial enrichment."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from . import editorial_policy as policy, enrichment, monitor, network, parse, routes, sources

VERSION = 'RADAR-2'
GENERIC_TITLE = re.compile(r'^(?:lenr|cold fusion|news|home|archive|about|главная|новости)$',re.I)
TECHNICAL_SUPPORT = re.compile(
    r'experiment|research|workshop|conference|review|re[- ]?examin|revisit|critici|negative result|observation|reactor|'
    r'prototyp|nucleosynthes|nuclei|system design|industrial development|laborator|catalys|'
    r'эксперимент|исследован|семинар|конференц|обзор|критик|реактор|разработк|прототип|'
    r'開発拠点|研究開発|イノベーション|ラジオ放送',re.I)
NON_NUCLEAR_PRODUCT = re.compile(r'\b(?:SLS powder binders?|ColdFusion server|CFML)\b',re.I)
MULTILINGUAL = re.compile(r'fusão (?:nuclear )?fria|fusión (?:nuclear )?fría|'
                          r'reakcje jądrowe o niskiej energii|fusion nucléaire froide|'
                          r'凝聚态核反应|凝聚态核科学|低能核反应|低エネルギー核反応|'
                          r'quantum hydrogen energy|量子水素エネルギー',re.I)
ID_METHODS = {'API_ABSTRACT','FEED_DESCRIPTION','PUBLISHER_METADATA','BIBLIOGRAPHIC_ABSTRACT',
              'OPEN_PDF_ABSTRACT','OPEN_PDF_OCR_ABSTRACT','CATALOGUE_RECORD'}


def category(title, context):
    if policy.RESTRICTED.search(title) or policy.RESTRICTED.search(context):
        return None, 'EXCLUDED_RESTRICTED_TOPIC'
    if NON_NUCLEAR_PRODUCT.search(title) and not (policy.PRIMARY.search(context) and policy.PHYSICS.search(context)):
        return None, 'TOPIC_CONTEXT_REQUIRED'
    result, reason = policy.classify(title,context)
    if result in {'A','B','C','D'}:
        return result, reason
    direct = policy.PRIMARY.search(title) or policy.RELATED.search(title) or MULTILINGUAL.search(title)
    has_subject = policy.PHYSICS.search(title) or policy.THEORY.search(title) or TECHNICAL_SUPPORT.search(title)
    if direct and has_subject and not policy.INCIDENTAL.search(title):
        return 'D' if policy.INTERDISCIPLINARY.search(title) else 'B' if policy.THEORY.search(title) else 'A', 'TOPIC_FROM_TITLE'
    if direct and not policy.INCIDENTAL.search(title):
        # The source supplies the headline. Surface directly named topics even
        # when it supplies no abstract, with a visible qualification.
        return 'C', 'TOPIC_LINK_PROVISIONAL'
    return None, 'TOPIC_CONTEXT_REQUIRED'


def identity(item, proof):
    doi = item.get('doi')
    title = item.get('original_title') or item.get('title','')
    target = item.get('url')
    if proof.get('teaser_evidence_type') not in ID_METHODS or proof.get('status') not in ('EVIDENCE_READY','IDENTITY_READY'):
        return False
    if not sources.safe_url(proof.get('teaser_evidence_url')) or not sources.safe_url(target):
        return False
    if monitor.normal(title) != monitor.normal(proof.get('original_title','')):
        return False
    if enrichment.matching_location(target,proof.get('canonical_url'),doi):
        return True
    return bool(doi and monitor.DOI.fullmatch(doi) and
                network.url(target)=='https://doi.org/'+doi.casefold() and proof.get('identity_doi')==doi.casefold())


def restore_holds(state):
    queue = state.setdefault('metadata_queue',{})
    known={key for item in [*queue.values(),*state['items'].values()] for key in monitor.keys(item)
           if not key.startswith('title:')}
    holds = {**state.get('editorial_decisions',{}), **state.get('editorial_withheld',{})}
    for uid,hold in holds.items():
        row=hold.get('record',{})
        title=row.get('original_title') or row.get('title')
        if hold.get('decision') in ('PUBLISHED','DUPLICATE','CONSOLIDATED') or uid in state.get('editorial_duplicates',{}) or not title or not sources.safe_url(row.get('url')) or not row.get('source'):
            continue
        row={**row,'title':title}
        keys={key for key in monitor.keys(row) if not key.startswith('title:')}
        if not known.intersection(keys) and uid not in queue:
            queue[uid]={**row,'id':uid}
            known.update(keys)


def list_ready(state, now=None):
    now=now or datetime.now(timezone.utc)
    when=now.isoformat()
    restore_holds(state)
    queue=state['metadata_queue']
    records=state.setdefault('radar',{}).setdefault('decisions',{})
    providers={r['source_id']:r for r in monitor.source_rows(monitor.registry())+state.get('discovered',[])}
    strong=defaultdict(set)
    titles=defaultdict(list)
    concepts=defaultdict(list)
    for uid,item in state['items'].items():
        for key in monitor.keys(item):
            if not key.startswith('title:'):
                strong[key].add(uid)
        if str(item.get('doi','')).startswith('10.5281/zenodo.'):
            proof = enrichment.evidence_for(state,uid)
            for concept in item.get('concept_dois') or proof.get('concept_dois',[]):
                concepts[concept].append(uid)
            titles[enrichment.repository_title(item.get('original_title') or item['title'])].append(uid)
    counters=Counter()
    for uid,item in sorted(queue.items(),key=lambda entry: (entry[1].get('date') or '',entry[0]),reverse=True):
        if item.get('radar_listed') in state['items']:
            continue
        title=item.get('original_title') or item.get('title','')
        url=sources.safe_url(item.get('url'))
        proof=enrichment.evidence_for(state,uid)
        checked=state['radar'].get('identity',{}).get(uid,{})
        if not identity(item,proof):
            proof=checked
        verified = identity(item,proof)
        context=proof.get('editorial_excerpt') or ''
        labels,evidence=category(title,context)
        if item.get('grant') and not labels and evidence!='EXCLUDED_RESTRICTED_TOPIC' and item.get('funding_scope')=='LENR':
            if policy.PRIMARY.search(title+' '+context) or policy.RELATED.search(title+' '+context):
                labels,evidence='C','REGISTERED_FUNDING_SCOPE'
        keys=[key for key in monitor.keys(item) if not key.startswith('title:')]
        matches=set().union(*(strong[key] for key in keys))
        if not url or item.get('source') not in providers or len(title.strip())<12 or GENERIC_TITLE.fullmatch(title.strip()):
            result='INVALID_LINK_OR_TITLE'
        elif len(matches)>1:
            result='CONFLICTING_IDENTIFIERS'
        elif matches:
            retained=state['items'][next(iter(matches))]
            if monitor.normal(title)==monitor.normal(retained.get('original_title') or retained['title']):
                existing_id=next(iter(matches))
                state.setdefault('editorial_duplicates',{}).setdefault(uid,
                    {'retained':existing_id,'record':item,'reason':'RADAR_EXACT_IDENTITY'})
                queue.pop(uid)
                result='DUPLICATE'
            else:
                result='IDENTIFIER_TITLE_CONFLICT'
        elif evidence=='EXCLUDED_RESTRICTED_TOPIC':
            result=evidence
        elif not verified:
            result='IDENTITY_CHECK_REQUIRED'
        elif not labels:
            result=evidence
        elif (retained := enrichment.same_repository_version(
                state, proof, titles[enrichment.repository_title(title)]
        )) and str(item.get('doi','')).startswith('10.5281/zenodo.'):
            state.setdefault('editorial_duplicates',{})[uid] = {
                'retained': retained, 'record':queue.pop(uid), 'reason':'SAME_CONCEPT_AND_ABSTRACT'}
            result='DUPLICATE'
        else:
            detected=item.get('discovered_at') or item.get('detected') or proof.get('last_verified')
            published=parse.date(proof.get('publication_date') or item.get('date'))
            if published and published[:10]>now.date().isoformat():
                result='FUTURE_DATE'
            elif not detected:
                result='DISCOVERY_DATE_REQUIRED'
            else:
                identifier=sha256(keys[0].encode()).hexdigest()[:24]
                tags=set(item.get('tags',[])) & monitor.TAGS.keys()
                if policy.hypothesis(labels,title,context):
                    tags.add(policy.HYPOTHESES)
                public={key:value for key,value in item.items() if key not in {
                    'title_ru','teaser_ru','translation_method','annotation_method','editorial_method',
                    'editorial_provider','editorial_model','editorial_processed_at','ai_used','annotation_origin'}}
                state['items'][identifier]={**public,'id':identifier,'original_title':title,'title':title,
                    'description':'','url':url,'date':published or detected[:10],
                    'published_at':published,'date_kind':'publication' if published else 'discovery',
                    'publication_date_precision':{4:'year',7:'month',10:'day'}.get(len(published),'time') if published else None,
                    'discovered_at':detected,'listing_ready_at':when,'updated_at':when,
                    'annotation':'PENDING_ENRICHMENT','editorial_category':labels,'radar_reason':evidence,
                    'tags':sorted(tags or {'Научные публикации'})}
                parents = proof.get('concept_dois',[])
                if parents:
                    state['items'][identifier]['concept_dois'] = parents
                    related = {other for parent in parents for other in concepts[parent]}
                    for other in related:
                        for current, alternative in ((identifier,other),(other,identifier)):
                            card = state['items'][current]
                            card['version_urls'] = sorted(set(card.get('version_urls',[])) | {state['items'][alternative]['url']})
                    for parent in parents:
                        concepts[parent].append(identifier)
                if evidence == 'TOPIC_LINK_PROVISIONAL':
                    state['items'][identifier]['topic_status']='Тематическая связь требует уточнения'
                if re.search(r'\b(withdrawn|retracted|ritrattato)\b|отозван',title,re.I):
                    state['items'][identifier]['scientific_status']='Отозванная публикация'
                item['radar_listed']=identifier
                for key in keys:
                    strong[key].add(identifier)
                if str(item.get('doi','')).startswith('10.5281/zenodo.'):
                    titles[enrichment.repository_title(title)].append(identifier)
                result='LISTED'
        if records.get(uid,{}).get('result')!=result or records[uid].get('version')!=VERSION:
            records[uid]={'result':result,'checked_at':when,'version':VERSION}
        counters[result]+=1
    return counters


def confirm_pending(state, seconds, limit=30, client=None):
    now=datetime.now(timezone.utc)
    today=now.date().isoformat()
    client=client or network.Client()
    client.restore_policy(state)
    deadline=time.monotonic()+seconds
    radar=state.setdefault('radar',{})
    decisions=radar.setdefault('decisions',{})
    checked=radar.setdefault('identity',{})
    queue=state.get('metadata_queue',{})
    due=[uid for uid,result in decisions.items() if uid in queue and result['result']=='IDENTITY_CHECK_REQUIRED'
         and checked.get(uid,{}).get('next_check','')<=today]
    due.sort(key=lambda uid:(checked.get(uid,{}).get('attempts',0), not bool(category(queue[uid]['title'],'')[0]),
                             -(int((queue[uid].get('date') or '0001')[:4]))))
    for uid in due[:limit]:
        if time.monotonic()>=deadline:
            break
        item=queue[uid]
        proof=routes.metadata_evidence(item,client,today,minimal=True)
        attempts=checked.get(uid,{}).get('attempts',0)+1
        checked[uid]={**proof,'attempts':attempts,'next_check':(now+timedelta(days=min(14,2**min(4,attempts-1)))).date().isoformat()}
    client.save_policy(state)
    return client.requests


def see_public(state, fetch=None, now=None):
    """Record the first verified observation of a prepared card on Pages."""
    waiting={uid:row for uid,row in state['items'].items() if row.get('listing_ready_at') and not row.get('listed_at')}
    if not waiting:
        return 0
    if fetch is None:
        from scripts.site_checks import fetch
    try:
        manifest=json.loads(fetch('https://387.su/lenr/data/manifest.json'))
        visible={row['id'] for row in manifest['entries']}
    except (OSError,ValueError,TypeError,KeyError,RuntimeError):
        return 0
    when=(now or datetime.now(timezone.utc)).isoformat()
    for uid in waiting.keys() & visible:
        waiting[uid].update(listed_at=when,listed_at_basis='first_verified_observation')
    return len(waiting.keys() & visible)


def hour_delta(start, end):
    try:
        left,right=(datetime.fromisoformat(value) for value in (start,end))
        if left.tzinfo and right.tzinfo and right>=left:
            return (right-left).total_seconds()/3600
    except (TypeError,ValueError):
        pass
    return None


def metrics(state):
    items=state.get('items',{}).values()
    readiness=[]
    placement=[]
    total=[]
    discovery=[]
    enriched=[]
    for item in items:
        delta=hour_delta(item.get('discovered_at'),item.get('listing_ready_at'))
        if delta is not None:
            readiness.append(delta)
        delta=hour_delta(item.get('discovered_at'),item.get('listed_at'))
        if delta is not None:
            placement.append(delta)
        delta=hour_delta(item.get('listed_at'),item.get('enriched_at'))
        if delta is not None:
            enriched.append(delta)
        if not item.get('historical'):
            delta=hour_delta(item.get('published_at'),item.get('discovered_at'))
            if delta is not None:
                discovery.append(delta)
    def summary(values,target):
        values.sort()
        if not values:
            return {'samples':0,'within':0}
        from math import ceil
        from statistics import median
        return dict(samples=len(values),within=sum(v<=target for v in values),median=round(median(values),2),
                    p90=round(values[ceil(len(values)*.90)-1],2),p95=round(values[ceil(len(values)*.95)-1],2),
                    maximum=round(values[-1],2))
    for item in items:
        delta=hour_delta(item.get('published_at'),item.get('listed_at'))
        if delta is not None:
            total.append(delta)
    return dict(prepared=summary(readiness,1),visible=summary(placement,1),discovered=summary(discovery,24),total_delay=summary(total,25),
                enriched=summary(enriched,24),listings=sum(bool(row.get('listing_ready_at')) for row in items),
                enriching=sum(row.get('annotation')=='PENDING_ENRICHMENT' for row in items))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('state',type=Path)
    parser.add_argument('--seconds',type=int,default=0)
    parser.add_argument('--observe-live',action='store_true')
    args=parser.parse_args()
    state=json.loads(args.state.read_text())
    old=json.dumps(state,ensure_ascii=False)
    confirmed=see_public(state) if args.observe_live else 0
    before=len(state['items'])
    list_ready(state)
    requests=0
    if args.seconds:
        requests=confirm_pending(state,args.seconds)
        list_ready(state)
    counters=Counter(value['result'] for uid,value in state['radar']['decisions'].items()
                     if uid in state['metadata_queue'] and value['result']!='LISTED')
    counts=dict(counters,LISTED=len(state['items'])-before,PUBLIC_OBSERVED=confirmed,IDENTITY_REQUESTS=requests)
    if json.dumps(state,ensure_ascii=False)!=old:
        state['updated_at']=datetime.now(timezone.utc).isoformat()
        monitor.atomic(args.state,state)
    print(json.dumps(counts,sort_keys=True),flush=True)


if __name__=='__main__':
    main()
