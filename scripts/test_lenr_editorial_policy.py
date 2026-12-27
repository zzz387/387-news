import unittest

from scripts.lenr import editorial_policy as policy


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
