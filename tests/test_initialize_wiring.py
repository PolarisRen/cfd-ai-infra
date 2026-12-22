"""B9: initialize before iterating when the case has no data.

A freshly meshed case (no .dat) would otherwise start iterating from a garbage
field; a case+data (NACA) must not be re-initialized.

Run: python tests/test_initialize_wiring.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import planner, runpolicy
from cfdautopipe.config import SimulationConfig


class _Init:
    def __init__(self):
        self.hyb = 0
        self.std = 0

    def hyb_initialization(self):
        self.hyb += 1

    def initialize_flow(self):
        self.std += 1


class _Sess:
    def __init__(self):
        self.init = _Init()
        self.tui = type("T", (), {"solve": type("S", (), {
            "initialize": self.init})()})()


def _cfg(out, **solve):
    data = {"name": "i", "output_dir": str(out),
            "case_file": str(Path(out) / "i.cas.h5"),
            "solve": dict(solve)}
    return SimulationConfig.from_dict(data)


def test_initialize_tool_methods():
    sess = _Sess()
    assert tools.initialize(sess, "hybrid")["ok"]
    assert sess.init.hyb == 1
    assert tools.initialize(sess, "standard")["ok"]
    assert sess.init.std == 1


def test_should_initialize_policy():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        assert runpolicy.should_initialize(cfg) is True       # no data yet
        Path(td, "i.dat.h5").write_text("x", encoding="utf-8")
        assert runpolicy.should_initialize(cfg) is False      # data exists
        assert runpolicy.should_initialize(_cfg(td, initialize="hybrid")) is True
        assert runpolicy.should_initialize(_cfg(td, initialize="none")) is False


def test_default_plan_initializes_only_without_data():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        base = planner.default_plan(cfg)
        # initialize stays out of default_plan (no form control -> round-trip)
        assert "initialize" not in [s["tool"] for s in base]
        injected = planner.inject_initialize(cfg, list(base))
        names = [s["tool"] for s in injected]
        assert "initialize" in names, names
        assert names.index("initialize") < names.index("iterate")
        # NACA-like: a .dat exists -> no re-initialization
        Path(td, "i.dat.h5").write_text("x", encoding="utf-8")
        names2 = [s["tool"] for s in planner.inject_initialize(
            cfg, planner.default_plan(cfg))]
        assert "initialize" not in names2, names2


if __name__ == "__main__":
    test_initialize_tool_methods()
    test_should_initialize_policy()
    test_default_plan_initializes_only_without_data()
    print("all initialize-wiring tests passed")
