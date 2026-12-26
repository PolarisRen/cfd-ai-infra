"""Offline dimensionless-first mesh budget estimator (pure math prototype).

RULE FOR THIS FILE: the ``__main__`` block stays LAST; new tests go above it.
Run: python tests/test_mesh_budget.py
"""
import contextlib
import io
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import mesh_budget as MB


def _spec(**overrides):
    s = MB.example_input()
    s.update(overrides)
    return s


def _close(a, b, rel=1e-4, abs_tol=1e-9):
    assert a is not None and b is not None, (a, b)
    assert math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol), (a, b)


def test_example_re100_is_offline_order_of_magnitude_budget():
    r = MB.estimate_mesh_budget(MB.example_input())
    assert r["status"] == "ok", (r["status"], r["missing"], r["warnings"])
    assert r["missing"] == [] and r["warnings"] == []
    assert r["provenance"]["offline_only"] is True
    assert r["provenance"]["launches_mesher_or_solver"] is False
    assert r["provenance"]["is_validation_or_convergence_claim"] is False

    d = r["dimensionless"]
    _close(d["Re"], 100.0)
    _close(d["Re_x"], 100.0)
    assert d["flow_regime"] == "laminar"
    assert d["target_y_plus"] is None
    _close(d["delta_laminar_over_D"], 0.5)
    _close(d["delta_turbulent_over_D"], 0.37 / (100.0 ** 0.2))
    _close(d["y1_over_D"], 0.004)
    expected_total_D = 0.004 * (1.2 ** 8 - 1.0) / 0.2
    _close(d["bl_total_thickness_over_D"], expected_total_D)
    assert d["circumference_segments"] == 120
    _close(d["curvature_angle_deg"], 3.0)
    _close(d["surface_edge_over_D"], math.pi / 120.0)
    _close(d["wake_boi_h_over_D"], 0.05)
    _close(d["farfield_h_over_D"], 1.0)

    si = r["si"]
    _close(si["nu_m2_s"], 0.01)
    _close(si["mu_Pa_s"], 0.01)
    _close(si["y1_m"], 0.004)
    _close(si["bl_total_thickness_m"], expected_total_D)
    _close(si["surface_edge_m"], math.pi / 120.0)
    _close(si["wake_boi_h_m"], 0.05)
    _close(si["farfield_h_m"], 1.0)
    assert si["Ma"] is None and si["sound_speed_m_s"] is None
    assert d["Ma"] is None and d["Pr"] is None and d["Pe"] is None

    bl = r["boundary_layer"]
    assert bl["status"] == "ok"
    assert bl["turbulent_wall_model"]["status"] == "not_applicable_laminar"
    assert bl["turbulent_wall_model"]["Cf"] is None
    assert bl["turbulent_wall_model"]["u_tau_m_s"] is None
    assert bl["design"]["cells"] == 120 * 8 == 960
    assert bl["design"]["first_height_source"] == "given_bl_first_height_m"

    cur = r["curvature"]
    assert cur["status"] == "ok"
    _close(cur["surface_edge_m"], math.pi / 120.0)
    assert cur["surface_edges"] == 120

    b = r["budget"]
    cells = b["cells"]
    assert cells["status"] == "ok"
    est = cells["estimate"]
    assert isinstance(est, int)
    assert cells["components"]["boundary_layer"] == 960
    assert est == sum(cells["components"].values())
    assert cells["low"] == round(est * 0.65)
    assert cells["high"] == round(est * 1.35)
    assert cells["model"] == "graded"
    # Both recorded reference grids are the same order (10^5 cells) as the model;
    # this is deliberately a loose range, not a claim of matching either count.
    assert 80_000 <= est <= 180_000, est
    assert abs(est / 172_232 - 1.0) < 0.5
    assert abs(est / 125_356 - 1.0) < 0.5
    assert cells["model_estimates"]["two_zone"] < cells["model_estimates"]["graded"]
    assert cells["model_estimates"]["total_two_zone"] < est
    assert cells["model_estimates"]["total_graded"] == est

    nodes = b["nodes"]
    assert nodes["status"] == "ok"
    assert nodes["estimate"] == round(est * 0.5)
    assert nodes["low"] == round(cells["low"] * 0.5)
    assert nodes["high"] == round(cells["high"] * 0.5)

    mem = b["memory"]
    assert mem["status"] == "rough_assumption_not_measured"
    assert mem["bytes_per_cell_source"] == "default_assumption"
    _close(mem["mesh_storage_gb"], est * 4000 / 1e9, rel=1e-4)
    assert mem["is_eta_or_solver_memory_commitment"] is False

    rt = b["runtime"]
    assert rt["status"] == "unknown"
    assert rt["estimate_s"] is None
    assert rt["is_eta_commitment"] is False

    # The explicit-assumption defaults are all disclosed in assumptions.
    joined = " ".join(r["assumptions"])
    for token in ("平板", "graded", "Strouhal", "fill_factor", "nodes_per_cell"):
        assert token in joined, token

    # JSON-safe and no local paths.
    text = json.dumps(r, ensure_ascii=False, allow_nan=False)
    for bad in ("E:\\", "C:\\", "aiagent", "\\\\"):
        assert bad not in text


