"""Parse published metadata only. Downloaded markup is never rendered."""
import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as XML

from . import doaj, openaire

class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.scripts, self.feeds, self.links = {}, [], [], []
        self.advertised = []
        self.authors, self.russian = [], []
        self.script = False
        self.next = None
        self.anchor = None
        self.labels = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'script' and a.get('type') == 'application/ld+json':
            self.script = True
        if tag == 'meta' and a.get('content'):
            if (a.get('name') or '').casefold()=='citation_author' and len(self.authors)<24:
                self.authors.append(a['content'])
            self.meta[(a.get('property') or a.get('name') or '').strip().lower()] = a['content']
        if tag == 'link' and a.get('href'):
            rel = (a.get('rel') or '').lower().split()
            if 'alternate' in rel and (a.get('hreflang') or '').split('-',1)[0].casefold()=='ru':
                self.russian.append(a['href'])
            mime = (a.get('type') or '').split(';',1)[0].strip().lower()
            if 'next' in rel:
                self.next = a['href']
            if 'canonical' in rel:
                self.meta['canonical'] = a['href']
            if mime in ('application/rss+xml','application/atom+xml'):
                self.feeds.append(a['href'])
                self.advertised.append(('RSS',a['href']))
            elif 'alternate' in rel and mime=='application/feed+json':
                self.advertised.append(('JSON_FEED',a['href']))
            elif 'https://api.w.org/' in rel:
                self.advertised.append(('WORDPRESS',a['href']))
            elif 'sitemap' in rel:
                self.advertised.append(('SITEMAP',a['href']))
        if tag == 'a' and a.get('href'):
            if 'next' in (a.get('rel') or '').split() or 'next' in (a.get('class') or '').split():
                self.next = a['href']
            self.links.append(a['href'])
            self.anchor = (a['href'],[])

    def handle_endtag(self, tag):
        if tag=='a' and self.anchor:
            href,pieces=self.anchor
            self.labels.append((href,' '.join(' '.join(pieces).split())))
            self.anchor=None
        if tag == 'script':
            self.script = False

    def handle_data(self, data):
        if self.script:
            self.scripts.append(data)
        elif self.anchor:
            self.anchor[1].append(data)
        else:
            self.text.append(data)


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
    value=value.strip()
    if re.fullmatch(r'\d{4}(-(?:0[1-9]|1[0-2]))?',value):
        return value
    for fmt in ('%Y/%m/%d','%d.%m.%Y','%B %d, %Y','%Y-%m-%d'):
        try:
            return datetime.strptime(value,fmt).date().isoformat()
        except ValueError:
            pass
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
                description=plain(description)[:1200], **extra)


def decode(body, content_type):
    match=re.search(r'charset=[\"\x27]?([\w-]+)',content_type+' '+body[:1024].decode('ascii','ignore'),re.I)
    encoding=match[1].lower() if match else 'utf-8'
    return body.decode(encoding if encoding in ('windows-1251','cp1251','koi8-r','shift_jis','iso-8859-1') else 'utf-8','replace')


def empty_collection(body, method):
    """Recognize empty API/feed envelopes on a previously verified endpoint."""
    if method=='API':
        obj=json.loads(body)
        if isinstance(obj,list):
            return not obj
        if isinstance(obj,dict):
            if isinstance(obj.get('response'),dict):
                results,total = openaire.envelope(obj)
                return total=='0' and not results
            if str(obj.get('version','')).startswith('https://jsonfeed.org/version/'):
                return obj.get('items')==[]
            hits = obj.get('hits')
            if isinstance(hits,dict) and hits.get('hits')==[]:
                return hits.get('total')==0
            message=obj.get('message')
            if isinstance(message,dict) and message.get('items')==[]:
                return message.get('total-results')==0
            result_list = obj.get('resultList')
            if isinstance(result_list,dict) and obj.get('hitCount')==0:
                return result_list.get('result')==[]
            return obj.get('results')==[] or obj.get('data')==[]
    elif method=='RSS':
        root=XML.fromstring(body)
        name=root.tag.rsplit('}',1)[-1]
        return name=='feed' or (name=='rss' and root.find('channel') is not None)
    return False


