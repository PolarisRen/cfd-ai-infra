"""Independent offline tests for the on-demand report outer wiring layer.

Covers ``cfdautopipe.report_service.export_report_files``, the opt-in
``report_hook.attach_optional_report(engine=...)`` branch, and the CLI
``report-export`` / ``run --report-engine`` wiring.  All fixtures and outputs
live under ``tempfile.TemporaryDirectory``; no solver/Fluent is launched, no
network is used, and no real data directory is written.

Run: python tests/test_report_wiring.py
"""
import ast
import contextlib
import copy
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from cfdautopipe import cli, report, report_context as RC  # noqa: E402
from cfdautopipe import report_exporters as RE  # noqa: E402
from cfdautopipe import report_hook, report_service as RS  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
import test_report_context as RCF  # noqa: E402  (synthetic fixture builders)
import test_stability as STT  # noqa: E402  (synthetic plan builder)

VALID_CTX_STATUSES = {"PASS", "WARN", "FAIL", "NOT_RUN"}


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _snapshot_file(td, name="c1_result_snapshot.json", *, case_id="c1",
                   alpha=2.0, clean=True):
    """Write a fresh valid v2 snapshot JSON under ``td``; return (path, mapping)."""
    td = Path(td)
    fx = td / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    snap = RCF._v2_snapshot(fx, case_id, alpha, clean=clean)
    path = _write_json(td / name, snap)
    return path, snap


def _pass_fixture(td):
    """Plan + one clean snapshot per plan case + stability result -> context PASS."""
    td = Path(td)
    fx = td / "fx"
    fx.mkdir(parents=True, exist_ok=True)
    plan = STT._build_plan(td / "plan", alphas=(0.0, 2.0, 4.0), deltas=None)
    cids = [c["case_id"] for c in plan["cases"]]
    snaps = [RCF._v2_snapshot(fx, cid, c["conditions"]["alpha_deg"], clean=True)
             for cid, c in zip(cids, plan["cases"])]
    st = RCF._pass_stability(tuple(cids), plan=plan)
    return plan, snaps, st, cids


def _legacy_cfg(td, name="legacyjob"):
    cfg = SimulationConfig.from_dict({"name": name, "output_dir": str(td)})
    cfg.report.auto = True
    cfg.report.format = "md"
    return cfg


