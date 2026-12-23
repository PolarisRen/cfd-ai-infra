"""Independent offline acceptance regression for the Y+ boundary-layer calculator.

Scope: pure-stdlib tests for ``cfdautopipe.boundary_layer_yplus``.  Formulas,
benchmarks, boundary guards, provenance/wording and CLI behaviour are checked
from the module's public contract, not from its private helpers.  No Fluent,
network, CUA or third-party dependency is used.

Run directly (exit status is non-zero on any failure):
    python tests/test_boundary_layer_yplus.py
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import boundary_layer_yplus as B  # noqa: E402

MODULE_PATH = ROOT / "cfdautopipe" / "boundary_layer_yplus.py"
SCRATCH_ROOT = ROOT / "data" / "scratch" / "boundary_layer_qa"

EXPECTED_MODULE_BYTES = 232353
EXPECTED_MODULE_SHA256 = "119c084fe6e047a1503a0007d9908c57ebac7fd54762bf48e110c4b51e3822fc"

BASE = {
    "velocity_m_s": 50.0,
    "characteristic_length_m": 1.0,
    "density_kg_m3": 1.225,
    "dynamic_viscosity_pa_s": 1.8e-5,
    "target_y_plus": 1.0,
}

EXPECTED_CORRELATIONS = [
    "schlichting_local",
    "white_0026",
    "schlichting_gersten_0058",
    "schultz_grunov_0370",
    "laminar_blasius",
]
REFERENCE_YP = [0.5, 1.0, 5.0, 30.0, 50.0, 100.0]

ALLOWED_IMPORTS = {"__future__", "argparse", "copy", "json", "math", "numbers", "sys", "typing"}
BANNED_EXTERNAL_MODULES = (
    "numpy",
    "scipy",
    "pandas",
    "requests",
    "httpx",
    "aiohttp",
    "urllib3",
    "pyfluent",
    "ansys",
)


def _variable(kind: str, re: float) -> float:
    """Independent textbook/implementation correlation evaluation."""
    if kind == "schlichting_local":
        return (2.0 * math.log10(re) - 0.65) ** (-2.3)
    if kind == "white_0026":
        return 0.026 * re ** (-1.0 / 7.0)
    if kind == "schlichting_gersten_0058":
        return 0.058 * re ** (-0.2)
    if kind == "schultz_grunov_0370":
        return 0.370 * (math.log10(re)) ** (-2.584)
    if kind == "laminar_blasius":
        return 0.664 / math.sqrt(re)
    raise ValueError(kind)


def _independent(
    *,
    u: float = 50.0,
    length: float = 1.0,
    rho: float = 1.225,
    mu: float | None = 1.8e-5,
    nu: float | None = None,
    yplus: float = 1.0,
    kind: str = "schlichting_local",
    height_factor: float = 1.0,
) -> dict[str, float]:
    """Recompute the physical chain from first principles with math only."""
    if mu is None:
        assert nu is not None
        mu_eff = rho * nu
        nu_eff = nu
    else:
        mu_eff = mu
        nu_eff = mu / rho
    re = rho * u * length / mu_eff
    cf = _variable(kind, re)
    tau = 0.5 * cf * rho * u * u
    u_tau_momentum = u * math.sqrt(cf / 2.0)
    u_tau_stress = math.sqrt(tau / rho)
    wall = yplus * nu_eff / u_tau_momentum
    return {
        "Re": re,
        "nu": nu_eff,
        "mu": mu_eff,
        "Cf": cf,
        "tau": tau,
        "u_tau": u_tau_momentum,
        "u_tau_stress": u_tau_stress,
        "wall": wall,
        "cell": height_factor * wall,
    }


def _all_strings(obj: object) -> list[str]:
    """Collect every string contained in a nested JSON-like object."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        out: list[str] = []
        for k, v in obj.items():
            out.extend(_all_strings(k))
            out.extend(_all_strings(v))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for v in obj:
            out.extend(_all_strings(v))
        return out
    return []


class _CalculatorCase(unittest.TestCase):
    maxDiff = None

    def assertClose(
        self,
        actual: float,
        expected: float,
        *,
        rel: float = 1e-12,
        abs_tol: float = 0.0,
        msg: str = "",
    ) -> None:
        self.assertIsInstance(actual, (int, float), msg)
        self.assertFalse(isinstance(actual, bool), msg)
        self.assertTrue(math.isfinite(actual), msg or f"non-finite actual={actual!r}")
        tol = max(abs(expected) * rel, abs_tol)
        self.assertLessEqual(
            abs(actual - expected),
            tol,
            msg or f"actual={actual!r} expected={expected!r} tol={tol!r}",
        )

    def assertJsonRoundTrip(self, obj: object) -> None:
        # allow_nan=False is the contract; ensure_ascii restores strings exactly.
        text = json.dumps(obj, ensure_ascii=True, allow_nan=False, sort_keys=True)
        self.assertEqual(json.loads(text), obj)
        text2 = json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True)
        self.assertEqual(json.loads(text2), obj)

    def assertInvalid(self, result: dict, code: str | None = None, field: str | None = None) -> None:
        self.assertEqual(result.get("status"), "invalid_input", result.get("message"))
        self.assertNotIn("results", result)
        self.assertNotIn("layer_estimate", result)
        errors = result.get("errors")
        self.assertIsInstance(errors, list)
        self.assertTrue(errors)
        self.assertEqual(result.get("error_codes"), [e["code"] for e in errors])
        for err in errors:
            self.assertTrue(err.get("message_zh"))
            self.assertTrue(err.get("message_en"))
        if code is not None:
            self.assertIn(code, result["error_codes"])
        if field is not None:
            self.assertIn(field, [e.get("field") for e in errors])
        self.assertJsonRoundTrip(result)

    def assertNeedsInput(self, result: dict, missing: list[str]) -> None:
        self.assertEqual(result.get("status"), "needs_input")
        self.assertNotIn("results", result)
        self.assertEqual(result.get("missing_inputs"), missing)
        requirements = result.get("missing_requirements")
        self.assertIsInstance(requirements, list)
        self.assertEqual([r.get("field") for r in requirements], missing)
        for req in requirements:
            self.assertTrue(req.get("unit"))
            self.assertTrue(req.get("meaning_zh"))
            self.assertTrue(req.get("meaning_en"))
            self.assertIs(req.get("silent_default_applied"), False)
        self.assertJsonRoundTrip(result)

    def assertValidOk(self, result: dict) -> dict:
        self.assertEqual(result.get("status"), "ok")
        self._assertNumericInvariants(result)
        return result["results"]

    def _assertNumericInvariants(self, result: dict) -> None:
        self.assertJsonRoundTrip(result)
        results = result["results"]
        inputs = result["inputs"]
        validity = result["validity"]
        expected_status = "out_of_range" if validity["status"] == "out_of_range" else "ok"
        self.assertEqual(result["status"], expected_status)
        self.assertEqual(inputs["U_inf_m_s"], result["inputs"]["U_inf_m_s"])
        self.assertClose(results["Re"], inputs["rho_kg_m3"] * inputs["U_inf_m_s"] * inputs["L_ref_m"] / results["mu_Pa_s"])
        self.assertClose(results["Cf"], _variable(inputs["correlation"], results["Re"]))
        self.assertClose(results["tau_w_Pa"], 0.5 * results["Cf"] * results["rho_kg_m3"] * inputs["U_inf_m_s"] ** 2)
        self.assertClose(results["u_tau_m_s"], math.sqrt(results["tau_w_Pa"] / results["rho_kg_m3"]))
        self.assertClose(results["u_tau_m_s"], inputs["U_inf_m_s"] * math.sqrt(results["Cf"] / 2.0))
        self.assertClose(results["wall_distance_m"], inputs["target_yplus"] * results["nu_m2_s"] / results["u_tau_m_s"])
        self.assertClose(results["first_cell_height_m"], results["height_factor"] * results["wall_distance_m"])
        self.assertEqual(results["height_factor"], inputs["height_factor"])
        self.assertEqual(validity["correlation_id"], inputs["correlation"])
        self.assertEqual(result["warning_codes"], [w["code"] for w in result["warnings"]])
        for warning in result["warnings"]:
            self.assertIn(warning["severity"], {"info", "warning"})
            self.assertTrue(warning["message_zh"])
            self.assertTrue(warning["message_en"])
            self.assertTrue(warning["code"])

    def assertOutOfRange(self, result: dict, code: str, *, warning_code_same: bool = True) -> dict:
        self.assertEqual(result.get("status"), "out_of_range")
        self.assertEqual(result["validity"]["status"], "out_of_range")
        self.assertIn(code, result["validity"]["out_of_range_reasons"])
        if warning_code_same:
            self.assertIn(code, result["warning_codes"])
        self._assertNumericInvariants(result)
        return result["results"]

    def re_case(self, re_value: float, correlation: str = "schlichting_local", **extra: object) -> dict:
        """Exact-Re helper: rho=mu=1, U=10 keeps the listed thresholds exact."""
        return B.estimate_boundary_layer(
            velocity_m_s=10.0,
            characteristic_length_m=re_value / 10.0,
            density_kg_m3=1.0,
            dynamic_viscosity_pa_s=1.0,
            target_y_plus=1.0,
            correlation=correlation,
            **extra,
        )


class ArtifactAndApiTests(_CalculatorCase):
    def test_module_artifact_hash_and_bytes(self) -> None:
        raw = MODULE_PATH.read_bytes()
        # Compare against canonical LF bytes so a Windows CRLF checkout does
        # not change the hash of the same source file.
        raw = raw.replace(b"\r\n", b"\n")
        self.assertEqual(len(raw), EXPECTED_MODULE_BYTES)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), EXPECTED_MODULE_SHA256)
        text = raw.decode("utf-8")
        self.assertIn("def estimate_boundary_layer", text)

    def test_source_is_pure_stdlib_without_io_network_or_dynamic_execution(self) -> None:
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                self.assertIsNotNone(node.module)
                imported.add(str(node.module).split(".")[0])
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    self.assertNotIn(
                        func.id,
                        {"open", "eval", "exec", "compile", "__import__", "input"},
                        f"disallowed dynamic/IO call at line {node.lineno}",
                    )
        self.assertTrue(imported <= ALLOWED_IMPORTS, f"unexpected imports: {sorted(imported - ALLOWED_IMPORTS)}")
        for mod in imported:
            self.assertNotIn(mod, {"os", "pathlib", "subprocess", "socket", "urllib", "http", "requests", "tempfile", "shutil"})
        for banned in BANNED_EXTERNAL_MODULES:
            self.assertNotIn(banned, imported)
            self.assertFalse(
                any(name == banned or name.startswith(banned + ".") for name in sys.modules),
                f"external module was imported: {banned}",
            )
        self.assertTrue(all(hasattr(B, name) for name in B.__all__))
        for name in (
            "estimate_boundary_layer",
            "y_plus_first_layer",
            "describe_inputs",
            "describe_correlations",
            "suggested_defaults",
            "main",
            "INPUT_GUIDE",
            "CORRELATIONS",
            "REFERENCES",
        ):
            self.assertTrue(hasattr(B, name), name)
            if name not in {"INPUT_GUIDE", "CORRELATIONS", "REFERENCES"}:
                self.assertTrue(callable(getattr(B, name)), name)
        self.assertEqual(B.__all__[:1], ["SCHEMA_VERSION"])

    def test_deterministic_json_roundtrip_and_wrapper_equivalence(self) -> None:
        a = B.estimate_boundary_layer(**BASE)
        b = B.estimate_boundary_layer(**BASE)
        self.assertEqual(a, b)
        self.assertJsonRoundTrip(a)
        self.assertEqual(
            json.dumps(a, ensure_ascii=True, allow_nan=False, sort_keys=True),
            json.dumps(b, ensure_ascii=True, allow_nan=False, sort_keys=True),
        )
        self.assertEqual(
            B.y_plus_first_layer(50.0, 1.0, 1.225, 1.8e-5, 1.0),
            a,
        )
        self.assertEqual(B.y_plus_first_layer(**BASE), a)
        self.assertEqual(
            B.y_plus_first_layer(velocity_m_s=50, characteristic_length_m=1, density_kg_m3=1.225, dynamic_viscosity_pa_s=1.8e-5),
            B.estimate_boundary_layer(velocity_m_s=50, characteristic_length_m=1, density_kg_m3=1.225, dynamic_viscosity_pa_s=1.8e-5),
        )
        for non_result in (
            B.estimate_boundary_layer(velocity_m_s=50),
            B.estimate_boundary_layer(**{**BASE, "correlation": "unknown"}),
        ):
            self.assertJsonRoundTrip(non_result)
        keys = {k.lower() for k in _collect_keys(a)}
        for forbidden in ("uuid", "timestamp", "generated_at", "elapsed_ms", "created_at"):
            self.assertFalse(any(forbidden in k for k in keys), forbidden)

    def test_inputs_not_mutated_and_results_are_fresh(self) -> None:
        notes = ["caller note one", "caller note two"]
        snapshot = list(notes)
        r = B.estimate_boundary_layer(**BASE, assumptions=notes)
        self.assertEqual(notes, snapshot)
        self.assertEqual(r["inputs"]["assumptions"], snapshot)
        self.assertTrue(any("caller note one" in s for s in r["assumptions"]))
        r["inputs"]["assumptions"].append("MUTATED")
        r["assumptions"].append("MUTATED")
        r2 = B.estimate_boundary_layer(**BASE, assumptions=notes)
        self.assertEqual(notes, snapshot)
        self.assertEqual(r2["inputs"]["assumptions"], snapshot)
        self.assertNotIn("MUTATED", r2["inputs"]["assumptions"])
        self.assertNotIn("MUTATED", r2["assumptions"])
        # Tuple inputs are accepted and echoed as an independent list.
        r3 = B.estimate_boundary_layer(**BASE, assumptions=("tuple note",))
        self.assertEqual(r3["inputs"]["assumptions"], ["tuple note"])
        self.assertIn("tuple note", r3["assumptions"][-1])


