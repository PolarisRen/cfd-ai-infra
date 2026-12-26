"""Offline verification for the reusable run lifecycle wrapper.

No Fluent / no real project data is touched: every run uses temporary project
and data roots, a fake force_history JSON, and temporary registry paths.
Covers: pre-start registration + running state, live heartbeat/stage/progress,
incremental residuals/force samples and force-history syncing, success/failure/
cancel terminal files, memory auto-registration, the existing JSONL stream read
by the WebUI, and the live ``/api/jobs`` read-only workbench API.

Run: python tests/test_run_lifecycle.py
"""
from __future__ import annotations

import http.client
import hashlib
import json
import logging
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.run_lifecycle import (RunLifecycle, run_lifecycle,  # noqa: E402
                                       wrap_runner)
from cfdautopipe.service import common as run_common  # noqa: E402


def _cfg(out_dir: Path, *, name: str = "cyl_live", max_iterations: int = 100) -> SimulationConfig:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mesh = out_dir.parent / "mesh" / "case_mesh.msh.h5"
    mesh.parent.mkdir(parents=True, exist_ok=True)
    mesh.write_bytes(b"fake mesh bytes - never passed to Fluent")
    return SimulationConfig.from_dict({
        "name": name, "dimension": "2d", "output_dir": str(out_dir),
        "case_file": str(mesh), "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": "steady", "density": 1.0, "viscosity": 0.01,
                  "energy": False, "operating_pressure": 0.0},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet", "magnitude": 1.0,
                      "direction": [1.0, 0.0, 0.0]},
            "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "wall": {"type": "wall", "no_slip": True},
        }},
        "solve": {"max_iterations": max_iterations, "parallel": 1},
        "results": {"forces": ["wall"], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0,
            "lift_axis": "y", "drag_axis": "x"}},
        "report": {"auto": False, "format": "md"},
    })


@contextmanager
def _api_env(data_root: Path):
    """Point the read-only API at a temporary data root; clear store overrides."""
    with mock.patch.dict(os.environ, {
            "CFDAUTOPIPE_JOB_STORE_DIR": "", "CFDAUTOPIPE_DATA_ROOT": ""}, clear=False):
        with mock.patch.object(W, "_central_data_root", return_value=Path(data_root)):
            yield


