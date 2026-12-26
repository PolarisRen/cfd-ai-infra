"""Independent offline tests for the workbench job-progress store/projection.

Only stdlib + repository modules; temporary fixtures only (never writes the
real data root, never launches Fluent or holds the runtime lock).
Run: python tests/test_job_progress.py
"""
from __future__ import annotations

import base64
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import job_progress as JP  # noqa: E402


T0 = "2026-12-19T08:00:00Z"
T1 = "2026-12-19T08:00:10Z"
T2 = "2026-12-19T08:00:20Z"
T3 = "2026-12-19T08:00:30Z"
T4 = "2026-12-19T08:00:40Z"


def _meta(job_id, **extra):
    m = {
        "job_id": job_id,
        "study_id": "study_" + job_id,
        "study_title": "Trial " + job_id,
        "route": "B",
        "case_id": "case_" + job_id,
        "goal_summary": "QA fixture goal",
    }
    m.update(extra)
    return m


def _ev(seq, ev_type, ts, job_id="job_x", **fields):
    out = {"v": 1, "seq": seq, "ts": ts, "type": ev_type, "job_id": job_id}
    out.update(fields)
    return out


def _project(meta, events, now=T3, **kwargs):
    return JP.project_job_detail(meta, {"events": events}, now=now, **kwargs)


def _run_node(node, args, *, timeout=20):
    """Run Node with deterministic UTF-8 pipes (Windows ANSI code pages vary).

    Node always writes UTF-8 to pipes; decoding with the locale code page
    (GBK/cp936 on Chinese Windows) raises UnicodeDecodeError on non-ASCII
    stdout/stderr.  Pin both the pipe encoding and the child environment, and
    replace undecodable bytes so diagnostics can still be reported instead of
    masking the real assertion/exit code.
    """
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [node, *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env, timeout=timeout,
    )


def _clock(ts):
    return lambda: ts


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_progress_writer_atomic_meta_events_resume_and_strict_errors():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store = td / "store"
        w = JP.ProgressWriter(
            store, meta=_meta("job_fixed1"), clock=_clock(T0))
        assert w.job_id == "job_fixed1"
        assert not w.errors
        job_dir = store / "job_fixed1"
        assert sorted(p.name for p in store.iterdir()) == ["job_fixed1"]
        assert not any(".tmp" in p.name or ".staging" in p.name
                       for p in store.rglob("*"))
        meta_path = job_dir / "job_meta.json"
        ev_path = job_dir / "progress.jsonl"
        raw_meta = meta_path.read_bytes()
        assert b"\r\n" not in raw_meta and raw_meta.endswith(b"\n")
        meta_disk = _read_json(meta_path)
        assert meta_disk["schema_version"] == "cfd.job.v1"
        assert meta_disk["job_id"] == "job_fixed1"
        assert meta_disk["route"] == "B"
        assert not ev_path.exists()

        e1 = w.job_created(status="queued", ts=T0)
        e2 = w.status_changed("running", ts=T0)
        e3 = w.stage_started("iterate", ts=T0)
        e4 = w.stage_progress(
            "iterate", progress={"kind": "determinate", "current": 2,
                                 "target": 5, "unit": "iter"}, ts=T1)
        e5 = w.sample_batch(
            residuals={"continuity": [1e-2, 1e-3]}, iteration=2, ts=T1)
        e6 = w.heartbeat(ts=T1)
        e7 = w.warning("W_TEST", "test warning", ts=T1)
        e8 = w.artifact_available(
            {"id": "snap", "label": "snapshot.json", "kind": "snapshot",
             "status": "ready", "bytes": 128}, ts=T1)
        e9 = w.cleanup(status="done", cleanup_ok=True, residue_count=0, ts=T2)
        e10 = w.job_finished(
            "completed",
            outcome={"grade": "converged_unvalidated",
                     "convergence_claimed": True,
                     "verification_level": "strictly_converged"},
            iterations_completed=5, elapsed_s=20.0, ts=T2)
        lines = ev_path.read_text(encoding="utf-8").splitlines()
        assert [e["seq"] for e in (e1, e2, e3, e4, e5, e6, e7, e8, e9, e10)] == list(range(1, 11))
        assert len(lines) == 10
        parsed = [json.loads(line) for line in lines]
        assert [e["seq"] for e in parsed] == list(range(1, 11))
        assert all(e["job_id"] == "job_fixed1" and e["v"] == 1 for e in parsed)
        assert parsed[0]["type"] == "job_created" and parsed[0]["status"] == "queued"
        assert parsed[3]["progress"]["kind"] == "determinate"
        assert parsed[3]["progress"]["percent"] == 40.0
        assert parsed[9]["type"] == "job_finished"
        assert parsed[9]["outcome"]["grade"] == "converged_unvalidated"
        json.dumps(parsed, allow_nan=False)
        assert not any(".tmp" in p.name or ".staging" in p.name
                       for p in store.rglob("*"))

        # Reopening the identical job is allowed and resumes the sequence;
        # conflicting metadata is rejected without touching existing bytes.
        w2 = JP.ProgressWriter(
            store, meta=_meta("job_fixed1"), clock=_clock(T0))
        assert w2._last_seq == 10
        e11 = w2.heartbeat(ts=T3)
        assert e11["seq"] == 11
        assert len(ev_path.read_text(encoding="utf-8").splitlines()) == 11
        raw_events = ev_path.read_bytes()
        try:
            JP.ProgressWriter(
                store, meta=_meta("job_fixed1", study_id="different"),
                clock=_clock(T0))
        except JP.ProgressStoreError:
            pass
        else:
            raise AssertionError("conflicting existing job meta was accepted")
        assert meta_path.read_bytes() == raw_meta
        assert ev_path.read_bytes() == raw_events

        # Corrupt existing metadata is rejected, never overwritten.
        bad_dir = store / "job_corruptmeta"
        bad_dir.mkdir()
        (bad_dir / "job_meta.json").write_text("{not json", encoding="utf-8")
        try:
            JP.ProgressWriter(store, meta=_meta("job_corruptmeta"),
                              clock=_clock(T0))
        except JP.ProgressStoreError:
            pass
        else:
            raise AssertionError("corrupt existing meta was accepted")
        assert (bad_dir / "job_meta.json").read_text(encoding="utf-8") == "{not json"

        # Invalid job ids are rejected before any path operation.
        for bad_id in ("../escape", "/abs", "a/b", "a\\b", "..", ".",
                       ".hidden", "job with space", "x" * 81, "-dash"):
            try:
                JP.ProgressWriter(store, meta=_meta(bad_id), clock=_clock(T0))
            except JP.ProgressStoreError:
                pass
            else:
                raise AssertionError(f"invalid job id accepted: {bad_id!r}")
        assert not (td / "escape").exists()

        # Strict vs non-strict write/validation errors never raise in default
        # mode; strict mode raises after recording the error and leaves no
        # half-written line.
        wn = JP.ProgressWriter(store, meta=_meta("job_nonstrict"),
                               clock=_clock(T0))
        before = (store / "job_nonstrict" / "progress.jsonl")
        r = wn.status_changed("bogus_status", ts=T0)
        assert r is None and wn.errors
        r2 = wn.stage_finished("iterate", status="bogus", ts=T0)
        assert r2 is None and len(wn.errors) >= 2
        r3 = wn.job_finished("running", ts=T0)
        assert r3 is None and len(wn.errors) >= 3
        assert not before.exists()
        ok1 = wn.status_changed("running", ts=T0)
        assert ok1 and ok1["seq"] == 1
        size_before = before.stat().st_size
        oversized = wn.sample_batch(
            forces={"pad": "L" * 20000}, ts=T0)
        assert oversized is None and wn.errors
        assert before.stat().st_size == size_before
        ok2 = wn.heartbeat(ts=T1)
        assert ok2 and ok2["seq"] == 2

        ws = JP.ProgressWriter(store, meta=_meta("job_strict"),
                               clock=_clock(T0), strict=True)
        try:
            ws.status_changed("bogus_status", ts=T0)
        except JP.ProgressStoreError as exc:
            assert "invalid status" in str(exc)
        else:
            raise AssertionError("strict writer did not raise on invalid status")
        assert ws.errors
        assert not (store / "job_strict" / "progress.jsonl").exists()

        # Existing symlinked job directory is refused before writing.
        orig_symlink = Path.is_symlink
        target = store / "job_link"

        def fake_symlink(self):
            if str(self) == str(target):
                return True
            return orig_symlink(self)

        with mock.patch.object(Path, "is_symlink", new=fake_symlink):
            try:
                JP.ProgressWriter(store, meta=_meta("job_link"),
                                  clock=_clock(T0))
            except JP.ProgressStoreError:
                pass
            else:
                raise AssertionError("symlinked job dir was accepted")
        assert not target.exists()


