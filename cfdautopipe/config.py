"""YAML configuration schema and loader for CFDAutoPipe.

A simulation run is fully described by a single YAML file. The loader
validates required fields and returns typed dataclasses consumed by the
drivers. Validation errors raise :class:`ConfigError` with actionable
messages.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from cfdautopipe.errors import ConfigError
from cfdautopipe.field_watch import normalize_watch_config
from cfdautopipe.field_slices import normalize_slice_config

logger = logging.getLogger("cfdautopipe.config")

#: unresolved zone-name placeholders an LLM may emit (e.g. "<?>inlet").
_PLACEHOLDER_RE = re.compile(r"<\?[^>]*\?>|<\?>|\{\{[^}]*\}\}")


def _reject_placeholder(value: Any, where: str) -> None:
    """Deterministic gate: a placeholder zone name must never reach a run."""
    if value is None:
        return
    if _PLACEHOLDER_RE.search(str(value)):
        raise ConfigError(
            f"{where} 含未解析的面名占位符 {value!r}；"
            "请先在第 5 步读取边界名，再生成/运行配置")


#: Central legacy-key map (ONE place; never scatter ``if key in ...`` fallbacks).
#: The single canonical schema is the ``to_config_dict`` / SimulationConfig
#: shape. ``"top"`` maps top-level keys; the others map within a section.
LEGACY_CONFIG_KEYS: Dict[str, Dict[str, str]] = {
    "solve": {"time_step": "transient_time_step"},
    "results": {"formats": "export_formats"},
    # §13: ``fluid.solver`` was a duplicate of ``fluid.model``; converge on the
    # single canonical field (an old YAML's solver still loads).
    "fluid": {"solver": "model"},
    "top": {"boundaries": "boundary"},
}


#: VALUE aliases: Fluent's own vocabulary -> the repository's canonical value.
#: Measured on a live Fluent 2025R1 session: ``models.viscous.model`` allows ``k-omega`` (standard/sst is a
#: separate switch), while this repository names the variants explicitly. Without this table a valid
#: Fluent value is reported as "未识别的粘性模型: k-omega" - a spelling mismatch, not a physics one.
VALUE_ALIASES: Dict[str, Dict[str, str]] = {
    "fluid.viscosity_model": {
        "k-omega": "k-omega-standard",
        "k-epsilon-std": "k-epsilon-standard",
    },
    # LLM/legacy workflow names are not mesh-method enums. Explicit domain
    # vocabulary only; unknown values still fail closed in the validator.
    "mesh.method": {
        "watertight": "auto",
        "watertight_poly_hexcore": "auto",
        "poly-hexcore": "poly",
        "poly_hexcore": "poly",
        "tetrahedral": "tetra",
        "hexcore": "hexa",
    },
    "mesh.engine": {
        "fluent_meshing": "fluent-meshing",
        "fluent": "fluent-meshing",
        "prime": "ansys-meshing",
        "ansys_meshing": "ansys-meshing",
    },
}


def _apply_value_aliases(out: Dict[str, Any]) -> Dict[str, Any]:
    for path, mapping in VALUE_ALIASES.items():
        section, _, field = path.partition(".")
        sec = out.get(section)
        if not isinstance(sec, dict):
            continue
        value = sec.get(field)
        if isinstance(value, str) and value.strip().lower() in mapping:
            sec = dict(sec)
            sec[field] = mapping[value.strip().lower()]
            out[section] = sec
    return out


def normalize_config(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of ``data`` canonicalised to the single schema.

    Legacy/alternate keys listed in :data:`LEGACY_CONFIG_KEYS` are translated so
    historical YAMLs and the GUI form still load, while every *write* path uses
    one schema only. Canonical keys always win over their legacy alias.
    """
    if not isinstance(data, dict):
        return data
    out = dict(data)
    # Allow the short alias ``backend`` for the canonical top-level solver route.
    if "backend" in out:
        legacy_backend = out.pop("backend")
        if "solver" not in out:
            out["solver"] = legacy_backend
    # top-level: legacy ``boundaries`` -> ``boundary.boundaries`` (merge-safe)
    if "boundaries" in out:
        legacy = out.pop("boundaries")
        boundary = out.get("boundary")
        boundary = dict(boundary) if isinstance(boundary, dict) else {}
        if not boundary.get("boundaries"):
            boundary["boundaries"] = legacy
        out["boundary"] = boundary
    for section, mapping in LEGACY_CONFIG_KEYS.items():
        if section == "top":
            continue
        sec = out.get(section)
        if isinstance(sec, dict):
            sec = dict(sec)
            for legacy, canonical in mapping.items():
                if legacy in sec and canonical not in sec:
                    sec[canonical] = sec.pop(legacy)
            out[section] = sec
    return _apply_value_aliases(out)


def diff_config(old: Any, new: Any, prefix: str = "") -> List[str]:
    """Return human-readable leaf changes from ``old`` to ``new``.

    Used to make an override *visible* (Agent config -> form): a silent
    overwrite is never allowed, so the caller logs these lines.
    """
    out: List[str] = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            path = f"{prefix}.{key}" if prefix else str(key)
            out += diff_config(old.get(key), new.get(key), path)
    elif old != new:
        out.append(f"{prefix}: {old!r} -> {new!r}")
    return out


