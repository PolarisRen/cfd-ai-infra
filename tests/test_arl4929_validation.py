"""Offline pure self-tests for cfdautopipe.arl4929_validation (no Fluent/heavy I/O).

Standalone script (same convention as other tests): python tests/test_arl4929_validation.py
"""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from cfdautopipe import arl4929_validation as V  # noqa: E402


def _close(a, b, *, rel=1e-9, abs_tol=1e-15):
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


def test_paper_reference_values_flags_and_citations():
    p = V.PAPER_REFERENCE
    assert p["static_coefficients"] == {
        "CX": 0.2866, "CXb": 0.1853, "CXf": 0.1013, "CY": -0.0114, "CN": 0.0837,
        "Cl": -0.0179, "Cm": 0.1772, "Cn": -0.0043, "xcp_cal": 1.9183,
    }
    assert p["derivative_coefficients_optional"]["Cnp_alpha"] == -0.3926
    assert p["derivative_coefficients_optional"]["Cmq_plus_Cm_alphadot"] == -30.06
    assert p["table_A1"]["pdf_page"] == 34 and p["table_A1"]["printed_page"] == 26
    assert p["table_A2"]["pdf_page"] == 35 and p["table_A2"]["printed_page"] == 27
    assert p["moment_reference_point"]["cal_from_nose"] == 4.036
    f = V.PAPER_REFERENCE_FLAGS
    assert f["reference_kind"] == "adjacent_cfd_reference"
    assert f["is_experimental_measurement"] is False
    assert f["is_validation_level"] is False
    assert f["geometry_pointwise_identity_confirmed"] is False
    assert f["not_for_convergence_criteria"] is True
    assert "k-epsilon-R" in f["paper_turbulence_model"]
    assert "Spalart-Allmaras" in f["our_managed_model"]
    assert V.EVIDENCE_PDF["sha256"].startswith("22929564") and V.EVIDENCE_PDF["sha256"].endswith("D0AC5")
    tc = V.TARGET_CASE
    assert tc["tail"] == "SB" and tc["mach"] == 0.60 and tc["alpha_deg"] == 2.0
    assert tc["spin_pd_over_2V"] == 0.315 and tc["T_K"] == 288.15 and tc["p_Pa"] == 101325.0
    assert abs(tc["area_m2"] - math.pi / 4.0) < 1e-15
    assert abs(tc["q_times_area_N"] - V.QA_N) < 1e-9
    assert V.MOMENT_REFERENCE_POINT_M == [4.036, 0.0, 0.0]


def test_paper_internal_consistency_identities():
    pc = V.PAPER_REFERENCE["static_coefficients"]
    pd = V.PAPER_REFERENCE["derivative_coefficients_optional"]
    a = math.radians(2.0)
    assert abs(pc["CN"] - pd["CN_alpha"] * a) < 2e-4
    assert abs(pc["Cm"] - pd["Cm_alpha"] * a) < 3e-4
    assert abs(pc["Cl"] - pd["Clp"] * 0.315) < 1e-4
    assert abs(pc["Cn"] - pd["Cnp_alpha"] * 0.315 * a) < 3e-5
    assert abs(pc["CY"] - pd["CYp_alpha"] * 0.315 * a) < 5e-5
    assert abs(pc["xcp_cal"] - (4.036 - pd["Cm_alpha"] / pd["CN_alpha"])) < 2e-4


