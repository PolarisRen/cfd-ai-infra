"""Offline tests for the official STAR-CCM+ user route (solver: starccm).

No real STAR-CCM+ process is launched by this test file.  Real short-run
evidence is recorded separately in the run report.  Run:

    .venv\\Scripts\\python.exe tests\\test_starccm_user_path.py
"""
from __future__ import annotations

import copy
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import preflight as PF
from cfdautopipe import run_approval as RA
from cfdautopipe import starccm_sphere as SS
from cfdautopipe import workbench_api as W
from cfdautopipe.config import load_sim
from cfdautopipe.service import common as SC

EXAMPLE = "examples/starccm_sphere_3d.yaml"
PROJECT_ROOT = ROOT / "projects" / "starccm_sphere_3d"
REGISTRY = ROOT / "projects" / "results_db.json"
JOB_ROOT = ROOT / "data" / "job_progress"


def _cfg(tmp: Path | None = None):
    cfg = load_sim(ROOT / EXAMPLE)
    if tmp is not None:
        cfg.output_dir = str(tmp)
    return cfg


def _state():
    runs = PROJECT_ROOT / "runs"
    return {
        "runs": sorted(p.name for p in runs.iterdir()) if runs.is_dir() else [],
        "registry_count": (len(json.loads(REGISTRY.read_text(encoding="utf-8")))
                           if REGISTRY.is_file() else 0),
        "jobs": sorted(p.name for p in JOB_ROOT.glob("run_*")) if JOB_ROOT.is_dir() else [],
    }


@contextlib.contextmanager
def _fake_starccm_env():
    """License-env + launcher stub so offline tests do not require an install."""
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "STAR-CCM+18.04.008-R8"
        (home / "star" / "bin").mkdir(parents=True)
        (home / "star" / "bin" / "starccm+.bat").write_text("dummy", encoding="utf-8")
        with mock.patch.object(SS, "resolve_starccm_home", return_value=home), \
                mock.patch.dict(os.environ, {"CDLMD_LICENSE_FILE": "27000@localhost"},
                                clear=False):
            yield home


def _no_write_check(fn):
    before = _state()
    with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("run_lifecycle must not be called")), \
            mock.patch.object(SS, "_run_bounded", side_effect=AssertionError("solver must not launch")):
        res = fn()
    after = _state()
    assert before == after, (before, after)
    return res


def test_example_config_route_and_roundtrip():
    cfg = _cfg()
    assert cfg.name == "starccm_sphere_sst"
    assert cfg.solver == "starccm"
    assert cfg.dimension == "3d" and cfg.fluid.time == "steady"
    assert cfg.fluid.viscosity_model == "k-omega-sst"
    assert cfg.solve.max_iterations == 1000
    assert cfg.geometry.parametric.get("starccm_template") == "sphere_external"
    plain = SC.to_config_dict(cfg)
    assert plain["solver"] == "starccm"
    assert plain["geometry"]["parametric"]["starccm_template"] == "sphere_external"
    assert SC.to_config_dict(load_sim(ROOT / EXAMPLE))["solver"] == "starccm"
    # backend alias -> canonical solver
    from cfdautopipe.config import normalize_config, SimulationConfig
    assert normalize_config({"name": "x", "backend": "starccm"})["solver"] == "starccm"
    alt = SimulationConfig.from_dict({"name": "x", "backend": "STAR-CCM+"})
    assert alt.solver == "starccm"
    # invalid solver value is rejected by validation
    bad = SimulationConfig.from_dict({"name": "x", "solver": "unknown-solver"})
    from cfdautopipe.validation import validate_config
    errs = [i.message for i in validate_config(bad).errors]
    assert any("非法求解器类型" in m for m in errs), errs


