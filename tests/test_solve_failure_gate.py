"""Solve failure gate (S1): stall watchdog + divergence/NaN detection.

One choke point (``tools._capture_iterate``); the gate must fire on a diverging
or stalled iterate and stay silent on a healthy one. Principle: "residuals
ok != solution right; process exit != done" - a long run with no timeout is an
unbounded hang risk.

Pre-registered judgments:
  (1) progress-domain divergence marker -> diverged
  (1b) numeric nan residual              -> diverged
  (2) healthy transcript                 -> not diverged / not timed out
  (3) stalled iterate                    -> timeout, cut on time (fail-visible)
  (4) NON-progress line w/ trigger word  -> NOT triggered (matching domain)

Run: python tests/test_solve_failure_gate.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import tools  # noqa: E402


class _Tr:
    def __init__(self):
        self.cb = None

    def register_callback(self, cb):
        self.cb = cb
        return 1

    def start(self):
        pass

    def stop(self):
        pass

    def unregister_callback(self, cb):
        pass


class _Sess:
    def __init__(self, lines, hang=False, raise_=False):
        self.transcript = _Tr()
        self._lines = list(lines)
        self._hang = hang
        self._raise = raise_
        outer = self

        class _Solve:
            def iterate(self, n):
                if outer._raise:
                    raise RuntimeError("An error or interrupt occurred in the "
                                       "previous operation.")
                if outer._hang:
                    time.sleep(3600)
                for ln in outer._lines:
                    if outer.transcript.cb:
                        outer.transcript.cb(ln)

        self.tui = type("T", (), {"solve": _Solve()})()


def test_1_progress_domain_divergence():
    cap = tools._capture_iterate(_Sess([
        " iter  continuity  x-velocity",
        "    1  1.0e+00  2.0e+00",
        " Divergence detected in AMG solver: temperature",
    ]), 5)
    assert cap["diverged"] is True, cap
    assert "divergence detected" in cap["divergence"]


def test_1b_nan_residual_triggers():
    cap = tools._capture_iterate(_Sess([
        " iter  continuity  x-velocity",
        "    1  nan  2.0e+00",
    ]), 5)
    assert cap["diverged"] is True, cap
    assert "continuity" in cap["divergence"]


def test_2_healthy_not_tripped():
    cap = tools._capture_iterate(_Sess([
        " iter  continuity  x-velocity",
        "    1  1.0e+00  2.0e+00",
        "    2  5.0e-01  1.0e+00",
        " solution is converged",
    ]), 5)
    assert cap["diverged"] is False, cap
    assert cap["timeout"] is False
    assert cap["converged"] is True


def test_3_stall_times_out():
    t = time.time()
    r = tools.iterate(_Sess([], hang=True), 5, stall_timeout=0.5)
    assert r["ok"] is False and r["status"] == "timeout", r
    assert time.time() - t < 10.0, "watchdog must cut on time, not hang"


def test_4_nonprogress_trigger_word_ignored():
    cap = tools._capture_iterate(_Sess([
        "Fluent help: divergence detected may happen if ...",
        "    1  1.0e-03  2.0e-03",
    ]), 5)
    assert cap["diverged"] is False, cap


def test_iterate_gate_fails_visible():
    r = tools.iterate(_Sess([
        " iter  continuity",
        "    1  1.0e+00",
        " Divergence detected in AMG solver: temperature",
    ]), 5)
    assert r["ok"] is False
    assert "diverged" in r["error"].lower()
    assert r["data"]["diverged"] is True


def test_5_iterate_error_surfaced():
    """An iterate exception must be a distinct mode, not 'no data'."""
    cap = tools._capture_iterate(_Sess([], raise_=True), 5)
    assert cap["errored"] is True, cap
    assert cap["diverged"] is False and cap["timeout"] is False
    assert cap["error"]


def test_5b_gate_three_way_codes():
    r = tools.iterate(_Sess([], raise_=True), 5)
    assert r["ok"] is False and r["code"] == "solve_iterate_error", r
    r = tools.iterate(_Sess([], hang=True), 5, stall_timeout=0.5)
    assert r["ok"] is False and r["code"] == "solve_timeout", r
    r = tools.iterate(_Sess([" iter  continuity", "    1  1.0e+00",
                             " Divergence detected in AMG solver: k"]), 5)
    assert r["ok"] is False and r["code"] == "solve_diverged", r


if __name__ == "__main__":
    test_1_progress_domain_divergence()
    test_1b_nan_residual_triggers()
    test_2_healthy_not_tripped()
    test_3_stall_times_out()
    test_4_nonprogress_trigger_word_ignored()
    test_iterate_gate_fails_visible()
    test_5_iterate_error_surfaced()
    test_5b_gate_three_way_codes()
    print("all solve failure-gate tests passed")
