"""Read-only catalog audit. Produces review evidence; never rewrites editorial data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from html import unescape
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
UA = '387-News-Studio-Audit/1.0 (+https://387.su/studio)'


def fetch(url):
    with urlopen(Request(url, headers={'User-Agent': UA}), timeout=25) as response:
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError('Response too large')
        return response.status, response.url, data


def check(url):
    try:
        status, final, body = fetch(url)
        raw = body.decode('utf-8', errors='replace')
        geo = re.sub(r'<(?:svg|style)\b[^>]*>.*?</(?:svg|style)>', '', raw, flags=re.S | re.I)
        text = re.sub(r'<!--.*?-->', '', raw, flags=re.S)
        text = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', text, flags=re.S | re.I)
        text = re.sub(r'\s+', ' ', unescape(re.sub('<[^>]+>', ' ', text)))
        return {'url': url, 'status': status, 'finalUrl': final,
                'sha256': hashlib.sha256(body).hexdigest(),
                'locationEvidence': re.findall(r'.{0,110}(?:55[.,]\d{3,}|37[.,]\d{3,}).{0,160}', geo)[:60],
                'relatedLinks': sorted(set(unescape(v) for v in re.findall(r'''(?:href|src)=["'](https?://[^"'<> ]+)''', body.decode('utf-8', errors='replace')) if any(w in v.lower() for w in ['maps','booking','calendar','bron','cue.','contact','sundance','goth','mimika','marymoon'])))[:60],
                'evidence': text[:45000]}
    except Exception as exc:
        return {'url': url, 'error': str(exc)}


def audit(data, geocode=False, previous=None):
    studios = data['studios']
    urls = sorted({url for s in studios for url in
        [s.get('officialUrl'), s.get('bookingUrl')] +
        [h.get('url') for h in s['halls']] + [v['url'] for v in s['sources'] if 'yandex' not in v['url']] + [h.get('bookingUrl') for h in s['halls']] +
        [i['url'] for i in s['images'] if i.get('usageBasis') and i.get('permissionStatus') == 'approved'] if url})
    urls = sorted(set(urls + data.get('verificationUrls', [])))
    with ThreadPoolExecutor(max_workers=5) as pool:
        links = list(pool.map(check, urls))
    old = {r['url']: r for r in (previous or {}).get('links', [])}
    for link in links:
        link['changedSincePrevious'] = bool(old.get(link['url'], {}).get('sha256') and
            old[link['url']]['sha256'] != link.get('sha256'))
    for item in links:
        if 'showcaptcha' in item.get('finalUrl', '').lower():
            item['reviewReason'] = 'CAPTCHA: HTTP 200 does not verify destination content'
    today = datetime.now(timezone.utc).date().isoformat()
    report = {'checkedAt': today, 'links': links,
        'reviewRequired': ['Изменения страниц могут означать смену цены, адреса или закрытие; HTTP 200 не подтверждает факты.',
            'Проверить цену для 6 членов семьи + фотографа, разрешения на фото и минимальную аренду вручную.'],
        'seasonalReview': [{'id': s['id'], 'validUntil': s['seasonalDecorValidUntil'],
            'expired': bool(s['seasonalDecorValidUntil'] and s['seasonalDecorValidUntil'] < today)}
            for s in studios if s['seasonalDecor']]}
    if geocode:
        report['geocoding'] = []
        # One request at a time, at most one per second; no autocomplete or tile scraping.
        for s in [dict(id=0, address='метро Владыкино')] + studios:
            query = 'Москва, ' + s['address'].split(', ТЦ')[0].split(' (')[0].replace(', 2 этаж', '')
            query = query.replace(', строение без номера', '').replace('стр. 7–8', 'стр. 7')
            for short,long in [('ул.', 'улица'),('ш.', 'шоссе'),('просп.', 'проспект'),('к.', 'корпус'),('стр.', 'строение')]:query=query.replace(short,long)
            url = 'https://nominatim.openstreetmap.org/search?' + urlencode(dict(q=query, format='jsonv2', limit=3, addressdetails=1))
            result = check(url)
            if 'error' not in result:
                try:
                    # JSON survives text extraction unchanged.
                    result['candidates'] = json.loads(result.pop('evidence'))
                except Exception as exc: result['parseError'] = str(exc)
            if not result.get('candidates') and 'error' not in result and s['id']:
                time.sleep(1.1)
                parts=query.split(', ')
                simple=', '.join(parts[:3])
                number=parts[2].split()[0] if len(parts)>2 else ''
                if number:
                    url='https://nominatim.openstreetmap.org/search?'+urlencode(dict(city='Москва',street=number+' '+parts[1],format='jsonv2',limit=3,addressdetails=1))
                    try:
                        _,_,body=fetch(url);result['candidates']=json.loads(body);result['fallbackUrl']=url
                    except Exception as exc:result['fallbackError']=str(exc)
            report['geocoding'].append({'id': s['id'], 'query': query, **result})
            time.sleep(1.1)
    return report


def verify_public(base='https://387.su'):
    if not base.startswith('https://'):
        raise ValueError('Public verification requires HTTPS')
    data = json.loads((ROOT/'studio/studios.json').read_text())
    active = [s for s in data['studios'] if s['status']=='active']
    def page(path):
        status, final, body = fetch(base.rstrip('/')+path)
        if status != 200 or 'showcaptcha' in final:
            raise RuntimeError('Public page unavailable: '+path)
        return body.decode('utf-8')
    catalog = page('/studio')
    for studio in active:
        if f'id="{studio["slug"]}"' not in catalog:
            raise RuntimeError('Public studio card missing: '+studio['slug'])
    if '<link rel="canonical" href="https://387.su/studio">' not in catalog:
        raise RuntimeError('Public canonical missing')
    embedded = re.search(r'<script type="application/json" id="studio-data">(.*?)</script>', catalog, re.S)
    payload = json.loads(embedded[1]) if embedded else {}
    if payload.get('studios') != active or payload.get('origin') != data['origin']:
        raise RuntimeError('Public catalog differs from reviewed data')
    if 'href="/studio/"' not in page('/'):
        raise RuntimeError('Public homepage navigation missing')
    if '<h1' not in page('/archive/') or 'https://387.su/studio</loc>' not in page('/sitemap.xml'):
        raise RuntimeError('Public archive/sitemap unavailable')
    for name in ['studio.css','studio.js']:
        if page('/assets/'+name) != (ROOT/'assets'/name).read_text():
            raise RuntimeError('Public catalog asset differs: '+name)
    return {'https':'verified','studios':len(active),'halls':sum(len(s['halls']) for s in active),
        'coordinates':sum(s['latitude'] is not None and bool(s['coordinateVerification']) for s in active),
        'homepageNavigation':'verified','archive':'available','catalogAssets':'verified',
        'url':base.rstrip('/')+'/studio'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=Path('/tmp/studio-audit.json'))
    p.add_argument('--previous', type=Path)
    p.add_argument('--geocode', action='store_true')
    p.add_argument('--verify-public', action='store_true')
    args = p.parse_args()
    data = json.loads((ROOT/'studio/studios.json').read_text())
    baseline = args.previous or ROOT/'docs/studio/audit-baseline.json'
    report = verify_public() if args.verify_public else audit(data, args.geocode, json.loads(baseline.read_text()) if baseline.is_file() else None)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    if args.verify_public:
        print(json.dumps(report, ensure_ascii=False))
        return
    print(f"Audited {len(report['links'])} URLs; {sum('error' in r for r in report['links'])} need review. Data unchanged.")


if __name__ == '__main__': main()
