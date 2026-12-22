"""Getattr slice lock: four fields must use direct attribute access.

The getattr slice proved (diff table, before any edit) that the four
``getattr`` defaults were identical to the dataclass defaults:

    mesh.level            'medium' == 'medium'
    mesh.body_name_expr   '*'      == '*'
    mesh.bl_target_y_plus None     == None
    solve.stall_timeout_sec 300    == 300

so the dynamic reads were replaced by direct attribute access. Two effects are
locked here:

  1. no ``getattr(cfg..., "<field>")`` string form may return (a direct read is
     what makes the static consumption scan SEE the application site);
  2. ``DYNAMIC_APPLIED`` must stay in sync - it is now empty, and
     ``stale_dynamic_applied()`` catches any entry that outlives its field.

Bite demonstration is in-process (no file planted); the AST scan is the same
mechanism, pointed at a synthetic snippet.

Run: python tests/test_getattr_slice_lock.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import check_config_consumption as C   # noqa: E402

FIELDS = ("level", "body_name_expr", "bl_target_y_plus", "stall_timeout_sec")
SKIP_FILES: set[str] = set()


def _getattr_field_literals(tree) -> list:
    """``getattr(<anything>, "<field>", ...)`` occurrences (field, lineno)."""
    hits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"):
            continue
        if len(node.args) < 2:
            continue
        second = node.args[1]
        if isinstance(second, ast.Constant) and second.value in FIELDS:
            hits.append((second.value, node.lineno))
    return hits


def _scan_production():
    offenders = []
    for path in sorted((ROOT / "cfdautopipe").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in SKIP_FILES:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for field, lineno in _getattr_field_literals(tree):
            offenders.append(f"{rel}:{lineno} -> getattr(..., {field!r})")
    return offenders


def test_no_getattr_field_literals_in_production():
    offenders = _scan_production()
    assert not offenders, (
        "the getattr slice is regressing: these reads must be direct attribute "
        "access so the consumption scan can see them:\n  " + "\n  ".join(offenders))


def test_dynamic_applied_registry_is_in_sync():
    """The registry must not outlive its content (symmetric stale check)."""
    assert C.stale_dynamic_applied() == [], (
        "DYNAMIC_APPLIED has stale entries: "
        f"{C.stale_dynamic_applied()}")
    assert C.unacknowledged_unknown() == [], (
        "an unacknowledged dynamic-only field appeared: "
        f"{C.unacknowledged_unknown()}")


def test_four_fields_are_statically_visible():
    """The four fields must now be reported as APPLIED (not unknown)."""
    st = C.field_status()
    for f in ("mesh.level", "mesh.body_name_expr", "mesh.bl_target_y_plus",
              "solve.stall_timeout_sec"):
        assert st.get(f) == "applied", f"{f} is {st.get(f)}, expected applied"
    assert not [k for k, v in st.items() if v == "unknown"], (
        "unknown should be empty after the getattr slice")


def test_bite_getattr_detector():
    """In-process bite: the detector must flag a getattr field literal."""
    snippet = ast.parse("x = getattr(cfg.mesh, 'level', 'medium')")
    hits = _getattr_field_literals(snippet)
    assert hits and hits[0][0] == "level", f"detector missed the violation: {hits}"
    # and must NOT flag an unrelated getattr
    clean = ast.parse("y = getattr(obj, 'some_other_attr', None)")
    assert _getattr_field_literals(clean) == [], "detector has a false positive"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all getattr-slice locks passed ({len(fns)})")
