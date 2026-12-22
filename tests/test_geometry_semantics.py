"""P0-G offline geometry-semantics prototype: contract + synthetic regressions.

Pure offline tests: no Fluent / SpaceClaim / meshing / solver launches.
Run: python tests/test_geometry_semantics.py
"""
import ast
import copy
import io
import json
import math
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import geometry_semantics as G  # noqa: E402

_ALLOWED_A0 = {"suggested_hint_only_not_executable", "withheld_needs_confirmation"}
_CONF = {"high", "medium", "low"}
_GEOM_CACHE = {}


def _ring(x, r, n=48):
    th = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    return np.column_stack([np.full(n, x), r * np.cos(th), r * np.sin(th)])


def _revolve_body(stations, n=48):
    verts = []
    tris = []
    bases = []
    for x, r in stations:
        bases.append(len(verts))
        verts.extend(_ring(x, r, n).tolist())
    for i in range(len(stations) - 1):
        a0, b0 = bases[i], bases[i + 1]
        for j in range(n):
            a, b = a0 + j, a0 + (j + 1) % n
            c, d = b0 + j, b0 + (j + 1) % n
            tris.append([a, c, b])
            tris.append([b, c, d])
    for x, b0, reverse in ((stations[0][0], bases[0], False),
                           (stations[-1][0], bases[-1], True)):
        ci = len(verts)
        verts.append([x, 0.0, 0.0])
        for j in range(n):
            if reverse:
                tris.append([ci, b0 + (j + 1) % n, b0 + j])
            else:
                tris.append([ci, b0 + j, b0 + (j + 1) % n])
    return verts, tris


def _body(tail_r=0.065, D=0.20, L=2.0, n=48):
    R = D / 2.0
    nose_end = 0.28
    tail_start = 1.65 if tail_r < R * 0.999 else L
    xs, rs = [], []
    for x in np.linspace(0.0, nose_end, 20):
        xs.append(float(x))
        rs.append(max(0.002, R * x / nose_end))
    for x in np.linspace(nose_end, tail_start, 35)[1:]:
        xs.append(float(x))
        rs.append(R)
    if tail_r < R * 0.999:
        for x in np.linspace(tail_start, L, 16)[1:]:
            t = (x - tail_start) / (L - tail_start)
            xs.append(float(x))
            rs.append(R + t * (tail_r - R))
    elif xs[-1] < L:
        xs.append(L)
        rs.append(R)
    return _revolve_body(list(zip(xs, rs)), n=n)


def _wing(verts, tris, theta_deg, x0, x1, r_root, r_tip,
          thick=0.006, sweep=0.0):
    th = math.radians(theta_deg)
    er = np.array([0.0, math.cos(th), math.sin(th)])
    et = np.array([0.0, -math.sin(th), math.cos(th)])
    ex = np.array([1.0, 0.0, 0.0])
    base = len(verts)
    for r, sw in ((r_root, 0.0), (r_tip, sweep)):
        for ix, xbase in enumerate((x0, x1)):
            x = xbase + sw
            for sgn in (-1, 1):
                verts.append((r * er + x * ex + sgn * (thick / 2.0) * et).tolist())

    def idx(ir, ix, sgn):
        return base + ir * 4 + ix * 2 + (0 if sgn == -1 else 1)

    def quad(a, b, c, d):
        tris.append([a, b, c])
        tris.append([a, c, d])

    for sgn in (-1, 1):
        quad(idx(0, 0, sgn), idx(1, 0, sgn), idx(1, 1, sgn), idx(0, 1, sgn))
    quad(idx(0, 0, -1), idx(1, 0, -1), idx(1, 0, 1), idx(0, 0, 1))
    quad(idx(0, 1, -1), idx(0, 1, 1), idx(1, 1, 1), idx(1, 1, -1))
    quad(idx(1, 0, -1), idx(1, 0, 1), idx(1, 1, 1), idx(1, 1, -1))
    quad(idx(0, 0, -1), idx(0, 1, -1), idx(0, 1, 1), idx(0, 0, 1))


def _make_geometry(variant):
    if variant in _GEOM_CACHE:
        return _GEOM_CACHE[variant]
    if variant == "body_plain":
        verts, tris = _body(tail_r=0.100)
    else:
        verts, tris = _body(tail_r=0.065)
    if variant == "main4":
        for th in (0, 90, 180, 270):
            _wing(verts, tris, th, 1.15, 1.65, 0.095, 0.40)
    elif variant == "swept4":
        for th in (0, 90, 180, 270):
            _wing(verts, tris, th, 1.15, 1.65, 0.095, 0.40, sweep=0.20)
    elif variant == "canard":
        for th in (90, 270):
            _wing(verts, tris, th, 0.35, 0.55, 0.095, 0.22)
        for th in (0, 90, 180, 270):
            _wing(verts, tris, th, 1.15, 1.65, 0.095, 0.40, sweep=0.15)
    elif variant == "tandem":
        for th in (0, 180):
            _wing(verts, tris, th, 0.80, 1.20, 0.095, 0.32)
        for th in (90, 270):
            _wing(verts, tris, th, 1.50, 1.85, 0.095, 0.32)
    elif variant == "gray":
        for th in (0, 180):
            _wing(verts, tris, th, 0.84, 1.00, 0.095, 0.30)
    pair = (np.asarray(verts, dtype=np.float64),
            np.asarray(tris, dtype=np.int64))
    _GEOM_CACHE[variant] = pair
    return pair


