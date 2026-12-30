"""Discover bounded, same-owner candidates from a publisher's public response."""
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from . import parse, sources

VERSION = 'advertised-v2'
PLATFORMS = {
    'wordpress':r'wordpress|/wp-content/|/wp-includes/',
    'drupal':r'drupal|/sites/default/files/|/core/misc/drupal',
    'joomla':r'joomla|/media/system/js/',
    'ojs':r'open journal systems|/plugins/generic/',
    'dspace':r'dspace|/server/api/core/',
    'eprints':r'eprints|/view/subjects/',
    'inveniordm':r'invenio(?:rdm)?|invenio-app-rdm',
    'bitrix':r'bitrix|/bitrix/',
    'webflow':r'webflow|webflow-assets',
}
CATALOGUES = {
    'wordpress':(('RSS','/feed/'),('WORDPRESS','/wp-json/')),
    'drupal':(('RSS','/rss.xml'),),
    'joomla':(('RSS','/?format=feed&type=rss'),),
    'dspace':(('OAI_PMH','/server/oai/request?verb=ListRecords&metadataPrefix=oai_dc'),),
    'eprints':(('OAI_PMH','/cgi/oai2?verb=ListRecords&metadataPrefix=oai_dc'),),
    'inveniordm':(('OAI_PMH','/oai2d?verb=ListRecords&metadataPrefix=oai_dc'),),
}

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
    html = parse.decode(body,mime)
    doc.feed(html)
    generator = doc.meta.get('generator','').casefold()
    platform = next((name for name,signal in PLATFORMS.items() if re.search(signal,generator)),None)
    if not platform:
        assets = ' '.join(re.findall(r'(?:src|href)=[\x22\x27]([^\x22\x27]+)',html[:250_000],re.I))
        platform = next((name for name,signal in PLATFORMS.items()
                         if re.search(signal,assets,re.I)),None)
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
    links[len(doc.advertised):len(doc.advertised)] = CATALOGUES.get(platform,())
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
