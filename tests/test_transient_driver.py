# -*- coding: utf-8 -*-
"""Offline tests for the generic transient per-step driver (no Fluent launch).

Two layers:
  1. ``tools.iterate(..., time_steps=N)`` routes to Fluent's transient
     ``tui.solve.dual_time_iterate(N, n)`` and still parses residuals from the
     transcript; without ``time_steps`` the steady ``tui.solve.iterate(n)`` is
     used unchanged.
  2. ``run_fluent_plan`` drives a transient cfg one time step per call
     (``time_steps=1``, inner iterations read from Fluent's
     ``transient_controls.max_iter_per_time_step``), samples forces every step
     into ``<name>_force_history.json``, reports progress per step, and still
     fails closed if a step diverges/errors.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cfdautopipe.tools as T  # noqa: E402
import cfdautopipe.service.solve as S  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


# --------------------------------------------------------------------------
# 1. tools.iterate routing (dual_time_iterate vs iterate) + residual parsing
# --------------------------------------------------------------------------
class _FakeTranscript:
    def __init__(self, owner):
        self.owner = owner
        self.cb = None
        self.started = 0

    def register_callback(self, cb):
        self.cb = cb
        return "cb-1"

    def unregister_callback(self, cb):
        self.cb = None

    def start(self):
        self.started += 1

    def stop(self):
        pass


class _FakeSolveTUI:
    def __init__(self, owner):
        self.owner = owner

    def iterate(self, n):
        self.owner.calls.append(("iterate", int(n)))
        self.owner._emit_residuals(int(n))

    def dual_time_iterate(self, n_steps, n_iter):
        self.owner.calls.append(("dual_time_iterate", int(n_steps), int(n_iter)))
        for _ in range(int(n_steps)):
            self.owner._emit_residuals(int(n_iter))
            self.owner._emit_flow_lines()


class _FakeToolsSession:
    def __init__(self):
        self.calls = []
        self.flow_lines = []
        self.transcript = _FakeTranscript(self)
        self.tui = SimpleNamespace(solve=_FakeSolveTUI(self))

    def _emit_residuals(self, n):
        lines = ["  iter  continuity  x-velocity  y-velocity     time/iter"]
        for i in range(1, n + 1):
            lines.append(f"  {i:4d}  {1.0 / i:.4e}  {2.0 / i:.4e}  {3.0 / i:.4e}  0:00:01     {n - i}")
        for ln in lines:
            if self.transcript.cb is not None:
                self.transcript.cb(ln)

    def _emit_flow_lines(self):
        for ln in self.flow_lines:
            if self.transcript.cb is not None:
                self.transcript.cb(ln)
        self.flow_lines = []


def test_iterate_time_steps_uses_dual_time_iterate():
    sess = _FakeToolsSession()
    res = T.iterate(sess, 20, time_steps=2)
    assert res["ok"] is True, res
    assert sess.calls == [("dual_time_iterate", 2, 20)]
    data = res["data"]
    assert data["time_steps"] == 2
    assert data["residual_source"] == "transcript"
    # both time steps' residual tables were parsed: 2 * 20 rows per equation
    assert len(data["residuals"]["continuity"]) == 40
    assert data["residuals"]["continuity"][0] == 1.0
    assert data["residuals"]["continuity"][-1] == 1.0 / 20.0


def test_iterate_parses_transient_flow_time_and_step_index():
    sess = _FakeToolsSession()
    sess.flow_lines = ["Flow time = 30.05s, time step = 601"]
    res = T.iterate(sess, 20, time_steps=1)
    assert res["ok"] is True, res
    assert res["data"]["flow_time_s"] == 30.05
    assert res["data"]["time_step"] == 601
    # a transcript without the 'Flow time' line yields None, never a fabricated time
    res2 = T.iterate(_FakeToolsSession(), 5)
    assert res2["data"]["flow_time_s"] is None and res2["data"]["time_step"] is None


def test_iterate_without_time_steps_keeps_steady_call():
    sess = _FakeToolsSession()
    res = T.iterate(sess, 5)
    assert res["ok"] is True, res
    assert sess.calls == [("iterate", 5)]
    assert res["data"]["time_steps"] is None
    assert len(res["data"]["residuals"]["continuity"]) == 5


# --------------------------------------------------------------------------
# 2. run_fluent_plan transient per-step driver
# --------------------------------------------------------------------------
class _FakeRunTranscript:
    def __init__(self):
        self.cb = None

    def register_callback(self, cb):
        self.cb = cb
        return "cb"

    def unregister_callback(self, cb):
        self.cb = None

    def start(self):
        pass

    def stop(self):
        pass


class _FakeRunSession:
    def __init__(self, inner=20):
        self.transcript = _FakeRunTranscript()
        tc = SimpleNamespace(max_iter_per_time_step=inner, time_step_size=0.05)
        self.settings = SimpleNamespace(
            solution=SimpleNamespace(run_calculation=SimpleNamespace(transient_controls=tc)))


FORCE_BASE = {
    "forces_complete": True, "CL": 0.0, "CD": 1.1,
    "net_pressure": [0.30, 0.0, 0.0], "net_viscous": [0.25, 0.0, 0.0],
    "net_total": [0.55, 0.0, 0.0], "flow_direction": [1.0, 0.0],
    "zone_matches": {"cylinder": "cylinder"},
}


def _cfg(out_dir, *, max_iterations=3, fluid_time="transient", restart_file=None):
    data = {
        "name": "transient_probe", "dimension": "2d", "mesh_mode": "manual",
        "case_file": str(Path(out_dir) / "input.cas.h5"),
        "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": fluid_time, "density": 1.0, "viscosity": 0.01,
                  "energy": False, "operating_pressure": 0.0},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet", "magnitude": 1.0, "direction": [1.0, 0.0, 0.0]},
            "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "cylinder": {"type": "wall"}, "top": {"type": "symmetry"},
            "bottom": {"type": "symmetry"}}},
        "solve": {"max_iterations": max_iterations, "transient_time_step": 0.05,
                  "parallel": 2, "initialize": "hybrid", "p_v_coupling": "PISO",
                  "convergence": {"residuals": 1e-5}},
        "results": {"forces": ["cylinder"], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0,
            "lift_axis": "y", "drag_axis": "x"}, "save_format": "h5"},
        "report": {"auto": False, "format": "md"},
        "output_dir": str(out_dir),
    }
    if restart_file is not None:
        data["solve"]["restart_file"] = str(restart_file)
    return SimulationConfig.from_dict(data)


def _run_with_patches(out_dir, *, iterate_ok_upto=10, inner=20,
                      clock_start=None, step_index_base=600):
    sess = _FakeRunSession(inner=inner)
    applied = []          # list of ("pre"/"post", [tool names])
    iter_calls = []       # kwargs of every tools.iterate call made by the driver
    progress_calls = []
    force_calls = {"n": 0}
    residual_meta = []

    def fake_apply_plan(sess_arg, plan, pause_event=None, on_step=None, **kwargs):
        names = [st.get("tool") for st in plan]
        kind = "pre" if any(n in ("read_case", "initialize") for n in names) else "post"
        applied.append((kind, names))
        results = []
        for st in plan:
            tool = st.get("tool")
            if tool == "report_forces":
                data = {"CL": 0.0003, "CD": 1.5, "forces_complete": True}
            elif tool == "write_case":
                data = str(Path(out_dir) / "transient_probe.cas.h5")
                Path(data).write_text("case", encoding="utf-8")
            else:
                data = f"{tool}-ok"
            res = {"ok": True, "data": data}
            results.append({"step": st, **res})
            if on_step is not None:
                on_step(st, res)
        return results

    def fake_iterate(sess_arg, n, stall_timeout=None, time_steps=None):
        iter_calls.append({"n": n, "stall_timeout": stall_timeout, "time_steps": time_steps})
        k = len(iter_calls)
        residuals = {"continuity": [1.0 / (k + j + 1) for j in range(int(n))],
                     "x-velocity": [1e-4 * (j + 1) / (k + 1) for j in range(int(n))],
                     "y-velocity": [1e-5 * (j + 1) / (k + 1) for j in range(int(n))]}
        if k > iterate_ok_upto:
            return {"ok": False, "error": "solve diverged: continuity rebound", "code": "solve_diverged",
                    "status": "error", "data": {"n": int(n), "residuals": residuals,
                                                "residual_source": "transcript", "diverged": True,
                                                "timeout": False, "errored": False, "converged": False}}
        data_i = {"n": int(n), "time_steps": time_steps, "residuals": residuals,
                  "residual_source": "transcript", "converged": False, "diverged": False,
                  "timeout": False, "errored": False}
        if clock_start is not None:
            # what a restarted run's transcript reports: true flow time / step index
            data_i["flow_time_s"] = round(float(clock_start) + k * 0.05, 8)
            data_i["time_step"] = int(step_index_base + k)
        else:
            data_i["flow_time_s"] = None
            data_i["time_step"] = None
        return {"ok": True, "status": "ok", "data": data_i}

    def fake_extract_forces(sess_arg, cfg_arg):
        force_calls["n"] += 1
        k = force_calls["n"]
        out = dict(FORCE_BASE)
        out["CL"] = 0.001 * k
        out["CD"] = (0.55 + 0.01 * k) / 0.5
        out["net_total"] = [0.55 + 0.01 * k, 0.0005 * k, 0.0]
        out["net_pressure"] = [0.30 + 0.01 * k, 0.0005 * k, 0.0]
        out["net_viscous"] = [0.25, 0.0005 * k, 0.0]
        return out

    def fake_write_residual_meta(out_root, name, meta):
        residual_meta.append(dict(meta))

    patches = [
        mock.patch.object(T, "apply_plan", fake_apply_plan),
        mock.patch.object(T, "iterate", fake_iterate),
        mock.patch.object(S, "launch_fluent", lambda *a, **k: sess),
        mock.patch.object(S, "_extract_forces", fake_extract_forces),
        mock.patch.object(S, "_extract_moments", lambda *a, **k: None),
        mock.patch.object(S, "_extract_yplus", lambda *a, **k: None),
        mock.patch.object(S, "_export_contours", lambda *a, **k: []),
        mock.patch.object(S, "_write_residual_meta", fake_write_residual_meta),
        mock.patch("cfdautopipe.viz_utils.export_ensight_and_convert_vtp",
                   lambda *a, **k: {"ok": False, "reason": "unit"}),
        mock.patch("cfdautopipe.run_snapshot.write_run_snapshot",
                   lambda *a, **k: Path(str(a[0].output_dir)) / "unit_snapshot.json"),
        mock.patch("cfdautopipe.procguard.GUARD.close", lambda *a, **k: None),
        mock.patch("cfdautopipe.memory.record_run", lambda *a, **k: None),
    ]
    return sess, applied, iter_calls, progress_calls, patches, residual_meta


def _run(out_dir, **kw):
    restart_file = kw.pop("restart_file", None)
    cfg = _cfg(out_dir, max_iterations=kw.pop("max_iterations", 3),
               fluid_time=kw.pop("fluid_time", "transient"),
               restart_file=restart_file)
    from cfdautopipe import run_approval as RA

    approval = RA.create_approval(
        cfg, approved_by="unit-test", source="user_conversation")
    sess, applied, iter_calls, progress_calls, patches, residual_meta = _run_with_patches(out_dir, **kw)
    env = {k: v for k, v in os.environ.items() if k not in ("CFDAUTOPIPE_JOB_STORE_DIR",)}
    env["CFDAUTOPIPE_DATA_ROOT"] = str(Path(out_dir) / "_data_root_not_repo")
    with mock.patch.dict(os.environ, env, clear=True):
        stack = []
        try:
            for p in patches:
                stack.append(p)
                p.start()
            res = S.run_fluent_plan(
                cfg, approval=approval,
                on_progress=lambda d, t: progress_calls.append((d, t)))
        finally:
            for p in reversed(stack):
                p.stop()
    return res, applied, iter_calls, progress_calls, residual_meta


def test_transient_driver_steps_one_time_step_per_call_and_writes_history():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        res, applied, iter_calls, progress, residual_meta = _run(out, max_iterations=3, inner=20)
        assert res["success"] is True, res
        # one dual-time step per call, inner iterations read from Fluent (20)
        assert len(iter_calls) == 3, iter_calls
        assert all(c["time_steps"] == 1 and c["n"] == 20 for c in iter_calls), iter_calls
        # pre-plan ran up to initialize, post-plan (report_forces, write_case) ran after stepping
        assert applied[0][0] == "pre" and applied[0][1][-1] == "initialize"
        assert applied[1][0] == "post" and "report_forces" in applied[1][1] and "write_case" in applied[1][1]
        # progress driven per physical time step (not inner iterations)
        assert progress == [(1, 3), (2, 3), (3, 3)], progress
        # force history written incrementally, one row per time step
        fh_path = out / "transient_probe_force_history.json"
        assert fh_path.is_file()
        fh = json.loads(fh_path.read_text(encoding="utf-8"))
        assert fh["planned_time_steps"] == 3 and fh["steps_completed"] == 3
        assert fh["time_step_s"] == 0.05 and fh["inner_iterations_per_step"] == 20
        assert fh["final_time_s"] == 0.15
        rows = fh["history"]
        assert [r["step"] for r in rows] == [1, 2, 3]
        assert [round(r["time_s"], 6) for r in rows] == [0.05, 0.10, 0.15]
        assert all(r["iterate_ok"] and r["forces_complete"] for r in rows)
        # CD = Fx / q with q = 0.5*rho*U^2*A = 0.5 ; q_force rows: Fx 0.56,0.57,0.58
        assert [round(r["CD"], 6) for r in rows] == [1.12, 1.14, 1.16]
        assert [round(r["CD_pressure"], 6) for r in rows] == [0.62, 0.64, 0.66]
        assert [round(r["CL"], 6) for r in rows] == [0.001, 0.002, 0.003]
        # residual history: one (last) residual value per time step and equation
        rp = out / "transient_probe_residuals.json"
        assert rp.is_file()
        rs = json.loads(rp.read_text(encoding="utf-8"))
        assert len(rs["continuity"]) == 3 and len(rs["x-velocity"]) == 3
        assert residual_meta and residual_meta[-1]["source"] == "transcript"
        assert residual_meta[-1]["converged"] is False
        assert res["converged"] is False
        assert any(Path(f).name == "transient_probe_force_history.json" for f in res["files"])


def test_transient_driver_stops_on_failed_step_before_postprocessing():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        res, applied, iter_calls, progress, residual_meta = _run(out, max_iterations=5, iterate_ok_upto=2)
        assert res["success"] is False, res
        assert "diverged" in str(res.get("message", "")).lower() or "solve" in str(res.get("message", "")).lower()
        assert len(iter_calls) == 3, iter_calls           # step 3 failed, steps 4-5 never run
        assert progress == [(1, 5), (2, 5)], progress
        assert all(k == "pre" for k, _ in applied)        # no post-processing after a failed step
        fh = json.loads((out / "transient_probe_force_history.json").read_text(encoding="utf-8"))
        assert fh["steps_completed"] == 2 and len(fh["history"]) == 3
        assert fh["history"][-1]["iterate_ok"] is False
        assert fh["history"][-1]["step"] == 3


def test_restarted_transient_uses_solver_flow_time_and_records_restart():
    """A resumed run (flow time restored from data) must label history with the
    solver's own physical time/step index, not restart at step*dt from zero."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        prior = out / "prior_run.dat.h5"
        res, applied, iter_calls, progress, residual_meta = _run(
            out, max_iterations=3, inner=20, clock_start=30.0,
            step_index_base=600, restart_file=str(prior))
        assert res["success"] is True, res
        fh = json.loads((out / "transient_probe_force_history.json").read_text(encoding="utf-8"))
        assert fh["start_time_s"] == 30.0
        assert fh["final_time_s"] == 30.15
        assert fh["time_source"] == "transcript_flow_time"
        assert fh["steps_with_transcript_clock"] == 3
        assert fh["last_solver_time_step"] == 603
        assert fh["restart_file"] == str(prior)
        rows = fh["history"]
        assert [r["time_s"] for r in rows] == [30.05, 30.10, 30.15]
        assert [r["time_step"] for r in rows] == [601, 602, 603]
        assert all(r["time_source"] == "transcript_flow_time" for r in rows)
        # progress still counts the N new time steps (not absolute step 601..603)
        assert progress == [(1, 3), (2, 3), (3, 3)], progress
        # the iterate result handed to run_fluent_plan carries the real physical window
        # (checked via the residual history + on_step hook path: 3 samples persisted)
        rs = json.loads((out / "transient_probe_residuals.json").read_text(encoding="utf-8"))
        assert len(rs["continuity"]) == 3