def test_laminar_regime_never_applies_y_plus_wall_model():
    s = _spec(target_y_plus=1.0)
    r = MB.estimate_mesh_budget(s)
    assert r["status"] == "warning", r["status"]
    assert any("y_plus_ignored_laminar" in w for w in r["warnings"])
    wm = r["boundary_layer"]["turbulent_wall_model"]
    assert wm["status"] == "not_applicable_laminar"
    assert wm["Cf"] is None and wm["u_tau_m_s"] is None
    assert wm["y1_from_y_plus_m"] is None
    assert r["boundary_layer"]["design"]["first_height_m"] == 0.004
    assert r["si"]["y1_m"] == 0.004

    # No first height given: laminar + y+ must not invent one, and BL cells stay unknown.
    s2 = _spec(target_y_plus=1.0, bl_first_height_m=None)
    r2 = MB.estimate_mesh_budget(s2)
    assert r2["status"] == "needs_input"
    assert r2["si"]["y1_m"] is None
    assert r2["boundary_layer"]["design"]["total_thickness_m"] is None
    assert r2["boundary_layer"]["design"]["cells"] is None
    assert r2["budget"]["cells"]["estimate"] is None
    assert any("bl_first_height" in x for x in r2["missing"])
    assert r2["boundary_layer"]["turbulent_wall_model"]["status"] == "not_applicable_laminar"


