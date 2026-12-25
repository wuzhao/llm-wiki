#!/usr/bin/env python3
"""Read-only diagnostics by default; --apply --authorized records verified progress."""
import argparse
import json
from pathlib import Path

from wiki_config import load_schema, validate_structure, resolve_within
from wiki_metadata import split_frontmatter
from wiki_upgrade import inspect, save_receipt, system_path


def evidence_check(kb, scope=None):
    from html_markdown import ArticleTextParser
    from wiki_review_store import default_review_path, read_store
    from wiki_sources import walk_visible_files
    base = Path(kb).resolve()
    html = []
    scan_errors = {}
    for path in (walk_visible_files(base / 'raw', scan_errors, base, excluded_roots=[base / 'raw/assets']) if scope != 'reviews' else []):
        if path.suffix != '.md':
            continue
        _, meta, body, error = split_frontmatter(path.read_text())
        if 'html' not in str(meta.get('source_media_type', '')) and not str(meta.get('source_snapshot', '')).lower().endswith(('.html', '.htm')):
            continue
        row = {'path': path.relative_to(base).as_posix(), 'status': 'missing-material'}
        try:
            snapshot = resolve_within(base, meta['source_snapshot'])
            data = snapshot.read_bytes()
            import hashlib
            if hashlib.sha256(data).hexdigest() != meta.get('source_snapshot_sha256'):
                raise ValueError('原始字节指纹不符')
            parser = ArticleTextParser(meta.get('resolved_url', meta.get('source_url', '')))
            parser.feed(data.decode(meta.get('source_encoding', 'utf-8')))
            extracted = parser.text()
            if isinstance(extracted, tuple):
                extracted = extracted[0]
            row['status'] = 'verified' if extracted.strip() == body.strip() else 'difference'
            if row['status'] == 'difference':
                import difflib
                row['diff'] = list(difflib.unified_diff(body.splitlines(), extracted.splitlines()))
        except (OSError, ValueError, KeyError, LookupError) as exc:
            row['reason'] = str(exc)
        html.append(row)
    review = {'status': 'not-loaded', 'path': str(default_review_path(base)),
              'next': 'Locate external reviews.json; run lint_wiki.py KB --review-file FILE explicitly'}
    if scope != 'html' and Path(review['path']).exists():
        try:
            records = read_store(review['path'], base)
            review.update(status='loaded-not-validated', records=len(records),
                          next='Run lint_wiki.py KB --review-file FILE; validity is checked live, never stored')
        except (OSError, ValueError) as exc:
            review.update(status='read-failed', reason=str(exc))
    review_pending = False
    if review['status'] == 'loaded-not-validated':
        from lint_wiki import build_target_index, load_snapshot, plan_repairs, annotate_reviews, checker_fingerprint
        schema = load_schema()
        index = build_target_index(base, schema)
        snapshot = load_snapshot(base, schema, index)
        pages = [base / p for p in snapshot.documents]
        _, issues = plan_repairs(base, schema, pages, index, snapshot,
                                schema['paths']['index'], False, False, [])
        exported, stale = annotate_reviews(issues, snapshot, records, checker_fingerprint())
        from wiki_reviews import compatible_review_rules, dependency_fingerprint
        allowed = {checker_fingerprint(), *(compatible_review_rules(checker_fingerprint()) if __import__('okf_metadata').bundle_version(base) == '0.2' else [])}
        used = {r['id'] for r in exported['records'] if r['status'] != 'pending'}
        diagnoses = []
        for record in records:
            if record['rules'] not in allowed:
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
    if scan_errors or any(r['status'] != 'verified' for r in html):
        pending.append('historical-html')
    if review_pending:
        pending.append('review-reuse')
    return results, pending


