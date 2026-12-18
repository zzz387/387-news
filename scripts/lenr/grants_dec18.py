from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from pathlib import Path
import json,re,subprocess
from urllib.parse import urlsplit
from . import network
network.MIME+=('application/pdf',)
data=json.load(open('config/lenr/registry.json'))
def clean(s):return re.sub(r'\S+@\S+|https?://\S+|[\w/+=-]{52,}', '', ' '.join(s.split()))[:460]
def verify(p):
    number=p['publication_number']
    if number.startswith('US'):
        roots=['https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/'+re.sub(r'\D','',number),'https://www.uspto.gov/patents']
    elif number.startswith('WO'):
        roots=['https://patentscope.wipo.int/search/en/detail.jsf?docId='+number[:-2]]
    else: roots=[]
    roots.append(p['url'])
    client=network.Client()
    results=[]
    for u in roots:
        try:
            end,code,head,body=client.get(u)
            if 'pdf' in head.get('content-type','') and body.startswith(b'%PDF'):
                page=subprocess.run(['pdftotext','-f','1','-l','1','-','-'],input=body,capture_output=True,timeout=10).stdout.decode(errors='replace')
                if re.sub(r'\D','',number) not in re.sub(r'\D','',page[:1600]):raise ValueError('PATENT_NUMBER_NOT_FOUND')
                root=page.upper().split('ABSTRACT',1)[0]
                results.append(dict(url=end,status=code,verified=True,header=clean(root)))
                break
            soup=BeautifulSoup(body,'html.parser')
            meta={t.get('scheme') or t.get('name'):t.get('content') for t in soup.select('meta[content]')}
            title=soup.title.get_text() if soup.title else ''
            if number in title.replace(' ','') or number in str(meta.get('publicationNumber','')):
                results.append(dict(url=end,status=code,verified=True,title=clean(title)))
                break
            results.append(dict(url=end,status='UNCONFIRMED'))
        except Exception as exc:
            results.append(dict(url=u,status=str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__))
    return number,results
candidates=[p for p in data['patents'] if p['publication_date'][:4] in ('2025','2026')]
with ThreadPoolExecutor(max_workers=2) as pool:
    results=dict(pool.map(verify,candidates))
p=Path('grants-dec18.json')
data=json.loads(p.read_text())
data['patent_verification']=results
p.write_text(json.dumps(data,ensure_ascii=False,indent=2))

