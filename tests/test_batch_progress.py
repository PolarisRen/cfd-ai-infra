"""Offline read-only batch progress protocol tests (MCP + API + core).

Run: python tests/test_batch_progress.py

No Fluent/MPI/subprocess: only temporary batch record/state files and the
local read-only JSON bridge. Verifies empty state, planned/running/degraded
projection, count semantics, path/message/approver redaction, 404/503
degradation, GET-only requests (POST never writes), and MCP tool output.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import batch_progress as BP  # noqa: E402
from cfdautopipe import batch_run as BR  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402

SECRET_DIR = "E:/qa_private/secret_batch_dir"
SECRET_MESSAGE = "PRIVATE_BATCH_MESSAGE E:/qa_private/run.log"
SECRET_APPROVER = "PRIVATE_APPROVER_NAME"


def _write_case_yaml(td: Path, name: str) -> Path:
    y = td / f"{name}.yaml"
    y.write_text("\n".join([
        f"name: {name}", "dimension: 2d", "mesh_mode: manual",
        "case_file: mesh.cas.h5", "geometry:", "  file: ''", "  units: m",
        "  reference_length: 1.0", "boundary:", "  boundaries:",
        "    farfield:", "      type: pressure-far-field", "      mach: 0.1",
        "    wall:", "      type: wall", "results:", "  forces: [wall]",
        "report:", "  auto: false", "  format: md",
        f"output_dir: runs/{name}", "solve:", "  max_iterations: 5",
    ]) + "\n", encoding="utf-8")
    return y


def _real_record(td: Path, names=("c1", "c2")) -> tuple[Path, dict]:
    data = td / "src"
    data.mkdir(parents=True, exist_ok=True)
    (data / "mesh.cas.h5").write_bytes(b"fake-mesh-bytes-v1")
    cases = []
    for name in names:
        _write_case_yaml(data, name)
        cases.append({"case_id": name, "yaml": f"{name}.yaml",
                      "expected_outputs": ["CL", "CD"]})
    manifest = data / "manifest.json"
    manifest.write_text(json.dumps({"title": "readonly batch", "cases": cases}),
                        encoding="utf-8")
    rec = BR.build_batch_record(manifest)
    rp = td / "batches" / "demo.batch.json"
    rp.parent.mkdir(parents=True, exist_ok=True)
    BR.write_batch_record(rec, rp)
    return rp, rec


def _state_for(rec: dict) -> dict:
    return {
        "kind": BR.BATCH_STATE_KIND,
        "schema_version": BR.BATCH_SCHEMA_VERSION,
        "batch_id": rec["batch_id"],
        "record_path": SECRET_DIR + "/demo.batch.json",
        "created_at": "2026-12-23T10:00:00+08:00",
        "started_at": "2026-12-23T10:00:05+08:00",
        "finished_at": None,
        "updated_at": "2026-12-23T10:02:00+08:00",
        "status": "running",
        "ok": False,
        "executed": True,
        "case_total": 4,
        "approval": {"required": True, "approved": True, "approved_by": SECRET_APPROVER,
                     "approval_file": SECRET_DIR + "/approval.json"},
        "job_store": SECRET_DIR + "/jobs",
        "cases": [
            {"case_index": 1, "case_id": "c1", "name": "case one", "status": "completed",
             "success": True, "resumed": False, "elapsed_s": 1.5,
             "message": SECRET_MESSAGE, "output_dir": SECRET_DIR + "/c1",
             "marker_path": SECRET_DIR + "/c1/.done.json"},
            {"case_index": 2, "case_id": "c2", "name": "case two", "status": "skipped_completed",
             "success": True, "resumed": True, "elapsed_s": 0.2,
             "message": SECRET_MESSAGE, "output_dir": SECRET_DIR + "/c2"},
            {"case_index": 3, "case_id": "c3", "name": "C:/secret/case name", "status": "failed",
             "success": False, "resumed": False, "elapsed_s": 0.5,
             "message": SECRET_MESSAGE, "output_dir": SECRET_DIR + "/c3"},
            {"case_index": 4, "case_id": "c4", "name": "case four", "status": "running",
             "success": None, "resumed": False, "message": None,
             "output_dir": SECRET_DIR + "/c4"},
        ],
    }


def test_empty_store_and_missing_root_are_clean():
    with tempfile.TemporaryDirectory() as td:
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False):
            empty = BP.list_batches(data_root=td, use_env=False)
            assert empty["ok"] is True and empty["read_only"] is True
            assert empty["batches"] == [] and empty["total"] == 0
            missing = BP.list_batches(data_root=Path(td) / "nope", use_env=False)
            assert missing["ok"] is True and missing["batches"] == []
            assert BP.batch_detail("batch-missing", data_root=td, use_env=False) == {
                "ok": False, "read_only": True, "not_found": True, "message": "not found"}


def test_planned_record_from_batch_run_is_projected_without_paths():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rp, rec = _real_record(td, names=("c1",))
        data_root = td
        before = {p.relative_to(td).as_posix(): p.read_bytes()
                  for p in td.rglob("*") if p.is_file()}
        result = BP.list_batches(data_root=data_root, use_env=False)
        after = {p.relative_to(td).as_posix(): p.read_bytes()
                 for p in td.rglob("*") if p.is_file()}
        assert before == after, "read-only projection must not modify files"
        assert result["ok"] is True and result["total"] == 1
        b = result["batches"][0]
        assert b["batch_id"] == rec["batch_id"]
        assert b["status"] == "planned" and b["degraded"] is False
        assert b["approval_required"] is True and b["approved"] is False
        assert b["total"] == 1 and b["completed"] == 0
        assert b["pending_approval"] == 1 and b["progress_pct"] == 0.0
        assert b["current"] is None
        raw = json.dumps(result, ensure_ascii=False)
        assert str(td) not in raw and SECRET_DIR not in raw
        assert "demo.batch.json" not in raw and "record_path" not in raw
        assert not any(isinstance(v, str) and ("/" in v or "\\" in v)
                       for v in [b.get("updated_at"), b.get("started_at")])


def test_running_state_counts_current_and_redaction():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rp, rec = _real_record(td)
        state = _state_for(rec)
        sp = BR.default_state_path(rp)
        sp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False):
            detail = BP.batch_detail(rec["batch_id"], data_root=td, use_env=False)
        assert detail["ok"] is True and detail["read_only"] is True
        b = detail["batch"]
        assert b["status"] == "running" and b["degraded"] is False
        assert b["approved"] is True and b["pending_approval"] == 0
        assert (b["total"], b["completed"], b["failed"], b["skipped"],
                b["running"], b["pending"]) == (4, 2, 1, 1, 1, 0)
        assert b["progress_pct"] == 50.0
        assert b["current"] == {"case_index": 4, "case_id": "c4",
                                "name": "case four", "status": "running"}
        assert b["updated_at"] == "2026-12-23T10:02:00+08:00"
        assert b["cases"][2]["name"].startswith("[hidden]")
        assert "secret" not in b["cases"][2]["name"]
        raw = json.dumps(detail, ensure_ascii=False)
        for secret in (str(td), SECRET_DIR, SECRET_MESSAGE, SECRET_APPROVER,
                       "output_dir", "marker_path", "approval_by", "approved_by",
                       "message", "record_path", "job_store", "demo.batch.json"):
            assert secret not in raw, secret
        assert '"name": "case one"' in raw and '"name": "case four"' in raw
        # List is sorted by updated_at and honors bounded limit.
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False):
            listed = BP.list_batches(limit=1, data_root=td, use_env=False)
        assert listed["total"] == 1 and len(listed["batches"]) == 1
        assert listed["has_more"] is False and listed["limit"] == 1


def test_corrupt_state_degrades_without_leaking_paths_and_bad_ids_404():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rp, rec = _real_record(td)
        sp = BR.default_state_path(rp)
        sp.write_text("{not-json " + SECRET_MESSAGE, encoding="utf-8")
        listed = BP.list_batches(data_root=td, use_env=False)
        assert listed["ok"] is True and listed["total"] == 1
        assert listed["warnings"] == ["unreadable_state_files_skipped"]
        b = listed["batches"][0]
        assert b["batch_id"] == rec["batch_id"] and b["status"] == "unavailable"
        assert b["degraded"] is True and b["error_code"] == "state_unreadable"
        assert b["total"] == 2 and b["cases"] == [] and b["current"] is None
        detail = BP.batch_detail(rec["batch_id"], data_root=td, use_env=False)
        raw = json.dumps(detail, ensure_ascii=False)
        assert "not-json" not in raw and SECRET_MESSAGE not in raw
        assert str(td) not in raw and "Traceback" not in raw
        # A standalone corrupt state file is skipped with a generic warning.
        (td / "batches" / "loose.state.json").write_text("{bad", encoding="utf-8")
        loose = BP.list_batches(data_root=td, use_env=False)
        assert loose["total"] == 1 and loose["warnings"] == ["unreadable_state_files_skipped"]
        for bad in ("../x", "a/b", "x" * 80, "", None, "batch-ok\n"):
            res = BP.batch_detail(bad, data_root=td, use_env=False)
            assert res.get("ok") is False and res.get("not_found") is True, bad


def test_workbench_api_batches_endpoints_are_readonly_and_degrade():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        batches = data_root / "batches"
        batches.mkdir(parents=True)
        rp, rec = _real_record(td)
        # Move the record into the default batch store (<data_root>/batches).
        batches.mkdir(parents=True, exist_ok=True)
        target = batches / "demo.batch.json"
        target.write_bytes(rp.read_bytes())
        rp = target
        # Second, planned record (no state) so list/count/limit can be checked.
        rec2 = BR.build_batch_record(td / "src" / "manifest.json", batch_id="batch-planned-2")
        BR.write_batch_record(rec2, batches / "planned.batch.json")
        sp = BR.default_state_path(rp)
        sp.write_text(json.dumps(_state_for(rec), ensure_ascii=False), encoding="utf-8")
        corrupt = batches / "bad.batch.json"
        until = rec2["batch_id"]
        bad_rec = dict(rec2, batch_id="batch-broken-3")
        # Preserve record integrity fields only loosely: projection only checks kind/id.
        bad_rec.pop("record_sha256", None)
        corrupt.write_text(json.dumps(bad_rec), encoding="utf-8")
        (batches / "bad.batch.state.json").write_text("{broken", encoding="utf-8")
        before = {p.relative_to(data_root).as_posix(): p.read_bytes()
                  for p in data_root.rglob("*") if p.is_file()}
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False), \
                mock.patch.object(W, "_central_data_root", return_value=data_root):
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

                code, body = call("GET", "/api/batches?limit=1")
                assert code == 200, (code, body[:200])
                page = json.loads(body)
                assert page["ok"] is True and page["read_only"] is True
                assert page["schema_version"] == BP.SCHEMA_VERSION
                assert page["total"] == 3 and page["has_more"] is True
                assert len(page["batches"]) == 1 and page["limit"] == 1
                code, body = call("GET", "/api/batches?limit=10")
                assert code == 200
                listed = json.loads(body)
                by_id = {b["batch_id"]: b for b in listed["batches"]}
                assert set(by_id) == {rec["batch_id"], "batch-planned-2", "batch-broken-3"}
                assert by_id[rec["batch_id"]]["status"] == "running"
                assert by_id[rec["batch_id"]]["progress_pct"] == 50.0
                assert by_id["batch-planned-2"]["status"] == "planned"
                assert by_id["batch-planned-2"]["pending_approval"] == 2
                assert by_id["batch-broken-3"]["status"] == "unavailable"
                assert by_id["batch-broken-3"]["degraded"] is True
                low = body.decode("utf-8", errors="replace")
                for secret in (str(td), SECRET_DIR, SECRET_MESSAGE, SECRET_APPROVER,
                               "Traceback", "bad.batch.state.json"):
                    assert secret not in low, secret

                code, body = call("GET", "/api/batches/" + rec["batch_id"])
                assert code == 200
                d = json.loads(body)
                assert d["ok"] is True and d["batch"]["batch_id"] == rec["batch_id"]
                assert d["batch"]["failed"] == 1 and d["batch"]["skipped"] == 1
                code, body = call("GET", "/api/batches/batch-planned-2")
                assert code == 200 and json.loads(body)["batch"]["status"] == "planned"
                for path in ("/api/batches/does_not_exist", "/api/batches/..%2Fsecret",
                             "/api/batches/not%20valid", "/api/batches/" + "x" * 90):
                    code, body = call("GET", path)
                    assert code == 404, (path, code, body)
                    assert json.loads(body) == {"ok": False, "message": "not found"}
                    assert str(data_root) not in body.decode("utf-8", errors="replace")
                for path in ("/api/batches", "/api/batches/" + rec["batch_id"],
                             "/api/batches/" + rec["batch_id"] + "/approve",
                             "/api/batches/" + rec["batch_id"] + "/run",
                             "/api/batches/" + rec["batch_id"] + "/resume"):
                    code, body = call("POST", path, {})
                    assert code == 404, (path, code, body)
                    assert json.loads(body) == {"ok": False, "message": "not found"}
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)
            after = {p.relative_to(data_root).as_posix(): p.read_bytes()
                     for p in data_root.rglob("*") if p.is_file()}
            assert before == after, "API reads and POST rejections must not write"
            assert len(before) == 5

        # Missing store directory => clean empty state; simulated read failure => 503.
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False), \
                mock.patch.object(W, "_central_data_root", return_value=td / "empty"):
            srv = W.make_server("127.0.0.1", 0)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                conn.request("GET", "/api/batches")
                resp = conn.getresponse()
                body = json.loads(resp.read())
                conn.close()
                assert resp.status == 200 and body["ok"] is True and body["batches"] == []
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)
        with mock.patch.dict(os.environ, {BP.STORE_ENV: ""}, clear=False), \
                mock.patch.object(W, "_central_data_root",
                                  side_effect=RuntimeError(SECRET_DIR + " exploded")):
            res = W.batches_list(10)
            assert res["ok"] is False and res["batches"] == []
            assert SECRET_DIR not in json.dumps(res, ensure_ascii=False)
            res2 = W.batches_detail("batch-any")
            assert res2["ok"] is False
            assert SECRET_DIR not in json.dumps(res2, ensure_ascii=False)


def test_mcp_tool_is_readonly_strict_json_and_path_free():
    import cfdautopipe.mcp_server as M
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        rp, rec = _real_record(td)
        BR.default_state_path(rp).write_text(json.dumps(_state_for(rec)), encoding="utf-8")
        with mock.patch.dict(os.environ, {BP.STORE_ENV: str(td / "batches")}, clear=False):
            raw_list = M.get_batch_progress()
            raw_one = M.get_batch_progress(rec["batch_id"])
            raw_missing = M.get_batch_progress("batch-missing")
            raw_bad = M.get_batch_progress("../escape")
        listed = json.loads(raw_list, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        one = json.loads(raw_one)
        assert listed["ok"] is True and listed["read_only"] is True
        assert listed["total"] == 1 and listed["batches"][0]["batch_id"] == rec["batch_id"]
        assert one["ok"] is True and one["batch"]["completed"] == 2
        assert json.loads(raw_missing)["not_found"] is True
        assert json.loads(raw_bad)["not_found"] is True
        raw = raw_list + raw_one + raw_missing + raw_bad
        for secret in (str(td), SECRET_DIR, SECRET_MESSAGE, SECRET_APPROVER,
                       "Traceback", "record_path", "job_store"):
            assert secret not in raw, secret
        # Tool is exposed in the registered surface and never calls batch execution.
        names = {n for n, _d in M.list_registered_tools()}
        assert "get_batch_progress" in names
        src = (ROOT / "cfdautopipe" / "batch_progress.py").read_text(encoding="utf-8")
        for forbidden in ("run_batch_record", "execute_fn", "subprocess", "Popen", "approve=True"):
            assert forbidden not in src, forbidden


def main():
    test_empty_store_and_missing_root_are_clean()
    print("ok  empty/missing batch store is clean")
    test_planned_record_from_batch_run_is_projected_without_paths()
    print("ok  planned batch record projected read-only without paths")
    test_running_state_counts_current_and_redaction()
    print("ok  running state counts/current/redaction")
    test_corrupt_state_degrades_without_leaking_paths_and_bad_ids_404()
    print("ok  corrupt state degrades safely; bad ids are 404")
    test_workbench_api_batches_endpoints_are_readonly_and_degrade()
    print("ok  workbench API batches endpoints read-only + degrade")
    test_mcp_tool_is_readonly_strict_json_and_path_free()
    print("ok  MCP get_batch_progress read-only strict JSON, path-free")
    print("all batch-progress entry tests passed")


if __name__ == "__main__":
    main()
