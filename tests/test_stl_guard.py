"""A2: facet formats must be intercepted before the watertight workflow.

STL/OBJ are preview-only; giving them to Fluent Meshing fails deep inside. Catch
it at import time with plain guidance.

Run: python tests/test_stl_guard.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_mesh
from cfdautopipe.config import SimulationConfig
from cfdautopipe.validation import validate_config


def _cfg(**over):
    data = {"name": "g", "geometry": {"file": "x.stl", "units": "mm"},
            "mesh": {"engine": "auto"}}
    data.update(over)
    return SimulationConfig.from_dict(data)


def test_validation_rejects_facet_for_watertight():
    res = validate_config(_cfg())
    assert not res.ok
    assert any(i.code == "geometry.facet_not_meshable" for i in res.errors)


def test_case_or_manual_or_prime_bypasses():
    # Pin C (③ B案): case-carried BCs must be declared (empty boundaries + case).
    assert validate_config(_cfg(
        case_file="c.cas.h5", boundary={"use_case_bcs": True})).ok
    assert validate_config(_cfg(mesh_mode="manual")).ok
    assert validate_config(_cfg(mesh={"engine": "ansys-meshing"})).ok
    assert validate_config(_cfg(mesh={"engine": "fluent-meshing"})).ok is False


def test_import_geometry_early_guard():
    with tempfile.TemporaryDirectory() as td:
        g = Path(td) / "part.stl"
        g.write_text("solid\n", encoding="utf-8")
        rep = fluent_mesh.import_geometry(str(g))
        assert rep["success"] is False
        assert rep["failure_kind"] == "facet_format"
        assert "面片" in rep["message"]
        rep2 = fluent_mesh.mesh_geometry(str(g), str(Path(td) / "o.msh"))
        assert rep2["success"] is False
        assert "面片" in rep2["message"]


if __name__ == "__main__":
    test_validation_rejects_facet_for_watertight()
    test_case_or_manual_or_prime_bypasses()
    test_import_geometry_early_guard()
    print("all stl-guard tests passed")
