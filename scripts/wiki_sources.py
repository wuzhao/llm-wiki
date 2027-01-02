"""Raw source identity, version selection, and safe read-only inventories."""
import copy
import datetime
import hashlib
import os
import urllib.parse
from collections import defaultdict
from pathlib import Path

from wiki_metadata import content_sha256, parse_datetime, raw_content, split_frontmatter


def source_identity(metadata, kb_dir):
    # Saved identities survive relocation. Derivation is only for legacy pages
    # without an id and for the first capture of a new source.
    identity = metadata.get("source_id")
    if isinstance(identity, str) and identity.strip():
        return identity
    source_file = metadata.get("source_file_path")
    resource = metadata.get("resource")
    url = metadata.get("source_url") if not resource else None
    if isinstance(resource, str) and resource.lstrip().lower().startswith(("http:", "https:", "data:")):
        url = resource
    if isinstance(source_file, str) and source_file:
        path = Path(source_file)
        material = "file:" + str((Path(kb_dir) / path).resolve())
    elif isinstance(url, str) and url:
        try:
            parsed = urllib.parse.urlsplit(url)
        except ValueError:
            return None
        material = "url:" + urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, ""))
    else:
        return metadata.get("source_id") if isinstance(metadata.get("source_id"), str) else None
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def source_locator(metadata, kb_dir):
    """Match the current location without confusing it with durable identity."""
    fields = dict(metadata)
    fields.pop("source_id", None)
    return source_identity(fields, kb_dir)


def walk_visible_files(root, errors=None, kb_dir=None, excluded_roots=(), skipped_paths=None):
    """Collect visible files; never silently treat a failed walk as complete."""
    root = Path(root)
    base = Path(kb_dir) if kb_dir is not None else None
    excluded = [Path(path).resolve() for path in excluded_roots]

    def is_excluded(path):
        if not excluded:
            return False
        resolved = path.resolve()
        return any(resolved.is_relative_to(directory) for directory in excluded)

    if is_excluded(root):
        return []

    def onerror(error):
        if errors is None:
            raise error
        path = Path(error.filename) if error.filename is not None else root
        try:
            relative = path.relative_to(base).as_posix() if base is not None else path.as_posix()
        except ValueError:
            relative = path.as_posix()
        errors[relative] = f"目录遍历失败: {error}"

    def keep(path):
        reason = ("symbolic link" if path.is_symlink() else
                  "hidden path" if path.name.startswith(".") else
                  "excluded root" if is_excluded(path) else None)
        if reason and skipped_paths is not None:
            skipped_paths[path.relative_to(base or root).as_posix()] = reason
        # Preserve inventories' existing behavior unless skip reporting is requested.
        return not reason if skipped_paths is not None else not (path.name.startswith(".") or is_excluded(path))

    if skipped_paths is not None and not keep(root):
        return []
    files = []
    for current, directories, filenames in os.walk(root, onerror=onerror):
        directories[:] = [name for name in directories
                          if keep(Path(current) / name)]
        files.extend(Path(current) / name for name in filenames
                     if keep(Path(current) / name))
    return files


