"""Generate actual nonempty old-version records, then validate exact compatibility."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from kb_fixture import ROOT, extract_legacy_skill, skill_python, page, snapshot
from wiki_rule_fingerprint import checker_fingerprint
from wiki_reviews import compatible_review_rules


class LegacyReuseTests(unittest.TestCase):
    def command(self, root, script, kb, *args):
        result = subprocess.run([skill_python(root), str(root / 'scripts' / script), str(kb), *args],
                                text=True, capture_output=True,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def exercise(self, reference, candidate, version=None):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            old = temp / 'old'
            extract_legacy_skill(reference, old)
            kb = temp / 'kb'
            self.command(old, 'init_wiki.py', kb)
            if version == '0.2':
                index = kb / 'wiki/index.md'
                index.write_text(index.read_text().replace('"0.3"', '"0.2"'))
            raw = kb / 'raw/a.md'
            raw.write_text(page('source-material', '原文', 'one person succeeded'))
            summary = kb / 'wiki/summaries/a.md'
            resource = '../../raw/a.md'
            if version == '0.3':
                resource = self.command(old, 'bind_source.py', kb, 'raw/a.md', '--show-uri').strip()
            summary.write_text(page('source-summary', '摘要',
                '## 摘要\n\n只有一人成功。\n\n## 关键要点\n\n成功者数量需要核对。',
                sources=[{'id': 'a', 'resource': resource}]))
            if version == '0.3':
                self.command(old, 'bind_source.py', kb, 'wiki/summaries/a.md', 'raw/a.md')
            reviews = temp / 'reviews.json'
            self.command(old, 'lint_wiki.py', kb, '--review-template', str(reviews))
            data = json.loads(reviews.read_text())
            self.assertTrue(data['records'])
            for record in data['records']:
                record.update(status='supported', reason='原文明确只有一人成功。', reviewer='Agent:regression',
                              reviewed_at='2026-12-25T00:00:00Z',
                              evidence=[{'path': 'raw/a.md', 'quote': 'one person succeeded'}])
            reviews.write_text(json.dumps(data, ensure_ascii=False))
            self.assertIn('已有有效复核记录', self.command(old, 'lint_wiki.py', kb, '--review-file', str(reviews)))
            if version:
                rules = checker_fingerprint()
                for record in data['records']:
                    self.assertIn(record['rules'], {rules, *compatible_review_rules(rules)})
                self.command(old, 'lint_wiki.py', kb, '--review-file', str(reviews), '--save-reviews')
                original = snapshot(temp)
                for args in [('人数',), ('--catalog',), ('--index-notes',)]:
                    self.command(candidate, 'search_wiki.py', kb, *args)
                diagnostics = json.loads(self.command(candidate, 'upgrade_check.py', kb, '--deep'))
                self.assertFalse(diagnostics['pending'])
                live = diagnostics['live_review']
                self.assertEqual(live['stale_or_out_of_scope'], 0)
                self.assertEqual([d['status'] for d in live['diagnoses']], ['reused'] * len(data['records']))
                self.assertEqual(snapshot(temp), original)
                if reference in ('e318c19', '40cb253'):
                    args = ('--apply', '--authorized')
                    upgraded = json.loads(self.command(candidate, 'upgrade_check.py', kb, *args))
                    self.assertEqual(upgraded['receipt']['format'], 1)
                    self.assertFalse(upgraded['pending'])
                    self.assertEqual(upgraded['receipt']['completed_version'], upgraded['installed_version'])
                    self.assertEqual((kb / '.llm-wiki/upgrade-state.pre-upgrade.json').read_bytes(),
                                     original['kb/.llm-wiki/upgrade-state.json'])
                    for path, content in original.items():
                        if path.startswith(('kb/wiki/', 'kb/raw/', '.llm-wiki-reviews/')):
                            self.assertEqual((temp / path).read_bytes(), content, path)
                    self.assertNotIn('installation', upgraded['receipt'])
                    self.assertEqual(upgraded['live_review']['stale_or_out_of_scope'], 0)
                    stable = snapshot(temp)
                    self.command(candidate, 'upgrade_check.py', kb, *args)
                    self.assertEqual(snapshot(temp), stable)
                    self.assertIn('已有有效复核记录', self.command(candidate, 'lint_wiki.py', kb))
            before = snapshot(kb)
            output = self.command(candidate, 'lint_wiki.py', kb, '--review-file', str(reviews))
            self.assertIn('已有有效复核记录', output)
            self.assertNotIn('未复用', output)
            self.assertEqual(before, snapshot(kb))
            original_summary = summary.read_bytes()
            summary.write_text(summary.read_text().replace('只有一人成功', '只有两人成功'))
            self.assertIn('未复用', self.command(candidate, 'lint_wiki.py', kb, '--review-file', str(reviews)))
            summary.write_bytes(original_summary)
            if version == '0.3':
                mapping_path = kb / '.llm-wiki/local-sources.json'
                original_mapping = mapping_path.read_bytes()
                mapping = json.loads(original_mapping)
                for entry in mapping.values():
                    for grant in entry['sources'].values():
                        grant['sha256'] = '0' * 64
                mapping_path.write_text(json.dumps(mapping))
                self.assertIn('未复用', self.command(candidate, 'lint_wiki.py', kb, '--review-file', str(reviews)))
                mapping_path.write_bytes(original_mapping)
            raw.write_text(page('source-material', '原文', 'two people succeeded'))
            self.assertIn('未复用', self.command(candidate, 'lint_wiki.py', kb, '--review-file', str(reviews)))
            if version:
                live = json.loads(self.command(candidate, 'upgrade_check.py', kb, '--deep'))['live_review']
                self.assertEqual(live['stale_or_out_of_scope'], len(data['records']))
                return
            raw.write_bytes(before['raw/a.md'])
            (kb / 'wiki/index.md').write_text((kb / 'wiki/index.md').read_text().replace('"0.2"', '"0.3"'))
            self.assertIn('未复用', self.command(candidate, 'lint_wiki.py', kb, '--review-file', str(reviews)))
            return {record['rules'] for record in data['records']}

    def test_search_upgrade_reuses_reviews_in_both_formats(self):
        for reference in ('4a28f73', '61ea124', 'ff33424', '72a9f16', 'e318c19', '40cb253'):
            for version in ('0.2', '0.3'):
                with self.subTest(reference=reference, version=version):
                    self.exercise(reference, ROOT, version)

    def test_real_034_and_033(self):
        for reference in ('3dc082a', 'b25e9ee'):
            with self.subTest(reference=reference):
                self.exercise(reference, ROOT)


if __name__ == '__main__':
    unittest.main()
