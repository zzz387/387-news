"""The planner preserves audit history and each result is merged at most once."""
import json
import unittest
from unittest.mock import patch

from scripts.lenr import backfill, discovery, monitor, parse, recovery_pipeline as pipeline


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

    def test_advertised_routes_keep_owner_and_discovery_proof(self):
        body = b'''<link rel="alternate" type="application/feed+json" href="/news/feed.json">
          <link rel="https://api.w.org/" href="/wp-json/">
          <link rel="alternate" type="application/rss+xml" href="https://other.example/feed">
          <link rel="alternate" type="application/rss+xml" href="/private?token=hidden">
          <a href="/news/">News</a><a href="/repository/oai">OAI-PMH</a>'''
        base = 'https://example.org/'
        links,platform = discovery.observations(body,base,'text/html','example.org')
        self.assertEqual(platform,'wordpress')
        self.assertEqual([link['kind'] for link in links],['JSON_FEED','WORDPRESS','RSS','CATALOGUE','OAI_PMH'])
        self.assertIn('metadataPrefix=oai_dc',links[-1]['endpoint'])
        recipes = pipeline.candidates(
            dict(canonical_domain='example.org',candidate_endpoints=[base]),{},
            [dict(endpoint=base,result='NO_PUBLICATION_METADATA',discovered=links,
                  discovery_version=discovery.VERSION)],{},False)
        self.assertEqual([recipe['endpoint'] for recipe in recipes],[link['endpoint'] for link in links])
        self.assertTrue(all(recipe['discovered_from']==base for recipe in recipes))

    def test_crossref_window_preserves_award_and_caps_payload(self):
        target = monitor.channel_url(
            'https://api.crossref.org/works?rows=1000&filter=award.number:951974',
            '2026-12-15','2026-12-22')
        self.assertIn('rows=20',target)
        self.assertIn('award.number%3A951974',target)
        self.assertIn('until-pub-date%3A2026-12-22',target)
        self.assertNotIn('query.bibliographic',target)

    def test_openaire_attribution_requires_project_relation(self):
        graph_id = 'corda__h2020::0768604c0c7f1562e30292d6fce7e42b'
        item = {'title':{'$':'Published article'},
                'pid':{'@classid':'doi','$':'10.1234/abc'},
                'relevantdate':{'@classid':'issued','$':'2025-02-01'},
                'dateofacceptance':{'$':'2025-02-03'},
                'description':{'$':'<p>Publisher abstract.</p>'},
                'rels':{'rel':[{'to':{'@type':'organization'},'code':{'$':'123456'}},
                               {'to':{'@type':'project'},'code':{'$':'951974'}},
                               {'@inferred':False,'to':{'@type':'project','@class':'isProducedBy','$':graph_id}},
                               {'@inferred':True,'to':{'@type':'project','@class':'isProducedBy','$':'corda__h2020::'+'a'*32}}]}}
        payload = {'response':{'results':{'result':{
            'metadata':{'oaf:entity':{'oaf:result':item}}}}}}
        rows,_,kind = parse.parse(json.dumps(payload).encode(),
                                  'https://api.openaire.eu/search/publications?projectID=951974','application/json')
        self.assertEqual(kind,'API')
        self.assertEqual(rows[0]['url'],'https://doi.org/10.1234/abc')
        self.assertEqual(rows[0]['date'],'2025-02-01')
        self.assertEqual(rows[0]['awards'],['951974'])
        self.assertEqual(rows[0]['projects'],[graph_id])
        self.assertTrue(pipeline.recovery.scope(rows[0],dict(scope='openaire_project',identity=graph_id)))

    def test_openaire_valid_empty_window_has_null_results(self):
        body = b'{"response":{"header":{"total":{"$":0}},"results":null}}'
        endpoint = 'https://api.openaire.eu/search/publications?projectID=951974'
        self.assertEqual(parse.parse(body,endpoint,'application/json'),([],[],'API'))
        self.assertTrue(parse.empty_collection(body,'API'))

    def test_openaire_missing_relationships_keep_valid_publications(self):
        item = {'title':{'$':'Published LENR article'},'pid':[{'@classid':'doi','$':None},
                 {'@classid':'doi','$':'10.1234/abc'}],'children':None,'rels':{'rel':{'to':None}}}
        payload = {'response':{'results':{'result':[
            {'metadata':None},{'metadata':{'oaf:entity':{'oaf:result':item}}}]}}}
        rows,_,kind = parse.parse(json.dumps(payload).encode(),
                                  'https://api.openaire.eu/search/publications','application/json')
        self.assertEqual(kind,'API')
        self.assertEqual([row['url'] for row in rows],['https://doi.org/10.1234/abc'])
        self.assertEqual(rows[0]['projects'],[])

    def test_following_official_listing_links_does_not_refetch_fragments(self):
        body = b'''<a href="#content">Skip</a><a href="?utm_source=nav#news">News</a>
                  <a href="/news/article#top">Article</a><a href="/news/article?utm_medium=nav">Read</a>
                  <a href="https://elsewhere.example/news/item">Unrelated</a>'''
        base = 'https://example.org/news/index.html'
        recipe = dict(scope='official',identity='example.org',article_path=r'^/news/.+')
        self.assertEqual(pipeline.recovery.official_links(body,base,'text/html',recipe),
                         ['https://example.org/news/article'])

    def test_archive_reopens_failed_year_once_with_verified_route(self):
        old_url = 'https://cleanhme.eu/?feed=rss2'
        new_url = 'https://api.openaire.eu/search/publications?projectID=951974'
        job = dict(source='CHME',year='2025',left='2025-01-01',right='2025-12-31',
                   queue=[],seen_urls=[old_url],finished=True)
        batch = dict(jobs={'2025/CHME':job},coverage={'2025':{'CHME':{'errors':3}}})
        ids = {'CHME':{'stage':'QUALIFY','source_id':'CHME'}}
        recovered = {'CHME':{'endpoint':new_url}}
        backfill.reconcile(batch,ids,recovered)
        self.assertIn('fromDateAccepted=2025-01-01',job['queue'][0])
        self.assertEqual(job['seen_urls'],[old_url])
        self.assertFalse(job['finished'])
        job['seen_urls'].append(job['queue'].pop())
        backfill.reconcile(batch,ids,recovered)
        self.assertEqual(job['queue'],[])

    def test_news_sitemap_uses_publication_date_and_never_lastmod(self):
        body = b"""<urlset xmlns:n="http://www.google.com/schemas/sitemap-news/0.9">
          <url><loc>https://example.org/research/a</loc><lastmod>2026-03-20</lastmod>
            <n:news><n:publication_date>2025-02-01</n:publication_date><n:title>Cold fusion research</n:title></n:news>
          </url>
          <url><loc>https://example.org/two</loc><lastmod>2026-04-04</lastmod></url></urlset>"""
        rows, links, method = parse.parse(body,'https://example.org/news.xml','application/xml')
        self.assertEqual(method,'SITEMAP')
        self.assertEqual(len(links),2)
        self.assertEqual([(r['title'],r['date']) for r in rows],[('Cold fusion research','2025-02-01')])


if __name__ == '__main__':
    unittest.main()
