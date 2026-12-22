"""8b-2: shared Fluent TUI mapping + executable .jou lines.

Run: python tests/test_journal_cmds.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_tui, tools
from cfdautopipe.config import SimulationConfig
from cfdautopipe.drivers.fluent import build_journal


def _cfg(**over):
    data = {"name": "j", "output_dir": ".", "case_file": "c.cas.h5",
            "fluid": {"viscosity_model": "k-omega-sst", "time": "transient"},
            "boundary": {"boundaries": {"farfield": {
                "type": "pressure-far-field", "mach": 0.7}}},
            "solve": {"convergence": {"residuals": 1e-5}, "autosave_every": 50},
            "results": {"save_format": "h5"}}
    data.update(over)
    return SimulationConfig.from_dict(data)


def test_viscous_mapping():
    assert fluent_tui.viscous_command("laminar") == \
        "/define/models/viscous/laminar? yes"
    assert fluent_tui.viscous_command("k-omega-sst") == \
        "/define/models/viscous/kw-sst? yes"
    assert fluent_tui.viscous_command("nonsense") == ""


def test_journal_has_six_executable_lines():
    j = build_journal(_cfg())
    assert "/define/models/viscous/kw-sst? yes;" in j
    assert "/define/models/unsteady-1st-order? yes;" in j
    assert "/define/materials/change-create air air yes ideal-gas" in j
    assert "/solve/monitors/residual/absolute-criteria 1e-05;" in j
    assert "/file/auto-save/data-frequency 50;" in j
    assert "file/write-case-data" in j


def test_journal_marks_not_executed():
    cfg = _cfg(fluid={"viscosity_model": "laminar", "time": "steady",
                      "energy": True})
    j = build_journal(cfg)
    assert "// solver:" in j and "APPLIED-BY-PYFLUENT" in j
    assert "/define/models/energy? yes;" in j
    assert "// energy: on (APPLIED-BY-PYFLUENT)" in j
    assert "/define/models/viscous/laminar? yes;" in j
    assert "/define/models/steady? yes;" in j


def test_set_viscous_model_tool_uses_mapping():
    calls = []

    class _S:
        def execute_tui(self, cmd):
            calls.append(cmd)

    res = tools.set_viscous_model(_S(), "k-omega-sst")
    assert res["ok"] is True
    assert calls == ["/define/models/viscous/kw-sst? yes"]
    # unknown model -> error, no call
    bad = tools.set_viscous_model(_S(), "nonsense")
    # contract change (env/engineering slice 钉1): a missing mapping is a SKIP
    # (ok + warning, run continues) - no longer an error
    assert bad["ok"] is True and bad["data"]["warnings"]


def test_default_plan_includes_viscous():
    from cfdautopipe import planner

    plan = planner.default_plan(_cfg())
    tools_in = [s["tool"] for s in plan]
    assert "set_viscous_model" in tools_in


if __name__ == "__main__":
    test_viscous_mapping()
    test_journal_has_six_executable_lines()
    test_journal_marks_not_executed()
    test_set_viscous_model_tool_uses_mapping()
    test_default_plan_includes_viscous()
    print("all journal-cmd tests passed")