def _analyze(variant="body_boattail", **kwargs):
    v, t = _make_geometry(variant)
    return G.analyze_geometry(v, t, **kwargs)


def _a0_invariants(result):
    a0 = result["a0_roi_boxes_or_budget"]
    assert a0["status"] in _ALLOWED_A0, a0
    assert a0["hint_only"] is True
    assert "executable" not in a0 and "execute" not in a0
    if a0["status"] == "withheld_needs_confirmation":
        assert a0["boxes"] is None and a0["budget_estimate"] is None
        assert isinstance(a0.get("reason"), str) and a0["reason"]
    else:
        assert isinstance(a0["boxes"], list) and a0["boxes"]
        assert isinstance(a0["budget_estimate"], dict)
        for box in a0["boxes"]:
            assert {"name", "role", "axial_range_m", "center_m",
                    "length_m", "length_D", "axes", "h_m", "h_over_D"} <= set(box)
            assert isinstance(box["h_m"], float) and box["h_m"] > 0
    if a0.get("budget_warning"):
        assert a0["status"] == "suggested_hint_only_not_executable"
        assert isinstance(a0["budget_warning"], str) and a0["budget_warning"]
        assert "only" in a0["budget_warning"].lower()
    return a0


def _assert_withheld_conflict(result, *, needle=None):
    g = result["geometry_semantics"]
    assert g["low_confidence"] is True
    assert g["needs_confirmation"] is True
    assert isinstance(g["questions"], list) and g["questions"]
    if needle is not None:
        assert any(needle.lower() in q.lower() for q in g["questions"]), g["questions"]
    a0 = _a0_invariants(result)
    assert a0["status"] == "withheld_needs_confirmation"


def test_schema_provenance_and_a0_hint_only_contract():
    res = _analyze(provenance={"input_units": "mm", "source_file": "synthetic"})
    assert set(res) == {"geometry_semantics", "a0_roi_boxes_or_budget", "provenance"}
    g = res["geometry_semantics"]
    required = {
        "schema_version", "coordinate_system", "D_m", "D_source", "L_m",
        "L_source", "D_confidence", "D_evidence", "axis", "body_span_m",
        "segments", "wing_groups", "layout_family", "layout_family_source",
        "layout_confidence", "wing_detection_evidence", "sampling",
        "questions", "warnings", "low_confidence", "needs_confirmation",
        "unsupported",
    }
    assert required <= set(g), required - set(g)
    assert g["schema_version"] == G.SCHEMA_VERSION == "geometry_semantics/0.1"
    assert g["D_m"] > 0 and g["L_m"] > 0
    assert g["D_source"] == "auto" and g["L_source"] == "auto"
    assert g["D_confidence"] in _CONF and g["layout_confidence"] in _CONF
    assert g["layout_family_source"] == "auto"
    assert isinstance(g["questions"], list) and isinstance(g["warnings"], list)
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert g["unsupported"] is False
    cs = g["coordinate_system"]
    assert cs["input_units"] == "mm" and cs["length_unit"] == "m"
    assert cs["axis_source"] in ("pca_auto", "user")
    assert cs["axis_confidence"] in _CONF
    assert len(cs["axis_origin_m"]) == 3 and len(cs["axis_direction"]) == 3
    assert abs(np.linalg.norm(cs["axis_direction"]) - 1.0) < 1e-6
    assert set(cs["axis_evidence"]) >= {
        "fit_rms_perp_m", "fit_rms_over_Rref", "sign_flipped_to_nose_first",
        "origin_determination", "sample_mode"}
    assert set(cs["transverse_basis"]) == {"e1", "e2"}
    assert set(g["axis"]) == {"origin_m", "direction", "source", "confidence", "evidence"}
    assert g["axis"]["source"] == cs["axis_source"]
    assert g["axis"]["confidence"] in _CONF
    assert g["D_evidence"]["D_not_from_wing_span"] is True
    assert g["D_evidence"]["method"]
    assert g["sampling"]["mode"] == "triangle_surface"
    assert g["sampling"]["n_samples"] >= g["sampling"]["n_area_samples"]
    for seg in g["segments"]:
        assert {"name", "kind", "x_start", "x_end", "source",
                "confidence", "evidence"} <= set(seg)
        assert seg["source"] == "auto" and seg["confidence"] in _CONF
        assert seg["x_start"] <= seg["x_end"]

    prov = res["provenance"]
    assert prov["prototype"] == G.PROTOTYPE_VERSION
    assert prov["schema_version"] == G.SCHEMA_VERSION
    assert "no ML" in prov["method"] and "no Fluent" in prov["method"]
    assert prov["input_units"] == "mm" and prov["source_file"] == "synthetic"
    v, t = _make_geometry("body_boattail")
    assert prov["n_vertices"] == len(v) and prov["n_triangles"] == len(t)
    assert prov["n_samples"] > len(v)
    assert prov["hint_meta"]["provided"] is False and prov["hint_meta"]["used"] == []
    assert prov["runtime_s"] is None
    assert isinstance(prov["runtime_analysis_s"], (int, float))
    assert prov["runtime_analysis_s"] >= 0
    json.dumps(res, allow_nan=False, default=G._json_default)

    a0 = _a0_invariants(res)
    assert a0["status"] == "suggested_hint_only_not_executable"
    assert a0["budget_estimate"]["sum_box_volume_D3"] > 0
    assert a0["budget_estimate"]["nominal_cells_order"] > 0
    assert a0["reference"]["D_m"] == g["D_m"]
    for box in a0["boxes"]:
        assert box["role"] in ("nose", "wake", "main_wing", "canard",
                               "tandem_wing", "wing_group", "tail_wing")
        assert box["length_m"]["x"] > 0 and box["length_m"]["y"] > 0

    # Huge nominal fill yields a budget warning but must stay non-executable hint.
    huge_geo = copy.deepcopy(g)
    huge_geo["segments"][0]["x_end"] = 100.0
    huge_a0 = G.propose_a0(huge_geo)
    assert huge_a0["status"] == "suggested_hint_only_not_executable"
    assert huge_a0["hint_only"] is True
    assert huge_a0.get("budget_warning")
    assert "only" in huge_a0["budget_warning"].lower()

    # Any confirmation/unsupported flag withholds boxes/budget, even if forged.
    for flip in ({"needs_confirmation": True}, {"low_confidence": True},
                 {"unsupported": True}):
        forged = copy.deepcopy(g)
        forged.update(flip)
        withheld = G.propose_a0(forged)
        assert withheld["status"] == "withheld_needs_confirmation"
        assert withheld["hint_only"] is True
        assert withheld["boxes"] is None and withheld["budget_estimate"] is None
        assert withheld["reason"]


