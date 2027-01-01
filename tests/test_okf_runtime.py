"""Exercise actual producer, consumers and CLI boundaries in isolated bundles."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kb_fixture import ROOT, page, snapshot
from init_wiki import initialize_kb
from wiki_config import load_schema
from wiki_links import build_target_index, resolve_standard_link
from wiki_local_sources import source_uri, resolve_local
from wiki_sources import load_documents
from wiki_config import SchemaError
from wiki_provenance import ProvenanceGraph


class RuntimeTests(unittest.TestCase):
    def command(self, script, kb, *args):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), str(kb), *args],
                                text=True, capture_output=True,
                                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_new_runtime_and_explicit_local_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            self.assertIn('okf_version: "0.3"', (kb / 'wiki/index.md').read_text())
            original = Path(temp) / 'original.txt'
            original.write_text('The cache stores results.\n')
            self.command('ingest_raw.py', kb, '--file', str(original), '--title', 'Cache')
            raw = next((kb / 'raw').glob('*.md')).relative_to(kb).as_posix()
            uri = source_uri(raw)
            relative = 'wiki/summaries/cache.md'
            (kb / relative).write_text(page('source-summary', 'Cache',
                '## 摘要\n\nThe cache stores results.\n\n## 关键要点\n\nCaches store results.',
                sources=[{'id': 'raw', 'resource': uri}], custom={'value': 'Yes'}))
            self.assertIsNone(resolve_local(kb, relative, uri).get('relative'))
            self.command('bind_source.py', kb, relative, raw)
            self.assertEqual(resolve_local(kb, relative, uri)['relative'], raw)
            schema = load_schema()
            inventory = build_target_index(kb, schema)
            graph = ProvenanceGraph(kb, schema, lambda source, target: resolve_standard_link(source, target, inventory))
            self.assertEqual(graph.walk(relative)[0], {raw})
            report = self.command('lint_wiki.py', kb, '--fix', '--details')
            self.assertNotIn('来源文件不存在或越界', report)
            self.assertNotIn('来源链没有可读取的 raw', report)
            query = json.loads(self.command('search_wiki.py', kb, 'Cache'))
            self.assertTrue(any(item['path'] == relative for item in query['results']))
            self.assertEqual(next(item for item in query['results'] if item['path'] == relative)['trust'], 'unverified')
            for status in ('deprecated', 'future-state'):
                current = (kb / relative).read_text()
                (kb / relative).write_text(current + '\n')
                (kb / relative).write_text(current.replace('type: source-summary', 'status: ' + status + '\ntype: source-summary'))
                self.assertFalse(any(item['path'] == relative for item in json.loads(self.command('search_wiki.py', kb, 'Cache'))['results']))
                self.assertTrue(any(item['path'] == relative for item in json.loads(self.command('search_wiki.py', kb, 'Cache', '--history'))['results']))
                (kb / relative).write_text(current)
            # Edits revoke grants until the trusted local producer renews the binding.
            with (kb / relative).open('a') as output:
                output.write('\nNew material.\n')
            self.assertIsNone(resolve_local(kb, relative, uri).get('relative'))
            self.command('bind_source.py', kb, relative, raw)
            self.assertEqual(resolve_local(kb, relative, uri)['relative'], raw)

    def test_upgrade_write_guard_obeys_standard_paths_and_local_grants(self):
        from unittest.mock import patch
        from wiki_upgrade import affected_writes
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            raw = 'raw/a.md'
            (kb / raw).write_text(page('source-material', 'Raw', 'Evidence'))
            relative = 'wiki/summaries/a.md'
            target = kb / relative
            target.write_text(page('source-summary', 'Summary', 'Evidence', sources=[{'resource': '../../raw/a.md'}], source_media_type='text/html', source_snapshot=raw))
            reads = []
            original = Path.read_bytes
            def read(path, *args, **kwargs):
                if path == kb / raw:
                    reads.append(path)
                return original(path, *args, **kwargs)
            with patch.object(Path, 'read_bytes', read):
                self.assertEqual(affected_writes(kb, [relative]), [])
            self.assertEqual(reads, [])
            target.write_text(page('source-summary', 'Summary', 'Evidence', sources=[{'resource': source_uri(raw)}]))
            self.command('bind_source.py', kb, relative, raw)
            with patch.object(Path, 'read_bytes', read):
                self.assertEqual(affected_writes(kb, [relative]), [])
            self.assertEqual(reads, [kb / raw])

    def test_trust_is_independent_of_evidence_review_and_unknown_types_are_consumed(self):
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            raw = 'raw/one.md'
            (kb / raw).write_text(page('source-material', '原文', 'one person succeeded'))
            relative = 'wiki/summaries/one.md'
            (kb / relative).write_text(page('source-summary', '人数',
                '## 摘要\n\n只有两人成功。\n\n## 关键要点\n\n人数需要核对。',
                generated={'by': 'test/1', 'at': '2026-12-20'}, tags='test',
                verified={'by': 'human:reviewer', 'at': '2026-12-25'},
                sources={'id': 'one', 'resource': source_uri(raw)}))
            self.command('bind_source.py', kb, relative, raw)
            query = json.loads(self.command('search_wiki.py', kb, '人数'))
            self.assertEqual(next(item for item in query['results'] if item['path'] == relative)['trust'], 'human-reviewed')
            reviews = Path(temp) / 'reviews.json'
            self.command('lint_wiki.py', kb, '--review-template', str(reviews))
            records = json.loads(reviews.read_text())['records']
            self.assertTrue(records)
            self.assertTrue(all(record['status'] == 'pending' for record in records))
            for record in records:
                record.update(status='supported', reason='原文明确说明成功人数。', reviewer='Agent:regression',
                              reviewed_at='2026-12-25T00:00:00Z',
                              evidence=[{'path': raw, 'quote': 'one person succeeded'}])
            from wiki_review_store import default_review_path
            from upgrade_check import evidence_check
            store = default_review_path(kb)
            store.parent.mkdir(parents=True)
            store.write_text(json.dumps({'version': 1, 'records': records}))
            before = snapshot(kb)
            result, pending = evidence_check(kb, scope='reviews')
            self.assertEqual([row['status'] for row in result['review-reuse']['diagnoses']],
                             ['reused'] * len(records))
            self.assertNotIn('review-reuse', pending)
            self.assertEqual(before, snapshot(kb))
            (kb / raw).write_text(page('source-material', '原文', 'two people succeeded'))
            result, pending = evidence_check(kb, scope='reviews')
            self.assertEqual([row['status'] for row in result['review-reuse']['diagnoses']],
                             ['content-changed'] * len(records))
            self.assertIn('review-reuse', pending)
            custom = kb / 'wiki/custom.md'
            custom.write_text('---\ntype: CustomConsumerType\ntitle: Alien\nx-nested: {flags: [Yes, true]}\n---\nAlien knowledge.\n')
            result = json.loads(self.command('search_wiki.py', kb, 'Alien'))
            self.assertTrue(any(item['path'] == 'wiki/custom.md' for item in result['results']))

    def test_same_names_boundary_versions_yaml_and_index_preservation(self):
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            (kb / 'wiki/raw').mkdir()
            (kb / 'raw/a.md').write_text(page('source-material', 'outside', 'outside'))
            (kb / 'wiki/raw/a.md').write_text(page('concept', 'inside', 'inside'))
            relative = 'wiki/concepts/a.md'
            target = kb / relative
            target.write_text('---\ntype: concept\ntitle: A\ncustom: {n: 010, label: Yes}\n---\n# A\n')
            index = kb / 'wiki/index.md'
            index.write_text(index.read_text().replace('okf_version: "0.3"',
                'okf_version: "0.3"\ntitle: Custom\nlicense: CC-BY-4.0\nx-extra: {a: Yes}'))
            frontmatter = index.read_text().split('---', 2)[1]
            schema = load_schema()
            inventory = build_target_index(kb, schema)
            self.assertEqual(resolve_standard_link(relative, '/raw/a.md', inventory)['relative'], 'wiki/raw/a.md')
            self.assertIsNone(resolve_standard_link(relative, '../../raw/a.md', inventory)['relative'])
            self.assertIsNone(resolve_standard_link(relative, '/raw/A.md', inventory)['relative'])
            self.assertEqual(resolve_standard_link(relative, '#a', inventory)['relative'], relative)
            self.assertEqual(resolve_standard_link(relative, '?query#A', inventory)['relative'], relative)
            index.write_text(index.read_text().replace('"0.3"', '"0.9"'))
            with self.assertRaises(SchemaError):
                build_target_index(kb, schema)
            unknown_docs, unknown_errors = load_documents(kb, ['wiki', 'raw'])
            self.assertFalse(unknown_docs)
            self.assertIn('wiki/index.md', unknown_errors)
            index.write_text(index.read_text().replace('"0.9"', '"0.3"'))
            documents, errors = load_documents(kb, ['wiki', 'raw'])
            self.assertEqual(documents[relative]['metadata']['custom'], {'n': 10, 'label': 'Yes'})
            original = target.read_bytes()
            self.command('lint_wiki.py', kb, '--fix')
            self.assertEqual(index.read_text().split('---', 2)[1], frontmatter)
            self.assertEqual(target.read_bytes(), original)
            index.write_text(index.read_text().replace('"0.3"', '"0.2"'))
            inventory = build_target_index(kb, schema)
            self.assertEqual(resolve_standard_link(relative, '/raw/a.md', inventory)['relative'], 'raw/a.md')
            documents, _ = load_documents(kb, ['wiki'])
            self.assertEqual(documents[relative]['metadata']['custom'], {'n': 8, 'label': True})
            index.write_text(index.read_text().replace('okf_version: "0.2"\n', ''))
            self.command('lint_wiki.py', kb, '--fix')
            self.assertNotIn('okf_version:', index.read_text())
            index.write_text('# Index\n\n## 概念\n')
            result = self.command('lint_wiki.py', kb, '--fix')
            self.assertNotIn('缺少 YAML frontmatter', result)
            self.assertNotIn('okf_version:', index.read_text())
            # A malicious package cannot substitute the entire bundle root.
            (kb / 'wiki').rename(kb / 'saved-wiki')
            (kb / 'wiki').symlink_to(kb / 'raw', target_is_directory=True)
            with self.assertRaises(SchemaError):
                build_target_index(kb, schema)
            documents, errors = load_documents(kb, ['wiki'])
            self.assertFalse(documents)
            self.assertIn('wiki', errors)

    def test_grants_are_independent_through_repairs_and_renewal(self):
        import hashlib
        from wiki_local_sources import bind, map_path
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            relative = 'wiki/summaries/a.md'
            a, b = 'raw/a.md', 'raw/b.md'
            sources = {source_uri(raw): raw for raw in [a, b]}
            for raw in (a, b):
                (kb / raw).write_text(page('source-material', raw, 'Evidence'))
            path = kb / relative
            path.write_text(page('source-summary', 'Title', '# 0o10\n\nEvidence',
                                 sources=[{'resource': uri} for uri in sources]).replace('title: Title\n', ''))
            before = snapshot(kb)
            self.assertEqual(self.command('bind_source.py', kb, './raw/a.md', '--show-uri').strip(), source_uri(a))
            self.assertEqual(self.command('bind_source.py', kb, relative, a, '--show-uri').strip(), source_uri(a))
            self.assertEqual(snapshot(kb), before)
            with self.assertRaises(SchemaError):
                bind(kb, relative, a, renew=True)
            self.command('bind_source.py', kb, './' + relative, a)
            self.command('bind_source.py', kb, relative, b)
            self.assertEqual(set(json.loads(map_path(kb).read_text())), {relative})
            self.command('lint_wiki.py', kb, '--fix')
            self.assertIn('title: "0o10"', path.read_text())
            for uri, raw in sources.items():
                self.assertEqual(resolve_local(kb, relative, uri)['relative'], raw)
            # Exercise legacy single-digest read and upgrade on first explicit renewal.
            old_map = {relative: {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'sources': sources}}
            map_path(kb).write_text(json.dumps(old_map))
            self.assertEqual(resolve_local(kb, relative, source_uri(a))['relative'], a)
            path.write_text(path.read_text() + 'material edit\n')
            before = snapshot(kb)
            rows = json.loads(self.command('bind_source.py', kb, '--list'))
            self.assertEqual(len(rows), 2)
            self.assertTrue(all('过期' in row['status'] for row in rows))
            report = self.command('lint_wiki.py', kb, '--details')
            self.assertIn('授权过期', report)
            self.assertNotIn('来源文件不存在或越界', report)
            self.assertNotIn('来源链未到达 raw', report)
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/impact_wiki.py'), str(kb), '--source', a],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            impact = json.loads(result.stdout)
            self.assertIn(relative, impact['unresolved_local_sources'])
            self.assertFalse(impact['affected'])
            self.assertEqual(snapshot(kb), before)
            self.command('bind_source.py', kb, relative, a, '--renew')
            self.assertEqual(resolve_local(kb, relative, source_uri(a))['relative'], a)
            self.assertIsNone(resolve_local(kb, relative, source_uri(b))['relative'])
            # A safe repair must not revive a stale sibling grant.
            path.write_text(path.read_text().replace('title: "0o10"\n', ''))
            bind(kb, relative, a)
            # The stale sibling leaves the impact unknown. A scoped repair can
            # carry the valid grant but must not silently renew its sibling.
            from wiki_upgrade import affected_writes
            self.assertEqual(affected_writes(kb, [relative]), [relative])
            self.command('lint_wiki.py', kb, '--fix', '--lint-files', relative, '--upgrade-repair')
            self.assertEqual(resolve_local(kb, relative, source_uri(a))['relative'], a)
            self.assertIsNone(resolve_local(kb, relative, source_uri(b))['relative'])
            (kb / a).unlink()
            self.assertIn('文件不存在', resolve_local(kb, relative, source_uri(a))['grant_error'])

    def test_single_source_mapping_allows_cross_page_claim_route(self):
        from wiki_local_sources import bind
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            raw, via = 'raw/a.md', 'wiki/summaries/a.md'
            (kb / raw).write_text(page('source-material', 'Original', 'Evidence'))
            (kb / via).write_text(page('source-summary', 'Summary', 'Evidence',
                                       sources={'id': 'first', 'resource': source_uri(raw)}))
            bind(kb, via, raw)
            idx = build_target_index(kb, load_schema())
            graph = ProvenanceGraph(kb, load_schema(), lambda p, t: resolve_standard_link(p, t, idx),
                                    resolve_claim_link=lambda p, t, _: resolve_standard_link(p, t, idx))
            links = graph.claim_links('wiki/concepts/a.md', 'Data [summary](../summaries/a.md)')
            self.assertEqual(links[0][1:3], (via, {raw}))

    def test_core_scalar_fix_and_log_exclusion(self):
        from wiki_metadata import split_frontmatter
        from okf_metadata import bundle_version
        from okf_check import inspect
        with tempfile.TemporaryDirectory() as temp:
            kb = initialize_kb(Path(temp) / 'kb')
            index = kb / 'wiki/index.md'
            index.write_text(index.read_text().replace('okf_version:', 'op: =\nokf_version:'))
            self.assertEqual(bundle_version(kb), '0.3')
            concept = kb / 'wiki/concepts/x.md'
            concept.write_text('# 1e5\n')
            log = kb / 'wiki/logs/202612.md'
            log.write_text(page('operation-log', 'HiddenLog', 'UniqueLogMarker', aliases=['AliasLeak']))
            custom = kb / 'wiki/custom.md'
            custom.write_text(page('custom', 'Visible', 'AliasLeak'))
            for flags in ([], ['--history']):
                result = json.loads(self.command('search_wiki.py', kb, 'UniqueLogMarker', *flags))
                self.assertFalse(result['results'])
                self.assertIn('wiki/logs/202612.md', result['skipped_paths'])
                self.assertFalse(json.loads(self.command('search_wiki.py', kb, 'HiddenLog', *flags))['results'])
            self.command('lint_wiki.py', kb, '--fix')
            self.assertEqual(split_frontmatter(concept.read_text(), '0.3')[1]['title'], '1e5')
            self.assertEqual(split_frontmatter(index.read_text(), '0.3')[1]['op'], '=')
            concept.write_text(page('concept', 'Title', 'Body', status='deprecated', superseded_by='#heading'))
            self.assertTrue(any(x['kind'] == 'superseded_by' for x in inspect(kb)['findings']))


if __name__ == '__main__':
    unittest.main()
