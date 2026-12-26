"""Offline tests for the minimal safe batch-run loop (no Fluent/MPI/browser).

Covers: study-plan/manifest -> immutable batch record with hashes; dry-run
validation without execution; unapproved execution refused; approval file
binding; approved mock execution (sequential/single concurrency, progress
context); failure/timeout/env-abort/cancel isolation; hash-bound resume allow
and refuse; existing artifacts never overwritten; job_progress case_total > 1
with per-case summaries; old single-case job meta unchanged; CLI wiring.

Run: python tests/test_batch_run.py
"""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import batch_run as BR  # noqa: E402
from cfdautopipe import cli  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import mesh_contract as MC  # noqa: E402
from cfdautopipe import study_plan as SP  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.run_progress import GenericRunProgress  # noqa: E402


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write_case_yaml(td, name, *, mesh_name="mesh.cas.h5", reference_length=1.0):
    y = Path(td) / f"{name}.yaml"
    lines = [
        f"name: {name}",
        "dimension: 2d",
        "mesh_mode: manual",
        f"case_file: {mesh_name}",
        "geometry:",
        "  file: ''",
        "  units: m",
    ]
    if reference_length is not None:
        lines.append(f"  reference_length: {reference_length}")
    lines += [
        "boundary:",
        "  boundaries:",
        "    farfield:",
        "      type: pressure-far-field",
        "      mach: 0.1",
        "    wall:",
        "      type: wall",
        "results:",
        "  forces: [wall]",
        "report:",
        "  auto: false",
        "  format: md",
        f"output_dir: runs/{name}",
        "solve:",
        "  max_iterations: 5",
    ]
    y.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return y


def _manifest(td, names=("c1", "c2"), *, budget=None, manifest_name="manifest.json"):
    td = Path(td)
    (td / "mesh.cas.h5").write_bytes(b"fake-mesh-bytes-v1")
    cases = []
    for name in names:
        _write_case_yaml(td, name)
        cases.append({"case_id": name, "yaml": f"{name}.yaml",
                      "expected_outputs": ["CL", "CD"]})
    doc = {"title": "mock batch", "cases": cases}
    if budget is not None:
        doc["budget"] = budget
    path = td / manifest_name
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _record(td, names=("c1", "c2"), *, budget=None, manifest_name="manifest.json"):
    manifest = _manifest(td, names, budget=budget, manifest_name=manifest_name)
    rec = BR.build_batch_record(manifest)
    rp = Path(td) / (Path(manifest_name).stem + ".batch.json")
    BR.write_batch_record(rec, rp)
    return manifest, rp, rec


def _no_call(*args, **kwargs):
    raise AssertionError("execute_fn must not be called")


