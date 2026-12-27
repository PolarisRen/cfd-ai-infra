"""Offline tests for the config-driven STAR-CCM+ 2306 generic driver.

No real STAR-CCM+ process is launched here.  The approved-run tests replace
the internal ``_run_bounded`` with an in-process fake that reads the generated
``job_config.json`` and writes synthetic macro setup/summary/history/events and
readback JSON, exercising the same parse/compare/lifecycle code paths as a real
run.  Real short-run evidence is recorded separately in the run report.

Run directly (pytest is not required):

    .venv\\Scripts\\python.exe tests\\test_starccm_generic_driver.py
"""
from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import run_approval as RA
from cfdautopipe import job_progress as JP
from cfdautopipe import starccm_field_slices as SFS
from cfdautopipe import starccm_generic as SG
from cfdautopipe import starccm_sphere as SS
from cfdautopipe.config import load_sim
from cfdautopipe.service import solve as SERVICE_SOLVE
from cfdautopipe.starccm_generic import GenericConfigError

SPHERE = ROOT / "examples" / "starccm_generic_sphere.yaml"
CYLINDER = ROOT / "examples" / "starccm_generic_cylinder.yaml"
LEGACY_SPHERE = ROOT / "examples" / "starccm_sphere_3d.yaml"
MACRO = SG.ASSETS_DIR / "macros" / SG.MACRO_NAME
READBACK_MACRO = SG.ASSETS_DIR / "macros" / SG.READBACK_MACRO_NAME


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _fake_install():
    """Temporary launcher + licence env so offline tests need no real STAR install."""
    with tempfile.TemporaryDirectory() as htd:
        home = Path(htd) / "fake_starccm"
        (home / "star" / "bin").mkdir(parents=True)
        (home / "star" / "bin" / "starccm+.bat").write_text("@echo off\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"CDLMD_LICENSE_FILE": "fake"}, clear=False), \
                mock.patch.object(SG, "resolve_starccm_home", return_value=home):
            yield home


def _cfg(path: Path = SPHERE, *, realtime: bool = False):
    cfg = load_sim(path)
    cfg.solve.convergence = dict(cfg.solve.convergence or {})
    cfg.solve.convergence["realtime"] = bool(realtime)
    return cfg


def _block(cfg):
    return cfg.geometry.parametric["starccm_generic"]


def _expect_code(cfg, code: str):
    try:
        SG.generic_params(cfg)
    except GenericConfigError as exc:
        assert exc.code == code, f"expected code {code!r}, got {exc.code!r}: {exc}"
        return
    raise AssertionError(f"generic_params accepted invalid config (expected {code})")


def _approval(cfg, *, timeout_s: float = 120.0):
    return RA.create_approval(cfg, approved_by="unit-test", source="user_conversation",
                              approval_ref="starccm-generic-test", timeout_s=timeout_s)


def _fake_terminal_backfill(**kwargs):
    """In-process stand-in for the STAR field-slice export (never launches STAR).

    The auto terminal hook runs after every successful fake-macro run; injecting
    this fake keeps these lifecycle tests offline and deterministic.
    """
    return {
        "ok": True, "status": "backfilled", "appended": True, "event_seq": None,
        "summary": {
            "available": True, "status": "sampled", "driver": "starccm",
            "source": SFS.BACKFILL_SOURCE, "source_stage": SFS.BACKFILL_STAGE,
            "supported": True, "realtime": False, "live_step": False,
            "dimension": "3d", "variables": list(SFS.BACKFILL_VARIABLES), "slices": [],
        },
        "artifact": None,
    }


def _approved_run(cfg, tmp: Path, fake, *, backfill=None):
    approval = _approval(cfg)
    tmp.mkdir(parents=True, exist_ok=True)
    registry = tmp / "results_db.json"
    registry.write_text("[]", encoding="utf-8")
    with _fake_install(), mock.patch.object(SG, "_run_bounded", fake), \
            mock.patch.object(SFS, "backfill_job_from_starccm_sim",
                              backfill if backfill is not None else _fake_terminal_backfill):
        return SG.run_case(
            cfg, approval=approval, project_root=str(tmp / "projects"),
            registry_path=str(registry), data_root=str(tmp / "data"),
            job_store_dir=str(tmp / "job_progress"),
            ui_api="http://127.0.0.1:1", owner_label="test.generic")


def _boundary_info(job):
    out = []
    for spec in job["boundaries"]:
        for name in spec["names"]:
            out.append({"name": name, "type": SG.BOUNDARY_CLASS[spec["type"]], "region": "Region 1"})
    return out


def _mesh_info(job):
    mesh = job.get("mesh") or {}
    ops = list(mesh.get("operations") or [])
    prism = mesh.get("prism") or {}
    return {
        "cells": 5000, "interior_faces": 14500, "vertices": 6100, "fv_region_cells": 5000,
        "base_size_m": mesh.get("base_size_m"),
        "prism_layers": prism.get("layers"),
        "prism_total_thickness": (f"{prism.get('total_thickness_m')} m" if prism else None),
        "prism_stretching": prism.get("stretching"),
        "has_prism": "prism" in ops, "has_trimmer": "trimmer" in ops,
    }


def _fake_offset(job):
    return 7 if job["mode"] == "continue" else 0


def _fake_total_iteration(job):
    return _fake_offset(job) + int(job["solve"]["max_iterations"])


def _write_fake_outputs(cwd: Path, job: dict, *, tamper_readback: bool = False,
                        fail_code: str | None = None) -> None:
    mode = job["mode"]
    if fail_code:
        (cwd / "macro_error.json").write_text(json.dumps({
            "schema": "starccm.generic.error.v1", "code": fail_code, "stage": "mesh",
            "message": f"fake macro failure {fail_code}", "exception": "FakeError"}),
            encoding="utf-8")
        return

    ph = job["physics"]
    boundaries = _boundary_info(job)
    if mode in ("new", "continue"):
        sim_name = job["output"]["sim_file"]
        (cwd / sim_name).write_bytes(b"fake sim bytes written by the fake generic macro")
        setup = {
            "schema": "starccm.generic.setup.v1", "mode": mode, "case_name": job["case_name"],
            "solver_version": "fake-2306", "solver_product": "fake-platform",
            "region": "Region 1", "boundaries": [{"name": b["name"], "type": b["type"]}
                                                   for b in boundaries],
            "boundary_types": {b["name"]: b["type"] for b in boundaries},
            "physics": ph, "physics_flags": {
                "3d": True, "steady": True, "gas": True, "segregated_flow": True,
                "constant_density": True,
                "laminar": ph["turbulence"] == "laminar",
                "turbulent": ph["turbulence"] != "laminar",
                "rans": ph["turbulence"] != "laminar",
                "sst_kw": ph["turbulence"] != "laminar",
                "kw_all_yplus_wall_treatment": ph["turbulence"] != "laminar",
            },
            "material_name": "Air", "reports": [],
        }
        if mode == "new":
            setup["mesh"] = _mesh_info(job)
            setup["geometry_stl"] = Path(job["geometry"]["stl"]).name
            setup["part_name"] = job["geometry"]["part_name"]
        (cwd / "macro_setup.json").write_text(json.dumps(setup), encoding="utf-8")

        offset = _fake_offset(job)
        max_iter = int(job["solve"]["max_iterations"])
        chunk = int(job["solve"]["chunk_iterations"])
        steps, s, i = [], 0, 0
        while s < max_iter:
            s = min(max_iter, s + chunk)
            i += 1
            steps.append((s, i))
        forces = {"Fx": 0.12, "Fy": 0.001, "Fz": 0.0, "CD": 1.25, "CL": 0.02, "Cz": 0.0,
                  "forces_complete": True}
        reports_now = {}
        for spec in job["reports"].get("force") or []:
            reports_now[spec["name"]] = {"type": "ForceReport", "Fx": 0.12, "Fy": 0.001, "Fz": 0.0}
        for spec in job["reports"].get("coefficient") or []:
            reports_now[spec["name"]] = {"type": "ForceCoefficientReport", "CD": 1.25, "CL": 0.02,
                                         "Cz": 0.0}
        residuals = {"Continuity": 0.02, "X-momentum": 0.01}
        rows = []
        for step, idx in steps:
            rows.append({
                "iteration": offset + step, "step": step, "chunk": idx, "wall_ms": 5,
                "forces": dict(forces), "reports": reports_now, "residuals": residuals,
                "residual_max": 0.02,
            })
        history_doc = {
            "schema": "starccm.generic.force_history.v1", "max_iterations": max_iter,
            "chunk_iterations": chunk, "iteration_offset": offset,
            "current_iteration": offset + max_iter, "current_step": max_iter,
            "stop_reason": "max_iterations", "converged": False, "history": rows,
        }
        (cwd / "force_history.json").write_text(json.dumps(history_doc), encoding="utf-8")
        summary = {
            "schema": "starccm.generic.summary.v1", "mode": mode, "case_name": job["case_name"],
            "stop_reason": "max_iterations", "converged": False, "iterations": max_iter,
            "iteration_offset": offset, "total_iterations": offset + max_iter,
            "max_iterations": max_iter, "chunk_iterations": chunk, "chunks": len(steps),
            "residual_target": job["solve"]["residual_target"],
            "force_rel_tol": job["solve"]["force_rel_tol"],
            "force_window_chunks": job["solve"]["force_window_chunks"],
            "total_wall_ms": 123, "final_residual_max": 0.02, "final_residuals": residuals,
            "final_forces": forces, "reports_final": reports_now,
            "sim_file": sim_name, "sim_bytes": (cwd / sim_name).stat().st_size,
            "residuals_csv_exists": False, "warnings": [],
        }
        (cwd / "macro_summary.json").write_text(json.dumps(summary), encoding="utf-8")
        events = [
            {"seq": 1, "event": "begin", "mode": mode},
            {"seq": 2, "event": "setup_ready", "region": "Region 1"},
            {"seq": 3, "event": "chunk", "step": steps[-1][0], "forces": forces},
            {"seq": 4, "event": "summary", "stop_reason": "max_iterations"},
        ]
        (cwd / "events.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        (cwd / "macro_setup.json").write_text(json.dumps(setup), encoding="utf-8")

    # --- fresh-server readback summary (same content for all modes) ---------
    if mode == "readback":
        total_iteration = 42
    else:
        total_iteration = _fake_total_iteration(job)
    inlets, outlets = {}, {}
    for spec in job["boundaries"]:
        if spec["type"] == "velocity-inlet":
            for name in spec["names"]:
                inlets[name] = {"velocity_m_s": spec["velocity_m_s"],
                                "direction": list(spec["direction"])}
        elif spec["type"] == "pressure-outlet":
            for name in spec["names"]:
                outlets[name] = {"pressure_pa": spec.get("pressure_pa", 0.0)}
    reports_now = {}
    for spec in job["reports"].get("force") or []:
        reports_now[spec["name"]] = {"type": "ForceReport", "Fx": 0.12, "Fy": 0.001, "Fz": 0.0}
    for spec in job["reports"].get("coefficient") or []:
        reports_now[spec["name"]] = {"type": "ForceCoefficientReport", "CD": 1.25, "CL": 0.02,
                                     "Cz": 0.0}
    density = ph["density_kg_m3"] * (1.01 if tamper_readback else 1.0)
    rb = {
        "schema": "starccm.generic.readback.v1", "mode": mode, "sim_file": "fake.sim",
        "sim_bytes": 10, "reopened_in_new_server": True, "sim_name": "fake",
        "star_version": "fake-2306", "region": {"name": "Region 1", "count": 1},
        "regions": ["Region 1"], "boundaries": boundaries,
        "physics": {"3d": True, "steady": True, "gas": True, "segregated_flow": True,
                    "constant_density": True,
                    "laminar": ph["turbulence"] == "laminar",
                    "turbulent": ph["turbulence"] != "laminar",
                    "rans": ph["turbulence"] != "laminar",
                    "sst_kw": ph["turbulence"] != "laminar",
                    "kw_all_yplus_wall_treatment": ph["turbulence"] != "laminar"},
        "material": {"name": "Air", "density_kg_m3": density,
                     "viscosity_pa_s": ph["viscosity_pa_s"]},
        "mesh": _mesh_info(job), "iteration": total_iteration,
        "inlets": inlets, "outlets": outlets, "reports": reports_now,
        "warnings": [], "readback_ok": True,
    }
    (cwd / "readback_summary.json").write_text(json.dumps(rb), encoding="utf-8")


def make_fake_runner(*, calls=None, fail_code=None, timeout=False,
                     tamper_readback=False):
    """Build a fake ``_run_bounded`` for the approved-run integration tests."""
    record = calls if calls is not None else []

    def fake(cmd, cwd, env, timeout_s, out_prefix, *, line_cb=None, tick_cb=None):
        record.append({"cmd": [str(x) for x in cmd], "cwd": str(cwd), "out_prefix": out_prefix,
                       "timeout_s": float(timeout_s)})
        cwd = Path(cwd)
        job = json.loads((cwd / "job_config.json").read_text(encoding="utf-8"))
        if timeout:
            return {"exit_code": 1, "timed_out": True, "elapsed_s": timeout_s,
                    "job_assigned": True, "job_info_set": True, "stdout_file": "x",
                    "stderr_file": "y", "stdout_bytes": 0, "stderr_bytes": 0,
                    "stdout_sha256": None, "stderr_sha256": None}
        if out_prefix == "starccm":
            _write_fake_outputs(cwd, job, fail_code=fail_code)
            if line_cb:
                line_cb("out", "CFDAUTOPIPE_GEN_SETUP_READY=true")
                line_cb("out", "CFDAUTOPIPE_GEN_CHUNK=iteration=1")
            if tick_cb and not fail_code:
                tick_cb()
            if fail_code:
                if line_cb:
                    line_cb("out", "CFDAUTOPIPE_GEN_ERROR_CODE=" + str(fail_code))
                return {"exit_code": 1, "timed_out": False, "elapsed_s": 0.02,
                        "job_assigned": True, "job_info_set": True, "stdout_file": "x",
                        "stderr_file": "y", "stdout_bytes": 0, "stderr_bytes": 0,
                        "stdout_sha256": None, "stderr_sha256": None}
            return {"exit_code": 0, "timed_out": False, "elapsed_s": 0.02,
                    "job_assigned": True, "job_info_set": True, "stdout_file": "x",
                    "stderr_file": "y", "stdout_bytes": 0, "stderr_bytes": 0,
                    "stdout_sha256": None, "stderr_sha256": None}
        if out_prefix == "readback":
            _write_fake_outputs(cwd, job, tamper_readback=tamper_readback)
            if line_cb:
                line_cb("out", "CFDAUTOPIPE_GEN_RB_REOPENED_IN_NEW_SERVER=true")
            if tick_cb:
                tick_cb()
            return {"exit_code": 0, "timed_out": False, "elapsed_s": 0.03,
                    "job_assigned": True, "job_info_set": True, "stdout_file": "x",
                    "stderr_file": "y", "stdout_bytes": 0, "stderr_bytes": 0,
                    "stdout_sha256": None, "stderr_sha256": None}
        raise AssertionError(f"unexpected _run_bounded prefix {out_prefix!r}")
    return fake


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------

def test_examples_parse_generic_and_legacy_unchanged():
    sphere = _cfg(SPHERE)
    cylinder = _cfg(CYLINDER)
    legacy = load_sim(LEGACY_SPHERE)
    assert SG.is_generic_case(sphere) and SG.is_generic_case(cylinder)
    assert not SG.is_generic_case(legacy)

    # same generic driver/macro, different YAML -> different region names/physics
    sp = SG.generic_params(sphere)
    cp = SG.generic_params(cylinder)
    assert sp["mode"] == cp["mode"] == "new"
    s_names = {n for s in sp["boundaries"] for n in s["names"]}
    c_names = {n for s in cp["boundaries"] for n in s["names"]}
    assert {"sphere_wall", "walls_ymin", "walls_ymax"} <= s_names
    assert {"cylinder", "symmetry_top", "symmetry_zminus"} <= c_names
    assert not (s_names & {"cylinder", "symmetry_top"})
    assert sp["physics"]["turbulence"] == "k-omega-sst"
    assert cp["physics"]["turbulence"] == "laminar"
    assert sp["physics"]["initial_velocity_m_s"] == [0.5, 0.0, 0.0]
    assert cp["physics"]["initial_velocity_m_s"] == [1.0, 0.0, 0.0]
    assert sp["reports"]["force"][0]["name"] == "SphereForce"
    assert cp["reports"]["force"][0]["name"] == "CylinderForce"

    # the legacy built-in sphere template is not claimed by the generic driver
    assert SS.plan(legacy)["template"] == "sphere_external"
    try:
        SG.generic_params(legacy)
    except GenericConfigError as exc:
        assert exc.code == "generic_block_missing"
    else:
        raise AssertionError("legacy sphere config must not parse as a generic config")


def test_generic_macro_is_config_driven_not_case_hardcoded():
    java = MACRO.read_text(encoding="utf-8")
    rb_java = READBACK_MACRO.read_text(encoding="utf-8")
    for forbidden in ("sphere_wall", "fluid_domain_v2", "cylinder_domain", "walls_ymin",
                      "symmetry_top", "SphereForce", "CylinderForce", "SphereDragCoefficient",
                      "inlet.velocity", 'getBoundary("inlet")'):
        assert forbidden not in java, f"generic macro hardcodes {forbidden!r}"
        assert forbidden not in rb_java, f"generic readback macro hardcodes {forbidden!r}"
    for required in ("job_config.json", "events.jsonl", "macro_summary.json", "macro_setup.json",
                     "readback_summary.json", "getBoundary(", "ForceCoefficientReport",
                     "AutoMeshOperation", "configureBoundaries", "prepareReports"):
        assert required in java or required in rb_java, f"missing {required!r}"
    assert "StarCCMGenericMacro extends StarMacro" in java
    assert "StarCCMGenericReadbackMacro extends StarMacro" in rb_java
    assert (SG.ASSETS_DIR / "inputs" / "cylinder_domain.stl").is_file()
    # Java reads boundary names from config; the Python side carries them in job_config
    cfg = _cfg(CYLINDER)
    params = SG.generic_params(cfg)
    job = SG.build_job_config(params, stl_run_path=str(SG.ASSETS_DIR / "inputs" / "cylinder_domain.stl"))
    names = [n for s in job["boundaries"] for n in s["names"]]
    assert names == ["inlet", "outlet", "cylinder", "symmetry_top", "symmetry_bottom",
                     "symmetry_zplus", "symmetry_zminus"]
    assert job["physics"]["turbulence"] == "laminar"


def test_fail_closed_config_validation():
    # schema / unknown keys / input selection
    cfg = _cfg(SPHERE); _block(cfg)["schema"] = "starccm.generic.case.v0"; _expect_code(cfg, "schema_unsupported")
    cfg = _cfg(SPHERE); _block(cfg)["mystery"] = 1; _expect_code(cfg, "unknown_config_key")
    cfg = _cfg(SPHERE); _block(cfg)["input"]["stl"] = str(SG.ASSETS_DIR / "inputs" / "cylinder_domain.stl")
    _expect_code(cfg, "input_invalid")
    cfg = _cfg(SPHERE); _block(cfg)["input"]["builtin_shape"] = "nosuchshape"; _expect_code(cfg, "unsupported_builtin_shape")
    cfg = _cfg(SPHERE); _block(cfg)["input"] = {"stl": str(SG.ASSETS_DIR / "inputs" / "cylinder_domain.stl"),
                                               "continue": True}
    _expect_code(cfg, "input_mode_ambiguous")

    # mesh support matrix
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["operations"] = ["resurfacer", "wtm"]
    _expect_code(cfg, "unsupported_mesh_operation")
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["operations"] = ["resurfacer", "poly"]
    _expect_code(cfg, "unsupported_mesh_operation")
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["boi"] = [{"name": "wake", "size_m": 0.02}]
    _expect_code(cfg, "unsupported_mesh_feature")
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["sizing"] = [{"boundary": "sphere_wall", "size_m": 0.01}]
    _expect_code(cfg, "unsupported_mesh_feature")
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["base_size_m"] = -1; _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); _block(cfg)["mesh"]["prism"]["layers"] = 0; _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); del _block(cfg)["mesh"]["prism"]; _expect_code(cfg, "invalid_config")

    # physics support matrix (only verified 2306 models are accepted)
    cfg = _cfg(SPHERE); cfg.fluid.viscosity_model = "k-epsilon-standard"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.viscosity_model = "spalart-allmaras"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.model = "density-based"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.time = "transient"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.energy = True; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.dimension = "2d"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.multiphase = "vof"; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.custom = {"density_model": "ideal-gas"}; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.physics.compressible = True; _expect_code(cfg, "unsupported_physics")
    cfg = _cfg(SPHERE); cfg.fluid.density = None; _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); cfg.fluid.viscosity = 0; _expect_code(cfg, "invalid_config")

    # boundaries
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["type"] = "mass-flow-inlet"
    _expect_code(cfg, "unsupported_boundary_type")
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["sphere_wall"]["no_slip"] = False
    _expect_code(cfg, "unsupported_boundary_feature")
    cfg = _cfg(SPHERE); del cfg.boundary.boundaries["outlet"]; _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["turbulence_intensity"] = 0.01
    cfg.fluid.viscosity_model = "laminar"; _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); del cfg.boundary.boundaries["inlet"]["direction"]
    assert SG.generic_params(cfg)["boundaries"][0]["direction"] == [1.0, 0.0, 0.0]
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["direction"] = [0, 0, 0]
    _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["direction"] = [0.0, 1.0, 0.0]
    _expect_code(cfg, "unsupported_inlet_direction")
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["direction"] = [2.0, 0.0, 0.0]
    assert SG.generic_params(cfg)["boundaries"][0]["direction"] == [1.0, 0.0, 0.0]
    cfg = _cfg(SPHERE); cfg.boundary.boundaries["inlet"]["bogus"] = 1; _expect_code(cfg, "unknown_config_key")

    # reports
    cfg = _cfg(SPHERE); _block(cfg)["reports"]["force"][0]["name"] = "SphereDragCoefficient"
    _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); _block(cfg)["reports"]["coefficient"][0]["reference_area_m2"] = 0
    _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); _block(cfg)["reports"]["force"][0]["boundary"] = "no_such_wall"
    _expect_code(cfg, "invalid_config")
    cfg = _cfg(SPHERE); _block(cfg)["reports"] = {"force": [], "coefficient": []}
    _expect_code(cfg, "reports_missing")
    cfg = _cfg(SPHERE); _block(cfg)["reports"] = None; cfg.results.forces = []
    _expect_code(cfg, "reports_missing")
    cfg = _cfg(SPHERE); _block(cfg)["reports"] = None
    cfg.results.reference["drag_axis"] = "z"; _expect_code(cfg, "unsupported_reference_axes")


