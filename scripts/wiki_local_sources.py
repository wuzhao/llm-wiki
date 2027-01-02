"""Local evidence grants live outside the portable bundle, one per page and URI."""
import hashlib
import json
from pathlib import Path

from wiki_config import SchemaError, resolve_within
from wiki_io import atomic_write_text, serialized_write
from wiki_metadata import split_frontmatter

PREFIX = 'urn:llm-wiki:source:'


def source_uri(relative):
    return PREFIX + hashlib.sha256(relative.encode('utf-8')).hexdigest()


def map_path(kb):
    from wiki_upgrade import system_path
    return system_path(kb, 'local-sources.json')


def canonical(relative, root):
    path = Path(relative)
    if (path.is_absolute() or '..' in path.parts or path.parts[:1] != (root,)
            or path.suffix != '.md' or any(part.startswith('.') for part in path.parts)):
        raise SchemaError(f'需要 {root}/ 下的 Markdown 相对路径')
    return path.as_posix()


def checked_path(kb, relative, root):
    relative = canonical(relative, root)
    path = resolve_within(kb, relative)
    if path.relative_to(Path(kb).resolve()).as_posix() != relative or relative.startswith('raw/assets/'):
        raise SchemaError('关联路径越界或经过符号链接')
    if not path.is_file():
        raise SchemaError(f'文件不存在: {relative}')
    return path


def load_map(kb):
    from wiki_upgrade import check_format, sync_copies
    path = map_path(kb)
    conflicts = sync_copies(path)
    if conflicts:
        raise SchemaError('本地授权存在同步冲突: ' + ', '.join(conflicts))
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise SchemaError('本地来源映射无法解析') from exc
    if not isinstance(data, dict):
        raise SchemaError('本地来源映射必须为对象')
    result = {}
    for key, entry in data.items():
        page = canonical(key, 'wiki')
        if page in result or not isinstance(entry, dict) or not isinstance(entry.get('sources'), dict):
            raise SchemaError(f'本地来源映射重复或格式无效: {key}')
        check_format(entry, f'{path.name} {key}')
        # A legacy page digest belongs only to the grants that existed at that time.
        for uri, grant in entry['sources'].items():
            if isinstance(grant, str):
                grant = entry['sources'][uri] = {'raw': grant, 'sha256': entry.get('sha256')}
            if not isinstance(grant, dict) or not isinstance(grant.get('raw'), str):
                raise SchemaError(f'本地来源条目无效: {key}')
        entry.pop('sha256', None)
        result[page] = entry
    return result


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
    from wiki_upgrade import guard
    from okf_metadata import bundle_version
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


def grant_error(kb, page, uri, grant, content=None):
    if grant is None:
        return '本地来源未登记'
    raw = grant['raw']
    if source_uri(raw) != uri:
        return '本地来源 URI 与登记路径不匹配'
    if content is None:
        content = checked_path(kb, page, 'wiki').read_bytes()
    if grant.get('sha256') != hashlib.sha256(content).hexdigest():
        return '页面已修改，本地来源授权过期'
    checked_path(kb, raw, 'raw')
    return None


def resolve_local(kb, page, uri):
    if not uri.startswith(PREFIX):
        return None
    try:
        page = canonical(page, 'wiki')
        grant = load_map(kb).get(page, {}).get('sources', {}).get(uri)
        error = grant_error(kb, page, uri, grant)
        if not error:
            return {'relative': grant['raw'], 'fragment': ''}
    except (ValueError, OSError) as exc:
        error = str(exc)
    return {'relative': None, 'grant_error': error}


class LocalSourceResolver:
    """One mapping read and validation per explicitly bounded read-only scan."""
    def __init__(self, kb):
        self.kb = kb
        self.mapping = None
        self.error = None
        self.loaded = False
        self.results = {}

    def resolve(self, page, uri):
        if not uri.startswith(PREFIX):
            return None
        key = (page, uri)
        if key not in self.results:
            try:
                if not self.loaded:
                    self.loaded = True
                    try:
                        self.mapping = load_map(self.kb)
                    except (ValueError, OSError) as exc:
                        self.error = str(exc)
                if self.error is not None:
                    result = {'relative': None, 'grant_error': self.error}
                else:
                    page = canonical(page, 'wiki')
                    grant = self.mapping.get(page, {}).get('sources', {}).get(uri)
                    error = grant_error(self.kb, page, uri, grant)
                    result = ({'relative': None, 'grant_error': error} if error else
                              {'relative': grant['raw'], 'fragment': ''})
            except (ValueError, OSError) as exc:
                result = {'relative': None, 'grant_error': str(exc)}
            self.results[key] = result
        return dict(self.results[key])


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
