"""Independent offline tests for cfdautopipe.stability (route B P0).

Pure Python + synthetic v2-shaped snapshots built from a real build_study_plan
plan; no solver/Fluent launch, no network, no writes to snapshots.
Run: python tests/test_stability.py
"""
import ast
import copy
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import mesh_contract as MC  # noqa: E402
from cfdautopipe import stability as ST  # noqa: E402
from cfdautopipe import study_plan as SP  # noqa: E402

# Analytic fixture constants (canonical signs: x aft +X, Fy up +Y, Mz nose-up +Z).
Q_INF = 1500.0
S_REF = 1.5
D_REF = 0.5
X_REF = 0.25
X_CG = 0.30
CN_ALPHA = 2.0
CN_DELTA = 0.08
CN_0 = 0.5
CM_ALPHA_REF = -0.45
CM_DELTA_REF = -0.028
CM_0_REF = -0.10
ALPHAS = (-4.0, 0.0, 4.0)
DELTAS = (-5.0, 0.0, 5.0)


def _env(td):
    """Unique tiny mesh files so plan/mesh SHA binding is real."""
    td = Path(td)
    mesh = td / "base.msh.h5"
    mesh.write_bytes(b"stability-base-mesh-bytes")
    inv = MC.MeshInventory.from_dict({
        "mesh": {"file": str(mesh), "format": "fluent_mesh", "units": "m"},
        "zones": [
            {"name": "farfield", "type": "pressure-far-field"},
            {"name": "wall_body", "type": "wall"},
        ],
        "bindings": {"farfield": "farfield", "force_wall": ["wall_body"]},
    })
    variants = {}
    for i, key in enumerate(("vneg", "vzero", "vpos")):
        path = td / f"{key}.msh.h5"
        path.write_bytes(f"stability-mesh-{key}-bytes-{i}".encode())
        variants[key] = {"mesh_file": str(path), "delta_deg": 0.0}
    return inv, variants


def _build_plan(td, *, alphas=ALPHAS, deltas=DELTAS, semantic="reference",
                xcg=X_CG, x_ref=X_REF, delta_max=None, mutate_after_hash=None):
    """Build a real fin_static_stability_trim study plan with confirmed signs."""
    td = Path(td)
    td.mkdir(parents=True, exist_ok=True)
    inv, variants = _env(td)
    if deltas is None:
        keys = ["vzero"]
        dmap = {"vzero": 0.0}
    else:
        keys = ["vneg", "vzero", "vpos"]
        dmap = dict(zip(keys, deltas))
    mv = {k: dict(variants[k], delta_deg=dmap[k]) for k in keys}
    axes = {
        "lift_axis": "y", "drag_axis": "x", "moment_axis": "z",
        "body_x_aft": "+X", "normal_axis": "+Y", "pitch_moment_axis": "+Z",
    }
    center_x = xcg if semantic == "CG" else x_ref
    ref = {
        "S_ref_m2": S_REF, "d_ref_m": D_REF,
        "moment_center": [center_x, 0.0, 0.1],
        "moment_center_semantic": semantic,
        "x_ref_m": center_x,
    }
    if xcg is not None:
        ref["x_cg_m"] = xcg
    plan = SP.build_study_plan(
        goal={"name": "stability-synthetic"},
        inventory=inv,
        outputs=["CL", "CD"],
        factors={"mach": 0.6, "alpha_deg": list(alphas),
                 "mesh_variant_key": keys},
        mesh_variants=mv, reference=ref,
        flow={"velocity_m_s": 50.0, "density_kg_m3": 1.2,
              "gauge_pressure_pa": 0.0, "operating_pressure_pa": 101325.0,
              "static_temperature_k": 288.15, "energy": False},
        axes=axes, template_id="fin_static_stability_trim",
        out_dir=td / "study",
    )
    assert plan["status"] == "ready_for_review", plan["questions"]
    plan = copy.deepcopy(plan)
    # The builder marks sign status pending by design; this fixture explicitly
    # confirms the canonical conventions before hashing, as the review step would.
    for container in (plan["reference"], plan["axes"],
                      plan["study"]["reference"], plan["study"]["axes"],
                      plan["study"]["conventions"]):
        container["sign_status"] = "confirmed"
    if delta_max is not None:
        plan["delta_max_deg"] = delta_max
    plan["plan_hash"] = SP.compute_plan_hash(plan)
    if mutate_after_hash is not None:
        mutate_after_hash(plan)
    return plan


def _snapshot(plan, case, *, semantic="reference", x_ref=X_REF, xcg=X_CG,
              already_cg=False, cm_delta=True, converged=True,
              cm_delta_coeff=CM_DELTA_REF,
              quality_status="PASS", sign_status="confirmed",
              rep_cl=0.5, rep_cd=0.04, rep_cm=1e12, wind=True,
              forces_complete=True, moments_complete=True, missing_zones=None,
              fy_override=None, mz_override=None, run_status="success",
              physics_alpha=None, physics_mach=None, stability_alpha=None,
              quality_checks=None):
    """Synthetic v2-shaped snapshot with analytic linear CN/Cm responses."""
    a = float(case["conditions"]["alpha_deg"])
    d = float(case["conditions"]["delta_deg"] or 0.0)
    CN = CN_0 + CN_ALPHA * a + CN_DELTA * d
    if already_cg:
        # M_z is already about CG/x_ref=x_cg; linear model there.
        Cm = -0.05 - 0.25 * a - 0.02 * d
    else:
        Cm = CM_0_REF + CM_ALPHA_REF * a
        if cm_delta:
            Cm += cm_delta_coeff * d
    qS = Q_INF * S_REF
    qSd = qS * D_REF
    Fy = CN * qS if fy_override is None else fy_override
    Mz = Cm * qSd if mz_override is None else mz_override
    center = [x_ref, 0.0, 0.1]
    ref = {
        "S_ref_m2": S_REF, "d_ref_m": D_REF, "q_inf_pa": Q_INF,
        "moment_center": center, "moment_center_semantic": semantic,
        "x_ref_m": x_ref,
        "axes": {"body_x_aft": "+X", "normal": "+Y",
                 "pitch_moment": "+Z", "alpha_plane": "XY"},
        "sign": {
            "sign_status": sign_status,
            "normal_positive": "+Y",
            "pitch_moment_positive": "+Z",
            "moment_positive_means": "nose_up",
        },
    }
    if semantic == "CG" or xcg is not None:
        ref["x_cg_m"] = xcg
    forces = {
        "forces_complete": forces_complete,
        "missing_zones": list(missing_zones or []),
        "body_N": {"Fx": 3.0, "Fy": Fy, "Fz": 0.0},
    }
    if wind:
        forces["wind_N"] = {"drag": 0.04 * qS, "lift": 0.5 * qS}
    moments = {
        "moments_complete": moments_complete,
        "missing_zones": list(missing_zones or []),
        "center_m": center, "center_semantic": semantic,
        "body_Nm": {"Mx": 0.0, "My": 0.0, "Mz": Mz},
    }
    checks = quality_checks
    if checks is None:
        checks = [{"id": "convergence", "status": "PASS"},
                  {"id": "forces", "status": "PASS"},
                  {"id": "moments", "status": "PASS"}]
    snap = {
        "schema_version": "2.0", "domain": "cfd",
        "case": {"study": {
            "case_id": case["case_id"],
            "config_name": case["config_name"],
            "plan_id": plan["plan_id"],
            "plan_hash": plan["plan_hash"],
            "binding_hash": plan["zone_binding"]["binding_hash"],
            "mesh_variant_key": case["mesh_variant_key"],
        }},
        "run": {"status": run_status, "run_id": case["case_id"] + "-run"},
        "model": {"mesh_sha256": case["variant"]["sha256"]},
        "physics": {
            "alpha_deg": a if physics_alpha is None else physics_alpha,
            "mach": 0.6 if physics_mach is None else physics_mach,
            "beta_deg": None, "spin": None,
            "velocity_m_s": 50.0, "density_kg_m3": 1.2,
        },
        "reference": ref,
        "forces": forces,
        "moments": moments,
        "stability": {
            "alpha_deg": a if stability_alpha is None else stability_alpha,
            "delta_deg": d, "forces_complete": True, "moments_complete": True,
        },
        "converged": bool(converged),
        "convergence": {
            "state": "converged" if converged else "not_converged",
            "severity": "ok" if converged else "major",
            "evidence": {
                "arithmetic_converged": bool(converged),
                "marker_conflict": False,
                "claimed_converged": bool(converged),
                "residual_ok": bool(converged),
                "monitor_ok": bool(converged),
                "state": "converged" if converged else "not_converged",
            },
        },
        "quality": {"status": quality_status, "caveats": [],
                    "checks": checks},
        "coefficients": {"CL": rep_cl, "CD": rep_cd, "CM": rep_cm},
    }
    return snap


def _snapshots(plan, **kwargs):
    return [_snapshot(plan, case, **kwargs) for case in plan["cases"]]


def _case_index(plan, alpha, delta=0.0):
    for i, case in enumerate(plan["cases"]):
        if (math.isclose(case["conditions"]["alpha_deg"], alpha, abs_tol=1e-9)
                and math.isclose(case["conditions"]["delta_deg"] or 0.0, delta, abs_tol=1e-9)):
            return i
    raise AssertionError(f"no plan case alpha={alpha} delta={delta}")


def _canonical(result):
    return json.dumps(result, sort_keys=True, allow_nan=False)


def _metric_value(m):
    if m.get("status") in ("PASS", "WARN"):
        return m.get("value_per_deg")
    return None


def _assert_not_run_no_value(metric):
    assert metric["status"] in ("NOT_RUN", "FAIL"), metric["status"]
    assert metric.get("value") is None, metric.get("value")
    assert metric.get("value_per_deg") is None
    assert metric.get("value_per_rad") is None


def test_fit_linear_ols_analytic_and_residuals():
    fit = ST.fit_linear([0, 1, 2, 3], [1, 3, 4, 8])
    assert fit["ok"] is True and fit["status"] == "PASS"
    assert math.isclose(fit["slope"], 2.2, rel_tol=1e-12, abs_tol=1e-12)
    assert math.isclose(fit["intercept"], 0.7, rel_tol=1e-12, abs_tol=1e-12)
    assert math.isclose(fit["r2"], 24.2 / 26.0, rel_tol=1e-12)
    assert fit["n"] == 4 and fit["n_distinct_x"] == 4
    assert len(fit["residuals"]) == 4
    for got, want in zip(fit["residuals"], [0.3, 0.1, -1.1, 0.7]):
        assert math.isclose(got, want, rel_tol=1e-12, abs_tol=1e-12)
    assert math.isclose(fit["max_abs_residual"], 1.1, rel_tol=1e-12)
    assert math.isclose(fit["sse"], 1.8, rel_tol=1e-12)
    assert math.isclose(fit["sst"], 26.0, rel_tol=1e-12)
    assert fit["reasons"] == []

    exact = ST.fit_linear([-2, 0, 3], [3 * x - 2 for x in (-2, 0, 3)])
    assert exact["ok"] is True and exact["status"] == "PASS"
    assert math.isclose(exact["slope"], 3.0, abs_tol=1e-12)
    assert math.isclose(exact["intercept"], -2.0, abs_tol=1e-12)
    assert exact["r2"] == 1.0
    assert exact["max_abs_residual"] < 1e-12
    assert all(abs(r) < 1e-12 for r in exact["residuals"])


def test_fit_linear_structured_failures_never_raise():
    cases = [
        ([], [], {"insufficient_points_need_at_least_2"}),
        ([1.0], [2.0], {"insufficient_points_need_at_least_2",
                        "zero_x_variation"}),
        ([0, 1, 2], [1, 2], {"length_mismatch"}),
        ([0, float("nan"), 2], [1, 2, 3],
         {"non_finite_x_at_1"}),
        ([0, 1, 2], [1, float("inf"), 3],
         {"non_finite_y_at_1"}),
        ([2.0, 2.0, 2.0], [1.0, 2.0, 3.0], {"zero_x_variation"}),
        ([0, "x", 2], [1, 2, 3], {"non_finite_x_at_1"}),
    ]
    for xs, ys, needle in cases:
        fit = ST.fit_linear(xs, ys)
        assert fit["ok"] is False and fit["status"] == "NOT_RUN", (xs, ys)
        assert fit["slope"] is None and fit["intercept"] is None and fit["r2"] is None
        assert fit["max_abs_residual"] is None
        assert needle <= set(fit["reasons"]), (xs, fit["reasons"])
    # Non-iterable inputs must be structured, not TypeError.
    bad = ST.fit_linear(7, [1, 2])
    assert bad["ok"] is False and bad["status"] == "NOT_RUN"
    assert "inputs_not_iterable" in bad["reasons"]
    assert bad["slope"] is None and bad["r2"] is None


