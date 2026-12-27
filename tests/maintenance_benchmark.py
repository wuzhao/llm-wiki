"""Reproducible OKF 0.3 maintenance benchmark; no timing assertions in CI.

Run with --roots BASELINE CURRENT, using one interpreter and alternating order.
All generated bundles and external source grants are temporary.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time


def corpus(root, counts):
    sys.path.insert(0, str(root / 'scripts'))
    from init_wiki import initialize_kb
    from wiki_local_sources import source_uri, save_map
    from kb_fixture import page
    from wiki_metadata import content_sha256
    kb = initialize_kb(Path(tempfile.mkdtemp()) / 'kb')
    raw_count, summaries, concepts, entities, versions = counts
    for i in range(raw_count):
        for version in range(versions):
            raw_body = f'Source {i}, revision {version}.\n' + '\n'.join(f'Observed {j + 100} people.' for j in range(20))
            metadata = dict(source_id=f'bench-{i}', source_version=version + 1,
                            resource=f'https://example.test/{i}', content_sha256=content_sha256(raw_body))
            if version:
                metadata['supersedes'] = f'raw/r{i}-v{version - 1}.md'
            (kb / f'raw/r{i}-v{version}.md').write_text(page('source-material', f'Raw {i}',
                raw_body, **metadata))
    mapping, links = {}, {}
    for folder, kind, count in [('summaries', 'source-summary', summaries), ('concepts', 'concept', concepts), ('entities', 'entity', entities)]:
        for i in range(count):
            relative = f'wiki/{folder}/p{i}.md'
            raw = f'raw/r{i % raw_count}-v{versions - 1}.md'
            uri = source_uri(raw)
            body = '# Evidence\n\n' + '\n\n'.join(f'Observed {j + 100} people.[^s]' for j in range(20)) + f'\n\n[^s]: [{uri}]({uri})'
            text = page(kind, f'{folder} {i}', body, sources=[{'id': 's', 'resource': uri}])
            (kb / relative).write_text(text)
            mapping[relative] = {'sources': {uri: {'raw': raw, 'sha256': hashlib.sha256(text.encode()).hexdigest()}}}
            section = {'summaries': '素材来源', 'concepts': '概念', 'entities': '实体'}[folder]
            links.setdefault(section, []).append(f'- [{folder} {i}](/{folder}/p{i}.md)')
    index = kb / 'wiki/index.md'
    text = index.read_text()
    for section, rows in links.items():
        text = text.replace(f'## {section}\n', f'## {section}\n\n' + '\n'.join(rows) + '\n')
        label = '素材' if section == '素材来源' else section
        text = text.replace(f'{label}: 0', f'{label}: {len(rows)}')
    index.write_text(text)
    save_map(kb, mapping)
    return kb


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--roots', nargs=2, type=Path, required=True)
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--samples', nargs='+', default=['100', '500', 'mixed', 'dense', 'history'])
    args = p.parse_args()
    samples = {'100': (50, 25, 15, 10, 1), '500': (250, 125, 75, 50, 1),
               'mixed': (500, 250, 150, 100, 1), 'dense': (1000, 1000, 0, 0, 1),
               'history': (200, 200, 0, 0, 5)}
    for name in args.samples:
        kb = corpus(args.roots[1].resolve(), samples[name])
        try:
            validation = subprocess.run([sys.executable, str(args.roots[1] / 'scripts/lint_wiki.py'),
                                         str(kb), '--fail-on', 'error'], capture_output=True)
            if validation.returncode:
                raise RuntimeError('Invalid benchmark fixture: ' + validation.stdout.decode() + validation.stderr.decode())
            results = {}
            for operation, command in [('single', ['lint_wiki.py', '--lint-files', 'wiki/summaries/p0.md']),
                                       ('full', ['lint_wiki.py']), ('synthesis', ['synthesis_wiki.py'])]:
                times, codes, outputs = [[], []], [[], []], [[], []]
                for repeat in range(args.repeats):
                    for which in ([0, 1] if repeat % 2 == 0 else [1, 0]):
                        start = time.perf_counter()
                        run = subprocess.run([sys.executable, str(args.roots[which] / 'scripts' / command[0]), str(kb), *command[1:]], capture_output=True)
                        times[which].append(time.perf_counter() - start)
                        codes[which].append(run.returncode)
                        outputs[which].append(hashlib.sha256(run.stdout).hexdigest())
                        if run.returncode:
                            raise RuntimeError(run.stderr.decode() + run.stdout.decode()[-2000:])
                medians = [statistics.median(t) for t in times]
                results[operation] = {'seconds': medians, 'reduction': 1 - medians[1] / medians[0], 'exit_codes': codes, 'diagnostics_equal': len(set(outputs[0] + outputs[1])) == 1}
            print(json.dumps({'sample': name, 'interpreter': sys.executable, 'results': results}), flush=True)
        finally:
            import shutil
            shutil.rmtree(kb.parent)


if __name__ == '__main__':
    main()
