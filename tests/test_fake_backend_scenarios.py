"""Scenario matrix for the deterministic fake Fluent backend.

# layer: fake-integration

Covers: steady_converge, steady_slow, steady_diverge, step_error, timeout,
missing_zone (fail + skip policy), transient, restart, geometry_only.

Run: python tests/test_fake_backend_scenarios.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import base_config_dict, isolated_env, write_case  # noqa: E402
from cfdautopipe import service  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _run(td, scenario, *, name=None, **env_extra):
    name = name or scenario
    env = {"CFDAUTOPIPE_FAKE_SCENARIO": scenario}
    env.update(env_extra)
    with isolated_env(td, **env):
        cfg = SimulationConfig.from_dict(base_config_dict(td, name=name))
        rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
        return rep, cfg


def _snapshot(rep):
    assert rep.get("snapshot_path"), rep
    return json.loads(Path(rep["snapshot_path"]).read_text(encoding="utf-8"))


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_steady_converge_full_success_with_simulated_markers():
    with tempfile.TemporaryDirectory() as td:
        rep, cfg = _run(td, "steady_converge")
        assert rep.get("success") is True, rep
        assert rep.get("simulated") is True
        assert rep.get("backend") == "fake"
        assert rep.get("scenario") == "steady_converge"
        assert rep.get("status") == "simulated"
        assert rep.get("converged") is True
        assert rep.get("forces_complete") is True
        out = Path(cfg.output_dir)
        assert (out / "steady_converge_forces.txt").is_file()
        assert (out / "steady_converge_residuals.json").is_file()
        meta = json.loads((out / "steady_converge_residuals.meta.json").read_text(encoding="utf-8"))
        assert meta["simulated"] is True and meta["backend"] == "fake"
        events = (out / "steady_converge.events.jsonl").read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in events if line.strip()]
        kinds = [r.get("event") for r in records]
        assert "run_start" in kinds and "run_end" in kinds and "step" in kinds, kinds
        assert any(r.get("event") == "step" and r.get("tool") == "iterate" for r in records)
        snap = _snapshot(rep)
        assert snap["simulated"] is True and snap["backend"] == "fake"
        assert snap["provenance"]["backend"] == "fake"
        assert snap["provenance"]["simulated"] is True
        assert snap["provenance"]["scenario"] == "steady_converge"
        assert snap["quality"]["status"] == "WARN"
        assert any(c.get("id") == "simulated_run" for c in snap["quality"]["caveats"])
        assert snap["solver"]["version"] == "fake-dev"


def test_steady_slow_is_successful_but_not_converged():
    with tempfile.TemporaryDirectory() as td:
        rep, _cfg = _run(td, "steady_slow")
        assert rep.get("success") is True, rep
        assert rep.get("converged") is False, rep
        assert rep.get("simulated") is True
        snap = _snapshot(rep)
        assert snap["simulated"] is True
        # configured threshold 1e-4, plateau end ~2e-3 => arithmetic not converged
        assert snap["convergence"]["state"] == "not_converged", snap["convergence"]


def test_steady_diverge_is_fail_closed_and_marked_simulated():
    with tempfile.TemporaryDirectory() as td:
        rep, cfg = _run(td, "steady_diverge")
        assert rep.get("success") is False, rep
        assert "diverged" in str(rep.get("message")).lower(), rep
        assert rep.get("simulated") is True
        assert not (Path(cfg.output_dir) / "steady_diverge_forces.txt").exists()
        snap = _snapshot(rep)
        assert snap["simulated"] is True
        assert snap["run"]["status"] == "failed"


def test_step_error_stops_before_postprocessing():
    with tempfile.TemporaryDirectory() as td:
        rep, cfg = _run(td, "step_error")
        assert rep.get("success") is False, rep
        assert "injected step failure" in str(rep.get("message")), rep
        assert rep.get("simulated") is True
        out = Path(cfg.output_dir)
        assert not (out / "step_error_forces.txt").exists()
        assert not (out / "step_error_residuals.json").exists()
        snap = _snapshot(rep)
        assert snap["simulated"] is True
        assert snap["run"]["status"] == "failed"


def test_timeout_scenario_hits_stall_guard_and_cleans_up():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="timeout"):
            cfg = SimulationConfig.from_dict(base_config_dict(
                td, name="timeout_case",
                solve={"max_iterations": 5, "stall_timeout_sec": 1}))
            t0 = time.time()
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            elapsed = time.time() - t0
        assert elapsed < 8.0, elapsed
        assert rep.get("success") is False, rep
        assert rep.get("timeout") is True, rep
        assert "timeout" in str(rep.get("message")).lower(), rep
        assert rep.get("simulated") is True
        snap = _snapshot(rep)
        assert snap["simulated"] is True
        assert snap["run"]["status"] == "timeout"


def test_missing_zone_policy_fail_and_skip():
    with tempfile.TemporaryDirectory() as td:
        rep, _cfg = _run(td, "missing_zone", name="missing_fail")
        assert rep.get("success") is False, rep
        assert "not present in the mesh" in str(rep.get("message")), rep
        assert rep.get("simulated") is True

    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="missing_zone"):
            data = base_config_dict(td, name="missing_skip", boundary={
                "missing_boundary_policy": "skip",
                "missing_boundary_names": ["inlet"],
            })
            cfg = SimulationConfig.from_dict(data)
            assert cfg.boundary.missing_boundary_policy == "skip"
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
        assert rep.get("success") is True, rep
        assert rep.get("simulated") is True
        assert any("inlet" in str(w) for w in (rep.get("mesh_warnings") or [])), rep


def test_restart_reads_data_and_continues_physical_clock():
    with tempfile.TemporaryDirectory() as td:
        data_file = write_case(td, "restart_data").with_name("restart_data.dat.h5")
        data_file.write_text("CFDAutoPipe simulated data placeholder\n", encoding="utf-8")
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="restart"):
            cfg = SimulationConfig.from_dict(base_config_dict(
                td, name="restart_case",
                fluid={"time": "transient", "viscosity_model": "laminar"},
                solve={"max_iterations": 2, "transient_time_step": 0.02,
                       "restart_file": str(data_file),
                       "convergence": {"residuals": 1e-4}}))
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            fh_path = Path(cfg.output_dir) / "restart_case_force_history.json"
            fh = json.loads(fh_path.read_text(encoding="utf-8"))
        assert rep.get("success") is True, rep
        assert any(s.get("tool") == "read_data" and s.get("ok")
                   for s in rep.get("steps") or []), rep.get("steps")
        assert fh["steps_completed"] == 2
        assert abs(fh["start_time_s"] - 1.25) < 1e-9, fh
        assert abs(fh["final_time_s"] - 1.29) < 1e-9, fh
        assert fh["history"][0]["time_step"] == 126
        assert fh["history"][1]["time_step"] == 127


def test_transient_scenario_via_service():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="transient"):
            cfg = SimulationConfig.from_dict(base_config_dict(
                td, name="transient_case",
                fluid={"time": "transient", "viscosity_model": "laminar"},
                solve={"max_iterations": 4, "transient_time_step": 0.01}))
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            assert rep.get("success") is True, rep
            assert rep.get("simulated") is True and rep.get("scenario") == "transient"
            fh = json.loads((Path(cfg.output_dir) / "transient_case_force_history.json")
                            .read_text(encoding="utf-8"))
            assert fh["steps_completed"] == 4
            assert abs(fh["final_time_s"] - 0.04) < 1e-9


def test_geometry_only_auto_mesh_then_solve():
    with tempfile.TemporaryDirectory() as td:
        geo = Path(td) / "part.step"
        geo.write_text("solid\n", encoding="utf-8")
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="geometry_only"):
            cfg = SimulationConfig.from_dict({
                "name": "geom_case",
                "output_dir": str(Path(td) / "out"),
                "geometry": {"file": str(geo), "units": "mm"},
                "mesh": {"engine": "auto"},
                "boundary": {"boundaries": {
                    "inlet": {"type": "velocity-inlet", "magnitude": 10.0},
                    "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
                    "wall": {"type": "wall"},
                    "farfield": {"type": "pressure-far-field", "mach": 0.1,
                                 "gauge_pressure": 0.0},
                }},
                "results": {"forces": ["wall"],
                            "reference": {"velocity": 10.0, "density": 1.225,
                                          "area": 1.0, "length": 1.0}},
                "solve": {"max_iterations": 10, "convergence": {"residuals": 1e-4}},
            })
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_mesh=True, auto_report=False)
        assert rep.get("success") is True, rep
        assert rep.get("simulated") is True
        assert cfg.case_file and Path(cfg.case_file).is_file(), cfg.case_file
        out = Path(cfg.output_dir)
        assert (out / "geom_case.msh").is_file()
        assert (out / "geom_case.cas").is_file()
        snap = _snapshot(rep)
        assert snap["simulated"] is True and snap["model"]["case_file"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend scenario tests passed ({len(fns)})")