def test_freestream_direction_and_wind_axes_known_values_and_orthonormal():
    a = math.radians(2.0)
    c, s = math.cos(a), math.sin(a)
    assert V.freestream_direction(0.0) == [1.0, 0.0, 0.0]
    d2 = V.freestream_direction(2.0)
    assert abs(d2[0] - 0.9993908270190958) < 1e-15
    assert abs(d2[1] - 0.03489949670250097) < 1e-15 and d2[2] == 0.0
    dm = V.freestream_direction(2.0, sign=-1.0)
    assert abs(dm[1] + s) < 1e-15
    ax = V.wind_axes(2.0)
    d, n, l = ax["flow_direction"], ax["normal_direction"], ax["lateral_direction"]
    assert max(abs(d[i] - [c, s, 0.0][i]) for i in range(3)) < 1e-15
    assert max(abs(n[i] - [-s, c, 0.0][i]) for i in range(3)) < 1e-15
    assert l == [0.0, 0.0, 1.0]
    for v in (d, n, l):
        assert abs(sum(x * x for x in v) - 1.0) < 1e-15
    assert abs(sum(d[i] * n[i] for i in range(3))) < 1e-15
    assert abs(sum(d[i] * l[i] for i in range(3))) < 1e-15
    assert abs(sum(n[i] * l[i] for i in range(3))) < 1e-15
    cr = [d[1] * n[2] - d[2] * n[1], d[2] * n[0] - d[0] * n[2], d[0] * n[1] - d[1] * n[0]]
    assert max(abs(cr[i] - l[i]) for i in range(3)) < 1e-15
    ax0 = V.wind_axes(0.0)
    assert ax0["flow_direction"] == [1.0, 0.0, 0.0]
    assert ax0["normal_direction"] == [0.0, 1.0, 0.0]
    assert ax0["lateral_direction"] == [0.0, 0.0, 1.0]
    assert ax["needs_confirmation"]


def test_synthetic_force_conversion_known_values_and_roundtrip():
    a = math.radians(2.0)
    c, s = math.cos(a), math.sin(a)
    F = [1000.0, 100.0, 50.0]
    qa = 2000.0
    conv = V.coefficients_from_total_force(F, qa, 2.0)
    assert abs(conv["wind_axis_coefficients"]["wind_CD"] - (1000 * c + 100 * s) / qa) < 1e-15
    assert abs(conv["wind_axis_coefficients"]["wind_CN"] - (-1000 * s + 100 * c) / qa) < 1e-15
    assert abs(conv["wind_axis_coefficients"]["wind_CY"] - 50.0 / qa) < 1e-15
    assert conv["body_coefficients"] == {"body_Cx": 0.5, "body_Cy": 0.05, "body_Cz": 0.025}
    d, n, l = conv["flow_direction"], conv["normal_direction"], conv["lateral_direction"]
    CD, CNw, CYw = (conv["wind_axis_coefficients"][k] for k in ("wind_CD", "wind_CN", "wind_CY"))
    reconstructed = [qa * (CD * d[i] + CNw * n[i] + CYw * l[i]) for i in range(3)]
    assert max(abs(reconstructed[i] - F[i]) for i in range(3)) < 1e-12
    c0 = V.coefficients_from_total_force(F, qa, 0.0)
    assert _close(c0["wind_axis_coefficients"]["wind_CD"], F[0] / qa, abs_tol=1e-15)
    assert _close(c0["wind_axis_coefficients"]["wind_CN"], F[1] / qa, abs_tol=1e-15)


def test_synthetic_moment_shift_and_inverse_and_point_force():
    F = [1000.0, 100.0, 50.0]
    M_old = [10.0, 20.0, 30.0]
    r_old = [0.0, 0.0, 0.0]
    r_new = [4.036, 0.0, 0.0]
    sh = V.shift_moment(M_old, F, r_old, r_new)
    expected = [10.0, 20.0 + 4.036 * 50.0, 30.0 - 4.036 * 100.0]
    assert sh["status"] == "computed"
    assert max(abs(sh["moment_new_Nm"][i] - expected[i]) for i in range(3)) < 1e-12
    assert _close(sh["delta_moment_Nm"][0], 0.0, abs_tol=1e-12)
    assert _close(sh["delta_moment_Nm"][1], 4.036 * 50.0, abs_tol=1e-12)
    assert _close(sh["delta_moment_Nm"][2], -4.036 * 100.0, abs_tol=1e-12)
    back = V.shift_moment(sh["moment_new_Nm"], F, r_new, r_old)
    assert max(abs(back["moment_new_Nm"][i] - M_old[i]) for i in range(3)) < 1e-12
    rF = [4.036, 0.0, 0.0]
    M_old_pf = [0.0, -rF[0] * F[2], rF[0] * F[1]]
    sh_pf = V.shift_moment(M_old_pf, F, r_old, rF)
    assert max(abs(x) for x in sh_pf["moment_new_Nm"]) < 1e-9
    r_old_g, r_new_g, rF_g = [0.1, -0.2, 0.3], [1.5, 0.4, -0.7], [2.0, 1.0, -0.5]
    Fg = [3.0, -4.0, 5.0]

    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

    M_old_g = cross([rF_g[i] - r_old_g[i] for i in range(3)], Fg)
    M_new_g = cross([rF_g[i] - r_new_g[i] for i in range(3)], Fg)
    got = V.shift_moment(M_old_g, Fg, r_old_g, r_new_g)["moment_new_Nm"]
    assert max(abs(got[i] - M_new_g[i]) for i in range(3)) < 1e-12
    assert sh["moment_new_Nm"][0] == M_old[0]