def _run_cli(argv):
    """Call cli.main in-process without installing a real logging handler."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch.object(cli, "_setup_logging", lambda verbose: None), \
            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        rc = cli.main(list(argv))
    return rc, stdout.getvalue(), stderr.getvalue()


def _error_codes(errors):
    return [e.get("code") for e in errors if isinstance(e, dict)]


def _assert_ok_summary_shape(summary):
    for key in ("ok", "status", "context_status", "context_hash", "output",
                "output_sha256", "output_bytes", "manifest_path", "manifest",
                "errors", "warnings", "context_errors", "context_warnings"):
        assert key in summary, (key, sorted(summary))
    assert isinstance(summary["errors"], list)
    assert isinstance(summary["warnings"], list)
    assert isinstance(summary["context_errors"], list)
    assert isinstance(summary["context_warnings"], list)
    # Summary must always be strictly JSON-compatible.
    json.dumps(summary, ensure_ascii=False, allow_nan=False)


def test_export_pass_directory_input_manifest_hashes_recompute_and_readonly():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps, st, cids = _pass_fixture(td)
        plan_before, st_before = copy.deepcopy(plan), copy.deepcopy(st)
        snaps_before = copy.deepcopy(snaps)
        run_dir = td / "run"
        run_dir.mkdir()
        snap_files = []
        for i, snap in enumerate(snaps):
            snap_files.append(_write_json(run_dir / f"snap_{i}_result_snapshot.json", snap))
        # Noise files that the directory scan must ignore (and never touch).
        noise = _write_json(run_dir / "notes.json", {"not": "a snapshot"})
        plan_path = _write_json(td / "plan.json", plan)
        st_path = _write_json(td / "stability_result.json", st)
        input_files = snap_files + [noise, plan_path, st_path]
        input_hashes = {p: _sha256(p) for p in input_files}

        out_dir = td / "out"
        summary = RS.export_report_files(
            str(run_dir), plan=str(plan_path), stability_result=str(st_path),
            output_dir=str(out_dir))
        _assert_ok_summary_shape(summary)
        assert summary["ok"] is True, summary
        assert summary["status"] == "completed", summary["status"]
        assert summary["context_status"] == "PASS", (
            summary["context_status"], summary["context_errors"])
        assert summary["errors"] == [] and summary["warnings"] == []
        assert summary["context_errors"] == [] and summary["context_warnings"] == []
        assert re.fullmatch(r"[0-9a-f]{64}", summary["context_hash"] or "")

        out = Path(summary["output"])
        man_path = Path(summary["manifest_path"])
        assert out.parent == out_dir and out.is_file()
        assert re.fullmatch(r"^[^/\\]+_report_\d{8}T\d{6}Z\.md$", out.name), out.name
        stamp_text = re.search(r"_report_(\d{8}T\d{6}Z)\.md$", out.name).group(1)
        stamp = datetime.strptime(stamp_text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        now_utc = datetime.now(timezone.utc)
        assert abs((now_utc - stamp).total_seconds()) < 120, (stamp, now_utc)
        assert man_path == out.with_name(out.stem + ".manifest.json")
        assert man_path.is_file()
        assert sorted(p.name for p in out_dir.iterdir()) == sorted([out.name, man_path.name])

        data = out.read_bytes()
        assert summary["output_sha256"] == hashlib.sha256(data).hexdigest()
        assert summary["output_bytes"] == len(data) == out.stat().st_size
        assert hashlib.sha256(data).hexdigest() == summary["manifest"]["output_sha256"]

        disk_manifest = json.loads(man_path.read_text(encoding="utf-8"))
        assert disk_manifest == summary["manifest"]
        man = summary["manifest"]
        assert man["ok"] is True and man["status"] == "completed"
        assert man["quality_status"] == "PASS"
        assert man["manifest_written"] is True and man["manifest_path"] == str(man_path)
        assert man["output"]["path"] == str(out)
        assert man["output_bytes"] == summary["output_bytes"]
        assert man["output_sha256"] == summary["output_sha256"]
        assert man["context_hash"] == summary["context_hash"]
        assert man["context_hash_matches"] is True
        assert man["read_only_inputs"] is True
        assert man["solver_state_modified"] is False and man["context_modified"] is False
        generated = datetime.fromisoformat(man["generated_at"].replace("Z", "+00:00"))
        assert abs((now_utc - generated).total_seconds()) < 120, man["generated_at"]
        assert len(man["snapshot_hashes"]) == len(cids) == 3
        # Context hash is independently recomputable from the same inputs.
        rebuilt = RC.build_report_context(
            [str(p) for p in snap_files], plan=str(plan_path),
            stability_result=str(st_path), generated_at="2001-02-03T04:05:06Z")
        assert rebuilt["status"] == "PASS"
        assert RC.compute_context_hash(rebuilt) == summary["context_hash"]
        # Input files (snapshots, noise, plan, stability) are byte-identical.
        for p, h in input_hashes.items():
            assert _sha256(p) == h, p

        # Second export in the same output_dir creates fresh output+manifest
        # and leaves the first pair byte-identical.
        first_out_bytes, first_man_bytes = out.read_bytes(), man_path.read_bytes()
        summary2 = RS.export_report_files(
            str(run_dir), plan=str(plan_path), stability_result=str(st_path),
            output_dir=str(out_dir))
        _assert_ok_summary_shape(summary2)
        assert summary2["ok"] is True and summary2["context_status"] == "PASS"
        out2, man2 = Path(summary2["output"]), Path(summary2["manifest_path"])
        assert out2 != out and man2 != man_path and out2.is_file() and man2.is_file()
        assert re.fullmatch(r"^[^/\\]+_report_\d{8}T\d{6}Z(?:_\d+)?\.md$", out2.name)
        assert man2 == out2.with_name(out2.stem + ".manifest.json")
        assert out.read_bytes() == first_out_bytes
        assert man_path.read_bytes() == first_man_bytes
        assert len(list(out_dir.iterdir())) == 4
        assert summary2["context_hash"] == summary["context_hash"]

        # Mapping inputs (list of snapshot mappings + mapping plan/stability)
        # via the export_report alias; caller objects stay untouched.
        map_out = td / "mapping_out"
        summary3 = RS.export_report(
            snaps, plan=plan, stability_result=st, output_dir=str(map_out))
        _assert_ok_summary_shape(summary3)
        assert summary3["ok"] is True and summary3["context_status"] == "PASS", summary3
        rebuilt_map = RC.build_report_context(snaps, plan=plan, stability_result=st)
        assert rebuilt_map["status"] == "PASS"
        assert summary3["context_hash"] == RC.compute_context_hash(rebuilt_map)
        assert summary3["context_hash"] == summary3["manifest"]["context_hash"]
        assert summary3["manifest"]["context_hash_matches"] is True
        assert Path(summary3["output"]).is_file()
        assert json.loads(Path(summary3["manifest_path"]).read_text(encoding="utf-8")) \
            == summary3["manifest"]
        assert snaps == snaps_before and len(snaps) == 3
        assert plan == plan_before and st == st_before
        # Single mapping input (not wrapped in a list) is accepted too.
        map_single = td / "mapping_single_out"
        summary4 = RS.export_report_files(
            snaps[0], plan=plan, stability_result=st, output_dir=str(map_single))
        assert summary4["ok"] is True and Path(summary4["output"]).is_file()
        assert len(summary4["manifest"]["snapshot_hashes"]) == 1
        for p, h in input_hashes.items():
            assert _sha256(p) == h, p


def test_export_snapshot_input_variants_file_dir_multi_run_dir_and_discovery():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        fx = td / "fx"
        fx.mkdir()
        snap_a = RCF._v2_snapshot(fx, "a1", 0.0, clean=True)
        snap_b = RCF._v2_snapshot(fx, "b2", 4.0, clean=True)
        run_dir = td / "run"
        run_dir.mkdir()
        file_a = _write_json(run_dir / "a1_result_snapshot.json", snap_a)
        file_b = _write_json(run_dir / "b2_result_snapshot.json", snap_b)
        _write_json(run_dir / "not_a_snapshot.json", {"hello": "ignored"})
        nested = run_dir / "nested"
        nested.mkdir()
        _write_json(nested / "c9_result_snapshot.json",
                    RCF._v2_snapshot(fx, "c9", 6.0, clean=True))

        # Single file path (str) -> exactly one snapshot source, report exported.
        s1 = RS.export_report_files(str(file_a), output_dir=str(td / "o1"))
        _assert_ok_summary_shape(s1)
        assert s1["ok"] is True and Path(s1["output"]).is_file()
        assert [h["case_id"] for h in s1["manifest"]["snapshot_hashes"]] == ["a1"]
        assert s1["context_status"] != "PASS" and s1["context_status"] in VALID_CTX_STATUSES

        # Directory scan is non-recursive and only matches *_result_snapshot*.json.
        s2 = RS.export_report_files(run_dir, output_dir=str(td / "o2"))
        assert s2["ok"] is True
        ids2 = sorted(h["case_id"] for h in s2["manifest"]["snapshot_hashes"])
        assert ids2 == ["a1", "b2"], ids2
        assert len(s2["manifest"]["snapshot_hashes"]) == 2
        assert Path(s2["output"]).parent == td / "o2"
        # Caller's run dir is untouched (no report/manifest luckily written there).
        assert sorted(p.name for p in run_dir.iterdir()) == [
            "a1_result_snapshot.json", "b2_result_snapshot.json",
            "nested", "not_a_snapshot.json"]

        # Multiple snapshots: list mixing a file path and a mapping.
        s3 = RS.export_report_files([str(file_a), snap_b], output_dir=str(td / "o3"))
        assert s3["ok"] is True
        ids3 = sorted(h["case_id"] for h in s3["manifest"]["snapshot_hashes"])
        assert ids3 == ["a1", "b2"]
        assert len(s3["manifest"]["snapshot_hashes"]) == 2

        # run_dir convenience alias without positional snapshot input.
        s4 = RS.export_report_files(None, run_dir=str(run_dir), output_dir=str(td / "o4"))
        assert s4["ok"] is True
        ids4 = sorted(h["case_id"] for h in s4["manifest"]["snapshot_hashes"])
        assert ids4 == ["a1", "b2"]
        # Empty list positional + run_dir still resolves through run_dir.
        s5 = RS.export_report_files([], run_dir=[str(run_dir)], output_dir=str(td / "o5"))
        assert s5["ok"] is True
        assert len(s5["manifest"]["snapshot_hashes"]) == 2

        # Default output location with no output_dir: next to the snapshot file.
        s6 = RS.export_report_files(str(file_a))
        assert s6["ok"] is True and Path(s6["output"]).parent == run_dir
        # Clean up only the two files this call created inside run_dir so the
        # final directory check above stays exact.
        for p in (Path(s6["output"]), Path(s6["manifest_path"])):
            if p.is_file():
                p.unlink()
        assert sorted(p.name for p in run_dir.iterdir()) == [
            "a1_result_snapshot.json", "b2_result_snapshot.json",
            "nested", "not_a_snapshot.json"]


def test_export_no_manifest_option_and_conflict():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")
        out_dir = td / "out"
        out = td / "explicit.md"
        summary = RS.export_report_files(str(snap_path), output=str(out),
                                          write_manifest=False)
        _assert_ok_summary_shape(summary)
        assert summary["ok"] is True, summary
        assert out.is_file()
        assert summary["manifest_path"] is None
        assert summary["manifest"]["manifest_written"] is False
        assert summary["manifest"]["manifest_path"] is None
        assert summary["manifest"]["output_sha256"] == summary["output_sha256"]
        assert _sha256(out) == summary["output_sha256"]
        # No manifest sibling / no other files created.
        assert sorted(p.name for p in td.iterdir() if p.is_file()) == ["explicit.md"]

        # Auto-named output with write_manifest=False writes only the report.
        summary2 = RS.export_report_files(str(snap_path), output_dir=str(out_dir),
                                          write_manifest=False)
        assert summary2["ok"] is True and summary2["manifest_path"] is None
        names = [p.name for p in out_dir.iterdir()]
        assert len(names) == 1 and names[0].endswith(".md")
        assert not any(".manifest." in n for n in names)
        # No-manifest skips the manifest entirely (nothing is written next to
        # the snapshot either; the snapshot itself is untouched).
        assert sorted(p.name for p in (td / "fx").iterdir()) == [
            "c1_result_snapshot.json", "fixtures"]
        assert not any(p.name.endswith(".manifest.json") for p in td.rglob("*"))

        # Explicit manifest + write_manifest=False is rejected before writing.
        conflict_out = td / "conflict.md"
        conflict_man = td / "conflict.manifest.json"
        summary3 = RS.export_report_files(
            str(snap_path), output=str(conflict_out), manifest=str(conflict_man),
            write_manifest=False)
        assert summary3["ok"] is False and summary3["status"] == "failed"
        assert "manifest_option_conflict" in _error_codes(summary3["errors"])
        assert not conflict_out.exists() and not conflict_man.exists()
        assert summary3["output"] is None and summary3["manifest_path"] is None


def test_export_degradation_warn_fail_not_run_is_honest():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # 1) Non-converged snapshot -> context WARN, export still succeeds,
        #    report says WARN/NOT_RUN and never claims overall PASS.
        warn_snap, _ = _snapshot_file(td / "warn", clean=False)
        s_warn = RS.export_report_files(str(warn_snap), output_dir=str(td / "out_warn"))
        _assert_ok_summary_shape(s_warn)
        assert s_warn["ok"] is True
        assert s_warn["context_status"] == "WARN", (
            s_warn["context_status"], s_warn["context_errors"])
        assert s_warn["status"] == "completed_with_warnings"
        assert s_warn["context_errors"] and all(
            isinstance(e, dict) and e.get("code") for e in s_warn["context_errors"])
        assert all(isinstance(e, dict) and e.get("code") and e.get("severity")
                   for e in s_warn["errors"])
        md_warn = Path(s_warn["output"]).read_text(encoding="utf-8")
        assert "Overall context status: WARN" in md_warn
        assert "Overall context status: PASS" not in md_warn
        assert "NOT_RUN" in md_warn
        assert s_warn["manifest"]["quality_status"] == "WARN"
        assert s_warn["manifest"]["ok"] is True
        assert s_warn["manifest"]["context_hash_matches"] is True

        # 2) Clean snapshot without stability -> WARN + stability NOT_RUN/null,
        #    no fabricated numeric PASS values in the report.
        clean_snap, _ = _snapshot_file(td / "clean")
        s_ns = RS.export_report_files(str(clean_snap), output_dir=str(td / "out_ns"))
        assert s_ns["ok"] is True
        assert s_ns["context_status"] == "WARN"
        assert s_ns["status"] == "completed_with_warnings"
        md_ns = Path(s_ns["output"]).read_text(encoding="utf-8")
        assert "Overall context status: WARN" in md_ns
        assert "Stability result present: false" in md_ns
        assert "Stability overall status: NOT_RUN" in md_ns
        # Every derived metric row is NOT_RUN/NOT_RUN (status/value), never PASS/0.
        metric_rows = [ln for ln in md_ns.splitlines()
                       if ln.startswith("| ") and " | " in ln
                       and re.match(r"^\|\s*(static_margin|neutral_point|trim|C_|C_N|C_m)", ln)]
        assert metric_rows, "expected derived metric table rows"
        for ln in metric_rows:
            cells = [c.strip() for c in ln.strip("|").split("|")]
            assert cells[1] == "NOT_RUN" and cells[2] == "NOT_RUN", ln
        ctx_ns = RC.build_report_context([str(clean_snap)])
        assert ctx_ns["stability"]["status"] == "NOT_RUN"
        assert ctx_ns["stability"]["present"] is False
        for m in ctx_ns["stability"]["metrics"]:
            assert m["status"] == "NOT_RUN" and m["value"] is None
        assert s_ns["manifest"]["quality_status"] == "WARN"

        # 3) Nonexistent snapshot file -> structured error code, context FAIL,
        #    report still written, no overall PASS.
        s_missing = RS.export_report_files(str(td / "missing_snapshot.json"),
                                           output_dir=str(td / "out_missing"))
        _assert_ok_summary_shape(s_missing)
        assert s_missing["ok"] is True, s_missing
        assert s_missing["context_status"] == "FAIL", (
            s_missing["context_status"], s_missing["errors"])
        assert s_missing["status"] == "completed_with_warnings"
        assert "snapshot_not_found" in _error_codes(s_missing["context_errors"])
        assert "snapshot_not_found" in _error_codes(s_missing["errors"])
        assert Path(s_missing["output"]).is_file()
        md_missing = Path(s_missing["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_missing
        assert "Overall context status: PASS" not in md_missing
        assert s_missing["manifest"]["quality_status"] == "FAIL"
        assert s_missing["manifest"]["ok"] is True
        # Context hash is still reported and recomputable for diagnostic export.
        rebuilt_bad = RC.build_report_context([str(td / "missing_snapshot.json")])
        assert s_missing["context_hash"] == RC.compute_context_hash(rebuilt_bad)

        # 4) Bad JSON snapshot file -> structured read/parse error + FAIL.
        bad_json = td / "bad_snapshot.json"
        bad_json.write_text("{this is not json", encoding="utf-8")
        s_bad = RS.export_report_files(str(bad_json), output_dir=str(td / "out_bad"))
        assert s_bad["ok"] is True
        assert s_bad["context_status"] == "FAIL"
        codes_bad = _error_codes(s_bad["errors"])
        assert any(c and ("snapshot_invalid_json" == c or "snapshot" in c)
                   for c in codes_bad), codes_bad
        md_bad = Path(s_bad["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_bad
        assert "Overall context status: PASS" not in md_bad

        # 5) Missing plan file path -> plan source error + FAIL, report written.
        s_plan = RS.export_report_files(
            str(clean_snap), plan=str(td / "no_such_plan.json"),
            output_dir=str(td / "out_plan"))
        assert s_plan["ok"] is True
        assert s_plan["context_status"] == "FAIL", (
            s_plan["context_status"], s_plan["context_errors"])
        plan_errs = [e for e in s_plan["context_errors"]
                     if isinstance(e, dict) and e.get("source") == "plan"]
        assert plan_errs and all(e.get("code") for e in plan_errs)
        assert "plan_not_found" in _error_codes(plan_errs), plan_errs
        md_plan = Path(s_plan["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_plan
        assert "Overall context status: PASS" not in md_plan

        # 6) Bad stability JSON file -> stability source error + FAIL, stability
        #    is NOT_RUN with null values and the report never fabricates PASS/0.
        bad_st = td / "bad_stability.json"
        bad_st.write_text("{broken stability", encoding="utf-8")
        s_st = RS.export_report_files(
            str(clean_snap), stability_result=str(bad_st),
            output_dir=str(td / "out_st"))
        assert s_st["ok"] is True
        assert s_st["context_status"] == "FAIL", (
            s_st["context_status"], s_st["context_errors"])
        st_errs = [e for e in s_st["context_errors"]
                   if isinstance(e, dict) and e.get("source") == "stability_result"]
        assert st_errs and all(e.get("code") for e in st_errs)
        assert any(str(e.get("code")).startswith("stability_result")
                   for e in st_errs), st_errs
        md_st = Path(s_st["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_st
        assert "Overall context status: PASS" not in md_st
        assert "Stability overall status: NOT_RUN" in md_st
        for ln in md_st.splitlines():
            if re.match(r"^\|\s*(static_margin|neutral_point|trim|C_m_alpha|C_N_alpha)\s*\|", ln):
                cells = [c.strip() for c in ln.strip("|").split("|")]
                assert cells[1] == "NOT_RUN" and cells[2] == "NOT_RUN", ln
        rebuilt_st = RC.build_report_context([str(clean_snap)],
                                             stability_result=str(bad_st))
        assert rebuilt_st["status"] == "FAIL"
        for m in rebuilt_st["stability"]["metrics"]:
            assert m["status"] == "NOT_RUN" and m["value"] is None

        # 7) An empty run directory is an input that contains no snapshots:
        #    still exported as an honest context FAIL (not silently treated as
        #    "no input" and never a PASS report).
        empty_run = td / "empty_run_dir"
        empty_run.mkdir()
        s_empty_dir = RS.export_report_files(
            str(empty_run), output_dir=str(td / "out_empty_dir"))
        assert s_empty_dir["ok"] is True
        assert s_empty_dir["context_status"] == "FAIL", (
            s_empty_dir["context_status"], s_empty_dir["context_errors"])
        assert s_empty_dir["status"] == "completed_with_warnings"
        assert Path(s_empty_dir["output"]).is_file()
        md_empty = Path(s_empty_dir["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_empty
        assert "Overall context status: PASS" not in md_empty
        assert any("snapshot" in str(e.get("code")) for e in s_empty_dir["context_errors"])
        assert any("no result snapshot" in str(e.get("message")).lower()
                   for e in s_empty_dir["context_errors"])

        # Every structured error surfaced for the FAIL cases is a mapping with
        # non-empty code + message (no bare strings hiding the reason).
        for s in (s_missing, s_bad, s_plan, s_st, s_empty_dir):
            assert s["errors"] and all(
                isinstance(e, dict) and e.get("code") and e.get("message")
                for e in s["errors"]), s["errors"]
            assert s["context_errors"] and all(
                isinstance(e, dict) and e.get("code") and e.get("message")
                for e in s["context_errors"]), s["context_errors"]


def test_export_no_inputs_returns_structured_error_and_writes_nothing():
    for empty in ([], None, ()):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            never = td / "never_created" / "sub"
            summary = RS.export_report_files(
                empty, output=str(td / "report.md"),
                manifest=str(td / "report.manifest.json"),
                output_dir=str(never))
            _assert_ok_summary_shape(summary)
            assert summary["ok"] is False and summary["status"] == "failed"
            assert summary["context_status"] is None and summary["context_hash"] is None
            assert summary["output"] is None and summary["output_sha256"] is None
            assert summary["output_bytes"] is None
            assert summary["manifest_path"] is None and summary["manifest"] is None
            assert _error_codes(summary["errors"]) == ["no_snapshot_inputs"]
            assert all(e.get("message") for e in summary["errors"])
            assert list(td.iterdir()) == [] and not never.exists()
            assert RS.export_report(empty, output_dir=str(never))["ok"] is False
            assert list(td.iterdir()) == [] and not never.exists()


def test_export_refuses_existing_output_or_manifest_files_and_dirs():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap, _ = _snapshot_file(td / "fx")
        snap_hash = _sha256(snap)

        # Existing explicit output file: old bytes preserved, nothing new.
        d1 = td / "case_out_file"
        d1.mkdir()
        old_out = d1 / "existing.md"
        old_out.write_bytes(b"OLD REPORT BYTES DO NOT TOUCH\n")
        s1 = RS.export_report_files(str(snap), output=str(old_out),
                                    manifest=str(d1 / "new.manifest.json"))
        _assert_ok_summary_shape(s1)
        assert s1["ok"] is False and s1["status"] == "failed"
        assert "output_exists" in _error_codes(s1["errors"]), s1["errors"]
        assert s1["output"] is None and s1["output_sha256"] is None
        assert s1["manifest"] is None and s1["manifest_path"] is None
        assert old_out.read_bytes() == b"OLD REPORT BYTES DO NOT TOUCH\n"
        assert sorted(p.name for p in d1.iterdir()) == ["existing.md"]

        # Existing output path is a directory: untouched, nothing new.
        d2 = td / "case_out_dir"
        d2.mkdir()
        old_dir = d2 / "existing_dir.md"
        old_dir.mkdir()
        marker = old_dir / "keep.txt"
        marker.write_bytes(b"KEEP DIR CONTENT")
        s2 = RS.export_report_files(str(snap), output=str(old_dir),
                                    manifest=str(d2 / "new.manifest.json"))
        assert s2["ok"] is False
        assert "output_exists" in _error_codes(s2["errors"]), s2["errors"]
        assert marker.read_bytes() == b"KEEP DIR CONTENT"
        assert sorted(p.name for p in d2.iterdir()) == ["existing_dir.md"]

        # Existing explicit manifest file with a fresh output: output is not
        # left behind, old manifest bytes unchanged, no manifest written.
        d3 = td / "case_man_file"
        d3.mkdir()
        old_man = d3 / "existing.manifest.json"
        old_man.write_bytes(b'{"old": true}')
        fresh_out = d3 / "fresh.md"
        s3 = RS.export_report_files(str(snap), output=str(fresh_out),
                                    manifest=str(old_man))
        assert s3["ok"] is False and s3["status"] == "failed"
        assert "manifest_exists" in _error_codes(s3["errors"]), s3["errors"]
        assert s3["output"] is None and s3["output_sha256"] is None
        assert s3["manifest"] is None and s3["manifest_path"] is None
        assert old_man.read_bytes() == b'{"old": true}'
        assert sorted(p.name for p in d3.iterdir()) == ["existing.manifest.json"]

        # Existing manifest path is a directory: fresh output placeholder is
        # removed again, old dir untouched, nothing else created.
        d4 = td / "case_man_dir"
        d4.mkdir()
        old_man_dir = d4 / "existing_manifest_dir.json"
        old_man_dir.mkdir()
        inner = old_man_dir / "keep.txt"
        inner.write_bytes(b"KEEP MANIFEST DIR")
        s4 = RS.export_report_files(str(snap), output=str(d4 / "fresh.md"),
                                    manifest=str(old_man_dir))
        assert s4["ok"] is False
        assert "manifest_exists" in _error_codes(s4["errors"]), s4["errors"]
        assert inner.read_bytes() == b"KEEP MANIFEST DIR"
        assert sorted(p.name for p in d4.iterdir()) == ["existing_manifest_dir.json"]

        # Auto-generated output + existing explicit manifest: the reserved
        # timestamped output placeholder is cleaned up, so no "other new file".
        d5 = td / "case_auto_out"
        d5.mkdir()
        old_man5 = d5 / "existing.manifest.json"
        old_man5.write_bytes(b"OLD MAN 5")
        s5 = RS.export_report_files(str(snap), manifest=str(old_man5),
                                    output_dir=str(d5))
        assert s5["ok"] is False
        assert "manifest_exists" in _error_codes(s5["errors"]), s5["errors"]
        assert old_man5.read_bytes() == b"OLD MAN 5"
        assert sorted(p.name for p in d5.iterdir()) == ["existing.manifest.json"]

        # Second export to the same *explicit* path is refused as well.
        d6 = td / "case_second"
        d6.mkdir()
        first = RS.export_report_files(str(snap), output=str(d6 / "r.md"),
                                       manifest=str(d6 / "r.manifest.json"))
        assert first["ok"] is True
        before = {p.name: p.read_bytes() for p in d6.iterdir()}
        second = RS.export_report_files(str(snap), output=str(d6 / "r.md"),
                                        manifest=str(d6 / "r.manifest.json"))
        assert second["ok"] is False
        assert "output_exists" in _error_codes(second["errors"]), second["errors"]
        assert {p.name: p.read_bytes() for p in d6.iterdir()} == before
        assert {p.name for p in d6.iterdir()} == {"r.md", "r.manifest.json"}
        assert _sha256(snap) == snap_hash


def test_export_failure_cleanup_parent_blocked_exporter_and_manifest_failures():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap, _ = _snapshot_file(td / "fx")
        snap_hash = _sha256(snap)
        blocker = td / "blocker_is_a_file.txt"
        blocker.write_bytes(b"I AM A REGULAR FILE")

        # 1) Output's parent path is a regular file -> clean write failure,
        #    no zero-byte placeholder anywhere, blocker unchanged.
        d1 = td / "work1"
        d1.mkdir()
        s1 = RS.export_report_files(str(snap), output=str(blocker / "report.md"))
        _assert_ok_summary_shape(s1)
        assert s1["ok"] is False and s1["status"] == "failed"
        assert "output_write_failed" in _error_codes(s1["errors"]), s1["errors"]
        assert s1["output"] is None and s1["manifest"] is None
        assert blocker.read_bytes() == b"I AM A REGULAR FILE"
        assert list(d1.iterdir()) == []
        # Default output_dir that is a regular file fails the same way.
        s1b = RS.export_report_files(str(snap), output_dir=str(blocker))
        assert s1b["ok"] is False
        assert "output_write_failed" in _error_codes(s1b["errors"]), s1b["errors"]
        assert blocker.read_bytes() == b"I AM A REGULAR FILE"

        # 2) Manifest parent is a regular file: explicit fresh output placeholder
        #    is removed, no report written.
        s2 = RS.export_report_files(
            str(snap), output=str(d1 / "r.md"), manifest=str(blocker / "r.manifest.json"))
        assert s2["ok"] is False
        assert "manifest_write_failed" in _error_codes(s2["errors"]), s2["errors"]
        assert s2["output"] is None and s2["manifest_path"] is None
        assert list(d1.iterdir()) == []
        assert blocker.read_bytes() == b"I AM A REGULAR FILE"

        # 3) Exporter render raises -> report placeholder cleaned; any written
        #    manifest is an honest failed manifest (never a 0-byte placeholder).
        d3 = td / "work3"
        d3.mkdir()

        class BrokenExporter:
            name = "broken_wiring_exporter"
            version = "0.0.1"
            output_format = "md"
            media_type = "text/markdown"

            def render(self, context):
                raise RuntimeError("render exploded in wiring test")

        out3, man3 = d3 / "r.md", d3 / "r.manifest.json"
        s3 = RS.export_report_files(str(snap), output=str(out3), manifest=str(man3),
                                    exporter=BrokenExporter())
        _assert_ok_summary_shape(s3)
        assert s3["ok"] is False and s3["status"] == "failed"
        assert "render_error" in _error_codes(s3["errors"]), s3["errors"]
        assert any("render exploded in wiring test" in str(e.get("message"))
                   for e in s3["errors"])
        assert s3["output"] is None and s3["manifest"]["ok"] is False
        assert not out3.exists()
        assert man3.exists(), "exporter records the failure manifest; it must not vanish silently"
        assert man3.stat().st_size > 0
        disk3 = json.loads(man3.read_text(encoding="utf-8"))
        assert disk3["ok"] is False and disk3["manifest_written"] is True
        assert disk3["output"] is None and disk3["output_sha256"] is None
        assert "render_error" in _error_codes(disk3["errors"])
        assert not any(p.name.startswith(".") for p in d3.iterdir())
        assert sorted(p.name for p in d3.iterdir()) == ["r.manifest.json"]

        # 4) Mocked exporter layer returns a failed manifest -> both reserved
        #    placeholders are removed, no new files remain.
        d4 = td / "work4"
        d4.mkdir()
        old4 = d4 / "previous_report.md"
        old4.write_bytes(b"PREVIOUS REPORT 4")
        old4m = d4 / "previous_report.manifest.json"
        old4m.write_bytes(b"PREVIOUS MANIFEST 4")
        failed_manifest = {
            "ok": False, "status": "failed", "errors": [
                {"code": "mock_exporter_failed", "message": "mock returned failed manifest"}],
            "warnings": [], "manifest_written": False, "output": None,
        }
        with mock.patch.object(RE, "export_report", return_value=dict(failed_manifest)):
            s4 = RS.export_report_files(
                str(snap), output_dir=str(d4))
        assert s4["ok"] is False and s4["status"] == "failed"
        assert "mock_exporter_failed" in _error_codes(s4["errors"]), s4["errors"]
        assert s4["output"] is None and s4["manifest_path"] is None
        assert old4.read_bytes() == b"PREVIOUS REPORT 4"
        assert old4m.read_bytes() == b"PREVIOUS MANIFEST 4"
        assert sorted(p.name for p in d4.iterdir()) == [
            "previous_report.manifest.json", "previous_report.md"]
        assert s4["manifest"]["ok"] is False

        # 5) Exporter layer raises -> caught as structured error, placeholders
        #    cleaned, both names reported as None.
        d5 = td / "work5"
        d5.mkdir()
        old5 = d5 / "previous_report.md"
        old5.write_bytes(b"PREVIOUS REPORT 5")
        old5m = d5 / "previous_report.manifest.json"
        old5m.write_bytes(b"PREVIOUS MANIFEST 5")
        with mock.patch.object(RE, "export_report",
                               side_effect=RuntimeError("exporter layer boom")):
            s5 = RS.export_report_files(
                str(snap), output_dir=str(d5))
        assert s5["ok"] is False and s5["status"] == "failed"
        assert "report_export_exception" in _error_codes(s5["errors"]), s5["errors"]
        assert any("exporter layer boom" in str(e.get("message")) for e in s5["errors"])
        assert s5["output"] is None and s5["manifest"] is None and s5["manifest_path"] is None
        assert old5.read_bytes() == b"PREVIOUS REPORT 5"
        assert old5m.read_bytes() == b"PREVIOUS MANIFEST 5"
        assert sorted(p.name for p in d5.iterdir()) == [
            "previous_report.manifest.json", "previous_report.md"]

        # 6) Exporter returns a non-mapping -> structured failure, placeholders
        #    cleaned.
        d6 = td / "work6"
        d6.mkdir()
        with mock.patch.object(RE, "export_report", return_value=["not-a-manifest"]):
            s6 = RS.export_report_files(
                str(snap), output=str(d6 / "r.md"), manifest=str(d6 / "r.manifest.json"))
        assert s6["ok"] is False
        assert "report_export_invalid_manifest" in _error_codes(s6["errors"]), s6["errors"]
        assert list(d6.iterdir()) == []

        # 7) Manifest atomic write fails *after* the report bytes are written:
        #    the already-written report is kept and reported, the empty manifest
        #    placeholder is cleaned, old unrelated files are untouched.
        d7 = td / "work7"
        d7.mkdir()
        old = d7 / "old.txt"
        old.write_bytes(b"UNRELATED OLD FILE")
        out7, man7 = d7 / "r.md", d7 / "r.manifest.json"
        orig_atomic = RE._atomic_write_bytes

        def flaky_atomic(path, data):
            if Path(path).resolve() == man7.resolve():
                raise OSError("simulated manifest disk failure")
            return orig_atomic(path, data)

        with mock.patch.object(RE, "_atomic_write_bytes", side_effect=flaky_atomic):
            s7 = RS.export_report_files(str(snap), output=str(out7), manifest=str(man7))
        assert s7["ok"] is False and s7["status"] == "failed"
        assert "manifest_write_failed" in _error_codes(s7["errors"]), s7["errors"]
        assert s7["manifest"]["manifest_written"] is False
        assert s7["manifest"]["ok"] is False
        assert out7.is_file() and out7.stat().st_size > 0
        assert _sha256(out7) == s7["output_sha256"] == s7["manifest"]["output_sha256"]
        assert out7.stat().st_size == s7["output_bytes"] == s7["manifest"]["output_bytes"]
        assert not man7.exists(), "empty manifest placeholder must be removed"
        assert old.read_bytes() == b"UNRELATED OLD FILE"
        assert sorted(p.name for p in d7.iterdir()) == ["old.txt", "r.md"]
        assert not any(p.name.startswith(".") for p in d7.iterdir())
        # The exporter self-reports manifest_written=False; report_service
        # normalizes manifest_path to None when no manifest exists on disk.
        assert s7["manifest_path"] is None
        assert s7["manifest"]["manifest_path"] is None
        assert _sha256(snap) == snap_hash


def test_hook_legacy_contract_shape_no_export_service_import():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")
        for engine_arg, extra in ((None, {}), ("legacy", {})):
            out_dir = td / ("out_default" if engine_arg is None else "out_legacy")
            out_dir.mkdir()
            cfg = _legacy_cfg(out_dir, name="legacyjob")
            result = {"success": True, "message": "solved message",
                      "files": ["existing.txt"], "snapshot_path": str(snap_path)}
            with mock.patch.object(RS, "export_report_files",
                                   side_effect=AssertionError("legacy must not call report_service")):
                returned = report_hook.attach_optional_report(
                    cfg, result, engine=engine_arg, **extra)
            assert returned is result
            info = result["auto_report"]
            expected_report = out_dir / "legacyjob_report.md"
            assert expected_report.is_file()
            assert set(info) == {"requested", "ok", "files", "error"}, info
            assert info == {"requested": True, "ok": True,
                            "files": [str(expected_report)], "error": ""}, info
            assert result["success"] is True
            assert result["message"] == "solved message"
            assert result["files"] == ["existing.txt", str(expected_report)]
            assert str(snap_path) not in info["files"]
            # Legacy output has no timestamped report-context file or manifest.
            assert sorted(p.name for p in out_dir.iterdir()) == ["legacyjob_report.md"]
            assert not list(out_dir.glob("*.manifest.json"))

    # Fresh interpreter: legacy path works with report_service made unimportable,
    # and importing report_hook alone does not import report/report_service.
    script = textwrap.dedent("""
        import sys, tempfile
        from pathlib import Path
        from cfdautopipe import report_hook
        assert "cfdautopipe.report_service" not in sys.modules
        assert "cfdautopipe.report" not in sys.modules
        from cfdautopipe.config import SimulationConfig
        sys.modules["cfdautopipe.report_service"] = None
        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({"name": "legacyjob", "output_dir": td})
            cfg.report.format = "md"
            cfg.report.auto = True
            result = {"success": True, "message": "ok", "files": ["keep.txt"]}
            out = report_hook.attach_optional_report(cfg, result)
            assert out is result and result["success"] is True
            assert result["auto_report"]["ok"] is True, result
            assert Path(td, "legacyjob_report.md").is_file()
            assert result["files"] == ["keep.txt", str(Path(td, "legacyjob_report.md"))]
        assert sys.modules.get("cfdautopipe.report_service") is None
        print("legacy-hook-isolated-ok")
    """)
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and "legacy-hook-isolated-ok" in proc.stdout, (
        proc.stdout, proc.stderr)


def test_hook_opt_in_engines_write_fresh_report_and_preserve_solver_result():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")
        snap_bytes = snap_path.read_bytes()
        specs = [
            ("report-context", None),
            ("report_context", None),
            ("builtin_markdown", None),
            ("v2", None),
            (None, "report-context"),
        ]
        for i, (engine_arg, cfg_engine) in enumerate(specs):
            out_dir = td / f"out_{i}"
            out_dir.mkdir()
            cfg = SimulationConfig.from_dict({
                "name": f"job{i}", "output_dir": str(out_dir)})
            cfg.report.auto = True
            cfg.report.format = "docx"  # opt-in must ignore legacy format
            if cfg_engine is not None:
                cfg.report.engine = cfg_engine  # runtime-only opt-in attribute
            result = {"success": True, "message": "solved message",
                      "files": ["existing.txt"], "snapshot_path": str(snap_path)}
            returned = report_hook.attach_optional_report(cfg, result, engine=engine_arg)
            assert returned is result
            info = result["auto_report"]
            assert info["requested"] is True and info["ok"] is True, (specs[i], info)
            assert info["error"] == ""
            assert info["engine"] == "report_context"
            assert info["status"] in ("completed", "completed_with_warnings")
            assert info["status"] == "completed_with_warnings"
            assert info["context_status"] in ("WARN", "FAIL", "NOT_RUN"), info
            assert info["context_status"] == "WARN"
            assert re.fullmatch(r"[0-9a-f]{64}", info["context_hash"] or "")
            out = Path(info["output"])
            assert out.is_file() and out.parent == out_dir
            assert re.fullmatch(r"^c1_report_\d{8}T\d{6}Z(?:_\d+)?\.md$", out.name), out.name
            assert info["files"] == [str(out)]
            assert Path(info["manifest_path"]).is_file()
            assert Path(info["manifest_path"]).parent == out_dir
            assert isinstance(info["warnings"], list)
            # Result identity fields untouched; report path appended to files.
            assert result["success"] is True
            assert result["message"] == "solved message"
            assert result["files"] == ["existing.txt", str(out)]
            assert result["snapshot_path"] == str(snap_path)
            assert snap_path.read_bytes() == snap_bytes
            # Disk manifest matches the summary info and actual report bytes.
            disk = json.loads(Path(info["manifest_path"]).read_text(encoding="utf-8"))
            assert disk["ok"] is True and disk["manifest_written"] is True
            assert disk["context_hash"] == info["context_hash"]
            assert disk["context_hash_matches"] is True
            assert disk["quality_status"] == "WARN"
            assert disk["output_sha256"] == _sha256(out)
            assert disk["output_bytes"] == out.stat().st_size
            # Fresh files only: one report + one manifest, no legacy docx.
            assert sorted(p.name for p in out_dir.iterdir()) == sorted(
                [out.name, Path(info["manifest_path"]).name])
            assert not list(out_dir.glob("*.docx"))

        # Running the same hook twice into the same output_dir yields fresh
        # names and never overwrites the first report/manifest.
        cfg = SimulationConfig.from_dict({
            "name": "job_repeat", "output_dir": str(td / "out_repeat")})
        (td / "out_repeat").mkdir()
        cfg.report.auto = True
        first = report_hook.attach_optional_report(
            cfg, {"success": True, "message": "m", "files": [],
                  "snapshot_path": str(snap_path)}, engine="report-context")
        first_out = Path(first["auto_report"]["output"])
        first_bytes = first_out.read_bytes()
        first_man = Path(first["auto_report"]["manifest_path"])
        first_man_bytes = first_man.read_bytes()
        second = report_hook.attach_optional_report(
            cfg, {"success": True, "message": "m", "files": [],
                  "snapshot_path": str(snap_path)}, engine="report-context")
        second_out = Path(second["auto_report"]["output"])
        assert second_out != first_out and second_out.is_file()
        assert first_out.read_bytes() == first_bytes
        assert first_man.read_bytes() == first_man_bytes
        assert len(list((td / "out_repeat").glob("*.md"))) == 2

        # A present-but-invalid snapshot JSON is context FAIL, yet the export
        # still succeeds (ok True) and leaves the solver result untouched.
        bad_snap = td / "fx" / "bad_result_snapshot.json"
        bad_snap.write_text("{not valid json", encoding="utf-8")
        cfg_bad = SimulationConfig.from_dict({
            "name": "job_badctx", "output_dir": str(td / "out_badctx")})
        (td / "out_badctx").mkdir()
        cfg_bad.report.auto = True
        cfg_bad.report.format = "docx"
        result_bad = {"success": True, "message": "solved message",
                      "files": ["existing.txt"], "snapshot_path": str(bad_snap)}
        returned_bad = report_hook.attach_optional_report(
            cfg_bad, result_bad, engine="report-context")
        assert returned_bad is result_bad
        info_bad = result_bad["auto_report"]
        assert info_bad["requested"] is True and info_bad["ok"] is True, info_bad
        assert info_bad["context_status"] == "FAIL", info_bad
        assert info_bad["status"] == "completed_with_warnings"
        assert result_bad["success"] is True and result_bad["message"] == "solved message"
        assert result_bad["files"] == ["existing.txt", info_bad["output"]]
        md_bad = Path(info_bad["output"]).read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md_bad
        assert "Overall context status: PASS" not in md_bad
        disk_bad = json.loads(Path(info_bad["manifest_path"]).read_text(encoding="utf-8"))
        assert disk_bad["ok"] is True and disk_bad["quality_status"] == "FAIL"


def test_hook_opt_in_failures_are_nonfatal_and_isolated():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")

        def fresh_cfg(name):
            out_dir = td / name
            out_dir.mkdir()
            cfg = SimulationConfig.from_dict({
                "name": name, "output_dir": str(out_dir)})
            cfg.report.auto = True
            cfg.report.format = "docx"
            return cfg, out_dir

        # 1) Result without snapshot_path.
        cfg, out_dir = fresh_cfg("no_snapshot_key")
        result = {"success": True, "message": "solved ok", "files": ["keep.txt"]}
        returned = report_hook.attach_optional_report(cfg, result, engine="report-context")
        assert returned is result
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is False
        assert info["files"] == [] and info["error"]
        assert "snapshot" in info["error"].lower()
        assert result["success"] is True and result["message"] == "solved ok"
        assert result["files"] == ["keep.txt"]
        assert list(out_dir.iterdir()) == []

        # 2) snapshot_path points to a missing file.
        cfg, out_dir = fresh_cfg("missing_snapshot")
        result = {"success": True, "message": "solved ok", "files": ["keep.txt"],
                  "snapshot_path": str(td / "does_not_exist.json")}
        report_hook.attach_optional_report(cfg, result, engine="report-context")
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is False and info["files"] == []
        assert "FileNotFoundError" in info["error"] or "snapshot" in info["error"].lower()
        assert result["success"] is True and result["message"] == "solved ok"
        assert result["files"] == ["keep.txt"]
        assert list(out_dir.iterdir()) == []

        # 3) Service returns ok False: structured code surfaces in error, result
        #    success/message/files unchanged, plan/stability forwarded intact.
        cfg, out_dir = fresh_cfg("service_failed")
        result = {"success": True, "message": "solved ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        sentinel_plan = {"plan_id": "wiring-plan-sentinel"}
        sentinel_st = {"status": "PASS", "schema_version": "1.0"}
        failed_summary = {
            "ok": False, "status": "failed", "context_status": "WARN",
            "context_hash": "a" * 64, "output": None, "manifest_path": None,
            "errors": [{"code": "exporter_not_available",
                        "message": "no such exporter in wiring test"}],
            "warnings": [], "context_errors": [], "context_warnings": [],
        }
        with mock.patch.object(RS, "export_report_files",
                               return_value=failed_summary) as mocked:
            report_hook.attach_optional_report(
                cfg, result, engine="report-context",
                plan=sentinel_plan, stability_result=sentinel_st)
        assert mocked.call_count == 1
        args, kwargs = mocked.call_args
        assert args[0] == [str(snap_path)]
        assert kwargs["plan"] is sentinel_plan and kwargs["stability_result"] is sentinel_st
        assert kwargs["output"] is None and kwargs["manifest"] is None
        assert kwargs["output_dir"] == str(out_dir) and kwargs["write_manifest"] is True
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is False and info["files"] == []
        assert "exporter_not_available" in info["error"]
        assert "no such exporter in wiring test" in info["error"]
        assert result["success"] is True and result["message"] == "solved ok"
        assert result["files"] == ["keep.txt"]
        assert list(out_dir.iterdir()) == []

        # 4) Service raises: caught, non-fatal, files untouched.
        cfg, out_dir = fresh_cfg("service_raises")
        result = {"success": True, "message": "solved ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        with mock.patch.object(RS, "export_report_files",
                               side_effect=RuntimeError("service boom")):
            returned = report_hook.attach_optional_report(
                cfg, result, engine="report_context")
        assert returned is result
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is False and info["files"] == []
        assert "RuntimeError: service boom" in info["error"]
        assert result["success"] is True and result["message"] == "solved ok"
        assert result["files"] == ["keep.txt"]
        assert list(out_dir.iterdir()) == []

        # 5) Unknown engine: explicit ValueError-like error recorded, neither
        #    report_service nor legacy report.write_report is called.
        cfg, out_dir = fresh_cfg("unknown_engine")
        result = {"success": True, "message": "solved ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        with mock.patch.object(RS, "export_report_files",
                               side_effect=AssertionError("must not call service")), \
                mock.patch.object(report, "write_report",
                                  side_effect=AssertionError("must not call legacy report")):
            returned = report_hook.attach_optional_report(
                cfg, result, engine="totally-bogus-engine")
        assert returned is result
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is False and info["files"] == []
        assert "unknown report engine" in info["error"] and "totally-bogus-engine" in info["error"]
        assert result["success"] is True and result["message"] == "solved ok"
        assert result["files"] == ["keep.txt"]
        assert list(out_dir.iterdir()) == []

        # 6) A failed solve keeps success False / its message; failure to attach
        #    the opt-in report never flips anything or appends files.
        cfg, out_dir = fresh_cfg("failed_solve")
        result = {"success": False, "message": "mesh failed upstream",
                  "files": ["mesh.log"]}
        returned = report_hook.attach_optional_report(
            cfg, result, engine="report-context")
        assert returned is result
        info = result["auto_report"]
        assert info["ok"] is False and info["files"] == [] and info["error"]
        assert result["success"] is False
        assert result["message"] == "mesh failed upstream"
        assert result["files"] == ["mesh.log"]
        assert list(out_dir.iterdir()) == []


def test_hook_disable_flags_and_explicit_override_and_no_report_priority():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")

        # cfg.report.auto=False disables even an explicit opt-in engine.
        out1 = td / "disabled_cfg"
        out1.mkdir()
        cfg = SimulationConfig.from_dict({"name": "job", "output_dir": str(out1)})
        cfg.report.auto = False
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        report_hook.attach_optional_report(cfg, result, engine="report-context")
        assert result["auto_report"] == {
            "requested": False, "ok": None, "files": [], "error": ""}
        assert result["success"] is True and result["message"] == "ok"
        assert result["files"] == ["keep.txt"]
        assert list(out1.iterdir()) == []

        # auto_report=False overrides cfg.report.auto=True.
        out2 = td / "disabled_arg"
        out2.mkdir()
        cfg = SimulationConfig.from_dict({"name": "job2", "output_dir": str(out2)})
        cfg.report.auto = True
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        report_hook.attach_optional_report(cfg, result, auto_report=False,
                                           engine="report-context")
        assert result["auto_report"] == {
            "requested": False, "ok": None, "files": [], "error": ""}
        assert result["files"] == ["keep.txt"]
        assert list(out2.iterdir()) == []

        # Explicit auto_report=True overrides cfg.report.auto=False and writes
        # the opt-in report.
        out3 = td / "forced_on"
        out3.mkdir()
        cfg = SimulationConfig.from_dict({"name": "job3", "output_dir": str(out3)})
        cfg.report.auto = False
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["keep.txt"],
                  "snapshot_path": str(snap_path)}
        report_hook.attach_optional_report(cfg, result, auto_report=True,
                                           engine="report-context")
        info = result["auto_report"]
        assert info["requested"] is True and info["ok"] is True, info
        assert Path(info["output"]).is_file() and Path(info["manifest_path"]).is_file()
        assert result["files"] == ["keep.txt", info["output"]]
        assert result["success"] is True and result["message"] == "ok"
        assert len(list(out3.iterdir())) == 2

        # Legacy engine also honors both disable switches (no legacy file).
        for i, (auto_cfg, auto_arg) in enumerate(((False, None), (True, False))):
            out_leg = td / f"legacy_disabled_{i}"
            out_leg.mkdir()
            cfg = _legacy_cfg(out_leg, name=f"legjob{i}")
            cfg.report.auto = auto_cfg
            result = {"success": True, "message": "ok", "files": ["keep.txt"]}
            with mock.patch.object(report, "write_report",
                                   side_effect=AssertionError("legacy report must be skipped")):
                report_hook.attach_optional_report(cfg, result, auto_report=auto_arg)
            assert result["auto_report"] == {
                "requested": False, "ok": None, "files": [], "error": ""}
            assert result["files"] == ["keep.txt"]
            assert list(out_leg.iterdir()) == []

        # Parser: --no-report and --report-engine choices wire the same args.
        parser = cli.build_parser()
        parsed = parser.parse_args(
            ["run", "--no-report", "--report-engine", "report-context", "fake.yaml"])
        assert parsed.no_report is True and parsed.report_engine == "report-context"
        assert parsed.func is cli.cmd_run
        assert parser.parse_args(["run", "fake.yaml"]).report_engine == "legacy"
        assert parser.parse_args(["run", "--report-engine", "legacy", "fake.yaml"]).report_engine == "legacy"

        # CLI cmd_run: --no-report wins over report_engine=report-context even
        # with cfg.report.auto=True and a valid snapshot; neither engine runs.
        out_cli = td / "cli_no_report"
        out_cli.mkdir()
        cfg = SimulationConfig.from_dict({"name": "clijob", "output_dir": str(out_cli)})
        cfg.report.auto = True
        cfg.report.format = "md"
        args = SimpleNamespace(yaml="fake.yaml", backend="auto", auto_mesh=False,
                               no_report=True, report_engine="report-context",
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        fake_result = {"success": True, "message": "mocked solve ok",
                       "name": cfg.name, "files": ["keep.txt"],
                       "snapshot_path": str(snap_path)}
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake_result), \
                mock.patch.object(report, "write_report",
                                  side_effect=AssertionError("legacy report must not run")), \
                mock.patch.object(RS, "export_report_files",
                                  side_effect=AssertionError("context report must not run")):
            rc, stdout, stderr = _run_cli(["run", "--no-report",
                                           "--approve", "--approved-by", "test",
                                           "--report-engine", "report-context", "fake.yaml"])
        assert rc == cli.EXIT_OK, (rc, stderr)
        summary = json.loads((out_cli / "clijob.result.json").read_text(encoding="utf-8"))
        assert summary["success"] is True
        assert summary["auto_report"] == {
            "requested": False, "ok": None, "files": [], "error": ""}
        assert summary["files"] == ["keep.txt"]
        assert sorted(p.name for p in out_cli.iterdir()) == ["clijob.result.json"]
        assert "report  :" not in stdout


def test_cli_report_export_success_json_aliases_options_and_pass():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")

        # Basic success: clean snapshot w/o stability -> context WARN but the
        # export succeeds and exits 0 with a parseable JSON summary.
        out1 = td / "cli_out1"
        rc, stdout, stderr = _run_cli(
            ["report-export", str(snap_path), "--out-dir", str(out1), "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary = json.loads(stdout)  # stdout must be pure parseable JSON
        _assert_ok_summary_shape(summary)
        assert summary["ok"] is True and summary["status"] == "completed_with_warnings"
        assert summary["context_status"] == "WARN"
        out = Path(summary["output"])
        man = Path(summary["manifest_path"])
        assert out.is_file() and out.parent == out1
        assert man.is_file() and man.parent == out1
        assert re.fullmatch(r"^c1_report_\d{8}T\d{6}Z\.md$", out.name), out.name
        assert _sha256(out) == summary["output_sha256"]
        assert out.stat().st_size == summary["output_bytes"]
        disk = json.loads(man.read_text(encoding="utf-8"))
        assert disk == summary["manifest"]
        assert disk["ok"] is True and disk["context_hash_matches"] is True
        assert disk["quality_status"] == "WARN"
        assert sorted(p.name for p in out1.iterdir()) == sorted([out.name, man.name])

        # Alias report-context works with explicit --out/--manifest.
        out2, man2 = td / "alias_report_context.md", td / "alias_report_context.manifest.json"
        rc, stdout, stderr = _run_cli(
            ["report-context", str(snap_path), "--out", str(out2),
             "--manifest", str(man2), "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary2 = json.loads(stdout)
        assert summary2["ok"] is True
        assert summary2["output"] == str(out2) and summary2["manifest_path"] == str(man2)
        assert out2.is_file() and man2.is_file()
        assert json.loads(man2.read_text(encoding="utf-8")) == summary2["manifest"]

        # Alias export-report works with --snapshot and default sibling manifest.
        out3 = td / "alias_export_report.md"
        rc, stdout, stderr = _run_cli(
            ["export-report", "--snapshot", str(snap_path), "--out", str(out3), "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary3 = json.loads(stdout)
        assert summary3["ok"] is True and Path(summary3["output"]) == out3
        assert Path(summary3["manifest_path"]) == out3.with_name(
            out3.stem + ".manifest.json")
        assert out3.is_file() and Path(summary3["manifest_path"]).is_file()

        # Options: --lang forwarded, --case-id sanitized for the default file
        # name, --no-manifest writes only the report and summary says so.
        out4 = td / "cli_out_options"
        rc, stdout, stderr = _run_cli(
            ["report-export", "--snapshot", str(snap_path), "--out-dir", str(out4),
             "--lang", "en", "--case-id", "A/B:C D", "--no-manifest", "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary4 = json.loads(stdout)
        assert summary4["ok"] is True
        assert summary4["manifest_path"] is None
        assert summary4["manifest"]["manifest_written"] is False
        out4_path = Path(summary4["output"])
        assert out4_path.parent == out4
        assert re.fullmatch(r"A_B_C_D_report_\d{8}T\d{6}Z\.md", out4_path.name), out4_path.name
        md4 = out4_path.read_text(encoding="utf-8")
        assert "- Language: en" in md4
        assert summary4["context_status"] == "WARN"
        assert list(out4.iterdir()) == [out4_path]

        # --run-dir + --plan + --stability are forwarded: complete matching
        # inputs give context PASS and status completed, still exit 0.
        plan, snaps, st, _ = _pass_fixture(td)
        run_dir = td / "run_cli_pass"
        run_dir.mkdir()
        for i, snap in enumerate(snaps):
            _write_json(run_dir / f"snap_{i}_result_snapshot.json", snap)
        plan_path = _write_json(td / "plan.json", plan)
        st_path = _write_json(td / "stability.json", st)
        out5, man5 = td / "cli_pass.md", td / "cli_pass.manifest.json"
        rc, stdout, stderr = _run_cli(
            ["report-export", "--run-dir", str(run_dir), "--plan", str(plan_path),
             "--stability", str(st_path), "--out", str(out5),
             "--manifest", str(man5), "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary5 = json.loads(stdout)
        assert summary5["ok"] is True
        assert summary5["context_status"] == "PASS", (
            summary5["context_status"], summary5["context_errors"])
        assert summary5["status"] == "completed"
        assert summary5["errors"] == [] and summary5["warnings"] == []
        assert out5.is_file() and man5.is_file()
        disk5 = json.loads(man5.read_text(encoding="utf-8"))
        assert disk5 == summary5["manifest"] and disk5["quality_status"] == "PASS"
        assert len(disk5["snapshot_hashes"]) == 3
        assert disk5["context_hash_matches"] is True

        # Positional run directory + --no-manifest also succeeds; context FAIL
        # is still an exported report -> exit 0 with FAIL in report and summary.
        out6 = td / "cli_dir_out"
        rc, stdout, stderr = _run_cli(
            ["report-export", str(run_dir), "--out-dir", str(out6),
             "--no-manifest", "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary6 = json.loads(stdout)
        assert summary6["ok"] is True and summary6["manifest_path"] is None
        assert not any(p.name.endswith(".manifest.json") for p in out6.iterdir())

        out7 = td / "cli_fail_context.md"
        rc, stdout, stderr = _run_cli(
            ["report-export", str(td / "not_here.json"), "--out", str(out7),
             "--no-manifest", "--json"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary7 = json.loads(stdout)
        assert summary7["ok"] is True and summary7["context_status"] == "FAIL"
        assert "snapshot_not_found" in _error_codes(summary7["context_errors"])
        md7 = out7.read_text(encoding="utf-8")
        assert "Overall context status: FAIL" in md7
        assert "Overall context status: PASS" not in md7

        # Human-readable (non-JSON) output still works and reports the paths.
        plain_dir = td / "plain_cli_out"
        rc, stdout, stderr = _run_cli(
            ["report-export", str(snap_path), "--out-dir", str(plain_dir)])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        assert "=== CFDAutoPipe report-export ===" in stdout
        assert "ok           : True" in stdout
        assert "context      : WARN" in stdout
        assert len(list(plain_dir.iterdir())) == 2

        # The old `report` subcommand still works unchanged (legacy md report).
        legacy_dir = td / "legacy_report_cmd"
        legacy_dir.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "oldrpt", "output_dir": str(legacy_dir)})
        with mock.patch.object(cli, "load_sim", return_value=cfg):
            rc, stdout, stderr = _run_cli(["report", "fake.yaml", "--format", "md"])
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        assert "wrote:" in stdout
        legacy_file = legacy_dir / "oldrpt_report.md"
        assert legacy_file.is_file()
        assert "CFD" in legacy_file.read_text(encoding="utf-8")


def test_cli_report_export_failure_exit1_keeps_old_files_and_nonjson_text():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")

        # Existing explicit output -> exit 1, old bytes untouched, no manifest
        # or temp files created alongside it.
        d1 = td / "cli_old_out"
        d1.mkdir()
        old_out = d1 / "report.md"
        old_out.write_bytes(b"OLD CLI REPORT DO NOT OVERWRITE\n")
        rc, stdout, stderr = _run_cli(
            ["report-export", str(snap_path), "--out", str(old_out), "--json"])
        assert rc == cli.EXIT_RUN == 1, (rc, stdout, stderr)
        summary = json.loads(stdout)
        assert summary["ok"] is False and summary["status"] == "failed"
        assert "output_exists" in _error_codes(summary["errors"]), summary["errors"]
        assert old_out.read_bytes() == b"OLD CLI REPORT DO NOT OVERWRITE\n"
        assert sorted(p.name for p in d1.iterdir()) == ["report.md"]
        assert summary["manifest"] is None and summary["manifest_path"] is None

        # Existing explicit manifest -> exit 1, old manifest unchanged, fresh
        # output path is not created (placeholder cleaned).
        d2 = td / "cli_old_man"
        d2.mkdir()
        old_man = d2 / "existing.manifest.json"
        old_man.write_bytes(b'{"status": "old", "keep": true}')
        fresh_out = d2 / "fresh.md"
        rc, stdout, stderr = _run_cli(
            ["report-export", str(snap_path), "--out", str(fresh_out),
             "--manifest", str(old_man), "--json"])
        assert rc == 1, (rc, stdout, stderr)
        summary2 = json.loads(stdout)
        assert summary2["ok"] is False
        assert "manifest_exists" in _error_codes(summary2["errors"]), summary2["errors"]
        assert old_man.read_bytes() == b'{"status": "old", "keep": true}'
        assert not fresh_out.exists()
        assert sorted(p.name for p in d2.iterdir()) == ["existing.manifest.json"]

        # No inputs at all -> exit 1, structured no_snapshot_inputs, nothing
        # written (nonexistent --out-dir is not even created).
        never = td / "cli_never_output"
        rc, stdout, stderr = _run_cli(
            ["report-export", "--out-dir", str(never), "--json"])
        assert rc == 1, (rc, stdout, stderr)
        summary3 = json.loads(stdout)
        assert summary3["ok"] is False
        assert _error_codes(summary3["errors"]) == ["no_snapshot_inputs"]
        assert not never.exists()

        # Non-JSON failure output prints a clear error line on stderr.
        rc, stdout, stderr = _run_cli(
            ["report-export", str(snap_path), "--out", str(old_out)])
        assert rc == 1
        assert "=== CFDAutoPipe report-export ===" in stdout
        assert "ok           : False" in stdout
        assert "error: output_exists:" in stderr
        assert old_out.read_bytes() == b"OLD CLI REPORT DO NOT OVERWRITE\n"


def test_cli_run_report_engine_legacy_default_and_opt_in_success_failure():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        snap_path, _ = _snapshot_file(td / "fx")

        def _capture_cmd(args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli.cmd_run(args)
            return rc, out.getvalue(), err.getvalue()

        # a) Default (args without report_engine attribute) keeps legacy md
        #    output and exact legacy auto_report shape; report_service is not
        #    called even though a snapshot_path is present in the result.
        out_def = td / "run_legacy_default"
        out_def.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "legacyjob", "output_dir": str(out_def)})
        cfg.report.auto = True
        cfg.report.format = "md"
        fake = {"success": True, "message": "mocked solve ok",
                "name": "legacyjob", "files": ["keep.txt"],
                "snapshot_path": str(snap_path)}
        args = SimpleNamespace(yaml="fake.yaml", backend="auto",
                               auto_mesh=False, no_report=False,
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake), \
                mock.patch.object(RS, "export_report_files",
                                  side_effect=AssertionError("default legacy must not call report_service")):
            rc, stdout, stderr = _capture_cmd(args)
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        leg_path = out_def / "legacyjob_report.md"
        assert leg_path.is_file()
        summary = json.loads((out_def / "legacyjob.result.json").read_text(encoding="utf-8"))
        assert summary["success"] is True and summary["message"] == "mocked solve ok"
        assert summary["auto_report"] == {
            "requested": True, "ok": True, "files": [str(leg_path)], "error": ""}
        assert summary["files"] == ["keep.txt", str(leg_path)]
        assert "report  :" in stdout
        assert sorted(p.name for p in out_def.iterdir()) == [
            "legacyjob.result.json", "legacyjob_report.md"]
        assert not list(out_def.glob("*.manifest.json"))

        # b) Explicit --report-engine legacy is identical to default.
        out_exp = td / "run_legacy_explicit"
        out_exp.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "legacyjob", "output_dir": str(out_exp)})
        cfg.report.auto = True
        cfg.report.format = "md"
        fake_exp = {"success": True, "message": "mocked solve ok",
                    "name": "legacyjob", "files": ["keep.txt"],
                    "snapshot_path": str(snap_path)}
        args = SimpleNamespace(yaml="fake.yaml", backend="auto", auto_mesh=False,
                               no_report=False, report_engine="legacy",
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake_exp), \
                mock.patch.object(RS, "export_report_files",
                                  side_effect=AssertionError("explicit legacy must not call report_service")):
            rc, stdout, stderr = _capture_cmd(args)
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        leg_path2 = out_exp / "legacyjob_report.md"
        assert leg_path2.is_file()
        summary2 = json.loads((out_exp / "legacyjob.result.json").read_text(encoding="utf-8"))
        assert summary2["auto_report"] == {
            "requested": True, "ok": True, "files": [str(leg_path2)], "error": ""}
        assert summary2["files"] == ["keep.txt", str(leg_path2)]
        assert sorted(p.name for p in out_exp.iterdir()) == [
            "legacyjob.result.json", "legacyjob_report.md"]

        # c) --report-engine report-context success: fresh timestamped report +
        #    manifest, exit 0, result.json carries the new auto_report and the
        #    report is appended to files; no legacy docx is produced.
        out_ok = td / "run_ctx_ok"
        out_ok.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "ctxjob", "output_dir": str(out_ok)})
        cfg.report.auto = True
        cfg.report.format = "docx"
        fake_ok = {"success": True, "message": "mocked solve ok",
                   "name": "ctxjob", "files": ["keep.txt"],
                   "snapshot_path": str(snap_path)}
        args = SimpleNamespace(yaml="fake.yaml", backend="auto", auto_mesh=False,
                               no_report=False, report_engine="report-context",
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake_ok):
            rc, stdout, stderr = _capture_cmd(args)
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        summary3 = json.loads((out_ok / "ctxjob.result.json").read_text(encoding="utf-8"))
        assert summary3["success"] is True and summary3["message"] == "mocked solve ok"
        info = summary3["auto_report"]
        assert info["requested"] is True and info["ok"] is True, info
        assert info["error"] == "" and info["engine"] == "report_context"
        assert info["status"] == "completed_with_warnings"
        assert info["context_status"] == "WARN"
        report_path = Path(info["output"])
        assert report_path.is_file() and report_path.parent == out_ok
        assert re.fullmatch(r"^c1_report_\d{8}T\d{6}Z\.md$", report_path.name), report_path.name
        assert info["files"] == [str(report_path)]
        manifest_path = Path(info["manifest_path"])
        assert manifest_path.is_file() and manifest_path.parent == out_ok
        assert summary3["files"] == ["keep.txt", str(report_path)]
        assert "report  :" in stdout
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["ok"] is True and manifest["context_hash"] == info["context_hash"]
        assert manifest["output_sha256"] == _sha256(report_path)
        assert sorted(p.name for p in out_ok.iterdir()) == sorted([
            "ctxjob.result.json", report_path.name, manifest_path.name])
        assert not list(out_ok.glob("*.docx"))

        # d) Opt-in report failure (solver result has no snapshot_path) is
        #    non-fatal: exit 0, success/message/files preserved, auto_report
        #    ok=False with an error, no report/manifest written.
        out_fail = td / "run_ctx_fail"
        out_fail.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "ctxfailjob", "output_dir": str(out_fail)})
        cfg.report.auto = True
        cfg.report.format = "docx"
        fake_fail = {"success": True, "message": "mocked solve ok",
                     "name": "ctxfailjob", "files": ["keep.txt"]}
        args = SimpleNamespace(yaml="fake.yaml", backend="auto", auto_mesh=False,
                               no_report=False, report_engine="report-context",
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake_fail), \
                mock.patch.object(report, "write_report",
                                  side_effect=AssertionError("legacy write_report must not run")):
            rc, stdout, stderr = _capture_cmd(args)
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        assert "report failed (non-fatal)" in stderr
        summary4 = json.loads((out_fail / "ctxfailjob.result.json").read_text(encoding="utf-8"))
        assert summary4["success"] is True and summary4["message"] == "mocked solve ok"
        info4 = summary4["auto_report"]
        assert info4["requested"] is True and info4["ok"] is False
        assert info4["files"] == [] and info4["error"]
        assert "snapshot" in info4["error"].lower()
        assert summary4["files"] == ["keep.txt"]
        assert sorted(p.name for p in out_fail.iterdir()) == ["ctxfailjob.result.json"]

        # e) Opt-in report service raising is caught by the hook and is also
        #    non-fatal for the run: exit 0, result.json records the failure.
        out_exc = td / "run_ctx_exc"
        out_exc.mkdir()
        cfg = SimulationConfig.from_dict({
            "name": "ctxexcjob", "output_dir": str(out_exc)})
        cfg.report.auto = True
        cfg.report.format = "docx"
        fake_exc = {"success": True, "message": "mocked solve ok",
                    "name": "ctxexcjob", "files": ["keep.txt"],
                    "snapshot_path": str(snap_path)}
        args = SimpleNamespace(yaml="fake.yaml", backend="auto", auto_mesh=False,
                               no_report=False, report_engine="report-context",
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", return_value=fake_exc), \
                mock.patch.object(RS, "export_report_files",
                                  side_effect=RuntimeError("ctx service exploded")):
            rc, stdout, stderr = _capture_cmd(args)
        assert rc == cli.EXIT_OK, (rc, stdout, stderr)
        assert "report failed (non-fatal)" in stderr
        summary5 = json.loads((out_exc / "ctxexcjob.result.json").read_text(encoding="utf-8"))
        assert summary5["success"] is True
        info5 = summary5["auto_report"]
        assert info5["requested"] is True and info5["ok"] is False and info5["files"] == []
        assert "RuntimeError: ctx service exploded" in info5["error"]
        assert summary5["files"] == ["keep.txt"]
        assert sorted(p.name for p in out_exc.iterdir()) == ["ctxexcjob.result.json"]


def test_architecture_service_standalone_and_hook_lazy_isolation():
    service_path = ROOT / "cfdautopipe" / "report_service.py"
    tree = ast.parse(service_path.read_text(encoding="utf-8"))
    forbidden_roots = {
        "ansys", "fluent", "pyfluent", "urllib", "requests", "socket",
        "httpx", "openai", "anthropic", "subprocess",
    }
    forbidden_modules = (
        "cfdautopipe.report", "cfdautopipe.report_hook",
        "cfdautopipe.service", "cfdautopipe.solve",
        "cfdautopipe.stability", "cfdautopipe.cli",
    )
    allowed_top = {
        "cfdautopipe", "__future__", "os", "re", "datetime", "pathlib", "typing",
    }
    raw_mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            raw_mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            raw_mods.add(base)
            if base == "cfdautopipe":
                raw_mods.update("cfdautopipe." + a.name for a in node.names)
    assert raw_mods, "expected report_service imports to be parsed"
    for m in raw_mods:
        top = m.split(".")[0]
        assert top not in forbidden_roots, (service_path.name, m)
        assert not any(m == fm or m.startswith(fm + ".")
                       for fm in forbidden_modules), (service_path.name, m)
        if top == "cfdautopipe":
            assert m in {"cfdautopipe", "cfdautopipe.report_context",
                         "cfdautopipe.report_exporters"}, (service_path.name, m)
        else:
            assert top in allowed_top, (service_path.name, m)

    # report_hook: top-level imports are stdlib only; the report_service import
    # is lazy and lives exclusively inside the opt-in report_context branch.
    hook_path = ROOT / "cfdautopipe" / "report_hook.py"
    hook_tree = ast.parse(hook_path.read_text(encoding="utf-8"))
    top_imports = []
    for node in hook_tree.body:
        if isinstance(node, ast.Import):
            top_imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            top_imports.append(node.module or "")
    assert top_imports, "expected report_hook top-level imports"
    assert all(m.split(".")[0] in {"__future__", "logging", "pathlib", "typing"}
               for m in top_imports), top_imports
    assert not any(m.startswith("cfdautopipe") for m in top_imports), top_imports

    service_import_sites = []

    class _ServiceImportVisitor(ast.NodeVisitor):
        def __init__(self):
            self.funcs = []

        def visit_FunctionDef(self, node):
            self.funcs.append(node.name)
            self.generic_visit(node)
            self.funcs.pop()

        def visit_Import(self, node):
            for a in node.names:
                if a.name == "cfdautopipe.report_service" or a.name.endswith(".report_service"):
                    service_import_sites.append(
                        (self.funcs[-1] if self.funcs else None, node.lineno))
            self.generic_visit(node)

        def visit_ImportFrom(self, node):
            base = node.module or ""
            names = [a.name for a in node.names]
            if ((base == "cfdautopipe" and "report_service" in names)
                    or base == "cfdautopipe.report_service"):
                service_import_sites.append(
                    (self.funcs[-1] if self.funcs else None, node.lineno))
            self.generic_visit(node)

    _ServiceImportVisitor().visit(hook_tree)
    assert service_import_sites, "expected the lazy report_service import in report_hook"
    assert all(fn == "_attach_report_context_report" for fn, _ in service_import_sites), (
        service_import_sites)

    # Fresh interpreter: report_service imports and exports successfully while
    # solver/report/stability/service/cli/network modules are made unimportable.
    script = textwrap.dedent(f"""
        import sys, tempfile
        from pathlib import Path
        sys.path.insert(0, {str(TESTS_DIR)!r})
        from test_report_context import _v2_snapshot
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fx = td / "fx"
            fx.mkdir()
            snap = _v2_snapshot(fx, "c1", 2.0, clean=True)
            blocked = [
                "ansys", "ansys.fluent.core", "fluent", "pyfluent",
                "cfdautopipe.report", "cfdautopipe.report_hook",
                "cfdautopipe.stability", "cfdautopipe.service",
                "cfdautopipe.service.solve", "cfdautopipe.solve",
                "cfdautopipe.cli", "requests", "urllib.request", "httpx",
            ]
            for m in blocked:
                sys.modules[m] = None
            from cfdautopipe import report_service as RS_local
            summary = RS_local.export_report_files([snap], output_dir=str(td / "out"))
            assert summary["ok"] is True, summary
            assert summary["output"] and Path(summary["output"]).is_file()
            assert summary["manifest_path"] and Path(summary["manifest_path"]).is_file()
            for m in blocked:
                assert sys.modules.get(m) is None, m
        print("service-isolated-ok")
    """)
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and "service-isolated-ok" in proc.stdout, (
        proc.stdout, proc.stderr)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        t0 = time.time()
        fn()
        print(f"  ok  {fn.__name__} ({time.time() - t0:.2f}s)")
    print(f"all report wiring tests passed ({len(fns)})")
