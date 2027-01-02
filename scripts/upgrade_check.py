#!/usr/bin/env python3
"""Read-only diagnostics by default; --apply --authorized records verified progress."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def check_script_inventory():
    """Report partial installs before importing any of the managed modules."""
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / 'references/installation.json').read_text(encoding='utf-8'))
    files = manifest['files']
    if not isinstance(files, dict):
        raise ValueError('installation.json 缺少有效文件清单')
    expected = {name for name in files if name.startswith('scripts/') and name.endswith('.py')}
    present = {f'scripts/{path.name}' for path in (root / 'scripts').glob('*.py') if path.is_file()}
    if expected - present:
        raise ValueError('缺少脚本: ' + ', '.join(sorted(expected - present)))


def installation_error(exc):
    print(json.dumps({'baseline': 'unknown', 'blocked_operations': ['write'], 'pending': [],
                      'reason': f'安装不完整，请恢复完整安装: {exc}'}, ensure_ascii=False, indent=2))
    raise SystemExit(1)


if __name__ == '__main__':
    try:
        check_script_inventory()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        installation_error(exc)

try:
    from wiki_config import load_schema, validate_structure
    from wiki_html import scan_html
    from wiki_grants import load_map
    from wiki_storage import atomic_write_text, check_format, serialized_write, system_path
    from wiki_upgrade import (affected_writes, digest, inspect, installation, ordered_steps,
                              read_receipt, step_definition, write_receipt)
except ImportError as exc:
    # A mixed installation can still have the previous version's manifest.
    if __name__ != '__main__':
        raise
    installation_error(exc)


def evidence_check(kb, scope=None):
    from wiki_review_store import default_review_path, read_store
    base = Path(kb).resolve()
    html, scan_errors = [], {}
    if scope != 'reviews':
        state = read_receipt(base)
        html, scan_errors = scan_html(base, state.get('steps', {}).get('historical-html', {}))
    review = {'status': 'not-loaded',
              'next': 'Locate external reviews.json; run lint_wiki.py KB --review-file FILE, add --rebind-reviews for a moved store'}
    if scope != 'html':
        try:
            path = default_review_path(base)
            review['path'] = str(path)
            if path.exists():
                records = read_store(path, base)
                review.update(status='loaded-not-validated', records=len(records),
                              next='Run lint_wiki.py KB --review-file FILE; validity is checked live, never stored')
        except (OSError, ValueError) as exc:
            review.update(status='read-failed', reason=str(exc))
    review_pending = False
    if review['status'] == 'loaded-not-validated':
        from wiki_links import build_target_index
        from wiki_lint_plan import plan_repairs
        from wiki_reviews import annotate_reviews, compatible_review_rules, dependency_fingerprint
        from wiki_rule_fingerprint import checker_fingerprint
        from wiki_scan import load_snapshot
        schema = load_schema()
        index = build_target_index(base, schema)
        snapshot = load_snapshot(base, schema, index)
        pages = [base / p for p in snapshot.documents]
        _, issues = plan_repairs(base, schema, pages, index, snapshot,
                                schema['paths']['index'], False, False, [])
        rules = checker_fingerprint()
        exported, stale = annotate_reviews(issues, snapshot, records, rules)
        allowed = {rules, *compatible_review_rules(rules)}
        used = {r['id'] for r in exported['records'] if r['status'] != 'pending'}
        diagnoses = []
        from migrate_review_fingerprints import whole_file_record
        for record in records:
            if whole_file_record(record, snapshot.originals):
                status = 'needs-fingerprint-migration'
                review['next'] = 'Run migrate_review_fingerprints.py KB FILE on the original matching snapshot'
            elif record['rules'] not in allowed:
                status = 'rules-incompatible'
            elif any(path not in snapshot.originals for path in record['dependencies']):
                status = 'read-failed'
            elif any(dependency_fingerprint(snapshot.originals[path], snapshot.parse(snapshot.originals[path], path),
                                            modern=(snapshot.version == "0.3" and path.startswith("wiki/"))) != expected
                     for path, expected in record['dependencies'].items()):
                status = 'content-changed'
            else:
                status = 'reused' if record['id'] in used else 'out-of-scope-or-pending'
            diagnoses.append({'id': record['id'], 'status': status})
        review['diagnoses'] = diagnoses
        review.update(status='checked', stale_or_out_of_scope=stale,
                      pending=sum(r['status'] == 'pending' for r in exported['records']))
        review_pending = bool(stale or snapshot.errors or index['scan_errors'])
    results = {'historical-html': html, 'review-reuse': review,
               'review-fingerprints': {'status': 'checked-by-review-reuse'},
               'local-state': {'status': 'verified'}}
    pending = []
    if scan_errors:
        results['scan-errors'] = scan_errors
    if scan_errors or any(r['status'] in ('difference', 'missing-material') for r in html):
        pending.append('historical-html')
    if review_pending:
        pending.append('review-reuse')
    return results, pending


def deep_check(kb, checkpoint=None, confirm=(), conflicts=None):
    missing = validate_structure(kb, load_schema())
    if missing:
        raise ValueError('迁移前提失败: ' + ', '.join(missing))
    current = installation()
    base = Path(kb).resolve()
    steps = ordered_steps()
    results, pending = {}, []
    load_map(kb)  # Validate even if no reviews or pages currently use a grant.
    old = read_receipt(kb)
    for index, step in enumerate(steps):
        previous = old.get('steps', {}).get(step['id'], {})
        if step['scope'] == 'html':
            # Reuse only verified comparisons. A checkpoint cannot authorize a difference.
            progress = system_path(kb, 'upgrade-progress.json')
            cache = previous
            if checkpoint and progress.exists():
                try:
                    interrupted = json.loads(progress.read_text())['steps'][step['id']]
                    verified = [r for r in interrupted['details'] if r['status'] == 'verified' and r.get('path')]
                    cache = {**previous, 'details': [*previous.get('details', []), *verified]}
                except (ValueError, KeyError, TypeError, AttributeError):
                    pass  # A damaged checkpoint is disposable.
            rows, errors = scan_html(base, cache, confirm, conflicts)
            relevant = {'rows': rows, 'scan-errors': errors}
        elif step['scope'] == 'reviews':
            # Library-level contract; record validity is always checked live by lint.
            relevant = {k: current[k] for k in ('rules', 'compatibility_hash')}
        else:
            relevant = {'format': 1}
        fingerprint = hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()
        applies = (previous.get('inputs') != fingerprint
                   or previous.get('definition') != step_definition(step))
        if not applies and previous.get('status') in ('verified', 'not-applicable'):
            results[step['id']] = {**previous, 'applicable': False}
            if checkpoint:
                checkpoint(results, pending + [s['id'] for s in steps[index + 1:]])
            continue
        if step['action'] == 'compare-html':
            status = ('missing-material' if any(r['status'] == 'missing-material' for r in rows) else
                      'pending' if any(r['status'] == 'difference' for r in rows) or errors else
                      'verified' if rows else 'not-applicable')
            details = rows + [dict(path=p, status="scan-error", reason=e) for p, e in errors.items()]
        elif step['action'] == 'verify-existing-reviews':
            # Verification capability is the library-level postcondition. Actual reuse
            # remains checked live by lint, including on moved libraries.
            status = 'verified'
            details = {'contract': 'live-validation-required', 'compatibility_hash': current['compatibility_hash']}
        else:
            status, details = 'verified', {'format': 1}
        results[step['id']] = {'status': status, 'applicable': applies, 'inputs': fingerprint,
                                'definition': step_definition(step),
                                'details': details}
        if status not in ('verified', 'not-applicable'):
            pending.append(step['id'])
        if checkpoint:
            checkpoint(results, pending + [s['id'] for s in steps[index + 1:]])
    return results, pending


def inputs(kb):
    base = Path(kb).resolve()
    values = {str(p.relative_to(base)): digest(p) for folder in ('raw', 'wiki')
              for p in (base / folder).rglob('*') if not p.is_symlink() and p.is_file()
              and p.name != '.DS_Store' and not p.name.startswith('._')}
    for name in ('local-sources.json', 'upgrade-state.json'):
        path = system_path(kb, name)
        if path.exists():
            values[name] = digest(path)
    return values


def validate_backup(state, installed):
    """Only completed receipts from known migration contracts can be restored."""
    check_format(state, 'upgrade-state.pre-upgrade.json')
    version = state.get('completed_version')
    if (not isinstance(version, str) or not re.fullmatch(r'\d+\.\d+\.\d+', version)
            or version != state.get('installed_version') or state.get('pending') != []
            or tuple(map(int, version.split('.'))) > tuple(map(int, installed.split('.')))):
        raise ValueError('备份版本无效、未完成或高于当前安装')
    steps = state.get('steps')
    definitions = ordered_steps()
    required = {step['id'] for step in definitions}
    if not isinstance(steps, dict) or set(steps) != required:
        raise ValueError('备份迁移步骤不完整')
    def fingerprint(value):
        return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)
    if not all(fingerprint(state.get(key)) for key in ('rules', 'compatibility_hash')):
        raise ValueError('备份规则指纹无效')
    for step in definitions:
        row = steps[step['id']]
        if (not isinstance(row, dict) or row.get('status') not in ('verified', 'not-applicable')
                or row.get('definition') != step_definition(step) or not fingerprint(row.get('inputs'))):
            raise ValueError('备份迁移结果无效')
    review = steps['review-reuse']
    local = steps['local-state']
    if (review['status'] != 'verified' or local['status'] != 'verified'
            or local.get('details') != {'format': 1}
            or review.get('details') != {'contract': 'live-validation-required',
                                         'compatibility_hash': state['compatibility_hash']}):
        raise ValueError('备份复核或系统状态契约无效')
    html = steps['historical-html'].get('details')
    if bool(html) != (steps['historical-html']['status'] == 'verified'):
        raise ValueError('备份 HTML 验收状态不一致')
    if (not isinstance(html, list) or any(not isinstance(r, dict) or not isinstance(r.get('path'), str)
            or r.get('status') not in ('verified', 'acknowledged', 'superseded')
            or (r['status'] == 'acknowledged' and not fingerprint(r.get('fingerprint'))) for r in html)):
        raise ValueError('备份 HTML 验收未完成')


def restore(kb, source):
    current = installation()
    # A validated backup can repair corrupt JSON but cannot replace a future format.
    live = system_path(kb, 'upgrade-state.json')
    if live.exists():
        try:
            state = json.loads(live.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            state = {}
        if isinstance(state, dict):
            check_format(state, live.name)
    backup = system_path(kb, 'upgrade-state.pre-upgrade.json')
    if Path(source).is_symlink() or Path(source).resolve() != backup:
        raise ValueError('只允许恢复本库的升级前备份')
    text = backup.read_text(encoding='utf-8')
    validate_backup(json.loads(text), current['installed_version'])
    atomic_write_text(live, text)


def execute(kb, args, result):
    missing = validate_structure(kb, load_schema())
    if missing:
        raise ValueError('结构缺失: ' + ', '.join(missing))
    if args.restore_state and result.get('sync_conflicts'):
        raise ValueError(result['reason'])
    if args.restore_state:
        restore(kb, args.restore_state)
        result.clear()
        result.update(inspect(kb))
    if args.apply and result['blocked_operations']:
        raise ValueError(result.get('reason', '先恢复完整兼容安装'))
    if args.deep or args.apply:
        before = inputs(kb) if args.apply else None
        progress = system_path(kb, 'upgrade-progress.json', create=args.apply)

        if args.apply and progress.exists():
            try:
                saved = json.loads(progress.read_text())
            except ValueError:
                saved = {}  # Invalid scratch data can be regenerated.
            if isinstance(saved, dict):
                check_format(saved, progress.name)

        def checkpoint(steps, pending):
            data = {'format': 1, 'steps': steps, 'pending': pending + ['input-validation']}
            atomic_write_text(progress, json.dumps(data, ensure_ascii=False, indent=2) + '\n')

        result['source_conflicts'] = {}
        results, pending = deep_check(kb, checkpoint if args.apply else None, args.accept_html_diff,
                                      result['source_conflicts'])
        result['live_review'] = evidence_check(kb, 'reviews')[0]['review-reuse']
        result.update(steps=results, pending=pending)
        result['blocked_scopes'] = [{'operation': 'content-write', 'dependency': row['path']}
            for row in results['historical-html']['details']
            if row['status'] in ('difference', 'missing-material', 'scan-error')]
        if args.apply:
            if inspect(kb)['blocked_operations'] or before != inputs(kb):
                raise ValueError('升级检查期间输入已改变，未写入正式回执')
            path = system_path(kb, 'upgrade-state.json')
            backup = system_path(kb, 'upgrade-state.pre-upgrade.json')
            if path.exists() and not backup.exists() and result['baseline'] not in ('unknown', result['installed_version']):
                original = path.read_text(encoding='utf-8')
                state = json.loads(original)
                if state.get('pending') == []:
                    validate_backup(state, result['installed_version'])
                    atomic_write_text(backup, original)
            result['receipt'] = write_receipt(kb, results, pending)
            progress.unlink(missing_ok=True)
    if args.write_path and not result['blocked_operations']:
        result['affected_writes'] = affected_writes(kb, args.write_path)


@serialized_write
def update(kb, args, result):
    # Recheck after acquiring the lock: another installer may have finished first.
    result.update(inspect(kb))
    execute(kb, args, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_dir')
    parser.add_argument('--deep', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--authorized', action='store_true')
    parser.add_argument('--write-path', action='append', default=[], help='Preview content-write protection for this KB-relative path')
    parser.add_argument('--restore-state', help='Explicit receipt backup to restore; does not restore content')
    parser.add_argument('--accept-html-diff', action='append', default=[], metavar='FINGERPRINT',
                        help='Acknowledge this exact --deep extraction difference with --apply --authorized')
    args = parser.parse_args()
    if (args.apply or args.restore_state) and not args.authorized:
        parser.error('持久化升级或恢复需要 --authorized')
    if args.accept_html_diff and not args.apply:
        parser.error('--accept-html-diff requires --apply --authorized')
    if args.restore_state and (args.apply or args.deep or args.write_path):
        parser.error('--restore-state must run separately')
    result = {}
    try:
        if args.apply or args.restore_state:
            update(args.kb_dir, args, result)
        else:
            result.update(inspect(args.kb_dir))
            execute(args.kb_dir, args, result)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result['error'] = str(exc)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get('error') or result['blocked_operations'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