def test_body_only_boattail_and_plain_tail_base():
    boattail = _analyze("body_boattail")
    g = boattail["geometry_semantics"]
    assert g["layout_family"] == "body_only"
    assert g["layout_family_source"] == "auto"
    assert g["wing_groups"] == []
    assert 0.17 <= g["D_m"] <= 0.23, g["D_m"]
    assert 1.9 <= g["L_m"] <= 2.1, g["L_m"]
    kinds = [s["kind"] for s in g["segments"]]
    assert kinds == ["nose", "mid_body", "tail_cone", "tail_base"], kinds
    for seg in g["segments"]:
        assert seg["source"] == "auto" and seg["confidence"] in _CONF
    last = g["segments"][-1]
    assert abs(last["x_end"] - last["x_start"]) < 1e-9
    assert last["x_end"] == g["body_span_m"][1]
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert g["questions"] == []
    a0 = _a0_invariants(boattail)
    assert a0["status"] == "suggested_hint_only_not_executable"

    plain = _analyze("body_plain")
    pg = plain["geometry_semantics"]
    assert pg["layout_family"] == "body_only"
    assert pg["wing_groups"] == []
    p_kinds = [s["kind"] for s in pg["segments"]]
    assert p_kinds == ["nose", "mid_body", "tail_base"], p_kinds
    assert "tail_cone" not in p_kinds
    assert abs(pg["segments"][-1]["x_end"] - pg["segments"][-1]["x_start"]) < 1e-9
    assert pg["low_confidence"] is False and pg["needs_confirmation"] is False
    assert _a0_invariants(plain)["status"] == "suggested_hint_only_not_executable"


def test_main_wings_merge_to_one_group_count4_and_d_excludes_span():
    res = _analyze("main4")
    g = res["geometry_semantics"]
    assert g["layout_family"] == "main_wing_only"
    assert g["layout_confidence"] == "high"
    assert len(g["wing_groups"]) == 1
    w = g["wing_groups"][0]
    assert w["kind"] == "main_wing"
    assert w["count"] == 4 and w["lobe_count"] == 4
    assert w["source"] == "auto" and w["confidence"] == "high"
    angles = sorted(float(a) % 360.0 for a in w["angle_or_span"]["lobe_angles_deg"])
    assert len(angles) == 4
    gaps = [((angles[(i + 1) % 4] - angles[i]) % 360.0) for i in range(4)]
    assert all(70.0 <= gap <= 110.0 for gap in gaps), (angles, gaps)
    assert 1.7 <= w["angle_or_span"]["tip_radius_over_D"] <= 2.3
    # D is the body diameter, not the wing span.
    assert 0.17 <= g["D_m"] <= 0.23
    assert g["D_evidence"]["D_not_from_wing_span"] is True
    assert g["D_evidence"]["max_r_all_over_Rref"] > 2.0
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert g["questions"] == []
    a0 = _a0_invariants(res)
    assert a0["status"] == "suggested_hint_only_not_executable"
    roles = [b["role"] for b in a0["boxes"]]
    # Four symmetric wings merge into ONE hint box, not four executable boxes.
    assert roles.count("main_wing") == 1, roles
    assert "nose" in roles and "wake" in roles

    swept = _analyze("swept4")["geometry_semantics"]
    assert swept["layout_family"] == "main_wing_only"
    assert len(swept["wing_groups"]) == 1
    sw = swept["wing_groups"][0]
    assert sw["count"] == 4 and sw["kind"] == "main_wing"
    assert sw["sweep_estimate_deg"] is not None
    assert sw["sweep_estimate_deg"] > 10.0
    assert sw["swept"] is True
    assert swept["low_confidence"] is False and swept["needs_confirmation"] is False


