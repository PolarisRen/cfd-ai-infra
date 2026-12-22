"""A local definition must not shadow a module-level import in app.py.

Measured twice: `chat.dispatch(...)` failed because only functions were imported, and `_copy.deepcopy(...)`
failed because the plan card defined `def _copy()`. Both are runtime NameError/AttributeError in a callback, so
they only appear as "the button does nothing". This static check catches the class at test time.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_app_name_shadowing.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _module_imports(tree):
    names = set()
    for node in tree.body:                     # module level only
        if isinstance(node, ast.Import):
            for al in node.names:
                names.add((al.asname or al.name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom):
            for al in node.names:
                if al.name != "*":
                    names.add(al.asname or al.name)
    return names


def _shadowing_defs(tree, imports):
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in imports:
            bad.append((node.name, node.lineno))
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id in imports:
                    bad.append((tgt.id, node.lineno))
    return bad


def test_app_py_has_no_local_name_shadowing_an_import():
    tree = ast.parse((ROOT / "webui" / "app.py").read_text(encoding="utf-8"))
    imports = _module_imports(tree)
    bad = _shadowing_defs(tree, imports)
    assert not bad, f"local names shadow module imports: {bad}"


def test_the_checker_itself_catches_a_real_case():
    tree = ast.parse("import copy as _copy\ndef f():\n    def _copy():\n        pass\n")
    bad = _shadowing_defs(tree, _module_imports(tree))
    assert bad and bad[0][0] == "_copy", bad


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all shadowing checks passed ({len(fns)})")
