"""Small bounded readers for public catalogues with observed page structures."""
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from . import parse
from .sources import safe_url, host

BRILLOUIN = 'brillouin-card-v1'
NTI = 'nti-news-card-v2'
JSTAGE = 'jstage-search-atom-v1'
VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())


class Blocks(HTMLParser):
    """Capture text from explicitly named class tokens and links inside them."""
    def __init__(self, names):
        super().__init__()
        self.names = names
        self.stack = []
        self.blocks = []
        self.link_stack = []

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        attrs = dict(attrs)
        names = set((attrs.get('class') or '').split()) & self.names
        block = dict(names=names,text=[],links=[],children=[]) if names else None
        if block is not None:
            self.blocks.append(block)
            for _, parent in self.stack:
                if parent is not None:
                    parent['children'].append(block)
        if tag=='a':
            link = (attrs.get('href') or '', [])
            self.link_stack.append(link)
            for _, parent in self.stack:
                if parent is not None:
                    parent['links'].append(link)
        self.stack.append((tag,block))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]==tag:
                removed = self.stack[index:]
                del self.stack[index:]
                for name,_ in removed:
                    if name=='a':
                        self.link_stack.pop()
                return

    def handle_data(self, text):
        if any(tag in ('script','style') for tag,_ in self.stack):
            return
        for _,block in self.stack:
            if block is not None:
                block['text'].append(text)
        # NTI's public cards nest two anchors for the same article. The
        # wrapping link includes the date and the inner link supplies the title.
        for _,parts in self.link_stack:
            parts.append(text)


def words(parts):
    return ' '.join(' '.join(parts).split())


def field(box, name):
    return next((child for child in box['children'] if name in child['names']),None)


def reader(base, body, mime):
    """Return records and links for known catalogues, or None for other pages."""
    domain = host(base)
    url = urlsplit(base)
    path = url.path.rstrip('/')
    if domain=='brillouinenergy.com' and path=='/news':
        names = {'member','member-date','member-title','member-content'}
        html = Blocks(names)
        html.feed(parse.decode(body,mime))
        records = {}
        for card in html.blocks:
            if 'member' not in card['names']:
                continue
            title,stamp,description = (field(card,name) for name in ('member-title','member-date','member-content'))
            if not all((title,stamp,description)) or not title['links']:
                continue
            link = safe_url(urljoin(base,title['links'][0][0]))
            if host(link) != domain or not re.fullmatch(r'/wp-content/uploads/\d{4}/\d{2}/[^/]+\.pdf',
                                                        urlsplit(link or '').path,re.I):
                continue
            published = parse.date(words(stamp['text']).replace('.', '-'))
            if not published:
                continue
            records.setdefault(link,parse.record(words(title['text']),link,published,words(description['text']),
                                                  catalogue_adapter=BRILLOUIN))
        return list(records.values()),[]
    if domain=='nti.fund' and path=='/about/news' and not url.query:
        html = Blocks({'news-list'})
        html.feed(parse.decode(body,mime))
        rows = {}
        for card in html.blocks:
            for href,parts in card['links']:
                match = re.fullmatch(r'(\d{2}\.\d{2}\.\d{4})\s+(.+)',words(parts))
                link = safe_url(urljoin(base,href))
                target = urlsplit(link or '')
                if (match and host(link)==domain and target.path.rstrip('/')==path
                        and re.fullmatch(r'\d+',parse_qs(target.query).get('ELEMENT_ID',[''])[0])):
                    row = parse.record(match[2],link,match[1],catalogue_adapter=NTI)
                    if row['date']:
                        rows.setdefault(link,row)
        return list(rows.values()),list(rows)
    return None


def detail_description(url, body, mime):
    if host(url)!='nti.fund' or urlsplit(url).path.rstrip('/')!='/about/news' or not parse_qs(urlsplit(url).query).get('ELEMENT_ID'):
        return ''
    html = Blocks({'news-detail'})
    html.feed(parse.decode(body,mime))
    return next((words(block['text'])[:1200] for block in html.blocks if block['text']), '')
