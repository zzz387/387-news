"""Verify bibliographic dates, identifiers and public research authors."""
import concurrent.futures, json,re,time
from pathlib import Path
from bs4 import BeautifulSoup
from . import network
b=json.load(open('bibliography.json'))
def safe(s,n=190):
    return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}','', ' '.join(s.split()))[:n]
def survey(task):
    client=network.Client()
    if task=='rscf':
        rs=[(u,r) for u,r in b.items() if isinstance(r,dict) and 'title' in r]
        for i in [0,2,4,5,6,7,9,45,48,52,54,57,60,78,87,92,96,101,110,111,113,115,117,121,125,133,135,138,139,142]:
            u,r=rs[i]
            try:
                end,_,_,body=client.get(u)
                soup=BeautifulSoup(body,'html.parser')
                paragraphs=[safe(a.get_text(' ',strip=True),370) for a in soup.select('p,li') if re.search(r'до \d|заявк|заявок|проектов|софинанс|научных организаций|некоммерческ|представля|коллектив|финансировани|победител',a.get_text(),re.I)]
                r['facts']=list(dict.fromkeys([s for s in paragraphs if len(s)>68]))[:8]
            except Exception:continue
    elif task=='russian':
        u='https://www.rscf.ru/contests/'
        end,_,_,body=client.get(u)
        soup=BeautifulSoup(body,'html.parser')
        for x in soup.select('nav,script,style,footer,header,noscript,form'):x.decompose()
        b['rscf_active']={'titles':[safe(a.get_text(' ',strip=True),180) for a in soup.select('div,li') if 45<len(a.get_text(strip=True))<190 and re.search(r'2027|заявки принимаются|подача заявок',a.get_text(),re.I)][:12]}
    elif task=='arxiv':
        end,_,_,body=client.get('https://arxiv.org/abs/2504.20057')
        soup=BeautifulSoup(body,'html.parser')
        b['arxivCheck']={'title':safe(soup.select_one('h1').get_text()),'date':safe(soup.select_one('.dateline').get_text()),'authors':safe(soup.select_one('.authors').get_text())}
    else:
        for i,k in enumerate(b['literature:OA']['publications']):
            loc,kind,venue=b['oa_identified'][k]
            if not loc.startswith('https://doi.org/'):continue
            doi=loc[16:]
            dc=doi.startswith(('10.5281','10.17605','10.7910','10.48550','10.13140','10.31224'))
            if dc!=(task=='dc'):continue
            u=('https://api.datacite.org/dois/' if dc else 'https://api.crossref.org/works/')+doi
            try:
                _,_,_,body=client.get(u)
                obj=json.loads(body)
                if dc:
                    r=obj['data']['attributes']
                    d=[e['date'] for e in r.get('dates') or [] if e.get('dateType')=='Issued']
                    authors=[safe(a.get('name') or '') for a in (r['creators'] or [])[:12]]
                    title=r['titles'][0]['title']
                    orig=r['url']
                else:
                    r=obj['message']
                    d=[r[t]['date-parts'][0] for t in ('published-online','published','issued') if r.get(t)]
                    authors=[safe(a.get('given','')+' '+a.get('family','')) for a in (r.get('author') or [])[:12]]
                    title=r['title'][0]
                    orig=(r.get('resource',{}).get('primary',{}) or {}).get('URL')
                info={'title':safe(BeautifulSoup(title,'html.parser').get_text(),280),'authors':authors,'dates':d}
                if orig and '?' not in orig and orig.startswith('https://'):
                    info['primary']=network.url(orig)
                b['identifier:'+doi]=info
            except Exception as e:
                b['identifier:'+doi]={'error':str(e) if isinstance(e,network.FetchError) else type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    jobs=[pool.submit(survey,task) for task in ('crossref','dc','rscf','arxiv')]
    for j in jobs:
        if j.exception():print(type(j.exception()).__name__)
try:survey('russian')
except Exception:pass
Path('bibliography.json').write_text(json.dumps(b,ensure_ascii=False))
