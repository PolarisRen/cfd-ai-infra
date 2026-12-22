"""Natural-language goal -> config patch / plan (rule-based, offline).

Extracts common CFD intent (Mach, gauge pressure, temperature, AoA, steady/
transient, iterations, forces/CL-CD, section plane) from a Chinese/English
sentence and returns a config patch that the GUI/CLI can apply. Fully
deterministic and offline: no model calls live in this package.

Example:
    parse_goal("NACA0012 马赫0.7 表压73048 温度283.24 攻角1.55 稳态500步 出CL/CD 和xy截面压力")
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from cfdautopipe.config import SimulationConfig


def _first_float(text: str, *patterns: str):
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            for g in m.groups():
                if g:
                    try:
                        return float(g)
                    except ValueError:
                        continue
    return None


def provided_params(cfg: Any) -> set:
    """Which boundary/solve params the config already provides (8b-1).

    Single "merged view" entry point: a **data-driven key scan** of every
    boundary spec, so a future BC type (8a) is covered without touching this
    function. Deliberately does **not** read ``cfg.fluid.temperature`` - that
    field is greyed out (8b-2) and must never count as "provided".
    """
    provided: set = set()
    keys = {"mach": "mach", "gauge": "gauge_pressure",
            "temperature": "temperature", "aoa": "direction"}
    bounds = getattr(getattr(cfg, "boundary", None), "boundaries", {}) or {}
    for spec in bounds.values():
        if not isinstance(spec, dict):
            continue
        for param, key in keys.items():
            if spec.get(key) is not None:
                provided.add(param)
    fluid = getattr(cfg, "fluid", None)
    if fluid is not None and getattr(fluid, "time", None):
        provided.add("time")
    results = getattr(cfg, "results", None)
    if results is not None and getattr(results, "reference", None):
        provided.add("reference")
    return provided


def parse_goal(text: str, cfg: Any = None,
               zone_types: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return {"config": <patch>, "notes": [...], "plan_hint": [...]}

    ``cfg`` (optional) enables the merged view: params already present in the
    config are not listed as "待补充" (8b-1). ``zone_types`` (Q6) lets the force
    surfaces default to the case's **wall-TYPE** set - the same source the GUI
    uses, so the two paths cannot drift.
    """
    t = text or ""
    low = t.lower()
    patch: Dict[str, Any] = {}
    notes: List[str] = []

    mach = _first_float(t, r"马赫\s*([\d.]+)", r"mach\s*([\d.]+)")
    gauge = _first_float(t, r"表压\s*([\d.]+)", r"gauge\s*([\d.]+)", r"([\d.]+)\s*pa")
    temp = _first_float(t, r"温度\s*([\d.]+)", r"([\d.]+)\s*k\b")
    aoa = _first_float(t, r"攻角\s*([\d.]+)", r"aoa\s*([\d.]+)")
    iters = _first_float(t, r"([\d.]+)\s*步", r"([\d.]+)\s*iter")

    fluid: Dict[str, Any] = {}
    if mach is not None:
        notes.append(f"Mach={mach}")
    if gauge is not None:
        notes.append(f"gauge={gauge}")
    if temp is not None:
        fluid["temperature"] = temp
    if "稳态" in t or "steady" in low:
        fluid["time"] = "steady"
    if "瞬态" in t or "transient" in low:
        fluid["time"] = "transient"
    if fluid:
        patch["fluid"] = fluid

    solve: Dict[str, Any] = {}
    if iters:
        solve["max_iterations"] = int(iters)
    if solve:
        patch["solve"] = solve

    results: Dict[str, Any] = {}
    if ("cl" in low or "cd" in low or "升阻" in t or "受力" in t or "force" in low):
        # Q6: when a zone-type map is PROVIDED (even empty) it is authoritative
        # - an empty wall set stays EMPTY (a fallback to a guessed list would be
        # a silent fallback through another door). Only when no map was read at
        # all do we prefer an existing config value, then the legacy default.
        from cfdautopipe.service.solve import zones_of_type

        if zone_types is not None:
            walls = zones_of_type(zone_types, "wall")
            results["forces"] = walls
            notes.append("forces + CL/CD (wall-type)" if walls
                         else "forces: no wall-type zone in the case")
        else:
            walls = []
            if cfg is not None:
                try:
                    walls = list(getattr(cfg.results, "forces", None) or [])
                except Exception:  # noqa: BLE001
                    walls = []
            results["forces"] = walls or ["airfoil_upper", "airfoil_lower",
                                          "airfoil_te"]
            notes.append("forces + CL/CD")
    if ("截面" in t or "section" in low or "xy" in low or "xoy" in low):
        results["pressure_plane"] = {"enabled": True, "plane": "xy", "position": 0.0}
        notes.append("xy section pressure")
    # reference values (needed for CL/CD). Deterministic pattern only - if the
    # goal does not give them, they stay missing and the agent must ask.
    ref: Dict[str, float] = {}
    chord = _first_float(t, r"弦长\s*([\d.]+)", r"chord\s*([\d.]+)")
    area = _first_float(t, r"参考面积\s*([\d.]+)", r"面积\s*([\d.]+)",
                        r"area\s*([\d.]+)")
    vel = _first_float(t, r"来流速度\s*([\d.]+)", r"速度\s*([\d.]+)",
                       r"velocity\s*([\d.]+)")
    dens = _first_float(t, r"密度\s*([\d.]+)", r"density\s*([\d.]+)")
    if chord is not None:
        ref["length"] = chord
    if area is not None:
        ref["area"] = area
    if vel is not None:
        ref["velocity"] = vel
    if dens is not None:
        ref["density"] = dens
    if ref:
        results["reference"] = ref
        notes.append("参考值：" + ", ".join(f"{k}={v}" for k, v in ref.items()))
    if results:
        patch["results"] = results

    boundary_note = []
    if aoa is not None:
        boundary_note.append(f"攻角={aoa}（在⑤步用工况扫描设置速度方向）")
    if gauge is not None:
        boundary_note.append(f"远场表压={gauge}")

    plan_hint = ["read_case", "set_material_ideal_gas", "set_viscous_model",
                 "set_operating_conditions", "set_solver_time",
                 "set_monitors", "iterate", "write_case"]
    if results.get("forces"):
        plan_hint.append("report_forces")
    if results.get("pressure_plane"):
        plan_hint.append("export_plane_pressure")

    provided = provided_params(cfg) if cfg is not None else set()
    missing: List[str] = []
    if mach is None and "mach" not in provided:
        missing.append("mach")
    if temp is None and "temperature" not in provided:
        missing.append("temperature")
    if gauge is None and "gauge" not in provided:
        missing.append("gauge")
    if ("time" not in provided
            and not re.search(r"稳态|瞬态|steady|transient", t, re.IGNORECASE)):
        missing.append("time")
    if ("aoa" not in provided and "攻角" not in t and "aoa" not in low
            and "速度" not in t):
        missing.append("aoa")
    # reference values are only relevant when forces are in play (goal asks for
    # CL/CD, or the config already configures force surfaces)
    want_forces = bool(results.get("forces")) or bool(
        getattr(getattr(cfg, "results", None), "forces", None))
    if want_forces and "reference" not in provided and not ref:
        missing.append("reference")

    return {"config": patch, "notes": notes + boundary_note,
            "plan_hint": plan_hint, "missing": missing}


