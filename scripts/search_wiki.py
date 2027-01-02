#!/usr/bin/env python3
"""Read-only full-text search with explicit aliases and paginated candidates."""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from markdown_links import code_comment_spans
from search_catalog import index_notes, load_headers
from wiki_config import SchemaError, is_knowledge_page, load_schema
from wiki_upgrade import preflight
from wiki_provenance import prose_blocks
from wiki_sources import load_documents


def normalize_term(value):
    return ' '.join(value.split()).casefold()


def first_term_span(text, terms):
    """Locate normalized whitespace/case matches while preserving source offsets."""
    folded = text.casefold()
    matches = [match for term in terms
               if (match := re.search(r'\s+'.join(re.escape(word) for word in term.split()), folded))]
    if not matches:
        return None
    match = min(matches, key=lambda value: (value.start(), -value.end()))
    if len(text) == len(folded):
        return match.span()
    # Case folding may expand a character (for example ß to ss).
    offset = start = 0
    for index, char in enumerate(text):
        end = offset + len(char.casefold())
        if offset <= match.start() < end:
            start = index
        if end >= match.end():
            return start, index + 1
        offset = end


def searchable_blocks(body):
    start = 0
    for left, right, kind in code_comment_spans(body):
        if kind == "code":
            continue
        yield from prose_blocks(body[start:left], start)
        if kind == "fence":
            yield left, body[left:right]
        start = right
    yield from prose_blocks(body[start:], start)


def match_snippet(text, span, limit):
    start, end = span
    left = text.rfind("\n", 0, start) + 1
    right = text.find("\n", end)
    prefix = " ".join(text[left:start].split())
    if prefix and text[start - 1].isspace():
        prefix += " "
    matched = " ".join(text[start:end].split())
    line = " ".join(text[left:right if right >= 0 else len(text)].split())
    # Centre on the original hit; keep the whole phrase when it fits.
    offset = max(0, len(prefix) - max(0, limit - len(matched)) // 2)
    return line[offset:offset + limit].rstrip()


def field_values(metadata, key):
    value = metadata.get(key)
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, str) and item.strip():
            yield item


def page_names(metadata, legacy=False):
    keys = ('title', 'aliases') if not legacy or isinstance(metadata.get('aliases'), list) else ('title',)
    return {normalize_term(s) for key in keys for s in field_values(metadata, key)}


def matches_filters(metadata, document_type, tag, domain):
    tags = metadata.get('tags', [])
    return ((not document_type or metadata.get('type') == document_type)
            and (not tag or tag in (tags if isinstance(tags, list) else [tags]))
            and (not domain or metadata.get('domain') == domain))


def replacement(start, documents, root):
    """Follow only declared bundle-local page edges. Never read a replacement outside the scan."""
    from okf_check import resolve_path
    from okf_semantics import replacement_problem
    if root is None:
        return None, '无法核实替代页所在包'
    seen, path = set(), start
    while path not in seen:
        seen.add(path)
        meta = documents[path]['metadata']
        if meta.get('status') != 'deprecated':
            if meta.get('status', 'stable') in ('stable', 'draft'):
                return path, None
            return None, '替代页状态未知'
        target = meta.get('superseded_by')
        if target in (None, '', []):
            return None, '废弃页无替代目标'
        if replacement_problem(meta):
            return None, '替代路径无效'
        try:
            resolved = resolve_path(root, documents[path]['path'], target.strip())
            path = resolved.relative_to(root.parent).as_posix() if resolved else None
        except (ValueError, OSError, RuntimeError):
            path = None
        if path not in documents:
            return None, '替代页缺失、越界或不可用'
    return None, '替代关系成环'


def metadata_hits(metadata, expanded, terms, legacy):
    """Return the strongest field first, with actual values for snippets."""
    if legacy:
        text = json.dumps(metadata, ensure_ascii=False, default=str)
        normalized = normalize_term(text)
        return [(0, 'metadata', text, {t for t in expanded if t in normalized})]
    hits = []
    for key in ('title', 'aliases', 'description', 'tags', 'domain'):
        for text in field_values(metadata, key):
            normalized = normalize_term(text)
            matched = {t for t in expanded if t in normalized}
            if not matched:
                continue
            if key in ('title', 'aliases'):
                priority = (6 if key == 'title' else 5) if normalized in terms else 3
            else:
                priority = 2
            hits.append((priority, key, text, matched))
    return sorted(hits, key=lambda row: -row[0])


