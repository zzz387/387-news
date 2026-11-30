import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
from unittest.mock import patch, MagicMock
try:
    from scripts import publication as pub, site_checks as check
except ImportError:
    import publication as pub
    import site_checks as check

class PublicSiteTests(unittest.TestCase):
    def test_typographic_icons_menu_and_public_package(self):
        from scripts import news,source_dom41
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'site';root.mkdir();news.copy_icons(root)
            page=news.icons('<html><head></head><body>'+news.navigation(articles=[{'title':'Один','slug':'one'},{'title':'Два','slug':'two'}],date='2026-11-30')+'</body></html>')
            self.assertEqual(page.count('href="/favicon.svg"'),1)
            doc=source_dom41.Document();doc.feed(page)
            self.assertEqual(sum(n.tag=='li' for n in doc.root.all()),2)
            with Image.open(root/'favicon.ico') as icon:self.assertEqual(icon.ico.sizes(),{(16,16),(32,32),(48,48)})
            with Image.open(root/'apple-touch-icon.png') as icon:self.assertEqual(icon.size,(180,180))
            check.package(root,Path(temp)/'package')
            self.assertTrue((Path(temp)/'package/favicon.svg').is_file())

    def test_archive_keeps_legacy_links_and_real_teasers(self):
        from scripts import news
        with tempfile.TemporaryDirectory() as temp,patch.object(news,'ROOT',Path(temp)):
            issue=Path(temp)/'issues/2026-11-30';issue.mkdir(parents=True)
            (issue/'index.html').write_text('<main data-issue-number="37"><article class="toc"><h3><a href="/issues/2026-11-30/articles/one/index.html">Реальный заголовок</a></h3><p>Опубликованная аннотация</p></article></main>')
            page=news.render_archive()
            self.assertIn('№037 · 30 ноября 2026',page);self.assertIn('Опубликованная аннотация',page)
            self.assertIn('/articles/one/',page);self.assertNotIn('/articles/index.html/',page)
            self.assertNotIn('Выпуск 387 News',page);self.assertIn('Читать →',page)

    def test_static_delivery_is_verified_without_touching_archived_articles(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'assets').mkdir();(root/'assets/style.css').write_text('body{}\n')
            with patch.object(check,'fetch',return_value='body{}\n'):check.check_assets(root)
            with patch.object(check,'fetch',return_value='old{}\n'),self.assertRaisesRegex(RuntimeError,'PUBLIC_ASSET_CHANGED'):check.check_assets(root)
            with patch.object(check,'check_site',return_value={'https':'verified'}),patch.object(check,'fetch',return_value='old{}\n'),self.assertRaisesRegex(RuntimeError,'PUBLIC_ASSET_CHANGED'):
                check.check_delivery(root=root)
            for name in ('mosaic.css','mosaic.js'):
                (root/'assets'/name).write_text('new asset')
                with patch.object(check,'fetch',side_effect=lambda url:'body{}\n' if url.endswith('style.css') else 'old asset'),self.assertRaisesRegex(RuntimeError,'PUBLIC_ASSET_CHANGED'):
                    check.check_assets(root)
                (root/'assets'/name).unlink()
            date='2026-11-18';key='a'*64;data=b'RIFFxxxxWEBPimage';folder=root/'assets/illustrations'/date;folder.mkdir(parents=True)
            (folder/(key+'.webp')).write_bytes(data)
            manifest=folder/'manifest.json';manifest.write_text(json.dumps({'date':date,'images':{key:{'path':f'assets/illustrations/{date}/{key}.webp','sha256':check.publication_hash(data),'width':1,'height':1}}}))
            (root/'index.html').write_text(f'<section class="art-front" data-issue-date="{date}">')
            response=MagicMock();response.__enter__.return_value=response;response.status=200;response.read.return_value=data
            with patch.object(check,'fetch',side_effect=lambda url:'body{}\n' if url.endswith('.css') else manifest.read_text()),patch.object(check,'urlopen',return_value=response):
                check.check_assets(root)
                response.read.return_value=b'old image'
                with self.assertRaisesRegex(RuntimeError,'PUBLIC_ILLUSTRATION_CHANGED'):check.check_assets(root)
    def test_direct_file_and_module_use_local_policy44_package(self):
        root=Path(__file__).resolve().parents[1]
        code="import runpy; m=runpy.run_path(%r); from scripts import policy44; assert policy44.__file__.startswith(%r)" % (str(root/'scripts/site_checks.py'),str(root))
        with tempfile.TemporaryDirectory() as cwd:
            result=subprocess.run([sys.executable,'-I','-c',code],cwd=cwd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(subprocess.run([sys.executable,'-m','scripts.site_checks','--help'],cwd=root,capture_output=True).returncode,0)

    def test_late_retry_checks_current_home_and_requested_archive(self):
        home='<html data-policy-version="4.4" data-issue-date="2026-11-13">'
        with patch.object(check,'fetch',return_value=home),patch.object(check,'check_v43') as current,patch.object(check,'check_archived',return_value={'issue_date':'2026-11-12'}) as archived:
            self.assertEqual(check.check_site(expected_date='2026-11-12')['homepage_date'],'2026-11-13')
            current.assert_called_once_with('https://387.su',home,'2026-11-13')
            archived.assert_called_once_with('https://387.su','2026-11-12')
        with patch.object(check,'fetch',return_value=home),patch.object(check,'check_v43',side_effect=RuntimeError('PUBLIC_CONTENT_CHANGED')):
            with self.assertRaisesRegex(RuntimeError,'PUBLIC_CONTENT_CHANGED'):check.check_site(expected_date='2026-11-12')
    def test_public_projection_excludes_private_dossiers_and_nested_context(self):
        state={'date':'2026-10-26','articles':{},'sources':[{'id':'S1','url':'https://example.org/fact','title':'Public document','published':'2026','evidence':'PRIVATE-RESEARCH'}], 'dossiers':{'secret':'PRIVATE-DOSSIER'}}
        for i in range(8):
            state['articles'][str(i)]={'title':f'Final article {i}','teaser':'Final approved teaser','source_ids':['S1'],
                'category':'Семья','kind':'очерк','word_count':560,
                'paragraphs':[{'heading':'Public heading','text':'Final approved paragraph','_private':'PRIVATE-NESTED'}],
                '_editorial_context':'PRIVATE-PROFILE'}
        result=pub.public_issue(state,2)
        self.assertNotIn('PRIVATE-',json.dumps(result))
        self.assertNotIn('PRIVATE-',pub.markdown(result))
        self.assertEqual(len(result['articles']),8)
        self.assertEqual(result['sources']['S1']['url'],'https://example.org/fact')

    def test_package_excludes_repository_and_working_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'source'; root.mkdir()
            (root/'index.html').write_text('<html>Public homepage</html>')
            (root/'.git').mkdir(); (root/'.git/config').write_text('Do not copy credentials')
            (root/'scripts').mkdir(); (root/'scripts/private.py').write_text('Do not serve internal code')
            (root/'art').mkdir();(root/'art/index.html').write_text('<html>Public museum library</html>')
            destination=check.package(root,Path(directory)/'public')
            self.assertTrue((destination/'art/index.html').exists())
            self.assertTrue((destination/'index.html').exists())
            self.assertFalse((destination/'.git').exists())
            self.assertFalse((destination/'scripts').exists())

    def test_package_refuses_encrypted_drafts_inside_public_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'source'; (root/'issues').mkdir(parents=True)
            (root/'issues/news-draft.enc').write_bytes(b'not-a-real-private-draft')
            with self.assertRaises(RuntimeError): check.package(root,Path(directory)/'public')

    def website(self):
        date='2026-10-26'
        data={'date':date,'articles':[]}
        pages={'https://387.su/': '', 'https://387.su/archive/':'Archive',f'https://387.su/issues/{date}/':'Overview'}
        for i in range(8):
            slug=f'article-{i}'
            body=' '.join(f'word{j}' for j in range(1100 if i<2 else 560))
            data['articles'].append({'slug':slug,'long':i<2,'word_count':check.news.count_words(body)})
            path=f'/issues/{date}/articles/{slug}/'
            pages['https://387.su/']+=f'<a href="{path}">Article</a>'
            pages['https://387.su'+path]='<meta name="viewport"><div class="article-body"><p>'+body+'</p></div>'
        pages[f'https://387.su/issues/{date}/issue.json']=json.dumps(data)
        return pages

    def test_https_monitor_checks_all_eight_complete_articles(self):
        pages=self.website()
        with patch.object(check,'fetch',side_effect=pages.__getitem__) as request:
            result=check.check_site(expected_date='2026-10-26')
        self.assertEqual(result['articles'],8)
        self.assertEqual(request.call_count,12)

    def test_monitor_accepts_existing_relative_article_links(self):
        pages=self.website()
        pages['https://387.su/']=pages['https://387.su/'].replace('href="/issues/','href="issues/')
        with patch.object(check,'fetch',side_effect=pages.__getitem__):
            self.assertEqual(check.check_site()['articles'],8)

    def test_https_monitor_refuses_stale_or_truncated_issue(self):
        pages=self.website()
        with patch.object(check,'fetch',side_effect=pages.__getitem__):
            with self.assertRaisesRegex(RuntimeError,'still shows'): check.check_site(expected_date='2026-10-27')
        pages['https://387.su/issues/2026-10-26/articles/article-0/']='<meta name="viewport"><div class="article-body"><p>Truncated</p></div>'
        with patch.object(check,'fetch',side_effect=pages.__getitem__):
            with self.assertRaisesRegex(RuntimeError,'truncated'): check.check_site(expected_date='2026-10-26')
        with self.assertRaisesRegex(RuntimeError,'HTTPS'): check.check_site('http://387.su')

class DeploymentRetryTests(unittest.TestCase):
    def test_retry_does_not_rewrite_archive_and_refuses_changed_draft(self):
        import copy
        import shutil
        from datetime import datetime
        try:
            from scripts import staged_news as stage
            from scripts.test_editorial31 import article
        except ImportError:
            import staged_news as stage
            from test_editorial31 import article
        state={'date':'2020-01-01','stage':'audited','audit_passed':True,'articles':{},'sources':[]}
        for i in range(8):
            a=article(long=i<2,idx=i+1); a['slug']=f'retry-{i}'
            a['_private_context']='PRIVATE-EDITORIAL-CONTEXT'
            state['articles'][str(i)]=a
            state['sources'].append({'id':f'S{i+1:03d}','url':f'https://example.org/{i}',
                'title':'Public source','published':'2019','evidence':'PRIVATE-RESEARCH'})
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('assets','archive','issues'):
                shutil.copytree(stage.ROOT/name,root/name)
            release=datetime.fromisoformat(state['date']+'T06:00:00').replace(tzinfo=stage.TZ)
            stage._assemble(state,release,root)
            manifest=(root/'issues/2020-01-01/issue.json').read_text()
            markdown=(root/'issues/2020-01-01/issue.md').read_text()
            self.assertNotIn('PRIVATE-',manifest+markdown)
            before={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            with patch.object(stage,'ROOT',root), patch.object(stage.news,'ROOT',root), patch.dict('os.environ',{'GITHUB_REF_NAME':'main','NEWS_RELEASE_APPROVED':'true'}):
                self.assertTrue(stage.render(state,False))
                changed=copy.deepcopy(state); changed['articles']['0']['paragraphs'][0]['text']+=' Changed fact'
                with self.assertRaisesRegex(RuntimeError,'refusing overwrite'): stage.render(changed,False)
            after={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
            self.assertEqual(before,after)