def _fake_success(log, *, active=None, sleep_s=0.0):
    def fake(cfg, auto_report=False, **kwargs):
        approval = kwargs.get("approval")
        assert isinstance(approval, dict), "batch must pass a per-case run_approval record"
        assert approval["scope"]["case_name"] == cfg.name
        if active is not None:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            assert active["now"] == 1, "batch execution must be single concurrency"
        ctx = getattr(cfg, "_batch_progress", None)
        assert isinstance(ctx, dict), "batch progress context missing on cfg"
        log.append({
            "name": cfg.name,
            "output_dir": str(cfg.output_dir),
            "case_index": ctx.get("case_index"),
            "case_total": ctx.get("case_total"),
            "approved_by": (ctx.get("approval") or {}).get("approved_by"),
            "job_id": ctx.get("job_id"),
            "study_progress": ctx.get("study_progress"),
        })
        if sleep_s:
            time.sleep(sleep_s)
        out = Path(cfg.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        product = out / "mock_solution.dat"
        product.write_text(f"mock result for {cfg.name}\n", encoding="utf-8")
        if active is not None:
            active["now"] -= 1
        return {"success": True, "name": cfg.name, "message": "mock ok",
                "files": [str(product)], "CL": 0.42, "CD": 0.013,
                "converged": False, "iterations": 5}
    return fake


# ---------------------------------------------------------------------------
# 1. study-plan bundle -> immutable record -> dry-run
# ---------------------------------------------------------------------------

def _study_bundle(td):
    td = Path(td)
    mesh = td / "aero.msh.h5"
    mesh.write_bytes(b"study-mesh-bytes")
    inv = MC.MeshInventory.from_dict({
        "mesh": {"file": str(mesh), "format": "fluent_mesh", "units": "m"},
        "zones": [
            {"name": "farfield", "type": "pressure-far-field"},
            {"name": "wall", "type": "wall"},
        ],
        "bindings": {"farfield": "farfield", "force_wall": ["wall"]},
    })
    plan = SP.build_study_plan(
        goal={"name": "batch_study"},
        inventory=inv,
        outputs=["CL", "CD"],
        factors={"mach": [0.6], "alpha_deg": [0.0, 2.0]},
        reference={"S_ref_m2": 1.0, "d_ref_m": 0.5},
        flow={"velocity_m_s": 50.0, "density_kg_m3": 1.2},
        axes={"lift_axis": "y", "drag_axis": "x", "moment_axis": "z"},
        solver_setup={"model": "pressure-based", "viscosity_model": "k-omega-sst",
                      "time": "steady", "energy": True, "dimension": "2d",
                      "mesh_mode": "manual", "geometry_units": "m"},
        out_dir=td / "bundle",
    )
    assert plan["status"] == "ready_for_review", plan["questions"]
    bundle = td / "bundle"
    SP.write_study_bundle(plan, bundle)
    return plan, bundle, mesh


def test_study_plan_bundle_record_hashes_and_immutable_write():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, bundle, mesh = _study_bundle(td)
        rec = BR.build_batch_record(bundle)
        assert rec["kind"] == BR.BATCH_RECORD_KIND
        assert rec["batch_id"].startswith("batch-") and rec["created_at"]
        assert rec["case_total"] == len(plan["cases"]) == 2
        assert rec["source"]["kind"] == "study_plan"
        assert rec["source"]["plan_hash"] == plan["plan_hash"]
        assert len(rec["plan_sha256"]) == 64 and len(rec["record_sha256"]) == 64
        assert rec["approval"]["required"] is True
        assert rec["approval"]["approved"] is False
        assert rec["budget"]["max_concurrency"] == 1
        for i, case in enumerate(rec["cases"], start=1):
            assert case["case_index"] == i
            assert case["case_id"] == plan["cases"][i - 1]["case_id"]
            yp = Path(case["yaml"]["path"])
            assert yp.is_file() and case["yaml"]["sha256"] == _sha(yp)
            assert case["mesh"]["sha256"] == _sha(mesh)
            assert case["inputs"]["complete"] is True
            roles = [f["role"] for f in case["inputs"]["files"]]
            assert roles[0] == "yaml" and "case_file" in roles
            assert len(case["inputs"]["sha256"]) == 64
            assert case["expected_outputs"] == ["CL", "CD"]
            assert case["output_dir"].startswith(str(bundle / "runs"))
            assert case["status"] == "pending" and case["budget"]["per_case_timeout_s"] is None

        # immutable record write: second write refused, bytes unchanged
        rp = td / "study.batch.json"
        BR.write_batch_record(rec, rp)
        before = rp.read_bytes()
        try:
            BR.write_batch_record(rec, rp)
            raise AssertionError("second write should be refused")
        except BR.BatchError as exc:
            assert exc.code == "record_exists"
        assert rp.read_bytes() == before
        # loaded record integrity check passes; tampering is detected
        loaded = BR.load_batch_record(rp)
        assert loaded["record_sha256"] == rec["record_sha256"]
        assert BR.is_batch_record_file(rp) is True

        # generated study-plan YAML carries geometry.reference_length from
        # reference.d_ref_m, so preflight accepts it without manual patching
        import yaml
        for case in plan["cases"]:
            yp = bundle / case["yaml_relpath"]
            data = yaml.safe_load(yp.read_text(encoding="utf-8"))
            assert data["geometry"]["reference_length"] == 0.5
        dry = BR.run_batch_record(rp, execute=False)
        assert dry["ok"] is True and dry["status"] == "validated"
        assert dry["executed"] is False and dry["solver_started"] is False
        assert dry["validation"]["ok"] is True
        assert not BR.default_state_path(rp).exists()
        assert not (bundle / "runs").exists()


# ---------------------------------------------------------------------------
# 2. manifest dry-run preflight: no execution / no writes
# ---------------------------------------------------------------------------

def test_manifest_dry_run_validates_without_execution():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        manifest = _manifest(td, ("c1", "c2", "c3"))
        rec = BR.build_batch_record(manifest)
        assert rec["case_total"] == 3
        for case, name in zip(rec["cases"], ("c1", "c2", "c3")):
            assert case["name"] == name
            assert case["yaml"]["sha256"] == _sha(td / f"{name}.yaml")
            assert case["mesh"]["sha256"] == _sha(td / "mesh.cas.h5")
            assert Path(case["yaml"]["path"]).is_absolute()
            assert Path(case["output_dir"]).is_absolute()
            assert case["output_dir"] == str((td / "runs" / name).resolve())
        dry = BR.run_batch_record(rec, execute=False, execute_fn=_no_call)
        assert dry["executed"] is False and dry["solver_started"] is False
        assert dry["report_generated"] is False
        assert dry["ok"] is True and dry["validation"]["ok"] is True
        assert [c["status"] for c in dry["cases"]] == ["pending"] * 3
        assert [c["case_index"] for c in dry["cases"]] == [1, 2, 3]
        assert dry["state_summary"] is None
        assert all(not (td / "runs" / n).exists() for n in ("c1", "c2", "c3"))
        # dry-run of a mapping does not write anything either
        assert not list(td.glob("*.state.json"))
        assert not (td / "runs").exists()


# ---------------------------------------------------------------------------
# 3. explicit approval required; approval-file binding
# ---------------------------------------------------------------------------

def test_unapproved_execution_is_refused_without_side_effects():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("c1", "c2"))
        state = BR.default_state_path(rp)
        bad_file = td / "approval_bad.json"
        bad_file.write_text(json.dumps({"approved_by": "lead", "batch_id": "batch-other"}),
                            encoding="utf-8")
        not_approved = td / "approval_false.json"
        not_approved.write_text(json.dumps({"approved_by": "lead", "approved": False}),
                                encoding="utf-8")
        cases = [
            ({}, "approval_required"),
            ({"approve": True}, "missing_approved_by"),
            ({"approved_by": "lead"}, "approval_required"),
            ({"approval_file": str(bad_file)}, "approval_binding_mismatch"),
            ({"approval_file": str(not_approved)}, "approval_file_not_approved"),
            ({"approval_file": str(td / "missing.json")}, "approval_file_missing"),
        ]
        for kwargs, code in cases:
            try:
                BR.run_batch_record(rp, execute=True, execute_fn=_no_call, **kwargs)
                raise AssertionError(f"expected refusal {code} for {kwargs}")
            except BR.BatchApprovalError as exc:
                assert exc.code == code, (kwargs, exc.code, exc)
        assert not state.exists()
        assert not (td / "runs").exists()

        # CLI refusal (structured JSON, exit code 2, no state file)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["batch-run", str(rp), "--execute", "--json"])
        assert rc == cli.EXIT_CONFIG
        payload = json.loads(buf.getvalue())
        assert payload["ok"] is False and payload["code"] == "approval_required"
        assert payload["solver_started"] is False
        assert not state.exists()


