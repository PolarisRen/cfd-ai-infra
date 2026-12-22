"""Mesh expert rules: y+ per model, no invented physics, bounded refinement.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_mesh_expert.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import mesh_expert as E


def _cfg(**kw):
    fluid = SimpleNamespace(density=kw.get("density", 1.225), viscosity=kw.get("mu", 1.789e-05),
                            temperature=kw.get("temperature", 288.15),
                            viscosity_model=kw.get("turb", "k-epsilon-standard"))
    physics = SimpleNamespace(mach=kw.get("mach", 0.7))
    boundary = SimpleNamespace(boundaries=kw.get("boundaries", {}))
    mesh = SimpleNamespace(level="medium", method="auto", engine="auto")
    geometry = SimpleNamespace(file="x.scdoc", units="mm")
    return SimpleNamespace(fluid=fluid, physics=physics, boundary=boundary, mesh=mesh,
                           geometry=geometry, dimension="3d")


def test_y_plus_follows_the_turbulence_model():
    assert E.default_target_y_plus("k-epsilon-standard")[0] == 30.0
    assert E.default_target_y_plus("k-omega-sst")[0] == 1.0
    assert E.default_target_y_plus("spalart-allmaras")[0] == 1.0
    y, why = E.default_target_y_plus("mystery")
    assert y == 1.0 and "未识别" in why, (y, why)


def test_a_mach_without_temperature_is_a_missing_input_not_a_guess():
    rec = E.recommend_for(_cfg(temperature=None), ["origin-airfoil_upper"], length=1000)
    assert rec["ok"] is False, rec
    assert any("temperature" in m for m in rec["missing"]), rec["missing"]


def test_missing_density_defaults_to_air_with_a_warning_not_a_refusal():
    rec = E.recommend_for(_cfg(density=None), ["w"], length=1000)
    assert rec["ok"] is True, rec
    assert any("standard air" in w or "标准空气" in w for w in rec["warnings"]), rec["warnings"]
    assert "fluid.density" in " ".join(rec["warnings"])


def test_a_boundary_velocity_wins_over_mach():
    rec = E.recommend_for(_cfg(boundaries={"inlet": {"type": "velocity-inlet", "magnitude": 50}}),
                          ["w"], length=1000)
    assert rec["ok"] is True and abs(rec["speed"] - 50) < 1e-9, rec


def test_recommendation_maps_units_and_walls():
    rec = E.recommend_for(_cfg(turb="k-omega-sst"), ["origin-airfoil_upper", "origin-farfield"],
                          length=1000, domain_length=10000)
    assert rec["ok"] is True, rec
    p = rec["params"]
    for key in ("target_size", "growth_rate", "inflation_layers", "bl_first_height",
                "bl_target_y_plus", "quality_targets"):
        assert p.get(key) is not None, (key, p)
    assert p["bl_target_y_plus"] == 1.0
    assert p["bl_walls"] == ["origin-airfoil_upper"]


def test_refine_reacts_to_skewness_orthogonality_and_y_plus():
    base = {"target_size": 10.0, "growth_rate": 1.2, "bl_first_height": 1e-5,
            "bl_target_y_plus": 1.0}
    p, why, act = E.refine_once(base, {"status": "fail", "metrics": {"max_skewness": 0.95}})
    assert act == "refine" and p["target_size"] < 10.0 and "skewness" in why, (p, why)
    p, why, act = E.refine_once(base, {"status": "fail", "metrics": {"min_orthogonality": 0.05}})
    assert act == "refine" and p["growth_rate"] < 1.2, (p, why)
    p, why, act = E.refine_once(base, {"status": "fail", "metrics": {"y_plus": 30}})
    assert act == "refine" and p["bl_first_height"] < 1e-5, (p, why)


def test_refine_stops_when_it_has_nothing_deterministic_to_do():
    p, why, act = E.refine_once({"target_size": 1.0}, {"status": "fail", "metrics": {}})
    assert act == "stop" and "人工" in why, (act, why)
    p2, _why, act2 = E.refine_once({"target_size": 1.0}, {"status": "accept"})
    assert act2 == "stop"


def test_workflow_routing_is_explicit():
    assert E.choose_workflow("a.scdoc")[0] == "watertight"
    assert E.choose_workflow("a.stl")[0] == "prime"
    flow, why = E.choose_workflow("a.xyz")
    assert flow == "prime" and "fault-tolerant" in why, (flow, why)


def test_a_boundary_mach_is_used_when_no_velocity_exists():
    """Measured failure: the user filled 马赫数=3.7 on origin-farfield and got "missing speed"."""
    rec = E.recommend_for(_cfg(boundaries={"origin-farfield": {
        "type": "pressure-far-field", "mach": 3.7}}), ["origin-farfield"], length=45000)
    assert rec["ok"] is True, rec
    assert rec["speed"] > 1000, rec["speed"]          # 3.7 * ~340 m/s


def test_boundary_mach_without_temperature_is_still_refused():
    rec = E.recommend_for(_cfg(temperature=None, boundaries={
        "origin-farfield": {"type": "pressure-far-field", "mach": 3.7}}),
        ["origin-farfield"], length=45000)
    assert rec["ok"] is False and any("temperature" in m for m in rec["missing"]), rec


def test_the_first_layer_height_is_short_enough_to_display():
    rec = E.recommend_for(_cfg(), ["origin-airfoil_upper", "origin-farfield"], length=45000)
    assert rec["ok"] is True, rec
    first = rec["params"]["bl_first_height"]
    assert first and len(f"{first:g}") <= 10, (first, rec.get("missing"))


def test_quality_metrics_from_the_fluent_report_trigger_a_refinement():
    params = {"target_size": 600.0, "growth_rate": 1.16, "bl_first_height": 0.02,
              "bl_target_y_plus": 1.0}
    verdict = {"status": "rejected",
               "metrics": {"min_orthogonal_quality": 0.08, "max_skewness": 0.4}}
    out, reason, action = E.refine_once(params, verdict)
    assert action == "refine", (reason, action)
    assert out["growth_rate"] < 1.16, out


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all mesh-expert checks passed ({len(fns)})")
