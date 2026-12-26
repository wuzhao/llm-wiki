"""Render a fresh knowledge base from the shipped schema and templates."""
import datetime
import errno
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import yaml

from init_wiki import initialize_kb as initialize_current_kb


def skill_python(skill):
    """Use the legacy interpreter for unpacking and running archived releases."""
    if skill == ROOT:
        return sys.executable
    legacy = os.environ.get('LLM_WIKI_LEGACY_PYTHON')
    if legacy:
        return legacy
    if sys.version_info >= (3, 12):
        return sys.executable
    python = shutil.which('python3.13')
    if python:
        return python
    raise RuntimeError('Set LLM_WIKI_LEGACY_PYTHON to a Python 3.13 executable with PyYAML installed')


def extract_legacy_skill(reference, destination):
    """Keep the data filter even when the test runner predates Python 3.10.12."""
    destination.mkdir()
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / 'skill.tar'
        subprocess.run(['git', 'archive', '--format=tar', '-o', archive, reference],
                       cwd=ROOT, check=True)
        subprocess.run([skill_python(destination), '-I', '-m', 'tarfile',
                        '--filter', 'data', '-e', archive, destination], check=True)


def initialize_kb(directory):
    """Existing test corpus explicitly exercises the legacy 0.2 profile."""
    target = initialize_current_kb(directory)
    index = target / 'wiki/index.md'
    index.write_text(index.read_text().replace('okf_version: "0.3"', 'okf_version: "0.2"'))
    return target


def snapshot(directory):
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in Path(directory).rglob("*") if p.is_file()}


@contextmanager
def unreadable_directory(directory):
    """Simulate an OS traversal error consistently on supported platforms."""
    directory = Path(directory).resolve()
    original = os.scandir

    def scandir(path):
        if Path(path).resolve() == directory:
            raise PermissionError(errno.EACCES, "Permission denied", str(directory))
        return original(path)

    with patch("os.scandir", scandir):
        yield


NOW = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def markdown(metadata, body):
    frontmatter = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False).rstrip()
    return f"---\n{frontmatter}\n---\n\n{body.rstrip()}\n"


def page(document_type, title, body, generated_at=NOW, **extra):
    metadata = {
        "type": document_type,
        "title": title,
        "description": f"{title} 的测试页面。",
        "tags": ["test"],
        "generated": {"by": "llm-wiki-test/0.1.0", "at": generated_at},
    }
    metadata.update(extra)
    return markdown(metadata, body)
