"""P0 v2 run snapshot: builder, atomic writer, compatibility reader, service wiring.

Run: python tests/test_run_snapshot.py
"""
import ast
import copy
import hashlib
import json
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.cli as cli                         # noqa: E402
import cfdautopipe.history as history                 # noqa: E402
import cfdautopipe.memory as memory                   # noqa: E402
import cfdautopipe.procguard as pg                    # noqa: E402
import cfdautopipe.results_json as RJ                 # noqa: E402
import cfdautopipe.run_snapshot as RS                 # noqa: E402
import cfdautopipe.runtime_lock as runtime_lock       # noqa: E402
import cfdautopipe.service.solve as S                 # noqa: E402
import cfdautopipe.tools as T                         # noqa: E402
import cfdautopipe.viz_utils as viz_utils             # noqa: E402
from cfdautopipe.config import SimulationConfig, load_sim  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _full_cfg(td, name="snap"):
    td = Path(td)
    geom = td / f"{name}.step"
    case = td / f"{name}.cas.h5"
    yaml_file = td / f"{name}.yaml"
    geom.write_bytes(b"solid full-test\nendsolid\n")
    case.write_bytes(b"case-bytes-" + name.encode())
    yaml_file.write_text("name: snap\n", encoding="utf-8")
    cfg = SimulationConfig.from_dict({
        "name": name, "output_dir": str(td), "case_file": str(case),
        "geometry": {"file": str(geom), "units": "mm"},
        "boundary": {"boundaries": {
            "far": {"type": "pressure-far-field", "mach": 0.7,
                    "aoa_deg": 2.0, "temperature": 300.0,
                    "static_pressure_pa": 101325.0,
                    "direction": [1.0, 0.0, 0.0]},
        }},
        "fluid": {"viscosity_model": "k-omega-sst",
                  "model": "pressure-based", "time": "steady",
                  "energy": False},
        "results": {
            "forces": ["wall"], "moments": ["wall"],
            "reference": {
                "velocity": 50.0, "density": 1.2, "area": 1.5,
                "length": 0.5, "x_cg_m": 0.1, "x_ref_m": 0.25,
                "moment_center_semantic": "CG", "lift_axis": "y",
                "drag_axis": "x", "moment_axis": "z",
            },
        },
        "solve": {"max_iterations": 100,
                  "convergence": {"residuals": 1e-5}},
    })
    return cfg, geom, case, yaml_file


def _series(n=20):
    return {"continuity": [1e-6] * n, "x-velocity": [5e-7] * n}


def _forces():
    return {
        "forces_complete": True, "CL": 0.42, "CD": 0.03,
        "net_total": [1.0, 2.0, 0.5],
        "net_pressure": [0.8, 1.5, 0.2],
        "net_viscous": [0.2, 0.5, 0.3],
        "flow_direction": [1.0, 0.0, 0.0],
        "per_zone": {
            "wall": {"matched_zone": "wall", "match": "exact",
                     "pressure": [0.8, 1.5, 0.2],
                     "viscous": [0.2, 0.5, 0.3],
                     "total": [1.0, 2.0, 0.5]},
        },
    }


def _moments():
    return {
        "moments_complete": True,
        "net_total_moment": [0.1, -0.2, 0.3],
        "net_total_moment_coeff": [0.01, -0.02, 0.03],
        "center": [0.1, 0.0, 0.0],
        "axis": [0.0, 0.0, 1.0],
        "per_zone": {
            "wall": {"matched_zone": "wall", "match": "exact",
                     "total_moment": [0.1, -0.2, 0.3],
                     "total_moment_coeff": [0.01, -0.02, 0.03]},
        },
    }


def _build_full(cfg, yaml_file):
    return RS.build_result_snapshot(
        cfg,
        result={"success": True, "message": "ok",
                "files": [cfg.case_file]},
        run_id="run-full", status="success", stage="complete",
        started_at="2026-12-19T10:00:00+08:00",
        finished_at="2026-12-19T10:00:12+08:00",
        wall_time_s=12.5,
        forces=_forces(), moments=_moments(),
        res_meta={"source": "transcript", "converged": True},
        residual_series=_series(), yaml_path=str(yaml_file),
        provenance_source="test.builder",
    )


