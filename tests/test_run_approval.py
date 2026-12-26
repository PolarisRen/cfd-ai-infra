"""P0-1 regression tests: real Fluent execution requires valid explicit approval.

No solver, Fluent process or network is started.  The service's
``_execute_impl`` and MCP/CLI boundaries are replaced with in-process fakes so
each test can assert that refusal happens *before* any executable side effect.

Run: python tests/test_run_approval.py
"""
from __future__ import annotations

import contextlib
import copy
import io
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

from cfdautopipe import cli  # noqa: E402
from cfdautopipe import demo  # noqa: E402
from cfdautopipe import run_approval as A  # noqa: E402
from cfdautopipe import service  # noqa: E402
import cfdautopipe.service.solve as solve_mod  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _cfg(td, name="case_a", yaml_text=None):
    td = Path(td)
    out = td / f"out_{name}"
    out.mkdir(parents=True, exist_ok=True)
    yaml_path = td / f"{name}.yaml"
    yaml_path.write_text(
        yaml_text if yaml_text is not None else f"name: {name}\n", encoding="utf-8")
    cfg = SimulationConfig.from_dict({"name": name, "output_dir": str(out)})
    cfg._source_yaml_path = str(yaml_path)
    return cfg, yaml_path


def _fake_impl(calls):
    def impl(cfg, **kwargs):
        calls.append(cfg.name)
        return {"success": True, "message": "mock ok", "name": cfg.name,
                "files": [], "snapshot_attempted": True}
    return impl


def test_service_missing_approval_fails_closed_without_side_effects():
    with tempfile.TemporaryDirectory() as td:
        cfg, _yaml = _cfg(td)
        calls = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            res = service.execute(cfg)
        assert res["success"] is False and res["ok"] is False, res
        assert res["status"] == "approval_required"
        assert res["code"] == "approval_required"
        assert res["approval_required"] is True
        assert res["requires_user_confirmation"] is True
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert calls == [] and res["files"] == []
        appr = res["approval"]
        assert appr["status"] == "required" and appr["required"] is True
        assert appr["recorded"] is False and appr["code"] == "approval_required"
        assert list(Path(cfg.output_dir).iterdir()) == [], \
            "unapproved refusal created logs/artifacts/events/snapshots"


def test_service_rejects_tampered_scope_and_budget_mismatch_before_any_work():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _cfg(td, "case_tamper")
        rec = A.create_approval(cfg, approved_by="alice", source="cli")
        bad = copy.deepcopy(rec)
        bad["approved_by"] = "mallory"
        calls = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            res = service.execute(cfg, approval=bad)
        assert res["status"] == "approval_rejected" and res["success"] is False
        assert res["code"] == "record_hash_mismatch"
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert res["approval"]["status"] == "rejected"
        assert calls == [] and list(Path(cfg.output_dir).iterdir()) == []

        # A config/budget change after approval invalidates the scope.
        cfg2, _ = _cfg(td, "case_budget")
        rec2 = A.create_approval(cfg2, approved_by="alice", source="cli")
        cfg2.solve.max_iterations = int(cfg2.solve.max_iterations) + 1
        calls2 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls2)):
            res2 = service.execute(cfg2, approval=rec2)
        assert res2["status"] == "approval_rejected"
        assert res2["code"] in ("config_hash_mismatch", "budget_mismatch")
        assert calls2 == [] and list(Path(cfg2.output_dir).iterdir()) == []

        # YAML bytes edited after approval -> yaml hash mismatch.
        cfg3, yaml3 = _cfg(td, "case_yaml")
        rec3 = A.create_approval(cfg3, approved_by="alice", source="cli")
        yaml3.write_text("name: case_yaml\n# edited\n", encoding="utf-8")
        calls3 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls3)):
            res3 = service.execute(cfg3, approval=rec3)
        assert res3["status"] == "approval_rejected"
        assert res3["code"] == "yaml_hash_mismatch"
        assert calls3 == [] and list(Path(cfg3.output_dir).iterdir()) == []


def test_service_accepts_valid_record_and_approval_file_with_fake_backend():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, _ = _cfg(td, "case_ok")
        rec = A.create_approval(cfg, approved_by="alice", source="cli",
                                approval_ref="R-1")
        calls = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            res = service.execute(cfg, approval=rec)
        assert res["success"] is True and calls == ["case_ok"], (res, calls)
        assert res["approval"]["status"] == "recorded"
        assert res["approval"]["approval_id"] == rec["approval_id"]
        assert Path(res["approval"]["artifact_path"]).is_file()

        cfg2, _ = _cfg(td, "case_file")
        rec2 = A.create_approval(cfg2, approved_by="bob",
                                 source="user_conversation", approval_ref="F-2")
        apath = td / "approval.json"
        A.write_approval_file(rec2, apath)
        loaded = A.resolve_args(cfg2, approval_file=str(apath))
        calls2 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls2)):
            res2 = service.execute(cfg2, approval=loaded)
        assert res2["success"] is True and calls2 == ["case_file"]
        assert res2["approval"]["status"] == "recorded"
        assert res2["approval"]["recorded_via"] == "approval_file"
        assert res2["approval"]["approved_by"] == "bob"

        # Artifact persistence failure also fails closed before the solver.
        cfg3, _ = _cfg(td, "case_artifact_fail")
        rec3 = A.create_approval(cfg3, approved_by="alice", source="cli")
        calls3 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls3)), \
                mock.patch.object(A, "write_approval_artifact",
                                  side_effect=OSError("disk full")):
            res3 = service.execute(cfg3, approval=rec3)
        assert res3["status"] == "approval_record_failed"
        assert res3["code"] == "approval_artifact_write_failed"
        assert res3["heavy_started"] is False and calls3 == []
        assert list(Path(cfg3.output_dir).iterdir()) == []


