"""Offline/mock tests for the optional route-A PyAnsys adapter skeleton.

Run directly:
    .venv\\Scripts\\python.exe tests\\test_route_a_pyansys.py
or with pytest if available.  No service, license, network, Fluent or MPI is
used; installed Ansys packages are only inspected read-only by the probe.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import route_a_pyansys as ra


def _assert_error(code, fn):
    try:
        fn()
    except ra.PyAnsysPlanError as exc:
        assert exc.code == code, f"expected error code {code!r}, got {exc.code!r}: {exc}"
        assert isinstance(str(exc), str) and str(exc)
        assert exc.to_dict()["error"] == code
        return exc
    raise AssertionError(f"expected PyAnsysPlanError with code {code!r}")


def test_lazy_import_and_planning_do_not_import_ansys():
    code = "\n".join([
        "import sys",
        "import cfdautopipe.route_a_pyansys as ra",
        "assert not any(k == 'ansys' or k.startswith('ansys.') for k in sys.modules), 'imported ansys at module import'",
        "p = ra.probe_pyansys_backends()",
        "assert p['service_launched'] is False",
        "assert not any(k == 'ansys' or k.startswith('ansys.') for k in sys.modules), 'probe imported ansys'",
        "g = ra.build_geometry_cleanup_request('model.stp')",
        "q = ra.build_prime_mesh_plan('model.stl')",
        "assert g['service_started'] is False and q['service_started'] is False",
        "assert not any(k == 'ansys' or k.startswith('ansys.') for k in sys.modules), 'builders imported ansys'",
        "print('ok')",
    ])
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    assert proc.stdout.strip() == "ok"


def test_probe_metadata_and_optional_api_check_without_service():
    probe = ra.probe_pyansys_backends()
    assert probe["schema_version"] == ra.PROBE_SCHEMA_VERSION
    assert probe["service_launched"] is False
    assert probe["license_checked"] is False
    assert probe["include_api"] is False
    assert set(probe["backends"]) == {"geometry", "prime"}
    assert probe["python"]["version"].count(".") >= 2
    for key, dist in (("geometry", ra.GEOMETRY_DISTRIBUTION), ("prime", ra.PRIME_DISTRIBUTION)):
        info = probe["backends"][key]
        assert info["distribution"] == dist
        assert info["service_launched"] is False
        assert info["import_checked"] is False
        assert info["api_ok"] is None
        if info["available"]:
            assert info["module_spec_found"] is True
            assert info["status"] in ("available_offline_metadata", "importable_version_unknown")
        else:
            assert info["status"] in ("not_installed", "distribution_found_but_module_missing")
        if key == "geometry" and info["version"] is not None:
            assert isinstance(info["version"], str)
            assert info["requires_python"] is not None

    api_probe = ra.probe_pyansys_backends(include_api=True)
    assert api_probe["service_launched"] is False
    assert api_probe["include_api"] is True
    for key, info in api_probe["backends"].items():
        if info["available"]:
            assert info["import_checked"] is True
            assert info["import_ok"] is True, (key, info["error"], info["missing_api"])
            assert info["api_ok"] is True, (key, info["missing_api"], info["error"])
            assert info["status"] == "api_verified_offline_no_service"
            assert info["missing_api"] == []


def test_probe_missing_packages_and_mock_import_failures_are_safe():
    with mock.patch.object(ra, "_package_present", return_value=False), \
            mock.patch.object(ra.importlib.metadata, "version",
                              side_effect=ra.importlib.metadata.PackageNotFoundError("ansys")):
        missing = ra.probe_pyansys_backends(include_api=True)
    assert missing["service_launched"] is False
    assert missing["any_available"] is False
    assert missing["all_available"] is False
    for info in missing["backends"].values():
        assert info["available"] is False
        assert info["status"] == "not_installed"
        assert info["import_checked"] is False
        assert info["api_ok"] is None
        assert info["service_launched"] is False

    # Simulate installed metadata plus a runtime/license import failure: the
    # probe must report the error, not raise and not attempt any launcher.
    with mock.patch.object(ra, "_package_present", return_value=True), \
            mock.patch.object(ra.importlib.metadata, "version", return_value="0.0.0-mock"), \
            mock.patch.object(ra.importlib.metadata, "metadata",
                              side_effect=ra.importlib.metadata.PackageNotFoundError("mock")), \
            mock.patch.object(ra.importlib, "import_module",
                              side_effect=RuntimeError("license unavailable (mock)")):
        failed = ra.probe_pyansys_backends(include_api=True)
    assert failed["service_launched"] is False
    for info in failed["backends"].values():
        assert info["available"] is True
        assert info["import_checked"] is True
        assert info["import_ok"] is False
        assert info["api_ok"] is False
        assert info["status"] == "import_failed"
        assert "license unavailable (mock)" in info["error"]

    # Builders must never import optional backends either.
    with mock.patch.object(ra.importlib, "import_module",
                           side_effect=AssertionError("builder must not import ansys")):
        assert ra.build_geometry_cleanup_request("model.step")["service_started"] is False
        assert ra.build_prime_mesh_plan("model.stl")["service_started"] is False


def test_geometry_cleanup_request_plan_fields_and_real_api_names():
    req = ra.build_geometry_cleanup_request(
        "model.stp",
        import_options={"import_names": True, "import_named_selections": True},
        steps=["inspect_geometry", "find_and_fix_stitch_faces"],
        step_params={"find_and_fix_stitch_faces": {"max_distance": 0.01}},
        tessellation={
            "surface_deviation": 0.05,
            "angle_deviation_deg": 10.0,
            "max_aspect_ratio": 0.0,
            "max_edge_length": 0.0,
            "watertight": True,
        },
        export_path="cleaned.scdocx",
        export_format="SCDOCX",
        named_selections=["wall_main", "wall_fin"],
    )
    assert req["schema_version"] == ra.SCHEMA_VERSION
    assert req["plan_kind"] == "geometry_cleanup_request"
    assert req["status"] == "plan_only_not_executed"
    assert req["executable"] is False
    assert req["service_started"] is False
    assert req["license_checked"] is False
    assert req["requires_explicit_approval"] is True
    assert req["backend"]["api_verified_against"] == "0.15.5"
    assert req["modeler"]["launch"]["status"] == "not_launched"
    assert req["modeler"]["launch"]["service"] == "launch_modeler_with_geometry_service"

    imp = req["import"]
    assert imp["api"] == "ansys.geometry.core.modeler.Modeler.open_file"
    assert imp["parameters"]["file_path"] == "model.stp"
    assert imp["parameters"]["upload_to_server"] is False
    assert set(imp["import_options"]) == {
        "cleanup_bodies", "import_coordinate_systems", "import_curves",
        "import_hidden_components_and_geometry", "import_names", "import_planes",
        "import_points", "import_named_selections",
    }
    assert imp["import_options"]["import_names"] is True
    assert imp["import_options"]["import_named_selections"] is True
    assert imp["import_options"]["cleanup_bodies"] is False

    steps = req["steps"]
    assert [s["step"] for s in steps] == ["inspect_geometry", "find_and_fix_stitch_faces"]
    assert steps[0]["api"] == "ansys.geometry.core.tools.repair_tools.RepairTools.inspect_geometry"
    assert steps[0]["mutates_geometry"] is False
    assert steps[1]["api"] == "ansys.geometry.core.tools.repair_tools.RepairTools.find_and_fix_stitch_faces"
    assert steps[1]["mutates_geometry"] is True
    assert steps[1]["parameters"] == {"max_distance": 0.01}
    assert req["step_calls"][1]["arguments"] == {"max_distance": 0.01}

    tess = req["tessellation"]
    assert tess["status"] == "planned_not_executed"
    assert tess["api"] == "ansys.geometry.core.designer.design.Design.get_raw_tessellation"
    assert tess["options_type"] == "ansys.geometry.core.misc.options.TessellationOptions"
    opts = tess["options"]
    assert opts["surface_deviation"] == 0.05
    assert opts["angle_deviation_deg"] == 10.0
    assert abs(opts["angle_deviation_rad"] - math.radians(10.0)) < 1e-12
    assert opts["watertight"] is True

    assert req["export"]["api"] == "ansys.geometry.core.designer.design.Design.download"
    assert req["export"]["parameters"]["format"] == "SCDOCX"
    assert req["export"]["parameters"]["file_location"] == "cleaned.scdocx"
    assert req["named_selection_plan"]["create_api"] == \
        "ansys.geometry.core.designer.design.Design.create_named_selection"
    assert [s["name"] for s in req["named_selection_plan"]["selections"]] == ["wall_main", "wall_fin"]
    assert all(s["members"] is None and s["requires_live_selection_objects"] for s in
               req["named_selection_plan"]["selections"])
    assert req["api_bindings"]["tessellate"] == tess["api"]
    assert req["api_bindings"]["export"] == req["export"]["api"]
    assert isinstance(req["warnings"], list) and req["warnings"]
    json.dumps(req)  # must be plain JSON data

    # Defaults: single read-only inspect step, no tessellation/export requested.
    default = ra.build_geometry_cleanup_request(Path("model.scdocx"))
    assert [s["step"] for s in default["steps"]] == ["inspect_geometry"]
    assert default["tessellation"]["status"] == "not_requested"
    assert default["export"]["status"] == "not_requested"
    assert default["named_selection_plan"]["selections"] == []


def test_geometry_cleanup_request_validation_errors():
    _assert_error("unsupported_geometry_format",
                  lambda: ra.build_geometry_cleanup_request(""))
    _assert_error("unsupported_geometry_format",
                  lambda: ra.build_geometry_cleanup_request("   "))
    _assert_error("unsupported_geometry_format",
                  lambda: ra.build_geometry_cleanup_request("model.stl"))
    _assert_error("unknown_import_option",
                  lambda: ra.build_geometry_cleanup_request("model.stp", import_options={"bogus": True}))
    _assert_error("invalid_import_options",
                  lambda: ra.build_geometry_cleanup_request("model.stp", import_options={"import_names": "yes"}))
    _assert_error("unsupported_geometry_step",
                  lambda: ra.build_geometry_cleanup_request("model.stp", steps=["delete_everything"]))
    _assert_error("empty_geometry_steps",
                  lambda: ra.build_geometry_cleanup_request("model.stp", steps=[]))
    _assert_error("duplicate_geometry_step",
                  lambda: ra.build_geometry_cleanup_request("model.stp", steps=["inspect_geometry", "inspect_geometry"]))
    _assert_error("inspect_geometry_required_first",
                  lambda: ra.build_geometry_cleanup_request("model.stp", steps=["repair_geometry"]))
    _assert_error("invalid_step_parameter",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", steps=["inspect_geometry", "share_topology"],
                      step_params={"share_topology": {"bogus": 1}}))
    _assert_error("invalid_step_parameter",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", steps=["inspect_geometry", "share_topology"],
                      step_params={"share_topology": {"tol": -1.0}}))
    _assert_error("invalid_step_parameter",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", step_params={"repair_geometry": {"bodies": []}}))
    _assert_error("invalid_tessellation",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", tessellation={"surface_deviation": -1.0, "angle_deviation_deg": 10.0}))
    _assert_error("invalid_tessellation",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", tessellation={"surface_deviation": 0.1, "angle_deviation_deg": float("nan")}))
    _assert_error("invalid_tessellation",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", tessellation={"angle_deviation_deg": 10.0}))
    _assert_error("invalid_tessellation",
                  lambda: ra.build_geometry_cleanup_request(
                      "model.stp", tessellation={"surface_deviation": 0.1, "angle_deviation_deg": 10.0,
                                                 "watertight": "yes"}))
    _assert_error("unsupported_export_format",
                  lambda: ra.build_geometry_cleanup_request("model.stp", export_format="STL"))
    _assert_error("invalid_export_path",
                  lambda: ra.build_geometry_cleanup_request("model.stp", export_path="", export_format="STEP"))
    _assert_error("duplicate_named_selection",
                  lambda: ra.build_geometry_cleanup_request("model.stp", named_selections=["wall", "wall"]))
    _assert_error("invalid_named_selections",
                  lambda: ra.build_geometry_cleanup_request("model.stp", named_selections="wall"))
    _assert_error("unsupported_geometry_launcher",
                  lambda: ra.build_geometry_cleanup_request("model.stp", service_launcher="launch_fluent"))
    _assert_error("invalid_named_selections",
                  lambda: ra.build_geometry_cleanup_request("model.stp", named_selections=["  "]))


def _full_prime_kwargs():
    return {
        "length_unit": "MM",
        "global_sizing": {"min": 4.0, "max": 20.0, "growth_rate": 1.2},
        "size_controls": [
            {
                "name": "a0_curvature",
                "type": "CURVATURE",
                "params": {"min": 4.0, "max": 20.0, "growth_rate": 1.2,
                           "normal_angle": 18.0, "use_cad_curvature": False},
                "scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                          "zone_expression": "*"},
            },
            {
                "name": "a0_soft",
                "type": "SOFT",
                "params": {"max": 20.0, "growth_rate": 1.2},
            },
        ],
        "boi": {
            "name": "a0_boi_from_face_zonelets",
            "face_zonelets": [10, 11],
            "params": {
                "boi_type": "OFFSETBOX",
                "perform_initial_wrap": False,
                "flow_dir": "X",
                "side_scale": 1.2,
                "wake_scale": 1.5,
                "wake_levels": 2,
            },
        },
        "prism": {
            "name": "a0_wall_bl_plan",
            "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                              "zone_expression": "*wall*"},
            "growth": {"offset_type": "UNIFORM", "n_layers": 6, "growth_rate": 1.15,
                       "first_height": 0.003},
        },
        "volume": {"fill_type": "HEXCORETET", "size_field_type": "GEOMETRIC",
                   "max_size": 20.0},
        "quality": {
            "cell_quality_measures": ["SKEWNESS", "ORTHOSKEW"],
            "quality_limit": [0.90, 0.10],
            "scope": {"entity_type": "VOLUME", "evaluation_type": "ZONES",
                      "zone_expression": "*"},
        },
        "export_path": "out.msh",
        "export_format": "FLUENT_MESH",
    }


def test_prime_mesh_plan_fields_real_api_bindings_and_enums():
    plan = ra.build_prime_mesh_plan("model.stl", **_full_prime_kwargs())
    assert plan["schema_version"] == ra.SCHEMA_VERSION
    assert plan["plan_kind"] == "prime_mesh_plan"
    assert plan["status"] == "plan_only_not_executed"
    assert plan["executable"] is False
    assert plan["automatic_execution_ready"] is False
    assert plan["service_started"] is False
    assert plan["license_checked"] is False
    assert plan["requires_explicit_approval"] is True
    assert plan["backend"]["api_verified_against"] == "0.10.4"
    assert plan["source"] == {"path": "model.stl", "suffix": ".stl"}
    assert plan["units"] == {
        "length_unit": "MM",
        "inputs_are_in_length_unit": True,
        "unit_conversion_applied": False,
        "note": plan["units"]["note"],
    }
    assert plan["launch"]["status"] == "not_launched"
    assert plan["launch"]["factory"] == "ansys.meshing.prime.launch_prime"

    assert plan["import"]["api"] == "ansys.meshing.prime.FileIO.import_cad"
    assert plan["import"]["params_type"] == "ansys.meshing.prime.ImportCadParams"
    assert plan["import"]["parameters"] == {
        "file_name": "model.stl", "length_unit": "MM",
        "part_creation_type": "BODY", "cad_reader_route": "PROGRAMCONTROLLED",
    }
    assert plan["global_sizing"]["api"] == "ansys.meshing.prime.Model.set_global_sizing_params"
    assert plan["global_sizing"]["parameters"] == {"min": 4.0, "max": 20.0, "growth_rate": 1.2}

    controls = plan["size_controls"]
    assert [c["name"] for c in controls] == ["a0_curvature", "a0_soft"]
    assert controls[0]["api"] == "ansys.meshing.prime.SizeControl.set_curvature_sizing_params"
    assert controls[0]["params_type"] == "ansys.meshing.prime.CurvatureSizingParams"
    assert controls[0]["scope"]["evaluation_type"] == "ZONES"
    assert controls[1]["api"] == "ansys.meshing.prime.SizeControl.set_soft_sizing_params"

    boi = plan["boi"]
    assert boi["status"] == "planned_not_executed"
    assert boi["api"] == "ansys.meshing.prime.SurfaceUtilities.create_boi"
    assert boi["params_type"] == "ansys.meshing.prime.CreateBOIParams"
    assert boi["face_zonelets"] == [10, 11]
    assert boi["params"]["boi_type"] == "OFFSETBOX"
    assert boi["params"]["flow_dir"] == "X"
    assert boi["params"]["suggested_part_name"] == "a0_boi_from_face_zonelets"
    assert boi["result_ref"] == "CreateBOIResults.part_id"

    prism = plan["prism"]
    assert prism["status"] == "planned_not_executed"
    assert prism["api"] == "ansys.meshing.prime.ControlData.create_prism_control"
    assert prism["growth_api"] == "ansys.meshing.prime.PrismControl.set_growth_params"
    assert prism["params_type"] == "ansys.meshing.prime.PrismControlGrowthParams"
    assert prism["growth"] == {"offset_type": "UNIFORM", "n_layers": 6,
                               "growth_rate": 1.15, "first_height": 0.003}
    assert prism["surface_scope"]["zone_expression"] == "*wall*"

    vol = plan["volume"]
    assert vol["api"] == "ansys.meshing.prime.AutoMesh.mesh"
    assert vol["params_type"] == "ansys.meshing.prime.AutoMeshParams"
    assert vol["parameters"]["volume_fill_type"] == "HEXCORETET"
    assert vol["parameters"]["size_field_type"] == "GEOMETRIC"
    assert vol["parameters"]["max_size"] == 20.0
    assert "prism_control_ids" in vol["parameters"]

    qual = plan["quality"]
    assert qual["api"] == "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary"
    assert qual["params_type"] == "ansys.meshing.prime.VolumeQualitySummaryParams"
    assert qual["cell_quality_measures"] == ["SKEWNESS", "ORTHOSKEW"]
    assert qual["quality_limit"] == [0.90, 0.10]
    assert qual["scope"]["entity_type"] == "VOLUME"
    assert qual["check_api"] == "ansys.meshing.prime.VolumeMeshTool.check_mesh"
    gate = qual["project_hard_gate"]
    assert gate["min_orthogonal_quality_ge"] == 0.05
    assert gate["max_cell_equivolume_skewness_le"] == 0.90
    assert gate["evaluated"] is False

    exp = plan["export"]
    assert exp["api"] == "ansys.meshing.prime.FileIO.export_fluent_meshing_mesh"
    assert exp["params_type"] == "ansys.meshing.prime.ExportFluentMeshingMeshParams"
    assert exp["parameters"] == {"file_name": "out.msh", "cff_format": False}

    step_names = [s["step"] for s in plan["steps"]]
    assert step_names[:4] == [
        "launch_prime_requires_approval", "import_cad",
        "set_global_sizing_params", "create_size_control:a0_curvature",
    ]
    for expected in ("create_size_control:a0_soft", "create_boi",
                     "create_prism_control", "set_prism_surface_scope",
                     "set_prism_growth_params", "generate_volume_mesh",
                     "check_mesh", "volume_quality_summary", "export_mesh"):
        assert expected in step_names, (expected, step_names)
    assert step_names.index("create_boi") < step_names.index("generate_volume_mesh")
    assert step_names.index("create_prism_control") < step_names.index("generate_volume_mesh")

    bindings = plan["api_bindings"]
    assert bindings["launch"] == "ansys.meshing.prime.launch_prime"
    assert bindings["import"] == "ansys.meshing.prime.FileIO.import_cad"
    assert bindings["create_boi"] == "ansys.meshing.prime.SurfaceUtilities.create_boi"
    assert bindings["volume_mesh"] == "ansys.meshing.prime.AutoMesh.mesh"
    assert bindings["quality_summary"] == "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary"
    assert bindings["export_fluent_mesh"] == "ansys.meshing.prime.FileIO.export_fluent_meshing_mesh"
    assert plan["unmapped_a0_boxes"] == []
    assert plan["warnings"]
    json.dumps(plan)

    # Minimal plan (only import) must still be valid data and not request mesh steps.
    minimal = ra.build_prime_mesh_plan("model.step")
    assert minimal["status"] == "plan_only_not_executed"
    assert minimal["global_sizing"]["status"] == "not_requested"
    assert minimal["size_controls"] == []
    assert minimal["boi"]["status"] == "not_requested"
    assert minimal["prism"]["status"] == "not_requested"
    assert minimal["volume"]["status"] == "not_requested"
    assert minimal["quality"]["status"] == "not_requested"
    assert minimal["export"]["status"] == "not_requested"
    assert [s["step"] for s in minimal["steps"]] == ["launch_prime_requires_approval", "import_cad"]

    # Export variants use the real export_fluent_case / export_stl APIs.
    case_plan = ra.build_prime_mesh_plan(
        "model.step", export_path="out.cas.h5", export_format="FLUENT_CASE"
    )
    assert case_plan["export"]["api"] == "ansys.meshing.prime.FileIO.export_fluent_case"
    assert case_plan["export"]["params_type"] == "ansys.meshing.prime.ExportFluentCaseParams"
    stl_plan = ra.build_prime_mesh_plan(
        "model.step", export_path="out.stl", export_format="STL", export_part_ids=[2, 5]
    )
    assert stl_plan["export"]["api"] == "ansys.meshing.prime.FileIO.export_stl"
    assert stl_plan["export"]["parameters"]["part_ids"] == [2, 5]


def test_prime_a0_boxes_are_explicitly_unmapped_not_silently_converted():
    boxes = [
        {"name": "boi_wing_outer_pY", "role": "wing_outer",
         "bounds": {"x": [1170.0, 1218.0], "y": [108.0, 158.0], "z": [-12.0, 12.0]},
         "target_cell_size": 2.5},
        {"name": "boi_wake", "role": "wake",
         "bounds": {"x": [1295.0, 1498.0], "y": [-67.0, 67.0], "z": [-67.0, 67.0]},
         "target_cell_size": 8.0},
    ]
    plan = ra.build_prime_mesh_plan("model.stl", boxes=boxes)
    assert plan["status"] == "plan_only_with_unmapped_boi_boxes"
    assert plan["executable"] is False and plan["automatic_execution_ready"] is False
    assert len(plan["unmapped_a0_boxes"]) == 2
    assert plan["unmapped_a0_boxes"][0]["name"] == "boi_wing_outer_pY"
    assert plan["unmapped_a0_boxes"][0]["bounds"]["x"] == [1170.0, 1218.0]
    assert plan["unmapped_a0_boxes"][0]["mapping_status"] == "unmapped_no_rectangular_box_boi_api"
    assert plan["boi"]["status"] == "not_requested"
    assert all("create_boi" not in s["api"] for s in plan["steps"])
    assert any("no direct rectangular" in w for w in plan["warnings"])
    json.dumps(plan)

    _assert_error("invalid_a0_boxes",
                  lambda: ra.build_prime_mesh_plan("model.stl", boxes="not-a-list"))
    _assert_error("invalid_a0_boxes",
                  lambda: ra.build_prime_mesh_plan("model.stl", boxes=[
                      {"name": "b1", "bounds": {"x": [1, 2], "y": [1, 2]}, "target_cell_size": 1.0}]))
    _assert_error("invalid_a0_boxes",
                  lambda: ra.build_prime_mesh_plan("model.stl", boxes=[
                      {"name": "b1", "bounds": {"x": [2, 2], "y": [1, 2], "z": [1, 2]},
                       "target_cell_size": 1.0}]))
    _assert_error("invalid_a0_boxes",
                  lambda: ra.build_prime_mesh_plan("model.stl", boxes=[
                      {"name": "b1", "bounds": {"x": [1, 2], "y": [1, 2], "z": [1, 2]},
                       "target_cell_size": 0.0}]))
    _assert_error("duplicate_box_name",
                  lambda: ra.build_prime_mesh_plan("model.stl", boxes=[
                      {"name": "b1", "bounds": {"x": [1, 2], "y": [1, 2], "z": [1, 2]},
                       "target_cell_size": 1.0},
                      {"name": "b1", "bounds": {"x": [1, 2], "y": [1, 2], "z": [1, 2]},
                       "target_cell_size": 1.0}]))


def test_prime_mesh_plan_validation_errors():
    _assert_error("unsupported_prime_import_format",
                  lambda: ra.build_prime_mesh_plan(""))
    _assert_error("unsupported_prime_import_format",
                  lambda: ra.build_prime_mesh_plan("model.obj"))
    _assert_error("unsupported_length_unit",
                  lambda: ra.build_prime_mesh_plan("model.stl", length_unit="MM2"))
    _assert_error("unsupported_part_creation_type",
                  lambda: ra.build_prime_mesh_plan("model.stl", part_creation_type="NOPE"))
    _assert_error("unsupported_cad_reader_route",
                  lambda: ra.build_prime_mesh_plan("model.stl", cad_reader_route="NOPE"))
    _assert_error("invalid_global_sizing",
                  lambda: ra.build_prime_mesh_plan("model.stl", global_sizing={"min": 4.0, "max": 20.0}))
    _assert_error("invalid_global_sizing",
                  lambda: ra.build_prime_mesh_plan("model.stl", global_sizing={"min": 30.0, "max": 20.0, "growth_rate": 1.2}))
    _assert_error("invalid_global_sizing",
                  lambda: ra.build_prime_mesh_plan("model.stl", global_sizing={"min": 4.0, "max": 20.0, "growth_rate": 1.0}))
    _assert_error("unsupported_size_control_type",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "MAGIC", "params": {"max": 1.0, "growth_rate": 1.2}}]))
    _assert_error("invalid_size_control",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "CURVATURE", "params": {"min": 4.0, "max": 20.0}}]))
    _assert_error("invalid_size_control",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "CURVATURE",
                       "params": {"min": 30.0, "max": 20.0, "growth_rate": 1.2, "normal_angle": 18.0,
                                  "use_cad_curvature": False}}]))
    _assert_error("invalid_size_control",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "SOFT", "params": {"max": 20.0, "growth_rate": 0.9}}]))
    _assert_error("duplicate_size_control_name",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "same", "type": "SOFT", "params": {"max": 20.0, "growth_rate": 1.2}},
                      {"name": "same", "type": "HARD", "params": {"min": 2.0, "growth_rate": 1.2}}]))
    _assert_error("invalid_size_control",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "SOFT", "params": {"max": 20.0, "growth_rate": 1.2},
                       "scope": {"entity_type": "FACEZONELETS", "evaluation_type": "LABELS"}}]))
    _assert_error("invalid_size_control",
                  lambda: ra.build_prime_mesh_plan("model.stl", size_controls=[
                      {"name": "s1", "type": "SOFT", "params": {"max": 20.0, "growth_rate": 1.2},
                       "scope": {"entity_type": "BOGUS", "evaluation_type": "ZONES", "zone_expression": "*"}}]))
    _assert_error("invalid_boi",
                  lambda: ra.build_prime_mesh_plan("model.stl", boi={"face_zonelets": [], "params": {"boi_type": "OFFSETBOX"}}))
    _assert_error("invalid_boi",
                  lambda: ra.build_prime_mesh_plan("model.stl", boi={"face_zonelets": [1], "params": {}}))
    _assert_error("invalid_boi",
                  lambda: ra.build_prime_mesh_plan("model.stl", boi={
                      "face_zonelets": [1], "params": {"boi_type": "SPHERE"}}))
    _assert_error("invalid_boi",
                  lambda: ra.build_prime_mesh_plan("model.stl", boi={
                      "face_zonelets": [1], "params": {"boi_type": "OFFSETBOX", "flow_dir": "Q"}}))
    _assert_error("invalid_boi",
                  lambda: ra.build_prime_mesh_plan("model.stl", boi={
                      "face_zonelets": [1], "params": {"boi_type": "OFFSETBOX", "bogus": 1}}))
    _assert_error("invalid_prism",
                  lambda: ra.build_prime_mesh_plan("model.stl", prism={
                      "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                                        "zone_expression": "*"},
                      "growth": {"offset_type": "UNIFORM", "n_layers": 6, "growth_rate": 1.15}}))
    _assert_error("invalid_prism",
                  lambda: ra.build_prime_mesh_plan("model.stl", prism={
                      "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                                        "zone_expression": "*"},
                      "growth": {"offset_type": "UNIFORM", "n_layers": 0, "growth_rate": 1.15,
                                 "first_height": 0.003}}))
    _assert_error("invalid_prism",
                  lambda: ra.build_prime_mesh_plan("model.stl", prism={
                      "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                                        "zone_expression": "*"},
                      "growth": {"offset_type": "ASPECTRATIO", "n_layers": 4, "growth_rate": 1.15}}))
    _assert_error("invalid_prism",
                  lambda: ra.build_prime_mesh_plan("model.stl", prism={
                      "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                                        "zone_expression": "*"},
                      "growth": {"offset_type": "LASTRATIO", "n_layers": 4, "first_height": 0.003}}))
    _assert_error("invalid_prism",
                  lambda: ra.build_prime_mesh_plan("model.stl", prism={
                      "surface_scope": {"entity_type": "FACEZONELETS", "evaluation_type": "ZONES",
                                        "zone_expression": "*"},
                      "growth": {"offset_type": "UNIFORM", "n_layers": 4, "growth_rate": 1.15,
                                 "first_height": 0.003, "bogus": True}}))
    _assert_error("invalid_volume_mesh",
                  lambda: ra.build_prime_mesh_plan("model.stl", volume={}))
    _assert_error("unsupported_volume_fill_type",
                  lambda: ra.build_prime_mesh_plan("model.stl", volume={"fill_type": "MAGIC"}))
    _assert_error("unsupported_size_field_type",
                  lambda: ra.build_prime_mesh_plan("model.stl", volume={
                      "fill_type": "TET", "size_field_type": "MAGIC"}))
    _assert_error("invalid_volume_mesh",
                  lambda: ra.build_prime_mesh_plan("model.stl", volume={
                      "fill_type": "TET", "max_size": -1.0}))
    _assert_error("invalid_quality",
                  lambda: ra.build_prime_mesh_plan("model.stl", quality={"cell_quality_measures": []}))
    _assert_error("invalid_quality",
                  lambda: ra.build_prime_mesh_plan("model.stl", quality={
                      "cell_quality_measures": ["SKEWNESS"], "quality_limit": [0.9, 0.1]}))
    _assert_error("invalid_quality",
                  lambda: ra.build_prime_mesh_plan("model.stl", quality={
                      "cell_quality_measures": ["BOGUS"]}))
    _assert_error("unsupported_prime_export_format",
                  lambda: ra.build_prime_mesh_plan("model.stl", export_path="out.xyz", export_format="XYZ"))
    _assert_error("invalid_export_path",
                  lambda: ra.build_prime_mesh_plan("model.stl", export_path="", export_format="FLUENT_MESH"))
    _assert_error("invalid_export_part_ids",
                  lambda: ra.build_prime_mesh_plan("model.stl", export_path="out.stl",
                                                   export_format="STL", export_part_ids=[-1]))


def test_cli_dry_run_and_refusal_paths():
    script = ROOT / "scripts" / "route_a_pyansys_poc.py"
    dry = subprocess.run(
        [sys.executable, str(script), "--dry-run", "--pretty"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert dry.returncode == 0, dry.stderr
    payload = json.loads(dry.stdout)
    assert payload["dry_run"] is True
    assert payload["service_launched"] is False
    assert payload["executable"] is False
    assert payload["geometry_cleanup_request"]["plan_kind"] == "geometry_cleanup_request"
    assert payload["prime_mesh_plan"]["plan_kind"] == "prime_mesh_plan"
    assert payload["probe"]["service_launched"] is False
    assert payload["geometry_cleanup_request"]["modeler"]["launch"]["status"] == "not_launched"
    assert payload["prime_mesh_plan"]["launch"]["status"] == "not_launched"

    refused = subprocess.run(
        [sys.executable, str(script)], cwd=str(ROOT), capture_output=True, text=True
    )
    assert refused.returncode == 2
    err = json.loads(refused.stderr.strip().splitlines()[-1])
    assert err["error"] == "dry_run_required"
    assert err["service_launched"] is False

    bad_input = subprocess.run(
        [sys.executable, str(script), "--dry-run", "--input", "model.stl"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert bad_input.returncode == 2
    err2 = json.loads(bad_input.stderr.strip().splitlines()[-1])
    assert err2["error"] == "unsupported_geometry_format"


if __name__ == "__main__":
    tests = [(name, obj) for name, obj in list(globals().items())
             if name.startswith("test_") and callable(obj)]
    for name, fn in tests:
        fn()
        print("PASS", name)
    print(f"{len(tests)} tests passed")
