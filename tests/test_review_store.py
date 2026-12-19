import json
import tempfile
import unittest
from pathlib import Path

from kb_fixture import ROOT
from wiki_review_store import default_review_path, read_store, save_store
import test_reviews


class ReviewStoreTests(unittest.TestCase):
    def test_per_library_merge_and_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory)/'a', Path(directory)/'b'
            a.mkdir(); b.mkdir()
            self.assertNotEqual(default_review_path(a), default_review_path(b))
            self.assertFalse(default_review_path(a).exists())
            _, record = test_reviews.ReviewTests().approved()
            path = save_store(a, [record], [])
            self.assertEqual(read_store(path, a), [record])
            with self.assertRaises(ValueError):
                read_store(path, b)
            pending = {**record, 'status': 'pending'}
            save_store(a, [pending], [])
            self.assertEqual(read_store(path, a), [record])
            another = {**record, 'id': 'another'}
            save_store(a, [another], [])
            self.assertEqual(len(read_store(path, a)), 2)

    def test_symlink_parent_and_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            kb = Path(directory)/'kb'; kb.mkdir()
            target = Path(directory)/'target';target.mkdir()
            (Path(directory)/'.llm-wiki-reviews').symlink_to(target)
            with self.assertRaises(ValueError):
                save_store(kb, [], [])
            legacy = Path(directory)/'old.json'
            legacy.write_text(json.dumps({'version': 1, 'records': []}))
            self.assertEqual(read_store(legacy, kb), [])

    def test_cli_save_discovery_and_pending_rejection(self):
        import subprocess
        import sys
        from kb_fixture import ROOT, initialize_kb, page, snapshot
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(Path(directory)/'kb')
            (kb/'raw/a.md').write_text(page('source-material', 'A', 'one person succeeded'))
            (kb/'wiki/summaries/a.md').write_text(page('source-summary', 'A',
                '## 摘要\n\n只有一人成功。\n\n## 关键要点\n\n描述。',
                sources=[{'id': 'a', 'resource': '../../raw/a.md'}]))
            before = snapshot(kb)
            cmd = [sys.executable, str(ROOT/'scripts/lint_wiki.py'), str(kb)]
            def run(*args):
                return subprocess.run([*cmd, *args], capture_output=True, text=True)
            template = Path(directory)/'new.json'
            self.assertEqual(run('--review-template', str(template)).returncode, 0)
            self.assertFalse(default_review_path(kb).exists())
            self.assertEqual(run('--review-file', str(template), '--save-reviews').returncode, 2)
            data = json.loads(template.read_text())
            _, approved = test_reviews.ReviewTests().approved()
            for key in ('status', 'reason', 'reviewer', 'reviewed_at', 'evidence'):
                data['records'][0][key] = approved[key]
            template.write_text(json.dumps(data))
            self.assertEqual(run('--review-file', str(template), '--save-reviews').returncode, 0)
            exported = Path(directory)/'next.json'
            self.assertEqual(run('--review-template', str(exported)).returncode, 0)
            self.assertEqual(json.loads(exported.read_text())['records'][0]['status'], 'supported')
            self.assertEqual(snapshot(kb), before)
