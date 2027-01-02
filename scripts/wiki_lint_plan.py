"""Plan lint repairs against one snapshot without writing files or approving reviews."""
from collections import defaultdict
from dataclasses import dataclass

from markdown_links import mask_non_prose
from synthesis_wiki import review_fingerprint, validate_synthesis
from wiki_config import index_section_for, is_knowledge_page
from wiki_grants import PREFIX
from wiki_io import WritePlan
from wiki_lint_checks import (check_and_fix_frontmatter, check_conflicts, check_freshness,
                              check_raw_snapshot, check_source_file_integrity, heuristic_checks, make_issue)
from wiki_lint_links import add_index_entries, check_index_consistency, check_sources, scan_links
from wiki_provenance import check_provenance
from wiki_sources import latest_sources, source_identity


@dataclass
class CheckedPage:
    content: str
    parsed: tuple
    metadata: dict
    targets: set
    issues: list
    writable: bool


def check_page(relative, original, snapshot, schema, target_index, latest, repair_enabled, strict_sources):
    kb_dir = snapshot.base
    parsed = snapshot.parse(original, relative)
    original_error = parsed[3]
    is_log = relative.startswith(schema["paths"]["logs"] + "/")
    current_raw = latest.get(source_identity(parsed[1], kb_dir))
    conflicted = relative in snapshot.conflicted_paths
    is_raw = relative in snapshot.documents and relative.startswith(schema["paths"]["raw"] + "/")
    historical_raw = conflicted or (is_raw and current_raw is not None and current_raw != relative)
    page_writable = repair_enabled and not is_log and not historical_raw and original_error in ("", "缺少 YAML frontmatter")
    content, frontmatter_issues, metadata, body = check_and_fix_frontmatter(
        kb_dir / relative,
        original,
        kb_dir,
        schema,
        apply_fixes=page_writable,
        parsed=parsed,
    )
    if content != original:
        proposed = snapshot.parse(content, relative)
        _, proposed_metadata, _, proposed_error = proposed
        if proposed_error or proposed_metadata != metadata:
            # Anchors/aliases can connect a repaired field to unknown fields.
            content = original
            _, metadata, body, _ = parsed
            for issue in frontmatter_issues:
                issue["is_auto"] = False
            frontmatter_issues.append(make_issue("🔴", "修复会破坏 YAML 引用或改变其他字段", "保留原文，请人工修复", line=1))
        else:
            parsed = proposed
    before_links = content
    # Historical captures retain structural and byte-integrity checks, but
    # their original prose is not subject to current content requirements.
    if historical_raw:
        link_issues, resolved_targets = [], set()
    else:
        content, link_issues, resolved_targets = scan_links(relative, content, target_index, schema, apply_fixes=page_writable)
    if content != before_links and target_index.get('okf_version') == '0.3':
        sources = metadata.get('sources', [])
        if isinstance(sources, dict):
            sources = [sources]
        if any(isinstance(item, dict) and str(item.get('resource', '')).startswith(PREFIX)
               for item in (sources if isinstance(sources, list) else [])):
            link_issues.append(make_issue('🔴', '正文链接修复将使本地来源授权过期',
                '核实修复 diff 后运行 bind_source.py KB --list，再逐源执行 bind_source.py KB PAGE RAW --renew；不会自动续权', line=1))
    if content != before_links:
        parsed = snapshot.parse(content, relative)
        if not parsed[3]:
            metadata = {**parsed[1], **metadata}
    if not parsed[3]:
        body = parsed[2]
    issues = frontmatter_issues + link_issues
    if repair_enabled and not page_writable:
        for issue in issues:
            issue["is_auto"] = False
    issues += check_source_file_integrity(relative, metadata, kb_dir, schema, latest, strict_sources)
    issues += check_raw_snapshot(relative, metadata, body, kb_dir, schema)
    if not historical_raw:
        issues += check_sources(relative, metadata, target_index)
        issues += heuristic_checks(relative, body, metadata, schema)
    if relative.startswith(schema["paths"]["summaries"] + "/"):
        state_errors = validate_synthesis(metadata)
        issues.extend(make_issue("🔴", error, "按 synthesis-policy.md 修正提炼记录，不自动判断知识价值", line=1)
                      for error in state_errors)
        state = metadata.get("synthesis")
        if (isinstance(state, dict) and not state_errors
                and state["reviewed_sha256"] != review_fingerprint({"metadata": metadata, "body": body})):
            issues.append(make_issue("🟡", "摘要提炼记录与当前内容不一致", "重新检查相关主题后记录工具返回的指纹", line=1))
    conflict_issues = check_conflicts(mask_non_prose(body)) if is_knowledge_page(relative, schema) else []
    body_offset = content.count("\n", 0, len(content) - len(body))
    for issue in conflict_issues:
        if issue["line"]:
            issue["line"] += body_offset
    issues += conflict_issues
    issues += check_freshness(relative, metadata, schema)
    if conflicted:
        issues.insert(0, make_issue("🟡", "同一来源存在版本冲突",
                                    "核对同步副本，保留原始快照，不自动选择最新版本"))
    return CheckedPage(content, parsed, metadata, resolved_targets, issues, page_writable)