def test_read_progress_events_tolerates_bad_lines_partial_duplicates_unknown():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        p = td / "progress.jsonl"
        good1 = json.dumps(_ev(1, "job_created", T0, job_id="j1", status="queued"))
        good2 = json.dumps(_ev(2, "status_changed", T0, job_id="j1", status="running"))
        bad_json = "{not valid json"
        non_dict = "[1, 2, 3]"
        no_seq = json.dumps({"type": "heartbeat", "job_id": "j1"})
        dup_seq = json.dumps(_ev(2, "heartbeat", T1, job_id="j1"))
        old_seq = json.dumps(_ev(1, "heartbeat", T1, job_id="j1"))
        gap_unknown = json.dumps(_ev(5, "future_event_v9", T1, job_id="j1",
                                     extra={"nested": [1, 2]}))
        wrong_job = json.dumps(_ev(6, "heartbeat", T1, job_id="other_job"))
        oversized = json.dumps(_ev(7, "heartbeat", T1, job_id="j1",
                                   pad="x" * 20000))
        trailing = '{"v":1,"seq":8,"type":"stage_progress"'
        raw = ("\n".join([good1, good2, bad_json, "", non_dict, no_seq,
                          dup_seq, old_seq, gap_unknown, wrong_job,
                          oversized]) + "\n" + trailing).encode("utf-8")
        p.write_bytes(raw)
        res = JP.read_progress_events(p, job_id="j1")
        assert res["file_present"] is True
        assert res["partial_log"] is True
        assert [e["seq"] for e in res["events"]] == [1, 2, 5]
        assert res["events"][2]["type"] == "future_event_v9"
        assert res["bad_lines"] == 3, res["bad_lines"]
        warnings = " | ".join(res["warnings"])
        assert "incomplete trailing" in warnings
        assert "duplicate progress seq 2" in warnings
        assert "seq 1" in warnings
        assert "seq gap 3..4" in warnings
        assert "mismatched job_id" in warnings
        assert "oversized progress event" in warnings
        assert "without valid seq" in warnings
        assert "malformed progress line" in warnings
        # Raw unknown events are tolerated; projection ignores them safely.
        detail = _project(_meta("j1", initial_status="queued"),
                          res["events"], now=T1)
        assert detail["status"] == "running"
        assert detail["revision"] == 5

        # Missing file and a directory are harmless.
        empty = JP.read_progress_events(td / "missing.jsonl")
        assert empty["events"] == [] and empty["file_present"] is False
        dir_res = JP.read_progress_events(td)
        assert dir_res["events"] == [] and dir_res["file_present"] is False

        # UTF-8 BOM + CRLF valid file.
        bom = td / "bom.jsonl"
        bom.write_bytes(("\ufeff" + good1 + "\r\n" + good2 + "\r\n").encode("utf-8"))
        rb = JP.read_progress_events(bom, job_id="j1")
        assert [e["seq"] for e in rb["events"]] == [1, 2]
        assert rb["bad_lines"] == 0 and rb["partial_log"] is False

        # Bounded tail read: drop split line, warn, only recent complete events.
        trunc = td / "large.jsonl"
        lines = [json.dumps(_ev(i, "heartbeat", f"2026-12-19T08:00:{i:02d}Z",
                                job_id="j1", message="m" * 80))
                 for i in range(1, 21)]
        trunc.write_text("\n".join(lines) + "\n", encoding="utf-8")
        rt = JP.read_progress_events(trunc, job_id="j1", max_bytes=300)
        assert rt["truncated"] is True
        assert rt["raw_bytes_read"] <= 300
        assert any("large" in w for w in rt["warnings"])
        assert rt["events"] and rt["events"][-1]["seq"] == 20
        assert all(e["seq"] >= 15 for e in rt["events"])
        assert rt["partial_log"] is False


