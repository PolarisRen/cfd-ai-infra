"""Route-A A0 D-scaled local-refinement advice prototype (offline, advisory only).

This module is a *suggestion layer* built on top of an existing
``geometry_semantics`` result (the P0-G prototype) or a minimal equivalent
mapping.  It is a pure, deterministic, in-memory function: it does not read or
write files, import Fluent/PyFluent/SpaceClaim, emit TUI commands, produce a
YAML mesh recipe, or claim that any mesh is executable/validated.

Public API
----------
``build_refinement_advice(geometry_semantics, *, user_declared=None,
                          d_ref_m=None, flow=None, budget=None, options=None)
    -> dict``

Input
-----
* ``geometry_semantics``: either the full mapping returned by
  ``geometry_semantics.analyze_geometry`` / ``analyze_file`` (it contains
  ``"geometry_semantics"``), or the ``geometry_semantics`` mapping itself, or
  a minimal mapping with ``D_m`` and/or ``axis`` + ``segments`` +
  ``wing_groups``.
* ``user_declared`` (optional): explicit user declarations that take priority
  over geometry semantics.  Supported keys: ``D_m`` (alias ``d_ref_m``),
  ``axis`` (``{"origin_m": [...], "direction": [...]}``), ``flow`` /
  ``flow_direction``, and ``boxes`` (list of explicit advisory boxes:
  ``axial_range_m``, ``transverse_half_extent_m`` as ``{"e1": ..., "e2": ...}``
  or ``[h1, h2]``, optional ``transverse_center_m``, and
  ``target_cell_size_m`` or ``h_over_D``; optional ``name``/``role``).
* ``d_ref_m``: explicit D override in metres (user declaration class).
* ``flow``: explicit downstream flow direction (3-vector, axis token, or
  mapping with ``direction`` and optional ``source``/``confidence``/
  ``evidence``).  The body axis from ``geometry_semantics`` is *not* assumed to
  be the flow direction; if no flow direction is known the wake suggestion is
  withheld and a question is returned.
* ``budget``: optional caps ``max_boxes`` (default 6), ``max_cells_estimate``
  (optional hard nominal-fill cap), ``warn_cells_estimate`` (default 1.5e6),
  ``d_tolerance_rel`` (default 0.25), ``d_range_m`` (optional ``[lo, hi]``).
* ``options``: optional recipe constants; see ``DEFAULT_OPTIONS``.

Output
------
A JSON-serialisable dict with ``schema_version``
``"route_a_refinement_advice/0.1"``.  ``status`` is always one of
``"advisory_hint_only_not_executable"`` or
``"withheld_needs_input_not_executable"``; the result always carries
``advisory_only=True``, ``executable=False``, ``confirmed=False`` and
``quality_validated=False``.  Each box separates the *geometry envelope*
(``geometry_box``: axial range, transverse half extents, lengths in metres and
D multiples, centre and axes) from the *suggested target cell size inside the
box* (``target_cell_size``: ``h_m``, ``h_over_D``).  Cell-count numbers are
uniform-fill order-of-magnitude estimates with explicit assumptions, never
measured counts or guarantees.

Priority: ``user_declared`` > ``template`` > ``geometry_semantics`` (with its
per-feature confidence/evidence) > ``auto_inference`` (A0 heuristics such as
the wake strip or optional mid-body bands) > ``unknown_or_questions``.
Low-confidence features, unsupported layouts, invalid hints and missing D/axis
are withheld with structured ``questions``/``needs_input``; they are never
promoted to confirmed values.
"""
from __future__ import annotations

import hashlib
import json
import math
import numbers
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SCHEMA_VERSION = "route_a_refinement_advice/0.1"
MODULE_VERSION = "a0_refinement_advice_prototype/0.1"

STATUS_ADVISORY = "advisory_hint_only_not_executable"
STATUS_WITHHELD = "withheld_needs_input_not_executable"

PRIORITY_ORDER: Tuple[str, ...] = (
    "user_declared",
    "template",
    "geometry_semantics",
    "auto_inference",
    "unknown_or_questions",
)

CONFIDENCE_LEVELS = ("high", "medium", "low", "unknown")
BOX_STATUS = "advisory_not_executable"

#: Explicit advisory sanity bounds.  They are deliberately generous for
#: engineering models while rejecting extreme finite/NaN/Inf values that would
#: overflow, underflow, produce absurd boxes or huge meshes.  Out-of-bounds
#: inputs are rejected with structured questions/withheld entries (never by
#: swallowing arbitrary exceptions).
D_MIN_M = 1e-6
D_MAX_M = 1e4
L_MIN_M = 1e-6
L_MAX_M = 1e7
INPUT_COORD_LIMIT_M = 1e7          # |x|, |origin_m|, body_span/segment/wing coordinate bounds
INPUT_EXTENT_LIMIT_M = 1e6         # input feature span / tip-radius / user-box length upper bound
MIN_EXTENT_M = 1e-9                # smallest allowed box half extent / length
BOX_EXTENT_LIMIT_M = 1e7           # derived advisory box length upper bound
BOX_CENTER_LIMIT_M = 1e8           # derived advisory box centre coordinate upper bound
MIN_TARGET_CELL_M = 1e-9           # target cell size bound (h^3 stays representable)
MAX_TARGET_CELL_M = 1e5
MAX_CELLS_ORDER_PER_BOX = 1e12     # reject absurd uniform-fill box estimates
MAX_BOXES_CAP = 200                # upper bound accepted for budget.max_boxes
MAX_MIDBODY_CHUNKS = 500           # bound axial-partition / optional mid-body box chunking
MAX_WING_LOBES = 64                 # bound lobe-angle list processing
MAX_AXIAL_CHUNKS_TOTAL = 1000      # bound total axial_partition chunk entries
MAX_FEATURE_ENTRIES = 1000         # bound raw segments/wing_groups entries processed

#: Recipe constants for the coarse, generic A0 D-scaled suggestions.  Every
#: value is an initial candidate only; none has been solver-validated.
DEFAULT_OPTIONS: Dict[str, Any] = {
    # slenderness / axial partition
    "slenderness_threshold": 8.0,
    "midbody_chunk_max_D": 4.0,
    "include_midbody_boxes": False,
    # wing boxes
    "wing_box_mode": "group",            # "group" | "lobes"
    "wing_lead_margin_D": 0.25,
    "wing_trail_margin_D": 0.50,
    "wing_lateral_margin_D": 0.25,
    "wing_cell_divisor": 30.0,
    "wing_lobe_cell_divisor": 27.0,
    "lobe_outer_radial_fraction": 0.65,
    "lobe_half_angle_deg": 22.5,
    "lobe_margin_D": 0.15,
    # nose / tail feature boxes
    "nose_window_D": 3.0,
    "nose_half_extent_D": 1.0,
    "nose_cell_divisor": 30.0,
    "tail_cone_lead_margin_D": 0.10,
    "tail_cone_half_extent_D": 0.75,
    "tail_cone_cell_divisor": 30.0,
    "tail_base_half_length_D": 0.25,
    "tail_base_half_extent_D": 0.65,
    "tail_base_cell_divisor": 24.0,
    # optional mid-body bands
    "midbody_half_extent_D": 1.0,
    "midbody_cell_divisor": 20.0,
    # wake strip (advisory; requires an explicit/known flow direction)
    "allow_wake": True,
    "wake_length_D": 4.0,
    "wake_start_gap_D": 0.06,
    "wake_half_extent_D": 1.0,
    "wake_cell_divisor": 20.0,
    "wake_include_wing_envelope": False,
    "flow_axis_warn_angle_deg": 15.0,
    # base box switch
    "allow_base": True,
    "allow_tail_cone": True,
    # conflict / budget-degrade behaviour
    "axis_conflict_angle_deg": 10.0,
    "max_cell_over_D": 0.125,            # coarsening will not go coarser than D/8
}

DEFAULT_BUDGET: Dict[str, Any] = {
    "max_boxes": 6,
    "max_cells_estimate": None,
    "warn_cells_estimate": 1_500_000.0,
    "d_tolerance_rel": 0.25,
    "d_range_m": None,
}

_ALLOWED_USER_KEYS = frozenset({
    "D_m", "d_ref_m", "axis", "flow", "flow_direction", "flow_axis", "boxes",
    "declared_source", "note",
})
_ALLOWED_BUDGET_KEYS = frozenset(DEFAULT_BUDGET.keys())
#: Closed interval [lo, hi] for every numeric recipe option.  Values outside
#: this table are rejected with Q_OPTIONS_INVALID.
_OPTION_BOUNDS: Dict[str, Tuple[float, float]] = {
    "slenderness_threshold": (0.5, 100.0),
    "midbody_chunk_max_D": (0.5, 20.0),
    "wing_lead_margin_D": (0.0, 5.0),
    "wing_trail_margin_D": (0.0, 5.0),
    "wing_lateral_margin_D": (0.0, 5.0),
    "wing_cell_divisor": (1.0, 1000.0),
    "wing_lobe_cell_divisor": (1.0, 1000.0),
    "lobe_outer_radial_fraction": (0.01, 0.99),
    "lobe_half_angle_deg": (0.5, 90.0),
    "lobe_margin_D": (0.0, 5.0),
    "nose_window_D": (0.25, 10.0),
    "nose_half_extent_D": (0.25, 10.0),
    "nose_cell_divisor": (1.0, 1000.0),
    "tail_cone_lead_margin_D": (0.0, 5.0),
    "tail_cone_half_extent_D": (0.1, 10.0),
    "tail_cone_cell_divisor": (1.0, 1000.0),
    "tail_base_half_length_D": (0.05, 5.0),
    "tail_base_half_extent_D": (0.1, 10.0),
    "tail_base_cell_divisor": (1.0, 1000.0),
    "midbody_half_extent_D": (0.25, 10.0),
    "midbody_cell_divisor": (1.0, 1000.0),
    "wake_length_D": (0.25, 20.0),
    "wake_start_gap_D": (0.0, 10.0),
    "wake_half_extent_D": (0.25, 10.0),
    "wake_cell_divisor": (1.0, 1000.0),
    "flow_axis_warn_angle_deg": (0.0, 90.0),
    "axis_conflict_angle_deg": (0.0, 180.0),
    "max_cell_over_D": (0.01, 1.0),
}
_BODY_KIND_ALIASES: Dict[str, str] = {
    "nose": "nose", "forebody": "nose", "nose_front": "nose",
    "mid_body": "mid_body", "midbody": "mid_body", "cylinder": "mid_body",
    "body": "mid_body", "mid": "mid_body", "section": "mid_body",
    "tail_cone": "tail_cone", "tailcone": "tail_cone", "tail": "tail_cone",
    "boattail": "tail_cone", "boat_tail": "tail_cone",
    "tail_base": "tail_base", "base": "tail_base", "base_rim": "tail_base",
    "tail_end": "tail_base",
}
_WING_KIND_ALIASES: Dict[str, str] = {
    "main_wing": "main_wing", "wing_main": "main_wing", "main": "main_wing",
    "canard": "canard", "wing_canard": "canard", "canard_front": "canard",
    "canard_main": "canard", "head_wing": "canard", "forewing": "canard",
    "front_wing": "canard",
    "tail_wing": "tail_wing", "wing_tail": "tail_wing", "tail": "tail_wing",
    "tandem_wing": "tandem_wing", "tandem": "tandem_wing",
    "wing_group": "wing_group", "wing": "wing_group",
}
_SUPPORTED_WING_KINDS = frozenset({
    "main_wing", "canard", "tail_wing", "tandem_wing", "wing_group",
})
_FEATURE_SOURCE_MAP = {
    "user_declared": "user_declared",
    "template": "template",
    "auto": "geometry_semantics",
    "auto_inferred": "geometry_semantics",
    "geometry_semantics": "geometry_semantics",
}


# ---------------------------------------------------------------------------
# Small validation / JSON-safety helpers
# ---------------------------------------------------------------------------

class _InputError(ValueError):
    """Internal validation failure carrying a stable question code."""

    def __init__(self, message: str, *, code: str = "Q_INVALID_INPUT"):
        super().__init__(message)
        self.code = code


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _real(value: Any) -> Optional[float]:
    """Return a finite float for real non-bool numbers, else None."""
    if _is_bool(value) or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _finite(value: Any, label: str, *, code: str = "Q_INVALID_INPUT") -> float:
    out = _real(value)
    if out is None:
        raise _InputError(f"{label} must be a finite real number, got {_label_of(value)}", code=code)
    return out


def _positive(value: Any, label: str, *, code: str = "Q_INVALID_INPUT") -> float:
    out = _finite(value, label, code=code)
    if out <= 0.0:
        raise _InputError(f"{label} must be > 0, got {out!r}", code=code)
    return out


def _nonneg(value: Any, label: str, *, code: str = "Q_INVALID_INPUT") -> float:
    out = _finite(value, label, code=code)
    if out < 0.0:
        raise _InputError(f"{label} must be >= 0, got {out!r}", code=code)
    return out


def _label_of(value: Any, limit: int = 80) -> str:
    try:
        text = repr(value)
    except Exception:  # pragma: no cover - defensive
        text = f"<{type(value).__name__}>"
    if len(text) > limit:
        text = text[:limit] + "..."
    return text


