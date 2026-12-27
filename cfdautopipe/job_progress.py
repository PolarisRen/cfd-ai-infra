"""Read-only job progress store/projection + optional ProgressWriter (route B P0).

Pure standard library.  This module is the reusable data layer behind the
workbench ``/api/jobs`` endpoints:

* :class:`ProgressWriter` is the future single-writer hook for the runner.  It
  creates ``<job_store>/<job_id>/job_meta.json`` once, appends line-delimited
  JSON progress events to ``progress.jsonl`` and never changes solver results.
  It is not wired into ``b1_runner.py`` in this change.
* :class:`JobStore` only reads fixed allowlisted locations: the central
  ``job_progress`` store and final B1 trial artifacts under
  ``<central_data_root>/runs/route_b``.  Legacy/current runs without event
  streams are projected as ``reconstructed_final_only`` entries with no fake
  heartbeat, no fake progress percentage and no fabricated values.

The workbench HTTP handler in :mod:`cfdautopipe.workbench_api` is a thin
read-only wrapper around this module.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from cfdautopipe.paths import centralized_data_root

JOBS_SCHEMA_VERSION = "workbench.jobs.v1"
JOB_META_SCHEMA_VERSION = "cfd.job.v1"
PROGRESS_EVENT_VERSION = 1
DEFAULT_STALE_AFTER_S = 90.0
DEFAULT_HEARTBEAT_INTERVAL_S = 10.0
MAX_JOB_ID_LEN = 80
MAX_META_BYTES = 512 * 1024
MAX_EVENTS_BYTES = 2 * 1024 * 1024
MAX_EVENTS_COUNT = 5000
MAX_SAMPLE_POINTS = 300
MAX_LOG_LINES = 40
MAX_LOG_BYTES = 16 * 1024
MAX_EVENT_LINE_BYTES = 16 * 1024

JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
JOB_STATUSES = ("pending_approval", "queued", "running", "completed",
                "completed_with_warnings", "failed", "cancelled")
TERMINAL_STATUSES = ("completed", "completed_with_warnings", "failed", "cancelled")
ACTIVE_STATUSES = ("pending_approval", "queued", "running")
STAGE_STATUSES = ("pending", "not_run", "running", "done", "warning",
                  "failed", "skipped", "unknown")
OUTCOME_GRADES = ("not_assessed", "converged_unvalidated", "diagnostic_only",
                  "unconverged", "warning", "none")
ARTIFACT_KINDS = ("case", "data", "snapshot", "result", "transcript", "report", "derived", "other")
REPORT_STATUSES = ("not_requested", "queued", "running", "completed", "failed")
POSTPROCESS_STATUSES = ("not_run", "queued", "running", "completed", "failed", "skipped")

_ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WIN_UNC_PATH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_:\\/])(?:\\\\|//)[A-Za-z0-9_.$-]+[\\/][A-Za-z0-9_.$-]+(?:[\\/][^\\/\s\"'<>|]+)*"
)
_WIN_PATH_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])[A-Z]:[\\/](?:[^\\/\s\"'<>|]+[\\/]?)+")
_POSIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9:/])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+")
_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|bearer|cookie|credential)\b"
    r"\s*[:=]\s*(?:bearer\s+)?[^\s,;\"']+"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_TOKEN_RE = re.compile(r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")

STAGES_ROUTE_B: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("plan", ()),
    ("approval", ()),
    ("launch", ("managed_session.launch",)),
    ("mesh_preflight", ("mesh.load_existing", "live_preflight.zones")),
    ("setup", (
        "setup.solver_type_and_time", "setup.energy", "setup.material", "setup.viscous",
        "setup.boundaries_farfield", "setup.walls_thermal_motion",
        "setup.reference_values", "setup.convergence_monitors",
    )),
    ("initialize", ("initialize",)),
    ("iterate", ("iterate_with_budget",)),
    ("extract", ("extract_forces", "extract_moments")),
    ("save", ("save_case_data_new_paths",)),
    ("cleanup", ("cleanup_and_residue_gate", "emit_run_snapshot")),
)
STAGE_ID_BY_INDEX = {i + 1: sid for i, (sid, _ops) in enumerate(STAGES_ROUTE_B)}
STAGE_INDEX_BY_ID = {sid: i + 1 for i, (sid, _ops) in enumerate(STAGES_ROUTE_B)}
STAGE_OPS_BY_ID = {sid: list(ops) for sid, ops in STAGES_ROUTE_B}


class JobProgressError(RuntimeError):
    """Base error for job progress storage/projection."""


class ProgressStoreError(JobProgressError):
    """Invalid job store metadata or write failure (when strict)."""


def now_local() -> datetime:
    return datetime.now().astimezone()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    dt = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    dt = None
            if dt is None:
                return None
    elif isinstance(value, (int, float)) and math.isfinite(float(value)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _iso_now(clock: Optional[Callable[[], Any]] = None) -> str:
    fn = clock or now_local
    dt = _as_aware_dt(fn()) or now_utc()
    return dt.isoformat(timespec="seconds")


def _dual_now(now: Any = None) -> Tuple[datetime, Optional[float]]:
    """Return an aware datetime plus an optional monotonic server timestamp."""
    if isinstance(now, datetime) or isinstance(now, str):
        dt = _as_aware_dt(now) or now_utc()
        return dt, None
    if isinstance(now, (int, float)) and math.isfinite(float(now)):
        return datetime.fromtimestamp(float(now), tz=timezone.utc), float(now)
    return now_utc(), None


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _opt_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and float(value).is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", value.strip()):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _short_duration_s(value: Any) -> Optional[float]:
    f = _finite(value)
    return round(f, 3) if f is not None and f >= 0 else None


def _round_age(value: float) -> float:
    return float(round(max(0.0, value), 1))


def sanitize_text(value: Any, *, max_len: int = 600) -> str:
    """Remove ANSI/control chars, absolute paths, secrets and cap length."""
    if value is None:
        return ""
    text = str(value)
    text = _ANSI_RE.sub("", text)
    text = _CTRL_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _SECRET_RE.sub(r"\1=<redacted>", text)
    text = _TOKEN_RE.sub("<redacted-secret>", text)
    text = _EMAIL_RE.sub("<redacted-email>", text)
    text = _WIN_UNC_PATH_RE.sub("<path>", text)
    text = _WIN_PATH_RE.sub("<path>", text)
    text = _POSIX_PATH_RE.sub("<path>", text)
    text = re.sub(r"[ \t]+", " ", text).strip()
    if max_len and len(text) > max_len:
        text = text[: max(0, max_len - 1)] + "…"
    return text


def _jsonable(value: Any, depth: int = 0) -> Any:
    # Deep enough for job -> metrics -> field_slices -> slices -> variables ->
    # per-variable png metadata (bounded depth; still guards pathological data).
    if depth > 12:
        return None
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v, depth + 1) for v in value]
    return str(value)


def _canonical_json(value: Any) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file_bounded(path: Path, limit: int = 4 * 1024 * 1024) -> Optional[str]:
    try:
        size = path.stat().st_size
        if size > limit or not path.is_file():
            return None
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, payload: Any, *, exclusive: bool = False) -> None:
    data = (json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if exclusive:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise ProgressStoreError(f"job metadata already exists: {path.parent.name}")
            except OSError:
                # Fallback for filesystems without hard links; still avoid clobbering.
                if path.exists():
                    raise ProgressStoreError(f"job metadata already exists: {path.parent.name}")
                os.replace(tmp, path)
                tmp = Path()
        finally:
            if tmp and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    else:
        _atomic_write_bytes(path, data)


def validate_job_id(job_id: Any) -> bool:
    return isinstance(job_id, str) and bool(JOB_ID_RE.fullmatch(job_id))


def new_job_id(prefix: str = "b1", clock: Optional[Callable[[], Any]] = None) -> str:
    stamp = (_as_aware_dt((clock or now_utc)()) or now_utc()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S")
    token = hashlib.sha256(f"{os.getpid()}-{time.time_ns()}-{threading.get_ident()}".encode()).hexdigest()[:6]
    safe_prefix = re.sub(r"[^A-Za-z0-9]", "", prefix)[:12] or "job"
    return f"{safe_prefix}_{stamp}_{token}"


def resolve_store_dir(data_root: Optional[Path] = None, *, env_override: bool = True) -> Path:
    """Return the fixed job store directory (env override is for tests/deploy)."""
    raw = os.environ.get("CFDAUTOPIPE_JOB_STORE_DIR") if env_override else None
    if raw and str(raw).strip():
        return Path(raw).resolve()
    root = data_root or centralized_data_root(Path(__file__).resolve().parent.parent)
    return (Path(root) / "job_progress").resolve()


def default_stale_after_s(meta: Optional[Mapping[str, Any]] = None, override: Any = None) -> float:
    f = _finite(override)
    if f is not None and f > 0:
        return float(f)
    if isinstance(meta, Mapping):
        f = _finite(meta.get("stale_after_s"))
        if f is not None and f > 0:
            return float(f)
    return DEFAULT_STALE_AFTER_S


def _norm_mesh(mesh: Any) -> Dict[str, Any]:
    m = mesh if isinstance(mesh, Mapping) else {}
    sha = m.get("sha256") if isinstance(m.get("sha256"), str) else None
    label = sanitize_text(m.get("label") or m.get("name") or "", max_len=120) or None
    cells = _opt_int(m.get("cells") or m.get("cell_count"))
    short_id = None
    if sha:
        short_id = sha[:8].upper()
    elif isinstance(m.get("short_id"), str):
        short_id = m.get("short_id")[:16]
    return {
        "label": label,
        "short_id": short_id,
        "cells": cells,
        "sha256": sha[:128] if sha else None,
    }


def _normalize_approval(raw: Any) -> Dict[str, Any]:
    a = raw if isinstance(raw, Mapping) else {}
    ref = a.get("approval_ref")
    return {
        "required": bool(a.get("required", False)),
        "approved_at": a.get("approved_at") if isinstance(a.get("approved_at"), str) else None,
        "approved_by": sanitize_text(a.get("approved_by") or a.get("by") or "", max_len=120) or None,
        "approval_ref": sanitize_text(ref, max_len=200) if ref is not None else None,
    }


_CASE_SUMMARY_STATUSES = (
    "pending", "running", "completed", "skipped_completed", "failed",
    "timeout", "cancelled", "not_run", "blocked_existing_artifacts", "unknown",
)


def _normalize_case_summaries(raw: Any) -> List[Dict[str, Any]]:
    """Bounded, allowlisted per-case summaries for batch/study job metadata.

    Only primitive progress facts are kept; never files, solver output or
    arbitrary payloads.  Single-case jobs simply omit ``case_summaries``.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    out: List[Dict[str, Any]] = []
    for pos, item in enumerate(raw[:200], start=1):
        if not isinstance(item, Mapping):
            continue
        idx = _opt_int(item.get("case_index"))
        idx = idx if idx is not None and idx > 0 else len(out) + 1
        status = str(item.get("status") or "unknown").strip().lower()
        if status not in _CASE_SUMMARY_STATUSES:
            status = "unknown"
        row: Dict[str, Any] = {
            "case_index": idx,
            "case_id": sanitize_text(item.get("case_id") or f"case_{idx}", max_len=160) or f"case_{idx}",
            "status": status,
        }
        for key in ("success", "resumed", "timeout", "budget_exceeded"):
            if isinstance(item.get(key), bool):
                row[key] = item[key]
        for key in ("message", "not_run_reason", "error_code"):
            val = item.get(key)
            if val is not None and str(val).strip():
                row[key] = sanitize_text(val, max_len=300)
        elapsed = _finite(item.get("elapsed_s"))
        if elapsed is not None:
            row["elapsed_s"] = round(max(0.0, elapsed), 3)
        out.append(row)
    return out


def infer_job_solver(source: Optional[Mapping[str, Any]] = None) -> str:
    """Classify a job as ``starccm`` or ``fluent`` from explicit/derived metadata.

    Additive read-only classification: an explicit ``solver`` wins when it names
    STAR-CCM+; otherwise owner_label / study_id / case fields are checked for
    ``starccm`` / ``star-ccm``.  Legacy jobs without any marker default to
    ``fluent`` so old API consumers keep working.
    """
    src = source if isinstance(source, Mapping) else {}
    pieces = [src.get("solver"), src.get("owner_label"), src.get("study_id"),
              src.get("case_id"), src.get("case_label")]
    hay = " ".join("" if v is None else str(v) for v in pieces).lower()
    hay = hay.replace("_", "-").replace(" ", "")
    if "starccm" in hay or "star-ccm" in hay:
        return "starccm"
    return "fluent"


_TITLE_STUDY_MAP: Dict[str, Dict[str, str]] = {
    "bull2013_bfs_2d": {
        "zh": "二维后台阶分离流（Re=132,000）",
        "en": "2D backward-facing step separation flow (Re=132,000)",
    },
    "rae2822_2d": {
        "zh": "RAE2822 二维跨音速翼型",
        "en": "RAE2822 2D transonic airfoil",
    },
    "naca0012_2d": {
        "zh": "NACA 0012 二维翼型 SST",
        "en": "NACA 0012 2D airfoil SST",
    },
    "starccm_sphere_3d": {
        "zh": "三维球体外流",
        "en": "3D sphere external flow",
    },
    "starccm_cylinder_3d": {
        "zh": "三维圆柱外流",
        "en": "3D cylinder external flow",
    },
}


