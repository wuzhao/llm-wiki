"""Read-only source graphs, dependency drift, and literal evidence candidates."""
import re
from collections import defaultdict, deque

from markdown_links import (blank, escaped, mask_link_metadata, mask_non_prose,
                            standard_link_occurrences, wikilink_spans)
from wiki_links import fragment_exists, resolve_standard_link, resolve_wikilink
from wiki_metadata import body_sha256, parse_datetime
from wiki_fragments import fragment_changes
from wiki_evidence import EvidenceDocument, EvidenceIndex, claim_literals, claim_text, missing_literals, quoted_literals
from wiki_sources import document_content_hash, latest_sources, load_documents, source_identity


def issue(level, problem, action, line=1, body_line=False, **details):
    return {"level": level, "problem": problem, "action": action, "line": line, "is_auto": False, "_body_line": body_line, **details}


NAVIGATION_LABELS = {"来源", "参考资料", "相关页面", "关联阅读", "相关阅读", "关联知识", "相关知识", "相关概念", "相关导航", "子主题导航"}
PROCESSED_CLAIM = re.compile(
    r"校准|校正|更正|修正|派生值|(?:自行|本页|本摘要|编者)(?:计算|估算|推算|推导)"
    r"|(?:计算|估算|推算|推导)(?:得到|得出|结果)|[=＝]")


def requires_inline_citation(text):
    """Explicit quotes and processing markers cannot inherit page-level attribution."""
    return bool(quoted_literals(claim_text(text)) or PROCESSED_CLAIM.search(text))


def mask_claim_markup(text):
    navigation, offset, navigation_level = set(), 0, None
    for line in text.splitlines(keepends=True):
        heading = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", line.rstrip("\n"))
        if heading:
            if navigation_level is not None and len(heading[1]) <= navigation_level:
                navigation_level = None
            if heading[2] in NAVIGATION_LABELS:
                navigation_level = len(heading[1])
        prefix = re.match(r"^\s*(?:[-*+]\s+)?([^：:\n]+)[：:]", line)
        if navigation_level is not None or (prefix and prefix[1] in NAVIGATION_LABELS):
            navigation.add(offset)
        offset += len(line)
    return mask_link_metadata(text, lambda at: text.rfind("\n", 0, at) + 1 in navigation)


def prose_blocks(prose, base=0):
    """A citation cannot cross a paragraph, heading, list item or table row."""
    start, offset = None, 0
    for line in prose.splitlines(keepends=True):
        boundary = re.match(r"^[ \t]*(?:#{1,6}[ \t]+|[-+*][ \t]+|\d+[.)][ \t]+|\|)", line)
        if start is not None and (not line.strip() or boundary):
            yield base + start, prose[start:offset]
            start = None
        if line.strip() and start is None:
            start = offset
        offset += len(line)
        # Table rows and headings never lend their trailing citations to prose.
        if start is not None and re.match(r"^[ \t]*(?:\||#{1,6}[ \t]+)", line):
            yield base + start, prose[start:offset]
            start = None
    if start is not None:
        yield base + start, prose[start:offset]


def claim_blocks(prose):
    """Only an explicit caption grants scope to the immediately following table."""
    lines = prose.splitlines(keepends=True)
    offsets, offset = [], 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    tables = {}
    for index, line in enumerate(lines):
        caption = re.fullmatch(r"[ \t]*本表(?:数据)?来源：[ \t]*((?:\[\^[^\]\n]+\][ \t]*)+)[ \t]*\n?", line)
        if not caption:
            continue
        start = index + 1
        if start < len(lines) and not lines[start].strip():
            start += 1
        if start + 1 >= len(lines) or not lines[start].lstrip().startswith("|"):
            continue
        if not re.fullmatch(r"[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*\n?", lines[start + 1]):
            continue
        end = start + 2
        while end < len(lines) and lines[end].lstrip().startswith("|"):
            end += 1
        tables[start] = (end, caption[1].strip())
    cursor = 0
    for start, (end, references) in tables.items():
        yield from prose_blocks(prose[cursor:offsets[start]], cursor)
        for row in range(start, end):
            if row == start + 1:
                continue
            text = lines[row].rstrip("\n")
            if not any(not escaped(text, match.start()) for match in re.finditer(r"\[\^[^\]\n]+\]", text)):
                text += references
            yield offsets[row], text
        cursor = offsets[end] if end < len(lines) else len(prose)
    yield from prose_blocks(prose[cursor:], cursor)


