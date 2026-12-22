"""B3: transient time step must be applied; "transient" is not a Fluent enum.

Run: python tests/test_transient_wiring.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import fluent_tui, planner
from cfdautopipe.config import SimulationConfig


class _TC:
    def __init__(self):
        self.time_step_size = None
        self.number_of_time_steps = None
        self.total_time = None


class _Solver:
    def __init__(self):
        self.time = None


class _Sess:
    def __init__(self):
        self.tc = _TC()
        self.solver = _Solver()
        self.setup = types.SimpleNamespace(general=types.SimpleNamespace(
            solver=self.solver))
        self.settings = types.SimpleNamespace(
            solution=types.SimpleNamespace(run_calculation=types.SimpleNamespace(
                transient_controls=self.tc)))


def test_solver_time_translation():
    sess = _Sess()
    res = tools.set_solver_time(sess, "transient")
    assert res["ok"] is True, res
    assert sess.solver.time == "unsteady-1st-order"
    tools.set_solver_time(sess, "steady")
    assert sess.solver.time == "steady"
    assert fluent_tui.solver_time_value("transient") == "unsteady-1st-order"
    assert fluent_tui.solver_time_value("steady") == "steady"
    assert fluent_tui.solver_time_value("") == "steady"


def test_time_step_applied():
    sess = _Sess()
    res = tools.set_transient_controls(sess, time_step=0.001)
    assert res["ok"] is True, res
    assert sess.tc.time_step_size == 0.001
    assert res["data"]["time_step_size"] == 0.001


def test_default_plan_has_transient_controls():
    cfg = SimulationConfig.from_dict({
        "name": "t", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"time": "transient"},
        "solve": {"transient_time_step": 0.005}})
    step = next((s for s in planner.default_plan(cfg)
                 if s["tool"] == "set_transient_controls"), None)
    assert step is not None
    assert step["args"]["time_step"] == 0.005
    # steady -> no transient controls step
    steady = SimulationConfig.from_dict({
        "name": "t", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"time": "steady"}})
    assert not any(s["tool"] == "set_transient_controls"
                   for s in planner.default_plan(steady))


if __name__ == "__main__":
    test_solver_time_translation()
    test_time_step_applied()
    test_default_plan_has_transient_controls()
    print("all transient-wiring tests passed")