def test_canard_and_tandem_groups_classified_by_axial_order():
    canard = _analyze("canard")
    cg = canard["geometry_semantics"]
    assert cg["layout_family"] == "canard_main"
    assert len(cg["wing_groups"]) == 2
    first, second = sorted(cg["wing_groups"], key=lambda w: w["x_center_rel_L"])
    assert [first["kind"], second["kind"]] == ["canard", "main_wing"]
    assert [first["count"], second["count"]] == [2, 4]
    assert first["x_center_rel_L"] < 0.45 <= second["x_center_rel_L"]
    assert cg["low_confidence"] is False and cg["needs_confirmation"] is False
    assert cg["questions"] == []
    c_a0 = _a0_invariants(canard)
    assert c_a0["status"] == "suggested_hint_only_not_executable"
    assert {"canard", "main_wing"} <= {b["role"] for b in c_a0["boxes"]}

    tandem = _analyze("tandem")
    tg = tandem["geometry_semantics"]
    assert tg["layout_family"] == "tandem_wing"
    assert len(tg["wing_groups"]) == 2
    first, second = sorted(tg["wing_groups"], key=lambda w: w["x_center_rel_L"])
    assert [first["kind"], second["kind"]] == ["main_wing", "tandem_wing"]
    assert [first["count"], second["count"]] == [2, 2]
    assert second["confidence"] in ("medium", "high")
    assert first["x_center_rel_L"] < second["x_center_rel_L"]
    assert tg["low_confidence"] is False and tg["needs_confirmation"] is False
    assert tg["questions"] == []
    assert _a0_invariants(tandem)["status"] == "suggested_hint_only_not_executable"


def test_gray_zone_single_wing_group_is_low_confidence_and_withheld():
    res = _analyze("gray")
    g = res["geometry_semantics"]
    assert g["layout_family"] == "wing_layout_ambiguous"
    assert g["layout_confidence"] == "low"
    assert len(g["wing_groups"]) == 1
    w = g["wing_groups"][0]
    assert w["kind"] == "wing_group" and w["confidence"] == "low"
    assert w["count"] == 2
    assert 0.42 <= w["x_center_rel_L"] <= 0.48
    assert g["low_confidence"] is True and g["needs_confirmation"] is True
    assert g["unsupported"] is False
    assert g["questions"]
    assert any("gray zone" in q.lower() or "uncertain" in q.lower()
               for q in g["questions"]), g["questions"]
    a0 = _a0_invariants(res)
    assert a0["status"] == "withheld_needs_confirmation"
    assert a0["boxes"] is None and a0["budget_estimate"] is None


def test_user_and_template_layout_hints_priority_and_conflict():
    # Same as auto via explicit user declaration; source records user_declared.
    match = _analyze(hints={"layout_family": "body_only"})
    mg = match["geometry_semantics"]
    assert mg["layout_family"] == "body_only"
    assert mg["layout_family_source"] == "user_declared"
    assert mg["layout_family_auto_evidence"] == "body_only"
    assert mg["low_confidence"] is False and mg["needs_confirmation"] is False
    assert mg["questions"] == []
    assert _a0_invariants(match)["status"] == "suggested_hint_only_not_executable"
    assert "layout_family" in match["provenance"]["hint_meta"]["used"]
    assert match["provenance"]["hint_meta"]["provided"] is True

    # User declaration can also carry declared_source=template.
    tmatch = _analyze(hints={"layout_family": "body_only",
                             "declared_source": "template"})
    tg = tmatch["geometry_semantics"]
    assert tg["layout_family"] == "body_only"
    assert tg["layout_family_source"] == "template"
    assert tg["layout_family_auto_evidence"] == "body_only"
    assert tg["low_confidence"] is False and tg["needs_confirmation"] is False
    assert _a0_invariants(tmatch)["status"] == "suggested_hint_only_not_executable"

    # Explicit layout_family conflict -> question + confirmation + withheld.
    conflict = _analyze(hints={"layout_family": "tandem_wing"})
    cg = conflict["geometry_semantics"]
    assert cg["layout_family"] == "tandem_wing"
    assert cg["layout_family_source"] == "user_declared"
    assert cg["layout_family_auto_evidence"] == "body_only"
    _assert_withheld_conflict(conflict, needle="conflict")

    # Template alias same as auto: source template + auto evidence, no conflict.
    tmpl_ok = _analyze(hints={"template_layout": "body_only"})
    okg = tmpl_ok["geometry_semantics"]
    assert okg["layout_family"] == "body_only"
    assert okg["layout_family_source"] == "template"
    assert okg["layout_family_auto_evidence"] == "body_only"
    assert okg["low_confidence"] is False and okg["needs_confirmation"] is False
    assert okg["questions"] == []
    assert _a0_invariants(tmpl_ok)["status"] == "suggested_hint_only_not_executable"
    assert "template" in tmpl_ok["provenance"]["hint_meta"]["used"]

    # The shorter ``template`` alias follows the same source/evidence rules.
    tmpl_alias = _analyze(hints={"template": "body_only"})
    tag = tmpl_alias["geometry_semantics"]
    assert tag["layout_family"] == "body_only"
    assert tag["layout_family_source"] == "template"
    assert tag["layout_family_auto_evidence"] == "body_only"
    assert tag["low_confidence"] is False and tag["needs_confirmation"] is False
    assert tag["questions"] == []
    assert _a0_invariants(tmpl_alias)["status"] == "suggested_hint_only_not_executable"

    # Template alias conflict -> same conflict/withheld contract as layout_family.
    tmpl_bad = _analyze(hints={"template_layout": "tandem_wing"})
    tbg = tmpl_bad["geometry_semantics"]
    assert tbg["layout_family"] == "tandem_wing"
    assert tbg["layout_family_source"] == "template"
    assert tbg["layout_family_auto_evidence"] == "body_only"
    _assert_withheld_conflict(tmpl_bad, needle="conflict")

    # Illegal template layout values must not pass as clean template declarations.
    for bad_template in ("", "not_a_real_layout", 123):
        bad = _analyze(hints={"template_layout": bad_template})
        bg = bad["geometry_semantics"]
        assert bg["low_confidence"] is True and bg["needs_confirmation"] is True
        assert bg["questions"], bad_template
        assert _a0_invariants(bad)["status"] == "withheld_needs_confirmation"