def test_projection_stale_heartbeat_is_unknown_not_failure_and_terminal_freeze():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store_dir = td / "store"
        data_root = td / "data"
        data_root.mkdir()
        ws = JP.ProgressWriter(
            store_dir, meta=_meta("job_stale", initial_status="queued"),
            clock=_clock(T0))
        ws.job_created(status="queued", ts=T0)
        ws.status_changed("running", ts=T0)
        ws.stage_started("iterate", ts=T0)
        ws.stage_progress("iterate", progress={
            "kind": "determinate", "current": 2, "target": 10, "unit": "iter"}, ts=T0)
        ws.heartbeat(ts=T0)
        store = JP.JobStore(store_dir=store_dir, data_root=data_root,
                            reconstruct=False)
        stale = store.get_job("job_stale", now="2026-12-19T08:10:00Z")
        assert stale["ok"] is True
        j = stale["job"]
        assert j["status"] == "running"
        assert j["display_state"] == "unknown"
        assert j["heartbeat"]["state"] == "stale"
        assert j["heartbeat"]["age_s"] == 600.0
        assert j["error"] is None
        assert j["outcome"] == {"grade": "not_assessed",
                                "convergence_claimed": False,
                                "verification_level": None}
        assert j["warnings_count"] == 0
        assert j["finished_at"] is None
        assert "retryable_in_place" not in json.dumps(j)
        # Fresh heartbeat is still simply running/running, never stale.
        fresh = store.get_job("job_stale", now="2026-12-19T08:00:40Z")["job"]
        assert fresh["status"] == "running"
        assert fresh["display_state"] == "running"
        assert fresh["heartbeat"]["state"] == "fresh"
        assert fresh["heartbeat"]["age_s"] == 40.0
        # A stale terminal job never becomes unknown.
        term_old = store.get_job("job_stale", now="2026-12-20T08:00:00Z")["job"]
        assert term_old["status"] == "running"  # non-terminal still stale unknown
        assert term_old["display_state"] == "unknown"

        # Terminal job: later appended events must not change status, error,
        # cleanup, warnings, outcome, finished_at, or re-open stages.
        wt = JP.ProgressWriter(
            store_dir, meta=_meta("job_term", initial_status="queued"),
            clock=_clock(T0))
        wt.job_created(status="queued", ts=T0)
        wt.status_changed("running", ts=T0)
        wt.stage_started("iterate", ts=T1)
        wt.stage_progress("iterate", progress={"kind": "indeterminate"}, ts=T1)
        wt.job_finished(
            "failed", error={"code": "ORIGINAL_FAIL", "what_happened": "first failure",
                             "stage": "iterate"},
            cleanup={"cleanup_ok": False, "residue_count": 2,
                     "note": "original residue"},
            iterations_completed=4, ts=T2)
        # Late writes (a buggy/racing producer) after the terminal record.
        wt.status_changed("running", ts=T3)
        wt.stage_started("cleanup", ts=T3)
        wt.stage_progress("cleanup", progress={"kind": "determinate",
                                               "current": 1, "target": 1}, ts=T3)
        wt.warning("LATE_WARNING", "must be ignored", ts=T3)
        wt.error("LATE_ERROR", "must be ignored", ts=T3)
        wt.cleanup(status="done", cleanup_ok=True, residue_count=0, ts=T4)
        wt.job_finished("completed", outcome={
            "grade": "converged_unvalidated", "convergence_claimed": True},
            ts=T4)
        detail = store.get_job("job_term", now="2026-12-19T08:10:00Z")
        assert detail["ok"] is True
        tj = detail["job"]
        assert tj["status"] == "failed"
        assert tj["display_state"] == "failed"
        assert tj["outcome"]["grade"] == "none"
        assert tj["finished_at"] == T2
        assert tj["error"]["code"] == "ORIGINAL_FAIL"
        assert "first failure" in tj["error"]["what_happened"]
        assert tj["cleanup"]["cleanup_ok"] is False
        assert tj["cleanup"]["residue_count"] == 2
        assert tj["warnings_count"] == 0 and tj["warnings"] == []
        assert tj["iterations_completed"] == 4
        stages = {s["id"]: s for s in tj["stages"]}
        assert stages["iterate"]["status"] == "failed"
        assert stages["cleanup"]["status"] == "not_run"
        # Transition to terminal via status_changed also freezes the job.
        wt2 = JP.ProgressWriter(
            store_dir, meta=_meta("job_term2", initial_status="queued"),
            clock=_clock(T0))
        wt2.job_created(status="queued", ts=T0)
        wt2.status_changed("completed", ts=T1)
        wt2.status_changed("failed", ts=T2)
        wt2.error("LATE", "ignored", ts=T3)
        tj2 = store.get_job("job_term2", now="2026-12-19T08:10:00Z")["job"]
        assert tj2["status"] == "completed"
        # A bare completed status with no strict convergence evidence cannot
        # display plain "completed"; later failed/error events still ignored.
        assert tj2["display_state"] == "completed_with_warnings"
        assert tj2["finished_at"] == T1
        assert tj2["error"] is None
        assert tj2["cleanup"]["cleanup_ok"] is None


