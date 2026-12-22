"""results.json writer + convergence mapping (2.0 hard contract)."""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.results_json import (  # noqa: E402
    build_results_payload,
    converged_from,
    validate_payload,
    write_results_json,
)

COEFF = {
    "CL": 0.25, "CD": 0.008, "CM": 0.02,
    "C_N_alpha": 2.4, "C_m_alpha": 5.1,
    "C_lp": -0.05, "C_Np_alpha": -1.0, "C_mp_alpha": 0.1,
    "C_mq_plus_Cm_alpha": -30.0,
}
CONVERGED = {
    "state": "converged", "severity": "ok", "threshold": 1e-6,
    "residual_max_last": 3e-7, "samples": 200, "window": 10,
}


def _cfg(td):
    return SimulationConfig.from_dict({
        "name": "ansrA", "output_dir": td,
        "geometry": {"file": "g.step"},
        "fluid": {"mach": 0.6, "aoa_deg": 0.0, "viscosity_model": "sa"},
        "results": {"reference": {"area": 0.0028, "length": 0.06}},
    })


def test_converged_mapping():
    assert converged_from(CONVERGED) is True
    assert converged_from({**CONVERGED, "severity": "major"}) is False
    assert converged_from({**CONVERGED, "state": "not_converged"}) is False
    assert converged_from({**CONVERGED, "state": "insufficient"}) is False


def test_build_and_write_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        payload = build_results_payload(
            cfg, coefficients=COEFF, convergence=CONVERGED, grid_id="medium",
            iterations=200, wall_time_s=12.5, spin=0.315,
            solver={"version": "2025 R1"},
        )
        assert payload["converged"] is True
        assert payload["coefficients"]["C_lp"] == -0.05
        assert payload["reference"]["S_ref"] == 0.0028
        assert payload["reference"]["L_ref_moment"] == 0.06
        out = write_results_json(cfg, payload)
        disk = json.loads(Path(out).read_text(encoding="utf-8"))
        assert disk["case_id"] == "ansrA"
        assert disk["convergence"]["state"] == "converged"
        assert disk["solver"]["turbulence_model"] == "sa"


def test_not_converged_is_false():
    with tempfile.TemporaryDirectory() as td:
        payload = build_results_payload(
            _cfg(td), coefficients=COEFF,
            convergence={**CONVERGED, "state": "not_converged", "severity": "major"},
            grid_id="medium", iterations=100, wall_time_s=5.0,
        )
        assert payload["converged"] is False


def test_missing_coefficient_raises():
    with tempfile.TemporaryDirectory() as td:
        bad = {k: v for k, v in COEFF.items() if k != "CD"}
        try:
            build_results_payload(
                _cfg(td), coefficients=bad, convergence=CONVERGED,
                grid_id="medium", iterations=1, wall_time_s=1.0,
            )
        except ValueError as exc:
            assert "CD" in str(exc)
        else:
            raise AssertionError("missing CD must raise")


def test_mismatched_converged_raises():
    with tempfile.TemporaryDirectory() as td:
        payload = build_results_payload(
            _cfg(td), coefficients=COEFF, convergence=CONVERGED,
            grid_id="medium", iterations=1, wall_time_s=1.0,
        )
        payload["converged"] = False
        try:
            validate_payload(payload)
        except ValueError as exc:
            assert "converged" in str(exc)
        else:
            raise AssertionError("mismatched converged must raise")


def _build(cfg, **overrides):
    kwargs = dict(
        coefficients=COEFF, convergence=CONVERGED, grid_id="medium",
        iterations=10, wall_time_s=1.0,
    )
    kwargs.update(overrides)
    return build_results_payload(cfg, **kwargs)


def test_v2_defaults_unknown_flow_conditions_to_null_not_cfg_fields():
    """cfg.fluid.mach/aoa_deg (unknown legacy keys) must never fabricate values."""
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        payload = _build(cfg)
        assert payload["schema_version"] == "2.0"
        assert payload["mach"] is None
        assert payload["alpha_deg"] is None
        validate_payload(payload)
        assert "cfg.fluid" not in json.dumps(payload)