def test_unsupported_physics_never_reaches_preflight_ok():
    cfg = _cfg(SPHERE)
    cfg.fluid.custom = {"density_model": "ideal-gas"}
    with mock.patch.dict(os.environ, {}, clear=True), \
            mock.patch.object(SG, "resolve_starccm_home", return_value=None):
        pf = SG.preflight(cfg)
    assert pf["ok"] is False and pf["error_code"] == "unsupported_physics"
    assert any("ideal-gas" in e or "unsupported_physics" in e for e in pf["errors"])
    assert pf["executes_solver"] is False


def test_plan_and_preflight_are_read_only_and_fail_closed():
    cfg = _cfg(SPHERE)
    with _fake_install(), mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")):
        plan_doc = SG.plan(cfg)
        pf_ok = SG.preflight(cfg)
    assert plan_doc["schema"] == "starccm.generic.plan.v1"
    assert plan_doc["template"] == "generic" and plan_doc["mode"] == "new"
    assert plan_doc["executes_solver"] is False and plan_doc["approval_required"] is True
    assert plan_doc["parameters"]["parallel"] == 1 and plan_doc["parameters"]["cores"] == 1
    assert plan_doc["mesh"]["base_size_m"] == 0.05
    assert "velocity-inlet" in plan_doc["boundaries"]["inlet"]
    assert pf_ok["ok"] is True and pf_ok["executes_solver"] is False
    assert pf_ok["checks"]["resources"]["np"] == 1
    assert pf_ok["checks"]["resources"]["max_cores"] == 1
    assert pf_ok["checks"]["resources"]["job_object_timeout_guard"] is True

    # missing executable + license -> fail closed with clear reasons
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(SG, "resolve_starccm_home", return_value=None):
            pf = SG.preflight(cfg)
        assert pf["ok"] is False
        assert any("STAR-CCM+ 2306" in e for e in pf["errors"])
        assert any("许可" in e for e in pf["errors"])

        # fake installation with launcher + licence env -> preflight passes without launching
        home = td / "fake_starccm"
        (home / "star" / "bin").mkdir(parents=True)
        (home / "star" / "bin" / "starccm+.bat").write_text("@echo off\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"CDLMD_LICENSE_FILE": "fake"}, clear=True), \
                mock.patch.object(SG, "resolve_starccm_home", return_value=home), \
                mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")):
            pf2 = SG.preflight(cfg)
        assert pf2["ok"] is True
        assert pf2["checks"]["executable"]["found"] is True
        assert pf2["executes_solver"] is False
        assert not (td / "projects").exists()


