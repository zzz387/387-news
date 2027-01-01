from datetime import datetime, timezone
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from scripts.lenr import archive, backfill, import_records, radar, radar_search

NOW=datetime(2026,12,29,12,tzinfo=timezone.utc)
TITLE='Review of cold fusion experiments using palladium'
URL='https://example.org/research/one'


def fixture(title=TITLE, published=None):
    item=dict(title=title,url=URL,source='CROSS',discovered_at='2026-12-29T11:30:00+00:00',date=published)
    proof=dict(status='IDENTITY_READY',canonical_url=URL,original_title=title,
               publication_date=published,last_verified='2026-12-29',teaser_evidence_type='CATALOGUE_RECORD',
               teaser_evidence_url='https://example.org/news')
    return {'items':{},'metadata_queue':{'q':item},'radar':{'identity':{'q':proof}}}


class RadarTests(TestCase):
    def test_list_without_doi_original_date_translation_or_annotation(self):
        state=fixture()
        self.assertEqual(radar.list_ready(state,NOW)['LISTED'],1)
        row=next(iter(state['items'].values()))
        self.assertEqual((row['title'],row['description'],row['published_at'],row['date_kind']),
                         (TITLE,'',None,'discovery'))
        self.assertIn('q',state['metadata_queue'])
        self.assertEqual(radar.list_ready(state,NOW)['LISTED'],0)

    def test_sla_uses_exact_timestamps_and_observed_id(self):
        state=fixture(published='2026-12-29')
        radar.list_ready(state,NOW)
        identifier=next(iter(state['items']))
        self.assertEqual(radar.see_public(state,lambda _: '{"entries":[{"id":"other"}]}',NOW),0)
        self.assertEqual(radar.see_public(state,lambda _: '{"entries":[{"id":"'+identifier+'"}]}',NOW),1)
        stats=radar.metrics(state)
        self.assertEqual(stats['visible']['within'],1)
        self.assertEqual(stats['discovered']['samples'],0)

    def test_reject_incidental_mention_and_wrong_identity(self):
        self.assertEqual(radar.list_ready(fixture('ColdFusion server deployment seminar'),NOW)['TOPIC_CONTEXT_REQUIRED'],1)
        state=fixture()
        state['radar']['identity']['q']['canonical_url']='https://example.org/different'
        self.assertEqual(radar.list_ready(state,NOW)['IDENTITY_CHECK_REQUIRED'],1)

    def test_enrichment_preserves_card_identity(self):
        state=fixture(published='2026-12-28')
        radar.list_ready(state,NOW)
        identifier=next(iter(state['items']))
        reviewed=dict(url=URL,date='2026-12-28',source='CROSS',original_title=TITLE,
                      tags=['Научные публикации'],title='Обзор экспериментов с палладием',
                      description='Обзор посвящён исследованиям холодного синтеза с использованием палладия.',
                      type='Научная публикация',relevance='A',annotation_origin='CODEX_GPT')
        self.assertEqual(import_records.merge(state,[reviewed],strong_identity=True),1)
        self.assertEqual(list(state['items']),[identifier])
        self.assertIn('enriched_at',state['items'][identifier])

    def test_index_window_uses_index_date(self):
        url=radar_search.endpoint('CROSS','cold fusion','2026-12-25','2026-12-29','*')
        self.assertEqual(parse_qs(urlsplit(url).query)['filter'],
                         ['from-index-date:2026-12-25,until-index-date:2026-12-29'])

    def test_rollover_keeps_resumable_cursors_and_allows_2027_card(self):
        january=datetime(2027,1,1,12,tzinfo=timezone.utc)
        old=dict(left='2026-12-20',right='2026-12-28',next_page='https://api.crossref.org/works?cursor=old')
        self.assertEqual(radar_search.window(old,january,'crossref-core-1',False),
                         ('2026-12-20','2026-12-28'))
        self.assertEqual(radar_search.window({},january,'fresh-crossref-core-1',False),
                         ('2026-12-30','2027-01-01'))
        planned=list(radar_search.archive_tasks(january))
        self.assertTrue(all(name.rsplit(':',1)[1]<='2026-12-31'
                            for name,_,_ in planned if not name.startswith('review-')))
        self.assertTrue(any(name.endswith(':2026-12-01:2026-12-31') and name.startswith('review-')
                            for name,_,_ in planned))
        state=fixture(published='2027-01-01')
        state['metadata_queue']['q']['discovered_at']='2027-01-01T10:00:00+00:00'
        self.assertEqual(radar.list_ready(state,january)['LISTED'],1)
        self.assertEqual(next(iter(state['items'].values()))['date'],'2027-01-01')

    def test_original_and_added_dates_project_separately(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        state=fixture()
        radar.list_ready(state,NOW)
        with TemporaryDirectory() as work:
            manifest=archive.build(Path(work),list(state['items'].values()),{'CROSS':'Crossref'})
            [entry]=manifest['entries']
            self.assertEqual(entry['date_kind'],'discovery')
            self.assertEqual(entry['listing_ready_at'],NOW.isoformat())

    def test_provider_rounds_have_one_request_per_provider(self):
        first=next(radar_search.due_rounds({},NOW))
        self.assertEqual(len(first),len({provider for _,provider,_ in first}))
        self.assertEqual({provider for _,provider,_ in first},
                         radar_search.NEWS | {'CROSS','EPMC','DC','OA','OPENAIRE','DOAJ','OSTI'})

    def test_osti_requires_dated_records_and_pagination_evidence(self):
        body=b'[{"osti_id":"2587612","title":"Deuterium fusion in a metal target","publication_date":"2025-08-21"}]'
        url=radar_search.endpoint('OSTI',radar_search.OSTI_TERMS,'2025-01-01','2026-12-31','*',historical=True)
        [record]=radar_search.index_rows('OSTI',body,url,'application/json')
        self.assertEqual((record['url'],record['date']),('https://www.osti.gov/biblio/2587612','2025-08-21'))
        self.assertEqual(backfill.next_pages(url,url,{},body,'API',1),([],False))
        self.assertEqual(backfill.next_pages(url,url,{'x-total-count':'1'},body,'API',1),([],True))
        following=backfill.query(url,page=2)
        self.assertEqual(backfill.next_pages(url,url,{'link':f'<{following}>; rel="next"'},body,'API',1),
                         ([following],False))

    def test_osti_global_scanner_requests_json(self):
        from unittest.mock import Mock

        client=Mock(requests=1,cooldowns={})
        url=radar_search.endpoint('OSTI',radar_search.OSTI_TERMS,'2026-12-25','2026-12-29','*')
        client.get.return_value=url,200,{'content-type':'application/json','x-total-count':'0'},b'[]'
        state={'items':{}}
        results=radar_search.scan(state,5,now=NOW,client=client,
                                  plans=[('osti-lattice-1','OSTI',radar_search.OSTI_TERMS)])
        client.get.assert_called_once_with(url,{'Accept':'application/json'})
        self.assertEqual(results['outcomes'],{'OSTI:COMPLETE':1})

    def test_malformed_provider_data_cannot_close_index_window(self):
        for provider in ('RADAR-NEWS','CROSS','EPMC'):
            with self.assertRaisesRegex(ValueError,'EXPECTED_'):
                radar_search.index_rows(provider,b'{"error":"quota"}','https://example.org','application/json')

    def test_title_only_accepts_named_technology_updates_and_reexamination(self):
        titles=('Cold fusion problem reexamined',
                'ENG8 advances LENR technology from lab to industrial prototyping',
                '量子水素エネルギー（QHe）の開発拠点を新横浜に移転します')
        for title in titles:
            with self.subTest(title=title):
                self.assertEqual(radar.list_ready(fixture(title),NOW)['LISTED'],1)
        self.assertEqual(radar.list_ready(
            fixture('Cold Fusion SLS Powder Binders for Industrial Prototyping'),NOW)['TOPIC_CONTEXT_REQUIRED'],1)

    def test_title_only_provisional_is_marked_and_version_titles_do_not_hold(self):
        title = 'Conditions under which Real Cold Fusion is possible'
        state = fixture(title)
        state['items']['prior'] = dict(title=title,url='https://doi.org/10.5281/zenodo.111',doi='10.5281/zenodo.111')
        state['metadata_queue']['q']['doi'] = '10.5281/zenodo.222'
        self.assertEqual(radar.list_ready(state,NOW)['LISTED'],1)
        added = next(row for uid,row in state['items'].items() if uid!='prior')
        self.assertIn('topic_status',added)

    def test_bing_feed_uses_publisher_link_and_rejects_html(self):
        body = b'<rss><channel><item><title>Cold fusion research</title><link>https://www.bing.com/news/apiclick?url=https%3A%2F%2Fexample.org%2Fone</link></item></channel></rss>'
        rows = radar_search.index_rows('NEWS-BING',body,radar_search.BING,'application/rss+xml')
        self.assertEqual(rows[0]['url'],'https://example.org/one')
        with self.assertRaisesRegex(ValueError,'EXPECTED_NEWS_FEED'):
            radar_search.index_rows('NEWS-BING',b'<html/>',radar_search.BING,'text/html')

    def test_historical_index_windows_use_publication_dates(self):
        plans = list(radar_search.archive_tasks(NOW))
        self.assertTrue(any(name.endswith(':2026-10-01:2026-12-29') for name,_,_ in plans))
        self.assertTrue(all(source not in radar_search.NEWS for _,source,_ in plans))
        url = radar_search.endpoint('CROSS','cold fusion','2025-01-01','2025-03-31','*',historical=True)
        self.assertEqual(parse_qs(urlsplit(url).query)['filter'],['from-pub-date:2025-01-01,until-pub-date:2025-03-31'])

    def test_terminal_europe_pmc_page_with_reported_total(self):
        target = radar_search.endpoint('EPMC','cold fusion','2025-01-01','2025-03-31','*',historical=True)
        for body,count,expected in ((b'{"hitCount":6}',6,True),(b'{"hitCount":6}',0,False),
                                    (b'{"hitCount":10}',6,False),(b'{"hitCount":0}',0,True)):
            self.assertEqual(backfill.next_pages(target,target,{},body,'API',count),([],expected))

    def test_open_aire_global_plan_and_recheck(self):
        query = radar_search.endpoint('OPENAIRE','"cold fusion"','2025-01-01','2025-03-31','*',historical=True)
        values = parse_qs(urlsplit(query).query)
        self.assertEqual(values['fromDateAccepted'],['2025-01-01'])
        self.assertEqual(values['keywords'],['cold fusion'])
        rows = radar_search.index_rows('OPENAIRE',b'{"response":{"header":{"total":{"$":0}}}}',query,'application/json')
        self.assertEqual(rows,[])
        windows = list(radar_search.review_tasks(NOW))
        self.assertIn('review-7-openaire-lattice-1:2026-12-21:2026-12-27',[name for name,_,_ in windows])

    def test_doaj_uses_month_precision_and_doi(self):
        url = radar_search.endpoint('DOAJ','"cold fusion"','2025-01-01','2025-12-31','*',historical=True)
        body=b'{"total":1,"results":[{"bibjson":{"title":"Cold fusion review","year":"2025","month":"3","identifier":[{"type":"doi","id":"10.1234/abc"}]}}]}'
        [row]=radar_search.index_rows('DOAJ',body,url,'application/json')
        self.assertEqual((row['date'],row['url']),('2025-03','https://doi.org/10.1234/abc'))
        self.assertEqual(backfill.next_pages(url,url,{},body,'API',1),([],True))

    def test_archive_parent_coverage_requires_all_children(self):
        root='test:2026-01-01:2026-03-31'
        left='test:2026-01-01:2026-02-14'
        right='test:2026-02-15:2026-03-31'
        history={root:dict(result='SPLIT',done=True,children=[left,right]),
                 left:dict(result='COMPLETE',done=True)}
        state={'radar':{'history':history}}
        for expected in (False,True):
            rows={r['name']:r for r in radar_search.archive_coverage(state,NOW)}
            self.assertEqual(rows[root]['covered'],expected)
            history[right]=dict(result='COMPLETE',done=True)

    def test_rate_limit_stops_only_its_provider(self):
        class Client:
            def get(self,url):
                if 'openalex.org' in url:
                    raise radar_search.network.FetchError('HTTP_429')
                return url,200,{},b''
        plans=[('oa-1','OA','cold fusion'),('oa-2','OA','cold fusion'),
               ('dc-1','DC','cold fusion'),('dc-2','DC','cold fusion')]
        results=list(radar_search.fetch_rounds({},NOW,plans,False,Client(),float('inf')))
        self.assertEqual([row[0] for row in results],['oa-1','dc-1','dc-2'])
