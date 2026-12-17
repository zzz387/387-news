"""Follow-up checks on funding calls, ambiguous identifiers and primary pages."""
import concurrent.futures, json,re,time
from pathlib import Path
from bs4 import BeautifulSoup
from urllib.parse import urljoin,urlsplit
from . import network
b=json.load(open('bibliography.json'))
def safe(s,n=190):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(s.split()))[:n]
def survey(links):
    c=network.Client()
    for u in links:
        result={}
        try:
            for a in range(2):
                try:
                    end,code,headers,body=c.get(u)
                    break
                except network.FetchError as e:
                    if str(e)!='CRAWL_DELAY' or a:raise
                    host=urlsplit(u)
                    rule=c.robots.get(host.scheme+'://'+host.netloc)
                    if not rule:raise
                    wait=rule.crawl_delay('387NewsLENR') or rule.crawl_delay('*') or 0
                    if not 0<wait<=50:raise
                    time.sleep(wait+1)
            result['status']=code
            if 'api.openalex.org/' in end:
                obj=json.loads(body)
                for x in obj.get('results',[]):
                    k=x.get('id')
                    if k not in b['literature:OA']['publications']:continue
                    landing=x.get('primary_location') or {}
                    loc=x.get('doi') or landing.get('landing_page_url')
                    if loc:
                        try:loc=network.url(loc)
                        except network.FetchError:continue
                        b.setdefault('oa_identified',{})[k]=[loc,x.get('type'),safe((landing.get('source') or {}).get('display_name') or '')]
                continue
            if 'json' in headers['content-type'] and 'ecat' in u:
                result['news']=[[x['date'],network.url(x['link']),safe(x['title']['rendered']),safe(BeautifulSoup(x['excerpt']['rendered'],'html.parser').get_text(' ',strip=True),340)] for x in json.loads(body)]
                continue
            soup=BeautifulSoup(body,'html.parser')
            for n in soup.select('nav,script,style,footer,header,noscript,form'):n.decompose()
            result['text']=safe(soup.get_text(' ',strip=True),430)
            result['links']={}
            for link in soup.select('a[href]'):
                try:loc=network.url(urljoin(end,link['href']))
                except network.FetchError:continue
                if '?' in loc and not re.fullmatch(r'p=\d+',urlsplit(loc).query):continue
                name=safe(link.get_text(' ',strip=True),140)
                if re.search('заяв|202[56]|грант|конкурс|поддержк|challenge|iccf|funding|read more|202[56]|государственн|инвестици|программ|исследовани|научно-техн|проект|ваканс|финансирован',name+' '+loc,re.I):
                    result['links'][loc]=name
            result['facts']=list(dict.fromkeys(t for x in soup.select('p,li,tr,article') if re.search('202[56]|грант|конкурс|прием|приём|предложени|отбор|прототип|софинанс|energy|award',t:=safe(x.get_text(' ',strip=True),260),re.I) and len(t)>60))[:14]
        except Exception as e:
            result['status']=str(e) if isinstance(e,network.FetchError) else type(e).__name__
        b['extra:'+u]=result
channels=[['https://lenr-canr.org/wordpress/?p='+p for p in ['3394','3468','3493']],['https://brillouinenergy.com/news'],['https://anthropoceneinstitute.com/solid-state-fusion/'],['https://rscf.ru/contests/','https://rscf.ru/contests/?status=acceptance'],['https://nti.fund/'],['https://fpi.gov.ru/'],['https://moscowinnovation.ru/'],['https://www.mos.ru/dpir/'],['https://www.rvc.ru/'],['https://www.fondpotanin.ru/competitions/'],['https://www.technopark.org/'],['https://frprf.ru/'],['https://solidstatefusion.org/grants/'],['https://ecatworld.com/wp-json/wp/v2/posts?after=2025-01-01T00:00:00&per_page=50&_fields=date,link,title,excerpt'],[b['cp_full']['rows'][i][0] for i in [6,12]],['https://forbesjapan.com/articles/detail/90998'],['https://swissnex.org/japan/event/swiss-japan-energy-days-2025/'],['https://events.fusionxinvest.com/apac25/8438778'],['https://www.darpa.mil/research/programs/marrs-mechanisms-amplification-fusion-reaction-rates-solids']]
from . import backfill,monitor
oa=next(s for s in monitor.registry()['sources'] if s['source_id']=='OA')
channels.append([loc for year in (2025,2026) for loc in backfill.historical_endpoints(oa,backfill.date(year,1,1),min(backfill.date(year,12,31),backfill.date.today()))])
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    list(pool.map(survey,channels))
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