def _read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _events(run: RunLifecycle):
    return [json.loads(ln) for ln in
            Path(run.events_path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def _job_events(store: Path, job_id: str):
    return [json.loads(ln) for ln in
            (Path(store) / job_id / "progress.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()]


def _wait_for(predicate, timeout: float = 3.0, interval: float = 0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def test_start_registers_running_and_streams_live_samples_to_api():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        scratch = td / "scratch"
        cfg = _cfg(scratch)
        registry = td / "results_db.json"
        sentinel = {"time": "old", "name": "sentinel_old_run", "success": True,
                    "CL": 9.9, "CD": 8.8}
        registry.write_text(json.dumps([sentinel], ensure_ascii=False), encoding="utf-8")
        store = data_root / "job_progress"
        log = logging.getLogger("cfa.lifecycle.test")
        log.setLevel(logging.INFO)
        with _api_env(data_root):
            run = run_lifecycle(
                cfg, project="cylinder2d_re100", project_root=td / "projects",
                title="Cylinder live lifecycle test", heartbeat_interval_s=0.05,
                poll_interval_s=0.02, auto_sync_force_history=False,
                registry_path=registry, data_root=data_root, job_store_dir=store)
            try:
                run.start()
                # -- pre-start registration: run dir, run.json=running, job store
                assert run.run_dir.is_dir()
                assert run.run_dir.parent == (td / "projects" / "cylinder2d_re100" / "runs").resolve()
                assert (td / "projects" / "cylinder2d_re100" / "project.json").is_file()
                assert run.events_path == Path(run_common.run_events_path(run.run_dir, cfg.name))
                assert run.log_path.is_file()
                live_run = _read_json(run.run_dir / "run.json")
                assert live_run["status"] == "running"
                assert live_run["job_id"] == run.job_id and live_run["name"] == cfg.name
                assert live_run["log"] == str(run.log_path)
                assert live_run["events"] == str(run.events_path)
                assert _read_json(run.run_dir / "run.json")["status"] == "running"
                assert not (run.run_dir / "result.json").exists()
                assert (store / run.job_id / "job_meta.json").is_file()
                meta_doc = _read_json(store / run.job_id / "job_meta.json")
                assert meta_doc["schema_version"] == "cfd.job.v1"
                assert meta_doc["job_id"] == run.job_id and meta_doc["status"] == "running"
                ev0 = _events(run)
                assert ev0[0]["event"] == "run_start" and ev0[0]["run_id"] == run.run_id
                assert ev0[0]["job_id"] == run.job_id
                listing = W.jobs_list(status="all", limit=20)
                assert listing["ok"] is True and listing["active_count"] == 1
                live_summary = next(j for j in listing["jobs"] if j["job_id"] == run.job_id)
                assert live_summary["status"] == "running"
                assert live_summary["stage"]["id"] == "plan"
                det = W.jobs_detail(run.job_id)
                assert det["ok"] is True and det["job"]["heartbeat"]["state"] == "fresh"

                # -- live log tail + stage/progress/residual/force samples
                log.info("hello lifecycle log line for tail")
                run.stage("iterate", message="求解迭代")
                run.progress(2, 10)
                run.residuals(2, {"continuity": 1e-3, "x-velocity": 2e-4})
                run.forces(CL=0.42, CD=0.015, forces_complete=True, iteration=2)
                run.heartbeat()
                time.sleep(0.16)                       # let background heartbeats fire
                assert len([e for e in _job_events(store, run.job_id)
                            if e.get("type") == "heartbeat"]) >= 2
                live_run = _read_json(run.run_dir / "run.json")
                assert live_run["status"] == "running"
                assert live_run["progress"]["current"] == 2 and live_run["progress"]["target"] == 10
                assert live_run["latest_residuals"]["continuity"] == 1e-3
                assert live_run["latest_forces"]["CL"] == 0.42
                assert live_run["heartbeat_at"]
                det = W.jobs_detail(run.job_id)
                job = det["job"]
                assert job["status"] == "running"
                assert job["stage"]["id"] == "iterate"
                assert job["progress"]["kind"] == "determinate"
                assert job["progress"]["current"] == 2 and job["progress"]["target"] == 10
                assert abs(job["metrics"]["residuals"]["latest"]["continuity"] - 1e-3) < 1e-12
                res_samples = job["metrics"]["residuals"]["samples"]["continuity"]
                assert res_samples and res_samples[-1]["i"] == 2
                force_samples = job["metrics"]["forces"]["samples"]
                assert force_samples and force_samples[-1]["i"] == 2
                assert force_samples[-1]["values"]["CL"] == 0.42
                assert force_samples[-1]["values"]["CD"] == 0.015
                assert any("hello lifecycle log line" in ln
                           for ln in job["log_tail"]["lines"]), job["log_tail"]
                assert any(e.get("event") == "status" and e.get("message") == "求解迭代"
                           for e in _events(run))

                # -- artifact supplied by the runner is auto-registered
                report = run.run_dir / "report.md"
                report.write_text("# lifecycle test report\n", encoding="utf-8")
                final = run.succeed({"CL": 0.42, "CD": 0.015, "converged": True,
                                     "forces_complete": True, "iterations": 10,
                                     "files": [str(report)]})
                assert final["success"] is True and final["status"] == "completed"
                rj = _read_json(run.run_dir / "result.json")
                assert rj["success"] is True and rj["status"] == "completed"
                assert rj["CL"] == 0.42 and rj["CD"] == 0.015 and rj["converged"] is True
                assert str(report) in rj["files"]
                assert rj["run_id"] == run.run_id and rj["job_id"] == run.job_id
                assert Path(rj["log_path"]) == run.log_path
                summary = _read_json(run.run_dir / f"{cfg.name}.result.json")
                assert summary["success"] is True and summary["CL"] == 0.42
                assert summary["max_iterations"] == 100
                done_run = _read_json(run.run_dir / "run.json")
                assert done_run["status"] == "done" and done_run["exit_code"] == 0
                assert done_run["job_status"] == "completed"
                assert done_run["finished"] and done_run["result"]["CL"] == 0.42
                assert done_run["result"]["status"] == "completed"
                ev = _events(run)
                ends = [e for e in ev if e.get("event") == "run_end"]
                assert len(ends) == 1 and ends[0]["success"] is True
                assert ends[0]["status"] == "completed" and ends[0]["run_id"] == run.run_id
                det = W.jobs_detail(run.job_id)
                job = det["job"]
                assert job["status"] == "completed"
                assert job["outcome"]["convergence_claimed"] is True
                assert job["outcome"]["grade"] == "converged_unvalidated"
                assert job["iterations_completed"] == 10
                assert any(a["id"] == "result" and a["status"] == "ready"
                           for a in job["artifacts"])
                assert any(a["label"] == "report.md" and a["status"] == "ready"
                           for a in job["artifacts"])
                # -- memory auto-registration is append-only; old entry preserved
                rows = _read_json(registry)
                assert len(rows) == 2 and rows[0] == sentinel
                assert rows[1]["name"] == cfg.name and rows[1]["success"] is True
                assert rows[1]["CL"] == 0.42 and str(report) in rows[1]["files"]
                # -- idempotent second finish does not duplicate registrations/events
                again = run.succeed({"CL": 0.0, "CD": 0.0})
                assert again is final
                assert len(_read_json(registry)) == 2
                assert len([e for e in _events(run) if e.get("event") == "run_end"]) == 1
            finally:
                if not run.finalized:
                    run.fail("test cleanup")


def test_failure_keeps_reason_in_files_api_and_registry():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="cyl_fail")
        registry = td / "results_db.json"
        registry.write_text("[]", encoding="utf-8")
        store = data_root / "job_progress"
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_fail", project_root=td / "projects",
                                heartbeat_interval_s=0.2,
                                registry_path=registry, data_root=data_root,
                                job_store_dir=store)
            caught = False
            try:
                with run:
                    run.stage("iterate", message="求解迭代")
                    run.progress(3, 10)
                    raise RuntimeError("solver blew up at iteration 3")
            except RuntimeError as exc:
                caught = "blew up" in str(exc)
            assert caught, "the original runner exception must propagate"
            assert run.finalized
            rj = _read_json(run.run_dir / "result.json")
            assert rj["success"] is False and rj["status"] == "failed"
            assert "RuntimeError: solver blew up at iteration 3" in rj["error"]
            assert "solver blew up" in rj["message"]
            assert rj["iterations"] == 3
            run_doc = _read_json(run.run_dir / "run.json")
            assert run_doc["status"] == "failed" and run_doc["exit_code"] == 1
            assert run_doc["stage"] == "iterate"
            assert "solver blew up" in run_doc["error"]
            assert _read_json(run.run_dir / f"{cfg.name}.result.json")["success"] is False
            end = [e for e in _events(run) if e.get("event") == "run_end"]
            assert len(end) == 1 and end[0]["success"] is False and end[0]["status"] == "failed"
            assert "solver blew up" in end[0]["message"]
            det = W.jobs_detail(run.job_id)
            job = det["job"]
            assert job["status"] == "failed" and job["outcome"]["grade"] == "none"
            assert "solver blew up" in job["error"]["what_happened"]
            rows = _read_json(registry)
            assert len(rows) == 1 and rows[0]["name"] == cfg.name
            assert rows[0]["success"] is False and "solver blew up" in rows[0]["message"]


def test_cancel_marks_cancelled_with_reason_and_skips_results_registry():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="cyl_cancel")
        registry = td / "results_db.json"
        registry.write_text("[]", encoding="utf-8")
        store = data_root / "job_progress"
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_cancel", project_root=td / "projects",
                                heartbeat_interval_s=1.0, registry_path=registry,
                                data_root=data_root, job_store_dir=store)
            with run:
                run.stage("iterate")
                run.progress(1, 5)
                run.cancel("operator aborted the solve")
            assert run.finalized
            rj = _read_json(run.run_dir / "result.json")
            assert rj["success"] is False and rj["status"] == "cancelled"
            assert rj["error"] == "operator aborted the solve"
            run_doc = _read_json(run.run_dir / "run.json")
            assert run_doc["status"] == "cancelled" and run_doc["exit_code"] == 130
            end = [e for e in _events(run) if e.get("event") == "run_end"]
            assert len(end) == 1 and end[0]["status"] == "cancelled"
            job = W.jobs_detail(run.job_id)["job"]
            assert job["status"] == "cancelled"
            assert "operator aborted" in job["error"]["what_happened"]
            assert _read_json(registry) == []

            # KeyboardInterrupt inside the context is also a cancellation, not a failure.
            run2 = run_lifecycle(cfg, project="p_cancel", project_root=td / "projects",
                                 heartbeat_interval_s=1.0, registry_path=registry,
                                 data_root=data_root, job_store_dir=store)
            try:
                with run2:
                    run2.stage("iterate")
                    raise KeyboardInterrupt()
            except KeyboardInterrupt:
                pass
            assert _read_json(run2.run_dir / "run.json")["status"] == "cancelled"
            rj2 = _read_json(run2.run_dir / "result.json")
            assert rj2["status"] == "cancelled" and "KeyboardInterrupt" in rj2["error"]
            assert _read_json(registry) == []


def test_incremental_force_history_chunks_and_history_shapes():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        scratch = td / "scratch"
        scratch.mkdir()
        cfg = _cfg(scratch, name="cyl_hist", max_iterations=200)
        fh = scratch / "force_history.json"
        store = data_root / "job_progress"
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_hist", project_root=td / "projects",
                                heartbeat_interval_s=5.0, auto_sync_force_history=False,
                                registry_path=td / "results_db.json",
                                data_root=data_root, job_store_dir=store)
            try:
                run.start()
                run.stage("iterate")
                # The real custom runner writes force_history into its scratch
                # output_dir AFTER start: lazy discovery must still find it.
                fh.write_text(json.dumps({"chunks": [
                    {"chunk": 1, "iterations_added": 25, "iteration": 100,
                     "forces": {"cd": 0.020, "cl": 0.50, "cd_pressure": 0.015,
                                "cd_viscous": 0.005, "raw": "ignored"},
                     "residuals_last": {"continuity": 1e-3, "energy": 1e-5}},
                    {"chunk": 2, "iterations_added": 25, "iteration": 125,
                     "forces": {"cd": 0.019, "cl": 0.52},
                     "residuals_last": {"continuity": 8e-4, "energy": 9e-6}},
                ]}), encoding="utf-8")
                assert run.sync_force_history() == 4     # 2 force + 2 residual samples
                assert run.sync_force_history() == 0     # unchanged: never duplicated
                job = W.jobs_detail(run.job_id)["job"]
                fs = job["metrics"]["forces"]["samples"]
                assert [s["i"] for s in fs] == [100, 125]
                assert fs[0]["values"]["CL"] == 0.5 and fs[0]["values"]["CD"] == 0.02
                assert fs[0]["values"]["CD_pressure"] == 0.015
                assert fs[-1]["values"]["CD"] == 0.019
                rs = job["metrics"]["residuals"]["samples"]["continuity"]
                assert [s["i"] for s in rs] == [100, 125]
                assert abs(rs[-1]["v"] - 8e-4) < 1e-12
                assert job["progress"]["current"] is None or job["progress"]["current"] in (100, 125)
                # append a new chunk -> only the new chunk is emitted
                doc = _read_json(fh)
                doc["chunks"].append({
                    "chunk": 3, "iterations_added": 25, "iteration": 150,
                    "forces": {"cd": 0.018, "cl": 0.53},
                    "residuals_last": {"continuity": 6e-4, "energy": 7e-6}})
                fh.write_text(json.dumps(doc), encoding="utf-8")
                assert run.sync_force_history() == 2
                job = W.jobs_detail(run.job_id)["job"]
                assert len(job["metrics"]["forces"]["samples"]) == 3
                assert job["metrics"]["forces"]["samples"][-1]["i"] == 150
                assert job["metrics"]["forces"]["samples"][-1]["values"]["CD"] == 0.018
                live = _read_json(run.run_dir / "run.json")
                assert live["latest_forces"]["CL"] == 0.53
                assert live["iteration"] == 150
                # a row written just before finish is flushed by finalize
                doc["chunks"].append({
                    "chunk": 4, "iterations_added": 25, "iteration": 175,
                    "forces": {"cd": 0.0175, "cl": 0.54}})
                fh.write_text(json.dumps(doc), encoding="utf-8")
                final = run.succeed({"CL": 0.54, "CD": 0.0175, "converged": False,
                                     "forces_complete": True,
                                     "files": [str(fh)], "iterations": 175})
                assert final["iterations"] == 175
                job = W.jobs_detail(run.job_id)["job"]
                assert len(job["metrics"]["forces"]["samples"]) == 4
                assert job["metrics"]["forces"]["samples"][-1]["i"] == 175
            finally:
                if not run.finalized:
                    run.fail("test cleanup")

            # Existing generic "history" row shape (step/time_s/uppercase fields).
            fh2 = scratch / "cyl_hist_force_history.json"
            fh2.write_text(json.dumps({"history": [
                {"step": 10, "time_s": 0.5, "CD": 0.03, "CL": 0.2,
                 "Fx": 1.25, "Fy": 2.5, "forces_complete": True},
                {"step": 20, "time_s": 1.0, "CD": 0.028, "CL": 0.21,
                 "forces_complete": True},
            ]}), encoding="utf-8")
            run2 = run_lifecycle(cfg, project="p_hist", project_root=td / "projects",
                                 heartbeat_interval_s=5.0, auto_sync_force_history=False,
                                 force_history_path=fh2,
                                 registry_path=td / "results_db.json",
                                 data_root=data_root, job_store_dir=store)
            try:
                run2.start()
                run2.stage("iterate")
                assert run2.sync_force_history() == 2
                samples = W.jobs_detail(run2.job_id)["job"]["metrics"]["forces"]["samples"]
                assert [s["i"] for s in samples] == [10, 20]
                assert samples[0]["values"]["Fx"] == 1.25
                assert samples[0]["values"]["Fy"] == 2.5
                assert samples[0]["values"]["time_s"] == 0.5
                run2.succeed({"CL": 0.21, "CD": 0.028, "forces_complete": True})
            finally:
                if not run2.finalized:
                    run2.fail("test cleanup")