def test_cli_without_approval_refuses_and_dry_run_stays_read_only():
    with tempfile.TemporaryDirectory() as td:
        cfg, yaml_path = _cfg(td, "case_cli")
        args = SimpleNamespace(
            yaml=str(yaml_path), backend="auto", auto_mesh=False, no_report=True,
            approve=False, approved_by=None, approval_ref=None, approval_file=None)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch.object(service, "execute",
                                  side_effect=AssertionError("must not reach service")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_CONFIG
        assert "approval required" in err.getvalue().lower()
        assert list(Path(cfg.output_dir).iterdir()) == []

        # dry-run/planning never needs approval and launches nothing.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["dry-run", str(demo.example_config())])
        assert rc == cli.EXIT_OK, out.getvalue()[-500:]
        assert "dry-run" in out.getvalue()


def test_mcp_unapproved_fluent_returns_structured_refusal_without_service_call():
    import cfdautopipe.config as config_mod
    import cfdautopipe.mcp_server as mcp

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _cfg(td, "case_mcp")
        saved = {k: os.environ.get(k) for k in
                 ("CFDAUTOPIPE_MCP_DISABLE_HEAVY", "CFDAUTOPIPE_MCP_ROOTS",
                  "CFDAUTOPIPE_MCP_ALLOW_ANY")}
        try:
            os.environ["CFDAUTOPIPE_MCP_ROOTS"] = str(td)
            os.environ.pop("CFDAUTOPIPE_MCP_DISABLE_HEAVY", None)
            os.environ.pop("CFDAUTOPIPE_MCP_ALLOW_ANY", None)
            with mock.patch.object(config_mod, "load_sim", return_value=cfg), \
                    mock.patch.object(service, "execute",
                                      side_effect=AssertionError("must not reach service")):
                res = json.loads(mcp.run_case(str(yaml), 1.0))
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        assert res["ok"] is False and res["success"] is False
        assert res["status"] == "approval_required" and res["code"] == "approval_required"
        assert res["approval_required"] is True
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert res["approval"]["status"] == "required"
        assert res["approval"]["recorded"] is False


def test_run_case_series_binds_one_fresh_approval_per_case_or_refuses():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg1, _ = _cfg(td, "series_1")
        cfg2, _ = _cfg(td, "series_2")
        captured = []

        def fake_execute(case, auto_report=False, approval=None):
            captured.append((case.name, approval))
            return {"success": True, "name": case.name, "message": "mock ok",
                    "files": []}

        with mock.patch.object(solve_mod, "execute", fake_execute):
            reps = solve_mod.run_case_series(
                [cfg1, cfg2], approve=True, approved_by="alice",
                approval_ref="S-1")
        assert [r["success"] for r in reps] == [True, True]
        assert [name for name, _ in captured] == ["series_1", "series_2"]
        ids = set()
        for (name, rec), cfg in zip(captured, (cfg1, cfg2)):
            assert isinstance(rec, dict)
            assert rec["scope"]["case_name"] == name
            assert rec["approved_by"] == "alice" and rec["approval_ref"] == "S-1"
            assert rec["record_sha256"] == A._record_hash(rec)
            A.verify_approval_record(rec, cfg)
            ids.add(rec["approval_id"])
        assert len(ids) == 2, "each case must get a fresh approval id"

        # Default/unapproved path fails closed before any solver work.
        cfg3, _ = _cfg(td, "series_3")
        cfg4, _ = _cfg(td, "series_4")
        calls = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            reps2 = solve_mod.run_case_series([cfg3, cfg4])
        assert calls == []
        assert all(r["status"] == "approval_required" for r in reps2), reps2
        assert list(Path(cfg3.output_dir).iterdir()) == []
        assert list(Path(cfg4.output_dir).iterdir()) == []

        for kwargs in ({"approve": True}, {"approved_by": "alice"}):
            try:
                solve_mod.run_case_series([cfg1], **kwargs)
            except A.ApprovalError:
                pass
            else:
                raise AssertionError(f"invalid series approval args accepted: {kwargs}")


def test_demo_real_path_requires_approval_without_generating_artifacts():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out = td / "demo_out"
        yaml_path = td / "demo.yaml"
        yaml_path.write_text(
            f"name: demo_requires_approval\noutput_dir: {out}\n", encoding="utf-8")
        with mock.patch.object(demo, "example_config", return_value=yaml_path):
            res = demo.run_demo(offline=False)
        assert res["success"] is False and res["status"] == "approval_required"
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert res["approval"]["required"] is True and res["approval"]["recorded"] is False
        assert not out.exists(), "unapproved demo wrote output artifacts"


def test_webui_run_button_confirms_and_forwards_approval_file():
    app_src = (ROOT / "webui" / "app.py").read_text(encoding="utf-8")
    runner_src = (ROOT / "webui" / "runner.py").read_text(encoding="utf-8")
    assert "确认真实求解" in app_src and "确认并开始" in app_src
    assert "create_approval" in app_src and "write_approval_file" in app_src
    assert "webui-confirm-dialog" in app_src
    assert "approval_file=approval_file" in app_src
    assert '"--approval-file"' in runner_src
    assert "def build_command" in runner_src and "approval_file" in runner_src


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all run-approval enforcement tests passed ({len(fns)})")