def is_europe_pmc(value):
    endpoint = urlsplit(value)
    return endpoint.hostname=='www.ebi.ac.uk' and endpoint.path=='/europepmc/webservices/rest/search'


def europe_pmc_query(value, start, end='*'):
    endpoint = urlsplit(value)
    params = dict(parse_qsl(endpoint.query))
    terms = params.get('query','').strip()
    if not terms:
        raise ValueError('EUROPE_PMC_QUERY_REQUIRED')
    params.update(query=f'({terms}) AND FIRST_PDATE:[{start} TO {end}]',
                  resultType='core',pageSize='25',cursorMark='*',format='json')
    return urlunsplit(endpoint._replace(query=urlencode(params)))


def parse(body, base, content_type, *, historical=False):
    """Return records, candidate child documents, and method."""
    if 'json' in content_type or body.lstrip().startswith((b'{',b'[')):
        obj = json.loads(body)
        if urlsplit(base).hostname==doaj.HOST and urlsplit(base).path.startswith('/api/search/articles/') and isinstance(obj,dict):
            return doaj.records(obj,record), [], 'API'
        if urlsplit(base).hostname==openaire.HOST and isinstance(obj,dict):
            return openaire.records(obj,record), [], 'API'
        if isinstance(obj,dict) and str(obj.get('version','')).startswith('https://jsonfeed.org/version/'):
            items = obj.get('items')
            if not isinstance(items,list):
                return [],[], 'API'
            return [record(item.get('title'),urljoin(base,item['url']),item.get('date_published'),
                           item.get('summary') or item.get('content_text') or item.get('content_html'),
                           guid=item.get('id')) for item in items
                    if isinstance(item,dict) and isinstance(item.get('url'),str)], [], 'API'
        if urlsplit(base).hostname=='zenodo.org' and isinstance(obj,dict):
            if str(obj.get('id','')).isdigit() and isinstance(obj.get('metadata'),dict):
                meta = obj['metadata']
                return [record(meta.get('title'),'https://zenodo.org/records/'+str(obj['id']),
                               meta.get('publication_date'),meta.get('description'),doi=meta.get('doi'))], [], 'API'
            hits = obj.get('hits')
            if isinstance(hits,dict) and isinstance(hits.get('hits'),list):
                return [record(hit['metadata'].get('title'),'https://zenodo.org/records/'+str(hit['id']),
                               hit['metadata'].get('publication_date'),hit['metadata'].get('description'),
                               doi=hit['metadata'].get('doi')) for hit in hits['hits'] if isinstance(hit,dict)
                        and str(hit.get('id','')).isdigit() and isinstance(hit.get('metadata'),dict)], [], 'API'
        rows = obj if isinstance(obj,list) else (
            obj.get('message',{}).get('items',[]) if isinstance(obj.get('message'),dict) else
            obj.get('resultList',{}).get('result',[]) or obj.get('results',[]) or obj.get('data',[]))
        if isinstance(obj,dict) and urlsplit(base).hostname=='api.datacite.org' and isinstance(rows,dict):
            rows = [rows]
        if (isinstance(obj,dict) and urlsplit(base).hostname=='api.crossref.org'
                and obj.get('message-type')=='work' and isinstance(obj.get('message'),dict)):
            rows = [obj['message']]
        out = []
        for raw in rows if isinstance(rows,list) else []:
            if not isinstance(raw,dict):
                continue
            r = raw.get('attributes',raw)
            if not isinstance(r,dict):
                continue
            stamp = r.get('date_gmt') or r.get('date') or r.get('firstPublicationDate') or r.get('publication_date') or r.get('publicationDate') or r.get('publicationYear')
            if isinstance(r.get('dates'),list):
                issued=next((x.get('date') for x in r['dates'] if isinstance(x,dict)
                             and x.get('dateType')=='Issued' and date(x.get('date'))),None)
                stamp=issued or stamp
            published = r.get('published-online') or r.get('published') or r.get('issued')
            if not stamp and isinstance(published,dict):
                parts = published.get('date-parts')
                if isinstance(parts,list) and parts and isinstance(parts[0],list) and 1<=len(parts[0])<=3 and all(isinstance(n,int) for n in parts[0]):
                    stamp = '-'.join(f'{n:02}' for n in parts[0])
            elif not stamp and isinstance(published,str):
                stamp = published
            loc = r.get('URL') or r.get('link') or r.get('url') or r.get('id')
            if urlsplit(base).hostname in ('www.osti.gov','osti.gov') and str(r.get('osti_id','')).isdigit():
                loc = 'https://www.osti.gov/biblio/'+str(r['osti_id'])
            doi = r.get('DOI') or r.get('doi')
            if isinstance(doi,str):
                doi=re.sub(r'^https?://(?:dx\.)?doi.org/', '', doi.strip(),flags=re.I)
            else:
                doi=None
            if is_europe_pmc(base):
                provider = r.get('source')
                identifier = r.get('id')
                if doi and re.fullmatch(r'10\.\d{4,9}/\S+',doi):
                    loc = 'https://doi.org/'+doi
                elif isinstance(provider,str) and re.fullmatch(r'[A-Z]{2,5}',provider) and (
                        isinstance(identifier,str) and re.fullmatch(r'[A-Za-z0-9._-]{1,60}',identifier)):
                    loc = f'https://europepmc.org/article/{provider}/{identifier}'
                else:
                    continue
            if urlsplit(base).hostname=='api.openalex.org':
                primary=r.get('primary_location')
                loc=primary.get('landing_page_url') if isinstance(primary,dict) else None
                if doi and re.fullmatch(r'10\.\d{4,9}/\S+',doi):
                    loc='https://doi.org/'+doi
                elif not isinstance(loc,str) or not loc.startswith('https://') or loc.startswith('https://openalex.org/'):
                    continue
            if urlsplit(base).hostname=='ntrs.nasa.gov' and str(r.get('id','')).isdigit():
                loc='https://ntrs.nasa.gov/citations/'+str(r['id'])
                publications = r.get('publications')
                if isinstance(publications,list):
                    stamp = stamp or next((p['publicationDate'] for p in publications
                                           if isinstance(p,dict) and date(p.get('publicationDate'))), None)
            if doi and not (isinstance(loc,str) and loc.startswith('https://')):
                loc = 'https://doi.org/'+str(doi)
            title = r.get('title') or r.get('display_name')
            if not title and isinstance(r.get('titles'),list) and r['titles'] and isinstance(r['titles'][0],dict):
                title = r['titles'][0].get('title')
            description=r.get('excerpt') or r.get('abstract') or r.get('abstractText') or r.get('description')
            if not description and isinstance(r.get('descriptions'),list):
                description=next((x.get('description') for x in r['descriptions'] if isinstance(x,dict) and x.get('descriptionType')=='Abstract'),'')
            if not description and isinstance(r.get('abstract_inverted_index'),dict):
                words=[(position,word) for word,positions in r['abstract_inverted_index'].items()
                       if isinstance(positions,list) for position in positions if isinstance(position,int)]
                description=' '.join(word for _,word in sorted(words))
            if isinstance(stamp,int):
                stamp=str(stamp)
            if isinstance(loc,str):
                issns = r.get('ISSN')
                funders = r.get('funder')
                out.append(record(title,loc,stamp,description,doi=doi,
                                  issns=[i for i in issns if isinstance(i,str)] if isinstance(issns,list) else [],
                                  awards=[a for f in funders if isinstance(f,dict) and isinstance(f.get('award'),list)
                                          for a in f['award'] if isinstance(a,str)] if isinstance(funders,list) else [],
                                  authors=[plain(' '.join(str(author.get(k) or '') for k in ('given','family')))
                                           for author in (r['author'] if isinstance(r.get('author'),list) else [])[:20]
                                           if isinstance(author,dict)]))
        return out, [], 'API'
    if ('xml' in content_type and 'xhtml' not in content_type) or body.lstrip().startswith((b'<?xml',b'<rss',b'<urlset',b'<sitemapindex')):
        if re.search(br'<!\s*(DOCTYPE|ENTITY)', body,re.I):
            raise ValueError('XML_DECLARATION_FORBIDDEN')
        root = XML.fromstring(body)
        local = lambda node: node.tag.rsplit('}',1)[-1]
        if local(root) in ('urlset','sitemapindex'):
            links=[n.text.strip() for n in root.iter() if local(n)=='loc' and n.text]
            news_ns='{http://www.google.com/schemas/sitemap-news/0.9}'
            records=[]
            for item in root:
                if local(item)!='url':
                    continue
                loc=next((node.text for node in item if local(node)=='loc'),None)
                news=item.find(news_ns+'news')
                if news is None or not loc:
                    continue
                title=news.findtext(news_ns+'title')
                published=date(news.findtext(news_ns+'publication_date'))
                if title and published:
                    records.append(record(title,loc.strip(),published))
            return records,links if historical else links[:25],'SITEMAP'
        if local(root)=='OAI-PMH':
            records = []
            for item in (node for node in root.iter() if local(node)=='record'):
                metadata = next((node for node in item if local(node)=='metadata'),None)
                if metadata is None:
                    continue
                fields = {}
                for node in metadata.iter():
                    if node.text and node.text.strip():
                        fields.setdefault(local(node),[]).append(node.text.strip())
                identifier = next((v for v in fields.get('identifier',[]) if v.startswith('https://')),None)
                doi = next((v for v in fields.get('identifier',[]) if re.fullmatch(r'10\.\d{4,9}/\S+',v)),None)
                if identifier or doi:
                    records.append(record(next(iter(fields.get('title',[])),None),
                                          identifier or 'https://doi.org/'+doi,
                                          next(iter(fields.get('date',[])),None),
                                          next(iter(fields.get('description',[])),None),doi=doi))
            token = next((node.text.strip() for node in root.iter()
                          if local(node)=='resumptionToken' and node.text and node.text.strip()),'')
            endpoint = urlsplit(base)
            current = dict(parse_qsl(endpoint.query))
            following = []
            if token and len(token)<=2048 and token!=current.get('resumptionToken') and current.get('verb')=='ListRecords':
                following.append(urlunsplit(endpoint._replace(query=urlencode(dict(verb='ListRecords',resumptionToken=token)))))
            return records, following, 'API'
        out = []
        for item in (n for n in root.iter() if local(n) in ('item','entry')):
            fields = {}
            for n in item:
                key = local(n)
                if key=='link' and n.get('rel','alternate')!='alternate':
                    continue
                fields.setdefault(key,n.get('href') or ''.join(n.itertext()))
            jstage = urlsplit(base).hostname=='api.jstage.jst.go.jp'
            location = urljoin(base,fields.get('link') or (fields.get('id','') if jstage else ''))
            if urlsplit(base).hostname=='export.arxiv.org' and location.startswith('http://arxiv.org/abs/'):
                location='https://'+location[len('http://'):]
            out.append(record(fields.get('title'),location,
                         fields.get('published') or fields.get('pubDate') or fields.get('publicationDate') or fields.get('date')
                         or (fields.get('pubyear') if jstage else None),
                         fields.get('summary') or fields.get('description'),guid=fields.get('guid') or fields.get('id'),
                         **({'doi':fields.get('doi'),'catalogue_adapter':'jstage-search-atom-v1'} if jstage else {})))
        return out,[],'RSS'
    from .catalogue_cards import Blocks, reader, words
    cards = reader(base,body,content_type)
    if cards is not None:
        return *cards,'HTML'
    doc = Document()
    doc.feed(decode(body,content_type))
    out = []
    for script in doc.scripts:
        try:
            obj = json.loads(script)
        except ValueError:
            continue
        nodes = obj if isinstance(obj,list) else obj.get('@graph',[obj]) if isinstance(obj,dict) else []
        if not isinstance(nodes,list):
            continue
        # Listing pages often use ItemList with nested publication entities.
        entries = [entry.get('item',entry) for node in nodes if isinstance(node,dict)
                   and isinstance(node.get('itemListElement'),list)
                   for entry in node['itemListElement'][:50] if isinstance(entry,dict)]
        for n,listed in [*((node,False) for node in nodes),*((node,True) for node in entries)]:
            if not isinstance(n,dict):
                continue
            if (n.get('headline') or n.get('name')) and (n.get('datePublished') or n.get('validThrough') or n.get('applicationDeadline')):
                loc = n.get('url') or n.get('mainEntityOfPage')
                if isinstance(loc,dict):
                    loc = loc.get('@id')
                if listed and not isinstance(loc,str):
                    continue
                loc = loc or doc.meta.get('canonical') or base
                out.append(record(n.get('headline') or n.get('name'),urljoin(base,loc) if isinstance(loc,str) else base,
                                  n.get('datePublished'),n.get('description'),deadline=date(n.get('applicationDeadline') or n.get('validThrough'))))
    stamp=next((doc.meta[k] for k in ('article:published_time','citation_publication_date','citation_date','dcterms.issued','dc.date.issued','dc.date','pubdate','publish-date') if k in doc.meta),None)
    if not out and stamp:
        description = next((doc.meta[key] for key in ('citation_abstract','dcterms.abstract','dc.description.abstract','dc.description','description','og:description') if doc.meta.get(key)),None)
        if doc.meta.get('citation_title') and '/article/view/' in urlsplit(base).path and not description:
            abstracts = Blocks({'abstract'})
            abstracts.feed(decode(body,content_type))
            description = next((text for block in abstracts.blocks
                                if len(text:=words(block['text']).removeprefix('Abstract '))>=100),'')
        out.append(record(doc.meta.get('citation_title') or doc.meta.get('dc.title') or doc.meta.get('dcterms.title') or doc.meta.get('og:title'),urljoin(base,doc.meta.get('canonical',base)),
                          stamp,description,doi=doc.meta.get('citation_doi') or
                          next((doc.meta[key][4:] for key in ('dc.identifier','dcterms.identifier')
                                if doc.meta.get(key,'').lower().startswith('doi:')),None)))
    if base.startswith('https://www.cleanplanet.co.jp/en/news/'):
        for href,label in doc.labels:
            match=re.search(r'([A-Z][a-z]+ \d{1,2}, 20\d{2})$',label)
            target=urljoin(base,href)
            if match and target.startswith('https://www.cleanplanet.co.jp/') and target.lower().endswith('.pdf'):
                out.append(record(label[:match.start()].strip(),target,match[1]))
    if re.match(r'https://(?:www\.)?rscf\.ru/news/found/[^/?]+/',base):
        text=' '.join(' '.join(doc.text).split())
        months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
        match=re.search(r'(\d{1,2}) ('+'|'.join(months)+r'), (20\d{2}) (\d\d:\d\d)',text)
        if not out and match and doc.meta.get('og:title'):
            stamp=f'{match[3]}-{months.index(match[2])+1:02}-{int(match[1]):02}T{match[4]}:00+03:00'
            out.append(record(doc.meta['og:title'],base,stamp,doc.meta.get('og:description','')))
    children = [urljoin(base,v) for v in doc.feeds]
    pattern=r'(?i)news|press|grant|funding|konkurs|competition|/20\d\d/|/issues?/|/article/|proceedings|/page/|PAGEN_\d+|mis-rt|/thread/'
    links=[urljoin(base,v) for v in doc.links if re.search(pattern,v)]
    if re.fullmatch(r'(?:www\.)?rscf\.ru',urlsplit(base).hostname or '') and urlsplit(base).path.rstrip('/')=='/news/found':
        articles = [link for link in links if re.search(r'/news/found/[^/?]+/?$',urlsplit(link).path)]
        # The archive begins with navigation and general press releases.
        # Inspect scientific calls and result announcements within the same request budget.
        articles.sort(key=lambda link: not bool(re.search(r'konkurs|priem-zayav|velikhov|megagrant',link,re.I)))
        links = articles + links
    children += links if historical else list(dict.fromkeys(links))[:16]
    return out,children,'HTML'