def test_approval_file_bound_to_record_is_accepted_and_recorded():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, rec = _record(td, ("c1",))
        approval_file = td / "approval.json"
        approval_file.write_text(json.dumps({
            "approved_by": "reviewer-a",
            "approval_ref": "ticket-17",
            "approved_at": "2026-12-22T22:00:00+08:00",
            "batch_id": rec["batch_id"],
            "record_sha256": rec["record_sha256"],
            "plan_sha256": rec["plan_sha256"],
        }), encoding="utf-8")
        # mismatched record hash is refused too
        wrong = td / "approval_wrong.json"
        wrong.write_text(json.dumps({"approved_by": "x", "record_sha256": "0" * 64}),
                         encoding="utf-8")
        try:
            BR.run_batch_record(rp, execute=True, approval_file=str(wrong), execute_fn=_no_call)
            raise AssertionError("expected binding mismatch")
        except BR.BatchApprovalError as exc:
            assert exc.code == "approval_binding_mismatch"
        log = []
        res = BR.run_batch_record(rp, execute=True, approval_file=str(approval_file),
                                  execute_fn=_fake_success(log))
        assert res["status"] == "completed" and res["ok"] is True
        appr = res["approval"]
        assert appr["required"] is True and appr["approved"] is True
        assert appr["approved_by"] == "reviewer-a"
        assert appr["approval_ref"] == "ticket-17"
        assert appr["approved_at"] == "2026-12-22T22:00:00+08:00"
        assert appr["approval_file"] == str(approval_file.resolve())
        assert appr["approval_file_sha256"] == _sha(approval_file)
        assert appr["record_sha256"] == rec["record_sha256"]
        assert res["approval_history"][0]["approval_ref"] == "ticket-17"


# ---------------------------------------------------------------------------
# 4. approved mock execution: sequential, single concurrency, state, progress
# ---------------------------------------------------------------------------

def test_approved_mock_execution_is_sequential_and_records_state():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, rec = _record(td, ("c1", "c2", "c3"))
        record_before = rp.read_bytes()
        log = []
        active = {"now": 0, "max": 0}
        res = BR.run_batch_record(
            rp, execute=True, approve=True, approved_by="lead",
            approval_ref="batch-ticket-1",
            execute_fn=_fake_success(log, active=active, sleep_s=0.01))
        assert [e["name"] for e in log] == ["c1", "c2", "c3"]
        assert [e["case_index"] for e in log] == [1, 2, 3]
        assert all(e["case_total"] == 3 for e in log)
        assert all(e["approved_by"] == "lead" for e in log)
        assert all(e["job_id"] for e in log)
        assert all(e["study_progress"]["completed"] == i for i, e in enumerate(log))
        assert active["max"] == 1 and active["now"] == 0
        assert res["status"] == "completed" and res["ok"] is True
        assert res["approval"]["approved_by"] == "lead"
        assert res["approval"]["approval_ref"] == "batch-ticket-1"
        assert res["case_summary"] == {
            "total": 3, "completed": 3, "running": 0, "pending": 0,
            "failed": 0, "timeout": 0, "blocked_existing_artifacts": 0,
            "cancelled": 0, "not_run": 0, "resumed": 0,
        }
        for i, case in enumerate(res["cases"], start=1):
            assert case["case_index"] == i
            assert case["status"] == "completed" and case["success"] is True
            assert case["resumed"] is False
            assert isinstance(case["elapsed_s"], float) and case["elapsed_s"] >= 0
            assert Path(case["marker_path"]).is_file()
            assert case["marker_sha256"] == _sha(case["marker_path"])
            assert case["marker_ok"] is True
            assert (Path(case["output_dir"]) / "mock_solution.dat").is_file()
            assert case["files"] and Path(case["files"][0]).is_file()
            assert case["fingerprint"]["yaml_sha256"] == case["yaml"]["sha256"]
            assert case["fingerprint"]["inputs_sha256"] == rec["cases"][i - 1]["inputs"]["sha256"]
        state_path = BR.default_state_path(rp)
        assert state_path.is_file()
        on_disk = json.loads(state_path.read_text(encoding="utf-8"))
        assert on_disk["status"] == "completed" and on_disk["ok"] is True
        assert on_disk["case_total"] == 3
        assert on_disk["resume_count"] == 0
        assert rp.read_bytes() == record_before, "immutable record must not change"
        # second execution without --resume refuses (state exists)
        try:
            BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                execute_fn=_no_call)
            raise AssertionError("expected state_exists")
        except BR.BatchError as exc:
            assert exc.code == "state_exists"
        # a NEW record pointing at existing artifact dirs refuses before any write
        manifest2 = _manifest(td, ("c1", "c2", "c3"), manifest_name="manifest2.json")
        rp2 = td / "second.batch.json"
        rec2 = BR.build_batch_record(manifest2)
        BR.write_batch_record(rec2, rp2)
        artifact_before = (td / "runs" / "c1" / "mock_solution.dat").read_bytes()
        try:
            BR.run_batch_record(rp2, execute=True, approve=True, approved_by="lead",
                                execute_fn=_no_call)
            raise AssertionError("expected existing_artifacts refusal")
        except BR.BatchError as exc:
            assert exc.code == "existing_artifacts"
        assert not BR.default_state_path(rp2).exists()
        assert (td / "runs" / "c1" / "mock_solution.dat").read_bytes() == artifact_before


