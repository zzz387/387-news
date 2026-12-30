"""Offline regression for public collection, accumulation and Pages projection."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import site_checks
from scripts.lenr import monitor, network, parse, publish

RSS = b'''<rss><channel><item><title>Cold fusion replication report</title>
<link>https://example.org/report?utm_source=x</link><pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate>
<description>Independent replication of a reported result. The authors describe the calorimetry controls and the measured uncertainty.</description></item></channel></rss>'''


class Fixture:
    requests = 0

    def get(self, loc, headers):
        self.requests += 1
        return loc,200,{'content-type':'application/rss+xml'},RSS


class LenrTests(unittest.TestCase):
    def test_import_and_topic_boundaries(self):
        data = monitor.registry()
        self.assertTrue(data['sources'])
        self.assertTrue(data['reference_hosts'])
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'registry.json'
            extended={**data,'sources':data['sources']+[dict(source_id='EXTENSION-TEST')],
                      'reference_hosts':data['reference_hosts']+[dict(host_group='example.test')]}
            path.write_text(json.dumps(extended))
            with patch.object(monitor,'REGISTRY',path):
                self.assertEqual(monitor.registry(),extended)
        for title, expected in [('常温核融合','A'),('Fusion froide','A'),('Lattice confinement fusion','B'),
                                ('Adobe ColdFusion server','?'),('ITER and metal hydrides','?')]:
            self.assertEqual(monitor.relevance(dict(title=title,description=''),data),None if expected=='?' else expected)

    def test_adapters_keep_real_dates_and_strip_markup(self):
        rows,_,method=parse.parse(RSS,'https://example.org/feed','application/rss+xml')
        self.assertEqual((method,rows[0]['date'][:10]),('RSS','2026-12-14'))
        rows,_,method=parse.parse(b'[{"title":{"rendered":"<b>Research</b>"},"link":"https://example.org/a","date":"2026-12-14"}]',
                                  'https://example.org/api','application/json')
        self.assertEqual((method,rows[0]['title']),('API','Research'))
        body=b'<script type="application/ld+json">{"headline":"Research","datePublished":"2026-12-14"}</script>'
        self.assertEqual(parse.parse(body,'https://example.org/a','text/html')[0][0]['date'][:10],'2026-12-14')
        self.assertEqual(parse.parse(b'<urlset><url><loc>https://example.org/a</loc></url></urlset>',
                                     'https://example.org/map.xml','text/xml')[1],['https://example.org/a'])
        with self.assertRaises(ValueError):
            parse.parse(b'<!DOCTYPE x><rss/>','https://example.org/feed','text/xml')

    def test_unsafe_targets_rejected(self):
        for target in ('http://example.org','https://127.0.0.1/','https://localhost/a',
                       'https://user:pass@example.org/','https://example.org:81/',
                       'https://example.org/path?token=private'):
            with self.subTest(target=target),self.assertRaises(network.FetchError):
                network.url(target)
        client=network.Client()
        with patch.object(network.socket,'getaddrinfo',return_value=[(0,0,0,'',('10.0.0.3',443))]):
            with self.assertRaisesRegex(network.FetchError,'NON_PUBLIC_ADDRESS'):
                client.request('https://example.org/',{})

    def test_shared_channel_and_repeated_cycle(self):
        rows=[dict(source_id=s,name=s,url='https://example.org/feed',stage='READY_TO_TEST') for s in ('one','two')]
        with tempfile.TemporaryDirectory() as temp,patch.object(monitor,'source_rows',return_value=rows):
            path=Path(temp)/'state.json'
            client=Fixture()
            now=datetime(2026,12,16,tzinfo=timezone.utc)
            first=monitor.collect(path,client,now)
            self.assertEqual(client.requests,1)
            self.assertFalse(first['items'])
            self.assertEqual(len(first['metadata_queue']),1)
            uid,queued=next(iter(first['metadata_queue'].items()))
            self.assertEqual(queued['discovery_sources'],['one','two'])
            self.assertEqual(first['metadata_evidence'][uid]['status'],'EVIDENCE_READY')
            self.assertEqual(first['cycles'][-1]['duplicates'],1)
            second=monitor.collect(path,client,now)
            self.assertEqual(first['metadata_queue'],second['metadata_queue'])
            self.assertEqual(client.requests,1)

    def test_renewable_audit_route_enables_previously_manual_source(self):
        rows=[dict(source_id='one',name='Rated source',url='https://example.org/',stage='MANUAL')]
        with tempfile.TemporaryDirectory() as temp,patch.object(monitor,'source_rows',return_value=rows):
            path=Path(temp)/'state.json'
            verified=dict(current_status='DIRECT',primary_route=dict(endpoint='https://example.org/feed'))
            path.write_text(json.dumps(dict(items={},sources={},channels={},cycles=[],
                route_audit=dict(results={'one':verified}))))
            client=Fixture()
            state=monitor.collect(path,client,datetime(2026,12,16,tzinfo=timezone.utc),source_id='one')
            self.assertEqual(state['sources']['one']['verified_endpoint'],'https://example.org/feed')
            self.assertTrue(state['sources']['one']['active'])
            self.assertFalse(state['items'])

    def test_verified_osti_catalogue_can_have_no_new_topic_records(self):
        endpoint='https://www.osti.gov/api/v1/records?search=example'
        rows=[dict(source_id='OSTI',name='OSTI',url='https://www.osti.gov/',stage='MANUAL')]
        proof=dict(endpoint=endpoint,scope='repository',identity='osti.gov',
                   article_path=r'/biblio/\d+',adapter='API')
        verified=dict(current_status='BIBLIOGRAPHIC',primary_route=proof)
        body=json.dumps([dict(osti_id='12345',title='Unrelated paper',publication_date='2026-12-15')]).encode()
        with tempfile.TemporaryDirectory() as temp,patch.object(monitor,'source_rows',return_value=rows):
            path=Path(temp)/'state.json'
            path.write_text(json.dumps(dict(items={},sources={},channels={},cycles=[],
                route_audit=dict(results={'OSTI':verified}))))
            client=Fixture()
            with patch.object(client,'get',return_value=(endpoint,200,{'content-type':'application/json'},body)) as get:
                state=monitor.collect(path,client,datetime(2026,12,16,tzinfo=timezone.utc),source_id='OSTI')
            get.assert_called_once_with(endpoint,{'Accept':'application/json'})
            self.assertEqual(state['sources']['OSTI']['code'],'NO_NEW_ITEMS')
            self.assertTrue(state['sources']['OSTI']['active'])
            self.assertFalse(state['items'])

    def test_emergency_page_has_only_download_links_in_the_recovered_snapshot(self):
        body = ('<a href="/adm/lenr-coverage.json">Coverage</a> · '
                '<a href="/adm/lenr-recovery-v2.xlsx" download>Recovery</a> · '
                '<a href="/lenr/">LENR</a>')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'adm').mkdir()
            (root/'adm/lenr-coverage.json').touch()
            result = publish.available_diagnostic_downloads(body,root)
        self.assertIn('href="/adm/lenr-coverage.json"',result)
        self.assertIn('href="/lenr/"',result)
        self.assertIn('Recovery',result)
        self.assertNotIn('lenr-recovery-v2.xlsx',result)

    def test_public_projection_and_packaging(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'root';root.mkdir()
            (root/'index.html').write_text('<html><body>Main</body></html>')
            (root/'favicon.svg').write_text('<svg/>')
            (root/'assets').mkdir()
            for file in ('style.css','lenr.css','lenr.js','lenr-sources.js','lenr-editor.js'):
                (root/'assets'/file).touch()
            publish.render(root,{})
            output=site_checks.package(root,Path(temp)/'public')
            for path in ('lenr/index.html','lenr/grants/index.html','adm/index.html'):
                self.assertIn('noindex, nofollow',(output/path).read_text())
            self.assertNotIn('/lenr/',(output/'index.html').read_text())
            self.assertFalse((output/'config').exists())

    def test_retrospective_keeps_publication_date_and_resumes_cursor(self):
        from datetime import date
        from scripts.lenr import backfill
        body = b'<rss><channel><item><title>Cold fusion replication report</title><link>https://example.org/study</link><pubDate>Mon, 14 Dec 2025 10:00:00 GMT</pubDate><description>Summary from the source.</description></item></channel></rss>'
        calls = []

        class ArchiveClient:
            requests = 0

            def get(self, loc):
                calls.append(loc)
                self.requests += 1
                return loc,200,{'content-type':'application/rss+xml'},body

        source = {'source_id':'fixture','endpoint':'https://example.org/feed'}
        with tempfile.TemporaryDirectory() as temp,patch.object(backfill,'initial_sources',return_value=[source]):
            path=Path(temp)/'state.json'
            left,right=date(2025,1,1),date(2025,12,31)
            backfill.backfill(path,left,right,client=ArchiveClient(),group='fixture')
            state=json.loads(path.read_text())
            self.assertFalse(state['items'])
            self.assertEqual(next(iter(state['metadata_queue'].values()))['date'][:10],'2025-12-14')
            self.assertEqual(state['backfill']['coverage']['2025']['fixture']['status'],'partial')
            backfill.backfill(path,left,right,client=ArchiveClient(),group='fixture')
            self.assertEqual(len(calls),1)
            self.assertEqual(len(json.loads(path.read_text())['metadata_queue']),1)

    def test_long_archives_and_api_continuations(self):
        from scripts.lenr.backfill import next_pages
        site='https://example.org/'
        for kind,body in [('text/xml','<sitemapindex>'+''.join(f'<sitemap><loc>{site}{i}</loc></sitemap>' for i in range(90))+'</sitemapindex>'),
                          ('text/html',''.join(f'<a href="/news/{i}">Report</a>' for i in range(90)))]:
            self.assertEqual(len(parse.parse(body.encode(),site,kind,historical=True)[1]),90)
        for loc,body,fragment in [
            ('https://api.openalex.org/works',{'meta':{'next_cursor':'next123'}},'cursor=next123'),
            ('https://api.datacite.org/dois',{'links':{'next':'https://api.datacite.org/dois?page=2'}},'page=2'),
            ('https://ntrs.nasa.gov/api/citations/search',{'stats':{'total':52}},'page.from=50'),
            ('https://api.crossref.org/works',{'message':{'next-cursor':'abc'}},'cursor=abc')]:
            nxt,complete=next_pages(loc,loc,{},json.dumps(body).encode(),'API',50)
            self.assertFalse(complete)
            self.assertIn(fragment,nxt[0])

    def test_snapshot_integrity_and_import(self):
        from scripts.lenr import archive,import_records
        state={'items':{}}
        article=dict(date='2025-03-01',title='Исследование',description='Описание опыта',
                     original_title='New study',source='JCMNS',type='Статья',tags=['Научные публикации'],
                     url='https://example.org/1',annotation_origin='CODEX_GPT',relevance='A')
        self.assertEqual(import_records.merge(state,[article,article]),1)
        self.assertEqual(import_records.merge(state,[article]),0)
        self.assertRaises(ValueError,import_records.merge,state,[dict(article,date='2025-02-31')])
        self.assertGreater(archive.stamp('2025-02-28T23:59:00Z'),archive.stamp('2025-03-01T00:01:00+03:00'))
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            publish.render(root,state)
            self.assertIn('?from=2025-03-01&amp;to=2025-03-31',(root/'lenr/index.html').read_text())
            data=root/'lenr/data'
            m=json.loads((data/'manifest.json').read_text())
            (data/'2025-03.json').write_text('[]')
            with self.assertRaises(ValueError):
                archive.validate(lambda p:(data/p).read_text(),m)

    def test_empty_jobs_and_http_permission(self):
        from scripts.lenr.backfill import reconcile
        bucket={'coverage':{},'jobs':{'x':dict(source='x',year='2025',queue=[],seen_urls=[],
                                             left='2025-01-01',right='2025-12-31')}}
        reconcile(bucket,{'x':{'source_id':'x','stage':'MANUAL'}})
        self.assertEqual(bucket['jobs']['x']['status'],'individual_review')
        self.assertTrue(bucket['jobs']['x']['finished'])
        self.assertRaises(network.FetchError,network.url,'http://127.0.0.1/',allow_http=True)
        self.assertEqual(network.url('http://example.org/p',allow_http=True),'http://example.org/p')

    def test_survey_counts_exclude_unvisited_jobs(self):
        rows={'a':dict(status='pending'),'b':dict(status='individual_review'),
              'c':dict(survey_status='READ',reviewed_metadata=2),'d':dict(errors=1,status='unavailable')}
        report=publish.research_summary(rows)
        self.assertEqual((report['attempted'],report['partial'],report['unavailable']),(2,1,1))

    def test_reviewed_doi_replaces_pending_catalogue_metadata(self):
        from scripts.lenr import backfill, import_records
        source={'source_id':'OA'}
        raw={'title':'Cold fusion replication report','publication_date':'2025-03-01',
             'doi':'https://doi.org/10.1000/foo','abstract':'Analysis of calorimetry',
             'id':'https://openalex.org/W123'}
        body=json.dumps({'results':[raw,dict(raw,doi=None)]}).encode()
        entries,_,_=parse.parse(body,'https://api.openalex.org/works','application/json')
        self.assertEqual([r['url'] for r in entries],['https://doi.org/10.1000/foo'])
        state={'items':{}}
        backfill.process(entries[0],source,monitor.registry(),state,{},{},dict(relevant=0),'2026-12-17')
        self.assertEqual(len(state['metadata_queue']),1)
        self.assertFalse(state['items'])
        article=dict(date='2025-03-01',title='Исследование',description='Описание опыта',
                     original_title=raw['title'],source='JCMNS',type='Статья',tags=['Научные публикации'],
                     url='https://example.org/1',annotation_origin='CODEX_GPT',relevance='A',doi='10.1000/foo')
        import_records.merge(state,[article])
        self.assertFalse(state['metadata_queue'])
        self.assertEqual(import_records.merge(state,[article]),0)
        self.assertIsNone(monitor.relevance(dict(title='Liquid epoxidized natural rubber (LENR)',description=''),monitor.registry()))

    def test_waiting_candidates_and_recheck_get_separate_slots(self):
        rows = [dict(source_id=sid,stage='QUALIFY',priority=priority)
                for sid,priority in [('p1','P1'),('p3','P3'),('old','P3'),('recent','P1'),('live','P3')]]
        states = {'old':{'checked':'2026-11-18'},'recent':{'checked':'2026-12-17'},
                  'live':{'active':True,'success':'2026-12-17'}}
        first = monitor.rotation(rows,states,'2026-12-18',1,1)
        self.assertEqual([row['source_id'] for row in first],['live','p1','old'])
        states['p1'] = {'checked':'2026-12-18','retry':'2026-12-19'}
        self.assertEqual(monitor.rotation(rows,states,'2026-12-18',1,1)[1]['source_id'],'p3')

    def test_reconciled_directory_and_spreadsheet(self):
        from zipfile import ZipFile
        from scripts.lenr import sources
        data = monitor.registry()
        rows = monitor.source_rows(data)
        self.assertEqual(sum(sources.host(r.get('url'))=='rscf.ru' for r in rows),1)
        state={'items':{'id':dict(source='FUND-RSF',date='2026-01-03')}}
        sources.canonicalize(state,sources.publisher_registry()[1])
        self.assertEqual(state['items']['id']['source'],'RSF')
        self.assertEqual(state['items']['id']['legacy_source'],'FUND-RSF')
        catalog=sources.directory(rows,data['reference_hosts'],list(state['items'].values()),{})
        self.assertFalse(any('code' in item for item in catalog['sources']))
        self.assertEqual(next(r for r in catalog['sources'] if r['id']=='RSF')['year2026'],1)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)
            sources.export(path,catalog)
            with ZipFile(path/'sources.xlsx') as workbook:
                self.assertIn('Российский научный фонд',workbook.read('xl/worksheets/sheet1.xml').decode())

    def test_legacy_https_upgrade_still_applies_url_validation(self):
        self.assertEqual(monitor.channel_url('http://example.org/news', '2025-01-01'),'https://example.org/news')
        for address in ('http://127.0.0.1/', 'http://user:pass@example.org/', 'http://example.org/?token=value'):
            with self.assertRaises(network.FetchError):
                monitor.channel_url(address,'2025-01-01')

    def test_rsf_prioritizes_calls_past_navigation_and_press_releases(self):
        base='https://rscf.ru/news/found/'
        links=[f'<a href="/news/found/press-{i}/">Пресс-релиз</a>' for i in range(20)]
        links.append('<a href="/news/found/konkurs-novye-materialy/">Конкурс</a>')
        rows, children, method=parse.parse(''.join(links).encode(),base,'text/html')
        self.assertEqual(children[0],base+'konkurs-novye-materialy/')

    def test_rsf_funding_articles_are_not_open_calls_by_association(self):
        source=dict(source_id='RSF',funding_channel=True)
        description='Грантовый конкурс научных исследований'
        self.assertFalse(monitor.grant_candidate(dict(title='РНФ провел круглый стол',description=description),source))
        self.assertTrue(monitor.grant_candidate(dict(title='РНФ объявляет конкурс научных исследований',description=description),source))

    def test_public_verification_retries_first_page_and_waits_for_snapshot(self):
        from urllib.error import HTTPError
        from urllib.parse import urlparse
        from collections import Counter
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            publish.render(root,{})
            calls=Counter()
            def fetch(url):
                route=urlparse(url).path
                calls[route]+=1
                if route=='/lenr/data/manifest.json' and calls[route]==1:
                    return '{"version":"previous"}'
                if route=='/' and calls[route]==1:
                    raise HTTPError(url,503,'temporary',{'Retry-After':'4'},None)
                if route in ('/','/sitemap.xml'):
                    return ''
                path=root/route.lstrip('/')
                return ((path/'index.html') if path.is_dir() else path).read_text()
            with patch('time.sleep') as sleep:
                publish.verify_public(root,fetch)
            self.assertEqual(calls['/'],2)
            self.assertEqual(calls['/lenr/data/manifest.json'],2)
            self.assertIn(4,sleep.call_args_list[-1].args)

    def test_public_verification_rejects_mixed_index(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            publish.render(root,{})
            def fetch(url):
                route=url.split('https://387.su',1)[1]
                if route in ('/','/sitemap.xml'):
                    return ''
                if route.endswith('/index.json'):
                    return '["old-month"]'
                path=root/route.lstrip('/')
                return ((path/'index.html') if path.is_dir() else path).read_text()
            with self.assertRaisesRegex(ValueError,'LENR_INDEX_MISMATCH'):
                publish.verify_public(root,fetch,attempts=1)

    def test_unicode_path_and_crawl_protection(self):
        self.assertEqual(network.url('https://example.org/日本/%E6%96%87'),
                         'https://example.org/%E6%97%A5%E6%9C%AC/%E6%96%87')
        with self.assertRaises(network.FetchError):
            network.url('https://example.org/日本?token=hidden')
        client=network.Client()
        with patch.object(client,'_request',return_value=(200,{},b'User-agent: *\nDisallow: /paper')) as request:
            with self.assertRaisesRegex(network.FetchError,'ROBOTS_DENIED'):
                client.get('https://example.org/paper')
            self.assertEqual(request.call_count,1)

    def test_failed_public_request_respects_long_retry_after(self):
        from urllib.error import HTTPError
        from scripts.lenr import retry
        url='https://387.su/'
        with patch('time.sleep') as sleep:
            with self.assertRaises(HTTPError):
                retry.web(lambda _: (_ for _ in ()).throw(HTTPError(url,429,'retry',{'Retry-After':'120'},None)),url)
        sleep.assert_not_called()

    def test_503_and_dns_retry_with_bounded_request_count(self):
        import socket
        client=network.Client()
        with patch.object(client,'_request',side_effect=[socket.gaierror('temporary'),(200,{},b'OK')]) as request, patch('time.sleep'):
            self.assertEqual(client.request('https://example.org/a',{})[0],200)
            self.assertEqual(request.call_count,2)
        with patch.object(client,'_request',return_value=(503,{},b'')) as request, patch('time.sleep'):
            self.assertEqual(client.request('https://example.org/a',{})[0],503)
            self.assertEqual(request.call_count,2)

    def test_git_transport_retries_without_weakening_push(self):
        import subprocess
        script = """
        set -e
        source scripts/lenr/git-retry.sh
        sleep() { :; }
        call=0
        connection() {
          call=$((call+1))
          if [[ "$call" == 1 ]]; then echo 'curl 92 HTTP/2 CANCEL' >&2; return 128; fi
          echo recovered
        }
        git_retry connection
        rejected() { echo 'non-fast-forward' >&2; return 1; }
        if git_retry rejected; then exit 6; fi
        """
        run=subprocess.run(['bash','-c',script],cwd=monitor.ROOT,text=True,capture_output=True,check=True)
        self.assertIn('recovered',run.stdout)
        self.assertEqual(run.stderr.count('Temporary Git transport failure'),1)

    def test_confirmed_robots_policy_survives_deferred_runner(self):
        import time
        client=network.Client()
        with patch.object(client,'_request',return_value=(200,{},b'User-agent: *\nCrawl-delay: 15\nDisallow: /internal')):
            with self.assertRaisesRegex(network.FetchError,'ROBOTS_DENIED'):
                client.get('https://example.org/internal')
        state={}
        client.cooldowns['example.org']=time.monotonic()+15
        client.cooldown_codes['example.org']='CRAWL_DELAY'
        client.save_policy(state)
        resumed=network.Client()
        resumed.restore_policy(state)
        self.assertFalse(resumed.robots['https://example.org'].can_fetch('387NewsLENR','https://example.org/internal'))
        self.assertEqual(resumed.robots['https://example.org'].crawl_delay('387NewsLENR'),15)
        self.assertEqual(resumed.cooldown_codes['example.org'],'CRAWL_DELAY')

    def test_confirmed_empty_window_requires_a_known_envelope(self):
        self.assertTrue(parse.empty_collection(b'{"message":{"total-results":0,"items":[]}}','API'))
        self.assertFalse(parse.empty_collection(b'{"message":{"status":"maintenance"}}','API'))
        self.assertFalse(parse.empty_collection(b'<error/>','RSS'))
        self.assertTrue(parse.empty_collection(b'<rss><channel><title>Journal</title></channel></rss>','RSS'))


class LenrRouteAuditTests(unittest.TestCase):
    def test_society_feed_requires_the_specific_conference_series(self):
        from scripts.lenr import monitor
        article=dict(title='Cold fusion and LENR: RNBE conference',description='')
        self.assertIsNone(monitor.relevance(article,monitor.registry(),'IWA'))
        article['title']='IWAHLM workshop on cold fusion'
        self.assertEqual(monitor.relevance(article,monitor.registry(),'IWA'),'A')

    def test_article_alone_is_not_a_renewable_route(self):
        from scripts.lenr import routes
        from unittest.mock import patch
        article='https://publisher.example/2026/12/16/material'
        record=dict(title='Cold fusion experiment',date='2026-12-16',url=article,description='')
        row=dict(stage='QUALIFY', candidate_endpoints=[article])
        with patch.object(routes,'read',return_value=(article,200,[record],[],'HTML')):
            outcome=routes.audit_source('X',row,routes.monitor.registry(),{}, {}, None,'2026-12-20',float('inf'))
        self.assertEqual(outcome['current_status'],'MATERIAL_ONLY')
        self.assertIsNone(outcome['primary_route'])

    def test_listing_with_followed_article_is_a_renewable_route(self):
        from scripts.lenr import routes
        from unittest.mock import patch
        article='https://publisher.example/2026/12/16/material'
        listing='https://publisher.example/news/'
        record=dict(title='Cold fusion experiment',date='2026-12-16',url=article,description='Publisher abstract')
        row=dict(stage='QUALIFY', candidate_endpoints=[listing])
        with patch.object(routes,'read',side_effect=[(listing,200,[],[article],'HTML'),
                                                   (article,200,[record],[],'HTML')]):
            outcome=routes.audit_source('X',row,routes.monitor.registry(),{}, {}, None,'2026-12-20',float('inf'))
        self.assertEqual(outcome['current_status'],'DIRECT')
        self.assertEqual(outcome['primary_route']['endpoint'],listing)
        self.assertEqual(outcome['sample_material_url'],article)


class FastAuditTests(unittest.TestCase):
    def test_partition_covers_four_lanes_and_keeps_shared_host_together(self):
        from scripts.lenr import fast_audit
        jobs=[('PRIMARY',host,host,1) for host in 'abcde']
        jobs.append(('METADATA','citation','a',2))
        lanes=fast_audit.partition(jobs,4)
        self.assertTrue(all(lanes))
        self.assertCountEqual([job for lane in lanes for job in lane],jobs)
        self.assertEqual(sum(any(job[2]=='a' for job in lane) for lane in lanes),1)

    def test_patch_preserves_normal_collection_and_starts_alternative_pass(self):
        from scripts.lenr import fast_audit
        state={'items':{'new-during-audit':{'title':'Independent update'}},'metadata_queue':{},
               'route_audit':dict(started_at='old',ids=['a','b'],metadata_ids=['m'],
                                  results={'a':{'current_status':'DIRECT'}},metadata={},requests=9)}
        patch=dict(id='run-1',generation='old',ids=['a','b'],metadata_ids=['m'],
                   results={'b':{'current_status':'ROUTE_UNCONFIRMED'}},alternative_results={},
                   metadata={'m':{'status':'EVIDENCE_READY'}},requests=4,policy={},
                   planned_workers=4,workers=3,errors={'TimeoutError':1},seconds=7)
        self.assertTrue(fast_audit.merge(state,patch))
        check=state['route_audit']
        self.assertEqual(check['metadata']['m']['status'],'RESOLVED')
        self.assertEqual(check['requests'],13)
        self.assertIn('new-during-audit',state['items'])
        self.assertEqual(fast_audit.next_phase(check),'ALTERNATIVE')
        self.assertFalse(fast_audit.merge(state,patch))
        second=patch | dict(id='run-2',results={},metadata={},
                            alternative_results={'b':{'current_status':'BIBLIOGRAPHIC'}})
        self.assertTrue(fast_audit.merge(state,second))
        self.assertEqual(fast_audit.effective(check)['b']['current_status'],'BIBLIOGRAPHIC')
        self.assertIn('fast_completed_at',check)

    def test_alternative_skips_previous_endpoint_and_uses_official_alias(self):
        from scripts.lenr import fast_audit
        row=dict(candidate_endpoints=['https://example.org/'],alternative_domains=['example.net'])
        choice=fast_audit.alternative(row,{'test_evidence':[{'endpoint':'https://example.org/'}]})
        self.assertNotIn('https://example.org/',choice['candidate_endpoints'])
        self.assertIn('https://example.net/feed/',choice['candidate_endpoints'])

    def test_parallel_requests_serialize_same_host_alias_but_not_other_hosts(self):
        from scripts.lenr import fast_audit
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        import threading
        client=fast_audit.AuditClient()
        entered=threading.Event()
        release=threading.Event()
        second=threading.Event()
        def request(_client,target,headers):
            if target.endswith('/first'):
                entered.set()
                if not release.wait(2):
                    raise AssertionError('other host did not advance')
            if target.endswith('/second'):
                second.set()
            return target
        with patch.object(fast_audit.network.Client,'request',request), ThreadPoolExecutor(4) as pool:
            first=pool.submit(client.request,'https://www.example.org/first',{})
            self.assertTrue(entered.wait(1))
            same=pool.submit(client.request,'https://example.org/second',{})
            other=pool.submit(client.request,'https://elsewhere.org/other',{})
            self.assertEqual(other.result(1),'https://elsewhere.org/other')
            self.assertFalse(second.is_set())
            release.set()
            first.result(1)
            same.result(1)
        self.assertTrue(second.is_set())

    def test_worker_failure_keeps_successful_checkpoint(self):
        from scripts.lenr import fast_audit
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        rows={key:dict(canonical_domain=f'{key}.example',candidate_endpoints=[f'https://{key}.example/'])
              for key in ('one','two','three','four')}
        def audit(key,*args):
            if key=='two':
                raise ValueError('simulated parser failure')
            return {'current_status':'DIRECT','test_evidence':[{'result':'RELEVANT_SAMPLE'}]}
        with TemporaryDirectory() as tmp, patch.object(fast_audit.routes,'inventory',return_value=rows), \
                patch.object(fast_audit.routes,'audit_source',side_effect=audit):
            path=Path(tmp)/'partial.json'
            outcome=fast_audit.collect({'metadata_queue':{}},path,'proof',requested=True)
            self.assertEqual(outcome['workers'],4)
            self.assertEqual(len(outcome['results']),3)
            self.assertEqual(outcome['errors'],{'ValueError':1})
            self.assertNotIn('two',outcome['results'])
            self.assertTrue(path.is_file())

    def test_metadata_survives_queue_reordering_and_metadata_only_batches(self):
        from scripts.lenr import fast_audit
        rows={'a':dict(canonical_domain='example.org',candidate_endpoints=['https://example.org/'])}
        check=dict(ids=['a'],results={},alternative_results={},metadata_ids=['m'],metadata={})
        metadata={'m':{'url':'https://example.org/material'}}
        jobs=[job for lane in fast_audit.task_plan(check,rows,metadata,4) for job in lane]
        self.assertEqual([(job[0],job[1]) for job in jobs],[('METADATA','m'),('PRIMARY','a')])
        check['results']['a']={'current_status':'DIRECT'}
        jobs=[job for lane in fast_audit.task_plan(check,rows,metadata,4) for job in lane]
        self.assertEqual([(job[0],job[1]) for job in jobs],[('METADATA','m')])

    def test_reserve_redirect_requires_source_identity_check(self):
        from scripts.lenr import routes
        from unittest.mock import patch
        start='https://publisher.example/'
        end='https://mirror.example/feed/'
        record=dict(title='Cold fusion experiment',date='2026-12-16',url='https://mirror.example/paper',description='')
        row=dict(stage='RESERVE',canonical_domain='publisher.example',candidate_endpoints=[start])
        with patch.object(routes,'read',return_value=(end,200,[record],[],'RSS')):
            result=routes.audit_source('RESERVE:publisher.example',row,routes.monitor.registry(),{}, {}, None,'2026-12-21',float('inf'))
        self.assertIsNone(result['primary_route'])
        self.assertEqual(result['current_status'],'RESERVE_REDIRECT_REVIEW')

    def test_primary_completion_uses_remaining_budget_for_alternatives(self):
        from scripts.lenr import fast_audit
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        row=dict(canonical_domain='example.org',candidate_endpoints=['https://example.org/'],
                 alternative_domains=['example.net'])
        first=dict(current_status='ROUTE_UNCONFIRMED',test_evidence=[dict(endpoint='https://example.org/',result='HTTP_404')])
        second=dict(current_status='DIRECT',test_evidence=[dict(endpoint='https://example.net/feed/',result='RELEVANT_SAMPLE')])
        with TemporaryDirectory() as tmp, patch.object(fast_audit.routes,'inventory',return_value={'x':row}), \
                patch.object(fast_audit.routes,'audit_source',side_effect=[first,second]):
            result=fast_audit.collect({'metadata_queue':{}},Path(tmp)/'delta.json','two-phases',requested=True)
        self.assertEqual(result['results']['x'],first)
        self.assertEqual(result['alternative_results']['x'],second)
        self.assertEqual(result['workers'],1)

    def test_long_crawl_delay_preserves_real_previous_request_across_runner_boots(self):
        from scripts.lenr import network
        from unittest.mock import patch
        origin='https://example.org'
        client=network.Client()
        rules=network.RobotFileParser()
        rules.parse(['User-agent: *','Crawl-delay: 600','Allow: /'])
        client.robots[origin]=rules
        with patch.object(network.time,'monotonic',return_value=5), \
                patch.object(network.time,'time',return_value=1000), \
                patch.object(network.socket,'getaddrinfo',return_value=[(0,0,0,'',('1.1.1.1',443))]), \
                patch.object(network.http.client,'HTTPSConnection') as transport:
            response=transport.return_value.getresponse.return_value
            response.status=404
            response.getheaders.return_value=[]
            self.assertEqual(client._request(origin+'/',{})[0],404)
            saved={}
            client.save_policy(saved)
        resumed=network.Client()
        resumed.robots[origin]=rules
        with patch.object(network.time,'monotonic',return_value=7), \
                patch.object(network.time,'time',return_value=1100), \
                patch.object(network.socket,'getaddrinfo',return_value=[(0,0,0,'',('1.1.1.1',443))]):
            resumed.restore_policy(saved)
            with self.assertRaisesRegex(network.FetchError,'CRAWL_DELAY'):
                resumed._request(origin+'/',{})

    def test_scoped_audit_preserves_original_results(self):
        from scripts.lenr import fast_audit
        state={'route_audit':dict(started_at='original',ids=['JOURNAL'],metadata_ids=[],
                                 results={'JOURNAL':{'current_status':'DIRECT','endpoint':'https://example.org/'}},
                                 metadata={},alternative_ids=[],alternative_results={},requests=0,
                                 fast_completed_at='2026-12-20T01:00:00+00:00')}
        scope=fast_audit.focus_plan({'JOURNAL':{'priority':'P2','canonical_domain':'example.org'}},'P2','new')
        prior=state['route_audit']['results'].copy()
        patch=dict(id='new',generation='original',ids=['JOURNAL'],metadata_ids=[],results={},
                   metadata={},alternative_results={},focus={**scope,'results':{'JOURNAL':{
                       'current_status':'BIBLIOGRAPHIC','endpoint':'https://index.example/works'}}},
                   requests=2,policy={},planned_workers=1,workers=1,errors={},seconds=1)
        self.assertTrue(fast_audit.merge(state,patch))
        check=state['route_audit']
        self.assertEqual(check['results'],prior)
        self.assertEqual(fast_audit.effective(check)['JOURNAL']['current_status'],'BIBLIOGRAPHIC')
        self.assertEqual(fast_audit.next_phase(check),'COMPLETE')

    def test_approved_teaser_requires_identity_and_evidence_and_is_idempotent(self):
        from scripts.lenr import enrichment
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import json
        url='https://example.org/material'
        day='2025-01-05'
        draft=dict(queue_id='item',source='NC',url=url,original_title='Cold fusion study',
                   title='Пример исследовательского материала',description='Утверждённое редактором описание. '*8,
                   date=day,teaser_evidence_type='PUBLISHER_METADATA',teaser_evidence_url=url,
                   tags=['Теоретические исследования'],relevance='A',type='Статья',annotation_origin='CODEX_GPT')
        state=dict(items={},metadata_queue={'item':{'title':draft['original_title'],'url':url,'date':day,'origin':'MONITORING','historical':False}},
                   metadata_evidence={'item':dict(status='EVIDENCE_READY',canonical_url=url,
                    publication_date=day,original_title=draft['original_title'],teaser_evidence_url=url,
                    teaser_evidence_type='PUBLISHER_METADATA')})
        with TemporaryDirectory() as tmp:
            directory=Path(tmp)
            path=directory/'approved.json'
            path.write_text(json.dumps({**draft,'teaser_evidence_url':'https://unrelated.example/'}))
            with self.assertRaisesRegex(ValueError,'EVIDENCE_MISMATCH'):
                enrichment.approved(state,directory)
            path.write_text(json.dumps(draft))
            self.assertEqual(enrichment.approved(state,directory),(1,2))
            self.assertEqual(enrichment.approved(state,directory),(0,0))
            item,=state['items'].values()
            self.assertEqual(item['origin'],'MONITORING')
            self.assertFalse(item['historical'])

    def test_pdf_ocr_requires_actual_scanned_text_and_matching_title(self):
        from scripts.lenr import routes
        from unittest.mock import patch
        from types import SimpleNamespace
        text='An experimental source report\n\nAbstract\n'+('Measurement controls were described. '*5)
        with patch.object(routes.subprocess,'run',return_value=SimpleNamespace(stdout=b'')), \
                patch.object(routes,'bounded_ocr',return_value=text) as ocr:
            self.assertIsNone(routes.pdf_evidence(b'%PDF-fixture','An experimental source report'))
            ocr.assert_not_called()
            self.assertEqual(routes.pdf_evidence(b'%PDF-fixture','An experimental source report',ocr=True),
                             'OPEN_PDF_OCR_ABSTRACT')
            self.assertIsNone(routes.pdf_evidence(b'%PDF-fixture','Unrelated report title',ocr=True))

    def test_paced_redirect_resumes_at_observed_target_in_next_batch(self):
        from scripts.lenr import network
        from unittest.mock import patch
        client=network.Client()
        original='https://example.org/'
        selected='https://www.example.org/notice'
        rules=network.RobotFileParser()
        rules.parse(['User-agent: *','Allow: /','Crawl-delay: 60'])
        client.robots={'https://example.org':rules,'https://www.example.org':rules}
        with patch.object(client,'request',side_effect=[
            (302,{'location':selected},b''),network.FetchError('CRAWL_DELAY')
        ]), self.assertRaisesRegex(network.FetchError,'CRAWL_DELAY'):
            client.get(original)
        saved={}
        client.save_policy(saved)
        resumed=network.Client()
        resumed.restore_policy(saved)
        resumed.robots['https://www.example.org']=rules
        with patch.object(resumed,'request',return_value=(200,{},b'page')) as transport:
            self.assertEqual(resumed.get(original)[0],selected)
            transport.assert_called_once_with(selected,{})


class OpenCatalogueTests(unittest.TestCase):
    def test_europe_pmc_keeps_dates_and_paginates_valid_records(self):
        from scripts.lenr import backfill, parse
        from urllib.parse import parse_qs, urlsplit
        site='https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=TITLE%3ALENR'
        first=parse.europe_pmc_query(site,'2025-01-01','2026-12-21')
        body=b'{"hitCount":26,"nextCursorMark":"next+page","resultList":{"result":[{"source":"MED","id":"1234","title":"Low energy nuclear reactions","firstPublicationDate":"2025-03-04"}]}}'
        rows, _, method=parse.parse(body,first,'application/json')
        self.assertEqual(rows[0]['url'],'https://europepmc.org/article/MED/1234')
        self.assertEqual(rows[0]['date'],'2025-03-04')
        pages, complete=backfill.next_pages(first,first,{},body,method,len(rows))
        self.assertFalse(complete)
        self.assertEqual(parse_qs(urlsplit(pages[0]).query)['cursorMark'],['next+page'])
        self.assertIn('FIRST_PDATE:[2025-01-01 TO 2026-12-21]',parse_qs(urlsplit(pages[0]).query)['query'][0])

    def test_oai_cursor_stays_on_proven_endpoint(self):
        from scripts.lenr import parse
        from urllib.parse import parse_qs, urlsplit
        url='https://archive.example/oai?verb=ListRecords&metadataPrefix=oai_dc'
        body=b'<OAI-PMH><ListRecords><record><metadata><title>Cold fusion study</title><identifier>10.1234/abc</identifier><date>2025-02-02</date></metadata></record><resumptionToken>cursor+42</resumptionToken></ListRecords></OAI-PMH>'
        rows, following, method=parse.parse(body,url,'application/xml')
        self.assertEqual(method,'API')
        self.assertEqual(rows[0]['url'],'https://doi.org/10.1234/abc')
        self.assertEqual(urlsplit(following[0]).netloc,'archive.example')
        self.assertEqual(parse_qs(urlsplit(following[0]).query),{'verb':['ListRecords'],'resumptionToken':['cursor+42']})

    def test_scoped_newsletter_cannot_confirm_unrelated_shared_host_sources(self):
        from scripts.lenr import monitor, routes
        from unittest.mock import patch
        data=monitor.registry()
        rss='https://solidstatefusion.org/feed/'
        material=dict(title='Cold fusion conference',date='2026-12-19',
                      url='https://solidstatefusion.org/news/meeting/',description='LENR programme')
        self.assertIsNone(monitor.relevance(material,data,'MC'))
        self.assertIsNone(monitor.relevance(material,data,'ANT'))
        self.assertIsNone(monitor.relevance(material,data,'JMT'))
        material['title']='JCF26 conference on cold fusion'
        self.assertEqual(monitor.relevance(material,data,'JMT'),'A')
        row=dict(stage='QUALIFY',canonical_domain='anthropoceneinstitute.com',candidate_endpoints=[rss])
        with patch.object(routes,'read',return_value=(rss,200,[material],[],'RSS')):
            result=routes.audit_source('ANT',row,data,{}, {}, None,'2026-12-21',float('inf'))
        self.assertEqual(result['current_status'],'ROUTE_UNCONFIRMED')

    def test_restricted_route_has_official_review_task(self):
        from scripts.lenr import routes
        row=dict(candidate_endpoints=['https://example.org/news/'])
        proof=dict(current_status='ACCESS_RESTRICTED',last_test='2026-12-21',
                   test_evidence=[dict(result='ROBOTS_DENIED')])
        task=routes.review_task(row,proof,{})
        self.assertEqual(task['url'],'https://example.org/news/')
        self.assertEqual(task['next_review'],'2027-01-20')
        self.assertIn('согласие владельца',task['instruction'])