def test_valid_explicit_segments_units_source_and_provenance():
    # Template-declared segments in millimetres are converted to metres verbatim.
    hints = {
        "segments": [
            {"name": "nose", "kind": "nose", "x_start": 0, "x_end": 400},
            {"name": "body", "kind": "mid_body", "x_start": 400, "x_end": 2000},
        ],
        "units": "mm", "declared_source": "template",
    }
    res = _analyze(hints=hints)
    g = res["geometry_semantics"]
    assert [s["name"] for s in g["segments"]] == ["nose", "body"]
    assert [s["kind"] for s in g["segments"]] == ["nose", "mid_body"]
    assert g["segments"][0]["x_start"] == 0.0
    assert g["segments"][0]["x_end"] == 0.4
    assert g["segments"][1]["x_start"] == 0.4
    assert g["segments"][1]["x_end"] == 2.0
    for seg in g["segments"]:
        assert seg["source"] == "template" and seg["confidence"] == "high"
        assert seg["evidence"]["declared"] is True
        assert seg["evidence"]["declared_units"] == "mm"
    assert g["needs_confirmation"] is False and g["low_confidence"] is False
    assert g["questions"] == []
    meta = res["provenance"]["hint_meta"]
    assert meta["provided"] is True and "segments" in meta["used"]
    assert meta["segments_source"] == "template"
    assert _a0_invariants(res)["status"] == "suggested_hint_only_not_executable"

    # Default units/source for user-declared segments.
    user = _analyze(hints={"segments": [
        {"name": "nose", "kind": "nose", "x_start": 0.0, "x_end": 0.4},
        {"name": "mid", "kind": "mid_body", "x_start": 0.4, "x_end": 1.6},
        {"name": "tail", "kind": "tail_cone", "x_start": 1.6, "x_end": 2.0},
    ]})
    ug = user["geometry_semantics"]
    assert [s["source"] for s in ug["segments"]] == ["user_declared"] * 3
    assert ug["needs_confirmation"] is False
    assert _a0_invariants(user)["status"] == "suggested_hint_only_not_executable"


def test_invalid_segments_question_conflict_confirmation_and_withheld():
    invalid_segments = [
        ("empty", []),
        ("not-list", "violin"),
        ("non-mapping-item", [123]),
        ("missing-end", [{"name": "bad", "x_start": 0.4}]),
        ("reversed", [{"x_start": 0.8, "x_end": 0.4}]),
        ("nan-start", [{"x_start": float("nan"), "x_end": 2.0}]),
        ("nonnumeric-start", [{"x_start": "abc", "x_end": 2.0}]),
        ("infinity-end", [{"x_start": 0.0, "x_end": float("inf")}]),
        ("overlap", [{"x_start": 0.0, "x_end": 1.1},
                     {"x_start": 1.0, "x_end": 2.0}]),
        ("gap", [{"x_start": 0.0, "x_end": 0.8},
                 {"x_start": 1.0, "x_end": 2.0}]),
        ("coverage-short", [{"x_start": 0.2, "x_end": 2.0}]),
        ("coverage-short-end", [{"x_start": 0.0, "x_end": 1.7}]),
    ]
    for label, segments in invalid_segments:
        res = _analyze(hints={"segments": segments})
        g = res["geometry_semantics"]
        assert g["low_confidence"] is True, label
        assert g["needs_confirmation"] is True, label
        assert g["questions"], label
        assert g["unsupported"] is False, label
        a0 = _a0_invariants(res)
        assert a0["status"] == "withheld_needs_confirmation", (label, a0)
        assert a0["boxes"] is None and a0["budget_estimate"] is None, label


