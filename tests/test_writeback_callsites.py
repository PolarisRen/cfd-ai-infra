"""§17 call-site lock: every ``generate_artifacts`` / ``save_workflow`` caller
must be a classified full-config write, or a product writeback that opts in.

Derived from an AST scan (never hand-copied) with a two-way whitelist and
three-way fail-closed, mirroring ``test_license_readability.py``:

  1. a caller not in ``FULL_CONFIG_CALLERS`` and not passing
     ``product_only=True`` -> red;
  2. a listed caller that no longer calls -> red (stale whitelist; the lock
     itself must stay in sync with refactors);
  3. a product writeback in ``PRODUCT_GUARD_CALLERS`` must call
     ``guard_product_fields`` -> red if removed. The set is empty after GUI
     removal; re-add a core entry when a product writeback appears.

CALIBRATION (deliberate looseness - do not "fix"): rule 1 lets an *unlisted*
caller pass **iff** it explicitly passes ``product_only=True``. That is the safe
state - an explicit product writeback declaration - so it is intentionally not
flagged. Rule 1 only catches an *implicit* (default ``product_only=False``)
caller that was never classified.

Run: python tests/test_writeback_callsites.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TARGETS = {"generate_artifacts", "save_workflow"}

#: full-config writes (semantics changes are intended); may omit product_only.
#: GUI removed; its seven call sites are gone with it.
FULL_CONFIG_CALLERS = {
    "cfdautopipe/demo.py:run_demo",
    "cfdautopipe/service/artifacts.py:run_workflow",
    "cfdautopipe/service/mesh.py:_persist_mesh_record",
}

#: product writebacks that must route through the mesh-scope guard.
#: No active caller after GUI removal; re-add a core entry when one appears.
PRODUCT_GUARD_CALLERS: set[str] = set()


class _Scanner(ast.NodeVisitor):
    def __init__(self):
        self.stack: list = []
        self.calls: set = set()      # (target_name, product_only_bool, func)
        self.guards: set = set()     # funcs calling guard_product_fields

    def visit_FunctionDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node):
        f = node.func
        nm = (f.attr if isinstance(f, ast.Attribute)
              else (f.id if isinstance(f, ast.Name) else ""))
        if nm in TARGETS:
            fn = self.stack[-1] if self.stack else "<module>"
            po = "product_only" in {k.arg for k in node.keywords}
            self.calls.add((nm, po, fn))
        elif nm == "guard_product_fields":
            fn = self.stack[-1] if self.stack else "<module>"
            self.guards.add(fn)
        self.generic_visit(node)


def _scan():
    calls, guards = set(), set()
    for base in (ROOT / "cfdautopipe", ROOT / "scripts"):
        for p in base.rglob("*.py"):
            rel = p.relative_to(ROOT).as_posix()
            tree = ast.parse(p.read_text(encoding="utf-8-sig"))
            sc = _Scanner()
            sc.visit(tree)
            for nm, po, fn in sc.calls:
                calls.add((rel, fn, nm, po))
            for fn in sc.guards:
                guards.add(f"{rel}:{fn}")
    return calls, guards


def _problems(calls, guards):
    out = []
    keys = {f"{rel}:{fn}" for rel, fn, nm, po in calls}
    for rel, fn, nm, po in sorted(calls):
        key = f"{rel}:{fn}"
        if key not in FULL_CONFIG_CALLERS and not po:
            out.append(f"{key} calls {nm} without product_only=True and is "
                       "not a registered full-config caller")
    for key in sorted(FULL_CONFIG_CALLERS - keys):
        out.append(f"{key}: registered full-config caller no longer calls "
                   "generate_artifacts/save_workflow (stale whitelist)")
    for key in sorted(PRODUCT_GUARD_CALLERS - guards):
        out.append(f"{key}: product writeback must call guard_product_fields")
    return out


def test_callsites_are_classified():
    calls, guards = _scan()
    assert calls, "AST scan found no call sites - scanner broke"
    assert not _problems(calls, guards), _problems(calls, guards)


def test_product_writeback_guard_in_place():
    _, guards = _scan()
    assert PRODUCT_GUARD_CALLERS <= guards, PRODUCT_GUARD_CALLERS - guards


def test_artifacts_still_uses_semantic_guard():
    src = (ROOT / "cfdautopipe" / "service" / "artifacts.py").read_text(
        encoding="utf-8")
    assert "guard_product_writeback" in src


if __name__ == "__main__":
    test_callsites_are_classified()
    test_product_writeback_guard_in_place()
    test_artifacts_still_uses_semantic_guard()
    print("all writeback call-site lock tests passed")
