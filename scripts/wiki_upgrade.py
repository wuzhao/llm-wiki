"""Per-library upgrade receipts. Inspection never writes or executes manifest data."""
import hashlib
from functools import lru_cache
import json
import os
from pathlib import Path
import sys

from wiki_config import SchemaError, skill_version
from wiki_io import atomic_write_text
from wiki_rule_fingerprint import checker_fingerprint

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def system_path(kb, name, create=False):
    if Path(name).name != name or name in ('', '.', '..'):
        raise SchemaError('系统文件名必须是单一路径组件')
    base = Path(kb).absolute()
    if base.is_symlink():
        raise SchemaError('知识库根目录不能是符号链接')
    base = base.resolve()
    path = base / '.llm-wiki' / name
    if path.is_symlink() or path.parent.is_symlink():
        raise SchemaError('系统路径不得经过符号链接')
    if not path.resolve().is_relative_to(base.resolve()):
        raise SchemaError('系统路径越界')
    if create:
        path.parent.mkdir(exist_ok=True)
    return path


@lru_cache(maxsize=8)
def installed_rules(manifest_hash):
    return checker_fingerprint()


def installation():
    from release_checks import check_installation
    check_installation(ROOT)
    return {'installed_version': skill_version(), 'installation': str(ROOT),
            'rules': installed_rules(digest(ROOT / 'references/installation.json')),
            'compatibility_hash': digest(ROOT / 'references/review-compatibility.json')}


def step_definition(step):
    return hashlib.sha256(json.dumps(step, sort_keys=True).encode()).hexdigest()


def ordered_steps():
    version = tuple(map(int, skill_version().split('.')))
    return [step for v, entry in sorted(load_manifest()['versions'].items(),
            key=lambda item: tuple(map(int, item[0].split('.'))))
            if tuple(map(int, v.split('.'))) <= version for step in entry.get('steps', [])]


def inspect(kb):
    result = {'baseline': 'unknown', 'blocked_operations': [], 'pending': [], 'scope_status': 'not-scanned; use --write-path',
              'next': 'Run upgrade_check.py KB --deep for a read-only preview'}
    try:
        result.update(installation())
        path = system_path(kb, 'upgrade-state.json')
        state = json.loads(path.read_text()) if path.exists() else {}
        result['baseline'] = state.get('completed_version', 'unknown')
        if result['baseline'] != 'unknown' and tuple(map(int, result['baseline'].split('.'))) > tuple(map(int, result['installed_version'].split('.'))):
            result['blocked_operations'] = ['write']
            result['reason'] = '版本回退，请显式恢复完整安装后重新检查'
        else:
            for step in ordered_steps():
                previous = state.get('steps', {}).get(step['id'], {})
                changed = previous.get('definition') != step_definition(step)
                if step['scope'] == 'reviews':
                    changed |= any(state.get(k) != result[k] for k in ('rules', 'compatibility_hash'))
                if changed or previous.get('status') not in ('verified', 'not-applicable'):
                    result['pending'].append(step['id'])
            aliases = {alias: step['id'] for step in ordered_steps() for alias in step.get('aliases', [])}
            result['pending'] = sorted(set(result['pending'] + [aliases.get(p, p) for p in state.get('pending', [])]))
    except (OSError, ValueError, KeyError, TypeError, SchemaError) as exc:
        result['blocked_operations'] = ['write']
        result['reason'] = str(exc)
    try:
        manifest = json.loads((ROOT / 'references/migrations.json').read_text())
        result['ordered_steps'] = [step['id'] for version, entry in sorted(manifest['versions'].items(), key=lambda item: tuple(map(int, item[0].split('.')))) for step in entry.get('steps', [])]
    except (OSError, ValueError, KeyError):
        result['ordered_steps'] = []
    return result


def guard(kb, write=False, paths=(), operation="content-write", repair=False):
    result = inspect(kb)
    if result.get('reason') or result['pending']:
        print('llm-wiki: upgrade diagnostics available: upgrade_check.py KB --deep', file=sys.stderr)
    if write and 'write' in result['blocked_operations']:
        raise SchemaError(result.get('reason', '升级阻断写入'))
    if write and paths:
        affected = affected_writes(kb, paths, operation)
        result['affected_writes'] = affected
        if affected and not repair:
            raise SchemaError('升级阻断受影响写入: ' + ', '.join(affected) +
                              '；运行 upgrade_check.py KB --deep；显式授权修复可用 upgrade-repair 入口')
    return result


