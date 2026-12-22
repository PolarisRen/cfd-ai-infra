"""Slice 4 ③ (+ review 口径 A): the consumption checker must separate 施加点 from 引用点.

Machine produces FACTS only (where a field is arg/assign/branch/read);
branch semantics are NEVER guessed - gate is a human GATE_FIELDS registry.
Dynamic access (getattr) -> unknown, NEVER dead (a false-red is catchable; a
silent "dead" is not).

Six states per field: applied / gate / reference-only / reserved / dead /
unknown. ``reserved`` was added by review 口径 A: a 预留 reason with zero
sites is a RESERVED interface (kept with its 解除条件), not dead acquisition -
"not consumed" and "no longer exists" are different concepts.

Four-point calibration: mesh.refinement (reference-only) / fluid.temperature
(reserved: 预留 + no site) / mesh.final_zones (REMOVED from the schema) /
boundary.use_case_bcs (gate).

Run: python tests/test_config_classification.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from check_config_consumption import (  # noqa: E402
    GATE_FIELDS, NON_APPLY_CALLEES, NON_CONSUMED, REMOVED_KEYS,
    classify_status, field_status,
)


def test_classify_status_semantics():
    """classify_status stays FACTS-only; the reason refinement is one level up."""
    assert classify_status([]) == "dead"
    assert classify_status([{"kind": "dynamic"}]) == "unknown"
    assert classify_status([{"kind": "read"}]) == "reference-only"
    assert classify_status([{"kind": "branch"}]) == "reference-only"
    assert classify_status([{"kind": "arg", "apply": True}]) == "applied"
    assert classify_status([{"kind": "assign", "apply": True}]) == "applied"
    # an apply site anywhere wins over read/branch noise
    assert classify_status([{"kind": "read"},
                            {"kind": "arg", "apply": True}]) == "applied"


def test_calibration_mesh_refinement_reference_only():
    st = field_status()
    assert st["mesh.refinement"] == "reference-only", st["mesh.refinement"]
    assert "mesh.refinement" in NON_CONSUMED


def test_calibration_temperature_reserved():
    # slice 4 ②: probe proved the node is "not active" in covered scenarios ->
    # NOT wired (a no-op wire is the pretty false-green) -> whitelisted.
    # review 口径 A: a 预留 reason + zero sites is RESERVED, not dead.
    st = field_status()
    assert st["fluid.temperature"] == "reserved", st["fluid.temperature"]
    assert "fluid.temperature" in NON_CONSUMED
    assert "预留" in str(NON_CONSUMED["fluid.temperature"])


def test_removed_keys_are_not_states():
    """A deleted field lives in REMOVED_KEYS, not in the state distribution."""
    st = field_status()
    assert "mesh.final_zones" not in st, "a removed field must not have a state"
    assert "mesh.final_zones" in REMOVED_KEYS
    assert "mesh.final_zones" not in NON_CONSUMED


def test_calibration_use_case_bcs_gate():
    assert "boundary.use_case_bcs" in GATE_FIELDS, "gate registry missing field"
    assert field_status()["boundary.use_case_bcs"] == "gate"


def test_bite_gate_lock_detects_an_applied_gate():
    """In-process bite: put an APPLIED field back into the gate registry.

    This proves gate_lock() reads the facts layer instead of its own answer: an
    applied field in GATE_FIELDS becomes ``gate`` in field_status() (the
    short-circuit), so a lock built on field_status() would happily report
    nothing wrong. No file is planted (tmp_path discipline).
    """
    from check_config_consumption import GATE_FIELDS, gate_lock

    original = dict(GATE_FIELDS)
    try:
        GATE_FIELDS["report.auto"] = (
            "deliberately wrong: applied by outer report_hook, not a gate")
        bad = gate_lock()
        assert bad == ["report.auto: facts-layer status is 'applied', so it is "
                       "not a branch-only gate (has an apply site or dynamic "
                       "access)"], bad
        # and field_status still says "gate" -> that is exactly the trap
        assert field_status()["report.auto"] == "gate", (
            "the short-circuit should mask the violation (that is why the lock "
            "must not use field_status)")
    finally:
        GATE_FIELDS.clear()
        GATE_FIELDS.update(original)
    assert gate_lock() == [], "lock did not return to green after restore"


def test_non_apply_callees_frozen():
    for n in ("print", "getattr", "str", "dumps", "append_run_event",
              "_config_static_warnings", "_collect_config_warnings"):
        assert n in NON_APPLY_CALLEES, f"NON_APPLY missing {n}"


def test_gate_registry_has_reasons():
    for field, reason in GATE_FIELDS.items():
        assert reason, f"gate {field} has no reason"


def test_gate_lock_reads_the_facts_layer():
    """Every gate must still be branch-only (review ruling: bypass the short-circuit).

    ``field_status()`` short-circuits on GATE_FIELDS, so a check built on it
    would read its own answer; ``gate_lock()`` reads ``classify_status``
    directly. This also locks the ruling-(b) decision: ``report.auto`` has an
    apply site and is therefore NOT a gate.
    """
    from check_config_consumption import (
        GATE_FIELDS, applied_note_violations, classify_status, field_mapping,
        gate_lock,
    )
    assert gate_lock() == [], gate_lock()
    assert "report.auto" not in GATE_FIELDS, (
        "report.auto has an apply site (outer report_hook.py) - ruling (b) "
        "moved it out of the gate registry")
    assert applied_note_violations() == [], applied_note_violations()
    fm = field_mapping()
    for key in GATE_FIELDS:
        facts = classify_status(fm.get(key, []))
        assert facts in ("dead", "reference-only"), (key, facts)


if __name__ == "__main__":
    test_classify_status_semantics()
    test_calibration_mesh_refinement_reference_only()
    test_calibration_temperature_reserved()
    test_removed_keys_are_not_states()
    test_calibration_use_case_bcs_gate()
    test_non_apply_callees_frozen()
    test_gate_registry_has_reasons()
    test_gate_lock_reads_the_facts_layer()
    test_bite_gate_lock_detects_an_applied_gate()
    print("all config-classification tests passed")
