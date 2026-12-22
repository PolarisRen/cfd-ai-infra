"""Boundary type-consistency gate: silent retyping forbidden, explicit allowed.

ONE table (``boundary.evaluate_retype``), THREE carriers (validation / execution
/ journal). Principle: silent retyping is the disease, explicit retyping is an
operation - the gate blocks "type differs and nobody knows", never "type
differs".

Verdicts: match / redundant / explicit / undeclared / unchecked.

Pre-registered judgments (split so a failure names the broken rule):
  main      : wall-type zone + velocity-inlet, no retype -> ERROR / raise
  control1  : same + retype:true                         -> info + allowed
  control2  : known_zone_types=None                      -> no block + visible skip

Run: python tests/test_boundary_retype.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig          # noqa: E402
from cfdautopipe.validation import ConfigValidator       # noqa: E402
from cfdautopipe.drivers.fluent import build_journal     # noqa: E402
from cfdautopipe import boundary as B                    # noqa: E402


def _cfg(spec):
    return SimulationConfig.from_dict({
        "name": "t", "geometry": {"file": "x"},
        "boundary": {"boundaries": {"in1": spec}},
    })


def _codes(v):
    return {i.code for i in v.result.issues}


def _validate(spec, ztypes):
    v = ConfigValidator(_cfg(spec), known_zone_types=ztypes)
    v.check_boundary_types()
    return v


# --- the shared pure function (single source of truth) --------------------

def test_verdict_table():
    E = B.evaluate_retype
    assert E("velocity-inlet", "velocity-inlet", False) == B.VERDICT_MATCH
    assert E("velocity-inlet", "velocity-inlet", True) == B.VERDICT_REDUNDANT
    assert E("velocity-inlet", "wall", True) == B.VERDICT_EXPLICIT
    assert E("velocity-inlet", "wall", False) == B.VERDICT_UNDECLARED
    assert E("velocity-inlet", None, False) == B.VERDICT_UNCHECKED
    assert E("velocity-inlet", None, True) == B.VERDICT_UNCHECKED
    # spelling variants collapse (normalize_type inside the table)
    assert E("Pressure_Far_Field", "pressure-far-field",
             False) == B.VERDICT_MATCH


# --- validation carrier ---------------------------------------------------

def test_validation_main_errors():
    v = _validate({"type": "velocity-inlet", "magnitude": 1.0},
                  {"in1": "wall"})
    assert "boundary.retype_undeclared" in _codes(v), _codes(v)
    assert v.result.errors, "main judge must be an ERROR"


def test_validation_control1_explicit():
    v = _validate({"type": "velocity-inlet", "magnitude": 1.0, "retype": True},
                  {"in1": "wall"})
    assert "boundary.retype_undeclared" not in _codes(v)
    assert "boundary.retype_explicit" in _codes(v)
    assert not v.result.errors


def test_validation_control2_unchecked():
    v = _validate({"type": "velocity-inlet", "magnitude": 1.0}, None)
    assert not v.result.errors
    assert "boundary.type_consistency_unchecked" in _codes(v)


def test_validation_redundant_visible():
    v = _validate({"type": "wall", "retype": True}, {"in1": "wall"})
    assert not v.result.errors
    assert "boundary.retype_redundant" in _codes(v)


def test_validate_config_plumb():
    from cfdautopipe import validation as V
    res = V.validate_config(_cfg({"type": "velocity-inlet", "magnitude": 1.0}),
                            known_zone_types={"in1": "wall"})
    assert any(i.code == "boundary.retype_undeclared" for i in res.issues)


# --- execution carrier (stub session) -------------------------------------

class _Z:
    def __getattr__(self, k):
        return _Z()

    def __setattr__(self, k, v):
        object.__setattr__(self, k, v)


class _Node:
    def __init__(self, zones):
        self._zones = list(zones)

    def __call__(self):
        return list(self._zones)

    def __getitem__(self, k):
        return _Z()


class _Bc:
    def __init__(self, fam2zones):
        self._f = dict(fam2zones)
        self.retyped = []

    def __call__(self):
        return list(self._f)

    def __getattr__(self, fam):
        return _Node(self._f.get(fam, []))

    def set_zone_type(self, zone_list=None, new_type=None):
        self.retyped.append((list(zone_list or []), new_type))


class _BcUnreadable:
    def __call__(self):
        raise RuntimeError("no session")

    def __getattr__(self, k):
        return _Node([])

    def set_zone_type(self, **k):
        pass


def _sess(bc):
    return type("S", (), {"setup": type("P", (), {
        "boundary_conditions": bc})()})()


def test_exec_main_raises():
    bc = _Bc({"wall": ["in1"]})
    try:
        B.apply_boundary(_sess(bc), "in1",
                         {"type": "velocity-inlet", "magnitude": 1.0})
    except ValueError as exc:
        assert "silent retype" in str(exc)
    else:
        raise AssertionError("silent retype must raise")
    assert bc.retyped == [], "gate must raise BEFORE any set_zone_type"


def test_exec_control1_allowed():
    bc = _Bc({"wall": ["in1"]})
    t = B.apply_boundary(_sess(bc), "in1",
                         {"type": "velocity-inlet", "magnitude": 1.0,
                          "retype": True})
    assert t == "velocity-inlet"
    assert bc.retyped and bc.retyped[0][1] == "velocity-inlet"


def test_exec_unreadable_skips():
    t = B.apply_boundary(_sess(_BcUnreadable()), "in1",
                         {"type": "velocity-inlet", "magnitude": 1.0})
    assert t == "velocity-inlet"


# --- journal carrier (the audit ledger) -----------------------------------

def test_journal_comments():
    # explicit -> // RETYPE:
    j = build_journal(_cfg({"type": "velocity-inlet", "magnitude": 1.0,
                            "retype": True}), known_zone_types={"in1": "wall"})
    assert "// RETYPE: in1 : velocity-inlet" in j, j
    # undeclared -> // RETYPE-UNDECLARED: (offline can flag the conflict)
    j = build_journal(_cfg({"type": "velocity-inlet", "magnitude": 1.0}),
                      known_zone_types={"in1": "wall"})
    assert "// RETYPE-UNDECLARED: in1 : velocity-inlet" in j, j
    # a zone with no readout -> // RETYPE-CHECK-SKIPPED:
    j = build_journal(_cfg({"type": "velocity-inlet", "magnitude": 1.0}),
                      known_zone_types={"other": "wall"})
    assert "// RETYPE-CHECK-SKIPPED: in1" in j, j
    # default (offline, no readout at all) -> // RETYPE-CHECK-SKIPPED:
    j = build_journal(_cfg({"type": "velocity-inlet", "magnitude": 1.0}))
    assert "// RETYPE-CHECK-SKIPPED: in1" in j, j


if __name__ == "__main__":
    test_verdict_table()
    test_validation_main_errors()
    test_validation_control1_explicit()
    test_validation_control2_unchecked()
    test_validation_redundant_visible()
    test_validate_config_plumb()
    test_exec_main_raises()
    test_exec_control1_allowed()
    test_exec_unreadable_skips()
    test_journal_comments()
    print("all boundary_retype tests passed")