def test_builder_full_success_fields_and_validation():
    with tempfile.TemporaryDirectory() as td:
        cfg, geom, case, yaml_file = _full_cfg(td)
        snap = _build_full(cfg, yaml_file)
        RS.validate_snapshot(snap)
        json.dumps(snap, allow_nan=False)

        assert snap["schema_version"] == "2.0"
        assert snap["domain"] == "cfd"
        assert snap["analysis_type"] == RS.ANALYSIS_TYPE == "steady_static_stability_trim"
        assert snap["provenance"]["source"] == "test.builder"
        assert snap["provenance"]["legacy_aliases"] is True

        run = snap["run"]
        assert run["run_id"] == "run-full"
        assert run["status"] == "success" and run["stage"] == "complete"
        assert run["started_at"] == "2026-12-19T10:00:00+08:00"
        assert run["finished_at"] == "2026-12-19T10:00:12+08:00"
        assert run["wall_time_s"] == 12.5 and run["message"] == "ok"
        assert run["log_path"] is None and run["events_path"] is None

        model = snap["model"]
        assert model["geometry_file"] == str(geom)
        assert model["geometry_sha256"] == _sha(geom.read_bytes())
        assert model["case_file"] == str(case)
        assert model["case_sha256"] == _sha(case.read_bytes())
        assert model["mesh_file"] is None and model["mesh_sha256"] is None
        assert model["grid_id"] == f"{case.name}:{_sha(case.read_bytes())[:12]}"
        assert model["geometry_hash"] == history.geometry_hash(str(geom), "mm")
        assert model["units"] == "mm" and model["coordinate_system"] == "solver_xyz"

        inp = snap["input"]
        assert inp["yaml_path"] == str(yaml_file)
        assert inp["yaml_sha256"] == _sha(yaml_file.read_bytes())
        assert isinstance(inp["config"], dict) and inp["config"]["name"] == "snap"

        solver = snap["solver"]
        assert solver["code"] == "fluent"
        assert solver["version"] is None and solver["parallel"] is None
        assert solver["turbulence_model"] == "k-omega-sst"
        assert solver["model"] == "pressure-based" and solver["time"] == "steady"
        assert solver["energy"] is False
        assert solver["boundary_summary"]["configured"] == 1
        assert solver["boundary_summary"]["types"] == {"pressure-far-field": 1}

        phys = snap["physics"]
        assert phys["mach"] == 0.7 and phys["alpha_deg"] == 2.0
        assert phys["beta_deg"] is None and phys["spin"] is None
        assert phys["velocity_m_s"] == 50.0 and phys["density_kg_m3"] == 1.2
        assert phys["static_temperature_k"] == 300.0
        assert phys["static_pressure_pa"] == 101325.0
        assert phys["reynolds"] is None
        assert phys["flow_direction"] == [1.0, 0.0, 0.0]
        assert phys["direction_source"] == "farfield_spec"

        ref = snap["reference"]
        assert ref["S_ref_m2"] == 1.5 and ref["d_ref_m"] == 0.5
        assert ref["S_ref"] == 1.5 and ref["L_ref_moment"] == 0.5
        assert ref["x_cg_m"] == 0.1 and ref["x_ref_m"] == 0.25
        assert ref["moment_center"] == [0.0, 0.0, 0.0]
        assert ref["moment_center_semantic"] == "CG"
        assert ref["axes"]["lift"] == "+Y" and ref["axes"]["drag"] == "+X"
        assert ref["axes"]["pitch_moment"] == "+Z"
        assert ref["axes"]["alpha_plane"] == "XY"
        assert ref["sign"]["sign_status"] == "pending"
        assert ref["q_inf_pa"] == 1500.0
        assert ref["coordinate_system"] == "solver_xyz"

        assert snap["coefficients"] == {"CL": 0.42, "CD": 0.03, "CM": None}
        forces = snap["forces"]
        assert forces["forces_complete"] is True
        assert forces["body_N"] == {"Fx": 1.0, "Fy": 2.0, "Fz": 0.5}
        assert forces["wind_N"] == {"drag": 1.0, "lift": 2.0, "side": None}
        assert forces["pressure_N"] == [0.8, 1.5, 0.2]
        assert forces["viscous_N"] == [0.2, 0.5, 0.3]
        assert forces["flow_direction_xy"] == [1.0, 0.0]
        assert forces["per_zone"][0]["zone"] == "wall"
        assert forces["units"] == "N"

        moments = snap["moments"]
        assert moments["moments_complete"] is True
        assert moments["body_Nm"] == {"Mx": 0.1, "My": -0.2, "Mz": 0.3}
        assert moments["center_m"] == [0.1, 0.0, 0.0]
        assert moments["center_semantic"] == "CG"
        assert moments["axes"]["pitch_moment"] == [0.0, 0.0, 1.0]
        assert moments["coefficient_vector_solver_reported"] == [0.01, -0.02, 0.03]
        assert moments["per_zone"][0]["total_moment_Nm"] == [0.1, -0.2, 0.3]

        res = snap["residuals"]
        assert res["final"] == 1e-6
        assert res["by_equation"] == _series()
        assert res["samples"] == 20 and res["window"] == 10
        assert res["source"] == "transcript"
        assert res["files"] == {"series": None, "meta": None}
        assert res["meta"] == {"source": "transcript", "converged": True}

        conv = snap["convergence"]
        assert conv["state"] == "converged" and conv["severity"] == "ok"
        assert conv["threshold"] == 1e-5
        assert conv["threshold_source"] == "cfg.solve.convergence.residuals"
        assert conv["residual_max_last"] == 1e-6
        assert conv["samples"] == 20 and conv["window"] == 10
        assert conv["evidence"]["arithmetic_converged"] is True
        assert conv["evidence"]["marker_conflict"] is False
        assert snap["converged"] is True
        assert snap["convergence_claimed"] is True
        assert snap["iterations"] == 20
        assert snap["wall_time_s"] == 12.5

        stab = snap["stability"]
        assert stab["status"] == "NOT_RUN"
        assert stab["C_N"] is None and stab["C_m"] is None
        assert stab["alpha_deg"] == 2.0 and stab["delta_deg"] is None
        assert stab["reference_cg"]["x_cg_m"] == 0.1
        assert stab["reference_cg"]["x_ref_m"] == 0.25
        assert stab["reference"] == {"S_ref_m2": 1.5, "d_ref_m": 0.5}
        assert stab["reasons"] and stab["source"] == "solver_snapshot"

        quality = snap["quality"]
        assert quality["status"] == "WARN"
        assert quality["snapshot_completeness"] == "complete"
        assert quality["forces_complete"] is True
        assert quality["moments_complete"] is True
        assert quality["mass_flow"]["status"] == "NOT_RUN"
        assert quality["mass_flow"]["relative_imbalance"] is None
        assert quality["mass_flow"]["imbalance_abs_kg_s"] is None
        checks = {c["id"]: c["status"] for c in quality["checks"]}
        assert checks["forces"] == "PASS" and checks["moments"] == "PASS"
        assert checks["reference"] == "PASS" and checks["convergence"] == "PASS"
        assert checks["residuals"] == "PASS"
        assert checks["mass_flow"] == "NOT_RUN" and checks["stability"] == "NOT_RUN"
        caveat_ids = {c["id"] for c in quality["caveats"]}
        assert {"mass_flow_not_measured", "stability_not_run"} <= caveat_ids

        arts = {a["role"]: a for a in snap["artifacts"]}
        assert arts["case"]["path"] == str(case) and arts["case"]["exists"] is True
        assert arts["case"]["sha256"] == _sha(case.read_bytes())
        assert arts["case"]["bytes"] == len(case.read_bytes())
        assert arts["input_yaml"]["path"] == str(yaml_file)
        assert arts["input_yaml"]["sha256"] == _sha(yaml_file.read_bytes())
        assert any(a["path"] == str(geom) and a["exists"] for a in snap["artifacts"])


def test_builder_unknown_fields_are_null_not_zero():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "minimal", "output_dir": td})
        snap = RS.build_result_snapshot(
            cfg, result={"success": False, "message": "failed before solve"})
        RS.validate_snapshot(snap)
        json.dumps(snap, allow_nan=False)

        assert snap["run"]["status"] == "failed"
        assert snap["run"]["message"] == "failed before solve"
        assert snap["run"]["wall_time_s"] is None
        assert snap["run"]["log_path"] is None and snap["run"]["events_path"] is None
        assert snap["model"]["geometry_file"] is None
        assert snap["model"]["case_file"] is None
        assert snap["model"]["geometry_sha256"] is None
        assert snap["model"]["case_sha256"] is None
        assert snap["model"]["grid_id"] == "unrecorded"
        assert snap["model"]["geometry_hash"] is None
        assert snap["input"]["yaml_path"] is None
        assert snap["input"]["yaml_sha256"] is None
        assert snap["solver"]["version"] is None and snap["solver"]["parallel"] is None
        phys = snap["physics"]
        for key in ("mach", "alpha_deg", "beta_deg", "spin", "velocity_m_s",
                    "density_kg_m3", "static_pressure_pa", "reynolds",
                    "flow_direction"):
            assert phys[key] is None, (key, phys[key])
        assert phys["direction_source"] == "unknown"
        ref = snap["reference"]
        for key in ("S_ref_m2", "d_ref_m", "S_ref", "L_ref_moment",
                    "x_ref_cal", "x_cg_m", "q_inf_pa"):
            assert ref[key] is None, (key, ref[key])
        assert snap["coefficients"] is None
        assert snap["forces"] is None and snap["moments"] is None
        res = snap["residuals"]
        assert res["final"] is None and res["by_equation"] is None
        assert res["samples"] is None and res["source"] == "none"
        conv = snap["convergence"]
        assert conv["state"] == "insufficient" and conv["severity"] == "minor"
        assert conv["threshold"] is None and conv["threshold_source"] == "unconfigured"
        assert conv["residual_max_last"] is None and conv["samples"] == 0
        assert conv["evidence"]["arithmetic_converged"] is None
        assert snap["converged"] is False and snap["convergence_claimed"] is None
        assert snap["iterations"] is None and snap["wall_time_s"] is None
        stab = snap["stability"]
        assert stab["status"] == "NOT_RUN"
        assert stab["C_N"] is None and stab["C_m"] is None
        assert stab["alpha_deg"] is None and stab["delta_deg"] is None
        q = snap["quality"]
        assert q["status"] == "FAIL"
        assert q["snapshot_completeness"] == "minimal"
        assert q["forces_complete"] is False and q["moments_complete"] is False
        assert q["mass_flow"] == {
            "status": "NOT_RUN", "relative_imbalance": None,
            "imbalance_abs_kg_s": None, "threshold": None,
            "evidence_path": None,
            "note": "generic solver snapshot does not measure mass flow; value is NOT_RUN/null, not zero",
        }
        assert any(c["id"] == "run_not_successful" and c["severity"] == "error"
                   for c in q["caveats"])
        assert any(c["id"] == "input_yaml_not_recorded" for c in q["caveats"])