def test_steady_plan_path_is_untouched_by_transient_driver():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        res, applied, iter_calls, progress, residual_meta = _run(
            out, max_iterations=4, fluid_time="steady")
        assert res["success"] is True, res
        # steady: tools.apply_plan received the whole plan; the driver never calls tools.iterate itself
        assert len(applied) == 1 and applied[0][1][0] == "read_case"
        assert any("iterate" in n for n in applied[0][1]) or "iterate" in applied[0][1]
        assert iter_calls == []
        assert not (out / "transient_probe_force_history.json").exists()


def test_transient_verdict_and_snapshot_labels_follow_fluid_time():
    """Unsteady configs must not be mislabelled as steady in verdict/snapshot."""
    from cfdautopipe import convergence as CV
    from cfdautopipe import run_snapshot as RS

    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        series = {"continuity": [1.0] + [0.5] * 23 + [0.1]}  # 25 samples >= min_samples
        v_tr = CV.assess_steady(series,
                                cfg=_cfg(out, fluid_time="transient"), source="transcript")
        assert v_tr.state == "not_converged", v_tr
        assert v_tr.reasons and v_tr.reasons[0].startswith("transient: residual not converged")
        assert v_tr.evidence.get("mode") == "transient"
        v_st = CV.assess_steady(series,
                                cfg=_cfg(out, fluid_time="steady"), source="transcript")
        assert v_st.reasons and v_st.reasons[0].startswith("steady: residual not converged")
        assert v_st.evidence.get("mode") == "steady"

        def snap(fluid_time):
            cfg = _cfg(out, max_iterations=3, fluid_time=fluid_time)
            return RS.build_result_snapshot(
                cfg, result={"success": True, "message": "ok", "files": []},
                run_id="r", status="success", stage="complete",
                started_at="2026-01-01T00:00:00+08:00",
                finished_at="2026-01-01T00:00:01+08:00", wall_time_s=1.0,
                provenance_source="test")

        s_tr = snap("transient")
        s_st = snap("steady")
        assert s_tr["analysis_type"] == RS.ANALYSIS_TYPE_TRANSIENT != s_st["analysis_type"]
        assert s_st["analysis_type"] == RS.ANALYSIS_TYPE == "steady_static_stability_trim"
        RS.validate_snapshot(s_tr)
        RS.validate_snapshot(s_st)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("  ok", fn.__name__)
    print(f"all transient-driver tests passed ({len(fns)})")
