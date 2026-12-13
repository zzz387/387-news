"""A compact, deterministic home view of an immutable published overview."""
import re


def art_navigation(page):
    from scripts import news
    if (news.ROOT/'studio/index.html').is_file() and 'href="/studio/"' not in page:
        page=page.replace('href="/archive/">Архив</a>','href="/archive/">Архив</a><a href="/studio/">Фотостудии</a>',1)
    if not (news.ROOT/'art/index.html').is_file():return page
    if 'href="/art/"' not in page:page=page.replace('href="/archive/">Архив</a>','href="/archive/">Архив</a><a href="/art/">Искусство</a>',1)
    return page

def compact(page):
    page=page.replace('<body>','<body class="edition-compact">',1)
    page=re.sub(r'<div class="mast-top">.*?</div>','',page,count=1,flags=re.S)
    page=re.sub(r'<div class="motto">.*?</div>','',page,count=1,flags=re.S)
    page=re.sub(r'<section class="front-intro">.*?</section>','<h1 class="visually-hidden">Обзор номера</h1>',page,count=1,flags=re.S)
    return page


def legacy_homepage(overview,date):
    return art_navigation(compact(overview)).replace('href="https://387.su/issues/'+date+'/"','href="https://387.su/"',1)

def homepage(overview,date):
    page=legacy_homepage(overview,date)
    if 'data-policy-version="4.4"' not in page:return page
    from scripts import mosaic44,brief_selection44,publication43
    page=mosaic44.enhance(page,date)
    # Current home can improve while its historical overview remains byte-identical.
    from scripts.source_dom41 import Document
    doc=Document();doc.feed(page);items=[]
    for node in doc.root.all():
        if node.tag!='article' or 'light-item' not in node.attrs.get('class','').split():continue
        nodes=list(node.all());link=next((n for n in nodes if n.tag=='a' and n.attrs.get('href','').startswith('http')),None)
        if not link:continue
        title=next((n.text() for n in nodes if n.tag=='h3'),'')
        body=next((n.text() for n in nodes if n.tag=='p' and not n.attrs.get('class')),'')
        label=next((n.text() for n in nodes if 'light-kind' in n.attrs.get('class','').split()),'')
        kind={'Из материалов источника':'source_report','Короткая новость':'news','Исторический факт':'historical_fact','Необычный факт':'unusual_fact'}.get(label,'unusual_fact')
        attribution=next((n.text() for n in nodes if 'light-source' in n.attrs.get('class','').split()),'')
        stamp=re.search(r'\d{4}-\d{2}-\d{2}(?:T[0-9:.+Z-]+)?',attribution)
        foreign=any(n.tag=='a' and n.text()=='На русском' for n in nodes)
        items.append({'kind':kind,'title':title,'text':body,'source':{'url':link.attrs['href'],'publisher':link.text(),'published':stamp[0] if stamp else '', 'language':None if foreign else 'ru'}})
    if items:
        selected=brief_selection44.select(items)
        page=re.sub(r'<section id="light-news".*?</section>',lambda _:publication43.render_light(selected),page,count=1,flags=re.S)
    return page


