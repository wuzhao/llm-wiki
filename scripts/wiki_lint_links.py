"""Navigation, source-link checks and deterministic index repairs."""
import os
import re
import urllib.parse
from collections import defaultdict
from pathlib import Path

from markdown_links import mask_non_prose, standard_link_occurrences, unescape_target, wikilink_spans
from wiki_config import index_section_for
from wiki_links import fragment_exists, resolve_standard_link, resolve_wikilink
from wiki_lint_checks import line_number, make_issue


def format_wikilink_target(source_relative, target_relative, original_target, schema):
    wiki_prefix = f"{schema['paths']['wiki']}/"
    if source_relative.startswith(wiki_prefix) and target_relative.startswith(wiki_prefix):
        result = target_relative[len(wiki_prefix):]
    else:
        result = target_relative
    original_base, separator, fragment = original_target.partition("#")
    if not Path(original_base).suffix and result.endswith(".md"):
        result = result[:-3]
    if separator:
        result += f"#{fragment}"
    return result


def format_standard_target(source_relative, target_relative, fragment):
    source_parent = Path(source_relative).parent
    relative = os.path.relpath(target_relative, source_parent.as_posix() or ".").replace("\\", "/")
    encoded = urllib.parse.quote(relative, safe="/._-")
    if fragment:
        encoded += "#" + urllib.parse.quote(fragment, safe="-_^\u4e00-\u9fff")
    return encoded


def parsed_navigation(content, target_index):
    """Reuse exact-text syntax parsing within this inventory, including index."""
    cache = target_index.setdefault('navigation_cache', {})
    if content not in cache:
        prose = mask_non_prose(content)
        spans = [(position, start, end, False) for position, start, end in standard_link_occurrences(prose)]
        spans += [(start, start, end, True) for start, end in wikilink_spans(prose)]
        cache[content] = (prose, sorted(set(spans)))
    return cache[content]


def footnote_definition_lines(prose):
    """Protect indented and lazy continuation lines; blank lines can separate parts."""
    protected = set()
    active, blank = False, False
    for number, text in enumerate(prose.splitlines(), 1):
        if re.match(r'^[ \t]*\[\^[^]\n]+\]:', text):
            active, blank = True, False
        elif active:
            if not text.strip():
                blank = True
            elif text[:1].isspace() or not blank:
                blank = False
            else:
                active = False
        if active:
            protected.add(number)
    return protected


def scan_links(source_relative, content, target_index, schema, apply_fixes=False):
    raw_readonly = source_relative.startswith(schema["paths"]["raw"] + "/")
    apply_fixes = apply_fixes and not raw_readonly
    issues = []
    resolved_targets = set()
    replacements = []
    prose, spans = parsed_navigation(content, target_index)
    protected = footnote_definition_lines(prose) if target_index.get('okf_version') == '0.3' else set()
    for start, end, is_wiki in sorted({(start, end, is_wiki) for _, start, end, is_wiki in spans}):
        target_text = content[start:end]
        result = (resolve_wikilink(source_relative, target_text, target_index, schema)
                  if is_wiki else resolve_standard_link(source_relative, target_text, target_index))
        if result.get("external"):
            continue
        relative = result.get("relative")
        line = line_number(content, start)
        label = "Wikilink" if is_wiki else "链接"
        fragment = result.get("fragment", "")
        if relative:
            resolved_targets.add(relative)
            if not fragment_exists(relative, fragment, target_index):
                issues.append(make_issue("🔴", f"{label} 锚点不存在: {target_text}", "修正或移除锚点", line=line))
            continue

        candidates = result.get("candidates", [])
        if target_index.get('okf_version') == '0.3':
            line_start = content.rfind('\n', 0, start) + 1
            if line in protected or re.match(r'\s*\[[^]]+\]:', content[line_start:start]):
                result['safe_repair'] = False
        if len(candidates) == 1 and target_index.get("scan_errors"):
            issues.append(make_issue("🔴", f"{label} 候选范围不完整: {target_text}",
                                     f"目录扫描失败，不能判定唯一目标；已见候选: {candidates[0]}", line=line))
        elif len(candidates) == 1:
            if not fragment_exists(candidates[0], fragment, target_index):
                issues.append(make_issue("🔴", f"{label} 候选目标缺少锚点: {target_text}", "确认路径与锚点后人工修正", line=line))
                continue
            new_target = (format_wikilink_target(source_relative, candidates[0], target_text, schema)
                          if is_wiki else format_standard_target(source_relative, candidates[0], fragment))
            # Preserve query strings, angle brackets, titles, labels and aliases.
            if not is_wiki:
                query = urllib.parse.urlsplit(unescape_target(target_text)).query
                if query:
                    path_part, sep, anchor = new_target.partition("#")
                    new_target = path_part + "?" + query + (sep + anchor if sep else "")
            problem = f"发现失效 Wikilink: [[{target_text}]]" if is_wiki else f"发现死链: {target_text}"
            suggestion = f"[[{new_target}]]" if is_wiki else new_target
            issues.append(make_issue("🔴", problem, f"修正为 {suggestion}", line=line, is_auto=result.get("safe_repair", True)))
            if apply_fixes and result.get("safe_repair", True):
                replacements.append((start, end, new_target))
                resolved_targets.add(candidates[0])
        elif len(candidates) > 1:
            problem = f"Wikilink 存在多个同名候选: {target_text}" if is_wiki else f"死链存在多个同名候选: {target_text}"
            issues.append(make_issue("🔴", problem, f"候选: {', '.join(candidates)}", line=line))
        else:
            problem = f"发现失效 Wikilink: [[{target_text}]]" if is_wiki else f"发现死链: {target_text}"
            issues.append(make_issue("🔴", problem, "请确认目标路径", line=line))
    for start, end, replacement in sorted(replacements, reverse=True):
        content = content[:start] + replacement + content[end:]
    if raw_readonly:
        for issue in issues:
            issue["is_auto"] = False
            issue["action"] = "raw 正文只读；请核对原始来源与链接基准，需要更新素材时重新摄入"
    return content, issues, resolved_targets


