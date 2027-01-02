"""One local HTML extraction and integrity check for ingest, upgrade and writes."""
import difflib
import hashlib
import json
from pathlib import Path
import sys

from html_markdown import ArticleTextParser
from wiki_config import load_schema, resolve_within
from wiki_metadata import body_sha256, split_frontmatter
from wiki_sources import walk_visible_files


HTML_MEDIA_TYPES = {'text/html', 'application/xhtml+xml'}


def extract_html(text, url):
    parser = ArticleTextParser(url)
    parser.feed(text)
    parser.close()
    return parser.text(), "".join(parser.title).strip()


def is_html(meta):
    return ('html' in str(meta.get('source_media_type', '')).lower()
            or str(meta.get('source_snapshot', '')).lower().endswith(('.html', '.htm')))


def snapshot_source(base, meta, assets_dir='raw/assets'):
    """Validate the capture location and mandatory HTML digest without extracting text."""
    snapshot = meta.get('source_snapshot')
    if not isinstance(snapshot, str) or not snapshot:
        raise ValueError('缺少有效的原始响应快照路径 source_snapshot')
    source = resolve_within(base, snapshot)
    assets = Path(base).resolve() / assets_dir
    if assets.is_symlink() or not source.is_relative_to(assets) or not source.is_file():
        raise ValueError('快照不在 assets 内或文件不存在')
    expected = meta.get('source_snapshot_sha256')
    if is_html(meta) and not expected:
        raise ValueError('HTML 原始响应快照缺少指纹 source_snapshot_sha256')
    return source, expected


def parser_fingerprint():
    root = Path(__file__).parent
    # Include the HTMLParser runtime and the exact extraction wrapper, without
    # invalidating acknowledgements on unrelated changes to upgrade diagnostics.
    import inspect
    material = [sys.version_info[:3], (root / 'html_markdown.py').read_text(), inspect.getsource(extract_html)]
    return hashlib.sha256(json.dumps(material).encode()).hexdigest()


def check_html(base, relative, meta, body, raw_bytes, parser_id, accepted=(), previous=None):
    """Only a successful local comparison can produce a confirmable difference."""
    if not is_html(meta):
        return None
    row = {'path': relative, 'status': 'missing-material'}
    try:
        if 'body_sha256' in meta and body_sha256(body) != meta['body_sha256']:
            raise ValueError('raw 正文指纹不符')
        source, expected = snapshot_source(base, meta)
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:
            raise ValueError('原始字节指纹不符')
        identity = [relative, hashlib.sha256(raw_bytes).hexdigest(), digest, parser_id]
        token = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        if previous and previous.get('fingerprint') == token and previous.get('status') == 'verified':
            return {**row, 'status': 'verified', 'fingerprint': token}
        extracted, _ = extract_html(data.decode(meta.get('source_encoding', 'utf-8')),
                                    meta.get('resolved_url', meta.get('source_url', '')))
        row['fingerprint'] = token
        if extracted.strip() == body.strip():
            row['status'] = 'verified'
        else:
            row['diff'] = list(difflib.unified_diff(body.splitlines(), extracted.splitlines()))
            row['status'] = 'acknowledged' if token in accepted else 'difference'
    except (OSError, ValueError, LookupError, TypeError, RuntimeError) as exc:
        row['reason'] = str(exc)
    return row


def source_targets(relative, meta, index):
    """Resolve dependencies as lint does. Never follow an expired grant."""
    from wiki_links import resolve_standard_link
    sources = meta.get('sources', [])
    if isinstance(sources, dict):
        sources = [sources]
    for item in sources if isinstance(sources, list) else []:
        source = item.get('resource', item.get('path', item.get('file'))) if isinstance(item, dict) else item
        if not isinstance(source, str) or not source:
            continue
        if index['okf_version'] == '0.3' and relative.startswith('wiki/'):
            local = index['local_sources'].resolve(relative, source)
            if local is not None:
                yield local.get('relative')
                continue
        result = resolve_standard_link(relative, source, index)
        if result.get('relative'):
            yield result['relative']
        elif not result.get('external') and index['okf_version'] == '0.2':
            yield None


def referenced_sources(base):
    from wiki_links import build_target_index
    index = build_target_index(base, load_schema())
    targets = set()
    for relative, path in index['by_relative'].items():
        if path.suffix.casefold() != '.md' or not relative.startswith('wiki/'):
            continue
        _, meta, _, error = split_frontmatter(path.read_text(encoding='utf-8'), index['okf_version'])
        if error:
            return None
        targets.update(source_targets(relative, meta, index))
    return None if index['scan_errors'] or None in targets else targets


def accepted_diffs(step):
    return {row['fingerprint'] for row in step.get('details', [])
            if row.get('status') == 'acknowledged'}


def scan_html(base, previous, confirm=(), conflicts=None):
    from wiki_sources import latest_sources
    inventory = {}
    accepted = accepted_diffs(previous)
    cache = {r['path']: r for r in previous.get('details', [])}
    rows, metadata, errors = {}, {}, {}
    parser_id = parser_fingerprint()
    for path in sorted(walk_visible_files(base / 'raw', errors, base, excluded_roots=[base / 'raw/assets'])):
        if path.suffix.casefold() != '.md':
            continue
        relative = path.relative_to(base).as_posix()
        try:
            if resolve_within(base, relative) != path:
                raise ValueError('素材路径经过符号链接')
            raw = path.read_bytes()
            _, meta, body, error = split_frontmatter(raw.decode('utf-8'))
            if error and error != '缺少 YAML frontmatter':
                raise ValueError(error)
            # Reuse this scan for sync diagnostics without retaining raw bodies.
            inventory[relative] = {'metadata': meta, 'body': hashlib.sha256(body.encode()).digest()}
            row = check_html(base, relative, meta, body, raw, parser_id, accepted, cache.get(relative))
            if row is not None:
                metadata[relative] = meta
                rows[relative] = row
        except (OSError, ValueError, RuntimeError) as exc:
            errors[relative] = str(exc)
    # A verified successor can retire an unused extraction, never a broken original.
    latest = latest_sources(inventory, base, conflicts)
    retired = set()
    for relative, meta in metadata.items():
        old = meta.get('supersedes')
        if (isinstance(old, str) and old in metadata and rows[old]['status'] == 'difference'
                and rows[relative]['status'] == 'verified' and meta.get('source_id')
                and isinstance(meta['source_id'], str) and latest.get(meta['source_id'])
                and meta['source_id'] == metadata[old].get('source_id')
                and type(meta.get('source_version')) is int and type(metadata[old].get('source_version')) is int
                and meta['source_version'] > metadata[old]['source_version']):
            retired.add(old)
    if retired and not errors:
        referenced = referenced_sources(base)
        if referenced is not None:
            for old in retired - referenced:
                rows[old]['status'] = 'superseded'
    unmatched = set(confirm)
    for row in rows.values():
        if row['status'] in ('difference', 'acknowledged') and row['fingerprint'] in unmatched:
            unmatched.remove(row['fingerprint'])
            row['status'] = 'acknowledged'
    if unmatched:
        raise ValueError('HTML 差异指纹不匹配，请重新运行 --deep')
    return list(rows.values()), errors
