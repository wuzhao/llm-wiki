"""Shared knowledge-base target inventory and link resolution.

Markdown syntax parsing lives in markdown_links; diagnostics and repairs live
in wiki_lint_links. This module only locates targets and same-root candidates.
"""
import re
import urllib.parse
from collections import defaultdict
from pathlib import Path

from okf_metadata import bundle_version
from wiki_grants import LocalSourceResolver
from markdown_links import mask_non_prose, unescape_target
from wiki_config import resolve_within, SchemaError
from wiki_sources import walk_visible_files


def build_target_index(kb_dir, schema):
    base = Path(kb_dir).resolve()
    if (base / schema['paths']['wiki']).is_symlink():
        raise SchemaError('wiki 包根不得为符号链接')
    version_cache = {}
    version = bundle_version(base, version_cache)
    if version not in ('0.2', '0.3'):
        raise SchemaError('不支持的 okf_version；保留原值，未使用旧版路径回退')
    by_relative = {}
    by_name = defaultdict(list)
    by_stem = defaultdict(list)
    allowed_directories = set()
    scan_errors = {}

    roots = {name: resolve_within(base, name) for name in schema["link_roots"]}
    for root_name, root in roots.items():
        allowed_directories.add(root)
        nested_roots = [other for other in roots.values() if other != root and other.is_relative_to(root)]
        for path in walk_visible_files(root, scan_errors, base, excluded_roots=nested_roots):
            resolved = path.resolve()
            try:
                relative = resolved.relative_to(base).as_posix()
            except ValueError:
                continue
            if relative in by_relative:
                continue
            by_relative[relative] = resolved
            by_name[resolved.name.casefold()].append(relative)
            by_stem[resolved.stem.casefold()].append(relative)

    return {
        "local_sources": LocalSourceResolver(base),
        "directory_entries": {},
        "path_cache": {},
        "base": base,
        "okf_version": version,
        "content_cache": version_cache,
        "wiki_root": schema["paths"]["wiki"],
        "by_relative": by_relative,
        "by_name": by_name,
        "by_stem": by_stem,
        "allowed_directories": allowed_directories,
        "roots": roots,
        "heading_cache": {},
        "scan_errors": scan_errors,
    }


def is_allowed_target(path, target_index):
    resolved = Path(path).resolve()
    for root in target_index["allowed_directories"]:
        if resolved == root or root in resolved.parents:
            return True
    return False


def target_relative(path, target_index):
    try:
        return Path(path).resolve().relative_to(target_index["base"]).as_posix()
    except ValueError:
        return None


def target_root_name(path, target_index):
    resolved = Path(path).resolve()
    for root_name, root in sorted(target_index["roots"].items(), key=lambda item: -len(item[1].parts)):
        if resolved == root or root in resolved.parents:
            return root_name
    return None


def candidate_paths(target_text, target_index, root_name):
    if not root_name:
        return []
    decoded = urllib.parse.unquote(target_text).strip().strip("<>")
    name = Path(decoded).name
    if not name:
        return []
    if Path(name).suffix:
        candidates = target_index["by_name"].get(name.casefold(), [])
    else:
        candidates = target_index["by_stem"].get(name.casefold(), [])
    return sorted({path for path in candidates
                   if target_root_name(target_index["base"] / path, target_index) == root_name})


def resolve_standard_link(source_relative, target_text, target_index):
    cache = target_index.setdefault('path_cache', {})
    key = (source_relative, target_text)
    if key not in cache:
        cache[key] = _resolve_standard_link(source_relative, target_text, target_index)
    return dict(cache[key])


def _resolve_standard_link(source_relative, target_text, target_index):
    if target_index.get('okf_version', '0.2') not in ('0.2', '0.3'):
        return {'relative': None, 'candidates': []}
    raw_target = unescape_target(target_text.strip())
    try:
        parsed = urllib.parse.urlsplit(raw_target)
    except ValueError:
        return {"relative": None, "candidates": []}
    if parsed.scheme or raw_target.startswith("//"):
        return {"external": True}

    if target_index.get('okf_version') == '0.3' and source_relative.startswith(target_index['wiki_root'] + '/'):
        from okf_check import resolve_path
        try:
            candidate = resolve_path(target_index['base'] / target_index['wiki_root'],
                                     target_index['base'] / source_relative, raw_target,
                                     directory_entries=target_index['directory_entries'])
            if candidate is not None:
                return {'relative': target_relative(candidate, target_index),
                        'fragment': urllib.parse.unquote(parsed.fragment)}
        except (ValueError, OSError, RuntimeError):
            pass
        path_text = urllib.parse.unquote(parsed.path)
        candidates = candidate_paths(path_text, target_index, target_index['wiki_root'])
        # Only an omitted directory is eligible for automatic navigation repair.
        safe = (path_text == parsed.path and bool(path_text)
                and '/' not in path_text and '\\' not in path_text
                and not path_text.startswith('.') and '\x00' not in path_text)
        candidates = [p for p in candidates if p.startswith(target_index['wiki_root'] + '/')]
        if len(candidates) == 1:
            name = Path(candidates[0]).name if Path(path_text).suffix else Path(candidates[0]).stem
            safe = safe and path_text == name
        return {'relative': None, 'candidates': candidates,
                'fragment': urllib.parse.unquote(parsed.fragment), 'safe_repair': safe}

    path_text = urllib.parse.unquote(parsed.path)
    fragment = urllib.parse.unquote(parsed.fragment)
    if not path_text:
        candidate = target_index["base"] / source_relative
    elif path_text.startswith("/"):
        absolute = path_text.lstrip("/")
        explicit_root = any(absolute == root or absolute.startswith(root + "/") for root in target_index["roots"])
        wiki = target_index["wiki_root"]
        if source_relative.startswith(wiki + "/") and not explicit_root:
            absolute = f"{wiki}/{absolute}"
        candidate = target_index["base"] / absolute
    else:
        candidate = target_index["base"] / Path(source_relative).parent / path_text
    candidate = candidate.resolve()
    root_name = target_root_name(candidate, target_index)

    if is_allowed_target(candidate, target_index) and candidate.exists():
        return {"relative": target_relative(candidate, target_index), "fragment": fragment}
    return {
        "relative": None,
        "fragment": fragment,
        "candidates": candidate_paths(path_text, target_index, root_name),
    }


