"""Second pass over dated public notices, journal metadata and corporate announcements."""
import json,re,concurrent.futures,collections,time
from pathlib import Path
from urllib.parse import urlsplit,urljoin,urlencode
from bs4 import BeautifulSoup
from . import network,monitor,parse
from .backfill import initial_sources
index=json.load(open('bibliography.json'))
def clean(s,n=500):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(str(s or '').split()))[:n]
def survey(task):
    client=network.Client()
    def get(loc):
        end,status,h,b=client.get(loc)
        return BeautifulSoup(b,'html.parser')
    if task=='rscf':
        base='https://rscf.ru/news/found/'
        listing={}
        for page in range(1,83):
            soup=get(base+'?PAGEN_2='+str(page))
            count=len(listing)
            for a in soup.select('a[href]'):
                u=urljoin(base,a['href'])
                if u.startswith(base) and len(u)>len(base)+8 and '?' not in u:
                    label=clean(a.get_text(' ',strip=True),190)
                    if len(label)>len(listing.get(u,'')):listing[u]=label
            if re.search(r'\b2024\b',clean(soup.get_text(' ',strip=True),50000)[-840:]):break
            if len(listing)==count:break
        index['rscf_pages']={'links':listing,'next':[a['href'] for a in soup.select('a[href]') if 'PAGEN' in a['href']][:5]}
        for u,t in listing.items():
            if not re.search(r'объяв|материал|прием заявок|прикладн|фундаментальн|групп|молодых ученых|прибора|приборо|энергетик|поисков|гранты памяти',t,re.I):continue
            if re.search(r'медиц|сельск|агро|телеканал|школ|здраво|фарма|климат|популяриз|съем|доклад|биолог|животновод|аграр|растен|генетик',t,re.I):continue
            try:
                doc=get(u)
                for element in doc.select('header,footer,nav,script,style,form'):element.decompose()
                text=clean(doc.get_text(' ',strip=True),22000)
                day=re.search(r'\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+202[56]|\d{2}\.\d{2}\.202[56]',text)
                start=max(0,text.rfind(t)-65) if text.rfind(t)>0 else day.start() if day else 0
                index[u]={'sid':'RSF','title':t,'excerpt':text[start:start+480],'terms':[clean(x,180) for x in re.findall(r'[^.!?]{0,90}(?:млн|миллион|заявк|представлен|денежн|рублей|софинанс|некоммерческ|предоставля)[^.!?]{1,90}',text[start:])[:6]]}
            except Exception:continue
    elif task=='contests':
        u='https://www.rscf.ru/contests/'
        soup=get(u)
        index['rsf_structure']=[clean(str(a.parent)[:280]) for a in soup.find_all(string=re.compile('заявок|млн|Подача'))][:4]
        index['competitions']={'rows':[[clean(row.get_text(' ',strip=True),420),[a['href'] for a in row.select('a[href]') if '.pdf' in a['href'] and '?' not in a['href']][:2]] for row in soup.select('tr') if re.search('202[56]',row.get_text())],'head':clean(soup.get_text(' ',strip=True),3500)}
    elif task=='verify':
        from concurrent.futures import ThreadPoolExecutor
        from collections import defaultdict
        hosts=defaultdict(set)
        for link,t in index['cp_full']['rows']:
            hosts[urlsplit(link).hostname].add(link)
        for r in list(index.values()):
            if r.get('sid') in ('WP','JOURNAL','CROSS','XLSX'):
                for _,link,_,_ in r.get('entries',[]):
                    hosts[urlsplit(link).hostname].add(link)
        def check(urls):
            c=network.Client()
            for u in sorted(urls):
                try:
                    final,status,meta,body=c.get(u)
                    index['link:'+u]=dict(status=status)
                except Exception as exc:
                    index['link:'+u]=dict(status=str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__)
        network.MIME+=('application/pdf',)
        with ThreadPoolExecutor(4) as pool:list(pool.map(check,hosts.values()))
    elif task=='cp':
        u='https://www.cleanplanet.co.jp/en/news/'
        soup=get(u)
        index['cp_full']={'rows':[[a['href'],clean(a.get_text(' ',strip=True),360)] for a in soup.select('a[href]') if re.search(r'202[56]',a.get_text()) and '?' not in a['href'] and a['href'].startswith('https://')]}
    elif task=='science':
        for u,r in list(index.items()):
            if r.get('sid')!='JOURNAL':continue
            final,status,h,body=client.get(u)
            for paper in json.loads(body)['message']['items']:
                index[paper['DOI']]={'authors':[clean(a.get('given','')+' '+a.get('family',''),70) for a in paper.get('author',[])][:12],'abstract':clean(parse.plain(paper.get('abstract','')),650)}
    elif task=='news':
        for u,r in list(index.items()):
            if r.get('sid')!='WP' or 'lenr-news.com' not in u:continue
            for d,link,t,e in r.get('entries',[]):
                try:
                    soup=get(link)
                    main=soup.select_one('.entry-content,article,main') or soup
                    index[link]={'sid':'NEWS','headings':[clean(a.get_text(' ',strip=True),115) for a in main.select('h2,h3,h4,strong,a') if len(clean(a.get_text(' ',strip=True)))>28][:7]}
                except Exception:continue
    elif task=='reserved':
        for r in monitor.registry()['reference_hosts']:
            sid='RESERVE:'+r['host_group']
            index[sid]={'status':'REFERENCE_ONLY','links_in_registry':r['link_count']}
    elif task=='other':
        prior=json.load(open('public-links.json'))
        for u in prior+['https://www.aap.com.au/aapreleases/cision20250806ae45395/','https://solidstatefusion.org/grants/']:
            try:
                soup=get(u)
                main=soup.select_one('.entry-content,article,main') or soup
                index['notice:'+u]={'paragraphs':[clean(a.get_text(' ',strip=True),240) for a in main.select('p') if len(a.get_text())>80][:4]}
            except Exception:continue
with concurrent.futures.ThreadPoolExecutor(5) as pool:
    jobs=[pool.submit(survey,task) for task in ('rscf','contests','verify')]
    for job in jobs:
        if job.exception():print(type(job.exception()).__name__)
Path('bibliography.json').write_text(json.dumps(index,ensure_ascii=False))
print(len(index))
