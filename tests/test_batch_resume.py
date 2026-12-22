"""Batch resume: completion marker + skip-set, safety = prefer re-run.

States:
  1. all completed + resume   -> all skipped, ZERO execute calls, rows present;
  2. crash mid-batch + resume -> only the marker-less case onward runs;
  3. marker present but a product missing -> re-run (double condition);
  4. BAD marker (half JSON)   -> treated as absent, re-run;
  5. stale marker + re-run failure -> no marker left behind;
  6. license abort -> no marker for aborted/remaining;前 k-1 keep theirs;
  7. reverse pin: success WITH config_warnings/contour_failures -> completed,
     resume skips it (most counter-intuitive; pinned).

Run: python tests/test_batch_resume.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.service.solve as S              # noqa: E402
from cfdautopipe.config import SimulationConfig    # noqa: E402


def _case(td, name):
    d = Path(td) / name
    d.mkdir(parents=True, exist_ok=True)
    return SimulationConfig.from_dict({"name": name, "output_dir": str(d)})


def _mark(case, rep=None):
    rep = rep or {"success": True, "diverged": False, "timeout": False,
                  "errored": False, "converged": True, "files": []}
    S.write_completion_marker(case, rep)


def _run(cases, fake, resume=True):
    orig = S.execute
    S.execute = fake
    try:
        return S.run_case_series(cases, resume=resume)
    finally:
        S.execute = orig


def test_1_all_completed_skipped():
    calls = []

    def fake(case, **k):
        calls.append(case.name)
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        cases = [_case(td, n) for n in ("c1", "c2", "c3")]
        for c in cases:
            _mark(c)
        reps = _run(cases, fake)
    assert calls == [], calls
    assert len(reps) == 3 and all(r.get("resumed") for r in reps)


def test_2_crash_midbatch_reruns_from_gap():
    calls = []

    def fake(case, **k):
        calls.append(case.name)
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        cases = [_case(td, n) for n in ("c1", "c2", "c3")]
        _mark(cases[0])
        _mark(cases[1])                 # c3 has no marker (crashed)
        reps = _run(cases, fake)
    assert calls == ["c3"], calls
    assert reps[0]["resumed"] is True and reps[2]["resumed"] is False


def test_3_marker_present_but_product_missing_reruns():
    calls = []

    def fake(case, **k):
        calls.append(case.name)
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        c = _case(td, "c1")
        _mark(c, {"success": True, "diverged": False, "timeout": False,
                  "errored": False, "converged": True,
                  "files": [str(Path(td) / "missing.dat")]})
        _run([c], fake)
    assert calls == ["c1"], calls


def test_4_bad_marker_is_rerun():
    calls = []

    def fake(case, **k):
        calls.append(case.name)
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        c = _case(td, "c1")
        S.completion_marker_path(c).write_text("{ half json", encoding="utf-8")
        _run([c], fake)
    assert calls == ["c1"], calls


def test_5_stale_marker_not_left_after_failed_rerun():
    def fake(case, **k):
        return {"name": case.name, "success": False,
                "message": "boom", "files": []}

    with tempfile.TemporaryDirectory() as td:
        c = _case(td, "c1")
        # a valid-looking marker whose product is gone -> will be re-run
        _mark(c, {"success": True, "diverged": False, "timeout": False,
                  "errored": False, "converged": True,
                  "files": [str(Path(td) / "gone.dat")]})
        _run([c], fake)
        assert not S.completion_marker_path(c).is_file()


def test_6_license_abort_no_marker_for_rest():
    def fake(case, **k):
        if case.name == "c2":
            return {"name": "c2", "success": False, "files": [],
                    "message": "license error: cannot connect"}
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        cases = [_case(td, n) for n in ("c1", "c2", "c3")]
        reps = _run(cases, fake)
        assert [r["name"] for r in reps] == ["c1", "c2"]     # aborted at c2
        assert S.completion_marker_path(cases[0]).is_file()  # c1 completed
        assert not S.completion_marker_path(cases[1]).is_file()
        assert not S.completion_marker_path(cases[2]).is_file()  # c3 never ran


def test_7_reverse_pin_warnings_still_completed():
    calls = []

    def fake(case, **k):
        calls.append(case.name)
        return {"name": case.name, "success": True, "files": []}

    with tempfile.TemporaryDirectory() as td:
        c = _case(td, "c1")
        _mark(c, {"success": True, "diverged": False, "timeout": False,
                  "errored": False, "converged": True, "files": [],
                  "config_warnings": ["x 无映射"], "contour_failures": ["p: 空"]})
        reps = _run([c], fake)
    assert calls == [] and reps[0]["resumed"] is True


if __name__ == "__main__":
    test_1_all_completed_skipped()
    test_2_crash_midbatch_reruns_from_gap()
    test_3_marker_present_but_product_missing_reruns()
    test_4_bad_marker_is_rerun()
    test_5_stale_marker_not_left_after_failed_rerun()
    test_6_license_abort_no_marker_for_rest()
    test_7_reverse_pin_warnings_still_completed()
    print("all batch-resume tests passed")
