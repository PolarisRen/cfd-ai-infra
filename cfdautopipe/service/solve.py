"""Moved verbatim from the service monolith."""
from __future__ import annotations
from cfdautopipe.pyfluent_compat import launch_fluent  # noqa: E402

import csv  # noqa: F401
import json
import logging
import math
import os  # noqa: F401
import re
from pathlib import Path  # noqa: F401
from typing import Any, Dict, List, Optional, Sequence  # noqa: F401

from cfdautopipe.config import SimulationConfig  # noqa: F401

logger = logging.getLogger("cfdautopipe.service")
from cfdautopipe.service.common import *  # noqa: F401,F403


_CASE_SUFFIXES = (".cas.h5", ".cas", ".cas.gz", ".msh.h5", ".msh", ".msh.gz")




def _launch_solver_session(cfg: SimulationConfig, **kwargs: Any) -> Any:
    """Launch through the selected backend (real PyFluent or explicit fake)."""
    from cfdautopipe import solver_backend as _sb

    return _sb.launch_session(cfg, launch_fn=launch_fluent, **kwargs)


def resolve_case(cfg: SimulationConfig) -> Optional[Path]:
    """Return the first existing case/mesh for ``cfg``, or ``None``.

    Recognises the HDF5 variants Fluent 2025 R1 writes (``foo.cas.h5`` /
    ``foo.msh.h5``) as well as the legacy names, so a mesh produced by the
    meshing stage can be handed straight to the solver stage.
    """
    if cfg.case_file and os.path.isfile(cfg.case_file):
        return Path(cfg.case_file)
    root = Path(cfg.output_dir)
    for sfx in _CASE_SUFFIXES:
        cand = root / f"{cfg.name}{sfx}"
        if cand.is_file():
            return cand
    return None




def _finalize_result(cfg: SimulationConfig,
                     result: Dict[str, Any]) -> Dict[str, Any]:
    """Attach solver-owned structured warnings; never imports the report layer.

    Optional report generation is an outer-entrypoint concern and is no longer
    performed by ``service.execute``.  The legacy ``auto_report`` parameter on
    :func:`execute` / :func:`_execute_impl` is accepted for compatibility only
    and ignored.
    """
    if not isinstance(result, dict):
        return result
    warn = list(getattr(cfg, "_mesh_warnings", None) or [])
    if getattr(cfg, "_skipped_boundaries", None):
        warn.append("WARN_BOUNDARY_SKIPPED: " + ", ".join(
            str(x) for x in cfg._skipped_boundaries) + "（用户已确认跳过）")
    if warn:
        result["mesh_warnings"] = list(dict.fromkeys(
            list(result.get("mesh_warnings") or []) + warn))
    try:
        from cfdautopipe.result_warnings import summary_warnings

        result["summary_warnings"] = summary_warnings(cfg, result)
    except Exception as exc:  # noqa: BLE001
        logger.warning("summary warning collection failed (non-fatal): %s", exc)
        result.setdefault("summary_warnings", [])
    return result


def _ensure_run_snapshot(cfg: SimulationConfig, result: Dict[str, Any],
                         *, run_id: str, started_at: str,
                         started_mono: float, provenance_source: str) -> Dict[str, Any]:
    """Ensure an execute() completion/early-exit result has a minimal snapshot.

    ``run_fluent_plan`` already writes a full success/failure snapshot.  This
    outer fallback covers validation/route/fallback paths without touching the
    report layer.  Never flips the solve success flag on snapshot failure.
    """
    if not isinstance(result, dict):
        return result
    path = result.get("snapshot_path")
    if path and Path(str(path)).is_file():
        return result
    if result.get("snapshot_attempted"):
        return result
    try:
        import time as _time

        from cfdautopipe.run_snapshot import now_iso, write_run_snapshot

        written = write_run_snapshot(
            cfg, result, run_id=run_id, started_at=started_at,
            finished_at=now_iso(),
            wall_time_s=max(0.0, _time.monotonic() - started_mono),
            stage=("postprocess" if result.get("success") else None),
            provenance_source=provenance_source)
        result["snapshot_path"] = str(written)
    except Exception as exc:  # noqa: BLE001 - snapshot write is non-fatal
        logger.warning("result snapshot write failed (non-fatal): %s", exc)
        result["snapshot_path"] = None
        result["snapshot_error"] = f"{type(exc).__name__}: {exc}"
        result["snapshot_attempted"] = True
    return result


#: A1: geometry-only runs must not silently take the unconnected Workbench path.
NEED_MESH_ROUTE_MSG = (
    "检测到只有几何、还没有 case：主按钮不会静默走未接通的 Workbench 路径。"
    "两条可行路径：\n"
    "① 工具菜单 → 网格决策链（推荐→生成→评估），完成后再点“运行仿真”；\n"
    "② 底部 Agent 模式选“全链条”，从几何一路跑到求解。\n"
    "（或在②步直接导入已有 .msh/.cas。）")


