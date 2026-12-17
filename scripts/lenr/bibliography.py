"""Read dated competition announcements; honor publisher-specific inter-request delays."""
from pathlib import Path
import concurrent.futures,json,re,time
from bs4 import BeautifulSoup
from urllib.parse import urlsplit,urljoin
from . import network
b=json.load(open('bibliography.json'))
groups={}
for k,v in b.items():
    if k.startswith('direct:') and v.get('status')=='CRAWL_DELAY':
        groups.setdefault(urlsplit(k[7:]).hostname,[]).append(k[7:])
groups['basis-foundation.ru']=['https://basis-foundation.ru/'+p for p in ['news/','news/contests','news/itogi','general-competitions/theorphysics/research-grants/']]
groups['www.rscf.ru']=['https://www.rscf.ru/contests/']
def safe(s,n=240):return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(s.split()))[:n]
def survey(host):
    c=network.Client()
    queue=groups[host]
    for u in queue:
        try:
            for a in range(2):
                try:
                    end,code,head,body=c.get(u)
                    break
                except network.FetchError as exc:
                    if str(exc)!='CRAWL_DELAY' or a:raise
                    rule=c.robots.get('https://'+host)
                    delay=rule.crawl_delay('387NewsLENR') or rule.crawl_delay('*') or 0
                    if not 0<delay<=60:raise
                    time.sleep(delay+1)
            doc=BeautifulSoup(body,'html.parser')
            result={'status':code,'title':safe(doc.title.get_text()) if doc.title else ''}
            if host.endswith('.ru'):
                for el in doc.select('script,style,footer,header,nav,form,noscript'):el.decompose()
                result['links']={}
                for a in doc.select('a[href]'):
                    try:loc=network.url(urljoin(end,a['href']))
                    except network.FetchError:continue
                    if '?' in loc or urlsplit(loc).hostname!=host:continue
                    text=safe(a.get_text(' ',strip=True),170)
                    if re.search('физик|грант|конкурс|202[56]',text,re.I) and '/news/' in loc:
                        result['links'][loc]=text
                        if 'физик' in text.lower() and loc not in queue and len(queue)<18:queue.append(loc)
                snippets=[]
                for x in doc.select('h1,h2,h3,p,li,div,td'):
                    txt=safe(x.get_text(' ',strip=True),650)
                    if not 10<len(txt)<600:continue
                    if re.search('202[567]|тыс. руб|заяв|софинанс|научн[а-я]+ организац',txt,re.I):
                        snippets.append(txt[:310])
                result['facts']=list(dict.fromkeys(snippets))[:28]
            b['direct:'+u]=result
        except Exception as e:
            b['direct:'+u]={'status':str(e) if isinstance(e,network.FetchError) else type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(5) as pool:list(pool.map(survey,groups.keys()))
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
