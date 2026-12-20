from pathlib import Path
import json
from scripts.lenr import network,parse
p=Path('endpoint-proof.json')
value=json.loads(p.read_text())
url='https://www.nature.com/articles/s41467-026-74421-1'
try:
 end,status,h,b=network.Client().get(url)
 rows,_,_=parse.parse(b,end,h.get('content-type',''))
 value['NC_issuer']=dict(url=end,status=status,records=rows[:2])
except Exception as exc:
 value['NC_issuer']=dict(url=url,error=str(exc) if isinstance(exc,network.FetchError) else type(exc).__name__)
p.write_text(json.dumps(value,ensure_ascii=False,indent=2))
