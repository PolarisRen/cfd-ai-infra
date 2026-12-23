"""Offline STAR-CCM+ 2306 Java macro preview generator (no Java, no solver).

The generator accepts a validated simulation config plus an optional P1 dry-run
plan and renders a *planning skeleton* as a string.  It is deliberately pure:
nothing is written to disk, no Java compiler is invoked, no STAR-CCM+ process
is started, and no API is claimed to be valid.  The emitted Java contains only
validated, escaped literals and explicit ``UnsupportedOperationException``
stubs for every stage that still requires a licensed 2306 environment.

Security model:

* configuration inputs are validated (typed config, plan shape, enums, numeric
  ranges, safe names and control-character rejection) before rendering;
* every interpolated string is escaped for a Java string literal; comment text
  is scrubbed for line breaks/comment terminators;
* unknown reference keys, unsupported boundary types/features and malformed
  plan overrides fail closed with :class:`MacroValidationError`.

This module is part of the P2 *offline* work only.  It does not replace a real
``drivers/starccm.py``; compiling/running the skeleton and confirming the 2306
API/import signatures require a licensed installation and separate approval.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe.config import SimulationConfig
from cfdautopipe.errors import ConfigError
from cfdautopipe.starccm_adapter import (
    BASELINE_VERSION,
    SCHEMA_DRY_RUN,
    SOLVER_NAME,
)
from cfdautopipe.validation import validate_config

SCHEMA_MACRO_PREVIEW = "starccm.macro_preview.v1"
STATUS_PREVIEW = "preview_only"
API_STATUS = "unconfirmed_requires_real_2306_validation"

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_CASE_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$")
_NAME_RE = re.compile(r"^[\w][\w .-]{0,79}$", re.UNICODE)
_LABEL_RE = re.compile(r"^[\w][\w .:/()+\-%]{0,99}$", re.UNICODE)

_SUPPORTED_BOUNDARY_TYPES = frozenset({
    "velocity-inlet",
    "mass-flow-inlet",
    "pressure-outlet",
    "mass-flow-outlet",
    "outflow",
    "wall",
    "symmetry",
    "pressure-far-field",
})
_REFERENCE_FLOAT_KEYS = ("velocity", "density", "area", "length")
_REFERENCE_AXIS_KEYS = ("lift_axis", "drag_axis", "moment_axis")
_REFERENCE_KEYS = frozenset(_REFERENCE_FLOAT_KEYS + _REFERENCE_AXIS_KEYS)
_STAGES = (
    "import_inputs",
    "configure_boundaries",
    "configure_material",
    "configure_reference_values",
    "configure_solver",
    "configure_monitors",
    "configure_output",
)


class MacroValidationError(ValueError):
    """A macro parameter/config/plan failed closed validation."""

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


def _fail(field: str, message: str) -> None:
    raise MacroValidationError(field, message)


def _validate_text(value: Any, field: str, *, max_len: int) -> str:
    if not isinstance(value, str):
        _fail(field, "must be a string")
    if not value.strip():
        _fail(field, "must not be empty")
    if len(value) > max_len:
        _fail(field, f"must be at most {max_len} characters")
    if _CONTROL_RE.search(value):
        _fail(field, "must not contain control characters or line breaks")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        _fail(field, f"must be valid UTF-8 text: {exc}")
    return value


def _validate_path(value: Any, field: str) -> str:
    return _validate_text(value, field, max_len=4096)


def _validate_name(value: Any, field: str) -> str:
    text = _validate_text(value, field, max_len=80)
    if not _NAME_RE.fullmatch(text) or text.endswith(" "):
        _fail(field, "contains unsupported characters for a zone/boundary name")
    return text


def _validate_label(value: Any, field: str, *, max_len: int = 100) -> str:
    text = _validate_text(value, field, max_len=max_len)
    if not _LABEL_RE.fullmatch(text) or text.endswith(" "):
        _fail(field, "contains unsupported characters")
    return text


def _positive_int(value: Any, field: str, *, maximum: int = 1_000_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(field, "must be a positive integer")
    if value <= 0 or value > maximum:
        _fail(field, f"must be between 1 and {maximum}")
    return value


def _finite_double(
    value: Any,
    field: str,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(field, "must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        _fail(field, "must be finite")
    if positive and result <= 0:
        _fail(field, "must be greater than zero")
    if nonnegative and result < 0:
        _fail(field, "must be non-negative")
    return result


def _optional_positive_double(value: Any, field: str) -> Optional[float]:
    if value is None:
        return None
    return _finite_double(value, field, positive=True)


def _json_safe_value(value: Any, field: str, *, depth: int = 0) -> Any:
    """Validate a boundary parameter subtree; reject executable text shapes."""
    if depth > 5:
        _fail(field, "nested boundary parameters are too deep")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if abs(value) > 10**12:
            _fail(field, "integer boundary parameter is out of range")
        return value
    if isinstance(value, float):
        return _finite_double(value, field)
    if isinstance(value, str):
        if len(value) > 1000:
            _fail(field, "string boundary parameter is too long")
        if _CONTROL_RE.search(value):
            _fail(field, "must not contain control characters or line breaks")
        if any(bad in value for bad in ('"', "\\", ";", "`", "$", "{", "}")):
            _fail(field, "contains characters forbidden in boundary parameters")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > 32:
            _fail(field, "boundary parameter list is too long")
        return [
            _json_safe_value(item, f"{field}[{index}]", depth=depth + 1)
            for index, item in enumerate(value)
        ]
    if isinstance(value, Mapping):
        if len(value) > 32:
            _fail(field, "boundary parameter mapping is too large")
        result: Dict[str, Any] = {}
        for raw_key, item in value.items():
            if not isinstance(raw_key, str):
                _fail(field, "boundary parameter keys must be strings")
            key = _validate_label(raw_key, f"{field}.key", max_len=80)
            result[key] = _json_safe_value(item, f"{field}.{key}", depth=depth + 1)
        return result
    _fail(field, "unsupported boundary parameter value type")
    return None  # pragma: no cover


def _java_string(value: str) -> str:
    """Escape every character for a Java string literal."""
    pieces: List[str] = ['"']
    for char in value:
        code = ord(char)
        if char == "\\":
            pieces.append("\\\\")
        elif char == '"':
            pieces.append('\\"')
        elif char == "\n":
            pieces.append("\\n")
        elif char == "\r":
            pieces.append("\\r")
        elif char == "\t":
            pieces.append("\\t")
        elif char == "\b":
            pieces.append("\\b")
        elif char == "\f":
            pieces.append("\\f")
        elif code < 0x20 or code == 0x7F:
            # Octal escapes avoid Java's pre-tokenisation Unicode-escape pass.
            pieces.append(f"\\{code:03o}")
        elif char in ("\u2028", "\u2029"):
            pieces.append(f"\\u{code:04x}")
        else:
            pieces.append(char)
    pieces.append('"')
    return "".join(pieces)


def _comment_text(value: str) -> str:
    """Scrub a value before it can appear in a line comment."""
    text = _CONTROL_RE.sub(" ", str(value))
    return text.replace("*/", "* /")


def _java_double(value: float) -> str:
    text = repr(float(value))
    if "e" not in text and "E" not in text and "." not in text:
        text += ".0"
    return text


def _java_string_array(values: Sequence[str]) -> str:
    return "new String[] {" + ", ".join(_java_string(item) for item in values) + "}"


def _java_double_array(values: Sequence[float]) -> str:
    return "new double[] {" + ", ".join(_java_double(item) for item in values) + "}"


def _validate_plan(plan: Any, *, cfg_name: str) -> Dict[str, Any]:
    if not isinstance(plan, Mapping):
        _fail("plan", "must be the mapping returned by build_dry_run_plan")
    if plan.get("schema") != SCHEMA_DRY_RUN:
        _fail("plan.schema", f"expected {SCHEMA_DRY_RUN!r}")
    if plan.get("status") != "planned_dry_run":
        _fail("plan.status", "expected 'planned_dry_run'")
    if plan.get("solver_version") != BASELINE_VERSION:
        _fail("plan.solver_version", f"expected {BASELINE_VERSION!r}")
    if plan.get("executes_solver") is not False:
        _fail("plan.executes_solver", "must be false; this generator never plans a real run")
    if plan.get("writes_files") is not False:
        _fail("plan.writes_files", "must be false for an offline preview plan")
    if plan.get("name") != cfg_name:
        _fail("plan.name", "does not match the validated configuration name")
    approval = plan.get("approval")
    if not isinstance(approval, Mapping) or approval.get("required") is not True:
        _fail("plan.approval.required", "must be true")
    if approval.get("licenced_installation_required") is not True:
        _fail("plan.approval.licenced_installation_required", "must be true")
    budget = plan.get("budget")
    if not isinstance(budget, Mapping):
        _fail("plan.budget", "must be a mapping")
    if budget.get("planning_only") is not True:
        _fail("plan.budget.planning_only", "must be true")
    output = plan.get("output")
    output_dir = None
    if isinstance(output, Mapping) and output.get("directory") is not None:
        output_dir = _validate_path(output.get("directory"), "plan.output.directory")
    return {
        "max_iterations": _positive_int(
            budget.get("max_iterations"), "plan.budget.max_iterations"
        ),
        "wall_time_s": _finite_double(
            budget.get("wall_time_s"), "plan.budget.wall_time_s", positive=True
        ),
        "max_cores": _positive_int(
            budget.get("max_cores"), "plan.budget.max_cores", maximum=1_000_000
        ),
        "output_dir": output_dir,
    }


def _load_typed_config(cfg: Any) -> SimulationConfig:
    if isinstance(cfg, SimulationConfig):
        typed = copy.deepcopy(cfg)
    elif isinstance(cfg, Mapping):
        try:
            typed = SimulationConfig.from_dict(copy.deepcopy(dict(cfg)))
        except ConfigError as exc:
            raise MacroValidationError("cfg", str(exc)) from exc
    else:
        _fail("cfg", "expected a validated SimulationConfig or mapping")
        raise AssertionError("unreachable")
    try:
        validation = validate_config(typed)
    except Exception as exc:  # noqa: BLE001 - convert validator crash to closed failure
        _fail("cfg", f"configuration validation could not complete: {exc}")
    if not validation.ok:
        detail = "; ".join(
            f"[{issue.code}] {issue.message}" for issue in validation.errors
        )
        _fail("cfg", f"configuration validation failed: {detail}")
    return typed


def _collect_parameters(
    cfg: Any, plan: Any
) -> Tuple[Dict[str, Any], List[str], List[str], Dict[str, Any]]:
    typed = _load_typed_config(cfg)
    name = _validate_text(typed.name, "cfg.name", max_len=80)
    if not _CASE_NAME_RE.fullmatch(name):
        _fail(
            "cfg.name",
            "must start with an ASCII letter/digit/underscore and contain only "
            "ASCII letters, digits, underscore, dot or hyphen for a safe macro filename",
        )
    if ".." in name:
        _fail("cfg.name", "must not contain '..'")

    plan_budget: Optional[Dict[str, Any]] = None
    if plan is not None:
        plan_budget = _validate_plan(plan, cfg_name=name)

    warnings: List[str] = []
    unmapped: List[str] = []
    fluid = typed.fluid
    solve = typed.solve
    results = typed.results

    # Fail closed on features that this minimal steady external-flow skeleton
    # cannot represent faithfully.  They need dedicated P3/real-environment work.
    if fluid.time != "steady":
        _fail("cfg.fluid.time", "the minimal P2 preview supports steady flow only")
    if fluid.multiphase != "none":
        _fail("cfg.fluid.multiphase", "the minimal P2 preview does not support multiphase flow")
    if fluid.radiation:
        _fail("cfg.fluid.radiation", "the minimal P2 preview does not support radiation")
    if fluid.acoustics_fwh:
        _fail("cfg.fluid.acoustics_fwh", "the minimal P2 preview does not support acoustics")
    if fluid.gravity_enabled:
        _fail("cfg.fluid.gravity_enabled", "the minimal P2 preview does not support gravity")
    if fluid.custom:
        _fail("cfg.fluid.custom", "custom fluid overrides require real 2306 API mapping")
    if solve.custom_tui:
        _fail("cfg.solve.custom_tui", "raw Fluent TUI commands are not STAR-CCM+ inputs")
    if solve.pyfluent_overrides:
        _fail("cfg.solve.pyfluent_overrides", "PyFluent overrides are not STAR-CCM+ inputs")
    if solve.restart_file:
        _fail("cfg.solve.restart_file", "restart is not supported by the minimal preview")
    if solve.transient_time_step is not None:
        _fail("cfg.solve.transient_time_step", "transient time stepping is not supported in the minimal preview")
    urf = solve.urf
    if urf.pressure is not None or urf.momentum is not None:
        _fail("cfg.solve.urf", "under-relaxation overrides need verified 2306 mapping")

    case_file: Optional[str] = None
    if typed.case_file not in (None, ""):
        case_file = _validate_path(typed.case_file, "cfg.case_file")
    geometry_file: Optional[str] = None
    if typed.geometry.file not in (None, ""):
        geometry_file = _validate_path(typed.geometry.file, "cfg.geometry.file")
    if case_file is None and geometry_file is None:
        _fail("cfg.case_file", "requires a validated case_file or geometry.file input")
    geometry_units = _validate_label(typed.geometry.units, "cfg.geometry.units", max_len=16)

    fluid_model = _validate_label(fluid.model, "cfg.fluid.model", max_len=64)
    viscosity_model = _validate_label(
        fluid.viscosity_model, "cfg.fluid.viscosity_model", max_len=64
    )
    density = _optional_positive_double(fluid.density, "cfg.fluid.density")
    viscosity = _optional_positive_double(fluid.viscosity, "cfg.fluid.viscosity")
    temperature = _finite_double(
        fluid.temperature, "cfg.fluid.temperature", positive=True
    )
    operating_pressure = _finite_double(
        fluid.operating_pressure, "cfg.fluid.operating_pressure", nonnegative=True
    )
    thermal_conductivity = _optional_positive_double(
        fluid.thermal_conductivity, "cfg.fluid.thermal_conductivity"
    )
    specific_heat = _optional_positive_double(
        fluid.specific_heat, "cfg.fluid.specific_heat"
    )
    if fluid.energy and (thermal_conductivity is None or specific_heat is None):
        warnings.append(
            "fluid.energy is true but thermal_conductivity/specific_heat are unset; "
            "confirm material properties in the real 2306 environment"
        )

    boundary_cfg = typed.boundary
    use_case_bcs = bool(boundary_cfg.use_case_bcs)
    boundaries: List[Dict[str, Any]] = []
    if not boundary_cfg.boundaries and not use_case_bcs:
        _fail("cfg.boundary.boundaries", "at least one boundary definition or use_case_bcs=true is required")
    if use_case_bcs and boundary_cfg.boundaries:
        warnings.append(
            "both use_case_bcs=true and explicit boundaries are set; "
            "confirm which boundary set the real 2306 case should use"
        )
    for raw_name, spec in boundary_cfg.boundaries.items():
        field = f"cfg.boundary.boundaries.{raw_name}"
        boundary_name = _validate_name(raw_name, field)
        if not isinstance(spec, Mapping):
            _fail(field, "boundary definition must be a mapping")
        boundary_type = _validate_label(
            spec.get("type"), f"{field}.type", max_len=64
        ).lower()
        if boundary_type not in _SUPPORTED_BOUNDARY_TYPES:
            _fail(
                f"{field}.type",
                f"unsupported boundary type {boundary_type!r}; supported: "
                + ", ".join(sorted(_SUPPORTED_BOUNDARY_TYPES)),
            )
        params = {
            str(key): _json_safe_value(value, f"{field}.{key}")
            for key, value in spec.items()
            if key != "type"
        }
        params_json = json.dumps(
            params,
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        if len(params_json) > 4096:
            _fail(field, "serialized boundary parameters are too long")
        boundaries.append({
            "name": boundary_name,
            "type": boundary_type,
            "params": params,
            "params_json": params_json,
        })

    reference: Dict[str, Any] = {}
    raw_reference = results.reference if isinstance(results.reference, Mapping) else {}
    unknown_reference = sorted(set(raw_reference) - _REFERENCE_KEYS)
    if unknown_reference:
        _fail(
            "cfg.results.reference",
            "unknown reference key(s): " + ", ".join(map(str, unknown_reference)),
        )
    for key in _REFERENCE_FLOAT_KEYS:
        if key in raw_reference and raw_reference[key] is not None:
            reference[key] = _finite_double(
                raw_reference[key], f"cfg.results.reference.{key}", positive=True
            )
    for key in _REFERENCE_AXIS_KEYS:
        if key in raw_reference and raw_reference[key] is not None:
            axis = str(raw_reference[key]).strip().lower()
            if axis not in ("x", "y", "z"):
                _fail(f"cfg.results.reference.{key}", "must be one of x, y, z")
            reference[key] = axis
    missing_reference = [key for key in _REFERENCE_FLOAT_KEYS if key not in reference]
    if missing_reference:
        warnings.append(
            "reference values missing in config: " + ", ".join(missing_reference)
            + "; not invented by the generator"
        )

    convergence = solve.convergence if isinstance(solve.convergence, Mapping) else {}
    unknown_convergence = sorted(set(convergence) - {"residuals"})
    if unknown_convergence:
        _fail(
            "cfg.solve.convergence",
            "unsupported convergence key(s): "
            + ", ".join(map(str, unknown_convergence)),
        )
    residual_tolerance: Optional[float] = None
    if convergence.get("residuals") is not None:
        residual_tolerance = _finite_double(
            convergence.get("residuals"),
            "cfg.solve.convergence.residuals",
            positive=True,
        )

    max_iterations = (
        plan_budget["max_iterations"] if plan_budget is not None
        else _positive_int(solve.max_iterations, "cfg.solve.max_iterations")
    )
    wall_time_s = plan_budget["wall_time_s"] if plan_budget is not None else None
    if plan_budget is not None:
        max_cores: Optional[int] = plan_budget["max_cores"]
    elif solve.parallel and solve.parallel > 0:
        max_cores = _positive_int(
            solve.parallel, "cfg.solve.parallel", maximum=1_000_000
        )
    else:
        max_cores = None
    output_dir = (
        plan_budget["output_dir"] if plan_budget is not None and plan_budget["output_dir"]
        else _validate_path(typed.output_dir, "cfg.output_dir")
    )

    monitor_names: List[str] = ["residuals"]
    for index, monitor in enumerate(solve.monitors or []):
        name_text = _validate_label(monitor, f"cfg.solve.monitors[{index}]")
        if name_text not in monitor_names:
            monitor_names.append(name_text)
    force_surfaces = [
        _validate_name(surface, f"cfg.results.forces[{index}]")
        for index, surface in enumerate(results.forces or [])
    ]
    moment_surfaces = [
        _validate_name(surface, f"cfg.results.moments[{index}]")
        for index, surface in enumerate(results.moments or [])
    ]
    raw_center = results.moment_center
    if not isinstance(raw_center, (list, tuple)) or len(raw_center) != 3:
        _fail("cfg.results.moment_center", "must be a three-component vector")
    moment_center = [
        _finite_double(value, f"cfg.results.moment_center[{index}]")
        for index, value in enumerate(raw_center)
    ]
    output_fields = [
        _validate_label(field, f"cfg.results.fields[{index}]")
        for index, field in enumerate(results.fields or [])
    ]
    export_formats = [
        _validate_label(fmt, f"cfg.results.export_formats[{index}]")
        for index, fmt in enumerate(results.export_formats or [])
    ]

    if solve.p_v_coupling:
        _validate_label(solve.p_v_coupling, "cfg.solve.p_v_coupling", max_len=64)
        unmapped.append(
            f"solve.p_v_coupling={solve.p_v_coupling!r} is a Fluent-oriented hint; "
            "map to the verified STAR-CCM+ 2306 solver settings explicitly"
        )
    if results.save_format:
        _validate_label(results.save_format, "cfg.results.save_format", max_len=32)
        unmapped.append(
            f"results.save_format={results.save_format!r} needs a verified "
            "STAR-CCM+ output mapping"
        )
    if results.watch:
        unmapped.append("results.watch is not emitted by this minimal macro skeleton")
    if results.pressure_plane:
        unmapped.append("results.pressure_plane is not emitted by this minimal macro skeleton")
    if typed.mesh is not None:
        unmapped.append(
            "mesh.* settings are inputs for a verified meshing/import stage; "
            "this skeleton only carries the geometry input path"
        )

    solve_parameters: Dict[str, Any] = {
        "max_iterations": max_iterations,
        "wall_time_s": wall_time_s,
        "max_cores": max_cores,
        "residual_tolerance": residual_tolerance,
        "p_v_coupling_hint": solve.p_v_coupling or None,
    }
    parameters: Dict[str, Any] = {
        "name": name,
        "case_file": case_file,
        "geometry_file": geometry_file,
        "geometry_units": geometry_units,
        "output_dir": output_dir,
        "fluid": {
            "model": fluid_model,
            "viscosity_model": viscosity_model,
            "time": "steady",
            "density": density,
            "viscosity": viscosity,
            "temperature": temperature,
            "energy": bool(fluid.energy),
            "operating_pressure": operating_pressure,
            "thermal_conductivity": thermal_conductivity,
            "specific_heat": specific_heat,
        },
        "use_case_bcs": use_case_bcs,
        "boundaries": boundaries,
        "reference": reference,
        "solve": solve_parameters,
        "monitors": monitor_names,
        "results": {
            "force_surfaces": force_surfaces,
            "moment_surfaces": moment_surfaces,
            "moment_center": moment_center,
            "fields": output_fields,
            "export_formats": export_formats,
        },
    }
    return parameters, warnings, unmapped, {
        "plan_used": plan is not None,
    }


def _class_name(case_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", case_name)
    return f"CfdAutoPipe_{safe}_StarCCM2306Macro"


def _render_java(parameters: Mapping[str, Any], class_name: str) -> str:
    fluid = parameters["fluid"]
    solve = parameters["solve"]
    results = parameters["results"]
    reference = parameters["reference"]
    boundaries = parameters["boundaries"]
    lines: List[str] = []
    add = lines.append

    add("/*")
    add(" * CFDAutoPipe STAR-CCM+ 2306 Java macro SKELETON (offline preview).")
    add(" * NOT VALIDATED: imports, base class, API names and runtime behaviour")
    add(" * have NOT been compiled or executed against STAR-CCM+ 2306.")
    add(" * NOT DIRECTLY RUNNABLE: execute() deliberately throws before any")
    add(" * solver action; every stage below is an explicit API placeholder.")
    add(" * Replace placeholders only from a macro recorded/verified in a")
    add(" * licensed STAR-CCM+ 2306 environment with explicit approval.")
    add(f" * case: {_comment_text(parameters['name'])}")
    add(f" * template schema: {SCHEMA_MACRO_PREVIEW}")
    add(" */")
    add("// API-UNCONFIRMED: import names and class signatures below are planning placeholders.")
    add("import java.io.File;")
    add("import star.common.Simulation;")
    add("import star.common.StarMacro;")
    add("")
    add(f"public final class {class_name} extends StarMacro {{")
    add("")
    add('    private static final String TEMPLATE_STATUS = "offline_preview_not_validated";')
    add(f'    private static final String SOLVER_BASELINE_VERSION = "{BASELINE_VERSION}";')
    add(f"    private static final String CASE_NAME = {_java_string(parameters['name'])};")
    add(f"    private static final String CASE_FILE = "
        f"{_java_string(parameters['case_file'] or '')};")
    add(f"    private static final String GEOMETRY_FILE = "
        f"{_java_string(parameters['geometry_file'] or '')};")
    add(f"    private static final String GEOMETRY_UNITS = "
        f"{_java_string(parameters['geometry_units'])};")
    add(f"    private static final String OUTPUT_DIR = "
        f"{_java_string(parameters['output_dir'])};")
    add("")
    add("    // ---- Validated material/physics inputs (names are config literals; API mapping unconfirmed) ----")
    add(f"    private static final String FLUID_MODEL = {_java_string(fluid['model'])};")
    add(f"    private static final String VISCOSITY_MODEL = "
        f"{_java_string(fluid['viscosity_model'])};")
    add(f"    private static final String FLUID_TIME = {_java_string(fluid['time'])};")
    add(f"    private static final boolean ENERGY_ENABLED = "
        f"{'true' if fluid['energy'] else 'false'};")
    add(f"    private static final double MATERIAL_TEMPERATURE_K = "
        f"{_java_double(fluid['temperature'])};")
    add(f"    private static final double OPERATING_PRESSURE_PA = "
        f"{_java_double(fluid['operating_pressure'])};")
    if fluid["density"] is not None:
        add(f"    private static final double MATERIAL_DENSITY_KG_M3 = "
            f"{_java_double(fluid['density'])};")
    else:
        add("    // MATERIAL_DENSITY_KG_M3: unset in validated config; do not invent a value.")
    if fluid["viscosity"] is not None:
        add(f"    private static final double MATERIAL_VISCOSITY_PA_S = "
            f"{_java_double(fluid['viscosity'])};")
    else:
        add("    // MATERIAL_VISCOSITY_PA_S: unset in validated config; do not invent a value.")
    if fluid["thermal_conductivity"] is not None:
        add(f"    private static final double MATERIAL_THERMAL_CONDUCTIVITY_W_M_K = "
            f"{_java_double(fluid['thermal_conductivity'])};")
    if fluid["specific_heat"] is not None:
        add(f"    private static final double MATERIAL_SPECIFIC_HEAT_J_KG_K = "
            f"{_java_double(fluid['specific_heat'])};")
    add("")
    add("    // ---- Validated boundary inputs (JSON strings are data, not executable Java) ----")
    add(f"    private static final boolean USE_CASE_BCS = "
        f"{'true' if parameters['use_case_bcs'] else 'false'};")
    add(f"    private static final String[] BOUNDARY_NAMES = "
        f"{_java_string_array([item['name'] for item in boundaries])};")
    add(f"    private static final String[] BOUNDARY_TYPES = "
        f"{_java_string_array([item['type'] for item in boundaries])};")
    add(f"    private static final String[] BOUNDARY_PARAMS_JSON = "
        f"{_java_string_array([item['params_json'] for item in boundaries])};")
    add("")
    add("    // ---- Reference values (only user-validated entries are emitted) ----")
    if "velocity" in reference:
        add(f"    private static final double REFERENCE_VELOCITY_M_S = "
            f"{_java_double(reference['velocity'])};")
    else:
        add("    // REFERENCE_VELOCITY_M_S: unset; confirm before coefficient extraction.")
    if "density" in reference:
        add(f"    private static final double REFERENCE_DENSITY_KG_M3 = "
            f"{_java_double(reference['density'])};")
    else:
        add("    // REFERENCE_DENSITY_KG_M3: unset; confirm before coefficient extraction.")
    if "area" in reference:
        add(f"    private static final double REFERENCE_AREA_M2 = "
            f"{_java_double(reference['area'])};")
    else:
        add("    // REFERENCE_AREA_M2: unset; confirm before coefficient extraction.")
    if "length" in reference:
        add(f"    private static final double REFERENCE_LENGTH_M = "
            f"{_java_double(reference['length'])};")
    else:
        add("    // REFERENCE_LENGTH_M: unset; confirm before coefficient extraction.")
    for axis_key, const_name in (
        ("lift_axis", "REFERENCE_LIFT_AXIS"),
        ("drag_axis", "REFERENCE_DRAG_AXIS"),
        ("moment_axis", "REFERENCE_MOMENT_AXIS"),
    ):
        if axis_key in reference:
            add(f"    private static final String {const_name} = "
                f"{_java_string(reference[axis_key])};")
        else:
            add(f"    // {const_name}: unset; coordinate/sign convention must be confirmed.")
    add("")
    add("    // ---- Solve controls and budgets from validated config/dry-run plan ----")
    add(f"    private static final int MAX_ITERATIONS = {solve['max_iterations']};")
    if solve["wall_time_s"] is not None:
        add(f"    private static final double WALL_TIME_S = "
            f"{_java_double(solve['wall_time_s'])};")
    else:
        add("    // WALL_TIME_S: not supplied by a dry-run plan; set explicitly before real use.")
    if solve["max_cores"] is not None:
        add(f"    private static final int MAX_CORES = {solve['max_cores']};")
    else:
        add("    // MAX_CORES: unset in config/plan; confirm before real use.")
    if solve["residual_tolerance"] is not None:
        add(f"    private static final double RESIDUAL_TOLERANCE = "
            f"{_java_double(solve['residual_tolerance'])};")
    else:
        add("    // RESIDUAL_TOLERANCE: unset in validated config.")
    if solve["p_v_coupling_hint"] is not None:
        add("    // Fluent-oriented p_v_coupling hint (not a verified STAR-CCM+ setting): "
            + _comment_text(solve["p_v_coupling_hint"]))
    add("")
    add("    // ---- Monitors and post-processing/output requests ----")
    add(f"    private static final String[] MONITOR_NAMES = "
        f"{_java_string_array(parameters['monitors'])};")
    add(f"    private static final String[] FORCE_SURFACES = "
        f"{_java_string_array(results['force_surfaces'])};")
    add(f"    private static final String[] MOMENT_SURFACES = "
        f"{_java_string_array(results['moment_surfaces'])};")
    add(f"    private static final double[] MOMENT_CENTER = "
        f"{_java_double_array(results['moment_center'])};")
    add(f"    private static final String[] OUTPUT_FIELDS = "
        f"{_java_string_array(results['fields'])};")
    add(f"    private static final String[] EXPORT_FORMATS = "
        f"{_java_string_array(results['export_formats'])};")
    add('    private static final String RESULTS_JSON_FILENAME = "results.json";')
    add('    private static final String PROVENANCE_JSON_FILENAME = "provenance.json";')
    add("")
    add("    @Override")
    add("    public void execute() {")
    add("        // Deliberately fail closed: this preview is not a real execution macro.")
    add("        throw new UnsupportedOperationException(")
    add('            "CFDAutoPipe P2 offline macro skeleton: STAR-CCM+ 2306 Java API '
        'unconfirmed; refusing real execution.");')
    add("    }")
    add("")

    stages = [
        (
            "importInputs",
            "UNCONFIRMED_API_IMPORT_INPUTS",
            [
                "// TODO(2306): import CASE_FILE (.sim or supported case) and/or GEOMETRY_FILE.",
                "// TODO(2306): replace this stub using a macro recorded in the licensed 2306 GUI.",
            ],
        ),
        (
            "configureBoundaries",
            "UNCONFIRMED_API_CONFIGURE_BOUNDARIES",
            [
                "// TODO(2306): apply BOUNDARY_NAMES/TYPES/PARAMS_JSON through verified API objects.",
                "// TODO(2306): USE_CASE_BCS, zone mapping and unit conventions must be confirmed.",
            ],
        ),
        (
            "configureMaterial",
            "UNCONFIRMED_API_CONFIGURE_MATERIAL",
            [
                "// TODO(2306): map FLUID_MODEL/VISCOSITY_MODEL and MATERIAL_* constants to",
                "// verified continua/material API calls; do not guess model names.",
            ],
        ),
        (
            "configureReferenceValues",
            "UNCONFIRMED_API_REFERENCE_VALUES",
            [
                "// TODO(2306): map REFERENCE_* values and axis/sign conventions to force reports.",
            ],
        ),
        (
            "configureSolver",
            "UNCONFIRMED_API_SOLVE_CONTROLS",
            [
                "// TODO(2306): map MAX_ITERATIONS/WALL_TIME_S/MAX_CORES/tolerance to",
                "// verified stopping criteria and solver controls.",
            ],
        ),
        (
            "configureMonitors",
            "UNCONFIRMED_API_MONITORS",
            [
                "// TODO(2306): create residual/monitor and force/moment reports for",
                "// MONITOR_NAMES/FORCE_SURFACES/MOMENT_SURFACES/MOMENT_CENTER.",
            ],
        ),
        (
            "writeOutputs",
            "UNCONFIRMED_API_WRITE_OUTPUTS",
            [
                "// TODO(2306): write the solved case/summary into OUTPUT_DIR using verified",
                "// API/file handling; RESULTS_JSON_FILENAME/PROVENANCE_JSON_FILENAME are",
                "// planning names until a real driver and parser contract exist.",
            ],
        ),
    ]
    for method_name, marker, comments in stages:
        add("    // API-UNCONFIRMED placeholder stage: replace only after licensed 2306 validation.")
        add(f"    private void {method_name}(Simulation simulation) {{")
        for comment in comments:
            add("        " + comment)
        add("        throw new UnsupportedOperationException("
            + _java_string(marker) + ");")
        add("    }")
        add("")
    add("    // No stage is called from execute(); this file must not be treated as runnable.")
    add("    // Real execution still requires a licensed 2306 install, verified API calls,")
    add("    // explicit approval, and the not-yet-implemented drivers/starccm.py.")
    add("}")
    add("")
    return "\n".join(lines)


def _build_preview(
    cfg: Any, *, plan: Any = None
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    parameters, warnings, unmapped, info = _collect_parameters(cfg, plan)
    class_name = _class_name(parameters["name"])
    content = _render_java(parameters, class_name)
    encoded = content.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    filename = class_name + ".java"
    result: Dict[str, Any] = {
        "schema": SCHEMA_MACRO_PREVIEW,
        "status": STATUS_PREVIEW,
        "solver": SOLVER_NAME,
        "solver_version": BASELINE_VERSION,
        "adapter_stage": "P2_offline_macro_preview",
        "dry_run": True,
        "writes_files": False,
        "executes_solver": False,
        "java_compiled": False,
        "api_calls_validated": False,
        "directly_runnable": False,
        "simulated": False,
        "api_status": API_STATUS,
        "approval_required_for_real_run": True,
        "licenced_2306_required": True,
        "plan_used": bool(info["plan_used"]),
        "class_name": class_name,
        "macro": {
            "language": "java",
            "suggested_filename": filename,
            "content": content,
            "preview_lines": content.splitlines(),
            "line_count": len(content.splitlines()),
            "bytes": len(encoded),
            "sha256": digest,
        },
        "parameters": parameters,
        "unconfirmed_stages": list(_STAGES),
        "placeholders": [
            "UNCONFIRMED_API_IMPORT_INPUTS",
            "UNCONFIRMED_API_CONFIGURE_BOUNDARIES",
            "UNCONFIRMED_API_CONFIGURE_MATERIAL",
            "UNCONFIRMED_API_REFERENCE_VALUES",
            "UNCONFIRMED_API_SOLVE_CONTROLS",
            "UNCONFIRMED_API_MONITORS",
            "UNCONFIRMED_API_WRITE_OUTPUTS",
        ],
        "warnings": warnings,
        "unmapped_settings": unmapped,
        "api_notes": [
            "Java imports/base class/method signatures were not compiled or tested against STAR-CCM+ 2306.",
            "Physics/model/report names are validated config literals, not verified STAR-CCM+ API objects.",
            "execute() intentionally throws; no stage is invoked; the preview is not directly runnable.",
            "Real execution requires a licensed 2306 installation, real Java compile/API contract tests and explicit approval.",
            "STAR-CCM+ remains unsupported for real execution in P2 offline work; fake results stay explicit opt-in only.",
        ],
        "notes": [
            "Pure string preview: nothing was written, compiled, launched or licensed-checked.",
            "Generated literals are escaped before insertion; unsupported/invalid parameters fail closed.",
        ],
    }
    return result, parameters


def generate_java_macro(cfg: Any, *, plan: Any = None) -> str:
    """Return only the Java preview source; no files are written."""
    result, _ = _build_preview(cfg, plan=plan)
    return result["macro"]["content"]


def build_macro_preview(cfg: Any, *, plan: Any = None) -> Dict[str, Any]:
    """Return structured preview metadata and source without writing anything."""
    result, _ = _build_preview(cfg, plan=plan)
    return result


def preview_starccm_macro(cfg: Any, *, plan: Any = None) -> Dict[str, Any]:
    """Explicit dry-run preview alias for :func:`build_macro_preview`."""
    return build_macro_preview(cfg, plan=plan)


__all__ = [
    "API_STATUS",
    "BASELINE_VERSION",
    "MacroValidationError",
    "SCHEMA_MACRO_PREVIEW",
    "STATUS_PREVIEW",
    "build_macro_preview",
    "generate_java_macro",
    "preview_starccm_macro",
]
