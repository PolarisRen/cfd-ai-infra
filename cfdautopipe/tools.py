"""Fluent-facing tool functions used by planners, services and the WebUI.

Every callable returns the uniform mapping defined by :class:`ToolReport`
(``ok`` / ``status`` / ``data`` / ``error`` / ``next_hint``).  The functions in
this module only wrap configuration, execution and verification primitives;
they never launch Fluent on their own unless a tool explicitly documents it."""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from cfdautopipe.config import SimulationConfig
from cfdautopipe.errors import CfdPipeError, ToolError

logger = logging.getLogger(__name__)

_PAUSE_POLL_SECONDS = 0.5


@dataclass
class ToolReport:
    """Canonical tool result envelope (``status`` follows errors.STATUSES)."""

    ok: bool
    status: str = "ok"
    data: Any = None
    error: str = ""
    next_hint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _ok(data: Any = None, next_hint: str = "") -> Dict[str, Any]:
    return ToolReport(ok=True, status="ok", data=data,
                      next_hint=next_hint).to_dict()


def _err(exc: Any, *, status: Optional[str] = None,
         next_hint: str = "") -> Dict[str, Any]:
    """Convert an exception/message into the failure envelope.

    A :class:`CfdPipeError` keeps its status and hint unless explicitly
    overridden by the caller's arguments."""
    outcome_hint = next_hint
    outcome_message = str(exc)
    outcome_status = status or "error"
    if isinstance(exc, CfdPipeError):
        outcome_status = status or exc.status
        outcome_hint = next_hint or exc.hint
        outcome_message = exc.message
    envelope = ToolReport(ok=False, status=outcome_status, data=None,
                          error=outcome_message, next_hint=outcome_hint)
    return envelope.to_dict()


def run_tool(fn: Callable[..., Dict[str, Any]],
             **kwargs: Any) -> Dict[str, Any]:
    """Invoke a tool and turn escaping exceptions into failure envelopes."""
    try:  # noqa: BLE001
        return fn(**kwargs)
    except CfdPipeError as pipe_error:
        return _err(pipe_error, status=pipe_error.status)
    except Exception as unexpected:  # noqa: BLE001
        return _err(unexpected, status="error")


# Environment and session helpers


def detect_env() -> Dict[str, Any]:
    """Report detected ANSYS installations without starting any process."""
    from cfdautopipe.envprobe import detect_installs

    try:  # noqa: BLE001
        inventory = []
        for install in detect_installs():
            launcher = install.fluent_gui_exe or install.fluent_launcher_exe
            inventory.append({"version": install.version, "root": install.root,
                              "fluent": launcher})
        return _ok(inventory)
    except Exception as install_error:  # noqa: BLE001
        return _err(install_error)


def read_case(sess: Any, case: str, scale: Optional[float] = None) -> Dict[str, Any]:
    """Load a case archive or a bare mesh, optionally scaling CAD-unit meshes."""
    try:  # noqa: BLE001
        lowered = str(case).lower()
        mesh_suffixes = (".msh", ".msh.h5")
        if not lowered.endswith(mesh_suffixes):
            sess.tui.file.read_case(r'"%s"' % case)
            return _ok(case)
        sess.settings.file.read_mesh(file_name=str(case))
        bare_prime_mesh = lowered.endswith(".msh")
        if bare_prime_mesh and scale and float(scale) != 1.0:
            factor = float(scale)
            sess.tui.mesh.scale(factor, factor, factor)
        return _ok(case)
    except Exception as read_error:  # noqa: BLE001
        return _err(read_error)


def read_data(sess: Any, path: str) -> Dict[str, Any]:
    """Resume solver data through Fluent's version-stable file TUI."""
    try:  # noqa: BLE001
        if not str(path).strip():
            return _err("empty data path")
        sess.tui.file.read_data(r'"%s"' % path)
        return _ok(path)
    except Exception as data_error:  # noqa: BLE001
        return _err(data_error)


def list_zones(sess: Any) -> Dict[str, Any]:
    """Return sorted boundary-zone names (including family names if exposed)."""
    discovered: set[str] = set()
    try:  # noqa: BLE001
        boundary_root = sess.setup.boundary_conditions
        for family in list(boundary_root()):
            discovered.add(str(family))
            try:  # noqa: BLE001
                for zone_name in list(getattr(boundary_root, family)()):
                    discovered.add(str(zone_name))
            except Exception as family_error:  # noqa: BLE001
                logger.debug("zone family %s unreadable: %s", family, family_error)
        return _ok(sorted(discovered))
    except Exception as zone_error:  # noqa: BLE001
        return _err(zone_error)


def set_material_ideal_gas(sess: Any, material: str = "air") -> Dict[str, Any]:
    """Switch the named fluid material's density option to ideal gas."""
    try:  # noqa: BLE001
        fluid_material = sess.setup.materials.fluid[material]
        fluid_material.density.option = "ideal-gas"
        return _ok(material)
    except Exception as material_error:  # noqa: BLE001
        return _err(material_error)


def _first_fluid_material(sess: Any, fallback: str = "air") -> str:
    """Return the first fluid material name, or ``fallback`` if unreadable."""
    try:  # noqa: BLE001
        material_names = [str(item) for item in
                          list(sess.setup.materials.fluid())]
    except Exception as listing_error:  # noqa: BLE001
        logger.debug("fluid material listing unavailable: %s", listing_error)
        return fallback
    return material_names[0] if material_names else fallback


def set_material(sess: Any, material: str = "", density: Any = None,
                 viscosity: Any = None, thermal_conductivity: Any = None,
                 specific_heat: Any = None,
                 compressible: bool = False) -> Dict[str, Any]:
    """Apply configured fluid properties to a case's material.

    Compressible cases always use ideal-gas density and report a warning when a
    constant density was also configured.  Incompressible cases use a constant
    density only when one is supplied; without density the legacy ideal-gas
    default remains.  Other supplied properties are written as constants."""
    try:  # noqa: BLE001
        chosen_name = material or _first_fluid_material(sess)
        target = sess.setup.materials.fluid[chosen_name]
        applied: Dict[str, Any] = {}
        warnings: List[str] = []
        use_constant_density = density is not None and not compressible
        if compressible or density is None:
            target.density.option = "ideal-gas"
            applied["density"] = "ideal-gas"
            if compressible and density is not None:
                warnings.append(
                    "可压缩算例（远场/密度基）忽略常量密度 "
                    f"{density}，材料按理想气体；如需常密度请改用不可压设置")
        if use_constant_density:
            density_value = float(density)
            target.density.option = "constant"
            target.density.value = density_value
            applied["density"] = density_value
        optional_channels = (
            ("viscosity", target.viscosity, viscosity),
            ("thermal_conductivity", target.thermal_conductivity,
             thermal_conductivity),
            ("specific_heat", target.specific_heat, specific_heat))
        for channel_name, channel_node, supplied in optional_channels:
            if supplied is not None:
                channel_value = float(supplied)
                channel_node.option = "constant"
                channel_node.value = channel_value
                applied[channel_name] = channel_value
        summary = {"material": chosen_name, "applied": applied,
                   "warnings": warnings}
        return _ok(summary)
    except Exception as material_set_error:  # noqa: BLE001
        return _err(material_set_error)