def _title_clean(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()[:300]


def _title_dedupe(value: Any) -> str:
    """Clean whitespace and collapse adjacent duplicate title segments."""
    s = _title_clean(value)
    if not s:
        return ""
    parts = [p.strip() for p in re.split(r"\s*(?:·|—|\||\s-\s)\s*", s) if p.strip()]
    out: List[str] = []
    for p in parts:
        if out and out[-1].casefold() == p.casefold():
            continue
        out.append(p)
    return " · ".join(out) if out else s


def _title_problem(study_id: Any, fallback: Any) -> Dict[str, str]:
    sid = _title_clean(study_id).lower()
    if sid in _TITLE_STUDY_MAP:
        return dict(_TITLE_STUDY_MAP[sid])
    if sid.startswith("cylinder2d_re100"):
        return {"zh": "二维圆柱绕流 Re=100", "en": "2D cylinder flow Re=100"}
    for key, val in _TITLE_STUDY_MAP.items():
        if sid.startswith(key):
            return dict(val)
    fb = _title_dedupe(fallback)
    return {"zh": fb, "en": fb}


def _title_iter_text(job: Mapping[str, Any]) -> str:
    n = _opt_int(job.get("iterations_completed"))
    if n is None:
        n = _opt_int(job.get("iterations_budget"))
    if n is None:
        prog = job.get("progress")
        if isinstance(prog, Mapping):
            n = _opt_int(prog.get("target"))
    return (str(n) + " iter") if n is not None and n > 0 else ""


def _title_detail(job: Mapping[str, Any]) -> str:
    sid = _title_clean(job.get("study_id")).lower()
    title = _title_clean(job.get("study_title"))
    case_label = _title_clean(job.get("case_label"))
    case_id = _title_clean(job.get("case_id"))
    name = _title_clean(job.get("name"))
    hay = " ".join([title, case_label, case_id, name]).lower()
    iter_text = _title_iter_text(job)

    if sid.startswith("bull2013_bfs_2d"):
        run = ""
        m = re.search(r"\(([^()]+)\)\s*$", title)
        if m:
            run = _title_clean(m.group(1))
        if not run:
            for src in (case_label, case_id):
                low = src.lower()
                if low.startswith("bull2013_bfs_2d_"):
                    tail = src[len("bull2013_bfs_2d_"):]
                    tail = re.sub(r"_(?:kepsilon|k-epsilon|swf|komega|k-omega|sa)(?:_.*)?$", "", tail, flags=re.I)
                    run = tail.strip("_")
                    if run:
                        break
        model = ""
        if "k-epsilon" in hay or "kepsilon" in hay or "k epsilon" in hay:
            model = ("standard k-epsilon + SWF"
                     if ("swf" in hay or "wall function" in hay or "wall-function" in hay)
                     else "standard k-epsilon")
        elif "k-omega" in hay or "komega" in hay or "k omega" in hay:
            model = "SST k-omega" if "sst" in hay else "k-omega"
        elif re.search(r"(?:^|[_\s-])sa(?:[_\s-]|$)", hay):
            model = "SA"
        parts = [p for p in (run, model, iter_text) if p]
        if parts:
            return " · ".join(parts)

    if sid.startswith("rae2822_2d"):
        parts: List[str] = []
        m = re.search(r"\bcase\s*([0-9]+)\b", hay, re.I)
        if m:
            parts.append("Case " + m.group(1))
        m = re.search(r"\bm\s*=\s*([0-9.]+)", hay, re.I)
        if m:
            parts.append("M=" + m.group(1))
        m = re.search(r"(?:α|alpha)\s*=\s*([0-9.]+)\s*(?:°|deg)?", hay, re.I)
        if m:
            parts.append("α=" + m.group(1) + "°")
        if iter_text:
            parts.append(iter_text)
        if parts:
            return " · ".join(parts)

    if sid.startswith("naca0012_2d"):
        parts = []
        m = re.search(r"(?:α|alpha)\s*=\s*([0-9.]+)\s*(?:°|deg)?", hay, re.I)
        if m:
            parts.append("α=" + m.group(1) + "°")
        if "sst" in hay:
            parts.append("SST k-ω" if ("k-ω" in hay or "k-omega" in hay or "komega" in hay) else "SST")
        run = ""
        for src in (case_label, case_id):
            low = src.lower()
            if low.startswith("naca0012_2d_sst_"):
                run = src[len("naca0012_2d_sst_"):]
                break
        if run:
            parts.append(run)
        if iter_text:
            parts.append(iter_text)
        if parts:
            return " · ".join(parts)

    if sid.startswith("cylinder2d_re100"):
        run = ""
        for src in (case_label, case_id):
            low = src.lower()
            if low.startswith("cylinder2d_re100_"):
                run = src[len("cylinder2d_re100_"):]
                break
        parts = [p for p in (run, iter_text) if p]
        if parts:
            return " · ".join(parts)

    if sid.startswith("starccm_sphere_3d") or sid.startswith("starccm_cylinder_3d"):
        run = case_label or case_id or name
        if run.lower() in (sid, title.lower()):
            run = ""
        parts = [p for p in (run, iter_text) if p]
        if parts:
            return " · ".join(parts)

    # Unknown project: clean run label/case label plus real iteration count if present.
    run = ""
    for src in (case_label, case_id, name):
        if src and src.lower() not in (sid, title.lower()):
            run = src
            break
    parts = [p for p in (run, iter_text) if p]
    return " · ".join(parts)


def build_job_title_parts(job: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Return structured title parts: localized physical problem, project id, detail."""
    src = job if isinstance(job, Mapping) else {}
    study_id = _title_clean(src.get("study_id") or src.get("case_id") or src.get("job_id"))
    fallback = _title_clean(src.get("study_title") or src.get("name") or src.get("case_label")
                            or src.get("case_id") or study_id)
    problem = _title_problem(study_id, fallback)
    project = study_id or _title_clean(src.get("case_id") or src.get("job_id"))
    detail = _title_detail(src)
    return {"problem": problem, "project": project, "detail": detail}


def job_display_title(parts: Optional[Mapping[str, Any]], lang: str = "zh") -> str:
    """Join title parts as ``problem · project · detail`` with duplicate segments removed."""
    p = parts if isinstance(parts, Mapping) else {}
    prob = p.get("problem")
    key = "en" if str(lang).lower().startswith("en") else "zh"
    if isinstance(prob, Mapping):
        first = _title_clean(prob.get(key) or prob.get("zh") or prob.get("en") or "")
    else:
        first = _title_clean(prob)
    project = _title_clean(p.get("project"))
    detail = _title_clean(p.get("detail"))
    out: List[str] = []
    for seg in (first, project, detail):
        if not seg:
            continue
        if any(x.casefold() == seg.casefold() for x in out):
            continue
        out.append(seg)
    return " · ".join(out)


def _normalize_job_meta(raw: Mapping[str, Any], *, job_id: str, created_at: str,
                        clock: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    route = str(raw.get("route") or "B").upper()
    if route not in ("A", "B"):
        route = "B"
    hb_interval = _finite(raw.get("heartbeat_interval_s"))
    if hb_interval is None or hb_interval <= 0:
        hb_interval = DEFAULT_HEARTBEAT_INTERVAL_S if raw.get("heartbeat_interval_s") is None else DEFAULT_HEARTBEAT_INTERVAL_S
    stale = _finite(raw.get("stale_after_s"))
    if stale is not None and stale <= 0:
        stale = DEFAULT_STALE_AFTER_S
    if stale is None:
        if raw.get("heartbeat_interval_s") is not None:
            stale = max(60.0, 3.0 * hb_interval)
        else:
            stale = DEFAULT_STALE_AFTER_S
    meta: Dict[str, Any] = {
        "schema_version": JOB_META_SCHEMA_VERSION,
        "job_id": job_id,
        "study_id": sanitize_text(raw.get("study_id") or job_id, max_len=160),
        "route": route,
        "study_title": sanitize_text(raw.get("study_title") or raw.get("title") or job_id, max_len=300),
        "goal_summary": sanitize_text(raw.get("goal_summary") or "", max_len=1000),
        "case_id": sanitize_text(raw.get("case_id") or job_id, max_len=160),
        "case_label": sanitize_text(raw.get("case_label") or "", max_len=240),
        "case_index": _opt_int(raw.get("case_index")),
        "case_total": _opt_int(raw.get("case_total")),
        "mesh": _norm_mesh(raw.get("mesh")),
        "owner_label": sanitize_text(raw.get("owner_label") or "", max_len=160) or None,
        "solver": infer_job_solver(raw),
        "created_at": str(raw.get("created_at") or created_at),
        "approval": _normalize_approval(raw.get("approval")),
        "budget_summary": _jsonable(raw.get("budget_summary")) if isinstance(raw.get("budget_summary"), Mapping) else {},
        "heartbeat_interval_s": float(hb_interval),
        "stale_after_s": float(stale),
        "on_case_failure": raw.get("on_case_failure") if raw.get("on_case_failure") in ("stop_study", "continue") else "stop_study",
        "report_requested": bool(raw.get("report_requested", False)),
    }
    for key in ("status", "verification_level", "convergence_claimed", "outcome",
                "goal", "limitations", "vary", "serial",
                "trial_output_ref", "initial_status", "started_at", "log_ref"):
        if key in raw and raw.get(key) is not None:
            if key == "trial_output_ref":
                # Internal allowlisted relative reference; never returned by API.
                if isinstance(raw.get(key), Mapping):
                    meta[key] = {str(k): sanitize_text(v, max_len=400) for k, v in raw.get(key).items() if isinstance(k, str)}
                elif isinstance(raw.get(key), str):
                    meta[key] = sanitize_text(raw.get(key), max_len=400)
            elif key == "limitations":
                meta[key] = [sanitize_text(x, max_len=1000) for x in (raw.get(key) or [])][:50] if isinstance(raw.get(key), (list, tuple)) else []
            elif key == "goal":
                meta[key] = sanitize_text(raw.get(key), max_len=1000)
            else:
                meta[key] = _jsonable(raw.get(key))
    if isinstance(raw.get("study_progress"), Mapping):
        meta["study_progress"] = _jsonable(raw.get("study_progress"))
    if "case_summaries" in raw:
        summaries = _normalize_case_summaries(raw.get("case_summaries"))
        if summaries:
            meta["case_summaries"] = summaries
    return meta


class ProgressWriter:
    """Single-writer append-only progress events for one job.

    Parameters
    ----------
    store_dir:
        Job store root.  ``None`` resolves the configured env/central default.
    meta:
        Job metadata (job_id optional; a stable id is generated if omitted).
        ``job_meta.json`` is created once and never rewritten for an existing
        different job.  Reopening an identical existing job is allowed and
        resumes sequence numbers.
    clock:
        Optional callable returning a datetime/ISO string/epoch; useful for
        deterministic tests.  Server projection never trusts client clocks.
    strict:
        Default False: progress write failures are captured in ``errors`` and
        never raise, so integrating the writer later cannot affect a solver.
    """

    def __init__(self, store_dir: Optional[str | os.PathLike[str]] = None,
                 meta: Optional[Mapping[str, Any]] = None, *,
                 job_id: Optional[str] = None,
                 clock: Optional[Callable[[], Any]] = None,
                 strict: bool = False):
        self.store_dir = Path(store_dir).resolve() if store_dir is not None else resolve_store_dir()
        self.clock = clock or now_local
        self.strict = bool(strict)
        self.errors: List[str] = []
        self._lock = threading.RLock()
        raw_meta: Dict[str, Any] = dict(meta or {})
        jid = str(job_id or raw_meta.get("job_id") or new_job_id(clock=self.clock))
        if not validate_job_id(jid):
            raise ProgressStoreError(f"invalid job_id: {jid!r}")
        self.job_id = jid
        created = _iso_now(self.clock)
        normalized = _normalize_job_meta(raw_meta, job_id=jid, created_at=created, clock=self.clock)
        self.meta = normalized
        root = self.store_dir
        job_dir = (root / jid)
        try:
            root_res = root.resolve()
        except OSError as exc:
            raise ProgressStoreError(f"invalid job store root: {exc}") from exc
        # Reject symlinked / escaping job directories before touching disk.
        if job_dir.exists() or job_dir.is_symlink():
            try:
                if job_dir.is_symlink() or job_dir.resolve().parent != root_res:
                    raise ProgressStoreError("job directory escapes store root")
            except OSError as exc:
                raise ProgressStoreError(str(exc)) from exc
        self.job_dir = job_dir
        self.meta_path = self.job_dir / "job_meta.json"
        self.events_path = self.job_dir / "progress.jsonl"
        try:
            self.job_dir.mkdir(parents=True, exist_ok=True)
            if self.meta_path.exists():
                existing = read_json_bounded(self.meta_path, MAX_META_BYTES)
                if not isinstance(existing, Mapping):
                    raise ProgressStoreError("existing job metadata is unreadable")
                if _canonical_json(existing) != _canonical_json(normalized):
                    raise ProgressStoreError("job metadata already exists and cannot be modified")
            else:
                atomic_write_json(self.meta_path, normalized, exclusive=True)
        except ProgressStoreError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProgressStoreError(f"cannot initialize job store: {exc}") from exc
        self._last_seq = self._scan_last_seq()

    def _scan_last_seq(self) -> int:
        try:
            if not self.events_path.is_file():
                return 0
            last = 0
            with open(self.events_path, "r", encoding="utf-8-sig", errors="replace") as fh:
                for line in fh:
                    try:
                        ev = json.loads(line)
                        seq = _opt_int(ev.get("seq")) if isinstance(ev, dict) else None
                        if seq is not None and seq > last:
                            last = seq
                    except Exception:
                        continue
            return last
        except OSError:
            return 0

    def _record_error(self, message: str) -> None:
        self.errors.append(message)
        if self.strict:
            raise ProgressStoreError(message)

    def _emit(self, event_type: str, fields: Optional[Mapping[str, Any]] = None,
              *, ts: Any = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            try:
                event_ts = str(ts) if ts is not None else _iso_now(self.clock)
                seq = self._last_seq + 1
                event: Dict[str, Any] = {
                    "v": PROGRESS_EVENT_VERSION,
                    "seq": seq,
                    "ts": event_ts,
                    "type": str(event_type),
                    "job_id": self.job_id,
                    "study_id": self.meta.get("study_id"),
                    "route": self.meta.get("route"),
                    "case_id": self.meta.get("case_id"),
                }
                if fields:
                    for k, v in fields.items():
                        if v is None:
                            continue
                        # Internal meta must never leak through an event.
                        if k in ("job_id", "seq", "v"):
                            continue
                        event[str(k)] = _jsonable(v)
                line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                raw = (line + "\n").encode("utf-8")
                if len(raw) > MAX_EVENT_LINE_BYTES:
                    raise ProgressStoreError(f"progress event line exceeds {MAX_EVENT_LINE_BYTES} bytes")
                with open(self.events_path, "ab") as fh:
                    fh.write(raw)
                    fh.flush()
                self._last_seq = seq
                return event
            except Exception as exc:  # noqa: BLE001
                self._record_error(f"{type(exc).__name__}: {exc}")
                return None

    # ----- convenience methods (all return the written event or None) -----
    def job_created(self, *, status: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {}
        if status in JOB_STATUSES:
            fields["status"] = status
        return self._emit("job_created", fields, ts=ts)

    def status_changed(self, status: str, *, stage: Optional[str] = None,
                       message: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        if status not in JOB_STATUSES:
            self._record_error(f"invalid status: {status!r}")
            return None
        fields: Dict[str, Any] = {"status": status}
        if stage:
            fields["stage"] = stage
        if message:
            fields["message"] = sanitize_text(message, max_len=600)
        return self._emit("status_changed", fields, ts=ts)

    def stage_started(self, stage: str, *, progress: Optional[Mapping[str, Any]] = None,
                      message: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {"stage": stage}
        if progress is not None:
            fields["progress"] = _clean_progress(progress)
        if message:
            fields["message"] = sanitize_text(message, max_len=600)
        return self._emit("stage_started", fields, ts=ts)

    def stage_progress(self, stage: str, progress: Optional[Mapping[str, Any]] = None, *,
                       current: Any = None, target: Any = None, unit: Optional[str] = None,
                       message: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        if progress is None:
            progress = {}
            if current is not None:
                progress["current"] = current
            if target is not None:
                progress["target"] = target
            if unit is not None:
                progress["unit"] = unit
            if message is not None:
                progress["message"] = message
            if progress and target is not None:
                progress.setdefault("kind", "determinate")
        fields: Dict[str, Any] = {"stage": stage, "progress": _clean_progress(progress)}
        if message:
            fields["message"] = sanitize_text(message, max_len=600)
        return self._emit("stage_progress", fields, ts=ts)

    def stage_finished(self, stage: str, status: str = "done", *,
                       duration_s: Any = None, message: Optional[str] = None,
                       progress: Optional[Mapping[str, Any]] = None,
                       ts: Any = None) -> Optional[Dict[str, Any]]:
        if status not in STAGE_STATUSES:
            self._record_error(f"invalid stage status: {status!r}")
            return None
        fields: Dict[str, Any] = {"stage": stage, "status": status}
        dur = _short_duration_s(duration_s)
        if dur is not None:
            fields["duration_s"] = dur
        if message:
            fields["message"] = sanitize_text(message, max_len=600)
        if progress is not None:
            fields["progress"] = _clean_progress(progress)
        return self._emit("stage_finished", fields, ts=ts)

    def sample_batch(self, *, residuals: Optional[Mapping[str, Any]] = None,
                     forces: Optional[Mapping[str, Any]] = None,
                     moments: Optional[Mapping[str, Any]] = None,
                     fields: Optional[Mapping[str, Any]] = None,
                     iteration: Optional[int] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        payload: Dict[str, Any] = {}
        if residuals is not None:
            payload["residuals"] = _bounded_residuals(residuals)
        if forces is not None:
            payload["forces"] = _jsonable(forces)
        if moments is not None:
            payload["moments"] = _jsonable(moments)
        if fields is not None:
            cleaned_fields = _clean_field_payload(fields)
            if cleaned_fields:
                payload["fields"] = cleaned_fields
        if iteration is not None:
            payload["iteration"] = _opt_int(iteration)
        return self._emit("sample_batch", payload, ts=ts)

    def field_slices(self, payload: Optional[Mapping[str, Any]] = None,
                     *, ts: Any = None) -> Optional[Dict[str, Any]]:
        """Publish the bounded latest field-slice summary (metadata + PNG refs).

        Numeric grids stay in the run's ``*_field_slices.json`` artifact; this
        event only carries the whitelisted, size-bounded summary so the 16 KB
        progress line limit is never approached.  Invalid/empty payloads emit
        nothing (no fabricated fields).
        """
        cleaned = _clean_slice_summary(payload)
        if not cleaned:
            return None
        return self._emit("field_slices", {"field_slices": cleaned}, ts=ts)

    def warning(self, code: str, message: str, *, severity: str = "warning",
                stage: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        sev = severity if severity in ("info", "warning", "major", "error") else "warning"
        fields: Dict[str, Any] = {
            "code": sanitize_text(code or "WARNING", max_len=80),
            "severity": sev,
            "message": sanitize_text(message, max_len=600),
        }
        if stage:
            fields["stage"] = stage
        return self._emit("warning", fields, ts=ts)

    def error(self, code: str, message: str, *, stage: Optional[str] = None,
              summary_key: Optional[str] = None, status: Optional[str] = None,
              technical_stage: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {
            "code": sanitize_text(code or "FAILED", max_len=120),
            "summary_key": summary_key or "error.generic",
            "raw_message_sanitized": sanitize_text(message, max_len=600),
        }
        if stage:
            fields["stage"] = stage
        if technical_stage:
            fields["technical_stage"] = sanitize_text(technical_stage, max_len=160)
        if status in JOB_STATUSES:
            fields["status"] = status
        return self._emit("error", fields, ts=ts)

    def heartbeat(self, *, ts: Any = None) -> Optional[Dict[str, Any]]:
        return self._emit("heartbeat", {}, ts=ts)

    def log_tail(self, tail: Optional[Mapping[str, Any]] = None, *,
                 lines: Optional[Sequence[Any]] = None, truncated: bool = False,
                 captured_at: Optional[str] = None,
                 ts: Any = None) -> Optional[Dict[str, Any]]:
        """Report a bounded, sanitized log tail read from the runner's own log.

        The tail is data, never a path: absolute paths/ANSI/secrets are removed
        by :func:`sanitize_log_lines`, lines are capped, and the serialized
        event is kept below the per-line store limit so a long line can never
        make the append fail.  Existing readers ignore this additive event.
        """
        raw = tail if isinstance(tail, Mapping) else {}
        src_lines = list(lines) if lines is not None else list(raw.get("lines") or [])
        clean = sanitize_log_lines(src_lines, max_lines=MAX_LOG_LINES)
        was_truncated = bool(truncated or raw.get("truncated"))
        while clean:
            probe = {"lines": clean, "truncated": was_truncated}
            if len(json.dumps(probe, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 12000:
                break
            clean.pop(0)
            was_truncated = True
        payload: Dict[str, Any] = {
            "lines": clean,
            "available": bool(clean) or bool(raw.get("available")),
            "truncated": was_truncated,
            "total_returned": len(clean),
        }
        cap = captured_at if isinstance(captured_at, str) and captured_at else raw.get("captured_at")
        if isinstance(cap, str) and cap:
            payload["captured_at"] = cap[:80]
        return self._emit("log_tail", {"log_tail": payload}, ts=ts)

    def artifact_available(self, artifact: Optional[Mapping[str, Any]] = None, **kwargs: Any) -> Optional[Dict[str, Any]]:
        art = dict(artifact or {})
        art.update({k: v for k, v in kwargs.items() if v is not None})
        return self._emit("artifact_available", {"artifact": _clean_artifact(art)}, ts=art.get("ts"))

    def cleanup(self, status: Optional[str] = None, *, cleanup_ok: Optional[bool] = None,
                residue_count: Any = None, residue_after: Any = None,
                note: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {}
        if status is not None:
            fields["status"] = status
        if cleanup_ok is not None:
            fields["cleanup_ok"] = bool(cleanup_ok)
        if residue_count is None and isinstance(residue_after, (list, tuple)):
            residue_count = len(residue_after)
        rc = _opt_int(residue_count)
        if rc is not None:
            fields["residue_count"] = max(0, rc)
        elif isinstance(residue_after, (list, tuple)):
            fields["residue_count"] = len(residue_after)
        if note:
            fields["note"] = sanitize_text(note, max_len=400)
        return self._emit("cleanup", fields, ts=ts)

    def postprocess_status(self, status: str, *, note: Optional[str] = None,
                           ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {"status": status}
        if note:
            fields["note"] = sanitize_text(note, max_len=400)
        return self._emit("postprocess_status", fields, ts=ts)

    def report_status(self, status: str, *, note: Optional[str] = None,
                      error: Optional[str] = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        fields: Dict[str, Any] = {"status": status}
        if note:
            fields["note"] = sanitize_text(note, max_len=400)
        if error:
            fields["error"] = sanitize_text(error, max_len=400)
        return self._emit("report_status", fields, ts=ts)

    def job_finished(self, status: str = "completed", *, outcome: Optional[Mapping[str, Any]] = None,
                     warnings: Optional[Sequence[Any]] = None,
                     cleanup: Optional[Mapping[str, Any]] = None,
                     artifacts: Optional[Sequence[Any]] = None,
                     report_status: Optional[Any] = None,
                     postprocess_status: Optional[str] = None,
                     error: Optional[Mapping[str, Any]] = None,
                     iterations_completed: Optional[int] = None,
                     finished_at: Optional[str] = None,
                     elapsed_s: Any = None, ts: Any = None) -> Optional[Dict[str, Any]]:
        if status not in TERMINAL_STATUSES:
            self._record_error(f"job_finished requires terminal status, got {status!r}")
            return None
        fields: Dict[str, Any] = {"status": status}
        if outcome is not None:
            oc = outcome if isinstance(outcome, Mapping) else {}
            fields["outcome"] = {
                "grade": oc.get("grade") if oc.get("grade") in OUTCOME_GRADES else None,
                "convergence_claimed": bool(oc.get("convergence_claimed", False)),
                "verification_level": _jsonable(oc.get("verification_level")),
            }
        if warnings is not None:
            fields["warnings"] = [_clean_warning(w, at=None) for w in list(warnings)[:100]]
        if cleanup is not None:
            fields["cleanup"] = {
                k: _jsonable(v) for k, v in cleanup.items()
                if k in ("status", "cleanup_ok", "residue_count", "note")
            }
        if artifacts is not None:
            fields["artifacts"] = [_clean_artifact(a) for a in list(artifacts)[:100] if isinstance(a, Mapping)]
        if report_status is not None:
            fields["report_status"] = _jsonable(report_status)
        if postprocess_status is not None:
            fields["postprocess_status"] = _jsonable(postprocess_status)
        if error is not None and isinstance(error, Mapping):
            fields["error"] = _clean_error(error)
        ic = _opt_int(iterations_completed)
        if ic is not None:
            fields["iterations_completed"] = max(0, ic)
        if finished_at is not None:
            fields["finished_at"] = str(finished_at)
        dur = _short_duration_s(elapsed_s)
        if dur is not None:
            fields["elapsed_s"] = dur
        return self._emit("job_finished", fields, ts=ts)

    close = lambda self: None

    def __enter__(self) -> "ProgressWriter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


def _clean_progress(progress: Any) -> Dict[str, Any]:
    p = progress if isinstance(progress, Mapping) else {}
    kind_raw = str(p.get("kind") or "").lower()
    current = _finite(p.get("current"))
    target = _finite(p.get("target"))
    unit = sanitize_text(p.get("unit") or "", max_len=60) or None
    message = sanitize_text(p.get("message") or "", max_len=400) or None
    if kind_raw == "determinate" and current is not None and target is not None and target > 0:
        kind = "determinate"
        out: Dict[str, Any] = {"kind": kind, "current": current, "target": target, "unit": unit,
                               "message": message}
        pct = _finite(p.get("percent"))
        out["percent"] = pct if pct is not None else round(100.0 * current / target, 1)
        return out
    if kind_raw == "indeterminate" or (kind_raw == "" and message is not None and target is None):
        return {"kind": "indeterminate", "current": None, "target": None, "unit": None,
                "percent": None, "message": message}
    return {"kind": "none", "current": None, "target": None, "unit": None,
            "percent": None, "message": message}


def _bounded_residuals(raw: Any) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = {}
    if not isinstance(raw, Mapping):
        return out
    for eq, vals in list(raw.items())[:64]:
        seq: List[float] = []
        if isinstance(vals, Mapping) and isinstance(vals.get("values"), (list, tuple)):
            vals = vals.get("values")
        if isinstance(vals, (list, tuple)):
            for v in list(vals)[-MAX_SAMPLE_POINTS:]:
                f = _finite(v)
                if f is not None and f >= 0:
                    seq.append(f)
        elif _finite(vals) is not None:
            f = float(vals)
            if f >= 0:
                seq.append(f)
        if seq:
            out[str(eq)[:80]] = seq
    return out


def _clean_field_payload(raw: Any) -> Dict[str, Any]:
    """Whitelist/bound a live-field ``sample_batch.fields`` payload.

    Only finite numeric probe values survive; failed/missing reads may be
    carried in ``errors`` and are never converted into 0 values.
    """
    out: Dict[str, Any] = {}
    if not isinstance(raw, Mapping):
        return out
    rows_in = raw.get("rows")
    if isinstance(rows_in, (list, tuple)):
        rows: List[Dict[str, Any]] = []
        for r in list(rows_in)[:128]:
            if not isinstance(r, Mapping):
                continue
            pn = sanitize_text(r.get("probe") or "", max_len=80)
            vn = sanitize_text(r.get("variable") or "", max_len=80)
            val = _finite(r.get("value"))
            if not pn or not vn or val is None:
                continue
            row: Dict[str, Any] = {"probe": pn, "variable": vn, "value": val}
            step = _opt_int(r.get("step"))
            if step is not None and step >= 0:
                row["step"] = step
            t = _finite(r.get("time_s"))
            if t is not None:
                row["time_s"] = t
            unit = sanitize_text(r.get("unit") or "", max_len=30)
            if unit:
                row["unit"] = unit
            rows.append(row)
        if rows:
            out["rows"] = rows
    probes_in = raw.get("probes")
    if isinstance(probes_in, (list, tuple)):
        probes: List[Dict[str, Any]] = []
        for p in list(probes_in)[:32]:
            if not isinstance(p, Mapping):
                continue
            nm = sanitize_text(p.get("name") or "", max_len=80)
            if not nm:
                continue
            item: Dict[str, Any] = {"name": nm}
            for axis in ("x", "y", "z"):
                f = _finite(p.get(axis))
                if f is not None:
                    item[axis] = f
            probes.append(item)
        if probes:
            out["probes"] = probes
    vars_in = raw.get("variables")
    if isinstance(vars_in, (list, tuple)):
        vs: List[str] = []
        for v in list(vars_in)[:24]:
            if not isinstance(v, str):
                continue
            sv = sanitize_text(v, max_len=80)
            if sv and sv not in vs:
                vs.append(sv)
        if vs:
            out["variables"] = vs
    units_in = raw.get("units")
    if isinstance(units_in, Mapping):
        us: Dict[str, str] = {}
        for k, v in list(units_in.items())[:24]:
            ks = sanitize_text(k, max_len=80) if isinstance(k, str) else ""
            vs_u = sanitize_text(v, max_len=30) if isinstance(v, str) else ""
            if ks and vs_u:
                us[ks] = vs_u
        if us:
            out["units"] = us
    errs_in = raw.get("errors")
    if isinstance(errs_in, (list, tuple)):
        errs: List[Dict[str, Any]] = []
        for e in list(errs_in)[:20]:
            if not isinstance(e, Mapping):
                continue
            msg = sanitize_text(e.get("error") or e.get("message") or "", max_len=300)
            if not msg:
                continue
            ent: Dict[str, Any] = {"error": msg}
            step_e = _opt_int(e.get("step"))
            if step_e is not None and step_e >= 0:
                ent["step"] = step_e
            t_e = _finite(e.get("time_s"))
            if t_e is not None:
                ent["time_s"] = t_e
            for key in ("probe", "variable"):
                s = sanitize_text(e.get(key) or "", max_len=80)
                if s:
                    ent[key] = s
            errs.append(ent)
        if errs:
            out["errors"] = errs
    src = sanitize_text(raw.get("sampling_source") or "", max_len=120)
    if src:
        out["sampling_source"] = src
    return out


_SLICE_STATUSES = ("sampled", "partial", "unavailable", "disabled", "not_sampled")
_SLICE_PNG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png$")
_SLICE_PNG_URL_RE = re.compile(r"^/api/jobs/[A-Za-z0-9][A-Za-z0-9_.-]{0,79}/field_slices/[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png$")


def _clean_slice_png(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist one PNG reference (relative artifact file and/or loopback API URL)."""
    if not isinstance(raw, Mapping):
        return None
    out: Dict[str, Any] = {}
    rel = raw.get("file")
    if isinstance(rel, str) and len(rel) <= 200 and "/" in rel and ".." not in rel \
            and "\\" not in rel:
        base = rel.rsplit("/", 1)[-1]
        if _SLICE_PNG_NAME_RE.match(base) and rel.startswith("field_slices/"):
            out["file"] = sanitize_text(rel, max_len=200)
    url = raw.get("url")
    if isinstance(url, str) and _SLICE_PNG_URL_RE.match(url):
        out["url"] = url[:260]
    sha = raw.get("sha256")
    if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha):
        out["sha256"] = sha
    nb = _opt_int(raw.get("bytes"))
    if nb is not None and 0 <= nb <= 8 * 1024 * 1024:
        out["bytes"] = nb
    return out or None


def _clean_slice_bounds(raw: Any) -> Optional[Dict[str, List[float]]]:
    if not isinstance(raw, Mapping):
        return None
    out: Dict[str, List[float]] = {}
    for axis in ("x", "y", "z", "u", "v"):
        pair = raw.get(axis)
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            lo, hi = _finite(pair[0]), _finite(pair[1])
            if lo is not None and hi is not None and lo <= hi:
                out[axis] = [lo, hi]
    return out or None


_SLICE_REL_FILE_RE = re.compile(
    r"^(?:field_slices/)?[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.(?:png|json)$")


def _clean_slice_rel_file(value: Any) -> Optional[str]:
    if not isinstance(value, str) or len(value) > 200:
        return None
    if value.startswith("/") or "\\" in value or ".." in value:
        return None
    if not _SLICE_REL_FILE_RE.match(value):
        return None
    return value


def _clean_slice_provenance(raw: Any) -> Optional[Dict[str, Any]]:
    """Whitelist/bound audit provenance attached to a field-slices summary.

    Only relative artifact names, SHA-256 digests, counts and fixed labels are
    kept: never absolute host paths or raw exception/root strings.
    """
    if not isinstance(raw, Mapping):
        return None
    out: Dict[str, Any] = {}
    for key, max_len in (("kind", 80), ("source", 80), ("source_stage", 60),
                         ("sampling_mode", 80), ("generated_at", 40),
                         ("library", 120), ("manifest", 200), ("notes", 300),
                         ("derivation", 600)):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = sanitize_text(val, max_len=max_len)
    for key in ("realtime", "live_step"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    for key in ("row_count", "cross_check_rows", "grid_cells"):
        iv = _opt_int(raw.get(key))
        if iv is not None and 0 <= iv <= 100000000:
            out[key] = iv
    for key in ("cross_check_max_abs_diff", "grid_fill", "grid_fill_min"):
        fv = _finite(raw.get(key))
        if fv is not None and fv >= 0.0:
            out[key] = fv
    manifest = _clean_slice_rel_file(raw.get("manifest"))
    if manifest and manifest.endswith(".json"):
        out["manifest"] = manifest
    else:
        out.pop("manifest", None)
    csv_in = raw.get("source_csv")
    if isinstance(csv_in, (list, tuple)):
        csv_out: List[Dict[str, Any]] = []
        for ent in list(csv_in)[:8]:
            if not isinstance(ent, Mapping):
                continue
            e: Dict[str, Any] = {}
            for key, max_len in (("name", 160), ("path", 160), ("role", 160)):
                val = ent.get(key)
                if isinstance(val, str) and val.strip() and "\\" not in val \
                        and ".." not in val and not val.startswith("/"):
                    e[key] = sanitize_text(val, max_len=max_len)
            sha = ent.get("sha256")
            if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha):
                e["sha256"] = sha
            rows = _opt_int(ent.get("rows"))
            if rows is not None and 0 <= rows <= 100000000:
                e["rows"] = rows
            nb = _opt_int(ent.get("bytes"))
            if nb is not None and 0 <= nb <= 512 * 1024 * 1024:
                e["bytes"] = nb
            if e.get("name") and e.get("sha256"):
                csv_out.append(e)
        if csv_out:
            out["source_csv"] = csv_out
    outs_in = raw.get("outputs")
    if isinstance(outs_in, (list, tuple)):
        outs_out: List[Dict[str, Any]] = []
        for ent in list(outs_in)[:16]:
            if not isinstance(ent, Mapping):
                continue
            e: Dict[str, Any] = {}
            kind = ent.get("kind")
            if isinstance(kind, str) and kind.strip():
                e["kind"] = sanitize_text(kind, max_len=40)
            can = ent.get("variable")
            if isinstance(can, str) and can.strip():
                e["variable"] = sanitize_text(can, max_len=80)
            rel = _clean_slice_rel_file(ent.get("file"))
            if rel:
                e["file"] = rel
            sha = ent.get("sha256")
            if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha):
                e["sha256"] = sha
            nb = _opt_int(ent.get("bytes"))
            if nb is not None and 0 <= nb <= 128 * 1024 * 1024:
                e["bytes"] = nb
            if e.get("file") and e.get("sha256"):
                outs_out.append(e)
        if outs_out:
            out["outputs"] = outs_out
    arts_in = raw.get("run_artifacts")
    if isinstance(arts_in, (list, tuple)):
        arts_out: List[Dict[str, Any]] = []
        for ent in list(arts_in)[:8]:
            if not isinstance(ent, Mapping):
                continue
            if ent.get("used_for_derivation") is not False:
                continue
            e = {}
            role = ent.get("role")
            if isinstance(role, str) and role.strip():
                e["role"] = sanitize_text(role, max_len=40)
            for key, max_len in (("name", 160), ("path", 160)):
                val = ent.get(key)
                if isinstance(val, str) and val.strip() and "\\" not in val \
                        and ".." not in val and not val.startswith("/"):
                    e[key] = sanitize_text(val, max_len=max_len)
            sha = ent.get("sha256")
            if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha):
                e["sha256"] = sha
            nb = _opt_int(ent.get("bytes"))
            if nb is not None and 0 <= nb <= 512 * 1024 * 1024:
                e["bytes"] = nb
            if e.get("role") and e.get("name") and e.get("path") and e.get("sha256"):
                e["used_for_derivation"] = False
                arts_out.append(e)
        if arts_out:
            out["run_artifacts"] = arts_out
    return out or None