# ---------------------------------------------------------------------------
# 5. failure isolation / timeout / environment abort / cancellation
# ---------------------------------------------------------------------------

def test_per_case_failures_are_isolated_and_never_fake_success():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("c1", "c2", "c3", "c4"))
        calls = []

        def fake(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            out = Path(cfg.output_dir)
            if cfg.name == "c1":
                out.mkdir(parents=True, exist_ok=True)
                p = out / "c1.dat"
                p.write_text("ok", encoding="utf-8")
                return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}
            if cfg.name == "c2":
                raise RuntimeError("solver blew up in mock case")
            if cfg.name == "c3":
                return {"success": False, "name": cfg.name, "files": [],
                        "message": "residuals did not converge"}
            out.mkdir(parents=True, exist_ok=True)
            p = out / "c4.dat"
            p.write_text("ok", encoding="utf-8")
            return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=fake)
        assert calls == ["c1", "c2", "c3", "c4"]
        assert res["status"] == "completed_with_failures" and res["ok"] is False
        assert [c["status"] for c in res["cases"]] == ["completed", "failed", "failed", "completed"]
        assert [c["success"] for c in res["cases"]] == [True, False, False, True]
        assert "RuntimeError" in res["cases"][1]["message"] and "blew up" in res["cases"][1]["message"]
        assert res["cases"][1].get("marker_path") is None
        assert res["cases"][2]["message"] == "residuals did not converge"
        assert res["cases"][2].get("marker_path") is None
        assert res["case_summary"]["completed"] == 2
        assert res["case_summary"]["failed"] == 2
        assert res["case_summary"]["total"] == 4
        assert Path(res["cases"][0]["marker_path"]).is_file()
        assert not list((td / "runs" / "c2").glob("*.completed.json")) if (td / "runs" / "c2").exists() else True
        state = json.loads(BR.default_state_path(rp).read_text(encoding="utf-8"))
        assert state["ok"] is False and state["status"] == "completed_with_failures"

    # TimeoutError is isolated like a normal case failure (next case still runs)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("t1", "t2"))
        calls = []

        def fake_timeout(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            if cfg.name == "t1":
                raise TimeoutError("mock solve timeout")
            out = Path(cfg.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            p = out / "t2.dat"
            p.write_text("ok", encoding="utf-8")
            return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=fake_timeout)
        assert calls == ["t1", "t2"]
        assert res["cases"][0]["status"] == "timeout" and res["cases"][0]["success"] is False
        assert res["cases"][0]["timeout"] is True
        assert "TimeoutError" in res["cases"][0]["message"]
        assert res["cases"][1]["status"] == "completed"

    # Environment/license error aborts the rest without running them
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("e1", "e2", "e3"))
        calls = []

        def fake_env(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            raise RuntimeError("DENIED license checkout failed: -97,121")

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=fake_env)
        assert calls == ["e1"]
        assert res["status"] == "aborted_env_error" and res["ok"] is False
        assert res["cases"][0]["env_error"] is True
        assert res["cases"][0]["status"] == "failed"
        assert [c["status"] for c in res["cases"][1:]] == ["not_run", "not_run"]
        assert all(c["not_run_reason"] == "aborted_env_error" for c in res["cases"][1:])
        assert all(c["success"] is False for c in res["cases"][1:])
        assert not (td / "runs" / "e2").exists()

    # KeyboardInterrupt -> cancelled + remaining not_run; evidence kept
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("k1", "k2", "k3"))
        calls = []

        def fake_int(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            if cfg.name == "k1":
                out = Path(cfg.output_dir)
                out.mkdir(parents=True, exist_ok=True)
                p = out / "k1.dat"
                p.write_text("ok", encoding="utf-8")
                return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}
            if cfg.name == "k2":
                raise KeyboardInterrupt()
            raise AssertionError("k3 must not run after interrupt")

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=fake_int)
        assert calls == ["k1", "k2"]
        assert res["status"] == "cancelled" and res["ok"] is False
        assert res["interrupted"] is True
        assert res["cases"][0]["status"] == "completed"
        assert res["cases"][1]["status"] == "cancelled" and res["cases"][1]["success"] is False
        assert res["cases"][2]["status"] == "not_run"
        assert res["cases"][2]["not_run_reason"] == "cancelled"
        assert res["case_summary"]["completed"] == 1
        assert res["case_summary"]["cancelled"] == 1
        assert res["case_summary"]["not_run"] == 1


