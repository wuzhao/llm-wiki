"""Installation integrity and independently reviewed release signals (development only)."""
import ast
import hashlib
import json
from pathlib import Path


def sha(data):
    return hashlib.sha256(data).hexdigest()


def managed(root):
    return sorted(p.relative_to(root).as_posix() for pattern in
                  ('SKILL.md', 'requirements.txt', 'scripts/*.py', 'references/*.json',
                   'references/*.md', 'templates/*.md') for p in root.glob(pattern)
                  if p.name != 'installation.json')


def installation_data(root):
    from wiki_metadata import split_frontmatter
    version = split_frontmatter((root / 'SKILL.md').read_text())[1]['metadata']['version']
    return {'format': 1, 'version': version,
            'files': {p: sha((root / p).read_bytes()) for p in managed(root)}}


def check_installation(root):
    actual = json.loads((root / 'references/installation.json').read_text())
    if actual != installation_data(root):
        raise ValueError('安装清单过期、缺漏或混装；请恢复完整安装')


def signals(root):
    # AST ignores presentation comments; formats and HTML logic remain independent.
    groups = {
        'evidence': ['scripts/wiki_evidence.py', 'scripts/wiki_fragments.py',
                     'scripts/wiki_numbers.py', 'scripts/wiki_provenance.py',
                     'scripts/wiki_reviews.py', 'scripts/wiki_review_policy.py',
                     'scripts/wiki_sources.py', 'scripts/wiki_rule_fingerprint.py'],
        'compatibility': ['references/review-compatibility.json'],
        'schema': ['references/schema.json', 'scripts/wiki_config.py'],
        'review-format': ['scripts/wiki_review_store.py'],
        'upgrade-format': ['scripts/wiki_upgrade.py'],
        'html': ['scripts/html_markdown.py']}
    result = {}
    for name, paths in groups.items():
        values = {}
        for p in paths:
            text = (root / p).read_text()
            values[p] = ast.dump(ast.parse(text), include_attributes=False) if p.endswith('.py') else json.loads(text)
        result[name] = sha(json.dumps(values, sort_keys=True).encode())
    from wiki_rule_fingerprint import checker_fingerprint
    result['evidence'] = checker_fingerprint(root / 'scripts')
    return result


def check_release(root):
    baseline = json.loads((root / 'release-baseline.json').read_text())
    current = signals(root)
    errors = []
    for name, value in current.items():
        if value == baseline['signals'].get(name):
            continue
        approval = baseline.get('compatibility', {}).get(name, {})
        # Exact old/new pair, existing regression and an explicit contract are required.
        if not (approval.get('from') == baseline['signals'].get(name)
                and approval.get('to') == value
                and approval.get('contract') == 'compatible-with-live-validation'
                and approval.get('tests')
                and all((root / p).is_file() and p.startswith('tests/test_') for p in approval['tests'])):
            errors.append('未审核发布信号: ' + name)
    return errors