def test_builder_success_missing_forces_is_null_and_partial():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "noforces", "output_dir": td,
            "solve": {"convergence": {"residuals": 1e-5}},
        })
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=_series(),
            res_meta={"source": "transcript", "converged": True},
        )
        RS.validate_snapshot(snap)
        assert snap["coefficients"] == {"CL": None, "CD": None, "CM": None}
        assert snap["forces"] is None and snap["moments"] is None
        q = snap["quality"]
        assert q["forces_complete"] is False
        assert q["snapshot_completeness"] == "partial"
        checks = {c["id"]: c["status"] for c in q["checks"]}
        assert checks["forces"] == "WARN" and checks["moments"] == "NOT_RUN"
        assert checks["convergence"] == "PASS"
        assert any(c["id"] == "forces_missing" for c in q["caveats"])
        assert any(c["id"] == "snapshot_partial" for c in q["caveats"])


def test_builder_success_missing_residuals_is_partial_not_complete():
    """Missing residual evidence must not be labelled a complete snapshot."""
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "nores", "output_dir": td,
            "results": {"reference": {
                "velocity": 50.0, "density": 1.2, "area": 1.5, "length": 0.5}},
            "solve": {"convergence": {"residuals": 1e-5}},
        })
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            forces=_forces(), moments=_moments(),
        )
        RS.validate_snapshot(snap)
        res = snap["residuals"]
        assert res["final"] is None and res["by_equation"] is None
        assert res["samples"] is None and res["source"] == "none"
        assert snap["convergence"]["state"] == "insufficient"
        assert snap["converged"] is False
        q = snap["quality"]
        assert q["forces_complete"] is True
        assert q["snapshot_completeness"] == "partial", (
            "success with complete forces + serializable config but zero residual "
            "evidence was labelled complete; residual evidence is required for complete")
        checks = {c["id"]: c["status"] for c in q["checks"]}
        assert checks["forces"] == "PASS"
        assert checks["convergence"] == "NOT_RUN"
        assert checks["residuals"] == "WARN"
        assert any(c["id"] == "snapshot_partial" for c in q["caveats"])

        # Empty containers / nonfinite-only series are not residual evidence.
        for empty_residuals in ({}, {"continuity": []},
                                {"continuity": [float("nan")]},
                                {"continuity": [None, False]}):
            other = RS.build_result_snapshot(
                cfg, result={"success": True, "message": "ok"},
                forces=_forces(), moments=_moments(),
                residual_series=empty_residuals,
            )
            RS.validate_snapshot(other)
            assert other["quality"]["snapshot_completeness"] == "partial", (
                empty_residuals, other["residuals"], other["quality"])
            assert any(c["id"] == "snapshot_partial"
                       for c in other["quality"]["caveats"])


def test_builder_convergence_missing_threshold_and_insufficient_claim():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "nothr", "output_dir": td})
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=_series(),
            res_meta={"source": "transcript", "converged": True},
        )
        RS.validate_snapshot(snap)
        conv = snap["convergence"]
        assert conv["state"] == "insufficient" and conv["severity"] == "minor"
        assert conv["threshold"] is None and conv["threshold_source"] == "unconfigured"
        assert conv["evidence"]["claimed_converged"] is True
        assert conv["evidence"]["arithmetic_converged"] is None
        assert conv["evidence"]["marker_conflict"] is False
        assert snap["converged"] is False
        assert snap["convergence_claimed"] is True
        assert snap["residuals"]["samples"] == 20 and snap["residuals"]["final"] == 1e-6
        q = snap["quality"]
        checks = {c["id"]: c["status"] for c in q["checks"]}
        assert checks["convergence"] == "NOT_RUN"
        assert checks["residuals"] == "PASS"
        assert any(c["id"] == "convergence_claim_unverified"
                   and c["severity"] == "warning" for c in q["caveats"])
        assert any(c["id"] == "not_strictly_converged" for c in q["caveats"])
        assert q["status"] == "WARN"

    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "short", "output_dir": td,
            "solve": {"convergence": {"residuals": 1e-5}},
        })
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series={"continuity": [1e-8] * 3},
            res_meta={"source": "transcript", "converged": True},
        )
        RS.validate_snapshot(snap)
        conv = snap["convergence"]
        assert conv["threshold"] == 1e-5
        assert conv["state"] == "insufficient" and conv["severity"] == "minor"
        assert conv["evidence"]["arithmetic_converged"] is None
        assert conv["evidence"]["marker_conflict"] is False
        assert snap["converged"] is False
        assert snap["convergence_claimed"] is True
        assert snap["residuals"]["samples"] == 3
        assert snap["iterations"] == 3
        assert any(c["id"] == "convergence_claim_unverified"
                   for c in snap["quality"]["caveats"])