def execute(
    cfg: SimulationConfig,
    fluent_exe: Optional[str] = None,
    backend: str = "auto",
    on_progress: Optional[Any] = None,
    pause_event: Optional[Any] = None,
    auto_report: Optional[bool] = None,
    auto_mesh: bool = False,
    on_step: Optional[Any] = None,
    on_status: Optional[Any] = None,
    approval: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Thin wrapper: attach a per-run disk logfile (P0-5), run, then CLOSE it.

    The handler is closed in a finally so it does not leak / keep the log file
    locked (which broke tempdir cleanup and would accumulate across a batch).
    ``auto_report`` is deprecated and ignored here: report generation is an
    outer CLI/WebUI/MCP or explicit-report concern.

    ``approval`` is the mandatory per-run consent record for real Fluent
    execution (created/loaded by :mod:`cfdautopipe.run_approval`).  It is
    hash/scope verified against ``cfg`` BEFORE any log/output write; a missing
    record returns ``status=approval_required`` and a rejected/mismatched
    record returns ``status=approval_rejected`` - in both cases without
    launching a solver, writing run artifacts/logs, or registering a run.
    STAR-CCM+ keeps its existing module-level gate (which also returns the
    detailed plan/preflight on refusal).  Read-only planning is ``dry-run``.
    """
    import time as _time
    import uuid

    from cfdautopipe import run_approval as _run_approval
    from cfdautopipe.service.common import (append_run_event,
                                            close_run_logfile,
                                            ensure_run_logfile)
    from cfdautopipe.run_snapshot import now_iso as _now_iso

    solver_route = str(cfg.solver or "fluent").strip().lower()
    approval_record: Optional[Dict[str, Any]] = None
    approval_artifact: Optional[str] = None
    if approval is not None:
        try:
            approval_record = _run_approval.verify_approval_record(approval, cfg)
        except _run_approval.ApprovalError as exc:
            return {"success": False, "status": "approval_rejected", "name": cfg.name,
                    "message": f"run not started: approval rejected [{exc.code}] {exc}",
                    "ok": False, "code": exc.code, "approval_required": True,
                    "requires_user_confirmation": True, "heavy_started": False,
                    "run_registered": False,
                    "approval": _run_approval.rejection_summary(exc), "files": []}
        try:
            approval_artifact = _run_approval.write_approval_artifact(approval_record, cfg)
        except _run_approval.ApprovalError as exc:
            return {"success": False, "status": "approval_rejected", "name": cfg.name,
                    "message": f"run not started: approval artifact rejected [{exc.code}] {exc}",
                    "ok": False, "code": exc.code, "approval_required": True,
                    "requires_user_confirmation": True, "heavy_started": False,
                    "run_registered": False,
                    "approval": _run_approval.rejection_summary(exc), "files": []}
        except OSError as exc:
            return {"success": False, "status": "approval_record_failed", "name": cfg.name,
                    "message": f"run not started: could not persist approval record: {exc}",
                    "ok": False, "code": "approval_artifact_write_failed",
                    "approval_required": True, "requires_user_confirmation": True,
                    "heavy_started": False, "run_registered": False,
                    "approval": {"status": "rejected", "required": True, "recorded": False,
                                 "code": "approval_artifact_write_failed", "message": str(exc)},
                    "files": []}
    elif solver_route != "starccm":
        # P0-1 fail-closed default: no per-run approval means no Fluent launch,
        # no run log/event/snapshot and no run registration.  Only dry-run /
        # read-only planning is allowed without approval.
        msg = _run_approval.APPROVAL_REQUIRED_MESSAGE
        return {"success": False, "ok": False, "status": "approval_required",
                "code": "approval_required", "name": cfg.name, "message": msg,
                "approval_required": True, "requires_user_confirmation": True,
                "heavy_started": False, "run_registered": False, "files": [],
                "approval": _run_approval.required_summary(msg)}

    # STAR-CCM+ built-in sphere route: same approval gate/store as Fluent, but
    # dispatch to the verified custom run_lifecycle runner.  Without approval it
    # returns approval_required + plan/preflight and registers nothing.
    if solver_route == "starccm":  # built-in sphere or opt-in starccm_generic block
        from cfdautopipe import starccm_generic as _sg, starccm_sphere as _ss
        _mod = _sg if _sg.is_generic_case(cfg) else _ss
        res = _mod.run_case(cfg, approval=approval_record,
                            approval_artifact=approval_artifact)
        if isinstance(res, dict):
            res.setdefault("approval", _run_approval.approval_summary(
                approval_record, artifact_path=approval_artifact))
            res.setdefault("status", "completed" if res.get("success") else "failed")
            res.setdefault("name", cfg.name)
        return res

    # P1-3: a run_id + a JSONL event stream (run_start / per-step tool/args/
    # result / run_end) in the SAME dir as the logfile. Audit-only: batch resume
    # still keys off <case>.completed.json (the single completion source).
    run_id = uuid.uuid4().hex[:12]
    started_at = _now_iso()
    started_mono = _time.monotonic()
    out_dir, name = cfg.output_dir, cfg.name
    logpath = None
    try:
        logpath = ensure_run_logfile(out_dir, name)
    except Exception:  # noqa: BLE001
        pass
    append_run_event(out_dir, name, {"run_id": run_id, "event": "run_start",
                                     "name": name, "case_file": cfg.case_file,
                                     "geometry": cfg.geometry.file})

    _user_progress = on_progress
    _user_status = on_status

    def _on_progress(*args):
        """Publish iteration progress to the JSONL stream used by the WebUI."""
        try:
            done = int(args[0]) if args else 0
            total = int(args[1]) if len(args) > 1 and args[1] else 0
            stage = str(args[2]) if len(args) > 2 else ""
            append_run_event(out_dir, name, {
                "run_id": run_id, "event": "progress",
                "done": done, "total": total, "stage": stage})
        except Exception:  # noqa: BLE001
            pass
        if _user_progress:
            try:
                _user_progress(*args)
            except Exception:  # noqa: BLE001
                pass

    def _on_status(message):
        try:
            append_run_event(out_dir, name, {
                "run_id": run_id, "event": "status",
                "message": str(message)[:300]})
        except Exception:  # noqa: BLE001
            pass
        if _user_status:
            try:
                _user_status(message)
            except Exception:  # noqa: BLE001
                pass

    def _on_step(step, result=None):
        try:
            r = result if isinstance(result, dict) else {}
            # Structured, not a repr: the stream is meant to reconstruct a run, and
            # ``str(step)`` stored the WHOLE step dict inside the ``tool`` field (observed in a
            # real run: tool = "{'tool': 'read_case', 'args': {...}}"), which no consumer can use.
            # ``ok`` is the key tool results actually carry - ``success`` was always None here.
            append_run_event(out_dir, name, {
                "run_id": run_id, "event": "step",
                "tool": (step.get("tool") if isinstance(step, dict) else str(step)),
                "args": (step.get("args") if isinstance(step, dict) else None),
                "ok": r.get("ok"), "status": r.get("status"),
                "error": str(r.get("error", ""))[:300]})
        except Exception:  # noqa: BLE001
            pass
        if on_step:
            try:
                on_step(step, result)
            except Exception:  # noqa: BLE001
                pass

    _had_run_id = hasattr(cfg, "_cfa_run_id")
    _old_run_id = getattr(cfg, "_cfa_run_id", None)
    _had_run_approval = hasattr(cfg, "_run_approval")
    _old_run_approval = getattr(cfg, "_run_approval", None)
    try:
        from cfdautopipe import solver_backend as _sb

        _selection = _sb.select_backend(cfg, backend)
        try:
            cfg._cfa_solver_backend = _selection.name
            if _selection.simulated and _selection.scenario:
                cfg._cfa_fake_scenario = _selection.scenario
        except Exception:  # noqa: BLE001
            pass
        cfg._cfa_run_id = run_id
        if approval_record is not None:
            # consumed by GenericRunProgress (progress projection only; never a solver input)
            cfg._run_approval = approval_record
        from cfdautopipe import runtime_lock

        try:
            with runtime_lock.acquire("service.execute"):
                _solver_token = _mint_verified_solver_token(cfg)
                try:
                    res = _execute_impl(
                        cfg, fluent_exe=fluent_exe, backend=backend,
                        on_progress=_on_progress, pause_event=pause_event,
                        auto_report=auto_report, auto_mesh=auto_mesh,
                        on_step=_on_step, on_status=_on_status,
                        approval=approval_record,
                        _verified_token=_solver_token)
                finally:
                    _revoke_verified_solver_token(_solver_token)
        except runtime_lock.BusyError as exc:
            return {"success": False, "status": "busy",
                    "message": str(exc), "name": cfg.name,
                    "snapshot_path": None,
                    "snapshot_error": "run not started: runtime busy (snapshot not written)",
                    "approval": _run_approval.approval_summary(
                        approval_record, artifact_path=approval_artifact)}
        if isinstance(res, dict):
            res["approval"] = _run_approval.approval_summary(
                approval_record, artifact_path=approval_artifact)
            if _selection.simulated:
                res = _sb.mark_simulated_result(
                    res, scenario=_selection.scenario)
            res = _ensure_run_snapshot(
                cfg, res, run_id=run_id, started_at=started_at,
                started_mono=started_mono,
                provenance_source="service.execute")
        try:
            append_run_event(out_dir, name, {
                "run_id": run_id, "event": "run_end",
                "success": res.get("success") if isinstance(res, dict) else None,
                "status": res.get("status") if isinstance(res, dict) else None})
        except Exception:  # noqa: BLE001
            pass
        return res
    finally:
        if _had_run_id:
            cfg._cfa_run_id = _old_run_id
        else:
            try:
                delattr(cfg, "_cfa_run_id")
            except AttributeError:
                pass
        if _had_run_approval:
            cfg._run_approval = _old_run_approval
        else:
            try:
                delattr(cfg, "_run_approval")
            except AttributeError:
                pass
        if logpath:
            try:
                close_run_logfile(logpath)
            except Exception:  # noqa: BLE001
                pass


def _execute_impl(
    cfg: SimulationConfig,
    fluent_exe: Optional[str] = None,
    backend: str = "auto",
    on_progress: Optional[Any] = None,
    pause_event: Optional[Any] = None,
    auto_report: Optional[bool] = None,
    auto_mesh: bool = False,
    on_step: Optional[Any] = None,
    on_status: Optional[Any] = None,
    approval: Optional[Dict[str, Any]] = None,
    _verified_token: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run the pipeline (Fluent + results), mirroring the CLI.

    Prefers the verified real PyFluent path when a case/mesh is available,
    then falls back to the local FluentDriver. Each stage degrades gracefully.

    A1: when only a geometry is given (no case), the run does **not** silently
    fall through to the unconnected Workbench path. ``auto_mesh=True`` runs the
    mesh decision chain first (explicit opt-in, used by the GUI confirm dialog /
    CLI ``--auto-mesh``); otherwise a structured ``need_mesh_route`` result with
    the two real routes is returned.

    ``auto_report`` is accepted only as a deprecated compatibility keyword and
    has no effect (the solver never reads report configuration or imports the
    report module).
    """
    # P0-3: the SAME validation gate at the single service entry, BEFORE any
    # Fluent launch - so CLI / MCP / demo / batch all inherit it (fail-closed).
    # A facet (.stl/.obj) geometry is exempt ONLY when the facet route fires
    # (no resolvable case); a facet WITH a case goes through solve -> validate.
    from cfdautopipe import fluent_mesh as _fm
    from cfdautopipe import validation as _validation

    _is_facet = bool(cfg.geometry.file and _fm._is_facet(cfg.geometry.file)
                     and resolve_case(cfg) is None)
    if not _is_facet:
        _vres = _validation.validate_config(cfg)
        if not _vres.ok:
            _errs = [i.message for i in _vres.errors]
            logger.error("config validation failed: %s", "; ".join(_errs[:3]))
            # 账3: this is the ONLY pre-run exit (no snapshot/mesh/solve side
            # effect) that writes NO report. Every later exit builds one. If a
            # new pre-run early-return is added above this line, account for it.
            return {"success": False, "status": "bad_config",
                    "message": "配置校验失败：" + "；".join(_errs[:3]),
                    "name": cfg.name, "errors": _errs, "files": []}

    try:
        from cfdautopipe import snapshot

        Path(cfg.output_dir).mkdir(parents=True, exist_ok=True)
        snapshot.ensure(cfg.output_dir)
    except Exception as exc:  # noqa: BLE001
        logger.info("env snapshot skipped: %s", exc)

    # A1: geometry-only guard (intercept + route, or explicit auto-mesh)
    if resolve_case(cfg) is None and cfg.geometry.file:
        from cfdautopipe import fluent_mesh as _fm

        if _fm._is_facet(cfg.geometry.file):
            return _finalize_result(cfg, {
                "success": False, "status": "facet_geometry",
                "message": _fm._FACET_MSG, "files": []})
        if not auto_mesh:
            return {"success": False, "status": "need_mesh_route",
                    "message": NEED_MESH_ROUTE_MSG, "files": []}
        logger.info("auto-mesh enabled: running the mesh decision chain first")
        if on_status is not None:
            try:
                on_status("自动网格决策链（导入→推荐→生成→评估）…")
            except Exception:  # noqa: BLE001
                pass
        from cfdautopipe.service.mesh import run_mesh_chain

        mesh_rep = run_mesh_chain(cfg, on_progress=on_progress)
        # Prime writes a bare .msh (not .cas); tools.read_case handles .msh via read_mesh
        cases = [f for f in (mesh_rep.get("files") or [])
                 if any(x in str(f).lower() for x in (".cas", ".msh"))]
        if not mesh_rep.get("success") or not cases:
            return _finalize_result(cfg, {
                "success": False, "status": "mesh_failed",
                "message": f"自动网格决策链失败：{mesh_rep.get('message')}",
                "files": list(mesh_rep.get("files") or [])})
        cfg.case_file = str(cases[0])
        try:
            cfg._mesh_warnings = list(mesh_rep.get("warnings") or [])
        except Exception:  # noqa: BLE001
            pass
        logger.info("auto-mesh produced case: %s", cfg.case_file)

    # 1) verified real-solver path (pyfluent on an existing case) or explicit fake
    resolved = resolve_case(cfg)
    if resolved is not None:
        cfg.case_file = str(resolved)
    case = Path(cfg.case_file) if cfg.case_file else None
    from cfdautopipe import solver_backend as _sb

    _selection = _sb.select_backend(cfg, backend)
    try:
        cfg._cfa_solver_backend = _selection.name
        if _selection.simulated and _selection.scenario:
            cfg._cfa_fake_scenario = _selection.scenario
    except Exception:  # noqa: BLE001
        pass
    if _selection.simulated or _selection.name in ("auto", "pyfluent"):
        _plan_injected = (
            getattr(run_fluent_plan, "__module__", None) != __name__
            or getattr(run_fluent_plan, "__name__", None) != "run_fluent_plan")
        _real_ready = (_selection.simulated
                       or _sb.real_backend_available(launch_fluent)
                       or _plan_injected)
        if _real_ready and case is not None and case.is_file():
            try:
                result = run_fluent_plan(cfg, on_progress=on_progress,
                                         pause_event=pause_event,
                                         on_step=on_step,
                                         on_status=on_status,
                                         approval=approval,
                                         _verified_token=_verified_token)
            except Exception as exc:  # noqa: BLE001
                logger.info("plan run failed, falling back: %s", exc)
                result = run_fluent_real(cfg, on_status=on_status,
                                         approval=approval,
                                         _verified_token=_verified_token)
            if _selection.simulated:
                result = _sb.mark_simulated_result(
                    result, scenario=_selection.scenario)
            return _finalize_result(cfg, result)

    from cfdautopipe.drivers.fluent import FluentDriver
    from cfdautopipe.envprobe import detect_latest
    from cfdautopipe.results import ResultsExtractor

    latest = detect_latest()
    if not latest:
        return _finalize_result(cfg, {
            "success": False, "status": "need_install",
            "message": "no ANSYS installation detected", "files": []})
    logger.info("using ANSYS %s at %s", latest.version, latest.root)

    solve_result: Optional[dict] = None
    try:
        fd = FluentDriver(
            cfg,
            backend=backend,
            fluent_exe=fluent_exe or latest.fluent_gui_exe or latest.fluent_launcher_exe,
        )
        fres = fd.solve()
        _fstatus = getattr(fres, "status", "unverified")
        # P0-2 read-side gate: ONLY verified success counts; an unverified
        # backend result (e.g. journal, exit-code only) is a FAILURE.
        _verified = bool(fres.success) and _fstatus != "unverified"
        solve_result = {
            "success": _verified,
            "message": fres.message if _verified
            else f"[unverified] {fres.message}",
            "iterations_done": fres.iterations_done,
            "residuals": fres.residuals,
            "backend": fres.backend,
            "status": _fstatus,
        }
        logger.info("fluent solve: success=%s backend=%s %s",
                    fres.success, fres.backend, fres.message)
    except Exception as exc:  # noqa: BLE001
        logger.error("fluent solve failed: %s", exc)
        solve_result = {"success": False, "message": str(exc)}

    report = ResultsExtractor(cfg).extract(solve_result)
    return _finalize_result(cfg, {
        "success": report.success,
        "message": report.message,
        "name": report.name,
        "files": report.files or [],
    })




def _apply_viscous(sess, cfg: SimulationConfig) -> List[str]:
    """Apply the viscous/turbulence model via the shared tool.

    Absence二分法: a missing mapping is a SKIP (returns a warning, run
    continues); a mapping that FAILS to apply is a hard error (fail-closed).
    """
    from cfdautopipe import tools as _tools
    from cfdautopipe.errors import SolveError

    res = _tools.set_viscous_model(sess, cfg.fluid.viscosity_model)
    if not res.get("ok"):
        raise SolveError(f"湍流模型应用失败：{res.get('error')}",
                         hint="核对 fluid.viscosity_model 或补齐映射")
    return [str(w) for w in (res.get("data") or {}).get("warnings") or []]


def _apply_material(sess, cfg: SimulationConfig) -> List[str]:
    """Apply fluid properties; skip-warnings returned, failure is fail-closed."""
    from cfdautopipe import materials as _materials
    from cfdautopipe import tools as _tools
    from cfdautopipe.errors import SolveError

    res = _tools.set_material(
        sess, material="",
        density=cfg.fluid.density, viscosity=cfg.fluid.viscosity,
        thermal_conductivity=cfg.fluid.thermal_conductivity,
        specific_heat=cfg.fluid.specific_heat,
        compressible=_materials.is_compressible(cfg))
    if not res.get("ok"):
        raise SolveError(f"物性应用失败：{res.get('error')}",
                         hint="核对 fluid.density/viscosity 等物性配置")
    data = res.get("data") or {}
    logger.info("material applied: %s %s", data.get("material"),
                data.get("applied"))
    return [str(w) for w in data.get("warnings") or []]


def _apply_solver_type(sess, cfg: SimulationConfig) -> List[str]:
    """Set the solver type (§13, write+read-back via the shared helper)."""
    from cfdautopipe import tools as _tools
    from cfdautopipe.errors import SolveError

    res = _tools.set_solver_type(sess, cfg.fluid.model)
    if not res.get("ok"):
        raise SolveError(f"求解器类型应用失败：{res.get('error')}",
                         hint="核对 fluid.model（读回不一致即 fail-closed）")
    data = res.get("data") or {}
    model, stype = data.get("model"), data.get("type")
    if model and stype and model != stype:
        logger.info("配置 %s 已映射为 %s（合法枚举翻译，非静默改写）",
                    model, stype)
    else:
        logger.info("solver type set to %s", stype or model)
    return [str(w) for w in data.get("warnings") or []]


def _apply_energy(sess, cfg: SimulationConfig) -> List[str]:
    """Enable the energy equation when configured; failure is fail-closed.

    Unconfigured (energy off) -> not called, no warning (reverse pin).
    """
    from cfdautopipe import tools as _tools
    from cfdautopipe.errors import SolveError

    if not cfg.fluid.energy:
        return []
    res = _tools.set_energy(sess, True)
    if not res.get("ok"):
        raise SolveError(f"能量方程启用失败：{res.get('error')}",
                         hint="核对 fluid.energy / 版本支持")
    logger.info("energy equation enabled=True")
    return []


def _apply_solver_time(sess, cfg: SimulationConfig) -> List[str]:
    """Set steady/transient (translated) + the transient time step when given.

    A skip/failure is no longer silent: it is returned as a config_warning
    (persistable via the account channel) so a "time-model not applied" run
    cannot report clean success (review 残留1).
    """
    from cfdautopipe import tools as _tools

    out: List[str] = []
    res = _tools.set_solver_time(sess, cfg.fluid.time)
    if res.get("ok"):
        logger.info("solver time set to %s", res.get("data"))
    else:
        w = f"求解时间模型未生效：{res.get('error')}"
        logger.warning("%s", w)
        out.append(w)
    if str(cfg.fluid.time).lower() == "transient" and cfg.solve.transient_time_step:
        r2 = _tools.set_transient_controls(
            sess, time_step=cfg.solve.transient_time_step)
        if r2.get("ok"):
            logger.info("transient time step set to %s",
                        cfg.solve.transient_time_step)
        else:
            w = f"瞬态时间步未生效：{r2.get('error')}"
            logger.warning("%s", w)
            out.append(w)
    return out


def _apply_restart(sess, cfg: SimulationConfig) -> List[str]:
    """A5: resume from ``solve.restart_file`` when it exists."""
    from cfdautopipe import tools as _tools

    p = cfg.solve.restart_file
    if not p or not os.path.isfile(p):
        return []          # nothing configured -> legitimately silent
    res = _tools.read_data(sess, p)
    if res.get("ok"):
        logger.info("resumed from data: %s", p)
        return []
    w = f"restart 读入未生效：{res.get('error')}"
    logger.warning("%s", w)
    return [w]


def _apply_initialize(sess, cfg: SimulationConfig) -> List[str]:
    """Initialize before iterating when the case has no data (or forced)."""
    from cfdautopipe import runpolicy, tools as _tools

    if not runpolicy.should_initialize(cfg):
        logger.info("initialize skipped (case has data or initialize=none)")
        return []          # legitimately skipped -> no warning
    method = runpolicy.initialize_method(cfg)
    res = _tools.initialize(sess, method=method)
    if res.get("ok"):
        logger.info("initialized (%s)", res.get("data"))
        return []
    w = f"初始化未生效：{res.get('error')}"
    logger.warning("%s", w)
    return [w]


def _may_skip(name: str, patterns) -> bool:
    import fnmatch

    pats = [str(x) for x in (patterns or [])]
    if not pats:
        return True
    return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in pats)


def _apply_boundary_conditions(sess, cfg: SimulationConfig) -> None:
    """Push cfg boundary settings onto the live session.

    Uses the shared :mod:`cfdautopipe.boundary` mapping (record == execute), so
    the direct path and the plan tool apply boundaries identically. A supported
    boundary that cannot be applied would silently produce a physically wrong
    solution, so it raises :class:`SolveError` and aborts the run (fail-closed).
    Unsupported types are logged and skipped (the capability matrix is partial).
    """
    from cfdautopipe import boundary
    from cfdautopipe.errors import SolveError

    bounds = cfg.boundary.boundaries or {}
    if not bounds:
        return
    # Phase 1: retype every configured zone BEFORE touching its family (Prime exports all as "wall").
    # Without this, pressure_far_field[...] is inactive and the farfield can never be set.
    for name, spec in bounds.items():
        if not isinstance(spec, dict):
            continue
        _want = boundary.normalize_type(spec.get("type"))
        if not boundary.is_supported(_want):
            continue
        _live = boundary.resolve_zone_name(sess.setup.boundary_conditions, str(name))
        if _live is None:
            if (str(cfg.boundary.missing_boundary_policy).lower() == "skip"
                    and _may_skip(str(name), cfg.boundary.missing_boundary_names)):
                logger.warning("boundary %r missing; skipped by policy=skip", name)
                cfg._skipped_boundaries = list(getattr(cfg, "_skipped_boundaries", [])) + [str(name)]
                continue
            raise SolveError(f"边界 '{name}'（{_want}）在网格中不存在",
                             hint="网格缺少该边界会让物理完全错误；请重新生成或改配置")
        try:
            sess.setup.boundary_conditions.set_zone_type(
                zone_list=[_live], new_type=_want)
            logger.info("zone type set: %s -> %s", _live, _want)
        except Exception as exc:  # noqa: BLE001
            logger.warning("set_zone_type(%s -> %s) failed: %s", _live, _want, exc)
    # Phase 2: apply the physical values.
    for name, spec in bounds.items():
        if not isinstance(spec, dict):
            continue
        btype = spec.get("type")
        if not boundary.is_supported(btype):
            logger.info("boundary %s (%s) has no apply mapping; skipped",
                        name, btype)
            continue
        # The solver case may name the zone differently (import name origin-airfoil_te vs final airfoil_te).
        live = boundary.resolve_zone_name(sess.setup.boundary_conditions, str(name))
        if live is None:
            logger.warning("boundary %r is not present in the solver case; skipped "
                           "(no silent physics invented)", name)
            continue
        _btype = boundary.normalize_type(spec.get("type"))
        if _btype in ("symmetry", "pressure-far-field", "pressure-farfield"):
            # phase 1 already performed this declared change; tell apply_boundary it is intentional
            spec = {**spec, "retype": True}
        try:
            boundary.apply_boundary(sess, live, spec)
        except Exception as exc:  # noqa: BLE001
            raise SolveError(
                f"边界 '{name}'（{btype}）施加失败",
                hint="请核对边界名称/类型与案例中的区域名一致；"
                     "未施加的边界会导致求解结果错误",
                detail=str(exc)) from exc
        logger.info("boundary applied: %s (%s)", name, btype)