def set_operating_conditions(sess: Any, pressure: float,
                             gravity_enabled: bool = False,
                             gravity: Optional[List[float]] = None) -> Dict[str, Any]:
    """Set operating pressure and optionally gravity components."""
    try:  # noqa: BLE001
        operating = sess.setup.general.operating_conditions
        operating.operating_pressure = float(pressure)
        if gravity_enabled:
            operating.gravity.enable = True
            axes = ("x", "y", "z")
            vector = gravity or [0.0, -9.81, 0.0]
            for axis_name, axis_value in zip(axes, vector):
                try:  # noqa: BLE001
                    setattr(operating.gravity, axis_name, float(axis_value))
                except Exception as axis_error:  # noqa: BLE001
                    logger.debug("gravity component %s skipped: %s",
                                 axis_name, axis_error)
        return _ok(pressure)
    except Exception as operating_error:  # noqa: BLE001
        return _err(operating_error)


def set_energy(sess: Any, enabled: bool = True) -> Dict[str, Any]:
    """Enable or disable the energy equation in the live case."""
    try:  # noqa: BLE001
        energy_model = sess.setup.models.energy
        energy_model.enabled = bool(enabled)
        return _ok(bool(enabled))
    except Exception as energy_error:  # noqa: BLE001
        return _err(energy_error)


def set_solver_time(sess: Any, time: str) -> Dict[str, Any]:
    """Set the solver time mode using the shared fluent_tui enum mapping."""
    from cfdautopipe import fluent_tui

    try:  # noqa: BLE001
        enum_value = fluent_tui.solver_time_value(time)
        solver_settings = sess.setup.general.solver
        solver_settings.time = enum_value
        return _ok(enum_value)
    except Exception as time_error:  # noqa: BLE001
        return _err(time_error)


def initialize(sess: Any, method: str = "hybrid") -> Dict[str, Any]:
    """Initialize the flow using hybrid or standard Fluent TUI commands."""
    try:  # noqa: BLE001
        initializer = sess.tui.solve.initialize
        if str(method).lower() == "standard":
            initializer.initialize_flow()
            return _ok("standard")
        initializer.hyb_initialization()
        return _ok("hybrid")
    except Exception as initialize_error:  # noqa: BLE001
        return _err(initialize_error)


def verified_set(apply_fn: Callable[[], None], read_fn: Optional[Callable],
                 expected: Any, label: str) -> tuple:
    """Apply a change, read it back and classify the result as ``(ok, got, error)``.

    Apply exceptions and readable mismatches fail closed.  A missing or
    unreadable read-back is best effort: the call reports success with no
    observed value rather than inventing a failure."""
    try:  # noqa: BLE001
        apply_fn()
    except Exception as apply_error:  # noqa: BLE001
        failure = f"{label}: apply failed: {apply_error}"
        return False, None, failure
    if read_fn is None:
        return True, None, ""
    try:  # noqa: BLE001
        observed = read_fn()
    except Exception as read_error:  # noqa: BLE001
        logger.debug("read-back unavailable for %s: %s", label, read_error)
        return True, None, ""
    if observed is not None and observed != expected:
        mismatch = (f"{label}: read-back mismatch "
                    f"set={expected!r} readback={observed!r}")
        return False, observed, mismatch
    return True, observed, ""


def set_solver_type(sess: Any, model: str) -> Dict[str, Any]:
    """Set pressure/density-based solver type with a verified read-back."""
    from cfdautopipe import fluent_tui

    solver_enum = fluent_tui.solver_type_value(model)
    if not solver_enum:
        skip_message = (
            f"求解器类型 {model!r} 无映射，支持：{fluent_tui.solver_types()}"
            "（skip：run 继续，仅留痕）")
        return _ok({"model": model, "type": None, "applied": False,
                    "warnings": [skip_message]})
    try:  # noqa: BLE001
        solver_settings = sess.setup.general.solver

        def _read_solver_type() -> Any:
            state = solver_settings.get_state()
            return state.get("type") if isinstance(state, dict) else None

        verified, observed, verification_error = verified_set(
            lambda: setattr(solver_settings, "type", solver_enum),
            _read_solver_type, solver_enum, f"求解器类型 {model!r}")
        if not verified:
            return _err(verification_error)
        result_data = {"model": model, "type": solver_enum,
                       "verified": observed == solver_enum}
        return _ok(result_data)
    except Exception as solver_error:  # noqa: BLE001
        return _err(solver_error)


def set_transient_controls(sess: Any, time_step: Any = None,
                           number_of_time_steps: Any = None,
                           total_time: Any = None) -> Dict[str, Any]:
    """Write any supplied transient-control fields and echo what was applied."""
    try:  # noqa: BLE001
        controls = sess.settings.solution.run_calculation.transient_controls
        applied: Dict[str, Any] = {}
        if time_step is not None:
            step_size = float(time_step)
            controls.time_step_size = step_size
            applied["time_step_size"] = step_size
        if number_of_time_steps is not None:
            step_count = int(number_of_time_steps)
            controls.number_of_time_steps = step_count
            applied["number_of_time_steps"] = step_count
        if total_time is not None:
            duration = float(total_time)
            controls.total_time = duration
            applied["total_time"] = duration
        return _ok(applied)
    except Exception as transient_error:  # noqa: BLE001
        return _err(transient_error)


def set_viscous_model(sess: Any, model: str) -> Dict[str, Any]:
    """Set the turbulence model through fluent_tui with settings fallback."""
    from cfdautopipe import fluent_tui

    tui_command = fluent_tui.viscous_command(model)
    if not tui_command:
        skip_message = (
            f"湍流模型 {model!r} 无映射，支持：{fluent_tui.viscous_models()}"
            "（skip：run 继续，仅留痕）")
        return _ok({"model": model, "applied": False,
                    "warnings": [skip_message]})
    try:  # noqa: BLE001
        sess.execute_tui(tui_command)
        return _ok({"model": model, "applied": True})
    except Exception as tui_error:  # noqa: BLE001
        try:  # noqa: BLE001
            sess.setup.viscous_model.viscosity_model = model
        except Exception as settings_error:  # noqa: BLE001
            failure = f"湍流模型 {model!r} 应用失败: {tui_error}"
            return _err(failure)
        return _ok({"model": model, "applied": True, "via": "settings"})


def set_pv_coupling(sess: Any, scheme: str) -> Dict[str, Any]:
    """Set the pressure-velocity coupling scheme on a live session."""
    try:  # noqa: BLE001
        methods = sess.settings.solution.methods
        coupling = methods.p_v_coupling
        coupling.flow_scheme = str(scheme)
        return _ok(str(scheme))
    except Exception as coupling_error:  # noqa: BLE001
        return _err(coupling_error)