def _collect_keys(obj: object) -> list[str]:
    if isinstance(obj, dict):
        out = [str(k) for k in obj]
        for v in obj.values():
            out.extend(_collect_keys(v))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for v in obj:
            out.extend(_collect_keys(v))
        return out
    return []


class IndependentPhysicsTests(_CalculatorCase):
    def test_t1_default_benchmark_self_computed(self) -> None:
        r = B.estimate_boundary_layer(**BASE)
        results = self.assertValidOk(r)
        exp = _independent()
        self.assertClose(exp["u_tau"], exp["u_tau_stress"])
        self.assertClose(results["Re"], exp["Re"])
        self.assertClose(results["Re"], 3402777.777777778, rel=1e-12)
        self.assertClose(results["Cf"], exp["Cf"])
        self.assertClose(results["Cf"], 0.003048103968, rel=2e-10)
        self.assertClose(results["tau_w_Pa"], exp["tau"])
        self.assertClose(results["tau_w_Pa"], 4.6674092, rel=2e-9)
        self.assertClose(results["u_tau_m_s"], exp["u_tau"])
        self.assertClose(results["u_tau_m_s"], 1.951955419, rel=2e-9)
        self.assertClose(results["nu_m2_s"], 1.8e-5 / 1.225)
        self.assertClose(results["mu_Pa_s"], 1.8e-5)
        self.assertClose(results["wall_distance_m"], exp["wall"])
        self.assertClose(results["wall_distance_m"], 7.527773127e-6, rel=2e-9)
        self.assertClose(results["wall_distance_mm"], results["wall_distance_m"] * 1e3)
        self.assertClose(results["wall_distance_um"], results["wall_distance_m"] * 1e6)
        self.assertClose(results["first_cell_height_m"], exp["wall"])
        self.assertEqual(results["height_factor"], 1.0)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["validity"]["status"], "within_stated_range")
        self.assertEqual(r["validity"]["regime_detected"], "turbulent")
        self.assertEqual(r["warning_codes"], [])
        self.assertEqual(r["warnings"], [])
        echo = r["inputs"]
        self.assertEqual(echo["correlation"], "schlichting_local")
        self.assertEqual(echo["target_location"], "wall_distance")
        self.assertEqual(echo["growth_ratio"], 1.2)
        self.assertIs(echo["estimate_layers"], False)
        self.assertIsNone(echo["layer_count"])
        self.assertEqual(echo["source"], "unspecified")
        self.assertEqual(echo["U_inf_m_s"], 50.0)
        self.assertEqual(echo["L_ref_m"], 1.0)
        self.assertEqual(echo["rho_kg_m3"], 1.225)
        self.assertEqual(echo["mu_Pa_s"], 1.8e-5)
        self.assertIsNone(echo["nu_input_m2_s"])
        self.assertEqual(echo["target_yplus"], 1.0)
        self.assertIsNone(results["delta_m"])
        self.assertIsNone(results["n_layers"])
        self.assertIs(r["layer_estimate"]["enabled"], False)
        self.assertIsNone(results["layer_stack_basis"])

    def test_t2_cadence_00026_benchmark_and_alias(self) -> None:
        r = B.estimate_boundary_layer(**BASE, correlation="white_0026")
        results = self.assertValidOk(r)
        exp = _independent(kind="white_0026")
        self.assertClose(results["Cf"], exp["Cf"])
        self.assertClose(results["Cf"], 0.003032873273, rel=2e-10)
        self.assertClose(results["wall_distance_m"], exp["wall"])
        self.assertClose(results["wall_distance_m"], 7.546651203e-6, rel=2e-9)
        self.assertClose(results["wall_distance_m"], 7.546651203238826e-6)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["validity"]["status"], "estimate_only_no_stated_range")
        self.assertEqual(r["warning_codes"], ["correlation_reynolds_range_not_declared"])
        self.assertEqual(r["inputs"]["correlation"], "white_0026")
        self.assertEqual(r["provenance"]["correlation_id"], "white_0026")
        alias = B.estimate_boundary_layer(**BASE, correlation="cadence_white_026")
        self.assertValidOk(alias)
        self.assertEqual(alias["results"], results)
        self.assertEqual(alias["inputs"]["correlation"], "white_0026")
        self.assertEqual(alias["inputs"]["correlation_alias_input"], "cadence_white_026")
        self.assertEqual(alias["provenance"]["correlation_alias_used"], "cadence_white_026")
        self.assertEqual(B.CORRELATIONS["white_0026"]["aliases"], ["cadence_white_026"])

    def test_t3_simscale_single_vs_cell_centroid(self) -> None:
        r = B.estimate_boundary_layer(**BASE, correlation="schlichting_gersten_0058")
        results = self.assertValidOk(r)
        exp = _independent(kind="schlichting_gersten_0058")
        self.assertClose(results["Cf"], exp["Cf"])
        self.assertClose(results["wall_distance_m"], exp["wall"])
        self.assertClose(results["wall_distance_m"], 7.765166494e-6, rel=2e-9)
        self.assertClose(results["first_cell_height_m"], results["wall_distance_m"])
        self.assertEqual(results["height_factor"], 1.0)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["validity"]["status"], "estimate_only_no_stated_range")
        self.assertEqual(r["warning_codes"], ["correlation_reynolds_range_not_declared"])
        c = B.estimate_boundary_layer(
            **BASE, correlation="simscale_0058", target_location="cell_centroid"
        )
        rc = self.assertValidOk(c)
        self.assertClose(rc["Cf"], exp["Cf"])
        self.assertClose(rc["wall_distance_m"], results["wall_distance_m"])
        self.assertClose(rc["first_cell_height_m"], 2.0 * results["wall_distance_m"])
        self.assertClose(rc["first_cell_height_m"], 1.553033299e-5, rel=2e-9)
        self.assertEqual(rc["height_factor"], 2.0)
        self.assertEqual(c["inputs"]["correlation"], "schlichting_gersten_0058")
        self.assertEqual(c["inputs"]["correlation_alias_input"], "simscale_0058")
        self.assertEqual(c["inputs"]["target_location"], "cell_centroid")
        self.assertEqual(c["status"], "ok")

    def test_t4_target_yplus_is_linear_and_convention_only_scales_first_cell(self) -> None:
        r1 = B.estimate_boundary_layer(**BASE)
        w1 = r1["results"]["wall_distance_m"]
        for yp, expected_wall in ((30, 2.258331938e-4), (50, 3.763886563e-4)):
            for loc, factor in (("wall_distance", 1.0), ("cell_centroid", 2.0)):
                r = B.estimate_boundary_layer(**{**BASE, "target_y_plus": float(yp)}, target_location=loc)
                res = self.assertValidOk(r)
                exp = _independent(yplus=yp, height_factor=factor)
                self.assertClose(res["Re"], r1["results"]["Re"])
                self.assertClose(res["Cf"], r1["results"]["Cf"])
                self.assertClose(res["u_tau_m_s"], r1["results"]["u_tau_m_s"])
                self.assertClose(res["wall_distance_m"], exp["wall"])
                self.assertClose(res["wall_distance_m"], expected_wall, rel=2e-9)
                self.assertClose(res["wall_distance_m"], yp * w1, rel=1e-12)
                self.assertClose(res["first_cell_height_m"], factor * res["wall_distance_m"])
                self.assertEqual(res["height_factor"], factor)
                if factor == 2.0:
                    self.assertClose(res["wall_distance_m"], yp * w1)
                    self.assertClose(res["first_cell_height_m"], 2.0 * expected_wall, rel=2e-9)
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r1["validity"]["status"], "within_stated_range")

    def test_t5_low_reynolds_turbulent_vs_explicit_laminar(self) -> None:
        r = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 5.0})
        res = self.assertOutOfRange(r, "low_reynolds_turbulent_mismatch")
        exp = _independent(u=5.0)
        self.assertClose(res["Re"], 340277.77777777775)
        self.assertClose(res["Re"], exp["Re"])
        self.assertClose(res["Cf"], exp["Cf"])
        self.assertClose(res["wall_distance_m"], exp["wall"])
        self.assertClose(res["wall_distance_m"], 6.150715755e-5, rel=2e-9)
        self.assertNotIn("very_low_reynolds_number", r["warning_codes"])
        self.assertEqual(r["warning_codes"].count("low_reynolds_turbulent_mismatch"), 1)
        w = next(w for w in r["warnings"] if w["code"] == "low_reynolds_turbulent_mismatch")
        self.assertEqual(w["severity"], "warning")
        self.assertIn("不能作为合格初值", w["message_zh"])
        self.assertIn("not a qualified estimate", w["message_en"])
        self.assertIn("不属于合格初值", r["message"])
        self.assertEqual(r["validity"]["regime_detected"], "laminar")
        # Explicit laminar Blasius local branch is valid below Re=5e5.
        lam = B.estimate_boundary_layer(
            **{**BASE, "velocity_m_s": 5.0}, correlation="laminar_blasius"
        )
        lres = self.assertValidOk(lam)
        lexp = _independent(u=5.0, kind="laminar_blasius")
        self.assertClose(lres["Cf"], lexp["Cf"])
        self.assertClose(lres["Cf"], 0.001138285714, rel=2e-9)
        self.assertClose(lres["Cf"], 0.664 / math.sqrt(lres["Re"]))
        self.assertNotAlmostEqual(lres["Cf"], 1.328 / math.sqrt(lres["Re"]), places=6)
        self.assertClose(lres["wall_distance_m"], lexp["wall"])
        self.assertClose(lres["wall_distance_m"], 1.231844155e-4, rel=2e-9)
        self.assertEqual(lam["status"], "ok")
        self.assertEqual(lam["validity"]["status"], "within_stated_range")
        self.assertEqual(lam["warning_codes"], [])
        self.assertEqual(lam["validity"]["regime_detected"], "laminar")

    def test_t7_high_speed_compressibility_guard_retains_flagged_values(self) -> None:
        r = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 300.0})
        res = self.assertOutOfRange(r, "compressibility_extrapolation")
        exp = _independent(u=300.0)
        self.assertClose(res["Re"], exp["Re"])
        self.assertClose(res["Re"], 20416666.666666668)
        self.assertClose(res["Cf"], exp["Cf"])
        self.assertClose(res["wall_distance_m"], exp["wall"])
        self.assertClose(res["wall_distance_m"], 1.437159e-6, rel=2e-6)
        w = next(w for w in r["warnings"] if w["code"] == "compressibility_extrapolation")
        self.assertEqual(w["severity"], "warning")
        self.assertIn("外推", w["message_zh"])
        self.assertIn("extrapolation", w["message_en"])
        self.assertIn("不属于合格初值", r["message"])
        self.assertTrue(r["validity"]["compressibility_screen"]["triggered"])
        self.assertEqual(r["validity"]["compressibility_screen"]["velocity_threshold_m_s"], 100.0)

    def test_t8_nu_input_matches_mu_and_both_mu_nu_are_rejected(self) -> None:
        r_mu = B.estimate_boundary_layer(**BASE)
        nu_val = 1.8e-5 / 1.225
        r_nu = B.estimate_boundary_layer(
            velocity_m_s=50.0,
            characteristic_length_m=1.0,
            density_kg_m3=1.225,
            target_y_plus=1.0,
            kinematic_viscosity_m2_s=nu_val,
        )
        self.assertEqual(r_nu["status"], "ok")
        self.assertValidOk(r_nu)
        for key in (
            "Re",
            "Cf",
            "tau_w_Pa",
            "u_tau_m_s",
            "wall_distance_m",
            "wall_distance_mm",
            "wall_distance_um",
            "first_cell_height_m",
            "first_cell_height_mm",
            "first_cell_height_um",
            "nu_m2_s",
            "mu_Pa_s",
        ):
            self.assertClose(r_nu["results"][key], r_mu["results"][key], rel=1e-12, msg=key)
        self.assertIsNone(r_nu["inputs"]["mu_Pa_s"])
        self.assertEqual(r_nu["inputs"]["nu_input_m2_s"], nu_val)
        self.assertClose(r_nu["results"]["mu_Pa_s"], 1.8e-5, rel=1e-12)
        self.assertClose(r_nu["results"]["nu_m2_s"], nu_val, rel=1e-12)
        # Both provided: never silently choose one, whether consistent or not.
        for nu_in, phrase_zh, phrase_en in (
            (nu_val, "一致", "consistent"),
            (2.0e-5, "不一致", "inconsistent"),
        ):
            both = B.estimate_boundary_layer(
                **BASE,
                kinematic_viscosity_m2_s=nu_in,
            )
            self.assertInvalid(both, "conflicting_viscosity_inputs", "dynamic_viscosity_pa_s")
            msg_zh = both["errors"][0]["message_zh"]
            msg_en = both["errors"][0]["message_en"]
            self.assertIn("互斥", msg_zh)
            self.assertIn(phrase_zh, msg_zh)
            self.assertIn("mutually exclusive", msg_en)
            self.assertIn(phrase_en, msg_en)
        # nu branch still requires density.
        missing_rho = B.estimate_boundary_layer(
            velocity_m_s=50.0,
            characteristic_length_m=1.0,
            target_y_plus=1.0,
            kinematic_viscosity_m2_s=nu_val,
        )
        self.assertNeedsInput(missing_rho, ["density_kg_m3"])

    def test_correlation_matrix_and_sensitivity_block(self) -> None:
        base = B.estimate_boundary_layer(**BASE)
        sens = base["sensitivity"]
        self.assertJsonRoundTrip(sens)
        self.assertEqual([row["correlation"] for row in sens["rows"]], EXPECTED_CORRELATIONS)
        self.assertEqual(sens["selected_correlation"], "schlichting_local")
        self.assertClose(sens["selected_wall_distance_m"], base["results"]["wall_distance_m"])
        self.assertEqual(sens["height_factor"], 1.0)
        re = base["results"]["Re"]
        nu_eff = base["results"]["nu_m2_s"]
        available_walls = []
        for cid, row in zip(EXPECTED_CORRELATIONS, sens["rows"]):
            r = B.estimate_boundary_layer(**BASE, correlation=cid)
            if cid == "laminar_blasius":
                self.assertOutOfRange(r, "laminar_correlation_out_of_range")
            else:
                self.assertEqual(r["status"], "ok")
                self.assertValidOk(r)
            res = r["results"]
            exp = _independent(kind=cid)
            self.assertClose(res["Cf"], _variable(cid, re), rel=1e-12)
            self.assertClose(res["Cf"], exp["Cf"])
            self.assertClose(res["wall_distance_m"], exp["wall"])
            self.assertTrue(row["available"])
            self.assertEqual(row["formula"], B.CORRELATIONS[cid]["formula"])
            self.assertEqual(row["assumed_flow_regime"], B.CORRELATIONS[cid]["assumed_regime"])
            self.assertClose(row["Cf"], res["Cf"])
            self.assertClose(row["u_tau_m_s"], res["u_tau_m_s"])
            self.assertClose(row["wall_distance_m"], res["wall_distance_m"])
            self.assertClose(row["wall_distance_um"], res["wall_distance_m"] * 1e6)
            self.assertClose(row["first_cell_height_m"], res["first_cell_height_m"])
            self.assertClose(row["first_cell_height_um"], res["first_cell_height_um"])
            self.assertClose(
                row["relative_to_selected_pct"],
                (res["wall_distance_m"] / base["results"]["wall_distance_m"] - 1.0) * 100.0,
                rel=1e-10,
                abs_tol=1e-12,
            )
            if cid == "schlichting_local":
                self.assertClose(row["relative_to_selected_pct"], 0.0, abs_tol=1e-12)
                self.assertTrue(row["consistent_with_reynolds_regime"])
            elif cid == "laminar_blasius":
                self.assertFalse(row["consistent_with_reynolds_regime"])
                self.assertIn("仅供公式对照", row["note_zh"])
                self.assertIn("comparison only", row["note_en"])
            else:
                self.assertTrue(row["consistent_with_reynolds_regime"])
            available_walls.append(row["wall_distance_um"])
            # Independent reconstruction from the same Re/nu/target y+.
            u_tau = 50.0 * math.sqrt(row["Cf"] / 2.0)
            wall = 1.0 * nu_eff / u_tau
            self.assertClose(row["u_tau_m_s"], u_tau)
            self.assertClose(row["wall_distance_m"], wall)
        self.assertClose(sens["wall_distance_range_um"], min(available_walls))
        self.assertIn("not a true error", sens["qualifier_en"])
        self.assertIn("不是真实误差", sens["qualifier_zh"])
        # Centroid convention doubles first-cell heights but never the sensitivity wall range.
        cent = B.estimate_boundary_layer(**BASE, target_location="cell_centroid")
        cs = cent["sensitivity"]
        self.assertEqual(cs["height_factor"], 2.0)
        self.assertClose(cs["selected_wall_distance_m"], cent["results"]["wall_distance_m"])
        self.assertClose(cs["wall_distance_range_um"], sens["wall_distance_range_um"])
        for row_1x, row_2x in zip(sens["rows"], cs["rows"]):
            self.assertClose(row_2x["wall_distance_m"], row_1x["wall_distance_m"])
            self.assertClose(row_2x["wall_distance_um"], row_1x["wall_distance_um"])
            self.assertClose(row_2x["Cf"], row_1x["Cf"])
            self.assertClose(row_2x["u_tau_m_s"], row_1x["u_tau_m_s"])
            self.assertClose(row_2x["first_cell_height_m"], 2.0 * row_1x["wall_distance_m"])
            self.assertClose(row_2x["first_cell_height_um"], 2.0 * row_1x["wall_distance_um"])

    def test_reference_yplus_table_is_independent_of_selected_yplus_and_scaled_by_height_factor(self) -> None:
        r = B.estimate_boundary_layer(**{**BASE, "target_y_plus": 30.0})
        table = r["reference_y_plus_table"]
        self.assertJsonRoundTrip(table)
        self.assertEqual([row["target_y_plus"] for row in table["rows"]], REFERENCE_YP)
        nu_eff = r["results"]["nu_m2_s"]
        u_tau = r["results"]["u_tau_m_s"]
        for row in table["rows"]:
            self.assertTrue(row["available"])
            wall = row["target_y_plus"] * nu_eff / u_tau
            self.assertClose(row["wall_distance_m"], wall)
            self.assertClose(row["wall_distance_mm"], wall * 1e3)
            self.assertClose(row["wall_distance_um"], wall * 1e6)
            self.assertClose(row["first_cell_height_m"], wall)
            self.assertClose(row["first_cell_height_mm"], wall * 1e3)
            self.assertClose(row["first_cell_height_um"], wall * 1e6)
        self.assertEqual(table["height_factor"], 1.0)
        self.assertIn("不代替直接计算/实际 y+ 验证", table["qualifier"])
        self.assertIn("由用户/模型确认", table["qualifier"])
        self.assertIn("verification of actual y+", table["qualifier_en"])
        self.assertIn("user/model", table["qualifier"].replace("用户/模型", "user/model"))
        # Changing selected y+ leaves the reference table unchanged.
        r1 = B.estimate_boundary_layer(**{**BASE, "target_y_plus": 1.0})
        self.assertEqual(r["reference_y_plus_table"], r1["reference_y_plus_table"])
        c = B.estimate_boundary_layer(**BASE, target_location="cell_centroid")
        ct = c["reference_y_plus_table"]
        self.assertEqual(ct["height_factor"], 2.0)
        for row_1x, row_2x in zip(table["rows"], ct["rows"]):
            self.assertClose(row_2x["wall_distance_m"], row_1x["wall_distance_m"])
            self.assertClose(row_2x["wall_distance_um"], row_1x["wall_distance_um"])
            self.assertClose(row_2x["first_cell_height_m"], 2.0 * row_1x["wall_distance_m"])
            self.assertClose(row_2x["first_cell_height_um"], 2.0 * row_1x["wall_distance_um"])
            self.assertClose(row_2x["first_cell_height_mm"], row_2x["first_cell_height_m"] * 1e3)

    def test_cchihin_heuristic_self_computed_and_single_y1_basis(self) -> None:
        r = B.estimate_boundary_layer(**BASE, estimate_layers=True)
        res = self.assertValidOk(r)
        le = r["layer_estimate"]
        exp = _independent()
        y1 = exp["wall"]
        g = 1.2
        delta = 0.37 * 1.0 / exp["Re"] ** 0.2
        n_cont = math.log(delta * (g - 1.0) / y1 + 1.0) / math.log(g)
        n = math.ceil(n_cont)
        total = y1 * (g**n - 1.0) / (g - 1.0)
        last = y1 * g ** (n - 1)
        self.assertClose(res["delta_m"], delta)
        self.assertClose(res["delta_m"], 0.01827405831541031)
        self.assertClose(le["delta_m"], delta)
        self.assertClose(res["delta_mm"], delta * 1e3)
        self.assertClose(res["delta_um"], delta * 1e6)
        self.assertClose(le["n_cont"], n_cont)
        self.assertClose(le["n_cont"], 33.93596597482763)
        self.assertEqual(res["n_layers"], 34)
        self.assertEqual(res["n_layers_estimate"], 34)
        self.assertEqual(le["n_layers"], 34)
        self.assertEqual(le["n_layers_estimate"], 34)
        self.assertClose(res["total_stack_height_m"], total)
        self.assertClose(res["total_stack_height_mm"], 18.489096227258393, rel=1e-11)
        self.assertClose(le["total_stack_height_m"], total)
        self.assertClose(res["last_layer_height_m"], last)
        self.assertClose(le["last_layer_height_m"], last)
        self.assertClose(res["stack_coverage_ratio"], total / delta)
        self.assertClose(le["stack_coverage_ratio"], total / delta)
        self.assertIs(res["stack_covers_delta_estimate"], True)
        self.assertIs(le["covers_delta_estimate"], True)
        self.assertGreaterEqual(total, delta)
        self.assertEqual(res["layer_stack_basis"], "wall_distance_m")
        self.assertEqual(le["stack_basis"], "wall_distance_m")
        self.assertEqual(le["mode"], "cchihin_heuristic")
        self.assertIs(le["enabled"], True)
        self.assertIn("wall_distance_m", le["stack_basis_note_zh"])
        self.assertIn("never", le["stack_basis_note_en"])
        self.assertIn("not a standard", le["note_en"])
        self.assertEqual(r["warning_codes"], [])
        # The double centroid height must not leak into stack geometry.
        c = B.estimate_boundary_layer(
            **BASE, estimate_layers=True, target_location="cell_centroid"
        )
        cres = self.assertValidOk(c)
        cle = c["layer_estimate"]
        self.assertClose(cres["wall_distance_m"], y1)
        self.assertClose(cres["first_cell_height_m"], 2.0 * y1)
        self.assertEqual(cres["height_factor"], 2.0)
        for key in (
            "delta_m",
            "n_layers",
            "n_layers_estimate",
            "total_stack_height_m",
            "last_layer_height_m",
            "stack_coverage_ratio",
        ):
            self.assertClose(cres[key], res[key], msg=key)
        self.assertClose(cle["n_cont"], n_cont)
        self.assertEqual(cres["layer_stack_basis"], "wall_distance_m")
        self.assertEqual(cle["stack_basis"], "wall_distance_m")
        self.assertClose(cres["total_stack_height_m"], total)
        self.assertNotAlmostEqual(cres["total_stack_height_m"], 2.0 * total, places=7)

    def test_explicit_layer_count_self_computed_and_single_basis_with_centroid(self) -> None:
        r = B.estimate_boundary_layer(**BASE, layer_count=10)
        res = self.assertValidOk(r)
        le = r["layer_estimate"]
        exp = _independent()
        y1 = exp["wall"]
        g = 1.2
        n = 10
        delta = 0.37 / exp["Re"] ** 0.2
        total = y1 * (g**n - 1.0) / (g - 1.0)
        last = y1 * g ** (n - 1)
        self.assertClose(res["total_stack_height_m"], total)
        self.assertClose(res["total_stack_height_m"], 0.0001954110696104001)
        self.assertClose(res["total_stack_height_mm"], total * 1e3)
        self.assertClose(res["total_stack_height_mm"], 0.1954110696104, rel=1e-10)
        self.assertClose(res["last_layer_height_m"], last)
        self.assertClose(res["last_layer_height_m"], 3.8841655874084105e-5)
        self.assertClose(res["delta_m"], delta)
        self.assertClose(res["delta_mm"], 18.27405831541031, rel=1e-11)
        self.assertClose(res["stack_coverage_ratio"], total / delta)
        self.assertLess(res["stack_coverage_ratio"], 1.0)
        self.assertIs(res["stack_covers_delta_estimate"], False)
        self.assertEqual(res["n_layers"], 10)
        self.assertIsNone(res["n_layers_estimate"])
        self.assertEqual(le["mode"], "explicit_layer_count")
        self.assertIsNone(le["n_cont"])
        self.assertEqual(le["n_layers"], 10)
        self.assertIsNone(le["n_layers_estimate"])
        self.assertIs(le["covers_delta_estimate"], False)
        self.assertEqual(res["layer_stack_basis"], "wall_distance_m")
        self.assertEqual(le["stack_basis"], "wall_distance_m")
        self.assertIn("prism_stack_below_delta_estimate", r["warning_codes"])
        w = next(w for w in r["warnings"] if w["code"] == "prism_stack_below_delta_estimate")
        self.assertEqual(w["severity"], "warning")
        self.assertIn("单倍 wall_distance_m", w["message_zh"])
        self.assertIn("single wall_distance_m", w["message_en"])
        # Centroid mode: wall/first-cell differ by x2; stack geometry stays on single y1.
        c = B.estimate_boundary_layer(**BASE, layer_count=10, target_location="cell_centroid")
        cres = self.assertValidOk(c)
        cle = c["layer_estimate"]
        self.assertClose(cres["wall_distance_m"], y1)
        self.assertClose(cres["first_cell_height_m"], 2.0 * y1)
        self.assertEqual(cres["height_factor"], 2.0)
        for key in (
            "delta_m",
            "n_layers",
            "total_stack_height_m",
            "total_stack_height_mm",
            "last_layer_height_m",
            "stack_coverage_ratio",
        ):
            self.assertClose(cres[key], res[key], msg=key)
            self.assertClose(cle[key], le[key], msg=key)
        self.assertClose(cres["total_stack_height_m"], total)
        self.assertNotAlmostEqual(cres["total_stack_height_m"], total * 2.0, places=6)
        self.assertEqual(cres["layer_stack_basis"], "wall_distance_m")
        self.assertEqual(cle["stack_basis"], "wall_distance_m")
        self.assertIn("prism_stack_below_delta_estimate", c["warning_codes"])
        # Explicit layer_count with laminar correlation is allowed, with laminar delta.
        lam = B.estimate_boundary_layer(
            **{**BASE, "velocity_m_s": 5.0},
            correlation="laminar_blasius",
            layer_count=10,
        )
        lres = self.assertValidOk(lam)
        lexp = _independent(u=5.0, kind="laminar_blasius")
        ly1 = lexp["wall"]
        ldelta = 5.0 * 1.0 / math.sqrt(lexp["Re"])
        ltotal = ly1 * (g**10 - 1.0) / (g - 1.0)
        self.assertClose(lres["delta_m"], ldelta)
        self.assertClose(lres["total_stack_height_m"], ltotal)
        self.assertIn("Blasius", lam["layer_estimate"]["delta_formula"])
        self.assertTrue(
            "层流" in lam["layer_estimate"]["delta_source"]
            or "laminar" in lam["layer_estimate"]["delta_source"].lower()
        )
        self.assertIn("prism_stack_below_delta_estimate", lam["warning_codes"])
        self.assertEqual(lam["layer_estimate"]["mode"], "explicit_layer_count")
        # Heuristic differs: not allowed with laminar.
        bad = B.estimate_boundary_layer(
            **BASE, correlation="laminar_blasius", estimate_layers=True
        )
        self.assertInvalid(bad, "heuristic_requires_turbulent_correlation", "estimate_layers")

    def test_layer_count_1_and_500_valid_and_invalid_counts(self) -> None:
        exp = _independent()
        y1 = exp["wall"]
        r1 = B.estimate_boundary_layer(**BASE, layer_count=1)
        res1 = self.assertValidOk(r1)
        self.assertEqual(res1["n_layers"], 1)
        self.assertClose(res1["total_stack_height_m"], y1)
        self.assertClose(res1["last_layer_height_m"], y1)
        self.assertIs(res1["stack_covers_delta_estimate"], False)
        self.assertIn("prism_stack_below_delta_estimate", r1["warning_codes"])
        r500 = B.estimate_boundary_layer(**BASE, layer_count=500)
        res500 = self.assertValidOk(r500)
        total500 = y1 * (1.2**500 - 1.0) / 0.2
        last500 = y1 * 1.2**499
        self.assertEqual(res500["n_layers"], 500)
        self.assertIsNone(res500["n_layers_estimate"])
        self.assertClose(res500["total_stack_height_m"], total500, rel=1e-10)
        self.assertClose(res500["last_layer_height_m"], last500, rel=1e-10)
        self.assertIs(res500["stack_covers_delta_estimate"], True)
        self.assertIn("large_layer_count", r500["warning_codes"])
        w = next(w for w in r500["warnings"] if w["code"] == "large_layer_count")
        self.assertEqual(w["severity"], "info")
        self.assertNotIn("prism_stack_below_delta_estimate", r500["warning_codes"])
        for bad_count in (0, 501, -1, 10.0, True, False, "10", [], 10**30):
            r = B.estimate_boundary_layer(**BASE, layer_count=bad_count)
            self.assertInvalid(r, field="layer_count")
        for bad_count in (0, 501, -1):
            self.assertInvalid(
                B.estimate_boundary_layer(**BASE, layer_count=bad_count),
                "layer_count_out_of_range",
                "layer_count",
            )
        for bad_count in (10.0, True, False, "10", []):
            self.assertInvalid(
                B.estimate_boundary_layer(**BASE, layer_count=bad_count),
                "must_be_positive_integer",
                "layer_count",
            )
        mutual = B.estimate_boundary_layer(**BASE, estimate_layers=True, layer_count=10)
        self.assertInvalid(mutual, "mutually_exclusive_with_estimate_layers", "layer_count")
        for bad_flag in (1, 0, "true", "false", None, []):
            self.assertInvalid(
                B.estimate_boundary_layer(**BASE, estimate_layers=bad_flag),
                "must_be_bool",
                "estimate_layers",
            )

    def test_growth_ratio_hard_limits_warning_thresholds_and_types(self) -> None:
        def growth(g: object) -> dict:
            return B.estimate_boundary_layer(**{**BASE, "growth_ratio": g})

        base_res = B.estimate_boundary_layer(**BASE)["results"]
        # Exactly 1.0 invalid; just above 1.0 valid with slow-growth info.
        g_bad = growth(1.0)
        self.assertInvalid(g_bad, "growth_ratio_out_of_range", "growth_ratio")
        for g, expected_code, severity in (
            (1.0000001, "growth_ratio_close_to_one", "info"),
            (1.049999, "growth_ratio_close_to_one", "info"),
            (1.05, None, None),
            (1.3, None, None),
            (1.3000001, "growth_ratio_above_1p3", "warning"),
            (1.5, "growth_ratio_above_1p3", "warning"),
        ):
            r = growth(g)
            res = self.assertValidOk(r)
            self.assertClose(res["wall_distance_m"], base_res["wall_distance_m"])
            self.assertEqual(r["inputs"]["growth_ratio"], g)
            if expected_code is None:
                self.assertNotIn("growth_ratio_close_to_one", r["warning_codes"])
                self.assertNotIn("growth_ratio_above_1p3", r["warning_codes"])
                self.assertEqual(r["warnings"], [])
            else:
                self.assertIn(expected_code, r["warning_codes"])
                w = next(w for w in r["warnings"] if w["code"] == expected_code)
                self.assertEqual(w["severity"], severity)
        for g in (0.0, 0.9, -1.0, 1.5000001, 1.51, 2.0, float("nan"), float("inf"), -float("inf"), True, False, "1.2", None, []):
            with self.subTest(g=g):
                r = growth(g)
                self.assertInvalid(r, field="growth_ratio")
                self.assertIn(
                    r["error_codes"][0],
                    {"growth_ratio_out_of_range", "must_be_finite_real"},
                )
                self.assertNotIn("results", r)
        # Growth validation remains active when layers are disabled (default).
        self.assertIs(base_res["n_layers"], None)

    def test_layer_heuristic_at_growth_boundaries_self_computed(self) -> None:
        exp = _independent()
        y1 = exp["wall"]
        delta = 0.37 / exp["Re"] ** 0.2
        for g, expected_code, severity in (
            (1.5, "growth_ratio_above_1p3", "warning"),
            (1.049999, "growth_ratio_close_to_one", "info"),
        ):
            r = B.estimate_boundary_layer(**BASE, estimate_layers=True, growth_ratio=g)
            res = self.assertValidOk(r)
            le = r["layer_estimate"]
            n_cont = math.log(delta * (g - 1.0) / y1 + 1.0) / math.log(g)
            n = math.ceil(n_cont)
            total = y1 * (g**n - 1.0) / (g - 1.0)
            last = y1 * g ** (n - 1)
            self.assertClose(le["n_cont"], n_cont)
            self.assertEqual(res["n_layers"], n)
            self.assertEqual(res["n_layers_estimate"], n)
            self.assertClose(res["total_stack_height_m"], total, rel=1e-10)
            self.assertClose(res["last_layer_height_m"], last, rel=1e-10)
            self.assertClose(res["stack_coverage_ratio"], total / delta)
            self.assertIs(res["stack_covers_delta_estimate"], total >= delta)
            self.assertIn(expected_code, r["warning_codes"])
            w = next(w for w in r["warnings"] if w["code"] == expected_code)
            self.assertEqual(w["severity"], severity)

    def test_reynolds_threshold_boundaries_all_correlations(self) -> None:
        # Below 1e4: very-low warning for both branches; turbulent mismatch additionally.
        for re_value in (9999.0,):
            r = self.re_case(re_value)
            self.assertOutOfRange(r, "very_low_reynolds_number")
            self.assertIn("low_reynolds_turbulent_mismatch", r["warning_codes"])
            w = next(w for w in r["warnings"] if w["code"] == "very_low_reynolds_number")
            self.assertEqual(w["severity"], "warning")
            lam = self.re_case(re_value, "laminar_blasius")
            self.assertOutOfRange(lam, "very_low_reynolds_number")
            self.assertNotIn("low_reynolds_turbulent_mismatch", lam["warning_codes"])
        # Exactly 1e4: laminar becomes valid; turbulent still below 5e5.
        r = self.re_case(10000.0)
        self.assertOutOfRange(r, "low_reynolds_turbulent_mismatch")
        self.assertNotIn("very_low_reynolds_number", r["warning_codes"])
        lam = self.re_case(10000.0, "laminar_blasius")
        self.assertValidOk(lam)
        self.assertEqual(lam["validity"]["status"], "within_stated_range")
        self.assertEqual(lam["warning_codes"], [])
        # 5e5: turbulent enters cautionary transitional; laminar becomes out_of_range.
        r = self.re_case(499999.0)
        self.assertOutOfRange(r, "low_reynolds_turbulent_mismatch")
        r = self.re_case(500000.0)
        res = self.assertValidOk(r)
        self.assertClose(res["Re"], 500000.0)
        self.assertEqual(r["validity"]["status"], "caution_transitional")
        self.assertEqual(r["validity"]["regime_detected"], "transitional")
        self.assertIn("transitional_regime_sensitivity", r["warning_codes"])
        self.assertNotIn("out_of_range", r["status"])
        lam = self.re_case(500000.0, "laminar_blasius")
        self.assertOutOfRange(lam, "transitional_regime_laminar_mismatch", warning_code_same=False)
        self.assertIn("transitional_regime_sensitivity", lam["warning_codes"])
        # 1e6: fully turbulent for default; laminar now out_of_range.
        r = self.re_case(999999.0)
        self.assertValidOk(r)
        self.assertEqual(r["validity"]["status"], "caution_transitional")
        r = self.re_case(1000000.0)
        res = self.assertValidOk(r)
        self.assertClose(res["Re"], 1000000.0)
        self.assertEqual(r["validity"]["status"], "within_stated_range")
        self.assertEqual(r["validity"]["regime_detected"], "turbulent")
        self.assertNotIn("transitional_regime_sensitivity", r["warning_codes"])
        lam = self.re_case(1000000.0, "laminar_blasius")
        self.assertOutOfRange(lam, "laminar_correlation_out_of_range")
        self.assertNotIn("transitional_regime_sensitivity", lam["warning_codes"])
        # 1e9: default Schlichting out_of_range; just below remains within range.
        r = self.re_case(999999999.0)
        self.assertValidOk(r)
        self.assertEqual(r["validity"]["status"], "within_stated_range")
        self.assertNotIn("schlichting_re_above_1e9", r["warning_codes"])
        r = self.re_case(1000000000.0)
        res = self.assertOutOfRange(r, "schlichting_re_above_1e9")
        self.assertClose(res["Re"], 1000000000.0)
        lam = self.re_case(1000000000.0, "laminar_blasius")
        self.assertOutOfRange(lam, "laminar_correlation_out_of_range")
        # Other undeclared-range formulas at high Re.
        for cid in ("white_0026", "schlichting_gersten_0058", "schultz_grunov_0370"):
            r = self.re_case(1000000.0, cid)
            res = self.assertValidOk(r)
            self.assertEqual(r["validity"]["status"], "estimate_only_no_stated_range")
            self.assertEqual(r["warning_codes"], ["correlation_reynolds_range_not_declared"])
            r = self.re_case(500000.0, cid)
            self.assertValidOk(r)
            self.assertEqual(r["validity"]["status"], "caution_transitional")
            self.assertIn("correlation_reynolds_range_not_declared", r["warning_codes"])
            self.assertIn("transitional_regime_sensitivity", r["warning_codes"])
            r = self.re_case(400000.0, cid)
            self.assertOutOfRange(r, "low_reynolds_turbulent_mismatch")
            self.assertIn("correlation_reynolds_range_not_declared", r["warning_codes"])
            r = self.re_case(1000000000.0, cid)
            self.assertValidOk(r)
            self.assertEqual(r["status"], "ok")
            self.assertEqual(r["validity"]["status"], "estimate_only_no_stated_range")
            self.assertEqual(r["warning_codes"], ["correlation_reynolds_range_not_declared"])
            r = self.re_case(1000000001.0, cid)
            self.assertValidOk(r)
            self.assertEqual(r["status"], "ok")
            self.assertEqual(r["validity"]["status"], "estimate_only_no_stated_range")
            self.assertIn("correlation_reynolds_range_not_declared", r["warning_codes"])
            self.assertIn("high_reynolds_extrapolation", r["warning_codes"])

    def test_speed_and_density_screen_boundaries(self) -> None:
        r100 = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 100.0})
        self.assertValidOk(r100)
        self.assertEqual(r100["status"], "ok")
        self.assertNotIn("compressibility_extrapolation", r100["warning_codes"])
        self.assertFalse(r100["validity"]["compressibility_screen"]["triggered"])
        r101 = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 100.1})
        self.assertOutOfRange(r101, "compressibility_extrapolation")
        self.assertTrue(r101["validity"]["compressibility_screen"]["triggered"])
        # Density screen is strict: >100 or <0.01 warns; exact endpoints do not.
        for rho, length, should_warn in (
            (0.01, 1.0e7, False),
            (0.0099, 1.0e7, True),
            (100.0, 1.0e3, False),
            (100.1, 1.0e3, True),
        ):
            r = B.estimate_boundary_layer(
                velocity_m_s=10.0,
                characteristic_length_m=length,
                density_kg_m3=rho,
                dynamic_viscosity_pa_s=1.0,
                target_y_plus=1.0,
            )
            self.assertValidOk(r)
            self.assertEqual(r["status"], "ok")
            if should_warn:
                self.assertIn("density_property_range_check", r["warning_codes"])
                w = next(w for w in r["warnings"] if w["code"] == "density_property_range_check")
                self.assertEqual(w["severity"], "warning")
            else:
                self.assertNotIn("density_property_range_check", r["warning_codes"])

    def test_missing_inputs_never_defaulted(self) -> None:
        for field in (
            "velocity_m_s",
            "characteristic_length_m",
            "density_kg_m3",
            "dynamic_viscosity_pa_s",
            "target_y_plus",
        ):
            kw = dict(BASE)
            kw.pop(field)
            r = B.estimate_boundary_layer(**kw)
            self.assertNeedsInput(r, [field])
            if field == "target_y_plus":
                req = r["missing_requirements"][0]
                self.assertTrue(req["user_confirmation_required"])
                self.assertIn("target_levels", req)
                self.assertIn("不会静默", r["message"])
                self.assertIn("典型空气物性仅在 suggested_defaults", r["suggestion_note"])
            # Explicit None is also missing, never an implicit default.
            r_none = B.estimate_boundary_layer(**{**BASE, field: None})
            self.assertNeedsInput(r_none, [field])
        # Both viscosity forms omitted: asks for the dynamic-viscosity field.
        kw = dict(BASE)
        kw.pop("dynamic_viscosity_pa_s")
        r = B.estimate_boundary_layer(**kw)
        self.assertNeedsInput(r, ["dynamic_viscosity_pa_s"])
        self.assertEqual(
            r["missing_requirements"][0]["alternative_field"],
            "kinematic_viscosity_m2_s",
        )
        # Multiple missing fields are reported together in canonical order.
        r = B.estimate_boundary_layer()
        self.assertNeedsInput(
            r,
            [
                "velocity_m_s",
                "characteristic_length_m",
                "density_kg_m3",
                "dynamic_viscosity_pa_s",
                "target_y_plus",
            ],
        )

    def test_invalid_numeric_values_types_and_enum_errors_do_not_raise(self) -> None:
        for field in (
            "velocity_m_s",
            "characteristic_length_m",
            "density_kg_m3",
            "dynamic_viscosity_pa_s",
            "target_y_plus",
        ):
            for bad in (float("nan"), float("inf"), -float("inf"), "50", True, False, [], {}, -1.0, 0.0):
                with self.subTest(field=field, bad=bad):
                    r = B.estimate_boundary_layer(**{**BASE, field: bad})
                    self.assertInvalid(r, field=field)
                    expected = (
                        "must_be_positive"
                        if isinstance(bad, (int, float))
                        and not isinstance(bad, bool)
                        and math.isfinite(bad)
                        and bad <= 0
                        else "must_be_finite_real"
                    )
                    self.assertIn(expected, r["error_codes"])
        # Kinematic branch has the same strict finite-real/positive checks.
        for bad in (float("nan"), float("inf"), "1.5e-5", True, -1.0, 0.0):
            kw = dict(BASE)
            kw.pop("dynamic_viscosity_pa_s")
            kw["kinematic_viscosity_m2_s"] = bad
            r = B.estimate_boundary_layer(**kw)
            self.assertInvalid(r, field="kinematic_viscosity_m2_s")
        # Unknown correlation / non-string correlation.
        for bad in ("unknown_correlation", "SCHLICHTING_LOCAL", "", 123, True, None):
            r = B.estimate_boundary_layer(**{**BASE, "correlation": bad})
            self.assertInvalid(r, field="correlation")
        self.assertInvalid(
            B.estimate_boundary_layer(**{**BASE, "correlation": "unknown"}),
            "unknown_correlation",
            "correlation",
        )
        # Source enum and assumptions metadata.
        for bad in ("user", "confirmed", "assumed", True, 1, []):
            r = B.estimate_boundary_layer(**{**BASE, "source": bad})
            self.assertInvalid(r, "invalid_source", "source")
        for bad in (123, ["ok", 1], {"note": "x"}):
            r = B.estimate_boundary_layer(**{**BASE, "assumptions": bad})
            self.assertInvalid(r, "invalid_assumptions", "assumptions")
        for bad in (float("nan"), float("inf"), "1.2", True):
            r = B.estimate_boundary_layer(**{**BASE, "growth_ratio": bad})
            self.assertInvalid(r, field="growth_ratio")

    def test_location_convention_and_alias_semantics(self) -> None:
        base = B.estimate_boundary_layer(**BASE)
        alias_tl = B.estimate_boundary_layer(**BASE, target_location="cell_center_first_layer")
        conv_cc = B.estimate_boundary_layer(**BASE, convention="cell_center_first_layer")
        conv_c = B.estimate_boundary_layer(**BASE, convention="cell_centroid")
        cent = B.estimate_boundary_layer(**BASE, target_location="cell_centroid")
        self.assertValidOk(alias_tl)
        self.assertValidOk(conv_cc)
        for r in (alias_tl, conv_cc, conv_c, cent):
            self.assertEqual(r["results"]["height_factor"], 2.0)
            self.assertEqual(r["inputs"]["target_location"], "cell_centroid")
            self.assertClose(r["results"]["first_cell_height_m"], 2.0 * base["results"]["wall_distance_m"])
            self.assertClose(r["results"]["wall_distance_m"], base["results"]["wall_distance_m"])
        self.assertEqual(alias_tl["results"], cent["results"])
        self.assertEqual(conv_cc["results"], cent["results"])
        self.assertEqual(conv_c["results"], cent["results"])
        conv_w = B.estimate_boundary_layer(**BASE, convention="wall_distance")
        self.assertEqual(conv_w["results"], base["results"])
        self.assertEqual(conv_w["inputs"]["height_factor"], 1.0)
        # Matching conventions are accepted.
        ok_match = B.estimate_boundary_layer(
            **BASE, target_location="cell_centroid", convention="cell_center_first_layer"
        )
        self.assertEqual(ok_match["results"], cent["results"])
        # Conflicts and unknown conventions are invalid_input, never silently resolved.
        for tl, conv in (
            ("wall_distance", "cell_centroid"),
            ("wall_distance", "cell_center_first_layer"),
            ("cell_centroid", "wall_distance"),
            ("cell_center_first_layer", "wall_distance"),
        ):
            r = B.estimate_boundary_layer(**BASE, target_location=tl, convention=conv)
            self.assertInvalid(r, "conflicting_location_convention", "convention")
        for bad in ("wall", "cell", "", 2, True, None):
            r = B.estimate_boundary_layer(**BASE, target_location=bad)
            self.assertInvalid(r, "invalid_target_location", "target_location")
        for bad in ("wall", "cell", "", 2, True):
            r = B.estimate_boundary_layer(**BASE, convention=bad)
            self.assertInvalid(r, "invalid_convention", "convention")

    def test_source_three_states_and_provenance(self) -> None:
        unspecified = B.estimate_boundary_layer(**BASE)
        self.assertEqual(unspecified["inputs"]["source"], "unspecified")
        prov = unspecified["provenance"]
        self.assertEqual(prov["input_source"], "unspecified")
        self.assertIs(prov["user_confirmed"], False)
        self.assertIn("未声明", prov["confirmation_note"])
        self.assertNotIn("assumed_default_not_user_confirmed", unspecified["warning_codes"])
        self.assertTrue(any("未声明用户确认来源" in s and "不得自动记为 user_confirmed" in s for s in unspecified["assumptions"]))
        assigned = B.estimate_boundary_layer(**BASE, source="assumed_default")
        self.assertValidOk(assigned)
        self.assertEqual(assigned["status"], "ok")
        self.assertIn("assumed_default_not_user_confirmed", assigned["warning_codes"])
        aw = next(w for w in assigned["warnings"] if w["code"] == "assumed_default_not_user_confirmed")
        self.assertEqual(aw["severity"], "warning")
        self.assertIn("尚未确认", aw["message_zh"])
        self.assertIn("not user-confirmed", aw["message_en"])
        aprov = assigned["provenance"]
        self.assertEqual(aprov["input_source"], "assumed_default")
        self.assertIs(aprov["user_confirmed"], False)
        self.assertIn("尚未视为用户确认", aprov["confirmation_note"])
        self.assertTrue(any("属于假设默认值" in s and "需向用户展示" in s for s in assigned["assumptions"]))
        confirmed = B.estimate_boundary_layer(**BASE, source="user_confirmed")
        self.assertValidOk(confirmed)
        self.assertNotIn("assumed_default_not_user_confirmed", confirmed["warning_codes"])
        cprov = confirmed["provenance"]
        self.assertEqual(cprov["input_source"], "user_confirmed")
        self.assertIs(cprov["user_confirmed"], True)
        self.assertIn("调用方声明", cprov["confirmation_note"])
        self.assertIn("无法独立核验", cprov["confirmation_note"])
        self.assertTrue(any("调用方声明" in s and "不能独立核验" in s for s in confirmed["assumptions"]))
        # Merely setting the declaration never changes the computed values.
        for r in (assigned, confirmed):
            self.assertEqual(r["results"], unspecified["results"])
        self.assertIn("本模块无法独立核验", confirmed["provenance"]["confirmation_note"])
        self.assertIn("尚未视为用户确认", assigned["provenance"]["confirmation_note"])


