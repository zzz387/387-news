"""Read verified Pages deployment timestamps for the daily public report."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess

from scripts.lenr.monitor import atomic
from scripts.project_status import MOSCOW


def api(endpoint):
    return json.loads(subprocess.run(['gh','api',endpoint],check=True,capture_output=True,timeout=18).stdout)


def home_day(sha):
    if not re.fullmatch(r'[a-f0-9]{40}',sha):
        return None
    result = subprocess.run(['git','show',sha+':index.html'],capture_output=True,text=True,timeout=5)
    issue = re.search(r'data-issue-date="(\d{4}-\d{2}-\d{2})"',result.stdout)
    return issue[1] if issue else None


def confirmation(repo, deployment):
    try:
        statuses = api(f'repos/{repo}/deployments/{deployment["id"]}/statuses')
    except (subprocess.SubprocessError,ValueError):
        return None
    public = [record['created_at'] for record in statuses if record.get('state')=='success'
              and record.get('environment_url','').startswith('https://387.su')]
    return min(public,default=None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('repository')
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    deployments = api(f'repos/{args.repository}/deployments?environment=github-pages&per_page=100')
    if not deployments:
        atomic(args.output,{})
        return
    earliest = min(record['created_at'] for record in deployments)
    cache = {}
    grouped = defaultdict(list)
    for record in sorted(deployments,key=lambda rec:rec['created_at']):
        sha = record.get('sha','')
        if sha not in cache:
            cache[sha] = home_day(sha)
        day = cache[sha]
        if day and datetime.fromisoformat(earliest) < datetime.fromisoformat(day+'T06:00:00').replace(tzinfo=MOSCOW):
            grouped[day].append(record)
    targets = [(day,record) for day,rows in sorted(grouped.items(),reverse=True)[:10] for record in rows[:3]]
    found = defaultdict(list)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(lambda target: confirmation(args.repository,target[1]),targets)
        for (day,_),stamp in zip(targets,results):
            if stamp:
                found[day].append(stamp)
    atomic(args.output,{day:min(stamps) for day,stamps in found.items()})
    print('Confirmed issue timings',len(found))


if __name__=='__main__':
    main()
