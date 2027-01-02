"""Conservative AST fingerprints for evidence rules, independent of display settings."""
import ast
import hashlib
import json
from pathlib import Path


CORE_MODULES = (
    'wiki_numbers.py', 'wiki_evidence.py', 'wiki_provenance.py', 'wiki_reviews.py',
    'markdown_links.py', 'wiki_links.py', 'wiki_sources.py', 'wiki_metadata.py',
    'wiki_upgrade.py', 'wiki_storage.py', 'wiki_grants.py', 'wiki_html.py', 'okf_metadata.py', 'okf_check.py', 'wiki_local_sources.py', 'okf_semantics.py',
    'wiki_fragments.py', 'wiki_review_policy.py', 'wiki_scan.py', 'wiki_rule_fingerprint.py',
)
# Mixed CLI modules also have a full, independent release signal. Keep local
# helpers reached from these entry points, even when defined after their caller.
RULE_ROOTS = {
    'okf_check.py': {'resolve_path'},
    'wiki_upgrade.py': {'affected_writes'},
    'wiki_storage.py': {'system_path', 'sync_copies', 'check_format'},
    'wiki_local_sources.py': {'bind', 'preserve_repaired_grants'},
}
CONFIG_INCLUDED = {'resolve_within', 'is_asset_path', 'infer_document_type',
                   'is_knowledge_page', 'index_section_for', 'SchemaError'}


class WithoutDocstrings(ast.NodeTransformer):
    def generic_visit(self, node):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                value = node.body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    node.body = node.body[1:]
        return super().generic_visit(node)


def canonical_ast(node):
    """Ignore positions and empty optional fields introduced by newer Python ASTs.

    Nonempty new syntax still participates. This is a structural contract, not
    a promise that arbitrary future Python parser changes are equivalent.
    """
    if isinstance(node, ast.AST):
        return [type(node).__name__, {key: canonical_ast(value)
                for key, value in ast.iter_fields(node) if value is not None and value != []}]
    if isinstance(node, list):
        return [canonical_ast(value) for value in node]
    if isinstance(node, (bytes, complex)) or node is Ellipsis:
        return [type(node).__name__, repr(node)]
    return node


def reachable_rules(nodes, roots):
    definitions = {}
    required = set(roots)
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definitions[node] = node.name
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)):
            definitions[node] = node.targets[0].id
    # A CLI-only main block does not execute when imported.
    nodes = [node for node in nodes if not (isinstance(node, ast.If)
             and ast.unparse(node.test) == "__name__ == '__main__'")]
    # Retain imports and executable statements conservatively.
    keep = set()
    while True:
        added = {node for node in nodes if node not in keep and
                 (node not in definitions or definitions[node] in required)}
        if not added:
            return [node for node in nodes if node in keep]
        keep.update(added)
        required.update(ref.id for node in added for ref in ast.walk(node) if isinstance(ref, ast.Name))


def module_rules(source, name):
    tree = ast.parse(source)
    if name in RULE_ROOTS:
        tree.body = reachable_rules(tree.body, RULE_ROOTS[name])
    if name == 'wiki_config.py':
        tree.body = [node for node in tree.body
                     if isinstance(node, (ast.Import, ast.ImportFrom))
                     or isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in CONFIG_INCLUDED]
    return canonical_ast(WithoutDocstrings().visit(tree))


def checker_fingerprint(root=None):
    root = Path(root) if root is not None else Path(__file__).parent
    modules = {name: module_rules((root / name).read_text(encoding='utf-8'), name)
               for name in (*CORE_MODULES, 'wiki_config.py')}
    schema = json.loads((root.parent / 'references/schema.json').read_text(encoding='utf-8'))
    # Current limits control maintenance, display, ingestion and audit volume;
    # none changes evidence matching. Review this boundary when adding a limit.
    schema.pop('limits')
    payload = {'format': 'evidence-ast-v1', 'modules': modules, 'schema': schema}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
