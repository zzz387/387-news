"""Bounded public HTTPS access, with DNS pinning and per-origin robots rules."""
import http.client
import ipaddress
import socket
import ssl
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from . import retry

AGENT = '387NewsLENR/1.0 (+https://387.su/lenr/)'
REDIRECT_TTL = 5400
MIME = ('text/html', 'application/xhtml+xml', 'application/rss+xml', 'application/atom+xml',
        'application/xml', 'text/xml', 'application/json', 'text/plain')


ACCESS_ERRORS = {'ROBOTS_UNVERIFIED','ROBOTS_DENIED','HTTP_401','HTTP_403','HTTP_405',
                 'DNS_ERROR','TIMEOUT','TLS_ERROR','CRAWL_DELAY','REDIRECT_LIMIT','UNSAFE_URL',
                 'UNSUPPORTED_MIME','HTTP_429','HTTP_404','HTTP_410','RESPONSE_TOO_LARGE'}


class FetchError(Exception):
    pass


def url(value, *, allow_http=False):
    try:
        p = urlsplit(value)
        host = (p.hostname or '').encode('idna').decode()
        port = 80 if p.scheme=='http' else 443
        if (p.scheme not in (('https','http') if allow_http else ('https',)) or not host or '.' not in host or p.username or p.password
                or p.port not in (port, None) or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value):
            raise ValueError
        pairs = parse_qsl(p.query, keep_blank_values=True, max_num_fields=100)
        if any(k.lower() in {'token','access_token','key','api_key','apikey','signature','password','auth','sig'}
               or k.lower().startswith(('x-amz-', 'x-goog-', 'secret_')) for k, _ in pairs):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
        query = urlencode([(k,v) for k,v in pairs if not k.lower().startswith('utm_') and k.lower() not in ('fbclid','gclid')])
        return urlunsplit((p.scheme,host,quote(p.path or '/', safe="/%:@!$&'()*+,;=-._~"),query,''))
    except (ValueError,TypeError,AttributeError,UnicodeError):
        raise FetchError('UNSAFE_URL') from None


def accept_headers(target):
    host = urlsplit(target)
    if host.hostname in ('www.osti.gov','osti.gov') and host.path.startswith('/api/v1/records'):
        return {'Accept':'application/json'}
    return {}


def public_sitemaps(rules, origin):
    maps = []
    for link in (rules.site_maps() or [])[:8]:
        try:
            target = url(link)
        except FetchError:
            continue
        if urlsplit(target).netloc==urlsplit(origin).netloc:
            maps.append(target)
    return maps


