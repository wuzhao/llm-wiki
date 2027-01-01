"""Small per-library review store; lint reads it without creating files."""
import hashlib
import json
from pathlib import Path

from wiki_io import atomic_write_text, serialized_write
from wiki_reviews import validate_reviews


def default_review_path(kb):
    kb = Path(kb).resolve()
    key = hashlib.sha256(str(kb).encode()).hexdigest()
    return kb.parent / '.llm-wiki-reviews' / key / 'reviews.json'


def read_store(path, kb, *, rebind=False):
    path = Path(path)
    data = json.loads(path.read_text(encoding='utf-8'))
    records = validate_reviews(data)
    owner = data.get('knowledge_base')
    target = str(Path(kb).resolve())
    if rebind:
        if not isinstance(owner, str) or not Path(owner).is_absolute() or owner == target:
            raise ValueError('重绑须提供带原知识库绝对路径的搬迁前记录')
        if path.is_symlink() or path.resolve().is_relative_to(target) or path.resolve() == default_review_path(kb).resolve():
            raise ValueError('重绑须使用独立的库外原记录')
        print(f'复核记录重绑校验: {owner} → {target}')
    elif owner not in (None, target):
        raise ValueError(f'复核记录属于其他知识库: {owner} → {target}，确认搬迁后加 --rebind-reviews')
    return records


@serialized_write
def save_store(kb, records, previous, *, rebind=False):
    from wiki_upgrade import guard
    guard(kb, write=True, paths=[r["page"] for r in records], operation="review-write")
    path = default_review_path(kb)
    # Reject symlinked ancestors before creating directories or replacing files.
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('默认复核路径不能经过符号链接')
    if path.resolve().is_relative_to(Path(kb).resolve()):
        raise ValueError('复核记录必须在知识库之外')
    existing = read_store(path, kb) if path.exists() else []
    merged = {r['id']: r for r in [*existing, *previous]}
    # Pending candidates never overwrite a completed decision.
    for record in records:
        if record['status'] != 'pending':
            if rebind and record['id'] in merged:
                # A moved copy must not replace a decision made at the destination.
                continue
            merged[record['id']] = record
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps({'version': 1, 'knowledge_base': str(Path(kb).resolve()),
                                      'records': list(merged.values())}, ensure_ascii=False, indent=2) + '\n')
    return path
