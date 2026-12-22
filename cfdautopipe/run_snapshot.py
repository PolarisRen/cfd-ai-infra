"""Minimal structured v2 run snapshot: builder, atomic writer and reader.

This module is solver-side and report-independent: it only reads the typed
config, the solver result dict and artifacts already written to ``output_dir``.
It never computes a new flow solution, never imports the report renderer and
never invents missing physical values.  Unknown / not-measured values are
``null`` (or an explicit ``NOT_RUN`` placeholder for derived stability).

The snapshot uses the nested v2 sections described in the design note
(``run/case/model/input/solver/physics/reference/.../quality``) and keeps the
legacy flat aliases where they are available (``case_id/grid_id/mach/...``).
New files are written as ``<name>_result_snapshot.json`` next to the run
artifacts.  Existing files are never overwritten: a second run gets a
run-id-versioned sibling name.  Writes are temp-file + ``os.replace`` atomic.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from cfdautopipe.results_json import converged_from, validate_payload

SNAPSHOT_SCHEMA_VERSION = "2.0"
SNAPSHOT_SUFFIX = "_result_snapshot.json"
ANALYSIS_TYPE = "steady_static_stability_trim"
#: Snapshot ``analysis_type`` label for an unsteady/transient configuration
#: (steady configs keep :data:`ANALYSIS_TYPE` unchanged).
ANALYSIS_TYPE_TRANSIENT = "transient_time_dependent"

VALID_RUN_STATUSES = (
    "success", "failed", "cancelled", "timeout", "busy",
    "bad_config", "need_mesh_route", "error",
)
VALID_QUALITY_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")
VALID_STABILITY_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")
VALID_CHECK_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")
VALID_CAVEAT_SEVERITIES = ("info", "warning", "error", "major")

_REQUIRED_TOP = (
    "schema_version", "domain", "analysis_type", "run", "case", "model",
    "input", "solver", "physics", "reference", "coefficients", "stability",
    "forces", "moments", "residuals", "convergence", "converged",
    "iterations", "wall_time_s", "artifacts", "quality", "created_at",
)
_NESTED_MARKERS = (
    "run", "domain", "analysis_type", "physics", "stability", "quality",
    "case", "model", "input",
)


class SnapshotError(ValueError):
    """Raised when a snapshot is unreadable, unsupported or invalid."""

    pass


class SnapshotWriteError(SnapshotError):
    """Raised when the snapshot file cannot be atomically published."""

    pass


def now_iso() -> str:
    """Local timezone-aware ISO timestamp for run/snapshot fields."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _vec(value: Any, n: int = 3) -> Optional[List[float]]:
    if not isinstance(value, (list, tuple)) or len(value) < n:
        return None
    out: List[float] = []
    for item in value[:n]:
        f = _finite(item)
        if f is None:
            return None
        out.append(f)
    return out


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


_SHA_CACHE: Dict[Tuple[str, int, int], str] = {}


def _sha256_file(path: Any) -> Optional[str]:
    try:
        p = Path(str(path))
        st = p.stat()
        if not p.is_file():
            return None
        key = (str(p.resolve()), int(st.st_size), int(st.st_mtime_ns))
        if key in _SHA_CACHE:
            return _SHA_CACHE[key]
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest()
        _SHA_CACHE[key] = digest
        return digest
    except (OSError, TypeError, ValueError):
        return None


def _read_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    return getattr(obj, name, default)


