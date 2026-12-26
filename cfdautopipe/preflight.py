"""Run preflight: things that MUST be true before a config is handed to the solver.

This is deliberately separate from ``validate_config``:

* ``validate_config`` judges whether the config is *coherent* (schema, enums, ranges) and may only warn;
* ``run_ready`` answers "can this be launched at all?" - a missing geometry or an empty boundary table is not a
  style issue, it is a guaranteed failure inside Fluent with a much less readable message.

Saving a draft is always allowed; only RUNNING is gated.
"""
from __future__ import annotations

from pathlib import Path

from cfdautopipe.config import SimulationConfig, normalize_config


def _mach(cfg) -> float:
    """The intent Mach: physics.mach, else the first boundary spec that carries one."""
    if cfg.physics.mach is not None:
        return float(cfg.physics.mach)
    for spec in (cfg.boundary.boundaries or {}).values():
        if isinstance(spec, dict) and spec.get("mach") is not None:
            try:
                return float(spec["mach"])
            except (TypeError, ValueError):
                continue
    return 0.0


def run_ready(cfg, user_intent: str = "") -> dict:
    """``{"ok": bool, "errors": [...], "warnings": [...]}``.

    Accepts a ``SimulationConfig`` or a plain dict.
    """
    if not isinstance(cfg, SimulationConfig):
        cfg = SimulationConfig.from_dict(normalize_config(dict(cfg or {})))
    if str(getattr(cfg, "solver", "fluent") or "fluent").strip().lower() == "starccm":
        from cfdautopipe import starccm_generic as _starccm_generic
        from cfdautopipe import starccm_sphere as _starccm_sphere

        # Configs carrying geometry.parametric.starccm_generic use the generic
        # config-driven driver; all other solver: starccm YAMLs keep the
        # original built-in sphere path unchanged.
        if _starccm_generic.is_generic_case(cfg):
            spf = _starccm_generic.preflight(cfg)
        else:
            spf = _starccm_sphere.preflight(cfg)
        return {
            "ok": bool(spf.get("ok")),
            "errors": list(spf.get("errors") or []),
            "warnings": list(spf.get("warnings") or []),
            "fix_suggestions": list(spf.get("fix_suggestions") or []),
            "solver": "starccm",
            "checks": dict(spf.get("checks") or {}),
            "executes_solver": False,
            "template": spf.get("template"),
            "mode": spf.get("mode"),
        }
    errors, warnings = [], []

    geo = str(cfg.geometry.file or "").strip()
    case = str(cfg.case_file or "").strip()
    geo_ok = bool(geo) and Path(geo).is_file()
    case_ok = bool(case) and Path(case).is_file()
    if case:
        warnings.append(f"case 文件不存在：{case}") if not case_ok else None
    if geo:
        warnings.append(f"几何文件不存在：{geo}") if not geo_ok else None
    if not (geo_ok or case_ok):
        errors.append("请先选择几何文件或 case 文件（当前两者都不可用）")

    if str(getattr(cfg.geometry, "domain_type", "with_farfield") or "").lower() == "solid_only":
        errors.append("domain_type=solid_only：当前版本不会自动生成外流场，"
                      "请提供已包含流场/远场的 CAD（.scdoc/.step）")

    _ref = getattr(cfg.geometry, "reference_length", None)
    if _ref is None or float(_ref) <= 0:
        errors.append("缺失或无效的 geometry.reference_length（参考尺寸），"
                      "请先填写（例如弦长/车长/管径，单位同几何）")

    if not (cfg.boundary.boundaries or {}):
        errors.append("至少需要定义一个边界条件")

    if int(cfg.mesh.inflation_layers or 0) > 0 and not (cfg.mesh.bl_walls or []):
        errors.append("设置了边界层（inflation_layers > 0），但没有指定应用边界层的壁面（bl_walls）")

    mach = _mach(cfg)
    # data-driven checks: rules live in physics_rules.json; no per-case `if` here
    try:
        from cfdautopipe.physics_rules import check_physics_rules
        from cfdautopipe.service.common import to_config_dict

        raw = to_config_dict(cfg)
        if raw.get("physics") is None:
            raw["physics"] = {}
        if not raw["physics"].get("mach") and mach:
            raw["physics"]["mach"] = mach
        _intent = str(getattr(cfg.physics, "user_intent", "") or user_intent or "")
        if _intent:
            raw.setdefault("physics", {})["user_intent"] = _intent
        rules = check_physics_rules(raw, user_intent=_intent)
    except Exception as exc:  # noqa: BLE001 - a rules failure must not hide the other gates
        rules = []
        warnings.append(f"物理规则检查不可用：{type(exc).__name__}: {exc}")
    for _s in rules:
        (_errors := errors if _s.get("severity") == "error" else warnings).append(_s.get("message"))
    if mach and mach <= 0.3 and not cfg.fluid.energy:
        warnings.append(f"马赫 {mach:g} 较低：能量方程关闭通常是可接受的（确认即可）")

    if cfg.dimension == "2d" and str(cfg.mesh.engine or "") not in ("", "auto"):
        warnings.append("2d 算例：请确认网格方法与 2D 求解器匹配")

    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "fix_suggestions": rules}
