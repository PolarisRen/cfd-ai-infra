"""Item-1 layer-1 (advisor abort) + mesh.body_name_expr plumbing (offline).

Run: python tests/test_bad_zone_probe.py
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_mesh, history, mesh_advisor
from cfdautopipe.config import SimulationConfig
from cfdautopipe.service import mesh as svc_mesh
from cfdautopipe.service.common import to_config_dict


def test_body_name_expr_config_roundtrip():
    cfg = SimulationConfig.from_dict(
        {"name": "x", "mesh": {"body_name_expr": "no_such"}})
    assert cfg.mesh.body_name_expr == "no_such"
    assert to_config_dict(cfg)["mesh"]["body_name_expr"] == "no_such"
    assert SimulationConfig.from_dict({"name": "x"}).mesh.body_name_expr == "*"


def test_run_mesh_chain_aborts_on_bad_body_name_expr():
    """The advisor must abort BEFORE generation; a fail record is persisted."""
    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            cfg = SimulationConfig.from_dict({
                "name": "bad",
                "geometry": {"file": str(Path(td) / "g.stl"), "units": "m"},
                "mesh": {"body_name_expr": "no_such_zone"},
                "output_dir": td})
            seen = {}

            def fake_import(*_a, **_k):
                return {"success": True, "dims": [1.0, 1.0, 1.0],
                        "face_zones": ["wall", "inlet"]}

            def fake_rec(_dims, _zones, **kw):
                seen["expr"] = kw.get("body_name_expr")
                return {"success": False, "target_size": None, "sizing_plan": None,
                        "rationale": [], "warnings": [],
                        "message": "body_name_expr 'no_such_zone' matched no face zone"}

            with mock.patch.object(fluent_mesh, "import_geometry",
                                   side_effect=fake_import), \
                 mock.patch.object(mesh_advisor, "recommend_sizing",
                                   side_effect=fake_rec):
                rep = svc_mesh.run_mesh_chain(cfg)

            assert seen["expr"] == "no_such_zone"     # cfg value flowed through
            assert rep["success"] is False
            assert rep["final_verdict"] == "fail"
            assert not rep.get("rounds") and not rep.get("files")
            h = history.geometry_hash(cfg.geometry.file, cfg.geometry.units)
            recs = history.find_by_hash(
                h, path=os.environ["CFDAUTOPIPE_HISTORY"])
            assert recs and recs[-1]["final_verdict"] == "fail"
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


def test_placeholder_zone_name_rejected():
    """P2b gate: an LLM placeholder must be rejected at load, not run."""
    from cfdautopipe.config import ConfigError
    for data in (
        {"name": "x", "boundary": {"boundaries": {"<?>inlet": {"type": "velocity-inlet"}}}},
        {"name": "x", "mesh": {"body_name_expr": "<?>body"}},
        {"name": "x", "results": {"forces": ["{{zone}}"]}},
    ):
        try:
            SimulationConfig.from_dict(data)
            assert False, f"placeholder accepted: {data}"
        except ConfigError:
            pass
    # a normal name still loads
    cfg = SimulationConfig.from_dict(
        {"name": "x", "boundary": {"boundaries": {"inlet": {"type": "velocity-inlet"}}}})
    assert "inlet" in cfg.boundary.boundaries


def test_diff_zone_names_is_literal():
    from cfdautopipe.mesh_advisor import diff_zone_names
    d = diff_zone_names(["origin-airfoil_upper", "origin-sym-1"],
                        ["airfoil_upper", "origin-sym-1"])
    assert d["added"] == ["airfoil_upper"]
    assert d["removed"] == ["origin-airfoil_upper"]
    assert d["changed"] is True and d["maybe_renamed"] is True
    same = diff_zone_names(["a", "b"], ["a", "b"])
    assert same == {"added": [], "removed": [], "changed": False,
                    "maybe_renamed": False}


def test_run_mesh_chain_records_failure_stage_kind():
    """P1: an import-read failure must land stage/kind in the message + history."""
    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            cfg = SimulationConfig.from_dict({
                "name": "f",
                "geometry": {"file": str(Path(td) / "g.step"), "units": "mm"},
                "output_dir": td})
            bad = {"success": False, "failure_stage": "read_face_zones",
                   "failure_kind": "no_output",
                   "message": "imported, but the session produced no zone list"}
            with mock.patch.object(fluent_mesh, "import_geometry",
                                   return_value=bad):
                rep = svc_mesh.run_mesh_chain(cfg)
            assert rep["success"] is False and rep["final_verdict"] == "fail"
            assert rep["failure_stage"] == "read_face_zones"
            assert rep["failure_kind"] == "no_output"
            assert "[stage=read_face_zones, kind=no_output]" in rep["message"]
            h = history.geometry_hash(cfg.geometry.file, cfg.geometry.units)
            recs = history.find_by_hash(
                h, path=os.environ["CFDAUTOPIPE_HISTORY"])
            assert recs and recs[-1]["failure_stage"] == "read_face_zones"
            assert recs[-1]["failure_kind"] == "no_output"
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


def test_explicit_body_name_expr_overrides_config():
    with tempfile.TemporaryDirectory() as td:
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            cfg = SimulationConfig.from_dict({
                "name": "x",
                "geometry": {"file": str(Path(td) / "g.stl"), "units": "m"},
                "mesh": {"body_name_expr": "from_config"},
                "output_dir": td})
            seen = {}

            def fake_rec(_dims, _zones, **kw):
                seen["expr"] = kw.get("body_name_expr")
                return {"success": False, "message": "stop here"}

            with mock.patch.object(fluent_mesh, "import_geometry",
                                   return_value={"success": True, "dims": [1, 1, 1],
                                                 "face_zones": ["wall"]}), \
                 mock.patch.object(mesh_advisor, "recommend_sizing",
                                   side_effect=fake_rec):
                svc_mesh.run_mesh_chain(cfg, body_name_expr="explicit")
            assert seen["expr"] == "explicit"
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)


if __name__ == "__main__":
    test_body_name_expr_config_roundtrip()
    test_placeholder_zone_name_rejected()
    test_diff_zone_names_is_literal()
    test_run_mesh_chain_aborts_on_bad_body_name_expr()
    test_run_mesh_chain_records_failure_stage_kind()
    test_explicit_body_name_expr_overrides_config()
    print("all bad-zone probe tests passed")