def test_unapproved_does_not_launch_or_register():
    cfg = _cfg(SPHERE)
    with _fake_install(), tempfile.TemporaryDirectory() as td:
        td = Path(td)
        with mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")), \
                mock.patch.object(SG, "run_lifecycle", side_effect=AssertionError("must not register")):
            res = SG.run_case(cfg, approval=None, project_root=str(td / "projects"),
                              registry_path=str(td / "results_db.json"),
                              data_root=str(td / "data"))
        assert res["ok"] is False and res["status"] == "approval_required"
        assert res["heavy_started"] is False and res["run_registered"] is False
        assert res["requires_user_confirmation"] is True
        assert res["plan"]["template"] == "generic"
        assert not (td / "projects").exists()
        assert not (td / "results_db.json").exists()
        assert not (td / "data").exists()


def test_mcp_style_unapproved_service_dispatch_starts_nothing():
    """The existing service/MCP approval gate still blocks the generic route."""
    import asyncio

    cfg = _cfg(SPHERE)
    with _fake_install(), tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg.output_dir = str(td / "out")
        with mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")), \
                mock.patch.object(SG, "run_lifecycle", side_effect=AssertionError("must not register")):
            res = SERVICE_SOLVE.execute(cfg, auto_mesh=False, approval=None)
        assert res["ok"] is False and res["status"] == "approval_required"
        assert res["heavy_started"] is False
        assert res["approval"]["required"] is True and res["approval"]["recorded"] is False
        assert not (td / "projects").exists() and not (td / "out").exists()

        # MCP run_case is a thin wrapper over service.execute; unapproved -> approval_required
        from cfdautopipe import mcp_server as MCP

        with mock.patch.object(SG, "run_case", return_value={
                "ok": False, "status": "approval_required", "heavy_started": False,
                "template": "generic", "plan": {"template": "generic"}}) as spy:
            out = json.loads(MCP.run_case(yaml_path=str(SPHERE), reference_length=0.2,
                                          approve=False))
        assert out["status"] == "approval_required" and out["heavy_started"] is False
        assert spy.call_count == 1


