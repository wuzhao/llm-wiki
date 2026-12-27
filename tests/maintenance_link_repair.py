"""Exercise preview, repair, grant expiry and explicit renewal in an isolated bundle."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'tests')]
from kb_fixture import page
from init_wiki import initialize_kb
from wiki_local_sources import bind, map_path, resolve_local, source_uri


def run(kb, *args):
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/lint_wiki.py'), str(kb), *args],
                            text=True, capture_output=True)
    return result.returncode, result.stdout + result.stderr


def exercise():
    with tempfile.TemporaryDirectory() as directory:
        kb = initialize_kb(Path(directory) / 'kb')
        raw = 'raw/a.md'
        (kb / raw).write_text(page('source-material', 'Raw', 'The source describes navigation.'))
        uri = source_uri(raw)
        summary, target = 'wiki/summaries/a.md', 'wiki/concepts/target.md'
        original = page('source-summary', 'Summary', '## 摘要\n\n[Nav](target.md#Anchor)\n\n## 关键要点\n\nNavigation.', sources=[{'resource': uri}])
        (kb / summary).write_text(original)
        (kb / target).write_text(page('concept', 'Target', '# Anchor\n\nNavigation.', sources=[{'resource': uri}]))
        for relative in (summary, target):
            bind(kb, relative, raw)
        grant_bytes = map_path(kb).read_bytes()
        preview, output = run(kb, '--fix', '--dry-run', '--details', '--fail-on', 'error')
        assert preview == 1 and '正文链接修复将使本地来源授权过期' in output
        assert (kb / summary).read_text() == original and map_path(kb).read_bytes() == grant_bytes
        fixed, output = run(kb, '--fix', '--details', '--fail-on', 'error')
        assert fixed == 1 and '正文链接修复将使本地来源授权过期' in output
        expected = original.replace('](target.md#Anchor)', '](../concepts/target.md#Anchor)')
        assert (kb / summary).read_text() == expected
        assert map_path(kb).read_bytes() == grant_bytes
        assert '过期' in resolve_local(kb, summary, uri)['grant_error']
        expired, output = run(kb, '--fail-on', 'error')
        assert expired == 1 and '过期' in output
        # The exact diff above was checked before renewing this source explicitly.
        bind(kb, summary, raw, renew=True)
        renewed, output = run(kb, '--fail-on', 'error')
        assert renewed == 0, output
        return {'preview': preview, 'fix': fixed, 'expired': expired, 'renewed': renewed,
                'grant_unchanged_by_repair': True, 'exact_body_diff_checked': True}


if __name__ == '__main__':
    print(json.dumps(exercise()))
