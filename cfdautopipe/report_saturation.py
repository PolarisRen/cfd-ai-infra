"""Read-only normalization of transient saturation statistics for reports.

This module is the single adapter between existing statistics/evidence JSON
files and the report pipeline.  It deliberately does **not** recompute any
statistics from force histories and does not decide a validation grade.  It
transcribes what the source files contain, keeps unavailable fields as
``None`` (rendered as ``NOT_RUN``), and records missing field names explicitly.

Supported inputs (mapping or path to JSON)
------------------------------------------
* ``cfdautopipe.report_saturation.v1`` canonical blocks (this module's output,
  also accepted as an already-normalized report input);
* cylinder Re=100 independent evidence with ``main_integer_cycle_window``
  (primary integer-cycle window, raw window sensitivity, residual summary,
  snapshot convergence subset, growth windows);
* combined statistics with ``windows`` + ``growth_5s_windows`` (partial
  fallback: window sensitivity/growth/continuity residual only unless a
  primary window is explicitly present);
* result snapshots (used only to enrich convergence/quality/mass-flow status);
* explicitly labelled non-solver diagnostics such as the added-mass offline
  sway results are recognised and refused as saturation evidence rather than
  being mislabelled as a saturated time history.

Public entry point: :func:`normalize_saturation`.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

REPORT_SATURATION_SCHEMA_VERSION = "1.0"
REPORT_SATURATION_SCHEMA = "cfdautopipe.report_saturation.v1"

VALID_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")


def _plain(value: Any) -> Any:
    """Return a JSON-safe deep copy (tuples become lists, non-JSON -> text)."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _int_or_none(value: Any) -> Optional[int]:
    f = _num(value)
    if f is None or not float(f).is_integer():
        return None
    return int(f)


