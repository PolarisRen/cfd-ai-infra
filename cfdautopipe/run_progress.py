"""Best-effort job_progress bridge for the generic ``cfdautopipe run`` path.

The read-only workbench (``/api/jobs`` + "任务与进度" page) reads the generic
job store under ``data/job_progress/<job_id>/{job_meta.json,progress.jsonl}``
through :mod:`cfdautopipe.job_progress`.  This module is a tiny adapter that
lets ``service.execute`` -> ``run_fluent_plan`` write that *same* store via the
existing :class:`ProgressWriter`; it is not a second state system and never
changes solver results.

Truthfulness rules:
* only real runner milestones are recorded: launch, setup/plan step
  completions, iteration count parsed from the Fluent transcript, real
  residual/force samples, real terminal result fields;
* no ETA, no interpolated points and no percentages unless a real budget
  (``solve.max_iterations``) exists;
* terminal outcome mirrors the result: ``converged`` is claimed only when the
  solver result has literal ``converged: true``; failures are ``failed`` with
  ``grade=none``; B1-style diagnostic-only labels are never upgraded;
* every writer call is wrapped so progress I/O can never fail the run.

Store location follows the workbench: ``CFDAUTOPIPE_JOB_STORE_DIR`` if set,
otherwise ``<centralized_data_root>/job_progress``.  To keep offline unit tests
(which run in temp output dirs) from touching the real store, progress is only
enabled when the store override is set or ``output_dir`` is inside the
workspace / centralized data root.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("cfdautopipe.run_progress")

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ITER_STEP_UNIT = "iterations"
_STAGE_MESSAGES = {
    "launch": "launching Fluent solver",
    "mesh_preflight": "loading existing case/mesh",
    "setup": "applying solver setup",
    "initialize": "initializing flow field",
    "iterate": "running bounded iterations",
    "extract": "extracting forces/moments",
    "save": "saving case/data",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _store_for_cfg(cfg: Any) -> Optional[Path]:
    """Return the shared job store, or None when this output is not managed."""
    try:
        from cfdautopipe import job_progress as JP
        from cfdautopipe.paths import centralized_data_root

        data_root = centralized_data_root(_REPO_ROOT).resolve()
        env_store = os.environ.get("CFDAUTOPIPE_JOB_STORE_DIR", "").strip()
        out = Path(str(getattr(cfg, "output_dir", ".") or ".")).resolve()
        if not env_store:
            under_data = False
            try:
                out.relative_to(data_root)
                under_data = True
            except ValueError:
                pass
            if not under_data:
                try:
                    out.relative_to(_REPO_ROOT.resolve())
                    under_data = True
                except ValueError:
                    pass
            if not under_data:
                return None
        return Path(JP.resolve_store_dir(data_root))
    except Exception:  # noqa: BLE001 - progress must never affect the run
        return None


def _stage_for_tool(tool: Any) -> str:
    name = str(tool or "")
    if name in ("read_case", "read_mesh", "mesh.load_existing"):
        return "mesh_preflight"
    if name.startswith("init"):
        return "initialize"
    if name == "iterate":
        return "iterate"
    if name in ("report_forces", "report_moments", "extract_forces", "extract_moments") \
            or name.startswith("extract"):
        return "extract"
    if name.startswith(("write_", "save_")):
        return "save"
    return "setup"


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _residual_sample(series: Any, *, max_points: int = 120) -> tuple[dict[str, list[float]], Optional[int]]:
    """Bounded trailing slice of real residual lists, aligned to iteration index."""
    if not isinstance(series, Mapping):
        return {}, None
    clean: dict[str, list[Any]] = {}
    max_len = 0
    for eq, vals in list(series.items())[:64]:
        if isinstance(vals, (list, tuple)) and vals:
            clean[str(eq)[:80]] = list(vals)
            max_len = max(max_len, len(vals))
    if max_len <= 0:
        return {}, None
    out: dict[str, list[float]] = {}
    start = max(1, max_len - max_points + 1)
    for eq, vals in clean.items():
        # Keep per-equation alignment: pad with the series' own last value only
        # when the equation has fewer points than the longest series is NOT
        # needed; we slice the same global iteration window instead.
        offset = max_len - len(vals)
        lo = start - offset - 1
        if lo < 0:
            lo = 0
        picked: list[float] = []
        for v in vals[lo:]:
            f = _finite(v)
            if f is not None and f >= 0:
                picked.append(f)
        if picked:
            out[eq] = picked
    return out, start if out else None


def _force_sample(data: Any) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key in ("CL", "CD", "CD_pressure", "CD_viscous", "CL_pressure",
                "CL_viscous", "Fx", "Fy", "net_total", "net_pressure",
                "net_viscous", "forces_complete", "reference", "time_s", "step"):
        if key not in data:
            continue
        val = data[key]
        if isinstance(val, (bool, int, float, str, dict, list)) or val is None:
            out[key] = val
    return out


class GenericRunProgress:
    """Thread-safe, best-effort ProgressWriter adapter for one generic run.

    Usage inside ``run_fluent_plan``::

        progress = GenericRunProgress(cfg, started_at=_started_at, t0_mono=_t0)
        progress.session_launched()             # after launch_fluent returns
        progress.on_iteration(done, total)      # real parsed iteration count
        progress.on_step(step_dict, res_dict)   # from apply_plan on_step
        progress.finalize(final_result)         # in finally (always)

    All methods swallow errors; ``progress.writer is None`` when disabled.
    """

    def __init__(self, cfg: Any, *, started_at: Optional[str] = None,
                 t0_mono: Optional[float] = None,
                 job_id: Optional[str] = None,
                 store_dir: Optional[str | Path] = None,
                 heartbeat_interval_s: float = 10.0):
        self.writer: Any = None
        self.job_id: Optional[str] = None
        self._cfg = cfg
        self._lock = threading.RLock()
        self._finished = False
        self._started = False
        self._stage: Optional[str] = None
        self._last_failed_stage: Optional[str] = None
        self._iterations_done = 0
        self._total_steps: Optional[int] = None
        self._residual_index_offset = 0
        self._started_at = started_at or _now_iso()
        self._t0 = t0_mono if t0_mono is not None else time.monotonic()
        self._hb_stop = threading.Event()
        self._hb_thread: Optional[threading.Thread] = None
        self._force_history_path: Optional[Path] = None
        self._force_history_seen = 0
        self._force_history_emitted = 0
        self._force_history_last_sync = 0.0
        self._field_history_path: Optional[Path] = None
        self._field_history_seen_rows = 0
        self._field_history_seen_errors = 0
        self._field_history_last_sync = 0.0
        self._field_history_meta_sent = False
        try:
            _out = Path(str(getattr(cfg, "output_dir", "") or "")).resolve()
            _name = str(getattr(cfg, "name", "") or "")
            if _name:
                self._force_history_path = _out / f"{_name}_force_history.json"
                self._field_history_path = _out / f"{_name}_field_history.json"
        except Exception as exc:  # noqa: BLE001
            logger.debug("force_history path unavailable: %s", exc)
        try:
            interval = _finite(heartbeat_interval_s)
            self._heartbeat_interval_s = float(interval) if interval and interval > 0 else 10.0
            # Optional batch context attached by cfdautopipe.batch_run to the
            # same cfg object (never a solver input): study_id, case_index /
            # case_total, approval evidence, per-case summaries and the batch
            # job store.  Absent for ordinary single runs -> old fields kept.
            batch_ctx = getattr(cfg, "_batch_progress", None)
            if not isinstance(batch_ctx, Mapping):
                batch_ctx = {}
            ctx_store = batch_ctx.get("store_dir")
            if ctx_store:
                store = Path(str(ctx_store))
            else:
                store = Path(store_dir) if store_dir is not None else _store_for_cfg(cfg)
            if store is None:
                return
            from cfdautopipe import job_progress as JP

            name = str(getattr(cfg, "name", "") or "run")
            jid = job_id or batch_ctx.get("job_id") or JP.new_job_id("run")
            if not JP.validate_job_id(jid):
                return
            dim = str(getattr(cfg, "dimension", "") or "")
            fluid = getattr(cfg, "fluid", None)
            solve = getattr(cfg, "solve", None)
            time_model = str(getattr(fluid, "time", "") or "")
            max_iter = getattr(solve, "max_iterations", None)
            try:
                max_iter_int = int(max_iter) if max_iter is not None else None
            except (TypeError, ValueError):
                max_iter_int = None
            self._total_steps = max_iter_int if max_iter_int and max_iter_int > 0 else None
            case_file = str(getattr(cfg, "case_file", "") or "")
            limits = [
                "generic cfdautopipe run progress projection; does not change solver results",
                "only reported milestones/samples are shown; no ETA, fake percent or convergence claim",
            ]
            if str(time_model).lower() == "transient":
                limits.append("transient run: progress counts iterations from the solver transcript; "
                              "iteration budget is not a convergence target")
            is_batch = bool(batch_ctx)
            study_id = str(batch_ctx.get("study_id") or name) if is_batch else name
            study_title = str(batch_ctx.get("study_title") or study_id) if is_batch else name
            case_id = str(batch_ctx.get("case_id") or name) if is_batch else name
            case_label = str(batch_ctx.get("case_label") or case_id) if is_batch else name
            try:
                case_index = int(batch_ctx.get("case_index") or 1) if is_batch else 1
                case_total = int(batch_ctx.get("case_total") or 1) if is_batch else 1
            except (TypeError, ValueError):
                case_index, case_total = 1, 1
            batch_approval = batch_ctx.get("approval") if is_batch else None
            approval = dict(batch_approval) if isinstance(batch_approval, Mapping) else {"required": False}
            if not is_batch:
                # Verified per-run consent record attached by service.execute.
                # Absent for legacy/unapproved runs -> the old {"required": False}
                # shape is kept (it never claimed "approved").
                run_approval = getattr(cfg, "_run_approval", None)
                if isinstance(run_approval, Mapping) and run_approval.get("approval_id"):
                    approval = {
                        "required": True,
                        "approved_by": run_approval.get("approved_by"),
                        "approved_at": run_approval.get("approved_at"),
                        "approval_ref": run_approval.get("approval_id"),
                    }
            batch_budget = batch_ctx.get("budget_summary") if is_batch else None
            batch_progress = batch_ctx.get("study_progress") if is_batch else None
            meta = {
                "job_id": jid,
                "study_id": study_id,
                "route": "B",  # job_progress schema only has A/B; dimension is recorded below
                "study_title": study_title,
                "goal_summary": (f"通用 run 工作流：{name}（{dim or 'n/a'} · {time_model or 'n/a'}"
                                 + (f" · max_iterations={max_iter_int}" if max_iter_int else "")
                                 + "）；仅展示真实过程进度，不宣称收敛或验证级"),
                "case_id": case_id,
                "case_label": case_label,
                "case_index": case_index,
                "case_total": case_total,
                "mesh": {"label": Path(case_file).name if case_file else None},
                "owner_label": "service.execute",
                "approval": approval,
                "budget_summary": {
                    "max_iterations": max_iter_int,
                    "dimension": dim,
                    "time": time_model,
                    "budget_is_convergence_target": False,
                    **({"batch": dict(batch_budget)} if isinstance(batch_budget, Mapping) else {}),
                },
                "heartbeat_interval_s": self._heartbeat_interval_s,
                "stale_after_s": 60.0,
                "on_case_failure": str(batch_ctx.get("on_case_failure") or "stop_study") if is_batch else "stop_study",
                "report_requested": False,
                "status": "running",
                "initial_status": "running",
                "started_at": self._started_at,
                "limitations": limits,
            }
            if isinstance(batch_progress, Mapping):
                meta["study_progress"] = batch_progress
                summaries = batch_progress.get("cases")
                if isinstance(summaries, list):
                    meta["case_summaries"] = summaries
            if is_batch:
                meta["limitations"] = list(limits) + [
                    "batch run: sequential/single concurrency; per-case failures are isolated",
                    "per-case approval is recorded by cfdautopipe.batch_run; real solving still needs explicit user approval",
                ]
            writer = JP.ProgressWriter(store, meta=meta, job_id=jid, strict=False)
            ts = self._started_at
            writer.job_created(status="running", ts=ts)
            writer.status_changed("running", stage="launch", ts=ts)
            writer.stage_started("launch", progress={"kind": "indeterminate",
                                                     "message": _STAGE_MESSAGES["launch"]},
                                 message=_STAGE_MESSAGES["launch"], ts=ts)
            writer.heartbeat(ts=ts)
            self.writer = writer
            self.job_id = writer.job_id
            self._stage = "launch"
            self._started = True
            try:
                self._hb_thread = threading.Thread(
                    target=self._heartbeat_loop,
                    name=f"generic-run-progress-heartbeat-{jid}",
                    daemon=True)
                self._hb_thread.start()
            except Exception as exc:  # noqa: BLE001
                logger.debug("progress heartbeat thread not started: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.info("job_progress disabled for this run: %s: %s", type(exc).__name__, exc)
            if self.writer is None:
                self._started = False

    # ---- internals --------------------------------------------------------
    def _safe(self, method: str, *args: Any, **kwargs: Any) -> Any:
        w = self.writer
        if w is None:
            return None
        try:
            return getattr(w, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.debug("progress %s failed: %s: %s", method, type(exc).__name__, exc)
            return None

    def _heartbeat_loop(self) -> None:
        while not self._hb_stop.wait(self._heartbeat_interval_s):
            if self._finished or self.writer is None:
                break
            self._safe("heartbeat", ts=_now_iso())

    def _close_stage(self, status: str, message: Optional[str] = None) -> None:
        stage = self._stage
        if not stage:
            return
        self._safe("stage_finished", stage, status=status, message=message,
                   ts=_now_iso())
        self._stage = None

    def _sync_force_history(self, ts: Optional[str] = None, *, force: bool = False) -> None:
        """Project newly written real force-history rows into progress events.

        The generic transient driver writes ``<output_dir>/<cfg.name>_force_history.json``
        atomically after each real time step.  Rows that contain real
        force/coefficient values are emitted as ordinary ``sample_batch``
        force events (same store/schema); nothing is interpolated or invented.
        """
        path = self._force_history_path
        if path is None:
            return
        try:
            if not force:
                mono = time.monotonic()
                if mono - self._force_history_last_sync < 0.5:
                    return
                self._force_history_last_sync = mono
            if not path.is_file() or path.is_symlink():
                return
            if path.stat().st_size > 16 * 1024 * 1024:
                return
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(doc, Mapping):
                return
            hist = doc.get("history")
            if not isinstance(hist, list):
                return
            total = len(hist)
            if total <= self._force_history_seen:
                return
            now = ts or _now_iso()
            for row in hist[self._force_history_seen:total]:
                if not isinstance(row, Mapping):
                    continue
                if row.get("forces_complete") is False:
                    continue
                payload = _force_sample(row)
                if not any(_finite(payload.get(k)) is not None
                           for k in ("CD", "CL", "Fx", "Fy")):
                    continue
                raw_step = row.get("step")
                step_i = raw_step if isinstance(raw_step, int) and not isinstance(raw_step, bool) else None
                self._safe("sample_batch", forces=payload, iteration=step_i, ts=now)
                self._force_history_emitted += 1
            self._force_history_seen = total
        except Exception as exc:  # noqa: BLE001
            logger.debug("force history sync skipped: %s: %s", type(exc).__name__, exc)

    def _sync_field_history(self, ts: Optional[str] = None, *, force: bool = False) -> None:
        """Project newly written real point-probe rows into ``sample_batch.fields``.

        The transient driver (``cfdautopipe.field_watch``) writes
        ``<output_dir>/<name>_field_history.json`` after sampled steps.  Only
        rows already present there are emitted (same store/schema as forces);
        failures are carried as errors, never as zero values.  Events are
        chunked to stay below the job_progress per-line byte cap.
        """
        path = self._field_history_path
        if path is None or self.writer is None:
            return
        try:
            if not force:
                mono = time.monotonic()
                if mono - self._field_history_last_sync < 0.5:
                    return
                self._field_history_last_sync = mono
            if not path.is_file() or path.is_symlink():
                return
            if path.stat().st_size > 16 * 1024 * 1024:
                return
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(doc, Mapping):
                return
            rows_raw = doc.get("rows")
            rows = rows_raw if isinstance(rows_raw, list) else []
            errs_raw = doc.get("errors")
            errs = errs_raw if isinstance(errs_raw, list) else []
            if len(rows) < self._field_history_seen_rows:
                self._field_history_seen_rows = len(rows)
            if len(errs) < self._field_history_seen_errors:
                self._field_history_seen_errors = len(errs)
            new_rows = rows[self._field_history_seen_rows:]
            new_errs = errs[self._field_history_seen_errors:]
            if not new_rows and not new_errs:
                return
            now = ts or _now_iso()
            base_meta: dict[str, Any] = {}
            for key in ("variables", "units", "sampling_source"):
                val = doc.get(key)
                if isinstance(val, (list, dict, str)):
                    base_meta[key] = val

            def _meta_for_batch() -> dict[str, Any]:
                meta = dict(base_meta)
                probes = doc.get("probes")
                if isinstance(probes, list) and not self._field_history_meta_sent:
                    meta["probes"] = probes
                return meta

            def _emit(extra: dict[str, Any], iteration: Any) -> bool:
                payload = _meta_for_batch()
                payload.update(extra)
                try:
                    blob_len = len(json.dumps(payload, ensure_ascii=False,
                                              separators=(",", ":")).encode("utf-8"))
                except Exception:  # noqa: BLE001
                    return False
                if blob_len > 12000:
                    return False
                it = iteration if isinstance(iteration, int) and not isinstance(iteration, bool) else None
                ev = self._safe("sample_batch", fields=payload, iteration=it, ts=now)
                if isinstance(ev, Mapping):
                    self._field_history_meta_sent = True
                    return True
                return False

            pending: list[dict[str, Any]] = []
            first_step: Any = None
            for raw_row in new_rows:
                if not isinstance(raw_row, Mapping):
                    self._field_history_seen_rows += 1
                    continue
                probe = str(raw_row.get("probe") or "").strip()[:80]
                variable = str(raw_row.get("variable") or "").strip()[:80]
                value = _finite(raw_row.get("value"))
                if not probe or not variable or value is None:
                    self._field_history_seen_rows += 1
                    continue
                row: dict[str, Any] = {"probe": probe, "variable": variable, "value": value}
                step_raw = raw_row.get("step")
                step_i = step_raw if isinstance(step_raw, int) and not isinstance(step_raw, bool) else None
                if step_i is not None:
                    row["step"] = step_i
                t_s = _finite(raw_row.get("time_s"))
                if t_s is not None:
                    row["time_s"] = t_s
                unit = raw_row.get("unit")
                if isinstance(unit, str) and unit.strip():
                    row["unit"] = unit.strip()[:30]
                candidate = pending + [row]
                payload_try = _meta_for_batch()
                payload_try["rows"] = candidate
                try:
                    size = len(json.dumps(payload_try, ensure_ascii=False,
                                          separators=(",", ":")).encode("utf-8"))
                except Exception:  # noqa: BLE001
                    size = 10 ** 9
                if pending and (len(candidate) > 40 or size > 10000):
                    if not _emit({"rows": pending}, first_step):
                        return
                    self._field_history_seen_rows += len(pending)
                    pending = []
                    first_step = None
                    candidate = [row]
                if first_step is None and step_i is not None:
                    first_step = step_i
                pending = candidate
            if pending:
                if not _emit({"rows": pending}, first_step):
                    return
                self._field_history_seen_rows += len(pending)

            pending_errs = list(new_errs)
            while pending_errs:
                chunk = pending_errs[:10]
                pending_errs = pending_errs[10:]
                err_batch: list[dict[str, Any]] = []
                for raw_e in chunk:
                    if not isinstance(raw_e, Mapping):
                        continue
                    msg = str(raw_e.get("error") or raw_e.get("message") or "").strip()[:300]
                    if not msg:
                        continue
                    item: dict[str, Any] = {"error": msg}
                    for key in ("probe", "variable"):
                        sv = raw_e.get(key)
                        if isinstance(sv, str) and sv.strip():
                            item[key] = sv.strip()[:80]
                    step_e = raw_e.get("step")
                    if isinstance(step_e, int) and not isinstance(step_e, bool):
                        item["step"] = step_e
                    t_e = _finite(raw_e.get("time_s"))
                    if t_e is not None:
                        item["time_s"] = t_e
                    err_batch.append(item)
                if not err_batch:
                    self._field_history_seen_errors += len(chunk)
                    continue
                if not _emit({"errors": err_batch}, None):
                    return
                self._field_history_seen_errors += len(chunk)
        except Exception as exc:  # noqa: BLE001
            logger.debug("field history sync skipped: %s: %s", type(exc).__name__, exc)

    # ---- public API -------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.writer is not None

    def session_launched(self) -> None:
        try:
            with self._lock:
                if not self._started or self._finished:
                    return
                if self._stage == "launch":
                    self._safe("stage_progress", "launch",
                               progress={"kind": "indeterminate",
                                         "message": "Fluent solver session launched"},
                               message="Fluent solver session launched", ts=_now_iso())
                    self._close_stage("done", "Fluent solver session launched")
        except Exception as exc:  # noqa: BLE001
            logger.debug("session_launched progress failed: %s", exc)

    def on_iteration(self, done: Any, total: Any = None) -> None:
        """Report a real parsed iteration count (no estimates/interpolation)."""
        try:
            d = int(done)
            if d < 0:
                return
            t: Optional[int] = None
            try:
                tv = int(total)
                if tv > 0:
                    t = tv
            except (TypeError, ValueError):
                t = None
            with self._lock:
                if not self._started or self._finished:
                    return
                now = _now_iso()
                self._iterations_done = max(self._iterations_done, d)
                if t is not None:
                    self._total_steps = t
                if self._stage != "iterate":
                    if self._stage is not None:
                        self._close_stage("done")
                    self._stage = "iterate"
                    start_prog: dict[str, Any] = (
                        {"kind": "determinate", "current": d, "target": self._total_steps,
                         "unit": _ITER_STEP_UNIT,
                         "message": f"reported {d}/{self._total_steps} iterations"}
                        if self._total_steps else
                        {"kind": "indeterminate", "message": f"reported {d} iterations"})
                    self._safe("stage_started", "iterate", progress=start_prog,
                               message=_STAGE_MESSAGES["iterate"], ts=now)
                if self._total_steps:
                    prog = {"kind": "determinate", "current": d, "target": self._total_steps,
                            "unit": _ITER_STEP_UNIT,
                            "message": f"reported {d}/{self._total_steps} iterations "
                                       "(budget cap, not a convergence target)"}
                else:
                    prog = {"kind": "indeterminate",
                            "message": f"reported {d} iterations (no declared target)"}
                self._safe("stage_progress", "iterate", progress=prog, ts=now)
                self._sync_force_history(ts=now)
                self._sync_field_history(ts=now)
        except Exception as exc:  # noqa: BLE001
            logger.debug("on_iteration progress failed: %s", exc)

    def on_step(self, step: Any, res: Any) -> None:
        """Report one finished plan step from ``tools.apply_plan``."""
        try:
            if not self._started or self._finished:
                return
            tool = str(step.get("tool") or "") if isinstance(step, Mapping) else ""
            data = res.get("data") if isinstance(res, Mapping) else None
            ok = isinstance(res, Mapping) and res.get("ok") is True
            with self._lock:
                if self._finished:
                    return
                now = _now_iso()
                target = _stage_for_tool(tool)
                if target != self._stage:
                    if self._stage is not None:
                        self._close_stage("done")
                    self._stage = target
                    start_prog: dict[str, Any]
                    if target == "iterate" and self._total_steps:
                        start_prog = {"kind": "determinate", "current": 0,
                                      "target": self._total_steps,
                                      "unit": _ITER_STEP_UNIT,
                                      "message": _STAGE_MESSAGES[target]}
                    else:
                        start_prog = {"kind": "indeterminate",
                                      "message": _STAGE_MESSAGES.get(target, target)}
                    self._safe("stage_started", target, progress=start_prog,
                               message=_STAGE_MESSAGES.get(target, target), ts=now)
                if not ok:
                    err = str((res or {}).get("error") if isinstance(res, Mapping) else "") \
                        or "step failed"
                    self._safe("warning", "GENERIC_RUN_STEP_FAILED",
                               f"{tool or 'step'}: {err}"[:600], stage=target, ts=now)
                    self._last_failed_stage = target
                    self._safe("stage_finished", target, status="failed",
                               message=f"{tool}: {err}"[:400], ts=now)
                    self._stage = None
                    return
                if target == "iterate":
                    series = data.get("residuals") if isinstance(data, Mapping) else None
                    if isinstance(series, Mapping) and series:
                        lengths = [len(v) for v in series.values()
                                   if isinstance(v, (list, tuple))]
                        if lengths:
                            self._iterations_done = max(self._iterations_done, max(lengths))
                        sample, start = _residual_sample(series)
                        if sample:
                            # Multiple reported batches (e.g. transient driver
                            # milestones) continue the chart instead of reusing
                            # the same x indices.
                            base = self._residual_index_offset + (start or 1)
                            self._safe("sample_batch", residuals=sample,
                                       iteration=base, ts=now)
                            self._residual_index_offset += max(
                                len(v) for v in sample.values())
                    if self._total_steps and self._iterations_done > 0:
                        prog = {"kind": "determinate", "current": self._iterations_done,
                                "target": self._total_steps, "unit": _ITER_STEP_UNIT,
                                "message": f"reported {self._iterations_done}/"
                                           f"{self._total_steps} iterations"}
                    else:
                        prog = {"kind": "indeterminate",
                                "message": "iteration step finished; no parsed count"}
                    self._safe("stage_progress", "iterate", progress=prog, ts=now)
                    self._sync_field_history(ts=now, force=True)
                elif target == "extract" and tool == "report_forces":
                    payload = _force_sample(data)
                    # A transient run already projected every real per-step
                    # force row from its force history; don't append a duplicate
                    # timeless final point (steady runs still get this one).
                    if payload and self._force_history_emitted == 0:
                        self._safe("sample_batch", forces=payload,
                                   iteration=self._iterations_done or None, ts=now)
                    self._safe("stage_progress", target,
                               progress={"kind": "indeterminate",
                                         "message": f"{tool} completed"},
                               message=f"{tool} completed", ts=now)
                else:
                    self._safe("stage_progress", target,
                               progress={"kind": "indeterminate",
                                         "message": f"{tool} completed"},
                               message=f"{tool} completed", ts=now)
        except Exception as exc:  # noqa: BLE001
            logger.debug("on_step progress failed: %s", exc)

    def finalize(self, result: Any = None) -> None:
        """Stop heartbeat and write the real terminal record exactly once."""
        try:
            self._hb_stop.set()
            t = self._hb_thread
            if t is not None and t.is_alive():
                t.join(timeout=2.0)
            self._hb_thread = None
        except Exception:  # noqa: BLE001
            pass
        if self.writer is None:
            return
        try:
            with self._lock:
                if self._finished or not self._started:
                    return
                self._finished = True
                now = _now_iso()
                m = result if isinstance(result, Mapping) else {}
                ok = m.get("success") is True
                self._sync_force_history(ts=now, force=True)
                self._sync_field_history(ts=now, force=True)
                self._publish_field_slices(m, ts=now)
                if self._stage is not None:
                    if ok:
                        self._close_stage("done", "run finished")
                    else:
                        self._last_failed_stage = self._last_failed_stage or self._stage
                        self._close_stage("failed", str(m.get("message") or "run failed")[:400])
                elapsed = round(max(0.0, time.monotonic() - self._t0), 3)
                iters = self._iterations_done if self._iterations_done > 0 else None
                if ok:
                    for key, code in (
                            ("mesh_warnings", "GENERIC_RUN_MESH_WARNING"),
                            ("config_warnings", "GENERIC_RUN_CONFIG_WARNING"),
                            ("contour_failures", "GENERIC_RUN_CONTOUR_FAILURE"),
                            ("summary_warnings", "GENERIC_RUN_SUMMARY_WARNING")):
                        raw = m.get(key)
                        if not isinstance(raw, (list, tuple)):
                            continue
                        emitted = 0
                        for item in raw:
                            if emitted >= 10:
                                break
                            text = (item.get("message") if isinstance(item, Mapping)
                                    and item.get("message") else str(item or ""))
                            text = str(text).strip()
                            if not text:
                                continue
                            self._safe("warning", code, text[:600], ts=now)
                            emitted += 1
                    converged = m.get("converged") is True
                    simulated = m.get("simulated") is True
                    outcome = {
                        "grade": "converged_unvalidated" if converged else "unconverged",
                        "convergence_claimed": converged,
                        "verification_level": "GENERIC_RUN_RESULT",
                        "simulated": simulated,
                    }
                    if simulated:
                        self._safe(
                            "warning", "GENERIC_RUN_SIMULATED",
                            "模拟运行（非真实求解）：fake backend 结果仅用于开发/测试，"
                            "不可作为验证结果",
                            ts=now)
                    self._safe("job_finished", "completed", outcome=outcome,
                               iterations_completed=iters, elapsed_s=elapsed,
                               finished_at=now, ts=now)
                else:
                    msg = str(m.get("message") or "generic run failed")[:600]
                    code = str(m.get("code") or m.get("error_code") or "GENERIC_RUN_FAILED")[:120]
                    stage_id = self._last_failed_stage or "iterate"
                    self._safe("error", code, msg, stage=stage_id,
                               technical_stage=stage_id, ts=now)
                    error_fields = {
                        "code": code, "what_happened": msg,
                        "raw_message_sanitized": msg, "stage": stage_id,
                        "technical_stage": stage_id, "summary_key": "error.generic",
                    }
                    self._safe("job_finished", "failed",
                               outcome={"grade": "none", "convergence_claimed": False,
                                        "verification_level": "GENERIC_RUN_RESULT"},
                               error=error_fields, iterations_completed=iters,
                               elapsed_s=elapsed, finished_at=now, ts=now)
        except Exception as exc:  # noqa: BLE001
            logger.info("job_progress finalize skipped: %s: %s", type(exc).__name__, exc)

    def _publish_field_slices(self, result: Any = None, *, ts: Optional[str] = None) -> None:
        """Copy rendered slice PNGs into the job store and publish the summary.

        Only bounded metadata/stats travel in the progress event; the numeric
        grids stay in the run's ``*_field_slices.json`` artifact.  A PNG URL is
        added only when the real file was copied and (if recorded) its SHA-256
        matches.  Failures leave the URL absent; nothing is fabricated.
        """
        w = self.writer
        if w is None or not isinstance(result, Mapping):
            return
        summary = result.get("field_slices")
        if not isinstance(summary, Mapping):
            return
        try:
            from cfdautopipe import field_slices as FS

            out_dir = Path(str(getattr(self._cfg, "output_dir", "") or "")).resolve()
            FS.publish_slices_to_writer(w, out_dir, summary, ts=ts)
        except Exception as exc:  # noqa: BLE001 - progress projection is best-effort
            logger.info("field slices progress publish skipped: %s: %s", type(exc).__name__, exc)
