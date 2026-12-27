from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import generation_runtime
from scripts.lenr import enrichment, gemini_editorial, monitor


class EditorialBatchTests(unittest.TestCase):
    def setUp(self):
        title = 'Experimental investigations of cold fusion in titanium'
        url = 'https://example.org/research/experiment'
        self.state = dict(items={},metadata_queue={'one':dict(title=title,url=url,
            doi='10.1000/example',source='LENR',date='2025-03-01')},
            metadata_evidence={'one':dict(status='EVIDENCE_READY',canonical_url=url,
                original_title=title,publication_date='2025-03-01',teaser_evidence_type='PUBLISHER_METADATA',
                teaser_evidence_url=url,editorial_excerpt=('The authors report a calorimetry experiment '
                    'investigating titanium under conditions associated with cold fusion. '
                    'They describe instruments and a repeatability check.'))})
        self.response = dict(queue_id='one',title_ru='Калориметрическое исследование холодного синтеза в титане',
            description_ru='Авторы описывают эксперимент с титаном в контексте холодного ядерного синтеза. '
                           'В аннотации указано, что они изучали повторяемость измерений.',
            relevance='A',tags=['Экспериментальные исследования'],publication_type='Материал источника',
            editorial_decision='PUBLISH',editorial_reason='')
        self.budget = generation_runtime.RequestBudget(
            dict(day=datetime.now(timezone.utc).date().isoformat(),requests=6,models={},cooldowns={}),
            gap=0,seconds=300)

    def simulate(self, outfile, response=None, status=None):
        def generate(prompt, **kwargs):
            self.assertNotIn('https://example.org',prompt)
            self.budget.reserve(kwargs['selected_model'])
            if status:
                raise status
            return {'records':response if response is not None else [self.response]}
        return gemini_editorial.generate(self.state,self.budget,outfile,
            model='gemini-3.1-flash-lite',free_limit=80,generate_batch=generate)

    def test_batch_is_partial_idempotent_and_preserves_identity(self):
        with TemporaryDirectory() as root:
            output = Path(root)/'bundle.json'
            unknown = dict(self.response,queue_id='intruder')
            self.assertEqual(self.simulate(output,[unknown,self.response]),'OK')
            bundle = json.loads(output.read_text())
            self.assertEqual(self.budget.ledger['lenr_editorial_requests'],1)
            self.assertEqual(gemini_editorial.consume(self.state,bundle),1)
            self.assertEqual(gemini_editorial.consume(self.state,bundle),0)
            article, = self.state['items'].values()
            self.assertEqual(article['editorial_method'],'gemini')
            self.assertTrue(article['ai_used'])
            self.assertEqual(article['doi'],'10.1000/example')
            self.assertEqual(article['date'],'2025-03-01')
            self.assertEqual(article['source'],'LENR')

    def test_unfounded_figure_or_changed_evidence_cannot_be_imported(self):
        with TemporaryDirectory() as root:
            output = Path(root)/'bundle.json'
            wrong = dict(self.response,description_ru=self.response['description_ru']+' Установка выдала 500 ватт.')
            self.assertEqual(self.simulate(output,[wrong]),'INVALID_RESPONSE')
            self.assertEqual(self.simulate(output),'OK')
            self.state['metadata_evidence']['one']['editorial_excerpt'] += ' A correction was issued.'
            self.assertEqual(gemini_editorial.consume(self.state,json.loads(output.read_text())),0)

    def test_no_text_no_quota_and_provider_failure_leave_fallback_available(self):
        with TemporaryDirectory() as root:
            output = Path(root)/'bundle.json'
            model = 'gemini-3.1-flash-lite'
            provider = Mock()
            self.assertEqual(gemini_editorial.generate(self.state,self.budget,output,
                model=model,free_limit=25,generate_batch=provider),'NEWSPAPER_RESERVE')
            provider.assert_not_called()
            self.assertEqual(self.simulate(output,status=generation_runtime.GenerationPaused()),
                             'PROVIDER_DEFERRED')
            self.assertEqual(len(self.state['metadata_queue']),1)
            self.state['metadata_evidence']['one'].pop('editorial_excerpt')
            self.assertIsNone(gemini_editorial.basis(self.state,'one'))
            directory = [dict(source_id='LENR',url='https://example.org/',name='НИЦ')]
            with patch.object(monitor,'source_rows',return_value=directory):
                self.assertEqual(enrichment.automatic(self.state),(1,False))
            article, = self.state['items'].values()
            self.assertFalse(article['ai_used'])
            self.assertEqual(article['translation_method'],'bibliographic_template')
            self.assertIn('cold fusion',article['original_title'])
            self.assertFalse(any('Материал по теме' in key for key in monitor.keys(article)))


if __name__=='__main__':
    unittest.main()