def test_real_a3_medium_shift_arithmetic_regression_only():
    """Arithmetic regression on real medium A3 raw vectors; NOT an alpha=2 comparison value."""
    F = [11446.41503056615, 178.9302843452876, 158.80125160644388]
    M = [544.4161524080223, -1215.1279920084582, 479.02967148934385]
    sh = V.shift_moment(M, F, [0.0, 0.0, 0.0], V.MOMENT_REFERENCE_POINT_M)
    assert sh["moment_new_Nm"][0] == M[0]
    assert _close(sh["moment_new_Nm"][1], -574.2061405248508, abs_tol=1e-9)
    assert _close(sh["moment_new_Nm"][2], -243.13295612823674, abs_tol=1e-9)
    mc = V.moment_coefficients(sh["moment_new_Nm"], V.QA_N, V.MOMENT_LENGTH_M)
    assert _close(mc["CMx"], 0.027147131274075635, abs_tol=1e-12)
    assert _close(mc["CMy"], -0.028632599173004893, abs_tol=1e-12)
    assert _close(mc["CMz"], -0.012123744396401665, abs_tol=1e-12)
    c0 = V.coefficients_from_total_force(F, V.QA_N, 0.0)
    assert _close(c0["wind_axis_coefficients"]["wind_CD"], 0.5707716974926272, abs_tol=1e-12)
    assert _close(c0["wind_axis_coefficients"]["wind_CN"], 0.008922299414784273, abs_tol=1e-12)
    assert V.EXISTING_A3_NOT_APPLICABLE["applicable_as_alpha2_reference_value"] is False


def _measured_force_section(F):
    p = [F[i] * 0.6 for i in range(3)]
    v = [F[i] - p[i] for i in range(3)]
    t = [p[i] + v[i] for i in range(3)]
    return {"status": "measured", "used_zone_key": V.WALL_ZONE, "pressure_force_N": p, "viscous_force_N": v, "total_force_N": t}


def _measured_moment_section(M, center=(0.0, 0.0, 0.0)):
    p = [M[0] * 0.5, M[1] * 0.5, M[2] * 0.5]
    v = [M[i] - p[i] for i in range(3)]
    return {"status": "measured", "used_zone_key": V.WALL_ZONE, "center_m": list(center), "pressure_moment_Nm": p, "viscous_moment_Nm": v, "total_moment_Nm": list(M)}


def test_raw_extraction_fail_closed_and_consistency():
    F = [2000.0, 100.0, 50.0]
    M = [400.0, -100.0, 200.0]
    fs, ms = _measured_force_section(F), _measured_moment_section(M)
    raw = V.extract_a3_raw_sections(fs, ms)
    assert raw["status"] == "ok"
    assert max(abs(raw["total_force_N"][i] - F[i]) for i in range(3)) < 1e-12
    assert raw["moment_center_m"] == [0.0, 0.0, 0.0]
    assert V.extract_a3_raw_sections(fs, None)["status"] == "needs_data"
    assert V.extract_a3_raw_sections(None, ms)["status"] == "needs_data"
    bad = copy.deepcopy(fs); bad["status"] = "unavailable"
    assert V.extract_a3_raw_sections(bad, ms)["status"] == "needs_data"
    ms_no_center = copy.deepcopy(ms); ms_no_center.pop("center_m")
    r = V.extract_a3_raw_sections(fs, ms_no_center)
    assert r["status"] == "needs_data" and any("center_m" in m for m in r["missing"])
    badf = copy.deepcopy(fs); badf["total_force_N"] = [fs["total_force_N"][0] + 1.0, fs["total_force_N"][1], fs["total_force_N"][2]]
    r2 = V.extract_a3_raw_sections(badf, ms)
    assert r2["status"] == "needs_data" and any("consistency" in m for m in r2["missing"])
    doc = {"wall": {"forces": fs, "moment": ms}}
    assert V.extract_a3_raw_from_document(doc)["status"] == "ok"
    assert V.extract_a3_raw_from_document({"wall": {"forces": fs}})["status"] == "needs_data"


