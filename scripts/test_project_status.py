from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import project_status as status


class ProjectStatusTest(unittest.TestCase):
    def test_calendar_and_schedule(self):
        self.assertEqual(status.exact_day('2026-12-27T22:30:00+00:00'), '2026-12-28')
        self.assertIsNone(status.exact_day('2026-12'))
        self.assertIsNone(status.on_time('2026-12-28', None))
        self.assertTrue(status.on_time('2026-12-28', '2026-12-28T03:12:00Z'))
        self.assertFalse(status.on_time('2026-12-28', '2026-12-28T03:16:00Z'))

    def test_ledger_keeps_unknown_and_continues_from_checkpoint(self):
        ledger = {}
        status.update_ledger(ledger, [('a', '2026-12-20T20:01:00Z', {'items': {'old': {}}})])
        status.update_ledger(ledger, [('b', '2026-12-20T23:01:00Z', {'items': {'old': {}, 'new': {}}})])
        self.assertEqual(ledger['first_seen'], {'old': None, 'new': '2026-12-21'})
        self.assertEqual(ledger['cursor'], 'b')
        self.assertEqual(set(ledger['days']), {'2026-12-20', '2026-12-21'})

    def test_press_uses_archive_and_counts_distinct_sources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'archive').mkdir()
            (root/'archive/index.html').write_text('<a href="/issues/2026-12-28/">Выпуск</a>')
            article = root/'issues/2026-12-28/articles/one'
            article.mkdir(parents=True)
            (article.parent.parent/'index.html').write_text('<a href="/issues/2026-12-28/articles/one/">One</a>')
            (article/'index.html').write_text(
                '<article><h1>One</h1><div class="meta">Образование · сегодня</div>'
                '<p class="dek">Сведения о статье.</p><aside class="source-primary">'
                '<a class="source-original" href="https://example.edu/a">A</a>'
                '<a class="source-original" href="https://example.edu/a">A</a>'
                '</aside></article>'
            )
            (root/'issues/2026-12-27').mkdir()
            (root/'issues/2026-12-27/index.html').touch()
            [issue] = status.published_press(root, {})
            [published] = issue['articles']
            self.assertEqual(issue['date'], '2026-12-28')
            self.assertEqual(published['topic'], 'Образование')
            self.assertEqual(published['sources'], ['https://example.edu/a'])


if __name__ == '__main__':
    unittest.main()
