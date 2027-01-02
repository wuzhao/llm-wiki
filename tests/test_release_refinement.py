import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from kb_fixture import ROOT
from init_wiki import initialize_kb
from upgrade_check import deep_check
from wiki_config import skill_version
from wiki_upgrade import save_receipt, inspect, load_manifest
from release_checks import installation_data, check_installation, signals, check_release


def next_patch():
    series, patch_number = skill_version().rsplit('.', 1)
    return f'{series}.{int(patch_number) + 1}'


class ReleaseRefinementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'release'
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns('.git', '.venv', '__pycache__'))

    def refresh(self):
        (self.root / 'references/installation.json').write_text(json.dumps(installation_data(self.root)))

    def test_compatible_version_needs_no_migration(self):
        skill = self.root / 'SKILL.md'
        skill.write_text(skill.read_text().replace(f'version: {skill_version()}', f'version: {next_patch()}'))
        self.refresh()
        check_installation(self.root)
        self.assertNotIn(next_patch(), load_manifest(self.root)['versions'])
        self.assertFalse(check_release(self.root))

    def test_missing_installation_and_missing_entry(self):
        file = self.root / 'references/installation.json'
        data = json.loads(file.read_text())
        data['files'].pop('SKILL.md')
        file.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            check_installation(self.root)
        file.unlink()
        with self.assertRaises(OSError):
            check_installation(self.root)

    def test_excluded_code_still_requires_release_review(self):
        groups = {
            'source-access': ('okf_check', 'lint_wiki', 'wiki_lint_checks', 'wiki_lint_links', 'wiki_lint_plan'),
            'upgrade-format': ('wiki_upgrade', 'wiki_storage'),
        }
        for signal, modules in groups.items():
            for name in modules:
                with self.subTest(module=name):
                    path = self.root / f'scripts/{name}.py'
                    original = path.read_text()
                    path.write_text(original + '\nUNUSED = 1\n')
                    self.refresh()
                    self.assertEqual(check_release(self.root), ['未审核发布信号: ' + signal])
                    path.write_text(original)

    def test_compatibility_claim_requires_previous_fingerprint(self):
        path = self.root / 'references/review-compatibility.json'
        mapping = json.loads(path.read_text())
        mapping.pop(signals(self.root)['evidence'])
        path.write_text(json.dumps(mapping))
        self.assertIn('声明兼容但未登记上一版证据指纹', check_release(self.root))

    def test_exact_compatibility_registration(self):
        target = self.root / 'scripts/html_markdown.py'
        target.write_text(target.read_text() + '\nNEW_SIGNAL = 1\n')
        self.refresh()
        self.assertEqual(check_release(self.root), ['未审核发布信号: html'])
        file = self.root / 'release-baseline.json'
        data = json.loads(file.read_text())
        data['compatibility']['html'] = {'from': data['signals']['html'],
            'to': signals(self.root)['html'], 'contract': 'compatible-with-live-validation',
            'tests': ['tests/test_html_markdown.py']}
        file.write_text(json.dumps(data))
        self.assertFalse(check_release(self.root))
        target.write_text(target.read_text() + '\nANOTHER_SIGNAL = 2\n')
        self.assertTrue(check_release(self.root))

    def test_display_and_one_step_change(self):
        kb = initialize_kb(Path(self.temp.name) / 'kb')
        results, pending = deep_check(kb)
        save_receipt(kb, results, pending)
        with patch('upgrade_check.evidence_check', side_effect=AssertionError('must skip evidence work')):
            results, pending = deep_check(kb)
        self.assertFalse(pending)
        self.assertTrue(all(not s['applicable'] for s in results.values()))
        manifest = load_manifest()
        manifest['versions']['0.3.4']['steps'][0]['agent_next'] += ' changed'
        with patch('wiki_upgrade.load_manifest', return_value=manifest):
            results, pending = deep_check(kb)
        self.assertEqual([k for k,v in results.items() if v['applicable']], ['local-state'])
        self.assertFalse(inspect(kb)['pending'])

    def test_display_refresh_and_compatible_upgrade_preserve_receipts(self):
        kb = initialize_kb(Path(self.temp.name) / 'kb')
        results, pending = deep_check(kb)
        save_receipt(kb, results, pending)
        target = self.root / 'scripts/search_wiki.py'
        target.write_text(target.read_text() + '\n# Display-only maintenance.\n')
        self.refresh()
        with patch('wiki_upgrade.ROOT', self.root):
            self.assertFalse(inspect(kb)['pending'])
            result, pending = deep_check(kb)
        self.assertFalse(pending)
        self.assertTrue(all(not row['applicable'] for row in result.values()))
        skill = self.root / 'SKILL.md'
        skill.write_text(skill.read_text().replace(f'version: {skill_version()}', f'version: {next_patch()}'))
        self.refresh()
        with patch('wiki_upgrade.ROOT', self.root), patch('wiki_upgrade.skill_version', return_value=next_patch()):
            self.assertFalse(inspect(kb)['pending'])
            result, pending = deep_check(kb)
        self.assertFalse(pending)
        self.assertTrue(all(not row['applicable'] for row in result.values()))