def resolve_wikilink(source_relative, target_text, target_index, schema):
    if target_index.get('okf_version', '0.2') not in ('0.2', '0.3'):
        return {'relative': None, 'candidates': []}
    if target_index.get('okf_version') == '0.3' and source_relative.startswith(schema['paths']['wiki'] + '/'):
        base_text, sep, fragment = target_text.partition('#')
        target = '/' + base_text.lstrip('/') if base_text else ''
        if target.startswith('/wiki/'):
            target = target[5:]
        if target and not target.endswith('.md'):
            target += '.md'
        result = resolve_standard_link(source_relative, target + ('#' + fragment if sep else ''), target_index)
        decoded = urllib.parse.unquote(base_text)
        result['safe_repair'] = (decoded == base_text and bool(decoded)
                                 and '/' not in decoded and '\\' not in decoded
                                 and not decoded.startswith('.') and '\x00' not in decoded)
        if len(result.get('candidates', [])) == 1:
            candidate = Path(result['candidates'][0])
            expected = candidate.name if decoded.endswith('.md') else candidate.stem
            result['safe_repair'] = result['safe_repair'] and decoded == expected
        return result
    base_text, separator, fragment = target_text.partition("#")
    decoded = urllib.parse.unquote(base_text.replace("\\", "").strip())
    wiki_root = schema["paths"]["wiki"]
    root_names = tuple(f"{name}/" for name in schema["link_roots"])

    if not decoded:
        candidate = target_index["base"] / source_relative
    elif decoded.startswith("/"):
        candidate = target_index["base"] / decoded.lstrip("/")
    elif decoded.startswith(root_names):
        candidate = target_index["base"] / decoded
    elif source_relative.startswith(f"{wiki_root}/"):
        candidate = target_index["base"] / wiki_root / decoded
    else:
        candidate = target_index["base"] / decoded

    possible = [candidate]
    # A Wikilink normally omits the Markdown extension. Do not infer that a
    # dot in a page title (for example, "E21.中产") is an extension.
    if not candidate.name.casefold().endswith(".md"):
        possible.append(Path(f"{candidate}.md"))
    for path in possible:
        resolved = path.resolve()
        if is_allowed_target(resolved, target_index) and resolved.exists():
            return {"relative": target_relative(resolved, target_index), "fragment": fragment if separator else ""}

    root_name = target_root_name(candidate, target_index)
    if not root_name:
        source_path = target_index["base"] / source_relative
        root_name = target_root_name(source_path, target_index)

    return {
        "relative": None,
        "fragment": fragment if separator else "",
        "candidates": candidate_paths(decoded, target_index, root_name),
    }


def heading_keys(filepath, content=None):
    if not filepath or Path(filepath).suffix.casefold() != ".md":
        return set(), set()
    if content is None:
        try:
            content = Path(filepath).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return set(), set()
    exact = set()
    slugs = set()
    content = mask_non_prose(content)
    counts = defaultdict(int)
    for match in re.finditer(r"^#{1,6}\s+(.+?)(?:\s+#+)?$", content, re.MULTILINE):
        heading = match.group(1).strip()
        exact.add(heading.casefold())
        slug = re.sub(r"[^\w\-\u4e00-\u9fff ]", "", heading.casefold())
        slug = re.sub(r"[\s\-]+", "-", slug).strip("-")
        count = counts[slug]
        counts[slug] += 1
        slugs.add(f"{slug}-{count}" if count else slug)
    blocks = set(re.findall(r"\^([A-Za-z0-9_-]+)\s*$", content, re.MULTILINE))
    return exact | blocks, slugs


def fragment_exists(relative_target, fragment, target_index):
    if not fragment:
        return True
    filepath = target_index["by_relative"].get(relative_target)
    if not filepath:
        return False
    cache = target_index["heading_cache"]
    if relative_target not in cache:
        content = target_index.get("content_cache", {}).get(relative_target)
        cache[relative_target] = heading_keys(filepath, content)
    exact, slugs = cache[relative_target]
    normalized = fragment.lstrip("^").casefold()
    return normalized in exact or normalized in slugs
