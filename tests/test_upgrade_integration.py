"""Real old-install review reuse and staged local compilation regression."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kb_fixture import ROOT, extract_legacy_skill, skill_python, initialize_kb, page, snapshot, markdown
from wiki_metadata import split_frontmatter, body_sha256
from synthesis_wiki import review_fingerprint


class UpgradeIntegrationTests(unittest.TestCase):
    def command(self, skill, script, kb, *args):
        result = subprocess.run([skill_python(skill), str(skill / 'scripts' / script), str(kb), *args],
                                capture_output=True, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_real_033_nonempty_review_reuse_changed_content_and_move(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            old = temp / 'old-skill'
            extract_legacy_skill('b25e9ee', old)
            self.assertIn('version: 0.3.3', (old / 'SKILL.md').read_text())
            kb = initialize_kb(temp / 'kb')
            (kb / '.llm-wiki/upgrade-state.json').unlink()
            (kb / 'raw/a.md').write_text(page('source-material', '原文', 'one person succeeded'))
            (kb / 'wiki/summaries/a.md').write_text(page('source-summary', '摘要',
                '## 摘要\n\n只有一人成功。\n\n## 关键要点\n\n成功者数量需要核对。',
                generated={'by': 'llm-wiki/0.3.3', 'at': '2026-12-20T00:00:00Z'},
                sources=[{'id': 'a', 'resource': '../../raw/a.md'}]))
            file = temp / 'reviews.json'
            self.command(old, 'lint_wiki.py', kb, '--review-template', str(file))
            data = json.loads(file.read_text())
            self.assertTrue(data['records'])
            for record in data['records']:
                record.update(status='supported', reason='核对成功者为同一人。', reviewer='Agent:upgrade-regression',
                              reviewed_at='2026-12-20T00:00:00Z', evidence=[{'path': 'raw/a.md', 'quote': 'one person succeeded'}])
            file.write_text(json.dumps(data, ensure_ascii=False))
            old_report = self.command(old, 'lint_wiki.py', kb, '--review-file', str(file), '--save-reviews')
            self.assertIn('已有有效复核记录', old_report)
            before = snapshot(kb)
            report = self.command(ROOT, 'lint_wiki.py', kb, '--review-file', str(file))
            self.assertIn('已有有效复核记录', report)
            self.assertNotIn('未复用', report)
            self.assertEqual(before, snapshot(kb))
            upgraded = json.loads(self.command(ROOT, 'upgrade_check.py', kb, '--apply', '--authorized'))
            self.assertFalse(upgraded['pending'])
            self.assertTrue(upgraded['live_review']['diagnoses'])
            self.assertEqual(upgraded['live_review']['diagnoses'][0]['status'], 'reused')
            before = snapshot(kb)
            self.command(ROOT, 'upgrade_check.py', kb, '--apply', '--authorized')
            self.assertEqual(before, snapshot(kb))
            (kb / 'raw/a.md').write_text(page('source-material', '原文', '两人成功。'))
            changed = self.command(ROOT, 'lint_wiki.py', kb, '--review-file', str(file))
            self.assertIn('未复用', changed)
            from wiki_review_store import default_review_path
            store = default_review_path(kb)
            saved = store.read_bytes()
            moved = temp / 'moved'
            kb.rename(moved)
            result = json.loads(self.command(ROOT, 'upgrade_check.py', moved, '--deep'))
            self.assertEqual(result['live_review']['status'], 'not-loaded')
            self.assertFalse(result['pending'])

            args = [sys.executable, ROOT / 'scripts/lint_wiki.py', moved, '--review-file', store]
            denied = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(denied.returncode, 2)
            self.assertIn('--rebind-reviews', denied.stderr)
            denied = subprocess.run(args + ['--rebind-reviews', '--save-reviews'], capture_output=True)
            self.assertEqual(denied.returncode, 2)
            self.assertFalse(default_review_path(moved).exists())
            (moved / 'raw/a.md').write_bytes(before['raw/a.md'])
            flags = ['--review-file', store, '--rebind-reviews']
            preview = self.command(ROOT, 'lint_wiki.py', moved, *flags)
            self.assertIn('已有有效复核记录', preview)
            self.assertFalse(default_review_path(moved).exists())
            self.command(ROOT, 'lint_wiki.py', moved, *flags, '--save-reviews')
            self.assertIn('已有有效复核记录', self.command(ROOT, 'lint_wiki.py', moved))
            self.assertEqual(store.read_bytes(), saved)
            self.assertEqual(json.loads(default_review_path(moved).read_text())['knowledge_base'], str(moved.resolve()))

    def test_staged_agent_compilation_conflict_alias_update_query_and_lint(self):
        with tempfile.TemporaryDirectory() as temp:
            kb = Path(temp) / 'kb'
            raws = []
            def stage(number):
                result = subprocess.run([sys.executable, str(ROOT / 'tests/replay_semantic.py'), str(kb), '--step', str(number)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                raw = result.stdout.splitlines()[0]
                raws.append(raw)
                return raw
            def write_summary(name, raw, text):
                rel = 'wiki/summaries/' + name + '.md'
                meta = {'type': 'source-summary', 'title': name, 'description': '本地固定样本摘要。', 'tags': ['sample'],
                        'generated': {'by': 'llm-wiki/0.3.4', 'at': '2026-12-20T00:00:00Z'},
                        'sources': [{'id': 'raw', 'resource': '../../' + raw, 'body_sha256': body_sha256(split_frontmatter((kb / raw).read_text())[2])}]}
                body = '# ' + name + '\n\n## 摘要\n\n' + text + '\n\n## 关键要点\n\n产品用途见 [[entities/product-a]]。\n'
                (kb / rel).write_text(markdown(meta, body))
            def entity(price, extra='', catalog_raw=None):
                catalog_raw = catalog_raw or raws[-1]
                sources = [{'id': 'catalog', 'resource': '../../' + catalog_raw, 'body_sha256': body_sha256(split_frontmatter((kb / catalog_raw).read_text())[2])}]
                body = '# 产品 A\n\n产品 A 用于离线记录，不提供云端同步。\n\n当前目录价格为 ' + price + ' 元。[^catalog]\n\n' + extra + '\n\n## 来源\n\n[^catalog]: [[' + catalog_raw + ']]\n'
                if len(raws) > 1:
                    sources.append({'id': 'review', 'resource': '../../' + raws[1], 'body_sha256': body_sha256(split_frontmatter((kb / raws[1]).read_text())[2])})
                    body += '\n[^review]: [[' + raws[1] + ']]\n'
                (kb / 'wiki/entities/product-a.md').write_text(page('entity', '产品 A', body, aliases=['A 产品'], sources=sources))
            def finish():
                index = kb / 'wiki/index.md'
                from wiki_config import render_markdown_template
                text = render_markdown_template('index-template.md').replace('okf_version: "0.3"', 'okf_version: "0.2"')
                for folder, heading in [('summaries', '素材来源'), ('entities', '实体')]:
                    entries = ''.join('\n- [[' + str(p.relative_to(kb / 'wiki')).removesuffix('.md') + ']]' for p in (kb / 'wiki' / folder).glob('*.md'))
                    text = text.replace('## ' + heading, '## ' + heading + entries)
                text = text.replace('实体: 0', '实体: 1').replace('素材: 0', '素材: ' + str(len(list((kb / 'wiki/summaries').glob('*.md')))))
                index.write_text(text)
                plan = json.loads(self.command(ROOT, 'synthesis_wiki.py', kb, '--details'))
                for candidate in plan['batch']:
                    path = kb / candidate['path']
                    _, meta, body, _ = split_frontmatter(path.read_text())
                    meta['synthesis'] = {'reviewed_sha256': candidate['reviewed_sha256'], 'reviewed_in': plan['review_id'], 'deferred': []}
                    import yaml
                    path.write_text('---\n' + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + '---\n' + body)
                completed = json.loads(self.command(ROOT, 'synthesis_wiki.py', kb, '--details'))
                self.assertEqual(completed['remaining'], 0)
                log = next((kb / 'wiki/logs').glob('*.md'))
                with log.open('a') as stream:
                    stream.write('\n本阶段完成来源核对、实体复用与提炼。\n')
                    if completed.get('checkpoint_record'):
                        stream.write(completed['checkpoint_record'] + '\n')
                report = self.command(ROOT, 'lint_wiki.py', kb, '--fail-on', 'error')
                self.assertIn('🔴 严重: 0 个', report)
            raw = stage(1)
            write_summary('catalog', raw, '目录 A 产品为 10 元，B 产品为 20 元。')
            entity('10')
            finish()
            raw = stage(2)
            write_summary('review', raw, '独立报价 A 产品为 12 元，未说明日期与条件。')
            # Keep the catalog as the primary source; the independent quote remains distinct.
            entity('10', '冲突：独立报价为 12 元，条件未知。[^review]', catalog_raw=raws[0])
            finish()
            raw = stage(3)
            write_summary('catalog', raw, '更新目录 A 产品为 15 元，B 产品为 20 元。')
            entity('15', '冲突：独立报价为 12 元，条件未知。[^review]')
            finish()
            self.assertEqual(len(list((kb / 'wiki/entities').glob('*.md'))), 1)
            for term in ['产品 A', 'A 产品', '15 元', '12 元']:
                result = json.loads(self.command(ROOT, 'search_wiki.py', kb, term))
                self.assertGreater(result['total'], 0)
            self.assertEqual(json.loads(self.command(ROOT, 'search_wiki.py', kb, '保修'))['total'], 0)
            self.assertIn('10 元', (kb / raws[0]).read_text())

    def test_cli_write_preview_matches_block_and_explicit_repair(self):
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            (kb / 'raw/old.md').write_text(markdown({'type': 'source-material', 'source_media_type': 'text/html'}, 'Old extraction'))
            rel = 'wiki/concepts/affected.md'
            (kb / rel).write_text(markdown({'sources': [{'resource': '../../raw/old.md'}]}, '# A\n\n## 来源\n'))
            preview = json.loads(self.command(ROOT, 'upgrade_check.py', kb, '--write-path', rel))
            self.assertEqual(preview['affected_writes'], [rel])
            before = snapshot(kb)
            cmd = [sys.executable, str(ROOT / 'scripts/lint_wiki.py'), str(kb), '--fix', '--lint-files', rel]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('升级阻断', result.stderr)
            self.assertEqual(before, snapshot(kb))
            result = subprocess.run(cmd + ['--upgrade-repair'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(split_frontmatter((kb / rel).read_text())[1]['type'], 'concept')
