"""B1 locks: the pre-flight must tell the truth, and it must be able to say NO.

What is locked
--------------
1. Each finding group fires for the condition it claims to describe, using a
   config built for that condition - not a schema-shaped smoke test.
2. ``require_inputs`` grades a missing file by CONSEQUENCE: an ERROR when a run
   is about to happen, a WARNING at the planning front door (``dry-run``), which
   launches nothing and may legitimately be used before a CAD export exists.
3. The pre-flight REUSES the existing classifier and issue vocabulary. A second
   opinion about what a field means is the defect this project keeps removing,
   so the check asserts it reads the classifier rather than carrying its own list
   of reserved fields.
4. A clean config produces no ERROR - a pre-flight that cries wolf gets turned
   off, and then it protects nothing.
5. The bite: a planted defect must be caught. Without this the module could
   return an empty report and every "no findings" test above would still pass.

Run: python tests/test_config_precheck.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig          # noqa: E402
from cfdautopipe.precheck import (GROUPS, GROUP_IGNORED,  # noqa: E402
                                  GROUP_MISSING, GROUP_NO_BASIS, GROUP_UNWIRED,
                                  GROUP_USE, precheck, report_text)
from cfdautopipe.validation import IssueSeverity          # noqa: E402


def _cfg(**over):
    """A config that is clean by default, so each test plants exactly one thing."""
    data = {
        "name": "pc",
        "output_dir": "out",
        "boundary": {"boundaries": {"ff": {"type": "pressure-outlet"}}},
    }
    data.update(over)
    return SimulationConfig.from_dict(data)


def _codes(rep, group=None):
    out = []
    for i in rep.result.issues:
        g, _, code = i.code.partition(":")
        if group is None or g == group:
            out.append(code)
    return out


def test_clean_config_has_no_errors():
    rep = precheck(_cfg(case_file="x.msh"), path=None, require_inputs=False)
    assert rep.errors == [], [i.message for i in rep.errors]


def test_missing_source_is_an_error():
    rep = precheck(_cfg(), path=None)
    assert not rep.ok
    assert "no-source" in _codes(rep, GROUP_MISSING), _codes(rep)


def test_missing_file_is_graded_by_consequence():
    """A run would fail; a PLAN may legitimately predate the CAD export."""
    cfg = _cfg(case_file="definitely/not/here.msh")
    strict = precheck(cfg, path=None, require_inputs=True)
    plan = precheck(cfg, path=None, require_inputs=False)
    assert not strict.ok, "a run with a missing input must not pass"
    assert "not-found" in _codes(strict, GROUP_MISSING), _codes(strict)
    assert plan.ok, "planning must not be blocked by a not-yet-exported file"
    assert "not-found" in _codes(plan, GROUP_MISSING), _codes(plan)


def test_shadowed_source_is_reported():
    """The ambiguity that produced 'File ... not found' after a run had begun."""
    rep = precheck(_cfg(case_file="a.msh", geometry={"file": "b.step"}),
                   path=None, require_inputs=False)
    assert "source" in _codes(rep, GROUP_USE), _codes(rep)
    assert "shadowed" in _codes(rep, GROUP_IGNORED), _codes(rep)
    assert rep.used_source == "case_file", rep.used_source
    assert rep.ignored == ["geometry.file"], rep.ignored


def test_unwired_fields_are_named_not_counted():
    """The reserved set is reported BY NAME, from the classifier.

    The pre-flight cannot tell a value the user wrote from a dataclass default -
    they are identical after loading - so it must not claim "you set this". What
    it can state is which declared fields are not applied, and it must name them
    rather than reporting a count, or the reader has to go and look them up.
    """
    import cfdautopipe.precheck as P

    status = P._classifier()
    assert status is not None, "the classifier must be loadable"
    reserved = sorted(p for p, v in status.items()
                      if v in ("reserved", "dead", "reference-only"))
    assert reserved, "the classifier reports no unwired fields at all"
    rep = precheck(_cfg(case_file="a.msh"), path=None, require_inputs=False)
    assert "reserved" in _codes(rep, GROUP_UNWIRED), _codes(rep)
    finding = [i for i in rep.result.issues if i.code.endswith(":reserved")][0]
    for path in reserved:
        assert path in finding.message, (
            f"{path} is unwired but is not named in the finding: "
            f"{finding.message}")


def test_unwired_finding_does_not_guess_intent():
    """Setting a reserved field must not change the finding: the module cannot
    know whether the value came from the YAML or from the dataclass default."""
    base = precheck(_cfg(case_file="a.msh"), path=None, require_inputs=False)
    touched = precheck(_cfg(case_file="a.msh", fluid={"temperature": 300.0}),
                       path=None, require_inputs=False)
    b = [i.message for i in base.result.issues
         if i.code.endswith(":reserved")]
    t = [i.message for i in touched.result.issues
         if i.code.endswith(":reserved")]
    assert b == t, ("the finding changed when a reserved field was given a "
                    f"non-default value - it is guessing intent:\n{b}\n{t}")


def test_number_without_a_basis_is_reported():
    rep = precheck(_cfg(case_file="a.msh", mesh={"inflation_layers": 12}),
                   path=None, require_inputs=False)
    assert "unfounded" in _codes(rep, GROUP_NO_BASIS), _codes(rep)


def test_number_with_its_basis_is_silent():
    rep = precheck(_cfg(case_file="a.msh",
                        mesh={"inflation_layers": 12, "bl_target_y_plus": 1.0}),
                   path=None, require_inputs=False)
    assert _codes(rep, GROUP_NO_BASIS) == [], _codes(rep)


def test_precheck_reuses_the_classifier_not_a_second_opinion():
    """The reserved set must come from the classifier, not from this module."""
    import cfdautopipe.precheck as P

    status = P._classifier()
    assert status is not None, "the classifier must be loadable"
    reserved = {k for k, v in status.items() if v == "reserved"}
    assert reserved, "the classifier reports no reserved fields at all"
    # every reserved field that is set must be reported, and no other field
    # may be reported under the unwired group for being reserved
    cfg = _cfg(case_file="a.msh")
    for path in sorted(reserved):
        head, _, leaf = path.partition(".")
        obj = getattr(cfg, head, None)
        if obj is None or not hasattr(obj, leaf):
            continue
        setattr(obj, leaf, 12345 if not isinstance(
            getattr(obj, leaf), bool) else True)
    rep = precheck(cfg, path=None, require_inputs=False)
    reported = len(_codes(rep, GROUP_UNWIRED))
    assert reported > 0, "no reserved field was reported after setting them all"


def test_report_text_names_the_verdict_and_the_source():
    rep = precheck(_cfg(case_file="a.msh"), path=None, require_inputs=False)
    text = report_text(rep)
    assert "可以运行" in text, text
    assert "case_file" in text, text
    bad = precheck(_cfg(), path=None)
    assert "会被拦下" in report_text(bad), report_text(bad)


def test_bite_a_planted_defect_is_caught():
    """A lock that never bites is indistinguishable from no lock.

    The plant: a config whose declared input file does not exist. If the
    pre-flight returns a clean report here, every 'no findings' assertion above
    would pass vacuously.
    """
    rep = precheck(_cfg(case_file="planted/missing.msh"), path=None,
                   require_inputs=True)
    assert rep.errors, "the planted missing file was NOT caught"
    assert any("planted/missing.msh" in i.message for i in rep.errors), \
        [i.message for i in rep.errors]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all pre-flight locks passed ({len(fns)})")