def test_paper_conversion_requires_confirmed_mapping_and_fails_closed():
    F = [2000.0, 100.0, 50.0]
    M = [400.0, -100.0, 200.0]
    r = V.convert_total_force_moment_to_paper(F, M, [0.0, 0.0, 0.0])
    assert r["status"] == "needs_data" and "paper_axis_mapping" in r["missing"]
    assert "paper_coefficients" not in r
    assert "computed_vector_quantities" in r and "body_Cy" in r["computed_vector_quantities"]
    cand = V.candidate_axis_mapping(0)
    assert cand["confirmed"] is False
    r2 = V.convert_total_force_moment_to_paper(F, M, [0.0, 0.0, 0.0], axis_mapping=cand)
    assert r2["status"] == "needs_data" and any("confirmed" in m for m in r2["missing"])
    bad = copy.deepcopy(cand); bad["confirmed"] = True; bad["CN"]["quantity"] = "bogus"
    assert V.convert_total_force_moment_to_paper(F, M, [0.0, 0.0, 0.0], axis_mapping=bad)["status"] == "needs_data"
    r3 = V.convert_a3_raw_section_to_paper(None, None)
    assert r3["status"] == "needs_data"


def test_paper_conversion_with_explicit_mapping_computes_all_six():
    F = [2000.0, 100.0, 50.0]
    M = [400.0, -100.0, 200.0]
    m = copy.deepcopy(V.candidate_axis_mapping(0)); m["confirmed"] = True
    r = V.convert_total_force_moment_to_paper(F, M, [0.0, 0.0, 0.0], alpha_deg=2.0, axis_mapping=m)
    assert r["status"] == "computed_under_supplied_mapping"
    pc = r["paper_coefficients"]
    assert set(["CX", "CN", "CY", "Cl", "Cm", "Cn"]).issubset(pc)
    assert r["mapping_confirmed_by_caller"] is True and r["still_not_validated"] is True
    assert _close(pc["Cl"], 400.0 / (V.QA_N * 1.0), rel=1e-12)
    assert _close(pc["CX"], 2000.0 / V.QA_N, rel=1e-12)
    deltay = 4.036 * F[2]
    deltaz = -4.036 * F[1]
    assert _close(pc["Cm"], (M[1] + deltay) / V.QA_N, rel=1e-12)
    assert _close(pc["Cn"], (M[2] + deltaz) / V.QA_N, rel=1e-12)
    assert "xcp" in r and r["xcp"]["formula"].startswith("xcp = x_ref - Cm/CN")
    assert r["secant_derivatives"]["Cmq_plus_Cm_alphadot"]["status"] == "not_run"


def test_xcp_and_secant_derivatives_and_pitch_damping_not_run():
    pc = V.PAPER_REFERENCE["static_coefficients"]
    x = V.xcp_from_coefficients(pc["Cm"], pc["CN"])
    assert x["status"] == "computed" and _close(x["xcp_cal"], 1.9183, abs_tol=1e-3)
    assert V.xcp_from_coefficients(0.0, 0.0)["status"] == "needs_data"
    sec = V.secant_derivatives(pc, 2.0, 0.315)
    assert sec["status"] == "computed" and sec["kind"] == "single_point_secant_approximation"
    vals = sec["values"]
    assert _close(vals["CNα_secant"], pc["CN"] / math.radians(2.0), rel=1e-12)
    assert _close(vals["Clp_secant"], pc["Cl"] / 0.315, rel=1e-12)
    assert _close(vals["Cnpα_secant"], pc["Cn"] / (0.315 * math.radians(2.0)), rel=1e-12)
    assert sec["Cmq_plus_Cm_alphadot"]["status"] == "not_run"
    assert V.secant_derivatives(pc, 0.0, 0.315)["status"] == "needs_data"


