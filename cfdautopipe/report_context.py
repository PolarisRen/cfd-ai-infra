"""Read-only report context builder for CFD study results (route B P0).

This module is a pure data-assembly layer:

* input: v2 run snapshots (mapping, path, or a mixed list), optional study plan,
  optional ``stability_result`` (output of :mod:`cfdautopipe.stability`), and
  optional study-level ``aggregates``;
* output: a plain JSON-compatible ``ReportContext`` mapping that keeps the
  legacy ``report_context`` fields (``schema_version/case_id/sections/tables/
  figures/meta``) and adds explicit study/case/provenance/quality/stability
  data;
* it never imports the report renderer, report hook, solver service or
  stability postprocessor, never writes files, never mutates its inputs, and
  never launches Fluent.

Missing values are kept as ``None``/``NOT_RUN``; no zero is fabricated and a
non-converged run is never promoted to PASS.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import numbers
import os
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from cfdautopipe.report_i18n import normalize_language, resolve_language_pair

REPORT_CONTEXT_MODULE_VERSION = "0.1.0"
REPORT_CONTEXT_SCHEMA_VERSION = "1.1"
SUPPORTED_REPORT_CONTEXT_VERSIONS = ("1.0", "1.1")
VALID_STATUSES = ("PASS", "WARN", "FAIL", "NOT_RUN")
DOMAIN = "cfd"

_STATUS_RANK = {"PASS": 0, "NOT_RUN": 1, "WARN": 2, "FAIL": 3}
_SEVERITY_RANK = {"info": 0, "minor": 1, "warning": 2, "warn": 2, "major": 3, "error": 4, "fail": 4}
_DERIVED_METRIC_IDS = (
    "center_of_pressure", "neutral_point", "static_margin", "trim",
    "C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG", "C_m_delta", "C_N_delta",
)
_DERIVED_UNITS = {
    "center_of_pressure": "m", "neutral_point": "m",
    "static_margin": "1", "trim": "deg",
    "C_N_alpha": "1/deg", "C_m_alpha_ref": "1/deg", "C_m_alpha_CG": "1/deg",
    "C_m_delta": "1/deg", "C_N_delta": "1/deg",
}


class ReportContextError(ValueError):
    """Raised by explicit loaders/normalizers for an unusable context."""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _json_copy(value: Any) -> Any:
    """Best-effort JSON-compatible deep copy; never mutates input."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _json_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_copy(v) for v in value]
    if isinstance(value, bytes):
        return {"__bytes_sha256__": hashlib.sha256(value).hexdigest()}
    return str(value)


