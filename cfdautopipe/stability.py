"""Read-only static-stability / trim postprocessor for CFD study plans (route B P0).

Pure Python: reads a study plan (mapping or JSON path) and its v2 result
snapshots (mappings, paths or explicit reading-error records), and returns a
deterministic, status-bearing ``stability_result`` mapping.  It never imports a
solver, launches Fluent, writes a snapshot, or produces a report.

Statuses are exactly ``PASS / WARN / FAIL / NOT_RUN``.  Every derived quantity
is a mapping with ``status, value, unit, reasons, caveats, source_runs,
inputs_used`` (plus method-specific diagnostics).  ``NOT_RUN`` and ``FAIL``
never carry a numeric value.

Conventions and units (canonical, confirmed explicitly by the plan AND every
used snapshot before any numeric derivation is allowed):

* axial coordinate x is positive toward the tail (``body_x_aft = +X``);
* normal force is positive up (``normal = +Y``);
* pitch moment is positive nose-up about ``+Z`` (right-hand rule);
* alpha is positive nose-up in the XY plane, in degrees;
* C_N = F_y / (q_inf * S_ref);
* C_m,ref = M_z,ref / (q_inf * S_ref * d_ref) about the reported moment center;
* C_m,CG = C_m,ref + (x_CG - x_ref) / d_ref * C_N;
* x_CP - x_ref = -d_ref * C_m,ref / C_N;
* x_NP - x_ref = -d_ref * C_m_alpha,ref / C_N_alpha;
* SM_d = (x_NP - x_CG) / d_ref = -C_m_alpha,CG / C_N_alpha;
* delta is the effective pitch-equivalent mesh-variant deflection in degrees,
  used exactly as declared by the plan (no sign reversal);
* trim uses the local fixed-alpha linear model
  C_m,CG(alpha_t, delta) = intercept + C_m_delta * delta,
  delta_trim(alpha_t) = -intercept / C_m_delta.

Trim is only a moment-balance statement, never proof of inherent static or
dynamic stability.  No CG means no static margin or trim.  No explicit delta
variants means no C_m_delta / trim.  Unsupported dimensions (nonzero beta,
spin/rates, side force, roll/yaw control derivatives, dynamic stability, hinge
moment) stay ``NOT_RUN``; they are never fabricated.
"""
from __future__ import annotations

import hashlib
import json
import math
import numbers
import os
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from cfdautopipe.mesh_contract import MeshInventory, sha256_canonical
from cfdautopipe.study_plan import compute_plan_hash

STABILITY_MODULE_VERSION = "0.1.0"
STABILITY_RESULT_SCHEMA_VERSION = "1.0"
STABILITY_CASE_SCHEMA_VERSION = "1.0"
DOMAIN = "cfd"
ANALYSIS_TYPE = "steady_static_stability_trim"
VALID_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")
SUPPORTED_PLAN_TEMPLATE_IDS = ("fin_static_stability_trim", "steady_aero_study")

#: Small-alpha linear fit policy (single fixed Mach, fixed zero/baseline delta).
MIN_BASELINE_POINTS = 3
MIN_ALPHA_SPAN_DEG = 2.0
MIN_DELTA_POINTS = 3
MIN_R2 = 0.98
NEGLIGIBLE_CN_ALPHA = 1e-9          # per degree; SM/NP singular threshold
NEGLIGIBLE_CM_ALPHA = 1e-9          # per degree; neutral-slope text threshold
NEGLIGIBLE_CM_DELTA = 1e-9          # per degree; trim division guard
NEGLIGIBLE_CN_VALUE = 1e-12         # CP point division guard

REFERENCE_REL_TOL = 1e-9
ANGLE_MATCH_TOL_DEG = 1e-6
CG_MATCH_TOL_M = 1e-8

_MODEL_CONVENTION = {
    "coordinate_system": "solver_body_cartesian",
    "body_x_aft": "+X",
    "normal_positive": "+Y",
    "side_positive": "+Z",
    "pitch_moment_positive": "+Z",
    "pitch_moment_positive_means": "nose_up",
    "alpha_positive": "nose_up",
    "alpha_plane": "XY",
    "alpha_unit": "deg",
    "delta_unit": "deg",
    "length_unit": "m",
}

_FORMULAS = {
    "C_N": "F_y / (q_inf * S_ref)",
    "C_m_ref": "M_z,ref / (q_inf * S_ref * d_ref)",
    "C_m_CG": "C_m_ref + ((x_CG - x_ref) / d_ref) * C_N",
    "x_CP": "x_ref - d_ref * (C_m_ref / C_N)",
    "x_bar_CP": "(x_CP - x_ref) / d_ref = -C_m_ref / C_N",
    "C_m_alpha_CG": "C_m_alpha_CG = C_m_alpha_ref + ((x_CG - x_ref) / d_ref) * C_N_alpha",
    "x_NP": "x_ref - d_ref * C_m_alpha_ref / C_N_alpha",
    "SM_d": "(x_NP - x_CG) / d_ref = -C_m_alpha_CG / C_N_alpha",
    "C_m_delta": "d(C_m_CG)/d(delta) at fixed alpha_t and Mach",
    "C_N_delta": "d(C_N)/d(delta) at fixed alpha_t and Mach",
    "delta_trim": "-C_m_at_delta0 / C_m_delta at fixed alpha_t and Mach",
}

_FIT_CAVEATS = [
    "ordinary least squares over the available small-angle linear range",
    "single fixed Mach group and fixed baseline/declared delta class only",
    "not a validation-grade nonlinear, multi-Mach, dynamic or uncertainty model",
]

_AUTHORS = {"module": "cfdautopipe.stability", "module_version": STABILITY_MODULE_VERSION}


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _positive(value: Any) -> Optional[float]:
    f = _finite(value)
    return f if f is not None and f > 0.0 else None


def _vec3(value: Any) -> Optional[List[float]]:
    if isinstance(value, (str, bytes, Mapping)):
        return None
    if not isinstance(value, (list, tuple)):
        return None
    if len(value) != 3:
        return None
    vals = [_finite(v) for v in value]
    return [float(v) for v in vals] if all(v is not None for v in vals) else None


def _close(a: float, b: float, rel_tol: float = REFERENCE_REL_TOL,
           abs_tol: float = 1e-12) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)


def _vec_close(a: Sequence[float], b: Sequence[float],
               rel_tol: float = REFERENCE_REL_TOL, abs_tol: float = 1e-9) -> bool:
    return len(a) == len(b) and all(_close(x, y, rel_tol, abs_tol) for x, y in zip(a, b))


def _unique(items: Iterable[Any]) -> List[Any]:
    out: List[Any] = []
    seen = set()
    for item in items:
        key = item if isinstance(item, (str, int, float, bool, type(None))) else repr(item)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _strings(items: Iterable[Any], *, sort: bool = True) -> List[str]:
    vals = _unique(str(x) for x in items if x is not None and str(x) != "")
    return sorted(vals) if sort else vals


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        f = float(value)
        return f if math.isfinite(f) else None
    return str(value)


def _metric(
    status: str,
    *,
    value: Optional[float] = None,
    unit: str = "1",
    reasons: Iterable[Any] = (),
    caveats: Iterable[Any] = (),
    source_runs: Iterable[Any] = (),
    inputs_used: Optional[Mapping[str, Any]] = None,
    **extra: Any,
) -> Dict[str, Any]:
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid status {status!r}")
    if status in ("NOT_RUN", "FAIL"):
        value = None
    elif value is not None:
        f = _finite(value)
        if f is None:
            raise ValueError(f"status {status} requires a finite numeric value or None")
        value = f
    out: Dict[str, Any] = {
        "status": status,
        "value": value,
        "unit": unit,
        "reasons": _strings(reasons),
        "caveats": _strings(caveats),
        "source_runs": _strings(source_runs, sort=False),
        "inputs_used": _jsonable(dict(inputs_used or {})),
    }
    for k, v in extra.items():
        out[k] = _jsonable(v)
    if "quality" not in out:
        out["quality"] = {
            "PASS": "strict_evidence", "WARN": "engineering_warn",
            "FAIL": "failed", "NOT_RUN": "not_run",
        }[status]
    return out


def fit_linear(xs: Sequence[Any], ys: Sequence[Any]) -> Dict[str, Any]:
    """Ordinary least squares y = slope*x + intercept; never raises on bad data.

    Returns a structural result with ``ok``/``status``.  Insufficient points,
    non-finite inputs, mismatched lengths or zero x variance produce
    ``ok=False, slope/intercept/r2=None`` and explicit reasons (never a fake 0).
    """
    reasons: List[str] = []
    xvals: List[float] = []
    yvals: List[float] = []
    try:
        xlist = list(xs)
        ylist = list(ys)
    except TypeError:
        xlist, ylist = [], []
        reasons.append("inputs_not_iterable")
    n_input = min(len(xlist), len(ylist))
    if len(xlist) != len(ylist):
        reasons.append("length_mismatch")
    for i in range(n_input):
        fx = _finite(xlist[i])
        fy = _finite(ylist[i])
        if fx is None:
            reasons.append(f"non_finite_x_at_{i}")
        if fy is None:
            reasons.append(f"non_finite_y_at_{i}")
        if fx is not None and fy is not None:
            xvals.append(fx)
            yvals.append(fy)
    n = len(xvals)
    distinct_x = sorted(set(xvals))
    base: Dict[str, Any] = {
        "ok": False,
        "status": "NOT_RUN",
        "slope": None,
        "intercept": None,
        "r2": None,
        "n": n,
        "n_distinct_x": len(distinct_x),
        "max_abs_residual": None,
        "residuals": [],
        "reasons": [],
        "caveats": [],
    }
    if n < 2:
        reasons.append("insufficient_points_need_at_least_2")
    if len(distinct_x) < 2:
        reasons.append("zero_x_variation")
    if n >= 2 and not reasons:
        xbar = math.fsum(xvals) / n
        ybar = math.fsum(yvals) / n
        sxx = math.fsum((x - xbar) ** 2 for x in xvals)
        sxy = math.fsum((x - xbar) * (y - ybar) for x, y in zip(xvals, yvals))
        if sxx <= 0.0 or not math.isfinite(sxx):
            reasons.append("zero_or_nonfinite_x_variance")
        else:
            slope = sxy / sxx
            intercept = ybar - slope * xbar
            residuals = [y - (intercept + slope * x) for x, y in zip(xvals, yvals)]
            sse = math.fsum(r * r for r in residuals)
            sst = math.fsum((y - ybar) ** 2 for y in yvals)
            max_abs_residual = max(abs(r) for r in residuals)
            if not all(math.isfinite(v) for v in (slope, intercept, sse, sst, max_abs_residual)):
                reasons.append("non_finite_fit_numerics")
            else:
                if sst <= 1e-30:
                    r2 = 1.0 if sse <= 1e-24 else None
                    if r2 is None:
                        reasons.append("r2_undefined_zero_variance_response")
                else:
                    r2 = 1.0 - sse / sst
                    if abs(r2 - 1.0) < 1e-15:
                        r2 = 1.0
                    elif abs(r2) < 1e-15:
                        r2 = 0.0
                if not reasons:
                    base.update({
                        "ok": True,
                        "status": "PASS",
                        "slope": slope,
                        "intercept": intercept,
                        "r2": r2,
                        "max_abs_residual": max_abs_residual,
                        "residuals": residuals,
                        "sse": sse,
                        "sst": sst,
                        "x_mean": xbar,
                        "y_mean": ybar,
                    })
    base["reasons"] = _strings(reasons)
    return base