def _clean_slice_summary(raw: Any) -> Dict[str, Any]:
    """Whitelist/bound one field-slices summary (metadata + stats + PNG refs only).

    Numeric grids are deliberately NOT accepted here; they belong to the
    ``*_field_slices.json`` artifact.  Missing/garbled payloads return ``{}``
    so a forged/incomplete event can never claim sampled fields.
    """
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Any] = {}
    status = str(raw.get("status") or "")
    if status in _SLICE_STATUSES:
        out["status"] = status
    for key in ("available", "enabled", "supported", "realtime", "live_step"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    for key, max_len in (("schema", 80), ("dimension", 8), ("policy", 60),
                         ("driver", 40),
                         ("center_source", 40), ("surface_unit", 20),
                         ("sampled_at", 40), ("sampling_source", 120),
                         ("generated_at", 40), ("source", 80), ("source_stage", 60),
                         ("sampling_mode", 80),
                         ("reason", 240), ("config_error", 240)):
        if isinstance(raw.get(key), str) and raw[key].strip():
            out[key] = sanitize_text(raw[key], max_len=max_len)
    dim = raw.get("dimension")
    if isinstance(dim, str) and dim.strip().lower() in ("2d", "3d"):
        out["dimension"] = dim.strip().lower()
    for key in ("step", "iteration", "max_grid", "sample_count"):
        iv = _opt_int(raw.get(key))
        if iv is not None and 0 <= iv <= 100000000:
            out[key] = iv
    ts = _finite(raw.get("time_s"))
    if ts is not None:
        out["time_s"] = ts
    center = raw.get("center")
    if isinstance(center, (list, tuple)) and len(center) == 3:
        cs = [_finite(c) for c in center]
        if all(c is not None for c in cs):
            out["center"] = [float(c) for c in cs]  # type: ignore[arg-type]
    bounds = _clean_slice_bounds(raw.get("bounds"))
    if bounds:
        out["bounds"] = bounds
    vars_in = raw.get("variables")
    if isinstance(vars_in, (list, tuple)):
        vs = [sanitize_text(v, max_len=80) for v in list(vars_in)[:24] if isinstance(v, str)]
        vs = [v for v in vs if v]
        if vs:
            out["variables"] = vs
    units_in = raw.get("units")
    if isinstance(units_in, Mapping):
        us: Dict[str, str] = {}
        for k, v in list(units_in.items())[:24]:
            ks = sanitize_text(k, max_len=80) if isinstance(k, str) else ""
            vs_u = sanitize_text(v, max_len=30) if isinstance(v, str) else ""
            if ks and vs_u:
                us[ks] = vs_u
        if us:
            out["units"] = us
    art = raw.get("artifact")
    if isinstance(art, Mapping):
        aout: Dict[str, Any] = {}
        fn = art.get("file")
        rel_fn = _clean_slice_rel_file(fn)
        if rel_fn and rel_fn.endswith(".json"):
            aout["file"] = rel_fn
        sha = art.get("sha256")
        if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha):
            aout["sha256"] = sha
        nb = _opt_int(art.get("bytes"))
        if nb is not None and 0 <= nb <= 128 * 1024 * 1024:
            aout["bytes"] = nb
        if aout:
            out["artifact"] = aout
    prov = _clean_slice_provenance(raw.get("provenance"))
    if prov:
        out["provenance"] = prov
    slices_in = raw.get("slices")
    if isinstance(slices_in, (list, tuple)):
        slices: List[Dict[str, Any]] = []
        for sl in list(slices_in)[:12]:
            if not isinstance(sl, Mapping):
                continue
            item: Dict[str, Any] = {}
            sid = sl.get("id")
            if isinstance(sid, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", sid):
                item["id"] = sid
            else:
                continue
            axis = sl.get("axis")
            if axis in ("x", "y", "z"):
                item["axis"] = axis
            if sl.get("plane") in ("xy", "yz", "zx"):
                item["plane"] = sl.get("plane")
            normal = sl.get("normal")
            if isinstance(normal, (list, tuple)) and len(normal) == 3:
                ns = [_finite(x) for x in normal]
                if all(x is not None for x in ns):
                    item["normal"] = [float(x) for x in ns]  # type: ignore[arg-type]
            pos = _finite(sl.get("position"))
            if pos is not None:
                item["position"] = pos
            item["unit"] = sanitize_text(sl.get("unit") or "m", max_len=20) or "m"
            st = str(sl.get("status") or "")
            item["status"] = st if st in ("ok", "partial", "unavailable") else "unavailable"
            axes = sl.get("axes")
            if isinstance(axes, Mapping):
                ax_out = {k: axes.get(k) for k in ("u", "v", "normal")
                          if axes.get(k) in ("x", "y", "z")}
                if len(ax_out) == 3:
                    item["axes"] = ax_out
            if sl.get("reason"):
                item["reason"] = sanitize_text(sl.get("reason"), max_len=300)
            sb = sl.get("bounds")
            if isinstance(sb, Mapping):
                ub = _clean_slice_bounds(sb)
                if ub:
                    item["bounds"] = ub
            for key in ("nx", "ny", "sample_count", "binned_count"):
                iv = _opt_int(sl.get(key))
                if iv is not None and 0 <= iv <= 10000000:
                    item[key] = iv
            vars_map = sl.get("variables")
            if isinstance(vars_map, Mapping):
                vout: Dict[str, Any] = {}
                for vname, vinfo in list(vars_map.items())[:8]:
                    if not isinstance(vname, str) or not isinstance(vinfo, Mapping):
                        continue
                    vn = sanitize_text(vname, max_len=80)
                    if not vn:
                        continue
                    ve: Dict[str, Any] = {}
                    if isinstance(vinfo.get("unit"), str):
                        ve["unit"] = sanitize_text(vinfo.get("unit"), max_len=30) or None
                    if isinstance(vinfo.get("available"), bool):
                        ve["available"] = vinfo["available"]
                    for key in ("min", "max", "mean"):
                        fv = _finite(vinfo.get(key))
                        if fv is not None:
                            ve[key] = fv
                    for key in ("sample_count", "binned_count"):
                        iv = _opt_int(vinfo.get(key))
                        if iv is not None and 0 <= iv <= 100000000:
                            ve[key] = iv
                    png = _clean_slice_png(vinfo.get("png"))
                    if png is not None:
                        ve["png"] = png
                    for key in ("reason", "png_reason"):
                        if vinfo.get(key):
                            ve[key] = sanitize_text(vinfo.get(key), max_len=240)
                    if ve:
                        vout[vn] = ve
                if vout:
                    item["variables"] = vout
            pngs_in = sl.get("pngs")
            if isinstance(pngs_in, Mapping):
                pout: Dict[str, Any] = {}
                for vname, pref in list(pngs_in.items())[:8]:
                    if not isinstance(vname, str):
                        continue
                    vn = sanitize_text(vname, max_len=80)
                    pr = _clean_slice_png(pref)
                    if vn and pr is not None:
                        pout[vn] = pr
                if pout:
                    item["pngs"] = pout
            slices.append(item)
        for item in slices:
            has_var = any(isinstance(v, Mapping) and v.get("available") is True
                          for v in (item.get("variables") or {}).values())
            if item.get("status") in ("ok", "partial") and not has_var:
                item["status"] = "unavailable"
                item["reason"] = str(item.get("reason") or "no sampled variable data")[:300]
        if slices:
            out["slices"] = slices
    errs_in = raw.get("errors")
    if isinstance(errs_in, (list, tuple)):
        errs: List[Dict[str, Any]] = []
        for e in list(errs_in)[:12]:
            if not isinstance(e, Mapping):
                continue
            msg = sanitize_text(e.get("error") or e.get("message") or "", max_len=300)
            if not msg:
                continue
            ent: Dict[str, Any] = {"error": msg}
            for key in ("stage", "slice", "variable"):
                sv = sanitize_text(e.get(key) or "", max_len=60)
                if sv:
                    ent[key] = sv
            errs.append(ent)
        if errs:
            out["errors"] = errs
        elif isinstance(raw.get("errors"), (list, tuple)):
            out["errors"] = []
    # A summary without any ok/partial slice carrying an available variable can
    # only be an explicit unavailable/disabled marker; never promote it.
    if out.get("status") in ("sampled", "partial"):
        has_sampled = any(
            isinstance(item, Mapping) and item.get("status") in ("ok", "partial")
            and any(isinstance(v, Mapping) and v.get("available") is True
                    for v in (item.get("variables") or {}).values())
            for item in (out.get("slices") or [])
        )
        if not has_sampled:
            out["status"] = "unavailable"
            out["available"] = False
        else:
            out["available"] = True
    if out.get("status") in ("disabled", "unavailable", "not_sampled"):
        out["available"] = False
    # UI contract: slices is always a list for explicit terminal markers too.
    if out.get("status") in ("unavailable", "disabled", "not_sampled") or "slices" in raw:
        if not isinstance(out.get("slices"), list):
            out["slices"] = []
    return out


def _clean_warning(raw: Any, *, at: Optional[str] = None) -> Dict[str, Any]:
    if isinstance(raw, Mapping):
        sev = str(raw.get("severity") or "warning")
        if sev not in ("info", "warning", "major", "error"):
            sev = "warning"
        return {
            "code": sanitize_text(raw.get("code") or raw.get("id") or "WARNING", max_len=100),
            "severity": sev,
            "message": sanitize_text(raw.get("message") or raw.get("detail") or "", max_len=700),
            "at": raw.get("at") if isinstance(raw.get("at"), str) else at,
        }
    return {"code": "WARNING", "severity": "warning",
            "message": sanitize_text(raw, max_len=700), "at": at}


def _clean_artifact(raw: Any) -> Dict[str, Any]:
    a = raw if isinstance(raw, Mapping) else {}
    kind = str(a.get("kind") or "other")
    if kind not in ARTIFACT_KINDS:
        kind = "other"
    status = str(a.get("status") or "")
    bytes_v = _opt_int(a.get("bytes"))
    sha = a.get("sha256")
    sha = sha if isinstance(sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha) else None
    if status not in ("ready", "pending", "failed"):
        status = "ready" if bytes_v is not None or sha else "pending"
    if status == "ready" and bytes_v is None and sha is None:
        status = "pending"
    return {
        "id": sanitize_text(a.get("id") or f"{kind}_{a.get('label') or 'artifact'}", max_len=100),
        "label": sanitize_text(a.get("label") or a.get("name") or kind, max_len=180),
        "kind": kind,
        "status": status,
        "bytes": bytes_v if status != "pending" else (bytes_v if bytes_v is not None else None),
        "sha256": sha,
        "verified": bool(a.get("verified", bool(status == "ready" and sha))),
    }


def _clean_error(raw: Any) -> Dict[str, Any]:
    e = raw if isinstance(raw, Mapping) else {}
    raw_event = raw if not isinstance(raw, Mapping) else {}
    stage_raw = e.get("stage")
    stage = _map_stage_name(stage_raw)
    technical_stage = e.get("technical_stage") or (str(stage_raw) if stage_raw and stage != str(stage_raw) else None)
    msg = e.get("raw_message_sanitized") or e.get("message") or e.get("what_happened") or ""
    msg = sanitize_text(msg, max_len=600)
    code = sanitize_text(e.get("code") or e.get("status") or "FAILED", max_len=120)
    did_not = e.get("what_did_not_happen")
    if not isinstance(did_not, list):
        did_not = []
    next_keys = e.get("next_action_keys")
    if not isinstance(next_keys, list) or not next_keys:
        next_keys = ["copy_error", "ask_assistant", "reauthorize_new_job", "check_evidence"]
    return {
        "code": code,
        "status": sanitize_text(e.get("status") or "", max_len=160) or None,
        "stage": stage,
        "technical_stage": sanitize_text(technical_stage, max_len=160) if technical_stage else None,
        "summary_key": sanitize_text(e.get("summary_key") or _summary_key_for(code, stage), max_len=120),
        "what_happened": sanitize_text(e.get("what_happened") or msg, max_len=600),
        "what_did_not_happen": [sanitize_text(x, max_len=200) for x in did_not[:20]],
        "retryable_in_place": bool(e.get("retryable_in_place", False)),
        "next_action_keys": [sanitize_text(x, max_len=80) for x in next_keys[:8]],
        "occurred_at": e.get("occurred_at") if isinstance(e.get("occurred_at"), str) else None,
        "raw_message_sanitized": msg,
    }


def _map_stage_name(raw_stage: Any) -> Optional[str]:
    if raw_stage is None:
        return None
    s = str(raw_stage).strip()
    if not s:
        return None
    if s in STAGE_INDEX_BY_ID:
        return s
    low = s.lower()
    if low.startswith(("live_preflight", "mesh.load", "mesh_preflight", "read_mesh", "mesh")):
        return "mesh_preflight"
    if low.startswith(("setup.", "setup")):
        return "setup"
    if low.startswith("init"):
        return "initialize"
    if low.startswith(("iterate", "iter")):
        return "iterate"
    if low.startswith(("extract",)):
        return "extract"
    if low.startswith(("save",)):
        return "save"
    if low.startswith(("cleanup", "emit_run_snapshot")):
        return "cleanup"
    if low.startswith(("managed_session", "launch")):
        return "launch"
    if low.startswith(("plan",)):
        return "plan"
    if low.startswith(("approval", "approve")):
        return "approval"
    return "unknown"


def _summary_key_for(code: str, stage: Optional[str]) -> str:
    c = str(code or "").upper()
    if "UNSUPPORTED_FLUENT_API" in c or "PREFLIGHT_READBACK" in c or "PREFLIGHT" in c:
        return "error.mesh_preflight_unsupported"
    if "LOCK_BUSY" in c or "RESOURCES" in c:
        return "error.resources_busy"
    if "LAUNCH" in c:
        return "error.launch_failed"
    if "MESH_LOAD" in c or "MESH_SHA" in c:
        return "error.mesh_load"
    if "INITIALIZE" in c:
        return "error.initialize_failed"
    if "ITERATE" in c or "DIVERGED" in c or "NONFINITE" in c or "NEGATIVE_VOLUME" in c:
        return "error.iterate_interrupted"
    if "WALL_CLOCK" in c or "TIMEOUT" in c:
        return "error.wall_clock_timeout"
    if "CLEANUP" in c:
        return "error.cleanup_failed"
    if "SAVE" in c or "SNAPSHOT" in c or "RESULT_WRITE" in c:
        return "error.save_failed"
    if stage == "mesh_preflight":
        return "error.mesh_preflight"
    return "error.generic"


def read_json_bounded(path: Path, limit: int = MAX_META_BYTES) -> Optional[Any]:
    try:
        if not path.is_file() or path.stat().st_size > limit:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def _read_json_with_error(path: Path, limit: int = MAX_META_BYTES) -> Tuple[Optional[Any], Optional[str]]:
    try:
        if not path.is_file():
            return None, "file missing"
        if path.stat().st_size > limit:
            return None, "file too large"
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def sanitize_log_lines(lines: Iterable[Any], *, max_lines: int = MAX_LOG_LINES,
                       max_line_chars: int = 600) -> List[str]:
    out: List[str] = []
    for line in lines:
        s = sanitize_text(line, max_len=max_line_chars)
        if s == "":
            continue
        out.append(s)
    return out[-max_lines:]


def tail_log_file(path: Path, *, max_lines: int = MAX_LOG_LINES) -> Dict[str, Any]:
    """Bounded, sanitized tail of one allowlisted regular log file."""
    empty = {"available": False, "lines": [], "captured_at": None,
             "truncated": False, "total_returned": 0}
    try:
        if not path.is_file():
            return empty
        size = path.stat().st_size
        read_limit = max(MAX_LOG_BYTES * 4, 64 * 1024)
        with open(path, "rb") as fh:
            if size > read_limit:
                fh.seek(-read_limit, os.SEEK_END)
            raw = fh.read(read_limit)
        text = raw.decode("utf-8-sig", errors="replace")
        # Remove ANSI before splitting to avoid fragmenting escape sequences.
        text = _ANSI_RE.sub("", text)
        all_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if all_lines and all_lines[-1] == "":
            all_lines.pop()
        nonempty = [ln for ln in all_lines if ln.strip()]
        selected = sanitize_log_lines(nonempty[-max_lines:], max_lines=max_lines)
        total_bytes = sum(len(s.encode("utf-8")) + 1 for s in selected)
        while len(selected) > 1 and total_bytes > MAX_LOG_BYTES:
            selected.pop(0)
            total_bytes = sum(len(s.encode("utf-8")) + 1 for s in selected)
        truncated = size > read_limit or len(nonempty) > max_lines or total_bytes > MAX_LOG_BYTES
        captured = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
        return {
            "available": True,
            "lines": selected,
            "captured_at": captured,
            "truncated": bool(truncated),
            "total_returned": len(selected),
        }
    except Exception:
        return empty


def read_progress_events(path: Path, *, job_id: Optional[str] = None,
                         max_bytes: int = MAX_EVENTS_BYTES,
                         max_events: int = MAX_EVENTS_COUNT) -> Dict[str, Any]:
    """Read append-only JSONL with BOM/tail/partial/seq tolerance + warnings."""
    result: Dict[str, Any] = {
        "events": [], "warnings": [], "partial_log": False,
        "bad_lines": 0, "file_present": False, "truncated": False,
        "raw_bytes_read": 0, "ignored_unknown_types": 0,
    }
    warnings: List[str] = result["warnings"]
    try:
        if not path.is_file():
            return result
        result["file_present"] = True
        size = path.stat().st_size
        truncated = size > max_bytes
        with open(path, "rb") as fh:
            if truncated:
                fh.seek(size - max_bytes)
            raw = fh.read(max_bytes)
        result["truncated"] = bool(truncated)
        result["raw_bytes_read"] = len(raw)
        text = raw.decode("utf-8-sig", errors="replace")
        if truncated:
            # Drop the potentially split first line.
            nl = text.find("\n")
            if nl >= 0:
                text = text[nl + 1:]
            warnings.append("progress file large: only the last bounded window was read")
        ends_newline = raw.endswith(b"\n")
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        if not ends_newline and lines:
            # Writer always terminates complete events with newline.  A missing
            # final newline is treated as a half-written trailing record.
            result["partial_log"] = True
            warnings.append("ignored incomplete trailing progress record")
            lines = lines[:-1]
        parsed: List[Dict[str, Any]] = []
        last_seq = 0
        seen_seq: set[int] = set()
        for idx, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            if len(line.encode("utf-8", errors="ignore")) > MAX_EVENT_LINE_BYTES:
                result["bad_lines"] += 1
                warnings.append("ignored oversized progress event")
                continue
            try:
                ev = json.loads(line)
            except Exception:
                result["bad_lines"] += 1
                continue
            if not isinstance(ev, dict):
                result["bad_lines"] += 1
                continue
            if job_id is not None and ev.get("job_id") not in (None, job_id):
                warnings.append("ignored progress event with mismatched job_id")
                continue
            seq = _opt_int(ev.get("seq"))
            if seq is None or seq <= 0:
                warnings.append("ignored progress event without valid seq")
                continue
            if seq in seen_seq or seq <= last_seq:
                warnings.append(f"ignored out-of-order/duplicate progress seq {seq}")
                continue
            if seq > last_seq + 1:
                warnings.append(f"progress seq gap {last_seq + 1}..{seq - 1}")
            seen_seq.add(seq)
            last_seq = seq
            parsed.append(ev)
        if result["bad_lines"]:
            warnings.append(f"ignored {result['bad_lines']} malformed progress line(s)")
        if len(parsed) > max_events:
            parsed = parsed[-max_events:]
            warnings.append(f"progress events truncated to last {max_events}")
        result["events"] = parsed
        return result
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"cannot read progress events: {type(exc).__name__}")
        return result