def test_background_force_history_watcher_projects_new_rows():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        scratch = td / "scratch"
        scratch.mkdir()
        cfg = _cfg(scratch, name="cyl_watch")
        fh = scratch / "force_history.json"
        fh.write_text(json.dumps({"history": [
            {"step": 5, "CD": 0.04, "CL": 0.10, "forces_complete": True}]}),
            encoding="utf-8")
        store = data_root / "job_progress"
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_watch", project_root=td / "projects",
                                heartbeat_interval_s=0.05, poll_interval_s=0.02,
                                auto_sync_force_history=True,
                                registry_path=td / "results_db.json",
                                data_root=data_root, job_store_dir=store)
            try:
                run.start()
                run.stage("iterate")

                def got_one():
                    job = W.jobs_detail(run.job_id)["job"]
                    samples = job["metrics"]["forces"]["samples"]
                    return len(samples) == 1 and samples[0]["i"] == 5

                assert _wait_for(got_one), "background watcher did not project first row"
                doc = _read_json(fh)
                doc["history"].append({"step": 15, "CD": 0.035, "CL": 0.12,
                                       "forces_complete": True})
                fh.write_text(json.dumps(doc), encoding="utf-8")

                def got_two():
                    job = W.jobs_detail(run.job_id)["job"]
                    samples = job["metrics"]["forces"]["samples"]
                    return len(samples) == 2 and samples[-1]["i"] == 15

                assert _wait_for(got_two), "background watcher did not project appended row"
                assert len({(s["i"], s["values"]["CD"])
                            for s in W.jobs_detail(run.job_id)["job"]["metrics"]["forces"]["samples"]}) == 2
                run.succeed({"CL": 0.12, "CD": 0.035, "forces_complete": True})
            finally:
                if not run.finalized:
                    run.fail("test cleanup")


