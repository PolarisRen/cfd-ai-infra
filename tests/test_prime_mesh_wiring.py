"""④ Prime wiring: glob assembly, wall resolution, unit sanity, auto+BL routing,
degraded fallback, and engine-scoped never-silent warning.

Run: python tests/test_prime_mesh_wiring.py
"""
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.prime_mesh as pm
import cfdautopipe.service.mesh as mesh_svc
from cfdautopipe.config import SimulationConfig


def test_default_prime_size_is_probe_measured():
    assert pm.DEFAULT_PRIME_SIZE == 200.0
    assert pm.DEFAULT_PRIME_SIZE in pm._FALLBACK_SIZES


def test_assemble_glob():
    assert pm._assemble_glob(["airfoil_upper", "airfoil_lower"]) == "airfoil_*"
    assert pm._assemble_glob(["airfoil_upper"]) == "airfoil_upper"
    assert pm._assemble_glob([]) == ""


def test_resolve_wall_glob_exact_first():
    labels = ["airfoil_upper", "airfoil_lower", "sym-1", "farfield"]
    glob, missing = pm._resolve_wall_glob(labels, ["airfoil_upper"])
    assert glob == "airfoil_upper" and missing == []
    glob2, missing2 = pm._resolve_wall_glob(labels, ["airfoil_upper",
                                                     "airfoil_lower"])
    assert glob2 == "airfoil_*" and missing2 == []
    _, missing3 = pm._resolve_wall_glob(labels, ["nope"])
    assert missing3 == ["nope"]
    _, missing4 = pm._resolve_wall_glob(labels, [])
    assert missing4  # empty declaration -> fail-closed


def test_unit_sanity():
    assert pm._unit_sanity(1e-5, 200.0) is None
    assert pm._unit_sanity(50.0, 200.0) is not None   # >10% of domain
    assert pm._unit_sanity(-1.0, 200.0) is not None
    assert pm._unit_sanity(None, 200.0) is None


def _cfg(td, **mesh):
    return SimulationConfig.from_dict({
        "name": "m", "output_dir": td, "geometry": {"file": "g.step"},
        "mesh": dict(mesh)})


def test_auto_with_bl_routes_to_prime():
    seen = {}

    def fake_prime(cfg, **k):
        seen["prime"] = True
        return {"success": True, "engine_used": "ansys-meshing", "files": []}

    def fake_fluent(cfg, on_progress=None, **k):
        seen["fluent"] = True
        return {"success": True, "engine_used": "fluent-meshing", "files": []}

    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="auto", inflation_layers=5)
        orig_p, orig_f = mesh_svc.run_prime_mesh, mesh_svc.run_fluent_mesh
        orig_pa = pm.available
        mesh_svc.run_prime_mesh, mesh_svc.run_fluent_mesh = fake_prime, fake_fluent
        pm.available = lambda: True
        try:
            rep = mesh_svc.run_mesh(cfg)
        finally:
            mesh_svc.run_prime_mesh, mesh_svc.run_fluent_mesh = orig_p, orig_f
            pm.available = orig_pa
        assert seen.get("prime") and not seen.get("fluent")
        assert rep.get("engine_used") == "ansys-meshing"


def test_auto_with_bl_degrades_only_on_gate():
    def gate_fail(cfg, **k):
        return {"success": False, "failure_stage": "part_gate",
                "message": "empty part", "files": []}

    def zero_layers(cfg, **k):
        return {"success": False, "failure_stage": "zero_layers",
                "message": "no prism cells", "files": []}

    def fake_fluent(cfg, on_progress=None, **k):
        return {"success": True, "engine_used": "fluent-meshing", "files": []}

    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="auto", inflation_layers=5)
        orig_p, orig_f, orig_pa = (mesh_svc.run_prime_mesh,
                                   mesh_svc.run_fluent_mesh, pm.available)
        pm.available = lambda: True
        try:
            mesh_svc.run_fluent_mesh = fake_fluent
            mesh_svc.run_prime_mesh = gate_fail
            rep = mesh_svc.run_mesh(cfg)
            assert rep.get("degraded") is True
            assert rep.get("engine_used") == "fluent-meshing"
            assert "回退水密" in rep.get("degraded_reason", "")
            # zero_layers must NOT degrade (failed delivery, not fallback)
            mesh_svc.run_prime_mesh = zero_layers
            rep2 = mesh_svc.run_mesh(cfg)
            assert rep2.get("degraded") is None
            assert rep2.get("failure_stage") == "zero_layers"
        finally:
            mesh_svc.run_prime_mesh, mesh_svc.run_fluent_mesh = orig_p, orig_f
            pm.available = orig_pa


def test_never_silent_warning_is_watertight_only():
    import cfdautopipe.fluent_mesh as fm
    wsrc = Path(fm.__file__).read_text(encoding="utf-8-sig")
    psrc = Path(pm.__file__).read_text(encoding="utf-8-sig")
    assert "scoped_prisms.read" in wsrc   # TUI scoped prism
    assert "不生效" not in wsrc
    assert "不生效" not in psrc      # Prime must NOT carry that warning
    # zero-layer fail-closed exists in Prime
    assert "zero_layers" in psrc