def check_sources(relative_path, metadata, target_index):
    """Sources provide provenance; they are not counted as knowledge backlinks."""
    issues = []
    sources = metadata.get("sources", [])
    if isinstance(sources, dict):
        sources = [sources]
    if not isinstance(sources, list):
        return [make_issue("🔴", "sources 必须是数组", "修正 frontmatter", line=1)]
    for source in sources:
        resource = source.get("resource") if isinstance(source, dict) else None
        if not isinstance(resource, str) or not resource.strip():
            issues.append(make_issue("🔴", "sources 条目缺少有效 resource", "补充来源路径或 URI", line=1))
            continue
        result = target_index['local_sources'].resolve(relative_path, resource)
        if result is None:
            result = resolve_standard_link(relative_path, resource, target_index)
        if result.get('grant_error'):
            issues.append(make_issue("🔴", f"{result['grant_error']}: {resource}",
                                     "运行 bind_source.py 查看 --list，核实来源后逐项关联或 --renew", line=1))
            continue
        if result.get("external"):
            continue
        target = result.get("relative")
        if not target:
            issues.append(make_issue("🔴", f"来源文件不存在或越界: {resource}", "核对 sources[].resource", line=1))
        elif not fragment_exists(target, result.get("fragment", ""), target_index):
            issues.append(make_issue("🔴", f"来源锚点不存在: {resource}", "核对来源锚点", line=1))
    return issues


def add_index_entries(content, missing_pages, metadata_by_path, schema):
    issues = []
    grouped = defaultdict(list)
    wiki_prefix = f"{schema['paths']['wiki']}/"
    for relative_path in missing_pages:
        section = index_section_for(relative_path, schema)
        metadata = metadata_by_path.get(relative_path, {})
        title = metadata.get("title") or Path(relative_path).stem
        description = metadata.get("description") or "待补充摘要"
        target = relative_path[len(wiki_prefix):] if relative_path.startswith(wiki_prefix) else relative_path
        if schema.get('_okf_version') == '0.3':
            link = f"[{title}](/{urllib.parse.quote(target, safe='/')})"
        else:
            link = f"[[{target}|{title}]]"
        grouped[section].append(f"- {link}：{description}")
        issues.append(make_issue("🔴", f"index 缺少条目: {relative_path}", f"补充到 {section}", is_auto=True))

    for section, entries in grouped.items():
        heading = f"## {section}"
        block = "\n".join(sorted(entries))
        match = re.search(rf"^{re.escape(heading)}\s*$", content, re.MULTILINE)
        if match:
            content = content[:match.end()] + "\n\n" + block + content[match.end():]
        else:
            content = content.rstrip() + f"\n\n{heading}\n\n{block}\n"
    return content, issues


def check_index_consistency(content, pages, target_index, schema, source_relative=None):
    """Report duplicate entries, wrong sections, and stale optional counters."""
    issues = []
    source_relative = source_relative or schema["paths"]["index"]
    prose, spans = parsed_navigation(content, target_index)
    headings = list(re.finditer(r"^##\s+(.+?)\s*$", prose, re.M))
    sections = set(schema["index_sections"].values())
    seen = set()
    for position, start, end, is_wiki in spans:
        target = content[start:end]
        result = (resolve_wikilink(source_relative, target, target_index, schema)
                  if is_wiki else resolve_standard_link(source_relative, target, target_index))
        path = result.get("relative")
        if path not in pages:
            continue
        line = line_number(content, position)
        if path in seen:
            issues.append(make_issue("🟡", f"index 重复条目: {path}", "核对重复导航的意图，保留必要条目", line=line))
        seen.add(path)
        current = next((heading[1] for heading in reversed(headings) if heading.start() < position), None)
        expected = index_section_for(path, schema)
        if current in sections and current != expected:
            issues.append(make_issue("🟡", f"index 条目分区不一致: {path} 位于 {current}，应为 {expected}",
                                     "移动条目并保留已有说明，不自动重排索引", line=line))
    counts = defaultdict(int)
    for path in pages:
        counts[index_section_for(path, schema)] += 1
    # The shipped index uses shortened labels for these two section names.
    aliases = {"素材": "素材来源", "聚合": "主题聚合"}
    for line, text in enumerate(prose.splitlines(), 1):
        if not text.lstrip().startswith(">"):
            continue
        for match in re.finditer(r"(?:^|[>·|])[ \t]*([^:：·|]+)[：:][ \t]*(\d+)\b", text):
            label = match[1].strip()
            section = aliases.get(label, label)
            if section in sections and int(match[2]) != counts[section]:
                issues.append(make_issue("🟡", f"index 统计不一致: {label} 为 {match[2]}，实际为 {counts[section]}",
                                         "按实际内容页更新统计，重复链接只计一个页面", line=line))
    return issues
