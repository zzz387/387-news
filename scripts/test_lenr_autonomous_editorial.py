from datetime import date
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.lenr import enrichment, monitor


class AutonomousEditorialTests(unittest.TestCase):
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
