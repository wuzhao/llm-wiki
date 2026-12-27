"""Operation counts and invalidation for caches bounded by a read-only phase."""
from pathlib import Path
import tempfile
import contextlib
import io
import sys
import unittest
from unittest.mock import patch

from kb_fixture import page
from init_wiki import initialize_kb
from wiki_config import load_schema
from wiki_links import build_target_index, resolve_standard_link
from wiki_local_sources import LocalSourceResolver, bind, load_map, source_uri
from lint_wiki import scan_links


class ScanScopeTests(unittest.TestCase):
    def test_mapping_loaded_once_and_new_scan_revokes_changed_page(self):
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            raw, relative = 'raw/a.md', 'wiki/summaries/a.md'
            (kb / raw).write_text(page('source-material', 'Source', 'Evidence'))
            uri = source_uri(raw)
            (kb / relative).write_text(page('source-summary', 'Summary', 'Evidence', sources=[{'resource': uri}]))
            bind(kb, relative, raw)
            with patch('wiki_local_sources.load_map', wraps=load_map) as loader:
                resolver = LocalSourceResolver(kb)
                for _ in range(5):
                    self.assertEqual(resolver.resolve(relative, uri)['relative'], raw)
                self.assertEqual(loader.call_count, 1)
            (kb / relative).write_text((kb / relative).read_text() + 'Changed.\n')
            self.assertIn('过期', LocalSourceResolver(kb).resolve(relative, uri)['grant_error'])

    def test_read_only_cli_checks_installation_and_rules_once_per_invocation(self):
        from lint_wiki import main
        from wiki_upgrade import installation, checker_fingerprint
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            with patch('wiki_upgrade.installation', wraps=installation) as installs, \
                 patch('wiki_upgrade.checker_fingerprint', wraps=checker_fingerprint) as rules:
                for expected in (1, 2):
                    with patch.object(sys, 'argv', ['lint_wiki.py', str(kb)]), \
                         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(main(), 0)
                    self.assertEqual(installs.call_count, expected)
                    self.assertEqual(rules.call_count, expected)

    def test_directory_and_resolution_reused_only_inside_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            path = kb / 'wiki/concepts/a.md'
            path.write_text(page('concept', 'A', '# Anchor'))
            schema = load_schema()
            index = build_target_index(kb, schema)
            original = Path.iterdir
            calls = []
            def entries(path):
                calls.append(path)
                return original(path)
            with patch.object(Path, 'iterdir', entries):
                for _ in range(3):
                    self.assertEqual(resolve_standard_link('wiki/index.md', '/concepts/a.md', index)['relative'], 'wiki/concepts/a.md')
            self.assertEqual(len(calls), len(set(calls)))
            path.unlink()
            self.assertIsNone(resolve_standard_link('wiki/index.md', '/concepts/a.md', build_target_index(kb, schema))['relative'])

    def test_only_omitted_directory_navigation_is_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            (kb / 'wiki/concepts/a.md').write_text(page('concept', 'A', '# Anchor'))
            schema = load_schema()
            index = build_target_index(kb, schema)
            for text, expected in [('[Label](a.md#Anchor)', '[Label](concepts/a.md#Anchor)'),
                                   ('[[a#Anchor|Alias]]', '[[concepts/a#Anchor|Alias]]')]:
                fixed, issues, _ = scan_links('wiki/index.md', text, index, schema, True)
                self.assertEqual(fixed, expected)
                self.assertTrue(issues[0]['is_auto'])
            for text in ['[Guide][ref]\n\n[ref]: a.md', 'Claim[^s]\n\n[^s]: [Source](a.md)']:
                fixed, _, _ = scan_links('wiki/index.md', text, index, schema, True)
                self.assertEqual(fixed, text)
            for target in ['A.md', 'wrong/a.md', 'concepts/A.md', '../a.md', '%2e%2e/a.md', '.a.md']:
                text = f'[Label]({target})'
                fixed, issues, _ = scan_links('wiki/index.md', text, index, schema, True)
                self.assertEqual(fixed, text)

        from maintenance_link_repair import exercise
        self.assertEqual(exercise()['expired'], 1)

    def test_multiline_footnotes_are_read_only_but_following_paragraph_repairs(self):
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            (kb / 'wiki/concepts/cache.md').write_text(page('concept', 'Cache', '# Cache'))
            schema = load_schema()
            index = build_target_index(kb, schema)
            for definition_indent in ('', ' ', '   '):
                for continuation in (' ', '  ', '   ', '    ', '\t'):
                    for gap in ('\n', '\n\n'):
                        text = definition_indent + '[^s]: text' + gap + continuation + '[Source](cache.md)\n\n[Nav](cache.md)'
                        with self.subTest(definition_indent=definition_indent, continuation=continuation, gap=gap):
                            expected = text.rsplit('[Nav](cache.md)', 1)[0] + '[Nav](concepts/cache.md)'
                            fixed, issues, _ = scan_links('wiki/index.md', text, index, schema, True)
                            self.assertEqual(fixed, expected)
                            preview, preview_issues, _ = scan_links('wiki/index.md', text, index, schema, False)
                            self.assertEqual(preview, text)
                            self.assertEqual([i['is_auto'] for i in issues], [i['is_auto'] for i in preview_issues])
            text = '[^s]: text\n  [[cache|Source]]\n\n[Nav](cache.md)'
            fixed, _, _ = scan_links('wiki/index.md', text, index, schema, True)
            self.assertEqual(fixed, text.replace('[Nav](cache.md)', '[Nav](concepts/cache.md)'))
            legacy = dict(index, okf_version='0.2', path_cache={})
            text = '[^s]: text\n  [Source](cache.md)'
            fixed, _, _ = scan_links('wiki/index.md', text, legacy, schema, True)
            self.assertEqual(fixed, text.replace('(cache.md)', '(concepts/cache.md)'))

    def test_multiline_footnote_cli_fix_and_dry_run(self):
        import subprocess
        from kb_fixture import ROOT
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory) / 'kb')
            target = kb / 'wiki/concepts/cache.md'
            target.write_text(page('concept', 'Cache', '# Cache'))
            source = kb / 'wiki/concepts/note.md'
            original = page('concept', 'Note', '[^s]: text\n  [Source](cache.md)\n\n[Nav](cache.md)')
            # Put the real destination in another directory so the basename is broken.
            target.rename(kb / 'wiki/entities/cache.md')
            source.write_text(original)
            for flags in [('--fix', '--dry-run'), ('--fix',)]:
                run = subprocess.run([sys.executable, str(ROOT / 'scripts/lint_wiki.py'), str(kb), *flags], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                expected = original if '--dry-run' in flags else original.replace('[Nav](cache.md)', '[Nav](../entities/cache.md)')
                self.assertEqual(source.read_text(), expected)
