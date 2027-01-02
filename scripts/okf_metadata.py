"""Frontmatter parsing with separate legacy and OKF 0.3 YAML resolvers."""
import re
import yaml


FRONTMATTER_RE = re.compile(
    r"\A(?:\ufeff)?---\r?\n(?P<frontmatter>.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL,
)


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in seen:
                    raise yaml.constructor.ConstructorError(None, None, f"重复 YAML 键: {key}", key_node.start_mark)
                seen.add(key)
            except TypeError as exc:
                raise yaml.constructor.ConstructorError(None, None, "YAML 键必须是标量", key_node.start_mark) from exc
        return super().construct_mapping(node, deep=deep)


class CoreLoader(UniqueKeyLoader):
    """Isolated YAML 1.2 Core resolver and constructors, never mutate SafeLoader."""
    yaml_implicit_resolvers = {
        key: [(tag, regex) for tag, regex in values
              if tag not in {'tag:yaml.org,2002:bool', 'tag:yaml.org,2002:int',
                             'tag:yaml.org,2002:float', 'tag:yaml.org,2002:timestamp', 'tag:yaml.org,2002:merge',
                             'tag:yaml.org,2002:value'}]
        for key, values in UniqueKeyLoader.yaml_implicit_resolvers.items()
    }


CoreLoader.add_implicit_resolver('tag:yaml.org,2002:bool', re.compile(r'^(?:true|True|TRUE|false|False|FALSE)$'), list('tTfF'))
CoreLoader.add_implicit_resolver('tag:yaml.org,2002:int', re.compile(r'^(?:[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$'), list('-+0123456789'))
CoreLoader.add_implicit_resolver('tag:yaml.org,2002:float', re.compile(r'^(?:[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?|[-+]?[0-9]+[eE][-+]?[0-9]+|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$'), list('-+0123456789.'))


def _core_int(loader, node):
    value = loader.construct_scalar(node)
    return int(value, 8 if value.startswith('0o') else 16 if value.startswith('0x') else 10)


CoreLoader.add_constructor('tag:yaml.org,2002:int', _core_int)


def bundle_version(kb_dir, text_cache=None):
    """Absent declarations retain legacy semantics; never infer from the new default."""
    from pathlib import Path
    try:
        path = Path(kb_dir) / 'wiki/index.md'
        if not path.resolve().is_relative_to(Path(kb_dir).resolve() / 'wiki'):
            return '0.2'
        relative = 'wiki/index.md'
        text = text_cache.get(relative) if text_cache is not None else None
        if text is None:
            text = path.read_bytes().decode('utf-8')
            if text_cache is not None:
                text_cache[relative] = text
        # A Core-only scalar in an extension must not silently select legacy paths.
        _, metadata, _, error = split_frontmatter(text, '0.3')
        if error:
            metadata = split_frontmatter(text)[1]
        return metadata.get('okf_version', '0.2')
    except (OSError, UnicodeError):
        return '0.2'


def split_frontmatter(content, version='0.2'):
    match = FRONTMATTER_RE.match(content)
    if not match:
        without_bom = content.removeprefix("\ufeff")
        if without_bom.startswith(("---\n", "---\r\n")):
            return "", {}, content, "YAML frontmatter 分隔符不完整"
        return "", {}, content, "缺少 YAML frontmatter"
    frontmatter, body = match.group("frontmatter"), content[match.end():]
    try:
        metadata = yaml.load(frontmatter, Loader=CoreLoader if version == '0.3' else UniqueKeyLoader)
        if metadata is None:
            metadata = {}
    except yaml.YAMLError as exc:
        return frontmatter, {}, body, f"YAML frontmatter 无法解析: {str(exc).splitlines()[0]}"
    if not isinstance(metadata, dict):
        return frontmatter, {}, body, "YAML frontmatter 必须是映射"
    if any(not isinstance(key, str) for key in metadata):
        return frontmatter, {}, body, "YAML frontmatter 字段名必须是字符串"
    return frontmatter, metadata, body, ""