def test_budget_caps_and_per_case_timeout_cooperative():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("c1", "c2", "c3"),
                                      budget={"max_cases": 2})
        calls = []
        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=_fake_success(calls))
        assert [c["name"] for c in calls] == ["c1", "c2"]
        assert res["status"] == "budget_exhausted" and res["ok"] is False
        assert res["cases"][2]["status"] == "not_run"
        assert res["cases"][2]["not_run_reason"] == "max_cases_budget"
        assert not (td / "runs" / "c3").exists()

    # per-case wall timeout is checked cooperatively after the case, and
    # caps solve.stall_timeout_sec (existing solver knob) when tighter
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("c1", "c2"),
                                      budget={"per_case_timeout_s": 0.05})
        calls = []

        def slow_fake(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            if cfg.name == "c1":
                time.sleep(0.08)
                out = Path(cfg.output_dir)
                out.mkdir(parents=True, exist_ok=True)
                p = out / "c1.dat"
                p.write_text("ok", encoding="utf-8")
                return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}
            raise AssertionError("c2 must not start after per-case budget exceeded")

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=slow_fake)
        assert calls == ["c1"]
        assert res["cases"][0]["status"] == "completed"  # real result kept
        assert res["cases"][0]["budget_exceeded"] is True
        assert res["cases"][0]["within_budget"] is False
        assert "per_case_timeout_s" in res["cases"][0]["message"]
        assert res["cases"][1]["status"] == "not_run"
        assert res["cases"][1]["not_run_reason"] == "per_case_timeout_exceeded"
        assert res["status"] == "budget_exhausted" and res["ok"] is False
        cap = res["cases"][0]["timeout_cap"]
        assert cap["applied"] is True and cap["solver_stall_timeout_sec"] == 1

    # total wall budget stops before starting the next case
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("c1", "c2"),
                                      budget={"max_total_wall_s": 0.01})
        fake_clock = {"t": 100.0}

        def clock():
            return fake_clock["t"]

        def tick_fake(cfg, auto_report=False, **kwargs):
            fake_clock["t"] += 1.0
            out = Path(cfg.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            p = out / "c1.dat"
            p.write_text("ok", encoding="utf-8")
            return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=tick_fake, clock=clock)
        assert res["cases"][0]["status"] == "completed"
        assert res["cases"][1]["status"] == "not_run"
        assert res["cases"][1]["not_run_reason"] == "wall_budget_exhausted"
        assert res["status"] == "budget_exhausted"


def test_claimed_success_without_valid_completion_marker_is_not_completed():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("m1",))
        missing = td / "missing_product.dat"

        def fake_claim(cfg, auto_report=False, **kwargs):
            return {"success": True, "name": cfg.name, "files": [str(missing)],
                    "message": "claimed success but the listed product is absent"}

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=fake_claim)
        case = res["cases"][0]
        assert res["status"] == "failed" and res["ok"] is False
        assert case["status"] == "failed" and case["success"] is False
        assert case["marker_ok"] is False
        assert case["error_code"] == "completion_marker_invalid"
        assert "completion not certified" in case["message"]


# ---------------------------------------------------------------------------
# 6. hash-bound resume: allow when unchanged, refuse on any hash mismatch
# ---------------------------------------------------------------------------

