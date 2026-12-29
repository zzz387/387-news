from datetime import date, datetime, timezone
from unittest import TestCase
from unittest.mock import patch

from scripts.lenr import backfill, coverage_report, enrichment, monitor, network, parse, routes
import json


class ContinuousCoverageTests(TestCase):
    def test_rolls_forward_without_replacing_saved_ranges(self):
        state = {'default_end':'2026-12-17'}
        current = backfill.archive_windows(state,date(2026,12,29))
        self.assertIn((date(2025,1,1),date(2025,12,31),False),current)
        self.assertIn((date(2026,1,1),date(2026,12,17),False),current)
        self.assertIn((date(2026,12,18),date(2026,12,29),True),current)
        self.assertEqual(backfill.archive_windows(state,date(2026,12,29)),current)
        final = backfill.archive_windows(state,date(2027,1,1))
        self.assertEqual(final[-1],(date(2026,12,30),date(2026,12,31),True))
        self.assertEqual(backfill.archive_windows(state,date(2027,1,8))[-1],
                         (date(2026,12,1),date(2026,12,31),True))

    def test_month_requires_proof_for_every_day(self):
        state={'backfill':{'jobs':{'first':{'source':'X','year':'2026','left':'2026-12-01',
                                           'right':'2026-12-17','finished':True,'status':'complete'},
                                   'second':{'source':'X','year':'2026','left':'2026-12-18',
                                             'right':'2026-12-31','finished':True,'status':'partial'}}}}
        self.assertEqual(list(coverage_report.archive_rows(state))[-1][2:5],(17,31,'PARTIAL'))
        state['backfill']['jobs']['second']['status']='complete'
        self.assertEqual(list(coverage_report.archive_rows(state))[-1][2:5],(31,31,'COMPLETE'))

    def test_robots_redirect_chain_honors_final_policy(self):
        client = network.Client()
        responses=[(301,{'location':'https://s.example.org/robots.txt'},b''),
                   (302,{'location':'https://www.s.example.org/robots.txt'},b''),
                   (200,{},b'User-agent: 387NewsLENR\nDisallow: /hidden')]
        with patch.object(client,'request',side_effect=responses) as requests:
            with self.assertRaisesRegex(network.FetchError,'ROBOTS_DENIED'):
                client.get('http://s.example.org/hidden',allow_http=True)
            self.assertEqual(requests.call_count,3)

    def test_dublin_core_supports_mixed_case_and_issued_date(self):
        body=b"""<meta name="DCTERMS.Title" content="Cold fusion study">
        <meta name="DCTERMS.Issued" content="2026-12-28">
        <meta name="DC.Identifier" content="doi:10.1234/fixture">
        <meta name="DC.Description.Abstract" content="An original abstract">"""
        [item],_,_ = parse.parse(body,'https://s.example.org/article/1','text/html')
        self.assertEqual((item['date'],item['doi'],item['description']),
                         ('2026-12-28','10.1234/fixture','An original abstract'))

    def test_productive_channel_runs_again_after_six_hours(self):
        source={'source_id':'ZEN','stage':'QUALIFY'}
        state={'ZEN':{'active':True,'success':'2026-12-29','attempted_at':'2026-12-29T04:30:00Z'}}
        self.assertEqual(monitor.rotation([source],state,'2026-12-29',1,1,
                                         now=datetime(2026,12,29,9,tzinfo=timezone.utc)),[])
        self.assertEqual(monitor.rotation([source],state,'2026-12-29',1,1,
                                         now=datetime(2026,12,29,11,tzinfo=timezone.utc)),[source])

    def test_version_collapse_needs_shared_concept_and_same_complete_abstract(self):
        endpoint='https://api.datacite.org/dois/10.5281%2Fzenodo.111'
        body=json.dumps({'data':{'attributes':{
            'descriptions':[{'descriptionType':'Abstract','description':'X'*1200+'Ending A'}],
            'relatedIdentifiers':[
            {'relationType':'IsVersionOf','relatedIdentifierType':'DOI','relatedIdentifier':'10.5281/zenodo.110'}]}}})
        proof=routes.repository_version(body,endpoint,'10.5281/zenodo.111')
        changed=routes.repository_version(body.replace('Ending A','Ending B'),endpoint,'10.5281/zenodo.111')
        self.assertNotEqual(proof['abstract_sha256'],changed['abstract_sha256'])
        retained={'status':'EVIDENCE_READY',**proof}
        state={'metadata_evidence':{'x':retained}}
        self.assertEqual(enrichment.same_repository_version(state,proof,['x']),'x')
        self.assertIsNone(enrichment.same_repository_version(
            state,{**proof,'concept_dois':['10.5281/zenodo.222']},['x']))
        self.assertIsNone(enrichment.same_repository_version(
            state,{**proof,'abstract_sha256':'different'},['x']))
