"""B2: energy equation must be applied, not just recorded as NOT-EXECUTED.

Run: python tests/test_energy_wiring.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import fluent_tui, planner
from cfdautopipe.config import SimulationConfig
from cfdautopipe.drivers.fluent import build_journal


class _Energy:
    def __init__(self):
        self.enabled = None


class _Sess:
    def __init__(self):
        self.setup = types.SimpleNamespace(
            models=types.SimpleNamespace(energy=_Energy()))


def test_set_energy_enables_equation():
    sess = _Sess()
    res = tools.set_energy(sess, True)
    assert res["ok"] is True, res
    assert sess.setup.models.energy.enabled is True
    tools.set_energy(sess, False)
    assert sess.setup.models.energy.enabled is False


def test_energy_command_only_when_on():
    off = SimulationConfig.from_dict({"name": "e", "fluid": {"energy": False}})
    on = SimulationConfig.from_dict({"name": "e", "fluid": {"energy": True}})
    assert fluent_tui.energy_command(off) == ""
    assert fluent_tui.energy_command(on) == "/define/models/energy? yes"


def test_default_plan_has_energy_when_enabled():
    cfg = SimulationConfig.from_dict({
        "name": "e", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"energy": True}})
    assert any(s["tool"] == "set_energy" for s in planner.default_plan(cfg))
    cfg2 = SimulationConfig.from_dict({
        "name": "e", "output_dir": ".", "case_file": "c.cas.h5"})
    assert not any(s["tool"] == "set_energy"
                   for s in planner.default_plan(cfg2))


def test_journal_marks_energy_applied():
    cfg = SimulationConfig.from_dict({
        "name": "e", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"energy": True, "time": "steady"}})
    j = build_journal(cfg)
    assert "/define/models/energy? yes;" in j
    assert "// energy: on (APPLIED-BY-PYFLUENT)" in j


if __name__ == "__main__":
    test_set_energy_enables_equation()
    test_energy_command_only_when_on()
    test_default_plan_has_energy_when_enabled()
    test_journal_marks_energy_applied()
    print("all energy-wiring tests passed")