class DocumentationAndIntegrityTests(_CalculatorCase):
    def test_correlation_metadata_formulas_aliases_and_attribution_boundaries(self) -> None:
        self.assertEqual(list(B.CORRELATION_IDS), EXPECTED_CORRELATIONS)
        self.assertEqual(list(B.CORRELATIONS.keys()), EXPECTED_CORRELATIONS)
        self.assertEqual(B.DEFAULT_CORRELATION, "schlichting_local")
        self.assertEqual(B.CORRELATION_ALIASES, {"cadence_white_026": "white_0026", "simscale_0058": "schlichting_gersten_0058"})
        defaults = [cid for cid, meta in B.CORRELATIONS.items() if meta["default"]]
        self.assertEqual(defaults, ["schlichting_local"])
        expected_formulas = {
            "schlichting_local": "Cf = (2*log10(Re) - 0.65)^(-2.3)",
            "white_0026": "Cf = 0.026 * Re^(-1/7)",
            "schlichting_gersten_0058": "Cf = 0.058 * Re^(-0.2)",
            "schultz_grunov_0370": "Cf = 0.370 * (log10(Re))^(-2.584)",
            "laminar_blasius": "Cf = 0.664 * Re^(-1/2)",
        }
        expected_regime = {
            "schlichting_local": "turbulent",
            "white_0026": "turbulent",
            "schlichting_gersten_0058": "turbulent",
            "schultz_grunov_0370": "turbulent",
            "laminar_blasius": "laminar",
        }
        for cid in EXPECTED_CORRELATIONS:
            meta = B.CORRELATIONS[cid]
            self.assertEqual(meta["id"], cid)
            self.assertEqual(meta["formula"], expected_formulas[cid])
            self.assertEqual(meta["assumed_regime"], expected_regime[cid])
            self.assertIsInstance(meta["source_urls"], list)
            self.assertTrue(meta["source"]["zh"] and meta["source"]["en"])
            self.assertTrue(meta["evidence_strength"]["zh"] and meta["evidence_strength"]["en"])
            self.assertTrue(meta["assumptions"]["zh"] and meta["assumptions"]["en"])
            self.assertTrue(meta["caveats"]["zh"] and meta["caveats"]["en"])
            # No correlation source is attributed to the unverified "CFD Tools" name.
            for lang in ("zh", "en"):
                self.assertNotIn("CFD Tools", meta["source"][lang])
        # Default Schlichting: public implementation / Wiki attribution, not 9th-ed verified page.
        sch = B.CORRELATIONS["schlichting_local"]
        self.assertFalse(sch["re_range_undeclared"])
        self.assertEqual(sch["declared_upper_exclusive"], 1e9)
        for lang in ("zh", "en"):
            src = sch["source"][lang]
            self.assertIn("CFD Online", src)
            self.assertIn("CFD-Wiki", src)
            self.assertIn("Schlichting", src)
            self.assertIn("1979", src)
            self.assertIn("2017", src)
            self.assertTrue(any(tok in src for tok in ("未核", "未核实", "not", "not verified")))
        self.assertTrue(any("未在本次核查中确认" in s for s in sch["caveats"]["zh"]))
        self.assertTrue(any("was not confirmed in this review" in s for s in sch["caveats"]["en"]))
        # 0.026 / Cadence: only page implementation, White is secondhand/unverified.
        w = B.CORRELATIONS["white_0026"]
        self.assertEqual(w["aliases"], ["cadence_white_026"])
        self.assertTrue(w["re_range_undeclared"])
        self.assertIsNone(w["declared_upper_exclusive"])
        self.assertIn("Cadence", w["label"]["zh"])
        self.assertIn("Cadence", w["label"]["en"])
        self.assertIn("0.026", w["formula"])
        self.assertTrue(any(tok in w["label"]["zh"] + w["source"]["zh"] for tok in ("未核", "二手")))
        self.assertTrue(any(tok in (w["label"]["en"] + w["source"]["en"]).lower() for tok in ("not checked", "secondhand", "not independently verified")))
        self.assertIn("White", w["source"]["en"])
        self.assertNotIn("0.026 is a verified textbook", " ".join(_all_strings(w)).lower())
        # 0.058 / SimScale: page-JS empirical constant; textbook original not verified.
        s = B.CORRELATIONS["schlichting_gersten_0058"]
        self.assertEqual(s["aliases"], ["simscale_0058"])
        self.assertTrue(s["re_range_undeclared"])
        self.assertIsNone(s["declared_upper_exclusive"])
        self.assertIn("SimScale", s["label"]["en"])
        self.assertIn("0.058", s["formula"])
        all_s_zh = " ".join(_all_strings(s["label"]) + _all_strings(s["source"]) + _all_strings(s["evidence_strength"]) + _all_strings(s["caveats"]))
        all_s_en = " ".join(
            [s["label"]["en"], s["source"]["en"], s["evidence_strength"]["en"]] + list(s["caveats"]["en"])
        )
        for text, tokens in (
            (all_s_zh, ("未核", "未在", "未找到", "未在可核")),
            (s["source"]["zh"], ("未在可核教材原文找到", "不写成教材原文已证实")),
            (all_s_en.lower(), ("not verified", "not found", "not a verified", "empirical")),
            (s["source"]["en"].lower(), ("exact 0.058 match was not found", "not a verified textbook equation")),
        ):
            self.assertTrue(any(tok in text for tok in tokens), f"missing unverified marker: {tokens}")
        for bad_claim in (
            "0.058 已证实",
            "0.058教材原文已证实",
            "0.058 is verified",
            "verified in a textbook original",
            "confirmed in the textbook",
        ):
            self.assertNotIn(bad_claim, all_s_zh + " " + all_s_en)
        # 0.370: Schultz-Grunov from CFD-Wiki only, never labelled Schlichting.
        sg = B.CORRELATIONS["schultz_grunov_0370"]
        self.assertIn("Schultz-Grunov", sg["label"]["zh"])
        self.assertIn("Schultz-Grunov", sg["label"]["en"])
        self.assertNotIn("Schlichting", sg["label"]["zh"])
        self.assertNotIn("Schlichting", sg["label"]["en"])
        self.assertNotIn("Schlichting", sg["formula"])
        self.assertIn("CFD-Wiki", sg["source"]["zh"])
        self.assertIn("CFD-Wiki", sg["source"]["en"])
        self.assertTrue(any(tok in sg["source"]["zh"] for tok in ("未取得", "未核")))
        self.assertTrue(any(tok in sg["source"]["en"].lower() for tok in ("not obtained", "not checked")))
        self.assertIn("不采用该误名", sg["source"]["zh"])
        self.assertIn("does not do", sg["source"]["en"])
        self.assertTrue(sg["re_range_undeclared"])
        # Laminar local Blasius: 0.664, not the average 1.328; bounded below 5e5.
        lam = B.CORRELATIONS["laminar_blasius"]
        self.assertIn("0.664", lam["formula"])
        self.assertNotIn("1.328 * Re", lam["formula"])
        self.assertFalse(lam["re_range_undeclared"])
        self.assertEqual(lam["declared_upper_exclusive"], 5e5)
        self.assertIn("1.328", lam["source"]["zh"])
        self.assertIn("1.328", lam["source"]["en"])
        self.assertIn("明确不采用", lam["source"]["zh"])
        self.assertIn("deliberately not substituted", lam["source"]["en"])

    def test_references_spalding_doi_menter_and_cfd_tools_integrity(self) -> None:
        refs = {r["key"]: r for r in B.REFERENCES}
        self.assertEqual(len(refs), len(B.REFERENCES))
        for required in (
            "cfd_online_yplus",
            "cfd_wiki_skin_friction",
            "cadence_yplus",
            "simscale_yplus",
            "cchihin_yplus",
            "openfoam_yplus",
            "spalding_1961",
            "menter_1994",
            "blasius_laminar",
            "research_report",
        ):
            self.assertIn(required, refs)
        sp = refs["spalding_1961"]
        self.assertIn("10.1115/1.3641728", sp["citation"])
        self.assertIn("https://doi.org/10.1115/1.3641728", sp["urls"])
        for ref in B.REFERENCES:
            self.assertTrue(ref["key"] and ref["citation"] and ref["used_for_zh"] and ref["used_for_en"])
            self.assertIsInstance(ref["urls"], list)
        menter = refs["menter_1994"]
        self.assertIn("SST", menter["used_for_zh"])
        self.assertIn("未规定 y+≈1", menter["used_for_zh"])
        self.assertIn("不能写成 Menter 1994 要求", menter["used_for_zh"])
        self.assertIn("does not prescribe y+≈1", menter["used_for_en"])
        self.assertIn("not a requirement from this paper", menter["used_for_en"])
        self.assertNotIn("requires y+≈1", " ".join(_all_strings(menter)).replace("not a requirement", ""))
        # Search the entire published catalogue/guide for wrong identifiers and overclaims.
        all_text = "\n".join(
            _all_strings(B.CORRELATIONS)
            + _all_strings(B.REFERENCES)
            + _all_strings(B.INPUT_GUIDE)
            + _all_strings(B.describe_correlations("zh"))
            + _all_strings(B.describe_correlations("en"))
            + _all_strings(B.suggested_defaults("zh"))
            + _all_strings(B.suggested_defaults("en"))
        )
        self.assertNotIn("10.1111/", all_text)
        self.assertNotIn("1.3664741", all_text)
        self.assertNotIn("1.3664741", str(B.estimate_boundary_layer(**BASE)))
        for bad_claim in (
            "普遍权威的 Y+ 计算器",
            "guaranteed mesh quality",
            "guarantees mesh quality",
            "保证网格质量合格",
        ):
            self.assertNotIn(bad_claim, all_text)
        # Negative "CFD Tools" attribution note must be present in both languages.
        for lang, tokens in (
            ("zh", ("未能核实", "不把任何公式归因")),
            ("en", ("could not verify", "no formula here is attributed")),
        ):
            note = B.describe_correlations(lang)["cfd_tools_attribution_note"]
            for tok in tokens:
                self.assertIn(tok, note)
        out_prov = B.estimate_boundary_layer(**BASE)["provenance"]
        self.assertIn("未能核实", out_prov["cfd_tools_attribution_note"])
        self.assertIn("不把任何公式归因", out_prov["cfd_tools_attribution_note"])
        self.assertEqual(out_prov["research_snapshot"]["report_sha256"], "daeca0ee5fd3c96b8921b03078095d4652750ec10bb3d5317e21f39add5a1797")
        self.assertEqual(out_prov["research_snapshot"]["report_path"], "docs/调研_Y+计算器_CFD工具与公式_20261220.md")

    def test_output_disclaimers_and_warning_text_are_consistent(self) -> None:
        r_ok = B.estimate_boundary_layer(**BASE)
        r_low = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 5.0})
        r_fast = B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 300.0})
        for r in (r_ok, r_low, r_fast):
            # Post-solve check, grid independence and no guarantee appear in the result.
            joined = "\n".join(_all_strings(r))
            self.assertIn("求解后", joined)
            self.assertIn("实际 y+", joined)
            self.assertIn("保证", joined)
            self.assertIn("网格收敛", joined)
            self.assertIn("不能把本工具当成实际 y+ 的担保", joined)
            self.assertIn("wall_distance_m", r["results"]["first_cell_height_formula"])
            self.assertIn("wall_distance", joined)
            self.assertIn("网格质量", joined)
            # L semantics and U edge velocity are echoed in assumptions.
            self.assertTrue(any("流向位置 x" in s and "Re_x" in s and "非平板" in s for s in r["assumptions"]))
            self.assertTrue(any("边界层外缘速度" in s for s in r["assumptions"]))
            # Unspecified source is never presented as confirmed.
            self.assertIs(r["provenance"]["user_confirmed"], False)
            self.assertIn("未把任何值伪称", r["provenance"]["confirmation_note"])
            self.assertIn("validation_requirement", r["provenance"])
            self.assertIn("求解后", r["provenance"]["validation_requirement"])
            self.assertIn("y+", r["provenance"]["validation_requirement"])
            self.assertIn("不联网", r["provenance"]["validation_requirement"])
        self.assertIn("不属于合格初值", r_low["message"])
        self.assertIn("不属于合格初值", r_fast["message"])
        self.assertIn("不是实际 y+ 的保证", r_ok["message"])
        self.assertIn("求解后检查壁面 y+ 分布", r_ok["message"])
        self.assertEqual(r_ok["validity"]["status"], "within_stated_range")
        # Centroid assumption explicitly separates the x2 first-cell height from single wall distance.
        cent = B.estimate_boundary_layer(**BASE, target_location="cell_centroid")
        joined_c = "\n".join(_all_strings(cent))
        self.assertIn("height_factor=2.0", joined_c)
        self.assertIn("单倍物理壁面距离", joined_c)
        self.assertIn("不得混比", joined_c)
        self.assertIn("不是任意网格的保证", joined_c)
        # Wording in the guide itself carries the required limits.
        for lang in ("zh", "en"):
            g = B.describe_inputs(lang)
            joined_g = "\n".join(_all_strings(g))
            if lang == "zh":
                for tok in ("不是对用户真实翼型", "不存在全机唯一 y+", "求解后检查", "由用户/模型确认", "网格无关性"):
                    self.assertIn(tok, joined_g)
            else:
                lower_g = joined_g.lower()
                for tok in ("afterwards check the solved", "confirm target y+", "grid convergence", "not a guarantee", "never choose it silently", "not defaults applied"):
                    self.assertIn(tok, lower_g)

    def test_input_guide_zh_en_cover_all_inputs_units_plain_language_and_confirmation(self) -> None:
        expected_keys = [
            "velocity_m_s",
            "characteristic_length_m",
            "density_kg_m3",
            "dynamic_viscosity_pa_s",
            "kinematic_viscosity_m2_s",
            "target_y_plus",
            "correlation",
            "target_location",
            "growth_ratio",
            "estimate_layers",
            "layer_count",
            "source",
            "assumptions",
        ]
        self.assertEqual(list(B.describe_inputs("zh")["inputs"].keys()), expected_keys)
        self.assertEqual(list(B.describe_inputs("en")["inputs"].keys()), expected_keys)
        self.assertEqual(B.describe_inputs("zh"), B.INPUT_GUIDE["zh"])
        self.assertEqual(B.describe_inputs("en"), B.INPUT_GUIDE["en"])
        for lang in ("zh", "en"):
            guide = B.describe_inputs(lang)
            self.assertEqual(guide["language"], lang)
            self.assertEqual(guide["units_and_conventions"]["canonical_si"].count("m/s"), 1)
            for name, entry in guide["inputs"].items():
                with self.subTest(lang=lang, input=name):
                    self.assertEqual(entry["api_parameter"], name) if name not in ("target_location",) else self.assertIn("target_location", entry["api_parameter"])
                    for field in ("unit", "plain", "confirm_guidance", "constraints", "name", "example", "cli_option"):
                        self.assertTrue(entry.get(field), f"{lang}/{name}/{field} missing")
                    self.assertGreater(len(entry["plain"]), 30)
                    self.assertIn("unit", entry)
            z = guide["inputs"]
            if lang == "zh":
                for field, unit_part in (
                    ("velocity_m_s", "m/s"),
                    ("characteristic_length_m", "m"),
                    ("density_kg_m3", "kg/m^3"),
                    ("dynamic_viscosity_pa_s", "Pa*s"),
                    ("kinematic_viscosity_m2_s", "m^2/s"),
                ):
                    self.assertIn(unit_part, z[field]["unit"])
                self.assertIn("无量纲", z["target_y_plus"]["unit"])
                for field in ("velocity_m_s", "characteristic_length_m", "density_kg_m3", "dynamic_viscosity_pa_s", "kinematic_viscosity_m2_s", "target_y_plus"):
                    self.assertIs(z[field]["user_confirmation_required"], True)
                self.assertIn("流向距离 x", z["characteristic_length_m"]["plain"])
                self.assertIn("不是", z["characteristic_length_m"]["plain"])
                self.assertIn("直径", z["characteristic_length_m"]["plain"])
                self.assertIn("边界层外缘", z["velocity_m_s"]["plain"])
                self.assertIn("温度", z["density_kg_m3"]["plain"])
                self.assertIn("压力", z["density_kg_m3"]["plain"])
                self.assertTrue(any(tok in z["dynamic_viscosity_pa_s"]["plain"] + z["dynamic_viscosity_pa_s"]["constraints"] for tok in ("互斥", "二选一", "不可与")))
                self.assertTrue(any(tok in z["kinematic_viscosity_m2_s"]["plain"] + z["kinematic_viscosity_m2_s"]["constraints"] for tok in ("互斥", "二选一", "不可与")))
                self.assertIn("无静默", z["target_y_plus"]["name"] + z["target_y_plus"]["plain"])
                self.assertIn("模型", z["target_y_plus"]["plain"])
                self.assertIn("用户", z["target_y_plus"]["confirm_guidance"])
                self.assertIn("wall_distance", z["target_location"]["plain"])
                self.assertIn("cell_centroid", z["target_location"]["plain"])
                self.assertIn("height_factor", z["target_location"]["plain"])
                self.assertIn("1.2", z["growth_ratio"]["plain"] + z["growth_ratio"]["example"])
                self.assertIn("1.5", z["growth_ratio"]["constraints"])
                self.assertIn("单倍", z["estimate_layers"]["plain"] + z["layer_count"]["plain"])
                self.assertIn("1..500", z["layer_count"]["common_reference"] + z["layer_count"]["constraints"])
                self.assertIn("不能独立核验", z["source"]["plain"])
                self.assertIn("回显", z["assumptions"]["plain"])
            else:
                for field, unit_part in (
                    ("velocity_m_s", "m/s"),
                    ("characteristic_length_m", "m"),
                    ("density_kg_m3", "kg/m^3"),
                    ("dynamic_viscosity_pa_s", "Pa*s"),
                    ("kinematic_viscosity_m2_s", "m^2/s"),
                ):
                    self.assertIn(unit_part, z[field]["unit"])
                self.assertIn("dimensionless", z["target_y_plus"]["unit"].lower())
                for field in ("velocity_m_s", "characteristic_length_m", "density_kg_m3", "dynamic_viscosity_pa_s", "kinematic_viscosity_m2_s", "target_y_plus"):
                    self.assertIs(z[field]["user_confirmation_required"], True)
                self.assertIn("streamwise distance x", z["characteristic_length_m"]["plain"])
                self.assertIn("diameter", z["characteristic_length_m"]["plain"])
                self.assertIn("not an arbitrary", z["characteristic_length_m"]["plain"])
                self.assertIn("boundary-layer edge", z["velocity_m_s"]["plain"])
                self.assertIn("temperature", z["density_kg_m3"]["plain"])
                self.assertIn("pressure", z["density_kg_m3"]["plain"])
                self.assertTrue(any(tok in (z["dynamic_viscosity_pa_s"]["plain"] + z["dynamic_viscosity_pa_s"]["constraints"]).lower() for tok in ("mutually exclusive", "only one", "cannot be provided simultaneously", "do not provide both")))
                self.assertTrue(any(tok in (z["kinematic_viscosity_m2_s"]["plain"] + z["kinematic_viscosity_m2_s"]["constraints"]).lower() for tok in ("mutually exclusive", "only one", "cannot be provided simultaneously", "do not provide both")))
                self.assertIn("must be confirmed", z["target_y_plus"]["name"].lower())
                self.assertIn("model", z["target_y_plus"]["plain"])
                self.assertIn("wall_distance", z["target_location"]["plain"])
                self.assertIn("cell_centroid", z["target_location"]["plain"])
                self.assertIn("height_factor", z["target_location"]["plain"])
                self.assertIn("1.2", z["growth_ratio"]["plain"] + z["growth_ratio"]["example"])
                self.assertIn("1.5", z["growth_ratio"]["constraints"])
                self.assertIn("single", z["estimate_layers"]["plain"].lower())
                self.assertIn("1..500", z["layer_count"]["common_reference"] + z["layer_count"]["constraints"])
                self.assertIn("cannot independently verify", z["source"]["plain"])
                self.assertIn("echoed", z["assumptions"]["plain"])
            # Units/conventions and workflow caution section.
            units = guide["units_and_conventions"]
            self.assertIn("y+", units["yplus_definition"])
            self.assertIn("height_factor", units["first_cell_height"])
            self.assertIn("wall_distance_m", units["layer_stack"])
            self.assertIn("x2" if lang == "en" else "×2", units["layer_stack"])
            self.assertTrue(any("求解后" in w or "solved" in w for w in guide["workflow"]))
            self.assertTrue(any("确认" in w or "confirm" in w.lower() for w in guide["workflow"]))
            self.assertEqual(guide["typical_air_reference"]["status"], "candidate_only_not_auto_applied")
            self.assertIn("不是本模块默认" if lang == "zh" else "not defaults applied", guide["typical_air_reference"]["statement"])
            self.assertEqual(len(guide["typical_air_reference"]["candidates"]), 4)
            self.assertIsNone(guide["suggested_engineering_options"]["target_y_plus"])
        # Language errors, fresh copies.
        for fn in (B.describe_inputs, B.describe_correlations, B.suggested_defaults):
            with self.assertRaises(ValueError):
                fn("fr")
        copy_zh = B.describe_inputs("zh")
        copy_zh["inputs"]["velocity_m_s"]["plain"] = "MUTATED"
        copy_zh["workflow"].append("MUTATED")
        self.assertNotEqual(B.describe_inputs("zh")["inputs"]["velocity_m_s"]["plain"], "MUTATED")
        self.assertNotIn("MUTATED", B.describe_inputs("zh")["workflow"])
        cat = B.describe_correlations("zh")
        self.assertEqual([row["id"] for row in cat["correlations"]], EXPECTED_CORRELATIONS)
        self.assertEqual(cat["default_correlation"], "schlichting_local")
        self.assertEqual(cat["aliases"], B.CORRELATION_ALIASES)
        self.assertEqual(len(cat["references"]), len(B.REFERENCES))
        cat["correlations"][0]["formula"] = "MUTATED"
        self.assertNotEqual(B.describe_correlations("zh")["correlations"][0]["formula"], "MUTATED")
        en_cat = B.describe_correlations("en")
        self.assertEqual(en_cat["language"], "en")
        self.assertEqual([row["formula"] for row in en_cat["correlations"]], expected_formulas_list())

    def test_suggested_defaults_are_candidates_only_never_applied(self) -> None:
        expected_ids = [
            "generic_room_air_approx",
            "cfd_online_page_default",
            "cadence_page_default",
            "simscale_page_default",
        ]
        for lang in ("zh", "en"):
            d = B.suggested_defaults(lang)
            self.assertJsonRoundTrip(d)
            self.assertEqual(d["language"], lang)
            self.assertEqual(d["status"], "candidate_only_not_applied")
            self.assertIs(d["requires_explicit_user_confirmation"], True)
            self.assertIsNone(d["target_y_plus"])
            opts = d["engineering_options"]
            self.assertEqual(opts["correlation"], "schlichting_local")
            self.assertEqual(opts["target_location"], "wall_distance")
            self.assertEqual(opts["growth_ratio"], 1.2)
            self.assertIs(opts["estimate_layers"], False)
            self.assertIsNone(opts["layer_count"])
            cands = d["typical_air_candidates"]
            self.assertEqual([c["id"] for c in cands], expected_ids)
            self.assertEqual(len(cands), 4)
            for cand in cands:
                self.assertGreater(cand["rho_kg_m3"], 0.0)
                self.assertGreater(cand["mu_Pa_s"], 0.0)
                self.assertClose(cand["nu_m2_s"], cand["mu_Pa_s"] / cand["rho_kg_m3"])
                self.assertTrue(cand["label"] and cand["source"])
                self.assertTrue(any(tok in (cand["label"] + cand["source"]).lower() for tok in ("candidate", "候选", "仅作")))
            self.assertTrue(any(tok in d["note"] for tok in ("确认", "confirm")))
            self.assertTrue(any(tok in d["note"] for tok in ("不会把它们", "applies nothing")))
            self.assertTrue(any(tok in d["note"] for tok in ("不表示用户已确认", "does not confirm")))
            self.assertIn("target_y_plus", d)
            self.assertIn("target_y_plus_guidance", d)
            rule = d["target_y_plus_guidance"]["rule"]
            self.assertTrue(any(tok in rule for tok in ("不提供静默", "No silent")))
            self.assertTrue(any(tok in rule for tok in ("用户/模型确认", "user/model")))
            self.assertGreaterEqual(len(d["how_to_confirm"]), 3)
            self.assertTrue(any("y+" in s for s in d["how_to_confirm"]))
        # Mutating returned candidates/options must not leak into later calls.
        d1 = B.suggested_defaults("zh")
        d1["typical_air_candidates"][0]["rho_kg_m3"] = 999.0
        d1["target_y_plus"] = 1.0
        d2 = B.suggested_defaults("zh")
        self.assertNotEqual(d2["typical_air_candidates"][0]["rho_kg_m3"], 999.0)
        self.assertIsNone(d2["target_y_plus"])
        # Defaults function alone cannot satisfy a missing target y+.
        r = B.estimate_boundary_layer(
            velocity_m_s=50.0,
            characteristic_length_m=1.0,
            density_kg_m3=1.225,
            dynamic_viscosity_pa_s=1.8e-5,
        )
        self.assertNeedsInput(r, ["target_y_plus"])


