"""Replay transport/evidence invariants; answer quality remains an Agent review."""
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from kb_fixture import ROOT, initialize_kb
from wiki_metadata import split_frontmatter


class SemanticReplayTests(unittest.TestCase):
    def test_fixed_sources_preserve_tables_versions_and_originals(self):
        fixture = json.loads((ROOT / 'tests/fixtures/semantic-replay.json').read_text())
        with tempfile.TemporaryDirectory() as directory:
            kb = initialize_kb(directory)
            saved = []
            for source in fixture['sources']:
                args = ['--url', 'data:text/html;charset=utf-8,' + urllib.parse.quote(source['html'])] if 'html' in source else ['--text', source['text']]
                result = subprocess.run([sys.executable, str(ROOT / 'scripts/ingest_raw.py'), str(kb),
                    *args, '--title', source['title'], '--source-id', source['id']], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                path = Path(result.stdout.strip())
                original = path.read_bytes()
                _, metadata, body, error = split_frontmatter(original.decode())
                self.assertFalse(error)
                if 'html' in source:
                    self.assertEqual((kb / metadata['source_snapshot']).read_bytes(), source['html'].encode())
                    self.assertIn('| B 产品 | 20 元 |', body)
                saved.append((path, original, metadata, body))
            self.assertIn('| A 产品 | 10 元 |', saved[0][3])
            self.assertIn('| A 产品 | 15 元 |', saved[2][3])
            self.assertIn('https://example.org/sub/a', saved[0][3])
            self.assertIn('first\n\n---\n\nsecond', saved[0][3])
            self.assertEqual(saved[2][2]['source_version'], 2)
            self.assertNotEqual(saved[0][0], saved[2][0])
            self.assertEqual(saved[0][0].read_bytes(), saved[0][1])
            # Print actual evidence for the human/Agent reviewer during explicit replay.
            if __name__ == '__main__':
                for path, _, metadata, body in saved:
                    print(path.relative_to(kb), metadata['source_id'], metadata['source_version'], body)
                print(json.dumps(fixture['questions'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    unittest.main()