def test_events_and_run_json_are_read_by_existing_webui_helpers():
    from webui.projects import list_runs
    from webui.run_progress import latest_progress, progress_label
    from webui.run_view import summarize_run

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="cyl_webui", max_iterations=20)
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_web", project_root=td / "projects",
                                heartbeat_interval_s=2.0,
                                registry_path=td / "results_db.json",
                                data_root=data_root,
                                job_store_dir=data_root / "job_progress")
            with run:
                run.stage("iterate")
                run.progress(3, 20)
                events = _events(run)
                st = latest_progress(events)
                assert st["phase"] == "求解", st
                assert st["done"] == 3 and st["total"] == 20
                assert abs(st["percent"] - 15.0) < 1e-9
                assert "3/20" in progress_label(st)
                run.succeed({"CL": 0.45, "CD": 0.015, "converged": False,
                             "forces_complete": True, "iterations": 20})
            project = td / "projects" / "p_web"
            rows = list_runs(project)
            assert len(rows) == 1 and rows[0]["status"] == "done"
            assert rows[0]["result"]["CL"] == 0.45 and rows[0]["result"]["CD"] == 0.015
            summary = summarize_run(run.run_dir, project_path=project)
            assert summary["status"] == "done"
            assert summary["CL"] == 0.45 and summary["CD"] == 0.015
            assert abs(summary["LD"] - 30.0) < 1e-9
            assert summary["converged"] is False and summary["iterations"] == 20


