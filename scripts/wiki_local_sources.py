"""Local grant commands and compatibility imports for existing callers."""
import hashlib
import json

from okf_metadata import bundle_version
from wiki_config import SchemaError
from wiki_grants import (PREFIX, LocalSourceResolver, canonical, checked_path, grant_error,
                         load_map, map_path, resolve_local, source_uri)
from wiki_metadata import split_frontmatter
from wiki_storage import atomic_write_text, serialized_write
from wiki_upgrade import guard


def save_map(kb, mapping):
    path = map_path(kb)
    path.parent.mkdir(exist_ok=True)
    # Version each page, keeping the top-level page keys readable by older CLIs.
    data = {page: {**entry, 'format': 1} for page, entry in mapping.items()}
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def declared(metadata, uri):
    sources = metadata.get('sources', [])
    if isinstance(sources, dict):
        sources = [sources]
    return isinstance(sources, list) and any(
        isinstance(item, dict) and item.get('resource') == uri for item in sources)


@serialized_write
def bind(kb, page, raw, *, renew=False):
    """Authorize only the requested source, after checking its declaration."""
    page, raw = canonical(page, 'wiki'), canonical(raw, 'raw')
    # Only this raw is being authorized. Unbound siblings must not prevent
    # the first binding or renewal, neither of which edits the page.
    guard(kb, write=True, paths=[raw])
    content = checked_path(kb, page, 'wiki').read_bytes()
    checked_path(kb, raw, 'raw')
    uri = source_uri(raw)
    metadata = split_frontmatter(content.decode('utf-8'), bundle_version(kb))[1]
    if not declared(metadata, uri):
        raise SchemaError('页面 sources 尚未声明该来源 URI，请先填写再显式关联')
    mapping = load_map(kb)
    grants = mapping.setdefault(page, {'sources': {}})['sources']
    if renew and grants.get(uri, {}).get('raw') != raw:
        raise SchemaError('未找到该页与来源的原关联，不能续期')
    grants[uri] = {'raw': raw, 'sha256': hashlib.sha256(content).hexdigest()}
    save_map(kb, mapping)
    return uri


def list_grants(kb, page=None):
    selected = canonical(page, 'wiki') if page else None
    rows = []
    for key, entry in sorted(load_map(kb).items()):
        if selected and key != selected:
            continue
        for uri, grant in sorted(entry['sources'].items()):
            try:
                error = grant_error(kb, key, uri, grant)
            except (ValueError, OSError) as exc:
                error = str(exc)
            rows.append({'page': key, 'uri': uri, 'raw': grant['raw'],
                         'status': error or '有效'})
    return rows


@serialized_write
def preserve_repaired_grants(kb, plan):
    """Carry valid grants through lint's own title/type repairs only."""
    if not plan.replacements or not map_path(kb).exists():
        return
    mapping = load_map(kb)
    changed = False
    for page in mapping.keys() & plan.replacements.keys():
        old, new = plan.originals[page], plan.replacements[page]
        _, before, body, error = split_frontmatter(old, '0.3')
        _, after, new_body, new_error = split_frontmatter(new, '0.3')
        if error or new_error or body != new_body:
            continue
        # The repair planner has already checked the round trip, including aliases.
        for field in ('type', 'title'):
            before.pop(field, None)
            after.pop(field, None)
        if before != after or checked_path(kb, page, 'wiki').read_bytes() != new.encode():
            continue
        for uri, grant in mapping[page]['sources'].items():
            try:
                if not declared(before, uri) or grant_error(kb, page, uri, grant, old.encode()):
                    continue
            except (ValueError, OSError):
                continue
            grant['sha256'] = hashlib.sha256(new.encode()).hexdigest()
            changed = True
    if changed:
        save_map(kb, mapping)
