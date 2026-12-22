"""Pure tests for the WebUI result-delivery helpers (no NiceGUI/browser)."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.projects import read_run_json, update_run_json, write_run_json
from webui.run_view import report_url, summarize_run


def test_update_run_json_merges_status_and_result():
    with tempfile.TemporaryDirectory() as td:
        run = Path(td) / "runs" / "20261101-120000_1"
        write_run_json(run, status="done", pid=7, exit_code=0)
        update_run_json(run, result={"CL": 0.45, "CD": 0.0146})
        data = read_run_json(run)
        assert data["status"] == "done" and data["pid"] == 7
        assert data["result"]["CL"] == 0.45
        assert not list(run.glob("run.json.part"))


def test_summarize_new_run_and_ld():
    with tempfile.TemporaryDirectory() as td:
        run = Path(td) / "runs" / "r1"
        write_run_json(run, status="done", out_dir=str(run))
        update_run_json(run, result={
            "CL": 0.45, "CD": 0.015, "converged": False,
            "iterations": 1500, "max_iterations": 1500,
            "forces_complete": True})
        s = summarize_run(run)
        assert s["CL"] == 0.45 and s["CD"] == 0.015
        assert abs(s["LD"] - 30.0) < 1e-9
        assert s["converged"] is False and s["status"] == "done"


def test_summarize_legacy_result_file_and_report():
    with tempfile.TemporaryDirectory() as td:
        run = Path(td) / "runs" / "r2"
        run.mkdir(parents=True)
        docx = run / "case_report.docx"
        docx.write_bytes(b"x")
        (run / "case.result.json").write_text(json.dumps({
            "CL": 0.2, "CD": 0.0, "forces_complete": True,
            "files": [str(docx)],
        }), encoding="utf-8")
        s = summarize_run(run)
        assert s["CL"] == 0.2 and s["CD"] == 0.0
        assert s["LD"] is None
        assert s["report_path"] == str(docx) and s["report_available"]
        assert s["report_scope"] == "run"


def test_summarize_missing_is_empty_not_raising():
    with tempfile.TemporaryDirectory() as td:
        s = summarize_run(Path(td) / "nope")
        assert s["CL"] is None and s["report_path"] == ""


def test_report_url_only_inside_projects():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "projects"
        proj = root / "demo"
        proj.mkdir(parents=True)
        report = proj / "reports" / "final report.docx"
        report.parent.mkdir()
        report.write_bytes(b"x")
        url = report_url(report, root)
        assert url.startswith("/runs/demo/reports/") and " " not in url
        assert report_url(Path(td) / "outside.docx", root) == ""
        assert report_url(root / "demo" / "missing.docx", root) == ""


if __name__ == "__main__":
    test_update_run_json_merges_status_and_result()
    test_summarize_new_run_and_ld()
    test_summarize_legacy_result_file_and_report()
    test_summarize_missing_is_empty_not_raising()
    test_report_url_only_inside_projects()
    print("all run-view checks passed (5)")
