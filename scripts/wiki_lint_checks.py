"""Per-page metadata, raw integrity, freshness and content diagnostics."""
import datetime
import hashlib
import json
import re
from pathlib import Path

import yaml

from okf_metadata import CoreLoader, bundle_version
from wiki_config import infer_document_type, is_knowledge_page
from wiki_html import is_html, snapshot_source
from wiki_metadata import FRONTMATTER_RE, body_sha256, parse_datetime, split_frontmatter
from wiki_sources import source_identity


def make_issue(level, problem, action="", line=None, is_auto=False):
    return {
        "level": level,
        "line": line,
        "problem": problem,
        "action": action,
        "is_auto": is_auto,
    }


def yaml_scalar(value):
    dumped = yaml.safe_dump(
        value,
        allow_unicode=True,
        default_flow_style=True,
        sort_keys=False,
    ).strip()
    if dumped.endswith("\n..."):
        dumped = dumped[:-4]
    if isinstance(value, str):
        if yaml.compose(dumped, Loader=CoreLoader).tag != 'tag:yaml.org,2002:str':
            return json.dumps(value, ensure_ascii=False)
    return dumped


def set_frontmatter_value(frontmatter, key, value):
    """Replace only a safely identifiable value. None means manual repair."""
    scalar = yaml_scalar(value)
    node = yaml.compose(frontmatter)
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            if key_node.value == key:
                start, end = value_node.start_mark.index, value_node.end_mark.index
                old = frontmatter[start:end]
                # PyYAML resolves aliases to the defining node. Compound values
                # can also contain comments or anchors that have no Python value.
                if start < key_node.end_mark.index or old.startswith(("&", "*", "!")):
                    return None
                if isinstance(value_node, yaml.ScalarNode):
                    if value_node.style in ("|", ">") and "#" in old.splitlines()[0]:
                        return None
                elif not value_node.flow_style or any(c in old for c in "#&*!"):
                    return None
                if node.flow_style:
                    scalar = json.dumps(value, ensure_ascii=False)
                if not old:
                    if frontmatter[start - 1:start] == ":":
                        scalar = " " + scalar
                    elif node.flow_style and start == key_node.end_mark.index:
                        scalar = ": " + scalar
                    else:
                        return None
                trailing = re.search(r"(?:\r?\n[ \t]*)+\Z", old)
                return frontmatter[:start] + scalar + (trailing[0] if trailing else "") + frontmatter[end:]
        if node.flow_style:
            return None
    if frontmatter and not frontmatter.endswith("\n"):
        frontmatter += "\r\n" if "\r\n" in frontmatter else "\n"
    return frontmatter + f"{key}: {scalar}"


def h1_title(body, filepath):
    match = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return Path(filepath).stem