def search_documents(documents, terms, schema, document_type=None, tag=None, domain=None, include_history=False,
                     *, skipped_paths=None, warnings=None, root=None, catalog=False, legacy=False):
    from okf_semantics import signals
    terms = {normalize_term(term) for term in terms if normalize_term(term)}
    modern = schema.get('_okf_version') == '0.3'
    logs = schema['paths']['logs'] + '/'
    candidates = {}
    for path, document in documents.items():
        kind = document['metadata'].get('type')
        eligible = (not path.startswith(logs) and Path(path).name not in ('index.md', 'log.md')
                    and isinstance(kind, str) and kind.strip()) if modern else is_knowledge_page(path, schema)
        if eligible:
            candidates[path] = document
        elif skipped_paths is not None:
            skipped_paths[path] = 'not a knowledge candidate'
    expanded, redirects = set(terms), {}
    if not catalog:
        for path, document in candidates.items():
            meta = document['metadata']
            names = page_names(meta, legacy)
            if not names & terms:
                continue
            if modern and not include_history and meta.get('status', 'stable') not in ('stable', 'draft'):
                if not legacy and meta.get('status') == 'deprecated':
                    target, problem = replacement(path, candidates, root)
                    if problem:
                        if warnings is not None:
                            warnings[path] = problem
                    else:
                        redirects.setdefault(target, []).append((path, names & terms))
                continue
            expanded.update(names)

    ranked = []
    limit = schema['limits']['max_search_snippet_chars']
    for path, document in candidates.items():
        metadata = document['metadata']
        if modern and not include_history and metadata.get('status', 'stable') not in ('stable', 'draft'):
            continue
        if not matches_filters(metadata, document_type, tag, domain):
            continue
        title = metadata.get('title')
        title = title if isinstance(title, str) and title.strip() else Path(path).stem
        item = dict(path=path, title=title, type=metadata.get('type'), status=metadata.get('status', 'stable'))
        if catalog:
            if modern:
                state = signals(metadata)
                item.update(trust=state['trust'], fresh=state['fresh'])
            description = next(field_values(metadata, 'description'), '')
            item.update(description=' '.join(description.split())[:limit], domain=next(field_values(metadata, 'domain'), None))
            ranked.append(((str(item['type']), normalize_term(title), path), item))
            continue

        hits = metadata_hits(metadata, expanded, terms, legacy)
        matched_metadata = set().union(*(hit[3] for hit in hits))
        body, matched_body, heading = document['body'], set(), set()
        snippet, line = '', 1
        for offset, block in searchable_blocks(body):
            normalized = normalize_term(block)
            found = {term for term in expanded if term in normalized}
            if not found:
                continue
            if not matched_body:
                span = first_term_span(block, found)
                line = document.get('body_start_line', 1) + body.count('\n', 0, offset + span[0])
                snippet = match_snippet(block, span, limit)
            if not legacy and re.match(r'^ {0,3}#{1,6}[ \t]+', block):
                heading.update(found)
            matched_body.update(found)

        old = redirects.get(path, [])
        redirected = set().union(*(names for _, names in old))
        matched = matched_body | matched_metadata | redirected
        if not matched:
            continue
        if modern:
            state = signals(metadata)
            item.update(trust=state['trust'], fresh=state['fresh'])
        if not matched_body and matched_metadata:
            _, _, text, found = hits[0]
            snippet = match_snippet(text, first_term_span(text, found), limit)
        if old:
            item['redirected_from'] = sorted(key for key, _ in old)
            if not snippet:
                snippet, line = title[:limit], None
        kinds = [('metadata', matched_metadata), ('body', matched_body), ('replacement', redirected)]
        item.update(matched_terms=sorted(matched), match_kind=[k for k, matches in kinds if matches],
                    line=line, snippet=snippet)
        priority = 0
        if not legacy:
            priority = max(hits[0][0] if hits else 0, 4 if old else 0, 2 if heading else 1)
            item['matched_fields'] = list(dict.fromkeys([hit[1] for hit in hits]
                + (['heading'] if heading else []) + (['body'] if matched_body else [])
                + (['superseded_by'] if old else [])))
        ranked.append(((-priority, -len(matched & terms), -len(matched), path), item))
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked], expanded


