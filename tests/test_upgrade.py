import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kb_fixture import ROOT, snapshot
from init_wiki import initialize_kb
from wiki_config import skill_version
from wiki_upgrade import inspect, guard, system_path, save_receipt
from decisions import append_decision, read_decisions
from upgrade_check import deep_check


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.kb = initialize_kb(self.base / 'kb')

    def test_initialization_and_readonly(self):
        before = snapshot(self.kb)
        self.assertEqual(inspect(self.kb)['baseline'], skill_version())
        guard(self.kb)
        deep_check(self.kb)
        self.assertEqual(before, snapshot(self.kb))

    def test_unknown_does_not_guess_and_multilibrary(self):
        system_path(self.kb, 'upgrade-state.json').unlink()
        before = snapshot(self.kb)
        self.assertEqual(inspect(self.kb)['baseline'], 'unknown')
        other = initialize_kb(self.base / 'other')
        self.assertEqual(inspect(other)['baseline'], skill_version())
        self.assertEqual(before, snapshot(self.kb))

    def test_partial_receipt_idempotency(self):
        system_path(self.kb, 'upgrade-state.json').unlink()
        save_receipt(self.kb, {'one': {'status': 'verified'}}, ['review-reuse'])
        self.assertEqual(inspect(self.kb)['baseline'], 'unknown')
        before = snapshot(self.kb)
        save_receipt(self.kb, {'one': {'status': 'verified'}}, ['review-reuse'])
        self.assertEqual(before, snapshot(self.kb))
        save_receipt(self.kb, {'one': {'status': 'verified'}}, [])
        self.assertEqual(inspect(self.kb)['baseline'], skill_version())

    def test_rollback_blocks_write_but_reads_work(self):
        path = system_path(self.kb, 'upgrade-state.json')
        data = json.loads(path.read_text())
        series, patch_number = skill_version().rsplit('.', 1)
        data['completed_version'] = f'{series}.{int(patch_number) + 1}'
        path.write_text(json.dumps(data))
        guard(self.kb)
        with self.assertRaises(ValueError):
            guard(self.kb, write=True)

    def test_mixed_install_rejected(self):
        with patch('wiki_upgrade.installation', side_effect=ValueError('mixed')):
            self.assertEqual(inspect(self.kb)['blocked_operations'], ['write'])
            guard(self.kb)
            with self.assertRaises(ValueError):
                guard(self.kb, write=True)

    def test_compatibility_hash_is_independent(self):
        from wiki_upgrade import installation
        real = installation()
        with patch('wiki_upgrade.installation', return_value={**real, 'compatibility_hash': 'changed'}):
            self.assertIn('review-reuse', inspect(self.kb)['pending'])

    def test_symlink_refused(self):
        path = system_path(self.kb, 'upgrade-state.json')
        path.unlink()
        path.symlink_to(self.base / 'outside')
        with self.assertRaises(ValueError):
            save_receipt(self.kb, {}, [])
        self.assertFalse((self.base / 'outside').exists())

    def test_decision_confirmation_supersession_conditions(self):
        record = dict(decision='Use local sources', scope='ingest', conditions='offline', basis='user approval', confirmed_by='owner')
        with self.assertRaises(ValueError):
            append_decision(self.kb, record)
        first = append_decision(self.kb, record, True)
        append_decision(self.kb, {**record, 'decision': 'Use archived sources', 'supersedes': first['id']}, True)
        self.assertEqual([r['state'] for r in read_decisions(self.kb, 'ingest', 'offline')], ['superseded', 'active'])
        self.assertEqual(read_decisions(self.kb, 'ingest', 'online')[-1]['state'], 'condition-conflict')
        before = snapshot(self.kb)
        read_decisions(self.kb)
        self.assertEqual(before, snapshot(self.kb))

    def test_moved_library_does_not_persist_machine_availability(self):
        moved = self.base / 'moved'
        self.kb.rename(moved)
        before = snapshot(moved)
        result, pending = deep_check(moved)
        self.assertEqual(result['review-reuse']['status'], 'verified')
        self.assertNotIn('review-reuse', pending)
        self.assertEqual(before, snapshot(moved))

    def test_installation_and_signal_checks_are_independent(self):
        import shutil
        from check_project import check_project
        from release_checks import installation_data
        release = self.base / 'release'
        shutil.copytree(ROOT, release, ignore=shutil.ignore_patterns('.git', '.venv', '__pycache__'))
        target = release / 'scripts/html_markdown.py'
        target.write_text(target.read_text() + '\nRELEASE_CHANGE = True\n')
        self.assertTrue(check_project(release))
        (release / 'references/installation.json').write_text(json.dumps(installation_data(release)))
        self.assertTrue(any('未审核发布信号: html' in e for e in check_project(release)))

    def test_decision_conflict_is_reported(self):
        record = dict(decision='A', scope='ingest', conditions='offline', basis='approval', confirmed_by='owner')
        append_decision(self.kb, record, True)
        append_decision(self.kb, {**record, 'decision': 'B'}, True)
        self.assertEqual({r['state'] for r in read_decisions(self.kb)}, {'conflict'})

    def test_manifest_rejects_unknown_and_contradictory_conditions(self):
        import shutil
        from wiki_upgrade import load_manifest
        root = self.base / 'manifest'
        (root / 'references').mkdir(parents=True)
        file = root / 'references/migrations.json'
        data = json.loads((ROOT / 'references/migrations.json').read_text())
        data['versions']['0.3.2']['steps'][0]['applies_when']['condition'] = 'eval'
        file.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            load_manifest(root)

    def test_selective_protection_prevents_partial_batch_and_allows_repair(self):
        # This fixture intentionally covers the legacy local raw path profile.
        index = self.kb / 'wiki/index.md'
        index.write_text(index.read_text().replace('"0.3"', '"0.2"'))
        from kb_fixture import markdown
        from wiki_io import WritePlan
        from wiki_upgrade import affected_writes
        html = self.kb / 'raw/old.md'
        html.write_text(markdown({'type': 'source-material', 'source_media_type': 'text/html'}, 'Old extraction'))
        target = self.kb / 'wiki/concepts/affected.md'
        target.write_text(markdown({'type': 'concept', 'sources': [{'resource': '../../raw/old.md'}]}, 'Affected'))
        other = self.kb / 'wiki/concepts/other.md'
        other.write_text(markdown({'type': 'concept'}, 'Unrelated'))
        paths = ['wiki/concepts/other.md', 'wiki/concepts/affected.md']
        self.assertEqual(affected_writes(self.kb, paths), [paths[1]])
        plan = WritePlan({p: (self.kb / p).read_text() + 'change\n' for p in paths},
                         {p: (self.kb / p).read_text() for p in paths})
        before = snapshot(self.kb)
        with self.assertRaises(ValueError):
            plan.apply(self.kb, [])
        self.assertEqual(before, snapshot(self.kb))
        guard(self.kb, write=True, paths=[paths[0]])
        guard(self.kb, paths=paths)
        plan.apply(self.kb, [], upgrade_repair=True)
        self.assertTrue(target.read_text().endswith('change\n'))

    def test_no_history_no_store_completes_and_checkpoints_resume(self):
        from wiki_upgrade import save_receipt
        system_path(self.kb, 'upgrade-state.json').unlink()
        def checkpoint(results, pending):
            save_receipt(self.kb, results, pending + ['input-validation'])
            if len(results) == 2:
                raise InterruptedError('simulated interruption')
        with self.assertRaises(InterruptedError):
            deep_check(self.kb, checkpoint)
        self.assertEqual(inspect(self.kb)['baseline'], 'unknown')
        results, pending = deep_check(self.kb)
        self.assertFalse(pending)
        save_receipt(self.kb, results, pending)
        self.assertEqual(inspect(self.kb)['baseline'], skill_version())
        before = snapshot(self.kb)
        results2, pending2 = deep_check(self.kb)
        # Applicability is recomputed; writing identical verified facts remains safe.
        self.assertFalse(pending2)
        self.assertEqual(before, snapshot(self.kb))