def test_service_dispatches_generic_and_keeps_legacy_sphere_route():
    generic = _cfg(SPHERE)
    legacy = load_sim(LEGACY_SPHERE)
    marker = {"ok": True, "success": True, "test_marker": True}
    with tempfile.TemporaryDirectory() as td:
        generic.output_dir = str(Path(td) / "generic_out")
        legacy.output_dir = str(Path(td) / "legacy_out")
        generic_approval = _approval(generic)
        legacy_approval = _approval(legacy)
        with mock.patch.object(SG, "run_case", return_value=dict(marker)) as g_spy, \
                mock.patch.object(SS, "run_case", return_value=dict(marker)) as s_spy:
            r1 = SERVICE_SOLVE.execute(generic, approval=generic_approval)
            assert g_spy.call_count == 1 and s_spy.call_count == 0
            r2 = SERVICE_SOLVE.execute(legacy, approval=legacy_approval)
    assert r1["ok"] is True and r2["ok"] is True
    assert g_spy.call_count == 1 and s_spy.call_count == 1
    assert g_spy.call_args.kwargs["approval"]["approval_id"] == generic_approval["approval_id"]
    assert s_spy.call_args.kwargs["approval"]["approval_id"] == legacy_approval["approval_id"]


def test_approval_scope_and_timeout_binding():
    cfg = _cfg(SPHERE)
    approval = _approval(cfg, timeout_s=120.0)
    cfg.solve.max_iterations = int(cfg.solve.max_iterations) + 1
    with _fake_install(), tempfile.TemporaryDirectory() as td:
        td = Path(td)
        with mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")), \
                mock.patch.object(SG, "run_lifecycle", side_effect=AssertionError("must not register")):
            res = SG.run_case(cfg, approval=approval, project_root=str(td / "projects"),
                              registry_path=str(td / "results_db.json"), data_root=str(td / "data"))
        assert res["status"] == "approval_rejected" and res["heavy_started"] is False
        assert not (td / "projects").exists()

    # timeout outside [10, 3600] -> rejected before any run registration
    cfg2 = _cfg(SPHERE)
    approval_bad = _approval(cfg2, timeout_s=5.0)
    with _fake_install(), tempfile.TemporaryDirectory() as td:
        td = Path(td)
        with mock.patch.object(SG, "_run_bounded", side_effect=AssertionError("must not launch")), \
                mock.patch.object(SG, "run_lifecycle", side_effect=AssertionError("must not register")):
            res = SG.run_case(cfg2, approval=approval_bad, project_root=str(td / "projects"),
                              registry_path=str(td / "results_db.json"), data_root=str(td / "data"))
        assert res["status"] == "approval_rejected"
        assert "timeout_s" in res["message"]
        assert not (td / "projects").exists()


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_run_bounded_timeout_kills_process_tree():
    """The shared bounded runner (Job Object on Windows) kills child + grandchild at timeout."""
    if os.name != "nt":
        print("skip process-tree test on non-Windows")
        return
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        child_code = (
            "import os, subprocess, sys, time\n"
            "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "open('pids.txt', 'w').write(f'{os.getpid()} {g.pid}\\n')\n"
            "print('child-start', flush=True)\n"
            "time.sleep(60)\n"
        )
        t0 = time.time()
        res = SS._run_bounded([sys.executable, "-c", child_code], td, dict(os.environ), 2.5,
                              "child", tick_cb=None)
        elapsed = time.time() - t0
        assert res["timed_out"] is True, res
        assert elapsed < 30, elapsed
        pids_file = td / "pids.txt"
        assert pids_file.is_file(), "child did not start"
        pids = [int(x) for x in pids_file.read_text().split()]
        deadline = time.time() + 8
        while any(_pid_alive(p) for p in pids) and time.time() < deadline:
            time.sleep(0.25)
        assert not any(_pid_alive(p) for p in pids), f"process tree survived timeout: {pids}"
        stdout = (td / "child_stdout.bin").read_bytes().decode("utf-8", "replace")
        assert "child-start" in stdout