def test_turbulent_flat_plate_cf_utau_and_yplus_first_cell():
    Re = 1.0e6
    s = _spec(
        mu_Pa_s=None, rho_kg_m3=None, nu_m2_s=1.0e-6,
        flow_regime="turbulent", target_y_plus=1.0,
        bl_layers=20, bl_first_height_m=None, bl_growth_rate=1.2,
        circumference_segments=180, curvature_angle_deg=2.0)
    r = MB.estimate_mesh_budget(s)
    assert r["status"] == "ok", (r["status"], r["missing"], r["warnings"])
    _close(r["dimensionless"]["Re"], Re)
    wm = r["boundary_layer"]["turbulent_wall_model"]
    assert wm["status"] == "estimated_flat_plate"
    cf = 0.0592 / (Re ** 0.2)
    u_tau = 1.0 * math.sqrt(cf / 2.0)
    y1 = 1.0 * 1e-6 / u_tau
    _close(wm["Cf"], cf, rel=2e-3)
    _close(wm["u_tau_m_s"], u_tau, rel=2e-3)
    _close(wm["y1_from_y_plus_m"], y1, rel=2e-3)
    _close(r["si"]["y1_m"], y1, rel=2e-3)
    expected_total = y1 * (1.2 ** 20 - 1.0) / 0.2
    _close(r["boundary_layer"]["design"]["total_thickness_m"], expected_total, rel=3e-3)
    assert r["boundary_layer"]["design"]["first_height_source"] == "target_y_plus_flat_plate"
    assert r["boundary_layer"]["design"]["cells"] == 180 * 20
    assert wm["target_y_plus_source"] == "input"
    assert r["dimensionless"]["target_y_plus"] == 1.0
    assert wm["implied_y_plus_from_given_y1"] is None  # y1 came from y+, not an explicit height

    # Turbulence model supplies a rule-based default y+ when not explicit.
    s_ke = dict(s)
    s_ke.pop("target_y_plus")
    s_ke["turbulence_model"] = "k-epsilon-standard"
    r_ke = MB.estimate_mesh_budget(s_ke)
    assert r_ke["status"] == "ok", (r_ke["status"], r_ke["warnings"])
    wm_ke = r_ke["boundary_layer"]["turbulent_wall_model"]
    assert wm_ke["target_y_plus"] == 30.0
    assert wm_ke["target_y_plus_source"] == "turbulence_model_default"
    _close(wm_ke["y1_from_y_plus_m"], 30.0 * y1, rel=2e-3)
    assert any("k-epsilon" in a or "专家规则" in a for a in r_ke["assumptions"])

    # Explicit first height that conflicts with target y+ is reported, not hidden.
    r_conf = MB.estimate_mesh_budget(_spec(
        mu_Pa_s=None, rho_kg_m3=None, nu_m2_s=1.0e-6,
        flow_regime="turbulent", target_y_plus=1.0,
        bl_layers=20, bl_first_height_m=1.0e-3, bl_growth_rate=1.2))
    assert r_conf["status"] == "warning"
    assert any("y1_vs_yplus_mismatch" in w for w in r_conf["warnings"])
    assert r_conf["boundary_layer"]["design"]["first_height_m"] == 1.0e-3
    implied = r_conf["boundary_layer"]["turbulent_wall_model"]["implied_y_plus_from_given_y1"]
    _close(implied, 1.0e-3 / y1, rel=3e-3)


def test_ratio_first_scaling_keeps_reynolds_and_cell_budget_identical():
    base = MB.estimate_mesh_budget(MB.example_input())
    half = MB.estimate_mesh_budget(_spec(
        D_m=0.5, U_m_s=1.0, rho_kg_m3=None, mu_Pa_s=None, nu_m2_s=0.005,
        bl_first_height_m=None, bl_first_height_over_D=0.004))
    assert half["status"] == "ok", (half["status"], half["missing"], half["warnings"])
    _close(half["dimensionless"]["Re"], 100.0)
    for key in ("y1_over_D", "bl_total_thickness_over_D", "surface_edge_over_D",
                "wake_boi_h_over_D", "farfield_h_over_D"):
        _close(half["dimensionless"][key], base["dimensionless"][key])
    _close(half["si"]["y1_m"], base["si"]["y1_m"] * 0.5)
    _close(half["si"]["bl_total_thickness_m"], base["si"]["bl_total_thickness_m"] * 0.5)
    _close(half["si"]["surface_edge_m"], base["si"]["surface_edge_m"] * 0.5)
    _close(half["si"]["wake_boi_h_m"], base["si"]["wake_boi_h_m"] * 0.5)
    _close(half["si"]["farfield_h_m"], base["si"]["farfield_h_m"] * 0.5)
    assert half["budget"]["cells"]["estimate"] == base["budget"]["cells"]["estimate"]
    assert half["boundary_layer"]["design"]["cells"] == base["boundary_layer"]["design"]["cells"]