def check_and_fix_frontmatter(filepath, content, kb_dir, schema, apply_fixes=False, *, parsed=None):
    relative_path = Path(filepath).resolve().relative_to(Path(kb_dir).resolve()).as_posix()
    if parsed is None:
        version = bundle_version(kb_dir) if relative_path.startswith("wiki/") else "0.2"
        parsed = split_frontmatter(content, version)
    frontmatter, metadata, body, error = parsed
    # Repairs only replace top-level keys. Preserve the actual metadata for provenance.
    metadata = metadata.copy()
    issues = []

    def repair_field(key, value, level, problem):
        nonlocal frontmatter, content
        proposed = set_frontmatter_value(frontmatter, key, value)
        if proposed is None:
            issues.append(make_issue(level, problem, "修复会破坏 YAML 引用或可能丢失注释，请人工补全", line=1))
            return
        if apply_fixes:
            start, end = FRONTMATTER_RE.match(content).span("frontmatter")
            content = content[:start] + proposed + content[end:]
        frontmatter = proposed
        metadata[key] = value
        issues.append(make_issue(level, problem, f"补全 {key} 为 {value}", line=1, is_auto=True))

    if relative_path == schema["paths"]["index"]:
        if error == "缺少 YAML frontmatter":
            return content, issues, metadata, body
        if error:
            issues.append(make_issue("🔴", error, "按 index 模板补充 okf_version", line=1))
            return content, issues, metadata, body
        version = metadata.get('okf_version', '0.2')
        if version not in ('0.2', '0.3'):
            issues.append(make_issue('🔴', '不支持的 okf_version', '保留原值，人工确认版本', line=1))
        return content, issues, metadata, body

    if error and error != "缺少 YAML frontmatter":
        issues.append(make_issue("🔴", error, "请先人工修复 YAML", line=1))
        return content, issues, metadata, body

    inferred_type = infer_document_type(relative_path, schema)
    if error and not frontmatter:
        if not inferred_type:
            issues.append(make_issue("🔴", error, "无法从目录推断 type，请人工补充", line=1))
            return content, issues, metadata, body
        metadata = {
            "type": inferred_type,
            "title": h1_title(body, filepath),
        }
        frontmatter = "\n".join(f"{key}: {yaml_scalar(value)}" for key, value in metadata.items())
        if apply_fixes:
            content = f"---\n{frontmatter}\n---\n{body}"
        issues.extend([
            make_issue("🔴", "Frontmatter 缺少 type", f"补全 type 为 {inferred_type}", line=1, is_auto=True),
            make_issue("🔵", "Frontmatter 缺少 title", f"补全 title 为 {metadata['title']}", line=1, is_auto=True),
        ])
    else:
        current_type = metadata.get("type")
        if not isinstance(current_type, str) or not current_type.strip():
            if inferred_type:
                repair_field("type", inferred_type, "🔴", "Frontmatter 缺少非空 type")
            else:
                issues.append(make_issue("🔴", "Frontmatter 缺少非空 type", "无法从目录推断，请人工补充", line=1))
        elif inferred_type and current_type != inferred_type:
            issues.append(make_issue(
                "🔴",
                f"Frontmatter type 与路径不一致: {current_type}",
                f"按 schema 应为 {inferred_type}，请确认页面职责后人工修正",
                line=1,
            ))

        if not isinstance(metadata.get("title"), str) or not metadata.get("title", "").strip():
            title = h1_title(body, filepath)
            repair_field("title", title, "🔵", "Frontmatter 缺少 title")

    is_raw = relative_path.startswith(f"{schema['paths']['raw']}/")
    is_log = relative_path.startswith(f"{schema['paths']['logs']}/")
    if is_raw and metadata.get("resource") and metadata.get("source_url") and metadata["resource"] != metadata["source_url"]:
        issues.append(make_issue(
            "🟡", "来源地址字段 resource 与 source_url 不一致",
            "按原始证据核对地址；resource 优先，source_url 仅作旧字段兼容，不自动覆盖或删除", line=1,
        ))
    if not is_raw and not is_log:
        if not metadata.get("description"):
            issues.append(make_issue("🔵", "Frontmatter 缺少推荐字段 description", "建议补充单句摘要", line=1))
        if "tags" not in metadata:
            issues.append(make_issue("🔵", "Frontmatter 缺少推荐字段 tags", "建议补充字符串数组", line=1))
        elif not isinstance(metadata.get("tags"), list) and not (isinstance(metadata.get("tags"), str) and schema.get("_okf_version") == "0.3"):
            issues.append(make_issue("🔵", "Frontmatter 的 tags 不是数组", "改为 YAML 字符串数组", line=1))

    return content, issues, metadata, body


