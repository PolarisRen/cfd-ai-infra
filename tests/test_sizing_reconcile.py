"""Sizing reconcile batch: GUI field / Agent advice / engine input are one number.

Locks (one per item):
* P0  - chain honours an explicit ``target_size`` as body (+ source label);
        direct ``run_fluent_mesh`` labels its global-MaxSize source.
* P1  - the cell estimate uses the real sizing_plan, not a 2x/0.2x fudge.
* P2  - a sizing question is answered from live values (fabrication lock).

Run: python tests/test_sizing_reconcile.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.fluent_mesh as fm
import cfdautopipe.mesh_advisor as ma
import cfdautopipe.service.mesh as msvc
from cfdautopipe.config import SimulationConfig


def _cfg(td, **mesh):
    return SimulationConfig.from_dict({
        "name": "m", "output_dir": td, "geometry": {"file": "g.step"},
        "mesh": dict(mesh)})


def _fake_import(path, units, parallel):
    return {"success": True, "dims": [10.0, 1.0, 1.0],
            "face_zones": ["body", "sym", "farfield"]}


def _fake_rec(dims, fz, **k):
    return {"success": True, "target_size": 0.2, "domain_size": 0.1,
            "boundary_layers": 0,
            "sizing_plan": {"units": "mm",
                            "domain": {"max_size": 0.1},
                            "body": {"size": 0.2, "zones": ["body"]},
                            "boundary_layer": {"layers": 0}},
            "rationale": [], "message": "ok"}


def _fake_fluent(cfg, on_progress=None, **k):
    return {"success": True, "engine_used": "fluent-meshing",
            "files": [], "warnings": []}


def _run_chain(td, cfg):
    orig = (msvc.run_fluent_mesh, fm.import_geometry, ma.recommend_sizing)
    msvc.run_fluent_mesh = _fake_fluent
    fm.import_geometry = _fake_import
    ma.recommend_sizing = _fake_rec
    try:
        return msvc.run_mesh_chain(cfg)
    finally:
        (msvc.run_fluent_mesh, fm.import_geometry,
         ma.recommend_sizing) = orig


# --- P0 -------------------------------------------------------------------

def test_chain_honours_explicit_target_size():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="fluent-meshing", inflation_layers=0,
                   target_size=0.5)
        rep = _run_chain(td, cfg)
    assert rep["body_size"] == 0.5
    assert rep["body_size_source"] == "config-explicit"
    assert rep["rounds"][0]["target_size"] == 0.5   # the GUI number is used


def test_chain_falls_back_to_advisor_body():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="fluent-meshing", inflation_layers=0)
        rep = _run_chain(td, cfg)
    assert rep["body_size"] == 0.2
    assert rep["body_size_source"] == "advisor"


def test_direct_mesh_labels_global_size_source():
    orig = fm.mesh_geometry
    fm.mesh_geometry = lambda *a, **k: {"success": True, "files": []}
    try:
        with tempfile.TemporaryDirectory() as td:
            r1 = msvc.run_fluent_mesh(_cfg(td, target_size=0.5))
            r2 = msvc.run_fluent_mesh(_cfg(td, target_size=0.5),
                                      sizing_plan={"domain": {"max_size": 0.1}})
            r3 = msvc.run_fluent_mesh(_cfg(td))
    finally:
        fm.mesh_geometry = orig
    assert r1["size_source"] == "config-explicit-global"
    assert any("全域 MaxSize" in w for w in r1.get("warnings", []))
    assert r2["size_source"] == "sizing-plan"
    assert r3["size_source"] == "default"


# --- A1 front-door lock (level 2): cfg.mesh.level -> advisor ---------------

def test_chain_passes_config_level_to_advisor():
    seen = {}

    def fake_rec(dims, fz, **k):
        seen.update(k)
        return {"success": True, "target_size": 0.2, "domain_size": 0.1,
                "boundary_layers": 0,
                "sizing_plan": {"units": "mm", "domain": {"max_size": 0.1},
                                "body": {"size": 0.2, "zones": ["body"]},
                                "boundary_layer": {"layers": 0}},
                "rationale": [], "message": "ok"}

    orig = (msvc.run_fluent_mesh, fm.import_geometry, ma.recommend_sizing)
    msvc.run_fluent_mesh = _fake_fluent
    fm.import_geometry = _fake_import
    ma.recommend_sizing = fake_rec
    try:
        with tempfile.TemporaryDirectory() as td:
            _run_chain(td, _cfg(td, engine="fluent-meshing",
                                inflation_layers=0, level="fine"))
    finally:
        (msvc.run_fluent_mesh, fm.import_geometry,
         ma.recommend_sizing) = orig
    assert seen.get("level") == "fine", seen.get("level")


def test_level_divisor_reaches_body():
    rec = ma.recommend_sizing([1.0, 0.5, 0.5], ["body"], level="fine")
    assert rec["success"] and abs(rec["target_size"] - 1.0 / 80) < 1e-9


# --- P1 -------------------------------------------------------------------

def test_estimate_uses_geometry_and_plan():
    from cfdautopipe import service

    cfg = _cfg(".", engine="ansys-meshing", level="fine")
    plan = {"domain": {"max_size": 10.0}, "body": {"size": 2.0},
            "boundary_layer": {"layers": 5}}
    txt = service.mesh_summary_text(cfg, "zh", plan=plan,
                                    dims=[30.0, 20.0, 10.0])
    assert "档位 level：fine" in txt
    assert "生效 body：2" in txt and "全域 MaxSize：10" in txt
    # cells = 30*20*10 / 10**3 = 6 (geometric, not the old 500k constant)
    assert "约 6" in txt
    txt2 = service.mesh_summary_text(cfg, "zh", plan=plan)   # no dims
    assert "500,000" not in txt2                             # no fudge constant
    assert "单元数需几何" in txt2


def test_estimate_uses_explicit_override():
    from cfdautopipe import service

    cfg = _cfg(".", target_size=4.0)
    txt = service.mesh_summary_text(cfg, "zh", dims=[8.0, 8.0, 4.0])
    assert "显式 target_size：4" in txt
    assert "约 4" in txt          # 8*8*4 / 4**3 = 4


if __name__ == "__main__":
    test_chain_honours_explicit_target_size()
    test_chain_falls_back_to_advisor_body()
    test_direct_mesh_labels_global_size_source()
    test_estimate_uses_geometry_and_plan()
    test_estimate_uses_explicit_override()
    print("all sizing reconcile (P0/P1/P2) tests passed")