class SearchSession:
    """Keep one query's candidates in memory; refresh explicitly after edits."""
    def __init__(self, base, schema, terms, document_type=None, tag=None, domain=None, include_history=False,
                 *, catalog=False, notes=False, legacy=False):
        self.base, self.schema = Path(base).resolve(), dict(schema)
        self.terms = {normalize_term(term) for term in terms if normalize_term(term)}
        self.include_history = include_history
        self.catalog, self.notes, self.legacy = catalog, notes, legacy
        self.filters = document_type, tag, domain
        self.refresh()

    def refresh(self):
        from okf_metadata import bundle_version
        self.skipped_paths, self.warnings = {}, {}
        cache = {}
        self.schema['_okf_version'] = bundle_version(self.base, cache)
        if self.notes:
            def matches(line):
                normalized = normalize_term(line)
                return not self.terms or any(term in normalized for term in self.terms)
            self.results, self.errors = index_notes(self.base, self.schema, cache, matches)
            self.expanded = set()
            return
        if self.catalog:
            documents, self.errors = load_headers(self.base, self.schema, self.skipped_paths)
        else:
            documents, self.errors = load_documents(self.base, [self.schema["paths"]["wiki"]],
                                                   text_cache=cache, skipped_paths=self.skipped_paths)
        for path, document in list(documents.items()):
            # Isolate only document serialization failures, not query/global errors.
            try:
                meta = document["metadata"]
                json.dumps(meta, ensure_ascii=False, default=str)
                # These two values are also passed through verbatim to the JSON client.
                for field in ('type', 'status'):
                    if field in meta and not isinstance(meta[field], str):
                        json.dumps(meta[field], allow_nan=False)
            except (ValueError, TypeError, RecursionError) as exc:
                self.errors[path] = f"元数据无法序列化: {exc}"
                del documents[path]
        self.results, self.expanded = search_documents(
            documents, self.terms, self.schema, *self.filters, include_history=self.include_history,
            skipped_paths=self.skipped_paths, warnings=self.warnings, root=self.base / self.schema['paths']['wiki'],
            catalog=self.catalog, legacy=self.legacy)
        if self.catalog:
            self.counts = dict(sorted(Counter(str(row['type']) for row in self.results).items()))

    def page(self, offset, limit):
        if (not isinstance(offset, int) or isinstance(offset, bool) or offset < 0
                or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0):
            raise ValueError("offset 必须为非负整数，limit 必须为正整数")
        next_offset = offset + limit if offset + limit < len(self.results) else None
        payload = {
            "query_terms": sorted(self.terms), "expanded_terms": sorted(self.expanded), "total": len(self.results),
            "offset": offset, "next_offset": next_offset, "results": self.results[offset:offset + limit],
            "read_errors": self.errors, "skipped_paths": self.skipped_paths,
        }
        if self.warnings:
            payload['replacement_warnings'] = self.warnings
        if self.catalog:
            payload.update(mode='catalog', counts=self.counts, index_notes='--index-notes')
        elif self.notes:
            payload.update(mode='index-notes')
        return payload


def main():
    parser = argparse.ArgumentParser(description="Search wiki text and aliases without writing files")
    parser.add_argument("kb_dir")
    parser.add_argument("query", nargs="*")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--catalog', action='store_true', help='Browse page headers with filtered counts, no query')
    mode.add_argument('--index-notes', action='store_true', help='Page through the original index including manual notes')
    mode.add_argument('--all-metadata', '--legacy', action='store_true', help='Use 0.4.0 metadata scope and term-count ranking')
    parser.add_argument("--type", dest="document_type")
    parser.add_argument("--tag")
    parser.add_argument("--history", action="store_true", help="Include deprecated and unknown lifecycle states")
    parser.add_argument("--domain")
    parser.add_argument("--limit", type=int, help="Candidate batch size; defaults to schema query budget")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--interactive", action="store_true", help="Reuse candidates; read JSON offset/limit/refresh requests from stdin")
    args = parser.parse_intermixed_args()
    try:
        schema = load_schema()
        base = Path(args.kb_dir).resolve()
        missing = preflight(base, schema)
        if missing:
            parser.error("知识库结构不完整: " + ", ".join(missing))
        limit = args.limit if args.limit is not None else schema["limits"]["max_query_read_pages"]
        if limit <= 0 or args.offset < 0:
            parser.error("--limit 必须为正整数，--offset 不得为负数")
        terms = {normalize_term(value) for value in args.query if normalize_term(value)}
        if args.index_notes and (args.document_type or args.tag or args.domain or args.history):
            parser.error('--index-notes cannot filter original index text')
        if args.catalog and args.query:
            parser.error('--catalog does not take search terms')
        if not terms and not (args.catalog or args.index_notes):
            parser.error("查询词不能为空")
        session = SearchSession(base, schema, terms, args.document_type, args.tag, args.domain, args.history,
                                catalog=args.catalog, notes=args.index_notes, legacy=args.all_metadata)
    except (SchemaError, OSError, ValueError) as exc:
        parser.error(str(exc))
    def emit(payload):
        print(json.dumps(payload, ensure_ascii=False, indent=None if args.interactive else 2), flush=True)

    emit(session.page(args.offset, limit))
    if args.interactive:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or set(request) - {"offset", "limit", "refresh"}:
                    raise ValueError("请求仅支持 offset、limit 和 refresh")
                if "refresh" in request and not isinstance(request["refresh"], bool):
                    raise ValueError("refresh 必须为布尔值")
                offset, batch_limit = request.get("offset", 0), request.get("limit", limit)
                session.page(offset, batch_limit)  # Validate before any refresh.
                if request.get("refresh"):
                    session.refresh()
                emit(session.page(offset, batch_limit))
            except (ValueError, OSError, SchemaError) as exc:
                emit({"error": str(exc)})
    return 1 if session.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
