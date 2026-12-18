from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from pathlib import Path
import json,re
from . import network
p=Path('grants-dec18.json')
data=json.loads(p.read_text())
registry=json.load(open('config/lenr/registry.json'))
def clean(s,n=500):return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}', '', ' '.join(s.split()))[:n]
network.MIME+=('application/pdf',)
def checker(group):
    c=network.Client()
    out={}
    for candidate in group:
        n=candidate['publication_number']
        u=candidate['url']
        try:
            loc,_,_,body=c.get(u)
            doc=BeautifulSoup(body,'html.parser')
            abstract=doc.select_one('section[itemprop=abstract]') or doc.select_one('div.abstract')
            known={q.get('scheme'):q.get('content') for q in doc.select('meta[scheme][content]')}
            a=doc.select_one('time[itemprop=publicationDate]')
            exact_date=(a.get('datetime') or a.get_text(strip=True)) if a else known.get('publicationDate')
            pub=doc.select_one('span[itemprop=publicationNumber]')
            if (pub and n!=pub.get_text(strip=True).replace(' ','')) or not doc.title or n not in doc.title.get_text():
                out[n]={'status':'PATENT_NUMBER_NOT_FOUND'}
                continue
            link=next((x.get('href') for x in doc.select('a[href]') if 'patentimages.storage.googleapis.com/' in x['href'] and x['href'].endswith('.pdf')),None)
            ok=False
            if link:
                try:
                    final,code,head,pdf=c.get(link)
                    ok=code==200 and pdf.startswith(b'%PDF')
                except Exception:pass
            out[n]=dict(status='READ', publication_date=exact_date, url=loc, pdf=link if ok else None,
                        title=clean(doc.title.get_text()),abstract=clean(abstract.get_text(' ',strip=True),840) if abstract else '')
        except Exception as exc:
            out[n]={'status':str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__}
    return out
candidates=[r for r in registry['patents'] if r['publication_date'][:4] in ('2025','2026')]
# One client limits access to the shared patent origin.
data['patent_abstracts']=checker(candidates)
p.write_text(json.dumps(data,ensure_ascii=False,indent=2))