def _new_stages() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, (sid, ops) in enumerate(STAGES_ROUTE_B, start=1):
        out.append({
            "id": sid, "index": i, "label_key": f"stage.{sid}",
            "status": "not_run", "started_at": None, "ended_at": None,
            "duration_s": None, "progress": _clean_progress(None),
            "message": None, "plain_note": "", "technical_ops": list(ops),
        })
    return out


def _stage_by_id(stages: List[Dict[str, Any]], sid: str) -> Optional[Dict[str, Any]]:
    for s in stages:
        if s["id"] == sid:
            return s
    return None


def _case_counts_from_meta(meta: Mapping[str, Any], status: str, progress_override: Any = None) -> Dict[str, Any]:
    total = _opt_int(meta.get("case_total"))
    idx = _opt_int(meta.get("case_index"))
    if isinstance(progress_override, Mapping):
        def gi(k: str) -> int:
            v = _opt_int(progress_override.get(k))
            return max(0, v) if v is not None else 0
        cp = {
            "completed": gi("completed") if "completed" in progress_override else gi("cases_completed"),
            "running": gi("running") if "running" in progress_override else gi("cases_running"),
            "pending": gi("pending") if "pending" in progress_override else gi("cases_pending"),
            "failed": gi("failed") if "failed" in progress_override else gi("cases_failed"),
            "cancelled": gi("cancelled") if "cancelled" in progress_override else gi("cases_cancelled"),
        }
        t = _opt_int(progress_override.get("total")) or _opt_int(progress_override.get("cases_total")) or total or sum(cp.values())
        cp["total"] = max(t or 0, sum(cp.values()))
        return cp
    if total is None or total <= 0:
        total = 1
    if idx is None:
        idx = 1
    idx = max(1, min(total, idx))
    counts = {"completed": 0, "running": 0, "pending": 0, "failed": 0, "cancelled": 0, "total": total}
    if total == 1:
        if status in ("completed", "completed_with_warnings"):
            counts["completed"] = 1
        elif status == "failed":
            counts["failed"] = 1
        elif status == "cancelled":
            counts["cancelled"] = 1
        elif status == "running":
            counts["running"] = 1
        else:
            counts["pending"] = 1
        return counts
    counts["completed"] = max(0, idx - 1)
    if status in ("completed", "completed_with_warnings"):
        counts["completed"] = idx
    elif status == "failed":
        counts["failed"] = 1
    elif status == "cancelled":
        counts["cancelled"] = 1
    elif status == "running":
        counts["running"] = 1
    counts["pending"] = max(0, total - counts["completed"] - counts["running"] - counts["failed"] - counts["cancelled"])
    return counts