def _text_or_none(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _first(src: Mapping[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in src and src.get(k) is not None:
            return src.get(k)
    return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, list) else []


# ---------------------------------------------------------------------------
# Piece normalizers (one per source format)
# ---------------------------------------------------------------------------

def _primary(src: Any) -> Dict[str, Any]:
    s = _mapping(src)
    if not s:
        return {}
    return {
        "t_from_s": _num(_first(s, "t_from_s", "t_from")),
        "t_to_s": _num(_first(s, "t_to_s", "t_to")),
        "sample_t_first_s": _num(_first(s, "sample_t_first_s", "first_sample_t_s")),
        "sample_t_last_s": _num(_first(s, "sample_t_last_s", "last_sample_t_s")),
        "n_samples": _int_or_none(_first(s, "n_samples", "n")),
        "n_cycles": _int_or_none(_first(s, "n_cycles", "cycles")),
    }


def _metric(src: Any) -> Dict[str, Optional[float]]:
    s = _mapping(src)
    return {
        "mean": _num(_first(s, "mean")),
        "rms": _num(_first(s, "rms", "rms_about_mean")),
        "amplitude": _num(_first(s, "amplitude", "amplitude_half_ptp",
                                 "half_peak_to_peak", "CL_half_peak_to_peak")),
        "min": _num(_first(s, "min")),
        "max": _num(_first(s, "max")),
    }


def _force_stats(src: Any) -> Dict[str, Any]:
    s = _mapping(src)
    if not s:
        return {}
    return {
        "CD": _metric(s.get("CD")),
        "CL": _metric(s.get("CL")),
        "CD_pressure_mean": _num(_first(s, "CD_pressure_mean")),
        "CD_viscous_mean": _num(_first(s, "CD_viscous_mean")),
        "St": _num(_first(s, "St", "St_zero_up")),
        "T_mean_s": _num(_first(s, "T_mean_s", "mean_period_s")),
    }


def _equations(src: Any) -> Dict[str, Dict[str, Optional[float]]]:
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for name, raw in _mapping(src).items():
        if not isinstance(raw, Mapping):
            continue
        eq = {
            key: _int_or_none(raw.get(key)) if key == "n" else _num(raw.get(key))
            for key in ("n", "first", "last", "min", "max", "median")
        }
        if any(v is not None for v in eq.values()):
            out[str(name)] = eq
    return out


def _residuals(src: Any) -> Dict[str, Any]:
    s = _mapping(src)
    if not s:
        return {}
    converged = s.get("converged")
    if not isinstance(converged, bool):
        converged = None
    forces_complete = s.get("forces_complete")
    if not isinstance(forces_complete, bool):
        forces_complete = None
    return {
        "converged": converged,
        "convergence_state": _text_or_none(_first(s, "convergence_state", "state")),
        "threshold": _num(s.get("threshold")),
        "residual_max_last": _num(_first(s, "residual_max_last")),
        "quality_status": _text_or_none(_first(s, "quality_status", "quality")),
        "severity": _text_or_none(s.get("severity")),
        "mass_flow_status": _text_or_none(_first(s, "mass_flow_status", "mass_flow")),
        "forces_complete": forces_complete,
        "equations": _equations(s.get("equations")),
        "source": _text_or_none(s.get("source")),
    }


def _assessment(src: Any) -> Optional[Dict[str, Any]]:
    if src is None:
        return None
    if isinstance(src, Mapping):
        verdict = _text_or_none(_first(src, "verdict", "status", "label"))
        text = _text_or_none(_first(src, "text", "summary", "note", "statement"))
        if verdict is None and text is None:
            return None
        return {"provided": True, "verdict": verdict, "text": text}
    if isinstance(src, str) and src.strip():
        return {"provided": True, "verdict": None, "text": src.strip()}
    return None


def _sensitivity_item(src: Any) -> Optional[Dict[str, Any]]:
    s = _mapping(src)
    if not s:
        return None
    label = _text_or_none(_first(s, "label", "window"))
    t_from = _num(_first(s, "t_from_s", "t_from"))
    t_to = _num(_first(s, "t_to_s", "t_to"))
    if label is None and t_from is not None and t_to is not None:
        label = f"{t_from:g}-{t_to:g} s"
    cd = _mapping(s.get("CD"))
    cl = _mapping(s.get("CL"))
    return {
        "label": label,
        "t_from_s": t_from,
        "t_to_s": t_to,
        "n_samples": _int_or_none(_first(s, "n_samples", "n")),
        "CD_mean": _num(_first(s, "CD_mean", "CD.mean")) if "CD" not in s else _num(_first(cd, "mean")),
        "CD_rms": _num(_first(s, "CD_rms")) if "CD" not in s else _num(_first(cd, "rms_about_mean", "rms")),
        "CD_amplitude": _num(_first(s, "CD_amplitude")) if "CD" not in s else _num(_first(cd, "amplitude_half_ptp", "amplitude")),
        "CL_mean": _num(_first(s, "CL_mean")) if "CL" not in s else _num(_first(cl, "mean")),
        "CL_rms": _num(_first(s, "CL_rms", "CL_rms_about_mean")) if "CL" not in s else _num(_first(cl, "rms_about_mean", "rms")),
        "CL_amplitude": _num(_first(s, "CL_amplitude", "CL_half_peak_to_peak")) if "CL" not in s else _num(_first(cl, "amplitude_half_ptp", "amplitude")),
    }


def _growth_item(src: Any) -> Optional[Dict[str, Any]]:
    s = _mapping(src)
    if not s:
        return None
    return {
        "t_from_s": _num(_first(s, "t_from_s", "t_from")),
        "t_to_s": _num(_first(s, "t_to_s", "t_to")),
        "n_samples": _int_or_none(_first(s, "n_samples", "n")),
        "CD_mean": _num(_first(s, "CD_mean")),
        "CL_mean": _num(_first(s, "CL_mean")),
        "CL_rms": _num(_first(s, "CL_rms")),
        "CL_amplitude": _num(_first(s, "CL_amplitude", "CL_amp_half_ptp", "CL_half_peak_to_peak")),
    }


def _clean(items: List[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    return [x for x in items if isinstance(x, dict)]


def _piece_canonical(obj: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    data: Dict[str, Any] = {}
    primary = _primary(_first(obj, "primary_window", "statistical_window"))
    if primary:
        data["primary_window"] = primary
    fs = _force_stats(obj.get("force_stats"))
    if fs:
        data["force_stats"] = fs
    res = _residuals(obj.get("residuals"))
    if res:
        data["residuals"] = res
    assessment = _assessment(obj.get("assessment"))
    if assessment is not None:
        data["assessment"] = assessment
    sens = _clean([_sensitivity_item(x) for x in _list(obj.get("window_sensitivity"))])
    if sens:
        data["window_sensitivity"] = sens
    growth = _clean([_growth_item(x) for x in _list(obj.get("growth_windows"))])
    if growth:
        data["growth_windows"] = growth
    return data, []


def _piece_evidence(obj: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Cylinder v2 independent check format (main_integer_cycle_window)."""
    data: Dict[str, Any] = {}
    mw = _mapping(obj.get("main_integer_cycle_window"))
    if mw:
        data["primary_window"] = _primary(mw)
        data["force_stats"] = {
            "CD": _metric({"mean": mw.get("CD_mean")}),
            "CL": _metric({
                "mean": mw.get("CL_mean"),
                "rms": mw.get("CL_rms_about_mean"),
                "amplitude": mw.get("CL_half_peak_to_peak"),
                "min": mw.get("CL_min"),
                "max": mw.get("CL_max"),
            }),
            "CD_pressure_mean": _num(mw.get("CD_pressure_mean")),
            "CD_viscous_mean": _num(mw.get("CD_viscous_mean")),
            "St": _num(mw.get("St_zero_up")),
            "T_mean_s": _num(mw.get("T_mean_s")),
        }
    sens = _clean([_sensitivity_item(x) for x in _list(obj.get("raw_window_sensitivity"))])
    if sens:
        data["window_sensitivity"] = sens
    growth = _clean([_growth_item(x) for x in _list(obj.get("growth_5s_windows"))])
    if growth:
        data["growth_windows"] = growth

    residuals: Dict[str, Any] = {}
    sc = _mapping(obj.get("snapshot_convergence"))
    if sc:
        residuals.update(_residuals({
            "converged": sc.get("converged"),
            "convergence_state": sc.get("convergence_state"),
            "threshold": sc.get("threshold"),
            "residual_max_last": sc.get("residual_max_last"),
            "quality_status": sc.get("quality_status"),
        }))
    eq = _equations(obj.get("residual_summary"))
    if eq:
        residuals["equations"] = eq
    residuals = {k: v for k, v in residuals.items() if v not in (None, {}, [])}
    if residuals:
        data["residuals"] = residuals
    assessment = _assessment(_first(obj, "saturation_assessment", "saturation_verdict"))
    if assessment is not None:
        data["assessment"] = assessment
    return data, []


def _piece_combined(obj: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Combined stats format: windows + growth_5s_windows (partial fallback)."""
    data: Dict[str, Any] = {}
    primary_src = _first(obj, "primary_window", "primary_stat_window")
    if isinstance(primary_src, Mapping):
        data["primary_window"] = _primary(primary_src)
    elif isinstance(primary_src, str):
        for w in _list(obj.get("windows")):
            if isinstance(w, Mapping) and w.get("label") == primary_src:
                data["primary_window"] = _primary(w)
                data["force_stats"] = {
                    "CD": _metric(w.get("CD")), "CL": _metric(w.get("CL")),
                    "St": _num(_mapping(w.get("osc")).get("St_from_zero_up")),
                    "T_mean_s": _num(_mapping(w.get("osc")).get("mean_period_s")),
                }
                break
    sens = []
    for w in _list(obj.get("windows")):
        if not isinstance(w, Mapping):
            continue
        label = str(w.get("label") or "")
        if label.startswith("saturated_"):
            sens.append(_sensitivity_item(w))
    sens = _clean(sens)
    if sens:
        data["window_sensitivity"] = sens
    growth = _clean([_growth_item(x) for x in _list(obj.get("growth_5s_windows"))])
    if growth:
        data["growth_windows"] = growth
    residuals: Dict[str, Any] = {}
    cont = _mapping((_mapping(obj.get("saturation"))).get("continuity_last_residual"))
    if cont:
        residuals["equations"] = {"continuity": {
            "n": _int_or_none(cont.get("n")), "first": None,
            "last": _num(cont.get("final")), "min": _num(cont.get("min")),
            "max": _num(cont.get("max")), "median": _num(cont.get("median")),
        }}
    if residuals:
        data["residuals"] = residuals
    assessment = _assessment(_first(obj, "saturation_assessment", "saturation_verdict"))
    if assessment is not None:
        data["assessment"] = assessment
    return data, []


def _piece_snapshot(obj: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    conv = _mapping(obj.get("convergence"))
    quality = _mapping(obj.get("quality"))
    mass_flow = _mapping(quality.get("mass_flow"))
    converged = obj.get("converged")
    if not isinstance(converged, bool):
        converged = conv.get("converged") if isinstance(conv.get("converged"), bool) else None
    forces_complete = obj.get("forces_complete")
    if not isinstance(forces_complete, bool):
        forces_complete = quality.get("forces_complete") if isinstance(quality.get("forces_complete"), bool) else None
    res = _residuals({
        "converged": converged,
        "convergence_state": _first(conv, "state", "convergence_state"),
        "threshold": conv.get("threshold"),
        "residual_max_last": _first(conv, "residual_max_last"),
        "quality_status": quality.get("status"),
        "severity": _first(conv, "severity"),
        "mass_flow_status": mass_flow.get("status"),
        "forces_complete": forces_complete,
    })
    res = {k: v for k, v in res.items() if v not in (None, {}, [])}
    return ({"residuals": res} if res else {}), []


def _detect_format(obj: Mapping[str, Any]) -> str:
    if not obj:
        return "empty"
    schema = str(obj.get("schema_version") or obj.get("schema") or "")
    if schema == REPORT_SATURATION_SCHEMA or (
            "primary_window" in obj and ("force_stats" in obj or "residuals" in obj)):
        return "canonical"
    if "main_integer_cycle_window" in obj:
        return "evidence"
    if "windows" in obj and ("growth_5s_windows" in obj or "saturation" in obj):
        return "combined_stats"
    if "convergence" in obj and ("quality" in obj or "residuals" in obj):
        return "snapshot"
    if (schema == "cfdautopipe.added_mass_3d.offline_sway.v1"
            or (obj.get("diagnostic_only") is True and obj.get("not_a_solver_validation") is True)):
        return "unsupported_diagnostic"
    return "unknown"


def _read_source(value: Any, kind: str, warnings: List[str]) -> Tuple[Optional[Mapping[str, Any]], Optional[Dict[str, Any]]]:
    if value is None:
        return None, None
    if isinstance(value, Mapping):
        obj = _plain(value)
        return obj, {"kind": kind, "origin": "inline", "path": None, "sha256": None, "bytes": None}
    if isinstance(value, (str, os.PathLike)):
        p = Path(value)
        try:
            raw = p.read_bytes()
        except Exception as exc:  # noqa: BLE001 - report input degrades to NOT_RUN
            warnings.append(f"source_read_error:{kind}:{type(exc).__name__}")
            return None, {"kind": kind, "origin": "file", "path": str(value), "sha256": None, "bytes": None}
        file_meta = {"kind": kind, "origin": "file", "path": str(value),
                     "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"source_read_error:{kind}:{type(exc).__name__}")
            return None, file_meta
        if not isinstance(obj, Mapping):
            warnings.append(f"source_not_a_mapping:{kind}")
            return None, file_meta
        return _plain(obj), file_meta
    warnings.append(f"source_invalid_type:{kind}")
    return None, None


def _merge(dst: Dict[str, Any], src: Mapping[str, Any]) -> None:
    for key, value in src.items():
        if value is None:
            continue
        if isinstance(value, Mapping):
            if isinstance(dst.get(key), dict):
                _merge(dst[key], value)
            else:
                dst[key] = _plain(value)
        elif isinstance(value, list):
            if value:
                dst[key] = _plain(value)
        else:
            dst[key] = _plain(value)


# ---------------------------------------------------------------------------
# Finish: missing fields, descriptive observations, status
# ---------------------------------------------------------------------------

def _observations(growth: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    rows = [g for g in growth if g.get("t_from_s") is not None or g.get("CL_amplitude") is not None]
    if not rows:
        return None
    rows = sorted(rows, key=lambda g: (g.get("t_from_s") if g.get("t_from_s") is not None else float("inf")))
    tail = rows[-min(6, len(rows)):]

    def _range(items: List[Any]) -> Optional[List[float]]:
        vals = [v for v in items if v is not None]
        return [min(vals), max(vals)] if vals else None

    def _brief(row: Mapping[str, Any]) -> Dict[str, Any]:
        return {k: row.get(k) for k in ("t_from_s", "t_to_s", "n_samples", "CD_mean", "CL_rms", "CL_amplitude")}

    tail_t = [g.get("t_from_s") for g in tail if g.get("t_from_s") is not None]
    tail_t2 = [g.get("t_to_s") for g in tail if g.get("t_to_s") is not None]
    return {
        "basis": "growth_windows",
        "note": "descriptive_only_not_saturation_criterion",
        "n_windows": len(rows),
        "first_window": _brief(rows[0]),
        "last_window": _brief(rows[-1]),
        "tail": {
            "n_windows": len(tail),
            "t_from_s": min(tail_t) if tail_t else None,
            "t_to_s": max(tail_t2) if tail_t2 else None,
            "CL_amplitude_range": _range([g.get("CL_amplitude") for g in tail]),
            "CD_mean_range": _range([g.get("CD_mean") for g in tail]),
            "CL_rms_range": _range([g.get("CL_rms") for g in tail]),
        },
    }


def _finish(piece: Dict[str, Any], *, supplied: bool, warnings: List[str],
            sources: List[Dict[str, Any]]) -> Dict[str, Any]:
    primary = piece.get("primary_window") if isinstance(piece.get("primary_window"), dict) else {}
    if not any(v is not None for v in primary.values()):
        primary = {k: None for k in ("t_from_s", "t_to_s", "sample_t_first_s", "sample_t_last_s", "n_samples", "n_cycles")}
    fs_raw = piece.get("force_stats") if isinstance(piece.get("force_stats"), dict) else {}
    fs: Dict[str, Any] = {
        "CD": _metric(fs_raw.get("CD")),
        "CL": _metric(fs_raw.get("CL")),
        "CD_pressure_mean": _num(fs_raw.get("CD_pressure_mean")),
        "CD_viscous_mean": _num(fs_raw.get("CD_viscous_mean")),
        "St": _num(fs_raw.get("St")),
        "T_mean_s": _num(fs_raw.get("T_mean_s")),
    }
    residuals: Dict[str, Any] = {
        "converged": None, "convergence_state": None, "threshold": None,
        "residual_max_last": None, "quality_status": None, "severity": None,
        "mass_flow_status": None, "forces_complete": None, "equations": {}, "source": None,
    }
    for k, v in (piece.get("residuals") or {}).items():
        if v is not None:
            residuals[k] = _plain(v)
    if not isinstance(residuals.get("equations"), dict):
        residuals["equations"] = {}
    assessment = piece.get("assessment") if isinstance(piece.get("assessment"), dict) else None
    sens = [x for x in (piece.get("window_sensitivity") or []) if isinstance(x, dict)]
    growth = [x for x in (piece.get("growth_windows") or []) if isinstance(x, dict)]

    primary_any = any(v is not None for v in primary.values())
    has_stats = bool(primary_any or sens or growth)
    residual_any = any(residuals.get(k) is not None for k in (
        "converged", "convergence_state", "threshold", "residual_max_last",
        "quality_status", "mass_flow_status", "forces_complete")) or bool(residuals["equations"])
    present = bool(has_stats or residual_any)

    missing: List[str] = []
    if not primary_any:
        missing.append("primary_window")
    else:
        for k in ("n_samples", "n_cycles"):
            if primary.get(k) is None:
                missing.append(f"primary_window.{k}")
    for group in ("CD", "CL"):
        for k in ("mean", "rms", "amplitude"):
            if fs[group].get(k) is None:
                missing.append(f"{group}.{k}")
    if fs["St"] is None:
        missing.append("St")
    for k in ("converged", "convergence_state", "threshold", "quality_status"):
        if residuals.get(k) is None:
            missing.append(f"residuals.{k}")
    if residuals.get("mass_flow_status") is None:
        missing.append("residuals.mass_flow_status")
    if not sens:
        missing.append("window_sensitivity")
    if assessment is None or not assessment.get("provided") or not (assessment.get("verdict") or assessment.get("text")):
        missing.append("assessment.verdict")
    assessment_out = assessment or {"provided": False, "verdict": None, "text": None}

    warning_codes: List[str] = []

    def _warn(code: str) -> None:
        if code not in warning_codes:
            warning_codes.append(code)

    for w in warnings:
        _warn(str(w))

    converged = residuals.get("converged")
    state = residuals.get("convergence_state")
    quality = residuals.get("quality_status")
    if not has_stats:
        status = "NOT_RUN"
    elif quality == "FAIL":
        status = "FAIL"
    else:
        strict = (converged is True and state == "converged" and quality == "PASS"
                  and residuals.get("forces_complete") is not False)
        critical_missing = any(m in missing for m in (
            "primary_window", "CD.mean", "CL.mean", "CL.rms", "CL.amplitude", "St",
            "residuals.converged", "residuals.convergence_state", "residuals.quality_status"))
        status = "PASS" if strict and not critical_missing else "WARN"
    if present:
        if converged is not True or state != "converged":
            _warn("not_strictly_converged")
        if (residuals.get("residual_max_last") is not None
                and residuals.get("threshold") is not None
                and residuals["residual_max_last"] > residuals["threshold"]):
            _warn("residual_max_above_threshold")
        if quality not in (None, "PASS"):
            _warn(f"quality_status_{quality}")
        if residuals.get("mass_flow_status") in (None, "NOT_RUN"):
            _warn("mass_conservation_not_verified")
        if missing:
            _warn("missing_fields_present")
        if "assessment.verdict" in missing:
            _warn("saturation_assessment_not_provided")
        if not has_stats:
            _warn("no_saturation_statistics")
    if present and residuals.get("mass_flow_status") == "NOT_RUN":
        _warn("mass_flow_not_measured")

    return {
        "schema_version": REPORT_SATURATION_SCHEMA,
        "schema_revision": REPORT_SATURATION_SCHEMA_VERSION,
        "supplied": bool(supplied),
        "present": present,
        "status": status,
        "status_scope": "report_layer_from_source_fields",
        "validation_grade": False,
        "grade": "not_validation_grade" if present else "NOT_RUN",
        "primary_window": primary,
        "force_stats": fs,
        "residuals": residuals,
        "assessment": assessment_out,
        "observations": _observations(growth),
        "window_sensitivity": sens,
        "growth_windows": growth,
        "missing_fields": missing,
        "warnings": warning_codes,
        "sources": sources,
    }


def normalize_saturation(saturation: Any = None, *, stats: Any = None,
                         evidence: Any = None, snapshot: Any = None) -> Dict[str, Any]:
    """Normalize supplied saturation statistics/evidence into one report block.

    Every argument may be a mapping, a path to a JSON file, or ``None``.
    ``saturation`` may also be a wrapper mapping with ``stats``/``evidence``/
    ``snapshot`` keys, or an already-normalized canonical block.  The function
    never raises for bad inputs: unreadable/unsupported inputs degrade to a
    NOT_RUN block with explicit warning codes.
    """
    warnings: List[str] = []
    # Unwrap a convenience container: {"stats": ..., "evidence": ..., "snapshot": ...}
    if isinstance(saturation, Mapping):
        s_map = saturation
        markers = ("stats", "evidence", "snapshot")
        if any(m in s_map for m in markers) and _detect_format(s_map) == "unknown":
            if stats is None:
                stats = s_map.get("stats")
            if evidence is None:
                evidence = s_map.get("evidence")
            if snapshot is None:
                snapshot = s_map.get("snapshot")
            saturation = None
    supplied = any(v is not None for v in (saturation, stats, evidence, snapshot))
    sources: List[Dict[str, Any]] = []
    piece: Dict[str, Any] = {}
    if not supplied:
        return _finish(piece, supplied=False, warnings=warnings, sources=sources)

    ordered = [("stats", stats), ("evidence", evidence), ("saturation", saturation), ("snapshot", snapshot)]
    for kind, raw in ordered:
        if raw is None:
            continue
        obj, src = _read_source(raw, kind, warnings)
        if src is not None:
            if obj is not None:
                fmt = _detect_format(obj)
                src["format"] = fmt
                if fmt == "canonical":
                    p, w = _piece_canonical(obj)
                elif fmt == "evidence":
                    p, w = _piece_evidence(obj)
                elif fmt == "combined_stats":
                    p, w = _piece_combined(obj)
                elif fmt == "snapshot":
                    p, w = _piece_snapshot(obj)
                elif fmt == "empty":
                    p, w = {}, []
                elif fmt == "unsupported_diagnostic":
                    p = {}
                    w = [f"unsupported_diagnostic_source:{kind}"]
                else:
                    p = {}
                    w = [f"unrecognised_source_format:{kind}"]
                warnings.extend(w)
                _merge(piece, p)
            sources.append(src)
    return _finish(piece, supplied=supplied, warnings=warnings, sources=sources)


__all__ = [
    "REPORT_SATURATION_SCHEMA", "REPORT_SATURATION_SCHEMA_VERSION",
    "normalize_saturation",
]
