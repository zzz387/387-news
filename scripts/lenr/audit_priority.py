from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from scripts.lenr import monitor
import hashlib,json
data=monitor.registry()
extra=[dict(source_id='FUND-BASIS',name='Фонд «Базис»',url='https://basis-foundation.ru/',
            funding_endpoint='https://basis-foundation.ru/news/contests',stage='QUALIFY',priority='P1',funding_channel=True)]
rows=[r for r in monitor.source_rows(data)+extra
      if r.get('stage') in monitor.DUE and (r.get('priority')=='P1' or r.get('funding_channel') or 'CleanHME' in r['name'])]
Path('priority-proof').mkdir(exist_ok=True)
groups=[[] for _ in range(4)]
for row in rows:
    host=monitor.directory.host(row.get('url'))
    groups[int(hashlib.sha256(host.encode()).hexdigest()[:8],16)%len(groups)].append(row)
with patch.object(monitor,'source_rows',return_value=rows):
    # Separate processes keep the monitor's source filtering local to each group.
    import subprocess,sys
    def run(group):
        path=Path(f'priority-proof/group-{group}.json')
        seed={'sources':{},'items':{},'channels':{},'cycles':[]}
        monitor.atomic(path,seed)
        code="""import json,sys
from pathlib import Path
from unittest.mock import patch
from scripts.lenr import monitor
rows=json.loads(sys.argv[2])
with patch.object(monitor,'source_rows',return_value=rows):
    monitor.collect(Path(sys.argv[1]),maximum_seconds=680,candidate_limit=len(rows),retry_limit=0)
"""
        subprocess.run([sys.executable,'-c',code,str(path),json.dumps(groups[group])],check=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run,range(4)))