def diff_patch(before: Any, patch: Any, prefix: str = "") -> List[str]:
    """Leaf changes a *patch* would make to ``before``.

    Unlike :func:`diff_config` (which reports both directions), this only walks
    keys present in ``patch`` - so a partial agent patch shows exactly the
    fields it sets, not every unrelated field as "removed".
    """
    out: List[str] = []
    if isinstance(patch, dict):
        for key in sorted(patch):
            path = f"{prefix}.{key}" if prefix else str(key)
            pv = patch[key]
            bv = before.get(key) if isinstance(before, dict) else None
            if isinstance(pv, dict) and isinstance(bv, dict):
                out += diff_patch(bv, pv, path)
            elif bv != pv:
                out.append(f"{path}: {bv!r} -> {pv!r}")
    return out


#: ANSYS release naming we can detect/parse (blank/None = auto latest).
KNOWN_ANSYS_VERSIONS = [
    "2020R1", "2020R2", "2021R1", "2021R2", "2022R1", "2022R2",
    "2023R1", "2023R2", "2024R1", "2024R2", "2025R1", "2025R2",
    "2026R1", "2026R2",
]


# ---------------------------------------------------------------------------
# Declared value sets for enum-like fields (SINGLE SOURCE).
#
# These used to live in ``validation.py``. They are here now because a constraint is
# an ATTRIBUTE OF ITS FIELD: the field is defined here, so the set of values it
# accepts belongs here too, and ``validation.py`` imports them. Keeping them in the
# validator meant the "what is acceptable" fact lived one module away from "what the
# field is" - and any second copy (a doc, a schema file) would be a second source for
# one fact, the defect this project has treated more than once.
#
# ``frozenset`` on purpose: a mutable set parked in field metadata is one import away
# from being mutated by a caller.
# ---------------------------------------------------------------------------

#: 合法的几何单位（SI 子集 + 常用工程单位）。
VALID_GEOMETRY_UNITS = frozenset({"mm", "m", "cm", "um", "in", "ft"})

#: 合法的网格生成方法。
VALID_MESH_METHODS = frozenset({"auto", "tetra", "hexa", "poly"})

#: 可选的网格划分引擎。
VALID_MESH_ENGINES = frozenset({"auto", "fluent-meshing", "ansys-meshing"})

#: 合法的求解器模型类型（§13：Fluent solver.type 的真实枚举；``density-based``
#: 为配置层别名，接线时映射为 ``density-based-implicit``）。
VALID_SOLVER_MODELS = frozenset({"pressure-based", "density-based",
                                 "density-based-implicit", "density-based-explicit"})

#: 合法的湍流/粘性模型（与 Fluent 常见选项对齐）。
VALID_VISCOSITY_MODELS = frozenset({
    "inviscid",
    "laminar",
    "spalart-allmaras",
    "k-omega-standard",
    "k-omega-sst",
    "k-epsilon-standard",
    "k-epsilon-rng",
    "k-epsilon-realizable",
    "k-epsilon",
    "transition-sst",
    "transition-gamma-retheta",
    "reynolds-stress",
    "scale-adaptive-simulation",
    "detached-eddy-simulation",
    "les-smagorinsky",
})

#: 合法的辐射模型。
VALID_RADIATION_MODELS = frozenset({"none", "p1", "do", "s2s", "rosseland",
                                    "discrete-transfer"})

#: 合法的多相流模型。
VALID_MULTIPHASE_MODELS = frozenset({"none", "vof", "mixture", "eulerian"})

#: 合法的时间设置。
VALID_TIME_SETTINGS = frozenset({"steady", "transient"})

#: 合法求解器路由；默认 fluent。starccm 走内置球体模板专用端到端路径。
VALID_SOLVERS = frozenset({"fluent", "starccm"})
SOLVER_VALUE_ALIASES = {
    "fluent": "fluent", "ansys-fluent": "fluent", "ansys": "fluent",
    "starccm": "starccm", "star-ccm": "starccm", "starccm+": "starccm",
    "star-ccm+": "starccm", "simcenter-star-ccm+": "starccm",
}


def enum_of(path: str):
    """The declared enum for a config field path, read from the field's metadata.

    ONE accessor for the declaration, used by the validator and by the schema
    generator. Two readers of the same metadata would be two chances to read it
    differently.
    """
    import dataclasses as _dc
    import typing as _ty

    head, _, rest = path.partition(".")
    section_cls = _ty.get_type_hints(SimulationConfig).get(head)
    if section_cls is None or not _dc.is_dataclass(section_cls):
        raise KeyError(f"no section for {path!r}")
    for f in _dc.fields(section_cls):
        if f.name == rest:
            enum = f.metadata.get("enum")
            if enum is None:
                raise KeyError(f"{path} declares no enum")
            return enum
    raise KeyError(f"no field for {path!r}")


@dataclass
class GeometryConfig:
    """Geometry input to the project."""

    file: str  # path to a CAD file (.scad, .step, .x_t, ...) or empty for parametric
    units: str = field(default="mm", metadata={"enum": VALID_GEOMETRY_UNITS})
    #: characteristic length supplied by the USER (in geometry units), used by the mesh heuristic.
    #: No bbox guessing: a non-standard pose would make any inferred chord wrong.
    reference_length: Optional[float] = None
    #: "with_farfield" = the CAD already contains the fluid domain; "solid_only" = only the body
    domain_type: str = field(default="with_farfield",
                             metadata={"enum": ["with_farfield", "solid_only"]})
    parametric: Dict[str, Any] = field(default_factory=dict)


