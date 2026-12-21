"""The planner preserves audit history and each result is merged at most once."""
import json
import unittest
from unittest.mock import patch

from scripts.lenr import parse, recovery_pipeline as pipeline


class RecoveryPipelineTests(unittest.TestCase):
    def test_domain_and_scope_partition(self):
        rows = {str(n):dict(source_name=str(n),priority='P1',canonical_domain=f'example{n%5}.org',
                            candidate_endpoints=[f'https://example{n%5}.org/news']) for n in range(50)}
        rows['restricted'] = dict(source_name='Restricted',priority='P1',canonical_domain='a.example',
                                  candidate_endpoints=['https://a.example/'])
        state = dict(route_audit={'results':{}},sources={'0':{'active':True}})
        restricted = dict(owner_action='Permission required',routes=[])
        with patch.object(pipeline,'inventory',return_value=rows),patch.object(
                pipeline.recovery,'plans',return_value={'restricted':restricted}):
            lanes = pipeline.plan(state,'2026-12-21')
            subset = pipeline.plan(state,'2026-12-21','1, 2')
            self.assertEqual({row['id'] for entries in subset.values() for row in entries},{'1','2'})
            self.assertIn('OWNER_ACTION',{r['status'] for r in pipeline.queue(state,'2026-12-21')})
        union = set()
        for lane in lanes.values():
            domains = {pipeline.sources.host(r['task'][1]['endpoint']) for r in lane}
            self.assertTrue(domains.isdisjoint(union))
            union.update(domains)
            self.assertLessEqual(len(lane),pipeline.PER_SHARD)
            self.assertTrue(all(r['id'] not in ('0','restricted') for r in lane))
        self.assertEqual(len(union),5)

    def test_merge_idempotence_and_newer_status_preservation(self):
        state = dict(route_audit={'original':True},items={'existing':True})
        row = dict(attempts=[{'endpoint':'https://example.org','result':'HTTP_429'}],next_check='2027-01-03')
        patch_one = dict(batch='one',checked='2026-12-21',requests=1,results={
            'sid':dict(key='recipe',count=0,previous=pipeline.digest({}),check=row)})
        self.assertEqual(pipeline.merge(state,[patch_one]),1)
        self.assertEqual(pipeline.merge(state,[patch_one]),0)
        self.assertEqual(pipeline.merge(state,[{**patch_one,'batch':'other'}]),0)
        task = state['source_recovery']['v2']['tasks']['sid']['recipe']
        self.assertEqual(task['next_check'],'2026-12-22')
        self.assertEqual(task['status'],'TEMPORARY_FAILURE')
        self.assertEqual(state['route_audit'],{'original':True})
        self.assertEqual(state['items'],{'existing':True})

    def test_json_feed_publication_and_repository_metadata(self):
        sample = dict(version='https://jsonfeed.org/version/1.1',items=[
            dict(id='one',url='/news/one',title='One',date_modified='2026-12-21'),
            dict(id='two',url='/news/two',title='Two',date_published='2026-12-20',summary='Description')])
        rows,_,kind = parse.parse(json.dumps(sample).encode(),'https://example.org/feed.json','application/feed+json')
        self.assertEqual(kind,'API')
        self.assertIsNone(rows[0]['date'])
        self.assertEqual(rows[1]['url'],'https://example.org/news/two')
        self.assertEqual(rows[1]['date'],'2026-12-20')
        zenodo = {'hits':{'hits':[{'id':222,'metadata':{'title':'A study','publication_date':'2026-12-21',
                  'description':'An author abstract','doi':'10.5281/zenodo.222'}}]}}
        rows,_,_ = parse.parse(json.dumps(zenodo).encode(),'https://zenodo.org/api/records','application/json')
        self.assertEqual(rows[0]['url'],'https://zenodo.org/records/222')


if __name__ == '__main__':
    unittest.main()
