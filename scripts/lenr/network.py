"""Bounded public HTTPS access, with DNS pinning and per-origin robots rules."""
import http.client
import ipaddress
import socket
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

AGENT = '387NewsLENR/1.0 (+https://387.su/lenr/)'
MIME = ('text/html', 'application/xhtml+xml', 'application/rss+xml', 'application/atom+xml',
        'application/xml', 'text/xml', 'application/json', 'text/plain')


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
        return urlunsplit((p.scheme,host,p.path or '/',query,''))
    except (ValueError,TypeError,AttributeError,UnicodeError):
        raise FetchError('UNSAFE_URL') from None


class Client:
    def __init__(self):
        self.robots = {}
        self.last = {}
        self.requests = 0

    def request(self, target, headers):
        p = urlsplit(target)
        port = 443 if p.scheme=='https' else 80
        infos = socket.getaddrinfo(p.hostname,port,type=socket.SOCK_STREAM)
        addresses = [entry[4][0] for entry in infos]
        if not addresses or any(not ipaddress.ip_address(a).is_global or ipaddress.ip_address(a).is_multicast for a in addresses):
            raise FetchError('NON_PUBLIC_ADDRESS')
        origin = p.scheme+'://'+p.netloc
        delay = self.robots.get(origin)
        gap = max(1, delay.crawl_delay('387NewsLENR') or delay.crawl_delay('*') or 0) if delay else 1
        wait = gap - (time.monotonic() - self.last.get(origin,0))
        if wait > 8:
            raise FetchError('CRAWL_DELAY')
        if wait > 0:
            time.sleep(wait)
        self.last[origin] = time.monotonic()
        self.requests += 1
        transport = http.client.HTTPSConnection if port==443 else http.client.HTTPConnection
        connection = transport(p.hostname,timeout=10)
        connection._create_connection = lambda address, timeout, source_address: socket.create_connection((addresses[0],port),timeout,source_address)
        try:
            connection.request('GET',p.path+('?' + p.query if p.query else ''),headers={'User-Agent':AGENT,**headers})
            response = connection.getresponse()
            meta = {k.lower():v for k,v in response.getheaders()}
            body = b''
            if response.status == 200:
                if meta.get('content-type','').split(';')[0].lower() not in MIME and not meta.get('content-type','').split(';')[0].lower().endswith(('+json','+xml')):
                    raise FetchError('UNSUPPORTED_MIME')
                body = response.read(5_000_001)
                if len(body)>5_000_000:
                    raise FetchError('RESPONSE_TOO_LARGE')
            return response.status,meta,body
        finally:
            connection.close()

    def get(self, target, headers=None, *, allow_http=False):
        target = url(target,allow_http=allow_http)
        for _ in range(4):
            origin = urlsplit(target).scheme+'://'+urlsplit(target).netloc
            if origin not in self.robots:
                status,_,body = self.request(origin+'/robots.txt',{})
                if status not in (200,404,410):
                    raise FetchError('ROBOTS_UNVERIFIED')
                if status==200 and body.lstrip().startswith(b'<'):
                    raise FetchError('ROBOTS_UNVERIFIED')
                rules = RobotFileParser()
                rules.parse(body.decode('utf-8','replace').splitlines() if body else ['User-agent: *','Allow: /'])
                self.robots[origin] = rules
            if not self.robots[origin].can_fetch('387NewsLENR',target):
                raise FetchError('ROBOTS_DENIED')
            status,meta,body = self.request(target,headers or {})
            if status in (301,302,303,307,308):
                target = url(urljoin(target,meta.get('location','')),allow_http=allow_http and target.startswith('http://'))
                headers = None
                continue
            if status not in (200,304):
                raise FetchError('HTTP_'+str(status))
            return target,status,meta,body
        raise FetchError('REDIRECT_LIMIT')
