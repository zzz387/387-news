"""One-time bibliographic survey of public source pages."""
import json,re,concurrent.futures,collections,time
from pathlib import Path
from urllib.parse import urlsplit,urljoin,urlencode
from bs4 import BeautifulSoup
from . import network,monitor,parse
from .backfill import initial_sources
data=monitor.registry()
sources=initial_sources(data)
index={}
groups=collections.defaultdict(list)
def add(sid,loc):
    try: loc=network.url(loc)
    except network.FetchError: return
    groups[urlsplit(loc).hostname].append((sid,loc))

for r in sources:
    sid=r['source_id']
    if r['stage'] in ('MANUAL','OUT_OF_SCOPE','REFERENCE_ONLY'):
        index[sid]={'status':r['stage']}
        continue
    loc=r.get('endpoint') or r.get('url')
    if not loc: continue
    add(sid,loc)
    if sid in ('CP','ENG8','IKAR','JCMNS','NEWS','ISCMNS','CANR','JCF','LF','ECW','BE','HYL','SFS','SSF','SEPLM','DARPA','FUND-RSF'):
        for k in ('rss_url','news_url','archive_url','url'):
            add(sid,r.get(k))
for sid,loc in {
 'RSF':'https://rscf.ru/news/found/', 'RSF-ALL':'https://rscf.ru/news/', 'RU-ARCHIVE':'https://rscf.ru/contests/archive/',
 'CP':'https://www.cleanplanet.co.jp/en/news/', 'JCMNS':'https://jcmns.org/issues','ECW':'https://e-catworld.com/feed/',
 'CP-JP':'https://www.cleanplanet.co.jp/news/', 'RSF-OPEN':'https://www.rscf.ru/contests/',
 'JOURNAL':'https://api.crossref.org/journals/2227-3123/works?rows=100&filter=from-pub-date%3A2025-01-01&select=title%2CDOI%2Cpublished%2Cabstract%2Cauthor',
 'SSF':'https://solidstatefusion.org/grants/', 'HYL':'https://www.aap.com.au/aapreleases/cision20250806ae45395/',
 'DARPA':'https://www.darpa.mil/research/programs/marrs-mechanisms-amplification-fusion-reaction-rates-solids',
 'FASIE':'https://fasie.ru/press/fund/', 'FPG':'https://xn--80afcdbalict6afooklqi5o.xn--p1ai/',
 'FOND':'https://www.fasie.ru/competitions/','POTANIN':'https://fondpotanin.ru/competitions/',
 'MSU':'https://science.msu.ru/','MIPT':'https://mipt.ru/news/','KRAI':'https://sf-kras.ru/','KAZ':'https://www.antat.ru/ru/competitions/',
 'ROS':'https://rosatom.ru/journalist/news/','APPLY':'https://promote.budget.gov.ru/',
 'BORT':'https://www.fasie.ru/press/fund/', 'SB':'https://www.sbras.ru/ru/contest',
 'MEGA':'https://megagrant.ru/','SIRIUS':'https://siriusuniversity.ru/news/',
 'ICCF':'https://iccf-27.org/', 'JAPAN':'https://jcfrs.org/proceedings/',
}.items(): add(sid,loc)
for row in json.load(open('config/lenr/archive-leads.json')):
    add('XLSX',row['url'])
for loc in json.load(open('public-links.json')): add('CURRENT',loc)
for term in ['"cold fusion"','"low energy nuclear reactions"','"lattice confinement fusion"','"solid state fusion"']:
    add('CROSS','https://api.crossref.org/works?'+urlencode({'query.title':term,'filter':'from-pub-date:2025-01-01','rows':60,'select':'title,DOI,author,published,abstract'}))
for host in ('eng8.energy','lenr-news.com','jcfrs.org','iscmns.org','e-catworld.com','www.cleanplanet.co.jp','brillouinenergy.com','www.sfsnmc.org'):
    add('WP','https://'+host+'/wp-json/wp/v2/posts?after=2025-01-01T00:00:00&per_page=50&_fields=date,link,title,excerpt')
def clean(s,n=310):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(str(s or '').split()))[:n]
def survey(pair):
    host,items=pair
    client=network.Client()
    seen=set()
    for sid,loc in items:
        if loc in seen: continue
        seen.add(loc)
        record={'sid':sid}
        index[loc]=record
        try:
            end,_,head,body=client.get(loc)
            mime=head.get('content-type','')
            rows,children,kind=parse.parse(body,end,mime)
            record.update(method=kind,status='READ',count=len(rows))
            if kind=='HTML' and (sid in 'RSF RSF-ALL RU-ARCHIVE RSF-OPEN FUND-RSF CP CP-JP IKAR JCMNS NEWS ENG8 ISCMNS CANR JCF LF ECW BE HYL SFS SSF SEPLM DARPA FASIE FPG FOND POTANIN SB KRAI JAPAN CURRENT XLSX'.split() or sid.startswith('FUND-')):
                soup=BeautifulSoup(body,'html.parser')
                for t in soup.select('nav,script,style,footer,header,noscript,form'):t.decompose()
                links={}
                for a in soup.select('a[href]'):
                    try:u=network.url(urljoin(end,a['href']))
                    except network.FetchError:continue
                    if urlsplit(u).hostname!=urlsplit(end).hostname or '?' in u: continue
                    label=clean(a.get_text(' ',strip=True),170)
                    if len(label)>8 and ('news' in u or 'contest' in u or 'konkurs' in u or sid in ('CP','CP-JP','JCMNS','IKAR','JCF','JAPAN','ENG8','NEWS','SEPLM','HYL')):
                        links[u]=label
                record['links']=links
                text=soup.select_one('.entry-content, .article-content, .article-body, .abstract, article, main') or soup
                record['excerpt']=clean(text.get_text(' ',strip=True),530)
            record['entries']=[]
            for row in rows:
                if not row.get('date') or row['date'][:4] not in ('2025','2026'):continue
                if not (sid in ('WP','JCMNS','JOURNAL','CP','ENG8','IKAR','NEWS','ISCMNS','CANR','JCF','LF','ECW','BE','HYL','SFS','SSF','SEPLM','CURRENT','XLSX','DARPA') or monitor.relevance(row,data)):continue
                try: u=network.url(row.get('url'))
                except network.FetchError:continue
                record['entries'].append([row['date'],u,clean(row['title'],210),clean(row['description'])])
        except Exception as e: record['status']=str(e) if isinstance(e,network.FetchError) else type(e).__name__
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    list(pool.map(survey,sorted(groups.items(),key=lambda p:-len(p[1]))))
Path('bibliography.json').write_text(json.dumps(index,ensure_ascii=False))
print(len(index))
