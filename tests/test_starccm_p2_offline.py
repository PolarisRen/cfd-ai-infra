"""Offline contract tests for the STAR-CCM+ 2306 P2 offline pieces.

Run directly (pytest is not required):

    python tests/test_starccm_p2_offline.py

No STAR-CCM+ installation, licence server, Java compiler, Fluent, real solver
process or real mesh is used.  Parser fixtures are explicitly synthetic text.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import starccm_adapter as SA
from cfdautopipe import starccm_macro as SM
from cfdautopipe import starccm_output as SO
from cfdautopipe.config import load_sim


@contextlib.contextmanager
def _quiet_logs():
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


@contextlib.contextmanager
def _forbid_external_process():
    def boom(*args, **kwargs):
        raise AssertionError("no external process may be launched by offline code")

    with mock.patch("subprocess.run", side_effect=boom), \
            mock.patch("subprocess.Popen", side_effect=boom), \
            mock.patch("subprocess.check_output", side_effect=boom), \
            mock.patch("os.system", side_effect=boom):
        yield


def _cfg(out_dir: Path, case_name: str = "demo_case") -> dict:
    return {
        "name": case_name,
        "output_dir": str(out_dir),
        "case_file": str(out_dir.parent / "demo.sim"),
        "fluid": {
            "model": "pressure-based",
            "viscosity_model": "k-omega-sst",
            "time": "steady",
            "density": 1.225,
            "viscosity": 1.84e-5,
            "temperature": 298.15,
            "operating_pressure": 101325.0,
        },
        "boundary": {
            "boundaries": {
                "inlet": {
                    "type": "velocity-inlet",
                    "magnitude": 2.0,
                    "direction": [1, 0, 0],
                },
                "outlet": {"type": "pressure-outlet", "reference": 0.0},
                "walls": {"type": "wall"},
            }
        },
        "solve": {
            "max_iterations": 37,
            "monitors": ["residuals", "outlet-mass-flow"],
            "convergence": {"residuals": 1e-5},
        },
        "results": {
            "fields": ["pressure", "velocity"],
            "export_formats": ["csv"],
            "forces": ["walls"],
            "moments": ["walls"],
            "moment_center": [0.0, 0.0, 0.0],
            "reference": {
                "velocity": 2.0,
                "density": 1.225,
                "area": 1.0,
                "length": 1.0,
                "lift_axis": "y",
                "drag_axis": "x",
                "moment_axis": "z",
            },
        },
    }


def _expect_macro_error(cfg_or_plan, *, plan=None, field_prefix: str = "") -> str:
    try:
        with _quiet_logs():
            SM.build_macro_preview(cfg_or_plan, plan=plan)
    except SM.MacroValidationError as exc:
        if field_prefix:
            assert str(exc).startswith(field_prefix), (field_prefix, str(exc))
        return str(exc)
    raise AssertionError("invalid macro input must raise MacroValidationError")


# ---------------------------------------------------------------------------
# Macro preview generator
# ---------------------------------------------------------------------------


def test_macro_preview_from_yaml_and_plan_is_pure_and_deterministic():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out_dir = root / "must_not_be_created"
        with _quiet_logs():
            cfg = load_sim(ROOT / "examples" / "pipe_flow.yaml")
            plan = SA.build_dry_run_plan(
                cfg, output_dir=str(out_dir), wall_time_s=120, max_cores=2
            )
            with _forbid_external_process():
                preview = SM.preview_starccm_macro(cfg, plan=plan)
                again = SM.build_macro_preview(cfg, plan=plan)
                raw = SM.generate_java_macro(cfg, plan=plan)

        assert preview == again
        assert preview["schema"] == "starccm.macro_preview.v1"
        assert preview["status"] == "preview_only"
        assert preview["solver"] == "Simcenter STAR-CCM+"
        assert preview["solver_version"] == "2306"
        assert preview["adapter_stage"] == "P2_offline_macro_preview"
        assert preview["dry_run"] is True
        assert preview["writes_files"] is False
        assert preview["executes_solver"] is False
        assert preview["java_compiled"] is False
        assert preview["api_calls_validated"] is False
        assert preview["directly_runnable"] is False
        assert preview["simulated"] is False
        assert preview["plan_used"] is True
        assert preview["approval_required_for_real_run"] is True
        assert preview["licenced_2306_required"] is True
        assert preview["api_status"] == SM.API_STATUS

        macro = preview["macro"]
        content = macro["content"]
        assert raw == content
        assert macro["language"] == "java"
        assert macro["suggested_filename"].endswith(".java")
        assert macro["suggested_filename"].startswith("CfdAutoPipe_pipe_flow_steady")
        assert macro["bytes"] == len(content.encode("utf-8"))
        assert macro["sha256"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
        assert macro["line_count"] == len(content.splitlines())
        assert macro["preview_lines"] == content.splitlines()

        assert "NOT VALIDATED" in content
        assert "NOT DIRECTLY RUNNABLE" in content
        assert "UnsupportedOperationException" in content
        assert "OFFLINE" in content.upper()
        assert 'private static final String SOLVER_BASELINE_VERSION = "2306";' in content
        assert 'private static final String CASE_NAME = "pipe_flow_steady";' in content
        assert "private static final String GEOMETRY_FILE = " in content
        assert "private static final String OUTPUT_DIR = " in content
        assert 'private static final String FLUID_TIME = "steady";' in content
        assert "private static final double WALL_TIME_S = 120.0;" in content
        assert "private static final int MAX_CORES = 2;" in content
        assert "private static final int MAX_ITERATIONS = 500;" in content
        assert "private static final double MATERIAL_DENSITY_KG_M3 = 1.225;" in content
        assert 'private static final String[] MONITOR_NAMES = ' in content
        assert '"outlet-mass-flow"' in content
        assert '"velocity-inlet"' in content and '"pressure-outlet"' in content
        assert "private void importInputs(Simulation simulation)" in content
        assert "private void configureBoundaries(Simulation simulation)" in content
        assert "private void configureMaterial(Simulation simulation)" in content
        assert "private void configureReferenceValues(Simulation simulation)" in content
        assert "private void configureSolver(Simulation simulation)" in content
        assert "private void configureMonitors(Simulation simulation)" in content
        assert "private void writeOutputs(Simulation simulation)" in content
        for marker in preview["placeholders"]:
            assert marker in content
        assert "void execute()" in content
        execute_body = content.split("public void execute()", 1)[1].split("}", 1)[0]
        assert "throw new UnsupportedOperationException" in execute_body
        assert "importInputs(" not in execute_body
        assert "configureBoundaries(" not in execute_body
        assert "REFERENCE_VELOCITY_M_S: unset" in content
        assert "not invented" in " ".join(preview["warnings"])
        assert isinstance(preview["unmapped_settings"], list)
        assert preview["unconfirmed_stages"] == [
            "import_inputs", "configure_boundaries", "configure_material",
            "configure_reference_values", "configure_solver",
            "configure_monitors", "configure_output",
        ]
        assert not out_dir.exists()
        assert list(root.iterdir()) == []


def test_macro_preview_carries_validated_reference_and_parameters():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out_dir = root / "out"
        cfg = _cfg(out_dir)
        snapshot = copy.deepcopy(cfg)
        with _quiet_logs():
            preview = SM.build_macro_preview(cfg)
        assert cfg == snapshot  # generator must not mutate caller config
        assert preview["plan_used"] is False
        assert preview["parameters"]["solve"]["max_iterations"] == 37
        assert preview["parameters"]["solve"]["wall_time_s"] is None
        assert preview["parameters"]["solve"]["max_cores"] is None
        assert preview["parameters"]["solve"]["residual_tolerance"] == 1e-5
        assert preview["parameters"]["reference"] == {
            "velocity": 2.0, "density": 1.225, "area": 1.0, "length": 1.0,
            "lift_axis": "y", "drag_axis": "x", "moment_axis": "z",
        }
        content = preview["macro"]["content"]
        assert "REFERENCE_VELOCITY_M_S = 2.0;" in content
        assert "REFERENCE_DENSITY_KG_M3 = 1.225;" in content
        assert "REFERENCE_AREA_M2 = 1.0;" in content
        assert "REFERENCE_LENGTH_M = 1.0;" in content
        assert 'REFERENCE_LIFT_AXIS = "y";' in content
        assert "RESIDUAL_TOLERANCE = 1e-05;" in content
        assert "BOUNDARY_PARAMS_JSON" in content
        assert '\\"direction\\"' in content
        assert not out_dir.exists()

        plan = SA.build_dry_run_plan(cfg, output_dir=str(out_dir))
        plan_snapshot = copy.deepcopy(plan)
        with _quiet_logs():
            planned = SM.build_macro_preview(cfg, plan=plan)
        assert plan == plan_snapshot
        assert planned["plan_used"] is True
        assert planned["parameters"]["solve"]["max_iterations"] == 37
        assert planned["parameters"]["solve"]["wall_time_s"] == 1800.0
        assert planned["parameters"]["solve"]["max_cores"] == 4
        assert planned["parameters"]["output_dir"] == str(out_dir)


def test_macro_escapes_java_literals_and_rejects_injection():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg = _cfg(root / "out")
        cfg["case_file"] = str(root / 'x"; Runtime.getRuntime().exec("calc"); //.sim')
        with _quiet_logs():
            preview = SM.build_macro_preview(cfg)
        content = preview["macro"]["content"]
        case_line = next(
            line for line in content.splitlines()
            if "CASE_FILE =" in line
        )
        assert '\\"' in case_line
        assert 'CASE_FILE = "' in case_line
        assert 'x"; Runtime' not in content
        assert "x\\\"; Runtime" in content
        assert not (root / "out").exists()

        bad_cases = []
        bad = _cfg(root / "out")
        bad["name"] = 'evil\nRuntime.getRuntime().exec("calc")'
        bad_cases.append((bad, "cfg.name"))
        bad = _cfg(root / "out")
        bad["name"] = 'bad"; Runtime.getRuntime().exec("calc")'
        bad_cases.append((bad, "cfg.name"))
        bad = _cfg(root / "out")
        bad["boundary"]["boundaries"]['inlet"; Runtime'] = {"type": "wall"}
        bad_cases.append((bad, "cfg.boundary.boundaries"))
        bad = _cfg(root / "out")
        bad["boundary"]["boundaries"]["inlet"]["type"] = "wall; Runtime"
        bad_cases.append((bad, "cfg.boundary.boundaries.inlet.type"))
        bad = _cfg(root / "out")
        bad["boundary"]["boundaries"]["inlet"]["bogus"] = 'x"); Runtime.getRuntime().exec("calc")'
        bad_cases.append((bad, "cfg.boundary.boundaries.inlet.bogus"))
        bad = _cfg(root / "out")
        bad["results"]["reference"]["lift_axis"] = 'y"; Runtime'
        bad_cases.append((bad, "cfg.results.reference.lift_axis"))
        bad = _cfg(root / "out")
        bad["solve"]["monitors"] = ["residuals\nRuntime"]
        bad_cases.append((bad, "cfg.solve.monitors"))
        bad = _cfg(root / "out")
        bad["output_dir"] = str(root) + '\n"; Runtime'
        bad_cases.append((bad, ""))
        for bad_cfg, prefix in bad_cases:
            _expect_macro_error(bad_cfg, field_prefix=prefix)


def test_macro_rejects_unsupported_features_and_bad_plan_overrides():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out_dir = root / "out"
        cfg = _cfg(out_dir)

        missing_input = copy.deepcopy(cfg)
        missing_input["case_file"] = None
        _expect_macro_error(missing_input, field_prefix="cfg.case_file")

        transient = copy.deepcopy(cfg)
        transient["fluid"]["time"] = "transient"
        _expect_macro_error(transient)

        radiation = copy.deepcopy(cfg)
        radiation["fluid"]["radiation"] = True
        # v1.7.4 fail-closed validation rejects unimplemented radiation before
        # the macro preview generator's own cfg.fluid.radiation override guard.
        radiation_msg = _expect_macro_error(radiation)
        assert "configuration validation failed" in radiation_msg, radiation_msg
        assert "[fluid.radiation]" in radiation_msg and "radiation_model=none" in radiation_msg, radiation_msg

        unknown_boundary = copy.deepcopy(cfg)
        unknown_boundary["boundary"]["boundaries"]["inlet"]["type"] = "fan"
        _expect_macro_error(unknown_boundary, field_prefix="cfg.boundary.boundaries.inlet.type")

        unknown_ref = copy.deepcopy(cfg)
        unknown_ref["results"]["reference"]["bogus"] = 2
        _expect_macro_error(unknown_ref, field_prefix="cfg.results.reference")

        zero_ref = copy.deepcopy(cfg)
        zero_ref["results"]["reference"]["velocity"] = 0.0
        _expect_macro_error(zero_ref)

        bad_convergence = copy.deepcopy(cfg)
        bad_convergence["solve"]["convergence"] = {"residuals": 1e-5, "extra": 1}
        _expect_macro_error(bad_convergence, field_prefix="cfg.solve.convergence")

        with _quiet_logs():
            plan = SA.build_dry_run_plan(cfg, output_dir=str(out_dir))

        bad_plan = copy.deepcopy(plan)
        bad_plan["schema"] = "wrong"
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.schema")
        bad_plan = copy.deepcopy(plan)
        bad_plan["solver_version"] = "2404"
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.solver_version")
        bad_plan = copy.deepcopy(plan)
        bad_plan["executes_solver"] = True
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.executes_solver")
        bad_plan = copy.deepcopy(plan)
        bad_plan["name"] = "other_case"
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.name")
        bad_plan = copy.deepcopy(plan)
        bad_plan["budget"]["max_iterations"] = 0
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.budget.max_iterations")
        bad_plan = copy.deepcopy(plan)
        bad_plan["budget"]["wall_time_s"] = float("inf")
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.budget.wall_time_s")
        bad_plan = copy.deepcopy(plan)
        bad_plan["budget"]["max_cores"] = True
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.budget.max_cores")
        bad_plan = copy.deepcopy(plan)
        bad_plan["budget"]["planning_only"] = False
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.budget.planning_only")
        bad_plan = copy.deepcopy(plan)
        bad_plan["output"]["directory"] = str(out_dir) + "\nRuntime"
        _expect_macro_error(cfg, plan=bad_plan, field_prefix="plan.output.directory")
        assert not out_dir.exists()


# ---------------------------------------------------------------------------
# Offline output/log parser
# ---------------------------------------------------------------------------

_SAMPLE_LOG = """\
Simcenter STAR-CCM+ 2306.001 Build 2026-01
Iteration, Continuity, X-momentum, Y-momentum, Z-momentum, Energy
1, 1.0e+00, 2.0e-01, 3.0e-01, 4.0e-01, 5.0e-01
2, 1.0e-01, 2.0e-02, 3.0e-02, 4.0e-02, 5.0e-02
Monitor: outlet-mass-flow = 0.1234 kg/s (iteration 2)
Monitor: outlet-mass-flow = 0.1230 kg/s (iteration 3)
Total Force (N): Fx = 1.25, Fy = 0.0, Fz = -3.5
Total Moment (N*m): Mx = 0.01, My = -0.02, Mz = 0.03
Drag Coefficient: 0.314
Lift Coefficient: 0.456
STAR-CCM+ solver converged: convergence criteria met.
"""


def test_parser_full_synthetic_log():
    with _forbid_external_process():
        result = SO.parse_starccm_output(_SAMPLE_LOG)
    assert result["schema"] == "starccm.output.v1"
    assert result["status"] == "parsed"
    assert result["format"] == "default"
    assert result["version"] == {
        "raw": "2306.001", "normalized": "2306", "baseline": "2306",
        "baseline_match": True, "line": 1,
    }
    assert result["residuals"]["columns"] == [
        "Continuity", "X-momentum", "Y-momentum", "Z-momentum", "Energy",
    ]
    assert len(result["residuals"]["history"]) == 2
    latest = result["residuals"]["latest"]
    assert latest["iteration"] == 2
    assert latest["values"] == {
        "Continuity": 0.1, "X-momentum": 0.02, "Y-momentum": 0.03,
        "Z-momentum": 0.04, "Energy": 0.05,
    }
    assert latest["line"] == 4

    monitor = result["monitors"]["outlet-mass-flow"]
    assert monitor["value"] == 0.1230
    assert monitor["unit"] == "kg/s"
    assert monitor["line"] == 6
    assert monitor["history"] == [
        {"iteration": 2, "value": 0.1234, "line": 5},
        {"iteration": 3, "value": 0.1230, "line": 6},
    ]
    assert result["total_force"] == {
        "Fx": 1.25, "Fy": 0.0, "Fz": -3.5, "unit": "N", "line": 7,
    }
    assert result["total_moment"] == {
        "Mx": 0.01, "My": -0.02, "Mz": 0.03, "unit": "N*m", "line": 8,
    }
    assert result["coefficients"] == {"drag": 0.314, "lift": 0.456}
    assert result["convergence"]["status"] == "converged"
    assert result["convergence"]["converged"] is True
    assert result["convergence"]["line"] == 11
    assert result["timeout"] is False
    assert result["errors"] == []
    assert result["warnings"] == []
    assert result["recognized"] == {
        "version": True, "residuals": True, "monitors": True,
        "total_force": True, "total_moment": True, "coefficients": True,
        "convergence": True, "timeout": False, "errors": False,
    }
    assert result["stats"] == {
        "lines": 11, "residual_rows": 2, "monitor_series": 1,
        "errors": 0, "warnings": 0,
    }


def test_parser_empty_unknown_strict_and_header_only():
    empty = SO.parse_starccm_output("")
    assert empty["status"] == "empty"
    assert empty["version"] is None
    assert empty["residuals"] == {"columns": [], "history": [], "latest": None}
    assert empty["monitors"] == {}
    assert empty["total_force"] is None and empty["total_moment"] is None
    assert empty["coefficients"] == {"drag": None, "lift": None}
    assert empty["convergence"]["converged"] is None
    assert empty["timeout"] is False and empty["errors"] == []
    assert not any(empty["recognized"].values())
    assert SO.parse_starccm_output("  \n\t\n", strict=True)["status"] == "empty"

    unknown = SO.parse_starccm_output("unrelated chatter without CFD numbers\n")
    assert unknown["status"] == "unknown_format"
    assert unknown["version"] is None
    assert unknown["residuals"]["history"] == []
    assert unknown["monitors"] == {}
    assert unknown["total_force"] is None
    assert unknown["coefficients"] == {"drag": None, "lift": None}
    assert not any(unknown["recognized"].values())
    try:
        SO.parse_starccm_output("unrelated chatter", strict=True)
    except SO.UnknownStarCCMFormatError as exc:
        assert "did not match" in str(exc)
    else:
        raise AssertionError("strict mode must reject unknown non-empty text")

    version_only = SO.parse_starccm_output("STAR-CCM+ 2306.0\n")
    assert version_only["status"] == "parsed"
    assert version_only["version"]["baseline_match"] is True
    assert version_only["residuals"]["latest"] is None

    header_only = SO.parse_starccm_output(
        "STAR-CCM+ 2306.0\nIteration Continuity X-momentum\n"
    )
    assert header_only["status"] == "parsed"
    assert header_only["residuals"]["latest"] is None
    assert header_only["stats"]["residual_rows"] == 0
    assert any(w["code"] == "residual_header_without_rows"
               for w in header_only["warnings"])


def test_parser_version_licence_timeout_convergence_and_errors():
    text = "\n".join([
        "Simcenter STAR-CCM+ 2404.0",
        "License server checked out successfully.",
        "License checkout failed: FlexNet error -15",
        "ERROR: wall time limit reached after 60 s",
        "Maximum iterations reached",
        "ERROR: solver aborted after fatal error",
        "",
    ])
    result = SO.parse_starccm_output(text)
    assert result["status"] == "parsed"
    assert result["version"]["normalized"] == "2404"
    assert result["version"]["baseline_match"] is False
    kinds = [item["kind"] for item in result["errors"]]
    assert kinds == ["licence", "timeout", "fatal", "version_out_of_baseline"]
    assert result["errors"][0]["line"] == 3
    assert result["errors"][1]["line"] == 4
    assert result["errors"][2]["line"] == 6
    assert result["errors"][-1]["line"] == 1
    # Successful checkout was not misclassified as a licence error.
    assert all("checked out successfully" not in item["message"]
               for item in result["errors"])
    assert result["timeout"] is True
    assert result["convergence"]["status"] == "not_converged"
    assert result["convergence"]["converged"] is False
    assert result["convergence"]["line"] == 5

    timed_out = SO.parse_starccm_output("Process timed out after 120 s\n")
    assert timed_out["status"] == "parsed"
    assert timed_out["timeout"] is True
    assert [item["kind"] for item in timed_out["errors"]] == ["timeout"]
    assert timed_out["convergence"]["converged"] is None

    licence_only = SO.parse_starccm_output(
        "FlexNet license checkout failed: no such feature exists\n"
    )
    assert licence_only["status"] == "parsed"
    assert [item["kind"] for item in licence_only["errors"]] == ["licence"]
    assert licence_only["timeout"] is False

    converged = SO.parse_starccm_output(
        "STAR-CCM+ 23.06.002\nConvergence criteria were met.\n"
    )
    assert converged["version"]["normalized"] == "2306"
    assert converged["convergence"]["converged"] is True
    assert converged["errors"] == []


def test_parser_bad_data_units_and_invalid_pattern_config():
    bad_inputs = [
        "Iteration Continuity X-momentum\n1, 1.0, nope\n",
        "Iteration Continuity X-momentum\n1, 1.0\n",
        "Iteration Continuity X-momentum\n1, 1.0, NaN\n",
        "Iteration Continuity Continuity\n1, 1.0, 2.0\n",
        "Total Force (N): Fx = 1.0, Fy = 2.0\n",
        "Total Moment (N*m): Mx = 1.0, My = nope, Mz = 3.0\n",
        "Drag Coefficient: NaN\n",
        "Lift Coefficient: oops\n",
        "Monitor: outlet = nope kg/s\n",
        "Monitor: outlet = 1.0 kg/s (iteration ?)\n",
        "Monitor: outlet = 1.0 N\nMonitor: outlet = 2.0 kN\n",
        "Total Force (N): Fx = 1.0, Fy = 2.0, Fz = 3.0\n"
        "Total Force (kN): Fx = 4.0, Fy = 5.0, Fz = 6.0\n",
        "Total Moment (N*m): Mx = 1.0, My = 2.0, Mz = 3.0\n"
        "Total Moment (N*mm): Mx = 4.0, My = 5.0, Mz = 6.0\n",
    ]
    for text in bad_inputs:
        try:
            SO.parse_starccm_output(text)
        except SO.StarCCMParseError as exc:
            assert str(exc)
        else:
            raise AssertionError(f"bad data must raise: {text!r}")

    # Unit-less / scientific formats and first-seen unit retention are tolerated.
    tolerant = SO.parse_starccm_output(
        "Iteration Continuity X-momentum\n"
        "1, 1.0D-03, 2.0e-04,\n"
        "Monitor: pressure-probe = 1.0D+05 Pa\n"
        "Monitor: pressure-probe = 1.01D+05\n"
        "Total Force: Fx = 1.0, Fy = 2.0, Fz = 3.0\n"
        "Total Force (N): Fx = 1.5, Fy = 2.5, Fz = 3.5\n"
    )
    assert tolerant["residuals"]["latest"]["values"] == {
        "Continuity": 0.001, "X-momentum": 0.0002,
    }
    assert tolerant["monitors"]["pressure-probe"]["unit"] == "Pa"
    assert tolerant["monitors"]["pressure-probe"]["value"] == 101000.0
    assert tolerant["monitors"]["pressure-probe"]["history"][0]["value"] == 100000.0
    assert tolerant["total_force"]["unit"] == "N"
    assert tolerant["total_force"]["Fx"] == 1.5

    for bad_patterns in (
        {"monitor": "("},
        {"total_force": r"^Force (?P<fx>[0-9.]+)$"},
        {"unknown_key": r".*"},
        {"version": 123},
        [],
    ):
        try:
            SO.parse_starccm_output("STAR-CCM+ 2306", patterns=bad_patterns)
        except SO.StarCCMParseError:
            pass
        else:
            raise AssertionError(f"invalid patterns must raise: {bad_patterns!r}")
    try:
        SO.parse_starccm_output(b"STAR-CCM+ 2306")  # type: ignore[arg-type]
    except TypeError:
        pass
    else:
        raise AssertionError("bytes input must be rejected as non-text")


def test_parser_configurable_patterns_for_another_log_shape():
    number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
    custom = {
        "residual_header": r"(?im)^RESID\s+(?P<columns>[^\r\n]+)$",
        "total_force": (
            rf"(?im)^FORCE\s+X=(?P<fx>{number})\s+Y=(?P<fy>{number})\s+"
            rf"Z=(?P<fz>{number})\s+UNIT=(?P<unit>\S+)$"
        ),
        "total_moment": (
            rf"(?im)^MOMENT\s+X=(?P<mx>{number})\s+Y=(?P<my>{number})\s+"
            rf"Z=(?P<mz>{number})\s+UNIT=(?P<unit>\S+)$"
        ),
        "monitor": (
            rf"(?im)^MONITOR\s+(?P<name>[^=]+?)\s*=\s*(?P<value>{number})"
            rf"\s+(?P<unit>\S+)\s+\(iter=(?P<iteration>\d+)\)$"
        ),
        "drag_coefficient": rf"(?im)^CDVAL\s+(?P<value>{number})$",
        "lift_coefficient": rf"(?im)^CLVAL\s+(?P<value>{number})$",
    }
    text = "\n".join([
        "Simcenter STAR-CCM+ 2306.099",
        "RESID Iter Continuity X-momentum",
        "10 1.0e-2 2.0e-3",
        "FORCE X=1.0 Y=2.0 Z=3.0 UNIT=N",
        "MOMENT X=0.1 Y=0.2 Z=0.3 UNIT=N*m",
        "MONITOR skin-load = 4.5 N (iter=10)",
        "CDVAL 0.21",
        "CLVAL 0.33",
        "Maximum iterations reached",
        "",
    ])
    result = SO.parse_starccm_output(text, patterns=custom)
    assert result["format"] == "custom"
    assert result["status"] == "parsed"
    assert result["residuals"]["latest"]["values"] == {
        "Continuity": 0.01, "X-momentum": 0.002,
    }
    assert result["total_force"] == {
        "Fx": 1.0, "Fy": 2.0, "Fz": 3.0, "unit": "N", "line": 4,
    }
    assert result["total_moment"]["unit"] == "N*m"
    assert result["monitors"]["skin-load"]["value"] == 4.5
    assert result["monitors"]["skin-load"]["history"][0]["iteration"] == 10
    assert result["coefficients"] == {"drag": 0.21, "lift": 0.33}
    assert result["convergence"]["converged"] is False


# ---------------------------------------------------------------------------
# P1 compatibility / auto safety / knowledge card
# ---------------------------------------------------------------------------


def test_auto_never_selects_fake_and_p1_detect_dry_run_still_work():
    env = {
        "CFDAUTOPIPE_SOLVER_BACKEND": "fake",
        "CFDAUTOPIPE_DEV_FAKE": "1",
    }
    auto = SA.resolve_starccm_backend("auto", env=env)
    assert auto.name == "auto" and auto.simulated is False
    fake = SA.resolve_starccm_backend("fake", env={})
    assert fake.name == "fake" and fake.simulated is True

    detected = SA.select_starccm_backend(
        "auto", env={}, detect_fn=lambda **kwargs: {"status": "detected"}
    )
    assert detected.name == "real" and detected.simulated is False
    not_ready = SA.run_starccm(
        {"name": "demo"}, backend="auto", env={},
        detect_fn=lambda **kwargs: {"status": "detected"},
    )
    assert not_ready["status"] == "real_backend_not_implemented"
    assert not_ready["success"] is False and not_ready["simulated"] is False
    assert not_ready["real_solver_invoked"] is False

    with mock.patch.object(SA, "_common_install_bases", return_value=[]):
        with _forbid_external_process():
            detection = SA.detect_starccm(env={"PATH": ""})
    assert detection["status"] == "not_installed"
    assert detection["read_only"] is True
    assert detection["solver_started"] is False
    assert detection["real_execution_ready"] is False

    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "not_created"
        cfg = _cfg(out_dir)
        with _quiet_logs():
            with _forbid_external_process():
                plan = SA.build_dry_run_plan(cfg, output_dir=str(out_dir))
        assert plan["status"] == "planned_dry_run"
        assert plan["executes_solver"] is False
        assert plan["writes_files"] is False
        assert plan["macro"]["generated"] is False
        assert plan["macro"]["api_calls_validated"] is False
        assert all(line.startswith("//") for line in plan["macro"]["preview_lines"])
        assert not out_dir.exists()


def test_knowledge_card_stays_draft_and_docs_describe_p2_offline_limits():
    recipe = (
        ROOT / "knowledge" / "recipes" / "cards"
        / "suboff-added-mass-3d-starccm-pmm.yaml"
    ).read_text(encoding="utf-8")
    assert re.search(r"^status: draft\s*$", recipe, re.M)
    assert "validation_evidence: []" in recipe
    assert "reviewed_by: []" in recipe
    for doc_name in ("STARCCM_2306_ADAPTER_PLAN.md",
                     "STARCCM_2306_ADAPTER_PLAN.en.md",
                     "STARCCM_2306_ADAPTER_PLAN.zh-CN.md"):
        doc_path = ROOT / "docs" / doc_name
        if not doc_path.is_file():
            continue
        text = doc_path.read_text(encoding="utf-8")
        assert "starccm-probe" in text
        assert "P1" in text and "2306" in text
        assert "starccm_macro.py" in text
        assert "starccm_output.py" in text
        assert "P2" in text


if __name__ == "__main__":
    passed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            passed += 1
            print(f"PASS {name}")
    print(f"all {passed} starccm P2 offline tests passed")
