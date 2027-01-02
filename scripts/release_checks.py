"""Installation integrity and independently reviewed release signals (development only)."""
import ast
import hashlib
import json
from wiki_rule_fingerprint import canonical_ast, checker_fingerprint


def sha(data):
    return hashlib.sha256(data).hexdigest()


def managed(root):
    return sorted(p.relative_to(root).as_posix() for pattern in
                  ('SKILL.md', 'requirements.txt', 'scripts/*.py', 'references/*.json',
                   'references/*.md', 'templates/*.md') for p in root.glob(pattern)
                  if p.name != 'installation.json' and not p.name.startswith('._'))


def installation_data(root):
    from wiki_metadata import split_frontmatter
    version = split_frontmatter((root / 'SKILL.md').read_text())[1]['metadata']['version']
    return {'format': 1, 'version': version,
            'files': {p: sha((root / p).read_bytes()) for p in managed(root)}}


def check_installation(root):
    actual = json.loads((root / 'references/installation.json').read_text())
    expected = installation_data(root)
    if actual != expected:
        files = actual.get('files') if isinstance(actual, dict) else None
        files = files if isinstance(files, dict) else {}
        disk = expected['files']
        changed = sorted(p for p in files.keys() | disk.keys() if files.get(p) != disk.get(p))
        raise ValueError('安装清单过期、缺漏或混装，请恢复完整安装: ' +
                         ', '.join(changed or ['references/installation.json']))


def signals(root):
    # AST ignores presentation comments; formats and HTML logic remain independent.
    groups = {
        'compatibility': ['references/review-compatibility.json'],
        'schema': ['references/schema.json', 'scripts/wiki_config.py'],
        'review-format': ['scripts/wiki_review_store.py'],
        'upgrade-format': ['scripts/wiki_upgrade.py', 'scripts/upgrade_check.py',
                           'scripts/wiki_storage.py', 'references/migrations.json'],
        'source-access': ['scripts/okf_check.py', 'scripts/wiki_local_sources.py',
                          'scripts/wiki_grants.py', 'scripts/ingest_raw.py', 'scripts/wiki_io.py',
                          'scripts/lint_wiki.py', 'scripts/wiki_lint_checks.py',
                          'scripts/wiki_lint_links.py', 'scripts/wiki_lint_plan.py'],
        'html': ['scripts/html_markdown.py']}
    result = {}
    for name, paths in groups.items():
        values = {}
        for p in paths:
            text = (root / p).read_text()
            values[p] = canonical_ast(ast.parse(text, filename=p)) if p.endswith('.py') else json.loads(text)
        result[name] = sha(json.dumps(values, sort_keys=True).encode())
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
    old = baseline['signals']['evidence']
    if (old != current['evidence'] and
            baseline.get('compatibility', {}).get('evidence', {}).get('contract') == 'compatible-with-live-validation'):
        mapping = json.loads((root / 'references/review-compatibility.json').read_text())
        if old not in mapping.get(current['evidence'], []):
            errors.append('声明兼容但未登记上一版证据指纹')
    return errors
