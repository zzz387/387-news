from datetime import datetime, timezone
from unittest import TestCase

from scripts.lenr import editor_model as model, gemini_editorial, manual_editor as editor
from scripts.project_status import snapshot

NOW=datetime(2026,12,30,12,tzinfo=timezone.utc)
URL='https://example.org/cold-fusion-study'


class ManualEditorTests(TestCase):
    def setUp(self):
        self.state={'items':{}}

    def publish(self):
        report=editor.change(self.state,{'id':'one','operation':'publish','relevant':True,
            'fields':{'url':URL,'original_title':'Cold fusion experiments with palladium','title_ru':'Холодный синтез'}},NOW)
        return report['record_id']

    def edit(self,uid,operation='update',expected=None,**data):
        return editor.change(self.state,dict(id=operation,operation=operation,record_id=uid,
            expected=expected or model.revision(self.state['items'][uid]),**data),NOW)

    def test_minimal_manual_publication_and_idempotency(self):
        uid=self.publish()
        copy=self.state['items'][uid]
        self.assertEqual(copy['date_kind'],'discovery')
        self.assertEqual(copy['description'],'')
        self.assertEqual(editor.change(self.state,{'id':'one','operation':'publish'},NOW)['record_id'],uid)
        self.assertEqual(len(self.state['items']),1)

    def test_manual_locks_and_optimistic_conflict(self):
        uid=self.publish()
        old_token=model.revision(self.state['items'][uid])
        self.edit(uid,fields={'title_ru':'Эксперименты с палладием'})
        row=self.state['items'][uid]
        automated=model.preserve(row,{**row,'title_ru':'Автоматический заголовок','title':'Автоматический заголовок',
                                      'language':'en'})
        self.assertEqual(automated['title'],'Эксперименты с палладием')
        self.assertEqual(automated['language'],'en')
        self.assertEqual(automated['editor_auto']['title_ru'],'Автоматический заголовок')
        with self.assertRaisesRegex(ValueError,'REVISION_CONFLICT'):
            self.edit(uid,operation='hide',expected=old_token)

    def test_unpublish_and_restore_preserve_card_identity(self):
        uid=self.publish()
        self.edit(uid,operation='hide')
        self.assertEqual(model.visible_items(self.state),[])
        self.assertEqual(snapshot(self.state)['items'],0)
        self.edit(uid,operation='restore')
        self.assertEqual(model.visible_items(self.state)[0]['id'],uid)
        self.assertEqual(snapshot(self.state)['items'],1)

    def test_exact_duplicate_remains_blocked_after_unpublish(self):
        uid=self.publish()
        self.edit(uid,operation='hide')
        result=editor.change(self.state,{'id':'two','operation':'publish','relevant':True,'distinct':True,
            'fields':{'url':URL+'?utm_source=x','original_title':'Other headline'}},NOW)
        self.assertEqual(result,{'status':'duplicate','matches':[uid]})

    def test_metadata_uses_existing_parser(self):
        class Client:
            def get(self,url):
                return url,200,{'content-type':'text/html'},(b'<meta property="og:title" content="Cold fusion experiments">'
                    b'<meta name="citation_publication_date" content="2026-03-04">')
        result=editor.metadata(self.state,URL,Client())
        self.assertEqual(result['fields']['original_title'],'Cold fusion experiments')
        self.assertEqual(result['fields']['published_at'],'2026-03-04')

    def test_unsafe_url_and_optional_translation(self):
        with self.assertRaises(ValueError):
            editor.public_url('https://host.internal/resource')
        result=editor.change(self.state,{'id':'translate','operation':'translate','selection':'title'},NOW)
        self.assertEqual(result['status'],'translation_wait')

    def test_public_projection_excludes_service_comment(self):
        uid=self.publish()
        self.assertNotIn('comment', self.state['items'][uid])
        self.assertNotIn('before', self.state['editor_receipts']['one'])

    def test_title_and_abstract_previews_are_separate_and_use_shared_reserve(self):
        class Budget:
            def __init__(self):
                self.ledger={'day':datetime.now(timezone.utc).date().isoformat(),
                             'requests':2,'lenr_editorial_requests':0}
                self.used=0
                self.day_limit=180
                self.persist=lambda:None
            def can_request(self):
                return True
        budget=Budget()
        commands=[dict(id='title',selection='title',original_title='Cold fusion experiments',
                       original_description='The abstract must not be sent for a title-only request'),
                  dict(id='abstract',selection='abstract',original_title='Title excluded from request',
                       original_description='Experiments used palladium.')]
        def generate(prompt,**_):
            self.assertNotIn('must not be sent',prompt)
            self.assertNotIn('Title excluded',prompt)
            budget.used+=1
            budget.persist()
            return {'rows':[dict(id='title',title_ru='Эксперименты по холодному синтезу',teaser_ru=''),
                            dict(id='abstract',title_ru='',teaser_ru='В опытах использован палладий.')]}
        rows=gemini_editorial.manual_preview(commands,budget,model='gemini-2.5-flash',free_limit=180,generate_batch=generate)
        self.assertEqual([list(row['translation']) for row in rows],[['title_ru'],['teaser_ru']])
        self.assertEqual(budget.ledger['lenr_editorial_requests'],1)
        self.assertEqual(gemini_editorial.manual_preview(commands,budget,model='gemini-2.5-flash',
                                                        free_limit=20,generate_batch=generate),[])
