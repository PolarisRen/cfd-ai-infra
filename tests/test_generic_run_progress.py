"""Offline verification: the generic ``cfdautopipe run`` path (any case config)
writes the shared job_progress store and becomes visible through ``/api/jobs``
and job detail (the data source of the "任务与进度" page).

Uses only temporary fixtures and injected fake Fluent sessions / apply_plan;
never launches Fluent, never touches the real data root or historical ARL runs.
Run: python tests/test_generic_run_progress.py
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import run_progress as RP  # noqa: E402
import cfdautopipe.service.solve as S  # noqa: E402
import cfdautopipe.tools as T  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402

CLIENT = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
_FORCES = {
    "CL": 0.00127, "CD": 5.512, "forces_complete": True,
    "zones": ["cylinder"], "flow_direction": [1.0, 0.0],
    "net_total": [2.756, 0.00064, 0.0],
    "net_pressure": [1.34, 0.0005, 0.0],
    "net_viscous": [1.41, 0.0001, 0.0],
    "per_zone": {"cylinder": {"pressure": [1.34, 0.0005, 0.0],
                              "viscous": [1.41, 0.0001, 0.0],
                              "total": [2.756, 0.00064, 0.0]}},
}


class _Transcript:
    def __init__(self):
        self.cb = None

    def register_callback(self, cb):
        self.cb = cb
        return 1

    def start(self):
        pass

    def stop(self):
        pass

    def unregister_callback(self, cb):
        if self.cb is cb:
            self.cb = None


class _FakeSess:
    def __init__(self):
        self.transcript = _Transcript()
        self.exited = False
        self.settings = SimpleNamespace(solution=SimpleNamespace(
            run_calculation=SimpleNamespace(transient_controls=SimpleNamespace(
                max_iterations_per_time_step=20))))


def _cfg(out_dir, *, name="generic_case_probe", steady=True, dimension="3d",
         max_iterations=5):
    mesh = Path(out_dir).parent / "mesh" / "case_mesh.msh.h5"
    mesh.parent.mkdir(parents=True, exist_ok=True)
    mesh.write_bytes(b"fake-mesh-not-fluent")
    return SimulationConfig.from_dict({
        "name": name, "dimension": dimension, "output_dir": str(out_dir),
        "case_file": str(mesh), "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": "steady" if steady else "transient",
                  "density": 1.0, "viscosity": 0.01, "energy": False,
                  "operating_pressure": 0.0},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet", "magnitude": 1.0, "direction": [1.0, 0.0, 0.0]},
            "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "cylinder": {"type": "wall", "no_slip": True},
            "top": {"type": "symmetry"}, "bottom": {"type": "symmetry"}}},
        "solve": {"max_iterations": max_iterations, "parallel": 2,
                  "transient_time_step": 0.05},
        "results": {"forces": ["cylinder"], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0,
            "lift_axis": "y", "drag_axis": "x"}},
        "report": {"auto": False, "format": "md"},
    })


def _find_job_dirs(store: Path):
    store = Path(store)
    return sorted(p for p in store.iterdir() if p.is_dir()) if store.is_dir() else []


def _probe_live_api(data_root: Path, *, seen: dict):
    with mock.patch.object(W, "_central_data_root", return_value=data_root):
        listing = W.jobs_list(status="all", limit=20, order="updated")
        assert listing["ok"] is True and listing["active_count"] == 1, listing
        job = next(j for j in listing["jobs"] if j["status"] == "running")
        seen.update({
            "job_id": job["job_id"], "status": job["status"],
            "display_state": job["display_state"],
            "stage": (job.get("stage") or {}).get("id"),
            "progress": dict(job.get("progress") or {}),
            "heartbeat": dict(job.get("heartbeat") or {}),
            "title": job.get("study_title"),
            "goal": job.get("goal_summary"),
        })
        det = W.jobs_detail(job["job_id"])
        seen["detail_ok"] = det["ok"]
        seen["stages_running"] = [s["id"] for s in det["job"]["stages"]
                                  if s["status"] == "running"]


def _patch_run(fake_plan, fake_iterate=None, *, extra_forces=None):
    forces = dict(_FORCES)
    if extra_forces:
        forces.update(extra_forces)
    patches = [
        mock.patch.object(T, "apply_plan", fake_plan),
        mock.patch.object(S, "_extract_forces", lambda *a, **k: dict(forces)),
        mock.patch.object(S, "_extract_moments", lambda *a, **k: None),
        mock.patch.object(S, "_extract_yplus", lambda *a, **k: None),
        mock.patch.object(S, "_export_contours", lambda *a, **k: []),
        mock.patch.object(S, "_write_residual_meta", lambda *a, **k: None),
        mock.patch("cfdautopipe.viz_utils.export_ensight_and_convert_vtp",
                   lambda *a, **k: {"ok": False, "reason": "unit"}),
        mock.patch("cfdautopipe.run_snapshot.write_run_snapshot",
                   lambda *a, **k: Path(str(a[0].output_dir)) / "unit_snapshot.json"),
        mock.patch("cfdautopipe.procguard.GUARD.close", lambda *a, **k: None),
        mock.patch("cfdautopipe.memory.record_run", lambda *a, **k: None),
    ]
    if fake_iterate is not None:
        patches.append(mock.patch.object(T, "iterate", fake_iterate))
    return patches


class _EnterStack:
    def __init__(self, patches):
        self._patches = patches
        self._entered = []

    def __enter__(self):
        for p in self._patches:
            self._entered.append(p.__enter__())
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.__exit__(*exc)
        return False


def test_generic_steady_case_uses_default_store_and_is_visible_in_jobs_api():
    """Config/run-driven (non-2D, non-route_2d) steady generic run -> data/job_progress."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        store = data_root / "job_progress"          # default location, no store env override
        out_dir = data_root / "runs" / "generic_case" / "probe"
        cfg = _cfg(out_dir, name="generic_case_probe", steady=True, dimension="3d",
                   max_iterations=5)
        sess = _FakeSess()
        live = {}

        def fake_apply_plan(sess_arg, plan, pause_event=None, on_step=None, **kwargs):
            results = []
            for st in plan:
                tool = st.get("tool")
                if tool == "iterate":
                    # transcript lines drive the real _poll thread -> on_iteration
                    if sess_arg.transcript.cb is not None:
                        sess_arg.transcript.cb("   2  2.0000e-02  3.0000e-03  4.0000e-03\n")
                        sess_arg.transcript.cb("   5  8.0000e-03  1.0000e-03  2.0000e-03\n")
                    time.sleep(2.3)
                    _probe_live_api(data_root, seen=live)
                    res = {"ok": True, "data": {
                        "n": 5, "residual_source": "transcript", "converged": None,
                        "residuals": {"continuity": [0.05, 0.04, 0.03, 0.02, 0.01],
                                      "x-velocity": [1e-3, 8e-4, 6e-4, 4e-4, 2e-4],
                                      "y-velocity": [9e-4, 7e-4, 5e-4, 3e-4, 1e-4]}}}
                elif tool == "report_forces":
                    res = {"ok": True, "data": {"CL": 0.00127, "CD": 5.512,
                                                "net_total": [2.756, 0.00064, 0.0],
                                                "forces_complete": True}}
                else:
                    res = {"ok": True, "data": f"{tool}-ok"}
                results.append({"step": st, **res})
                if on_step is not None:
                    on_step(st, res)
            return results

        env = {"CFDAUTOPIPE_DATA_ROOT": str(data_root)}
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="unit-test", source="user_conversation")
        patches = _patch_run(fake_apply_plan)
        patches.append(mock.patch.object(S, "launch_fluent", lambda *a, **k: sess))
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with _EnterStack(patches):
                res = S.run_fluent_plan(cfg, approval=approval)
        assert res["success"] is True, res
        # Live API probe happened while the run was still executing.
        assert live["status"] == "running" and live["display_state"] == "running"
        assert live["title"] == "generic_case_probe"
        assert live["goal"] and "generic_case_probe" in live["goal"]
        assert live["detail_ok"] is True and live["stage"] == "iterate"
        assert live["progress"]["kind"] == "determinate"
        assert (live["progress"]["current"], live["progress"]["target"]) == (5.0, 5.0)
        assert live["heartbeat"]["state"] == "fresh"
        assert "iterate" in live["stages_running"]

        job_dirs = _find_job_dirs(store)
        assert len(job_dirs) == 1, job_dirs
        job_dir = job_dirs[0]
        assert job_dir.name.startswith("run_")
        meta = json.loads((job_dir / "job_meta.json").read_text(encoding="utf-8"))
        assert meta["schema_version"] == JP.JOB_META_SCHEMA_VERSION
        assert meta["job_id"] == job_dir.name == live["job_id"]
        assert meta["route"] == "B" and meta["owner_label"] == "service.execute"
        assert meta["study_id"] == meta["study_title"] == "generic_case_probe"
        assert "不宣称收敛" in meta["goal_summary"]
        assert meta["approval"]["required"] is False
        txt_meta = json.dumps(meta, ensure_ascii=False)
        assert str(td) not in txt_meta and "trial_output_ref" not in txt_meta
        evs = [json.loads(ln) for ln in (job_dir / "progress.jsonl")
               .read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert evs[0]["type"] == "job_created" and evs[-1]["type"] == "job_finished"
        assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
        assert evs[-1]["status"] == "completed"
        assert evs[-1]["outcome"]["convergence_claimed"] is False
        assert evs[-1]["iterations_completed"] == 5
        assert any(e["type"] == "sample_batch" and e.get("residuals") for e in evs)
        assert any(e["type"] == "sample_batch" and e.get("forces") for e in evs)

        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                assert W.jobs_list(status="active", limit=20)["active_count"] == 0
                listing = W.jobs_list(status="all", limit=20, order="updated")
                assert listing["ok"] is True
                assert listing["reporting"]["live_progress_enabled"] is True
                s = next(j for j in listing["jobs"] if j["job_id"] == job_dir.name)
                assert s["status"] == "completed"
                assert s["display_state"] == "completed_with_warnings"
                assert s["outcome"]["grade"] in ("unconverged", "warning"), s["outcome"]
                assert s["outcome"]["convergence_claimed"] is False
                assert s["iterations_completed"] == 5
                assert s["heartbeat"]["state"] == "not_available"
                detail = W.jobs_detail(job_dir.name)
                assert detail["ok"] is True
                det = detail["job"]
                assert det["status"] == "completed" and det["reconstructed"] is False
                assert det["timeline_confidence"] == "events"
                assert det["source"] == "progress_events"
                assert det["outcome"]["grade"] in ("unconverged", "warning")
                assert det["outcome"]["convergence_claimed"] is False
                ids = {st["id"] for st in det["stages"] if st["status"] != "not_run"}
                assert {"launch", "mesh_preflight", "setup", "initialize",
                        "iterate", "extract", "save"} <= ids, ids
                it = next(st for st in det["stages"] if st["id"] == "iterate")
                assert it["status"] == "done"
                assert (it["progress"]["current"], it["progress"]["target"]) == (5.0, 5.0)
                assert det["metrics"]["forces"]["available"] is True
                assert det["metrics"]["forces"]["net"]["CD"] == 5.512
                residuals = det["metrics"]["residuals"]
                assert residuals["available"] is True
                assert residuals["samples"]["continuity"][-1]["v"] == 0.01
                blob = json.dumps({"listing": listing, "detail": detail}, ensure_ascii=False)
                assert str(td) not in blob and str(store) not in blob
                assert "trial_output_ref" not in blob and "run_relpath" not in blob
                assert "E:\\" not in blob and "E:/" not in blob
                assert not any(t.name.startswith("generic-run-progress-heartbeat-")
                               and t.is_alive() for t in __import__("threading").enumerate())


def test_generic_transient_per_step_driver_visible_live_and_terminal():
    """Generic transient driver (one time step per iterate) -> same shared store/API."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        store = data_root / "job_progress"
        out_dir = data_root / "runs" / "route_2d" / "cylinder_re100" / "run_fine"
        cfg = _cfg(out_dir, name="cylinder2d_fine_run", steady=False, dimension="2d",
                   max_iterations=20)
        sess = _FakeSess()
        live_seen = {}
        calls = {"iterate": 0}

        def fake_apply_plan(sess_arg, plan, pause_event=None, on_step=None, **kwargs):
            if "report_forces" in [st.get("tool") for st in plan] and not live_seen:
                _probe_live_api(data_root, seen=live_seen)
            results = []
            for st in plan:
                tool = st.get("tool")
                if tool == "report_forces":
                    data = {"CL": 0.00127, "CD": 5.512, "forces_complete": True,
                            "net_total": [2.756, 0.00064, 0.0]}
                else:
                    data = f"{tool}-ok"
                res = {"ok": True, "data": data}
                results.append({"step": st, **res})
                if on_step is not None:
                    on_step(st, res)
            return results

        def fake_iterate(sess_arg, n, stall_timeout=None, time_steps=None, **kw):
            calls["iterate"] += 1
            k = calls["iterate"]
            if time_steps is not None:
                assert int(time_steps) == 1, time_steps
            residuals = {
                "continuity": [round(0.05 - 0.001 * k - 0.0001 * j, 6) for j in range(int(n))],
                "x-velocity": [round(1e-3 / (1 + k + j), 9) for j in range(int(n))],
                "y-velocity": [round(9e-4 / (1 + k + j), 9) for j in range(int(n))],
            }
            return {"ok": True, "data": {"n": int(n), "residuals": residuals,
                                         "residual_source": "transcript",
                                         "converged": False, "diverged": False,
                                         "timeout": False, "errored": False}}

        env = {"CFDAUTOPIPE_DATA_ROOT": str(data_root)}
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="unit-test", source="user_conversation")
        patches = _patch_run(fake_apply_plan, fake_iterate)
        patches.append(mock.patch.object(S, "launch_fluent", lambda *a, **k: sess))
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with _EnterStack(patches):
                res = S.run_fluent_plan(cfg, approval=approval)
        assert res["success"] is True, res
        assert calls["iterate"] == 20
        assert live_seen["status"] == "running"
        assert live_seen["title"] == "cylinder2d_fine_run"
        assert live_seen["stage"] == "iterate"
        assert live_seen["progress"]["kind"] == "determinate"
        assert (live_seen["progress"]["current"], live_seen["progress"]["target"]) == (20.0, 20.0)
        assert live_seen["heartbeat"]["state"] == "fresh"
        assert "iterate" in live_seen["stages_running"]

        job_dirs = _find_job_dirs(store)
        assert len(job_dirs) == 1, job_dirs
        job_dir = job_dirs[0]
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                listing = W.jobs_list(status="all", limit=20, order="updated")
                s = next(j for j in listing["jobs"] if j["job_id"] == job_dir.name)
                assert s["status"] == "completed"
                assert s["display_state"] == "completed_with_warnings"
                assert s["outcome"]["grade"] in ("unconverged", "warning")
                assert s["outcome"]["convergence_claimed"] is False
                assert s["iterations_completed"] == 20
                detail = W.jobs_detail(job_dir.name)
                assert detail["ok"] is True
                residuals = detail["job"]["metrics"]["residuals"]
                assert residuals["available"] is True
                assert len(residuals["samples"]["continuity"]) == 100
                idx = [p["i"] for p in residuals["samples"]["continuity"]]
                assert idx == sorted(idx) and len(set(idx)) == 100, idx[:5]
                # Generic transient driver's real per-step force rows are
                # projected into the same job_progress events.
                forces = detail["job"]["metrics"]["forces"]
                assert forces["available"] is True and forces["source"] == "events"
                assert len(forces["samples"]) == 20, len(forces["samples"])
                assert [s["i"] for s in forces["samples"]] == list(range(1, 21))
                f_last = forces["samples"][-1]["values"]
                assert f_last["CD"] == 5.512 and f_last["CL"] == 0.00127
                assert f_last["time_s"] == 1.0
                assert f_last["net_total"] == [2.756, 0.00064, 0.0]
                blob = json.dumps({"listing": listing, "detail": detail}, ensure_ascii=False)
                assert str(td) not in blob and str(store) not in blob


def test_generic_run_progress_failure_and_diag_never_show_as_converged():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        store = data_root / "job_progress"
        out_dir = data_root / "runs" / "generic_case" / "run_bad"
        cfg = _cfg(out_dir, name="generic_failure_probe", max_iterations=20)
        prog = RP.GenericRunProgress(cfg, store_dir=store)
        assert prog.enabled is True
        prog.session_launched()
        prog.on_iteration(5, 20)
        prog.finalize({"success": False, "message": "unit forced failure"})
        job_dir = _find_job_dirs(store)[0]
        js = JP.JobStore(store_dir=store, data_root=data_root, reconstruct=False)
        det = js.get_job(job_dir.name)["job"]
        assert det["status"] == "failed" and det["display_state"] == "failed"
        assert det["outcome"]["grade"] == "none"
        assert det["outcome"]["convergence_claimed"] is False
        assert det["error"]["code"] == "GENERIC_RUN_FAILED"
        assert "unit forced failure" in det["error"]["raw_message_sanitized"]
        # 5/20 real iterations were reported before failure; no invented target.
        assert det["progress"]["kind"] == "determinate"
        assert (det["progress"]["current"], det["progress"]["target"]) == (5.0, 20.0)
        assert det["progress"]["percent"] == 25.0
        assert det["metrics"]["residuals"]["available"] is False

        # diagnostic-only evidence is never projected as converged / green.
        meta = {"job_id": "diag_unit", "study_id": "diag", "study_title": "diag",
                "route": "B", "mesh": {}, "heartbeat_interval_s": 10.0,
                "stale_after_s": 60.0}
        ev = {"v": 1, "seq": 1, "ts": "2026-12-20T21:00:00+08:00", "type": "job_finished",
              "job_id": "diag_unit", "status": "completed",
              "outcome": {"grade": "diagnostic_only", "convergence_claimed": False,
                          "verification_level": "ROUTE_2D_TRIAL_DIAGNOSTIC_ONLY"},
              "iterations_completed": 20, "elapsed_s": 1.0}
        diag = JP.project_job_detail(meta, {"events": [ev]}, now="2026-12-20T21:00:10+08:00")
        assert diag["status"] == "completed"
        assert diag["display_state"] == "completed_with_warnings"
        assert diag["outcome"]["grade"] == "diagnostic_only"
        assert diag["outcome"]["convergence_claimed"] is False
        assert diag["display_state"] != "completed"


def test_production_progress_code_is_generic_and_client_polls_jobs():
    src = (ROOT / "cfdautopipe" / "run_progress.py").read_text(encoding="utf-8")
    # No route_2d/cylinder/Re=100 special-case branches in the production adapter.
    assert not re.search(r"route_2d|cylinder|Re=100", src)
    assert "_sync_force_history" in src and "force_history.json" in src
    client = CLIENT.read_text(encoding="utf-8")
    assert "/api/jobs?status=all&limit=50&order=" in client
    assert "'/api/jobs/' + encodeURIComponent(" in client
    assert not re.search(r"route_2d", client)
    assert "const isReconMode" in client and "JobsPanel" in client
    # Generic CD/CL chart exists and is fed only from reported force samples.
    assert "function forceHistorySeries(" in client
    assert "function ForceHistoryChart(" in client
    assert "forceHistorySeries(forces)" in client
    assert "detailForceHistoryTitle" in client


def _js_function(src, name):
    start = src.index("function %s(" % name)
    m = re.search(r"\)\s*\{", src[start:])
    assert m, name
    brace = start + m.end() - 1
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced JS function: " + name)


def _run_node(args, *, timeout=30):
    node = shutil.which("node")
    if not node:
        return None
    proc = subprocess.run([node, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    assert proc.returncode == 0, (proc.returncode, proc.stderr[:1500])
    return proc.stdout


def _run_node_program(program):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "program.js"
        path.write_text(program, encoding="utf-8")
        return _run_node([str(path)])


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all generic run-progress visibility tests passed ({len(fns)})")
