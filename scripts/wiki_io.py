"""File writes that preserve existing content on preparation failures."""
import fcntl
import os
import stat
import tempfile
from dataclasses import dataclass
from functools import wraps
from pathlib import Path

from wiki_config import SchemaError, resolve_within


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


@dataclass
class WritePlan:
    replacements: dict
    originals: dict

    def apply(self, kb_dir, written, upgrade_repair=False):
        from wiki_upgrade import guard
        guard(kb_dir, write=True, paths=self.replacements, repair=upgrade_repair)
        # Validate the complete plan before changing any page. Recheck each page
        # at commit time as well, so stale scans do not overwrite intervening edits.
        for relative in self.replacements:
            self._unchanged(kb_dir, relative)
        for relative, content in self.replacements.items():
            destination = self._unchanged(kb_dir, relative)
            atomic_write_text(destination, content)
            written.append(relative)

    def _unchanged(self, kb_dir, relative):
        destination = checked_destination(kb_dir, relative)
        if destination.read_bytes().decode("utf-8") != self.originals[relative]:
            raise OSError(f"页面在扫描后已变化，未覆盖: {relative}")
        return destination


def checked_destination(kb_dir, relative):
    path = Path(kb_dir) / relative
    resolved = resolve_within(kb_dir, relative)
    if path.is_symlink():
        raise SchemaError(f"拒绝写入符号链接: {relative}")
    if resolved.exists() and not resolved.is_file():
        raise SchemaError(f"写入目标不是普通文件: {relative}")
    return resolved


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


def create_unique_text(directory, base_name, content):
    """Reserve the destination exclusively; never overwrite an existing raw file."""
    directory = Path(directory)
    name_max = os.pathconf(directory, "PC_NAME_MAX")
    byte_limit = min(255, name_max) if name_max > 0 else 255
    stem = base_name.encode("utf-8")
    counter = 1
    while True:
        suffix = ".md" if counter == 1 else f"-{counter}.md"
        budget = byte_limit - len(suffix)
        if budget <= 0:
            raise ValueError("文件系统名称长度不足以容纳重名后缀")
        name = stem[:budget].decode("utf-8", errors="ignore")
        path = directory / (name + suffix)
        try:
            output = path.open("x", encoding="utf-8")
        except FileExistsError:
            counter += 1
            continue
        try:
            with output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            path.unlink()
            raise
        return path


def create_unique_bytes(directory, base_name, content, extension):
    """Exclusively create a captured source artifact without overwriting history."""
    directory = Path(directory)
    counter = 1
    while True:
        suffix = "" if counter == 1 else f"-{counter}"
        path = directory / f"{base_name}{suffix}{extension}"
        try:
            output = path.open("xb")
        except FileExistsError:
            counter += 1
            continue
        try:
            with output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            path.unlink()
            raise
        return path
