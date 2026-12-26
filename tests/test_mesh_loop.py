"""The bounded mesh loop: stops, reports the whole trace, never fakes a pass.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_mesh_loop.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import mesh_loop as L


def _cfg():
    fluid = SimpleNamespace(density=1.225, viscosity=1.8e-05, temperature=288.15,
                            viscosity_model="k-omega-sst")
    return SimpleNamespace(fluid=fluid, physics=SimpleNamespace(mach=0.5),
                           boundary=SimpleNamespace(boundaries={}),
                           mesh=SimpleNamespace(level="medium", method="auto", engine="auto",
                                                target_size=0),
                           geometry=SimpleNamespace(file="x.scdoc", units="mm"),
                           dimension="3d")


PARAMS = {"target_size": 10.0, "growth_rate": 1.2, "bl_first_height": 1e-5,
          "bl_target_y_plus": 1.0}


def test_an_acceptable_first_round_stops_after_one():
    seen = []
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=3, params=dict(PARAMS),
                          generate=lambda p: seen.append(p) or "a.msh",
                          evaluate=lambda m: {"status": "accept"})
    assert res["status"] == "accepted" and len(seen) == 1, res
    assert res["rounds"][0]["status"] == "accepted"


def test_a_failed_round_refines_then_accepts():
    verdicts = [{"status": "fail", "metrics": {"max_skewness": 0.95}}, {"status": "accept"}]
    params_seen = []
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=2, params=dict(PARAMS),
                          generate=lambda p: params_seen.append(dict(p)) or "a.msh",
                          evaluate=lambda m: verdicts.pop(0))
    assert res["status"] == "accepted", res
    assert len(res["rounds"]) == 2
    assert params_seen[1]["target_size"] < params_seen[0]["target_size"], params_seen


def test_two_failed_rounds_stop_with_the_trace_and_a_reason():
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=2, params=dict(PARAMS),
                          generate=lambda p: "a.msh",
                          evaluate=lambda m: {"status": "fail",
                                              "metrics": {"max_skewness": 0.95}})
    assert res["status"] == "not_converged", res
    assert len(res["rounds"]) == 2
    assert "建议人工" in res["message"], res["message"]


def test_a_generation_crash_stops_immediately_and_names_the_round():
    def boom(_p):
        raise RuntimeError("mesher died")
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=3, params=dict(PARAMS),
                          generate=boom, evaluate=lambda m: {"status": "accept"})
    assert res["status"] == "generate_failed" and "第 1 轮" in res["message"], res


def test_an_unverified_evaluation_is_not_a_pass():
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=2, params=dict(PARAMS),
                          generate=lambda p: "a.msh",
                          evaluate=lambda m: {"status": "unverified"})
    assert res["status"] == "unverified", res
    assert "不能视为通过" in res["message"], res


def test_missing_physics_yields_no_recommendation_and_no_rounds():
    cfg = _cfg()
    cfg.fluid.temperature = None      # Mach without a temperature cannot be turned into a speed

    res = L.run_mesh_loop(cfg, ["w"], max_rounds=2,
                          generate=lambda p: "a.msh", evaluate=lambda m: {"status": "accept"})
    assert res["status"] == "no_recommendation" and res["rounds"] == [], res
    assert "temperature" in res["message"], res


def test_zero_rounds_does_nothing():
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=0, generate=lambda p: "x",
                          evaluate=lambda m: {"status": "accept"})
    assert res["status"] == "no_rounds" and res["rounds"] == []


def test_no_progress_on_identical_parameters_stops():
    res = L.run_mesh_loop(_cfg(), ["w"], max_rounds=3, params={"target_size": 1.0},
                          generate=lambda p: "a.msh",
                          evaluate=lambda m: {"status": "fail", "metrics": {}})
    assert res["status"] == "not_converged" and len(res["rounds"]) == 1, res


def test_default_generate_uses_the_real_mesher_signature():
    """Measured bug: it passed cfg=..., which mesh_geometry does not accept -> every generate failed."""
    import tempfile
    import types

    from cfdautopipe import fluent_mesh
    from cfdautopipe import mesh_loop

    captured = {}
    original = fluent_mesh.mesh_geometry

    def fake(geometry_file, out_mesh, out_case=None, **kwargs):
        from pathlib import Path as _P

        _P(out_mesh).parent.mkdir(parents=True, exist_ok=True)
        _P(out_mesh).write_text("x", encoding="utf-8")
        captured.update({"geo": geometry_file, "out_mesh": out_mesh,
                         "out_case": out_case, "kwargs": kwargs})
        return {"files": [out_mesh]}

    fluent_mesh.mesh_geometry = fake
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = types.SimpleNamespace(
                name="case1", dimension="3d", output_dir=td,
                geometry=types.SimpleNamespace(file="C:/g/a.scdoc", units="mm"),
                mesh=types.SimpleNamespace(target_size=1.0))
            params = {"target_size": 1.0, "growth_rate": 1.2, "inflation_layers": 28,
                      "method": "auto", "bl_first_height": 0.001, "bl_growth": 1.15,
                      "bl_walls": ["w1"]}
            out = mesh_loop._default_generate(cfg, params)
            expected = (Path(td) / "mesh" / "case1" / "case1.msh.h5").resolve()
            assert Path(out).resolve() == expected, out
            assert Path(out).is_file(), out
            assert Path(out).resolve().is_relative_to(Path(td).resolve())
    finally:
        fluent_mesh.mesh_geometry = original
    assert out.endswith(".msh.h5"), out
    assert captured["geo"] == "C:/g/a.scdoc"
    assert "cfg" not in captured["kwargs"], captured["kwargs"]
    assert captured["kwargs"]["boundary_layers"] == 28
    assert captured["kwargs"]["bl_walls"] == ["w1"]


def test_report_verdict_is_mapped_to_a_loop_status():
    from cfdautopipe.mesh_loop import _as_loop_verdict

    assert _as_loop_verdict({"success": True, "verdict": "pass"})["status"] == "accept"
    assert _as_loop_verdict({"success": True, "verdict": "refine"})["status"] == "refine"
    mono = _as_loop_verdict({"success": False, "message": "no fluent"})
    assert mono["status"] == "unverified" and "no fluent" in mono["reason"]


def test_default_evaluate_never_concatenates_a_Path_and_a_str():
    import types
    from pathlib import Path
    import tempfile

    from cfdautopipe import mesh_advisor
    from cfdautopipe import mesh_loop

    captured = {}
    original = mesh_advisor.evaluate_quality

    def fake(mesh_file, dimension="3d", **kw):
        captured["called"] = str(mesh_file)
        return {"success": True, "verdict": "pass", "metrics": {}, "message": "ok"}

    mesh_advisor.evaluate_quality = fake
    try:
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "m.msh.h5"
            m.write_text("x", encoding="utf-8")
            cfg = types.SimpleNamespace(dimension="3d",
                                        mesh=types.SimpleNamespace(target_size=1.0))
            rep = mesh_loop._default_evaluate(str(m), cfg)
    finally:
        mesh_advisor.evaluate_quality = original
    assert rep["status"] == "accept", rep
    assert captured["called"].endswith("m.msh.h5")


def test_a_mesher_failure_is_reported_as_generate_failed_not_unverified():
    import tempfile
    import types

    from cfdautopipe import fluent_mesh
    from cfdautopipe import mesh_loop

    original = fluent_mesh.mesh_geometry
    fluent_mesh.mesh_geometry = lambda *a, **k: {"success": False, "message": "license"}
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = types.SimpleNamespace(name="c", dimension="3d", output_dir=td,
                                        geometry=types.SimpleNamespace(file="x.scdoc", units="mm"),
                                        mesh=types.SimpleNamespace(target_size=1.0))
            try:
                mesh_loop._default_generate(cfg, {"target_size": 1.0})
            except RuntimeError as exc:
                assert "license" in str(exc), exc
            else:
                raise AssertionError("a failed mesher must raise")
            res = mesh_loop.run_mesh_loop(
                cfg, ["origin-airfoil_upper"], max_rounds=1,
                params={"target_size": 1.0},
                generate=lambda p: (_ for _ in ()).throw(RuntimeError("license")))
            assert res["status"] == "generate_failed", res
    finally:
        fluent_mesh.mesh_geometry = original


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all mesh-loop checks passed ({len(fns)})")
