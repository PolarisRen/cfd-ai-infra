"""run_case_series: a per-case error keeps sweeping; an environment error aborts.

Ruling: a sweep exists to scan many cases - one bad case must not burn the
series; but a broken environment (license/connection) makes every remaining case
fail the same way, so abort. Detection reuses errors.looks_like_license.

Run: python tests/test_case_series_abort.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.service.solve as S
from cfdautopipe.config import SimulationConfig


def _cases(n):
    return [SimulationConfig.from_dict({"name": f"c{i}"})
            for i in range(1, n + 1)]


def _run(behavior):
    """behavior(case) -> report or raises. Returns (reports, calls)."""
    calls = []

    def fake_execute(case, auto_report=False):
        calls.append(case.name)
        return behavior(case)

    orig = S.execute
    S.execute = fake_execute
    try:
        reports = S.run_case_series(_cases(3))
    finally:
        S.execute = orig
    return reports, calls


def test_case_error_keeps_sweeping():
    def behavior(case):
        if case.name == "c2":
            return {"success": False, "name": case.name, "files": [],
                    "message": "case failed to converge"}
        return {"success": True, "name": case.name, "message": "ok",
                "files": []}

    reps, calls = _run(behavior)
    assert calls == ["c1", "c2", "c3"], calls            # kept going
    assert [r["success"] for r in reps] == [True, False, True]


def test_environment_error_aborts_the_rest():
    def behavior(case):
        raise RuntimeError("Stream removed (WSAGetOverlappedResult: "
                           "Connection reset -- 10054)")

    reps, calls = _run(behavior)
    assert calls == ["c1"], calls                        # aborted after the 1st
    assert len(reps) == 1 and reps[0]["success"] is False


def test_env_error_in_report_also_aborts():
    def behavior(case):
        return {"success": False, "name": case.name, "files": [],
                "message": "DENIED cfd_preppost error:-97,121"}

    reps, calls = _run(behavior)
    assert calls == ["c1"], calls


def test_all_success_runs_every_case():
    def behavior(case):
        return {"success": True, "name": case.name, "message": "ok",
                "files": []}

    reps, calls = _run(behavior)
    assert calls == ["c1", "c2", "c3"]
    assert all(r["success"] for r in reps)


if __name__ == "__main__":
    test_case_error_keeps_sweeping()
    test_environment_error_aborts_the_rest()
    test_env_error_in_report_also_aborts()
    test_all_success_runs_every_case()
    print("all case-series abort tests passed")