def test_plan_and_real_environment_preflight_are_read_only():
    cfg = _cfg()
    before = _state()
    with _fake_starccm_env(), \
            mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("must not create run")), \
            mock.patch.object(SS, "_run_bounded", side_effect=AssertionError("must not launch")):
        plan = SS.plan(cfg)
        pf = PF.run_ready(cfg)
        wpf = W.preflight(EXAMPLE)
    assert _state() == before
    assert plan["solver"] == "starccm" and plan["template"] == "sphere_external"
    assert plan["executes_solver"] is False and plan["approval_required"] is True
    assert plan["parameters"]["max_iterations"] == 1000
    assert plan["parameters"]["realtime"] is True
    assert plan["mesh"]["expected_cells"] == 6964
    assert any("粗网格" in w or "验证级" in w for w in plan["limits"])
    assert pf["ok"] is True, pf
    assert pf["executes_solver"] is False
    assert pf["checks"]["executable"]["found"] is True
    assert pf["checks"]["licence"]["runtime_checkout_required"] is True
    assert pf["checks"]["assets"]["ok"] is True
    assert wpf["ok"] is True, wpf
    assert wpf["path"] == EXAMPLE
    with _fake_starccm_env():
        ex = W.examples()
    row = next(x for x in ex["examples"] if x["path"] == EXAMPLE)
    assert row["preflight_ok"] is True, row


def test_preflight_fails_closed_on_missing_executable_or_licence():
    cfg = _cfg()
    with mock.patch.object(SS, "resolve_starccm_home", return_value=None):
        pf = SS.preflight(cfg)
        rp = PF.run_ready(cfg)
        res = _no_write_check(lambda: SS.run_case(cfg, approval=None))
    assert pf["ok"] is False and any("starccm+.bat" in e or "未找到" in e for e in pf["errors"])
    assert rp["ok"] is False and rp["executes_solver"] is False
    assert res["status"] == "preflight_failed" and res["heavy_started"] is False

    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "STAR-CCM+18.04.008-R8"
        (home / "star" / "bin").mkdir(parents=True)
        (home / "star" / "bin" / "starccm+.bat").write_text("dummy", encoding="utf-8")
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("CDLMD_LICENSE_FILE", "LM_LICENSE_FILE",
                                  "SIEMENS_PLM_LICENSE_FILE", "SPLMD_LICENSE_FILE")}
        with mock.patch.object(SS, "resolve_starccm_home", return_value=home), \
                mock.patch.dict(os.environ, clean_env, clear=True):
            pf2 = SS.preflight(cfg)
        assert pf2["ok"] is False
        assert any("许可" in e for e in pf2["errors"]), pf2["errors"]
        assert pf2["checks"]["licence"]["environment_configured"] is False


def test_bad_template_or_budget_is_rejected_before_approval():
    cfg = _cfg()
    cfg.geometry.parametric = dict(cfg.geometry.parametric, starccm_template="other")
    pf = SS.preflight(cfg)
    assert pf["ok"] is False and any("模板" in e for e in pf["errors"])
    cfg2 = _cfg()
    cfg2.solve.convergence = dict(cfg2.solve.convergence, residual_target=2.0)
    with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("no run")):
        res = SS.run_case(cfg2, approval=None)
    assert res["status"] == "preflight_failed" and any("residual_target" in e or "范围" in e for e in res["errors"])
    # physical mismatch (hardcoded built-in template) is rejected honestly
    cfg3 = _cfg()
    cfg3.fluid.density = 1.225
    pf3 = SS.preflight(cfg3)
    assert pf3["ok"] is False and any("density" in e for e in pf3["errors"])



