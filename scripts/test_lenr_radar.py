from datetime import datetime, timezone
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from scripts.lenr import archive, import_records, radar, radar_search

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

    def test_expensive_provider_cannot_take_first_three_slots(self):
        providers=[provider for _,provider,_ in list(radar_search.due_tasks({},NOW))[:3]]
        self.assertEqual(set(providers),{'RADAR-NEWS','CROSS','EPMC'})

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
