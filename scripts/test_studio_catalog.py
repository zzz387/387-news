import copy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import studio_catalog as catalog, news, site_checks, check_studios

ROOT=Path(__file__).resolve().parents[1]

class StudioCatalogTests(unittest.TestCase):
    def setUp(self):self.data=json.loads((ROOT/'studio/studios.json').read_text())
    def test_exact_research_selection_and_halls(self):
        self.assertEqual([s['id'] for s in self.data['studios']],list(range(1,16)))
        self.assertEqual([s['name'] for s in self.data['studios']],['Леонардо','Forlorn Studio','Cross+Studio','Фотофабрика','BASE','8bit Studio','LO/ST Pravda','Best Memories','Marymoon','Transform Studio','PROSTRANSTVO','Мимика Москва','Арт Винтаж','INSIDE','WoodStudios'])
        self.assertEqual(sum(len(s['halls']) for s in self.data['studios']),20)
        self.assertEqual(self.data['studios'][6]['halls'][0]['name'],'Линен')
        self.assertIn('полимерный снег',self.data['studios'][1]['notes'])
        self.assertTrue(all(s['latitude'] is not None and s['longitude'] is not None and s['coordinateVerification'] for s in self.data['studios']))
        catalog.validate(self.data)
    def test_no_unlicensed_photo_is_published(self):
        for s in self.data['studios']:
            markup=catalog.gallery(s)
            if not catalog.approved_images(s):
                self.assertNotIn('<img',markup)
                self.assertIn('Смотреть фотографии',markup)
        s=copy.deepcopy(self.data['studios'][1]);s['images'][0].update(permissionStatus='approved',rightsHolder='Fixture owner',usageBasis='Written permission fixture')
        self.assertIn('loading="lazy"',catalog.gallery(s))
        s['images'][0]['usageBasis']=None
        self.assertNotIn('<img',catalog.gallery(s))
    def test_null_values_and_coordinates_fail_safely(self):
        s=copy.deepcopy(self.data['studios'][0]);s['priceFrom']=None
        self.assertIn('Уточнить на сайте',catalog.table_row(s))
        self.data['studios'][0]['longitude']=None
        self.data['studios'][0]['coordinateVerification']=None
        self.data['studios'][0]['latitude']=55.8
        with self.assertRaises(ValueError):catalog.validate(self.data)
        self.data['studios'][0]['longitude']=37.5
        with self.assertRaises(ValueError):catalog.validate(self.data)
    def test_hidden_studio_is_removed_from_every_projection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'studio').mkdir()
            self.data['studios'][0]['status']='hidden'
            (root/'studio/studios.json').write_text(json.dumps(self.data))
            result=catalog.build(root)
            self.assertEqual(result['studios'],14)
            page=(root/'studio/index.html').read_text()
            self.assertNotIn('id="leonardo"',page)
            self.assertNotIn('"slug": "leonardo"',page)
    def test_package_includes_studio_and_does_not_change_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'source';(root/'studio').mkdir(parents=True);(root/'issues/2026-01-01').mkdir(parents=True)
            historic=root/'issues/2026-01-01/index.html';historic.write_bytes(b'Immutable archive')
            (root/'studio/index.html').write_text('<h1>Public studio catalog</h1>')
            (root/'studio/studios.json').write_text('{"studios":[]}')
            (root/'index.html').write_text('<a href="/studio/">Studios</a>')
            dest=site_checks.package(root,Path(tmp)/'public')
            self.assertTrue((dest/'studio/studios.json').is_file())
            self.assertEqual(historic.read_bytes(),b'Immutable archive')
    def test_navigation_and_sitemap_are_persistent(self):
        with patch.object(news,'ROOT',ROOT):
            for context in ['news','art-index','art-genre']:
                self.assertIn('href="/studio/"',news.navigation(context))
            self.assertIn('<loc>https://387.su/studio</loc>',news.sitemap())
    def test_public_verification_checks_exact_data_and_home_navigation(self):
        studio=(ROOT/'studio/index.html').read_text()
        pages={'/studio':studio,'/':'<a href="/studio/">Фотостудии</a>',
               '/archive/':'<h1>Архив</h1>','/sitemap.xml':'https://387.su/studio</loc>'}
        pages.update({'/assets/'+name:(ROOT/'assets'/name).read_text() for name in ['studio.css','studio.js']})
        with patch.object(check_studios,'fetch',side_effect=lambda url:(200,url,pages[url.removeprefix('https://387.su')].encode())):
            self.assertEqual(check_studios.verify_public()['coordinates'],15)
            pages['/']='<h1>No menu</h1>'
            with self.assertRaisesRegex(RuntimeError,'navigation'):check_studios.verify_public()
    def test_audit_never_modifies_catalog_and_marks_changes(self):
        before=copy.deepcopy(self.data)
        with patch.object(check_studios,'check',side_effect=lambda u:dict(url=u,status=200,sha256='new')):
            url=self.data['studios'][0]['officialUrl']
            result=check_studios.audit(self.data,previous={'links':[dict(url=url,sha256='old')]})
        self.assertEqual(self.data,before)
        self.assertTrue(next(r for r in result['links'] if r['url']==url)['changedSincePrevious'])
        self.assertIn('reviewRequired',result)

if __name__=='__main__':unittest.main()
