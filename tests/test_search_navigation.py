"""Query navigation, bilingual retrieval and read-only compatibility checks."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kb_fixture import ROOT, initialize_current_kb, page, snapshot, unreadable_directory
from search_benchmark import corpus, measure
from search_wiki import SearchSession
from wiki_config import load_schema


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.kb = initialize_current_kb(Path(self.temp.name) / 'kb').resolve()
        self.schema = load_schema()

    def write(self, name, title, body='正文', **fields):
        target = self.kb / 'wiki/concepts' / (name + '.md')
        target.write_text(page('concept', title, body, **fields), encoding='utf-8')
        return target

    def query(self, *terms, **kwargs):
        return SearchSession(self.kb, self.schema, terms, **kwargs).page(0, 100)

    def cli(self, *args, code=0, stdin=None):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/search_wiki.py'), str(self.kb), *args],
                                input=stdin, text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if code == 2:
            return result.stderr
        if stdin is not None:
            return [json.loads(line) for line in result.stdout.splitlines()]
        return json.loads(result.stdout)

    def test_catalog_filters_counts_and_never_decodes_body(self):
        target = self.write('a', 'Alpha', domain='AI', tags='ml', description='说明\n 下一行')
        with target.open('ab') as stream:
            stream.write(b'\xff')
        self.write('b', 'Beta', domain='AI', tags=['ml'])
        self.write('c', 'Gamma', domain='DB')
        self.write('d', 'Old', status='deprecated', domain='AI', tags=['ml'])
        before = snapshot(self.kb)
        pages = self.cli('--catalog', '--domain', 'AI', '--tag', 'ml', '--type', 'concept', '--limit', '1',
                         '--interactive', stdin='{"offset":1}\n{"refresh":true}\n')
        self.assertEqual([p['counts'] for p in pages], [{'concept': 2}] * 3)
        self.assertEqual([p['results'][0]['title'] for p in pages], ['Alpha', 'Beta', 'Alpha'])
        self.assertEqual(pages[0]['results'][0]['description'], '说明 下一行')
        self.assertEqual([p['next_offset'] for p in pages], [1, None, 1])
        self.assertEqual(self.query(catalog=True, include_history=True)['counts']['concept'], 4)
        self.assertIn('wiki/concepts/a.md', self.query('Alpha')['read_errors'])
        self.assertEqual(snapshot(self.kb), before)

    def test_catalog_keeps_coverage_diagnostics_and_excludes_system_files(self):
        (self.kb / 'wiki/custom.md').write_text('---\ntype: custom\ntitle: Test\n---\ntext')
        (self.kb / 'wiki/concepts/bad.md').write_text('---\ntype: [\n---\nbroken')
        (self.kb / 'wiki/concepts/index.md').write_text('# directory')
        (self.kb / 'wiki/link.md').symlink_to(self.kb / 'wiki/custom.md')
        result = self.cli('--catalog', code=1)
        self.assertEqual(result['counts'], {'custom': 1, 'overview': 1})
        self.assertIn('wiki/concepts/bad.md', result['read_errors'])
        self.assertIn('wiki/concepts/index.md', result['skipped_paths'])
        self.assertEqual(result['skipped_paths']['wiki/link.md'], 'symbolic link')
        with unreadable_directory(self.kb / 'wiki/concepts'):
            self.assertIn('wiki/concepts', self.query(catalog=True)['read_errors'])

    def test_index_notes_retain_unclassified_links_and_long_lines(self):
        index = self.kb / 'wiki/index.md'
        manual = '注' * 239 + '手工说明 [link](somewhere.md)'
        with index.open('a') as stream:
            stream.write('\n' + manual + '\n')
        before = snapshot(self.kb)
        a = self.cli('--index-notes', '手工说明', '--limit', '1')
        b = self.cli('手工说明', '--index-notes', '--offset', str(a['next_offset']))
        self.assertEqual(a['results'][0]['text'] + b['results'][0]['text'], manual)
        self.assertEqual(a['results'][0]['line'], len(index.read_text().splitlines()))
        self.assertFalse(self.query('手工说明')['results'])
        self.assertEqual(snapshot(self.kb), before)

    def test_rank_tiers_and_legacy_metadata_scope(self):
        self.write('aa', 'example', 'See transaction.', custom='hiddenvalue')
        self.write('ab', 'example', '## Transaction')
        self.write('ac', 'example', description='transaction notes')
        self.write('ad', 'Transactions')
        self.write('ae', 'ACID', aliases=['transaction'])
        self.write('zz', 'Transaction')
        rows = self.query('transaction')['results']
        self.assertEqual([Path(row['path']).stem for row in rows], ['zz', 'ae', 'ad', 'ab', 'ac', 'aa'])
        self.assertIn('heading', rows[3]['matched_fields'])
        self.assertEqual(self.query('hiddenvalue')['total'], 0)
        self.assertEqual(self.cli('--all-metadata', 'hiddenvalue')['total'], 1)
        self.assertEqual(self.cli('transaction', '--legacy')['results'][0]['title'], 'ACID')
        self.write('noise', 'status', 'SHA256 is a digest.')
        self.assertEqual(self.query('sha256')['total'], 1)
        self.assertEqual(self.query('status')['total'], 1)

    def test_replacements_are_local_deduplicated_filtered_and_refreshable(self):
        self.write('retired', 'Old Queue', status='deprecated', aliases=['旧队列'], superseded_by='mid.md')
        self.write('mid', '中间版本', status='deprecated', superseded_by='/concepts/new%20name.md')
        self.write('other', '旧队列', status='deprecated', superseded_by='new%20name.md')
        self.write('new name', '当前版本', domain='storage')
        before = snapshot(self.kb)
        session = SearchSession(self.kb, self.schema, ['旧队列'], domain='storage')
        hit, = session.results
        self.assertEqual(hit['title'], '当前版本')
        self.assertEqual(hit['redirected_from'], ['wiki/concepts/other.md', 'wiki/concepts/retired.md'])
        self.assertEqual(hit['match_kind'], ['replacement'])
        self.assertIsNone(hit['line'])
        self.assertFalse(self.query('Old Queue', domain='other')['results'])
        self.assertEqual(self.query('Old Queue', include_history=True)['results'][0]['status'], 'deprecated')
        self.assertEqual(self.query('Old Queue', legacy=True)['total'], 0)
        self.assertEqual(self.query('Old Queue', '当前版本')['total'], 1)
        self.assertEqual(snapshot(self.kb), before)
        self.write('new name', '第二版', domain='storage')
        self.assertEqual(session.results[0]['title'], '当前版本')
        session.refresh()
        self.assertEqual(session.results[0]['title'], '第二版')

    def test_bad_replacement_never_becomes_current_or_reads_external_data(self):
        self.write('loop', 'Loop', status='deprecated', superseded_by='old.md')
        self.write('future', 'Unknown', status='future')
        (self.kb / 'raw/a.md').write_text(page('source-material', 'Private', 'SECRET'))
        (self.kb / 'wiki/concepts/link.md').symlink_to(self.kb / 'raw/a.md')
        for target in ('loop.md', '#section', 'future.md', 'unknown.md', 'link.md',
                       '../../raw/a.md', '%2e%2e/%2e%2e/raw/a.md', 'https://example.org/'):
            with self.subTest(target=target):
                self.write('old', 'Old Name', status='deprecated', superseded_by=target)
                response = self.query('Old Name')
                self.assertFalse(response['results'])
                self.assertIn('wiki/concepts/old.md', response['replacement_warnings'])
                self.assertNotIn('SECRET', json.dumps(response))

    def test_legacy_bundle_does_not_follow_supersession(self):
        index = self.kb / 'wiki/index.md'
        index.write_text(index.read_text().replace('"0.3"', '"0.2"'))
        self.write('old', 'Old Name', status='deprecated', superseded_by='new.md')
        self.write('new', 'New Name')
        self.assertEqual(self.query('Old Name')['results'][0]['title'], 'Old Name')
        self.assertEqual(self.query(catalog=True)['counts']['concept'], 2)

    def test_incompatible_navigation_options_fail_clearly(self):
        for args in [(), ('--catalog', 'text'), ('--catalog', '--index-notes'),
                     ('--index-notes', '--history'), ('--catalog', '--all-metadata')]:
            self.assertIn('error:', self.cli(*args, code=2))

    def test_bilingual_targets_and_negatives(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            corpus(base, 100)
            result = measure(base, self.schema, SearchSession, repeats=1)
        self.assertEqual(result['top1_hits'], result['positive'])
        self.assertEqual(result['all_targets_at_5'], result['positive'])
        self.assertEqual(result['noise_hits'], 0)