def test_segment_count_hint_match_mismatch_and_invalid():
    # Equal to auto body segment count (3 for boattail): accepted as declaration.
    res = _analyze("body_boattail", hints={"segment_count_hint": 3})
    g = res["geometry_semantics"]
    body_segs = [s for s in g["segments"] if s["kind"] != "tail_base"]
    assert len(body_segs) == 3
    assert all(s["source"] == "user_declared" and s["confidence"] == "high"
               for s in body_segs)
    assert g["segments"][-1]["kind"] == "tail_base"
    assert g["questions"] == []
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert _a0_invariants(res)["status"] == "suggested_hint_only_not_executable"
    assert "segment_count_hint(match)" in res["provenance"]["hint_meta"]["used"]

    # Same for the 2-body-segment plain body.
    res2 = _analyze("body_plain", hints={"segment_count_hint": 2})
    g2 = res2["geometry_semantics"]
    assert len([s for s in g2["segments"] if s["kind"] != "tail_base"]) == 2
    assert g2["questions"] == [] and g2["needs_confirmation"] is False
    assert _a0_invariants(res2)["status"] == "suggested_hint_only_not_executable"

    # Any mismatch is a conflict: remapped segments + question + withheld.
    for variant, want in (("body_boattail", 2), ("body_boattail", 5),
                          ("body_plain", 4)):
        res_bad = _analyze(variant, hints={"segment_count_hint": want})
        bg = res_bad["geometry_semantics"]
        segs = bg["segments"]
        body_segs = [s for s in segs if s["kind"] != "tail_base"]
        assert len(body_segs) == want, (variant, want, segs)
        assert segs[-1]["kind"] == "tail_base"
        assert abs(segs[-1]["x_end"] - segs[-1]["x_start"]) < 1e-9
        assert all(s["source"] == "user_declared" for s in segs)
        assert all(s["confidence"] == "medium" for s in body_segs)
        assert any("confirm" in q.lower() or "segment_count_hint" in q.lower()
                   for q in bg["questions"]), (variant, want, bg["questions"])
        _assert_withheld_conflict(res_bad)
        assert "segment_count_hint(remapped)" in res_bad["provenance"]["hint_meta"]["used"]

    # Invalid count hints must not silently pass; question + withheld.
    for bad_count in (0, -2, "bad", float("nan"), float("inf")):
        res_inv = _analyze("body_boattail", hints={"segment_count_hint": bad_count})
        ig = res_inv["geometry_semantics"]
        assert ig["questions"], bad_count
        assert any("segment_count_hint" in q for q in ig["questions"]), bad_count
        _assert_withheld_conflict(res_inv)


def test_user_axis_rotated_geometry_direction_and_origin():
    v, t = _make_geometry("body_boattail")
    axis_x = G.analyze_geometry(v, t, axis="x")
    gx = axis_x["geometry_semantics"]
    assert gx["axis"]["source"] == "user"
    assert gx["coordinate_system"]["axis_source"] == "user"
    assert gx["coordinate_system"]["axis_evidence"]["origin_determination"] == (
        "fitted_offset_along_user_direction")
    assert np.allclose(gx["axis"]["direction"], [1.0, 0.0, 0.0], atol=1e-6)
    assert 0.17 <= gx["D_m"] <= 0.23 and 1.9 <= gx["L_m"] <= 2.1
    assert gx["layout_family"] == "body_only"
    assert gx["low_confidence"] is False and gx["needs_confirmation"] is False
    assert _a0_invariants(axis_x)["status"] == "suggested_hint_only_not_executable"

    # Rotate body 30 deg about Z; user supplies matching mapped axis+origin.
    th = math.radians(30.0)
    rot = np.array([[math.cos(th), -math.sin(th), 0.0],
                    [math.sin(th), math.cos(th), 0.0],
                    [0.0, 0.0, 1.0]])
    vr = (rot @ v.T).T
    direction = [math.cos(th), math.sin(th), 0.0]
    mapped = G.analyze_geometry(
        vr, t, axis={"direction": direction, "origin_m": [0.0, 0.0, 0.0]})
    gm = mapped["geometry_semantics"]
    assert gm["axis"]["source"] == "user"
    assert np.allclose(gm["axis"]["direction"], direction, atol=1e-6)
    assert np.allclose(gm["axis"]["origin_m"], [0.0, 0.0, 0.0], atol=1e-6)
    assert gm["coordinate_system"]["axis_evidence"]["origin_determination"] == "user_given"
    assert 0.17 <= gm["D_m"] <= 0.23 and 1.9 <= gm["L_m"] <= 2.1
    assert gm["layout_family"] == "body_only"
    assert gm["low_confidence"] is False and gm["needs_confirmation"] is False
    assert _a0_invariants(mapped)["status"] == "suggested_hint_only_not_executable"
    for box in mapped["a0_roi_boxes_or_budget"]["boxes"]:
        assert np.allclose(box["axes"]["x"], direction, atol=1e-6)

    # Direction-only user axis: origin is fitted along the supplied direction.
    fitted = G.analyze_geometry(vr, t, axis={"direction": direction})
    gf = fitted["geometry_semantics"]
    assert gf["axis"]["source"] == "user"
    assert gf["coordinate_system"]["axis_evidence"]["origin_determination"] == (
        "fitted_offset_along_user_direction")
    assert np.allclose(gf["axis"]["direction"], direction, atol=1e-6)
    assert 0.17 <= gf["D_m"] <= 0.23 and 1.9 <= gf["L_m"] <= 2.1
    assert gf["low_confidence"] is False and gf["needs_confirmation"] is False


