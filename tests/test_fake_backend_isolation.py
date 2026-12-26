"""Isolation / provenance safety locks for simulated runs.

# layer: fake-integration

Run: python tests/test_fake_backend_isolation.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import base_config_dict, isolated_env  # noqa: E402
from cfdautopipe import memory, service  # noqa: E402
from cfdautopipe import solver_backend as SB  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_fake_run_uses_isolated_memory_and_job_store_not_real_paths():
    real_db = ROOT / "projects" / "results_db.json"
    before = real_db.read_bytes() if real_db.is_file() else None
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="steady_converge"):
            cfg = SimulationConfig.from_dict(base_config_dict(td, name="iso"))
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            assert rep["success"] is True and rep["simulated"] is True
            memory_db = Path(td) / "dev-memory" / "results_db.json"
            assert memory_db.is_file(), list(Path(td).iterdir())
            rows = memory.list_runs()
            assert len(rows) == 1 and rows[0]["simulated"] is True, rows
            assert rows[0]["backend"] == "fake" and rows[0]["scenario"] == "steady_converge"
            assert memory.list_runs(include_simulated=False) == []
            assert len(memory.list_runs(simulated_only=True)) == 1
            job_store = Path(td) / "dev-job-store"
            meta_files = list(job_store.rglob("job_meta.json"))
            progress_files = list(job_store.rglob("progress.jsonl"))
            assert meta_files and progress_files, list(job_store.rglob("*"))
            progress_text = progress_files[0].read_text(encoding="utf-8")
            assert "job_finished" in progress_text
    after = real_db.read_bytes() if real_db.is_file() else None
    assert before == after, "simulated run must not touch the real projects/results_db.json"


def test_simulated_results_never_count_as_verified_or_completion_marked():
    # Production gate unchanged: _verified still requires success and non-unverified.
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="steady_converge"):
            cfg = SimulationConfig.from_dict(base_config_dict(td, name="gate"))
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            assert rep["success"] is True
            assert rep["simulated"] is True
            snap = json.loads(Path(rep["snapshot_path"]).read_text(encoding="utf-8"))
            assert snap["simulated"] is True
            assert snap["quality"]["status"] != "PASS"
            assert any(c["id"] == "simulated_run" for c in snap["quality"]["caveats"])
            # batch completion marker goes through the existing gate, not relaxed:
            from cfdautopipe.service import solve as S

            marker = S.completion_marker_path(cfg)
            S.clear_completion_marker(cfg)
            # unverified/failed result still never writes a completion marker
            S.write_completion_marker(cfg, {"success": False,
                                            "message": "[unverified] x",
                                            "simulated": True})
            assert not marker.exists()


def test_snapshot_reader_keeps_simulated_flag_and_default_real_absent():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            cfg = SimulationConfig.from_dict({"name": "real_like", "output_dir": td})
            from cfdautopipe.run_snapshot import build_result_snapshot

            real_snap = build_result_snapshot(cfg, result={"success": True, "message": "ok"},
                                              run_id="real")
            assert "simulated" not in real_snap
            assert "backend" not in real_snap["provenance"]
            fake_snap = build_result_snapshot(
                cfg, result={"success": True, "message": "ok", "simulated": True,
                             "scenario": "steady_slow"}, run_id="fake")
            assert fake_snap["simulated"] is True
            assert fake_snap["provenance"]["backend"] == "fake"
            assert fake_snap["provenance"]["scenario"] == "steady_slow"


def test_results_json_payload_has_optional_simulated_provenance():
    from cfdautopipe.results_json import build_results_payload, validate_payload

    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "rj", "output_dir": td})
        conv = {"state": "converged", "severity": "ok", "threshold": 1e-3,
                "residual_max_last": 1e-5, "samples": 25, "window": 10}
        real = build_results_payload(cfg, coefficients={"CL": 0.1, "CD": 0.01, "CM": 0.0},
                                     convergence=conv, grid_id="g", iterations=25,
                                     wall_time_s=1.0)
        validate_payload(real)
        assert "simulated" not in real
        fake = build_results_payload(cfg, coefficients={"CL": 0.1, "CD": 0.01, "CM": 0.0},
                                     convergence=conv, grid_id="g", iterations=25,
                                     wall_time_s=1.0, simulated=True,
                                     scenario="steady_diverge")
        validate_payload(fake)
        assert fake["simulated"] is True
        assert fake["provenance"] == {"backend": "fake", "simulated": True,
                                      "scenario": "steady_diverge"}


def test_fake_selection_requires_explicit_opt_in_not_global_import_stub():
    with isolated_env(tempfile.mkdtemp()):
        assert SB.resolve_backend(None).name == "auto"
        assert SB.is_fake_selected(None) is False
        # the fake namespace is not imported into production modules by default
        src = (ROOT / "cfdautopipe" / "service" / "solve.py").read_text(encoding="utf-8")
        assert "cfdautopipe.testing" not in src
        src_mesh = (ROOT / "cfdautopipe" / "service" / "mesh.py").read_text(encoding="utf-8")
        assert "cfdautopipe.testing" in src_mesh  # selected only inside fake branches
        assert "import ansys" not in src_mesh


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend isolation tests passed ({len(fns)})")
