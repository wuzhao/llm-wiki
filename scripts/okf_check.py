#!/usr/bin/env python3
"""Read-only OKF 0.3 adaptation preview; never authorize local evidence access."""
import argparse
import json
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_links import standard_link_occurrences, mask_non_prose
from okf_metadata import bundle_version, split_frontmatter


def resolve_path(bundle_root, page, value, *, directory_entries=None):
    """Standard path fields share bundle containment and exact entry spelling."""
    if Path(bundle_root).is_symlink():
        raise ValueError('bundle root is a symlink')
    root = Path(bundle_root).resolve()
    parsed = urlsplit(value)
    if parsed.scheme or value.startswith('//'):
        return None
    decoded = unquote(parsed.path)
    if '\\' in decoded or '\x00' in decoded:
        raise ValueError('invalid path')
    target = (Path(page) if not decoded else
              root / decoded.lstrip('/') if decoded.startswith('/') else Path(page).parent / decoded)
    # Normalize dot segments lexically before resolving symlinks, retaining spelling.
    parts = []
    for part in target.relative_to(root).parts:
        if part == '..':
            if not parts:
                raise ValueError('path escapes bundle')
            parts.pop()
        elif part != '.':
            parts.append(part)
    current = root
    for part in parts:
        if part.startswith('.'):
            raise ValueError('hidden path is outside bundle')
        if current.exists():
            if directory_entries is None:
                entries = {entry.name for entry in current.iterdir()}
            else:
                if current not in directory_entries:
                    try:
                        directory_entries[current] = {entry.name for entry in current.iterdir()}
                    except OSError as exc:
                        directory_entries[current] = exc
                entries = directory_entries[current]
                if isinstance(entries, OSError):
                    raise entries
            if part not in entries:
                # APFS may enumerate NFC names in NFD spelling. Only accept an
                # equivalent directory entry if this filesystem resolves it too.
                matches = [name for name in entries if unicodedata.normalize('NFC', name)
                           == unicodedata.normalize('NFC', part)]
                if len(matches) != 1 or not (current / part).exists() or not (current / part).samefile(current / matches[0]):
                    raise ValueError('missing target or case mismatch')
                part = matches[0]
        current /= part
        if not current.resolve().is_relative_to(root):
            raise ValueError('symlink escapes bundle')
    return current if current.is_file() else None


def typed_value(value):
    """Equal numeric values can still change YAML scalar types."""
    if isinstance(value, dict):
        return ('mapping', tuple((typed_value(k), typed_value(v)) for k, v in value.items()))
    if isinstance(value, list):
        return ('sequence', tuple(typed_value(v) for v in value))
    return (type(value).__name__, repr(value))


def inspect(kb):
    base = Path(kb).resolve()
    root = base / 'wiki'
    if root.is_symlink() or not root.is_dir():
        raise ValueError('wiki must be a local directory, not a symlink')
    findings = []
    for page in sorted(root.rglob('*.md')):
        if not page.resolve().is_relative_to(root.resolve()) or any(p.startswith('.') for p in page.relative_to(root).parts):
            continue
        text = page.read_text(encoding='utf-8')
        _, old, body, old_error = split_frontmatter(text)
        _, new, _, error = split_frontmatter(text, '0.3')
        relative = page.relative_to(base).as_posix()
        if error or old_error:
            findings.append({'page': relative, 'kind': 'yaml-error', 'detail': error or old_error})
        if typed_value(old) != typed_value(new):
            findings.append({'page': relative, 'kind': 'scalar-semantics',
                             'detail': 'YAML 1.1 与 1.2 Core 值或类型不同；逐字段核对并按需加引号'})
        prose = mask_non_prose(body)
        paths = [prose[start:end] for _, start, end in standard_link_occurrences(prose)]
        from okf_semantics import replacement_problem
        if isinstance(new.get('resource'), str) and new['resource']:
            paths.append(new['resource'])
        problem = replacement_problem(new)
        if problem:
            findings.append({'page': relative, 'kind': 'superseded_by', 'detail': problem})
        elif new.get('superseded_by'):
            paths.append(new['superseded_by'])
        sources = new.get('sources', [])
        if isinstance(sources, dict):
            sources = [sources]
        for source in sources if isinstance(sources, list) else []:
            if isinstance(source, dict) and isinstance(source.get('resource'), str):
                paths.append(source['resource'])
        for value in paths:
            try:
                target = resolve_path(root, page, value)
                if value.startswith(('/raw/', '/wiki/')) or '..' in unquote(value).split('/'):
                    findings.append({'page': relative, 'kind': 'path-meaning', 'value': value,
                                     'target': target.relative_to(base).as_posix() if target else None,
                                     'detail': '0.3 标准路径仅在 wiki 包内解析；核对同名目标与本地来源映射'})
            except (ValueError, OSError) as exc:
                findings.append({'page': relative, 'kind': 'unresolved-path', 'value': value, 'detail': str(exc)})
    return {'declared_or_compatible_version': bundle_version(base), 'target_version': '0.3',
            'read_only': True, 'findings': findings,
            'limitations': ['仅预检，不转换知识库、不授予本地原件访问权限、不验证事实或执行全量复核']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_dir')
    args = parser.parse_args()
    print(json.dumps(inspect(args.kb_dir), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
