"""The repo must stay valid UTF-8 (guards against ANSI Set-Content rewrites).

Run: python tests/test_encoding_guard.py
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_repo_is_utf8():
    mod = _load("check_encoding")
    assert mod.main() == 0


if __name__ == "__main__":
    test_repo_is_utf8()
    print("all encoding-guard tests passed")