def test_reynolds_viscosity_ideal_gas_checks_and_optional_pr_pe():
    r = MB.estimate_mesh_budget(_spec(Re=120.0))
    assert r["status"] == "warning"
    assert any("reynolds_mismatch" in w for w in r["warnings"])
    _close(r["dimensionless"]["Re"], 100.0)  # U·D/nu is authoritative

    r2 = MB.estimate_mesh_budget(_spec(rho_kg_m3=1.0, mu_Pa_s=0.02, nu_m2_s=0.01))
    assert any("viscosity_inconsistent" in w for w in r2["warnings"])
    _close(r2["si"]["nu_m2_s"], 0.01)

    # T + p give sound speed and ideal-gas density; mismatch with rho is flagged.
    r3 = MB.estimate_mesh_budget(_spec(
        temperature_K=300.0, pressure_Pa=101325.0,
        cp_J_kgK=1005.0, k_W_mK=0.026))
    assert r3["status"] == "warning"
    assert any("density_inconsistent_ideal_gas" in w for w in r3["warnings"])
    a = math.sqrt(1.4 * 287.05 * 300.0)
    _close(r3["si"]["sound_speed_m_s"], a, rel=1e-4)
    _close(r3["si"]["Ma"], 1.0 / a, rel=1e-4)
    _close(r3["dimensionless"]["Ma"], 1.0 / a, rel=1e-4)
    pr = 1005.0 * 0.01 / 0.026
    _close(r3["dimensionless"]["Pr"], pr, rel=1e-4)
    _close(r3["dimensionless"]["Pe"], 100.0 * pr, rel=1e-4)

    # Without T or sound speed, Ma stays None (no invented temperature).
    assert r["dimensionless"]["Ma"] is None and r["si"]["sound_speed_m_s"] is None
    # Without p/T rho is not inferred; ideal-gas density can be inferred when both are given.
    r4 = MB.estimate_mesh_budget(_spec(rho_kg_m3=None, mu_Pa_s=None, nu_m2_s=0.01,
                                       temperature_K=300.0, pressure_Pa=101325.0))
    _close(r4["si"]["rho_kg_m3"], 101325.0 / (287.05 * 300.0), rel=1e-4)
    assert any("理想气体" in a for a in r4["assumptions"])


def test_missing_conflicting_and_partial_inputs_are_fail_closed():
    r = MB.estimate_mesh_budget({})
    assert r["status"] == "needs_input"
    assert "D_m" in r["missing"] and "dimension" in r["missing"]
    assert r["dimensionless"]["Re"] is None
    assert r["si"]["y1_m"] is None and r["si"]["Ma"] is None
    assert r["budget"]["cells"]["estimate"] is None
    assert r["budget"]["memory"]["status"] == "unknown"
    assert r["budget"]["runtime"]["status"] == "unknown"
    json.dumps(r, ensure_ascii=False, allow_nan=False)

    r_neg = MB.estimate_mesh_budget(_spec(D_m=-1.0))
    assert r_neg["status"] == "needs_input"
    assert any(x.startswith("D_m") for x in r_neg["missing"])

    r_unknown = MB.estimate_mesh_budget(_spec(not_a_key=123))
    assert r_unknown["status"] == "warning"
    assert any("unknown_input_keys" in w for w in r_unknown["warnings"])
    assert r_unknown["budget"]["cells"]["estimate"] is not None

    # Partial BOI: listed as missing, no total fabricated.
    bad_wake = {"x_min_D": 0.0}
    r_wake = MB.estimate_mesh_budget(_spec(wake_boi=bad_wake))
    assert r_wake["status"] == "needs_input"
    assert r_wake["budget"]["cells"]["estimate"] is None
    assert any("wake_boi.x_max_D" in x for x in r_wake["missing"])
    assert any("wake_boi.h_over_D" in x for x in r_wake["missing"])
    assert r_wake["wake_boi"]["status"] == "invalid"

    # Inconsistent curvature is a warning and explicit segment count wins.
    r_curv = MB.estimate_mesh_budget(_spec(circumference_segments=120,
                                           curvature_angle_deg=5.0))
    assert any("curvature_inconsistent" in w for w in r_curv["warnings"])
    assert r_curv["dimensionless"]["circumference_segments"] == 120
    _close(r_curv["dimensionless"]["curvature_angle_deg"], 3.0)

    # Angle alone on a cylinder derives N = ceil(360/angle); on an airfoil it does not.
    s_ang = _spec(circumference_segments=None, curvature_angle_deg=2.5)
    r_ang = MB.estimate_mesh_budget(s_ang)
    assert r_ang["dimensionless"]["circumference_segments"] == 144
    _close(r_ang["dimensionless"]["surface_edge_over_D"], math.pi / 144.0)
    s_af = _spec(geometry="airfoil", circumference_segments=None,
                 curvature_angle_deg=2.5)
    r_af = MB.estimate_mesh_budget(s_af)
    assert any("curvature_angle_only_for_circle" in w for w in r_af["warnings"])
    assert r_af["curvature"]["surface_edge_over_D"] is None