def rebuild_public(root=None):
    """Presentation-only rebuild from published files. No provider or checkpoint access."""
    import hashlib,json
    from pathlib import Path
    from scripts import news,art_library44,mosaic44,publication43
    root=Path(root or news.ROOT);previous=news.ROOT;news.ROOT=root
    digest=lambda data:hashlib.sha256(data).hexdigest()
    def payload(page):
        page=re.sub(r'<head>.*?</head>','',page,flags=re.S)
        return re.sub(r'<nav class="topics wrap"[^>]*>.*?</nav>','',page,flags=re.S)
    article_pages={p:payload(p.read_text()) for p in (root/'issues').glob('*/articles/*/index.html')}
    protected={p:digest(p.read_bytes()) for folder,pattern in (('issues','*.md'),('assets','*.webp')) for p in (root/folder).rglob(pattern)}
    registry=art_library44.load(root);metadata=json.dumps(registry,sort_keys=True,ensure_ascii=False)
    current=re.search(r'data-issue-date="(\d{4}-\d{2}-\d{2})"',(root/'index.html').read_text())[1]
    try:
        for folder in ('issues','art','archive'):
            for file in (root/folder).rglob('*.html'):
                page=file.read_text();relative=file.relative_to(root).as_posix()
                context='art-index' if relative=='art/index.html' else 'art-genre' if relative.startswith('art/') else 'news'
                file.write_text(news.with_navigation(news.icons(page),context))
        for file,before in article_pages.items():
            if payload(file.read_text())!=before:raise RuntimeError('LAYOUT_ARTICLE_CONTENT_CHANGED')
        issue=root/'issues'/current/'index.html';page=issue.read_text();articles=mosaic44.from_overview(page)
        issue.write_text(mosaic44.enhance(page,current,root))
        art_library44.render(root,registry)
        if json.dumps(art_library44.load(root),sort_keys=True,ensure_ascii=False)!=metadata:raise RuntimeError('LAYOUT_ART_METADATA_CHANGED')
        for file in (root/'issues').glob('*/release.json'):
            data=json.loads(file.read_text());folder=file.parent
            for slug,hashes in data.get('pages',{}).items():hashes['html']=digest((folder/'articles'/slug/'index.html').read_bytes())
            data['overview_hash']=digest((folder/'index.html').read_bytes())
            data['homepage_hash']=digest(homepage((folder/'index.html').read_text(),folder.name).encode())
            file.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
        (root/'index.html').write_text(homepage(issue.read_text(),current))
        (root/'archive/index.html').write_text(news.render_archive())
        if any(digest(p.read_bytes())!=before for p,before in protected.items()):raise RuntimeError('LAYOUT_PROTECTED_ASSET_CHANGED')
        news.validate_local_links(list(root.rglob('*.html')))
        for file in (root/'issues').glob('*/release.json'):
            publication43.validate(root,file.parent.name,allow_missing_art=True)
        return {'date':current,'articles':len(articles),'article_pages_preserved':len(article_pages),'categories':len(art_library44.GENRES),'provider_requests':0}
    finally:news.ROOT=previous


def verify_public(base='https://387.su'):
    """Read only public HTTPS output, including byte-exact root icons."""
    import hashlib,json
    from pathlib import Path
    from urllib.request import Request,urlopen
    from scripts import news,site_checks,mosaic44,source_dom41
    pages={p:site_checks.fetch(base+p) for p in ('/','/archive/','/art/','/art/impressionism/')}
    for page in pages.values():
        if not all('href="/'+n+'"' in page for n in ('favicon.svg','favicon.ico','apple-touch-icon.png')):raise RuntimeError('PUBLIC_FAVICON_LINK_MISSING')
    home=pages['/'];articles=mosaic44.from_overview(home);doc=source_dom41.Document();doc.feed(home)
    menus=[n for n in doc.root.all() if n.tag=='details' and 'issue-menu' in n.attrs.get('class','').split()]
    if len(menus)!=1 or sum(n.tag=='li' for n in menus[0].all())!=len(articles):raise RuntimeError('PUBLIC_ARTICLE_MENU_COUNT')
    if 'На первой полосе' in home:raise RuntimeError('PUBLIC_VISIBLE_FRONT_HEADING')
    if 'Выпуск 387 News' in pages['/archive/'] or 'Обзор выпуска' in pages['/archive/']:raise RuntimeError('PUBLIC_ARCHIVE_LABEL')
    if 'class="art-previews"' not in pages['/art/']:raise RuntimeError('PUBLIC_ART_PREVIEWS_MISSING')
    for name in ('favicon.svg','favicon.ico','apple-touch-icon.png'):
        with urlopen(Request(base+'/'+name,headers={'User-Agent':'387-News-Layout-Health/1.0'}),timeout=20) as response:
            actual=response.read(100001)
            if response.status!=200 or hashlib.sha256(actual).digest()!=hashlib.sha256((news.ROOT/name).read_bytes()).digest():raise RuntimeError('PUBLIC_FAVICON_CHANGED')
    result={'https':'verified','cards':len(articles),'menu_items':len(articles),'favicons':3,'provider_requests':0}
    print('[layout-health] '+json.dumps(result));return result


if __name__=='__main__':
    import argparse,json
    parser=argparse.ArgumentParser();mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--rebuild',action='store_true');mode.add_argument('--verify-public',action='store_true');args=parser.parse_args()
    if args.rebuild:print('[layout-rebuild] '+json.dumps(rebuild_public()))
    else:verify_public()