def _assert_success_artifacts(res: dict, td: Path, *, expected_mode: str, ncalls: int,
                              n_checks: int | None = None):
    assert res.get("ok") is True and res.get("success") is True, res.get("message")
    assert res.get("status") == "completed" and res.get("mode") == expected_mode
    assert res.get("heavy_started") is True and res.get("readback_ok") is True
    assert res.get("template") == "generic" and res.get("solver") == "starccm"
    assert res.get("job_id") and res.get("run_id") and res.get("run_dir")
    rd = Path(res["run_dir"])
    assert rd.is_dir()
    required = ["job_config.json", "readback_summary.json", "readback_check.json",
                "run_summary.json", "artifact_manifest.json", "result.json",
                "inputs/" + SG.MACRO_NAME, "inputs/" + SG.READBACK_MACRO_NAME]
    if expected_mode != "readback":
        required += ["macro_summary.json", "force_history.json", "events.jsonl"]
    for name in required:
        assert (rd / name).is_file(), f"missing artifact {name}"
    check = json.loads((rd / "readback_check.json").read_text(encoding="utf-8"))
    assert check["all_ok"] is True and check["checks_total"] > 0
    assert check["checks_passed"] == check["checks_total"]
    if n_checks is not None:
        assert check["checks_total"] == n_checks
    summary = json.loads((rd / "run_summary.json").read_text(encoding="utf-8"))
    assert summary["schema"] == "starccm.generic.run_summary.v1"
    assert summary["mode"] == expected_mode and summary["readback_ok"] is True
    assert summary["validation_level"] == "engineering_path_smoke_unvalidated"
    assert summary["converged"] is False
    # job store is isolated to the temp dir (never the repository's real store)
    assert (td / "job_progress" / res["job_id"]).is_dir()
    assert not (ROOT / "data" / "job_progress" / res["job_id"]).exists()
    # registry got exactly one appended entry in the temp store
    entries = json.loads((td / "results_db.json").read_text(encoding="utf-8"))
    assert len(entries) == 1 and entries[0]["name"] == res.get("name", summary["case_name"])


