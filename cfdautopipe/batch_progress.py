"""Read-only projection of batch run progress (no solver, no writes, no paths).

The batch layer (``cfdautopipe.batch_run``) already persists two artifacts:

* an immutable ``<name>.json`` batch record (kind ``cfdautopipe.batch_record``);
* a mutable ``<name>.state.json`` runtime state (kind ``cfdautopipe.batch_state``)
  written atomically after every case.

This module only *reads* those existing files and projects a small, safe summary
for MCP / the workbench API / the read-only UI:

    batch_id, status, total/completed/failed/skipped/pending_approval counts,
    progress percentage, current item (case index/id/name/status), last update
    timestamps, optional per-case status rows (max 200), plus an ``approval``
    boolean.  Local absolute paths, error messages, approval identities,
    record/state file paths and arbitrary text are NEVER included.

Discovery roots (read-only):

* default: ``<centralized data root>/batches`` (recursive, bounded depth);
* override: ``CFDAUTOPIPE_BATCH_STORE_DIRS`` (``os.pathsep``-separated list).

Missing roots/files yield an empty list.  Corrupt or unreadable state files are
skipped from the list with a generic warning counter, or - when a valid record
for the same batch exists - shown as ``status="unavailable"`` / ``degraded=true``
without leaking the underlying exception text.  Reading never triggers a run or
an approval and never modifies any file.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

SCHEMA_VERSION = "cfdautopipe.batch_progress.v1"
BATCH_RECORD_KIND = "cfdautopipe.batch_record"
BATCH_STATE_KIND = "cfdautopipe.batch_state"
BATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

STORE_ENV = "CFDAUTOPIPE_BATCH_STORE_DIRS"
DEFAULT_STORE_SUBDIR = "batches"

_MAX_JSON_BYTES = 4 * 1024 * 1024
_MAX_SCAN_FILES = 4000
_MAX_SCAN_DEPTH = 4
_MAX_BATCHES = 500
_MAX_CASES = 200
_MAX_LIMIT = 50
_DEFAULT_LIMIT = 20

_ALLOWED_STATUSES = {
    "planned", "running", "completed", "completed_with_failures", "failed",
    "cancelled", "aborted_env_error", "budget_exhausted", "incomplete",
    "unavailable", "unknown",
}
_TERMINAL_FAILURES = {"failed", "timeout", "blocked_existing_artifacts"}
_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|]*"),
    re.compile(r"\\\\[^\s\"'<>|]+"),
    re.compile(r"(?<![\w])/(?:home|Users|root|tmp|var|opt|mnt|workspace|data)/[^\s\"'<>|]*"),
)
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TS_RE = re.compile(r"^[0-9A-Za-z:+.\- ]{4,48}$")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_text(value: Any, max_len: int = 160) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    text = _CTRL_RE.sub(" ", text)
    for pat in _PATH_PATTERNS:
        text = pat.sub("[hidden]", text)
    text = " ".join(text.split()).strip()
    if not text:
        return None
    return text[:max_len]


def _safe_ts(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    v = value.strip()
    if not v or len(v) > 48 or not _TS_RE.fullmatch(v):
        return None
    return v


def _safe_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_id(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return value if BATCH_ID_RE.fullmatch(value) else None


def _resolve_root(value: Any) -> Optional[Path]:
    try:
        p = Path(str(value)).expanduser().resolve()
    except Exception:  # noqa: BLE001
        return None
    try:
        if p.is_dir():
            return p
    except OSError:
        return None
    return None


def resolve_store_dirs(data_root: Any = None, *, use_env: bool = True) -> List[Path]:
    """Return existing read-only batch store directories (env overrides default)."""
    if use_env:
        raw = os.environ.get(STORE_ENV, "")
        if raw and raw.strip():
            dirs: List[Path] = []
            for part in raw.split(os.pathsep):
                part = part.strip().strip('"')
                if not part:
                    continue
                p = _resolve_root(part)
                if p is not None and p not in dirs:
                    dirs.append(p)
            return dirs
    if data_root is None:
        try:
            from cfdautopipe.paths import centralized_data_root

            data_root = centralized_data_root(Path(__file__).resolve().parent.parent)
        except Exception:  # noqa: BLE001
            data_root = Path(__file__).resolve().parent.parent / "data"
    candidate = Path(str(data_root)).expanduser() / DEFAULT_STORE_SUBDIR
    p = _resolve_root(candidate)
    return [p] if p is not None else []


def _iter_store_files(root: Path) -> Iterable[Path]:
    """Yield regular JSON files under ``root`` (bounded depth, no symlinks)."""
    try:
        root_rp = root.resolve()
    except Exception:  # noqa: BLE001
        return
    stack: List[Tuple[Path, int]] = [(root_rp, 0)]
    seen = 0
    while stack:
        current, depth = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        dirs: List[Path] = []
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if depth < _MAX_SCAN_DEPTH:
                        dirs.append(entry)
                    continue
                if not entry.is_file() or not entry.name.lower().endswith(".json"):
                    continue
            except OSError:
                continue
            seen += 1
            if seen > _MAX_SCAN_FILES:
                return
            yield entry
        for d in reversed(dirs):
            stack.append((d, depth + 1))


def _read_json(path: Path) -> Tuple[Optional[Any], str]:
    """Read a bounded JSON file. Returns (data, error_code); never raises."""
    try:
        if path.stat().st_size > _MAX_JSON_BYTES:
            return None, "json_too_large"
        text = path.read_text(encoding="utf-8-sig")
        return json.loads(text), ""
    except Exception:  # noqa: BLE001
        return None, "json_unreadable"


def _counts_from_cases(cases: List[Mapping[str, Any]]) -> Dict[str, int]:
    out = {
        "total": len(cases), "completed": 0, "failed": 0, "skipped": 0,
        "running": 0, "pending": 0, "cancelled": 0, "not_run": 0,
    }
    for c in cases:
        status = str(c.get("status") or "pending")
        if status == "completed":
            out["completed"] += 1
        elif status == "skipped_completed":
            out["completed"] += 1
            out["skipped"] += 1
        elif status in ("failed", "timeout", "blocked_existing_artifacts"):
            out["failed"] += 1
        elif status == "running":
            out["running"] += 1
        elif status == "pending":
            out["pending"] += 1
        elif status == "cancelled":
            out["cancelled"] += 1
        elif status == "not_run":
            out["not_run"] += 1
        else:
            out["pending"] += 1
        if isinstance(c, Mapping) and c.get("resumed") is True and status != "skipped_completed":
            out["skipped"] += 1
    return out


def _counts_from_summary(summary: Any, total_fallback: Any) -> Dict[str, int]:
    s = summary if isinstance(summary, Mapping) else {}
    out = {
        "total": _safe_int(s.get("total")) or _safe_int(total_fallback) or 0,
        "completed": _safe_int(s.get("completed")) or 0,
        "running": _safe_int(s.get("running")) or 0,
        "pending": _safe_int(s.get("pending")) or 0,
        "cancelled": _safe_int(s.get("cancelled")) or 0,
        "not_run": _safe_int(s.get("not_run")) or 0,
        "skipped": _safe_int(s.get("resumed")) or 0,
        "failed": ((_safe_int(s.get("failed")) or 0) + (_safe_int(s.get("timeout")) or 0)
                   + (_safe_int(s.get("blocked_existing_artifacts")) or 0)),
    }
    return out


def _case_rows(cases: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not isinstance(cases, list):
        return rows
    for c in cases[:_MAX_CASES]:
        if not isinstance(c, Mapping):
            continue
        status = str(c.get("status") or "pending")
        if status not in _ALLOWED_STATUSES:
            status = "unknown"
        row: Dict[str, Any] = {
            "case_index": _safe_int(c.get("case_index")),
            "case_id": _safe_text(c.get("case_id"), 80),
            "name": _safe_text(c.get("name"), 160),
            "status": status,
            "success": bool(c.get("success")) if isinstance(c.get("success"), bool) else None,
            "resumed": c.get("resumed") is True,
        }
        elapsed = c.get("elapsed_s")
        if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool):
            try:
                row["elapsed_s"] = round(float(elapsed), 3)
            except (TypeError, ValueError, OverflowError):
                pass
        rows.append(row)
    return rows


def _current_item(cases: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not cases:
        return None
    running = [c for c in cases if c.get("status") == "running"]
    chosen: Optional[Dict[str, Any]] = running[-1] if running else None
    if chosen is None:
        # Latest case that actually started (has a non-pending status), else None.
        started = [c for c in cases if c.get("status") not in (None, "pending")]
        chosen = started[-1] if started else None
    if chosen is None:
        return None
    return {
        "case_index": chosen.get("case_index"),
        "case_id": chosen.get("case_id"),
        "name": chosen.get("name"),
        "status": chosen.get("status"),
    }


def _entry_from_parts(record: Optional[Mapping[str, Any]],
                      state: Optional[Mapping[str, Any]],
                      *, degraded: bool = False) -> Optional[Dict[str, Any]]:
    rec = record if isinstance(record, Mapping) else {}
    st = state if isinstance(state, Mapping) else None
    batch_id = _safe_id(st.get("batch_id") if st else rec.get("batch_id"))
    if not batch_id:
        return None
    total_hint = rec.get("case_total")
    if total_hint is None:
        total_hint = st.get("case_total") if st else None
    if st is not None:
        raw_cases = st.get("cases")
        if isinstance(raw_cases, list):
            cases = _case_rows(raw_cases)
            counts = _counts_from_cases([c for c in raw_cases if isinstance(c, Mapping)])
        else:
            cases = []
            counts = _counts_from_summary(st.get("case_summary"), total_hint)
        raw_status = st.get("status")
        status = str(raw_status) if isinstance(raw_status, str) and raw_status in _ALLOWED_STATUSES else "unknown"
        approval = st.get("approval") if isinstance(st.get("approval"), Mapping) else {}
        approved = approval.get("approved") is True if approval else False
        updated_at = _safe_ts(st.get("updated_at")) or _safe_ts(st.get("finished_at")) or _safe_ts(st.get("started_at"))
        started_at = _safe_ts(st.get("started_at")) or _safe_ts(st.get("created_at"))
        finished_at = _safe_ts(st.get("finished_at"))
        if counts.get("total", 0) <= 0:
            counts["total"] = _safe_int(total_hint) or 0
    else:
        cases = []
        if degraded:
            total = _safe_int(total_hint) or 0
            counts = {"total": total, "completed": 0, "failed": 0, "skipped": 0,
                      "running": 0, "pending": 0, "cancelled": 0, "not_run": 0}
            status = "unavailable"
            approved = False
            updated_at = _safe_ts(rec.get("created_at"))
            started_at = None
            finished_at = None
        else:
            total = _safe_int(total_hint) or 0
            counts = {"total": total, "completed": 0, "failed": 0, "skipped": 0,
                      "running": 0, "pending": total, "cancelled": 0, "not_run": 0}
            status = "planned"
            approved = False
            updated_at = _safe_ts(rec.get("created_at"))
            started_at = None
            finished_at = None

    total = max(0, int(counts.get("total") or 0))
    completed = max(0, int(counts.get("completed") or 0))
    failed = max(0, int(counts.get("failed") or 0))
    skipped = max(0, int(counts.get("skipped") or 0))
    running = max(0, int(counts.get("running") or 0))
    pending = max(0, int(counts.get("pending") or 0))
    cancelled = max(0, int(counts.get("cancelled") or 0))
    not_run = max(0, int(counts.get("not_run") or 0))
    approval_required = True
    if rec:
        approval_note = rec.get("approval")
        if isinstance(approval_note, Mapping) and approval_note.get("required") is False:
            approval_required = False
    if status == "planned":
        pending_approval = total
    elif not approved and status not in ("unavailable", "unknown"):
        pending_approval = pending
    else:
        pending_approval = 0
    progress_pct = round(min(100.0, max(0.0, (completed / total) * 100.0)), 1) if total > 0 else 0.0
    entry: Dict[str, Any] = {
        "batch_id": batch_id,
        "status": status,
        "degraded": bool(degraded),
        "error_code": "state_unreadable" if degraded else None,
        "approval_required": bool(approval_required),
        "approved": bool(approved),
        "pending_approval": pending_approval,
        "total": total,
        "completed": completed,
        "failed": failed,
        "skipped": skipped,
        "running": running,
        "pending": pending,
        "cancelled": cancelled,
        "not_run": not_run,
        "progress_pct": progress_pct,
        "current": _current_item(cases),
        "updated_at": updated_at,
        "started_at": started_at,
        "finished_at": finished_at,
        "cases": cases,
    }
    return entry


def _scan(data_root: Any = None, *, use_env: bool = True) -> Dict[str, Any]:
    roots = resolve_store_dirs(data_root, use_env=use_env)
    records: Dict[str, Tuple[Dict[str, Any], Path]] = {}
    states: Dict[str, Tuple[Dict[str, Any], Path]] = {}
    state_paths: Dict[str, Path] = {}
    unreadable_states = 0
    for root in roots:
        for path in _iter_store_files(root):
            name = path.name.lower()
            if name.endswith(".state.json"):
                data, err = _read_json(path)
                if err or not isinstance(data, Mapping) or data.get("kind") != BATCH_STATE_KIND:
                    unreadable_states += 1
                    continue
                bid = _safe_id(data.get("batch_id"))
                if not bid:
                    unreadable_states += 1
                    continue
                prev = states.get(bid)
                if prev is None or str(data.get("updated_at") or "") > str(prev[0].get("updated_at") or ""):
                    states[bid] = (dict(data), path)
            else:
                data, err = _read_json(path)
                if err or not isinstance(data, Mapping) or data.get("kind") != BATCH_RECORD_KIND:
                    continue
                bid = _safe_id(data.get("batch_id"))
                if not bid:
                    continue
                if bid not in records:
                    records[bid] = (dict(data), path)

    entries: Dict[str, Dict[str, Any]] = {}
    all_ids = set(records) | set(states)
    for bid in all_ids:
        rec_pair = records.get(bid)
        st_pair = states.get(bid)
        rec = rec_pair[0] if rec_pair else None
        state = st_pair[0] if st_pair else None
        degraded = False
        if rec_pair is not None:
            record_path = rec_pair[1]
            expected_state = record_path.with_name(record_path.stem + ".state.json")
            state_paths[bid] = expected_state
            if state is None and expected_state.is_file():
                # A state file exists next to the record but could not be used
                # (corrupt JSON / wrong kind / mismatched batch_id / symlink).
                if expected_state.is_symlink():
                    degraded = True
                else:
                    raw, err = _read_json(expected_state)
                    if err or not isinstance(raw, Mapping) or raw.get("kind") != BATCH_STATE_KIND \
                            or _safe_id(raw.get("batch_id")) != bid:
                        degraded = True
                    else:
                        state = dict(raw)
        elif state is not None:
            # State without a scanned record: only project it if it really is a
            # valid batch state (no path-based lookup of the record is done).
            state_paths[bid] = states[bid][1]
        entry = _entry_from_parts(rec, state, degraded=degraded and state is None)
        if entry is not None:
            entries[bid] = entry
    ordered = sorted(
        entries.values(),
        key=lambda e: (str(e.get("updated_at") or ""), str(e.get("batch_id") or "")),
        reverse=True,
    )[:_MAX_BATCHES]
    return {
        "entries": ordered,
        "unreadable_states": unreadable_states,
        "roots_scanned": len(roots),
    }


def _limit(value: Any, default: int = _DEFAULT_LIMIT) -> int:
    n = _safe_int(value)
    if n is None:
        n = default
    return max(1, min(_MAX_LIMIT, n))


def list_batches(limit: Any = _DEFAULT_LIMIT, *, data_root: Any = None,
                 use_env: bool = True) -> Dict[str, Any]:
    """Return a read-only, path-free list of known batches (newest first)."""
    lim = _limit(limit)
    try:
        scan = _scan(data_root, use_env=use_env)
    except Exception:  # noqa: BLE001 - never leak host paths/traceback
        return {
            "ok": False, "read_only": True, "schema_version": SCHEMA_VERSION,
            "generated_at": _now_iso(), "total": 0, "limit": lim, "has_more": False,
            "batches": [], "warnings": ["batch_progress_unavailable"],
            "error_code": "batch_progress_unavailable",
            "message": "batch progress is temporarily unavailable",
        }
    entries = scan["entries"]
    selected = entries[:lim]
    warnings: List[str] = []
    if scan["unreadable_states"] > 0:
        warnings.append("unreadable_state_files_skipped")
    return {
        "ok": True,
        "read_only": True,
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "total": len(entries),
        "limit": lim,
        "has_more": len(entries) > len(selected),
        "batches": selected,
        "warnings": warnings,
    }


def batch_detail(batch_id: Any, *, data_root: Any = None,
                 use_env: bool = True) -> Dict[str, Any]:
    """Return one read-only batch projection; unknown/invalid ids are 404 markers."""
    bid = batch_id if isinstance(batch_id, str) else ""
    if not BATCH_ID_RE.fullmatch(bid):
        return {"ok": False, "read_only": True, "not_found": True, "message": "not found"}
    try:
        scan = _scan(data_root, use_env=use_env)
    except Exception:  # noqa: BLE001
        return {
            "ok": False, "read_only": True, "schema_version": SCHEMA_VERSION,
            "error_code": "batch_progress_unavailable",
            "message": "batch progress is temporarily unavailable",
        }
    for entry in scan["entries"]:
        if entry.get("batch_id") == bid:
            return {
                "ok": True, "read_only": True, "schema_version": SCHEMA_VERSION,
                "generated_at": _now_iso(), "batch": entry,
            }
    return {"ok": False, "read_only": True, "not_found": True, "message": "not found"}


__all__ = [
    "SCHEMA_VERSION", "STORE_ENV", "DEFAULT_STORE_SUBDIR",
    "resolve_store_dirs", "list_batches", "batch_detail",
]