def _urf_channel(sess: Any) -> Any:
    """Return the live scheme evaluator used to read/write URF registers.

    ``session.scheme.eval`` is the supported non-deprecated API; no legacy
    ``scheme_eval`` fallback is offered."""
    if not hasattr(sess, "scheme"):
        raise AttributeError(
            "session.scheme is required to set under-relaxation factors; the "
            "legacy scheme_eval hatch is not used in library code (rule 12)")
    return sess.scheme.eval


#: register names inside Fluent's scheme tree.
URF_REGISTERS = dict(pressure="pressure/relax", momentum="mom/relax")


def _write_urf_register(channel: Callable[[str], Any], register: str,
                        value: Any) -> Any:
    """Set one URF scheme register and verify its textual read-back."""
    channel(f"(rpsetvar (quote {register}) {value})")
    observed = channel(f"(rpgetvar (quote {register}))")
    if str(observed).strip() != str(value):
        raise RuntimeError(
            f"set_urf: {register} did not take the value {value!r} "
            f"(read back {observed!r}) - accepted-but-not-applied is not a "
            "success")
    return value


def set_urf(sess: Any, pressure: Optional[float] = None,
            momentum: Optional[float] = None) -> Dict[str, Any]:
    """Set one or both under-relaxation registers, leaving omitted ones alone.

    Each requested write is read back and compared textually because Fluent's
    scheme channel returns strings."""
    requested = {"pressure": pressure, "momentum": momentum}
    if all(value is None for value in requested.values()):
        return _err(ValueError("set_urf: no value given (both are None)"))
    channel = _urf_channel(sess)
    applied: Dict[str, Any] = {}
    try:  # noqa: BLE001
        for key, register in URF_REGISTERS.items():
            requested_value = requested[key]
            if requested_value is not None:
                applied[register] = _write_urf_register(
                    channel, register, requested_value)
        return _ok(applied)
    except Exception as urf_error:  # noqa: BLE001
        return _err(urf_error)


def _skip_missing_boundary(sess: Any, name: str) -> bool:
    """Allow an absent boundary only under the explicit ``skip`` policy."""
    policy = str(getattr(sess, "_cfa_missing_policy", "fail")).lower()
    policy_allows = policy == "skip"
    if not policy_allows:
        return policy_allows
    import fnmatch

    configured = [str(item) for item in
                  (getattr(sess, "_cfa_missing_names", []) or [])]
    if not configured:
        return policy_allows
    candidate = name.lower()
    return any(fnmatch.fnmatch(candidate, pattern.lower())
               for pattern in configured)


def _fake_zone(sess: Any, zone: str) -> bool:
    """True for test doubles that do not expose a real boundary-condition tree."""
    return getattr(getattr(sess, "setup", None), "boundary_conditions", None) is None


_FORCED_RETYPE = frozenset({"symmetry", "pressure-far-field",
                            "pressure-farfield"})


def _record_skipped_boundary(sess: Any, zone: str) -> None:
    """Best-effort append of a skipped zone to the session accounting list."""
    try:  # noqa: BLE001
        previous = list(getattr(sess, "_cfa_skipped_boundaries", []))
        sess._cfa_skipped_boundaries = previous + [str(zone)]
    except Exception as record_error:  # noqa: BLE001
        logger.debug("skipped-boundary record ignored: %s", record_error)


def _resolve_missing_boundary(sess: Any, zone: str,
                              spec: Dict[str, Any]) -> Dict[str, Any]:
    """Apply the configured policy for a zone that is absent from the mesh."""
    if _skip_missing_boundary(sess, str(zone)):
        _record_skipped_boundary(sess, zone)
        return _ok({"zone": zone, "type": spec.get("type"),
                    "skipped": "missing boundary (policy=skip)"})
    raise ValueError(
        f"configured boundary {zone!r} is not present in the mesh; "
        "refusing to skip it (would produce a physically wrong run)")