def test_fake_macro_end_to_end_sphere_new():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        calls = []
        res = _approved_run(cfg, td, make_fake_runner(calls=calls))
        _assert_success_artifacts(res, td, expected_mode="new", ncalls=2)
        # main macro + fresh-server readback, always -np 1
        assert [c["out_prefix"] for c in calls] == ["starccm", "readback"]
        for c in calls:
            assert c["cmd"][-2:] == ["-np", "1"]
            assert c["cmd"][0].lower() == "cmd.exe" and "/c" in c["cmd"]
        rd = Path(res["run_dir"])
        job = json.loads((rd / "job_config.json").read_text(encoding="utf-8"))
        assert job["schema"] == "starccm.generic.job_config.v1" and job["mode"] == "new"
        assert job["geometry"]["part_name"] == "fluid_domain_v2"
        assert job["input_sim"] == "" and Path(job["geometry"]["stl"]).is_file()
        names = [n for s in job["boundaries"] for n in s["names"]]
        assert "sphere_wall" in names and "cylinder" not in names
        assert job["physics"]["turbulence"] == "k-omega-sst"
        assert job["reports"]["force"][0]["name"] == "SphereForce"
        assert job["solve"]["max_iterations"] == 200
        events = SG.read_events(rd / "events.jsonl")
        assert [e["event"] for e in events][:2] == ["begin", "setup_ready"]
        summary = json.loads((rd / "run_summary.json").read_text(encoding="utf-8"))
        assert summary["final"]["CD"] == 1.25 and summary["final"]["Fx"] == 0.12
        assert summary["iterations"] if "iterations" in summary else summary["solve"]["iterations"] == 200
        assert summary["history_rows"] >= 2 and summary["events_count"] == 4
        manifest = json.loads((rd / "artifact_manifest.json").read_text(encoding="utf-8"))
        assert manifest["files"] and any(f["path"] == "run_summary.json" for f in manifest["files"])
        # no real project/registry touched
        assert not (ROOT / "projects" / "starccm_generic_sphere_smoke" / "runs" / rd.name).exists()


def test_fake_macro_end_to_end_cylinder_new_same_macro():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(CYLINDER)
        calls = []
        res = _approved_run(cfg, td, make_fake_runner(calls=calls))
        _assert_success_artifacts(res, td, expected_mode="new", ncalls=2)
        rd = Path(res["run_dir"])
        job = json.loads((rd / "job_config.json").read_text(encoding="utf-8"))
        names = [n for s in job["boundaries"] for n in s["names"]]
        assert names == ["inlet", "outlet", "cylinder", "symmetry_top", "symmetry_bottom",
                         "symmetry_zplus", "symmetry_zminus"]
        assert "sphere_wall" not in names
        assert job["physics"]["turbulence"] == "laminar"
        assert job["physics"]["density_kg_m3"] == 1.0
        assert job["mesh"]["base_size_m"] == 0.2 and job["mesh"]["prism"]["layers"] == 3
        assert job["reports"]["force"][0]["name"] == "CylinderForce"
        summary = json.loads((rd / "run_summary.json").read_text(encoding="utf-8"))
        assert summary["physics"]["laminar"] is True and summary["physics"]["sst_kw"] is False
        assert summary["mesh"]["base_size_m"] == 0.2 and summary["mesh"]["prism_layers"] == 3