@dataclass
class QualityTargetsConfig:
    """Mesh-quality acceptance thresholds. THE SINGLE SOURCE for these numbers.

    The values here WERE module constants in ``mesh_advisor`` (``ORTHO_ACCEPT`` /
    ``SKEW_ACCEPT``) and have been RETIRED from there: a constant kept alongside the
    config would be a second source for one number, and the fallback shape
    ("read the constant when the config is absent") is the same defect as the
    ``scheme_eval`` fallback - two paths, one concept. Defaults equal the values the
    constants held, so landing this changes no behaviour.

    Leaf names come from the VIEW, not from taste: ``canonical.yaml`` declares
    ``mesh.quality_targets.min_orthogonality`` and ``.max_skewness``
    (tier ``now``, ``runtime: null`` - i.e. declared and awaiting exactly this
    address). ``min_orthogonality`` is deliberately NOT ``min_orthogonal_quality``;
    the metric key inside ``_judge`` uses the longer name, the view uses the shorter,
    and the config must match the view.

    Only the ACCEPT band lives here. ``mesh_advisor``'s fail band (0.01 / 0.98) and
    its aspect warning (200) remain constants: Q4 names only the accept thresholds,
    so configurising the others would be scope extension rather than this ruling.
    """

    #: minimum orthogonal quality, 0..1 (higher is better); below this -> refine
    min_orthogonality: float = 0.10
    #: maximum skewness, 0..1 (lower is better); above this -> refine
    max_skewness: float = 0.85


@dataclass
class PhysicsConfig:
    """Physics descriptors the VIEW declares but the runtime does not yet act on.

    Every field here is ADDRESS ONLY. They exist because the view has carried these
    paths since step 1 with ``runtime: null`` and ``tier`` recorded, and
    ``docs/schema_strategy.md:70-73`` rules that the tier-``trigger`` paths enter
    TOGETHER with the rules that consume them - entering them one at a time creates
    half-filled containers, the shape that previously produced a long list of
    hanging items. This is that entry, so the addresses exist before their consumers.

    ``mach`` / ``aoa_deg`` are ``tier: now`` per ``schema_strategy.md:64``: the path
    is declared, the behaviour is not. They are therefore reserved interfaces with a
    release condition (see NON_CONSUMED in scripts/check_config_consumption.py),
    exactly like ``solve.urf`` was between pen 6a and pen 5+6b.
    """

    @dataclass
    class TurbulenceConfig:
        #: near-wall treatment (wall functions vs resolved sublayer)
        near_wall_treatment: str = ""

    @dataclass
    class MaterialConfig:
        #: material name this case's fluid refers to
        name: str = ""

    #: free-text intent from the conversation (传热/散热/气动...), consumed by physics_rules.
    user_intent: str = ""
    reynolds: Optional[float] = None
    compressible: bool = False
    turbulence: "PhysicsConfig.TurbulenceConfig" = field(
        default_factory=lambda: PhysicsConfig.TurbulenceConfig())
    material: "PhysicsConfig.MaterialConfig" = field(
        default_factory=lambda: PhysicsConfig.MaterialConfig())
    #: tier `now`, behaviour undeclared -> RESERVED (see the module docstring above)
    mach: Optional[float] = None
    #: tier `now`, behaviour undeclared -> RESERVED
    aoa_deg: Optional[float] = None


@dataclass
class MeshConfig:
    """Mesher settings.

    ``engine`` selects which ANSYS product performs the meshing:
    ``auto`` | ``fluent-meshing`` | ``ansys-meshing``. ``refinements`` is a
    list of per-region local sizing entries, each shaped like
    ``{"region": "...", "target_size": ..., "growth_rate": ...}``.
    """

    method: str = field(default="auto", metadata={"enum": VALID_MESH_METHODS})
    engine: str = field(default="auto", metadata={"enum": VALID_MESH_ENGINES})
    target_size: Optional[float] = None
    #: sizing level for the mesh advisor's body size (L/{30,50,80}); the single
    #: named source behind recommend_sizing so the GUI and Agent agree.
    level: str = "medium"  # coarse | medium | fine
    #: explicit farfield global MaxSize (geometry units); when unset the advisor
    #: derives it as domain_extent/100.
    domain_size: Optional[float] = None
    #: wall-clock budget (seconds) for a single mesh stage (Prime surface band).
    #: On timeout the chain is aborted fail-closed, never silently hung.
    stage_timeout_sec: int = 600
    growth_rate: float = 1.2
    inflation_layers: int = 0
    refinement: Dict[str, Any] = field(default_factory=dict)
    refinements: List[Dict[str, Any]] = field(default_factory=list)
    # Boundary layer scope: on which named walls + how
    bl_walls: List[str] = field(default_factory=list)
    bl_first_height: Optional[float] = None
    bl_target_y_plus: Optional[float] = None
    bl_growth: float = 1.2
    # body-zone selector for local sizing; the mesh advisor fails loudly if it
    # matches no face zone (see run_mesh_chain / recommend_sizing)
    body_name_expr: str = "*"
    #: quality acceptance thresholds - the SINGLE source, replacing the
    #: mesh_advisor constants of the same values (see QualityTargetsConfig)
    quality_targets: QualityTargetsConfig = field(
        default_factory=QualityTargetsConfig)
    # NOTE (slice 5 batch 1): final_zones / zone_diff_confirmed were TOOL state,
    # not user config -> moved to <out_dir>/<name>.state.json (see
    # cfdautopipe.state). They are gone from the schema; old YAML keys are
    # dropped with a migration warning in from_dict.