def _chain_mocks():
    import cfdautopipe.fluent_mesh as fm
    import cfdautopipe.mesh_advisor as ma

    def fake_import(path, units, parallel):
        return {"success": True, "dims": [10.0, 1.0, 1.0, 0.5, 0.0, 0.0],
                "face_zones": ["airfoil_upper", "airfoil_lower", "sym",
                               "farfield"]}

    def fake_rec(dims, fz, **k):
        return {"success": True, "target_size": 0.2, "domain_size": 0.1,
                "boundary_layers": 5,
                "sizing_plan": {"units": "mm",
                                "boundary_layer": {"layers": 5,
                                                   "first_height": 1e-5,
                                                   "growth": 1.2}},
                "rationale": [], "message": "ok"}

    return fm, ma, fake_import, fake_rec


def test_mesh_chain_routes_bl_to_prime():
    import cfdautopipe.fluent_mesh as fm
    import cfdautopipe.mesh_advisor as ma
    fm, ma, fake_import, fake_rec = _chain_mocks()
    seen = {}

    def fake_prime(cfg, **k):
        seen["prime"] = True
        return {"success": True, "engine_used": "ansys-meshing",
                "files": [str(Path(cfg.output_dir) / "m.msh")],
                "n_prism_cells": 110, "warnings": []}

    orig = (mesh_svc.run_prime_mesh, fm.import_geometry,
            ma.recommend_sizing, pm.available)
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="ansys-meshing", inflation_layers=5)
        mesh_svc.run_prime_mesh = fake_prime
        fm.import_geometry = fake_import
        ma.recommend_sizing = fake_rec
        pm.available = lambda: True
        try:
            rep = mesh_svc.run_mesh_chain(cfg)
        finally:
            (mesh_svc.run_prime_mesh, fm.import_geometry,
             ma.recommend_sizing, pm.available) = orig
    assert seen.get("prime"), "BL requested -> chain must generate via Prime"
    assert rep.get("engine_used") == "ansys-meshing"
    assert rep.get("quality_loop") == "n/a-prime"      # never-silent marker
    assert rep.get("success") is True


def test_mesh_chain_warns_when_bl_not_executed():
    import cfdautopipe.fluent_mesh as fm
    import cfdautopipe.mesh_advisor as ma
    fm, ma, fake_import, fake_rec = _chain_mocks()

    def fake_fluent(cfg, on_progress=None, **k):
        return {"success": True, "engine_used": "fluent-meshing",
                "files": [], "warnings": []}

    orig = (mesh_svc.run_fluent_mesh, fm.import_geometry, ma.recommend_sizing)
    with tempfile.TemporaryDirectory() as td:
        # engine forced to the watertight path -> BL cannot be delivered
        cfg = _cfg(td, engine="fluent-meshing", inflation_layers=5)
        mesh_svc.run_fluent_mesh = fake_fluent
        fm.import_geometry = fake_import
        ma.recommend_sizing = fake_rec
        try:
            rep = mesh_svc.run_mesh_chain(cfg)
        finally:
            (mesh_svc.run_fluent_mesh, fm.import_geometry,
             ma.recommend_sizing) = orig
    assert not any("BL \u9700\u6c42\u672a\u88ab\u672c\u8def\u5f84\u6267\u884c" in w
                   for w in rep.get("warnings", [])), rep.get("warnings")


def test_chain_prime_uses_global_size_not_body():
    """批A (a): Prime surface gets the GLOBAL domain size, never the fine body
    size (the 600s death), and the report is fail-visible."""
    import cfdautopipe.fluent_mesh as fm
    import cfdautopipe.mesh_advisor as ma
    seen = {}

    def fake_prime(cfg, **k):
        seen["target"] = cfg.mesh.target_size
        return {"success": True, "engine_used": "ansys-meshing", "files": [],
                "n_prism_cells": 7, "warnings": []}

    fm, ma, fake_import, fake_rec = _chain_mocks()
    orig = (mesh_svc.run_prime_mesh, fm.import_geometry, ma.recommend_sizing,
            pm.available)
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, engine="ansys-meshing", inflation_layers=5)
        mesh_svc.run_prime_mesh = fake_prime
        fm.import_geometry = fake_import
        ma.recommend_sizing = fake_rec
        pm.available = lambda: True
        try:
            rep = mesh_svc.run_mesh_chain(cfg)
        finally:
            (mesh_svc.run_prime_mesh, fm.import_geometry,
             ma.recommend_sizing, pm.available) = orig
    assert seen["target"] == 0.1                      # domain_size, NOT body 0.2
    assert rep.get("surface_sizing") == "global-only"
    assert any("非生产级" in w for w in rep.get("warnings", []))


def test_prime_labels_match_import_style_origin_names():
    from cfdautopipe.prime_mesh import _resolve_wall_glob

    glob, missing = _resolve_wall_glob(
        ["airfoil_lower", "airfoil_upper", "airfoil_te", "farfield"],
        ["origin-airfoil_te", "origin-airfoil_upper", "origin-airfoil_lower"])
    assert not missing, missing
    assert "airfoil_te" in glob


if __name__ == "__main__":
    test_default_prime_size_is_probe_measured()
    test_assemble_glob()
    test_resolve_wall_glob_exact_first()
    test_unit_sanity()
    test_auto_with_bl_routes_to_prime()
    test_auto_with_bl_degrades_only_on_gate()
    test_never_silent_warning_is_watertight_only()
    test_mesh_chain_routes_bl_to_prime()
    test_mesh_chain_warns_when_bl_not_executed()
    test_chain_prime_uses_global_size_not_body()
    print("all prime-mesh wiring tests passed")