def test_resume_hash_binding_allow_and_refuse():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, rec = _record(td, ("r1", "r2"))
        calls = []

        def first_fake(cfg, auto_report=False, **kwargs):
            calls.append(cfg.name)
            out = Path(cfg.output_dir)
            if cfg.name == "r1":
                out.mkdir(parents=True, exist_ok=True)
                p = out / "r1.dat"
                p.write_text("r1-result", encoding="utf-8")
                return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}
            raise KeyboardInterrupt()

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=first_fake)
        assert calls == ["r1", "r2"]
        assert res["status"] == "cancelled"
        marker = Path(res["cases"][0]["marker_path"])
        marker_bytes = marker.read_bytes()
        marker_sha = res["cases"][0]["marker_sha256"]
        state_path = BR.default_state_path(rp)

        calls2 = []
        res2 = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead-2",
                                   approval_ref="resume-ref", resume=True,
                                   execute_fn=_fake_success(calls2))
        assert [c["name"] for c in calls2] == ["r2"], "completed r1 must be skipped on resume"
        assert res2["status"] == "completed" and res2["ok"] is True
        assert res2["cases"][0]["resumed"] is True
        assert res2["cases"][1]["resumed"] is False
        assert res2["cases"][0]["status"] == "completed"
        assert marker.read_bytes() == marker_bytes and _sha(marker) == marker_sha
        assert res2["resume_count"] == 1
        assert len(res2["approval_history"]) == 2
        assert res2["approval_history"][-1]["approved_by"] == "lead-2"
        assert res2["approval_history"][-1]["approval_ref"] == "resume-ref"
        assert res2["case_summary"]["resumed"] == 1
        state_bytes = state_path.read_bytes()

        # 1) mesh file changed after completion -> resume refused, state untouched
        mesh = td / "mesh.cas.h5"
        mesh_original = mesh.read_bytes()
        mesh.write_bytes(b"tampered-mesh")
        try:
            BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                resume=True, execute_fn=_no_call)
            raise AssertionError("resume must refuse on mesh hash mismatch")
        except BR.BatchResumeError as exc:
            assert exc.code == "hash_binding_mismatch"
            assert any(e["code"] == "mesh_sha256_mismatch" for e in exc.details)
        assert state_path.read_bytes() == state_bytes
        assert marker.read_bytes() == marker_bytes
        mesh.write_bytes(mesh_original)

        # 2) YAML changed -> resume refused
        yaml_path = td / "r1.yaml"
        yaml_original = yaml_path.read_bytes()
        yaml_path.write_bytes(yaml_original + b"\n# changed after approval\n")
        try:
            BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                resume=True, execute_fn=_no_call)
            raise AssertionError("resume must refuse on YAML hash mismatch")
        except BR.BatchResumeError as exc:
            assert exc.code == "hash_binding_mismatch"
            assert any(e["code"] == "yaml_sha256_mismatch" for e in exc.details)
        assert state_path.read_bytes() == state_bytes
        yaml_path.write_bytes(yaml_original)

        # 3) another input file (restart file) changed -> inputs hash mismatch
        # rebuild a dedicated manifest record with the restart input, run it, then modify it
        with tempfile.TemporaryDirectory() as td2:
            td2 = Path(td2)
            (td2 / "mesh.cas.h5").write_bytes(b"m")
            restart = td2 / "restart.dat.h5"
            restart.write_bytes(b"restart-v1")
            _write_case_yaml(td2, "x1")
            yp = td2 / "x1.yaml"
            yp.write_text(yp.read_text(encoding="utf-8").replace(
                "solve:\n  max_iterations: 5",
                f"solve:\n  max_iterations: 5\n  restart_file: {restart.name}"),
                encoding="utf-8")
            (td2 / "m.json").write_text(json.dumps({"cases": [
                {"case_id": "x1", "yaml": "x1.yaml", "expected_outputs": ["CL"]}]}),
                encoding="utf-8")
            rec_x = BR.build_batch_record(td2 / "m.json")
            rp_x = td2 / "x.batch.json"
            BR.write_batch_record(rec_x, rp_x)
            roles = [f["role"] for f in rec_x["cases"][0]["inputs"]["files"]]
            assert "restart_file" in roles
            res_x = BR.run_batch_record(rp_x, execute=True, approve=True, approved_by="lead",
                                        execute_fn=_fake_success([]))
            assert res_x["status"] == "completed"
            restart.write_bytes(b"restart-v2")
            try:
                BR.run_batch_record(rp_x, execute=True, approve=True, approved_by="lead",
                                    resume=True, execute_fn=_no_call)
                raise AssertionError("resume must refuse on restart input hash mismatch")
            except BR.BatchResumeError as exc:
                assert exc.code == "hash_binding_mismatch"
                assert any(e["code"] == "inputs_sha256_mismatch" for e in exc.details)

        # 4) tampered record -> integrity refusal (load and dry-run)
        bad = td / "tampered.batch.json"
        data = json.loads(rp.read_text(encoding="utf-8"))
        data["cases"][0]["expected_outputs"] = ["CL"]
        bad.write_text(json.dumps(data), encoding="utf-8")
        try:
            BR.load_batch_record(bad)
            raise AssertionError("tampered record must be refused")
        except BR.BatchError as exc:
            assert exc.code == "record_integrity_error"
        try:
            BR.run_batch_record(bad, execute=False)
            raise AssertionError("tampered record must be refused in dry-run too")
        except BR.BatchError as exc:
            assert exc.code == "record_integrity_error"

        # 5) resume without any prior state -> refused
        rp_fresh = td / "fresh.batch.json"
        BR.write_batch_record(BR.build_batch_record(td / "manifest.json"), rp_fresh)
        try:
            BR.run_batch_record(rp_fresh, execute=True, approve=True, approved_by="lead",
                                resume=True, execute_fn=_no_call)
            raise AssertionError("resume without state must be refused")
        except BR.BatchResumeError as exc:
            assert exc.code == "resume_state_missing"

        # 6) record/state binding mismatch: copy state with modified record_sha -> refused
        fresh_state = json.loads(state_path.read_text(encoding="utf-8"))
        fresh_state["record_sha256"] = "f" * 64
        state_copy = BR.default_state_path(rp_fresh)
        state_copy.write_text(json.dumps(fresh_state), encoding="utf-8")
        try:
            BR.run_batch_record(rp_fresh, execute=True, approve=True, approved_by="lead",
                                resume=True, execute_fn=_no_call)
            raise AssertionError("state binding mismatch must be refused")
        except BR.BatchResumeError as exc:
            assert exc.code == "resume_binding_mismatch"


