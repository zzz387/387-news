"""Regression coverage for independent recovery and its attribution gate."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.lenr import source_recovery as recovery


class Fixture:
    def __init__(self, issn):
        self.issn = issn
        self.requests = 0

    def get(self, url):
        self.requests += 1
        entry = {'ISSN':[self.issn],'title':['Lattice confinement fusion experiment'],
                 'URL':'https://doi.org/10.1000/recovery','published':{'date-parts':[[2026,12,16]]},
                 'abstract':'The paper reports a test of nuclear reactions in a metal lattice. '*3}
        return url,200,{'content-type':'application/json'},json.dumps({'message':{'items':[entry]}}).encode()

    def restore_policy(self,state):
        pass

    def save_policy(self,state):
        pass


class RecoveryTests(unittest.TestCase):
    def test_scoped_recovery_preserves_audits_and_waits_for_sufficient_metadata(self):
        plan = dict(scope='issn',identity='1476-4687',
                    endpoint='https://api.crossref.org/journals/1476-4687/works?rows=5')
        registry = {'NAT':dict(priority='P1',group='Журналы',routes=[plan])}
        history = dict(initial_fast_completed_at='2026-12-21T11:53:28Z',
                       results={'NAT':{'current_status':'ROUTE_UNCONFIRMED'}},alternative_results={})
        original = dict(route_audit=history,items={'material':{'description':'Retained public card'}},
                        metadata_queue={'pending':{'id':'pending'}})
        with TemporaryDirectory() as temp,patch.object(recovery,'plans',return_value=registry):
            state = Path(temp)/'state.json'
            state.write_text(json.dumps(original))
            wrong = Fixture('1234-5678')
            recovery.run(state,client=wrong,today='2026-12-21')
            saved = json.loads(state.read_text())
            self.assertEqual(saved['source_recovery']['checks']['NAT']['status'],'RESEARCH_CONTINUES')
            self.assertEqual(saved['source_recovery']['checks']['NAT']['attempts'][0]['dated'],0)
            recovery.run(state,client=wrong,today='2026-12-22')
            self.assertEqual(wrong.requests,1)
            state.write_text(json.dumps(original))
            recovery.run(state,client=Fixture('1476-4687'),today='2026-12-21')
            saved = json.loads(state.read_text())
            self.assertEqual(recovery.effective(saved)['NAT']['current_status'],'BIBLIOGRAPHIC')
            self.assertEqual({key:saved[key] for key in original},original)

    def test_activity_control_reuses_a_proved_older_subject_sample(self):
        plan = dict(scope='issn',identity='1476-4687',
                    endpoint='https://api.crossref.org/journals/1476-4687/works?rows=5',
                    activity_endpoint='https://api.crossref.org/journals/1476-4687/works?rows=1')
        old = dict(endpoint=plan['endpoint'],scope='issn',identity='1476-4687',adapter='API',
                   method='BIBLIOGRAPHIC',sample_material_date='1989-01-01')
        test, proof = recovery.confirm_activity(plan,old,Fixture('1476-4687'),'2026-12-21',float('inf'))
        self.assertEqual(test['result'],'ACTIVE_CATALOGUE')
        self.assertEqual(proof['sample_material_date'],'1989-01-01')
        self.assertEqual(proof['activity_record_date'],'2026-12-16')

    def test_project_award_and_direct_publisher_scope_are_exact(self):
        self.assertFalse(recovery.scope({'awards':['19519740']},{'scope':'award','identity':'951974'}))
        official = {'scope':'official','identity':'example.org','article_path':r'/articles/[^/]+$'}
        self.assertFalse(recovery.scope({'url':'https://foreign.example/articles/1'},official))
        self.assertTrue(recovery.scope({'url':'https://www.example.org/articles/1'},official))


if __name__ == '__main__':
    unittest.main()