def expected_formulas_list() -> list[str]:
    return [
        "Cf = (2*log10(Re) - 0.65)^(-2.3)",
        "Cf = 0.026 * Re^(-1/7)",
        "Cf = 0.058 * Re^(-0.2)",
        "Cf = 0.370 * (log10(Re))^(-2.584)",
        "Cf = 0.664 * Re^(-1/2)",
    ]


def _base_cli_args() -> list[str]:
    return [
        "--velocity",
        "50",
        "--length",
        "1.0",
        "--density",
        "1.225",
        "--viscosity",
        "1.8e-5",
        "--yplus",
        "1",
    ]


class CliContractTests(_CalculatorCase):
    def run_cli(self, args: list[str]):
        SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="cli_", dir=str(SCRATCH_ROOT)) as tmp:
            env = os.environ.copy()
            env.update(
                {
                    "TEMP": tmp,
                    "TMP": tmp,
                    "TMPDIR": tmp,
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                }
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "cfdautopipe.boundary_layer_yplus", *args],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
            )
            leftover = sorted(p.name for p in Path(tmp).iterdir())
        return proc.returncode, proc.stdout, proc.stderr, leftover

    def assertCleanJson(self, args: list[str], expected_rc: int) -> dict:
        rc, out, err, leftover = self.run_cli(args)
        self.assertEqual(rc, expected_rc, f"args={args} stdout={out[:500]!r} stderr={err[:500]!r}")
        self.assertEqual(err, "", f"stderr should be empty for --json: {args}")
        self.assertEqual(leftover, [], f"CLI wrote files in temp cwd: {leftover}")
        self.assertTrue(out.endswith("\n"))
        self.assertTrue(out.isascii(), "CLI --json stdout must be pure ASCII")
        self.assertNotIn("Traceback", out)
        data = json.loads(out)
        self.assertJsonRoundTrip(data)
        return data

    def test_cli_json_success_exit0_ascii_clean_no_files(self) -> None:
        data = self.assertCleanJson(_base_cli_args() + ["--json"], 0)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["validity"]["status"], "within_stated_range")
        api = B.estimate_boundary_layer(**BASE)
        self.assertEqual(data["results"], api["results"])
        self.assertEqual(data["inputs"]["target_location"], "wall_distance")
        self.assertEqual(data["inputs"]["growth_ratio"], 1.2)
        self.assertEqual(data["warning_codes"], [])

    def test_cli_exit_codes_2_and_3_and_layers_errors_clean_json(self) -> None:
        # Missing inputs -> exit 2.
        missing = self.assertCleanJson(["--json"], 2)
        self.assertEqual(missing["status"], "needs_input")
        self.assertEqual(
            missing["missing_inputs"],
            [
                "velocity_m_s",
                "characteristic_length_m",
                "density_kg_m3",
                "dynamic_viscosity_pa_s",
                "target_y_plus",
            ],
        )
        self.assertNotIn("results", missing)
        missing_y = self.assertCleanJson(_base_cli_args()[:-2] + ["--json"], 2)
        self.assertEqual(missing_y["status"], "needs_input")
        self.assertEqual(missing_y["missing_inputs"], ["target_y_plus"])
        # Out-of-range retains flagged reference values but exits 3.
        oor = self.assertCleanJson(
            [
                "--velocity",
                "5",
                "--length",
                "1.0",
                "--density",
                "1.225",
                "--viscosity",
                "1.8e-5",
                "--yplus",
                "1",
                "--json",
            ],
            3,
        )
        self.assertEqual(oor["status"], "out_of_range")
        self.assertEqual(oor["validity"]["status"], "out_of_range")
        self.assertIn("low_reynolds_turbulent_mismatch", oor["warning_codes"])
        self.assertClose(oor["results"]["wall_distance_m"], 6.150715755e-5, rel=2e-9)
        self.assertClose(oor["results"]["wall_distance_m"], B.estimate_boundary_layer(**{**BASE, "velocity_m_s": 5.0})["results"]["wall_distance_m"])
        # Unknown correlation -> exit 2.
        badcorr = self.assertCleanJson(_base_cli_args() + ["--correlation", "nope", "--json"], 2)
        self.assertEqual(badcorr["status"], "invalid_input")
        self.assertIn("unknown_correlation", badcorr["error_codes"])
        # --layers 0/501/abc must be safe non-zero failures with no traceback.
        for raw, expected_code in (
            ("0", "layer_count_out_of_range"),
            ("501", "layer_count_out_of_range"),
            ("abc", "not_an_integer"),
            ("10.0", "not_an_integer"),
        ):
            r = self.assertCleanJson(_base_cli_args() + ["--layers", raw, "--json"], 2)
            self.assertEqual(r["status"], "invalid_input")
            self.assertIn(expected_code, r["error_codes"], raw)
            self.assertNotIn("results", r)
        # CLI mutual exclusion -> exit 2.
        mutual = self.assertCleanJson(_base_cli_args() + ["--estimate-layers", "--layers", "10", "--json"], 2)
        self.assertEqual(mutual["status"], "invalid_input")
        self.assertIn("mutually_exclusive_with_estimate_layers", mutual["error_codes"])
        # Unknown option with --json stays machine-readable on stdout, stderr empty.
        unknown = self.assertCleanJson(["--json", "--not-a-real-option"], 2)
        self.assertEqual(unknown["status"], "invalid_input")
        self.assertIn("invalid_cli_usage", unknown["error_codes"])

    def test_cli_source_assumptions_nu_convention_correlation_layers_and_estimate(self) -> None:
        # assumed_default warning + repeatable --assume metadata.
        assumed = self.assertCleanJson(
            _base_cli_args() + ["--json", "--source", "assumed_default", "--assume", "alpha note", "--assume", "beta note"],
            0,
        )
        self.assertEqual(assumed["status"], "ok")
        self.assertEqual(assumed["inputs"]["source"], "assumed_default")
        self.assertEqual(assumed["inputs"]["assumptions"], ["alpha note", "beta note"])
        self.assertIn("assumed_default_not_user_confirmed", assumed["warning_codes"])
        self.assertIs(assumed["provenance"]["user_confirmed"], False)
        self.assertTrue(any("调用方补充假设：alpha note" in s for s in assumed["assumptions"]))
        self.assertTrue(any("调用方补充假设：beta note" in s for s in assumed["assumptions"]))
        # user_confirmed is only a caller declaration, independently unverified.
        confirmed = self.assertCleanJson(_base_cli_args() + ["--json", "--source", "user_confirmed"], 0)
        self.assertEqual(confirmed["status"], "ok")
        self.assertEqual(confirmed["inputs"]["source"], "user_confirmed")
        self.assertIs(confirmed["provenance"]["user_confirmed"], True)
        self.assertNotIn("assumed_default_not_user_confirmed", confirmed["warning_codes"])
        self.assertIn("无法独立核验", confirmed["provenance"]["confirmation_note"])
        # Kinematic viscosity + alias + centroid + explicit layers.
        nu = self.assertCleanJson(
            [
                "--velocity",
                "50",
                "--length",
                "1.0",
                "--density",
                "1.225",
                "--kinematic-viscosity",
                "1.4693877551020408e-5",
                "--yplus",
                "1",
                "--target-location",
                "cell_centroid",
                "--correlation",
                "simscale_0058",
                "--layers",
                "10",
                "--growth",
                "1.2",
                "--json",
            ],
            0,
        )
        self.assertEqual(nu["status"], "ok")
        self.assertEqual(nu["inputs"]["correlation"], "schlichting_gersten_0058")
        self.assertEqual(nu["inputs"]["correlation_alias_input"], "simscale_0058")
        self.assertEqual(nu["inputs"]["target_location"], "cell_centroid")
        self.assertEqual(nu["results"]["height_factor"], 2.0)
        self.assertClose(nu["results"]["wall_distance_m"], 7.765166494e-6, rel=2e-8)
        self.assertClose(nu["results"]["first_cell_height_m"], 1.553033299e-5, rel=2e-8)
        self.assertEqual(nu["results"]["n_layers"], 10)
        expected_total = 7.765166493617662e-6 * (1.2**10 - 1.0) / 0.2
        self.assertClose(nu["results"]["total_stack_height_m"], expected_total, rel=1e-10)
        self.assertClose(nu["results"]["total_stack_height_m"], 0.0002015734885545745, rel=1e-10)
        self.assertIn("prism_stack_below_delta_estimate", nu["warning_codes"])
        # --estimate-layers flag.
        est = self.assertCleanJson(_base_cli_args() + ["--estimate-layers", "--json"], 0)
        self.assertEqual(est["status"], "ok")
        self.assertEqual(est["inputs"]["estimate_layers"], True)
        self.assertEqual(est["results"]["n_layers_estimate"], 34)
        self.assertClose(est["results"]["total_stack_height_m"], 0.018489096227258393, rel=1e-10)
        self.assertEqual(est["layer_estimate"]["mode"], "cchihin_heuristic")
        # Conflicting mu/nu through CLI -> exit 2 structured error, no file.
        both = self.assertCleanJson(
            _base_cli_args() + ["--kinematic-viscosity", "1.4693877551020408e-5", "--json"],
            2,
        )
        self.assertEqual(both["status"], "invalid_input")
        self.assertIn("conflicting_viscosity_inputs", both["error_codes"])

    def test_cli_explain_only_guide_help_and_human_streams(self) -> None:
        # --help exits 0, stdout only.
        rc, out, err, leftover = self.run_cli(["--help"])
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertEqual(leftover, [])
        self.assertIn("usage:", out)
        for opt in ("--velocity", "--length", "--density", "--viscosity", "--kinematic-viscosity", "--yplus", "--correlation", "--target-location", "--convention", "--growth", "--layers", "--estimate-layers", "--source", "--assume", "--json", "--explain"):
            self.assertIn(opt, out)
        self.assertIn("求解后", out)
        # --explain human with valid calculation arguments: guide only, no computed result.
        explain_args = _base_cli_args() + ["--explain"]
        rc, out, err, leftover = self.run_cli(explain_args)
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertEqual(leftover, [])
        self.assertIn("边界层 Y+ 平板初估计算器：输入指南", out)
        self.assertIn("【输入指南】", out)
        self.assertNotIn("【计算结果", out)
        self.assertNotIn("7.52777", out)
        self.assertNotIn("状态: ok", out)
        self.assertNotIn("Traceback", out)
        # --explain --json with full calculation args: only guide bundle, pure ASCII JSON.
        bundle = self.assertCleanJson(_base_cli_args() + ["--explain", "--json"], 0)
        self.assertEqual(set(bundle.keys()), {"guide", "correlations", "suggested_defaults"})
        self.assertNotIn("status", bundle)
        self.assertNotIn("results", bundle)
        self.assertEqual(bundle["guide"]["language"], "zh")
        self.assertIsNone(bundle["suggested_defaults"]["target_y_plus"])
        self.assertEqual(bundle["suggested_defaults"]["status"], "candidate_only_not_applied")
        self.assertEqual(set(bundle["correlations"].keys()), set(B.describe_correlations("zh").keys()))
        self.assertEqual(bundle["guide"], B.describe_inputs("zh"))
        # Human success output is clean and carries the caveats.
        rc, out, err, leftover = self.run_cli(_base_cli_args())
        self.assertEqual(rc, 0)
        self.assertEqual(err, "")
        self.assertEqual(leftover, [])
        self.assertIn("状态: ok", out)
        self.assertIn("wall_distance", out)
        self.assertIn("求解后", out)
        self.assertIn("不是实际 y+ 的保证", out)
        self.assertNotIn("Traceback", out)
        # Human missing-input output: exit 2, message on stdout, stderr clean.
        rc, out, err, leftover = self.run_cli(["--velocity", "50"])
        self.assertEqual(rc, 2)
        self.assertEqual(err, "")
        self.assertEqual(leftover, [])
        self.assertIn("needs_input", out)
        self.assertNotIn("Traceback", out)
        # Human syntax error: exit 2, usage on stderr, stdout empty.
        rc, out, err, leftover = self.run_cli(["--not-a-real-option"])
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("usage:", err)
        self.assertIn("错误:", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(leftover, [])
        # Human out_of_range still shows numbers and exits 3.
        rc, out, err, leftover = self.run_cli(
            [
                "--velocity",
                "300",
                "--length",
                "1.0",
                "--density",
                "1.225",
                "--viscosity",
                "1.8e-5",
                "--yplus",
                "1",
            ]
        )
        self.assertEqual(rc, 3)
        self.assertEqual(err, "")
        self.assertEqual(leftover, [])
        self.assertIn("out_of_range", out)
        self.assertIn("1.43716", out)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