def test_strict_baseline_derivatives_cp_neutral_point_and_schema():
    with tempfile.TemporaryDirectory() as td:
        plan = _build_plan(Path(td) / "strict", delta_max=3.0)
        snaps = _snapshots(plan)
        res = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
        g = res
        assert g["schema_version"] == ST.STABILITY_RESULT_SCHEMA_VERSION == "1.0"
        assert g["domain"] == "cfd"
        assert g["analysis_type"] == ST.ANALYSIS_TYPE
        assert g["status"] == "PASS" and g["ok"] is True
        assert g["needs_input"] is False and g["questions"] == []
        assert g["plan_hash"] == plan["plan_hash"]
        assert g["plan_hash_matches"] is True
        assert g["binding"]["status"] == "PASS"
        assert g["conventions"]["status"] == "PASS"
        assert len(g["cases"]) == len(plan["cases"]) == 9
        assert all(c["stability"]["status"] == "PASS" for c in g["cases"])
        assert all(c["eligibility"]["strict_convergence_evidence"] is True
                   for c in g["cases"])
        assert g["input_issues"] == [] and g["input_errors"] == []

        d = g["derivatives"]
        cn = d["C_N_alpha"]
        cm_ref = d["C_m_alpha_ref"]
        cm_cg = d["C_m_alpha_CG"]
        assert cn["status"] == cm_ref["status"] == cm_cg["status"] == "PASS"
        assert math.isclose(_metric_value(cn), CN_ALPHA, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(_metric_value(cm_ref), CM_ALPHA_REF, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(_metric_value(cm_cg), -0.25, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(cn["value_per_rad"], CN_ALPHA * 180.0 / math.pi,
                            rel_tol=1e-12)
        assert math.isclose(cm_ref["value_per_rad"],
                            CM_ALPHA_REF * 180.0 / math.pi, rel_tol=1e-12)
        assert math.isclose(cm_cg["value_per_rad"], -0.25 * 180.0 / math.pi,
                            rel_tol=1e-12)
        assert math.isclose(cn["intercept"], CN_0, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(cm_ref["intercept"], CM_0_REF, rel_tol=1e-12,
                            abs_tol=1e-12)
        for m in (cn, cm_ref, cm_cg):
            assert m["r2"] == 1.0, m["r2"]
            assert m["n"] == 3 and m["n_points"] == 3 and m["n_distinct_x"] == 3
            assert m["max_abs_residual"] < 1e-12
            assert len(m["residuals"]) == 3
            assert {round(r["x"], 6) for r in m["residuals"]} == {-4.0, 0.0, 4.0}
            assert m["alpha_span_deg"] == 8.0
            assert m["fit_method"].startswith("ordinary_least_squares")
            assert m["quality"] in ("strict_evidence", "engineering_warn", "not_run")
            assert m["quality"] == "strict_evidence"
            assert all(abs(r["residual"]) < 1e-9 for r in m["residuals"])

        # Explicit x_CG translation from x_ref: slope_shift = (x_cg-x_ref)/d * CN_alpha.
        shift = (X_CG - X_REF) / D_REF * CN_ALPHA
        assert math.isclose(shift, 0.2, rel_tol=1e-12)
        assert math.isclose(_metric_value(cm_cg),
                            _metric_value(cm_ref) + shift,
                            rel_tol=1e-12, abs_tol=1e-12)
        assert "x_cg_m" in cm_cg["inputs_used"]
        assert cm_cg["inputs_used"]["x_cg_m"] == X_CG
        assert "C_m_alpha_CG" in cm_cg["inputs_used"]["formula"]

        # Neutral point from analytic slope: x_ref - d*C_m_alpha_ref/C_N_alpha.
        x_np_expected = X_REF - D_REF * CM_ALPHA_REF / CN_ALPHA
        assert math.isclose(x_np_expected, 0.3625, rel_tol=1e-12)
        np = g["neutral_point"]
        assert np["status"] == "PASS"
        assert math.isclose(np["value"], x_np_expected, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(np["x_NP_m"], x_np_expected, rel_tol=1e-12)
        assert math.isclose(np["x_bar_NP"], (x_np_expected - X_REF) / D_REF,
                            rel_tol=1e-12)
        assert np["x_ref_m"] == X_REF and np["d_ref_m"] == D_REF

        # SM_d = (x_NP-x_CG)/d = -C_m_alpha_CG/C_N_alpha = +0.125 (stable).
        sm = g["static_margin"]
        assert sm["status"] == "PASS"
        assert math.isclose(sm["value"], 0.125, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(sm["percent_of_d_ref"], 12.5, rel_tol=1e-12)
        assert sm["interpretation"] == "stable"
        assert sm["x_CG_m"] == X_CG and sm["x_NP_m"] == x_np_expected
        assert sm["C_N_alpha_per_deg"] == CN_ALPHA
        assert math.isclose(sm["C_m_alpha_CG_per_deg"], -0.25, rel_tol=1e-12)
        assert sm["strongly_static_stability_not_claimed"] is True

        # Pointwise CP for baseline points from C_N/C_m_ref at each alpha.
        cp = g["center_of_pressure"]
        assert cp["status"] == "PASS"
        rows = {round(r["alpha_deg"], 6): r for r in cp["table"]}
        assert set(rows) == {-4.0, 0.0, 4.0}
        for alpha, row in rows.items():
            cn_val = CN_0 + CN_ALPHA * alpha
            cm_val = CM_0_REF + CM_ALPHA_REF * alpha
            x_cp_expected = X_REF - D_REF * cm_val / cn_val
            assert math.isclose(row["value"], x_cp_expected, rel_tol=1e-12,
                                abs_tol=1e-12)
            assert math.isclose(row["x_CP_m"], x_cp_expected, rel_tol=1e-12)
            assert math.isclose(row["C_N"], cn_val, rel_tol=1e-12)
            assert math.isclose(row["C_m_ref"], cm_val, rel_tol=1e-12)
            assert math.isclose(row["x_bar_CP"], -cm_val / cn_val, rel_tol=1e-12)
            assert row["status"] == "PASS"
        # Analytic CPs are near, but not identical to, the neutral point.
        assert math.isclose(rows[0.0]["value"], 0.35, rel_tol=1e-12)
        assert math.isclose(rows[-4.0]["value"], 0.25 + 0.5 * 1.7 / 7.5,
                            rel_tol=1e-12)
        assert math.isclose(rows[4.0]["value"], 0.25 + 0.5 * 1.9 / 8.5,
                            rel_tol=1e-12)

        # Delta metrics / trim; all strict evidence.
        cmd = d["C_m_delta"]
        cnd = d["C_N_delta"]
        assert cmd["status"] == cnd["status"] == "PASS"
        assert math.isclose(_metric_value(cmd), -0.02, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(_metric_value(cnd), CN_DELTA, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(cmd["value_per_rad"], -0.02 * 180.0 / math.pi,
                            rel_tol=1e-12)
        assert cmd["n"] == 3 and cmd["r2"] == 1.0
        assert cmd["alpha_t_deg"] == 0.0
        assert math.isclose(cmd["intercept"], -0.05, rel_tol=1e-12, abs_tol=1e-12)
        trim = g["trim"]
        assert trim["status"] == "PASS"
        assert math.isclose(trim["value"], -2.5, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(trim["delta_trim_deg"], -2.5, rel_tol=1e-12)
        assert trim["within_allowed_range"] is True and trim["within_range"] is True
        assert math.isclose(trim["remaining_authority_deg"], 0.5, rel_tol=1e-12,
                            abs_tol=1e-12)
        assert trim["alpha_t_deg"] == 0.0
        assert trim["interpretation"] == "trim_only_not_inherent_stability"
        assert trim["fit_r2"] == 1.0 and trim["fit_n"] == 3
        assert math.isclose(trim["C_m_at_delta0"], -0.05, rel_tol=1e-12)
        assert math.isclose(trim["C_m_delta_per_deg"], -0.02, rel_tol=1e-12)
        assert math.isclose(trim["C_N_delta"], CN_DELTA, rel_tol=1e-12)


def test_no_cg_keeps_np_cp_but_withholds_cg_derivative_sm_and_trim():
    with tempfile.TemporaryDirectory() as td:
        plan = _build_plan(Path(td) / "nocg", xcg=None, delta_max=3.0)
        res = ST.analyze_static_stability(
            plan, _snapshots(plan, xcg=None), trim_alpha_deg=0.0)
        assert res["status"] == "NOT_RUN"
        assert res["ok"] is False and res["needs_input"] is True
        qids = {q["id"] for q in res["questions"]}
        assert {"cg_x_m", "critical_derived_outputs"} <= qids, qids
        assert {"C_m_alpha_CG", "static_margin", "trim"} <= set(res["critical_missing"])
        d = res["derivatives"]
        assert d["C_N_alpha"]["status"] == "PASS"
        assert math.isclose(_metric_value(d["C_N_alpha"]), CN_ALPHA, rel_tol=1e-12)
        assert d["C_m_alpha_ref"]["status"] == "PASS"
        assert math.isclose(_metric_value(d["C_m_alpha_ref"]), CM_ALPHA_REF,
                            rel_tol=1e-12)
        _assert_not_run_no_value(d["C_m_alpha_CG"])
        assert "missing_cg_candidate" in d["C_m_alpha_CG"]["reasons"]
        np = res["neutral_point"]
        assert np["status"] == "PASS"
        assert math.isclose(np["value"], 0.3625, rel_tol=1e-12)
        cp = res["center_of_pressure"]
        assert cp["status"] == "PASS"
        assert len(cp["table"]) == 3
        assert all(r["status"] == "PASS" and r["value"] is not None for r in cp["table"])
        sm = res["static_margin"]
        _assert_not_run_no_value(sm)
        assert sm["interpretation"] == "NOT_RUN"
        assert "missing_cg_candidate" in sm["reasons"]
        _assert_not_run_no_value(d["C_m_delta"])
        assert "missing_cg_candidate" in d["C_m_delta"]["reasons"]
        trim = res["trim"]
        _assert_not_run_no_value(trim)
        assert "missing_cg_candidate" in trim["reasons"]
        # Unshifted CN_delta is still derivable and must not be invented as CG trim.
        assert d["C_N_delta"]["status"] == "PASS"
        assert math.isclose(_metric_value(d["C_N_delta"]), CN_DELTA, rel_tol=1e-12)


def test_explicit_cg_semantic_translation_consistency_and_conflict():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # (a) semantic=reference with explicit x_cg_m: translation is required.
        plan = _build_plan(td / "ref_cg", xcg=X_CG, delta_max=3.0)
        res = ST.analyze_static_stability(plan, _snapshots(plan), trim_alpha_deg=0.0)
        cm_ref = _metric_value(res["derivatives"]["C_m_alpha_ref"])
        cm_cg = _metric_value(res["derivatives"]["C_m_alpha_CG"])
        assert math.isclose(cm_ref, -0.45, rel_tol=1e-12)
        assert math.isclose(cm_cg, -0.25, rel_tol=1e-12)
        assert math.isclose(cm_cg, cm_ref + (X_CG - X_REF) / D_REF * CN_ALPHA,
                            rel_tol=1e-12)
        assert res["static_margin"]["value"] > 0
        assert res["static_margin"]["interpretation"] == "stable"

        # (b) semantic=CG consistent with x_cg_m: moments already about CG.
        plan_cg = _build_plan(td / "cg_ok", semantic="CG", xcg=X_CG, x_ref=X_CG,
                              delta_max=3.0)
        snaps_cg = _snapshots(plan_cg, semantic="CG", x_ref=X_CG, xcg=X_CG,
                              already_cg=True)
        res_cg = ST.analyze_static_stability(plan_cg, snaps_cg, trim_alpha_deg=0.0)
        assert res_cg["status"] == "PASS" and res_cg["ok"] is True
        assert res_cg["needs_input"] is False and res_cg["questions"] == []
        d = res_cg["derivatives"]
        assert math.isclose(_metric_value(d["C_m_alpha_ref"]), -0.25,
                            rel_tol=1e-12)
        assert math.isclose(_metric_value(d["C_m_alpha_CG"]), -0.25,
                            rel_tol=1e-12)
        np = res_cg["neutral_point"]
        assert math.isclose(np["value"], 0.3625, rel_tol=1e-12)
        sm = res_cg["static_margin"]
        assert math.isclose(sm["value"], 0.125, rel_tol=1e-12)
        assert sm["interpretation"] == "stable"
        assert sm["x_CG_m"] == X_CG
        trim = res_cg["trim"]
        assert trim["status"] == "PASS"
        assert math.isclose(trim["value"], -2.5, rel_tol=1e-12)
        # All CG semantic points must pass strict axes/sign checks.
        assert all(c["stability"]["status"] == "PASS" for c in res_cg["cases"])
        case_cg = next(c for c in res_cg["cases"] if c["alpha_deg"] == 0.0
                       and c["delta_deg"] == 0.0)
        assert case_cg["stability"]["reference_cg"]["x_cg_m"] == X_CG
        assert case_cg["stability"]["C_m_CG"] is not None

        # (c) semantic=CG conflicts with x_cg_m: fail closed, no fake numbers.
        snaps_bad = _snapshots(plan_cg, semantic="CG", x_ref=X_CG,
                               xcg=X_CG + 0.05, already_cg=True)
        bad = ST.analyze_static_stability(plan_cg, snaps_bad, trim_alpha_deg=0.0)
        assert bad["status"] == "FAIL" and bad["ok"] is False
        assert bad["needs_input"] is True
        issue_codes = {i["code"] for i in bad["input_issues"]}
        assert {"conflicting_cg_values", "reference_conflict"} & issue_codes
        assert any(q["id"] == "cg_x_m" for q in bad["questions"])
        _assert_not_run_no_value(bad["static_margin"])
        assert bad["static_margin"]["status"] in ("FAIL", "NOT_RUN")
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                    "C_m_delta", "C_N_delta"):
            _assert_not_run_no_value(bad["derivatives"][key])
        assert _metric_value(bad["neutral_point"]) is None
        assert bad["trim"]["value"] is None
        assert all(c["stability"]["status"] != "PASS" for c in bad["cases"])
        assert any(c["stability"]["status"] == "FAIL" for c in bad["cases"])

        # (d) Disagreement between plan and snapshot explicit CG candidates.
        plan_ref = _build_plan(td / "cg_plan_conflict", xcg=X_CG, delta_max=3.0)
        snaps_mismatch = _snapshots(plan_ref, xcg=X_CG + 0.02)
        conflict = ST.analyze_static_stability(plan_ref, snaps_mismatch,
                                               trim_alpha_deg=0.0)
        assert conflict["status"] == "FAIL" and conflict["ok"] is False
        assert conflict["needs_input"] is True
        assert any(i["code"] == "conflicting_cg_values"
                   for i in conflict["input_issues"])
        assert conflict["cg"]["status"] == "FAIL"
        assert conflict["static_margin"]["status"] == "FAIL"
        assert _metric_value(conflict["static_margin"]) is None
        # CG-dependent metrics are blocked; unshifted reference fits are not
        # falsely relabelled as CG results.
        for key in ("C_m_alpha_CG", "C_m_delta"):
            _assert_not_run_no_value(conflict["derivatives"][key])
        assert _metric_value(conflict["derivatives"]["C_m_alpha_ref"]) is not None
        assert conflict["trim"]["value"] is None


def test_delta_variants_trim_authority_and_zero_or_missing_delta():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Plan-declared authority 3 deg: trim -2.5 deg is inside.
        plan_ok = _build_plan(td / "ok", delta_max=3.0)
        res_ok = ST.analyze_static_stability(
            plan_ok, _snapshots(plan_ok), trim_alpha_deg=0.0)
        trim_ok = res_ok["trim"]
        assert trim_ok["status"] == "PASS"
        assert math.isclose(trim_ok["value"], -2.5, rel_tol=1e-12)
        assert trim_ok["within_allowed_range"] is True
        assert trim_ok["within_range"] is True
        assert math.isclose(trim_ok["remaining_authority_deg"], 0.5, rel_tol=1e-12)
        assert trim_ok["allowed_range_deg"] == [-3.0, 3.0] or trim_ok["allowed_range_deg"] == 3.0
        assert res_ok["status"] == "PASS"

        # Declared authority 2 deg is exceeded: WARN, not PASS, value retained.
        plan_out = _build_plan(td / "out", delta_max=2.0)
        res_out = ST.analyze_static_stability(
            plan_out, _snapshots(plan_out), trim_alpha_deg=0.0)
        assert res_out["status"] == "WARN" and res_out["status"] != "PASS"
        trim_out = res_out["trim"]
        assert trim_out["status"] == "WARN"
        assert math.isclose(trim_out["value"], -2.5, rel_tol=1e-12)
        assert trim_out["within_allowed_range"] is False
        assert trim_out["within_range"] is False
        assert math.isclose(trim_out["remaining_authority_deg"], -0.5, rel_tol=1e-12)
        assert "delta_trim_outside_allowed_range" in trim_out["reasons"]
        assert res_out["ok"] is True
        assert res_out["needs_input"] is False

        # No declared authority limit: WARN with unknown within/remaining.
        plan_nolim = _build_plan(td / "nolim")
        res_nolim = ST.analyze_static_stability(
            plan_nolim, _snapshots(plan_nolim), trim_alpha_deg=0.0)
        assert res_nolim["status"] == "WARN"
        trim_nl = res_nolim["trim"]
        assert trim_nl["status"] == "WARN"
        assert math.isclose(trim_nl["value"], -2.5, rel_tol=1e-12)
        assert trim_nl["within_allowed_range"] is None
        assert trim_nl["within_range"] is None
        assert trim_nl["remaining_authority_deg"] is None
        assert "missing_delta_authority_limit" in trim_nl["reasons"]

        # Zero CG-shifted C_m_delta: slope deliberately cancelled by CG shift.
        # C_m_CG_delta = cm_delta_coeff + (x_cg-x_ref)/d * CN_delta = 0.
        cancel = -((X_CG - X_REF) / D_REF) * CN_DELTA
        assert math.isclose(cancel, -0.008, rel_tol=1e-12)
        plan_zero = _build_plan(td / "zero", delta_max=3.0)
        snaps_zero = _snapshots(plan_zero, cm_delta_coeff=cancel)
        res_zero = ST.analyze_static_stability(
            plan_zero, snaps_zero, trim_alpha_deg=0.0)
        assert _metric_value(res_zero["derivatives"]["C_m_delta"]) is None
        assert res_zero["derivatives"]["C_m_delta"]["status"] == "NOT_RUN"
        assert "negligible_C_m_delta" in res_zero["derivatives"]["C_m_delta"]["reasons"]
        _assert_not_run_no_value(res_zero["trim"])
        assert "negligible_C_m_delta" in res_zero["trim"]["reasons"]
        assert res_zero["derivatives"]["C_N_delta"]["status"] == "PASS"
        assert math.isclose(_metric_value(res_zero["derivatives"]["C_N_delta"]),
                            CN_DELTA, rel_tol=1e-12)
        assert res_zero["status"] == "NOT_RUN"
        assert res_zero["ok"] is False and res_zero["needs_input"] is True
        assert {"C_m_delta", "trim"} <= set(res_zero["critical_missing"])

        # No declared delta variants: delta metrics/trim must be NOT_RUN/null.
        plan_none = _build_plan(td / "none", deltas=None)
        res_none = ST.analyze_static_stability(
            plan_none, _snapshots(plan_none), trim_alpha_deg=0.0)
        d_none = res_none["derivatives"]
        _assert_not_run_no_value(d_none["C_m_delta"])
        _assert_not_run_no_value(d_none["C_N_delta"])
        _assert_not_run_no_value(res_none["trim"])
        assert "insufficient_distinct_delta_points" in d_none["C_m_delta"]["reasons"] or \
            "insufficient_delta_points" in d_none["C_m_delta"]["reasons"]
        assert res_none["status"] == "NOT_RUN"
        assert res_none["ok"] is False and res_none["needs_input"] is True
        assert {"C_m_delta", "C_N_delta", "trim"} <= set(res_none["critical_missing"])
        assert any(q["id"] == "critical_derived_outputs"
                   for q in res_none["questions"])


def test_nonconverged_or_quality_blocked_midpoint_is_warn_not_pass():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan = _build_plan(td / "nonconv", delta_max=3.0)
        snaps = _snapshots(plan)
        idx = _case_index(plan, 0.0, 0.0)
        snaps[idx]["converged"] = False
        snaps[idx]["convergence"] = {"state": "not_converged",
                                     "severity": "warning"}
        res = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
        assert res["status"] == "WARN" and res["status"] != "PASS"
        assert res["ok"] is True and res["needs_input"] is False
        d = res["derivatives"]
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                    "C_m_delta", "C_N_delta"):
            m = d[key]
            assert m["status"] == "WARN", (key, m["status"])
            assert "one_or_more_used_points_not_strictly_converged" in m["reasons"]
            assert _metric_value(m) is not None
        assert math.isclose(_metric_value(d["C_N_alpha"]), CN_ALPHA, rel_tol=1e-12)
        assert math.isclose(_metric_value(d["C_m_alpha_CG"]), -0.25, rel_tol=1e-12)
        assert res["neutral_point"]["status"] == "WARN"
        assert math.isclose(res["neutral_point"]["value"], 0.3625, rel_tol=1e-12)
        sm = res["static_margin"]
        assert sm["status"] == "WARN" and sm["status"] != "PASS"
        assert math.isclose(sm["value"], 0.125, rel_tol=1e-12)
        assert res["trim"]["status"] == "WARN"
        assert math.isclose(res["trim"]["value"], -2.5, rel_tol=1e-12)
        case_row = res["cases"][idx]
        assert case_row["stability"]["status"] == "WARN"
        assert case_row["eligibility"]["strict_convergence_evidence"] is False
        assert case_row["eligibility"]["numeric_usable"] is True

        # Quality blocking status also destroys strict evidence -> WARN.
        plan_q = _build_plan(td / "quality", delta_max=3.0)
        snaps_q = _snapshots(plan_q)
        iq = _case_index(plan_q, 0.0, 0.0)
        snaps_q[iq]["quality"] = {"status": "FAIL", "checks": []}
        res_q = ST.analyze_static_stability(plan_q, snaps_q, trim_alpha_deg=0.0)
        assert res_q["status"] == "WARN"
        assert res_q["derivatives"]["C_N_alpha"]["status"] == "WARN"
        assert res_q["static_margin"]["status"] == "WARN"
        assert res_q["cases"][iq]["eligibility"]["strict_convergence_evidence"] is False


def test_insufficient_evidence_and_near_zero_cn_alpha_no_division():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Only 2 baseline alpha points (<3): NOT_RUN, no numeric slope.
        plan2 = _build_plan(td / "two", alphas=(-2.0, 2.0), deltas=None)
        res2 = ST.analyze_static_stability(plan2, _snapshots(plan2))
        assert res2["status"] == "NOT_RUN" and res2["ok"] is False
        d2 = res2["derivatives"]
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG"):
            _assert_not_run_no_value(d2[key])
            assert {"insufficient_distinct_alpha_points",
                    "insufficient_baseline_points"} & set(d2[key]["reasons"])
        _assert_not_run_no_value(res2["neutral_point"])
        _assert_not_run_no_value(res2["static_margin"])
        _assert_not_run_no_value(d2["C_m_delta"])
        _assert_not_run_no_value(res2["trim"])

        # Three points but alpha span 1 deg < 2 deg: NOT_RUN, no slope.
        plan_span = _build_plan(td / "span", alphas=(0.0, 0.5, 1.0), deltas=None)
        res_span = ST.analyze_static_stability(plan_span, _snapshots(plan_span))
        assert res_span["status"] == "NOT_RUN" and res_span["ok"] is False
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG"):
            m = res_span["derivatives"][key]
            _assert_not_run_no_value(m)
            assert "insufficient_alpha_span" in m["reasons"]
        _assert_not_run_no_value(res_span["neutral_point"])
        _assert_not_run_no_value(res_span["static_margin"])

        # Constant C_N -> fitted C_N_alpha ~ 0; NP/SM singular -> NOT_RUN/null.
        plan_cn = _build_plan(td / "cnzero", deltas=None)
        snaps_cn = _snapshots(plan_cn)
        for s in snaps_cn:
            s["forces"]["body_N"]["Fy"] = CN_0 * Q_INF * S_REF
        res_cn = ST.analyze_static_stability(plan_cn, snaps_cn)
        cn = res_cn["derivatives"]["C_N_alpha"]
        assert cn["status"] == "PASS"
        assert abs(cn["value_per_deg"]) < 1e-12
        assert math.isclose(_metric_value(res_cn["derivatives"]["C_m_alpha_ref"]),
                            CM_ALPHA_REF, rel_tol=1e-12)
        for metric in (res_cn["neutral_point"], res_cn["static_margin"]):
            _assert_not_run_no_value(metric)
            assert "negligible_C_N_alpha" in metric["reasons"]
            assert metric["status"] == "NOT_RUN"
        assert res_cn["trim"]["value"] is None
        assert not any(isinstance(v, float) and not math.isfinite(v)
                       for v in (cn["value_per_deg"],
                                 res_cn["neutral_point"]["value"],
                                 res_cn["static_margin"]["value"]))
        assert res_cn["status"] == "NOT_RUN"
        assert res_cn["ok"] is False and res_cn["needs_input"] is True
        assert {"neutral_point", "static_margin"} <= set(res_cn["critical_missing"])
        assert any(q["id"] == "critical_derived_outputs"
                   for q in res_cn["questions"])
        json.dumps(res_cn, allow_nan=False)

        # Invalid analysis policy arguments fail loudly as ValueError.
        plan_arg = _build_plan(td / "args", deltas=None)
        for kwargs in ({"min_baseline_points": 1},
                       {"min_baseline_points": True},
                       {"min_delta_points": 1},
                       {"min_alpha_span_deg": 0.0},
                       {"min_alpha_span_deg": float("nan")},
                       {"min_r2": float("nan")}, {"min_r2": 1.5}):
            try:
                ST.analyze_static_stability(plan_arg, [], **kwargs)
            except ValueError:
                pass
            else:
                raise AssertionError(f"invalid analysis option accepted: {kwargs}")


def test_plan_hash_mesh_binding_and_snapshot_inputs_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        # Plan content tampered after hashing: fatal, nothing derived.
        p_tamper = _build_plan(td / "tamper", delta_max=3.0)
        p_tamper["goal"]["name"] = "tampered"
        r_tamper = ST.analyze_static_stability(p_tamper, _snapshots(p_tamper),
                                               trim_alpha_deg=0.0)
        assert r_tamper["status"] == "FAIL" and r_tamper["ok"] is False
        assert r_tamper["needs_input"] is True
        assert r_tamper["binding"]["status"] == "FAIL"
        assert "plan_hash_mismatch" in r_tamper["binding"]["reasons"]
        assert any(q["id"] == "plan.binding_and_hash"
                   for q in r_tamper["questions"])
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                    "C_m_delta", "C_N_delta"):
            _assert_not_run_no_value(r_tamper["derivatives"][key])
        _assert_not_run_no_value(r_tamper["neutral_point"])
        _assert_not_run_no_value(r_tamper["static_margin"])
        _assert_not_run_no_value(r_tamper["trim"])
        assert all(c["stability"]["status"] == "FAIL" for c in r_tamper["cases"])

        # Helper for mutations applied to the baseline midpoint snapshot,
        # which removes the evidence needed for both alpha and delta fits.
        def baseline_mid_case(plan):
            return _case_index(plan, 0.0, 0.0)

        # Mesh SHA mismatch at the baseline midpoint.
        p_mesh = _build_plan(td / "mesh", delta_max=3.0)
        s_mesh = _snapshots(p_mesh)
        im = baseline_mid_case(p_mesh)
        s_mesh[im]["model"]["mesh_sha256"] = "0" * 64
        r_mesh = ST.analyze_static_stability(p_mesh, s_mesh, trim_alpha_deg=0.0)
        assert r_mesh["status"] == "FAIL" and r_mesh["ok"] is False
        assert r_mesh["needs_input"] is True
        assert r_mesh["binding"]["status"] == "FAIL"
        assert "snapshot_mesh_sha256_mismatch" in r_mesh["binding"]["reasons"]
        assert any(i["code"] == "mesh_hash_mismatch"
                   for i in r_mesh["input_issues"])
        assert r_mesh["cases"][im]["stability"]["status"] == "FAIL"
        assert r_mesh["cases"][im]["input_binding"]["mesh_hash_matches"] is False
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG"):
            _assert_not_run_no_value(r_mesh["derivatives"][key])
        _assert_not_run_no_value(r_mesh["static_margin"])
        _assert_not_run_no_value(r_mesh["trim"])

        # Binding hash mismatch at the baseline midpoint.
        p_bind = _build_plan(td / "binding", delta_max=3.0)
        s_bind = _snapshots(p_bind)
        ib = baseline_mid_case(p_bind)
        s_bind[ib]["case"]["study"]["binding_hash"] = "f" * 64
        r_bind = ST.analyze_static_stability(p_bind, s_bind, trim_alpha_deg=0.0)
        assert r_bind["status"] == "FAIL" and r_bind["needs_input"] is True
        assert r_bind["binding"]["status"] == "FAIL"
        assert "snapshot_binding_hash_mismatch" in r_bind["binding"]["reasons"]
        assert any(i["code"] == "binding_hash_mismatch"
                   for i in r_bind["input_issues"])
        assert r_bind["cases"][ib]["stability"]["status"] == "FAIL"
        assert _metric_value(r_bind["derivatives"]["C_m_alpha_CG"]) is None

        # Snapshot plan_hash mismatch at the baseline midpoint.
        p_sph = _build_plan(td / "snap_plan", delta_max=3.0)
        s_sph = _snapshots(p_sph)
        iph = baseline_mid_case(p_sph)
        s_sph[iph]["case"]["study"]["plan_hash"] = "a" * 64
        r_sph = ST.analyze_static_stability(p_sph, s_sph, trim_alpha_deg=0.0)
        assert r_sph["status"] == "FAIL" and r_sph["needs_input"] is True
        assert r_sph["binding"]["status"] == "FAIL"
        assert "snapshot_plan_hash_mismatch" in r_sph["binding"]["reasons"]
        assert any(i["code"] == "plan_hash_mismatch"
                   for i in r_sph["input_issues"])
        assert _metric_value(r_sph["derivatives"]["C_N_alpha"]) is None

        # Missing baseline midpoint snapshot -> case NOT_RUN, no fake values.
        p_missing = _build_plan(td / "missing", delta_max=3.0)
        s_missing = _snapshots(p_missing)
        imiss = baseline_mid_case(p_missing)
        del s_missing[imiss]
        r_missing = ST.analyze_static_stability(p_missing, s_missing,
                                                trim_alpha_deg=0.0)
        assert r_missing["status"] == "FAIL" and r_missing["ok"] is False
        assert r_missing["needs_input"] is True
        assert any(i["code"] == "missing_snapshot"
                   for i in r_missing["input_issues"])
        assert r_missing["cases"][imiss]["stability"]["status"] == "NOT_RUN"
        assert "missing_snapshot" in r_missing["cases"][imiss]["stability"]["reasons"]
        _assert_not_run_no_value(r_missing["derivatives"]["C_N_alpha"])
        _assert_not_run_no_value(r_missing["static_margin"])
        _assert_not_run_no_value(r_missing["trim"])

        # Duplicate baseline midpoint snapshot -> rejected, never pick one.
        p_dup = _build_plan(td / "dup", delta_max=3.0)
        s_dup = _snapshots(p_dup)
        idup = baseline_mid_case(p_dup)
        s_dup.append(copy.deepcopy(s_dup[idup]))
        r_dup = ST.analyze_static_stability(p_dup, s_dup, trim_alpha_deg=0.0)
        assert r_dup["status"] == "FAIL" and r_dup["ok"] is False
        assert r_dup["needs_input"] is True
        assert any(i["code"] == "duplicate_case_id"
                   for i in r_dup["input_issues"])
        assert r_dup["cases"][idup]["stability"]["status"] == "FAIL"
        assert "duplicate_case_id" in r_dup["cases"][idup]["stability"]["reasons"]
        _assert_not_run_no_value(r_dup["derivatives"]["C_N_alpha"])
        _assert_not_run_no_value(r_dup["static_margin"])

        # Unmatched ghost snapshot: rejected and not turned into a case/metric.
        p_ghost = _build_plan(td / "ghost", delta_max=3.0)
        s_ghost = _snapshots(p_ghost)
        ghost = copy.deepcopy(s_ghost[0])
        ghost["case"]["study"]["case_id"] = "ghost_case"
        ghost["case"]["study"]["config_name"] = "ghost_cfg"
        ghost["run"]["run_id"] = "ghost-run"
        s_ghost.append(ghost)
        r_ghost = ST.analyze_static_stability(p_ghost, s_ghost,
                                              trim_alpha_deg=0.0)
        assert r_ghost["status"] == "FAIL" and r_ghost["ok"] is False
        assert r_ghost["needs_input"] is True
        assert any(i["code"] == "unmatched_snapshot_input"
                   for i in r_ghost["input_issues"])
        assert [c["case_id"] for c in r_ghost["cases"]] == [
            c["case_id"] for c in p_ghost["cases"]]
        assert "ghost_case" not in {c["case_id"] for c in r_ghost["cases"]}

        # Malformed JSON path aligned to the baseline midpoint.
        p_json = _build_plan(td / "badjson", delta_max=3.0)
        bad_json = td / "bad.json"
        bad_json.write_text("{not valid json", encoding="utf-8")
        ik = baseline_mid_case(p_json)
        mapping = {c["case_id"]: s for c, s in
                   zip(p_json["cases"], _snapshots(p_json))}
        mapping[p_json["cases"][ik]["case_id"]] = str(bad_json)
        r_json = ST.analyze_static_stability(p_json, mapping, trim_alpha_deg=0.0)
        assert r_json["status"] == "FAIL" and r_json["ok"] is False
        assert r_json["needs_input"] is True
        assert any(i["code"] == "snapshot_input_error"
                   for i in r_json["input_issues"])
        assert any("JSONDecodeError" in str(e.get("error"))
                   for e in r_json["input_errors"])
        assert r_json["cases"][ik]["stability"]["status"] == "FAIL"
        _assert_not_run_no_value(r_json["derivatives"]["C_N_alpha"])
        _assert_not_run_no_value(r_json["static_margin"])

        # Unknown snapshot schema at baseline midpoint is rejected.
        p_schema = _build_plan(td / "badschema", delta_max=3.0)
        s_schema = _snapshots(p_schema)
        isch = baseline_mid_case(p_schema)
        s_schema[isch]["schema_version"] = "9.9"
        r_schema = ST.analyze_static_stability(p_schema, s_schema,
                                               trim_alpha_deg=0.0)
        assert r_schema["status"] == "FAIL" and r_schema["ok"] is False
        assert r_schema["needs_input"] is True
        assert any("unsupported_snapshot_schema_version" in str(e.get("error"))
                   for e in r_schema["input_errors"])
        _assert_not_run_no_value(r_schema["derivatives"]["C_N_alpha"])

        # No snapshots at all: every case NOT_RUN, no slopes.
        p_empty = _build_plan(td / "empty", delta_max=3.0)
        r_empty = ST.analyze_static_stability(p_empty, [], trim_alpha_deg=0.0)
        assert r_empty["status"] == "FAIL" and r_empty["needs_input"] is True
        assert all(c["stability"]["status"] == "NOT_RUN" for c in r_empty["cases"])
        assert _metric_value(r_empty["derivatives"]["C_N_alpha"]) is None
        assert _metric_value(r_empty["static_margin"]) is None
        assert r_empty["trim"]["value"] is None


def test_failed_run_incomplete_or_nonfinite_forces_never_fabricate_success():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        base = _build_plan(td / "base", delta_max=3.0)
        idx = _case_index(base, 0.0, 0.0)

        mutations = [
            ("failed_run",
             lambda s: s["run"].update(status="failed"),
             "FAIL", "run_status_failed"),
            ("nan_fy",
             lambda s: s["forces"]["body_N"].update(Fy=float("nan")),
             "FAIL", "nonfinite_forces_body_N_Fy"),
            ("inf_mz",
             lambda s: s["moments"]["body_Nm"].update(Mz=float("inf")),
             "FAIL", "nonfinite_moments_body_Nm_Mz"),
            ("forces_incomplete",
             lambda s: s["forces"].update(forces_complete=False),
             "FAIL", "forces_incomplete_or_missing"),
            ("moments_missing_zone",
             lambda s: s["moments"].update(missing_zones=["wall_missing"]),
             "FAIL", "moments_incomplete_or_missing"),
            ("missing_fy",
             lambda s: s["forces"]["body_N"].pop("Fy"),
             "FAIL", "missing_forces_body_N_Fy"),
            ("missing_q",
             lambda s: s["reference"].pop("q_inf_pa"),
             "NOT_RUN", "missing_or_invalid_q_inf_pa"),
        ]
        for label, mutate, expected_case_status, expected_reason in mutations:
            plan = copy.deepcopy(base)
            snaps = _snapshots(plan)
            mutate(snaps[idx])
            res = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
            row = res["cases"][idx]
            assert row["stability"]["status"] == expected_case_status, (
                label, row["stability"]["status"], row["stability"]["reasons"])
            assert expected_reason in row["stability"]["reasons"], (
                label, row["stability"]["reasons"])
            assert row["stability"]["C_N"] is None
            assert row["stability"]["C_m"] is None
            assert row["stability"]["C_m_CG"] is None
            # Remaining baseline evidence is only two alpha points: no slope.
            for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG"):
                _assert_not_run_no_value(res["derivatives"][key])
            _assert_not_run_no_value(res["static_margin"])
            _assert_not_run_no_value(res["trim"])
            assert res["status"] != "PASS", (label, res["status"])
            assert not any(
                isinstance(v, float) and not math.isfinite(v)
                for v in (res["derivatives"]["C_N_alpha"]["value_per_deg"],
                          res["static_margin"]["value"], res["trim"]["value"]))
            json.dumps(res, allow_nan=False)

        # Negative test: two-point synthetic fit must not divide by zero or
        # fabricate a third point; this is covered explicitly above too.
        p_two = _build_plan(td / "two", alphas=(-1.0, 1.0), deltas=None)
        r_two = ST.analyze_static_stability(p_two, _snapshots(p_two))
        assert r_two["derivatives"]["C_N_alpha"]["status"] == "NOT_RUN"
        assert r_two["derivatives"]["C_N_alpha"]["value"] is None
        assert r_two["neutral_point"]["value"] is None
        assert r_two["static_margin"]["value"] is None


def test_sign_convention_pending_returns_not_run_with_question():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        # Plan sign confirmation pending: all cases NOT_RUN, question asked.
        plan_p = _build_plan(td / "plan_pending", delta_max=3.0)
        for container in (plan_p["reference"], plan_p["axes"],
                          plan_p["study"]["reference"], plan_p["study"]["axes"],
                          plan_p["study"]["conventions"]):
            container["sign_status"] = "pending"
        plan_p["plan_hash"] = SP.compute_plan_hash(plan_p)
        res_p = ST.analyze_static_stability(plan_p, _snapshots(plan_p),
                                            trim_alpha_deg=0.0)
        assert res_p["status"] == "NOT_RUN" and res_p["ok"] is False
        assert res_p["needs_input"] is True
        assert any(q["id"] == "plan.sign_convention_confirmation"
                   for q in res_p["questions"])
        assert all(c["stability"]["status"] == "NOT_RUN" for c in res_p["cases"])
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                    "C_m_delta", "C_N_delta"):
            _assert_not_run_no_value(res_p["derivatives"][key])
        _assert_not_run_no_value(res_p["static_margin"])
        _assert_not_run_no_value(res_p["trim"])

        # Every snapshot sign pending: NOT_RUN + question, no numeric values.
        plan_s = _build_plan(td / "snap_pending", delta_max=3.0)
        snaps_s = _snapshots(plan_s, sign_status="pending")
        res_s = ST.analyze_static_stability(plan_s, snaps_s, trim_alpha_deg=0.0)
        assert res_s["status"] == "NOT_RUN" and res_s["ok"] is False
        assert res_s["needs_input"] is True
        qs = [q for q in res_s["questions"]
              if q["id"] == "snapshot.sign_convention_confirmation"]
        assert qs and len(qs[0].get("case_ids") or []) == len(plan_s["cases"])
        assert all(c["stability"]["status"] == "NOT_RUN" for c in res_s["cases"])
        for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                    "C_m_delta", "C_N_delta"):
            _assert_not_run_no_value(res_s["derivatives"][key])
        _assert_not_run_no_value(res_s["neutral_point"])
        _assert_not_run_no_value(res_s["static_margin"])
        _assert_not_run_no_value(res_s["trim"])

        # A single non-baseline snapshot with pending signs must not let the
        # whole result claim PASS/ok=True despite needs_input/question.
        plan_one = _build_plan(td / "one_pending", delta_max=3.0)
        snaps_one = _snapshots(plan_one)
        i_one = _case_index(plan_one, -4.0, -5.0)
        snaps_one[i_one]["reference"]["sign"]["sign_status"] = "pending"
        res_one = ST.analyze_static_stability(plan_one, snaps_one,
                                              trim_alpha_deg=0.0)
        row_one = res_one["cases"][i_one]
        assert row_one["stability"]["status"] == "NOT_RUN"
        assert any(q["id"] == "snapshot.sign_convention_confirmation"
                   for q in res_one["questions"])
        assert res_one["needs_input"] is True
        assert res_one["status"] == "NOT_RUN" and res_one["ok"] is False, (
            "pending snapshot sign must not yield top-level PASS/ok=True: "
            f"status={res_one['status']} ok={res_one['ok']} "
            f"conventions={res_one['conventions']['status']}")


def test_solver_reported_cm_is_ignored_and_cl_mismatch_warns():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan = _build_plan(td / "cm", delta_max=3.0)
        snaps_null = _snapshots(plan, rep_cm=None)
        res_null = ST.analyze_static_stability(plan, snaps_null, trim_alpha_deg=0.0)
        snaps_huge = _snapshots(plan, rep_cm=1e100)
        res_huge = ST.analyze_static_stability(plan, snaps_huge, trim_alpha_deg=0.0)
        assert res_null["status"] == res_huge["status"] == "PASS"
        assert _canonical(res_null["derivatives"]) == _canonical(res_huge["derivatives"])
        assert _canonical(res_null["static_margin"]) == _canonical(res_huge["static_margin"])
        assert _canonical(res_null["neutral_point"]) == _canonical(res_huge["neutral_point"])
        assert res_null["trim"]["value"] == res_huge["trim"]["value"]
        first = res_huge["cases"][0]
        assert first["snapshot_reported_coefficients"]["CM"] == 1e100
        assert first["snapshot_reported_coefficients"]["raw_CM"] == 1e100
        # Pseudo-huge solver-reported CM cannot leak into derived values.
        assert abs(res_huge["derivatives"]["C_m_alpha_CG"]["value_per_deg"]) < 10.0
        assert abs(res_huge["static_margin"]["value"]) < 10.0
        assert abs(res_huge["trim"]["value"]) < 100.0
        assert res_huge["status"] == "PASS"

        # Reported CL disagrees with wind-derived lift: auxiliary WARN.
        snaps_cl = _snapshots(plan, rep_cl=0.9, rep_cd=0.04)
        res_cl = ST.analyze_static_stability(plan, snaps_cl, trim_alpha_deg=0.0)
        assert res_cl["status"] == "WARN" and res_cl["status"] != "PASS"
        cc = res_cl["cases"][0]["eligibility"]["coefficient_consistency"]
        assert cc["status"] == "WARN"
        assert "snapshot_reported_CL_differs_from_wind_derived" in cc["reasons"]
        assert math.isclose(cc["wind_derived_CL"], 0.5, rel_tol=1e-12)
        ld = res_cl["other_derived"]["lift_drag_summary"]
        assert ld["status"] == "WARN"
        assert res_cl["ok"] is True and res_cl["needs_input"] is False


def test_repeated_calls_are_deterministic_read_only_and_strict_json():
    with tempfile.TemporaryDirectory() as td:
        plan = _build_plan(Path(td) / "determinism", delta_max=3.0)
        snaps = _snapshots(plan)
        plan_before = copy.deepcopy(plan)
        snaps_before = copy.deepcopy(snaps)
        res1 = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
        res2 = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
        assert _canonical(res1) == _canonical(res2)
        assert plan == plan_before, "plan must not be mutated"
        assert snaps == snaps_before, "snapshots must not be mutated"
        # No NaN/Infinity and all values JSON-native.
        dumped = json.dumps(res1, allow_nan=False, sort_keys=True)
        assert "NaN" not in dumped and "Infinity" not in dumped
        assert json.loads(dumped)["status"] == "PASS"
        assert res1["plan_hash"] == plan_before["plan_hash"]


def test_stability_architecture_has_no_solver_or_report_imports():
    path = ROOT / "cfdautopipe" / "stability.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = (
        "ansys", "fluent", "pyfluent", "cfdautopipe.service",
        "cfdautopipe.solve", "cfdautopipe.report",
        "cfdautopipe.report_hook", "cfdautopipe.results_json",
        "cfdautopipe.b1_runner", "cfdautopipe.b1_solver_adapter",
    )
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    for mod in imports:
        assert not mod.startswith(forbidden), mod
    assert "cfdautopipe.mesh_contract" in imports
    assert "cfdautopipe.study_plan" in imports
    assert "subprocess" not in imports

    script = "\n".join([
        "import sys",
        "for m in ('ansys','ansys.fluent.core','fluent','pyfluent',",
        "          'cfdautopipe.service','cfdautopipe.service.solve',",
        "          'cfdautopipe.report','cfdautopipe.report_hook',",
        "          'cfdautopipe.results_json','cfdautopipe.b1_runner',",
        "          'cfdautopipe.b1_solver_adapter'):",
        "    sys.modules[m] = None",
        "import cfdautopipe.stability as S",
        "fit = S.fit_linear([0, 1, 2], [1, 3, 5])",
        "assert fit['ok'] and abs(fit['slope'] - 2.0) < 1e-12",
        "print('stability-offline-import-ok')",
    ])
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and "stability-offline-import-ok" in proc.stdout, (
        proc.stdout, proc.stderr)


def _utc_iso(delta_hours=0.0):
    return (datetime.now(timezone.utc) + timedelta(hours=delta_hours)).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def _pending_plan_and_snapshots(td):
    """Real build_study_plan defaults (pending signs) + realistic pending snapshots."""
    plan = _build_plan(td, delta_max=3.0)
    for container in (plan["reference"], plan["axes"],
                      plan["study"]["reference"], plan["study"]["axes"],
                      plan["study"]["conventions"]):
        container["sign_status"] = "pending"
    plan["study"]["conventions"]["sign_status"] = (
        "pending_user_confirmation_and_nonzero_alpha_check")
    plan["plan_hash"] = SP.compute_plan_hash(plan)
    snaps = _snapshots(plan, sign_status="pending")
    for s in snaps:
        s["reference"]["sign"].update({
            "sign_status": "pending",
            "normal_positive": "+Y",
            "pitch_moment_positive": "pending_sign_confirmation",
            "moment_positive_means": "not_confirmed",
        })
    return plan, snaps


def test_p1_1_invalid_explicit_cg_override_blocks_all_cg_derivations():
    with tempfile.TemporaryDirectory() as td:
        plan = _build_plan(Path(td) / "cg_override", delta_max=3.0)
        snaps = _snapshots(plan)
        for bad in (float("nan"), "not-a-number"):
            res = ST.analyze_static_stability(
                plan, snaps, trim_alpha_deg=0.0, cg_x_m=bad)
            assert res["status"] == "FAIL" and res["ok"] is False
            assert res["needs_input"] is True
            assert res["cg"]["status"] == "FAIL"
            assert res["cg"].get("x_cg_m") is None
            assert any(i.get("code") == "invalid_cg_value"
                       for i in res["input_issues"])
            d = res["derivatives"]
            for key in ("C_m_alpha_CG", "C_m_delta"):
                m = d[key]
                assert m["status"] in ("FAIL", "NOT_RUN")
                assert m.get("value") is None and m.get("value_per_deg") is None
            for m in (res["static_margin"], res["trim"]):
                assert m["status"] in ("FAIL", "NOT_RUN")
                assert m.get("value") is None
            for case in res["cases"]:
                assert case["stability"]["C_m_CG"] is None
                cg_metric = case["metrics"]["C_m_CG"]
                assert cg_metric["status"] != "PASS"
                assert cg_metric.get("value") is None
            json.dumps(res, allow_nan=False)


def test_p1_2_invalid_or_conflicting_trim_targets_never_fallback():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Top-level invalid trim target must not be silently replaced by a
        # lower-priority valid study.trim_alpha_deg.
        plan = _build_plan(td / "trim_fallback", delta_max=3.0)
        plan["trim_alpha_deg"] = "bad"
        plan["study"]["trim_alpha_deg"] = 0.0
        plan["plan_hash"] = SP.compute_plan_hash(plan)
        res = ST.analyze_static_stability(plan, _snapshots(plan))
        assert res["status"] == "NOT_RUN" and res["ok"] is False
        assert res["needs_input"] is True
        assert res["trim"]["status"] == "NOT_RUN"
        assert res["trim"].get("value") is None
        assert "invalid_plan_trim_alpha_deg" in res["trim"]["reasons"]
        assert res["trim"].get("alpha_t_deg") is None
        assert res["derivatives"]["C_N_alpha"]["status"] == "PASS"

        # Invalid top-level target must not fall back to a unique control
        # anchor either.
        plan_anchor = _build_plan(td / "trim_anchor", alphas=(0.0,),
                                  deltas=DELTAS)
        plan_anchor["trim_alpha_deg"] = "bad"
        plan_anchor["plan_hash"] = SP.compute_plan_hash(plan_anchor)
        res_a = ST.analyze_static_stability(
            plan_anchor, _snapshots(plan_anchor))
        assert res_a["trim"]["status"] == "NOT_RUN"
        assert res_a["trim"].get("value") is None
        assert "invalid_plan_trim_alpha_deg" in res_a["trim"]["reasons"]
        assert res_a["trim"].get("alpha_t_deg") is None
        assert res_a["status"] != "PASS" and res_a["ok"] is False

        # Conflicting explicit plan/study target values are rejected, not
        # silently resolved by priority.
        plan_conf = _build_plan(td / "trim_conflict",
                                alphas=(0.0, 1.0, 4.0), deltas=DELTAS)
        plan_conf["trim_alpha_deg"] = 1.0
        plan_conf["study"]["trim_alpha_deg"] = 0.0
        plan_conf["plan_hash"] = SP.compute_plan_hash(plan_conf)
        res_c = ST.analyze_static_stability(
            plan_conf, _snapshots(plan_conf))
        assert res_c["trim"]["status"] == "NOT_RUN"
        assert res_c["trim"].get("value") is None
        assert any("conflicting_explicit_trim_alpha_targets" in r
                   for r in res_c["trim"]["reasons"]), res_c["trim"]["reasons"]
        assert res_c["trim"].get("alpha_t_deg") is None
        assert res_c["status"] == "NOT_RUN" and res_c["ok"] is False


def test_p1_4_plan_self_contradictory_sign_blocks_rejected():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for label, container_path in (("reference", "reference"),
                                      ("axes", "axes")):
            plan = _build_plan(td / f"sign_conflict_{label}",
                               delta_max=3.0)
            target = plan[container_path]
            target["sign"] = {
                "sign_status": "confirmed",
                "normal_positive": "-Y",
                "pitch_moment_positive": "-Z",
                "moment_positive_means": "nose_down",
            }
            plan["plan_hash"] = SP.compute_plan_hash(plan)
            res = ST.analyze_static_stability(
                plan, _snapshots(plan), trim_alpha_deg=0.0)
            assert res["status"] == "FAIL" and res["ok"] is False, label
            assert res["needs_input"] is True
            assert res["conventions"]["status"] == "FAIL", label
            assert any(i.get("code") == "plan_sign_convention_conflict"
                       for i in res["input_issues"]), label
            for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                        "C_m_delta", "C_N_delta"):
                _assert_not_run_no_value(res["derivatives"][key])
            for m in (res["neutral_point"], res["static_margin"],
                      res["trim"]):
                assert m.get("value") is None and m["status"] in ("FAIL", "NOT_RUN")
            assert any(q["id"] == "plan.sign_convention_confirmation"
                       for q in res["questions"])
            assert all(c["stability"]["status"] != "PASS"
                       for c in res["cases"])


def test_p1_5_missing_hash_links_warn_and_conflicting_top_link_fails():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan = _build_plan(td / "missing_links", delta_max=3.0)
        snaps = _snapshots(plan)
        for s in snaps:
            s["case"]["study"].pop("plan_hash", None)
            s["case"]["study"].pop("binding_hash", None)
        res = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
        assert res["status"] == "WARN" and res["status"] != "PASS"
        assert res["ok"] is True and res["needs_input"] is False
        assert res["binding"]["status"] == "WARN"
        assert "snapshot_binding_hash_link_missing" in res["binding"]["reasons"]
        assert "snapshot_plan_hash_link_missing" in res["binding"]["reasons"]
        for case in res["cases"]:
            ib = case["input_binding"]
            assert ib["status"] == "WARN"
            assert ib.get("plan_hash_matches") is not True
            assert ib.get("binding_hash_matches") is not True
            assert any("link_missing" in r for r in ib.get("reasons") or [])
        # Numeric subset retained as WARN, never claimed PASS.
        for key in ("C_m_alpha_CG", "C_m_delta", "C_N_delta"):
            assert res["derivatives"][key]["status"] == "WARN"
            assert _metric_value(res["derivatives"][key]) is not None
        for m in (res["static_margin"], res["trim"]):
            assert m["status"] == "WARN" and m.get("value") is not None
        assert any("link_missing" in w for w in res["warnings"])
        json.dumps(res, allow_nan=False)

        # Study link correct but a conflicting top-level plan_hash must be
        # detected and rejected, not ignored in favour of the first value.
        plan2 = _build_plan(td / "conflicting_top_link", delta_max=3.0)
        snaps2 = _snapshots(plan2)
        idx = _case_index(plan2, 0.0, 0.0)
        snaps2[idx]["plan_hash"] = "3" * 64
        res2 = ST.analyze_static_stability(plan2, snaps2, trim_alpha_deg=0.0)
        assert res2["status"] == "FAIL" and res2["ok"] is False
        assert res2["needs_input"] is True
        assert res2["binding"]["status"] == "FAIL"
        assert "snapshot_plan_hash_mismatch" in res2["binding"]["reasons"]
        assert any(i.get("code") == "plan_hash_mismatch"
                   and i.get("case_id") == plan2["cases"][idx]["case_id"]
                   for i in res2["input_issues"])
        assert res2["cases"][idx]["stability"]["status"] == "FAIL"
        assert res2["cases"][idx]["input_binding"]["status"] == "FAIL"
        assert res2["cases"][idx]["input_binding"]["plan_hash_matches"] is False
        _assert_not_run_no_value(res2["derivatives"]["C_N_alpha"])
        _assert_not_run_no_value(res2["static_margin"])


def test_p1_6_strict_evidence_requires_quality_checks_and_consistent_markers():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cases = [
            ("missing_quality",
             lambda s: s.pop("quality", None)),
            ("missing_checks",
             lambda s: s.update(quality={"status": "PASS", "checks": []})),
            ("missing_convergence_evidence",
             lambda s: s["convergence"].pop("evidence", None)),
            ("contradictory_convergence_marker",
             lambda s: s["convergence"].update(
                 evidence={"arithmetic_converged": False,
                           "marker_conflict": True})),
        ]
        for label, mutate in cases:
            plan = _build_plan(td / f"strict_{label}", delta_max=3.0)
            snaps = _snapshots(plan)
            idx = _case_index(plan, 0.0, 0.0)
            mutate(snaps[idx])
            res = ST.analyze_static_stability(plan, snaps, trim_alpha_deg=0.0)
            row = res["cases"][idx]
            assert row["stability"]["status"] == "WARN", (
                label, row["stability"]["status"], row["stability"]["reasons"])
            assert row["stability"]["status"] != "PASS"
            assert row["eligibility"]["strict_convergence_evidence"] is False
            # Derivatives using this point become engineering WARN, not PASS,
            # and top status cannot be PASS.
            for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                        "C_m_delta", "C_N_delta"):
                m = res["derivatives"][key]
                assert m["status"] == "WARN", (label, key, m["status"])
                assert m["quality"] == "engineering_warn"
            assert res["neutral_point"]["status"] == "WARN"
            assert res["static_margin"]["status"] == "WARN"
            assert res["status"] == "WARN" and res["status"] != "PASS"
            assert res["ok"] is True and res["needs_input"] is False
            json.dumps(res, allow_nan=False)


def test_p0_realistic_pending_confirmation_valid_and_traceable():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_valid")
        # Without credential: rejected, NOT_RUN, no numeric derivations.
        no_cred = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0)
        assert no_cred["status"] == "NOT_RUN"
        assert no_cred["ok"] is False and no_cred["needs_input"] is True
        assert any(q["id"] == "plan.sign_convention_confirmation"
                   for q in no_cred["questions"])
        _assert_not_run_no_value(no_cred["derivatives"]["C_N_alpha"])
        _assert_not_run_no_value(no_cred["trim"])

        plan_before = copy.deepcopy(plan)
        snaps_before = copy.deepcopy(snaps)
        confirmed_at = _utc_iso(-1.0)
        cred = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:qa",
            source="operator_confirmed", role="test-operator",
            confirmed_at=confirmed_at,
            expires_at=_utc_iso(24.0))
        # Builder must not mutate raw inputs and must bind all meshes + snaps.
        assert plan == plan_before and snaps == snaps_before
        assert cred["schema_version"] == ST.CONFIRMATION_SCHEMA_VERSION
        assert cred["kind"] == "sign_convention_confirmation"
        assert cred["source"] == "operator_confirmed"
        assert cred["confirmed_by"] == "operator:qa"
        assert cred["role"] == "test-operator"
        assert cred["convention"]["normal_positive"] == "+Y"
        assert cred["convention"]["pitch_moment_positive"] == "+Z"
        assert cred["convention"]["moment_positive_means"] == "nose_up"
        target = cred["target"]
        assert target["plan_hash"] == plan["plan_hash"].lower()
        assert target["binding_hash"] == plan["zone_binding"]["binding_hash"].lower()
        mesh_map = target["mesh_sha256_by_variant"]
        assert mesh_map["baseline"] == plan["mesh_inventory"]["sha256"].lower()
        for case in plan["cases"]:
            key = case["variant"]["key"]
            assert mesh_map[key] == case["variant"]["sha256"].lower()
        assert set(target["snapshot_sha256"]) == {
            c["case_id"] for c in plan["cases"]}

        res = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred)
        assert res["status"] == "PASS", (
            res["status"], res.get("input_issues"),
            res.get("conventions", {}).get("reasons"),
            res.get("critical_missing"))
        assert res["ok"] is True and res["needs_input"] is False
        assert res["questions"] == [] and res["critical_missing"] == []
        assert res["conventions"]["status"] == "PASS"
        assert res["conventions"]["confirmation"]["status"] == "VALID"
        decl = res["conventions"]["plan_declarations"]
        assert decl["confirmed_by_credential"] is True
        assert decl["credential_override"] == (
            "explicit_validated_sign_convention_confirmation")
        # Confirmation trace retained at top level and per snapshot declaration.
        conf = res["sign_convention_confirmation"]
        assert conf["status"] == "VALID" and conf["reasons"] == []
        assert conf["credential_digest_sha256"]
        assert conf["source"] == "operator_confirmed"
        assert conf["confirmed_by"] == "operator:qa"
        assert len(conf["validated_against"]["mesh_sha256_by_variant"]) >= 4
        snap_decls = res["conventions"]["snapshot_declarations"]
        assert len(snap_decls) == len(plan["cases"])
        assert all(v["confirmed"] is True and
                   v.get("confirmed_by_credential") is True
                   for v in snap_decls.values())
        # Numeric derivations now exist from raw pending snapshots.
        assert math.isclose(_metric_value(res["derivatives"]["C_N_alpha"]),
                            CN_ALPHA, rel_tol=1e-12)
        assert math.isclose(res["static_margin"]["value"], 0.125, rel_tol=1e-12)
        assert math.isclose(res["trim"]["value"], -2.5, rel_tol=1e-12)
        # Raw inputs remain byte/structure unchanged.
        assert plan == plan_before and snaps == snaps_before
        json.dumps(res, allow_nan=False)


