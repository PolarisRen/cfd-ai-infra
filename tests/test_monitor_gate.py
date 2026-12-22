"""A4: report-plot monitors must exist as report definitions (never-silent).

The old default "lift, drag" created empty plots that never errored and never
produced data. This pins: empty default, discovery gate, and fail-soft tool.

Run: python tests/test_monitor_gate.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe.config import SimulationConfig
from cfdautopipe.validation import validate_config


class _RD:
    def __init__(self, names):
        self._names = names
        self.time = lambda: list(names)

    def __call__(self):
        return ["time"]


class _RP:
    def __init__(self):
        self.created = []

    def create(self, name):
        self.created.append(name)


class _Sess:
    def __init__(self, defs):
        self.rp = _RP()
        self.setup = types.SimpleNamespace()
        self.settings = types.SimpleNamespace(solution=types.SimpleNamespace(
            report_definitions=_RD(defs),
            monitor=types.SimpleNamespace(report_plots=self.rp)))


def _cfg(monitors):
    return SimulationConfig.from_dict({
        "name": "m", "solve": {"monitors": monitors}})


def test_set_monitors_skips_unknown_plots():
    sess = _Sess(["flow-time", "delta-time"])
    res = tools.set_monitors(sess, plots=["flow-time", "lift"])
    assert res["ok"] is True, res
    assert sess.rp.created == ["flow-time"]
    assert res["data"]["plots"] == ["flow-time"]
    assert res["data"]["skipped"] == ["lift"]
    assert "flow-time" in res["data"]["available"]


def test_monitor_gate_flags_unknown_when_case_known():
    cfg = _cfg(["lift", "flow-time"])
    res = validate_config(cfg, known_reports=["flow-time"])
    assert not res.ok
    codes = [i.code for i in res.errors]
    assert codes.count("solve.unknown_monitor") == 1
    # no known list (offline) -> no monitor error
    res2 = validate_config(cfg)
    assert res2.ok
    # all present -> ok
    res3 = validate_config(_cfg(["flow-time"]), known_reports=["flow-time"])
    assert res3.ok


if __name__ == "__main__":
    test_set_monitors_skips_unknown_plots()
    test_monitor_gate_flags_unknown_when_case_known()
    print("all monitor-gate tests passed")
