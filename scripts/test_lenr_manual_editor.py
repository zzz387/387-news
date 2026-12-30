import unittest
from copy import deepcopy
from scripts.lenr import manual_editor as editor, editor_form

BASE = dict(url='https://example.org/lenr-study', original_title='New lattice research',
            editorial_category='A', published_at='2025-03', source='Example Institute')


class ManualEditorTests(unittest.TestCase):
    def setUp(self):
        self.state = {'items':{}}

    def publish(self, **edits):
        return editor.apply(self.state, dict(BASE, **edits))

    def test_publish_without_translation_or_abstract(self):
        id = self.publish()['id']
        r = self.state['items'][id]
        self.assertEqual(r['title'], BASE['original_title'])
        self.assertEqual(r['description'], '')
        self.assertEqual(r['date'], '2025-03')
        self.assertEqual(r['date_kind'], 'publication')

    def test_unknown_date_and_stable_id(self):
        id = self.publish(published_at='')['id']
        before = self.state['items'][id]
        self.assertEqual(before['date_kind'], 'discovery')
        date = before['date']
        revision = editor.revision(before)
        result = editor.apply(self.state, {'title_ru':'Новое исследование'}, uid=id, expected_revision=revision)
        self.assertEqual(id,result['id'])
        self.assertEqual(self.state['items'][id]['date'],date)
        self.assertEqual(self.state['items'][id]['title'],'Новое исследование')

    def test_duplicate_url_normalization_and_doi(self):
        self.publish(doi='10.1234/abc')
        for change in ({'url':BASE['url']+'?utm_source=x'}, {'url':'https://example.net/another','doi':'10.1234/ABC'}):
            snapshot=deepcopy(self.state)
            with self.assertRaisesRegex(editor.EditError,'DUPLICATE'):
                self.publish(**change)
            self.assertEqual(snapshot,self.state)

    def test_stale_edit_rejected(self):
        id=self.publish()['id']
        rev=editor.revision(self.state['items'][id])
        editor.apply(self.state,{'title_ru':'Первая версия'},uid=id,expected_revision=rev)
        with self.assertRaisesRegex(editor.EditError,'REVISION_CONFLICT'):
            editor.apply(self.state,{'title_ru':'Вторая версия'},uid=id,expected_revision=rev)

    def test_manual_field_preservation_and_unlock(self):
        id=self.publish(title_ru='Авторский заголовок')['id']
        previous=self.state['items'][id]
        automatic=dict(previous,title='Automatic',title_ru='Автоматический',description='New metadata')
        result=editor.preserve_manual_fields(previous,automatic)
        self.assertEqual(result['title'],'Авторский заголовок')
        self.assertEqual(result['description'],'New metadata')
        editor.apply(self.state,{},uid=id,expected_revision=editor.revision(previous),unlock=['title_ru'])
        result=editor.preserve_manual_fields(self.state['items'][id],automatic)
        self.assertEqual(result['title'],'Automatic')

    def test_no_private_payload(self):
        for key in ('comment','actor','draft','translation_candidate','manual_locks'):
            with self.assertRaisesRegex(editor.EditError,'UNKNOWN_FIELD'):
                self.publish(**{key:'private'})
        self.assertFalse(self.state['items'])

    def test_unsafe_urls_rejected(self):
        for url in ('file:///etc/passwd','https://127.0.0.1/x','https://a.internal/x',
                    'https://name:password@example.org','https://example.org/?token=secret'):
            with self.subTest(url=url),self.assertRaisesRegex(editor.EditError,'UNSAFE_URL'):
                self.publish(url=url)

    def test_public_form_is_opt_in(self):
        self.assertEqual(editor_form.render(), '')
        markup=editor_form.render('https://editor.example.org','public_sitekey_123',enabled=True)
        self.assertIn('https://editor.example.org/api/suggest',markup)
        self.assertIn('Предложить материал',markup)
        with self.assertRaisesRegex(ValueError,'INVALID_EDITOR_PUBLIC_CONFIG'):
            editor_form.render('https://editor.example.org/?secret=x','public_sitekey_123',enabled=True)

    def test_history_contains_delta_not_stored(self):
        id=self.publish(title_ru='Первый')['id']
        row=self.state['items'][id]
        result=editor.apply(self.state,{'title_ru':'Второй'},uid=id,expected_revision=editor.revision(row))
        self.assertEqual(result['changes']['title_ru'],{'old':'Первый','new':'Второй'})
        self.assertNotIn('history',self.state)

if __name__ == '__main__':
    unittest.main()
