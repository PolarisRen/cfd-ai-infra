"""Tests for force extraction/formatting (fake session, no ANSYS).

Run: python tests/test_forces.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig
from cfdautopipe.service.solve import _extract_forces, format_forces

RAW = {
    "w1": {"pressure-force": [1, 2, 3], "viscous-force": [0.1, 0.2, 0.3],
           "total-force": [1.1, 2.2, 3.3]},
    "w2": {"pressure-force": [4, 5, 6], "viscous-force": [0.4, 0.5, 0.6],
           "total-force": [4.4, 5.5, 6.6]},
    # Fluent also returns aggregate keys; they must NOT be summed or listed.
    "net": {"pressure-force-along-direction": 5.0, "total-force": [99, 99, 99]},
    "net-along-direction": {"pressure-force-along-direction": 5.0},
}


def _cfg(**results):
    base = {"name": "f", "geometry": {"file": ""}, "output_dir": "."}
    base["results"] = results or {"forces": ["w1", "w2"]}
    return SimulationConfig.from_dict(base)


def _sess(get_forces):
    report = SimpleNamespace(get_forces=get_forces)
    return SimpleNamespace(settings=SimpleNamespace(
        results=SimpleNamespace(report=report)))


def _close(a, b):
    return all(abs(x - y) < 1e-9 for x, y in zip(a, b))


def test_net_forces_summed():
    sess = _sess(lambda **kw: RAW)
    data = _extract_forces(sess, _cfg())
    assert data["forces_complete"] is True
    assert _close(data["net_pressure"], [5.0, 7.0, 9.0])
    assert _close(data["net_viscous"], [0.5, 0.7, 0.9])
    assert _close(data["net_total"], [5.5, 7.7, 9.9])
    assert set(data["per_zone"]) == {"w1", "w2"}
    assert "transcript" not in "".join(data.keys())


def test_domain_is_mixture():
    seen = {}

    def gf(**kw):
        seen.update(kw)
        return RAW

    _extract_forces(_sess(gf), _cfg())
    assert seen["domain"] == "mixture"
    assert seen["wall_zones"] == ["w1", "w2"]
    assert seen["option"] == "forces"


def test_moment_center_and_axes_from_config():
    seen = {}

    def gf(**kw):
        seen.update(kw)
        return RAW

    cfg = _cfg(forces=["w1", "w2"], moment_center=[1.0, 2.0, 3.0],
               reference={"velocity": 10.0, "density": 1.0, "area": 2.0,
                          "lift_axis": "z", "drag_axis": "y",
                          "moment_axis": "x"})
    data = _extract_forces(_sess(gf), cfg)
    assert seen["momentum_center"] == [1.0, 2.0, 3.0]
    assert seen["momentum_axis"] == [1.0, 0.0, 0.0]
    q = 0.5 * 1.0 * 100.0 * 2.0
    assert abs(data["CL"] - 9.9 / q) < 1e-9         # lift = z (index 2)
    assert abs(data["CD"] - 7.7 / q) < 1e-9         # drag = y (index 1)
    assert data["coefficient_axes"] == {"lift": "z", "drag": "y"}


def test_cl_cd_from_reference():
    cfg = _cfg(forces=["w1", "w2"],
               reference={"velocity": 10.0, "density": 1.0, "area": 2.0})
    data = _extract_forces(_sess(lambda **kw: RAW), cfg)
    q = 0.5 * 1.0 * 100.0 * 2.0
    assert abs(data["CL"] - 7.7 / q) < 1e-9
    assert abs(data["CD"] - 5.5 / q) < 1e-9


def test_failure_is_flagged_not_faked():
    def boom(**kw):
        raise RuntimeError("Value is not allowed")

    data = _extract_forces(_sess(boom), _cfg())
    assert data["forces_complete"] is False
    assert "error" in data
    text = format_forces(data)
    assert "受力报告不完整" in text          # configured but unmatched
    assert "仅供演示" not in text
    assert "Net Pressure" not in text


def test_format_complete():
    data = _extract_forces(_sess(lambda **kw: RAW), _cfg())
    text = format_forces(data)
    assert "Net Pressure" in text and "Net Viscous" in text
    assert "Net Total" in text
    assert "w1" in text and "w2" in text


def test_no_zones():
    data = _extract_forces(_sess(lambda **kw: RAW), _cfg(forces=[]))
    assert data["forces_complete"] is False


def test_missing_zone_reported():
    data = _extract_forces(_sess(lambda **kw: RAW), _cfg(forces=["w1", "nope"]))
    assert data["forces_complete"] is True
    assert data["missing_zones"] == ["nope"]
    assert "w1" in data["per_zone"] and "nope" not in data["per_zone"]


def test_all_zones_missing():
    data = _extract_forces(_sess(lambda **kw: RAW), _cfg(forces=["nope"]))
    assert data["forces_complete"] is False


RAW_FUZZY = {
    "wall-aero": {"pressure-force": [1, 0, 0], "viscous-force": [0, 0, 0],
                  "total-force": [1, 0, 0]},
    "inlet-1": {"pressure-force": [0, 2, 0], "viscous-force": [0, 0, 0],
                "total-force": [0, 2, 0]},
}


def test_fuzzy_zone_matching_wall_prefix_and_case():
    # wall-aero <-> aero (complete wall prefix), INLET_1 <-> inlet-1 (case/sep)
    cfg = _cfg(forces=["aero", "INLET_1"])
    data = _extract_forces(_sess(lambda **kw: RAW_FUZZY), cfg)
    assert data["forces_complete"] is True
    assert set(data["per_zone"]) == {"aero", "INLET_1"}
    assert data["zone_matches"]["aero"] == "wall-aero"
    assert data["zone_matches"]["INLET_1"] == "inlet-1"
    assert _close(data["net_total"], [1.0, 2.0, 0.0])
    text = format_forces(data)
    assert "aero ↔ wall-aero" in text
    assert "INLET_1 ↔ inlet-1" in text


def test_no_substring_prefix_stripping():
    # "in" must NOT be stripped from "inlet" -> no bogus match, stays missing
    raw = {"in": {"pressure-force": [9, 9, 9], "viscous-force": [0, 0, 0],
                  "total-force": [9, 9, 9]}}
    data = _extract_forces(_sess(lambda **kw: raw), _cfg(forces=["inlet"]))
    assert data["forces_complete"] is False
    assert data["missing_zones"] == ["inlet"]


def test_wall_prefix_only_strips_complete_word():
    # "wallace" must not become "ace"
    raw = {"ace": {"pressure-force": [1, 0, 0], "viscous-force": [0, 0, 0],
                   "total-force": [1, 0, 0]}}
    data = _extract_forces(_sess(lambda **kw: raw), _cfg(forces=["wallace"]))
    assert data["forces_complete"] is False
    assert data["missing_zones"] == ["wallace"]


def test_ambiguous_zone_both_missing():
    # "aero" and "wall-aero" both resolve to report key "wall-aero"
    data = _extract_forces(_sess(lambda **kw: RAW_FUZZY),
                           _cfg(forces=["aero", "wall-aero"]))
    assert data["forces_complete"] is False
    assert set(data["ambiguous_zones"]) == {"aero", "wall-aero"}
    assert "歧义壁面" in format_forces(data)


def test_pv_coupling_config_and_plan():
    from cfdautopipe import planner, tools

    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".", "case_file": "c.cas.h5",
        "solve": {"p_v_coupling": "SIMPLE"}})
    assert cfg.solve.p_v_coupling == "SIMPLE"
    assert "set_pv_coupling" in tools.TOOLS
    steps = planner.default_plan(cfg)
    names = [s["tool"] for s in steps]
    assert "set_pv_coupling" in names
    assert names.index("set_pv_coupling") < names.index("iterate")


if __name__ == "__main__":
    test_net_forces_summed()
    test_domain_is_mixture()
    test_moment_center_and_axes_from_config()
    test_cl_cd_from_reference()
    test_failure_is_flagged_not_faked()
    test_format_complete()
    test_no_zones()
    test_missing_zone_reported()
    test_all_zones_missing()
    test_fuzzy_zone_matching_wall_prefix_and_case()
    test_no_substring_prefix_stripping()
    test_wall_prefix_only_strips_complete_word()
    test_ambiguous_zone_both_missing()
    test_pv_coupling_config_and_plan()
    print("all forces tests passed")