def _outcome_evidence_sources(raw_outcome: Any, meta: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """Collect fail-closed evidence sources (never use raw grade as proof)."""
    sources: List[Mapping[str, Any]] = []
    if isinstance(raw_outcome, Mapping):
        sources.append(raw_outcome)
    if isinstance(meta, Mapping):
        sources.append(meta)
        nested = meta.get("outcome")
        if isinstance(nested, Mapping) and nested is not raw_outcome:
            sources.append(nested)
    return sources


def _strict_convergence_claim(raw_outcome: Any, meta: Mapping[str, Any]) -> bool:
    """Only literal JSON true is accepted; a stated raw outcome is authoritative."""
    if isinstance(raw_outcome, Mapping) and raw_outcome:
        return raw_outcome.get("convergence_claimed") is True
    claims: List[Any] = []
    if isinstance(meta, Mapping):
        if "convergence_claimed" in meta:
            claims.append(meta.get("convergence_claimed"))
        nested = meta.get("outcome")
        if isinstance(nested, Mapping) and "convergence_claimed" in nested:
            claims.append(nested.get("convergence_claimed"))
    return bool(claims) and all(c is True for c in claims)


def _outcome_diag_evidence(sources: Sequence[Mapping[str, Any]]) -> bool:
    for src in sources:
        if src.get("grade") == "diagnostic_only":
            return True
        for key in ("verification_level", "verification_status", "verification_tier"):
            val = src.get(key)
            if val is None:
                continue
            text = str(val).upper()
            if "DIAGNOSTIC" in text or "SMOKE" in text:
                return True
    return False


def _outcome_warning_evidence(sources: Sequence[Mapping[str, Any]],
                              warnings: Sequence[Any]) -> bool:
    if warnings:
        return True
    for src in sources:
        for key in ("warnings_count", "warning_count", "caveats_count", "caveat_count"):
            if key in src and src.get(key) is not None:
                n = _opt_int(src.get(key))
                if n is None or n != 0:
                    return True
        for key in ("warnings", "caveats", "blocking_caveats", "quality_caveats",
                    "warning_caveats", "blockers"):
            val = src.get(key)
            if val is None:
                continue
            if isinstance(val, Mapping) or isinstance(val, (list, tuple, set)):
                if len(val) > 0:
                    return True
            elif isinstance(val, str):
                if val.strip() and val.strip().lower() not in ("none", "null", "[]", "{}"):
                    return True
            elif isinstance(val, bool):
                if val:
                    return True
            elif not isinstance(val, (int, float)):
                return True
        for key in ("has_warnings", "warnings_present", "has_caveats", "caveat_blocking",
                    "blocking_caveat", "blocked_by_caveats"):
            if src.get(key) is True:
                return True
    return False


def _outcome_blocked(sources: Sequence[Mapping[str, Any]],
                     extra_blockers: Optional[Mapping[str, Any]]) -> bool:
    if isinstance(extra_blockers, Mapping):
        if extra_blockers.get("error") or extra_blockers.get("failed_stage") is True \
                or extra_blockers.get("warning_stage") is True:
            return True
        cleanup = extra_blockers.get("cleanup")
        if isinstance(cleanup, Mapping):
            if cleanup.get("cleanup_ok") is False or cleanup.get("status") in ("failed", "warning"):
                return True
            rc = _opt_int(cleanup.get("residue_count"))
            if rc is not None and rc > 0:
                return True
    for src in sources:
        if src.get("failed") is True or src.get("blocked") is True \
                or src.get("success") is False or src.get("ok") is False:
            return True
        err = src.get("error")
        if isinstance(err, Mapping):
            if len(err) > 0:
                return True
        elif isinstance(err, str):
            if err.strip():
                return True
        elif err:
            return True
        if src.get("cleanup_ok") is False:
            return True
        rc = _opt_int(src.get("residue_count"))
        if rc is not None and rc > 0:
            return True
        cleanup = src.get("cleanup")
        if isinstance(cleanup, Mapping):
            if cleanup.get("cleanup_ok") is False or cleanup.get("status") in ("failed", "warning"):
                return True
            rc2 = _opt_int(cleanup.get("residue_count"))
            if rc2 is not None and rc2 > 0:
                return True
        for key in ("blocking_caveats", "blocking_reason", "blocker"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return True
            if isinstance(val, (Mapping, list, tuple)) and len(val) > 0:
                return True
            if val is True:
                return True
    return False


def _outcome_has_conflicting_grade(sources: Sequence[Mapping[str, Any]]) -> bool:
    """An explicit non-converged grade contradicts a converged promotion."""
    for src in sources:
        if "grade" not in src:
            continue
        grade = src.get("grade")
        if grade is None:
            continue
        if not isinstance(grade, str) or grade != "converged_unvalidated":
            return True
    return False


def _display_state_for(status: str, outcome: Mapping[str, Any],
                       warnings: Sequence[Any]) -> str:
    """Terminal display state never advertises plain completed without strict evidence."""
    if status == "completed":
        if outcome.get("grade") == "converged_unvalidated" \
                and outcome.get("convergence_claimed") is True and not warnings:
            return "completed"
        return "completed_with_warnings"
    return status


def _outcome_blockers_from_state(stages: Any, cleanup: Any, error: Any,
                                 events_result: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Collect parsed/override blockers for fail-closed outcome derivation."""
    stages_eff = stages
    cleanup_eff = cleanup
    error_eff = error
    if isinstance(events_result, Mapping):
        if isinstance(events_result.get("stages_override"), list):
            stages_eff = events_result.get("stages_override")
        if isinstance(events_result.get("cleanup_override"), Mapping):
            cleanup_eff = events_result.get("cleanup_override")
        if isinstance(events_result.get("error_override"), Mapping):
            error_eff = events_result.get("error_override")
    stage_list = stages_eff if isinstance(stages_eff, (list, tuple)) else []
    failed_stage = any(isinstance(s, Mapping) and s.get("status") == "failed" for s in stage_list)
    warning_stage = any(isinstance(s, Mapping) and s.get("status") == "warning" for s in stage_list)
    return {
        "error": bool(error_eff),
        "cleanup": cleanup_eff if isinstance(cleanup_eff, Mapping) else {},
        "failed_stage": failed_stage,
        "warning_stage": warning_stage,
    }


def _derive_outcome(status: str, raw_outcome: Any, meta: Mapping[str, Any],
                    warnings: Sequence[Any],
                    extra_blockers: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Derive outcome from evidence, fail-closed; raw ``grade`` is never proof."""
    oc = raw_outcome if isinstance(raw_outcome, Mapping) else {}
    sources = _outcome_evidence_sources(raw_outcome, meta)
    conv = _strict_convergence_claim(raw_outcome, meta)
    vlevel: Any = None
    for src in sources:
        val = src.get("verification_level")
        if val not in (None, ""):
            vlevel = val
            break
    if status in ACTIVE_STATUSES:
        return {"grade": "not_assessed", "convergence_claimed": conv,
                "verification_level": vlevel}
    if status in ("failed", "cancelled"):
        return {"grade": "none", "convergence_claimed": conv, "verification_level": vlevel}

    explicit_grade = oc.get("grade") if oc.get("grade") in OUTCOME_GRADES else None
    if _outcome_diag_evidence(sources):
        return {"grade": "diagnostic_only", "convergence_claimed": conv,
                "verification_level": vlevel}

    warning_evidence = _outcome_warning_evidence(sources, warnings)
    blocked = _outcome_blocked(sources, extra_blockers)
    conflicting_grade = _outcome_has_conflicting_grade(sources)
    if status == "completed_with_warnings":
        grade = "warning" if (warning_evidence or explicit_grade == "warning") else "unconverged"
    elif status == "completed":
        if warning_evidence or blocked:
            grade = "warning"
        elif conv and not conflicting_grade:
            grade = "converged_unvalidated"
        elif not conv:
            grade = "unconverged"
        else:
            # Claimed convergence but an explicit grade contradicts it: never promote.
            grade = explicit_grade if explicit_grade in ("warning", "unconverged") else "warning"
    else:
        grade = "warning"

    # Belt-and-suspenders: only strict, clean evidence may remain converged.
    if grade == "converged_unvalidated":
        strict_ok = (status == "completed" and conv is True and not warning_evidence
                     and not blocked and not conflicting_grade)
        if not strict_ok:
            grade = "warning"
    return {"grade": grade, "convergence_claimed": conv, "verification_level": vlevel}


def _ev_ts(ev: Mapping[str, Any]) -> Optional[str]:
    ts = ev.get("ts")
    return ts if isinstance(ts, str) and _as_aware_dt(ts) is not None else None


def _duration_between(a: Any, b: Any) -> Optional[float]:
    da, db = _as_aware_dt(a), _as_aware_dt(b)
    if da is None or db is None:
        return None
    return _short_duration_s((db - da).total_seconds())


def project_job_detail(meta: Mapping[str, Any], events_result: Mapping[str, Any],
                       *, now: Any = None, stale_override: Any = None,
                       reconstructed: bool = False,
                       source_kind: str = "progress_events") -> Dict[str, Any]:
    """Project persisted meta + events into a read-only JobDetail dict."""
    server_now, mono_now = _dual_now(now)
    meta = dict(meta)
    job_id = str(meta.get("job_id") or "")
    approval = _normalize_approval(meta.get("approval"))
    initial_status = meta.get("initial_status") or meta.get("status")
    if initial_status not in JOB_STATUSES:
        initial_status = "pending_approval" if (approval["required"] and not approval["approved_at"]) else "queued"
    stages = _new_stages()
    status = initial_status
    terminal = False
    started_at = meta.get("started_at") if isinstance(meta.get("started_at"), str) else None
    finished_at: Optional[str] = None
    updated_at = meta.get("created_at") if isinstance(meta.get("created_at"), str) else _iso_now()
    elapsed_final: Optional[float] = None
    last_hb: Optional[str] = None
    last_event_ts: Optional[str] = None
    warnings: List[Dict[str, Any]] = []
    error: Optional[Dict[str, Any]] = None
    cleanup: Dict[str, Any] = {"status": "pending", "cleanup_ok": None, "residue_count": 0,
                               "checked_at": None, "note": None}
    artifacts: List[Dict[str, Any]] = []
    report: Dict[str, Any] = {"status": "not_requested", "label": "report_optional", "error": None}
    postprocess: Dict[str, Any] = {"status": "not_run"}
    residual_samples: Dict[str, List[Dict[str, Any]]] = {}
    residual_latest: Dict[str, float] = {}
    residual_index: Dict[str, int] = {}
    residual_updated: Optional[str] = None
    residual_source: Optional[str] = None
    force_samples: List[Dict[str, Any]] = []
    forces_latest: Optional[Dict[str, Any]] = None
    forces_updated: Optional[str] = None
    moment_samples: List[Dict[str, Any]] = []
    moments_latest: Optional[Dict[str, Any]] = None
    moments_updated: Optional[str] = None
    field_series: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    field_latest: Dict[str, Dict[str, Dict[str, Any]]] = {}
    field_probes: Dict[str, Dict[str, Any]] = {}
    field_variables: List[str] = []
    field_units: Dict[str, str] = {}
    field_errors: List[Dict[str, Any]] = []
    field_updated: Optional[str] = None
    field_source: Optional[str] = None
    field_sampling_source: Optional[str] = None
    field_sample_count = 0
    field_slices_latest: Optional[Dict[str, Any]] = None
    field_slices_updated: Optional[str] = None
    events = list(events_result.get("events") or [])
    case_progress_override = meta.get("study_progress")
    iterations_completed = _opt_int(meta.get("iterations_completed"))
    revision = 0
    last_running_stage: Optional[str] = None
    final_outcome_raw: Optional[Mapping[str, Any]] = None
    log_tail_live: Optional[Dict[str, Any]] = None

    def touch(ev: Mapping[str, Any]) -> Optional[str]:
        nonlocal updated_at, last_event_ts
        ts = _ev_ts(ev)
        if ts:
            updated_at = ts
            last_event_ts = ts
        return ts

    if initial_status == "pending_approval":
        a = _stage_by_id(stages, "approval")
        if a:
            a["status"] = "pending"
            a["message"] = "waiting_for_user_confirmation"
    elif initial_status == "queued":
        s = _stage_by_id(stages, "launch")
        if s:
            s["status"] = "pending"

    for ev in events:
        if not isinstance(ev, Mapping):
            continue
        seq = _opt_int(ev.get("seq"))
        if seq is not None:
            revision = max(revision, seq)
        ev_type = str(ev.get("type") or "")
        ts = touch(ev)
        if terminal:
            # Additive post-terminal field-slice backfill event: an audit-safe
            # append-only update that never changes status/outcome/finished_at
            # or any earlier event; it only replaces the latest slice metric.
            if ev_type == "field_slices":
                cleaned_slices = _clean_slice_summary(ev.get("field_slices"))
                if cleaned_slices and (
                        cleaned_slices.get("slices")
                        or cleaned_slices.get("status")
                        in ("unavailable", "disabled", "not_sampled")):
                    field_slices_latest = cleaned_slices
                    field_slices_updated = ts
            continue

        def _ev_stage() -> Optional[Dict[str, Any]]:
            raw_s = ev.get("stage")
            if raw_s is None:
                if last_running_stage:
                    raw_s = last_running_stage
                else:
                    for s in reversed(stages):
                        if s["status"] not in ("not_run", "pending"):
                            raw_s = s["id"]
                            break
            if raw_s is None:
                return None
            sid = _map_stage_name(raw_s)
            return _stage_by_id(stages, sid) if sid else None

        if ev_type == "job_created":
            st = ev.get("status")
            if st in JOB_STATUSES and not terminal:
                status = st
            if started_at is None and ev.get("started_at") is not None:
                started_at = str(ev.get("started_at"))
            continue
        if ev_type == "status_changed":
            st = ev.get("status")
            if st in JOB_STATUSES:
                status = st
                if st in ("running",) and started_at is None:
                    started_at = ts
                if st in TERMINAL_STATUSES:
                    terminal = True
                    finished_at = ts
                    elapsed_final = _duration_between(started_at, finished_at)
            continue
        if ev_type == "stage_started":
            st_obj = _ev_stage()
            if st_obj is None:
                continue
            st_obj["status"] = "running"
            st_obj["started_at"] = ts
            st_obj["ended_at"] = None
            st_obj["message"] = sanitize_text(ev.get("message") or "", max_len=600) or None
            if ev.get("progress") is not None:
                st_obj["progress"] = _clean_progress(ev.get("progress"))
            last_running_stage = st_obj["id"]
            if status in ("queued", "pending_approval") and not (status == "pending_approval" and not approval.get("approved_at")):
                status = "running"
            if status == "queued":
                status = "running"
            if started_at is None:
                started_at = ts
            continue
        if ev_type == "stage_progress":
            st_obj = _ev_stage()
            if st_obj is None:
                continue
            if status in ("queued",):
                status = "running"
            if status == "pending_approval" and approval.get("approved_at"):
                status = "running"
            if st_obj["started_at"] is None:
                st_obj["started_at"] = ts
            st_obj["status"] = "running"
            st_obj["ended_at"] = None
            st_obj["progress"] = _clean_progress(ev.get("progress"))
            st_obj["message"] = sanitize_text(ev.get("message") or "", max_len=600) or st_obj.get("message")
            last_running_stage = st_obj["id"]
            if started_at is None:
                started_at = ts
            continue
        if ev_type == "stage_finished":
            st_obj = _ev_stage()
            if st_obj is None:
                continue
            st_obj["status"] = ev.get("status") if ev.get("status") in STAGE_STATUSES else "done"
            if st_obj["started_at"] is None:
                st_obj["started_at"] = ts
            st_obj["ended_at"] = ts
            st_obj["duration_s"] = _short_duration_s(ev.get("duration_s"))
            if st_obj["duration_s"] is None:
                st_obj["duration_s"] = _duration_between(st_obj["started_at"], st_obj["ended_at"])
            msg = sanitize_text(ev.get("message") or "", max_len=600) or None
            if msg:
                st_obj["message"] = msg
            if ev.get("progress") is not None:
                st_obj["progress"] = _clean_progress(ev.get("progress"))
            if last_running_stage == st_obj["id"]:
                last_running_stage = None
            continue
        if ev_type == "sample_batch":
            residuals_raw = ev.get("residuals")
            if isinstance(residuals_raw, Mapping):
                residual_updated = ts
                residual_source = residual_source or "events"
                for eq, raw_vals in list(residuals_raw.items())[:64]:
                    eqs = str(eq)[:80]
                    vals: List[float] = []
                    if isinstance(raw_vals, Mapping) and isinstance(raw_vals.get("values"), (list, tuple)):
                        raw_vals = raw_vals.get("values")
                    if isinstance(raw_vals, (list, tuple)):
                        for v in raw_vals:
                            f = _finite(v)
                            if f is not None and f >= 0:
                                vals.append(f)
                    elif _finite(raw_vals) is not None and float(raw_vals) >= 0:
                        vals.append(float(raw_vals))
                    if not vals:
                        continue
                    seq0 = residual_index.get(eqs, 0)
                    base_i = _opt_int(ev.get("iteration"))
                    samples = residual_samples.setdefault(eqs, [])
                    for off, v in enumerate(vals, start=1):
                        idx = (base_i + off - 1) if base_i is not None and base_i > 0 else seq0 + off
                        samples.append({"i": idx, "v": v})
                    residual_index[eqs] = max(seq0 + len(vals), (base_i + len(vals) - 1) if base_i is not None else 0)
                    residual_latest[eqs] = vals[-1]
                    if len(samples) > MAX_SAMPLE_POINTS:
                        del samples[:-MAX_SAMPLE_POINTS]
            f_raw = ev.get("forces")
            if isinstance(f_raw, Mapping) and f_raw:
                forces_latest = _jsonable(f_raw)
                forces_updated = ts
                force_samples.append({"i": _opt_int(ev.get("iteration")), "at": ts,
                                      "values": _jsonable(f_raw)})
                if len(force_samples) > MAX_SAMPLE_POINTS:
                    del force_samples[:-MAX_SAMPLE_POINTS]
            m_raw = ev.get("moments")
            if isinstance(m_raw, Mapping) and m_raw:
                moments_latest = _jsonable(m_raw)
                moments_updated = ts
                moment_samples.append({"i": _opt_int(ev.get("iteration")), "at": ts,
                                       "values": _jsonable(m_raw)})
                if len(moment_samples) > MAX_SAMPLE_POINTS:
                    del moment_samples[:-MAX_SAMPLE_POINTS]
            fi_raw = ev.get("fields")
            if isinstance(fi_raw, Mapping):
                rows_in = fi_raw.get("rows")
                if isinstance(rows_in, (list, tuple)):
                    for row in list(rows_in)[:128]:
                        if not isinstance(row, Mapping):
                            continue
                        pn = sanitize_text(row.get("probe") or "", max_len=80)
                        vn = sanitize_text(row.get("variable") or "", max_len=80)
                        val = _finite(row.get("value"))
                        if not pn or not vn or val is None:
                            continue
                        step_i = _opt_int(row.get("step"))
                        if step_i is None:
                            step_i = _opt_int(ev.get("iteration"))
                        time_s = _finite(row.get("time_s"))
                        unit = sanitize_text(row.get("unit") or "", max_len=30) or field_units.get(vn)
                        if unit:
                            field_units.setdefault(vn, unit)
                        if vn not in field_variables:
                            field_variables.append(vn)
                        point: Dict[str, Any] = {"i": step_i, "t": time_s, "v": val}
                        series = field_series.setdefault(pn, {}).setdefault(vn, [])
                        series.append(point)
                        if len(series) > MAX_SAMPLE_POINTS:
                            del series[:-MAX_SAMPLE_POINTS]
                        latest_entry: Dict[str, Any] = {
                            "value": val, "step": step_i, "time_s": time_s,
                            "unit": unit, "at": ts,
                        }
                        field_latest.setdefault(pn, {})[vn] = latest_entry
                        field_sample_count += 1
                        field_updated = ts
                        field_source = "events"
                        src = sanitize_text(fi_raw.get("sampling_source") or "", max_len=120)
                        if src and not field_sampling_source:
                            field_sampling_source = src
                probes_in = fi_raw.get("probes")
                if isinstance(probes_in, (list, tuple)):
                    for pmeta in list(probes_in)[:32]:
                        if not isinstance(pmeta, Mapping):
                            continue
                        nm = sanitize_text(pmeta.get("name") or "", max_len=80)
                        if not nm:
                            continue
                        entry: Dict[str, Any] = {"name": nm}
                        for axis in ("x", "y", "z"):
                            f = _finite(pmeta.get(axis))
                            if f is not None:
                                entry[axis] = f
                        field_probes[nm] = entry
                vars_in = fi_raw.get("variables")
                if isinstance(vars_in, (list, tuple)):
                    for vname in list(vars_in)[:24]:
                        if isinstance(vname, str):
                            sv = sanitize_text(vname, max_len=80)
                            if sv and sv not in field_variables:
                                field_variables.append(sv)
                units_in = fi_raw.get("units")
                if isinstance(units_in, Mapping):
                    for uk, uv in list(units_in.items())[:24]:
                        if isinstance(uk, str) and isinstance(uv, str):
                            uks = sanitize_text(uk, max_len=80)
                            uvs = sanitize_text(uv, max_len=30)
                            if uks and uvs:
                                field_units.setdefault(uks, uvs)
                errs_in = fi_raw.get("errors")
                if isinstance(errs_in, (list, tuple)):
                    for er in list(errs_in)[:20]:
                        if not isinstance(er, Mapping):
                            continue
                        emsg = sanitize_text(er.get("error") or er.get("message") or "", max_len=300)
                        if not emsg:
                            continue
                        eentry: Dict[str, Any] = {"error": emsg, "at": ts}
                        for key in ("probe", "variable"):
                            sv = sanitize_text(er.get(key) or "", max_len=80)
                            if sv:
                                eentry[key] = sv
                        step_e = _opt_int(er.get("step"))
                        if step_e is not None:
                            eentry["step"] = step_e
                        t_e = _finite(er.get("time_s"))
                        if t_e is not None:
                            eentry["time_s"] = t_e
                        field_errors.append(eentry)
                        if len(field_errors) > 50:
                            del field_errors[:-50]
            continue
        if ev_type == "log_tail":
            raw_lt = ev.get("log_tail") if isinstance(ev.get("log_tail"), Mapping) else ev
            lines_lt = raw_lt.get("lines") if isinstance(raw_lt.get("lines"), list) else []
            clean_lt = sanitize_log_lines(lines_lt, max_lines=MAX_LOG_LINES)
            log_tail_live = {
                "available": bool(clean_lt) or bool(raw_lt.get("available")),
                "lines": clean_lt,
                "captured_at": raw_lt.get("captured_at") if isinstance(raw_lt.get("captured_at"), str) else ts,
                "truncated": bool(raw_lt.get("truncated")),
                "total_returned": len(clean_lt),
            }
            continue
        if ev_type == "field_slices":
            cleaned_slices = _clean_slice_summary(ev.get("field_slices"))
            if cleaned_slices and (cleaned_slices.get("slices")
                                   or cleaned_slices.get("status")
                                   in ("unavailable", "disabled", "not_sampled")):
                field_slices_latest = cleaned_slices
                field_slices_updated = ts
            continue
        if ev_type == "heartbeat":
            last_hb = ts
            continue
        if ev_type == "warning":
            w = _clean_warning(ev, at=ts)
            warnings.append(w)
            if len(warnings) > 100:
                del warnings[:len(warnings) - 100]
            continue
        if ev_type == "error":
            error = _clean_error({**dict(ev), "occurred_at": ev.get("occurred_at") or ts})
            if ev.get("status") in JOB_STATUSES:
                status = ev.get("status")
                if status in TERMINAL_STATUSES:
                    terminal = True
                    finished_at = ts
                    elapsed_final = _duration_between(started_at, finished_at)
            continue
        if ev_type == "artifact_available":
            raw_a = ev.get("artifact") if isinstance(ev.get("artifact"), Mapping) else ev
            art = _clean_artifact(raw_a)
            existing = next((i for i, a in enumerate(artifacts) if a["id"] == art["id"]), None)
            if existing is None:
                artifacts.append(art)
            else:
                artifacts[existing] = art
            continue
        if ev_type == "cleanup":
            if ev.get("status") is not None:
                cleanup["status"] = str(ev.get("status"))[:40]
            if ev.get("cleanup_ok") is not None:
                cleanup["cleanup_ok"] = bool(ev.get("cleanup_ok"))
                if ev.get("status") is None:
                    cleanup["status"] = "done" if cleanup["cleanup_ok"] else "failed"
            rc = _opt_int(ev.get("residue_count"))
            if rc is not None:
                cleanup["residue_count"] = max(0, rc)
            elif isinstance(ev.get("residue_after"), list):
                cleanup["residue_count"] = len(ev.get("residue_after") or [])
            cleanup["checked_at"] = cleanup.get("checked_at") or ts
            if ev.get("note"):
                cleanup["note"] = sanitize_text(ev.get("note"), max_len=400)
            continue
        if ev_type == "postprocess_status":
            st = str(ev.get("status") or "")
            if st in POSTPROCESS_STATUSES:
                postprocess = {"status": st}
                if ev.get("note"):
                    postprocess["note"] = sanitize_text(ev.get("note"), max_len=400)
            continue
        if ev_type == "report_status":
            raw_r = ev.get("report") if isinstance(ev.get("report"), Mapping) else ev
            st = str(raw_r.get("status") or "")
            if st in REPORT_STATUSES:
                report = {"status": st, "label": "report_optional", "error": None}
                if raw_r.get("note"):
                    report["note"] = sanitize_text(raw_r.get("note"), max_len=400)
                if raw_r.get("error"):
                    report["error"] = sanitize_text(raw_r.get("error"), max_len=400)
            continue
        if ev_type == "job_finished":
            st = ev.get("status")
            if st in TERMINAL_STATUSES:
                status = st
            else:
                status = "completed"
            terminal = True
            finished_at = ev.get("finished_at") if isinstance(ev.get("finished_at"), str) else ts
            elapsed_final = _short_duration_s(ev.get("elapsed_s"))
            if elapsed_final is None:
                elapsed_final = _duration_between(started_at, finished_at)
            if ev.get("warnings") is not None and isinstance(ev.get("warnings"), list):
                for w in ev.get("warnings"):
                    warnings.append(_clean_warning(w, at=ts))
            if isinstance(ev.get("cleanup"), Mapping):
                c = ev["cleanup"]
                if c.get("status") is not None:
                    cleanup["status"] = str(c.get("status"))[:40]
                if c.get("cleanup_ok") is not None:
                    cleanup["cleanup_ok"] = bool(c.get("cleanup_ok"))
                    if c.get("status") is None:
                        cleanup["status"] = "done" if cleanup["cleanup_ok"] else "failed"
                rc = _opt_int(c.get("residue_count"))
                if rc is not None:
                    cleanup["residue_count"] = max(0, rc)
                if c.get("note"):
                    cleanup["note"] = sanitize_text(c.get("note"), max_len=400)
                cleanup["checked_at"] = cleanup.get("checked_at") or ts
            if isinstance(ev.get("artifacts"), list):
                artifacts = [_clean_artifact(a) for a in ev.get("artifacts") or [] if isinstance(a, Mapping)][:100]
            if ev.get("report_status") is not None:
                raw_r = ev.get("report_status")
                if isinstance(raw_r, Mapping):
                    st_r = str(raw_r.get("status") or "")
                    if st_r in REPORT_STATUSES:
                        report = {"status": st_r, "label": "report_optional",
                                  "error": sanitize_text(raw_r.get("error"), max_len=400) if raw_r.get("error") else None}
                        if raw_r.get("note") is not None:
                            report["note"] = sanitize_text(raw_r.get("note"), max_len=400)
                elif isinstance(raw_r, str) and raw_r in REPORT_STATUSES:
                    report = {"status": raw_r, "label": "report_optional", "error": None}
            if ev.get("postprocess_status") is not None:
                raw_p = ev.get("postprocess_status")
                st_p = raw_p.get("status") if isinstance(raw_p, Mapping) else raw_p
                if isinstance(st_p, str) and st_p in POSTPROCESS_STATUSES:
                    postprocess = {"status": st_p}
            if isinstance(ev.get("error"), Mapping):
                error = _clean_error({**dict(ev["error"]), "occurred_at": ev["error"].get("occurred_at") or ts})
            if isinstance(ev.get("outcome"), Mapping):
                final_outcome_raw = ev.get("outcome")
            ic = _opt_int(ev.get("iterations_completed"))
            if ic is not None:
                iterations_completed = max(0, ic)
            continue
        # Unknown event types and unknown fields are ignored (forward compatible).

    # If events had no job_finished but status_changed terminal, finalize.
    if not terminal and status in TERMINAL_STATUSES:
        terminal = True
        finished_at = finished_at or updated_at
        elapsed_final = elapsed_final if elapsed_final is not None else _duration_between(started_at, finished_at)
    if not terminal and revision == 0:
        # No events yet; revision remains 0 (displayed as 0, not a fake seq).
        revision = 0

    # Fill default outcome and finalize status-related defaults.
    if terminal and status == "completed_with_warnings" and not warnings:
        pass
    outcome_warnings: Sequence[Any] = warnings
    if isinstance(events_result.get("warnings_override"), list):
        outcome_warnings = list(events_result["warnings_override"])
    outcome = _derive_outcome(
        status,
        final_outcome_raw if final_outcome_raw is not None else (
            meta.get("outcome") if isinstance(meta.get("outcome"), Mapping) else None),
        meta, outcome_warnings,
        extra_blockers=_outcome_blockers_from_state(stages, cleanup, error, events_result),
    )
    if meta.get("verification_level") and not outcome.get("verification_level"):
        outcome["verification_level"] = meta.get("verification_level")

    # Stage status defaults/heartbeat/current stage.
    current_stage: Optional[Dict[str, Any]] = None
    if terminal:
        for s in stages:
            if s["status"] == "failed":
                current_stage = s
        if current_stage is None:
            for s in reversed(stages):
                if s["status"] in ("done", "warning", "failed", "skipped"):
                    current_stage = s
                    break
        if any(s["status"] not in ("not_run", "pending") for s in stages):
            pass
        else:
            # No stage events (e.g. failed before launch): keep failure stage if error names it.
            if isinstance(error, Mapping) and error.get("stage") in STAGE_INDEX_BY_ID:
                failed_sid = error.get("stage")
                fs = _stage_by_id(stages, failed_sid)
                if fs:
                    fs["status"] = "failed"
                    current_stage = fs
    else:
        running = [s for s in stages if s["status"] == "running"]
        if running:
            current_stage = running[-1]
        elif status == "pending_approval":
            current_stage = _stage_by_id(stages, "approval")
        elif status == "queued":
            current_stage = _stage_by_id(stages, "launch")
        else:
            for s in reversed(stages):
                if s["status"] in ("done", "warning", "failed"):
                    current_stage = s
                    break
    if terminal and isinstance(error, Mapping) and error.get("stage") in STAGE_INDEX_BY_ID:
        # Ensure error stage is marked failed if event stream did not close it.
        es = _stage_by_id(stages, error.get("stage"))
        if es and es["status"] not in ("done",):
            es["status"] = "failed"
            if current_stage is None or current_stage["status"] != "failed":
                current_stage = es
    if status == "failed":
        # A failed job should have at least its failure stage visible; don't invent if none.
        pass

    # Heartbeat derived server-side; stale only for non-terminal running jobs.
    stale_after = default_stale_after_s(meta, stale_override)
    hb_interval = _finite(meta.get("heartbeat_interval_s")) or DEFAULT_HEARTBEAT_INTERVAL_S
    heartbeat: Dict[str, Any] = {
        "at": last_hb, "age_s": None, "interval_s": hb_interval,
        "stale_after_s": stale_after, "state": "not_available",
    }
    display_state = status
    if status not in TERMINAL_STATUSES and status == "running":
        if last_hb:
            hb_dt = _as_aware_dt(last_hb)
            if hb_dt is not None:
                age = max(0.0, (server_now - hb_dt).total_seconds())
                heartbeat["age_s"] = _round_age(age)
                heartbeat["state"] = "stale" if age > stale_after else "fresh"
        elif last_event_ts:
            ev_dt = _as_aware_dt(last_event_ts)
            if ev_dt is not None:
                age = max(0.0, (server_now - ev_dt).total_seconds())
                if age > stale_after:
                    heartbeat["age_s"] = _round_age(age)
                    heartbeat["state"] = "stale"
                    heartbeat["last_activity_at"] = last_event_ts
        if heartbeat["state"] == "stale":
            display_state = "unknown"
    # Terminal jobs never show stale unknown; plain completed display_state
    # requires strict converged evidence, otherwise surface as warnings state.
    if terminal:
        display_state = _display_state_for(status, outcome, warnings)

    # Progress summary computed from current stage only (never time-interpolated).
    stage_progress = current_stage.get("progress") if current_stage else None
    if status in ("pending_approval", "queued") or reconstructed:
        prog = _clean_progress(None)
    elif isinstance(stage_progress, Mapping):
        prog = _clean_progress(stage_progress)
    else:
        prog = _clean_progress(None)
    if current_stage and current_stage.get("status") == "running" and prog.get("kind") == "none":
        prog = {"kind": "indeterminate", "current": None, "target": None, "unit": None,
                "percent": None,
                "message": sanitize_text(current_stage.get("message") or "", max_len=400) or None}
    case_progress = _case_counts_from_meta(meta, status, case_progress_override)
    prog["case_progress"] = case_progress

    # Elapsed: real start/end or server now while running; null if not started.
    if terminal:
        if elapsed_final is None and started_at and finished_at:
            elapsed_final = _duration_between(started_at, finished_at)
        elapsed_s = elapsed_final
    elif started_at:
        sd = _as_aware_dt(started_at)
        elapsed_s = _round_age((server_now - sd).total_seconds()) if sd is not None else None
    else:
        elapsed_s = None
    if not terminal and finished_at is not None:
        finished_at = None

    # Metrics normalized for both live and reconstructed jobs.
    residual_metric: Dict[str, Any] = {
        "available": bool(residual_samples),
        "source": residual_source if residual_samples else None,
        "updated_at": residual_updated if residual_samples else None,
        "latest": dict(residual_latest) if residual_samples else {},
        "samples": residual_samples,
        "scale": "log" if residual_samples else None,
        "note": None,
    }
    if not residual_samples:
        residual_metric["reason"] = "no_residual_samples"
    if isinstance(events_result.get("metrics_residuals"), Mapping):
        residual_metric = _jsonable(events_result["metrics_residuals"])
    forces_metric: Dict[str, Any] = {
        "available": forces_latest is not None,
        "source": "events" if forces_latest is not None else None,
        "updated_at": forces_updated,
        "net": forces_latest,
        "cl": None, "cd": None,
        "samples": force_samples,
    }
    if forces_latest is None:
        forces_metric["reason"] = "not_yet_extracted"
    moments_metric: Dict[str, Any] = {
        "available": moments_latest is not None,
        "source": "events" if moments_latest is not None else None,
        "updated_at": moments_updated,
        "net": moments_latest,
        "samples": moment_samples,
    }
    if moments_latest is None:
        moments_metric["reason"] = "not_yet_extracted"
    fields_metric: Dict[str, Any] = {
        "available": bool(field_series),
        "source": field_source if field_series else None,
        "updated_at": field_updated if field_series else None,
        "probes": [dict(field_probes[k]) for k in field_probes],
        "variables": list(field_variables),
        "units": dict(field_units),
        "latest": field_latest if field_series else {},
        "series": field_series if field_series else {},
        "errors": field_errors[-50:],
        "sample_count": field_sample_count,
        "sampling_source": field_sampling_source,
    }
    if not field_series:
        fields_metric["reason"] = ("only_field_sample_errors" if field_errors
                                   else "no_field_samples")
    if field_slices_latest is not None:
        field_slices_metric: Dict[str, Any] = dict(field_slices_latest)
        # UI contract: metrics.field_slices.slices is always a list, including
        # explicit not_sampled/disabled/unavailable markers with zero slices.
        if not isinstance(field_slices_metric.get("slices"), list):
            field_slices_metric["slices"] = []
        field_slices_metric["available"] = any(
            isinstance(s, Mapping) and s.get("status") in ("ok", "partial")
            and any(isinstance(v, Mapping) and v.get("available") is True
                    for v in (s.get("variables") or {}).values())
            for s in (field_slices_metric.get("slices") or [])
        )
        field_slices_metric["updated_at"] = field_slices_updated
    else:
        # Old/legacy jobs and runs without slice sampling are never fabricated
        # into having a field; they carry an explicit not-sampled marker.
        field_slices_metric = {
            "available": False, "status": "not_sampled", "slices": [],
            "reason": "no_field_slices_event", "updated_at": None,
        }

    # Report/postprocess independent defaults.
    if meta.get("report_requested") and report.get("status") == "not_requested":
        report = {"status": "queued", "label": "report_optional", "error": None}

    # Sanitize warning list and cap.
    warnings = [_clean_warning(w) for w in warnings][:100]

    # Reconstructed jobs supply prepared blocks via events_result overlay.
    if reconstructed:
        # Reconstructed artifact data is provided in meta/events_result by the
        # reconstruction helper; never mix in fake live heartbeat/progress.
        if isinstance(events_result.get("artifact_override"), Mapping):
            pass

    # Summary fields shared with JobSummary.
    mesh = _norm_mesh(meta.get("mesh"))
    stage_summary = None
    if current_stage:
        stage_summary = {
            "id": current_stage["id"], "index": current_stage["index"],
            "total": len(stages), "status": current_stage["status"],
            "label_key": current_stage["label_key"],
        }
    artifacts_ready = sum(1 for a in artifacts if a.get("status") == "ready")
    artifacts_pending = sum(1 for a in artifacts if a.get("status") == "pending")
    artifacts_failed = sum(1 for a in artifacts if a.get("status") == "failed")
    case_label = sanitize_text(meta.get("case_label") or "", max_len=240) or None
    goal_summary = sanitize_text(meta.get("goal_summary") or "", max_len=1000) or None
    study_progress = {
        "cases_total": case_progress.get("total"),
        "cases_completed": case_progress.get("completed"),
        "cases_running": case_progress.get("running"),
        "cases_pending": case_progress.get("pending"),
        "cases_failed": case_progress.get("failed"),
        "cases_cancelled": case_progress.get("cancelled"),
        "active_job_id": job_id if status in ACTIVE_STATUSES else None,
    }
    case_summaries = meta.get("case_summaries")
    if isinstance(case_summaries, list) and case_summaries:
        study_progress["cases"] = _jsonable(case_summaries)
    approval_out = {
        "required": bool(approval.get("required")),
        "approved_at": approval.get("approved_at"),
        "by": approval.get("approved_by"),
        "label": approval.get("approved_by") or ("approved" if approval.get("approved_at") else None),
        "approval_ref": approval.get("approval_ref"),
    }
    plan = {
        "goal": goal_summary or sanitize_text(meta.get("study_title") or "", max_len=300),
        "mesh": {"label": mesh.get("label"), "cells": mesh.get("cells"), "sha256": mesh.get("sha256")},
        "cases": {"count": case_progress.get("total"), "vary": _jsonable(meta.get("vary") or []) if isinstance(meta.get("vary"), list) else [], "serial": bool(meta.get("serial", True))},
        "budget": _jsonable(meta.get("budget_summary") or {}) if isinstance(meta.get("budget_summary"), Mapping) else {},
        "approved": approval_out,
        "limitations": _jsonable(meta.get("limitations") or []) if isinstance(meta.get("limitations"), list) else [],
    }
    log_tail = {"available": False, "lines": [], "captured_at": None,
                "truncated": False, "total_returned": 0}
    if log_tail_live is not None:
        log_tail = log_tail_live
    if isinstance(events_result.get("log_tail_override"), Mapping):
        log_tail = _jsonable(events_result["log_tail_override"])
    if isinstance(events_result.get("cleanup_override"), Mapping):
        cleanup = _jsonable(events_result["cleanup_override"])
    if isinstance(events_result.get("metrics_override"), Mapping):
        mo = events_result["metrics_override"]
        if isinstance(mo.get("residuals"), Mapping):
            residual_metric = _jsonable(mo["residuals"])
        if isinstance(mo.get("forces"), Mapping):
            forces_metric = _jsonable(mo["forces"])
        if isinstance(mo.get("moments"), Mapping):
            moments_metric = _jsonable(mo["moments"])
        if isinstance(mo.get("fields"), Mapping):
            fields_metric = _jsonable(mo["fields"])
    if isinstance(events_result.get("artifacts_override"), list):
        artifacts = [_clean_artifact(a) for a in events_result["artifacts_override"] if isinstance(a, Mapping)][:100]
        artifacts_ready = sum(1 for a in artifacts if a.get("status") == "ready")
        artifacts_pending = sum(1 for a in artifacts if a.get("status") == "pending")
        artifacts_failed = sum(1 for a in artifacts if a.get("status") == "failed")
    if isinstance(events_result.get("warnings_override"), list):
        warnings = [_clean_warning(w) for w in events_result["warnings_override"]][:100]
    if isinstance(events_result.get("error_override"), Mapping):
        error = _clean_error(events_result["error_override"])
    if isinstance(events_result.get("outcome_override"), Mapping):
        outcome = _derive_outcome(
            status, events_result["outcome_override"], meta, warnings,
            extra_blockers=_outcome_blockers_from_state(stages, cleanup, error, events_result),
        )
    if isinstance(events_result.get("plan_override"), Mapping):
        plan = _jsonable(events_result["plan_override"])
    if isinstance(events_result.get("stages_override"), list):
        stages = events_result["stages_override"]
        # Keep summary stage consistent with supplied stages.
        for s in stages:
            if s.get("id") == (current_stage or {}).get("id"):
                stage_summary = {"id": s["id"], "index": s.get("index", STAGE_INDEX_BY_ID.get(s["id"])),
                                 "total": len(stages), "status": s.get("status"),
                                 "label_key": s.get("label_key", f"stage.{s['id']}")}
                break
    if isinstance(events_result.get("progress_override"), Mapping):
        prog = _jsonable(events_result["progress_override"])
    if isinstance(events_result.get("heartbeat_override"), Mapping):
        heartbeat = _jsonable(events_result["heartbeat_override"])
    if events_result.get("revision_override") is not None:
        revision = _opt_int(events_result.get("revision_override")) or revision
    if events_result.get("iterations_override") is not None:
        iterations_completed = _opt_int(events_result.get("iterations_override"))
    timeline_confidence = "reconstructed_final_only" if reconstructed else "events"
    if reconstructed:
        heartbeat = {
            "at": None, "age_s": None, "interval_s": None,
            "stale_after_s": float(stale_after), "state": "not_available",
        }
        display_state = _display_state_for(status, outcome, warnings)
        prog = {"kind": "none", "current": None, "target": None, "unit": None,
                "percent": None, "message": None, "case_progress": case_progress}

    job = {
        "job_id": job_id,
        "study_id": sanitize_text(meta.get("study_id") or job_id, max_len=160),
        "study_title": sanitize_text(meta.get("study_title") or job_id, max_len=300),
        "route": str(meta.get("route") or "B"),
        "solver": infer_job_solver(meta),
        "goal_summary": goal_summary,
        "owner_label": meta.get("owner_label"),
        "case_id": sanitize_text(meta.get("case_id") or job_id, max_len=160),
        "case_label": case_label,
        "case_index": _opt_int(meta.get("case_index")) or 1,
        "case_total": case_progress.get("total") or 1,
        "status": status,
        "display_state": display_state,
        "stage": stage_summary,
        "outcome": outcome,
        "progress": prog,
        "heartbeat": heartbeat,
        "started_at": started_at,
        "updated_at": updated_at,
        "finished_at": finished_at if terminal else None,
        "elapsed_s": elapsed_s,
        "mesh": mesh,
        "warnings_count": len(warnings),
        "error": error,
        "cleanup": cleanup,
        "artifacts_summary": {"ready": artifacts_ready, "pending": artifacts_pending, "failed": artifacts_failed},
        "report": report,
        "postprocess": postprocess,
        "timeline_confidence": timeline_confidence,
        "revision": revision,
        "study_progress": study_progress,
        "reconstructed": bool(reconstructed),
        "read_error": None,
        "source": "reconstructed_final_only" if reconstructed else source_kind,
        "iterations_completed": iterations_completed,
        # detail-only:
        "plan": plan,
        "stages": stages,
        "metrics": {"residuals": residual_metric, "forces": forces_metric,
                    "moments": moments_metric, "fields": fields_metric,
                    "field_slices": field_slices_metric},
        "log_tail": log_tail,
        "warnings": warnings,
        "artifacts": artifacts,
        "case_refs": [{
            "job_id": job_id, "case_index": _opt_int(meta.get("case_index")) or 1,
            "case_label": case_label, "status": status,
            "outcome_grade": outcome.get("grade"),
        }],
        "read_warnings": list(events_result.get("warnings") or []),
        "partial_log": bool(events_result.get("partial_log", False)),
        "bad_lines": int(events_result.get("bad_lines") or 0),
        "events_truncated": bool(events_result.get("truncated", False)),
    }
    title_parts = build_job_title_parts(job)
    job["title_parts"] = title_parts
    job["display_title"] = job_display_title(title_parts, "zh")
    job["display_title_en"] = job_display_title(title_parts, "en")
    # Fail-closed final gate: never let a raw/forged grade bypass evidence rules.
    if status in ("failed", "cancelled"):
        job["outcome"]["grade"] = "none"
    elif terminal:
        if job["outcome"].get("grade") == "converged_unvalidated":
            strict_ok = (status == "completed"
                         and job["outcome"].get("convergence_claimed") is True
                         and not warnings)
            if not strict_ok:
                job["outcome"]["grade"] = "warning"
        job["display_state"] = _display_state_for(status, job["outcome"], warnings)
    return _jsonable(job)


SUMMARY_KEYS = (
    "job_id", "study_id", "study_title", "route", "solver", "title_parts", "display_title",
    "display_title_en", "goal_summary", "owner_label",
    "case_id", "case_label", "case_index", "case_total", "status", "display_state",
    "stage", "outcome", "progress", "heartbeat", "started_at", "updated_at",
    "finished_at", "elapsed_s", "mesh", "warnings_count", "error", "cleanup",
    "artifacts_summary", "report", "postprocess", "timeline_confidence", "revision",
    "study_progress", "reconstructed", "read_error", "iterations_completed",
)


def job_summary_from_detail(detail: Mapping[str, Any]) -> Dict[str, Any]:
    out = {k: _jsonable(detail.get(k)) for k in SUMMARY_KEYS if k in detail}
    out.setdefault("read_error", detail.get("read_error"))
    return out


def _empty_error_summary(job_id: str, read_error: str) -> Dict[str, Any]:
    return {
        "job_id": job_id, "study_id": job_id, "study_title": job_id, "route": "B",
        "solver": "fluent",
        "title_parts": build_job_title_parts({"job_id": job_id, "study_id": job_id, "study_title": job_id}),
        "display_title": job_id, "display_title_en": job_id,
        "goal_summary": None, "owner_label": None, "case_id": job_id, "case_label": None,
        "case_index": 1, "case_total": 1, "status": "unknown", "display_state": "unknown",
        "stage": None,
        "outcome": {"grade": "not_assessed", "convergence_claimed": False, "verification_level": None},
        "progress": {"kind": "none", "current": None, "target": None, "unit": None,
                     "percent": None, "message": None,
                     "case_progress": {"completed": 0, "running": 0, "pending": 0,
                                       "failed": 0, "cancelled": 0, "total": 1}},
        "heartbeat": {"at": None, "age_s": None, "interval_s": None,
                      "stale_after_s": DEFAULT_STALE_AFTER_S, "state": "not_available"},
        "started_at": None, "updated_at": None, "finished_at": None, "elapsed_s": None,
        "mesh": {"label": None, "short_id": None, "cells": None, "sha256": None},
        "warnings_count": 0, "error": None,
        "cleanup": {"status": "pending", "cleanup_ok": None, "residue_count": 0,
                    "checked_at": None, "note": None},
        "artifacts_summary": {"ready": 0, "pending": 0, "failed": 0},
        "report": {"status": "not_requested", "label": "report_optional", "error": None},
        "postprocess": {"status": "not_run"},
        "timeline_confidence": "none", "revision": 0,
        "study_progress": {"cases_total": 1, "cases_completed": 0, "cases_running": 0,
                           "cases_pending": 1, "cases_failed": 0, "cases_cancelled": 0,
                           "active_job_id": None},
        "reconstructed": False, "read_error": read_error, "iterations_completed": None,
    }


# ---------------------------------------------------------------------------
# Final-only reconstruction from allowlisted route_b run artifacts
# ---------------------------------------------------------------------------

def _find_single(directory: Path, suffix: str) -> Optional[Path]:
    try:
        cands = sorted([p for p in directory.iterdir()
                        if p.is_file() and not p.is_symlink() and p.name.endswith(suffix)
                        and not p.name.startswith(".")], key=lambda p: p.name)
        return cands[0] if cands else None
    except OSError:
        return None


def _safe_under(path: Path, root: Path) -> bool:
    try:
        rp = path.resolve()
        rr = root.resolve()
        rp.relative_to(rr)
        return True
    except Exception:
        return False


def _allowed_run_dirs(route_root: Path) -> List[Path]:
    out: List[Path] = []
    try:
        if not route_root.is_dir() or route_root.is_symlink():
            return out
        root_res = route_root.resolve()
        # bounded fixed depth <= 4; reject symlinks and hidden/private dirs
        stack: List[Tuple[Path, int]] = [(route_root, 0)]
        while stack:
            cur, depth = stack.pop()
            try:
                children = sorted(cur.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for p in children:
                if p.is_symlink() or p.name.startswith("."):
                    continue
                if p.is_dir():
                    if depth < 4 and _safe_under(p, root_res):
                        stack.append((p, depth + 1))
                elif p.is_file():
                    # peek only if parent might be a run dir: handled after scan
                    pass
            # A directory is a candidate when it directly contains result or snapshot.
            if depth > 0 and _safe_under(cur, root_res):
                if _find_single(cur, "_result.json") or _find_single(cur, "_snapshot.json"):
                    out.append(cur)
        return sorted(set(out), key=lambda p: p.relative_to(root_res).as_posix())
    except OSError:
        return out


def _rel_under(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.name


def _stable_reconstructed_id(rel_key: str) -> str:
    return "b1_final_" + hashlib.sha256(rel_key.encode("utf-8")).hexdigest()[:12]


def _mesh_from_result(result: Mapping[str, Any], snapshot: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    mesh = result.get("mesh") if isinstance(result.get("mesh"), Mapping) else {}
    sha = mesh.get("sha256_expected") or mesh.get("sha256_before") or mesh.get("sha256")
    if not sha and isinstance(snapshot, Mapping) and isinstance(snapshot.get("model"), Mapping):
        sha = snapshot["model"].get("mesh_sha256")
    label = None
    mf = mesh.get("file")
    if isinstance(mf, str) and mf:
        name = mf.replace("\\", "/").split("/")[-1]
        for suffix in (".msh.h5", ".msh", ".cas.h5"):
            if name.lower().endswith(suffix):
                name = name[: -len(suffix)]
                break
        label = sanitize_text(name, max_len=120)
    if not label and isinstance(snapshot, Mapping) and isinstance(snapshot.get("model"), Mapping):
        grid = snapshot["model"].get("grid_id")
        if isinstance(grid, str) and ":" in grid:
            label = sanitize_text(grid.rsplit(":", 1)[0], max_len=120)
    cells = None
    if isinstance(snapshot, Mapping) and isinstance(snapshot.get("model"), Mapping):
        cells = _opt_int(snapshot["model"].get("cells") or snapshot["model"].get("cell_count"))
    sha_s = sha if isinstance(sha, str) else None
    return {"label": label, "cells": cells, "sha256": sha_s,
            "short_id": sha_s[:8].upper() if sha_s else None}


def _residual_metrics_from_artifacts(result: Mapping[str, Any],
                                     snapshot: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    rs = result.get("residual_series") if isinstance(result.get("residual_series"), Mapping) else {}
    final_map = result.get("residuals_final") if isinstance(result.get("residuals_final"), Mapping) else {}
    snap_res = snapshot.get("residuals") if isinstance(snapshot, Mapping) and isinstance(snapshot.get("residuals"), Mapping) else {}
    by_eq = rs or (snap_res.get("by_equation") if isinstance(snap_res.get("by_equation"), Mapping) else {})
    samples: Dict[str, List[Dict[str, Any]]] = {}
    latest: Dict[str, float] = {}
    for eq in sorted(by_eq):
        vals = by_eq.get(eq)
        seq: List[Dict[str, Any]] = []
        if isinstance(vals, (list, tuple)):
            clean_vals = [float(v) for v in vals if _finite(v) is not None and float(v) >= 0]
            if len(clean_vals) > MAX_SAMPLE_POINTS:
                clean_vals = clean_vals[-MAX_SAMPLE_POINTS:]
            seq = [{"i": i + 1, "v": v} for i, v in enumerate(clean_vals)]
        if seq:
            samples[str(eq)[:80]] = seq
            latest[str(eq)[:80]] = seq[-1]["v"]
    if not latest:
        for eq in sorted(final_map):
            f = _finite(final_map.get(eq))
            if f is not None and f >= 0:
                latest[str(eq)[:80]] = f
    available = bool(samples or latest)
    source = result.get("residual_source") or snap_res.get("source")
    if available and not samples and latest:
        # Final-only residual snapshot: keep only final values; no fake curve.
        pass
    return {
        "available": available,
        "source": "final_result" if result.get("residual_series") or result.get("residuals_final") else (
            "snapshot_final" if available else None),
        "updated_at": result.get("finished_at") if isinstance(result.get("finished_at"), str) else None,
        "latest": latest if available else {},
        "samples": samples if available else {},
        "scale": "log" if available else None,
        "note": "reconstructed_final_only: no live process samples; curves are final-record values only",
        "reason": None if available else "no_residual_data",
        "reconstruction": "final_only",
    }


def _forces_metrics_from_artifacts(result: Mapping[str, Any],
                                   snapshot: Optional[Mapping[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    snap_forces = snapshot.get("forces") if isinstance(snapshot, Mapping) and isinstance(snapshot.get("forces"), Mapping) else None
    snap_coeff = snapshot.get("coefficients") if isinstance(snapshot, Mapping) and isinstance(snapshot.get("coefficients"), Mapping) else None
    res_forces = result.get("forces") if isinstance(result.get("forces"), Mapping) else None
    net = None
    complete = False
    source = None
    if snap_forces:
        net = _jsonable(snap_forces.get("body_N")) if isinstance(snap_forces.get("body_N"), Mapping) else None
        complete = bool(snap_forces.get("forces_complete") is True or (result.get("forces") or {}).get("forces_complete") is True)
        source = "snapshot"
    elif res_forces:
        net = _jsonable(res_forces.get("net_total")) if isinstance(res_forces.get("net_total"), Mapping) else (
            _jsonable(res_forces.get("total")) if isinstance(res_forces.get("total"), Mapping) else None)
        if isinstance(res_forces.get("net_total"), list):
            net = {"vector": _jsonable(res_forces.get("net_total"))}
        complete = bool(res_forces.get("forces_complete") is True)
        source = "final_result"
    cl = _finite((snap_coeff or {}).get("CL")) if snap_coeff else None
    cd = _finite((snap_coeff or {}).get("CD")) if snap_coeff else None
    available = net is not None or cl is not None or cd is not None
    forces = {
        "available": available,
        "source": source if available else None,
        "updated_at": result.get("finished_at") if available and isinstance(result.get("finished_at"), str) else None,
        "net": net if available else None,
        "cl": cl if available else None,
        "cd": cd if available else None,
        "forces_complete": bool(complete) if available else False,
        "samples": [],
        "reason": None if available else "not_extracted",
        "reconstruction": "final_only",
    }
    snap_mom = snapshot.get("moments") if isinstance(snapshot, Mapping) and isinstance(snapshot.get("moments"), Mapping) else None
    res_mom = result.get("moments") if isinstance(result.get("moments"), Mapping) else None
    mnet = None
    msource = None
    mcomplete = False
    if snap_mom:
        mnet = _jsonable(snap_mom.get("body_Nm")) if isinstance(snap_mom.get("body_Nm"), Mapping) else None
        msource = "snapshot"
        mcomplete = bool(snap_mom.get("moments_complete") is True or (res_mom or {}).get("moments_complete") is True)
    elif res_mom:
        for key in ("net_total_moment", "net_moment", "moment"):
            if isinstance(res_mom.get(key), Mapping):
                mnet = _jsonable(res_mom.get(key))
                break
        msource = "final_result"
        mcomplete = bool(res_mom.get("moments_complete") is True)
    mavail = mnet is not None
    moments = {
        "available": mavail,
        "source": msource if mavail else None,
        "updated_at": result.get("finished_at") if mavail and isinstance(result.get("finished_at"), str) else None,
        "net": mnet if mavail else None,
        "moments_complete": bool(mcomplete) if mavail else False,
        "samples": [],
        "reason": None if mavail else "not_extracted",
        "reconstruction": "final_only",
    }
    return forces, moments


def _reconstruct_cleanup(result: Mapping[str, Any]) -> Dict[str, Any]:
    raw = result.get("cleanup") if isinstance(result.get("cleanup"), Mapping) else None
    if raw is None:
        return {"status": "pending", "cleanup_ok": None, "residue_count": 0,
                "checked_at": None, "note": None}
    ok = raw.get("cleanup_ok")
    residue = raw.get("residue_after") if isinstance(raw.get("residue_after"), list) else []
    rc = len(residue)
    if ok is True:
        status = "done"
        note = "cleanup completed"
    elif ok is False:
        status = "failed"
        note = f"cleanup not OK; residue entries need confirmation ({rc})"
    else:
        status = "pending"
        note = None
    checked = result.get("finished_at") if isinstance(result.get("finished_at"), str) else None
    return {
        "status": status,
        "cleanup_ok": bool(ok) if isinstance(ok, bool) else None,
        "residue_count": rc,
        "checked_at": checked,
        "note": sanitize_text(note, max_len=400) if note else None,
    }


def _reconstruct_stages(result: Mapping[str, Any], *, status: str, iterations_completed: Optional[int],
                        error_stage: Optional[str], timings: Mapping[str, Any]) -> List[Dict[str, Any]]:
    stages = _new_stages()
    executed = {str(x) for x in (result.get("operations_executed") or [])} if isinstance(result.get("operations_executed"), list) else set()
    not_executed = {str(x) for x in (result.get("operations_not_executed") or [])} if isinstance(result.get("operations_not_executed"), list) else set()
    err_stage = _map_stage_name(result.get("stage")) if result.get("stage") is not None else None
    err_code = str(result.get("error_code") or "").upper()

    def timing_sum(keys: Sequence[str]) -> Optional[float]:
        total = 0.0
        found = False
        for k in keys:
            f = _finite(timings.get(k))
            if f is not None and f >= 0:
                total += f
                found = True
        return _short_duration_s(total) if found else None

    def set_stage(sid: str, st: str, *, duration: Optional[float] = None,
                  note: Optional[str] = None, progress: Optional[Dict[str, Any]] = None) -> None:
        s = _stage_by_id(stages, sid)
        if not s:
            return
        s["status"] = st
        s["duration_s"] = duration
        s["progress"] = progress or _clean_progress(None)
        s["plain_note"] = note or ""
        s["message"] = note or None

    set_stage("plan", "done", note="reconstructed from final result; no live stage events")
    ap = (result.get("approval") if isinstance(result.get("approval"), Mapping) else None)
    if ap and isinstance(ap.get("approved_at"), str):
        set_stage("approval", "done", note="approval recorded")
    else:
        set_stage("approval", "unknown", note="approval timestamp not recorded in final artifacts")
    if "managed_session.launch" in executed:
        set_stage("launch", "done", duration=_short_duration_s(timings.get("launch_s")),
                  note="reconstructed from final operations/timings")
    elif err_stage == "launch":
        set_stage("launch", "failed", note="failed before launch completed")
    else:
        set_stage("launch", "not_run")
    mesh_ops = {"mesh.load_existing", "live_preflight.zones"}
    mesh_executed = mesh_ops & executed
    if err_stage == "mesh_preflight" or (err_code in ("UNSUPPORTED_FLUENT_API", "FAILED_UNSUPPORTED_FLUENT_API") and err_stage in (None, "mesh_preflight")):
        set_stage("mesh_preflight", "failed",
                  duration=_short_duration_s(timings.get("read_mesh_s")),
                  note=sanitize_text(result.get("error") or "failed during mesh preflight", max_len=300))
    elif mesh_ops <= executed:
        set_stage("mesh_preflight", "done", duration=_short_duration_s(timings.get("read_mesh_s")),
                  note="reconstructed from final operations/timings")
    elif mesh_executed:
        set_stage("mesh_preflight", "warning", duration=_short_duration_s(timings.get("read_mesh_s")),
                  note="only part of mesh preflight operations executed")
    else:
        set_stage("mesh_preflight", "not_run")
    setup_ops = set(STAGE_OPS_BY_ID["setup"])
    setup_executed = setup_ops & executed
    dur_setup = timing_sum([k for k in ((timings or {}).keys()) if str(k).startswith("setup.")])
    if err_stage == "setup":
        set_stage("setup", "failed", duration=dur_setup, note="failed during setup")
    elif setup_ops <= executed:
        set_stage("setup", "done", duration=dur_setup, note="reconstructed from final operations/timings")
    elif setup_executed:
        set_stage("setup", "warning", duration=dur_setup, note="only partial setup operations recorded")
    else:
        set_stage("setup", "not_run")
    if err_stage == "initialize":
        set_stage("initialize", "failed", duration=_short_duration_s(timings.get("initialize")), note="failed during initialization")
    elif "initialize" in executed:
        set_stage("initialize", "done", duration=_short_duration_s(timings.get("initialize")),
                  note="reconstructed from final operations/timings")
    else:
        set_stage("initialize", "not_run")
    if err_stage == "iterate":
        set_stage("iterate", "failed", duration=_short_duration_s(timings.get("iterate_with_budget")),
                  note="iteration interrupted; only final-record facts available")
    elif "iterate_with_budget" in executed:
        note = "final-record iteration facts only; no live stage samples"
        set_stage("iterate", "done", duration=_short_duration_s(timings.get("iterate_with_budget")), note=note)
    else:
        set_stage("iterate", "not_run")
    extract_ops = {"extract_forces", "extract_moments"}
    if err_stage == "extract":
        set_stage("extract", "failed", duration=timing_sum(["extract_forces", "extract_moments"]), note="failed during force/moment extraction")
    elif extract_ops <= executed:
        set_stage("extract", "done", duration=timing_sum(["extract_forces", "extract_moments"]),
                  note="reconstructed from final operations/timings")
    elif extract_ops & executed:
        set_stage("extract", "warning", duration=timing_sum(["extract_forces", "extract_moments"]), note="partial extraction recorded")
    else:
        set_stage("extract", "not_run")
    if err_stage == "save":
        set_stage("save", "failed", duration=_short_duration_s(timings.get("save_case_data_new_paths")), note="failed during saving")
    elif "save_case_data_new_paths" in executed:
        set_stage("save", "done", duration=_short_duration_s(timings.get("save_case_data_new_paths")),
                  note="reconstructed from final operations/timings; artifact availability is listed separately")
    else:
        set_stage("save", "not_run")
    cleanup_ok = None
    if isinstance(result.get("cleanup"), Mapping):
        cleanup_ok = result["cleanup"].get("cleanup_ok")
    if isinstance(cleanup_ok, bool):
        if cleanup_ok:
            set_stage("cleanup", "done", duration=_short_duration_s(timings.get("cleanup_and_residue_gate")),
                      note="cleanup recorded OK")
        else:
            set_stage("cleanup", "failed", duration=_short_duration_s(timings.get("cleanup_and_residue_gate")),
                      note="cleanup not OK; residue requires confirmation")
    else:
        set_stage("cleanup", "not_run")
    return stages


def _reconstruct_job(run_dir: Path, route_root: Path, data_root: Path, *,
                     now: Any = None, stale_override: Any = None) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """Read one run directory; return (summary, detail, rel_key) or None."""
    rel = _rel_under(run_dir, route_root)
    rel_key = f"runs/route_b/{rel}"
    job_id = _stable_reconstructed_id(rel_key)
    result_path = _find_single(run_dir, "_result.json")
    snapshot_path = _find_single(run_dir, "_snapshot.json")
    transcript_path = _find_single(run_dir, "_transcript.txt")
    if result_path is None and snapshot_path is None:
        return None
    result_raw, res_err = (None, "missing")
    if result_path is not None:
        result_raw, res_err = _read_json_with_error(result_path, 5 * 1024 * 1024)
    if not isinstance(result_raw, Mapping):
        result_raw = {}
    snapshot_raw, snap_err = (None, "missing")
    if snapshot_path is not None:
        snapshot_raw, snap_err = _read_json_with_error(snapshot_path, 5 * 1024 * 1024)
    if not isinstance(snapshot_raw, Mapping):
        snapshot_raw = {}
    snap_case = snapshot_raw.get("case") if isinstance(snapshot_raw.get("case"), Mapping) else {}
    snap_run = snapshot_raw.get("run") if isinstance(snapshot_raw.get("run"), Mapping) else {}
    snap_quality = snapshot_raw.get("quality") if isinstance(snapshot_raw.get("quality"), Mapping) else {}
    trial_id = str(result_raw.get("trial_id") or snap_case.get("case_id") or snap_case.get("name") or rel_key)
    study_id = trial_id
    read_error = None
    if not result_raw and not snapshot_raw:
        read_error = "result/snapshot artifacts unreadable or invalid JSON"

    ok = result_raw.get("ok")
    if isinstance(ok, bool):
        success = ok
    else:
        run_st = str(snap_run.get("status") or "").lower()
        success = run_st == "success"
    if not result_raw and snapshot_raw:
        run_st = str(snap_run.get("status") or "").lower()
        success = run_st == "success"
    verdict_level = str(result_raw.get("verification_level") or "")
    status_text = str(result_raw.get("status") or "")
    is_diagnostic = ("DIAGNOSTIC" in verdict_level.upper() or "DIAGNOSTIC" in status_text.upper()
                     or "SMOKE" in verdict_level.upper())
    convergence_claimed = bool(result_raw.get("convergence_claimed", False))
    warnings: List[Dict[str, Any]] = []
    for w in (snap_quality.get("caveats") or []) if isinstance(snap_quality.get("caveats"), list) else []:
        if isinstance(w, Mapping):
            warnings.append(_clean_warning(w, at=snap_run.get("finished_at")))
        else:
            warnings.append(_clean_warning(w, at=snap_run.get("finished_at")))
    for w in (result_raw.get("warnings") or []) if isinstance(result_raw.get("warnings"), list) else []:
        if isinstance(w, Mapping):
            warnings.append(_clean_warning(w, at=result_raw.get("finished_at")))
        else:
            warnings.append(_clean_warning(w, at=result_raw.get("finished_at")))
    for w in (snapshot_raw.get("warnings") or []) if isinstance(snapshot_raw.get("warnings"), list) else []:
        if isinstance(w, Mapping):
            warnings.append(_clean_warning(w, at=snap_run.get("finished_at")))
        else:
            warnings.append(_clean_warning(w, at=snap_run.get("finished_at")))
    # dedupe warnings
    seen_w = set()
    uniq_w: List[Dict[str, Any]] = []
    for w in warnings:
        key = (w.get("code"), w.get("severity"), w.get("message"))
        if key not in seen_w:
            seen_w.add(key)
            uniq_w.append(w)
    warnings = uniq_w[:100]

    if success:
        if is_diagnostic:
            status = "completed_with_warnings"
            grade = "diagnostic_only"
        elif convergence_claimed and not warnings:
            status = "completed"
            grade = "converged_unvalidated"
        elif convergence_claimed:
            status = "completed_with_warnings"
            grade = "warning"
        else:
            status = "completed_with_warnings"
            grade = "unconverged"
    else:
        status = "failed"
        grade = "none"

    iterations_completed = _opt_int(result_raw.get("iterations_completed"))
    if iterations_completed is None:
        iterations_completed = _opt_int(snapshot_raw.get("iterations"))
    iterations_budget = _opt_int(result_raw.get("iterations_effective"))
    budget = result_raw.get("budget") if isinstance(result_raw.get("budget"), Mapping) else {}
    if iterations_budget is None:
        iterations_budget = _opt_int(budget.get("effective"))

    started_at = result_raw.get("started_at") or snap_run.get("started_at")
    finished_at = result_raw.get("finished_at") or snap_run.get("finished_at")
    started_at = started_at if isinstance(started_at, str) else None
    finished_at = finished_at if isinstance(finished_at, str) else None
    wall = _finite(result_raw.get("wall_time_s"))
    if wall is None:
        wall = _duration_between(started_at, finished_at)
    elapsed_s = _short_duration_s(wall)

    error_obj: Optional[Dict[str, Any]] = None
    if not success:
        error_obj = {
            "code": sanitize_text(result_raw.get("error_code") or "FAILED", max_len=120),
            "status": sanitize_text(result_raw.get("status") or "", max_len=160) or None,
            "stage": _map_stage_name(result_raw.get("stage")),
            "technical_stage": sanitize_text(result_raw.get("stage"), max_len=160) if result_raw.get("stage") else None,
            "summary_key": _summary_key_for(result_raw.get("error_code") or result_raw.get("status") or "", _map_stage_name(result_raw.get("stage"))),
            "what_happened": sanitize_text(result_raw.get("error") or "run failed", max_len=600),
            "raw_message_sanitized": sanitize_text(result_raw.get("error") or "", max_len=600),
            "what_did_not_happen": _what_did_not_happen(result_raw),
            "retryable_in_place": False,
            "next_action_keys": ["copy_error", "ask_assistant", "reauthorize_new_job", "check_evidence"],
            "occurred_at": finished_at or started_at,
        }
        error_obj = _clean_error(error_obj)
        failed_stage = error_obj.get("stage")
        if failed_stage:
            error_obj["what_did_not_happen"] = [
                s for s in error_obj.get("what_did_not_happen", []) if s != failed_stage
            ]

    cleanup = _reconstruct_cleanup(result_raw)
    mesh = _mesh_from_result(result_raw, snapshot_raw)
    timings = result_raw.get("timings_s") if isinstance(result_raw.get("timings_s"), Mapping) else {}
    stages = _reconstruct_stages(result_raw, status=status, iterations_completed=iterations_completed,
                                 error_stage=result_raw.get("stage"), timings=timings)
    residual_metric = _residual_metrics_from_artifacts(result_raw, snapshot_raw)
    forces_metric, moments_metric = _forces_metrics_from_artifacts(result_raw, snapshot_raw)
    # Artifacts (whitelist, no paths).
    artifacts: List[Dict[str, Any]] = []
    if snapshot_path is not None:
        b = snapshot_path.stat().st_size
        artifacts.append({"id": "snapshot", "label": "snapshot.json", "kind": "snapshot", "status": "ready",
                          "bytes": b, "sha256": sha256_file_bounded(snapshot_path), "verified": True})
    if result_path is not None:
        b = result_path.stat().st_size
        artifacts.append({"id": "result", "label": "result.json", "kind": "result", "status": "ready",
                          "bytes": b, "sha256": sha256_file_bounded(result_path), "verified": True})
    if transcript_path is not None:
        b = transcript_path.stat().st_size
        artifacts.append({"id": "transcript", "label": "transcript.txt", "kind": "transcript", "status": "ready",
                          "bytes": b, "sha256": sha256_file_bounded(transcript_path), "verified": True})
    result_files = result_raw.get("result_files") if isinstance(result_raw.get("result_files"), list) else []
    for rf in result_files:
        if not isinstance(rf, Mapping):
            continue
        role = str(rf.get("role") or "other")
        kind_a = role if role in ARTIFACT_KINDS else "other"
        src_path = rf.get("path")
        exists = False
        bytes_v = _opt_int(rf.get("bytes"))
        sha = rf.get("sha256") if isinstance(rf.get("sha256"), str) else None
        if isinstance(src_path, str) and src_path:
            p = Path(src_path)
            if _safe_under(p, run_dir) and p.is_file() and not p.is_symlink():
                exists = True
                if bytes_v is None:
                    bytes_v = p.stat().st_size
                if isinstance(rf.get("exists"), bool) and rf.get("exists") is False:
                    exists = False
        art_status = "ready" if exists else "failed"
        artifacts.append({
            "id": sanitize_text(f"{role}_{rf.get('name') or role}", max_len=80),
            "label": sanitize_text(str(rf.get("name") or role), max_len=120),
            "kind": kind_a, "status": art_status,
            "bytes": bytes_v if exists else None,
            "sha256": sha if exists else None,
            "verified": bool(exists and (sha or role != "derived")),
        })
    # Warn when expected saved case/data are absent for a successful run.
    if success and not any(a["kind"] == "case" and a["status"] == "ready" for a in artifacts):
        pass  # artifact list remains honest; no fake result files

    log_tail = tail_log_file(transcript_path) if transcript_path is not None else {
        "available": False, "lines": [], "captured_at": None, "truncated": False,
        "total_returned": 0,
    }
    if log_tail.get("available"):
        log_tail["note"] = "final transcript tail only; sanitized, bounded to 40 lines"

    limitations: List[str] = []
    for w in warnings:
        msg = w.get("message")
        if msg and msg not in limitations:
            limitations.append(msg)
    for nc in result_raw.get("not_claimed") or []:
        if isinstance(nc, str):
            msg = "not claimed: " + sanitize_text(nc, max_len=200)
            if msg not in limitations:
                limitations.append(msg)
    if not limitations:
        limitations.append("reconstructed from final artifacts only; no live progress events were recorded")
    else:
        limitations.insert(0, "reconstructed from final artifacts only; no live progress events were recorded")

    plan = {
        "goal": ("B1 diagnostic smoke (reconstructed final-only)" if is_diagnostic
                 else "B1 run (reconstructed final-only)"),
        "mesh": {"label": mesh.get("label"), "cells": mesh.get("cells"), "sha256": mesh.get("sha256")},
        "cases": {"count": 1, "vary": [], "serial": True},
        "budget": {
            "iterations_per_case": iterations_budget,
            "wall_clock_limit_s": _finite(budget.get("wall_clock_timeout_s") or budget.get("hard_wall_clock_s")),
            "processor_count": _opt_int(budget.get("processor_count")),
            "stop_on_convergence": bool(budget.get("stop_on_convergence", False)),
            "iterations_requested": _opt_int(budget.get("requested")),
        },
        "approved": {"approved_at": None, "by": None, "label": None, "approval_ref": None},
        "limitations": limitations[:50],
        "reconstructed": True,
    }
    outcome = {
        "grade": grade,
        "convergence_claimed": convergence_claimed,
        "verification_level": sanitize_text(verdict_level, max_len=200) if verdict_level else None,
    }
    meta: Dict[str, Any] = {
        "schema_version": JOB_META_SCHEMA_VERSION,
        "job_id": job_id, "study_id": study_id,
        "study_title": sanitize_text(trial_id, max_len=300),
        "goal_summary": sanitize_text(plan["goal"], max_len=400),
        "route": "B", "case_id": sanitize_text(str(snap_case.get("case_id") or trial_id), max_len=160),
        "case_label": sanitize_text(trial_id, max_len=240),
        "case_index": 1, "case_total": 1,
        "mesh": mesh, "owner_label": None,
        "solver": infer_job_solver({"solver": result_raw.get("solver") or snapshot_raw.get("solver"),
                                    "study_id": study_id,
                                    "case_id": str(snap_case.get("case_id") or trial_id),
                                    "case_label": trial_id}),
        "created_at": started_at or (datetime.fromtimestamp(run_dir.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")),
        "approval": {"required": False, "approved_at": None, "approved_by": None, "approval_ref": None},
        "budget_summary": plan["budget"],
        "heartbeat_interval_s": None, "stale_after_s": DEFAULT_STALE_AFTER_S,
        "on_case_failure": "stop_study", "report_requested": False,
        "status": status, "verification_level": outcome["verification_level"],
        "convergence_claimed": convergence_claimed,
        "initial_status": status, "started_at": started_at,
        "limitations": limitations,
    }
    ev_result: Dict[str, Any] = {
        "events": [], "warnings": [], "partial_log": False, "bad_lines": 0,
        "truncated": False,
        "cleanup_override": cleanup,
        "metrics_override": {"residuals": residual_metric, "forces": forces_metric, "moments": moments_metric},
        "artifacts_override": artifacts,
        "warnings_override": warnings,
        "error_override": error_obj,
        "outcome_override": outcome,
        "plan_override": plan,
        "stages_override": stages,
        "log_tail_override": log_tail,
        "progress_override": {"kind": "none", "current": None, "target": None, "unit": None,
                              "percent": None, "message": None},
        "revision_override": 1,
        "iterations_override": iterations_completed,
    }
    detail = project_job_detail(meta, ev_result, now=now, stale_override=stale_override,
                                reconstructed=True, source_kind="reconstructed_final_only")
    # Preserve reconstructed timing facts explicitly.
    detail["finished_at"] = finished_at if status in TERMINAL_STATUSES else None
    detail["started_at"] = started_at
    detail["elapsed_s"] = elapsed_s
    detail["wall_time_s"] = elapsed_s
    detail["iterations_completed"] = iterations_completed
    detail["iterations_budget"] = iterations_budget
    detail["reconstructed_from"] = "final_result_and_snapshot"
    detail["read_error"] = read_error
    detail["source"] = "reconstructed_final_only"
    detail["timeline_confidence"] = "reconstructed_final_only"
    detail["reconstructed"] = True
    # Ensure summary stage is the first failed stage, or the last completed stage.
    stage_sel = None
    for s in stages:
        if s["status"] == "failed":
            stage_sel = s
            break
    if stage_sel is None:
        for s in reversed(stages):
            if s["status"] in ("done", "warning", "failed", "skipped"):
                stage_sel = s
                break
    if stage_sel:
        detail["stage"] = {"id": stage_sel["id"], "index": stage_sel["index"],
                           "total": len(stages), "status": stage_sel["status"],
                           "label_key": f"stage.{stage_sel['id']}"}
    detail["study_progress"] = {
        "cases_total": 1,
        "cases_completed": 1 if status in ("completed", "completed_with_warnings") else 0,
        "cases_running": 0, "cases_pending": 0,
        "cases_failed": 1 if status == "failed" else 0, "cases_cancelled": 0,
        "active_job_id": None,
    }
    detail["progress"] = {"kind": "none", "current": None, "target": None, "unit": None,
                          "percent": None, "message": None,
                          "case_progress": {
                              "completed": 1 if status in ("completed", "completed_with_warnings") else 0,
                              "running": 0, "pending": 0,
                              "failed": 1 if status == "failed" else 0,
                              "cancelled": 0, "total": 1}}
    detail["read_error"] = read_error
    # If everything unreadable, override with read_error summary markers.
    if read_error and not result_raw and not snapshot_raw:
        detail["status"] = "unknown"; detail["display_state"] = "unknown"
    summary = job_summary_from_detail(detail)
    detail["_rel_key"] = rel_key  # internal only for dedupe; stripped by API layer
    return summary, detail, rel_key


def _what_did_not_happen(result: Mapping[str, Any]) -> List[str]:
    ops = result.get("operations_not_executed") if isinstance(result.get("operations_not_executed"), list) else []
    stages: List[str] = []
    for op in ops:
        sid = None
        for s_id, s_ops in STAGES_ROUTE_B:
            if op in s_ops:
                sid = s_id
                break
        if sid is None:
            continue
        if sid not in stages:
            stages.append(sid)
    return [s for s in [x[0] for x in STAGES_ROUTE_B] if s in stages and s not in ("plan", "approval")]


def _artifact_sha256_set(detail: Any) -> set[str]:
    """Real 64-hex artifact SHA-256 values present in a projected job detail."""
    d = detail if isinstance(detail, Mapping) else {}
    arts = d.get("artifacts") if isinstance(d.get("artifacts"), list) else []
    out: set[str] = set()
    for art in arts:
        if not isinstance(art, Mapping):
            continue
        sha = art.get("sha256")
        if isinstance(sha, str):
            s = sha.strip()
            if len(s) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in s):
                out.add(s.lower())
    return out


class JobStore:
    """Read-only projection of job_progress store + reconstructed route_b runs."""

    def __init__(self, store_dir: Optional[str | os.PathLike[str]] = None,
                 data_root: Optional[str | os.PathLike[str]] = None,
                 stale_after_s: Any = None, *, reconstruct: bool = True):
        self.data_root = Path(data_root).resolve() if data_root is not None else centralized_data_root(Path(__file__).resolve().parent.parent)
        self.store_dir = Path(store_dir).resolve() if store_dir is not None else resolve_store_dir(self.data_root)
        if stale_after_s is None:
            env_val = os.environ.get("CFDAUTOPIPE_JOB_STALE_AFTER_S")
            if env_val:
                try:
                    stale_after_s = float(env_val)
                except ValueError:
                    stale_after_s = None
        self.stale_after_s = _finite(stale_after_s)
        if self.stale_after_s is not None and self.stale_after_s <= 0:
            self.stale_after_s = None
        self.reconstruct_enabled = bool(reconstruct)
        self._last_list_warnings: List[str] = []

    def _live_jobs(self, now: Any = None) -> Tuple[List[Tuple[Dict[str, Any], Dict[str, Any]]], set[str], List[str]]:
        pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        warnings: List[str] = []
        internal_refs: set[str] = set()
        root = self.store_dir
        try:
            if not root.is_dir() or root.is_symlink():
                return pairs, internal_refs, warnings
            root_res = root.resolve()
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            return pairs, internal_refs, [f"cannot read job store: {type(exc).__name__}"]
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith(".") or entry.is_symlink():
                continue
            if not _safe_under(entry, root_res):
                continue
            # job_id regex is also the allowlist for directory names.
            if not validate_job_id(entry.name):
                continue
            job_id = entry.name
            meta, meta_err = _read_json_with_error(entry / "job_meta.json", MAX_META_BYTES)
            if not isinstance(meta, Mapping) or meta_err:
                warnings.append(f"{job_id}: metadata unreadable ({meta_err or 'not an object'})")
                summary = _empty_error_summary(job_id, f"metadata unreadable: {meta_err or 'invalid'}")
                detail = dict(summary)
                detail.update({"plan": None, "stages": [], "metrics": {}, "log_tail": {"available": False, "lines": [], "captured_at": None, "truncated": False, "total_returned": 0}, "warnings": [], "artifacts": [], "case_refs": [], "source": "store_error"})
                pairs.append((summary, detail))
                continue
            meta_job_id = meta.get("job_id")
            if meta_job_id is not None and str(meta_job_id) != job_id:
                warnings.append(f"{job_id}: metadata job_id mismatch")
                summary = _empty_error_summary(job_id, "metadata job_id mismatch")
                detail = dict(summary)
                detail.update({"plan": None, "stages": [], "metrics": {}, "log_tail": {"available": False, "lines": [], "captured_at": None, "truncated": False, "total_returned": 0}, "warnings": [], "artifacts": [], "case_refs": [], "source": "store_error"})
                pairs.append((summary, detail))
                continue
            # Internal allowlisted output reference (never returned); used only
            # later for optional log tail when the runner integration lands.
            ref = meta.get("trial_output_ref")
            if isinstance(ref, Mapping):
                for k in ("run_relpath", "relpath", "dir"):
                    if isinstance(ref.get(k), str):
                        internal_refs.add(ref[k].replace("\\", "/").strip("/"))
            elif isinstance(ref, str):
                internal_refs.add(ref.replace("\\", "/").strip("/"))
            events_res = read_progress_events(entry / "progress.jsonl", job_id=job_id)
            for w in events_res.get("warnings") or []:
                warnings.append(f"{job_id}: {w}")
            # Optional log tail from internal allowlisted run ref.
            log_tail = None
            try:
                if isinstance(ref, str) or isinstance(ref, Mapping):
                    rel = ref if isinstance(ref, str) else (ref.get("run_relpath") or ref.get("relpath"))
                    if isinstance(rel, str) and rel.strip():
                        run_dir = (self.data_root / rel).resolve()
                        if _safe_under(run_dir, self.data_root) and run_dir.is_dir() and not run_dir.is_symlink():
                            tp = _find_single(run_dir, "_transcript.txt") or _find_single(run_dir, ".log")
                            if tp is not None:
                                log_tail = tail_log_file(tp)
                                log_tail["note"] = "final transcript tail only; sanitized, bounded to 40 lines"
            except Exception:
                log_tail = None
            if log_tail is not None:
                events_res["log_tail_override"] = log_tail
            meta_norm = _normalize_job_meta(meta, job_id=job_id,
                                            created_at=meta.get("created_at") if isinstance(meta.get("created_at"), str) else _iso_now(),
                                            clock=None)
            # Preserve reconstruction/internal fields not needed in output? no.
            detail = project_job_detail(meta_norm, events_res, now=now,
                                        stale_override=self.stale_after_s, reconstructed=False)
            summary = job_summary_from_detail(detail)
            pairs.append((summary, detail))
        return pairs, internal_refs, warnings

    def _reconstructed_jobs(self, now: Any = None, skip_refs: Optional[set[str]] = None,
                            warnings: Optional[List[str]] = None) -> List[Tuple[Dict[str, Any], Dict[str, Any], str]]:
        out: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
        if not self.reconstruct_enabled:
            return out
        route_root = self.data_root / "runs" / "route_b"
        try:
            if not route_root.is_dir() or not _safe_under(route_root, self.data_root):
                return out
        except OSError:
            return out
        skip = skip_refs or set()
        for run_dir in _allowed_run_dirs(route_root):
            try:
                rel = _rel_under(run_dir, route_root)
                rel_key = f"runs/route_b/{rel}"
                if rel_key in skip:
                    continue
                got = _reconstruct_job(run_dir, route_root, self.data_root, now=now, stale_override=self.stale_after_s)
                if got is None:
                    continue
                summary, detail, rk = got
                detail.pop("_rel_key", None)
                out.append((summary, detail, rk))
            except Exception as exc:  # noqa: BLE001
                if warnings is not None:
                    warnings.append(f"reconstruction skipped one run: {type(exc).__name__}")
        return out

    def _all_jobs(self, now: Any = None) -> Tuple[List[Tuple[Dict[str, Any], Dict[str, Any]]], List[str], Dict[str, Any]]:
        live_pairs, refs, live_warnings = self._live_jobs(now)
        recon_warnings: List[str] = []
        recon = self._reconstructed_jobs(now, skip_refs=refs, warnings=recon_warnings)
        # Read-only fallback dedup for older live jobs whose metadata predates
        # ``trial_output_ref``: hide a reconstructed final-only entry only when
        # its real artifact SHA-256 set intersects a live job's real artifact
        # SHA-256 set.  Never key on study/title/case labels (multi-case safe),
        # and never rewrite metadata/events to perform the dedup.
        live_artifact_shas: set[str] = set()
        for _summary, live_detail in live_pairs:
            if isinstance(live_detail, Mapping) and live_detail.get("reconstructed") is not True:
                live_artifact_shas.update(_artifact_sha256_set(live_detail))
        if live_artifact_shas and recon:
            kept: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
            for item in recon:
                _rsummary, rdetail, _rk = item
                if isinstance(rdetail, Mapping) and rdetail.get("reconstructed") is True \
                        and (_artifact_sha256_set(rdetail) & live_artifact_shas):
                    continue
                kept.append(item)
            recon = kept
        pairs = live_pairs + [(s, d) for s, d, _rk in recon]
        store_present = False
        try:
            store_present = self.store_dir.is_dir() and not self.store_dir.is_symlink()
        except OSError:
            store_present = False
        recon_available = False
        try:
            rr = self.data_root / "runs" / "route_b"
            recon_available = rr.is_dir() and any(_allowed_run_dirs(rr))
        except OSError:
            recon_available = False
        if store_present and recon:
            mode = "live_and_reconstructed"
        elif store_present:
            mode = "live_progress"
        elif recon:
            mode = "reconstructed_final_only"
        elif recon_available:
            mode = "live_progress"
        else:
            mode = "not_reported"
        reporting = {
            "enabled": bool(store_present or bool(recon) or bool(live_pairs)),
            "mode": mode,
            "live_progress_enabled": bool(store_present),
            "reconstruction_enabled": True,
            "store_present": bool(store_present),
            "reconstructed_count": len(recon),
            "routes": ["B"],
            "notice": ("live progress store + reconstructed final-only archives"
                       if mode == "live_and_reconstructed" else
                       "live progress events are not available; showing final artifacts reconstructed only"
                       if mode == "reconstructed_final_only" else
                       "job progress store is configured" if store_present else
                       "progress reporting is not available and no final runs were found"),
        }
        return pairs, live_warnings + recon_warnings, reporting

    @staticmethod
    def _sort_key(pair: Tuple[Dict[str, Any], Dict[str, Any]], order_type: str) -> Tuple[Any, ...]:
        s = pair[0]
        active = s.get("status") in ACTIVE_STATUSES
        ts = s.get("updated_at") or s.get("finished_at") or s.get("started_at") or ""
        # Sort desc by timestamp: convert to negative epoch; invalid -> old.
        dt = _as_aware_dt(ts)
        epoch = dt.timestamp() if dt is not None else 0.0
        s_ts = _as_aware_dt(s.get("started_at"))
        epoch_start = s_ts.timestamp() if s_ts is not None else 0.0
        if order_type == "started":
            primary = -epoch_start
        elif order_type == "status":
            status_order = {"running": 0, "pending_approval": 1, "queued": 2,
                            "completed_with_warnings": 3, "completed": 4, "failed": 5, "cancelled": 6}
            primary = status_order.get(str(s.get("status")), 99)
        else:
            primary = -epoch
        return (0 if active else 1, primary, str(s.get("job_id") or ""))

    def list_jobs(self, *, status: str = "active", route: Optional[str] = None,
                  limit: Any = 20, cursor: Optional[str] = None,
                  order: Optional[str] = None, now: Any = None) -> Dict[str, Any]:
        pairs, warnings, reporting = self._all_jobs(now)
        raw_filters = {"status": status, "route": route, "limit": limit, "cursor": cursor}
        mode = "all" if str(status) == "all" else "active"
        route_f = str(route).upper() if route is not None else None
        if route_f not in ("A", "B"):
            route_f = None
        try:
            lim = int(limit) if limit is not None and not isinstance(limit, bool) else 20
        except (TypeError, ValueError):
            lim = 20
        if lim <= 0:
            lim = 20
        lim = min(50, max(1, lim))
        order_type = order if order in ("updated", "started", "status") else "updated"
        filtered = [(s, d) for (s, d) in pairs
                    if (route_f is None or s.get("route") == route_f)]
        active_pairs = [p for p in filtered if p[0].get("status") in ACTIVE_STATUSES]
        terminal_pairs = [p for p in filtered if p[0].get("status") not in ACTIVE_STATUSES]
        active_pairs.sort(key=lambda p: self._sort_key(p, order_type))
        terminal_pairs.sort(key=lambda p: self._sort_key(p, order_type))
        if mode == "active":
            terminal_recent = terminal_pairs[:5]
            pool = active_pairs + terminal_recent
        else:
            # all: active first (prioritized), then all terminal
            terminal_recent = terminal_pairs
            pool = active_pairs + terminal_recent
        offset = 0
        cursor_invalid = False
        if cursor:
            try:
                pad = "=" * (-len(cursor) % 4)
                decoded = json.loads(base64.urlsafe_b64decode(cursor + pad).decode("utf-8"))
                off = decoded.get("o") if isinstance(decoded, dict) else None
                if isinstance(off, int) and off >= 0:
                    offset = off
                else:
                    cursor_invalid = True
            except Exception:
                cursor_invalid = True
        if offset > len(pool):
            offset = len(pool)
        page = pool[offset: offset + lim]
        next_cursor = None
        if offset + lim < len(pool):
            raw_cursor = json.dumps({"o": offset + lim}, separators=(",", ":")).encode("utf-8")
            next_cursor = base64.urlsafe_b64encode(raw_cursor).decode("ascii").rstrip("=")
        # Aggregate studies over all matched jobs (active + recent terminal for active mode).
        study_pool = pool if mode == "active" else filtered
        studies_map: Dict[str, Dict[str, Any]] = {}
        for s, _d in study_pool:
            sid = str(s.get("study_id") or s.get("job_id"))
            st = studies_map.get(sid)
            if st is None:
                st = {
                    "study_id": sid, "study_title": s.get("study_title"), "route": s.get("route"),
                    "goal_summary": s.get("goal_summary"),
                    "status": s.get("status"), "display_state": s.get("display_state"),
                    "jobs_total": 0, "jobs_active": 0, "jobs_completed": 0,
                    "jobs_completed_with_warnings": 0, "jobs_failed": 0, "jobs_cancelled": 0,
                    "jobs_pending": 0, "jobs_running": 0,
                    "cases_total": 0, "cases_completed": 0, "cases_running": 0,
                    "cases_pending": 0, "cases_failed": 0, "cases_cancelled": 0,
                    "active_job_id": None, "latest_job_id": None,
                    "started_at": s.get("started_at"), "finished_at": s.get("finished_at"),
                    "updated_at": s.get("updated_at"),
                    "outcome": s.get("outcome"), "timeline_confidence": s.get("timeline_confidence"),
                    "reconstructed": bool(s.get("reconstructed")),
                }
                studies_map[sid] = st
            st["jobs_total"] += 1
            stts = s.get("status")
            if stts == "completed":
                st["jobs_completed"] += 1
            elif stts == "completed_with_warnings":
                st["jobs_completed_with_warnings"] += 1
            elif stts == "failed":
                st["jobs_failed"] += 1
            elif stts == "cancelled":
                st["jobs_cancelled"] += 1
            elif stts == "running":
                st["jobs_running"] += 1
                st["active_job_id"] = s.get("job_id")
            elif stts == "pending_approval":
                st["jobs_pending"] += 1
            elif stts == "queued":
                pass
            if stts in ACTIVE_STATUSES:
                st["jobs_active"] += 1
            cp = (s.get("progress") or {}).get("case_progress") if isinstance(s.get("progress"), Mapping) else {}
            for k in ("completed", "running", "pending", "failed", "cancelled"):
                st["cases_" + k] += _opt_int(cp.get(k)) or 0
            st["cases_total"] = max(st["cases_total"], _opt_int(cp.get("total")) or 0)
            if st["latest_job_id"] is None:
                st["latest_job_id"] = s.get("job_id")
            # study aggregate status
            vals = [st["jobs_running"] > 0, st["jobs_failed"] > 0, st["jobs_completed_with_warnings"] > 0,
                    st["jobs_completed"] > 0, st["jobs_pending"] > 0, st["jobs_active"] > 0]
        studies: List[Dict[str, Any]] = []
        for st in studies_map.values():
            if st["jobs_running"] > 0:
                st["status"], st["display_state"] = "running", "running"
            elif st["jobs_pending"] > 0:
                st["status"], st["display_state"] = "pending_approval", "pending_approval"
            elif st["jobs_active"] > 0:
                st["status"], st["display_state"] = "queued", "queued"
            elif st["jobs_failed"] > 0:
                st["status"], st["display_state"] = "failed", "failed"
            elif st["jobs_completed_with_warnings"] > 0:
                st["status"], st["display_state"] = "completed_with_warnings", "completed_with_warnings"
            elif st["jobs_completed"] > 0:
                st["status"], st["display_state"] = "completed", "completed"
            elif st["jobs_cancelled"] > 0:
                st["status"], st["display_state"] = "cancelled", "cancelled"
            st["study_progress"] = {
                "cases_total": st["cases_total"], "cases_completed": st["cases_completed"],
                "cases_running": st["cases_running"], "cases_pending": st["cases_pending"],
                "cases_failed": st["cases_failed"], "cases_cancelled": st["cases_cancelled"],
                "active_job_id": st["active_job_id"],
            }
            studies.append(st)
        studies.sort(key=lambda x: (0 if x.get("status") in ACTIVE_STATUSES else 1,
                                    x.get("study_id") or ""))
        server_s, _ = _dual_now(now)
        applied_filters = {
            "status": mode, "route": route_f, "limit": lim,
            "cursor": cursor if cursor else None,
            "order": order_type,
        }
        if cursor_invalid:
            warnings = list(warnings) + ["invalid cursor ignored"]
        result_warnings = list(warnings)
        if str(status) not in ("all", "active"):
            result_warnings.append("unknown status filter; applied active")
        if raw_filters.get("route") is not None and route_f is None:
            result_warnings.append("unknown route filter ignored")
        return _jsonable({
            "ok": True,
            "schema_version": JOBS_SCHEMA_VERSION,
            "server_time": server_s.isoformat(timespec="seconds"),
            "reporting": reporting,
            "applied_filters": applied_filters,
            "active_count": len(active_pairs),
            "studies": studies,
            "jobs": [s for s, _d in page],
            "next_cursor": next_cursor,
            "warnings": result_warnings,
        })

    def get_job(self, job_id: Any, *, now: Any = None) -> Dict[str, Any]:
        """Return ``{"ok": True, ..., "job": detail, "study": summary}`` or 404 marker."""
        if not validate_job_id(job_id):
            return {"ok": False, "not_found": True, "message": "not found"}
        pairs, _warnings, _reporting = self._all_jobs(now)
        for summary, detail in pairs:
            if detail.get("job_id") == job_id:
                return _jsonable({
                    "ok": True,
                    "schema_version": JOBS_SCHEMA_VERSION,
                    "server_time": _dual_now(now)[0].isoformat(timespec="seconds"),
                    "job": detail,
                    "study": next((s for s in self._studies_for([(summary, detail)], now)["studies"]
                                   if s["study_id"] == summary.get("study_id")), None),
                })
        return {"ok": False, "not_found": True, "message": "not found"}

    def _studies_for(self, pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]], now: Any = None) -> Dict[str, Any]:
        # Reuse list_jobs aggregation through a minimal in-memory helper.
        studies_map: Dict[str, Dict[str, Any]] = {}
        for s, _d in pairs:
            sid = str(s.get("study_id") or s.get("job_id"))
            st = studies_map.setdefault(sid, {
                "study_id": sid, "study_title": s.get("study_title"), "route": s.get("route"),
                "goal_summary": s.get("goal_summary"), "status": s.get("status"),
                "display_state": s.get("display_state"), "jobs_total": 0,
                "jobs_active": 0, "jobs_completed": 0, "jobs_completed_with_warnings": 0,
                "jobs_failed": 0, "jobs_cancelled": 0, "jobs_pending": 0, "jobs_running": 0,
                "cases_total": 0, "cases_completed": 0, "cases_running": 0,
                "cases_pending": 0, "cases_failed": 0, "cases_cancelled": 0,
                "active_job_id": None, "latest_job_id": s.get("job_id"),
                "started_at": s.get("started_at"), "finished_at": s.get("finished_at"),
                "updated_at": s.get("updated_at"), "outcome": s.get("outcome"),
                "timeline_confidence": s.get("timeline_confidence"),
                "reconstructed": bool(s.get("reconstructed")),
            })
            st["jobs_total"] += 1
            if s.get("status") in ACTIVE_STATUSES:
                st["jobs_active"] += 1
            cp = (s.get("progress") or {}).get("case_progress") if isinstance(s.get("progress"), Mapping) else {}
            for k in ("completed", "running", "pending", "failed", "cancelled"):
                st["cases_" + k] += _opt_int(cp.get(k)) or 0
            st["cases_total"] = max(st["cases_total"], _opt_int(cp.get("total")) or 0)
            st["study_progress"] = {
                "cases_total": st["cases_total"], "cases_completed": st["cases_completed"],
                "cases_running": st["cases_running"], "cases_pending": st["cases_pending"],
                "cases_failed": st["cases_failed"], "cases_cancelled": st["cases_cancelled"],
                "active_job_id": st["active_job_id"],
            }
        return {"studies": list(studies_map.values())}


def list_jobs(*, store_dir: Optional[str | os.PathLike[str]] = None,
              data_root: Optional[str | os.PathLike[str]] = None,
              status: str = "active", route: Optional[str] = None,
              limit: Any = 20, cursor: Optional[str] = None,
              order: Optional[str] = None, now: Any = None,
              stale_after_s: Any = None) -> Dict[str, Any]:
    return JobStore(store_dir=store_dir, data_root=data_root,
                    stale_after_s=stale_after_s).list_jobs(
        status=status, route=route, limit=limit, cursor=cursor, order=order, now=now)


def get_job(job_id: Any, *, store_dir: Optional[str | os.PathLike[str]] = None,
            data_root: Optional[str | os.PathLike[str]] = None,
            now: Any = None, stale_after_s: Any = None) -> Dict[str, Any]:
    return JobStore(store_dir=store_dir, data_root=data_root,
                    stale_after_s=stale_after_s).get_job(job_id, now=now)


__all__ = [
    "JOBS_SCHEMA_VERSION", "JOB_META_SCHEMA_VERSION", "PROGRESS_EVENT_VERSION",
    "DEFAULT_STALE_AFTER_S", "JOB_ID_RE", "JOB_STATUSES", "TERMINAL_STATUSES",
    "ACTIVE_STATUSES", "STAGE_STATUSES", "OUTCOME_GRADES", "STAGES_ROUTE_B",
    "JobProgressError", "ProgressStoreError", "ProgressWriter", "JobStore",
    "validate_job_id", "new_job_id", "resolve_store_dir", "default_stale_after_s",
    "atomic_write_json", "sanitize_text", "sanitize_log_lines", "tail_log_file",
    "read_progress_events", "project_job_detail", "job_summary_from_detail",
    "list_jobs", "get_job", "infer_job_solver", "build_job_title_parts", "job_display_title",
]