def test_bad_geometry_inputs_raise_geometry_input_error():
    v, t = _make_geometry("body_boattail")
    bad_vertices = [
        np.empty((0, 3)), np.zeros((3, 3)), np.zeros((5, 2)),
        np.full((10, 3), np.nan), np.full((10, 3), np.inf),
        np.array([["a", "b", "c"]] * 5),
        np.array([[object(), object(), object()]] * 5),
        np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0],
                  [2.0, 0.0, 0.0], [3.0, 0.0, 0.0]]),
    ]
    for bad in bad_vertices:
        try:
            G.analyze_geometry(bad, None)
        except G.GeometryInputError:
            pass
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"bad vertices raised raw {type(exc).__name__}: {exc}") from exc
        else:
            raise AssertionError(f"bad vertices accepted: {bad.shape}")

    for bad_tris in (
        np.zeros((4, 2), dtype=np.int64),
        np.array([[0, 1, len(v)]], dtype=np.int64),
        np.array([[0, 1, -1]], dtype=np.int64),
        np.array([[0.0, 1.0, 2.0]], dtype=np.float64),
        np.array([["a", "b", "c"]]),
        np.array([[True, False, True]], dtype=bool),
        np.array([[object(), 1, 2]], dtype=object),
    ):
        try:
            G.analyze_geometry(v, bad_tris)
        except G.GeometryInputError:
            pass
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                f"bad triangles raised raw {type(exc).__name__}: {exc}") from exc
        else:
            raise AssertionError("bad triangle indices accepted")

    for bad_axis in ([0.0, 0.0, 0.0], {"direction": [0.0, 0.0, 0.0]}):
        try:
            G.analyze_geometry(v, t, axis=bad_axis)
        except G.GeometryInputError:
            pass
        else:
            raise AssertionError(f"zero axis accepted: {bad_axis}")
    try:
        G.load_geometry("no-such-file.stl", fmt="not-a-format")
    except G.GeometryInputError:
        pass
    else:
        raise AssertionError("unknown format must raise GeometryInputError")
    try:
        G._unit_scale("parsec")
    except G.GeometryInputError:
        pass
    else:
        raise AssertionError("unknown units must raise GeometryInputError")


def _cli_error(argv):
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc = G.main(argv)
    except SystemExit as exc:
        raise AssertionError(f"CLI raised SystemExit({exc.code}) for {argv}") from exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"CLI leaked raw {type(exc).__name__}: {exc} for argv={argv}") from exc
    assert rc == 2, (rc, out.getvalue(), err.getvalue())
    assert out.getvalue() == "", out.getvalue()
    stderr = err.getvalue()
    assert "Traceback" not in stderr and "Traceback" not in out.getvalue(), stderr
    lines = [ln for ln in stderr.splitlines() if ln.strip()]
    assert lines, "CLI error must write structured stderr"
    payload = json.loads(lines[-1])
    assert isinstance(payload, dict) and payload.get("error"), payload
    return payload


def test_cli_error_contract_structured_json_and_no_output_on_failure():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        missing = td / "does_not_exist.stl"
        out_missing = td / "out_missing.json"
        payload = _cli_error(["--input", str(missing), "--output", str(out_missing)])
        assert "FileNotFoundError" in payload["error"] or "not found" in payload["error"]
        assert payload.get("input") == str(missing)
        assert not out_missing.exists()

        # Existing point file so bad hints/axis are the failing arguments.
        points = td / "points.npy"
        np.save(points, np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0],
                                  [2.0, 0.0, 0.0], [3.0, 0.0, 0.0],
                                  [4.0, 0.0, 0.0]]))
        out_hints = td / "out_hints.json"
        payload_h = _cli_error(["--input", str(points), "--hints", "{bad",
                                "--output", str(out_hints)])
        assert "JSON" in payload_h["error"] or "hints" in payload_h["error"].lower()
        assert not out_hints.exists()

        out_axis = td / "out_axis.json"
        payload_a = _cli_error(["--input", str(points), "--axis", "x,y",
                                "--origin", "0,0,0", "--output", str(out_axis)])
        assert "axis" in payload_a["error"].lower() or "float" in payload_a["error"].lower()
        assert not out_axis.exists()

        # CLI bad geometry (NaN points) is a clean rc=2 structured error too.
        nan_points = td / "nan_points.npy"
        bad = np.zeros((12, 3), dtype=np.float64)
        bad[:, 1] = np.nan
        np.save(nan_points, bad)
        out_nan = td / "out_nan.json"
        payload_n = _cli_error(["--input", str(nan_points), "--units", "m",
                                "--output", str(out_nan)])
        assert payload_n.get("input") == str(nan_points)
        assert not out_nan.exists()

        # Units, output format, origin shape, hints-file are structured rc=2 too.
        out_units = td / "out_units.json"
        payload_u = _cli_error(["--input", str(points), "--units", "parsec",
                                "--output", str(out_units)])
        assert "unit" in payload_u["error"].lower()
        assert not out_units.exists()

        out_fmt = td / "out_fmt.json"
        payload_f = _cli_error(["--input", str(points), "--format", "bogus",
                                "--output", str(out_fmt)])
        assert "format" in payload_f["error"].lower() or "choice" in payload_f["error"].lower()
        assert not out_fmt.exists()

        out_origin = td / "out_origin.json"
        payload_o = _cli_error(["--input", str(points), "--axis", "x",
                                "--origin", "0,0", "--output", str(out_origin)])
        assert "origin" in payload_o["error"].lower()
        assert not out_origin.exists()

        out_hf = td / "out_hints_file.json"
        payload_hf = _cli_error(["--input", str(points),
                                 "--hints-file", str(td / "missing_hints.json"),
                                 "--output", str(out_hf)])
        assert "hint" in payload_hf["error"].lower()
        assert not out_hf.exists()


