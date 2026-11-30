"""4.4 synthetic browser check: actual uncapped output at four viewport widths."""
import argparse,json,tempfile
from unittest.mock import patch
from scripts import mosaic44
from pathlib import Path
from scripts import browser41,publication43,editorial43
from scripts.test_policy44 import issue,root,synthetic_art

def check_published_layout():
    """Check public files only, using the same browser/server as the existing smoke."""
    from scripts import news,art_library44
    from playwright.sync_api import sync_playwright
    import re
    date=re.search(r'data-issue-date="(\d{4}-\d{2}-\d{2})"',(news.ROOT/'index.html').read_text())[1]
    expected=len(mosaic44.from_overview((news.ROOT/'index.html').read_text()));checks=0
    class Silent(browser41.SimpleHTTPRequestHandler):
        def log_message(self,*args):pass
    server=browser41.ThreadingHTTPServer(('127.0.0.1',0),browser41.partial(Silent,directory=str(news.ROOT)))
    browser41.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser=browser41.launch_browser(playwright);page=browser.new_page()
            for width in (320,390,768,1440):
                page.set_viewport_size({'width':width,'height':1000})
                for path in ('/','/archive/','/art/','/art/impressionism/',f'/issues/{date}/'):
                    response=page.goto(f'http://127.0.0.1:{server.server_port}'+path,wait_until='networkidle')
                    assert response.status==200,(path,'HTTP')
                    assert not page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),(width,path,'overflow')
                    assert page.locator('link[rel="icon"]').count()==2
                    if path in ('/',f'/issues/{date}/'):
                        assert page.locator('.art-tile').count()==expected
                        menu=page.locator('.issue-menu');assert menu.locator('li').count()==expected
                        summary=menu.locator('summary');summary.focus();summary.press('Enter');assert menu.get_attribute('open') is not None
                        assert not page.evaluate('document.documentElement.scrollWidth>innerWidth+1')
                        page.keyboard.press('Escape');assert menu.get_attribute('open') is None
                        summary.click();page.mouse.click(width-2,990);assert menu.get_attribute('open') is None
                        assert 'На первой полосе' not in page.locator('main').inner_text()
                    if path=='/archive/':
                        assert 'Выпуск 387 News' not in page.locator('main').inner_text()
                        assert 'Обзор выпуска' not in page.locator('main').inner_text()
                        assert page.locator('.archive-edition').first.locator('article').count()==expected
                    if path=='/art/':assert page.locator('.art-category,.art-empty').count()==len(art_library44.GENRES)
                    if path.startswith('/art/'):
                        page.locator('img').evaluate_all('(ns)=>ns.slice(0,8).forEach(n=>n.loading="eager")')
                        page.wait_for_function('Array.from(document.images).slice(0,8).every(i=>i.complete&&i.naturalWidth>0)')
                        assert page.locator('img').evaluate_all('(ns)=>ns.slice(0,8).every(i=>Math.abs(i.width/i.height-i.naturalWidth/i.naturalHeight)<.04)')
                    checks+=1
            browser.close()
    finally:server.shutdown();server.server_close()
    return {'checks':checks,'widths':[320,390,768,1440],'articles':expected,'provider_requests':0}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--published-layout',action='store_true');args=parser.parse_args()
    if args.published_layout:
        report=check_published_layout();Path(args.output).write_text(json.dumps(report,indent=2)+'\n');print('[browser44-layout] '+json.dumps(report));return
    with tempfile.TemporaryDirectory() as temp,tempfile.TemporaryDirectory() as shots:
        target=root(temp);s=issue(20,12);s['brief_policy_revision']=2;s['light43']['records'][0]['light_kind']='source_report'
        for row in s['candidates']:
            row['article']['teaser']=row['article'].get('teaser') or 'Краткая аннотация: '+row['article']['title']
            row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        for row,language in zip(s['candidates'],['ru','en','de','fr',None,'es','it','zh-Hans']):
            row['source']['language']=language
            row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        row=s['candidates'][0]
        row['source']['title']+=' '+'НепереносимоеНазваниеИсточника'*8
        row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        # Keep full-body/long-word stress in the current reader, not just a legacy suite.
        row=s['candidates'][-1]
        row['article']['title']='НепереносимыйДлинныйЗаголовок'*7
        row['article']['blocks'].append({'kind':'paragraph','text':'Подробное учебное объяснение. '*500+'НепереносимоеУчебноеСлово'*20})
        row['checks']['final43']['input_hash']=editorial43.fingerprint(row)
        with patch.dict(mosaic44.CONFIG,magazine_front_from=s['date']):
            synthetic_art(s);publication43.build(s,target)
        report=browser41.check(target,s['date'],shots,expected_count=20,viewports=(320,390,768,1024,1440),check_overview=True)
        report.update(policy_version='4.4',main_articles=20,light_notes=12,synthetic=True)
    Path(args.output).write_text(json.dumps(report,indent=2)+'\n');print('[browser44-synthetic] '+json.dumps(report))
if __name__=='__main__':main()