def test_circle_rectangle_overlap_and_area_partition():
    R = 2.0
    _close(MB._circle_rect_overlap((-3.0, 3.0, -3.0, 3.0), R), math.pi * R * R, rel=2e-5)
    _close(MB._circle_rect_overlap((0.0, 3.0, -3.0, 3.0), R), 0.5 * math.pi * R * R, rel=2e-5)
    _close(MB._circle_rect_overlap((0.0, R, -R, 0.0), R), 0.25 * math.pi * R * R, rel=2e-5)
    _close(MB._circle_rect_overlap((-1.0, 1.0, -1.0, 1.0), R), 4.0, rel=1e-6)
    _close(MB._circle_rect_overlap((3.0, 4.0, 0.0, 1.0), R), 0.0, abs_tol=1e-12)

    r = MB.estimate_mesh_budget(MB.example_input())
    R_near = 0.5 + r["dimensionless"]["bl_total_thickness_over_D"]
    fluid_area = 120.0 - 0.5 * math.pi * R_near * R_near
    _close(r["wake_boi"]["rect_area_over_D2"], 120.0)
    _close(r["wake_boi"]["fluid_area_over_D2"], fluid_area, rel=2e-4)
    _close(r["farfield"]["area_over_D2"], 1200.0)
    _close(r["farfield"]["fluid_area_over_D2"], 1080.0 - 0.5 * math.pi * R_near * R_near,
           rel=2e-4)
    fill2 = math.sqrt(3.0) / 4.0
    _close(r["wake_boi"]["model_cells_2d"], fluid_area / (fill2 * 0.05 ** 2), rel=2e-4)
    _close(r["budget"]["cells"]["model_estimates"]["two_zone"],
           (1080.0 - 0.5 * math.pi * R_near * R_near) / fill2, rel=2e-4)
    # BL ring area is inside the excluded near-body disc; no double counting.
    assert r["budget"]["cells"]["estimate"] == (
        r["budget"]["cells"]["components"]["boundary_layer"]
        + r["budget"]["cells"]["components"]["wake_boi"]
        + r["budget"]["cells"]["components"]["farfield"])


def test_three_dimensional_span_and_missing_span():
    s2 = MB.example_input()
    s3 = dict(s2, dimension="3D", span_D=4.0, span_h_D=0.05)
    r = MB.estimate_mesh_budget(s3)
    assert r["status"] == "ok", (r["status"], r["missing"], r["warnings"])
    n_span = math.ceil(4.0 / 0.05)
    bl = r["boundary_layer"]["design"]
    assert bl["span_cells"] == n_span == 80
    assert bl["cells"] == 120 * 8 * n_span == 76800
    assert r["curvature"]["surface_edges"] == 120 * n_span
    wake = r["wake_boi"]
    _close(wake["h_m"], 0.05)
    fill3 = math.sqrt(2.0) / 12.0
    _close(wake["cells"], wake["fluid_area_over_D2"] * 4.0 / (fill3 * 0.05 ** 3), rel=2e-3)
    b = r["budget"]
    assert b["cells"]["status"] == "ok"
    assert b["cells"]["estimate"] > MB.estimate_mesh_budget(s2)["budget"]["cells"]["estimate"]
    assert b["cells"]["estimate"] == sum(b["cells"]["components"].values())
    assert b["nodes"]["nodes_per_cell"] == 0.2
    _close(b["gci_levels"]["cell_ratio_coarse_to_medium"], 1.4 ** 3)

    r_missing = MB.estimate_mesh_budget(dict(s2, dimension="3D"))
    assert r_missing["status"] == "needs_input"
    assert any(x.startswith("span_D") for x in r_missing["missing"])
    assert r_missing["budget"]["cells"]["estimate"] is None

    # 2D ignores span inputs with an explicit warning.
    r_2d_span = MB.estimate_mesh_budget(_spec(span_D=4.0))
    assert any("span_ignored_2d" in w for w in r_2d_span["warnings"])
    assert r_2d_span["si"]["span_m"] is None


