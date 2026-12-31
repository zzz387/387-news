from datetime import date
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.lenr import editorial_inventory, enrichment, monitor


class AutonomousEditorialTests(unittest.TestCase):
    def test_queue_date_can_follow_verified_existing_card_but_never_changes_it(self):
        uid, date = 'listed', '2026-01-21'
        title, url = 'Cold fusion bibliography', 'https://example.org/report'
        stored = dict(title=title,url=url,date=date,date_kind='publication')
        queued = dict(stored,date='2025-12-27',radar_listed=uid)
        proof = dict(status='EVIDENCE_READY',canonical_url=url,original_title=title,
                     publication_date=date,teaser_evidence_type='PUBLISHER_METADATA',
                     teaser_evidence_url=url)
        state = dict(items={uid:stored},metadata_queue={'q':queued},metadata_evidence={'q':proof})
        proof['publication_date'] = '2026-01-22'
        self.assertFalse(enrichment.reconcile_queue(state,'2026-12-31'))
        proof['publication_date'] = date
        self.assertEqual(enrichment.reconcile_queue(state,'2026-12-31'),{'dates_aligned_to_listed_record':1})
        self.assertEqual(stored['date'],date)
        self.assertEqual(queued['date'],date)
        self.assertEqual(queued['queued_date_original'],'2025-12-27')

    def test_exact_index_abstract_updates_the_card_and_keeps_original_date(self):
        endpoint = 'https://api.openalex.org/works?search=LENR'
        title = 'Low energy nuclear reactions in deuterium-loaded palladium'
        record = dict(id='one',source='OA',url='https://doi.org/10.1000/example',
                      doi='10.1000/example',title=title,date='2025-02-01',
                      discovery_method='INDEX',discovery_endpoint=endpoint,
                      annotation='PENDING_ENRICHMENT',listing_ready_at='2025-02-02T00:00:00Z')
        evidence = dict(status='EVIDENCE_READY',canonical_url=record['url'],original_title=title,
                        publication_date=record['date'],teaser_evidence_type='API_ABSTRACT',
                        teaser_evidence_url=endpoint,
                        editorial_excerpt='The authors examine low energy nuclear reactions in palladium '
                                          'samples using deuterium loading and calorimetry.')
        state = dict(items={'one':record}, metadata_queue={'queue':dict(record,radar_listed='one')},
                     metadata_evidence={'queue':evidence})
        self.assertEqual(editorial_inventory.summary(state)['unique_pending'],1)
        evidence['teaser_evidence_url'] = 'https://example.org/fake'
        self.assertEqual(enrichment.automatic(state)[0],0)
        evidence['teaser_evidence_url'] = endpoint
        self.assertEqual(enrichment.automatic(state)[0],1)
        self.assertEqual(enrichment.automatic(state)[0],0)
        self.assertEqual(list(state['items']),['one'])
        self.assertEqual(state['items']['one']['date'],record['date'])
        self.assertEqual(state['items']['one']['original_title'],title)
        self.assertEqual(state['items']['one']['editorial_method'],'non_ai')
        self.assertNotEqual(state['items']['one']['title'],title)

    def test_only_exact_verified_zenodo_identifier_can_reconcile_urls(self):
        doi = '10.5281/zenodo.18070951'
        resolver = 'https://doi.org/'+doi
        self.assertTrue(enrichment.matching_location(resolver,'https://zenodo.org/doi/'+doi,doi))
        self.assertTrue(enrichment.matching_location(resolver,'https://zenodo.org/records/18070951',doi))
        self.assertFalse(enrichment.matching_location(resolver,'https://zenodo.org/records/18070952',doi))
        self.assertFalse(enrichment.matching_location(resolver,'https://example.org/doi/'+doi,doi))
        self.assertFalse(enrichment.matching_location(resolver,'https://zenodo.org/records/18070951',None))

    def test_evidence_retry_backs_off_and_keeps_recent_checks(self):
        state = {'metadata_queue':{'first':{'detected':'2026-12-25'},'retry':{}},
                 'metadata_evidence':{
                     'retry':{'status':'WAITING_FOR_EVIDENCE','last_verified':'2026-12-25','attempts':1}},
                 'route_audit':{'fast_completed_at':'2026-12-21','metadata':{
                     'first':{'status':'WAITING_FOR_EVIDENCE','last_verified':'2026-12-24'}}}}
        today = date(2026,12,26)
        client = Mock()
        with patch.object(enrichment.routes,'metadata_evidence',return_value={
            'status':'WAITING_FOR_EVIDENCE','last_verified':today.isoformat(),
        }) as lookup:
            self.assertEqual(enrichment.poll(state,today=today,client=client),1)
            self.assertEqual(enrichment.poll(state,today=today,client=client),0)
        lookup.assert_called_once_with(state['metadata_queue']['first'],client,'2026-12-26',ocr=True)
        self.assertEqual(state['metadata_evidence']['first']['attempts'],1)

    def test_bad_approval_does_not_block_next_file(self):
        state = {}
        with TemporaryDirectory() as root:
            path = Path(root)
            (path/'first.json').write_text('[{},{}]')
            with patch.object(enrichment,'approved',side_effect=[ValueError(),(1,2)]):
                self.assertEqual(enrichment.import_approvals(state,path),(1,2,True))
        self.assertEqual(state['editorial_approval_errors'],{'first.json:1':'ValueError'})

    def test_exact_duplicate_preserves_history_and_verified_date(self):
        doi = '10.5281/zenodo.18070951'
        title = 'Cold fusion bibliography'
        url = 'https://doi.org/'+doi
        item = dict(title=title,url=url,doi=doi,date='2025',source='DC')
        other = dict(item,url='https://zenodo.org/record/18070951',source='OA',date='2025-01-03')
        state = dict(metadata_queue={'a':item,'b':other},
                     metadata_evidence={'a':dict(status='EVIDENCE_READY',canonical_url=url,
                                                original_title=title,publication_date='2025-01-03')})
        self.assertEqual(enrichment.reconcile_queue(state,'2026-12-26'),
                         {'dates_refined':1,'duplicates_consolidated':1})
        self.assertEqual(state['metadata_queue']['a']['date'],'2025-01-03')
        self.assertEqual(state['editorial_duplicates']['b']['record'],other)
        self.assertEqual(state['metadata_queue']['a']['discovery_sources'],['DC','OA'])
        self.assertEqual(enrichment.reconcile_queue(state,'2026-12-26'),{})

    def test_confirmed_route_has_a_bounded_activation_slot(self):
        rows = [dict(source_id=sid,stage='QUALIFY',audited_channel=sid=='verified')
                for sid in ('new','verified','active')]
        status = {'active':{'active':True},'verified':{'retry':'2026-12-26'}}
        self.assertEqual([r['source_id'] for r in monitor.rotation(rows,status,'2026-12-26',1,1)],
                         ['active','verified','new'])

    def test_primary_russian_record_is_idempotent_and_exceptions_survive(self):
        url = 'https://example.org/news/lenr'
        title = 'Экспериментальные исследования LENR'
        record = dict(source='LENR',url=url,title=title,date='2025-03-01')
        evidence = dict(status='EVIDENCE_READY',canonical_url=url,original_title=title,
                        publication_date=record['date'],teaser_evidence_type='PUBLISHER_METADATA',
                        teaser_evidence_url=url)
        other = dict(record,url='https://example.org/news/other')
        state = dict(items={},metadata_queue={'bad':other,'ready':record},
                     metadata_evidence={'bad':evidence,'ready':evidence})
        directory = [dict(source_id='LENR',url='https://example.org/',name='НИЦ')]
        with (
            patch.object(monitor,'source_rows',return_value=directory),
            patch.object(monitor,'relevance',return_value='A'),
        ):
            self.assertEqual(enrichment.automatic(state),(1,True))
            self.assertEqual(enrichment.automatic(state),(0,False))
        self.assertIn('bad',state['metadata_queue'])
        self.assertEqual(state['editorial_exceptions']['bad'],'VERIFY_PUBLICATION_IDENTITY')
        self.assertEqual(len(state['items']),1)

    def test_even_verified_funding_requires_editorial_review(self):
        url = 'https://example.org/grants/call'
        title = 'Грантовый конкурс для исследователей низкоэнергетических ядерных реакций'
        row = dict(source='FUND',url=url,title=title,date='2025-03-01',grant=True)
        proof = dict(status='EVIDENCE_READY',canonical_url=url,original_title=title,
                     publication_date=row['date'],teaser_evidence_type='PUBLISHER_METADATA',
                     teaser_evidence_url=url)
        state = dict(items={},metadata_queue={'one':row},metadata_evidence={'one':proof})
        with patch.object(monitor,'source_rows',return_value=[dict(source_id='FUND',url=url)]):
            self.assertEqual(enrichment.automatic(state),(0,True))
        self.assertEqual(state['editorial_exceptions']['one'],'REVIEW_SOURCE_AND_ABSTRACT')
