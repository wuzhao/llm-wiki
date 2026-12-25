"""Deterministic bilingual retrieval probes. Invoke once per checkout with --root."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time

# Use curated targets, shared distractors and negatives, not the search engine's own scores.
CASES = [
    (['延后提交'], ['queue']), (['离线提交'], ['queue']),
    (['Deferred Commit'], ['queue']), (['cache invalidation'], ['cache']),
    (['缓存失效'], ['cache']), (['TTL'], ['ttl']),
    (['time to live'], ['ttl']), (['数据持久化'], ['durability']),
    (['恢复策略'], ['recovery']), (['Cold Start'], ['boot']),
    (['离线暂存'], ['queue']), (['Legacy Queue'], ['queue']),
    (['分片阈值'], ['storage']), (['冲突处理'], ['merge']),
    (['压测结论'], ['field', 'lab']), (['cache invalidation', 'TTL'], ['cache', 'ttl']),
    (['stable'], []), (['sha256'], []), (['2026'], []),
    (['status'], []), (['Mars rover'], []), (['量子纠错'], []),
]


def corpus(base, size):
    folder = base / 'wiki/concepts'
    folder.mkdir(parents=True)
    rows = ['---', 'okf_version: "0.3"', '---', '# 知识库索引', '## 概念']

    def note(key, title, body, **metadata):
        filename = key + '.md'
        fields = dict(title=title, type='concept', generated={'by': 'bench/1', 'at': '2026-01-01'},
                      status='stable', body_sha256='a' * 64, description='技术笔记')
        fields.update(metadata)
        header = json.dumps(fields, ensure_ascii=False)
        (folder / filename).write_text(f'---\n{header}\n---\n{body}\n', encoding='utf-8')
        rows.append(f'- [{title}](/concepts/{filename})：{fields["description"]}')

    note('queue', '延后提交', '离线时入队。', aliases=['离线提交', 'Deferred Commit'])
    note('old', '离线暂存', '旧操作。', status='deprecated', superseded_by='queue.md', aliases=['Legacy Queue'])
    note('cache', 'Cache Invalidation', '更新后应使缓存失效。', aliases=['缓存失效'])
    note('ttl', '生存时间', '缓存项的有效期。', aliases=['TTL', 'Time to Live'])
    note('durability', '日志落盘', '断电后的可恢复性。', tags=['数据持久化'])
    note('recovery', '恢复手册', '## 恢复策略\n\n校验后恢复。')
    note('boot', '启动流程', '初次启动先加载配置。', description='Cold Start diagnostics')
    note('storage', '存储配置', '分片阈值由配置决定。')
    note('merge', '版本合并', '冲突处理需人工确认。')
    note('field', '现场记录', '压测结论为延迟上升。')
    note('lab', '实验室记录', '压测结论为延迟降低。')
    for i in range(size - 11):
        mention = ['延后提交', 'TTL', 'cache invalidation', '恢复策略', 'Cold Start', '数据持久化',
                   '离线提交', 'Deferred Commit', 'time to live', '缓存失效'][i % 10]
        note(f'a{i:04}', f'操作笔记 {i}', '仅顺带提及 ' + mention + '。')
    index = '\n'.join(rows) + '\n'
    (base / 'wiki/index.md').write_text(index, encoding='utf-8')
    return len(index)


def measure(base, schema, session_class, repeats):
    times, ranks, negatives, batches, first_chars = [], [], [], [], []
    for query, expected in CASES:
        for _ in range(repeats):
            start = time.perf_counter()
            session = session_class(base, schema, query)
            response = session.page(0, schema['limits']['max_query_read_pages'])
            times.append((time.perf_counter() - start) * 1000)
        if response['read_errors']:
            raise ValueError(response['read_errors'])
        paths = [Path(hit['path']).stem for hit in session.results]
        first_chars.append(len(json.dumps(response, ensure_ascii=False)))
        if not expected:
            negatives.append(len(paths))
            continue
        positions = [paths.index(key) + 1 if key in paths else None for key in expected]
        ranks.append(positions)
        if all(positions):
            batches.append(1 + (max(positions) - 1) // schema['limits']['max_query_read_pages'])
    return dict(positive=len(ranks), top1_hits=sum(1 in row for row in ranks),
                recall_at_5=round(statistics.mean(sum(bool(p and p <= 5) for p in row) / len(row)
                                                   for row in ranks), 3),
                all_targets_at_5=sum(all(p and p <= 5 for p in row) for row in ranks),
                missed_queries=len(ranks)-len(batches), negative=len(negatives),
                false_positive_queries=sum(bool(n) for n in negatives), noise_hits=sum(negatives),
                max_batches_if_found=max(batches, default=None), mean_first_json_chars=round(statistics.mean(first_chars)),
                median_ms=round(statistics.median(times), 2), ranks=ranks)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--size', type=int, default=100)
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    if args.size < 11 or args.repeats < 1:
        parser.error('require size >= 11 and repeats >= 1')
    sys.path.insert(0, str(args.root.resolve() / 'scripts'))
    from search_wiki import SearchSession
    from wiki_config import load_schema
    with tempfile.TemporaryDirectory() as directory:
        kb = Path(directory).resolve()
        chars = corpus(kb, args.size)
        print(json.dumps(dict(pages=args.size, index_chars=chars,
                              **measure(kb, load_schema(), SearchSession, args.repeats))))
