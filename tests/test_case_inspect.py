"""Tests for the read-only case/project inspection MVP (``case_inspect.py``).

Run directly (pytest is not required)::

    python tests/test_case_inspect.py

Static readback needs no Fluent / STAR-CCM+ licence.  This public test file
uses temporary synthetic fixtures only; readback of real solver files and the
opt-in live reopen are not included in the public suite.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import case_inspect as ci  # noqa: E402
from cfdautopipe import cli  # noqa: E402

SCHEMA = "cfdautopipe.case_inspection.v1"


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _stl_text() -> str:
    # two triangles sharing an edge -> 4 unique vertices, bounds [-1,1] x [-1,1] x [0,1]
    return "\n".join([
        "solid demo",
        " facet normal 0 0 1",
        "  outer loop",
        "   vertex 0 0 0",
        "   vertex 1 0 0",
        "   vertex 0 1 0",
        "  endloop",
        " endfacet",
        " facet normal 0 0 1",
        "  outer loop",
        "   vertex 1 0 0",
        "   vertex 1 1 0",
        "   vertex 0 1 0",
        "  endloop",
        " endfacet",
        "endsolid demo",
        "",
    ])


def _write_stl(path: Path) -> Path:
    path.write_text(_stl_text(), encoding="utf-8")
    return path


def _write_synthetic_run(run_dir: Path, *, iteration: int = 42) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps({
        "schema": "cfdautopipe.run_lifecycle.v1", "status": "done", "name": "synthetic_run",
        "stage": "save", "iteration": iteration, "exit_code": 0, "elapsed_s": 1.5,
        "latest_forces": {"CL": 0.5, "CD": 0.02, "step": iteration, "forces_complete": True},
        "latest_residuals": {"continuity": 1e-4, "x-velocity": 2e-5},
        "result": {"iterations": iteration, "max_iterations": 100, "converged": False,
                   "success": True, "status": "completed"},
    }), encoding="utf-8")
    (run_dir / "result.json").write_text(json.dumps({
        "solver": "ANSYS Fluent 2025 R1", "success": True, "status": "completed",
        "iterations": iteration, "max_iterations": 100, "CL": 0.5, "CD": 0.02,
        "forces_complete": True, "converged": False, "stop_reason": "max_iterations",
        "scheme": "coupled", "pressure_velocity_coupling": "pseudo-transient",
    }), encoding="utf-8")
    (run_dir / "run_summary.json").write_text(json.dumps({
        "schema": "synthetic.run_summary.v1",
        "solver": "ANSYS Fluent 2025 R1",
        "mesh": {"cells": 1234, "interior_faces": 2000, "vertices": 600},
        "physics": {"steady": True, "segregated_flow": True, "constant_density": True,
                    "turbulent": True, "rans": True, "sst_kw": True,
                    "material": "Air", "density_kg_m3": 1.2, "viscosity_pa_s": 1.8e-5},
        "boundaries": "inlet:InletBoundary,outlet:PressureBoundary,wall:WallBoundary",
        "reference": {"U_m_s": 10.0, "rho_kg_m3": 1.2, "area_m2": 0.5, "length_m": 1.0},
        "limits": ["synthetic fixture, not validation-level"],
    }), encoding="utf-8")
    (run_dir / "config_snapshot.json").write_text(json.dumps({
        "schema": "cfdautopipe.resolved_config.v1",
        "config": {"solve": {"max_iterations": 100}},
        "metadata": {"workflow": "synthetic"},
        "files": [{"label": "case_file", "path": str(run_dir / "case.cas.h5"),
                   "exists": False, "bytes": 0, "sha256": None}],
    }), encoding="utf-8")


def _assert_schema(r: dict) -> None:
    assert isinstance(r, dict), type(r)
    assert r["schema"] == SCHEMA
    for key in ("status", "source_path", "requested_path", "input_kind", "source_format",
                "solver", "version", "read_only", "access_mode", "source_sha256_before",
                "source_sha256_after", "hash_unchanged", "hashed_files", "companion_files",
                "mesh", "zones", "boundaries", "physics", "materials", "solver_settings",
                "reference_values", "iteration", "convergence", "forces", "reports",
                "geometry", "run", "populated_sections", "missing_fields", "limitations",
                "warnings", "provenance", "error"):
        assert key in r, f"missing top-level key {key}"
    assert r["read_only"] is True
    assert r["status"] in ("ok", "partial", "error")
    for key in ("cells", "faces", "interior_faces", "nodes", "vertices", "dimension",
                "cell_zones", "face_zones", "node_zones", "bounds", "quality"):
        assert key in r["mesh"], f"mesh.{key} missing"
    for key in ("cell", "face", "node", "region", "boundary"):
        assert key in r["zones"], f"zones.{key} missing"
    for key in ("models", "solver_type", "time", "energy", "turbulence", "details"):
        assert key in r["physics"], f"physics.{key} missing"
    for key in ("discretization", "under_relaxation", "residual_criteria", "raw", "notes"):
        assert key in r["solver_settings"], f"solver_settings.{key} missing"
    for key in ("current", "max", "source"):
        assert key in r["iteration"], f"iteration.{key} missing"
    for key in ("converged", "stop_reason", "latest_residuals", "residual_history"):
        assert key in r["convergence"], f"convergence.{key} missing"
    for key in ("values", "forces_complete", "reference", "reports", "history_available", "source"):
        assert key in r["forces"], f"forces.{key} missing"
    prov = r["provenance"]
    assert prov["reader"] == "cfdautopipe.case_inspect"
    assert prov["no_save_or_write_to_source"] is True
    assert prov["solver_iterations_executed"] is False
    assert prov["saved_solver_state"] is False
    assert isinstance(r["missing_fields"], list) and isinstance(r["limitations"], list)
    for item in r["missing_fields"]:
        assert isinstance(item, dict) and item.get("field") and item.get("reason")
    json.dumps(r, allow_nan=False)  # strictly JSON-serializable, no NaN/Infinity
    if r["status"] == "partial":
        assert r["missing_fields"], "partial results must explain what is missing"
    if r["status"] == "error":
        assert isinstance(r["error"], dict) and r["error"].get("code")
        assert r["missing_fields"]


# ---------------------------------------------------------------------------
# Format recognition
# ---------------------------------------------------------------------------

def test_format_recognition_by_extension_and_content():
    expected = {
        "a.sim": ("starccm_sim", "starccm"),
        "a.cas": ("fluent_case_legacy", "fluent"),
        "a.cas.h5": ("fluent_case_h5", "fluent"),
        "a.dat.h5": ("fluent_data_h5", "fluent"),
        "a.msh": ("mesh_generic", None),
        "a.msh.h5": ("fluent_mesh_h5", "fluent"),
        "a.stl": ("geometry_stl", "geometry"),
        "a.step": ("geometry_step", "geometry"),
        "a.stp": ("geometry_step", "geometry"),
        "a.scdocx": ("geometry_scdocx", "geometry"),
        "a.h5": ("hdf5_generic", None),
    }
    with tempfile.TemporaryDirectory(prefix="ci_fmt_") as td:
        d = Path(td)
        for name, (fmt, solver) in expected.items():
            p = d / name
            p.write_bytes(b"x")
            info = ci.detect_format(p, sniff_h5=False)
            assert info["source_format"] == fmt, (name, info)
            assert info["solver"] == solver, (name, info)
            assert info["detected_by"] == "extension"
        # content sniff for unknown / misleading extensions
        star = d / "star_payload.bin"
        star.write_bytes(b"{'Binary': '\x07\x08\x02\x07', 'ClassName': 'STAR', 'StatePosition': 100L, 'Version': 3}\n")
        assert ci.detect_format(star)["source_format"] == "starccm_sim"
        stl = d / "surface_payload.bin"
        stl.write_text(_stl_text(), encoding="utf-8")
        assert ci.detect_format(stl)["source_format"] == "geometry_stl"
        gmsh = d / "gmsh_payload.bin"
        gmsh.write_text("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n", encoding="utf-8")
        assert ci.detect_format(gmsh)["source_format"] == "mesh_generic"
        step = d / "step_payload.bin"
        step.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\n", encoding="utf-8")
        assert ci.detect_format(step)["source_format"] == "geometry_step"
        unknown = d / "mystery.xyz"
        unknown.write_text("hello", encoding="utf-8")
        assert ci.detect_format(unknown)["source_format"] in (None, "unknown")
        assert ci.detect_format(d)["source_format"] == "project_run_dir"


def test_detect_hdf5_kind_by_root_layout():
    try:
        import h5py
    except Exception:  # noqa: BLE001
        print("[skip] h5py not installed")
        return
    with tempfile.TemporaryDirectory(prefix="ci_h5_") as td:
        d = Path(td)
        generic = d / "generic.h5"
        with h5py.File(generic, "w") as f:
            f.create_dataset("foo", data=[1, 2, 3])
        info = ci.detect_format(generic)
        assert info["source_format"] == "hdf5_generic", info
        r = ci.inspect_case(generic, timeout_s=20)
        _assert_schema(r)
        assert r["status"] == "error"
        assert r["error"]["code"] == "unsupported_hdf5_layout"
        assert r["error"]["kind"] == "unsupported_format"
        assert ci.exit_code_for_result(r) == 2


# ---------------------------------------------------------------------------
# Unified schema / read-only / geometry
# ---------------------------------------------------------------------------

def test_stl_schema_geometry_and_readonly():
    with tempfile.TemporaryDirectory(prefix="ci_stl_") as td:
        stl = _write_stl(Path(td) / "demo.stl")
        before = _sha(stl)
        stat_before = stl.stat()
        r = ci.inspect_case(stl, timeout_s=20)
        _assert_schema(r)
        assert r["status"] == "partial"
        assert r["source_format"] == "geometry_stl"
        assert r["solver"] == "geometry"
        assert r["input_kind"] == "file"
        assert r["hash_unchanged"] is True
        assert r["source_sha256_before"] == r["source_sha256_after"] == before
        assert "geometry" in r["populated_sections"] and "mesh" not in r["populated_sections"]
        geom = r["geometry"]
        assert geom["kind"] == "stl" and geom["format"] == "ascii"
        assert geom["triangles"] == 2 and geom["vertices"] == 6
        assert geom["unique_vertices"] == 4, geom
        assert geom["bounds"]["min"] == [0.0, 0.0, 0.0]
        assert geom["bounds"]["max"] == [1.0, 1.0, 0.0]
        assert any(m["field"] == "geometry.units" for m in r["missing_fields"])
        assert r["provenance"]["no_solver_started"] is True
        assert r["provenance"]["solver_session_started"] is False
        # file content + mtime untouched by the read-only inspection
        assert _sha(stl) == before
        assert stl.stat().st_mtime_ns == stat_before.st_mtime_ns
        assert stl.stat().st_size == stat_before.st_size
        # human summary renders and still says no solver started
        text = ci.format_summary(r)
        assert "STL" in text or "demo.stl" in text
        assert "否" in text


def test_binary_stl_and_geometry_readers():
    import struct
    with tempfile.TemporaryDirectory(prefix="ci_geom_") as td:
        d = Path(td)
        # binary STL: 1 triangle
        bin_stl = d / "one.stl"
        header = b"binary stl test".ljust(80, b"\x00")
        tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        bin_stl.write_bytes(header + struct.pack("<I", 1) + tri)
        r = ci.inspect_case(bin_stl, timeout_s=20)
        _assert_schema(r)
        assert r["geometry"]["format"] == "binary" and r["geometry"]["triangles"] == 1
        assert r["geometry"]["bounds"]["max"] == [1.0, 1.0, 0.0]

        # STEP (ASCII ISO-10303-21): header + two points + one solid, mm units
        step = d / "part.step"
        step.write_text("\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_DESCRIPTION(('demo part'),'2;1');",
            "FILE_NAME('part.step','2026-01-01T00:00:00',(''),(''),'','','');",
            "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));",
            "ENDSEC;",
            "DATA;",
            "#1=CARTESIAN_POINT('p1',(0.,0.,0.));",
            "#2=CARTESIAN_POINT('p2',(2.,4.,6.));",
            "#3=MANIFOLD_SOLID_BREP('solid',#4);",
            "#4=CLOSED_SHELL('',(#5));",
            "#5=ADVANCED_FACE('',(#6),#7,.T.);",
            "#8=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT($,.MILLI.));",
            "#9=PRODUCT('P1','Demo Product','',(#10));",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ]), encoding="utf-8")
        r = ci.inspect_case(step, timeout_s=20)
        _assert_schema(r)
        assert r["source_format"] == "geometry_step" and r["solver"] == "geometry"
        g = r["geometry"]
        assert g["kind"] == "step" and g["format"] == "ISO-10303-21"
        assert g["header"]["schema"] == ["AUTOMOTIVE_DESIGN"]
        assert g["entity_counts"]["CARTESIAN_POINT"] == 2
        assert g["entity_counts"]["MANIFOLD_SOLID_BREP"] == 1
        assert g["bounds"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 4.0, 6.0]}
        assert g["units"] == "mm"
        assert "Demo Product" in g["product_names"]
        assert r["hash_unchanged"] is True

        # synthetic scdocx (SpaceClaim zip): app.xml + document.xml + renderlist.xml
        sc = d / "part.scdocx"
        with zipfile.ZipFile(sc, "w") as z:
            z.writestr("docProps/app.xml",
                       '<?xml version="1.0"?><Properties><Application>SpaceClaim</Application>'
                       "<LengthType>MM</LengthType><AppVersion>1.2.3</AppVersion></Properties>")
            z.writestr("SpaceClaim/document.xml",
                       '<?xml version="1.0"?><Document version="1.640"><importPath>C:\\\\demo\\\\a.stl</importPath></Document>')
            z.writestr("SpaceClaim/versions.xml",
                       "<VersionHistory><HighestSavedFromMajorReleases><int>640</int></HighestSavedFromMajorReleases></VersionHistory>")
            z.writestr("SpaceClaim/Graphics/renderlist.xml",
                       '<RenderList Version="0.5"><View Id="a" Items="1" Box="0,-0.5,-0.5,7,0.5,0.5">'
                       '<Item><Body Id="0:22" Visible="1"/></Item></View>'
                       '<View Id="b" Items="1" Box="0,-0.5,-0.5,7,0.5,0.5">'
                       '<Item><Body Id="0:22" Visible="1"/></Item></View></RenderList>')
        r = ci.inspect_case(sc, timeout_s=20)
        _assert_schema(r)
        assert r["source_format"] == "geometry_scdocx"
        g = r["geometry"]
        assert g["application"] == "SpaceClaim" and g["units"] == "MM"
        assert g["body_count"] == 1, g
        assert g["bounds"]["min"] == [0.0, -0.5, -0.5] and g["bounds"]["max"] == [7.0, 0.5, 0.5]
        assert r["hash_unchanged"] is True

        # Gmsh ASCII 2.2 .msh
        gmsh = d / "mesh.msh"
        gmsh.write_text("\n".join([
            "$MeshFormat", "2.2 0 8", "$EndMeshFormat",
            "$PhysicalNames", "2", '1 1 "inlet"', '2 2 "fluid"', "$EndPhysicalNames",
            "$Nodes", "3", "1 0 0 0", "2 1 0 0", "3 0 1 0", "$EndNodes",
            "$Elements", "2", "1 1 2 1 1 2", "2 2 2 2 1 2 3", "$EndElements",
        ]), encoding="utf-8")
        r = ci.inspect_case(gmsh, timeout_s=20)
        _assert_schema(r)
        assert r["source_format"] == "mesh_generic" and r["solver"] is None
        assert r["mesh"]["nodes"] == 3 and r["mesh"]["elements"] == 2
        assert r["geometry"]["format"] == "Gmsh 2.2"
        assert [g["name"] for g in r["geometry"]["physical_groups"]] == ["inlet", "fluid"]
        assert r["mesh"]["details"]["element_types"] == {"line(2-node)": 1, "triangle(3-node)": 1}
        assert r["hash_unchanged"] is True

        # Fluent legacy text header -> partial structured result, no error
        legacy = d / "legacy.msh"
        legacy.write_text('(0 "written by ANSYS Meshing")\n(4 (60 0 0 1 2 4 4 4 8 4 8 4))\n', encoding="utf-8")
        r = ci.inspect_case(legacy, timeout_s=20)
        _assert_schema(r)
        assert r["source_format"] == "fluent_mesh_legacy" and r["solver"] == "fluent"
        assert r["status"] == "partial" and r["error"] is None
        assert any("legacy" in m["reason"].lower() or "legacy" in m["field"].lower() or
                   "--app" in m["reason"] for m in r["missing_fields"])


# ---------------------------------------------------------------------------
# Run directory reading
# ---------------------------------------------------------------------------

def test_synthetic_run_directory_reading():
    with tempfile.TemporaryDirectory(prefix="ci_run_") as td:
        run_dir = Path(td) / "demo_run"
        _write_synthetic_run(run_dir)
        r = ci.inspect_case(run_dir, timeout_s=20)
        _assert_schema(r)
        assert r["input_kind"] == "directory"
        assert r["source_format"] == "project_run_dir"
        assert r["solver"] == "fluent"
        assert r["status"] == "partial" and r["error"] is None
        run = r["run"]
        assert run["name"] == "synthetic_run" and run["status"] == "done" and run["success"] is True
        assert run["exit_code"] == 0 and run["elapsed_s"] == 1.5
        assert r["iteration"]["current"] == 42 and r["iteration"]["max"] == 100
        assert r["iteration"]["source"] == "run.json:iteration"
        assert r["convergence"]["converged"] is False
        assert r["convergence"]["stop_reason"] == "max_iterations"
        assert r["convergence"]["latest_residuals"]["continuity"] == 1e-4
        assert r["forces"]["values"] == {"CL": 0.5, "CD": 0.02}
        assert r["forces"]["forces_complete"] is True
        assert r["forces"]["reference"]["U_m_s"] == 10.0
        assert r["mesh"]["cells"] == 1234 and r["mesh"]["interior_faces"] == 2000
        assert r["mesh"]["vertices"] == 600 and r["mesh"]["nodes"] == 600
        assert {b["name"]: b["type"] for b in r["boundaries"]} == {
            "inlet": "InletBoundary", "outlet": "PressureBoundary", "wall": "WallBoundary"}
        models = r["physics"]["models"] or []
        for label in ("steady", "segregated-flow", "constant-density", "turbulent", "rans", "sst-k-omega"):
            assert label in models, (label, models)
        assert r["physics"]["time"] == "steady" and r["physics"]["turbulence"] == "sst-k-omega"
        assert r["materials"][0]["name"] == "Air"
        assert r["materials"][0]["properties"]["density_kg_m3"] == 1.2
        assert r["reference_values"]["velocity_m_s"] == 10.0
        assert r["solver_settings"]["raw"]["recorded"]["scheme"] == "coupled"
        assert r["hash_unchanged"] is True and r["source_sha256_before"] == r["source_sha256_after"]
        assert r["hash_scope"] == "directory_read_set"
        names = {f["relative_name"] for f in r["hashed_files"]}
        assert {"run.json", "result.json", "run_summary.json", "config_snapshot.json"} <= names
        assert any("embedded_case" in m["field"] for m in r["missing_fields"])
        assert any("synthetic fixture" in lim for lim in r["limitations"])
        # composite hash is deterministic and matches a direct hash_path call
        h1 = ci.hash_path(run_dir)
        h2 = ci.hash_path(run_dir)
        assert h1["sha256"] == h2["sha256"] == r["source_sha256_after"]


def test_project_dir_resolves_to_latest_run():
    with tempfile.TemporaryDirectory(prefix="ci_proj_") as td:
        project = Path(td) / "my_project"
        runs = project / "runs"
        r1, r2 = runs / "20260101-000000_old", runs / "20260102-000000_new"
        _write_synthetic_run(r1, iteration=11)
        _write_synthetic_run(r2, iteration=77)
        os.utime(r1, (1_700_000_000, 1_700_000_000))
        os.utime(r2, (1_800_000_000, 1_800_000_000))
        r = ci.inspect_case(project, timeout_s=20)
        _assert_schema(r)
        assert r["requested_path"] == str(project)
        assert Path(r["source_path"]) == r2
        assert r["input_kind"] == "directory"
        assert r["iteration"]["current"] == 77
        res = r["provenance"]["resolution"]
        assert res["resolved_from"] == str(project) and res["selected"] == r2.name
        assert res["resolution"] == "latest_run_in_projects_runs"


# ---------------------------------------------------------------------------
# Real read-only readback cases (no licence needed)
# ---------------------------------------------------------------------------

def test_invalid_missing_and_unsupported_inputs():
    with tempfile.TemporaryDirectory(prefix="ci_err_") as td:
        d = Path(td)
        # 1) not found
        r = ci.inspect_case(d / "does_not_exist.cas.h5", timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "not_found"
        assert r["error"]["kind"] == "not_found" and ci.exit_code_for_result(r) == 2
        # 2) unsupported extension
        unknown = d / "notes.xyz"
        unknown.write_text("hello", encoding="utf-8")
        r = ci.inspect_case(unknown, timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "unsupported_format"
        assert r["error"]["kind"] == "unsupported_format" and ci.exit_code_for_result(r) == 2
        assert r["hash_unchanged"] is True and r["source_sha256_before"] == _sha(unknown)
        # 3) corrupt .sim
        bad_sim = d / "bad.sim"
        bad_sim.write_bytes(b"this is definitely not a STAR-CCM+ sim file" * 4)
        r = ci.inspect_case(bad_sim, timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "invalid_starccm_sim"
        assert r["error"]["kind"] == "invalid_file" and ci.exit_code_for_result(r) == 1
        assert r["hash_unchanged"] is True and r["source_sha256_before"] == _sha(bad_sim)
        # 4) corrupt .cas.h5 (not HDF5)
        bad_h5 = d / "bad.cas.h5"
        bad_h5.write_bytes(b"not hdf5 at all" * 20)
        r = ci.inspect_case(bad_h5, timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "invalid_hdf5"
        assert r["error"]["kind"] == "invalid_file"
        assert r["hash_unchanged"] is True and r["source_sha256_before"] == _sha(bad_h5)
        # 5) empty STL
        empty = d / "empty.stl"
        empty.write_bytes(b"")
        r = ci.inspect_case(empty, timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "empty_file"
        assert r["hash_unchanged"] is True
        # 6) directory that is not a run directory
        (d / "plain_dir").mkdir()
        (d / "plain_dir" / "note.txt").write_text("x", encoding="utf-8")
        r = ci.inspect_case(d / "plain_dir", timeout_s=10)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "not_a_run_directory"
        assert r["error"]["kind"] == "bad_input" and ci.exit_code_for_result(r) == 2
        # 7) malformed sim but valid header/StatePosition out of range
        short_sim = d / "short.sim"
        short_sim.write_bytes(b"{'Binary': '\x07\x08\x02\x07', 'ClassName': 'STAR', 'StatePosition': 999999L, 'Version': 3}\n")
        r = ci.inspect_case(short_sim, timeout_s=10)
        _assert_schema(r)
        assert r["error"]["code"] == "invalid_starccm_sim" and r["hash_unchanged"] is True
        # 8) bad timeout argument
        good = _write_stl(d / "ok.stl")
        r = ci.inspect_case(good, timeout_s=0)
        _assert_schema(r)
        assert r["error"]["code"] == "bad_timeout" and r["error"]["kind"] == "bad_input"
        assert ci.exit_code_for_result(r) == 2


def test_timeout_kills_worker_and_keeps_hash_evidence():
    with tempfile.TemporaryDirectory(prefix="ci_timeout_") as td:
        stl = _write_stl(Path(td) / "slow.stl")
        before = _sha(stl)
        t0 = time.perf_counter()
        r = ci.inspect_case(
            stl, timeout_s=1.0,
            env={"CFDAUTOPIPE_CASE_INSPECT_TEST_HOOK": "sleep:30"})
        elapsed = time.perf_counter() - t0
        _assert_schema(r)
        assert r["status"] == "error"
        assert r["error"]["code"] == "timeout" and r["error"]["kind"] == "timeout"
        assert r["error"]["stage"] == "worker"
        assert ci.exit_code_for_result(r) == 1
        assert elapsed < 6.0, f"timeout did not return promptly: {elapsed:.1f}s"
        w = r["provenance"]["worker"]
        assert w["timed_out"] is True and w["killed_process_tree"] is True
        assert r["provenance"]["timeout_s"] == 1.0
        assert r["read_only"] is True and r["hash_unchanged"] is True
        assert r["source_sha256_before"] == r["source_sha256_after"] == before
        assert _sha(stl) == before
        assert r["populated_sections"] == []


def test_permission_error_is_structured():
    with tempfile.TemporaryDirectory(prefix="ci_perm_") as td:
        stl = _write_stl(Path(td) / "perm.stl")
        before = _sha(stl)
        r = ci.inspect_case(
            stl, timeout_s=10,
            env={"CFDAUTOPIPE_CASE_INSPECT_TEST_HOOK": "permission_denied"})
        _assert_schema(r)
        assert r["status"] == "error"
        assert r["error"]["code"] == "permission_denied"
        assert r["error"]["kind"] == "permission_denied"
        assert "PermissionError" in r["error"]["message"]
        assert ci.exit_code_for_result(r) == 3
        assert r["hash_unchanged"] is True
        assert r["source_sha256_before"] == r["source_sha256_after"] == before
        assert _sha(stl) == before
    # direct exception mapping (OS PermissionError / WinError 5)
    e = ci._exc_to_error(PermissionError(13, "Access is denied"), "unit")
    assert e.kind == "permission_denied" and e.code == "permission_denied"
    assert ci.exit_code_for_result({"status": "error", "error": {
        "code": "x", "kind": "permission_denied", "message": "x"}}) == 3


def test_hash_mismatch_detection_helpers():
    with tempfile.TemporaryDirectory(prefix="ci_hash_") as td:
        p = _write_stl(Path(td) / "h.stl")
        h1 = ci.hash_path(p)
        assert h1["scope"] == "single_file" and h1["sha256"] == _sha(p)
        res = ci._empty_result(str(p))
        ci._apply_hash_before(res, h1)
        ci._apply_hash_before(res, {"sha256": "a" * 64, "bytes": 1, "scope": "single_file"})
        ci._apply_hash_after(res, {"sha256": "b" * 64, "bytes": 1, "scope": "single_file",
                                   "files": []},
                             {"sha256": "a" * 64, "bytes": 1, "scope": "single_file",
                              "files": []})
        assert res["hash_unchanged"] is False
        # directory composite hash changes when a read-set file changes
        d = Path(td) / "run"
        _write_synthetic_run(d)
        comp1 = ci.hash_path(d)["sha256"]
        (d / "result.json").write_text((d / "result.json").read_text(encoding="utf-8") + " ", encoding="utf-8")
        comp2 = ci.hash_path(d)["sha256"]
        assert comp1 != comp2
        # read-set ignores unrelated files
        (d / "unrelated.png").write_bytes(b"png")
        comp3 = ci.hash_path(d)["sha256"]
        assert comp3 == comp2


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------

def _run(args: list[str], timeout: float = 40.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args], cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def test_cli_inspect_case_json_and_out_guard():
    parser = cli.build_parser()
    parsed = parser.parse_args(["inspect-case", "some.cas.h5", "--json", "--no-app"])
    assert parsed.func is cli.cmd_inspect_case
    assert parsed.path == "some.cas.h5" and parsed.json is True and parsed.app is False
    assert parsed.timeout_s == 60.0 and parsed.app_engine == "auto"
    with tempfile.TemporaryDirectory(prefix="ci_cli_") as td:
        d = Path(td)
        stl = _write_stl(d / "cli_demo.stl")
        before = _sha(stl)
        proc = _run(["-m", "cfdautopipe", "inspect-case", str(stl), "--json", "--timeout-s", "20"])
        assert proc.returncode == 0, (proc.returncode, proc.stdout[-500:], proc.stderr[-500:])
        r = json.loads(proc.stdout)
        _assert_schema(r)
        assert r["source_format"] == "geometry_stl" and r["hash_unchanged"] is True
        assert proc.stdout.lstrip().startswith("{") and not proc.stderr.strip()

        missing = d / "not_there.sim"
        proc = _run(["-m", "cfdautopipe", "inspect-case", str(missing), "--json"])
        assert proc.returncode == 2, (proc.returncode, proc.stdout[-300:], proc.stderr[-300:])
        r = json.loads(proc.stdout)
        _assert_schema(r)
        assert r["status"] == "error" and r["error"]["code"] == "not_found"

        # --out must refuse to overwrite a source file, but may write a separate report
        proc = _run(["-m", "cfdautopipe", "inspect-case", str(stl), "--json", "--out", str(stl)])
        assert proc.returncode == 2, proc.stdout[-400:]
        assert "拒绝写入" in proc.stdout
        assert _sha(stl) == before
        out_file = d / "report.json"
        proc = _run(["-m", "cfdautopipe", "inspect-case", str(stl), "--json", "--timeout-s", "20",
                     "--out", str(out_file)])
        assert proc.returncode == 0, proc.stdout[-400:]
        r = json.loads(proc.stdout)
        r2 = json.loads(out_file.read_text(encoding="utf-8"))
        assert r2["schema"] == SCHEMA and r2["source_sha256_after"] == r["source_sha256_after"]
        assert r2["source_format"] == "geometry_stl"
        assert _sha(stl) == before

        # module entry point (python -m cfdautopipe.case_inspect) also works
        proc = _run(["-m", "cfdautopipe.case_inspect", str(stl), "--json", "--timeout-s", "20"])
        assert proc.returncode == 0, proc.stderr[-300:]
        _assert_schema(json.loads(proc.stdout))


# ---------------------------------------------------------------------------
# Opt-in live readback (licence + time); never part of the default run
# ---------------------------------------------------------------------------

def main() -> int:
    tests = [(name, obj) for name, obj in sorted(globals().items())
             if name.startswith("test_") and callable(obj)]
    failed = []
    t_all = time.perf_counter()
    for name, fn in tests:
        t0 = time.perf_counter()
        try:
            fn()
            print(f"[PASS] {name} ({time.perf_counter() - t0:.2f}s)")
        except Exception as exc:  # noqa: BLE001
            failed.append((name, exc))
            import traceback
            print(f"[FAIL] {name} ({time.perf_counter() - t0:.2f}s)")
            traceback.print_exc()
    total = time.perf_counter() - t_all
    if failed:
        print(f"\n{len(failed)}/{len(tests)} case_inspect tests failed: "
              + ", ".join(n for n, _ in failed))
        return 1
    print(f"\nall {len(tests)} case_inspect test groups passed in {total:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