@dataclass
class FluidSetup:
    """Fluent physics setup."""

    # pressure-based | density-based | density-based-implicit | density-based-explicit
    model: str = field(default="pressure-based", metadata={"enum": VALID_SOLVER_MODELS})
    viscosity_model: str = field(default="laminar", metadata={"enum": VALID_VISCOSITY_MODELS})
    time: str = field(default="steady", metadata={"enum": VALID_TIME_SETTINGS})
    density: Optional[float] = None
    viscosity: Optional[float] = None
    temperature: float = 298.15
    radiation: bool = False
    radiation_model: str = field(default="none", metadata={"enum": VALID_RADIATION_MODELS})
    energy: bool = False
    multiphase: str = field(default="none", metadata={"enum": VALID_MULTIPHASE_MODELS})
    thermal_conductivity: Optional[float] = None  # W/(m.K), for energy
    specific_heat: Optional[float] = None  # J/(kg.K), for energy
    acoustics_fwh: bool = False  # Ffowcs Williams-Hawkings acoustic model
    fwh_receivers: Optional[str] = None  # path to receiver-points file
    operating_pressure: float = 101325.0  # Pa
    gravity_enabled: bool = False
    gravity: List[float] = field(default_factory=lambda: [0.0, -9.81, 0.0])
    custom: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BoundaryConfig:
    """Named boundary conditions: name -> bc type -> parameters."""

    boundaries: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: explicit declaration that the CASE already carries its own BCs, so an
    #: empty ``boundaries`` map is intentional (not a forgotten config). Off by
    #: default: a case + empty boundaries fails validation (fail-closed).
    use_case_bcs: bool = False
    #: what to do when a configured boundary is absent from the mesh: "fail" (default) or "skip".
    #: "skip" is an explicit user decision and every skipped name is recorded in mesh_warnings.
    missing_boundary_policy: str = "fail"
    #: when policy == "skip", only these names/globs may be skipped (empty = all). e.g. ["*te*"].
    missing_boundary_names: List[str] = field(default_factory=list)


@dataclass
class UrfConfig:
    """Under-relaxation factors, per equation family.

    RESERVED INTERFACE, NOT YET APPLIED. Both fields default to ``None``, and
    ``None`` means "do not override the case's setting" - the same semantics as
    ``SolveConfig.p_v_coupling == ""``. There is deliberately NO apply site yet:
    the relaxation handler's patch is empty, so nothing writes these. The fields
    exist so the runtime contract carries the paths that the unblock condition for
    ``handle_relaxation`` names (see ``schema/v1/kind_handlers.yaml``).

    A default of 0.3/0.7 was considered and REJECTED: a non-None default would
    silently change solver behaviour for every case that never asked for it, which
    is an apply site introduced by a dataclass default rather than by a decision.
    """

    #: pressure under-relaxation factor; None = keep the case's value
    pressure: Optional[float] = None
    #: momentum under-relaxation factor; None = keep the case's value
    momentum: Optional[float] = None


@dataclass
class SolveConfig:
    """Solve controls."""

    max_iterations: int = 200
    transient_time_step: Optional[float] = None
    autosave_every: int = 0  # transient autosave data every N steps; 0 = off
    monitors: List[str] = field(default_factory=list)
    convergence: Dict[str, Any] = field(default_factory=dict)
    parallel: int = 0  # 0 = auto
    # pressure-velocity coupling override (e.g. "SIMPLE" for lower memory);
    # empty = keep the case's setting
    p_v_coupling: str = ""
    # initialize before iterating: auto (only when the case carries no .dat) |
    # hybrid | standard | none. A mesh/new case has no data, so the first
    # iteration would otherwise start from a garbage field.
    initialize: str = "auto"
    restart_file: Optional[str] = None
    #: solve-stage STALL watchdog (seconds): no transcript progress within this
    #: window -> fail-visible timeout. Deliberately INDEPENDENT from
    #: mesh.stage_timeout_sec (a solve step's wall time is a different
    #: magnitude from a mesh operation); the default is calibrated from a live
    #: guard run (see scripts/probe_solve_failure_gate.py).
    stall_timeout_sec: int = 300
    #: under-relaxation factors (RESERVED - see UrfConfig; no apply site yet)
    urf: UrfConfig = field(default_factory=UrfConfig)
    #: Advanced Fluent settings applied verbatim AFTER the main steps, as ``dotted.path -> value``
    #: (e.g. ``{"models.viscous.model": "k-omega"}``). This is the "leaves" channel: the YAML main fields
    #: stay the trunk, and a path that maps to a main field must be written THERE instead (main wins),
    #: otherwise the report and the solver disagree about what ran.
    pyfluent_overrides: Dict[str, Any] = field(default_factory=dict)
    #: Raw TUI commands, one per line, executed AFTER ``iterate`` - the escape hatch for settings this
    #: schema does not model. Each command is logged; the first failure stops the run (no silent partial).
    custom_tui: List[str] = field(default_factory=list)


