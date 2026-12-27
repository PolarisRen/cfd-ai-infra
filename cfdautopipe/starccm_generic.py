"""Config-driven STAR-CCM+ 2306 generic driver (phase 1).

One Python driver + one config-driven Java macro (``StarCCMGenericMacro.java``)
+ one generic readback macro (``StarCCMGenericReadbackMacro.java``).  No case
name, region name, boundary name, report name or material value is hardcoded in
the Java; everything is read from a Python-generated ``job_config.json``.

The YAML stays the normal CFDAutoPipe simulation config.  STAR-CCM+ specific
settings live in one mapping::

    geometry:
      parametric:
        starccm_generic:
          schema: starccm.generic.case.v1
          project: my_project
          input: {stl: path/to/domain.stl}          # or builtin_shape / sim
          mesh:   {operations: [resurfacer, trimmer, prism],
                   base_size_m: 0.05,
                   prism: {layers: 4, total_thickness_m: 0.008, stretching: 1.2}}
          reports: {force: [...], coefficient: [...]}   # optional, derived from results.*
          region: ""                                  # optional, required if >1 region
          output: {sim_file: my_case.sim}

Physics comes from the existing ``dimension`` / ``fluid`` sections (3D, steady,
pressure-based, constant-density gas, laminar or k-omega-sst), boundaries from
``boundary.boundaries`` (batch by STL patch name), force reports from
``results.forces`` / ``results.reference`` when ``reports`` is omitted, and the
budget from ``solve.max_iterations`` / ``solve.convergence``.  Everything is
validated before any process starts; unsupported features fail closed.

Entry points:

* ``generic_params(cfg)``   validated, normalised parameters (no side effects)
* ``plan(cfg)``             read-only plan (never writes, never launches)
* ``preflight(cfg)``        read-only launch preflight (executable, assets, budget)
* ``run_case(cfg, approval=...)``  approved run through the existing
  run_lifecycle / approval / job-store path; without approval it only returns
  plan + preflight and starts nothing.

Only the real-run verified STAR-CCM+ 2306 subset is enabled (new / continue /
readback-only).  Results from a short run are engineering path smoke evidence,
NOT validation-level and NOT converged unless the macro says so.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import shutil
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cfdautopipe import run_approval
from cfdautopipe.config import SimulationConfig
from cfdautopipe.run_lifecycle import run_lifecycle
from cfdautopipe.starccm_sphere import (
    _derive_history_csv,
    _fetch_ui_snapshot,
    _run_bounded,
    read_force_history,
    resolve_starccm_home,
    sha256_file,
    write_json_atomic,
)

LOGGER = logging.getLogger("cfa.starccm.generic")

REPO = Path(__file__).resolve().parent.parent
MODULE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = MODULE_DIR / "starccm_assets" / "generic"
MACRO_NAME = "StarCCMGenericMacro.java"
READBACK_MACRO_NAME = "StarCCMGenericReadbackMacro.java"
_LAUNCHER_REL = Path("star") / "bin" / "starccm+.bat"
_LICENCE_ENV_NAMES = ("CDLMD_LICENSE_FILE", "LM_LICENSE_FILE",
                      "SIEMENS_PLM_LICENSE_FILE", "SPLMD_LICENSE_FILE")

SOLVER_ID = "starccm"
SOLVER_LABEL = "Simcenter STAR-CCM+ 2306 (18.04.008-R8)"
TEMPLATE_GENERIC = "generic"
VALIDATION_LEVEL = "engineering_path_smoke_unvalidated"
DEFAULT_PROJECT = "starccm_generic"

SCHEMA_CASE = "starccm.generic.case.v1"
SCHEMA_JOB = "starccm.generic.job_config.v1"
SCHEMA_PLAN = "starccm.generic.plan.v1"
SCHEMA_RUN_SUMMARY = "starccm.generic.run_summary.v1"
SCHEMA_READBACK_CHECK = "starccm.generic.readback_check.v1"

GENERIC_BLOCK_KEY = "starccm_generic"
GENERIC_DRIVER_KEY = "starccm_driver"

BUILTIN_SHAPES: Dict[str, Dict[str, Any]] = {
    "sphere_external": {
        "stl": MODULE_DIR / "starccm_assets" / "sphere_e2e" / "inputs" / "fluid_domain_v2.stl",
        "description": "内置球体模板：1.5×0.8×0.8 m 箱形流道减 r=0.1 m 球（STL fluid_domain_v2.stl）",
    },
    "cylinder_external_thin3d": {
        "stl": ASSETS_DIR / "inputs" / "cylinder_domain.stl",
        "description": "自建 3D 薄片圆柱 STL：x[-10,30] y[-15,15] z[-0.1,0.1] m 减 z 轴圆柱 D=1 m",
    },
}

SUPPORTED_MESH_OPERATIONS = ("resurfacer", "trimmer", "prism")
SUPPORTED_BOUNDARY_TYPES = ("velocity-inlet", "pressure-outlet", "wall", "symmetry")
BOUNDARY_TYPE_ALIASES = {
    "inlet": "velocity-inlet",
    "velocity-inlet": "velocity-inlet",
    "outlet": "pressure-outlet",
    "pressure-outlet": "pressure-outlet",
    "wall": "wall",
    "symmetry": "symmetry",
}
BOUNDARY_CLASS = {
    "velocity-inlet": "InletBoundary",
    "pressure-outlet": "PressureBoundary",
    "wall": "WallBoundary",
    "symmetry": "SymmetryBoundary",
}
SUPPORTED_TURBULENCE = ("laminar", "k-omega-sst")
SUPPORTED_MATERIALS = ("constant-density-gas",)

SOLVER_TIMEOUT_BOUNDS = (10.0, 3600.0)
MAX_WALL_MS_BOUNDS = (1000, 3600000)
MAX_ITERATIONS_BOUNDS = (1, 5000)
DEFAULT_SOLVER_TIMEOUT_S = 300.0
DEFAULT_READBACK_TIMEOUT_S = 150.0

_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,79}$")
_REPORT_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,59}$")
_SIM_FILE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,79}\.sim$")

_UNSUPPORTED_MESH_KEYS = ("boi", "sizing", "wtm", "thin_mesher", "thin_mesher_enabled",
                          "poly", "tetra", "polyhedral")


class GenericConfigError(ValueError):
    """Fail-closed validation error for the generic STAR-CCM+ configuration."""

    def __init__(self, code: str, message: str, field: str = "") -> None:
        super().__init__(message)
        self.code = str(code)
        self.field = str(field)


def _fail(code: str, message: str, field: str = "") -> None:
    raise GenericConfigError(code, message, field)


def _mapping(value: Any, where: str) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        _fail("invalid_config", f"{where} 必须是映射/object", where)
    return dict(value)


def _reject_unknown(m: Mapping[str, Any], allowed: Tuple[str, ...], where: str) -> None:
    for key in m:
        if key not in allowed:
            _fail("unknown_config_key", f"{where}.{key} 不受支持；允许: {list(allowed)}", f"{where}.{key}")


def _num(value: Any, field: str, lo: Optional[float] = None, hi: Optional[float] = None,
         *, required: bool = True, default: Optional[float] = None) -> Optional[float]:
    if value is None:
        if required:
            _fail("invalid_config", f"{field} 缺失", field)
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        _fail("invalid_config", f"{field} 必须是数字", field)
    if not math.isfinite(v):
        _fail("invalid_config", f"{field} 必须是有限数字", field)
    if lo is not None and v < lo:
        _fail("invalid_config", f"{field}={v} 小于下限 {lo}", field)
    if hi is not None and v > hi:
        _fail("invalid_config", f"{field}={v} 超过上限 {hi}", field)
    return v


def _int(value: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or value is None:
        _fail("invalid_config", f"{field} 必须是整数", field)
    try:
        f = float(value)
    except (TypeError, ValueError):
        _fail("invalid_config", f"{field} 必须是整数", field)
    if not math.isfinite(f) or abs(f - round(f)) > 1e-9:
        _fail("invalid_config", f"{field} 必须是整数", field)
    i = int(round(f))
    if i < lo or i > hi:
        _fail("invalid_config", f"{field}={i} 超出范围 [{lo}, {hi}]", field)
    return i


def _bool(value: Any, field: str, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    _fail("invalid_config", f"{field} 必须是 true/false", field)
    return default


def _vec3(value: Any, field: str) -> List[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("invalid_config", f"{field} 必须是 3 个数字", field)
    out = []
    for i, item in enumerate(value):
        try:
            v = float(item)
        except (TypeError, ValueError):
            _fail("invalid_config", f"{field}[{i}] 必须是数字", field)
        if not math.isfinite(v):
            _fail("invalid_config", f"{field}[{i}] 必须是有限数字", field)
        out.append(v)
    return out


def _name(value: Any, field: str, regex: re.Pattern) -> str:
    if not isinstance(value, str) or not regex.match(value):
        _fail("invalid_config", f"{field} 不是合法名称: {value!r}", field)
    return value


# ---------------------------------------------------------------------------
# case marker / source config helpers
# ---------------------------------------------------------------------------

def is_generic_case(cfg: Any) -> bool:
    """True when the config opts into the generic STAR-CCM+ driver."""
    try:
        parametric = dict(getattr(getattr(cfg, "geometry", None), "parametric", {}) or {})
    except Exception:  # noqa: BLE001
        return False
    if GENERIC_BLOCK_KEY in parametric and parametric.get(GENERIC_BLOCK_KEY) is not None:
        return True
    return str(parametric.get(GENERIC_DRIVER_KEY, "") or "").strip().lower() == "generic"


def _generic_block(cfg: Any) -> Dict[str, Any]:
    parametric = dict(getattr(getattr(cfg, "geometry", None), "parametric", {}) or {})
    block = parametric.get(GENERIC_BLOCK_KEY)
    if not isinstance(block, Mapping):
        _fail("generic_block_missing",
              "geometry.parametric.starccm_generic 必须是映射；"
              "starccm_driver: generic 需要该配置块")
    return dict(block)


def _source_dir(cfg: Any) -> Optional[Path]:
    raw = getattr(cfg, "_source_yaml_path", None)
    if raw:
        try:
            return Path(str(raw)).resolve().parent
        except OSError:
            return None
    return None


def _resolve_input_path(raw: str, cfg: Any, field: str) -> Path:
    p = Path(str(raw)).expanduser()
    if p.is_absolute():
        candidates = [p]
    else:
        candidates = []
        base = _source_dir(cfg)
        if base is not None:
            candidates.append(base / p)
        candidates.append(REPO / p)
        try:
            candidates.append(Path.cwd() / p)
        except OSError:
            pass
    seen: List[Path] = []
    for cand in candidates:
        try:
            rp = cand.resolve()
        except OSError:
            continue
        if rp in seen:
            continue
        seen.append(rp)
        if rp.is_file():
            return rp
    _fail("input_not_found",
          f"{field}={raw!r} 不存在（已尝试: {[str(x) for x in seen]}）", field)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------------------
# validation / normalisation
# ---------------------------------------------------------------------------

def _parse_input(cfg: Any, block: Mapping[str, Any]) -> Tuple[str, Dict[str, Any]]:
    raw_input = _mapping(block.get("input"), "starccm_generic.input")
    _reject_unknown(raw_input, ("stl", "builtin_shape", "sim", "part_name", "continue",
                                "readback_only"), "starccm_generic.input")
    has_stl = bool(str(raw_input.get("stl") or "").strip())
    has_shape = bool(str(raw_input.get("builtin_shape") or "").strip())
    has_sim = bool(str(raw_input.get("sim") or "").strip())
    chosen = int(has_stl) + int(has_shape) + int(has_sim)
    if chosen != 1:
        _fail("input_invalid",
              "starccm_generic.input 必须且只能指定 stl / builtin_shape / sim 之一")
    cont = _bool(raw_input.get("continue"), "starccm_generic.input.continue", False)
    rbo = _bool(raw_input.get("readback_only"), "starccm_generic.input.readback_only", False)
    if has_sim:
        if cont == rbo:
            _fail("input_mode_ambiguous",
                  "input.sim 需要且只能设置 continue: true 或 readback_only: true 之一")
        if raw_input.get("part_name"):
            _fail("invalid_config", "input.sim 下不允许 part_name", "starccm_generic.input.part_name")
        mode = "continue" if cont else "readback"
        sim_path = _resolve_input_path(str(raw_input.get("sim")).strip(), cfg,
                                       "starccm_generic.input.sim")
        if sim_path.suffix.lower() != ".sim":
            _fail("invalid_config", f"input.sim 必须是 .sim 文件: {sim_path.name}",
                  "starccm_generic.input.sim")
        if sim_path.stat().st_size <= 0:
            _fail("input_invalid", f"input.sim 是空文件: {sim_path.name}", "starccm_generic.input.sim")
        return mode, {"kind": "sim", "name": sim_path.name, "path": str(sim_path),
                      "bytes": sim_path.stat().st_size, "sha256": sha256_file(sim_path),
                      "part_name": "",
                      "builtin_shape": ""}
    if cont or rbo:
        _fail("input_mode_ambiguous",
              "continue/readback_only 只能与 input.sim 一起使用")
    if has_shape:
        shape = str(raw_input.get("builtin_shape")).strip()
        spec = BUILTIN_SHAPES.get(shape)
        if spec is None:
            _fail("unsupported_builtin_shape",
                  f"不支持的 builtin_shape={shape!r}；可用: {sorted(BUILTIN_SHAPES)}",
                  "starccm_generic.input.builtin_shape")
        stl_path = Path(spec["stl"]).resolve()
        if not stl_path.is_file():
            _fail("input_not_found", f"内置 shape 资产缺失: {shape}", "starccm_generic.input.builtin_shape")
        kind = "builtin_shape"
    else:
        stl_path = _resolve_input_path(str(raw_input.get("stl")).strip(), cfg,
                                       "starccm_generic.input.stl")
        shape = ""
        kind = "stl"
    if stl_path.stat().st_size <= 0:
        _fail("input_invalid", f"STL 是空文件: {stl_path.name}", "starccm_generic.input")
    part_name = str(raw_input.get("part_name") or "").strip() or stl_path.stem
    _name(part_name, "starccm_generic.input.part_name", _NAME_RE)
    return "new", {"kind": kind, "name": stl_path.name, "path": str(stl_path),
                   "bytes": stl_path.stat().st_size, "sha256": sha256_file(stl_path),
                   "part_name": part_name, "builtin_shape": shape}


def _parse_mesh(block: Mapping[str, Any], *, required: bool) -> Optional[Dict[str, Any]]:
    raw = block.get("mesh")
    if raw is None:
        if required:
            _fail("mesh_missing", "新算例需要 starccm_generic.mesh")
        return None
    mesh = _mapping(raw, "starccm_generic.mesh")
    for key in _UNSUPPORTED_MESH_KEYS:
        if key in mesh:
            _fail("unsupported_mesh_feature",
                  f"starccm_generic.mesh.{key} 在第一阶段未支持（BOI/sizing/WTM/poly 等 fail-closed）",
                  f"starccm_generic.mesh.{key}")
    _reject_unknown(mesh, ("operations", "base_size_m", "prism"), "starccm_generic.mesh")
    ops_raw = mesh.get("operations")
    if not isinstance(ops_raw, (list, tuple)) or not ops_raw:
        _fail("invalid_config", "starccm_generic.mesh.operations 必须是非空列表",
              "starccm_generic.mesh.operations")
    ops: List[str] = []
    for item in ops_raw:
        op = str(item or "").strip().lower()
        if op not in SUPPORTED_MESH_OPERATIONS:
            _fail("unsupported_mesh_operation",
                  f"不支持的网格操作 {item!r}；第一阶段仅支持 {list(SUPPORTED_MESH_OPERATIONS)} "
                  "（WTM/薄壁/多面体等未实现）", "starccm_generic.mesh.operations")
        if op in ops:
            _fail("invalid_config", f"mesh.operations 重复: {op}", "starccm_generic.mesh.operations")
        ops.append(op)
    # canonical order is the only order the proven 2306 pipeline accepts
    ops = [op for op in SUPPORTED_MESH_OPERATIONS if op in ops]
    base = _num(mesh.get("base_size_m"), "starccm_generic.mesh.base_size_m", 1e-6, 1e3)
    out: Dict[str, Any] = {"operations": ops, "base_size_m": float(base)}
    if "prism" in ops:
        prism = _mapping(mesh.get("prism"), "starccm_generic.mesh.prism")
        _reject_unknown(prism, ("layers", "total_thickness_m", "stretching"),
                        "starccm_generic.mesh.prism")
        layers = _int(prism.get("layers"), "starccm_generic.mesh.prism.layers", 1, 50)
        thick = _num(prism.get("total_thickness_m"),
                     "starccm_generic.mesh.prism.total_thickness_m", 1e-9, 100.0)
        stretch = _num(prism.get("stretching"), "starccm_generic.mesh.prism.stretching", 1.0, 3.0)
        out["prism"] = {"layers": layers, "total_thickness_m": float(thick),
                        "stretching": float(stretch)}
    elif mesh.get("prism") is not None:
        _fail("invalid_config", "mesh.prism 已配置但 mesh.operations 不含 prism",
              "starccm_generic.mesh.prism")
    return out


def _parse_physics(cfg: Any, block: Mapping[str, Any], boundaries: List[Dict[str, Any]]) -> Dict[str, Any]:
    errors: List[str] = []
    dimension = str(getattr(cfg, "dimension", "") or "").strip().lower()
    if dimension != "3d":
        _fail("unsupported_physics", f"dimension={dimension!r}；通用驱动第一阶段仅支持 3d")
    fluid = getattr(cfg, "fluid", None)
    if fluid is None:
        _fail("invalid_config", "缺少 fluid 配置节")
    model = str(getattr(fluid, "model", "") or "").strip().lower()
    time_model = str(getattr(fluid, "time", "") or "").strip().lower()
    visc = str(getattr(fluid, "viscosity_model", "") or "").strip().lower()
    if model != "pressure-based":
        _fail("unsupported_physics", f"fluid.model={model!r}；仅支持 pressure-based",
              "fluid.model")
    if time_model != "steady":
        _fail("unsupported_physics", f"fluid.time={time_model!r}；仅支持 steady", "fluid.time")
    if visc not in SUPPORTED_TURBULENCE:
        _fail("unsupported_physics",
              f"fluid.viscosity_model={visc!r}；验证过的模型仅 {list(SUPPORTED_TURBULENCE)}",
              "fluid.viscosity_model")
    if bool(getattr(fluid, "energy", False)):
        _fail("unsupported_physics", "fluid.energy=true 未验证（第一阶段仅等温常密度气体）",
              "fluid.energy")
    if bool(getattr(fluid, "radiation", False)) or str(getattr(fluid, "radiation_model", "none")
                                                       or "none").lower() not in ("none", ""):
        _fail("unsupported_physics", "辐射模型未支持", "fluid.radiation")
    if str(getattr(fluid, "multiphase", "none") or "none").lower() not in ("none", ""):
        _fail("unsupported_physics", "多相流未支持", "fluid.multiphase")
    if bool(getattr(fluid, "gravity_enabled", False)):
        _fail("unsupported_physics", "重力未支持", "fluid.gravity_enabled")
    if bool(getattr(getattr(cfg, "physics", None), "compressible", False)):
        _fail("unsupported_physics",
              "physics.compressible=true 需要理想气体，第一阶段未验证（fail-closed）",
              "physics.compressible")
    custom = dict(getattr(fluid, "custom", {}) or {})
    density_model = str(custom.get("density_model", "constant") or "constant").strip().lower()
    if density_model in ("ideal-gas", "ideal_gas", "ideal gas", "compressible"):
        _fail("unsupported_physics",
              "理想气体（ideal-gas）在 2306 通用驱动第一阶段未做真机验证，fail-closed；"
              "仅支持 constant-density-gas", "fluid.custom.density_model")
    if density_model not in ("constant", "constant-density", "constant-density-gas"):
        _fail("unsupported_physics", f"fluid.custom.density_model={density_model!r} 未支持",
              "fluid.custom.density_model")
    density = _num(getattr(fluid, "density", None), "fluid.density", 1e-9, 1e5)
    viscosity = _num(getattr(fluid, "viscosity", None), "fluid.viscosity", 1e-12, 1e5)
    ref_len = _num(getattr(cfg.geometry, "reference_length", None),
                   "geometry.reference_length", 1e-12, 1e9)
    if visc == "laminar":
        for spec in boundaries:
            if spec.get("type") == "velocity-inlet" and (
                    "turbulence_intensity" in spec or "turbulent_viscosity_ratio" in spec):
                _fail("invalid_config",
                      f"边界 {spec.get('names')} 配置了 turbulence_intensity/turbulent_viscosity_ratio，"
                      "但 fluid.viscosity_model=laminar；这些参数只对 k-omega-sst 有效")

    inlets = [b for b in boundaries if b.get("type") == "velocity-inlet"]
    if not inlets:
        _fail("invalid_config", "通用驱动第一阶段需要至少一个 velocity-inlet 边界")
    first_inlet = inlets[0]
    direction = first_inlet["direction"]
    norm = math.sqrt(sum(d * d for d in direction))
    if norm <= 0:
        _fail("invalid_config", "inlet direction 不能是零向量")
    default_init = [first_inlet["velocity_m_s"] * d / norm for d in direction]
    if block.get("initial_velocity_m_s") is not None:
        init = _vec3(block.get("initial_velocity_m_s"), "starccm_generic.initial_velocity_m_s")
    else:
        init = default_init
    return {
        "dimension": "3d",
        "time": "steady",
        "flow": "segregated",
        "model": "pressure-based",
        "material": "constant-density-gas",
        "turbulence": visc,
        "density_kg_m3": float(density),
        "viscosity_pa_s": float(viscosity),
        "temperature_k": float(getattr(fluid, "temperature", 298.15) or 298.15),
        "energy": False,
        "initial_velocity_m_s": init,
        "reference_length_m": float(ref_len),
    }


def _parse_boundaries(cfg: Any) -> List[Dict[str, Any]]:
    raw = getattr(getattr(cfg, "boundary", None), "boundaries", None) or {}
    if not isinstance(raw, Mapping) or not raw:
        _fail("invalid_config", "boundary.boundaries 必须是非空映射（按 STL patch 名批量设置）")
    specs: List[Dict[str, Any]] = []
    seen: set = set()
    for raw_name, raw_spec in raw.items():
        name = _name(str(raw_name), "boundary.boundaries key", _NAME_RE)
        if name in seen:
            _fail("invalid_config", f"边界名重复: {name}")
        seen.add(name)
        spec = raw_spec if isinstance(raw_spec, Mapping) else {}
        raw_type = str(spec.get("type") or "").strip().lower()
        btype = BOUNDARY_TYPE_ALIASES.get(raw_type)
        if btype is None:
            _fail("unsupported_boundary_type",
                  f"边界 {name!r} 的 type={raw_type!r} 未支持；"
                  f"可用: {list(SUPPORTED_BOUNDARY_TYPES)}")
        if btype == "velocity-inlet":
            _reject_unknown(spec, ("type", "magnitude", "velocity_m_s", "direction",
                                   "turbulence_intensity", "turbulent_viscosity_ratio"),
                            f"boundary.boundaries.{name}")
            mag_a = spec.get("magnitude")
            mag_b = spec.get("velocity_m_s")
            if mag_a is None and mag_b is None:
                _fail("invalid_config", f"velocity-inlet {name!r} 需要 magnitude 或 velocity_m_s")
            if mag_a is not None and mag_b is not None:
                if abs(float(mag_a) - float(mag_b)) > 1e-12:
                    _fail("invalid_config", f"{name!r}: magnitude 与 velocity_m_s 不一致")
            mag = _num(mag_b if mag_b is not None else mag_a, f"boundary.{name}.magnitude", 1e-12, 1e6)
            if spec.get("direction") is None:
                # v1 only uses the verified boundary-normal inflow (x-min inlet);
                # the default +x direction documents that assumption.
                direction = [1.0, 0.0, 0.0]
            else:
                direction = _vec3(spec.get("direction"), f"boundary.{name}.direction")
                norm = math.sqrt(sum(d * d for d in direction))
                if norm <= 0:
                    _fail("invalid_config", f"boundary.{name}.direction 不能是零向量")
                unit = [d / norm for d in direction]
                if not all(abs(a - b) <= 1e-9 for a, b in zip(unit, (1.0, 0.0, 0.0))):
                    _fail("unsupported_inlet_direction",
                          f"boundary.{name}.direction={direction} 未支持：通用驱动第一阶段不设置 "
                          "STAR 入口方向条件，只支持已验证的 x-min 入口面沿边界法向 +x 流入；"
                          "其他方向 fail-closed（请改用 +x 入口或等待后续版本）",
                          f"boundary.{name}.direction")
                direction = [1.0, 0.0, 0.0]
            ti = spec.get("turbulence_intensity")
            tvr = spec.get("turbulent_viscosity_ratio")
            item: Dict[str, Any] = {"names": [name], "type": btype, "velocity_m_s": float(mag),
                                    "direction": direction}
            if ti is not None:
                item["turbulence_intensity"] = _num(ti, f"boundary.{name}.turbulence_intensity", 1e-6, 1.0)
            if tvr is not None:
                item["turbulent_viscosity_ratio"] = _num(tvr, f"boundary.{name}.turbulent_viscosity_ratio",
                                                         1e-6, 1e5)
            specs.append(item)
        elif btype == "pressure-outlet":
            _reject_unknown(spec, ("type", "gauge_pressure", "pressure_pa"),
                            f"boundary.boundaries.{name}")
            pa = spec.get("gauge_pressure")
            pb = spec.get("pressure_pa")
            if pa is not None and pb is not None and abs(float(pa) - float(pb)) > 1e-12:
                _fail("invalid_config", f"{name!r}: gauge_pressure 与 pressure_pa 不一致")
            p = _num(pb if pb is not None else pa, f"boundary.{name}.pressure", None, None,
                     required=False, default=0.0)
            specs.append({"names": [name], "type": btype, "pressure_pa": float(p)})
        elif btype == "wall":
            _reject_unknown(spec, ("type", "no_slip"), f"boundary.boundaries.{name}")
            if "no_slip" in spec and not _bool(spec.get("no_slip"), f"boundary.{name}.no_slip", True):
                _fail("unsupported_boundary_feature", f"{name!r}: 仅支持 no-slip wall")
            specs.append({"names": [name], "type": btype})
        elif btype == "symmetry":
            _reject_unknown(spec, ("type",), f"boundary.boundaries.{name}")
            specs.append({"names": [name], "type": btype})
    # merge specs with identical parameters (batch names), preserving first-seen order
    grouped: List[Dict[str, Any]] = []
    index: Dict[str, int] = {}
    for spec in specs:
        key = json.dumps({k: v for k, v in spec.items() if k != "names"}, sort_keys=True)
        if key in index:
            grouped[index[key]]["names"].append(spec["names"][0])
        else:
            index[key] = len(grouped)
            grouped.append({"names": list(spec["names"]), **{k: v for k, v in spec.items()
                                                              if k != "names"}})
    types = {spec["type"] for spec in grouped}
    if "velocity-inlet" not in types:
        _fail("invalid_config", "通用驱动第一阶段需要至少一个 velocity-inlet 边界")
    if "pressure-outlet" not in types:
        _fail("invalid_config", "通用驱动第一阶段需要至少一个 pressure-outlet 边界")
    return grouped


def _parse_reports(cfg: Any, block: Mapping[str, Any],
                   boundary_names: set) -> Dict[str, List[Dict[str, Any]]]:
    raw = block.get("reports")
    force: List[Dict[str, Any]] = []
    coeff: List[Dict[str, Any]] = []
    if raw is None:
        ref = dict(getattr(getattr(cfg, "results", None), "reference", {}) or {})
        for axis_field in ("lift_axis", "drag_axis", "moment_axis"):
            axis = str(ref.get(axis_field) or "").strip().lower()
            expected = {"lift_axis": "y", "drag_axis": "x", "moment_axis": "z"}[axis_field]
            if axis and axis != expected:
                _fail("unsupported_reference_axes",
                      f"results.reference.{axis_field}={axis!r}；STAR 2306 通用驱动假定 "
                      f"drag=x/lift=y/side=z（{axis_field} 必须为 {expected} 或留空）")
        rho = _num(ref.get("density"), "results.reference.density", 1e-12, 1e5)
        u = _num(ref.get("velocity"), "results.reference.velocity", 1e-12, 1e6)
        area = _num(ref.get("area"), "results.reference.area", 1e-15, 1e9)
        forces = list(getattr(getattr(cfg, "results", None), "forces", []) or [])
        if not forces:
            _fail("reports_missing",
                  "未配置 reports 且 results.forces 为空：至少需要一组力/系数报告")
        for boundary in forces:
            bname = str(boundary)
            if bname not in boundary_names:
                _fail("invalid_config", f"results.forces 引用了未配置的边界 {bname!r}")
            force.append({"name": _name(f"{bname}Force", "report name", _REPORT_NAME_RE),
                          "boundary": bname})
            coeff.append({"name": _name(f"{bname}Coefficient", "report name", _REPORT_NAME_RE),
                          "boundary": bname, "reference_density": float(rho),
                          "reference_velocity": float(u), "reference_area_m2": float(area)})
        return {"force": force, "coefficient": coeff}
    reports = _mapping(raw, "starccm_generic.reports")
    _reject_unknown(reports, ("force", "coefficient"), "starccm_generic.reports")
    seen_names: set = set()

    def add_report_name(name: Any, field: str, spec: Mapping[str, Any]) -> str:
        nm = _name(name, field, _REPORT_NAME_RE)
        if nm in seen_names:
            _fail("invalid_config", f"报告名重复: {nm}", field)
        seen_names.add(nm)
        return nm

    force_raw = reports.get("force") or []
    coeff_raw = reports.get("coefficient") or []
    if not isinstance(force_raw, (list, tuple)) or not isinstance(coeff_raw, (list, tuple)):
        _fail("invalid_config", "reports.force / reports.coefficient 必须是列表")
    for entry in force_raw:
        spec = _mapping(entry, "starccm_generic.reports.force[]")
        _reject_unknown(spec, ("name", "boundary"), "starccm_generic.reports.force[]")
        name = add_report_name(spec.get("name"), "starccm_generic.reports.force[].name", spec)
        boundary = str(spec.get("boundary") or "")
        if boundary not in boundary_names:
            _fail("invalid_config", f"force 报告 {name!r} 引用了未配置的边界 {boundary!r}")
        force.append({"name": name, "boundary": boundary})
    for entry in coeff_raw:
        spec = _mapping(entry, "starccm_generic.reports.coefficient[]")
        _reject_unknown(spec, ("name", "boundary", "reference_density", "reference_velocity",
                               "reference_area_m2"), "starccm_generic.reports.coefficient[]")
        name = add_report_name(spec.get("name"), "starccm_generic.reports.coefficient[].name", spec)
        boundary = str(spec.get("boundary") or "")
        if boundary not in boundary_names:
            _fail("invalid_config", f"coefficient 报告 {name!r} 引用了未配置的边界 {boundary!r}")
        rho = _num(spec.get("reference_density"), "reports.coefficient.reference_density", 1e-12, 1e5)
        u = _num(spec.get("reference_velocity"), "reports.coefficient.reference_velocity", 1e-12, 1e6)
        area = _num(spec.get("reference_area_m2"), "reports.coefficient.reference_area_m2", 1e-15, 1e9)
        coeff.append({"name": name, "boundary": boundary, "reference_density": float(rho),
                      "reference_velocity": float(u), "reference_area_m2": float(area)})
    if not force and not coeff:
        _fail("reports_missing", "reports 至少需要一个 force 或 coefficient 报告")
    return {"force": force, "coefficient": coeff}


def _parse_solve(cfg: Any) -> Dict[str, Any]:
    max_iter = _int(getattr(cfg.solve, "max_iterations", None), "solve.max_iterations",
                    *MAX_ITERATIONS_BOUNDS)
    conv = dict(getattr(cfg.solve, "convergence", {}) or {})
    chunk = _int(conv.get("chunk_iterations", 25), "solve.convergence.chunk_iterations", 1, max_iter)
    res_target = _num(conv.get("residual_target", 1e-4), "solve.convergence.residual_target", 1e-12, 1.0)
    force_tol = _num(conv.get("force_rel_tol", 1e-3), "solve.convergence.force_rel_tol", 1e-12, 1.0)
    force_window = _int(conv.get("force_window_chunks", 4), "solve.convergence.force_window_chunks", 2, 100)
    max_wall = _int(conv.get("max_wall_ms", 240000), "solve.convergence.max_wall_ms",
                    *MAX_WALL_MS_BOUNDS)
    solver_timeout = _num(conv.get("solver_timeout_s", DEFAULT_SOLVER_TIMEOUT_S),
                          "solve.convergence.solver_timeout_s", *SOLVER_TIMEOUT_BOUNDS)
    readback_timeout = _num(conv.get("readback_timeout_s", DEFAULT_READBACK_TIMEOUT_S),
                            "solve.convergence.readback_timeout_s", *SOLVER_TIMEOUT_BOUNDS)
    realtime = _bool(conv.get("realtime", True), "solve.convergence.realtime", True)
    return {
        "max_iterations": max_iter,
        "chunk_iterations": chunk,
        "residual_target": float(res_target),
        "force_rel_tol": float(force_tol),
        "force_window_chunks": force_window,
        "max_wall_ms": max_wall,
        "solver_timeout_s": float(solver_timeout),
        "readback_timeout_s": float(readback_timeout),
        "realtime": realtime,
    }


def generic_params(cfg: Any) -> Dict[str, Any]:
    """Validate the generic STAR-CCM+ block + standard config sections.

    Pure function: reads the typed config, resolves input paths, hashes input
    files (read-only) and returns a normalised, JSON-ready parameter mapping.
    Raises :class:`GenericConfigError` with a machine-readable code on any
    unsupported or ambiguous setting.
    """
    if str(getattr(cfg, "solver", "") or "").strip().lower() != SOLVER_ID:
        _fail("invalid_config", "cfg.solver 必须是 starccm")
    block = _generic_block(cfg)
    _reject_unknown(block, ("schema", "project", "description", "input", "mesh", "reports",
                            "region", "initial_velocity_m_s", "output"), "starccm_generic")
    schema = str(block.get("schema") or "").strip()
    if schema != SCHEMA_CASE:
        _fail("schema_unsupported",
              f"starccm_generic.schema={schema!r}；需要 {SCHEMA_CASE}", "starccm_generic.schema")
    case_name = str(getattr(cfg, "name", "") or "").strip()
    if not case_name:
        _fail("invalid_config", "cfg.name 不能为空")
    project = str(block.get("project") or case_name).strip()
    _name(project, "starccm_generic.project", _NAME_RE)
    mode, input_info = _parse_input(cfg, block)
    mesh = _parse_mesh(block, required=(mode == "new"))
    boundaries = _parse_boundaries(cfg)
    boundary_names = {n for spec in boundaries for n in spec["names"]}
    reports = _parse_reports(cfg, block, boundary_names)
    physics = _parse_physics(cfg, block, boundaries)
    solve = _parse_solve(cfg)
    region = str(block.get("region") or "").strip()
    if region:
        _name(region, "starccm_generic.region", _NAME_RE)
    output_raw = block.get("output")
    output = _mapping(output_raw, "starccm_generic.output") if output_raw is not None else {}
    _reject_unknown(output, ("sim_file",), "starccm_generic.output")
    sim_file = str(output.get("sim_file") or f"{case_name}.sim").strip()
    if not _SIM_FILE_RE.match(sim_file) or "/" in sim_file or "\\" in sim_file:
        _fail("invalid_config", f"output.sim_file 必须是安全文件名 *.sim: {sim_file!r}",
              "starccm_generic.output.sim_file")
    return {
        "schema": SCHEMA_CASE,
        "case_name": case_name,
        "project": project,
        "mode": mode,
        "input": input_info,
        "geometry": {"stl": input_info["path"] if mode == "new" else None,
                     "part_name": input_info.get("part_name") or "",
                     "units": "m"},
        "input_sim": input_info["path"] if mode != "new" else None,
        "region": region,
        "mesh": mesh,
        "physics": physics,
        "boundaries": boundaries,
        "reports": reports,
        "solve": solve,
        "output": {"sim_file": sim_file},
        "initial_velocity_m_s": list(physics["initial_velocity_m_s"]),
    }


# ---------------------------------------------------------------------------
# public (read-only) plan / preflight
# ---------------------------------------------------------------------------

def _asset_info(path: Path) -> Dict[str, Any]:
    exists = path.is_file()
    return {"name": path.name, "exists": exists,
            "bytes": path.stat().st_size if exists else None,
            "sha256": sha256_file(path) if exists else None}


def _mesh_summary(mesh: Optional[Mapping[str, Any]]) -> str:
    if not mesh:
        return "(未配置)"
    text = f"Resurfacer/Trimmer/Prism 子集: {'+'.join(mesh['operations'])}；BaseSize {mesh['base_size_m']} m"
    prism = mesh.get("prism")
    if prism:
        text += (f"；Prism {prism['layers']} 层/总厚 {prism['total_thickness_m']} m/"
                 f"增长率 {prism['stretching']}")
    return text


def _physics_text(ph: Mapping[str, Any]) -> str:
    turb = "层流 Laminar" if ph["turbulence"] == "laminar" else \
        "RANS SST k-ω + KwAllYplusWallTreatment"
    return (f"3D Steady 常密度气体 + Segregated Flow + {turb}；"
            f"rho={ph['density_kg_m3']} kg/m3, mu={ph['viscosity_pa_s']} Pa·s")


def _boundary_text(spec: Mapping[str, Any]) -> str:
    names = ",".join(spec["names"])
    t = spec["type"]
    if t == "velocity-inlet":
        extra = f"{spec['velocity_m_s']} m/s dir={spec['direction']}"
        if "turbulence_intensity" in spec:
            extra += f" TI={spec['turbulence_intensity']}"
        if "turbulent_viscosity_ratio" in spec:
            extra += f" TVR={spec['turbulent_viscosity_ratio']}"
        return f"{t} {extra}"
    if t == "pressure-outlet":
        return f"{t} {spec.get('pressure_pa', 0.0)} Pa"
    return t


def plan(cfg: Any) -> Dict[str, Any]:
    """Read-only user-facing plan. Never launches a process or writes a file."""
    params = generic_params(cfg)
    solve = params["solve"]
    assets = {
        "macro": _asset_info(ASSETS_DIR / "macros" / MACRO_NAME),
        "readback_macro": _asset_info(ASSETS_DIR / "macros" / READBACK_MACRO_NAME),
        "input": {"name": params["input"]["name"], "exists": True,
                  "bytes": params["input"]["bytes"], "sha256": params["input"]["sha256"]},
    }
    home = resolve_starccm_home()
    launcher = (home / _LAUNCHER_REL) if home is not None else None
    mode = params["mode"]
    mode_text = {
        "new": "新建：导入 STL → 物理/边界 → 网格 → 报告 → 分块求解 → 保存 .sim",
        "continue": "续算：重开已有 .sim（保留设置）→ 追加分块求解 → 另存新 .sim",
        "readback": "仅读回：新 server 重开已有 .sim 并校验设置/报告（不求解）",
    }[mode]
    limits = [
        "工程路径 smoke，非验证级 CFD；网格无关性/y+ 校核未做",
        "第一阶段只支持 3D/steady/常密度气体/层流或 SST k-ω；理想气体与其他湍流模型 fail-closed",
        "网格仅支持 Resurfacer/Trimmer/Prism 子集；BOI/sizing/WTM/poly 未支持（fail-closed）",
        "入口/出口仅 velocity-inlet / pressure-outlet；壁面/对称；单区域（多区域需显式 region，其余操作仍为单区）",
        "参考力系数按 STAR 默认 basis：drag=x, lift=y, side=z（results.reference 轴需匹配或留空）",
    ]
    return {
        "schema": SCHEMA_PLAN,
        "solver": SOLVER_ID,
        "solver_label": SOLVER_LABEL,
        "case_name": params["case_name"],
        "template": TEMPLATE_GENERIC,
        "mode": mode,
        "mode_description": mode_text,
        "project": params["project"],
        "run_location": f"projects/{params['project']}/runs/<new timestamp>_generic_{mode}",
        "parameters": {
            "max_iterations": solve["max_iterations"],
            "chunk_iterations": solve["chunk_iterations"],
            "residual_target": solve["residual_target"],
            "force_rel_tol": solve["force_rel_tol"],
            "force_window_chunks": solve["force_window_chunks"],
            "max_wall_ms": solve["max_wall_ms"],
            "solver_timeout_s": solve["solver_timeout_s"],
            "readback_timeout_s": solve["readback_timeout_s"],
            "realtime": solve["realtime"],
            "reference_length_m": params["physics"]["reference_length_m"],
            "parallel": 1,
            "cores": 1,
        },
        "input": {"kind": params["input"]["kind"], "name": params["input"]["name"],
                  "bytes": params["input"]["bytes"], "sha256": params["input"]["sha256"],
                  "builtin_shape": params["input"].get("builtin_shape") or None},
        "geometry": (f"STL 外流场 {params['input']['name']}（{params['input']['bytes']} B）"
                     if mode == "new" else f"已有 .sim {params['input']['name']}（{mode}）"),
        "mesh": {"summary": _mesh_summary(params.get("mesh")),
                 "operations": list((params.get("mesh") or {}).get("operations") or []),
                 "base_size_m": (params.get("mesh") or {}).get("base_size_m"),
                 "prism": (params.get("mesh") or {}).get("prism"),
                 "unverified_features": ["BOI/sizing", "WTM", "polyhedral/tetrahedral"]},
        "physics": _physics_text(params["physics"]),
        "physics_detail": params["physics"],
        "boundaries": {",".join(spec["names"]): _boundary_text(spec) for spec in params["boundaries"]},
        "boundaries_detail": params["boundaries"],
        "reports": params["reports"],
        "stop_criteria": {
            "converged_if": ("全方程最大残差 <= residual_target 且最后 force_window_chunks 个样本主 CD "
                             "相对极差 <= force_rel_tol（无 coefficient 报告时仅看残差）"),
            "otherwise": (f"到 max_iterations={solve['max_iterations']} 或 "
                          f"max_wall_ms={solve['max_wall_ms']} 或审批 timeout 停止，如实标记 converged=false"),
        },
        "approval_required": True,
        "executes_solver": False,
        "estimated_runtime_s": [30, 900],
        "assets": assets,
        "executable_found": bool(launcher and launcher.is_file()),
        "limits": limits,
        "validation_level": VALIDATION_LEVEL,
    }


def preflight(cfg: Any) -> Dict[str, Any]:
    """Read-only launch preflight. Does not start STAR-CCM+ or touch the licence server."""
    errors: List[str] = []
    warnings: List[str] = [
        "工程路径 smoke：网格粗/可能未收敛，非验证级 CFD；不用于 CD/CL 定量签审",
        "STAR-CCM+ 许可是否可用只能由运行时 ccmpsuite checkout 日志确认（本预检不启动许可服务）",
    ]
    checks: Dict[str, Any] = {}
    try:
        params = generic_params(cfg)
        plan_doc = plan(cfg)
    except GenericConfigError as exc:
        return {"ok": False, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
                "template": TEMPLATE_GENERIC, "case_name": str(getattr(cfg, "name", "")),
                "errors": [f"[{exc.code}] {exc}"], "warnings": warnings, "checks": checks,
                "error_code": exc.code, "plan": None, "fix_suggestions": [],
                "approval_required": True, "executes_solver": False,
                "preflight_checked_solver": False}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
                "template": TEMPLATE_GENERIC, "case_name": str(getattr(cfg, "name", "")),
                "errors": [f"STAR-CCM+ 通用配置无效：{type(exc).__name__}: {exc}"],
                "warnings": warnings, "checks": checks, "plan": None, "fix_suggestions": [],
                "approval_required": True, "executes_solver": False,
                "preflight_checked_solver": False}

    home = resolve_starccm_home()
    launcher = (home / _LAUNCHER_REL) if home is not None else None
    exe_ok = bool(launcher and launcher.is_file())
    checks["executable"] = {"found": exe_ok, "name": launcher.name if exe_ok else None,
                            "baseline": "2306"}
    if not exe_ok:
        errors.append("未找到 STAR-CCM+ 2306 可执行文件（star\\bin\\starccm+.bat）；"
                      "请确认安装并设置 CFDAUTOPIPE_STARCCM_HOME 或 STARCCM_HOME")
    license_env = [k for k in _LICENCE_ENV_NAMES if str(os.environ.get(k) or "").strip()]
    bundled_license = False
    if home is not None:
        try:
            bundled_license = any((p / "license.dat").is_file() for p in (home, home.parent))
        except OSError:
            bundled_license = False
    checks["licence"] = {"environment_configured": bool(license_env),
                         "bundled_license_file_present": bool(bundled_license),
                         "runtime_checkout_required": True}
    if not license_env and not bundled_license:
        errors.append("未检测到 STAR-CCM+ 许可配置（CDLMD_LICENSE_FILE/LM_LICENSE_FILE 等未设置，"
                      "安装目录下也无 license.dat）")

    assets = {
        "macro": _asset_info(ASSETS_DIR / "macros" / MACRO_NAME),
        "readback_macro": _asset_info(ASSETS_DIR / "macros" / READBACK_MACRO_NAME),
    }
    missing_assets = [k for k, v in assets.items() if not v.get("exists")]
    if missing_assets:
        errors.append("STAR-CCM+ 通用宏资产缺失：" + ", ".join(missing_assets))
    checks["assets"] = {"ok": not missing_assets, "assets": assets,
                        "macro_sha256": assets["macro"].get("sha256"),
                        "readback_macro_sha256": assets["readback_macro"].get("sha256")}

    input_path = Path(params["input"]["path"])
    input_ok = input_path.is_file()
    if not input_ok:
        errors.append(f"STAR-CCM+ 输入文件缺失：{params['input']['name']}")
    checks["input"] = {"kind": params["input"]["kind"], "name": params["input"]["name"],
                       "exists": input_ok, "bytes": params["input"].get("bytes"),
                       "sha256": params["input"].get("sha256")}
    if params["mode"] == "new":
        checks["input"]["stl_part_name"] = params["geometry"]["part_name"]

    try:
        probe = home if home is not None else REPO
        free_mb = round(shutil.disk_usage(str(probe)).free / (1024 * 1024), 1)
    except OSError:
        free_mb = None
    disk_ok = True if free_mb is None else free_mb >= 200.0
    if not disk_ok:
        errors.append(f"磁盘可用空间不足：{free_mb} MB（至少需要 200 MB）")
    checks["resources"] = {"disk_free_mb": free_mb, "disk_ok": disk_ok, "cpu_count": os.cpu_count(),
                           "solver_processes": 1, "parallel": 1, "np": 1,
                           "max_cores": 1, "job_object_timeout_guard": True}
    checks["budget"] = {"max_iterations": params["solve"]["max_iterations"],
                        "solver_timeout_s": params["solve"]["solver_timeout_s"],
                        "max_wall_ms": params["solve"]["max_wall_ms"]}
    checks["mode"] = params["mode"]
    checks["validation_level"] = VALIDATION_LEVEL
    warnings.extend(plan_doc.get("limits") or [])
    return {
        "ok": not errors, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
        "template": TEMPLATE_GENERIC, "case_name": params["case_name"],
        "mode": params["mode"], "errors": errors, "warnings": warnings, "checks": checks,
        "plan": plan_doc, "fix_suggestions": [],
        "approval_required": True, "executes_solver": False,
        "preflight_checked_solver": False,
    }


def _public_preflight(pf: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "ok": bool(pf.get("ok")),
        "errors": list(pf.get("errors") or []),
        "warnings": list(pf.get("warnings") or []),
        "checks": dict(pf.get("checks") or {}),
        "executes_solver": False,
        "preflight_checked_solver": False,
    }


def build_job_config(params: Mapping[str, Any], *, stl_run_path: Optional[str] = None,
                     input_sim: Optional[str] = None) -> Dict[str, Any]:
    """Build the JSON contract consumed by both generic Java macros."""
    mode = params["mode"]
    out = params["output"]
    job: Dict[str, Any] = {
        "schema": SCHEMA_JOB,
        "mode": mode,
        "case_name": params["case_name"],
        "project": params["project"],
        "solver": SOLVER_ID,
        "region": params.get("region") or "",
        "geometry": {"stl": "", "part_name": "", "units": "m"},
        "input_sim": "",
        "physics": dict(params["physics"]),
        "mesh": dict(params["mesh"]) if params.get("mesh") else {},
        "boundaries": copy.deepcopy(params["boundaries"]),
        "reports": copy.deepcopy(params["reports"]),
        "solve": dict(params["solve"]),
        "output": {
            "sim_file": out["sim_file"],
            "setup_json": "macro_setup.json",
            "summary_json": "macro_summary.json",
            "history_json": "force_history.json",
            "events_jsonl": "events.jsonl",
            "readback_json": "readback_summary.json",
        },
    }
    if mode == "new":
        job["geometry"] = {"stl": str(stl_run_path or params["geometry"]["stl"]),
                           "part_name": params["geometry"]["part_name"], "units": "m"}
    else:
        job["input_sim"] = str(input_sim or params["input_sim"])
    return job


# ---------------------------------------------------------------------------
# readback comparison
# ---------------------------------------------------------------------------

def _close(a: Any, b: Any, rel: float = 1e-5, abs_tol: float = 1e-8) -> bool:
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(x) and math.isfinite(y)):
        return False
    return abs(x - y) <= max(abs_tol, rel * max(abs(x), abs(y)))


def _first_float(text: Any) -> Optional[float]:
    m = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def compare_readback(job: Mapping[str, Any], setup: Mapping[str, Any],
                     summary: Mapping[str, Any], rb: Mapping[str, Any],
                     last_row: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Compare macro setup/summary with the fresh-server readback."""
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, expected: Any, actual: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "expected": expected, "actual": actual})

    add("reopened_in_new_server", rb.get("reopened_in_new_server") is True, True,
        rb.get("reopened_in_new_server"))
    def compare_mesh_against_job() -> None:
        jm = job.get("mesh") or {}
        if not jm:
            return
        rb_mesh = rb.get("mesh") or {}
        ops = list(jm.get("operations") or [])
        add("mesh.base_size_m_readback_equals_job",
            _close(rb_mesh.get("base_size_m"), jm.get("base_size_m")),
            jm.get("base_size_m"), rb_mesh.get("base_size_m"))
        add("mesh.has_prism_readback_equals_job",
            bool(rb_mesh.get("has_prism")) == ("prism" in ops), ("prism" in ops), rb_mesh.get("has_prism"))
        add("mesh.has_trimmer_readback_equals_job",
            bool(rb_mesh.get("has_trimmer")) == ("trimmer" in ops),
            ("trimmer" in ops), rb_mesh.get("has_trimmer"))
        if "prism" in ops and jm.get("prism"):
            pr = jm["prism"]
            add("mesh.prism_layers_readback_equals_job",
                str(rb_mesh.get("prism_layers")) == str(pr.get("layers")),
                pr.get("layers"), rb_mesh.get("prism_layers"))
            add("mesh.prism_total_thickness_readback_equals_job",
                _close(_first_float(rb_mesh.get("prism_total_thickness")), pr.get("total_thickness_m")),
                pr.get("total_thickness_m"), rb_mesh.get("prism_total_thickness"))
            add("mesh.prism_stretching_readback_equals_job",
                _close(rb_mesh.get("prism_stretching"), pr.get("stretching")),
                pr.get("stretching"), rb_mesh.get("prism_stretching"))

    setup_mesh = setup.get("mesh") or {}
    if summary:
        add("iteration_readback_equals_solver",
            str(rb.get("iteration")) == str(summary.get("total_iterations")),
            summary.get("total_iterations"), rb.get("iteration"))
        if last_row is not None:
            add("iteration_history_equals_solver",
                str(last_row.get("iteration")) == str(summary.get("total_iterations")),
                summary.get("total_iterations"), last_row.get("iteration"))
        rb_mesh = rb.get("mesh") or {}
        if not setup_mesh:
            # continue mode keeps the existing mesh: no setup-time mesh snapshot,
            # so compare the readback against the YAML/job mesh expectations.
            compare_mesh_against_job()
        else:
            for key in ("cells", "interior_faces", "vertices", "fv_region_cells"):
                add("mesh." + key + "_readback_equals_setup",
                    str(rb_mesh.get(key)) == str(setup_mesh.get(key)), setup_mesh.get(key), rb_mesh.get(key))
            add("mesh.base_size_m_readback_equals_setup",
                _close(rb_mesh.get("base_size_m"), setup_mesh.get("base_size_m")),
                setup_mesh.get("base_size_m"), rb_mesh.get("base_size_m"))
            add("mesh.prism_layers_readback_equals_setup",
                str(rb_mesh.get("prism_layers")) == str(setup_mesh.get("prism_layers")),
                setup_mesh.get("prism_layers"), rb_mesh.get("prism_layers"))
            add("mesh.prism_total_thickness_readback_equals_setup",
                str(rb_mesh.get("prism_total_thickness")) == str(setup_mesh.get("prism_total_thickness")),
                setup_mesh.get("prism_total_thickness"), rb_mesh.get("prism_total_thickness"))
            add("mesh.prism_stretching_readback_equals_setup",
                _close(rb_mesh.get("prism_stretching"), setup_mesh.get("prism_stretching")),
                setup_mesh.get("prism_stretching"), rb_mesh.get("prism_stretching"))
    else:
        compare_mesh_against_job()

    # boundaries + boundary types
    rb_bounds = {b.get("name"): b.get("type") for b in (rb.get("boundaries") or [])
                 if isinstance(b, Mapping)}
    for spec in job.get("boundaries") or []:
        expected_type = BOUNDARY_CLASS.get(spec.get("type"), "")
        for name in spec.get("names") or []:
            add("boundary:" + str(name) + ":type", rb_bounds.get(name) == expected_type,
                expected_type, rb_bounds.get(name))

    # physics flags and material
    ph = job.get("physics") or {}
    rb_ph = rb.get("physics") or {}
    for key in ("3d", "steady", "gas", "segregated_flow", "constant_density"):
        add("physics." + key + "_true", rb_ph.get(key) is True, True, rb_ph.get(key))
    if ph.get("turbulence") == "laminar":
        expected_flags = {"laminar": True, "turbulent": False, "rans": False, "sst_kw": False,
                          "kw_all_yplus_wall_treatment": False}
    else:
        expected_flags = {"laminar": False, "turbulent": True, "rans": True, "sst_kw": True,
                          "kw_all_yplus_wall_treatment": True}
    for key, wanted in expected_flags.items():
        add("physics." + key, rb_ph.get(key) is wanted, wanted, rb_ph.get(key))
    rb_mat = rb.get("material") or {}
    add("material.density", _close(rb_mat.get("density_kg_m3"), ph.get("density_kg_m3")),
        ph.get("density_kg_m3"), rb_mat.get("density_kg_m3"))
    add("material.viscosity", _close(rb_mat.get("viscosity_pa_s"), ph.get("viscosity_pa_s")),
        ph.get("viscosity_pa_s"), rb_mat.get("viscosity_pa_s"))

    # inlet / outlet values
    rb_inlets = rb.get("inlets") or {}
    rb_outlets = rb.get("outlets") or {}
    for spec in job.get("boundaries") or []:
        t = spec.get("type")
        if t == "velocity-inlet":
            for name in spec.get("names") or []:
                vals = rb_inlets.get(name) or {}
                add("inlet." + name + ".velocity",
                    _close(vals.get("velocity_m_s"), spec.get("velocity_m_s")),
                    spec.get("velocity_m_s"), vals.get("velocity_m_s"))
        elif t == "pressure-outlet":
            for name in spec.get("names") or []:
                vals = rb_outlets.get(name) or {}
                add("outlet." + name + ".pressure",
                    _close(vals.get("pressure_pa"), spec.get("pressure_pa", 0.0), abs_tol=1e-6),
                    spec.get("pressure_pa", 0.0), vals.get("pressure_pa"))

    # reports present + values consistent with solver summary
    reports_cfg = job.get("reports") or {}
    rb_reports = rb.get("reports") or {}
    for kind, value_keys in (("force", ("Fx", "Fy", "Fz")),
                             ("coefficient", ("CD", "CL", "Cz"))):
        for spec in reports_cfg.get(kind) or []:
            name = spec["name"]
            got = rb_reports.get(name)
            add(f"report.{name}.present", isinstance(got, Mapping) and "error" not in got,
                "present", None if not isinstance(got, Mapping) else got.get("error") or "present")
            if summary and isinstance(got, Mapping):
                solver_val = (summary.get("reports_final") or {}).get(name) or {}
                for key in value_keys:
                    add(f"report.{name}.{key}_readback_equals_solver",
                        _close(got.get(key), solver_val.get(key)), solver_val.get(key), got.get(key))
    if summary:
        final_forces = summary.get("final_forces") or {}
        for key in ("Fx", "Fy", "Fz"):
            add("final." + key + "_history_equals_solver",
                last_row is None or _close((last_row.get("forces") or {}).get(key), final_forces.get(key)),
                final_forces.get(key), None if last_row is None else (last_row.get("forces") or {}).get(key))
        for key in ("CD", "CL", "Cz"):
            add("final." + key + "_history_equals_solver",
                last_row is None or _close((last_row.get("forces") or {}).get(key), final_forces.get(key)),
                final_forces.get(key), None if last_row is None else (last_row.get("forces") or {}).get(key))
        # primary force/coeff report vs readback via report.* checks above; also check summary vs readback
        first_force = (reports_cfg.get("force") or [None])[0]
        first_coeff = (reports_cfg.get("coefficient") or [None])[0]
        if first_force:
            got = rb_reports.get(first_force["name"]) or {}
            for key in ("Fx", "Fy", "Fz"):
                add("summary.final." + key + "_readback_equals_solver",
                    _close(got.get(key), final_forces.get(key)), final_forces.get(key), got.get(key))
        if first_coeff:
            got = rb_reports.get(first_coeff["name"]) or {}
            for key in ("CD", "CL", "Cz"):
                add("summary.final." + key + "_readback_equals_solver",
                    _close(got.get(key), final_forces.get(key)), final_forces.get(key), got.get(key))
    return {"schema": SCHEMA_READBACK_CHECK, "all_ok": all(c["ok"] for c in checks),
            "checks_total": len(checks), "checks_passed": sum(1 for c in checks if c["ok"]),
            "checks": checks}