def test_fake_macro_continue_and_readback_only():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        sim = td / "existing_cylinder.sim"
        sim.write_bytes(b"existing fake sim bytes")
        # --- continue: same setup, more iterations, saved to a new sim in run dir
        cfg = _cfg(CYLINDER)
        _block(cfg)["input"] = {"sim": str(sim), "continue": True}
        _block(cfg)["output"] = {"sim_file": "continued.sim"}
        calls = []
        res = _approved_run(cfg, td / "cont", make_fake_runner(calls=calls))
        _assert_success_artifacts(res, td / "cont", expected_mode="continue", ncalls=2)
        rd = Path(res["run_dir"])
        job = json.loads((rd / "job_config.json").read_text(encoding="utf-8"))
        assert job["input_sim"] == str(sim.resolve()) and job["geometry"]["stl"] == ""
        assert (rd / "continued.sim").read_bytes() == b"fake sim bytes written by the fake generic macro"
        assert sim.read_bytes() == b"existing fake sim bytes"  # input never overwritten
        summary = json.loads((rd / "run_summary.json").read_text(encoding="utf-8"))
        assert summary["solve"]["iteration_offset"] == 7
        assert summary["solve"]["iterations"] == 200
        assert summary["solve"]["total_iterations"] == 207
        checks = json.loads((rd / "readback_check.json").read_text(encoding="utf-8"))
        names = {c["name"] for c in checks["checks"]}
        assert "iteration_readback_equals_solver" in names
        assert "mesh.base_size_m_readback_equals_job" in names

        # --- readback only: no solver launch, just the fresh-server readback
        cfg2 = _cfg(CYLINDER)
        _block(cfg2)["input"] = {"sim": str(sim), "readback_only": True}
        calls2 = []
        res2 = _approved_run(cfg2, td / "rb", make_fake_runner(calls=calls2))
        _assert_success_artifacts(res2, td / "rb", expected_mode="readback", ncalls=1)
        assert [c["out_prefix"] for c in calls2] == ["readback"]
        assert res2["field_slices_auto"]["status"] == "skipped"
        assert res2["field_slices_auto"]["reason"] == "readback_mode_no_new_sim"
        rd2 = Path(res2["run_dir"])
        s2 = json.loads((rd2 / "run_summary.json").read_text(encoding="utf-8"))
        assert s2["solve"]["stop_reason"] == "readback_only"
        assert s2["solve"]["total_iterations"] == 42
        assert s2["converged"] is False and s2["final"]["CD"] == 1.25
        assert not (rd2 / "force_history.json").exists()
        assert sim.read_bytes() == b"existing fake sim bytes"


def test_fake_macro_error_timeout_and_readback_mismatch_fail_closed():
    # structured macro error -> failed run with the macro error code preserved
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        res = _approved_run(cfg, td, make_fake_runner(fail_code="boundary_not_found"))
        assert res["ok"] is False and res["success"] is False and res["status"] == "failed"
        assert res["error_code"] == "boundary_not_found"
        assert "boundary_not_found" in res["message"]
        assert res["macro_error"]["stage"] == "mesh"
        rd = Path(res["run_dir"])
        assert (rd / "macro_error.json").is_file()
        result = json.loads((rd / "result.json").read_text(encoding="utf-8"))
        assert result["status"] == "failed" and result["error_code"] == "boundary_not_found"
        entries = json.loads((td / "results_db.json").read_text(encoding="utf-8"))
        # lifecycle records the failed run with success=false (never as a success)
        assert len(entries) == 1 and entries[0]["success"] is False

    # timeout -> status timeout, no success, partial artifacts kept
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        res = _approved_run(cfg, td, make_fake_runner(timeout=True))
        assert res["ok"] is False and res["status"] == "timeout"
        assert "timed out" in res["message"]
        assert res["solver_process"]["timed_out"] is True
        result = json.loads((Path(res["run_dir"]) / "result.json").read_text(encoding="utf-8"))
        # lifecycle stores the terminal outcome as failed; the timeout evidence is kept
        assert result["status"] == "failed" and result["success"] is False
        assert result["solver_process"]["timed_out"] is True

    # readback mismatch -> fail closed (never report success on inconsistent readback)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        res = _approved_run(cfg, td, make_fake_runner(tamper_readback=True))
        assert res["ok"] is False and res["status"] == "failed"
        assert "readback consistency check failed" in res["message"]
        rd = Path(res["run_dir"])
        check = json.loads((rd / "readback_check.json").read_text(encoding="utf-8"))
        assert check["all_ok"] is False
        failed = [c["name"] for c in check["checks"] if not c["ok"]]
        assert "material.density" in failed


def test_fake_macro_event_parsing_tolerates_partial_lines():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "events.jsonl"
        p.write_text('{"seq":1,"event":"begin"}\n{"seq":2,"event":"chunk","forces":{"CD":1.2}}\n'
                     '{"seq":3,"event":"half', encoding="utf-8")
        ev = SG.read_events(p)
        assert [e["event"] for e in ev] == ["begin", "chunk"]
        assert ev[1]["forces"]["CD"] == 1.2
        assert SG._collect_generic_payload("CFDAUTOPIPE_GEN_CHUNK=iteration=3") == ("CHUNK", "iteration=3")
        assert SG._collect_generic_payload("CFDAUTOPIPE_GEN_RB_DONE=true") == ("DONE", "true")
        assert SG._collect_generic_payload("noise") == ("", "")


def test_legacy_sphere_files_and_route_assets_untouched():
    for rel in ("cfdautopipe/starccm_sphere.py",
                "cfdautopipe/starccm_assets/sphere_e2e/inputs/fluid_domain_v2.stl",
                "cfdautopipe/starccm_assets/sphere_e2e/macros/SphereE2EMacro.java",
                "cfdautopipe/starccm_assets/sphere_e2e/macros/SphereReadbackMacro.java"):
        assert (ROOT / rel).is_file(), rel
    cfg = load_sim(LEGACY_SPHERE)
    p = SS.plan(cfg)
    assert p["template"] == "sphere_external"
    assert "SphereE2EMacro" in p["assets"]["macro"]["name"]
    # both examples point at distinct projects and assets; legacy example untouched
    text = LEGACY_SPHERE.read_text(encoding="utf-8")
    assert "starccm_template: sphere_external" in text
    assert "starccm_generic" not in text


def _auto_summary(**overrides):
    out = {
        "available": True, "status": "sampled", "driver": "starccm",
        "source": SFS.BACKFILL_SOURCE, "source_stage": SFS.BACKFILL_STAGE,
        "supported": True, "realtime": False, "live_step": False,
        "dimension": "3d", "variables": list(SFS.BACKFILL_VARIABLES), "slices": [],
    }
    out.update(overrides)
    return out