def canonical_json(value: Any) -> str:
    return json.dumps(_json_copy(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_canonical(value: Any) -> str:
    return sha256_text(canonical_json(value))


def sha256_file(path: str | os.PathLike[str]) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def compute_context_hash(context: Mapping[str, Any]) -> str:
    """Deterministic hash of the report content.

    Export timestamp and the self-referential ``context_hash`` are excluded;
    generation timestamp ``meta.generated_at`` is excluded as well so two
    builds from identical inputs differ only if their actual content differs.
    """
    if not isinstance(context, Mapping):
        raise ReportContextError("context must be a mapping")
    data = _json_copy(context)
    data.pop("context_hash", None)
    data.pop("generated_at", None)
    meta = data.get("meta")
    if isinstance(meta, dict):
        meta.pop("generated_at", None)
    return sha256_canonical(data)


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _fmt_number(value: Any) -> str:
    f = _finite_number(value)
    if f is None:
        return "NOT_RUN"
    if f == 0:
        return "0"
    return format(f, ".6g")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return _fmt_number(value) if isinstance(value, float) else str(value)
    return canonical_json(value)


def _cell(value: Any) -> str:
    """Render a table cell without inventing values for missing data."""
    if value is None:
        return "NOT_RUN"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, numbers.Real):
        return _fmt_number(value)
    if isinstance(value, (list, tuple)):
        if not value:
            return "NOT_RUN"
        return "[" + ", ".join(_cell(x) for x in value) + "]"
    if isinstance(value, Mapping):
        if not value:
            return "NOT_RUN"
        return canonical_json(value)
    s = str(value)
    return s if s else "NOT_RUN"


def _status_or(value: Any, default: str = "NOT_RUN") -> str:
    return value if value in VALID_STATUSES else default


def _worst_status(statuses: Iterable[Optional[str]]) -> str:
    best = None
    for st in statuses:
        if st not in VALID_STATUSES:
            continue
        if best is None or _STATUS_RANK[st] > _STATUS_RANK[best]:
            best = st
    return best if best is not None else "NOT_RUN"


def _issue(code: str, message: str, *, severity: str = "error",
           source: str = "report_context", case_id: Optional[str] = None,
           **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "code": str(code),
        "severity": severity,
        "message": str(message),
        "source": source,
    }
    if case_id is not None:
        out["case_id"] = case_id
    out.update({k: _json_copy(v) for k, v in extra.items() if v is not None})
    return out


def _read_json_file(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _read_plan_file(path: Path) -> Any:
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except Exception as exc:  # pragma: no cover - dependency present in repo
            raise ReportContextError(f"YAML plan reader unavailable: {exc}") from exc
        with open(path, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    return _read_json_file(path)


def _looks_like_snapshot(obj: Mapping[str, Any]) -> bool:
    if obj.get("schema_version") == "2.0" and isinstance(obj.get("case"), Mapping):
        return True
    if obj.get("snapshot_format") == "legacy_flat" or "case_id" in obj and (
            "quality" in obj or "converged" in obj or "run" in obj):
        return True
    if "schema_version" in obj and "case" in obj:
        return True
    return False


def _load_input(value: Any, *, kind: str) -> Tuple[Optional[Any], Optional[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Read a mapping or JSON/YAML path read-only.

    Returns (value_copy, source_info, issues, warnings-free).  Input is never
    modified.
    """
    issues: List[Dict[str, Any]] = []
    if isinstance(value, Mapping):
        raw = _json_copy(value)
        src = {
            "origin": "memory", "path": None,
            "sha256": sha256_canonical(raw),
        }
        return raw, src, issues, []
    if isinstance(value, (str, os.PathLike)):
        p = Path(value)
        display = str(p)
        try:
            if not p.exists():
                issues.append(_issue(f"{kind}_not_found", f"{kind} file does not exist: {display}", source=kind, path=display))
                return None, {"origin": "file", "path": display, "sha256": None}, issues, []
            if not p.is_file():
                issues.append(_issue(f"{kind}_not_file", f"{kind} path is not a regular file: {display}", source=kind, path=display))
                return None, {"origin": "file", "path": display, "sha256": None}, issues, []
            raw_bytes = p.read_bytes()
            file_sha = sha256_bytes(raw_bytes)
            if kind == "plan":
                raw = _read_plan_file(p)
            else:
                raw = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw, Mapping):
                issues.append(_issue(f"{kind}_invalid", f"{kind} root must be a JSON object/mapping", source=kind, path=display))
                return None, {"origin": "file", "path": display, "sha256": file_sha}, issues, []
            return _json_copy(raw), {"origin": "file", "path": display, "sha256": file_sha}, issues, []
        except Exception as exc:  # noqa: BLE001 - captured as structured issue
            issues.append(_issue(f"{kind}_read_error", f"cannot read {kind} {display}: {type(exc).__name__}: {exc}",
                                 source=kind, path=display))
            return None, {"origin": "file", "path": display, "sha256": sha256_file(p) if p.is_file() else None}, issues, []
    issues.append(_issue(f"{kind}_invalid", f"{kind} must be a mapping or path, got {type(value).__name__}", source=kind))
    return None, None, issues, []


def _normalize_snapshot_entry(entry: Any, index: int) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Load one snapshot entry; returns (normalized_snapshot, source, issues, warnings)."""
    from cfdautopipe.run_snapshot import SnapshotError, normalize_snapshot, try_load_result_snapshot

    issues: List[Dict[str, Any]] = []
    if isinstance(entry, Mapping):
        if not _looks_like_snapshot(entry):
            # explicit reading-error record supplied by a caller/postprocessor
            err = entry.get("error") or entry.get("errors") or entry.get("message")
            if entry.get("kind") in ("error", "snapshot_error") or err is not None or entry.get("path"):
                path = entry.get("path")
                e_cid = entry.get("case_id")
                msg = err if isinstance(err, str) else canonical_json(err) if err is not None else "snapshot error record"
                issues.append(_issue("snapshot_input_error", str(msg), source="snapshot_input",
                                     case_id=str(e_cid) if e_cid is not None else None,
                                     path=str(path) if path is not None else None,
                                     entry_kind=entry.get("kind")))
                src = {"origin": "error_record", "path": str(path) if path is not None else None,
                       "sha256": None,
                       "case_id": str(e_cid) if e_cid is not None else None}
                return None, src, issues, []
        raw = _json_copy(entry)
        raw_sha = sha256_canonical(raw)
        src = {"origin": "memory", "path": None, "sha256": raw_sha}
        try:
            normalized = normalize_snapshot(copy.deepcopy(raw))
        except Exception as exc:  # noqa: BLE001
            issues.append(_issue("snapshot_invalid", f"snapshot mapping is not a valid v2 snapshot: {type(exc).__name__}: {exc}",
                                 source="snapshot_input"))
            return None, src, issues, []
        return normalized, src, issues, []
    if isinstance(entry, (str, os.PathLike)):
        p = Path(entry)
        display = str(p)
        if not p.exists():
            issues.append(_issue("snapshot_not_found", f"snapshot file does not exist: {display}",
                                 source="snapshot_input", path=display))
            return None, {"origin": "file", "path": display, "sha256": None}, issues, []
        if not p.is_file():
            issues.append(_issue("snapshot_not_file", f"snapshot path is not a regular file: {display}",
                                 source="snapshot_input", path=display))
            return None, {"origin": "file", "path": display, "sha256": None}, issues, []
        file_sha = sha256_file(p)
        src = {"origin": "file", "path": display, "sha256": file_sha}
        try:
            loaded = try_load_result_snapshot(p)
            if not isinstance(loaded, Mapping) or not loaded.get("ok"):
                detail = loaded.get("error") if isinstance(loaded, Mapping) else "unknown loader failure"
                issues.append(_issue("snapshot_invalid_json", f"snapshot JSON could not be loaded: {display}: {detail}",
                                     source="snapshot_input", path=display))
                return None, src, issues, []
            normalized = copy.deepcopy(loaded.get("snapshot"))
            return normalized, src, issues, []
        except Exception as exc:  # noqa: BLE001
            issues.append(_issue("snapshot_invalid", f"snapshot is invalid: {type(exc).__name__}: {exc}",
                                 source="snapshot_input", path=display))
            return None, src, issues, []
    issues.append(_issue("snapshot_invalid_type", f"snapshot entry must be a mapping or path, got {type(entry).__name__}",
                         source="snapshot_input"))
    return None, None, issues, []


def _snapshot_case_keys(snap: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Return (primary_case_id, config_name) from a normalized snapshot."""
    case = snap.get("case")
    if isinstance(case, Mapping):
        cid = case.get("case_id")
        name = case.get("name")
        if cid is None and snap.get("case_id") is not None:
            cid = snap.get("case_id")
        return (str(cid) if cid is not None else None,
                str(name) if name is not None else (str(cid) if cid is not None else None))
    cid = snap.get("case_id")
    name = snap.get("name")
    return (str(cid) if cid is not None else None,
            str(name) if name is not None else (str(cid) if cid is not None else None))


def _snapshot_is_legacy(snap: Mapping[str, Any]) -> bool:
    return snap.get("snapshot_format") == "legacy_flat" or snap.get("legacy_flat") is True


def _snapshot_summary(snap: Mapping[str, Any]) -> Dict[str, Any]:
    """Extract only report-relevant fields from a normalized snapshot (deep copy)."""
    def obj(key: str) -> Dict[str, Any]:
        v = snap.get(key)
        return _json_copy(v) if isinstance(v, Mapping) else {}

    reference = obj("reference")
    physics = obj("physics")
    residuals_raw = obj("residuals")
    convergence = obj("convergence")
    quality = obj("quality")
    model = obj("model")
    inp = obj("input")
    last_by_equation: Dict[str, Any] = {}
    series = residuals_raw.get("by_equation")
    if isinstance(series, Mapping):
        for eq in sorted(series):
            vals = series.get(eq)
            if isinstance(vals, (list, tuple)):
                last = None
                for x in reversed(vals):
                    if x is not None:
                        last = _finite_number(x)
                        break
                last_by_equation[str(eq)] = last
            elif isinstance(vals, Mapping):
                # Some fixtures store {values:[...]}; use last finite if present.
                vv = vals.get("values") if isinstance(vals.get("values"), list) else None
                last = None
                if vv:
                    for x in reversed(vv):
                        if x is not None:
                            last = _finite_number(x)
                            break
                last_by_equation[str(eq)] = last
            else:
                last_by_equation[str(eq)] = _finite_number(vals)
    residuals = {
        "final": _json_copy(residuals_raw.get("final")),
        "samples": _json_copy(residuals_raw.get("samples")),
        "window": _json_copy(residuals_raw.get("window")),
        "source": _json_copy(residuals_raw.get("source")),
        "files": _json_copy(residuals_raw.get("files")),
        "meta": _json_copy(residuals_raw.get("meta")),
        "equations": sorted(last_by_equation.keys()),
        "last_by_equation": last_by_equation,
    }
    conditions = {
        "mach": _json_copy(physics.get("mach")),
        "alpha_deg": _json_copy(physics.get("alpha_deg")),
        "beta_deg": _json_copy(physics.get("beta_deg")),
        "spin": _json_copy(physics.get("spin")),
        "velocity_m_s": _json_copy(physics.get("velocity_m_s")),
        "density_kg_m3": _json_copy(physics.get("density_kg_m3")),
        "static_temperature_k": _json_copy(physics.get("static_temperature_k")),
        "static_pressure_pa": _json_copy(physics.get("static_pressure_pa")),
        "flow_direction": _json_copy(physics.get("flow_direction")),
        "direction_source": _json_copy(physics.get("direction_source")),
        "raw": _json_copy(physics),
    }
    prov = snap.get("provenance") if isinstance(snap.get("provenance"), Mapping) else {}
    simulated = bool(snap.get("simulated") is True or prov.get("simulated") is True)
    simulated_backend = "fake" if simulated else None
    simulated_scenario = (snap.get("scenario") or prov.get("scenario")) if simulated else None
    case = {
        "simulated": simulated,
        "backend": simulated_backend,
        "scenario": _json_copy(simulated_scenario),
        "run": obj("run"),
        "conditions": conditions,
        "planned_conditions": None,
        "reference": reference,
        "axes": _json_copy(reference.get("axes")),
        "sign": _json_copy(reference.get("sign")),
        "conventions": None,
        "coefficients": obj("coefficients"),
        "forces": _json_copy(snap.get("forces")) if isinstance(snap.get("forces"), Mapping) else None,
        "moments": _json_copy(snap.get("moments")) if isinstance(snap.get("moments"), Mapping) else None,
        "residuals": residuals,
        "convergence": convergence,
        "converged": snap.get("converged"),
        "convergence_claimed": snap.get("convergence_claimed", convergence.get("claimed")),
        "iterations": _json_copy(snap.get("iterations")),
        "wall_time_s": _json_copy(snap.get("wall_time_s")),
        "quality": quality,
        "caveats": _json_copy(quality.get("caveats")) if isinstance(quality.get("caveats"), list) else [],
        "warnings": _json_copy(snap.get("warnings")) if isinstance(snap.get("warnings"), list) else [],
        "snapshot_stability": obj("stability"),
        "artifacts": _json_copy(snap.get("artifacts")) if isinstance(snap.get("artifacts"), list) else [],
        "model": model,
        "input": {
            "yaml_path": _json_copy(inp.get("yaml_path")),
            "yaml_sha256": _json_copy(inp.get("yaml_sha256")),
            "config_sha256": _json_copy(inp.get("config_sha256")),
        },
        "solver": obj("solver"),
        "created_at": _json_copy(snap.get("created_at")),
        "legacy_flat": _snapshot_is_legacy(snap),
        "snapshot_schema_version": _json_copy(snap.get("schema_version")),
        "analysis_type": _json_copy(snap.get("analysis_type")),
    }
    return case


def _snapshot_status(snap: Mapping[str, Any], case_id: Optional[str], issues: List[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    """Derive a conservative per-snapshot status; never PASS when not converged."""
    run = snap.get("run") if isinstance(snap.get("run"), Mapping) else {}
    quality = snap.get("quality") if isinstance(snap.get("quality"), Mapping) else {}
    conv = snap.get("convergence") if isinstance(snap.get("convergence"), Mapping) else {}
    statuses: List[str] = []
    prov = snap.get("provenance") if isinstance(snap.get("provenance"), Mapping) else {}
    simulated = bool(snap.get("simulated") is True or prov.get("simulated") is True)
    simulated_scenario = snap.get("scenario") or prov.get("scenario")
    if simulated:
        issues.append(_issue(
            "simulated_run",
            "模拟运行（非真实求解）：backend=fake"
            + (f" scenario={simulated_scenario}" if simulated_scenario else "")
            + "；结果仅用于开发/测试，不可作为验证结果",
            severity="warning", source="snapshot", case_id=case_id))
        statuses.append("WARN")
    raw_status = quality.get("status")
    run_status = run.get("status")
    converged = snap.get("converged")
    if _snapshot_is_legacy(snap):
        issues.append(_issue("legacy_flat_snapshot", "legacy flat snapshot normalized as partial input; v2 nested fields are unavailable",
                             severity="warning", source="snapshot", case_id=case_id))
        statuses.append("WARN")
    if run_status is None:
        if not _snapshot_is_legacy(snap):
            issues.append(_issue("run_status_missing", "snapshot.run.status missing", severity="warning",
                                 source="snapshot", case_id=case_id))
            statuses.append("WARN")
    elif run_status != "success":
        issues.append(_issue("run_not_successful", f"snapshot run.status={run_status!r}", severity="error",
                             source="snapshot", case_id=case_id, run_status=run_status))
        statuses.append("FAIL")
    if raw_status in VALID_STATUSES:
        if raw_status != "NOT_RUN":
            statuses.append(raw_status)
    elif raw_status is not None:
        issues.append(_issue("snapshot_quality_status_invalid", f"snapshot.quality.status invalid: {raw_status!r}",
                             severity="error", source="snapshot", case_id=case_id))
        statuses.append("FAIL")
    else:
        issues.append(_issue("snapshot_quality_missing", "snapshot.quality.status missing", severity="warning",
                             source="snapshot", case_id=case_id))
        statuses.append("WARN")
    if not isinstance(conv.get("reasons"), list):
        conv_reasons = []
    else:
        conv_reasons = conv.get("reasons")
    if converged is True and conv.get("state") == "converged" and conv.get("severity") == "ok":
        pass
    else:
        marker_conflict = bool(conv.get("marker_conflict") or conv.get("claimed") is True and converged is False)
        # Also support the evidence marker-conflict fields used by run_snapshot.
        evidence = conv.get("evidence") if isinstance(conv.get("evidence"), Mapping) else {}
        if evidence.get("marker_conflict") or evidence.get("conflict"):
            marker_conflict = True
        if marker_conflict:
            issues.append(_issue("convergence_marker_conflict", "convergence evidence/marker conflict; not converged",
                                 severity="error", source="snapshot", case_id=case_id))
            statuses.append("FAIL")
        elif converged is not True:
            issues.append(_issue("not_converged", "snapshot not strictly converged; cannot be PASS",
                                 severity="warning", source="snapshot", case_id=case_id,
                                 convergence_state=conv.get("state")))
            statuses.append("WARN")
        elif conv.get("state") != "converged" or conv.get("severity") != "ok":
            issues.append(_issue("convergence_evidence_incomplete", "convergence state/severity is not strict",
                                 severity="warning", source="snapshot", case_id=case_id))
            statuses.append("WARN")
    forces = snap.get("forces") if isinstance(snap.get("forces"), Mapping) else {}
    forces_complete = bool(quality.get("forces_complete")) if "forces_complete" in quality else bool(forces.get("forces_complete"))
    if snap.get("forces") is None or not forces_complete:
        issues.append(_issue("forces_incomplete_or_missing", "forces missing or incomplete; coefficients must not be treated as measured",
                             severity="warning", source="snapshot", case_id=case_id))
        statuses.append("WARN")
    moments = snap.get("moments") if isinstance(snap.get("moments"), Mapping) else {}
    moments_complete = bool(quality.get("moments_complete")) if "moments_complete" in quality else bool(moments.get("moments_complete"))
    if snap.get("moments") is not None and not moments_complete:
        issues.append(_issue("moments_incomplete", "moments are incomplete", severity="warning",
                             source="snapshot", case_id=case_id))
        statuses.append("WARN")
    caveats = quality.get("caveats") if isinstance(quality.get("caveats"), list) else []
    for cav in caveats:
        if not isinstance(cav, Mapping):
            continue
        sev = str(cav.get("severity") or "warning").lower()
        if _SEVERITY_RANK.get(sev, 2) >= _SEVERITY_RANK["major"]:
            statuses.append("FAIL" if _SEVERITY_RANK.get(sev, 2) >= _SEVERITY_RANK["error"] else "WARN")
        elif _SEVERITY_RANK.get(sev, 2) >= _SEVERITY_RANK["warning"]:
            statuses.append("WARN")
    status = _worst_status(statuses) if statuses else "NOT_RUN"
    # The old report context expects a status field; keep it explicit.
    return status, {
        "raw_status": status,
        "snapshot_quality_status": raw_status,
        "run_status": run_status,
        "forces_complete": bool(forces_complete),
        "moments_complete": bool(moments_complete),
        "converged": converged,
    }


def _normalize_metric_entry(mid: str, raw: Any, source: str, issues: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize a stability metric for display without recomputing or inventing."""
    if not isinstance(raw, Mapping):
        issues.append(_issue("stability_metric_missing", f"stability metric {mid!r} missing or not a mapping",
                             severity="warning", source=source))
        return {
            "id": mid, "status": "NOT_RUN", "value": None,
            "unit": _DERIVED_UNITS.get(mid), "reasons": ["metric_missing_in_stability_result"],
            "caveats": [], "source_runs": [], "inputs_used": {},
        }
    status_raw = raw.get("status")
    if status_raw not in VALID_STATUSES:
        issues.append(_issue("stability_metric_status_invalid",
                             f"stability metric {mid!r} has invalid status {status_raw!r}; display NOT_RUN",
                             severity="warning", source=source, metric=mid))
        status = "NOT_RUN"
    else:
        status = status_raw
    value_raw = raw.get("value")
    value = _finite_number(value_raw)
    if status in ("NOT_RUN", "FAIL"):
        if value_raw is not None:
            issues.append(_issue("stability_metric_value_conflict",
                                 f"stability metric {mid!r} status={status} must carry null value; display value null",
                                 severity="warning", source=source, metric=mid))
        value = None
    elif value_raw is not None and value is None:
        issues.append(_issue("stability_metric_value_nonfinite",
                             f"stability metric {mid!r} value is not finite numeric; display value null",
                             severity="warning", source=source, metric=mid))
    reasons = raw.get("reasons")
    caveats = raw.get("caveats")
    source_runs = raw.get("source_runs")
    out = {
        "id": mid,
        "status": status,
        "value": value,
        "unit": _json_copy(raw.get("unit")) if raw.get("unit") is not None else _DERIVED_UNITS.get(mid),
        "reasons": [_text(x) for x in reasons] if isinstance(reasons, (list, tuple)) else ([_text(reasons)] if reasons else []),
        "caveats": [_text(x) for x in caveats] if isinstance(caveats, (list, tuple)) else ([_text(caveats)] if caveats else []),
        "source_runs": _json_copy(source_runs) if isinstance(source_runs, (list, tuple)) else [],
        "inputs_used": _json_copy(raw.get("inputs_used")) if isinstance(raw.get("inputs_used"), Mapping) else {},
    }
    if raw.get("value_kind") is not None:
        out["value_kind"] = _json_copy(raw.get("value_kind"))
    if raw.get("table") is not None:
        out["table"] = _json_copy(raw.get("table"))
    return out


def _stability_metrics(result: Mapping[str, Any], issues: List[Dict[str, Any]], *, present: bool) -> List[Dict[str, Any]]:
    metrics: List[Dict[str, Any]] = []
    if not present:
        for mid in _DERIVED_METRIC_IDS:
            metrics.append({
                "id": mid, "status": "NOT_RUN", "value": None,
                "unit": _DERIVED_UNITS.get(mid),
                "reasons": ["stability_result_not_supplied"],
                "caveats": [], "source_runs": [], "inputs_used": {},
            })
        return metrics
    for mid in ("center_of_pressure", "neutral_point", "static_margin", "trim"):
        if mid in result:
            metrics.append(_normalize_metric_entry(mid, result.get(mid), "stability_result", issues))
        else:
            metrics.append(_normalize_metric_entry(mid, None, "stability_result", issues))
    derivatives = result.get("derivatives")
    derivatives_map = derivatives if isinstance(derivatives, Mapping) else {}
    for mid in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG", "C_m_delta", "C_N_delta"):
        if mid in derivatives_map:
            metrics.append(_normalize_metric_entry(mid, derivatives_map.get(mid), "stability_result", issues))
        else:
            metrics.append(_normalize_metric_entry(mid, None, "stability_result", issues))
    other = result.get("other_derived")
    if isinstance(other, Mapping):
        for mid in sorted(other):
            # Skip the already-displayed lift/drag summary table if desired? Keep all explicit.
            metrics.append(_normalize_metric_entry(str(mid), other.get(mid), "stability_result", issues))
    return metrics


def _is_stability_case(obj: Any) -> bool:
    return isinstance(obj, Mapping) and ("status" in obj or "stability" in obj or "metrics" in obj) and "case_id" in obj


def normalize_report_context(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate/read a context payload, including legacy minimal 1.0 contexts.

    Returns a deep copy; does not mutate the input.  Legacy 1.0 contexts are
    enriched only with safe empty/NOT_RUN optional fields so old readers stay
    compatible, while their ``schema_version`` is retained as 1.0.
    """
    if not isinstance(payload, Mapping):
        raise ReportContextError("report context must be a mapping")
    version = payload.get("schema_version")
    if not isinstance(version, str) or version not in SUPPORTED_REPORT_CONTEXT_VERSIONS:
        raise ReportContextError(f"unsupported report context schema_version: {version!r}")
    for key in ("case_id", "sections", "tables", "figures", "meta"):
        if key not in payload:
            raise ReportContextError(f"report context missing required field: {key}")
    if not isinstance(payload.get("case_id"), str) or not payload.get("case_id"):
        raise ReportContextError("report context case_id must be a non-empty string")
    if not isinstance(payload.get("sections"), Mapping):
        raise ReportContextError("report context sections must be a mapping")
    if not isinstance(payload.get("tables"), Mapping):
        raise ReportContextError("report context tables must be a mapping")
    if not isinstance(payload.get("figures"), list):
        raise ReportContextError("report context figures must be a list")
    if not isinstance(payload.get("meta"), Mapping):
        raise ReportContextError("report context meta must be a mapping")
    out = _json_copy(payload)
    out.setdefault("domain", None)
    out.setdefault("analysis_type", None)
    out.setdefault("status", "NOT_RUN")
    out.setdefault("plan", None)
    out.setdefault("cases", [])
    out.setdefault("errors", [])
    out.setdefault("warnings", [])
    out.setdefault("caveats", [])
    out.setdefault("sources", {"snapshots": [], "plan": None, "stability_result": None})
    out.setdefault("provenance", {})
    out.setdefault("aggregates", None)
    out.setdefault("stability", {
        "present": False, "status": "NOT_RUN", "metrics": [],
        "cases": [], "static_margin": {"status": "NOT_RUN", "value": None, "unit": "1",
                                       "reasons": ["legacy_context_without_stability"], "caveats": [], "source_runs": []},
    })
    out.setdefault("checks", [])
    out.setdefault("quality", {"status": out.get("status", "NOT_RUN"), "checks": [], "caveats": out.get("caveats", [])})
    if version == "1.0" and not out.get("context_hash"):
        # A legacy context has no declared hash; leave it absent (exporters
        # recompute and record it in the report manifest).
        pass
    return out


def load_report_context(path: str | os.PathLike[str]) -> Dict[str, Any]:
    p = Path(path)
    try:
        raw = _read_json_file(p)
    except Exception as exc:  # noqa: BLE001
        raise ReportContextError(f"cannot read report context {p}: {type(exc).__name__}: {exc}") from exc
    return normalize_report_context(raw)


def try_load_report_context(path: str | os.PathLike[str]) -> Dict[str, Any]:
    try:
        return {"ok": True, "context": load_report_context(path), "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "context": None, "error": {"type": type(exc).__name__, "message": str(exc)}}


def build_report_context(
    snapshots: Any = None,
    *,
    plan: Any = None,
    stability_result: Any = None,
    saturation: Any = None,
    saturation_stats: Any = None,
    saturation_evidence: Any = None,
    aggregates: Any = None,
    snapshot_errors: Any = None,
    generated_at: Optional[str] = None,
    lang: Optional[str] = None,
    language: Optional[str] = None,
    context_case_id: Optional[str] = None,
    options: Optional[Mapping[str, Any]] = None,
    include_evidence: bool = True,
    kb_dir: Any = None,
) -> Dict[str, Any]:
    """Build a deterministic, read-only study-level ReportContext mapping.

    ``snapshots`` may be one v2 snapshot mapping, one path, or a list of
    mappings/paths/error records.  ``plan`` and ``stability_result`` may be
    mappings or JSON/YAML paths.  None of the inputs/objects/files are modified.
    Input/analysis errors are collected structurally in ``errors`` and degrade
    the reported status; they are never silently dropped.
    """
    issues: List[Dict[str, Any]] = []
    requested_language = resolve_language_pair(language=language, lang=lang)
    option_language: Any = None
    snapshot_warnings: List[str] = []
    sources_snapshots: List[Dict[str, Any]] = []
    options_obj: Optional[Dict[str, Any]] = None
    if options is not None:
        if isinstance(options, Mapping):
            options_obj = _json_copy(options)
            if plan is None:
                plan = options.get("plan")
            if stability_result is None:
                stability_result = options.get("stability_result")
            if saturation is None:
                saturation = options.get("saturation")
            if saturation_stats is None:
                saturation_stats = options.get("saturation_stats")
            if saturation_evidence is None:
                saturation_evidence = options.get("saturation_evidence")
            if aggregates is None:
                aggregates = options.get("aggregates")
            if snapshot_errors is None:
                snapshot_errors = options.get("snapshot_errors")
            if generated_at is None and options.get("generated_at") is not None:
                generated_at = str(options.get("generated_at"))
            option_language = options.get("language", options.get("lang"))
            if context_case_id is None and options.get("context_case_id") is not None:
                context_case_id = str(options.get("context_case_id"))
            if include_evidence is True and options.get("include_evidence") is False:
                include_evidence = False
            if kb_dir is None and options.get("kb_dir") is not None:
                kb_dir = options.get("kb_dir")
        else:
            issues.append(_issue("options_invalid_type",
                                 f"options must be a mapping when supplied; got {type(options).__name__}",
                                 severity="warning", source="options"))

    if requested_language is None and option_language is not None and str(option_language).strip() != "":
        requested_language = normalize_language(option_language)
    if requested_language is None:
        requested_language = "zh"

    # ----- inputs: plan --------------------------------------------------
    plan_obj: Optional[Dict[str, Any]] = None
    plan_source: Optional[Dict[str, Any]] = None
    if plan is not None:
        loaded, psrc, pissues, _ = _load_input(plan, kind="plan")
        issues.extend(pissues)
        if loaded is not None:
            plan_obj = loaded
            plan_source = psrc
        else:
            plan_source = psrc
        if plan_source is not None:
            plan_source["plan_id"] = plan_obj.get("plan_id") if isinstance(plan_obj, Mapping) else None
            plan_source["plan_hash"] = plan_obj.get("plan_hash") if isinstance(plan_obj, Mapping) else None
            plan_source["origin"] = (plan_source.get("origin") or "file")
    if plan_obj is not None:
        if not isinstance(plan_obj.get("cases"), list):
            issues.append(_issue("plan_cases_missing", "plan has no cases array", severity="warning", source="plan"))
        if not plan_obj.get("plan_hash"):
            issues.append(_issue("plan_hash_missing", "plan has no plan_hash", severity="warning", source="plan"))

    # ----- inputs: snapshots --------------------------------------------
    if snapshots is None:
        entries: List[Any] = []
    elif isinstance(snapshots, (Mapping, str, os.PathLike)):
        entries = [snapshots]
    else:
        try:
            entries = list(snapshots)
        except TypeError:
            issues.append(_issue("snapshots_invalid_type", f"snapshots must be a snapshot, path, or list; got {type(snapshots).__name__}",
                                 source="snapshots"))
            entries = []
    valid_snapshots: List[Dict[str, Any]] = []
    for i, entry in enumerate(entries):
        snap, src, sissues, swarn = _normalize_snapshot_entry(entry, i)
        issues.extend(sissues)
        if src is not None:
            src = _json_copy(src)
            sources_snapshots.append(src)
        if snap is not None and src is not None:
            cid, cfg_name = _snapshot_case_keys(snap)
            src["case_id"] = cid
            src["config_name"] = cfg_name
            src["legacy_flat"] = _snapshot_is_legacy(snap)
            src["snapshot_schema_version"] = snap.get("schema_version")
            legacy = _snapshot_is_legacy(snap)
            if legacy:
                snapshot_warnings.append(f"snapshot {cid or cfg_name or 'unknown'}: legacy flat normalized as partial input")
            valid_snapshots.append({"snapshot": snap, "source": src, "raw_case_id": cid, "config_name": cfg_name})

    # Explicit snapshot_errors parameter (list/dict/string).
    if snapshot_errors is not None:
        if isinstance(snapshot_errors, Mapping):
            err_items = [{"path": k, "error": v} for k, v in snapshot_errors.items()]
        elif isinstance(snapshot_errors, (str, bytes)):
            err_items = [{"error": snapshot_errors.decode("utf-8", "replace") if isinstance(snapshot_errors, bytes) else snapshot_errors}]
        else:
            try:
                err_items = list(snapshot_errors)
            except TypeError:
                err_items = [snapshot_errors]
        for ei in err_items:
            if isinstance(ei, Mapping):
                path = ei.get("path")
                msg = ei.get("error") or ei.get("message") or canonical_json(ei)
                code = ei.get("code") or "snapshot_input_error"
                cid = ei.get("case_id")
                issues.append(_issue(str(code), _text(msg), source="snapshot_input",
                                     case_id=str(cid) if cid is not None else None,
                                     path=str(path) if path is not None else None))
            else:
                issues.append(_issue("snapshot_input_error", _text(ei), source="snapshot_input"))

    # ----- inputs: stability_result -------------------------------------
    stab_obj: Optional[Dict[str, Any]] = None
    stab_source: Optional[Dict[str, Any]] = None
    stability_present = stability_result is not None
    if stability_result is not None:
        loaded, ssrc, sissues, _ = _load_input(stability_result, kind="stability_result")
        issues.extend(sissues)
        if loaded is not None:
            stab_obj = loaded
        stab_source = ssrc
        if stab_source is not None:
            stab_source["schema_version"] = stab_obj.get("schema_version") if isinstance(stab_obj, Mapping) else None
            stab_source["status"] = stab_obj.get("status") if isinstance(stab_obj, Mapping) else None
            stab_source["plan_hash"] = stab_obj.get("plan_hash") if isinstance(stab_obj, Mapping) else None

    # ----- inputs: aggregates -------------------------------------------
    aggregates_obj: Optional[Any] = None
    if aggregates is not None:
        if isinstance(aggregates, Mapping):
            aggregates_obj = _json_copy(aggregates)
        else:
            issues.append(_issue("aggregates_invalid_type",
                                 f"aggregates must be a mapping when supplied; got {type(aggregates).__name__}",
                                 severity="warning", source="aggregates"))

    # ----- plan cases and matching --------------------------------------
    # ----- inputs: saturation statistics (optional; old contexts unchanged) -
    saturation_supplied = any(x is not None for x in (saturation, saturation_stats, saturation_evidence))
    saturation_block: Optional[Dict[str, Any]] = None
    saturation_sources: List[Dict[str, Any]] = []
    if saturation_supplied:
        from cfdautopipe import report_saturation as _rsat
        _sat_snapshot = None
        if len(valid_snapshots) == 1:
            _sat_entry = valid_snapshots[0]
            _sat_path = (_sat_entry.get("source") or {}).get("path")
            _sat_snapshot = _sat_path if _sat_path else _sat_entry["snapshot"]
        saturation_block = _rsat.normalize_saturation(
            saturation, stats=saturation_stats, evidence=saturation_evidence,
            snapshot=_sat_snapshot)
        saturation_sources = [s for s in saturation_block.get("sources", []) if isinstance(s, Mapping)]

    plan_cases: List[Dict[str, Any]] = []
    if plan_obj is not None and isinstance(plan_obj.get("cases"), list):
        for pc in plan_obj["cases"]:
            if isinstance(pc, Mapping):
                plan_cases.append(_json_copy(pc))
    plan_lookup: Dict[str, Dict[str, Any]] = {}
    for pc in plan_cases:
        cid = pc.get("case_id")
        cfg = pc.get("config_name")
        if cid is not None:
            plan_lookup.setdefault(str(cid), pc)
        if cfg is not None and str(cfg) != str(cid):
            if str(cfg) in plan_lookup and str(plan_lookup[str(cfg)].get("case_id")) != str(cid):
                issues.append(_issue("plan_config_name_duplicate",
                                     f"plan config_name {cfg!r} maps to multiple plan case_ids",
                                     severity="error", source="plan"))
            else:
                plan_lookup.setdefault(str(cfg), pc)

    def _match_plan_case(entry: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        snap = entry["snapshot"]
        case = snap.get("case") if isinstance(snap.get("case"), Mapping) else {}
        keys: List[str] = []
        for k in (entry.get("raw_case_id"), case.get("case_id"), case.get("name"), entry.get("config_name")):
            if k is not None and str(k) != "":
                keys.append(str(k))
        for k in keys:
            if k in plan_lookup:
                return plan_lookup[k]
        return None

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    plan_case_by_id: Dict[str, Dict[str, Any]] = {}
    for pc in plan_cases:
        pcid = pc.get("case_id")
        pid = str(pcid) if pcid is not None else str(pc.get("config_name") or "unknown")
        plan_case_by_id.setdefault(pid, pc)
    for entry in valid_snapshots:
        pc = _match_plan_case(entry)
        if pc is not None:
            target_id = str(pc.get("case_id") or pc.get("config_name") or entry.get("raw_case_id") or "unknown")
            entry["matched_plan_case"] = pc
        else:
            target_id = str(entry.get("raw_case_id") or entry.get("config_name") or "unknown")
            entry["matched_plan_case"] = None
        entry["target_case_id"] = target_id
        grouped.setdefault(target_id, []).append(entry)
        if pc is None and plan_cases:
            issues.append(_issue("snapshot_not_in_plan", f"snapshot case_id={target_id!r} is not present in plan",
                                 severity="warning", source="snapshot", case_id=target_id))

    # ----- assemble case entries ----------------------------------------
    case_entries: List[Dict[str, Any]] = []
    all_case_ids = set(grouped.keys()) | set(plan_case_by_id.keys())
    for cid in sorted(all_case_ids):
        plan_case = plan_case_by_id.get(cid)
        entries_for_case = grouped.get(cid, [])
        case_issues: List[Dict[str, Any]] = []
        case_status = "NOT_RUN"
        raw_status = "NOT_RUN"
        case: Dict[str, Any] = {
            "case_id": cid,
            "config_name": (plan_case.get("config_name") if isinstance(plan_case, Mapping) else None),
            "roles": _json_copy(plan_case.get("roles")) if isinstance(plan_case, Mapping) and plan_case.get("roles") is not None else [],
            "plan_case": _json_copy(plan_case) if plan_case is not None else None,
            "planned_conditions": _json_copy(plan_case.get("conditions")) if isinstance(plan_case, Mapping) and isinstance(plan_case.get("conditions"), Mapping) else None,
            "snapshot_present": False,
            "snapshot_sources": [],
            "snapshot_path": None,
            "snapshot_sha256": None,
            "status": "NOT_RUN",
            "raw_status": "NOT_RUN",
            "derived_status": "NOT_RUN",
            "run": {},
            "conditions": {},
            "reference": {},
            "axes": None,
            "sign": None,
            "conventions": None,
            "coefficients": {},
            "forces": None,
            "moments": None,
            "residuals": {"final": None, "samples": None, "window": None, "source": None,
                          "files": None, "meta": None, "equations": [], "last_by_equation": {}},
            "convergence": {},
            "converged": None,
            "convergence_claimed": None,
            "iterations": None,
            "wall_time_s": None,
            "quality": {},
            "caveats": [],
            "warnings": [],
            "snapshot_stability": {},
            "stability": None,
            "derived": None,
            "stability_case": None,
            "artifacts": [],
            "model": {},
            "input": {},
            "solver": {},
            "legacy_flat": False,
            "simulated": False,
            "backend": None,
            "scenario": None,
            "snapshot_schema_version": None,
            "analysis_type": None,
            "issues": [],
            "flags": {
                "snapshot_present": False,
                "converged": None,
                "strict_convergence": False,
                "forces_complete": False,
                "moments_complete": False,
                "derived_present": False,
            },
        }
        if plan_case is not None and not isinstance(plan_case, Mapping):
            pass

        if len(entries_for_case) == 1:
            ent = entries_for_case[0]
            snap = ent["snapshot"]
            case.update(_snapshot_summary(snap))
            case["snapshot_present"] = True
            case["snapshot_sources"] = [_json_copy(ent["source"])]
            case["snapshot_path"] = ent["source"].get("path")
            case["snapshot_sha256"] = ent["source"].get("sha256")
            if plan_case is not None:
                case["config_name"] = plan_case.get("config_name") or ent.get("config_name") or case.get("config_name")
                if plan_case.get("conditions") is not None:
                    case["planned_conditions"] = _json_copy(plan_case.get("conditions"))
                # attach plan conventions/axes/sign if snapshot lacks explicit ones
                plan_conv = ((plan_case.get("conditions") or {}).get("conventions")
                             if isinstance(plan_case.get("conditions"), Mapping) else None)
                if plan_conv is None and isinstance(plan_obj, Mapping):
                    plan_study = plan_obj.get("study") if isinstance(plan_obj.get("study"), Mapping) else {}
                    plan_conv = plan_obj.get("conventions") or plan_study.get("conventions")
                case["conventions"] = _json_copy(plan_conv)
            if case["axes"] is None:
                plan_study = plan_obj.get("study") if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("study"), Mapping) else {}
                case["axes"] = _json_copy(plan_study.get("axes"))
            if case["sign"] is None:
                ref_sign = case["reference"].get("sign") if isinstance(case["reference"], Mapping) else None
                case["sign"] = _json_copy(ref_sign) if ref_sign is not None else _json_copy((plan_obj or {}).get("conventions")) if isinstance(plan_obj, Mapping) else None
            raw_status, flags = _snapshot_status(snap, cid, case_issues)
            raw_status = _status_or(raw_status, "WARN")
            case["raw_status"] = raw_status
            case["flags"].update({
                "snapshot_present": True,
                "converged": snap.get("converged"),
                "strict_convergence": bool(snap.get("converged") is True
                                           and (snap.get("convergence") or {}).get("state") == "converged"
                                           and (snap.get("convergence") or {}).get("severity") == "ok"),
                "forces_complete": bool(flags.get("forces_complete")),
                "moments_complete": bool(flags.get("moments_complete")),
            })
            # planned vs measured condition consistency (warning only; never rewrite measured values)
            planned = case.get("planned_conditions")
            mismatch_found = False
            if isinstance(planned, Mapping):
                for key in ("mach", "alpha_deg", "beta_deg"):
                    pv = planned.get(key)
                    av = (case.get("conditions") or {}).get(key)
                    if pv is not None and av is not None and _finite_number(pv) is not None and _finite_number(av) is not None:
                        if abs(float(pv) - float(av)) > 1e-6:
                            mismatch_found = True
                            case_issues.append(_issue("planned_vs_snapshot_condition_mismatch",
                                                      f"planned {key}={pv} differs from snapshot {key}={av}",
                                                      severity="warning", source="report_context", case_id=cid,
                                                      field=key, planned=_json_copy(pv), actual=_json_copy(av)))
            if mismatch_found:
                raw_status = _worst_status([raw_status, "WARN"])
                case["raw_status"] = raw_status
            # artifacts for figures
            for art in case.get("artifacts") or []:
                if isinstance(art, Mapping):
                    p = art.get("path")
                    if isinstance(p, str) and p.lower().endswith((".png", ".jpg", ".jpeg", ".svg")):
                        if art.get("exists") is not False:
                            pass  # figures list assembled from artifacts below
        elif len(entries_for_case) > 1:
            # duplicate snapshots for one case: identical => WARN; conflicting => FAIL
            sources = [_json_copy(e["source"]) for e in entries_for_case]
            sources_sorted = sorted(sources, key=lambda s: (str(s.get("path") or ""), str(s.get("sha256") or ""), str(s.get("origin") or "")))
            case["snapshot_sources"] = sources_sorted
            # compare normalized contents (canonical), not just source bytes
            normalized_hashes = [_json_copy(e["snapshot"]) for e in entries_for_case]
            same = all(canonical_json(x) == canonical_json(normalized_hashes[0]) for x in normalized_hashes[1:])
            case["snapshot_present"] = True
            if same:
                raw_status = "WARN"
                case_issues.append(_issue("duplicate_snapshot_identical",
                                          f"{len(entries_for_case)} identical snapshots supplied for case {cid!r}; not merged silently",
                                          severity="warning", source="snapshot", case_id=cid,
                                          snapshot_count=len(entries_for_case)))
            else:
                raw_status = "FAIL"
                case_issues.append(_issue("duplicate_snapshot_conflict",
                                          f"{len(entries_for_case)} conflicting snapshots supplied for case {cid!r}; refusing to choose one",
                                          severity="error", source="snapshot", case_id=cid,
                                          snapshot_count=len(entries_for_case)))
                case["snapshot_path"] = None
                case["snapshot_sha256"] = None
            case["raw_status"] = raw_status
        else:
            # plan case without a snapshot: explicit NOT_RUN, never fabricate
            if plan_case is not None:
                case["config_name"] = plan_case.get("config_name")
                raw_status = "NOT_RUN"
                case_issues.append(_issue("missing_snapshot",
                                          f"no snapshot supplied for plan case {cid!r}",
                                          severity="warning", source="snapshot", case_id=cid))
                case["raw_status"] = raw_status
            else:
                raw_status = "NOT_RUN"
                case["raw_status"] = raw_status

        # Attach derived stability later? We need stability case map first; build after loop.
        case["issues"] = case_issues
        case_entries.append(case)

    # ----- stability_result normalization & merge -----------------------
    stability_issues: List[Dict[str, Any]] = []
    stab_cases_raw: List[Dict[str, Any]] = []
    stab_case_by_id: Dict[str, Dict[str, Any]] = {}
    stab_case_duplicates: List[str] = []
    stab_status = "NOT_RUN"
    stab_metrics: List[Dict[str, Any]] = []
    stab_derivatives: Dict[str, Any] = {}
    stab_main: Dict[str, Any] = {}
    stab_other: Dict[str, Any] = {}
    if stability_present and stab_obj is None:
        # load/read error already recorded; stay NOT_RUN and keep error
        stab_status = "NOT_RUN"
    if stab_obj is not None:
        raw_st = stab_obj.get("status")
        if raw_st not in VALID_STATUSES:
            stability_issues.append(_issue("stability_status_invalid",
                                           f"stability_result.status invalid: {raw_st!r}; display FAIL",
                                           severity="error", source="stability_result"))
            stab_status = "FAIL"
        else:
            stab_status = raw_st
        if stab_obj.get("schema_version") is None:
            stability_issues.append(_issue("stability_schema_missing", "stability_result.schema_version missing",
                                           severity="warning", source="stability_result"))
        # plan consistency checks (do not alter result)
        if isinstance(plan_obj, Mapping):
            plan_hash = plan_obj.get("plan_hash")
            stab_plan_hash = stab_obj.get("plan_hash")
            if plan_hash and stab_plan_hash and plan_hash != stab_plan_hash:
                stability_issues.append(_issue("stability_plan_hash_mismatch",
                                               f"stability_result plan_hash {stab_plan_hash!r} differs from plan.plan_hash {plan_hash!r}",
                                               severity="error", source="stability_result"))
            if plan_obj.get("plan_id") is not None and stab_obj.get("plan_id") is not None:
                if str(plan_obj.get("plan_id")) != str(stab_obj.get("plan_id")):
                    stability_issues.append(_issue("stability_plan_id_mismatch",
                                                   f"stability_result plan_id {stab_obj.get('plan_id')!r} differs from plan.plan_id {plan_obj.get('plan_id')!r}",
                                                   severity="error", source="stability_result"))
        raw_cases = stab_obj.get("cases")
        if raw_cases is None:
            raw_cases = []
        if not isinstance(raw_cases, list):
            stability_issues.append(_issue("stability_cases_invalid", "stability_result.cases must be a list",
                                           severity="error", source="stability_result"))
            raw_cases = []
        for sc in raw_cases:
            if not isinstance(sc, Mapping):
                stability_issues.append(_issue("stability_case_invalid", "stability_result.cases entry is not a mapping",
                                               severity="error", source="stability_result"))
                continue
            scopy = _json_copy(sc)
            stab_cases_raw.append(scopy)
            scid = scopy.get("case_id")
            if scid is not None:
                scid_s = str(scid)
                if scid_s in stab_case_by_id:
                    stab_case_duplicates.append(scid_s)
                    stability_issues.append(_issue("duplicate_stability_case_id",
                                                   f"stability_result has duplicate case_id {scid_s!r}",
                                                   severity="error", source="stability_result", case_id=scid_s))
                else:
                    stab_case_by_id[scid_s] = scopy
            else:
                stability_issues.append(_issue("stability_case_id_missing", "stability_result case has no case_id",
                                               severity="error", source="stability_result"))
            sc_status_top = scopy.get("status")
            sc_status_block = scopy.get("stability") if isinstance(scopy.get("stability"), Mapping) else {}
            sc_status_effective = sc_status_top if sc_status_top is not None else sc_status_block.get("status")
            if sc_status_effective not in VALID_STATUSES:
                stability_issues.append(_issue("stability_case_status_invalid",
                                               f"stability_result case {scid!r} has invalid/missing status {sc_status_effective!r}",
                                               severity="error", source="stability_result",
                                               case_id=str(scid) if scid is not None else None))
            # compare stability case snapshot provenance to context snapshot when both exist
            tgt = str(scid) if scid is not None else None
            if tgt is not None and tgt in {c["case_id"] for c in case_entries}:
                c = next(x for x in case_entries if x["case_id"] == tgt)
                if c.get("snapshot_present") and c.get("snapshot_sha256"):
                    ssh = scopy.get("snapshot_sha256")
                    if ssh and ssh != c.get("snapshot_sha256"):
                        stability_issues.append(_issue("stability_snapshot_hash_mismatch",
                                                       f"stability case {tgt!r} refers to snapshot sha {ssh} but context snapshot sha is {c.get('snapshot_sha256')}",
                                                       severity="error", source="stability_result", case_id=tgt))
                sp = scopy.get("snapshot_path")
                cp = c.get("snapshot_path")
                if sp and cp and str(sp) != str(cp) and not scopy.get("snapshot_sha256"):
                    stability_issues.append(_issue("stability_snapshot_path_mismatch",
                                                   f"stability case {tgt!r} refers to snapshot path {sp!r} but context snapshot path is {cp!r}",
                                                   severity="error", source="stability_result", case_id=tgt))
        stab_metrics = _stability_metrics(stab_obj, stability_issues, present=True)
        norm_by_id = {str(m.get("id")): m for m in stab_metrics if isinstance(m, Mapping)}

        def _public_metric(mid: str, raw: Any) -> Dict[str, Any]:
            nm = norm_by_id.get(mid)
            if nm is None:
                nm = _normalize_metric_entry(mid, raw, "stability_result", stability_issues)
                norm_by_id[mid] = nm
            if isinstance(raw, Mapping):
                out = _json_copy(raw)
                out["status"] = nm["status"]
                out["value"] = nm["value"]
                out.setdefault("unit", nm.get("unit"))
                out["reasons"] = list(nm.get("reasons") or [])
                out["caveats"] = list(nm.get("caveats") or [])
                out["source_runs"] = list(nm.get("source_runs") or [])
                out["inputs_used"] = _json_copy(nm.get("inputs_used") or {})
                return out
            return _json_copy(nm)

        d = stab_obj.get("derivatives")
        stab_derivatives = ({str(k): _public_metric(str(k), v) for k, v in sorted(d.items())}
                            if isinstance(d, Mapping) else {})
        for mid in ("center_of_pressure", "neutral_point", "static_margin", "trim"):
            stab_main[mid] = _public_metric(mid, stab_obj.get(mid)) if mid in stab_obj else _json_copy(norm_by_id[mid])
        raw_other = stab_obj.get("other_derived")
        stab_other = ({str(k): _public_metric(str(k), v) for k, v in sorted(raw_other.items())}
                      if isinstance(raw_other, Mapping) else {})
    elif not stability_present:
        stab_metrics = _stability_metrics({}, stability_issues, present=False)

    # merge stability into cases
    matched_stab_ids: set[str] = set()
    case_ids = {c["case_id"] for c in case_entries}
    for case in case_entries:
        cid = case["case_id"]
        sc = stab_case_by_id.get(cid)
        if sc is None and case.get("config_name") in stab_case_by_id:
            sc = stab_case_by_id.get(str(case.get("config_name")))
        if sc is not None:
            matched_stab_ids.add(str(sc.get("case_id")))
            case["stability_case"] = _json_copy(sc)
            if isinstance(sc.get("metrics"), Mapping):
                sanitized_metrics: Dict[str, Any] = {}
                for mk, mv in sc.get("metrics").items():
                    mnm = _normalize_metric_entry(str(mk), mv, "stability_result", stability_issues)
                    if isinstance(mv, Mapping):
                        mout = _json_copy(mv)
                        mout["status"] = mnm["status"]
                        mout["value"] = mnm["value"]
                        mout.setdefault("unit", mnm.get("unit"))
                        mout["reasons"] = list(mnm.get("reasons") or [])
                        mout["caveats"] = list(mnm.get("caveats") or [])
                        mout["source_runs"] = list(mnm.get("source_runs") or [])
                        sanitized_metrics[str(mk)] = mout
                    else:
                        sanitized_metrics[str(mk)] = mnm
                case["derived"] = sanitized_metrics
            else:
                case["derived"] = None
            dst = sc.get("status") if sc.get("status") in VALID_STATUSES else (
                sc.get("stability", {}).get("status") if isinstance(sc.get("stability"), Mapping)
                and sc.get("stability", {}).get("status") in VALID_STATUSES else "NOT_RUN")
            case["stability"] = _json_copy(sc.get("stability")) if isinstance(sc.get("stability"), Mapping) else None
            if isinstance(case["stability"], dict):
                cst = _status_or(case["stability"].get("status"), "NOT_RUN")
                case["stability"]["status"] = cst
                if cst in ("NOT_RUN", "FAIL"):
                    for k in ("C_N", "C_m", "C_m_CG"):
                        case["stability"][k] = None
            else:
                case["stability"] = {
                    "status": _status_or(dst, "NOT_RUN"),
                    "C_N": None, "C_m": None, "C_m_CG": None,
                    "reasons": _json_copy(sc.get("reasons")) if isinstance(sc.get("reasons"), list) else [],
                    "caveats": _json_copy(sc.get("caveats")) if isinstance(sc.get("caveats"), list) else [],
                    "source": "stability_result",
                }
            case["derived_status"] = dst
            case["flags"]["derived_present"] = True
            if isinstance(case["derived"], Mapping):
                for k, m in case["derived"].items():
                    if isinstance(m, Mapping) and m.get("status") in VALID_STATUSES:
                        pass
        else:
            if stability_present and stab_obj is not None:
                case_issue_msg = "case not present in stability_result; derived status NOT_RUN"
                if case["snapshot_present"] or case.get("plan_case") is not None:
                    case["issues"].append(_issue("stability_case_missing", case_issue_msg,
                                                 severity="warning", source="stability_result", case_id=cid))
            case["derived_status"] = "NOT_RUN"
            if case["snapshot_present"]:
                # snapshot stability block is a solver placeholder, not a derivation
                case["stability"] = _json_copy(case.get("snapshot_stability")) if isinstance(case.get("snapshot_stability"), Mapping) else None
                if isinstance(case["stability"], dict):
                    case["stability"].setdefault("source", "snapshot_placeholder")
            else:
                case["stability"] = {
                    "status": "NOT_RUN", "C_N": None, "C_m": None, "C_m_CG": None,
                    "reasons": ["no snapshot or stability_result for case"], "caveats": [],
                    "source": "report_context",
                }
        # case aggregate status: never PASS while derived is NOT_RUN/WARN/FAIL or raw not PASS
        raw_st = _status_or(case.get("raw_status"), "NOT_RUN")
        dst = _status_or(case.get("derived_status"), "NOT_RUN")
        case["status"] = _worst_status([raw_st, dst])
        case["flags"]["derived_status"] = dst
        case["flags"]["raw_status"] = raw_st

    for scopy in stab_cases_raw:
        scid = str(scopy.get("case_id")) if scopy.get("case_id") is not None else None
        if scid is not None and scid not in case_ids and scid not in {
                str(c.get("config_name")) for c in case_entries if c.get("config_name") is not None}:
            stability_issues.append(_issue("stability_case_unmatched",
                                           f"stability_result case {scid!r} has no matching plan case or snapshot",
                                           severity="warning", source="stability_result", case_id=scid))

    # aggregate case issues into global lists
    for case in case_entries:
        issues.extend(case.get("issues") or [])
        for w in case.get("warnings") or []:
            snapshot_warnings.append(f"{case['case_id']}: {_text(w)}")
        for cav in case.get("caveats") or []:
            if isinstance(cav, Mapping):
                msg = _text(cav.get("message"))
                if msg:
                    snapshot_warnings.append(f"{case['case_id']}: {msg}")

    issues.extend(stability_issues)

    # ----- derive context checks/status ---------------------------------
    fatal_issues = [x for x in issues if x.get("severity") == "error"]
    warning_issues = [x for x in issues if x.get("severity") != "error"]
    case_statuses = [c["status"] for c in case_entries]
    derived_case_statuses = [c.get("derived_status", "NOT_RUN") for c in case_entries]

    if stability_present:
        if stab_obj is None:
            derived_overall = "NOT_RUN"
        else:
            derived_overall = _status_or(stab_status, "FAIL")
    else:
        derived_overall = "NOT_RUN"

    def _context_check(cid: str, status: str, message: str) -> Dict[str, Any]:
        return {"id": cid, "status": _status_or(status, "NOT_RUN"), "message": message, "source": "report_context"}

    checks: List[Dict[str, Any]] = []
    if saturation_block is not None:
        checks.append(_context_check(
            "saturation", _status_or(saturation_block.get("status"), "NOT_RUN"),
            f"saturation statistics report status={saturation_block.get('status')}; "
            f"validation_grade={saturation_block.get('validation_grade')} "
            f"(report layer only; missing fields: {len(saturation_block.get('missing_fields') or [])})"))
    # per-case snapshot quality checks (from snapshot quality.checks)
    for case in case_entries:
        q = case.get("quality") if isinstance(case.get("quality"), Mapping) else {}
        qchecks = q.get("checks") if isinstance(q.get("checks"), list) else []
        for qc in qchecks:
            if isinstance(qc, Mapping):
                checks.append({
                    "case_id": case["case_id"],
                    "id": f"{case['case_id']}.{_text(qc.get('id') or qc.get('name') or 'check')}",
                    "check": _json_copy(qc.get("id") or qc.get("name")),
                    "status": _status_or(qc.get("status"), "NOT_RUN"),
                    "message": _text(qc.get("message")),
                    "source": "snapshot",
                })
    # context-level checks
    if fatal_issues:
        inputs_status = "FAIL"
    elif warning_issues and (entries or plan_obj is not None or stability_present):
        inputs_status = "WARN"
    elif not valid_snapshots and not plan_cases:
        inputs_status = "NOT_RUN"
    else:
        inputs_status = "PASS"
    checks.append(_context_check("inputs", inputs_status,
                                 f"{len(valid_snapshots)} valid snapshot(s), {len(fatal_issues)} error(s), {len(warning_issues)} warning issue(s)"))
    if any(x.get("code") in ("duplicate_snapshot_conflict", "duplicate_stability_case_id",
                             "stability_snapshot_hash_mismatch", "stability_snapshot_path_mismatch")
           for x in issues):
        checks.append(_context_check("snapshot_consistency", "FAIL", "conflicting/duplicate inputs detected"))
    elif any(x.get("code") in ("missing_snapshot", "legacy_flat_snapshot", "snapshot_not_in_plan",
                              "stability_plan_hash_mismatch", "stability_plan_id_mismatch",
                              "stability_case_missing", "stability_case_unmatched")
             for x in issues):
        checks.append(_context_check("snapshot_consistency", "WARN", "snapshot/stability coverage or provenance warning"))
    elif valid_snapshots:
        checks.append(_context_check("snapshot_consistency", "PASS", "snapshot inputs consistent with plan"))
    else:
        checks.append(_context_check("snapshot_consistency", "NOT_RUN", "no valid snapshot supplied"))
    checks.append(_context_check("plan", "NOT_RUN" if plan_obj is None and not any(x.get("source") == "plan" and x.get("severity") == "error" for x in issues)
                                 else ("FAIL" if any(x.get("source") == "plan" and x.get("severity") == "error" for x in issues) else "PASS"),
                                 "plan supplied" if plan_obj is not None else "plan not supplied or unreadable"))
    if stability_present:
        if any(x.get("source") == "stability_result" and x.get("severity") == "error" for x in issues):
            checks.append(_context_check("stability", "FAIL", "stability_result invalid or inconsistent"))
        else:
            checks.append(_context_check("stability", derived_overall,
                                         f"stability_result status={derived_overall}"))
    else:
        checks.append(_context_check("stability", "NOT_RUN", "stability_result not supplied"))
    if derived_case_statuses:
        checks.append(_context_check("derived_outputs", _worst_status(derived_case_statuses),
                                     f"derived statuses: {sorted(set(derived_case_statuses))}"))
    else:
        checks.append(_context_check("derived_outputs", derived_overall, "no case derivations available"))

    # aggregate status: FAIL > WARN/NOT_RUN > PASS, never PASS when not converged/warnings
    if fatal_issues or "FAIL" in case_statuses or derived_overall == "FAIL":
        context_status = "FAIL"
    elif not case_entries and derived_overall == "NOT_RUN" and not warning_issues:
        context_status = "NOT_RUN"
    elif warning_issues or any(s in ("WARN", "NOT_RUN") for s in case_statuses) or derived_overall in ("WARN", "NOT_RUN"):
        context_status = "WARN"
    elif saturation_block is not None and saturation_block.get("status") != "PASS":
        context_status = "WARN"
    elif case_entries and all(s == "PASS" for s in case_statuses) and derived_overall == "PASS":
        context_status = "PASS"
    elif not case_entries:
        context_status = "NOT_RUN"
    else:
        context_status = "WARN"

    # ----- aggregate warnings/caveats/errors ----------------------------
    errors: List[Dict[str, Any]] = []
    for iss in issues:
        item = _json_copy(iss)
        item["severity"] = "error" if item.get("severity") == "error" else "warning"
        errors.append(item)
    errors.sort(key=lambda e: (str(e.get("case_id") or ""), str(e.get("code") or ""),
                               str(e.get("source") or ""), str(e.get("path") or ""), str(e.get("message") or "")))

    caveats: List[Dict[str, Any]] = []
    for case in case_entries:
        for cav in case.get("caveats") or []:
            if isinstance(cav, Mapping):
                caveats.append({
                    "case_id": case["case_id"],
                    "id": _text(cav.get("id") or cav.get("code") or "snapshot_caveat"),
                    "severity": _text(cav.get("severity") or "warning"),
                    "message": _text(cav.get("message") or cav.get("detail") or cav.get("msg")),
                    "source": "snapshot",
                })
            else:
                caveats.append({"case_id": case["case_id"], "id": "snapshot_caveat", "severity": "warning",
                                "message": _text(cav), "source": "snapshot"})
    if stab_obj is not None:
        st_cav = stab_obj.get("caveats")
        if isinstance(st_cav, list):
            for cav in st_cav:
                if isinstance(cav, Mapping):
                    caveats.append({"id": _text(cav.get("id") or "stability_caveat"),
                                    "severity": _text(cav.get("severity") or "warning"),
                                    "message": _text(cav.get("message") or cav.get("detail") or ""),
                                    "source": "stability_result"})
                else:
                    caveats.append({"id": "stability_caveat", "severity": "warning",
                                    "message": _text(cav), "source": "stability_result"})
        # include metric caveats for derived metrics that are not PASS/are present
        for m in stab_metrics:
            for msg in m.get("caveats") or []:
                if msg:
                    caveats.append({"id": f"stability_{m['id']}_caveat", "severity": "warning",
                                    "message": _text(msg), "source": "stability_result", "metric": m["id"]})
    for iss in errors:
        if iss.get("severity") == "warning":
            caveats.append({"id": str(iss.get("code")), "severity": "warning",
                            "message": str(iss.get("message")),
                            "source": "report_context",
                            **({"case_id": iss["case_id"]} if iss.get("case_id") is not None else {})})
    # dedupe caveats deterministically
    seen_cav = set()
    uniq_caveats: List[Dict[str, Any]] = []
    for c in caveats:
        key = (str(c.get("case_id") or ""), str(c.get("id") or ""), str(c.get("severity") or ""),
               str(c.get("message") or ""), str(c.get("source") or ""))
        if key in seen_cav:
            continue
        seen_cav.add(key)
        uniq_caveats.append(c)
    uniq_caveats.sort(key=lambda c: (str(c.get("case_id") or ""), str(c.get("id") or ""),
                                     str(c.get("severity") or ""), str(c.get("message") or ""), str(c.get("source") or "")))
    caveats = uniq_caveats

    warnings_list: List[str] = []
    for w in snapshot_warnings:
        if w:
            warnings_list.append(str(w))
    if stab_obj is not None:
        for w in stab_obj.get("warnings") or []:
            warnings_list.append(_text(w))
    for iss in errors:
        if iss.get("severity") == "warning":
            warnings_list.append(_text(iss.get("message")))
    if not entries and not plan_cases:
        warnings_list.append("no snapshots supplied")
    warnings_list = sorted(set(w for w in warnings_list if w))

    # ----- stability context block --------------------------------------
    if stab_obj is not None:
        stability_block: Dict[str, Any] = {
            "present": True,
            "status": stab_status,
            "schema_version": _json_copy(stab_obj.get("schema_version")),
            "domain": _json_copy(stab_obj.get("domain")),
            "analysis_type": _json_copy(stab_obj.get("analysis_type")),
            "module": _json_copy(stab_obj.get("module")),
            "ok": _json_copy(stab_obj.get("ok")),
            "needs_input": _json_copy(stab_obj.get("needs_input")),
            "plan_id": _json_copy(stab_obj.get("plan_id")),
            "template_id": _json_copy(stab_obj.get("template_id")),
            "plan_hash": _json_copy(stab_obj.get("plan_hash")),
            "plan_hash_declared": _json_copy(stab_obj.get("plan_hash_declared")),
            "plan_hash_recomputed": _json_copy(stab_obj.get("plan_hash_recomputed")),
            "plan_hash_matches": _json_copy(stab_obj.get("plan_hash_matches")),
            "units": _json_copy(stab_obj.get("units")),
            "binding": _json_copy(stab_obj.get("binding")),
            "conventions": _json_copy(stab_obj.get("conventions")),
            "cg": _json_copy(stab_obj.get("cg")),
            "delta_model": _json_copy(stab_obj.get("delta_model")),
            "derivatives": stab_derivatives,
            "center_of_pressure": stab_main.get("center_of_pressure"),
            "neutral_point": stab_main.get("neutral_point"),
            "static_margin": stab_main.get("static_margin"),
            "trim": stab_main.get("trim"),
            "other_derived": stab_other,
            "metrics": stab_metrics,
            "cases": _json_copy(stab_cases_raw),
            "warnings": _json_copy(stab_obj.get("warnings")) if isinstance(stab_obj.get("warnings"), list) else [],
            "caveats": _json_copy(stab_obj.get("caveats")) if isinstance(stab_obj.get("caveats"), list) else [],
            "questions": _json_copy(stab_obj.get("questions")) if isinstance(stab_obj.get("questions"), list) else [],
            "input_issues": _json_copy(stab_obj.get("input_issues")) if isinstance(stab_obj.get("input_issues"), list) else [],
            "input_errors": _json_copy(stab_obj.get("input_errors")) if isinstance(stab_obj.get("input_errors"), list) else [],
            "narrative": _json_copy(stab_obj.get("narrative")),
            "limitations": _json_copy(stab_obj.get("limitations")) if isinstance(stab_obj.get("limitations"), list) else [],
            "source": _json_copy(stab_source),
            "unmatched_case_ids": [str(x.get("case_id")) for x in stab_cases_raw
                                   if x.get("case_id") is not None
                                   and str(x.get("case_id")) not in {c["case_id"] for c in case_entries if c.get("case_id") is not None}
                                   and str(x.get("case_id")) not in {str(c.get("config_name")) for c in case_entries if c.get("config_name") is not None}],
        }
    else:
        placeholder_reason = "stability_result_not_supplied" if not stability_present else "stability_result_unreadable"
        def _ph(mid: str) -> Dict[str, Any]:
            return {"status": "NOT_RUN", "value": None, "unit": _DERIVED_UNITS.get(mid),
                    "reasons": [placeholder_reason], "caveats": [], "source_runs": []}
        stability_block = {
            "present": False,
            "status": "NOT_RUN",
            "schema_version": None,
            "domain": DOMAIN,
            "analysis_type": None,
            "module": None,
            "plan_id": None,
            "template_id": None,
            "plan_hash": None,
            "plan_hash_declared": None,
            "plan_hash_recomputed": None,
            "plan_hash_matches": None,
            "units": {"alpha": "deg", "delta": "deg", "position": "m",
                      "coefficients": "dimensionless"},
            "binding": None,
            "conventions": None,
            "cg": None,
            "delta_model": None,
            "derivatives": {mid: _ph(mid) for mid in
                            ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG", "C_m_delta", "C_N_delta")},
            "center_of_pressure": _ph("center_of_pressure"),
            "neutral_point": _ph("neutral_point"),
            "static_margin": _ph("static_margin"),
            "trim": _ph("trim"),
            "other_derived": {},
            "metrics": stab_metrics,
            "cases": [],
            "warnings": [],
            "caveats": [],
            "questions": [],
            "input_issues": [],
            "input_errors": [],
            "narrative": None,
            "limitations": [],
            "source": _json_copy(stab_source) if stab_source is not None else None,
            "unmatched_case_ids": [],
        }

    # ----- build sections/tables/meta -----------------------------------
    plan_summary: Optional[Dict[str, Any]] = None
    if plan_obj is not None:
        plan_summary = _json_copy(plan_obj)
    goal = plan_obj.get("goal") if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("goal"), Mapping) else {}
    study = plan_obj.get("study") if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("study"), Mapping) else {}
    plan_id = plan_obj.get("plan_id") if isinstance(plan_obj, Mapping) else None
    plan_hash = plan_obj.get("plan_hash") if isinstance(plan_obj, Mapping) else None
    template = plan_obj.get("template") if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("template"), Mapping) else {}
    # Prefer explicit analysis-type declarations from the result/stability
    # evidence over a plan template id (a template id such as
    # ``fin_static_stability_trim`` is a method template, not necessarily the
    # analysis type of the actual run).
    analysis_type = None
    if isinstance(stab_obj, Mapping) and stab_obj.get("analysis_type"):
        analysis_type = stab_obj.get("analysis_type")
    if not analysis_type and isinstance(goal, Mapping) and goal.get("analysis_type"):
        analysis_type = goal.get("analysis_type")
    if not analysis_type:
        for _entry in valid_snapshots:
            _atype = _entry["snapshot"].get("analysis_type")
            if isinstance(_atype, str) and _atype.strip():
                analysis_type = _atype
                break
    if not analysis_type and isinstance(template, Mapping):
        analysis_type = template.get("analysis_type") or template.get("id")
    if not analysis_type:
        analysis_type = "study_report"
    primary_case_id = context_case_id or plan_id or (
        case_entries[0]["case_id"] if case_entries else None) or "report-context"

    # case rows
    def _case_row(c: Mapping[str, Any]) -> List[str]:
        cond = c.get("conditions") if isinstance(c.get("conditions"), Mapping) else {}
        planned = c.get("planned_conditions") if isinstance(c.get("planned_conditions"), Mapping) else {}
        flags = c.get("flags") if isinstance(c.get("flags"), Mapping) else {}
        run = c.get("run") if isinstance(c.get("run"), Mapping) else {}
        q = c.get("quality") if isinstance(c.get("quality"), Mapping) else {}
        return [
            _cell(c.get("case_id")), _cell(c.get("config_name")), _cell(run.get("status")),
            _cell(c.get("raw_status")), _cell(c.get("derived_status")), _cell(c.get("status")),
            _cell(cond.get("mach")), _cell(cond.get("alpha_deg")),
            _cell(planned.get("delta_deg")),
            _cell(planned.get("mesh_variant_key") or (c.get("plan_case") or {}).get("mesh_variant_key")),
            _cell(c.get("converged")),
            _cell(flags.get("forces_complete") if c.get("snapshot_present") else None),
            _cell(q.get("status")),
        ]

    cases_rows = [_case_row(c) for c in case_entries]
    # residual rows: per case-equation last values when available, else one summary row
    residual_rows: List[List[str]] = []
    forces_rows: List[List[str]] = []
    mesh_rows: List[List[str]] = []
    for c in case_entries:
        cid = _cell(c.get("case_id"))
        res = c.get("residuals") if isinstance(c.get("residuals"), Mapping) else {}
        conv = c.get("convergence") if isinstance(c.get("convergence"), Mapping) else {}
        last_eq = res.get("last_by_equation") if isinstance(res.get("last_by_equation"), Mapping) else {}
        if last_eq:
            for eq, val in sorted(last_eq.items()):
                residual_rows.append([cid, str(eq), _cell(val), _cell(conv.get("threshold")),
                                      _cell(conv.get("state")), _cell(c.get("raw_status"))])
        else:
            residual_rows.append([cid, "final", _cell(res.get("final")), _cell(conv.get("threshold")),
                                  _cell(conv.get("state")), _cell(c.get("raw_status"))])
        coef = c.get("coefficients") if isinstance(c.get("coefficients"), Mapping) else {}
        forces = c.get("forces") if isinstance(c.get("forces"), Mapping) else {}
        moments = c.get("moments") if isinstance(c.get("moments"), Mapping) else {}
        fvec = forces.get("body_N") or forces.get("body") or forces.get("vector")
        mvec = moments.get("body_Nm") or moments.get("body") or moments.get("vector")
        forces_rows.append([
            cid, _cell(coef.get("CL")), _cell(coef.get("CD")), _cell(coef.get("CM")),
            _cell(fvec), _cell(mvec), _cell(forces.get("forces_complete")),
            _cell(moments.get("moments_complete")),
        ])
        model = c.get("model") if isinstance(c.get("model"), Mapping) else {}
        inp = c.get("input") if isinstance(c.get("input"), Mapping) else {}
        mesh_rows.append([
            cid, _cell(model.get("grid_id")), _cell(model.get("mesh_sha256")),
            _cell(inp.get("yaml_sha256")), _cell(c.get("snapshot_sha256")),
        ])

    stability_summary_rows: List[List[str]] = []
    for m in stab_metrics:
        stability_summary_rows.append([
            _cell(m.get("id")), _cell(m.get("status")), _cell(m.get("value")), _cell(m.get("unit")),
            "; ".join(m.get("reasons") or []), "; ".join(m.get("caveats") or []),
        ])
    stability_cases_rows: List[List[str]] = []
    for sc in stab_cases_raw:
        sb = sc.get("stability") if isinstance(sc.get("stability"), Mapping) else {}
        stability_cases_rows.append([
            _cell(sc.get("case_id")), _cell(sc.get("config_name")),
            _cell(sc.get("status")), _cell(sb.get("C_N")), _cell(sb.get("C_m")),
            _cell(sb.get("C_m_CG")), _cell(sb.get("alpha_deg")), _cell(sb.get("delta_deg")),
            "; ".join(_text(x) for x in (sb.get("reasons") or [])),
            "; ".join(_text(x) for x in (sb.get("caveats") or [])),
        ])
    trim_raw = stab_main.get("trim") if isinstance(stab_main.get("trim"), Mapping) else {}
    trim_rows_raw = trim_raw.get("table")
    trim_rows: List[List[str]] = []
    if isinstance(trim_rows_raw, list):
        for row in trim_rows_raw:
            if isinstance(row, Mapping):
                trim_rows.append([_cell(k) for k in ("alpha_deg", "delta_trim_deg", "value", "status") if k in row] or [_cell(row)])
            elif isinstance(row, (list, tuple)):
                trim_rows.append([_cell(x) for x in row])
            else:
                trim_rows.append([_cell(row)])
    elif trim_raw:
        trim_rows.append([_cell(trim_raw.get("status")), _cell(trim_raw.get("value")),
                          _cell(trim_raw.get("unit")), "; ".join(_text(x) for x in (trim_raw.get("reasons") or []))])

    figures: List[Dict[str, Any]] = []
    seen_fig = set()
    for case in case_entries:
        for art in case.get("artifacts") or []:
            if not isinstance(art, Mapping):
                continue
            p = art.get("path")
            if not isinstance(p, str) or not p or p in seen_fig:
                continue
            role = str(art.get("role") or "").lower()
            if p.lower().endswith((".png", ".jpg", ".jpeg", ".svg")) and art.get("exists") is not False:
                kind = "pressure" if "pressure" in role or "pressure" in p.lower() else "other"
                seen_fig.add(p)
                figures.append({
                    "path": p, "caption": f"{case['case_id']} {role or 'figure'}",
                    "kind": kind, "exists": _json_copy(art.get("exists")),
                    "sha256": _json_copy(art.get("sha256")), "bytes": _json_copy(art.get("bytes")),
                })
    figures.sort(key=lambda f: (str(f.get("path")), str(f.get("caption"))))

    def _caveat_messages(limit: int = 12) -> str:
        msgs = []
        for cav in caveats:
            msg = str(cav.get("message") or "").strip()
            if msg and msg not in msgs:
                msgs.append(msg)
            if len(msgs) >= limit:
                break
        return "; ".join(msgs)

    def _summary_status_counts() -> str:
        counts = {s: sum(1 for c in case_entries if c.get("status") == s) for s in VALID_STATUSES}
        return ", ".join(f"{k}={counts[k]}" for k in VALID_STATUSES)

    goal_text = _text(goal.get("summary") or goal.get("description") or plan_obj.get("objective") if isinstance(plan_obj, Mapping) else None)
    outputs_spec = goal.get("canonical_outputs") or goal.get("outputs") or []
    outputs_text = ", ".join(_text(x) for x in outputs_spec) if isinstance(outputs_spec, (list, tuple)) else _text(outputs_spec)
    sections: Dict[str, str] = {
        "objective": (goal_text or f"只读研究报告上下文：{primary_case_id}") + (f"；输出: {outputs_text}" if outputs_text else ""),
        "setup": (f"cases={len(case_entries)}; status={context_status}; case statuses: {_summary_status_counts()}; "
                  f"derived overall={derived_overall}"),
        "boundary": "无可用边界/绑定信息（NOT_RUN）",
        "mesh": "; ".join(
            f"{c['case_id']}: mesh_sha256={_cell((c.get('model') or {}).get('mesh_sha256'))}"
            for c in case_entries) if case_entries else "无可用网格/模型哈希信息（NOT_RUN）",
        "residuals": ("; ".join(
            f"{c['case_id']}: converged={_cell(c.get('converged'))}, state={_cell((c.get('convergence') or {}).get('state'))}"
            for c in case_entries) if case_entries else "无残差/收敛证据（NOT_RUN）"),
        "forces": ("; ".join(
            f"{c['case_id']}: forces_complete={_cell((c.get('flags') or {}).get('forces_complete') if c.get('snapshot_present') else None)}"
            for c in case_entries) if case_entries else "无力/力矩证据（NOT_RUN）"),
        "warnings": _caveat_messages(),
        "stability": (f"stability_result: {derived_overall}; " + "; ".join(
            f"{m['id']}={m['status']} value={_cell(m.get('value'))} unit={_cell(m.get('unit'))}"
            for m in stab_metrics[:12])),
        "limitations": "; ".join([str(x) for x in (
            (plan_obj.get("limitations") if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("limitations"), list) else [])
            + (stab_obj.get("limitations") if isinstance(stab_obj, Mapping) and isinstance(stab_obj.get("limitations"), list) else [])
            + ["NOT_RUN/null 表示未计算或未运行，不代表 0，也不代表验证级通过。"])]),
        "method_basis": (
            "只读报告上下文；不调用求解器/Fluent，不重新推导物理量；派生数值仅取自 stability_result；"
            "方法学调研引用不作为已验证证据。"
            + (" formulas keys: " + ", ".join(sorted((stab_obj.get("conventions") or {}).get("formulas", {}).keys()))
               if isinstance(stab_obj, Mapping) and isinstance(stab_obj.get("conventions"), Mapping)
               and isinstance((stab_obj.get("conventions") or {}).get("formulas"), Mapping) else " formulas: NOT_RUN")
        ),
    }
    boundary_parts: List[str] = []
    if isinstance(plan_obj, Mapping):
        zb = plan_obj.get("zone_binding")
        zb_bindings = zb.get("bindings") if isinstance(zb, Mapping) and isinstance(zb.get("bindings"), Mapping) else {}
        for role in sorted(zb_bindings):
            entry = zb_bindings.get(role)
            zones = entry.get("zones") if isinstance(entry, Mapping) else None
            if zones:
                boundary_parts.append(f"{role}: {', '.join(str(z) for z in zones)}")
        mi = plan_obj.get("mesh_inventory")
        if isinstance(mi, Mapping):
            inv_block = mi.get("inventory") if isinstance(mi.get("inventory"), Mapping) else mi
            mesh_block = inv_block.get("mesh") if isinstance(inv_block, Mapping) and isinstance(inv_block.get("mesh"), Mapping) else {}
            if mesh_block.get("file"):
                boundary_parts.append(f"mesh_file: {mesh_block.get('file')}")
    sections["boundary"] = "; ".join(boundary_parts) if boundary_parts else "无可用边界/绑定信息（NOT_RUN）"

    meta: Dict[str, Any] = {
        "lang": requested_language,
        "generated_at": generated_at or now_iso(),
        "source_files": sorted({str(s.get("path")) for s in sources_snapshots if s.get("path")}
                               | ({str(plan_source.get("path"))} if isinstance(plan_source, Mapping) and plan_source.get("path") else set())
                               | ({str(stab_source.get("path"))} if isinstance(stab_source, Mapping) and stab_source.get("path") else set())
                               | {str(s.get("path")) for s in saturation_sources if s.get("path")}),
        "case_yaml": "; ".join(
            str(x) for x in (
                (plan_obj.get("artifacts") or {}).get("case_yaml") if isinstance(plan_obj, Mapping)
                and isinstance(plan_obj.get("artifacts"), Mapping)
                and isinstance((plan_obj.get("artifacts") or {}).get("case_yaml"), list) else []
            )
        ),
        "snapshot_schema_version": sorted({str(s.get("schema_version")) for s in [e["snapshot"] for e in valid_snapshots] if s.get("schema_version") is not None}) or ["2.0"],
        "report_context_schema_version": REPORT_CONTEXT_SCHEMA_VERSION,
        "snapshot_schema_versions_present": sorted({str(s.get("schema_version")) for s in [e["snapshot"] for e in valid_snapshots] if s.get("schema_version") is not None}),
        "exporter": None,
    }
    if len(meta["snapshot_schema_version"]) == 1:
        meta["snapshot_schema_version"] = meta["snapshot_schema_version"][0]
    sources_out = {
        "snapshots": sorted(
            [s for s in sources_snapshots],
            key=lambda s: (str(s.get("case_id") or ""), str(s.get("path") or ""), str(s.get("sha256") or ""), str(s.get("origin") or ""))),
        "plan": _json_copy(plan_source),
        "stability_result": _json_copy(stab_source),
        "context_builder": {"module": "cfdautopipe.report_context", "version": REPORT_CONTEXT_MODULE_VERSION},
    }
    if saturation_block is not None:
        sources_out["saturation"] = _json_copy(saturation_sources)
    provenance = {
        "context_builder": "cfdautopipe.report_context",
        "context_builder_version": REPORT_CONTEXT_MODULE_VERSION,
        "report_context_schema_version": REPORT_CONTEXT_SCHEMA_VERSION,
        "snapshot_schema_versions": meta["snapshot_schema_versions_present"],
        "plan_id": plan_id if plan_obj is not None else None,
        "plan_hash": plan_hash if plan_obj is not None else None,
        "stability_result_plan_hash": stab_obj.get("plan_hash") if isinstance(stab_obj, Mapping) else None,
        "read_only": True,
        "recomputes_physics": False,
        "calls_solver": False,
        "input_files": meta["source_files"],
    }
    # context-level checks (already includes per-case quality checks)
    checks.append(_context_check("reproducibility", "PASS",
                                 "deterministic context_hash excludes generated_at and context_hash itself"))

    quality = {
        "status": context_status,
        "checks": _json_copy(checks),
        "caveats": _json_copy(caveats),
        "warnings": list(warnings_list),
        "errors": _json_copy(errors),
        "case_statuses": {c["case_id"]: c["status"] for c in case_entries},
        "case_counts": {s: sum(1 for c in case_entries if c["status"] == s) for s in VALID_STATUSES},
        "forces_complete": bool(case_entries) and all(bool((c.get("flags") or {}).get("forces_complete")) for c in case_entries),
        "moments_complete": bool(case_entries) and all(bool((c.get("flags") or {}).get("moments_complete")) for c in case_entries),
        "not_validation_grade_note": (
            "NOT_RUN/null 表示未计算或未运行，不是 0；未严格收敛/缺力的结果不得当作验证级 PASS。"
        ),
    }
    context: Dict[str, Any] = {
        "schema_version": REPORT_CONTEXT_SCHEMA_VERSION,
        "case_id": str(primary_case_id),
        "domain": DOMAIN,
        "analysis_type": analysis_type,
        "status": context_status,
        "sections": sections,
        "tables": {
            "residual_rows": residual_rows,
            "forces_rows": forces_rows,
            "mesh_rows": mesh_rows,
            "cases_rows": cases_rows,
            "stability_summary_rows": stability_summary_rows,
            "stability_cases_rows": stability_cases_rows,
            "trim_rows": trim_rows,
        },
        "figures": figures,
        "meta": meta,
        "plan": _json_copy(plan_obj),
        "study": {
            "plan_id": plan_id,
            "plan_hash": plan_hash,
            "template": _json_copy(template),
            "goal": _json_copy(goal),
            "goal_summary": _json_copy(goal.get("summary") or goal.get("description")),
            "requested_outputs": _json_copy(goal.get("requested_outputs") or study.get("requested_outputs") or outputs_spec),
            "outputs": _json_copy(plan_obj.get("outputs")) if isinstance(plan_obj, Mapping) and isinstance(plan_obj.get("outputs"), Mapping) else _json_copy(outputs_spec),
            "study": _json_copy(study),
            "reference": _json_copy(plan_obj.get("reference")) if isinstance(plan_obj, Mapping) else None,
            "axes": _json_copy(plan_obj.get("axes")) if isinstance(plan_obj, Mapping) else None,
            "flow": _json_copy(plan_obj.get("flow")) if isinstance(plan_obj, Mapping) else None,
            "conventions": _json_copy((plan_obj.get("conventions") if isinstance(plan_obj, Mapping) else None)
                                      or (study.get("conventions") if isinstance(study, Mapping) else None)),
            "mesh_inventory": _json_copy(plan_obj.get("mesh_inventory")) if isinstance(plan_obj, Mapping) else None,
            "zone_binding": _json_copy(plan_obj.get("zone_binding")) if isinstance(plan_obj, Mapping) else None,
            "mesh_variants": _json_copy(plan_obj.get("mesh_variants")) if isinstance(plan_obj, Mapping) else None,
            "solver_setup": _json_copy(plan_obj.get("solver_setup")) if isinstance(plan_obj, Mapping) else None,
            "assumptions": _json_copy(plan_obj.get("assumptions")) if isinstance(plan_obj, Mapping) else None,
            "questions": _json_copy(plan_obj.get("questions")) if isinstance(plan_obj, Mapping) else None,
            "limitations": _json_copy(plan_obj.get("limitations")) if isinstance(plan_obj, Mapping) else None,
        },
        "cases": sorted(case_entries, key=lambda c: (str(c.get("case_id") or "").casefold(), str(c.get("case_id") or ""), str(c.get("config_name") or ""))),
        "stability": stability_block,
        "aggregates": aggregates_obj,
        "options": options_obj,
        "sources": sources_out,
        "provenance": provenance,
        "errors": errors,
        "warnings": warnings_list,
        "caveats": _json_copy(caveats),
        "checks": checks,
        "quality": quality,
        "context_meta": {
            "schema_version": REPORT_CONTEXT_SCHEMA_VERSION,
            "hash_algorithm": "sha256(canonical_json excluding meta.generated_at/context_hash)",
            "input_count": {"snapshots": len(entries), "valid_snapshots": len(valid_snapshots),
                            "plan": plan_obj is not None, "stability_result": stab_obj is not None},
        },
    }
    if saturation_block is not None:
        context["context_meta"]["input_count"]["saturation"] = True
        context["saturation"] = saturation_block

    # Verified knowledge-base citations are assembled from read-only KB files
    # (catalog + evidence YAML, with source hash checks when declared).  They
    # are literature/source evidence only and never alter status/errors/
    # warnings or any numerical/verdict field above.  Fail-closed: an
    # unavailable adapter yields an explicit no-match/unavailable block.
    if include_evidence:
        try:
            from cfdautopipe import report_evidence as _rev
            evidence_block = _rev.assemble_report_evidence(context, kb_dir=kb_dir)
        except Exception:
            try:
                from cfdautopipe import report_evidence as _rev
                evidence_block = _rev.unavailable_block(
                    "evidence_assembler_unavailable",
                    warning="report evidence assembler unavailable; no verified evidence cited",
                )
            except Exception:
                evidence_block = {
                    "schema_version": "cfdautopipe.report.evidence_citations.v1",
                    "enabled": True,
                    "status": "unavailable",
                    "count": 0,
                    "max_citations": 10,
                    "matches": [],
                    "evidence_ids": [],
                    "no_match_reason": "evidence_assembler_unavailable",
                    "warnings": [
                        "report evidence assembler unavailable; no verified evidence cited"
                    ],
                    "evidence_scope": "literature_or_source_evidence_not_local_validation",
                    "disclaimer": (
                        "Knowledge-base evidence items are literature/source "
                        "evidence only, not a validation-grade conclusion for "
                        "the local CFD case."
                    ),
                }
    else:
        try:
            from cfdautopipe import report_evidence as _rev
            evidence_block = _rev.disabled_block()
        except Exception:
            evidence_block = {
                "schema_version": "cfdautopipe.report.evidence_citations.v1",
                "enabled": False,
                "status": "disabled",
                "count": 0,
                "max_citations": 10,
                "matches": [],
                "evidence_ids": [],
                "no_match_reason": "disabled",
                "warnings": [],
                "evidence_scope": "literature_or_source_evidence_not_local_validation",
                "disclaimer": (
                    "Knowledge-base evidence items are literature/source "
                    "evidence only, not a validation-grade conclusion for "
                    "the local CFD case."
                ),
            }
    block_copy = _json_copy(evidence_block)
    context["evidence_citations"] = [
        _json_copy(card) for card in (block_copy.get("matches") or [])
    ]
    context["evidence_matches"] = block_copy
    context["context_hash"] = compute_context_hash(context)
    return context


__all__ = [
    "REPORT_CONTEXT_SCHEMA_VERSION", "REPORT_CONTEXT_MODULE_VERSION",
    "SUPPORTED_REPORT_CONTEXT_VERSIONS", "VALID_STATUSES", "DOMAIN",
    "ReportContextError", "build_report_context", "normalize_report_context",
    "load_report_context", "try_load_report_context", "compute_context_hash",
    "canonical_json", "sha256_canonical",
]