@dataclass
class ResultsConfig:
    """What to extract after solving (fields, forces/moments, power, contours)."""

    fields: List[str] = field(default_factory=lambda: ["velocity", "pressure"])
    export_formats: List[str] = field(default_factory=lambda: ["csv", "png"])
    # force/moment reporting (surface/zone names)
    forces: List[str] = field(default_factory=list)
    moments: List[str] = field(default_factory=list)
    moment_center: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    # contour (云图) export: {"enabled": bool, "fields": [...], "surfaces": [...]}
    contours: Dict[str, Any] = field(default_factory=dict)
    # NOTE (slice 5 batch 3): surfaces / plots / power / monitor_history were
    # dead display-layer config (never consumed by report or engine) -> removed.
    # reference values for force coefficients CL/CD:
    # {"velocity": m/s, "density": kg/m3, "area": m2, "length": m,
    #  "lift_axis": "y", "drag_axis": "x", "moment_axis": "z"}
    # The axes default to the 2D airfoil convention (lift=y, drag=x) and are
    # config-driven; moment_axis is the report axis for the moment coefficient.
    reference: Dict[str, Any] = field(default_factory=dict)
    # case/data save format: ascii | binary | gz | h5
    save_format: str = "ascii"
    # section-plane surface pressure export:
    # {"enabled": bool, "plane": "xy"|"yz"|"zx", "position": float,
    #  "file": "pressure_xy.csv"}
    pressure_plane: Dict[str, Any] = field(default_factory=dict)
    # wall zone ids for the force UDF (empty = airfoil defaults 8,9,10)
    force_zone_ids: List[int] = field(default_factory=list)
    # live point-probe watch during transient runs (see cfdautopipe.field_watch):
    # {"enabled": bool, "every_n_steps": int, "variables": [...],
    #  "probes": [{"name": str, "x": float, "y": float, "z": float}]}
    # Validated fail-visible in from_dict; disabled/empty when not configured.
    watch: Dict[str, Any] = field(default_factory=dict)
    # default live field slices at run end (see cfdautopipe.field_slices):
    # {"enabled": true, "variables": ["velocity-magnitude", "pressure"],
    #  "max_grid": 96, "center": null, "planes": null}
    # Missing/None means the enabled default policy (2D -> 1 XY plane,
    # 3D -> 3 orthogonal mid-domain planes); enabled: false opts out.
    field_slices: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ReportConfig:
    """Deliverable report settings (see :mod:`cfdautopipe.report`)."""

    #: generate a report automatically when a solve finishes (success or fail)
    auto: bool = True
    #: output format: "docx" (default) | "md" | "both"
    format: str = "docx"
    #: report prose language: "zh" (default, historical behaviour) | "en"
    language: str = "zh"