def test_p0_invalid_expired_tampered_and_conflicting_credentials_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_bad")
        cred = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:qa",
            source="operator_confirmed", confirmed_at=_utc_iso(-1.0),
            expires_at=_utc_iso(24.0))

        def expect_invalid(label, bad_cred, reason_fragment=None):
            res = ST.analyze_static_stability(
                plan, snaps, trim_alpha_deg=0.0,
                sign_convention_confirmation=bad_cred)
            assert res["status"] == "FAIL", (label, res["status"])
            assert res["ok"] is False and res["needs_input"] is True
            assert res["conventions"]["status"] != "PASS", label
            audit = res.get("sign_convention_confirmation") or {}
            assert audit.get("status") == "INVALID", (label, audit.get("status"))
            assert any(i.get("code") == "invalid_sign_convention_confirmation"
                       for i in res["input_issues"]), label
            if reason_fragment:
                assert any(reason_fragment in str(r) for r in audit.get("reasons") or []), (
                    label, audit.get("reasons"))
            for key in ("C_N_alpha", "C_m_alpha_ref", "C_m_alpha_CG",
                        "C_m_delta", "C_N_delta"):
                _assert_not_run_no_value(res["derivatives"][key])
            for m in (res["neutral_point"], res["static_margin"],
                      res["trim"]):
                assert m.get("value") is None, (label, m.get("value"))
            assert all(c["stability"]["status"] in ("NOT_RUN", "FAIL")
                       for c in res["cases"]), label
            return audit

        # Missing type / invalid provenance fields.
        expect_invalid("not_mapping", "confirmed")
        bad = copy.deepcopy(cred); bad["schema_version"] = "9.9"
        expect_invalid("schema", bad, "confirmation_schema_version_invalid")
        bad = copy.deepcopy(cred); bad["kind"] = "other"
        expect_invalid("kind", bad, "confirmation_kind_invalid")
        bad = copy.deepcopy(cred); bad["source"] = "llm_auto"
        expect_invalid("source", bad, "confirmation_source_not_allowed")
        bad = copy.deepcopy(cred); bad["confirmed_by"] = ""
        expect_invalid("confirmed_by", bad, "confirmation_confirmed_by_missing")
        bad = copy.deepcopy(cred); bad["confirmed_at"] = "2026-12-19T08:00:00"
        expect_invalid("naive_time", bad,
                       "confirmation_confirmed_at_invalid_or_naive")
        bad = copy.deepcopy(cred); bad["confirmed_at"] = _utc_iso(24.0)
        expect_invalid("future_time", bad, "confirmation_confirmed_at_in_future")
        bad = copy.deepcopy(cred); bad["expires_at"] = _utc_iso(-2.0)
        expect_invalid("expired", bad, "confirmation_expired")
        bad = copy.deepcopy(cred); bad["valid_until"] = _utc_iso(-2.0)
        expect_invalid("expired_alias", bad, "confirmation_expired")
        # Tampered target hashes / mesh / snapshots / convention.
        bad = copy.deepcopy(cred); bad["target"]["plan_hash"] = "0" * 64
        expect_invalid("plan_hash", bad, "confirmation_target_plan_hash_mismatch")
        bad = copy.deepcopy(cred); bad["target"]["binding_hash"] = "0" * 64
        expect_invalid("binding_hash", bad,
                       "confirmation_target_binding_hash_mismatch")
        bad = copy.deepcopy(cred)
        bad["target"]["mesh_sha256_by_variant"].pop("baseline")
        expect_invalid("mesh_missing_baseline", bad,
                       "confirmation_mesh_coverage_missing:baseline")
        bad = copy.deepcopy(cred)
        first_var = next(k for k in bad["target"]["mesh_sha256_by_variant"]
                         if k != "baseline")
        bad["target"]["mesh_sha256_by_variant"][first_var] = "f" * 64
        expect_invalid("mesh_mismatch", bad, "confirmation_mesh_sha256_mismatch")
        bad = copy.deepcopy(cred)
        first_cid = next(iter(bad["target"]["snapshot_sha256"]))
        bad["target"]["snapshot_sha256"][first_cid] = "e" * 64
        expect_invalid("snapshot_hash", bad,
                       "confirmation_snapshot_sha256_mismatch")
        bad = copy.deepcopy(cred); bad["convention"]["pitch_moment_positive"] = "-Z"
        expect_invalid("convention_minus_z", bad,
                       "confirmation_convention_pitch_moment_positive_not_plus_Z")
        bad = copy.deepcopy(cred); bad["convention"]["normal_positive"] = "-Y"
        expect_invalid("convention_minus_y", bad,
                       "confirmation_convention_normal_positive_not_plus_Y")
        bad = copy.deepcopy(cred)
        bad["convention"]["moment_positive_means"] = "nose_down"
        expect_invalid("convention_nose_down", bad,
                       "confirmation_convention_moment_positive_means_not_nose_up")
        # Valid credential cannot override an EXPLICIT contradictory snapshot
        # sign; that must remain a hard convention conflict.
        snaps_explicit = copy.deepcopy(snaps)
        imid = _case_index(plan, 0.0, 0.0)
        snaps_explicit[imid]["reference"]["sign"].update({
            "sign_status": "confirmed",
            "pitch_moment_positive": "-Z",
            "moment_positive_means": "nose_down",
        })
        cred_explicit = ST.build_sign_convention_confirmation(
            plan, snaps_explicit, confirmed_by="operator:qa",
            source="operator_confirmed", confirmed_at=_utc_iso(-1.0),
            expires_at=_utc_iso(24.0))
        res_exp = ST.analyze_static_stability(
            plan, snaps_explicit, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_explicit)
        assert res_exp["status"] == "FAIL" and res_exp["ok"] is False
        assert res_exp["conventions"]["status"] != "PASS"
        assert any(i.get("code") == "snapshot_sign_convention_conflict"
                   and i.get("case_id") == plan["cases"][imid]["case_id"]
                   for i in res_exp["input_issues"])
        mid_case = res_exp["cases"][imid]["stability"]
        assert mid_case["status"] == "FAIL"
        assert mid_case.get("C_N") is None and mid_case.get("C_m") is None
        assert mid_case.get("C_m_CG") is None
        assert any(c["stability"]["status"] == "FAIL"
                   for c in res_exp["cases"])
        for key in ("C_N_alpha", "C_m_alpha_CG", "C_m_delta"):
            _assert_not_run_no_value(res_exp["derivatives"][key])
        assert res_exp["trim"]["value"] is None


