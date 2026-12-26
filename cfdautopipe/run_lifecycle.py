"""Reusable run lifecycle for manual / custom solver runners.

Why this module exists
    Generic runs started through ``service.execute`` already stream events to
    ``<output_dir>/<name>.events.jsonl`` and live samples to the shared
    ``job_progress`` store read by the read-only workbench API (``/api/jobs``).
    Custom PyFluent scripts previously bypassed both: they solved in scratch,
    copied artifacts into ``projects/<project>/runs`` after the fact and called
    ``memory.record_run`` manually, so the UI could only show final results.

What one lifecycle does (all writes are best-effort and never fail the run)
    * before the work: creates/uses a project run dir, writes ``run.json`` with
      ``status="running"`` and registers a live job in the existing
      ``job_progress`` store (:class:`cfdautopipe.job_progress.ProgressWriter`);
    * during the work: appends the same JSONL event kinds as
      ``service.execute`` (``run_start`` / ``status`` / ``progress`` / ``step``
      / ``run_end``), periodic heartbeats, per-stage progress, residual and
      force samples from real measured values, an incremental force-history
      tailer, and a sanitized log tail (for the workbench log card);
    * on terminal: writes ``result.json`` + ``<name>.result.json``, updates
      ``run.json`` to done/failed/cancelled (failure reason kept), emits
      ``job_finished`` + ``run_end``, and appends the final entry to
      ``projects/results_db.json`` through :func:`cfdautopipe.memory.record_run`.

It is a thin adapter over the existing stores/format - it does NOT introduce a
second event schema, start Fluent, or change solver results.

Typical use::

    from cfdautopipe.run_lifecycle import run_lifecycle

    with run_lifecycle(cfg, project="naca0012_2d", title="NACA 0012 SST") as run:
        run.stage("launch", message="启动 Fluent")
        ...  # launch / read mesh / setup
        run.stage("iterate", message="求解迭代")
        for chunk in ...:
            ...
            run.progress(done=iteration, total=cfg.solve.max_iterations)
            run.residuals(iteration, residual_latest)
            run.sync_force_history(force_history_path)   # or auto-watch
        run.forces({"CL": cl, "CD": cd, "forces_complete": True}, iteration=iteration)
        run.succeed({"CL": cl, "CD": cd, "converged": converged,
                     "forces_complete": True, "iterations": iteration,
                     "files": [str(force_history_path)]})

An exception inside the block marks the run failed (reason recorded); a
``cancel()`` call or ``KeyboardInterrupt`` marks it cancelled.  Calling
``run.succeed(...)`` / ``fail(...)`` / ``cancel(...)`` explicitly works too.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from cfdautopipe import job_progress as JP
from cfdautopipe import memory
from cfdautopipe.paths import centralized_data_root
from cfdautopipe.service import common as run_common

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROJECTS_ROOT = REPO_ROOT / "projects"
LIFECYCLE_SCHEMA = "cfdautopipe.run_lifecycle.v1"

#: Stage ids already understood by the workbench ``job_progress`` projection.
VALID_STAGES = tuple(sid for sid, _ops in JP.STAGES_ROUTE_B)
_STAGE_ALIASES = {
    "mesh": "mesh_preflight", "preflight": "mesh_preflight", "read_mesh": "mesh_preflight",
    "read_case": "mesh_preflight", "solve": "iterate", "solving": "iterate",
    "run": "iterate", "iteration": "iterate", "postprocess": "extract",
    "extract_forces": "extract", "extract_moments": "extract",
    "report": "save", "save_results": "save", "cleanup": "cleanup",
    "finish": "cleanup", "init": "initialize",
}
_STAGE_MESSAGES = {
    "plan": "准备运行",
    "approval": "等待确认",
    "launch": "启动求解器",
    "mesh_preflight": "读取网格 / 核对边界",
    "setup": "配置求解设置",
    "initialize": "初始化流场",
    "iterate": "Fluent 求解迭代中",
    "extract": "提取力 / 力矩结果",
    "save": "保存结果",
    "cleanup": "清理收尾",
}

#: Same force keys the existing ``GenericRunProgress`` adapter sends to the UI.
_FORCE_KEYS = {
    "CL": "CL", "cl": "CL",
    "CD": "CD", "cd": "CD",
    "CD_pressure": "CD_pressure", "cd_pressure": "CD_pressure",
    "CD_viscous": "CD_viscous", "cd_viscous": "CD_viscous",
    "CL_pressure": "CL_pressure", "cl_pressure": "CL_pressure",
    "CL_viscous": "CL_viscous", "cl_viscous": "CL_viscous",
    "Fx": "Fx", "fx": "Fx", "F_x": "Fx",
    "Fy": "Fy", "fy": "Fy", "F_y": "Fy",
    "Fz": "Fz", "fz": "Fz",
}
_VECTOR_KEYS = ("net_total", "net_pressure", "net_viscous")
_FORCE_ROW_KEYS = ("CL", "CD", "CD_pressure", "CD_viscous", "CL_pressure",
                   "CL_viscous", "Fx", "Fy", "net_total", "net_pressure",
                   "net_viscous", "forces_complete", "reference", "time_s", "step")
_NAME_RE = re.compile(r"^[^/\\\x00]+$")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _jsonable(value: Any, depth: int = 0) -> Any:
    """JSON-safe copy: finite floats only, Path -> str, unknown -> str."""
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
    mod = type(value).__module__
    if mod.startswith("numpy") and hasattr(value, "item"):
        try:
            return _jsonable(value.item(), depth)
        except Exception:  # noqa: BLE001
            pass
    return str(value)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
    os.replace(tmp, path)


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_text(path, json.dumps(_jsonable(payload), ensure_ascii=False,
                                         indent=2) + "\n")


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return dict(data) if isinstance(data, Mapping) else {}
    except Exception:  # noqa: BLE001
        return {}


def _normalise_stage(stage: Any, *, fallback: Optional[str] = None) -> Optional[str]:
    if stage is None:
        return fallback
    s = str(stage).strip()
    if not s:
        return fallback
    if s in VALID_STAGES:
        return s
    low = s.lower()
    if low in _STAGE_ALIASES:
        return _STAGE_ALIASES[low]
    mapped = JP._map_stage_name(s)
    if mapped and mapped != "unknown" and mapped in VALID_STAGES:
        return mapped
    return fallback or "setup"


def _clean_progress(progress: Any) -> Dict[str, Any]:
    return JP._clean_progress(progress)


def _force_payload(values: Any, *, iteration: Any = None,
                   time_s: Any = None) -> Dict[str, Any]:
    """Whitelist real force/coefficient fields from a mapping (no invented keys)."""
    src = values if isinstance(values, Mapping) else {}
    out: Dict[str, Any] = {}
    for key, val in src.items():
        k = str(key)
        if k in _FORCE_KEYS:
            raw_val = val[0] if isinstance(val, (list, tuple)) and val else val
            f = _finite(raw_val)
            if f is not None:
                out[_FORCE_KEYS[k]] = f
        elif k in _VECTOR_KEYS:
            if isinstance(val, (list, tuple)):
                vec = [_finite(v) for v in list(val)[:3]]
                if len(vec) == 3 and all(v is not None for v in vec):
                    out[k] = vec
            elif isinstance(val, Mapping):
                out[k] = _jsonable(val)
        elif k == "forces_complete" and isinstance(val, bool):
            out[k] = val
        elif k == "reference" and isinstance(val, Mapping):
            out[k] = _jsonable(val)
        elif k in ("time_s", "step") and _finite(val) is not None:
            out[k] = val if k == "step" else _finite(val)
    t = _finite(time_s)
    if t is None and _finite(src.get("time_s")) is not None:
        t = _finite(src.get("time_s"))
    if t is not None:
        out["time_s"] = t
    it = _int_or_none(iteration)
    if it is not None:
        out["step"] = it
    return out


def _int_or_none(value: Any) -> Optional[int]:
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


def _clean_residuals(values: Any) -> Dict[str, Any]:
    """Return eq -> non-negative float or list[float] (drop invalid entries)."""
    if not isinstance(values, Mapping):
        return {}
    out: Dict[str, Any] = {}
    for eq, raw in list(values.items())[:64]:
        name = str(eq)[:80]
        if isinstance(raw, Mapping) and "values" in raw:
            raw = raw.get("values")
        if isinstance(raw, (list, tuple)):
            seq: List[float] = []
            for v in list(raw)[-JP.MAX_SAMPLE_POINTS:]:
                f = _finite(v)
                if f is not None and f >= 0:
                    seq.append(f)
            if seq:
                out[name] = seq
        else:
            f = _finite(raw)
            if f is not None and f >= 0:
                out[name] = f
    return out


def _iteration_from_row(row: Mapping[str, Any]) -> Optional[int]:
    for key in ("iteration", "step", "iter", "i"):
        it = _int_or_none(row.get(key))
        if it is not None:
            return it
    return None


def _residual_map_from_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    for key in ("residuals_last", "residuals", "residual"):
        raw = row.get(key)
        if isinstance(raw, Mapping) and raw:
            cleaned = _clean_residuals(raw)
            if cleaned:
                return cleaned
    return {}


def _force_map_from_row(row: Mapping[str, Any], row_iteration: Optional[int]) -> Dict[str, Any]:
    """Canonical forces from one history/chunk row (nested ``forces`` or flat)."""
    raw = row.get("forces")
    if not isinstance(raw, Mapping):
        raw = row.get("force") if isinstance(row.get("force"), Mapping) else row
    payload = _force_payload(raw, iteration=row_iteration, time_s=row.get("time_s"))
    if _finite(row.get("time_s")) is not None and "time_s" not in payload:
        payload["time_s"] = _finite(row.get("time_s"))
    # Drop step/time-only payloads: a sample is only emitted with a real value.
    meaningful = any(k in payload for k in ("CL", "CD", "CD_pressure", "CD_viscous",
                                            "CL_pressure", "CL_viscous", "Fx", "Fy",
                                            "net_total", "net_pressure", "net_viscous"))
    return payload if meaningful else {}


def _history_rows(doc: Any) -> List[Mapping[str, Any]]:
    if isinstance(doc, list):
        return [r for r in doc if isinstance(r, Mapping)]
    if not isinstance(doc, Mapping):
        return []
    for key in ("history", "chunks", "rows", "samples", "force_history"):
        raw = doc.get(key)
        if isinstance(raw, list):
            return [r for r in raw if isinstance(r, Mapping)]
    # A single-row document.
    if any(k in doc for k in ("CL", "CD", "cl", "cd", "forces")):
        return [doc]
    return []


def _kind_for_file(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".result.json") or name == "result.json":
        return "result"
    if name.endswith((".cas", ".cas.h5", ".msh", ".msh.h5")):
        return "case"
    if name.endswith((".dat", ".dat.h5", ".h5", ".encas")):
        return "data"
    if name.endswith((".log", ".txt", ".trn")):
        return "transcript"
    if name.endswith((".md", ".docx", ".pdf")):
        return "report"
    if name.endswith((".png", ".jpg", ".jpeg", ".svg", ".csv")):
        return "derived"
    if name.endswith(".json"):
        return "snapshot"
    return "other"


def _artifact_for_file(path: Path, *, artifact_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        size = int(path.stat().st_size)
    except OSError:
        return None
    sha = JP.sha256_file_bounded(path)
    kind = _kind_for_file(path)
    label = path.name[:180]
    aid = artifact_id or f"{kind}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', path.stem)[:60]}"
    return {"id": aid[:100], "label": label, "kind": kind, "status": "ready",
            "bytes": size, "sha256": sha, "verified": bool(sha)}


RESOLVED_YAML_NAME = "resolved_config.yaml"
RESOLVED_PROVENANCE_NAME = "resolved_config.yaml.provenance.json"
CONFIG_SNAPSHOT_NAME = "config_snapshot.json"


def _cfg_str_path(cfg: Any, *parts: str) -> Optional[str]:
    cur = cfg
    for part in parts:
        cur = getattr(cur, part, None)
        if cur is None:
            return None
    if isinstance(cur, (str, Path)):
        s = str(cur).strip()
        return s or None
    return None


def _snapshot_file_specs(spec: Any) -> Dict[str, Any]:
    """Normalize files argument to a label -> path/mapping mapping."""
    if spec is None:
        return {}
    if isinstance(spec, Mapping):
        return {str(k): v for k, v in spec.items()}
    if isinstance(spec, (str, Path)):
        return {"file_0": spec}
    if isinstance(spec, Iterable):
        return {f"file_{i}": item for i, item in enumerate(spec)}
    return {"file_0": spec}


def _flatten_config_leaves(value: Any, prefix: str = "") -> Dict[str, Any]:
    """Dotted leaf paths for provenance source mapping (mappings recurse)."""
    out: Dict[str, Any] = {}
    if isinstance(value, Mapping):
        if not value:
            if prefix:
                out[prefix] = {}
            return out
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            out.update(_flatten_config_leaves(item, path))
        return out
    out[prefix] = _jsonable(value)
    return out


def _same_leaf_value(a: Any, b: Any) -> bool:
    try:
        return (json.dumps(a, sort_keys=True, ensure_ascii=False, default=str) ==
                json.dumps(b, sort_keys=True, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001
        return a == b


def _plain_config_for_snapshot(cfg: Any) -> Dict[str, Any]:
    """Effective plain config mapping for snapshots, even for code-built cfg."""
    if cfg is None:
        return {}
    if isinstance(cfg, Mapping):
        return dict(_jsonable(dict(cfg)))
    try:
        from cfdautopipe.config import to_plain_dict
        plain = to_plain_dict(cfg)
        if isinstance(plain, Mapping):
            return dict(_jsonable(dict(plain)))
    except Exception:  # noqa: BLE001 - custom/manual cfg may not be a SimulationConfig
        pass
    try:
        from cfdautopipe import transient_guard as _tg
        if hasattr(cfg, "__dict__"):
            return dict(_tg._jsonable(vars(cfg)))
        return dict(_tg._jsonable(cfg))
    except Exception:  # noqa: BLE001
        return {"name": str(getattr(cfg, "name", "") or "")}


def _ensure_project(project_dir: Path) -> None:
    """Create the project dir/marker without touching existing project files."""
    project_dir.mkdir(parents=True, exist_ok=True)
    (project_dir / "runs").mkdir(parents=True, exist_ok=True)
    marker = project_dir / "project.json"
    if not marker.exists():
        try:
            _atomic_write_json(marker, {"name": project_dir.name, "created": _now_iso(),
                                        "schema": 1})
        except OSError:
            pass


def _new_run_dir(project_dir: Path, *, run_label: Optional[str] = None,
                 now: Optional[datetime] = None) -> Path:
    runs = project_dir / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}_{os.getpid()}"
    if run_label:
        token = re.sub(r"[^0-9A-Za-z_-]+", "_", str(run_label)).strip("_")[:32]
        if token:
            base += f"_{token}"
    dest = runs / base
    n = 1
    while dest.exists():
        dest = runs / f"{base}_{n}"
        n += 1
    dest.mkdir(parents=True)
    return dest.resolve()


class _ForceHistoryTailer:
    """Incremental, read-only JSON reader for real force-history rows."""

    def __init__(self) -> None:
        self.path_key: Optional[str] = None
        self.fingerprint: Optional[tuple] = None
        self.seen = 0

    def reset(self, path: Optional[Path]) -> None:
        self.path_key = str(path.resolve()) if path is not None else None
        self.fingerprint = None
        self.seen = 0

    def read_new(self, path: Path) -> tuple[List[Mapping[str, Any]], int]:
        """Return (new rows, total rows); empty when unchanged/unreadable."""
        try:
            key = str(path.resolve())
        except OSError:
            return [], self.seen
        if key != self.path_key:
            self.path_key = key
            self.fingerprint = None
            self.seen = 0
        try:
            st = path.stat()
        except OSError:
            return [], self.seen
        fp = (st.st_size, st.st_mtime_ns)
        if fp == self.fingerprint:
            return [], self.seen
        if st.st_size > 32 * 1024 * 1024:
            return [], self.seen
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001 - half-written JSON: retry next tick
            return [], self.seen
        rows = _history_rows(doc)
        if len(rows) < self.seen:
            self.seen = 0                       # file rewritten/truncated
        new = rows[self.seen:len(rows)]
        self.seen = len(rows)
        self.fingerprint = fp
        return new, len(rows)


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------

def field_slices_driver_name(cfg: Any) -> str:
    """Driver label for explicit field-slice summaries (incl. STAR template).

    Lives outside ``field_slices.py`` so reading the reserved
    ``geometry.parametric`` config subtree does not open a new consumer gate
    for that reserved field in the static config classifier.
    """
    from cfdautopipe import field_slices as FS

    base = FS.solver_driver_name(cfg)
    if base != "starccm":
        return base
    try:
        param = getattr(getattr(cfg, "geometry", None), "parametric", None)
        param = param if isinstance(param, Mapping) else {}
        driver = str(param.get("starccm_driver") or "").strip().lower()
        if driver == "generic" or "starccm_generic" in param:
            return "starccm_generic"
        if "starccm_sphere" in param or "starccm_template" in param \
                or param.get("builtin") is True:
            return "starccm_sphere"
    except Exception:  # noqa: BLE001
        pass
    return "starccm"


class RunLifecycle:
    """One run's registration, live UI reporting, and terminal bookkeeping."""

    def __init__(self, cfg: Any = None, *, name: Optional[str] = None,
                 project: str | Path | None = None,
                 project_root: str | Path | None = None,
                 run_dir: str | Path | None = None,
                 run_label: Optional[str] = None,
                 title: Optional[str] = None,
                 goal: Optional[str] = None,
                 heartbeat_interval_s: float = 10.0,
                 poll_interval_s: Optional[float] = None,
                 stale_after_s: Optional[float] = None,
                 force_history_path: str | Path | None = None,
                 auto_sync_force_history: bool = True,
                 attach_log: bool = True,
                 log_path: str | Path | None = None,
                 register_memory: bool = True,
                 register_cancelled: bool = False,
                 registry_path: str | Path | None = None,
                 data_root: str | Path | None = None,
                 job_store_dir: str | Path | None = None,
                 job_id: Optional[str] = None,
                 run_id: Optional[str] = None,
                 approval: Optional[Mapping[str, Any]] = None,
                 owner_label: str = "run_lifecycle",
                 max_iterations: Optional[int] = None,
                 command: Optional[Sequence[Any]] = None,
                 yaml_path: str | Path | None = None,
                 readback: Optional[Mapping[str, Any]] = None,
                 snapshot_files: Any = None,
                 snapshot_metadata: Optional[Mapping[str, Any]] = None,
                 config_source_label: Optional[str] = None):
        self.cfg = cfg
        self.name = str(name or getattr(cfg, "name", "") or "")
        self.project_root = Path(project_root) if project_root is not None else DEFAULT_PROJECTS_ROOT
        self._project_arg = project
        self._run_dir_arg = Path(run_dir) if run_dir is not None else None
        self.run_label = run_label
        self.title = title
        self.goal = goal
        try:
            hb = float(heartbeat_interval_s)
        except (TypeError, ValueError):
            hb = 10.0
        self.heartbeat_interval_s = hb if hb > 0 else 10.0
        if poll_interval_s is None:
            self.poll_interval_s = max(0.01, min(1.0, self.heartbeat_interval_s))
        else:
            try:
                pi = float(poll_interval_s)
            except (TypeError, ValueError):
                pi = 1.0
            self.poll_interval_s = pi if pi > 0 else 1.0
        try:
            stale = float(stale_after_s) if stale_after_s is not None else None
        except (TypeError, ValueError):
            stale = None
        self.stale_after_s = stale if stale and stale > 0 else max(60.0, 3.0 * self.heartbeat_interval_s)
        self._force_history_arg = Path(force_history_path) if force_history_path is not None else None
        self.auto_sync_force_history = bool(auto_sync_force_history)
        self.attach_log = bool(attach_log)
        self._log_path_arg = Path(log_path) if log_path is not None else None
        self.register_memory = bool(register_memory)
        self.register_cancelled = bool(register_cancelled)
        self.registry_path = Path(registry_path) if registry_path is not None else None
        self.data_root = Path(data_root).resolve() if data_root is not None else None
        self.job_store_dir = Path(job_store_dir) if job_store_dir is not None else None
        self.job_id: Optional[str] = str(job_id) if job_id else None
        if self.job_id is not None and not JP.validate_job_id(self.job_id):
            raise ValueError(f"invalid job_id: {job_id!r}")
        self.run_id = str(run_id) if run_id else uuid.uuid4().hex[:12]
        self.approval = dict(approval) if isinstance(approval, Mapping) else None
        self.owner_label = str(owner_label or "run_lifecycle")[:160]
        self._max_iterations_arg = _int_or_none(max_iterations)
        self.command = [_jsonable(c) for c in (command or [])]
        # Resolved-config snapshot inputs (all optional; built at start())
        self._yaml_path = Path(yaml_path) if yaml_path is not None else None
        self._snapshot_readback: Dict[str, Any] = (
            dict(_jsonable(dict(readback))) if isinstance(readback, Mapping) else {})
        self._snapshot_files_arg = snapshot_files
        self._snapshot_metadata_arg: Dict[str, Any] = (
            dict(_jsonable(dict(snapshot_metadata))) if isinstance(snapshot_metadata, Mapping) else {})
        self._snapshot_source_label = str(config_source_label) if config_source_label else None
        self._snapshot_initialized = False
        self._snapshot_plain_config: Optional[Dict[str, Any]] = None
        self._snapshot_file_specs_state: Dict[str, Any] = {}
        self._snapshot_metadata_runtime: Dict[str, Any] = {}
        self._snapshot_resolution_meta: Dict[str, Any] = {}
        self._snapshot_created_at: Optional[str] = None
        self.resolved_config_path: Optional[Path] = None
        self.resolved_provenance_path: Optional[Path] = None
        self.config_snapshot_path: Optional[Path] = None
        self.resolved_snapshot: Optional[Dict[str, Any]] = None
        # Resolved in start()
        self.project_dir: Optional[Path] = None
        self.project_name: Optional[str] = None
        self.run_dir: Optional[Path] = None
        self.log_path: Optional[Path] = None
        self.events_path: Optional[Path] = None
        self.started_at: Optional[str] = None
        self.finished_at: Optional[str] = None
        self._started_mono: Optional[float] = None
        self._log_attached = False
        self._writer: Optional[JP.ProgressWriter] = None
        self.writer = None
        self._writer_meta: Dict[str, Any] = {}
        self.errors: List[str] = []
        self.status = "pending"
        self.current_stage: Optional[str] = None
        self._stage_started_mono: Optional[float] = None
        self._stage_progress: Dict[str, Any] = _clean_progress(None)
        self._iterations_max = 0
        self._last_forces: Optional[Dict[str, Any]] = None
        self._latest_residuals: Dict[str, float] = {}
        self._latest_progress: Dict[str, Any] = {}
        self._log_tail_fp: Optional[tuple] = None
        self._tailer = _ForceHistoryTailer()
        self._force_history_path: Optional[Path] = None
        # Default live field slices (see cfdautopipe.field_slices): captured by
        # runners/scripts through capture_field_slices() while the solver
        # session is alive; otherwise finish() publishes an explicit
        # not_sampled/unsupported marker (never a fabricated image).
        self._field_slices_summary: Optional[Dict[str, Any]] = None
        self._field_slices_files: List[str] = []
        self._field_slices_captured = False
        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._finalized = False
        self.final_result: Optional[Dict[str, Any]] = None
        self.result: Dict[str, Any] = {}
        self._started = False

    # ---- properties --------------------------------------------------------
    @property
    def started(self) -> bool:
        return self._started

    @property
    def finalized(self) -> bool:
        return self._finalized

    @property
    def elapsed_s(self) -> Optional[float]:
        if self._started_mono is None:
            return None
        if self.finished_at is None:
            return round(max(0.0, time.monotonic() - self._started_mono), 3)
        return None

    # ---- resolution --------------------------------------------------------
    def _project_dir_from_arg(self, proj: Any) -> Path:
        if isinstance(proj, Path):
            p = proj.expanduser()
            if p.is_absolute() or len(p.parts) > 1:
                return p.resolve()
            return (self.project_root / safe_project_name(str(p))).resolve()
        s = str(proj)
        if "/" in s or "\\" in s or (len(s) > 1 and s[1] == ":"):
            return Path(s).expanduser().resolve()
        return (self.project_root / safe_project_name(s)).resolve()

    def _resolve_locations(self) -> None:
        if self._run_dir_arg is not None:
            self.run_dir = self._run_dir_arg.expanduser().resolve()
            proj = self._project_arg
            if proj is not None:
                self.project_dir = self._project_dir_from_arg(proj)
                self.project_name = self.project_dir.name
                _ensure_project(self.project_dir)
            self.run_dir.mkdir(parents=True, exist_ok=True)
        else:
            proj = self._project_arg
            if proj is None:
                if self.cfg is not None and getattr(self.cfg, "output_dir", None):
                    self.run_dir = Path(str(self.cfg.output_dir)).expanduser().resolve()
                    self.run_dir.mkdir(parents=True, exist_ok=True)
                else:
                    raise ValueError("RunLifecycle requires project=... or run_dir=... (or cfg.output_dir)")
            else:
                self.project_dir = self._project_dir_from_arg(proj)
                self.project_name = self.project_dir.name
                _ensure_project(self.project_dir)
                self.run_dir = _new_run_dir(self.project_dir, run_label=self.run_label)
        if not self.name:
            self.name = self.run_dir.name
        self.log_path = (self._log_path_arg.expanduser().resolve() if self._log_path_arg is not None
                         else (self.run_dir / f"{self.name}.log").resolve())
        try:
            self.events_path = Path(run_common.run_events_path(self.run_dir, self.name))
        except Exception:  # noqa: BLE001
            self.events_path = (self.run_dir / f"{self.name}.events.jsonl").resolve()
        fh = self._force_history_arg
        if fh is not None:
            self._force_history_path = fh.expanduser().resolve()
        else:
            self._force_history_path = self._force_history_candidates()[0]
            self._resolve_force_history_path_locked()
        self._tailer.reset(self._force_history_path)

    def _force_history_candidates(self) -> List[Path]:
        cands: List[Path] = []
        if self.run_dir is not None:
            cands += [self.run_dir / "force_history.json",
                      self.run_dir / f"{self.name}_force_history.json"]
        out_dir = getattr(self.cfg, "output_dir", None) if self.cfg is not None else None
        if out_dir:
            od = Path(str(out_dir)).expanduser().resolve()
            cands += [od / "force_history.json", od / f"{self.name}_force_history.json"]
        if self._force_history_path is not None:
            cands.append(self._force_history_path)
        seen: set[str] = set()
        out: List[Path] = []
        for cand in cands:
            key = str(cand).lower()
            if key not in seen:
                seen.add(key)
                out.append(cand)
        return out

    def _resolve_force_history_path_locked(self) -> Optional[Path]:
        """Pick a force-history file lazily: it often appears AFTER start()."""
        if self._force_history_arg is not None:
            self._force_history_path = self._force_history_arg.expanduser().resolve()
            return self._force_history_path
        cands = self._force_history_candidates()
        if self._force_history_path is not None and self._force_history_path.is_file():
            return self._force_history_path
        for cand in cands:
            if cand.is_file():
                self._force_history_path = cand
                return cand
        return self._force_history_path

    # ---- event helpers -----------------------------------------------------
    def _event(self, event: Dict[str, Any]) -> None:
        try:
            with self._lock:
                self._event_locked(event)
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"event write skipped: {type(exc).__name__}: {exc}")

    def _event_locked(self, event: Dict[str, Any]) -> None:
        assert self.run_dir is not None
        payload = dict(event)
        payload.setdefault("run_id", self.run_id)
        if self.job_id:
            payload.setdefault("job_id", self.job_id)
        run_common.append_run_event(self.run_dir, self.name, _jsonable(payload))

    def _note_error(self, message: str) -> None:
        try:
            if len(self.errors) < 100:
                self.errors.append(str(message)[:400])
        except Exception:  # noqa: BLE001
            pass

    def _safe_writer(self, method: str, *args: Any, **kwargs: Any) -> Any:
        w = self._writer
        if w is None:
            return None
        try:
            return getattr(w, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - reporting must never break a run
            self._note_error(f"progress {method} failed: {type(exc).__name__}: {exc}")
            return None

    def _update_run_json(self, **fields: Any) -> None:
        if self.run_dir is None:
            return
        try:
            path = self.run_dir / "run.json"
            data = _read_json(path)
            data.update(_jsonable(fields))
            data["updated"] = _now_iso()
            _atomic_write_json(path, data)
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"run.json update skipped: {type(exc).__name__}: {exc}")

    def _emit_log_tail(self, *, force: bool = False) -> None:
        if self._writer is None or self.log_path is None:
            return
        try:
            if not self.log_path.is_file():
                return
            st = self.log_path.stat()
            fp = (st.st_size, st.st_mtime_ns)
            if not force and fp == self._log_tail_fp:
                return
            self._log_tail_fp = fp
            tail = JP.tail_log_file(self.log_path)
            if tail.get("lines") or force:
                self._safe_writer("log_tail", tail, ts=_now_iso())
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"log tail skipped: {type(exc).__name__}: {exc}")

    # ---- resolved-config snapshot -----------------------------------------
    def _prepare_resolved_snapshot_locked(self) -> bool:
        """Resolve cfg provenance and write resolved YAML + provenance + JSON snapshot.

        Uses the existing :mod:`cfdautopipe.presets` resolver/writer when a
        source YAML or ``cfg._preset_resolution`` exists; otherwise writes an
        equivalent canonical resolved snapshot of the effective cfg with every
        leaf sourced as ``cfg`` (no preset hash is fabricated).
        """
        try:
            from cfdautopipe import presets
            from cfdautopipe import transient_guard as tg

            assert self.run_dir is not None
            plain = _plain_config_for_snapshot(self.cfg)
            source_yaml: Optional[Path] = None
            for cand in (self._yaml_path, getattr(self.cfg, "_source_yaml_path", None)):
                if not cand:
                    continue
                try:
                    p = Path(cand).expanduser()
                    if p.is_file():
                        source_yaml = p.resolve()
                        break
                except OSError:
                    continue
            resolution = None
            source_error: Optional[str] = None
            if source_yaml is not None:
                try:
                    resolution = presets.resolve_preset_file(source_yaml)
                except Exception as exc:  # noqa: BLE001
                    source_error = f"{type(exc).__name__}: {exc}"
                    self._note_error(f"preset resolution for snapshot failed: {source_error}")
            if resolution is None:
                attr = getattr(self.cfg, "_preset_resolution", None)
                if (attr is not None and hasattr(attr, "provenance_dict")
                        and hasattr(attr, "layers")):
                    resolution = attr
            layers = list(getattr(resolution, "layers", []) or []) if resolution is not None else []
            base_sources = (dict(getattr(resolution, "sources", {}) or {})
                            if resolution is not None else {})
            base_config = (dict(getattr(resolution, "config", {}) or {})
                           if resolution is not None else {})
            base_leaves = _flatten_config_leaves(base_config)
            eff_leaves = _flatten_config_leaves(plain)
            default_source = self._snapshot_source_label or "cfg"
            sources_out: Dict[str, str] = {}
            for path, val in eff_leaves.items():
                if resolution is not None:
                    if path in base_sources and (
                            path not in base_leaves or _same_leaf_value(base_leaves[path], val)):
                        sources_out[path] = base_sources[path]
                    elif path in base_sources:
                        sources_out[path] = "effective_cfg (changed after resolution)"
                    elif path in base_leaves:
                        sources_out[path] = base_sources.get(path, "resolved_default")
                    else:
                        sources_out[path] = self._snapshot_source_label or "cfg_effective"
                else:
                    sources_out[path] = default_source
            resolved_yaml = presets._dump_resolved_yaml(plain)
            sha = hashlib.sha256(resolved_yaml.encode("utf-8")).hexdigest()
            if resolution is not None:
                entry_path = str(getattr(resolution, "entry_path", "") or source_yaml or "")
            else:
                entry_path = (str(source_yaml) if source_yaml is not None
                              else (self._snapshot_source_label or "cfg:in_memory"))
            resolved_obj = presets.ResolvedPreset(
                entry_path=entry_path, config=plain, sources=sources_out,
                layers=layers, resolved_yaml=resolved_yaml, sha256=sha)
            self.resolved_config_path = self.run_dir / RESOLVED_YAML_NAME
            self.resolved_provenance_path = self.run_dir / RESOLVED_PROVENANCE_NAME
            self.config_snapshot_path = self.run_dir / CONFIG_SNAPSHOT_NAME
            written = presets.write_resolved_config(
                resolved_obj, self.resolved_config_path, provenance=True)
            self.resolved_provenance_path = Path(str(written.get("provenance") or
                                                     self.resolved_provenance_path))
            self._snapshot_resolution_meta = {
                "resolved_config_yaml": str(self.resolved_config_path),
                "resolved_config_provenance": str(self.resolved_provenance_path),
                "resolved_config_sha256": str(written.get("sha256") or sha),
                "preset_hash": (getattr(resolution, "sha256", None)
                                if resolution is not None else None),
                "preset_source_yaml": str(source_yaml) if source_yaml is not None else None,
                "preset_source_error": source_error,
                "preset_layer_count": len(layers),
                "snapshot_origin": (
                    "presets.resolve_preset_file+write_resolved_config"
                    if resolution is not None
                    else "effective_cfg+write_resolved_config"),
            }
            self._snapshot_plain_config = plain
            self._snapshot_file_specs_state = {}
            if source_yaml is not None:
                self._snapshot_file_specs_state["source_yaml"] = str(source_yaml)
            for label, value in (
                    ("case_file", _cfg_str_path(self.cfg, "case_file")),
                    ("geometry_file", _cfg_str_path(self.cfg, "geometry", "file")),
                    ("restart_file", _cfg_str_path(self.cfg, "solve", "restart_file"))):
                if value:
                    self._snapshot_file_specs_state[label] = value
            self._snapshot_file_specs_state.update(_snapshot_file_specs(self._snapshot_files_arg))
            self._snapshot_metadata_runtime = dict(self._snapshot_metadata_arg)
            self._snapshot_initialized = True
            self._write_config_snapshot_locked()
            return True
        except Exception as exc:  # noqa: BLE001 - snapshot is best-effort
            self._snapshot_initialized = False
            self._note_error(f"resolved config snapshot skipped: {type(exc).__name__}: {exc}")
            return False

    def _write_config_snapshot_locked(
            self, *, extra_files: Any = None,
            extra_metadata: Optional[Mapping[str, Any]] = None,
            readback_update: Optional[Mapping[str, Any]] = None,
            replace_readback: bool = False) -> Optional[Dict[str, Any]]:
        if not self._snapshot_initialized or self.config_snapshot_path is None \
                or self._snapshot_plain_config is None:
            return None
        try:
            from cfdautopipe import transient_guard as tg
            if self._snapshot_created_at is None:
                self._snapshot_created_at = _now_iso()
            if replace_readback:
                self._snapshot_readback = {}
            if isinstance(readback_update, Mapping):
                self._snapshot_readback.update(_jsonable(dict(readback_update)))
            if extra_files is not None:
                self._snapshot_file_specs_state.update(_snapshot_file_specs(extra_files))
            if isinstance(extra_metadata, Mapping):
                self._snapshot_metadata_runtime.update(_jsonable(dict(extra_metadata)))
            meta: Dict[str, Any] = {
                "lifecycle_schema": LIFECYCLE_SCHEMA,
                "run_id": self.run_id,
                "job_id": self.job_id,
                "name": self.name,
                "project": self.project_name,
                "run_dir": str(self.run_dir) if self.run_dir is not None else None,
                "resolved_config_yaml": RESOLVED_YAML_NAME,
                "resolved_config_provenance": RESOLVED_PROVENANCE_NAME,
            }
            meta.update(self._snapshot_resolution_meta)
            meta.update(_jsonable(self._snapshot_metadata_runtime))
            meta["updated_at"] = _now_iso()
            tg.write_resolved_config_snapshot(
                self.config_snapshot_path, self._snapshot_plain_config,
                readback=dict(self._snapshot_readback) if self._snapshot_readback else None,
                files=dict(self._snapshot_file_specs_state),
                metadata=meta, timestamp=self._snapshot_created_at)
            self.resolved_snapshot = _read_json(self.config_snapshot_path)
            return self.resolved_snapshot
        except Exception as exc:  # noqa: BLE001 - never break the run
            self._note_error(f"config snapshot write skipped: {type(exc).__name__}: {exc}")
            return None

    def refresh_resolved_snapshot(self, *, readback: Optional[Mapping[str, Any]] = None,
                                  files: Any = None,
                                  metadata: Optional[Mapping[str, Any]] = None,
                                  replace_readback: bool = False) -> Optional[Dict[str, Any]]:
        """Merge runtime read-back references/files into ``config_snapshot.json``.

        Called by runners when real setup read-back or result artifacts appear
        (also called automatically at finish for the terminal files/status).
        """
        with self._lock:
            if not self._snapshot_initialized and self._started:
                self._prepare_resolved_snapshot_locked()
            if not self._snapshot_initialized:
                return None
            return self._write_config_snapshot_locked(
                extra_files=files, extra_metadata=metadata,
                readback_update=readback, replace_readback=replace_readback)

    # ---- start -------------------------------------------------------------
    def start(self) -> "RunLifecycle":
        """Register the run (project run dir, run.json=running, live job store)."""
        with self._lock:
            if self._started:
                return self
            self._resolve_locations()
            assert self.run_dir is not None
            self._started = True
            self._started_mono = time.monotonic()
            self.started_at = _now_iso()
            self.status = "running"
            log = self.log_path
            assert log is not None
            if self.attach_log:
                try:
                    attached = run_common.ensure_run_logfile(log.parent, log.stem)
                    self._log_attached = bool(attached)
                except Exception as exc:  # noqa: BLE001
                    self._note_error(f"logfile attach skipped: {type(exc).__name__}: {exc}")
            if self.job_id is None:
                self.job_id = JP.new_job_id("run")
            elif not JP.validate_job_id(self.job_id):
                raise ValueError(f"invalid job_id: {self.job_id!r}")
            self.resolved_config_path = self.run_dir / RESOLVED_YAML_NAME
            self.resolved_provenance_path = self.run_dir / RESOLVED_PROVENANCE_NAME
            self.config_snapshot_path = self.run_dir / CONFIG_SNAPSHOT_NAME
            self._prepare_resolved_snapshot_locked()

            initial_run = {
                "schema": LIFECYCLE_SCHEMA,
                "status": "running",
                "job_status": "running",
                "name": self.name,
                "run_id": self.run_id,
                "job_id": self.job_id,
                "project": self.project_name,
                "project_dir": str(self.project_dir) if self.project_dir else None,
                "run_dir": str(self.run_dir),
                "pid": os.getpid(),
                "started": self.started_at,
                "started_at": self.started_at,
                "updated": self.started_at,
                "out_dir": str(self.run_dir),
                "log": str(log),
                "events": str(self.events_path),
                "resolved_config": (str(self.resolved_config_path)
                                    if self.resolved_config_path.is_file() else None),
                "config_provenance": (str(self.resolved_provenance_path)
                                      if self.resolved_provenance_path.is_file() else None),
                "config_snapshot": (str(self.config_snapshot_path)
                                    if self.config_snapshot_path.is_file() else None),
                "stage": "plan",
                "command": self.command or None,
            }
            self._update_run_json(**{k: v for k, v in initial_run.items() if v is not None})
            if self.command:
                self._update_run_json(command=self.command)
            self.current_stage = "plan"
            self._stage_started_mono = time.monotonic()
            self._stage_progress = _clean_progress({"kind": "indeterminate", "message": _STAGE_MESSAGES["plan"]})
            self._event({
                "event": "run_start", "name": self.name,
                "case_file": getattr(self.cfg, "case_file", None) if self.cfg is not None else None,
                "geometry": (getattr(getattr(self.cfg, "geometry", None), "file", None)
                             if self.cfg is not None else None),
                "run_dir": str(self.run_dir), "log": str(log),
                "project": self.project_name, "started_at": self.started_at,
            })
            self._event({"event": "status", "message": _STAGE_MESSAGES["plan"]})
            self._open_job_store()
            self._safe_writer("job_created", status="running", ts=self.started_at)
            self._safe_writer("status_changed", "running", stage="plan", ts=self.started_at)
            self._safe_writer("stage_started", "plan",
                              progress={"kind": "indeterminate", "message": _STAGE_MESSAGES["plan"]},
                              message=_STAGE_MESSAGES["plan"], ts=self.started_at)
            self._safe_writer("heartbeat", ts=self.started_at)
            self._start_thread_locked()
            return self

    def _open_job_store(self) -> None:
        try:
            data_root = self.data_root or centralized_data_root(REPO_ROOT)
            store_dir = self.job_store_dir if self.job_store_dir is not None else None
            out_abs = self.run_dir.resolve() if self.run_dir is not None else None
            trial_ref: Optional[str] = None
            if out_abs is not None:
                try:
                    trial_ref = out_abs.relative_to(Path(data_root).resolve()).as_posix()
                except ValueError:
                    trial_ref = None
            max_iter = self._max_iterations_arg
            if max_iter is None and self.cfg is not None:
                max_iter = _int_or_none(getattr(getattr(self.cfg, "solve", None),
                                                "max_iterations", None))
            if max_iter is not None and max_iter <= 0:
                max_iter = None
            dimension = str(getattr(self.cfg, "dimension", "") or "") if self.cfg is not None else ""
            time_model = (str(getattr(getattr(self.cfg, "fluid", None), "time", "") or "")
                          if self.cfg is not None else "")
            case_file = str(getattr(self.cfg, "case_file", "") or "") if self.cfg is not None else ""
            approval = dict(self.approval) if self.approval else {"required": False}
            meta: Dict[str, Any] = {
                "job_id": self.job_id,
                "study_id": (self.project_name or self.name)[:160],
                "route": "B",
                "study_title": str(self.title or self.name)[:300],
                "goal_summary": str(self.goal or (
                    f"运行生命周期包装：{self.name}（{dimension or 'n/a'} · {time_model or 'n/a'}"
                    + (f" · max_iterations={max_iter}" if max_iter else "") + "）；只展示真实上报过程") )[:1000],
                "case_id": self.name[:160],
                "case_label": self.name[:240],
                "case_index": 1,
                "case_total": 1,
                "mesh": {"label": Path(case_file).name if case_file else None},
                "owner_label": self.owner_label,
                "approval": approval,
                "budget_summary": {"max_iterations": max_iter, "dimension": dimension,
                                   "time": time_model, "budget_is_convergence_target": False},
                "heartbeat_interval_s": self.heartbeat_interval_s,
                "stale_after_s": self.stale_after_s,
                "on_case_failure": "stop_study",
                "report_requested": False,
                "status": "running",
                "initial_status": "running",
                "started_at": self.started_at,
                "limitations": [
                    "custom/manual runner lifecycle; shows only reported milestones and real samples",
                    "no ETA, interpolated points, fake progress or convergence claim",
                ],
                "log_ref": self.log_path.name if self.log_path is not None else None,
            }
            if trial_ref:
                meta["trial_output_ref"] = trial_ref
            meta = {k: v for k, v in meta.items() if v is not None}
            self._writer_meta = _jsonable(meta)
            self._writer = JP.ProgressWriter(
                store_dir=(Path(store_dir).resolve() if store_dir is not None else None),
                meta=self._writer_meta, job_id=self.job_id, strict=False)
            self.writer = self._writer
        except Exception as exc:  # noqa: BLE001 - live store is helpful, never fatal
            self._writer = None
            self.writer = None
            self._note_error(f"job_progress store unavailable: {type(exc).__name__}: {exc}")

    def _start_thread_locked(self) -> None:
        try:
            self._thread = threading.Thread(
                target=self._background_loop,
                name=f"cfa-run-lifecycle-{self.run_id}", daemon=True)
            self._thread.start()
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"heartbeat thread not started: {type(exc).__name__}: {exc}")

    # ---- background heartbeat + force-history watcher ----------------------
    def _background_loop(self) -> None:
        interval = self.heartbeat_interval_s
        next_hb = time.monotonic() + interval
        while not self._stop_evt.is_set():
            wait_s = max(0.01, min(self.poll_interval_s, max(0.01, next_hb - time.monotonic())))
            if self._stop_evt.wait(wait_s):
                break
            try:
                with self._lock:
                    if self._finalized or not self._started:
                        break
                    if self.auto_sync_force_history and self._force_history_path is not None:
                        try:
                            self._sync_force_history_locked()
                        except Exception as exc:  # noqa: BLE001
                            self._note_error(f"force history sync skipped: {type(exc).__name__}: {exc}")
                    if time.monotonic() >= next_hb:
                        self._heartbeat_locked()
                        next_hb = time.monotonic() + interval
            except Exception as exc:  # noqa: BLE001
                self._note_error(f"background tick skipped: {type(exc).__name__}: {exc}")

    def _heartbeat_locked(self) -> str:
        now = _now_iso()
        self._safe_writer("heartbeat", ts=now)
        self._update_run_json(heartbeat_at=now, status="running" if not self._finalized else self.status)
        self._emit_log_tail(force=False)
        return now

    # ---- live API ----------------------------------------------------------
    def stage(self, stage: str, *, message: Optional[str] = None,
              progress: Optional[Mapping[str, Any]] = None) -> str:
        """Switch the current UI stage (canonical id or friendly alias)."""
        with self._lock:
            self._require_running()
            target = _normalise_stage(stage, fallback="setup") or "setup"
            now = _now_iso()
            msg = str(message) if message else _STAGE_MESSAGES.get(target, target)
            if target != self.current_stage:
                self._sync_force_history_safe()
                if self.current_stage:
                    started = self._stage_started_mono
                    dur = round(max(0.0, time.monotonic() - started), 3) if started else None
                    self._safe_writer("stage_finished", self.current_stage, status="done",
                                      duration_s=dur, ts=now)
                self.current_stage = target
                self._stage_started_mono = time.monotonic()
                prog = _clean_progress(progress if progress is not None else
                                       {"kind": "indeterminate", "message": msg})
                if progress is None:
                    prog["message"] = prog.get("message") or msg
                self._stage_progress = prog
                self._safe_writer("stage_started", target, progress=prog, message=msg, ts=now)
                self._event({"event": "status", "message": msg, "stage": target})
            else:
                prog = _clean_progress(progress if progress is not None else
                                       {"kind": "indeterminate", "message": msg})
                self._stage_progress = prog
                self._safe_writer("stage_progress", target, progress=prog, message=msg, ts=now)
            self._update_run_json(stage=target, stage_message=msg,
                                  progress=self._progress_fields())
            self._emit_log_tail(force=False)
            return target

    def progress(self, done: Any = None, total: Any = None, *,
                 stage: Optional[str] = None, message: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Report real iteration progress; never fabricates a percentage/ETA."""
        with self._lock:
            self._require_running()
            if stage is not None and _normalise_stage(stage) != self.current_stage:
                self.stage(stage, message=message)
            current = self.current_stage or "iterate"
            if not self.current_stage:
                self.current_stage = current
                self._stage_started_mono = time.monotonic()
                self._safe_writer("stage_started", current,
                                  progress={"kind": "indeterminate", "message": message or current},
                                  message=message or current, ts=_now_iso())
            d = _int_or_none(done)
            t = _int_or_none(total)
            if t is not None and t <= 0:
                t = None
            if d is not None and d > self._iterations_max:
                self._iterations_max = d
            msg = str(message) if message is not None else str((self._stage_progress or {}).get("message") or "")
            if d is not None and t is not None:
                prog = {"kind": "determinate", "current": d, "target": t,
                        "unit": "iterations", "message": msg or f"{d}/{t} iterations"}
            else:
                prog = {"kind": "indeterminate",
                        "message": msg or (f"{d} iterations" if d is not None else "running")}
            self._stage_progress = _clean_progress(prog)
            self._latest_progress = {"done": d, "total": t,
                                     "percent": (round(100.0 * d / t, 1) if d is not None and t else None),
                                     "stage": current, "message": msg}
            now = _now_iso()
            self._safe_writer("stage_progress", current, progress=self._stage_progress, ts=now)
            if d is not None and t is not None:
                self._event({"event": "progress", "done": d, "total": t, "stage": current})
            self._update_run_json(stage=current, progress=self._progress_fields(),
                                  iteration=d if d is not None else self._iterations_max or None,
                                  progress_message=msg or None)
            if self.auto_sync_force_history:
                self._sync_force_history_safe()
            return dict(self._latest_progress)

    def _progress_fields(self) -> Dict[str, Any]:
        cur = self._stage_progress if isinstance(self._stage_progress, Mapping) else {}
        return {
            "kind": cur.get("kind"), "current": cur.get("current"),
            "target": cur.get("target"), "unit": cur.get("unit"),
            "percent": cur.get("percent"), "message": cur.get("message"),
        }

    def residuals(self, iteration: Any, values: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Report real per-equation residuals at one iteration (no padding)."""
        with self._lock:
            self._require_running()
            cleaned = _clean_residuals(values)
            if not cleaned:
                return None
            it = _int_or_none(iteration)
            if it is not None and it > self._iterations_max:
                self._iterations_max = it
            now = _now_iso()
            scalars = {eq: v for eq, v in cleaned.items() if not isinstance(v, list)}
            batches = {eq: v for eq, v in cleaned.items() if isinstance(v, list)}
            last_event = None
            if scalars:
                last_event = self._safe_writer("sample_batch", residuals=scalars,
                                               iteration=it, ts=now)
            for eq, seq in batches.items():
                base = (it - len(seq) + 1) if it is not None else None
                ev = self._safe_writer("sample_batch", residuals={eq: seq},
                                       iteration=base, ts=now)
                last_event = ev or last_event
            for eq, v in cleaned.items():
                self._latest_residuals[eq] = v[-1] if isinstance(v, list) else float(v)
            self._update_run_json(iteration=it if it is not None else self._iterations_max or None,
                                  latest_residuals=dict(self._latest_residuals),
                                  residuals_updated_at=now)
            return _jsonable({"iteration": it, "residuals": cleaned})  # type: ignore[return-value]

    def forces(self, values: Optional[Mapping[str, Any]] = None, *,
               iteration: Any = None, time_s: Any = None, **extra: Any) -> Optional[Dict[str, Any]]:
        """Report one real force/coefficient sample (CL/CD/Fx/Fy/...)."""
        with self._lock:
            self._require_running()
            merged: Dict[str, Any] = {}
            if isinstance(values, Mapping):
                merged.update(values)
            merged.update(extra)
            payload = _force_payload(merged, iteration=iteration, time_s=time_s)
            if not any(k in payload for k in _FORCE_KEYS.values()) and \
                    not any(k in payload for k in _VECTOR_KEYS):
                return None
            return self._emit_force_sample_locked(payload, iteration=iteration, ts=_now_iso())

    # Backwards/ergonomically friendly alias
    force_sample = forces

    def _emit_force_sample_locked(self, payload: Mapping[str, Any], *,
                                  iteration: Any = None, ts: Optional[str] = None) -> Optional[Dict[str, Any]]:
        it = _int_or_none(iteration)
        if it is not None and it > self._iterations_max:
            self._iterations_max = it
        now = ts or _now_iso()
        event = self._safe_writer("sample_batch", forces=dict(payload), iteration=it, ts=now)
        self._last_forces = dict(payload)
        self._update_run_json(iteration=it if it is not None else self._iterations_max or None,
                              latest_forces=dict(payload), forces_updated_at=now)
        return event

    def step(self, tool: str, result: Optional[Mapping[str, Any]] = None, *,
             args: Optional[Mapping[str, Any]] = None) -> None:
        """Optional step event in the same shape as ``service.execute``."""
        with self._lock:
            if not self._started or self._finalized:
                return
            r = result if isinstance(result, Mapping) else {}
            self._event({
                "event": "step", "tool": str(tool),
                "args": _jsonable(args) if args is not None else None,
                "ok": r.get("ok"), "status": r.get("status"),
                "error": str(r.get("error", ""))[:300],
            })

    def note(self, message: Any, *, stage: Optional[str] = None) -> None:
        """Human status message (NiceGUI ``status`` event + live stage message)."""
        with self._lock:
            self._require_running()
            text = str(message)[:300]
            cur = self.current_stage or "plan"
            if stage is not None and _normalise_stage(stage) != self.current_stage:
                self.stage(stage, message=text)
                return
            self._event({"event": "status", "message": text, "stage": cur})
            prog = dict(self._stage_progress or {})
            if prog.get("kind") in ("determinate", "indeterminate"):
                prog["message"] = text
                self._stage_progress = _clean_progress(prog)
                self._safe_writer("stage_progress", cur, progress=self._stage_progress, ts=_now_iso())
            self._update_run_json(stage=cur, stage_message=text)

    def heartbeat(self) -> str:
        """Write one heartbeat immediately (the background thread does this too)."""
        with self._lock:
            if not self._started or self._finalized:
                return _now_iso()
            return self._heartbeat_locked()

    def watch_force_history(self, path: str | Path) -> Path:
        with self._lock:
            resolved = Path(path).expanduser().resolve()
            self._force_history_arg = resolved
            self._force_history_path = resolved
            self._tailer.reset(resolved)
            return resolved

    def sync_force_history(self, path: str | Path | None = None) -> int:
        """Project only NEW real rows from force_history JSON into live samples.

        Supports the existing generic shape ``{"history":[{step,CD,CL,...}]}``
        and the chunk shape used by custom transient scripts
        ``{"chunks":[{iteration, forces:{cd,cl,...}, residuals_last:{...}}]}``
        (also ``rows``/``samples``).  Returns the number of emitted samples.
        """
        with self._lock:
            if not self._started or self._finalized:
                return 0
            if path is not None:
                self.watch_force_history(path)
            return self._sync_force_history_locked()

    def _sync_force_history_safe(self) -> None:
        if not self.auto_sync_force_history or self._force_history_path is None:
            return
        try:
            self._sync_force_history_locked()
        except Exception as exc:  # noqa: BLE001
            self._note_error(f"force history sync skipped: {type(exc).__name__}: {exc}")

    def _sync_force_history_locked(self) -> int:
        path = self._resolve_force_history_path_locked()
        if path is None or self._finalized:
            return 0
        rows, _total = self._tailer.read_new(path)
        if not rows:
            return 0
        emitted = 0
        now = _now_iso()
        for row in rows:
            it = _iteration_from_row(row)
            residual_map = _residual_map_from_row(row)
            force_map = _force_map_from_row(row, it)
            if force_map and force_map.get("forces_complete") is not False:
                self._safe_writer("sample_batch", forces=force_map, iteration=it, ts=now)
                self._last_forces = dict(force_map)
                emitted += 1
            if residual_map:
                scalars = {eq: v for eq, v in residual_map.items() if not isinstance(v, list)}
                batches = {eq: v for eq, v in residual_map.items() if isinstance(v, list)}
                if scalars:
                    self._safe_writer("sample_batch", residuals=scalars, iteration=it, ts=now)
                for eq, seq in batches.items():
                    self._safe_writer("sample_batch", residuals={eq: seq}, iteration=it, ts=now)
                for eq, v in residual_map.items():
                    self._latest_residuals[eq] = v[-1] if isinstance(v, list) else float(v)
                emitted += 1
            if it is not None and it > self._iterations_max:
                self._iterations_max = it
        if emitted:
            updates: Dict[str, Any] = {"iteration": self._iterations_max or None}
            if self._last_forces is not None:
                updates["latest_forces"] = dict(self._last_forces)
                updates["forces_updated_at"] = now
            if self._latest_residuals:
                updates["latest_residuals"] = dict(self._latest_residuals)
                updates["residuals_updated_at"] = now
            self._update_run_json(**updates)
        return emitted

    # ---- finish ------------------------------------------------------------
    def _require_running(self) -> None:
        if not self._started:
            raise RuntimeError("RunLifecycle.start() (or the context manager) must be used first")
        if self._finalized:
            raise RuntimeError("RunLifecycle is already finalized")

    def succeed(self, result: Optional[Mapping[str, Any]] = None, **fields: Any) -> Dict[str, Any]:
        merged: Dict[str, Any] = dict(result) if isinstance(result, Mapping) else {}
        merged.update(fields)
        return self.finish(merged, status="completed")

    def fail(self, error: Any = None, result: Optional[Mapping[str, Any]] = None,
             **fields: Any) -> Dict[str, Any]:
        merged: Dict[str, Any] = dict(result) if isinstance(result, Mapping) else {}
        merged.update(fields)
        if error is None:
            error = merged.get("error") or merged.get("message") or "run failed"
        if isinstance(error, BaseException):
            merged.setdefault("error_type", type(error).__name__)
            error = f"{type(error).__name__}: {error}"
        return self.finish(merged, status="failed", error=str(error))

    def cancel(self, reason: Any = None, result: Optional[Mapping[str, Any]] = None,
               **fields: Any) -> Dict[str, Any]:
        merged: Dict[str, Any] = dict(result) if isinstance(result, Mapping) else {}
        merged.update(fields)
        text = str(reason) if reason else str(merged.get("reason") or "cancelled")
        return self.finish(merged, status="cancelled", error=text)

    def capture_field_slices(self, sess: Any, *, step: Any = None,
                             time_s: Any = None, iteration: Any = None,
                             sampler: Optional[Callable[..., Dict[str, Any]]] = None,
                             ) -> Dict[str, Any]:
        """Best-effort default speed/pressure slice capture for this run.

        Call this while the live Fluent session is still open (before
        ``sess.exit()`` / ``procguard.GUARD.close(sess)``).  Writes
        ``<run_dir>/<name>_field_slices.json`` plus PNGs, records the summary
        and files for ``finish``/``succeed``, and never raises for sampling
        failures (they are recorded as ``status='unavailable'`` + errors).
        STAR-CCM+ runners do not call this: ``finish`` publishes an explicit
        ``not_sampled`` / ``unsupported_starccm_field_slices`` marker instead.
        """
        from types import SimpleNamespace

        from cfdautopipe import field_slices as FS

        out_dir = (self.run_dir if self.run_dir is not None
                   else Path(str(getattr(self.cfg, "output_dir", ".") or ".")))
        cfg_obj = self.cfg
        if cfg_obj is None:
            cfg_obj = SimpleNamespace(name=self.name or "run", dimension="3d",
                                      output_dir=str(out_dir), results=None)
        driver = field_slices_driver_name(cfg_obj)
        try:
            payload = FS.capture_runner_field_slices(
                cfg_obj, sess, out_dir, step=step, time_s=time_s,
                iteration=iteration, sampler=sampler)
            summary = dict(payload.get("summary") or {})
            summary.setdefault("driver", driver)
            files = list(dict.fromkeys(str(p) for p in (payload.get("files") or []) if p))
            with self._lock:
                self._field_slices_summary = summary
                self._field_slices_files = files
                self._field_slices_captured = True
            return summary
        except Exception as exc:  # noqa: BLE001 - capture must never fail a run
            summary = FS.not_sampled_summary(
                driver, "unavailable:runner_capture_error",
                dimension=str(getattr(cfg_obj, "dimension", "3d") or "3d"))
            summary["status"] = "unavailable"
            summary["policy"] = "unavailable"
            summary["errors"] = [{"stage": "runner_adapter",
                                  "error": f"{type(exc).__name__}: {exc}"[:300]}]
            with self._lock:
                self._field_slices_summary = summary
                self._field_slices_files = []
                self._field_slices_captured = True
            return summary

    def finish(self, result: Optional[Mapping[str, Any]] = None, *,
               status: Optional[str] = None, error: Optional[str] = None) -> Dict[str, Any]:
        """Finalize exactly once (files, approval-independent registration)."""
        # Stop/join the background thread *before* taking the lock: holding the
        # lock while joining could make the heartbeat thread wait on us for the
        # whole join timeout.
        if self._started and not self._finalized:
            self._stop_evt.set()
            thread = self._thread
            if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                try:
                    thread.join(timeout=2.0)
                except Exception:  # noqa: BLE001
                    pass
        with self._lock:
            if self._finalized and self.final_result is not None:
                return self.final_result
            if not self._started:
                self.start()
                self._stop_evt.set()
                thread = self._thread
                if thread is not None and thread.is_alive() and thread is not threading.current_thread():
                    try:
                        thread.join(timeout=2.0)
                    except Exception:  # noqa: BLE001
                        pass
            assert self.run_dir is not None
            now = _now_iso()
            finished_mono = time.monotonic()
            elapsed = round(max(0.0, finished_mono - (self._started_mono or finished_mono)), 3)
            raw = dict(self.result) if isinstance(self.result, Mapping) else {}
            if isinstance(result, Mapping):
                raw.update(result)
            if isinstance(error, str) and error and not raw.get("error"):
                raw["error"] = error
            if status is None and error and raw.get("success") is not True:
                status = "failed"
            field_slices_publish: Optional[Dict[str, Any]] = None
            try:
                from cfdautopipe import field_slices as FS

                explicit = raw.get("field_slices")
                if isinstance(explicit, Mapping):
                    fs_summary = dict(explicit)
                elif isinstance(self._field_slices_summary, Mapping):
                    fs_summary = dict(self._field_slices_summary)
                else:
                    solver_name = str(getattr(self.cfg, "solver", "fluent")
                                      or "fluent").strip().lower()
                    dim = str(getattr(self.cfg, "dimension", "3d") or "3d")
                    driver = field_slices_driver_name(self.cfg)
                    if solver_name.startswith("starccm") or solver_name in (
                            "star-ccm", "star-ccm+"):
                        fs_summary = FS.not_sampled_summary(
                            driver, "unsupported_starccm_field_slices",
                            dimension=dim, supported=False)
                    else:
                        fs_summary = FS.not_sampled_summary(
                            driver, "runner_did_not_capture_field_slices",
                            dimension=dim, supported=True)
                raw["field_slices"] = fs_summary
                if self._field_slices_files:
                    fl_raw = raw.get("files") if isinstance(raw.get("files"), (list, tuple)) else []
                    raw["files"] = list(dict.fromkeys(
                        [str(x) for x in fl_raw if x] + list(self._field_slices_files)))
                field_slices_publish = fs_summary
            except Exception as exc:  # noqa: BLE001
                self._note_error(f"field slices finalize skipped: {type(exc).__name__}: {exc}")
            outcome = self._resolve_status(raw, status)
            success = outcome == "completed"
            last_stage = (self.current_stage
                          or _normalise_stage(raw.get("stage"), fallback="iterate")
                          or "iterate")
            # Flush any remaining real force-history rows before the terminal event.
            try:
                self._sync_force_history_locked()
            except Exception:  # noqa: BLE001
                pass
            if self.current_stage:
                try:
                    self._safe_writer("stage_finished", self.current_stage,
                                      status="done" if success else "failed",
                                      duration_s=(round(max(0.0, finished_mono - self._stage_started_mono), 3)
                                                  if self._stage_started_mono else None),
                                      message=("run finished" if success else (str(error or raw.get("message") or "run failed")[:400])),
                                      ts=now)
                except Exception:  # noqa: BLE001
                    pass
                self.current_stage = None
            reason = ""
            if not success:
                reason = str(error or raw.get("error") or raw.get("message") or
                             ("run cancelled" if outcome == "cancelled" else "run failed"))[:2000]
            final: Dict[str, Any] = _jsonable(raw)
            final.update({
                "schema_version": final.get("schema_version") or "1.0",
                "run_id": self.run_id,
                "job_id": self.job_id,
                "name": final.get("name") or self.name,
                "status": outcome,
                "success": success,
                "started_at": final.get("started_at") or self.started_at,
                "finished_at": now,
                "elapsed_s": elapsed,
                "message": final.get("message") or (reason or ("run completed" if success else outcome)),
                "iterations": final.get("iterations") if final.get("iterations") is not None
                else (self._iterations_max or None),
                "run_dir": str(self.run_dir),
                "log_path": str(self.log_path) if self.log_path else None,
                "events_path": str(self.events_path) if self.events_path else None,
            })
            if not success:
                final["error"] = reason
                final["success"] = False
                if outcome == "cancelled":
                    final.setdefault("reason", reason)
            else:
                final.pop("error", None)
            for k in ("log_path", "events_path"):
                if final.get(k) is None:
                    final.pop(k, None)
            files_raw = final.get("files")
            files: List[str] = []
            if isinstance(files_raw, (list, tuple)):
                for f in files_raw:
                    if f is None:
                        continue
                    s = str(f)
                    if s and s not in files:
                        files.append(s)
            final["files"] = files

            # Write final result files atomically (both the rich result and the
            # CLI/WebUI-compatible "<name>.result.json" summary).
            result_ok = True
            try:
                _atomic_write_json(self.run_dir / "result.json", final)
                summary = self._summary_payload(final)
                _atomic_write_json(self.run_dir / f"{self.name}.result.json", summary)
            except Exception as exc:  # noqa: BLE001
                result_ok = False
                self._note_error(f"result.json write failed: {type(exc).__name__}: {exc}")
            self._emit_log_tail(force=True)

            # Warnings from the caller's final payload (same codes as the generic adapter).
            if success:
                for key, code in (("mesh_warnings", "RUN_MESH_WARNING"),
                                  ("config_warnings", "RUN_CONFIG_WARNING"),
                                  ("contour_failures", "RUN_CONTOUR_FAILURE"),
                                  ("summary_warnings", "RUN_SUMMARY_WARNING")):
                    raw_w = raw.get(key)
                    if not isinstance(raw_w, (list, tuple)):
                        continue
                    emitted = 0
                    for item in raw_w:
                        if emitted >= 10:
                            break
                        text = (item.get("message") if isinstance(item, Mapping) and item.get("message")
                                else str(item or ""))
                        text = str(text).strip()
                        if not text:
                            continue
                        self._safe_writer("warning", code, text[:600], ts=now)
                        emitted += 1

            artifacts = self._collect_artifacts(final)
            if isinstance(field_slices_publish, Mapping):
                try:
                    from cfdautopipe.field_slices import publish_slices_to_writer

                    publish_slices_to_writer(self._writer, self.run_dir,
                                             field_slices_publish, ts=now)
                except Exception as exc:  # noqa: BLE001
                    self._note_error(f"field slices progress publish skipped: {type(exc).__name__}: {exc}")
            if success:
                converged = final.get("converged") is True
                self._safe_writer(
                    "job_finished", "completed",
                    outcome={"grade": "converged_unvalidated" if converged else "unconverged",
                             "convergence_claimed": converged,
                             "verification_level": "CUSTOM_RUN_LIFECYCLE"},
                    iterations_completed=(_int_or_none(final.get("iterations"))
                                          if _int_or_none(final.get("iterations")) else None),
                    elapsed_s=elapsed, finished_at=now, ts=now,
                    artifacts=artifacts,
                    cleanup=(raw.get("cleanup") if isinstance(raw.get("cleanup"), Mapping) else None))
            else:
                code = str(raw.get("error_code") or raw.get("code") or
                           ("CANCELLED" if outcome == "cancelled" else "RUN_FAILED"))[:120]
                stage = last_stage
                self._safe_writer("error", code, reason[:600], stage=stage, ts=now)
                err_fields = {
                    "code": code, "what_happened": reason[:600],
                    "raw_message_sanitized": reason[:600], "stage": stage,
                    "technical_stage": stage, "summary_key": "error.generic",
                }
                self._safe_writer(
                    "job_finished", "cancelled" if outcome == "cancelled" else "failed",
                    outcome={"grade": "none", "convergence_claimed": False,
                             "verification_level": "CUSTOM_RUN_LIFECYCLE"},
                    error=err_fields,
                    iterations_completed=(_int_or_none(final.get("iterations"))
                                          if _int_or_none(final.get("iterations")) else None),
                    elapsed_s=elapsed, finished_at=now, ts=now,
                    artifacts=artifacts)

            # Memory registry (append-only; existing entries untouched).
            registered = False
            if (self.register_memory and self.cfg is not None and result_ok
                    and (success or outcome == "failed" or self.register_cancelled)):
                try:
                    report = {
                        "success": success,
                        "message": final.get("message") or "",
                        "CL": final.get("CL"), "CD": final.get("CD"),
                        "net_total": final.get("net_total"),
                        "files": files,
                        "mesh_warnings": raw.get("mesh_warnings") or [],
                        "config_warnings": raw.get("config_warnings") or [],
                        "summary_warnings": raw.get("summary_warnings") or [],
                        "contour_failures": raw.get("contour_failures") or [],
                        "status": outcome, "run_id": self.run_id, "job_id": self.job_id,
                    }
                    forces_for_mem = {k: final.get(k) for k in
                                      ("CL", "CD", "net_total", "CL_pressure", "CD_pressure",
                                       "CL_viscous", "CD_viscous") if final.get(k) is not None}
                    memory.record_run(self.cfg, report, forces_for_mem or None,
                                      db_path=self.registry_path)
                    registered = True
                except Exception as exc:  # noqa: BLE001 - registration must not kill completion
                    self._note_error(f"memory registration skipped: {type(exc).__name__}: {exc}")

            # Final run.json update (external vocabulary: running/done/failed/cancelled).
            ui_status = {"completed": "done", "failed": "failed", "cancelled": "cancelled"}[outcome]
            exit_code = 0 if success else (130 if outcome == "cancelled" else 1)
            if isinstance(raw.get("exit_code"), int) and not isinstance(raw.get("exit_code"), bool) \
                    and not success:
                exit_code = int(raw["exit_code"])
            result_view = {
                "CL": final.get("CL"), "CD": final.get("CD"),
                "converged": final.get("converged"),
                "iterations": final.get("iterations"),
                "max_iterations": final.get("max_iterations"),
                "forces_complete": final.get("forces_complete"),
                "success": success, "status": outcome,
            }
            self._update_run_json(
                status=ui_status, finished=now, finished_at=now, exit_code=exit_code,
                elapsed_s=elapsed, stage=last_stage, out_dir=str(self.run_dir),
                job_status=outcome,
                job_id=self.job_id, run_id=self.run_id,
                log=str(self.log_path) if self.log_path else None,
                events=str(self.events_path) if self.events_path else None,
                result={k: v for k, v in result_view.items() if v is not None},
                message=final.get("message"), error=final.get("error"),
                files=files, registered=registered, result_file="result.json",
            )
            # Final resolved-config snapshot update: terminal refs + result files.
            try:
                snap_extra: Dict[str, Any] = {}
                for label, cand in (
                        ("result_json", self.run_dir / "result.json"),
                        ("named_result_json", self.run_dir / f"{self.name}.result.json"),
                        ("run_json", self.run_dir / "run.json"),
                        ("log", self.log_path),
                        ("events", self.events_path)):
                    if cand is not None and Path(cand).is_file():
                        snap_extra[label] = str(cand)
                self._write_config_snapshot_locked(
                    extra_files=snap_extra,
                    extra_metadata={"terminal_status": outcome, "success": success,
                                    "finished_at": now, "elapsed_s": elapsed})
            except Exception as exc:  # noqa: BLE001
                self._note_error(f"final config snapshot skipped: {type(exc).__name__}: {exc}")
            self._event({
                "event": "run_end", "success": success, "status": outcome,
                "message": final.get("message") if not success else None,
                "finished_at": now,
            })
            self.status = outcome
            self.finished_at = now
            self.final_result = final
            self.result = final
            self._finalized = True
            if self._log_attached and self.log_path is not None:
                try:
                    run_common.close_run_logfile(self.log_path)
                except Exception:  # noqa: BLE001
                    pass
                self._log_attached = False
            return final

    def _resolve_status(self, raw: Mapping[str, Any], explicit: Optional[str]) -> str:
        def norm(st: Any) -> Optional[str]:
            s = str(st or "").strip().lower()
            if s in ("done", "completed", "complete", "success", "succeeded", "ok"):
                return "completed"
            if s in ("failed", "failure", "error", "timeout", "bad_config"):
                return "failed"
            if s in ("cancelled", "canceled", "aborted", "stopped"):
                return "cancelled"
            return None

        if explicit is not None:
            got = norm(explicit)
            if got is None:
                raise ValueError(f"invalid terminal status: {explicit!r}")
            return got
        if raw.get("success") is False:
            rs = norm(raw.get("status"))
            return "cancelled" if rs == "cancelled" else "failed"
        rs = norm(raw.get("status"))
        if raw.get("success") is True:
            return rs if rs == "cancelled" else "completed"
        if rs is not None:
            return rs
        return "completed"

    def _summary_payload(self, final: Mapping[str, Any]) -> Dict[str, Any]:
        max_iter = final.get("max_iterations")
        if max_iter is None and self.cfg is not None:
            max_iter = getattr(getattr(self.cfg, "solve", None), "max_iterations", None)
        out = {
            "name": final.get("name", self.name),
            "success": bool(final.get("success")),
            "status": final.get("status"),
            "message": final.get("message", ""),
            "CL": final.get("CL"),
            "CD": final.get("CD"),
            "forces_complete": final.get("forces_complete"),
            "converged": final.get("converged"),
            "iterations": final.get("iterations"),
            "max_iterations": max_iter,
            "mesh_warnings": list(final.get("mesh_warnings") or []),
            "files": list(final.get("files") or []),
            "run_id": self.run_id,
            "job_id": self.job_id,
            "started_at": final.get("started_at"),
            "finished_at": final.get("finished_at"),
        }
        for key in ("snapshot_path", "snapshot_error", "approval", "error"):
            if final.get(key) is not None:
                out[key] = final.get(key)
        return _jsonable(out)

    def _collect_artifacts(self, final: Mapping[str, Any]) -> List[Dict[str, Any]]:
        assert self.run_dir is not None
        out: List[Dict[str, Any]] = []
        seen: set[str] = set()

        def add(path: Path, aid: Optional[str] = None) -> None:
            entry = _artifact_for_file(path, artifact_id=aid)
            if entry is None:
                return
            key = str(path.resolve()).lower()
            if key in seen:
                return
            seen.add(key)
            out.append(entry)

        if (self.run_dir / "result.json").is_file():
            add(self.run_dir / "result.json", "result")
        if (self.run_dir / f"{self.name}.result.json").is_file():
            add(self.run_dir / f"{self.name}.result.json", "result_summary")
        for raw in final.get("files") or []:
            try:
                add(Path(str(raw)))
            except Exception:  # noqa: BLE001
                continue
        if self.log_path is not None:
            add(self.log_path, "log")
        if self.events_path is not None:
            add(self.events_path, "events")
        for aid, cand in (("config_snapshot", self.config_snapshot_path),
                          ("resolved_config", self.resolved_config_path),
                          ("resolved_provenance", self.resolved_provenance_path)):
            if cand is not None and Path(cand).is_file():
                add(Path(cand), aid)
        return out[:100]

    # ---- context manager ---------------------------------------------------
    def __enter__(self) -> "RunLifecycle":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._finalized:
            return False
        if exc_type is None:
            try:
                self.finish(self.result if isinstance(self.result, Mapping) else None)
            except Exception:  # noqa: BLE001
                pass
            return False
        if issubclass(exc_type, KeyboardInterrupt):
            try:
                self.cancel("KeyboardInterrupt")
            except Exception:  # noqa: BLE001
                pass
            return False
        try:
            self.fail(exc)
        except Exception:  # noqa: BLE001
            pass
        return False


def safe_project_name(project: Any) -> str:
    name = str(project or "").strip()
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or "\x00" in name or name.startswith(".")):
        raise ValueError(f"invalid project name: {project!r}")
    return name


