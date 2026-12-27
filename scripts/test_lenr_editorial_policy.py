import json
import unittest
from unittest.mock import Mock

from scripts.lenr import editorial_policy as policy, routes


class EditorialPolicyTests(unittest.TestCase):
    def test_geophysics_hypothesis(self):
        category, _ = policy.classify(
            "LENR and the isotope composition of Earth's crust",
            "The author proposes a nuclear transmutation model for isotope abundance in geological samples.")
        self.assertEqual(category, 'D')
        self.assertTrue(policy.hypothesis(category, '', ''))

    def test_incidental_reference(self):
        self.assertEqual(policy.classify('War and oil prices',
                                        'The report mentions LENR in a closing aside.')[0], 'E')
        self.assertIsNone(policy.classify('Cold fusion research', '')[0])

    def test_plain_theoretical_preprint_does_not_inherit_hypothesis_tag(self):
        title = 'Theoretical model of palladium lattice in cold fusion'
        excerpt = 'The paper models palladium and deuterium transport in a lattice.'
        self.assertEqual(policy.classify(title, excerpt)[0], 'B')
        self.assertFalse(policy.hypothesis('B', title, excerpt))

    def test_scoped_computing_records_stay_outside(self):
        self.assertEqual(policy.classify('Cold fusion metaphor in cryptanalysis','')[0],'E')
        self.assertEqual(policy.classify('Cold fusion metaphor in nuclear bomb design','')[0],'E')
        self.assertEqual(policy.classify('Mitochondrial fusion',
                                        'The paper concerns membranes and organelles.')[0], 'E')

    def test_exact_repository_doi_and_canonical_record(self):
        title = 'Cold fusion mechanism in a lattice'
        doi = '10.5281/zenodo.111'
        url = 'https://zenodo.org/records/111'
        payload = {'data':{'attributes':{'doi':doi,'titles':[{'title':title}],'url':url,
                    'dates':[{'dateType':'Issued','date':'2025-03-01'}],
                    'descriptions':[{'descriptionType':'Abstract','description':
                        'The manuscript describes a model for cold fusion in a palladium lattice and the proposed role of deuterium.'}]}}}
        client = Mock()
        client.get.return_value = ('https://api.datacite.org/dois/'+doi,200,
                                   {'content-type':'application/json'},json.dumps(payload).encode())
        result = routes.metadata_evidence(dict(title=title,url=url,doi=doi,date='2025-03-01'),
                                          client,'2026-12-27')
        self.assertEqual(result['canonical_url'],url)
        self.assertEqual(result['status'],'EVIDENCE_READY')
        client.get.assert_called_once_with('https://api.datacite.org/dois/10.5281%2Fzenodo.111')