def test_builder_convergence_claim_agreement_and_conflict():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "conv", "output_dir": td,
            "solve": {"convergence": {"residuals": 1e-5}},
        })
        # Arithmetic converged, marker agrees.
        good = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=_series(),
            res_meta={"source": "transcript", "converged": True},
        )
        RS.validate_snapshot(good)
        assert good["convergence"]["state"] == "converged"
        assert good["convergence"]["severity"] == "ok"
        assert good["convergence"]["evidence"]["arithmetic_converged"] is True
        assert good["convergence"]["evidence"]["marker_conflict"] is False
        assert good["converged"] is True and good["convergence_claimed"] is True
        assert {c["id"]: c["status"] for c in good["quality"]["checks"]}["convergence"] == "PASS"

        # Arithmetic converged but marker says false -> conservative conflict.
        conflict_false = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=_series(),
            res_meta={"source": "transcript", "converged": False},
        )
        RS.validate_snapshot(conflict_false)
        conv = conflict_false["convergence"]
        assert conv["state"] == "not_converged" and conv["severity"] == "major"
        assert conv["evidence"]["arithmetic_converged"] is True
        assert conv["evidence"]["marker_conflict"] is True
        assert conflict_false["converged"] is False
        assert conflict_false["convergence_claimed"] is False
        assert any("conflicts with residual arithmetic" in r for r in conv["reasons"])
        q = conflict_false["quality"]
        assert q["status"] == "FAIL"
        assert {c["id"]: c["status"] for c in q["checks"]}["convergence"] == "FAIL"
        assert any(c["id"] == "convergence_marker_conflict"
                   and c["severity"] == "error" for c in q["caveats"])

        # Arithmetic not converged but marker claims true -> conservative conflict.
        bad_series = {"continuity": [1e-4] * 20}
        conflict_true = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=bad_series,
            res_meta={"source": "transcript", "converged": True},
        )
        RS.validate_snapshot(conflict_true)
        conv2 = conflict_true["convergence"]
        assert conv2["state"] == "not_converged" and conv2["severity"] == "major"
        assert conv2["evidence"]["arithmetic_converged"] is False
        assert conv2["evidence"]["marker_conflict"] is True
        assert conflict_true["converged"] is False
        assert conflict_true["convergence_claimed"] is True
        assert conflict_true["quality"]["status"] == "FAIL"
        assert any(c["id"] == "convergence_marker_conflict"
                   for c in conflict_true["quality"]["caveats"])


def test_builder_nonfinite_residual_policy():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "nonfinite", "output_dir": td,
            "solve": {"convergence": {"residuals": 1e-5}},
        })
        bad = {
            "continuity": [1e-6] * 19 + [float("nan")],
            "x-velocity": [5e-7] * 19 + [float("inf")],
        }
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"},
            residual_series=bad,
            res_meta={"source": "transcript"},
        )
        RS.validate_snapshot(snap)
        json.dumps(snap, allow_nan=False)
        conv = snap["convergence"]
        assert conv["state"] == "not_converged" and conv["severity"] == "major"
        assert conv["threshold"] == 1e-5
        assert conv["evidence"]["arithmetic_converged"] is False
        assert conv["evidence"]["marker_conflict"] is False
        assert conv["evidence"]["nonfinite_equations"] == ["continuity", "x-velocity"]
        assert snap["converged"] is False and snap["convergence_claimed"] is None
        res = snap["residuals"]
        assert res["final"] is None
        assert res["by_equation"]["continuity"][-1] is None
        assert res["by_equation"]["x-velocity"][-1] is None
        assert res["meta"]["nonfinite_equations"] == ["continuity", "x-velocity"]
        assert snap["iterations"] == 20
        q = snap["quality"]
        assert q["status"] == "FAIL"
        checks = {c["id"]: c["status"] for c in q["checks"]}
        assert checks["convergence"] == "WARN" and checks["residuals"] == "FAIL"
        assert any(c["id"] == "not_strictly_converged" for c in q["caveats"])


def test_validate_complete_requires_real_success_forces_config_residuals():
    """'complete' is a factual claim; a forged/empty container must be rejected."""
    with tempfile.TemporaryDirectory() as td:
        cfg, _geom, _case, yaml_file = _full_cfg(td, "forged")
        good = _build_full(cfg, yaml_file)
        RS.validate_snapshot(good)
        assert good["quality"]["snapshot_completeness"] == "complete"

        for bad_series in (
            None, {}, {"continuity": []}, {"continuity": [None, float("nan")]},
            {"continuity": [False]},
        ):
            forged_case = copy.deepcopy(good)
            forged_case["residuals"]["by_equation"] = bad_series
            try:
                RS.validate_snapshot(forged_case)
            except RS.SnapshotError as exc:
                assert "non-empty finite residual evidence" in str(exc), (
                    bad_series, str(exc))
            else:
                raise AssertionError(f"forged complete with {bad_series!r} must fail")

        cases = (
            (lambda s: s["run"].__setitem__("status", "failed"),
             "run.status='success'"),
            (lambda s: s.__setitem__("forces", None),
             "requires a forces section"),
            (lambda s: s["input"].__setitem__("config", {}),
             "requires serialized input.config"),
        )
        for mutate, message in cases:
            broken = copy.deepcopy(good)
            mutate(broken)
            try:
                RS.validate_snapshot(broken)
            except RS.SnapshotError as exc:
                assert message in str(exc), (message, str(exc))
            else:
                raise AssertionError(f"forged complete must fail with {message!r}")


def test_writer_atomic_versions_and_explicit_existing_reject():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = SimulationConfig.from_dict({"name": "snap", "output_dir": str(td)})
        snap = RS.build_result_snapshot(
            cfg, result={"success": False, "message": "x"}, run_id="runA")
        p1 = Path(RS.write_result_snapshot(cfg, snap))
        assert p1.name == "snap_result_snapshot.json" and p1.is_file()
        assert list(td.glob(".*.tmp")) == []
        first_bytes = p1.read_bytes()
        loaded = RS.load_result_snapshot(p1)
        assert loaded == json.loads(json.dumps(snap, ensure_ascii=False))
        assert loaded["schema_version"] == "2.0"

        p2 = Path(RS.write_result_snapshot(cfg, snap))
        assert p2 != p1 and p2.name == "snap_result_snapshot.runA.json"
        assert p1.read_bytes() == first_bytes and p2.is_file()
        p3 = Path(RS.write_result_snapshot(cfg, snap))
        assert p3.name == "snap_result_snapshot.runA.2.json"
        assert len({p1, p2, p3}) == 3

        explicit = td / "explicit.json"
        assert Path(RS.write_result_snapshot(cfg, snap, path=explicit)) == explicit
        explicit_before = explicit.read_bytes()
        for writer, args in (
            (RS.write_result_snapshot, (cfg, snap)),
            (RS.write_run_snapshot, (cfg, {"success": True, "message": "ok"})),
        ):
            try:
                writer(*args, path=explicit)
            except RS.SnapshotWriteError as exc:
                assert "existing snapshot path" in str(exc) or "overwrite" in str(exc)
            else:
                raise AssertionError(f"{writer.__name__} overwrote explicit path")
            assert explicit.read_bytes() == explicit_before
        assert list(td.glob(".*.tmp")) == []

        # An invalid snapshot is rejected before any file is created.
        bad = copy.deepcopy(snap)
        bad.pop("run")
        fresh_dir = td / "bad-out"
        fresh_dir.mkdir()
        bad_cfg = SimulationConfig.from_dict({
            "name": "badsnap", "output_dir": str(fresh_dir)})
        try:
            RS.write_result_snapshot(bad_cfg, bad)
        except RS.SnapshotError:
            pass
        else:
            raise AssertionError("invalid snapshot must not be written")
        assert list(fresh_dir.iterdir()) == []