MISSING_LABELS = {
    "mach": ("马赫数 Mach", "Mach number"),
    "temperature": ("温度 K", "Temperature (K)"),
    "gauge": ("远场表压 Pa", "Far-field gauge pressure (Pa)"),
    "time": ("稳态/瞬态 (steady/transient)", "steady/transient"),
    "aoa": ("攻角(度) 或来流速度(m/s)", "AoA (deg) or velocity (m/s)"),
    "reference": ("参考值（弦长/参考面积/来流速度/密度）",
                  "Reference values (chord / area / velocity / density)"),
}


def inject_initialize(cfg: SimulationConfig,
                      plan: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Insert an initialize step before ``iterate`` when the case has no data.

    Kept out of :func:`default_plan` so the plan/ config stay in sync (there is
    no form control for ``solve.initialize``); the run path injects it instead
    (B9). Returns the plan (mutated in place for convenience).
    """
    from cfdautopipe import runpolicy

    if not runpolicy.should_initialize(cfg):
        return plan
    at = next((i for i, s in enumerate(plan)
               if s.get("tool") == "iterate"), len(plan))
    plan.insert(at, {"tool": "initialize",
                     "args": {"method": runpolicy.initialize_method(cfg)}})
    return plan




def as_mapping(value) -> Dict[str, Any]:
    """Accept a real mapping OR its string form ``"{'area': 1.0}"`` (measured: YAML stores that shape).

    ``dict(str)`` raises "dictionary update sequence element #0 has length 1" - which is exactly how a
    real run failed before this helper existed.
    """
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip():
        import ast

        try:
            parsed = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}

def default_plan(cfg: SimulationConfig) -> List[Dict[str, Any]]:
    """Build the default step plan for a case-based run (rule-based planner v0).

    Lives here (not in :mod:`cfdautopipe.tools`) so the tool module stays a pure
    tool registry; ``tools.apply_plan`` executes plans but never builds them.
    """
    from cfdautopipe import materials as _materials
    from cfdautopipe import runpolicy

    out_root = Path(cfg.output_dir)
    case_dir = out_root / "case" if (out_root / "case").is_dir() else out_root
    results_dir = out_root / "results" if (out_root / "results").is_dir() else out_root
    csfx = {"h5": "cas.h5", "gz": "cas.gz"}.get(cfg.results.save_format or "", "cas")
    plan: List[Dict[str, Any]] = [
        {"tool": "read_case", "args": {"case": cfg.case_file or
                                       str(case_dir / f"{cfg.name}.cas")}},
        {"tool": "set_material",
         "args": {"material": "",
                  "density": cfg.fluid.density,
                  "viscosity": cfg.fluid.viscosity,
                  "thermal_conductivity": cfg.fluid.thermal_conductivity,
                  "specific_heat": cfg.fluid.specific_heat,
                  "compressible": _materials.is_compressible(cfg)}},
        {"tool": "set_solver_type", "args": {"model": cfg.fluid.model}},
        {"tool": "set_viscous_model",
         "args": {"model": cfg.fluid.viscosity_model}},
        {"tool": "set_operating_conditions",
         "args": {"pressure": cfg.fluid.operating_pressure,
                  "gravity_enabled": cfg.fluid.gravity_enabled,
                  "gravity": cfg.fluid.gravity}},
    ]
    # A5: resume from a data file before iterating (right after read_case)
    if cfg.solve.restart_file and Path(cfg.solve.restart_file).is_file():
        plan.insert(1, {"tool": "read_data",
                        "args": {"path": cfg.solve.restart_file}})
    # apply every configured boundary (far-field / inlet / outlet / wall /
    # symmetry) before iterating; the shared mapping decides what is applied
    from cfdautopipe import boundary as _bc

    for zone, spec in (cfg.boundary.boundaries or {}).items():
        if isinstance(spec, dict) and _bc.is_supported(spec.get("type")):
            plan.append({"tool": "set_boundary",
                         "args": {"zone": zone, "spec": spec}})
    plan.append({"tool": "set_solver_time", "args": {"time": cfg.fluid.time}})
    if str(cfg.fluid.time).lower() == "transient" and cfg.solve.transient_time_step:
        plan.append({"tool": "set_transient_controls",
                     "args": {"time_step": cfg.solve.transient_time_step}})
    if cfg.fluid.energy:
        plan.append({"tool": "set_energy", "args": {"enabled": True}})
    if cfg.solve.autosave_every:
        plan.append({"tool": "set_autosave",
                     "args": {"root_name": str(out_root / cfg.name),
                              "every": cfg.solve.autosave_every}})
    plan.append({"tool": "set_monitors",
                 "args": {"residuals": (cfg.solve.convergence or {}).get("residuals"),
                          "plots": cfg.solve.monitors}})
    if cfg.solve.p_v_coupling:
        plan.append({"tool": "set_pv_coupling",
                     "args": {"scheme": cfg.solve.p_v_coupling}})
    # Advanced (reflected) Fluent settings run AFTER the trunk and BEFORE the solve: the trunk decides
    # what the run is, the leaves refine it. A leaf that maps to a trunk field must be written to the trunk
    # instead (main wins) - the WebUI enforces that, and validation reports the conflict if it slips in.
    _overrides = dict(cfg.solve.pyfluent_overrides or {})
    if _overrides:
        plan.append({"tool": "apply_pyfluent_api", "args": {"overrides": _overrides}})
    plan.append({"tool": "iterate", "args": {
        "n": cfg.solve.max_iterations,
        "stall_timeout": cfg.solve.stall_timeout_sec}})
    # 逃生舱：原始 TUI 命令，跑在 iterate 之后。第一条失败即停，不允许静默半执行。
    if cfg.solve.custom_tui:
        plan.append({"tool": "tui", "args": {"commands": list(cfg.solve.custom_tui)}})
    # extract forces right after solving, before writing/other post-processing,
    # so the report runs while the solver session is still alive
    if cfg.results.forces:
        plan.append({"tool": "report_forces",
                     "args": {"surfaces": list(cfg.results.forces),
                              "reference": as_mapping(getattr(cfg.results, "reference", None)),
                              "name": cfg.name, "output_dir": cfg.output_dir,
                              "dimension": cfg.dimension}})
    pp = cfg.results.pressure_plane or {}
    if pp.get("enabled"):
        plan.append({"tool": "export_plane_pressure",
                     "args": {"out_csv": str(results_dir / (
                         f"{cfg.name}_{pp.get('plane', 'xy')}_pressure.csv")),
                         "plane": pp.get("plane", "xy"),
                         "position": float(pp.get("position", 0.0))}})
    plan.append({"tool": "write_case",
                 "args": {"path": str(case_dir / f"{cfg.name}.{csfx}")}})
    return plan