class ProvenanceGraph:
    def __init__(self, kb_dir, schema, resolve, documents=None, resolve_claim_link=None, local_sources=None):
        if '_okf_version' not in schema:
            from okf_metadata import bundle_version
            schema = {**schema, '_okf_version': bundle_version(kb_dir)}
        self.schema, self.kb_dir = schema, kb_dir
        self.resolve_claim_link = resolve_claim_link
        if documents is None:
            self.documents, self.errors = load_documents(
                kb_dir, [schema["paths"]["raw"], schema["paths"]["wiki"]],
                excluded_roots=[schema["paths"]["assets"]],
            )
        else:
            self.documents, self.errors = documents, {}
        raw_prefix = schema["paths"]["raw"] + "/"
        self.raw = {path: document for path, document in self.documents.items() if path.startswith(raw_prefix)}
        self.latest = latest_sources(self.raw, kb_dir)
        self.lifecycle_errors = {}
        if schema.get('_okf_version', '0.2') == '0.3':
            from okf_semantics import lifecycle_errors
            self.lifecycle_errors = lifecycle_errors(self.documents, resolve)
        self.edges = defaultdict(set)
        self.current_edges = defaultdict(set)
        self.reverse = defaultdict(set)
        self.entries = {}
        self.source_counts = {}
        self.grant_errors = defaultdict(list)
        self.walk_cache = {}
        self.evidence_documents = {}
        self.evidence_indexes = {}
        self.drift = defaultdict(set)
        self.drift_advice = defaultdict(set)
        from wiki_local_sources import LocalSourceResolver
        local_sources = local_sources or LocalSourceResolver(kb_dir)
        for path, document in self.documents.items():
            sources = document["metadata"].get("sources", [])
            if isinstance(sources, dict) and self.schema.get('_okf_version') == '0.3':
                sources = [sources]
            self.source_counts[path] = len(sources) if isinstance(sources, list) else 0
            entries = []
            for source in sources if isinstance(sources, list) else []:
                if not isinstance(source, dict) or not isinstance(source.get("resource"), str):
                    continue
                from wiki_local_sources import resolve_local
                result = local_sources.resolve(path, source['resource'])
                if result is None:
                    result = resolve(path, source['resource'])
                if result.get('grant_error'):
                    self.grant_errors[path].append({'uri': source['resource'], 'reason': result['grant_error']})
                target = result.get("relative")
                entries.append((source, target, result.get("external", False)))
                if target:
                    self.edges[path].add(target)
                    if source.get("historical") is not True:
                        self.current_edges[path].add(target)
                        self.reverse[target].add(path)
            self.entries[path] = entries
        for path, entries in self.entries.items():
            owner_date = self.generated_at(path)
            for source, target, _ in entries:
                if source.get("historical") is True:
                    continue
                document = self.documents.get(target)
                if document is None:
                    continue
                expected = source.get("body_sha256")
                scoped = "fragments" in source
                changes = fragment_changes(document, source["fragments"]) if scoped else []
                self.drift[path].update(f"{target} 的{reason}" for reason in changes)
                if expected and (not isinstance(expected, str) or expected.lower() != body_sha256(document["body"])):
                    if scoped and not changes:
                        self.drift_advice[path].add(f"{target} 的正文指纹已变化，已记录的引用片段未变（片段外或换行格式变化）")
                    elif not scoped:
                        self.drift[path].add(f"{target} 的正文指纹已变化（未记录引用片段，无法定位差异）")
                identity = source_identity(document["metadata"], kb_dir) if target in self.raw else None
                current = self.latest.get(identity)
                if identity in self.latest and current is None:
                    self.drift[path].add(f"{target} 同一来源存在版本冲突，请核对同步副本")
                if current and current != target and document_content_hash(self.raw[current]) != document_content_hash(document):
                    self.drift[path].add(f"{target} 已有新版本 {current}")
                target_date = self.generated_at(target)
                if not expected and owner_date and target_date and target_date > owner_date:
                    if scoped and not changes:
                        self.drift_advice[path].add(f"{target} 的内容更新时间晚于派生页，已记录的引用片段未变")
                    elif not scoped:
                        self.drift[path].add(f"{target} 的内容更新时间晚于派生页（未记录引用片段，无法定位差异）")

    def generated_at(self, path):
        metadata = self.documents[path]["metadata"]
        generated = metadata.get("generated")
        parser = parse_datetime
        if self.schema.get('_okf_version') == '0.3' and path.startswith('wiki/'):
            from okf_semantics import timestamp
            parser = timestamp
        return parser(generated.get('at')) if isinstance(generated, dict) else None

    def dependency_drift(self, path, level="🟡"):
        reachable, queue = {path}, [path]
        while queue:
            for target in self.current_edges[queue.pop()]:
                if target not in reachable:
                    reachable.add(target)
                    queue.append(target)
        drift = self.drift_advice if level == "🔵" else self.drift
        return sorted({reason for upstream in reachable for reason in drift[upstream]})

    def walk(self, start):
        if start in self.walk_cache:
            return self.walk_cache[start]
        seen, active, leaves = set(), set(), set()
        cycle = False
        stack = [(start, False)]
        while stack:
            path, exiting = stack.pop()
            if exiting:
                active.discard(path)
                continue
            if path in active:
                cycle = True
                continue
            if path in seen:
                continue
            seen.add(path)
            if path in self.raw:
                leaves.add(path)
                continue
            active.add(path)
            stack.append((path, True))
            stack.extend((target, False) for target in sorted(self.edges[path], reverse=True))
        self.walk_cache[start] = leaves, seen, cycle
        return self.walk_cache[start]

    def evidence_index(self, raw_paths):
        key = tuple(sorted(raw_paths))
        if key not in self.evidence_indexes:
            for path in key:
                if path not in self.evidence_documents:
                    document = self.raw[path]
                    self.evidence_documents[path] = EvidenceDocument(path, document["body"], document.get("body_start_line", 1))
            self.evidence_indexes[key] = EvidenceIndex(self.evidence_documents[path] for path in key)
        return self.evidence_indexes[key]

    def single_raw_summary(self, path, metadata):
        # One reachable leaf does not imply direct transcription: an intermediary
        # can aggregate or process it, and an unresolved second source can be lost.
        sources = metadata.get("sources")
        if isinstance(sources, dict) and self.schema.get('_okf_version') == '0.3':
            sources = [sources]
        entries = self.entries.get(path, [])
        if (path.startswith(self.schema["paths"]["summaries"] + "/")
                and isinstance(sources, list) and len(sources) == len(entries) == 1):
            _, target, external = entries[0]
            if not external and target in self.raw:
                return target
        return None

    def claim_links(self, path, body):
        """Only actual link uses can grant an explicit cross-page review route."""
        if self.resolve_claim_link is None:
            return []
        prose = mask_non_prose(body)
        uses = [(at, prose[start:end], False) for at, start, end in standard_link_occurrences(prose)
                if not (at and prose[at - 1] == '!') and not escaped(prose, at)]
        uses += [(start - 2, prose[start:end], True) for start, end in wikilink_spans(prose)
                 if not (start > 2 and prose[start - 3] == '!')]
        result = []
        for at, target, is_wiki in uses:
            resolved = self.resolve_claim_link(path, target, is_wiki)
            via = resolved.get('relative')
            roots = tuple(self.schema['paths'][key] + '/' for key in
                          ('summaries', 'entities', 'concepts', 'analyses', 'hubs'))
            if not via or not via.startswith(roots) or via == path:
                continue
            leaves, seen, cycle = self.walk(via)
            complete = all(
                self.entries.get(node)
                and len(self.entries[node]) == self.source_counts[node]
                and all(target in self.documents and not external for _, target, external in self.entries[node])
                for node in seen - self.raw.keys() if node in self.documents)
            if leaves and complete and not cycle and path not in seen and seen <= self.documents.keys():
                result.append((at, via, leaves, seen))
        return result

    def evidence_issues(self, path, text, raw_paths, body_start, links=()):
        details = self.evidence_index(raw_paths).diagnose(text) if raw_paths else []
        if not details:
            return []
        body = self.documents[path]["body"]
        for detail in details:
            detail["review_context"] = text
            detail["line"] = (body.count("\n", 0, body_start + detail["start"])
                              + self.documents[path].get("body_start_line", 1))
        line = body.count("\n", 0, body_start + min(detail["start"] for detail in details)) + 1
        level = "🟡" if any(detail["level"] == "🟡" for detail in details) else "🔵"
        label = "数值表达建议: " if level == "🔵" else "数值或引文证据待复核: "
        routes, dependencies = {}, set(self.walk(path)[1])
        for at, via, leaves, seen in links:
            if body_start <= at < body_start + len(text):
                routes[via] = sorted(leaves)
                dependencies.update(seen)
        return [issue(level, label + ", ".join(detail["claim"] for detail in details),
                      "候选仅供回查，须核对指标、时间与归因；不自动更正事实", line, True,
                      category="evidence", details=details, sources=sorted(raw_paths),
                      cross_page_sources=routes, review_dependencies=sorted(dependencies))]

    def check(self, path, body, metadata):
        from okf_semantics import INACTIVE_REPLACEMENT
        issues = [issue('🔵' if error == INACTIVE_REPLACEMENT else '🔴', error, '核对替代目标，保留历史页面')
                  for error in self.lifecycle_errors.get(path, [])]
        required_roots = tuple(self.schema["paths"][key] + "/" for key in ("summaries", "entities", "concepts", "analyses", "hubs"))
        if not path.startswith(required_roots):
            return issues
        prose = mask_claim_markup(mask_non_prose(body))
        if (path.startswith(self.schema["paths"]["hubs"] + "/")
                and not metadata.get("sources") and not claim_literals(prose)
                and not re.search(r"\[\^[^\]\n]+\]", prose)):
            return issues
        links = self.claim_links(path, body)
        entries = self.entries.get(path, [])
        page_raw = self.single_raw_summary(path, metadata)
        if not metadata.get("sources"):
            issues.append(issue("🟡", "知识页缺少来源证据", "补充 sources 并将派生链追溯到 raw；不得编造来源"))
        leaves, _, cycle = self.walk(path)
        if cycle:
            issues.append(issue("🔴", "来源链存在循环引用", "核对派生关系并补充原始证据，不自动改写"))
        if entries and not leaves and path not in self.grant_errors:
            issues.append(issue("🟡", "来源链未到达 raw 原始快照", "保留外部出处，并补充可回查的 raw 快照"))
        reasons = self.dependency_drift(path)
        if reasons:
            snapshot = path.startswith(self.schema["paths"]["analyses"] + "/")
            action = "归档快照仅标记待复核，不覆盖历史结论" if snapshot else "核对受影响结论并更新来源快照，保留历史及冲突"
            issues.append(issue("🟡", "来源依赖需要复核: " + "; ".join(reasons), action))
        else:
            advice = self.dependency_drift(path, "🔵")
            if advice:
                issues.append(issue("🔵", "来源依赖变更提示: " + "; ".join(advice),
                                    "按需核对片段外上下文；无需因该提示整页重查，不自动刷新来源快照"))
        by_id = {}
        for source, target, _ in entries:
            key = source.get("id")
            if isinstance(key, str) and key:
                if key in by_id:
                    issues.append(issue("🔴", f"来源 id 重复: {key}", "为逐条引用设置唯一、稳定的 sources[].id"))
                by_id[key] = target
            fingerprint = source.get("body_sha256")
            if fingerprint is not None and (not isinstance(fingerprint, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", fingerprint)):
                issues.append(issue("🟡", "来源 body_sha256 格式无效", "从影响分析输出获取来源正文指纹，不猜测指纹"))
        definitions = {}
        definition_pattern = r"^ {0,3}\[\^([^\]\n]+)\]:.*$"
        for definition in re.finditer(definition_pattern, prose, re.M):
            key = definition[1]
            if key in definitions:
                line = body.count("\n", 0, definition.start()) + 1
                issues.append(issue("🔴", f"脚注定义重复: {key}", "保留唯一的脚注定义并核对引用", line, True, category="citation"))
            definitions[key] = definition.start()
        prose = re.sub(definition_pattern, lambda match: blank(match.group()), prose, flags=re.M)
        for block_start, text in claim_blocks(prose):
            reference_matches = [match for match in re.finditer(r"\[\^([^\]\n]+)\]", text) if not escaped(text, match.start())]
            references = {match[1] for match in reference_matches}
            literals = claim_literals(text)
            line = body.count("\n", 0, block_start) + 1
            unknown = references - by_id.keys()
            if unknown:
                issues.append(issue("🔴", "逐条引用没有对应来源 id: " + ", ".join(sorted(unknown)), "核对脚注与 sources[].id", line, True, category="citation"))
            missing_definitions = references - definitions.keys()
            if missing_definitions:
                issues.append(issue("🔴", "逐条引用缺少脚注定义: " + ", ".join(sorted(missing_definitions)), "补充 [^来源-id]: 定义并核对原文，不自动编造脚注", line, True, category="citation"))
            if literals and not references and (not page_raw or requires_inline_citation(text)):
                issues.append(issue("🟡", "关键数值或引文缺少逐条来源", "此项仅表示引用不完整，尚未核对证据；核对 raw 后补充 [^来源-id]", line, True, category="citation"))
            cursor = 0
            for attribution in re.finditer(r"(?:\[\^[^\]\n]+\][ \t]*)+", text):
                if escaped(text, attribution.start()):
                    continue
                keys = set(re.findall(r"\[\^([^\]\n]+)\]", attribution.group()))
                targets = {by_id[key] for key in keys if by_id.get(key)}
                raw_paths = {leaf for target in targets for leaf in self.walk(target)[0]}
                segment = text[cursor:attribution.start()]
                # Broken source chains are unavailable evidence, not absent facts.
                if not raw_paths and keys <= by_id.keys() and claim_literals(segment):
                    issues.append(issue("🟡", "该条引用无法回查 raw 证据", "补全该条引用的来源链；其他论断的可用来源不能代替它", line, True, category="evidence"))
                issues += self.evidence_issues(path, segment, raw_paths, block_start + cursor, links)
                cursor = attribution.end()
            remainder = text[cursor:]
            if (references and claim_literals(remainder)
                    and (not page_raw or requires_inline_citation(remainder))):
                issues.append(issue("🟡", "后续数值或引文缺少逐条来源", "此项尚未核对证据；为后续论断补充来源，不沿用前一论断的脚注", line, True, category="citation"))
            if page_raw:
                # The exemption only changes citation completeness. Uncited
                # summary claims still undergo literal lookup in their sole raw.
                issues += self.evidence_issues(path, remainder, {page_raw}, block_start + cursor, links)
        return issues

    def affected(self, sources):
        seeds = set(sources)
        identities = {source_identity(self.raw[path]["metadata"], self.kb_dir) for path in seeds if path in self.raw}
        identities.discard(None)
        seeds.update(path for path, document in self.raw.items() if source_identity(document["metadata"], self.kb_dir) in identities)
        seen = set(seeds)
        queue = deque(sorted(seeds))
        while queue:
            for parent in sorted(self.reverse[queue.popleft()]):
                if parent not in seen:
                    seen.add(parent)
                    queue.append(parent)
        return [{"path": path, "action": "review-snapshot" if path.startswith(self.schema["paths"]["analyses"] + "/") else "update-or-review"}
                for path in sorted(seen - seeds)]


def check_provenance(kb_dir, schema, target_index, documents, content_by_path, parsed_by_path):
    """Check scoped pages against the complete source graph using their actual parsed text."""
    for relative, (_, metadata, body, error) in parsed_by_path.items():
        if not error:
            content = content_by_path[relative]
            documents[relative] = {"metadata": metadata, "body": body, "path": kb_dir / relative,
                                   "body_start_line": content.count("\n", 0, len(content) - len(body)) + 1}

    def resolve_claim_link(source, target, is_wiki):
        result = (resolve_wikilink(source, target, target_index, schema) if is_wiki
                  else resolve_standard_link(source, target, target_index))
        relative = result.get('relative')
        if relative and fragment_exists(relative, result.get('fragment', ''), target_index):
            return result
        return {}

    provenance = ProvenanceGraph(kb_dir, schema,
        lambda source, target: resolve_standard_link(source, target, target_index), documents,
        resolve_claim_link=resolve_claim_link, local_sources=target_index["local_sources"])
    for relative, (_, metadata, body, error) in parsed_by_path.items():
        if error:
            continue
        body_offset = documents[relative]["body_start_line"] - 1
        for issue in provenance.check(relative, body, metadata):
            if issue.pop("_body_line", False):
                issue["line"] += body_offset
            yield relative, issue
