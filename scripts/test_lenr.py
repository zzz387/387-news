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
<description>Independent replication of a reported result.</description></item></channel></rss>'''


class Fixture:
    requests = 0

    def get(self, loc, headers):
        self.requests += 1
        return loc,200,{'content-type':'application/rss+xml'},RSS


class LenrTests(unittest.TestCase):
    def test_import_and_topic_boundaries(self):
        data = monitor.registry()
        self.assertEqual(len(data['sources']),660)
        self.assertEqual(len(data['reference_hosts']),372)
        self.assertEqual(sum(r['stage']=='READY_TO_TEST' for r in data['sources']),46)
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
            self.assertEqual(len(first['items']),1)
            self.assertEqual(first['cycles'][-1]['duplicates'],1)
            second=monitor.collect(path,client,now)
            self.assertEqual(first['items'],second['items'])
            self.assertEqual(client.requests,1)

    def test_public_projection_and_packaging(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'root';root.mkdir()
            (root/'index.html').write_text('<html><body>Main</body></html>')
            (root/'favicon.svg').write_text('<svg/>')
            (root/'assets').mkdir()
            for file in ('style.css','lenr.css','lenr.js'):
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
            self.assertEqual(next(iter(state['items'].values()))['date'][:10],'2025-12-14')
            self.assertEqual(state['backfill']['coverage']['2025']['fixture']['status'],'partial')
            backfill.backfill(path,left,right,client=ArchiveClient(),group='fixture')
            self.assertEqual(len(calls),1)
            self.assertEqual(len(json.loads(path.read_text())['items']),1)