def test_unimplemented_multiphase_gravity_radiation_rejected_before_run():
    cases = [
        ("multiphase", "vof", "多相"),
        ("gravity_enabled", True, "重力"),
        ("radiation", True, "辐射"),
        ("radiation_model", "p1", "辐射"),
        ("acoustics_fwh", True, "声学"),
    ]
    for field, value, needle in cases:
        cfg = _cfg()
        setattr(cfg.fluid, field, value)
        with _fake_starccm_env():
            pf = SS.preflight(cfg)
            assert pf["ok"] is False and any(needle in e for e in pf["errors"]), (field, pf["errors"])
            with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("no run")):
                res = _no_write_check(lambda: SS.run_case(cfg, approval=None))
        assert res["status"] == "preflight_failed" and res["heavy_started"] is False, (field, res)
        assert any(needle in e for e in res["errors"]), (field, res["errors"])

def test_unapproved_direct_service_and_mcp_do_not_launch_or_register():
    with _fake_starccm_env():
        cfg = _cfg()
        res = _no_write_check(lambda: SS.run_case(cfg, approval=None))
        assert res["status"] == "approval_required"
        assert res["success"] is False and res["ok"] is False
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert res["approval"]["status"] == "required"
        assert res["plan"]["template"] == "sphere_external"
        assert res["preflight"]["ok"] is True
        sres = _no_write_check(lambda: __import__("cfdautopipe.service", fromlist=["execute"]).execute(cfg))
        assert sres["status"] == "approval_required" and sres["solver"] == "starccm"
        mres = _no_write_check(lambda: json.loads(
            __import__("cfdautopipe.mcp_server", fromlist=["run_case"]).run_case(
                EXAMPLE, 0.2, max_iterations=50, timeout_s=60)))
        assert mres["ok"] is False and mres["status"] == "approval_required"
        assert mres["approval_required"] is True and mres["heavy_started"] is False
        assert mres["run_registered"] is False
        assert mres["template"] == "sphere_external"
        assert mres["plan"]["parameters"]["max_iterations"] == 50
        assert mres["preflight"]["ok"] is True
        assert "approve=True" in mres["message"]


def test_approval_hash_scope_and_budget_binding_reject_tamper():
    with tempfile.TemporaryDirectory() as td, _fake_starccm_env():
            cfg = _cfg(Path(td))
            before = _state()
            approval = RA.create_approval(
                cfg, approved_by="tester-user-confirmed", source="mcp",
                approval_ref="unit-test-confirmed", timeout_s=60.0)
            tampered = copy.deepcopy(approval)
            tampered["approved_by"] = "someone-else"
            with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("no run")):
                r1 = SS.run_case(cfg, approval=tampered)
                r2 = SS.run_case(cfg, approval=RA.create_approval(
                    cfg, approved_by="tester-user-confirmed", source="mcp", timeout_s=60.0))
            assert r1["status"] == "approval_rejected"
            assert r1["approval"]["status"] == "rejected"
            assert r1["heavy_started"] is False
            # Same approval replayed against changed iteration budget -> rejected.
            cfg2 = _cfg(Path(td))
            cfg2.solve.max_iterations = 100
            with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("no run")):
                r3 = SS.run_case(cfg2, approval=approval)
            assert r3["status"] == "approval_rejected"
            assert r3["approval"]["code"] in ("config_hash_mismatch", "budget_mismatch")
            # Approval with output_dir mismatch -> rejected.
            cfg3 = _cfg(Path(td) / "other_out")
            with mock.patch.object(SS, "run_lifecycle", side_effect=AssertionError("no run")):
                r4 = SS.run_case(cfg3, approval=approval)
            assert r4["status"] == "approval_rejected"
            assert _state() == before
            # Valid approval passed through service dispatch (mocked backend, no solver).
            with mock.patch.object(SS, "run_case", return_value={
                    "ok": True, "success": True, "solver": "starccm",
                    "status": "completed", "name": cfg.name}) as fake:
                from cfdautopipe import service
                res = service.execute(cfg, approval=approval)
            assert res["ok"] is True and res["solver"] == "starccm"
            fake.assert_called_once()
            kwargs = fake.call_args.kwargs
            assert kwargs["approval"]["approval_id"] == approval["approval_id"]
            assert kwargs["approval_artifact"] and Path(kwargs["approval_artifact"]).is_file()
            assert _state() == before


