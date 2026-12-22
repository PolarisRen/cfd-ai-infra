"""Mesh expert rules: y+ per turbulence model, sizing from the config, one refinement step.

Why this module exists
    ``mesh_advisor.recommend_sizing`` already knows HOW to size a mesh (bbox + zones + y+ inverse); what it
    lacks is the expert layer above it: which y+ a turbulence model needs, where the flow speed comes from,
    and what to change when the quality check fails. Keeping that layer pure makes it testable with no
    Fluent, no licence and no GUI.

Hard rule (physics): NEVER invent a missing input. A speed derived from Mach needs the temperature
(c = sqrt(gamma R T)); guessing 288.15 K would silently move the first-layer height by tens of percent, so a
missing value becomes an explicit entry in ``missing`` instead.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

#: Turbulence model -> recommended wall y+ and why. Wall-function models need the first cell in the log
#: layer (y+ > 30); low-Re models resolve it (y+ ~ 1).
TURB_Y_PLUS = (
    ("k-epsilon", 30.0, "k-epsilon 使用壁面函数，首层应落在对数层（y+ > 30）"),
    ("k-omega", 1.0, "k-omega/SST 解析近壁，首层需 y+ ≈ 1"),
    ("spalart", 1.0, "Spalart-Allmaras 解析近壁，首层需 y+ ≈ 1"),
    ("transition", 1.0, "转捩模型解析近壁，首层需 y+ ≈ 1"),
)

#: What we ASK the mesher for (written into mesh.quality_targets). SSOT for docs/网格专家规则.md.
QUALITY_TARGETS = {"min_orthogonality": 0.1, "max_skewness": 0.85}

#: What refine_once treats as a FAILURE (stricter for skewness than the target we request).
QUALITY_LIMITS = {
    "min_orthogonality": {"below": 0.1},
    "max_skewness": {"above": 0.9},
}

#: Deterministic refinement steps. Every number here is quoted by the generated documentation.
REFINE = {
    "max_rounds": 2,
    "size_factor": 0.8,          # max_skewness too high -> shrink target_size by this factor
    "growth_step": 0.1,          # min_orthogonality too low -> lower growth_rate by this
    "growth_floor": 1.05,        # growth_rate never goes below this
    "yplus_tolerance": 0.2,      # |y+_measured/target - 1| > 0.2 -> scale the first layer
}

GAMMA = 1.4
R_AIR = 287.05


def default_target_y_plus(turbulence_model: Any) -> Tuple[float, str]:
    """Recommended y+ for a turbulence model. Unknown models get the conservative 1.0, and say so."""
    model = str(turbulence_model or "").strip().lower()
    for prefix, yplus, why in TURB_Y_PLUS:
        if model.startswith(prefix) or prefix in model:
            return yplus, why
    return 1.0, f"未识别的湍流模型 {turbulence_model!r}：保守按 y+≈1（近壁解析）"


def _first_boundary_value(cfg: Any, keys: Tuple[str, ...]) -> Optional[float]:
    bnd = cfg.boundary.boundaries
    for spec in (bnd or {}).values():
        if not isinstance(spec, dict):
            continue
        for key in keys:
            value = spec.get(key)
            if isinstance(value, (int, float)) and float(value) > 0:
                return float(value)
    return None


#: Standard dry air at 298.15 K / 101325 Pa. Used ONLY when the config leaves density/viscosity empty, and
#: always with an explicit warning line - a documented engineering default, never a silent guess.
AIR_RHO = 1.225
AIR_MU = 1.789e-05


def speed_and_props(cfg: Any) -> Tuple[Optional[float], Optional[float], Optional[float],
                                        List[str], List[str]]:
    """``(speed, rho, mu, missing, warnings)``. Missing TEMPERATURE (for Mach) is fatal; air properties default."""
    missing: List[str] = []
    warnings: List[str] = []
    fluid = cfg.fluid
    rho = fluid.density
    mu = fluid.viscosity
    if not isinstance(rho, (int, float)):
        rho = AIR_RHO
        warnings.append(f"未提供 fluid.density，按标准空气 {AIR_RHO} kg/m³ 计算（在报告里注明）")
    if not isinstance(mu, (int, float)):
        mu = AIR_MU
        warnings.append(f"未提供 fluid.viscosity，按标准空气 {AIR_MU:g} kg/(m·s) 计算（在报告里注明）")

    speed = _first_boundary_value(cfg, ("magnitude", "velocity"))
    if speed is None:
        # 边界上的马赫数（pressure-far-field 就是这么写的）优先于全局 physics.mach：
        # 实测用户把 马赫数=3.7 填在 origin-farfield 上，旧逻辑完全看不见它，于是"已填写却报缺参"。
        mach = _first_boundary_value(cfg, ("mach", "mach_number")) or cfg.physics.mach
        temp = fluid.temperature
        if isinstance(mach, (int, float)) and mach > 0:
            if not isinstance(temp, (int, float)) or temp <= 0:
                missing.append("fluid.temperature（由马赫数推速度需要声速）")
            else:
                speed = float(mach) * math.sqrt(GAMMA * R_AIR * float(temp))
    if speed is None and not any("temperature" in m for m in missing):
        missing.append("来流速度（边界 magnitude / 边界 mach / physics.mach）＋ fluid.temperature")
    return speed, float(rho), float(mu), missing, warnings


def recommend_for(cfg: Any, zones, *, length: float = 0.0, domain_length: float = 0.0,
                  units: Optional[str] = None, level: Optional[str] = None,
                  bl_walls=None) -> Dict[str, Any]:
    """Full mesh recommendation from a config, or ``{"ok": False, "missing": [...]}``.

    ``length``/``domain_length`` are in ``units`` (the geometry unit), matching recommend_sizing's contract.
    The returned ``params`` is a ready-to-merge ``mesh`` block (first height converted back to ``units``).
    """
    from cfdautopipe import mesh_advisor

    units = str(units or cfg.geometry.units or "mm")
    level = str(level or cfg.mesh.level or "medium")
    turbulence = cfg.fluid.viscosity_model
    yplus, why_y = default_target_y_plus(turbulence)

    if str(getattr(cfg.geometry, "domain_type", "with_farfield") or "with_farfield") == "solid_only":
        warnings_hint = ("geometry.domain_type=solid_only：CAD 只有固体，需要先生成外流场"
                         "（当前网格链不会自动建流场）")
    else:
        warnings_hint = ""
    speed, rho, mu, missing, warnings = speed_and_props(cfg)
    if warnings_hint:
        warnings.append(warnings_hint)
    if missing:
        return {"ok": False, "missing": missing,
                "rationale": [why_y], "target_y_plus": yplus}

    rec = mesh_advisor.recommend_sizing(
        [float(length)] * 3 if length else None, list(zones or []),
        length=float(length), domain_length=float(domain_length), units=units,
        speed=float(speed), rho=float(rho), mu=float(mu), target_y_plus=float(yplus),
        level=level, method=str(cfg.mesh.method or "auto"))

    first_m = rec.get("first_height")
    first_units = (round(float(first_m) * (1000.0 if units == "mm" else 1.0), 9)
                   if first_m else None)
    if first_units is not None:
        first_units = float(f"{first_units:.6g}")
    # Chord-based heuristic: for external aero the mesh size should follow the chord, not the domain.
    # reference.length is the chord in SI metres; convert it into the geometry unit.
    # USER-declared characteristic length (geometry units). No chord inference from the bbox.
    _target = None
    _ref_len = getattr(cfg.geometry, "reference_length", None)
    if _ref_len and float(_ref_len) > 0:
        _target = round(0.3 * float(_ref_len), 6)
        rec["sizing_plan"] = dict(rec.get("sizing_plan") or {})
        _body = dict(rec["sizing_plan"].get("body") or {})
        _body["size"] = _target
        rec["sizing_plan"]["body"] = _body
        rec["target_size"] = _target
    params = {
        "engine": str(cfg.mesh.engine or "auto"),
        "method": rec.get("method") or "auto",
        "level": level,
        "target_size": _target if _target else rec.get("target_size"),
        "domain_size": rec.get("domain_size"),
        "growth_rate": rec.get("growth_rate"),
        "inflation_layers": rec.get("boundary_layers") or 0,
        "bl_first_height": first_units,
        "bl_growth": rec.get("growth_rate") or 1.2,
        "bl_target_y_plus": rec.get("target_y_plus") or yplus,
        "bl_walls": list(bl_walls or [z for z in (zones or [])
                                      if "airfoil" in str(z).lower()]),
        "quality_targets": dict(QUALITY_TARGETS),
    }
    return {"ok": True, "params": params, "units": units,
            "target_y_plus": params["bl_target_y_plus"], "speed": speed,
            "reynolds_hint": None,
            "rationale": [why_y] + list(rec.get("rationale") or []),
            "warnings": warnings + list(rec.get("warnings") or [])}


def refine_once(params: Dict[str, Any], verdict: Dict[str, Any]) -> Tuple[Dict[str, Any], str, str]:
    """One deterministic correction from a quality verdict.

    Returns ``(params, reason, action)`` with ``action`` in ``{"refine","stop"}``. Bounded on purpose: a
    refinement that cannot help (an unknown failure) must stop and let a human look, not thrash.
    """
    out = dict(params or {})
    status = str((verdict or {}).get("status") or "").lower()
    metrics = (verdict or {}).get("metrics") or {}
    if status in ("accept", "accepted", "ok"):
        return out, "质量已达标，无需调整", "stop"

    # evaluate_quality reports min_orthogonal_quality; the pure report reports min_orthogonality
    skew = metrics.get("max_skewness")
    ortho = metrics.get("min_orthogonality", metrics.get("min_orthogonal_quality"))
    yplus = metrics.get("y_plus") or metrics.get("max_y_plus")
    target_y = out.get("bl_target_y_plus")

    if (isinstance(skew, (int, float))
            and float(skew) > float(QUALITY_LIMITS["max_skewness"]["above"])):
        old = out.get("target_size")
        if isinstance(old, (int, float)) and old > 0:
            out["target_size"] = round(float(old) * float(REFINE["size_factor"]), 6)
            return out, (f"max_skewness={skew} > {QUALITY_LIMITS['max_skewness']['above']}："
                         f"整体尺寸 ×{REFINE['size_factor']}"
                         f"（{old} -> {out['target_size']}）"), "refine"
    if (isinstance(ortho, (int, float))
            and float(ortho) < float(QUALITY_LIMITS["min_orthogonality"]["below"])):
        old_g = out.get("growth_rate")
        if isinstance(old_g, (int, float)):
            new_g = max(float(REFINE["growth_floor"]),
                        round(float(old_g) - float(REFINE["growth_step"]), 3))
            if new_g < float(old_g):
                out["growth_rate"] = new_g
                return out, (f"min_orthogonality={ortho} < "
                             f"{QUALITY_LIMITS['min_orthogonality']['below']}："
                             f"增长率降到 {new_g}"), "refine"
    if (isinstance(yplus, (int, float)) and isinstance(target_y, (int, float))
            and float(target_y) > 0 and float(yplus) > 0):
        ratio = float(yplus) / float(target_y)
        first = out.get("bl_first_height")
        tol = float(REFINE["yplus_tolerance"])
        if (isinstance(first, (int, float)) and first > 0
                and (ratio > 1.0 + tol or ratio < 1.0 - tol)):
            out["bl_first_height"] = round(float(first) / ratio, 9)
            return out, (f"y+ 实测 {yplus:g} 偏离目标 {target_y:g}：首层高度按 1/{ratio:.2f} 缩放"), "refine"

    detail = ", ".join(f"{k}={v}" for k, v in metrics.items() if isinstance(v, (int, float)))
    return out, f"质量未达标且无可用的确定性调整（{detail or '无指标'}）：停止，请人工处理", "stop"


def choose_workflow(geometry_path: Any, facet: bool = False) -> Tuple[str, str]:
    """Which meshing path fits this geometry, and why. Fault-tolerant is named but NOT implemented."""
    suffix = str(geometry_path or "").lower()
    if facet or suffix.endswith((".stl", ".msh", ".msh.h5")):
        return "prime", "面网格/网格文件：交给 Prime 路径（fault-tolerant 工作流未接线）"
    if suffix.endswith((".scdoc", ".scdocx", ".scd", ".step", ".stp", ".x_t", ".xt",
                        ".iges", ".igs")):
        return "watertight", "干净 CAD：Watertight Geometry 工作流（仓库已实现）"
    return "prime", "未知几何格式：按 Prime 路径尝试（fault-tolerant 工作流未接线）"
