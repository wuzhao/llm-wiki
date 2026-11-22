import copy
import json
import tempfile
import unittest
from pathlib import Path

from kb_fixture import markdown
import test_reviews
from wiki_reviews import annotate_reviews, digest, split_frontmatter
from migrate_review_fingerprints import LOCATION, WHOLE_FILE_RULES, rebind

class ReviewFingerprintTests(unittest.TestCase):
    def setUp(self):
        fixture = test_reviews.ReviewTests()
        self.state, self.findings = fixture.fixture()
        self.page = 'wiki/a.md'
        self.raw = 'raw/a.md'
        self.meta = {'type': 'concept', 'sources': [{'resource': '../raw/a.md', 'body_sha256': 'old'}]}
        self.body = '只有一人成功\n'
        self.set_page(self.meta)
        data, _ = annotate_reviews(self.findings, self.state, [], 'rules')
        self.record = data['records'][0]
        _, approved = fixture.approved()
        for key in ('status', 'reviewer', 'reason', 'evidence', 'reviewed_at'):
            self.record[key] = approved[key]

    def set_page(self, meta):
        text = markdown(meta, self.body)
        body = split_frontmatter(text)[2]
        first = text[:len(text)-len(body)].count('\n') + 1
        self.state.documents[self.page] = {'body': body, 'body_start_line': first}
        self.findings[0][1]['details'][0]['line'] = first
        self.state.originals[self.page] = text

    def stale(self):
        return annotate_reviews(self.findings, self.state, [self.record], 'rules')[1]

    def test_owner_bookkeeping_can_shift_claim_line(self):
        self.meta['sources'][0]['body_sha256'] = 'new'
        self.set_page({**self.meta, 'synthesis': {'reviewed_sha256': 'hash', 'reviewed_in': 'batch'},
                       'verified': [{'by': 'human:A', 'at': 'today'}]})
        self.assertNotEqual(self.record['line'], self.findings[0][1]['details'][0]['line'])
        self.assertEqual(self.stale(), 0)

    def test_source_list_custom_metadata_and_body_are_bound(self):
        for extra in ({'sources': []}, {'sources': self.meta['sources'] + [{'resource': 'b.md'}]},
                      {'custom': 2}, {'synthesis': {'custom': 2}}):
            with self.subTest(extra=extra):
                self.set_page({**self.meta, **extra})
                self.assertEqual(self.stale(), 1)
        self.set_page(self.meta)
        self.state.originals[self.page] += ' '
        self.assertEqual(self.stale(), 1)

    def test_source_bookkeeping_and_explicit_metadata_evidence(self):
        self.state.originals[self.raw] = markdown({'timestamp': 'first'}, 'one person succeeded')
        data, _ = annotate_reviews(self.findings, self.state, [], 'rules')
        self.record.update({k: data['records'][0][k] for k in ('id', 'dependencies')})
        self.state.originals[self.raw] = markdown({'timestamp': 'second', 'body_sha256': 'new'}, 'one person succeeded')
        self.assertEqual(self.stale(), 0)
        self.record['evidence'] = [{'field': 'timestamp', 'quote': 'first', 'path': self.raw}]
        self.assertEqual(self.stale(), 1)

    def test_migration_requires_exact_old_bytes_and_preserves_review(self):
        old = copy.deepcopy(self.record)
        old['rules'] = WHOLE_FILE_RULES
        old['dependencies'] = {p: digest(t) for p, t in self.state.originals.items()}
        identity = {k: old[k] for k in (*LOCATION, 'rules', 'dependencies')}
        old['id'] = digest(json.dumps(identity, ensure_ascii=False, sort_keys=True))
        with tempfile.TemporaryDirectory() as directory:
            kb = Path(directory)
            for path, text in self.state.originals.items():
                (kb/path).parent.mkdir(exist_ok=True)
                (kb/path).write_text(text)
            self.assertEqual(rebind(kb, [old], [self.record]), [self.record])
            (kb/self.raw).write_text('changed')
            with self.assertRaisesRegex(ValueError, '依赖指纹失配'):
                rebind(kb, [old], [self.record])
