"""Read-only research/validation asset catalog + `/api/research` contract.

Public-safe shared test: it never asserts private overlay contents or real
private run ids.  A synthetic temporary overlay/data root is used instead.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import job_progress as JP
from cfdautopipe import workbench_api as W
from cfdautopipe.research_catalog import (
    ALLOWED_GRADES,
    ENTRY_FIELDS,
    PAYLOAD_FIELDS,
    list_research,
)


_ABS_PATH_RE = __import__("re").compile(
    r"(?i)(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\[^\\/\s]+\\|file://|(?<![\w:/])/(?:home|Users|root|mnt|tmp|opt|var)/")
_PRIVATE_RUN_IDS = ("run_20261229T191451_vof001", "run_20270101T123035_vof002")
_REQUIRED_IDS = (
    "bull2013_bfs", "naca0012_r2_r3", "rae2822",
    "star_sphere_3d", "star_cylinder_3d", "vof_2d", "star_urans_40s",
)


def _assert_safe(payload):
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    assert not _ABS_PATH_RE.search(raw), _ABS_PATH_RE.search(raw).group(0)
    assert "validation_passed" not in raw
    assert ".venv" not in raw and "aiagent" not in raw
    for rid in _PRIVATE_RUN_IDS:
        assert rid not in raw, rid
    return raw


def test_default_catalog_is_public_safe_and_whitelisted():
    with tempfile.TemporaryDirectory() as td:
        missing = str(Path(td) / "no-overlay.json")
        with mock.patch.dict(os.environ, {"CFDAUTOPIPE_RESEARCH_CATALOG": missing}, clear=False):
            payload = list_research()
    assert set(payload.keys()) == set(PAYLOAD_FIELDS), payload.keys()
    assert payload["ok"] is True and payload["read_only"] is True
    assert payload["schema_version"] == "cfdautopipe.research_catalog.v1"
    assert payload["catalog_source"] == "builtin"
    assert payload["overlay_present"] is False
    assert payload["warnings"] == []
    assert payload["count"] == len(payload["entries"]) >= 6
    ids = [e["id"] for e in payload["entries"]]
    assert len(ids) == len(set(ids))
    assert set(_REQUIRED_IDS) <= set(ids), set(_REQUIRED_IDS) - set(ids)
    assert payload["assets"] == []
    for entry in payload["entries"]:
        assert set(entry.keys()) == set(ENTRY_FIELDS), (entry.get("id"), set(entry) ^ set(ENTRY_FIELDS))
        assert entry["validation_grade"] in ALLOWED_GRADES
        assert entry["validation_grade"] not in ("validation_passed", "passed", "validated", "verified")
        assert entry["status"] not in ("validation_passed", "passed", "validated", "verified")
        assert entry["title"]["zh"].strip() and entry["title"]["en"].strip()
        assert entry["summary"]["zh"].strip() and entry["summary"]["en"].strip()
        assert entry["limitations"], entry["id"]
        for lim in entry["limitations"]:
            assert lim["zh"].strip() and lim["en"].strip()
        assert entry["linked_job_ids"] == [] and entry["linked_jobs"] == []
        assert entry["report_links"] == [] and entry["artifacts"] == []
        assert entry["evidence_dates"] and all(len(d) == 10 and d[4] == "-" for d in entry["evidence_dates"])
        assert entry["field_slice_coverage"]["status"] in (
            "not_recorded", "sampled", "partial", "not_sampled", "unknown")
        assert entry["field_slice_coverage"]["sampled_job_ids"] == []
    vof = next(e for e in payload["entries"] if e["id"] == "vof_2d")
    assert vof["field_slice_coverage"]["status"] == "not_recorded"
    bull = next(e for e in payload["entries"] if e["id"] == "bull2013_bfs")
    assert bull["validation_grade"] == "not_signoff_gci"
    assert "not" in bull["validation_grade"] or bull["validation_grade"] == "diagnostic_only"
    _assert_safe(payload)


def test_overlay_is_whitelisted_sanitized_and_can_be_empty():
    with tempfile.TemporaryDirectory() as td:
        overlay_path = Path(td) / "overlay.json"
        overlay = {
            "replace_defaults": False,
            "entries": [
                {
                    "id": "vof_2d",
                    "validation_grade": "validation_passed",
                    "status": "validation_passed",
                    "linked_job_ids": ["qa_job_1", "../evil", "C:\\x", "qa_job_1", "qa_job_2"],
                    "report_links": [
                        {"name": "data/scratch/ok.md", "label": {"zh": "相对报告", "en": "Relative report"},
                         "description": {"zh": "见 E:/qa/private/x.log", "en": "see /home/user/secret"}},
                        {"name": "C:/abs/x.md"},
                        {"name": "/etc/passwd"},
                        {"name": "data/../secret.txt"},
                        {"name": "other/not-allowed.md"},
                        {"name": "docs/ok.md"},
                    ],
                    "artifacts": [
                        {"name": "data/scratch/ok.png", "kind": "figure", "date": "2027-01-01",
                         "description": {"zh": "真实终态图", "en": "real terminal figure"}},
                        {"name": "E:/abs/leak.png", "kind": "figure"},
                        {"name": "knowledge/ok.yaml", "kind": "not_a_kind"},
                    ],
                    "field_slice_coverage": {
                        "status": "sampled", "sampled_job_ids": ["qa_job_1", "../evil"],
                        "note": {"zh": "仅目录记录", "en": "catalog record only"},
                    },
                    "secret": "DO_NOT_LEAK",
                    "unknown_field": "DO_NOT_LEAK_EITHER",
                },
                {
                    "id": "qa_custom",
                    "title": {"zh": "临时研究条目", "en": "Temporary study entry"},
                    "summary": {"zh": "仅测试", "en": "Test only"},
                    "limitations": [{"zh": "非验证级", "en": "Not validation-grade"}],
                    "validation_grade": "diagnostic_only",
                    "status": "qa_fixture",
                    "evidence_dates": ["2027-01-02", "not-a-date"],
                    "linked_job_ids": ["qa_job_1"],
                },
            ],
        }
        overlay_path.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
        payload = list_research(catalog_path=overlay_path, available_job_ids={"qa_job_1"})
    assert payload["ok"] is True and payload["overlay_present"] is True
    assert payload["catalog_source"] == "builtin+overlay"
    assert payload["count"] == len(payload["entries"]) >= 7
    vof = next(e for e in payload["entries"] if e["id"] == "vof_2d")
    assert vof["validation_grade"] == "not_validated"
    assert vof["status"] == "unclassified"
    assert "secret" not in vof and "unknown_field" not in vof
    assert vof["linked_job_ids"] == ["qa_job_1", "qa_job_2"]
    assert vof["linked_jobs"] == [
        {"job_id": "qa_job_1", "available": True},
        {"job_id": "qa_job_2", "available": False},
    ]
    assert [r["name"] for r in vof["report_links"]] == ["data/scratch/ok.md", "docs/ok.md"]
    assert [a["name"] for a in vof["artifacts"]] == ["data/scratch/ok.png", "knowledge/ok.yaml"]
    assert vof["artifacts"][1]["kind"] == "other"
    assert vof["field_slice_coverage"]["status"] == "sampled"
    assert vof["field_slice_coverage"]["sampled_job_ids"] == ["qa_job_1"]
    assert payload["warnings"]
    assert any(w.startswith("grade_rejected:vof_2d") for w in payload["warnings"])
    assert any(w.startswith("status_rejected:vof_2d") for w in payload["warnings"])
    assert any(w.startswith("report_path_rejected:vof_2d") for w in payload["warnings"])
    assert any(w.startswith("artifact_path_rejected:vof_2d") for w in payload["warnings"])
    custom = next(e for e in payload["entries"] if e["id"] == "qa_custom")
    assert custom["evidence_dates"] == ["2027-01-02"]
    assets = payload["assets"]
    names = [a["name"] for a in assets]
    assert len(names) == len(set(names))
    assert set(names) == {"data/scratch/ok.md", "docs/ok.md", "data/scratch/ok.png", "knowledge/ok.yaml"}
    for asset in assets:
        assert set(asset.keys()) == {
            "entry_id", "study_id", "name", "kind", "date", "description", "label", "available"}
    raw = _assert_safe(payload)
    assert "DO_NOT_LEAK" not in raw
    assert "E:/qa/private" not in raw and "/home/user/secret" not in raw

    with tempfile.TemporaryDirectory() as td:
        empty_path = Path(td) / "empty.json"
        empty_path.write_text(json.dumps({"replace_defaults": True, "entries": []}), encoding="utf-8")
        empty = list_research(catalog_path=empty_path)
    assert empty["ok"] is True and empty["overlay_present"] is True
    assert empty["count"] == 0 and empty["entries"] == [] and empty["assets"] == []


def test_research_archive_marks_real_job_links_available():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data = td / "data"
        store = data / "job_progress"
        store.mkdir(parents=True)
        meta = {
            "job_id": "qa_job_1", "study_id": "qa_study", "study_title": "QA research fixture",
            "route": "B", "case_id": "qa_case", "goal_summary": "Synthetic read-only link test",
            "owner_label": "qa",
        }
        writer = JP.ProgressWriter(store, meta=meta)
        assert not writer.errors, writer.errors
        writer.job_created(status="queued", ts=datetime.now(timezone.utc).isoformat())
        overlay = td / "overlay.json"
        overlay.write_text(json.dumps({"entries": [{
            "id": "vof_2d", "linked_job_ids": ["qa_job_1", "qa_missing"],
            "field_slice_coverage": {"status": "sampled", "sampled_job_ids": ["qa_job_1"]},
        }]}), encoding="utf-8")
        result = W.research_archive(data_root=data, catalog_path=overlay)
        assert result["ok"] is True
        vof = next(e for e in result["entries"] if e["id"] == "vof_2d")
        assert vof["linked_jobs"] == [
            {"job_id": "qa_job_1", "available": True},
            {"job_id": "qa_missing", "available": False},
        ]
        other = W.research_archive(data_root=td / "empty-data", catalog_path=overlay)
        ovof = next(e for e in other["entries"] if e["id"] == "vof_2d")
        assert all(j["available"] is False for j in ovof["linked_jobs"])
        _assert_safe(result)


def test_http_research_endpoint_is_read_only_and_ignores_query_paths():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data = td / "data"
        store = data / "job_progress"
        store.mkdir(parents=True)
        meta = {
            "job_id": "qa_job_1", "study_id": "qa_study", "study_title": "QA research fixture",
            "route": "B", "case_id": "qa_case", "goal_summary": "Synthetic read-only link test",
            "owner_label": "qa",
        }
        writer = JP.ProgressWriter(store, meta=meta)
        assert not writer.errors, writer.errors
        writer.job_created(status="queued", ts=datetime.now(timezone.utc).isoformat())
        overlay = td / "overlay.json"
        overlay.write_text(json.dumps({"entries": [{
            "id": "vof_2d", "linked_job_ids": ["qa_job_1"],
        }]}), encoding="utf-8")
        env = {"CFDAUTOPIPE_RESEARCH_CATALOG": str(overlay)}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(W, "_central_data_root", lambda *a, **k: data):
            srv = W.make_server("127.0.0.1", 0)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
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
                    data_bytes = resp.read()
                    conn.close()
                    return resp.status, data_bytes

                code, body = call("GET", "/api/research")
                assert code == 200, code
                payload = json.loads(body)
                assert payload["ok"] is True and payload["read_only"] is True
                vof = next(e for e in payload["entries"] if e["id"] == "vof_2d")
                assert vof["linked_jobs"] == [{"job_id": "qa_job_1", "available": True}]
                _assert_safe(payload)
                # Query parameters never select a catalog/file.
                code2, body2 = call("GET", "/api/research?catalog=E:/qa/private/x.json&path=../../secret")
                assert code2 == 200 and json.loads(body2) == payload
                code3, _ = call("POST", "/api/research", {"path": "E:/qa/private/x.json"})
                assert code3 == 404, code3
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)


def test_unavailable_payload_is_explicit_and_path_free():
    from cfdautopipe.research_catalog import empty_research_payload

    payload = empty_research_payload("research catalog is temporarily unavailable")
    assert payload["ok"] is False and payload["read_only"] is True
    assert payload["entries"] == [] and payload["assets"] == [] and payload["count"] == 0
    assert "message" in payload
    _assert_safe(payload)


if __name__ == "__main__":
    import traceback

    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception:  # noqa: BLE001
                failures += 1
                print("FAIL", name)
                traceback.print_exc()
            else:
                print("ok  ", name)
    raise SystemExit(1 if failures else 0)
