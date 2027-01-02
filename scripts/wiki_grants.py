"""Read-only local grant validation shared by scans and write protection."""
import hashlib
import json
from pathlib import Path

from wiki_config import SchemaError, resolve_within
from wiki_storage import check_format, sync_copies, system_path

PREFIX = 'urn:llm-wiki:source:'


def source_uri(relative):
    return PREFIX + hashlib.sha256(relative.encode('utf-8')).hexdigest()


def map_path(kb):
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
    """Single-use lookup so later calls always see updated grants."""
    return LocalSourceResolver(kb).resolve(page, uri)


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