def test_writer_replace_failure_cleans_temp_and_preserves_targets():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = SimulationConfig.from_dict({"name": "snap", "output_dir": str(td)})
        snap = RS.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"}, run_id="replace-test")

        def failing_replace(src, dst):
            src, dst = Path(src), Path(dst)
            assert src.parent == dst.parent
            assert src.name != dst.name and src.is_file()
            assert not dst.exists(), "target must not exist before atomic publish"
            raise OSError("replace boom")

        with mock.patch.object(RS.os, "replace", side_effect=failing_replace):
            try:
                RS.write_result_snapshot(cfg, snap)
            except RS.SnapshotWriteError as exc:
                assert "replace boom" in str(exc)
            else:
                raise AssertionError("replace failure must raise SnapshotWriteError")
        assert list(td.iterdir()) == [], list(td.iterdir())

        # Explicit non-existing destination: same cleanup, no partial target.
        target = td / "custom" / "snap.json"
        target.parent.mkdir()
        with mock.patch.object(RS.os, "replace", side_effect=OSError("explicit replace boom")):
            try:
                RS.write_result_snapshot(cfg, snap, path=target)
            except RS.SnapshotWriteError as exc:
                assert "explicit replace boom" in str(exc)
            else:
                raise AssertionError("explicit replace failure must raise")
        assert list(target.parent.iterdir()) == []


def _legacy_payload(version="1.0"):
    return {
        "schema_version": version,
        "case_id": "legacy-case", "grid_id": "medium",
        "mach": 0.3, "alpha_deg": 0.0, "spin": 0.0,
        "coefficients": {"CL": 0.1, "CD": 0.01, "CM": 0.0},
        "residuals": {"final": 1e-6},
        "convergence": {
            "state": "converged", "severity": "ok", "threshold": 1e-5,
            "residual_max_last": 1e-6, "samples": 100, "window": 10,
        },
        "converged": True, "iterations": 100, "wall_time_s": 1.0,
        "reference": {"S_ref": 1.0, "L_ref_moment": 0.1,
                      "L_ref_roll": 0.1, "x_ref_cal": 0.0},
        "solver": {"code": "fluent", "version": "test"},
        "geometry_hash": "legacy-hash",
        "artifacts": {"report": "legacy_report.md"},
    }


def test_reader_bad_json_missing_fields_high_version_and_invalid_values():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        bad_json = td / "bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        try:
            RS.load_result_snapshot(bad_json)
        except RS.SnapshotError as exc:
            assert "invalid JSON" in str(exc)
        else:
            raise AssertionError("bad JSON must raise SnapshotError")
        result = RS.try_load_result_snapshot(bad_json)
        assert result["ok"] is False and result["snapshot"] is None
        assert "invalid JSON" in result["error"]

        list_json = td / "list.json"
        list_json.write_text("[1, 2, 3]", encoding="utf-8")
        try:
            RS.load_result_snapshot(list_json)
        except RS.SnapshotError as exc:
            assert "JSON object" in str(exc)
        else:
            raise AssertionError("non-object JSON must raise SnapshotError")

        try:
            RS.load_result_snapshot(td / "missing.json")
        except RS.SnapshotError as exc:
            assert "cannot read snapshot" in str(exc)
        else:
            raise AssertionError("missing file must raise SnapshotError")
        assert RS.try_load_result_snapshot(td / "missing.json")["ok"] is False

        cfg = SimulationConfig.from_dict({"name": "snap", "output_dir": str(td)})
        good = RS.build_result_snapshot(
            cfg, result={"success": False, "message": "x"}, run_id="run-reader")
        high = copy.deepcopy(good)
        high["schema_version"] = "3.0"
        for name, payload, needle in (
            ("high.json", high, "unsupported"),
            ("missing.json", {k: v for k, v in good.items() if k != "quality"},
             "missing required field"),
        ):
            p = td / name
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            try:
                RS.load_result_snapshot(p)
            except RS.SnapshotError as exc:
                assert needle in str(exc), (name, str(exc))
            else:
                raise AssertionError(f"{name} must raise SnapshotError")

        # Nested validation bites: NOT_RUN stability may not carry numeric values.
        bad_stab = copy.deepcopy(good)
        bad_stab["stability"]["C_N"] = 0.01
        try:
            RS.validate_snapshot(bad_stab)
        except RS.SnapshotError as exc:
            assert "stability NOT_RUN" in str(exc)
        else:
            raise AssertionError("NOT_RUN stability with numeric C_N must raise")
        bad_conv = copy.deepcopy(good)
        bad_conv["converged"] = True
        try:
            RS.validate_snapshot(bad_conv)
        except RS.SnapshotError as exc:
            assert "converged does not match" in str(exc)
        else:
            raise AssertionError("mismatched converged must raise")
        try:
            RS.normalize_snapshot(["not", "a", "mapping"])  # type: ignore[arg-type]
        except RS.SnapshotError as exc:
            assert "JSON object" in str(exc)
        else:
            raise AssertionError("non-mapping normalize must raise")


def test_reader_legacy_1_0_and_flat_2_0_compatibility():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        artifact = td / "legacy_report.md"
        artifact.write_text("legacy", encoding="utf-8")
        for version in ("1.0", "2.0"):
            payload = _legacy_payload(version)
            payload["artifacts"] = {"report": str(artifact)}
            path = td / f"flat_{version}.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            loaded = RS.load_result_snapshot(path)
            assert loaded["schema_version"] == "2.0"
            assert loaded["legacy_schema_version"] == version
            assert loaded["snapshot_format"] == "legacy_flat"
            assert loaded["case_id"] == "legacy-case"
            assert loaded["mach"] == 0.3 and loaded["converged"] is True
            assert loaded["coefficients"] == payload["coefficients"]
            assert loaded["artifacts"] == [{
                "role": "report", "path": str(artifact),
                "bytes": artifact.stat().st_size, "sha256": None, "exists": True}]
            assert loaded["legacy_artifacts"] == payload["artifacts"]
            for key in ("domain", "analysis_type", "run", "case", "model",
                        "input", "physics", "stability", "forces", "moments",
                        "created_at", "provenance"):
                assert key in loaded and loaded[key] is None, (version, key)
            q = loaded["quality"]
            assert q["status"] == "WARN"
            assert q["snapshot_completeness"] == "minimal"
            assert q["forces_complete"] is False and q["moments_complete"] is False
            assert q["checks"] == []
            assert q["caveats"] == [{
                "id": "legacy_flat_payload", "severity": "warning",
                "message": "legacy flat results payload; v2 snapshot sections are unavailable (no values invented)",
            }]
            assert q["mass_flow"]["status"] == "NOT_RUN"
            assert q["mass_flow"]["relative_imbalance"] is None
            assert q["mass_flow"]["imbalance_abs_kg_s"] is None
            assert RS.try_load_result_snapshot(path)["ok"] is True

        legacy = _legacy_payload("1.0")
        upgraded = RS.upgrade_legacy_v1(legacy)
        assert upgraded["legacy_schema_version"] == "1.0"
        assert upgraded["snapshot_format"] == "legacy_flat"
        invalid = _legacy_payload("1.0")
        invalid.pop("coefficients")
        try:
            RS.upgrade_legacy_v1(invalid)
        except RS.SnapshotError as exc:
            assert "legacy flat results payload invalid" in str(exc)
        else:
            raise AssertionError("invalid legacy payload must be rejected")