def test_v2_explicit_conditions_and_precedence():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        explicit = _build(cfg, mach=0.6, alpha_deg=2.5, spin=0.3)
        assert explicit["mach"] == 0.6 and explicit["alpha_deg"] == 2.5
        assert explicit["spin"] == 0.3

        cond = _build(cfg, conditions={"mach_number": 0.8, "aoa_deg": -1.5})
        assert cond["mach"] == 0.8 and cond["alpha_deg"] == -1.5
        cond2 = _build(cfg, conditions={"mach": 0.7, "alpha_deg": 3.0})
        assert cond2["mach"] == 0.7 and cond2["alpha_deg"] == 3.0

        # Explicit arguments take precedence over the conditions mapping.
        mixed = _build(cfg, mach=0.9, alpha_deg=1.25,
                       conditions={"mach": 0.1, "mach_number": 0.2,
                                   "alpha_deg": 9.0, "aoa_deg": 8.0})
        assert mixed["mach"] == 0.9 and mixed["alpha_deg"] == 1.25


def test_v2_invalid_conditions_raise_value_error():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        bad_cases = [
            ({"mach": True}, "mach"),
            ({"mach": "0.6"}, "mach"),
            ({"mach": float("nan")}, "mach"),
            ({"mach": float("inf")}, "mach"),
            ({"alpha_deg": True}, "alpha_deg"),
            ({"alpha_deg": "2"}, "alpha_deg"),
            ({"alpha_deg": float("nan")}, "alpha_deg"),
            ({"alpha_deg": float("-inf")}, "alpha_deg"),
            ({"conditions": {"mach_number": float("inf")}}, "mach"),
            ({"conditions": {"mach": True}}, "mach"),
            ({"conditions": {"aoa_deg": float("nan")}}, "alpha_deg"),
            ({"conditions": {"alpha_deg": "1.5"}}, "alpha_deg"),
        ]
        for overrides, field in bad_cases:
            try:
                _build(cfg, **overrides)
            except ValueError as exc:
                assert field in str(exc), (overrides, str(exc))
            else:
                raise AssertionError(f"invalid {overrides!r} must raise ValueError")


def test_validate_accepts_legacy_v1_and_v2_rejects_unknown_version():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        v2 = _build(cfg, mach=0.6, alpha_deg=0.0)
        validate_payload(v2)
        legacy = dict(v2)
        legacy["schema_version"] = "1.0"
        validate_payload(legacy)  # archived flat 1.0 shape stays readable

        bad_version = dict(legacy)
        bad_version["schema_version"] = "3.0"
        try:
            validate_payload(bad_version)
        except ValueError as exc:
            assert "schema_version" in str(exc)
        else:
            raise AssertionError("unsupported schema_version must raise")

        # Legacy is accepted for its shape, not exempt from convergence checks.
        bad_legacy = dict(legacy, converged=False)
        try:
            validate_payload(bad_legacy)
        except ValueError as exc:
            assert "converged" in str(exc)
        else:
            raise AssertionError("legacy convergence mismatch must raise")

        nan_mach = dict(legacy, mach=float("nan"))
        try:
            validate_payload(nan_mach)
        except ValueError as exc:
            assert "mach" in str(exc)
        else:
            raise AssertionError("non-finite mach in legacy payload must raise")


if __name__ == "__main__":
    test_converged_mapping()
    test_build_and_write_roundtrip()
    test_not_converged_is_false()
    test_missing_coefficient_raises()
    test_mismatched_converged_raises()
    test_v2_defaults_unknown_flow_conditions_to_null_not_cfg_fields()
    test_v2_explicit_conditions_and_precedence()
    test_v2_invalid_conditions_raise_value_error()
    test_validate_accepts_legacy_v1_and_v2_rejects_unknown_version()
    print("all results.json tests passed")