def _good_history():
    common = {"CX": 0.2866, "CN": 0.0837, "Cm": 0.1772, "Cl": -0.0179, "Cn": -0.0043}
    residuals = {k: 1.0e-4 for k in ("continuity", "x-velocity", "y-velocity", "z-velocity", "energy")}
    return [{"iteration": it, **common, "residuals": dict(residuals)} for it in (100, 200, 475, 500, 525, 550, 575, 600)]


def _good_residuals():
    keys = V.CONVERGENCE_CRITERIA["residuals"]["required_keys"]
    return {k: 1.0 for k in keys}, {k: 1.0e-4 for k in keys}


def test_convergence_pass_and_failure_modes_never_use_paper_values_in_gate():
    r0, r1 = _good_residuals()
    yp = {"distribution_status": "measured", "max": 0.45}
    ok = V.evaluate_convergence(_good_history(), residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=0.5, y_plus=yp)
    assert ok["converged"] is True and ok["paper_reference_used_in_gate"] is False
    assert ok["criteria"]["mass_imbalance"]["passed"] is True
    bad_r = V.evaluate_convergence(_good_history(), residuals_initial=r0, residuals_final={k: 1e-2 for k in r0}, mass_imbalance_pct=0.5, y_plus=yp)
    assert bad_r["converged"] is False and bad_r["criteria"]["residuals"]["passed"] is False
    h = _good_history(); h[-1]["CX"] = h[-1]["CX"] * 1.006
    bad_cx = V.evaluate_convergence(h, residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=0.5, y_plus=yp)
    assert bad_cx["converged"] is False
    assert bad_cx["criteria"]["force_moment_stability"]["relative_excursion_pct"]["CX"] > 0.5
    h = _good_history(); h[-1]["Cn"] = h[-1]["Cn"] + 6e-4
    bad_cn = V.evaluate_convergence(h, residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=0.5, y_plus=yp)
    assert bad_cn["converged"] is False and bad_cn["criteria"]["cn_stability"]["passed"] is False
    bad_m = V.evaluate_convergence(_good_history(), residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=1.01, y_plus=yp)
    assert bad_m["converged"] is False and bad_m["criteria"]["mass_imbalance"]["passed"] is False
    agg = {"area_weighted_avg": 0.405106, "facet_max": 0.449743}
    bad_y = V.evaluate_convergence(_good_history(), residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=0.5, y_plus=agg)
    assert bad_y["converged"] is False and "y_plus distribution" in bad_y["missing"]
    miss = V.evaluate_convergence(_good_history(), mass_imbalance_pct=0.5, y_plus=yp)
    assert miss["converged"] is False and "residuals_initial/residuals_final" in miss["criteria"]["residuals"]["missing"]
    short = V.evaluate_convergence([{"iteration": 600, "CX": 0.2866, "CN": 0.0837, "Cm": 0.1772, "Cl": -0.0179, "Cn": -0.0043}],
                                   residuals_initial=r0, residuals_final=r1, mass_imbalance_pct=0.5, y_plus=yp)
    assert short["converged"] is False and short["criteria"]["force_moment_stability"]["passed"] is False
    assert miss["label"] == "bounded_unconverged" and miss["paper_reference_used_in_gate"] is False


