"""Convergence evidence locks (T1, synthetic, NO ANSYS / NO licence).

Locks:
  * seven states: steady converged / not_converged / nan / insufficient,
    transient all-converged / partial-steps / too-few-steps;
  * severity is the ACTION contract (transient partial == minor, steady fail ==
    major) and only major may trigger an action;
  * evidence top-level keys are REGISTERED (calibration material must not drift;
    an unregistered key is a programming error, not a silent free-form add);
  * plateau raw primitives are recorded from v1 even though plateau is not a
    verdict (ruling 2: calibration material accrues from day one);
  * a source-only-``transcript`` verdict never claims monitor confidence.

Run: python tests/test_convergence.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.convergence as C          # noqa: E402
from cfdautopipe.config import SimulationConfig   # noqa: E402


def _cfg(residuals=1e-3):
    return SimulationConfig.from_dict({
        "name": "conv", "output_dir": ".",
        "solve": {"convergence": {"residuals": residuals}, "max_iterations": 500},
    })


def _decay(n=60, start=1e-1, floor=1e-6):
    """A residual series that decays geometrically to a floor."""
    out = []
    for i in range(n):
        v = start * (0.8 ** i)
        out.append(max(v, floor))
    return out


# ---------------------------------------------------------------- steady ----
def test_s1_steady_converged():
    v = C.assess_steady({"continuity": _decay(), "x-velocity": _decay()},
                        cfg=_cfg())
    assert v.state == C.STATE_CONVERGED, v
    assert v.severity == C.SEV_OK, v
    assert v.source == "monitors", v
    assert not C.may_trigger_action(v), "ok must not trigger an action"


def test_s2_steady_not_converged_major():
    flat = [1.0] * 60
    v = C.assess_steady({"continuity": flat}, cfg=_cfg(1e-3))
    assert v.state == C.STATE_NOT_CONVERGED, v
    assert v.severity == C.SEV_MAJOR, v
    assert C.may_trigger_action(v), "a real non-convergence may trigger action"
    assert v.reasons and v.reasons[0].startswith("steady:"), v.reasons


def test_s3_steady_nan_is_major_not_green():
    bad = _decay()
    bad[40] = float("nan")
    v = C.assess_steady({"continuity": bad}, cfg=_cfg())
    assert v.state == C.STATE_NOT_CONVERGED, v
    assert v.severity == C.SEV_MAJOR, v
    assert "非有限" in v.reasons[0], v.reasons


def test_s4_steady_insufficient_is_not_green():
    v = C.assess_steady({"continuity": _decay(n=3)}, cfg=_cfg())
    assert v.state == C.STATE_INSUFFICIENT, v
    assert v.severity == C.SEV_MINOR, v
    assert not C.may_trigger_action(v)
    assert "insufficient" in v.reasons[0], v.reasons
    assert v.evidence["samples"] == 3, v.evidence


def test_s5_steady_monitor_drift_blocks_green():
    """Residual under threshold but CL still drifting -> not converged."""
    v = C.assess_steady({"continuity": _decay()},
                        {"CL": [0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3]},
                        cfg=_cfg())
    assert v.state == C.STATE_NOT_CONVERGED, v
    assert v.severity == C.SEV_MAJOR, v
    assert "monitor drifting" in v.reasons[0], v.reasons


# ------------------------------------------------------------- transient ----
def test_t1_transient_all_steps_converged():
    steps = [{"continuity": _decay(n=30)} for _ in range(6)]
    v = C.assess_transient(steps, cfg=_cfg())
    assert v.state == C.STATE_CONVERGED, v
    assert v.severity == C.SEV_OK, v
    assert v.evidence["inner_converged_ratio"] == 1.0, v.evidence
    assert "临时从严" in v.reasons[0], v.reasons


def test_t2_transient_partial_steps_is_minor():
    """The contract lock: partial inner convergence is minor, never major."""
    ok = {"continuity": _decay(n=30)}
    bad = {"continuity": [1.0] * 30}
    steps = [ok, ok, bad, ok, bad, ok, ok]
    v = C.assess_transient(steps, cfg=_cfg())
    assert v.state == C.STATE_NOT_CONVERGED, v
    assert v.severity == C.SEV_MINOR, (
        "transient partial-step must be MINOR (downstream must not treat it as "
        f"a whole-run failure): {v}")
    assert not C.may_trigger_action(v), "minor must not trigger an action"
    assert v.reasons[0].startswith("transient: 2/7"), v.reasons
    assert v.evidence["inner_not_converged_steps"] == [2, 4], v.evidence
    assert abs(v.evidence["inner_converged_ratio"] - 5 / 7) < 1e-9, v.evidence


def test_t3_transient_too_few_steps_is_insufficient():
    v = C.assess_transient([{"continuity": _decay(n=30)}] * 2, cfg=_cfg())
    assert v.state == C.STATE_INSUFFICIENT, v
    assert v.severity == C.SEV_MINOR, v
    assert "时间步" in v.reasons[0], v.reasons


def test_t4_transient_monitor_stability_is_not_judged():
    """A rising transient monitor must NOT make the verdict red (steady-only)."""
    steps = [{"continuity": _decay(n=30)} for _ in range(6)]
    rising = [float(i) for i in range(10)]
    v = C.assess_transient(steps, {"t_avg": rising}, cfg=_cfg())
    assert v.state == C.STATE_CONVERGED, v
    assert v.evidence["monitor_ok"] is None, (
        "transient must record monitor drift but never judge it")


# ----------------------------------------------------------------- locks ----
def test_l1_severity_action_contract():
    assert C.ACTION_SEVERITIES == (C.SEV_MAJOR,), C.ACTION_SEVERITIES
    for sev in C.SEVERITIES:
        assert sev in (C.SEV_OK, C.SEV_MINOR, C.SEV_MAJOR)


def test_l2_evidence_keys_registered():
    """Every produced key must be registered; an unknown key must raise."""
    v = C.assess_steady({"continuity": _decay()}, {"CL": [1.0] * 12}, cfg=_cfg())
    unregistered = set(v.evidence) - C.EVIDENCE_KEYS
    assert not unregistered, f"unregistered evidence key(s): {sorted(unregistered)}"
    try:
        C._reg_evidence({"totally_new_key": 1})
    except AssertionError as exc:
        assert "unregistered evidence key" in str(exc), exc
    else:
        raise AssertionError("an unregistered evidence key must raise")


def test_l3_plateau_primitives_recorded_from_v1():
    """Ruling 2: plateau is not a verdict, but its raw material is recorded."""
    v = C.assess_steady({"continuity": [1e-5] * 60}, cfg=_cfg())
    for key in ("plateau_window", "plateau_slope", "plateau_samples",
                "plateau_candidate"):
        assert key in v.evidence, f"missing calibration key {key}: {v.evidence}"
    assert v.evidence["plateau_candidate"] is True, v.evidence
    assert v.state in C.STATES, v
    assert all("plateau" != s for s in C.STATES), "plateau must not be a state"


def test_l4_transcript_source_is_marked():
    v = C.assess_steady({"continuity": _decay()}, cfg=_cfg(), source="transcript")
    assert v.source == "transcript", v
    assert v.source != "monitors", "a degraded source must stay visible"


def test_l5_threshold_source_is_recorded():
    v1 = C.assess_steady({"continuity": _decay()}, cfg=_cfg(1e-4))
    assert v1.evidence["threshold"] == 1e-4, v1.evidence
    assert v1.evidence["threshold_source"] == "config", v1.evidence
    v2 = C.assess_steady({"continuity": _decay()},
                         cfg=SimulationConfig.from_dict({"name": "x"}))
    assert v2.evidence["threshold_source"] == "default", v2.evidence


def test_l6_empty_input_is_insufficient_not_converged():
    v = C.assess_steady({}, cfg=_cfg())
    assert v.state == C.STATE_INSUFFICIENT, v
    assert v.severity != C.SEV_OK, v


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all convergence locks passed ({len(fns)})")