def test_http_jobs_api_reads_running_lifecycle_then_terminal_state():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="cyl_http")
        store = data_root / "job_progress"
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_http", project_root=td / "projects",
                                heartbeat_interval_s=0.05, poll_interval_s=0.02,
                                registry_path=td / "results_db.json",
                                data_root=data_root, job_store_dir=store)
            srv = None
            try:
                run.start()
                run.stage("iterate")
                run.progress(4, 8)
                run.residuals(4, {"continuity": 5e-4})
                run.forces(CL=0.33, CD=0.012, forces_complete=True, iteration=4)
                srv = W.make_server("127.0.0.1", 0)
                port = srv.server_address[1]
                threading.Thread(target=srv.serve_forever,
                                 kwargs={"poll_interval": 0.05}, daemon=True).start()

                def get(path):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    body = resp.read()
                    status = resp.status
                    conn.close()
                    return status, json.loads(body)

                code, body = get("/api/jobs?status=all&limit=20")
                assert code == 200 and body["ok"] is True
                assert body["schema_version"] == "workbench.jobs.v1"
                match = [j for j in body["jobs"] if j["job_id"] == run.job_id]
                assert match and match[0]["status"] == "running"
                assert match[0]["progress"]["current"] == 4
                code, body = get(f"/api/jobs/{run.job_id}")
                assert code == 200 and body["ok"] is True
                job = body["job"]
                assert job["status"] == "running" and job["stage"]["id"] == "iterate"
                assert job["progress"]["current"] == 4 and job["progress"]["target"] == 8
                assert job["metrics"]["forces"]["samples"][-1]["values"]["CL"] == 0.33
                assert job["metrics"]["residuals"]["latest"]["continuity"] == 5e-4
                assert job["heartbeat"]["state"] == "fresh"
                run.succeed({"CL": 0.33, "CD": 0.012, "forces_complete": True,
                             "converged": False, "iterations": 8})
                code, body = get(f"/api/jobs/{run.job_id}")
                assert code == 200 and body["job"]["status"] == "completed"
                assert body["job"]["iterations_completed"] == 8
            finally:
                if srv is not None:
                    srv.shutdown()
                    srv.server_close()
                if not run.finalized:
                    run.fail("test cleanup")