def test_existing_a3_not_applicable_and_existing_entry_gap_snapshot():
    na = V.EXISTING_A3_NOT_APPLICABLE
    assert na["applicable_as_alpha2_reference_value"] is False
    joined = " ".join(na["reasons"])
    for token in ("alpha=0", "p*d/(2V)=0.315", "Spalart-Allmaras", "unconverged", "origin [0,0,0]"):
        assert token in joined
    v = V.EXISTING_ENTRY_VERDICT
    assert v["can_achieve_alpha2_SA_600_by_parameters_only"] is False
    assert v["no_production_scripts_modified"] is True
    snap = V.EXISTING_ENTRY_SNAPSHOT
    assert snap["run_ansr_a3_solver.py"]["supports_sa"] is True
    assert snap["run_ansr_a3_solver.py"]["supports_chunked_iterations"] is True
    assert snap["run_ansr_a3_solver.py"]["supports_alpha_2_by_parameters_only"] is False
    assert snap["continue_ansr_a3_solver.py"]["supports_alpha_2_by_parameters_only"] is False
    assert snap["postprocess_ansr_a3.py"]["supports_alpha_2_by_parameters_only"] is False
    assert snap["run_ansr_a2_volume.py"]["supports_alpha_2_by_parameters_only"] is False
    assert len(snap["postprocess_ansr_a3.py"]["sha256"]) == 64
    src = (ROOT / "cfdautopipe" / "arl4929_validation.py").read_text(encoding="utf-8")
    assert "import ansys" not in src and "from ansys" not in src and "launch_fluent" not in src


def test_dry_run_plans_budgets_and_guards():
    a = V.build_dry_run_plan("A"); b = V.build_dry_run_plan("B")
    assert a["dry_run"] is True and a["execute_supported"] is False and a["heavy_processes_started"] == 0
    assert a["production_scripts_modified"] is False and a["new_grid_generated"] is False
    assert a["route"] == "A" and a["mesh_stage"] is None and a["reuse_mesh"]["basename"] == "ansr_A_volume_stairstep2.msh.h5"
    assert [s["id"] for s in a["stages"]] == ["O0", "S1", "P1", "R1"]
    assert [s["id"] for s in b["stages"]] == ["O0", "M1", "S1", "P1", "R1"]
    assert b["mesh_stage"]["max_sessions"] == 1 and b["mesh_stage"]["hard_wall_timeout_s"] == 900
    sb = a["budgets"]["solver_path_A_or_B"]
    assert sb["max_sessions"] == 1 and sb["total_max_iterations"] == 600 and sb["hard_wall_timeout_s"] == 1800
    assert sb["two_stage_allowed"]["first_max_iterations"] == 150 and sb["two_stage_allowed"]["continuation_max_iterations_if_preapproved"] == 450
    assert sb["auto_retry"] is False and sb["auto_continue"] is False
    pp = a["budgets"]["postprocess_readonly"]
    assert pp["read_only"] is True and pp["initialize_called"] is False and pp["iterate_called"] is False
    assert pp["hard_wall_timeout_s"] == 300 and pp["auto_retry"] is False
    g = a["resource_guards"]
    assert g["single_heavy_session_at_a_time"] is True and g["require_resources_proposed"]["min_c_free_gb"] == 5.0
    assert g["require_resources_proposed"]["min_free_phys_gb"] == 4.0 and g["require_resources_proposed"]["min_free_commit_gb"] == 8.0
    cc = V.CONVERGENCE_CRITERIA
    assert cc["force_moment_stability"]["max_relative_excursion_pct"] == 0.5
    assert cc["force_moment_stability"]["symbols"] == ["CX", "CN", "Cm", "Cl"]
    assert cc["cn_stability"]["max_abs_range"] == 5.0e-4
    assert cc["mass_imbalance"]["threshold_pct"] == 1.0
    assert cc["y_plus"]["aggregate_only_is_not_enough"] is True
    assert cc["on_any_failure"]["label"] == "bounded_unconverged"
    assert cc["important"].endswith("NEVER inputs to these convergence criteria.")
    assert a["paper_reference_flags"]["not_for_convergence_criteria"] is True
    assert all(m["confirmed"] is False for m in a["candidate_axis_mappings_unconfirmed"])
    assert len(a["needs_user_confirmation"]) == 8


def test_module_self_tests():
    res = V.run_self_tests()
    assert res["status"] == "ok" and res["checks_passed"] == 7 and res["heavy_processes_started"] == 0


def main() -> int:
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print("ok", name)
    print(f"all {len(tests)} ARL-TR-4929 offline validation checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