def _json_digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _shape_snapshot_inputs(plan, snaps):
    cases = plan["cases"]
    return {
        "list": copy.deepcopy(snaps),
        "by_case_id": {c["case_id"]: copy.deepcopy(s)
                       for c, s in zip(cases, snaps)},
        "by_config_name": {c["config_name"]: copy.deepcopy(s)
                           for c, s in zip(cases, snaps)},
        "wrapper": {"snapshots": copy.deepcopy(snaps)},
    }


def _mutated_shape(plan, snaps, shape_name, index, mutate):
    new = copy.deepcopy(snaps)
    mutate(new[index])
    if shape_name == "list":
        return new
    if shape_name == "by_case_id":
        return {c["case_id"]: s for c, s in zip(plan["cases"], new)}
    if shape_name == "by_config_name":
        return {c["config_name"]: s for c, s in zip(plan["cases"], new)}
    if shape_name == "wrapper":
        return {"snapshots": new}
    raise AssertionError(shape_name)


def test_p0_builder_all_snapshot_shapes_full_9_digests_and_rejections():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_shapes")
        cids = [c["case_id"] for c in plan["cases"]]
        expected = {c["case_id"]: _json_digest(s)
                    for c, s in zip(plan["cases"], snaps)}
        assert len(cids) == 9 and set(expected) == set(cids)

        shapes = _shape_snapshot_inputs(plan, snaps)
        creds = {}
        for name, shape in shapes.items():
            plan_before = copy.deepcopy(plan)
            shape_before = copy.deepcopy(shape)
            cred = ST.build_sign_convention_confirmation(
                plan, shape, confirmed_by="operator:shapes",
                source="operator_confirmed", confirmed_at=_utc_iso(-1))
            creds[name] = cred
            assert plan == plan_before and shape == shape_before, name
            sd = cred["target"]["snapshot_sha256"]
            assert set(sd) == set(cids), (name, set(sd))
            assert sd == expected, name
            assert len(sd) == 9
            assert "expires_at" in cred and cred["expires_at"]
            # Every declared shape is accepted by analyze with the credential.
            res = ST.analyze_static_stability(
                plan, shape, trim_alpha_deg=0.0,
                sign_convention_confirmation=cred)
            assert res["status"] == "PASS", (
                name, res["status"], res.get("input_issues"))
            assert res["ok"] is True and res["needs_input"] is False
            assert res["sign_convention_confirmation"]["status"] == "VALID"
            assert math.isclose(res["trim"]["value"], -2.5, rel_tol=1e-12)

        # For every shape, tamper Fy, Mz or an arbitrary tag on one snapshot
        # while reusing the old credential: INVALID/FAIL/null everywhere.
        tamperers = {
            "fy": lambda s: s["forces"]["body_N"].__setitem__("Fy", 12345.0),
            "mz": lambda s: s["moments"]["body_Nm"].__setitem__("Mz", -9876.0),
            "tag": lambda s: s.__setitem__("arbitrary_tag", "changed content"),
        }
        for shape_name in shapes:
            cred = creds[shape_name]
            for tname, mutate in tamperers.items():
                bad_shape = _mutated_shape(
                    plan, snaps, shape_name, 0, mutate)
                res = ST.analyze_static_stability(
                    plan, bad_shape, trim_alpha_deg=0.0,
                    sign_convention_confirmation=cred)
                assert res["status"] == "FAIL", (shape_name, tname, res["status"])
                assert res["ok"] is False and res["needs_input"] is True
                audit = res["sign_convention_confirmation"]
                assert audit["status"] == "INVALID", (shape_name, tname)
                assert any(f"confirmation_snapshot_sha256_mismatch:{cids[0]}" in r
                           for r in audit["reasons"]), (
                    shape_name, tname, audit["reasons"])
                for m in res["derivatives"].values():
                    _assert_not_run_no_value(m)
                for m in (res["neutral_point"], res["static_margin"],
                          res["trim"]):
                    assert m.get("value") is None
                assert res["conventions"]["status"] != "PASS"
                assert all(c["stability"]["status"] in ("NOT_RUN", "FAIL")
                           for c in res["cases"])

        # Builder rejects incomplete/duplicate/unmatched/error inputs; it
        # never issues a credential for a partial or ambiguous set.
        c0 = plan["cases"][0]["case_id"]
        ghost = copy.deepcopy(snaps[0])
        ghost["case"]["case_id"] = "ghost_case"
        ghost["case"]["name"] = "ghost_case"
        ghost["case"]["study"]["case_id"] = "ghost_case"
        ghost["case"]["study"]["config_name"] = "ghost_case"
        ghost["case_id"] = "ghost_case"
        dup_conflict = copy.deepcopy(snaps[0])
        dup_conflict["extra_tag"] = "conflicting duplicate"
        missing_mapping = {c["case_id"]: copy.deepcopy(s)
                           for c, s in zip(plan["cases"][:-1], snaps[:-1])}
        bad_inputs = {
            "empty_list": [],
            "empty_mapping": {},
            "empty_wrapper_list": {"snapshots": []},
            "empty_wrapper_mapping": {"snapshots": {}},
            "not_alignable": "not-a-snapshot-input",
            "missing_list": snaps[:-1],
            "missing_mapping": missing_mapping,
            "missing_wrapper": {"snapshots": snaps[:-1]},
            "duplicate_identical": snaps + [copy.deepcopy(snaps[0])],
            "duplicate_conflicting": snaps + [dup_conflict],
            "unmatched_extra": snaps + [ghost],
            "error_record": [{"error": "read failed", "case_id": c0}] + snaps[1:],
            "wrapper_error": {"snapshots": snaps[1:],
                              "errors": [{"error": "read failed", "case_id": c0}]},
            "wrapper_error_duplicate": {
                "snapshots": snaps,
                "errors": [{"error": "read failed", "case_id": c0}]},
        }
        for label, bad in bad_inputs.items():
            try:
                ST.build_sign_convention_confirmation(
                    plan, bad, confirmed_by="operator:shapes",
                    source="operator_confirmed", confirmed_at=_utc_iso(-1))
            except ValueError:
                pass
            else:
                raise AssertionError(f"builder accepted invalid input: {label}")


