"""Fake PyFluent session surface contract: plan steps, residuals, results, TUI.

# layer: fake-integration

Run: python tests/test_fake_backend_session_contract.py
"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import base_config_dict, isolated_env, write_case  # noqa: E402
from cfdautopipe import boundary, planner, tools  # noqa: E402
from cfdautopipe import service, solver_backend as SB  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.service import solve as S  # noqa: E402
from cfdautopipe.testing.fake_fluent import (  # noqa: E402
    load_scenario, launch_fake_session)


def _cfg(td, name="case", **overrides):
    return SimulationConfig.from_dict(base_config_dict(td, name=name, **overrides))


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_apply_plan_executes_every_configured_step():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            out = Path(td) / "out"
            cfg = _cfg(td, "plan", fluid={"viscosity_model": "k-omega-sst",
                                          "energy": True},
                       solve={"max_iterations": 12, "autosave_every": 5,
                              "p_v_coupling": "SIMPLE",
                              "monitors": ["cl-monitor"],
                              "pyfluent_overrides": {"models.viscous.model": "k-omega"}},
                       boundary={"boundaries": {
                           "farfield": {"type": "pressure-far-field",
                                        "mach": 0.2, "gauge_pressure": 0.0,
                                        "flow_direction": [1.0, 0.0, 0.0]},
                           "inlet": {"type": "velocity-inlet", "magnitude": 10.0,
                                     "direction": [1.0, 0.0, 0.0],
                                     "turbulent_intensity": 0.05},
                           "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
                           "wall": {"type": "wall"},
                           "sym": {"type": "symmetry"},
                       }},
                       results={"forces": ["wall"],
                                "reference": {"velocity": 10.0, "density": 1.225,
                                              "area": 1.0, "length": 1.0},
                                "pressure_plane": {"enabled": True, "plane": "xy",
                                                   "position": 0.0}})
            cfg.output_dir = str(out)
            plan = planner.default_plan(cfg)
            sess = launch_fake_session(cfg, scenario="steady_converge")
            try:
                results = tools.apply_plan(sess, plan, cfg=cfg)
                assert all(r.get("ok") for r in results), [
                    (r["step"].get("tool"), r.get("error")) for r in results]
                tools_by_name = {r["step"]["tool"]: r for r in results}
                assert tools_by_name["read_case"]["ok"]
                assert tools_by_name["set_material"]["ok"]
                assert tools_by_name["set_solver_type"]["data"]["type"] == "pressure-based"
                assert tools_by_name["set_viscous_model"]["data"]["applied"] is True
                assert tools_by_name["set_boundary"]["ok"]
                assert tools_by_name["set_solver_time"]["data"] == "steady"
                assert tools_by_name["set_energy"]["data"] is True
                assert tools_by_name["set_autosave"]["ok"]
                assert tools_by_name["set_monitors"]["ok"]
                assert tools_by_name["set_pv_coupling"]["ok"]
                assert tools_by_name["apply_pyfluent_api"]["ok"]
                it = tools_by_name["iterate"]
                assert it["ok"] and it["data"]["converged"] is True
                assert len(it["data"]["residuals"]["continuity"]) == 12
                assert tools_by_name["report_forces"]["ok"]
                assert tools_by_name["export_plane_pressure"]["ok"]
                assert tools_by_name["write_case"]["ok"]
                assert sess.setup.models.energy.get_state()["enabled"] is True
                assert sess.setup.general.solver.get_state()["time"] == "steady"
                assert sess.setup.general.solver.get_state()["type"] == "pressure-based"
                case_out = Path(tools_by_name["write_case"]["data"])
                assert case_out.is_file()
                plane_csv = Path(tools_by_name["export_plane_pressure"]["data"])
                assert plane_csv.is_file() and plane_csv.read_text(encoding="utf-8").count("\n") >= 3
                # URF registers work through scheme.eval read-back
                assert tools.set_urf(sess, pressure=0.3, momentum=0.7)["ok"]
                assert str(sess.scheme.eval("(rpgetvar (quote pressure/relax))")) == "0.3"
                # mesh check emits parseable domain extents
                sess.tui.mesh.check()
                assert any("x-coordinate" in ln for ln in sess.transcript.lines)
            finally:
                sess.exit()


def test_force_moment_yplus_extraction_returns_deterministic_fixtures():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = _cfg(td, "extract", results={
                "forces": ["wall"], "moments": ["wall"],
                "reference": {"velocity": 10.0, "density": 1.225,
                              "area": 2.0, "length": 1.0}})
            cfg.results.moments = ["wall"]
            sess = launch_fake_session(cfg, scenario="steady_converge")
            try:
                f = S._extract_forces(sess, cfg)
                assert f["forces_complete"] is True, f
                assert f["net_total"] == [0.0412, 0.352, 0.0], f["net_total"]
                assert abs(f["CL"] - 0.352 / (0.5 * 1.225 * 100.0 * 2.0)) < 1e-9
                assert abs(f["CD"] - 0.0412 / (0.5 * 1.225 * 100.0 * 2.0)) < 1e-9
                m = S._extract_moments(sess, cfg)
                assert m and m["moments_complete"] is True, m
                assert m["net_total_moment"] == [0.0, 0.0, 0.0123], m
                y = S._extract_yplus(sess, cfg)
                assert y and y["complete"] is True, y
                assert y["per_surface"]["wall"] == 18.7 and y["net"] == 18.7, y
                assert "Net Total" in S.format_forces(f)
                assert "Net 总力矩" in S.format_moments(m)
                assert "y+" in S.format_yplus(y)
            finally:
                sess.exit()


def test_case_context_bounds_and_reflection_snapshot():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_SOLVER_BACKEND="fake"):
            case = write_case(td, "ctx")
            ctx = S.list_case_context(str(case), "3d")
            assert ctx.get("error") in (None, ""), ctx
            assert "wall" in ctx["zones"] and "inlet" in ctx["zones"], ctx
            assert ctx["zone_types"].get("wall") == "wall"
            assert "cl-monitor" in ctx["reports"]
            assert ctx["bbox"]["x"] == [-0.5, 1.5]
            bounds = S.read_case_bounds(str(case), "3d")
            assert bounds["success"] is True and bounds["x_extent"] == 2.0, bounds
            assert S.list_case_zones(str(case)) == ctx["zones"]
            assert "cl-monitor" in S.list_case_report_definitions(str(case))

            from webui import fluent_reflect

            sess = SB.launch_session(None, backend="fake", mode="solver", dimension=3)
            try:
                snap = fluent_reflect.snapshot(sess)
                assert isinstance(snap, dict) and snap
                node = snap.get("models.viscous.model")
                assert node and node.get("kind") == "enum" and node.get("current") == "laminar", node
                energy = snap.get("models.energy.enabled")
                assert energy and energy.get("current") is False, energy
                assert any(k.startswith("boundary_conditions.wall") for k in snap)
                density = snap.get("materials.fluid.air.density")
                assert density and density.get("current") == 1.225, density
            finally:
                sess.exit()


def test_iterate_residual_parsing_converged_and_slow_scenarios():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = _cfg(td, "it", solve={"max_iterations": 20})
            fast = launch_fake_session(cfg, scenario="steady_converge")
            try:
                rep = tools.iterate(fast, 20, stall_timeout=None)
                assert rep["ok"] is True, rep
                data = rep["data"]
                assert data["residual_source"] == "transcript"
                assert data["converged"] is True and data["diverged"] is False
                assert set(data["residuals"]) == {
                    "continuity", "x-velocity", "y-velocity", "z-velocity"}
                assert all(len(v) == 20 for v in data["residuals"].values())
                assert data["residuals"]["continuity"][-1] < data["residuals"]["continuity"][0]
            finally:
                fast.exit()

            slow = launch_fake_session(cfg, scenario="steady_slow")
            try:
                rep = tools.iterate(slow, 8, stall_timeout=None)
                assert rep["ok"] is True, rep
                assert rep["data"]["converged"] is False
                assert len(rep["data"]["residuals"]["continuity"]) == 8
                assert rep["data"]["residuals"]["continuity"][-1] > 2e-3
            finally:
                slow.exit()


def test_contour_export_is_a_valid_non_empty_png():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = _cfg(td, "png")
            out_png = Path(td) / "contour.png"
            sess = launch_fake_session(cfg, scenario="steady_converge")
            try:
                rep = tools.export_contour(sess, str(out_png), "pressure", ["wall"])
                assert rep["ok"] is True, rep
                raw = out_png.read_bytes()
                assert len(raw) >= tools.PNG_MIN_BYTES
                assert raw.startswith(b"\x89PNG\r\n\x1a\n")
                assert tools._csv_ok(str(_write_plane_csv(sess, td))) == (True, "")
            finally:
                sess.exit()


def _write_plane_csv(sess, td):
    out_csv = Path(td) / "plane.csv"
    rep = tools.export_plane_pressure(sess, str(out_csv), "xy", 0.0)
    assert rep["ok"] is True, rep
    return out_csv


def test_transient_plan_run_writes_force_history_and_simulated_snapshot():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="transient"):
            cfg = _cfg(td, "trans",
                       fluid={"time": "transient", "viscosity_model": "laminar"},
                       solve={"max_iterations": 3, "transient_time_step": 0.01,
                              "convergence": {"residuals": 1e-3}})
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            assert rep.get("success") is True, rep
            assert rep.get("simulated") is True and rep.get("scenario") == "transient"
            fh_path = Path(cfg.output_dir) / "trans_force_history.json"
            assert fh_path.is_file(), list(Path(cfg.output_dir).iterdir())
            fh = json.loads(fh_path.read_text(encoding="utf-8"))
            assert fh["steps_completed"] == 3
            assert fh["planned_time_steps"] == 3
            assert abs(fh["final_time_s"] - 0.03) < 1e-9, fh["final_time_s"]
            assert len(fh["history"]) == 3
            assert all(row.get("time_step") == i + 1 for i, row in enumerate(fh["history"]))
            assert all(row.get("iterate_ok") for row in fh["history"])
            assert all(row.get("forces_complete") for row in fh["history"])
            snapshot = json.loads(Path(rep["snapshot_path"]).read_text(encoding="utf-8"))
            assert snapshot["simulated"] is True
            assert snapshot["provenance"]["backend"] == "fake"
            assert snapshot["provenance"]["scenario"] == "transient"


def test_fake_session_exit_interrupts_long_iteration():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = _cfg(td, "cancel", solve={"max_iterations": 50})
            sess = launch_fake_session(cfg, scenario="cancelled")
            done = threading.Event()

            def _work():
                try:
                    sess.tui.solve.iterate(50)
                finally:
                    done.set()

            th = threading.Thread(target=_work, daemon=True)
            t0 = time.time()
            th.start()
            time.sleep(0.15)
            sess.exit()
            assert done.wait(2.0), "exit() did not interrupt fake iteration"
            assert time.time() - t0 < 3.0
            # idempotent close must not touch the test process (no fake PID)
            from cfdautopipe import procguard

            procguard.GUARD.close(sess)
            assert sess.closed is True


def test_apply_pyfluent_api_rejects_unknown_path_and_bad_enum():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = _cfg(td, "api")
            sess = launch_fake_session(cfg, scenario="steady_converge")
            try:
                bad_path = tools.apply_pyfluent_api(
                    sess, {"models.viscous.does_not_exist": 1})
                assert bad_path["ok"] is False and bad_path["status"] == "bad_override", bad_path
                bad_value = tools.apply_pyfluent_api(
                    sess, {"models.viscous.model": "not-a-model"})
                assert bad_value["ok"] is False and "allowed_values" in bad_value["error"], bad_value
                ok = tools.apply_pyfluent_api(sess, {"models.viscous.model": "k-omega"})
                assert ok["ok"] is True, ok
                assert sess.setup.models.viscous.get_state()["model"] == "k-omega"
            finally:
                sess.exit()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend session-contract tests passed ({len(fns)})")