def test_resolved_config_snapshot_for_preset_cfg_and_runtime_refresh():
    from cfdautopipe import transient_guard as TG

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = SimulationConfig.from_file(ROOT / "examples" / "cylinder2d_re100_preset.yaml")
        resolution = getattr(cfg, "_preset_resolution", None)
        assert resolution is not None and resolution.sha256
        readback_file = td / "setup_readback_unit.json"
        readback_file.write_text(json.dumps({"solver": {"type": "pressure-based"}}),
                                 encoding="utf-8")
        with _api_env(data_root):
            run = run_lifecycle(cfg, project="p_snap", project_root=td / "projects",
                                heartbeat_interval_s=2.0,
                                registry_path=td / "results_db.json",
                                data_root=data_root,
                                job_store_dir=data_root / "job_progress")
            try:
                run.start()
                yaml_path = run.run_dir / "resolved_config.yaml"
                prov_path = run.run_dir / "resolved_config.yaml.provenance.json"
                snap_path = run.run_dir / "config_snapshot.json"
                assert yaml_path.is_file() and prov_path.is_file() and snap_path.is_file()
                prov = _read_json(prov_path)
                snap = _read_json(snap_path)
                yaml_sha = hashlib.sha256(yaml_path.read_bytes()).hexdigest()
                assert prov["sha256"] == yaml_sha == prov["resolved_yaml_sha256"]
                assert "extends:" not in yaml_path.read_text(encoding="utf-8")
                labels = [str(layer.get("label")) for layer in prov["layers"]]
                assert any(label.startswith("preset:") for label in labels), labels
                assert labels[-1] == "case"
                assert any(str(src).startswith("preset:") for src in prov["sources"].values())
                assert str(prov["sources"].get("fluid.time", "")).startswith("preset:")
                assert str(prov["sources"].get("fluid.time", "")).endswith(
                    "incomp_laminar_transient.yaml")
                assert snap["schema"] == TG.RESOLVED_CONFIG_SCHEMA
                assert snap["config"]["name"] == cfg.name
                assert snap["config"]["fluid"]["time"] == "transient"
                meta = snap["metadata"]
                assert meta["preset_hash"] == resolution.sha256
                assert meta["run_id"] == run.run_id and meta["job_id"] == run.job_id
                assert str(meta["preset_source_yaml"]).endswith("cylinder2d_re100_preset.yaml")
                assert meta["snapshot_origin"].startswith("presets.resolve_preset_file")
                assert any(f.get("label") == "source_yaml" and f.get("exists") is True
                           for f in snap["files"])
                running_doc = _read_json(run.run_dir / "run.json")
                assert running_doc["resolved_config"] == str(yaml_path)
                assert running_doc["config_provenance"] == str(prov_path)
                assert running_doc["config_snapshot"] == str(snap_path)
                # Runtime read-back references/files merge into the same snapshot.
                run.refresh_resolved_snapshot(
                    readback={"setup_readback_ref": "setup_readback_unit.json",
                              "last_runtime_readback_stage": "setup_post_init"},
                    files={"setup_readback": readback_file},
                    metadata={"last_readback_stage": "setup_post_init"})
                snap = _read_json(snap_path)
                assert snap["runtime_readback"]["setup_readback_ref"] == "setup_readback_unit.json"
                assert any(f.get("label") == "setup_readback" and f.get("exists") is True
                           and f.get("sha256") for f in snap["files"])
                assert snap["metadata"]["last_readback_stage"] == "setup_post_init"
                run.succeed({"CL": 0.12, "CD": 0.03, "forces_complete": True})
                snap = _read_json(snap_path)
                assert snap["metadata"]["terminal_status"] == "completed"
                assert snap["runtime_readback"]["setup_readback_ref"] == "setup_readback_unit.json"
                labels_after = {f.get("label") for f in snap["files"]}
                assert {"result_json", "named_result_json", "run_json"} <= labels_after
                assert hashlib.sha256(yaml_path.read_bytes()).hexdigest() == prov["sha256"]
            finally:
                if not run.finalized:
                    run.fail("test cleanup")