def test_p0_validator_snapshot_digest_coverage_unknown_duplicate_and_tamper():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_digest")
        cids = [c["case_id"] for c in plan["cases"]]
        c0 = cids[0]
        base = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:digest",
            source="operator_confirmed", confirmed_at=_utc_iso(-1))

        def invalid(label, mutate, expected_reason=None):
            cred = copy.deepcopy(base)
            mutate(cred)
            res = ST.analyze_static_stability(
                plan, snaps, trim_alpha_deg=0.0,
                sign_convention_confirmation=cred)
            assert res["status"] == "FAIL", (label, res["status"])
            assert res["ok"] is False and res["needs_input"] is True
            audit = res["sign_convention_confirmation"]
            assert audit["status"] == "INVALID", (label, audit["status"])
            assert any(i.get("code") == "invalid_sign_convention_confirmation"
                       for i in res["input_issues"]), label
            if expected_reason is not None:
                assert any(expected_reason in r for r in audit["reasons"]), (
                    label, audit["reasons"])
            for m in res["derivatives"].values():
                _assert_not_run_no_value(m)
            for m in (res["neutral_point"], res["static_margin"],
                      res["trim"]):
                assert m.get("value") is None, (label, m.get("value"))
            assert all(c["stability"]["status"] in ("NOT_RUN", "FAIL")
                       for c in res["cases"]), label
            return audit

        # Entire digest map missing / wrong empty shapes / invalid type.
        invalid("missing_attr",
                lambda c: c["target"].pop("snapshot_sha256"),
                "confirmation_snapshot_digest_coverage_missing")
        for tag, value in (("none", None), ("dict", {}), ("list", [])):
            invalid(f"bad_whole_shape_{tag}",
                    lambda c, v=value: c["target"].__setitem__("snapshot_sha256", v),
                    "confirmation_snapshot_digest_coverage_missing")
        invalid("bad_whole_shape_int",
                lambda c: c["target"].__setitem__("snapshot_sha256", 7),
                "confirmation_snapshot_sha256_invalid_type")
        # Non-empty mapping missing one plan case.
        invalid("missing_case",
                lambda c: c["target"]["snapshot_sha256"].pop(cids[4]),
                f"confirmation_snapshot_coverage_missing:{cids[4]}")
        invalid("unknown_id",
                lambda c: c["target"]["snapshot_sha256"].__setitem__("ghost", "a" * 64),
                "confirmation_snapshot_id_unknown:ghost")
        # Per-case empty / non-string / malformed digest values.
        for tag, bad_val in (("none", None), ("empty", ""), ("int", 123)):
            invalid(f"missing_digest_{tag}",
                    lambda c, v=bad_val: c["target"]["snapshot_sha256"].__setitem__(c0, v),
                    f"confirmation_snapshot_digest_missing:{c0}")
        for tag, bad_val in (("zzz", "zzz"), ("g64", "g" * 64),
                             ("short63", "a" * 63)):
            invalid(f"malformed_digest_{tag}",
                    lambda c, v=bad_val: c["target"]["snapshot_sha256"].__setitem__(c0, v),
                    f"confirmation_snapshot_sha256_mismatch:{c0}")
        # List-form digest entries: duplicate identical OR conflict is INVALID.
        entries = [{"case_id": cid, "sha256": digest}
                   for cid, digest in base["target"]["snapshot_sha256"].items()]

        def dup_identical(c):
            c["target"]["snapshot_sha256"] = entries + [
                {"case_id": c0, "sha256": base["target"]["snapshot_sha256"][c0]}]
        audit_dup = invalid("duplicate_identical_entries", dup_identical,
                            f"confirmation_snapshot_digest_duplicate:{c0}")
        assert not any("conflict" in r for r in audit_dup["reasons"])

        def dup_conflict(c):
            c["target"]["snapshot_sha256"] = entries + [
                {"case_id": c0, "sha256": "0" * 64}]
        invalid("duplicate_conflicting_entries", dup_conflict,
                f"confirmation_snapshot_sha256_duplicate_conflict:{c0}")

        def missing_entry_id(c):
            c["target"]["snapshot_sha256"] = [
                {"sha256": "a" * 64}] + entries[1:]
        invalid("entry_missing_id", missing_entry_id,
                "confirmation_snapshot_digest_entry_missing_id")

        def invalid_entry(c):
            c["target"]["snapshot_sha256"] = ["bad-entry"] + entries[1:]
        invalid("entry_invalid", invalid_entry,
                "confirmation_snapshot_digest_entry_invalid")

        # Actual supplied snapshot change (even arbitrary extra tag) is caught.
        tampered = copy.deepcopy(snaps)
        tampered[3]["arbitrary_tag"] = "only-a-tag-modified"
        res_t = ST.analyze_static_stability(
            plan, tampered, trim_alpha_deg=0.0,
            sign_convention_confirmation=base)
        assert res_t["status"] == "FAIL"
        audit_t = res_t["sign_convention_confirmation"]
        assert audit_t["status"] == "INVALID"
        assert f"confirmation_snapshot_sha256_mismatch:{cids[3]}" in audit_t["reasons"]
        for m in res_t["derivatives"].values():
            _assert_not_run_no_value(m)
        assert res_t["static_margin"]["value"] is None
        assert res_t["trim"]["value"] is None