def test_projection_grade_rules_only_strict_converged_warning_free_is_green():
    meta = _meta("job_grade", initial_status="queued")

    def run(status, outcome, warnings=(), error=None, cleanup=None):
        events = [_ev(1, "job_created", T0, job_id="job_grade", status="queued"),
                  _ev(2, "status_changed", T0, job_id="job_grade", status="running")]
        for i, w in enumerate(warnings, start=1):
            events.append(_ev(3, "warning", T1, job_id="job_grade",
                              code="W%d" % i, message=w))
        events.append(_ev(10, "job_finished", T2, job_id="job_grade",
                          status=status, outcome=outcome, error=error,
                          cleanup=cleanup))
        return _project(meta, events, now=T3)

    strict = {"grade": "converged_unvalidated",
              "convergence_claimed": True,
              "verification_level": "strictly_converged"}
    d = run("completed", strict)
    assert d["status"] == "completed"
    assert d["outcome"]["grade"] == "converged_unvalidated"
    assert d["outcome"]["convergence_claimed"] is True
    assert d["warnings_count"] == 0
    # A single warning revokes green.
    d_warn = run("completed", strict, warnings=["one caveat"])
    assert d_warn["outcome"]["grade"] == "warning"
    assert d_warn["warnings_count"] == 1
    # completed_with_warnings can never retain green, even without warnings.
    d_cww = run("completed_with_warnings", strict)
    assert d_cww["outcome"]["grade"] in ("warning", "unconverged", "diagnostic_only")
    assert d_cww["outcome"]["grade"] != "converged_unvalidated"
    # diagnostic_only is explicitly non-green.
    diag = {"grade": "diagnostic_only", "convergence_claimed": False,
            "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY"}
    d_diag = run("completed", diag)
    assert d_diag["outcome"]["grade"] == "diagnostic_only"
    # failed/cancelled always have no usable outcome.
    for st in ("failed", "cancelled"):
        d_bad = run(st, strict,
                    error={"code": "E", "what_happened": "failed", "stage": "iterate"}
                    if st == "failed" else None)
        assert d_bad["outcome"]["grade"] == "none"
    # No strict evidence / contradictory claimed grade must never be green.
    forged_no_claim = {"grade": "converged_unvalidated",
                       "convergence_claimed": False,
                       "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY"}
    forged_diag = {"grade": "converged_unvalidated",
                   "convergence_claimed": True,
                   "verification_level": "diagnostic_only"}
    for label, outcome in (("no_claim_diag", forged_no_claim),
                           ("claimed_diag", forged_diag)):
        d_forge = run("completed", outcome)
        assert d_forge["outcome"]["grade"] != "converged_unvalidated", (
            label, d_forge["outcome"])
        assert d_forge["outcome"]["grade"] in (
            "diagnostic_only", "warning", "unconverged", "none"), (
            label, d_forge["outcome"])
    # Convergence claimed with no warning, no diagnostic/smoke level and no
    # blocker is the one legitimate green state; any warning revokes it.
    no_level = {"grade": "converged_unvalidated",
                "convergence_claimed": True}
    d_no_level = run("completed", no_level)
    assert d_no_level["outcome"]["grade"] == "converged_unvalidated"
    assert d_no_level["display_state"] == "completed"
    assert run("completed", no_level, warnings=["caveat"])["outcome"]["grade"] == "warning"
    # No outcome supplied and no convergence claimed => not green.
    d_none = run("completed", None)
    assert d_none["outcome"]["grade"] != "converged_unvalidated"
    assert d_none["outcome"]["grade"] in ("unconverged", "warning")


def _seed_job(store_dir, job_id, status, ts, *, route="B", study_id="study_one"):
    meta = _meta(job_id, study_id=study_id, study_title="Study " + job_id,
                 route=route)
    w = JP.ProgressWriter(store_dir, meta=meta, clock=_clock(ts))
    w.job_created(status="queued", ts=ts)
    if status in ("pending_approval", "queued"):
        w.status_changed(status, ts=ts)
        return w
    w.status_changed("running", ts=ts)
    if status == "running":
        w.stage_started("iterate", ts=ts)
        w.heartbeat(ts=ts)
        return w
    if status == "completed":
        outcome = {"grade": "converged_unvalidated",
                   "convergence_claimed": True,
                   "verification_level": "strictly_converged"}
        w.job_finished("completed", outcome=outcome, ts=ts)
    elif status == "completed_with_warnings":
        w.job_finished("completed_with_warnings",
                       outcome={"grade": "diagnostic_only",
                                "convergence_claimed": False,
                                "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY"},
                       ts=ts)
    elif status == "failed":
        w.job_finished("failed",
                       error={"code": "E_TEST", "what_happened": "fixture failure",
                              "stage": "iterate"},
                       cleanup={"cleanup_ok": False, "residue_count": 1},
                       ts=ts)
    elif status == "cancelled":
        w.job_finished("cancelled", ts=ts)
    else:
        raise AssertionError(status)
    return w


