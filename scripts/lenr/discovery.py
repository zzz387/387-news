"""Discover bounded, same-owner candidates from a publisher's public response."""
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from . import parse, sources

VERSION = 'advertised-v1'
CATALOGUE = re.compile(
    r'(?:^|/)(?:news|publications?|papers|press|research-outputs|'
    r'proceedings|archive|articles|conferences|grants)/(?:index\.html?)?$'
    r'|/(?:news|publications?|papers|press|research-outputs|proceedings|archive'
    r'|articles|conferences|grants)(?:\.html?)?$',
    re.I,
)


def wordpress_posts(endpoint):
    p = urlsplit(endpoint)
    query = dict(parse_qsl(p.query))
    if query.get('rest_route') == '/':
        query['rest_route'] = '/wp/v2/posts'
        path = p.path
    elif p.path.rstrip('/').endswith('/wp-json'):
        path = p.path.rstrip('/')+'/wp/v2/posts'
    else:
        return None
    query.update(per_page='20',_fields='id,date,link,title,excerpt')
    return urlunsplit(p._replace(path=path,query=urlencode(query)))


def observations(body, base, mime, owner, sitemaps=()):
    doc = parse.Document()
    doc.feed(parse.decode(body,mime))
    platform = doc.meta.get('generator','').split()
    platform = (platform[0].lower() if platform and platform[0].lower() in
                ('wordpress','drupal','joomla','bitrix','ojs','webflow') else None)
    if not platform and any(kind=='WORDPRESS' for kind,_ in doc.advertised):
        platform = 'wordpress'
    candidates = {}
    links = [*doc.advertised, *(('SITEMAP',href) for href in sitemaps)]
    for href,label in doc.labels:
        if re.fullmatch(r'(?:RSS|Atom)(?:\s+feed)?',label,re.I):
            links.append(('RSS_DIRECTORY',href))
    for href in doc.links:
        try:
            p = urlsplit(href)
        except ValueError:
            continue
        path = p.path.rstrip('/')
        if re.search(r'/oai(?:-pmh)?(?:\.php)?$',path,re.I) and not p.query:
            links.append(('OAI_PMH',urlunsplit(p._replace(
                query='verb=ListRecords&metadataPrefix=oai_dc'))))
        elif not p.query and CATALOGUE.search(p.path):
            links.append(('CATALOGUE',href))
        elif not p.query and re.search(r'/(?:sitemap[\w-]*\.xml)$',path,re.I):
            links.append(('SITEMAP',href))
        elif (re.search(r'/(?:rss|atom|feeds?)(?:\.xml|/)?$',path,re.I)
              or ('rss' in urlsplit(base).path.lower() and
                  re.search(r'/(?:news|newsall|press|publications?)\.xml$',path,re.I))):
            links.append(('RSS',href))
    for kind,href in links:
        try:
            endpoint = sources.safe_url(urljoin(base,href))
        except ValueError:
            continue
        if not endpoint or sources.host(endpoint)!=owner:
            continue
        if kind=='WORDPRESS':
            endpoint = wordpress_posts(endpoint)
        if endpoint and endpoint != base:
            candidates.setdefault(endpoint,kind)
        if len(candidates)>=8:
            break
    return [dict(endpoint=endpoint,kind=kind) for endpoint,kind in candidates.items()],platform
