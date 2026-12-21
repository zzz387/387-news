import unittest

from scripts.lenr import enrichment, parse, recovery_pipeline


class CatalogueTests(unittest.TestCase):
    def test_brillouin_cards_require_own_pdf_and_capture_observed_fields(self):
        def card(href):
            return f"""<div class="member"><div class="member-date">2026.05.06</div>
            <div class="member-title"><a href="{href}">Executive appointment</a></div>
            <div class="member-content">The company describes its research programme.</div></div>"""
        own = '/wp-content/uploads/2026/05/release.pdf'
        raw = (card(own)+card(own)+card('https://unrelated.org'+own)).encode()
        rows, _, method = parse.parse(raw,'https://brillouinenergy.com/news','text/html')
        self.assertEqual(method,'HTML')
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['date'],'2026-05-06')
        self.assertEqual(rows[0]['url'],'https://brillouinenergy.com'+own)
        self.assertIn('research programme',rows[0]['description'])

    def test_nti_card_keeps_item_identity_and_date_from_listing(self):
        raw = b'''<div class="news-list"><a href="?ELEMENT_ID=42"><span>07.12.2026</span>
            <div class="news-list__title"><a href="?ELEMENT_ID=42">An article</a></div></a></div>'''
        rows, links, _ = parse.parse(raw,'https://nti.fund/about/news/','text/html')
        self.assertEqual(rows[0]['date'],'2026-12-07')
        self.assertEqual(rows[0]['title'],'An article')
        self.assertEqual(links,['https://nti.fund/about/news/?ELEMENT_ID=42'])
        self.assertFalse(rows[0]['description'])

    def test_jstage_uses_publication_year_not_updated_timestamp(self):
        body = b'''<feed><entry><title>A study</title><link href="https://www.jstage.jst.go.jp/article/a/1"/>
          <pubyear>1989</pubyear><doi>10.1234/abc</doi><updated>2026-12-01</updated></entry></feed>'''
        rows,_,_ = parse.parse(body,'https://api.jstage.jst.go.jp/searchapi/do','application/xml')
        self.assertEqual(rows[0]['date'],'1989')
        self.assertEqual(rows[0]['doi'],'10.1234/abc')

    def test_only_new_parser_reopens_an_existing_attempt(self):
        endpoint='https://brillouinenergy.com/news'
        entry={'endpoint':endpoint,'parser':'brillouin-card-v1'}
        row={'canonical_domain':None}
        self.assertEqual(recovery_pipeline.candidates(row,{'routes':[entry]},
            [{'endpoint':endpoint,'result':'NO_PUBLICATION_METADATA'}],{},False),[entry])
        self.assertFalse(recovery_pipeline.candidates(row,{'routes':[entry]},
            [{'endpoint':endpoint,'parser':entry['parser']}],{},False))

    def test_editorial_summary_does_not_count_archive_duplicate_as_ready(self):
        s=dict(items={'existing':dict(title='Old title',url='https://example.com/a')},
               metadata_queue={'old':dict(title='Old title',url='https://example.com/a'),
                               'pdf':dict(title='PDF',url='https://example.com/b.pdf'),
                               'new':dict(title='New',url='https://example.com/c')},
               metadata_evidence={'new':dict(status='EVIDENCE_READY')})
        self.assertEqual(enrichment.queue_summary(s),
                         {'ALREADY_PUBLISHED':1,'PDF_TEXT_OR_OCR':1,'EDITORIAL_REVIEW':1})
