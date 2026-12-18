"""Audit disjoint public source groups without running newspaper preparation."""
from pathlib import Path
from unittest.mock import patch
import hashlib,json,sys
from urllib.parse import urlsplit
from scripts.lenr import monitor, sources

index=int(sys.argv[1])
registry=monitor.registry()
all_rows=monitor.source_rows(registry)
# The seed contains public IDs only. Sites with manual/reference/out-of-scope
# policies remain in the coverage report under their existing stage.
active=set(json.loads(Path('audit-active-ids.json').read_text()))
def bucket(row):
    # Group subdomains of one host together for one shared rate limiter.
    host=sources.host(row.get('url')) or row['source_id']
    parts=host.split('.')
    domain='.'.join(parts[-3:] if len(parts)>2 and parts[-2] in ('co','org','ac','gov','edu') else parts[-2:])
    return int(hashlib.sha256(domain.encode()).hexdigest()[:8],16)%6
rows=[row for row in all_rows if row['source_id'] not in active and row['stage'] in monitor.DUE and bucket(row)==index]
print(json.dumps(dict(group=index,assigned=len(rows))), flush=True)
with patch.object(monitor,'source_rows',return_value=rows):
    monitor.collect(Path(f'audit-{index}.json'),maximum_seconds=1430,candidate_limit=len(rows),retry_limit=0)