def _norm_signed_axis(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    token = value.strip().upper().replace(" ", "").replace("_", "")
    if token.startswith("AXIS"):
        token = token[4:]
    if token in ("X", "+X"):
        return "+X"
    if token in ("-X",):
        return "-X"
    if token in ("Y", "+Y"):
        return "+Y"
    if token in ("-Y",):
        return "-Y"
    if token in ("Z", "+Z"):
        return "+Z"
    if token in ("-Z",):
        return "-Z"
    return None


def _norm_plane(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    tok = value.strip().upper().replace(" ", "").replace("_", "").replace("-", "")
    return tok or None


_PENDING_SIGN_TOKENS = frozenset({
    "pending", "pending_sign_confirmation", "pending_sign_convention_confirmation",
    "pending_confirmation", "pending_user_confirmation",
    "pending_user_confirmation_and_nonzero_alpha_check", "not_confirmed",
    "unconfirmed", "not_confirmed_yet", "to_be_confirmed", "tbd", "unknown_pending",
})


def _is_pending_sign_token(value: Any) -> bool:
    """True only for explicit unconfirmed-placeholder tokens, never canonical signs."""
    if value is None:
        return False
    txt = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return txt in _PENDING_SIGN_TOKENS or txt.startswith("pending_")


def _convention_snapshot_from_plan(plan: Mapping[str, Any]) -> Dict[str, Any]:
    axes = plan.get("axes") if isinstance(plan.get("axes"), Mapping) else {}
    study = plan.get("study") if isinstance(plan.get("study"), Mapping) else {}
    study_axes = study.get("axes") if isinstance(study.get("axes"), Mapping) else {}
    merged_axes = dict(study_axes)
    merged_axes.update(dict(axes))
    plan_ref = plan.get("reference") if isinstance(plan.get("reference"), Mapping) else {}
    reasons: List[str] = []

    aft = (merged_axes.get("body_x_aft") or merged_axes.get("x_aft")
           or merged_axes.get("drag_axis"))
    normal = (merged_axes.get("normal_axis") or merged_axes.get("normal")
              or merged_axes.get("lift_axis"))
    pitch = (merged_axes.get("pitch_moment_axis") or merged_axes.get("pitch_moment")
             or merged_axes.get("moment_axis"))
    aft_n, normal_n, pitch_n = (_norm_signed_axis(aft), _norm_signed_axis(normal),
                                _norm_signed_axis(pitch))
    plane = _norm_plane(merged_axes.get("alpha_plane") or "XY")
    declared = {
        "body_x_aft": aft_n,
        "normal_positive": normal_n,
        "pitch_moment_positive": pitch_n,
        "alpha_plane": plane,
    }
    axes_ok = (aft_n == "+X" and normal_n == "+Y" and pitch_n == "+Z" and plane == "XY")
    if not axes_ok:
        reasons.append("unsupported_or_missing_plan_axis_mapping")

    status_sources: Dict[str, Any] = {}
    containers = (
        ("axes", plan.get("axes")),
        ("reference", plan.get("reference")),
        ("conventions", plan.get("conventions")),
        ("study.axes", study.get("axes")),
        ("study.conventions", study.get("conventions")),
    )
    for label, container in containers:
        if isinstance(container, Mapping) and "sign_status" in container and container.get("sign_status") is not None:
            status_sources[label] = str(container.get("sign_status"))
    if not status_sources:
        reasons.append("missing_plan_sign_status_confirmation")
    elif any(v.strip().lower() != "confirmed" for v in status_sources.values()):
        reasons.append("plan_sign_status_not_confirmed")
    else:
        # at least one explicit confirmation and no contradictory pending status
        pass
    sign_values = {}
    for label, container in (("reference.sign", plan_ref.get("sign")),
                             ("axes.sign", plan.get("axes", {}).get("sign") if isinstance(plan.get("axes"), Mapping) else None)):
        if isinstance(container, Mapping) and container:
            sign_values[label] = _jsonable(container)
    # A plan may not simultaneously declare canonical axes as confirmed and
    # contradict them in its nested sign blocks.  Validate values, not only
    # status words; conflicting declarations are never overridable by a
    # confirmation credential.
    sign_conflict = False
    for label, block in sign_values.items():
        if not isinstance(block, Mapping):
            continue
        npos = block.get("normal_positive")
        if npos is not None and not _is_pending_sign_token(npos) and _norm_signed_axis(npos) != "+Y":
            reasons.append(f"plan_sign_conflict_normal_positive:{label}")
            sign_conflict = True
        ppos = block.get("pitch_moment_positive")
        if ppos is not None and not _is_pending_sign_token(ppos):
            pnorm = _norm_signed_axis(ppos)
            if pnorm != "+Z":
                if not (pnorm is None and any(tok in str(ppos).lower() for tok in ("+z", "nose_up", "nose-up"))):
                    reasons.append(f"plan_sign_conflict_pitch_moment_positive:{label}")
                    sign_conflict = True
        means = block.get("moment_positive_means")
        if means is not None and not _is_pending_sign_token(means):
            mtxt = str(means).strip().lower().replace("-", "_").replace(" ", "_")
            if mtxt not in ("nose_up", "pitch_up", "nose_up_positive", "positive_nose_up", "noseup"):
                reasons.append(f"plan_sign_conflict_moment_positive_means:{label}")
                sign_conflict = True
    return {
        "declared": declared,
        "axes_ok": axes_ok,
        "sign_status_sources": status_sources,
        "declared_sign_blocks": sign_values,
        "ok": bool(axes_ok and status_sources and not reasons),
        "conflict": bool(sign_conflict),
        "reasons": _strings(reasons),
        "canonical_target": dict(_MODEL_CONVENTION),
    }


def _convention_snapshot_from_snapshot(snapshot: Mapping[str, Any]) -> Dict[str, Any]:
    ref = snapshot.get("reference") if isinstance(snapshot.get("reference"), Mapping) else {}
    axes = ref.get("axes") if isinstance(ref.get("axes"), Mapping) else {}
    sign = ref.get("sign") if isinstance(ref.get("sign"), Mapping) else {}
    pending_placeholders: List[str] = []
    explicit_conflicts: List[str] = []
    aft_n = _norm_signed_axis(axes.get("body_x_aft"))
    normal_n = _norm_signed_axis(axes.get("normal") or axes.get("normal_axis") or axes.get("lift"))
    pitch_n = _norm_signed_axis(axes.get("pitch_moment") or axes.get("pitch_moment_axis"))
    plane = _norm_plane(axes.get("alpha_plane") or "XY")
    axes_canonical = bool(aft_n == "+X" and normal_n == "+Y" and pitch_n == "+Z" and plane == "XY")
    if not axes_canonical:
        explicit_conflicts.append("snapshot_axis_convention_mismatch")
    statuses: Dict[str, Any] = {}
    for label, container in (("reference.sign", sign), ("reference", ref)):
        if isinstance(container, Mapping) and "sign_status" in container and container.get("sign_status") is not None:
            statuses[label] = str(container.get("sign_status"))
    if not statuses:
        pending_placeholders.append("missing_snapshot_sign_status_confirmation")
    else:
        for status_value in statuses.values():
            if status_value.strip().lower() == "confirmed":
                continue
            if _is_pending_sign_token(status_value):
                pending_placeholders.append("snapshot_sign_status_not_confirmed")
            else:
                explicit_conflicts.append("snapshot_sign_status_invalid")

    def nose_up_meaning(raw: Any) -> bool:
        mtxt = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        return mtxt in ("nose_up", "pitch_up", "nose_up_positive", "positive_nose_up", "noseup")

    # Unconfirmed placeholders are kept as pending declarations; they are not
    # silently read as canonical +Z/nose-up.  Only a validated confirmation
    # credential can cover them.  Actual opposite/unknown signs are explicit
    # conflicts and are never overridable.
    normal_pos = sign.get("normal_positive")
    if normal_pos is not None:
        if _norm_signed_axis(normal_pos) == "+Y":
            pass
        elif _is_pending_sign_token(normal_pos):
            pending_placeholders.append("snapshot_normal_positive_pending_confirmation")
        else:
            explicit_conflicts.append("snapshot_normal_positive_not_plus_Y")
    pitch_pos = sign.get("pitch_moment_positive")
    if pitch_pos is not None:
        if _is_pending_sign_token(pitch_pos):
            pending_placeholders.append("snapshot_pitch_moment_positive_pending_confirmation")
        else:
            pnorm = _norm_signed_axis(pitch_pos)
            if pnorm != "+Z":
                if not (pnorm is None and any(tok in str(pitch_pos).lower() for tok in ("+z", "nose_up", "nose-up", "about +z"))):
                    explicit_conflicts.append("snapshot_pitch_moment_positive_not_plus_Z")
    means = sign.get("moment_positive_means")
    if means is not None:
        if _is_pending_sign_token(means):
            pending_placeholders.append("snapshot_moment_positive_means_pending_confirmation")
        elif not nose_up_meaning(means):
            explicit_conflicts.append("snapshot_moment_positive_means_not_nose_up")
    pending_placeholders = _strings(pending_placeholders)
    explicit_conflicts = _strings(explicit_conflicts)
    reasons = _strings(pending_placeholders + explicit_conflicts)
    return {
        "declared": {"body_x_aft": aft_n, "normal_positive": normal_n,
                     "pitch_moment_positive": pitch_n, "alpha_plane": plane},
        "sign_status_sources": statuses,
        "axes_ok": axes_canonical,
        "confirmed": bool(axes_canonical and not pending_placeholders and not explicit_conflicts),
        "pending_placeholders": pending_placeholders,
        "explicit_conflicts": explicit_conflicts,
        "reasons": _strings(reasons),
    }


# ---------------------------------------------------------------------------
# Explicit, auditable sign-convention confirmation
# ---------------------------------------------------------------------------
CONFIRMATION_SCHEMA_VERSION = "1.0"
ALLOWED_CONFIRMATION_SOURCES = ("user_confirmed", "operator_confirmed")
CONFIRMATION_DEFAULT_VALIDITY_HOURS = 4.0
CONFIRMATION_MAX_VALIDITY_HOURS = 24.0
CONFIRMATION_ASSERTION_SCOPE = "local_operator_audit_assertion_not_cryptographic_signature_or_authenticated_identity"
CONFIRMATION_AUDIT_NOTE = (
    "LOCAL OPERATOR AUDIT assertion only; NOT a cryptographic signature/MAC and NOT a signature/MAC or authenticated user identity. "
    "Anyone able to call the public builder or modify the credential can produce or alter it. "
    "Upstream must restrict credential creation, protect provenance, and obtain explicit real user/operator action."
)


def _parse_confirmation_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _normalize_confirmed_convention(conv: Any) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    reasons: List[str] = []
    if not isinstance(conv, Mapping):
        return None, ["confirmation_convention_missing_or_not_object"]
    merged: Dict[str, Any] = {}
    for nested_key in ("axes", "sign"):
        nested = conv.get(nested_key)
        if isinstance(nested, Mapping):
            merged.update(dict(nested))
    merged.update(dict(conv))

    def nose_up_token(raw: Any) -> bool:
        txt = str(raw).strip().lower().replace("-", "_").replace(" ", "_") if raw is not None else ""
        return txt in ("nose_up", "pitch_up", "nose_up_positive", "positive_nose_up", "noseup")

    body = _norm_signed_axis(merged.get("body_x_aft"))
    normal = _norm_signed_axis(merged.get("normal_positive"))
    pitch = _norm_signed_axis(merged.get("pitch_moment_positive"))
    means = merged.get("moment_positive_means", merged.get("pitch_moment_positive_means"))
    alpha_positive = merged.get("alpha_positive", merged.get("alpha_sign_positive"))
    plane = _norm_plane(merged.get("alpha_plane"))
    if body != "+X":
        reasons.append("confirmation_convention_body_x_aft_not_plus_X")
    if normal != "+Y":
        reasons.append("confirmation_convention_normal_positive_not_plus_Y")
    if pitch != "+Z":
        reasons.append("confirmation_convention_pitch_moment_positive_not_plus_Z")
    if not nose_up_token(means):
        reasons.append("confirmation_convention_moment_positive_means_not_nose_up")
    if not nose_up_token(alpha_positive):
        reasons.append("confirmation_convention_alpha_positive_not_nose_up")
    if plane != "XY":
        reasons.append("confirmation_convention_alpha_plane_not_XY")
    side = merged.get("side_positive")
    if side is not None and _norm_signed_axis(side) != "+Z":
        reasons.append("confirmation_convention_side_positive_not_plus_Z")
    if merged.get("coordinate_system") is not None and str(merged.get("coordinate_system")) != "solver_body_cartesian":
        reasons.append("confirmation_convention_coordinate_system_mismatch")
    for key, expected_unit in (("alpha_unit", "deg"), ("delta_unit", "deg"), ("length_unit", "m")):
        if merged.get(key) is not None and str(merged.get(key)).strip().lower() != expected_unit:
            reasons.append(f"confirmation_convention_{key}_mismatch")
    if reasons:
        return None, _strings(reasons)
    canonical = {
        "coordinate_system": "solver_body_cartesian",
        "body_x_aft": "+X",
        "normal_positive": "+Y",
        "side_positive": "+Z",
        "pitch_moment_positive": "+Z",
        "pitch_moment_positive_means": "nose_up",
        "moment_positive_means": "nose_up",
        "alpha_positive": "nose_up",
        "alpha_plane": "XY",
        "alpha_unit": "deg",
        "delta_unit": "deg",
        "length_unit": "m",
    }
    return canonical, []


def _validate_sign_convention_confirmation(
    cred: Any,
    binding: Mapping[str, Any],
    ctx: Dict[str, Any],
    metas: List[Dict[str, Any]],
    assigned: Mapping[str, List[Dict[str, Any]]],
    max_validity_hours: float = CONFIRMATION_MAX_VALIDITY_HOURS,
) -> Tuple[bool, Dict[str, Any]]:
    """Validate an explicit audit credential; defaults/pending are untouched."""
    reasons: List[str] = []
    try:
        digest = sha256_canonical(cred)
    except Exception:  # noqa: BLE001
        digest = None
    audit: Dict[str, Any] = {
        "status": "INVALID", "schema_version": CONFIRMATION_SCHEMA_VERSION,
        "credential_digest_sha256": digest, "credential_digest_algorithm": "SHA-256 over canonical JSON of supplied credential object",
        "accepted_sources": list(ALLOWED_CONFIRMATION_SOURCES),
        "convention": None, "target": None, "validated_against": {
            "plan_hash": ctx.get("verified_plan_hash"), "binding_hash": binding.get("binding_hash"),
            "mesh_sha256_by_variant": binding.get("mesh_sha256_by_variant"),
        },
        "reasons": [],
        "note": CONFIRMATION_AUDIT_NOTE,
        "assertion_scope": CONFIRMATION_ASSERTION_SCOPE,
        "audit_note": CONFIRMATION_AUDIT_NOTE,
        "validity_policy": {
            "finite_expiry_required": True, "max_validity_hours": max_validity_hours,
            "default_validity_hours": CONFIRMATION_DEFAULT_VALIDITY_HOURS,
        },
    }
    if not isinstance(cred, Mapping):
        reasons.append("confirmation_must_be_object")
    else:
        if cred.get("schema_version") != CONFIRMATION_SCHEMA_VERSION:
            reasons.append("confirmation_schema_version_invalid")
        kind = cred.get("kind", cred.get("type"))
        if kind is not None and kind != "sign_convention_confirmation":
            reasons.append("confirmation_kind_invalid")
        source = cred.get("source")
        if not isinstance(source, str) or source not in ALLOWED_CONFIRMATION_SOURCES:
            reasons.append("confirmation_source_not_allowed")
        confirmed_by = cred.get("confirmed_by")
        if not isinstance(confirmed_by, str) or not confirmed_by.strip():
            reasons.append("confirmation_confirmed_by_missing")
        role = cred.get("role")
        if role is not None and (not isinstance(role, str) or not role.strip()):
            reasons.append("confirmation_role_invalid")
        if cred.get("assertion_scope") is not None and cred.get("assertion_scope") != CONFIRMATION_ASSERTION_SCOPE:
            reasons.append("confirmation_assertion_scope_mismatch")
        if cred.get("audit_note") is not None and cred.get("audit_note") != CONFIRMATION_AUDIT_NOTE:
            reasons.append("confirmation_audit_note_mismatch")
        now = datetime.now(timezone.utc)
        confirmed_dt = _parse_confirmation_time(cred.get("confirmed_at"))
        if confirmed_dt is None:
            reasons.append("confirmation_confirmed_at_invalid_or_naive")
        elif confirmed_dt > now + timedelta(seconds=300):
            reasons.append("confirmation_confirmed_at_in_future")
        exp_values = [cred.get(k) for k in ("expires_at", "valid_until") if cred.get(k) is not None]
        expiries: List[datetime] = []
        if not exp_values:
            reasons.append("confirmation_expires_at_missing")
        for raw_exp in exp_values:
            exp_dt = _parse_confirmation_time(raw_exp)
            if exp_dt is None:
                reasons.append("confirmation_expires_at_invalid_or_naive")
            else:
                expiries.append(exp_dt)
                max_dt = now + timedelta(hours=float(max_validity_hours), seconds=1.0)
                if exp_dt > max_dt:
                    reasons.append("confirmation_expires_at_too_far")
                if confirmed_dt is not None and exp_dt < confirmed_dt:
                    reasons.append("confirmation_expires_before_confirmed_at")
        if expiries:
            if now > min(expiries):
                reasons.append("confirmation_expired")
            if confirmed_dt is not None and confirmed_dt > min(expiries):
                reasons.append("confirmation_confirmed_after_expiry")
        canonical, conv_reasons = _normalize_confirmed_convention(cred.get("convention"))
        reasons.extend(conv_reasons)
        target = cred.get("target")
        if not isinstance(target, Mapping):
            reasons.append("confirmation_target_missing_or_not_object")
            target = {}
        audit.update({
            "schema_version": cred.get("schema_version"),
            "source": source if isinstance(source, str) else None,
            "confirmed_by": confirmed_by if isinstance(confirmed_by, str) else None,
            "role": role if isinstance(role, str) else None,
            "confirmed_at": cred.get("confirmed_at"),
            "expires_at": cred.get("expires_at", cred.get("valid_until")),
            "convention": canonical,
        })
        verified_plan_hash = ctx.get("verified_plan_hash")
        tg_plan_hash = target.get("plan_hash")
        tg_plan_norm = tg_plan_hash.strip().lower() if isinstance(tg_plan_hash, str) and tg_plan_hash.strip() else None
        if tg_plan_norm is None:
            reasons.append("confirmation_target_plan_hash_missing")
        elif not verified_plan_hash or tg_plan_norm != verified_plan_hash:
            reasons.append("confirmation_target_plan_hash_mismatch")
        expected_binding_hash = binding.get("binding_hash")
        tg_binding = target.get("binding_hash")
        tg_binding_norm = tg_binding.strip().lower() if isinstance(tg_binding, str) and tg_binding.strip() else None
        if tg_binding_norm is None:
            reasons.append("confirmation_target_binding_hash_missing")
        elif not expected_binding_hash or tg_binding_norm != str(expected_binding_hash).strip().lower():
            reasons.append("confirmation_target_binding_hash_mismatch")
        for key, actual in (("plan_id", ctx.get("plan_id")), ("template_id", ctx.get("template_id")),
                            ("inventory_hash", binding.get("inventory_hash"))):
            declared = target.get(key)
            if declared is not None:
                if actual is None or str(declared).strip() != str(actual).strip():
                    reasons.append(f"confirmation_target_{key}_mismatch")
        all_expected_mesh = binding.get("mesh_sha256_by_variant")
        all_expected_mesh = dict(all_expected_mesh) if isinstance(all_expected_mesh, Mapping) else {}
        # Coverage is the complete validated plan mesh set: inventory baseline
        # plus every declared delta variant.  The builder writes exactly this
        # map, so a valid credential cannot omit baseline.
        expected_mesh = dict(all_expected_mesh)
        if "baseline" not in expected_mesh or not expected_mesh.get("baseline"):
            reasons.append("confirmation_expected_baseline_mesh_hash_missing")
        provided_var = target.get("mesh_sha256_by_variant")
        if provided_var is None and isinstance(target.get("mesh_sha256"), Mapping):
            provided_var = target.get("mesh_sha256")
        if provided_var is not None:
            if not isinstance(provided_var, Mapping):
                reasons.append("confirmation_mesh_sha256_by_variant_invalid")
            else:
                norm_var = {str(k): str(v).strip().lower() if isinstance(v, str) else None for k, v in provided_var.items()}
                for key in norm_var:
                    if key not in expected_mesh:
                        reasons.append(f"confirmation_mesh_sha256_unknown_variant:{key}")
                for key, expected_sha in expected_mesh.items():
                    if key not in norm_var or not norm_var[key]:
                        reasons.append(f"confirmation_mesh_coverage_missing:{key}")
                    elif norm_var[key] != str(expected_sha).strip().lower():
                        reasons.append(f"confirmation_mesh_sha256_mismatch:{key}")
        elif isinstance(target.get("mesh_sha256"), str) and target.get("mesh_sha256").strip():
            single_sha = target.get("mesh_sha256").strip().lower()
            expected_unique = {str(v).strip().lower() for v in expected_mesh.values()}
            if len(expected_unique) == 1 and single_sha in expected_unique:
                pass
            elif len(expected_unique) > 1:
                reasons.append("confirmation_single_mesh_hash_does_not_cover_all_variants")
            else:
                reasons.append("confirmation_mesh_sha256_mismatch")
        elif isinstance(target.get("mesh_sha256_by_case"), Mapping):
            exp_case = binding.get("mesh_sha256_by_case") if isinstance(binding.get("mesh_sha256_by_case"), Mapping) else {}
            norm_case = {str(k): str(v).strip().lower() if isinstance(v, str) else None
                         for k, v in target["mesh_sha256_by_case"].items()}
            for key, expected_sha in exp_case.items():
                if key not in norm_case or not norm_case[key]:
                    reasons.append(f"confirmation_mesh_coverage_missing:{key}")
                elif norm_case[key] != str(expected_sha).strip().lower():
                    reasons.append(f"confirmation_mesh_sha256_mismatch:{key}")
        else:
            reasons.append("confirmation_target_mesh_hash_missing")
        # Mandatory exact snapshot content-digest coverage for EVERY plan case
        # used by analysis.  There is no optional/legacy empty-digest mode.
        state_to_cid: Dict[str, str] = {}
        for meta in metas:
            for token in (meta["case_id"], meta.get("config_name")):
                if token:
                    state_to_cid[token] = meta["case_id"]
        normalized_supplied: Dict[str, str] = {}
        provided_snaps = target.get("snapshot_sha256")
        supplied_entries: List[Tuple[str, Any]] = []
        if provided_snaps is None:
            reasons.append("confirmation_snapshot_digest_coverage_missing")
        elif isinstance(provided_snaps, Mapping):
            supplied_entries = [(str(k), v) for k, v in provided_snaps.items()]
            if not supplied_entries:
                reasons.append("confirmation_snapshot_digest_coverage_missing")
        elif isinstance(provided_snaps, list):
            if not provided_snaps:
                reasons.append("confirmation_snapshot_digest_coverage_missing")
            for entry in provided_snaps:
                if isinstance(entry, Mapping):
                    key = entry.get("case_id", entry.get("config_name", entry.get("name")))
                    if key is not None:
                        supplied_entries.append((str(key), entry.get("sha256", entry.get("content_sha256"))))
                    else:
                        reasons.append("confirmation_snapshot_digest_entry_missing_id")
                else:
                    reasons.append("confirmation_snapshot_digest_entry_invalid")
        else:
            reasons.append("confirmation_snapshot_sha256_invalid_type")
            reasons.append("confirmation_snapshot_digest_coverage_missing")
        for key, raw_digest in supplied_entries:
            cid = state_to_cid.get(key)
            if cid is None:
                reasons.append(f"confirmation_snapshot_id_unknown:{key}")
            elif not isinstance(raw_digest, str) or not raw_digest.strip():
                reasons.append(f"confirmation_snapshot_digest_missing:{key}")
            else:
                norm_digest = raw_digest.strip().lower()
                if cid in normalized_supplied:
                    reasons.append(f"confirmation_snapshot_digest_duplicate:{cid}")
                    if normalized_supplied[cid] != norm_digest:
                        reasons.append(f"confirmation_snapshot_sha256_duplicate_conflict:{cid}")
                else:
                    normalized_supplied[cid] = norm_digest
        present_digests: Dict[str, str] = {}
        for meta in metas:
            cid = meta["case_id"]
            items = assigned.get(cid) or []
            if len(items) != 1 or items[0].get("kind") != "snapshot":
                reasons.append(f"confirmation_snapshot_unavailable_for_coverage:{cid}")
                continue
            try:
                present_digests[cid] = sha256_canonical(items[0]["snapshot"])
            except Exception:  # noqa: BLE001
                reasons.append(f"confirmation_snapshot_hash_unavailable:{cid}")
        if not metas:
            reasons.append("confirmation_no_plan_cases_for_snapshot_coverage")
        for cid, digest_actual in present_digests.items():
            if cid not in normalized_supplied:
                reasons.append(f"confirmation_snapshot_coverage_missing:{cid}")
            elif normalized_supplied[cid] != digest_actual:
                reasons.append(f"confirmation_snapshot_sha256_mismatch:{cid}")
        for cid in normalized_supplied:
            if cid not in present_digests:
                reasons.append(f"confirmation_snapshot_not_present:{cid}")
        audit["target"] = {
            "plan_hash": tg_plan_norm, "binding_hash": tg_binding_norm,
            "mesh_sha256_by_variant": provided_var if isinstance(provided_var, Mapping) else None,
            "mesh_sha256": target.get("mesh_sha256") if isinstance(target.get("mesh_sha256"), str) else None,
            "snapshot_sha256": present_digests,
        }
    reasons = _strings(reasons)
    audit["reasons"] = reasons
    audit["status"] = "VALID" if not reasons else "INVALID"
    return (not reasons), audit


def build_sign_convention_confirmation(
    plan: Mapping[str, Any],
    snapshots: Any = (),
    *,
    confirmed_by: str,
    source: str = "user_confirmed",
    role: Optional[str] = None,
    confirmed_at: Optional[str] = None,
    expires_at: Optional[str] = None,
    validity_hours: Optional[float] = None,
) -> Dict[str, Any]:
    """Build an explicit LOCAL OPERATOR AUDIT assertion after sign confirmation.

    This helper never runs automatically and never changes plan/snapshot
    defaults.  It is not a cryptographic signature/MAC or authenticated user
    identity; provenance and write access to the result must be protected
    upstream.  The caller must persist the returned object with its source,
    confirmer, time, finite expiry and all snapshot/mesh hashes; pass it as
    ``sign_convention_confirmation=`` to :func:`analyze_static_stability`.
    If ``expires_at`` is omitted a short default validity
    (``CONFIRMATION_DEFAULT_VALIDITY_HOURS``) is generated.  Snapshot inputs
    use the same sequence/mapping/wrapper normalization as the analyzer and
    every plan case must bind to exactly one v2 snapshot content digest.
    """
    if not isinstance(plan, Mapping):
        raise ValueError("plan must be a mapping")
    if not isinstance(confirmed_by, str) or not confirmed_by.strip():
        raise ValueError("confirmed_by must be a non-empty string")
    if source not in ALLOWED_CONFIRMATION_SOURCES:
        raise ValueError(f"source must be one of {ALLOWED_CONFIRMATION_SOURCES}")
    now_utc = datetime.now(timezone.utc)
    if confirmed_at is None:
        confirmed_dt = now_utc.replace(microsecond=0)
        timestamp = confirmed_dt.isoformat(timespec="seconds").replace("+00:00", "Z")
    else:
        confirmed_dt = _parse_confirmation_time(confirmed_at)
        if confirmed_dt is None:
            raise ValueError("confirmed_at must be an ISO8601 timestamp with timezone")
        if confirmed_dt > now_utc + timedelta(seconds=300):
            raise ValueError("confirmed_at is in the future")
        timestamp = confirmed_at
    ttl = CONFIRMATION_DEFAULT_VALIDITY_HOURS if validity_hours is None else _finite(validity_hours)
    if ttl is None or ttl <= 0.0 or ttl > CONFIRMATION_MAX_VALIDITY_HOURS:
        raise ValueError(f"validity_hours must be finite and in (0, {CONFIRMATION_MAX_VALIDITY_HOURS}]")
    if expires_at is None:
        expiry_dt = confirmed_dt + timedelta(hours=float(ttl))
        # Automatic expiry is clamped to a hard now+max cap.  A future-dated
        # confirmation (within the allowed skew) plus a long TTL must never
        # produce a credential that its own validator rejects as too far.
        expiry_dt = min(expiry_dt, now_utc + timedelta(hours=CONFIRMATION_MAX_VALIDITY_HOURS)).replace(microsecond=0)
        if expiry_dt <= now_utc:
            raise ValueError("derived expiry from confirmed_at + validity is already in the past; refusing to issue an unusable credential")
        expiry_value = expiry_dt.isoformat(timespec="seconds").replace("+00:00", "Z")
    else:
        expiry_dt = _parse_confirmation_time(expires_at)
        if expiry_dt is None:
            raise ValueError("expires_at must be an ISO8601 timestamp with timezone")
        if expiry_dt < confirmed_dt:
            raise ValueError("expires_at must not be earlier than confirmed_at")
        if expiry_dt > now_utc + timedelta(hours=CONFIRMATION_MAX_VALIDITY_HOURS):
            raise ValueError(f"expires_at is too far in the future; maximum validity is {CONFIRMATION_MAX_VALIDITY_HOURS} hours")
        if expiry_dt <= now_utc:
            raise ValueError("expires_at is already in the past")
        expiry_value = expires_at
    target_plan_hash = str(plan.get("plan_hash") or "").strip().lower()
    if not target_plan_hash:
        raise ValueError("plan.plan_hash is required")
    try:
        recomputed_plan_hash = compute_plan_hash(plan).strip().lower()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"plan.plan_hash cannot be recomputed: {exc}") from exc
    if target_plan_hash != recomputed_plan_hash:
        raise ValueError("plan.plan_hash does not match recomputed plan content; refusing to confirm stale/tampered plan")
    inventory = plan.get("mesh_inventory") if isinstance(plan.get("mesh_inventory"), Mapping) else {}
    inv_sha_raw = inventory.get("sha256") if isinstance(inventory, Mapping) else None
    if not isinstance(inv_sha_raw, str) or not inv_sha_raw.strip():
        raise ValueError("plan.mesh_inventory.sha256 baseline hash is required; refusing to fabricate a credential")
    inv_sha = inv_sha_raw.strip().lower()
    if len(inv_sha) != 64 or any(ch not in "0123456789abcdef" for ch in inv_sha):
        raise ValueError("plan.mesh_inventory.sha256 baseline hash is not a valid SHA-256 hex digest")
    baseline_file = inventory.get("mesh_file") if isinstance(inventory, Mapping) else None
    if not isinstance(baseline_file, str) or not baseline_file.strip():
        raise ValueError("plan.mesh_inventory.mesh_file baseline file is required to verify baseline hash")
    baseline_path = Path(baseline_file)
    if not baseline_path.is_file():
        raise ValueError("plan.mesh_inventory.mesh_file baseline file is unavailable; cannot verify baseline hash")
    try:
        actual_baseline_sha = hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"cannot read baseline mesh file for confirmation: {exc}") from exc
    if actual_baseline_sha != inv_sha:
        raise ValueError("plan.mesh_inventory.sha256 does not match actual baseline mesh file content")
    zone = plan.get("zone_binding") if isinstance(plan.get("zone_binding"), Mapping) else {}
    binding_hash = zone.get("binding_hash") if isinstance(zone, Mapping) else None
    if not isinstance(binding_hash, str) or not binding_hash.strip():
        raise ValueError("plan.zone_binding.binding_hash is required")
    # Derive coverage from the same pure plan-binding validator used for
    # analysis.  It includes the inventory baseline plus every declared
    # variant; never let a case-only loop omit baseline or invent its hash.
    check_metas, check_issues = _normalize_plan_meta(plan)
    if check_issues:
        raise ValueError("plan cannot be confirmed: " + "; ".join(str(x.get("message") or x.get("code")) for x in check_issues))
    checked_binding = _validate_plan_binding(plan, check_metas)
    if checked_binding.get("status") != "PASS":
        raise ValueError("plan binding cannot be confirmed: " + "; ".join(checked_binding.get("reasons") or ["invalid plan binding"]))
    checked_mesh = checked_binding.get("mesh_sha256_by_variant")
    if not isinstance(checked_mesh, Mapping) or not checked_mesh.get("baseline"):
        raise ValueError("plan baseline mesh hash is missing from validated binding")
    if str(checked_mesh.get("baseline")).strip().lower() != inv_sha:
        raise ValueError("plan baseline mesh hash does not match mesh_inventory.sha256")
    checked_binding_hash = checked_binding.get("binding_hash")
    if not isinstance(checked_binding_hash, str) or checked_binding_hash.strip().lower() != binding_hash.strip().lower():
        raise ValueError("plan binding hash does not match validated zone binding")
    mesh_by_variant: Dict[str, str] = {}
    for key in sorted(str(k) for k in checked_mesh):
        val = checked_mesh[key]
        if not isinstance(val, str) or len(val.strip()) != 64:
            raise ValueError(f"plan mesh hash for variant {key!r} is missing or invalid; refusing to fabricate a credential")
        mesh_by_variant[key] = val.strip().lower()
    if not check_metas:
        raise ValueError("plan has no cases; refusing to create snapshot confirmation coverage")
    # Reuse the analyzer's exact input normalization/alignment.  This covers
    # list, mapping-keyed snapshots, {'snapshots': [...]} wrappers and paths;
    # missing/duplicate/unmatched/error records fail closed instead of writing
    # an empty digest map.
    builder_ctx: Dict[str, Any] = {"input_issues": [], "_issue_keys": set(), "input_errors": []}
    aligned = _align_snapshot_inputs(snapshots, None, check_metas, builder_ctx)
    if builder_ctx["input_issues"]:
        detail = "; ".join(f"{i.get('code')}: {i.get('message')}" for i in builder_ctx["input_issues"])
        raise ValueError("snapshot inputs cannot be aligned for confirmation coverage: " + detail)
    snapshot_hashes: Dict[str, str] = {}
    for meta in check_metas:
        cid = meta["case_id"]
        items = aligned.get(cid) or []
        if len(items) != 1 or items[0].get("kind") != "snapshot":
            raise ValueError(f"plan case {cid} does not align to exactly one v2 snapshot; refusing incomplete digest coverage")
        try:
            snapshot_hashes[cid] = sha256_canonical(items[0]["snapshot"])
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"cannot compute snapshot digest for {cid}: {exc}") from exc
    if len(snapshot_hashes) != len(check_metas) or not snapshot_hashes:
        raise ValueError("snapshot digest coverage is incomplete; refusing to create credential")
    target: Dict[str, Any] = {
        "plan_id": plan.get("plan_id"),
        "plan_hash": target_plan_hash,
        "binding_hash": binding_hash.strip().lower(),
        "mesh_sha256_by_variant": mesh_by_variant,
    }
    template = plan.get("template") if isinstance(plan.get("template"), Mapping) else {}
    if template.get("id") is not None:
        target["template_id"] = template.get("id")
    target["snapshot_sha256"] = snapshot_hashes
    convention = {
        "coordinate_system": "solver_body_cartesian",
        "body_x_aft": "+X", "normal_positive": "+Y", "side_positive": "+Z",
        "pitch_moment_positive": "+Z", "moment_positive_means": "nose_up",
        "alpha_positive": "nose_up", "alpha_plane": "XY",
        "alpha_unit": "deg", "delta_unit": "deg", "length_unit": "m",
    }
    out: Dict[str, Any] = {
        "schema_version": CONFIRMATION_SCHEMA_VERSION,
        "kind": "sign_convention_confirmation",
        "source": source,
        "confirmed_by": confirmed_by,
        "confirmed_at": timestamp,
        "convention": convention,
        "target": target,
        "assertion_scope": CONFIRMATION_ASSERTION_SCOPE,
        "expires_at": expiry_value,
        "audit_note": CONFIRMATION_AUDIT_NOTE,
    }
    if role is not None:
        out["role"] = role
    return out


def _read_json_path(path: Any) -> Tuple[Optional[Any], Optional[str], Optional[str]]:
    """Return (payload, sha256_hex, error). Never raises."""
    try:
        p = Path(str(path)).expanduser().resolve()
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
        return json.loads(text), sha, None
    except Exception as exc:  # noqa: BLE001
        return None, None, f"{type(exc).__name__}: {exc}"


def _issue(code: str, message: str, *, case_id: Optional[str] = None,
           source: Any = None, severity: str = "error") -> Dict[str, Any]:
    out: Dict[str, Any] = {"code": str(code), "message": str(message), "severity": str(severity)}
    if case_id is not None:
        out["case_id"] = str(case_id)
    if source is not None:
        out["source"] = str(source)
    return out


def _add_case_issue(
    ctx: Dict[str, Any],
    code: str,
    message: str,
    *,
    case_id: Optional[str] = None,
    source: Any = None,
) -> None:
    key = (code, case_id, str(source) if source is not None else "")
    if key in ctx["_issue_keys"]:
        return
    ctx["_issue_keys"].add(key)
    ctx["input_issues"].append(_issue(code, message, case_id=case_id, source=source))