def test_resolved_config_snapshot_for_code_built_cfg_without_preset():
    from cfdautopipe import transient_guard as TG

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="plain_no_preset", max_iterations=100)
        assert not hasattr(cfg, "_preset_resolution")
        assert not hasattr(cfg, "_source_yaml_path")
        with _api_env(data_root):
            run = run_lifecycle(
                cfg, run_dir=td / "run_plain", heartbeat_interval_s=2.0,
                registry_path=td / "results_db.json", data_root=data_root,
                job_store_dir=data_root / "job_progress",
                config_source_label="cfg:unit_test",
                readback={"initial_readback_ref": "none"},
                snapshot_metadata={"origin_test": True})
            try:
                run.start()
                yaml_path = run.run_dir / "resolved_config.yaml"
                prov_path = run.run_dir / "resolved_config.yaml.provenance.json"
                snap_path = run.run_dir / "config_snapshot.json"
                assert yaml_path.is_file() and prov_path.is_file() and snap_path.is_file()
                prov = _read_json(prov_path)
                snap = _read_json(snap_path)
                assert hashlib.sha256(yaml_path.read_bytes()).hexdigest() == prov["sha256"]
                assert prov["layers"] == []
                assert prov["entry_path"] == "cfg:unit_test"
                assert prov["sources"] and all(v == "cfg:unit_test" for v in prov["sources"].values())
                assert prov["sources"]["solve.max_iterations"] == "cfg:unit_test"
                assert snap["schema"] == TG.RESOLVED_CONFIG_SCHEMA
                assert snap["config"]["name"] == "plain_no_preset"
                assert snap["config"]["solve"]["max_iterations"] == 100
                assert snap["runtime_readback"]["initial_readback_ref"] == "none"
                meta = snap["metadata"]
                assert meta["preset_hash"] is None
                assert meta["origin_test"] is True
                assert meta["snapshot_origin"].startswith("effective_cfg")
            finally:
                if not run.finalized:
                    run.succeed({"CL": 0.2, "CD": 0.04, "forces_complete": True})
            snap = _read_json(snap_path)
            assert snap["metadata"]["terminal_status"] == "completed"
            assert any(f.get("label") == "result_json" for f in snap["files"])


