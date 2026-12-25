"""OKF 0.3 lifecycle signals, independent of evidence review decisions."""
import datetime as dt
import re


def timestamp(value):
    if isinstance(value, dt.datetime):
        return value.astimezone(dt.timezone.utc) if value.tzinfo is not None else None
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time.min, dt.timezone.utc)
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return dt.datetime.combine(dt.date.fromisoformat(value), dt.time.min, dt.timezone.utc)
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})', value):
            return None
        return dt.datetime.fromisoformat(value.upper().replace('Z', '+00:00')).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def valid_actor(value):
    # The identifier is opaque, including for unknown non-human schemes.
    return isinstance(value, str) and bool(re.fullmatch(r'[^\s:/]+[:/]\S(?:.*\S)?', value))


def signals(metadata, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    generated = metadata.get('generated')
    changed = timestamp(generated.get('at')) if isinstance(generated, dict) else None
    events = metadata.get('verified', [])
    if isinstance(events, dict):
        events = [events]
    valid, errors = [], []
    if not isinstance(events, list):
        events = []
        errors.append('verified 必须为映射或数组')
    for event in events:
        if not isinstance(event, dict) or not valid_actor(event.get('by')) or timestamp(event.get('at')) is None:
            errors.append('verified 事件需要有效的 by（名称/版本或方案:标识）和 at')
            continue
        at = timestamp(event['at'])
        if changed is None or at >= changed:
            valid.append(event)
    if generated is not None and (not isinstance(generated, dict) or changed is None):
        errors.append('generated.at 不是有效的带时区时间或纯日期')
        valid = []
    tier = 'unverified'
    if valid:
        tier = 'human-reviewed' if any(e['by'].startswith('human:') for e in valid) else 'machine-confirmed'
    fresh = None
    if 'stale_after' in metadata:
        stale = timestamp(metadata['stale_after'])
        fresh = stale is not None and now < stale
        if stale is None:
            errors.append('stale_after 无效，不能视作新鲜')
    status = metadata.get('status', 'stable')
    return {'trust': tier, 'effective_verified': valid, 'fresh': fresh,
            'current': status in ('stable', 'draft'), 'status': status, 'errors': errors}


INACTIVE_REPLACEMENT = 'superseded_by 仅对 deprecated 页面生效'


def replacement_problem(metadata):
    value = metadata.get('superseded_by')
    if value in (None, '', []):
        return None
    if not isinstance(value, str) or not value.strip() or value.lstrip().startswith(('#', '?')):
        return 'superseded_by 需要一个替代页面路径'
    if metadata.get('status') != 'deprecated':
        return INACTIVE_REPLACEMENT
    return None


def lifecycle_errors(documents, resolve):
    errors, edges = {}, {}
    for path, document in documents.items():
        target = document['metadata'].get('superseded_by')
        if target in (None, '', []):
            continue
        problem = replacement_problem(document['metadata'])
        if problem:
            errors.setdefault(path, []).append(problem)
            continue
        result = resolve(path, target)
        relative = result.get('relative')
        if relative not in documents or result.get('external'):
            errors.setdefault(path, []).append('superseded_by 目标不存在或越界')
        else:
            edges.setdefault(path, []).append(relative)
    for start in edges:
        seen = set()
        stack = [(start, frozenset())]
        while stack:
            node, active = stack.pop()
            if node in active:
                errors.setdefault(start, []).append('superseded_by 存在循环')
                break
            if node in seen:
                continue
            seen.add(node)
            stack.extend((target, active | {node}) for target in edges.get(node, []))
    return errors
