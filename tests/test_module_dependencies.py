"""Static checks include imports inside functions as well as startup imports."""
import ast
import graphlib
import unittest

from kb_fixture import ROOT


def imports(path):
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split('.')[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module.split('.')[0]
        elif isinstance(node, ast.Call) and ast.unparse(node.func) in (
                '__import__', 'importlib.import_module', 'import_module'):
            if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
                raise AssertionError(f'Cannot resolve dynamic import in {path.name}:{node.lineno}')
            yield node.args[0].value.split('.')[0]


class ModuleDependencyTests(unittest.TestCase):
    def test_runtime_imports_are_acyclic(self):
        files = {path.stem: path for path in (ROOT / 'scripts').glob('*.py')}
        graph = {name: set(imports(path)) & files.keys() for name, path in files.items()}
        try:
            list(graphlib.TopologicalSorter(graph).static_order())
        except graphlib.CycleError as exc:
            self.fail('Circular script imports: ' + ' -> '.join(exc.args[1]))
        self.assertNotIn('lint_wiki', graph['upgrade_check'])
        self.assertIn('wiki_lint_plan', graph['upgrade_check'])
        self.assertIn('wiki_lint_plan', graph['lint_wiki'])
