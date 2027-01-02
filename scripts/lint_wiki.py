#!/usr/bin/env python3
"""Validate a knowledge base, preview repairs and apply authorized writes."""
import argparse
import datetime
import fcntl
import json
import os
import sys
from pathlib import Path

try:
    import yaml
except ImportError as exc:
    raise SystemExit(
        f"缺少 PyYAML；使用当前解释器 {sys.executable} 安装依赖文件 "
        f"{Path(__file__).resolve().parents[1] / 'requirements.txt'} 中的依赖。"
    ) from exc

from wiki_config import (SchemaError, TemplateError, is_asset_path, load_schema,
                         render_markdown_template, resolve_within, validate_structure)
from wiki_io import atomic_write_text, checked_destination
from wiki_links import build_target_index, is_allowed_target
from wiki_lint_checks import check_conflicts, check_freshness, heuristic_checks, make_issue
from wiki_lint_links import check_index_consistency, scan_links
from wiki_lint_plan import plan_repairs
from wiki_lint_report import build_report
from wiki_metadata import split_frontmatter
from wiki_review_store import default_review_path, read_store, save_store
from wiki_reviews import annotate_reviews
from wiki_scan import load_snapshot
from wiki_sources import walk_visible_files
from wiki_upgrade import guard


def create_or_append_log(kb_dir, schema, checked, issues, fixed, severity_counts):
    log_path, template = prepare_log(kb_dir, schema)
    now = datetime.datetime.now(datetime.timezone.utc)
    descriptor = os.open(log_path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+b") as log_file:
        fcntl.flock(log_file, fcntl.LOCK_EX)
        if os.fstat(log_file.fileno()).st_size == 0:
            log_file.write(template.encode("utf-8"))
            log_file.flush()
        size = os.fstat(log_file.fileno()).st_size
        tail = os.pread(log_file.fileno(), min(size, 4), max(0, size - 4)).replace(b"\r\n", b"\n")
        separator = b"" if tail.endswith(b"\n\n") else b"\n" if tail.endswith(b"\n") else b"\n\n"
        entry = (
            f"## [{now:%Y-%m-%d}] lint | mode=fix\n\n"
            f"- Checked: {checked} files\n"
            f"- Issues: {issues} (严重 {severity_counts['🔴']} / 中等 {severity_counts['🟡']} / 轻微 {severity_counts['🔵']})\n"
            f"- Auto-fixed: {fixed}\n"
        )
        log_file.write(separator + entry.encode("utf-8"))
        log_file.flush()
        os.fsync(log_file.fileno())


def prepare_log(kb_dir, schema):
    now = datetime.datetime.now(datetime.timezone.utc)
    relative = f"{schema['paths']['logs']}/{now:%Y%m}.md"
    log_path = checked_destination(kb_dir, relative)
    template = render_markdown_template("log-template.md", now)
    return log_path, template


def parse_args():
    parser = argparse.ArgumentParser(description="LLM Wiki Lint Tool")
    parser.add_argument("kb_dir", help="Path to the knowledge base directory")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--lint-dirs", nargs="*", help="Directories to lint, relative to kb_dir")
    scope.add_argument("--lint-files", nargs="+", help="Markdown files to lint, relative to kb_dir; always includes index")
    parser.add_argument("--index-file", help="Index file path, relative to kb_dir")
    parser.add_argument("--fix", action="store_true", help="Enable safe deterministic auto-fixes")
    parser.add_argument("--dry-run", action="store_true", help="Report without writing; combine with --fix to preview repairs")
    parser.add_argument("--strict-sources", action="store_true", help="Treat inaccessible external source files as errors")
    parser.add_argument("--report-file", help="Path to save the markdown report")
    parser.add_argument("--details", action="store_true", help="Print full diagnostics instead of the default summary")
    parser.add_argument("--report-page", nargs="+", help="Show details for these KB-relative paths; does not limit checks or fixes")
    parser.add_argument("--report-category", choices=("evidence", "citation", "other"),
                        help="Filter displayed details only; exit status still covers every finding")
    parser.add_argument("--review-file", help="Read semantic reviews; completed reviews can lower evidence warnings to advisory")
    parser.add_argument("--review-template", help="Export current review records as JSON outside the knowledge base")
    parser.add_argument("--fail-on", choices=("error", "warning", "any"),
                        help="Exit 1 when unresolved issues meet this severity threshold")
    parser.add_argument("--rebind-reviews", action="store_true", help="Validate a moved library's original store, save only with --save-reviews")
    parser.add_argument("--save-reviews", action="store_true", help="Merge validated completed reviews into the per-library default store")
    parser.add_argument("--upgrade-repair", action="store_true", help="Explicit authorization to repair selected upgrade-affected files; requires --fix --lint-files")
    args = parser.parse_args()
    if args.rebind_reviews and (not args.review_file or args.fix):
        parser.error("--rebind-reviews requires --review-file and cannot be combined with --fix")
    if args.upgrade_repair and (not args.fix or not args.lint_files):
        parser.error("--upgrade-repair requires --fix --lint-files")
    return parser, args


def load_review_input(parser, args):
    try:
        initial_check = guard(args.kb_dir, write=(args.fix and not args.dry_run) or args.save_reviews)
    except SchemaError as exc:
        parser.error(str(exc))

    try:
        review_path = Path(args.review_file) if args.review_file else default_review_path(args.kb_dir)
        if 'rules' not in initial_check:
            reason = initial_check.get('reason', '缺少证据规则')
            if args.review_template or args.rebind_reviews or args.review_file:
                parser.error(reason)
            print(f"安装检查未通过，跳过复核复用: {reason}", file=sys.stderr)
            reviews = []
        else:
            reviews = read_store(review_path, args.kb_dir, rebind=args.rebind_reviews) if args.review_file or review_path.exists() else []
        review_location_notice = f"复核记录: {review_path}" + ("" if review_path.exists() else "（缺失，先报告待复核工作量）")
    except (OSError, ValueError) as exc:
        parser.error(f"无法读取复核记录: {exc}")

    return initial_check, review_path, reviews, review_location_notice


def resolve_scope(parser, args, kb_dir, schema):
    lint_dirs = [] if args.lint_files else (args.lint_dirs or [schema["paths"]["wiki"], schema["paths"]["raw"]])
    index_relative = args.index_file or schema["paths"]["index"]
    try:
        lint_roots = [resolve_within(kb_dir, path) for path in lint_dirs]
        selected_files = [resolve_within(kb_dir, path) for path in args.lint_files or []]
        index_path = resolve_within(kb_dir, index_relative)
        report_pages = {resolve_within(kb_dir, path).relative_to(kb_dir).as_posix()
                        for path in args.report_page or []}
    except SchemaError as exc:
        parser.error(str(exc))
    system_root = kb_dir / ".llm-wiki"
    if any(p.is_relative_to(system_root) for p in [*lint_roots, *selected_files]):
        parser.error("系统目录不属于内容 lint 范围")
    index_relative = index_path.relative_to(kb_dir).as_posix()
    if not index_path.is_file() or not index_relative.startswith(schema["paths"]["wiki"] + "/"):
        parser.error("index 必须是 wiki 内已存在的文件")
    if index_relative.startswith(schema["paths"]["logs"] + "/"):
        parser.error("历史日志不能用作 index")
    missing_lint_roots = [str(path) for path in lint_roots if not path.is_dir()]
    if missing_lint_roots:
        parser.error("lint 目录不存在: " + ", ".join(missing_lint_roots))
    assets_root = resolve_within(kb_dir, schema["paths"]["assets"])
    if any(path.is_relative_to(assets_root) for path in lint_roots):
        parser.error(f"lint 目录不能位于附件目录 {schema['paths']['assets']} 内")
    for path in selected_files:
        relative = path.relative_to(kb_dir).as_posix()
        if (not path.is_file() or path.suffix.casefold() != ".md"
                or is_asset_path(relative, schema)
                or not relative.startswith((schema["paths"]["wiki"] + "/", schema["paths"]["raw"] + "/"))):
            parser.error(f"lint 文件必须是 raw 或 wiki 内已存在的 Markdown 文件，附件除外: {relative}")

    return lint_roots, selected_files, assets_root, index_path, index_relative, report_pages


def output_paths(parser, args, kb_dir, target_index, review_path):
    report_path = Path(args.report_file).absolute() if args.report_file else None
    if report_path:
        report_target = report_path.resolve()
        if (report_path.is_symlink() or is_allowed_target(report_target, target_index)
                or report_target == kb_dir / "AGENTS.md"
                or report_target.is_relative_to(kb_dir / ".llm-wiki")):
            parser.error("报告路径必须位于 raw、wiki 之外，且不能覆盖 AGENTS.md 或符号链接")
    review_template = Path(args.review_template).absolute() if args.review_template else None
    if review_template:
        if (review_template.is_symlink() or review_template.resolve().is_relative_to(kb_dir)
                or review_template.exists()):
            parser.error("复核模板必须使用知识库之外的新文件，不能覆盖已有文件或符号链接")
        if report_path and review_template.resolve() == report_path.resolve():
            parser.error("报告与复核模板不能使用同一路径")
    if report_path and review_path.resolve() == report_path.resolve():
        parser.error("报告不能覆盖复核记录")
    return report_path, review_template


def collect_files(kb_dir, selected_files, index_path, lint_roots, assets_root, scan_errors):
    markdown_files = set(selected_files)
    if selected_files:
        markdown_files.add(index_path)
    for root in lint_roots:
        for path in walk_visible_files(root, scan_errors, kb_dir, excluded_roots=[assets_root]):
            if path.suffix.casefold() != ".md":
                continue
            resolved = path.resolve()
            try:
                resolved.relative_to(kb_dir)
            except ValueError:
                continue
            markdown_files.add(resolved)
    return sorted(markdown_files)


def scan_issues(kb_dir, markdown_files, scan_errors, document_errors):
    all_issues = []
    for relative, error in scan_errors.items():
        all_issues.append((relative, make_issue("🔴", f"扫描覆盖不完整: {error}",
                                              "恢复目录读取后重跑；本次不自动修复，也不判断孤儿页和索引统计")))
    selected_relatives = {path.relative_to(kb_dir).as_posix() for path in markdown_files}
    for relative, error in document_errors.items():
        if relative not in selected_relatives and relative not in scan_errors:
            all_issues.append((relative, make_issue("🟡", f"来源关系读取失败: {error}", "修复后重新检查来源版本与证据链")))
    return all_issues


def save_completed_reviews(parser, args, kb_dir, reviews, review_data):
    if not args.review_file:
        parser.error("保存须显式提供已完成复核的 --review-file，不能提交空模板")
    completed = [r for r in reviews if r["status"] != "pending"]
    validated = {r["id"] for r in review_data["records"] if r["status"] != "pending"}
    if not validated or (not args.rebind_reviews and any(r["id"] not in validated for r in completed)):
        parser.error("记录未找到、已失效或未完成复核，未保存；先检查原因与工作量")
    try:
        print(f"已合并复核记录: {save_store(kb_dir, review_data['records'], [], rebind=args.rebind_reviews)}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


def render_report(args, schema, all_issues, file_count, write_enabled, repair_enabled, report_pages, stale_reviews):
    result = build_report(all_issues, file_count, write_enabled, args.dry_run,
                          fix_requested=repair_enabled, details=args.details and not (report_pages or args.report_category),
                          page_limit=schema["limits"]["max_query_read_pages"])
    report = result.text
    if report_pages or args.report_category:
        selected_issues = [(path, finding) for path, finding in all_issues
                           if (not report_pages or path in report_pages)
                           and (not args.report_category or finding.get('category', 'other') == args.report_category)]
        report += '\n以下为筛选详情，统计仅针对所显示条目；完整扫描统计和退出码以上方为准。\n\n'
        report += build_report(selected_issues, file_count, write_enabled, args.dry_run,
                               fix_requested=repair_enabled).text
    review_notice = ''
    if stale_reviews:
        review_notice = f"\n复核记录提示：{stale_reviews} 条已复核记录未复用（内容、来源、规则、证据片段或本次范围不匹配），当前候选仍待复核。\n"
        report += review_notice

    return result, report, review_notice


def main():
    parser, args = parse_args()
    initial_check, review_path, reviews, review_location_notice = load_review_input(parser, args)
    try:
        schema = load_schema()
    except SchemaError as exc:
        parser.error(str(exc))
    kb_dir = Path(args.kb_dir).resolve()
    if not kb_dir.exists():
        parser.error(f"知识库目录不存在: {kb_dir}")

    missing = validate_structure(kb_dir, schema)
    if missing:
        parser.error("知识库结构不完整: " + ", ".join(missing))

    lint_roots, selected_files, assets_root, index_path, index_relative, report_pages = resolve_scope(
        parser, args, kb_dir, schema)
    fix_requested = args.fix
    write_enabled = fix_requested and not args.dry_run
    if fix_requested:
        try:
            prepare_log(kb_dir, schema)
        except (SchemaError, TemplateError, OSError) as exc:
            parser.error(str(exc))
    try:
        target_index = build_target_index(kb_dir, schema)
    except SchemaError as exc:
        parser.error(str(exc))
    scan_errors = target_index["scan_errors"]
    report_path, review_template = output_paths(parser, args, kb_dir, target_index, review_path)
    markdown_files = collect_files(kb_dir, selected_files, index_path, lint_roots, assets_root, scan_errors)
    snapshot = load_snapshot(kb_dir, schema, target_index)
    if scan_errors:
        write_enabled = False
    all_issues = scan_issues(kb_dir, markdown_files, scan_errors, snapshot.errors)
    repair_enabled = fix_requested and not scan_errors
    plan, all_issues = plan_repairs(kb_dir, schema, markdown_files, target_index, snapshot,
                                    index_relative, repair_enabled, args.strict_sources, all_issues)

    if 'rules' in initial_check:
        review_data, stale_reviews = annotate_reviews(all_issues, snapshot, reviews, initial_check['rules'])
    else:
        review_data, stale_reviews = {'records': []}, 0
    if stale_reviews:
        from migrate_review_fingerprints import whole_file_record
        if any(whole_file_record(r, snapshot.originals) for r in reviews):
            print(f"检测到旧整文件复核指纹，核对快照后运行 migrate_review_fingerprints.py '{kb_dir}' '{review_path}'", file=sys.stderr)
    if write_enabled:
        try:
            guard(kb_dir, write=True, paths=plan.replacements, repair=args.upgrade_repair, notify=False)
        except SchemaError as exc:
            parser.error(str(exc))
    if args.save_reviews:
        save_completed_reviews(parser, args, kb_dir, reviews, review_data)
    result, report, review_notice = render_report(args, schema, all_issues, len(markdown_files),
                                                write_enabled, repair_enabled, report_pages, stale_reviews)
    if write_enabled:
        written = []
        try:
            plan.apply(kb_dir, written, upgrade_repair=args.upgrade_repair)
            if snapshot.version == '0.3':
                from wiki_local_sources import preserve_repaired_grants
                preserve_repaired_grants(kb_dir, plan)
            create_or_append_log(kb_dir, schema, len(markdown_files), len(all_issues), result.fixed_count, result.severity_counts)
        except (OSError, SchemaError, TemplateError) as exc:
            print(f"lint 事务未完成: {exc}；已写入: {', '.join(written) or '无'}；请检查日志并恢复后重跑", file=sys.stderr)
            return 2

    print(review_location_notice)
    if review_template:
        try:
            review_template.parent.mkdir(parents=True, exist_ok=True)
            with review_template.open('x', encoding='utf-8') as stream:
                stream.write(json.dumps(review_data, ensure_ascii=False, indent=2) + '\n')
        except OSError as exc:
            print(f"复核模板写入失败: {exc}", file=sys.stderr)
            return 2
    if report_path:
        try:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            complete_report = build_report(all_issues, len(markdown_files), write_enabled, args.dry_run,
                                           fix_requested=repair_enabled).text + review_notice
            atomic_write_text(report_path, complete_report.rstrip() + "\n")
        except OSError as exc:
            print(f"报告写入失败: {exc}" + ("；修复及日志已完成" if write_enabled else ""), file=sys.stderr)
            return 2
        print(f"Lint complete. Report saved to {report_path}")
    print(report)
    if scan_errors:
        print("目录扫描未完成，覆盖不完整；未执行自动修复或追加修复日志，请恢复目录读取后重跑", file=sys.stderr)
        return 2
    levels = {"error": {"🔴"}, "warning": {"🔴", "🟡"}, "any": {"🔴", "🟡", "🔵"}}
    if args.fail_on and bool(result.unresolved_levels & levels[args.fail_on]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