def test_job_store_list_filters_cursor_order_limits_and_warnings():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store_dir = td / "store"
        data_root = td / "data"
        data_root.mkdir()

        def ts(minute):
            return f"2026-12-19T08:{minute:02d}:00Z"

        # 2 active + 6 terminal on route B + 1 terminal on route A.
        _seed_job(store_dir, "job_b_run2", "running", ts(3), study_id="s1")
        _seed_job(store_dir, "job_b_run1", "running", ts(7), study_id="s1")
        _seed_job(store_dir, "job_b_cmp", "completed", ts(6), study_id="s1")
        _seed_job(store_dir, "job_b_cww", "completed_with_warnings", ts(5),
                  study_id="s2")
        _seed_job(store_dir, "job_b_fail", "failed", ts(4), study_id="s2")
        _seed_job(store_dir, "job_b_cancel", "cancelled", ts(2), study_id="s2")
        _seed_job(store_dir, "job_b_cmp2", "completed", ts(1), study_id="s1")
        _seed_job(store_dir, "job_b_fail2", "failed", ts(9), study_id="s1")
        _seed_job(store_dir, "job_a_fail", "failed", ts(8), route="A",
                  study_id="sA")
        store = JP.JobStore(store_dir=store_dir, data_root=data_root,
                            reconstruct=False)
        now = "2026-12-19T08:20:00Z"

        ls = store.list_jobs(status="all", limit=2, now=now)
        assert ls["ok"] is True and ls["schema_version"] == "workbench.jobs.v1"
        assert ls["applied_filters"]["status"] == "all"
        assert ls["applied_filters"]["limit"] == 2
        assert ls["active_count"] == 2
        assert len(ls["jobs"]) == 2 and ls["next_cursor"]
        seen = []
        cursor = None
        pages = 0
        all_order = []
        while True:
            page = store.list_jobs(status="all", limit=2, cursor=cursor, now=now)
            assert page["ok"] is True
            pages += 1
            ids = [j["job_id"] for j in page["jobs"]]
            assert len(ids) <= 2
            all_order.extend(ids)
            seen.extend(ids)
            cursor = page["next_cursor"]
            if not cursor:
                break
            assert pages < 10
        assert pages == 5, pages
        assert len(seen) == len(set(seen)) == 9
        assert set(seen) == {
            "job_b_run2", "job_b_run1", "job_b_cmp", "job_b_cww",
            "job_b_fail", "job_b_cancel", "job_b_cmp2", "job_b_fail2",
            "job_a_fail"}
        # Active first, each group sorted desc updated; route-A job has 08:08
        # so it leads terminals.
        assert all_order[:2] == ["job_b_run1", "job_b_run2"]
        assert all_order[2:7] == ["job_b_fail2", "job_a_fail", "job_b_cmp",
                                  "job_b_cww", "job_b_fail"]

        # Default active mode: 2 active + up to 5 recent terminals, count=2.
        active = store.list_jobs(status="active", limit=50, now=now)
        assert active["ok"] is True
        assert active["applied_filters"]["status"] == "active"
        assert active["active_count"] == 2
        assert len(active["jobs"]) == 7
        assert [j["job_id"] for j in active["jobs"][:2]] == [
            "job_b_run1", "job_b_run2"]
        assert all(not j["job_id"].startswith("job_x") for j in active["jobs"])

        # Route filter is case-insensitive and unknown route/status warn.
        ra = store.list_jobs(status="all", route="a", now=now)
        assert [j["job_id"] for j in ra["jobs"]] == ["job_a_fail"]
        assert ra["applied_filters"]["route"] == "A"
        rz = store.list_jobs(status="all", route="Z", limit=50, now=now)
        assert rz["ok"] is True and len(rz["jobs"]) == 9
        assert rz["applied_filters"]["route"] is None
        assert "unknown route filter ignored" in rz["warnings"]
        bogus = store.list_jobs(status="bogus", now=now)
        assert bogus["applied_filters"]["status"] == "active"
        assert "unknown status filter; applied active" in bogus["warnings"]
        assert bogus["active_count"] == 2

        # Limit edge cases: <=0/invalid/bool -> 20, large -> capped 50.
        for bad_lim in (0, -3, "abc", None, True):
            r = store.list_jobs(status="all", limit=bad_lim, now=now)
            assert r["applied_filters"]["limit"] == 20, (bad_lim,
                                                        r["applied_filters"])
        r999 = store.list_jobs(status="all", limit=999, now=now)
        assert r999["applied_filters"]["limit"] == 50
        assert len(r999["jobs"]) == 9

        # Ordering options accepted; invalid order falls back to updated.
        for order in ("updated", "started", "status", "evil"):
            r = store.list_jobs(status="all", limit=50, order=order, now=now)
            assert r["ok"] is True and len(r["jobs"]) == 9
            expect = order if order in ("updated", "started", "status") else "updated"
            assert r["applied_filters"]["order"] == expect
        assert [j["job_id"] for j in store.list_jobs(
            status="all", limit=50, order="status", now=now)["jobs"]][:2] == [
            "job_b_run1", "job_b_run2"]

        # Invalid cursors are ignored with a warning, valid empty-page cursor
        # returns no jobs without error.
        for bad_cur in ("!!!notbase64", "e30=", base64.urlsafe_b64encode(
                b'{"o":-1}').decode().rstrip("="), base64.urlsafe_b64encode(
                b'{"o":"x"}').decode().rstrip("=")):
            r = store.list_jobs(status="all", limit=2, cursor=bad_cur, now=now)
            assert r["ok"] is True and len(r["jobs"]) == 2, bad_cur
            assert "invalid cursor ignored" in r["warnings"]
        beyond = base64.urlsafe_b64encode(b'{"o":999}').decode().rstrip("=")
        rb = store.list_jobs(status="all", limit=2, cursor=beyond, now=now)
        assert rb["ok"] is True and rb["jobs"] == [] and rb["next_cursor"] is None

        # Empty/missing store remains a valid empty projection.
        empty_store = JP.JobStore(store_dir=td / "nostore", data_root=data_root,
                                  reconstruct=False)
        re = empty_store.list_jobs(status="all", now=now)
        assert re["ok"] is True and re["jobs"] == []
        assert re["reporting"]["enabled"] is False
        assert re["reporting"]["mode"] == "not_reported"