def test_p0_finite_validity_builder_analyze_policy_and_audit_scope():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_validity")
        assert ST.CONFIRMATION_DEFAULT_VALIDITY_HOURS == 4.0
        assert ST.CONFIRMATION_MAX_VALIDITY_HOURS == 24.0

        # Default TTL: confirmed_at + 4h, finite expiry, explicit audit scope.
        confirmed = _utc_iso(-2.0)
        cred = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:validity",
            source="operator_confirmed", confirmed_at=confirmed)
        assert cred["expires_at"]
        dt_c = datetime.fromisoformat(cred["confirmed_at"].replace("Z", "+00:00"))
        dt_e = datetime.fromisoformat(cred["expires_at"].replace("Z", "+00:00"))
        assert dt_e - dt_c == timedelta(hours=4.0)
        assert cred["expires_at"] != cred["confirmed_at"]
        assert cred["assertion_scope"] == (
            "local_operator_audit_assertion_not_cryptographic_signature_or_authenticated_identity")
        note = cred["audit_note"].lower()
        assert "local operator audit assertion only" in note
        assert "not a signature/mac" in note
        assert "authenticated user identity" in note

        # validity_hours valid positive decimal/integer values.
        for hours, conf_at in ((1.5, _utc_iso(-1.0)), (24.0, _utc_iso(-1.0))):
            c = ST.build_sign_convention_confirmation(
                plan, snaps, confirmed_by="operator:validity",
                source="user_confirmed", confirmed_at=conf_at,
                validity_hours=hours)
            dtc = datetime.fromisoformat(c["confirmed_at"].replace("Z", "+00:00"))
            dte = datetime.fromisoformat(c["expires_at"].replace("Z", "+00:00"))
            assert dte - dtc == timedelta(hours=hours)
            assert "assertion_scope" in c and "audit_note" in c
        # Builder rejects invalid TTL and explicit bad/expired/too-far expiry.
        invalid_builder = [
            {"validity_hours": 0}, {"validity_hours": -1},
            {"validity_hours": 25}, {"validity_hours": float("nan")},
            {"validity_hours": True},
            {"confirmed_at": _utc_iso(-3.0), "expires_at": _utc_iso(-1.0)},
            {"confirmed_at": _utc_iso(-1.0), "expires_at": _utc_iso(-2.0)},
            {"confirmed_at": _utc_iso(-1.0), "expires_at": _utc_iso(25.0)},
            {"expires_at": "2026-12-19T10:00:00"},
            {"expires_at": "not-a-timestamp"},
            {"expires_at": "2026-13-99T10:00:00Z"},
        ]
        for kwargs in invalid_builder:
            kw = {"confirmed_by": "operator:validity",
                  "source": "operator_confirmed",
                  "confirmed_at": _utc_iso(-1.0)}
            kw.update(kwargs)
            try:
                ST.build_sign_convention_confirmation(plan, snaps, **kw)
            except ValueError:
                pass
            else:
                raise AssertionError(f"builder accepted invalid validity: {kwargs}")

        # Valid explicit expires_at within 24h; analyze PASS + policy audit.
        cred_explicit = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:validity",
            source="operator_confirmed", confirmed_at=_utc_iso(-1.0),
            expires_at=_utc_iso(1.0))
        res = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_explicit)
        assert res["status"] == "PASS" and res["ok"] is True
        audit = res["sign_convention_confirmation"]
        assert audit["status"] == "VALID"
        assert audit["expires_at"] == cred_explicit["expires_at"]
        assert audit["confirmed_at"] == cred_explicit["confirmed_at"]
        assert audit["assertion_scope"] == cred_explicit["assertion_scope"]
        assert "not a signature/mac" in audit["audit_note"].lower()
        vp = audit["validity_policy"]
        assert vp["finite_expiry_required"] is True
        assert vp["max_validity_hours"] == 24.0
        assert vp["default_validity_hours"] == 4.0
        assert res["conventions"]["confirmation"]["assertion_scope"] == (
            cred_explicit["assertion_scope"])

        def invalid_expiry(label, mutate, expected_reason):
            c = copy.deepcopy(cred_explicit)
            mutate(c)
            r = ST.analyze_static_stability(
                plan, snaps, trim_alpha_deg=0.0,
                sign_convention_confirmation=c)
            assert r["status"] == "FAIL", (label, r["status"])
            assert r["ok"] is False and r["needs_input"] is True
            aud = r["sign_convention_confirmation"]
            assert aud["status"] == "INVALID", (label, aud["status"])
            assert expected_reason in aud["reasons"], (label, aud["reasons"])
            for m in r["derivatives"].values():
                _assert_not_run_no_value(m)
            assert r["static_margin"]["value"] is None
            assert r["trim"]["value"] is None
            return aud

        invalid_expiry("missing_expiry",
                       lambda c: c.pop("expires_at"),
                       "confirmation_expires_at_missing")
        invalid_expiry("none_expiry",
                       lambda c: c.__setitem__("expires_at", None),
                       "confirmation_expires_at_missing")
        invalid_expiry("expired",
                       lambda c: c.update(confirmed_at=_utc_iso(-4.0),
                                          expires_at=_utc_iso(-1.0)),
                       "confirmation_expired")
        invalid_expiry("too_far",
                       lambda c: c.update(confirmed_at=_utc_iso(-1.0),
                                          expires_at=_utc_iso(25.0)),
                       "confirmation_expires_at_too_far")
        aud_before = invalid_expiry(
            "before_confirmed",
            lambda c: c.update(confirmed_at=_utc_iso(-1.0),
                               expires_at=_utc_iso(-2.0)),
            "confirmation_expires_before_confirmed_at")
        assert "confirmation_expired" in aud_before["reasons"]
        invalid_expiry("naive_expiry",
                       lambda c: c.__setitem__("expires_at", "2026-12-19T10:00:00"),
                       "confirmation_expires_at_invalid_or_naive")
        invalid_expiry("invalid_expiry",
                       lambda c: c.__setitem__("expires_at", "not-a-date"),
                       "confirmation_expires_at_invalid_or_naive")

        # valid_until alias is accepted when expires_at is absent.
        c_alias = copy.deepcopy(cred_explicit)
        c_alias.pop("expires_at")
        c_alias["valid_until"] = _utc_iso(2.0)
        r_alias = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=c_alias)
        assert r_alias["status"] == "PASS"
        assert r_alias["sign_convention_confirmation"]["status"] == "VALID"

        # Configurable max validity policy: 2h accepts now+1h expiry, 0.5h
        # rejects it; invalid policy values raise ValueError.
        r_max_ok = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_explicit,
            confirmation_max_validity_hours=2.0)
        assert r_max_ok["status"] == "PASS"
        assert r_max_ok["sign_convention_confirmation"]["validity_policy"][
            "max_validity_hours"] == 2.0
        r_max_bad = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_explicit,
            confirmation_max_validity_hours=0.5)
        assert r_max_bad["status"] == "FAIL"
        assert r_max_bad["sign_convention_confirmation"]["status"] == "INVALID"
        assert "confirmation_expires_at_too_far" in r_max_bad[
            "sign_convention_confirmation"]["reasons"]
        for bad_max in (0, -1, float("nan"), float("inf"), True, "24"):
            try:
                ST.analyze_static_stability(
                    plan, snaps, trim_alpha_deg=0.0,
                    sign_convention_confirmation=cred_explicit,
                    confirmation_max_validity_hours=bad_max)
            except ValueError:
                pass
            else:
                raise AssertionError(f"invalid max validity accepted: {bad_max!r}")


