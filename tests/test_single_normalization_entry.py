"""F-a: assert the canonical normalization entry - as a TARGET, not a snapshot.

WHY THIS LOCK EXISTS
--------------------
Everything downstream of configuration - the effective sidecar, the hash chain,
the front door, the GUI's "zero plan state" - assumes ONE place turns text into a
normalized ``SimulationConfig``. Today there is no such place, and the three
steps a normalization must perform are split across different code paths:

    parse + build      ``SimulationConfig.from_dict``      (pure construction)
    relative-path fix  ``SimulationConfig.from_file``      ONLY
    validation         ``validate_config``                 ONLY in some drivers

Consequences that are already observable:
  * ``load_sim`` advertises "load and validate" but calls neither
    ``validate_config`` nor adds anything validation-like - it only forwards to
    ``from_file``. A name that overstates what it does is the same defect class
    this project keeps removing.
  * the other ~35 ``from_dict`` call sites (mcp_server, service/*, tools,
    gui/form_ops ...) skip the relative-path resolution ``from_file`` performs,
    so the SAME YAML can yield configs whose ``geometry.file`` / ``case_file`` /
    ``output_dir`` differ depending on the entry point used.

THE ASSERTION DIRECTION (deliberate)
------------------------------------
This lock asserts the TARGET FORM: **exactly one** canonical entry. It does NOT
record how many entries exist today. A snapshot lock would only enumerate the
status quo and would leave F-b ("converge the entries") with no pass/fail
criterion - closing two of three entries would simply update the number.

Therefore this lock is EXPECTED TO BE RED until F-b conforms the code and F-c
flips it green. Red here means "reality does not yet match the target form", not
"the lock is wrong".

DISCIPLINE
----------
* the entry set is DISCOVERED by AST scan, never written as a number (a literal
  count would be invalidated by F-b's own work); the file list is derived from
  the tree, not hardcoded.
* this module is pure static analysis: it imports nothing from cfdautopipe and
  starts no session.

Run: python tests/test_single_normalization_entry.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "cfdautopipe"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: the ONE canonical entry this slice is converging on. Named here as the target;
#: F-b makes the package provide it, F-c keeps this lock green.
CANONICAL_ENTRY = "load_and_validate"

#: call names that mean "read a document as raw text/structure"
RAW_READERS = {"safe_load", "load", "full_load"}
#: call names that mean "construct a (not yet normalized) config object"
BUILDERS = {"from_dict", "from_file"}
#: call names that mean "normalize / approve a config"
NORMALIZERS = {"validate_config", "load_sim", CANONICAL_ENTRY}
#: call names that turn a PATH into a config - the normalization boundary
TEXT_TO_CONFIG = {"from_file"}

#: A function is a NORMALIZATION ENTRY only if it turns TEXT into an APPROVED
#: config - i.e. it reads a document itself (``safe_load`` / ``from_file``) AND
#: validates it. That is the whole job, so a function satisfying both is
#: self-sufficient and callers can stop there.
#:
#: This excludes, deliberately:
#:   * ``from_file``   - reads text and resolves paths, but never validates; it
#:                       is the PARSER the canonical entry delegates to.
#:   * ``from_dict``   - constructs from data it was HANDED; it never sees text,
#:                       so it cannot skip parsing of user input. Patch merges,
#:                       sweeps and tool adapters call it legitimately.
#:   * anything that only delegates (no read of its own) - e.g. the old
#:     ``load_sim``, which forwarded to ``from_file`` and validated nothing while
#:     advertising "load and validate". That shape is exactly what this lock
#:     exists to eliminate, so delegation alone must not count as an entry.
ENTRY_READS = RAW_READERS | TEXT_TO_CONFIG


def _pkg_files():
    return sorted(p for p in PKG.rglob("*.py"))


def _own_scope_calls(fn):
    """Calls made in a function's OWN body, excluding nested definitions.

    ``ast.walk`` descends into nested functions, which attributes an inner
    helper's calls to its enclosing function. That produced a false entry
    (``agent.py::main`` looked like a normalizer because helpers defined inside
    it call ``load_sim``/``from_dict``). A lock that miscounts the entries would
    send F-b after a function that does not exist.
    """
    calls = set()

    class V(ast.NodeVisitor):
        def visit_FunctionDef(self, node):        # do not descend
            pass

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(self, node):             # do not descend
            pass

        def visit_Call(self, node):
            f = node.func
            nm = getattr(f, "id", None) or getattr(f, "attr", None)
            if nm:
                calls.add(nm)
            self.generic_visit(node)

    for stmt in fn.body:
        V().visit(stmt)
    return calls


def discover_entries():
    """AST: every function that builds or normalizes a config.

    Returns a list of dicts, sorted. Discovery only - no expectations encoded in
    the numbers, so F-b's work changes the list rather than the assertion.
    """
    out = []
    for p in _pkg_files():
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:      # a broken file is reported by other locks
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls = _own_scope_calls(node)
            reads = calls & RAW_READERS
            builds = calls & BUILDERS
            norms = calls & NORMALIZERS
            if not (builds or norms):
                continue
            out.append({
                "loc": f"{p.relative_to(ROOT).as_posix()}:{node.lineno}",
                "name": node.name,
                "reads": sorted(reads),
                "builds": sorted(builds),
                "normalizes": sorted(norms),
                # an ENTRY reads text AND approves the result = the whole job
                "is_entry": bool(calls & ENTRY_READS) and bool(norms),
                "is_full_entry": bool(calls & ENTRY_READS) and bool(norms),
            })
    return sorted(out, key=lambda d: d["loc"])


def violations():
    """The target-form assertion. Empty list == single canonical entry."""
    entries = discover_entries()
    entry_pts = [e for e in entries if e["is_entry"]]
    full = [e for e in entries if e["is_full_entry"]]
    canonical = [e for e in full if e["name"] == CANONICAL_ENTRY]
    out = []
    if len(entry_pts) != 1:
        out.append(
            f"expected exactly 1 text->config entry, found {len(entry_pts)}: "
            + ", ".join(f"{e['loc']}::{e['name']}" for e in entry_pts))
    if len(full) != 1:
        out.append(
            f"expected exactly 1 FULL normalization entry, found {len(full)}: "
            + ", ".join(f"{e['loc']}::{e['name']}" for e in full))
    if not canonical:
        out.append(
            f"the canonical entry {CANONICAL_ENTRY!r} does not exist yet "
            "(target form not implemented)")
    if full and full[0]["name"] != CANONICAL_ENTRY:
        # reported SEPARATELY, not as an elif: the count can be right while the
        # name is wrong, and swallowing that message would understate the
        # distance to the target form.
        out.append(f"the canonical normalization entry is {full[0]['name']!r} "
                   f"({full[0]['loc']}), not {CANONICAL_ENTRY!r}")
    return out


def _report():
    entries = discover_entries()
    print(f"F-a inventory: {len(entries)} functions build or normalize a config")
    print(f"  of which FULL normalization entries: "
          f"{sum(1 for e in entries if e['is_full_entry'])}")
    print()
    print("  CANONICAL ENTRY (target):", CANONICAL_ENTRY)
    print()
    for e in entries:
        mark = "FULL" if e["is_full_entry"] else "    "
        print(f"  {mark} {e['loc']:46s} {e['name']:22s} "
              f"reads={e['reads']} builds={e['builds']} norm={e['normalizes']}")
    print()
    v = violations()
    if v:
        print("F-a RESULT: RED (reality does not match the target form)")
        for x in v:
            print("  -", x)
    else:
        print("F-a RESULT: GREEN (exactly one canonical normalization entry)")


def main():
    v = violations()
    entries = discover_entries()
    assert entries, "AST discovery found nothing - the scan is broken"
    if v:
        # The RED state is the deliverable of F-a: the fact goes on the books.
        print("F-a: normalization entries are NOT yet converged (expected).")
        for x in v:
            print("  -", x)
        print("  -> F-b conforms the code; F-c turns this green.")
        return 1
    print("F-a: single canonical normalization entry confirmed.")
    return 0


# ------------------------------------------------ F-b convergence bite ------
def test_load_sim_delegates_to_the_canonical_entry():
    """F-b bite: the back-compat alias must not be a second normalization path.

    The old ``load_sim`` advertised "load and validate" but forwarded to
    ``from_file``, so it validated nothing. This asserts the alias now reaches
    validation - i.e. two names, ONE implementation.
    """
    import tempfile
    from pathlib import Path as _P
    from cfdautopipe import config as C
    from cfdautopipe.errors import ConfigError

    assert C.load_and_validate is not C.load_sim, "alias must be a separate name"
    assert "canonical entry" in (C.load_sim.__doc__ or ""), C.load_sim.__doc__
    with tempfile.TemporaryDirectory() as d:
        bad = _P(d) / "bad.yaml"
        # a case file with no boundaries is the documented fail-closed case
        bad.write_text("name: bad\ncase_file: c.cas.h5\n", encoding="utf-8")
        try:
            C.load_sim(bad)
        except ConfigError:
            pass                      # fail-closed reached through the alias
        else:
            raise AssertionError(
                "load_sim did not reach validation - the alias is a second path")


def test_canonical_entry_applies_path_resolution_and_validation():
    """The three steps happen together, in one place.

    Path resolution used to be applied ONLY by ``from_file``; validation only by
    some drivers. The canonical entry must do both: a relative path resolves AND
    an invalid config still raises.
    """
    import tempfile
    from pathlib import Path as _P
    from cfdautopipe.config import load_and_validate
    from cfdautopipe.errors import ConfigError

    with tempfile.TemporaryDirectory() as d:
        d = _P(d)
        (d / "m.cas.h5").write_text("x", encoding="utf-8")
        good = d / "good.yaml"
        good.write_text(
            "name: good\ncase_file: m.cas.h5\n"
            "boundary:\n  boundaries:\n    ff:\n      type: pressure-outlet\n",
            encoding="utf-8")
        cfg = load_and_validate(good)
        # step 2: the relative path was resolved against the YAML's directory
        assert _P(cfg.case_file).is_absolute(), cfg.case_file
        assert _P(cfg.case_file).name == "m.cas.h5", cfg.case_file
        # step 3: an invalid config must not load. NOTE: the error must be a
        # real ERROR-severity condition - e.g. an empty name ("name.empty") or a
        # case_file with no boundaries ("boundary.none_with_case"). A merely
        # unrecognised enum value (viscosity_model) is only a WARNING and
        # legitimately still loads; asserting on it tested nothing.
        bad = d / "bad.yaml"
        bad.write_text('name: ""\n', encoding="utf-8")
        try:
            load_and_validate(bad)
        except ConfigError:
            pass
        else:
            raise AssertionError("an invalid config (empty name) must not load")


#: the AST lock runs as the module's main(); the two bites above are called by
#: the package test runner through this shim so both layers run together.
def _run_all():
    rc = main()
    bites = [test_load_sim_delegates_to_the_canonical_entry,
             test_canonical_entry_applies_path_resolution_and_validation]
    for fn in bites:
        fn()
        print(f"  ok  {fn.__name__}")
    return rc


if __name__ == "__main__":
    if "--report" in sys.argv:
        _report()
        sys.exit(0)
    sys.exit(_run_all())