def check_navigation(pages, selected, snapshot, schema, target_index, index_relative,
                     repair_enabled, planned_writes, all_issues):
    metadata_by_path = {path: page.metadata for path, page in pages.items()}
    index_content = pages[index_relative].content if index_relative in pages else None
    outbound_by_source = {path: page.targets for path, page in pages.items()}
    eligible_pages = {path for path in pages if index_section_for(path, schema)}
    # Scope limits checks and edits, not the graph used to establish backlinks.
    global_pages = {path for path in target_index["by_relative"] if index_section_for(path, schema) and path.endswith(".md")}
    graph_complete = not target_index["scan_errors"]
    for relative in sorted((global_pages | {index_relative}) - pages.keys()):
        try:
            content = snapshot.read(relative)
            _, _, targets = scan_links(relative, content, target_index, schema)
            outbound_by_source[relative] = targets
            if relative == index_relative:
                index_content = content
        except (OSError, UnicodeDecodeError) as exc:
            graph_complete = False
            all_issues.append((relative, make_issue("🔴", f"全库关系读取失败: {exc}", "修复后重跑；本次不判断孤儿页")))
    inbound = defaultdict(set)
    for source, targets in outbound_by_source.items():
        if source not in global_pages:
            continue
        for target in targets:
            if target in eligible_pages and target != source:
                inbound[target].add(source)
    for page in sorted(eligible_pages):
        if graph_complete and not inbound[page]:
            all_issues.append((page, make_issue("🔵", "孤儿页面，没有其他内容页指向此页", "有实际语义关系时补充入链；独立摘要可保留，不为消除提示强建概念页")))

    indexed_pages = outbound_by_source.get(index_relative, set())
    missing_index_pages = sorted(eligible_pages - indexed_pages)
    if index_content is not None and missing_index_pages:
        new_index_content, index_issues = add_index_entries(index_content, missing_index_pages, metadata_by_path, schema)
        all_issues.extend((index_relative, issue) for issue in index_issues)
        index_parsed = pages[index_relative].parsed if index_relative in pages else snapshot.parse(index_content)
        index_error = "" if index_parsed[3] == "缺少 YAML frontmatter" else index_parsed[3]
        if index_error:
            for issue in index_issues:
                issue["is_auto"] = False
            if index_relative not in selected:
                all_issues.append((index_relative, make_issue("🔴", index_error, "保留 index 原文，请人工修复", line=1)))
        if repair_enabled and not index_error and new_index_content != index_content:
            planned_writes[index_relative] = new_index_content

    if index_content is not None and graph_complete:
        checked_index = planned_writes.get(index_relative, index_content)
        all_issues.extend((index_relative, issue) for issue in
                          check_index_consistency(checked_index, global_pages, target_index, schema, index_relative))


def plan_repairs(kb_dir, schema, markdown_files, target_index, snapshot, index_relative, repair_enabled, strict_sources, all_issues):
    schema = {**schema, "_okf_version": target_index.get("okf_version", "0.2")}
    documents = snapshot.documents
    raw_documents = {path: document for path, document in documents.items()
                     if path.startswith(schema["paths"]["raw"] + "/")}
    latest = latest_sources(raw_documents, kb_dir)
    ambiguous = {key for key, path in latest.items() if path is None}
    snapshot.conflicted_paths = {path for path, doc in raw_documents.items()
                                 if ambiguous and source_identity(doc["metadata"], kb_dir) in ambiguous}
    pages = {}
    planned_writes = {}
    selected = {path.relative_to(kb_dir).as_posix() for path in markdown_files}
    for filepath in markdown_files:
        relative = filepath.relative_to(kb_dir).as_posix()
        try:
            original = snapshot.read(relative)
        except (OSError, UnicodeDecodeError) as exc:
            all_issues.append((relative, make_issue("🔴", f"Markdown 文件无法读取: {exc}", "修复编码或文件权限")))
            continue
        page = check_page(relative, original, snapshot, schema, target_index, latest, repair_enabled, strict_sources)
        pages[relative] = page
        snapshot.text[relative] = page.content
        all_issues.extend((relative, issue) for issue in page.issues)
        if page.writable and page.content != original:
            planned_writes[relative] = page.content

    content = {path: page.content for path, page in pages.items()}
    parsed = {path: page.parsed for path, page in pages.items()}
    all_issues.extend(check_provenance(kb_dir, schema, target_index, documents, content, parsed))
    check_navigation(pages, selected, snapshot, schema, target_index, index_relative, repair_enabled, planned_writes, all_issues)
    return WritePlan(planned_writes, snapshot.originals), all_issues