# ---------------------------------------------------------------------------
# small local helpers
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> Dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        return doc if isinstance(doc, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def read_events(path: Path) -> List[Dict[str, Any]]:
    """Parse a macro events.jsonl file, ignoring half-written lines."""
    out: List[Dict[str, Any]] = []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append(doc)
    return out


def _collect_generic_payload(line: str) -> Tuple[str, str]:
    s = line.strip()
    for prefix in ("CFDAUTOPIPE_GEN_RB_", "CFDAUTOPIPE_GEN_"):
        if s.startswith(prefix):
            body = s[len(prefix):]
            if "=" in body:
                k, v = body.split("=", 1)
                return k.strip(), v.strip()
            return body.strip(), ""
    return "", ""


def _make_history_png(rows: List[Dict[str, Any]], out_path: Path, title: str) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:  # noqa: BLE001
        return False
    if not rows:
        return False
    xs = [r.get("iteration") for r in rows]
    fig, axes = plt.subplots(2, 1, figsize=(9.5, 7.5), sharex=True,
                             gridspec_kw={"height_ratios": [1.25, 1.0]})
    ax = axes[0]
    keys = sorted({k for r in rows for k in ((r.get("residuals") or {}))})
    for k in keys:
        ys = [(r.get("residuals") or {}).get(k) for r in rows]
        ax.semilogy(xs, ys, marker=".", ms=3, label=k)
    ax.set_ylabel("Residuals (log scale)")
    ax.grid(True, which="both", alpha=0.25)
    if keys:
        ax.legend(fontsize=8, ncol=min(3, len(keys)))
    ax.set_title(title)
    ax2 = axes[1]
    ax2.plot(xs, [(r.get("forces") or {}).get("CD") for r in rows], marker="o", ms=3,
             label="CD (primary coefficient report)")
    ax2.plot(xs, [(r.get("forces") or {}).get("CL") for r in rows], marker=".", ms=4,
             label="CL")
    ax2.set_xlabel("Iteration")
    ax2.set_ylabel("Coefficient")
    ax2.grid(True, alpha=0.25)
    ax2.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
    return True


def _derive_reference(params: Mapping[str, Any]) -> Dict[str, Any]:
    ph = params["physics"]
    coeff = (params.get("reports") or {}).get("coefficient") or []
    first = coeff[0] if coeff else {}
    return {"rho_kg_m3": ph["density_kg_m3"], "U_m_s": first.get("reference_velocity"),
            "area_m2": first.get("reference_area_m2"),
            "length_m": ph.get("reference_length_m")}


def _primary_from_readback(job: Mapping[str, Any], rb: Mapping[str, Any]) -> Dict[str, Any]:
    reports = rb.get("reports") or {}
    rf = (job.get("reports") or {}).get("force") or []
    rc = (job.get("reports") or {}).get("coefficient") or []
    f = reports.get(rf[0]["name"]) if rf else None
    c = reports.get(rc[0]["name"]) if rc else None
    out: Dict[str, Any] = {}
    for key in ("Fx", "Fy", "Fz"):
        out[key] = f.get(key) if isinstance(f, Mapping) else None
    for key in ("CD", "CL", "Cz"):
        out[key] = c.get(key) if isinstance(c, Mapping) else None
    out["forces_complete"] = bool(isinstance(f, Mapping) and isinstance(c, Mapping)
                                  and "error" not in f and "error" not in c)
    return out


# ---------------------------------------------------------------------------
# approved run (lifecycle + job store + readback)
# ---------------------------------------------------------------------------

def run_case(
    cfg: SimulationConfig,
    *,
    approval: Optional[Mapping[str, Any]] = None,
    approval_artifact: Optional[str] = None,
    project: Optional[str] = None,
    project_root: Optional[str] = None,
    registry_path: Optional[str] = None,
    data_root: Optional[str] = None,
    job_store_dir: Optional[str] = None,
    ui_api: str = "http://127.0.0.1:8765",
    owner_label: str = "cfdautopipe.starccm_generic",
) -> Dict[str, Any]:
    """Run one approved generic STAR-CCM+ case through the existing lifecycle.

    Without an approval record this only returns plan + preflight and starts
    nothing (no run dir, no job store entry, no solver process, no file write).
    """
    pf = preflight(cfg)
    if not pf.get("ok"):
        return {
            "success": False, "ok": False, "status": "preflight_failed",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "heavy_started": False, "run_registered": False, "approval_required": True,
            "message": "STAR-CCM+ preflight 未通过：" + "；".join(pf.get("errors") or []),
            "errors": list(pf.get("errors") or []),
            "warnings": list(pf.get("warnings") or []),
            "preflight": _public_preflight(pf), "plan": pf.get("plan"),
        }
    if approval is None:
        return {
            "success": False, "ok": False, "status": "approval_required",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "heavy_started": False, "run_registered": False, "approval_required": True,
            "requires_user_confirmation": True,
            "message": ("需要用户明确确认后才启动 STAR-CCM+：请先向用户展示计划/预算/停止条件/"
                        "已知限制，用户确认后再带 approve=True、approved_by=用户标识 调用；"
                        "本次未启动求解、未创建运行记录。"),
            "approval": {"status": "required", "required": True, "recorded": False},
            "plan": pf.get("plan"), "preflight": _public_preflight(pf),
        }
    try:
        verified = run_approval.verify_approval_record(approval, cfg)
    except run_approval.ApprovalError as exc:
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "heavy_started": False, "run_registered": False,
            "message": f"run not started: approval rejected: {exc}",
            "approval": run_approval.rejection_summary(exc),
        }
    scope_budget = dict((verified.get("scope") or {}).get("budget") or {})
    try:
        approved_timeout = float(scope_budget["timeout_s"])
    except (KeyError, TypeError, ValueError):
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "heavy_started": False, "run_registered": False,
            "message": "run not started: approval scope has no numeric budget.timeout_s",
            "approval": run_approval.rejection_summary(run_approval.ApprovalError(
                "approval scope timeout_s is missing or invalid", "budget_mismatch")),
        }
    if approved_timeout < SOLVER_TIMEOUT_BOUNDS[0] or approved_timeout > SOLVER_TIMEOUT_BOUNDS[1]:
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "heavy_started": False, "run_registered": False,
            "message": f"run not started: approved timeout_s={approved_timeout} outside "
                       f"[{SOLVER_TIMEOUT_BOUNDS[0]:g}, {SOLVER_TIMEOUT_BOUNDS[1]:g}]",
            "approval": run_approval.rejection_summary(run_approval.ApprovalError(
                "approval scope timeout_s is outside the supported bounds", "budget_mismatch")),
        }
    try:
        params = generic_params(cfg)
    except GenericConfigError as exc:
        return {"success": False, "ok": False, "status": "config_failed",
                "solver": SOLVER_ID, "heavy_started": False, "run_registered": False,
                "error_code": exc.code, "errors": [f"[{exc.code}] {exc}"],
                "message": f"STAR-CCM+ 通用配置无效: [{exc.code}] {exc}"}
    mode = params["mode"]
    solve = params["solve"]
    max_iter = int(solve["max_iterations"])
    chunk_iter = int(solve["chunk_iterations"])
    res_target = float(solve["residual_target"])
    force_tol = float(solve["force_rel_tol"])
    force_window = int(solve["force_window_chunks"])
    max_wall_ms = int(solve["max_wall_ms"])
    solver_timeout_s = min(float(solve["solver_timeout_s"]), approved_timeout)
    readback_timeout_s = min(float(solve["readback_timeout_s"]), approved_timeout)
    realtime = bool(solve["realtime"])
    project_name = str(project or params["project"])
    cfg._starccm_budget = dict(scope_budget)

    home = resolve_starccm_home()
    assert home is not None  # preflight verified executable
    launcher = home / _LAUNCHER_REL
    macro_src = ASSETS_DIR / "macros" / MACRO_NAME
    rb_macro_src = ASSETS_DIR / "macros" / READBACK_MACRO_NAME
    project_root_path = Path(project_root) if project_root is not None else REPO / "projects"
    registry_path_value = (Path(registry_path) if registry_path is not None
                           else REPO / "projects" / "results_db.json")
    approval_summary = run_approval.approval_summary(verified, artifact_path=approval_artifact)
    mode_title = {"new": "通用新建算例", "continue": "通用续算",
                  "readback": "通用只读读回"}[mode]
    run = None
    run_dir: Optional[Path] = None
    job: Dict[str, Any] = {}
    state: Dict[str, Any] = {
        "setup": {}, "summary": {}, "last_step": 0, "last_ui_sample": 0.0,
        "ui_observations": [], "ui_error": None, "last_heartbeat": 0.0,
        "setup_refreshed": False, "markers": {},
    }
    solver_result: Dict[str, Any] = {}
    readback_result: Dict[str, Any] = {}
    approval_artifact_path = Path(approval_artifact) if approval_artifact else None
    limits = [
        "工程路径 smoke，非验证级 CFD；网格无关性/y+ 校核未做，未收敛时不得当作定量结果",
        "通用驱动第一阶段支持矩阵有限（见 docs/STARCCM_Generic_Driver.md）；不支持项 fail-closed",
        "薄片/内置模板网格为自建粗网格，与主交付网格不同；不得用于工程签审",
    ]
    snap_files: Dict[str, str] = {
        "solver_macro": str(macro_src),
        "readback_macro": str(rb_macro_src),
        "driver_module": str(Path(__file__).resolve()),
    }
    source_yaml = getattr(cfg, "_source_yaml_path", None)
    if source_yaml:
        snap_files["case_yaml"] = str(source_yaml)
    if mode == "new":
        snap_files["geometry_stl"] = str(params["geometry"]["stl"])
    else:
        snap_files["input_sim"] = str(params["input_sim"])
    try:
        LOGGER.setLevel(logging.INFO)
        run = run_lifecycle(
            cfg, project=project_name, project_root=str(project_root_path),
            run_label=f"generic_{mode}",
            title=f"STAR-CCM+ 2306 通用驱动：{mode_title}（{params['case_name']}）",
            goal=(f"配置驱动通用宏（{mode}）：{_physics_text(params['physics'])}；"
                  f"{_mesh_summary(params.get('mesh'))}；有界分块求解/读回校验；工程 smoke 非验证级"),
            heartbeat_interval_s=1.0, poll_interval_s=0.25,
            auto_sync_force_history=True, attach_log=True,
            owner_label=owner_label,
            max_iterations=(None if mode == "readback" else max_iter),
            command=["cmd.exe", "/d", "/c", "call", str(launcher), "-batch",
                     "<project_run_dir>\\inputs\\" + (READBACK_MACRO_NAME if mode == "readback"
                                                       else MACRO_NAME), "-np", "1"],
            snapshot_files=snap_files,
            snapshot_metadata={
                "workflow": "starccm_generic",
                "solver": SOLVER_LABEL, "solver_id": SOLVER_ID,
                "template": TEMPLATE_GENERIC, "mode": mode,
                "case_kind": f"generic_starccm_{mode}",
                "approval_id": verified.get("approval_id"),
                "approval_source": verified.get("source"),
                "approved_by": verified.get("approved_by"),
                "budget": scope_budget,
                "physics": _physics_text(params["physics"]),
                "mesh": _mesh_summary(params.get("mesh")),
                "boundaries": {",".join(s["names"]): _boundary_text(s) for s in params["boundaries"]},
                "input": {"kind": params["input"]["kind"], "name": params["input"]["name"],
                          "sha256": params["input"]["sha256"]},
                "limits": limits,
            },
            approval=verified,
            registry_path=str(registry_path_value), data_root=data_root,
            job_store_dir=job_store_dir,
        )
        run.start()
        run_dir = run.run_dir
        assert run_dir is not None
        inputs_dir = run_dir / "inputs"
        inputs_dir.mkdir(exist_ok=True)
        shutil.copyfile(macro_src, inputs_dir / MACRO_NAME)
        shutil.copyfile(rb_macro_src, inputs_dir / READBACK_MACRO_NAME)
        stl_run_path: Optional[str] = None
        if mode == "new":
            stl_name = params["input"]["name"]
            stl_run_path = str(inputs_dir / stl_name)
            shutil.copyfile(params["geometry"]["stl"], stl_run_path)
        job = build_job_config(params, stl_run_path=stl_run_path,
                               input_sim=params["input_sim"] if mode != "new" else None)
        write_json_atomic(run_dir / "job_config.json", job)
        fh_path = run_dir / "force_history.json"
        if mode != "readback":
            run.watch_force_history(fh_path)
        env = dict(os.environ)
        env["STARCCM_HOME"] = str(home)

        def _enter_iterate_from_setup() -> None:
            if state.get("setup_refreshed"):
                return
            setup_path = run_dir / "macro_setup.json"
            if not setup_path.is_file():
                return
            state["setup"] = _read_json(setup_path)
            state["setup_refreshed"] = True
            try:
                if run.current_stage in ("plan", "launch"):
                    run.stage("iterate", message=f"STAR-CCM+ 通用 {mode} 分块求解（预算 {max_iter} 步）")
                run.refresh_resolved_snapshot(
                    files={"solver_macro_run": str(inputs_dir / MACRO_NAME),
                           "macro_setup": str(setup_path),
                           "job_config": str(run_dir / "job_config.json")},
                    readback={"starccm_setup": state["setup"]},
                    metadata={"mesh_cells": (state["setup"].get("mesh") or {}).get("cells"),
                              "mode": mode})
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("refresh after setup failed: %s", exc)

        def _drain_history() -> None:
            doc = read_force_history(fh_path)
            rows = doc.get("history") or []
            if not rows:
                return
            last = rows[-1]
            step = last.get("step", last.get("iteration"))
            if isinstance(step, int) and step > state["last_step"]:
                state["last_step"] = step
                try:
                    run.sync_force_history()
                    run.progress(done=step, total=max_iter,
                                 message=f"STAR-CCM+ 通用 {mode} 迭代 {step}/{max_iter}")
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("progress sync failed: %s", exc)

        def on_line(kind: str, line: str) -> None:
            if kind == "err":
                if line.strip():
                    LOGGER.info("[stderr] %s", line.strip())
                return
            key, val = _collect_generic_payload(line)
            if key:
                state["markers"][key] = val
                LOGGER.info("[gen:%s] %s", key, val)
            elif any(tok in line for tok in ("Done importing", "Executing Mesh Operation",
                                             "Mesh Operation", "Saving:", "error:", "Error",
                                             "Exception", "WARNING", "Warning")):
                LOGGER.info("[solver] %s", line.strip())
            if key == "SETUP_READY":
                _enter_iterate_from_setup()
            elif key == "CHUNK":
                _drain_history()

        def rb_line(kind: str, line: str) -> None:
            if kind == "out":
                key, val = _collect_generic_payload(line)
                if key:
                    state["markers"]["RB_" + key] = val
                    LOGGER.info("[readback:%s] %s", key, val)
            elif line.strip():
                LOGGER.info("[readback:stderr] %s", line.strip())

        def tick() -> None:
            _enter_iterate_from_setup()
            _drain_history()
            now = time.monotonic()
            if now - state["last_heartbeat"] >= 0.9:
                state["last_heartbeat"] = now
                try:
                    run.heartbeat()
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("heartbeat failed: %s", exc)
            if realtime and now - state["last_ui_sample"] >= 0.45:
                state["last_ui_sample"] = now
                snap = _fetch_ui_snapshot(ui_api, str(run.job_id))
                if snap:
                    if snap.get("http_ok") is False:
                        state["ui_error"] = snap.get("error")
                    elif state.get("ui_observations"):
                        prev = state["ui_observations"][-1]
                        if (snap.get("status") == prev.get("status") and
                                snap.get("stage") == prev.get("stage") and
                                (snap.get("progress") or {}).get("current") ==
                                (prev.get("progress") or {}).get("current") and
                                snap.get("http_ok") == prev.get("http_ok") and
                                now - state.get("last_ui_write", 0.0) < 5.0):
                            return
                    state["ui_observations"].append(snap)
                    state["last_ui_write"] = now
                    try:
                        write_json_atomic(run_dir / "ui_live_observations.json",
                                          {"job_id": run.job_id, "api": ui_api,
                                           "observations": state["ui_observations"]})
                    except Exception:  # noqa: BLE001
                        pass

        events: List[Dict[str, Any]] = []
        history: Dict[str, Any] = {}
        rows: List[Dict[str, Any]] = []
        summary: Dict[str, Any] = {}
        setup: Dict[str, Any] = {}
        if mode != "readback":
            command = ["cmd.exe", "/d", "/c", "call", str(launcher), "-batch",
                       str(inputs_dir / MACRO_NAME), "-np", "1"]
            run.stage("launch", message="启动 STAR-CCM+ 2306 headless：读取 job_config.json 并配置通用算例")
            run.note(f"Launcher={launcher.name}; mode={mode}; max_iterations={max_iter}; "
                     f"timeout={solver_timeout_s}s; max_wall_ms={max_wall_ms}; np=1")
            solver_result = _run_bounded(command, run_dir, env, solver_timeout_s,
                                         "starccm", line_cb=on_line, tick_cb=tick)
            _drain_history()
            events = read_events(run_dir / "events.jsonl")
            macro_error = _read_json(run_dir / "macro_error.json")
            if solver_result.get("timed_out"):
                raise RuntimeError(
                    f"STAR-CCM+ generic solver timed out after {solver_timeout_s}s; "
                    f"timeout={solver_result.get('timed_out')} job_object_terminated=true")
            if solver_result.get("exit_code") != 0:
                raise RuntimeError(
                    f"STAR-CCM+ generic solver failed: exit_code={solver_result.get('exit_code')} "
                    f"macro_error={macro_error or state['markers'].get('ERROR') or 'unknown'}")
            setup = state["setup"] or _read_json(run_dir / "macro_setup.json")
            summary = _read_json(run_dir / "macro_summary.json")
            history = read_force_history(run_dir / "force_history.json")
            rows = history.get("history") or []
            if not summary or not rows or not (run_dir / job["output"]["sim_file"]).is_file():
                raise RuntimeError("STAR-CCM+ generic macro exited 0 but required outputs are missing")
            run.stage("extract", message="提取残差/力/系数历史并生成 CSV/PNG")
            _derive_history_csv(history, run_dir / "force_history.csv")
            try:
                _make_history_png(rows, run_dir / "history_plots.png",
                                  f"STAR-CCM+ 2306 generic {mode} ({params['case_name']}): "
                                  "residuals & force history (engineering smoke, unvalidated)")
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("history plot failed: %s: %s", type(exc).__name__, exc)
            LOGGER.info("history rows=%d, iterations=%s, stop=%s, converged=%s",
                        len(rows), summary.get("iterations"), summary.get("stop_reason"),
                        summary.get("converged"))
        else:
            run.stage("readback", message="仅读回模式：不求解，新 STAR-CCM+ server 重开 .sim 校验")

        run.stage("save", message="新 STAR-CCM+ server 重开 .sim 读回并校验设置/报告")
        rb_cmd = ["cmd.exe", "/d", "/c", "call", str(launcher), "-batch",
                  str(inputs_dir / READBACK_MACRO_NAME), "-np", "1"]
        readback_result = _run_bounded(rb_cmd, run_dir, env, readback_timeout_s,
                                       "readback", line_cb=rb_line, tick_cb=tick)
        rb = _read_json(run_dir / "readback_summary.json")
        rb_error = _read_json(run_dir / "readback_error.json")
        if readback_result.get("timed_out"):
            raise RuntimeError(f"STAR-CCM+ generic readback timed out after {readback_timeout_s}s")
        if readback_result.get("exit_code") != 0 or not rb:
            raise RuntimeError(
                f"STAR-CCM+ generic readback failed: exit_code={readback_result.get('exit_code')} "
                f"readback_error={rb_error or 'unknown'}")
        check = compare_readback(job, setup, summary, rb, rows[-1] if rows else None)
        write_json_atomic(run_dir / "readback_check.json", check)
        if not check.get("all_ok"):
            bad = [c["name"] for c in check["checks"] if not c["ok"]]
            raise RuntimeError("readback consistency check failed: " + ", ".join(bad[:12]))

        final_forces = (summary.get("final_forces") if summary else None) or \
            _primary_from_readback(job, rb)
        def _opt(v: Any) -> Optional[float]:
            try:
                f = float(v) if v is not None else None
                return f if f is not None and math.isfinite(f) else None
            except (TypeError, ValueError):
                return None
        final_f = {k: _opt(final_forces.get(k)) for k in ("Fx", "Fy", "Fz", "CD", "CL", "Cz")}
        residual_final = {k: float(v) for k, v in ((summary.get("final_residuals") or {}).items())
                          if isinstance(v, (int, float))}
        converged_flag = bool(summary.get("converged")) if summary else False
        setup_mesh = setup.get("mesh") or rb.get("mesh") or {}
        setup_physics = setup.get("physics") or {}
        physics_doc = {
            "3d": bool((rb.get("physics") or {}).get("3d")),
            "steady": bool((rb.get("physics") or {}).get("steady")),
            "single_component_gas": bool((rb.get("physics") or {}).get("gas")),
            "segregated_flow": bool((rb.get("physics") or {}).get("segregated_flow")),
            "constant_density": bool((rb.get("physics") or {}).get("constant_density")),
            "laminar": bool((rb.get("physics") or {}).get("laminar")),
            "turbulent": bool((rb.get("physics") or {}).get("turbulent")),
            "rans": bool((rb.get("physics") or {}).get("rans")),
            "sst_kw": bool((rb.get("physics") or {}).get("sst_kw")),
            "kw_all_yplus_wall_treatment": bool((rb.get("physics") or {}).get("kw_all_yplus_wall_treatment")),
            "material": (rb.get("material") or {}).get("name"),
            "density_kg_m3": params["physics"]["density_kg_m3"],
            "viscosity_pa_s": params["physics"]["viscosity_pa_s"],
            "initial_velocity_m_s": list(params["physics"]["initial_velocity_m_s"]),
        }
        iterations_doc = {
            "iterations": int(summary.get("iterations", 0) or 0) if summary else 0,
            "iteration_offset": int(summary.get("iteration_offset", 0) or 0) if summary else 0,
            "total_iterations": int(summary.get("total_iterations", 0) or 0) if summary
            else int(rb.get("iteration", 0) or 0),
            "max_iterations": int(summary.get("max_iterations", 0) or 0) if summary else 0,
            "chunk_iterations": int(summary.get("chunk_iterations", 0) or 0) if summary else 0,
            "chunks": int(summary.get("chunks", 0) or 0) if summary else 0,
            "stop_reason": summary.get("stop_reason") if summary else "readback_only",
            "converged": converged_flag,
            "residual_target": params["solve"]["residual_target"],
            "force_rel_tol": params["solve"]["force_rel_tol"],
            "force_window_chunks": params["solve"]["force_window_chunks"],
            "final_residual_max": _opt(summary.get("final_residual_max")) if summary else None,
            "final_residuals": residual_final,
            "server_wall_ms": int(summary.get("total_wall_ms", 0) or 0) if summary else 0,
        }
        summary_doc = {
            "schema": SCHEMA_RUN_SUMMARY,
            "solver": SOLVER_LABEL,
            "solver_version": setup.get("solver_version") or rb.get("star_version"),
            "solver_product": setup.get("solver_product"),
            "backend": "starccm-real-headless",
            "simulated": False,
            "validation_level": VALIDATION_LEVEL,
            "template": TEMPLATE_GENERIC,
            "mode": mode,
            "case_name": params["case_name"],
            "project": project_name,
            "input": {"kind": params["input"]["kind"], "name": params["input"]["name"],
                      "bytes": params["input"].get("bytes"), "sha256": params["input"].get("sha256"),
                      "builtin_shape": params["input"].get("builtin_shape") or None,
                      "part_name": params["geometry"]["part_name"] or None},
            "mesh": {
                "cells": setup_mesh.get("cells"),
                "interior_faces": setup_mesh.get("interior_faces"),
                "vertices": setup_mesh.get("vertices"),
                "fv_region_cells": setup_mesh.get("fv_region_cells"),
                "base_size_m": setup_mesh.get("base_size_m"),
                "prism_layers": setup_mesh.get("prism_layers"),
                "prism_total_thickness": setup_mesh.get("prism_total_thickness"),
                "prism_stretching": setup_mesh.get("prism_stretching"),
                "has_prism": setup_mesh.get("has_prism"),
                "has_trimmer": setup_mesh.get("has_trimmer"),
                "operations": (params.get("mesh") or {}).get("operations"),
                "mesh_report": (setup.get("mesh") or {}).get("mesh_report"),
            },
            "physics": physics_doc,
            "boundaries": setup.get("boundaries") or rb.get("boundaries"),
            "boundary_types": setup.get("boundary_types") or {
                b.get("name"): b.get("type") for b in (rb.get("boundaries") or [])
                if isinstance(b, Mapping)},
            "reports": {"config": job.get("reports"),
                        "final": summary.get("reports_final") if summary else rb.get("reports")},
            "reference": _derive_reference(params),
            "solve": iterations_doc,
            "final": final_f,
            "converged": converged_flag,
            "readback_ok": True,
            "readback_checks_passed": check.get("checks_passed"),
            "readback_checks_total": check.get("checks_total"),
            "readback_checks": check.get("checks"),
            "solver_process": solver_result,
            "readback_process": readback_result,
            "history_rows": len(rows),
            "events_count": len(events),
            "job_config": job,
            "approval": approval_summary,
            "files": [],
            "limits": limits,
        }
        key_files = [
            job["output"]["sim_file"], "job_config.json", "macro_setup.json",
            "macro_summary.json", "macro_error.json", "readback_summary.json",
            "readback_error.json", "readback_check.json", "force_history.json",
            "force_history.csv", "history_plots.png", "residuals.csv", "mesh_report.txt",
            "events.jsonl", "live_status.json", "starccm_stdout.bin", "starccm_stderr.bin",
            "readback_stdout.bin", "readback_stderr.bin", "ui_live_observations.json",
        ]
        artifact_files = [str(run_dir / name) for name in key_files if (run_dir / name).is_file()]
        summary_doc["files"] = artifact_files
        summary_doc["files_sha256"] = {Path(p).name: sha256_file(Path(p)) for p in artifact_files}
        write_json_atomic(run_dir / "run_summary.json", summary_doc)
        artifact_files.append(str(run_dir / "run_summary.json"))
        if approval_artifact and Path(approval_artifact).is_file():
            artifact_files.append(str(approval_artifact))
        LOGGER.info("readback all_ok=%s (%s/%s)", check.get("all_ok"),
                    check.get("checks_passed"), check.get("checks_total"))
        _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        try:
            run.refresh_resolved_snapshot(
                files={Path(p).name: p for p in artifact_files + [str(run_dir / "artifact_manifest.json")]},
                readback={"run_summary": summary_doc, "readback": rb, "readback_check": check},
                metadata={"mesh_cells": setup_mesh.get("cells"), "mode": mode,
                          "stop_reason": iterations_doc["stop_reason"],
                          "converged": converged_flag})
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("final snapshot refresh failed: %s", exc)

        run.stage("cleanup", message="校验产物哈希、写 manifest，完成生命周期登记")
        _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        warnings = list(limits)
        if not converged_flag and mode != "readback":
            warnings.append("solver did not satisfy convergence criteria; treat as unconverged engineering smoke")
        final_result = {
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "mode": mode, "success": True, "ok": True,
            "converged": converged_flag,
            "CL": final_f["CL"], "CD": final_f["CD"],
            "Fx": final_f["Fx"], "Fy": final_f["Fy"], "Fz": final_f["Fz"],
            "Cz": final_f["Cz"],
            "forces_complete": all(v is not None for v in final_f.values()),
            "iterations": iterations_doc["iterations"],
            "total_iterations": iterations_doc["total_iterations"],
            "max_iterations": iterations_doc["max_iterations"],
            "stop_reason": iterations_doc["stop_reason"],
            "final_residuals": residual_final,
            "reference": summary_doc["reference"],
            "mesh": summary_doc["mesh"], "physics": summary_doc["physics"],
            "readback_ok": True,
            "validation_level": VALIDATION_LEVEL,
            "approval": approval_summary,
            "files": artifact_files + [str(run_dir / "artifact_manifest.json")],
            "mesh_warnings": warnings,
            "message": (
                f"STAR-CCM+ 2306 generic {mode} finished: iterations={iterations_doc['iterations']}, "
                f"stop={iterations_doc['stop_reason']}, converged={converged_flag}, "
                f"CD={final_f['CD']}, CL={final_f['CL']}, readback_ok=true"),
        }
        final_result["starccm_summary"] = summary_doc
        final_result["readback_check"] = check
        res = run.succeed(final_result)
        _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        out = dict(res)
        out.update({
            "ok": True, "success": True, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "template": TEMPLATE_GENERIC, "mode": mode,
            "job_id": run.job_id, "run_id": res.get("run_id") or run.run_id,
            "run_dir": str(run_dir), "status": "completed",
            "approval_required": True, "heavy_started": True,
            "approval": approval_summary,
            "ui_live_url": (ui_api.rstrip("/") + "/api/jobs/" + str(run.job_id)) if realtime else None,
            "ui_live_observations": len(state["ui_observations"]),
            "ui_error": state.get("ui_error"),
            "validation_level": VALIDATION_LEVEL,
            "limits": limits,
        })
        # Automatic terminal default field slices: only after the real run has
        # already succeeded/finalized, only when cfg.results.field_slices is
        # enabled (default), and never allowed to change the run result.
        if mode != "readback":
            try:
                from cfdautopipe import starccm_field_slices as _SFS

                _writer = getattr(run, "writer", None)
                _auto = _SFS.auto_backfill_after_run(
                    cfg, job_id=run.job_id,
                    job_store_dir=(getattr(_writer, "store_dir", None)
                                   if _writer is not None else None),
                    run_dir=run_dir, sim_rel=job["output"]["sim_file"],
                    dimension=str(getattr(cfg, "dimension", "3d") or "3d"))
                if isinstance(_auto, Mapping) and isinstance(_auto.get("summary"), Mapping):
                    out["field_slices"] = dict(_auto["summary"])
                out["field_slices_auto"] = {
                    k: _auto.get(k) for k in
                    ("enabled", "attempted", "status", "ok", "reason", "event_seq", "warning")
                }
                if _auto.get("warning"):
                    LOGGER.warning("auto field slices: %s", _auto.get("warning"))
                elif _auto.get("status") in ("backfilled", "already_backfilled"):
                    LOGGER.info("auto field slices: %s event_seq=%s",
                                _auto.get("status"), _auto.get("event_seq"))
            except Exception as exc:  # noqa: BLE001 - hook must never affect the finished run
                LOGGER.warning("auto field slices hook failed: %s: %s", type(exc).__name__, exc)
                out["field_slices_auto"] = {
                    "enabled": None, "attempted": False, "status": "skipped",
                    "ok": False, "reason": "hook_error",
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                }
        else:
            out["field_slices_auto"] = {
                "enabled": None, "attempted": False, "status": "skipped",
                "ok": False, "reason": "readback_mode_no_new_sim",
            }
        return out
    except BaseException as exc:  # noqa: BLE001
        LOGGER.error("STAR-CCM+ generic route failed: %s: %s", type(exc).__name__, exc)
        timed_out = bool(solver_result.get("timed_out") or readback_result.get("timed_out"))
        macro_error = _read_json(run_dir / "macro_error.json") if run_dir else {}
        rb_error = _read_json(run_dir / "readback_error.json") if run_dir else {}
        partial = {
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL, "template": TEMPLATE_GENERIC,
            "mode": mode, "success": False, "ok": False,
            "status": "timeout" if timed_out else "failed",
            "validation_level": VALIDATION_LEVEL, "approval": approval_summary,
            "error": f"{type(exc).__name__}: {exc}",
            "error_code": macro_error.get("code") or rb_error.get("code") or None,
            "message": f"STAR-CCM+ 通用 {mode} 运行失败: {type(exc).__name__}: {exc}",
            "macro_error": macro_error or None,
            "readback_error": rb_error or None,
            "solver_process": solver_result, "readback_process": readback_result,
            "files": [str(p) for p in (
                (run_dir / job["output"]["sim_file"]) if (run_dir and job) else None,
                (run_dir / "job_config.json") if run_dir else None,
                (run_dir / "macro_error.json") if run_dir else None,
                (run_dir / "macro_summary.json") if run_dir else None,
                (run_dir / "force_history.json") if run_dir else None,
                (run_dir / "readback_error.json") if run_dir else None,
                (run_dir / "readback_summary.json") if run_dir else None,
                (run_dir / "starccm_stdout.txt") if run_dir else None,
                (run_dir / "readback_stdout.txt") if run_dir else None,
            ) if p and p.is_file()],
        }
        if run is not None and run_dir is not None:
            try:
                run.fail(f"{type(exc).__name__}: {exc}", result=partial)
                _write_manifest(run_dir, run_dir / "artifact_manifest.json")
            except Exception as exc2:  # noqa: BLE001
                LOGGER.error("run.fail also failed: %s: %s", type(exc2).__name__, exc2)
        out = dict(partial)
        if run is not None:
            out.update({"job_id": run.job_id, "run_id": run.run_id,
                        "run_dir": str(run_dir) if run_dir else None, "approval": approval_summary})
        return out


def _write_manifest(run_dir: Path, out_path: Path) -> Dict[str, Any]:
    items = []
    skip = {out_path.name, out_path.name + ".tmp"}
    for p in sorted(run_dir.rglob("*")):
        if not p.is_file() or p.is_symlink() or p.name in skip:
            continue
        rel = str(p.relative_to(run_dir)).replace("\\", "/")
        items.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    doc = {"schema": "starccm.generic.artifact_manifest.v1",
           "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "run_dir": str(run_dir), "files": items}
    write_json_atomic(out_path, doc)
    return doc


__all__ = [
    "GenericConfigError", "SCHEMA_CASE", "SCHEMA_JOB", "SCHEMA_PLAN", "TEMPLATE_GENERIC",
    "BUILTIN_SHAPES", "SUPPORTED_MESH_OPERATIONS", "SUPPORTED_BOUNDARY_TYPES",
    "SUPPORTED_TURBULENCE", "generic_params", "is_generic_case", "build_job_config",
    "plan", "preflight", "compare_readback", "read_events", "run_case",
]
