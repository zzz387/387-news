"""Parse published metadata only. Downloaded markup is never rendered."""
import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin
from xml.etree import ElementTree as XML


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.scripts, self.feeds, self.links = {}, [], [], []
        self.script = False
        self.next = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'script' and a.get('type') == 'application/ld+json':
            self.script = True
        if tag == 'meta' and a.get('content'):
            self.meta[a.get('property', a.get('name',''))] = a['content']
        if tag == 'link' and a.get('href'):
            if a.get('rel') == 'next':
                self.next = a['href']
            if a.get('rel') == 'canonical':
                self.meta['canonical'] = a['href']
            if a.get('type') in ('application/rss+xml','application/atom+xml'):
                self.feeds.append(a['href'])
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])

    def handle_endtag(self, tag):
        if tag == 'script':
            self.script = False

    def handle_data(self, data):
        if self.script:
            self.scripts.append(data)


def plain(value):
    p = HTMLParserText()
    p.feed(str(value or ''))
    return ' '.join(' '.join(p.parts).split())


class HTMLParserText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def date(value):
    if not isinstance(value,str):
        return None
    try:
        try:
            d = datetime.fromisoformat(value.replace('Z','+00:00'))
        except ValueError:
            d = parsedate_to_datetime(value)
        return d.astimezone(timezone.utc).isoformat() if d.tzinfo else d.isoformat()
    except (ValueError,TypeError,OverflowError):
        return None


def record(title, link, published, description='', **extra):
    if isinstance(title, list):
        title = next(iter(title),'')
    if isinstance(title, dict):
        title = title.get('rendered','')
    if isinstance(description, dict):
        description = description.get('rendered','')
    return dict(title=plain(title)[:500], url=link, date=date(published),
                description=plain(description)[:460], **extra)


def parse(body, base, content_type):
    """Return records, candidate child documents, and method."""
    if 'json' in content_type or body.lstrip().startswith((b'{',b'[')):
        obj = json.loads(body)
        rows = obj if isinstance(obj,list) else (
            obj.get('message',{}).get('items',[]) if isinstance(obj.get('message'),dict) else
            obj.get('resultList',{}).get('result',[]) or obj.get('results',[]) or obj.get('data',[]))
        out = []
        for raw in rows[:250] if isinstance(rows,list) else []:
            if not isinstance(raw,dict):
                continue
            r = raw.get('attributes',raw)
            stamp = r.get('date_gmt') or r.get('date') or r.get('firstPublicationDate') or r.get('publication_date')
            published = r.get('published-online') or r.get('published') or r.get('issued')
            if not stamp and isinstance(published,dict):
                parts = published.get('date-parts',[[]])[0]
                if len(parts)==3 and all(isinstance(n,int) for n in parts):
                    stamp = f'{parts[0]:04}-{parts[1]:02}-{parts[2]:02}'
            elif not stamp and isinstance(published,str):
                stamp = published
            loc = r.get('URL') or r.get('link') or r.get('url') or r.get('id')
            doi = r.get('DOI') or r.get('doi')
            if doi and not (isinstance(loc,str) and loc.startswith('https://')):
                loc = 'https://doi.org/'+str(doi)
            title = r.get('title') or r.get('display_name')
            if not title and r.get('titles'):
                title = r['titles'][0].get('title')
            out.append(record(title,loc,stamp,r.get('excerpt') or r.get('abstract'),doi=doi))
        return out, [], 'API'
    if 'xml' in content_type:
        if re.search(br'<!\s*(DOCTYPE|ENTITY)', body,re.I):
            raise ValueError('XML_DECLARATION_FORBIDDEN')
        root = XML.fromstring(body)
        local = lambda node: node.tag.rsplit('}',1)[-1]
        if local(root) in ('urlset','sitemapindex'):
            return [],[n.text for n in root.iter() if local(n)=='loc' and n.text][:25],'SITEMAP'
        out = []
        for item in list(n for n in root.iter() if local(n) in ('item','entry'))[:250]:
            fields = {}
            for n in item:
                key = local(n)
                if key=='link' and n.get('rel','alternate')!='alternate':
                    continue
                fields.setdefault(key,n.get('href') or ''.join(n.itertext()))
            out.append(record(fields.get('title'),urljoin(base,fields.get('link','')),
                         fields.get('published') or fields.get('pubDate') or fields.get('date'),
                         fields.get('summary') or fields.get('description'),guid=fields.get('guid') or fields.get('id')))
        return out,[],'RSS'
    doc = Document()
    doc.feed(body.decode('utf-8','replace'))
    out = []
    for script in doc.scripts[:25]:
        try:
            obj = json.loads(script)
        except ValueError:
            continue
        nodes = obj if isinstance(obj,list) else obj.get('@graph',[obj]) if isinstance(obj,dict) else []
        for n in nodes:
            if not isinstance(n,dict):
                continue
            if (n.get('headline') or n.get('name')) and (n.get('datePublished') or n.get('validThrough') or n.get('applicationDeadline')):
                loc = n.get('url') or doc.meta.get('canonical') or base
                out.append(record(n.get('headline') or n.get('name'),urljoin(base,loc) if isinstance(loc,str) else base,
                                  n.get('datePublished'),n.get('description'),deadline=date(n.get('applicationDeadline') or n.get('validThrough'))))
    stamp=next((doc.meta[k] for k in ('article:published_time','citation_publication_date','citation_date','pubdate','publish-date') if k in doc.meta),None)
    if not out and stamp:
        out.append(record(doc.meta.get('citation_title') or doc.meta.get('og:title'),urljoin(base,doc.meta.get('canonical',base)),
                          stamp,doc.meta.get('description') or doc.meta.get('og:description'),doi=doc.meta.get('citation_doi')))
    children = [urljoin(base,v) for v in doc.feeds]
    children += [urljoin(base,v) for v in doc.links if re.search(r'(?i)news|press|grant|funding|konkurs|competition|/20\d\d/',v)][:16]
    return out,children,'HTML'