def run_lifecycle(cfg: Any = None, **kwargs: Any) -> RunLifecycle:
    """Convenience factory returning a :class:`RunLifecycle` context manager."""
    return RunLifecycle(cfg, **kwargs)


def wrap_runner(fn: Callable[..., Any], *, lifecycle_kwargs: Optional[Mapping[str, Any]] = None,
                result_key: str = "result") -> Callable[..., Any]:
    """Wrap a custom runner callable with a lifecycle (optional convenience).

    ``lifecycle_kwargs`` may contain static values or callables receiving the
    same ``*args, **kwargs``.  The wrapped callable's return value is recorded
    as the success result; exceptions mark the run failed and are re-raised.
    """
    kw_cfg = dict(lifecycle_kwargs or {})

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        cfg = kwargs.get("cfg", args[0] if args else None)
        resolved: Dict[str, Any] = {}
        for key, val in kw_cfg.items():
            resolved[key] = val(*args, **kwargs) if callable(val) else val
        with RunLifecycle(cfg, **resolved) as run:
            out = fn(*args, **kwargs)
            if isinstance(out, Mapping):
                run.succeed(out)
            else:
                run.succeed({result_key: out} if out is not None else {})
            return out

    return wrapped


__all__ = ["RunLifecycle", "run_lifecycle", "wrap_runner", "VALID_STAGES",
           "DEFAULT_PROJECTS_ROOT", "LIFECYCLE_SCHEMA", "safe_project_name"]
