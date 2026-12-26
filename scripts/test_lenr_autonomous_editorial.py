import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.lenr import enrichment, monitor


class AutonomousEditorialTests(unittest.TestCase):
    def test_bad_approval_does_not_block_next_file(self):
        state = {}
        with TemporaryDirectory() as root:
            path = Path(root)
            (path/'first.json').touch()
            (path/'second.json').touch()
            with patch.object(enrichment,'approved',side_effect=[ValueError(),(1,2)]):
                self.assertEqual(enrichment.import_approvals(state,path),(1,2,True))
        self.assertEqual(state['editorial_approval_errors'],{'first.json':'ValueError'})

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
        self.assertEqual(state['editorial_exceptions']['bad'],'EXISTING_PUBLICATION_MATCH')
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