def save_receipt(kb, results, pending):
    current = installation()
    path = system_path(kb, 'upgrade-state.json', create=True)
    old = json.loads(path.read_text()) if path.exists() else {}
    state = {**current, 'completed_version': old.get('completed_version', 'unknown'),
             'steps': {key: {k: v for k, v in value.items() if k != 'applicable'} if isinstance(value, dict) else value
                       for key, value in results.items()}, 'pending': pending}
    if not pending:
        state['completed_version'] = current['installed_version']
    text = json.dumps(state, ensure_ascii=False, indent=2) + '\n'
    if not path.exists() or path.read_text() != text:
        atomic_write_text(path, text)
    return state


def load_manifest(root=None):
    root = Path(root) if root else ROOT
    data = json.loads((root / 'references/migrations.json').read_text())
    if data.get('format') != 2:
        raise ValueError('未知迁移清单格式')
    ids = set()
    contracts = {'compare-html': ('html', ['content-write']),
                 'verify-existing-reviews': ('reviews', []),
                 'initialize-state': ('state', [])}
    for version, entry in data['versions'].items():
        import re
        if not re.fullmatch(r'\d+\.\d+\.\d+', version):
            raise ValueError('无效迁移版本')
        for step in entry.get('steps', []):
            for key, value in data.get('defaults', {}).items():
                if key not in ('prerequisites', 'acceptance', 'agent_next'):
                    raise ValueError('未知迁移默认字段')
                step.setdefault(key, value)
            expected = contracts.get(step['action'])
            if (not expected or step['id'] in ids or step['scope'] != expected[0]
                    or step['check'] != expected[0] or step['blocks'] != expected[1]
                    or step['prerequisites'] != ['structure-valid']
                    or step['acceptance'] != 'verified-or-not-applicable'
                    or step['applies_when'] != {'condition': 'baseline-or-input-change', 'before': version}):
                raise ValueError('未知或矛盾迁移条件、动作或验收契约')
            ids.add(step['id'])
    return data


def affected_writes(kb, paths, operation='content-write'):
    """Inspect only the planned pages and their transitive source dependencies."""
    from wiki_config import resolve_within
    from wiki_metadata import split_frontmatter
    from html_markdown import ArticleTextParser
    base = Path(kb).resolve()
    manifest = load_manifest()
    from okf_metadata import bundle_version
    version = bundle_version(base)
    if version not in ('0.2', '0.3'):
        raise SchemaError('不支持的 okf_version，未使用旧版路径回退')
    target_index = None
    if version == '0.3':
        from wiki_links import build_target_index
        from wiki_config import load_schema
        target_index = build_target_index(base, load_schema())
    if not any(operation in step['blocks'] for entry in manifest['versions'].values()
               for step in entry.get('steps', [])):
        return []
    def affected(relative, seen):
        path = resolve_within(base, relative)
        relative = path.relative_to(base).as_posix()
        if relative in seen or not path.is_file():
            return False
        seen.add(relative)
        if path.suffix != '.md':
            return False
        _, meta, body, error = __import__('wiki_metadata').split_frontmatter(path.read_text(), version if relative.startswith('wiki/') else '0.2')
        html = (version != '0.3' or relative.startswith('raw/')) and ('html' in str(meta.get('source_media_type', '')) or str(meta.get('source_snapshot', '')).endswith(('.html', '.htm')))
        if html:
            try:
                original = resolve_within(base, meta['source_snapshot'])
                data = original.read_bytes()
                if digest(original) != meta.get('source_snapshot_sha256'):
                    return True
                parser = ArticleTextParser(meta.get('resolved_url', meta.get('source_url', '')))
                parser.feed(data.decode(meta.get('source_encoding', 'utf-8')))
                if parser.text().strip() != body.strip():
                    return True
            except (OSError, ValueError, KeyError):
                return True
        sources = meta.get('sources', [])
        if isinstance(sources, dict) and version == '0.3':
            sources = [sources]
        for source in sources if isinstance(sources, list) else []:
            source = source.get('resource', source.get('path', source.get('file', ''))) if isinstance(source, dict) else source
            if isinstance(source, str) and source:
                if version == '0.3' and relative.startswith('wiki/'):
                    from wiki_local_sources import resolve_local
                    from wiki_links import resolve_standard_link
                    result = resolve_local(base, relative, source)
                    if result is None:
                        result = resolve_standard_link(relative, source, target_index)
                    target_relative = result.get('relative')
                    if target_relative and affected(target_relative, seen):
                        return True
                else:
                    target = (path.parent / source).resolve()
                    if not target.is_relative_to(base):
                        raise SchemaError('来源路径越界')
                    if affected(target.relative_to(base).as_posix(), seen):
                        return True
        return False
    return [str(p) for p in paths if affected(str(p), set())]