def _vec3(value: Any, label: str, *, code: str = "Q_INVALID_INPUT") -> List[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise _InputError(f"{label} must be a sequence of 3 finite numbers", code=code)
    if len(value) != 3:
        raise _InputError(f"{label} must have exactly 3 components, got {len(value)}", code=code)
    vals = [_finite(v, f"{label}[{i}]", code=code) for i, v in enumerate(value)]
    return [float(v) for v in vals]


def _parse_direction(value: Any, label: str, *, code: str = "Q_INVALID_INPUT") -> List[float]:
    if isinstance(value, str):
        key = value.strip().lower()
        tokens = {
            "x": [1.0, 0.0, 0.0], "+x": [1.0, 0.0, 0.0], "-x": [-1.0, 0.0, 0.0],
            "y": [0.0, 1.0, 0.0], "+y": [0.0, 1.0, 0.0], "-y": [0.0, -1.0, 0.0],
            "z": [0.0, 0.0, 1.0], "+z": [0.0, 0.0, 1.0], "-z": [0.0, 0.0, -1.0],
        }
        if key in tokens:
            return tokens[key]
        if "," in key:
            parts = key.split(",")
            if len(parts) != 3:
                raise _InputError(f"{label} must be 'x|y|z|-x|-y|-z' or 'vx,vy,vz'", code=code)
            try:
                vals = [float(p.strip()) for p in parts]
            except ValueError as exc:
                raise _InputError(f"{label} has non-numeric component: {exc}", code=code) from exc
            return _normalize(vals, label, code=code)
        raise _InputError(f"unsupported direction token {value!r} for {label}", code=code)
    vec = _vec3(value, label, code=code)
    return _normalize(vec, label, code=code)


def _normalize(v: Sequence[float], label: str, *, code: str = "Q_INVALID_INPUT") -> List[float]:
    vals = [_finite(x, label, code=code) for x in v]
    n = math.sqrt(sum(x * x for x in vals))
    if not math.isfinite(n) or n <= 0.0:
        raise _InputError(f"{label} must be a non-zero finite vector", code=code)
    return [float(x / n) for x in vals]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


def _cross(a: Sequence[float], b: Sequence[float]) -> List[float]:
    return [
        float(a[1] * b[2] - a[2] * b[1]),
        float(a[2] * b[0] - a[0] * b[2]),
        float(a[0] * b[1] - a[1] * b[0]),
    ]


def _norm(a: Sequence[float]) -> float:
    return float(math.sqrt(_dot(a, a)))


def _basis(u: Sequence[float]) -> Tuple[List[float], List[float]]:
    """Deterministic transverse basis matching geometry_semantics._basis."""
    ref = [0.0, 0.0, 1.0] if abs(float(u[2])) < 0.9 else [0.0, 1.0, 0.0]
    e1 = _normalize(_cross(u, ref), "basis e1")
    e2 = _normalize(_cross(u, e1), "basis e2")
    return e1, e2


def _point(origin: Sequence[float], u: Sequence[float], e1: Sequence[float],
           e2: Sequence[float], axial: float, c1: float, c2: float) -> List[float]:
    return [float(origin[i] + axial * u[i] + c1 * e1[i] + c2 * e2[i]) for i in range(3)]


def _json_safe(value: Any) -> Any:
    """Convert to plain JSON-serialisable structures without mutating inputs."""
    if value is None or isinstance(value, str):
        return value
    if _is_bool(value):
        return bool(value)
    if isinstance(value, numbers.Integral):
        try:
            iv = int(value)
        except (TypeError, ValueError, OverflowError):
            return _label_of(value)
        # avoid pathological huge integers breaking JSON/str conversion limits
        return iv if iv.bit_length() <= 53 else _label_of(iv)
    if isinstance(value, numbers.Real):
        out = _real(value)
        return out if out is not None else None
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    return _label_of(value)


def _confidence(value: Any) -> str:
    if isinstance(value, str) and value.strip().lower() in CONFIDENCE_LEVELS:
        return value.strip().lower()
    return "unknown"


def _feature_source(value: Any, default: str = "geometry_semantics") -> str:
    if isinstance(value, str):
        key = value.strip().lower()
        if key in _FEATURE_SOURCE_MAP:
            return _FEATURE_SOURCE_MAP[key]
    return default


def _slug(text: str, limit: int = 44) -> str:
    out = []
    prev_us = False
    for ch in str(text).lower():
        if ch.isalnum():
            out.append(ch)
            prev_us = False
        elif not prev_us:
            out.append("_")
            prev_us = True
    slug = "".join(out).strip("_") or "box"
    return slug[:limit]


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------------------
# Input validation: budget / options / semantics shape
# ---------------------------------------------------------------------------

def _normalize_budget(budget: Any, warnings: List[str]) -> Tuple[Dict[str, Any], List[str]]:
    errs: List[str] = []
    out = dict(DEFAULT_BUDGET)
    ignored: List[str] = []
    if budget is None:
        return out, errs
    if not isinstance(budget, Mapping):
        raise _InputError("budget must be a mapping/JSON object or None", code="Q_BUDGET_INVALID")
    unknown = sorted(str(k) for k in budget.keys() if k not in _ALLOWED_BUDGET_KEYS)
    if unknown:
        ignored = unknown
        warnings.append(
            "budget keys ignored (unsupported): " + ", ".join(unknown)
        )
    if "max_boxes" in budget:
        v = budget["max_boxes"]
        if (_is_bool(v) or not isinstance(v, numbers.Integral)
                or int(v) < 0 or int(v) > MAX_BOXES_CAP):
            errs.append(f"budget.max_boxes must be an integer in [0, {MAX_BOXES_CAP}], got {_label_of(v)}")
        else:
            out["max_boxes"] = int(v)
    if "max_cells_estimate" in budget:
        v = budget["max_cells_estimate"]
        if v is None:
            out["max_cells_estimate"] = None
        else:
            try:
                out["max_cells_estimate"] = _positive(v, "budget.max_cells_estimate", code="Q_BUDGET_INVALID")
            except _InputError as exc:
                errs.append(str(exc))
    if "warn_cells_estimate" in budget:
        v = budget["warn_cells_estimate"]
        if v is None:
            out["warn_cells_estimate"] = None
        else:
            try:
                out["warn_cells_estimate"] = _positive(v, "budget.warn_cells_estimate", code="Q_BUDGET_INVALID")
            except _InputError as exc:
                errs.append(str(exc))
    if "d_tolerance_rel" in budget:
        try:
            out["d_tolerance_rel"] = _nonneg(budget["d_tolerance_rel"], "budget.d_tolerance_rel",
                                             code="Q_BUDGET_INVALID")
        except _InputError as exc:
            errs.append(str(exc))
    if "d_range_m" in budget:
        v = budget["d_range_m"]
        if v is None:
            out["d_range_m"] = None
        else:
            try:
                if isinstance(v, (str, bytes)) or not isinstance(v, Sequence) or len(v) != 2:
                    raise _InputError("budget.d_range_m must be [lo, hi] in metres")
                lo = _positive(v[0], "budget.d_range_m[0]", code="Q_BUDGET_INVALID")
                hi = _positive(v[1], "budget.d_range_m[1]", code="Q_BUDGET_INVALID")
                if hi < lo:
                    raise _InputError("budget.d_range_m must satisfy lo <= hi")
                out["d_range_m"] = [lo, hi]
            except _InputError as exc:
                errs.append(str(exc))
    if errs:
        raise _InputError("; ".join(errs), code="Q_BUDGET_INVALID")
    return out, ignored


def _normalize_options(options: Any, warnings: List[str]) -> Dict[str, Any]:
    out = dict(DEFAULT_OPTIONS)
    if options is None:
        return out
    if not isinstance(options, Mapping):
        raise _InputError("options must be a mapping/JSON object or None", code="Q_OPTIONS_INVALID")
    unknown = sorted(str(k) for k in options.keys() if k not in DEFAULT_OPTIONS)
    if unknown:
        warnings.append("options keys ignored (unsupported): " + ", ".join(unknown))
    errs: List[str] = []
    for key in sorted(DEFAULT_OPTIONS.keys()):
        if key not in options:
            continue
        raw = options[key]
        default = DEFAULT_OPTIONS[key]
        try:
            if _is_bool(default):
                if not _is_bool(raw):
                    raise _InputError(f"options.{key} must be a bool")
                out[key] = bool(raw)
            elif isinstance(default, str):
                if not isinstance(raw, str) or not raw.strip():
                    raise _InputError(f"options.{key} must be a non-empty string")
                val = raw.strip().lower()
                if key == "wing_box_mode" and val not in ("group", "lobes"):
                    raise _InputError("options.wing_box_mode must be 'group' or 'lobes'")
                out[key] = val
            else:
                bounds = _OPTION_BOUNDS.get(key)
                if bounds is None:  # defensive: every numeric option must be bounded
                    raise _InputError(f"options.{key} has no configured bounds")
                lo, hi = bounds
                if lo > 0.0:
                    val = _positive(raw, f"options.{key}", code="Q_OPTIONS_INVALID")
                else:
                    val = _nonneg(raw, f"options.{key}", code="Q_OPTIONS_INVALID")
                if not (lo <= val <= hi):
                    raise _InputError(
                        f"options.{key}={val!r} is outside the supported range [{lo:g}, {hi:g}]",
                        code="Q_OPTIONS_INVALID")
                out[key] = float(val)
        except _InputError as exc:
            errs.append(str(exc))
    if errs:
        raise _InputError("; ".join(errs), code="Q_OPTIONS_INVALID")
    return out


def _extract_semantics(geometry_semantics: Any) -> Mapping[str, Any]:
    if not isinstance(geometry_semantics, Mapping):
        raise _InputError(
            "geometry_semantics must be a mapping (full analyze_geometry result or the "
            "geometry_semantics object)", code="Q_GEOMETRY_SEMANTICS_INVALID")
    if "geometry_semantics" in geometry_semantics:
        geo = geometry_semantics["geometry_semantics"]
        if not isinstance(geo, Mapping):
            raise _InputError(
                "geometry_semantics['geometry_semantics'] must be a mapping",
                code="Q_GEOMETRY_SEMANTICS_INVALID")
        return geo
    if any(k in geometry_semantics for k in (
            "D_m", "segments", "wing_groups", "axis", "coordinate_system",
            "layout_family", "body_span_m", "D_confidence")):
        return geometry_semantics
    raise _InputError(
        "input does not look like a geometry_semantics result (missing D_m/axis/segments/...)",
        code="Q_GEOMETRY_SEMANTICS_INVALID")


def _resolve_basis_from_geometry(u: Sequence[float], geo: Mapping[str, Any]) -> Tuple[List[float], List[float]]:
    cs = geo.get("coordinate_system")
    if isinstance(cs, Mapping):
        tb = cs.get("transverse_basis")
        if isinstance(tb, Mapping):
            try:
                e1 = _vec3(tb.get("e1"), "transverse_basis.e1")
                e2 = _vec3(tb.get("e2"), "transverse_basis.e2")
                if (abs(_dot(e1, u)) < 1e-5 and abs(_dot(e2, u)) < 1e-5
                        and abs(_dot(e1, e2)) < 1e-5
                        and abs(_norm(e1) - 1.0) < 1e-4
                        and abs(_norm(e2) - 1.0) < 1e-4):
                    # normalise tiny float drift
                    e1n = _normalize(e1, "e1")
                    e2n = _normalize(e2, "e2")
                    # keep orientation consistent with our deterministic basis
                    if _dot(_cross(u, e1n), e2n) > 0.99:
                        return e1n, e2n
            except _InputError:
                pass
    return _basis(u)


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------

def build_refinement_advice(
    geometry_semantics: Mapping[str, Any],
    *,
    user_declared: Optional[Mapping[str, Any]] = None,
    d_ref_m: Optional[float] = None,
    flow: Any = None,
    budget: Optional[Mapping[str, Any]] = None,
    options: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Return deterministic, advisory-only A0 local-refinement suggestions.

    See the module docstring for input/output schemas.  The function never
    mutates its inputs, never writes files, and never invokes a mesher/solver.
    """
    questions: List[Dict[str, Any]] = []
    warnings: List[str] = []
    withheld: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    needs_input: List[str] = []

    def add_question(code: str, severity: str, message: str, *,
                     fields: Optional[Iterable[str]] = None,
                     choices: Optional[List[str]] = None) -> None:
        fields_list = list(fields or [])
        for key in fields_list:
            if key not in needs_input:
                needs_input.append(key)
        for q in questions:
            if q["code"] == code and q["message"] == message:
                return
        item: Dict[str, Any] = {
            "code": code,
            "severity": severity,
            "message": message,
            "needs_input": fields_list,
        }
        if choices:
            item["options"] = list(choices)
        questions.append(item)

    def add_warning(text: str) -> None:
        if text not in warnings:
            warnings.append(text)

    fatal = False
    geo: Mapping[str, Any] = {}

    # ---- validate budget / options (fatal on invalid values) ----------------
    norm_budget = dict(DEFAULT_BUDGET)
    try:
        norm_budget, _ = _normalize_budget(budget, warnings)
    except _InputError as exc:
        fatal = True
        add_question("Q_BUDGET_INVALID", "block", str(exc), fields=["budget"])
    norm_options = dict(DEFAULT_OPTIONS)
    try:
        norm_options = _normalize_options(options, warnings)
    except _InputError as exc:
        fatal = True
        add_question("Q_OPTIONS_INVALID", "block", str(exc), fields=["options"])

    # ---- validate user_declared container -----------------------------------
    user: Dict[str, Any] = {}
    user_container_invalid = False
    if user_declared is not None:
        if not isinstance(user_declared, Mapping):
            fatal = True
            user_container_invalid = True
            add_question("Q_USER_DECLARED_INVALID", "block",
                         "user_declared must be a mapping/JSON object or None; rejected",
                         fields=["user_declared"])
        else:
            user = dict(user_declared)
            unknown_user = sorted(str(k) for k in user.keys() if k not in _ALLOWED_USER_KEYS)
            if unknown_user:
                add_warning("user_declared keys ignored (unsupported): " + ", ".join(unknown_user))

    # ---- validate geometry_semantics shape ----------------------------------
    upstream: Dict[str, Any] = {
        "geometry_semantics_supplied": geometry_semantics is not None,
        "geometry_semantics_schema_version": None,
        "questions": [], "warnings": [],
        "low_confidence": None, "needs_confirmation": None, "unsupported": None,
        "layout_family": None, "layout_family_source": None,
        "layout_confidence": None,
    }
    if not fatal:
        try:
            geo = _extract_semantics(geometry_semantics)
        except _InputError as exc:
            fatal = True
            add_question(exc.code, "block", str(exc), fields=["geometry_semantics"])

    geo_blocked = False
    if not fatal:
        upstream.update({
            "geometry_semantics_supplied": True,
            "geometry_semantics_schema_version": geo.get("schema_version"),
            "questions": _json_safe(geo.get("questions")) if isinstance(geo.get("questions"), list) else [],
            "warnings": _json_safe(geo.get("warnings")) if isinstance(geo.get("warnings"), list) else [],
            "low_confidence": bool(geo.get("low_confidence")) if isinstance(geo.get("low_confidence"), bool) else None,
            "needs_confirmation": bool(geo.get("needs_confirmation")) if isinstance(geo.get("needs_confirmation"), bool) else None,
            "unsupported": bool(geo.get("unsupported")) if isinstance(geo.get("unsupported"), bool) else None,
            "layout_family": _json_safe(geo.get("layout_family")),
            "layout_family_source": _json_safe(geo.get("layout_family_source")),
            "layout_confidence": _confidence(geo.get("layout_confidence")) if "layout_confidence" in geo else None,
        })
        if geo.get("unsupported") is True:
            geo_blocked = True
            add_question("Q_GEOMETRY_UNSUPPORTED", "block",
                         "geometry_semantics marks this geometry as unsupported; automatic D-scaled boxes are withheld",
                         fields=["user_declared.boxes"])
        if geo.get("needs_confirmation") is True or geo.get("low_confidence") is True:
            geo_blocked = True
            detail = ""
            up_q = upstream["questions"]
            if up_q:
                first = str(up_q[0])
                detail = f" (upstream first question: {first[:180]})"
            add_question("Q_GEOMETRY_NEEDS_CONFIRMATION", "block",
                         "geometry_semantics has low_confidence/needs_confirmation; automatic D-scaled boxes "
                         "are withheld until the user confirms or supplies explicit declarations/boxes" + detail,
                         fields=["user_declared.boxes"])

    # ---- resolve D ----------------------------------------------------------
    d_geo: Optional[float] = None
    d_geo_conf = "unknown"
    d_geo_evidence: Any = {}
    d_geo_problem: Optional[str] = None
    d_geo_sanity_rejected = False
    if not fatal:
        raw_d_geo = geo.get("D_m")
        if raw_d_geo is not None:
            try:
                d_geo_val = _positive(raw_d_geo, "geometry_semantics.D_m", code="Q_D_INVALID")
                if not (D_MIN_M <= d_geo_val <= D_MAX_M):
                    d_geo = None
                    d_geo_sanity_rejected = True
                    d_geo_problem = (
                        f"geometry_semantics.D_m={d_geo_val!r} m is outside the supported advisory "
                        f"range [{D_MIN_M:g}, {D_MAX_M:g}] m")
                else:
                    d_geo = d_geo_val
            except _InputError:
                d_geo = None
                d_geo_problem = "geometry_semantics.D_m is not a positive finite number"
        else:
            d_geo_problem = "geometry_semantics.D_m is missing"
        d_geo_conf = _confidence(geo.get("D_confidence"))
        d_geo_evidence = _json_safe(geo.get("D_evidence")) if geo.get("D_evidence") is not None else {}
    else:
        d_geo_problem = "geometry_semantics unavailable"

    d_user_vals: List[Tuple[str, float]] = []
    d_user_invalid = False
    d_user_out_of_range = False
    if d_ref_m is not None:
        try:
            dv = _positive(d_ref_m, "d_ref_m", code="Q_D_INVALID")
            if not (D_MIN_M <= dv <= D_MAX_M):
                d_user_invalid = True
                d_user_out_of_range = True
                add_question("Q_D_OUT_OF_RANGE", "block",
                             f"d_ref_m={dv!r} m is outside the supported advisory range "
                             f"[{D_MIN_M:g}, {D_MAX_M:g}] m; rejected", fields=["D_m"])
            else:
                d_user_vals.append(("d_ref_m", dv))
        except _InputError as exc:
            d_user_invalid = True
            add_question("Q_D_INVALID", "block", str(exc), fields=["D_m"])
    if user:
        for key in ("D_m", "d_ref_m"):
            if user.get(key) is not None:
                try:
                    dv = _positive(user[key], f"user_declared.{key}", code="Q_D_INVALID")
                    if not (D_MIN_M <= dv <= D_MAX_M):
                        d_user_invalid = True
                        d_user_out_of_range = True
                        add_question("Q_D_OUT_OF_RANGE", "block",
                                     f"user_declared.{key}={dv!r} m is outside the supported advisory range "
                                     f"[{D_MIN_M:g}, {D_MAX_M:g}] m; rejected", fields=["D_m"])
                    else:
                        d_user_vals.append((f"user_declared.{key}", dv))
                except _InputError as exc:
                    d_user_invalid = True
                    add_question("Q_D_INVALID", "block", str(exc), fields=["D_m"])

    d_user: Optional[float] = None
    d_user_field: Optional[str] = None
    d_user_conflict = False
    if d_user_vals:
        first_val = d_user_vals[0][1]
        conflict_d = False
        for name, val in d_user_vals[1:]:
            if abs(val - first_val) > 1e-6 * max(1.0, abs(first_val)):
                conflict_d = True
                d_user_conflict = True
                add_question("Q_D_CONFLICT", "block",
                             f"conflicting user D declarations: {d_user_vals[0][0]}={first_val!r} m vs "
                             f"{name}={val!r} m; D is withheld", fields=["D_m"])
                conflicts.append({"kind": "user_D_conflict", "values": _json_safe(d_user_vals)})
                break
        if not conflict_d:
            d_user, d_user_field = first_val, d_user_vals[0][0]

    D: Optional[float] = None
    D_source: Optional[str] = None
    D_conf: str = "unknown"
    D_evidence: Dict[str, Any] = {}
    D_usable: Optional[float] = None
    D_out_of_range = False
    d_conflict_record: Optional[Dict[str, Any]] = None
    auto_d_block_code: Optional[str] = None

    if not fatal:
        if d_user is not None:
            D, D_source, D_conf = d_user, "user_declared", "high"
            D_evidence = {
                "declared": True,
                "source_field": d_user_field,
                "value_m": d_user,
                "auto_geometry_D_m": d_geo,
                "auto_D_confidence": d_geo_conf if d_geo is not None else None,
            }
            if d_geo is not None and d_geo_conf != "low":
                rel = abs(d_user - d_geo) / max(abs(d_geo), 1e-30)
                if rel > norm_budget["d_tolerance_rel"]:
                    msg = (f"user-declared D={d_user:.9g} m differs from geometry_semantics D={d_geo:.9g} m "
                           f"by {rel:.1%} (> tolerance {norm_budget['d_tolerance_rel']:.1%}); user value is kept "
                           f"as an unconfirmed advisory override")
                    add_question("Q_D_CONFLICT", "warning", msg, fields=["D_m"])
                    add_warning(msg)
                    d_conflict_record = {
                        "kind": "user_D_vs_geometry_D",
                        "user_D_m": d_user, "geometry_D_m": d_geo,
                        "relative_difference": float(rel),
                        "tolerance_rel": float(norm_budget["d_tolerance_rel"]),
                        "resolution": "user_declared kept as advisory; not confirmed",
                    }
                    conflicts.append(d_conflict_record)
            elif d_geo is not None and d_geo_conf == "low":
                w = (f"user-declared D={d_user:.9g} m overrides low-confidence geometry_semantics "
                     f"D={d_geo:.9g} m; declaration kept as advisory, not confirmed")
                add_warning(w)
            elif d_geo_sanity_rejected:
                w = ("geometry_semantics D is outside the supported advisory range and was ignored; "
                     "user-declared D is used as an unconfirmed advisory override")
                add_question("Q_D_OUT_OF_RANGE", "warning", w, fields=["D_m"])
                add_warning(w)
            if d_geo is None:
                add_warning("user-declared D used while geometry_semantics D is missing/invalid")
        elif d_geo is not None and d_geo_conf != "low" and not d_user_invalid and not d_user_conflict:
            D, D_source, D_conf = d_geo, "geometry_semantics", d_geo_conf
            D_evidence = dict(d_geo_evidence) if isinstance(d_geo_evidence, dict) else {"value": d_geo_evidence}
            if isinstance(D_evidence, dict):
                D_evidence.setdefault("value_m", d_geo)
            if d_geo_conf == "unknown":
                add_warning("geometry_semantics D_confidence is missing/unknown; D-dependent boxes carry unknown confidence")
        else:
            if d_user_conflict:
                auto_d_block_code = "Q_D_CONFLICT"
            elif d_geo_sanity_rejected:
                auto_d_block_code = "Q_D_OUT_OF_RANGE"
            elif d_user_out_of_range:
                auto_d_block_code = "Q_D_OUT_OF_RANGE"
            else:
                auto_d_block_code = "Q_D_LOW_CONFIDENCE" if (d_geo is not None and d_geo_conf == "low") else "Q_D_MISSING"
            if d_user_conflict:
                pass  # conflicting user D declarations already raised Q_D_CONFLICT (block)
            elif d_geo_sanity_rejected and not d_user_invalid:
                add_question("Q_D_OUT_OF_RANGE", "block",
                             f"{d_geo_problem}; automatic D-scaled boxes are withheld", fields=["D_m"])
            elif auto_d_block_code == "Q_D_LOW_CONFIDENCE":
                add_question("Q_D_LOW_CONFIDENCE", "block",
                             "geometry_semantics D has low confidence and no user D override was supplied; "
                             "automatic D-scaled boxes are withheld", fields=["D_m"])
            elif not d_user_invalid and d_geo is None:
                detail = f" ({d_geo_problem})" if d_geo_problem else ""
                add_question("Q_D_MISSING", "block",
                             "no reference diameter D was supplied by user_declared/d_ref_m and geometry_semantics "
                             "has no valid D_m; automatic D-scaled boxes are withheld" + detail,
                             fields=["D_m"])
        if D is not None:
            dr = norm_budget.get("d_range_m")
            if dr is not None and not (dr[0] <= D <= dr[1]):
                D_out_of_range = True
                auto_d_block_code = "Q_D_OUT_OF_RANGE"
                add_question("Q_D_OUT_OF_RANGE", "block",
                             f"D={D:.9g} m lies outside budget.d_range_m={dr}; automatic D-scaled boxes are withheld",
                             fields=["D_m"])
            else:
                D_usable = D

    # ---- resolve axis -------------------------------------------------------
    axis: Optional[Dict[str, Any]] = None
    axis_problem_code: Optional[str] = None
    axis_error_message: Optional[str] = None
    geo_axis_read: Optional[Dict[str, Any]] = None
    if not fatal:
        # geometry axis
        try:
            axis_obj = geo.get("axis") if isinstance(geo.get("axis"), Mapping) else None
            cs = geo.get("coordinate_system") if isinstance(geo.get("coordinate_system"), Mapping) else {}
            raw_dir = axis_obj.get("direction") if axis_obj is not None else cs.get("axis_direction")
            raw_org = axis_obj.get("origin_m") if axis_obj is not None else cs.get("axis_origin_m")
            if raw_dir is not None and raw_org is not None:
                gdir = _parse_direction(raw_dir, "geometry_semantics.axis.direction", code="Q_AXIS_INVALID")
                gorg = _vec3(raw_org, "geometry_semantics.axis.origin_m", code="Q_AXIS_INVALID")
                if any(abs(v) > INPUT_COORD_LIMIT_M for v in gorg):
                    raise _InputError(
                        f"geometry_semantics.axis.origin_m lies outside the supported coordinate range "
                        f"+/-{INPUT_COORD_LIMIT_M:g} m", code="Q_AXIS_INVALID")
                gconf_src = axis_obj.get("confidence") if axis_obj is not None else cs.get("axis_confidence")
                gsrc = (axis_obj.get("source") if axis_obj is not None else cs.get("axis_source")) or "geometry_semantics"
                gev = axis_obj.get("evidence") if axis_obj is not None else cs.get("axis_evidence")
                geo_axis_read = {
                    "origin_m": [float(x) for x in gorg],
                    "direction": [float(x) for x in gdir],
                    "source": str(gsrc),
                    "confidence": _confidence(gconf_src),
                    "evidence": _json_safe(gev) if gev is not None else {},
                }
            elif raw_dir is not None or raw_org is not None:
                geo_axis_read = None
                if axis_problem_code is None:
                    axis_problem_code = "Q_AXIS_INVALID"
                    axis_error_message = "geometry_semantics axis is missing origin_m or direction"
        except _InputError as exc:
            geo_axis_read = None
            axis_problem_code = exc.code
            axis_error_message = str(exc)

        # user axis override
        user_axis: Optional[Dict[str, Any]] = None
        user_axis_error: Optional[str] = None
        if user.get("axis") is not None:
            try:
                ua = user["axis"]
                if not isinstance(ua, Mapping):
                    raise _InputError("user_declared.axis must be a mapping with origin_m/direction",
                                      code="Q_AXIS_INVALID")
                raw_ud = ua.get("direction", ua.get("vector"))
                raw_uo = ua.get("origin_m", ua.get("origin"))
                if raw_ud is None:
                    raise _InputError("user_declared.axis.direction is required", code="Q_AXIS_INVALID")
                udir = _parse_direction(raw_ud, "user_declared.axis.direction", code="Q_AXIS_INVALID")
                if raw_uo is not None:
                    uorg = _vec3(raw_uo, "user_declared.axis.origin_m", code="Q_AXIS_INVALID")
                    if any(abs(v) > INPUT_COORD_LIMIT_M for v in uorg):
                        raise _InputError(
                            f"user_declared.axis.origin_m lies outside the supported coordinate range "
                            f"+/-{INPUT_COORD_LIMIT_M:g} m", code="Q_AXIS_INVALID")
                    origin_from_geometry = False
                elif geo_axis_read is not None:
                    uorg = list(geo_axis_read["origin_m"])
                    origin_from_geometry = True
                    add_warning("user_declared.axis given without origin_m; geometry_semantics axis origin reused")
                else:
                    raise _InputError("user_declared.axis.origin_m is required when geometry_semantics has no axis origin",
                                      code="Q_AXIS_INVALID")
                user_axis = {
                    "origin_m": [float(x) for x in uorg],
                    "direction": [float(x) for x in udir],
                    "source": "user_declared",
                    "confidence": "high",
                    "evidence": {
                        "declared": True,
                        "origin_from_geometry": bool(origin_from_geometry),
                        "geometry_axis_direction": geo_axis_read["direction"] if geo_axis_read else None,
                        "geometry_axis_confidence": geo_axis_read["confidence"] if geo_axis_read else None,
                    },
                }
            except _InputError as exc:
                user_axis_error = str(exc)
                user_axis = None
                add_question(exc.code, "block", str(exc), fields=["axis"])
        if user_axis is not None:
            axis = user_axis
            if geo_axis_read is not None and geo_axis_read["confidence"] != "low":
                cosang = max(-1.0, min(1.0, _dot(axis["direction"], geo_axis_read["direction"])))
                ang = math.degrees(math.acos(cosang))
                if ang > norm_options["axis_conflict_angle_deg"]:
                    msg = (f"user-declared axis differs from geometry_semantics axis by {ang:.2f} deg "
                           f"(> {norm_options['axis_conflict_angle_deg']:.2f} deg); user axis is kept "
                           f"as an unconfirmed advisory override")
                    add_question("Q_AXIS_CONFLICT", "warning", msg, fields=["axis"])
                    add_warning(msg)
                    conflicts.append({
                        "kind": "user_axis_vs_geometry_axis",
                        "angle_deg": float(ang), "threshold_deg": float(norm_options["axis_conflict_angle_deg"]),
                        "user_direction": list(axis["direction"]),
                        "geometry_direction": list(geo_axis_read["direction"]),
                        "resolution": "user_declared kept as advisory; not confirmed",
                    })
                elif geo_axis_read is not None:
                    axis["evidence"]["geometry_axis_direction"] = geo_axis_read["direction"]
                    axis["evidence"]["geometry_axis_confidence"] = geo_axis_read["confidence"]
            elif geo_axis_read is not None and geo_axis_read["confidence"] == "low":
                add_warning("user-declared axis overrides low-confidence geometry_semantics axis; kept as advisory")
        elif user_axis_error is not None or (user.get("axis") is not None and user_axis is None):
            axis = None
            axis_problem_code = "Q_AXIS_INVALID"
            axis_error_message = user_axis_error or "invalid user_declared.axis"
        elif geo_axis_read is not None:
            if geo_axis_read["confidence"] == "low":
                axis_problem_code = "Q_AXIS_LOW_CONFIDENCE"
                axis_error_message = ("geometry_semantics axis confidence is low and no user axis override was "
                                      "supplied; automatic boxes are withheld")
            else:
                axis = geo_axis_read
                axis["evidence"] = dict(axis["evidence"] or {}) if isinstance(axis["evidence"], dict) else {"upstream": axis["evidence"]}
                if axis["confidence"] == "unknown":
                    add_warning("geometry_semantics axis confidence is missing/unknown; axis-dependent boxes carry unknown confidence")
        else:
            if axis_problem_code is None:
                axis_problem_code = "Q_AXIS_MISSING"
                axis_error_message = ("no usable axis (origin_m + direction) was supplied by geometry_semantics "
                                      "or user_declared; automatic boxes are withheld")
        if axis is None and axis_problem_code is not None:
            add_question(axis_problem_code, "block", axis_error_message or "axis unavailable",
                         fields=["axis"])

    # basis in body-axis frame
    u_axis: Optional[List[float]] = None
    e1 = e2 = None
    origin_axis: Optional[List[float]] = None
    if axis is not None:
        u_axis = list(axis["direction"])
        origin_axis = list(axis["origin_m"])
        e1, e2 = _resolve_basis_from_geometry(u_axis, geo) if (not user.get("axis")) else _basis(u_axis)

    # ---- resolve flow direction --------------------------------------------
    wake_block_code: Optional[str] = None
    wake_block_message: Optional[str] = None
    gamma_user_flow: Optional[Dict[str, Any]] = None
    gamma_geo_flow: Optional[Dict[str, Any]] = None
    flow_info: Dict[str, Any] = {
        "direction": None, "source": None, "confidence": None, "evidence": {},
        "status": "unknown",
    }
    # 1) explicit flow kwarg
    if flow is not None:
        try:
            if isinstance(flow, Mapping):
                raw_fd = flow.get("direction", flow.get("vector", flow.get("axis")))
                if raw_fd is None:
                    raise _InputError("flow mapping requires 'direction'", code="Q_FLOW_INVALID")
                fdir = _parse_direction(raw_fd, "flow.direction", code="Q_FLOW_INVALID")
                gamma_user_flow = {
                    "direction": fdir,
                    "source": "user_declared",
                    "confidence": _confidence(flow.get("confidence", "high")),
                    "evidence": _json_safe(flow.get("evidence")) if flow.get("evidence") is not None else {"declared": True, "argument": "flow"},
                }
            else:
                fdir = _parse_direction(flow, "flow", code="Q_FLOW_INVALID")
                gamma_user_flow = {
                    "direction": fdir, "source": "user_declared", "confidence": "high",
                    "evidence": {"declared": True, "argument": "flow"},
                }
        except _InputError as exc:
            wake_block_code = "Q_FLOW_INVALID"
            wake_block_message = str(exc)
            gamma_user_flow = None
    # 2) user_declared flow
    ud_flows: List[Tuple[str, Dict[str, Any]]] = []
    for key in ("flow", "flow_direction", "flow_axis"):
        if user.get(key) is None:
            continue
        try:
            raw = user[key]
            if isinstance(raw, Mapping):
                raw_fd = raw.get("direction", raw.get("vector", raw.get("axis")))
                if raw_fd is None:
                    raise _InputError(f"user_declared.{key} mapping requires 'direction'", code="Q_FLOW_INVALID")
                fdir = _parse_direction(raw_fd, f"user_declared.{key}.direction", code="Q_FLOW_INVALID")
                fconf = _confidence(raw.get("confidence", "high"))
                fev = _json_safe(raw.get("evidence")) if raw.get("evidence") is not None else {"declared": True, "field": key}
            else:
                fdir = _parse_direction(raw, f"user_declared.{key}", code="Q_FLOW_INVALID")
                fconf, fev = "high", {"declared": True, "field": key}
            ud_flows.append((key, {"direction": fdir, "source": "user_declared",
                                   "confidence": fconf, "evidence": fev}))
        except _InputError as exc:
            if wake_block_code is None:
                wake_block_code = "Q_FLOW_INVALID"
                wake_block_message = str(exc)
    if ud_flows:
        base_key, base_val = ud_flows[0]
        conflict_ud = False
        for other_key, other_val in ud_flows[1:]:
            if _dot(base_val["direction"], other_val["direction"]) < 1.0 - 1e-9:
                conflict_ud = True
                if wake_block_code is None:
                    wake_block_code = "Q_FLOW_CONFLICT"
                    wake_block_message = (f"user_declared flow fields {base_key!r} and {other_key!r} point in different "
                                          f"directions; wake suggestion withheld")
                break
        if not conflict_ud:
            if gamma_user_flow is None:
                gamma_user_flow = base_val
            else:
                # explicit arg and user_declared must agree
                if _dot(gamma_user_flow["direction"], base_val["direction"]) < 1.0 - 1e-9:
                    if wake_block_code is None:
                        wake_block_code = "Q_FLOW_CONFLICT"
                        wake_block_message = ("explicit flow argument and user_declared flow direction disagree; "
                                              "wake suggestion withheld")
                else:
                    # keep explicit argument, enrich evidence
                    gamma_user_flow["evidence"] = dict(gamma_user_flow.get("evidence") or {})
                    gamma_user_flow["evidence"]["user_declared_flow_also_matches"] = True
    # 3) geometry_semantics flow fields
    if not fatal and not geo_blocked:
        geo_flow_found = False
        for key in ("flow", "flow_direction", "flow_axis", "freestream_direction", "inflow_direction"):
            if key not in geo or geo.get(key) is None:
                continue
            raw = geo[key]
            try:
                if isinstance(raw, Mapping):
                    raw_fd = raw.get("direction", raw.get("vector", raw.get("axis")))
                    if raw_fd is None:
                        raise _InputError(f"geometry_semantics.{key} mapping requires 'direction'")
                    fdir = _parse_direction(raw_fd, f"geometry_semantics.{key}.direction", code="Q_FLOW_INVALID")
                    fsrc = raw.get("source") if isinstance(raw.get("source"), str) else "geometry_semantics"
                    fconf = _confidence(raw.get("confidence", "unknown"))
                    fev = _json_safe(raw.get("evidence")) if raw.get("evidence") is not None else {"field": key}
                else:
                    fdir = _parse_direction(raw, f"geometry_semantics.{key}", code="Q_FLOW_INVALID")
                    fsrc, fconf, fev = "geometry_semantics", "unknown", {"field": key}
                gamma_geo_flow = {"direction": fdir, "source": fsrc, "confidence": fconf, "evidence": fev}
                geo_flow_found = True
                break
            except _InputError as exc:
                if wake_block_code is None:
                    wake_block_code = "Q_FLOW_INVALID"
                    wake_block_message = str(exc)
                geo_flow_found = True
                break
        _ = geo_flow_found
    chosen_flow: Optional[Dict[str, Any]] = None
    if gamma_user_flow is not None:
        chosen_flow = dict(gamma_user_flow)
        if chosen_flow["confidence"] == "low":
            if wake_block_code is None:
                wake_block_code = "Q_FLOW_LOW_CONFIDENCE"
                wake_block_message = "declared flow direction has low confidence; wake suggestion withheld"
            chosen_flow = None
    elif gamma_geo_flow is not None:
        if gamma_geo_flow["confidence"] == "low":
            if wake_block_code is None:
                wake_block_code = "Q_FLOW_LOW_CONFIDENCE"
                wake_block_message = "geometry_semantics flow direction has low confidence; wake suggestion withheld"
        else:
            chosen_flow = dict(gamma_geo_flow)
    if chosen_flow is not None and wake_block_message is None:
        flow_info.update({
            "direction": list(chosen_flow["direction"]),
            "source": chosen_flow["source"],
            "confidence": chosen_flow["confidence"],
            "evidence": chosen_flow.get("evidence") or {},
            "status": "known",
        })
    elif wake_block_code is not None:
        flow_info["status"] = "invalid_or_low_confidence"
    flow_align_cos: Optional[float] = None
    flow_align_deg: Optional[float] = None
    if flow_info["direction"] is not None and u_axis is not None:
        flow_align_cos = max(-1.0, min(1.0, _dot(flow_info["direction"], u_axis)))
        flow_align_deg = float(math.degrees(math.acos(flow_align_cos)))
    flow_info["alignment_cos_with_body_axis"] = flow_align_cos
    flow_info["alignment_angle_deg"] = flow_align_deg

    # ---- shared derived metadata (L, body span) ----------------------------
    auto_allowed = (not fatal) and (not geo_blocked)
    auto_block_reasons: List[str] = []
    if not fatal:
        if geo_blocked:
            auto_block_reasons.append("Q_GEOMETRY_NEEDS_CONFIRMATION" if not geo.get("unsupported") else "Q_GEOMETRY_UNSUPPORTED")
        if D_usable is None:
            auto_block_reasons.append(auto_d_block_code or "Q_D_MISSING")
        if axis is None:
            auto_block_reasons.append(axis_problem_code or "Q_AXIS_MISSING")
    if auto_block_reasons:
        auto_allowed = False

    # parse body span (needed even if auto blocked, for reference)
    body_span: Optional[List[float]] = None
    body_span_source: Optional[str] = None
    if not fatal:
        raw_span = geo.get("body_span_m")
        if isinstance(raw_span, (list, tuple)) and len(raw_span) == 2:
            try:
                lo, hi = _finite(raw_span[0], "body_span_m[0]"), _finite(raw_span[1], "body_span_m[1]")
                if hi < lo:
                    raise _InputError("body_span_m must satisfy hi >= lo")
                if (abs(lo) > INPUT_COORD_LIMIT_M or abs(hi) > INPUT_COORD_LIMIT_M
                        or (hi - lo) > INPUT_EXTENT_LIMIT_M):
                    raise _InputError(
                        f"body_span_m lies outside supported coordinate/extent limits "
                        f"(+/-{INPUT_COORD_LIMIT_M:g} m, span <= {INPUT_EXTENT_LIMIT_M:g} m)")
                if hi >= lo:
                    body_span = [lo, hi]
                    body_span_source = "geometry_semantics.body_span_m"
            except _InputError as exc:
                body_span = None
                msg = f"geometry_semantics.body_span_m ignored: {exc}"
                add_question("Q_GEOMETRY_RANGE_INVALID", "warning", msg, fields=["body_span_m"])
                add_warning(msg)
        if body_span is None and isinstance(geo.get("segments"), list):
            xs_lo: List[float] = []
            xs_hi: List[float] = []
            for s in geo["segments"]:
                if not isinstance(s, Mapping):
                    continue
                try:
                    a = _finite(s.get("x_start"), "segment.x_start")
                    b = _finite(s.get("x_end"), "segment.x_end")
                except _InputError:
                    continue
                if (b >= a and abs(a) <= INPUT_COORD_LIMIT_M and abs(b) <= INPUT_COORD_LIMIT_M
                        and (b - a) <= INPUT_EXTENT_LIMIT_M):
                    xs_lo.append(a)
                    xs_hi.append(b)
            if xs_lo:
                body_span = [min(xs_lo), max(xs_hi)]
                body_span_source = "derived_from_segments"

    L_m: Optional[float] = None
    L_source: Optional[str] = None
    if not fatal:
        raw_L = geo.get("L_m")
        if raw_L is not None:
            lv = _real(raw_L)
            if lv is not None and L_MIN_M <= lv <= L_MAX_M:
                L_m = lv
                L_source = str(geo.get("L_source") or "geometry_semantics")
            else:
                msg = (f"geometry_semantics.L_m={_label_of(raw_L)} is outside the supported advisory "
                       f"range [{L_MIN_M:g}, {L_MAX_M:g}] m or invalid; ignored")
                add_question("Q_GEOMETRY_RANGE_INVALID", "warning", msg, fields=["L_m"])
                add_warning(msg)
        if L_m is None and body_span is not None:
            span_len = body_span[1] - body_span[0]
            if L_MIN_M <= span_len <= L_MAX_M:
                L_m = float(span_len)
                L_source = f"derived_from_{body_span_source}"
    L_over_D: Optional[float] = None
    D_over_L: Optional[float] = None
    if D_usable is not None and L_m is not None and L_m > 0.0:
        L_over_D = float(L_m / D_usable)
        D_over_L = float(D_usable / L_m)
    slender_threshold = float(norm_options["slenderness_threshold"])
    is_slender: Optional[bool] = None
    if L_over_D is not None:
        is_slender = bool(L_over_D >= slender_threshold)

    # per-role box-name counters
    role_counters: Dict[str, int] = {}
    used_names: set = set()

    def next_box_id(role: str, explicit_name: Optional[str] = None) -> Tuple[str, str]:
        slug = _slug(explicit_name or role)
        base = f"adv_boi_{slug}"
        n = role_counters.get(base, 0) + 1
        role_counters[base] = n
        name = base if n == 1 else f"{base}_{n}"
        while name in used_names:
            n += 1
            role_counters[base] = n
            name = f"{base}_{n}"
        used_names.add(name)
        return name, name

    def add_candidate(**kwargs: Any) -> Optional[Dict[str, Any]]:
        """Validate/build an automatic advisory box; withhold safely if invalid."""
        box_name = kwargs.get("name")
        role = kwargs.get("role")
        source = kwargs.get("source", "auto_inference")
        confidence = kwargs.get("confidence", "unknown")
        extra = kwargs.get("extra")
        feature_id = extra.get("feature_id") if isinstance(extra, Mapping) else None
        try:
            box = _make_box(**kwargs)
        except _InputError as exc:
            msg = f"advisory box {box_name!r} ({role}) withheld: {exc}"
            add_question(exc.code, "warning", msg, fields=["box_geometry_or_scale"])
            add_warning(msg)
            withheld.append({
                "role": role, "feature_id": feature_id, "source": source,
                "confidence": confidence, "code": exc.code, "reason": msg,
            })
            return None
        candidates.append(box)
        return box

    # ---- user-declared boxes ------------------------------------------------
    _user_boxes_raw = user.get("boxes") if user else None
    if _user_boxes_raw is not None:
        if not isinstance(_user_boxes_raw, list):
            add_question("Q_USER_BOXES_INVALID", "block",
                         "user_declared.boxes must be a list of box objects; ignored", fields=["user_declared.boxes"])
            withheld.append({
                "role": "user_boxes", "feature_id": None, "source": "user_declared",
                "confidence": "unknown", "code": "Q_USER_BOXES_INVALID",
                "reason": "user_declared.boxes is not a list",
            })
        else:
            for i, raw_box in enumerate(_user_boxes_raw):
                prefix = f"user_declared.boxes[{i}]"
                try:
                    if not isinstance(raw_box, Mapping):
                        raise _InputError(f"{prefix} must be a mapping")
                    role = raw_box.get("role")
                    if not isinstance(role, str) or not role.strip():
                        raise _InputError(f"{prefix}.role must be a non-empty string")
                    role = role.strip()
                    raw_range = raw_box.get("axial_range_m")
                    if raw_range is None:
                        raw_range = [raw_box.get("x_start_m"), raw_box.get("x_end_m")]
                    if (not isinstance(raw_range, (list, tuple)) or len(raw_range) != 2):
                        raise _InputError(f"{prefix}.axial_range_m must be [a0, a1] in metres")
                    a0 = _finite(raw_range[0], f"{prefix}.axial_range_m[0]")
                    a1 = _finite(raw_range[1], f"{prefix}.axial_range_m[1]")
                    if a1 <= a0:
                        raise _InputError(f"{prefix}.axial_range_m must have a1 > a0 (got {a0!r}..{a1!r})")
                    if (abs(a0) > INPUT_COORD_LIMIT_M or abs(a1) > INPUT_COORD_LIMIT_M
                            or (a1 - a0) > INPUT_EXTENT_LIMIT_M):
                        raise _InputError(
                            f"{prefix}.axial_range_m is outside supported bounds "
                            f"(|a| <= {INPUT_COORD_LIMIT_M:g} m, length <= {INPUT_EXTENT_LIMIT_M:g} m)")
                    raw_half = raw_box.get("transverse_half_extent_m")
                    if isinstance(raw_half, Mapping):
                        if "e1" not in raw_half or "e2" not in raw_half:
                            raise _InputError(f"{prefix}.transverse_half_extent_m must define 'e1' and 'e2'")
                        h1 = _positive(raw_half["e1"], f"{prefix}.transverse_half_extent_m.e1")
                        h2 = _positive(raw_half["e2"], f"{prefix}.transverse_half_extent_m.e2")
                    elif isinstance(raw_half, (list, tuple)) and len(raw_half) == 2:
                        h1 = _positive(raw_half[0], f"{prefix}.transverse_half_extent_m[0]")
                        h2 = _positive(raw_half[1], f"{prefix}.transverse_half_extent_m[1]")
                    else:
                        raise _InputError(f"{prefix}.transverse_half_extent_m must be {{'e1': h1, 'e2': h2}} or [h1, h2]")
                    if not (MIN_EXTENT_M <= h1 <= INPUT_EXTENT_LIMIT_M
                            and MIN_EXTENT_M <= h2 <= INPUT_EXTENT_LIMIT_M):
                        raise _InputError(
                            f"{prefix}.transverse_half_extent_m must lie in "
                            f"[{MIN_EXTENT_M:g}, {INPUT_EXTENT_LIMIT_M:g}] m")
                    raw_center = raw_box.get("transverse_center_m", [0.0, 0.0])
                    if isinstance(raw_center, Mapping):
                        c1 = _finite(raw_center.get("e1", 0.0), f"{prefix}.transverse_center_m.e1")
                        c2 = _finite(raw_center.get("e2", 0.0), f"{prefix}.transverse_center_m.e2")
                    elif isinstance(raw_center, (list, tuple)) and len(raw_center) == 2:
                        c1 = _finite(raw_center[0], f"{prefix}.transverse_center_m[0]")
                        c2 = _finite(raw_center[1], f"{prefix}.transverse_center_m[1]")
                    else:
                        raise _InputError(f"{prefix}.transverse_center_m must be [c1, c2] in metres")
                    if abs(c1) > INPUT_COORD_LIMIT_M or abs(c2) > INPUT_COORD_LIMIT_M:
                        raise _InputError(
                            f"{prefix}.transverse_center_m is outside supported coordinate range "
                            f"+/-{INPUT_COORD_LIMIT_M:g} m")
                    if raw_box.get("target_cell_size_m") is not None:
                        h_m = _positive(raw_box.get("target_cell_size_m"), f"{prefix}.target_cell_size_m")
                        h_source = "user_declared.target_cell_size_m"
                    elif raw_box.get("h_over_D") is not None:
                        over_d = _positive(raw_box.get("h_over_D"), f"{prefix}.h_over_D")
                        if D_usable is None:
                            raise _InputError(f"{prefix}.h_over_D requires a usable D, but D is unavailable")
                        h_m = over_d * D_usable
                        h_source = "user_declared.h_over_D"
                    else:
                        raise _InputError(f"{prefix} requires target_cell_size_m or h_over_D")
                    if not (MIN_TARGET_CELL_M <= h_m <= MAX_TARGET_CELL_M):
                        raise _InputError(
                            f"{prefix} target cell size h_m={h_m!r} m is outside the supported advisory "
                            f"range [{MIN_TARGET_CELL_M:g}, {MAX_TARGET_CELL_M:g}] m")
                    explicit = raw_box.get("name")
                    if explicit is not None and (not isinstance(explicit, str) or not explicit.strip()):
                        raise _InputError(f"{prefix}.name must be a non-empty string when provided")
                    if axis is None:
                        raise _InputError(f"{prefix} needs a usable axis (origin_m + direction) to place the box")
                    name, _ = next_box_id("user", explicit if explicit else role)
                    if D_usable is not None:
                        h_over_D = float(h_m / D_usable)
                    else:
                        h_over_D = None
                    candidates.append(_make_box(
                        name=name, role=role, source="user_declared", confidence="high",
                        evidence={"declared": True, "user_box_index": i, "fields": sorted(str(k) for k in raw_box.keys())},
                        reason=("explicit user-declared advisory box geometry and target cell size; "
                                "kept unconfirmed and not validated against geometry or solver quality"),
                        frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                        a0=a0, a1=a1, c1=c1, c2=c2, h1=h1, h2=h2, h_m=h_m, h_over_D=h_over_D,
                        D=D_usable, extra={
                            "feature_id": f"user_box_{i}",
                            "target_cell_source": h_source,
                            "geometry_source": "user_declared.axial_range_m/transverse_half_extent_m",
                        }))
                except _InputError as exc:
                    code = exc.code if exc.code in ("Q_BOX_GEOMETRY_INVALID", "Q_BOX_SCALE_INVALID") else "Q_USER_BOX_INVALID"
                    msg = f"{prefix} rejected: {exc}"
                    add_question(code, "block", msg, fields=["user_declared.boxes"])
                    add_warning(msg)
                    withheld.append({
                        "role": "user_box", "feature_id": f"user_box_{i}", "source": "user_declared",
                        "confidence": "unknown", "code": code,
                        "reason": msg,
                    })

    # ---- parse/validate geometry features ----------------------------------
    valid_body_segments: List[Dict[str, Any]] = []
    valid_wings: List[Dict[str, Any]] = []
    if not fatal and not geo_blocked:
        raw_segments = geo.get("segments")
        if raw_segments is not None:
            if not isinstance(raw_segments, list):
                add_warning("geometry_semantics.segments is not a list; ignored")
                withheld.append({
                    "role": "segments", "feature_id": None, "source": "geometry_semantics",
                    "confidence": "unknown", "code": "Q_SEGMENTS_INVALID",
                    "reason": "geometry_semantics.segments is not a list",
                })
            else:
                if len(raw_segments) > MAX_FEATURE_ENTRIES:
                    msg = (f"geometry_semantics.segments has {len(raw_segments)} entries "
                           f"(> {MAX_FEATURE_ENTRIES}); only the first {MAX_FEATURE_ENTRIES} are processed")
                    add_question("Q_FEATURE_LIST_LIMIT_EXCEEDED", "warning", msg, fields=["segments"])
                    add_warning(msg)
                    raw_segments = raw_segments[:MAX_FEATURE_ENTRIES]
                for i, seg in enumerate(raw_segments):
                    if not isinstance(seg, Mapping):
                        withheld.append({
                            "role": "segment", "feature_id": f"segment_{i}", "source": "geometry_semantics",
                            "confidence": "unknown", "code": "Q_SEGMENT_INVALID",
                            "reason": "segment entry is not a mapping; skipped",
                        })
                        add_warning(f"geometry_semantics.segments[{i}] is not a mapping; skipped")
                        continue
                    raw_kind = seg.get("kind")
                    kind_key = str(raw_kind).strip().lower() if raw_kind is not None else ""
                    kind = _BODY_KIND_ALIASES.get(kind_key)
                    name = str(seg.get("name") or f"segment_{i}")
                    conf = _confidence(seg.get("confidence"))
                    src = _feature_source(seg.get("source"))
                    conf_provided = "confidence" in seg
                    if kind is None:
                        withheld.append({
                            "role": str(raw_kind) if raw_kind is not None else "segment",
                            "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_SEGMENT_KIND_UNSUPPORTED",
                            "reason": f"segment kind {raw_kind!r} is not a body feature kind recognised by A0 advice; skipped",
                        })
                        continue
                    try:
                        a = _finite(seg.get("x_start"), f"segments[{i}].x_start")
                        b = _finite(seg.get("x_end"), f"segments[{i}].x_end")
                    except _InputError as exc:
                        withheld.append({
                            "role": kind, "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_SEGMENT_INVALID", "reason": f"segment {name!r} invalid: {exc}",
                        })
                        add_warning(f"segment {name!r} skipped: {exc}")
                        continue
                    if b < a:
                        withheld.append({
                            "role": kind, "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_SEGMENT_INVALID", "reason": f"segment {name!r} has x_end < x_start; skipped",
                        })
                        add_warning(f"segment {name!r} has x_end < x_start; skipped")
                        continue
                    if (abs(a) > INPUT_COORD_LIMIT_M or abs(b) > INPUT_COORD_LIMIT_M
                            or (b - a) > INPUT_EXTENT_LIMIT_M):
                        msg = (f"segment {name!r} ({kind}) axial range [{a!r}, {b!r}] m is outside supported "
                               f"bounds (|x| <= {INPUT_COORD_LIMIT_M:g} m, span <= {INPUT_EXTENT_LIMIT_M:g} m); skipped")
                        withheld.append({
                            "role": kind, "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_SEGMENT_RANGE_INVALID", "reason": msg,
                        })
                        add_question("Q_SEGMENT_RANGE_INVALID", "warning", msg, fields=["segments"])
                        add_warning(msg)
                        continue
                    if b == a and kind != "tail_base":
                        withheld.append({
                            "role": kind, "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_SEGMENT_ZERO_LENGTH", "reason": f"segment {name!r} has zero length; skipped",
                        })
                        continue
                    if conf == "low":
                        withheld.append({
                            "role": kind, "feature_id": name, "source": src, "confidence": conf,
                            "code": "Q_FEATURE_LOW_CONFIDENCE",
                            "reason": f"{kind} feature {name!r} has low confidence; not guessed into a box",
                        })
                        add_question("Q_FEATURE_LOW_CONFIDENCE", "warning",
                                     f"{kind} feature {name!r} has low confidence; its advisory box is withheld",
                                     fields=[f"{kind}_confirmation"])
                        continue
                    if conf == "unknown" and not conf_provided and src == "geometry_semantics":
                        add_warning(f"segment {name!r} has no confidence field; treated as unknown (advisory only)")
                    valid_body_segments.append({
                        "index": i, "name": name, "kind": kind, "x_start": a, "x_end": b,
                        "source": src, "confidence": conf,
                        "evidence": _json_safe(seg.get("evidence")) if seg.get("evidence") is not None else {},
                    })
                valid_body_segments.sort(key=lambda s: (s["x_start"], s["x_end"], s["index"]))

        raw_wings = geo.get("wing_groups")
        if raw_wings is not None:
            if not isinstance(raw_wings, list):
                add_warning("geometry_semantics.wing_groups is not a list; ignored")
                withheld.append({
                    "role": "wing_groups", "feature_id": None, "source": "geometry_semantics",
                    "confidence": "unknown", "code": "Q_WING_GROUPS_INVALID",
                    "reason": "geometry_semantics.wing_groups is not a list",
                })
            else:
                if len(raw_wings) > MAX_FEATURE_ENTRIES:
                    msg = (f"geometry_semantics.wing_groups has {len(raw_wings)} entries "
                           f"(> {MAX_FEATURE_ENTRIES}); only the first {MAX_FEATURE_ENTRIES} are processed")
                    add_question("Q_FEATURE_LIST_LIMIT_EXCEEDED", "warning", msg, fields=["wing_groups"])
                    add_warning(msg)
                    raw_wings = raw_wings[:MAX_FEATURE_ENTRIES]
                for i, wg in enumerate(raw_wings):
                    if not isinstance(wg, Mapping):
                        withheld.append({
                            "role": "wing_group", "feature_id": f"wing_group_{i}", "source": "geometry_semantics",
                            "confidence": "unknown", "code": "Q_WING_GROUP_INVALID",
                            "reason": "wing group entry is not a mapping; skipped",
                        })
                        add_warning(f"geometry_semantics.wing_groups[{i}] is not a mapping; skipped")
                        continue
                    wid = str(wg.get("id") or wg.get("name") or f"wing_group_{i + 1}")
                    raw_kind = wg.get("kind")
                    kk = str(raw_kind).strip().lower() if raw_kind is not None else ""
                    kind = _WING_KIND_ALIASES.get(kk)
                    conf = _confidence(wg.get("confidence"))
                    src = _feature_source(wg.get("source"))
                    if kind is None:
                        withheld.append({
                            "role": str(raw_kind) if raw_kind is not None else "wing_group",
                            "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_WING_KIND_UNSUPPORTED",
                            "reason": f"wing kind {raw_kind!r} is not recognised by A0 advice; skipped",
                        })
                        add_warning(f"wing group {wid!r} has unsupported kind {raw_kind!r}; skipped")
                        continue
                    if conf == "low":
                        withheld.append({
                            "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_FEATURE_LOW_CONFIDENCE",
                            "reason": f"wing group {wid!r} ({kind}) has low confidence; not guessed into a box",
                        })
                        add_question("Q_FEATURE_LOW_CONFIDENCE", "warning",
                                     f"wing group {wid!r} ({kind}) has low confidence; its advisory box is withheld",
                                     fields=[f"{kind}_confirmation"])
                        continue
                    xr = wg.get("x_range")
                    x0 = x1 = None
                    if isinstance(xr, (list, tuple)) and len(xr) == 2:
                        try:
                            xv0 = _finite(xr[0], f"wing_groups[{i}].x_range[0]")
                            xv1 = _finite(xr[1], f"wing_groups[{i}].x_range[1]")
                            if xv1 >= xv0:
                                x0, x1 = xv0, xv1
                        except _InputError:
                            x0 = x1 = None
                    if (x0 is None) and isinstance(wg.get("bbox_m"), Mapping) and axis is not None and u_axis is not None:
                        bm = wg["bbox_m"]
                        try:
                            xs = _vec3_range(bm.get("x"))
                            ys = _vec3_range(bm.get("y"))
                            zs = _vec3_range(bm.get("z"))
                            projs = []
                            for xx in xs:
                                for yy in ys:
                                    for zz in zs:
                                        projs.append((xx - origin_axis[0]) * u_axis[0] + (yy - origin_axis[1]) * u_axis[1] + (zz - origin_axis[2]) * u_axis[2])
                            x0, x1 = float(min(projs)), float(max(projs))
                        except _InputError:
                            x0 = x1 = None
                    if x0 is None or x1 is None:
                        withheld.append({
                            "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_WING_RANGE_INVALID",
                            "reason": f"wing group {wid!r} has no valid x_range (or bbox_m from which to derive it); skipped",
                        })
                        add_warning(f"wing group {wid!r} has no valid x_range/bbox_m; skipped")
                        continue
                    if (abs(x0) > INPUT_COORD_LIMIT_M or abs(x1) > INPUT_COORD_LIMIT_M
                            or (x1 - x0) > INPUT_EXTENT_LIMIT_M
                            or (D_usable is not None and (x1 - x0) > 100.0 * D_usable)):
                        msg = (f"wing group {wid!r} x_range [{x0!r}, {x1!r}] m is outside supported bounds "
                               f"(|x| <= {INPUT_COORD_LIMIT_M:g} m, span <= min({INPUT_EXTENT_LIMIT_M:g} m, 100*D)); skipped")
                        withheld.append({
                            "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_WING_RANGE_INVALID", "reason": msg,
                        })
                        add_question("Q_WING_RANGE_INVALID", "warning", msg, fields=["wing_groups"])
                        add_warning(msg)
                        continue
                    aos = wg.get("angle_or_span") if isinstance(wg.get("angle_or_span"), Mapping) else {}
                    tip_raw = aos.get("tip_radius_m")
                    tip_r = None
                    if tip_raw is not None:
                        try:
                            tip_r = _positive(tip_raw, f"wing_groups[{i}].angle_or_span.tip_radius_m")
                        except _InputError:
                            tip_r = None
                    if tip_r is None:
                        withheld.append({
                            "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_WING_TIP_RADIUS_INVALID",
                            "reason": f"wing group {wid!r} has no valid angle_or_span.tip_radius_m; skipped",
                        })
                        add_warning(f"wing group {wid!r} has no valid tip_radius_m; skipped")
                        continue
                    if (not (MIN_EXTENT_M <= tip_r <= INPUT_EXTENT_LIMIT_M)
                            or (D_usable is not None and tip_r > 100.0 * D_usable)):
                        msg = (f"wing group {wid!r} tip_radius_m={tip_r!r} m is outside supported bounds "
                               f"([{MIN_EXTENT_M:g}, {INPUT_EXTENT_LIMIT_M:g}] m and <= 100*D); skipped")
                        withheld.append({
                            "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                            "code": "Q_WING_RANGE_INVALID", "reason": msg,
                        })
                        add_question("Q_WING_RANGE_INVALID", "warning", msg, fields=["wing_groups"])
                        add_warning(msg)
                        continue
                    angles: List[float] = []
                    raw_angles = aos.get("lobe_angles_deg")
                    if isinstance(raw_angles, (list, tuple)):
                        if len(raw_angles) > MAX_WING_LOBES:
                            msg = (f"wing group {wid!r} lobe_angles_deg has {len(raw_angles)} entries "
                                   f"(> {MAX_WING_LOBES} supported for advisory lobe boxes); skipped")
                            withheld.append({
                                "role": kind, "feature_id": wid, "source": src, "confidence": conf,
                                "code": "Q_WING_LOBES_LIMIT_EXCEEDED", "reason": msg,
                            })
                            add_question("Q_WING_LOBES_LIMIT_EXCEEDED", "warning", msg, fields=["wing_groups"])
                            add_warning(msg)
                            continue
                        for a in raw_angles:
                            av = _real(a)
                            if av is not None:
                                angles.append(float(av % 360.0))
                        angles = sorted(set(round(a, 6) for a in angles))
                    try:
                        count_val = wg.get("count", wg.get("lobe_count"))
                        count_int = int(count_val) if isinstance(count_val, numbers.Integral) and not _is_bool(count_val) else None
                    except Exception:
                        count_int = None
                    valid_wings.append({
                        "index": i, "id": wid, "kind": kind, "x0": x0, "x1": x1,
                        "tip_radius_m": tip_r, "angles_deg": angles, "count": count_int,
                        "sweep_estimate_deg": _real(wg.get("sweep_estimate_deg")),
                        "swept": wg.get("swept") if isinstance(wg.get("swept"), bool) else None,
                        "source": src, "confidence": conf,
                        "x_center_rel_L": _real(wg.get("x_center_rel_L")),
                        "evidence": _json_safe(wg.get("evidence")) if wg.get("evidence") is not None else {},
                    })
                valid_wings.sort(key=lambda w: (w["x_center_rel_L"] if w["x_center_rel_L"] is not None else 1e9,
                                                 w["x0"], w["index"]))

    # body anchor span from validated segments if still missing
    if body_span is None and valid_body_segments:
        body_span = [min(s["x_start"] for s in valid_body_segments),
                     max(s["x_end"] for s in valid_body_segments)]
        body_span_source = "derived_from_valid_segments"

    # ---- build candidate boxes from geometry-semantics features ------------
    auto_boxes_allowed_now = auto_allowed and D_usable is not None and axis is not None
    if auto_boxes_allowed_now and not fatal:
        Dv = float(D_usable)
        x_body0 = body_span[0] if body_span is not None else None
        x_body1 = body_span[1] if body_span is not None else None
        default_conf = "unknown"

        # nose
        for seg in valid_body_segments:
            if seg["kind"] != "nose":
                continue
            anchor = x_body0 if x_body0 is not None else seg["x_start"]
            a0 = float(anchor)
            a1 = float(anchor + norm_options["nose_window_D"] * Dv)
            half = float(norm_options["nose_half_extent_D"] * Dv)
            h_m = float(Dv / norm_options["nose_cell_divisor"])
            name, _ = next_box_id("nose")
            covers_nose_end = bool(a1 >= seg["x_end"] - 1e-12)
            add_candidate(
                name=name, role="nose", source=seg["source"], confidence=seg["confidence"],
                evidence={
                    "feature": "nose segment", "feature_name": seg["name"],
                    "feature_axial_range_m": [seg["x_start"], seg["x_end"]],
                    "upstream_evidence": seg["evidence"],
                    "derivation": {
                        "anchor": "body_span[0]" if x_body0 is not None else "segment.x_start",
                        "axial_window_D": float(norm_options["nose_window_D"]),
                        "transverse_half_extent_D": float(norm_options["nose_half_extent_D"]),
                        "target_cell_divisor": float(norm_options["nose_cell_divisor"]),
                    },
                    "covers_full_detected_nose_segment": covers_nose_end,
                },
                reason=("A0 coarse D-scaled nose/front ROI box anchored at the body nose; axial window "
                        f"{norm_options['nose_window_D']:g}D, section +/-{norm_options['nose_half_extent_D']:g}D; "
                        "geometry envelope only, not a mesh recipe"
                        + ("" if covers_nose_end else "; detected nose segment extends past the 3D window, remainder relies on background sizing")),
                frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                a0=a0, a1=a1, c1=0.0, c2=0.0, h1=half, h2=half,
                h_m=h_m, h_over_D=float(h_m / Dv),
                D=Dv, extra={"feature_id": seg["name"]})
            if not covers_nose_end:
                add_warning(
                    f"nose segment {seg['name']!r} ends at {seg['x_end']:.6g} m beyond the advisory "
                    f"{norm_options['nose_window_D']:g}D nose box ending at {a1:.6g} m; remaining forebody "
                    "relies on background/global sizing or optional mid-body bands (not auto-added)"
                )

        # wings
        for wg in valid_wings:
            kind = wg["kind"]
            Dv_local = Dv
            if norm_options["wing_box_mode"] == "lobes":
                if not wg["angles_deg"]:
                    msg = (f"wing group {wg['id']!r} ({kind}) has no lobe_angles_deg; cannot place outer-lobe "
                           "boxes in 'lobes' mode (not guessed)")
                    add_question("Q_WING_LOBES_MISSING", "warning", msg,
                                 fields=[f"{kind}_lobe_angles_or_wing_box_mode_group"])
                    add_warning(msg)
                    withheld.append({
                        "role": kind, "feature_id": wg["id"], "source": wg["source"],
                        "confidence": wg["confidence"], "code": "Q_WING_LOBES_MISSING",
                        "reason": msg,
                    })
                    continue
                a0 = float(wg["x0"] - norm_options["wing_lead_margin_D"] * Dv_local)
                a1 = float(wg["x1"] + norm_options["wing_trail_margin_D"] * Dv_local)
                h_m = float(Dv_local / norm_options["wing_lobe_cell_divisor"])
                frac = float(norm_options["lobe_outer_radial_fraction"])
                half_ang = math.radians(float(norm_options["lobe_half_angle_deg"]))
                margin = float(norm_options["lobe_margin_D"] * Dv_local)
                for li, ang_deg in enumerate(wg["angles_deg"]):
                    th = math.radians(ang_deg)
                    lo_th, hi_th = th - half_ang, th + half_ang
                    pts = []
                    for rr in (frac * wg["tip_radius_m"], wg["tip_radius_m"]):
                        for frac_ang in (0.0, 0.5, 1.0):
                            phi = lo_th + frac_ang * (hi_th - lo_th)
                            pts.append((rr * math.cos(phi), rr * math.sin(phi)))
                    # include cardinal extrema if they fall inside the sector
                    for k in range(-8, 9):
                        phi = 0.5 * math.pi * k
                        if lo_th - 1e-12 <= phi <= hi_th + 1e-12:
                            for rr in (frac * wg["tip_radius_m"], wg["tip_radius_m"]):
                                pts.append((rr * math.cos(phi), rr * math.sin(phi)))
                    min1 = min(p[0] for p in pts) - margin
                    max1 = max(p[0] for p in pts) + margin
                    min2 = min(p[1] for p in pts) - margin
                    max2 = max(p[1] for p in pts) + margin
                    c1v = 0.5 * (min1 + max1)
                    c2v = 0.5 * (min2 + max2)
                    h1v = 0.5 * (max1 - min1)
                    h2v = 0.5 * (max2 - min2)
                    name, _ = next_box_id(kind)
                    add_candidate(
                        name=name, role=kind, source=wg["source"], confidence=wg["confidence"],
                        evidence={
                            "feature": "wing group outer lobe", "wing_group_id": wg["id"],
                            "wing_kind": kind, "lobe_angle_deg": float(ang_deg),
                            "lobe_index": li, "count": wg["count"],
                            "tip_radius_m": wg["tip_radius_m"],
                            "upstream_evidence": wg["evidence"],
                            "derivation": {
                                "mode": "lobes",
                                "axial_lead_margin_D": float(norm_options["wing_lead_margin_D"]),
                                "axial_trail_margin_D": float(norm_options["wing_trail_margin_D"]),
                                "outer_radial_fraction": frac,
                                "sector_half_angle_deg": float(norm_options["lobe_half_angle_deg"]),
                                "transverse_margin_D": float(norm_options["lobe_margin_D"]),
                                "target_cell_divisor": float(norm_options["wing_lobe_cell_divisor"]),
                            },
                        },
                        reason=("A0 coarse outer-wing/lobe ROI box (D-scaled transverse AABB around the outer radial "
                                f"band >= {frac:g}*tip radius, sector +/-{norm_options['lobe_half_angle_deg']:g} deg) "
                                "covering the wing chord plus margins; advisory envelope only, not a wing-tip/thin-wall solver guarantee"),
                        frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                        a0=a0, a1=a1, c1=c1v, c2=c2v, h1=h1v, h2=h2v,
                        h_m=h_m, h_over_D=float(h_m / Dv_local), D=Dv_local,
                        extra={"feature_id": wg["id"], "lobe_angle_deg": float(ang_deg),
                               "subrole": "outer_wing_lobe"})
            else:
                a0 = float(wg["x0"] - norm_options["wing_lead_margin_D"] * Dv_local)
                a1 = float(wg["x1"] + norm_options["wing_trail_margin_D"] * Dv_local)
                half = float(wg["tip_radius_m"] + norm_options["wing_lateral_margin_D"] * Dv_local)
                h_m = float(Dv_local / norm_options["wing_cell_divisor"])
                name, _ = next_box_id(kind)
                coverage_note = ("combined group envelope spans the full group span/tip radius; "
                                 "coarse over-approximation, can be split into lobes via options.wing_box_mode='lobes'")
                add_candidate(
                    name=name, role=kind, source=wg["source"], confidence=wg["confidence"],
                    evidence={
                        "feature": "wing group", "wing_group_id": wg["id"], "wing_kind": kind,
                        "count": wg["count"], "lobe_angles_deg": wg["angles_deg"],
                        "sweep_estimate_deg": wg["sweep_estimate_deg"],
                        "tip_radius_m": wg["tip_radius_m"],
                        "feature_axial_range_m": [wg["x0"], wg["x1"]],
                        "upstream_evidence": wg["evidence"],
                        "derivation": {
                            "mode": "group",
                            "axial_lead_margin_D": float(norm_options["wing_lead_margin_D"]),
                            "axial_trail_margin_D": float(norm_options["wing_trail_margin_D"]),
                            "transverse_half_extent": "tip_radius_m + lateral_margin_D*D",
                            "lateral_margin_D": float(norm_options["wing_lateral_margin_D"]),
                            "target_cell_divisor": float(norm_options["wing_cell_divisor"]),
                        },
                        "over_approximation_note": coverage_note,
                    },
                    reason=("A0 coarse D-scaled ROI box for this wing group (combined envelope around wing/chord "
                            "with margins, intended to cover over-wing and front/rear-edge region); "
                            + coverage_note),
                    frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                    a0=a0, a1=a1, c1=0.0, c2=0.0, h1=half, h2=half,
                    h_m=h_m, h_over_D=float(h_m / Dv_local), D=Dv_local,
                    extra={"feature_id": wg["id"]})

        # tail cone (boattail)
        if norm_options["allow_tail_cone"]:
            for seg in valid_body_segments:
                if seg["kind"] != "tail_cone":
                    continue
                if seg["x_end"] <= seg["x_start"]:
                    continue
                a0 = float(seg["x_start"] - norm_options["tail_cone_lead_margin_D"] * Dv)
                a1 = float(seg["x_end"])
                half = float(norm_options["tail_cone_half_extent_D"] * Dv)
                h_m = float(Dv / norm_options["tail_cone_cell_divisor"])
                name, _ = next_box_id("tail_cone")
                add_candidate(
                    name=name, role="tail_cone", source=seg["source"], confidence=seg["confidence"],
                    evidence={
                        "feature": "tail_cone segment", "feature_name": seg["name"],
                        "feature_axial_range_m": [seg["x_start"], seg["x_end"]],
                        "upstream_evidence": seg["evidence"],
                        "derivation": {
                            "axial_lead_margin_D": float(norm_options["tail_cone_lead_margin_D"]),
                            "transverse_half_extent_D": float(norm_options["tail_cone_half_extent_D"]),
                            "target_cell_divisor": float(norm_options["tail_cone_cell_divisor"]),
                        },
                    },
                    reason=("A0 coarse D-scaled aft-body/tail-cone ROI box covering the detected tail-cone segment "
                            "with a small lead margin; geometry envelope only, not a validated boattail resolution"),
                    frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                    a0=a0, a1=a1, c1=0.0, c2=0.0, h1=half, h2=half,
                    h_m=h_m, h_over_D=float(h_m / Dv), D=Dv,
                    extra={"feature_id": seg["name"]})

        # tail base / base rim
        if norm_options["allow_base"]:
            for seg in valid_body_segments:
                if seg["kind"] != "tail_base":
                    continue
                tx = float(seg["x_start"])
                half_len = float(norm_options["tail_base_half_length_D"] * Dv)
                half = float(norm_options["tail_base_half_extent_D"] * Dv)
                h_m = float(Dv / norm_options["tail_base_cell_divisor"])
                name, _ = next_box_id("tail_base")
                add_candidate(
                    name=name, role="tail_base", source=seg["source"], confidence=seg["confidence"],
                    evidence={
                        "feature": "tail_base marker", "feature_name": seg["name"],
                        "tail_x_m": tx, "upstream_evidence": seg["evidence"],
                        "derivation": {
                            "axial_half_length_D": float(norm_options["tail_base_half_length_D"]),
                            "transverse_half_extent_D": float(norm_options["tail_base_half_extent_D"]),
                            "target_cell_divisor": float(norm_options["tail_base_cell_divisor"]),
                        },
                    },
                    reason=("A0 coarse D-scaled base-rim/tail-end ROI box centred on the tail_base marker; "
                            "optional base region envelope, not a validated base-edge resolution"),
                    frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                    a0=tx - half_len, a1=tx + half_len, c1=0.0, c2=0.0, h1=half, h2=half,
                    h_m=h_m, h_over_D=float(h_m / Dv), D=Dv,
                    extra={"feature_id": seg["name"]})

        # optional mid-body band boxes, chunked to avoid one box over the full slender body
        if norm_options["include_midbody_boxes"]:
            for seg in valid_body_segments:
                if seg["kind"] != "mid_body" or seg["x_end"] <= seg["x_start"]:
                    continue
                if len(candidates) >= int(norm_budget["max_boxes"]):
                    continue
                seg_len = seg["x_end"] - seg["x_start"]
                max_chunk = float(norm_options["midbody_chunk_max_D"] * Dv)
                n_chunks = max(1, int(math.ceil(seg_len / max_chunk - 1e-12)))
                if n_chunks > MAX_MIDBODY_CHUNKS:
                    msg = (f"optional mid_body boxes for segment {seg['name']!r} need {n_chunks} chunks "
                           f"(> {MAX_MIDBODY_CHUNKS} chunks supported); skipped without generating boxes")
                    add_question("Q_CHUNK_LIMIT_EXCEEDED", "warning", msg,
                                 fields=["midbody_chunk_max_D", "D_m"])
                    add_warning(msg)
                    withheld.append({
                        "role": "mid_body", "feature_id": seg["name"], "source": "auto_inference",
                        "confidence": seg["confidence"], "code": "Q_CHUNK_LIMIT_EXCEEDED",
                        "reason": msg,
                    })
                    continue
                if n_chunks > int(norm_budget["max_boxes"]):
                    msg = (f"optional mid_body boxes for segment {seg['name']!r} need {n_chunks} chunks, "
                           f"more than budget.max_boxes={int(norm_budget['max_boxes'])}; skipped without "
                           "generating boxes")
                    add_question("Q_BUDGET_MAX_BOXES", "warning", msg, fields=["budget.max_boxes"])
                    add_warning(msg)
                    withheld.append({
                        "role": "mid_body", "feature_id": seg["name"], "source": "auto_inference",
                        "confidence": seg["confidence"], "code": "Q_BUDGET_MAX_BOXES",
                        "reason": msg,
                    })
                    continue
                chunk_len = seg_len / n_chunks
                for ci in range(n_chunks):
                    ca = seg["x_start"] + ci * chunk_len
                    cb = ca + chunk_len
                    half = float(norm_options["midbody_half_extent_D"] * Dv)
                    h_m = float(Dv / norm_options["midbody_cell_divisor"])
                    name, _ = next_box_id("mid_body")
                    add_candidate(
                        name=name, role="mid_body", source="auto_inference",
                        confidence=seg["confidence"],
                        evidence={
                            "feature": "optional mid-body axial band chunk",
                            "feature_name": seg["name"], "chunk_index": ci,
                            "n_chunks": n_chunks, "upstream_segment_evidence": seg["evidence"],
                            "derivation": {
                                "max_chunk_D": float(norm_options["midbody_chunk_max_D"]),
                                "transverse_half_extent_D": float(norm_options["midbody_half_extent_D"]),
                                "target_cell_divisor": float(norm_options["midbody_cell_divisor"]),
                                "enabled_by": "options.include_midbody_boxes",
                            },
                        },
                        reason=("optional A0 coarse mid-body axial band chunk (<= "
                                f"{norm_options['midbody_chunk_max_D']:g}D) from the mid_body segment; "
                                "chunked so no single box spans the whole slender body; disabled by default"),
                        frame="body_axis", axis=_axis_dict(origin_axis, u_axis, e1, e2, axis),
                        a0=float(ca), a1=float(cb), c1=0.0, c2=0.0, h1=half, h2=half,
                        h_m=h_m, h_over_D=float(h_m / Dv), D=Dv,
                        extra={"feature_id": f"{seg['name']}_chunk_{ci + 1}", "subrole": "optional_midbody_band"})

        # wake strip (only when flow direction is known)
        if norm_options["allow_wake"]:
            if wake_block_message is not None:
                add_question(wake_block_code or "Q_FLOW_INVALID", "block",
                             wake_block_message + "; wake advisory box withheld", fields=["flow_direction"])
                withheld.append({
                    "role": "wake", "feature_id": "wake_strip", "source": "auto_inference",
                    "confidence": "unknown", "code": wake_block_code or "Q_FLOW_INVALID",
                    "reason": wake_block_message + "; wake advisory box withheld",
                })
            elif flow_info["direction"] is None:
                msg = ("flow direction is unknown (geometry_semantics axis is only the body nose->tail axis, "
                       "not a declared flow direction); wake advisory box withheld - supply flow_direction "
                       "or geometry_semantics flow direction")
                add_question("Q_WAKE_FLOW_REQUIRED", "block", msg, fields=["flow_direction"])
                withheld.append({
                    "role": "wake", "feature_id": "wake_strip", "source": "auto_inference",
                    "confidence": "unknown", "code": "Q_WAKE_FLOW_REQUIRED",
                    "reason": "flow direction unknown; wake box withheld (body axis not assumed to be flow)",
                })
            elif flow_align_deg is not None and flow_align_deg > 90.0:
                msg = (f"declared flow direction is opposed to the body nose->tail axis (angle {flow_align_deg:.1f} deg); "
                       "wake placement is ambiguous - wake advisory box withheld")
                add_question("Q_FLOW_OPPOSED_BODY_AXIS", "block", msg, fields=["flow_direction", "axis"])
                withheld.append({
                    "role": "wake", "feature_id": "wake_strip", "source": "auto_inference",
                    "confidence": "unknown", "code": "Q_FLOW_OPPOSED_BODY_AXIS",
                    "reason": msg,
                })
            else:
                fdir = _normalize(flow_info["direction"], "flow.direction")
                anchored = x_body1 if x_body1 is not None else None
                if anchored is None:
                    # anchor from any valid tail feature or max segment end
                    ends = [s["x_end"] for s in valid_body_segments] + [w["x1"] for w in valid_wings]
                    anchored = max(ends) if ends else None
                if anchored is None:
                    msg = "wake box withheld: no body tail anchor (body_span/tail feature) is available"
                    add_question("Q_WAKE_ANCHOR_MISSING", "warning", msg, fields=["body_span_m"])
                    withheld.append({
                        "role": "wake", "feature_id": "wake_strip", "source": "auto_inference",
                        "confidence": "unknown", "code": "Q_WAKE_ANCHOR_MISSING", "reason": msg,
                    })
                else:
                    gap = float(norm_options["wake_start_gap_D"] * Dv)
                    wlen = float(norm_options["wake_length_D"] * Dv)
                    wake_half_D = float(norm_options["wake_half_extent_D"])
                    if norm_options["wake_include_wing_envelope"]:
                        max_tip = max([w["tip_radius_m"] for w in valid_wings] + [0.0])
                        wake_half_D = max(wake_half_D, (max_tip + 0.25 * Dv) / Dv)
                    wake_half = float(wake_half_D * Dv)
                    h_m = float(Dv / norm_options["wake_cell_divisor"])
                    aligned = bool(flow_align_deg is not None and flow_align_deg <= float(norm_options["flow_axis_warn_angle_deg"]))
                    # Anchor: tail point on body axis.  When flow is body-axis aligned, start gap along
                    # the flow; otherwise start at the tail point + gap along flow in a flow-aligned frame.
                    tail_point = _point(origin_axis, u_axis, e1, e2, anchored, 0.0, 0.0)
                    wu = fdir
                    we1, we2 = _basis(wu)
                    start_pt = [tail_point[i] + gap * wu[i] for i in range(3)]
                    if not aligned:
                        msg = (f"flow direction is {flow_align_deg:.1f} deg from the body axis; wake box is expressed "
                               "in a flow-aligned frame (non-axis-aligned BOI placement/rotation is unverified in the "
                               "current FTM path) - advisory only, requires verification")
                        add_question("Q_WAKE_NON_AXIS_ORIENTATION", "warning", msg,
                                     fields=["flow_direction", "axis"])
                        add_warning(msg)
                    if not aligned:
                        wake_conf = "low"
                    elif flow_info["confidence"] in ("high", "medium"):
                        wake_conf = "medium"
                    else:
                        wake_conf = "unknown"
                    # Create the box via generic helper but with a flow-axis frame and explicit start point.
                    name, _ = next_box_id("wake")
                    # We represent local axial coordinate s measured from start_pt along wu, centre along wake.
                    box = add_candidate(
                        name=name, role="wake", source="auto_inference", confidence=wake_conf,
                        evidence={
                            "feature": "A0 wake strip heuristic",
                            "flow": {"direction": list(fdir), "source": flow_info["source"],
                                     "confidence": flow_info["confidence"],
                                     "alignment_angle_to_body_axis_deg": flow_align_deg,
                                     "evidence": flow_info["evidence"]},
                            "anchor": {"body_tail_axial_m": float(anchored),
                                       "tail_point_m": tail_point,
                                       "start_point_m": start_pt,
                                       "start_gap_D": float(norm_options["wake_start_gap_D"]),
                                       "frame_note": ("flow-aligned frame; axial coordinate starts at start_point_m"
                                                      if not aligned else "flow direction within tolerance of body axis; "
                                                      "box axes x=flow, e1/e2=deterministic transverse basis")},
                            "derivation": {
                                "length_D": float(norm_options["wake_length_D"]),
                                "half_extent_D": float(wake_half_D),
                                "target_cell_divisor": float(norm_options["wake_cell_divisor"]),
                                "include_wing_envelope": bool(norm_options["wake_include_wing_envelope"]),
                                "orientation_requires_verification": bool(not aligned),
                            },
                        },
                        reason=("A0 coarse D-scaled wake strip downstream of the body tail along the declared/known flow "
                                "direction; near-body wake envelope heuristic only, NOT validated wake physics, NOT a "
                                "solver-quality guarantee, and non-axis orientations are unverified"),
                        frame="flow_axis", axis={
                            "origin_m": [float(v) for v in start_pt],
                            "direction": [float(v) for v in wu],
                            "e1": [float(v) for v in we1],
                            "e2": [float(v) for v in we2],
                            "source": flow_info["source"],
                            "confidence": flow_info["confidence"],
                        },
                        a0=0.0, a1=wlen, c1=0.0, c2=0.0, h1=wake_half, h2=wake_half,
                        h_m=h_m, h_over_D=float(h_m / Dv), D=Dv,
                        extra={
                            "feature_id": "wake_strip",
                            "orientation_requires_verification": bool(not aligned),
                            "flow_alignment_angle_deg": flow_align_deg,
                        },
                        frame_origin_override=[float(v) for v in start_pt])

    # ---- build axial partition metadata ------------------------------------
    axial_chunks: List[Dict[str, Any]] = []
    if not fatal and not geo_blocked and valid_body_segments:
        idx = 0
        for seg in valid_body_segments:
            if idx >= MAX_AXIAL_CHUNKS_TOTAL:
                msg = (f"axial_partition truncated after {MAX_AXIAL_CHUNKS_TOTAL} chunk entries "
                       f">= {MAX_AXIAL_CHUNKS_TOTAL}; remaining segments omitted from partition metadata")
                add_question("Q_CHUNK_LIMIT_EXCEEDED", "warning", msg, fields=["segments"])
                add_warning(msg)
                break
            kind = seg["kind"]
            if kind == "tail_base":
                axial_chunks.append({
                    "index": idx, "kind": "tail_base", "feature_name": seg["name"],
                    "source": seg["source"], "confidence": seg["confidence"],
                    "axial_range_m": [seg["x_start"], seg["x_end"]],
                    "axial_range_D": ([float(seg["x_start"] / D_usable), float(seg["x_end"] / D_usable)]
                                      if D_usable is not None else None),
                    "length_m": 0.0, "length_D": 0.0 if D_usable is not None else None,
                    "role": "tail_base",
                })
                idx += 1
                continue
            if kind == "mid_body" and D_usable is not None:
                seg_len = seg["x_end"] - seg["x_start"]
                max_chunk = float(norm_options["midbody_chunk_max_D"] * D_usable)
                n_chunks = max(1, int(math.ceil(seg_len / max_chunk - 1e-12)))
                if n_chunks > MAX_MIDBODY_CHUNKS:
                    msg = (f"axial_partition chunking for mid_body segment {seg['name']!r} would need "
                           f"{n_chunks} chunks (> {MAX_MIDBODY_CHUNKS}); shown as one unchunked entry "
                           "instead of expanding an unbounded list")
                    add_question("Q_CHUNK_LIMIT_EXCEEDED", "warning", msg,
                                 fields=["midbody_chunk_max_D", "D_m"])
                    add_warning(msg)
                    axial_chunks.append({
                        "index": idx, "kind": "mid_body", "feature_name": seg["name"],
                        "chunk_index": None, "n_chunks": None,
                        "source": seg["source"], "confidence": seg["confidence"],
                        "axial_range_m": [float(seg["x_start"]), float(seg["x_end"])],
                        "axial_range_D": [float(seg["x_start"] / D_usable),
                                          float(seg["x_end"] / D_usable)],
                        "length_m": float(seg_len), "length_D": float(seg_len / D_usable),
                        "role": "mid_body",
                        "chunks_truncated": True,
                        "required_chunks": int(n_chunks),
                        "note": "chunking limit exceeded; no local box is generated for this entry",
                    })
                    idx += 1
                    continue
                chunk_len = seg_len / n_chunks
                for ci in range(n_chunks):
                    ca = seg["x_start"] + ci * chunk_len
                    cb = ca + chunk_len
                    axial_chunks.append({
                        "index": idx, "kind": "mid_body", "feature_name": seg["name"],
                        "chunk_index": ci, "n_chunks": n_chunks,
                        "source": seg["source"], "confidence": seg["confidence"],
                        "axial_range_m": [float(ca), float(cb)],
                        "axial_range_D": [float(ca / D_usable), float(cb / D_usable)],
                        "length_m": float(cb - ca), "length_D": float((cb - ca) / D_usable),
                        "role": "mid_body",
                    })
                    idx += 1
            else:
                a, b = seg["x_start"], seg["x_end"]
                axial_chunks.append({
                    "index": idx, "kind": kind if kind != "mid_body" else "nose" if False else kind,
                    "feature_name": seg["name"], "source": seg["source"],
                    "confidence": seg["confidence"],
                    "axial_range_m": [float(a), float(b)],
                    "axial_range_D": ([float(a / D_usable), float(b / D_usable)] if D_usable is not None else None),
                    "length_m": float(b - a),
                    "length_D": float((b - a) / D_usable) if D_usable is not None else None,
                    "role": kind,
                })
                idx += 1

    # ---- apply max_boxes cap ------------------------------------------------
    degrade_actions: List[str] = []
    max_boxes = int(norm_budget["max_boxes"])
    if len(candidates) > max_boxes:
        kept = candidates[:max_boxes]
        dropped = candidates[max_boxes:]
        for b in dropped:
            msg = (f"box '{b['name']}' ({b['role']}) omitted: budget.max_boxes={max_boxes} reached; "
                   "lower-priority suggestion withheld (not silently generated)")
            withheld.append({
                "role": b["role"], "feature_id": b.get("feature_id"), "source": b["source"],
                "confidence": b["confidence"], "code": "Q_BUDGET_MAX_BOXES", "reason": msg,
            })
            degrade_actions.append(msg)
        if dropped:
            add_question("Q_BUDGET_MAX_BOXES", "warning",
                         f"suggestion count {len(candidates)} exceeded budget.max_boxes={max_boxes}; "
                         f"{len(dropped)} lower-priority box(es) withheld", fields=["budget.max_boxes"])
            for m in degrade_actions:
                add_warning(m)
        candidates = kept

    # ---- budget estimate / cell cap handling --------------------------------
    max_cap = norm_budget.get("max_cells_estimate")
    initial_nominal_cells = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in candidates)
    coarsen_actions: List[str] = []
    cell_cap_exceeded = False
    cell_cap_satisfied_after_degrade = True
    if max_cap is not None and candidates and initial_nominal_cells > max_cap:
        cell_cap_exceeded = True
        # coarsen non-user-declared boxes up to max factor
        for b in candidates:
            b["_orig_h_m"] = b["target_cell_size"]["h_m"]
        for factor in (1.25, 1.5, 2.0):
            changed_any = False
            for b in candidates:
                if b["source"] in ("user_declared", "template"):
                    continue
                orig_h = b.get("_orig_h_m", b["target_cell_size"]["h_m"])
                new_h = orig_h * factor
                if D_usable is not None:
                    new_h = min(new_h, float(norm_options["max_cell_over_D"]) * D_usable)
                cur_h = b["target_cell_size"]["h_m"]
                if new_h > cur_h + 1e-15:
                    changed_any = True
                    _update_box_cell_size(b, new_h, D_usable,
                                          coarsened_from_m=b["target_cell_size"].get("original_h_m", orig_h))
                    if "original_h_m" not in b["target_cell_size"]:
                        b["target_cell_size"]["original_h_m"] = orig_h
            if not changed_any:
                continue
            est_now = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in candidates)
            if est_now <= max_cap:
                msg = (f"budget.max_cells_estimate={max_cap:g} exceeded by nominal fill {initial_nominal_cells:.6g}; "
                       f"non-user target cell sizes coarsened by factor {factor:g} to reach nominal fill {est_now:.6g} "
                       "(order-of-magnitude only; requires confirmation)")
                coarsen_actions.append(msg)
                add_warning(msg)
                break
            else:
                coarsen_actions.append(
                    f"coarsened non-user target cell sizes by factor {factor:g}: nominal fill now {est_now:.6g} "
                    f"(still above cap {max_cap:g})"
                )
        est_now = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in candidates)
        # drop lowest-priority boxes until under cap
        while candidates and est_now > max_cap:
            b = candidates.pop()
            msg = (f"box '{b['name']}' ({b['role']}) withheld: nominal uniform-fill estimate {est_now:.6g} "
                   f"exceeds budget.max_cells_estimate={max_cap:g} even after allowed coarsening; "
                   "not generated beyond the cell budget")
            withheld.append({
                "role": b["role"], "feature_id": b.get("feature_id"), "source": b["source"],
                "confidence": b["confidence"], "code": "Q_BUDGET_CELL_CAP", "reason": msg,
            })
            degrade_actions.append(msg)
            est_now = sum(x["budget_estimate"]["uniform_fill_cells_order"] for x in candidates)
        for b in candidates:
            b.pop("_orig_h_m", None)
        final_est = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in candidates)
        cell_cap_satisfied_after_degrade = bool(final_est <= max_cap)
        add_question("Q_BUDGET_CELL_CAP", "warning",
                     f"nominal uniform-fill estimate exceeded budget.max_cells_estimate={max_cap:g} "
                     f"(initial {initial_nominal_cells:.6g}, final {final_est:.6g}); "
                     "boxes were coarsened/dropped or withheld as recorded; estimates are not guarantees",
                     fields=["budget.max_cells_estimate"])
        for m in coarsen_actions:
            add_warning(m)
        for m in degrade_actions:
            add_warning(m)

    for b in candidates:
        b.pop("_orig_h_m", None)

    # ---- final budget summary ----------------------------------------------
    final_nominal = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in candidates)
    final_vol_m3 = sum(b["geometry_box"]["length_m"]["axial"] * b["geometry_box"]["length_m"]["e1"]
                       * b["geometry_box"]["length_m"]["e2"] for b in candidates)
    vol_D3 = None
    if D_usable is not None:
        vol_D3 = float(final_vol_m3 / (D_usable ** 3))
    budget_warning: Optional[str] = None
    warn_cells = norm_budget.get("warn_cells_estimate")
    if candidates and warn_cells is not None and final_nominal > warn_cells:
        budget_warning = (
            f"nominal uniform-fill estimate {final_nominal:.6g} cells exceeds soft threshold {warn_cells:g}; "
            "this is an order-of-magnitude upper-fill hint only (excludes body exclusion, growth/transition "
            "layers and mesher behaviour), not a measured count or guarantee; coarsen h, split into smaller "
            "lobes/boxes or disable boxes before any real meshing"
        )
        add_warning(budget_warning)
    final_boxes = candidates
    budget_summary = {
        "limits": {
            "max_boxes": max_boxes,
            "max_cells_estimate": max_cap,
            "warn_cells_estimate": warn_cells,
            "d_tolerance_rel": float(norm_budget["d_tolerance_rel"]),
            "d_range_m": norm_budget.get("d_range_m"),
        },
        "box_count": len(final_boxes),
        "sum_box_volume_m3": float(final_vol_m3),
        "sum_box_volume_D3": vol_D3,
        "nominal_cells_order": float(final_nominal),
        "initial_nominal_cells_order_before_budget_degrade": float(initial_nominal_cells),
        "method": "sum over boxes of (L_axial * L_e1 * L_e2) / h_m^3",
        "assumptions": [
            "uniform fill of each geometry box at its suggested target cell size h_m",
            "ignores body exclusion, size-field growth/transition, boundary layers, prism/tet layers",
            "order-of-magnitude estimate only; not measured and not a cell-count guarantee",
        ],
        "within_limits": bool((max_cap is None) or (final_nominal <= max_cap)),
        "max_boxes_trimmed": bool(len(withheld) > 0 and any(w.get("code") == "Q_BUDGET_MAX_BOXES" for w in withheld)),
        "cell_cap_exceeded": bool(cell_cap_exceeded),
        "cell_cap_satisfied_after_degrade": bool(cell_cap_satisfied_after_degrade) if cell_cap_exceeded else True,
        "degrade_actions": list(degrade_actions + coarsen_actions),
        "budget_warning": budget_warning,
        "by_box": [
            {"id": b["name"], "role": b["role"],
             "nominal_cells_order": float(b["budget_estimate"]["uniform_fill_cells_order"])}
            for b in final_boxes
        ],
        "note": "no cell count was measured; no mesher or solver was invoked",
    }

    # ---- optional hints (advisory only) ------------------------------------
    optional_hints: Dict[str, Any] = {}
    if D_usable is not None:
        optional_hints["background_scale"] = {
            "status": "advisory_hint_only_not_executable",
            "executable": False,
            "validated": False,
            "source": "auto_inference",
            "confidence": "low",
            "D_m": float(D_usable),
            "farfield_cell_size_hint": {
                "formula": "4.4 * D (legacy baseline hint, not a validated farfield size)",
                "k_farfield": 4.4,
                "h_m": float(4.4 * D_usable),
                "h_over_D": 4.4,
            },
            "surface_curvature_proximity_hint": {
                "min_over_D": 0.04,
                "max_over_D": 0.24,
                "growth_rate": 1.2,
                "curvature_normal_angle_deg": 18.0,
                "cells_per_gap": 3.0,
                "wrap_ratio": 0.6667,
                "note": "legacy M2 baseline candidate only; not executed, not solver-validated",
            },
            "note": "background/sizing values are unvalidated hints only; no meshing task or sizing command is generated",
        }
    else:
        optional_hints["background_scale"] = {
            "status": "withheld_no_usable_D",
            "executable": False,
            "validated": False,
            "source": "auto_inference",
            "confidence": "unknown",
            "note": "no usable reference D; background scale hints withheld instead of guessing",
        }

    wake_advised = [b for b in final_boxes if b["role"] == "wake"]
    if not norm_options["allow_wake"]:
        wake_hint = {"status": "disabled_by_options", "box_id": None,
                     "note": "wake advisory suggestion disabled by options.allow_wake=False"}
    elif wake_advised:
        wake_hint = {
            "status": "advisory_hint_only_not_executable",
            "box_id": wake_advised[0]["name"],
            "flow": _json_safe(flow_info),
            "warning": ("purely geometric D-scaled wake strip suggestion; wake physics, width/length fidelity and "
                        "solver mesh quality are NOT validated"),
        }
    else:
        reasons = [w["reason"] for w in withheld if w.get("role") == "wake"]
        wake_hint = {
            "status": "withheld",
            "box_id": None,
            "flow": _json_safe(flow_info),
            "reason": reasons[-1] if reasons else "wake box not generated (auto boxes blocked or insufficient anchors)",
        }
    optional_hints["wake"] = wake_hint
    optional_hints["boundary_layer"] = {
        "status": "advisory_requires_flow_conditions_not_executable",
        "executable": False,
        "validated": False,
        "source": "auto_inference",
        "confidence": "low",
        "first_height_m": None,
        "first_height_is_not_D_scaled": True,
        "diagnostic_layers_hint": 6,
        "rate_hint": 1.15,
        "requires": ["target_y_plus", "mach", "reynolds_or_velocity_density_viscosity",
                     "wall_temperature", "turbulence_model"],
        "scope_note": "P0-G geometry semantics gives body/wing feature ranges, not wall zone names; "
                      "per-component BL scoping is not derived here",
        "note": ("BL first height must come from y+/flow-property estimates and post-solve y+ checks, not D; "
                 "not computed here; BL mesh quality has not been validated and is NOT guaranteed; "
                 "no BL task/command is generated"),
    }

    # ---- fill axial partition coverage from final boxes --------------------
    for ch in axial_chunks:
        covered: List[str] = []
        if ch["kind"] == "tail_base":
            covered = [b["name"] for b in final_boxes if b["role"] == "tail_base"]
        elif ch["kind"] in ("nose", "tail_cone"):
            covered = [b["name"] for b in final_boxes if b["role"] == ch["kind"]]
        elif ch["kind"] == "mid_body":
            a, bnd = ch["axial_range_m"]
            for b in final_boxes:
                if b["role"] != "mid_body":
                    continue
                ba0, ba1 = b["geometry_box"]["axial_range_m"]
                if min(ba1, bnd) - max(ba0, a) > 1e-9:
                    covered.append(b["name"])
        ch["covered_by_box_ids"] = covered
        ch["covered_by_advisory_box"] = bool(covered)

    # ---- explicit explanation when no advisory box can be produced ---------
    if not final_boxes:
        reason = ("no candidate advisory boxes were produced: no usable nose/wing/tail/body features "
                  "were found, no valid user_declared.boxes were supplied, and wake suggestions were "
                  "disabled or had no flow/anchor (not guessed)")
        if not any(w.get("code") == "Q_NO_CANDIDATE_REGIONS" for w in withheld):
            withheld.append({
                "role": "none", "feature_id": None, "source": "advisory_engine",
                "confidence": "unknown", "code": "Q_NO_CANDIDATE_REGIONS", "reason": reason,
            })
        if not any(q["code"] == "Q_NO_CANDIDATE_REGIONS" for q in questions):
            add_question("Q_NO_CANDIDATE_REGIONS", "block",
                         "no advisory boxes were generated: geometry_semantics supplies no usable supported "
                         "features (or only empty feature lists) and no valid user_declared.boxes were given; "
                         "supply/confirm segments/feature regions or explicit user_declared.boxes",
                         fields=["segments_or_wing_groups", "user_declared.boxes"])

    # ---- status / final payload --------------------------------------------
    status = STATUS_ADVISORY if final_boxes else STATUS_WITHHELD
    needs_input_out = [x for x in needs_input if x]
    partial = bool(final_boxes and (withheld or questions))
    result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "module_version": MODULE_VERSION,
        "kind": "route_a_refinement_advice",
        "status": status,
        "advisory_only": True,
        "executable": False,
        "confirmed": False,
        "mesh_recipe": False,
        "quality_validated": False,
        "partial": partial,
        "validation": {
            "mesher_invoked": False,
            "solver_quality_checked": False,
            "cells_count_measured": False,
            "quality_guaranteed": False,
            "cell_count_guaranteed": False,
            "note": "offline advisory prototype; no Fluent/SpaceClaim/FTM/mesher/solver was invoked",
        },
        "priority_order": list(PRIORITY_ORDER),
        "note": ("Advisory-only suggestion layer: boxes are unconfirmed geometry/cell-size hints, "
                 "NOT an executable mesh plan, NOT Fluent TUI/FTM/SpaceClaim commands, NOT YAML, and NOT "
                 "validated for mesh quality or cell counts. Review/confirm before any downstream use."),
        "inputs": {
            "geometry_semantics_supplied": bool(geometry_semantics is not None),
            "user_declared_supplied": bool(user_declared is not None),
            "budget_supplied": bool(budget is not None),
            "options_supplied": bool(options is not None),
            "d_ref_m_supplied": bool(d_ref_m is not None),
            "flow_supplied": bool(flow is not None),
            "budget": _json_safe({k: norm_budget[k] for k in sorted(norm_budget.keys())}),
            "options": _json_safe({k: norm_options[k] for k in sorted(norm_options.keys())}),
        },
        "reference": {
            "D_m": float(D) if D is not None else None,
            "D_usable_for_scaling": bool(D_usable is not None),
            "D_source": D_source,
            "D_confidence": D_conf,
            "D_evidence": _json_safe(D_evidence),
            "D_auto_geometry_m": float(d_geo) if d_geo is not None else None,
            "D_auto_confidence": d_geo_conf,
            "D_out_of_range": bool(D_out_of_range),
            "D_units_note": ("D is taken in metres exactly as supplied by geometry_semantics/user_declared; "
                             "unitless source formats (e.g. STL) depend on caller-declared input units "
                             "and are not re-verified or rescaled by this module"),
            "L_m": float(L_m) if L_m is not None else None,
            "L_source": L_source,
            "L_over_D": L_over_D,
            "D_over_L": D_over_L,
            "slenderness": {
                "L_over_D": L_over_D,
                "threshold": slender_threshold,
                "is_slender": is_slender,
                "segmentation_recommended": is_slender,
                "max_midbody_chunk_D": float(norm_options["midbody_chunk_max_D"]),
                "note": ("slender-body guidance: no single advisory box is allowed to enclose the whole body; "
                         "nose/base/wing boxes are local, long mid-body regions are listed as <=max chunk chunks "
                         "and only get optional boxes when options.include_midbody_boxes=True"),
            },
            "axis": (_json_safe({
                "origin_m": axis["origin_m"], "direction": axis["direction"],
                "source": axis["source"], "confidence": axis["confidence"],
                "evidence": axis["evidence"],
            }) if axis is not None and u_axis is not None and e1 is not None and e2 is not None else None),
            "transverse_basis": ({"e1": list(e1), "e2": list(e2)} if e1 is not None and e2 is not None else None),
            "body_span_m": ([float(x) for x in body_span] if body_span is not None else None),
            "body_span_source": body_span_source,
            "body_span_D": ([float(body_span[0] / D_usable), float(body_span[1] / D_usable)]
                            if body_span is not None and D_usable is not None else None),
            "flow": _json_safe(flow_info),
            "layout_family": _json_safe(geo.get("layout_family")) if geo else None,
            "layout_family_source": _json_safe(geo.get("layout_family_source")) if geo else None,
            "layout_confidence": (_confidence(geo.get("layout_confidence"))
                                  if geo and "layout_confidence" in geo else None),
        },
        "upstream": upstream,
        "boxes": final_boxes,
        "axial_partition": {
            "description": ("advisory axial decomposition derived only from geometry_semantics body segments; "
                            "slender bodies are chunked (mid_body <= max_midbody_chunk_D) so no single box spans "
                            "the entire body; empty covered_by_box_ids means no local box is suggested for that chunk"),
            "is_slender": is_slender,
            "L_over_D": L_over_D,
            "chunks": axial_chunks,
        },
        "withheld": withheld,
        "questions": questions,
        "needs_input": needs_input_out,
        "warnings": warnings,
        "conflicts": conflicts,
        "budget": budget_summary,
        "optional_hints": optional_hints,
        "assumptions": [
            "geometry_semantics D, axis and segments are treated as advisory evidence scaled in metres; "
            "D/units come from the upstream semantics/caller declaration and are not inferred or rescaled here",
            "box geometry uses the body-axis frame (origin_m, direction u, deterministic transverse basis e1/e2) unless frame='flow_axis'",
            "D multiples (length_D, axial_range_D, h_over_D) are relative to the reference D in reference.D_m",
            "target cell sizes are suggested initial BOI-type box interior maximum sizes, not box dimensions and not validated",
            "cell-count numbers are uniform-fill order-of-magnitude estimates, not measurements or guarantees",
            "user_declared values and feature hints take priority over automatic geometry semantics but remain unconfirmed",
        ],
        "limitations": [
            "advisory-only prototype; not connected to the route-B main chain and not an executable mesh plan",
            "no Fluent/SpaceClaim/FTM/mesher/solver was invoked; quality, y+, wake accuracy and cell counts are unverified",
            "no per-edge/per-face/named-zone feature sizing, no high-fidelity wake layers or AMR; wake strip is a single coarse D-scaled box",
            "boundary-layer first height is not D-derived and is left unset; no physical y+ or BL quality claim",
            "non-axis-aligned flow wake boxes are expressed in a flow-aligned frame and their placement/rotation in a real mesher is unverified",
            "single merged wall zone means per-component BL/mesh partitioning is not derived here",
            "slender-body axial chunks and optional mid-body boxes are not validated against prism/tet transition quality",
            "unitless geometry inputs (e.g. STL) carry no unit metadata: D/units follow the caller-declared units "
            "used for geometry_semantics and should be confirmed before any engineering use",
        ],
        "not_generated": [
            "Fluent TUI commands", "FTM task/field settings", "SpaceClaim operations",
            "YAML mesh recipe", "executable mesh plan", "boundary layer task parameters",
        ],
    }
    # canonical deterministic hash (exclude the hash itself)
    result["advice_sha256"] = hashlib.sha256(_canonical_json(result).encode("utf-8")).hexdigest()
    return result


def _axis_dict(origin: Optional[Sequence[float]], u: Optional[Sequence[float]],
               e1: Optional[Sequence[float]], e2: Optional[Sequence[float]],
               axis_obj: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "origin_m": [float(x) for x in origin],
        "direction": [float(x) for x in u],
        "e1": [float(x) for x in e1],
        "e2": [float(x) for x in e2],
        "source": axis_obj.get("source"),
        "confidence": axis_obj.get("confidence"),
    }


def _vec3_range(value: Any) -> List[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 2:
        raise _InputError("bbox range must be [min, max]")
    a = _finite(value[0], "bbox min")
    b = _finite(value[1], "bbox max")
    if b < a:
        raise _InputError("bbox range max < min")
    if abs(a) > INPUT_COORD_LIMIT_M or abs(b) > INPUT_COORD_LIMIT_M or (b - a) > INPUT_EXTENT_LIMIT_M:
        raise _InputError("bbox range is outside supported coordinate/extent limits")
    return [a, b]


def _make_box(*, name: str, role: str, source: str, confidence: str,
              evidence: Any, reason: str, frame: str,
              axis: Mapping[str, Any], a0: float, a1: float,
              c1: float, c2: float, h1: float, h2: float,
              h_m: float, h_over_D: Optional[float], D: Optional[float],
              extra: Optional[Mapping[str, Any]] = None,
              frame_origin_override: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    def _g(value: Any, label: str, code: str = "Q_BOX_GEOMETRY_INVALID") -> float:
        out = _real(value)
        if out is None:
            raise _InputError(f"{label} must be a finite real number, got {_label_of(value)}", code=code)
        return float(out)

    # ---- explicit scale/geometry validation before any arithmetic --------
    a0 = _g(a0, "box a0")
    a1 = _g(a1, "box a1")
    c1 = _g(c1, "box c1")
    c2 = _g(c2, "box c2")
    h1 = _g(h1, "box h1")
    h2 = _g(h2, "box h2")
    h_m = _g(h_m, "target cell size h_m", "Q_BOX_SCALE_INVALID")
    if not (MIN_TARGET_CELL_M <= h_m <= MAX_TARGET_CELL_M):
        raise _InputError(
            f"target cell size h_m={h_m!r} m is outside the supported advisory range "
            f"[{MIN_TARGET_CELL_M:g}, {MAX_TARGET_CELL_M:g}] m", code="Q_BOX_SCALE_INVALID")
    if h_over_D is not None:
        h_over_D = _g(h_over_D, "target h_over_D", "Q_BOX_SCALE_INVALID")
    if not (MIN_EXTENT_M <= h1 <= BOX_EXTENT_LIMIT_M and MIN_EXTENT_M <= h2 <= BOX_EXTENT_LIMIT_M):
        raise _InputError(
            f"transverse half extents ({h1!r}, {h2!r}) m are outside the supported range "
            f"[{MIN_EXTENT_M:g}, {BOX_EXTENT_LIMIT_M:g}] m", code="Q_BOX_GEOMETRY_INVALID")
    if (abs(a0) > BOX_CENTER_LIMIT_M or abs(a1) > BOX_CENTER_LIMIT_M
            or abs(c1) > BOX_CENTER_LIMIT_M or abs(c2) > BOX_CENTER_LIMIT_M):
        raise _InputError(
            f"box axial/transverse coordinates are outside supported limits (+/-{BOX_CENTER_LIMIT_M:g} m)",
            code="Q_BOX_GEOMETRY_INVALID")
    origin = list(frame_origin_override) if frame_origin_override is not None else list(axis["origin_m"])
    u = list(axis["direction"])
    e1 = list(axis["e1"])
    e2 = list(axis["e2"])
    lx = float(a1 - a0)
    ly = float(2.0 * h1)
    lz = float(2.0 * h2)
    if not (MIN_EXTENT_M <= lx <= BOX_EXTENT_LIMIT_M
            and MIN_EXTENT_M <= ly <= BOX_EXTENT_LIMIT_M
            and MIN_EXTENT_M <= lz <= BOX_EXTENT_LIMIT_M):
        raise _InputError(
            f"box lengths (axial={lx!r}, e1={ly!r}, e2={lz!r}) m are outside the supported range "
            f"[{MIN_EXTENT_M:g}, {BOX_EXTENT_LIMIT_M:g}] m", code="Q_BOX_GEOMETRY_INVALID")
    ac = 0.5 * (a0 + a1)
    center = _point(origin, u, e1, e2, ac, c1, c2)
    if any((_real(v) is None or abs(float(v)) > BOX_CENTER_LIMIT_M) for v in center):
        raise _InputError(
            f"derived box centre is non-finite or outside supported coordinate range +/-{BOX_CENTER_LIMIT_M:g} m",
            code="Q_BOX_GEOMETRY_INVALID")
    D_val = float(D) if D is not None else None
    if D_val is not None and (not math.isfinite(D_val) or D_val <= 0.0):
        raise _InputError(f"box reference D={D!r} is not a positive finite number", code="Q_BOX_GEOMETRY_INVALID")
    axial_D = [float(a0 / D_val), float(a1 / D_val)] if D_val is not None and D_val > 0 else None
    half_D = {"e1": float(h1 / D_val), "e2": float(h2 / D_val)} if D_val is not None and D_val > 0 else None
    length_D = ({"axial": float(lx / D_val), "e1": float(ly / D_val), "e2": float(lz / D_val)}
                if D_val is not None and D_val > 0 else None)
    vol = lx * ly * lz
    h3 = h_m * h_m * h_m
    if not math.isfinite(vol) or vol <= 0.0:
        raise _InputError("box volume estimate is not finite/positive; box rejected", code="Q_BOX_GEOMETRY_INVALID")
    if not math.isfinite(h3) or h3 <= 0.0:
        raise _InputError("target cell size cube is not finite/positive; box rejected", code="Q_BOX_SCALE_INVALID")
    cells = vol / h3
    if not math.isfinite(cells) or cells <= 0.0:
        raise _InputError("nominal uniform-fill cell estimate is not finite/positive; box rejected",
                          code="Q_BOX_SCALE_INVALID")
    if cells > MAX_CELLS_ORDER_PER_BOX:
        raise _InputError(
            f"nominal uniform-fill estimate {cells:.6g} cells exceeds supported advisory sanity bound "
            f"{MAX_CELLS_ORDER_PER_BOX:g}; box rejected as absurd/out-of-budget",
            code="Q_BOX_SCALE_INVALID")
    box: Dict[str, Any] = {
        "id": name,
        "name": name,
        "role": role,
        "enabled": True,
        "status": BOX_STATUS,
        "advisory_only": True,
        "executable": False,
        "confirmed": False,
        "requires_confirmation": True,
        "source": source,
        "confidence": confidence,
        "evidence": _json_safe(evidence),
        "reason": reason,
        "frame": frame,
        "geometry_box": {
            "note": "GEOMETRY ENVELOPE size/extents only; NOT the target cell size",
            "axial_range_m": [float(a0), float(a1)],
            "axial_range_D": axial_D,
            "transverse_center_m": [float(c1), float(c2)],
            "transverse_half_extent_m": {"e1": float(h1), "e2": float(h2)},
            "transverse_half_extent_D": half_D,
            "length_m": {"axial": lx, "e1": ly, "e2": lz},
            "length_D": length_D,
            "center_m": center,
            "axes": {
                "x": [float(v) for v in u],
                "e1": [float(v) for v in e1],
                "e2": [float(v) for v in e2],
            },
        },
        "target_cell_size": {
            "note": ("suggested maximum cell size INSIDE the box (mesh scale), NOT the box geometry size; "
                     "unvalidated advisory hint"),
            "h_m": float(h_m),
            "h_over_D": (float(h_over_D) if h_over_D is not None
                         else (float(h_m / D_val) if D_val is not None and D_val > 0 else None)),
            "D_over_n": (float(D_val / h_m) if D_val is not None and D_val > 0 and h_m > 0 else None),
            "source": extra.get("target_cell_source") if extra and extra.get("target_cell_source") else "auto_inference",
        },
        "budget_estimate": {
            "uniform_fill_cells_order": cells,
            "formula": "L_axial * L_e1 * L_e2 / h_m^3",
            "not_a_guarantee": True,
            "note": ("uniform-fill order-of-magnitude estimate; ignores body exclusion, growth/transition layers "
                     "and mesher behaviour; NOT a measured count and NOT a cell-count guarantee"),
        },
    }
    if extra:
        for k, v in extra.items():
            if k not in box and k != "target_cell_source":
                box[k] = _json_safe(v)
    return box


def _update_box_cell_size(box: Dict[str, Any], new_h_m: float, D: Optional[float], *,
                          coarsened_from_m: float) -> None:
    cell = box["target_cell_size"]
    old = cell["h_m"]
    cell.setdefault("original_h_m", float(old))
    cell["h_m"] = float(new_h_m)
    cell["h_over_D"] = float(new_h_m / D) if D is not None and D > 0 else None
    cell["D_over_n"] = float(D / new_h_m) if D is not None and D > 0 and new_h_m > 0 else None
    cell["budget_adjusted"] = True
    cell["budget_coarsened_from_h_m"] = float(old)
    lx = box["geometry_box"]["length_m"]["axial"]
    ly = box["geometry_box"]["length_m"]["e1"]
    lz = box["geometry_box"]["length_m"]["e2"]
    new_cells = float((lx * ly * lz) / (new_h_m ** 3))
    box["budget_estimate"]["uniform_fill_cells_order"] = new_cells
    box["evidence"]["budget_coarsening"] = {
        "original_h_m": float(coarsened_from_m),
        "coarsened_h_m": float(new_h_m),
        "note": "target cell size coarsened to meet budget.max_cells_estimate; advisory only",
    }


__all__ = [
    "SCHEMA_VERSION",
    "MODULE_VERSION",
    "STATUS_ADVISORY",
    "STATUS_WITHHELD",
    "PRIORITY_ORDER",
    "DEFAULT_OPTIONS",
    "DEFAULT_BUDGET",
    "build_refinement_advice",
]