class Client:
    def __init__(self, *, allow_pdf=False, max_crawl_wait=8, timeout=10, attempts=2):
        self.allow_pdf = allow_pdf
        self.timeout = timeout
        self.attempts = attempts
        self.max_crawl_wait = max_crawl_wait
        self.robots = {}
        self.robots_checked = {}
        self.last = {}
        self.requests = 0
        self.cooldowns = {}
        self.cooldown_codes = {}
        self.observed_redirects = {}

    def request(self, target, headers):
        for attempt in range(self.attempts):
            try:
                status, meta, body = self._request(target, headers)
            except (TimeoutError, ConnectionError, socket.gaierror, http.client.RemoteDisconnected):
                if attempt+1==self.attempts:
                    raise
                time.sleep(retry.delay(attempt))
                continue
            if status not in retry.TRANSIENT:
                return status,meta,body
            wait=retry.delay(attempt,retry.retry_after(meta.get('retry-after','')))
            if status==429 or wait>8:
                host=urlsplit(target).hostname.removeprefix('www.')
                self.cooldowns[host] = time.monotonic()+max(wait,60 if status==429 else 1)
                self.cooldown_codes[host]='HTTP_'+str(status)
                return status,meta,body
            if attempt+1==self.attempts:
                return status,meta,body
            time.sleep(wait)

    def _request(self, target, headers):
        p = urlsplit(target)
        port = 443 if p.scheme=='https' else 80
        infos = socket.getaddrinfo(p.hostname,port,type=socket.SOCK_STREAM)
        addresses = [entry[4][0] for entry in infos]
        if not addresses or any(not ipaddress.ip_address(a).is_global or ipaddress.ip_address(a).is_multicast for a in addresses):
            raise FetchError('NON_PUBLIC_ADDRESS')
        origin = p.scheme+'://'+p.netloc
        host = p.hostname.removeprefix('www.')
        if self.cooldowns.get(host,0) > time.monotonic():
            raise FetchError(self.cooldown_codes.get(host,'HTTP_429'))
        delay = self.robots.get(origin)
        gap = max(1, delay.crawl_delay('387NewsLENR') or delay.crawl_delay('*') or 0) if delay else 1
        previous = self.last.get(host)
        wait = gap - (time.monotonic() - previous) if previous is not None else 0
        if wait > self.max_crawl_wait:
            self.cooldowns[host] = time.monotonic()+wait
            self.cooldown_codes[host] = 'CRAWL_DELAY'
            raise FetchError('CRAWL_DELAY')
        if wait > 0:
            time.sleep(wait)
        self.last[host] = time.monotonic()
        self.requests += 1
        def connect(_address, timeout, source_address):
            # All fallbacks use only the already verified DNS answers.
            last = None
            for address in dict.fromkeys(addresses[:3]):
                try:
                    return socket.create_connection((address,port),min(timeout,4),source_address)
                except OSError as exc:
                    last = exc
            raise last
        transport = http.client.HTTPSConnection if port==443 else http.client.HTTPConnection
        connection = transport(p.hostname,timeout=self.timeout)
        connection._create_connection = connect
        try:
            connection.request('GET',p.path+('?' + p.query if p.query else ''),headers={'User-Agent':AGENT,**headers})
            response = connection.getresponse()
            meta = {k.lower():v for k,v in response.getheaders()}
            body = b''
            if response.status == 200:
                mime = meta.get('content-type','').split(';')[0].lower()
                if mime not in MIME and not mime.endswith(('+json','+xml')) and not (self.allow_pdf and mime=='application/pdf'):
                    raise FetchError('UNSUPPORTED_MIME')
                body = response.read(5_000_001)
                if len(body)>5_000_000:
                    raise FetchError('RESPONSE_TOO_LARGE')
            return response.status,meta,body
        except ssl.SSLError:
            raise FetchError('TLS_ERROR') from None
        finally:
            connection.close()

    def load_robots(self, origin):
        endpoint = origin+'/robots.txt'
        host = urlsplit(origin).hostname.removeprefix('www.')
        visited = set()
        for _ in range(5):
            if endpoint in visited:
                raise FetchError('ROBOTS_REDIRECT_LOOP')
            visited.add(endpoint)
            status, headers, body = self.request(endpoint,{})
            if status == 429:
                self.rate_limited(endpoint, headers)
            if status in (301,302,307,308):
                redirected = url(urljoin(endpoint,headers.get('location','')),
                                 allow_http=endpoint.startswith('http://'))
                target = urlsplit(redirected)
                if target.path!='/robots.txt' or target.hostname.removeprefix('www.')!=host:
                    raise FetchError('ROBOTS_UNVERIFIED_HTTP_'+str(status))
                endpoint = redirected
                continue
            if status not in (200,404,410):
                raise FetchError('ROBOTS_UNVERIFIED_HTTP_'+str(status))
            if status==200 and body.lstrip().startswith(b'<'):
                raise FetchError('ROBOTS_UNVERIFIED')
            rules = RobotFileParser()
            rules.parse(body.decode('utf-8','replace').splitlines() if body else ['User-agent: *','Allow: /'])
            self.robots[origin] = rules
            self.robots_checked[origin] = time.time()
            return
        raise FetchError('ROBOTS_REDIRECT_LIMIT')

    def get(self, target, headers=None, *, allow_http=False):
        target = url(target,allow_http=allow_http)
        original = target
        cached = self.observed_redirects.get(original)
        if cached and 0<=time.time()-cached['checked']<REDIRECT_TTL and not headers:
            target = url(cached['target'],allow_http=allow_http and original.startswith('http://'))
        for _ in range(4):
            origin = urlsplit(target).scheme+'://'+urlsplit(target).netloc
            if origin not in self.robots:
                self.load_robots(origin)
            if not self.robots[origin].can_fetch('387NewsLENR',target):
                raise FetchError('ROBOTS_DENIED')
            status,meta,body = self.request(target,headers or {})
            if status in (301,302,303,307,308):
                target = url(urljoin(target,meta.get('location','')),allow_http=allow_http and target.startswith('http://'))
                if target != original and len(self.observed_redirects)<2048:
                    self.observed_redirects[original] = dict(target=target,checked=time.time())
                headers = None
                continue
            if status == 429:
                self.rate_limited(target, meta)
            if status not in (200,304):
                raise FetchError('HTTP_'+str(status))
            return target,status,meta,body
        raise FetchError('REDIRECT_LIMIT')

    def restore_policy(self, state):
        timestamp = time.time()
        clock = time.monotonic()
        self.observed_redirects = {source: row for source,row in state.get('observed_redirects',{}).items()
                                   if 0<=timestamp-row['checked']<REDIRECT_TTL}
        for host, row in state.get('last_requests',{}).items():
            age = timestamp-row['checked']
            if 0<=age<21600:
                self.last[host]=clock-age
        for origin, cached in state.get('robots_cache',{}).items():
            if not isinstance(cached,dict) or not 0 <= time.time()-cached['checked'] < 6*3600:
                continue
            rules=RobotFileParser()
            rules.parse(cached['rules'].splitlines()+['Sitemap: '+link for link in cached.get('sitemaps',[])])
            self.robots[origin]=rules
            self.robots_checked[origin]=cached['checked']
        for host, row in state.get('deferred_domains',{}).items():
            remaining=row['until']-time.time()
            host = host.removeprefix('www.')
            deadline = time.monotonic()+remaining
            if remaining>0 and deadline>self.cooldowns.get(host,0):
                self.cooldowns[host]=deadline
                self.cooldown_codes[host]=row['reason']

    def save_policy(self, state):
        timestamp = time.time()
        clock = time.monotonic()
        state['observed_redirects'] = {source:row for source,row in self.observed_redirects.items()
                                       if 0<=timestamp-row['checked']<REDIRECT_TTL}
        state['last_requests'] = {host:dict(checked=timestamp+at-clock)
                                  for host,at in self.last.items() if clock-at<21600}
        state['robots_cache']={
            origin: dict(checked=self.robots_checked[origin],rules=str(rules),
                         sitemaps=public_sitemaps(rules,origin))
            for origin,rules in self.robots.items()
            if origin in self.robots_checked and len(str(rules))<=48_000
        }
        state['deferred_domains']={
            host: dict(until=time.time()+deadline-time.monotonic(),reason=self.cooldown_codes[host])
            for host,deadline in self.cooldowns.items() if deadline>time.monotonic()
        }

    def rate_limited(self, target, headers):
        raw = headers.get('retry-after','')
        try:
            delay = int(raw) if raw.isdigit() else (parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()
        except (ValueError,TypeError):
            delay = 60
        host=urlsplit(target).hostname.removeprefix('www.')
        self.cooldowns[host] = time.monotonic()+max(60,delay)
        self.cooldown_codes[host] = 'HTTP_429'
        raise FetchError('HTTP_429')