def test_geometry_semantics_architecture_is_offline_only():
    path = ROOT / "cfdautopipe" / "geometry_semantics.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden_prefixes = (
        "cfdautopipe.service", "cfdautopipe.report", "cfdautopipe.solve",
        "cfdautopipe.results_json", "ansys", "fluent", "pyfluent",
    )
    all_imports = []
    top_imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            all_imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            all_imports.append(node.module or "")
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            top_imports.append(node.module or "")
    for mod in all_imports:
        assert not mod.startswith(forbidden_prefixes), mod
        assert not mod.startswith("cfdautopipe"), mod
    assert not any(m.split(".")[0] in ("h5py", "pyvista", "scipy")
                   for m in top_imports), top_imports
    assert {"numpy", "json", "pathlib"} <= {m.split(".")[0] for m in top_imports}

    # Fresh interpreter: importing the module must not import heavy stacks.
    script = "\n".join([
        "import sys",
        "for m in ('ansys','ansys.fluent.core','fluent','pyfluent',",
        "          'cfdautopipe.service','cfdautopipe.service.solve',",
        "          'cfdautopipe.report','cfdautopipe.report_hook',",
        "          'cfdautopipe.results_json','h5py','pyvista'):",
        "    sys.modules[m] = None",
        "import cfdautopipe.geometry_semantics as G",
        "assert G.SCHEMA_VERSION == 'geometry_semantics/0.1'",
        "assert callable(G.analyze_geometry) and callable(G.propose_a0)",
        "print('offline-import-ok')",
    ])
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and "offline-import-ok" in proc.stdout, (
        proc.stdout, proc.stderr)

    # In-memory triangle analysis also works without h5py/pyvista/report.
    v, t = _make_geometry("main4")
    with mock.patch.dict(sys.modules, {
        "h5py": None, "pyvista": None, "cfdautopipe.report": None,
        "cfdautopipe.report_hook": None, "cfdautopipe.service.solve": None,
        "ansys.fluent.core": None,
    }):
        res = G.analyze_geometry(v, t)
    assert res["geometry_semantics"]["layout_family"] == "main_wing_only"
    assert _a0_invariants(res)["status"] == "suggested_hint_only_not_executable"


def test_optional_nasa_m1_wall_hdf5_regression():
    """Optional real NASA TN D-839 M1 wall HDF5 regression; skips if data absent."""
    candidates = [
        ROOT / "data" / "scratch" / "model_poc_round2_nasa_tn_d839" /
        "mesh_m1" / "tn_d839_model1_bw_m1.msh.h5",
    ]
    h5 = next((p for p in candidates if p.is_file()), None)
    if h5 is None:
        print("  skip optional NASA M1 HDF5 regression (local fixture absent)")
        return
    try:
        import h5py  # noqa: F401
    except Exception:
        print("  skip optional NASA M1 HDF5 regression (h5py unavailable)")
        return
    before = (h5.stat().st_size, h5.stat().st_mtime_ns)
    res = G.analyze_file(h5, units="mm")
    after = (h5.stat().st_size, h5.stat().st_mtime_ns)
    assert before == after, "analysis must be read-only"
    g = res["geometry_semantics"]
    assert g["schema_version"] == G.SCHEMA_VERSION
    assert 0.060 <= g["D_m"] <= 0.075, g["D_m"]
    assert 1.15 <= g["L_m"] <= 1.40, g["L_m"]
    assert g["layout_family"] == "main_wing_only"
    assert len(g["wing_groups"]) == 1
    w = g["wing_groups"][0]
    assert w["kind"] == "main_wing" and w["count"] == 4
    assert g["D_evidence"]["D_not_from_wing_span"] is True
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert g["questions"] == []
    a0 = _a0_invariants(res)
    assert a0["status"] == "suggested_hint_only_not_executable"
    prov = res["provenance"]
    assert prov["input_kind"] == "fluent_hdf5_face_zone"
    assert prov["input_units"] == "mm"
    assert prov["path"] == str(h5)
    assert prov["triangle_count"] > 10_000 and prov["node_count"] > 5_000
    assert prov["runtime_total_s"] >= 0


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all geometry-semantics tests passed ({len(fns)})")