def test_gci_three_level_budget_and_ratio_rules():
    r = MB.estimate_mesh_budget(_spec(gci_refinement_ratio=1.4))
    total = r["budget"]["cells"]["estimate"]
    g = r["budget"]["gci_levels"]
    assert g["status"] == "ok" and g["basis"] == "size_ratio"
    _close(g["cell_ratio_coarse_to_medium"], 1.4 ** 2)
    lv = g["levels"]
    assert lv["medium"]["cells"] == total
    assert lv["coarse"]["cells"] == max(1, round(total / (1.4 ** 2)))
    assert lv["fine"]["cells"] == max(1, round(total * (1.4 ** 2)))
    _close(lv["coarse"]["h_over_medium"], 1.4)
    _close(lv["fine"]["h_over_medium"], 1.0 / 1.4)
    assert lv["coarse"]["nodes"] == round(lv["coarse"]["cells"] * 0.5)
    assert lv["fine"]["nodes"] == round(lv["fine"]["cells"] * 0.5)

    rc = MB.estimate_mesh_budget(_spec(
        gci_refinement_ratio=1.5, gci_refinement_ratio_basis="cell_ratio"))
    gc = rc["budget"]["gci_levels"]
    totc = rc["budget"]["cells"]["estimate"]
    _close(gc["cell_ratio_coarse_to_medium"], 1.5)
    assert gc["levels"]["coarse"]["cells"] == max(1, round(totc / 1.5))
    assert gc["levels"]["fine"]["cells"] == max(1, round(totc * 1.5))
    _close(gc["levels"]["coarse"]["h_over_medium"], math.sqrt(1.5))

    rlow = MB.estimate_mesh_budget(_spec(gci_refinement_ratio=1.2))
    assert rlow["status"] == "warning"
    assert any("gci_refinement_ratio_below_1.3" in w for w in rlow["warnings"])
    assert rlow["budget"]["gci_levels"]["levels"]["medium"]["cells"] == \
        rlow["budget"]["cells"]["estimate"]

    rbad = MB.estimate_mesh_budget(_spec(gci_refinement_ratio="abc"))
    assert rbad["status"] == "needs_input"
    assert any(x.startswith("gci_refinement_ratio") for x in rbad["missing"])

    # Explicit ratio 1.3 is accepted; default is 1.4 and disclosed.
    rd = MB.estimate_mesh_budget(_spec(gci_refinement_ratio=1.3))
    assert rd["status"] == "ok"
    s_default = MB.example_input()
    s_default.pop("gci_refinement_ratio")
    rdef = MB.estimate_mesh_budget(s_default)
    assert rdef["status"] == "ok"
    assert rdef["budget"]["gci_levels"]["refinement_ratio"] == 1.4
    assert any("gci_refinement_ratio" in a for a in rdef["assumptions"])


def test_transient_strouhal_sampling_defaults_and_overrides():
    r = MB.estimate_mesh_budget(MB.example_input())
    tr = r["transient"]
    assert tr["enabled"] is False
    assert tr["status"] == "ok"
    assert tr["strouhal"] == 0.2
    assert tr["strouhal_source"] == "assumed_generic_cylinder_default_0.2"
    assert tr["strouhal_case_specific"] is False
    _close(tr["frequency_hz"], 0.2)
    _close(tr["period_s"], 5.0)
    _close(tr["sampling"]["100"]["dt_s"], 0.05)
    _close(tr["sampling"]["100"]["dt_star"], 0.05)
    _close(tr["sampling"]["200"]["dt_s"], 0.025)
    _close(tr["sampling"]["200"]["dt_star"], 0.025)
    assert tr["sampling"]["100"]["sample_rate_hz"] == 20.0
    assert "不是" in tr["note"]
    assert any("Strouhal" in a for a in r["assumptions"])

    r2 = MB.estimate_mesh_budget(_spec(
        strouhal=0.25, transient=True, steps_per_period=50))
    tr2 = r2["transient"]
    assert tr2["enabled"] is True and tr2["status"] == "ok"
    assert tr2["strouhal"] == 0.25 and tr2["strouhal_source"] == "input"
    assert tr2["strouhal_case_specific"] is True
    _close(tr2["frequency_hz"], 0.25)
    _close(tr2["period_s"], 4.0)
    assert list(tr2["sampling"].keys()) == ["50"]
    _close(tr2["sampling"]["50"]["dt_s"], 0.08)
    _close(tr2["sampling"]["50"]["dt_star"], 0.08)

    # Non-cylinder without St: no default invented, transient becomes unknown + warning.
    r3 = MB.estimate_mesh_budget(_spec(geometry="airfoil", transient=True,
                                       surface_perimeter_over_D=5.0))
    assert r3["transient"]["strouhal"] is None
    assert r3["transient"]["status"] == "unknown"
    assert any("transient_inputs_missing" in w for w in r3["warnings"])
    assert r3["status"] == "warning"


