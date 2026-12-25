import datetime
import unittest
from kb_fixture import ROOT
from okf_semantics import timestamp, signals, lifecycle_errors


class SemanticTests(unittest.TestCase):
    def test_dates_tiers_and_effective_events(self):
        self.assertEqual(timestamp('2026-12-25'), timestamp('2026-12-25T00:00:00Z'))
        self.assertEqual(timestamp('2026-12-25T08:00:00+08:00'), timestamp('2026-12-25'))
        self.assertIsNone(timestamp('2026-12-25T00:00:00'))
        meta = {'generated': {'by': 'agent/1', 'at': '2026-12-24'},
                'verified': [{'by': 'human:a', 'at': '2026-12-23'}, {'by': 'process:a', 'at': '2026-12-25'}]}
        self.assertEqual(signals(meta)['trust'], 'machine-confirmed')
        meta['verified'].append({'by': 'human:b', 'at': '2026-12-25'})
        self.assertEqual(signals(meta)['trust'], 'human-reviewed')
        self.assertEqual(len(signals(meta)['effective_verified']), 2)
        meta['generated']['at'] = '2026-12-26'
        self.assertEqual(signals(meta)['trust'], 'unverified')
        meta['verified'] = {'at': '2026-12-27'}
        self.assertTrue(signals(meta)['errors'])
        meta['stale_after'] = 'invalid'
        self.assertIs(signals(meta)['fresh'], False)
        meta['stale_after'] = None
        self.assertIs(signals(meta)['fresh'], False)
        meta['status'] = 'unknown'
        self.assertFalse(signals(meta)['current'])

    def test_lifecycle_bad_targets_and_cycle(self):
        docs = {name: {'metadata': {'status': 'deprecated', 'superseded_by': target}} for name, target in [('a', 'b'), ('b', 'a'), ('c', 'missing')]}
        errors = lifecycle_errors(docs, lambda source, target: {'relative': target})
        self.assertIn('循环', errors['a'][0])
        self.assertIn('越界', errors['c'][0])

    def test_actor_requires_identity_and_preserves_unknown_schemes(self):
        def verify(actor):
            return signals({'verified': {'by': actor, 'at': '2026-12-25'}})
        for actor in ('human:', 'human: ', 'bad actor', '/version', ':user', 'tool/'):
            self.assertEqual(verify(actor)['trust'], 'unverified')
            self.assertTrue(verify(actor)['errors'])
        for actor in ('team:editors', 'org:external', 'tool/version'):
            self.assertEqual(verify(actor)['trust'], 'machine-confirmed')
        self.assertEqual(verify('human:a')['trust'], 'human-reviewed')

    def test_deprecated_freshness_and_replacement_shape(self):
        from lint_wiki import check_freshness
        from wiki_config import load_schema
        schema = dict(load_schema(), _okf_version='0.3')
        meta = {'status': 'deprecated', 'stale_after': '2000-01-01'}
        self.assertEqual(check_freshness('wiki/concepts/a.md', meta, schema), [])
        meta['stale_after'] = 'invalid'
        issues = check_freshness('wiki/concepts/a.md', meta, schema)
        self.assertEqual(len(issues), 1)
        self.assertIn('无效', issues[0]['problem'])
        docs = {key: {'metadata': {'status': 'deprecated', 'superseded_by': value}}
                for key, value in [('empty', ''), ('unset', None), ('emptyList', []),
                                   ('fragment', '#heading'), ('array', ['b'])]}
        docs['active'] = {'metadata': {'status': 'stable', 'superseded_by': 'a.md'}}
        errors = lifecycle_errors(docs, lambda *_: self.fail('invalid links should not be followed'))
        self.assertEqual(set(errors), {'fragment', 'array', 'active'})
        self.assertNotIn('循环', str(errors))
        self.assertIn('deprecated', errors['active'][0])

    def test_single_mapping_keeps_review_identity_and_binds_evidence(self):
        from wiki_reviews import dependency_fingerprint
        from kb_fixture import markdown
        from wiki_metadata import split_frontmatter

        def fingerprint(metadata, body='original'):
            text = markdown(metadata, body)
            return dependency_fingerprint(text, split_frontmatter(text, '0.3'), modern=True)

        source = {'id': 'a', 'resource': 'a.md'}
        review = {'by': 'human:alice', 'at': '2026-01-01'}
        original = fingerprint({'sources': [source]})
        for value in [review, [review]]:
            self.assertEqual(fingerprint({'verified': value, 'sources': source}), original)
        self.assertNotEqual(fingerprint({'sources': source, 'verified': dict(review, custom=1)}), original)
        self.assertNotEqual(fingerprint({'sources': dict(source, resource='b.md')}), original)
        self.assertNotEqual(fingerprint({'sources': source}, 'changed'), original)