def test_resume_never_overwrites_existing_failed_artifacts():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        _mp, rp, _rec = _record(td, ("f1", "f2"))
        partial = td / "runs" / "f2" / "partial.dat"

        def first(cfg, auto_report=False, **kwargs):
            if cfg.name == "f1":
                out = Path(cfg.output_dir)
                out.mkdir(parents=True, exist_ok=True)
                p = out / "f1.dat"
                p.write_text("ok", encoding="utf-8")
                return {"success": True, "name": cfg.name, "files": [str(p)], "message": "ok"}
            out = Path(cfg.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            partial.write_text("partial-evidence", encoding="utf-8")
            raise RuntimeError("mock crash after writing partial artifacts")

        res = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                  execute_fn=first)
        assert [c["status"] for c in res["cases"]] == ["completed", "failed"]
        partial_bytes = partial.read_bytes()
        state_bytes = BR.default_state_path(rp).read_bytes()

        # resume must not re-run f2 in place (its output dir is non-empty)
        res2 = BR.run_batch_record(rp, execute=True, approve=True, approved_by="lead",
                                   resume=True, execute_fn=_no_call)
        assert res2["cases"][0]["status"] == "completed" and res2["cases"][0]["resumed"] is True
        assert res2["cases"][1]["status"] == "blocked_existing_artifacts"
        assert res2["cases"][1]["previous_status"] == "failed"
        assert res2["cases"][1]["success"] is False
        assert partial.read_bytes() == partial_bytes
        assert res2["status"] == "completed_with_failures" and res2["ok"] is False
        assert BR.default_state_path(rp).read_bytes() != state_bytes  # resume recorded evidence


# ---------------------------------------------------------------------------
# 7. job_progress: case_total > 1 + per-case summaries; single-case compat
# ---------------------------------------------------------------------------

def test_job_progress_supports_case_total_and_case_summaries():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store = td / "jobs"
        cfg = SimulationConfig.from_dict({"name": "c2", "output_dir": str(td / "out"),
                                          "solve": {"max_iterations": 5}})
        summaries = [
            {"case_index": 1, "case_id": "c1", "status": "completed", "success": True,
             "resumed": False, "elapsed_s": 1.25},
            {"case_index": 2, "case_id": "c2", "status": "running", "success": None},
            {"case_index": 3, "case_id": "c3", "status": "pending", "success": None},
        ]
        cfg._batch_progress = {
            "study_id": "batch-demo-1",
            "study_title": "mock batch",
            "job_id": "run_batchdemo1",
            "store_dir": str(store),
            "case_id": "c2", "case_label": "c2",
            "case_index": 2, "case_total": 3,
            "approval": {"required": True, "approved": True, "approved_by": "lead",
                         "approved_at": "2026-12-22T22:00:00+08:00",
                         "approval_ref": "ticket-3"},
            "on_case_failure": "continue",
            "budget_summary": {"batch_budget": {"max_cases": 3}},
            "study_progress": {"total": 3, "completed": 1, "running": 1,
                               "pending": 1, "failed": 0, "cancelled": 0,
                               "cases": summaries},
        }
        prog = GenericRunProgress(cfg, job_id="run_batchdemo1")
        assert prog.enabled
        prog.finalize({"success": True, "converged": False, "message": "mock ok"})
        meta = json.loads((store / "run_batchdemo1" / "job_meta.json").read_text(encoding="utf-8"))
        assert meta["case_total"] == 3 and meta["case_index"] == 2
        assert meta["study_id"] == "batch-demo-1" and meta["study_title"] == "mock batch"
        assert meta["approval"]["required"] is True
        assert meta["approval"]["approved_by"] == "lead"
        assert meta["approval"]["approval_ref"] == "ticket-3"
        assert meta["approval"]["approved_at"] == "2026-12-22T22:00:00+08:00"
        assert meta["on_case_failure"] == "continue"
        stored = meta["case_summaries"]
        assert [s["case_id"] for s in stored] == ["c1", "c2", "c3"]
        assert [s["case_index"] for s in stored] == [1, 2, 3]
        assert [s["status"] for s in stored] == ["completed", "running", "pending"]
        assert stored[0]["success"] is True and stored[0]["resumed"] is False
        assert stored[0]["elapsed_s"] == 1.25
        got = JP.get_job("run_batchdemo1", store_dir=store)
        assert got["ok"] is True
        job = got["job"]
        assert job["case_total"] == 3 and job["case_index"] == 2
        assert job["study_progress"]["cases_total"] == 3
        assert job["study_progress"]["cases_completed"] == 1
        assert job["study_progress"]["cases_running"] == 1
        assert job["study_progress"]["cases_pending"] == 1
        assert len(job["study_progress"]["cases"]) == 3
        assert job["study_progress"]["cases"][0]["case_id"] == "c1"
        assert job["study_progress"]["cases"][0]["elapsed_s"] == 1.25
        # list_jobs aggregation still works and keeps the same study id
        listed = JP.list_jobs(store_dir=store, status="all", limit=20)
        assert listed["ok"] is True
        study = next(s for s in listed["studies"] if s["study_id"] == "batch-demo-1")
        assert study["cases_total"] == 3


