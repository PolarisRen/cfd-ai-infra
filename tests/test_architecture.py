"""Static boundary gate: WebUI must not reach into service internals, core must not import WebUI."""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                out.append(node.module)
    return out


def test_webui_does_not_import_service_internals():
    forbidden = {"cfdautopipe.service.solve", "cfdautopipe.service.mesh",
                 "cfdautopipe.service.env"}
    bad = []
    for p in (ROOT / "webui").glob("*.py"):
        for mod in _imports(p):
            if mod in forbidden:
                bad.append(f"{p.name}: {mod}")
    assert not bad, "use the service facade instead:\n" + "\n".join(bad)


def test_core_does_not_import_webui():
    # viz_utils is the one legacy 3D bridge; everything else in core must be UI-free.
    allowed = {"cfdautopipe/viz_utils.py"}
    bad = []
    for p in (ROOT / "cfdautopipe").rglob("*.py"):
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        if rel in allowed:
            continue
        for mod in _imports(p):
            if mod == "webui" or mod.startswith("webui."):
                bad.append(f"{rel}: {mod}")
    assert not bad, "core must not depend on WebUI:\n" + "\n".join(bad)


if __name__ == "__main__":
    test_webui_does_not_import_service_internals()
    test_core_does_not_import_webui()
    print("all architecture checks passed (2)")
