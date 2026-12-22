"""B5: every refinement row must become a real local-sizing control.

The mesh.refinements table used to be read only by the checklist; the workflow
added a single body control. This pins the multi-control wiring + fail-closed
region resolution.

Run: python tests/test_refinements_wiring.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_mesh as fm
from cfdautopipe import mesh_advisor
from cfdautopipe import mesh_loop
from types import SimpleNamespace


class _Task:
    def __init__(self, fail=False):
        self.fail = fail
        self.Arguments = self
        self.states = []

    def set_state(self, state):
        self.states.append(state)
        if self.fail:
            raise RuntimeError("no local sizing")

    def Execute(self):
        if self.fail:
            raise RuntimeError("execute boom")


class _Workflow:
    def __init__(self, task):
        self.TaskObject = {"Add Local Sizing": task}


class _Meshing:
    def __init__(self, task):
        self.workflow = _Workflow(task)


def _spec(i, zones):
    return {"name": f"r{i}", "region": f"reg{i}", "size": 0.1 + i,
            "growth_rate": None, "zones": zones}


def test_one_control_per_refinement():
    task = _Task()
    warns = []
    out = fm._add_local_sizings(_Meshing(task),
                                [_spec(0, ["a"]), _spec(1, ["b"]),
                                 _spec(2, ["c"])], warns)
    assert [s["BOIControlName"] for s in task.states] == ["r0", "r1", "r2"]
    assert all(s["BOIExecution"] == "Face Size" for s in task.states)
    assert task.states[0]["BOIFaceLabelList"] == ["a"]
    assert task.states[0]["BOIZoneorLabel"] == "label"
    assert out == "r0,r1,r2"
    assert warns == []


def test_growth_rate_per_region_warns():
    task = _Task()
    warns = []
    spec = _spec(0, ["a"])
    spec["growth_rate"] = 1.3
    fm._add_local_sizings(_Meshing(task), [spec], warns)
    assert any("growth_rate" in w for w in warns)


def test_zone_scoped_failure_is_critical():
    task = _Task(fail=True)
    try:
        fm._add_local_sizings(_Meshing(task), [_spec(0, ["a"])], [])
        assert False, "a zone-scoped refinement failure must raise"
    except RuntimeError:
        pass


def test_missing_recommendation_bl_is_filled_from_config():
    cfg = SimpleNamespace(
        mesh=SimpleNamespace(inflation_layers=30, bl_first_height="0.000257187",
                             bl_growth=1.15, bl_walls=["origin-airfoil_te"],
                             target_size=300.0, domain_size=None, growth_rate=None),
        geometry=SimpleNamespace(file="x.scdoc", units="mm"),
        name="x", dimension="3d", output_dir="output",
    )
    captured = {}

    def _generate(params):
        captured.update(params)
        return "x.msh.h5"

    def _evaluate(_mesh):
        return {"status": "accept", "verdict": "accept", "success": True}

    mesh_loop.run_mesh_loop(cfg, ["origin-airfoil_te"],
                            params={"inflation_layers": 0},
                            generate=_generate, evaluate=_evaluate, max_rounds=1)
    assert captured["inflation_layers"] == 30
    assert captured["bl_first_height"] == "0.000257187"


def test_resolve_refinements_matches_and_fails_closed():
    zones = ["airfoil_upper", "airfoil_lower", "farfield", "sym-1"]
    out = mesh_advisor.resolve_refinements(
        [{"region": "airfoil", "target_size": 0.05, "growth_rate": 1.3}], zones)
    assert out[0]["zones"] == ["airfoil_upper", "airfoil_lower"]
    assert out[0]["size"] == 0.05
    assert out[0]["name"] == "refine_0"
    try:
        mesh_advisor.resolve_refinements([{"region": "nope"}], zones)
        assert False, "an unmatched refinement region must raise"
    except ValueError as exc:
        assert "matched no face zone" in str(exc)


if __name__ == "__main__":
    test_one_control_per_refinement()
    test_growth_rate_per_region_warns()
    test_zone_scoped_failure_is_critical()
    test_missing_recommendation_bl_is_filled_from_config()
    test_resolve_refinements_matches_and_fails_closed()
    print("all refinements-wiring tests passed")