def test_p2_future_past_confirmed_at_clamp_and_audit_echo_tamper():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        plan, snaps = _pending_plan_and_snapshots(td / "p0_p2")

        # A future confirmed_at inside the bounded clock tolerance with the
        # maximum TTL is clamped to now+24h; the credential it issues must be
        # immediately VALID, never self-rejected as too_far by the validator.
        now_before = datetime.now(timezone.utc)
        cred_future = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:p2",
            source="operator_confirmed", confirmed_at=_utc_iso(0.02),
            validity_hours=24.0)
        now_after = datetime.now(timezone.utc)
        exp_dt = datetime.fromisoformat(
            cred_future["expires_at"].replace("Z", "+00:00"))
        assert exp_dt <= now_after + timedelta(
            hours=ST.CONFIRMATION_MAX_VALIDITY_HOURS, seconds=1.0)
        assert exp_dt > now_before, "issued expiry must not already be past"
        res_future = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_future)
        assert res_future["status"] == "PASS", (
            res_future["status"], res_future.get("sign_convention_confirmation", {}).get("reasons"))
        assert res_future["ok"] is True and res_future["needs_input"] is False
        assert res_future["sign_convention_confirmation"]["status"] == "VALID"
        assert res_future["sign_convention_confirmation"]["reasons"] == []
        assert math.isclose(res_future["trim"]["value"], -2.5, rel_tol=1e-12)

        # Future confirmed_at beyond the clock tolerance is refused.
        for off in (1.0, 23.0, 24.0, 25.0):
            try:
                ST.build_sign_convention_confirmation(
                    plan, snaps, confirmed_by="operator:p2",
                    source="operator_confirmed",
                    confirmed_at=_utc_iso(off))
            except ValueError:
                pass
            else:
                raise AssertionError(
                    f"far-future confirmed_at accepted: +{off}h")

        # Past confirmed_at is acceptable only while its derived expiry is
        # still in the future; stale signed-now-past credentials are refused.
        cred_past = ST.build_sign_convention_confirmation(
            plan, snaps, confirmed_by="operator:p2",
            source="operator_confirmed", confirmed_at=_utc_iso(-1.0))
        res_past = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_past)
        assert res_past["status"] == "PASS"
        assert res_past["sign_convention_confirmation"]["status"] == "VALID"
        for off in (-4.0, -5.0, -24.0, -50000.0):
            try:
                ST.build_sign_convention_confirmation(
                    plan, snaps, confirmed_by="operator:p2",
                    source="operator_confirmed",
                    confirmed_at=_utc_iso(off))
            except ValueError:
                pass
            else:
                raise AssertionError(
                    f"stale past confirmed_at issued credential: {off}h")
        # Explicit expires_at still cannot exceed now+24h or be in the past.
        for exp in (_utc_iso(24.01), _utc_iso(-0.01)):
            try:
                ST.build_sign_convention_confirmation(
                    plan, snaps, confirmed_by="operator:p2",
                    source="operator_confirmed", confirmed_at=_utc_iso(-0.5),
                    expires_at=exp)
            except ValueError:
                pass
            else:
                raise AssertionError(f"invalid explicit expiry accepted: {exp}")

        # Audit fields are echoed verbatim at result top level and conventions.
        res = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=cred_past)
        audit = res["sign_convention_confirmation"]
        assert audit["assertion_scope"] == cred_past["assertion_scope"]
        assert audit["audit_note"] == cred_past["audit_note"]
        assert res["conventions"]["confirmation"]["assertion_scope"] == (
            cred_past["assertion_scope"])
        assert res["conventions"]["confirmation"]["audit_note"] == (
            cred_past["audit_note"])
        assert "LOCAL OPERATOR AUDIT assertion only" in audit["audit_note"]
        assert "NOT a cryptographic signature/MAC" in audit["audit_note"]
        assert "authenticated user identity" in audit["audit_note"]
        assert "local_operator_audit_assertion" in audit["assertion_scope"]
        assert "not_cryptographic_signature" in audit["assertion_scope"]

        # Tampered audit claims abort validation with explicit mismatch reasons.
        for field, reason in (
                ("assertion_scope", "confirmation_assertion_scope_mismatch"),
                ("audit_note", "confirmation_audit_note_mismatch")):
            bad = copy.deepcopy(cred_past)
            bad[field] = "forged non-canonical audit claim"
            r = ST.analyze_static_stability(
                plan, snaps, trim_alpha_deg=0.0,
                sign_convention_confirmation=bad)
            assert r["status"] == "FAIL" and r["ok"] is False
            assert r["needs_input"] is True
            baud = r["sign_convention_confirmation"]
            assert baud["status"] == "INVALID"
            assert reason in baud["reasons"], (field, baud["reasons"])
            for m in r["derivatives"].values():
                _assert_not_run_no_value(m)
            assert r["static_margin"]["value"] is None
            assert r["trim"]["value"] is None

        # Older/manual credentials without optional audit fields still work;
        # result echoes the canonical audit fields, not blank/forged ones.
        legacy_cred = copy.deepcopy(cred_past)
        legacy_cred.pop("assertion_scope")
        legacy_cred.pop("audit_note")
        r_legacy = ST.analyze_static_stability(
            plan, snaps, trim_alpha_deg=0.0,
            sign_convention_confirmation=legacy_cred)
        assert r_legacy["status"] == "PASS"
        laudit = r_legacy["sign_convention_confirmation"]
        assert laudit["status"] == "VALID"
        assert laudit["assertion_scope"] == cred_past["assertion_scope"]
        assert laudit["audit_note"] == cred_past["audit_note"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all stability tests passed ({len(fns)})")