def _config_dict(cfg: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        from cfdautopipe.service.common import to_config_dict

        data = _jsonable(to_config_dict(cfg))
        if isinstance(data, dict):
            return data, "cfdautopipe.service.common.to_config_dict"
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _farfield_physics(cfg: Any) -> Dict[str, Any]:
    """Read only conditions the solver actually applies from farfield specs."""
    boundaries = _attr(_attr(cfg, "boundary", None), "boundaries", None) or {}
    spec: Optional[Mapping[str, Any]] = None
    if isinstance(boundaries, Mapping):
        for value in boundaries.values():
            if not isinstance(value, Mapping):
                continue
            btype = str(value.get("type", "")).replace("_", "-").lower()
            if btype in ("pressure-far-field", "pressure-farfield"):
                spec = value
                break

    mach: Optional[float] = None
    alpha: Optional[float] = None
    direction: Optional[List[float]] = None
    source = "unknown"
    if spec is not None:
        source = "farfield_spec"
        mach = _finite(spec.get("mach", spec.get("mach_number")))
        if mach is not None and mach <= 0:
            mach = None
        alpha = _finite(spec.get("aoa_deg"))
        raw_dir = spec.get("direction") or spec.get("flow_direction")
        if isinstance(raw_dir, (list, tuple)) and len(raw_dir) >= 2:
            vals = [_finite(x) for x in raw_dir[:3]]
            if all(x is not None for x in vals):
                while len(vals) < 3:
                    vals.append(0.0)
                direction = [float(x) for x in vals]  # type: ignore[arg-type]
        if direction is None and alpha is not None:
            try:
                from cfdautopipe.vector import rotate_direction

                fd = spec.get("freestream_direction") or [1.0, 0.0, 0.0]
                ra = spec.get("rotation_axis") or [0.0, 0.0, 1.0]
                vals = list(rotate_direction(fd, float(alpha), ra))[:3]
                vals = [_finite(x) for x in vals]
                if len(vals) == 3 and all(x is not None for x in vals):
                    direction = [float(x) for x in vals]  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001
                direction = None
        if alpha is None and direction is not None:
            # Boundary farfield direction is the applied XY freestream angle.
            if abs(direction[0]) > 1e-15 or abs(direction[1]) > 1e-15:
                alpha = math.degrees(math.atan2(direction[1], direction[0]))

    ref = _attr(_attr(cfg, "results", None), "reference", None) or {}
    if not isinstance(ref, Mapping):
        ref = {}
    velocity = _finite(ref.get("velocity"))
    density = _finite(ref.get("density"))
    if velocity is not None and velocity <= 0:
        velocity = None
    if density is not None and density <= 0:
        density = None

    static_temp = None
    if spec is not None:
        static_temp = _finite(spec.get("temperature"))
    if static_temp is None:
        static_temp = _finite(_attr(_attr(cfg, "fluid", None), "temperature", None))

    static_pressure = None
    if spec is not None:
        static_pressure = _finite(spec.get("static_pressure_pa",
                                         spec.get("absolute_pressure")))
        gauge = _finite(spec.get("gauge_pressure"))
        op = _finite(_attr(_attr(cfg, "fluid", None), "operating_pressure", None))
        if static_pressure is None and gauge is not None and op is not None:
            static_pressure = op + gauge

    return {
        "mach": mach,
        "alpha_deg": alpha,
        "beta_deg": None,
        "spin": None,
        "velocity_m_s": velocity,
        "density_kg_m3": density,
        "static_temperature_k": static_temp,
        "static_pressure_pa": static_pressure,
        "reynolds": None,
        "flow_direction": direction,
        "direction_source": source if (mach is not None or direction is not None) else "unknown",
    }


def _reference_block(cfg: Any, physics: Mapping[str, Any]) -> Dict[str, Any]:
    res_cfg = _attr(cfg, "results", None)
    raw = _attr(res_cfg, "reference", None) or {}
    if not isinstance(raw, Mapping):
        raw = {}
    area = _finite(raw.get("area"))
    length = _finite(raw.get("length"))
    if area is not None and area <= 0:
        area = None
    if length is not None and length <= 0:
        length = None
    center = _vec(_attr(res_cfg, "moment_center", None))
    semantic = raw.get("moment_center_semantic",
                       _attr(res_cfg, "moment_center_semantic", None))
    semantic_txt = str(semantic) if semantic is not None else "unknown"
    if semantic_txt not in ("CG", "reference", "other", "unknown"):
        semantic_txt = "unknown"
    explicit_x_cg = _finite(raw.get("x_cg_m"))
    if explicit_x_cg is not None:
        x_cg = explicit_x_cg
        if semantic_txt == "unknown":
            semantic_txt = "CG"
    else:
        x_cg = center[0] if (semantic_txt == "CG" and center is not None) else None
    explicit_x_ref = _finite(raw.get("x_ref_m", raw.get("x_ref_cal")))
    x_ref = explicit_x_ref if explicit_x_ref is not None else (
        center[0] if center is not None else None)

    def axis(letter: Any, default: str) -> str:
        t = str(letter or default).strip().lower()
        return "+" + t.upper() if t in ("x", "y", "z") else default.upper()

    lift = axis(raw.get("lift_axis"), "y")
    drag = axis(raw.get("drag_axis"), "x")
    moment = axis(raw.get("moment_axis"), "z")
    v = physics.get("velocity_m_s")
    rho = physics.get("density_kg_m3")
    q_inf = (0.5 * float(rho) * float(v) * float(v)
             if v is not None and rho is not None else None)
    return {
        "S_ref_m2": area,
        "d_ref_m": length,
        # legacy aliases (null when unavailable; never defaulted to 1.0/0.0)
        "S_ref": area,
        "L_ref_moment": length,
        "x_ref_cal": _finite(raw.get("x_ref_cal")),
        "moment_center": center,
        "moment_center_semantic": semantic_txt,
        "x_cg_m": x_cg,
        "x_ref_m": x_ref,
        "axes": {
            "body_x_aft": "+X",
            "normal": "+Y",
            "side": "+Z",
            "lift": lift,
            "drag": drag,
            "pitch_moment": moment,
            "alpha_plane": "XY" if lift == "+Y" and drag == "+X" else f"{drag[1:]}-{lift[1:]}",
        },
        "sign": {
            "normal_positive": "+Y",
            "pitch_moment_positive": "pending_sign_confirmation",
            "moment_positive_means": "not_confirmed",
            "sign_status": "pending",
        },
        "units": {"S_ref": "m^2", "d_ref": "m", "moment_center": "m"},
        "q_inf_pa": q_inf,
        "coordinate_system": "solver_xyz",
    }


def _physics_caveats(physics: Mapping[str, Any], ref: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if physics.get("mach") is None or physics.get("alpha_deg") is None:
        out.append({
            "id": "conditions_incomplete", "severity": "warning",
            "message": "mach/alpha could not both be read from an applied farfield spec; unknown values kept null",
        })
    if physics.get("beta_deg") is None:
        out.append({
            "id": "beta_not_modeled", "severity": "info",
            "message": "sideslip beta is not modeled by the current solver configuration",
        })
    if physics.get("spin") is None:
        out.append({
            "id": "spin_not_recorded", "severity": "info",
            "message": "spin rate was not declared/recorded; kept null (not defaulted to zero)",
        })
    if not (ref.get("S_ref_m2") is not None and ref.get("d_ref_m") is not None
            and physics.get("velocity_m_s") is not None
            and physics.get("density_kg_m3") is not None):
        out.append({
            "id": "reference_missing", "severity": "warning",
            "message": "reference velocity/density/area/length incomplete; coefficients/q_inf may be null",
        })
    return out


def _clean_series(series: Any) -> Tuple[Dict[str, List[Optional[float]]], Dict[str, List[float]], List[str]]:
    """Return (JSON-safe series, finite-only raw series, nonfinite equations)."""
    safe: Dict[str, List[Optional[float]]] = {}
    raw: Dict[str, List[float]] = {}
    nonfinite: List[str] = []
    if not isinstance(series, Mapping):
        return safe, raw, nonfinite
    for eq, vals in series.items():
        if not isinstance(vals, (list, tuple)) or not vals:
            continue
        clean_vals: List[Optional[float]] = []
        raw_vals: List[float] = []
        bad = False
        for v in vals:
            f = _finite(v)
            if f is None:
                bad = True
                clean_vals.append(None)
            else:
                clean_vals.append(f)
                raw_vals.append(f)
        safe[str(eq)] = clean_vals
        raw[str(eq)] = raw_vals
        if bad:
            nonfinite.append(str(eq))
    return safe, raw, nonfinite


def _has_residual_evidence(series: Any) -> bool:
    """True only for a non-empty residual mapping carrying >=1 finite number.

    ``_clean_series`` returns dictionaries (``{}`` when absent), never None.
    Completeness checks must use this substantive evidence test rather than an
    identity check on the container.
    """
    if not isinstance(series, Mapping):
        return False
    for vals in series.values():
        if not isinstance(vals, (list, tuple)):
            continue
        for v in vals:
            if (isinstance(v, (int, float)) and not isinstance(v, bool)
                    and _finite(v) is not None):
                return True
    return False


def _build_convergence(cfg: Any, raw_series: Mapping[str, List[float]],
                       nonfinite: List[str], source: str,
                       claimed: Any) -> Tuple[Dict[str, Any], bool]:
    """Compute a conservative verdict; never use a convergence claim as proof."""
    try:
        from cfdautopipe import convergence as _conv

        default_window = int(getattr(_conv, "DEFAULT_WINDOW", 10))
    except Exception:  # noqa: BLE001
        default_window = 10
    conv_cfg = _attr(_attr(cfg, "solve", None), "convergence", None) or {}
    raw_thr = conv_cfg.get("residuals") if isinstance(conv_cfg, Mapping) else None
    thr = _finite(raw_thr)
    if thr is not None and thr <= 0:
        thr = None
    thr_source = "cfg.solve.convergence.residuals" if thr is not None else "unconfigured"
    window = default_window
    reason: List[str] = []
    evidence: Dict[str, Any] = {
        "claimed_converged": claimed if isinstance(claimed, bool) else None,
        "arithmetic_converged": None,
        "marker_conflict": False,
        "residual_source": source,
    }
    samples = (min(len(v) for v in raw_series.values()) if raw_series else 0)
    max_last = None
    if raw_series and not nonfinite:
        try:
            max_last = max(max(v) for v in raw_series.values() if v)
        except ValueError:
            max_last = None

    if nonfinite:
        state, severity = "not_converged", "major"
        reason = [f"non-finite residual in equation(s): {', '.join(nonfinite)}"]
        evidence.update({"nonfinite_equations": list(nonfinite),
                         "arithmetic_converged": False})
        max_last = None
    elif not raw_series:
        state, severity = "insufficient", "minor"
        reason = ["no residual data (insufficient, not converged)"]
        samples = 0
    elif thr is None:
        state, severity = "insufficient", "minor"
        reason = ["residual threshold not configured; convergence not asserted"]
    else:
        # Reuse the existing residual judgement with the configured threshold.
        # It is never allowed to fall back to an invented 1e-3 default here.
        used = False
        try:
            from cfdautopipe import convergence as _conv

            if abs(float(_conv._threshold(cfg)[0]) - float(thr)) < 1e-30:
                v = _conv.assess_steady(raw_series, cfg=cfg,
                                        source=source if source in ("monitors", "transcript") else "transcript")
                state, severity = v.state, v.severity
                reason = list(v.reasons)
                evidence.update(_jsonable(v.evidence))
                evidence["threshold"] = float(thr)
                evidence["threshold_source"] = thr_source
                if "samples" in evidence and isinstance(evidence["samples"], int):
                    samples = int(evidence["samples"])
                if "residual_max_last" in evidence:
                    max_last = _finite(evidence["residual_max_last"])
                window = int(evidence.get("plateau_window", window) or window)
                used = True
        except Exception:  # noqa: BLE001
            used = False
        if not used:
            finite_ok = all(v for v in raw_series.values())
            if not finite_ok or max_last is None:
                state, severity = "not_converged", "major"
                reason = ["residual data invalid"]
            elif max_last >= float(thr):
                state, severity = "not_converged", "major"
                reason = [f"residual_max_last {max_last:.6g} >= threshold {float(thr):.6g}"]
            elif samples < 20:
                state, severity = "insufficient", "minor"
                reason = [f"insufficient samples: {samples} < 20"]
            else:
                state, severity = "converged", "ok"
                reason = []
        # assess_steady uses threshold; preserve our explicit canonical fields.
        # "insufficient" means arithmetic could not judge -> None (not False),
        # so it must not be mislabelled as a marker conflict.
        evidence["threshold_source"] = thr_source
        arithmetic = (True if (state == "converged" and severity == "ok")
                      else False if state == "not_converged" else None)
        evidence["arithmetic_converged"] = arithmetic
        if arithmetic:
            evidence["residual_max_last"] = max_last

    arithmetic_final = evidence.get("arithmetic_converged")
    conflict = (isinstance(claimed, bool) and isinstance(arithmetic_final, bool)
                and bool(claimed) != bool(arithmetic_final))
    evidence["marker_conflict"] = bool(conflict)
    if conflict:
        reason.append(
            f"convergence marker ({claimed}) conflicts with residual arithmetic "
            f"({arithmetic_final}); conservative not_converged recorded")
        state, severity = "not_converged", "major"

    conv = {
        "state": state,
        "severity": severity,
        "threshold": float(thr) if thr is not None else None,
        "threshold_source": thr_source,
        "residual_max_last": max_last,
        "samples": int(samples) if samples is not None else 0,
        "window": int(window) if window is not None else None,
        "reasons": list(reason),
        "evidence": _jsonable(evidence),
        "source": source if source in ("monitors", "transcript", "file", "none") else "none",
    }
    # Re-validate the single mapping: converged is derived only from state/severity.
    converged = converged_from(conv)
    if conv["state"] == "insufficient":
        converged = False
    return conv, bool(converged)


def _artifact_role(path: str, cfg: Any) -> str:
    low = str(path).replace("\\", "/").lower()
    name = _attr(cfg, "name", "") or ""
    base = Path(str(path)).name.lower()
    if low.endswith(("_residuals.meta.json",)):
        return "residuals_meta"
    if base.endswith("_residuals.json"):
        return "residuals"
    if base.endswith("_forces.txt"):
        return "forces"
    if base.endswith("_moments.txt"):
        return "moments"
    if base.endswith("_yplus.txt"):
        return "yplus"
    if low.endswith((".cas", ".cas.h5", ".cas.gz", ".msh", ".msh.h5", ".msh.gz")):
        return "case"
    if low.endswith((".yaml", ".yml")):
        return "input_yaml"
    if low.endswith(".vtp"):
        return "data"
    if low.endswith(".png"):
        return "contour_png"
    if "pressure" in base and low.endswith(".csv"):
        return "pressure_csv"
    if low.endswith(".docx") or low.endswith(".md"):
        return "report"
    if low.endswith(".log"):
        return "log"
    if low.endswith(".events.jsonl"):
        return "events"
    if low.endswith(("_results.json", "_result_snapshot.json")):
        return "results"
    if base.endswith(".dat.h5") or low.endswith(".dat"):
        return "data"
    if str(name) and base.startswith(str(name).lower() + "."):
        return "artifact"
    return "artifact"


def _artifact_list(cfg: Any, result: Mapping[str, Any], extra_paths: List[str]) -> List[Dict[str, Any]]:
    out_dir = Path(str(_attr(cfg, "output_dir", "output") or "output"))
    name = str(_attr(cfg, "name", "case") or "case")
    candidates: List[str] = []
    raw_files = result.get("files") if isinstance(result, Mapping) else None
    if isinstance(raw_files, (list, tuple)):
        candidates.extend(str(x) for x in raw_files if x)
    candidates.extend(str(x) for x in extra_paths if x)
    for cand in (
        str(_attr(cfg, "case_file", None)) if _attr(cfg, "case_file", None) else "",
        _attr(_attr(cfg, "geometry", None), "file", "") or "",
        getattr(cfg, "_source_yaml_path", None) or "",
        str(out_dir / f"{name}_forces.txt"),
        str(out_dir / f"{name}_moments.txt"),
        str(out_dir / f"{name}_yplus.txt"),
        str(out_dir / f"{name}_residuals.json"),
        str(out_dir / f"{name}_residuals.meta.json"),
        str(out_dir / f"{name}.log"),
        str(out_dir / f"{name}.events.jsonl"),
    ):
        if cand:
            candidates.append(cand)
    seen = set()
    entries: List[Dict[str, Any]] = []
    for raw in candidates:
        p = Path(str(raw))
        try:
            key = str(p.resolve()) if p.exists() else str(p)
        except OSError:
            key = str(p)
        if key in seen:
            continue
        seen.add(key)
        exists = p.is_file()
        size = None
        if exists:
            try:
                size = int(p.stat().st_size)
            except OSError:
                exists = False
        entries.append({
            "role": _artifact_role(str(raw), cfg),
            "path": str(p),
            "bytes": size,
            "sha256": _sha256_file(p) if exists else None,
            "exists": bool(exists),
        })
    return entries


def _run_status_and_stage(result: Mapping[str, Any]) -> Tuple[str, str]:
    if result.get("success") is True:
        return "success", "complete"
    raw = str(result.get("status") or "")
    if raw in ("bad_config", "facet_geometry"):
        return ("bad_config" if raw == "bad_config" else "failed"), "validate"
    if raw in ("need_mesh_route", "mesh_failed"):
        return ("need_mesh_route" if raw == "need_mesh_route" else "failed"), "mesh"
    if raw == "busy":
        return "busy", "validate"
    if raw == "need_install":
        return "failed", "solve"
    if result.get("cancelled") or raw == "cancelled":
        return "cancelled", "solve"
    if result.get("timeout") or raw in ("timeout", "solve_timeout"):
        return "timeout", "solve"
    if raw == "error" or result.get("errored"):
        return ("error" if raw == "error" else "failed"), "solve"
    return "failed", "solve"


def build_result_snapshot(
    cfg: Any,
    *,
    result: Mapping[str, Any],
    run_id: Optional[str] = None,
    status: Optional[str] = None,
    stage: Optional[str] = None,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    wall_time_s: Optional[float] = None,
    forces: Optional[Mapping[str, Any]] = None,
    moments: Optional[Mapping[str, Any]] = None,
    res_meta: Optional[Mapping[str, Any]] = None,
    residual_series: Optional[Mapping[str, Any]] = None,
    yaml_path: Optional[str] = None,
    log_path: Optional[str] = None,
    events_path: Optional[str] = None,
    provenance_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the minimal v2 snapshot from real solver/config/artifact data."""
    now = now_iso()
    result = result if isinstance(result, Mapping) else {"success": False,
                                                        "message": str(result)}
    success = bool(result.get("success"))
    inferred_status, inferred_stage = _run_status_and_stage(result)
    run_status = status or inferred_status
    run_stage = stage or inferred_stage
    if run_status not in VALID_RUN_STATUSES:
        run_status = "error"
    out_dir = Path(str(_attr(cfg, "output_dir", "output") or "output"))
    name = str(_attr(cfg, "name", "case") or "case")
    cfg_dict, cfg_serializer = _config_dict(cfg)
    try:
        from cfdautopipe.solver_backend import is_simulated_result

        simulated = bool(is_simulated_result(result))
    except Exception:  # noqa: BLE001
        simulated = False
    if not simulated and str(getattr(cfg, "_cfa_solver_backend", "") or "").lower() == "fake":
        simulated = True
    scenario = (str(result.get("scenario") or result.get("fake_scenario")
                    or getattr(cfg, "_cfa_fake_scenario", "") or "")
                or None)
    if simulated and not scenario:
        scenario = "steady_converge"

    # ----- identity / input / model --------------------------------------
    geometry_file = _attr(_attr(cfg, "geometry", None), "file", "") or None
    case_file = _attr(cfg, "case_file", None) or None
    gpath = Path(str(geometry_file)) if geometry_file else None
    cpath = Path(str(case_file)) if case_file else None
    g_exists = bool(gpath and gpath.is_file())
    c_exists = bool(cpath and cpath.is_file())
    geometry_sha = _sha256_file(gpath) if g_exists else None
    case_sha = _sha256_file(cpath) if c_exists else None
    mesh_file = None
    mesh_sha = None
    grid_id = "unrecorded"
    if cpath is not None and cpath.name.lower().endswith((".msh", ".msh.h5", ".msh.gz")):
        mesh_file = str(cpath)
        mesh_sha = case_sha
    if c_exists and case_sha and cpath is not None and cpath.name.lower().endswith(
            (".cas", ".cas.h5", ".cas.gz", ".msh", ".msh.h5", ".msh.gz")):
        grid_id = f"{cpath.name}:{case_sha[:12]}"
    geometry_hash = None
    if g_exists:
        try:
            from cfdautopipe import history

            geometry_hash = history.geometry_hash(
                str(gpath), str(_attr(_attr(cfg, "geometry", None), "units", "") or ""))
        except Exception:  # noqa: BLE001
            geometry_hash = None
    input_yaml = yaml_path or getattr(cfg, "_source_yaml_path", None) or None
    yaml_sha = _sha256_file(input_yaml) if input_yaml else None
    yaml_exists = bool(input_yaml and Path(str(input_yaml)).is_file())
    model = {
        "geometry_file": str(geometry_file) if geometry_file else None,
        "geometry_sha256": geometry_sha,
        "case_file": str(case_file) if case_file else None,
        "case_sha256": case_sha,
        "mesh_file": mesh_file,
        "mesh_sha256": mesh_sha,
        "grid_id": grid_id,
        "geometry_hash": geometry_hash,
        "units": _attr(_attr(cfg, "geometry", None), "units", None),
        "coordinate_system": "solver_xyz",
    }
    input_block = {
        "yaml_path": str(input_yaml) if input_yaml else None,
        "yaml_sha256": yaml_sha,
        "config": cfg_dict,
    }
    run_block = {
        "run_id": str(run_id or getattr(cfg, "_cfa_run_id", None) or f"run-{int(time.time() * 1000)}"),
        "status": run_status,
        "stage": run_stage,
        "started_at": started_at or now,
        "finished_at": finished_at or now,
        "wall_time_s": _finite(wall_time_s) if wall_time_s is not None else _finite(result.get("wall_time_s")),
        "message": str(result.get("message", "") or ""),
        "log_path": str(log_path) if log_path and Path(str(log_path)).is_file() else (
            str(out_dir / f"{name}.log") if (out_dir / f"{name}.log").is_file() else None),
        "events_path": str(events_path) if events_path and Path(str(events_path)).is_file() else (
            str(out_dir / f"{name}.events.jsonl") if (out_dir / f"{name}.events.jsonl").is_file() else None),
    }
    raw_status = result.get("status")
    if raw_status is not None:
        run_block["result_status"] = str(raw_status)

    # ----- solver / physics / reference ----------------------------------
    fluid = _attr(cfg, "fluid", None)
    solver_cfg = _attr(cfg, "solve", None)
    parallel = _finite(_attr(solver_cfg, "parallel", None))
    boundaries = _attr(_attr(cfg, "boundary", None), "boundaries", None) or {}
    b_summary: Dict[str, Any] = {}
    if isinstance(boundaries, Mapping):
        types: Dict[str, int] = {}
        for b in boundaries.values():
            if isinstance(b, Mapping):
                t = str(b.get("type", "unknown"))
                types[t] = types.get(t, 0) + 1
        b_summary = {"configured": len(boundaries), "types": types,
                     "use_case_bcs": bool(_attr(_attr(cfg, "boundary", None),
                                               "use_case_bcs", False))}
    solver = {
        "code": "fluent",
        "version": "fake-dev" if simulated else (str(_attr(cfg, "_solver_version", None))
                    if _attr(cfg, "_solver_version", None) is not None else None),
        "turbulence_model": str(_attr(fluid, "viscosity_model", None)) if _attr(fluid, "viscosity_model", None) else None,
        "model": str(_attr(fluid, "model", None)) if _attr(fluid, "model", None) else None,
        "time": str(_attr(fluid, "time", None)) if _attr(fluid, "time", None) else None,
        "energy": bool(_attr(fluid, "energy", False)),
        "parallel": int(parallel) if parallel is not None and parallel > 0 else None,
        "boundary_summary": b_summary,
    }
    if simulated:
        solver["simulated"] = True
    physics = _farfield_physics(cfg)
    reference = _reference_block(cfg, physics)

    # ----- forces / moments ----------------------------------------------
    forces_block: Optional[Dict[str, Any]] = None
    wind_xy: Optional[List[float]] = None
    if isinstance(forces, Mapping):
        net_total = _vec(forces.get("net_total"))
        net_p = _vec(forces.get("net_pressure"))
        net_v = _vec(forces.get("net_viscous"))
        flow_dir = _vec(forces.get("flow_direction"), 2) if isinstance(forces.get("flow_direction"), (list, tuple)) else None
        if flow_dir is None:
            pdir = physics.get("flow_direction")
            if isinstance(pdir, (list, tuple)) and len(pdir) >= 2:
                flow_dir = _vec(pdir, 2)
        if flow_dir is not None:
            norm = math.sqrt(flow_dir[0] ** 2 + flow_dir[1] ** 2)
            if norm > 0:
                wind_xy = [flow_dir[0] / norm, flow_dir[1] / norm]
        wind = None
        if net_total is not None and wind_xy is not None:
            fx, fy = wind_xy
            wind = {
                "drag": net_total[0] * fx + net_total[1] * fy,
                "lift": -net_total[0] * fy + net_total[1] * fx,
                "side": None,
            }
        per_zone = []
        raw_per = forces.get("per_zone")
        if isinstance(raw_per, Mapping):
            for zname, zdata in raw_per.items():
                if not isinstance(zdata, Mapping):
                    continue
                per_zone.append({
                    "zone": str(zname),
                    "matched_zone": zdata.get("matched_zone"),
                    "match": zdata.get("match"),
                    "pressure_N": _vec(zdata.get("pressure")),
                    "viscous_N": _vec(zdata.get("viscous")),
                    "total_N": _vec(zdata.get("total")),
                })
        forces_block = {
            "body_N": ({"Fx": net_total[0], "Fy": net_total[1], "Fz": net_total[2]}
                       if net_total is not None else None),
            "wind_N": wind,
            "pressure_N": net_p,
            "viscous_N": net_v,
            "per_zone": per_zone,
            "units": "N",
            "axes": {
                "body": "solver_xyz",
                "wind": "XY_flow_plane" if wind_xy is not None else None,
            },
            "flow_direction_xy": wind_xy,
            "forces_complete": bool(forces.get("forces_complete")),
        }
        for extra in ("method", "error", "missing_zones", "ambiguous_zones",
                      "zone_matches", "zones", "coefficient_axes"):
            if extra in forces:
                forces_block[extra] = _jsonable(forces.get(extra))
        if wind is not None:
            forces_block["wind_N"] = wind

    moments_block: Optional[Dict[str, Any]] = None
    if isinstance(moments, Mapping):
        mt = _vec(moments.get("net_total_moment"))
        mc = _vec(moments.get("net_total_moment_coeff"))
        center = _vec(moments.get("center")) or reference.get("moment_center")
        axis = _vec(moments.get("axis")) or None
        per_zone_m = []
        raw_pm = moments.get("per_zone")
        if isinstance(raw_pm, Mapping):
            for zname, zdata in raw_pm.items():
                if not isinstance(zdata, Mapping):
                    continue
                per_zone_m.append({
                    "zone": str(zname),
                    "total_moment_Nm": _vec(zdata.get("total_moment")),
                    "total_moment_coeff_solver_reported": _vec(zdata.get("total_moment_coeff")),
                    "matched_zone": zdata.get("matched_zone"),
                    "match": zdata.get("match"),
                })
        moments_block = {
            "body_Nm": ({"Mx": mt[0], "My": mt[1], "Mz": mt[2]} if mt is not None else None),
            "center_m": center,
            "center_semantic": reference.get("moment_center_semantic"),
            "axes": {"pitch_moment": axis},
            "coefficient_vector_solver_reported": mc,
            "per_zone": per_zone_m,
            "units": "N*m",
            "moments_complete": bool(moments.get("moments_complete")),
        }
        for extra in ("error", "missing_zones", "ambiguous_zones", "zones"):
            if extra in moments:
                moments_block[extra] = _jsonable(moments.get(extra))

    # ----- residuals / convergence ---------------------------------------
    res_dir = out_dir
    meta_path = res_dir / f"{name}_residuals.meta.json"
    series_path = res_dir / f"{name}_residuals.json"
    meta = dict(res_meta) if isinstance(res_meta, Mapping) else None
    if meta is None:
        disk_meta = _read_json_file(meta_path)
        meta = dict(disk_meta) if isinstance(disk_meta, Mapping) else {}
    disk_series = _read_json_file(series_path)
    raw_input_series: Any = residual_series
    if raw_input_series is None:
        if isinstance(disk_series, Mapping):
            raw_input_series = disk_series
        elif isinstance(meta.get("residuals"), Mapping):
            raw_input_series = meta.get("residuals")
    safe_series, raw_series, nonfinite = _clean_series(raw_input_series)
    source_raw = str(meta.get("source") or result.get("residual_source") or "")
    if source_raw not in ("transcript", "monitors", "file", "none"):
        source = source_raw if source_raw else ("file" if safe_series else "none")
    else:
        source = source_raw
    claimed = meta.get("converged") if isinstance(meta, Mapping) else None
    if not isinstance(claimed, bool):
        claimed = None
    conv_block, converged = _build_convergence(cfg, raw_series, nonfinite,
                                                source, claimed)
    residual_samples = (min(len(v) for v in safe_series.values())
                        if safe_series else None)
    residual_final = None
    if safe_series and not nonfinite:
        lasts = []
        for vals in safe_series.values():
            if vals and isinstance(vals[-1], (int, float)):
                lasts.append(float(vals[-1]))
        residual_final = max(lasts) if len(lasts) == len(safe_series) else None
    residuals_block = {
        "final": residual_final,
        "by_equation": _jsonable(safe_series) if safe_series else None,
        "samples": int(residual_samples) if residual_samples is not None else None,
        "window": conv_block.get("window"),
        "source": source,
        "files": {
            "series": str(series_path) if series_path.is_file() else None,
            "meta": str(meta_path) if meta_path.is_file() else None,
        },
        "meta": _jsonable(meta or {}),
    }
    if nonfinite:
        residuals_block["meta"] = dict(residuals_block["meta"])
        residuals_block["meta"]["nonfinite_equations"] = list(nonfinite)

    # iteration count: real residual series length first, never invented zero
    iterations: Optional[int] = None
    if safe_series:
        iterations = max(len(v) for v in safe_series.values())
    else:
        for key in ("iterations", "iterations_done"):
            raw_it = result.get(key)
            f = _finite(raw_it)
            if f is not None and f >= 0:
                iterations = int(f)
                break
        if iterations is None and isinstance(meta, Mapping):
            f = _finite(meta.get("iterations"))
            if f is not None and f >= 0:
                iterations = int(f)

    # ----- coefficients / stability --------------------------------------
    coefficients: Optional[Dict[str, Any]]
    if success:
        cl = _finite(forces.get("CL")) if isinstance(forces, Mapping) else None
        cd = _finite(forces.get("CD")) if isinstance(forces, Mapping) else None
        coefficients = {"CL": cl, "CD": cd, "CM": None}
    else:
        coefficients = None
    stability = {
        "schema_version": "1.0",
        "status": "NOT_RUN",
        "C_N": None,
        "C_m": None,
        "alpha_deg": physics.get("alpha_deg"),
        "delta_deg": None,
        "reference_cg": {
            "x_cg_m": reference.get("x_cg_m"),
            "x_ref_m": reference.get("x_ref_m"),
            "moment_center_semantic": reference.get("moment_center_semantic"),
        },
        "reference": {
            "S_ref_m2": reference.get("S_ref_m2"),
            "d_ref_m": reference.get("d_ref_m"),
        },
        "conventions": {
            "formula_version": "not_derived",
            "note": "raw solver snapshot does not derive stability/trim metrics",
        },
        "reasons": ["stability derived metrics are not computed by solver snapshot; see stability_result.json"],
        "caveats": [],
        "source": "solver_snapshot",
    }

    # ----- warnings / quality --------------------------------------------
    warnings: List[str] = []
    seen_warn = set()

    def add_warning(msg: Any) -> None:
        if isinstance(msg, str) and msg.strip():
            t = msg.strip()
            if t not in seen_warn:
                seen_warn.add(t)
                warnings.append(t)

    for key in ("summary_warnings", "warnings", "config_warnings",
                "mesh_warnings", "contour_failures"):
        raw = result.get(key)
        if isinstance(raw, (list, tuple)):
            for item in raw:
                add_warning(item)

    checks: List[Dict[str, Any]] = []
    caveats: List[Dict[str, Any]] = []
    seen_caveat = set()

    def add_check(cid: str, cstatus: str, message: str) -> None:
        checks.append({"id": cid, "status": cstatus, "message": message})

    def add_caveat(cid: str, severity: str, message: str) -> None:
        key = (cid, message)
        if key in seen_caveat:
            return
        seen_caveat.add(key)
        caveats.append({"id": cid, "severity": severity, "message": message})

    if not success:
        add_caveat("run_not_successful", "error",
                   f"run status={run_status}: {run_block['message'] or 'failed'}")
    if simulated:
        add_caveat("simulated_run", "major",
                   "模拟运行（非真实求解）：backend=fake"
                   + (f" scenario={scenario}" if scenario else "")
                   + "；结果仅用于开发/测试，不可作为验证结果")
    for item in _physics_caveats(physics, reference):
        add_caveat(item["id"], item["severity"], item["message"])
    if grid_id == "unrecorded":
        add_caveat("grid_id_unrecorded", "warning",
                   "grid_id could not be established from a real mesh file/hash; kept 'unrecorded'")
    if not yaml_exists:
        add_caveat("input_yaml_not_recorded", "info",
                   "loaded YAML source path/hash was not available on this config instance")
    if solver.get("version") is None:
        add_caveat("solver_version_not_recorded", "info",
                   "actual Fluent solver version was not recorded in this run result")
    if cfg_dict is None:
        add_caveat("input_config_unserializable", "warning",
                   "config could not be serialized to the canonical plain dict")

    if forces_block is None:
        add_check("forces", "NOT_RUN" if not success else "WARN",
                  "forces block was not available for this run")
        if success:
            add_caveat("forces_missing", "warning",
                       "success result has no forces data; forces_complete=false")
    else:
        missing_zones = forces_block.get("missing_zones") or []
        complete = bool(forces_block.get("forces_complete")) and not missing_zones
        if complete:
            add_check("forces", "PASS", "forces extracted")
        else:
            add_check("forces", "WARN",
                      f"forces incomplete: {forces_block.get('error') or 'partial/missing zones'}")
            add_caveat("forces_incomplete", "warning",
                       f"forces incomplete: {forces_block.get('error') or 'missing/ambiguous wall zones'}")
    if moments_block is None:
        configured_moments = bool(_attr(_attr(cfg, "results", None), "moments", None))
        if configured_moments and success:
            add_check("moments", "WARN", "moments configured but not extracted")
            add_caveat("moments_missing", "warning",
                       "moments were configured but no complete moments data was extracted")
        else:
            add_check("moments", "NOT_RUN", "moments were not configured/not extracted")
    else:
        missing_zones_m = moments_block.get("missing_zones") or []
        if moments_block.get("moments_complete") and not missing_zones_m:
            add_check("moments", "PASS", "moments extracted")
        else:
            add_check("moments", "WARN",
                      f"moments incomplete: {moments_block.get('error') or 'partial/missing zones'}")
            add_caveat("moments_missing", "warning",
                       f"moments incomplete: {moments_block.get('error') or 'partial/missing zones'}")

    reference_complete = bool(
        reference.get("S_ref_m2") is not None and reference.get("d_ref_m") is not None
        and physics.get("velocity_m_s") is not None
        and physics.get("density_kg_m3") is not None)
    if reference_complete:
        add_check("reference", "PASS", "reference values recorded")
    else:
        add_check("reference", "WARN" if success else "NOT_RUN",
                  "reference velocity/density/area/length incomplete; dependent outputs stay null")

    if not success:
        # failed runs do not get a convergence PASS; show whether any evidence existed
        if conv_block.get("state") == "not_converged":
            add_check("convergence", "FAIL",
                      "run failed and residual evidence is not converged")
        elif nonfinite:
            add_check("convergence", "FAIL", "non-finite residual evidence")
        else:
            add_check("convergence", "NOT_RUN",
                      "run failed before a convergence verdict was available")
        if conv_block.get("evidence", {}).get("marker_conflict"):
            add_caveat("convergence_marker_conflict", "error",
                       "convergence marker disagrees with residual arithmetic; conservative not_converged recorded")
        elif not converged and safe_series:
            add_caveat("not_strictly_converged", "major",
                       "残差未满足严格收敛判据；仅可作工程参考，不可当作验证级结果")
    elif conv_block.get("evidence", {}).get("marker_conflict"):
        add_check("convergence", "FAIL",
                  "convergence marker disagrees with residual arithmetic; conservative not_converged recorded")
        add_caveat("convergence_marker_conflict", "error",
                   "convergence marker disagrees with residual arithmetic; conservative not_converged recorded")
    elif converged:
        add_check("convergence", "PASS", "residual criterion met per configured convergence verdict")
        add_caveat("monitors_not_recorded", "info",
                   "trailing monitor stability evidence is not carried in this minimal snapshot")
    elif safe_series and conv_block.get("state") == "not_converged":
        add_check("convergence", "WARN",
                  "not strictly converged: residual criterion not met/evidence invalid")
        add_caveat("not_strictly_converged", "major",
                   "残差未严格收敛（或证据无效）；仅可作工程参考，不可当作验证级结果")
    else:
        add_check("convergence", "NOT_RUN",
                  "convergence not asserted: " + ("; ".join(conv_block.get("reasons") or []) or "insufficient evidence"))
        add_caveat("not_strictly_converged", "major",
                   "未获得严格收敛判定（阈值/样本/残差证据不足）；不得当作验证级结果")
        if claimed is True:
            add_caveat("convergence_claim_unverified", "warning",
                       "transcript claimed converged but arithmetic verdict is insufficient/unverified")
    if conv_block.get("state") == "insufficient" and safe_series and conv_block.get("evidence", {}).get("marker_conflict"):
        pass

    if safe_series:
        add_check("residuals", "PASS" if not nonfinite else "FAIL",
                  f"residual series present ({len(safe_series)} equations)")
    else:
        add_check("residuals", "NOT_RUN" if not success else "WARN",
                  "residual series not available (residual_source empty/not captured)")
        if success or result.get("residual_source") == "":
            add_caveat("residual_source_empty", "warning",
                       "transcript/file residual series was not available; no residual verdict fabricated")

    add_check("mass_flow", "NOT_RUN",
              "mass flow / mass conservation was not measured by this generic solver path")
    add_caveat("mass_flow_not_measured", "warning",
               "本路径未测量质量流量/质量守恒，未核验；不填守恒值 0")
    add_check("stability", "NOT_RUN",
              "stability/trim derived metrics are not computed by solver snapshot")
    add_caveat("stability_not_run", "info",
               "stability block is a NOT_RUN/null placeholder; see stability_result.json later")

    for key, cid, label in (
        ("mesh_warnings", "mesh_warnings", "mesh warnings"),
        ("config_warnings", "config_warnings", "config warnings"),
        ("contour_failures", "contour_failures", "contour export failures"),
    ):
        raw = result.get(key)
        if isinstance(raw, (list, tuple)) and raw:
            add_caveat(cid, "warning", f"{label}: " + "; ".join(str(x) for x in raw))
    raw_warn = result.get("warnings")
    if isinstance(raw_warn, (list, tuple)) and raw_warn:
        add_caveat("result_warnings", "warning",
                   "solver warnings: " + "; ".join(str(x) for x in raw_warn))
    if not success:
        pass  # run_not_successful already recorded

    forces_complete = bool(
        forces_block and forces_block.get("forces_complete")
        and not (forces_block.get("missing_zones") or []))
    moments_complete = bool(
        moments_block and moments_block.get("moments_complete")
        and not (moments_block.get("missing_zones") or []))
    if not success:
        quality_status = "FAIL"
    elif any(ch["status"] == "FAIL" for ch in checks) or any(
            c["severity"] == "error" for c in caveats):
        quality_status = "FAIL"
    elif (any(ch["status"] in ("WARN", "NOT_RUN") for ch in checks)
          or any(c["severity"] in ("warning", "major") for c in caveats)):
        quality_status = "WARN"
    else:
        quality_status = "PASS"

    has_residual_evidence = _has_residual_evidence(safe_series)
    if not success:
        completeness = "minimal"
    elif (not has_residual_evidence or forces_block is None
          or not cfg_dict):
        completeness = "partial"
    else:
        completeness = "complete"
    if completeness == "partial":
        add_caveat("snapshot_partial", "warning",
                   "success result lacks one or more full snapshot sections (residual series/forces/config)")
        if quality_status == "PASS":
            quality_status = "WARN"

    quality = {
        "status": quality_status,
        "checks": checks,
        "caveats": caveats,
        "forces_complete": forces_complete,
        "moments_complete": moments_complete,
        "mass_flow": {
            "status": "NOT_RUN",
            "relative_imbalance": None,
            "imbalance_abs_kg_s": None,
            "threshold": None,
            "evidence_path": None,
            "note": "generic solver snapshot does not measure mass flow; value is NOT_RUN/null, not zero",
        },
        "snapshot_completeness": completeness,
    }

    artifact_extra: List[str] = []
    for p in (geometry_file, case_file, input_yaml, log_path, events_path):
        if p:
            artifact_extra.append(str(p))
    artifacts = _artifact_list(cfg, result, artifact_extra)

    created_at = now
    _fluid_time = str(_attr(getattr(cfg, "fluid", None), "time", "") or "").lower()
    analysis_type = (ANALYSIS_TYPE_TRANSIENT if _fluid_time == "transient"
                     else ANALYSIS_TYPE)
    snapshot: Dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "domain": "cfd",
        "analysis_type": analysis_type,
        "run": run_block,
        "case": {
            "case_id": name,
            "name": name,
            "output_dir": str(out_dir),
            "study": None,
        },
        "model": model,
        "input": input_block,
        "solver": solver,
        "physics": physics,
        "reference": reference,
        "coefficients": coefficients,
        "stability": stability,
        "forces": forces_block,
        "moments": moments_block,
        "residuals": residuals_block,
        "convergence": conv_block,
        "converged": bool(converged),
        "convergence_claimed": claimed,
        "iterations": iterations,
        "wall_time_s": _finite(wall_time_s) if wall_time_s is not None else (
            _finite(result.get("wall_time_s"))),
        "artifacts": artifacts,
        "warnings": warnings,
        "quality": quality,
        "created_at": created_at,
        "provenance": {
            "producer": "cfdautopipe.run_snapshot",
            "builder_version": "0.1",
            "source": provenance_source or "service.solve",
            "config_serializer": cfg_serializer,
            "legacy_aliases": True,
            **({"backend": "fake", "simulated": True,
                **({"scenario": scenario} if scenario else {})} if simulated else {}),
            "notes": [
                "raw solver snapshot; stability/metrics are NOT_RUN/null placeholders",
                "unknown conditions/values are null; no zero fallback or synthetic values",
            ] + (["SIMULATED RUN: fake backend, not a real CFD solve; not valid for verification"]
                 if simulated else []),
        },
        # legacy flat aliases (kept for readers that still look at the flat shape)
        "case_id": name,
        "grid_id": grid_id,
        "mach": physics.get("mach"),
        "alpha_deg": physics.get("alpha_deg"),
        "spin": physics.get("spin"),
        "geometry_hash": geometry_hash,
    }
    if simulated:
        snapshot["simulated"] = True
        snapshot["backend"] = "fake"
        if scenario:
            snapshot["scenario"] = scenario
    validate_snapshot(snapshot)
    return snapshot


def validate_snapshot(snapshot: Mapping[str, Any]) -> None:
    """Validate a nested v2 snapshot; raise :class:`SnapshotError` on issues."""
    if not isinstance(snapshot, Mapping):
        raise SnapshotError("snapshot must be a JSON object")
    missing = [k for k in _REQUIRED_TOP if k not in snapshot]
    if missing:
        raise SnapshotError(f"snapshot missing required field(s): {missing}")
    if snapshot.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise SnapshotError(
            f"snapshot schema_version must be {SNAPSHOT_SCHEMA_VERSION!r}, "
            f"got {snapshot.get('schema_version')!r}")
    if snapshot.get("domain") != "cfd":
        raise SnapshotError(f"unsupported snapshot domain: {snapshot.get('domain')!r}")
    if not isinstance(snapshot.get("analysis_type"), str) or not snapshot["analysis_type"]:
        raise SnapshotError("snapshot analysis_type must be a non-empty string")

    run = snapshot.get("run")
    if not isinstance(run, Mapping):
        raise SnapshotError("snapshot.run must be an object")
    for k in ("run_id", "status", "stage", "started_at", "finished_at",
              "wall_time_s", "message", "log_path", "events_path"):
        if k not in run:
            raise SnapshotError(f"snapshot.run missing field {k!r}")
    if not isinstance(run.get("run_id"), str) or not run["run_id"]:
        raise SnapshotError("snapshot.run.run_id must be a non-empty string")
    if run.get("status") not in VALID_RUN_STATUSES:
        raise SnapshotError(f"bad snapshot.run.status: {run.get('status')!r}")
    if not isinstance(run.get("stage"), str) or not run["stage"]:
        raise SnapshotError("snapshot.run.stage must be a non-empty string")
    if run.get("wall_time_s") is not None and _finite(run.get("wall_time_s")) is None:
        raise SnapshotError("snapshot.run.wall_time_s must be a finite number or null")
    if run.get("wall_time_s") is not None and float(run["wall_time_s"]) < 0:
        raise SnapshotError("snapshot.run.wall_time_s must be >= 0")

    case = snapshot.get("case")
    if not isinstance(case, Mapping) or "case_id" not in case or "name" not in case:
        raise SnapshotError("snapshot.case must contain case_id/name")
    if "study" not in case:
        raise SnapshotError("snapshot.case missing field 'study'")
    model = snapshot.get("model")
    if not isinstance(model, Mapping):
        raise SnapshotError("snapshot.model must be an object")
    for k in ("geometry_file", "geometry_sha256", "case_file", "case_sha256",
              "mesh_file", "mesh_sha256", "grid_id", "geometry_hash", "units",
              "coordinate_system"):
        if k not in model:
            raise SnapshotError(f"snapshot.model missing field {k!r}")
    if not isinstance(model.get("grid_id"), str) or not model["grid_id"]:
        raise SnapshotError("snapshot.model.grid_id must be a non-empty string")
    input_block = snapshot.get("input")
    if not isinstance(input_block, Mapping):
        raise SnapshotError("snapshot.input must be an object")
    for k in ("yaml_path", "yaml_sha256", "config"):
        if k not in input_block:
            raise SnapshotError(f"snapshot.input missing field {k!r}")
    solver = snapshot.get("solver")
    if not isinstance(solver, Mapping):
        raise SnapshotError("snapshot.solver must be an object")
    for k in ("code", "version", "turbulence_model", "model", "time",
              "energy", "parallel", "boundary_summary"):
        if k not in solver:
            raise SnapshotError(f"snapshot.solver missing field {k!r}")
    if not isinstance(solver.get("code"), str) or not solver["code"]:
        raise SnapshotError("snapshot.solver.code must be a non-empty string")

    physics = snapshot.get("physics")
    if not isinstance(physics, Mapping):
        raise SnapshotError("snapshot.physics must be an object")
    for k in ("mach", "alpha_deg", "beta_deg", "spin", "velocity_m_s",
              "density_kg_m3", "static_temperature_k", "static_pressure_pa",
              "reynolds", "flow_direction", "direction_source"):
        if k not in physics:
            raise SnapshotError(f"snapshot.physics missing field {k!r}")
    for k in ("mach", "alpha_deg", "spin"):
        v = physics.get(k)
        if v is not None and _finite(v) is None:
            raise SnapshotError(f"snapshot.physics.{k} must be null or finite number")
    fd = physics.get("flow_direction")
    if fd is not None and _vec(fd) is None:
        raise SnapshotError("snapshot.physics.flow_direction must be null or 3 finite numbers")
    if not isinstance(physics.get("direction_source"), str) or not physics["direction_source"]:
        raise SnapshotError("snapshot.physics.direction_source must be a string")

    ref = snapshot.get("reference")
    if not isinstance(ref, Mapping):
        raise SnapshotError("snapshot.reference must be an object")
    for k in ("S_ref_m2", "d_ref_m", "moment_center", "moment_center_semantic",
              "x_cg_m", "x_ref_m", "axes", "sign", "units", "q_inf_pa",
              "coordinate_system"):
        if k not in ref:
            raise SnapshotError(f"snapshot.reference missing field {k!r}")
    for k in ("S_ref_m2", "d_ref_m", "q_inf_pa", "x_cg_m", "x_ref_m"):
        v = ref.get(k)
        if v is not None and _finite(v) is None:
            raise SnapshotError(f"snapshot.reference.{k} must be null or finite number")
    if ref.get("moment_center") is not None and _vec(ref.get("moment_center")) is None:
        raise SnapshotError("snapshot.reference.moment_center must be null or 3 finite numbers")

    stab = snapshot.get("stability")
    if not isinstance(stab, Mapping):
        raise SnapshotError("snapshot.stability must be an object")
    if stab.get("status") not in VALID_STABILITY_STATUSES:
        raise SnapshotError(f"bad snapshot.stability.status: {stab.get('status')!r}")
    for k in ("schema_version", "C_N", "C_m", "alpha_deg", "delta_deg",
              "reference_cg", "reference", "reasons", "caveats", "source"):
        if k not in stab:
            raise SnapshotError(f"snapshot.stability missing field {k!r}")
    for k in ("C_N", "C_m", "alpha_deg", "delta_deg"):
        v = stab.get(k)
        if v is not None and _finite(v) is None:
            raise SnapshotError(f"snapshot.stability.{k} must be null or finite number")
    if stab.get("status") == "NOT_RUN" and (stab.get("C_N") is not None or stab.get("C_m") is not None):
        raise SnapshotError("snapshot.stability NOT_RUN requires C_N and C_m to be null")
    if not isinstance(stab.get("reasons"), list) or not isinstance(stab.get("caveats"), list):
        raise SnapshotError("snapshot.stability reasons/caveats must be arrays")

    coeff = snapshot.get("coefficients")
    if coeff is not None:
        if not isinstance(coeff, Mapping):
            raise SnapshotError("snapshot.coefficients must be an object or null")
        for k in ("CL", "CD", "CM"):
            v = coeff.get(k)
            if v is not None and _finite(v) is None:
                raise SnapshotError(f"snapshot.coefficients.{k} must be null or finite number")

    for name, keys in (
        ("forces", ("body_N", "wind_N", "pressure_N", "viscous_N", "per_zone",
                    "units", "axes", "flow_direction_xy", "forces_complete")),
        ("moments", ("body_Nm", "center_m", "center_semantic", "axes",
                     "coefficient_vector_solver_reported", "per_zone", "units",
                     "moments_complete")),
    ):
        block = snapshot.get(name)
        if block is None:
            continue
        if not isinstance(block, Mapping):
            raise SnapshotError(f"snapshot.{name} must be an object or null")
        for k in keys:
            if k not in block:
                raise SnapshotError(f"snapshot.{name} missing field {k!r}")
        if not isinstance(block.get("per_zone"), list):
            raise SnapshotError(f"snapshot.{name}.per_zone must be an array")
        if name == "forces" and not isinstance(block.get("forces_complete"), bool):
            raise SnapshotError("snapshot.forces.forces_complete must be boolean")
        if name == "moments" and not isinstance(block.get("moments_complete"), bool):
            raise SnapshotError("snapshot.moments.moments_complete must be boolean")

    res = snapshot.get("residuals")
    if not isinstance(res, Mapping):
        raise SnapshotError("snapshot.residuals must be an object")
    for k in ("final", "by_equation", "samples", "window", "source", "files", "meta"):
        if k not in res:
            raise SnapshotError(f"snapshot.residuals missing field {k!r}")
    if res.get("final") is not None and _finite(res.get("final")) is None:
        raise SnapshotError("snapshot.residuals.final must be null or finite number")
    if res.get("by_equation") is not None and not isinstance(res.get("by_equation"), Mapping):
        raise SnapshotError("snapshot.residuals.by_equation must be an object or null")
    if res.get("samples") is not None and (
            isinstance(res.get("samples"), bool) or not isinstance(res.get("samples"), int)
            or res.get("samples") < 0):
        raise SnapshotError("snapshot.residuals.samples must be a non-negative integer or null")
    if res.get("window") is not None and (
            isinstance(res.get("window"), bool) or not isinstance(res.get("window"), int)
            or res.get("window") < 1):
        raise SnapshotError("snapshot.residuals.window must be a positive integer or null")

    conv = snapshot.get("convergence")
    if not isinstance(conv, Mapping):
        raise SnapshotError("snapshot.convergence must be an object")
    for k in ("state", "severity", "threshold", "threshold_source",
              "residual_max_last", "samples", "window", "reasons", "evidence"):
        if k not in conv:
            raise SnapshotError(f"snapshot.convergence missing field {k!r}")
    if conv.get("state") not in ("converged", "not_converged", "insufficient"):
        raise SnapshotError(f"bad snapshot.convergence.state: {conv.get('state')!r}")
    if conv.get("severity") not in ("ok", "minor", "major"):
        raise SnapshotError(f"bad snapshot.convergence.severity: {conv.get('severity')!r}")
    if conv.get("threshold") is not None:
        if _finite(conv.get("threshold")) is None or float(conv["threshold"]) <= 0:
            raise SnapshotError("snapshot.convergence.threshold must be positive finite number or null")
    if conv.get("residual_max_last") is not None:
        if _finite(conv.get("residual_max_last")) is None or float(conv["residual_max_last"]) < 0:
            raise SnapshotError("snapshot.convergence.residual_max_last must be non-negative finite or null")
    if conv.get("samples") is not None and (
            isinstance(conv.get("samples"), bool) or not isinstance(conv.get("samples"), int)
            or conv.get("samples") < 0):
        raise SnapshotError("snapshot.convergence.samples must be a non-negative integer or null")
    if conv.get("window") is not None and (
            isinstance(conv.get("window"), bool) or not isinstance(conv.get("window"), int)
            or conv.get("window") < 1):
        raise SnapshotError("snapshot.convergence.window must be positive integer or null")
    if not isinstance(conv.get("reasons"), list) or not isinstance(conv.get("evidence"), Mapping):
        raise SnapshotError("snapshot.convergence reasons/evidence have wrong type")
    if not isinstance(snapshot.get("converged"), bool):
        raise SnapshotError("snapshot.converged must be a boolean")
    # insufficient is conservative: never converged
    expected = (conv.get("state") == "converged" and conv.get("severity") == "ok")
    if bool(snapshot["converged"]) != expected:
        raise SnapshotError("snapshot.converged does not match convergence.state/severity")
    if "convergence_claimed" in snapshot and snapshot.get("convergence_claimed") not in (None, True, False):
        raise SnapshotError("snapshot.convergence_claimed must be boolean or null")

    it = snapshot.get("iterations")
    if it is not None and (isinstance(it, bool) or not isinstance(it, int) or it < 0):
        raise SnapshotError("snapshot.iterations must be non-negative integer or null")
    wt = snapshot.get("wall_time_s")
    if wt is not None and (_finite(wt) is None or float(wt) < 0):
        raise SnapshotError("snapshot.wall_time_s must be non-negative finite number or null")

    arts = snapshot.get("artifacts")
    if not isinstance(arts, list):
        raise SnapshotError("snapshot.artifacts must be an array (v2); legacy dict is normalized by reader")
    for a in arts:
        if not isinstance(a, Mapping):
            raise SnapshotError("snapshot.artifacts entries must be objects")
        for k in ("role", "path", "bytes", "sha256", "exists"):
            if k not in a:
                raise SnapshotError(f"snapshot artifact missing field {k!r}")
        if not isinstance(a.get("role"), str) or not isinstance(a.get("path"), str):
            raise SnapshotError("snapshot artifact role/path must be strings")
        if not isinstance(a.get("exists"), bool):
            raise SnapshotError("snapshot artifact exists must be boolean")

    q = snapshot.get("quality")
    if not isinstance(q, Mapping):
        raise SnapshotError("snapshot.quality must be an object")
    for k in ("status", "checks", "caveats", "forces_complete", "moments_complete",
              "mass_flow", "snapshot_completeness"):
        if k not in q:
            raise SnapshotError(f"snapshot.quality missing field {k!r}")
    if q.get("status") not in VALID_QUALITY_STATUSES:
        raise SnapshotError(f"bad snapshot.quality.status: {q.get('status')!r}")
    if q.get("snapshot_completeness") not in ("complete", "partial", "minimal"):
        raise SnapshotError(f"bad snapshot.quality.snapshot_completeness: {q.get('snapshot_completeness')!r}")
    if not isinstance(q.get("checks"), list) or not isinstance(q.get("caveats"), list):
        raise SnapshotError("snapshot.quality checks/caveats must be arrays")
    for c in q.get("checks") or []:
        if not isinstance(c, Mapping) or c.get("status") not in VALID_CHECK_STATUSES:
            raise SnapshotError("snapshot.quality.checks entries need valid status")
        if "id" not in c or "message" not in c:
            raise SnapshotError("snapshot.quality.checks entries need id/message")
    for c in q.get("caveats") or []:
        if not isinstance(c, Mapping) or c.get("severity") not in VALID_CAVEAT_SEVERITIES:
            raise SnapshotError("snapshot.quality.caveats entries need valid severity")
        if "id" not in c or "message" not in c:
            raise SnapshotError("snapshot.quality.caveats entries need id/message")
    mf = q.get("mass_flow")
    if not isinstance(mf, Mapping) or "status" not in mf:
        raise SnapshotError("snapshot.quality.mass_flow must be an object with status")
    if not isinstance(q.get("forces_complete"), bool) or not isinstance(q.get("moments_complete"), bool):
        raise SnapshotError("snapshot.quality forces_complete/moments_complete must be boolean")
    if q.get("snapshot_completeness") == "complete":
        # Consistency guard for the same empty-container class of bug:
        # "complete" requires a successful run, a forces section, serializable
        # config and substantive non-empty residual evidence.  Missing/empty
        # residual data must be marked partial, never complete by placeholder.
        if run.get("status") != "success":
            raise SnapshotError("snapshot completeness 'complete' requires run.status='success'")
        if snapshot.get("forces") is None:
            raise SnapshotError("snapshot completeness 'complete' requires a forces section")
        cfg_value = input_block.get("config") if isinstance(input_block, Mapping) else None
        if not cfg_value:
            raise SnapshotError("snapshot completeness 'complete' requires serialized input.config")
        if not _has_residual_evidence(res.get("by_equation")):
            raise SnapshotError(
                "snapshot completeness 'complete' requires non-empty finite residual evidence")
    if not isinstance(snapshot.get("created_at"), str) or not snapshot["created_at"]:
        raise SnapshotError("snapshot.created_at must be a non-empty string")
    if not isinstance(snapshot.get("warnings", []), list):
        raise SnapshotError("snapshot.warnings must be an array")
    if "simulated" in snapshot and not isinstance(snapshot.get("simulated"), bool):
        raise SnapshotError("snapshot.simulated must be a boolean when present")
    if "provenance" in snapshot and snapshot["provenance"] is not None and not isinstance(snapshot["provenance"], Mapping):
        raise SnapshotError("snapshot.provenance must be an object or null")


def _safe_token(value: Any) -> str:
    token = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("._")
    return token[:80] or f"run{int(time.time() * 1000)}"


def snapshot_path_for(cfg: Any, run_id: Optional[str] = None) -> Path:
    """Choose a non-existing path; never overwrite the fixed or user file."""
    out_dir = Path(str(_attr(cfg, "output_dir", "output") or "output"))
    name = str(_attr(cfg, "name", "case") or "case")
    base = out_dir / f"{name}{SNAPSHOT_SUFFIX}"
    if not base.exists() and not base.is_symlink():
        return base
    token = _safe_token(run_id or getattr(cfg, "_cfa_run_id", None) or int(time.time() * 1000))
    cand = out_dir / f"{name}_result_snapshot.{token}.json"
    n = 2
    while cand.exists() or cand.is_symlink():
        cand = out_dir / f"{name}_result_snapshot.{token}.{n}.json"
        n += 1
    return cand


def write_result_snapshot(cfg: Any, snapshot: Mapping[str, Any],
                          path: Optional[str | Path] = None) -> str:
    """Validate and atomically write a v2 snapshot; never overwrite a file."""
    validate_snapshot(snapshot)
    out_dir = Path(str(_attr(cfg, "output_dir", "output") or "output"))
    if path is not None:
        out = Path(path)
        if out.exists() or out.is_symlink():
            raise SnapshotWriteError(f"refusing to overwrite existing snapshot path: {out}")
    else:
        out = snapshot_path_for(cfg, snapshot.get("run", {}).get("run_id"))
    tmp_name = None
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(snapshot), ensure_ascii=False, indent=2) + "\n"
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(out.parent),
            prefix=f".{out.name}.", suffix=".tmp", delete=False,
        ) as fh:
            tmp_name = fh.name
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        if path is None and (out.exists() or out.is_symlink()):
            # Race-safe collision: pick another version rather than overwrite.
            raise FileExistsError(f"snapshot target appeared before publish: {out}")
        if path is not None and (out.exists() or out.is_symlink()):
            raise FileExistsError(f"refusing to overwrite existing snapshot path: {out}")
        os.replace(tmp_name, str(out))
        tmp_name = None
        return str(out)
    except SnapshotWriteError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SnapshotWriteError(f"failed to write result snapshot {out}: {exc}") from exc
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def write_run_snapshot(cfg: Any, result: Mapping[str, Any], *,
                       path: Optional[str | Path] = None,
                       **kwargs: Any) -> str:
    """Build + write a snapshot for one solver result; returns its file path."""
    snapshot = build_result_snapshot(cfg, result=result, **kwargs)
    return write_result_snapshot(cfg, snapshot, path=path)


def build_run_snapshot(cfg: Any, result: Mapping[str, Any], **kwargs: Any) -> Dict[str, Any]:
    """Alias with a run-oriented name (builder only, no disk write)."""
    return build_result_snapshot(cfg, result=result, **kwargs)


def _legacy_flat_view(payload: Mapping[str, Any], original_version: str) -> Dict[str, Any]:
    """Compatibility view of old flat completed payloads; never invents v2 data."""
    try:
        validate_payload(payload)
    except Exception as exc:  # noqa: BLE001
        raise SnapshotError(f"legacy flat results payload invalid: {exc}") from exc
    data: Dict[str, Any] = _jsonable(dict(payload))
    data["schema_version"] = SNAPSHOT_SCHEMA_VERSION
    data["legacy_schema_version"] = original_version
    data["snapshot_format"] = "legacy_flat"
    # original old artifacts is a role->path mapping; keep it and add a
    # compatibility list representation (existence checked, no hashes invented)
    old_artifacts = payload.get("artifacts")
    legacy_art_list: List[Dict[str, Any]] = []
    if isinstance(old_artifacts, Mapping):
        for role, raw_path in old_artifacts.items():
            p = Path(str(raw_path))
            exists = p.is_file()
            legacy_art_list.append({
                "role": str(role), "path": str(p),
                "bytes": int(p.stat().st_size) if exists else None,
                "sha256": None, "exists": bool(exists),
            })
        data["legacy_artifacts"] = dict(old_artifacts)
    data["artifacts"] = legacy_art_list
    for key in ("domain", "analysis_type", "run", "case", "model", "input",
                "physics", "stability", "forces", "moments", "created_at",
                "provenance"):
        data.setdefault(key, None)
    data["quality"] = {
        "status": "WARN",
        "checks": [],
        "caveats": [{
            "id": "legacy_flat_payload", "severity": "warning",
            "message": "legacy flat results payload; v2 snapshot sections are unavailable (no values invented)",
        }],
        "forces_complete": False,
        "moments_complete": False,
        "mass_flow": {
            "status": "NOT_RUN", "relative_imbalance": None,
            "imbalance_abs_kg_s": None, "threshold": None,
            "evidence_path": None, "note": "legacy flat payload carries no mass-flow evidence",
        },
        "snapshot_completeness": "minimal",
    }
    return data


def upgrade_legacy_v1(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Upgrade a legacy flat 1.0 payload into a marked compatibility view."""
    if not isinstance(payload, Mapping):
        raise SnapshotError("legacy payload must be a JSON object")
    return _legacy_flat_view(payload, "1.0")


def normalize_snapshot(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Version dispatch: v2 nested validated; legacy flat -> compat view."""
    if not isinstance(payload, Mapping):
        raise SnapshotError("snapshot payload must be a JSON object")
    version = payload.get("schema_version")
    if version == "1.0":
        return upgrade_legacy_v1(payload)
    if version != "2.0":
        raise SnapshotError(
            f"unsupported results snapshot schema_version: {version!r} "
            "(supported: '1.0' legacy, '2.0')")
    nested = any(k in payload for k in _NESTED_MARKERS)
    if not nested:
        # old hard-contract completed payload (flat, schema_version 2.0)
        return _legacy_flat_view(payload, "2.0")
    validate_snapshot(payload)
    return _jsonable(dict(payload))


def load_result_snapshot(path: str | Path) -> Dict[str, Any]:
    """Read + normalize a snapshot; raises :class:`SnapshotError` on bad input."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise SnapshotError(f"cannot read snapshot {p}: {exc}") from exc
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise SnapshotError(f"invalid JSON in snapshot {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise SnapshotError(f"snapshot {p} must contain a JSON object")
    return normalize_snapshot(data)


def try_load_result_snapshot(path: str | Path) -> Dict[str, Any]:
    """Non-raising wrapper: ``{"ok": bool, "snapshot": dict|None, "error": str}``."""
    try:
        snap = load_result_snapshot(path)
        return {"ok": True, "snapshot": snap, "error": ""}
    except SnapshotError as exc:
        return {"ok": False, "snapshot": None, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "snapshot": None, "error": f"{type(exc).__name__}: {exc}"}
