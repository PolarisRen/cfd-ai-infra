"""app.py must not reference a module alias it never imports.

Measured twice: `chat.dispatch` (only functions imported) and `_copy.deepcopy` (alias removed) both raised at
click time inside an async callback, where NiceGUI turns the exception into "the button did nothing". A static
scan catches the class before the browser does.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_app_undefined_names.py
"""
import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# names provided by the host/exec context or injected by the framework
_ALLOW = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def _defined(tree):
    names = set(_ALLOW)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for al in node.names:
                names.add((al.asname or al.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.comprehension):
            for sub in ast.walk(node.target):
                if isinstance(sub, ast.Name):
                    names.add(sub.id)
        elif isinstance(node, ast.Global):
            names.update(node.names)
    return names


def _undefined(tree):
    defined = _defined(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in defined:
            out.append((node.id, getattr(node, "lineno", 0)))
    return sorted(set(out))


def test_app_py_has_no_undefined_global_names():
    tree = ast.parse((ROOT / "webui" / "app.py").read_text(encoding="utf-8"))
    bad = _undefined(tree)
    assert not bad, f"undefined names in webui/app.py: {bad}"


def test_the_checker_catches_a_missing_alias():
    tree = ast.parse("def f():\n    return _copy.deepcopy(1)\n")
    bad = _undefined(tree)
    assert bad and bad[0][0] == "_copy", bad


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all undefined-name checks passed ({len(fns)})")
