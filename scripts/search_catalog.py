"""Read-only navigation over page headers and the original Markdown directory."""
from wiki_metadata import split_frontmatter
from wiki_sources import walk_visible_files


def read_header(path):
    """Stop at the closing delimiter. Do not decode or collect page bodies."""
    with path.open('rb') as stream:
        first = stream.readline(9)  # BOM + delimiter + CRLF, plus one byte to detect longer lines.
        if first.removeprefix(b'\xef\xbb\xbf').rstrip(b'\r\n') != b'---':
            return ''
        lines = [first]
        for line in stream:
            lines.append(line)
            if line.rstrip(b'\r\n') == b'---':
                break
        return b''.join(lines).decode('utf-8')


def load_headers(base, schema, skipped):
    version = schema['_okf_version']
    root = base / schema['paths']['wiki']
    if version not in ('0.2', '0.3'):
        return {}, {schema['paths']['index']: '不支持的 okf_version'}
    if root.is_symlink() or not root.resolve().is_relative_to(base):
        return {}, {schema['paths']['wiki']: 'wiki 包根不可用'}
    documents, errors = {}, {}
    for path in walk_visible_files(root, errors, base, skipped_paths=skipped):
        relative = path.relative_to(base).as_posix()
        if path.suffix.casefold() != '.md':
            skipped[relative] = 'non-Markdown file'
            continue
        try:
            _, metadata, _, error = split_frontmatter(read_header(path), version)
            if error and error != '缺少 YAML frontmatter':
                errors[relative] = error
                continue
            documents[relative] = {'metadata': metadata, 'path': path}
        except (OSError, ValueError, RecursionError) as exc:
            errors[relative] = str(exc)
    return documents, errors


def index_notes(base, schema, cache, matches):
    """Expose hand-authored text and uncategorized links as a separate paged view."""
    relative = schema['paths']['index']
    path = base / relative
    if path.is_symlink() or path.resolve() != path or schema['_okf_version'] not in ('0.2', '0.3'):
        return [], {relative: '索引路径或格式版本不可用'}
    try:
        text = cache[relative] if relative in cache else path.read_bytes().decode('utf-8')
    except (OSError, UnicodeError) as exc:
        return [], {relative: str(exc)}
    _, _, body, error = split_frontmatter(text, schema['_okf_version'])
    if error and error != '缺少 YAML frontmatter':
        return [], {relative: error}
    first = text.count('\n', 0, len(text) - len(body)) + 1
    limit = schema['limits']['max_search_snippet_chars']
    return [{'path': relative, 'line': number, 'column': start + 1, 'text': line[start:start + limit]}
            for number, line in enumerate(body.splitlines(), first) if line.strip() and matches(line)
            for start in range(0, len(line), limit)], {}