def test_single_case_generic_progress_fields_unchanged():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store = td / "jobs"
        cfg = SimulationConfig.from_dict({"name": "solo", "output_dir": str(td / "out"),
                                          "solve": {"max_iterations": 7}})
        prog = GenericRunProgress(cfg, job_id="run_singlecompat1", store_dir=store)
        prog.finalize({"success": True, "converged": True, "message": "ok"})
        meta = json.loads((store / "run_singlecompat1" / "job_meta.json").read_text(encoding="utf-8"))
        assert meta["case_total"] == 1 and meta["case_index"] == 1
        assert meta["study_id"] == "solo"
        assert meta["approval"] == {"required": False, "approved_at": None,
                                    "approved_by": None, "approval_ref": None}
        assert meta["on_case_failure"] == "stop_study"
        assert "case_summaries" not in meta
        assert "study_progress" not in meta
        got = JP.get_job("run_singlecompat1", store_dir=store)
        assert got["ok"] is True
        job = got["job"]
        assert job["case_total"] == 1 and job["case_index"] == 1
        assert job["study_progress"]["cases_total"] == 1
        assert job["study_progress"]["cases_completed"] == 1
        assert "cases" not in job["study_progress"]


# ---------------------------------------------------------------------------
# 8. CLI wiring: default plan/preflight, refusal, approved mock execution
# ---------------------------------------------------------------------------

def test_cli_batch_run_plan_refuse_and_approved_mock_execute():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        manifest = _manifest(td, ("c1", "c2"))
        rp = td / "cli.batch.json"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["batch-run", str(manifest), "--out", str(rp), "--json"])
        assert rc == cli.EXIT_OK, rc
        dry = json.loads(buf.getvalue())
        assert dry["executed"] is False and dry["solver_started"] is False
        assert dry["ok"] is True and dry["case_total"] == 2
        assert rp.is_file() and not BR.default_state_path(rp).exists()
        assert not (td / "runs").exists()

        # existing record with changed manifest is refused (never overwritten)
        before = rp.read_bytes()
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        doc["cases"][0]["expected_outputs"] = ["CL"]
        manifest.write_text(json.dumps(doc), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["batch-run", str(manifest), "--out", str(rp), "--json"])
        assert rc == cli.EXIT_CONFIG
        payload = json.loads(buf.getvalue())
        assert payload["code"] == "record_conflict"
        assert rp.read_bytes() == before
        # restore manifest model (record is immutable, so rebuild choices are separate)
        doc["cases"][0]["expected_outputs"] = ["CL", "CD"]
        manifest.write_text(json.dumps(doc), encoding="utf-8")

        # dry-run with no --out still never executes
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["batch-run", str(manifest), "--json"])
        assert rc == cli.EXIT_OK
        assert json.loads(buf.getvalue())["executed"] is False

        # --execute without approval -> exit 2, no state / no output
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["batch-run", str(rp), "--execute", "--approve", "--json"])
        assert rc == cli.EXIT_CONFIG
        payload = json.loads(buf.getvalue())
        assert payload["code"] == "missing_approved_by"
        assert not BR.default_state_path(rp).exists()
        assert not (td / "runs").exists()

        # approved execution with service.execute monkeypatched to a fake
        log = []
        fake = _fake_success(log)
        from cfdautopipe import service as _service
        original = _service.execute
        _service.execute = fake
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["batch-run", str(rp), "--execute", "--approve",
                               "--approved-by", "lead", "--approval-ref", "cli-ref",
                               "--json"])
            assert rc == cli.EXIT_OK, buf.getvalue()[-500:]
            res = json.loads(buf.getvalue())
            assert res["executed"] is True and res["status"] == "completed"
            assert res["ok"] is True
            assert [e["name"] for e in log] == ["c1", "c2"]
            assert res["approval"]["approved_by"] == "lead"
            assert res["approval"]["approval_ref"] == "cli-ref"
            assert BR.default_state_path(rp).is_file()

            # resume through CLI: all completed, fake not called again
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["batch-run", str(rp), "--execute", "--approve",
                               "--approved-by", "lead", "--resume", "--json"])
            assert rc == cli.EXIT_OK
            res2 = json.loads(buf.getvalue())
            assert res2["status"] == "completed" and res2["ok"] is True
            assert all(c["resumed"] is True for c in res2["cases"])
            assert [e["name"] for e in log] == ["c1", "c2"]
        finally:
            _service.execute = original


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all batch-run tests passed ({len(fns)})")