_FORCE_UDF_TEMPLATE = """\
/* CFDAutoPipe force UDF: per-zone pressure force -> cfa_forces.csv
   Compile & run in Fluent (Define > User-Defined > Functions > Compiled):
     compile "cfa" "" "this_file.c" "cfa"
     load "cfa"
     execute-on-demand "cfa_forces::cfa"
   Zone ids default to the airfoil wall zones (adjust ZONE_IDS as needed).
*/
#include "udf.h"

DEFINE_ON_DEMAND(cfa_forces)
{
    Domain *d = Get_Domain(1);
    Thread *t;
    FILE *fp;
    int ids[] = {%(ids)s};
    int n = sizeof(ids) / sizeof(ids[0]);
    int i;
    face_t f;

    fp = fopen("cfa_forces.csv", "w");
    if (!fp) return;
    fprintf(fp, "zone_id,fx,fy,fz\\n");

    thread_loop_f(t, d)
    {
        int want = 0;
        real F[ND_ND];
        int tid = THREAD_ID(t);
        for (i = 0; i < n; i++) { if (ids[i] == tid) want = 1; }
        if (!want) continue;
        F[0] = 0.0; F[1] = 0.0; F[2] = 0.0;
        begin_f_loop(f, t)
        {
            real A[ND_ND];
            F_AREA(A, f, t);
            F[0] += F_P(f, t) * A[0];
            F[1] += F_P(f, t) * A[1];
            F[2] += F_P(f, t) * A[2];
        }
        end_f_loop(f, t)
        fprintf(fp, "%%d,%%.8g,%%.8g,%%.8g\\n", tid, F[0], F[1], F[2]);
    }
    fclose(fp);
    Message0("cfa_forces.csv written\\n");
}
"""




def _force_udf_c(cfg: SimulationConfig) -> str:
    ids = cfg.results.force_zone_ids or [8, 9, 10]
    return _FORCE_UDF_TEMPLATE % {"ids": ", ".join(str(int(i)) for i in ids)}




def _vec3(value: Any) -> Optional[List[float]]:
    """Coerce a 3-component list/tuple to ``[float, float, float]``."""
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return [float(value[0]), float(value[1]), float(value[2])]
        except (TypeError, ValueError):
            return None
    return None


def _fmt_vec(value: Any) -> str:
    if not value:
        return "(n/a)"
    return "(" + " ".join(f"{x:.6g}" for x in value) + ")"


def _axis_index(name: Any, default: int) -> int:
    """``"x"/"y"/"z"`` -> 0/1/2 (``default`` on anything else)."""
    try:
        return {"x": 0, "y": 1, "z": 2}[str(name or "").strip().lower()]
    except KeyError:
        return default


def _axis_vector(name: Any) -> List[float]:
    """Unit vector along the named axis (default z)."""
    v = [0.0, 0.0, 0.0]
    v[_axis_index(name, 2)] = 1.0
    return v


_ZONE_SEP_RE = re.compile(r"[_\-\s]+")
#: complete leading words treated as a generic wall prefix (never substring)
_WALL_PREFIXES = ("wall", "walls")


def _norm_zone(name: str) -> str:
    """Lower-case and drop ``_``/``-``/spaces: ``INLET_1`` -> ``inlet1``."""
    return _ZONE_SEP_RE.sub("", str(name).strip().lower())


def _strip_wall_prefix(name: str) -> str:
    """Drop a *complete* leading ``wall``/``walls`` word, then normalise.

    Only whole words are removed, so ``wall-aero`` -> ``aero`` but ``wallace``
    stays ``wallace`` and ``inlet`` is never touched.
    """
    parts = _ZONE_SEP_RE.split(str(name).strip().lower())
    if len(parts) >= 2 and parts[0] in _WALL_PREFIXES:
        return "".join(parts[1:])
    return _norm_zone(name)


def _resolve_force_zones(zones: List[str], raw_keys: List[str]):
    """Match configured wall names to report keys, tiered and non-fuzzy.

    Tiers: exact -> normalised -> wall-prefix-stripped. Returns
    ``(resolved, missing, ambiguous)`` where ``resolved`` maps a configured
    name to ``(raw_key, how)``. Two configured names resolving to the same zone
    are dropped as ambiguous (both go to ``missing``) rather than guessed.
    """
    exact = set(raw_keys)
    norm_map: Dict[str, List[str]] = {}
    strip_map: Dict[str, List[str]] = {}
    for k in raw_keys:
        norm_map.setdefault(_norm_zone(k), []).append(k)
        strip_map.setdefault(_strip_wall_prefix(k), []).append(k)

    resolved: Dict[str, Any] = {}
    missing: List[str] = []
    claimed: Dict[str, List[str]] = {}
    for zname in zones:
        key, how = None, ""
        if zname in exact:
            key, how = zname, "exact"
        else:
            cand = norm_map.get(_norm_zone(zname), [])
            if len(cand) == 1:
                key, how = cand[0], "normalized"
            else:
                cand = strip_map.get(_strip_wall_prefix(zname), [])
                if len(cand) == 1:
                    key, how = cand[0], "prefix"
        if key is None:
            missing.append(zname)
            continue
        claimed.setdefault(key, []).append(zname)
        resolved[zname] = (key, how)

    ambiguous: List[str] = []
    for key, names in claimed.items():
        if len(names) > 1:
            logger.warning("force zone ambiguous: %s all map to %r; skipping",
                           names, key)
            ambiguous.extend(names)
    for zname in ambiguous:
        resolved.pop(zname, None)
        if zname not in missing:
            missing.append(zname)
    return resolved, missing, ambiguous


def _live_wall_zones(sess: Any, cfg: SimulationConfig) -> List[str]:
    """Resolve configured names to live zones; fall back to the solver's real wall family.

    The mesh may name a wall ``airfoil_upper`` while the YAML calls it
    ``origin-airfoil_upper``.  Name repair is not a prefix hack: ask the live
    boundary-condition model for its wall family and use those actual names.
    """
    from cfdautopipe import boundary as _boundary

    bc = getattr(getattr(sess, "setup", None), "boundary_conditions", None)
    configured = [str(z) for z in (cfg.results.forces or [])]
    if bc is None:
        # test doubles / early sessions without a boundary model: keep configured names
        return configured
    live: List[str] = []
    for z in configured:
        hit = _boundary.resolve_zone_name(bc, z, "wall")
        if hit and hit not in live:
            live.append(hit)
    if not live:
        fam = _boundary._zone_families(bc)
        live = list(fam.get("wall") or [])
    return live


def _extract_forces(sess, cfg: SimulationConfig) -> Dict[str, Any]:
    """Force report via the PyFluent settings query (verified on 2025 R1).

    Uses ``results.report.get_forces`` which returns, per wall zone, the
    pressure / viscous / total force vectors; the requested zones are summed
    into the Net vectors. Configured names are matched to report keys through a
    tiered, non-fuzzy resolver (:func:`_resolve_force_zones`). This replaces the
    old TUI/transcript path, which could write an error transcript as if it were
    force data. On failure the result is explicitly marked
    ``forces_complete=False`` with a reason.
    """
    zones = list(cfg.results.forces or [])
    if not zones:
        return {"forces_complete": False, "zones": [],
                "error": "no wall zones configured (results.forces is empty)"}
    live_zones = _live_wall_zones(sess, cfg)
    if not live_zones:
        return {"forces_complete": False, "zones": zones,
                "error": f"no live wall zones exist in the case: {zones}"}
    ref = cfg.results.reference or {}
    center = _vec3(cfg.results.moment_center) or [0.0, 0.0, 0.0]
    mom_axis = _axis_vector(ref.get("moment_axis", "z"))
    force_args: Dict[str, Any] = dict(
        option="forces", domain="mixture", wall_zones=live_zones,
        direction_vector=[1.0, 0.0, 0.0],
        momentum_center=center, momentum_axis=mom_axis)
    # pressure_coordinate/coordinate_value select a 3D plane slice; 2D Fluent
    # exposes no such parameter and the 2D query rejects it.
    if str(getattr(cfg, "dimension", "3d") or "3d").lower() != "2d":
        force_args.update(pressure_coordinate="z", coordinate_value=0.0)
    try:
        raw = sess.settings.results.report.get_forces(**force_args)
    except Exception as exc:  # noqa: BLE001
        logger.info("get_forces failed: %s", exc)
        return {"forces_complete": False, "zones": zones,
                "error": f"get_forces failed: {exc}"}
    if not isinstance(raw, dict) or not raw:
        return {"forces_complete": False, "zones": zones,
                "error": "get_forces returned no data (unsolved case?)"}

    resolved, missing, ambiguous = _resolve_force_zones(live_zones, list(raw.keys()))
    net_p = [0.0, 0.0, 0.0]
    net_v = [0.0, 0.0, 0.0]
    per_zone: Dict[str, Any] = {}
    zone_matches: Dict[str, str] = {}
    # sum only the resolved wall zones; ignore Fluent's own "net" aggregate keys
    # so they cannot be double-counted.
    for zname, (key, how) in resolved.items():
        zdata = raw.get(key)
        if not isinstance(zdata, dict):
            missing.append(zname)
            continue
        if how != "exact":
            logger.info("force zone fuzzy match: 配置 %r ↔ zone %r (%s)",
                        zname, key, how)
        p = _vec3(zdata.get("pressure-force"))
        v = _vec3(zdata.get("viscous-force"))
        t = _vec3(zdata.get("total-force"))
        per_zone[str(zname)] = {"pressure": p, "viscous": v, "total": t,
                                "matched_zone": key, "match": how}
        zone_matches[str(zname)] = key
        for i in range(3):
            if p:
                net_p[i] += p[i]
            if v:
                net_v[i] += v[i]
    if not per_zone:
        return {"forces_complete": False, "zones": zones,
                "missing_zones": missing, "ambiguous_zones": ambiguous,
                "error": f"none of the wall zones were found in the report: {zones}"}
    net_t = [net_p[i] + net_v[i] for i in range(3)]
    if missing:
        logger.warning("force report missing zones: %s", missing)
    out: Dict[str, Any] = {
        "method": "get_forces",
        "forces_complete": True,
        "zones": zones,
        "net_pressure": net_p,
        "net_viscous": net_v,
        "net_total": net_t,
        "per_zone": per_zone,
        "missing_zones": missing,
        "ambiguous_zones": ambiguous,
        "zone_matches": zone_matches,
    }
    # auto CL/CD from the net total force when reference values are given
    try:
        v = float(ref.get("velocity", 0) or 0)
        rho = float(ref.get("density", 0) or 0)
        area = float(ref.get("area", 0) or 0)
        if v > 0 and rho > 0 and area > 0:
            q = 0.5 * rho * v * v * area
            li = _axis_index(ref.get("lift_axis", "y"), 1)
            di = _axis_index(ref.get("drag_axis", "x"), 0)
            flow_dir = []
            for _spec in (getattr(getattr(cfg, "boundary", None), "boundaries", None) or {}).values():
                if isinstance(_spec, dict) and _spec.get("flow_direction"):
                    flow_dir = _spec.get("flow_direction") or []
                    break
            # Project onto the actual freestream, not the mesh X axis. At 3 deg AoA the
            # Y force is ~950 N; using Fx alone flips the sign of a small positive drag.
            if len(flow_dir) >= 2:
                fx, fy = float(flow_dir[0]), float(flow_dir[1])
                norm = (fx * fx + fy * fy) ** 0.5 or 1.0
                fx, fy = fx / norm, fy / norm
                out["CL"] = (-net_t[di] * fy + net_t[li] * fx) / q
                out["CD"] = (net_t[di] * fx + net_t[li] * fy) / q
                out["flow_direction"] = [fx, fy]
            else:
                out["CL"] = net_t[li] / q
                out["CD"] = net_t[di] / q
            out["coefficient_axes"] = {"lift": "xyz"[li], "drag": "xyz"[di]}
    except (TypeError, ValueError) as exc:
        logger.info("CL/CD compute skipped: %s", exc)
    return out


def format_forces(forces: Dict[str, Any], lang: str = "zh") -> str:
    """Render a force report; explicitly flags incomplete data."""
    if not forces:
        return ""
    if not forces.get("forces_complete"):
        zones = forces.get("zones") or []
        if not zones:
            # configuration gap, not a solve failure - say so plainly
            return ("受力报告未生成：未配置受力面（results.forces 为空）。\n"
                    "下一步：在⑥步「受力报告面」填入壁面名（可用⑤步读取的"
                    "边界名），或先载入/求解一个 case。")
        text = ("受力报告不完整：配置的受力面未匹配到可用的力数据。\n"
                f"原因：{forces.get('error', 'unknown')}\n"
                f"配置的壁面：{', '.join(zones)}\n")
        if forces.get("ambiguous_zones"):
            text += f"歧义壁面（归一化后同名）：{', '.join(forces['ambiguous_zones'])}\n"
        if forces.get("missing_zones"):
            text += f"未命中壁面：{', '.join(forces['missing_zones'])}\n"
        return text + "下一步：核对壁面名是否正确，并确认案例已求解。"
    lines = [
        "受力报告（Fluent get_forces，domain=mixture）",
        f"壁面：{', '.join(forces.get('zones') or [])}",
        "",
        "Net（所有壁面合力，单位 N）",
        f"  Net Pressure : {_fmt_vec(forces.get('net_pressure'))}",
        f"  Net Viscous  : {_fmt_vec(forces.get('net_viscous'))}",
        f"  Net Total    : {_fmt_vec(forces.get('net_total'))}",
    ]
    if "CL" in forces:
        lines.append(f"  CL={forces['CL']:.6g}   CD={forces['CD']:.6g}")
    lines += ["", "分壁面（pressure / viscous / total，单位 N）"]
    for name, z in (forces.get("per_zone") or {}).items():
        lines.append(f"  {name}: P={_fmt_vec(z.get('pressure'))} "
                     f"V={_fmt_vec(z.get('viscous'))} "
                     f"T={_fmt_vec(z.get('total'))}")
    fuzzy = {c: z for c, z in (forces.get("zone_matches") or {}).items() if c != z}
    if fuzzy:
        lines += ["", "壁面名匹配（非精确，力来自右侧 zone）"]
        lines += [f"  {c} ↔ {z}" for c, z in fuzzy.items()]
    ambiguous = forces.get("ambiguous_zones") or []
    if ambiguous:
        lines += ["", f"歧义壁面（归一化后同名，未计入）：{', '.join(ambiguous)}"]
    if forces.get("missing_zones"):
        lines += ["", f"未命中壁面：{', '.join(forces['missing_zones'])}"]
    return "\n".join(lines)




