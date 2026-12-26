"""Offline, dimensionless-first mesh budget estimator (prototype).

This module is **pure math / standard library only**.  It never launches a
mesher, solver, Fluent, Prime, STAR-CCM+ or any subprocess and it never reads
or writes run data.  It answers one narrow question before meshing:

    "Given a handful of flow and sizing inputs, roughly how many cells should
    the requested mesh contain, and how do I convert the default-diameter and
    target-y+ style inputs into consistent sizes?"

All physics uses SI internally.  Dimensionless ratios (``h/D``, ``y1/D``,
``BL_total/D``...) are returned alongside the SI values.  Missing or
contradictory inputs are reported in ``missing`` / ``warnings`` and the
affected quantity stays ``None``; nothing is silently invented.

The estimate is an **order-of-magnitude budgeting model**, not a mesh
generator benchmark, not a convergence claim and not a solver ETA.  Formulas
and assumptions are deliberately visible in the returned ``assumptions`` and
documented in ``data/scratch/mesh_budget_estimator/REPORT.md``.

CLI (optional)::

    python -m cfdautopipe.mesh_budget --example
    python -m cfdautopipe.mesh_budget --input spec.json --pretty
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCHEMA_VERSION = "cfdautopipe.mesh_budget.v1"

# Physical/mathematical model constants (documented defaults, never hidden).
_GAMMA_AIR = 1.4
_RGAS_AIR = 287.05
_CF_LAMINAR = 0.664
_CF_TURBULENT = 0.0592
_DELTA_LAMINAR_COEFF = 5.0
_DELTA_TURBULENT_COEFF = 0.37
_FILL_2D_TRI = math.sqrt(3.0) / 4.0      # equilateral triangle area / h^2
_FILL_3D_TET = math.sqrt(2.0) / 12.0     # regular tetrahedron volume / h^3
_GCI_MIN_R = 1.3
_GCI_DEFAULT_R = 1.4
_DEFAULT_BL_GROWTH = 1.2
_DEFAULT_FARFIELD_GROWTH = 1.2
_DEFAULT_ST_CYLINDER = 0.2
_DEFAULT_BAND_FRACTION = 0.35
_DEFAULT_BYTES_PER_CELL = 4000
_DEFAULT_NODES_PER_CELL = {"2D": 0.5, "3D": 0.2}
_FARFIELD_MAX_DEPTH = 9

_KNOWN_KEYS = {
    "geometry", "dimension", "D_m", "U_m_s", "rho_kg_m3", "mu_Pa_s",
    "nu_m2_s", "Re", "temperature_K", "pressure_Pa", "speed_of_sound_m_s",
    "gamma", "specific_gas_constant_J_kgK", "cp_J_kgK", "k_W_mK",
    "flow_regime", "laminar", "turbulence_model", "target_y_plus",
    "bl_x_over_D", "bl_layers", "bl_first_height_m",
    "bl_first_height_over_D", "bl_growth_rate", "bl_total_thickness_m",
    "bl_total_thickness_over_D", "curvature_angle_deg",
    "circumference_segments", "surface_perimeter_over_D", "wake_boi",
    "farfield_extent_D", "farfield_h_D", "farfield_h_m",
    "farfield_transition", "span_D", "span_h_D", "span_cells",
    "fill_factor", "nodes_per_cell", "band_fraction",
    "gci_refinement_ratio", "gci_refinement_ratio_basis",
    "strouhal", "transient", "steps_per_period",
    "memory_bytes_per_cell", "iterations",
    "seconds_per_million_cell_iterations",
}


# ---------------------------------------------------------------------------
# small numeric helpers
# ---------------------------------------------------------------------------
def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    return None


def _pos(value: Any) -> Optional[float]:
    f = _num(value)
    return f if (f is not None and f > 0) else None


def _pos_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer() and value > 0:
            return int(value)
        return None
    if isinstance(value, str) and value.strip().isdigit():
        n = int(value.strip())
        return n if n > 0 else None
    return None


def _sig(value: Optional[float], digits: int = 6) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    if f == 0:
        return 0.0
    return float(f"{f:.{digits}g}")


def _read_pos(m: Mapping[str, Any], key: str, missing: List[str],
              *, required: bool = False) -> Optional[float]:
    if key not in m or m[key] is None:
        if required:
            missing.append(key)
        return None
    value = _pos(m[key])
    if value is None:
        missing.append(f"{key} (必须为有限正数)")
    return value


def _read_pos_int(m: Mapping[str, Any], key: str, missing: List[str]) -> Optional[int]:
    if key not in m or m[key] is None:
        return None
    value = _pos_int(m[key])
    if value is None:
        missing.append(f"{key} (必须为正整数)")
    return value


def _rel_diff(a: float, b: float) -> float:
    denom = max(abs(a), abs(b), 1e-300)
    return abs(a - b) / denom


def _round_cells(value: Optional[float]) -> Optional[int]:
    if value is None:
        return None
    return max(0, int(round(value)))


# ---------------------------------------------------------------------------
# geometry helpers (areas / circle-rectangle intersections)
# ---------------------------------------------------------------------------
def _rect_intersection(a: Sequence[float], b: Sequence[float]) -> Optional[Tuple[float, float, float, float]]:
    x0, x1 = max(a[0], b[0]), min(a[1], b[1])
    y0, y1 = max(a[2], b[2]), min(a[3], b[3])
    return (x0, x1, y0, y1) if (x1 > x0 and y1 > y0) else None


def _simpson(f, a: float, b: float, fa: float, fm: float, fb: float) -> float:
    return (b - a) * (fa + 4.0 * fm + fb) / 6.0


def _adaptive_simpson(f, a: float, b: float, eps: float = 1e-10,
                      max_depth: int = 18) -> float:
    def rec(lo: float, hi: float, flo: float, fmid: float, fhi: float,
            whole: float, depth: int) -> float:
        mid = 0.5 * (lo + hi)
        lm = 0.5 * (lo + mid)
        rm = 0.5 * (mid + hi)
        flm, frm = f(lm), f(rm)
        left = _simpson(f, lo, mid, flo, flm, fmid)
        right = _simpson(f, mid, hi, fmid, frm, fhi)
        delta = left + right - whole
        if depth <= 0 or abs(delta) <= 15.0 * eps:
            return left + right + delta / 15.0
        return (rec(lo, mid, flo, flm, fmid, left, depth - 1)
                + rec(mid, hi, fmid, frm, fhi, right, depth - 1))

    mid = 0.5 * (a + b)
    fa, fm, fb = f(a), f(mid), f(b)
    whole = _simpson(f, a, b, fa, fm, fb)
    return rec(a, b, fa, fm, fb, whole, max_depth)


def _circle_rect_overlap(rect: Optional[Sequence[float]], radius: float) -> float:
    """Area of circle (centre origin) intersected with [x0,x1]×[y0,y1]."""
    if rect is None or radius <= 0:
        return 0.0
    x0, x1, y0, y1 = rect
    a, b = max(x0, -radius), min(x1, radius)
    if b <= a or y1 <= -radius or y0 >= radius:
        return 0.0

    def f(x: float) -> float:
        s = math.sqrt(max(0.0, radius * radius - x * x))
        return max(0.0, min(y1, s) - max(y0, -s))

    return max(0.0, _adaptive_simpson(f, a, b, eps=1e-9))


def _inside_rect(x: float, y: float, rect: Sequence[float]) -> bool:
    return rect[0] <= x <= rect[1] and rect[2] <= y <= rect[3]


def _dist_to_rect(x: float, y: float, rect: Sequence[float]) -> float:
    dx = max(rect[0] - x, 0.0, x - rect[1])
    dy = max(rect[2] - y, 0.0, y - rect[3])
    return math.hypot(dx, dy)


def _farfield_estimate(
    domain: Sequence[float],
    wake_rect: Optional[Sequence[float]],
    disc_radius: float,
    h_far_D: float,
    h_wake_D: Optional[float],
    fill: float,
    dim: int,
    span_D: Optional[float],
    transition: Mapping[str, Any],
) -> Tuple[Optional[int], Optional[int], Dict[str, Any]]:
    """Return (two_zone_cells, graded_cells, meta)."""
    x0, x1 = domain[0], domain[1]
    area = (x1 - x0) * (domain[3] - domain[2])
    if area <= 0 or h_far_D <= 0 or fill <= 0:
        return None, None, {"fluid_area_over_D2": None}

    wake_in_dom = _rect_intersection(wake_rect, domain) if wake_rect is not None else None
    wake_area = ((wake_in_dom[1] - wake_in_dom[0]) * (wake_in_dom[3] - wake_in_dom[2])
                 if wake_in_dom is not None else 0.0)
    triple = (_circle_rect_overlap(wake_in_dom, disc_radius)
              if (wake_in_dom is not None and disc_radius > 0) else 0.0)
    disc_area = _circle_rect_overlap(domain, disc_radius) if disc_radius > 0 else 0.0
    fluid_area = max(0.0, area - wake_area - disc_area + triple)
    scale = 1.0 if dim == 2 else (span_D if span_D is not None else None)
    if scale is None:
        return None, None, {"fluid_area_over_D2": _sig(fluid_area)}

    def cells(area_eff: float, h: float) -> float:
        if dim == 2:
            return area_eff / (fill * h * h)
        return area_eff * span_D / (fill * h * h * h)

    two_zone = cells(fluid_area, h_far_D)
    mode = str(transition.get("mode") or "graded")
    if (mode != "graded" or wake_rect is None or h_wake_D is None
            or h_wake_D >= h_far_D or fill <= 0):
        return two_zone, two_zone, {"fluid_area_over_D2": _sig(fluid_area)}

    g = float(transition.get("growth_rate") or _DEFAULT_FARFIELD_GROWTH)
    max_depth = _FARFIELD_MAX_DEPTH

    def density(x: float, y: float) -> Optional[float]:
        if disc_radius > 0 and x * x + y * y < disc_radius * disc_radius:
            return None
        if wake_rect is not None and _inside_rect(x, y, wake_rect):
            return None
        d_wake = _dist_to_rect(x, y, wake_rect) if wake_rect is not None else float("inf")
        d_disc = max(0.0, math.hypot(x, y) - disc_radius) if disc_radius > 0 else float("inf")
        d = min(d_wake, d_disc)
        h = min(h_far_D, h_wake_D + (g - 1.0) * d)
        return 1.0 / (fill * (h ** dim))

    def integrate(rx0: float, rx1: float, ry0: float, ry1: float,
                  depth: int) -> float:
        cx, cy = 0.5 * (rx0 + rx1), 0.5 * (ry0 + ry1)
        pts = ((cx, cy), (rx0, ry0), (rx1, ry0), (rx0, ry1), (rx1, ry1))
        vals = [density(px, py) for px, py in pts]
        present = [v for v in vals if v is not None]
        if not present:
            return 0.0
        if len(present) == 5:
            mn, mx = min(present), max(present)
            if mx <= 1.05 * mn or depth >= max_depth:
                return (rx1 - rx0) * (ry1 - ry0) * vals[0]
        if depth >= max_depth:
            v = vals[0] if vals[0] is not None else sum(present) / len(present)
            return (rx1 - rx0) * (ry1 - ry0) * v
        mx_ = 0.5 * (rx0 + rx1)
        my_ = 0.5 * (ry0 + ry1)
        return (integrate(rx0, mx_, ry0, my_, depth + 1)
                + integrate(mx_, rx1, ry0, my_, depth + 1)
                + integrate(rx0, mx_, my_, ry1, depth + 1)
                + integrate(mx_, rx1, my_, ry1, depth + 1))

    graded = integrate(x0, x1, domain[2], domain[3], 0) * (scale if scale is not None else 1.0)
    return two_zone, graded, {"fluid_area_over_D2": _sig(fluid_area)}


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------
def example_input() -> Dict[str, Any]:
    """The requested Re=100 cylinder budgeting example (offline only)."""
    return {
        "geometry": "cylinder",
        "dimension": "2D",
        "D_m": 1.0,
        "U_m_s": 1.0,
        "rho_kg_m3": 1.0,
        "mu_Pa_s": 0.01,
        "flow_regime": "laminar",
        "circumference_segments": 120,
        "curvature_angle_deg": 3.0,
        "bl_layers": 8,
        "bl_first_height_m": 0.004,
        "bl_growth_rate": 1.2,
        "wake_boi": {
            "x_min_D": 0.0, "x_max_D": 20.0,
            "y_half_D": 3.0, "h_over_D": 0.05,
        },
        "farfield_extent_D": {
            "x_min_D": -10.0, "x_max_D": 30.0,
            "y_min_D": -15.0, "y_max_D": 15.0,
        },
        "farfield_h_D": 1.0,
        "gci_refinement_ratio": 1.4,
    }


def _error_result(message: str) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "needs_input",
        "missing": [],
        "warnings": [message],
        "assumptions": [],
        "message": message,
        "dimensionless": {"Re": None},
        "si": {},
        "budget": {"cells": {"status": "unavailable", "estimate": None}},
    }


def estimate_mesh_budget(spec: Optional[Mapping[str, Any]] = None,
                         **overrides: Any) -> Dict[str, Any]:
    """Estimate an offline mesh budget from dimensionless-first inputs.

    ``spec`` is a mapping (or ``None``) and ``overrides`` are merged on top.
    All fields with unit suffixes are SI; ``*_over_D`` fields are ratios to
    the characteristic length ``D_m``.  The returned dict is JSON-safe and
    contains no local filesystem paths.
    """
    if spec is None:
        m: Dict[str, Any] = {}
    elif isinstance(spec, Mapping):
        m = dict(spec)
    else:
        return _error_result("输入必须是一个 JSON 对象（mapping）")
    m.update(overrides)

    missing: List[str] = []
    warnings: List[str] = []
    assumptions: List[str] = []

    unknown = sorted(k for k in m if k not in _KNOWN_KEYS)
    if unknown:
        warnings.append(f"[unknown_input_keys] 未识别输入键（已忽略）: {', '.join(unknown)}")

    # ---- geometry / dimension -------------------------------------------------
    geom_raw = m.get("geometry")
    if geom_raw is None:
        geometry = "cylinder"
        assumptions.append("geometry 未提供：按 cylinder 估算")
    else:
        geometry = str(geom_raw).strip().lower()
        if geometry not in ("cylinder", "airfoil", "general"):
            warnings.append(f"[geometry_unknown] geometry={geom_raw!r} 未识别，按 general 处理")
            geometry = "general"

    dim_raw = m.get("dimension")
    dim: Optional[int] = None
    dim_label: Optional[str] = None
    if dim_raw is None:
        missing.append("dimension")
    elif isinstance(dim_raw, str) and dim_raw.strip().lower() in ("2d", "2", "two"):
        dim, dim_label = 2, "2D"
    elif isinstance(dim_raw, str) and dim_raw.strip().lower() in ("3d", "3", "three"):
        dim, dim_label = 3, "3D"
    elif isinstance(dim_raw, (int, float)) and not isinstance(dim_raw, bool):
        if int(dim_raw) == dim_raw and int(dim_raw) in (2, 3):
            dim = int(dim_raw)
            dim_label = f"{dim}D"
        else:
            missing.append("dimension (必须为 2D 或 3D)")
    else:
        missing.append("dimension (必须为 2D 或 3D)")

    D = _read_pos(m, "D_m", missing, required=True)

    # ---- flow properties / closure -------------------------------------------
    U = _read_pos(m, "U_m_s", missing)
    rho = _read_pos(m, "rho_kg_m3", missing)
    mu_in = _read_pos(m, "mu_Pa_s", missing)
    nu_in = _read_pos(m, "nu_m2_s", missing)
    Re_in = _read_pos(m, "Re", missing)
    T = _read_pos(m, "temperature_K", missing)
    p = _read_pos(m, "pressure_Pa", missing)
    a_in = _read_pos(m, "speed_of_sound_m_s", missing)
    gamma_in = _read_pos(m, "gamma", missing)
    Rgas_in = _read_pos(m, "specific_gas_constant_J_kgK", missing)
    cp = _read_pos(m, "cp_J_kgK", missing)
    k_cond = _read_pos(m, "k_W_mK", missing)

    mu = mu_in
    nu = nu_in
    if mu is not None and rho is not None and nu is not None:
        nu_from_mu = mu / rho
        if _rel_diff(nu, nu_from_mu) > 0.05:
            warnings.append(
                f"[viscosity_inconsistent] nu={nu:g} m²/s 与 mu/rho={nu_from_mu:g} m²/s "
                f"相差 {_rel_diff(nu, nu_from_mu) * 100:.1f}%（采用显式 nu_m2_s）")
    if nu is None and mu is not None and rho is not None:
        nu = mu / rho
        assumptions.append("nu 由 mu/rho 推导")

    if U is None and Re_in is None:
        missing.append("U_m_s or Re")
    if D is not None and nu is None and U is not None and Re_in is not None:
        nu = U * D / Re_in
        assumptions.append("nu 由 U、D、Re 反推（未提供 nu/mu）")
    if U is None and D is not None and Re_in is not None and nu is not None:
        U = Re_in * nu / D
        assumptions.append("U 由来流 Re、D、nu 反推（未提供 U）")
    if D is not None and U is not None and nu is None and Re_in is None:
        missing.append("nu_m2_s (或 mu_Pa_s+rho_kg_m3，或 Re)")

    Re: Optional[float] = None
    if D is not None and U is not None and nu is not None:
        Re_calc = U * D / nu
        if Re_in is not None and _rel_diff(Re_calc, Re_in) > 0.05:
            warnings.append(
                f"[reynolds_mismatch] Re 输入={Re_in:g} 与 U·D/nu={Re_calc:g} "
                f"相差 {_rel_diff(Re_calc, Re_in) * 100:.1f}%（采用 U·D/nu）")
        Re = Re_calc
    elif Re_in is not None:
        Re = Re_in

    # Gas properties / Mach (only if temperature or sound speed is explicitly given).
    gamma_used = None
    Rgas_used = None
    sound_speed: Optional[float] = None
    if T is not None:
        gamma_used = gamma_in if gamma_in is not None else _GAMMA_AIR
        Rgas_used = Rgas_in if Rgas_in is not None else _RGAS_AIR
        if gamma_in is None:
            assumptions.append(f"gamma 未提供：按 {_GAMMA_AIR} 估算声速")
        if Rgas_in is None:
            assumptions.append(f"specific_gas_constant 未提供：按 {_RGAS_AIR} J/(kg·K) 估算声速")
        sound_speed = math.sqrt(gamma_used * Rgas_used * T)
        if a_in is not None and _rel_diff(sound_speed, a_in) > 0.05:
            warnings.append(
                f"[sound_speed_inconsistent] 给定声速 {a_in:g} m/s 与 sqrt(gamma·R·T)="
                f"{sound_speed:g} m/s 相差 {_rel_diff(sound_speed, a_in) * 100:.1f}%（采用显式声速）")
            sound_speed = a_in
    elif a_in is not None:
        sound_speed = a_in

    Ma = (U / sound_speed) if (U is not None and sound_speed not in (None, 0)) else None

    # Ideal-gas density when p and T are both provided.
    if p is not None and T is not None:
        Rg = Rgas_used if Rgas_used is not None else _RGAS_AIR
        rho_ig = p / (Rg * T)
        if rho is None:
            rho = rho_ig
            assumptions.append("rho 未提供：由理想气体 p/(R·T) 反推")
        elif _rel_diff(rho, rho_ig) > 0.10:
            warnings.append(
                f"[density_inconsistent_ideal_gas] rho={rho:g} kg/m³ 与 p/(R·T)="
                f"{rho_ig:g} kg/m³ 相差 {_rel_diff(rho, rho_ig) * 100:.1f}%")
    if mu is None and rho is not None and nu is not None:
        mu = rho * nu

    Pr = None
    Pe = None
    if cp is not None and k_cond is not None and mu is not None:
        Pr = cp * mu / k_cond
        if Re is not None:
            Pe = Re * Pr

    # ---- flow regime ---------------------------------------------------------
    regime: Optional[str] = None
    regime_raw = m.get("flow_regime")
    if regime_raw is not None:
        rs = str(regime_raw).strip().lower()
        if rs in ("laminar", "层流"):
            regime = "laminar"
        elif rs in ("turbulent", "湍流"):
            regime = "turbulent"
        else:
            missing.append("flow_regime (必须为 laminar 或 turbulent)")
    laminar_raw = m.get("laminar")
    if laminar_raw is not None and not isinstance(laminar_raw, bool):
        missing.append("laminar (必须为 bool)")
    elif isinstance(laminar_raw, bool):
        implied = "laminar" if laminar_raw else "turbulent"
        if regime is None:
            regime = implied
        elif regime != implied:
            warnings.append(
                f"[regime_conflict] laminar={laminar_raw} 与 flow_regime={regime!r} 矛盾（采用 flow_regime）")
    tm = m.get("turbulence_model")
    tm_s = str(tm).strip().lower() if tm is not None else ""
    if regime is None and tm_s:
        if tm_s in ("laminar",):
            regime = "laminar"
        elif tm_s not in ("none", "no", "off"):
            regime = "turbulent"
            assumptions.append(f"未给 flow_regime，按 turbulence_model={tm!r} 视为湍流")
    if regime == "laminar" and tm_s and tm_s not in ("laminar", "none", "no", "off"):
        warnings.append(f"[laminar_with_turbulence_model] 层流模式与 turbulence_model={tm!r} 不一致")
    if regime is None:
        warnings.append("[flow_regime_unspecified] 未给出层流/湍流；不套用 y+ 壁面模型")

    # ---- flat-plate boundary-layer order estimates ----------------------------
    x_over_D = _read_pos(m, "bl_x_over_D", missing)
    if x_over_D is None:
        x_over_D = 1.0
        if Re is not None:
            assumptions.append("bl_x_over_D 未提供：平板边界层初值取 x/D=1.0")
    delta_lam_D = None
    delta_turb_D = None
    Re_x = None
    if Re is not None and x_over_D is not None and x_over_D > 0:
        Re_x = Re * x_over_D
        if Re_x > 0:
            delta_lam_D = _DELTA_LAMINAR_COEFF * x_over_D / math.sqrt(Re_x)
            delta_turb_D = _DELTA_TURBULENT_COEFF * x_over_D / (Re_x ** 0.2)
            assumptions.append(
                "delta_laminar=5·x/sqrt(Re_x) 与 delta_turbulent=0.37·x/Re_x^0.2 "
                "是平板边界层量级初值，不是圆柱/翼型精确厚度")

    # ---- y+ / wall model ------------------------------------------------------
    target_y_in = _read_pos(m, "target_y_plus", missing)
    target_y_plus: Optional[float] = target_y_in
    target_y_source: Optional[str] = "input" if target_y_in is not None else None
    if target_y_plus is None and regime == "turbulent" and tm_s:
        try:
            from cfdautopipe.mesh_expert import default_target_y_plus
            target_y_plus, why_y = default_target_y_plus(tm)
            target_y_source = "turbulence_model_default"
            assumptions.append(f"target_y_plus 未提供：按 {tm!r} 的专家规则取 {target_y_plus:g}（{why_y}）")
        except Exception:  # pragma: no cover - defensive only
            target_y_plus = None

    wall_model: Dict[str, Any] = {
        "status": "not_applicable_laminar" if regime == "laminar" else "not_computed",
        "target_y_plus": target_y_plus,
        "target_y_plus_source": target_y_source,
        "Cf": None,
        "u_tau_m_s": None,
        "u_tau_over_U": None,
        "y1_from_y_plus_m": None,
        "y1_from_y_plus_over_D": None,
        "implied_y_plus_from_given_y1": None,
    }
    apply_wall_model = (regime == "turbulent"
                        or (regime is None and target_y_plus is not None))
    if regime == "laminar" and target_y_plus is not None:
        warnings.append(
            "[y_plus_ignored_laminar] 层流模式不套用 target_y_plus/y+ 首层公式；"
            "湍流参考量不写入层流设计")
    if apply_wall_model and U is not None and nu is not None and Re_x is not None and Re_x > 0:
        if regime is None:
            warnings.append("[regime_assumed_turbulent_for_yplus] 未声明流态但提供了 y+，按湍流平板近似计算")
        cf = _CF_TURBULENT / (Re_x ** 0.2)
        u_tau = U * math.sqrt(cf / 2.0)
        y1_from_yp = (target_y_plus * nu / u_tau) if target_y_plus is not None else None
        wall_model.update({
            "status": "estimated_flat_plate",
            "Cf": _sig(cf),
            "u_tau_m_s": _sig(u_tau),
            "u_tau_over_U": _sig(u_tau / U),
            "y1_from_y_plus_m": _sig(y1_from_yp),
            "y1_from_y_plus_over_D": (_sig(y1_from_yp / D) if (y1_from_yp is not None and D) else None),
            "formula": "Cf=0.0592/Re_x^0.2; u_tau=U·sqrt(Cf/2); y1=y+·nu/u_tau",
        })
        assumptions.append("Cf/u_tau 仅按湍流平板局部摩阻初值估算；y1 由目标 y+ 反推")

    # ---- BL design ------------------------------------------------------------
    layers = _read_pos_int(m, "bl_layers", missing)
    h1_m_in = _read_pos(m, "bl_first_height_m", missing)
    h1_D_in = _read_pos(m, "bl_first_height_over_D", missing)
    growth_in = _read_pos(m, "bl_growth_rate", missing)
    total_m_in = _read_pos(m, "bl_total_thickness_m", missing)
    total_D_in = _read_pos(m, "bl_total_thickness_over_D", missing)

    h1_from_input: Optional[float] = None
    h1_source: Optional[str] = None
    if h1_m_in is not None:
        h1_from_input = h1_m_in
        h1_source = "given_bl_first_height_m"
        if h1_D_in is not None and D is not None and _rel_diff(h1_m_in, h1_D_in * D) > 0.01:
            warnings.append(
                f"[bl_first_height_inconsistent] bl_first_height_m={h1_m_in:g} 与 "
                f"bl_first_height_over_D·D={h1_D_in * D:g} 不一致（采用 bl_first_height_m）")
    elif h1_D_in is not None and D is not None:
        h1_from_input = h1_D_in * D
        h1_source = "given_bl_first_height_over_D"

    y1_m = h1_from_input
    if y1_m is None and apply_wall_model and wall_model["y1_from_y_plus_m"] is not None:
        y1_m = float(wall_model["y1_from_y_plus_m"])
        h1_source = "target_y_plus_flat_plate"
    y1_D = (y1_m / D) if (y1_m is not None and D) else None

    if (apply_wall_model and h1_from_input is not None and U is not None and nu is not None
            and wall_model["u_tau_m_s"] is not None):
        u_tau = U * math.sqrt(float(wall_model["Cf"]) / 2.0)
        implied_yp = h1_from_input * u_tau / nu
        wall_model["implied_y_plus_from_given_y1"] = _sig(implied_yp)
        y1_target = wall_model["y1_from_y_plus_m"]
        if target_y_plus is not None and y1_target is not None and y1_target > 0:
            ratio = h1_from_input / float(y1_target)
            if ratio > 1.5 or ratio < 1.0 / 1.5:
                warnings.append(
                    f"[y1_vs_yplus_mismatch] 给定首层高度隐含 y+≈{implied_yp:.3g}，"
                    f"与目标 y+={target_y_plus:g} 相差 {ratio:.2f}×")

    g_design: Optional[float] = growth_in
    if g_design is None and layers is not None and y1_m is not None:
        g_design = _DEFAULT_BL_GROWTH
        assumptions.append(f"bl_growth_rate 未提供：公称初值取 {_DEFAULT_BL_GROWTH}")
    if g_design is not None:
        if g_design < 1.0:
            warnings.append(f"[bl_growth_below_1] bl_growth_rate={g_design:g} < 1（层厚递减）")
        elif g_design > 2.0:
            warnings.append(f"[bl_growth_above_2] bl_growth_rate={g_design:g} > 2（层厚增长过快）")

    bl_total_m: Optional[float] = None
    bl_total_source: Optional[str] = None
    if layers is not None and y1_m is not None and g_design is not None:
        if abs(g_design - 1.0) < 1e-12:
            bl_total_m = y1_m * layers
        else:
            bl_total_m = y1_m * (g_design ** layers - 1.0) / (g_design - 1.0)
        bl_total_source = "geometric_series_y1_growth_layers"

    total_given_m: Optional[float] = None
    if total_m_in is not None:
        total_given_m = total_m_in
        if total_D_in is not None and D is not None and _rel_diff(total_m_in, total_D_in * D) > 0.01:
            warnings.append(
                f"[bl_total_inconsistent] bl_total_thickness_m={total_m_in:g} 与 "
                f"bl_total_thickness_over_D·D={total_D_in * D:g} 不一致（采用 SI 值）")
    elif total_D_in is not None and D is not None:
        total_given_m = total_D_in * D

    if bl_total_m is None and total_given_m is not None:
        bl_total_m = total_given_m
        bl_total_source = "given_total_thickness"
    elif bl_total_m is not None and total_given_m is not None:
        if _rel_diff(bl_total_m, total_given_m) > 0.10:
            warnings.append(
                f"[bl_total_inconsistent] 给定 BL 总厚 {total_given_m:g} m 与层厚求和 "
                f"{bl_total_m:g} m 相差 {_rel_diff(bl_total_m, total_given_m) * 100:.1f}%（采用层厚求和）")

    if layers is not None and y1_m is None:
        missing.append("bl_first_height_m / bl_first_height_over_D (或湍流 target_y_plus)")
    if y1_m is not None and layers is None:
        missing.append("bl_layers")

    bl_requested = any(k in m and m.get(k) is not None for k in (
        "bl_layers", "bl_first_height_m", "bl_first_height_over_D",
        "bl_total_thickness_m", "bl_total_thickness_over_D", "bl_growth_rate"))
    bl_total_D = (bl_total_m / D) if (bl_total_m is not None and D) else None

    # ---- curvature / circumferential segments --------------------------------
    angle_in = _read_pos(m, "curvature_angle_deg", missing)
    segs = _read_pos_int(m, "circumference_segments", missing)
    perim_D_in = _read_pos(m, "surface_perimeter_over_D", missing)
    perimeter_D: Optional[float] = perim_D_in if perim_D_in is not None else (math.pi if geometry == "cylinder" else None)
    segs_used: Optional[int] = segs
    angle_used: Optional[float] = None
    if geometry == "cylinder":
        if angle_in is not None and segs is None:
            segs_used = max(1, int(math.ceil(360.0 / angle_in - 1e-9)))
            assumptions.append(f"由曲率角 {angle_in:g}° 反推圆周段数 N=ceil(360/Δθ)={segs_used}")
        if segs_used is not None:
            angle_from_n = 360.0 / segs_used
            if angle_in is not None:
                if abs(angle_from_n - angle_in) > max(1.0, 0.1 * angle_from_n):
                    warnings.append(
                        f"[curvature_inconsistent] {segs_used} 段对应 {angle_from_n:g}°/段，"
                        f"与给定曲率角 {angle_in:g}° 不一致（采用显式段数）")
            angle_used = angle_from_n if segs is not None or angle_in is None else angle_in
    else:
        if angle_in is not None and segs is None:
            warnings.append("[curvature_angle_only_for_circle] 非圆柱几何不能由曲率角唯一反推周长段数")
        if angle_in is not None and segs is not None:
            warnings.append("[curvature_angle_ignored_noncircular] 非圆柱几何的曲率角不用于周长段数换算")
        if segs_used is not None and perimeter_D is None:
            warnings.append("[surface_perimeter_missing] 非圆柱几何提供段数但缺 surface_perimeter_over_D，表面边长未知")

    surface_edge_D = (perimeter_D / segs_used) if (perimeter_D is not None and segs_used) else None
    surface_edge_m = (surface_edge_D * D) if (surface_edge_D is not None and D) else None
    if layers is not None and y1_m is not None and segs_used is None and dim in (2, 3):
        missing.append("circumference_segments (BL 单元计数需要圆周/边界段数)")

    # ---- 3D span --------------------------------------------------------------
    span_D = _read_pos(m, "span_D", missing)
    span_h_D = _read_pos(m, "span_h_D", missing)
    span_cells_in = _read_pos_int(m, "span_cells", missing)
    if dim == 2 and any(k in m and m.get(k) is not None for k in ("span_D", "span_h_D", "span_cells")):
        warnings.append("[span_ignored_2d] 2D 估算忽略 span_D/span_h_D/span_cells")
        span_D = span_h_D = span_cells_in = None
    n_span: Optional[int] = None
    if dim == 3:
        if span_D is None and "span_D" not in missing:
            missing.append("span_D")
        if span_cells_in is not None:
            n_span = span_cells_in
        elif span_D is not None and span_h_D is not None:
            n_span = max(1, int(math.ceil(span_D / span_h_D)))
        elif span_D is not None and surface_edge_D is not None:
            n_span = max(1, int(math.ceil(span_D / surface_edge_D)))
        if n_span is None and "span_cells" not in " ".join(missing):
            missing.append("span_cells or span_h_D (3D 展向离散)")
            assumptions.append("3D 展向按 span_cells 或 span_h_D（或圆周表面边长）均分估算")

    # ---- wake BOI -------------------------------------------------------------
    wake_raw = m.get("wake_boi")
    wake: Dict[str, Any] = {
        "status": "not_modeled", "cells": 0, "x_range_D": None, "y_half_D": None,
        "rect_area_over_D2": None, "fluid_area_over_D2": None, "h_over_D": None,
        "h_m": None, "model_cells_2d": None,
    }
    wake_rect: Optional[Tuple[float, float, float, float]] = None
    h_wake_D: Optional[float] = None
    wake_ready = True
    if wake_raw is None:
        assumptions.append("未提供 wake_boi：不单独建尾迹加密区，尾迹区域按远场尺寸计入")
    elif not isinstance(wake_raw, Mapping):
        missing.append("wake_boi (必须为对象)")
        wake["status"] = "invalid"
        wake_ready = False
    else:
        w = dict(wake_raw)
        w_unknown = sorted(k for k in w if k not in (
            "x_min_D", "x_max_D", "y_half_D", "h_over_D", "h_m"))
        if w_unknown:
            warnings.append(f"[unknown_wake_boi_keys] wake_boi 未识别键（已忽略）: {', '.join(w_unknown)}")
        wx0 = _num(w.get("x_min_D"))
        wx1 = _num(w.get("x_max_D"))
        wyh = _pos(w.get("y_half_D"))
        wh_D = _pos(w.get("h_over_D"))
        wh_m = _pos(w.get("h_m"))
        bad = False
        for key, present, ok in (
            ("x_min_D", "x_min_D" in w and w["x_min_D"] is not None, wx0 is not None),
            ("x_max_D", "x_max_D" in w and w["x_max_D"] is not None, wx1 is not None),
            ("y_half_D", "y_half_D" in w and w["y_half_D"] is not None, wyh is not None),
        ):
            if not ok:
                missing.append(f"wake_boi.{key}" + ("" if not present else " (无效值)"))
                bad = True
        if wh_D is None and wh_m is None:
            missing.append("wake_boi.h_over_D (或 wake_boi.h_m)")
            bad = True
        if not bad and wx0 is not None and wx1 is not None and wx1 <= wx0:
            missing.append("wake_boi.x_max_D (必须 > x_min_D)")
            bad = True
        if not bad:
            if wh_D is not None and wh_m is not None and D is not None:
                if _rel_diff(wh_D, wh_m / D) > 0.01:
                    warnings.append(
                        f"[wake_h_inconsistent] wake_boi.h_over_D={wh_D:g} 与 h_m/D={wh_m / D:g} 不一致"
                        "（采用 h_over_D）")
            if wh_D is None and wh_m is not None and D is not None:
                wh_D = wh_m / D
            if wh_D is not None:
                h_wake_D = wh_D
                wake_rect = (wx0, wx1, -wyh, wyh)
                wake.update({"x_range_D": [wx0, wx1], "y_half_D": wyh,
                             "h_over_D": _sig(wh_D), "h_m": _sig(wh_D * D) if D else None})
        if bad:
            wake["status"] = "invalid"
            wake_ready = False

    # ---- farfield -------------------------------------------------------------
    ff_raw = m.get("farfield_extent_D")
    ff: Dict[str, Any] = {
        "status": "invalid", "extent_D": None, "area_over_D2": None,
        "fluid_area_over_D2": None, "h_over_D": None, "h_m": None,
        "model": None, "growth_rate": None, "cells": None,
        "cells_model_estimates": {"two_zone": None, "graded": None},
    }
    domain: Optional[Tuple[float, float, float, float]] = None
    h_far_D = _read_pos(m, "farfield_h_D", missing)
    h_far_m_in = _read_pos(m, "farfield_h_m", missing)
    ff_ready = True
    if h_far_D is not None and h_far_m_in is not None and D is not None:
        if _rel_diff(h_far_D, h_far_m_in / D) > 0.01:
            warnings.append(
                f"[farfield_h_inconsistent] farfield_h_D={h_far_D:g} 与 farfield_h_m/D="
                f"{h_far_m_in / D:g} 不一致（采用 farfield_h_D）")
    if h_far_D is None and h_far_m_in is not None and D is not None:
        h_far_D = h_far_m_in / D
    if h_far_D is None:
        if h_far_m_in is None:
            missing.append("farfield_h_D (或 farfield_h_m)")
        ff_ready = False
        ff["status"] = "needs_input"

    if ff_raw is None:
        missing.append("farfield_extent_D")
        ff_ready = False
    elif not isinstance(ff_raw, Mapping):
        missing.append("farfield_extent_D (必须为对象)")
        ff_ready = False
    else:
        e = dict(ff_raw)
        allowed = {"x_min_D", "x_max_D", "y_min_D", "y_max_D",
                   "upstream_D", "downstream_D", "lateral_half_D"}
        e_unknown = sorted(k for k in e if k not in allowed)
        if e_unknown:
            warnings.append(f"[unknown_farfield_keys] farfield_extent_D 未识别键（已忽略）: {', '.join(e_unknown)}")
        if any(k in e for k in ("x_min_D", "x_max_D", "y_min_D", "y_max_D")):
            coords = [_num(e.get(k)) for k in ("x_min_D", "x_max_D", "y_min_D", "y_max_D")]
            if any(c is None for c in coords):
                for k in ("x_min_D", "x_max_D", "y_min_D", "y_max_D"):
                    if _num(e.get(k)) is None:
                        missing.append(f"farfield_extent_D.{k}")
                ff_ready = False
            else:
                xmn, xmx, ymn, ymx = coords  # type: ignore[misc]
                if xmx <= xmn or ymx <= ymn:
                    missing.append("farfield_extent_D (要求 x_max_D>x_min_D 且 y_max_D>y_min_D)")
                    ff_ready = False
                else:
                    domain = (xmn, xmx, ymn, ymx)
        elif any(k in e for k in ("upstream_D", "downstream_D", "lateral_half_D")):
            up = _pos(e.get("upstream_D"))
            down = _pos(e.get("downstream_D"))
            lat = _pos(e.get("lateral_half_D"))
            if up is None or down is None or lat is None:
                for k, v in (("upstream_D", up), ("downstream_D", down), ("lateral_half_D", lat)):
                    if v is None:
                        missing.append(f"farfield_extent_D.{k}")
                ff_ready = False
            else:
                domain = (-up, down, -lat, lat)
        else:
            missing.append("farfield_extent_D (需 x_min_D/x_max_D/y_min_D/y_max_D 或 upstream_D/downstream_D/lateral_half_D)")
            ff_ready = False

    transition_raw = m.get("farfield_transition")
    transition: Dict[str, Any] = {"mode": "graded", "growth_rate": _DEFAULT_FARFIELD_GROWTH}
    transition_given = transition_raw is not None
    if transition_given:
        if not isinstance(transition_raw, Mapping):
            missing.append("farfield_transition (必须为对象)")
            ff_ready = False
        else:
            tr = dict(transition_raw)
            t_unknown = sorted(k for k in tr if k not in ("mode", "growth_rate"))
            if t_unknown:
                warnings.append(f"[unknown_farfield_transition_keys] 未识别键（已忽略）: {', '.join(t_unknown)}")
            mode = str(tr.get("mode") or "graded").strip().lower()
            if mode not in ("graded", "two_zone"):
                missing.append("farfield_transition.mode (graded 或 two_zone)")
                ff_ready = False
            transition["mode"] = mode
            if mode == "graded":
                gr = tr.get("growth_rate")
                if gr is None:
                    transition["growth_rate"] = _DEFAULT_FARFIELD_GROWTH
                else:
                    grv = _pos(gr)
                    if grv is None or grv <= 1.0:
                        missing.append("farfield_transition.growth_rate (graded 需 > 1)")
                        ff_ready = False
                    else:
                        transition["growth_rate"] = grv
    else:
        assumptions.append(
            f"farfield_transition 未提供：默认 graded，增长率 {_DEFAULT_FARFIELD_GROWTH}；"
            "two_zone 始终同时给出作对照")

    fill_in = _read_pos(m, "fill_factor", missing)
    if fill_in is not None and fill_in > 1.0:
        missing.append("fill_factor (需在 (0,1] 内)")
    fill = fill_in if fill_in is not None else (_FILL_2D_TRI if dim != 3 else _FILL_3D_TET)
    if fill_in is None and dim in (2, 3):
        assumptions.append(
            f"fill_factor 缺省：{'√3/4（等边三角形）' if dim == 2 else '√2/12（正四面体）'} = {fill:.5g}")

    # near-body radius for exclusion / area partition
    R_body_D = 0.5 if geometry == "cylinder" else 0.0
    R_near_D = (R_body_D + (bl_total_D or 0.0)) if geometry == "cylinder" else 0.0

    wake_cells: Optional[int] = None
    wake_area_in_dom = 0.0
    triple_area = 0.0
    if wake_ready and wake_raw is not None and wake_rect is not None and h_wake_D is not None:
        if domain is not None:
            wake_in_dom = _rect_intersection(wake_rect, domain)
            if wake_in_dom is None:
                wake_area_in_dom = 0.0
            else:
                wake_area_in_dom = (wake_in_dom[1] - wake_in_dom[0]) * (wake_in_dom[3] - wake_in_dom[2])
            triple_area = (_circle_rect_overlap(wake_in_dom, R_near_D)
                           if (wake_in_dom is not None and R_near_D > 0) else 0.0)
            full_area = (wake_rect[1] - wake_rect[0]) * (wake_rect[3] - wake_rect[2])
            if wake_area_in_dom < full_area - 1e-9:
                warnings.append("[wake_outside_domain] wake_boi 部分超出远场域，仅计入域内部分")
        else:
            wake_in_dom = wake_rect
            wake_area_in_dom = (wake_rect[1] - wake_rect[0]) * (wake_rect[3] - wake_rect[2])
        wake_fluid = max(0.0, wake_area_in_dom - triple_area)
        wake.update({
            "status": "ok",
            "rect_area_over_D2": _sig((wake_rect[1] - wake_rect[0]) * (wake_rect[3] - wake_rect[2])),
            "fluid_area_over_D2": _sig(wake_fluid),
            "model_cells_2d": (_sig(wake_fluid / (fill * h_wake_D * h_wake_D))
                               if (fill > 0 and h_wake_D > 0) else None),
        })
        if dim == 2:
            wake_cells = _round_cells(wake_fluid / (fill * h_wake_D * h_wake_D)) if (fill > 0 and h_wake_D > 0) else None
        elif dim == 3 and span_D is not None:
            wake_cells = _round_cells(wake_fluid * span_D / (fill * h_wake_D ** 3)) if (fill > 0 and h_wake_D > 0) else None
        elif dim == 3:
            wake_cells = None
        wake["cells"] = wake_cells
        assumptions.append(
            "wake_boi 单元数 = BOI 流体面积（扣除近体圆盘重叠）/ (fill·h_wake^d)"
            + ("·span_D" if dim == 3 else ""))

    # farfield cells
    ff_cells: Optional[int] = None
    if (ff_ready and domain is not None and h_far_D is not None and dim in (2, 3)
            and fill > 0 and (dim == 2 or span_D is not None)):
        two, graded, meta = _farfield_estimate(
            domain, wake_rect if (wake_ready and wake_raw is not None) else None,
            R_near_D, h_far_D, h_wake_D,
            fill, dim, span_D, transition)
        ff["fluid_area_over_D2"] = meta.get("fluid_area_over_D2")
        ff["cells_model_estimates"] = {"two_zone": _round_cells(two), "graded": _round_cells(graded)}
        if transition.get("mode") == "graded" and two != graded:
            chosen = graded
        elif transition.get("mode") == "two_zone":
            chosen = two
        else:
            chosen = graded if graded is not None else two
        ff_cells = _round_cells(chosen)
        ff.update({
            "status": "ok",
            "extent_D": {"x_min_D": _sig(domain[0]), "x_max_D": _sig(domain[1]),
                         "y_min_D": _sig(domain[2]), "y_max_D": _sig(domain[3])},
            "area_over_D2": _sig((domain[1] - domain[0]) * (domain[3] - domain[2])),
            "h_over_D": _sig(h_far_D), "h_m": _sig(h_far_D * D) if D else None,
            "model": transition.get("mode"),
            "growth_rate": transition.get("growth_rate") if transition.get("mode") == "graded" else None,
            "cells": ff_cells,
        })
        if transition.get("mode") == "graded" and wake_rect is not None and h_wake_D is not None and h_wake_D < h_far_D:
            assumptions.append(
                "graded 远场尺寸场：h(d)=min(h_far, h_wake+(g-1)·d)，d 为到尾迹 BOI 或近体圆盘的距离；"
                "按四叉树数值积分，非网格器实际尺寸场")
    elif not ff_ready:
        ff["status"] = "needs_input"

    # ---- BL / surface cell counts --------------------------------------------
    bl_cells: Optional[int] = None
    bl_can_count = (layers is not None and y1_m is not None and segs_used is not None)
    if bl_can_count:
        if dim == 2:
            bl_cells = segs_used * layers  # type: ignore[operator]
        elif dim == 3 and n_span is not None:
            bl_cells = segs_used * layers * n_span  # type: ignore[operator]
    surface_cells: Optional[int] = None
    if segs_used is not None:
        if dim == 2:
            surface_cells = segs_used
        elif dim == 3 and n_span is not None:
            surface_cells = segs_used * n_span

    # ---- totals / budget ------------------------------------------------------
    total_ready = True
    if D is None or Re is None or dim is None:
        total_ready = False
    if not ff_ready or ff_cells is None:
        total_ready = False
    if wake_raw is not None and not wake_ready:
        total_ready = False
    if wake_raw is not None and wake_cells is None:
        total_ready = False
    if bl_requested and (bl_cells is None or len(missing) > 0 and any(
            s.startswith(("bl_", "span_cells or span_h_D")) for s in missing)):
        total_ready = False
    if bl_requested and bl_cells is None:
        total_ready = False

    total_cells: Optional[int] = None
    components: Dict[str, Optional[int]] = {
        "boundary_layer": bl_cells if bl_cells is not None else (0 if not bl_requested else None),
        "wake_boi": wake_cells if wake_cells is not None else (0 if wake_raw is None else None),
        "farfield": ff_cells,
    }
    if total_ready and all(v is not None for v in components.values()):
        total_cells = int(sum(v for v in components.values() if v is not None))

    band_fraction_in = _read_pos(m, "band_fraction", missing)
    if band_fraction_in is not None and band_fraction_in >= 1.0:
        missing.append("band_fraction (需在 (0,1) 内)")
        band_fraction_in = None
    band_fraction = band_fraction_in if band_fraction_in is not None else _DEFAULT_BAND_FRACTION
    assumptions.append(
        f"单元数区间为估算值 × (1±{band_fraction:g}) 的自定义启发式带宽，不是统计置信区间")

    nodes_per_cell_in = _read_pos(m, "nodes_per_cell", missing)
    if nodes_per_cell_in is not None and nodes_per_cell_in > 1.0:
        missing.append("nodes_per_cell (需在 (0,1] 内)")
        nodes_per_cell_in = None
    nodes_per_cell = (nodes_per_cell_in if nodes_per_cell_in is not None
                      else _DEFAULT_NODES_PER_CELL["3D" if dim == 3 else "2D"])
    if nodes_per_cell_in is None:
        assumptions.append(
            f"nodes_per_cell 缺省={nodes_per_cell:g}（{'2D 三角剖分 ~1:2' if dim != 3 else '3D 四面体 ~1:5，实际随网格器/边界效应变化'}）")

    cells_block: Dict[str, Any] = {
        "status": "ok" if total_cells is not None else ("partial" if any(v is not None for v in components.values()) else "unavailable"),
        "estimate": total_cells,
        "low": (max(0, int(round(total_cells * (1.0 - band_fraction)))) if total_cells is not None else None),
        "high": (int(round(total_cells * (1.0 + band_fraction))) if total_cells is not None else None),
        "band_fraction": band_fraction,
        "model": transition.get("mode") if ff_ready else None,
        "model_estimates": {
            "two_zone": ff.get("cells_model_estimates", {}).get("two_zone"),
            "graded": ff.get("cells_model_estimates", {}).get("graded"),
        },
        "components": components,
    }
    cells_block["model_estimates"]["total_two_zone"] = (
        int((components["boundary_layer"] or 0) + (components["wake_boi"] or 0) + ff["cells_model_estimates"]["two_zone"])
        if total_cells is not None and all(v is not None for v in components.values())
        and ff.get("cells_model_estimates", {}).get("two_zone") is not None else None)
    cells_block["model_estimates"]["total_graded"] = (
        int((components["boundary_layer"] or 0) + (components["wake_boi"] or 0) + ff["cells_model_estimates"]["graded"])
        if total_cells is not None and all(v is not None for v in components.values())
        and ff.get("cells_model_estimates", {}).get("graded") is not None else None)

    nodes_block: Dict[str, Any] = {
        "status": "ok" if total_cells is not None else "unknown",
        "nodes_per_cell": nodes_per_cell,
        "estimate": (max(1, int(round(total_cells * nodes_per_cell))) if total_cells is not None else None),
        "low": (max(1, int(round(cells_block["low"] * nodes_per_cell))) if total_cells is not None else None),
        "high": (max(1, int(round(cells_block["high"] * nodes_per_cell))) if total_cells is not None else None),
    }

    # memory (explicit-assumption rough estimate)
    bpc_in = _read_pos(m, "memory_bytes_per_cell", missing)
    bpc = bpc_in if bpc_in is not None else _DEFAULT_BYTES_PER_CELL
    if bpc_in is None:
        assumptions.append(
            f"内存粗估按 {_DEFAULT_BYTES_PER_CELL} bytes/cell 的显式占位假设；只含网格/场量级，"
            "不含求解器工作区、并行副本、导出缓冲；可用 memory_bytes_per_cell 覆盖")
    if total_cells is not None:
        mem_block: Dict[str, Any] = {
            "status": "rough_assumption_not_measured",
            "bytes_per_cell": bpc,
            "bytes_per_cell_source": "input" if bpc_in is not None else "default_assumption",
            "mesh_storage_gb": _sig(total_cells * bpc / 1e9),
            "range_gb": [_sig(total_cells * bpc * 0.5 / 1e9), _sig(total_cells * bpc * 2.0 / 1e9)],
            "is_eta_or_solver_memory_commitment": False,
        }
    else:
        mem_block = {"status": "unknown", "bytes_per_cell": bpc,
                     "mesh_storage_gb": None, "range_gb": None,
                     "reason": "缺少总单元数，无法粗估内存"}

    # runtime: never fabricated
    iterations = _read_pos_int(m, "iterations", missing)
    sec_per_mcell_iter = _read_pos(m, "seconds_per_million_cell_iterations", missing)
    if total_cells is not None and iterations is not None and sec_per_mcell_iter is not None:
        estimate_s = total_cells / 1e6 * sec_per_mcell_iter * iterations
        runtime_block: Dict[str, Any] = {
            "status": "explicit_assumption_only",
            "estimate_s": _sig(estimate_s),
            "units": "s",
            "assumptions": {
                "iterations": iterations,
                "seconds_per_million_cell_iterations": sec_per_mcell_iter,
            },
            "is_eta_commitment": False,
            "note": "按用户显式给出的每百万单元每迭代秒数线性估算；不是求解器实测 ETA",
        }
    else:
        missing_time = []
        if iterations is None:
            missing_time.append("iterations")
        if sec_per_mcell_iter is None:
            missing_time.append("seconds_per_million_cell_iterations")
        runtime_block = {
            "status": "unknown",
            "estimate_s": None,
            "is_eta_commitment": False,
            "reason": ("缺少 " + "、".join(missing_time) + "；不伪造 ETA，"
                       "需硬件/求解器标定或运行记录"),
        }

    # GCI three-level budget
    r_key_present = "gci_refinement_ratio" in m and m.get("gci_refinement_ratio") is not None
    r_in = _read_pos(m, "gci_refinement_ratio", missing)
    if r_in is not None:
        r: Optional[float] = r_in
    elif r_key_present:
        r = None
    else:
        r = _GCI_DEFAULT_R
        assumptions.append(f"gci_refinement_ratio 未提供：按 {_GCI_DEFAULT_R} 估算三档预算")
    basis_raw = m.get("gci_refinement_ratio_basis")
    basis = str(basis_raw).strip().lower() if basis_raw is not None else "size_ratio"
    if basis in ("size", "size_ratio", "h"):
        basis = "size_ratio"
    elif basis in ("cells", "cell_count", "cell_ratio", "n"):
        basis = "cell_ratio"
    else:
        missing.append("gci_refinement_ratio_basis (size_ratio 或 cell_ratio)")
        basis = "size_ratio"
    if basis_raw is None:
        assumptions.append("gci_refinement_ratio_basis 未提供：按线性尺寸比 r_h 处理")
    if r is not None and r < _GCI_MIN_R:
        warnings.append(
            f"[gci_refinement_ratio_below_1.3] gci_refinement_ratio={r:g} < {_GCI_MIN_R}；"
            "三档预算仍按该值给出，但 GCI 可观测性不满足常用下限")
    if basis == "size_ratio":
        cell_ratio = (r ** dim) if (r is not None and dim) else None
        h_ratio_levels = (r, 1.0, (1.0 / r) if r else None)
    else:
        cell_ratio = r
        h_ratio_levels = ((r ** (1.0 / dim)) if (r is not None and dim) else None,
                          1.0, (r ** (-1.0 / dim)) if (r is not None and dim) else None)
    gci_block: Dict[str, Any] = {
        "status": "ok" if (total_cells is not None and cell_ratio is not None) else "unknown",
        "basis": basis,
        "refinement_ratio": r,
        "cell_ratio_coarse_to_medium": _sig(cell_ratio),
        "levels": {"coarse": None, "medium": None, "fine": None},
        "note": ("三档网格预算：medium=当前 total 估算，coarse=medium/cell_ratio，"
                 "fine=medium·cell_ratio；仅网格量预算，不是 GCI 误差结果，GCI 需三套求解结果"),
    }
    if total_cells is not None and cell_ratio is not None and cell_ratio > 0:
        gci_block["levels"] = {
            "coarse": {"cells": max(1, int(round(total_cells / cell_ratio))),
                       "h_over_medium": _sig(h_ratio_levels[0]), "nodes": None},
            "medium": {"cells": int(total_cells), "h_over_medium": 1.0,
                       "nodes": nodes_block["estimate"]},
            "fine": {"cells": max(1, int(round(total_cells * cell_ratio))),
                     "h_over_medium": _sig(h_ratio_levels[2]), "nodes": None},
        }
        for lvl in ("coarse", "fine"):
            gci_block["levels"][lvl]["nodes"] = max(1, int(round(gci_block["levels"][lvl]["cells"] * nodes_per_cell)))

    # transient / shedding sampling notes
    st_in = _read_pos(m, "strouhal", missing)
    transient_flag = m.get("transient", False)
    if not isinstance(transient_flag, bool):
        warnings.append("[transient_invalid] transient 必须为 bool；按 False 处理")
        transient_flag = False
    st: Optional[float] = st_in
    st_source: Optional[str] = "input" if st_in is not None else None
    if st is None and geometry == "cylinder":
        st = _DEFAULT_ST_CYLINDER
        st_source = "assumed_generic_cylinder_default_0.2"
        assumptions.append(
            "Strouhal 未提供：按圆柱绕流通用缺省 St=0.2 估算周期/采样（仅量级提示，"
            "非本算例实测或三维/高 Re 通用值；可由 strouhal 输入覆盖）")
    transient: Dict[str, Any] = {
        "enabled": transient_flag,
        "status": "ok" if (st is not None and U is not None and D is not None) else "unknown",
        "strouhal": st,
        "strouhal_source": st_source,
        "strouhal_case_specific": bool(st_in is not None),
        "frequency_hz": None,
        "period_s": None,
        "omega_rad_s": None,
        "sampling": {},
    }
    if st is not None and U is not None and D is not None and st > 0 and U > 0 and D > 0:
        freq = st * U / D
        period = 1.0 / freq
        transient.update({
            "frequency_hz": _sig(freq),
            "period_s": _sig(period),
            "omega_rad_s": _sig(2.0 * math.pi * freq),
        })
        npp_in = _read_pos_int(m, "steps_per_period", missing)
        npp_list = [npp_in] if npp_in is not None else [100, 200]
        for npp in npp_list:
            dt_s = period / npp
            transient["sampling"][str(npp)] = {
                "steps_per_period": npp,
                "dt_s": _sig(dt_s),
                "dt_star": _sig(dt_s * U / D),
                "sample_rate_hz": _sig(npp * freq),
            }
        transient["note"] = (
            "每周期 100/200 步仅为瞬态采样起始参考（dt*=1/(St·N_pp)），"
            "不是时间步收敛判据或求解建议值；瞬态物理与时间推进格式需另行确认")
    elif transient_flag:
        transient["reason"] = "缺少 Strouhal 或 U/D，无法给出周期与采样提示"

    # ---- assemble -------------------------------------------------------------
    if "transient" in m and transient_flag and transient["status"] == "unknown":
        warnings.append("[transient_inputs_missing] 开启 transient 但缺 Strouhal/U/D，周期与采样未计算")

    status = "needs_input" if missing else ("warning" if warnings else "ok")
    if total_cells is not None:
        message = (
            f"离线网格预算（非实测）：总单元≈{total_cells:,}，区间 {cells_block['low']:,}–{cells_block['high']:,}，"
            f"节点≈{nodes_block['estimate']:,}；Re={Re:.4g}，{dim_label}，{regime or '未定流态'}；"
            "仅供预算初值，不是网格生成或求解精度承诺。")
    else:
        message = ("离线网格预算未完整确定：缺少或无效项见 missing；已返回可计算的物理/无量纲量，"
                   "未编造缺失值。")

    result: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "missing": missing,
        "warnings": warnings,
        "assumptions": assumptions,
        "message": message,
        "normalized_inputs": {
            "geometry": geometry, "dimension": dim_label,
            "D_m": _sig(D), "flow_regime": regime,
            "turbulence_model": str(tm) if tm is not None else None,
        },
        "dimensionless": {
            "Re": _sig(Re),
            "Re_x": _sig(Re_x),
            "x_over_D": _sig(x_over_D),
            "Ma": _sig(Ma),
            "Pr": _sig(Pr),
            "Pe": _sig(Pe),
            "flow_regime": regime,
            "delta_laminar_over_D": _sig(delta_lam_D),
            "delta_turbulent_over_D": _sig(delta_turb_D),
            "target_y_plus": target_y_plus,
            "y1_over_D": _sig(y1_D),
            "bl_total_thickness_over_D": _sig(bl_total_D),
            "circumference_segments": segs_used,
            "curvature_angle_deg": _sig(angle_used),
            "surface_edge_over_D": _sig(surface_edge_D),
            "wake_boi_h_over_D": _sig(h_wake_D),
            "farfield_h_over_D": _sig(h_far_D),
            "span_over_D": _sig(span_D) if dim == 3 else None,
            "gci_refinement_ratio": _sig(r),
        },
        "si": {
            "D_m": _sig(D), "U_m_s": _sig(U), "rho_kg_m3": _sig(rho),
            "mu_Pa_s": _sig(mu), "nu_m2_s": _sig(nu),
            "sound_speed_m_s": _sig(sound_speed), "Ma": _sig(Ma),
            "Re": _sig(Re),
            "delta_laminar_m": _sig(delta_lam_D * D) if (delta_lam_D is not None and D) else None,
            "delta_turbulent_m": _sig(delta_turb_D * D) if (delta_turb_D is not None and D) else None,
            "y1_m": _sig(y1_m),
            "bl_total_thickness_m": _sig(bl_total_m),
            "surface_edge_m": _sig(surface_edge_m),
            "wake_boi_h_m": _sig(h_wake_D * D) if (h_wake_D is not None and D) else None,
            "farfield_h_m": _sig(h_far_D * D) if (h_far_D is not None and D) else None,
            "span_m": _sig(span_D) if dim == 3 else None,
        },
        "boundary_layer": {
            "status": ("ok" if (bl_total_m is not None and layers is not None and y1_m is not None)
                       else ("partial" if bl_requested else "not_requested")),
            "regime": regime,
            "flat_plate": {
                "x_over_D": _sig(x_over_D), "Re_x": _sig(Re_x),
                "delta_laminar_over_D": _sig(delta_lam_D),
                "delta_laminar_m": _sig(delta_lam_D * D) if (delta_lam_D is not None and D) else None,
                "delta_turbulent_over_D": _sig(delta_turb_D),
                "delta_turbulent_m": _sig(delta_turb_D * D) if (delta_turb_D is not None and D) else None,
                "note": "平板近似量级初值；圆柱/翼型或低 Re 分离流需实测/求解校核",
            },
            "turbulent_wall_model": wall_model,
            "design": {
                "layers": layers,
                "growth_rate": _sig(g_design),
                "first_height_m": _sig(y1_m),
                "first_height_over_D": _sig(y1_D),
                "first_height_source": h1_source,
                "total_thickness_m": _sig(bl_total_m),
                "total_thickness_over_D": _sig(bl_total_D),
                "total_thickness_source": bl_total_source,
                "cells": bl_cells,
                "span_cells": n_span if dim == 3 else None,
                "cells_source": ("N_segments × N_layers × N_span(3D)" if bl_cells is not None else None),
            },
        },
        "curvature": {
            "status": "ok" if (segs_used is not None and surface_edge_D is not None) else "partial",
            "geometry": geometry,
            "surface_perimeter_over_D": _sig(perimeter_D),
            "surface_perimeter_m": _sig(perimeter_D * D) if (perimeter_D is not None and D) else None,
            "circumference_segments": segs_used,
            "segment_angle_deg": _sig(angle_used),
            "surface_edge_over_D": _sig(surface_edge_D),
            "surface_edge_m": _sig(surface_edge_m),
            "surface_edges": surface_cells,
            "surface_cells_note": "2D=壁面边数 N；3D=N×N_span（边界边/面是相邻体单元的面，不额外计入总单元）",
        },
        "wake_boi": wake,
        "farfield": ff,
        "budget": {
            "cells": cells_block,
            "nodes": nodes_block,
            "memory": mem_block,
            "runtime": runtime_block,
            "gci_levels": gci_block,
        },
        "transient": transient,
        "provenance": {
            "schema_version": SCHEMA_VERSION,
            "offline_only": True,
            "launches_mesher_or_solver": False,
            "prediction_kind": "order_of_magnitude_budget_model",
            "is_validation_or_convergence_claim": False,
        },
    }
    # Remove helper-only key from model estimates if absent.
    for k in ("total_two_zone", "total_graded"):
        if cells_block["model_estimates"].get(k) is None:
            cells_block["model_estimates"].pop(k, None)
    return result


# ---------------------------------------------------------------------------
# optional CLI (standalone; existing cfdautopipe CLI is untouched)
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m cfdautopipe.mesh_budget",
        description="无量纲优先的离线网格预算估算器（不启动网格器/求解器，不写文件）")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--example", action="store_true", help="运行 Re=100 圆柱 2D 层流示例")
    g.add_argument("--input", metavar="JSON", help="输入 JSON 文件路径（'-' 从 stdin 读取）")
    p.add_argument("--pretty", action="store_true", help="格式化输出 JSON")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.example:
        spec: Any = example_input()
    else:
        try:
            if args.input == "-":
                text = sys.stdin.read()
            else:
                text = Path(args.input).read_text(encoding="utf-8-sig")
            spec = json.loads(text)
        except json.JSONDecodeError as exc:
            print(json.dumps({"status": "needs_input", "error": f"输入 JSON 解析失败: {exc.msg}"},
                             ensure_ascii=False))
            return 2
        except OSError as exc:
            print(json.dumps({"status": "needs_input",
                              "error": f"无法读取输入文件: {exc.strerror or type(exc).__name__}"},
                             ensure_ascii=False))
            return 2
    result = estimate_mesh_budget(spec)
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None,
                     allow_nan=False))
    return 0 if result.get("status") in ("ok", "warning") else 1


if __name__ == "__main__":
    raise SystemExit(main())
