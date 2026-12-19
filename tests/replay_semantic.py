"""Stage fixed source inputs for an Agent replay; never generate knowledge pages."""
import argparse
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

from kb_fixture import ROOT, initialize_kb


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kb_dir', type=Path)
    parser.add_argument('--step', type=int, choices=(1, 2, 3), required=True)
    args = parser.parse_args()
    if args.step == 1:
        initialize_kb(args.kb_dir)
    # Only source material enters ingest. Questions/expected answers stay outside KB.
    source = json.loads((ROOT / 'tests/fixtures/semantic-replay.json').read_text())['sources'][args.step - 1]
    inputs = ['--url', 'data:text/html;charset=utf-8,' + urllib.parse.quote(source['html'])] if 'html' in source else ['--text', source['text']]
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/ingest_raw.py'), str(args.kb_dir.resolve()),
        *inputs, '--title', source['title'], '--source-id', source['id']], capture_output=True, text=True)
    if result.stderr:
        print(result.stderr, file=sys.stderr, end='')
    if result.returncode:
        return result.returncode
    raw = Path(result.stdout.strip())
    print(raw.relative_to(args.kb_dir.resolve()))
    print(raw.read_text())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
