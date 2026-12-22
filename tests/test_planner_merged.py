"""8b-1: parse_goal merged view (form is truth; fluid.temperature never counts).

Run: python tests/test_planner_merged.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import planner
from cfdautopipe.config import SimulationConfig


def _cfg(bounds=None, time="steady"):
    return SimulationConfig.from_dict({
        "name": "x",
        "boundary": {"boundaries": bounds or {}},
        "fluid": {"time": time}})


def test_spec_temperature_not_asked():
    cfg = _cfg({"farfield": {"type": "pressure-far-field", "temperature": 300.0}})
    res = planner.parse_goal("跑个翼型", cfg)
    assert "temperature" not in res["missing"]


def test_fluid_temperature_never_counts():
    """cfg.fluid.temperature is greyed (8b-2) -> must NOT satisfy the ask."""
    cfg = SimulationConfig.from_dict(
        {"name": "x", "fluid": {"temperature": 300.0}})
    res = planner.parse_goal("跑个翼型", cfg)
    assert "temperature" in res["missing"]


def test_spec_params_satisfy_all():
    cfg = _cfg({"farfield": {"type": "pressure-far-field", "mach": 0.7,
                             "gauge_pressure": 0.0, "temperature": 300.0,
                             "direction": [1.0, 0.0, 0.0]}})
    res = planner.parse_goal("跑个翼型", cfg)
    assert res["missing"] == []


def test_empty_config_still_asks_boundary_params():
    res = planner.parse_goal("跑个翼型", _cfg({}))
    assert {"mach", "gauge", "temperature", "aoa"} <= set(res["missing"])
    assert "time" not in res["missing"]        # cfg.fluid.time = steady


def test_provided_params_is_data_driven():
    cfg = _cfg({"farfield": {"type": "pressure-far-field", "mach": 0.7},
                "inlet": {"type": "velocity-inlet", "gauge_pressure": 0.0}})
    got = planner.provided_params(cfg)
    assert "mach" in got and "gauge" in got
    assert "temperature" not in got and "aoa" not in got


def test_no_cfg_behaves_as_before():
    res = planner.parse_goal("跑个翼型")
    assert "time" in res["missing"] and "mach" in res["missing"]


def test_reference_parsed_from_goal():
    res = planner.parse_goal("翼型 马赫0.7 弦长 0.1 参考面积 0.2 出 CL/CD", _cfg({}))
    ref = res["config"]["results"]["reference"]
    assert ref["length"] == 0.1 and ref["area"] == 0.2, ref
    assert "reference" not in res["missing"]


def test_reference_asked_when_forces_goal_without_values():
    res = planner.parse_goal("翼型 出 CL/CD", _cfg({}))
    assert "reference" in res["missing"]


def test_reference_not_asked_for_non_forces_goal():
    res = planner.parse_goal("跑个稳态", _cfg({}))
    assert "reference" not in res["missing"]


def test_reference_provided_by_cfg_not_asked():
    cfg = SimulationConfig.from_dict({
        "name": "x", "fluid": {"time": "steady"},
        "results": {"forces": ["w1"],
                    "reference": {"velocity": 50, "density": 1.2,
                                  "area": 1.0, "length": 1.0}}})
    res = planner.parse_goal("翼型 出 CL/CD", cfg)
    assert "reference" not in res["missing"]
    assert "reference" in planner.provided_params(cfg)


def test_reference_flows_into_plan_args():
    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".", "fluid": {"time": "steady"},
        "results": {"forces": ["w1"],
                    "reference": {"velocity": 50, "density": 1.2,
                                  "area": 1.0, "length": 1.0}}})
    rf = [s for s in planner.default_plan(cfg) if s["tool"] == "report_forces"][0]
    assert rf["args"]["reference"]["length"] == 1.0


if __name__ == "__main__":
    test_spec_temperature_not_asked()
    test_fluid_temperature_never_counts()
    test_spec_params_satisfy_all()
    test_empty_config_still_asks_boundary_params()
    test_provided_params_is_data_driven()
    test_no_cfg_behaves_as_before()
    test_reference_parsed_from_goal()
    test_reference_asked_when_forces_goal_without_values()
    test_reference_not_asked_for_non_forces_goal()
    test_reference_provided_by_cfg_not_asked()
    test_reference_flows_into_plan_args()
    print("all planner-merged tests passed")