def test_store_rejects_hidden_symlink_invalid_paths_and_never_reads_outside():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store_dir = td / "store"
        data_root = td / "data"
        data_root.mkdir()
        _seed_job(store_dir, "job_ok", "completed", T2)
        # Hidden directory with valid meta that must never be enumerated.
        hidden = store_dir / ".hidden_job"
        hidden.mkdir()
        (hidden / "job_meta.json").write_text(json.dumps(
            _meta(".hidden_job", study_title="SECRET_HIDDEN_MARKER")),
            encoding="utf-8")
        # Invalid directory names (space, dot, overlong) are skipped.
        for bad_name, marker in (("bad name", "SECRET_SPACE_MARKER"),
                                 ("job.with@colon", "SECRET_DOTS_MARKER"),
                                 ("x" * 90, "SECRET_LONG_MARKER"),
                                 ("-leading", "SECRET_DASH_MARKER")):
            d = store_dir / bad_name
            if d.exists():
                continue
            d.mkdir()
            (d / "job_meta.json").write_text(json.dumps(
                _meta(bad_name, study_title=marker)), encoding="utf-8")
        # Symlinked job directory must be skipped.
        link_dir = store_dir / "job_link"
        link_dir.mkdir()
        (link_dir / "job_meta.json").write_text(json.dumps(
            _meta("job_link", study_title="SECRET_SYMLINK_MARKER")),
            encoding="utf-8")
        orig_symlink = Path.is_symlink

        def fake_symlink(self):
            if str(self) == str(link_dir):
                return True
            return orig_symlink(self)

        with mock.patch.object(Path, "is_symlink", new=fake_symlink):
            store = JP.JobStore(store_dir=store_dir, data_root=data_root,
                                reconstruct=False)
            ls = store.list_jobs(status="all", now=T3)
        json_ls = json.dumps(ls, ensure_ascii=False)
        assert ls["ok"] is True
        assert [j["job_id"] for j in ls["jobs"]] == ["job_ok"]
        for secret in ("SECRET_HIDDEN_MARKER", "SECRET_SPACE_MARKER",
                       "SECRET_DOTS_MARKER", "SECRET_LONG_MARKER",
                       "SECRET_DASH_MARKER", "SECRET_SYMLINK_MARKER",
                       str(store_dir)):
            assert secret not in json_ls, secret

        # A symlinked store root itself is treated as unavailable.
        with mock.patch.object(Path, "is_symlink", new=lambda self: True):
            outlined = store.list_jobs(status="all", now=T3)
        assert outlined["ok"] is True and outlined["jobs"] == []
        assert outlined["reporting"]["store_present"] is False

        # Outside secret cannot be addressed through traversal/absolute ids.
        outside = td / "outside"
        outside.mkdir()
        (outside / "job_meta.json").write_text(json.dumps(
            _meta("job_outside", study_title="SECRET_OUTSIDE_MARKER")),
            encoding="utf-8")
        bad_ids = (
            "../outside", "..\\outside", "/etc/passwd", "C:\\Windows\\win.ini",
            "job_ok/../../outside", ".hidden_job", "job with space", "",
            "x" * 90, None, 123, True, ["../outside"], {"path": "../outside"},
        )
        for bad_id in bad_ids:
            got = store.get_job(bad_id, now=T3)
            assert got == {"ok": False, "not_found": True, "message": "not found"}, (
                bad_id, got)
            assert "SECRET_OUTSIDE_MARKER" not in json.dumps(got)
        assert store.get_job("job_missing_ok", now=T3) == {
            "ok": False, "not_found": True, "message": "not found"}
        assert store.get_job("job_ok", now=T3)["job"]["job_id"] == "job_ok"

        # Reconstructed runs: only allowlisted run dirs under runs/route_b;
        # hidden/symlink/malformed runs are skipped, never executed.
        route_b = data_root / "runs" / "route_b"
        good_run = route_b / "trial_x" / "run_ok"
        good_run.mkdir(parents=True)
        (good_run / "_result.json").write_text(json.dumps({
            "ok": True, "trial_id": "trial_x_ok", "status": "done",
            "started_at": T0, "finished_at": T2, "warnings": []}),
            encoding="utf-8")
        (good_run / "_snapshot.json").write_text(json.dumps({
            "case": {"case_id": "c1", "name": "c1"},
            "run": {"status": "success", "finished_at": T2},
            "quality": {"status": "PASS", "checks": {}}}),
            encoding="utf-8")
        hidden_run = route_b / ".hidden_runs" / "run_hidden"
        hidden_run.mkdir(parents=True)
        (hidden_run / "_result.json").write_text(json.dumps({
            "ok": True, "trial_id": "SECRET_RUN_HIDDEN"}), encoding="utf-8")
        bad_link_run = route_b / "trial_x" / "run_link"
        bad_link_run.mkdir()
        (bad_link_run / "_result.json").write_text(json.dumps({
            "ok": True, "trial_id": "SECRET_RUN_LINK"}), encoding="utf-8")

        def fake_symlink2(self):
            if str(self) == str(bad_link_run) or str(self) == str(route_b / ".hidden_runs"):
                return True
            return orig_symlink(self)

        recon_store = JP.JobStore(store_dir=td / "empty_store",
                                  data_root=data_root, reconstruct=True)
        with mock.patch.object(Path, "is_symlink", new=fake_symlink2):
            rl = recon_store.list_jobs(status="all", limit=50, now=T3)
        rjson = json.dumps(rl, ensure_ascii=False)
        assert rl["ok"] is True
        assert len(rl["jobs"]) == 1, rl["jobs"]
        rj = rl["jobs"][0]
        assert rj["reconstructed"] is True
        assert rj.get("timeline_confidence") == "reconstructed_final_only"
        assert "SECRET_RUN_HIDDEN" not in rjson and "SECRET_RUN_LINK" not in rjson
        assert str(data_root) not in rjson
        rid = rj["job_id"]
        got = recon_store.get_job(rid, now=T3)
        assert got["ok"] is True and got["job"]["source"] == "reconstructed_final_only"