def test_results_json_snapshot_reexports():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "reexport", "output_dir": td})
        snap = RJ.build_result_snapshot(
            cfg, result={"success": True, "message": "ok"}, run_id="reexport")
        RJ.validate_snapshot(snap)
        path = Path(RJ.write_result_snapshot(cfg, snap))
        assert path.name == "reexport_result_snapshot.json"
        assert RJ.load_result_snapshot(path)["run"]["run_id"] == "reexport"
        legacy = RJ.upgrade_legacy_v1(_legacy_payload("1.0"))
        assert legacy["snapshot_format"] == "legacy_flat"


class _NullLock:
    def __enter__(self):
        return {"pid": 1, "label": "test"}

    def __exit__(self, *exc):
        return False


@contextmanager
def _locked():
    with mock.patch.object(runtime_lock, "acquire", lambda label: _NullLock()):
        yield


def _case_cfg(td, name="svc"):
    td = Path(td)
    case = td / f"{name}.cas.h5"
    case.write_bytes(b"case-bytes-" + name.encode())
    return SimulationConfig.from_dict({
        "name": name, "output_dir": str(td), "case_file": str(case),
        "boundary": {"use_case_bcs": True},
        "solve": {"max_iterations": 5},
    })


def _approval(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="test", source="user_conversation")


def test_execute_mocked_plan_success_and_failure_write_snapshot():
    for success, status, message, expected_run_status, expected_stage in (
        (True, None, "mocked ok", "success", "postprocess"),
        (False, "mesh_failed", "mocked early failure", "failed", "mesh"),
    ):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            cfg = _case_cfg(td, "svc")
            plan_result = {"success": success, "name": "svc",
                           "message": message, "files": []}
            if status is not None:
                plan_result["status"] = status
            with _locked(), mock.patch.object(
                    S, "run_fluent_plan", return_value=plan_result) as mocked_plan:
                out = S.execute(cfg, approval=_approval(cfg), auto_mesh=False)
            mocked_plan.assert_called_once()
            assert out is plan_result
            assert out["success"] is success, out
            assert out["message"] == message
            assert not out.get("snapshot_error"), out
            snap_path = Path(out["snapshot_path"])
            assert snap_path.is_file() and snap_path.name == "svc_result_snapshot.json"
            snap = RS.load_result_snapshot(snap_path)
            assert snap["run"]["status"] == expected_run_status
            assert snap["run"]["stage"] == expected_stage
            assert snap["run"]["message"] == message
            if status is not None:
                assert snap["run"]["result_status"] == status
            assert snap["model"]["case_sha256"] == _sha(
                (td / "svc.cas.h5").read_bytes())
            assert snap["quality"]["snapshot_completeness"] == (
                "partial" if success else "minimal")

            events_path = td / "svc.events.jsonl"
            events = [json.loads(line) for line in
                      events_path.read_text(encoding="utf-8").splitlines() if line]
            run_ids = {e["run_id"] for e in events}
            assert len(run_ids) == 1 and next(iter(run_ids)) == snap["run"]["run_id"]
            assert events[0]["event"] == "run_start"
            assert events[-1]["event"] == "run_end"
            assert events[-1]["success"] is success
            assert snap["run"]["events_path"] is not None
            assert Path(snap["run"]["events_path"]).resolve() == events_path.resolve()
            assert any(a["role"] == "events" and a["path"] == str(events_path)
                       for a in snap["artifacts"])