def test_fake_macro_success_auto_backfills_using_field_slice_config():
    """Default-enabled STAR generic run calls the terminal export after success."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        cfg.results.field_slices = {
            "enabled": True, "max_grid": 32, "center": [0.1, 0.2, 0.3],
            "planes": [{"id": "wake", "axis": "z", "position": 0.0}],
        }
        seen = {}

        def fake_backfill(**kwargs):
            seen.update(kwargs)
            return {"ok": True, "status": "backfilled", "appended": True, "event_seq": 77,
                    "summary": _auto_summary(), "artifact": None}

        res = _approved_run(cfg, td, make_fake_runner(calls=[]), backfill=fake_backfill)
        _assert_success_artifacts(res, td, expected_mode="new", ncalls=2)
        assert seen["job_id"] == res["job_id"]
        assert Path(seen["run_dir"]) == Path(res["run_dir"])
        assert seen["job_dir"] == td / "job_progress" / res["job_id"]
        assert seen["sim_rel"] == "sphere_generic.sim"
        assert seen["dimension"] == "3d"
        assert seen["max_grid"] == 32
        assert seen["planes"] == [{"id": "wake", "axis": "z", "position": 0.0}]
        assert seen["center"] == [0.1, 0.2, 0.3]
        assert 30.0 <= float(seen["timeout_s"]) <= SFS.MAX_TIMEOUT_S
        assert res["field_slices_auto"]["status"] == "backfilled"
        assert res["field_slices_auto"]["event_seq"] == 77
        assert res["field_slices"]["available"] is True
        # the run result on disk stays the lifecycle's own artifact (not rewritten)
        doc = json.loads((Path(res["run_dir"]) / "result.json").read_text(encoding="utf-8"))
        assert doc["success"] is True and doc["field_slices"]["status"] == "not_sampled"


def test_fake_macro_success_auto_backfill_disabled_never_exports():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)
        cfg.results.field_slices = {"enabled": False}
        called = []

        def fail_if_called(**kwargs):
            called.append(kwargs)
            raise AssertionError("disabled field slices must not call the export")

        res = _approved_run(cfg, td, make_fake_runner(calls=[]), backfill=fail_if_called)
        _assert_success_artifacts(res, td, expected_mode="new", ncalls=2)
        assert called == []
        assert res["field_slices_auto"]["status"] == "disabled"
        assert res["field_slices_auto"]["attempted"] is False
        det = JP.JobStore(store_dir=str(td / "job_progress"),
                          data_root=str(td / "data")).get_job(res["job_id"])
        job = det["job"]
        assert job["status"] == "completed"
        mfs = job["metrics"]["field_slices"]
        assert mfs["available"] is False and mfs["status"] == "not_sampled"
        assert mfs["slices"] == []
        # only RunLifecycle's own not_sampled field_slices event exists (before job_finished)
        lines = (td / "job_progress" / res["job_id"] / "progress.jsonl").read_bytes().splitlines()
        evs = [json.loads(x) for x in lines]
        fs_evs = [e for e in evs if e.get("type") == "field_slices"]
        assert len(fs_evs) == 1 and fs_evs[0]["field_slices"]["status"] == "not_sampled"
        assert evs[-1]["type"] == "job_finished"


def test_fake_macro_success_auto_backfill_failure_keeps_run_success_and_records_unavailable():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _cfg(SPHERE)

        def failing_backfill(**kwargs):
            raise SFS.StarCCMFieldSlicesError("simulated export failure")

        res = _approved_run(cfg, td, make_fake_runner(calls=[]), backfill=failing_backfill)
        assert res["ok"] is True and res["success"] is True
        assert res["status"] == "completed" and res["readback_ok"] is True
        assert res["field_slices_auto"]["status"] == "failed"
        assert res["field_slices_auto"]["ok"] is False
        assert res["field_slices_auto"]["reason"] == SFS.AUTO_FAILURE_REASON
        assert res["field_slices"]["status"] == "unavailable"
        assert res["field_slices"]["available"] is False
        assert "simulated export failure" in json.dumps(res["field_slices"])
        # disk run result remains successful and its own field_slices marker is untouched
        rd = Path(res["run_dir"])
        result_doc = json.loads((rd / "result.json").read_text(encoding="utf-8"))
        assert result_doc["success"] is True and result_doc["status"] == "completed"
        assert result_doc["field_slices"]["status"] == "not_sampled"
        # the job store/API projection shows the explicit unavailable marker, not a fake image
        det = JP.JobStore(store_dir=str(td / "job_progress"),
                          data_root=str(td / "data")).get_job(res["job_id"])
        job = det["job"]
        assert job["status"] == "completed"
        mfs = job["metrics"]["field_slices"]
        assert mfs["available"] is False and mfs["status"] == "unavailable"
        assert mfs["driver"] == "starccm" and mfs["supported"] is True
        assert mfs["realtime"] is False and mfs["slices"] == []
        assert "simulated export failure" in json.dumps(mfs)
        assert mfs.get("reason") == SFS.AUTO_FAILURE_REASON
        # the appended warning + unavailable events are recorded after job_finished
        evs = [json.loads(x) for x in (td / "job_progress" / res["job_id"] /
                                       "progress.jsonl").read_bytes().splitlines()]
        assert evs[-1]["type"] == "field_slices" and evs[-1]["field_slices"]["status"] == "unavailable"
        assert evs[-2]["type"] == "warning" and evs[-2]["code"] == "STARCCM_FIELD_SLICES_AUTO_FAILED"


def test_star_runners_wire_auto_backfill_only_after_run_succeed():
    generic_src = (ROOT / "cfdautopipe" / "starccm_generic.py").read_text(encoding="utf-8")
    sphere_src = (ROOT / "cfdautopipe" / "starccm_sphere.py").read_text(encoding="utf-8")
    g_ok = generic_src.index("res = run.succeed(final_result)")
    g_hook = generic_src.index("_SFS.auto_backfill_after_run(")
    assert g_ok < g_hook
    assert "readback_mode_no_new_sim" in generic_src
    s_ok = sphere_src.index("res = run.succeed(final_result)")
    s_hook = sphere_src.index("_SFS.auto_backfill_after_run(")
    assert s_ok < s_hook and 'sim_rel="external_sphere.sim"' in sphere_src
    # the hook lives after succeed and before the terminal return in both runners
    assert generic_src.index("return out", g_hook) > g_hook
    assert sphere_src.index("return out", s_hook) > s_hook


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in tests:
        fn()
        print("ok", fn.__name__)
    print(f"all {len(tests)} STAR-CCM+ generic driver tests passed")