def _normalize_plan_meta(plan: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Normalize plan case rows without touching the plan; deterministic plan order."""
    issues: List[Dict[str, Any]] = []
    raw_cases = plan.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        return [], [_issue("missing_plan_cases", "plan.cases must be a non-empty list")]
    metas: List[Dict[str, Any]] = []
    seen_ids: set = set()
    seen_cfg: set = set()
    mesh_variants = plan.get("mesh_variants") if isinstance(plan.get("mesh_variants"), Mapping) else {}
    for idx, raw in enumerate(raw_cases):
        if not isinstance(raw, Mapping):
            issues.append(_issue("invalid_plan_case", f"plan.cases[{idx}] is not a mapping"))
            continue
        cid = raw.get("case_id")
        cname = raw.get("config_name") or cid
        if not isinstance(cid, str) or not cid.strip():
            issues.append(_issue("invalid_plan_case_id", f"plan.cases[{idx}].case_id is missing/empty"))
            continue
        if cid in seen_ids:
            issues.append(_issue("duplicate_plan_case_id", f"duplicate plan case_id {cid!r}", case_id=cid))
            continue
        if not isinstance(cname, str) or not cname.strip():
            issues.append(_issue("invalid_plan_config_name", f"plan case {cid!r} config_name missing/empty", case_id=cid))
            continue
        if cname in seen_cfg:
            issues.append(_issue("duplicate_plan_config_name", f"duplicate plan config_name {cname!r}", case_id=cid))
            continue
        seen_ids.add(cid)
        seen_cfg.add(cname)
        roles = raw.get("roles")
        if isinstance(roles, str):
            role_list = [roles]
        elif isinstance(roles, (list, tuple)):
            role_list = [str(r) for r in roles if isinstance(r, str) and r]
        else:
            role_list = []
        if "study_case" not in role_list and isinstance(raw.get("factors"), Mapping):
            role_list = ["study_case"] + role_list
        conditions = raw.get("conditions") if isinstance(raw.get("conditions"), Mapping) else {}
        factors = raw.get("factors") if isinstance(raw.get("factors"), Mapping) else {}
        variant_obj = raw.get("variant") if isinstance(raw.get("variant"), Mapping) else {}
        variant_key = (raw.get("mesh_variant_key") or conditions.get("mesh_variant_key")
                       or factors.get("mesh_variant_key") or variant_obj.get("key"))
        variant_key = str(variant_key) if variant_key is not None else None
        declared_variant = mesh_variants.get(variant_key) if isinstance(mesh_variants.get(variant_key), Mapping) else {}
        variant_merged = dict(declared_variant)
        variant_merged.update(dict(variant_obj))
        raw_delta = _finite(conditions.get("delta_deg"))
        if conditions.get("delta_deg") is None:
            raw_delta = None
        elif raw_delta is None:
            # Non-null but non-finite/non-numeric delta is an invalid declaration.
            raw_delta = float("nan")
        declared_delta_raw = variant_merged.get("delta_deg")
        declared_delta = _finite(declared_delta_raw)
        delta_reasons: List[str] = []
        delta_explicit = False
        delta_valid = True
        effective_delta: Optional[float] = None
        delta_source = "implicit_baseline_no_declared_delta"
        if raw_delta is not None:
            if not math.isfinite(raw_delta):
                delta_valid = False
                delta_reasons.append("invalid_nonfinite_plan_delta_deg")
            elif not variant_key:
                delta_valid = False
                delta_reasons.append("missing_explicit_delta_mesh_variant_key")
            elif not variant_merged:
                delta_valid = False
                delta_reasons.append("missing_explicit_delta_mesh_variant")
            elif declared_delta is None or not _close(raw_delta, declared_delta, abs_tol=1e-12):
                delta_valid = False
                delta_reasons.append("delta_deg_not_matched_to_declared_mesh_variant")
            else:
                delta_explicit = True
                effective_delta = raw_delta
                delta_source = "explicit_user_mesh_variant_delta_deg"
        elif declared_delta_raw is not None:
            delta_valid = False
            delta_reasons.append("variant_declares_delta_but_case_condition_missing")
        elif "control_delta" in role_list or "control_anchor" in role_list:
            delta_valid = False
            delta_reasons.append("control_role_missing_numeric_delta_deg")
        else:
            effective_delta = 0.0
        if delta_reasons:
            for code in delta_reasons:
                issues.append(_issue(code, f"plan case {cid!r}: {code}", case_id=cid))
        expected_sha = None
        for candidate in (variant_obj.get("sha256"), declared_variant.get("sha256")):
            if isinstance(candidate, str) and candidate.strip():
                expected_sha = candidate.strip().lower()
                break
        if expected_sha is None and variant_key == "baseline":
            inv = plan.get("mesh_inventory") if isinstance(plan.get("mesh_inventory"), Mapping) else {}
            sha = inv.get("sha256")
            if isinstance(sha, str) and sha.strip():
                expected_sha = sha.strip().lower()
        metas.append({
            "case_id": cid,
            "config_name": cname,
            "roles": role_list,
            "alpha_deg": _finite(conditions.get("alpha_deg")),
            "mach": _finite(conditions.get("mach")),
            "beta_deg": _finite(conditions.get("beta_deg")),
            "spin": conditions.get("spin"),
            "delta_raw_deg": None if raw_delta is None or not math.isfinite(raw_delta) else raw_delta,
            "delta_declared_variant_deg": declared_delta,
            "effective_delta_deg": effective_delta if delta_valid else None,
            "delta_explicit": bool(delta_explicit and delta_valid),
            "delta_valid": bool(delta_valid),
            "delta_source": delta_source if delta_valid else "invalid_declared_delta",
            "mesh_variant_key": variant_key,
            "variant_mesh_file": variant_merged.get("mesh_file"),
            "expected_mesh_sha256": expected_sha,
            "roles_has_control_delta": "control_delta" in role_list,
            "roles_has_control_anchor": "control_anchor" in role_list,
            "raw_conditions": {
                "mach": conditions.get("mach"), "alpha_deg": conditions.get("alpha_deg"),
                "delta_deg": conditions.get("delta_deg"), "beta_deg": conditions.get("beta_deg"),
                "spin": conditions.get("spin"),
            },
        })
    return metas, issues


def _validate_plan_binding(plan: Mapping[str, Any], metas: List[Dict[str, Any]]) -> Dict[str, Any]:
    reasons: List[str] = []
    inv_raw = plan.get("mesh_inventory")
    inv_hash: Optional[str] = None
    inv_sha: Optional[str] = None
    inv_file: Optional[str] = None
    if not isinstance(inv_raw, Mapping):
        reasons.append("missing_mesh_inventory")
    else:
        inv_file = inv_raw.get("mesh_file") if isinstance(inv_raw.get("mesh_file"), str) else None
        sha = inv_raw.get("sha256")
        inv_sha = sha.strip().lower() if isinstance(sha, str) and sha.strip() else None
        try:
            inv_obj = MeshInventory.from_dict(inv_raw)
            inv_hash = inv_obj.inventory_hash().lower()
        except Exception as exc:  # noqa: BLE001
            reasons.append(f"mesh_inventory_invalid:{type(exc).__name__}")
        if inv_sha is None:
            reasons.append("missing_mesh_sha256")
    zb = plan.get("zone_binding")
    binding_hash: Optional[str] = None
    zb_inv_hash: Optional[str] = None
    roles_out: Dict[str, Any] = {}
    if not isinstance(zb, Mapping):
        reasons.append("missing_zone_binding")
    else:
        bh = zb.get("binding_hash")
        binding_hash = bh.strip().lower() if isinstance(bh, str) and bh.strip() else None
        ih = zb.get("inventory_hash")
        zb_inv_hash = ih.strip().lower() if isinstance(ih, str) and ih.strip() else None
        if binding_hash is None:
            reasons.append("missing_binding_hash")
        if zb.get("needs_input") is not False:
            reasons.append("zone_binding_needs_input")
        st = str(zb.get("status") or "").lower()
        if st in ("needs_input", "unresolved", "failed", "fail", ""):
            reasons.append("zone_binding_not_resolved")
        if zb_inv_hash is None:
            reasons.append("missing_zone_binding_inventory_hash")
        elif inv_hash is not None and zb_inv_hash != inv_hash:
            reasons.append("zone_binding_inventory_hash_mismatch")
        if inv_hash is not None and zb_inv_hash is not None and inv_hash != zb_inv_hash:
            # already recorded above; keep explicit code when both present
            pass
        bindings = zb.get("bindings") if isinstance(zb.get("bindings"), Mapping) else {}
        for role in ("farfield", "force_wall"):
            info = bindings.get(role) if isinstance(bindings.get(role), Mapping) else {}
            zones = info.get("zones") if isinstance(info.get("zones"), (list, tuple)) else []
            roles_out[role] = list(zones)
            if not zones:
                reasons.append(f"zone_binding_missing_{role}")
    mesh_by_variant: Dict[str, Any] = {"baseline": inv_sha}
    variants = plan.get("mesh_variants") if isinstance(plan.get("mesh_variants"), Mapping) else {}
    delta_sha: Dict[float, set] = {}
    sha_delta: Dict[str, set] = {}
    for key, val in variants.items():
        if not isinstance(val, Mapping):
            continue
        sha = val.get("sha256")
        sh = sha.strip().lower() if isinstance(sha, str) and sha.strip() else None
        mesh_by_variant[str(key)] = sh or inv_sha
        d = _finite(val.get("delta_deg"))
        if d is not None and sh:
            delta_sha.setdefault(d, set()).add(sh)
            sha_delta.setdefault(sh, set()).add(d)
    for d, shas in delta_sha.items():
        if len(shas) > 1:
            reasons.append("duplicate_delta_mesh_mapping")
    for sh, ds in sha_delta.items():
        if len(ds) > 1:
            reasons.append("different_delta_variants_share_mesh_sha256")
    mesh_by_case: Dict[str, Any] = {}
    for meta in metas:
        cid = meta["case_id"]
        expected = meta.get("expected_mesh_sha256")
        if not expected:
            reasons.append(f"missing_expected_mesh_sha256_for_case:{cid}")
            mesh_by_case[cid] = None
        else:
            mesh_by_case[cid] = expected
            vkey = meta.get("mesh_variant_key")
            declared_sha = mesh_by_variant.get(vkey) if vkey is not None else None
            if declared_sha and declared_sha != expected:
                reasons.append(f"case_variant_mesh_sha256_conflict:{cid}")
    return {
        "status": "PASS" if not reasons else "FAIL",
        "value": None,
        "unit": None,
        "reasons": _strings(reasons),
        "caveats": [],
        "source_runs": [],
        "inputs_used": {},
        "plan_hash": str(plan.get("plan_hash") or "").strip().lower() or None,
        "binding_hash": binding_hash,
        "inventory_hash": zb_inv_hash,
        "mesh_inventory_hash_recomputed": inv_hash,
        "mesh_inventory_hash_matches": bool(inv_hash is not None and zb_inv_hash == inv_hash),
        "mesh_sha256": inv_sha,
        "mesh_file": inv_file,
        "mesh_sha256_by_variant": mesh_by_variant,
        "mesh_sha256_by_case": mesh_by_case,
        "snapshot_mesh_sha256_by_case": {},
        "snapshot_binding_hash_by_case": {},
        "snapshot_plan_hash_by_case": {},
        "roles": roles_out,
    }


def _delta_policy(plan: Mapping[str, Any], metas: List[Dict[str, Any]]) -> Dict[str, Any]:
    explicit = any(m.get("delta_explicit") and m.get("delta_valid") for m in metas)
    explicit_models = []
    for m in metas:
        if m.get("delta_explicit") and m.get("delta_valid"):
            explicit_models.append({
                "case_id": m["case_id"], "mesh_variant_key": m.get("mesh_variant_key"),
                "delta_deg": m.get("effective_delta_deg"),
                "mesh_sha256": m.get("expected_mesh_sha256"),
            })
    return {"has_explicit_delta_model": bool(explicit), "explicit_variant_models": explicit_models}


def _is_error_record(obj: Any) -> bool:
    if not isinstance(obj, Mapping):
        return False
    if "schema_version" in obj and "case" in obj:
        return False
    return bool(obj.get("error")) or obj.get("ok") is False


def _ref_tokens(obj: Any, caller_key: Optional[str] = None) -> List[str]:
    tokens: List[str] = []
    if caller_key is not None and str(caller_key).strip():
        tokens.append(str(caller_key).strip())
    if not isinstance(obj, Mapping):
        return _unique(tokens)
    for key in ("case_id", "config_name", "name"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            tokens.append(val.strip())
    case = obj.get("case")
    if isinstance(case, Mapping):
        for key in ("case_id", "name", "config_name"):
            val = case.get(key)
            if isinstance(val, str) and val.strip():
                tokens.append(val.strip())
        study = case.get("study")
        if isinstance(study, Mapping):
            for key in ("case_id", "config_name", "name"):
                val = study.get(key)
                if isinstance(val, str) and val.strip():
                    tokens.append(val.strip())
    return _unique(tokens)


def _normalize_input_specs(value: Any, *, label: str = "snapshots") -> Tuple[List[Tuple[str, Any, Optional[str]]], List[Dict[str, Any]]]:
    """Flatten sequence/mapping inputs into (source, payload_or_path, caller_key)."""
    out: List[Tuple[str, Any, Optional[str]]] = []
    issues: List[Dict[str, Any]] = []
    if value is None:
        return out, issues
    if isinstance(value, (str, Path)):
        return [(f"{label}[0]", value, None)], issues
    if isinstance(value, Mapping):
        if ("schema_version" in value and "case" in value) or _is_error_record(value):
            return [(f"{label}[0]", value, None)], issues
        if "snapshots" in value and isinstance(value.get("snapshots"), (list, tuple, Mapping)):
            nested = value.get("snapshots")
            inner, inner_issues = _normalize_input_specs(nested, label=label)
            out.extend(inner)
            issues.extend(inner_issues)
            for err_key in ("errors", "snapshot_errors", "reading_errors"):
                if value.get(err_key) is not None:
                    eitems, eissues = _normalize_input_specs(value.get(err_key), label=f"{label}.{err_key}")
                    out.extend(eitems)
                    issues.extend(eissues)
            return out, issues
        for idx, (key, payload) in enumerate(value.items()):
            out.append((f"{label}[{key!r}]", payload, str(key)))
        return out, issues
    if isinstance(value, (list, tuple)):
        for idx, payload in enumerate(value):
            out.append((f"{label}[{idx}]", payload, None))
        return out, issues
    issues.append(_issue("unsupported_snapshots_container", f"{label} must be a sequence, mapping or path"))
    return out, issues


def _align_snapshot_inputs(
    snapshots: Any,
    snapshot_errors: Any,
    metas: List[Dict[str, Any]],
    ctx: Dict[str, Any],
) -> Dict[str, List[Dict[str, Any]]]:
    by_id = {m["case_id"]: m for m in metas}
    by_cfg = {m["config_name"]: m for m in metas}
    assigned: Dict[str, List[Dict[str, Any]]] = {m["case_id"]: [] for m in metas}

    def resolve(tokens: Iterable[str]) -> Tuple[Optional[str], List[str]]:
        hits: List[str] = []
        used: List[str] = []
        for tok in tokens:
            for mapping in (by_id, by_cfg):
                if tok in mapping:
                    cid = mapping[tok]["case_id"]
                    if cid not in hits:
                        hits.append(cid)
                    used.append(tok)
        return (hits[0] if len(hits) == 1 else None), _unique(used)

    descriptors, norm_issues = _normalize_input_specs(snapshots, label="snapshots")
    for issue in norm_issues:
        _add_case_issue(ctx, issue["code"], issue["message"], case_id=issue.get("case_id"))
    error_desc, err_issues = _normalize_input_specs(snapshot_errors, label="snapshot_errors")
    for issue in err_issues:
        _add_case_issue(ctx, issue["code"], issue["message"], case_id=issue.get("case_id"))
    descriptors.extend(error_desc)

    for source_label, raw, caller_key in descriptors:
        path_str: Optional[str] = None
        sha: Optional[str] = None
        payload: Any = raw
        reading_error: Optional[str] = None
        if isinstance(raw, (str, Path)):
            p = Path(str(raw)).expanduser().resolve()
            path_str = str(p)
            payload, sha, reading_error = _read_json_path(p)
        elif isinstance(raw, Mapping):
            try:
                sha = sha256_canonical(raw)
            except Exception:  # noqa: BLE001
                sha = None

        tokens = _ref_tokens(payload if isinstance(payload, Mapping) else None, caller_key)
        if reading_error is not None:
            item = {
                "kind": "error", "source": source_label, "path": path_str,
                "error": f"snapshot_read_error: {reading_error}", "sha256": None,
                "caller_key": caller_key, "tokens": tokens,
            }
        elif _is_error_record(payload):
            err = payload.get("error") if isinstance(payload, Mapping) else str(payload)
            if isinstance(payload, Mapping) and payload.get("ok") is False and not err:
                err = "snapshot reader reported ok=false"
            item = {
                "kind": "error", "source": source_label, "path": path_str,
                "error": f"snapshot_input_error: {err}", "sha256": sha,
                "caller_key": caller_key, "tokens": tokens,
            }
        elif isinstance(payload, Mapping):
            if payload.get("schema_version") != "2.0":
                item = {
                    "kind": "error", "source": source_label, "path": path_str,
                    "error": (
                        "unsupported_snapshot_schema_version: "
                        f"{payload.get('schema_version')!r}; require nested v2 snapshot schema_version='2.0'"
                    ),
                    "sha256": sha, "caller_key": caller_key, "tokens": tokens,
                }
            elif payload.get("domain") != "cfd":
                item = {
                    "kind": "error", "source": source_label, "path": path_str,
                    "error": f"unsupported_snapshot_domain: {payload.get('domain')!r}",
                    "sha256": sha, "caller_key": caller_key, "tokens": tokens,
                }
            else:
                item = {
                    "kind": "snapshot", "source": source_label, "path": path_str,
                    "snapshot": payload, "sha256": sha, "caller_key": caller_key,
                    "tokens": tokens,
                }
        else:
            item = {
                "kind": "error", "source": source_label, "path": path_str,
                "error": f"invalid_snapshot_payload_type: {type(payload).__name__}",
                "sha256": sha, "caller_key": caller_key, "tokens": tokens,
            }

        if item["kind"] == "snapshot":
            item["error"] = None
        cid, matched = resolve(tokens)
        item["matched_tokens"] = matched
        if cid is None:
            if len([t for t in tokens if t in by_id or t in by_cfg]) > 0:
                _add_case_issue(
                    ctx, "ambiguous_snapshot_case_binding",
                    f"input {source_label} matches multiple plan cases via tokens {tokens}",
                    source=path_str or source_label,
                )
            else:
                _add_case_issue(
                    ctx, "unmatched_snapshot_input",
                    f"input {source_label} cannot be aligned exactly to any plan case_id/config_name",
                    source=path_str or source_label,
                )
            ctx["input_errors"].append({
                "source": path_str or source_label,
                "case_ref": None,
                "error": item.get("error") or "cannot align to a plan case",
            })
            continue
        item["case_id"] = cid
        assigned[cid].append(item)

    for meta in metas:
        cid = meta["case_id"]
        items = assigned[cid]
        if not items:
            _add_case_issue(
                ctx, "missing_snapshot",
                f"no v2 snapshot or reading-error record provided for plan case {cid}",
                case_id=cid,
            )
        elif len(items) > 1:
            _add_case_issue(
                ctx, "duplicate_case_id",
                f"plan case {cid} has {len(items)} inputs; duplicate/conflicting entries are rejected without choosing one",
                case_id=cid,
            )
        elif items[0]["kind"] == "error":
            _add_case_issue(
                ctx, "snapshot_input_error",
                f"plan case {cid}: {items[0].get('error')}",
                case_id=cid, source=items[0].get("source"),
            )
            ctx["input_errors"].append({
                "source": items[0].get("path") or items[0].get("source"),
                "case_ref": cid,
                "error": items[0].get("error"),
            })
    return assigned


def _base_point(meta: Dict[str, Any], item: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    item = item or {}
    snap = item.get("snapshot") if item.get("kind") == "snapshot" else None
    return {
        "meta": meta,
        "case_id": meta["case_id"],
        "config_name": meta["config_name"],
        "roles": list(meta.get("roles") or []),
        "item": item,
        "snapshot": snap,
        "snapshot_path": item.get("path"),
        "snapshot_sha256": item.get("sha256"),
        "run_id": None,
        "status": "NOT_RUN",
        "reasons": [],
        "caveats": [],
        "numeric_usable": False,
        "strict": False,
        "input_conflict": False,
        "mach": None,
        "alpha_deg": None,
        "delta_deg": meta.get("effective_delta_deg") if meta.get("delta_valid") else None,
        "delta_explicit": bool(meta.get("delta_explicit")),
        "delta_source": meta.get("delta_source"),
        "delta_valid": bool(meta.get("delta_valid")),
        "S_ref_m2": None,
        "d_ref_m": None,
        "q_inf_pa": None,
        "x_ref_m": None,
        "x_ref_source": None,
        "moment_center_m": None,
        "moment_center_semantic": None,
        "x_cg_ref_m": None,
        "C_N": None,
        "C_m_ref": None,
        "C_m_CG": None,
        "x_CP_m": None,
        "x_bar_CP": None,
        "C_L": None,
        "C_D": None,
        "L_over_D": None,
        "CL_source": None,
        "CD_source": None,
        "snapshot_coefficients": {"CL": None, "CD": None, "CM": None},
        "coefficient_consistency": {"status": "NOT_RUN", "reasons": []},
        "input_binding": {
            "status": "NOT_RUN",
            "expected_mesh_sha256": meta.get("expected_mesh_sha256"),
            "snapshot_mesh_sha256": None,
            "mesh_hash_matches": None,
            "expected_binding_hash": None,
            "snapshot_binding_hash": None,
            "binding_hash_matches": None,
            "expected_plan_hash": None,
            "snapshot_plan_hash": None,
            "plan_hash_matches": None,
            "reasons": [],
        },
        "convergence_evidence": {"strict": False, "reasons": []},
    }


def _snapshot_binding_checks(
    meta: Dict[str, Any],
    item: Dict[str, Any],
    snap: Mapping[str, Any],
    binding: Dict[str, Any],
    ctx: Dict[str, Any],
    point: Dict[str, Any],
) -> bool:
    """Check mesh hash and any explicit plan/binding links; return True if conflicts."""
    cid = meta["case_id"]
    plan_hash = ctx["verified_plan_hash"]
    expected_sha = meta.get("expected_mesh_sha256")
    model = snap.get("model") if isinstance(snap.get("model"), Mapping) else {}
    actual_raw = model.get("mesh_sha256")
    actual_sha = actual_raw.strip().lower() if isinstance(actual_raw, str) and actual_raw.strip() else None
    binding["snapshot_mesh_sha256_by_case"][cid] = actual_sha
    expected_bh = binding.get("binding_hash")
    ib = point["input_binding"]
    ib["expected_mesh_sha256"] = expected_sha
    ib["snapshot_mesh_sha256"] = actual_sha
    ib["expected_binding_hash"] = expected_bh
    ib["expected_plan_hash"] = plan_hash
    reasons: List[str] = []
    conflicts: List[Tuple[str, str]] = []
    if not expected_sha:
        reasons.append("expected_mesh_sha256_missing_from_plan_case")
        ib["mesh_hash_matches"] = False
        conflicts.append(("mesh_binding_missing_or_mismatch", "plan case has no expected mesh_sha256"))
    elif not actual_sha:
        reasons.append("snapshot_model_mesh_sha256_missing")
        ib["mesh_hash_matches"] = False
        conflicts.append(("mesh_binding_missing_or_mismatch", "snapshot.model.mesh_sha256 is null/missing"))
    elif actual_sha != expected_sha:
        reasons.append("snapshot_mesh_sha256_mismatch")
        ib["mesh_hash_matches"] = False
        conflicts.append(("mesh_hash_mismatch", f"snapshot mesh {actual_sha} != expected {expected_sha}"))
    else:
        ib["mesh_hash_matches"] = True

    case = snap.get("case") if isinstance(snap.get("case"), Mapping) else {}
    study = case.get("study") if isinstance(case.get("study"), Mapping) else {}
    plan_links: List[Dict[str, Any]] = []
    binding_links: List[Dict[str, Any]] = []
    for label, container in (("case.study", study), ("snapshot", snap)):
        for key, dest in (("plan_hash", plan_links), ("binding_hash", binding_links)):
            raw = container.get(key) if isinstance(container, Mapping) else None
            if raw is None:
                continue
            if isinstance(raw, str) and raw.strip():
                dest.append({"source": label, "value": raw.strip().lower()})
            else:
                reasons.append(f"invalid_{key}_link_at_{label}")
                conflicts.append(("invalid_hash_link", f"{label}.{key} is present but not a non-empty string"))
    snap_plan_values = [x["value"] for x in plan_links]
    snap_binding_values = [x["value"] for x in binding_links]
    snap_plan_hash: Optional[str] = snap_plan_values[0] if snap_plan_values else None
    snap_binding_hash: Optional[str] = snap_binding_values[0] if snap_binding_values else None
    ib["snapshot_plan_hash"] = snap_plan_hash
    ib["snapshot_binding_hash"] = snap_binding_hash
    ib["snapshot_plan_hash_links"] = plan_links
    ib["snapshot_binding_hash_links"] = binding_links
    binding["snapshot_plan_hash_by_case"][cid] = snap_plan_hash
    binding["snapshot_binding_hash_by_case"][cid] = snap_binding_hash
    downgrade_reasons: List[str] = []
    if plan_links:
        wrong_plan = [x for x in plan_links if x["value"] != plan_hash]
        if wrong_plan:
            reasons.append("snapshot_plan_hash_mismatch")
            ib["plan_hash_matches"] = False
            conflicts.append(("plan_hash_mismatch", f"snapshot plan_hash links disagree with verified {plan_hash}: " + ", ".join(f"{x['source']}={x['value']}" for x in wrong_plan)))
        else:
            ib["plan_hash_matches"] = True
    else:
        reasons.append("snapshot_plan_hash_link_missing")
        downgrade_reasons.append("snapshot_plan_hash_link_missing")
        ib["plan_hash_matches"] = None
    if binding_links:
        wrong_binding = [x for x in binding_links if x["value"] != expected_bh]
        if wrong_binding:
            reasons.append("snapshot_binding_hash_mismatch")
            ib["binding_hash_matches"] = False
            conflicts.append(("binding_hash_mismatch", f"snapshot binding_hash links disagree with plan {expected_bh}: " + ", ".join(f"{x['source']}={x['value']}" for x in wrong_binding)))
        else:
            ib["binding_hash_matches"] = True
    else:
        reasons.append("snapshot_binding_hash_link_missing")
        downgrade_reasons.append("snapshot_binding_hash_link_missing")
        ib["binding_hash_matches"] = None

    if study:
        if study.get("plan_id") is not None and ctx.get("plan_id") is not None and study.get("plan_id") != ctx.get("plan_id"):
            reasons.append("snapshot_plan_id_mismatch")
            conflicts.append(("plan_binding_mismatch", f"case.study.plan_id {study.get('plan_id')!r} != plan {ctx.get('plan_id')!r}"))
        if study.get("template_id") is not None and ctx.get("template_id") is not None and study.get("template_id") != ctx.get("template_id"):
            reasons.append("snapshot_template_id_mismatch")
            conflicts.append(("plan_binding_mismatch", "case.study.template_id differs from plan"))
        if study.get("mesh_sha256") is not None:
            ssha = str(study.get("mesh_sha256")).strip().lower()
            if ssha != expected_sha:
                reasons.append("snapshot_study_mesh_sha256_mismatch")
                conflicts.append(("mesh_hash_mismatch", "case.study.mesh_sha256 differs from plan variant"))
        if study.get("mesh_variant_key") is not None or study.get("variant_key") is not None:
            skey = study.get("mesh_variant_key", study.get("variant_key"))
            if meta.get("mesh_variant_key") is not None and str(skey) != str(meta.get("mesh_variant_key")):
                reasons.append("snapshot_mesh_variant_key_mismatch")
                conflicts.append(("mesh_binding_mismatch", f"study variant {skey!r} != plan {meta.get('mesh_variant_key')!r}"))
        if study.get("alpha_deg") is not None:
            sa = _finite(study.get("alpha_deg"))
            if sa is None or (meta.get("alpha_deg") is not None and not _close(sa, meta["alpha_deg"], abs_tol=ANGLE_MATCH_TOL_DEG)):
                reasons.append("snapshot_study_alpha_mismatch")
                conflicts.append(("condition_mismatch", "case.study.alpha_deg differs from plan condition"))
        if study.get("delta_deg") is not None:
            sd = _finite(study.get("delta_deg"))
            if sd is None or meta.get("effective_delta_deg") is None or not _close(sd, meta["effective_delta_deg"], abs_tol=ANGLE_MATCH_TOL_DEG):
                reasons.append("snapshot_study_delta_mismatch")
                conflicts.append(("condition_mismatch", "case.study.delta_deg differs from plan declared delta"))
        role = study.get("role")
        if isinstance(role, str) and role and role not in (meta.get("roles") or []):
            reasons.append("snapshot_study_role_mismatch")
            conflicts.append(("plan_binding_mismatch", f"case.study.role {role!r} not in plan roles {meta.get('roles')!r}"))

    ib["reasons"] = _strings(reasons)
    ib["status"] = "PASS" if not conflicts and not downgrade_reasons else ("WARN" if not conflicts else "FAIL")
    if downgrade_reasons and not conflicts:
        point["binding_evidence_downgraded"] = True
        point["binding_downgrade_reasons"] = _strings(downgrade_reasons)
    for code, message in conflicts:
        _add_case_issue(ctx, code, f"case {cid}: {message}", case_id=cid, source=item.get("path") or item.get("source"))
        point["input_conflict"] = True
    return bool(conflicts)


def _convergence_evidence(snap: Mapping[str, Any]) -> Dict[str, Any]:
    conv = snap.get("convergence") if isinstance(snap.get("convergence"), Mapping) else {}
    quality = snap.get("quality") if isinstance(snap.get("quality"), Mapping) else {}
    blockers: List[str] = []
    # Strict evidence is positively established, not inferred from the absence
    # of blocking fields.  Missing blocks/checks or contradictory evidence
    # downgrade the point to engineering WARN.
    if not quality or quality.get("status") not in ("PASS", "WARN"):
        blockers.append("missing_or_invalid_quality_block")
    checks = quality.get("checks") if isinstance(quality.get("checks"), list) else []
    if not checks:
        blockers.append("missing_quality_checks")
    check_status = {
        str(chk.get("id")): chk.get("status")
        for chk in checks if isinstance(chk, Mapping) and chk.get("id") is not None
    }
    for required_check in ("convergence", "forces", "moments"):
        if required_check not in check_status:
            blockers.append(f"missing_quality_check_{required_check}")
        elif check_status[required_check] != "PASS":
            blockers.append(f"check_{required_check}_{check_status[required_check]}")
    evidence = conv.get("evidence") if isinstance(conv.get("evidence"), Mapping) else {}
    if not evidence:
        blockers.append("missing_convergence_evidence")
    else:
        if evidence.get("arithmetic_converged") is not True:
            blockers.append("convergence_evidence_arithmetic_converged_not_true")
        if evidence.get("marker_conflict") is not False:
            blockers.append("convergence_evidence_marker_conflict_not_false")
        if "claimed_converged" in evidence and evidence.get("claimed_converged") is not True:
            blockers.append("convergence_evidence_claimed_converged_not_true")
        if "residual_ok" in evidence and evidence.get("residual_ok") is not True:
            blockers.append("convergence_evidence_residual_ok_not_true")
        if "monitor_ok" in evidence and evidence.get("monitor_ok") is not True:
            blockers.append("convergence_evidence_monitor_ok_not_true")
        if "state" in evidence and evidence.get("state") != "converged":
            blockers.append("convergence_evidence_state_not_converged")
    if snap.get("converged") is not True:
        blockers.append("snapshot_converged_not_true")
    if conv.get("state") != "converged":
        blockers.append(f"convergence_state_{conv.get('state')}")
    if conv.get("severity") != "ok":
        blockers.append(f"convergence_severity_{conv.get('severity')}")
    if quality.get("status") == "FAIL":
        blockers.append("quality_status_FAIL")
    for cav in quality.get("caveats") or []:
        if not isinstance(cav, Mapping):
            continue
        if str(cav.get("severity") or "").lower() in ("error", "major"):
            blockers.append(f"blocking_caveat_{cav.get('id') or 'unnamed'}")
    for chk in checks:
        if not isinstance(chk, Mapping):
            continue
        if str(chk.get("id") or "") in ("convergence", "forces", "moments") and chk.get("status") != "PASS":
            marker = f"check_{chk.get('id')}_{chk.get('status')}"
            if marker not in blockers:
                blockers.append(marker)
    blockers = _strings(blockers)
    strict = not blockers
    return {
        "strict": strict,
        "reasons": [] if strict else ["not_strictly_converged"],
        "blockers": blockers,
        "snapshot_converged": snap.get("converged"),
        "convergence_state": conv.get("state"),
        "convergence_severity": conv.get("severity"),
        "quality_status": quality.get("status"),
    }


def _evaluate_snapshot_point(
    meta: Dict[str, Any],
    item: Dict[str, Any],
    plan: Mapping[str, Any],
    plan_ref: Mapping[str, Any],
    binding: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Dict[str, Any]:
    point = _base_point(meta, item)
    snap = item.get("snapshot")
    cid = meta["case_id"]
    if not isinstance(snap, Mapping):
        point.update(status="FAIL", reasons=["missing_snapshot_payload"])
        return point
    assert isinstance(snap, Mapping)
    if not meta.get("delta_valid", True):
        point.update(status="FAIL", reasons=["invalid_delta_variant_mapping"])
        return point

    conflict = _snapshot_binding_checks(meta, item, snap, binding, ctx, point)
    run = snap.get("run") if isinstance(snap.get("run"), Mapping) else {}
    if not run:
        _add_case_issue(ctx, "invalid_snapshot_structure", f"case {cid}: snapshot.run missing/not object", case_id=cid)
        point["input_conflict"] = True
        point.update(status="FAIL", reasons=["invalid_snapshot_structure_run"])
        return point
    point["run_id"] = str(run.get("run_id")) if isinstance(run.get("run_id"), str) and run.get("run_id") else meta["config_name"]
    if conflict:
        point.update(status="FAIL", reasons=["input_binding_conflict"])
        return point

    run_status = str(run.get("status") or "")
    if run_status != "success":
        point.update(status="FAIL", reasons=[f"run_status_{run_status or 'missing'}"])
        return point

    conv = _convention_snapshot_from_snapshot(snap)
    point["snapshot_conventions"] = conv
    if not conv["axes_ok"]:
        ctx["convention_hard_conflict"] = True
        ctx.setdefault("convention_hard_reason", "snapshot_axis_convention_mismatch")
        ctx["convention_conflicts"].append("snapshot")
        for code in conv["reasons"]:
            if "axis" in code or "normal_positive" in code or "pitch_moment" in code or "moment_positive" in code:
                _add_case_issue(ctx, "snapshot_axis_convention_mismatch", f"case {cid}: {code}", case_id=cid)
        point["input_conflict"] = True
        point.update(status="FAIL", reasons=conv["reasons"])
        return point
    if "explicit_conflicts" in conv:
        explicit_conflicts = list(conv.get("explicit_conflicts") or [])
    else:
        explicit_conflicts = [
            r for r in conv["reasons"]
            if r.startswith("snapshot_normal_positive_not_plus_Y")
            or r.startswith("snapshot_pitch_moment_positive_not_plus_Z")
            or r.startswith("snapshot_moment_positive_means_not_nose_up")
        ]
    if explicit_conflicts:
        ctx["convention_hard_conflict"] = True
        ctx["convention_hard_reason"] = "snapshot_sign_convention_conflict"
        ctx["convention_conflicts"].append("snapshot")
        _add_case_issue(ctx, "snapshot_sign_convention_conflict", f"case {cid}: {explicit_conflicts}", case_id=cid)
        point["input_conflict"] = True
        point.update(status="FAIL", reasons=conv["reasons"])
        return point
    if not conv["confirmed"] and ctx.get("sign_confirmation_valid"):
        # A validated, explicit confirmation credential covers the declared
        # pending status without editing the raw snapshot.  Explicit negative
        # sign declarations or noncanonical axes above are still rejected.
        conv["declared_pending_reasons"] = list(conv.get("reasons") or [])
        conv["confirmed_by_credential"] = True
        conv["confirmed"] = True
    if not conv["confirmed"]:
        point.update(status="NOT_RUN", reasons=conv["reasons"] + ["snapshot_sign_convention_unconfirmed"])
        ctx["unconfirmed_snapshot_points"].append(cid)
        return point

    physics = snap.get("physics") if isinstance(snap.get("physics"), Mapping) else {}
    ref = snap.get("reference") if isinstance(snap.get("reference"), Mapping) else {}
    forces = snap.get("forces") if isinstance(snap.get("forces"), Mapping) else {}
    moments = snap.get("moments") if isinstance(snap.get("moments"), Mapping) else {}
    stab = snap.get("stability") if isinstance(snap.get("stability"), Mapping) else {}

    alpha = _finite(physics.get("alpha_deg"))
    mach = _finite(physics.get("mach"))
    point["alpha_deg"] = alpha
    point["mach"] = mach
    if alpha is None:
        point.update(status="NOT_RUN", reasons=["missing_or_invalid_physics_alpha_deg"])
        return point
    if mach is None:
        point.update(status="NOT_RUN", reasons=["missing_or_invalid_physics_mach"])
        return point
    plan_alpha = meta.get("alpha_deg")
    plan_mach = meta.get("mach")
    cond_conflicts: List[str] = []
    if plan_alpha is not None and not _close(alpha, plan_alpha, abs_tol=ANGLE_MATCH_TOL_DEG):
        cond_conflicts.append("snapshot_alpha_differs_from_plan")
    if plan_mach is not None and not _close(mach, plan_mach, rel_tol=REFERENCE_REL_TOL, abs_tol=1e-12):
        cond_conflicts.append("snapshot_mach_differs_from_plan")
    stab_alpha = _finite(stab.get("alpha_deg"))
    if stab_alpha is not None and not _close(stab_alpha, alpha, abs_tol=ANGLE_MATCH_TOL_DEG):
        cond_conflicts.append("snapshot_stability_alpha_conflicts_with_physics_alpha")
    snap_delta = _finite(stab.get("delta_deg"))
    if snap_delta is not None:
        if meta.get("effective_delta_deg") is None or not _close(snap_delta, meta["effective_delta_deg"], abs_tol=ANGLE_MATCH_TOL_DEG):
            cond_conflicts.append("snapshot_stability_delta_conflicts_with_plan_delta")
    if cond_conflicts:
        for code in cond_conflicts:
            _add_case_issue(ctx, "condition_mismatch", f"case {cid}: {code}", case_id=cid)
        point["input_conflict"] = True
        point.update(status="FAIL", reasons=cond_conflicts)
        return point

    # First version: beta/spin/rates are not modeled.  Explicit null/absent is
    # treated as the declared zero-beta, zero-spin static baseline with caveat;
    # any explicitly nonzero or unsupported value stays NOT_RUN.
    beta = _finite(physics.get("beta_deg"))
    if physics.get("beta_deg") is not None:
        if beta is None:
            point.update(status="NOT_RUN", reasons=["unsupported_or_invalid_snapshot_beta_deg"])
            return point
        if abs(beta) > 1e-9:
            point.update(status="NOT_RUN", reasons=["unsupported_nonzero_beta"])
            return point
    else:
        point["caveats"].append("beta_deg_unmodeled_null_treated_as_zero_in_static_baseline")
    if meta.get("beta_deg") is not None and abs(meta["beta_deg"]) > 1e-9:
        point.update(status="NOT_RUN", reasons=["unsupported_nonzero_plan_beta"])
        return point
    spin = physics.get("spin")
    if spin is not None:
        spin_f = _finite(spin)
        if spin_f is None or abs(spin_f) > 1e-12:
            point.update(status="NOT_RUN", reasons=["unsupported_nonzero_or_non_scalar_spin"])
            return point
    plan_spin = meta.get("spin")
    if plan_spin is not None:
        ps = _finite(plan_spin)
        if ps is None or abs(ps) > 1e-12:
            point.update(status="NOT_RUN", reasons=["unsupported_nonzero_plan_spin"])
            return point

    # Reference values and explicit moment-reference identity.
    ref_reasons: List[str] = []
    ref_conflicts: List[str] = []
    S = _positive(ref.get("S_ref_m2"))
    d = _positive(ref.get("d_ref_m"))
    q = _positive(ref.get("q_inf_pa"))
    if S is None:
        ref_reasons.append("missing_or_invalid_S_ref_m2")
    if d is None:
        ref_reasons.append("missing_or_invalid_d_ref_m")
    if q is None:
        ref_reasons.append("missing_or_invalid_q_inf_pa")
    center = _vec3(ref.get("moment_center"))
    if center is None:
        ref_reasons.append("missing_or_invalid_reference_moment_center")
    semantic_raw = ref.get("moment_center_semantic")
    semantic = str(semantic_raw) if isinstance(semantic_raw, str) else "unknown"
    if semantic not in ("CG", "reference", "other", "nose"):
        ref_reasons.append("unknown_or_missing_moment_center_semantic")
    if semantic == "unknown" and "unknown_or_missing_moment_center_semantic" not in ref_reasons:
        ref_reasons.append("unknown_or_missing_moment_center_semantic")
    if ref_reasons:
        point.update(status="NOT_RUN", reasons=ref_reasons)
        return point
    assert S is not None and d is not None and q is not None and center is not None
    point.update(S_ref_m2=S, d_ref_m=d, q_inf_pa=q, moment_center_m=center,
                 moment_center_semantic=semantic)

    # Plan/snapshot reference binding (only compare fields that plan declares).
    plan_S = _positive(plan_ref.get("S_ref_m2"))
    plan_d = _positive(plan_ref.get("d_ref_m"))
    if plan_S is not None and not _close(S, plan_S, rel_tol=1e-9, abs_tol=0.0):
        ref_conflicts.append("S_ref_m2_differs_from_plan")
    if plan_d is not None and not _close(d, plan_d, rel_tol=1e-9, abs_tol=0.0):
        ref_conflicts.append("d_ref_m_differs_from_plan")
    if isinstance(plan_ref.get("moment_center"), (list, tuple)):
        pc = _vec3(plan_ref.get("moment_center"))
        if pc is None or not _vec_close(pc, center, rel_tol=1e-9, abs_tol=1e-8):
            ref_conflicts.append("moment_center_differs_from_plan")
    if isinstance(plan_ref.get("moment_center_semantic"), str) and plan_ref["moment_center_semantic"] in ("CG", "reference", "other", "nose"):
        if plan_ref["moment_center_semantic"] != semantic:
            ref_conflicts.append("moment_center_semantic_differs_from_plan")

    # Moments block must be about the same center/semantic as reference block.
    mom_center = _vec3(moments.get("center_m"))
    if mom_center is None:
        ref_reasons.append("missing_or_invalid_moments_center_m")
    elif not _vec_close(mom_center, center, rel_tol=1e-9, abs_tol=1e-8):
        ref_conflicts.append("moments_center_m_differs_from_reference_moment_center")
    mom_sem = moments.get("center_semantic")
    if mom_sem is not None and str(mom_sem) != semantic:
        ref_conflicts.append("moments_center_semantic_differs_from_reference")

    x_ref = _finite(ref.get("x_ref_m"))
    x_ref_source = "reference.x_ref_m"
    if x_ref is None:
        x_ref = center[0]
        x_ref_source = "reference.moment_center[0]_fallback"
        point["caveats"].append("x_ref_m_null_used_reference_moment_center_x")
    if not _close(x_ref, center[0], rel_tol=1e-7, abs_tol=1e-8):
        ref_conflicts.append("x_ref_m_inconsistent_with_reference_moment_center_x")
    plan_xref = _finite(plan_ref.get("x_ref_m"))
    if plan_xref is not None and not _close(x_ref, plan_xref, rel_tol=1e-7, abs_tol=1e-8):
        ref_conflicts.append("x_ref_m_differs_from_plan")
    point["x_ref_m"] = x_ref
    point["x_ref_source"] = x_ref_source

    # Optional physical q consistency check.
    v_inf = _positive(physics.get("velocity_m_s"))
    rho_inf = _positive(physics.get("density_kg_m3"))
    if v_inf is not None and rho_inf is not None:
        q_calc = 0.5 * rho_inf * v_inf * v_inf
        if not _close(q, q_calc, rel_tol=1e-6, abs_tol=1e-8):
            ref_conflicts.append("q_inf_inconsistent_with_0.5_rho_V2")

    # CG comes only from an explicit x_cg_m coordinate.  A moment center with
    # semantic=reference/other/unknown is never promoted to CG.  When semantic
    # is CG, the moment center must coincide with that explicit CG coordinate.
    xcg_snap = _finite(ref.get("x_cg_m"))
    if xcg_snap is not None:
        point["x_cg_ref_m"] = xcg_snap
        if semantic == "CG":
            if not _close(xcg_snap, center[0], rel_tol=1e-7, abs_tol=1e-8):
                ref_conflicts.append("CG_moment_center_x_differs_from_x_cg_m")
            if not _close(x_ref, xcg_snap, rel_tol=1e-7, abs_tol=1e-8):
                ref_conflicts.append("CG_semantic_moment_center_not_at_x_cg_m")
    elif semantic == "CG":
        # An explicit moment center declared semantic=CG is itself the axial CG
        # location; this mirrors run_snapshot's x_cg fallback for semantic CG.
        point["x_cg_ref_m"] = center[0]
        point["caveats"].append("x_cg_m_null_used_explicit_CG_moment_center_x")
    if ref_reasons:
        point.update(status="NOT_RUN", reasons=ref_reasons + ref_conflicts)
        return point
    if ref_conflicts:
        for code in ref_conflicts:
            _add_case_issue(ctx, "reference_conflict", f"case {cid}: {code}", case_id=cid)
        point["input_conflict"] = True
        point.update(status="FAIL", reasons=ref_conflicts)
        return point

    # Forces/moments completeness and finite vectors.
    data_reasons: List[str] = []
    if forces.get("forces_complete") is not True or forces.get("missing_zones"):
        data_reasons.append("forces_incomplete_or_missing")
    if moments.get("moments_complete") is not True or moments.get("missing_zones"):
        data_reasons.append("moments_incomplete_or_missing")
    body_f = forces.get("body_N") if isinstance(forces.get("body_N"), Mapping) else {}
    body_m = moments.get("body_Nm") if isinstance(moments.get("body_Nm"), Mapping) else {}
    Fy = _finite(body_f.get("Fy"))
    Mz = _finite(body_m.get("Mz"))
    if body_f.get("Fy") is None or (isinstance(body_f.get("Fy"), str)):
        data_reasons.append("missing_forces_body_N_Fy")
    elif Fy is None:
        data_reasons.append("nonfinite_forces_body_N_Fy")
    if body_m.get("Mz") is None or (isinstance(body_m.get("Mz"), str)):
        data_reasons.append("missing_moments_body_Nm_Mz")
    elif Mz is None:
        data_reasons.append("nonfinite_moments_body_Nm_Mz")
    if data_reasons:
        # An unsuccessful/incomplete successful result is FAIL, not silently 0.
        point.update(status="FAIL", reasons=data_reasons)
        return point
    assert Fy is not None and Mz is not None
    point["F_y_N"] = Fy
    point["M_z_ref_Nm"] = Mz
    CN = Fy / (q * S)
    Cm_ref = Mz / (q * S * d)
    if not all(math.isfinite(v) for v in (CN, Cm_ref)):
        point.update(status="FAIL", reasons=["nonfinite_derived_coefficient"])
        return point
    point["C_N"] = CN
    point["C_m_ref"] = Cm_ref

    conv_ev = _convergence_evidence(snap)
    point["convergence_evidence"] = conv_ev
    point["strict"] = bool(conv_ev["strict"])
    point["numeric_usable"] = True
    if point["strict"]:
        point["status"] = "PASS"
    else:
        point["status"] = "WARN"
        point["reasons"].extend(conv_ev["reasons"] if conv_ev.get("reasons") else ["not_strictly_converged"])
    if (point.get("input_binding") or {}).get("status") == "WARN" and point.get("binding_evidence_downgraded"):
        point["status"] = "WARN"
        point["reasons"].extend((point.get("input_binding") or {}).get("reasons") or ["binding_evidence_downgraded"])
        point["caveats"].append("snapshot plan_hash/binding_hash links are incomplete; evidence quality downgraded to WARN")

    # Snapshot-reported scalar coefficients: provenance/consistency only.  CM is
    # never taken from a solver_report coefficient vector and is never used here.
    coeff = snap.get("coefficients") if isinstance(snap.get("coefficients"), Mapping) else {}
    reported = {
        "CL": _finite(coeff.get("CL")),
        "CD": _finite(coeff.get("CD")),
        "CM": _finite(coeff.get("CM")),
        "raw_CM": coeff.get("CM"),
    }
    point["snapshot_coefficients"] = reported
    wind = forces.get("wind_N") if isinstance(forces.get("wind_N"), Mapping) else {}
    drag = _finite(wind.get("drag"))
    lift = _finite(wind.get("lift"))
    CL = lift / (q * S) if lift is not None else None
    CD = drag / (q * S) if drag is not None else None
    if CL is not None and CD is not None:
        point["C_L"], point["C_D"], point["CL_source"], point["CD_source"] = CL, CD, "snapshot.forces.wind_N / (q_inf*S_ref)", "snapshot.forces.wind_N / (q_inf*S_ref)"
    elif reported["CL"] is not None and reported["CD"] is not None:
        point["C_L"], point["C_D"] = reported["CL"], reported["CD"]
        point["CL_source"] = point["CD_source"] = "snapshot.coefficients solver-reported (wind_N unavailable)"
        point["caveats"].append("solver_reported_CL_CD_used_without_raw_wind_recomputation")
    if point["C_L"] is not None and point["C_D"] is not None:
        L_D = point["C_L"] / point["C_D"] if abs(point["C_D"]) > 1e-12 else None
        point["L_over_D"] = L_D
        if L_D is None:
            point["caveats"].append("L_over_D_undefined_for_zero_C_D")
        cons_reasons: List[str] = []
        for name, derived in (("CL", point["C_L"]), ("CD", point["C_D"])):
            rep = reported.get(name)
            if rep is not None and not _close(derived, rep, rel_tol=1e-5, abs_tol=1e-7):
                cons_reasons.append(f"snapshot_reported_{name}_differs_from_wind_derived")
        point["coefficient_consistency"] = {
            "status": "WARN" if cons_reasons else "PASS",
            "snapshot_reported_CL": reported["CL"], "snapshot_reported_CD": reported["CD"],
            "snapshot_reported_CM": reported["CM"],
            "reported_CM_is_null_not_used": reported["CM"] is None,
            "wind_derived_CL": CL, "wind_derived_CD": CD,
            "reasons": _strings(cons_reasons),
        }
        for r in cons_reasons:
            point["caveats"].append(r)
    else:
        point["coefficient_consistency"] = {
            "status": "NOT_RUN",
            "snapshot_reported_CL": reported["CL"], "snapshot_reported_CD": reported["CD"],
            "snapshot_reported_CM": reported["CM"],
            "reported_CM_is_null_not_used": reported["CM"] is None,
            "reasons": ["neither_forces_wind_N_nor_reported_CL_CD_available"],
        }
    return point


def _resolve_cg(
    points: List[Dict[str, Any]],
    plan_ref: Mapping[str, Any],
    explicit_cg_x_m: Optional[float],
    ctx: Dict[str, Any],
) -> Tuple[Optional[float], Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    if explicit_cg_x_m is not None:
        f = _finite(explicit_cg_x_m)
        if f is None:
            candidates.append({"source": "explicit_cg_x_m", "value": None, "valid": False})
        else:
            candidates.append({"source": "explicit_cg_x_m", "value": f, "valid": True})
    plan_xcg = _finite(plan_ref.get("x_cg_m"))
    plan_sem = str(plan_ref.get("moment_center_semantic") or "unknown")
    plan_center = _vec3(plan_ref.get("moment_center"))
    if plan_sem == "CG" and plan_center is not None:
        candidates.append({"source": "plan.reference.moment_center[0][semantic=CG]", "value": plan_center[0], "valid": True})
    if plan_xcg is not None:
        candidates.append({"source": "plan.reference.x_cg_m[explicit]", "value": plan_xcg, "valid": True})
    for p in points:
        if p.get("x_cg_ref_m") is not None:
            candidates.append({
                "source": f"snapshot.reference.x_cg_m[explicit][{p['case_id']}]",
                "value": p["x_cg_ref_m"], "valid": True,
            })
    valid = [c for c in candidates if c.get("valid") and c.get("value") is not None]
    invalid = [c for c in candidates if not c.get("valid")]
    reasons: List[str] = []
    if invalid:
        reasons.append("invalid_explicit_cg_x_m")
        _add_case_issue(ctx, "invalid_cg_value", "explicit cg_x_m must be finite")
    if invalid:
        # An invalid higher-priority explicit override poisons resolution even
        # when lower-priority valid candidates exist.  Never expose numeric
        # CG-derived metrics under a failed CG override.
        cg = None
        if valid:
            reasons.append("cg_candidates_ignored_due_to_invalid_explicit_override")
    elif valid:
        ref_val = valid[0]["value"]
        if any(abs(c["value"] - ref_val) > CG_MATCH_TOL_M for c in valid[1:]):
            reasons.append("conflicting_cg_candidates")
            _add_case_issue(
                ctx, "conflicting_cg_values",
                "CG candidates disagree: " + ", ".join(f"{c['source']}={c['value']}" for c in valid),
            )
            cg = None
        else:
            cg = float(ref_val)
            reasons.append("cg_resolved_from_explicit_CG_semantics")
    else:
        cg = None
        reasons.append("missing_cg_candidate")
    cg_failed = any(r in ("conflicting_cg_candidates", "invalid_explicit_cg_x_m") for r in reasons)
    return cg, {
        "status": "FAIL" if cg_failed else ("PASS" if cg is not None else "NOT_RUN"),
        "x_cg_m": cg,
        "reasons": _strings(reasons),
        "candidates": candidates,
        "rule": "CG comes from explicit x_cg_m (plan/reference or cg_x_m) or from a moment center explicitly labelled semantic=CG; moment_center with semantic=reference/other/unknown is never promoted to CG; explicit x_cg_m and a semantic=CG center must agree",
    }


def _finalize_cg_metrics(points: List[Dict[str, Any]], cg: Optional[float], cg_info: Dict[str, Any]) -> None:
    for p in points:
        if not p.get("numeric_usable"):
            continue
        C_N = p.get("C_N")
        C_m_ref = p.get("C_m_ref")
        x_ref = p.get("x_ref_m")
        d = p.get("d_ref_m")
        if C_N is None or C_m_ref is None or x_ref is None or d is None:
            continue
        if abs(C_N) > NEGLIGIBLE_CN_VALUE:
            p["x_bar_CP"] = -C_m_ref / C_N
            p["x_CP_m"] = x_ref + d * p["x_bar_CP"]
        if cg is not None:
            p["C_m_CG"] = C_m_ref + ((cg - x_ref) / d) * C_N


def _point_quality_status(point: Dict[str, Any]) -> str:
    if point.get("numeric_usable"):
        return "WARN" if point.get("status") == "WARN" else "PASS"
    return point.get("status") if point.get("status") in ("FAIL", "NOT_RUN") else "NOT_RUN"


def _case_metric_wrappers(
    point: Dict[str, Any],
    cg: Optional[float],
    cg_info: Dict[str, Any],
) -> Dict[str, Dict[str, Any]]:
    status = _point_quality_status(point)
    run_id = point.get("run_id")
    numeric = bool(point.get("numeric_usable"))
    reasons = list(point.get("reasons") or [])
    caveats = list(point.get("caveats") or [])
    run_list = [run_id] if run_id else []
    common_in = {
        "case_id": point["case_id"], "run_id": run_id,
        "S_ref_m2": point.get("S_ref_m2"), "d_ref_m": point.get("d_ref_m"),
        "q_inf_pa": point.get("q_inf_pa"), "x_ref_m": point.get("x_ref_m"),
        "moment_center_semantic": point.get("moment_center_semantic"),
    }
    out: Dict[str, Dict[str, Any]] = {}
    if numeric:
        out["C_N"] = _metric(status, value=point.get("C_N"), unit="1", reasons=reasons, caveats=caveats,
                             source_runs=run_list, inputs_used={**common_in, "F_y_N": point.get("F_y_N"), "formula": _FORMULAS["C_N"]})
        out["C_m_ref"] = _metric(status, value=point.get("C_m_ref"), unit="1", reasons=reasons, caveats=caveats,
                                 source_runs=run_list, inputs_used={**common_in, "M_z_ref_Nm": point.get("M_z_ref_Nm"), "formula": _FORMULAS["C_m_ref"]})
    else:
        out["C_N"] = _metric(status, value=None, unit="1", reasons=reasons or ["not_measured"], caveats=caveats,
                             source_runs=[], inputs_used={"case_id": point["case_id"], "required": ["valid forces.body_N.Fy", "q_inf", "S_ref"]})
        out["C_m_ref"] = _metric(status, value=None, unit="1", reasons=reasons or ["not_measured"], caveats=caveats,
                                 source_runs=[], inputs_used={"case_id": point["case_id"], "required": ["valid moments.body_Nm.Mz", "q_inf", "S_ref", "d_ref"]})
    # CG-shifted coefficient
    if numeric and cg is not None and point.get("C_m_CG") is not None:
        out["C_m_CG"] = _metric(status, value=point["C_m_CG"], unit="1", reasons=reasons, caveats=caveats,
                                source_runs=run_list, inputs_used={**common_in, "x_cg_m": cg, "formula": _FORMULAS["C_m_CG"]})
    else:
        if cg_info.get("status") == "FAIL":
            cg_reasons = [
                r for r in (cg_info.get("reasons") or [])
                if r in ("invalid_explicit_cg_x_m", "conflicting_cg_candidates",
                         "cg_candidates_ignored_due_to_invalid_explicit_override")
            ] or ["invalid_cg_candidate"]
        elif cg_info.get("status") == "NOT_RUN":
            cg_reasons = ["missing_cg_candidate"]
        else:
            cg_reasons = reasons or ["not_measured"]
        out["C_m_CG"] = _metric("FAIL" if cg_info.get("status") == "FAIL" else "NOT_RUN", value=None, unit="1",
                                reasons=cg_reasons, caveats=caveats, source_runs=[],
                                inputs_used={"case_id": point["case_id"], "x_cg_m": cg, "required": ["explicit x_cg_m coordinate"], "formula": _FORMULAS["C_m_CG"]})
    # Point CP
    if numeric and point.get("x_CP_m") is not None:
        out["x_CP_m"] = _metric(status, value=point["x_CP_m"], unit="m", reasons=reasons, caveats=caveats,
                                source_runs=run_list, inputs_used={**common_in, "C_N": point.get("C_N"), "C_m_ref": point.get("C_m_ref"), "formula": _FORMULAS["x_CP"]})
        out["x_bar_CP"] = _metric(status, value=point.get("x_bar_CP"), unit="1", reasons=reasons, caveats=caveats,
                                  source_runs=run_list, inputs_used={**common_in, "C_N": point.get("C_N"), "C_m_ref": point.get("C_m_ref"), "formula": _FORMULAS["x_bar_CP"]})
    else:
        cp_reason = ["negligible_C_N_cannot_define_CP"] if numeric and abs(point.get("C_N") or 0.0) <= NEGLIGIBLE_CN_VALUE else (reasons or ["not_measured"])
        out["x_CP_m"] = _metric("NOT_RUN" if numeric else status, value=None, unit="m", reasons=cp_reason, caveats=caveats,
                                source_runs=[], inputs_used={"case_id": point["case_id"], "required": ["C_N nonzero", "C_m_ref", "x_ref", "d_ref"], "x_ref_m": point.get("x_ref_m"), "d_ref_m": point.get("d_ref_m")})
        out["x_bar_CP"] = _metric("NOT_RUN" if numeric else status, value=None, unit="1", reasons=cp_reason, caveats=caveats,
                                  source_runs=[], inputs_used={"case_id": point["case_id"], "required": ["C_N nonzero", "C_m_ref"]})
    # Auxiliary lift/drag coefficients
    for sym in ("C_L", "C_D"):
        val = point.get(sym)
        src = point.get("CL_source" if sym == "C_L" else "CD_source")
        if numeric and val is not None:
            out[sym] = _metric(status, value=val, unit="1", reasons=reasons, caveats=caveats,
                               source_runs=run_list, inputs_used={**common_in, "source": src, "derivation": "wind-axis force / (q_inf*S_ref) when available"})
        else:
            out[sym] = _metric("NOT_RUN", value=None, unit="1", reasons=["wind_axis_force_and_reported_coefficient_unavailable"],
                               caveats=caveats, source_runs=[], inputs_used={"case_id": point["case_id"], "snapshot_coefficients": point.get("snapshot_coefficients")})
    if numeric and point.get("L_over_D") is not None:
        out["L_over_D"] = _metric(status, value=point["L_over_D"], unit="1", reasons=reasons, caveats=caveats,
                                  source_runs=run_list, inputs_used={**common_in, "C_L": point.get("C_L"), "C_D": point.get("C_D"), "formula": "C_L / C_D"})
    else:
        out["L_over_D"] = _metric("NOT_RUN", value=None, unit="1", reasons=["C_L_or_C_D_unavailable_or_zero"],
                                  caveats=caveats, source_runs=[], inputs_used={"case_id": point["case_id"], "C_L": point.get("C_L"), "C_D": point.get("C_D")})
    return out


def _case_from_point(
    point: Dict[str, Any],
    cg: Optional[float],
    cg_info: Dict[str, Any],
    conventions_block: Dict[str, Any],
) -> Dict[str, Any]:
    metrics = _case_metric_wrappers(point, cg, cg_info)
    status = _point_quality_status(point)
    numeric = bool(point.get("numeric_usable"))
    reasons = _strings(point.get("reasons") or [])
    caveats = _strings(point.get("caveats") or [])
    return {
        "case_id": point["case_id"],
        "config_name": point["config_name"],
        "roles": list(point.get("roles") or []),
        "run_id": point.get("run_id"),
        "snapshot_case_id": (
            str(point["snapshot"]["case"].get("case_id"))
            if isinstance(point.get("snapshot"), Mapping) and isinstance(point["snapshot"].get("case"), Mapping)
            and point["snapshot"]["case"].get("case_id") is not None else None
        ),
        "snapshot_path": point.get("snapshot_path"),
        "snapshot_sha256": point.get("snapshot_sha256"),
        "mach": point.get("mach") if point.get("mach") is not None else point["meta"].get("mach"),
        "alpha_deg": point.get("alpha_deg") if point.get("alpha_deg") is not None else point["meta"].get("alpha_deg"),
        "delta_deg": point.get("delta_deg"),
        "delta_source": point.get("delta_source"),
        "mesh_variant_key": point["meta"].get("mesh_variant_key"),
        "expected_mesh_sha256": point["meta"].get("expected_mesh_sha256"),
        "input_binding": _jsonable(point.get("input_binding")),
        "eligibility": {
            "numeric_usable": numeric,
            "strict_convergence_evidence": bool(point.get("strict")),
            "quality_status": status,
            "convergence_evidence": _jsonable(point.get("convergence_evidence")),
            "coefficient_consistency": _jsonable(point.get("coefficient_consistency")),
        },
        "snapshot_reported_coefficients": _jsonable(point.get("snapshot_coefficients")),
        "metrics": metrics,
        "stability": {
            "schema_version": STABILITY_CASE_SCHEMA_VERSION,
            "status": status,
            "C_N": point.get("C_N") if numeric else None,
            "C_m": point.get("C_m_ref") if numeric else None,
            "C_m_CG": point.get("C_m_CG") if numeric and cg is not None else None,
            "alpha_deg": point.get("alpha_deg") if point.get("alpha_deg") is not None else point["meta"].get("alpha_deg"),
            "delta_deg": point.get("delta_deg"),
            "reference_cg": {"x_cg_m": cg, "x_ref_m": point.get("x_ref_m"), "moment_center_semantic": point.get("moment_center_semantic")},
            "reference": {"S_ref_m2": point.get("S_ref_m2"), "d_ref_m": point.get("d_ref_m"), "q_inf_pa": point.get("q_inf_pa"), "x_ref_m": point.get("x_ref_m")},
            "conventions": conventions_block,
            "reasons": reasons,
            "caveats": caveats,
            "source": "postprocessor:cfdautopipe.stability",
        },
    }


def _stub_case(
    meta: Dict[str, Any],
    item: Optional[Dict[str, Any]],
    status: str,
    reasons: Iterable[Any],
    *,
    cg: Optional[float],
    cg_info: Dict[str, Any],
    conventions_block: Dict[str, Any],
) -> Dict[str, Any]:
    point = _base_point(meta, item)
    if item and item.get("kind") == "snapshot" and isinstance(item.get("snapshot"), Mapping):
        snap = item["snapshot"]
        run = snap.get("run") if isinstance(snap.get("run"), Mapping) else {}
        point["run_id"] = str(run.get("run_id")) if isinstance(run.get("run_id"), str) and run.get("run_id") else meta["config_name"]
        phys = snap.get("physics") if isinstance(snap.get("physics"), Mapping) else {}
        point["alpha_deg"] = _finite(phys.get("alpha_deg"))
        point["mach"] = _finite(phys.get("mach"))
        # Keep binding diagnostics even when global derivation is short-circuited.
        model = snap.get("model") if isinstance(snap.get("model"), Mapping) else {}
        actual = model.get("mesh_sha256")
        point["input_binding"]["snapshot_mesh_sha256"] = actual.strip().lower() if isinstance(actual, str) and actual.strip() else None
        point["input_binding"]["mesh_hash_matches"] = (
            point["input_binding"]["snapshot_mesh_sha256"] == meta.get("expected_mesh_sha256")
            if point["input_binding"]["snapshot_mesh_sha256"] and meta.get("expected_mesh_sha256") else None
        )
    point["status"] = status
    point["reasons"] = _strings(reasons)
    return _case_from_point(point, cg, cg_info, conventions_block)


def _fit_inputs_used(
    points: List[Dict[str, Any]],
    x_key: str,
    y_key: str,
    fit: Mapping[str, Any],
    *,
    formula: str,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "case_ids": [p["case_id"] for p in points],
        "run_ids": [p["run_id"] for p in points],
        "x_key": x_key,
        "y_key": y_key,
        "x_values": [p.get(x_key) for p in points],
        "y_values": [p.get(y_key) for p in points],
        "residuals": list(fit.get("residuals") or []),
        "single_mach": points[0].get("mach") if points else None,
        "x_ref_m": points[0].get("x_ref_m") if points else None,
        "S_ref_m2": points[0].get("S_ref_m2") if points else None,
        "d_ref_m": points[0].get("d_ref_m") if points else None,
        "formula": formula,
    }
    if extra:
        out.update(dict(extra))
    return _jsonable(out)


def _fit_derivative_metric(
    points: List[Dict[str, Any]],
    x_key: str,
    y_key: str,
    fit: Mapping[str, Any],
    *,
    formula: str,
    min_r2: float,
    force_warn_reasons: Iterable[str] = (),
    force_caveats: Iterable[str] = (),
    extra_inputs: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    reasons: List[str] = list(force_warn_reasons)
    caveats: List[str] = list(_FIT_CAVEATS) + list(force_caveats)
    if any(p.get("status") != "PASS" and not p.get("strict") for p in points):
        reasons.append("one_or_more_used_points_not_strictly_converged")
    if any(p.get("binding_evidence_downgraded") for p in points):
        reasons.append("one_or_more_used_points_have_missing_plan_or_binding_hash_links")
    r2 = fit.get("r2")
    if r2 is None:
        reasons.append("r2_unavailable")
        caveats.append("R2 unavailable for this response variance")
    elif r2 < min_r2:
        reasons.append("r2_below_threshold")
        caveats.append(f"R2 {r2:.6g} is below configured threshold {min_r2:.6g}")
    reasons = _strings(reasons)
    status = "WARN" if reasons else "PASS"
    slope_deg = float(fit["slope"])
    slope_rad = slope_deg * 180.0 / math.pi
    residual_table = []
    raw_res = fit.get("residuals") or []
    for p, resid in zip(points, raw_res):
        residual_table.append({
            "case_id": p["case_id"], "run_id": p["run_id"],
            "x": p.get(x_key), "y": p.get(y_key), "residual": resid,
        })
    extra: Dict[str, Any] = {
        "value_per_deg": slope_deg,
        "value_per_rad": slope_rad,
        "intercept": fit.get("intercept"),
        "r2": r2,
        "n": fit.get("n"),
        "n_points": fit.get("n"),
        "n_distinct_x": fit.get("n_distinct_x"),
        "max_abs_residual": fit.get("max_abs_residual"),
        "residuals": residual_table,
        "x_min": min(p.get(x_key) for p in points) if points else None,
        "x_max": max(p.get(x_key) for p in points) if points else None,
        "x_span": (max(p.get(x_key) for p in points) - min(p.get(x_key) for p in points)) if points else None,
        "source_case_ids": [p["case_id"] for p in points],
        "fit_method": "ordinary_least_squares",
        "fit_policy": {"min_points": MIN_BASELINE_POINTS, "min_alpha_span_deg": MIN_ALPHA_SPAN_DEG, "min_r2": min_r2},
        "intercept_meaning": "response at x=0 deg in the fitted local linear model",
    }
    if x_key == "alpha_deg":
        extra.update({"alpha_min_deg": extra["x_min"], "alpha_max_deg": extra["x_max"], "alpha_span_deg": extra["x_span"]})
    extra["inherent_static_stability_status"] = "not_a_fit_metric"
    return _metric(
        status, value=slope_deg, unit="1/deg",
        reasons=reasons, caveats=caveats,
        source_runs=[p["run_id"] for p in points],
        inputs_used=_fit_inputs_used(points, x_key, y_key, fit, formula=formula, extra={**dict(extra_inputs or {}), "residuals": raw_res}),
        formula=formula, **extra,
    )


def _alpha_analysis(
    points: List[Dict[str, Any]],
    metas: List[Dict[str, Any]],
    cg: Optional[float],
    cg_info: Dict[str, Any],
    ctx: Dict[str, Any],
    *,
    min_points: int,
    min_span: float,
    min_r2: float,
) -> Dict[str, Any]:
    planned_baseline_ids = [
        m["case_id"] for m in metas
        if m.get("delta_valid") and not m.get("roles_has_control_delta")
        and m.get("effective_delta_deg") is not None and abs(m["effective_delta_deg"]) <= 1e-12
    ]
    used_all = [
        p for p in points
        if p.get("numeric_usable") and p["case_id"] in planned_baseline_ids
        and p.get("alpha_deg") is not None and p.get("mach") is not None
        and p.get("C_N") is not None and p.get("C_m_ref") is not None
    ]
    used_ids = {p["case_id"] for p in used_all}
    excluded_ids = [cid for cid in planned_baseline_ids if cid not in used_ids]
    mets = [
        {
            "status": "NOT_RUN", "value": None, "unit": "1/deg",
            "reasons": ["missing_baseline_points"], "caveats": [],
            "source_runs": [], "inputs_used": {}, "source_case_ids": [],
        }
        for _ in range(3)
    ]
    names = ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG")
    base_reasons: List[str] = []
    if not used_all:
        base_reasons.append("no_usable_baseline_points")
    machs = sorted(set(p["mach"] for p in used_all))
    if len(machs) > 1:
        base_reasons.append("multiple_mach_groups_unsupported")
    if len({p["alpha_deg"] for p in used_all}) < min_points:
        base_reasons.append("insufficient_distinct_alpha_points")
    if used_all:
        span = max(p["alpha_deg"] for p in used_all) - min(p["alpha_deg"] for p in used_all)
        if span < min_span - 1e-12:
            base_reasons.append("insufficient_alpha_span")
    if len(used_all) < min_points:
        base_reasons.append("insufficient_baseline_points")
    # Common reference center/length for pooled CP/NP/CG shifts.
    if used_all:
        ref0 = used_all[0]
        for p in used_all[1:]:
            if (p.get("x_ref_m") is None or ref0.get("x_ref_m") is None
                    or not _close(p["x_ref_m"], ref0["x_ref_m"], rel_tol=1e-7, abs_tol=1e-8)
                    or p.get("d_ref_m") is None or ref0.get("d_ref_m") is None
                    or not _close(p["d_ref_m"], ref0["d_ref_m"], rel_tol=1e-9, abs_tol=0.0)
                    or p.get("S_ref_m2") is None or ref0.get("S_ref_m2") is None
                    or not _close(p["S_ref_m2"], ref0["S_ref_m2"], rel_tol=1e-9, abs_tol=0.0)):
                base_reasons.append("inconsistent_reference_across_points")
                _add_case_issue(ctx, "inconsistent_reference_across_points", "baseline points disagree on x_ref/d_ref/S_ref")
                break
    base_reasons = _strings(base_reasons)
    if base_reasons:
        info = {
            "status": "NOT_RUN", "used_points": used_all, "excluded_ids": excluded_ids,
            "fits": {}, "fit_statuses": [m for m in mets], "machs": machs,
        }
        for i, name in enumerate(names):
            mets[i] = _metric(
                "NOT_RUN", value=None, unit="1/deg", reasons=base_reasons,
                caveats=["no slope is reported when linear-fit preconditions fail"],
                source_runs=[], inputs_used={
                    "required": {"min_points": min_points, "min_distinct_alpha_points": min_points,
                                 "min_alpha_span_deg": min_span, "single_fixed_mach": True,
                                 "fixed_baseline_delta_deg": 0.0},
                    "available_points": len(used_all), "available_maches": machs,
                    "available_alphas_deg": sorted(p["alpha_deg"] for p in used_all),
                    "excluded_planned_case_ids": excluded_ids,
                }, source_case_ids=[],
            )
        return {"metrics": dict(zip(names, mets)), "info": info}

    xs = [p["alpha_deg"] for p in used_all]
    cn_vals = [p["C_N"] for p in used_all]
    cm_vals = [p["C_m_ref"] for p in used_all]
    fit_cn = fit_linear(xs, cn_vals)
    fit_cm = fit_linear(xs, cm_vals)
    force_warn = []
    force_cav = []
    if excluded_ids:
        force_warn.append("excluded_planned_baseline_points")
        force_cav.append("one or more planned baseline cases were not numerically usable: " + ", ".join(excluded_ids))
    if not (fit_cn.get("ok") and fit_cm.get("ok")):
        reasons = _strings(list(fit_cn.get("reasons") or []) + list(fit_cm.get("reasons") or []) + ["baseline_ols_failed"])
        for i, name in enumerate(names):
            mets[i] = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons,
                              source_runs=[], inputs_used={"case_ids": [p["case_id"] for p in used_all]}, source_case_ids=[])
        return {"metrics": dict(zip(names, mets)), "info": {"status": "NOT_RUN", "used_points": used_all, "excluded_ids": excluded_ids, "fits": {}, "fit_statuses": list(mets), "machs": machs}}

    m_cn = _fit_derivative_metric(
        used_all, "alpha_deg", "C_N", fit_cn, formula=_FORMULAS["C_N"] + " ; fitted dC_N/d(alpha_deg)",
        min_r2=min_r2, force_warn_reasons=force_warn, force_caveats=force_cav,
        extra_inputs={"fixed_delta_deg": 0.0, "fit_response": "C_N"},
    )
    m_cm = _fit_derivative_metric(
        used_all, "alpha_deg", "C_m_ref", fit_cm, formula=_FORMULAS["C_m_ref"] + " ; fitted dC_m_ref/d(alpha_deg)",
        min_r2=min_r2, force_warn_reasons=force_warn, force_caveats=force_cav,
        extra_inputs={"fixed_delta_deg": 0.0, "fit_response": "C_m_ref about reported x_ref"},
    )
    fits: Dict[str, Any] = {"C_N_alpha": fit_cn, "C_m_alpha_ref": fit_cm}
    info: Dict[str, Any] = {
        "status": "measured", "used_points": used_all, "excluded_ids": excluded_ids,
        "fits": fits, "machs": machs, "mach": machs[0],
        "x_ref_m": used_all[0]["x_ref_m"], "d_ref_m": used_all[0]["d_ref_m"],
        "S_ref_m2": used_all[0]["S_ref_m2"],
        "alpha_min_deg": min(xs), "alpha_max_deg": max(xs), "alpha_span_deg": max(xs) - min(xs),
        "n": len(used_all),
    }
    if cg is None:
        cg_reasons = list(cg_info.get("reasons") or ["missing_cg_candidate"])
        cg_status = "FAIL" if cg_info.get("status") == "FAIL" else "NOT_RUN"
        mets[2] = _metric(
            cg_status, value=None, unit="1/deg", reasons=cg_reasons,
            caveats=["CG-shifted slope requires an explicit x_CG coordinate; a reference moment center is not promoted to CG and no value is substituted"],
            source_runs=[], inputs_used={"required": {"x_cg_m": "explicit CG coordinate; moment center semantic=CG must coincide with it"}, "x_cg_status": _jsonable(cg_info)},
            source_case_ids=[],
        )
        info["C_m_alpha_CG"] = None
    else:
        xcg = float(cg)
        ycg = [
            p["C_m_ref"] + ((xcg - p["x_ref_m"]) / p["d_ref_m"]) * p["C_N"]
            for p in used_all
        ]
        for p, val in zip(used_all, ycg):
            p["C_m_CG"] = val
        fit_cg = fit_linear(xs, ycg)
        fits["C_m_alpha_CG"] = fit_cg
        info["C_m_alpha_CG"] = fit_cg
        if not fit_cg.get("ok"):
            mets[2] = _metric("NOT_RUN", value=None, unit="1/deg", reasons=fit_cg.get("reasons") or ["cg_ols_failed"],
                              source_runs=[], inputs_used={"x_cg_m": xcg})
        else:
            # Work from the actual shifted y values for residual reporting.
            cg_force_warn = list(force_warn)
            cg_force_cav = list(force_cav)
            if m_cn["status"] == "WARN" or m_cm["status"] == "WARN":
                cg_force_warn.append("constituent_slope_fit_has_warnings")
            cg_status_reasons = list(cg_force_warn)
            if any(p.get("status") != "PASS" and not p.get("strict") for p in used_all):
                cg_status_reasons.append("one_or_more_used_points_not_strictly_converged")
            if any(p.get("binding_evidence_downgraded") for p in used_all):
                cg_status_reasons.append("one_or_more_used_points_have_missing_plan_or_binding_hash_links")
            r2cg = fit_cg.get("r2")
            if r2cg is None or r2cg < min_r2:
                cg_status_reasons.append("r2_below_threshold")
            cg_status_reasons = _strings(cg_status_reasons)
            cg_status = "WARN" if cg_status_reasons else "PASS"
            slope_deg = float(fit_cg["slope"])
            residual_table = [
                {"case_id": p["case_id"], "run_id": p["run_id"], "x": p["alpha_deg"], "y": p["C_m_CG"], "residual": r}
                for p, r in zip(used_all, fit_cg.get("residuals") or [])
            ]
            mets[2] = _metric(
                cg_status, value=slope_deg, unit="1/deg", reasons=cg_status_reasons,
                caveats=_FIT_CAVEATS + cg_force_cav + ["C_m values shifted pointwise from x_ref to x_CG using explicit CG"],
                source_runs=[p["run_id"] for p in used_all],
                inputs_used={
                    "case_ids": [p["case_id"] for p in used_all],
                    "run_ids": [p["run_id"] for p in used_all],
                    "x_cg_m": xcg, "x_ref_m": used_all[0]["x_ref_m"], "d_ref_m": used_all[0]["d_ref_m"],
                    "formula": _FORMULAS["C_m_alpha_CG"],
                    "C_N_alpha": m_cn.get("value_per_deg"), "C_m_alpha_ref": m_cm.get("value_per_deg"),
                },
                value_per_deg=slope_deg, value_per_rad=slope_deg * 180.0 / math.pi,
                intercept=fit_cg.get("intercept"), r2=r2cg, n=fit_cg.get("n"),
                n_points=fit_cg.get("n"), n_distinct_x=fit_cg.get("n_distinct_x"),
                max_abs_residual=fit_cg.get("max_abs_residual"), residuals=residual_table,
                alpha_min_deg=min(xs), alpha_max_deg=max(xs), alpha_span_deg=max(xs) - min(xs),
                x_min=min(xs), x_max=max(xs), x_span=max(xs) - min(xs),
                source_case_ids=[p["case_id"] for p in used_all],
                fit_method="ordinary_least_squares on shifted C_m_CG",
                fit_policy={"min_points": min_points, "min_alpha_span_deg": min_span, "min_r2": min_r2},
            )
            info["intercept_C_m_alpha_CG"] = fit_cg.get("intercept")
    mets[0], mets[1] = m_cn, m_cm
    info["fit_statuses"] = list(mets)
    return {"metrics": dict(zip(names, mets)), "info": info}


def _neutral_and_margin_analysis(
    alpha_result: Dict[str, Any],
    cg: Optional[float],
    cg_info: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    mets = alpha_result["metrics"]
    info = alpha_result["info"]
    m_cn = mets["C_N_alpha"]
    m_cm_ref = mets["C_m_alpha_ref"]
    m_cg = mets["C_m_alpha_CG"]
    cn_ok = m_cn.get("status") in ("PASS", "WARN") and m_cn.get("value_per_deg") is not None
    cm_ok = m_cm_ref.get("status") in ("PASS", "WARN") and m_cm_ref.get("value_per_deg") is not None
    cg_ok = m_cg.get("status") in ("PASS", "WARN") and m_cg.get("value_per_deg") is not None
    x_ref = info.get("x_ref_m")
    d = info.get("d_ref_m")
    base_reasons: List[str] = []
    if not cn_ok:
        base_reasons.append("C_N_alpha_unavailable")
    if not cm_ok:
        base_reasons.append("C_m_alpha_ref_unavailable")
    if x_ref is None or d is None:
        base_reasons.append("common_reference_unavailable")
    # Neutral point
    np_metric: Dict[str, Any]
    if base_reasons:
        np_metric = _metric("NOT_RUN", value=None, unit="m", reasons=base_reasons,
                            caveats=["x_NP requires valid C_N_alpha and C_m_alpha_ref fits"],
                            source_runs=[], inputs_used={"required": ["C_N_alpha", "C_m_alpha_ref", "x_ref", "d_ref"]})
    else:
        cn_slope = float(m_cn["value_per_deg"])
        cm_slope = float(m_cm_ref["value_per_deg"])
        if abs(cn_slope) <= NEGLIGIBLE_CN_ALPHA:
            np_metric = _metric(
                "NOT_RUN", value=None, unit="m", reasons=["negligible_C_N_alpha"],
                caveats=["x_NP = x_ref - d*C_m_alpha_ref/C_N_alpha is singular; do not infer a neutral point from division by ~0"],
                source_runs=[], inputs_used={"C_N_alpha_per_deg": cn_slope, "C_m_alpha_ref_per_deg": cm_slope},
            )
        else:
            x_np = float(x_ref) - float(d) * cm_slope / cn_slope
            reasons: List[str] = []
            caveats = ["neutral point is a small-alpha linear-fit derived location, not a direct CFD force application point"]
            status = "WARN" if (m_cn["status"] == "WARN" or m_cm_ref["status"] == "WARN") else "PASS"
            if cn_slope <= 0:
                status = "WARN"
                reasons.append("nonpositive_C_N_alpha_unusual")
                caveats.append("C_N_alpha is nonpositive; sign interpretation of SM is not the normal symmetric case")
            np_metric = _metric(
                status, value=x_np, unit="m", reasons=reasons, caveats=caveats,
                source_runs=_unique(list(m_cn["source_runs"]) + list(m_cm_ref["source_runs"])),
                inputs_used={
                    "x_ref_m": x_ref, "d_ref_m": d,
                    "C_N_alpha_per_deg": cn_slope, "C_m_alpha_ref_per_deg": cm_slope,
                    "source_case_ids": [p["case_id"] for p in info.get("used_points") or []],
                    "formula": _FORMULAS["x_NP"],
                },
                x_ref_m=x_ref, d_ref_m=d,
                x_bar_NP=(x_np - float(x_ref)) / float(d),
                C_N_alpha=m_cn, C_m_alpha_ref=m_cm_ref,
            )
    # Static margin about CG
    if cg is None:
        if cg_info.get("status") == "FAIL":
            sm_reasons = list(cg_info.get("reasons") or ["cg_conflict"])
            sm_status = "FAIL"
            sm_interp = "NOT_RUN"
        else:
            sm_reasons = ["missing_cg_candidate"]
            sm_status = "NOT_RUN"
            sm_interp = "NOT_RUN"
        sm_metric = _metric(
            sm_status, value=None, unit="1", reasons=sm_reasons,
            caveats=[
                "SM_d = (x_NP - x_CG)/d = -C_m_alpha_CG/C_N_alpha requires an explicit x_CG coordinate",
                "moment_center with semantic=reference/other/unknown is not treated as CG",
            ],
            source_runs=[], inputs_used={
                "required": {"x_cg_m": "explicit axial CG coordinate; if moment center semantic=CG it must coincide"},
                "x_NP_m": np_metric.get("value"), "cg_status": _jsonable(cg_info),
            },
            interpretation=sm_interp, x_CG_m=None, x_NP_m=np_metric.get("value"),
            C_m_alpha_CG=None, C_N_alpha=m_cn,
        )
    elif not cn_ok or not cg_ok:
        reasons = []
        if not cn_ok:
            reasons.append("C_N_alpha_unavailable")
        if not cg_ok:
            reasons.append("C_m_alpha_CG_unavailable")
        # If CG slope lacks a numeric fit because C_N_alpha is negligible, propagate that exact reason.
        if not cg_ok and m_cg.get("status") == "NOT_RUN":
            reasons.extend(m_cg.get("reasons") or [])
        sm_metric = _metric(
            "FAIL" if m_cg.get("status") == "FAIL" else "NOT_RUN",
            value=None, unit="1", reasons=_strings(reasons),
            caveats=["SM_d requires valid C_N_alpha and C_m_alpha_CG fits (CG translation needs C_N_alpha)"],
            source_runs=[], inputs_used={"x_cg_m": cg, "x_NP_m": np_metric.get("value"),
                                          "C_m_alpha_CG": m_cg.get("value_per_deg")},
            interpretation="neutral_or_unresolved" if "negligible_C_N_alpha" in reasons else "NOT_RUN",
            x_CG_m=cg, x_NP_m=np_metric.get("value"), C_m_alpha_CG=m_cg.get("value_per_deg"), C_N_alpha=m_cn,
        )
    else:
        cn_slope = float(m_cn["value_per_deg"])
        cm_cg_slope = float(m_cg["value_per_deg"])
        if abs(cn_slope) <= NEGLIGIBLE_CN_ALPHA:
            sm_metric = _metric(
                "NOT_RUN", value=None, unit="1", reasons=["negligible_C_N_alpha"],
                caveats=["SM_d division by C_N_alpha is singular; inspect the sign of C_m_alpha_CG directly"],
                source_runs=[], inputs_used={
                    "C_N_alpha_per_deg": cn_slope, "C_m_alpha_CG_per_deg": cm_cg_slope,
                    "x_CG_m": cg, "x_NP_m": np_metric.get("value"),
                },
                interpretation="neutral_or_unresolved",
                x_CG_m=cg, x_NP_m=np_metric.get("value"), C_m_alpha_CG=cm_cg_slope, C_N_alpha=m_cn,
            )
        else:
            sm_d = -cm_cg_slope / cn_slope
            x_np_val = np_metric.get("value")
            if x_np_val is not None:
                sm_from_positions = (float(x_np_val) - float(cg)) / float(d)
            else:
                sm_from_positions = None
            status = "WARN" if any(m.get("status") == "WARN" for m in (m_cn, m_cg)) else "PASS"
            reasons = []
            caveats = [
                "static stability is evaluated about fixed explicit CG at fixed delta and the fitted small-alpha range",
                "positive SM_d with C_N_alpha>0 means the neutral point is aft of CG; not a dynamic/closed-loop stability proof",
            ]
            if cn_slope <= 0:
                status = "WARN"
                reasons.append("nonpositive_C_N_alpha_unusual")
                caveats.append("C_N_alpha is nonpositive; the usual symmetric-configuration sign equivalence does not hold")
                interpretation = "neutral_or_unresolved"
            elif cm_cg_slope < -NEGLIGIBLE_CM_ALPHA:
                interpretation = "stable"
            elif cm_cg_slope > NEGLIGIBLE_CM_ALPHA:
                interpretation = "unstable"
            else:
                interpretation = "neutral_or_unresolved"
                caveats.append("C_m_alpha_CG is within negligible-slope tolerance of zero")
            sm_metric = _metric(
                status, value=sm_d, unit="1", reasons=reasons, caveats=caveats,
                source_runs=_unique(list(m_cn["source_runs"]) + list(m_cg["source_runs"])),
                inputs_used={
                    "x_CG_m": cg, "x_ref_m": x_ref, "d_ref_m": d,
                    "C_N_alpha_per_deg": cn_slope, "C_m_alpha_CG_per_deg": cm_cg_slope,
                    "x_NP_m": x_np_val,
                    "source_case_ids": [p["case_id"] for p in info.get("used_points") or []],
                    "formula": _FORMULAS["SM_d"],
                },
                percent_of_d_ref=100.0 * sm_d,
                interpretation=interpretation,
                x_CG_m=cg, x_NP_m=x_np_val,
                x_NP_minus_x_CG_over_d=(float(x_np_val) - float(cg)) / float(d) if x_np_val is not None else sm_from_positions,
                C_m_alpha_CG_per_deg=cm_cg_slope, C_N_alpha_per_deg=cn_slope,
                C_m_alpha_CG=m_cg, C_N_alpha=m_cn,
                strongly_static_stability_not_claimed=True,
            )
    return np_metric, sm_metric


def _center_of_pressure_result(
    points: List[Dict[str, Any]],
    metas: List[Dict[str, Any]],
    cg: Optional[float],
    cg_info: Dict[str, Any],
) -> Dict[str, Any]:
    planned_baseline_ids = [
        m["case_id"] for m in metas
        if m.get("delta_valid") and not m.get("roles_has_control_delta")
        and m.get("effective_delta_deg") is not None and abs(m["effective_delta_deg"]) <= 1e-12
    ]
    rows: List[Dict[str, Any]] = []
    numeric_rows = 0
    any_warn = False
    used_runs: List[str] = []
    excluded: List[str] = []
    for cid in planned_baseline_ids:
        p = next((q for q in points if q["case_id"] == cid), None)
        if p is None or not p.get("numeric_usable"):
            excluded.append(cid)
            continue
        reasons = list(p.get("reasons") or [])
        caveats = list(p.get("caveats") or [])
        row_status = _point_quality_status(p)
        CN = p.get("C_N")
        Cm = p.get("C_m_ref")
        x_ref = p.get("x_ref_m")
        d = p.get("d_ref_m")
        if CN is None or Cm is None or x_ref is None or d is None or abs(CN) <= NEGLIGIBLE_CN_VALUE:
            rows.append({
                "status": "NOT_RUN", "value": None, "unit": "m",
                "reasons": ["negligible_C_N_cannot_define_CP"] if CN is not None else reasons or ["not_measured"],
                "caveats": caveats, "source_runs": [], "inputs_used": {"case_id": cid},
                "case_id": cid, "run_id": p.get("run_id"), "alpha_deg": p.get("alpha_deg"),
                "C_N": CN, "C_m_ref": Cm, "x_ref_m": x_ref, "d_ref_m": d,
                "x_CP_m": None, "x_bar_CP": None,
            })
            if row_status == "WARN":
                any_warn = True
            continue
        x_cp = float(x_ref) - float(d) * (Cm / CN)
        xbar = (x_cp - float(x_ref)) / float(d)
        numeric_rows += 1
        if row_status == "WARN":
            any_warn = True
        used_runs.append(p["run_id"])
        rows.append(_metric(
            row_status, value=x_cp, unit="m", reasons=reasons, caveats=caveats,
            source_runs=[p["run_id"]],
            inputs_used={
                "case_id": cid, "run_id": p["run_id"], "alpha_deg": p.get("alpha_deg"),
                "C_N": CN, "C_m_ref": Cm, "x_ref_m": x_ref, "d_ref_m": d,
                "formula": _FORMULAS["x_CP"],
            },
            case_id=cid, run_id=p.get("run_id"), alpha_deg=p.get("alpha_deg"),
            C_N=CN, C_m_ref=Cm, x_ref_m=x_ref, d_ref_m=d,
            x_bar_CP=xbar, x_CP_m=x_cp,
        ))
    ref_values = [
        p.get("x_ref_m") for p in points
        if p["case_id"] in planned_baseline_ids and p.get("x_ref_m") is not None
    ]
    cp_x_ref = ref_values[0] if ref_values and all(_close(v, ref_values[0], rel_tol=1e-7, abs_tol=1e-8) for v in ref_values) else None
    if numeric_rows == 0:
        return _metric(
            "NOT_RUN", value=None, unit="m", reasons=["no_point_with_valid_nonzero_C_N_for_CP"],
            caveats=["x_CP requires a finite nonzero C_N and valid C_m_ref at a given alpha"],
            source_runs=[], inputs_used={"planned_baseline_case_ids": planned_baseline_ids, "excluded_case_ids": excluded},
            value_kind="table", table=rows, x_ref_m=cp_x_ref,
        )
    status = "WARN" if (any_warn or excluded) else "PASS"
    reasons = []
    if excluded:
        reasons.append("excluded_planned_baseline_points")
    caveats = ["x_CP is a pointwise total-aerodynamic-force pressure center; x_NP from slopes is distinct"]
    return _metric(
        status, value=None, unit="m", reasons=reasons, caveats=caveats,
        source_runs=used_runs, inputs_used={
            "planned_baseline_case_ids": planned_baseline_ids,
            "used_case_ids": [r["case_id"] for r in rows if r.get("value") is not None],
            "excluded_case_ids": excluded, "formula": _FORMULAS["x_CP"],
        },
        value_kind="table", x_from="x_ref - d_ref*C_m_ref/C_N", x_CG_m=cg, x_ref_m=cp_x_ref,
        table=rows,
    )


def _resolve_trim_target(
    plan: Mapping[str, Any],
    metas: List[Dict[str, Any]],
    explicit: Optional[float],
) -> Tuple[Optional[float], Optional[str], List[str]]:
    reasons: List[str] = []
    if explicit is not None:
        f = _finite(explicit)
        if f is None:
            return None, None, ["invalid_trim_alpha_deg"]
        return f, "explicit_argument", []
    candidates: List[Tuple[str, Any]] = [("plan.trim_alpha_deg", plan.get("trim_alpha_deg"))]
    for label, container in (("plan.case_matrix", plan.get("case_matrix")),
                             ("plan.study", plan.get("study")),
                             ("plan.goal", plan.get("goal"))):
        if isinstance(container, Mapping):
            candidates.append((f"{label}.trim_alpha_deg", container.get("trim_alpha_deg")))
            if label == "plan.study" and isinstance(container.get("control"), Mapping):
                candidates.append(("plan.study.control.trim_alpha_deg", container["control"].get("trim_alpha_deg")))
    valid_explicit: List[Tuple[str, float]] = []
    for label, raw in candidates:
        if raw is not None:
            f = _finite(raw)
            if f is None:
                reasons.append("invalid_plan_trim_alpha_deg")
            else:
                valid_explicit.append((label, f))
    if reasons:
        # Never fall through to a lower-priority field or an inferred anchor
        # after an invalid explicit target: the caller's intent is ambiguous.
        return None, None, _strings(reasons)
    if valid_explicit:
        first_label, first_value = valid_explicit[0]
        if any(not _close(v, first_value, abs_tol=ANGLE_MATCH_TOL_DEG) for _, v in valid_explicit[1:]):
            return None, None, ["conflicting_explicit_trim_alpha_targets"]
        return first_value, first_label, []
    anchors = sorted({m["alpha_deg"] for m in metas if m.get("roles_has_control_anchor") and m.get("alpha_deg") is not None})
    if len(anchors) == 1:
        return float(anchors[0]), "unique_control_anchor_case_alpha_deg", []
    if len(anchors) > 1:
        reasons.append("ambiguous_control_anchor_alpha_targets")
    zero_pts = sorted({
        m["alpha_deg"] for m in metas
        if m.get("delta_explicit") and m.get("effective_delta_deg") is not None
        and abs(m["effective_delta_deg"]) <= 1e-12 and m.get("alpha_deg") is not None
    })
    if len(zero_pts) == 1 and not reasons:
        return float(zero_pts[0]), "unique_explicit_zero_delta_case_alpha_deg", []
    if len(zero_pts) > 1:
        reasons.append("ambiguous_zero_delta_alpha_targets")
    explicit_pts = sorted({
        m["alpha_deg"] for m in metas if m.get("delta_explicit") and m.get("alpha_deg") is not None
    })
    if not reasons and len(explicit_pts) == 1:
        return float(explicit_pts[0]), "unique_declared_delta_sweep_alpha_deg", []
    if not reasons and len(explicit_pts) > 1:
        reasons.append("missing_or_ambiguous_trim_alpha_target")
    return None, None, _strings(reasons or ["missing_trim_alpha_target"])


def _resolve_delta_max(plan: Mapping[str, Any], explicit: Optional[float]) -> Tuple[Optional[float], Optional[str], List[str]]:
    if explicit is not None:
        f = _positive(explicit)
        return (f, "explicit_argument", []) if f is not None else (None, None, ["invalid_explicit_delta_max_deg"])
    candidates: List[Tuple[str, Any]] = [("plan.delta_max_deg", plan.get("delta_max_deg"))]
    for label, container in (("plan.case_matrix", plan.get("case_matrix")),
                             ("plan.study", plan.get("study")),
                             ("plan.goal", plan.get("goal")),
                             ("plan.limits", plan.get("limits"))):
        if isinstance(container, Mapping):
            for key in ("delta_max_deg", "max_delta_deg", "delta_limit_deg"):
                candidates.append((f"{label}.{key}", container.get(key)))
    for label, raw in candidates:
        if raw is not None:
            f = _positive(raw)
            if f is not None:
                return f, label, []
            return None, None, ["invalid_plan_delta_max_deg"]
    return None, None, ["missing_delta_authority_limit"]


def _delta_analysis(
    points: List[Dict[str, Any]],
    plan: Mapping[str, Any],
    metas: List[Dict[str, Any]],
    cg: Optional[float],
    cg_info: Dict[str, Any],
    ctx: Dict[str, Any],
    *,
    min_delta_points: int,
    min_r2: float,
    trim_alpha_deg: Optional[float],
    delta_max_deg: Optional[float],
) -> Dict[str, Any]:
    policy = _delta_policy(plan, metas)
    has_model = bool(policy["has_explicit_delta_model"])
    target, target_source, target_reasons = _resolve_trim_target(plan, metas, trim_alpha_deg)
    dmax, dmax_source, dmax_reasons = _resolve_delta_max(plan, delta_max_deg)
    allowed_range = [-dmax, dmax] if dmax is not None else None
    base_inputs = {
        "explicit_variant_models": policy["explicit_variant_models"],
        "trim_alpha_target_deg": target, "trim_alpha_target_source": target_source,
        "delta_max_deg": dmax, "delta_max_source": dmax_source,
        "allowed_delta_range_deg": allowed_range,
    }
    trim_base: Dict[str, Any] = {
        "alpha_t_deg": target, "alpha_t_source": target_source,
        "C_m_delta": None, "C_m_at_delta0": None,
        "allowed_range_deg": allowed_range, "within_allowed_range": None, "within_range": None,
        "remaining_authority_deg": None,
        "interpretation": "NOT_RUN", "inherent_stability_interpretation": None,
        "trim_only_not_inherent_stability": True,
        "model": "C_m_CG(alpha_t, delta) = C_m_at_delta0 + C_m_delta * delta (local fixed-alpha linear model)",
        "assumptions": [
            "delta is the user-declared effective pitch-equivalent mesh-variant deflection in degrees",
            "small linear deflection range, no hinge/nonlinear saturation model, fixed Mach and alpha_t",
            "setting C_m=0 is moment balance only and does not imply inherent static/dynamic stability",
        ],
    }
    if not has_model:
        reasons = ["missing_delta_model"]
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons,
                           caveats=["C_m_delta requires explicit delta mesh_variant_key/delta_deg variants; none are declared"],
                           source_runs=[], inputs_used={**base_inputs, "required": ["explicit delta mesh variant mapping"]})
        cn_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons,
                           caveats=["C_N_delta requires explicit delta mesh variants"],
                           source_runs=[], inputs_used={**base_inputs, "required": ["explicit delta mesh variant mapping"]})
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=reasons,
                       caveats=["no delta variants were supplied; no trim deflection is invented"],
                       source_runs=[], inputs_used=base_inputs, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}

    # Required alpha_t must be explicit or uniquely inferable from anchor/declared sweeps.
    if target is None or target_reasons:
        reasons = _strings((target_reasons or ["missing_trim_alpha_target"]) + ["no_delta_fit_at_unspecified_alpha"])
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons,
                           caveats=["C_m_delta is a fixed-alpha derivative; alpha_t must be explicit or unique"],
                           source_runs=[], inputs_used=base_inputs)
        cn_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons,
                           caveats=["C_N_delta is evaluated at a fixed alpha_t"], source_runs=[], inputs_used=base_inputs)
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=reasons,
                       source_runs=[], inputs_used=base_inputs, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}

    target_f = float(target)
    explicit_zero_at_target = any(
        p.get("meta", {}).get("delta_explicit") and p.get("meta", {}).get("effective_delta_deg") is not None
        and abs(p["meta"]["effective_delta_deg"]) <= 1e-12
        and p.get("alpha_deg") is not None and _close(p["alpha_deg"], target_f, abs_tol=ANGLE_MATCH_TOL_DEG)
        for p in points if p.get("numeric_usable")
    )
    candidates: List[Dict[str, Any]] = []
    for p in points:
        if not p.get("numeric_usable") or p.get("alpha_deg") is None or p.get("mach") is None:
            continue
        if not _close(p["alpha_deg"], target_f, abs_tol=ANGLE_MATCH_TOL_DEG):
            continue
        meta = p.get("meta") or {}
        if meta.get("delta_explicit") and meta.get("delta_valid"):
            candidates.append(p)
        elif (not explicit_zero_at_target and not meta.get("roles_has_control_delta")
              and meta.get("delta_valid") and meta.get("effective_delta_deg") is not None
              and abs(meta["effective_delta_deg"]) <= 1e-12):
            candidates.append(p)
    planned_at_target = [
        m["case_id"] for m in metas
        if (m.get("delta_explicit") or (not explicit_zero_at_target and not m.get("roles_has_control_delta")
                                       and m.get("effective_delta_deg") is not None and abs(m["effective_delta_deg"]) <= 1e-12))
        and m.get("alpha_deg") is not None and _close(m["alpha_deg"], target_f, abs_tol=ANGLE_MATCH_TOL_DEG)
    ]
    cand_ids = {p["case_id"] for p in candidates}
    excluded = [cid for cid in planned_at_target if cid not in cand_ids]
    base_reasons: List[str] = []
    machs = sorted(set(p["mach"] for p in candidates))
    if not candidates:
        base_reasons.append("no_usable_delta_points_at_alpha_t")
    if len(machs) > 1:
        base_reasons.append("multiple_mach_groups_unsupported")
    delta_values = sorted(set(p["delta_deg"] for p in candidates if p.get("delta_deg") is not None))
    if len(delta_values) < min_delta_points:
        base_reasons.append("insufficient_distinct_delta_points")
    if len(candidates) < min_delta_points:
        base_reasons.append("insufficient_delta_points")
    if candidates:
        S0, d0 = candidates[0].get("S_ref_m2"), candidates[0].get("d_ref_m")
        if any((not _close(p["S_ref_m2"], S0, rel_tol=1e-9, abs_tol=0.0)
                or not _close(p["d_ref_m"], d0, rel_tol=1e-9, abs_tol=0.0)) for p in candidates[1:]):
            base_reasons.append("inconsistent_reference_across_delta_points")
    if base_reasons:
        base_reasons = _strings(base_reasons)
        inputs = {
            **base_inputs, "required": {
                "min_delta_points": min_delta_points, "distinct_delta_deg": min_delta_points,
                "single_mach": True, "fixed_alpha_t_deg": target_f,
            },
            "available_delta_values_deg": delta_values,
            "available_candidate_case_ids": [p["case_id"] for p in candidates],
            "excluded_planned_case_ids": excluded,
        }
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=base_reasons,
                           caveats=["no delta derivative is reported when fixed-alpha linear-fit preconditions fail"],
                           source_runs=[], inputs_used=inputs)
        cn_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=base_reasons,
                           caveats=["no delta derivative is reported when fixed-alpha linear-fit preconditions fail"],
                           source_runs=[], inputs_used=inputs)
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=base_reasons,
                       caveats=["no trim deflection is reported when delta-fit preconditions fail"],
                       source_runs=[], inputs_used={**base_inputs, "fit_reasons": base_reasons}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}

    xs = [p["delta_deg"] for p in candidates]
    cn_vals = [p["C_N"] for p in candidates]
    fit_cn = fit_linear(xs, cn_vals)
    force_warn: List[str] = []
    force_cav: List[str] = []
    if excluded:
        force_warn.append("excluded_planned_delta_points")
        force_cav.append("one or more planned delta-variant cases at alpha_t were not numerically usable: " + ", ".join(excluded))
    if not fit_cn.get("ok"):
        reasons = _strings(list(fit_cn.get("reasons") or []) + ["delta_ols_failed"])
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "case_ids": [p["case_id"] for p in candidates]})
        cn_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "case_ids": [p["case_id"] for p in candidates]})
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "case_ids": [p["case_id"] for p in candidates]}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}

    cn_delta = _fit_derivative_metric(
        candidates, "delta_deg", "C_N", fit_cn,
        formula=_FORMULAS["C_N_delta"], min_r2=min_r2,
        force_warn_reasons=force_warn, force_caveats=force_cav,
        extra_inputs={"fixed_alpha_t_deg": target_f, "delta_source": "declared mesh-variant delta_deg"},
    )
    cn_delta["fit_policy"] = {"min_points": min_delta_points, "min_distinct_delta_deg": min_delta_points, "min_r2": min_r2}
    cn_delta["alpha_t_deg"] = target_f
    if cn_delta.get("value_per_deg") is not None and abs(cn_delta["value_per_deg"]) <= NEGLIGIBLE_CN_ALPHA:
        cn_delta["caveats"] = _strings(list(cn_delta.get("caveats") or []) + ["near_zero_C_N_delta_within_tolerance"])

    if cg is None:
        cg_reasons = list(cg_info.get("reasons") or ["missing_cg_candidate"])
        cg_status = "FAIL" if cg_info.get("status") == "FAIL" else "NOT_RUN"
        cm_delta = _metric(cg_status, value=None, unit="1/deg", reasons=cg_reasons,
                           caveats=["C_m_delta and trim require an explicit x_CG coordinate; no reference-to-CG substitution is made"],
                           source_runs=[], inputs_used={"required": {"x_cg_m": "explicit CG coordinate; moment center semantic=CG must coincide with it"}, "cg_status": _jsonable(cg_info)})
        trim = _metric("FAIL" if cg_status == "FAIL" else "NOT_RUN", value=None, unit="deg", reasons=cg_reasons,
                       caveats=["no trim deflection without an explicit CG"],
                       source_runs=[], inputs_used={**base_inputs, "C_N_delta": cn_delta}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}

    ycg = [p.get("C_m_CG") for p in candidates]
    if any(v is None for v in ycg):
        reasons = ["C_m_CG_missing_for_delta_point"]
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "x_cg_m": cg})
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "x_cg_m": cg}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": None}
    fit_cm = fit_linear(xs, ycg)
    if not fit_cm.get("ok"):
        reasons = _strings(list(fit_cm.get("reasons") or []) + ["cg_delta_ols_failed"])
        cm_delta = _metric("NOT_RUN", value=None, unit="1/deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "x_cg_m": cg})
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=reasons, source_runs=[], inputs_used={**base_inputs, "x_cg_m": cg}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": fit_cm}

    # Point rows for shifted CG response so generic fit inputs/residuals are accurate.
    shifted_rows: List[Dict[str, Any]] = []
    for p, val in zip(candidates, ycg):
        q = {k: v for k, v in p.items() if k not in ("meta", "snapshot", "item")}
        q["C_m_CG"] = val
        shifted_rows.append(q)
    cm_delta_fit = _fit_derivative_metric(
        shifted_rows, "delta_deg", "C_m_CG", fit_cm,
        formula=_FORMULAS["C_m_delta"], min_r2=min_r2,
        force_warn_reasons=force_warn, force_caveats=force_cav,
        extra_inputs={"fixed_alpha_t_deg": target_f, "x_cg_m": cg, "delta_source": "declared mesh-variant delta_deg"},
    )
    cm_delta_fit["fit_policy"] = {"min_points": min_delta_points, "min_distinct_delta_deg": min_delta_points, "min_r2": min_r2}
    cm_delta_fit["alpha_t_deg"] = target_f
    slope = float(fit_cm["slope"])
    intercept = float(fit_cm["intercept"])
    fit_status = cm_delta_fit.get("status")
    fit_warn = fit_status == "WARN"
    fit_reasons = list(cm_delta_fit.get("reasons") or [])
    if abs(slope) <= NEGLIGIBLE_CM_DELTA:
        cm_delta = _metric(
            "NOT_RUN", value=None, unit="1/deg", reasons=["negligible_C_m_delta"],
            caveats=["|C_m_delta| is within negligible-slope tolerance; trim ratio is not evaluated"],
            source_runs=[], inputs_used={
                "x_cg_m": cg, "fixed_alpha_t_deg": target_f, "delta_values_deg": xs,
                "n": fit_cm.get("n"), "r2": fit_cm.get("r2"),
                "max_abs_residual": fit_cm.get("max_abs_residual"),
                "note": "OLS slope was within |slope|<=negligible tolerance; value intentionally null",
            },
            r2=fit_cm.get("r2"), n=fit_cm.get("n"), n_points=fit_cm.get("n"),
            max_abs_residual=fit_cm.get("max_abs_residual"),
            alpha_t_deg=target_f, detected_slope_within_tolerance=True,
        )
        trim = _metric(
            "NOT_RUN", value=None, unit="deg", reasons=["negligible_C_m_delta"],
            caveats=["delta_trim = -intercept/C_m_delta is not evaluated because C_m_delta is ~0 within tolerance"],
            source_runs=[], inputs_used={
                **base_inputs, "x_cg_m": cg, "C_m_at_delta0": intercept,
                "C_m_delta_per_deg_detected_but_within_tolerance": slope,
            },
            **{**trim_base, "interpretation": "NOT_RUN", "C_m_at_delta0": intercept,
               "C_m_delta_per_deg": None, "C_m_delta": None, "C_m_delta_metric": cm_delta,
               "C_N_delta": None, "C_N_delta_metric": cn_delta},
        )
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": fit_cm}

    cm_delta = cm_delta_fit
    delta_trim = -intercept / slope
    if not math.isfinite(delta_trim):
        trim = _metric("NOT_RUN", value=None, unit="deg", reasons=["nonfinite_delta_trim"],
                       source_runs=[], inputs_used={**base_inputs, "x_cg_m": cg}, **trim_base)
        return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim, "delta_fit": fit_cm}
    trim_reasons: List[str] = []
    trim_caveats: List[str] = list(_FIT_CAVEATS) + [
        "trim is a moment-balance result at the target alpha_t for the fitted local linear delta model",
        "trimming does not make an inherently unstable configuration statically stable",
        "hinge moments, actuator rate/bandwidth, nonlinear saturation and aerodynamic interference are not modeled",
    ]
    if fit_warn:
        trim_reasons.extend(fit_reasons or ["delta_fit_has_warnings"])
    if dmax is None:
        within = None
        remaining = None
        trim_reasons.extend(dmax_reasons or ["missing_delta_authority_limit"])
        trim_caveats.append("no positive delta_max_deg limit was declared; control authority margin is unknown")
    else:
        within = abs(delta_trim) <= dmax + 1e-12
        remaining = dmax - abs(delta_trim)
        if not within:
            trim_reasons.append("delta_trim_outside_allowed_range")
            trim_caveats.append(f"|delta_trim|={abs(delta_trim):.9g} deg exceeds declared delta_max_deg={dmax:.9g} deg")
    trim_status = "WARN" if trim_reasons else "PASS"
    interpretation = "not_trimmed_within_range" if within is False else "trim_only_not_inherent_stability"
    has_zero_anchor = any(abs(x) <= 1e-12 for x in xs)
    if not has_zero_anchor:
        trim_caveats.append("delta=0 intercept is model-extrapolated from fitted nonzero delta points")
    if slope < 0:
        trim_caveats.append("fitted C_m_delta is negative; raw declared delta sign is used with no hidden reversal")
    trim_metric = _metric(
        trim_status, value=delta_trim, unit="deg", reasons=trim_reasons, caveats=trim_caveats,
        source_runs=[p["run_id"] for p in candidates],
        inputs_used={
            **base_inputs, "x_cg_m": cg, "mach": machs[0],
            "source_case_ids": [p["case_id"] for p in candidates],
            "delta_values_deg": xs, "C_m_values_CG": ycg,
            "C_m_at_delta0": intercept, "C_m_delta_per_deg": slope,
            "C_N_delta_per_deg": cn_delta.get("value_per_deg"),
            "C_m_at_delta0_meaning": "OLS intercept at delta=0 for fixed alpha_t",
            "formula": _FORMULAS["delta_trim"],
            "fit_r2": fit_cm.get("r2"), "fit_n": fit_cm.get("n"),
            "fit_max_abs_residual": fit_cm.get("max_abs_residual"),
        },
        **{
            **trim_base,
            "alpha_t_deg": target_f, "alpha_t_source": target_source,
            "allowed_range_deg": allowed_range, "within_allowed_range": within, "within_range": within,
            "remaining_authority_deg": remaining,
            "interpretation": interpretation,
            "C_m_at_delta0": intercept,
            "C_m_delta_per_deg": slope, "C_m_delta_per_rad": slope * 180.0 / math.pi,
            "C_m_delta": slope, "C_m_delta_metric": cm_delta,
            "C_N_delta": cn_delta.get("value_per_deg"), "C_N_delta_metric": cn_delta,
            "C_m0_at_alpha_t_is_fitted_intercept_not_zero_assumption": True,
            "formula": _FORMULAS["delta_trim"],
            "fit_r2": fit_cm.get("r2"), "fit_n": fit_cm.get("n"),
            "fit_max_abs_residual": fit_cm.get("max_abs_residual"),
            "authority_limit_reasons": _strings(dmax_reasons),
            "authority_limit_source": dmax_source,
            "source_case_ids": [p["case_id"] for p in candidates],
            "delta_trim_deg": delta_trim,
        },
    )
    return {"C_m_delta": cm_delta, "C_N_delta": cn_delta, "trim": trim_metric, "delta_fit": fit_cm}


def _other_derived_result(points: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    any_warn = False
    used_runs: List[str] = []
    all_rows_good = True
    for p in points:
        if not p.get("numeric_usable"):
            continue
        status = _point_quality_status(p)
        reasons = list(p.get("reasons") or [])
        caveats = list(p.get("caveats") or [])
        cons = p.get("coefficient_consistency") or {}
        row_reasons = list(reasons)
        row_caveats = list(caveats)
        if cons.get("status") == "WARN":
            any_warn = True
            all_rows_good = False
            row_reasons.extend(cons.get("reasons") or [])
        if status == "WARN":
            any_warn = True
        if p.get("C_L") is not None and p.get("C_D") is not None:
            used_runs.append(p["run_id"])
            rows.append({
                "case_id": p["case_id"], "run_id": p["run_id"], "alpha_deg": p.get("alpha_deg"),
                "delta_deg": p.get("delta_deg"), "status": status,
                "reasons": _strings(row_reasons), "caveats": _strings(row_caveats),
                "C_L": p.get("C_L"), "C_D": p.get("C_D"), "L_over_D": p.get("L_over_D"),
                "source": {"C_L": p.get("CL_source"), "C_D": p.get("CD_source")},
                "snapshot_reported_coefficients": p.get("snapshot_coefficients"),
                "consistency": p.get("coefficient_consistency"),
            })
        else:
            all_rows_good = False
    if rows:
        status = "WARN" if (any_warn or not all_rows_good) else "PASS"
        ld = _metric(
            status, value=None, unit="1", reasons=[] if all_rows_good else ["some_points_missing_or_warn_lift_drag"],
            caveats=[
                "C_L/C_D are summarized per case from snapshot wind-axis forces when available, otherwise from solver-reported CL/CD with a caveat",
                "snapshot-reported CM is null and is never used for pitch stability; pitch moment uses raw body moment M_z",
                "this is not a beta sweep, roll/yaw control model, or propulsion model",
            ],
            source_runs=used_runs,
            inputs_used={"rows": rows, "formula": "C_L = lift/(q_inf*S_ref); C_D = drag/(q_inf*S_ref); L/D = C_L/C_D"},
            value_kind="table", table=rows,
        )
    else:
        ld = _metric(
            "NOT_RUN", value=None, unit="1", reasons=["no_usable_wind_axis_or_reported_CL_CD"],
            caveats=["no lift/drag coefficient could be summarized from forces.wind_N or snapshot.coefficients"],
            source_runs=[], inputs_used={}, value_kind="table", table=[],
        )
    return {
        "lift_drag_summary": ld,
        "side_force_CY": _metric(
            "NOT_RUN", value=None, unit="1", reasons=["beta_not_modeled_unsupported"],
            caveats=["C_Y / side-force derivative is not supported in the first-version beta=0 static model; no beta cases are fabricated"],
            source_runs=[], inputs_used={"required": ["modeled nonzero beta sweep with confirmed lateral axis"], "beta_modeled": False},
        ),
        "roll_moment_C_roll": _metric(
            "NOT_RUN", value=None, unit="1", reasons=["roll_axis_and_spin_not_modeled_unsupported"],
            caveats=["snapshot raw moment vectors are left untouched; only the confirmed longitudinal pitch component is interpreted here"],
            source_runs=[], inputs_used={"required": ["confirmed roll axis/sign", "spin or roll-phase cases"], "supported": False},
        ),
        "yaw_moment_C_yaw": _metric(
            "NOT_RUN", value=None, unit="1", reasons=["yaw_axis_and_beta_not_modeled_unsupported"],
            caveats=["no yaw/beta/rudder variant model is fabricated by this first-version postprocessor"],
            source_runs=[], inputs_used={"required": ["confirmed yaw axis/sign", "beta and yaw-control variants"], "supported": False},
        ),
        "dynamic_stability": _metric(
            "NOT_RUN", value=None, unit="1", reasons=["static_steady_data_only_no_damping_inertia_rates"],
            caveats=["pitch damping, inertia, gyroscopic/spin coupling, servo dynamics and closed-loop stability are out of scope"],
            source_runs=[], inputs_used={"required": ["dynamic derivatives", "mass/inertia model", "rate/spin cases", "control law"], "supported": False},
        ),
        "hinge_moment_and_actuator_authority": _metric(
            "NOT_RUN", value=None, unit="1", reasons=["hinge_moment_and_actuator_model_not_available"],
            caveats=["delta_trim is aerodynamic moment balance only; hinge moment, actuator rate/bandwidth and saturation are not modeled"],
            source_runs=[], inputs_used={"required": ["hinge loads", "actuator envelope"], "supported": False},
        ),
    }


def _empty_derivative_bundle(reason: str, detail: str = "") -> Dict[str, Dict[str, Any]]:
    def mk(unit: str) -> Dict[str, Any]:
        return _metric("NOT_RUN", value=None, unit=unit, reasons=[reason],
                       caveats=[detail] if detail else [], source_runs=[], inputs_used={})
    return {
        "C_N_alpha": mk("1/deg"),
        "C_m_alpha_ref": mk("1/deg"),
        "C_m_alpha_CG": mk("1/deg"),
        "C_m_delta": mk("1/deg"),
        "C_N_delta": mk("1/deg"),
    }


def _append_reasons(metric: Dict[str, Any], reasons: Iterable[str]) -> None:
    metric["status"] = "FAIL" if metric.get("status") == "FAIL" else "NOT_RUN"
    metric["value"] = None
    metric["reasons"] = _strings(list(metric.get("reasons") or []) + list(reasons))


def _normalize_derivative_metrics(derivatives: Dict[str, Dict[str, Any]]) -> None:
    """Guarantee the documented derivative fields exist on every status path."""
    for metric in derivatives.values():
        numeric = metric.get("status") in ("PASS", "WARN")
        metric.setdefault("value_per_deg", metric.get("value") if numeric else None)
        metric.setdefault("value_per_rad", None)
        if not numeric:
            metric["value_per_deg"] = None
            metric["value_per_rad"] = None
        metric.setdefault("r2", None)
        metric.setdefault("n", 0)
        metric.setdefault("max_abs_residual", None)
        metric.setdefault("source_case_ids", [])
        metric.setdefault("quality", "strict_evidence" if metric.get("status") == "PASS" else (
            "engineering_warn" if metric.get("status") == "WARN" else "not_run"))


def _base_result(plan: Optional[Mapping[str, Any]], cause_reasons: List[str]) -> Dict[str, Any]:
    metrics = _empty_derivative_bundle(cause_reasons[0] if cause_reasons else "not_run", "; ".join(cause_reasons[1:]))
    conventions = {
        "schema_version": "1.0",
        "status": "NOT_RUN",
        "canonical_target": dict(_MODEL_CONVENTION),
        "formulas": dict(_FORMULAS),
        "fit_policy": {"min_baseline_points": MIN_BASELINE_POINTS, "min_alpha_span_deg": MIN_ALPHA_SPAN_DEG,
                       "min_delta_points": MIN_DELTA_POINTS, "min_r2": MIN_R2,
                       "negligible_CN_alpha_per_deg": NEGLIGIBLE_CN_ALPHA,
                       "negligible_Cm_alpha_per_deg": NEGLIGIBLE_CM_ALPHA,
                       "negligible_Cm_delta_per_deg": NEGLIGIBLE_CM_DELTA},
        "reasons": _strings(cause_reasons), "caveats": [], "source_runs": [], "inputs_used": {},
    }
    return {
        "schema_version": STABILITY_RESULT_SCHEMA_VERSION,
        "domain": DOMAIN,
        "analysis_type": ANALYSIS_TYPE,
        "module": dict(_AUTHORS),
        "status": "FAIL",
        "ok": False,
        "needs_input": True,
        "plan_id": plan.get("plan_id") if isinstance(plan, Mapping) else None,
        "template_id": (plan.get("template") or {}).get("id") if isinstance(plan, Mapping) and isinstance(plan.get("template"), Mapping) else None,
        "plan_hash": None,
        "plan_hash_declared": plan.get("plan_hash") if isinstance(plan, Mapping) else None,
        "plan_hash_recomputed": None,
        "plan_hash_matches": False,
        "units": {"alpha": "deg", "delta": "deg", "position": "m", "coefficients": "dimensionless"},
        "binding": {
            "status": "FAIL", "value": None, "unit": None,
            "reasons": _strings(cause_reasons), "caveats": [], "source_runs": [], "inputs_used": {},
            "binding_hash": None, "inventory_hash": None, "mesh_sha256": None,
        },
        "conventions": conventions,
        "warnings": _strings(cause_reasons), "caveats": _strings(cause_reasons),
        "questions": [],
        "input_issues": [_issue(r, r) for r in cause_reasons],
        "input_errors": [],
        "cases": [],
        "derivatives": metrics,
        "center_of_pressure": _metric("NOT_RUN", value=None, unit="m", reasons=cause_reasons, value_kind="table", table=[]),
        "neutral_point": _metric("NOT_RUN", value=None, unit="m", reasons=cause_reasons),
        "static_margin": _metric("NOT_RUN", value=None, unit="1", reasons=cause_reasons, interpretation="NOT_RUN"),
        "trim": _metric("NOT_RUN", value=None, unit="deg", reasons=cause_reasons, interpretation="NOT_RUN"),
        "other_derived": _other_derived_result([]),
        "narrative": {"summary": "NOT_RUN: " + "; ".join(cause_reasons), "trim": "NOT_RUN: no delta trim computed."},
        "limitations": [
            "offline read-only stability/trim postprocessor; it does not run Fluent or certify convergence",
            "linear small-alpha, single-Mach, fixed-delta model; dynamic stability/control design and multi-grid validation are out of scope",
            "beta/spin/rates/side force/roll/yaw control derivatives/hinge moments are not modeled and remain NOT_RUN",
        ],
    }


def analyze_static_stability(
    plan: Mapping[str, Any] | str | os.PathLike[str],
    snapshots: Any = (),
    *,
    min_baseline_points: int = MIN_BASELINE_POINTS,
    min_alpha_span_deg: float = MIN_ALPHA_SPAN_DEG,
    min_delta_points: int = MIN_DELTA_POINTS,
    min_r2: float = MIN_R2,
    trim_alpha_deg: Optional[float] = None,
    delta_max_deg: Optional[float] = None,
    snapshot_errors: Any = None,
    cg_x_m: Optional[float] = None,
    sign_convention_confirmation: Any = None,
    confirmation_max_validity_hours: float = CONFIRMATION_MAX_VALIDITY_HOURS,
) -> Dict[str, Any]:
    """Derive status-bearing static stability, neutral point, margin and trim.

    ``snapshots`` accepts v2 snapshot mappings, JSON paths, or reading-error
    records.  A mapping keyed by case_id/config_name is also accepted.  Inputs
    are aligned only by exact case_id/config_name/case.study.case_id; no fuzzy
    matching or silent pairing is performed.

    Raw plan/snapshot defaults stay pending and are rejected.  After an
    explicit user/operator confirmation, pass the audited object built by
    :func:`build_sign_convention_confirmation` (or an equivalent explicit
    credential) as ``sign_convention_confirmation=``.  It must match this
    plan's verified hash/binding/mesh coverage and time/source/provenance
    fields; it is recorded in ``conventions['confirmation']`` and at top level.
    """
    if isinstance(min_baseline_points, bool) or not isinstance(min_baseline_points, int) or min_baseline_points < 2:
        raise ValueError("min_baseline_points must be an integer >= 2")
    if isinstance(min_delta_points, bool) or not isinstance(min_delta_points, int) or min_delta_points < 2:
        raise ValueError("min_delta_points must be an integer >= 2")
    span_req = _positive(min_alpha_span_deg)
    if span_req is None:
        raise ValueError("min_alpha_span_deg must be finite and > 0")
    r2_req = _finite(min_r2)
    if r2_req is None or r2_req <= 0.0 or r2_req > 1.0:
        raise ValueError("min_r2 must be finite in (0, 1]")
    max_validity_hours_req = _finite(confirmation_max_validity_hours)
    if max_validity_hours_req is None or max_validity_hours_req <= 0.0:
        raise ValueError("confirmation_max_validity_hours must be finite and > 0")

    plan_source: Optional[str] = None
    if isinstance(plan, Mapping):
        plan_obj: Any = plan
    elif isinstance(plan, (str, os.PathLike)):
        plan_source = str(Path(str(plan)).expanduser().resolve())
        plan_obj, _, err = _read_json_path(plan)
        if err is not None:
            return _base_result(None, [f"plan_read_error: {err}"])
        if not isinstance(plan_obj, Mapping):
            return _base_result(None, ["plan_json_not_object"])
    else:
        return _base_result(None, ["plan_must_be_mapping_or_path"])

    assert isinstance(plan_obj, Mapping)
    ctx: Dict[str, Any] = {
        "input_issues": [],
        "_issue_keys": set(),
        "input_errors": [],
        "unconfirmed_snapshot_points": [],
        "convention_conflicts": [],
        "verified_plan_hash": None,
        "plan_id": plan_obj.get("plan_id"),
    }
    fatal_reasons: List[str] = []
    declared_hash = plan_obj.get("plan_hash")
    declared_hash_norm = declared_hash.strip().lower() if isinstance(declared_hash, str) and declared_hash.strip() else None
    recomputed_hash: Optional[str] = None
    try:
        recomputed_hash = compute_plan_hash(plan_obj).lower()
    except Exception as exc:  # noqa: BLE001
        fatal_reasons.append(f"plan_hash_computation_error: {type(exc).__name__}: {exc}")
    plan_hash_matches = bool(declared_hash_norm and recomputed_hash and declared_hash_norm == recomputed_hash)
    if declared_hash_norm is None:
        fatal_reasons.append("missing_plan_hash")
    elif recomputed_hash is not None and declared_hash_norm != recomputed_hash:
        fatal_reasons.append("plan_hash_mismatch")
    if plan_hash_matches and recomputed_hash:
        ctx["verified_plan_hash"] = recomputed_hash
    else:
        fatal_reasons.append("plan_hash_not_verified")

    tpl = plan_obj.get("template") if isinstance(plan_obj.get("template"), Mapping) else {}
    template_id = tpl.get("id") if isinstance(tpl.get("id"), str) else None
    template_domain = tpl.get("domain") if isinstance(tpl.get("domain"), str) else None
    ctx["template_id"] = template_id
    if template_domain != DOMAIN:
        fatal_reasons.append(f"unsupported_plan_domain: {template_domain!r}")
    if template_id not in SUPPORTED_PLAN_TEMPLATE_IDS:
        fatal_reasons.append(f"unsupported_plan_template_id: {template_id!r}")

    metas, meta_issues = _normalize_plan_meta(plan_obj)
    for issue in meta_issues:
        _add_case_issue(ctx, issue["code"], issue["message"], case_id=issue.get("case_id"))
        fatal_reasons.append(f"{issue['code']}: {issue['message']}")
    binding = _validate_plan_binding(plan_obj, metas)
    binding["plan_hash"] = ctx["verified_plan_hash"]
    binding["plan_hash_declared"] = declared_hash
    binding["plan_hash_recomputed"] = recomputed_hash
    binding["plan_hash_matches"] = plan_hash_matches
    if not plan_hash_matches:
        binding["status"] = "FAIL"
        binding["reasons"] = _strings(list(binding.get("reasons") or []) + [
            "missing_plan_hash" if declared_hash_norm is None else "plan_hash_mismatch",
            "plan_hash_not_verified",
        ])
    if binding["status"] != "PASS":
        fatal_reasons.append("plan_binding_invalid: " + "; ".join(binding.get("reasons") or []))
    fatal_reasons = _strings(fatal_reasons)
    plan_conv = _convention_snapshot_from_plan(plan_obj)
    if plan_conv.get("conflict"):
        ctx["convention_conflicts"].append("plan")
        _add_case_issue(ctx, "plan_sign_convention_conflict",
                        "plan axes/reference/sign blocks contradict canonical confirmed signs")
    plan_ref = plan_obj.get("reference") if isinstance(plan_obj.get("reference"), Mapping) else {}

    fatal = bool(fatal_reasons)
    early_reasons: List[str] = list(fatal_reasons)
    assigned: Dict[str, List[Dict[str, Any]]] = {m["case_id"]: [] for m in metas}
    points: List[Dict[str, Any]] = []
    cases: List[Dict[str, Any]] = []
    cg: Optional[float] = None
    cg_info: Dict[str, Any] = {"status": "NOT_RUN", "x_cg_m": None,
                              "reasons": early_reasons or ["not_evaluated"], "candidates": []}
    placeholder_conventions: Dict[str, Any] = {
        "schema_version": "1.0", "status": "NOT_RUN",
        "canonical_target": dict(_MODEL_CONVENTION), "formulas": dict(_FORMULAS),
    }
    confirmation_requested = sign_convention_confirmation is not None
    confirmation_audit: Optional[Dict[str, Any]] = None
    confirmation_invalid = False
    hard_conflict_suppressed = False

    if fatal:
        cases = [
            _stub_case(m, None, "FAIL", fatal_reasons, cg=None, cg_info=cg_info, conventions_block=placeholder_conventions)
            for m in metas
        ]
    else:
        assigned = _align_snapshot_inputs(snapshots, snapshot_errors, metas, ctx)
        if confirmation_requested:
            cred_valid, audit = _validate_sign_convention_confirmation(
                sign_convention_confirmation, binding, ctx, metas, assigned,
                max_validity_hours=max_validity_hours_req)
            if cred_valid and (not plan_conv.get("axes_ok") or plan_conv.get("conflict")):
                cred_valid = False
                audit["status"] = "INVALID"
                audit["reasons"] = _strings(list(audit.get("reasons") or []) + ["confirmation_cannot_override_plan_axis_or_sign_conflict"])
            confirmation_audit = audit
            ctx["confirmation_audit"] = audit
            if cred_valid:
                ctx["sign_confirmation_valid"] = True
                plan_conv["credential_confirmed"] = True
                if not plan_conv["ok"]:
                    plan_conv["declared_pending_reasons"] = list(plan_conv.get("reasons") or [])
                    plan_conv["credential_override"] = "explicit_validated_sign_convention_confirmation"
                    plan_conv["ok"] = True
                    plan_conv["reasons"] = []
            else:
                confirmation_invalid = True
                ctx["sign_confirmation_valid"] = False
                _add_case_issue(ctx, "invalid_sign_convention_confirmation",
                                "; ".join(audit.get("reasons") or ["invalid credential"]))
                early_reasons = ["invalid_sign_convention_confirmation"]
                cg_info["reasons"] = early_reasons
                for meta in metas:
                    cases.append(_stub_case(meta, None, "FAIL", early_reasons, cg=None,
                                            cg_info=cg_info, conventions_block=placeholder_conventions))
        if confirmation_invalid:
            pass
        elif not plan_conv["ok"]:
            early_reasons = list(plan_conv["reasons"])
            cg_info["reasons"] = early_reasons
            for meta in metas:
                cid = meta["case_id"]
                items = assigned.get(cid) or []
                if not items:
                    st, rs = "NOT_RUN", ["missing_snapshot"]
                elif len(items) > 1:
                    st, rs = "FAIL", ["duplicate_case_id"]
                elif items[0]["kind"] == "error":
                    st, rs = "FAIL", ["snapshot_input_error"]
                else:
                    st, rs = "NOT_RUN", list(plan_conv["reasons"]) + ["plan_sign_convention_unconfirmed"]
                cases.append(_stub_case(meta, items[0] if len(items) == 1 else None, st, rs,
                                        cg=None, cg_info=cg_info, conventions_block=placeholder_conventions))
        else:
            point_by_id: Dict[str, Dict[str, Any]] = {}
            for meta in metas:
                cid = meta["case_id"]
                items = assigned.get(cid) or []
                if len(items) == 1 and items[0]["kind"] == "snapshot":
                    p = _evaluate_snapshot_point(meta, items[0], plan_obj, plan_ref, binding, ctx)
                    points.append(p)
                    point_by_id[cid] = p
            if ctx.get("convention_hard_conflict"):
                hard_conflict_suppressed = True
                hard_reason = str(ctx.get("convention_hard_reason") or "snapshot_sign_convention_conflict")
                early_reasons = [hard_reason]
                cg_info = {"status": "FAIL", "x_cg_m": None, "reasons": [hard_reason], "candidates": []}
                for meta in metas:
                    cid = meta["case_id"]
                    items = assigned.get(cid) or []
                    p = point_by_id.get(cid)
                    if p is not None:
                        if p.get("status") == "FAIL":
                            st, rs = "FAIL", list(p.get("reasons") or [hard_reason])
                        else:
                            st, rs = "NOT_RUN", [hard_reason, "blocked_by_snapshot_convention_conflict"]
                    elif not items:
                        st, rs = "NOT_RUN", ["missing_snapshot"]
                    elif len(items) > 1:
                        st, rs = "FAIL", ["duplicate_case_id", "conflicting_snapshot_entries"]
                    elif items[0]["kind"] == "error":
                        st, rs = "FAIL", ["snapshot_input_error"]
                    else:
                        st, rs = "NOT_RUN", ["not_evaluated"]
                    cases.append(_stub_case(meta, items[0] if len(items) == 1 else None, st, rs,
                                            cg=None, cg_info=cg_info, conventions_block=placeholder_conventions))
            else:
                cg, cg_info = _resolve_cg(points, plan_ref, cg_x_m, ctx)
                _finalize_cg_metrics(points, cg, cg_info)

    # Plan-level fatal/early issues never yield numeric results.
    if fatal:
        early_reasons = fatal_reasons

    # Binding aggregate diagnostics reflect per-snapshot mismatches.
    for p in points:
        ib = p.get("input_binding") or {}
        if ib.get("status") == "FAIL":
            binding["status"] = "FAIL"
            binding["reasons"] = _strings(list(binding.get("reasons") or []) + list(ib.get("reasons") or []))
        elif ib.get("status") == "WARN" and binding.get("status") == "PASS":
            binding["status"] = "WARN"
            binding["reasons"] = _strings(list(binding.get("reasons") or []) + list(ib.get("reasons") or []))
    binding["status"] = binding.get("status") if binding.get("status") in VALID_STATUSES else "FAIL"
    binding["value"] = None
    binding["unit"] = None

    # Snapshot convention conflicts tracked during evaluation turn top-level
    # conventions into an explicit failure rather than silently confirming.
    conv_reasons: List[str] = []
    conv_confirmed_snaps: List[str] = []
    snapshot_conv_sources: Dict[str, Any] = {}
    if fatal:
        conv_reasons.extend(fatal_reasons)
    elif confirmation_invalid:
        conv_reasons.append("invalid_sign_convention_confirmation")
    elif not plan_conv["ok"]:
        conv_reasons.extend(plan_conv["reasons"])
    for p in points:
        sc = p.get("snapshot_conventions")
        if isinstance(sc, Mapping):
            snapshot_conv_sources[p["case_id"]] = {
                "declared": sc.get("declared"), "sign_status_sources": sc.get("sign_status_sources"),
                "confirmed": sc.get("confirmed"), "reasons": sc.get("reasons"),
                "confirmed_by_credential": bool(sc.get("confirmed_by_credential")),
                "declared_pending_reasons": sc.get("declared_pending_reasons"),
                "pending_placeholders": sc.get("pending_placeholders"),
                "explicit_conflicts": [r for r in (sc.get("explicit_conflicts") or [])
                                       if r != "snapshot_axis_convention_mismatch"],
            }
            if sc.get("confirmed") and sc.get("axes_ok"):
                conv_confirmed_snaps.append(p["case_id"])
            else:
                conv_reasons.extend(sc.get("reasons") or ["snapshot_sign_convention_unconfirmed"])
    conv_status = "FAIL" if (fatal or confirmation_invalid or ctx["convention_conflicts"]) else (
        "PASS" if plan_conv["ok"] and not conv_reasons else "NOT_RUN"
    )
    confirmation_public: Dict[str, Any] = confirmation_audit if confirmation_audit is not None else {
        "status": "NOT_PROVIDED",
        "note": "no explicit confirmation credential supplied; only declarations already explicitly confirmed by their producers can enable numeric derivation",
    }
    conventions_block = {
        "schema_version": "1.0",
        "status": conv_status,
        "canonical_target": dict(_MODEL_CONVENTION),
        "plan_declarations": {
            "declared": plan_conv.get("declared"),
            "sign_status_sources": plan_conv.get("sign_status_sources"),
            "axes_ok": plan_conv.get("axes_ok"),
            "declared_pending_reasons": plan_conv.get("declared_pending_reasons"),
            "confirmed_by_credential": bool(plan_conv.get("credential_confirmed")),
            "credential_override": plan_conv.get("credential_override"),
        },
        "snapshot_declarations": snapshot_conv_sources,
        "confirmation": _jsonable(confirmation_public),
        "confirmation_chain": _jsonable(confirmation_public),
        "formulas": dict(_FORMULAS),
        "units": {"alpha": "deg", "delta": "deg", "position": "m", "C_N": "1", "C_m": "1", "slopes": "1/deg (also per_rad=per_deg*180/pi)"},
        "derived_object_schema": ["status", "value", "unit", "reasons", "caveats", "source_runs", "inputs_used"],
        "sign_convention": {
            "x_aft_positive": "+X", "normal_positive": "+Y", "pitch_moment_positive": "+Z",
            "pitch_moment_positive_means": "nose_up", "alpha_positive": "nose_up in XY plane",
            "no_hidden_sign_flip": True,
        },
        "fit_policy": {
            "min_baseline_points": min_baseline_points,
            "min_alpha_span_deg": span_req,
            "min_distinct_alpha_points": min_baseline_points,
            "min_delta_points": min_delta_points,
            "min_distinct_delta_points": min_delta_points,
            "min_r2": r2_req,
            "negligible_CN_alpha_per_deg": NEGLIGIBLE_CN_ALPHA,
            "negligible_Cm_alpha_per_deg": NEGLIGIBLE_CM_ALPHA,
            "negligible_Cm_delta_per_deg": NEGLIGIBLE_CM_DELTA,
            "negligible_CN_point": NEGLIGIBLE_CN_VALUE,
            "model_scope": "single fixed Mach, fixed baseline/declared delta class, small-angle linear OLS",
        },
        "reasons": _strings(conv_reasons),
        "caveats": [
            "numeric derivation is blocked unless plan and every used snapshot explicitly confirm canonical axes and pitch/normal/alpha signs",
            "beta/spin/rates are unmodeled; null snapshot beta/spin in the static baseline is treated as zero with an explicit caveat, any nonzero value stays NOT_RUN",
        ],
        "source_runs": [p["run_id"] for p in points if p.get("case_id") in conv_confirmed_snaps],
        "inputs_used": {"plan_hash": ctx.get("verified_plan_hash"), "confirmed_snapshot_case_ids": conv_confirmed_snaps},
    }

    # Analyses are deterministic functions of validated numeric points.  For
    # fatal/unconfirmed-plan branches points is empty and early reasons are
    # appended to every core result below.
    alpha_result = _alpha_analysis(
        points, metas, cg, cg_info, ctx,
        min_points=min_baseline_points, min_span=span_req, min_r2=r2_req,
    )
    neutral_point, static_margin = _neutral_and_margin_analysis(alpha_result, cg, cg_info)
    center_of_pressure = _center_of_pressure_result(points, metas, cg, cg_info)
    delta_result = _delta_analysis(
        points, plan_obj, metas, cg, cg_info, ctx,
        min_delta_points=min_delta_points, min_r2=r2_req,
        trim_alpha_deg=trim_alpha_deg, delta_max_deg=delta_max_deg,
    )
    other_derived = _other_derived_result(points)
    derivatives: Dict[str, Any] = {
        "C_N_alpha": alpha_result["metrics"]["C_N_alpha"],
        "C_m_alpha_ref": alpha_result["metrics"]["C_m_alpha_ref"],
        "C_m_alpha_CG": alpha_result["metrics"]["C_m_alpha_CG"],
        "C_m_delta": delta_result["C_m_delta"],
        "C_N_delta": delta_result["C_N_delta"],
    }
    trim = delta_result["trim"]
    trim["inherent_stability_interpretation"] = static_margin.get("interpretation")
    if early_reasons:
        root = [("plan binding invalid" if fatal else "plan/sign convention unconfirmed")]
        for m in derivatives.values():
            _append_reasons(m, early_reasons)
        for m in (center_of_pressure, neutral_point, static_margin, trim):
            _append_reasons(m, early_reasons)
    # Attach top-level CP/NP/SM context only after any early-reason overrides.
    _normalize_derivative_metrics(derivatives)
    neutral_point["x_NP_m"] = neutral_point.get("value") if neutral_point.get("status") in ("PASS", "WARN") else None
    neutral_point.setdefault("x_ref_m", neutral_point.get("inputs_used", {}).get("x_ref_m"))
    static_margin.setdefault("percent_of_d_ref", None)
    static_margin.setdefault("SM_percent_of_d_ref", static_margin.get("percent_of_d_ref"))
    center_of_pressure.setdefault("x_ref_m", None)
    static_margin["C_N_alpha"] = derivatives["C_N_alpha"]
    static_margin["C_m_alpha_CG"] = derivatives["C_m_alpha_CG"]
    trim["C_m_delta"] = derivatives["C_m_delta"].get("value_per_deg") if derivatives["C_m_delta"].get("status") in ("PASS", "WARN") else None
    trim["C_N_delta"] = derivatives["C_N_delta"].get("value_per_deg") if derivatives["C_N_delta"].get("status") in ("PASS", "WARN") else None
    trim["C_m_delta_metric"] = derivatives["C_m_delta"]
    trim["C_N_delta_metric"] = derivatives["C_N_delta"]
    trim["within_range"] = trim.get("within_allowed_range")
    if static_margin.get("interpretation") == "unstable":
        trim["caveats"] = _strings(list(trim.get("caveats") or []) + [
            "baseline configuration is statically unstable at fixed CG/delta: trim is moment balance only and requires active closed-loop/dynamic analysis",
        ])

    # Cases (post-evaluation) for non-early paths; snapshot errors never silently vanish.
    if not fatal and plan_conv["ok"] and not confirmation_invalid and not hard_conflict_suppressed:
        cases = []
        point_by_id = {p["case_id"]: p for p in points}
        for meta in metas:
            cid = meta["case_id"]
            items = assigned.get(cid) or []
            if cid in point_by_id:
                cases.append(_case_from_point(point_by_id[cid], cg, cg_info, conventions_block))
            elif not items:
                cases.append(_stub_case(meta, None, "NOT_RUN", ["missing_snapshot"], cg=cg, cg_info=cg_info, conventions_block=conventions_block))
            elif len(items) > 1:
                cases.append(_stub_case(meta, items[0], "FAIL", ["duplicate_case_id", "conflicting_snapshot_entries"], cg=cg, cg_info=cg_info, conventions_block=conventions_block))
            elif items[0]["kind"] == "error":
                cases.append(_stub_case(meta, items[0], "FAIL", ["snapshot_input_error"], cg=cg, cg_info=cg_info, conventions_block=conventions_block))
            else:
                # Defensive: should have been evaluated above.
                cases.append(_stub_case(meta, items[0], "NOT_RUN", ["not_evaluated"], cg=cg, cg_info=cg_info, conventions_block=conventions_block))

    # Deterministic structured input issues, warnings and questions.
    input_issues = sorted(ctx["input_issues"], key=lambda x: (str(x.get("case_id") or ""), x["code"], x["message"]))
    warnings: List[str] = [f"{i['code']}: {i['message']}" for i in input_issues]
    if early_reasons:
        warnings.extend(early_reasons)
    for p in points:
        for cav in p.get("caveats") or []:
            warnings.append(f"{p['case_id']}: {cav}")
        for r in p.get("reasons") or []:
            if p.get("status") in ("WARN", "FAIL", "NOT_RUN"):
                warnings.append(f"{p['case_id']}: {r}")
    warnings = _strings(warnings)
    required_deliverable_metrics: List[Tuple[str, Dict[str, Any]]] = [
        ("C_N_alpha", derivatives["C_N_alpha"]),
        ("C_m_alpha_ref", derivatives["C_m_alpha_ref"]),
        ("C_m_alpha_CG", derivatives["C_m_alpha_CG"]),
        ("C_m_delta", derivatives["C_m_delta"]),
        ("C_N_delta", derivatives["C_N_delta"]),
        ("neutral_point", neutral_point),
        ("static_margin", static_margin),
        ("trim", trim),
    ]
    deliverables: List[Dict[str, Any]] = []
    critical_missing: List[str] = []
    for did, dm in required_deliverable_metrics:
        delivered = bool(dm.get("status") in ("PASS", "WARN") and dm.get("value") is not None)
        deliverables.append({
            "id": did, "status": dm.get("status"), "delivered": delivered,
            "value_present": dm.get("value") is not None,
            "reasons": list(dm.get("reasons") or []) if not delivered else [],
        })
        if not delivered:
            critical_missing.append(did)
    if critical_missing:
        warnings = _strings(list(warnings) + [
            f"{d['id']}: {r}" for d in deliverables if not d["delivered"]
            for r in (d.get("reasons") or [d.get("status") or "not_delivered"])
        ])
    questions: List[Dict[str, Any]] = []
    if fatal:
        questions.append({
            "id": "plan.binding_and_hash", "kind": "invalid_plan_input", "required": True,
            "prompt": "Resolve plan hash/template/binding/delta declaration issues before deriving stability.",
            "reasons": fatal_reasons,
        })
    elif confirmation_invalid:
        questions.append({
            "id": "sign_convention_confirmation.invalid",
            "kind": "sign_convention_confirmation", "required": True,
            "prompt": "Supply a valid explicit user/operator confirmation credential matching this plan's verified hashes, coverage and time constraints.",
            "reasons": (confirmation_audit or {}).get("reasons") or ["invalid_sign_convention_confirmation"],
        })
    elif not plan_conv["ok"]:
        questions.append({
            "id": "plan.sign_convention_confirmation", "kind": "sign_convention_confirmation", "required": True,
            "prompt": "Confirm canonical plan axes/signs (+X aft, +Y normal up, +Z pitch nose-up, alpha positive nose-up) in plan declarations and recompute plan_hash.",
            "current_status_sources": plan_conv.get("sign_status_sources"), "reasons": plan_conv.get("reasons"),
        })
    if ctx.get("unconfirmed_snapshot_points"):
        questions.append({
            "id": "snapshot.sign_convention_confirmation", "kind": "sign_convention_confirmation", "required": True,
            "case_ids": sorted(ctx["unconfirmed_snapshot_points"]),
            "prompt": "Snapshots must explicitly confirm axes/sign conventions in reference.sign before numeric derivation.",
        })
    if cg is None:
        questions.append({
            "id": "cg_x_m", "kind": "cg_input", "required": True,
            "required_for": ["static_margin", "C_m_alpha_CG", "trim"],
            "prompt": "Provide explicit axial x_cg_m in plan/reference (or as cg_x_m argument); a moment center with semantic=CG must coincide with x_CG, and moment_center semantic reference/other/unknown is never promoted to CG.",
            "reasons": cg_info.get("reasons"),
        })
    if (not fatal and not confirmation_invalid and not early_reasons
            and critical_missing):
        questions.append({
            "id": "critical_derived_outputs", "kind": "missing_required_derived_output",
            "required": True, "missing": list(critical_missing),
            "prompt": "Provide the missing necessary inputs/evidence (for example explicit CG, declared control-effect model/nonzero C_m_delta fit, valid alpha sweep) before claiming a complete stability/trim result.",
            "reasons": [f"{x} is {next(d['status'] for d in deliverables if d['id'] == x)}" for x in critical_missing],
        })
    questions = sorted(questions, key=lambda q: q["id"])

    # Aggregate overall status from actual numeric/PASS-WARN outputs, not from
    # promised-but-absent optional metrics.  Required questions, needs_input
    # and an explicitly unconfirmed sign convention are fail-closed: already
    # measurable subset metrics may be retained, but the overall result cannot
    # be PASS/ok=True while a required confirmation is missing.
    input_conflict = bool(input_issues) or fatal
    required_questions = [q for q in questions if q.get("required") is True]
    questions_sign_needed = any(
        q["kind"] in ("invalid_plan_input", "sign_convention_confirmation") for q in questions
    )
    snapshot_sign_unconfirmed = bool(ctx.get("unconfirmed_snapshot_points"))
    needs_input = bool(input_conflict or early_reasons or questions_sign_needed or required_questions or critical_missing)
    core_metric_statuses = [m.get("status") for m in derivatives.values()] + [
        neutral_point.get("status"), static_margin.get("status"), trim.get("status"),
    ]
    auxiliary_statuses = [
        center_of_pressure.get("status"), other_derived["lift_drag_summary"].get("status"),
    ]
    any_numeric_derived = any(s in ("PASS", "WARN") for s in core_metric_statuses)
    any_warn = (any(s == "WARN" for s in core_metric_statuses + auxiliary_statuses)
                or any(c.get("status") == "WARN" for c in cases))
    any_case_fail = any(c["stability"].get("status") == "FAIL" for c in cases)
    if input_conflict:
        top_status = "FAIL"
    elif early_reasons:
        top_status = "NOT_RUN"
    elif (needs_input or questions_sign_needed or required_questions
          or snapshot_sign_unconfirmed or conv_status != "PASS"):
        # Fail closed for a referenced snapshot with pending sign convention:
        # keep any measured subset numbers, but make overall status consistent
        # with the sign question / needs_input / conventions NOT_RUN.
        top_status = "NOT_RUN"
    elif critical_missing:
        # Partial subset metrics are retained, but an overall PASS/ok=True is
        # allowed only when every requested core deliverable was actually
        # produced (missing CG, missing delta model, singular C_m_delta, etc.
        # therefore fail closed).
        top_status = "NOT_RUN"
    elif not any_numeric_derived:
        top_status = "FAIL" if any_case_fail else "NOT_RUN"
    elif any_warn or any_case_fail:
        top_status = "WARN"
    else:
        top_status = "PASS"
    ok = bool(
        top_status in ("PASS", "WARN")
        and not input_conflict and not early_reasons and not needs_input
        and not questions_sign_needed and not required_questions
        and not snapshot_sign_unconfirmed and conv_status == "PASS"
        and not critical_missing
    )

    # Narrative is display-only (rounded formatting); raw numbers in metrics are full precision.
    sm_val = static_margin.get("value")
    cn_slope = derivatives["C_N_alpha"].get("value_per_deg")
    cm_slope_ref = derivatives["C_m_alpha_ref"].get("value_per_deg")
    cm_slope_cg = derivatives["C_m_alpha_CG"].get("value_per_deg")
    if top_status in ("NOT_RUN", "FAIL"):
        blocking_notes = list(early_reasons) + [i["message"] for i in input_issues]
        if snapshot_sign_unconfirmed:
            blocking_notes.append(
                "snapshot sign convention unconfirmed for: "
                + ", ".join(sorted(ctx["unconfirmed_snapshot_points"]))
            )
        if critical_missing:
            blocking_notes.append("required derived outputs missing or not delivered: " + ", ".join(critical_missing))
        if not blocking_notes:
            blocking_notes = ["no complete confirmed evidence for a stability/trim conclusion"]
        summary_text = f"{top_status}: no overall stability/trim conclusion. " + "; ".join(_strings(blocking_notes))
        if any_numeric_derived and (snapshot_sign_unconfirmed or critical_missing):
            summary_text += " Measurable subset metrics are retained as partial evidence only."
    else:
        summary_text = (
            f"{top_status}: C_N_alpha={cn_slope:.6g} 1/deg, C_m_alpha_ref={cm_slope_ref:.6g} 1/deg"
            if cn_slope is not None and cm_slope_ref is not None else f"{top_status}: partial derivatives available"
        )
        if cm_slope_cg is not None and sm_val is not None:
            summary_text += (
                f", C_m_alpha_CG={cm_slope_cg:.6g} 1/deg, SM_d={sm_val:.6g} "
                f"({static_margin.get('interpretation')}; static only)."
            )
    if trim.get("value") is not None:
        trim_text = (
            f"delta_trim(alpha_t={trim.get('alpha_t_deg')})={trim['value']:.6g} deg; "
            f"{trim.get('interpretation')}; this is local linear moment balance only, not proof of inherent static/dynamic stability."
        )
    else:
        trim_text = "NOT_RUN: no delta trim computed (" + ", ".join(trim.get("reasons") or ["insufficient inputs"]) + ")."

    result: Dict[str, Any] = {
        "schema_version": STABILITY_RESULT_SCHEMA_VERSION,
        "domain": DOMAIN,
        "analysis_type": ANALYSIS_TYPE,
        "module": dict(_AUTHORS),
        "status": top_status,
        "ok": bool(ok),
        "needs_input": bool(needs_input),
        "plan_id": plan_obj.get("plan_id"),
        "template_id": template_id,
        "plan_source": plan_source,
        "plan_hash": ctx.get("verified_plan_hash"),
        "plan_hash_declared": declared_hash,
        "plan_hash_recomputed": recomputed_hash,
        "plan_hash_matches": plan_hash_matches,
        "units": {"alpha": "deg", "delta": "deg", "position": "m", "coefficients": "dimensionless"},
        "binding": _jsonable(binding),
        "conventions": _jsonable(conventions_block),
        "sign_convention_confirmation": _jsonable(confirmation_public),
        "deliverables": _jsonable(deliverables),
        "critical_missing": list(critical_missing),
        "warnings": warnings,
        "caveats": warnings,
        "questions": _jsonable(questions),
        "input_issues": _jsonable(input_issues),
        "input_errors": _jsonable(ctx["input_errors"]),
        "cg": _jsonable(cg_info),
        "cases": _jsonable(cases),
        "derivatives": _jsonable(derivatives),
        "center_of_pressure": _jsonable(center_of_pressure),
        "neutral_point": _jsonable(neutral_point),
        "static_margin": _jsonable(static_margin),
        "trim": _jsonable(trim),
        "other_derived": _jsonable(other_derived),
        "delta_model": _jsonable({
            "has_explicit_delta_model": _delta_policy(plan_obj, metas)["has_explicit_delta_model"],
            "explicit_variant_models": _delta_policy(plan_obj, metas)["explicit_variant_models"],
            "target_alpha_t_deg": trim.get("alpha_t_deg"),
            "allowed_range_deg": trim.get("allowed_range_deg"),
        }),
        "narrative": {"summary": summary_text, "trim": trim_text},
        "limitations": [
            "offline read-only stability/trim postprocessor; it does not run Fluent or certify convergence",
            "ordinary least-squares linear small-alpha model at a single fixed Mach and delta class; not a nonlinear, multi-Mach, uncertainty or validation-grade model",
            "static stability about fixed explicit CG is not dynamic/closed-loop stability; trim is moment balance only",
            "beta/spin/rates, side-force/roll/yaw control derivatives, hinge moments and actuator authority are not modeled and stay NOT_RUN",
            "raw snapshots are never modified; reporting, CLI, report_context and exporter integration are deferred to separate layers",
            "sign-convention confirmation is a finite-lived local operator audit assertion only, not a cryptographic signature/MAC or authenticated user identity; upstream must protect provenance and credential creation",
        ],
    }
    return result


#: Explicit aliases for callers/tests that use either naming.
analyze_stability = analyze_static_stability
build_stability_result = analyze_static_stability


__all__ = [
    "STABILITY_MODULE_VERSION", "STABILITY_RESULT_SCHEMA_VERSION", "STABILITY_CASE_SCHEMA_VERSION",
    "VALID_STATUSES", "ANALYSIS_TYPE", "DOMAIN",
    "MIN_BASELINE_POINTS", "MIN_ALPHA_SPAN_DEG", "MIN_DELTA_POINTS", "MIN_R2",
    "NEGLIGIBLE_CN_ALPHA", "NEGLIGIBLE_CM_ALPHA", "NEGLIGIBLE_CM_DELTA", "NEGLIGIBLE_CN_VALUE",
    "fit_linear", "analyze_static_stability", "analyze_stability", "build_stability_result",
    "CONFIRMATION_SCHEMA_VERSION", "ALLOWED_CONFIRMATION_SOURCES",
    "CONFIRMATION_DEFAULT_VALIDITY_HOURS", "CONFIRMATION_MAX_VALIDITY_HOURS",
    "CONFIRMATION_ASSERTION_SCOPE", "CONFIRMATION_AUDIT_NOTE",
    "build_sign_convention_confirmation",
]