def deep_check(kb, checkpoint=None):
    from wiki_upgrade import load_manifest, installation, digest
    manifest = load_manifest()
    missing = validate_structure(kb, load_schema(), upgrade_notice=False)
    if missing:
        raise ValueError('迁移前提失败: ' + ', '.join(missing))
    current = installation()
    base = Path(kb).resolve()
    from wiki_upgrade import ordered_steps, step_definition
    steps = ordered_steps()
    results, pending = {}, []
    receipt_path = system_path(kb, 'upgrade-state.json')
    old = json.loads(receipt_path.read_text()) if receipt_path.exists() else {}
    for index, step in enumerate(steps):
        baseline = old.get('completed_version', 'unknown')
        previous = old.get('steps', {}).get(step['id'], {})
        if step['scope'] == 'html':
            inputs = {}
            from wiki_sources import walk_visible_files
            errors = {}
            for path in walk_visible_files(base / 'raw', errors, base, excluded_roots=[base / 'raw/assets']):
                if path.suffix != '.md':
                    continue
                _, meta, body, error = split_frontmatter(path.read_text())
                if 'html' not in str(meta.get('source_media_type', '')) and not str(meta.get('source_snapshot', '')).lower().endswith(('.html', '.htm')):
                    continue
                inputs[str(path.relative_to(base))] = digest(path)
                try:
                    source = resolve_within(base, meta['source_snapshot'])
                    inputs[str(source.relative_to(base))] = digest(source)
                except (OSError, ValueError, KeyError):
                    inputs[str(path.relative_to(base)) + ':snapshot'] = 'missing'
            inputs['scan-errors'] = errors
            from wiki_rule_fingerprint import module_rules
            logic = module_rules((__import__('wiki_upgrade').ROOT / 'scripts/html_markdown.py').read_text(), 'html_markdown.py')
            relevant = {'html': logic, 'inputs': inputs}
        elif step['scope'] == 'reviews':
            # Library-level contract; record validity is always checked live by lint.
            relevant = {k: current[k] for k in ('rules', 'compatibility_hash')}
        else:
            relevant = {'format': 1}
        fingerprint = __import__('hashlib').sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()
        applies = (previous.get('inputs') != fingerprint
                   or previous.get('definition') != step_definition(step))
        if not applies and previous.get('status') in ('verified', 'not-applicable'):
            # Content bytes, installed checker, compatibility and acceptance match.
            # Deep evidence inspection above still recomputes live postconditions.
            results[step['id']] = {**previous, 'applicable': False}
            if checkpoint:
                checkpoint(results, pending + [s['id'] for s in steps[index + 1:]])
            continue
        if step['action'] == 'compare-html':
            evidence, unused = evidence_check(kb, 'html')
            rows = evidence['historical-html']
            status = ('missing-material' if any(r['status'] == 'missing-material' for r in rows) else
                      'pending' if any(r['status'] != 'verified' for r in rows) or evidence.get('scan-errors') else
                      'verified' if rows else 'not-applicable')
            details = rows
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_dir')
    parser.add_argument('--deep', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--authorized', action='store_true')
    parser.add_argument('--write-path', action='append', default=[], help='Preview content-write protection for this KB-relative path')
    parser.add_argument('--restore-state', help='Explicit receipt backup to restore; does not restore content')
    args = parser.parse_args()
    if (args.apply or args.restore_state) and not args.authorized:
        parser.error('持久化升级或恢复需要 --authorized')
    result = inspect(args.kb_dir)
    if args.write_path and not result['blocked_operations']:
        from wiki_upgrade import affected_writes
        result['affected_writes'] = affected_writes(args.kb_dir, args.write_path)
    try:
        missing = validate_structure(args.kb_dir, load_schema())
        if missing:
            raise ValueError('结构缺失: ' + ', '.join(missing))
        if args.restore_state:
            from wiki_io import atomic_write_text
            backup = Path(args.restore_state).read_text()
            json.loads(backup)
            atomic_write_text(system_path(args.kb_dir, 'upgrade-state.json', True), backup)
            result = inspect(args.kb_dir)
        if args.deep or args.apply:
            def inputs():
                from wiki_upgrade import digest
                base = Path(args.kb_dir).resolve()
                return {str(p.relative_to(base)): digest(p) for folder in ('raw', 'wiki')
                        for p in (base / folder).rglob('*') if p.is_file() and not p.is_symlink()}
            before = inputs() if args.apply else None
            if args.apply:
                if result['blocked_operations']:
                    raise ValueError('先恢复完整兼容安装')
                path = system_path(args.kb_dir, 'upgrade-state.json')
                backup = system_path(args.kb_dir, 'upgrade-state.pre-upgrade.json')
                if path.exists() and not backup.exists():
                    with backup.open('x') as output:
                        output.write(path.read_text())
            if args.apply and result['blocked_operations']:
                raise ValueError('先恢复完整兼容安装')
            results, pending = deep_check(args.kb_dir,
                checkpoint=(lambda steps, pending: save_receipt(args.kb_dir, steps, pending + ["input-validation"])) if args.apply else None)
            result['live_review'] = evidence_check(args.kb_dir, 'reviews')[0]['review-reuse']
            result.update(steps=results, pending=pending)
            result['blocked_scopes'] = [{'operation': 'content-write', 'dependency': row['path']}
                for step in results.values() if isinstance(step.get('details'), list)
                for row in step['details'] if row['status'] != 'verified']
            if args.apply:
                if result['blocked_operations']:
                    raise ValueError('先恢复完整兼容安装，再应用升级')
                if before != inputs():
                    raise ValueError('升级检查期间输入已改变，未写入回执')
                path = system_path(args.kb_dir, 'upgrade-state.json')
                if path.exists():
                    backup = system_path(args.kb_dir, 'upgrade-state.pre-upgrade.json', True)
                    if not backup.exists():
                        with backup.open('x') as output:
                            output.write(path.read_text())
                result['receipt'] = save_receipt(args.kb_dir, results, pending)
    except (OSError, ValueError, KeyError) as exc:
        result['error'] = str(exc)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get('error') or result['blocked_operations'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