def test_memory_and_runtime_are_explicit_assumptions_only():
    r = MB.estimate_mesh_budget(_spec(
        memory_bytes_per_cell=8000, iterations=100,
        seconds_per_million_cell_iterations=12.5))
    b = r["budget"]
    total = b["cells"]["estimate"]
    _close(b["memory"]["mesh_storage_gb"], total * 8000 / 1e9, rel=1e-4)
    assert b["memory"]["bytes_per_cell_source"] == "input"
    _close(b["runtime"]["estimate_s"], total / 1e6 * 12.5 * 100, rel=1e-4)
    assert b["runtime"]["status"] == "explicit_assumption_only"
    assert b["runtime"]["is_eta_commitment"] is False
    assert b["runtime"]["assumptions"]["iterations"] == 100

    # Only one runtime coefficient given -> still unknown, never guessed.
    r2 = MB.estimate_mesh_budget(_spec(iterations=100))
    assert r2["budget"]["runtime"]["status"] == "unknown"
    assert r2["budget"]["runtime"]["estimate_s"] is None
    assert "seconds_per_million_cell_iterations" in r2["budget"]["runtime"]["reason"]

    # Invalid coefficient is flagged as bad input.
    r3 = MB.estimate_mesh_budget(_spec(seconds_per_million_cell_iterations=-1))
    assert r3["status"] == "needs_input"
    assert any(x.startswith("seconds_per_million_cell_iterations") for x in r3["missing"])


def test_cli_json_roundtrip_and_no_local_paths_leaked():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = MB.main(["--example"])
    assert rc == 0
    text = buf.getvalue()
    doc = json.loads(text)
    assert doc["status"] == "ok"
    assert doc["budget"]["cells"]["estimate"] == \
        MB.estimate_mesh_budget(MB.example_input())["budget"]["cells"]["estimate"]
    for bad in ("E:\\", "C:\\", "aiagent", "\\\\"):
        assert bad not in text

    with tempfile.TemporaryDirectory() as td:
        good = Path(td) / "good.json"
        good.write_text(json.dumps(MB.example_input()), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = MB.main(["--input", str(good), "--pretty"])
        assert rc == 0
        parsed = json.loads(buf.getvalue())
        assert parsed["budget"]["cells"]["estimate"] == doc["budget"]["cells"]["estimate"]
        assert td not in buf.getvalue()
        assert "good.json" not in buf.getvalue()

        empty = Path(td) / "empty.json"
        empty.write_text("{}", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = MB.main(["--input", str(empty)])
        assert rc == 1
        assert json.loads(buf.getvalue())["status"] == "needs_input"
        assert td not in buf.getvalue()

        broken = Path(td) / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = MB.main(["--input", str(broken)])
        assert rc == 2
        out = json.loads(buf.getvalue())
        assert out["status"] == "needs_input"
        assert td not in buf.getvalue() and "broken.json" not in buf.getvalue()

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = MB.main(["--input", str(Path(td) / "absent.json")])
        assert rc == 2
        out = json.loads(buf.getvalue())
        assert out["status"] == "needs_input"
        assert td not in buf.getvalue() and "absent.json" not in buf.getvalue()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all mesh-budget checks passed ({len(fns)})")
