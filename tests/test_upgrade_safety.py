"""Upgrade boundaries exercised against real stores, archived CLIs and temporary libraries."""
import json
import subprocess
import tempfile
import unittest
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kb_fixture import ROOT, extract_legacy_skill, initialize_kb, page, skill_python, snapshot
from init_wiki import initialize_kb as initialize_modern
from upgrade_check import deep_check, update
from wiki_config import skill_version
from wiki_local_sources import bind, load_map, source_uri
from wiki_metadata import split_frontmatter
from wiki_review_store import default_review_path, read_store, save_store
from wiki_upgrade import affected_writes


class UpgradeSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.kb = self.root / 'kb'
        self.state = self.kb / '.llm-wiki/upgrade-state.json'
        self.backup = self.state.with_name('upgrade-state.pre-upgrade.json')
        self.summary = 'wiki/summaries/a.md'

    def cli(self, name, *args, skill=ROOT, code=0):
        proc = subprocess.run([skill_python(skill), skill / 'scripts' / (name + '.py'), self.kb, *args],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc

    def apply(self, *args, code=0):
        return json.loads(self.cli('upgrade_check', '--apply', '--authorized', *args, code=code).stdout)

    def old_html(self):
        old = self.root / 'old'
        extract_legacy_skill('cbce75d', old)
        self.cli('init_wiki', skill=old)
        self.url = 'data:text/html,' + urllib.parse.quote('<p>First</p><hr><p>Second</p>')
        return Path(self.cli('ingest_raw', '--url', self.url, '--title', 'test', skill=old).stdout.strip())

    def cite(self, resource):
        (self.kb / self.summary).write_text(page('source-summary', 'Summary', '# Evidence',
            sources=[{'id': 'a', 'resource': resource}]).replace('title: Summary\n', ''))

    def test_html_scope_and_encoded_transitive_paths(self):
        raw = self.old_html()
        original = raw.read_bytes()
        rel = raw.relative_to(self.kb).as_posix()
        via = 'wiki/concepts/via.md'
        (self.kb / via).write_text(page('concept', 'Via', 'See summary',
                                       sources=[{'resource': '../summaries/a.md'}]))
        for source in ['../../' + rel, '../../' + urllib.parse.quote(rel), '/' + rel, '../../' + rel + '#sec']:
            with self.subTest(source=source):
                self.cite(source)
                self.assertEqual(affected_writes(self.kb, [via, self.summary]), [via, self.summary])
                before = snapshot(self.kb)
                self.cli('lint_wiki', '--fix', '--lint-files', self.summary, code=2)
                self.assertEqual(snapshot(self.kb), before)
        result = self.apply()
        self.assertEqual(result['receipt']['completed_version'], 'unknown')
        row, = result['steps']['historical-html']['details']
        self.assertEqual(row['status'], 'difference')
        self.assertFalse(self.backup.exists())
        self.apply('--accept-html-diff', 'stale', code=1)
        self.assertEqual(affected_writes(self.kb, [via]), [via])
        accepted = self.apply('--accept-html-diff', row['fingerprint'])
        self.assertFalse(accepted['pending'])
        self.assertEqual(accepted['receipt']['completed_version'], skill_version())
        self.assertFalse(affected_writes(self.kb, [via]))
        self.assertFalse(deep_check(self.kb)[1])
        self.assertFalse(default_review_path(self.kb).exists())
        self.assertEqual(raw.read_bytes(), original)
        with patch('wiki_html.parser_fingerprint', return_value='changed'):
            self.assertEqual(affected_writes(self.kb, [via]), [via])
        raw.write_bytes(original + b'edit')
        self.assertEqual(affected_writes(self.kb, [via]), [via])
        self.apply('--accept-html-diff', row['fingerprint'], code=1)
        raw.write_bytes(original)
        asset = self.kb / split_frontmatter(original.decode())[1]['source_snapshot']
        asset.write_bytes(b'changed')
        self.assertEqual(affected_writes(self.kb, [via]), [via])
        self.apply('--accept-html-diff', row['fingerprint'], code=1)
        asset.unlink()
        self.assertEqual(deep_check(self.kb)[0]['historical-html']['status'], 'missing-material')

    def test_superseded_difference_only_retires_when_unused(self):
        old = self.old_html()
        self.cite('../../raw/' + old.name)
        new = Path(self.cli('ingest_raw', '--url', self.url, '--title', 'test').stdout.strip())
        self.assertNotEqual(old, new)
        self.assertIn('historical-html', self.apply()['pending'])
        self.cite('../../raw/' + new.name)
        result = self.apply()
        self.assertFalse(result['pending'])
        self.assertIn('superseded', [r['status'] for r in result['steps']['historical-html']['details']])
        self.cite('../../raw/' + old.name)
        self.assertIn('historical-html', deep_check(self.kb)[1])
        self.assertEqual(affected_writes(self.kb, [self.summary]), [self.summary])

    def test_extraction_finalization_and_invalid_snapshot(self):
        initialize_kb(self.kb)
        url = 'data:text/html,' + urllib.parse.quote('<p>First</p>Second &amp')
        raw = Path(self.cli('ingest_raw', '--url', url, '--title', 'tail').stdout.strip())
        self.assertIn('Second &', raw.read_text())
        self.assertFalse(deep_check(self.kb)[1])
        meta = split_frontmatter(raw.read_text())[1]
        outside = self.kb / 'raw/wrong.html'
        outside.write_bytes((self.kb / meta['source_snapshot']).read_bytes())
        raw.write_text(raw.read_text().replace(meta['source_snapshot'], 'raw/wrong.html'))
        self.assertIn('historical-html', deep_check(self.kb)[1])

    def test_first_apply_and_interrupted_checkpoint_never_become_backups(self):
        initialize_kb(self.kb)
        self.state.unlink()
        args = SimpleNamespace(restore_state=None, apply=True, deep=False, accept_html_diff=[], write_path=[])
        with patch('upgrade_check.inputs', side_effect=[{}, {'changed': 'a'}]), self.assertRaises(ValueError):
            update(self.kb, args, {})
        progress = self.state.with_name('upgrade-progress.json')
        self.assertIn('input-validation', json.loads(progress.read_text())['pending'])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.apply()['pending'])
        self.assertFalse(progress.exists())
        self.assertFalse(self.backup.exists())

    def test_real_backup_and_invalid_restore_preserve_receipt(self):
        old = self.root / 'old'
        extract_legacy_skill('72a9f16', old)
        self.cli('init_wiki', skill=old)
        original = self.state.read_bytes()
        self.apply()
        self.assertEqual(self.backup.read_bytes(), original)
        upgraded = self.state.read_bytes()
        external = self.root / 'other.json'
        external.write_bytes(original)
        self.cli('upgrade_check', '--restore-state', external, '--authorized', code=1)
        for data in [{}, [], {**json.loads(original), 'pending': ['input-validation']},
                     {**json.loads(original), 'steps': {}}]:
            self.backup.write_text(json.dumps(data))
            self.cli('upgrade_check', '--restore-state', self.backup, '--authorized', code=1)
            self.assertEqual(self.state.read_bytes(), upgraded)
        self.backup.write_bytes(original)
        self.cli('upgrade_check', '--restore-state', self.backup, '--authorized')
        self.assertEqual(self.state.read_bytes(), original)

    def test_parallel_grants_reviews_and_upgrades(self):
        import test_reviews
        initialize_modern(self.kb)
        raws = [f'raw/{i}.md' for i in range(4)]
        for raw in raws:
            (self.kb / raw).write_text(page('source-material', raw, 'Evidence'))
        (self.kb / self.summary).write_text(page('source-summary', 'Title', 'Evidence',
            sources=[{'resource': source_uri(r)} for r in raws]))
        _, record = test_reviews.ReviewTests().approved()
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda r: bind(self.kb, self.summary, r), raws))
            list(pool.map(lambda r: save_store(self.kb, [dict(record, id=r)], []), raws))
            results = list(pool.map(lambda _: self.apply(), range(2)))
        self.assertTrue(all(not r['pending'] for r in results))
        self.assertEqual(set(load_map(self.kb)[self.summary]['sources']), set(map(source_uri, raws)))
        self.assertEqual({r['id'] for r in read_store(default_review_path(self.kb), self.kb)}, set(raws))

    def test_mixed_install_readonly_diagnostic_and_write_refusal(self):
        import shutil
        initialize_kb(self.kb)
        skill = self.root / 'mixed'
        for name in ['scripts', 'templates', 'references']:
            shutil.copytree(ROOT / name, skill / name)
        for name in ['requirements.txt', 'SKILL.md']:
            shutil.copy2(ROOT / name, skill / name)
        with (skill / 'references/golden-sample.md').open('a') as out:
            out.write('\n')
        before = snapshot(self.kb)
        for args, code in [([], 0), (['--fix'], 2)]:
            proc = self.cli('lint_wiki', *args, skill=skill, code=code)
            self.assertIn('golden-sample.md', proc.stderr)
            self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(before, snapshot(self.kb))

    def test_whole_file_migration_hint_and_live_reuse(self):
        for ref in ('e9918f9', 'b4ab4b7'):
            with self.subTest(ref=ref):
                old = self.root / ref
                extract_legacy_skill(ref, old)
                self.kb = self.root / ('kb-' + ref)
                self.cli('init_wiki', skill=old)
                raw = self.kb / 'raw/a.md'
                raw.write_text(page('source-material', '原文', 'one person succeeded'))
                (self.kb / self.summary).write_text(page('source-summary', '摘要',
                    '## 摘要\n\n只有一人成功。\n\n## 关键要点\n\n成功者数量需要核对。',
                    sources=[{'id': 'a', 'resource': '../../raw/a.md'}]))
                store = default_review_path(self.kb)
                store.parent.mkdir(parents=True)
                self.cli('lint_wiki', '--review-template', store, skill=old)
                data = json.loads(store.read_text())
                self.assertTrue(data['records'])
                for record in data['records']:
                    record.update(status='supported', reason='核对成功者为同一人。', reviewer='Agent:regression',
                                  reviewed_at='2026-12-20T00:00:00Z',
                                  evidence=[{'path': 'raw/a.md', 'quote': 'one person succeeded'}])
                store.write_text(json.dumps(data))
                original = store.read_bytes()
                self.assertIn('migrate_review_fingerprints.py', self.cli('lint_wiki').stderr)
                live = self.apply()['live_review']
                self.assertEqual(live['diagnoses'][0]['status'], 'needs-fingerprint-migration')
                self.assertEqual(store.read_bytes(), original)
                self.cli('migrate_review_fingerprints', store)
                self.assertIn('已有有效复核记录', self.cli('lint_wiki').stdout)
                raw.write_text(page('source-material', '原文', 'two people succeeded'))
                self.assertIn('未复用', self.cli('lint_wiki').stdout)
