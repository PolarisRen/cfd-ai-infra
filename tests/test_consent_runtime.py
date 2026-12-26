"""Offline tests for per-run consent records and historical runtime estimates.

Covers: never inventing approval (unrecorded status), hash/scope binding of
approval records and files, tamper/scope-mismatch rejection, legacy CLI/MCP
compatibility, service-level verification/artifact/progress wiring, and the
offline estimator (statistics from fixtures, insufficient_data with no ETA,
abnormal/diagnostic/synthetic exclusion, ledgers inspected-not-used, CLI/API).

No solver, Fluent, MPI, browser or network is started. All writes stay in temp
directories; real history/results_db files are never modified.

Run: python tests/test_consent_runtime.py
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import cli  # noqa: E402
from cfdautopipe import run_approval as A  # noqa: E402
from cfdautopipe import runtime_estimate as RE  # noqa: E402
from cfdautopipe import run_progress as RP  # noqa: E402
from cfdautopipe import service  # noqa: E402
import cfdautopipe.service.solve as solve_mod  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _make_cfg(td, name="case_a", yaml_text=None):
    td = Path(td)
    out = td / f"out_{name}"
    out.mkdir(parents=True, exist_ok=True)
    yaml_path = td / f"{name}.yaml"
    yaml_path.write_text(yaml_text if yaml_text is not None else f"name: {name}\n",
                         encoding="utf-8")
    cfg = SimulationConfig.from_dict({"name": name, "output_dir": str(out)})
    cfg._source_yaml_path = str(yaml_path)
    return cfg, yaml_path


def _fake_impl(log):
    def impl(cfg, **kwargs):
        log.append(cfg.name)
        return {"success": True, "message": "mock ok", "name": cfg.name,
                "files": [], "snapshot_attempted": True}
    return impl


def _write_job(jp_dir, job_id, elapsed, iterations=100, study_id=None,
               dimension="2d", time_model="transient", status="completed",
               grade="unconverged", verification="GENERIC_RUN_RESULT",
               finished_at="2026-12-20T10:00:00+08:00", study_extra=None,
               extra_finished=None):
    d = Path(jp_dir) / job_id
    d.mkdir(parents=True, exist_ok=True)
    study_id = study_id or job_id
    meta = {
        "job_id": job_id, "study_id": study_id,
        "started_at": "2026-12-20T09:00:00+08:00",
        "budget_summary": {"dimension": dimension, "time": time_model,
                           "max_iterations": iterations},
    }
    (d / "job_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    ev = {"type": "job_created", "ts": "2026-12-20T09:00:00+08:00", "job_id": job_id}
    fin = {"type": "job_finished", "job_id": job_id, "study_id": study_id,
           "status": status, "ts": finished_at, "finished_at": finished_at,
           "elapsed_s": elapsed,
           "outcome": {"grade": grade, "verification_level": verification,
                       "convergence_claimed": False}}
    if iterations is not None:
        fin["iterations_completed"] = iterations
    if study_extra:
        fin["outcome"].update(study_extra)
    if extra_finished:
        fin.update(extra_finished)
    lines = [json.dumps(ev), json.dumps(fin)]
    (d / "progress.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def _write_snapshot(runs_dir, rel, case_id, elapsed, iterations=100,
                    dimension="2d", time="transient", model="pressure-based",
                    turbulence="laminar", run_id=None, converged=False,
                    message="", b1_verification=None, wall=True):
    p = Path(runs_dir) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema_version": 2.0,
        "run": {"run_id": run_id or case_id, "status": "success", "stage": "complete",
                "started_at": "2026-12-20T09:00:00+08:00",
                "finished_at": "2026-12-20T10:00:00+08:00",
                "wall_time_s": elapsed, "message": message},
        "case": {"case_id": case_id, "name": case_id},
        "input": {"config": {"name": case_id, "dimension": dimension}},
        "solver": {"code": "fluent", "time": time, "model": model,
                   "turbulence_model": turbulence, "parallel": 4},
        "model": {"case_sha256": "a" * 64, "mesh_sha256": "b" * 64},
        "iterations": iterations, "converged": converged, "wall_time_s": elapsed,
        "quality": {"status": "WARN" if not converged else "PASS"},
    }
    if b1_verification:
        doc["b1_adapter"] = {"verification_level": b1_verification,
                             "status": "OK_B1_SMOKE_PATH_DIAGNOSTIC_ONLY"}
    (p).write_text(json.dumps(doc), encoding="utf-8")
    return p


def _write_arl_stage(runs_dir, rel, elapsed, iterations=600):
    p = Path(runs_dir) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "arl4929_alpha2_runtime.v2", "ok": True,
           "converged": False, "elapsed_s": elapsed,
           "iterations_added": iterations, "iterations_requested": iterations,
           "plan": {"run_id": "arl_unit_run", "solver": {"type": "density-based-implicit",
                                                         "steady": True,
                                                         "turbulence_model": "spalart-allmaras"},
                    "budget": {"processor_count": 4, "iterations_requested": iterations},
                    "mesh": {"cell_count": 12345, "sha256": "c" * 64}}}
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1. no fabricated approval + fail-closed default
# ---------------------------------------------------------------------------
def test_unapproved_run_is_refused_without_side_effects_and_cli_fails_closed():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, _yaml = _make_cfg(td)
        calls = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            res = service.execute(cfg)
        assert res["success"] is False and res["ok"] is False, res
        assert res["status"] == "approval_required" and res["code"] == "approval_required"
        assert res["approval_required"] is True
        assert res["requires_user_confirmation"] is True
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert calls == [], "unapproved execution reached _execute_impl"
        appr = res["approval"]
        assert appr["status"] == "required", appr
        assert appr["required"] is True and appr["recorded"] is False
        assert appr["approved_by"] is None and appr["approved_at"] is None
        assert appr["record_sha256"] is None
        assert "approval" in appr["message"].lower()
        assert list(Path(cfg.output_dir).iterdir()) == [], "refusal wrote run artifacts"

        # CLI without approval flags: refuse before calling service or writing a
        # result summary; dry-run/planning remains the read-only front door.
        cfg2, yaml2 = _make_cfg(td, "case_cli")
        args = SimpleNamespace(yaml=str(yaml2), backend="auto", auto_mesh=False,
                               no_report=True, approve=False, approved_by=None,
                               approval_ref=None, approval_file=None)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg2), \
                mock.patch.object(service, "execute",
                                  side_effect=AssertionError("must not run")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_CONFIG, (rc, err.getvalue())
        assert "approval required" in err.getvalue().lower()
        assert "approval_required" in err.getvalue()
        assert "approve=True" in err.getvalue()
        assert list(Path(cfg2.output_dir).iterdir()) == []

        # The helper still never fabricates consent when asked for a summary.
        summary = A.approval_summary(None)
        assert summary["status"] == "unrecorded" and summary["required"] is False
        assert summary["recorded"] is False and summary["record_sha256"] is None
        assert "does not claim user approval" in summary["message"]


# ---------------------------------------------------------------------------
# 2. approval record creation / hashing / scope binding
# ---------------------------------------------------------------------------
def test_create_approval_binds_yaml_config_and_budget_and_hashes():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _make_cfg(td)
        rec = A.create_approval(cfg, approved_by="  alice  ", source="cli",
                                approval_ref="T-1",
                                approved_at="2026-12-23T01:02:03+08:00")
        assert rec["schema_version"] == A.SCHEMA_VERSION
        assert rec["policy_version"] == A.POLICY_VERSION
        assert rec["approval_id"].startswith("apr_")
        assert rec["approved_by"] == "alice" and rec["approval_ref"] == "T-1"
        assert rec["source"] == "cli"
        scope = rec["scope"]
        assert scope["case_name"] == "case_a"
        assert scope["yaml_sha256"] == hashlib.sha256(yaml.read_bytes()).hexdigest()
        assert len(scope["config_sha256"]) == 64
        assert scope["budget"]["max_iterations"] == cfg.solve.max_iterations
        assert scope["budget"]["stall_timeout_sec"] == cfg.solve.stall_timeout_sec
        assert scope["budget"]["mesh_stage_timeout_sec"] == cfg.mesh.stage_timeout_sec
        assert "timeout_s" not in scope["budget"]
        assert rec["record_sha256"] == A._record_hash(rec)
        assert A.verify_approval_record(rec, cfg) == rec
        summary = A.approval_summary(rec)
        assert summary["status"] == "recorded" and summary["required"] is True
        assert summary["approved_by"] == "alice"
        assert summary["record_sha256"] == rec["record_sha256"]

        # fresh approval ids differ
        rec2 = A.create_approval(cfg, approved_by="alice", source="cli")
        assert rec2["approval_id"] != rec["approval_id"]

        # tampered record hash fails
        bad = copy.deepcopy(rec)
        bad["approved_by"] = "mallory"
        try:
            A.verify_approval_record(bad, cfg)
        except A.ApprovalError as exc:
            assert exc.code == "record_hash_mismatch", exc.code
        else:
            raise AssertionError("tampered record was accepted")

        for kwargs, code in [
            ({"approved_by": ""}, "missing_approved_by"),
            ({"approved_by": "x", "source": "root"}, "invalid_source"),
            ({"approved_by": "x", "approved_at": "2026-12-23T01:02:03"}, "invalid_approved_at"),
            ({"approved_by": "x", "approved_at": "not-a-time"}, "invalid_approved_at"),
        ]:
            try:
                A.create_approval(cfg, **kwargs)
            except A.ApprovalError as exc:
                assert exc.code == code, (exc.code, code)
            else:
                raise AssertionError(f"expected ApprovalError {code} for {kwargs}")


def test_scope_mismatch_is_rejected_for_yaml_config_case_and_budget():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _make_cfg(td)
        rec = A.create_approval(cfg, approved_by="alice", source="cli")
        assert A.verify_approval_record(rec, cfg)["approval_id"] == rec["approval_id"]

        # same name/config but YAML bytes changed after approval
        yaml.write_text("name: case_a\n# edited after approval\n", encoding="utf-8")
        try:
            A.verify_approval_record(rec, cfg)
        except A.ApprovalError as exc:
            assert exc.code == "yaml_hash_mismatch", exc.code
        else:
            raise AssertionError("changed YAML was accepted")
        # restore, then change an effective-config field
        yaml.write_text("name: case_a\n", encoding="utf-8")
        cfg2 = copy.deepcopy(cfg)
        cfg2.solve.max_iterations = int(cfg2.solve.max_iterations) + 1
        try:
            A.verify_approval_record(rec, cfg2)
        except A.ApprovalError as exc:
            assert exc.code == "config_hash_mismatch", exc.code
        else:
            raise AssertionError("changed config was accepted")

        # case name mismatch
        cfg3 = copy.deepcopy(cfg)
        cfg3.name = "other_case"
        try:
            A.verify_approval_record(rec, cfg3)
        except A.ApprovalError as exc:
            assert exc.code == "case_name_mismatch", exc.code
        else:
            raise AssertionError("changed case name was accepted")

        # record hash valid but explicit budget differs from current config
        forged = copy.deepcopy(rec)
        forged["scope"]["budget"]["max_iterations"] = int(cfg.solve.max_iterations) + 7
        forged["record_sha256"] = A._record_hash(forged)
        try:
            A.verify_approval_record(forged, cfg)
        except A.ApprovalError as exc:
            assert exc.code == "budget_mismatch", exc.code
        else:
            raise AssertionError("budget mismatch was accepted")

        # timeout binding: approved without timeout cannot satisfy a timeout call
        rec_no_timeout = A.create_approval(cfg, approved_by="alice", source="mcp")
        try:
            A.verify_approval_record(rec_no_timeout, cfg, timeout_s=1800.0)
        except A.ApprovalError as exc:
            assert exc.code == "budget_mismatch", exc.code
        else:
            raise AssertionError("missing timeout budget was accepted")
        rec_timed = A.create_approval(cfg, approved_by="alice", source="mcp", timeout_s=1800.0)
        assert A.verify_approval_record(rec_timed, cfg, timeout_s=1800.0)
        try:
            A.verify_approval_record(rec_timed, cfg, timeout_s=900.0)
        except A.ApprovalError as exc:
            assert exc.code == "budget_mismatch", exc.code
        else:
            raise AssertionError("changed timeout budget was accepted")


def test_approval_record_rejects_wrong_schema_policy_and_missing_hash():
    with tempfile.TemporaryDirectory() as td:
        cfg, _ = _make_cfg(td)
        rec = A.create_approval(cfg, approved_by="alice", source="cli")
        for key, value, code in [("schema_version", "v9", "schema_version_mismatch"),
                                 ("policy_version", "old", "policy_version_mismatch"),
                                 ("source", "other", "invalid_source")]:
            bad = copy.deepcopy(rec)
            bad[key] = value
            bad["record_sha256"] = A._record_hash(bad)
            try:
                A.verify_approval_record(bad, cfg)
            except A.ApprovalError as exc:
                assert exc.code == code, (key, exc.code)
            else:
                raise AssertionError(f"{key} mismatch accepted")
        no_hash = copy.deepcopy(rec)
        no_hash.pop("record_sha256")
        try:
            A.verify_approval_record(no_hash, cfg)
        except A.ApprovalError as exc:
            assert exc.code == "missing_record_hash", exc.code
        else:
            raise AssertionError("missing record hash accepted")


# ---------------------------------------------------------------------------
# 3. approval files
# ---------------------------------------------------------------------------
def test_approval_file_roundtrip_tamper_and_file_hash():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, _ = _make_cfg(td)
        rec = A.create_approval(cfg, approved_by="bob", source="user_conversation",
                                approval_ref="R-9", timeout_s=120.0,
                                approved_at="2026-12-23T02:00:00+08:00")
        path = td / "approval.json"
        info = A.write_approval_file(rec, path)
        assert path.is_file()
        assert info["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert info["record_sha256"] == rec["record_sha256"]
        try:
            A.write_approval_file(rec, path)
        except A.ApprovalError as exc:
            assert exc.code == "approval_file_exists", exc.code
        else:
            raise AssertionError("approval file overwritten without --force")
        info2 = A.write_approval_file(rec, path, overwrite=True)
        assert info2["file_sha256"] == info["file_sha256"]

        loaded = A.load_approval_file(path, cfg, timeout_s=120.0)
        assert loaded["approval_id"] == rec["approval_id"]
        assert loaded["approved_by"] == "bob" and loaded["source"] == "user_conversation"
        assert loaded["recorded_via"] == "approval_file"
        assert loaded["approval_file"] == str(path.resolve())
        assert loaded["approval_file_sha256"] == info["file_sha256"]
        assert loaded["source_record_sha256"] == rec["record_sha256"]
        assert loaded["record_sha256"] == A._record_hash(loaded)
        assert loaded["record_sha256"] != rec["record_sha256"]
        assert A.verify_approval_record(loaded, cfg, timeout_s=120.0)["approval_id"] == rec["approval_id"]
        assert A.verify_approval_file(path, cfg, timeout_s=120.0)["approval_id"] == rec["approval_id"]
        # the loaded record still binds the same scope
        cfg_bad = copy.deepcopy(cfg)
        cfg_bad.solve.max_iterations = int(cfg_bad.solve.max_iterations) + 1
        try:
            A.load_approval_file(path, cfg_bad, timeout_s=120.0)
        except A.ApprovalError as exc:
            assert exc.code == "config_hash_mismatch", exc.code
        else:
            raise AssertionError("approval file loaded for different config")

        # semantic tamper -> embedded record hash check fails
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["approved_by"] = "eve"
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            A.load_approval_file(path, cfg, timeout_s=120.0)
        except A.ApprovalError as exc:
            assert exc.code == "record_hash_mismatch", exc.code
        else:
            raise AssertionError("tampered approval file accepted")

        # explicit approved:false and malformed/missing files
        p_false = td / "false.json"
        p_false.write_text(json.dumps({"approved": False}), encoding="utf-8")
        try:
            A.load_approval_file(p_false)
        except A.ApprovalError as exc:
            assert exc.code == "approval_file_not_approved", exc.code
        else:
            raise AssertionError("approved:false file accepted")
        p_bad = td / "bad.json"
        p_bad.write_text("{not json", encoding="utf-8")
        try:
            A.load_approval_file(p_bad)
        except A.ApprovalError as exc:
            assert exc.code == "approval_file_invalid", exc.code
        else:
            raise AssertionError("malformed approval file accepted")
        try:
            A.load_approval_file(td / "missing.json")
        except A.ApprovalError as exc:
            assert exc.code == "approval_file_missing", exc.code
        else:
            raise AssertionError("missing approval file accepted")


def test_resolve_args_rules_never_create_partial_approval():
    with tempfile.TemporaryDirectory() as td:
        cfg, _ = _make_cfg(td)
        assert A.resolve_args(cfg) is None
        for kwargs, code in [
            ({"approved_by": "alice"}, "approval_not_declared"),
            ({"approve": True}, "missing_approved_by"),
            ({"approval_ref": "T-1"}, "approval_not_declared"),
            ({"approve": True, "approved_by": "alice", "approval_file": "x.json"},
             "approval_args_conflict"),
        ]:
            try:
                A.resolve_args(cfg, **kwargs)
            except A.ApprovalError as exc:
                assert exc.code == code, (kwargs, exc.code, code)
            else:
                raise AssertionError(f"expected refusal for {kwargs}")
        rec = A.resolve_args(cfg, approve=True, approved_by="alice",
                             approval_ref="R", source="cli")
        assert rec["approved_by"] == "alice" and rec["source"] == "cli"
        assert rec["scope"]["case_name"] == "case_a"


# ---------------------------------------------------------------------------
# 4. service + CLI + MCP wiring
# ---------------------------------------------------------------------------
def test_service_execute_records_verified_approval_and_rejects_bad_ones():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _make_cfg(td)
        calls = []
        rec = A.create_approval(cfg, approved_by="alice", source="cli",
                                approval_ref="CLI-1")
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls)):
            res = service.execute(cfg, approval=rec)
        assert res["success"] is True and calls == ["case_a"], (res, calls)
        appr = res["approval"]
        assert appr["status"] == "recorded" and appr["required"] is True
        assert appr["approved_by"] == "alice" and appr["approval_ref"] == "CLI-1"
        assert appr["approval_id"] == rec["approval_id"]
        assert appr["record_sha256"] == rec["record_sha256"]
        assert appr["artifact_path"] and Path(appr["artifact_path"]).is_file()
        artifact = json.loads(Path(appr["artifact_path"]).read_text(encoding="utf-8"))
        assert artifact["record_sha256"] == rec["record_sha256"]
        assert A.verify_approval_record(artifact, cfg)["approval_id"] == rec["approval_id"]
        assert not hasattr(cfg, "_run_approval")

        # tampered record: rejected before any log/artifact/solver call
        cfg_bad, _ = _make_cfg(td, "case_bad")
        tampered = copy.deepcopy(A.create_approval(cfg_bad, approved_by="alice", source="cli"))
        tampered["approved_by"] = "mallory"
        calls2 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls2)):
            bad_res = service.execute(cfg_bad, approval=tampered)
        assert bad_res["success"] is False and bad_res["status"] == "approval_rejected"
        assert bad_res["approval"]["code"] == "record_hash_mismatch"
        assert calls2 == []
        assert not list(Path(cfg_bad.output_dir).glob("*.approval.json"))
        assert not list(Path(cfg_bad.output_dir).glob("*.log"))

        # record for another case cannot run this case
        cfg_other, _ = _make_cfg(td, "case_other")
        rec_other = A.create_approval(cfg, approved_by="alice", source="cli")
        calls3 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls3)):
            other_res = service.execute(cfg_other, approval=rec_other)
        assert other_res["success"] is False and other_res["status"] == "approval_rejected"
        assert other_res["approval"]["code"] in ("case_name_mismatch", "yaml_hash_mismatch",
                                                 "config_hash_mismatch")
        assert calls3 == []

        # YAML edited after approval creation is rejected at execution time
        rec_live = A.create_approval(cfg, approved_by="alice", source="cli")
        yaml.write_text("name: case_a\n# changed after approval\n", encoding="utf-8")
        calls4 = []
        with mock.patch.object(solve_mod, "_execute_impl", _fake_impl(calls4)):
            live_res = service.execute(cfg, approval=rec_live)
        assert live_res["success"] is False and live_res["status"] == "approval_rejected"
        assert live_res["approval"]["code"] == "yaml_hash_mismatch", live_res["approval"]
        assert calls4 == []


def test_cli_run_approval_flags_and_approve_run_command():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, yaml = _make_cfg(td, "cli_approved")
        captured = {}

        def fake_execute(c, **kwargs):
            captured.update(kwargs)
            return {"success": True, "message": "mock ok", "name": c.name, "files": []}

        base = dict(yaml=str(yaml), backend="auto", auto_mesh=False, no_report=True)

        # invalid combination is refused before any service call
        args = SimpleNamespace(**base, approve=False, approved_by=None,
                               approval_ref=None, approval_file=None)
        # (no flags -> legacy; run with approve without identity -> refused)
        args.approve = True
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch.object(service, "execute", side_effect=AssertionError("must not run")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_CONFIG and "missing_approved_by" in err.getvalue()

        # --approve + --approved-by records a fresh source=cli record
        captured.clear()
        args = SimpleNamespace(**base, approve=True, approved_by="alice",
                               approval_ref="CLI-7", approval_file=None)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch.object(service, "execute", side_effect=fake_execute), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_OK, (rc, err.getvalue())
        rec = captured.get("approval")
        assert isinstance(rec, dict) and rec["source"] == "cli"
        assert rec["approved_by"] == "alice" and rec["approval_ref"] == "CLI-7"
        assert rec["scope"]["yaml_sha256"] == hashlib.sha256(yaml.read_bytes()).hexdigest()
        assert A.verify_approval_record(rec, cfg)["approval_id"] == rec["approval_id"]
        summary = json.loads((Path(cfg.output_dir) / "cli_approved.result.json")
                             .read_text(encoding="utf-8"))
        assert summary["approval"]["status"] == "recorded"
        assert summary["approval"]["approved_by"] == "alice"
        assert "approval: recorded" in out.getvalue()

        # approval file generated by `approve-run` then consumed by `run --approval-file`
        apath = td / "cli_approval.json"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["approve-run", str(yaml), "--approved-by", "carol",
                           "--out", str(apath), "--approval-ref", "A-1"])
        assert rc == cli.EXIT_OK, (rc, err.getvalue())
        assert apath.is_file()
        loaded = A.load_approval_file(apath, cfg)
        assert loaded["approved_by"] == "carol" and loaded["source"] == "cli"
        assert loaded["recorded_via"] == "approval_file"
        # no-clobber on second approve-run
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc2 = cli.main(["approve-run", str(yaml), "--approved-by", "carol",
                            "--out", str(apath)])
        assert rc2 == cli.EXIT_CONFIG
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc3 = cli.main(["approve-run", str(yaml), "--approved-by", "carol",
                            "--out", str(apath), "--force"])
        assert rc3 == cli.EXIT_OK

        captured.clear()
        args = SimpleNamespace(**base, approve=False, approved_by=None,
                               approval_ref=None, approval_file=str(apath))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch.object(service, "execute", side_effect=fake_execute), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_OK, (rc, err.getvalue())
        rec2 = captured.get("approval")
        assert rec2["recorded_via"] == "approval_file"
        assert rec2["approval_file_sha256"] == hashlib.sha256(apath.read_bytes()).hexdigest()
        assert rec2["approved_by"] == "carol"

        # combining --approval-file with --approve is refused
        args = SimpleNamespace(**base, approve=True, approved_by="dave",
                               approval_ref=None, approval_file=str(apath))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_CONFIG and "approval_args_conflict" in err.getvalue()

        # timeout-bound approval for MCP-style verification
        timed = td / "timed.json"
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["approve-run", str(yaml), "--approved-by", "erin",
                           "--out", str(timed), "--timeout-s", "45"])
        assert rc == cli.EXIT_OK
        assert A.load_approval_file(timed, cfg, timeout_s=45.0)["scope"]["budget"]["timeout_s"] == 45.0
        try:
            A.load_approval_file(timed, cfg, timeout_s=90.0)
        except A.ApprovalError as exc:
            assert exc.code == "budget_mismatch", exc.code
        else:
            raise AssertionError("timeout-mismatched approval file accepted")


def test_progress_projection_carries_recorded_approval_only_when_supplied():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg, _ = _make_cfg(td, "prog_approved")
        rec = A.create_approval(cfg, approved_by="dana", source="cli",
                                approval_ref="P-1")
        cfg._run_approval = rec
        store = td / "store_approved"
        prog = RP.GenericRunProgress(cfg, store_dir=store)
        assert prog.writer is not None
        meta = json.loads(next(store.rglob("job_meta.json")).read_text(encoding="utf-8"))
        assert meta["approval"]["required"] is True
        assert meta["approval"]["approved_by"] == "dana"
        assert meta["approval"]["approval_ref"] == rec["approval_id"]
        assert meta["approval"]["approved_at"] == rec["approved_at"]
        prog.finalize({"success": True, "status": "completed", "files": [],
                       "converged": False})

        cfg2, _ = _make_cfg(td, "prog_unapproved")
        store2 = td / "store_unapproved"
        prog2 = RP.GenericRunProgress(cfg2, store_dir=store2)
        meta2 = json.loads(next(store2.rglob("job_meta.json")).read_text(encoding="utf-8"))
        assert meta2["approval"] == {"required": False, "approved_at": None,
                                     "approved_by": None, "approval_ref": None}
        prog2.finalize({"success": True, "status": "completed", "files": [],
                        "converged": False})


def test_mcp_run_case_approval_params_and_env_gate():
    import cfdautopipe.config as config_mod
    import cfdautopipe.mcp_server as m

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        yaml = td / "mcp.yaml"
        yaml.write_text("name: mcp_case\n", encoding="utf-8")
        out_dir = td / "mcp_out"

        def make_cfg():
            c = SimulationConfig.from_dict({"name": "mcp_case",
                                            "output_dir": str(out_dir)})
            c._source_yaml_path = str(yaml)
            return c

        saved = {k: os.environ.get(k) for k in
                 ("CFDAUTOPIPE_MCP_DISABLE_HEAVY", "CFDAUTOPIPE_MCP_ROOTS",
                  "CFDAUTOPIPE_MCP_ALLOW_ANY")}
        os.environ["CFDAUTOPIPE_MCP_ROOTS"] = str(td)
        os.environ.pop("CFDAUTOPIPE_MCP_ALLOW_ANY", None)
        calls = []

        def fake_service(c, **kwargs):
            calls.append(kwargs)
            return {"success": True, "message": "mock ok", "name": c.name, "files": [],
                    "CL": 0.1, "CD": 0.2, "converged": False, "iterations": 1,
                    "forces_complete": True, "mesh_warnings": [],
                    "approval": A.approval_summary(kwargs.get("approval"))}

        try:
            # 1) read-only env gate wins even when approve=True is supplied
            os.environ["CFDAUTOPIPE_MCP_DISABLE_HEAVY"] = "1"
            with mock.patch.object(config_mod, "load_sim", side_effect=lambda p: make_cfg()), \
                    mock.patch.object(service, "execute", side_effect=fake_service):
                res = json.loads(m.run_case(str(yaml), 1.0, approve=True,
                                            approved_by="alice", output_dir=str(out_dir)))
            assert res["status"] == "needs_user_approval" and res["refused"] is True
            assert calls == []
            os.environ.pop("CFDAUTOPIPE_MCP_DISABLE_HEAVY", None)

            # 2) approve without identity is refused without calling the solver
            with mock.patch.object(config_mod, "load_sim", side_effect=lambda p: make_cfg()), \
                    mock.patch.object(service, "execute", side_effect=fake_service):
                res = json.loads(m.run_case(str(yaml), 1.0, approve=True,
                                            output_dir=str(out_dir)))
            assert res["ok"] is False and res["status"] == "approval_rejected"
            assert res["code"] == "missing_approved_by" and calls == []

            # 3) approve + approved_by records source=mcp and binds MCP overrides/timeout
            with mock.patch.object(config_mod, "load_sim", side_effect=lambda p: make_cfg()), \
                    mock.patch.object(service, "execute", side_effect=fake_service):
                res = json.loads(m.run_case(str(yaml), 1.0, max_iterations=321,
                                            approve=True, approved_by="alice",
                                            approval_ref="MCP-1",
                                            output_dir=str(out_dir), timeout_s=120.0))
            assert res["ok"] is True, res
            assert calls and isinstance(calls[-1].get("approval"), dict)
            rec = calls[-1]["approval"]
            assert rec["source"] == "mcp" and rec["approved_by"] == "alice"
            assert rec["approval_ref"] == "MCP-1"
            assert rec["scope"]["case_name"] == "mcp_case"
            assert rec["scope"]["budget"]["max_iterations"] == 321
            assert rec["scope"]["budget"]["timeout_s"] == 120.0
            assert rec["scope"]["output_dir"] == str(out_dir)
            assert res["approval"]["status"] == "recorded"
            assert res["approval"]["approved_by"] == "alice"

            # 4) approval file bound to the same effective MCP overrides is accepted
            signing_cfg = make_cfg()
            signing_cfg.geometry.reference_length = 1.0
            signing_cfg.geometry.domain_type = "with_farfield"
            signing_cfg.solve.max_iterations = 321
            signing_cfg.output_dir = str(out_dir)
            rec_file = A.create_approval(signing_cfg, approved_by="bob",
                                         source="user_conversation", timeout_s=120.0)
            apath = td / "mcp_approval.json"
            A.write_approval_file(rec_file, apath)
            calls.clear()
            with mock.patch.object(config_mod, "load_sim", side_effect=lambda p: make_cfg()), \
                    mock.patch.object(service, "execute", side_effect=fake_service):
                res = json.loads(m.run_case(str(yaml), 1.0, max_iterations=321,
                                            approval_file=str(apath),
                                            output_dir=str(out_dir), timeout_s=120.0))
            assert res["ok"] is True, res
            used = calls[-1]["approval"]
            assert used["recorded_via"] == "approval_file"
            assert used["approved_by"] == "bob"
            assert used["approval_file_sha256"] == hashlib.sha256(apath.read_bytes()).hexdigest()
            assert res["approval"]["status"] == "recorded"

            # 5) approval file outside MCP roots is refused by the path guard
            outside = Path(tempfile.gettempdir()).parent / "cfa_not_allowed_approval.json"
            with mock.patch.object(config_mod, "load_sim", side_effect=lambda p: make_cfg()), \
                    mock.patch.object(service, "execute", side_effect=fake_service):
                res = json.loads(m.run_case(str(yaml), 1.0,
                                            approval_file=str(outside),
                                            output_dir=str(out_dir)))
            assert res["status"] == "approval_rejected"
            assert res["code"] == "approval_file_outside_roots"
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


# ---------------------------------------------------------------------------
# 5. runtime estimator
# ---------------------------------------------------------------------------
def test_runtime_estimator_empty_and_invalid_queries_never_invent_eta():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "data" / "job_progress").mkdir(parents=True)
        (root / "data" / "runs").mkdir(parents=True)
        res = RE.estimate_runtime({"dimension": "2d"}, roots=[root / "data"], repo_root=root)
        assert res["status"] == "insufficient_data" and res["ok"] is False
        assert res["estimate"] is None and res["samples_matched"] == 0
        assert res["insufficient_reason"]["code"] == "no_timing_samples_found"
        assert res["calibrated"] is False and res["is_eta_commitment"] is False

        for bad in ({"iterations": 0}, {"iterations": -3}, {"iterations": "ten"},
                    {"dimension": "4d"}, {"time_model": "pulsed"},
                    {"scope": "everything"}, {"iterations_tolerance": -1},
                    {"case_sha256": "xyz"}, {"unknown_key": 1}):
            r = RE.estimate_runtime(bad, roots=[root / "data"], repo_root=root)
            assert r["status"] == "invalid_query" and r["estimate"] is None, (bad, r)
        r = RE.estimate_runtime({}, roots=[root / "data"], repo_root=root, min_samples=1)
        assert r["status"] == "invalid_query"
        r = RE.estimate_runtime({}, roots=[root / "data"], repo_root=root, min_samples=True)
        assert r["status"] == "invalid_query"


def test_runtime_estimator_insufficient_below_min_samples_and_no_eta():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        jp = root / "data" / "job_progress"
        _write_job(jp, "run_a", 100.0, 100, "case_a")
        _write_job(jp, "run_b", 120.0, 100, "case_b")
        res = RE.estimate_runtime({"dimension": "2d", "time_model": "transient"},
                                  roots=[root / "data"], repo_root=root)
        assert res["status"] == "insufficient_data"
        assert res["samples_matched"] == 2 and res["min_samples"] == 3
        assert res["estimate"] is None
        assert res["insufficient_reason"]["code"] == "sample_count_below_minimum"
        assert "no ETA" in res["insufficient_reason"]["message"]
        # matched_samples is raw evidence only, never an estimate
        assert len(res["matched_samples"]) == 2
        # lowering min_samples to 2 is allowed and yields descriptive stats
        res2 = RE.estimate_runtime({"dimension": "2d", "time_model": "transient"},
                                   roots=[root / "data"], repo_root=root, min_samples=2)
        assert res2["status"] == "ok" and res2["estimate"]["elapsed_s"]["n"] == 2
        assert res2["estimate"]["elapsed_s"]["median"] == 110.0
        # zero matches in another dimension
        res3 = RE.estimate_runtime({"dimension": "3d"}, roots=[root / "data"], repo_root=root)
        assert res3["status"] == "insufficient_data" and res3["samples_matched"] == 0


def test_runtime_estimator_statistics_and_scope_separation():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        jp = root / "data" / "job_progress"
        runs = root / "data" / "runs"
        vals = [(200.0, "run_4"), (100.0, "run_1"), (140.0, "run_3"), (120.0, "run_2")]
        for val, jid in vals:
            _write_job(jp, jid, val, 100, f"case_{jid}",
                       finished_at="2026-12-20T10:00:00+08:00")
            _write_snapshot(runs, f"route_x/{jid}/snap_snapshot.json", f"case_{jid}",
                            val + 0.2, iterations=100)
        # stage-scoped ARL result (must never mix into default run-scope rows)
        _write_arl_stage(runs, "route_a/arl_unit/solver_result.json", 999.0, 100)

        res = RE.estimate_runtime(
            {"dimension": "2d", "time_model": "transient", "solver_model": "pressure-based",
             "turbulence_model": "laminar", "iterations": 100},
            roots=[root / "data"], repo_root=root)
        assert res["status"] == "ok" and res["samples_matched"] == 4, res.get("insufficient_reason")
        est = res["estimate"]["elapsed_s"]
        assert est["n"] == 4
        assert est["median"] == 130.0 and est["mean"] == 140.0
        assert est["p25"] == 115.0 and est["p75"] == 155.0 and est["iqr"] == 40.0
        assert est["min"] == 100.0 and est["max"] == 200.0
        assert res["calibrated"] is False and res["extrapolated"] is False
        assert res["is_eta_commitment"] is False
        assert "uncalibrated" in res["label"]
        assert res["limitations"] and any("not an ETA commitment" in x for x in res["limitations"])
        assert res["data_cutoff"]["latest_matched_record_finished_at"] == "2026-12-20T10:00:00+08:00"
        assert res["query"]["scope"] == "run" and res["query"]["iterations"] == 100

        # default scope is run; solve stage only matched when explicitly requested
        scope_res = RE.estimate_runtime(
            {"scope": "solve", "time_model": "steady",
             "solver_model": "density-based-implicit"},
            roots=[root / "data"], repo_root=root)
        assert scope_res["status"] == "insufficient_data"
        assert scope_res["samples_matched"] == 1
        assert scope_res["matched_samples"][0]["elapsed_s"] == 999.0
        assert scope_res["matched_samples"][0]["scope"] == "solve"

        # iterations tolerance: 100 vs 130 is outside 0.2 (26) -> no match
        no_match = RE.estimate_runtime(
            {"dimension": "2d", "iterations": 130, "iterations_tolerance": 0.2},
            roots=[root / "data"], repo_root=root)
        assert no_match["status"] == "insufficient_data" and no_match["samples_matched"] == 0
        # wider tolerance matches all 4
        wide = RE.estimate_runtime(
            {"dimension": "2d", "iterations": 130, "iterations_tolerance": 0.4},
            roots=[root / "data"], repo_root=root)
        assert wide["status"] == "ok" and wide["samples_matched"] == 4


def test_runtime_estimator_excludes_abnormal_diagnostic_and_synthetic():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        jp = root / "data" / "job_progress"
        for i, val in enumerate((50.0, 60.0, 70.0)):
            _write_job(jp, f"run_ok_{i}", val, 100, f"case_ok_{i}",
                       finished_at=f"2026-12-20T10:0{i}:00+08:00")
        _write_job(jp, "run_neg", -5.0, 100, "case_neg")
        _write_job(jp, "run_zero", 0.0, 100, "case_zero")
        _write_job(jp, "run_huge", 1e12, 100, "case_huge")
        _write_job(jp, "run_str", "abc", 100, "case_str")
        _write_job(jp, "run_diag", 500.0, 5, "diag_case", status="completed",
                   grade="diagnostic_only",
                   verification="B1_SMOKE_PATH_DIAGNOSTIC_ONLY", dimension="3d",
                   time_model="steady")
        _write_job(jp, "run_fake", 9999.0, 100, "unit_test_fake", dimension="2d",
                   time_model="transient")
        # malformed JSONL line in an otherwise valid job file
        p = jp / "run_ok_0" / "progress.jsonl"
        p.write_text(p.read_text(encoding="utf-8") + "{broken json\n", encoding="utf-8")

        res = RE.estimate_runtime({"dimension": "2d", "time_model": "transient"},
                                  roots=[root / "data"], repo_root=root)
        assert res["status"] == "ok", res
        assert res["samples_matched"] == 3, [s["sample_id"] for s in res["matched_samples"]]
        est = res["estimate"]["elapsed_s"]
        assert est["median"] == 60.0 and est["min"] == 50.0 and est["max"] == 70.0
        reasons = {e["reason"] for e in res["excluded"]["records"]}
        assert {"invalid_elapsed_non_positive", "invalid_elapsed_out_of_range",
                "invalid_elapsed_not_numeric", "diagnostic_only",
                "synthetic_or_test_marker"} <= reasons, reasons
        assert all(s["elapsed_s"] not in (500.0, 9999.0)
                   for s in res["matched_samples"])
        diag_excluded = [e for e in res["excluded"]["records"]
                         if e["record_id"] == "run_diag"]
        assert diag_excluded and diag_excluded[0]["reason"] == "diagnostic_only"
        fake_excluded = [e for e in res["excluded"]["records"]
                         if e["record_id"] == "run_fake"]
        assert fake_excluded and fake_excluded[0]["reason"] == "synthetic_or_test_marker"

        # diagnostic rows only when explicitly opted in; synthetic never
        res2 = RE.estimate_runtime({"scope": "run"}, roots=[root / "data"], repo_root=root,
                                   include_diagnostic=True)
        ids = [s["sample_id"] for s in res2["matched_samples"]]
        assert not any("run_fake" in x for x in ids)
        assert any("run_diag" in x for x in ids)
        assert any("includes_diagnostic_only_runs" in w
                   for w in res2["estimate"]["warnings"])


def test_runtime_estimator_dedupes_same_run_and_marks_unconverged():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        jp = root / "data" / "job_progress"
        runs = root / "data" / "runs"
        _write_job(jp, "run_a", 100.0, 10, "run_a")
        _write_job(jp, "run_b", 110.0, 10, "run_b")
        _write_job(jp, "run_c", 120.0, 10, "run_c")
        # same run_a recorded again by a snapshot (elapsed slightly different)
        _write_snapshot(runs, "route_x/run_a/run_a_snapshot.json", "run_a",
                        100.3, iterations=10, converged=False)
        res = RE.estimate_runtime({"dimension": "2d", "time_model": "transient",
                                   "iterations": 10},
                                  roots=[root / "data"], repo_root=root)
        assert res["status"] == "ok" and res["samples_matched"] == 3, res["samples_matched"]
        assert res["excluded"]["duplicates_merged"], res["excluded"]["duplicates_merged"]
        first = [s for s in res["matched_samples"] if s["record_id"] == "run_a"][0]
        assert first["source_kind"] == "job_progress" and first["elapsed_s"] == 100.0
        assert res["estimate"]["elapsed_s"]["median"] == 110.0
        assert any("includes_unconverged_runs" in w for w in res["estimate"]["warnings"])


def test_runtime_estimator_ledgers_inspected_but_never_used():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "projects").mkdir()
        (root / "output").mkdir()
        (root / "data" / "job_progress").mkdir(parents=True)
        (root / "data" / "runs").mkdir(parents=True)
        (root / "projects" / "results_db.json").write_text(json.dumps([
            {"name": "acc", "elapsed_s": 1.0, "wall_time_s": 1.0,
             "time": "2020-01-01 00:00:00"},
            {"name": "unit_test_fake", "elapsed_s": 2.0},
        ]), encoding="utf-8")
        (root / "output" / "history.jsonl").write_text("\n".join([
            json.dumps({"ts": "2020-01-01T00:00:00", "name": "acc",
                        "elapsed_s": 3.0, "kind": "mesh_chain"}),
            json.dumps({"name": "fake_test", "wall_time_s": 4.0}),
        ]) + "\n", encoding="utf-8")
        # only ledgers contain fake timing -> nothing is used, insufficient_data
        res = RE.estimate_runtime({}, roots=[root / "data"], repo_root=root)
        assert res["status"] == "insufficient_data" and res["samples_total"] == 0
        ledgers = res["data_sources"]["inspected_not_used_for_timing"]
        by_src = {x["source"]: x for x in ledgers}
        assert by_src["results_db"]["inspected"] is True
        assert by_src["results_db"]["records_with_elapsed_field"] == 2
        assert by_src["results_db"]["used_for_timing"] is False
        assert by_src["history_jsonl"]["records_with_elapsed_field"] == 2
        assert by_src["history_jsonl"]["used_for_timing"] is False
        # with 3 real jobs added, the fake ledger numbers still never enter stats
        jp = root / "data" / "job_progress"
        for i, val in enumerate((30.0, 40.0, 50.0)):
            _write_job(jp, f"real_{i}", val, 100, f"real_case_{i}")
        res2 = RE.estimate_runtime({"dimension": "2d"}, roots=[root / "data"], repo_root=root)
        assert res2["status"] == "ok" and res2["samples_matched"] == 3
        assert res2["estimate"]["elapsed_s"]["median"] == 40.0
        assert res2["estimate"]["elapsed_s"]["max"] == 50.0
        assert all(s["source_kind"] in ("job_progress", "run_snapshot", "ansr_acceptance",
                                        "arl_stage_result")
                   for s in res2["matched_samples"])


def test_runtime_estimator_cli_json_text_and_yaml_query():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        jp = root / "data" / "job_progress"
        for i, val in enumerate((30.0, 40.0, 50.0)):
            _write_job(jp, f"run_{i}", val, 100, f"case_{i}",
                       finished_at=f"2026-12-20T11:0{i}:00+08:00")
            # companion snapshot: fills solver/turbulence fields and must merge
            # into the job sample rather than count twice
            _write_snapshot(root / "data" / "runs",
                            f"route_x/run_{i}/run_{i}_snapshot.json",
                            f"case_{i}", val + 0.1, iterations=100)
        base = ["estimate-runtime", "--root", str(root / "data"),
                "--dimension", "2d", "--time-model", "transient",
                "--solver-model", "pressure-based", "--turbulence-model", "laminar",
                "--iterations", "100", "--json"]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(base))
        assert rc == cli.EXIT_OK, (rc, err.getvalue())
        data = json.loads(out.getvalue())
        assert data["status"] == "ok" and data["samples_matched"] == 3
        assert data["estimate"]["elapsed_s"]["median"] == 40.0
        assert data["data_cutoff"]["latest_matched_record_finished_at"] == "2026-12-20T11:02:00+08:00"

        # insufficient_data is a successful read (exit 0) with no estimate
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["estimate-runtime", "--root", str(root / "data"),
                           "--dimension", "2d", "--iterations", "99999", "--json"])
        assert rc == cli.EXIT_OK
        data = json.loads(out.getvalue())
        assert data["status"] == "insufficient_data" and data["estimate"] is None

        # invalid query -> exit 2
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["estimate-runtime", "--root", str(root / "data"),
                           "--min-samples", "1", "--json"])
        assert rc == cli.EXIT_CONFIG
        assert json.loads(out.getvalue())["status"] == "invalid_query"

        # human-readable text output (no JSON flag)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["estimate-runtime", "--root", str(root / "data"),
                           "--dimension", "2d"])
        assert rc == cli.EXIT_OK
        text = out.getvalue()
        assert "median_s" in text and "40.0" in text and "uncalibrated" in text

        # --yaml derives conditions through the canonical config loader
        cfg, est_yaml = _make_cfg(td, "est_yaml")
        cfg.dimension = "2d"
        cfg.fluid.time = "transient"
        cfg.fluid.model = "pressure-based"
        cfg.fluid.viscosity_model = "laminar"
        cfg.solve.max_iterations = 100
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["estimate-runtime", "--yaml", str(est_yaml),
                           "--root", str(root / "data"), "--json"])
        assert rc == cli.EXIT_OK, (rc, err.getvalue())
        data = json.loads(out.getvalue())
        assert data["status"] == "ok" and data["samples_matched"] == 3
        assert data["query"]["iterations"] == 100 and data["query"]["dimension"] == "2d"
        # --ignore-iterations widens the query explicitly
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["estimate-runtime", "--yaml", str(est_yaml),
                           "--root", str(root / "data"), "--ignore-iterations", "--json"])
        assert rc == cli.EXIT_OK
        assert "iterations" not in json.loads(out.getvalue())["query"]


def test_runtime_estimator_reads_real_workspace_history_briefly():
    """Read-only sanity check on the real records (no writes, no solver)."""
    data = ROOT / "data"
    if not (data / "job_progress").is_dir() or not (data / "runs").is_dir():
        return
    res = RE.estimate_runtime({"dimension": "2d", "time_model": "transient",
                               "solver_model": "pressure-based"},
                              roots=[data], repo_root=ROOT, include_diagnostic=False)
    assert res["status"] in ("ok", "insufficient_data"), res
    assert res["estimate"] is None or res["estimate"]["elapsed_s"]["n"] >= 3
    if res["status"] == "ok":
        assert res["calibrated"] is False and res["is_eta_commitment"] is False
        assert all(s["source_path"].startswith("data/") for s in res["matched_samples"])
        assert not any("unit_test" in s["record_id"] for s in res["matched_samples"])


def _run_all():
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for name, fn in fns:
        fn()
        print(f"  ok  {name}")
    print(f"all consent/runtime tests passed ({len(fns)})")


if __name__ == "__main__":
    _run_all()
