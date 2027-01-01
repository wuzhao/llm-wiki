#!/usr/bin/env python3
"""Rebind existing whole-file reviews only after proving their old identities."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from wiki_config import resolve_within
from wiki_io import atomic_write_text, serialized_write
from wiki_metadata import split_frontmatter
from wiki_reviews import (compatible_review_rules, dependency_fingerprint, digest, legacy_review_rules,
                          load_reviews, review_id)


# Last whole-file checker (c608c7f). Its exact aliases also used whole-file hashes.
WHOLE_FILE_RULES = 'aeb49a5af430b2c978757b63b283c1407fa3f55b30629c3f8a634d579c0e3c9c'
LOCATION = ('page', 'claim', 'kind', 'context', 'line')


def whole_file_record(record, originals):
    """Distinguish old identities from modern records using a compatible rule alias."""
    if record.get('rules') not in {WHOLE_FILE_RULES, *compatible_review_rules(WHOLE_FILE_RULES)}:
        return False
    identity = {k: record.get(k) for k in (*LOCATION, 'dependencies', 'rules')}
    deps = identity['dependencies']
    return (digest(json.dumps(identity, ensure_ascii=False, sort_keys=True)) == record['id']
            and bool(deps) and all(path in originals and digest(originals[path]) == expected
                                   for path, expected in deps.items()))


def rebind(kb, records, candidates):
    by_location = {}
    for candidate in candidates:
        location = tuple(candidate[k] for k in LOCATION)
        by_location.setdefault(location, []).append(candidate)
    fingerprints = {}
    allowed = {WHOLE_FILE_RULES, *compatible_review_rules(WHOLE_FILE_RULES)}
    result = []
    for record in records:
        location = tuple(record[k] for k in LOCATION)
        identity = {k: record[k] for k in (*LOCATION, 'dependencies', 'rules')}
        if record['rules'] not in allowed or digest(json.dumps(identity, ensure_ascii=False, sort_keys=True)) != record['id']:
            raise ValueError(f"旧身份或规则不匹配: {record['id']}")
        old = record['dependencies']
        matches = [c for c in by_location.get(location, []) if c['dependencies'].keys() == old.keys()]
        if len(matches) != 1:
            raise ValueError(f"当前候选或来源范围不匹配: {record['page']}:{record['line']}")
        candidate, = matches
        if 'review_policy' in record and record['category'] != candidate['category']:
            raise ValueError(f"复核类别不匹配: {record['id']}")
        for path, expected in old.items():
            if path not in fingerprints:
                text = resolve_within(kb, path).read_bytes().decode('utf-8')
                parsed = split_frontmatter(text)
                preamble = text.count('\n', 0, len(text) - len(parsed[2]))
                fingerprints[path] = digest(text), dependency_fingerprint(text, parsed), preamble
            before, after, _ = fingerprints[path]
            if before != expected or after != candidate['dependencies'][path]:
                raise ValueError(f"依赖指纹失配: {path}（{record['id']}）")
        rules = candidate['rules']
        if 'review_policy' not in record:
            if record['rules'] not in legacy_review_rules() or record['rules'] not in compatible_review_rules(rules):
                raise ValueError('旧协议记录缺少已批准的规则映射')
            rules = record['rules']
        identity.update(rules=rules, dependencies=candidate['dependencies'])
        key = review_id(identity, record['line'] - fingerprints[record['page']][2])
        result.append({**record, 'id': key, 'rules': rules, 'dependencies': identity['dependencies']})
    return result


@serialized_write
def migrate(kb, path):
    from wiki_upgrade import guard
    guard(kb, write=True)
    kb = kb.resolve()
    if path.is_symlink() or path.resolve().is_relative_to(kb):
        raise ValueError('复核文件须为知识库外的普通文件')
    original = path.read_bytes()
    data = json.loads(original)
    load_reviews(path)
    lint = [sys.executable, str(Path(__file__).with_name('lint_wiki.py')), str(kb)]
    with tempfile.TemporaryDirectory() as directory:
        template = Path(directory) / 'template.json'
        subprocess.run([*lint, '--review-template', str(template)], check=True, stdout=subprocess.DEVNULL)
        data['records'] = rebind(kb, data['records'], load_reviews(template))
        payload = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
        staged = Path(directory) / 'migrated.json'
        staged.write_text(payload, encoding='utf-8')
        verified = Path(directory) / 'verified.json'
        subprocess.run([*lint, '--review-file', str(staged), '--review-template', str(verified)],
                       check=True, stdout=subprocess.DEVNULL)
        statuses = {r['id']: r['status'] for r in load_reviews(verified)}
        if any(statuses.get(r['id']) != r['status'] for r in data['records']):
            raise ValueError('迁移后有记录未通过 lint 复用校验')
    if path.read_bytes() != original:
        raise ValueError('复核文件已被修改，请重新迁移')
    backup = path.with_name(path.name + '.pre-body.bak')
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), 'wb') as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())
    if path.read_bytes() != original:
        raise ValueError(f'备份期间复核文件已变化，已保留备份 {backup}')
    atomic_write_text(path, payload)
    print(f"已迁移 {len(data['records'])} 条记录，备份 {backup}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb', type=Path)
    parser.add_argument('review_file', type=Path)
    args = parser.parse_args()
    try:
        migrate(args.kb, args.review_file)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'迁移失败：{exc}\n')
