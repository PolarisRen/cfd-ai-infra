"""Route B1 offline adapter skeleton: existing-mesh study YAML -> managed Fluent plan.

Design-only / offline use in this milestone.  This module MUST NOT import
PyFluent, start Fluent, read a case, or change any existing solve default.  It
normalises a ``study_plan.render_case_solver_config`` YAML dict plus optional
mesh inventory / role binding / explicit execution profile into:

    normalised AdapterConfig -> ordered semantic operations -> expected live
    readbacks -> pure preflight/post-run readback gates.

Actual launching / PyFluent calls are intentionally left to a future B1
managed runner.  Reuse targets and gaps are recorded on every operation so the
runner can reuse verified helpers without inheriting ANSR-A hardcodes.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCHEMA_VERSION = "b1.solver_adapter.v0"

STATUS_PLAN_READY = "PLAN_READY_FOR_APPROVAL"
STATUS_NEEDS_INPUT = "NEEDS_INPUT"
STATUS_INVALID = "INVALID_CONFIG"
STATUS_PREFLIGHT_OK = "LIVE_PREFLIGHT_OK"
STATUS_PREFLIGHT_FAIL = "LIVE_PREFLIGHT_FAIL"
STATUS_POSTRUN_OK = "RUN_EVIDENCE_ACK"
STATUS_POSTRUN_FAIL = "RUN_EVIDENCE_FAIL"

SUPPORTED_SOLVER_MODELS = frozenset({
    "pressure-based", "density-based", "density-based-implicit",
    "density-based-explicit",
})
SUPPORTED_VISCOSITY_MODELS = frozenset({
    "inviscid", "laminar", "spalart-allmaras", "k-omega-standard",
    "k-omega-sst", "k-epsilon-standard", "k-epsilon-rng",
    "k-epsilon-realizable", "k-epsilon", "transition-sst",
    "transition-gamma-retheta", "reynolds-stress",
    "scale-adaptive-simulation", "detached-eddy-simulation",
    "les-smagorinsky",
})
SUPPORTED_TIMES = frozenset({"steady", "transient"})
SUPPORTED_BOUNDARY_TYPES = frozenset({"pressure-far-field", "wall"})
AXES = ("x", "y", "z")
AXIS_INDEX = {"x": 0, "y": 1, "z": 2}

#: Readback keys the future B1 runner must collect (semantic schema, not a
#: promise that every value is available from one PyFluent path).
PREFLIGHT_READBACK_SCHEMA = {
    "mesh_loaded": "bool",
    "mesh_sha256": "hex",
    "cell_zones": "list[{name,type,active,solver_include}] or mapping",
    "boundary_zones": "mapping[name -> {present,type}]",
    "wall_conditions": "mapping[name -> {thermal_condition,temperature_k?,wall_motion?,rotating?,rotation_speed_rad_s?,rotation_axis_origin_m?,rotation_axis_direction_m?,shear_condition?}]",
    "solver_state": "{type,time}",
    "energy_enabled": "bool",
    "viscous_model": "str",
    "material_state": "dict (ideal-gas/Sutherland optional)",
    "reference_values": "{area,length,velocity,density,temperature?}",
}
POSTRUN_READBACK_SCHEMA = {
    "iterations_requested": "int",
    "iterations_completed": "int",
    "diverged": "bool",
    "nan_or_inf": "bool",
    "negative_volume": "bool",
    "residuals": "mapping/sequence of finite numeric residuals (diagnostic only)",
    "forces_complete": "bool",
    "force_zones_measured": "list[str]",
    "forces": "dict (raw/net pressure/viscous/total; optional CL/CD)",
    "moments_complete": "bool (required only if moments configured)",
    "moments": "dict (optional)",
    "case_saved": "bool",
    "data_saved": "bool",
    "result_files": "list[{path,bytes?,sha256?}]",
    "snapshot_written": "bool",
    "cleanup": "{residue_after:[],cleanup_ok:bool}",
}


def _issue(code: str, message: str, *, severity: str = "error",
           field: Optional[str] = None, detail: Any = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"code": code, "severity": severity,
                           "message": message}
    if field is not None:
        out["field"] = field
    if detail is not None:
        out["detail"] = detail
    return out


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _close(a: Any, b: Any, *, rtol: float = 1e-7, atol: float = 1e-9) -> bool:
    fa, fb = _finite(a), _finite(b)
    if fa is None or fb is None:
        return False
    return abs(fa - fb) <= atol + rtol * max(abs(fa), abs(fb))


def _vec3(value: Any) -> Optional[List[float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    out = [_finite(x) for x in value]
    if any(x is None for x in out):
        return None
    return [float(x) for x in out]  # type: ignore[arg-type]


def normalize_direction(direction: Any, *, tol: float = 1e-6) -> Optional[List[float]]:
    """Return normalized 3-vector or None for invalid input."""
    v = _vec3(direction)
    if v is None:
        return None
    n = math.sqrt(sum(x * x for x in v))
    if n <= 0.0:
        return None
    return [x / n for x in v]


def direction_from_alpha(alpha_deg: Any) -> Optional[List[float]]:
    a = _finite(alpha_deg)
    if a is None:
        return None
    r = math.radians(a)
    return [math.cos(r), math.sin(r), 0.0]


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha256_json(obj: Any) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _inventory_zones(inventory: Any) -> List[Dict[str, Any]]:
    """Best-effort read-only extraction from MeshInventory/to_dict."""
    if inventory is None:
        return []
    raw = inventory.to_dict() if hasattr(inventory, "to_dict") else inventory
    if not isinstance(raw, Mapping):
        return []
    zones = raw.get("zones") or []
    out: List[Dict[str, Any]] = []
    for z in zones:
        if hasattr(z, "to_dict"):
            z = z.to_dict()
        if not isinstance(z, Mapping):
            continue
        out.append({"name": str(z.get("name", "")),
                    "type": str(z.get("type", z.get("zone_type", ""))).lower(),
                    "role_hints": [str(x).lower() for x in (z.get("role_hints") or [])]})
    return out


def _inventory_meta(inventory: Any) -> Dict[str, Any]:
    if inventory is None:
        return {}
    raw = inventory.to_dict() if hasattr(inventory, "to_dict") else inventory
    if not isinstance(raw, Mapping):
        return {}
    return {k: raw.get(k) for k in ("mesh_file", "format", "units", "bytes",
                                     "sha256", "grid_id")}


def _binding_zones(binding: Any, role: str) -> List[str]:
    if binding is None:
        return []
    raw = binding.to_dict() if hasattr(binding, "to_dict") else binding
    if not isinstance(raw, Mapping):
        return []
    b = raw.get("bindings")
    if not isinstance(b, Mapping):
        # allow a pre-resolved mapping such as {"farfield":["a"],...}
        v = raw.get(role)
        if isinstance(v, Mapping):
            v = v.get("zones") or []
        return [str(x) for x in (v or [])] if isinstance(v, (list, tuple)) else []
    entry = b.get(role)
    if not isinstance(entry, Mapping):
        return []
    return [str(x) for x in (entry.get("zones") or [])]


def _dedup(items: Sequence[str]) -> List[str]:
    out: List[str] = []
    for x in items:
        if x not in out:
            out.append(x)
    return out


def _has_solver_include(z: Mapping[str, Any]) -> bool:
    for key in ("solver_include", "active"):
        if key in z:
            return bool(z[key])
    return True


def _axis_name(value: Any) -> Optional[str]:
    s = str(value or "").strip().lower()
    return s if s in AXES else None


def _expected_plan_status(issues: List[Dict[str, Any]], warnings: List[Dict[str, Any]]) -> str:
    if any(i["severity"] == "error" for i in issues):
        return STATUS_INVALID
    if any(i["severity"] == "needs_input" for i in issues):
        return STATUS_NEEDS_INPUT
    return STATUS_PLAN_READY


def build_adapter_plan(solver_config: Mapping[str, Any], *,
                       inventory: Any = None,
                       binding: Any = None,
                       profile: Optional[Mapping[str, Any]] = None,
                       execution_policy: Optional[Mapping[str, Any]] = None
                       ) -> Dict[str, Any]:
    """Pure normaliser / validator.  No I/O, no Fluent, no PyFluent import.

    ``solver_config`` is the dict form of study_plan.render_case_solver_config.
    ``profile`` is the explicit B1 extension for facts the study YAML does not
    contain (e.g. all farfield zones, wall thermal/motion, solid-zone role,
    ideal-gas/Sutherland material, trial overrides, output paths).  ``binding``
    and ``inventory`` are optional mesh_contract objects/dicts.  Unknown keys
    in the solver config top-level are reported as warnings, never silently
    dropped into operations.
    """
    profile = dict(profile or {})
    policy = dict(execution_policy or {})
    issues: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    if not isinstance(solver_config, Mapping):
        return {"schema_version": SCHEMA_VERSION, "status": STATUS_INVALID,
                "issues": [_issue("INVALID_SOLVER_CONFIG", "solver config must be a mapping")],
                "warnings": [], "config": None, "operations": [],
                "live_readback_requirements": {},
                "solver_config_sha256": None, "adapter_plan_sha256": None}

    sc = dict(solver_config)
    name = str(sc.get("name") or "").strip()
    if not name:
        issues.append(_issue("MISSING_CASE_NAME", "solver config name is required", field="name"))
    dimension = str(sc.get("dimension") or "3d").strip().lower()
    if dimension not in ("2d", "3d"):
        issues.append(_issue("INVALID_DIMENSION", "dimension must be 2d or 3d", field="dimension"))
    mesh_file = str(sc.get("case_file") or "").strip()
    if not mesh_file:
        issues.append(_issue("MISSING_MESH_FILE", "case_file/mesh_file is required", field="case_file"))
    mesh_mode = str(sc.get("mesh_mode") or "manual").strip().lower()
    units = str(((sc.get("geometry") or {}).get("units") if isinstance(sc.get("geometry"), Mapping) else None) or "m")

    # ---- boundary roles -------------------------------------------------
    bcfg = sc.get("boundary") if isinstance(sc.get("boundary"), Mapping) else {}
    boundaries = bcfg.get("boundaries") if isinstance(bcfg.get("boundaries"), Mapping) else {}
    if not boundaries:
        issues.append(_issue("MISSING_BOUNDARIES", "boundary.boundaries is empty", field="boundary.boundaries"))
    farfield_names = _dedup([str(k) for k, v in boundaries.items()
                             if isinstance(v, Mapping) and str(v.get("type", "")).lower() == "pressure-far-field"])
    wall_names = _dedup([str(k) for k, v in boundaries.items()
                         if isinstance(v, Mapping) and str(v.get("type", "")).lower() == "wall"])
    # Explicit profile/binding may expand logical farfield role to all six zones.
    profile_far = [str(x) for x in (profile.get("farfield_zones") or [])]
    binding_far = _binding_zones(binding, "farfield")
    if profile_far:
        farfield_zones = _dedup(profile_far)
    elif binding_far:
        farfield_zones = _dedup(binding_far)
    else:
        farfield_zones = farfield_names
    if not farfield_zones:
        issues.append(_issue("MISSING_FARFIELD_ZONE", "at least one pressure-far-field zone is required"))
    if len(farfield_names) != 1:
        warnings.append(_issue("STUDY_YAML_FARFIELD_CARDINALITY",
                               "study YAML normally names one logical farfield; all physical farfield zones must be expanded by profile/binding",
                               severity="warning", field="boundary.boundaries"))
    force_walls = _dedup([str(x) for x in (profile.get("force_wall_zones") or [])])
    if not force_walls:
        force_walls = _dedup(_binding_zones(binding, "force_wall")) or wall_names
    if not force_walls:
        issues.append(_issue("MISSING_FORCE_WALL", "at least one force_wall/force wall zone is required"))
    if set(farfield_zones) & set(force_walls):
        issues.append(_issue("ROLE_OVERLAP", "farfield and force_wall zones overlap",
                             detail={"farfield_zones": farfield_zones, "force_wall_zones": force_walls}))
    # YAML boundary entries not in selected role sets: if a YAML wall is not
    # force_wall (e.g. solid-side wall), keep it explicit, never treat as force.
    unassigned_yaml = [n for n in boundaries if n not in farfield_zones and n not in force_walls]
    if unassigned_yaml:
        warnings.append(_issue("UNASSIGNED_YAML_BOUNDARY",
                               "YAML boundary entries not in force_wall/farfield profile; no physical role inferred",
                               severity="warning", detail=unassigned_yaml))
    for n, spec in boundaries.items():
        if not isinstance(spec, Mapping):
            issues.append(_issue("INVALID_BOUNDARY_SPEC", "boundary spec must be mapping", field=f"boundary.boundaries.{n}"))
            continue
        t = str(spec.get("type", "")).lower()
        if t not in SUPPORTED_BOUNDARY_TYPES:
            issues.append(_issue("UNSUPPORTED_BOUNDARY_TYPE", f"unsupported boundary type for {n}: {t}",
                                 field=f"boundary.boundaries.{n}.type"))
    ff_spec: Dict[str, Any] = {}
    # Farfield physical values come from the single YAML pressure-far-field
    # entry (or explicit profile overrides); apply the same values to all bound farfields.
    ff_yaml = next((v for v in boundaries.values() if isinstance(v, Mapping)
                    and str(v.get("type", "")).lower() == "pressure-far-field"), {})
    ff_profile = profile.get("farfield") if isinstance(profile.get("farfield"), Mapping) else {}
    ff_sources = {**dict(ff_yaml or {}), **dict(ff_profile or {})}
    mach = _finite(ff_sources.get("mach", ff_sources.get("mach_number")))
    if mach is None or mach <= 0.0:
        issues.append(_issue("INVALID_MACH", "farfield Mach must be finite and > 0", field="boundary.farfield.mach"))
    raw_dir = ff_sources.get("direction") or ff_sources.get("flow_direction")
    if raw_dir is None and ff_sources.get("alpha_deg") is not None:
        raw_dir = direction_from_alpha(ff_sources.get("alpha_deg"))
    direction = normalize_direction(raw_dir) if raw_dir is not None else None
    if direction is None:
        issues.append(_issue("INVALID_FLOW_DIRECTION", "farfield flow direction must be a non-zero 3-vector", field="boundary.farfield.direction"))
    gauge = _finite(ff_sources.get("gauge_pressure"))
    ftemp = _finite(ff_sources.get("temperature"))
    ff_spec = {"type": "pressure-far-field", "mach": mach,
               "direction": direction, "flow_direction": direction,
               "gauge_pressure": gauge, "temperature": ftemp}
    # Preserve supplied optional values; do not invent unknown values.
    for k in ("turbulent_intensity", "turbulent_viscosity_ratio",
              "turbulence_specification"):
        if ff_sources.get(k) is not None:
            ff_spec[k] = ff_sources.get(k)
    if ftemp is None:
        warnings.append(_issue("FARFIELD_TEMPERATURE_MISSING",
                               "farfield temperature not supplied; thermal readback will be unverified",
                               severity="warning", field="boundary.farfield.temperature"))
    if gauge is None:
        warnings.append(_issue("FARFIELD_GAUGE_PRESSURE_MISSING",
                               "farfield gauge_pressure not supplied; default is not assumed silently",
                               severity="warning", field="boundary.farfield.gauge_pressure"))

    # ---- walls / optional wall thermal & motion -------------------------
    wall_conditions: Dict[str, Any] = {}
    prof_walls = profile.get("wall_conditions") if isinstance(profile.get("wall_conditions"), Mapping) else {}
    for w in force_walls:
        spec = boundaries.get(w) if isinstance(boundaries.get(w), Mapping) else {}
        cond: Dict[str, Any] = {"type": "wall"}
        # study YAML only emits {"type":"wall"}; do not guess thermal defaults.
        for k in ("temperature", "heat_flux"):
            if isinstance(spec, Mapping) and spec.get(k) is not None:
                cond[k] = float(spec[k])
        pw = prof_walls.get(w) if isinstance(prof_walls, Mapping) and isinstance(prof_walls.get(w), Mapping) else {}
        cond.update(copy.deepcopy(dict(pw)))
        th = cond.get("thermal") if isinstance(cond.get("thermal"), Mapping) else {}
        mo = cond.get("motion") if isinstance(cond.get("motion"), Mapping) else {}
        if th:
            mode = str(th.get("mode", "")).lower()
            if mode not in ("temperature", "isothermal", "heat_flux", "adiabatic"):
                issues.append(_issue("INVALID_WALL_THERMAL_MODE", f"unsupported wall thermal mode: {mode}",
                                     field=f"wall_conditions.{w}.thermal.mode"))
            if mode in ("temperature", "isothermal") and _finite(th.get("temperature_k")) is None:
                issues.append(_issue("MISSING_WALL_TEMPERATURE", "wall temperature_k is required for isothermal wall",
                                     field=f"wall_conditions.{w}.thermal.temperature_k"))
        if mo:
            mode = str(mo.get("mode", "")).lower()
            if mode not in ("stationary", "rotating", "moving"):
                issues.append(_issue("INVALID_WALL_MOTION_MODE", f"unsupported wall motion mode: {mode}",
                                     field=f"wall_conditions.{w}.motion.mode"))
            if mode == "rotating":
                if _finite(mo.get("angular_speed_rad_s")) is None:
                    issues.append(_issue("MISSING_ROTATION_SPEED", "angular_speed_rad_s required", field=f"wall_conditions.{w}.motion.angular_speed_rad_s"))
                if _vec3(mo.get("axis_origin_m")) is None:
                    issues.append(_issue("MISSING_ROTATION_ORIGIN", "axis_origin_m required", field=f"wall_conditions.{w}.motion.axis_origin_m"))
                ad = normalize_direction(mo.get("axis_direction_m"))
                if ad is None:
                    issues.append(_issue("MISSING_ROTATION_AXIS", "axis_direction_m required", field=f"wall_conditions.{w}.motion.axis_direction_m"))
                else:
                    mo["axis_direction_m"] = ad
        wall_conditions[w] = cond

    # ---- reference / results --------------------------------------------
    results_in = sc.get("results") if isinstance(sc.get("results"), Mapping) else {}
    reference_in = results_in.get("reference") if isinstance(results_in.get("reference"), Mapping) else {}
    ref: Dict[str, Any] = {}
    for k in ("area", "length", "velocity", "density", "temperature"):
        val = _finite(reference_in.get(k))
        if val is not None:
            ref[k] = val
    for k in ("area", "velocity", "density"):
        if ref.get(k) is None or ref.get(k, 0) <= 0:
            issues.append(_issue("REFERENCE_REQUIRED_POSITIVE", f"results.reference.{k} must be finite > 0",
                                 field=f"results.reference.{k}"))
    for k in ("lift_axis", "drag_axis", "moment_axis"):
        if k in reference_in:
            ax = _axis_name(reference_in.get(k))
            if ax is None:
                issues.append(_issue("INVALID_REFERENCE_AXIS", f"{k} must be x|y|z", field=f"results.reference.{k}"))
            else:
                ref[k] = ax
    if "lift_axis" in ref and "drag_axis" in ref and ref["lift_axis"] == ref["drag_axis"]:
        issues.append(_issue("REFERENCE_AXES_COLLIDE", "lift_axis and drag_axis must differ", field="results.reference"))
    moments_in = results_in.get("moments") or []
    if isinstance(moments_in, str):
        moments_in = [moments_in]
    moments_zones = [str(x) for x in moments_in] if isinstance(moments_in, (list, tuple)) else []
    force_zones_cfg = [str(x) for x in (results_in.get("forces") or [])]
    if not force_zones_cfg:
        issues.append(_issue("RESULTS_FORCES_EMPTY", "results.forces is required", field="results.forces"))
    elif set(force_zones_cfg) != set(force_walls):
        issues.append(_issue("RESULT_VS_BOUNDARY_FORCE_WALL_MISMATCH",
                             "results.forces must match resolved force_wall zones",
                             detail={"results.forces": force_zones_cfg, "force_wall_zones": force_walls}))
    if moments_zones:
        if set(moments_zones) - set(force_walls):
            issues.append(_issue("RESULT_MOMENT_ZONE_NOT_FORCE_WALL", "results.moments contains zones outside force_wall",
                                 detail={"moments": moments_zones, "force_walls": force_walls}))
        if ref.get("length") is None or ref.get("length", 0) <= 0:
            issues.append(_issue("REFERENCE_LENGTH_REQUIRED_FOR_MOMENTS", "results.reference.length must be finite > 0 when moments requested", field="results.reference.length"))
        if ref.get("moment_axis") is None:
            issues.append(_issue("REFERENCE_MOMENT_AXIS_REQUIRED", "results.reference.moment_axis must be explicit when moments requested", field="results.reference.moment_axis"))
        mc = _vec3(results_in.get("moment_center"))
        if mc is None:
            issues.append(_issue("REFERENCE_MOMENT_CENTER_REQUIRED", "results.moment_center must be a finite 3-vector when moments requested", field="results.moment_center"))
    else:
        mc = None
    if force_zones_cfg and (ref.get("lift_axis") is None or ref.get("drag_axis") is None):
        issues.append(_issue("REFERENCE_AXES_REQUIRED", "lift_axis and drag_axis must be explicit for force coefficient projection",
                             field="results.reference"))
    # Study YAML only had 'direction'; canonicalise alias for generic extraction.
    force_extraction = {
        "flow_direction": direction,
        "drag_axis": ref.get("drag_axis"),
        "lift_axis": ref.get("lift_axis"),
        "moment_axis": ref.get("moment_axis"),
        "moment_center": mc,
        "projection_note": "Add flow_direction alias to cfg.boundary for _extract_forces; existing generic projection is XY-only, so 3D non-XY flow needs a new projection helper (not guessed here).",
    }
    if direction is not None and abs(direction[2]) > 1e-9:
        warnings.append(_issue("FORCE_PROJECTION_OUT_OF_XY_PLANE",
                               "generic _extract_forces projection is 2D XY; 3D z-flow force projection needs a new verified helper",
                               severity="warning", detail={"direction": direction}))

    # ---- fluid / material -----------------------------------------------
    fluid_in = sc.get("fluid") if isinstance(sc.get("fluid"), Mapping) else {}
    model = str(fluid_in.get("model") or "pressure-based").strip()
    if model not in SUPPORTED_SOLVER_MODELS:
        issues.append(_issue("UNSUPPORTED_SOLVER_MODEL", f"unsupported fluid.model: {model}", field="fluid.model"))
    visc = str(fluid_in.get("viscosity_model") or "laminar").strip()
    if visc not in SUPPORTED_VISCOSITY_MODELS:
        issues.append(_issue("UNSUPPORTED_VISCOSITY_MODEL", f"unsupported fluid.viscosity_model: {visc}", field="fluid.viscosity_model"))
    time_model = str(fluid_in.get("time") or "steady").strip().lower()
    if time_model not in SUPPORTED_TIMES:
        issues.append(_issue("UNSUPPORTED_TIME_MODEL", f"unsupported fluid.time: {time_model}", field="fluid.time"))
    if time_model != "steady":
        warnings.append(_issue("TRANSIENT_NOT_TRIAL_DEFAULT", "B1 smoke adapter skeleton is specified for steady trial; transient knobs not generated", severity="warning"))
    energy = bool(fluid_in.get("energy", False))
    if mach is not None and mach >= 0.3 and not energy:
        warnings.append(_issue("COMPRESSIBLE_ENERGY_OFF", "Mach>=0.3 but fluid.energy is false; physics/setup mismatch", severity="warning"))
    op_pressure = _finite(fluid_in.get("operating_pressure"))
    fluid_temp = _finite(fluid_in.get("temperature"))
    fluid_out: Dict[str, Any] = {"model": model, "viscosity_model": visc,
                                 "time": time_model, "energy": energy,
                                 "operating_pressure": op_pressure,
                                 "temperature": fluid_temp}
    mat = profile.get("material") if isinstance(profile.get("material"), Mapping) else None
    if mat is not None:
        mat = copy.deepcopy(dict(mat))
        if str(mat.get("viscosity_option", "")).lower() == "sutherland":
            su = mat.get("sutherland")
            if not isinstance(su, Mapping) or any(_finite(su.get(k)) is None for k in ("reference_viscosity", "reference_temperature", "effective_temperature")):
                issues.append(_issue("INVALID_SUTHERLAND_MATERIAL", "Sutherland material requires reference_viscosity/reference_temperature/effective_temperature", field="profile.material.sutherland"))
            if not mat.get("working_fluid"):
                issues.append(_issue("INVALID_MATERIAL", "profile.material.working_fluid is required", field="profile.material"))
    else:
        warnings.append(_issue("MATERIAL_PROFILE_NOT_SUPPLIED",
                               "no explicit material profile; generic _apply_material is reuse target; ideal-gas/Sutherland coefficients need profile + live readback for compressible trials",
                               severity="warning"))

    # ---- solve budget / policy ------------------------------------------
    solve_in = sc.get("solve") if isinstance(sc.get("solve"), Mapping) else {}
    requested_iters = solve_in.get("max_iterations")
    req_i = _finite(requested_iters)
    if requested_iters is not None and (req_i is None or req_i < 1 or int(req_i) != req_i):
        issues.append(_issue("INVALID_MAX_ITERATIONS", "solve.max_iterations must be a positive integer", field="solve.max_iterations"))
        req_i = None
    budget_profile = profile.get("budget") if isinstance(profile.get("budget"), Mapping) else {}
    combined_policy = {**dict(budget_profile), **policy}
    cap_raw = combined_policy.get("max_iterations_cap")
    cap = None
    if cap_raw is not None:
        cf = _finite(cap_raw)
        if cf is None or cf < 1 or int(cf) != cf:
            issues.append(_issue("INVALID_ITERATION_CAP", "execution max_iterations_cap must be a positive integer", field="execution_policy.max_iterations_cap"))
        else:
            cap = int(cf)
    if cap is not None and req_i is not None:
        effective_iters = int(min(int(req_i), cap))
    elif cap is not None:
        effective_iters = cap
    elif req_i is not None:
        effective_iters = int(req_i)
    else:
        effective_iters = None
        issues.append(_issue("MISSING_ITERATION_BUDGET", "either solve.max_iterations or an execution max_iterations_cap is required", field="solve.max_iterations"))
        warnings.append(_issue("ITERATION_BUDGET_MISSING", "no iteration budget available", severity="warning"))
    capped = bool(cap is not None and req_i is not None and cap < req_i)
    if capped:
        warnings.append(_issue("ITERATIONS_CAPPED_TO_POLICY",
                               f"solver YAML requests {int(req_i)} iterations; policy cap {cap} -> effective {effective_iters}",
                               severity="warning", detail={"requested": int(req_i), "cap": cap, "effective": effective_iters}))
    conv = solve_in.get("convergence")
    if conv is not None and not isinstance(conv, Mapping):
        issues.append(_issue("INVALID_CONVERGENCE_CRITERIA", "solve.convergence must be a mapping", field="solve.convergence"))
    monitors = solve_in.get("monitors") or []
    if not isinstance(monitors, (list, tuple)):
        issues.append(_issue("INVALID_MONITORS", "solve.monitors must be a list", field="solve.monitors"))
        monitors = []
    chunk = combined_policy.get("chunk_size", effective_iters or 1)
    ci = _finite(chunk)
    if ci is None or ci < 1 or int(ci) != ci:
        issues.append(_issue("INVALID_CHUNK_SIZE", "chunk_size must be a positive integer", field="execution_policy.chunk_size"))
        ci = 1
    timeout = _finite(combined_policy.get("wall_clock_timeout_s", profile.get("wall_clock_timeout_s")))
    if timeout is not None and timeout <= 0:
        issues.append(_issue("INVALID_WALL_CLOCK_TIMEOUT", "wall_clock_timeout_s must be > 0"))
    processors = _finite(solve_in.get("parallel"))
    if processors is None:
        processors = _finite(combined_policy.get("processor_count"))
    proc_count = int(processors) if processors is not None and processors >= 1 else None

    # ---- optional inventory / role coverage checks ----------------------
    inv_zones = _inventory_zones(inventory)
    inv_meta = _inventory_meta(inventory)
    inv_names = {z["name"] for z in inv_zones}
    inv_by_name = {z["name"]: z for z in inv_zones}
    if inv_zones:
        for z in farfield_zones + force_walls:
            if z not in inv_names:
                issues.append(_issue("INVENTORY_ZONE_MISSING", f"role zone {z!r} not found in mesh inventory", detail={"zone": z}))
        # all farfield-role zones in inventory must be covered by explicit farfield list
        inv_far = [z["name"] for z in inv_zones
                   if z["type"] in ("pressure-far-field", "pressure-farfield", "farfield")
                   or "farfield" in z["role_hints"] or "far-field" in z["role_hints"]]
        missing_far = sorted(set(inv_far) - set(farfield_zones))
        if missing_far:
            issues.append(_issue("FARFIELD_COVERAGE_INCOMPLETE",
                                 "mesh inventory contains farfield zones not covered by profile/binding; study YAML's single logical farfield is insufficient for multi-face farfield meshes",
                                 detail={"inventory_farfield_zones": inv_far, "selected": farfield_zones, "missing": missing_far}))
        for z in force_walls:
            if z in inv_by_name and inv_by_name[z]["type"] not in ("wall", "wall-solid"):
                issues.append(_issue("FORCE_WALL_TYPE_MISMATCH", f"force wall {z!r} inventory type is {inv_by_name[z]['type']!r}, expected wall"))
        inv_far_explicit = [z for z in inv_far if z]
        if inv_far_explicit and not any(z["type"] in ("pressure-far-field", "pressure-farfield", "farfield") for z in inv_zones):
            warnings.append(_issue("INVENTORY_FARFIELD_TYPE_MISSING", "farfield inventory zones have no pressure-far-field type; live type check mandatory", severity="warning"))
    elif inventory is not None:
        warnings.append(_issue("INVENTORY_UNREADABLE", "inventory supplied but no zones could be extracted", severity="warning"))
    fluid_zone = str(profile.get("fluid_cell_zone") or "")
    solid_zones = [str(x) for x in (profile.get("solid_cell_zones") or [])]
    if not fluid_zone and inv_zones:
        fluid_cand = [z["name"] for z in inv_zones if z["type"] in ("fluid", "fluid-cell", "fluid_region")]
        if len(fluid_cand) == 1:
            fluid_zone = fluid_cand[0]
    cell_zone_inv = [z for z in inv_zones if z["type"] in ("fluid", "solid", "fluid-cell", "fluid_region", "solid-cell")]
    if inv_zones and cell_zone_inv:
        if not fluid_zone:
            issues.append(_issue("FLUID_CELL_ZONE_UNRESOLVED", "fluid_cell_zone could not be resolved; provide profile.fluid_cell_zone"))
        elif inv_by_name.get(fluid_zone, {}).get("type") not in ("fluid", "fluid-cell", "fluid_region"):
            issues.append(_issue("FLUID_CELL_ZONE_TYPE_MISMATCH", f"{fluid_zone!r} is not inventory fluid type"))
        for sz in solid_zones:
            if sz in inv_by_name and inv_by_name[sz]["type"] not in ("solid", "solid-cell"):
                issues.append(_issue("SOLID_ZONE_TYPE_MISMATCH", f"profile solid zone {sz!r} is inventory type {inv_by_name[sz]['type']!r}"))
        inv_solid = [z["name"] for z in cell_zone_inv if z["type"] in ("solid", "solid-cell")]
        if inv_solid and not solid_zones:
            warnings.append(_issue("SOLID_ZONE_PRESENT_PROFILE_MISSING", "inventory has solid cell zone(s); profile.solid_cell_zones should identify them for explicit exclusion/live check",
                                   severity="warning", detail=inv_solid))
        if solid_zones and fluid_zone and set(solid_zones) & {fluid_zone}:
            issues.append(_issue("SOLID_FLUID_ZONE_OVERLAP", "solid and fluid cell zones overlap"))
    else:
        if not fluid_zone:
            warnings.append(_issue("FLUID_CELL_ZONE_NOT_SPECIFIED", "fluid_cell_zone not specified and not resolvable from inventory; live zone selection mandatory", severity="warning"))

    # mesh SHA pin
    expected_sha = str(profile.get("mesh_sha256_expected") or profile.get("mesh_sha256") or "").strip().upper()
    inv_sha = str(inv_meta.get("sha256") or "").strip().upper()
    if expected_sha and inv_sha and expected_sha != inv_sha:
        issues.append(_issue("MESH_SHA_MISMATCH", "profile mesh SHA does not match inventory SHA",
                             detail={"profile": expected_sha, "inventory": inv_sha}))
    if inv_meta.get("mesh_file") and mesh_file and str(inv_meta["mesh_file"]) != mesh_file:
        warnings.append(_issue("INVENTORY_MESH_PATH_DIFFERS", "solver YAML mesh_file differs from inventory.mesh_file",
                               severity="warning", detail={"yaml": mesh_file, "inventory": inv_meta["mesh_file"]}))
    if not expected_sha:
        warnings.append(_issue("MESH_SHA_NOT_PINNED", "profile.mesh_sha256_expected not set; runner must still hash/verify mesh before/after", severity="warning"))
    if mesh_mode != "manual":
        warnings.append(_issue("MESH_MODE_NOT_MANUAL", "B1 existing-mesh adapter expects mesh_mode=manual; no meshing is performed", severity="warning"))

    # output files / overwrite safety
    out_dir = str(profile.get("output_dir") or sc.get("output_dir") or "")
    trial_name = str(profile.get("trial_name") or name or "b1_trial")
    case_out = str(profile.get("case_out") or ((out_dir.rstrip("/\\") + "/" + trial_name + ".cas.h5") if out_dir else f"{trial_name}.cas.h5"))
    data_out = str(profile.get("data_out") or ((out_dir.rstrip("/\\") + "/" + trial_name + ".dat.h5") if out_dir else f"{trial_name}.dat.h5"))
    snapshot_out = str(profile.get("snapshot_out") or ((out_dir.rstrip("/\\") + "/" + trial_name + "_snapshot.json") if out_dir else f"{trial_name}_snapshot.json"))
    transcript_out = str(profile.get("transcript_out") or ((out_dir.rstrip("/\\") + "/" + trial_name + "_transcript.txt") if out_dir else f"{trial_name}_transcript.txt"))
    result_out = str(profile.get("result_out") or ((out_dir.rstrip("/\\") + "/" + trial_name + "_result.json") if out_dir else f"{trial_name}_result.json"))
    if os_path_key(case_out) in (os_path_key(mesh_file), os_path_key(data_out)) or os_path_key(data_out) == os_path_key(mesh_file):
        issues.append(_issue("OUTPUT_PATH_COLLISION", "case/data output collides with input mesh or each other",
                             detail={"mesh": mesh_file, "case_out": case_out, "data_out": data_out}))
    if not out_dir:
        issues.append(_issue("MISSING_OUTPUT_DIR", "output_dir (or profile.output_dir) is required for new B1 evidence",
                             field="output_dir"))

    # ---- assemble normalised config -------------------------------------
    config: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "name": name, "dimension": dimension, "mesh_mode": mesh_mode,
        "geometry_units": units,
        "mesh": {"file": mesh_file, "sha256_expected": expected_sha or None,
                 "inventory_sha256": inv_sha or None,
                 "inventory_meta": inv_meta},
        "roles": {"farfield_zones": farfield_zones,
                  "force_wall_zones": force_walls,
                  "moment_wall_zones": moments_zones,
                  "fluid_cell_zones": [fluid_zone] if fluid_zone else [],
                  "solid_cell_zones": solid_zones,
                  "exclude_solid_zone": bool(profile.get("exclude_solid_zone", bool(solid_zones))),
                  "unassigned_yaml_boundaries": unassigned_yaml},
        "boundary": {"farfield": ff_spec, "walls": wall_conditions},
        "reference": ref,
        "results": {"forces": force_zones_cfg, "moments": moments_zones,
                    "moment_center": mc},
        "force_extraction": force_extraction,
        "fluid": fluid_out,
        "material_profile": mat,
        "solve": {"max_iterations_requested": int(req_i) if req_i is not None else None,
                  "max_iterations_cap": cap,
                  "max_iterations_effective": effective_iters,
                  "iterations_capped": capped,
                  "convergence": copy.deepcopy(dict(conv)) if isinstance(conv, Mapping) else conv,
                  "monitors": list(monitors),
                  "parallel": proc_count,
                  "chunk_size": int(ci),
                  "wall_clock_timeout_s": timeout,
                  "initialize_method": str(combined_policy.get("initialize", solve_in.get("initialize", "hybrid"))),
                  "stop_on_convergence": bool(combined_policy.get("stop_on_residual", False))},
        "execution": {"mode": "solver", "ui_mode": "no_gui", "precision": "double",
                      "processor_count": proc_count or 2,
                      "runtime_lock": True, "require_resources": True, "procguard": True,
                      "scratch_temp_isolation": True,
                      "overwrite_policy": "refuse_existing_outputs",
                      "output_dir": out_dir, "case_out": case_out, "data_out": data_out,
                      "snapshot_out": snapshot_out, "transcript_out": transcript_out,
                      "result_out": result_out,
                      "trial_id": str(profile.get("trial_id") or trial_name),
                      "profile_supplied": bool(profile)},
        "provenance": {"solver_config_source": "study_plan.render_case_solver_config",
                       "profile_keys": sorted(profile.keys()),
                       "policy_keys": sorted(policy.keys())},
    }

    # ---- ordered semantic operations & reuse/gap mapping ----------------
    ops: List[Dict[str, Any]] = []
    def op(name: str, *, impl: str, params: Mapping[str, Any],
           readback: Sequence[str], reuse: Optional[str] = None,
           gap: Optional[str] = None) -> None:
        ops.append({"order": len(ops) + 1, "op": name, "impl": impl,
                    "params": copy.deepcopy(dict(params)),
                    "reuse": reuse, "gap": gap,
                    "live_readback_required": list(readback)})

    op("managed_session.launch", impl="new_b1_runtime_guard (wrap existing launch_fluent pattern)",
       params={"mode": "solver", "ui_mode": "no_gui", "precision": "double",
               "processor_count": config["execution"]["processor_count"],
               "dimension": dimension, "runtime_lock": True,
               "require_resources": True, "procguard": True,
               "scratch_temp_isolation": True, "overwrite_policy": "refuse_existing_outputs",
               "resources_gate": {k: v for k, v in combined_policy.items()
                                  if k in ("min_free_phys_gb", "min_free_commit_gb", "max_cells", "max_rss_gb")}},
       readback=["session_started", "runtime_lock_acquired", "resources_ok", "cleanup_ownership_registered"],
       reuse="cfdautopipe.runtime_lock/procguard/resources.require_resources; A3 scripts launch sequence (launch_fluent solver/no_gui/double)",
       gap="generic service.run_fluent_plan/run_fluent_real do NOT establish scratch/TEMP isolation/resource gate/runtime_lock; new B1 managed runner must wrap them; do not rely on run_fluent_real alone")
    op("mesh.load_existing", impl="reuse PyFluent solver read of .msh.h5 (A3 pattern), never mesh generation",
       params={"file": mesh_file, "sha256_expected": expected_sha or None,
               "dimension": dimension, "mesh_loaded_headless": True},
       readback=["mesh_loaded", "mesh_sha256_before", "mesh_sha256_verified"],
       reuse="scripts/run_ansr_a3_solver.py: PyFluent read_mesh path / settings.file.read_mesh (.msh.h5); generic service run_fluent_real uses read_mesh for .msh/.msh.h5",
       gap="add explicit SHA pin + refuse existing outputs before launch; A3 hardcoded mesh whitelist/ANS R paths must be removed into inventory/profile")
    op("live_preflight.zones", impl="new_b1_readonly_preflight", params={
        "farfield_zones": farfield_zones, "force_wall_zones": force_walls,
        "moment_wall_zones": moments_zones,
        "fluid_cell_zones": config["roles"]["fluid_cell_zones"],
        "solid_cell_zones": solid_zones, "exclude_solid_zone": config["roles"]["exclude_solid_zone"],
        "expected_farfield_type": "pressure-far-field"},
       readback=["cell_zones", "boundary_zones", "solid_zone_not_solver_fluid", "all_expected_roles_present"],
       reuse="cfdautopipe.mesh_contract binding roles + A3 pre/post read-only inspect pattern",
       gap="live actual BC types and solid-zone exclusion must be read back after load; FTM Update Boundaries readback is not sufficient")
    op("setup.solver_type_and_time", impl="reuse service._apply_solver_type + _apply_solver_time",
       params={"model": model, "time": time_model},
       readback=["solver_state.type", "solver_state.time"],
       reuse="cfdautopipe.service.solve._apply_solver_type / _tools.set_solver_type; _apply_solver_time / _tools.set_solver_time",
       gap="ANSR A3 script hardcoded density-based-implicit; adapter supplies values from YAML (must remove script hardcode in B1 runner)")
    op("setup.energy", impl="reuse service._apply_energy / tools.set_energy",
       params={"energy": energy},
       readback=["energy_enabled"],
       reuse="cfdautopipe.service.solve._apply_energy; cfdautopipe.tools.set_energy")
    op("setup.material", impl="reuse generic material tools + profile extension where ideal-gas/Sutherland requested",
       params={"profile": mat, "fluid_density": fluid_in.get("density"),
               "fluid_viscosity": fluid_in.get("viscosity"),
               "thermal_conductivity": fluid_in.get("thermal_conductivity"),
               "specific_heat": fluid_in.get("specific_heat")},
       readback=["material_state", "density_option", "viscosity_option"],
       reuse="cfdautopipe.service.solve._apply_material -> tools.set_material / set_material_ideal_gas",
       gap="generic _apply_material does not set Sutherland three-coefficient values/effective-temperature from profile; extract verified material_after sequence from scripts/run_ansr_a3_solver.py setup (was hardcoded) into adapter helper; must live readback")
    op("setup.viscous", impl="reuse service._apply_viscous / tools.set_viscous_model",
       params={"viscosity_model": visc},
       readback=["viscous_model"],
       reuse="cfdautopipe.service.solve._apply_viscous; cfdautopipe.tools.set_viscous_model",
       gap="A3 hardcoded spalart-allmaras; remove script constants, supply from YAML fluid.viscosity_model")
    op("setup.boundaries_farfield", impl="reuse boundary.apply_boundary/_apply_boundary_conditions with adapter-expanded farfield zone list",
       params={"zones": farfield_zones, "spec": ff_spec, "normalized_alias_fields": ["direction", "flow_direction"]},
       readback=["boundary_zones[zone].present", "boundary_zones[zone].type=pressure-far-field", "mach", "direction", "gauge_pressure", "temperature", "turbulent_viscosity_ratio (if specified)"],
       reuse="cfdautopipe.boundary._farfield; service.solve._apply_boundary_conditions phase1 retype + phase2 apply",
       gap="study YAML names one logical farfield while mesh has six face zones; profile/binding must expand all zones; generic retype currently trusts set_zone_type even if value/readback uncertain -> add strict type/value readback; do not reuse old A3 farfield hardcode list")
    op("setup.walls_thermal_motion", impl="profile-driven wall thermal/motion; reuse boundary._wall only for temperature/heat_flux; rotating/moving wall = extracted A3 helper",
       params={"wall_conditions": wall_conditions},
       readback=["wall.momentum.wall_motion", "wall.momentum.shear_condition", "wall.momentum.rotating", "wall.momentum.rotation_speed", "wall.momentum.rotation_axis_origin_m", "wall.momentum.rotation_axis_direction_m", "wall.thermal.thermal_condition", "wall.thermal.temperature_k", "wall.thermal.material"],
       reuse="cfdautopipe.boundary._wall for isothermal/heat flux; A3 wall momentum/thermal setup sequence from scripts/run_ansr_a3_solver.py (verified on this mesh)",
       gap="generic boundary._wall has no rotating/moving-wall handling and only applies study YAML wall type; wall motion/origin/axis/speed must come from explicit B1 profile, not hidden global defaults; extract from A3 script into reusable helper")
    op("setup.reference_values", impl="new/extracted B1 reference_values helper from A3 verified setter",
       params={"area": ref.get("area"), "length": ref.get("length"),
               "velocity": ref.get("velocity"), "density": ref.get("density"),
               "temperature": ref.get("temperature"), "moment_center": mc,
               "moment_axis": ref.get("moment_axis")},
       readback=["reference_values.area", "reference_values.length", "reference_values.velocity", "reference_values.density", "reference_values.temperature"],
       reuse="scripts/run_ansr_a3_solver.py reference_set/reference_state verified setup sequence (set_state on reference_values)",
       gap="generic service.run_fluent_plan/run_fluent_real do not set Fluent reference_values; only _extract_forces uses reference for coefficients. Must set in case for consistency and read back; A3 constants hardcoded (D_M/AREA/V_MS/RHO) must come from adapter config")
    op("setup.convergence_monitors", impl="reuse run_fluent_real residual criteria/monitors code path",
       params={"convergence": config["solve"]["convergence"], "monitors": config["solve"]["monitors"]},
       readback=["convergence_criteria_readback, if any", "monitors_created, if any"],
       reuse="cfdautopipe.service.solve.run_fluent_real residual criteria + monitor report_plots setup; tools.set_monitors",
       gap="Smoke trial must not equate reaching residual threshold with convergence; record residual series and convergence_claimed=false unless explicitly evaluated")
    op("initialize", impl="reuse service._apply_initialize / tools.initialize", params={"method": config["solve"]["initialize_method"]},
       readback=["initialize_done"], reuse="cfdautopipe.service.solve._apply_initialize; cfdautopipe.tools.initialize; A3 initialize flow",
       gap="A3 first-result recorded initialize='' and initialize_s=4.42; specify method explicitly in policy/profile ('hybrid' default) and live-check; never silently skip initialization")
    op("iterate_with_budget", impl="new B1 bounded chunk wrapper (reuse tools.iterate / A3 chunk loop)",
       params={"iterations_effective": effective_iters, "iterations_requested": int(req_i) if req_i is not None else None,
               "cap": cap, "chunk_size": int(ci), "wall_clock_timeout_s": timeout,
               "stop_on_convergence": bool(combined_policy.get("stop_on_residual", False))},
       readback=["iterations_completed", "residuals", "diverged", "nan_or_inf", "negative_volume", "wall_clock_s"],
       reuse="cfdautopipe.tools.iterate (or PyFluent iterate); A3 scripts/continue_ansr_a3_solver.py chunked iteration + per-chunk force history/monitor pattern",
       gap="hard cap at min(YAML max_iterations, approved cap); no auto-continue/auto-rescue; generic run_fluent_real runs cfg.solve.max_iterations without external authorization cap or chunk snapshots -> new bounded iteration wrapper needed")
    op("extract_forces", impl="reuse tools.report_forces/service._extract_forces with normalized flow_direction alias",
       params={"surfaces": force_walls, "reference": ref, "drag_axis": ref.get("drag_axis"), "lift_axis": ref.get("lift_axis"),
               "flow_direction": direction, "moment_center": mc, "moment_axis": ref.get("moment_axis")},
       readback=["forces_complete", "force_zones_measured", "net_pressure_N", "net_viscous_N", "net_total_N", "CL/CD if reference complete"],
       reuse="cfdautopipe.tools.report_forces -> service._extract_forces; verified get_forces(option='forces', domain='mixture')",
       gap="study YAML uses key 'direction' while _extract_forces looks for 'flow_direction'; adapter adds alias. _extract_forces hardcodes direction_vector=[1,0,0] and 2D XY projection; first trial alpha0 [+X] is compatible; generic 3D/non-XY flow needs new projection helper and live verification. Raw force fields and A3 direction/axis caveats must be recorded; do not claim validated CD/CL.")
    if moments_zones:
        op("extract_moments", impl="reuse tools.report_forces/service._extract_moments or A3 moment read pattern",
           params={"surfaces": moments_zones, "reference": ref, "moment_center": mc, "moment_axis": ref.get("moment_axis")},
           readback=["moments_complete", "moment_center", "moment_axis", "total-moment", "total-moment-coeff"],
           reuse="cfdautopipe.service._extract_moments; A3 postprocess get_forces(option='moments', momentum_center/axis, direction_vector) verified read-only pattern",
           gap="generic _extract_moments hardcodes direction_vector [1,0,0], pressure_coordinate z and uses reference moment_axis; trial requests moment axis x & center [0,0,0], needs live readback; when moments not configured no claim.")
    op("save_case_data_new_paths", impl="reuse cloud tools.write_case / A3 save_case sequence with pre-absence guard",
       params={"case_out": case_out, "data_out": data_out, "save_format": "h5"},
       readback=["case_saved", "data_saved", "result_files"],
       reuse="cfdautopipe.tools.write_case / A3 save_case (TUI file/write-case-data verified)",
       gap="refuse existing files; new independent output dir; never write old A2/A3 paths")
    op("cleanup_and_residue_gate", impl="reuse procguard.GUARD.close + runtime_lock context exit + residue scan from A3 scripts",
       params={"require_residue_empty": True, "runtime_lock_release": True, "keep_evidence": True},
       readback=["cleanup.residue_after", "cleanup.cleanup_ok", "runtime_lock_released", "no_heavy_processes"],
       reuse="cfdautopipe.procguard; runtime_lock; A3 cleanup/residue scan pattern; FTM managed sessions",
       gap="generic run_fluent_real only calls procguard on success/failure paths; B1 runner must guarantee cleanup in finally and record residue; lock status explicitly recorded")
    op("emit_run_snapshot", impl="reuse cfdautopipe.run_snapshot v2 builder/writer + B1 metadata bridge",
       params={"snapshot_out": snapshot_out, "trial_id": config["execution"]["trial_id"],
               "adapter_plan_sha256": None},
       readback=["snapshot_written", "snapshot_path", "snapshot_error"],
       reuse="cfdautopipe.run_snapshot.build_result_snapshot + write_result_snapshot (v2 offline-tested by platform owners)",
       gap="B1 adapter result -> snapshot schema bridge is new in b1_runner and must be validated offline/live; snapshot is published after cleanup so cleanup/live readback are recorded truthfully")
    # fill plan hash into snapshot op only after hashing other deterministic fields

    live_requirements = {
        "preflight": list(PREFLIGHT_READBACK_SCHEMA.keys()) + ["solid_zone_not_solver_fluid", "all_expected_roles_present"],
        "postrun": list(POSTRUN_READBACK_SCHEMA.keys()),
        "schema_help": {"preflight": PREFLIGHT_READBACK_SCHEMA, "postrun": POSTRUN_READBACK_SCHEMA},
    }

    solver_hash = sha256_json(sc)
    status = _expected_plan_status(issues, warnings)
    plan: Dict[str, Any] = {"schema_version": SCHEMA_VERSION, "status": status,
                            "issues": issues, "warnings": warnings,
                            "config": config, "operations": ops,
                            "live_readback_requirements": live_requirements,
                            "solver_config_sha256": solver_hash,
                            "adapter_plan_sha256": None}
    # Stable plan hash excludes its own hash.
    plan["adapter_plan_sha256"] = sha256_json(plan)
    # Put that hash in the snapshot op params (recompute final hash once).
    for o in plan["operations"]:
        if o["op"] == "emit_run_snapshot":
            o["params"]["adapter_plan_sha256"] = sha256_json({k: v for k, v in plan.items() if k != "adapter_plan_sha256"})
    plan["adapter_plan_sha256"] = sha256_json({k: v for k, v in plan.items() if k != "adapter_plan_sha256"})
    return plan


def os_path_key(path: str) -> str:
    """Normalize a path string for pure collision checks without touching disk."""
    p = str(path or "").strip().replace("\\", "/")
    while "//" in p:
        p = p.replace("//", "/")
    return p.rstrip("/").lower()


def _zone_map(readback: Any) -> Dict[str, Dict[str, Any]]:
    raw = readback.get("cell_zones") if isinstance(readback, Mapping) else None
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            if isinstance(v, Mapping):
                out[str(k)] = dict(v)
            else:
                out[str(k)] = {"type": str(v), "active": True, "solver_include": True}
    elif isinstance(raw, (list, tuple)):
        for z in raw:
            if isinstance(z, Mapping) and z.get("name"):
                out[str(z["name"])] = dict(z)
    return out


def validate_live_readback(plan: Mapping[str, Any], readback: Mapping[str, Any],
                           *, phase: str = "preflight",
                           require_snapshot: bool = True) -> Dict[str, Any]:
    """Pure gate for a synthetic/live readback dict.  Does not import Fluent.

    phase='preflight' checks loaded mesh/roles/setup readbacks; phase='postrun'
    additionally checks iteration budget, divergence flags, forces/moments,
    saved files, snapshot, cleanup.  Any missing expected readback is an error
    (fail-closed), never a silent pass.
    """
    issues: List[Dict[str, Any]] = []
    if not isinstance(plan, Mapping) or not isinstance(plan.get("config"), Mapping):
        return {"ok": False, "status": STATUS_PREFLIGHT_FAIL if phase == "preflight" else STATUS_POSTRUN_FAIL,
                "issues": [_issue("INVALID_PLAN", "adapter plan/config missing")]}
    cfg = plan["config"]
    if not isinstance(readback, Mapping):
        readback = {}
    roles = cfg.get("roles") or {}
    boundary_cfg = cfg.get("boundary") if isinstance(cfg.get("boundary"), Mapping) else {}
    ff = boundary_cfg.get("farfield") if isinstance(boundary_cfg.get("farfield"), Mapping) else {}
    ref = cfg.get("reference") or {}
    fluid = cfg.get("fluid") if isinstance(cfg.get("fluid"), Mapping) else {}
    model = str(fluid.get("model") or "pressure-based")
    time_model = str(fluid.get("time") or "steady")
    energy = bool(fluid.get("energy", False))
    visc = str(fluid.get("viscosity_model") or "laminar")
    mat = cfg.get("material_profile") if isinstance(cfg.get("material_profile"), Mapping) else None

    if phase == "preflight":
        if readback.get("mesh_loaded") is not True:
            issues.append(_issue("MESH_LOAD_FAILED", "mesh_loaded readback is not true"))
        exp_sha = cfg.get("mesh", {}).get("sha256_expected")
        got_sha = str(readback.get("mesh_sha256") or "").upper()
        if exp_sha and got_sha != str(exp_sha).upper():
            issues.append(_issue("MESH_SHA_MISMATCH", "loaded mesh SHA does not match pinned expected SHA",
                                 detail={"expected": exp_sha, "got": got_sha or None}))
        elif not exp_sha and not got_sha:
            issues.append(_issue("MESH_SHA_UNVERIFIED", "no mesh SHA readback"))
        # cell zones incl solid exclusion
        zmap = _zone_map(readback)
        fluid_expected = roles.get("fluid_cell_zones") or []
        for fz in fluid_expected:
            if fz not in zmap:
                issues.append(_issue("FLUID_ZONE_MISSING_LIVE", f"expected fluid cell zone {fz!r} not live", detail={"zone": fz}))
            elif not _has_solver_include(zmap[fz]):
                issues.append(_issue("FLUID_ZONE_NOT_SOLVER_INCLUDED", f"fluid cell zone {fz!r} inactive/excluded live"))
        for sz in (roles.get("solid_cell_zones") or []):
            if sz in zmap:
                z = zmap[sz]
                # explicit solver_include must be false OR active false; unknown is fail-closed
                if _has_solver_include(z) and z.get("solver_include") is not False and z.get("active") is not False:
                    issues.append(_issue("SOLID_ZONE_NOT_EXCLUDED", f"solid zone {sz!r} is still solver-included/active live", detail=z))
            elif roles.get("exclude_solid_zone"):
                issues.append(_issue("SOLID_ZONE_NOT_FOUND_FOR_CHECK", f"expected solid zone {sz!r} missing from live readback"))
        # Any other live solid cell zone still solver-active is fail-closed too:
        # never silently solve a solid zone just because profile did not name it.
        for zname, z in zmap.items():
            if str(z.get("type", "")).lower() in ("solid", "solid-cell"):
                if z.get("excluded_verified") is True:
                    continue
                if _has_solver_include(z):
                    msg = f"solid zone {zname!r} is still solver-included/active live"
                    if not any(i.get("code") == "SOLID_ZONE_NOT_EXCLUDED" and i.get("message") == msg for i in issues):
                        issues.append(_issue("SOLID_ZONE_NOT_EXCLUDED", msg, detail=z))
        # boundary zones (farfields + walls)
        bmap = readback.get("boundary_zones")
        if not isinstance(bmap, Mapping):
            issues.append(_issue("BOUNDARY_READBACK_MISSING", "boundary_zones readback missing"))
            bmap = {}
        for fz in (roles.get("farfield_zones") or []):
            zb = bmap.get(fz)
            if not isinstance(zb, Mapping) or zb.get("present") is False:
                issues.append(_issue("FARFIELD_ZONE_MISSING_LIVE", f"farfield zone {fz!r} not present live", detail={"zone": fz}))
                continue
            typ = str(zb.get("type", "")).lower().replace("_", "-")
            if typ not in ("pressure-far-field", "pressure-farfield"):
                issues.append(_issue("FARFIELD_LIVE_TYPE_MISMATCH", f"farfield zone {fz!r} live type is {typ!r}, expected pressure-far-field", detail={"zone": fz, "actual": typ}))
            for key, target in (("mach", ff.get("mach")), ("gauge_pressure", ff.get("gauge_pressure")),
                                ("temperature", ff.get("temperature")),
                                ("turbulent_viscosity_ratio", ff.get("turbulent_viscosity_ratio")),
                                ("turbulent_intensity", ff.get("turbulent_intensity"))):
                if target is not None:
                    got = _finite(zb.get(key))
                    if got is None or not _close(got, target):
                        issues.append(_issue("FARFIELD_VALUE_MISMATCH", f"farfield {fz}.{key} readback mismatch", detail={"zone": fz, "expected": target, "got": zb.get(key)}))
            if ff.get("direction") is not None:
                gotd = normalize_direction(zb.get("direction"))
                expd = normalize_direction(ff.get("direction"))
                if gotd is None or expd is None or any(abs(gotd[i] - expd[i]) > 1e-5 for i in range(3)):
                    issues.append(_issue("FARFIELD_DIRECTION_MISMATCH", f"farfield {fz}.direction readback mismatch", detail={"zone": fz, "expected": ff.get("direction"), "got": zb.get("direction")}))
        wall_rb = readback.get("wall_conditions") if isinstance(readback.get("wall_conditions"), Mapping) else {}
        for w in (roles.get("force_wall_zones") or []):
            zb = bmap.get(w)
            if not isinstance(zb, Mapping) or zb.get("present") is False:
                issues.append(_issue("FORCE_WALL_MISSING_LIVE", f"force wall {w!r} not present live", detail={"zone": w}))
            elif str(zb.get("type", "")).lower() != "wall":
                issues.append(_issue("FORCE_WALL_LIVE_TYPE_MISMATCH", f"force wall {w!r} live type is {zb.get('type')!r}, expected wall"))
            wc = (cfg.get("boundary", {}).get("walls") or {}).get(w, {})
            expected_th = wc.get("thermal") if isinstance(wc, Mapping) else None
            expected_mo = wc.get("motion") if isinstance(wc, Mapping) else None
            live_w = wall_rb.get(w) if isinstance(wall_rb, Mapping) else None
            if (expected_th or expected_mo) and not isinstance(live_w, Mapping):
                issues.append(_issue("WALL_CONDITION_READBACK_MISSING", f"wall {w!r} thermal/motion readback missing"))
                continue
            if isinstance(live_w, Mapping):
                if isinstance(expected_th, Mapping):
                    mode = str(expected_th.get("mode", "")).lower()
                    if mode in ("temperature", "isothermal"):
                        got = _finite(live_w.get("temperature_k"))
                        exp = _finite(expected_th.get("temperature_k"))
                        if got is None or exp is None or not _close(got, exp):
                            issues.append(_issue("WALL_TEMPERATURE_MISMATCH", f"wall {w!r} temperature readback mismatch", detail={"expected": exp, "got": live_w.get("temperature_k")}))
                        if str(live_w.get("thermal_condition", "")).lower() not in ("temperature", "isothermal"):
                            issues.append(_issue("WALL_THERMAL_MODE_MISMATCH", f"wall {w!r} thermal_condition readback is {live_w.get('thermal_condition')!r}"))
                        if expected_th.get("material") and str(live_w.get("thermal_material", "")).lower() != str(expected_th.get("material")).lower():
                            issues.append(_issue("WALL_THERMAL_MATERIAL_MISMATCH", f"wall {w!r} thermal material readback is {live_w.get('thermal_material')!r}"))
                if isinstance(expected_mo, Mapping):
                    mm = str(expected_mo.get("mode", "")).lower()
                    if mm in ("rotating", "moving"):
                        if str(live_w.get("wall_motion", "")).lower() not in ("moving wall", "moving-wall", "moving"):
                            issues.append(_issue("WALL_MOTION_MISMATCH", f"wall {w!r} wall_motion readback is {live_w.get('wall_motion')!r}"))
                        if mm == "rotating" and live_w.get("rotating") is not True:
                            issues.append(_issue("WALL_ROTATING_FLAG_MISMATCH", f"wall {w!r} rotating readback is not true"))
                        if mm == "rotating":
                            exp_sp = _finite(expected_mo.get("angular_speed_rad_s"))
                            got_sp = _finite(live_w.get("rotation_speed_rad_s"))
                            if exp_sp is None or got_sp is None or not _close(got_sp, exp_sp):
                                issues.append(_issue("WALL_ROTATION_SPEED_MISMATCH", f"wall {w!r} rotation speed readback mismatch", detail={"expected": exp_sp, "got": live_w.get("rotation_speed_rad_s")}))
                            ax_exp = normalize_direction(expected_mo.get("axis_direction_m"))
                            ax_got = normalize_direction(live_w.get("rotation_axis_direction_m"))
                            if ax_exp is None or ax_got is None or any(abs(ax_exp[i] - ax_got[i]) > 1e-5 for i in range(3)):
                                issues.append(_issue("WALL_ROTATION_AXIS_MISMATCH", f"wall {w!r} rotation axis readback mismatch", detail={"expected": ax_exp, "got": live_w.get("rotation_axis_direction_m")}))
                            org_exp = _vec3(expected_mo.get("axis_origin_m")); org_got = _vec3(live_w.get("rotation_axis_origin_m"))
                            if org_exp is None or org_got is None or any(abs(org_exp[i] - org_got[i]) > 1e-7 for i in range(3)):
                                issues.append(_issue("WALL_ROTATION_ORIGIN_MISMATCH", f"wall {w!r} rotation origin readback mismatch", detail={"expected": org_exp, "got": live_w.get("rotation_axis_origin_m")}))
                if expected_mo.get("shear_condition") and str(live_w.get("shear_condition", "")).lower() != str(expected_mo.get("shear_condition")).lower():
                    issues.append(_issue("WALL_SHEAR_MISMATCH", f"wall {w!r} shear_condition readback mismatch"))
        # solver/material/viscous/energy
        ss = readback.get("solver_state") or {}
        if not isinstance(ss, Mapping):
            issues.append(_issue("SOLVER_STATE_READBACK_MISSING", "solver_state readback missing"))
        else:
            actual_type = str(ss.get("type", "")).lower()
            expected_type = model.lower()
            if expected_type == "density-based":
                expected_type = "density-based-implicit"
            if actual_type != expected_type:
                issues.append(_issue("SOLVER_TYPE_MISMATCH", f"solver live type {actual_type!r} != {expected_type!r}"))
            if str(ss.get("time", "")).lower() != time_model:
                issues.append(_issue("SOLVER_TIME_MISMATCH", f"solver live time {ss.get('time')!r} != {time_model!r}"))
        if readback.get("energy_enabled") is not energy:
            issues.append(_issue("ENERGY_STATE_MISMATCH", f"energy_enabled live {readback.get('energy_enabled')!r} != {energy!r}"))
        if str(readback.get("viscous_model", "")).lower() != visc.lower():
            issues.append(_issue("VISCOUS_MODEL_MISMATCH", f"viscous live {readback.get('viscous_model')!r} != {visc!r}"))
        if mat is not None:
            ms = readback.get("material_state")
            if not isinstance(ms, Mapping):
                issues.append(_issue("MATERIAL_READBACK_MISSING", "material_state readback missing for explicit material profile"))
            else:
                if str(mat.get("density_option", "")).lower().replace("_", "-") == "ideal-gas":
                    if "ideal" not in str(ms.get("density_option", "")).lower().replace("_", "-"):
                        issues.append(_issue("MATERIAL_DENSITY_MISMATCH", f"material density option {ms.get('density_option')!r} != ideal-gas"))
                if str(mat.get("viscosity_option", "")).lower() == "sutherland":
                    if "sutherland" not in str(ms.get("viscosity_option", "")).lower():
                        issues.append(_issue("MATERIAL_VISCOSITY_MISMATCH", f"material viscosity option {ms.get('viscosity_option')!r} != sutherland"))
                    exp_su = mat.get("sutherland") if isinstance(mat.get("sutherland"), Mapping) else {}
                    got_su = ms.get("sutherland") if isinstance(ms.get("sutherland"), Mapping) else {}
                    for key, expected in exp_su.items():
                        ev = _finite(expected)
                        if ev is None:
                            continue
                        gv = _finite(got_su.get(key))
                        if gv is None or not _close(gv, ev):
                            issues.append(_issue("MATERIAL_SUTHERLAND_MISMATCH", f"material Sutherland {key} readback mismatch", detail={"expected": ev, "got": got_su.get(key)}))
                for key in ("specific_heat", "thermal_conductivity"):
                    ev = _finite(mat.get(key))
                    if ev is None:
                        continue
                    raw_got = ms.get(key)
                    if isinstance(raw_got, Mapping):
                        raw_got = raw_got.get("value")
                    gv = _finite(raw_got)
                    if gv is None or not _close(gv, ev):
                        issues.append(_issue("MATERIAL_PROPERTY_MISMATCH", f"material {key} readback mismatch", detail={"expected": ev, "got": raw_got}))
        # reference values
        rvb = readback.get("reference_values") if isinstance(readback.get("reference_values"), Mapping) else {}
        for k in ("area", "length", "velocity", "density", "temperature"):
            exp = _finite(ref.get(k))
            if exp is None:
                continue
            got = _finite(rvb.get(k))
            if got is None or not _close(got, exp):
                issues.append(_issue("REFERENCE_VALUE_MISMATCH", f"reference_values.{k} readback mismatch", detail={"expected": exp, "got": rvb.get(k)}))
        ok = not any(i["severity"] == "error" for i in issues)
        return {"ok": ok, "phase": "preflight", "status": STATUS_PREFLIGHT_OK if ok else STATUS_PREFLIGHT_FAIL,
                "issues": issues, "checked": ["mesh", "cell_zones", "farfield_zones", "force_walls", "wall_conditions", "solver_state", "material_state", "reference_values"]}

    if phase != "postrun":
        return {"ok": False, "phase": phase, "status": STATUS_POSTRUN_FAIL,
                "issues": [_issue("UNKNOWN_PHASE", f"unknown readback phase {phase!r}")]}

    # ---- postrun gate ----------------------------------------------------
    eff = (cfg.get("solve") or {}).get("max_iterations_effective")
    comp = readback.get("iterations_completed")
    if eff is None or _finite(comp) is None or int(_finite(comp) or -1) != int(eff):
        issues.append(_issue("ITERATION_COUNT_MISMATCH", "iterations_completed does not equal authorized effective budget", detail={"expected": eff, "got": comp}))
    for flag, code in (("diverged", "RUN_DIVERGED"), ("nan_or_inf", "RUN_NAN_OR_INF"), ("negative_volume", "RUN_NEGATIVE_VOLUME")):
        if readback.get(flag) is True:
            issues.append(_issue(code, f"postrun {flag}=true; trial is not a success"))
        elif readback.get(flag) is not False:
            issues.append(_issue("RUN_FLAG_MISSING", f"postrun flag {flag!r} missing; cannot certify success"))
    res = readback.get("residuals")
    if res is None:
        issues.append(_issue("RESIDUALS_MISSING", "residual evidence missing"))
    else:
        vals: List[Any] = []
        if isinstance(res, Mapping):
            vals = list(res.values())
        elif isinstance(res, (list, tuple)):
            vals = list(res)
        if not vals or any(_finite(x) is None for x in vals):
            issues.append(_issue("RESIDUALS_INVALID", "residual evidence must contain finite numeric values"))
    if readback.get("forces_complete") is not True:
        issues.append(_issue("FORCES_INCOMPLETE", "forces_complete is not true"))
    measured = readback.get("force_zones_measured") or []
    exp_force = set((roles.get("force_wall_zones") or []))
    if not isinstance(measured, (list, tuple)) or not exp_force.issubset(set(str(x) for x in measured)):
        issues.append(_issue("FORCE_ZONES_MISSING", "not all configured force_wall zones were measured", detail={"expected": sorted(exp_force), "measured": measured}))
    if not isinstance(readback.get("forces"), Mapping):
        issues.append(_issue("FORCES_MISSING", "forces payload missing"))
    if roles.get("moment_wall_zones"):
        if readback.get("moments_complete") is not True:
            issues.append(_issue("MOMENTS_INCOMPLETE", "moments configured but moments_complete is not true"))
        if not isinstance(readback.get("moments"), Mapping):
            issues.append(_issue("MOMENTS_MISSING", "moments configured but payload missing"))
    for k in ("case_saved", "data_saved"):
        if readback.get(k) is not True:
            issues.append(_issue("EVIDENCE_NOT_SAVED", f"{k} is not true"))
    if require_snapshot and readback.get("snapshot_written") is not True:
        issues.append(_issue("EVIDENCE_NOT_SAVED", "snapshot_written is not true"))
    cleanup = readback.get("cleanup") if isinstance(readback.get("cleanup"), Mapping) else {}
    if cleanup.get("cleanup_ok") is not True or cleanup.get("residue_after") != []:
        issues.append(_issue("CLEANUP_NOT_CLEAN", "cleanup_ok must be true and residue_after must be []", detail=cleanup))
    if cleanup.get("scratch_cleaned") is not True:
        issues.append(_issue("SCRATCH_CLEANUP_FAILED", "cleanup scratch_cleaned must be true in postrun gate", detail=cleanup))
    ok = not any(i["severity"] == "error" for i in issues)
    return {"ok": ok, "phase": "postrun", "status": STATUS_POSTRUN_OK if ok else STATUS_POSTRUN_FAIL,
            "issues": issues, "checked": ["iterations", "divergence_flags", "residuals", "forces", "moments", "saved_files", "snapshot", "cleanup"]}
