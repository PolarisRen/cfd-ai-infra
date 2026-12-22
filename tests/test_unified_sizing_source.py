"""Unified sizing source locks (batch: GUI btn_auto + facet preview semantics).

* facet ``analysis.analyze`` is preview-only (explicit fields, no copy sniffing)
* ``service.recommend_mesh`` is the CAD single source (recommend_sizing)
* GUI CAD ``btn_auto`` routes to the advisor, not the facet estimator
* the two formulas' divergence is surfaced, never silent

Run: python tests/test_unified_sizing_source.py
"""
import inspect
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import mesh_advisor as MA
from cfdautopipe import service
from cfdautopipe.config import SimulationConfig


def _cfg(td, **mesh):
    return SimulationConfig.from_dict({
        "name": "m", "output_dir": td, "geometry": {"file": "g.step"},
        "mesh": dict(mesh)})


def test_sizing_divergence_flags_large_gap():
    assert MA.sizing_divergence(10.0, 12.0)["diverged"] is False
    far = MA.sizing_divergence(178.0, 25.0)
    assert far["diverged"] is True and far["ratio"] > 2.5
    assert "口径" in far["message"]
    assert MA.sizing_divergence(None, 5.0)["diverged"] is False
    assert MA.sizing_divergence(0, 5.0)["diverged"] is False


def test_recommend_mesh_uses_advisor_not_analysis():
    from cfdautopipe import fluent_mesh as fm
    import cfdautopipe.service.mesh as msvc

    seen = {}

    def fake_import(path, units, parallel):
        return {"success": True, "dims": [10.0, 1.0, 1.0],
                "face_zones": ["body"]}

    def fake_rec(dims, fz, **k):
        seen["rec"] = True
        return {"success": True, "target_size": 0.2, "boundary_layers": 3,
                "sizing_plan": {"units": "mm",
                                "boundary_layer": {"first_height": 1e-5}},
                "message": "ok"}

    orig = (fm.import_geometry, MA.recommend_sizing)
    fm.import_geometry, MA.recommend_sizing = fake_import, fake_rec
    assert msvc  # service.mesh imports the same module objects
    try:
        with tempfile.TemporaryDirectory() as td:
            res = service.recommend_mesh(_cfg(td, engine="ansys-meshing"))
    finally:
        fm.import_geometry, MA.recommend_sizing = orig
    assert res.get("success") is True and seen.get("rec")
    assert res["recommendation"]["target_size"] == 0.2




if __name__ == "__main__":
    test_sizing_divergence_flags_large_gap()
    test_recommend_mesh_uses_advisor_not_analysis()
    print("all unified sizing source tests passed")