def test_explicit_run_dir_and_wrap_runner_convenience():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        cfg = _cfg(td / "scratch", name="cyl_wrap")
        registry = td / "results_db.json"
        with _api_env(data_root):
            explicit = td / "custom_run_dir"
            run = RunLifecycle(cfg, run_dir=explicit, heartbeat_interval_s=2.0,
                               registry_path=registry, data_root=data_root,
                               job_store_dir=data_root / "job_progress")
            with run:
                run.stage("iterate")
                run.progress(1, 2)
                run.succeed({"CL": 0.1, "CD": 0.05, "forces_complete": True})
            assert run.run_dir == explicit.resolve()
            assert _read_json(explicit / "run.json")["status"] == "done"

            def fake_runner(cfg_obj):
                return {"CL": 0.7, "CD": 0.02, "converged": True,
                        "forces_complete": True, "iterations": 5}

            wrapped = wrap_runner(fake_runner, lifecycle_kwargs={
                "project": "p_wrap", "project_root": td / "projects",
                "heartbeat_interval_s": 2.0, "registry_path": registry,
                "data_root": data_root, "job_store_dir": data_root / "job_progress"})
            out = wrapped(cfg)
            assert out["CL"] == 0.7
            rows = _read_json(registry)
            assert [r["name"] for r in rows] == ["cyl_wrap", "cyl_wrap"]
            assert rows[-1]["success"] is True and rows[-1]["CL"] == 0.7
            run_dirs = sorted((td / "projects" / "p_wrap" / "runs").iterdir())
            assert len(run_dirs) == 1
            assert _read_json(run_dirs[0] / "result.json")["CL"] == 0.7


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"all run-lifecycle checks passed ({len(tests)})")