def test_log_and_text_sanitization_paths_secrets_bounded_40_and_formulas():
    # Secrets, email and Windows/POSIX absolute paths are redacted.
    secret_line = (
        "password=hunter2 token=plain-token Authorization: Bearer sk-"
        "ABCDEFGHIJKLMNOPQRSTUVWX gh p".replace(" gh p", "") +
        " ghp_ABCDEFGHIJKLMNOPQRSTUVWX123456 "
        "AKIAABCDEFGHIJKLMNOP alice@example.com")
    out = JP.sanitize_text(secret_line)
    for raw in ("hunter2", "plain-token", "sk-ABCDEF",
                "ghp_ABCDEF", "AKIAABCDEFGHIJKLMNOP",
                "alice@example.com"):
        assert raw not in out, (raw, out)
    assert "<redacted>" in out or "<redacted-secret>" in out
    assert "<redacted-email>" in out

    paths = {
        "win_backslash": ("open C:\\Users\\alice\\secret\\file.txt done",
                          "C:\\Users\\alice"),
        "win_forward": ("open E:/data/foo/bar.log done", "E:/data/foo"),
        "unc": ("read \\\\server\\share\\folder\\secret.log done",
                "\\\\server\\share"),
        "posix": ("open /home/alice/private/run.log done", "/home/alice"),
        "posix_var": ("open /var/log/cfd/run.log done", "/var/log/cfd"),
    }
    for label, (raw, forbidden) in paths.items():
        cleaned = JP.sanitize_text(raw)
        assert forbidden not in cleaned, (label, cleaned)
        assert "<path>" in cleaned, (label, cleaned)
        assert cleaned.endswith(" done"), (label, cleaned)

    # Normal Chinese slashes, operating conditions, relative paths and
    # formula labels must not be mangled.
    benign = ("中文/斜杠 工况 A-12/攻角/系数 公式 C_L/D 和 C_m/C_D "
              "标签 pressure/temperature ratio 3/4 src/foo/bar.py logs\\run.txt")
    assert JP.sanitize_text(benign) == benign
    ansi = "\x1b[31mred\x1b[0m\x07 bell\x00 nul"
    cleaned_ansi = JP.sanitize_text(ansi)
    assert "red" in cleaned_ansi and "bell" in cleaned_ansi
    assert "\x1b" not in cleaned_ansi and "\x07" not in cleaned_ansi
    assert "\x00" not in cleaned_ansi
    # Long strings are capped.
    assert len(JP.sanitize_text("x" * 2000, max_len=600)) == 600
    assert len(JP.sanitize_text("x" * 2000, max_len=20)) == 20

    # At most 40 non-empty sanitized lines, preserving the last 40.
    lines = [f"line {i:02d} password=secret{i} /home/user/run/file{i}.log"
             for i in range(60)]
    kept = JP.sanitize_log_lines(lines)
    assert len(kept) == 40
    assert kept[0].startswith("line 20")
    assert kept[-1].startswith("line 59")
    for line in kept:
        assert "secret" not in line.replace("password=<redacted>", "")
        assert "/home/user" not in line and "<path>" in line

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        logp = td / "transcript.txt"
        raw_lines = []
        for i in range(55):
            raw_lines.append(
                f"\x1b[32mline {i:02d}\x1b[0m user{i}@example.com "
                f"password=p{i} /home/alice/work/file{i}.log")
        logp.write_text("\n\n".join(raw_lines) + "\n\n", encoding="utf-8")
        tail = JP.tail_log_file(logp)
        assert tail["available"] is True
        assert tail["total_returned"] == len(tail["lines"]) == 40
        assert tail["truncated"] is True
        assert tail["captured_at"]
        assert tail["lines"][0].startswith("line 15")
        assert tail["lines"][-1].startswith("line 54")
        joined = "\n".join(tail["lines"])
        for raw in ("@example.com", "/home/alice", "password=p",
                    "\x1b"):
            assert raw not in joined, raw
        assert "<path>" in joined and "<redacted-email>" in joined
        # Missing/empty tail is safely unavailable.
        missing = JP.tail_log_file(td / "missing.txt")
        assert missing["available"] is False and missing["lines"] == []
        empty = td / "empty.log"
        empty.write_text("\n \n", encoding="utf-8")
        e = JP.tail_log_file(empty)
        assert e["available"] is True and e["lines"] == []
        assert e["total_returned"] == 0


def _extract_js_function(src, name):
    start = src.index(f"function {name}(")
    brace = src.index("{", start)
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced function extraction")


def test_public_frontend_client_tabs_states_and_readonly_contract():
    """Public UI variant keeps the read-only tab set and honest status copy."""
    client = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
    src = client.read_text(encoding="utf-8")
    for token in (
        "const TAB_IDS = ['tasks', 'archive', 'knowledge', 'maps', 'assets'];",
        '"tabTasks": "运行进度"',
        '"tabArchive": "验证归档"',
        '"tabKnowledge": "知识与预检"',
        '"tabMaps": "知识地图"',
        '"tabAssets": "产物与环境"',
        '"stCompleted": "计算完成 · 已收敛（仍需人工复核）"',
        '"stCompletedDesc": "只有严格收敛且无警告的完成态使用绿色；结论仍需人工复核适用范围。"',
        '"detailNoRetryButtons": "本页是只读观察：没有重试、批准、取消或运行按钮。重试需修复后由你重新授权，以新 job 运行。"',
        '"stCompleted": "Completed · converged (manual review still required)"',
    ):
        assert token in src, token
    # The public client surfaces only the local API base and no private/internal markers.
    assert "ANSR" not in src and "ansr_sb" not in src and "/api/ansr" not in src
    assert "ARL-4929" not in src and "arl4929" not in src


