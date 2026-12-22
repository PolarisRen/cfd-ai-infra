"""§13: wire fluid.model to Fluent solver.type, with write-then-read-back.

Probe facts (2025 R1): allowed values are pressure-based / density-based-implicit
/ density-based-explicit; the config alias "density-based" is NOT valid.

Run: python tests/test_solver_type_wiring.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import fluent_tui, planner
from cfdautopipe.config import SimulationConfig
from cfdautopipe.service import to_config_dict


class _Solver:
    def __init__(self):
        self.type = None

    def get_state(self):
        return {"type": self.type}


class _Sess:
    def __init__(self):
        self.solver = _Solver()
        self.setup = types.SimpleNamespace(
            general=types.SimpleNamespace(solver=self.solver))


def test_solver_type_translation():
    assert fluent_tui.solver_type_value("pressure-based") == "pressure-based"
    assert fluent_tui.solver_type_value("density-based") == "density-based-implicit"
    assert fluent_tui.solver_type_value(
        "density-based-explicit") == "density-based-explicit"
    assert fluent_tui.solver_type_value("nonsense") == ""


def test_set_solver_type_write_readback():
    sess = _Sess()
    res = tools.set_solver_type(sess, "density-based")
    assert res["ok"] is True, res
    assert sess.solver.type == "density-based-implicit"
    assert res["data"]["verified"] is True


def test_readback_mismatch_fails_closed():
    # a solver that ignores the write reports the old type -> fail closed
    sess = _Sess()
    sess.solver.get_state = lambda: {"type": "pressure-based"}
    res = tools.set_solver_type(sess, "density-based")
    assert res["ok"] is False
    # contract change (env/engineering slice 钉2): read-back now via shared
    # verified_set helper -> English "read-back mismatch" message
    assert "read-back mismatch" in res["error"]


def test_default_plan_has_solver_type():
    cfg = SimulationConfig.from_dict({
        "name": "s", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"model": "density-based"}})
    step = next((s for s in planner.default_plan(cfg)
                 if s["tool"] == "set_solver_type"), None)
    assert step and step["args"]["model"] == "density-based"


def test_legacy_solver_alias_converges():
    cfg = SimulationConfig.from_dict({
        "name": "s", "fluid": {"solver": "density-based"}})
    # config-level alias stays "density-based"; the Fluent enum translation
    # happens at apply time (fluent_tui.solver_type_value).
    assert cfg.fluid.model == "density-based"
    assert "solver" not in to_config_dict(cfg)["fluid"]


if __name__ == "__main__":
    test_solver_type_translation()
    test_set_solver_type_write_readback()
    test_readback_mismatch_fails_closed()
    test_default_plan_has_solver_type()
    test_legacy_solver_alias_converges()
    print("all solver-type wiring tests passed")
