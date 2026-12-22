"""Convergence evidence: pure numpy judgement (no Fluent dependency).

Scope of v1 (frozen by review rulings 1-3):

  * **three states only**: ``converged`` / ``not_converged`` / ``insufficient``.
    ``plateau`` is deliberately NOT a verdict - its calibration (how flat, over
    what window) needs real cross-case corpora, so v1 only reports it as a
    warning while its raw primitives go into ``evidence`` from day one.
  * **severity is the action contract**: downstream may only trigger actions on
    ``severity``; ``state`` is for display/statistics. A transient run whose
    inner iterations failed on *some* steps is ``not_converged`` + ``minor``
    (step numbers listed) - NOT the steady-state "whole run failed" meaning.
  * **transient**: no global convergence exists. Per-step inner convergence is
    judged, then aggregated. The "all steps converged -> converged" mapping is
    intentionally STRICT for now (early transient steps commonly miss inner
    convergence); it is marked TEMPORARY and will be relaxed once
    ``inner_converged_ratio`` corpora accumulate. Erring red is loud; erring
    green is silent.
  * **energy imbalance is DISPLAY only**: interpretation depends on a declared
    reference enthalpy, so v1 never judges it (reserved position).

This module must stay importable and testable WITHOUT ANSYS: everything here
takes arrays/dicts, nothing launches a session.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

logger = logging.getLogger("cfdautopipe.convergence")


def check_divergence(history: Sequence[float], iteration: int, *,
                     min_iter: int = 50, rebound_steps: int = 5,
                     hard_value: float = 1.0, hard_iter: int = 100) -> bool:
    """Conservative live residual-rebound detector.

    Rules (all values finite):
    * after ``min_iter``, ``rebound_steps`` consecutive increases;
    * or after ``hard_iter``, latest continuity exceeds ``hard_value``.

    A single wiggle is not enough; this is a kill signal, so it errs on the
    side of NOT terminating a noisy but bounded run.
    """
    vals: List[float] = []
    for x in history:
        try:
            v = float(x)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v):
            vals.append(v)
    if not vals:
        return False
    if int(iteration) >= int(hard_iter) and vals[-1] > float(hard_value):
        return True
    n = max(2, int(rebound_steps))
    if int(iteration) > int(min_iter) and len(vals) >= n:
        window = vals[-n:]
        if all(window[i] > window[i - 1] for i in range(1, len(window))):
            return True
    return False

#: ---- evidence keys: REGISTERED, not free-form --------------------------
#: ``evidence`` is the calibration raw material (ruling 2) and the machine-read
#: part of the verdict. A drifting key name would break any later calibration
#: script against historical ledgers, so new keys must be registered HERE first
#: - the same discipline as config double-registration, moved to the evidence
#: layer. A test asserts ``set(evidence) <= EVIDENCE_KEYS``.
EVIDENCE_KEYS = frozenset({
    # steady
    "mode", "min_samples", "samples", "threshold", "threshold_source",
    "residual_last", "residual_max_last", "residual_ok",
    "monitor_ok", "monitor_checked", "monitor_drift",
    # transient
    "min_steps", "steps", "inner_converged_ratio", "inner_not_converged_steps",
    "inner_not_converged_counts",
    # plateau primitives (calibration material from v1, even though plateau is
    # not a verdict yet)
    "plateau_window", "plateau_slope", "plateau_samples", "plateau_candidate",
    # shared
    "incomplete", "reason", "state", "severity",
})

STATE_CONVERGED = "converged"
STATE_NOT_CONVERGED = "not_converged"
STATE_INSUFFICIENT = "insufficient"
STATES = (STATE_CONVERGED, STATE_NOT_CONVERGED, STATE_INSUFFICIENT)

SEV_OK = "ok"
SEV_MINOR = "minor"
SEV_MAJOR = "major"
SEVERITIES = (SEV_OK, SEV_MINOR, SEV_MAJOR)

#: conservative v1 defaults (both enter config later; same source as
#: solve.convergence so the two cannot drift).
#:
#: ACCOUNTING (ledger): the threshold family below - ``min_samples``,
#: ``min_steps``, ``window`` and the per-spec ``tol`` values in monitors.py -
#: are CODE-SIDE TEMPORARY DEFAULTS, deliberately NOT yet config fields. When
#: any of them is promoted into the config, rule 10 double-registration applies
#: (schema + consumption map). Their semantic calibration waits on corpora,
#: exactly like the transient "all steps converged" strictness; none of them may
#: harden into permanent dogma unnoticed.
DEFAULT_MIN_SAMPLES = 20      # steady: fewer samples -> insufficient
DEFAULT_MIN_STEPS = 5         # transient: fewer time steps -> insufficient
DEFAULT_WINDOW = 10           # trailing window for stability / plateau

#: action contract: only these severities may trigger a downstream action.
ACTION_SEVERITIES = (SEV_MAJOR,)


@dataclass(frozen=True)
class Verdict:
    """Machine-readable judgement.

    ``state``    - one of :data:`STATES` (display/statistics only).
    ``source``   - ``"monitors"`` | ``"transcript"``; the latter is a degraded
                   source and downstream must treat it as low confidence.
    ``severity`` - the ONLY field downstream may act on (:data:`ACTION_SEVERITIES`).
    """

    state: str
    source: str
    severity: str
    reasons: List[str] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"state": self.state, "source": self.source,
                "severity": self.severity, "reasons": list(self.reasons),
                "evidence": dict(self.evidence)}


def _reg_evidence(ev: Mapping[str, Any]) -> Dict[str, Any]:
    """Register-checked evidence: an unregistered key is a programming error."""
    unknown = sorted(set(ev) - EVIDENCE_KEYS)
    if unknown:
        raise AssertionError(
            f"unregistered evidence key(s) {unknown}; register in EVIDENCE_KEYS "
            f"first (calibration raw material must not drift)")
    return dict(ev)


def _finite(vals: Iterable[float]) -> bool:
    return all(isinstance(v, (int, float)) and math.isfinite(float(v))
               for v in vals)


def _tail(vals: Sequence[float], n: int) -> List[float]:
    return [float(v) for v in (vals[-n:] if n > 0 else vals)]


def relative_drift(vals: Sequence[float], window: int = DEFAULT_WINDOW) -> float:
    """Max relative change across the trailing window (``inf`` if unusable).

    Uses the window's own range normalised by its last magnitude - a scale-free
    measure so the same tolerance works for CL (~1) and mfr (~0.01).
    """
    w = _tail(vals, window)
    if len(w) < 2 or not _finite(w):
        return float("inf")
    last = abs(w[-1])
    span = max(w) - min(w)
    if last < 1e-30:
        return float("inf") if span > 1e-30 else 0.0
    return abs(span) / last


def plateau_primitives(vals: Sequence[float],
                       window: int = DEFAULT_WINDOW) -> Dict[str, Any]:
    """Raw plateau material (window / slope / samples / candidate).

    v1 does not judge plateau - it records these so a future threshold can be
    calibrated backwards against runs that were never re-run for the purpose.
    """
    w = _tail(vals, window)
    ev: Dict[str, Any] = {"plateau_window": int(window),
                          "plateau_samples": len(w)}
    if len(w) < 2 or not _finite(w):
        ev.update({"plateau_slope": None, "plateau_candidate": False})
        return ev
    n = len(w)
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(w) / n
    den = sum((x - mx) ** 2 for x in xs)
    slope = 0.0 if den == 0 else sum((x - mx) * (y - my)
                                     for x, y in zip(xs, w)) / den
    scale = max(abs(my), 1e-30)
    rel = abs(slope) / scale
    ev.update({"plateau_slope": float(slope),
               "plateau_candidate": bool(len(w) >= 5 and rel < 1e-3)})
    return ev


def _threshold(cfg: Any) -> Tuple[float, str]:
    """Residual threshold: cfg.solve.convergence['residuals'], else 1e-3.

    (Equation-wise engineering defaults are a future refinement; v1 keeps the
    single existing config value so nothing silently changes meaning.)
    """
    conv = getattr(getattr(cfg, "solve", None), "convergence", None) or {}
    try:
        val = conv.get("residuals")
    except AttributeError:
        val = None
    if val is None:
        return 1e-3, "default"
    return float(val), "config"


def assess_steady(residuals: Mapping[str, Sequence[float]],
                  monitors: Mapping[str, Sequence[float]] | None = None,
                  cfg: Any = None, *,
                  min_samples: int = DEFAULT_MIN_SAMPLES,
                  window: int = DEFAULT_WINDOW,
                  source: str = "monitors") -> Verdict:
    """Steady verdict: residual threshold first, then trailing stability."""
    monitors = dict(monitors or {})
    thr, thr_src = _threshold(cfg)
    # The verdict logic below is the residual-threshold + trailing-stability
    # check.  When the config is unsteady it still judges the final residual,
    # but the label/reason must say "transient" instead of mislabelling the run
    # as steady (steady configs keep the exact historical strings).
    _fluid_time = str(getattr(getattr(cfg, "fluid", None), "time", "") or "").lower()
    _mode = "transient" if _fluid_time == "transient" else "steady"
    ev: Dict[str, Any] = {"mode": _mode, "min_samples": int(min_samples),
                          "threshold": thr, "threshold_source": thr_src}

    series = {k: [float(x) for x in v] for k, v in (residuals or {}).items() if v}
    if not series:
        ev.update({"samples": 0, "incomplete": True, "reason": "no residual data",
                   "state": STATE_INSUFFICIENT, "severity": SEV_MINOR})
        return Verdict(STATE_INSUFFICIENT, source, SEV_MINOR,
                       ["insufficient: 无残差数据（不可判定≠收敛）"],
                       _reg_evidence(ev))

    samples = min(len(v) for v in series.values())
    ev["samples"] = int(samples)
    last = {k: v[-1] for k, v in series.items()}
    ev["residual_last"] = {k: float(v) for k, v in last.items()}
    ev["residual_max_last"] = float(max(last.values()))

    nonfinite = [k for k, v in series.items() if not _finite(v)]
    if nonfinite:
        ev.update({"incomplete": True, "reason": "non-finite residual",
                   "state": STATE_NOT_CONVERGED, "severity": SEV_MAJOR})
        return Verdict(STATE_NOT_CONVERGED, source, SEV_MAJOR,
                       [f"diverged: 非有限残差 {sorted(nonfinite)}"],
                       _reg_evidence(ev))

    if samples < int(min_samples):
        ev.update({"incomplete": True, "reason": "too few samples",
                   "state": STATE_INSUFFICIENT, "severity": SEV_MINOR})
        return Verdict(STATE_INSUFFICIENT, source, SEV_MINOR,
                       [f"insufficient samples: {samples} < {int(min_samples)}"
                        "（样本不足≠收敛）"],
                       _reg_evidence(ev))

    # residual threshold
    worst = max(last.values())
    res_ok = worst < thr
    ev["residual_ok"] = bool(res_ok)
    reasons: List[str] = []
    if not res_ok:
        bad = sorted(k for k, v in last.items() if v >= thr)
        ev.update({"state": STATE_NOT_CONVERGED, "severity": SEV_MAJOR})
        return Verdict(STATE_NOT_CONVERGED, source, SEV_MAJOR,
                       [f"{_mode}: residual not converged "
                        f"({', '.join(bad)} >= {thr:g})"],
                       _reg_evidence(ev))

    # trailing stability of whatever monitor quantities were provided
    checked = 0
    drift: Dict[str, float] = {}
    for key, vals in monitors.items():
        d = relative_drift(vals, window)
        drift[key] = d
        checked += 1
    ev.update({"monitor_checked": sorted(monitors), "monitor_drift": drift})
    unstable = sorted(k for k, d in drift.items() if d > 1e-3)
    mon_ok = not unstable
    ev["monitor_ok"] = bool(mon_ok)

    # plateau primitives always recorded (calibration material)
    ev.update(plateau_primitives(next(iter(series.values())), window))

    if not mon_ok:
        ev.update({"state": STATE_NOT_CONVERGED, "severity": SEV_MAJOR})
        return Verdict(STATE_NOT_CONVERGED, source, SEV_MAJOR,
                       [f"{_mode}: residual ok but monitor drifting "
                        f"({', '.join(unstable)})"],
                       _reg_evidence(ev))

    if ev.get("plateau_candidate"):
        reasons.append("plateau: 残差平台但未达阈值判据（v1 仅告警，不判定）")
    ev.update({"state": STATE_CONVERGED, "severity": SEV_OK})
    return Verdict(STATE_CONVERGED, source, SEV_OK, reasons, _reg_evidence(ev))


def assess_transient(per_step_residuals: Sequence[Mapping[str, Sequence[float]]],
                     monitors: Mapping[str, Sequence[float]] | None = None,
                     cfg: Any = None, *,
                     min_steps: int = DEFAULT_MIN_STEPS,
                     window: int = DEFAULT_WINDOW,
                     source: str = "monitors") -> Verdict:
    """Transient verdict: per-step inner convergence, then aggregation.

    NO global convergence exists in a transient run - judging one would be a
    category error. The strictness of the ``all steps`` mapping is TEMPORARY
    (see module docstring) and is expected to be relaxed once
    ``inner_converged_ratio`` corpora exist.
    """
    monitors = dict(monitors or {})
    thr, thr_src = _threshold(cfg)
    steps = list(per_step_residuals or [])
    ev: Dict[str, Any] = {"mode": "transient", "min_steps": int(min_steps),
                          "steps": len(steps), "threshold": thr,
                          "threshold_source": thr_src}

    if len(steps) < int(min_steps):
        ev.update({"incomplete": True, "reason": "too few time steps",
                   "inner_converged_ratio": (0.0 if not steps else None),
                   "inner_not_converged_steps": [],
                   "inner_not_converged_counts": {},
                   "state": STATE_INSUFFICIENT, "severity": SEV_MINOR})
        return Verdict(STATE_INSUFFICIENT, source, SEV_MINOR,
                       [f"insufficient: {len(steps)} < {int(min_steps)} "
                        "时间步（样本不足≠收敛）"],
                       _reg_evidence(ev))

    ok_steps: List[int] = []
    bad_steps: List[int] = []
    bad_counts: Dict[str, int] = {}
    incomplete = False
    for i, step in enumerate(steps):
        series = {k: [float(x) for x in v] for k, v in (step or {}).items() if v}
        if not series:
            incomplete = True
            bad_steps.append(i)
            continue
        worst = max(v[-1] for v in series.values())
        if not all(_finite(v) for v in series.values()):
            for k, v in series.items():
                if not _finite(v):
                    bad_counts[k] = bad_counts.get(k, 0) + 1
            bad_steps.append(i)
            continue
        if worst < thr:
            ok_steps.append(i)
        else:
            bad_steps.append(i)
            for k, v in series.items():
                if v[-1] >= thr:
                    bad_counts[k] = bad_counts.get(k, 0) + 1

    total = len(steps)
    ratio = len(ok_steps) / total
    ev.update({"inner_converged_ratio": float(ratio),
               "inner_not_converged_steps": bad_steps,
               "inner_not_converged_counts": bad_counts})

    # monitor stability is a STEADY criterion; for transient it is only
    # recorded, never judged (a transient quantity legitimately evolves).
    ev["monitor_checked"] = sorted(monitors)
    ev["monitor_ok"] = None
    ev["monitor_drift"] = {k: relative_drift(v, window) for k, v in monitors.items()}

    if bad_steps:
        ev.update({"incomplete": bool(incomplete),
                   "reason": "inner iterations not converged on some steps",
                   "state": STATE_NOT_CONVERGED, "severity": SEV_MINOR})
        return Verdict(STATE_NOT_CONVERGED, source, SEV_MINOR,
                       [f"transient: {len(bad_steps)}/{total} 步内迭代未收敛"
                        f"（步号 {bad_steps[:12]}{'...' if len(bad_steps) > 12 else ''}）"],
                       _reg_evidence(ev))

    ev.update({"incomplete": False, "state": STATE_CONVERGED, "severity": SEV_OK})
    return Verdict(STATE_CONVERGED, source, SEV_OK,
                   [f"transient: {total}/{total} 步内迭代收敛"
                    "（全收敛映射为临时从严，待语料放宽）"],
                   _reg_evidence(ev))


def may_trigger_action(verdict: Verdict) -> bool:
    """The action contract in one place: only ``severity`` gates actions."""
    return verdict.severity in ACTION_SEVERITIES