def file_sha256(filepath):
    digest = hashlib.sha256()
    with open(filepath, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_source_file_integrity(relative_path, metadata, kb_dir, schema, latest=None, strict=False):
    raw_prefix = f"{schema['paths']['raw']}/"
    if not relative_path.startswith(raw_prefix):
        return []
    if latest is not None:
        current = latest.get(source_identity(metadata, kb_dir))
        if current and current != relative_path:
            return []
    source_path = metadata.get("source_file_path")
    expected_sha256 = metadata.get("source_file_sha256")
    if not source_path:
        return []

    if not isinstance(source_path, str):
        return [make_issue("🔴", "source_file_path 必须是字符串", "修正 frontmatter", line=1)]
    source_path = Path(source_path)
    if not source_path.is_absolute():
        source_path = Path(kb_dir) / source_path
    if not source_path.exists():
        return [make_issue("🔴" if strict else "🟡", f"原始文件不可访问: {source_path}",
                           "库内 raw 快照仍可核验；恢复来源路径后再检查外部更新")]
    if not expected_sha256:
        return []
    try:
        current_sha256 = file_sha256(source_path)
    except OSError as exc:
        return [make_issue("🔴" if strict else "🟡", f"原始文件无法读取: {source_path}", f"恢复来源读取后再检查外部更新（{exc}）")]
    if current_sha256 != expected_sha256:
        return [make_issue("🟡", f"与当前原始文件不一致: {source_path}", "需重新投喂该文件")]
    return []


def check_raw_snapshot(relative_path, metadata, body, kb_dir, schema):
    if not relative_path.startswith(schema["paths"]["raw"] + "/"):
        return []
    issues = []
    if metadata.get("body_sha256") and metadata["body_sha256"] != body_sha256(body):
        issues.append(make_issue("🔴", "raw 正文与保存时的指纹不一致", "核对历史或原始快照，不自动重写正文或更新指纹", line=1))
    if metadata.get("source_snapshot") or is_html(metadata):
        try:
            path, expected = snapshot_source(kb_dir, metadata, schema["paths"]["assets"])
            if expected and file_sha256(path) != expected:
                issues.append(make_issue("🔴", "原始响应快照指纹不一致", "核对保存的原始响应，不自动覆盖", line=1))
        except (OSError, ValueError, RuntimeError) as exc:
            issues.append(make_issue("🔴", f"原始响应快照不可用: {exc}", "恢复原始快照或重新摄入新版本", line=1))
    return issues


def line_number(content, offset):
    return content.count("\n", 0, offset) + 1


def check_conflicts(body):
    issues = []
    markers = list(re.finditer(r"^>\s*⚠️\s*注意：.*(?:观点冲突|事实冲突)", body, re.MULTILINE))
    for marker in markers:
        next_h2 = re.search(r"^##\s+", body[marker.end():], re.MULTILINE)
        end = marker.end() + next_h2.start() if next_h2 else len(body)
        block = body[marker.start():end]
        line = line_number(body, marker.start())
        required = ["### 观点 A", "### 观点 B", "### 当前处理"]
        missing = [heading for heading in required if heading not in block]
        if missing:
            issues.append(make_issue("🟡", "冲突记录结构不完整", f"缺少: {', '.join(missing)}", line=line))
        if block.count("- 来源：") < 2:
            issues.append(make_issue("🟡", "冲突双方缺少完整来源", "为观点 A 和观点 B 分别补充来源", line=line))
        status_match = re.search(r"^- 状态：\s*(.+)$", block, re.MULTILINE)
        if not status_match:
            issues.append(make_issue("🟡", "冲突记录缺少状态", "补充并存、已解决或延后", line=line))
        elif re.search(r"并存|待|open|unresolved", status_match.group(1), re.IGNORECASE):
            issues.append(make_issue("🟡", "存在尚未解决的冲突", "补充证据、人工裁决或设置复核时间", line=line))
            if not re.search(r"^- 复核时间：\s*(.+)$", block, re.MULTILINE):
                issues.append(make_issue("🔵", "未解决冲突缺少复核时间", "补充具体日期或明确标记为待定", line=line))

    if not markers:
        # A conflict between evidence is different from a topic mentioning wars,
        # software concurrency or conflicting interests. Never cross sentences.
        for sentence in re.finditer(r"[^\n。！？；;.!?，,（）()]+", body):
            text = sentence.group()
            explicit = re.search(
                r"存在(?:事实|观点|数据)冲突|(?:来源|资料|证据|记录|结论|观点|数据|说法).*(?:互相矛盾|相互矛盾|与.+冲突)"
                r"|\b(?:sources?|evidence|data|claims?|records?|conclusions?)\b.*(?:contradicts?|conflicts? with)", text, re.I)
            negated = re.search(
                r"(?:不|并非|没有|并无|尚未|避免|不会|不再|未发现)(?:存在|构成|发生|发现|出现|造成|互相|相互|数据|事实|观点|证据|明显|任何|实质性|\s)*(?:冲突|矛盾)"
                r"|\b(?:do not|does not|don't|doesn't|not)\s+(?:contradict|conflict)", text, re.I)
            if explicit and not negated:
                issues.append(make_issue("🟡", "发现未结构化的冲突候选", "使用冲突模板记录双方观点、来源和状态", line=line_number(body, sentence.start())))
                break
    return issues


def verification_dates(metadata):
    dates = []
    issues = []
    verified = metadata.get("verified", [])
    if isinstance(verified, dict):
        verified = [verified]
    if isinstance(verified, list):
        for item in verified:
            if isinstance(item, dict):
                value = item.get("at")
                parsed = parse_datetime(value)
                if parsed:
                    dates.append(parsed)
                elif value is not None:
                    issues.append(make_issue("🔵", "verified[].at 不是有效的 ISO 8601 时间", "修正 frontmatter", line=1))
            else:
                issues.append(make_issue("🔵", "verified 条目不是映射", "使用包含 by 和 at 的映射", line=1))
    else:
        issues.append(make_issue("🔵", "verified 不是数组或映射", "修正 frontmatter", line=1))
    for key in ("verified_at", "last_reviewed"):
        value = metadata.get(key)
        parsed = parse_datetime(value)
        if parsed:
            dates.append(parsed)
        elif value is not None:
            issues.append(make_issue("🔵", f"{key} 不是有效的 ISO 8601 时间", "修正 frontmatter", line=1))
    return dates, issues


def check_freshness(relative_path, metadata, schema, now=None):
    if schema.get('_okf_version') == '0.3' and is_knowledge_page(relative_path, schema):
        from okf_semantics import signals
        state = signals(metadata, now)
        issues = [make_issue('🔵', error, '核对生命周期元数据，保留历史事件', line=1) for error in state['errors']]
        if state['status'] not in ('draft', 'stable', 'deprecated'):
            issues.append(make_issue('🟡', '未知 status 不进入当前知识', '核对状态并保留历史检索', line=1))
        if state['fresh'] is False and state['status'] != 'deprecated':
            issues.append(make_issue('🟡', '页面过期或 stale_after 无效', '重新核验来源与生命周期', line=1))
        return issues
    if not is_knowledge_page(relative_path, schema):
        return []
    if str(metadata.get("status", "stable")).casefold() == "deprecated":
        return []

    issues = []
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stale_after = metadata.get("stale_after")
    if stale_after:
        stale_at = parse_datetime(stale_after)
        if not stale_at:
            issues.append(make_issue("🔵", "stale_after 不是有效的 ISO 8601 时间", "修正 frontmatter", line=1))
        elif now >= stale_at:
            issues.append(make_issue("🟡", f"页面已超过 stale_after: {stale_at.isoformat()}", "重新核验来源并更新生命周期字段", line=1))
        return issues

    dates, date_issues = verification_dates(metadata)
    issues.extend(date_issues)
    if not dates:
        generated = metadata.get("generated")
        if isinstance(generated, dict):
            value = generated.get("at")
            generated_at = parse_datetime(value)
            if generated_at:
                dates.append(generated_at)
            elif value is not None:
                issues.append(make_issue("🔵", "generated.at 不是有效的 ISO 8601 时间", "修正 frontmatter", line=1))
        elif generated is not None:
            issues.append(make_issue("🔵", "generated 不是映射", "修正 frontmatter", line=1))
        timestamp_value = metadata.get("timestamp")
        timestamp = parse_datetime(timestamp_value)
        if timestamp:
            dates.append(timestamp)
        elif timestamp_value is not None:
            issues.append(make_issue("🔵", "timestamp 不是有效的 ISO 8601 时间", "修正 frontmatter", line=1))

    if dates:
        latest = max(dates)
        review_days = schema["limits"]["review_after_days"]
        if now - latest > datetime.timedelta(days=review_days):
            issues.append(make_issue("🔵", f"页面已超过 {review_days} 天未核验", "核对来源后补充 verified、verified_at 或 stale_after", line=1))
    return issues


def heuristic_checks(relative_path, body, metadata, schema):
    issues = []
    document_type = metadata.get("type")
    limits = schema["limits"]

    if relative_path.startswith(f"{schema['paths']['logs']}/"):
        if len(body.encode("utf-8")) > limits["max_log_bytes"]:
            issues.append(make_issue("🔵", "日志超过体积阈值", "分批读取该日志，后续记录按月追加；换月不消除历史超限，不移动或截断旧记录"))
        return issues

    if is_knowledge_page(relative_path, schema) and not body.strip():
        issues.append(make_issue("🟡", "页面正文为空", "补充实际知识内容，完整的短定义无需扩写"))

    if is_knowledge_page(relative_path, schema):
        line_count = len(body.splitlines())
        byte_count = len(body.encode("utf-8"))
        h2_count = len(re.findall(r"^##\s+", body, re.MULTILINE))
        if line_count > limits["max_page_lines"] or byte_count > limits["max_page_bytes"]:
            issues.append(make_issue("🔵", "页面超过体积阈值", "建议拆分为主页面和子页面"))
        if h2_count > limits["max_page_h2"]:
            issues.append(make_issue("🔵", "页面二级标题数量超过阈值", "建议按子主题拆分"))

    for section in schema["required_sections"].get(document_type if isinstance(document_type, str) else "", []):
        if not re.search(rf"^##\s+{re.escape(section)}\s*$", body, re.MULTILINE):
            issues.append(make_issue("🟡", f"缺少关键小节: {section}", "按对应页面模板补充"))
    return issues
