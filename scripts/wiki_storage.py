"""KB state paths, version checks, directory locks and atomic file replacement."""
import fcntl
import os
import re
import stat
import tempfile
from functools import wraps
from pathlib import Path

from wiki_config import SchemaError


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


def sync_copies(path):
    """Recognize common sync suffixes without matching our own backups."""
    if not path.parent.is_dir():
        return []
    pattern = re.compile(re.escape(path.stem) + r'(?: [0-9]+| \(.+\)|[. -](?:sync-conflict|conflicted copy).*)'
                         + re.escape(path.suffix) + '$', re.I)
    return sorted(p.name for p in path.parent.iterdir() if pattern.fullmatch(p.name))


def check_format(data, name):
    # Unversioned state predates format 1. Never guess a declared version.
    if not isinstance(data, dict):
        raise SchemaError(f'{name} 结构无效')
    version = data.get('format', 1)
    if type(version) is not int or version != 1:
        raise SchemaError(f'{name} 不支持的格式版本 {version!r}，请统一设备上的技能版本')


def serialized_write(function):
    """Lock the stable KB directory across read, merge and atomic replacement."""
    @wraps(function)
    def locked(kb, *args, **kwargs):
        fd = os.open(kb, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return function(kb, *args, **kwargs)
        finally:
            os.close(fd)
    return locked


def atomic_write_text(path, content):
    """Write a complete sibling temporary file before replacing the destination."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            if path.exists():
                os.fchmod(output.fileno(), stat.S_IMODE(path.stat().st_mode))
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