def test_job_solver_classification_is_additive_and_legacy_compatible():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        store_dir = td / "store"
        data_root = td / "data"
        data_root.mkdir()
        cases = [
            ("job_star_explicit", {"solver": "STAR-CCM+"}, "starccm"),
            ("job_star_owner", {"owner_label": "starccm_sphere_e2e.py"}, "starccm"),
            ("job_star_study", {"study_id": "starccm_cylinder_3d"}, "starccm"),
            ("job_star_case", {"case_id": "starccm_sphere_sst"}, "starccm"),
            ("job_bull", {"study_id": "bull2013_bfs_2d", "owner_label": "run_bfs_fluent.py"}, "fluent"),
            ("job_rae", {"study_id": "rae2822_2d", "owner_label": "run_rae2822_sa.py"}, "fluent"),
            ("job_legacy", {}, "fluent"),
        ]
        for jid, extra, expected in cases:
            meta = _meta(jid, **extra)
            w = JP.ProgressWriter(store_dir, meta=meta, clock=_clock(T2))
            w.job_created(status="queued", ts=T2)
            disk = json.loads((store_dir / jid / "job_meta.json").read_text(encoding="utf-8"))
            assert disk.get("solver") == expected, (jid, disk.get("solver"))
        # Simulate legacy persisted metadata written before the additive solver field.
        for jid in ("job_legacy", "job_star_owner"):
            mp = store_dir / jid / "job_meta.json"
            doc = json.loads(mp.read_text(encoding="utf-8"))
            doc.pop("solver", None)
            mp.write_text(json.dumps(doc), encoding="utf-8")
        store = JP.JobStore(store_dir=store_dir, data_root=data_root, reconstruct=False)
        ls = store.list_jobs(status="all", limit=50, now=T3)
        assert ls["ok"] is True and len(ls["jobs"]) == len(cases)
        by = {j["job_id"]: j for j in ls["jobs"]}
        for jid, extra, expected in cases:
            assert by[jid]["solver"] == expected, (jid, by[jid].get("solver"))
            det = store.get_job(jid, now=T3)
            assert det["ok"] is True and det["job"]["solver"] == expected, (jid, det.get("job", {}).get("solver"))
        # Legacy metadata without solver is inferred at read time, never rewritten.
        assert "solver" not in json.loads((store_dir / "job_legacy" / "job_meta.json").read_text(encoding="utf-8"))
        assert "solver" not in json.loads((store_dir / "job_star_owner" / "job_meta.json").read_text(encoding="utf-8"))


def test_job_title_parts_three_part_known_and_unknown_fallback():
    bull = {
        "study_id": "bull2013_bfs_2d",
        "study_title": "Bull 2013 Ch.4 2D BFS Re=132000 - standard k-epsilon + SWF (medium_r3)",
        "case_label": "bull2013_bfs_2d_medium_r3_kepsilon_swf",
        "case_id": "bull2013_bfs_2d_medium_r3_kepsilon_swf",
        "iterations_completed": 1600,
    }
    parts = JP.build_job_title_parts(bull)
    assert parts["problem"]["zh"] == "二维后台阶分离流（Re=132,000）", parts
    assert parts["problem"]["en"] == "2D backward-facing step separation flow (Re=132,000)", parts
    assert parts["project"] == "bull2013_bfs_2d", parts
    assert parts["detail"] == "medium_r3 · standard k-epsilon + SWF · 1600 iter", parts
    assert JP.job_display_title(parts, "zh") == (
        "二维后台阶分离流（Re=132,000） · bull2013_bfs_2d · medium_r3 · standard k-epsilon + SWF · 1600 iter")
    assert JP.job_display_title(parts, "en") == (
        "2D backward-facing step separation flow (Re=132,000) · bull2013_bfs_2d · medium_r3 · standard k-epsilon + SWF · 1600 iter")

    rae = {
        "study_id": "rae2822_2d",
        "study_title": "RAE2822 2D SA continuation — Case10 M=0.729 α=2.31° — sa_case10_floor30_cont1200",
        "case_label": "rae2822_2d_sa_sa_case10_floor30_cont1200",
        "iterations_completed": 2700,
    }
    rparts = JP.build_job_title_parts(rae)
    assert rparts["problem"]["zh"] == "RAE2822 二维跨音速翼型", rparts
    assert rparts["problem"]["en"] == "RAE2822 2D transonic airfoil", rparts
    assert rparts["project"] == "rae2822_2d", rparts
    assert rparts["detail"] == "Case 10 · M=0.729 · α=2.31° · 2700 iter", rparts

    for sid, zh, en in (
        ("naca0012_2d", "NACA 0012 二维翼型 SST", "NACA 0012 2D airfoil SST"),
        ("cylinder2d_re100", "二维圆柱绕流 Re=100", "2D cylinder flow Re=100"),
        ("starccm_sphere_3d", "三维球体外流", "3D sphere external flow"),
        ("starccm_cylinder_3d", "三维圆柱外流", "3D cylinder external flow"),
    ):
        p = JP.build_job_title_parts({"study_id": sid, "study_title": "old title"})
        assert p["problem"]["zh"] == zh and p["problem"]["en"] == en, (sid, p)

    unk = JP.build_job_title_parts({
        "study_id": "custom_study", "study_title": "My Study — My Study",
        "case_label": "case_a", "iterations_completed": 12,
    })
    assert unk["problem"] == {"zh": "My Study", "en": "My Study"}, unk
    assert unk["project"] == "custom_study", unk
    assert unk["detail"] == "case_a · 12 iter", unk
    assert JP.job_display_title(unk, "zh") == "My Study · custom_study · case_a · 12 iter"

    meta = _meta("job_title_bull", study_id="bull2013_bfs_2d",
                 study_title=bull["study_title"], case_label=bull["case_label"],
                 case_id=bull["case_id"])
    job = JP.project_job_detail(meta, {"events": [], "iterations_override": 1600}, now=T3)
    # Original study_title stays intact for old consumers/tests.
    assert job["study_title"] == bull["study_title"]
    assert job["title_parts"]["problem"]["zh"] == "二维后台阶分离流（Re=132,000）"
    assert job["title_parts"]["project"] == "bull2013_bfs_2d"
    assert job["title_parts"]["detail"] == "medium_r3 · standard k-epsilon + SWF · 1600 iter"
    assert job["display_title"].startswith("二维后台阶分离流（Re=132,000） · bull2013_bfs_2d · medium_r3")
    assert job["display_title_en"].startswith("2D backward-facing step separation flow (Re=132,000) · bull2013_bfs_2d · medium_r3")
    summary = JP.job_summary_from_detail(job)
    assert summary["title_parts"] == job["title_parts"]
    assert summary["display_title"] == job["display_title"]
    assert summary["display_title_en"] == job["display_title_en"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all job progress tests passed ({len(fns)})")
