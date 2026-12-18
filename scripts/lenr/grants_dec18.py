from pathlib import Path
from unittest.mock import patch
import json
from scripts.lenr import monitor
with patch.object(monitor,'source_rows',return_value=[r for r in monitor.source_rows(monitor.registry()) if r['source_id']=='RSF']):
    result=monitor.collect(Path('rscf-verification.json'),maximum_seconds=100)
p=Path('grants-dec18.json')
data=json.loads(p.read_text())
data['rscf_monitor']=result
p.write_text(json.dumps(data,ensure_ascii=False,indent=2))