def _extract_moments(sess: Any, cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    """C10: moments report via ``get_forces(option="moments")`` (probed).

    Returns per-zone + net total moment (and coefficient); ``None`` when no
    moment surfaces are configured. Center/axis come from the config.
    """
    zones = list(cfg.results.moments or [])
    if not zones:
        return None
    ref = cfg.results.reference or {}
    center = _vec3(cfg.results.moment_center) or [0.0, 0.0, 0.0]
    axis = _axis_vector(ref.get("moment_axis", "z"))
    moment_args: Dict[str, Any] = dict(
        option="moments", domain="mixture", wall_zones=zones,
        direction_vector=[1.0, 0.0, 0.0], momentum_center=center,
        momentum_axis=axis)
    if str(getattr(cfg, "dimension", "3d") or "3d").lower() != "2d":
        moment_args.update(pressure_coordinate="z", coordinate_value=0.0)
    try:
        raw = sess.settings.results.report.get_forces(**moment_args)
    except Exception as exc:  # noqa: BLE001
        return {"moments_complete": False, "zones": zones,
                "error": f"get_forces(moments) failed: {exc}"}
    if not isinstance(raw, dict) or not raw:
        return {"moments_complete": False, "zones": zones,
                "error": "get_forces(moments) returned no data (unsolved case?)"}
    resolved, missing, ambiguous = _resolve_force_zones(zones, list(raw.keys()))
    net = [0.0, 0.0, 0.0]
    coeff = [0.0, 0.0, 0.0]
    per: Dict[str, Any] = {}
    for zname, (key, how) in resolved.items():
        zdata = raw.get(key)
        if not isinstance(zdata, dict):
            missing.append(zname)
            continue
        t = _vec3(zdata.get("total-moment"))
        c = _vec3(zdata.get("total-moment-coeff"))
        per[str(zname)] = {"total_moment": t, "total_moment_coeff": c,
                           "matched_zone": key, "match": how}
        for i in range(3):
            if t:
                net[i] += t[i]
            if c:
                coeff[i] += c[i]
    if not per:
        return {"moments_complete": False, "zones": zones,
                "missing_zones": missing, "ambiguous_zones": ambiguous,
                "error": f"none of the moment zones were found: {zones}"}
    return {"moments_complete": True, "zones": zones, "center": center,
            "axis": axis, "net_total_moment": net,
            "net_total_moment_coeff": coeff, "per_zone": per,
            "missing_zones": missing, "ambiguous_zones": ambiguous}


def format_moments(m: Optional[Dict[str, Any]]) -> str:
    """Render the moments report (explicitly flags incomplete data)."""
    if not m:
        return ""
    if not m.get("moments_complete"):
        return ("力矩报告未生成/不完整：" + str(m.get("error", "unknown"))
                + "\n下一步：在⑥步「力矩面」填壁面名（可用⑤步读取的边界名）。")
    lines = ["力矩报告（Fluent get_forces option=moments，domain=mixture）",
             f"力矩中心：{_fmt_vec(m.get('center'))}   "
             f"力矩轴：{_fmt_vec(m.get('axis'))}",
             f"Net 总力矩：{_fmt_vec(m.get('net_total_moment'))}",
             f"Net 力矩系数：{_fmt_vec(m.get('net_total_moment_coeff'))}",
             "", "分壁面（total-moment / total-moment-coeff）"]
    for name, z in (m.get("per_zone") or {}).items():
        lines.append(f"  {name}: M={_fmt_vec(z.get('total_moment'))} "
                     f"Cm={_fmt_vec(z.get('total_moment_coeff'))}")
    if m.get("missing_zones"):
        lines += ["", f"未命中壁面：{', '.join(m['missing_zones'])}"]
    if m.get("ambiguous_zones"):
        lines += ["", f"歧义壁面（归一化后同名，未计入）："
                      f"{', '.join(m['ambiguous_zones'])}"]
    return "\n".join(lines)


def _extract_yplus(sess: Any, cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    """C2: measured wall y+ per force surface (probed query)."""
    surfaces = _live_wall_zones(sess, cfg)
    if not surfaces:
        return {"complete": False, "surfaces": [],
                "error": "no live wall zones exist in the case"}
    try:
        raw = sess.settings.results.report.surface_integrals.get_area_weighted_avg(
            surface_names=surfaces, report_of="y-plus")
    except Exception as exc:  # noqa: BLE001
        return {"complete": False, "surfaces": surfaces, "error": str(exc)}
    vals = dict(raw) if isinstance(raw, dict) else {}
    net = vals.pop("Net", None)
    return {"complete": bool(vals), "surfaces": surfaces, "per_surface": vals,
            "net": net}


def format_yplus(y: Optional[Dict[str, Any]]) -> str:
    """Render the y+ report (C2 closed loop with the first-height advice)."""
    if not y:
        return ""
    if not y.get("complete"):
        return ("y+ 报告无法生成：" + str(y.get("error", "无可用壁面/场"))
                + "（湍流模型下、且案例已求解时可提取）")
    lines = ["壁面 y+ 实测（Fluent surface-integrals area-weighted-avg y-plus）"]
    if y.get("net") is not None:
        lines.append(f"  Net: {y['net']:.4g}")
    for name, val in (y.get("per_surface") or {}).items():
        lines.append(f"  {name}: {val}")
    return "\n".join(lines)


def _safe_token(s: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", str(s)).strip("_") or "x"


def _export_contours(sess: Any, cfg: SimulationConfig, out_root: Path,
                     files: List[str]) -> List[str]:
    """B6: export the configured contour fields as PNGs (probe-confirmed).

    Returns the list of FAILED fields (empty = all ok). A partial failure is
    surfaced per-item (which field, why) instead of being silently skipped to
    an overall ok - the caller records it as visible damage.
    """
    cont = cfg.results.contours or {}
    if not cont.get("enabled"):
        return []
    from cfdautopipe import tools as _tools

    fields = cont.get("fields") or ["pressure"]
    surfs = [str(s) for s in (cont.get("surfaces") or []) if str(s).strip()]
    failures: List[str] = []
    for f in fields:
        png = out_root / f"{cfg.name}_{_safe_token(f)}_contour.png"
        res = _tools.export_contour(sess, str(png), str(f), surfs)
        if res.get("ok"):
            files.append(str(png))
            logger.info("contour written: %s", png)
        else:
            failures.append(f"{f}: {res.get('error')}")
            logger.warning("contour export failed: %s", failures[-1])
    return failures


def list_case_zones(case_file: str, dimension: str = "3d") -> List[str]:
    """List boundary zone names from an existing case (thin wrapper).

    Single source of truth: delegates to :func:`list_case_context` (same session
    also yields ``zone_types``), so callers cannot drift onto a second path.
    Best-effort: returns [] when PyFluent/ANSYS is unavailable.
    """
    return list(list_case_context(case_file, dimension).get("zones", []) or [])


def zones_of_type(zone_types: Dict[str, str], btype: str) -> List[str]:
    """Zone names whose BC type equals ``btype`` (type-based, never name-based).

    Used for the force-surface default (Q6): the wall set is a *fact* read from
    the case, not a name guess - so names like ``farfield``/``sym`` on a wall
    zone are included, and a name containing "wall" on a non-wall zone is not.
    """
    want = str(btype or "").lower()
    return [z for z, t in (zone_types or {}).items()
            if str(t or "").lower() == want]




def list_case_report_definitions(case_file: str,
                                 dimension: str = "3d") -> List[str]:
    """Report-definition names available in a case (A4 monitor gate).

    Best-effort: returns ``[]`` when PyFluent/ANSYS is unavailable. Mirrors
    :func:`list_case_zones` (the zone gate) so the monitor gate has the same
    discovery-based shape.
    """
    return list_case_context(case_file, dimension).get("reports", [])


def list_case_context(case_file: str, dimension: str = "3d") -> Dict[str, Any]:
    """Read a case's zone names AND report-definition names in one session.

    One Fluent launch serves both the boundary-name gate and the A4 monitor
    gate. Returns ``{"zones": [...], "reports": [...]}`` (best-effort).
    """
    from cfdautopipe import solver_backend as _sb

    if not _sb.is_fake_selected() and not _sb.real_backend_available(launch_fluent):
        try:
            import ansys.fluent.core as _fl  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            # The reason travels with the result: a caller that only sees empty lists cannot tell
            # "no zones" from "the launcher never ran", and the UI then reports a silent empty model.
            return {"zones": [], "reports": [], "error": f"pyfluent unavailable: {exc!r}"}
    sess = None
    error = ""
    zones: List[str] = []
    reports: List[str] = []
    zone_types: Dict[str, str] = {}
    lines: List[str] = []
    cb = None
    try:
        sess = _launch_solver_session(
            None, dimension=2 if dimension == "2d" else 3, mode="solver",
            ui_mode="no_gui", precision="double", start_timeout=600,
            cleanup_on_exit=True)
        try:
            cb = sess.transcript.register_callback(lambda m: lines.append(str(m)))
            sess.transcript.start()
        except Exception:  # noqa: BLE001
            cb = None
        sess.tui.file.read_case(r'"%s"' % case_file)
        # Extents in the SAME session: a second Fluent launch just for /mesh/check cost ~25 s per click.
        try:
            sess.tui.mesh.check()
        except Exception as exc:  # noqa: BLE001
            lines.append(str(exc))
        try:
            bc = sess.setup.boundary_conditions
            for fam in list(bc()):
                zones.append(str(fam))
                try:
                    node = getattr(bc, fam)
                    for z in list(node()):
                        zones.append(str(z))
                        # Q5: the BC family IS the boundary type (single source
                        # of truth: "wall" family -> zone is a wall).
                        zone_types[str(z)] = str(fam)
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            error = f"zone listing failed: {exc!r}"
            logger.info("zone listing via settings failed: %r", exc)
        try:
            from cfdautopipe import tools as _tools

            reports = _tools._available_report_definitions(sess)
        except Exception as exc:  # noqa: BLE001
            logger.info("report-definition listing failed: %r", exc)
    except Exception as exc:  # noqa: BLE001
        # str(exc) is empty for some launcher failures (observed: RuntimeError from the websocket
        # layer), so repr() is recorded - otherwise the log line says "failed:" and nothing else.
        error = f"{type(exc).__name__}: {exc!r}"
        logger.info("list_case_context failed: %s", error)
    finally:
        if sess is not None:
            if cb is not None:
                try:
                    sess.transcript.stop()
                    sess.transcript.unregister_callback(cb)
                except Exception:  # noqa: BLE001
                    pass
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass
    seen = []
    for n in zones:
        n = n.strip()
        if n and n not in seen:
            seen.append(n)
    out = {"zones": seen, "reports": reports, "zone_types": zone_types}
    if lines:
        try:
            from cfdautopipe.fluent_mesh import _parse_domain_extents

            bbox = _parse_domain_extents("\n".join(lines))
            if bbox:
                out["bbox"] = bbox
                out["bbox_unit"] = "m"      # /mesh/check reports metres
        except Exception:  # noqa: BLE001
            pass
    if error:
        out["error"] = error
    return out


def read_case_bounds(case_file: str, dimension: str = "3d") -> Dict[str, Any]:
    """Read the mesh domain extents (bounding box) from an existing case.

    Returns e.g. ``{"x": (min, max), "x_extent": ...}``; the X extent is a
    good proxy for the airfoil chord in typical 2D/3D NACA cases.
    """
    import re

    from cfdautopipe import solver_backend as _sb

    if not _sb.is_fake_selected() and not _sb.real_backend_available(launch_fluent):
        try:
            import ansys.fluent.core as _fl  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "message": f"read_case_bounds failed: {exc}"}
    lines: List[str] = []
    sess = None
    try:
        sess = _launch_solver_session(
            None, dimension=2 if dimension == "2d" else 3, mode="solver",
            ui_mode="no_gui", precision="double", start_timeout=600,
            cleanup_on_exit=True)
        cb = None
        try:
            cb = sess.transcript.register_callback(lambda m: lines.append(str(m)))
            sess.transcript.start()
        except Exception:  # noqa: BLE001
            pass
        sess.tui.file.read_case(r'"%s"' % case_file)
        for cmd in ("check", "size_info"):
            try:
                getattr(sess.tui.mesh, cmd)()
                break
            except Exception as exc:  # noqa: BLE001
                lines.append(str(exc))
        if cb is not None:
            try:
                sess.transcript.stop()
                sess.transcript.unregister_callback(cb)
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": f"read_case_bounds failed: {exc}"}
    finally:
        if sess is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass

    text = "\n".join(lines)
    out: Dict[str, Any] = {"success": True}
    for axis in "xyz":
        m = re.search(
            rf"{axis}-coordinate:\s*min\s*\([^)]*\)\s*=\s*([-\d.eE+]+)\s*,\s*"
            rf"max\s*\([^)]*\)\s*=\s*([-\d.eE+]+)", text)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
            out[axis] = (lo, hi)
            out[f"{axis}_extent"] = hi - lo
    if "x_extent" not in out:
        out["success"] = False
        out["message"] = "could not parse mesh extents"
        out["tail"] = text[-600:]
    return out




def _write_residual_meta(out_root: Path, name: str,
                         meta: Dict[str, Any]) -> str:
    """Persist the residual provenance sidecar; returns the path (or "")."""
    path = out_root / f"{name}_residuals.meta.json"
    try:
        path.write_text(json.dumps(meta, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        return str(path)
    except OSError as exc:  # noqa: BLE001
        logger.info("residual meta write skipped: %s", exc)
        return ""


def _config_static_warnings(cfg: SimulationConfig) -> List[str]:
    """Config-level warnings independent of any run step.

    mesh.refinement: projected (value preserved round-trip) but has NO consumer
    -> persistence != consumption; warn the user it does not take effect.
    """
    out: List[str] = []
    if cfg.mesh.refinement:
        out.append("mesh.refinement 当前版本无消费者、设置暂不生效（值已保留），"
                   "请改用 mesh.refinements")
    if cfg.boundary.use_case_bcs:
        from cfdautopipe.validation import (VALIDATION_MSG_DUAL_BC_DECL,
                                            VALIDATION_MSG_USE_CASE_BCS)
        # same wording source as the validator; channel may differ.
        out.append(VALIDATION_MSG_DUAL_BC_DECL if cfg.boundary.boundaries
                   else VALIDATION_MSG_USE_CASE_BCS)
    return out


def _collect_config_warnings(results: Sequence[Dict[str, Any]]) -> List[str]:
    """Pull per-step config SKIP warnings (data.warnings) from plan results.

    Missing-mapping skips (model/property) are legitimate but invisible otherwise
    -> collected so the run report / batch CSV can show "wrong physics" per case.
    """
    out: List[str] = []
    for r in results or []:
        d = r.get("data")
        if isinstance(d, dict):
            out += [str(w) for w in (d.get("warnings") or [])]
    return out


_ACTIVE_VERIFIED_SOLVER_TOKENS: Dict[Any, int] = {}


def _mint_verified_solver_token(cfg: Any) -> object:
    """Mint the non-default internal token passed from ``execute`` to solver
    primitives after ``execute`` verified the approval record against ``cfg``.

    It is deliberately an opaque object registered for this exact live cfg
    instance: there is no boolean ``approved=True`` bypass and a stale/forged
    token is rejected by :func:`_solver_approval_refusal`.
    """
    token = object()
    _ACTIVE_VERIFIED_SOLVER_TOKENS[token] = id(cfg)
    return token


def _revoke_verified_solver_token(token: Any) -> None:
    _ACTIVE_VERIFIED_SOLVER_TOKENS.pop(token, None)


def _verified_solver_token_valid(cfg: Any, token: Any) -> bool:
    return (token is not None
            and _ACTIVE_VERIFIED_SOLVER_TOKENS.get(token) == id(cfg))


def _solver_approval_refusal(
    cfg: Any,
    *,
    approval: Optional[Dict[str, Any]] = None,
    approval_file: Optional[str] = None,
    _verified_token: Optional[Any] = None,
    caller: str = "solver",
) -> Optional[Dict[str, Any]]:
    """Fail-closed gate for the low-level real-solver primitives.

    Direct callers must supply ``approval`` (a verified per-run record) or
    ``approval_file`` (bound to the current cfg incl. YAML/config/budget/
    output_dir).  ``execute`` passes ``_verified_token`` after its own gate so
    legitimate execute runs do not require re-approval (and remain valid when
    execute resolves a case path or runs the auto-mesh stage).
    """
    from cfdautopipe import run_approval as _run_approval

    def _rejected(exc: Any) -> Dict[str, Any]:
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "code": exc.code, "name": getattr(cfg, "name", None),
            "message": f"{caller} not started: approval rejected [{exc.code}] {exc}",
            "approval_required": True, "requires_user_confirmation": True,
            "heavy_started": False, "run_registered": False, "files": [],
            "approval": _run_approval.rejection_summary(exc),
        }

    if _verified_token is not None:
        if _verified_solver_token_valid(cfg, _verified_token):
            return None
        return _rejected(_run_approval.ApprovalError(
            "internal verified approval token is invalid or expired",
            "approval_token_invalid"))

    file_arg = str(approval_file).strip() if approval_file else ""
    if approval is not None and file_arg:
        return _rejected(_run_approval.ApprovalError(
            "pass either approval or approval_file, not both",
            "approval_args_conflict"))
    if file_arg:
        try:
            _run_approval.verify_approval_file(file_arg, cfg)
        except _run_approval.ApprovalError as exc:
            return _rejected(exc)
        except OSError as exc:
            return _rejected(_run_approval.ApprovalError(
                f"approval file is unreadable: {exc}", "approval_file_invalid"))
        return None
    if approval is not None:
        try:
            _run_approval.verify_approval_record(approval, cfg)
        except _run_approval.ApprovalError as exc:
            return _rejected(exc)
        return None

    msg = (f"{caller}: {_run_approval.APPROVAL_REQUIRED_MESSAGE} "
           "Direct low-level calls must pass approval=<verified run_approval "
           "record> or approval_file=<approval.json>.")
    return {
        "success": False, "ok": False, "status": "approval_required",
        "code": "approval_required", "name": getattr(cfg, "name", None),
        "message": msg, "approval_required": True,
        "requires_user_confirmation": True, "heavy_started": False,
        "run_registered": False, "files": [],
        "approval": _run_approval.required_summary(msg),
    }


def run_fluent_plan(cfg: SimulationConfig,
                    on_progress: Optional[Any] = None,
                    pause_event: Optional[Any] = None,
                    on_step: Optional[Any] = None,
                    on_status: Optional[Any] = None,
                    run_id: Optional[str] = None,
                    *,
                    approval: Optional[Dict[str, Any]] = None,
                    approval_file: Optional[str] = None,
                    _verified_token: Optional[Any] = None) -> Dict[str, Any]:
    """Plan-driven real run: launch -> tools.apply_plan -> post-processing.

    Real execution requires explicit per-run approval: direct callers pass
    ``approval`` (a run_approval record) or ``approval_file`` bound to ``cfg``;
    without it this returns structured ``approval_required`` before any mkdir,
    Fluent launch, progress store or snapshot write.  ``execute`` passes its
    already-verified internal token.

    ``on_progress(done, total)`` is called while iterating (parsed from the
    Fluent transcript) so the GUI can show remaining steps.
    ``on_step(step, result)`` streams each step result live (A3);
    ``on_status(text)`` reports launch/stage text before the long wait.
    """
    _refusal = _solver_approval_refusal(
        cfg, approval=approval, approval_file=approval_file,
        _verified_token=_verified_token, caller="run_fluent_plan")
    if _refusal is not None:
        return _refusal

    import re
    import threading
    import time as _time
    import uuid as _uuid

    from cfdautopipe import solver_backend as _sb
    from cfdautopipe import tools
    from cfdautopipe.run_snapshot import now_iso as _now_iso

    _selection = _sb.select_backend(cfg, None)
    _simulated = bool(_selection.simulated)
    _scenario = _selection.scenario if _simulated else None
    out_root = Path(cfg.output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    _slice_step: Any = None
    _slice_time: Any = None
    sess = None
    files: List[str] = []
    trans: List[str] = []
    stop_poll = threading.Event()
    res_meta: Optional[Dict[str, Any]] = None
    res_meta_written = False
    iteration_started = False
    _residual_series: Optional[Dict[str, Any]] = None
    _t0 = _time.monotonic()
    _started_at = _now_iso()
    _snap_run_id = run_id or getattr(cfg, "_cfa_run_id", None) or _uuid.uuid4().hex[:12]

    def _write_meta(meta: Dict[str, Any]) -> str:
        payload = dict(meta)
        if _simulated:
            payload.update({"simulated": True, "backend": "fake"})
            if _scenario:
                payload["scenario"] = _scenario
        return _write_residual_meta(out_root, cfg.name, payload)
    # Generic run -> shared read-only workbench job store (best-effort; the
    # adapter never raises and never changes the solve result).
    try:
        from cfdautopipe.run_progress import GenericRunProgress

        progress = GenericRunProgress(cfg, started_at=_started_at, t0_mono=_t0)
    except Exception:  # noqa: BLE001
        progress = None
    progress_result: Optional[Dict[str, Any]] = None

    def _snapshot_result(result: Dict[str, Any], *,
                         forces: Optional[Dict[str, Any]] = None,
                         moments: Optional[Dict[str, Any]] = None,
                         stage: str = "solve",
                         provenance_source: str = "service.solve.run_fluent_plan"
                         ) -> Dict[str, Any]:
        """Write this run's solver-side snapshot; non-fatal if disk write fails."""
        try:
            from cfdautopipe.run_snapshot import write_run_snapshot

            if _simulated:
                _sb.mark_simulated_result(result, scenario=_scenario)
            path = write_run_snapshot(
                cfg, result, run_id=_snap_run_id, started_at=_started_at,
                finished_at=_now_iso(),
                wall_time_s=max(0.0, _time.monotonic() - _t0),
                stage=stage, forces=forces, moments=moments,
                res_meta=res_meta, residual_series=_residual_series,
                provenance_source=provenance_source)
            result["snapshot_path"] = str(path)
        except Exception as exc:  # noqa: BLE001 - never fail the solve on snapshot I/O
            logger.warning("result snapshot write failed (non-fatal): %s", exc)
            result["snapshot_path"] = None
            result["snapshot_error"] = f"{type(exc).__name__}: {exc}"
            result["snapshot_attempted"] = True
        return result

    def _on_step(step: Dict[str, Any], res: Dict[str, Any]) -> None:
        nonlocal iteration_started
        if step.get("tool") == "iterate":
            iteration_started = True
        if progress is not None:
            try:
                progress.on_step(step, res)
            except Exception:  # noqa: BLE001
                pass
        if on_step is not None:
            try:
                on_step(step, res)
            except Exception:  # noqa: BLE001
                pass

    try:
        if on_status is not None:
            try:
                on_status("启动 Fluent（最长 600s）…")
            except Exception:  # noqa: BLE001
                pass
        sess = _launch_solver_session(
            cfg, dimension=2 if cfg.dimension == "2d" else 3, mode="solver",
            ui_mode="no_gui", precision="double",
            processor_count=cfg.solve.parallel or 2,
            start_timeout=600, cleanup_on_exit=True)
        if progress is not None:
            try:
                progress.session_launched()
            except Exception:  # noqa: BLE001
                pass
        try:
            sess._cfa_missing_policy = str(cfg.boundary.missing_boundary_policy)
            sess._cfa_missing_names = list(cfg.boundary.missing_boundary_names)
        except Exception:  # noqa: BLE001
            pass
        cb_id = None
        try:
            cb_id = sess.transcript.register_callback(
                lambda m: trans.append(str(m)))
            try:
                sess.transcript.start()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

        def _poll() -> None:
            total = cfg.solve.max_iterations or 0
            seen = 0
            while not stop_poll.is_set():
                done = 0
                for ln in trans[-200:]:
                    m = re.match(r"\s*(\d+)\s+[-+0-9.eE]+", ln)
                    if m:
                        try:
                            done = max(done, int(m.group(1)))
                        except ValueError:
                            pass
                if done > seen and total:
                    seen = done
                    if progress is not None:
                        try:
                            progress.on_iteration(done, total)
                        except Exception:  # noqa: BLE001
                            pass
                    if on_progress:
                        try:
                            on_progress(done, total)
                        except Exception:  # noqa: BLE001
                            pass
                stop_poll.wait(2.0)

        from cfdautopipe import planner

        plan = planner.inject_initialize(cfg, planner.default_plan(cfg))
        _unit_scale = {"mm": 0.001, "cm": 0.01, "m": 1.0, "meter": 1.0,
                       "in": 0.0254, "inch": 0.0254}.get(
                           str(cfg.geometry.units).lower(), 1.0)
        for _st in plan:
            if _st.get("tool") == "read_case":
                _st.setdefault("args", {})["scale"] = _unit_scale
        _is_transient = str(getattr(cfg.fluid, "time", "")).strip().lower() == "transient"
        _iter_idx = next((i for i, st in enumerate(plan) if st.get("tool") == "iterate"), None)
        # In Fluent transient mode ``solve.iterate(M)`` only performs M inner
        # iterations inside the CURRENT time step (measured: three calls merely
        # continued the same time step's residual table).  Advancing N real
        # time steps with up to M inner iterations each is the TUI command
        # ``dual_time_iterate(N, M)``.  The steady plan calls iterate once, so
        # a transient run is driven one time step at a time here, honouring
        # solve.max_iterations == number of time steps (YAML budget).
        poller = None
        if not (_is_transient and _iter_idx is not None):
            poller = threading.Thread(target=_poll, daemon=True)
            poller.start()
            results = tools.apply_plan(sess, plan, pause_event=pause_event,
                                       on_step=_on_step)
        else:
            iter_plan_step = plan[_iter_idx]
            pre_results = tools.apply_plan(sess, plan[:_iter_idx],
                                           pause_event=pause_event, on_step=_on_step)
            results = list(pre_results)
            _pre_failed = [r for r in pre_results if not r.get("ok")]
            _total_steps = int((iter_plan_step.get("args") or {}).get("n") or 0)
            _stall_timeout = (iter_plan_step.get("args") or {}).get("stall_timeout")
            _dt = float(cfg.solve.transient_time_step or 0.0)
            _inner = None
            _inner_source = "settings.solution.run_calculation.transient_controls.max_iter_per_time_step"
            _tc = None
            try:
                _tc = sess.settings.solution.run_calculation.transient_controls
            except Exception:  # noqa: BLE001
                _tc = None
            if _tc is not None:
                for _attr in ("max_iter_per_time_step", "max_iterations_per_time_step"):
                    try:
                        _val = getattr(_tc, _attr)
                        _inner = int(_val() if callable(_val) else _val)
                        _inner_source = f"settings.solution.run_calculation.transient_controls.{_attr}"
                        break
                    except Exception:  # noqa: BLE001
                        continue
            if not _inner or _inner <= 0:
                _inner = 20
                _inner_source = "default(20): max iterations per time step unreadable"
            logger.info("transient driver: %d time steps, dt=%s s, %d inner iterations/step (%s)",
                        _total_steps, _dt, _inner, _inner_source)

            def _flush_history(path, payload, final=False):
                try:
                    tmp = path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                                   encoding="utf-8")
                    tmp.replace(path)
                except Exception as exc:  # noqa: BLE001 - never fail the solve on history I/O
                    logger.info("force history write failed: %s", exc)

            if _pre_failed or _total_steps <= 0:
                _iter_res = {"step": iter_plan_step, "ok": False,
                             "code": "solve_iterate_error", "status": "error",
                             "error": ("transient setup step failed before first time step"
                                       if _pre_failed else "transient run has zero time steps"),
                             "data": {"n": _inner, "residuals": {}, "converged": False,
                                      "diverged": False, "timeout": False, "errored": True}}
                results.append(_iter_res)
            else:
                _fh_path = out_root / f"{cfg.name}_force_history.json"
                _fh = {"name": cfg.name, "case_file": str(cfg.case_file or ""),
                       "restart_file": cfg.solve.restart_file or None,
                       "dimension": cfg.dimension,
                       "time_step_s": _dt, "inner_iterations_per_step": _inner,
                       "inner_iterations_source": _inner_source,
                       "planned_time_steps": _total_steps,
                       "start_time_s": None, "time_source": None,
                       "reference": dict(cfg.results.reference or {}),
                       "started_at": _now_iso(), "history": []}
                _flush_history(_fh_path, _fh)
                _watch = None
                try:
                    from cfdautopipe.field_watch import FieldHistoryRecorder

                    _watch = FieldHistoryRecorder(cfg, out_root)
                    if not _watch.enabled:
                        _watch = None
                except Exception as _watch_exc:  # noqa: BLE001 - watch is best-effort
                    logger.info("field watch disabled for this run: %s", _watch_exc)
                    _watch = None
                _agg_last: Dict[str, List[float]] = {}
                _steps_done = 0
                _iter_failed: Optional[tuple] = None
                _t_steps = _time.monotonic()
                # Physical time: prefer the solver's own "Flow time = Xs, time
                # step = N" transcript line of each step (restart-safe: a run
                # resumed from a data file starts at its restored flow time).
                # Fall back to accumulated dt only when the line is absent.
                _last_time: Optional[float] = None
                _start_time: Optional[float] = None
                _last_step_index: Optional[int] = None
                _clock_parsed = 0
                for _step_i in range(1, _total_steps + 1):
                    _ts0 = _time.monotonic()
                    _res_i = tools.iterate(sess, _inner, stall_timeout=_stall_timeout,
                                           time_steps=1)
                    _step_wall = _time.monotonic() - _ts0
                    _data_i = _res_i.get("data") if isinstance(_res_i.get("data"), dict) else {}
                    _series_i = _data_i.get("residuals") if isinstance(_data_i.get("residuals"), dict) else {}
                    for _eq, _vals in _series_i.items():
                        try:
                            if _vals:
                                _agg_last.setdefault(str(_eq), []).append(float(_vals[-1]))
                        except Exception:  # noqa: BLE001
                            pass
                    _clock_ft = _data_i.get("flow_time_s")
                    _clock_idx = _data_i.get("time_step")
                    if isinstance(_clock_ft, (int, float)) and math.isfinite(float(_clock_ft)):
                        _row_time = round(float(_clock_ft), 8)
                        _time_source = "transcript_flow_time"
                        _clock_parsed += 1
                        if _start_time is None:
                            _start_time = round(_row_time - _dt, 8)
                        if isinstance(_clock_idx, (int, float)):
                            _last_step_index = int(_clock_idx)
                    else:
                        _row_time = round((_last_time if _last_time is not None else 0.0)
                                          + _dt, 8)
                        _time_source = "assumed_dt"
                        if _start_time is None:
                            _start_time = round(_row_time - _dt, 8)
                    _last_time = _row_time
                    _row: Dict[str, Any] = {"step": _step_i,
                                            "time_s": _row_time,
                                            "time_source": _time_source,
                                            "wall_s": round(_step_wall, 3)}
                    if _last_step_index is not None:
                        _row["time_step"] = _last_step_index
                    if not _res_i.get("ok"):
                        if (_res_i.get("code") == "solve_timeout"
                                or _res_i.get("status") == "timeout" or _data_i.get("timeout")):
                            _kind = "timeout"
                        elif (_res_i.get("code") == "solve_diverged"
                              or _data_i.get("diverged")):
                            _kind = "diverged"
                        else:
                            _kind = "error"
                        _iter_failed = (_kind, str(_res_i.get("error") or _res_i.get("code")
                                                   or "transient iterate failed"))
                        _row["iterate_ok"] = False
                        _row["error"] = _iter_failed[1]
                        _fh["history"].append(_row)
                        _flush_history(_fh_path, _fh)
                        _on_step(iter_plan_step, {
                            "ok": False,
                            "code": _res_i.get("code") or "solve_iterate_error",
                            "status": _res_i.get("status") or "",
                            "error": _iter_failed[1],
                            "data": {"n": _inner, "residuals": _series_i,
                                     "residual_source": _data_i.get("residual_source") or "",
                                     "converged": False, "diverged": _kind == "diverged",
                                     "timeout": _kind == "timeout", "errored": True}})
                        break
                    _row["iterate_ok"] = True
                    if _series_i:
                        try:
                            _row["residual_last"] = {str(_eq): float(_v[-1])
                                                     for _eq, _v in _series_i.items() if _v}
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        _f = _extract_forces(sess, cfg)
                        if not _f.get("forces_complete"):
                            raise RuntimeError(str(_f.get("error") or "forces incomplete"))
                        _ref = cfg.results.reference or {}
                        _q = (0.5 * float(_ref.get("density", 0.0))
                              * float(_ref.get("velocity", 0.0)) ** 2
                              * float(_ref.get("area", 0.0)))
                        _fdir = _f.get("flow_direction") or [1.0, 0.0]
                        _fx, _fy = float(_fdir[0]), float(_fdir[1])
                        _npv = _f.get("net_pressure") or [0.0, 0.0, 0.0]
                        _nvv = _f.get("net_viscous") or [0.0, 0.0, 0.0]
                        _ntv = _f.get("net_total") or [0.0, 0.0, 0.0]
                        _row.update({"forces_complete": True,
                                     "Fx": _ntv[0], "Fy": _ntv[1],
                                     "net_pressure": _npv, "net_viscous": _nvv,
                                     "net_total": _ntv,
                                     "CD": _f.get("CD"), "CL": _f.get("CL")})
                        if _q > 0:
                            _row["CD_pressure"] = (_npv[0] * _fx + _npv[1] * _fy) / _q
                            _row["CL_pressure"] = (-_npv[1] * _fx + _npv[0] * _fy) / _q
                            _row["CD_viscous"] = (_nvv[0] * _fx + _nvv[1] * _fy) / _q
                            _row["CL_viscous"] = (-_nvv[1] * _fx + _nvv[0] * _fy) / _q
                    except Exception as _exc:  # noqa: BLE001 - keep stepping; row is flagged
                        _row["forces_complete"] = False
                        _row["force_error"] = f"{type(_exc).__name__}: {_exc}"[:300]
                    _fh["history"].append(_row)
                    _steps_done = _step_i
                    _flush_history(_fh_path, _fh)
                    if _watch is not None:
                        try:
                            _watch.maybe_sample(sess, _step_i, _row_time)
                        except Exception as _watch_exc:  # noqa: BLE001
                            logger.info("field watch sample failed at step %d: %s",
                                        _step_i, _watch_exc)
                    if progress is not None:
                        try:
                            progress.on_iteration(_step_i, _total_steps)
                        except Exception:  # noqa: BLE001
                            pass
                    if on_progress:
                        try:
                            on_progress(_step_i, _total_steps)
                        except Exception:  # noqa: BLE001
                            pass
                    if _step_i == 1 or _step_i % 5 == 0 or _step_i == _total_steps:
                        _on_step(iter_plan_step, {
                            "ok": True,
                            "data": {"n": _inner, "residuals": _series_i,
                                     "residual_source": _data_i.get("residual_source") or "",
                                     "converged": False, "diverged": False,
                                     "timeout": False, "errored": False}})
                _fh["steps_completed"] = _steps_done
                _fh["start_time_s"] = _start_time
                _fh["final_time_s"] = (round(_last_time, 8) if _last_time is not None
                                       else round(_steps_done * _dt, 8))
                _fh["last_solver_time_step"] = _last_step_index
                _fh["time_source"] = ("transcript_flow_time" if _clock_parsed
                                      else "assumed_dt")
                _fh["steps_with_transcript_clock"] = _clock_parsed
                _fh["finished_at"] = _now_iso()
                _fh["wall_s"] = round(_time.monotonic() - _t_steps, 3)
                _flush_history(_fh_path, _fh, final=True)
                _slice_step = _steps_done
                _slice_time = _fh.get("final_time_s")
                _fw_path = None
                if _watch is not None:
                    try:
                        _fw_path = _watch.finalize(steps_completed=_steps_done,
                                                   final_time_s=_fh.get("final_time_s"))
                    except Exception as _watch_exc:  # noqa: BLE001
                        logger.info("field watch finalize failed: %s", _watch_exc)
                logger.info("transient driver finished: %d/%d steps, physical time %s -> %s s, "
                            "clock parsed for %d steps, wall %.1f s",
                            _steps_done, _total_steps, _start_time, _fh["final_time_s"],
                            _clock_parsed, _fh["wall_s"])
                if _fh_path.is_file():  # record only real products
                    files.append(str(_fh_path))
                if _fw_path is not None and Path(_fw_path).is_file():
                    files.append(str(_fw_path))
                if _iter_failed is not None:
                    _kind, _msg = _iter_failed
                    _iter_res = {"step": iter_plan_step, "ok": False, "error": _msg,
                                 "status": "timeout" if _kind == "timeout" else "",
                                 "code": {"timeout": "solve_timeout",
                                          "diverged": "solve_diverged"}.get(_kind, "solve_iterate_error"),
                                 "data": {"n": _inner, "residuals": _agg_last,
                                          "residual_source": "transcript", "converged": False,
                                          "diverged": _kind == "diverged",
                                          "timeout": _kind == "timeout",
                                          "errored": _kind == "error",
                                          "start_time_s": _start_time,
                                          "physical_time_s": _last_time,
                                          "time_steps_completed": _steps_done}}
                else:
                    _iter_res = {"step": iter_plan_step, "ok": True,
                                 "data": {"n": _total_steps, "residuals": _agg_last,
                                          "residual_source": "transcript", "converged": False,
                                          "diverged": False, "timeout": False, "errored": False,
                                          "time_steps_completed": _steps_done,
                                          "start_time_s": _start_time,
                                          "physical_time_s": _last_time,
                                          "time_step_index": _last_step_index,
                                          "clock_parsed_steps": _clock_parsed,
                                           "inner_iterations_per_step": _inner,
                                           "force_history": str(_fh_path),
                                           "field_history": (str(_fw_path) if _fw_path is not None
                                                             else None)}}
                results.append(_iter_res)
                if _iter_failed is None and _steps_done > 0:
                    post_results = tools.apply_plan(sess, plan[_iter_idx + 1:],
                                                    pause_event=pause_event, on_step=_on_step)
                    results.extend(post_results)
        if getattr(sess, "_cfa_skipped_boundaries", None):
            cfg._skipped_boundaries = list(sess._cfa_skipped_boundaries)
        stop_poll.set()
        if cb_id is not None:
            try:
                sess.transcript.stop()
                sess.transcript.unregister_callback(cb_id)
            except Exception:  # noqa: BLE001
                pass
        # S1 failure gate: a diverged/stalled iterate must surface immediately
        # (fail-visible) and skip post-processing on a dead/diverged session.
        gate = None
        for r in results:
            if r.get("step", {}).get("tool") != "iterate":
                continue
            code = r.get("code")
            d = r.get("data") if isinstance(r.get("data"), dict) else {}
            if code == "solve_timeout" or r.get("status") == "timeout" \
                    or d.get("timeout"):
                gate = ("timeout", r.get("error", "solve stalled"))
            elif code == "solve_diverged" or d.get("diverged"):
                gate = ("diverged", r.get("error", "solve diverged"))
            elif code == "solve_iterate_error" or d.get("errored") \
                    or not r.get("ok"):
                gate = ("iterate_error", r.get("error", "solve iterate error"))
            break
        if gate:
            _write_meta({
                "source": "", "converged": None, "first_read_empty": True,
                gate[0]: True})
            res_meta_written = True
            logger.error("solve failure gate: %s", gate[1])
            gate_result = {
                "success": False, "name": cfg.name,
                "message": f"solve {gate[0]}: {gate[1]}",
                "residual_source": "", "converged": None,
                "diverged": gate[0] == "diverged",
                "timeout": gate[0] == "timeout",
                "errored": gate[0] == "iterate_error",
                "steps": [{"tool": r.get("step", {}).get("tool", "?"),
                           "ok": r.get("ok"), "error": r.get("error", "")}
                          for r in results],
                "files": list(dict.fromkeys(files)),
            }
            gate_snapshot = _snapshot_result(gate_result, stage="solve")
            progress_result = gate_snapshot
            return gate_snapshot
        # P0-1: a failed step - including a plan that broke BEFORE iterate (so
        # there is no successful iterate step at all) - is fail-closed HERE,
        # BEFORE any post-processing or report is produced.
        failed = [r for r in results if not r.get("ok")]
        if failed:
            _write_meta({
                "source": "", "converged": None, "first_read_empty": True,
                "step_failed": True})
            res_meta_written = True
            logger.error("plan step failed (fail-closed): %s",
                         failed[0].get("error"))
            fail_result = {
                "success": False, "name": cfg.name,
                "message": f"step failed: {failed[0].get('error')}",
                "config_warnings": _config_static_warnings(cfg)
                + _collect_config_warnings(results),
                "steps": [{"tool": r.get("step", {}).get("tool", "?"),
                           "ok": r.get("ok"), "error": r.get("error", "")}
                          for r in results],
                "files": list(dict.fromkeys(files)),
            }
            fail_snapshot = _snapshot_result(fail_result, stage="solve")
            progress_result = fail_snapshot
            return fail_snapshot
        # 3D 后处理：只有成功运行才走到这里，且会话仍然活着。
        # 绝不阻断主流程，也绝不谎报成功（存在且非空才算）。
        try:
            from cfdautopipe import viz_utils

            _viz = viz_utils.export_ensight_and_convert_vtp(
                sess, out_root, dimension=cfg.dimension)
            if _viz.get("ok"):
                files.append(_viz["vtp"])
                logger.info("[viz] 3D 视图：%s（%d 点，%.1f MB）",
                            _viz["vtp"], _viz.get("points", 0),
                            (_viz.get("bytes") or 0) / 1e6)
                append_run_event(out_root, cfg.name, {
                    "event": "step", "tool": "viz_export", "ok": True,
                    "status": "ok", "error": ""})
            else:
                logger.warning("[viz] 3D 视图跳过：%s", _viz.get("reason"))
        except Exception as exc:  # noqa: BLE001 - 图形失败不能连累算例
            logger.warning("[viz] 意外错误（已忽略）：%s: %s",
                           type(exc).__name__, exc)

        for r in results:
            # only surface real file paths (not scalar tool results like
            # material names or iteration counts)
            d = r.get("data")
            if r.get("ok") and isinstance(d, str) and ("\\" in d or "/" in d):
                files.append(d)
        pp = cfg.results.pressure_plane or {}
        if pp.get("enabled"):
            csv = out_root / f"{cfg.name}_{pp.get('plane', 'xy')}_pressure.csv"
            tools.export_plane_pressure(sess, str(csv), pp.get("plane", "xy"),
                                        float(pp.get("position", 0.0)))
            # files only records REAL products (existence, not intent)
            if csv.is_file():
                files.append(str(csv))
        # forces were already reported by the plan (while the session was alive);
        # only fall back to a live query if that step is absent/failed
        forces = None
        for r in results:
            if r.get("step", {}).get("tool") == "report_forces" and r.get("ok"):
                forces = r.get("data")
                break
        # The planner tool builds a synthetic cfg without boundary data, so it cannot
        # project onto the freestream. Recompute from the real cfg when available.
        if getattr(getattr(cfg, "boundary", None), "boundaries", None):
            _fresh = _extract_forces(sess, cfg)
            if _fresh.get("forces_complete"):
                forces = _fresh
        if forces is None:
            forces = _extract_forces(sess, cfg)
        if forces:
            fp = out_root / f"{cfg.name}_forces.txt"
            fp.write_text(format_forces(forces) + "\n", encoding="utf-8")
            files.append(str(fp))
            if not forces.get("forces_complete"):
                logger.warning("forces incomplete: %s", forces.get("error"))
        # C10 moments + C2 y+ (post-solve, best-effort)
        moments = _extract_moments(sess, cfg)
        if moments:
            mp = out_root / f"{cfg.name}_moments.txt"
            mp.write_text(format_moments(moments) + "\n", encoding="utf-8")
            files.append(str(mp))
        yplus = _extract_yplus(sess, cfg)
        if yplus:
            yp = out_root / f"{cfg.name}_yplus.txt"
            yp.write_text(format_yplus(yplus) + "\n", encoding="utf-8")
            files.append(str(yp))
        # B6: contour images (probe-confirmed headless PNG export)
        contour_failures = _export_contours(sess, cfg, out_root, files)
        # residual history (captured by the iterate tool) -> residuals.json + meta.
        # The iterate step is inspected even when it failed, so a mid-run abort
        # still leaves provenance behind (item 5).
        for r in results:
            if r.get("step", {}).get("tool") != "iterate":
                continue
            iteration_started = True
            data = r.get("data") if isinstance(r.get("data"), dict) else {}
            series = data.get("residuals") or {}
            if isinstance(series, dict) and series:
                _residual_series = dict(series)
            res_meta = {"source": data.get("residual_source") or "",
                        "converged": data.get("converged"),
                        "first_read_empty": not series}
            if not r.get("ok"):
                res_meta["error"] = r.get("error", "")
            if series:
                try:
                    rp = out_root / f"{cfg.name}_residuals.json"
                    rp.write_text(json.dumps(series, ensure_ascii=False,
                                             indent=1), encoding="utf-8")
                    files.append(str(rp))
                except OSError as exc:  # noqa: BLE001
                    logger.info("residuals write skipped: %s", exc)
            else:
                logger.warning("首读残差为空（plan 路径）：transcript 未解析出"
                               "残差序列，residual_source 置空并警告")
            _write_meta(res_meta)
            res_meta_written = True
            break
        # Default live field slices (opt-out via results.field_slices.enabled):
        # final-state velocity-magnitude + pressure on 1 (2D) / 3 orthogonal
        # (3D) mid-domain planes.  Sampled while the solver session is alive;
        # failures are written as unavailable with reasons and never fail the run.
        field_slices_summary = None
        try:
            from cfdautopipe.field_slices import FieldSliceRecorder

            _slice_rec = FieldSliceRecorder(cfg, out_root)
            if _slice_rec.enabled:
                _slice_rec.capture(sess, step=_slice_step, time_s=_slice_time)
                field_slices_summary = _slice_rec.public_summary()
                if _slice_rec.path is not None and _slice_rec.path.is_file():
                    files.append(str(_slice_rec.path))
                for _slice_png in _slice_rec.png_paths():
                    if _slice_png.is_file():
                        files.append(str(_slice_png))
                if field_slices_summary.get("status") != "sampled":
                    logger.info("field slices status=%s errors=%s",
                                field_slices_summary.get("status"),
                                "; ".join(str(e.get("error") or "")
                                          for e in (field_slices_summary.get("errors") or [])[:3]))
            else:
                field_slices_summary = _slice_rec.public_summary()
        except Exception as _slice_exc:  # noqa: BLE001 - field slices are best-effort
            logger.info("field slices skipped: %s: %s", type(_slice_exc).__name__, _slice_exc)
        files = list(dict.fromkeys(files))  # drop duplicates (plan + post-processing)
        ok = not failed
        steps = [{"tool": r.get("step", {}).get("tool", "?"),
                  "ok": r.get("ok"), "error": r.get("error", "")} for r in results]
        config_warnings = _config_static_warnings(cfg) + _collect_config_warnings(results)
        report = {"success": ok, "name": cfg.name,
                  "message": "plan executed" if ok else
                             f"step failed: {failed[0]['error']}",
                  "forces_complete": forces.get("forces_complete") if forces else None,
                  # C11: numeric summary fields for the batch summary CSV
                  "CL": (forces or {}).get("CL"),
                  "CD": (forces or {}).get("CD"),
                  "net_total": (forces or {}).get("net_total"),
                  "residual_source": (res_meta or {}).get("source", ""),
                  "converged": (res_meta or {}).get("converged"),
                  # S3 类"带伤可见"：部分云图导出失败逐项列明，不静默降级
                  "contour_failures": contour_failures,
                  # config-layer skips (missing model/property mapping): the run
                  # continued,但"算的是错的物理"必须账面可辨
                  "config_warnings": config_warnings,
                  "steps": steps, "files": files}
        if field_slices_summary is not None:
            report["field_slices"] = field_slices_summary
        if contour_failures:
            logger.warning("contour export partial failure: %s",
                           "; ".join(contour_failures))
        report = _finalize_result(cfg, report)
        report = _snapshot_result(report, forces=forces, moments=moments,
                                  stage="complete")
        progress_result = report
        try:
            from cfdautopipe import memory
            memory.record_run(cfg, report, forces)
        except Exception as exc:  # noqa: BLE001
            logger.info("memory record skipped: %s", exc)
        return report
    except Exception as exc:  # noqa: BLE001
        failed_report = {
            "success": False, "message": f"plan run failed: {exc}",
            "name": cfg.name, "files": list(dict.fromkeys(files)),
        }
        failed_snapshot = _snapshot_result(failed_report, stage="solve")
        progress_result = failed_snapshot
        return failed_snapshot
    finally:
        if progress is not None:
            try:
                progress.finalize(progress_result)
            except Exception:  # noqa: BLE001
                pass
        # an abort after iteration began must still leave provenance behind
        if iteration_started and not res_meta_written:
            _write_meta({
                "source": "", "converged": None,
                "first_read_empty": True, "interrupted": True})
        if sess is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass




def run_fluent_real(cfg: SimulationConfig,
                    on_status: Optional[Any] = None,
                    *,
                    approval: Optional[Dict[str, Any]] = None,
                    approval_file: Optional[str] = None,
                    _verified_token: Optional[Any] = None) -> Dict[str, Any]:
    """Verified real-solver path (2025 R1 / ansys-fluent-core).

    Launch -> read existing case (h5/ascii/msh) -> ensure air ideal-gas ->
    iterate (cfg.solve.max_iterations) -> write case+data -> return report.

    Fail-closed approval gate mirrors :func:`run_fluent_plan`: direct callers
    must pass a valid ``approval`` record or ``approval_file`` bound to ``cfg``;
    no output dir/Fluent process/snapshot is created on refusal.  ``execute``
    passes its already-verified internal token.
    """
    _refusal = _solver_approval_refusal(
        cfg, approval=approval, approval_file=approval_file,
        _verified_token=_verified_token, caller="run_fluent_real")
    if _refusal is not None:
        return _refusal

    from cfdautopipe import solver_backend as _sb

    _selection = _sb.select_backend(cfg, None)
    _simulated = bool(_selection.simulated)
    if on_status is not None:
        try:
            on_status("启动 Fluent（最长 600s）…")
        except Exception:  # noqa: BLE001
            pass

    dim = 2 if cfg.dimension == "2d" else 3
    dsfx = {"ascii": "dat", "binary": "dat", "gz": "dat.gz",
            "h5": "dat.h5"}.get(cfg.results.save_format or "ascii", "dat")
    csfx = {"ascii": "cas", "binary": "cas", "gz": "cas.gz",
            "h5": "cas.h5"}.get(cfg.results.save_format or "ascii", "cas")
    out_root = Path(cfg.output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    out_case = out_root / f"{cfg.name}.{csfx}"
    out_dat = out_root / f"{cfg.name}.{dsfx}"

    sess = None
    res_meta: Optional[Dict[str, Any]] = None
    res_meta_written = False
    iteration_started = False
    try:
        sess = _launch_solver_session(
            cfg, product_version=None, dimension=dim, precision="double",
            processor_count=cfg.solve.parallel or 2, mode="solver", ui_mode="no_gui",
            start_timeout=600, cleanup_on_exit=True)
        case = Path(cfg.case_file) if cfg.case_file else (resolve_case(cfg) or out_case)
        if not os.path.isfile(str(case)):
            raise FileNotFoundError(f"case not found: {case}")
        if case.name.lower().endswith((".msh", ".msh.h5")):
            sess.settings.file.read_mesh(file_name=str(case))
        else:
            sess.tui.file.read_case(r'"%s"' % case)
        # config appliers return SKIP warnings (missing mapping -> leave a
        # trace, run continues); a mapping that FAILS is fail-closed (raises).
        config_warnings: List[str] = _config_static_warnings(cfg)
        config_warnings += _apply_material(sess, cfg)
        config_warnings += _apply_solver_type(sess, cfg)
        config_warnings += _apply_viscous(sess, cfg)
        config_warnings += _apply_energy(sess, cfg)
        _apply_boundary_conditions(sess, cfg)
        # operating pressure / gravity / steady (verified paths, 2025 R1)
        try:
            oc = sess.setup.general.operating_conditions
            oc.operating_pressure = cfg.fluid.operating_pressure
            logger.info("operating pressure set to %s", cfg.fluid.operating_pressure)
            if cfg.fluid.gravity_enabled:
                try:
                    oc.gravity.enable = True
                    for axis, val in zip(("x", "y", "z"), cfg.fluid.gravity):
                        try:
                            setattr(oc.gravity, axis, float(val))
                        except Exception:  # noqa: BLE001
                            pass
                    logger.info("gravity enabled: %s", cfg.fluid.gravity)
                except Exception as exc:  # noqa: BLE001
                    logger.info("gravity set skipped: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.info("operating conditions set skipped: %s", exc)
        config_warnings += _apply_solver_time(sess, cfg)
        # active transient auto-save (verified path)
        if cfg.solve.autosave_every and cfg.solve.autosave_every > 0:
            try:
                a = sess.settings.file.auto_save
                a.root_name = str(out_root / cfg.name)
                a.data_frequency = int(cfg.solve.autosave_every)
                logger.info("auto-save every %s steps -> %s",
                            cfg.solve.autosave_every, a.root_name)
            except Exception as exc:  # noqa: BLE001
                logger.info("auto-save set skipped: %s", exc)
        # active monitors: residual convergence criteria + report plots
        try:
            res_target = (cfg.solve.convergence or {}).get("residuals")
            if res_target:
                eqs = sess.settings.solution.monitor.residual.equations
                for name in list(eqs()):
                    try:
                        eq = getattr(eqs, name)
                        eq.check_convergence = True
                        eq.absolute_criteria = float(res_target)
                    except Exception:  # noqa: BLE001
                        continue
                logger.info("residual criteria set to %s", res_target)
        except Exception as exc:  # noqa: BLE001
            logger.info("residual monitor set skipped: %s", exc)
        if cfg.solve.monitors:
            try:
                rp = sess.settings.solution.monitor.report_plots
                for name in cfg.solve.monitors:
                    try:
                        node = rp.create(name=name)
                        try:
                            node.report_definition = name
                        except Exception:  # noqa: BLE001
                            pass
                    except Exception:  # noqa: BLE001
                        pass
                logger.info("monitor report plots requested: %s", cfg.solve.monitors)
            except Exception as exc:  # noqa: BLE001
                logger.info("monitor plots set skipped: %s", exc)
        # surface/plane entry discovery (for section-pressure export)
        try:
            surf = getattr(sess.tui, "surface", None)
            if surf is not None:
                logger.info("tui.surface children: %s",
                            [x for x in dir(surf) if not x.startswith('_')][:20])
        except Exception:  # noqa: BLE001
            pass
        from cfdautopipe import tools as _tools

        if cfg.solve.p_v_coupling:
            try:
                sess.settings.solution.methods.p_v_coupling.flow_scheme = \
                    cfg.solve.p_v_coupling
                logger.info("p-v coupling set to %s", cfg.solve.p_v_coupling)
            except Exception as exc:  # noqa: BLE001
                logger.info("p-v coupling set skipped: %s", exc)
        # Under-relaxation factors: applied BEFORE iterating, because their whole
        # purpose is to change how the next iteration relaxes. Both default to
        # None ("keep the case's value"), so an unset config touches nothing.
        # This is the consumption site that makes solve.urf an APPLIED field -
        # autonomy.py is deliberately NOT a scanned module, so a handler reading
        # the config there would not count as applying it.
        #
        # SAME-POSITION PRECEDENT: setting URF values here is sufficient because
        # they persist for the whole run. This was an ASSUMPTION inherited from
        # p_v_coupling (set at this same point, treated as sufficient ever since)
        # and it is now MEASURED, not assumed - see below.
        #
        # MEASURED 2026-10-18 (real Fluent 2025 R1, pyfluent 0.42.1, carrier
        # output/platform_naca/naca_platform.cas.h5, dimension=3):
        #   baseline            pressure/relax 0.3       mom/relax 0.7
        #   after set_urf       pressure/relax 0.25      mom/relax 0.55  (read back)
        #   after 5 iterations  pressure/relax 0.25      mom/relax 0.55  (read back)
        #   after restore       pressure/relax 0.3       mom/relax 0.7   (read back)
        # So the values SURVIVE THE ITERATION PROCESS: the earlier probe had only
        # shown "persists immediately after being set", which is a different and
        # weaker property. The gap this comment used to record is closed; the
        # remaining risk is not persistence during iteration but persistence
        # across a case write/read round trip, which was NOT measured here.
        #
        # If Fluent is ever found to re-read defaults during iteration
        # (re)initialisation - e.g. on a new case, a different solver mode, or
        # after a model switch - the TIMING ruling must be re-decided, not
        # patched here.
        if cfg.solve.urf.pressure is not None or cfg.solve.urf.momentum is not None:
            _urf = _tools.set_urf(sess,
                                  pressure=cfg.solve.urf.pressure,
                                  momentum=cfg.solve.urf.momentum)
            if _urf.get("ok"):
                logger.info("under-relaxation set to %s", _urf.get("data"))
            else:
                # fail-visible: a relaxation change that silently did nothing
                # would leave the run diverging for a reason nobody can see.
                config_warnings.append(
                    f"solve.urf: not applied ({_urf.get('error')})")

        config_warnings += _apply_restart(sess, cfg)
        config_warnings += _apply_initialize(sess, cfg)
        iteration_started = True
        _cap = _tools._capture_iterate(
            sess, cfg.solve.max_iterations,
            stall_timeout=cfg.solve.stall_timeout_sec)
        _series = _cap.get("residuals") or {}
        res_meta = {"source": _cap.get("source") or "",
                    "converged": _cap.get("converged"),
                    "first_read_empty": not _series}
        if _cap.get("timeout"):
            res_meta["timeout"] = True
        if _cap.get("diverged"):
            res_meta["diverged"] = True
            res_meta["divergence"] = _cap.get("divergence")
        if _cap.get("errored"):
            res_meta["iterate_error"] = True
            res_meta["error"] = _cap.get("error")
        if _series:
            try:
                (out_root / f"{cfg.name}_residuals.json").write_text(
                    json.dumps(_series, ensure_ascii=False, indent=1),
                    encoding="utf-8")
            except OSError as exc:  # noqa: BLE001
                logger.info("residuals write skipped: %s", exc)
        else:
            logger.warning("首读残差为空：transcript 未解析出任何残差序列，"
                           "residual_source 置空并警告")
        _write_residual_meta(out_root, cfg.name, res_meta)
        res_meta_written = True
        if _cap.get("timeout") or _cap.get("diverged") or _cap.get("errored"):
            gate = ("timeout" if _cap.get("timeout") else
                    "diverged" if _cap.get("diverged") else "iterate_error")
            logger.error("solve failure gate: %s", gate)
            detail = (", ".join(_cap.get("divergence") or []) or
                      _cap.get("error") or "no progress")
            return {"success": False,
                    "message": f"solve {gate}: {detail}",
                    "name": cfg.name, "files": [],
                    "residual_source": _cap.get("source") or "",
                    "converged": _cap.get("converged"),
                    "diverged": bool(_cap.get("diverged")),
                    "timeout": bool(_cap.get("timeout")),
                    "errored": bool(_cap.get("errored")),
                    "config_warnings": config_warnings}
        forces = _extract_forces(sess, cfg)
        if forces:
            fpath = out_root / f"{cfg.name}_forces.txt"
            fpath.write_text(format_forces(forces) + "\n", encoding="utf-8")
            if forces.get("forces_complete"):
                logger.info("forces written: %s", fpath)
            else:
                logger.warning("forces incomplete (%s): %s",
                               forces.get("error"), fpath)
        # C10 moments + C2 y+ closed loop (both best-effort/post-solve)
        moments = _extract_moments(sess, cfg)
        if moments:
            mp = out_root / f"{cfg.name}_moments.txt"
            mp.write_text(format_moments(moments) + "\n", encoding="utf-8")
            logger.info("moments written: %s", mp)
        yplus = _extract_yplus(sess, cfg)
        if yplus:
            yp = out_root / f"{cfg.name}_yplus.txt"
            yp.write_text(format_yplus(yplus) + "\n", encoding="utf-8")
            logger.info("y+ written: %s", yp)
        # B6: contour images (probe-confirmed headless PNG export)
        contour_files: List[str] = []
        contour_failures = _export_contours(sess, cfg, out_root, contour_files)
        sess.tui.file.write_case_data(r'"%s"' % out_case)
        # section-plane pressure export (verified API)
        pp = cfg.results.pressure_plane or {}
        if pp.get("enabled"):
            try:
                plane = (pp.get("plane") or "xy").lower()
                pos = float(pp.get("position", 0.0))
                normal = {"xy": "0 0 1", "yz": "1 0 0", "zx": "0 1 0"}.get(plane, "0 0 1")
                point = {"xy": f"0 0 {pos}", "yz": f"{pos} 0 0",
                         "zx": f"0 {pos} 0"}.get(plane, f"0 0 {pos}")
                name = f"{plane}_plane"
                sess.tui.surface.plane_point_n_normal(name, point, normal)
                csv = out_root / f"{cfg.name}_{plane}_pressure.csv"
                sess.settings.file.export.ascii(
                    file_name=str(csv), surface_name_list=[name],
                    delimiter="comma", cell_func_domain=["pressure"],
                    location="node")
                logger.info("plane pressure exported: %s", csv)
            except Exception as exc:  # noqa: BLE001
                logger.info("plane export skipped: %s", exc)
        # wall-surface pressure distribution (XY-plot ready: x + pressure)
        for surf in (cfg.results.forces or []):
            try:
                csv = out_root / f"{cfg.name}_{surf}_pressure.csv"
                sess.settings.file.export.ascii(
                    file_name=str(csv), surface_name_list=[surf],
                    delimiter="comma", cell_func_domain=["pressure"],
                    location="node")
                logger.info("wall pressure exported: %s", csv)
            except Exception as exc:  # noqa: BLE001
                logger.info("wall pressure export skipped (%s): %s", surf, exc)
        logger.info("real solve done: %s", out_case)
        _real_result = {"success": True, "message": "pyfluent real solve completed",
                "name": cfg.name,
                "files": [str(out_case), str(out_dat)] + contour_files,
                "contour_failures": contour_failures,
                "config_warnings": config_warnings,
                "residual_source": (res_meta or {}).get("source", ""),
                "converged": (res_meta or {}).get("converged")}
        if _simulated:
            _sb.mark_simulated_result(_real_result, scenario=_selection.scenario)
        return _real_result
    except Exception as exc:  # noqa: BLE001
        _failed = {"success": False, "message": f"pyfluent real solve failed: {exc}",
                   "name": cfg.name, "files": []}
        if _simulated:
            _sb.mark_simulated_result(_failed, scenario=_selection.scenario)
        return _failed
    finally:
        # an abort after iteration began must still leave provenance behind
        if iteration_started and not res_meta_written:
            _write_residual_meta(out_root, cfg.name, {
                "source": "", "converged": None,
                "first_read_empty": True, "interrupted": True})
        if sess is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass


# ---------------------------------------------------------------------------
# Case series (batch execution + summary)
# ---------------------------------------------------------------------------




#: SINGLE SOURCE for every per-case account/marker field (name -> extractor).
#: The batch CSV tail and the completion marker both read from THIS registry -
#: no second hand-written field list to drift.
_REP_FIELDS: Dict[str, Any] = {
    "success": lambda r: r.get("success"),
    "diverged": lambda r: r.get("diverged"),
    "timeout": lambda r: r.get("timeout"),
    "errored": lambda r: r.get("errored"),
    "converged": lambda r: r.get("converged"),
    "files": lambda r: r.get("files"),
    "residual_source": lambda r: r.get("residual_source"),
    "contour_failures": lambda r: r.get("contour_failures"),
    "config_warnings": lambda r: r.get("config_warnings"),
    "resumed": lambda r: r.get("resumed"),
}
#: CSV tail column ORDER (contract: appended, never reordered).
_CSV_TAIL = ("diverged", "timeout", "errored", "residual_source",
             "contour_failures", "config_warnings", "resumed")
_JSON_FIELDS = ("contour_failures", "config_warnings")
_BOOL_FIELDS = ("resumed",)
#: fields REQUIRED for a marker to be considered valid (read side). Missing any
#: -> bad marker -> re-run. NOTE: contour_failures is deliberately NOT here
#: (write/read asymmetry, 补图钉): new markers always WRITE it, old markers are
#: still valid, and replot treats a missing field as "marker version old".
_COMPLETION_KEYS = ("success", "diverged", "timeout", "errored",
                    "converged", "files")
#: fields WRITTEN into every new marker (registry-driven; includes
#: contour_failures so replot can read the failed-image set).
_MARKER_KEYS = _COMPLETION_KEYS + ("contour_failures",)


def _rep_value(rep: Dict[str, Any], name: str) -> Any:
    return _REP_FIELDS[name](rep)


def _csv_cell(name: str, rep: Dict[str, Any]) -> Any:
    v = _rep_value(rep, name)
    if name in _JSON_FIELDS:
        return json.dumps(v or [])
    if name in _BOOL_FIELDS:
        return bool(v)
    return v


def completion_marker_path(case: SimulationConfig) -> Path:
    """The per-case completion marker (lives WITH the products, 钉2)."""
    return Path(case.output_dir) / f"{case.name}.completed.json"


def _marker_says_completed(case: SimulationConfig) -> bool:
    """True only when a VALID marker exists AND its products still exist.

    Bad marker (unparseable / missing fields) -> warning + treat as absent
    (re-run). Safety direction: prefer re-running over skipping.
    """
    p = completion_marker_path(case)
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("坏完成标记被忽略（重跑）: %s (%s)", p, exc)
        return False
    if not isinstance(data, dict) or any(k not in data
                                         for k in _COMPLETION_KEYS):
        logger.warning("坏完成标记被忽略（字段缺失，重跑）: %s", p)
        return False
    if not data.get("success") or data.get("diverged") or data.get("timeout") \
            or data.get("errored"):
        return False
    for f in (data.get("files") or []):
        if f and not Path(str(f)).is_file():
            logger.warning("完成标记在但产物缺（重跑）: %s", f)
            return False
    return True


def write_completion_marker(case: SimulationConfig,
                            rep: Dict[str, Any]) -> None:
    """Atomically write the marker as the LAST step (success only).

    Temp file + os.replace so a crash mid-write cannot leave a half JSON that
    would later be misread as a valid "completed" (a false-completion channel).
    """
    ok = (rep.get("success") and not rep.get("diverged")
          and not rep.get("timeout") and not rep.get("errored"))
    if not ok:
        return
    payload = {k: _rep_value(rep, k) for k in _MARKER_KEYS}
    p = completion_marker_path(case)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(str(tmp), str(p))
        logger.info("completion marker written: %s", p)
    except Exception as exc:  # noqa: BLE001
        logger.warning("completion marker write failed: %s", exc)


def clear_completion_marker(case: SimulationConfig) -> None:
    """Drop a stale marker before a re-run (a failed re-run must not keep it)."""
    try:
        completion_marker_path(case).unlink()
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("completion marker clear failed: %s", exc)


def run_case_series(
    cases: Sequence[SimulationConfig],
    log_line: Optional[Any] = None,
    resume: bool = False,
    *,
    approve: bool = False,
    approved_by: Optional[str] = None,
    approval_ref: Optional[str] = None,
    source: str = "cli",
) -> List[Dict[str, Any]]:
    """Run a sweep of cases sequentially and collect per-case reports.

    Real execution is fail-closed: without ``approve=True`` + ``approved_by``
    every case's ``execute`` call has no approval and returns
    ``status=approval_required`` (no solver, no completion marker).  With them,
    a fresh hash/scope-bound approval record is created per case.

    ``resume=False`` by DEFAULT (idempotent clean run). When True, a case whose
    VALID completion marker + products exist is SKIPPED (never re-run); a case
    with no/bad marker or missing products is (re-)run with its stale marker
    cleared first. A per-CASE error keeps the sweep going; an ENVIRONMENT error
    (license/connection) aborts the rest WITHOUT writing a marker (it is not a
    completion) and logs the abort point.
    """
    from cfdautopipe.errors import looks_like_license

    if approve or approved_by or approval_ref:
        from cfdautopipe import run_approval as _run_approval

        if not approve:
            raise _run_approval.ApprovalError(
                "approved_by/approval_ref require explicit approve=True",
                "approval_not_declared")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise _run_approval.ApprovalError(
                "approve=True requires approved_by NAME", "missing_approved_by")

    reports: List[Dict[str, Any]] = []
    total = len(cases)
    if total > 1 and log_line is not None:
        log_line(f"批量模式：{total} 个工况将顺序执行；若走真实求解，每个工况都会启动一个"
                 "Fluent（建议先用小子集验证）")
    for idx, case in enumerate(cases, start=1):
        if resume and _marker_says_completed(case):
            rep = {"name": case.name, "success": True, "resumed": True,
                   "message": "skipped (completed marker)"}
            reports.append(rep)
            if log_line is not None:
                log_line(f"[{idx}/{total}] {case.name} SKIP（已完成标记）")
            continue
        if resume:
            clear_completion_marker(case)          # re-run: drop stale marker
        if log_line is not None:
            log_line(f"[{idx}/{total}] {case.name} ...")
        try:
            if approve:
                from cfdautopipe import run_approval as _run_approval

                rec = _run_approval.create_approval(
                    case, approved_by=str(approved_by), source=source,
                    approval_ref=approval_ref)
                rep = execute(case, auto_report=False, approval=rec)
            else:
                rep = execute(case, auto_report=False)  # batch: no per-case report
        except Exception as exc:  # noqa: BLE001
            rep = {"success": False, "message": str(exc), "name": case.name,
                   "files": []}
        if resume:
            rep["resumed"] = False                 # (re-)run, not skipped
        reports.append(rep)
        write_completion_marker(case, rep)         # LAST step, success only
        if log_line is not None:
            mark = "OK " if rep.get("success") else "ERR"
            log_line(f"       {mark} {rep.get('message', '')}")
        if not rep.get("success") and looks_like_license(rep.get("message", "")):
            if log_line is not None:
                log_line(f"       环境错误，中止于第 {idx}/{total} 个，"
                         f"剩 {total - idx} 个未跑")
            break
    return reports




def replot_case(case: SimulationConfig,
                log_line: Optional[Any] = None) -> Dict[str, Any]:
    """Re-export the failed contours of a completed case WITHOUT solving.

    Independent of ``resume`` (orthogonal). Replots ONLY when ALL hold:
    a VALID completed marker AND its products exist AND the marker records a
    non-empty ``contour_failures``. Every other case is skipped WITH a trace
    (never claim a replot that did not happen). The exported PNGs go through
    the SAME P1/P2 gate (``_export_contours``) - this is the gate reused, not
    bypassed. Read-only: NO solve path is touched.
    """
    from cfdautopipe import procguard

    rep: Dict[str, Any] = {"name": case.name, "success": False, "skipped": False,
                           "files": [], "contour_failures": [], "message": ""}

    def _skip(msg: str) -> Dict[str, Any]:
        rep.update({"skipped": True, "message": msg})
        if log_line is not None:
            log_line(f"{case.name}: {msg}")
        return rep

    mp = completion_marker_path(case)
    if not mp.is_file():
        return _skip("skip: 无完成标记（不补）")
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return _skip(f"skip: 标记不可解析（不补）: {exc}")
    if not _marker_says_completed(case):
        return _skip("skip: 标记无效或产物缺（不补）")
    if "contour_failures" not in data:
        return _skip("skip: 标记版本旧（缺 contour_failures 字段），"
                     "如需救济请重跑该案以升级标记")
    if not (data.get("contour_failures") or []):
        return _skip("skip: 无缺图，无需补")

    cdir = Path(case.output_dir)
    case_file = cdir / f"{case.name}.cas.h5"
    data_file = cdir / f"{case.name}.dat.h5"
    if not (case_file.is_file() and data_file.is_file()):
        return _skip("skip: S2 数据文件缺（不补）")

    sess = None
    try:
        from cfdautopipe import solver_backend as _sb

        sess = _launch_solver_session(
            case, dimension=2 if case.dimension == "2d" else 3,
            mode="solver", ui_mode="no_gui", precision="double",
            processor_count=case.solve.parallel or 2,
            start_timeout=600, cleanup_on_exit=True)
        sess.tui.file.read_case(r'"%s"' % case_file.as_posix())
        sess.tui.file.read_data(r'"%s"' % data_file.as_posix())
        files: List[str] = []
        failures = _export_contours(sess, case, cdir, files)   # P1/P2 gate reused
        rep.update({"success": True, "diverged": False, "timeout": False,
                    "errored": False, "converged": data.get("converged"),
                    "files": list(data.get("files") or []) + files,
                    "contour_failures": failures})
        write_completion_marker(case, rep)     # registry-driven, atomic
        rep["message"] = ("replot ok（contour_failures 归零）" if not failures
                          else f"replot partial，仍缺：{failures}")
    except Exception as exc:  # noqa: BLE001
        rep["message"] = f"replot failed: {exc}"
    finally:
        if sess is not None:
            try:
                procguard.GUARD.close(sess)
            except Exception:  # noqa: BLE001
                try:
                    sess.exit()
                except Exception:  # noqa: BLE001
                    pass
    if log_line is not None:
        log_line(f"{case.name}: {rep['message']}")
    return rep


def replot_case_series(cases: Sequence[SimulationConfig],
                       log_line: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Replot every eligible case (independent of resume)."""
    return [replot_case(c, log_line) for c in cases]


def save_case_summary(reports: Sequence[Dict[str, Any]], path: str) -> str:
    """Write a CSV summary of the batch run. Returns the written path."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        # existing columns keep their ORDER (a stable contract); the batch
        # failure classification is APPENDED at the tail so the per-case账 can
        # show "which failed, and at which stage" (the S1/S3 classification).
        # base columns keep their ORDER; the tail is built from the SINGLE
        # field registry (_CSV_TAIL) so it cannot drift from the marker.
        writer.writerow(["case", "success", "message", "CL", "CD",
                         "fx", "fy", "fz", "converged", "files"]
                        + list(_CSV_TAIL))
        for rep in reports:
            files = "; ".join(rep.get("files") or [])
            nt = list(rep.get("net_total") or [None, None, None])
            fx, fy, fz = (nt + [None, None, None])[:3]
            writer.writerow([rep.get("name", ""), rep.get("success", False),
                             rep.get("message", ""), rep.get("CL"),
                             rep.get("CD"), fx, fy, fz, rep.get("converged"),
                             files]
                            + [_csv_cell(n, rep) for n in _CSV_TAIL])
    return str(out)


def run_mechanical(script: Optional[str] = None,
                   project: Optional[str] = None) -> Dict[str, Any]:
    """Run an optional Mechanical automation script (structural)."""
    from cfdautopipe import mechanical

    return mechanical.run_script(script=script, project=project)
