import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from okf_metadata import split_frontmatter, bundle_version
from okf_check import resolve_path, inspect
from wiki_metadata import split_frontmatter as legacy_parse


class AdapterTests(unittest.TestCase):
    def test_core_and_legacy_are_isolated(self):
        text = '---\na: 010\nb: 0o10\nc: 1:30\nd: Yes\ne: true\nf: 2026-12-25\ng: null\nh: {custom: [on, false]}\n---\nbody\n'
        data = split_frontmatter(text, '0.3')[1]
        self.assertEqual(data, dict(a=10, b=8, c='1:30', d='Yes', e=True,
                                   f='2026-12-25', g=None, h={'custom': ['on', False]}))
        self.assertEqual(legacy_parse(text)[1]['a'], 8)
        self.assertIs(legacy_parse(text)[1]['d'], True)
        self.assertEqual(split_frontmatter(text, '0.3')[2], 'body\n')
        self.assertTrue(split_frontmatter('---\na: 1\na: 2\n---\n', '0.3')[3])
        self.assertTrue(split_frontmatter('---\na: !custom x\n---\n', '0.3')[3])

    def test_standard_boundary_and_read_only_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            wiki = base / 'wiki'
            (wiki / 'raw').mkdir(parents=True)
            (base / 'raw').mkdir()
            (wiki / 'concepts').mkdir()
            (base / 'raw/a.md').write_text('outside')
            (wiki / 'raw/a.md').write_text('inside')
            page = wiki / 'concepts/a.md'
            page.write_text('---\ntype: concept\nx: Yes\n---\n[a](/raw/a.md)\n[b](../../raw/a.md)\n')
            (wiki / 'index.md').write_text('---\nokf_version: "0.2"\n---\n')
            before = {p: p.read_bytes() for p in base.rglob('*') if p.is_file()}
            self.assertEqual(resolve_path(wiki, page, '/raw/a.md').read_text(), 'inside')
            with self.assertRaises(ValueError):
                resolve_path(wiki, page, '../../raw/a.md')
            with self.assertRaises(ValueError):
                resolve_path(wiki, page, '/raw/A.md')
            with self.assertRaises(ValueError):
                resolve_path(wiki, page, '/raw/%2e%2e/%2e%2e/raw/a.md')
            (wiki / 'escape.md').symlink_to(base / 'raw/a.md')
            with self.assertRaises(ValueError):
                resolve_path(wiki, page, '/escape.md')
            (wiki / 'escape.md').unlink()
            report = inspect(base)
            self.assertTrue(report['read_only'])
            self.assertEqual(bundle_version(base), '0.2')
            self.assertTrue(any(x['kind'] == 'scalar-semantics' for x in report['findings']))
            self.assertTrue(any(x['kind'] == 'unresolved-path' for x in report['findings']))
            self.assertEqual(before, {p: p.read_bytes() for p in base.rglob('*') if p.is_file()})


if __name__ == '__main__':
    unittest.main()