def test_mcp_run_case_preserves_structured_starccm_result_fields():
    with tempfile.TemporaryDirectory() as td:
        fake_rep = {
            "ok": True, "success": True, "solver": "starccm",
            "solver_label": "Simcenter STAR-CCM+ 2306 (18.04.008-R8)",
            "template": "sphere_external", "status": "completed",
            "name": "starccm_sphere_sst", "message": "fake structured route test",
            "CL": 0.01, "CD": 0.5, "Fx": 0.002, "Fy": 1e-5, "Fz": -1e-6,
            "Cz": -0.01, "converged": False, "iterations": 50,
            "forces_complete": True, "mesh_warnings": ["coarse"],
            "files": [str(Path(td) / "x.sim")],
            "approval": {"status": "recorded", "required": True, "recorded": True},
            "job_id": "run_test_only", "run_id": "abc123", "run_dir": str(Path(td) / "run"),
            "stop_reason": "max_iterations", "readback_ok": True,
            "validation_level": "engineering_path_smoke_unvalidated",
            "approval_required": True, "heavy_started": True,
            "ui_live_url": "http://127.0.0.1:8765/api/jobs/run_test_only",
        }
        from cfdautopipe import mcp_server as M
        with mock.patch("cfdautopipe.service.execute", return_value=fake_rep):
            res = json.loads(M.run_case(EXAMPLE, 0.2, max_iterations=50,
                                        timeout_s=60.0, approve=True,
                                        approved_by="tester-user-confirmed",
                                        approval_ref="mcp-output-shape-test"))
        assert res["ok"] is True and res["solver"] == "starccm"
        assert res["job_id"] == "run_test_only" and res["run_id"] == "abc123"
        assert res["status"] == "completed" and res["template"] == "sphere_external"
        assert res["Fx"] == 0.002 and res["Fy"] == 1e-5 and res["Fz"] == -1e-6
        assert res["stop_reason"] == "max_iterations"
        assert res["readback_ok"] is True and res["validation_level"] == "engineering_path_smoke_unvalidated"
        assert res["approval"]["status"] == "recorded"


def test_cli_dry_run_starccm_does_not_launch():
    before = _state()
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "STAR-CCM+18.04.008-R8"
        (home / "star" / "bin").mkdir(parents=True)
        (home / "star" / "bin" / "starccm+.bat").write_text("dummy", encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["CFDAUTOPIPE_STARCCM_HOME"] = str(home)
        env["CDLMD_LICENSE_FILE"] = "27000@localhost"
        proc = subprocess.run(
            [sys.executable, "-m", "cfdautopipe.cli", "dry-run", EXAMPLE],
            cwd=str(ROOT), env=env, capture_output=True, timeout=60)
    out = proc.stdout.decode("utf-8", "replace")
    assert proc.returncode == 0, (proc.returncode, out[-1000:], proc.stderr[-1000:])
    assert "STAR-CCM+" in out and "NO solver launched" in out
    assert "approval" in out and "sphere_external" in out
    assert _state() == before




def test_unapproved_legacy_sphere_never_triggers_auto_field_slices():
    """The terminal STAR auto-export hook must never bypass the approval gate."""
    from cfdautopipe import starccm_field_slices as SFS

    cfg = _cfg()
    with _fake_starccm_env(), mock.patch.object(
            SFS, "auto_backfill_after_run",
            side_effect=AssertionError("must not export without approval")), \
            mock.patch.object(SS, "run_lifecycle",
                              side_effect=AssertionError("must not register without approval")):
        res = SS.run_case(cfg, approval=None)
    assert res["status"] == "approval_required"
    assert res["heavy_started"] is False and res["run_registered"] is False


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print("ok", fn.__name__)
    print(f"all {len(tests)} STAR-CCM+ user-path tests passed")
