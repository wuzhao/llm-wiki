"""Upgrade boundaries exercised against real stores, archived CLIs and temporary libraries."""
import hashlib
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

    def copy_skill(self):
        import shutil
        skill = self.root / 'mixed'
        for name in ['scripts', 'templates', 'references']:
            shutil.copytree(ROOT / name, skill / name)
        for name in ['requirements.txt', 'SKILL.md']:
            shutil.copy2(ROOT / name, skill / name)
        return skill

    def test_missing_modules_are_reported_before_upgrade_imports(self):
        initialize_kb(self.kb)
        before = snapshot(self.kb)
        skill = self.copy_skill()
        missing = ['okf_metadata.py', 'wiki_grants.py', 'wiki_storage.py', 'wiki_lint_plan.py']
        for name in missing:
            (skill / 'scripts' / name).unlink()
        for args in [(), ('--deep',), ('--apply', '--authorized')]:
            proc = self.cli('upgrade_check', *args, skill=skill, code=1)
            report = json.loads(proc.stdout)
            self.assertEqual(report['blocked_operations'], ['write'])
            for name in missing:
                self.assertIn('scripts/' + name, report['reason'])
            self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(snapshot(self.kb), before)

    def test_mixed_install_readonly_diagnostic_and_write_refusal(self):
        initialize_kb(self.kb)
        skill = self.copy_skill()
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

    def test_future_formats_never_overwrite_live_state_or_backup(self):
        initialize_modern(self.kb)
        original = json.loads(self.state.read_text())
        self.assertEqual(original['format'], 1)
        self.assertNotIn('installation', original)
        self.backup.write_bytes(self.state.read_bytes())
        for version in (2, '1', None, True, 1.0):
            self.state.write_text(json.dumps({**original, 'format': version}))
            before = snapshot(self.kb)
            self.assertIn('格式版本', self.apply(code=1)['reason'])
            self.cli('upgrade_check', '--restore-state', self.backup, '--authorized', code=1)
            self.assertEqual(snapshot(self.kb), before)
        self.state.write_text('{')
        self.cli('upgrade_check', '--restore-state', self.backup, '--authorized')
        self.assertEqual(self.state.read_bytes(), self.backup.read_bytes())
        self.backup.write_text(json.dumps({**original, 'format': 2}))
        before = snapshot(self.kb)
        self.cli('upgrade_check', '--restore-state', self.backup, '--authorized', code=1)
        self.assertEqual(snapshot(self.kb), before)
        progress = self.state.with_name('upgrade-progress.json')
        progress.write_text('{"format": 2}')
        self.assertIn('格式版本', self.apply(code=1)['error'])
        self.assertEqual(progress.read_text(), '{"format": 2}')

    def test_legacy_grants_migrate_only_on_write_and_reject_future_formats(self):
        from wiki_local_sources import map_path
        initialize_modern(self.kb)
        raw = 'raw/a.md'
        (self.kb / raw).write_text(page('source-material', 'A', 'Original'))
        self.cite(source_uri(raw))
        bind(self.kb, self.summary, raw)
        path = map_path(self.kb)
        entries = json.loads(path.read_text())
        self.assertEqual(entries[self.summary].pop('format'), 1)
        path.write_text(json.dumps(entries))
        legacy = path.read_bytes()
        self.assertFalse(self.apply()['pending'])
        self.assertEqual(path.read_bytes(), legacy)
        bind(self.kb, self.summary, raw, renew=True)
        entries[self.summary]['format'] = 1
        self.assertEqual(json.loads(path.read_text()), entries)
        from wiki_local_sources import resolve_local
        copy = path.with_name('local-sources 2.json')
        copy.write_text('{}')
        self.assertIn('同步冲突', resolve_local(self.kb, self.summary, source_uri(raw))['grant_error'])
        copy.unlink()
        self.assertEqual(resolve_local(self.kb, self.summary, source_uri(raw))['relative'], raw)
        for version in (False, 2):
            entries[self.summary]['format'] = version
            path.write_text(json.dumps(entries))
            before = snapshot(self.kb)
            with self.assertRaisesRegex(ValueError, '格式版本'):
                bind(self.kb, self.summary, raw)
            self.assertIn('格式版本', self.apply(code=1)['error'])
            self.assertEqual(snapshot(self.kb), before)

    def test_sync_conflicts_and_macos_metadata(self):
        from upgrade_check import inputs
        initialize_modern(self.kb)
        old = inputs(self.kb)
        for name in ('raw/.DS_Store', 'wiki/._index.md'):
            (self.kb / name).write_bytes(b'finder')
        self.assertEqual(inputs(self.kb), old)
        self.backup.write_bytes(self.state.read_bytes())
        self.assertFalse(self.apply()['pending'])
        for name in ('upgrade-state 2.json', 'local-sources (Mac conflicted copy).json',
                     'upgrade-state.sync-conflict-20260101.json'):
            path = self.state.with_name(name)
            path.write_text('{}')
            before = snapshot(self.kb)
            self.assertEqual(self.apply(code=1)['sync_conflicts'], [name])
            self.cli('upgrade_check', '--restore-state', self.backup, '--authorized', code=1)
            self.assertEqual(snapshot(self.kb), before)
            path.unlink()
        reviews = default_review_path(self.kb)
        reviews.parent.mkdir(parents=True)
        reviews.with_name('reviews 2.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '复核同步冲突'):
            save_store(self.kb, [], [])
        self.assertFalse(reviews.exists())
        diagnostic = json.loads(self.cli('upgrade_check', '--deep').stdout)
        self.assertEqual(diagnostic['live_review']['status'], 'read-failed')
        self.assertIn('同步冲突', diagnostic['live_review']['reason'])

    def test_tied_legacy_snapshots_need_an_unambiguous_chain(self):
        from wiki_sources import latest_sources
        def raw(body, **meta):
            return {'metadata': {'source_id': 'old', **meta}, 'body': body}
        docs = {'a': raw('old'), 'b': raw('next', supersedes='a'), 'c': raw('new', supersedes='b')}
        self.assertEqual(latest_sources(docs, self.kb)['old'], 'c')
        for change in ({'a': raw('loop', supersedes='c')}, {'c': raw('fork', supersedes='a')},
                       {'c': raw('other', supersedes='different-id')}):
            self.assertIsNone(latest_sources({**docs, **change}, self.kb)['old'])

    def test_divergent_source_heads_do_not_follow_local_mtime(self):
        import os
        from wiki_sources import raw_inventory
        from wiki_config import load_schema
        initialize_kb(self.kb)
        a, b = self.kb / 'raw/a.md', self.kb / 'raw/b.md'
        a.write_text(page('source-material', 'A', 'first', source_id='fork', source_version=2))
        b.write_bytes(a.read_bytes())
        for path in (a, b):
            os.utime(path, (100, 100))
            self.assertEqual(raw_inventory(self.kb, load_schema())[1]['fork'], 'raw/a.md')
        b.write_text(page('source-material', 'B', 'second', source_id='fork', source_version=2,
                          timestamp='2027-01-01T10:00:00Z'))
        self.cite('../../raw/a.md')
        before = snapshot(self.kb)
        result = json.loads(self.cli('upgrade_check', '--deep').stdout)
        self.assertEqual(result['source_conflicts'], {'fork': ['raw/a.md', 'raw/b.md']})
        self.assertIn('版本冲突', self.cli('lint_wiki', '--details', '--lint-files', self.summary).stdout)
        args = ('--text', 'new', '--title', 'test', '--source-id')
        self.assertIn('版本冲突', self.cli('ingest_raw', *args, 'fork', code=2).stderr)
        self.assertEqual(before, snapshot(self.kb))
        self.cli('lint_wiki', '--fix')
        self.cli('ingest_raw', *args, 'independent')
        for path in (a, b):
            self.assertEqual(path.read_bytes(), before[path.relative_to(self.kb).as_posix()])

    def test_unicode_aliases_require_the_same_physical_library_and_entry(self):
        import unicodedata
        from okf_check import resolve_path
        import test_reviews
        a = self.root / 'Café'
        b = self.root / unicodedata.normalize('NFD', a.name)
        a.mkdir()
        _, record = test_reviews.ReviewTests().approved()
        store = save_store(a, [record], [])
        if b.exists() and b.samefile(a):
            self.assertEqual(default_review_path(b), store)
            self.assertEqual(read_store(store, b), [record])
        else:
            b.mkdir()
            self.assertNotEqual(default_review_path(b), store)
            with self.assertRaisesRegex(ValueError, '其他知识库'):
                read_store(store, b)
        target = a / 'Café.md'
        target.write_text('evidence')
        other = a / unicodedata.normalize('NFD', target.name)
        if other.exists():
            for spelling in (target.name, other.name):
                self.assertTrue(resolve_path(a, a / 'index.md', spelling).samefile(target))
        else:
            with self.assertRaises(ValueError):
                resolve_path(a, a / 'index.md', other.name)
        with self.assertRaises(ValueError):
            resolve_path(a, a / 'index.md', 'CAFÉ.md')

    def test_write_guard_reports_unreadable_dependency_without_partial_edits(self):
        initialize_kb(self.kb)
        (self.kb / 'raw/bad.md').write_bytes(b'\xff\xfeinvalid')
        self.cite('../../raw/bad.md')
        before = snapshot(self.kb)
        proc = self.cli('lint_wiki', '--fix', '--lint-files', self.summary, code=2)
        self.assertIn('raw/bad.md', proc.stderr)
        self.assertIn('UTF-8', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)
        preview = self.cli('upgrade_check', '--write-path', self.summary, code=1)
        self.assertIn('raw/bad.md', json.loads(preview.stdout)['error'])
        self.assertEqual(snapshot(self.kb), before)

    def test_pending_upgrade_notice_is_not_repeated_by_write_guards(self):
        initialize_kb(self.kb)
        self.state.unlink()
        for proc in (self.cli('ingest_raw', '--text', 'Sample', '--title', 'test'),
                     self.cli('lint_wiki', '--fix')):
            self.assertEqual(proc.stderr.count('upgrade diagnostics available'), 1, proc.stderr)

    def test_incomplete_html_snapshot_blocks_existing_and_new_grants(self):
        initialize_modern(self.kb)
        relative = 'raw/a.md'
        raw = self.kb / relative
        self.cite(source_uri(relative))
        raw.write_text(page('source-material', 'A', 'Saved body', source_media_type='text/html'))
        before = snapshot(self.kb)
        self.assertIn('升级阻断', self.cli('bind_source', self.summary, relative, code=2).stderr)
        self.assertEqual(snapshot(self.kb), before)

        raw.write_text(page('source-material', 'A', 'Saved body'))
        bind(self.kb, self.summary, relative)
        asset = 'raw/assets/capture.html'
        (self.kb / asset).write_bytes(b'<p>Saved body</p>')
        for value in (None, '', 42, asset):
            with self.subTest(snapshot=value):
                fields = {} if value is None else {'source_snapshot': value}
                raw.write_text(page('source-material', 'A', 'Saved body', source_media_type='text/html', **fields))
                before = snapshot(self.kb)
                proc = self.cli('lint_wiki', '--lint-files', relative, '--fail-on', 'error', '--details', code=1)
                self.assertIn('source_snapshot_sha256' if value == asset else 'source_snapshot', proc.stdout)
                row, = deep_check(self.kb)[0]['historical-html']['details']
                self.assertEqual(row['status'], 'missing-material')
                self.assertNotIn('fingerprint', row)
                self.assertEqual(affected_writes(self.kb, [self.summary]), [self.summary])
                proc = self.cli('bind_source', self.summary, relative, '--renew', code=2)
                self.assertIn('升级阻断', proc.stderr)
                self.assertEqual(snapshot(self.kb), before)
        self.cli('lint_wiki', '--fix', '--lint-files', self.summary, code=2)
        self.assertEqual(snapshot(self.kb), before)

    def test_html_decode_failure_has_no_confirmation_fingerprint(self):
        from wiki_html import scan_html
        initialize_kb(self.kb)
        asset = 'raw/assets/capture.html'
        data = b'\xff'
        (self.kb / asset).write_bytes(data)
        for encoding in ('bogus-codec', None, 'utf-8'):
            with self.subTest(encoding=encoding):
                (self.kb / 'raw/a.md').write_text(page('source-material', 'A', 'Saved body',
                    source_media_type='text/html', source_snapshot=asset, source_encoding=encoding,
                    source_snapshot_sha256=hashlib.sha256(data).hexdigest()))
                before = snapshot(self.kb)
                rows, errors = scan_html(self.kb, {})
                self.assertFalse(errors)
                row, = rows
                self.assertEqual(row['status'], 'missing-material')
                self.assertNotIn('fingerprint', row)
                self.assertIn('reason', row)
                self.assertEqual(snapshot(self.kb), before)

    def test_missing_html_path_is_unconfirmable_in_preview_and_write_guard(self):
        initialize_kb(self.kb)
        raw = self.kb / 'raw/missing.md'
        raw.write_text(page('source-material', 'Missing', 'Saved body', source_media_type='text/html'))
        self.cite('../../raw/missing.md')
        before = snapshot(self.kb)
        result = json.loads(self.cli('upgrade_check', '--deep', '--write-path', self.summary).stdout)
        row, = result['steps']['historical-html']['details']
        self.assertEqual(row['status'], 'missing-material')
        self.assertNotIn('fingerprint', row)
        self.assertEqual(result['affected_writes'], [self.summary])
        self.assertIn('historical-html', result['pending'])
        self.cli('lint_wiki', '--fix', '--lint-files', self.summary, code=2)
        self.assertEqual(snapshot(self.kb), before)

    def test_054_html_acknowledgement_survives_with_identical_parser(self):
        from wiki_html import parser_fingerprint
        raw = self.old_html()
        original = raw.read_bytes()
        previous = self.root / 'previous'
        extract_legacy_skill('40cb253', previous)
        preview = json.loads(self.cli('upgrade_check', '--deep', skill=previous).stdout)
        row, = preview['steps']['historical-html']['details']
        self.assertEqual(row['status'], 'difference')
        self.cli('upgrade_check', '--apply', '--authorized', '--accept-html-diff',
                 row['fingerprint'], skill=previous)
        # Archived CLIs can use a separate interpreter. An interpreter change
        # deliberately changes the parser fingerprint and requires a new review.
        old_parser = subprocess.check_output(
            [skill_python(previous), '-c', 'from wiki_html import parser_fingerprint; print(parser_fingerprint())'],
            cwd=previous / 'scripts', text=True).strip()
        current = self.apply()
        new, = current['steps']['historical-html']['details']
        if old_parser == parser_fingerprint():
            self.assertEqual(new['status'], 'acknowledged')
            self.assertEqual(new['fingerprint'], row['fingerprint'])
            self.assertFalse(current['pending'])
        else:
            self.assertEqual(new['status'], 'difference')
            self.assertIn('historical-html', current['pending'])
        self.assertEqual(raw.read_bytes(), original)