def set_boundary(sess: Any, zone: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Apply a boundary spec through the shared boundary module mapping."""
    from cfdautopipe import boundary

    try:  # noqa: BLE001
        boundary_root = getattr(getattr(sess, "setup", None),
                                "boundary_conditions", None)
        live_zone = zone
        if boundary_root is not None:
            resolved = boundary.resolve_zone_name(boundary_root, zone)
            live_zone = resolved or zone
            if resolved is None and not _fake_zone(sess, zone):
                return _resolve_missing_boundary(sess, zone, spec)
        payload = dict(spec or {})
        if boundary.normalize_type(payload.get("type")) in _FORCED_RETYPE:
            payload["retype"] = True
        applied_type = boundary.apply_boundary(sess, live_zone, payload)
        return _ok({"zone": live_zone, "type": applied_type})
    except Exception as boundary_error:  # noqa: BLE001
        return _err(boundary_error)


def set_autosave(sess: Any, root_name: str, every: int) -> Dict[str, Any]:
    """Configure autosave root name and data frequency."""
    try:  # noqa: BLE001
        autosave = sess.settings.file.auto_save
        autosave.root_name = root_name
        autosave.data_frequency = int(every)
        summary = {"root_name": root_name, "every": every}
        return _ok(summary)
    except Exception as autosave_error:  # noqa: BLE001
        return _err(autosave_error)


def _available_report_definitions(sess: Any) -> List[str]:
    """Collect unique report-definition names across all categories."""
    definitions = sess.settings.solution.report_definitions
    names: List[str] = []
    for category in list(definitions()):
        try:  # noqa: BLE001
            for member in list(getattr(definitions, category)()):
                label = str(member)
                if label not in names:
                    names.append(label)
        except Exception as category_error:  # noqa: BLE001
            logger.debug("report-definition category %s skipped: %s",
                         category, category_error)
    return names


def _apply_residual_criteria(sess: Any, tolerance: float) -> None:
    """Enable convergence checks and absolute criteria on every equation."""
    equations = sess.settings.solution.monitor.residual.equations
    for equation_name in list(equations()):
        try:  # noqa: BLE001
            equation = getattr(equations, equation_name)
            equation.check_convergence = True
            equation.absolute_criteria = float(tolerance)
        except Exception as equation_error:  # noqa: BLE001
            logger.debug("residual equation %s skipped: %s",
                         equation_name, equation_error)


def _create_report_plots(sess: Any, plots: Optional[List[str]],
                         available: Optional[List[str]]) -> tuple:
    """Create requested report plots, skipping unknown or failing names."""
    created: List[str] = []
    skipped: List[str] = []
    monitor = sess.settings.solution.monitor
    for requested in (plots or []):
        label = str(requested)
        known = available is None or label in available
        if not known:
            skipped.append(label)
        if known:
            try:  # noqa: BLE001
                monitor.report_plots.create(name=requested)
                created.append(label)
            except Exception as plot_error:  # noqa: BLE001
                logger.debug("report plot %s skipped: %s", label, plot_error)
                skipped.append(label)
    return created, skipped


def set_monitors(sess: Any, residuals: Optional[float] = None,
                 plots: Optional[List[str]] = None) -> Dict[str, Any]:
    """Set residual criteria and create only report plots known to the case."""
    try:  # noqa: BLE001
        if residuals:
            _apply_residual_criteria(sess, residuals)
        available: Optional[List[str]] = None
        try:  # noqa: BLE001
            available = _available_report_definitions(sess)
        except Exception as discovery_error:  # noqa: BLE001
            logger.debug("report-definition discovery failed: %s",
                         discovery_error)
            available = None
        created, skipped = _create_report_plots(sess, plots, available)
        summary = {"residuals": residuals, "plots": created,
                   "skipped": skipped, "available": available}
        return _ok(summary)
    except Exception as monitor_error:  # noqa: BLE001
        return _err(monitor_error)


def _leading_floats(tokens: List[str]) -> List[float]:
    """Parse the numeric prefix of a residual-row token list."""
    parsed: List[float] = []
    for token in tokens:
        try:  # noqa: BLE001
            parsed.append(float(token))
        except ValueError as not_numeric:
            logger.debug("residual token %r not numeric: %s",
                         token, not_numeric)
            return parsed
    return parsed


def _parse_residuals(lines: List[str]) -> Dict[str, List[float]]:
    """Parse repeated Fluent residual tables from transcript lines.

    Header rows start with ``iter``; the ``time/iter`` column is ignored.
    Numeric rows contribute values up to their first non-float token.  Series
    with no recorded values are omitted from the result."""
    columns: List[str] = []
    collected: Dict[str, List[float]] = {}
    for raw_line in lines:
        tokens = raw_line.split()
        is_header = len(tokens) >= 2 and tokens[0] == "iter"
        if is_header:
            columns = [token for token in tokens[1:] if token != "time/iter"]
            for column in columns:
                collected.setdefault(column, [])
        elif columns and tokens and tokens[0].isdigit():
            row_values = _leading_floats(tokens[1:])
            for column, value in zip(columns, row_values):
                collected[column].append(value)
    return {column: values for column, values in collected.items() if values}


_CONVERGED_MARKERS = ("solution is converged", "solution converged")

#: text markers of a diverging solve, matched ONLY inside the monitor/iterate
#: domain (never the whole transcript - Fluent help/error prose can contain
#: "divergence detected", which would false-trigger a full scan).
#: PROVENANCE: snapshot of known Fluent transcripts; the real-machine injection
#: (scripts/probe_solve_failure_gate.py) backfills the exact wording and then
#: upgrades this comment to "live-verified + date".
_DIVERGENCE_MARKERS = ("divergence detected", "solution is diverging",
                       "diverging")

#: a residual/monitor row (numeric iteration row, or the "iter ..." header)
_MONITOR_ROW = re.compile(r"^\s*(?:\d+\s|iter\b)")


def _detect_convergence(lines: List[str]) -> bool:
    """True when Fluent printed a "solution is converged" line."""
    return any(any(m in ln.lower() for m in _CONVERGED_MARKERS) for ln in lines)


def _in_monitor_domain(lines: List[str], i: int) -> bool:
    """Whether line ``i`` is a monitor row or directly follows one."""
    current_is_row = _MONITOR_ROW.match(lines[i]) is not None
    previous_is_row = i > 0 and _MONITOR_ROW.match(lines[i - 1]) is not None
    return current_is_row or previous_is_row


def _detect_divergence(lines: List[str]) -> List[str]:
    """Return divergence markers occurring only inside the monitor domain."""
    matches: List[str] = []
    previous_was_row = False
    for line in lines:
        current_is_row = _MONITOR_ROW.match(line) is not None
        if current_is_row or previous_was_row:
            lowered = line.lower()
            matches.extend(marker for marker in _DIVERGENCE_MARKERS
                           if marker in lowered)
        previous_was_row = current_is_row
    return matches


def _nonfinite_residuals(series: Dict[str, List[float]]) -> List[str]:
    """Equation names whose parsed residual series contains nan/inf."""
    return [eq for eq, vals in series.items()
            if any(not math.isfinite(v) for v in vals)]


#: Fluent's per-time-step line in the transient transcript, e.g.
#: ``Flow time = 30.05s, time step = 601`` (also accepts ``Flow time = 30.05 s``).
_FLOW_TIME_RE = re.compile(
    r"Flow\s*time\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*s?"
    r"\s*,\s*time\s*step\s*=\s*(\d+)", re.IGNORECASE)


def _parse_transient_clock(lines: List[str]) -> Dict[str, Any]:
    """Return the last valid Flow-time/time-step pair from transcript lines."""
    last_time: Optional[float] = None
    last_step: Optional[int] = None
    for raw_line in lines:
        found = _FLOW_TIME_RE.search(str(raw_line))
        if found is not None:
            try:  # noqa: BLE001
                candidate_time = float(found.group(1))
                candidate_step = int(found.group(2))
            except (TypeError, ValueError) as parse_error:
                logger.debug("transient clock line skipped: %s", parse_error)
                candidate_time = None
                candidate_step = None
            if candidate_time is not None:
                last_time, last_step = candidate_time, candidate_step
    return {"flow_time_s": last_time, "time_step": last_step}


def _reclaim_session(sess: Any) -> None:
    """Close a stalled/rebounded session, preferring procguard tree cleanup."""
    try:  # noqa: BLE001
        from cfdautopipe import procguard

        procguard.GUARD.close(sess)
    except Exception as guard_error:  # noqa: BLE001
        logger.debug("procguard close failed: %s", guard_error)
        try:  # noqa: BLE001
            sess.exit()
        except Exception as exit_error:  # noqa: BLE001
            logger.debug("session exit failed: %s", exit_error)


class _IterationCapture:
    """Transcript subscriber that tracks heartbeat, messages and live rebound."""

    def __init__(self, sess: Any) -> None:
        self.session = sess
        self.messages: List[str] = []
        self.captured = False
        self.live_rebound = False
        self._transcript: Any = None
        self._callback_token: Any = None
        self._heartbeat = time.time()

    def heartbeat_now(self) -> float:
        return self._heartbeat

    def _abort_from_thread(self) -> None:
        _reclaim_session(self.session)

    def _on_message(self, message: Any) -> None:
        self._heartbeat = time.time()
        self.messages.append(str(message))
        if not self.live_rebound:
            try:  # noqa: BLE001
                from cfdautopipe.convergence import check_divergence

                recent = _parse_residuals(self.messages[-200:])
                continuity = recent.get("continuity") or []
                if check_divergence(continuity, len(continuity)):
                    self.live_rebound = True
                    threading.Thread(target=self._abort_from_thread,
                                     daemon=True).start()
            except Exception as monitor_error:  # noqa: BLE001
                logger.debug("live continuity monitor ignored error: %s",
                             monitor_error)

    def attach(self) -> None:
        try:  # noqa: BLE001
            transcript = self.session.transcript
            token = transcript.register_callback(self._on_message)
            try:  # noqa: BLE001
                transcript.start()
            except Exception as start_error:  # noqa: BLE001
                logger.debug("transcript start ignored error: %s", start_error)
            self._transcript = transcript
            self._callback_token = token
            self.captured = True
        except Exception as attach_error:  # noqa: BLE001
            logger.debug("transcript capture unavailable: %s", attach_error)
            self._transcript = None
            self._callback_token = None

    def detach(self) -> None:
        transcript = self._transcript
        token = self._callback_token
        if transcript is not None and token is not None:
            try:  # noqa: BLE001
                transcript.stop()
            except Exception as stop_error:  # noqa: BLE001
                logger.debug("transcript stop ignored error: %s", stop_error)
            try:  # noqa: BLE001
                transcript.unregister_callback(token)
            except Exception as unregister_error:  # noqa: BLE001
                logger.debug("transcript unregister ignored error: %s",
                             unregister_error)


def _execute_iterate_call(sess: Any, n: int,
                          time_steps: Optional[int],
                          intent: str = "auto") -> None:
    from cfdautopipe import transient_guard

    preflight = transient_guard.preflight_iterate(
        sess, n=n, time_steps=time_steps, intent=intent)
    if not preflight.get("ok"):
        raise transient_guard.TransientGuardError(
            str(preflight.get("code") or "transient_preflight_failed"),
            str(preflight.get("error") or "transient preflight failed"),
            preflight)
    solve_api = sess.tui.solve
    # A transient time advance must use dual_time_iterate(N, M); plain
    # iterate(M) only iterates inside the current time step.  Steady and
    # explicitly-inner-only calls keep using iterate(M).
    if preflight.get("mode") == "transient_time_steps":
        return solve_api.dual_time_iterate(int(time_steps), int(n))
    return solve_api.iterate(int(n))


def _run_with_stall_guard(work: Callable[[], None],
                          heartbeat: Callable[[], float],
                          stall_timeout: Optional[float],
                          sess: Any) -> bool:
    limit = float(stall_timeout) if stall_timeout else 0.0
    timed_out = False
    if limit <= 0:
        work()
        return timed_out
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        if time.time() - heartbeat() > limit:
            _reclaim_session(sess)
            timed_out = True
            return timed_out
        poll_interval = 0.5
        time.sleep(poll_interval)
    return timed_out


def _summarize_iteration(capture: _IterationCapture,
                         call_error: Optional[str],
                         timed_out: bool) -> Dict[str, Any]:
    messages = capture.messages
    series = _parse_residuals(messages)
    text_findings = []
    clock = {"flow_time_s": None, "time_step": None}
    converged = None
    if capture.captured:
        text_findings = _detect_divergence(messages)
        clock = _parse_transient_clock(messages)
        converged = _detect_convergence(messages)
    numeric_findings = _nonfinite_residuals(series)
    findings = set(text_findings) | set(numeric_findings)
    if capture.live_rebound:
        findings.add("live_continuity_rebound")
    return dict(
        residuals=series,
        converged=converged,
        source="transcript" if (capture.captured and series) else "",
        clock=clock,
        timeout=timed_out,
        diverged=bool(text_findings or numeric_findings
                      or capture.live_rebound),
        divergence=sorted(findings),
        errored=call_error is not None,
        error=call_error)


def _capture_iterate(
        sess: Any,
        n: int,
        stall_timeout: Optional[float] = None,
        time_steps: Optional[int] = None,
        intent: str = "auto"
) -> Dict[str, Any]:  # capture envelope
    """Run iterate (or transient time stepping) and return parsed capture flags.

    ``time_steps=None`` calls ``tui.solve.iterate(n)``; a non-None value calls
    ``tui.solve.dual_time_iterate(time_steps, n)``.  The transcript callback
    updates the heartbeat, and a positive ``stall_timeout`` starts a watchdog
    that reclaims the session after that much transcript silence."""
    capture = _IterationCapture(sess)
    capture.attach()
    call_error: List[Optional[str]] = [None]

    def _invoke_solver() -> None:
        try:  # noqa: BLE001
            _execute_iterate_call(sess, n, time_steps, intent=intent)
        except Exception as solver_error:  # noqa: BLE001
            call_error[0] = f"{type(solver_error).__name__}: {solver_error}"

    timed_out = _run_with_stall_guard(
        _invoke_solver, capture.heartbeat_now, stall_timeout, sess)
    capture.detach()
    return _summarize_iteration(capture, call_error[0], timed_out)


def _iteration_failure(code: str, message: str, *,
                       status: Optional[str] = None,
                       data: Any = None) -> Dict[str, Any]:
    report = _err(message, status=status)
    report["code"] = code
    if data is not None:
        report["data"] = data
    return report


def iterate(sess: Any, n: int,
            stall_timeout: Optional[float] = None,
            time_steps: Optional[int] = None,
            intent: str = "auto") -> Dict[str, Any]:
    """Iterate ``n`` inner iterations, or advance ``time_steps`` transient steps.

    For a transient session, advancing time requires ``time_steps=N``
    (``dual_time_iterate(N, n)``).  ``intent='inner_only'`` explicitly opts into
    inner-only iterations and is audited with a warning; see
    :mod:`cfdautopipe.transient_guard`.
    """
    try:  # noqa: BLE001
        from cfdautopipe import transient_guard

        preflight = transient_guard.preflight_iterate(
            sess, n=n, time_steps=time_steps, intent=intent)
        if not preflight.get("ok"):
            return _iteration_failure(
                str(preflight.get("code") or "transient_preflight_failed"),
                str(preflight.get("error") or "transient preflight failed"),
                status="error", data={"guard": preflight})
        capture = _capture_iterate(sess, n, stall_timeout=stall_timeout,
                                   time_steps=time_steps, intent=intent)
        if capture["timeout"]:
            return _iteration_failure(
                "solve_timeout",
                f"solve stalled > {float(stall_timeout):g}s (no progress)",
                status="timeout")
        if capture["diverged"]:
            diverged_data = dict(
                n=int(n), residuals=capture["residuals"],
                residual_source=capture["source"],
                converged=capture["converged"], diverged=True,
                divergence=capture["divergence"], timeout=False,
                errored=False)
            return _iteration_failure(
                "solve_diverged",
                "solve diverged: " + ", ".join(capture["divergence"]),
                data=diverged_data)
        if capture["errored"]:
            errored_data = dict(
                n=int(n), errored=True, error=capture["error"],
                residuals=capture["residuals"],
                residual_source=capture["source"], diverged=False,
                timeout=False)
            return _iteration_failure(
                "solve_iterate_error",
                f"solve iterate error: {capture['error']}",
                data=errored_data)
        clock_info = capture.get("clock")
        if not isinstance(clock_info, dict):
            clock_info = {}
        success_data = dict(
            n=int(n), time_steps=time_steps,
            residuals=capture["residuals"],
            residual_source=capture["source"],
            flow_time_s=clock_info.get("flow_time_s"),
            time_step=clock_info.get("time_step"),
            converged=capture["converged"],
            diverged=False, timeout=False, errored=False,
            mode=preflight.get("mode"),
            time_model=preflight.get("time_model"),
            intent=preflight.get("intent"),
            warnings=list(preflight.get("warnings") or []))
        if preflight.get("requires_clock_check"):
            clock_check = transient_guard.validate_and_record_clock(
                sess, clock_info, requested_steps=int(time_steps))
            success_data["clock_check"] = clock_check
            if not clock_check.get("ok"):
                return _iteration_failure(
                    str(clock_check.get("code") or "transient_clock_not_advanced"),
                    str(clock_check.get("error") or "transient time did not advance"),
                    status="error", data=success_data)
        return _ok(success_data)
    except Exception as iterate_error:  # noqa: BLE001
        return _err(iterate_error)


#: user field token -> Fluent contour field name.
_CONTOUR_FIELDS = dict([
    ("pressure", "pressure"),
    ("temperature", "temperature"),
    ("velocity", "velocity-magnitude"),
    ("velocity-magnitude", "velocity-magnitude"),
    ("mach", "mach-number"),
    ("turbulent-kinetic-energy", "turb-kinetic-energy"),
])

#: minimal meaningful size for an exported contour PNG.
PNG_MIN_BYTES = 1024


def _file_ok(path: str, min_bytes: int = 1) -> bool:
    """Return whether ``path`` is a file of at least ``min_bytes`` bytes."""
    valid = False
    try:  # noqa: BLE001
        candidate = Path(str(path))
        if candidate.is_file():
            valid = candidate.stat().st_size >= max(1, int(min_bytes))
    except Exception as file_error:  # noqa: BLE001
        logger.debug("file size gate failed for %s: %s", path, file_error)
        valid = False
    return valid


def _csv_ok(path: str) -> tuple:
    """Check that a CSV has a data row whose comma-field count matches the header."""
    try:  # noqa: BLE001
        content = Path(str(path)).read_text(encoding="utf-8", errors="ignore")
    except Exception as read_error:  # noqa: BLE001
        return False, f"csv unreadable: {read_error}"
    records = [line for line in content.splitlines() if line.strip()]
    if len(records) < 2:
        return False, "csv has no data row (header-only or empty)"
    header_fields = records[0].count(",") + 1
    first_row_fields = records[1].count(",") + 1
    if first_row_fields != header_fields:
        return False, "csv first data row field count != header"
    return True, ""


def _build_contour(graphics: Any, field_name: str,
                   surfaces: Optional[List[str]]) -> Any:
    """Create/configure/display a contour object and return it."""
    object_name = "cfa_" + re.sub(r"[^0-9A-Za-z_]+", "_", field_name)
    try:  # noqa: BLE001
        graphics.contour.delete(object_name)
    except Exception as delete_error:  # noqa: BLE001
        logger.debug("previous contour %s not deleted: %s",
                     object_name, delete_error)
    contour = graphics.contour.create(object_name)
    contour.field = field_name
    if surfaces:
        try:  # noqa: BLE001
            contour.surfaces_list = list(surfaces)
        except Exception as surface_error:  # noqa: BLE001
            logger.debug("contour surfaces ignored: %s", surface_error)
    try:  # noqa: BLE001
        contour.filled = True
    except Exception as filled_error:  # noqa: BLE001
        logger.debug("contour filled flag ignored: %s", filled_error)
    contour.display()
    return contour


def export_contour(sess: Any, out_png: str, field: str,
                   surfaces: Optional[List[str]] = None) -> Dict[str, Any]:
    """Render a filled contour to PNG and reject missing/empty outputs."""
    try:  # noqa: BLE001
        graphics = sess.settings.results.graphics
        requested_field = str(field or "").strip()
        mapped_field = _CONTOUR_FIELDS.get(requested_field.lower(),
                                           requested_field)
        if not mapped_field:
            return _err("empty contour field")
        _build_contour(graphics, mapped_field, surfaces)
        graphics.picture.save_picture(file_name=str(out_png))
        if not _file_ok(out_png, PNG_MIN_BYTES):
            return _err(
                f"contour PNG not written or empty (< {PNG_MIN_BYTES} B): "
                f"{out_png}", status="error",
                next_hint="确认有解 data 且渲染成功后再导出云图；空图不静默放行")
        details = {"file": str(out_png), "field": mapped_field,
                   "bytes": Path(out_png).stat().st_size}
        return _ok(details)
    except Exception as contour_error:  # noqa: BLE001
        return _err(contour_error)


_PLANE_NORMALS = {"xy": "0 0 1", "yz": "1 0 0", "zx": "0 1 0"}
_PLANE_POINTS = {"xy": "0 0 {}", "yz": "{} 0 0", "zx": "0 {} 0"}


def _plane_geometry(plane: str, position: float) -> tuple:
    normal = _PLANE_NORMALS.get(plane, "0 0 1")
    point = _PLANE_POINTS.get(plane, "0 0 {}").format(position)
    return normal, point


def export_plane_pressure(sess: Any, out_csv: str, plane: str = "xy",
                          position: float = 0.0) -> Dict[str, Any]:
    """Create a cutting plane and export its nodal pressure to CSV."""
    try:  # noqa: BLE001
        plane_key = plane.lower()
        normal, point = _plane_geometry(plane_key, position)
        surface_name = f"{plane_key}_plane"
        sess.tui.surface.plane_point_n_normal(surface_name, point, normal)
        exporter = sess.settings.file.export
        exporter.ascii(file_name=out_csv, surface_name_list=[surface_name],
                       delimiter="comma", cell_func_domain=["pressure"],
                       location="node")
        valid, reason = _csv_ok(out_csv)
        if not valid:
            return _err(
                f"plane pressure CSV invalid ({reason}): {out_csv}",
                status="error",
                next_hint="确认该截面存在且已求解后再导出压力 CSV")
        return _ok(out_csv)
    except Exception as export_error:  # noqa: BLE001
        return _err(export_error)


def write_case(sess: Any, path: str) -> Dict[str, Any]:
    """Write the current case and data through Fluent's file TUI."""
    try:  # noqa: BLE001
        sess.tui.file.write_case_data(r'"%s"' % path)
        return _ok(path)
    except Exception as write_error:  # noqa: BLE001
        return _err(write_error)


def report_forces(sess: Any, surfaces: Optional[List[str]] = None,
                  reference: Optional[Dict[str, Any]] = None,
                  name: str = "forces",
                  output_dir: str = ".",
                  dimension: str = "3d") -> Dict[str, Any]:
    """Query net forces/moments and return CL/CD when reference data exists."""
    try:  # noqa: BLE001
        from cfdautopipe.service import _extract_forces

        config_payload = dict(
            name=name,
            dimension=str(dimension or "3d"),
            geometry={"file": ""},
            results={"forces": list(surfaces or []),
                     "reference": dict(reference or {})},
            output_dir=output_dir)
        cfg = SimulationConfig.from_dict(config_payload)
        force_data = _extract_forces(sess, cfg)
        if not force_data.get("forces_complete"):
            return _err(
                "force report produced no usable data: "
                + str(force_data.get("error", "unknown")),
                status="error",
                next_hint="读入已求解的 case+data（或先迭代）并核对壁面名称后再报告受力")
        return _ok(force_data)
    except CfdPipeError as pipe_error:
        return _err(pipe_error, status=pipe_error.status)
    except Exception as force_error:  # noqa: BLE001
        return _err(force_error)


def read_geometry(sess: Any, geometry_file: str,
                  units: str = "mm") -> Dict[str, Any]:
    """Read CAD bounding-box and face-zone metadata without meshing."""
    try:  # noqa: BLE001
        from cfdautopipe.fluent_mesh import import_geometry

        geometry_report = import_geometry(geometry_file, units)
        if not geometry_report.get("success"):
            return _err(geometry_report.get("message", "geometry read failed"),
                        status="error")
        geometry_data = dict(
            dims=geometry_report.get("dims"),
            bbox=geometry_report.get("bbox"),
            face_zones=geometry_report.get("face_zones"),
            units=units)
        return _ok(geometry_data)
    except CfdPipeError as pipe_error:
        return _err(pipe_error, status=pipe_error.status)
    except Exception as geometry_error:  # noqa: BLE001
        return _err(geometry_error)


def _mesh_case_path(rep: Dict[str, Any]) -> Optional[str]:
    matches = [produced for produced in (rep.get("files") or [])
               if ".cas" in str(produced).lower()]
    return matches[0] if matches else None


def _mesh_recommendation_view(rep: Dict[str, Any]) -> Dict[str, Any]:
    recommendation = rep.get("recommendation") or {}
    keys = ("success", "target_size", "domain_size", "boundary_layers",
            "first_height", "units", "rationale", "message")
    return {key: recommendation.get(key) for key in keys}


def mesh_chain(sess: Any, geometry_file: str, name: str = "mesh",
               output_dir: str = "output", units: str = "mm",
               level: str = "medium", target_y_plus: float = 0.0,
               body_name_expr: str = "*",
               max_rounds: int = 2) -> Dict[str, Any]:
    """Run import/recommend/generate/report meshing and return the case path."""
    try:  # noqa: BLE001
        from cfdautopipe.service import run_mesh_chain

        chain_config = SimulationConfig.from_dict({
            "name": name,
            "geometry": {"file": geometry_file, "units": units},
            "mesh": {"engine": "fluent-meshing"},
            "output_dir": output_dir,
        })
        chain_report = run_mesh_chain(
            chain_config, level=level, target_y_plus=target_y_plus,
            body_name_expr=body_name_expr, max_rounds=max_rounds)
        if not chain_report.get("success"):
            return _err(f"mesh chain failed: {chain_report.get('message')}",
                        status="error")
        case_path = _mesh_case_path(chain_report)
        if not case_path:
            return _err("mesh chain produced no case", status="error")
        response = _ok(case_path)
        response["zone_diff"] = chain_report.get("zone_diff")
        response["final_zones"] = chain_report.get("final_zones")
        response["effective_args"] = dict(
            level=level, target_y_plus=target_y_plus,
            body_name_expr=body_name_expr, max_rounds=max_rounds)
        response["recommendation"] = _mesh_recommendation_view(chain_report)
        return response
    except CfdPipeError as pipe_error:
        return _err(pipe_error, status=pipe_error.status)
    except Exception as chain_error:  # noqa: BLE001
        return _err(chain_error)


# Plan helpers


# ``default_plan`` lives in :mod:`cfdautopipe.planner` (planning is not a tool).


def _override_parent(settings: Any, parts: List[str]) -> tuple:
    node = settings
    if parts[0] != "solution":
        node = settings.setup
    for segment in parts[:-1]:
        node = getattr(node, segment)
    return node, parts[-1]


def _override_allowed_values(node: Any, leaf: str) -> Optional[List[Any]]:
    allowed: Optional[List[Any]] = None
    try:  # noqa: BLE001
        leaf_node = getattr(node, leaf)
        value_getter = getattr(leaf_node, "allowed_values", None)
        if callable(value_getter):
            allowed = list(value_getter())
    except Exception as allowed_error:  # noqa: BLE001
        logger.debug("allowed_values unavailable for %s: %s", leaf,
                     allowed_error)
    return allowed


def _override_failure(path: Any, message: str) -> Dict[str, Any]:
    return _err(RuntimeError(message), status="bad_override",
                next_hint=f"失败位置：{path}")


def apply_pyfluent_api(sess: Any, overrides: Dict[str, Any]) -> Dict[str, Any]:
    """Apply dotted settings-tree overrides in order, stopping at the first failure.

    ``solution.*`` paths start at ``sess.settings``; all other paths start at
    ``sess.settings.setup``.  Leaf existence is checked before writing, and a
    provided ``allowed_values`` list is enforced."""
    applied: List[str] = []
    source = overrides or {}
    for path in list(source):
        value = source.get(path)
        try:  # noqa: BLE001
            parts = str(path).split(".")
            parent, leaf = _override_parent(sess.settings, parts)
            if not hasattr(parent, leaf):
                raise AttributeError(f"{path} 不存在于当前设置树")
            allowed = _override_allowed_values(parent, leaf)
            if allowed is not None and value not in allowed:
                return _override_failure(
                    path,
                    f"override {path}: {value!r} not in allowed_values "
                    f"{allowed[:8]}")
            setattr(parent, leaf, value)
            applied.append(str(path))
        except Exception as override_error:  # noqa: BLE001
            return _override_failure(
                path,
                f"Failed to apply override at {path}: "
                f"{type(override_error).__name__}: {override_error}")
    return _ok({"applied": applied, "count": len(applied)})


def _scheme_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _dispatch_tui(sess: Any, text: str) -> None:
    runner = getattr(getattr(sess, "tui", None), "execute", None)
    use_tui_execute = callable(runner)
    if use_tui_execute:
        runner(text)
    if not use_tui_execute:
        escaped = _scheme_escape(text)
        sess.scheme.eval(f'(ti-menu-load-string "{escaped}")')


def tui(sess: Any, commands: List[str]) -> Dict[str, Any]:
    """Execute raw TUI commands in order, stopping at the first failure."""
    entries = list(commands or [])
    executed = 0
    for entry in entries:
        text = str(entry).strip()
        if text:
            try:  # noqa: BLE001
                _dispatch_tui(sess, text)
                logger.info("TUI command ok: %s", text)
                executed += 1
            except Exception as tui_error:  # noqa: BLE001
                logger.error("TUI command failed: %s (%s)", text, tui_error)
                return _err(
                    RuntimeError(
                        f"TUI 执行失败于: {text} "
                        f"({type(tui_error).__name__}: {tui_error})"),
                    status="tui_failed", next_hint=f"失败命令：{text}")
    return _ok({"executed": executed})


TOOLS = dict(
    read_case=read_case,
    tui=tui,
    apply_pyfluent_api=apply_pyfluent_api,
    read_data=read_data,
    list_zones=list_zones,
    set_material=set_material,
    set_material_ideal_gas=set_material_ideal_gas,
    set_operating_conditions=set_operating_conditions,
    set_energy=set_energy,
    set_solver_type=set_solver_type,
    set_solver_time=set_solver_time,
    set_transient_controls=set_transient_controls,
    initialize=initialize,
    set_viscous_model=set_viscous_model,
    set_pv_coupling=set_pv_coupling,
    set_boundary=set_boundary,
    set_autosave=set_autosave,
    set_monitors=set_monitors,
    iterate=iterate,
    export_plane_pressure=export_plane_pressure,
    export_contour=export_contour,
    write_case=write_case,
    report_forces=report_forces,
    read_geometry=read_geometry,
    mesh_chain=mesh_chain)


def validate_plan(plan: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Reject plans referencing tools absent from :data:`TOOLS` before execution."""
    unregistered = sorted({str(entry.get("tool")) for entry in plan
                           if entry.get("tool") not in TOOLS})
    if unregistered:
        raise ToolError(f"unknown tool(s) in plan: {unregistered}",
                        hint="known tools: " + ", ".join(sorted(TOOLS)))
    checked_plan = plan
    return checked_plan


_HEAL_GAS_MARKERS = ("ideal gas", "pressure-far-field", "pressure far-field")
_HEAL_PATH_MARKERS = ("no such file", "cannot open", "does not exist")


def _prepare_missing_parent(target: Any) -> bool:
    prepared = True
    try:  # noqa: BLE001
        Path(str(target)).parent.mkdir(parents=True, exist_ok=True)
    except Exception as mkdir_error:  # noqa: BLE001
        logger.debug("heal mkdir failed for %s: %s", target, mkdir_error)
        prepared = False
    return prepared


def _heal(sess: Any, step: Dict[str, Any], error: str) -> bool:
    """Attempt a targeted recovery for a failed step; report if it was attempted."""
    detail = str(error or "").lower()
    if any(token in detail for token in _HEAL_GAS_MARKERS):
        gas_result = set_material_ideal_gas(sess)
        return gas_result["ok"]
    if any(token in detail for token in _HEAL_PATH_MARKERS):
        payload = step.get("args", {})
        candidate = payload.get("case") or payload.get("path")
        if candidate:
            return _prepare_missing_parent(candidate)
    return "already exists" in detail


class _PlanRunner:
    """Stateful plan executor with pause, binding, healing and hooks."""

    def __init__(self, sess: Any, stop_on_error: bool, heal: bool,
                 pause_event: Any, on_step: Any, cfg: Any) -> None:
        self.sess = sess
        self.stop_on_error = stop_on_error
        self.heal = heal
        self.pause_event = pause_event
        self.on_step = on_step
        self.config = cfg
        self.results: List[Dict[str, Any]] = []
        self.outputs: Dict[str, Any] = {}

    def _wait_if_paused(self) -> None:
        if self.pause_event is not None:
            while self.pause_event.is_set():
                time.sleep(_PAUSE_POLL_SECONDS)

    def _bind_args(self, step: Dict[str, Any]) -> Dict[str, Any]:
        raw_args = step.get("args", {})
        bound = dict(raw_args or {})
        for key in list(bound):
            value = bound[key]
            if isinstance(value, str) and value.startswith("$"):
                bound[key] = self.outputs.get(value[1:], value)
        return bound

    def _invoke_tool(self, tool_fn: Any, step: Dict[str, Any],
                     args: Dict[str, Any]) -> Dict[str, Any]:
        res = run_tool(tool_fn, sess=self.sess, **args)
        if not res["ok"] and self.heal:
            try:  # noqa: BLE001
                if _heal(self.sess, step, res.get("error", "")):
                    retry = run_tool(tool_fn, sess=self.sess, **args)
                    retry.update(healed=True)
                    res = retry  # expose the healed attempt envelope
            except Exception as heal_error:  # noqa: BLE001
                logger.debug("heal attempt ignored: %s", heal_error)
        return res

    def _remember_output(self, tool: str, res: Dict[str, Any]) -> None:
        if isinstance(res.get("data"), str) and res.get("ok"):
            self.outputs[tool] = res["data"]

    def _persist_residuals(self, res: Dict[str, Any]) -> None:
        if self.config is not None:
            data = res.get("data") if isinstance(res.get("data"), dict) else {}
            residual_series = data.get("residuals") or {}
            if residual_series:
                try:  # noqa: BLE001
                    output_root = Path(str(getattr(self.config, "output_dir", ".")))
                    output_root.mkdir(parents=True, exist_ok=True)
                    run_name = getattr(self.config, "name", "run")
                    residual_path = output_root / f"{run_name}_residuals.json"
                    serialized = json.dumps(residual_series,
                                            ensure_ascii=False, indent=1)
                    residual_path.write_text(serialized, encoding="utf-8")
                    res["files"] = (list(res.get("files") or [])
                                    + [str(residual_path)])
                except OSError as write_error:
                    logger.info("residuals write skipped: %s", write_error)

    def _notify_step(self, step: Dict[str, Any], res: Dict[str, Any]) -> None:
        if self.on_step is not None:
            try:  # noqa: BLE001
                self.on_step(step, res)
            except Exception as hook_error:  # noqa: BLE001
                logger.debug("on_step hook ignored: %s", hook_error)

    def _run_step(self, step: Dict[str, Any]) -> Any:
        tool_name = step.get("tool", "")
        tool_fn = TOOLS.get(tool_name)
        if tool_fn is None:
            self.results.append({"step": step, **_err("unknown tool")})
            return False  # unknown tool follows stop_on_error in run()
        args = self._bind_args(step)
        res = self._invoke_tool(tool_fn, step, args)
        self._remember_output(tool_name, res)
        self.results.append({"step": step, **res})
        if tool_name == "iterate" and self.config is not None:
            self._persist_residuals(res)
        self._notify_step(step, res)
        return res["ok"]

    def run(self, plan: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for current_step in plan:
            self._wait_if_paused()
            succeeded = self._run_step(current_step)
            if not succeeded and self.stop_on_error:
                return self.results
        return self.results


def apply_plan(
    sess: Any, plan: List[Dict[str, Any]],
    stop_on_error: bool = True, heal: bool = True, pause_event: Any = None,
    on_step: Any = None, cfg: Any = None,
) -> List[Dict[str, Any]]:
    """Execute a validated plan with pausing, healing, tracking and hooks."""
    checked_plan = validate_plan(plan)
    runner = _PlanRunner(sess, stop_on_error, heal, pause_event, on_step, cfg)
    return runner.run(checked_plan)