def test_execute_early_exits_and_busy():
    # bad_config (real validation early return) still gets a minimal snapshot.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = SimulationConfig.from_dict({
            "name": "bad", "output_dir": str(td),
            "boundary": {"boundaries": {
                "inlet": {"type": "velocity-inlet"}}},
        })
        with _locked():
            out = S.execute(cfg, approval=_approval(cfg))
        assert out["success"] is False and out["status"] == "bad_config", out
        snap = RS.load_result_snapshot(out["snapshot_path"])
        assert snap["run"]["status"] == "bad_config"
        assert snap["run"]["stage"] == "validate"
        assert snap["quality"]["snapshot_completeness"] == "minimal"
        events = [json.loads(line) for line in
                  (td / "bad.events.jsonl").read_text(encoding="utf-8").splitlines()
                  if line]
        assert events[-1]["event"] == "run_end"
        assert events[-1]["run_id"] == snap["run"]["run_id"]

    # Geometry-only route early return.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        geom = td / "part.step"
        geom.write_text("solid\n", encoding="utf-8")
        cfg = SimulationConfig.from_dict({
            "name": "route", "output_dir": str(td),
            "geometry": {"file": str(geom)}, "mesh": {"engine": "auto"},
        })
        with _locked():
            out = S.execute(cfg, approval=_approval(cfg), auto_mesh=False)
        assert out["success"] is False and out["status"] == "need_mesh_route", out
        assert out.get("snapshot_path") and Path(out["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(out["snapshot_path"])
        assert snap["run"]["status"] == "need_mesh_route"
        assert snap["run"]["stage"] == "mesh"
        assert snap["quality"]["snapshot_completeness"] == "minimal"
        assert snap["run"]["run_id"] in {
            json.loads(line)["run_id"]
            for line in (td / "route.events.jsonl").read_text(
                encoding="utf-8").splitlines() if line}

    # Facet geometry early return.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        facet = td / "part.stl"
        facet.write_text("solid\n", encoding="utf-8")
        cfg = SimulationConfig.from_dict({
            "name": "facet", "output_dir": str(td),
            "geometry": {"file": str(facet)},
        })
        with _locked():
            out = S.execute(cfg, approval=_approval(cfg), auto_mesh=True)
        assert out["success"] is False and out["status"] == "facet_geometry", out
        snap = RS.load_result_snapshot(out["snapshot_path"])
        assert snap["run"]["status"] == "failed"
        assert snap["run"]["stage"] == "validate"
        assert snap["quality"]["status"] == "FAIL"

    # Busy: the run never started; no snapshot is written and no success flipped.
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _case_cfg(td, "busycase")
        with mock.patch.object(runtime_lock, "acquire",
                               side_effect=runtime_lock.BusyError("external lock held")), \
                mock.patch.object(S, "run_fluent_plan",
                                  side_effect=AssertionError("must not launch")):
            out = S.execute(cfg, approval=_approval(cfg))
        assert out["success"] is False and out["status"] == "busy", out
        assert out["name"] == "busycase"
        assert out["snapshot_path"] is None
        assert "runtime busy" in out["snapshot_error"]
        assert not list(td.glob("*_result_snapshot*.json"))
        assert not (td / "busycase_result_snapshot.json").exists()


class _Transcript:
    def register_callback(self, cb):
        return 1

    def start(self):
        pass

    def stop(self):
        pass

    def unregister_callback(self, cb):
        pass


class _Session:
    def __init__(self):
        self.transcript = _Transcript()

    def exit(self):
        pass


@contextmanager
def _plan_env(plan_results):
    sess = _Session()
    with mock.patch.object(S, "launch_fluent", lambda *a, **k: sess), \
            mock.patch.object(T, "apply_plan",
                              lambda sess, plan, **k: plan_results), \
            mock.patch.object(pg.GUARD, "close", lambda *a, **k: None):
        yield sess


@contextmanager
def _plan_success_post():
    with mock.patch.object(S, "_extract_forces", lambda sess, cfg: _forces()), \
            mock.patch.object(S, "_extract_moments", lambda sess, cfg: _moments()), \
            mock.patch.object(S, "_extract_yplus", lambda sess, cfg: None), \
            mock.patch.object(S, "_export_contours", lambda *a, **k: []), \
            mock.patch.object(S, "format_forces", lambda forces, **k: "forces text"), \
            mock.patch.object(S, "format_moments", lambda m, **k: "moments text"), \
            mock.patch.object(viz_utils, "export_ensight_and_convert_vtp",
                              lambda *a, **k: {"ok": False, "reason": "test"}), \
            mock.patch.object(memory, "record_run", lambda *a, **k: {}):
        yield


def _success_plan():
    return [
        {"step": {"tool": "set_boundary"}, "ok": True, "data": {}},
        {"step": {"tool": "iterate"}, "ok": True,
         "data": {"residuals": _series(), "residual_source": "transcript",
                  "converged": True}},
    ]


def test_run_fluent_plan_success_writes_snapshot():
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "okplan")
        cfg.results.reference = {
            "velocity": 50.0, "density": 1.2, "area": 1.5, "length": 0.5,
            "x_cg_m": 0.1, "x_ref_m": 0.25,
            "moment_center_semantic": "CG",
        }
        cfg.solve.convergence = {"residuals": 1e-5}
        with _plan_env(_success_plan()), _plan_success_post():
            rep = S.run_fluent_plan(cfg, run_id="plan-ok", approval=_approval(cfg))
        assert rep["success"] is True, rep
        assert rep["name"] == "okplan"
        assert rep["snapshot_path"] and Path(rep["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(rep["snapshot_path"])
        assert snap["run"]["run_id"] == "plan-ok"
        assert snap["run"]["status"] == "success"
        assert snap["run"]["stage"] == "complete"
        assert snap["coefficients"] == {"CL": 0.42, "CD": 0.03, "CM": None}
        assert snap["forces"]["forces_complete"] is True
        assert snap["moments"]["moments_complete"] is True
        assert snap["residuals"]["source"] == "transcript"
        assert snap["residuals"]["samples"] == 20
        assert snap["convergence"]["state"] == "converged"
        assert snap["converged"] is True and snap["convergence_claimed"] is True
        assert snap["quality"]["snapshot_completeness"] == "complete"
        assert snap["quality"]["forces_complete"] is True
        assert snap["quality"]["moments_complete"] is True
        assert snap["provenance"]["source"] == "service.solve.run_fluent_plan"
        assert (Path(td) / "okplan_forces.txt").is_file()
        assert (Path(td) / "okplan_moments.txt").is_file()
        assert (Path(td) / "okplan_residuals.json").is_file()


def test_run_fluent_plan_failure_gates_and_exception_write_snapshots():
    # Iterate gate failure (diverged): snapshot written, success stays False.
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "gate")
        results = [{"step": {"tool": "iterate"}, "ok": True,
                    "code": "solve_diverged", "error": "diverged",
                    "data": {"diverged": True}}]
        with _plan_env(results):
            rep = S.run_fluent_plan(cfg, run_id="gate-run", approval=_approval(cfg))
        assert rep["success"] is False and rep["diverged"] is True
        assert rep["snapshot_path"] and Path(rep["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(rep["snapshot_path"])
        assert snap["run"]["run_id"] == "gate-run"
        assert snap["run"]["status"] == "failed" and snap["run"]["stage"] == "solve"
        assert snap["converged"] is False
        assert snap["coefficients"] is None and snap["forces"] is None
        assert snap["quality"]["status"] == "FAIL"
        assert snap["quality"]["snapshot_completeness"] == "minimal"
        assert any(c["id"] == "run_not_successful" for c in snap["quality"]["caveats"])
        meta = json.loads((Path(td) / "gate_residuals.meta.json").read_text(encoding="utf-8"))
        assert meta.get("diverged") is True

    # Non-iterate early plan failure: snapshot written, success stays False.
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "early")
        results = [{"step": {"tool": "set_boundary"}, "ok": False, "error": "boom"}]
        with _plan_env(results):
            rep = S.run_fluent_plan(cfg, run_id="early-run", approval=_approval(cfg))
        assert rep["success"] is False and "step failed" in rep["message"]
        assert rep["snapshot_path"] and Path(rep["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(rep["snapshot_path"])
        assert snap["run"]["run_id"] == "early-run"
        assert snap["run"]["status"] == "failed" and snap["run"]["stage"] == "solve"
        assert snap["quality"]["status"] == "FAIL"
        assert snap["quality"]["snapshot_completeness"] == "minimal"
        assert snap["forces"] is None and snap["moments"] is None

    # Exception inside the plan: snapshot written, failure not hidden.
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "exc")
        with mock.patch.object(S, "launch_fluent",
                               side_effect=RuntimeError("launch boom")):
            rep = S.run_fluent_plan(cfg, run_id="exc-run", approval=_approval(cfg))
        assert rep["success"] is False
        assert "plan run failed: launch boom" in rep["message"]
        assert rep["snapshot_path"] and Path(rep["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(rep["snapshot_path"])
        assert snap["run"]["run_id"] == "exc-run"
        assert snap["run"]["status"] == "failed" and snap["run"]["stage"] == "solve"
        assert snap["quality"]["status"] == "FAIL"


def test_run_fluent_plan_snapshot_write_failure_is_nonfatal():
    # Gate failure path: snapshot disk failure recorded, solve success unchanged.
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "planfail")
        results = [{"step": {"tool": "set_boundary"}, "ok": False, "error": "boom"}]
        with _plan_env(results), mock.patch.object(
                RS, "write_run_snapshot",
                side_effect=RS.SnapshotWriteError("disk full")):
            rep = S.run_fluent_plan(cfg, run_id="planfail-run",
                                    approval=_approval(cfg))
        assert rep["success"] is False and "step failed" in rep["message"]
        assert rep["snapshot_path"] is None
        assert "disk full" in rep["snapshot_error"]
        assert rep["snapshot_attempted"] is True
        assert not list(Path(td).glob("planfail_result_snapshot*.json"))

    # Success path: disk failure must not flip success to failure.
    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "planok")
        with _plan_env(_success_plan()), _plan_success_post(), \
                mock.patch.object(RS, "write_run_snapshot",
                                  side_effect=RS.SnapshotWriteError("disk full")):
            rep = S.run_fluent_plan(cfg, run_id="planok-run",
                                    approval=_approval(cfg))
        assert rep["success"] is True, rep
        assert rep["snapshot_path"] is None
        assert "disk full" in rep["snapshot_error"]
        assert rep["snapshot_attempted"] is True
        assert not list(Path(td).glob("planok_result_snapshot*.json"))


def test_execute_snapshot_write_failure_is_nonfatal():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = _case_cfg(td, "svcfail")
        with _locked(), \
                mock.patch.object(S, "run_fluent_plan",
                                  return_value={"success": True, "name": "svcfail",
                                                "message": "solved", "files": []}), \
                mock.patch.object(RS, "write_run_snapshot",
                                  side_effect=RS.SnapshotWriteError("disk full")):
            out = S.execute(cfg, approval=_approval(cfg))
        assert out["success"] is True and out["message"] == "solved"
        assert out["snapshot_path"] is None
        assert "disk full" in out["snapshot_error"]
        assert out["snapshot_attempted"] is True
        assert not (td / "svcfail_result_snapshot.json").exists()
        events = [json.loads(line) for line in
                  (td / "svcfail.events.jsonl").read_text(encoding="utf-8").splitlines()
                  if line]
        assert events[-1]["event"] == "run_end" and events[-1]["success"] is True


def test_yaml_provenance_hash_and_run_id_events_consistency():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        case = td / "yamljob.cas.h5"
        case.write_bytes(b"yaml-case-bytes")
        yaml_path = td / "case.yaml"
        yaml_text = (
            "name: yamljob\n"
            "output_dir: out\n"
            "case_file: yamljob.cas.h5\n"
            "boundary:\n"
            "  use_case_bcs: true\n"
            "solve:\n"
            "  max_iterations: 5\n"
        )
        yaml_path.write_text(yaml_text, encoding="utf-8")
        yaml_sha = _sha(yaml_path.read_bytes())
        case_sha = _sha(case.read_bytes())

        from_file_cfg = SimulationConfig.from_file(yaml_path)
        assert from_file_cfg._source_yaml_path == str(yaml_path.resolve())
        cfg = load_sim(yaml_path)
        assert cfg._source_yaml_path == str(yaml_path.resolve())
        assert cfg.output_dir == str((td / "out").resolve())
        assert cfg.case_file == str(case.resolve())

        plan_result = {"success": True, "name": "yamljob",
                       "message": "ok", "files": [str(case)]}
        with _locked(), mock.patch.object(S, "run_fluent_plan",
                                           return_value=plan_result):
            out = S.execute(cfg, approval=_approval(cfg))
        assert out["success"] is True
        assert out["snapshot_path"] and Path(out["snapshot_path"]).is_file()
        snap = RS.load_result_snapshot(out["snapshot_path"])
        assert snap["input"]["yaml_path"] == str(yaml_path.resolve())
        assert snap["input"]["yaml_sha256"] == yaml_sha
        assert snap["input"]["config"]["name"] == "yamljob"
        assert snap["model"]["case_file"] == str(case.resolve())
        assert snap["model"]["case_sha256"] == case_sha
        assert snap["model"]["grid_id"] == f"{case.name}:{case_sha[:12]}"
        arts = {a["role"]: a for a in snap["artifacts"]}
        assert arts["input_yaml"]["path"] == str(yaml_path.resolve())
        assert arts["input_yaml"]["sha256"] == yaml_sha
        assert arts["input_yaml"]["exists"] is True
        assert arts["case"]["sha256"] == case_sha and arts["case"]["exists"] is True

        events_path = Path(cfg.output_dir) / "yamljob.events.jsonl"
        assert events_path.is_file()
        events = [json.loads(line) for line in
                  events_path.read_text(encoding="utf-8").splitlines() if line]
        run_ids = {e["run_id"] for e in events}
        assert len(run_ids) == 1
        run_id = next(iter(run_ids))
        assert snap["run"]["run_id"] == run_id
        assert [e["event"] for e in events] == ["run_start", "run_end"]
        assert events[-1]["success"] is True
        assert Path(snap["run"]["events_path"]).resolve() == events_path.resolve()
        assert Path(snap["run"]["log_path"]).resolve() == (
            Path(cfg.output_dir) / "yamljob.log").resolve()


def test_snapshot_layer_never_imports_report():
    tree = ast.parse((ROOT / "cfdautopipe" / "run_snapshot.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in ("cfdautopipe.report", "cfdautopipe.report_hook")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in ("cfdautopipe.report", "cfdautopipe.report_hook"), (
                mod, node.lineno)
            assert not any(a.name in ("report", "report_hook") for a in node.names), node.lineno

    with tempfile.TemporaryDirectory() as td:
        cfg = _case_cfg(td, "noreport")
        with mock.patch.dict(sys.modules, {
            "cfdautopipe.report": None, "cfdautopipe.report_hook": None,
        }):
            snap = RS.build_result_snapshot(
                cfg, result={"success": True, "message": "no report needed"},
                run_id="noreport-run")
            path = RS.write_result_snapshot(cfg, snap)
            loaded = RS.load_result_snapshot(path)
        assert loaded["run"]["run_id"] == "noreport-run"
        assert loaded["quality"]["snapshot_completeness"] in ("partial", "minimal")


def test_cli_result_summary_snapshot_fields():
    cfg = SimpleNamespace(name="cli-job",
                          solve=SimpleNamespace(max_iterations=7))
    base = {"success": True, "message": "ok", "name": "cli-job", "files": []}
    plain = cli.result_summary(base, cfg)
    assert "snapshot_path" not in plain and "snapshot_error" not in plain
    with_path = cli.result_summary({**base, "snapshot_path": "/tmp/s.json"}, cfg)
    assert with_path["snapshot_path"] == "/tmp/s.json"
    assert "snapshot_error" not in with_path
    with_error = cli.result_summary(
        {**base, "snapshot_path": None, "snapshot_error": "OSError: disk full"}, cfg)
    assert "snapshot_path" not in with_error
    assert with_error["snapshot_error"] == "OSError: disk full"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all run-snapshot tests passed ({len(fns)})")