@dataclass
class SimulationConfig:
    """Top-level run description."""

    name: str
    dimension: str = "3d"  # "2d" | "3d" - geometric/solver dimension
    solver: str = "fluent"  # "fluent" | "starccm" (STAR-CCM+ built-in sphere route)
    # NOTE (slice 5 batch 3): ansys_version was reference-only (never selected
    # the install; solve always used the detected latest) -> removed. Version is
    # determined by the environment.
    mesh_mode: str = "auto"  # "auto" | "manual" - mesh by engine vs user-prepared
    geometry: GeometryConfig = field(default_factory=GeometryConfig)
    mesh: MeshConfig = field(default_factory=MeshConfig)
    fluid: FluidSetup = field(default_factory=FluidSetup)
    #: physics descriptors - ADDRESS ONLY for now (see PhysicsConfig). Entered as a
    #: section so the view's physics.* paths have a runtime address; the tier-trigger
    #: paths are collected here rather than drip-fed, per schema_strategy.md:70-73.
    physics: PhysicsConfig = field(default_factory=PhysicsConfig)
    boundary: BoundaryConfig = field(default_factory=BoundaryConfig)
    solve: SolveConfig = field(default_factory=SolveConfig)
    results: ResultsConfig = field(default_factory=ResultsConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    output_dir: str = "output"
    case_file: Optional[str] = None  # existing .msh/.cas to solve; skips geometry/mesh
    # NOTE (slice 5 batch 2): project_file / headless were Workbench-legacy knobs
    # (the PyFluent path is always headless) -> removed (dead user config).

    @staticmethod
    def _normalize_dimension(value: Any) -> str:
        raw = str(value or "3d").strip().lower()
        if raw in ("2d", "3d"):
            return raw
        if raw in ("2", "two"):
            return "2d"
        if raw in ("3", "three"):
            return "3d"
        return "3d"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SimulationConfig":
        if isinstance(data, dict) and "extends" in data:
            # ``extends`` is a FILE-level directive (relative paths need the
            # declaring file's directory).  Silently dropping it here would
            # run the defaults instead of the requested presets -> fail closed.
            raise ConfigError(
                "top-level key 'extends' 只能在 YAML 文件入口解析"
                "（SimulationConfig.from_file / load_sim / load_preset_sim）；"
                "请先把 extends 合并成 resolved config 再传入 dict")
        if "name" not in data:
            raise ConfigError("top-level key 'name' is required")
        data = normalize_config(data)
        _warn_unknown_keys(data)

        def section(key: str) -> Dict[str, Any]:
            value = data.get(key, {}) or {}
            if not isinstance(value, dict):
                raise ConfigError(f"section '{key}' must be a mapping")
            return value

        geometry_raw = section("geometry")
        if "file" not in geometry_raw:
            geometry_raw = dict(geometry_raw, file="")

        mesh_raw = section("mesh")
        fluid_raw = section("fluid")
        boundary_raw = section("boundary")
        solve_raw = section("solve")
        results_raw = section("results")
        report_raw = section("report")
        try:
            from cfdautopipe.report_i18n import normalize_language

            report_language = normalize_language(report_raw.get("language", "zh"))
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

        # deterministic gate (item P2b): reject placeholder zone names outright
        _reject_placeholder(mesh_raw.get("body_name_expr"), "mesh.body_name_expr")
        for _bname in (boundary_raw.get("boundaries", {}) or {}):
            _reject_placeholder(_bname, "boundary.boundaries")
        for _z in (results_raw.get("forces", []) or []):
            _reject_placeholder(_z, "results.forces")
        try:
            _watch = normalize_watch_config(
                results_raw.get("watch"),
                dimension=cls._normalize_dimension(data.get("dimension", "3d")),
                time_model=str(fluid_raw.get("time", "steady") or "steady"),
            )
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        try:
            _field_slices = normalize_slice_config(
                results_raw.get("field_slices"),
                dimension=cls._normalize_dimension(data.get("dimension", "3d")),
            )
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

        return cls(
            name=str(data["name"]),
            dimension=cls._normalize_dimension(data.get("dimension", "3d")),
            solver=SOLVER_VALUE_ALIASES.get(
                str(data.get("solver", "fluent") or "fluent").strip().lower(),
                str(data.get("solver", "fluent") or "fluent").strip().lower()),
            mesh_mode=str(data.get("mesh_mode", "auto") or "auto").lower(),
            geometry=GeometryConfig(
                file=geometry_raw.get("file", ""),
                units=geometry_raw.get("units", "mm"),
                reference_length=_opt_float(geometry_raw.get("reference_length")),
                domain_type=str(geometry_raw.get("domain_type", "with_farfield") or "with_farfield"),
                parametric=geometry_raw.get("parametric", {}) or {},
            ),
            mesh=MeshConfig(
                method=mesh_raw.get("method", "auto"),
                engine=str(mesh_raw.get("engine", "auto") or "auto").lower(),
                target_size=_opt_float(mesh_raw.get("target_size")),
                level=str(mesh_raw.get("level", "medium") or "medium").lower(),
                domain_size=_opt_float(mesh_raw.get("domain_size")),
                stage_timeout_sec=int(mesh_raw.get("stage_timeout_sec", 600) or 600),
                growth_rate=_opt_float(mesh_raw.get("growth_rate", 1.2)) or 1.2,
                inflation_layers=int(_opt_float(mesh_raw.get("inflation_layers", 0)) or 0),
                refinement=mesh_raw.get("refinement", {}) or {},
                refinements=list(mesh_raw.get("refinements", []) or []),
                bl_walls=list(mesh_raw.get("bl_walls")
                              or (mesh_raw.get("boundary_layer", {}) or {}).get("walls")
                              or []),
                bl_first_height=_opt_float(mesh_raw.get(
                    "bl_first_height",
                    (mesh_raw.get("boundary_layer", {}) or {}).get("first_height"))),
                bl_target_y_plus=_opt_float(mesh_raw.get(
                    "bl_target_y_plus",
                    (mesh_raw.get("boundary_layer", {}) or {}).get("target_y_plus"))),
                bl_growth=float(mesh_raw.get("bl_growth",
                                             (mesh_raw.get("boundary_layer", {}) or {})
                                             .get("growth", 1.2))),
                body_name_expr=str(mesh_raw.get("body_name_expr", "*") or "*"),
                quality_targets=QualityTargetsConfig(
                    min_orthogonality=float(
                        (mesh_raw.get("quality_targets") or {}).get(
                            "min_orthogonality", 0.10)),
                    max_skewness=float(
                        (mesh_raw.get("quality_targets") or {}).get(
                            "max_skewness", 0.85)),
                ),
            ),
            fluid=FluidSetup(
                model=fluid_raw.get("model", "pressure-based"),
                viscosity_model=fluid_raw.get("viscosity_model", "laminar"),
                time=fluid_raw.get("time", "steady"),
                density=_opt_float(fluid_raw.get("density")),
                viscosity=_opt_float(fluid_raw.get("viscosity")),
                temperature=_num(fluid_raw, "temperature", 298.15),
                radiation=bool(fluid_raw.get("radiation", False)),
                radiation_model=str(fluid_raw.get("radiation_model", "none") or "none"),
                energy=bool(fluid_raw.get("energy", False)),
                multiphase=str(fluid_raw.get("multiphase", "none") or "none"),
                thermal_conductivity=fluid_raw.get("thermal_conductivity"),
                specific_heat=fluid_raw.get("specific_heat"),
                acoustics_fwh=bool(fluid_raw.get("acoustics_fwh", False)),
                fwh_receivers=fluid_raw.get("fwh_receivers"),
                operating_pressure=_num(fluid_raw, "operating_pressure", 101325.0),
                gravity_enabled=bool(fluid_raw.get("gravity_enabled", False)),
                gravity=[float(x) for x in fluid_raw.get("gravity", [0.0, -9.81, 0.0])],
                custom=fluid_raw.get("custom", {}) or {},
            ),
            physics=_physics_from(data.get("physics")),
            boundary=BoundaryConfig(
                boundaries=boundary_raw.get("boundaries", {}) or {},
                use_case_bcs=bool(boundary_raw.get("use_case_bcs", False)),
                missing_boundary_policy=str(
                    boundary_raw.get("missing_boundary_policy", "fail") or "fail"),
                missing_boundary_names=[
                    str(x) for x in (boundary_raw.get("missing_boundary_names", []) or [])],
            ),
            solve=SolveConfig(
                max_iterations=int(solve_raw.get("max_iterations", 200)),
                transient_time_step=solve_raw.get("transient_time_step"),
                autosave_every=int(solve_raw.get("autosave_every", 0) or 0),
                monitors=list(solve_raw.get("monitors", []) or []),
                convergence=_normalize_numbers(solve_raw.get("convergence", {}) or {}),
                parallel=int(solve_raw.get("parallel", 0)),
    p_v_coupling=str(solve_raw.get("p_v_coupling", "") or ""),
        initialize=str(solve_raw.get("initialize", "auto") or "auto"),
        restart_file=solve_raw.get("restart_file"),
        stall_timeout_sec=int(solve_raw.get("stall_timeout_sec", 300) or 300),
        urf=_urf_from(solve_raw.get("urf")),
        pyfluent_overrides=dict(solve_raw.get("pyfluent_overrides") or {}),
        custom_tui=[str(c) for c in (solve_raw.get("custom_tui") or [])
                    if str(c).strip()],
            ),
            results=ResultsConfig(
                fields=list(results_raw.get("fields", ["velocity", "pressure"]) or []),
                export_formats=list(
                    results_raw.get("export_formats", ["csv", "png"]) or []
                ),
                forces=list(results_raw.get("forces", []) or []),
                moments=list(results_raw.get("moments", []) or []),
                moment_center=[
                    float(x) for x in results_raw.get("moment_center", [0.0, 0.0, 0.0])
                ],
                contours=results_raw.get("contours", {}) or {},
                reference=_mapping_or_empty(results_raw.get("reference", {})),
                save_format=str(results_raw.get("save_format", "ascii") or "ascii"),
                pressure_plane=results_raw.get("pressure_plane", {}) or {},
                force_zone_ids=[int(x) for x in
                                (results_raw.get("force_zone_ids", []) or [])],
                watch=_watch,
                field_slices=_field_slices,
            ),
            report=ReportConfig(
                auto=bool(report_raw.get("auto", True)),
                format=str(report_raw.get("format", "docx")
                           or "docx"),
                language=report_language,
            ),
            output_dir=data.get("output_dir", "output"),
            case_file=data.get("case_file"),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "SimulationConfig":
        p = Path(path)
        if not p.is_file():
            raise ConfigError(f"simulation file not found: {p}")
        with p.open("r", encoding="utf-8") as fh:
            try:
                data = yaml.safe_load(fh)
            except yaml.YAMLError as exc:
                raise ConfigError(f"invalid YAML in {p}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"top-level YAML must be a mapping: {p}")
        resolution = None
        if "extends" in data:
            from cfdautopipe.presets import resolve_preset_file

            resolution = resolve_preset_file(p)
            data = dict(resolution.config)
        cfg = cls.from_dict(data)
        if resolution is not None:
            # Provenance only (like _source_yaml_path): never serialized into
            # the typed config, carried for run records / audits.
            cfg._preset_resolution = resolution
        # Resolve relative paths against the YAML file location.
        base = p.resolve().parent
        if cfg.geometry.file:
            cfg.geometry.file = str((base / cfg.geometry.file).resolve())
        if cfg.case_file:
            cfg.case_file = str((base / cfg.case_file).resolve())
        if cfg.solve.restart_file:
            # same relative-path base as case_file/output_dir so a resume YAML
            # can point at a sibling run's data file portably
            cfg.solve.restart_file = str((base / cfg.solve.restart_file).resolve())
        cfg.output_dir = str((base / cfg.output_dir).resolve())
        # Provenance only: the verified YAML source lets the result snapshot
        # record its path/hash; it is not part of the typed config schema.
        cfg._source_yaml_path = str(p.resolve())
        return cfg


def _physics_from(raw: Any) -> "PhysicsConfig":
    """Parse the ``physics`` section. An absent block yields all-address defaults.

    Every field is an ADDRESS (see PhysicsConfig): nothing consumes them yet, so this
    parser's only job is to carry what the YAML declares rather than invent values.
    ``turbulence`` / ``material`` are nested so the dotted paths match the view's
    declarations (``physics.turbulence.near_wall_treatment``, ``physics.material.name``).
    """
    if not isinstance(raw, dict):
        return PhysicsConfig()
    turb = raw.get("turbulence") if isinstance(raw.get("turbulence"), dict) else {}
    mat = raw.get("material") if isinstance(raw.get("material"), dict) else {}
    return PhysicsConfig(
        user_intent=str(raw.get("user_intent", "") or ""),
        reynolds=(float(raw["reynolds"])
                  if raw.get("reynolds") is not None else None),
        compressible=bool(raw.get("compressible", False)),
        turbulence=PhysicsConfig.TurbulenceConfig(
            near_wall_treatment=str(turb.get("near_wall_treatment", "") or "")),
        material=PhysicsConfig.MaterialConfig(
            name=str(mat.get("name", "") or "")),
        mach=float(raw["mach"]) if raw.get("mach") is not None else None,
        aoa_deg=(float(raw["aoa_deg"])
                 if raw.get("aoa_deg") is not None else None),
    )


def _urf_from(raw: Any) -> "UrfConfig":
    """Parse the ``solve.urf`` block. Absent block and explicit null keys both
    normalise to ``None`` (= do not override the case), matching the existing
    ``fluid.density`` idiom where a missing key yields ``None``.
    """
    if not isinstance(raw, dict):
        return UrfConfig()
    return UrfConfig(
        pressure=(float(raw["pressure"])
                  if raw.get("pressure") is not None else None),
        momentum=(float(raw["momentum"])
                  if raw.get("momentum") is not None else None),
    )


def _normalize_numbers(value: Any) -> Any:
    """Recursively coerce numeric-looking strings (e.g. YAML '1e-05') to floats."""
    if isinstance(value, dict):
        return {k: _normalize_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_numbers(v) for v in value]
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def load_and_validate(path: str | Path, *,
                      case_file: str | None = None,
                      overrides: Optional[Dict[str, Any]] = None,
                      known_zones: Optional[List[str]] = None,
                      known_reports: Optional[List[str]] = None,
                      known_zone_types: Optional[Dict[str, str]] = None
                      ) -> "SimulationConfig":
    """THE canonical normalization entry: text -> approved config.

    Exactly one place performs all three steps a normalization needs, in order:

      1. parse + build        (``SimulationConfig.from_file`` / ``from_dict``)
      2. relative-path fix    (``from_file`` resolves geometry.file / case_file /
                               output_dir against the YAML's own directory -
                               previously applied ONLY on this path, so the same
                               YAML could yield different configs depending on
                               the entry point)
      3. validation           (``validation.validate_config``)

    Fails closed: a validation ERROR raises :class:`ConfigError` carrying the
    validator's messages, so a config that does not validate cannot reach a
    driver. Warnings are NOT fatal and do not need a caller decision.

    ``known_zones`` / ``known_reports`` / ``known_zone_types`` are forwarded for
    the ONLINE checks (real face names, report definitions, zone types). When
    omitted those checks are VISIBLY skipped by the validator, never silently
    passed.

    Callers that need the full issue list can run ``validate_config`` again on
    the returned config; they will get the same issues, because this function
    does not mutate the config.
    """
    from cfdautopipe.validation import validate_config

    cfg = SimulationConfig.from_file(path)
    resolution = getattr(cfg, "_preset_resolution", None)
    if overrides:
        cfg = SimulationConfig.from_dict({**to_plain_dict(cfg), **overrides})
        if resolution is not None:
            # Runtime overrides change the effective config; the resolution
            # still records the FILE-level base it was derived from.
            cfg._preset_resolution = resolution
    if case_file:
        cfg.case_file = case_file

    result = validate_config(cfg, known_zones=known_zones,
                             known_reports=known_reports,
                             known_zone_types=known_zone_types)
    # NOTE: ValidationResult exposes ok / errors / warnings / infos as
    # @property, NOT methods. Calling them raises only AFTER validation has run,
    # so every load looked like a crash. Found by loading every example YAML
    # through this entry before committing it - a reason to always exercise a
    # new front door against the real corpus first.
    if not result.ok:
        detail = "; ".join(f"[{i.code}] {i.message}" for i in result.errors)
        raise ConfigError(f"config validation failed for {path}: {detail}")
    # Overrides build a fresh typed config; retain the actual loaded YAML path
    # for snapshot provenance (never used to alter behavior).
    try:
        cfg._source_yaml_path = str(Path(path).resolve())
    except Exception:  # noqa: BLE001
        pass
    return cfg


def to_plain_dict(cfg: "SimulationConfig") -> Dict[str, Any]:
    """Plain YAML-shaped dict for a typed config (delegates to the ONE
    serializer used by the rest of the package - never a second copy)."""
    from cfdautopipe.service import to_config_dict

    return to_config_dict(cfg)


def load_sim(path: str | Path) -> SimulationConfig:
    """Back-compat alias of the canonical entry.

    Kept because many call sites import this name; it must NOT be a second
    normalization path (see ``tests/test_single_normalization_entry.py``).
    """
    return load_and_validate(path)


def _mapping_or_empty(value) -> dict:
    """Accept a dict or its string form "{'area': 1.0, ...}" (YAML carries the latter)."""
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


def _opt_float(value):
    """A numeric string like "0.05" becomes 0.05; anything unparseable becomes None (validator reports it)."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _num(raw: Dict[str, Any], key: str, default: float) -> float:
    """Read a number from a raw dict, with the default for None/blank and a named error for junk.

    ``float(raw.get(key, default))`` looks safe but is not: when the KEY EXISTS with value ``None``
    (which is what an emptied form field used to write), ``dict.get`` returns None - not the default -
    and ``float(None)`` raises ``TypeError: float() argument must be a string or a real number``.
    Measured at this very line; the message named no field, so the UI could only say "validation failed".
    """
    value = raw.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{key} 必须是数字（默认 {default}），收到 {value!r}") from exc


#: section name -> dataclass, for the unknown-key check.
_SECTION_CLASSES = {
    "geometry": GeometryConfig,
    "mesh": MeshConfig,
    "fluid": FluidSetup,
    "boundary": BoundaryConfig,
    "solve": SolveConfig,
    "results": ResultsConfig,
    "report": ReportConfig,
}

#: keys REMOVED from the schema (version changes) - reported as "已废弃" so the
#: user knows it was deliberate, vs a plain typo. Derived from the removal
#: commits; kept small (this is a courtesy label, not a maintenance surface).
_REMOVED_KEYS = frozenset({
    "project_file", "headless", "ansys_version",              # top-level
    "mesh.final_zones", "mesh.zone_diff_confirmed",           # -> state.json
    "results.surfaces", "results.plots", "results.power",     # dead display
    "results.monitor_history",
})


def _warn_unknown_keys(data: Dict[str, Any]) -> None:
    """Fail-open (WARNING only) check for unknown / removed config keys.

    Unlike a per-key migration list, this is GENERIC: the dataclass annotations
    are the single source of "known", so any future field removal is covered.
    Two tiers: a key in :data:`_REMOVED_KEYS` -> "已废弃"; anything else -> a
    likely typo. Runs AFTER ``normalize_config`` (translated legacy keys must not
    be reported twice). Only first-level keys are checked; container inner keys
    (boundary zone maps, contours/reference dicts, ...) are user data.
    """
    if not isinstance(data, dict):
        return
    known_top = set(SimulationConfig.__annotations__)   # includes section names
    removed: List[str] = []
    unknown: List[str] = []
    for key in data:
        if key in known_top:
            continue
        (removed if key in _REMOVED_KEYS else unknown).append(str(key))
    for sec, cls in _SECTION_CLASSES.items():
        secd = data.get(sec)
        if isinstance(secd, dict):
            fields = set(getattr(cls, "__annotations__", {}))
            for key in secd:
                if key in fields:
                    continue
                dotted = f"{sec}.{key}"
                (removed if dotted in _REMOVED_KEYS else unknown).append(dotted)
    if removed:
        logger.warning("已废弃配置项（已移除，已忽略）：%s", ", ".join(sorted(removed)))
    if unknown:
        logger.warning("未知配置项（可能拼写错误，已忽略）：%s",
                       ", ".join(sorted(unknown)))
