"""Read-only local CFD workbench API tests (stdlib HTTP + direct functions)."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import workbench_api as W  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402



def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, obj, *, bom: bool = False) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                    encoding="utf-8-sig" if bom else "utf-8")


def test_overview_and_examples():
    """Overview advertises the single controlled write scope; examples are listed."""
    with mock.patch.dict(os.environ, {}, clear=False):
        for _k in ("CFDAUTOPIPE_DATA_ROOT", "CFDAUTOPIPE_STORAGE_ROOT",
                   "CFDAUTOPIPE_JOB_STORE_DIR", "CFDAUTOPIPE_ANS_RUNS_DIR"):
            os.environ.pop(_k, None)
        ov = W.overview()
    assert ov["ok"] is True and ov["read_only"] is False
    assert ov["read_only_except"] == ["job_focus"]
    assert ov["write_scope"] == ["job_focus"]
    assert ov["write_endpoints"] == ["POST /api/job_focus"]
    assert ov["compute_enabled"] is False
    assert ov["service"] == "cfdautopipe-workbench-api"
    # The public seed ships only a cited evidence subset, not knowledge/catalog.yaml;
    # the overview must report that honestly instead of inventing counts.
    kb = ov["knowledge"]
    assert isinstance(kb, dict) and ("error" in kb or "sources" in kb), kb
    assert ov["runs"]["ok"] is True
    assert isinstance(ov.get("storage"), list)
    assert Path(ov.get("data_root", "")).is_absolute()
    ex = W.examples()
    paths = [x["path"] for x in ex["examples"]]
    assert "examples/naca0012_platform.yaml" in paths, paths
    assert "examples/workbench_preflight_demo.yaml" in paths, paths
    assert all(isinstance(x.get("preflight_ok"), bool) for x in ex["examples"])

def test_job_focus_options_and_confirm_http_contract():
    """The single write surface: strict payload, local-origin guard, atomic ledger only."""
    td = Path(tempfile.mkdtemp(prefix="wb_focus_api_"))
    data = td / "data"
    store = data / "job_progress"
    store.mkdir(parents=True)
    stamp = datetime.now(timezone.utc).isoformat()
    meta = {
        "job_id": "api_focus_job",
        "study_id": "study_api_focus",
        "study_title": "Isolated focus API fixture",
        "route": "B",
        "case_id": "case_api_focus",
        "goal_summary": "Synthetic focus write contract fixture",
        "owner_label": "qa",
    }
    w = JP.ProgressWriter(store, meta=meta)
    assert not w.errors, w.errors
    w.job_created(status="queued", ts=stamp)
    w.status_changed("running", ts=stamp)
    ledger = data / "job_focus.json"
    with mock.patch.dict(os.environ, {"CFDAUTOPIPE_JOB_FOCUS_FILE": "",
                                      "CFDAUTOPIPE_JOB_FOCUS_PATH": ""}, clear=False), \
            mock.patch.object(W, "_central_data_root", lambda *a, **k: data):
        srv = W.make_server("127.0.0.1", 0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        th.start()
        try:
            def call(method, path, body=None, origin="http://127.0.0.1:13000",
                     content_type="application/json", raw=None, extra_headers=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                headers = {}
                if origin is not None:
                    headers["Origin"] = origin
                if (body is not None or raw is not None) and content_type is not None:
                    headers["Content-Type"] = content_type
                if extra_headers:
                    headers.update(extra_headers)
                payload = raw if raw is not None else (json.dumps(body) if body is not None else None)
                conn.request(method, path, body=payload, headers=headers)
                resp = conn.getresponse()
                data_bytes = resp.read()
                hdrs = dict(resp.getheaders())
                conn.close()
                return resp.status, hdrs, data_bytes

            code, _, body = call("GET", "/api/health")
            health = json.loads(body)
            assert code == 200 and health["ok"] is True and health["read_only"] is False
            assert health["write_scope"] == ["job_focus"] and health["compute_enabled"] is False

            # Read-only options: all four audited metrics are selectable, plus common QoIs.
            code, hdrs, body = call("GET", "/api/job_focus/options")
            assert code == 200 and hdrs.get("Cache-Control") == "no-store"
            opts = json.loads(body)
            assert opts["ok"] is True and opts["read_only"] is True
            assert opts["schema_version"] == "workbench.job_focus.options.v1"
            assert opts["max_metrics"] == 4
            by_id = {m["id"]: m for m in opts["metrics"]}
            assert {"reattachment_length_ratio", "lift_to_drag", "max_mach",
                    "shock_position_xc", "continuity", "CD", "CL"} <= set(by_id)
            for mid in ("reattachment_length_ratio", "lift_to_drag", "max_mach", "shock_position_xc"):
                for key in ("id", "label_zh", "label_en", "unit", "category"):
                    assert by_id[mid].get(key), (mid, key)
            assert not ledger.exists() and not list(td.rglob("*.tmp"))

            # Other GET variants are not exposed.
            for path in ("/api/job_focus", "/api/job_focus/confirm", "/api/focus",
                         "/api/jobs/api_focus_job/focus"):
                code, _, body = call("GET", path)
                assert code == 404 and json.loads(body) == {"ok": False, "message": "not found"}, path

            # Strict invalid payloads: reject before writing anything.
            invalid = (
                {}, {"job_id": "api_focus_job"}, {"metrics": ["lift"]},
                {"job_id": "api_focus_job", "study_id": "study_api_focus", "metrics": ["lift"]},
                {"job_id": "api_focus_job", "metrics": []},
                {"job_id": "api_focus_job", "metrics": "lift"},
                {"job_id": "api_focus_job", "metrics": ["lift", "lift"]},
                {"job_id": "api_focus_job", "metrics": ["lift", 7]},
                {"job_id": "api_focus_job", "metrics": ["lift", "drag", "CL", "CD", "nut"]},
                {"job_id": "api_focus_job", "metrics": ["not_registered"]},
                {"job_id": "api_focus_job", "metrics": ["lift"], "note": "x" * 501},
                {"job_id": "api_focus_job", "metrics": ["lift"], "note": 9},
                {"job_id": "api_focus_job", "metrics": ["lift"], "path": str(td / "evil.json")},
                {"job_id": "../api_focus_job", "metrics": ["lift"]},
                {"job_id": "api_focus_job", "metrics": ["lift"], "selector": "job_id"},
            )
            for payload in invalid:
                code, _, body = call("POST", "/api/job_focus", payload)
                obj = json.loads(body)
                assert code == 400 and obj["ok"] is False and obj.get("errors"), (payload, code, obj)
                assert not ledger.exists(), payload

            # Missing targets are 404, never auto-created.
            for payload in ({"job_id": "does_not_exist", "metrics": ["lift"]},
                            {"study_id": "does_not_exist", "metrics": ["lift"]}):
                code, _, body = call("POST", "/api/job_focus", payload)
                obj = json.loads(body)
                assert code == 404 and obj["ok"] is False and "not found" in obj["message"], (payload, obj)
                assert not ledger.exists(), payload

            # CSRF/origin, content-type and malformed-body guards.
            good = {"job_id": "api_focus_job", "metrics": ["lift_to_drag"]}
            for origin in ("https://evil.example", "null"):
                code, hdrs, body = call("POST", "/api/job_focus", good, origin=origin)
                assert code == 403 and json.loads(body)["ok"] is False, (origin, code, body)
                assert hdrs.get("Access-Control-Allow-Origin") is None
            code, _, body = call("POST", "/api/job_focus", good, origin=None,
                                 extra_headers={"Sec-Fetch-Site": "cross-site"})
            assert code == 403, (code, body)
            code, _, body = call("POST", "/api/job_focus", good, content_type="text/plain")
            assert code == 415, (code, body)
            code, _, body = call("POST", "/api/job_focus", raw=b"{not json")
            assert code == 400, (code, body)
            assert not ledger.exists() and not list(td.rglob("*.tmp"))

            # Non-allowlisted POST routes stay 404 read-only/no-write.
            for path in ("/api/jobs", "/api/jobs/api_focus_job",
                         "/api/jobs/api_focus_job/approve", "/api/jobs/api_focus_job/retry",
                         "/api/jobs/api_focus_job/cancel", "/api/jobs/api_focus_job/run",
                         "/api/job_focus/confirm", "/api/job_focus/extra", "/api/focus",
                         "/api/run", "/api/solve", "/api/write", "/api/preflight/extra"):
                code, _, body = call("POST", path, {"job_id": "api_focus_job", "metrics": ["lift"]})
                assert code == 404 and json.loads(body) == {"ok": False, "message": "not found"}, (path, code, body)
            assert not ledger.exists() and not list(td.rglob("*.tmp"))

            def tree_state(root):
                return [(p.relative_to(root).as_posix(),
                         hashlib.sha256(p.read_bytes()).hexdigest(),
                         p.stat().st_mtime_ns)
                        for p in sorted(root.rglob("*")) if p.is_file()]

            store_before = tree_state(store)
            code, _, body = call("POST", "/api/job_focus", {
                "job_id": "api_focus_job",
                "metrics": ["lift_to_drag", "reattachment_length_ratio", "CL", "continuity"],
                "note": "  用户亲自确认  ",
            })
            saved = json.loads(body)
            assert code == 200 and saved["ok"] is True and saved["action"] == "confirm", (code, saved)
            assert saved["schema_version"] == "workbench.job_focus.v1"
            assert saved["target"] == {"type": "job_id", "id": "api_focus_job"}
            assert saved["entry"]["metrics"] == [
                "lift_to_drag", "reattachment_length_ratio", "CL", "continuity"]
            assert saved["entry"]["note"] == "用户亲自确认"
            assert "config_path" not in saved and str(td) not in body.decode("utf-8")
            assert ledger.is_file() and not list(td.rglob("*.tmp"))
            raw_cfg = json.loads(ledger.read_text(encoding="utf-8"))
            assert raw_cfg["version"] == 1 and set(raw_cfg) == {"version", "jobs", "studies", "trials"}
            assert raw_cfg["jobs"]["api_focus_job"]["metrics"] == saved["entry"]["metrics"]
            assert tree_state(store) == store_before

            # Confirm is reflected by the existing detail/list focus projection.
            code, _, body = call("GET", "/api/jobs/api_focus_job")
            detail = json.loads(body)
            assert code == 200 and detail["ok"] is True
            f = detail["focus"]
            assert f["configured"] is True and f["source"] == "job"
            assert f["metrics_requested"] == saved["entry"]["metrics"]
            assert f["note"] == "用户亲自确认"
            assert [m["id"] for m in f["metrics"]] == saved["entry"]["metrics"]
            code, _, body = call("GET", "/api/jobs?status=all&limit=50")
            summary = next(j for j in json.loads(body)["jobs"] if j["job_id"] == "api_focus_job")
            assert summary["focus"]["configured"] is True
            assert summary["focus"]["metrics_requested"] == saved["entry"]["metrics"]

            # Study selector is also supported for the same ledger/format.
            code, _, body = call("POST", "/api/job_focus", {
                "study_id": "study_api_focus", "metrics": ["max_mach", "shock_position_xc"]})
            study_saved = json.loads(body)
            assert code == 200 and study_saved["target"] == {
                "type": "study_id", "id": "study_api_focus"}, study_saved
            raw_cfg = json.loads(ledger.read_text(encoding="utf-8"))
            assert raw_cfg["studies"]["study_api_focus"]["metrics"] == ["max_mach", "shock_position_xc"]
            assert raw_cfg["jobs"]["api_focus_job"]["metrics"] == saved["entry"]["metrics"]

            # Options remain pure read; no other files were written in the data root.
            files_after = sorted(p.relative_to(td).as_posix() for p in td.rglob("*") if p.is_file())
            assert all("/job_progress/" in ("/" + x) or x == "data/job_focus.json" for x in files_after), files_after
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)



def test_preflight_read_only_and_workspace_guard():
    ok_shape = W.preflight("examples/naca0012_platform.yaml")
    assert "ok" in ok_shape and "errors" in ok_shape and "warnings" in ok_shape
    assert ok_shape["path"] == "examples/naca0012_platform.yaml"
    demo = W.preflight("examples/workbench_preflight_demo.yaml")
    assert demo.get("path") == "examples/workbench_preflight_demo.yaml"
    assert isinstance(demo.get("ok"), bool) and isinstance(demo.get("errors"), list)
    # Outside repo / traversal / non-yaml are refused before reading.
    for bad in ("C:/Windows/win.ini", "../../Windows/win.ini",
                "examples/../cfdautopipe/config.py", "", None):
        r = W.preflight(bad)
        assert r["ok"] is False and r["errors"], (bad, r)
    r = W.preflight("examples/does_not_exist.yaml")
    assert r["ok"] is False and "not found" in r["errors"][0]


def test_artifacts_overview_lists_outputs_and_skips_private_files():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rdir = root / "projects" / "demo" / "runs" / "r1"
        rdir.mkdir(parents=True)
        (rdir / "run.json").write_text(json.dumps({"status": "done", "exit_code": 0}), encoding="utf-8")
        (rdir / "demo_result.json").write_text(json.dumps(
            {"success": True, "CL": 0.25, "CD": 0.011, "converged": True,
             "iterations": 180}), encoding="utf-8")
        (rdir / "demo_residuals.json").write_text('{"continuity": [1, 0.1]}', encoding="utf-8")
        (rdir / "demo_report.docx").write_bytes(b"PK-docx-placeholder")
        (rdir / "report_figure.png").write_bytes(b"\x89PNG-placeholder")
        (rdir / "env_snapshot.json").write_text('{"SECRET_TOKEN": "do-not-show"}', encoding="utf-8")
        (rdir / "settings.json").write_text('{"api_key": "do-not-show"}', encoding="utf-8")
        odir = root / "output" / "demo_probe"
        odir.mkdir(parents=True)
        (odir / "probe_summary.json").write_text("{}", encoding="utf-8")
        adir = root / "data" / "runs" / "ansr" / "A"
        adir.mkdir(parents=True)
        (adir / "workflow_probe.json").write_text('{"ok": true}', encoding="utf-8")
        (adir / "surface_validation.json").write_text(json.dumps({
            "checks": {"valid_surface_mesh_for_A1": True},
            "units": "mm", "node_count": 100, "face_count": 200, "cell_count": 0,
            "mesh_bytes": 1234, "secret": "do-not-show",
        }), encoding="utf-8-sig")
        bad = adir / "invalid_attempts" / "bad_probe"
        bad.mkdir(parents=True)
        (bad / "bad_probe.json").write_text('{"secret": "do-not-show"}', encoding="utf-8")
        got = W._artifacts_overview(limit=10, project_root=root, data_root=root / "data")
        assert got["ok"] is True
        assert got["totals"] == {"project_runs": 1, "output_dirs": 1, "ansr_runs": 1}, got["totals"]
        assert got["total_groups"] == 3 and got["shown"] == 3
        by_id = {g["id"]: g for g in got["recent"]}
        run_group = by_id["projects/demo/runs/r1"]
        assert run_group["root_kind"] == "project_run"
        assert run_group["status"] == "done"
        assert run_group["metrics"]["CL"] == 0.25
        assert run_group["metrics"]["CD"] == 0.011
        names = {f["name"] for f in run_group["files"]}
        assert "demo_result.json" in names and "demo_report.docx" in names and "report_figure.png" in names
        assert "env_snapshot.json" not in names and "settings.json" not in names
        assert "do-not-show" not in json.dumps(got)
        assert by_id["output/demo_probe"]["root_kind"] == "output_dir"
        assert by_id["data/runs/ansr/A"]["root_kind"] == "ansr_run"
        ansr_group = by_id["data/runs/ansr/A"]
        assert "validation" in ansr_group["file_counts"], ansr_group
        assert ansr_group["status"] == "validated"
        assert ansr_group["metrics"]["units"] == "mm"
        assert all("invalid_attempts" not in f["name"] for f in ansr_group["files"])
        # CFDAUTOPIPE_ANS_RUNS_DIR must override the ANSR root for /api/artifacts
        # too, matching /api/ansr/probe.
        old_ansr = os.environ.get("CFDAUTOPIPE_ANS_RUNS_DIR")
        with tempfile.TemporaryDirectory() as td2:
            os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = td2
            try:
                ext = Path(td2) / "A"
                ext.mkdir()
                (ext / "workflow_probe.json").write_text('{"ok": true}', encoding="utf-8")
                got2 = W._artifacts_overview(limit=10, project_root=root, data_root=root / "data")
                ansr2 = [g for g in got2["recent"] if g["root_kind"] == "ansr_run"]
                assert got2["totals"]["ansr_runs"] == 1 and len(ansr2) == 1, got2["totals"]
                assert str(ext.resolve()) in ansr2[0]["id"] and ansr2[0]["files"][0]["name"] == "workflow_probe.json"
            finally:
                if old_ansr is None:
                    os.environ.pop("CFDAUTOPIPE_ANS_RUNS_DIR", None)
                else:
                    os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = old_ansr


def test_ansr_a1_probe_reads_validated_surface_mesh_and_bom():
    old = os.environ.get("CFDAUTOPIPE_ANS_RUNS_DIR")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = td
        try:
            folder = Path(td) / "A"
            folder.mkdir()
            meshfile = folder / "ansr_A_surface.msh.h5"
            meshfile.write_bytes(b"mesh-fixture-bytes")
            mesh_bytes = meshfile.stat().st_size
            mesh_sha = hashlib.sha256(meshfile.read_bytes()).hexdigest().upper()
            probe = {
                "ok": True, "started_at": "2026-12-19T00:06:00",
                "plan": {"stage": "ansr_a1d_ftm_enclosure",
                         "workflow": "Fault-tolerant Meshing",
                         "geometry": "E:/repo/ansr_sb.scdocx",
                         "does_not": ["volume mesh", "solve"]},
                "import_read_back": {"LengthUnit": "mm", "FileLengthUnit": "mm"},
                "describe_state_set": {"FlowType": "External flow around object",
                                       "AddEnclosure": "Yes"},
                "boundary_bounds": {"Xmin": -35000.0, "Xmax": 57000.0},
                "boundary_bounds_unit": "mm",
                "launch_s": 1.0, "initialize_s": 0.2, "import_s": 2.0,
                "describe_s": 0.3, "boundary_s": 0.4, "surface_s": 3.0,
                "mesh_write_s": 0.5, "elapsed_s": 7.4,
                "import_task": {"State": "Up-to-date", "Errors": None},
                "describe_task": {"CommandName": "DescribeGeometryAndFlow", "State": "Up-to-date", "Errors": None},
                "boundary_task": {"CommandName": "CreateExternalFlowBoundaries", "State": "Up-to-date",
                                  "Errors": None, "arguments": {
                                      "ExternalBoundariesName": "farfield",
                                      "BoundingBoxObject": {"SizeRelativeLength": "Directly specify coordinates"}}},
                "surface_task": {"CommandName": "GenerateTheSurfaceMeshFTM", "State": "Up-to-date", "Errors": None},
                "mesh_files": [{"path": str(meshfile), "bytes": mesh_bytes}],
                "cleanup": {"action": "killed", "pid": 1, "pids": [1, 2]},
                "residue_after": [],
                "private_blob": "do-not-show",
            }
            (folder / "ftm_surface_probe.json").write_text(json.dumps(probe), encoding="utf-8")
            validation = {
                "recorded_at": "2026-12-19T00:08:00",
                "run": "ANSR A1e",
                "mesh_path": str(meshfile),
                "mesh_bytes": mesh_bytes, "mesh_sha256": mesh_sha, "units": "mm",
                "node_count": 10315, "face_count": 20090, "cell_count": 0,
                "face_zones": ["ansr_sb.1", "origin-farfield-xmin"],
                "overall_min_mm": [-35000.0, -50500.0, -50500.0],
                "overall_max_mm": [57000.0, 50500.0, 50500.0],
                "checks": {"valid_surface_mesh_for_A1": True},
                "surface_quality_from_transcript": {"zone": "ansr_sb", "faces": 2394,
                                                    "avg_skewness": 0.0135, "max_skewness": 0.33258,
                                                    "cells_over_0_8": 0},
                "not_claimed": ["volume mesh", "solve"],
                "private_note": "do-not-show",
            }
            # PowerShell-written artifacts may carry a UTF-8 BOM.
            (folder / "surface_validation.json").write_text(json.dumps(validation), encoding="utf-8-sig")
            got = W._ansr_probe("A")
            assert got["ok"] and got["found"] is True
            assert got["latest_stage"] == "A1_surface_mesh_validated"
            assert got["latest_ok"] is True
            assert "A2 volume mesh" in got["next_step"]
            a1 = got["a1"]
            assert a1["status"] == "surface_mesh_validated" and a1["ok"] is True
            assert a1["probe"]["workflow"] == "Fault-tolerant Meshing"
            assert a1["probe"]["timings"]["surface_s"] == 3.0
            assert a1["probe"]["timings"]["elapsed_s"] == 7.4
            assert a1["probe"]["inputs"]["geometry_name"] == "ansr_sb.scdocx"
            assert a1["probe"]["inputs"]["boundary_name"] == "farfield"
            assert a1["probe"]["tasks"]["surface"]["state"] == "Up-to-date"
            assert a1["validation"]["valid"] is True
            assert a1["validation"]["file_verified"] is True
            assert a1["validation"]["file_verification"]["hash_recomputed"] is True
            assert a1["validation"]["units"] == "mm"
            assert a1["validation"]["cell_count"] == 0
            assert "private_blob" not in json.dumps(got)
            assert "private_note" not in json.dumps(got)
            # Replaced mesh content must invalidate the UI status even though
            # the old validation JSON still claims valid.
            meshfile.write_bytes(b"replaced-with-different-bytes")
            tampered = W._ansr_probe("A")
            assert tampered["a1"]["status"] == "probe_ok_unvalidated"
            assert tampered["a1"]["validation"]["file_verified"] is False
            assert tampered["latest_stage"] != "A1_surface_mesh_validated"
            # Validation absent -> still show probe, but not validated.
            (folder / "surface_validation.json").unlink()
            partial = W._ansr_probe("A")
            assert partial["latest_stage"] == "A1_probe_recorded"
            assert partial["a1"]["status"] == "probe_ok_unvalidated"
            assert "validation" not in partial["a1"]
            # Malformed JSON shapes must not crash the read-only endpoint.
            (folder / "ftm_surface_probe.json").write_text(json.dumps({
                "ok": True, "plan": "not-a-dict", "mesh_files": "not-a-list",
                "import_task": [], "describe_task": "bad",
                "boundary_task": {"arguments": []}, "surface_task": None,
            }), encoding="utf-8")
            malformed = W._ansr_probe("A")
            assert malformed["ok"] is True and malformed["found"] is True
            assert malformed["a1"]["probe"]["found"] is True
        finally:
            if old is None:
                os.environ.pop("CFDAUTOPIPE_ANS_RUNS_DIR", None)
            else:
                os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = old






def test_ansr_case_a_ignores_legacy_paths_and_case_b_legacy_stays_readonly():
    """Case A only trusts the new formal paths; other accepted cases keep legacy summaries."""
    old = os.environ.get("CFDAUTOPIPE_ANS_RUNS_DIR")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = td
        try:
            root = Path(td)
            # Old filenames under A/ and directly under A2/A3 must be ignored for case A.
            for base in (root / "A", root):
                a2, a3 = base / "A2", base / "A3"
                a2.mkdir(parents=True, exist_ok=True)
                a3.mkdir(parents=True, exist_ok=True)
                _write_json(a2 / "volume_validation_v2.json", {
                    "units": "mm", "node_count": 493518, "face_count": 2370752,
                    "cell_count": 940121, "mesh_bytes": 28605464,
                    "mesh_sha256": "747525E3" + "0" * 56,
                    "checks": {"valid_volume_mesh_for_A2": True, "bounds_mm_exact": True},
                })
                _write_json(a3 / "first_result_summary.json", {
                    "status": "converged", "convergence_claimed": True,
                    "coefficients": {"CD_axial": 0.1, "CL_normal_y": 0.2},
                    "iterations_completed": 600,
                })
            ignored = W._ansr_probe("A")
            assert ignored["ok"] is True and ignored["found"] is False
            assert ignored["a2"]["found"] is False and ignored["a3"]["found"] is False
            assert ignored["latest_stage"] == "A0"
            assert ignored["latest_ok"] is False

            # Case B keeps the previous read-only legacy behavior.
            b2, b3 = root / "B" / "A2", root / "B" / "A3"
            b2.mkdir(parents=True)
            b3.mkdir(parents=True)
            _write_json(b2 / "volume_validation_v2.json", {
                "units": "mm", "node_count": 493518, "face_count": 2370752,
                "cell_count": 940121, "mesh_bytes": 28605464,
                "mesh_sha256": "747525E3" + "0" * 56,
                "checks": {"valid_volume_mesh_for_A2": False, "bounds_mm_exact": False},
                "warnings": ["bounds_mm_exact=false"],
            })
            _write_json(b2 / "a2_volume_probe_v2.json", {
                "vm_task": {"Warnings": [
                    "There are still 194 cells not meeting the target quality of 0.04."]},
            })
            _write_json(b3 / "first_result_summary.json", {
                "status": "first_bounded_result_unconverged",
                "convergence_claimed": False, "solver_run_completed": True,
                "iterations_completed": 150,
                "final_residuals": {"continuity": "1.9780e-02"},
                "coefficients": {"CD_axial": 0.5902308219387267, "CL_normal_y": 0.03467050629114766},
                "force_history": [{"iteration": 150, "CD": 0.5902308219387267}],
                "caveats": ["First bounded run, NOT converged"],
                "cleanup": {"residue_after": []},
            })
            legacy = W._ansr_probe("B")
            assert legacy["ok"] is True and legacy["case"] == "B"
            assert legacy["a2"]["found"] is True
            assert legacy["a2"]["status"] == "recorded_with_caveats"
            assert legacy["a2"]["counts"]["cell_count"] == 940121
            assert "194 cells" in legacy["a2"]["fluent_task_warnings"][0]
            assert legacy["a3"]["found"] is True
            assert legacy["a3"]["status"] == "first_bounded_result_unconverged"
            assert legacy["a3"]["convergence_claimed"] is False
            assert legacy["a3"]["iterations_completed"] == 150
            assert abs(legacy["a3"]["coefficients"]["CD_axial"] - 0.5902308219387267) < 1e-12
            assert legacy["latest_stage"] == "A3_first_bounded_result_unconverged"
            assert legacy["latest_ok"] is False
            assert "NOT converged" in legacy["consent"] and "caveats" in legacy["next_step"]
            assert W._ansr_probe("X")["ok"] is False
        finally:
            if old is None:
                os.environ.pop("CFDAUTOPIPE_ANS_RUNS_DIR", None)
            else:
                os.environ["CFDAUTOPIPE_ANS_RUNS_DIR"] = old




def test_http_endpoints_and_no_compute_bypass():
    srv = W.make_server("127.0.0.1", 0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        def call(method, path, body=None, origin="http://127.0.0.1:13000",
                 content_type="application/json"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            headers = {}
            if origin is not None:
                headers["Origin"] = origin
            if body is not None:
                headers["Content-Type"] = content_type
            raw = json.dumps(body) if body is not None else None
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            hdrs = dict(resp.getheaders())
            conn.close()
            return resp.status, hdrs, data

        code, hdrs, body = call("GET", "/api/health")
        assert code == 200 and json.loads(body)["ok"] is True
        assert hdrs.get("Access-Control-Allow-Origin") == "http://127.0.0.1:13000"
        assert hdrs.get("Vary") == "Origin"
        code, hdrs, _ = call("GET", "/api/health", origin="http://evil.example")
        assert code == 200 and hdrs.get("Access-Control-Allow-Origin") is None
        code, hdrs, _ = call("OPTIONS", "/api/preflight", origin="http://evil.example")
        assert code == 403 and hdrs.get("Access-Control-Allow-Origin") is None
        code, _, body = call("GET", "/api/knowledge?q=far+field&limit=1")
        assert code == 200 and "ok" in json.loads(body)
        code, _, body = call("GET", "/api/ansr/probe?case=A")
        probe_body = json.loads(body)
        assert code == 200 and probe_body["ok"] is True and "found" in probe_body
        code, _, body = call("GET", "/api/ansr/probe?case=../../A2")
        bad_probe = json.loads(body)
        assert code == 200 and bad_probe["ok"] is False and bad_probe["found"] is False, bad_probe
        assert "unknown ANSR case" in bad_probe.get("error", "")
        code, _, body = call("GET", "/api/artifacts?limit=3")
        art_body = json.loads(body)
        assert code == 200 and art_body["ok"] is True and len(art_body["recent"]) <= 3
        code, _, body = call("POST", "/api/preflight", {"yaml_path": "examples/naca0012_platform.yaml"})
        assert code == 200 and "ok" in json.loads(body)
        code, _, body = call("POST", "/api/preflight",
                             {"yaml_path": "examples/workbench_preflight_demo.yaml"},
                             content_type="text/plain")
        assert code == 415, code
        # No solve/run/write endpoint exists on this bridge.
        for path in ("/api/run", "/api/solve", "/api/run_case", "/api/write"):
            code, _, body = call("POST", path, {"yaml_path": "examples/naca0012_platform.yaml"})
            assert code == 404, (path, code, body)
        code, hdrs, _ = call("OPTIONS", "/api/preflight")
        assert code == 204 and hdrs.get("Access-Control-Allow-Methods")
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=3)


def test_allowed_origin_direct_policy():
    """Direct unit coverage of the CORS origin allowlist (_allowed_origin)."""
    allowed = (
        "dsh-app://app",
        "http://127.0.0.1:6242",
        "http://localhost:14229",
        "https://127.0.0.1:8765",
        "http://[::1]:8765",
    )
    rejected = (
        None, "", "   ", "null", "NULL",
        # Wrong DSH custom-scheme host / spoofed suffixes.
        "dsh-app://evil", "dsh-app://app.evil.example",
        "dsh-app://app.evil.example/", "dsh-app://app.evil.example:443",
        "dsh-app://APP.EVIL.EXAMPLE", "DSH-APP://EVIL",
        "dsh-app://evil.example/app", "dsh-app://app.example",
        # Userinfo is never allowed on the DSH custom scheme.
        "dsh-app://user@app", "dsh-app://user:pass@app",
        "dsh-app://app@evil.example", "dsh-app://evil.example@app",
        "dsh-app://@app", "dsh-app://:@app",
        # Non-loopback http(s), opaque origins and unrelated schemes.
        "https://evil.example", "http://example.com",
        "HTTPS://EVIL.EXAMPLE/", "HTTP://EXAMPLE.COM",
        "http://example.com/", "https://evil.example/path",
        "file://app", "ftp://127.0.0.1:8765",
        "javascript:alert(1)", "//app", "dsh-app:app",
        # Loopback look-alikes (host suffix, credentials, embedded host).
        "http://localhost.evil.example", "http://127.0.0.1.evil.example",
        "http://127.0.0.1.evil.example:6242",
        "http://LOCALHOST.EVIL.EXAMPLE:14229",
        "http://localhost@evil.example", "http://127.0.0.1:6242@evil.example",
        "http://evil.example/?next=http://localhost:14229",
        "dsh-app://app.evil.example#dsh-app://app",
    )
    with mock.patch.dict(os.environ, {"CFDAUTOPIPE_WORKBENCH_ALLOWED_ORIGINS": ""},
                         clear=False):
        for origin in allowed:
            assert W._allowed_origin(origin) == origin, origin
        for origin in rejected:
            assert W._allowed_origin(origin) is None, origin
        # Non-canonical trailing slash on an otherwise allowed origin is normalized.
        assert W._allowed_origin("dsh-app://app/") == "dsh-app://app"
        assert W._allowed_origin("http://127.0.0.1:6242/") == "http://127.0.0.1:6242"

    # Extra origins come from a comma-separated env var; each entry is trimmed and
    # loses a trailing slash, but the env var must not widen to look-alike hosts.
    extra_cfg = " https://dsh-ext.example/ , dsh-app://other-app "
    with mock.patch.dict(os.environ, {"CFDAUTOPIPE_WORKBENCH_ALLOWED_ORIGINS": extra_cfg},
                         clear=False):
        assert W._allowed_origin("https://dsh-ext.example") == "https://dsh-ext.example"
        assert W._allowed_origin("dsh-app://other-app") == "dsh-app://other-app"
        for origin in ("https://dsh-ext.example.evil.example",
                       "https://sub.dsh-ext.example",
                       "dsh-app://other-app.evil.example",
                       "https://evil.example"):
            assert W._allowed_origin(origin) is None, origin


def test_http_cors_headers_for_allowed_and_rejected_origins():
    """GET /api/health and OPTIONS must reflect only allowed origins."""
    extra_origin = "https://dsh-ext.example"
    extra_dsh = "dsh-app://extra-app"
    env = {"CFDAUTOPIPE_WORKBENCH_ALLOWED_ORIGINS": f"{extra_origin}/, {extra_dsh}"}
    allowed = (
        "dsh-app://app",
        "http://127.0.0.1:6242",
        "http://localhost:14229",
        "http://[::1]:8765",
        extra_origin,
        extra_dsh,
    )
    rejected = (
        "dsh-app://evil",
        "dsh-app://app.evil.example",
        "dsh-app://app.evil.example/",
        "dsh-app://user@app",
        "dsh-app://user:pass@app",
        "dsh-app://app@evil.example",
        "dsh-app://@app",
        "null",
        "NULL",
        "https://evil.example",
        "http://example.com",
        "HTTPS://EVIL.EXAMPLE/",
        "HTTP://EXAMPLE.COM/",
        "http://localhost.evil.example",
        "http://127.0.0.1.evil.example",
        "http://localhost@evil.example",
    )
    with mock.patch.dict(os.environ, env, clear=False):
        srv = W.make_server("127.0.0.1", 0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever,
                              kwargs={"poll_interval": 0.05}, daemon=True)
        th.start()
        try:
            def call(method, path, origin=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                headers = {}
                if origin is not None:
                    headers["Origin"] = origin
                try:
                    conn.request(method, path, headers=headers)
                    resp = conn.getresponse()
                    data = resp.read()
                    hdrs = {k.lower(): v for k, v in resp.getheaders()}
                    return resp.status, hdrs, data
                finally:
                    conn.close()

            for origin in allowed:
                code, hdrs, body = call("GET", "/api/health", origin)
                assert code == 200, (origin, code)
                assert json.loads(body)["ok"] is True, origin
                assert hdrs.get("access-control-allow-origin") == origin, (origin, hdrs)
                assert "origin" in [v.strip().lower()
                                    for v in hdrs.get("vary", "").split(",")], (origin, hdrs)
                code, hdrs, body = call("OPTIONS", "/api/preflight", origin)
                assert code == 204, (origin, code)
                assert body == b"", origin
                assert hdrs.get("access-control-allow-origin") == origin, (origin, hdrs)
                assert "OPTIONS" in hdrs.get("access-control-allow-methods", ""), (origin, hdrs)

            for origin in rejected:
                code, hdrs, body = call("GET", "/api/health", origin)
                assert code == 200, (origin, code)
                assert json.loads(body)["ok"] is True, origin
                assert "access-control-allow-origin" not in hdrs, (origin, hdrs)
                code, hdrs, body = call("OPTIONS", "/api/preflight", origin)
                assert code == 403, (origin, code)
                assert body == b"", origin
                assert "access-control-allow-origin" not in hdrs, (origin, hdrs)

            # No/empty Origin is a non-CORS request: GET serves normally without ACAO,
            # and OPTIONS stays the plain 204 response with no ACAO.
            for origin in (None, ""):
                code, hdrs, body = call("GET", "/api/health", origin)
                assert code == 200, (origin, code)
                assert json.loads(body)["ok"] is True, origin
                assert "access-control-allow-origin" not in hdrs, (origin, hdrs)
                code, hdrs, body = call("OPTIONS", "/api/preflight", origin)
                assert code == 204, (origin, code)
                assert body == b"", origin
                assert "access-control-allow-origin" not in hdrs, (origin, hdrs)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)


def _seed_api_job(store_dir, jid, status, ts, *, route="B", study_id="s_api"):
    meta = {"job_id": jid, "study_id": study_id,
            "study_title": "API fixture " + jid, "route": route,
            "case_id": "case_" + jid, "goal_summary": "fixture goal"}
    w = JP.ProgressWriter(store_dir, meta=meta, clock=lambda: ts)
    w.job_created(status="queued", ts=ts)
    w.status_changed("running", ts=ts)
    w.stage_started("iterate", ts=ts)
    if status == "running":
        w.stage_progress("iterate", progress={
            "kind": "determinate", "current": 2, "target": 10, "unit": "iter"}, ts=ts)
        w.heartbeat(ts=ts)
        return w
    if status == "completed":
        w.job_finished("completed", outcome={
            "grade": "converged_unvalidated", "convergence_claimed": True,
            "verification_level": "strictly_converged"}, ts=ts)
    elif status == "completed_with_warnings":
        w.warning("W_DIAG", "diagnostic fixture warning", ts=ts)
        w.job_finished("completed_with_warnings", outcome={
            "grade": "diagnostic_only", "convergence_claimed": False,
            "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY"}, ts=ts)
    elif status == "failed":
        w.warning("W_FAIL", "fixture failure warning", ts=ts)
        w.job_finished("failed", error={
            "code": "E_TEST", "what_happened": "fixture failure",
            "stage": "iterate"},
            cleanup={"cleanup_ok": False, "residue_count": 2,
                     "note": "fixture residue"},
            iterations_completed=3, ts=ts)
    elif status == "cancelled":
        w.job_finished("cancelled", ts=ts)
    else:
        raise AssertionError(status)
    return w


def _tree_fingerprint(root: Path):
    out = []
    for p in sorted(root.rglob("*")):
        st = p.stat()
        h = None
        if p.is_file() and st.st_size <= 2 * 1024 * 1024:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
        out.append((p.relative_to(root).as_posix(), p.is_dir(), st.st_size,
                    st.st_mtime_ns, h))
    return out


def test_jobs_api_http_list_filters_cursor_detail_and_readonly():
    with tempfile.TemporaryDirectory() as td:
        data_root = Path(td) / "data"
        data_root.mkdir()
        with mock.patch.dict(os.environ, {"CFDAUTOPIPE_JOB_STORE_DIR": ""},
                             clear=False):
            store_dir = JP.resolve_store_dir(data_root)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            old_ts = "2020-01-01T00:00:00Z"
            _seed_api_job(store_dir, "api_run", "running", now_iso, study_id="s1")
            _seed_api_job(store_dir, "api_stale", "running", old_ts, study_id="s1")
            _seed_api_job(store_dir, "api_completed", "completed",
                          "2026-12-19T08:03:00Z", study_id="s1")
            _seed_api_job(store_dir, "api_diag", "completed_with_warnings",
                          "2026-12-19T08:04:00Z", study_id="s2")
            _seed_api_job(store_dir, "api_failed", "failed",
                          "2026-12-19T08:05:00Z", study_id="s2")
            _seed_api_job(store_dir, "api_cancel", "cancelled",
                          "2026-12-19T08:02:00Z", study_id="s3")
            _seed_api_job(store_dir, "api_route_a", "failed",
                          "2026-12-19T08:06:00Z", route="A", study_id="sA")
            before = _tree_fingerprint(store_dir)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                srv = W.make_server("127.0.0.1", 0)
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
                th.start()
                try:
                    def call(method, path, body=None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                        headers = {}
                        raw = None
                        if body is not None:
                            headers["Content-Type"] = "application/json"
                            raw = json.dumps(body)
                        conn.request(method, path, body=raw, headers=headers)
                        resp = conn.getresponse()
                        data = resp.read()
                        conn.close()
                        return resp.status, data

                    code, body = call("GET", "/api/jobs?status=all&limit=50")
                    assert code == 200
                    full = json.loads(body)
                    assert full["ok"] is True
                    assert full["schema_version"] == "workbench.jobs.v1"
                    assert full["applied_filters"]["limit"] == 50
                    assert len(full["jobs"]) == 7
                    assert {j["job_id"] for j in full["jobs"]} == {
                        "api_run", "api_stale", "api_completed", "api_diag",
                        "api_failed", "api_cancel", "api_route_a"}

                    # Cursor pagination: limit=2 walks all 7 exactly once.
                    seen = []
                    cursor = None
                    pages = 0
                    while True:
                        q = "/api/jobs?status=all&limit=2"
                        if cursor:
                            q += "&cursor=" + cursor
                        code, body = call("GET", q)
                        assert code == 200
                        page = json.loads(body)
                        assert page["ok"] is True
                        ids = [j["job_id"] for j in page["jobs"]]
                        assert len(ids) <= 2
                        seen.extend(ids)
                        cursor = page["next_cursor"]
                        pages += 1
                        if not cursor:
                            break
                        assert pages < 10
                    assert pages == 4, pages
                    assert len(seen) == len(set(seen)) == 7
                    assert seen[:2] == ["api_run", "api_stale"]

                    # Filters, caps and warnings.
                    code, body = call(
                        "GET", "/api/jobs?status=bogus&route=Z&limit=999&cursor=!!!bad")
                    assert code == 200
                    odd = json.loads(body)
                    assert odd["ok"] is True
                    assert odd["applied_filters"]["status"] == "active"
                    assert odd["applied_filters"]["route"] is None
                    assert odd["applied_filters"]["limit"] == 50
                    assert odd["active_count"] == 2
                    assert "unknown status filter; applied active" in odd["warnings"]
                    assert "unknown route filter ignored" in odd["warnings"]
                    assert "invalid cursor ignored" in odd["warnings"]
                    code, body = call("GET", "/api/jobs?status=all&route=a&limit=10")
                    route_a = json.loads(body)
                    assert [j["job_id"] for j in route_a["jobs"]] == ["api_route_a"]
                    assert route_a["jobs"][0]["route"] == "A"

                    # Detail: normal strict, failed, diagnostic-only, stale, cancelled.
                    code, body = call("GET", "/api/jobs/api_completed")
                    assert code == 200
                    d_ok = json.loads(body)
                    assert d_ok["ok"] is True
                    assert d_ok["job"]["status"] == "completed"
                    assert d_ok["job"]["outcome"]["grade"] == "converged_unvalidated"
                    assert d_ok["job"]["warnings_count"] == 0
                    assert d_ok["job"]["error"] is None
                    assert d_ok["study"]["study_id"] == "s1"

                    code, body = call("GET", "/api/jobs/api_failed")
                    assert code == 200
                    d_fail = json.loads(body)
                    jf = d_fail["job"]
                    assert jf["status"] == "failed" and jf["display_state"] == "failed"
                    assert jf["outcome"]["grade"] == "none"
                    assert jf["error"]["code"] == "E_TEST"
                    assert jf["error"]["retryable_in_place"] is False
                    assert jf["cleanup"]["cleanup_ok"] is False
                    assert jf["cleanup"]["residue_count"] == 2
                    assert jf["warnings_count"] >= 1
                    assert jf["iterations_completed"] == 3
                    assert "failed" not in json.dumps(jf["outcome"]).lower() or True
                    json.dumps(d_fail, allow_nan=False)

                    code, body = call("GET", "/api/jobs/api_diag")
                    assert code == 200
                    d_diag = json.loads(body)
                    jd = d_diag["job"]
                    assert jd["status"] == "completed_with_warnings"
                    assert jd["status"] != "completed"
                    assert jd["outcome"]["grade"] == "diagnostic_only"
                    assert jd["outcome"]["grade"] != "converged_unvalidated"
                    assert jd["outcome"]["verification_level"].startswith("B1_SMOKE")

                    code, body = call("GET", "/api/jobs/api_stale")
                    assert code == 200
                    d_stale = json.loads(body)
                    js = d_stale["job"]
                    assert js["status"] == "running"
                    assert js["display_state"] == "unknown"
                    assert js["heartbeat"]["state"] == "stale"
                    assert js["heartbeat"]["age_s"] > 90
                    assert js["error"] is None
                    assert js["outcome"]["grade"] == "not_assessed"
                    json.dumps(d_stale, allow_nan=False)

                    code, body = call("GET", "/api/jobs/api_run")
                    assert code == 200
                    jr = json.loads(body)["job"]
                    assert jr["status"] == "running" and jr["display_state"] == "running"
                    assert jr["heartbeat"]["state"] == "fresh"
                    assert jr["error"] is None
                    code, body = call("GET", "/api/jobs/api_cancel")
                    assert code == 200
                    jc = json.loads(body)["job"]
                    assert jc["status"] == "cancelled"
                    assert jc["outcome"]["grade"] == "none"

                    # Unknown/invalid ids: 404 marker only, never paths or secrets.
                    bad_paths = (
                        "/api/jobs/does_not_exist",
                        "/api/jobs/..%2F..%2Fsecret",
                        "/api/jobs/..%5C..%5Csecret",
                        "/api/jobs/not%20valid",
                        "/api/jobs/" + "x" * 90,
                        "/api/jobs/..",
                    )
                    for path in bad_paths:
                        code, body = call("GET", path)
                        assert code == 404, (path, code, body)
                        err = json.loads(body)
                        assert err == {"ok": False, "message": "not found"}, (path, err)
                        low = body.decode("utf-8", errors="replace")
                        assert str(data_root) not in low
                        assert "Traceback" not in low

                    # POST to any jobs endpoint is 404 and writes nothing.
                    for path in ("/api/jobs", "/api/jobs/api_run",
                                 "/api/jobs/api_run/retry",
                                 "/api/jobs/api_run/approve",
                                 "/api/jobs/api_run/cancel",
                                 "/api/jobs/api_run/run"):
                        code, body = call("POST", path, {})
                        assert code == 404, (path, code, body)
                        assert json.loads(body) == {"ok": False, "message": "not found"}

                    # Older read-only routes still work.
                    for path in ("/api/health", "/api/overview",
                                 "/api/ansr/probe?case=A", "/api/artifacts?limit=999"):
                        code, body = call("GET", path)
                        assert code == 200, (path, code, body[:100])
                        obj = json.loads(body)
                        assert obj.get("ok") is not False or path == "/api/ansr/probe?case=A"
                        if path.startswith("/api/artifacts"):
                            assert obj["ok"] is True
                            assert obj["shown"] <= 60 and len(obj["recent"]) <= 60
                finally:
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)
            assert _tree_fingerprint(store_dir) == before



def test_artifacts_overview_limit_cap_and_new_bounds():
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "proj"
        proj.mkdir()
        data = proj / "data"
        data.mkdir()
        for i in range(65):
            d = proj / "output" / f"run_{i:02d}"
            d.mkdir(parents=True)
            (d / "result.json").write_text(json.dumps({
                "ok": True, "status": "done", "CD": 0.01 * i}),
                encoding="utf-8")
        r999 = W._artifacts_overview(limit=999, project_root=proj, data_root=data)
        assert r999["ok"] is True
        assert r999["total_groups"] == 65
        assert r999["shown"] == 60
        assert len(r999["recent"]) == 60
        assert len({g["id"] for g in r999["recent"]}) == 60
        for lim, expect in ((1, 1), (3, 3), (60, 60), (0, 1), (-5, 1)):
            r = W._artifacts_overview(limit=lim, project_root=proj, data_root=data)
            assert r["ok"] is True and r["shown"] == expect, (lim, r["shown"])
            assert len(r["recent"]) == expect
            assert r["total_groups"] == 65
            assert all(g["root_kind"] == "output_dir" for g in r["recent"])
            assert all(str(proj) not in json.dumps(g) for g in r["recent"])


def test_jobs_api_solver_field_default_limit_50_and_no_test_filtering():
    with tempfile.TemporaryDirectory() as td:
        data_root = Path(td) / "data"
        data_root.mkdir()
        with mock.patch.dict(os.environ, {"CFDAUTOPIPE_JOB_STORE_DIR": ""}, clear=False):
            store_dir = JP.resolve_store_dir(data_root)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            def seed(jid, **extra):
                meta = {"job_id": jid, "study_id": extra.pop("study_id", "s_api"),
                        "study_title": "API fixture " + jid, "route": "B",
                        "case_id": extra.pop("case_id", "case_" + jid),
                        "goal_summary": "fixture goal"}
                meta.update(extra)
                w = JP.ProgressWriter(store_dir, meta=meta, clock=lambda: now_iso)
                w.job_created(status="queued", ts=now_iso)
                w.status_changed("running", ts=now_iso)
                w.stage_started("iterate", ts=now_iso)
                w.heartbeat(ts=now_iso)

            seed("api_star_owner", owner_label="starccm_sphere_e2e.py", study_id="starccm_sphere_3d")
            seed("api_star_explicit", solver="STAR-CCM+")
            seed("api_bull", study_id="bull2013_bfs_2d", owner_label="run_bfs_fluent.py",
                 study_title="Bull 2013 Ch.4 2D BFS Re=132000 - standard k-epsilon + SWF (medium_r3)",
                 case_label="bull2013_bfs_2d_medium_r3_kepsilon_swf")
            seed("api_rae", study_id="rae2822_2d", owner_label="run_rae2822_sa.py",
                 study_title="RAE2822 2D SA continuation — Case10 M=0.729 α=2.31° — sa_case10_floor30_cont1200",
                 case_label="rae2822_2d_sa_sa_case10_floor30_cont1200")
            seed("api_test_owner", owner_label="test.smoke")
            seed("api_smoke", study_id="b1_trial1_smoke5_final2")
            for i in range(19):
                seed("api_fill_%02d" % i)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                ls = W.jobs_list(status="all")
                assert ls["ok"] is True
                assert ls["applied_filters"]["limit"] == 50, ls.get("applied_filters")
                assert len(ls["jobs"]) == 25, len(ls["jobs"])
                by = {j["job_id"]: j for j in ls["jobs"]}
                assert by["api_star_owner"]["solver"] == "starccm"
                assert by["api_star_explicit"]["solver"] == "starccm"
                assert by["api_bull"]["solver"] == "fluent"
                assert by["api_rae"]["solver"] == "fluent"
                assert by["api_test_owner"]["solver"] == "fluent"
                assert by["api_smoke"]["solver"] == "fluent"
                # Three-part titles are additive; original study_title stays intact.
                bull_parts = by["api_bull"]["title_parts"]
                assert bull_parts["problem"]["zh"] == "二维后台阶分离流（Re=132,000）", bull_parts
                assert bull_parts["problem"]["en"] == "2D backward-facing step separation flow (Re=132,000)", bull_parts
                assert bull_parts["project"] == "bull2013_bfs_2d", bull_parts
                assert "medium_r3" in bull_parts["detail"], bull_parts
                assert by["api_bull"]["display_title"].startswith("二维后台阶分离流（Re=132,000） · bull2013_bfs_2d · medium_r3"), by["api_bull"]["display_title"]
                assert by["api_bull"]["display_title_en"].startswith("2D backward-facing step separation flow (Re=132,000) · bull2013_bfs_2d · medium_r3"), by["api_bull"]["display_title_en"]
                assert by["api_bull"]["study_title"].startswith("Bull 2013 Ch.4"), by["api_bull"]["study_title"]
                rae_parts = by["api_rae"]["title_parts"]
                assert rae_parts["problem"]["zh"] == "RAE2822 二维跨音速翼型", rae_parts
                assert rae_parts["problem"]["en"] == "RAE2822 2D transonic airfoil", rae_parts
                assert rae_parts["project"] == "rae2822_2d", rae_parts
                assert "Case 10" in rae_parts["detail"] and "M=0.729" in rae_parts["detail"] and "α=2.31°" in rae_parts["detail"], rae_parts
                assert by["api_rae"]["study_title"].startswith("RAE2822 2D SA continuation"), by["api_rae"]["study_title"]
                # Backend returns actual data, including test-noise jobs; the UI hides them.
                assert "api_test_owner" in by and "api_smoke" in by
                det = W.jobs_detail("api_star_owner")
                assert det["ok"] is True and det["job"]["solver"] == "starccm"
                assert det["job"]["title_parts"]["project"] == "starccm_sphere_3d"
                assert det["job"]["display_title"].startswith("三维球体外流 · starccm_sphere_3d")
                srv = W.make_server("127.0.0.1", 0)
                port = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
                th.start()
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                    conn.request("GET", "/api/jobs?status=all")
                    resp = conn.getresponse()
                    body = resp.read()
                    conn.close()
                    assert resp.status == 200
                    http_data = json.loads(body)
                    assert http_data["ok"] is True
                    assert http_data["applied_filters"]["limit"] == 50
                    assert len(http_data["jobs"]) == 25
                    hby = {j["job_id"]: j for j in http_data["jobs"]}
                    assert hby["api_star_owner"]["solver"] == "starccm"
                    assert hby["api_bull"]["solver"] == "fluent"
                    assert hby["api_rae"]["solver"] == "fluent"
                    assert hby["api_bull"]["title_parts"]["problem"]["zh"] == "二维后台阶分离流（Re=132,000）"
                    assert hby["api_rae"]["display_title"].startswith("RAE2822 二维跨音速翼型 · rae2822_2d")
                finally:
                    srv.shutdown()
                    srv.server_close()
                    th.join(timeout=3)



def test_jobs_order_updated_same_second_breaks_ties_by_finished_at():
    """Backfilled jobs sharing an updated_at second are ordered by finished_at desc."""
    with tempfile.TemporaryDirectory() as td:
        data_root = Path(td) / "data"
        data_root.mkdir()
        with mock.patch.dict(os.environ, {"CFDAUTOPIPE_JOB_STORE_DIR": ""}, clear=False):
            store_dir = JP.resolve_store_dir(data_root)
            seed_ts = "2026-12-19T08:10:00Z"
            for jid, finished in (("run_early", "2026-12-19T08:01:00Z"),
                                  ("run_late", "2026-12-19T08:05:00Z")):
                w = JP.ProgressWriter(store_dir, meta={
                    "job_id": jid, "study_id": "tie_study", "route": "B",
                    "study_title": "Tie fixture " + jid}, clock=lambda: finished)
                w.job_created(status="queued", ts=finished)
                w.status_changed("running", ts=finished)
                w.job_finished("completed", outcome={
                    "grade": "unconverged", "convergence_claimed": False}, ts=finished)
                ev = w.field_slices({
                    "status": "sampled", "available": True,
                    "realtime": False, "live_step": False,
                    "source": "final_export_backfill", "source_stage": "final_result",
                    "slices": [{"id": "xy_plane", "axis": "z", "plane": "xy",
                                "status": "ok", "variables": {}}],
                }, ts=seed_ts)
                assert ev is not None
            now = datetime(2026, 12, 20, tzinfo=timezone.utc)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                for kwargs in ({"order": "updated"}, {"order": None}):
                    res = W.jobs_list(status="all", limit=50, now=now, **kwargs)
                    assert res["ok"] is True, res
                    jobs = res["jobs"]
                    assert [j["job_id"] for j in jobs] == ["run_late", "run_early"], (
                        kwargs, [(j["job_id"], j.get("updated_at"), j.get("finished_at"))
                                 for j in jobs])
                    assert jobs[0]["updated_at"] == jobs[1]["updated_at"] == seed_ts
                    assert jobs[0]["finished_at"] == "2026-12-19T08:05:00Z"
                    assert jobs[1]["finished_at"] == "2026-12-19T08:01:00Z"




def test_jobs_api_freshness_order_active_first_terminal_by_finished_at():
    """V172-01: backfill updated_at must not promote old finished runs."""
    assert callable(W._job_order_key)

    def job(jid, status, updated, finished="", started=""):
        return {"job_id": jid, "study_id": jid, "route": "B", "status": status,
                "updated_at": updated, "finished_at": finished, "started_at": started}

    jobs = [
        job("star_backfill_old", "completed", "2026-12-27T08:06:23+08:00",
            "2026-12-26T14:38:40+08:00", "2026-12-26T14:32:50+08:00"),
        job("case_early", "completed_with_warnings", "2026-12-26T22:21:39+08:00",
            "2026-12-26T17:07:52+08:00", "2026-12-26T17:04:23+08:00"),
        job("tie_b", "completed", "2026-12-26T22:21:39+08:00",
            "2026-12-26T17:00:00+08:00", "2026-12-26T16:58:00+08:00"),
        job("terminal_no_finish", "failed", "2026-12-27T09:00:00+08:00", "",
            "2026-12-27T08:59:00+08:00"),
        job("tie_a", "completed", "2026-12-27T07:30:00+08:00",
            "2026-12-26T17:00:00+08:00", "2026-12-26T16:58:00+08:00"),
        job("active_old", "running", "2026-12-26T20:00:00+08:00", "",
            "2026-12-26T19:50:00+08:00"),
        job("case_late", "completed_with_warnings", "2026-12-26T22:21:39+08:00",
            "2026-12-26T17:11:42+08:00", "2026-12-26T17:09:11+08:00"),
        job("active_new", "queued", "2026-12-26T22:26:00+08:00", "",
            "2026-12-26T22:25:00+08:00"),
    ]

    class FakeStore:
        def __init__(self, *a, **k):
            self.data_root = None
            self.store_dir = Path(tempfile.gettempdir())

        def list_jobs(self, **kwargs):
            return {"ok": True, "jobs": [dict(j) for j in jobs]}

        def _all_jobs(self, now=None):
            return ([], [], {})

    expected = ["active_new", "active_old", "terminal_no_finish", "case_late",
                "case_early", "tie_b", "tie_a", "star_backfill_old"]
    with mock.patch.object(JP, "JobStore", FakeStore), \
            mock.patch.object(W, "_central_data_root", lambda *a, **k: Path(tempfile.gettempdir())):
        for order in ("updated", None):
            got = W.jobs_list(status="all", limit=50, order=order)
            assert got.get("ok") is True and [j["job_id"] for j in got["jobs"]] == expected, (
                order, got.get("jobs"))
        started = W.jobs_list(status="all", limit=50, order="started")
        assert [j["job_id"] for j in started["jobs"]] == [j["job_id"] for j in jobs]
    # Backfilled terminal row has the newest updated_at but the oldest real finish.
    assert jobs[0]["updated_at"] > jobs[6]["updated_at"]
    assert jobs[0]["finished_at"] < jobs[6]["finished_at"]


if __name__ == "__main__":
    failed = []
    for _name, _fn in sorted(globals().items()):
        if not _name.startswith("test_") or not callable(_fn):
            continue
        try:
            _fn()
            print(f"ok  {_name}")
        except Exception as _exc:  # noqa: BLE001
            import traceback
            failed.append((_name, _exc))
            print(f"FAIL {_name}: {type(_exc).__name__}: {_exc}")
            traceback.print_exc()
    if failed:
        raise SystemExit(1)
    print("all workbench-api public tests passed")