def load_documents(kb_dir, roots, text_cache=None, scan_errors=None, excluded_roots=(), parse_cache=None, skipped_paths=None):
    base = Path(kb_dir).resolve()
    from okf_metadata import bundle_version
    version = bundle_version(base, text_cache)
    if version not in ('0.2', '0.3'):
        return {}, {'wiki/index.md': '不支持的 okf_version，未扫描来源内容'}
    documents = {}
    errors = {}
    scan_errors = {} if scan_errors is None else scan_errors
    excluded = [base / path for path in excluded_roots]
    for relative_root in roots:
        root = base / relative_root
        if str(relative_root) == 'wiki' and root.is_symlink():
            errors[str(relative_root)] = 'wiki 包根不得为符号链接'
            continue
        if skipped_paths is not None and root.is_symlink():
            skipped_paths[str(relative_root)] = "symbolic link"
            continue
        root = root.resolve()
        if not root.is_relative_to(base):
            errors[relative_root] = "素材目录越出知识库"
            continue
        for path in walk_visible_files(root, scan_errors, base, excluded_roots=excluded, skipped_paths=skipped_paths):
            if path.suffix.casefold() != ".md":
                if skipped_paths is not None:
                    skipped_paths[path.relative_to(base).as_posix()] = "non-Markdown file"
                continue
            path = path.resolve()
            if not path.is_relative_to(root):
                continue
            relative = path.relative_to(base).as_posix()
            try:
                text = text_cache[relative] if text_cache is not None and relative in text_cache else path.read_bytes().decode("utf-8")
                if text_cache is not None:
                    text_cache[relative] = text
                parse_key = (version, text) if version == '0.3' and relative.startswith('wiki/') else text
                if parse_cache is None:
                    parsed = (split_frontmatter(text, "0.3") if version == "0.3" and relative.startswith("wiki/") else split_frontmatter(text))
                else:
                    if parse_key not in parse_cache:
                        parse_cache[parse_key] = (split_frontmatter(text, "0.3") if version == "0.3" and relative.startswith("wiki/") else split_frontmatter(text))
                    parsed = parse_cache[parse_key]
                _, metadata, body, error = parsed
                if parse_cache is not None:
                    metadata = copy.deepcopy(metadata)
                if error and error != "缺少 YAML frontmatter":
                    errors[relative] = error
                    continue
                documents[relative] = {"metadata": metadata, "body": body, "path": path,
                                       "body_start_line": text.count("\n", 0, len(text) - len(body)) + 1}
            except (OSError, UnicodeError) as exc:
                errors[relative] = str(exc)
    errors.update(scan_errors)
    return documents, errors


def raw_inventory(kb_dir, schema):
    documents, errors = load_documents(kb_dir, [schema["paths"]["raw"]],
                                      excluded_roots=[schema["paths"]["assets"]])
    latest = latest_sources(documents, kb_dir)
    return documents, latest, errors


def legacy_head(paths, documents):
    """Only trust a single, complete supersedes chain within a tied legacy group."""
    previous = {p: documents[p]['metadata'].get('supersedes') for p in paths}
    parents = {p for p in previous.values() if isinstance(p, str)}
    tips = previous.keys() - parents
    if len(tips) != 1:
        return None
    tip = current = next(iter(tips))
    while isinstance(current, str) and current in previous:
        current = previous.pop(current)
    return tip if not previous and current not in paths else None


def latest_sources(documents, kb_dir, conflicts=None):
    """Return None for a fork, never resolve one by local file timestamps."""
    groups = defaultdict(list)
    for relative, document in documents.items():
        identity = source_identity(document["metadata"], kb_dir)
        if identity:
            groups[identity].append(relative)
    oldest = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    def rank(relative):
        document = documents[relative]
        metadata = document["metadata"]
        version = metadata.get("source_version", 0)
        if not isinstance(version, int) or isinstance(version, bool):
            version = 0
        # Devices may have different clocks and filesystem modification times.
        return (version, oldest if version > 0 else parse_datetime(metadata.get("timestamp")) or oldest)

    result = {}
    for identity, paths in groups.items():
        if len(paths) == 1:
            result[identity] = paths[0]
            continue
        ranks = {p: rank(p) for p in paths}
        best = max(ranks.values())
        heads = sorted(p for p in paths if ranks[p] == best)
        if best[0] == 0 and len(heads) > 1:
            successor = legacy_head(heads, documents)
            if successor:
                result[identity] = successor
                continue
        first = documents[heads[0]]
        # Equal snapshots are interchangeable. Divergent heads need a decision.
        result[identity] = heads[0] if all(
            documents[p]["metadata"] == first["metadata"] and documents[p]["body"] == first["body"]
            for p in heads[1:]) else None
        if result[identity] is None and conflicts is not None:
            conflicts[identity] = heads
    return result


def document_content_hash(document):
    return content_sha256(raw_content(document["body"]))
