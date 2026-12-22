"""Independent offline regression tests for Route-A refinement advice.

The module under test is an *advisory-only* suggestion layer.  These tests
check its public contract, honesty flags, provenance/priority rules, pure
JSON/determinism/purity, budget arithmetic, user overrides, real read-only
fixtures (skipped when absent) and offline architecture.  No mesher, solver,
Fluent, SpaceClaim, network or CUA is used, and no file is written under data/.

Run: .venv\\Scripts\\python.exe tests\\test_route_a_refinement_advice.py
"""
from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import inspect
import json
import math
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import route_a_refinement_advice as A  # noqa: E402
from cfdautopipe.route_a_refinement_advice import (  # noqa: E402
    build_refinement_advice as build,
)

ADVISORY = "advisory_hint_only_not_executable"
WITHHELD = "withheld_needs_input_not_executable"
FLAGS = ("advisory_only", "executable", "mesh_recipe", "confirmed",
         "quality_validated")
AUTO_ROLES = {"nose", "mid_body", "tail_cone", "tail_base", "wake",
              "main_wing", "canard", "tail_wing", "tandem_wing", "wing_group"}
SOURCES = {"user_declared", "template", "geometry_semantics", "auto_inference"}
CONFIDENCE = {"high", "medium", "low", "unknown"}
TOP_KEYS = {
    "schema_version", "module_version", "kind", "status", "advisory_only",
    "executable", "mesh_recipe", "confirmed", "quality_validated", "partial",
    "validation", "priority_order", "note", "inputs", "reference", "upstream",
    "boxes", "axial_partition", "withheld", "questions", "needs_input",
    "warnings", "conflicts", "budget", "optional_hints", "assumptions",
    "limitations", "not_generated", "advice_sha256",
}


# ---------------------------------------------------------------------------
# Independent fixture builders / math helpers
# ---------------------------------------------------------------------------
def _close(a, b, *, rel=1e-9, abs_tol=1e-9):
    return abs(float(a) - float(b)) <= max(abs_tol, rel * max(1.0, abs(float(a)), abs(float(b))))


def _assert_close(a, b, *, rel=1e-9, abs_tol=1e-9, msg=""):
    assert _close(a, b, rel=rel, abs_tol=abs_tol), f"{msg}: {a!r} != {b!r}"


def _assert_vec_close(a, b, *, rel=1e-8, abs_tol=1e-8, msg=""):
    assert len(a) == len(b), (msg, a, b)
    for x, y in zip(a, b):
        _assert_close(x, y, rel=rel, abs_tol=abs_tol, msg=msg)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def _norm(a):
    return math.sqrt(_dot(a, a))


def _normalize(a):
    n = _norm(a)
    return [x / n for x in a]


def _expected_basis(u):
    """Independent re-derivation of the documented deterministic basis rule."""
    u = _normalize(u)
    ref = [0.0, 0.0, 1.0] if abs(u[2]) < 0.9 else [0.0, 1.0, 0.0]
    e1 = _normalize(_cross(u, ref))
    e2 = _normalize(_cross(u, e1))
    return e1, e2


def _seg(kind, x0, x1, *, name=None, source="auto", confidence="high", **extra):
    out = {
        "name": name or f"seg_{kind}",
        "kind": kind,
        "x_start": float(x0),
        "x_end": float(x1),
        "source": source,
        "confidence": confidence,
        "evidence": {"fixture": True},
    }
    out.update(extra)
    return out


def _wing(kind, x0, x1, tip_r, angles=(0.0, 90.0, 180.0, 270.0), *, wid,
          x_rel=None, count=None, source="auto", confidence="high", **extra):
    aos = {"tip_radius_m": float(tip_r)}
    if angles is not None:
        aos["lobe_angles_deg"] = [
            float(a) if isinstance(a, (int, float)) and not isinstance(a, bool) else a
            for a in angles
        ]
        if count is None:
            count = len(angles)
    out = {
        "id": wid,
        "kind": kind,
        "x_range": [float(x0), float(x1)],
        "x_center_rel_L": x_rel,
        "count": count if count is not None else 0,
        "lobe_count": count if count is not None else 0,
        "angle_or_span": aos,
        "source": source,
        "confidence": confidence,
        "evidence": {"fixture": True},
    }
    out.update(extra)
    return out


def _geo(D=2.0, L=7.7, *, segments=None, wings=None, body_span=None,
         axis_dir=(1.0, 0.0, 0.0), origin=(0.0, 0.0, 0.0), axis_conf="high",
         d_conf="high", low=False, confirm=False, unsupported=False, **extra):
    if segments is None:
        segments = [
            _seg("nose", 0.0, 1.2),
            _seg("mid_body", 1.2, 5.6),
            _seg("tail_cone", 5.6, 7.7),
            _seg("tail_base", 7.7, 7.7),
        ]
    if body_span is None:
        pairs = []
        for s in segments:
            if not isinstance(s, dict):
                continue
            a, b = s.get("x_start"), s.get("x_end")
            if (isinstance(a, (int, float)) and not isinstance(a, bool)
                    and isinstance(b, (int, float)) and not isinstance(b, bool)
                    and math.isfinite(float(a)) and math.isfinite(float(b))
                    and b >= a):
                pairs.append((float(a), float(b)))
        body_span = [min(p[0] for p in pairs), max(p[1] for p in pairs)] if pairs else None
    g = {
        "schema_version": "geometry_semantics/0.1",
        "D_m": D,
        "D_confidence": d_conf,
        "D_evidence": {"method": "synthetic_fixture"},
        "L_m": L,
        "L_source": "auto",
        "body_span_m": body_span,
        "axis": {
            "origin_m": [float(x) for x in origin],
            "direction": [float(x) for x in axis_dir],
            "source": "auto",
            "confidence": axis_conf,
            "evidence": {"fixture": True},
        },
        "segments": segments,
        "wing_groups": list(wings or []),
        "layout_family": "synthetic",
        "layout_confidence": "high",
        "low_confidence": low,
        "needs_confirmation": confirm,
        "unsupported": unsupported,
        "questions": [],
        "warnings": [],
    }
    g.update(extra)
    return g


def _boattail(D=2.0, L=7.7, *, wings=None, **kw):
    if wings is None:
        wings = [_wing("main_wing", 4.0, 5.6, 4.2, wid="wg_main", x_rel=0.62)]
    return _geo(D, L, wings=wings, **kw)


def _plain_body(D=2.0, L=7.7, **kw):
    segs = [_seg("nose", 0.0, 1.2), _seg("mid_body", 1.2, L),
            _seg("tail_base", L, L)]
    return _geo(D, L, segments=segs, wings=[], **kw)


def _code_set(items):
    return {x.get("code") for x in items}


def _role_map(res):
    out = {}
    for b in res["boxes"]:
        out.setdefault(b["role"], []).append(b)
    return out


def _assert_plain_json(value, path="root"):
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        assert math.isfinite(value), f"non-finite float at {path}: {value!r}"
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _assert_plain_json(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for k, item in value.items():
            assert isinstance(k, str), f"non-str key at {path}: {k!r}"
            _assert_plain_json(item, f"{path}.{k}")
        return
    raise AssertionError(f"non-JSON object at {path}: {type(value).__name__}")


def _walk_keys(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            yield path + (k,), k, v
            yield from _walk_keys(v, path + (k,))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk_keys(v, path + (i,))


def _check_advice(res):
    """Contract invariants that must hold on every branch."""
    assert isinstance(res, dict) and TOP_KEYS <= set(res), TOP_KEYS - set(res)
    assert res["schema_version"] == "route_a_refinement_advice/0.1"
    assert res["kind"] == "route_a_refinement_advice"
    assert res["advisory_only"] is True
    assert res["executable"] is False
    assert res["mesh_recipe"] is False
    assert res["confirmed"] is False
    assert res["quality_validated"] is False
    assert isinstance(res["partial"], bool)
    assert res["validation"]["mesher_invoked"] is False
    assert res["validation"]["solver_quality_checked"] is False
    assert res["validation"]["quality_guaranteed"] is False
    assert res["validation"]["cell_count_guaranteed"] is False
    assert res["status"] in (ADVISORY, WITHHELD)
    assert res["priority_order"] == [
        "user_declared", "template", "geometry_semantics", "auto_inference",
        "unknown_or_questions"]
    for name in ("boxes", "withheld", "questions", "warnings", "conflicts",
                 "assumptions", "limitations", "not_generated"):
        assert isinstance(res[name], list), name
    assert {"Fluent TUI commands", "FTM task/field settings",
            "SpaceClaim operations", "YAML mesh recipe",
            "executable mesh plan"} <= set(res["not_generated"])

    # Pure JSON + deterministic self-hash.
    _assert_plain_json(res)
    text = json.dumps(res, allow_nan=False, ensure_ascii=False)
    roundtrip = json.loads(text)
    assert roundtrip == res
    body = {k: v for k, v in res.items() if k != "advice_sha256"}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    expected_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert res["advice_sha256"] == expected_hash
    assert len(res["advice_sha256"]) == 64

    # No executable / command-generation keys anywhere.
    for path, key, val in _walk_keys(res):
        low = key.lower()
        if key == "mesh_recipe":
            assert val is False, f"{path} mesh_recipe must be False"
            continue
        for bad in ("command", "yaml", "tui", "fluent", "recipe"):
            assert bad not in low, f"forbidden output key {path}: {key!r}"
        assert low not in ("script", "run_script", "shell_script"), f"forbidden key {path}"
        if low == "executable":
            assert val is False, f"advisory output must never be executable: {path}={val!r}"

    # Questions / withheld / needs_input shapes.
    fields = []
    for q in res["questions"]:
        assert {"code", "severity", "message", "needs_input"} <= set(q)
        assert isinstance(q["code"], str) and q["code"]
        assert q["severity"] in ("warning", "block"), q
        assert isinstance(q["message"], str) and q["message"]
        assert isinstance(q["needs_input"], list)
        for f in q["needs_input"]:
            if f not in fields:
                fields.append(f)
    assert res["needs_input"] == fields
    for w in res["withheld"]:
        assert isinstance(w, dict) and {"role", "code", "reason"} <= set(w)
        assert isinstance(w["code"], str) and w["code"]
        assert isinstance(w["reason"], str) and w["reason"]
        assert isinstance(w["role"], str) and w["role"]

    ref = res["reference"]
    assert isinstance(ref, dict)
    assert isinstance(ref.get("D_units_note"), str) and ref["D_units_note"]
    assert "not re-verified" in ref["D_units_note"]
    assert "D_confidence" in ref and "D_evidence" in ref
    D_scale = ref["D_m"] if ref["D_usable_for_scaling"] else None
    ax = ref.get("axis")
    tb = ref.get("transverse_basis")
    boxes = res["boxes"]
    assert isinstance(boxes, list)
    if boxes:
        assert res["status"] == ADVISORY
    else:
        assert res["status"] == WITHHELD
        # Withheld output must explain itself: no silent empty recommendation.
        assert any(q["code"] == "Q_NO_CANDIDATE_REGIONS" for q in res["questions"]), res["questions"]
        assert any(w["code"] == "Q_NO_CANDIDATE_REGIONS" for w in res["withheld"]), res["withheld"]
        assert "segments_or_wing_groups" in res["needs_input"]
    assert res["partial"] == bool(boxes and (res["withheld"] or res["questions"]))

    seen_ids = set()
    for b in boxes:
        assert {"id", "name", "role", "source", "confidence", "evidence",
                "reason", "status", "enabled", "requires_confirmation",
                "geometry_box", "target_cell_size", "budget_estimate",
                "advisory_only", "executable", "confirmed", "frame"} <= set(b), sorted(b)
        assert isinstance(b["id"], str) and b["id"] == b["name"] and b["id"]
        assert b["id"] not in seen_ids, f"duplicate box id {b['id']}"
        seen_ids.add(b["id"])
        assert isinstance(b["role"], str) and b["role"]
        assert isinstance(b["reason"], str) and b["reason"]
        assert b["status"] == "advisory_not_executable"
        assert b["enabled"] is True
        assert b["requires_confirmation"] is True
        assert b["advisory_only"] is True
        assert b["executable"] is False and b["confirmed"] is False
        if b["source"] == "user_declared":
            pass
        else:
            assert b["role"] in AUTO_ROLES, (b["role"], b["source"])
        assert b["source"] in SOURCES, (b["id"], b["source"])
        assert b["confidence"] in CONFIDENCE, (b["id"], b["confidence"])
        assert b["frame"] in ("body_axis", "flow_axis")

        gb = b["geometry_box"]
        cell = b["target_cell_size"]
        est = b["budget_estimate"]
        assert {"axial_range_m", "axial_range_D", "transverse_center_m",
                "transverse_half_extent_m", "transverse_half_extent_D",
                "length_m", "length_D", "center_m", "axes"} <= set(gb)
        a0, a1 = gb["axial_range_m"]
        d_ax = a1 - a0
        h1 = gb["transverse_half_extent_m"]["e1"]
        h2 = gb["transverse_half_extent_m"]["e2"]
        c1, c2 = gb["transverse_center_m"]
        lx, ly, lz = gb["length_m"]["axial"], gb["length_m"]["e1"], gb["length_m"]["e2"]
        assert d_ax > 0.0 and h1 > 0.0 and h2 > 0.0
        _assert_close(lx, d_ax, rel=1e-12, msg="axial length")
        _assert_close(ly, 2.0 * h1, rel=1e-12, msg="e1 length")
        _assert_close(lz, 2.0 * h2, rel=1e-12, msg="e2 length")
        for v in (a0, a1, h1, h2, c1, c2, lx, ly, lz, *gb["center_m"]):
            assert isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        axes = gb["axes"]
        assert set(axes) == {"x", "e1", "e2"}
        for key in ("x", "e1", "e2"):
            assert len(axes[key]) == 3
            _assert_close(_norm(axes[key]), 1.0, rel=1e-8, abs_tol=1e-8, msg=f"unit {key}")
        _assert_close(_dot(axes["x"], axes["e1"]), 0.0, abs_tol=1e-8)
        _assert_close(_dot(axes["x"], axes["e2"]), 0.0, abs_tol=1e-8)
        _assert_close(_dot(axes["e1"], axes["e2"]), 0.0, abs_tol=1e-8)
        _assert_close(_dot(_cross(axes["x"], axes["e1"]), axes["e2"]), 1.0,
                      abs_tol=1e-7, msg="right-handed axes")
        if ax is not None:
            if b["frame"] == "body_axis":
                _assert_vec_close(axes["x"], ax["direction"], rel=1e-7, abs_tol=1e-7,
                                  msg=f"{b['id']} body axes.x")
                if tb is not None:
                    _assert_vec_close(axes["e1"], tb["e1"], rel=1e-7, abs_tol=1e-7,
                                      msg=f"{b['id']} body axes.e1")
                    _assert_vec_close(axes["e2"], tb["e2"], rel=1e-7, abs_tol=1e-7,
                                      msg=f"{b['id']} body axes.e2")
                frame_origin = ax["origin_m"]
            else:
                fd = ref["flow"]["direction"]
                assert fd is not None
                _assert_vec_close(axes["x"], fd, rel=1e-7, abs_tol=1e-7,
                                  msg=f"{b['id']} flow axes.x")
                frame_origin = b["evidence"]["anchor"]["start_point_m"]
            ac = 0.5 * (a0 + a1)
            expected_center = [
                frame_origin[i] + ac * axes["x"][i] + c1 * axes["e1"][i] + c2 * axes["e2"][i]
                for i in range(3)
            ]
            _assert_vec_close(gb["center_m"], expected_center, rel=1e-7, abs_tol=1e-7,
                              msg=f"{b['id']} center placement")
        if D_scale is not None:
            _assert_vec_close(gb["axial_range_D"], [a0 / D_scale, a1 / D_scale],
                              rel=1e-8, abs_tol=1e-9, msg=f"{b['id']} axial_range_D")
            _assert_close(gb["transverse_half_extent_D"]["e1"], h1 / D_scale,
                          rel=1e-8, abs_tol=1e-9)
            _assert_close(gb["transverse_half_extent_D"]["e2"], h2 / D_scale,
                          rel=1e-8, abs_tol=1e-9)
            _assert_close(gb["length_D"]["axial"], lx / D_scale, rel=1e-8, abs_tol=1e-9)
            _assert_close(gb["length_D"]["e1"], ly / D_scale, rel=1e-8, abs_tol=1e-9)
            _assert_close(gb["length_D"]["e2"], lz / D_scale, rel=1e-8, abs_tol=1e-9)
        else:
            assert gb["axial_range_D"] is None
            assert gb["transverse_half_extent_D"] is None
            assert gb["length_D"] is None

        assert {"h_m", "h_over_D", "D_over_n", "source"} <= set(cell)
        assert cell["h_m"] > 0.0 and math.isfinite(cell["h_m"])
        assert isinstance(cell["source"], str) and cell["source"]
        if D_scale is not None:
            _assert_close(cell["h_over_D"], cell["h_m"] / D_scale, rel=1e-8, abs_tol=1e-9,
                          msg=f"{b['id']} h_over_D")
            _assert_close(cell["D_over_n"], D_scale / cell["h_m"], rel=1e-8, abs_tol=1e-9,
                          msg=f"{b['id']} D_over_n")
        else:
            assert cell["h_over_D"] is None and cell["D_over_n"] is None
        assert est["not_a_guarantee"] is True
        assert est["formula"] == "L_axial * L_e1 * L_e2 / h_m^3"
        expected_cells = (lx * ly * lz) / (cell["h_m"] ** 3)
        _assert_close(est["uniform_fill_cells_order"], expected_cells, rel=1e-10,
                      abs_tol=1e-9, msg=f"{b['id']} cells")
        assert est["uniform_fill_cells_order"] > 0.0

    # Budget summary arithmetic and consistency.
    bud = res["budget"]
    assert {"limits", "box_count", "sum_box_volume_m3", "sum_box_volume_D3",
            "nominal_cells_order", "initial_nominal_cells_order_before_budget_degrade",
            "method", "assumptions", "within_limits", "max_boxes_trimmed",
            "cell_cap_exceeded", "cell_cap_satisfied_after_degrade",
            "degrade_actions", "budget_warning", "by_box", "note"} <= set(bud)
    assert bud["box_count"] == len(boxes)
    assert bud["within_limits"] is True
    cap = bud["limits"]["max_cells_estimate"]
    if cap is not None:
        assert bud["nominal_cells_order"] <= cap + 1e-9, (bud["nominal_cells_order"], cap)
    vol = sum(b["geometry_box"]["length_m"]["axial"]
              * b["geometry_box"]["length_m"]["e1"]
              * b["geometry_box"]["length_m"]["e2"] for b in boxes)
    nominal = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in boxes)
    _assert_close(bud["sum_box_volume_m3"], vol, rel=1e-10, abs_tol=1e-12)
    _assert_close(bud["nominal_cells_order"], nominal, rel=1e-10, abs_tol=1e-9)
    if D_scale is not None:
        _assert_close(bud["sum_box_volume_D3"], vol / (D_scale ** 3), rel=1e-10, abs_tol=1e-12)
    else:
        assert bud["sum_box_volume_D3"] is None
    assert len(bud["by_box"]) == len(boxes)
    for row, b in zip(bud["by_box"], boxes):
        assert row["id"] == b["id"] and row["role"] == b["role"]
        _assert_close(row["nominal_cells_order"],
                      b["budget_estimate"]["uniform_fill_cells_order"],
                      rel=1e-12, abs_tol=1e-9)
    assert bud["max_boxes_trimmed"] == any(
        w.get("code") == "Q_BUDGET_MAX_BOXES" for w in res["withheld"])
    if bud["budget_warning"] is not None:
        assert bud["budget_warning"] in res["warnings"]
        assert any(v in bud["budget_warning"].lower()
                   for v in ("not a", "not measured", "order-of-magnitude"))
    if cap is None:
        assert bud["cell_cap_exceeded"] is False
    hints = res["optional_hints"]
    assert "background_scale" in hints and "wake" in hints and "boundary_layer" in hints
    assert hints["background_scale"]["executable"] is False
    assert hints["boundary_layer"]["executable"] is False
    return res


# ---------------------------------------------------------------------------
# 1. Schema / honesty / purity
# ---------------------------------------------------------------------------
def test_schema_honesty_flags_json_hash_and_box_invariants():
    res = _check_advice(build(_boattail(), flow="x"))
    assert [b["role"] for b in res["boxes"]] == [
        "nose", "main_wing", "tail_cone", "tail_base", "wake"]
    assert res["status"] == ADVISORY
    assert res["advisory_only"] is True and res["executable"] is False
    assert res["mesh_recipe"] is False and res["quality_validated"] is False
    assert res["confirmed"] is False
    for b in res["boxes"]:
        assert b["advisory_only"] is True and b["executable"] is False
        assert b["confirmed"] is False and b["requires_confirmation"] is True
        assert b["budget_estimate"]["not_a_guarantee"] is True
        assert "note" in b["geometry_box"] and "note" in b["target_cell_size"]
        assert "NOT" in b["geometry_box"]["note"] and "NOT" in b["target_cell_size"]["note"]
    assert res["priority_order"][0] == "user_declared"
    assert res["priority_order"][-1] == "unknown_or_questions"
    assert "not" in res["note"].lower()
    for w in res["warnings"]:
        assert isinstance(w, str) and w
    # Explicitly show the output is plain JSON data after roundtrip.
    rt = json.loads(json.dumps(res, allow_nan=False))
    _check_advice(rt)
    assert rt["advice_sha256"] == res["advice_sha256"]


def test_determinism_input_immutability_order_and_no_side_effects():
    geo = _boattail(wings=[
        _wing("canard", 1.0, 1.8, 2.0, (90.0, 270.0), wid="wg_canard", x_rel=0.18, count=2),
        _wing("main_wing", 4.0, 5.6, 4.2, wid="wg_main", x_rel=0.62),
    ])
    user = {"boxes": [{
        "role": "custom_roi", "axial_range_m": [1.2, 3.4],
        "transverse_half_extent_m": {"e1": 0.5, "e2": 0.25},
        "transverse_center_m": [0.1, -0.2], "target_cell_size_m": 0.05,
        "name": "Custom ROI",
    }]}
    budget = {"max_boxes": 8, "warn_cells_estimate": 2.0e6}
    options = {"wing_box_mode": "group"}
    geo0, user0, budget0, options0 = (copy.deepcopy(x) for x in (geo, user, budget, options))
    defaults_opts = copy.deepcopy(A.DEFAULT_OPTIONS)
    defaults_bud = copy.deepcopy(A.DEFAULT_BUDGET)

    r1 = _check_advice(build(geo, user_declared=user, flow="x", budget=budget, options=options))
    r2 = _check_advice(build(geo, user_declared=user, flow="x", budget=budget, options=options))
    assert r1 == r2 and r1["advice_sha256"] == r2["advice_sha256"]
    assert geo == geo0 and user == user0 and budget == budget0 and options == options0
    assert A.DEFAULT_OPTIONS == defaults_opts and A.DEFAULT_BUDGET == defaults_bud
    assert [b["role"] for b in r1["boxes"]][:2] == ["custom_roi", "nose"]
    assert [b["role"] for b in r1["boxes"]].count("main_wing") == 1
    assert [b["role"] for b in r1["boxes"]].count("canard") == 1

    # Key insertion order in mappings must not matter.
    reordered = json.loads(json.dumps(geo, sort_keys=True))
    r3 = build(reordered, user_declared=json.loads(json.dumps(user, sort_keys=True)),
               flow="x", budget=json.loads(json.dumps(budget, sort_keys=True)),
               options=json.loads(json.dumps(options, sort_keys=True)))
    assert r3 == r1
    # Feature list order should not matter for distinct, sortable features.
    swapped = copy.deepcopy(geo)
    swapped["segments"].reverse()
    swapped["wing_groups"].reverse()
    r4 = build(swapped, user_declared=user, flow="x", budget=budget, options=options)
    assert r4 == r1
    assert r4["advice_sha256"] == r1["advice_sha256"]

    # Global time / random state must not leak into the result.
    with mock.patch("time.time", return_value=123456789.0), \
            mock.patch("time.monotonic", return_value=4567.0), \
            mock.patch("time.perf_counter", return_value=99.0), \
            mock.patch("time.time_ns", return_value=10), \
            mock.patch("random.random", return_value=0.123), \
            mock.patch("uuid.uuid4", return_value=uuid.UUID(int=7)):
        r5 = build(geo, user_declared=user, flow="x", budget=budget, options=options)
    assert r5 == r1

    # Mutating the returned object must not affect inputs or subsequent calls.
    r1["boxes"][0]["geometry_box"]["axial_range_m"].append(999.0)
    r1["boxes"].clear()
    r6 = build(geo, user_declared=user, flow="x", budget=budget, options=options)
    assert r6 == r2
    assert geo == geo0 and user == user0

    # No filesystem / process / network side effects while computing.
    def forbidden(*args, **kwargs):
        raise AssertionError(f"side-effecting call attempted: {args[:1]}")

    old_cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as td:
        sentinel = Path(td) / "sentinel.txt"
        sentinel.write_text("keep", encoding="utf-8")
        before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in Path(td).iterdir()}
        os.chdir(td)
        try:
            with mock.patch.object(builtins, "open", side_effect=forbidden), \
                    mock.patch.object(os, "open", side_effect=forbidden), \
                    mock.patch.object(os, "mkdir", side_effect=forbidden), \
                    mock.patch.object(os, "remove", side_effect=forbidden), \
                    mock.patch.object(subprocess, "Popen", side_effect=forbidden), \
                    mock.patch.object(socket, "socket", side_effect=forbidden):
                r7 = build(geo, user_declared=user, flow="x", budget=budget, options=options)
        finally:
            os.chdir(old_cwd)
        after = {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in Path(td).iterdir()}
    assert r7 == r2
    assert after == before == {"sentinel.txt": before["sentinel.txt"]}


def test_invalid_inputs_withheld_and_unknown_keys_warn_only():
    bad_geos = [
        None, [], "geometry", 42, {},
        {"geometry_semantics": None},
        {"geometry_semantics": []},
        {"geometry_semantics": {}},
        {"geometry_semantics": "not-a-mapping"},
    ]
    for bad in bad_geos:
        res = _check_advice(build(bad))
        assert res["status"] == WITHHELD, repr(bad)
        assert res["boxes"] == []
        assert res["questions"], repr(bad)
        assert res["budget"]["box_count"] == 0
        assert res["budget"]["nominal_cells_order"] == 0.0
        assert res["optional_hints"]["wake"]["status"] in (
            "withheld", "disabled_by_options")
    assert _code_set(_check_advice(build(None))["questions"]) == {
        "Q_GEOMETRY_SEMANTICS_INVALID", "Q_NO_CANDIDATE_REGIONS"}
    # Recognised mapping without D/axis is still safely withheld.
    res = _check_advice(build({"D_m": None}))
    assert res["status"] == WITHHELD and res["boxes"] == []
    assert {"Q_D_MISSING", "Q_AXIS_MISSING"} <= _code_set(res["questions"])

    bad_budgets = [
        [], "cap", 5,
        {"max_boxes": -1}, {"max_boxes": 1.0}, {"max_boxes": True},
        {"max_boxes": "2"}, {"max_boxes": None},
        {"max_cells_estimate": 0}, {"max_cells_estimate": -1},
        {"max_cells_estimate": float("nan")}, {"max_cells_estimate": "1e6"},
        {"warn_cells_estimate": 0}, {"warn_cells_estimate": -5},
        {"warn_cells_estimate": float("inf")},
        {"d_tolerance_rel": -0.01}, {"d_tolerance_rel": float("nan")},
        {"d_range_m": [2.0, 1.0]}, {"d_range_m": [1.0]},
        {"d_range_m": [0.0, 2.0]}, {"d_range_m": ["a", 2.0]},
        {"d_range_m": "1,2"}, {"d_range_m": [1.0, float("inf")]},
    ]
    for bad in bad_budgets:
        res = _check_advice(build(_boattail(), flow="x", budget=bad))
        assert res["status"] == WITHHELD, bad
        assert res["boxes"] == [], bad
        assert "Q_BUDGET_INVALID" in _code_set(res["questions"]), bad
        assert res["budget"]["box_count"] == 0

    bad_options = [
        [], "opts", 7,
        {"wing_box_mode": "fan"}, {"wing_box_mode": ""},
        {"wing_box_mode": 1}, {"wing_box_mode": None},
        {"allow_wake": "yes"}, {"allow_base": 0}, {"allow_tail_cone": 1},
        {"nose_window_D": 0}, {"nose_window_D": -1.0},
        {"nose_window_D": float("inf")}, {"nose_window_D": True},
        {"wing_lead_margin_D": -0.1}, {"wing_cell_divisor": 0},
        {"tail_base_half_length_D": 0}, {"tail_base_half_extent_D": 0},
        {"lobe_half_angle_deg": 0}, {"lobe_half_angle_deg": 90.001},
        {"lobe_outer_radial_fraction": 0}, {"lobe_outer_radial_fraction": 1.0},
        {"max_cell_over_D": 0}, {"slenderness_threshold": 0},
        {"nose_cell_divisor": "30"}, {"include_midbody_boxes": 1},
    ]
    for bad in bad_options:
        res = _check_advice(build(_boattail(), flow="x", options=bad))
        assert res["status"] == WITHHELD, bad
        assert res["boxes"] == [], bad
        assert "Q_OPTIONS_INVALID" in _code_set(res["questions"]), bad

    for bad_user in ([], "user", 3, {"boxes": "not-a-list"}, {"boxes": {}}):
        res = _check_advice(build(_boattail(), flow="x", user_declared=bad_user))
        if not isinstance(bad_user, dict):
            assert res["status"] == WITHHELD and res["boxes"] == []
            assert "Q_USER_DECLARED_INVALID" in _code_set(res["questions"])
        else:
            # Invalid boxes container is recorded and withheld; legal auto boxes survive.
            assert "Q_USER_BOXES_INVALID" in _code_set(res["questions"])
            assert any(w.get("role") == "user_boxes" and w.get("code") == "Q_USER_BOXES_INVALID"
                       for w in res["withheld"])
            assert res["status"] == ADVISORY
            assert [b["role"] for b in res["boxes"]] == [
                "nose", "main_wing", "tail_cone", "tail_base", "wake"]

    base = _check_advice(build(_boattail(), flow="x"))
    for kwargs, key, container in (
        ({"options": {"mystery_option": 123}}, "mystery_option", "options"),
        ({"budget": {"mystery_budget": 123}}, "mystery_budget", "budget"),
        ({"user_declared": {"mystery_user": 123}}, "mystery_user", None),
    ):
        res = _check_advice(build(_boattail(), flow="x", **kwargs))
        assert res["status"] == ADVISORY
        assert res["boxes"] == base["boxes"]
        assert any(key in w for w in res["warnings"]), (key, res["warnings"])
        if container is not None:
            assert key not in res["inputs"][container]
    assert A.DEFAULT_OPTIONS == A.__dict__.get("DEFAULT_OPTIONS")


# ---------------------------------------------------------------------------
# 2. D / axis / flow provenance and overrides
# ---------------------------------------------------------------------------
def test_d_sources_precedence_conflicts_and_range():
    geo = _boattail()
    r = _check_advice(build(geo, flow="x"))
    assert r["reference"]["D_m"] == 2.0
    assert r["reference"]["D_source"] == "geometry_semantics"
    assert r["reference"]["D_confidence"] == "high"
    assert r["reference"]["D_usable_for_scaling"] is True
    assert r["reference"]["D_auto_geometry_m"] == 2.0
    assert r["reference"]["D_out_of_range"] is False
    assert "Q_D_CONFLICT" not in _code_set(r["questions"])
    assert _role_map(r)["nose"][0]["target_cell_size"]["h_m"] == 2.0 / 30.0

    # Explicit d_ref_m (user class) wins and rescales every auto box.
    r = _check_advice(build(geo, d_ref_m=2.2, flow="x"))
    assert r["reference"]["D_m"] == 2.2 and r["reference"]["D_source"] == "user_declared"
    assert r["reference"]["D_confidence"] == "high"
    ev = r["reference"]["D_evidence"]
    assert ev["declared"] is True and ev["source_field"] == "d_ref_m"
    assert ev["auto_geometry_D_m"] == 2.0
    assert "Q_D_CONFLICT" not in _code_set(r["questions"])
    assert r["conflicts"] == []
    nose = _role_map(r)["nose"][0]
    _assert_close(nose["geometry_box"]["axial_range_m"][1], 3.0 * 2.2)
    _assert_close(nose["target_cell_size"]["h_m"], 2.2 / 30.0)
    _assert_close(nose["target_cell_size"]["D_over_n"], 30.0)

    # user_declared.D_m and its alias take priority as user declarations.
    r = _check_advice(build(geo, user_declared={"D_m": 2.3}, flow="x"))
    assert r["reference"]["D_m"] == 2.3 and r["reference"]["D_source"] == "user_declared"
    assert r["reference"]["D_evidence"]["source_field"] == "user_declared.D_m"
    assert _role_map(r)["nose"][0]["geometry_box"]["axial_range_m"][1] == 3.0 * 2.3
    r = _check_advice(build(geo, user_declared={"d_ref_m": 1.9}, flow="x"))
    assert r["reference"]["D_m"] == 1.9
    assert r["reference"]["D_evidence"]["source_field"] == "user_declared.d_ref_m"

    # Conflicting user D declarations -> withheld, no auto fallback.
    r = _check_advice(build(geo, d_ref_m=2.2, user_declared={"D_m": 2.3}, flow="x"))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert r["reference"]["D_m"] is None and r["reference"]["D_usable_for_scaling"] is False
    assert r["reference"]["D_source"] is None
    assert "Q_D_CONFLICT" in _code_set(r["questions"])
    assert r["conflicts"] and r["conflicts"][0]["kind"] == "user_D_conflict"
    # Equal duplicate declarations are not a conflict.
    r = _check_advice(build(geo, d_ref_m=2.2, user_declared={"D_m": 2.2}, flow="x"))
    assert r["reference"]["D_m"] == 2.2 and "Q_D_CONFLICT" not in _code_set(r["questions"])

    # D vs geometry mismatch beyond tolerance: warning + conflict, user D kept,
    # boxes rescale, never confirmed.
    r = _check_advice(build(geo, d_ref_m=3.0, flow="x"))
    assert r["reference"]["D_m"] == 3.0 and r["reference"]["D_usable_for_scaling"] is True
    assert r["confirmed"] is False and all(b["confirmed"] is False for b in r["boxes"])
    c = [x for x in r["conflicts"] if x.get("kind") == "user_D_vs_geometry_D"]
    assert len(c) == 1
    _assert_close(c[0]["relative_difference"], 0.5, rel=1e-12)
    assert c[0]["tolerance_rel"] == 0.25
    assert "not confirmed" in c[0]["resolution"]
    q = [x for x in r["questions"] if x["code"] == "Q_D_CONFLICT"]
    assert q and q[0]["severity"] == "warning"
    assert any("differs from geometry_semantics D" in w for w in r["warnings"])
    _assert_close(_role_map(r)["nose"][0]["geometry_box"]["axial_range_m"][1], 9.0)
    # Exact tolerance boundary uses strict greater-than; budget override changes it.
    r = _check_advice(build(geo, d_ref_m=2.5, flow="x"))
    assert "Q_D_CONFLICT" not in _code_set(r["questions"]) and r["conflicts"] == []
    r = _check_advice(build(geo, d_ref_m=2.5, flow="x", budget={"d_tolerance_rel": 0.2499}))
    assert "Q_D_CONFLICT" in _code_set(r["questions"]) and r["conflicts"]
    r = _check_advice(build(geo, d_ref_m=3.0, flow="x", budget={"d_tolerance_rel": 0.5}))
    assert "Q_D_CONFLICT" not in _code_set(r["questions"]) and r["conflicts"] == []

    # Low-confidence automatic D: withheld unless user supplies D, then advisory
    # override with warning (no geometry-D conflict because auto D is low).
    low = _boattail(d_conf="low")
    r = _check_advice(build(low, flow="x"))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert "Q_D_LOW_CONFIDENCE" in _code_set(r["questions"])
    assert r["reference"]["D_m"] is None and r["reference"]["D_usable_for_scaling"] is False
    assert r["reference"]["D_auto_geometry_m"] == 2.0
    assert r["reference"]["D_auto_confidence"] == "low"
    r = _check_advice(build(low, d_ref_m=2.0, flow="x"))
    assert r["status"] == ADVISORY and r["reference"]["D_source"] == "user_declared"
    assert len(r["boxes"]) == 5 and "Q_D_LOW_CONFIDENCE" not in _code_set(r["questions"])
    assert "Q_D_CONFLICT" not in _code_set(r["questions"])
    assert any("overrides low-confidence" in w for w in r["warnings"])
    assert r["reference"]["D_evidence"]["auto_D_confidence"] == "low"

    # Missing/invalid geometry D: no auto boxes; a valid user D rescues auto boxes.
    for bad_d in (None, 0, -2.0, "2", True, float("nan"), float("inf"), float("-inf")):
        g = _boattail()
        if bad_d is None:
            g.pop("D_m")
        else:
            g["D_m"] = bad_d
        r = _check_advice(build(g, flow="x"))
        assert r["status"] == WITHHELD and r["boxes"] == [], repr(bad_d)
        assert "Q_D_MISSING" in _code_set(r["questions"]), repr(bad_d)
        assert r["reference"]["D_m"] is None and r["reference"]["D_usable_for_scaling"] is False
    g = _boattail()
    g.pop("D_m")
    r = _check_advice(build(g, d_ref_m=2.0, flow="x"))
    assert r["status"] == ADVISORY and r["reference"]["D_m"] == 2.0
    assert r["reference"]["D_source"] == "user_declared"
    assert any("D is missing/invalid" in w for w in r["warnings"])

    # Invalid explicit user D never silently falls back to geometry D.
    for bad in (0, -1.0, "2", True, False, float("nan"), float("inf")):
        r = _check_advice(build(geo, d_ref_m=bad, flow="x"))
        assert r["status"] == WITHHELD and r["boxes"] == [], repr(bad)
        assert "Q_D_INVALID" in _code_set(r["questions"]), repr(bad)
        assert r["reference"]["D_m"] is None
        assert r["reference"]["D_usable_for_scaling"] is False
    for bad in (0, -1.0, "2", True, float("nan"), float("inf")):
        r = _check_advice(build(geo, user_declared={"D_m": bad}, flow="x"))
        assert r["status"] == WITHHELD and r["boxes"] == [], repr(bad)
        assert "Q_D_INVALID" in _code_set(r["questions"]), repr(bad)

    # Budget D range: in-range works, out-of-range withholds and records why.
    r = _check_advice(build(geo, flow="x", budget={"d_range_m": [2.0, 2.0]}))
    assert r["status"] == ADVISORY and r["reference"]["D_out_of_range"] is False
    r = _check_advice(build(geo, flow="x", budget={"d_range_m": [1.0, 2.5]}))
    assert r["status"] == ADVISORY and len(r["boxes"]) == 5
    for Dval in (2.6, 0.5):
        g = _boattail()
        g["D_m"] = Dval
        r = _check_advice(build(g, flow="x", budget={"d_range_m": [1.0, 2.5]}))
        assert r["status"] == WITHHELD and r["boxes"] == []
        assert r["reference"]["D_out_of_range"] is True
        assert r["reference"]["D_usable_for_scaling"] is False
        assert r["reference"]["D_m"] == Dval
        assert "Q_D_OUT_OF_RANGE" in _code_set(r["questions"])
    r = _check_advice(build(geo, d_ref_m=2.6, flow="x", budget={"d_range_m": [1.0, 2.5]}))
    assert r["status"] == WITHHELD and r["reference"]["D_out_of_range"] is True
    assert "Q_D_OUT_OF_RANGE" in _code_set(r["questions"])
    # A user box in absolute metres does not depend on D scaling: it remains an
    # explicitly unconfirmed advisory while D-derived multiples are withheld.
    r = _check_advice(build(
        geo, flow="x", budget={"d_range_m": [2.5, 3.0]},
        user_declared={"boxes": [{
            "role": "absolute_user_roi", "axial_range_m": [1.0, 2.0],
            "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05,
        }]}))
    assert [b["role"] for b in r["boxes"]] == ["absolute_user_roi"]
    assert r["reference"]["D_usable_for_scaling"] is False
    assert r["boxes"][0]["geometry_box"]["length_D"] is None
    assert "Q_D_OUT_OF_RANGE" in _code_set(r["questions"])


def test_axis_sources_overrides_conflicts_and_missing():
    geo = _boattail()
    # No axis anywhere -> withheld.
    g = _boattail()
    g.pop("axis")
    r = _check_advice(build(g, flow="x"))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert "Q_AXIS_MISSING" in _code_set(r["questions"])
    assert r["reference"]["axis"] is None
    # Invalid geometry axis variants.
    for bad_axis in (
        {"origin_m": [0, 0, 0], "direction": [0, 0, 0], "confidence": "high"},
        {"origin_m": [0, 0, 0], "direction": [1, 2], "confidence": "high"},
        {"origin_m": [0, 0, float("nan")], "direction": [1, 0, 0], "confidence": "high"},
        {"origin_m": [0, 0, 0], "confidence": "high"},
        {"direction": [1, 0, 0], "confidence": "high"},
        {"origin_m": [0, 0, 0], "direction": [0, 0, 0], "confidence": "high"},
    ):
        gg = _boattail()
        gg["axis"] = bad_axis
        r = _check_advice(build(gg, flow="x"))
        assert r["status"] == WITHHELD and r["boxes"] == [], bad_axis
        assert "Q_AXIS_INVALID" in _code_set(r["questions"]), bad_axis
        assert r["reference"]["axis"] is None

    # Low-confidence geometry axis needs a user override.
    low_axis = _boattail(axis_conf="low")
    r = _check_advice(build(low_axis, flow="x"))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert "Q_AXIS_LOW_CONFIDENCE" in _code_set(r["questions"])
    override = {"axis": {"direction": "x", "origin_m": [0, 0, 0]}}
    r = _check_advice(build(low_axis, flow="x", user_declared=override))
    assert r["status"] == ADVISORY and len(r["boxes"]) == 5
    assert "Q_AXIS_LOW_CONFIDENCE" not in _code_set(r["questions"])
    assert r["reference"]["axis"]["source"] == "user_declared"
    assert any("overrides low-confidence geometry_semantics axis" in w for w in r["warnings"])
    assert "Q_AXIS_CONFLICT" not in _code_set(r["questions"])

    # Large user-axis override: warning + conflict record, user frame kept.
    ua = {"axis": {"direction": [0.0, 1.0, 0.0], "origin_m": [1.5, -2.0, 0.5]}}
    r = _check_advice(build(geo, flow=[0, 1, 0], user_declared=ua))
    assert r["status"] == ADVISORY
    ax = r["reference"]["axis"]
    assert ax["source"] == "user_declared" and ax["confidence"] == "high"
    _assert_vec_close(ax["origin_m"], [1.5, -2.0, 0.5])
    _assert_vec_close(ax["direction"], [0.0, 1.0, 0.0])
    q = [x for x in r["questions"] if x["code"] == "Q_AXIS_CONFLICT"]
    assert q and q[0]["severity"] == "warning"
    c = [x for x in r["conflicts"] if x.get("kind") == "user_axis_vs_geometry_axis"]
    assert len(c) == 1
    _assert_close(c[0]["angle_deg"], 90.0, abs_tol=1e-6)
    assert c[0]["threshold_deg"] == 10.0
    assert c[0]["resolution"].endswith("not confirmed")
    assert any("differs from geometry_semantics axis" in w for w in r["warnings"])
    roles = _role_map(r)
    _assert_vec_close(roles["nose"][0]["geometry_box"]["center_m"], [1.5, 1.0, 0.5])
    _assert_vec_close(roles["main_wing"][0]["geometry_box"]["center_m"], [1.5, 3.05, 0.5])
    _assert_vec_close(roles["tail_base"][0]["geometry_box"]["center_m"], [1.5, 5.7, 0.5])
    wake = roles["wake"][0]
    _assert_vec_close(wake["geometry_box"]["center_m"], [1.5, 9.82, 0.5])
    assert wake["geometry_box"]["axial_range_m"] == [0.0, 8.0]
    assert wake["frame"] == "flow_axis"
    for b in r["boxes"]:
        _assert_vec_close(b["geometry_box"]["axes"]["x"], [0.0, 1.0, 0.0])

    # Angle threshold option: 12 deg conflicts by default, not with option 15.
    a12 = math.radians(12.0)
    direction12 = [math.cos(a12), math.sin(a12), 0.0]
    u12 = {"axis": {"direction": direction12, "origin_m": [0, 0, 0]}}
    r = _check_advice(build(geo, flow="x", user_declared=u12))
    assert "Q_AXIS_CONFLICT" in _code_set(r["questions"])
    assert len(r["conflicts"]) == 1
    _assert_close(r["conflicts"][0]["angle_deg"], 12.0, abs_tol=1e-6)
    r = _check_advice(build(geo, flow="x", user_declared=u12,
                            options={"axis_conflict_angle_deg": 15.0}))
    assert "Q_AXIS_CONFLICT" not in _code_set(r["questions"])
    assert r["conflicts"] == []
    assert r["reference"]["axis"]["source"] == "user_declared"
    _assert_vec_close(r["reference"]["axis"]["direction"], direction12)
    # 8 deg is inside default threshold -> no conflict.
    a8 = math.radians(8.0)
    r = _check_advice(build(geo, flow="x", user_declared={
        "axis": {"direction": [math.cos(a8), math.sin(a8), 0.0], "origin_m": [0, 0, 0]}}))
    assert "Q_AXIS_CONFLICT" not in _code_set(r["questions"]) and r["conflicts"] == []

    # Direction-only user override reuses geometry origin and warns.
    r = _check_advice(build(_geo(origin=(1.0, 2.0, 3.0)), flow="x",
                            user_declared={"axis": {"direction": "x"}}))
    assert r["status"] == ADVISORY
    ax = r["reference"]["axis"]
    _assert_vec_close(ax["origin_m"], [1.0, 2.0, 3.0])
    assert ax["evidence"]["origin_from_geometry"] is True
    assert any("without origin_m" in w for w in r["warnings"])
    assert "Q_AXIS_CONFLICT" not in _code_set(r["questions"])

    # Alias keys vector/origin and comma/token strings are accepted.
    r = _check_advice(build(geo, flow="x", user_declared={
        "axis": {"vector": "0,1,0", "origin": [2.0, 0.0, 0.0]}}))
    _assert_vec_close(r["reference"]["axis"]["direction"], [0.0, 1.0, 0.0])
    _assert_vec_close(r["reference"]["axis"]["origin_m"], [2.0, 0.0, 0.0])

    # Invalid user axis is not silently ignored: blocks automatic boxes.
    for bad_ua in (
        "x",
        [],
        {"origin_m": [0, 0, 0]},
        {"direction": "diagonal", "origin_m": [0, 0, 0]},
        {"direction": [0, 0, 0], "origin_m": [0, 0, 0]},
        {"direction": [1, 2], "origin_m": [0, 0, 0]},
        {"direction": "x", "origin_m": [0, 0, float("nan")]},
    ):
        r = _check_advice(build(geo, flow="x", user_declared={"axis": bad_ua}))
        assert r["status"] == WITHHELD and r["boxes"] == [], bad_ua
        assert "Q_AXIS_INVALID" in _code_set(r["questions"]), bad_ua
        assert r["reference"]["axis"] is None
    # Direction-only override without any geometry origin cannot be placed.
    g_noaxis = _boattail()
    g_noaxis["axis"] = None
    r = _check_advice(build(g_noaxis, flow="x", user_declared={"axis": {"direction": "x"}}))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert "Q_AXIS_INVALID" in _code_set(r["questions"])


def test_rotated_translated_frames_center_placement_and_user_box_frame():
    u = _normalize([1.0, 2.0, 2.0])
    origin = [10.0, -4.0, 2.5]
    geo = _boattail(origin=origin, axis_dir=[1.0, 2.0, 2.0], D=2.0)
    r = _check_advice(build(geo, flow=u))
    assert r["status"] == ADVISORY
    e1, e2 = _expected_basis(u)
    tb = r["reference"]["transverse_basis"]
    _assert_vec_close(tb["e1"], e1)
    _assert_vec_close(tb["e2"], e2)
    roles = _role_map(r)
    # Nose axial [0, 3D] -> centre 3.0 m; wing ac=5.05; cone ac=6.55; base 7.7.
    for role, ac in (("nose", 3.0), ("main_wing", 5.05), ("tail_cone", 6.55),
                     ("tail_base", 7.7)):
        b = roles[role][0]
        expected = [origin[i] + ac * u[i] for i in range(3)]
        _assert_vec_close(b["geometry_box"]["center_m"], expected, rel=1e-9, abs_tol=1e-9,
                          msg=role)
        _assert_vec_close(b["geometry_box"]["axes"]["x"], u)
        _assert_vec_close(b["geometry_box"]["axes"]["e1"], e1)
        _assert_vec_close(b["geometry_box"]["axes"]["e2"], e2)
    wake = roles["wake"][0]
    assert wake["frame"] == "flow_axis"
    # Tail at origin + 7.7u; start gap 0.06D=0.12; centre at start + 2D=4.0 along flow.
    start = [origin[i] + (7.7 + 0.06 * 2.0) * u[i] for i in range(3)]
    _assert_vec_close(wake["evidence"]["anchor"]["start_point_m"], start)
    center = [origin[i] + (7.7 + 0.12 + 4.0) * u[i] for i in range(3)]
    _assert_vec_close(wake["geometry_box"]["center_m"], center)
    for b in r["boxes"]:
        _assert_vec_close(b["geometry_box"]["center_m"][:], b["geometry_box"]["center_m"])
        if b["frame"] == "body_axis":
            assert b["geometry_box"]["transverse_center_m"] == [0.0, 0.0]

    # User axis + user box with transverse offset: origin/rotation/offset must all apply.
    angle = math.radians(30.0)
    udir = [math.cos(angle), math.sin(angle), 0.0]
    uorigin = [5.0, -2.0, 1.0]
    ue1, ue2 = _expected_basis(udir)
    box = {
        "role": "offset_user_roi", "axial_range_m": [1.0, 3.0],
        "transverse_half_extent_m": {"e1": 0.4, "e2": 0.2},
        "transverse_center_m": [0.1, -0.3], "target_cell_size_m": 0.05,
    }
    r = _check_advice(build(_boattail(), flow=udir, user_declared={
        "axis": {"direction": udir, "origin_m": uorigin}, "boxes": [box]}))
    b = _role_map(r)["offset_user_roi"][0]
    expected_center = [uorigin[i] + 2.0 * udir[i] + 0.1 * ue1[i] - 0.3 * ue2[i]
                       for i in range(3)]
    _assert_vec_close(b["geometry_box"]["center_m"], expected_center)
    _assert_vec_close(b["geometry_box"]["axes"]["x"], udir)
    _assert_vec_close(b["geometry_box"]["axes"]["e1"], ue1)
    _assert_vec_close(b["geometry_box"]["axes"]["e2"], ue2)
    assert b["geometry_box"]["transverse_center_m"] == [0.1, -0.3]
    # Auto nose follows the same user origin/direction, not the old geometry values.
    nose = _role_map(r)["nose"][0]
    _assert_vec_close(nose["geometry_box"]["center_m"],
                      [uorigin[i] + 3.0 * udir[i] for i in range(3)])


# ---------------------------------------------------------------------------
# 3. Geometry features / roles / slender partition / wings
# ---------------------------------------------------------------------------
def test_geometry_feature_roles_source_and_malformed_features():
    D = 2.0
    r = _check_advice(build(_boattail(), flow="x"))
    roles = _role_map(r)
    assert [b["role"] for b in r["boxes"]] == [
        "nose", "main_wing", "tail_cone", "tail_base", "wake"]
    nose = roles["nose"][0]
    assert nose["geometry_box"]["axial_range_m"] == [0.0, 6.0]
    assert nose["geometry_box"]["transverse_half_extent_m"] == {"e1": 2.0, "e2": 2.0}
    _assert_close(nose["target_cell_size"]["h_m"], D / 30.0)
    _assert_close(nose["target_cell_size"]["h_over_D"], 1.0 / 30.0)
    _assert_close(nose["target_cell_size"]["D_over_n"], 30.0)
    assert nose["target_cell_size"]["source"] == "auto_inference"
    assert nose["source"] == "geometry_semantics" and nose["confidence"] == "high"
    assert nose["status"] == "advisory_not_executable"
    assert nose["evidence"]["covers_full_detected_nose_segment"] is True
    _assert_vec_close(roles["tail_cone"][0]["geometry_box"]["axial_range_m"], [5.4, 7.7], rel=1e-12)
    _assert_vec_close([roles["tail_cone"][0]["geometry_box"]["transverse_half_extent_m"]["e1"],
                       roles["tail_cone"][0]["geometry_box"]["transverse_half_extent_m"]["e2"]],
                      [1.5, 1.5], rel=1e-12)
    _assert_close(roles["tail_cone"][0]["target_cell_size"]["h_m"], D / 30.0)
    _assert_vec_close(roles["tail_base"][0]["geometry_box"]["axial_range_m"], [7.2, 8.2], rel=1e-12)
    _assert_vec_close([roles["tail_base"][0]["geometry_box"]["transverse_half_extent_m"]["e1"],
                       roles["tail_base"][0]["geometry_box"]["transverse_half_extent_m"]["e2"]],
                      [1.3, 1.3], rel=1e-12)
    _assert_close(roles["tail_base"][0]["target_cell_size"]["h_m"], D / 24.0)
    assert "tail_cone" not in _role_map(_check_advice(build(_plain_body(), flow="x")))
    assert "main_wing" not in _role_map(_check_advice(build(_plain_body(), flow="x")))

    # A nose segment longer than the 3D window is honestly flagged, not silently covered.
    long_nose = _geo(segments=[_seg("nose", 0.0, 8.0), _seg("mid_body", 8.0, 12.0),
                               _seg("tail_base", 12.0, 12.0)], L=12.0, wings=[])
    r = _check_advice(build(long_nose))
    b = _role_map(r)["nose"][0]
    assert b["geometry_box"]["axial_range_m"] == [0.0, 6.0]
    assert b["evidence"]["covers_full_detected_nose_segment"] is False
    assert any("extends past the 3D window" in str(b["reason"]) for _ in [0])
    assert any("beyond the advisory 3D nose box" in w for w in r["warnings"])
    # No nose feature means no synthesized nose box.
    no_nose = _geo(segments=[_seg("mid_body", 0.0, 7.7), _seg("tail_base", 7.7, 7.7)], wings=[])
    r = _check_advice(build(no_nose, options={"allow_wake": False}))
    assert [b["role"] for b in r["boxes"]] == ["tail_base"]

    # Source provenance propagation and priority vocabulary.
    prov = _geo(wings=[_wing("main_wing", 4.0, 5.6, 4.2, wid="wg_main", x_rel=0.62,
                             source="template", confidence="medium")])
    prov["segments"] = [
        _seg("nose", 0.0, 1.2, source="template", confidence="high"),
        _seg("tail_base", 7.7, 7.7, source="user_declared", confidence="high"),
    ]
    r = _check_advice(build(prov))
    roles = _role_map(r)
    assert roles["nose"][0]["source"] == "template"
    assert roles["main_wing"][0]["source"] == "template"
    assert roles["main_wing"][0]["confidence"] == "medium"
    assert roles["tail_base"][0]["source"] == "user_declared"
    # auto_inferred maps to geometry_semantics in the vocabulary.
    g_auto = _geo(wings=[_wing("main_wing", 4.0, 5.6, 4.2, wid="wg_main", x_rel=0.62,
                               source="auto_inferred")])
    g_auto["segments"] = [_seg("nose", 0.0, 1.2, source="geometry_semantics")]
    r = _check_advice(build(g_auto, options={"allow_wake": False}))
    assert _role_map(r)["main_wing"][0]["source"] == "geometry_semantics"
    assert _role_map(r)["nose"][0]["source"] == "geometry_semantics"

    # Low-confidence feature is withheld individually; valid features survive.
    g = _geo(wings=[
        _wing("main_wing", 4.0, 5.6, 4.2, wid="wg_ok", x_rel=0.62, source="auto"),
        _wing("canard", 0.8, 1.4, 1.8, wid="wg_low", x_rel=0.2, confidence="low", source="auto"),
    ])
    g["segments"] = [
        _seg("nose", 0.0, 1.2, confidence="low"),
        _seg("tail_cone", 5.6, 7.7, confidence="low"),
        _seg("tail_base", 7.7, 7.7, confidence="high", name="base_ok"),
    ]
    r = _check_advice(build(g))
    assert r["status"] == ADVISORY and r["partial"] is True
    assert [b["role"] for b in r["boxes"]] == ["main_wing", "tail_base"]
    wl = [w for w in r["withheld"] if w["code"] == "Q_FEATURE_LOW_CONFIDENCE"]
    assert {w["role"] for w in wl} == {"nose", "tail_cone", "canard"}
    qs = [q for q in r["questions"] if q["code"] == "Q_FEATURE_LOW_CONFIDENCE"]
    assert qs and all(q["severity"] == "warning" for q in qs)
    assert any("Q_WAKE_FLOW_REQUIRED" == w["code"] for w in r["withheld"])

    # Malformed / unsupported features are rejected item-wise, valid ones survive.
    bad = _geo(wings=[
        _wing("propeller", 1.0, 2.0, 2.0, wid="wg_bad_kind", x_rel=0.2),
        _wing("main_wing", 3.0, 3.5, 2.0, wid="wg_no_x", x_rel=0.4),
        _wing("main_wing", 4.0, 5.0, 2.0, wid="wg_no_tip", x_rel=0.6,
              angle_or_span={"lobe_angles_deg": [0.0, 90.0]}),
    ])
    bad["wing_groups"][1].pop("x_range")
    bad["wing_groups"][2]["kind"] = "main_wing"
    bad["segments"] = [
        _seg("nose", 0.0, 1.2, source="auto", confidence="high"),
        _seg("propeller", 1.2, 2.0),
        _seg("mid_body", 5.0, 4.0),
        _seg("nose", 2.0, 2.0),
        _seg("mid_body", float("nan"), 4.0),
        _seg("tail_base", 7.7, 7.7, name="base_ok"),
    ]
    bad["body_span_m"] = [0.0, 7.7]
    # Make sure the first nose is still valid and visible; the duplicate zero-length
    # nose is rejected.
    r = _check_advice(build(bad))
    codes = _code_set(r["withheld"])
    assert {"Q_WING_KIND_UNSUPPORTED", "Q_WING_RANGE_INVALID",
            "Q_WING_TIP_RADIUS_INVALID", "Q_SEGMENT_KIND_UNSUPPORTED",
            "Q_SEGMENT_INVALID", "Q_SEGMENT_ZERO_LENGTH"} <= codes, codes
    assert any(b["role"] == "nose" for b in r["boxes"])
    assert any(b["role"] == "tail_base" for b in r["boxes"])
    assert "main_wing" not in _role_map(r)
    assert r["status"] == ADVISORY and r["partial"] is True
    for q in r["questions"]:
        assert q["severity"] in ("warning", "block")

    # Wing axial range can be derived from bbox_m when x_range is absent.
    wb = _wing("main_wing", 4.0, 5.6, 4.2, wid="wg_bbox", x_rel=0.62)
    wb.pop("x_range")
    wb["bbox_m"] = {"x": [4.0, 5.6], "y": [-4.2, 4.2], "z": [-4.2, 4.2]}
    r = _check_advice(build(_geo(wings=[wb]), options={"allow_wake": False}))
    assert _role_map(r)["main_wing"][0]["geometry_box"]["axial_range_m"] == [3.5, 6.6]


def test_all_wing_roles_and_multiple_groups():
    wings = [
        _wing("canard", 1.0, 1.6, 2.2, wid="wg_canard", x_rel=0.17, source="user_declared", confidence="high"),
        _wing("wing_group", 2.2, 2.8, 2.4, wid="wg_unknown", x_rel=0.32, source="auto", confidence="medium"),
        _wing("main_wing", 4.0, 5.0, 4.2, wid="wg_main1", x_rel=0.58, count=4, source="template", confidence="high"),
        _wing("tandem_wing", 5.3, 5.8, 2.8, wid="wg_tandem", x_rel=0.72, count=2, source="auto", confidence="medium"),
        _wing("tail_wing", 6.2, 6.6, 2.1, wid="wg_tail", x_rel=0.83, count=2, source="auto", confidence="high"),
    ]
    g = _geo(wings=wings)
    r = _check_advice(build(g, options={"allow_wake": False}, budget={"max_boxes": 12}))
    roles = _role_map(r)
    assert [b["role"] for b in r["boxes"]] == [
        "nose", "canard", "wing_group", "main_wing", "tandem_wing", "tail_wing",
        "tail_cone", "tail_base"]
    assert len(roles["main_wing"]) == 1  # group mode: one box per group, not per lobe
    assert roles["canard"][0]["source"] == "user_declared"
    assert roles["main_wing"][0]["source"] == "template"
    assert roles["wing_group"][0]["confidence"] == "medium"
    assert roles["tandem_wing"][0]["confidence"] == "medium"
    assert roles["main_wing"][0]["evidence"]["count"] == 4
    assert roles["tandem_wing"][0]["evidence"]["count"] == 2
    for wg, role in zip(wings, ["canard", "wing_group", "main_wing", "tandem_wing", "tail_wing"]):
        b = roles[role][0]
        D = g["D_m"]
        _assert_close(b["geometry_box"]["axial_range_m"][0], wg["x_range"][0] - 0.25 * D)
        _assert_close(b["geometry_box"]["axial_range_m"][1], wg["x_range"][1] + 0.50 * D)
        half = wg["angle_or_span"]["tip_radius_m"] + 0.25 * D
        _assert_close(b["geometry_box"]["transverse_half_extent_m"]["e1"], half)
        _assert_close(b["geometry_box"]["transverse_half_extent_m"]["e2"], half)
        _assert_close(b["target_cell_size"]["h_m"], D / 30.0)
        # every group box is local, never the whole body span
        assert b["geometry_box"]["axial_range_m"][0] > 0.0
        assert b["geometry_box"]["axial_range_m"][1] < r["reference"]["L_m"]

    # Two groups of the same kind stay two distinct boxes with unique ids.
    two_main = _geo(wings=[
        _wing("main_wing", 3.0, 3.5, 3.0, wid="wg_a", x_rel=0.3),
        _wing("main_wing", 5.5, 6.0, 2.5, wid="wg_b", x_rel=0.7),
    ])
    r = _check_advice(build(two_main, options={"allow_wake": False}, budget={"max_boxes": 12}))
    ms = _role_map(r)["main_wing"]
    assert len(ms) == 2 and len({b["id"] for b in ms}) == 2
    assert [b["name"] for b in ms] == ["adv_boi_main_wing", "adv_boi_main_wing_2"]
    _assert_close(ms[0]["geometry_box"]["transverse_half_extent_m"]["e1"], 3.0 + 0.5)
    _assert_close(ms[1]["geometry_box"]["transverse_half_extent_m"]["e1"], 2.5 + 0.5)

    # Lobes mode across two groups creates per-lobe boxes with the right counts.
    g2 = _geo(wings=[
        _wing("canard", 1.0, 1.6, 2.2, (90.0, 270.0), wid="wg_canard", x_rel=0.17, count=2),
        _wing("main_wing", 4.0, 5.0, 4.2, (0.0, 90.0, 180.0, 270.0), wid="wg_main", x_rel=0.58),
    ])
    r = _check_advice(build(g2, options={"wing_box_mode": "lobes", "allow_wake": False},
                            budget={"max_boxes": 12}))
    roles = _role_map(r)
    assert len(roles["canard"]) == 2 and len(roles["main_wing"]) == 4
    assert {b["evidence"]["lobe_angle_deg"] for b in roles["canard"]} == {90.0, 270.0}
    assert {b["evidence"]["lobe_angle_deg"] for b in roles["main_wing"]} == {0.0, 90.0, 180.0, 270.0}
    for b in roles["canard"] + roles["main_wing"]:
        _assert_close(b["target_cell_size"]["h_m"], 2.0 / 27.0)
        assert b["subrole"] == "outer_wing_lobe"
        assert "Q_WING_LOBES_MISSING" not in _code_set(r["withheld"])


def test_slender_axial_partition_midbody_and_threshold():
    D = 2.0
    L = 19.5
    segs = [_seg("nose", 0.0, 1.0), _seg("mid_body", 1.0, 17.5),
            _seg("tail_cone", 17.5, 19.5), _seg("tail_base", 19.5, 19.5)]
    g = _geo(D=D, L=L, segments=segs, wings=[])
    r = _check_advice(build(g))
    ref = r["reference"]
    _assert_close(ref["L_over_D"], L / D)
    _assert_close(ref["D_over_L"], D / L)
    assert ref["L_m"] == L and ref["D_over_L"] > 0.0
    assert ref["slenderness"]["is_slender"] is True
    assert ref["slenderness"]["segmentation_recommended"] is True
    assert r["axial_partition"]["is_slender"] is True
    chunks = r["axial_partition"]["chunks"]
    assert [c["kind"] for c in chunks] == [
        "nose", "mid_body", "mid_body", "mid_body", "tail_cone", "tail_base"]
    mids = [c for c in chunks if c["kind"] == "mid_body"]
    assert len(mids) == 3 and all(c["n_chunks"] == 3 for c in mids)
    assert all(0.0 < c["length_D"] <= 4.0 + 1e-12 for c in mids)
    _assert_close(mids[0]["axial_range_m"][0], 1.0)
    _assert_close(mids[-1]["axial_range_m"][1], 17.5)
    for a, b in zip(mids, mids[1:]):
        _assert_close(a["axial_range_m"][1], b["axial_range_m"][0])
    for c in mids:
        assert c["covered_by_advisory_box"] is False and c["covered_by_box_ids"] == []
    for c in chunks:
        if c["kind"] != "mid_body":
            assert c["covered_by_advisory_box"] is True and c["covered_by_box_ids"]
    # Default: no mid-body boxes, no single box encloses the full body, wake withheld.
    assert [b["role"] for b in r["boxes"]] == ["nose", "tail_cone", "tail_base"]
    body_start, body_end = ref["body_span_m"]
    for b in r["boxes"]:
        a0, a1 = b["geometry_box"]["axial_range_m"]
        assert not (a0 <= body_start + 1e-12 and a1 >= body_end - 1e-12), b["id"]
        assert a1 - a0 < L
    assert any(w["role"] == "wake" and w["code"] == "Q_WAKE_FLOW_REQUIRED"
               for w in r["withheld"])

    # include_midbody_boxes adds one box per <=4D chunk; full flow fit needs max_boxes.
    r = _check_advice(build(g, flow="x", options={"include_midbody_boxes": True},
                            budget={"max_boxes": 10}))
    roles = _role_map(r)
    assert [b["role"] for b in r["boxes"]] == [
        "nose", "tail_cone", "tail_base", "mid_body", "mid_body", "mid_body", "wake"]
    assert len(roles["mid_body"]) == 3
    for mb in roles["mid_body"]:
        a0, a1 = mb["geometry_box"]["axial_range_m"]
        assert a1 - a0 <= 4.0 * D + 1e-9
        _assert_close(mb["geometry_box"]["transverse_half_extent_m"]["e1"], 1.0 * D)
        _assert_close(mb["geometry_box"]["transverse_half_extent_m"]["e2"], 1.0 * D)
        _assert_close(mb["target_cell_size"]["h_m"], D / 20.0)
        assert mb["source"] == "auto_inference" and mb["confidence"] == "high"
        assert mb["evidence"]["n_chunks"] == 3
        assert mb["subrole"] == "optional_midbody_band"
    _assert_close(roles["mid_body"][0]["geometry_box"]["axial_range_m"][0], 1.0)
    _assert_close(roles["mid_body"][-1]["geometry_box"]["axial_range_m"][1], 17.5)
    part_mids = [c for c in r["axial_partition"]["chunks"] if c["kind"] == "mid_body"]
    for c, mb in zip(part_mids, roles["mid_body"]):
        assert c["covered_by_advisory_box"] is True
        assert mb["id"] in c["covered_by_box_ids"]
        _assert_close(c["axial_range_m"][0], mb["geometry_box"]["axial_range_m"][0])
        _assert_close(c["axial_range_m"][1], mb["geometry_box"]["axial_range_m"][1])

    # Option override: 2D max chunk -> 5 mid-body chunks/boxes.
    r = _check_advice(build(g, flow="x", options={
        "include_midbody_boxes": True, "midbody_chunk_max_D": 2.0},
        budget={"max_boxes": 12}))
    mids = _role_map(r)["mid_body"]
    assert len(mids) == 5
    assert all(b["geometry_box"]["axial_range_m"][1] - b["geometry_box"]["axial_range_m"][0]
               <= 2.0 * D + 1e-9 for b in mids)
    _assert_close(mids[0]["geometry_box"]["axial_range_m"][0], 1.0)
    _assert_close(mids[-1]["geometry_box"]["axial_range_m"][1], 17.5)
    part_mids = [c for c in r["axial_partition"]["chunks"] if c["kind"] == "mid_body"]
    assert len(part_mids) == 5 and all(c["n_chunks"] == 5 for c in part_mids)

    # Slenderness threshold boundary: L/D >= threshold.
    def _simple(Lv, **opts):
        gs = _geo(D=2.0, L=Lv, segments=[
            _seg("nose", 0.0, 1.0), _seg("mid_body", 1.0, Lv),
            _seg("tail_base", Lv, Lv)], wings=[])
        return _check_advice(build(gs, options={"allow_wake": False, **opts}))

    r = _simple(16.0)  # L/D = 8.0 exactly
    assert r["reference"]["slenderness"]["is_slender"] is True
    assert r["axial_partition"]["is_slender"] is True
    r = _simple(15.98)  # L/D = 7.99
    assert r["reference"]["slenderness"]["is_slender"] is False
    assert r["axial_partition"]["is_slender"] is False
    r = _simple(19.5, slenderness_threshold=9.75)
    assert r["reference"]["slenderness"]["is_slender"] is True
    r = _simple(19.5, slenderness_threshold=9.7501)
    assert r["reference"]["slenderness"]["is_slender"] is False
    assert r["reference"]["slenderness"]["threshold"] == 9.7501


def _expected_lobe_bounds(theta_deg, R, frac, half_deg, margin):
    """Closed-form AABB of an outer radial band sector plus margin.

    Extrema of cos/sin over an angular interval occur at its endpoints or at
    contained cardinal directions; the outermost radius gives maxima and the
    innermost radius gives minima.
    """
    lo, hi = theta_deg - half_deg, theta_deg + half_deg
    angles = [lo, hi]
    k = math.ceil(lo / 90.0)
    while k * 90.0 <= hi + 1e-12:
        angles.append(k * 90.0)
        k += 1
    xs, ys = [], []
    for phi in angles:
        rad = math.radians(phi)
        for rr in (frac * R, R):
            xs.append(rr * math.cos(rad))
            ys.append(rr * math.sin(rad))
    min1, max1 = min(xs) - margin, max(xs) + margin
    min2, max2 = min(ys) - margin, max(ys) + margin
    return min1, max1, min2, max2


def _assert_lobe_box(box, theta_deg, R, D, *, frac=0.65, half_deg=22.5, margin_D=0.15):
    min1, max1, min2, max2 = _expected_lobe_bounds(
        theta_deg, R, frac, half_deg, margin_D * D)
    _assert_close(box["geometry_box"]["transverse_center_m"][0], 0.5 * (min1 + max1),
                  rel=1e-9, abs_tol=1e-9, msg=f"lobe {theta_deg} c1")
    _assert_close(box["geometry_box"]["transverse_center_m"][1], 0.5 * (min2 + max2),
                  rel=1e-9, abs_tol=1e-9, msg=f"lobe {theta_deg} c2")
    _assert_close(box["geometry_box"]["transverse_half_extent_m"]["e1"], 0.5 * (max1 - min1),
                  rel=1e-9, abs_tol=1e-9, msg=f"lobe {theta_deg} h1")
    _assert_close(box["geometry_box"]["transverse_half_extent_m"]["e2"], 0.5 * (max2 - min2),
                  rel=1e-9, abs_tol=1e-9, msg=f"lobe {theta_deg} h2")


def test_wing_group_and_lobes_geometry_math():
    D = 2.0
    R = 4.2
    geo = _boattail()
    base = _check_advice(build(geo, flow="x"))
    gbox = _role_map(base)["main_wing"][0]
    assert gbox["geometry_box"]["axial_range_m"] == [3.5, 6.6]
    assert gbox["geometry_box"]["transverse_center_m"] == [0.0, 0.0]
    assert gbox["geometry_box"]["transverse_half_extent_m"] == {"e1": 4.7, "e2": 4.7}
    _assert_close(gbox["target_cell_size"]["h_m"], D / 30.0)
    _assert_close(gbox["budget_estimate"]["uniform_fill_cells_order"], 924466.5, rel=1e-9)
    assert gbox["evidence"]["derivation"]["mode"] == "group"
    assert gbox["evidence"]["lobe_angles_deg"] == [0.0, 90.0, 180.0, 270.0]

    # Lobes mode: one box per unique angle, explicit AABB formulas verified.
    r = _check_advice(build(geo, options={"wing_box_mode": "lobes"},
                            budget={"max_boxes": 10}))
    lobes = _role_map(r)["main_wing"]
    assert len(lobes) == 4
    assert [b["evidence"]["lobe_angle_deg"] for b in lobes] == [0.0, 90.0, 180.0, 270.0]
    assert [b["id"] for b in lobes] == [
        "adv_boi_main_wing", "adv_boi_main_wing_2",
        "adv_boi_main_wing_3", "adv_boi_main_wing_4"]
    total_lobe_cells = 0.0
    for b in lobes:
        theta = b["evidence"]["lobe_angle_deg"]
        _assert_lobe_box(b, theta, R, D)
        assert b["geometry_box"]["axial_range_m"] == [3.5, 6.6]
        assert b["role"] == "main_wing" and b["confidence"] == "high"
        assert b["source"] == "geometry_semantics"
        assert b["target_cell_size"]["h_m"] == D / 27.0
        _assert_close(b["target_cell_size"]["h_over_D"], 1.0 / 27.0)
        _assert_close(b["target_cell_size"]["D_over_n"], 27.0)
        assert b["subrole"] == "outer_wing_lobe"
        assert b["evidence"]["derivation"]["mode"] == "lobes"
        assert b["evidence"]["derivation"]["outer_radial_fraction"] == 0.65
        assert b["evidence"]["derivation"]["sector_half_angle_deg"] == 22.5
        assert b["budget_estimate"]["uniform_fill_cells_order"] < gbox["budget_estimate"]["uniform_fill_cells_order"]
        total_lobe_cells += b["budget_estimate"]["uniform_fill_cells_order"]
    assert len({b["id"] for b in lobes}) == 4
    # Hand-check the cardinal angle 0 explicitly (independent of helper).
    l0 = lobes[0]
    cos225, sin225 = math.cos(math.radians(22.5)), math.sin(math.radians(22.5))
    m = 0.3
    _assert_close(l0["geometry_box"]["transverse_center_m"][0],
                  0.5 * ((0.65 * R * cos225 - m) + (R + m)))
    _assert_close(l0["geometry_box"]["transverse_half_extent_m"]["e1"],
                  0.5 * ((R + m) - (0.65 * R * cos225 - m)))
    _assert_close(l0["geometry_box"]["transverse_center_m"][1], 0.0)
    _assert_close(l0["geometry_box"]["transverse_half_extent_m"]["e2"], R * sin225 + m)
    assert r["budget"]["nominal_cells_order"] == 324000.0 + total_lobe_cells + 69862.5 + 11681.28 or _close(
        r["budget"]["nominal_cells_order"], 324000.0 + total_lobe_cells + 69862.5 + 11681.28)
    # Each outer-lobe box covers only one sector of the outer radial band, so each
    # lobe estimate (and their sum across four separated sectors) is smaller than
    # the single merged full-span group envelope estimate.
    assert total_lobe_cells < gbox["budget_estimate"]["uniform_fill_cells_order"]
    _assert_close(total_lobe_cells, 265083.404527923, rel=1e-7)
    _assert_close(r["reference"]["L_over_D"], 7.7 / 2.0)

    # A diagonal lobe (45 deg) checks off-cardinal sector bounds too.
    diag = _geo(wings=[_wing("main_wing", 4.0, 5.6, R, (45.0,), wid="wg_diag", x_rel=0.62)])
    r = _check_advice(build(diag, options={"wing_box_mode": "lobes"},
                            budget={"max_boxes": 10}))
    dl = _role_map(r)["main_wing"]
    assert len(dl) == 1 and dl[0]["evidence"]["lobe_angle_deg"] == 45.0
    _assert_lobe_box(dl[0], 45.0, R, D)
    min1, max1, min2, max2 = _expected_lobe_bounds(45.0, R, 0.65, 22.5, 0.3)
    _assert_close(min1, 0.65 * R * math.cos(math.radians(67.5)) - 0.3)
    _assert_close(max1, R * math.cos(math.radians(22.5)) + 0.3)
    _assert_close(min2, 0.65 * R * math.sin(math.radians(22.5)) - 0.3)
    _assert_close(max2, R * math.cos(math.radians(22.5)) + 0.3)

    # Custom lobe constants: half-angle, inner fraction, zero margin, divisor.
    opts = {"wing_box_mode": " LOBES ", "lobe_half_angle_deg": 30.0,
            "lobe_outer_radial_fraction": 0.5, "lobe_margin_D": 0.0,
            "wing_lobe_cell_divisor": 18.0}
    r = _check_advice(build(diag, options=opts, budget={"max_boxes": 10}))
    dl = _role_map(r)["main_wing"]
    assert len(dl) == 1
    _assert_lobe_box(dl[0], 45.0, R, D, frac=0.5, half_deg=30.0, margin_D=0.0)
    _assert_close(dl[0]["target_cell_size"]["h_m"], D / 18.0)
    _assert_close(dl[0]["target_cell_size"]["h_over_D"], 1.0 / 18.0)
    assert dl[0]["evidence"]["derivation"]["sector_half_angle_deg"] == 30.0

    # Missing angles: group mode still works; lobes mode withholds that wing only.
    no_angles = _boattail(wings=[_wing("main_wing", 4.0, 5.6, R, None, wid="wg_noang",
                                       x_rel=0.62, count=4)])
    r = _check_advice(build(no_angles, options={"allow_wake": False}))
    assert len(_role_map(r)["main_wing"]) == 1
    r = _check_advice(build(no_angles, options={"wing_box_mode": "lobes"}))
    assert r["status"] == ADVISORY and r["partial"] is True
    assert "main_wing" not in _role_map(r)
    assert any(w["role"] == "main_wing" and w["code"] == "Q_WING_LOBES_MISSING"
               for w in r["withheld"])
    q = [x for x in r["questions"] if x["code"] == "Q_WING_LOBES_MISSING"]
    assert q and q[0]["severity"] == "warning"
    assert "Q_WING_LOBES_MISSING" in _code_set(r["questions"])

    # Duplicate / non-numeric angles: distinct valid angles determine box count.
    dedup = _boattail(wings=[_wing("main_wing", 4.0, 5.6, R,
                                   [0.0, 0.0, 90.0, "bad", None, 180.0, 360.0],
                                   wid="wg_dup", x_rel=0.62, count=7)])
    r = _check_advice(build(dedup, options={"wing_box_mode": "lobes"},
                            budget={"max_boxes": 10}))
    ls = _role_map(r)["main_wing"]
    assert len(ls) == 3
    assert [b["evidence"]["lobe_angle_deg"] for b in ls] == [0.0, 90.0, 180.0]
    assert all(b["evidence"]["count"] == 7 for b in ls)


# ---------------------------------------------------------------------------
# 4. Flow / wake contracts
# ---------------------------------------------------------------------------
def test_wake_flow_required_user_geometry_priority_and_conflicts():
    geo = _boattail()
    r = _check_advice(build(geo))
    assert r["status"] == ADVISORY and r["partial"] is True
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"]
    assert r["reference"]["flow"]["status"] == "unknown"
    assert r["reference"]["flow"]["direction"] is None
    assert r["optional_hints"]["wake"]["status"] == "withheld"
    assert r["optional_hints"]["wake"]["box_id"] is None
    assert any(w["role"] == "wake" and w["code"] == "Q_WAKE_FLOW_REQUIRED"
               for w in r["withheld"])
    q = [x for x in r["questions"] if x["code"] == "Q_WAKE_FLOW_REQUIRED"]
    assert q and q[0]["severity"] == "block" and "flow_direction" in q[0]["needs_input"]
    assert "flow_direction" in r["needs_input"]
    assert "not a declared flow direction" in q[0]["message"] or "not assumed" in str(r["withheld"])
    # Body axis is NOT silently assumed to be the flow direction.
    assert "Q_FLOW_INVALID" not in _code_set(r["questions"])

    for flow in ("x", "+x", [2.0, 0.0, 0.0],
                 {"direction": "x", "confidence": "high"},
                 {"vector": [1.0, 0.0, 0.0], "source": "user_declared"}):
        r = _check_advice(build(geo, flow=flow))
        wake = _role_map(r)["wake"][0]
        assert wake["frame"] == "flow_axis" and wake["confidence"] == "medium"
        assert wake["source"] == "auto_inference"
        assert r["reference"]["flow"]["status"] == "known"
        assert r["reference"]["flow"]["source"] == "user_declared"
        assert r["reference"]["flow"]["confidence"] == "high"
        _assert_vec_close(r["reference"]["flow"]["direction"], [1.0, 0.0, 0.0])
        _assert_close(r["reference"]["flow"]["alignment_angle_deg"], 0.0, abs_tol=1e-7)
        assert r["optional_hints"]["wake"]["status"] == ADVISORY
        assert r["optional_hints"]["wake"]["box_id"] == wake["id"]
        assert "Q_WAKE_FLOW_REQUIRED" not in _code_set(r["questions"])
        assert "Q_WAKE_NON_AXIS_ORIENTATION" not in _code_set(r["questions"])
    r = _check_advice(build(geo, user_declared={"flow_axis": "x"}))
    assert _role_map(r)["wake"][0]["frame"] == "flow_axis"
    assert r["reference"]["flow"]["source"] == "user_declared"

    # Explicit flow and matching user_declared flow agree -> advisory wake.
    r = _check_advice(build(geo, flow="x", user_declared={"flow_direction": [1.0, 0.0, 0.0]}))
    assert "wake" in _role_map(r) and r["conflicts"] == []
    assert _role_map(r)["wake"][0]["evidence"]["flow"]["evidence"]["user_declared_flow_also_matches"] is True
    # Conflicting explicit vs declared flow -> only wake withheld, rest survive.
    r = _check_advice(build(geo, flow="x", user_declared={"flow_direction": "-x"}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"]
    assert r["status"] == ADVISORY and r["partial"] is True
    assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_CONFLICT" for w in r["withheld"])
    assert r["optional_hints"]["wake"]["status"] == "withheld"
    assert "Q_FLOW_CONFLICT" in _code_set(r["questions"])
    assert r["conflicts"] == []
    # Two conflicting declared flow fields -> wake withheld.
    r = _check_advice(build(geo, user_declared={"flow_axis": "x", "flow_direction": "y"}))
    assert "wake" not in _role_map(r)
    assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_CONFLICT" for w in r["withheld"])
    # Two agreeing declared fields -> wake generated.
    r = _check_advice(build(geo, user_declared={"flow_axis": "x", "flow_direction": "x"}))
    assert "wake" in _role_map(r)

    # Invalid flow values are withheld for wake only; other boxes remain advisory.
    for bad in ("sideways", "", [0.0, 0.0, 0.0], [1.0, 2.0], "x,y", "x,y,z,w",
                123, True, {"confidence": "high"}):
        r = _check_advice(build(geo, flow=bad))
        assert r["status"] == ADVISORY, bad
        assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"], bad
        assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_INVALID"
                   for w in r["withheld"]), bad
        assert "Q_FLOW_INVALID" in _code_set(r["questions"]), bad
        assert r["reference"]["flow"]["status"] == "invalid_or_low_confidence"
        assert r["optional_hints"]["wake"]["status"] == "withheld"
    # Low-confidence flow -> wake withheld with explicit question.
    for low_flow in ({"direction": "x", "confidence": "low"},
                     {"direction": "x", "confidence": "LOW"}):
        r = _check_advice(build(geo, flow=low_flow))
        assert "wake" not in _role_map(r)
        assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_LOW_CONFIDENCE"
                   for w in r["withheld"])
        assert "Q_FLOW_LOW_CONFIDENCE" in _code_set(r["questions"])
        assert r["reference"]["flow"]["status"] == "invalid_or_low_confidence"
        assert len(r["boxes"]) == 4
        assert r["optional_hints"]["wake"]["status"] == "withheld"
    # Invalid user_declared flow mapping is also wake-only withheld.
    r = _check_advice(build(geo, user_declared={"flow": {"confidence": "high"}}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"]
    assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_INVALID" for w in r["withheld"])

    # Geometry-provided flow fields: only used when not geo-blocked / not low.
    for gf in ({"direction": "x", "confidence": "high", "source": "geometry_semantics"},
               [1.0, 0.0, 0.0], "x"):
        g2 = copy.deepcopy(geo)
        g2["flow"] = gf
        r = _check_advice(build(g2))
        wake = _role_map(r)["wake"][0]
        assert wake["frame"] == "flow_axis"
        if isinstance(gf, dict):
            assert r["reference"]["flow"]["confidence"] == "high"
            assert r["reference"]["flow"]["source"] == "geometry_semantics"
            assert wake["confidence"] == "medium"
        else:
            # Simple/unsourced geometry flow is accepted but honestly carries
            # unknown confidence rather than claiming high/medium.
            assert r["reference"]["flow"]["confidence"] == "unknown"
            assert wake["confidence"] == "unknown"
    g_low = copy.deepcopy(geo)
    g_low["flow"] = {"direction": "x", "confidence": "low"}
    r = _check_advice(build(g_low))
    assert "wake" not in _role_map(r)
    assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_LOW_CONFIDENCE"
               for w in r["withheld"])
    g_bad = copy.deepcopy(geo)
    g_bad["flow"] = "not-a-direction"
    r = _check_advice(build(g_bad))
    assert "wake" not in _role_map(r)
    assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_INVALID" for w in r["withheld"])
    # Low-confidence upstream geometry blocks its flow too: no auto wake.
    g_block = copy.deepcopy(geo)
    g_block.update({"low_confidence": True, "needs_confirmation": True,
                    "flow": {"direction": "x", "confidence": "high"}})
    r = _check_advice(build(g_block))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert "Q_GEOMETRY_NEEDS_CONFIRMATION" in _code_set(r["questions"])

    # Missing tail anchor with flow known -> wake withheld with warning.
    g_noanchor = {"D_m": 2.0, "D_confidence": "high",
                  "axis": {"origin_m": [0.0, 0.0, 0.0], "direction": [1.0, 0.0, 0.0],
                           "confidence": "high"},
                  "segments": [], "wing_groups": [], "body_span_m": None}
    r = _check_advice(build(g_noanchor, flow="x"))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert any(w["role"] == "wake" and w["code"] == "Q_WAKE_ANCHOR_MISSING"
               for w in r["withheld"])
    q = [x for x in r["questions"] if x["code"] == "Q_WAKE_ANCHOR_MISSING"]
    assert q and q[0]["severity"] == "warning"


def test_wake_oblique_opposed_geometry_and_option_boundaries():
    D = 2.0
    geo = _boattail()
    theta = 30.0
    th = math.radians(theta)
    fdir = [math.cos(th), math.sin(th), 0.0]
    r = _check_advice(build(geo, flow=fdir))
    assert r["status"] == ADVISORY
    body_roles = ["nose", "main_wing", "tail_cone", "tail_base"]
    for role in body_roles:
        b = _role_map(r)[role][0]
        assert b["frame"] == "body_axis"
        _assert_vec_close(b["geometry_box"]["axes"]["x"], [1.0, 0.0, 0.0])
    wake = _role_map(r)["wake"][0]
    assert wake["frame"] == "flow_axis" and wake["confidence"] == "low"
    _assert_vec_close(wake["geometry_box"]["axes"]["x"], fdir)
    assert wake["orientation_requires_verification"] is True
    assert wake["flow_alignment_angle_deg"] == pytestless_approx(theta)
    q = [x for x in r["questions"] if x["code"] == "Q_WAKE_NON_AXIS_ORIENTATION"]
    assert q and q[0]["severity"] == "warning"
    assert any("flow direction is" in w and "flow-aligned frame" in w for w in r["warnings"])
    # Start gap and length are measured along the FLOW direction from the body tail.
    tail_point = [7.7, 0.0, 0.0]
    start = [tail_point[i] + 0.06 * D * fdir[i] for i in range(3)]
    anchor = wake["evidence"]["anchor"]
    _assert_vec_close(anchor["tail_point_m"], tail_point)
    _assert_vec_close(anchor["start_point_m"], start)
    _assert_close(anchor["body_tail_axial_m"], 7.7)
    _assert_close(anchor["start_gap_D"], 0.06)
    assert anchor["frame_note"].startswith("flow-aligned frame")
    expected_center = [start[i] + 2.0 * D * fdir[i] for i in range(3)]
    _assert_vec_close(wake["geometry_box"]["center_m"], expected_center)
    assert wake["geometry_box"]["axial_range_m"] == [0.0, 8.0]
    assert wake["geometry_box"]["transverse_half_extent_m"] == {"e1": 2.0, "e2": 2.0}
    assert wake["geometry_box"]["transverse_center_m"] == [0.0, 0.0]
    e1, e2 = _expected_basis(fdir)
    _assert_vec_close(wake["geometry_box"]["axes"]["e1"], e1)
    _assert_vec_close(wake["geometry_box"]["axes"]["e2"], e2)
    assert wake["target_cell_size"]["h_m"] == 0.1
    _assert_close(r["reference"]["flow"]["alignment_angle_deg"], theta, abs_tol=1e-7)
    assert len(r["boxes"]) == 5

    # Alignment warning boundary: <= 15 deg aligned; > 15 deg low confidence + question.
    def _dir(angle_deg):
        a = math.radians(angle_deg)
        return [math.cos(a), math.sin(a), 0.0]

    r = _check_advice(build(geo, flow=_dir(14.9)))
    assert "Q_WAKE_NON_AXIS_ORIENTATION" not in _code_set(r["questions"])
    w = _role_map(r)["wake"][0]
    assert w["confidence"] == "medium"
    assert w["orientation_requires_verification"] is False
    assert w["evidence"]["anchor"]["frame_note"].startswith(
        "flow direction within tolerance of body axis")
    r = _check_advice(build(geo, flow=_dir(15.1)))
    assert "Q_WAKE_NON_AXIS_ORIENTATION" in _code_set(r["questions"])
    assert _role_map(r)["wake"][0]["confidence"] == "low"
    # Option override raises tolerance: 30 deg no warning, medium confidence.
    r = _check_advice(build(geo, flow=fdir, options={"flow_axis_warn_angle_deg": 35.0}))
    assert "Q_WAKE_NON_AXIS_ORIENTATION" not in _code_set(r["questions"])
    w = _role_map(r)["wake"][0]
    assert w["confidence"] == "medium"
    assert w["orientation_requires_verification"] is False
    _assert_close(r["reference"]["flow"]["alignment_angle_deg"], theta, abs_tol=1e-7)
    # Option override lowers tolerance: even a 5 deg flow warns and is low confidence.
    r = _check_advice(build(geo, flow=_dir(5.0), options={"flow_axis_warn_angle_deg": 2.0}))
    assert "Q_WAKE_NON_AXIS_ORIENTATION" in _code_set(r["questions"])
    assert _role_map(r)["wake"][0]["confidence"] == "low"

    # Opposed / more-than-90-deg flow: wake withheld, body boxes still advisory.
    for opp in ([1.0, 0.0, 0.0] and [-1.0, 0.0, 0.0], _dir(95.0), _dir(179.0)):
        r = _check_advice(build(geo, flow=opp))
        assert r["status"] == ADVISORY
        assert [b["role"] for b in r["boxes"]] == body_roles
        assert r["partial"] is True
        assert any(w["role"] == "wake" and w["code"] == "Q_FLOW_OPPOSED_BODY_AXIS"
                   for w in r["withheld"])
        assert "Q_FLOW_OPPOSED_BODY_AXIS" in _code_set(r["questions"])
        assert r["optional_hints"]["wake"]["status"] == "withheld"
        assert r["optional_hints"]["wake"]["box_id"] is None

    # Option overrides for wake dimensions, gap, half extent and cell divisor.
    r = _check_advice(build(geo, flow="x", options={
        "wake_length_D": 2.0, "wake_start_gap_D": 0.5,
        "wake_half_extent_D": 1.5, "wake_cell_divisor": 10.0},
        budget={"max_boxes": 10}))
    w = _role_map(r)["wake"][0]
    assert w["geometry_box"]["axial_range_m"] == [0.0, 4.0]
    _assert_close(w["evidence"]["anchor"]["start_point_m"][0], 7.7 + 0.5 * D)
    _assert_close(w["geometry_box"]["center_m"][0], 7.7 + 0.5 * D + 0.5 * (2.0 * D))
    assert w["geometry_box"]["transverse_half_extent_m"] == {"e1": 1.5 * D, "e2": 1.5 * D}
    _assert_close(w["target_cell_size"]["h_m"], D / 10.0)
    _assert_close(w["target_cell_size"]["h_over_D"], 0.1)
    _assert_close(w["target_cell_size"]["D_over_n"], 10.0)
    _assert_close(w["budget_estimate"]["uniform_fill_cells_order"],
                  (2.0 * D) * (3.0 * D) ** 2 / ((D / 10.0) ** 3))
    assert w["evidence"]["derivation"]["length_D"] == 2.0
    assert w["evidence"]["derivation"]["half_extent_D"] == 1.5
    # Include wing envelope widens the wake to max(1D, tip_r + 0.25D).
    r = _check_advice(build(geo, flow="x", options={"wake_include_wing_envelope": True}))
    w = _role_map(r)["wake"][0]
    expected_half = max(1.0 * D, 4.2 + 0.25 * D)
    _assert_close(w["geometry_box"]["transverse_half_extent_m"]["e1"], expected_half)
    _assert_close(w["geometry_box"]["transverse_half_extent_m"]["e2"], expected_half)
    assert w["evidence"]["derivation"]["include_wing_envelope"] is True
    # allow_wake=False disables wake silently (not a withheld wake) even with flow.
    for kw in ({"flow": "x"}, {}):
        r = _check_advice(build(geo, options={"allow_wake": False}, **kw))
        assert [b["role"] for b in r["boxes"]] == body_roles
        assert r["optional_hints"]["wake"]["status"] == "disabled_by_options"
        assert r["optional_hints"]["wake"]["box_id"] is None
        assert not any(w["role"] == "wake" for w in r["withheld"])
        assert "Q_WAKE_FLOW_REQUIRED" not in _code_set(r["questions"])
        assert "Q_WAKE_NON_AXIS_ORIENTATION" not in _code_set(r["questions"])


def pytestless_approx(value, tol=1e-6):
    class _Approx:
        def __eq__(self, other):
            return abs(float(other) - float(value)) <= tol
        def __repr__(self):
            return f"approx({value})"
    return _Approx()


# ---------------------------------------------------------------------------
# 5. User boxes
# ---------------------------------------------------------------------------
def test_user_boxes_priority_absolute_and_h_over_D():
    geo = _boattail()
    abs_box = {
        "role": "custom_roi_abs", "name": "Custom Abs",
        "axial_range_m": [1.2, 3.4],
        "transverse_half_extent_m": {"e1": 0.5, "e2": 0.25},
        "transverse_center_m": [0.1, -0.2], "target_cell_size_m": 0.01,
    }
    rel_box = {
        "role": "custom_roi_rel", "name": "Custom Rel",
        "axial_range_m": [1.2, 3.4],
        "transverse_half_extent_m": {"e1": 0.5, "e2": 0.25},
        "transverse_center_m": [0.1, -0.2], "h_over_D": 0.01,
    }
    r = _check_advice(build(geo, flow="x", user_declared={"boxes": [abs_box, rel_box]},
                            budget={"max_boxes": 10}))
    assert r["status"] == ADVISORY and len(r["boxes"]) == 7
    roles = _role_map(r)
    assert [b["role"] for b in r["boxes"][:2]] == ["custom_roi_abs", "custom_roi_rel"]
    ba, br = roles["custom_roi_abs"][0], roles["custom_roi_rel"][0]
    assert ba["id"] == "adv_boi_custom_abs" and br["id"] == "adv_boi_custom_rel"
    assert ba["source"] == "user_declared" and ba["confidence"] == "high"
    assert br["source"] == "user_declared" and br["confidence"] == "high"
    assert ba["evidence"]["declared"] is True and ba["evidence"]["user_box_index"] == 0
    assert br["evidence"]["user_box_index"] == 1
    # Geometry is identical for the absolute-m and h_over_D declarations.
    assert ba["geometry_box"] == br["geometry_box"]
    gb = ba["geometry_box"]
    assert gb["axial_range_m"] == [1.2, 3.4]
    assert gb["axial_range_D"] == [0.6, 1.7]
    assert gb["transverse_center_m"] == [0.1, -0.2]
    assert gb["transverse_half_extent_m"] == {"e1": 0.5, "e2": 0.25}
    assert gb["transverse_half_extent_D"] == {"e1": 0.25, "e2": 0.125}
    assert gb["length_m"] == {"axial": 2.2, "e1": 1.0, "e2": 0.5}
    assert gb["length_D"] == {"axial": 1.1, "e1": 0.5, "e2": 0.25}
    # Axis is +x; deterministic basis is e1=[0,-1,0], e2=[0,0,-1].
    _assert_vec_close(gb["axes"]["x"], [1.0, 0.0, 0.0])
    _assert_vec_close(gb["axes"]["e1"], [0.0, -1.0, 0.0])
    _assert_vec_close(gb["axes"]["e2"], [0.0, 0.0, -1.0])
    _assert_vec_close(gb["center_m"], [2.3, -0.1, 0.2])
    # Absolute target 0.01 m vs h_over_D*D = 0.02 m.
    assert ba["target_cell_size"]["h_m"] == 0.01
    assert ba["target_cell_size"]["h_over_D"] == 0.005
    assert ba["target_cell_size"]["D_over_n"] == 200.0
    assert ba["target_cell_size"]["source"] == "user_declared.target_cell_size_m"
    assert ba["target_cell_size"]["D_over_n"] == 2.0 / 0.01
    assert br["target_cell_size"]["h_m"] == 0.02
    assert br["target_cell_size"]["h_over_D"] == 0.01
    assert br["target_cell_size"]["D_over_n"] == 100.0
    assert br["target_cell_size"]["source"] == "user_declared.h_over_D"
    _assert_close(ba["budget_estimate"]["uniform_fill_cells_order"], (2.2 * 1.0 * 0.5) / (0.01 ** 3))
    _assert_close(br["budget_estimate"]["uniform_fill_cells_order"], 1.1 / (0.02 ** 3))
    # Auto boxes keep their own geometry; user box does not replace them.
    assert [b["role"] for b in r["boxes"][2:]] == [
        "nose", "main_wing", "tail_cone", "tail_base", "wake"]
    assert r["budget"]["box_count"] == 7

    # Mapping halves, partial center, list halves, x_start_m/x_end_m alias, custom names.
    box2 = {
        "role": "alias_roi", "name": "User Box One",
        "x_start_m": 0.5, "x_end_m": 1.5,
        "transverse_half_extent_m": {"e1": 0.4, "e2": 0.6},
        "transverse_center_m": {"e2": 0.25}, "target_cell_size_m": 0.05,
    }
    box3 = {
        "role": "list_roi", "name": "User Box One",
        "axial_range_m": [4.0, 4.5], "transverse_half_extent_m": [0.2, 0.3],
        "target_cell_size_m": 0.05,
    }
    r = _check_advice(build(geo, flow="x", user_declared={"boxes": [box2, box3]}))
    roles = _role_map(r)
    b2 = roles["alias_roi"][0]
    b3 = roles["list_roi"][0]
    assert b2["name"] == "adv_boi_user_box_one"
    assert b3["name"] == "adv_boi_user_box_one_2"
    assert b2["id"] != b3["id"]
    assert b2["geometry_box"]["axial_range_m"] == [0.5, 1.5]
    assert b2["geometry_box"]["transverse_half_extent_m"] == {"e1": 0.4, "e2": 0.6}
    assert b2["geometry_box"]["transverse_center_m"] == [0.0, 0.25]
    assert b3["geometry_box"]["axial_range_m"] == [4.0, 4.5]
    assert b3["geometry_box"]["transverse_center_m"] == [0.0, 0.0]
    assert b3["geometry_box"]["transverse_half_extent_m"] == {"e1": 0.2, "e2": 0.3}


def test_user_boxes_max_boxes_priority_and_invalid_items():
    geo = _boattail()
    valid_box = {
        "role": "valid_user_roi", "axial_range_m": [1.0, 2.0],
        "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05,
    }
    user = {"boxes": [
        valid_box,
        {"role": "second_user_roi", "axial_range_m": [2.5, 3.5],
         "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05},
    ]}
    r = _check_advice(build(geo, flow="x", user_declared=user, budget={"max_boxes": 3}))
    assert [b["role"] for b in r["boxes"]] == ["valid_user_roi", "second_user_roi", "nose"]
    dropped = [w for w in r["withheld"] if w["code"] == "Q_BUDGET_MAX_BOXES"]
    assert [w["role"] for w in dropped] == ["main_wing", "tail_cone", "tail_base", "wake"]
    assert all("budget.max_boxes=3" in w["reason"] for w in dropped)
    assert r["budget"]["box_count"] == 3 and r["budget"]["max_boxes_trimmed"] is True
    assert r["budget"]["nominal_cells_order"] == (
        _role_map(r)["valid_user_roi"][0]["budget_estimate"]["uniform_fill_cells_order"]
        + _role_map(r)["second_user_roi"][0]["budget_estimate"]["uniform_fill_cells_order"]
        + 324000.0)
    assert "Q_BUDGET_MAX_BOXES" in _code_set(r["questions"])
    assert r["status"] == ADVISORY and r["partial"] is True
    # max_boxes=0: every candidate withheld, status withheld, zero budget totals.
    r = _check_advice(build(geo, flow="x", user_declared=user, budget={"max_boxes": 0}))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert len([w for w in r["withheld"] if w["code"] == "Q_BUDGET_MAX_BOXES"]) == 7
    assert r["budget"]["box_count"] == 0
    assert r["budget"]["nominal_cells_order"] == 0.0
    assert r["budget"]["sum_box_volume_m3"] == 0.0
    assert r["budget"]["initial_nominal_cells_order_before_budget_degrade"] == 0.0
    assert r["budget"]["max_boxes_trimmed"] is True
    assert r["budget"]["within_limits"] is True
    assert r["budget"]["limits"]["max_boxes"] == 0

    invalid_boxes = [
        ("non-mapping", 123),
        ("empty-mapping", {}),
        ("role-missing", {"axial_range_m": [1, 2], "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05}),
        ("role-empty", {**valid_box, "role": "   "}),
        ("role-nonstr", {**valid_box, "role": 5}),
        ("axial-missing", {"role": "r", "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05}),
        ("axial-len1", {**valid_box, "axial_range_m": [1.0]}),
        ("axial-reversed", {**valid_box, "axial_range_m": [2.0, 1.0]}),
        ("axial-equal", {**valid_box, "axial_range_m": [1.0, 1.0]}),
        ("axial-nan", {**valid_box, "axial_range_m": [float("nan"), 2.0]}),
        ("axial-inf", {**valid_box, "axial_range_m": [1.0, float("inf")]}),
        ("axial-str", {**valid_box, "axial_range_m": ["1", 2]}),
        ("half-missing", {k: v for k, v in valid_box.items() if k != "transverse_half_extent_m"}),
        ("half-one-key", {**valid_box, "transverse_half_extent_m": {"e1": 0.3}}),
        ("half-len1", {**valid_box, "transverse_half_extent_m": [0.3]}),
        ("half-zero", {**valid_box, "transverse_half_extent_m": [0.0, 0.2]}),
        ("half-negative", {**valid_box, "transverse_half_extent_m": {"e1": 0.3, "e2": -0.1}}),
        ("half-nan", {**valid_box, "transverse_half_extent_m": [float("nan"), 0.2]}),
        ("half-bool", {**valid_box, "transverse_half_extent_m": [True, 0.2]}),
        ("center-len", {**valid_box, "transverse_center_m": [0.1]}),
        ("center-nan", {**valid_box, "transverse_center_m": [float("nan"), 0.0]}),
        ("center-str", {**valid_box, "transverse_center_m": "0,0"}),
        ("scale-missing", {k: v for k, v in valid_box.items() if k != "target_cell_size_m"}),
        ("scale-zero", {**valid_box, "target_cell_size_m": 0.0}),
        ("scale-negative", {**valid_box, "target_cell_size_m": -0.05}),
        ("scale-str", {**valid_box, "target_cell_size_m": "0.05"}),
        ("scale-nan", {**valid_box, "target_cell_size_m": float("nan")}),
        ("scale-true", {**valid_box, "target_cell_size_m": True}),
        ("h_over_D-zero", {**{k: v for k, v in valid_box.items() if k != "target_cell_size_m"}, "h_over_D": 0.0}),
        ("h_over_D-nan", {**{k: v for k, v in valid_box.items() if k != "target_cell_size_m"}, "h_over_D": float("nan")}),
        ("name-empty", {**valid_box, "name": ""}),
        ("name-nonstr", {**valid_box, "name": 123}),
    ]
    base_auto_roles = ["nose", "main_wing", "tail_cone", "tail_base", "wake"]
    for label, bad_box in invalid_boxes:
        r = _check_advice(build(geo, flow="x", user_declared={"boxes": [valid_box, bad_box]}))
        assert r["status"] == ADVISORY, label
        assert [b["role"] for b in r["boxes"]] == ["valid_user_roi"] + base_auto_roles, label
        rejected = [w for w in r["withheld"] if w["code"] == "Q_USER_BOX_INVALID"]
        assert len(rejected) == 1 and rejected[0]["role"] == "user_box", (label, r["withheld"])
        assert rejected[0]["feature_id"] == "user_box_1", label
        assert "user_declared.boxes[1] rejected" in rejected[0]["reason"], label
        assert any("user_declared.boxes[1] rejected" in w for w in r["warnings"]), label
        qs = [q for q in r["questions"] if q["code"] == "Q_USER_BOX_INVALID"]
        assert qs and qs[0]["severity"] == "block" and "user_declared.boxes" in qs[0]["needs_input"], label
        assert r["partial"] is True

    # Single invalid box with no valid user box still leaves legal auto boxes intact.
    for label, bad_box in invalid_boxes[:3]:
        r = _check_advice(build(geo, flow="x", user_declared={"boxes": [bad_box]}))
        assert [b["role"] for b in r["boxes"]] == base_auto_roles, label
        assert any(w["code"] == "Q_USER_BOX_INVALID" and w["role"] == "user_box"
                   for w in r["withheld"]), label

    # h_over_D requires a usable D; an absolute-m user box can still be kept.
    g_nod = _boattail()
    g_nod.pop("D_m")
    hbox = {"role": "needs_D", "axial_range_m": [1.0, 2.0],
            "transverse_half_extent_m": [0.3, 0.2], "h_over_D": 0.02}
    r = _check_advice(build(g_nod, flow="x", user_declared={"boxes": [valid_box, hbox]}))
    assert r["status"] == ADVISORY
    assert [b["role"] for b in r["boxes"]] == ["valid_user_roi"]
    assert r["boxes"][0]["target_cell_size"]["h_over_D"] is None
    assert any(w["code"] == "Q_USER_BOX_INVALID" and w["feature_id"] == "user_box_1"
               for w in r["withheld"])
    assert any("requires a usable D" in w["reason"] for w in r["withheld"])
    assert "Q_D_MISSING" in _code_set(r["questions"])


# ---------------------------------------------------------------------------
# 6. Budget arithmetic, caps, options
# ---------------------------------------------------------------------------
def test_budget_hand_calculated_estimates_and_soft_warning():
    D = 2.0
    r = _check_advice(build(_boattail(), flow="x"))
    # Hand-derived envelopes: (axial length, e1 length, e2 length, h_m, cells)
    expected = {
        "nose": (6.0, 4.0, 4.0, D / 30.0, 324000.0),
        "main_wing": (3.1, 9.4, 9.4, D / 30.0, 924466.5),
        "tail_cone": (2.3, 3.0, 3.0, D / 30.0, 69862.5),
        "tail_base": (1.0, 2.6, 2.6, D / 24.0, 11681.28),
        "wake": (8.0, 4.0, 4.0, D / 20.0, 128000.0),
    }
    roles = _role_map(r)
    for role, (lx, ly, lz, h_m, cells) in expected.items():
        b = roles[role][0]
        assert b["geometry_box"]["length_m"]["axial"] == pytestless_approx(lx, 1e-9)
        _assert_close(b["geometry_box"]["length_m"]["e1"], ly, rel=1e-12)
        _assert_close(b["geometry_box"]["length_m"]["e2"], lz, rel=1e-12)
        _assert_close(b["target_cell_size"]["h_m"], h_m, rel=1e-12)
        _assert_close(b["budget_estimate"]["uniform_fill_cells_order"], cells, rel=1e-9)
        vol = lx * ly * lz
        _assert_close(b["budget_estimate"]["uniform_fill_cells_order"], vol / h_m ** 3, rel=1e-9)
    total_cells = sum(v[4] for v in expected.values())
    total_vol = sum(v[0] * v[1] * v[2] for v in expected.values())
    _assert_close(r["budget"]["nominal_cells_order"], total_cells, rel=1e-9)
    _assert_close(r["budget"]["sum_box_volume_m3"], total_vol, rel=1e-9)
    _assert_close(r["budget"]["sum_box_volume_D3"], total_vol / D ** 3, rel=1e-9)
    _assert_close(total_vol, 525.376, rel=1e-9)
    _assert_close(r["budget"]["sum_box_volume_D3"], 65.672, rel=1e-9)
    _assert_close(total_cells, 1458010.28, rel=1e-9)
    assert r["budget"]["budget_warning"] is None
    assert r["budget"]["within_limits"] is True
    assert r["budget"]["box_count"] == 5
    assert r["budget"]["limits"] == {
        "max_boxes": 6, "max_cells_estimate": None,
        "warn_cells_estimate": 1500000.0, "d_tolerance_rel": 0.25,
        "d_range_m": None,
    }
    assert "sum over boxes" in r["budget"]["method"]
    joined = " ".join(r["budget"]["assumptions"]).lower()
    assert "uniform fill" in joined and "ignores body exclusion" in joined
    assert "not a cell-count guarantee" in joined
    assert r["budget"]["degrade_actions"] == []
    assert r["budget"]["cell_cap_exceeded"] is False
    assert r["budget"]["cell_cap_satisfied_after_degrade"] is True

    # Same dimensionless geometry at different D: all dimensionless cells are
    # invariant while metre geometry and h_m scale linearly with D.
    base_roles = _role_map(r)
    for D2 in (0.5, 4.0):
        s = D2 / D
        segs2 = [
            _seg("nose", 0.0, 1.2 * s), _seg("mid_body", 1.2 * s, 5.6 * s),
            _seg("tail_cone", 5.6 * s, 7.7 * s), _seg("tail_base", 7.7 * s, 7.7 * s),
        ]
        g2 = _geo(D=D2, L=7.7 * s, segments=segs2,
                  wings=[_wing("main_wing", 4.0 * s, 5.6 * s, 4.2 * s,
                               wid="wg_main", x_rel=0.62)])
        r2 = _check_advice(build(g2, flow="x"))
        for role in expected:
            b0, b2 = base_roles[role][0], _role_map(r2)[role][0]
            _assert_close(b2["budget_estimate"]["uniform_fill_cells_order"],
                          b0["budget_estimate"]["uniform_fill_cells_order"], rel=1e-9,
                          msg=f"{role} cells scale-invariance D={D2}")
            _assert_close(b2["target_cell_size"]["h_m"],
                          b0["target_cell_size"]["h_m"] * s, rel=1e-9)
            _assert_close(b2["target_cell_size"]["h_over_D"],
                          b0["target_cell_size"]["h_over_D"], rel=1e-9)
            _assert_close(b2["target_cell_size"]["D_over_n"],
                          b0["target_cell_size"]["D_over_n"], rel=1e-9)
            _assert_close(b2["geometry_box"]["length_m"]["axial"],
                          b0["geometry_box"]["length_m"]["axial"] * s, rel=1e-9)
            _assert_close(b2["geometry_box"]["length_m"]["e1"],
                          b0["geometry_box"]["length_m"]["e1"] * s, rel=1e-9)
        _assert_close(r2["budget"]["nominal_cells_order"], total_cells, rel=1e-9)
        _assert_close(r2["budget"]["sum_box_volume_D3"], 65.672, rel=1e-9)
        _assert_close(r2["budget"]["sum_box_volume_m3"], total_vol * s ** 3, rel=1e-9)
        _assert_close(r2["reference"]["L_over_D"], 7.7 / 2.0, rel=1e-9)

    # Soft warn threshold: only a warning, never drops/coarsens/withholds boxes.
    C = r["budget"]["nominal_cells_order"]
    eq = _check_advice(build(_boattail(), flow="x", budget={"warn_cells_estimate": C}))
    assert eq["budget"]["budget_warning"] is None
    assert not any("soft threshold" in w for w in eq["warnings"])
    assert eq["boxes"] == r["boxes"]
    low_warn = _check_advice(build(_boattail(), flow="x",
                                   budget={"warn_cells_estimate": C * 0.99}))
    assert low_warn["status"] == ADVISORY
    assert low_warn["budget"]["budget_warning"] is not None
    assert any("soft threshold" in w for w in low_warn["warnings"])
    assert low_warn["boxes"] == r["boxes"]
    assert low_warn["withheld"] == r["withheld"] == []
    assert low_warn["budget"]["within_limits"] is True
    assert low_warn["budget"]["degrade_actions"] == []
    assert low_warn["budget"]["nominal_cells_order"] == C
    # Even an advisory big-enough estimate over the default warn threshold is soft.
    hard = _check_advice(build(_boattail(), flow="x",
                               budget={"warn_cells_estimate": 1.0e6,
                                       "max_cells_estimate": 2.0e6}))
    assert hard["status"] == ADVISORY and len(hard["boxes"]) == 5
    assert hard["budget"]["budget_warning"] is not None
    assert hard["budget"]["nominal_cells_order"] == C
    assert hard["budget"]["cell_cap_exceeded"] is False


def test_budget_max_boxes_priority_ordering_and_trim():
    geo = _boattail()
    full = _check_advice(build(geo, flow="x"))
    C = full["budget"]["nominal_cells_order"]
    r = _check_advice(build(geo, flow="x", budget={"max_boxes": 2}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing"]
    assert [(w["role"], w["code"]) for w in r["withheld"]] == [
        ("tail_cone", "Q_BUDGET_MAX_BOXES"), ("tail_base", "Q_BUDGET_MAX_BOXES"),
        ("wake", "Q_BUDGET_MAX_BOXES")]
    assert all("budget.max_boxes=2 reached" in w["reason"] for w in r["withheld"])
    assert r["status"] == ADVISORY and r["partial"] is True
    assert r["budget"]["box_count"] == 2 and r["budget"]["max_boxes_trimmed"] is True
    _assert_close(r["budget"]["nominal_cells_order"], 324000.0 + 924466.5, rel=1e-9)
    _assert_close(r["budget"]["initial_nominal_cells_order_before_budget_degrade"],
                  324000.0 + 924466.5, rel=1e-9)
    assert r["budget"]["cell_cap_exceeded"] is False
    q = [x for x in r["questions"] if x["code"] == "Q_BUDGET_MAX_BOXES"]
    assert q and q[0]["severity"] == "warning" and "budget.max_boxes" in q[0]["needs_input"]
    assert any("lower-priority suggestion withheld" in w for w in r["warnings"])
    assert r["optional_hints"]["wake"]["status"] == "withheld"  # wake box was trimmed

    # max_boxes=4 drops only the lowest-priority wake; max_boxes=5 keeps all.
    r = _check_advice(build(geo, flow="x", budget={"max_boxes": 4}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"]
    assert [(w["role"], w["code"]) for w in r["withheld"]] == [("wake", "Q_BUDGET_MAX_BOXES")]
    assert r["budget"]["max_boxes_trimmed"] is True
    r = _check_advice(build(geo, flow="x", budget={"max_boxes": 5}))
    assert r["boxes"] == full["boxes"]
    # The echoed budget limits are part of the hashed payload, so a different
    # (non-binding) max_boxes legitimately changes the self-hash.
    assert r["inputs"]["budget"]["max_boxes"] == 5 and r["advice_sha256"] != full["advice_sha256"]
    assert r["withheld"] == [] and r["questions"] == [] and r["partial"] is False
    assert r["budget"]["max_boxes_trimmed"] is False
    r = _check_advice(build(geo, flow="x", budget={"max_boxes": 100}))
    assert r["boxes"] == full["boxes"] and r["budget"]["max_boxes_trimmed"] is False

    # With per-lobe boxes, lobes are generated before tail features and thus kept
    # ahead of lower-priority tail boxes under the same cap ordering.
    lobes_full = _check_advice(build(geo, options={"wing_box_mode": "lobes"},
                                     budget={"max_boxes": 20}))
    assert len(lobes_full["boxes"]) == 7  # nose + 4 lobes + tail_cone + tail_base
    r = _check_advice(build(geo, options={"wing_box_mode": "lobes"},
                            budget={"max_boxes": 6}))
    assert [b["role"] for b in r["boxes"]] == [
        "nose", "main_wing", "main_wing", "main_wing", "main_wing", "tail_cone"]
    assert [(w["role"], w["code"]) for w in r["withheld"]] == [
        ("wake", "Q_WAKE_FLOW_REQUIRED"), ("tail_base", "Q_BUDGET_MAX_BOXES")]
    assert r["budget"]["max_boxes_trimmed"] is True
    r = _check_advice(build(geo, options={"wing_box_mode": "lobes"},
                            budget={"max_boxes": 5}))
    assert [b["role"] for b in r["boxes"]].count("main_wing") == 4
    trimmed = [w for w in r["withheld"] if w["code"] == "Q_BUDGET_MAX_BOXES"]
    assert [w["role"] for w in trimmed] == ["tail_cone", "tail_base"]
    assert any(w["role"] == "wake" and w["code"] == "Q_WAKE_FLOW_REQUIRED"
               for w in r["withheld"])

    # All boxes trimmed by max_boxes=0 -> withheld, no silent advisory status.
    r = _check_advice(build(geo, flow="x", budget={"max_boxes": 0}))
    assert r["status"] == WITHHELD and r["boxes"] == []
    assert len([w for w in r["withheld"] if w["code"] == "Q_BUDGET_MAX_BOXES"]) == 5
    assert r["budget"]["box_count"] == 0 and r["budget"]["max_boxes_trimmed"] is True
    assert r["budget"]["nominal_cells_order"] == 0.0
    assert r["budget"]["sum_box_volume_m3"] == 0.0
    assert r["budget"]["sum_box_volume_D3"] == 0.0
    assert r["budget"]["within_limits"] is True
    assert r["optional_hints"]["wake"]["status"] == "withheld"
    assert r["optional_hints"]["background_scale"]["status"] == ADVISORY


def test_budget_cell_cap_coarsens_then_drops_and_respects_limits():
    D = 2.0
    geo = _boattail()
    base = _check_advice(build(geo, flow="x"))
    base_by_role = _role_map(base)
    # All five boxes coarsened by 1.5 -> nominal = base / 1.5^3 = 432003.0459259...
    r = _check_advice(build(geo, flow="x", budget={"max_cells_estimate": 600000.0}))
    assert r["status"] == ADVISORY and len(r["boxes"]) == 5
    expected_nominal = base["budget"]["nominal_cells_order"] / (1.5 ** 3)
    _assert_close(r["budget"]["nominal_cells_order"], expected_nominal, rel=1e-9)
    _assert_close(r["budget"]["nominal_cells_order"], 432003.0459259258, rel=1e-9)
    _assert_close(r["budget"]["initial_nominal_cells_order_before_budget_degrade"],
                  base["budget"]["nominal_cells_order"], rel=1e-9)
    assert r["budget"]["limits"]["max_cells_estimate"] == 600000.0
    assert r["budget"]["within_limits"] is True
    assert r["budget"]["cell_cap_exceeded"] is True
    assert r["budget"]["cell_cap_satisfied_after_degrade"] is True
    assert r["budget"]["budget_warning"] is None
    assert r["withheld"] == []
    assert any("factor 1.25" in a and "still above cap" in a for a in r["budget"]["degrade_actions"])
    assert any("factor 1.5" in a and "to reach nominal fill" in a for a in r["budget"]["degrade_actions"])
    assert any("budget.max_cells_estimate=600000 exceeded" in w for w in r["warnings"])
    q = [x for x in r["questions"] if x["code"] == "Q_BUDGET_CELL_CAP"]
    assert q and q[0]["severity"] == "warning"
    expected_new = {
        "nose": (D / 20.0, 0.05, 20.0),
        "main_wing": (D / 20.0, 0.05, 20.0),
        "tail_cone": (D / 20.0, 0.05, 20.0),
        "tail_base": (D / 16.0, 0.0625, 16.0),
        "wake": (D / (20.0 / 1.5), 0.075, 20.0 / 1.5),
    }
    for role, (h_new, h_over_D, D_over_n) in expected_new.items():
        b = _role_map(r)[role][0]
        b0 = base_by_role[role][0]
        assert b["geometry_box"] == b0["geometry_box"], role  # envelope untouched
        assert b["id"] == b0["id"] and b["role"] == role
        cell = b["target_cell_size"]
        _assert_close(cell["h_m"], h_new, rel=1e-9)
        _assert_close(cell["h_over_D"], h_over_D, rel=1e-9)
        _assert_close(cell["D_over_n"], D_over_n, rel=1e-9)
        assert cell["budget_adjusted"] is True
        _assert_close(cell["original_h_m"], b0["target_cell_size"]["h_m"], rel=1e-12)
        # The coarsening ran through factor 1.25 before factor 1.5, so the
        # "from" value of the final step is the 1.25x intermediate size.
        _assert_close(cell["budget_coarsened_from_h_m"],
                      b0["target_cell_size"]["h_m"] * 1.25, rel=1e-9)
        assert b["evidence"]["budget_coarsening"]["original_h_m"] == pytestless_approx(
            b0["target_cell_size"]["h_m"], 1e-12)
        _assert_close(b["budget_estimate"]["uniform_fill_cells_order"],
                      b0["budget_estimate"]["uniform_fill_cells_order"] / (1.5 ** 3), rel=1e-9)

    # Explicit max_cell_over_D clamp: with 0.08D, tail_base/wake stop at 0.16 m;
    # final nominal is hand-computed from clamped h values and stays below cap.
    r = _check_advice(build(geo, flow="x", budget={"max_cells_estimate": 300000.0},
                            options={"max_cell_over_D": 0.08}))
    assert r["status"] == ADVISORY and len(r["boxes"]) == 5
    assert r["budget"]["within_limits"] is True and r["budget"]["cell_cap_satisfied_after_degrade"] is True
    assert r["budget"]["cell_cap_exceeded"] is True
    expected_manual = 0.0
    for b in r["boxes"]:
        cell = b["target_cell_size"]
        assert cell["h_m"] <= 0.08 * D + 1e-12
        assert cell["h_over_D"] <= 0.08 + 1e-12
        lx = b["geometry_box"]["length_m"]["axial"]
        ly = b["geometry_box"]["length_m"]["e1"]
        lz = b["geometry_box"]["length_m"]["e2"]
        expected_manual += (lx * ly * lz) / (cell["h_m"] ** 3)
        assert cell["budget_adjusted"] is True
    _assert_close(r["budget"]["nominal_cells_order"], expected_manual, rel=1e-10)
    _assert_close(r["budget"]["nominal_cells_order"], 197691.515625, rel=1e-9)
    by_role = _role_map(r)
    _assert_close(by_role["tail_base"][0]["target_cell_size"]["h_m"], 0.16, rel=1e-9)
    _assert_close(by_role["wake"][0]["target_cell_size"]["h_m"], 0.16, rel=1e-9)
    _assert_close(by_role["nose"][0]["target_cell_size"]["h_m"], D * 2.0 / 30.0, rel=1e-9)
    assert any("factor 2" in a and "to reach nominal fill" in a
               for a in r["budget"]["degrade_actions"])
    assert r["withheld"] == []

    # User boxes are never coarsened; they are dropped only after all non-user boxes
    # and only from the end if the hard cap still cannot be met.
    no_feat = _geo(segments=[], wings=[], body_span=None, L=8.0)
    ub = [
        {"role": "user_first", "axial_range_m": [1.0, 2.0],
         "transverse_half_extent_m": [0.5, 0.5], "target_cell_size_m": 0.05},
        {"role": "user_second", "axial_range_m": [1.0, 2.0],
         "transverse_half_extent_m": [0.5, 0.5], "target_cell_size_m": 0.05},
    ]
    # each user box: volume 1.0 m^3 / 0.05^3 = 8000 cells.
    r = _check_advice(build(no_feat, user_declared={"boxes": ub},
                            budget={"max_cells_estimate": 10000.0}))
    assert r["status"] == ADVISORY
    assert [b["role"] for b in r["boxes"]] == ["user_first"]
    b = r["boxes"][0]
    assert b["target_cell_size"]["h_m"] == 0.05
    assert "budget_adjusted" not in b["target_cell_size"]
    assert b["target_cell_size"]["original_h_m"] if "original_h_m" in b["target_cell_size"] else True
    dropped = [w for w in r["withheld"] if w["code"] == "Q_BUDGET_CELL_CAP"]
    assert [w["role"] for w in dropped] == ["user_second"]
    assert r["budget"]["cell_cap_exceeded"] is True
    assert r["budget"]["cell_cap_satisfied_after_degrade"] is True
    _assert_close(r["budget"]["nominal_cells_order"], 8000.0, rel=1e-12)
    _assert_close(r["budget"]["initial_nominal_cells_order_before_budget_degrade"], 16000.0, rel=1e-12)
    assert r["budget"]["within_limits"] is True
    assert "Q_WAKE_FLOW_REQUIRED" in _code_set(r["withheld"])
    # Cap below even the first user box -> all candidates withheld, zero totals.
    r = _check_advice(build(no_feat, user_declared={"boxes": ub},
                            budget={"max_cells_estimate": 5000.0}))
    assert r["status"] == WITHHELD and r["boxes"] == []
    dropped = [w for w in r["withheld"] if w["code"] == "Q_BUDGET_CELL_CAP"]
    assert [w["role"] for w in dropped] == ["user_second", "user_first"]
    assert r["budget"]["within_limits"] is True
    assert r["budget"]["nominal_cells_order"] == 0.0
    assert r["budget"]["cell_cap_exceeded"] is True
    assert r["budget"]["cell_cap_satisfied_after_degrade"] is True
    assert r["budget"]["initial_nominal_cells_order_before_budget_degrade"] == pytestless_approx(16000.0)

    # Extremely small cap: coarsening attempts fail, every box is withheld, and
    # no box is emitted above cap.
    r = _check_advice(build(geo, flow="x", budget={"max_cells_estimate": 1e-9}))
    assert r["status"] == WITHHELD and r["boxes"] == []
    capped = [w for w in r["withheld"] if w["code"] == "Q_BUDGET_CELL_CAP"]
    assert len(capped) == 5
    assert {w["role"] for w in capped} == {"nose", "main_wing", "tail_cone", "tail_base", "wake"}
    # All-candidates-withheld now also carries the explicit no-candidate explanation.
    assert any(w["code"] == "Q_NO_CANDIDATE_REGIONS" for w in r["withheld"])
    assert r["budget"]["nominal_cells_order"] == 0.0
    assert r["budget"]["sum_box_volume_m3"] == 0.0
    assert r["budget"]["within_limits"] is True
    assert r["budget"]["cell_cap_exceeded"] is True
    assert r["budget"]["cell_cap_satisfied_after_degrade"] is True
    _assert_close(r["budget"]["initial_nominal_cells_order_before_budget_degrade"],
                  1458010.28, rel=1e-9)
    assert any("factor 2" in a or "coarsened" in a for a in r["budget"]["degrade_actions"])
    assert len(r["budget"]["degrade_actions"]) >= 5
    assert "Q_BUDGET_CELL_CAP" in _code_set(r["questions"])
    assert r["optional_hints"]["wake"]["status"] == "withheld"


def test_options_overrides_recipe_boundaries_and_disable_switches():
    D = 2.0
    geo = _boattail()
    opts = {
        "nose_window_D": 2.0, "nose_half_extent_D": 0.5, "nose_cell_divisor": 10.0,
        "wing_lead_margin_D": 0.0, "wing_trail_margin_D": 0.0,
        "wing_lateral_margin_D": 0.0, "wing_cell_divisor": 16.0,
        "tail_cone_lead_margin_D": 0.0, "tail_cone_half_extent_D": 1.25,
        "tail_cone_cell_divisor": 10.0,
        "tail_base_half_length_D": 0.5, "tail_base_half_extent_D": 0.4,
        "tail_base_cell_divisor": 12.0,
        "wake_length_D": 2.0, "wake_start_gap_D": 0.5,
        "wake_half_extent_D": 1.5, "wake_cell_divisor": 10.0,
    }
    r = _check_advice(build(geo, flow="x", options=opts, budget={"max_boxes": 10}))
    roles = _role_map(r)
    assert [b["role"] for b in r["boxes"]] == [
        "nose", "main_wing", "tail_cone", "tail_base", "wake"]
    # nose [0,2D] x +/-0.5D, h=D/10
    nb = roles["nose"][0]
    assert nb["geometry_box"]["axial_range_m"] == [0.0, 4.0]
    assert nb["geometry_box"]["transverse_half_extent_m"] == {"e1": 1.0, "e2": 1.0}
    assert nb["target_cell_size"]["h_m"] == pytestless_approx(0.2)
    assert nb["target_cell_size"]["D_over_n"] == pytestless_approx(10.0)
    _assert_close(nb["budget_estimate"]["uniform_fill_cells_order"], (4 * 2 * 2) / (0.2 ** 3))
    assert nb["evidence"]["derivation"]["axial_window_D"] == 2.0
    # wing exactly [x0,x1] x +/-tip_r, h=D/16
    wb = roles["main_wing"][0]
    assert wb["geometry_box"]["axial_range_m"] == [4.0, 5.6]
    assert wb["geometry_box"]["transverse_half_extent_m"] == {"e1": 4.2, "e2": 4.2}
    _assert_close(wb["target_cell_size"]["h_m"], D / 16.0)
    _assert_close(wb["target_cell_size"]["h_over_D"], 1.0 / 16.0)
    _assert_close(wb["target_cell_size"]["D_over_n"], 16.0)
    _assert_close(wb["budget_estimate"]["uniform_fill_cells_order"],
                  (1.6 * 8.4 * 8.4) / ((D / 16.0) ** 3))
    # tail cone [x_start, x_end] x +/-1.25D, h=D/10
    tb = roles["tail_cone"][0]
    assert tb["geometry_box"]["axial_range_m"] == [5.6, 7.7]
    assert tb["geometry_box"]["transverse_half_extent_m"] == {"e1": 2.5, "e2": 2.5}
    _assert_close(tb["target_cell_size"]["h_m"], 0.2)
    # tail_base marker +/-0.5D axial, +/-0.4D transverse, h=D/12
    bb = roles["tail_base"][0]
    _assert_close(bb["geometry_box"]["axial_range_m"][0], 7.7 - 1.0)
    _assert_close(bb["geometry_box"]["axial_range_m"][1], 7.7 + 1.0)
    _assert_close(bb["geometry_box"]["transverse_half_extent_m"]["e1"], 0.8, rel=1e-12)
    _assert_close(bb["geometry_box"]["transverse_half_extent_m"]["e2"], 0.8, rel=1e-12)
    _assert_close(bb["target_cell_size"]["h_m"], D / 12.0)
    # wake: start gap 0.5D=1.0 from x=7.7, length 2D=4.0, half 1.5D=3.0, h=D/10
    wkb = roles["wake"][0]
    assert wkb["geometry_box"]["axial_range_m"] == [0.0, 4.0]
    _assert_close(wkb["evidence"]["anchor"]["start_point_m"][0], 7.7 + 1.0)
    _assert_close(wkb["geometry_box"]["center_m"][0], 7.7 + 1.0 + 2.0)
    _assert_close(wkb["geometry_box"]["transverse_half_extent_m"]["e1"], 3.0, rel=1e-12)
    _assert_close(wkb["geometry_box"]["transverse_half_extent_m"]["e2"], 3.0, rel=1e-12)
    _assert_close(wkb["target_cell_size"]["h_m"], 0.2)
    _assert_close(wkb["budget_estimate"]["uniform_fill_cells_order"], (4 * 6 * 6) / (0.2 ** 3))
    # Summary equals the sum of these overridden boxes.
    total = sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in r["boxes"])
    _assert_close(r["budget"]["nominal_cells_order"], total, rel=1e-10)
    assert r["withheld"] == [] and r["budget"]["budget_warning"] is None
    assert r["inputs"]["options"]["nose_window_D"] == 2.0
    assert r["inputs"]["options"]["allow_wake"] is True

    # Disable switches remove only their own boxes/suggestions.
    r = _check_advice(build(geo, flow="x", options={"allow_base": False}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "wake"]
    assert not any(w["role"] == "tail_base" for w in r["withheld"])
    r = _check_advice(build(geo, flow="x", options={"allow_tail_cone": False}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_base", "wake"]
    assert not any(w["role"] == "tail_cone" for w in r["withheld"])
    r = _check_advice(build(geo, flow="x", options={"allow_wake": False}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing", "tail_cone", "tail_base"]
    assert r["optional_hints"]["wake"]["status"] == "disabled_by_options"
    assert r["withheld"] == []
    r = _check_advice(build(geo, options={"allow_wake": False, "allow_base": False,
                                         "allow_tail_cone": False}))
    assert [b["role"] for b in r["boxes"]] == ["nose", "main_wing"]
    assert r["withheld"] == [] and r["budget"]["box_count"] == 2
    # include_midbody_boxes is the only switch that adds mid-body boxes.
    r = _check_advice(build(geo, flow="x", options={"include_midbody_boxes": True},
                            budget={"max_boxes": 10}))
    assert any(b["role"] == "mid_body" for b in r["boxes"])
    assert len(r["boxes"]) == 5 + len(_role_map(r)["mid_body"])


# ---------------------------------------------------------------------------
# 7. Hardening: extreme finite inputs, sanity bounds, explicit withheld reason
# ---------------------------------------------------------------------------
def test_extreme_finite_inputs_never_crash_and_respect_sanity_bounds():
    # Sanity-bound contract (also keep these available for downstream review).
    assert A.D_MIN_M == 1e-6 and A.D_MAX_M == 1e4
    assert A.MIN_TARGET_CELL_M == 1e-9 and A.MAX_TARGET_CELL_M == 1e5
    assert A.MAX_CELLS_ORDER_PER_BOX == 1e12
    assert A.MAX_BOXES_CAP == 200
    geo = _boattail()
    extremeD = 1e200

    def _still_honest(res, *, with_boxes_ok=False):
        _check_advice(res)
        _assert_plain_json(res)
        json.dumps(res, allow_nan=False)
        assert res["advisory_only"] is True and res["executable"] is False
        assert res["mesh_recipe"] is False and res["confirmed"] is False
        assert res["quality_validated"] is False
        assert res["status"] in (ADVISORY, WITHHELD)
        assert res["budget"]["within_limits"] is True
        assert res["budget"]["nominal_cells_order"] <= 1e12 * max(1, len(res["boxes"]))
        for b in res["boxes"]:
            assert A.MIN_TARGET_CELL_M <= b["target_cell_size"]["h_m"] <= A.MAX_TARGET_CELL_M
            assert b["budget_estimate"]["uniform_fill_cells_order"] <= A.MAX_CELLS_ORDER_PER_BOX
            assert b["executable"] is False and b["confirmed"] is False
        if not with_boxes_ok:
            assert res["status"] == WITHHELD and res["boxes"] == []
        return res

    # 1) Options whose numeric value is finite but outside sane recipe bounds.
    for label, opts in (
        ("nose_cell_divisor=1e308", {"nose_cell_divisor": 1e308}),
        ("nose_window_D=1e308", {"nose_window_D": 1e308}),
        ("nose_cell_divisor=1001", {"nose_cell_divisor": 1001.0}),
        ("nose_window_D=11", {"nose_window_D": 11.0}),
        ("max_cell_over_D=0.005", {"max_cell_over_D": 0.005}),
        ("lobe_half_angle_deg=999", {"lobe_half_angle_deg": 999.0}),
    ):
        res = _still_honest(build(geo, flow="x", options=opts))
        assert "Q_OPTIONS_INVALID" in _code_set(res["questions"]), label
        assert "Q_NO_CANDIDATE_REGIONS" in _code_set(res["questions"]), label
        assert res["budget"]["box_count"] == 0

    # 2) Geometry D out of the sanity range (both huge and tiny finite values).
    for Dval in (extremeD, 1e-200):
        g = _boattail()
        g["D_m"] = Dval
        res = _still_honest(build(g, flow="x"))
        assert "Q_D_OUT_OF_RANGE" in _code_set(res["questions"]), Dval
        assert res["reference"]["D_m"] is None
        assert res["reference"]["D_usable_for_scaling"] is False
        assert res["reference"]["D_auto_geometry_m"] is None
        assert any(w["code"] == "Q_NO_CANDIDATE_REGIONS" for w in res["withheld"])

    # 3) User D out of sanity range is rejected (not silently used/auto-fallback).
    for Dval in (extremeD, 1e-200):
        res = _still_honest(build(geo, flow="x", d_ref_m=Dval))
        assert "Q_D_OUT_OF_RANGE" in _code_set(res["questions"]), Dval
        assert res["reference"]["D_m"] is None
        assert res["reference"]["D_usable_for_scaling"] is False
        assert res["boxes"] == []
        res = _still_honest(build(geo, flow="x", user_declared={"D_m": Dval}))
        assert "Q_D_OUT_OF_RANGE" in _code_set(res["questions"]), Dval
        assert res["boxes"] == []

    # 4) Budget max_boxes sanity bounds: 201 rejected, 200 at boundary accepted.
    res = _still_honest(build(geo, flow="x", budget={"max_boxes": 201}))
    assert "Q_BUDGET_INVALID" in _code_set(res["questions"])
    assert res["budget"]["box_count"] == 0
    res = _check_advice(build(geo, budget={"max_boxes": 200}))
    assert res["status"] == ADVISORY and len(res["boxes"]) == 4
    assert res["budget"]["limits"]["max_boxes"] == 200
    assert res["budget"]["box_count"] == 4

    # 5) User boxes with extreme finite values are rejected item-wise; the
    # legal automatic advisory boxes survive; no absurd/massive box is emitted.
    base_box = {
        "role": "extreme_user_roi", "axial_range_m": [1.0, 2.0],
        "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 0.05,
    }
    auto_roles = ["nose", "main_wing", "tail_cone", "tail_base", "wake"]
    cases = [
        ("tiny target_cell_size_m=1e-200", {**base_box, "target_cell_size_m": 1e-200}, {"Q_USER_BOX_INVALID", "Q_BOX_SCALE_INVALID"}),
        ("tiny h_over_D=1e-200", {**{k: v for k, v in base_box.items() if k != "target_cell_size_m"}, "h_over_D": 1e-200}, {"Q_USER_BOX_INVALID", "Q_BOX_SCALE_INVALID"}),
        ("huge target_cell_size_m=1e200", {**base_box, "target_cell_size_m": 1e200}, {"Q_USER_BOX_INVALID", "Q_BOX_SCALE_INVALID"}),
        ("huge h_over_D=1e200", {**{k: v for k, v in base_box.items() if k != "target_cell_size_m"}, "h_over_D": 1e200}, {"Q_USER_BOX_INVALID", "Q_BOX_SCALE_INVALID"}),
        ("huge axial end=1e100", {**base_box, "axial_range_m": [1.0, 1e100]}, {"Q_USER_BOX_INVALID"}),
        ("huge half extent=1e100", {**base_box, "transverse_half_extent_m": [1e100, 0.2]}, {"Q_USER_BOX_INVALID"}),
        ("huge center=1e100", {**base_box, "transverse_center_m": [1e100, 0.0]}, {"Q_USER_BOX_INVALID"}),
        # Individually allowed values that together imply >1e12 uniform cells.
        ("massive uniform-fill cell estimate", {
            "role": "extreme_cells", "axial_range_m": [0.0, 1e6],
            "transverse_half_extent_m": [1e6, 1e6], "target_cell_size_m": 1e-9,
        }, {"Q_BOX_SCALE_INVALID"}),
    ]
    for label, bad_box, allowed_codes in cases:
        res = _still_honest(build(geo, flow="x",
                                  user_declared={"boxes": [bad_box]}),
                            with_boxes_ok=True)
        assert res["status"] == ADVISORY, label
        assert [b["role"] for b in res["boxes"]] == auto_roles, label
        assert all(b["source"] == "geometry_semantics" or b["source"] == "auto_inference"
                   for b in res["boxes"]), label
        rejected = [w for w in res["withheld"] if w["role"] == "user_box"]
        assert len(rejected) == 1, (label, res["withheld"])
        assert rejected[0]["feature_id"] == "user_box_0", label
        assert rejected[0]["code"] in allowed_codes, (label, rejected[0])
        assert any(q["code"] in allowed_codes and q["severity"] == "block"
                   for q in res["questions"]), label
        _assert_close(res["budget"]["nominal_cells_order"], 1458010.28, rel=1e-7, msg=label)
        assert all(b["budget_estimate"]["uniform_fill_cells_order"] <= A.MAX_CELLS_ORDER_PER_BOX
                   for b in res["boxes"]), label
        _check_advice(res)

    # The specifically reported tiny user-box case: no crash, no user box, only
    # normal-sized automatic boxes, honest advisory flags and JSON-safe output.
    res = _check_advice(build(geo, flow="x", user_declared={"boxes": [{
        "role": "tiny_h", "axial_range_m": [1.0, 2.0],
        "transverse_half_extent_m": [0.3, 0.2], "target_cell_size_m": 1e-200}]}))
    assert "tiny_h" not in _role_map(res)
    assert [b["role"] for b in res["boxes"]] == auto_roles
    assert any(w["code"] in ("Q_USER_BOX_INVALID", "Q_BOX_SCALE_INVALID")
               for w in res["withheld"])
    assert res["budget"]["within_limits"] is True and res["budget"]["budget_warning"] is None
    assert res["reference"]["D_m"] == 2.0 and res["reference"]["D_usable_for_scaling"] is True


def test_no_candidate_regions_withheld_carries_explicit_reason():
    # Valid D/axis but empty feature lists and no wake: no boxes may be invented,
    # and the withheld status must carry an explicit reason/question/needs_input.
    empty = _geo(segments=[], wings=[], body_span=None, L=8.0)
    res = _check_advice(build(empty, options={"allow_wake": False}))
    assert res["status"] == WITHHELD and res["boxes"] == []
    assert res["advisory_only"] is True and res["executable"] is False
    q = [x for x in res["questions"] if x["code"] == "Q_NO_CANDIDATE_REGIONS"]
    assert len(q) == 1 and q[0]["severity"] == "block"
    assert "no advisory boxes were generated" in q[0]["message"]
    w = [x for x in res["withheld"] if x["code"] == "Q_NO_CANDIDATE_REGIONS"]
    assert len(w) == 1 and w[0]["role"] == "none"
    assert isinstance(w[0]["reason"], str) and "no candidate advisory boxes" in w[0]["reason"]
    assert {"segments_or_wing_groups", "user_declared.boxes"} <= set(res["needs_input"])
    assert res["budget"]["box_count"] == 0 and res["budget"]["nominal_cells_order"] == 0.0
    assert res["budget"]["within_limits"] is True
    assert res["optional_hints"]["wake"]["status"] == "disabled_by_options"
    # Wake enabled but flow unknown: both the flow question and the no-candidate reason.
    res = _check_advice(build(empty))
    assert res["status"] == WITHHELD and res["boxes"] == []
    assert {"Q_WAKE_FLOW_REQUIRED", "Q_NO_CANDIDATE_REGIONS"} <= _code_set(res["questions"])
    assert {"Q_WAKE_FLOW_REQUIRED", "Q_NO_CANDIDATE_REGIONS"} <= _code_set(res["withheld"])
    assert {"flow_direction", "segments_or_wing_groups", "user_declared.boxes"} <= set(res["needs_input"])
    assert res["optional_hints"]["wake"]["status"] == "withheld"
    # Only unsupported feature kinds: item rejection plus explicit no-candidate reason.
    unsupported = _geo(segments=[_seg("propeller", 0.0, 1.0)], wings=[], L=8.0)
    res = _check_advice(build(unsupported, options={"allow_wake": False}))
    assert res["status"] == WITHHELD and res["boxes"] == []
    assert {"Q_SEGMENT_KIND_UNSUPPORTED", "Q_NO_CANDIDATE_REGIONS"} <= _code_set(res["withheld"])
    assert "Q_NO_CANDIDATE_REGIONS" in _code_set(res["questions"])
    assert "segments_or_wing_groups" in res["needs_input"]
    # Every other withheld branch must explain itself too (enforced globally by
    # _check_advice); spot-check max_boxes=0 which used to have no candidate reason.
    res = _check_advice(build(_boattail(), flow="x", budget={"max_boxes": 0}))
    assert res["status"] == WITHHELD and res["boxes"] == []
    assert "Q_BUDGET_MAX_BOXES" in _code_set(res["withheld"])
    assert "Q_NO_CANDIDATE_REGIONS" in _code_set(res["withheld"])
    assert "Q_NO_CANDIDATE_REGIONS" in _code_set(res["questions"])


# ---------------------------------------------------------------------------
# 8. Architecture / pure offline import
# ---------------------------------------------------------------------------
_ADVISORY_MODULE = "route_a_refinement_advice"
_ADVISORY_PATH_MARKERS = ("cfdautopipe/" + _ADVISORY_MODULE, "cfdautopipe\\" + _ADVISORY_MODULE)


def _static_str(node):
    """Best-effort static string value for literal imports / exec payloads."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _static_str(node.left), _static_str(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.JoinedStr):
        parts = [_static_str(v) for v in node.values]
        if all(part is not None for part in parts):
            return "".join(parts)
    if isinstance(node, ast.FormattedValue) and node.format_spec is None:
        return _static_str(node.value)
    return None


def _find_advisory_wiring(source, filename="<string>"):
    """Return real import / reference wiring to the advisory module.

    Plain manifest/file-path strings (e.g. a read-only hash inventory listing
    ``cfdautopipe/route_a_refinement_advice.py``) are intentionally NOT wiring:
    only AST import/from-import nodes, executable name/attribute references,
    dynamic import/exec/getattr calls and static exec/eval payloads count.
    """
    hits = []

    def add(node, kind, detail):
        hits.append((getattr(node, "lineno", 0), kind, detail))

    def scan(tree, depth):
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _ADVISORY_MODULE in alias.name.split("."):
                        add(node, "import", alias.name)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if _ADVISORY_MODULE in module.split("."):
                    add(node, "from-import", module)
                for alias in node.names:
                    if alias.name == _ADVISORY_MODULE or alias.name.startswith(_ADVISORY_MODULE + "."):
                        add(node, "from-import",
                            (module + "." if module else "") + alias.name)
            elif isinstance(node, ast.Name):
                if node.id == _ADVISORY_MODULE:
                    add(node, "name-reference", node.id)
            elif isinstance(node, ast.Attribute):
                if node.attr == _ADVISORY_MODULE:
                    add(node, "attribute-reference", node.attr)
            elif isinstance(node, ast.Call):
                fn = node.func
                fname = fn.id if isinstance(fn, ast.Name) else (
                    fn.attr if isinstance(fn, ast.Attribute) else None)
                call_args = list(node.args) + [kw.value for kw in node.keywords]
                static_args = [_static_str(arg) for arg in call_args]
                if fname in {"__import__", "import_module", "__import__",
                             "spec_from_file_location", "load_module"}:
                    for value in static_args:
                        if value is not None and (
                                _ADVISORY_MODULE in value
                                or any(marker in value for marker in _ADVISORY_PATH_MARKERS)):
                            add(node, "dynamic-import", f"{fname}({value!r})")
                elif fname == "getattr":
                    for value in static_args[1:2]:
                        if value is not None and (
                                value == _ADVISORY_MODULE
                                or value.endswith("." + _ADVISORY_MODULE)):
                            add(node, "dynamic-getattr", f"getattr(..., {value!r})")
                elif fname in {"exec", "eval"} and depth < 2:
                    for value in static_args:
                        if value is not None and (
                                "import" in value or _ADVISORY_MODULE in value):
                            try:
                                inner = ast.parse(value, filename=filename + ":static-exec")
                            except SyntaxError:
                                continue
                            scan(inner, depth + 1)

    tree = ast.parse(source, filename=filename)
    scan(tree, 0)
    # De-duplicate identical line/kind/detail hits while preserving source order.
    return sorted(set(hits), key=lambda item: (item[0], item[1], item[2]))


def test_architecture_offline_import_and_not_wired_to_b_chain():
    mod_path = ROOT / "cfdautopipe" / "route_a_refinement_advice.py"
    assert mod_path.is_file()
    src = mod_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(mod_path))
    allowed_roots = {"__future__", "hashlib", "json", "math", "numbers", "typing"}
    imported_roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                imported_roots.add(root)
                assert root in allowed_roots, alias.name
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import not allowed"
            root = (node.module or "").split(".")[0]
            imported_roots.add(root)
            assert root in allowed_roots, node.module
    assert "cfdautopipe" not in imported_roots
    assert not imported_roots & {"numpy", "scipy", "h5py", "pyvista", "ansys",
                                 "fluent", "pyfluent", "vtk", "matplotlib"}
    assert not imported_roots & {"os", "sys", "subprocess", "socket", "shutil",
                                 "tempfile", "pathlib", "urllib", "http", "requests"}
    forbidden_calls = {
        "open", "exec", "eval", "compile", "__import__", "input", "breakpoint",
        "system", "popen", "Popen", "run", "call", "check_output", "check_call",
        "remove", "unlink", "mkdir", "makedirs", "rmdir", "rename", "replace",
        "write", "writelines", "write_text", "write_bytes", "dump", "dumps_file",
        "urlopen", "socket", "connect", "create_connection",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name):
                assert fn.id not in forbidden_calls, f"forbidden call {fn.id} line {node.lineno}"
            elif isinstance(fn, ast.Attribute):
                assert fn.attr not in forbidden_calls, f"forbidden attr call {fn.attr} line {node.lineno}"
        if isinstance(node, ast.Attribute):
            # No dunder escape hatches; ordinary super().__init__ is harmless.
            if node.attr in {"__import__", "__builtins__", "__subclasses__",
                             "__globals__", "__code__", "__getattribute__",
                             "__dict__", "__loader__", "__spec__"}:
                raise AssertionError(f"dunder escape-hatch access line {node.lineno}: {node.attr}")
    sig = inspect.signature(build)
    params = list(sig.parameters.values())
    assert [p.name for p in params] == [
        "geometry_semantics", "user_declared", "d_ref_m", "flow", "budget", "options"]
    assert params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    for p in params[1:]:
        assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is None, p
    assert callable(A.build_refinement_advice)
    assert A.SCHEMA_VERSION == "route_a_refinement_advice/0.1"
    assert A.STATUS_ADVISORY == ADVISORY and A.STATUS_WITHHELD == WITHHELD
    assert A.DEFAULT_BUDGET == {
        "max_boxes": 6, "max_cells_estimate": None,
        "warn_cells_estimate": 1_500_000.0, "d_tolerance_rel": 0.25,
        "d_range_m": None,
    }
    for key in ("wing_box_mode", "include_midbody_boxes", "allow_wake",
                "allow_base", "allow_tail_cone", "slenderness_threshold",
                "midbody_chunk_max_D", "max_cell_over_D"):
        assert key in A.DEFAULT_OPTIONS, key
    assert A.DEFAULT_OPTIONS["wing_box_mode"] == "group"
    assert A.DEFAULT_OPTIONS["include_midbody_boxes"] is False
    assert A.DEFAULT_OPTIONS["allow_wake"] is True
    assert A.DEFAULT_OPTIONS["slenderness_threshold"] == 8.0
    assert A.DEFAULT_OPTIONS["midbody_chunk_max_D"] == 4.0
    assert A.DEFAULT_OPTIONS["max_cell_over_D"] == 0.125
    assert {"build_refinement_advice", "SCHEMA_VERSION",
            "DEFAULT_OPTIONS", "DEFAULT_BUDGET"} <= set(A.__all__)

    # Fresh interpreter: importing and using the module works even when all heavy
    # stacks and the rest of cfdautopipe are deliberately made unimportable.
    script = "\n".join([
        "import json, sys",
        "blocked = ('numpy','scipy','pyvista','h5py','ansys','ansys.fluent.core',",
        "           'fluent','pyfluent','vtk','matplotlib',",
        "           'cfdautopipe.geometry_semantics','cfdautopipe.solve',",
        "           'cfdautopipe.workbench_api','cfdautopipe.runner')",
        "for m in blocked:",
        "    sys.modules[m] = None",
        "import cfdautopipe.route_a_refinement_advice as A",
        "assert A.SCHEMA_VERSION == 'route_a_refinement_advice/0.1'",
        "g = {'D_m': 2.0, 'D_confidence': 'high', 'L_m': 7.7, 'body_span_m': [0.0, 7.7],",
        "     'axis': {'origin_m': [0, 0, 0], 'direction': [1, 0, 0], 'confidence': 'high'},",
        "     'segments': [{'name': 'nose', 'kind': 'nose', 'x_start': 0.0, 'x_end': 1.2,",
        "                   'source': 'auto', 'confidence': 'high'},",
        "                  {'name': 'base', 'kind': 'tail_base', 'x_start': 7.7, 'x_end': 7.7,",
        "                   'source': 'auto', 'confidence': 'high'}],",
        "     'wing_groups': []}",
        "r = A.build_refinement_advice(g, flow='x')",
        "assert r['status'] == 'advisory_hint_only_not_executable'",
        "assert [b['role'] for b in r['boxes']] == ['nose', 'tail_base', 'wake']",
        "assert r['executable'] is False and r['mesh_recipe'] is False",
        "json.dumps(r, allow_nan=False)",
        "for m in blocked:",
        "    if m in ('numpy','scipy','pyvista','h5py','ansys','fluent','pyfluent','vtk','matplotlib'):",
        "        assert sys.modules.get(m) is None, m",
        "print('offline-import-ok')",
    ])
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=30, env=env)
    assert proc.returncode == 0 and "offline-import-ok" in proc.stdout, (
        proc.returncode, proc.stdout, proc.stderr)

    # Positive/negative self-checks for the wiring detector: real imports and
    # dynamic loads MUST be caught, while manifest strings/paths/comments MUST NOT.
    positive_snippets = [
        "import cfdautopipe.route_a_refinement_advice\n",
        "import cfdautopipe.route_a_refinement_advice as adv\n",
        "from cfdautopipe.route_a_refinement_advice import build_refinement_advice\n",
        "from cfdautopipe import route_a_refinement_advice as adv\n",
        "from . import route_a_refinement_advice\n",
        "import importlib\nimportlib.import_module('cfdautopipe.route_a_refinement_advice')\n",
        "from importlib import import_module\nimport_module('.route_a_refinement_advice', package='cfdautopipe')\n",
        "__import__('cfdautopipe.route_a_refinement_advice')\n",
        "import importlib\nimportlib.import_module('cfdautopipe.' + 'route_a_refinement_advice')\n",
        "getattr(__import__('cfdautopipe'), 'route_a_refinement_advice')\n",
        "exec('import cfdautopipe.route_a_refinement_advice')\n",
        "import cfdautopipe\ncfdautopipe.route_a_refinement_advice.build_refinement_advice({})\n",
    ]
    for snippet in positive_snippets:
        hits = _find_advisory_wiring(snippet, "<wiring-positive>")
        assert hits, f"wiring detector missed real wiring sample: {snippet!r}"
    negative_snippets = [
        '"""Docs may mention import cfdautopipe.route_a_refinement_advice."""\n'
        '# from cfdautopipe import route_a_refinement_advice\n'
        'x = 1\n',
        'MODULE = "cfdautopipe/route_a_refinement_advice.py"\n',
        'route_a_offline_modules = _hash_group([\n'
        '    "cfdautopipe/geometry_semantics.py",\n'
        '    "cfdautopipe/route_a_refinement_advice.py",\n'
        '    "cfdautopipe/resources.py",\n'
        '])\n',
        'manifest = {"path": "cfdautopipe/route_a_refinement_advice.py",\n'
        '            "schema": "route_a_refinement_advice/0.1"}\n'
        'print("route_a_refinement_advice")\n',
        'import hashlib\nimport cfdautopipe.geometry_semantics as G\n'
        'hashlib.sha256(b"route_a_refinement_advice.py").hexdigest()\n',
    ]
    for snippet in negative_snippets:
        assert _find_advisory_wiring(snippet, "<wiring-negative>") == [], (
            f"wiring detector false-positive on manifest/comment sample: {snippet!r} -> "
            f"{_find_advisory_wiring(snippet, '<wiring-negative>')}")

    # The advisory module must not be wired into the B main chain / runner /
    # workbench API or scripts: AST-based read-only scan across production trees.
    # Manifest/path string lists (e.g. a read-only hash inventory) are allowed,
    # but any actual import/dynamic-import/name/attribute use is an offender.
    offenders = []
    scanned = []
    for base in (ROOT / "cfdautopipe", ROOT / "scripts"):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if p.resolve() == mod_path.resolve():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            try:
                hits = _find_advisory_wiring(text, str(p))
            except SyntaxError as exc:
                raise AssertionError(f"cannot parse production file for wiring scan: {p}: {exc}") from exc
            scanned.append(p)
            for lineno, kind, detail in hits:
                offenders.append(
                    f"{p.relative_to(ROOT)}:{lineno} [{kind}] {detail}")
    # Both trees are really covered (scripts are not blanket-exempted).
    assert any(p.is_relative_to(ROOT / "cfdautopipe") for p in scanned)
    assert any(p.is_relative_to(ROOT / "scripts") for p in scanned)
    assert offenders == [], f"advisory module wired into production code: {offenders}"


# ---------------------------------------------------------------------------
# 8. Real read-only fixtures (skipped gracefully when local data is absent)
# ---------------------------------------------------------------------------
def _file_fingerprint(path):
    st = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": h.hexdigest()}


def test_real_nasa_m1_wall_h5_read_only():
    """Optional real NASA TN D-839 M1 wall HDF5 fixture (read-only)."""
    candidates = [
        ROOT / "data" / "scratch" / "model_poc_round2_nasa_tn_d839" /
        "mesh_m1" / "tn_d839_model1_bw_m1.msh.h5",
        ROOT / "data_migrated" / "scratch" / "model_poc_round2_nasa_tn_d839" /
        "mesh_m1" / "tn_d839_model1_bw_m1.msh.h5",
    ]
    h5 = next((p for p in candidates if p.is_file()), None)
    if h5 is None:
        print("  skip NASA M1 wall HDF5 fixture (local file absent)")
        return
    try:
        import h5py  # noqa: F401
    except Exception:
        print("  skip NASA M1 wall HDF5 fixture (h5py unavailable)")
        return
    from cfdautopipe import geometry_semantics as G

    before = _file_fingerprint(h5)
    t0 = time.perf_counter()
    analyzed = G.analyze_file(h5, units="mm")
    g = analyzed["geometry_semantics"]
    # Independent geometry assertions (not copied from author's numbers).
    assert g["schema_version"] == "geometry_semantics/0.1"
    assert 0.0670 <= g["D_m"] <= 0.0686, g["D_m"]
    assert abs(g["D_m"] - 0.067803) < 0.0005, g["D_m"]  # author's 0.067803 m
    ratio = g["L_m"] / g["D_m"]
    assert 18.8 <= ratio <= 19.15, ratio  # author's 18.96
    assert g["layout_family"] == "main_wing_only"
    assert g["low_confidence"] is False and g["needs_confirmation"] is False
    assert g["unsupported"] is False and g["questions"] == []
    assert len(g["wing_groups"]) == 1
    w = g["wing_groups"][0]
    assert w["kind"] == "main_wing" and w["count"] == 4 and w["confidence"] == "high"
    tip = w["angle_or_span"]["tip_radius_m"]
    # The advice layer reports lobe angles rounded to 6 decimals; compare in that
    # reported precision (values come from the independently read geometry).
    angles = sorted(round(float(a) % 360.0, 6) for a in w["angle_or_span"]["lobe_angles_deg"])
    assert len(angles) == 4 and tip > g["D_m"] and w["source"] == "auto"
    seg_by_kind = {s["kind"]: s for s in g["segments"]}
    assert {"nose", "mid_body", "tail_base"} <= set(seg_by_kind)
    assert "tail_cone" not in seg_by_kind
    x_wing0, x_wing1 = w["x_range"]
    x_tail = seg_by_kind["tail_base"]["x_start"]
    body0, body1 = g["body_span_m"]
    D = g["D_m"]

    # Default, no flow: wake must be withheld with a question, 3 boxes remain.
    default = _check_advice(build(analyzed))
    assert default["status"] == ADVISORY and default["partial"] is True
    assert [b["role"] for b in default["boxes"]] == ["nose", "main_wing", "tail_base"]
    assert default["reference"]["D_m"] == D
    _assert_close(default["reference"]["L_over_D"], ratio, rel=1e-9)
    assert default["reference"]["slenderness"]["is_slender"] is True
    assert default["axial_partition"]["is_slender"] is True
    assert any(w0["role"] == "wake" and w0["code"] == "Q_WAKE_FLOW_REQUIRED"
               for w0 in default["withheld"])
    by_role = _role_map(default)
    # Independently recompute the advisory nominal from geometry + recipe:
    # nose = 3D * (2D)^2 / (D/30)^3 ; wing = ((x1-x0)+0.75D)*(2*(tip+0.25D))^2/(D/30)^3
    # tail_base = 0.5D * (1.3D)^2 / (D/24)^3
    nose_cells = (3 * D) * (2 * D) ** 2 / ((D / 30.0) ** 3)
    wing_cells = (x_wing1 - x_wing0 + 0.75 * D) * (2.0 * (tip + 0.25 * D)) ** 2 / ((D / 30.0) ** 3)
    base_cells = (0.5 * D) * (1.3 * D) ** 2 / ((D / 24.0) ** 3)
    wake_cells = (4 * D) * (2 * D) ** 2 / ((D / 20.0) ** 3)
    _assert_close(nose_cells, 324000.0, rel=1e-12)
    _assert_close(base_cells, 11681.28, rel=1e-10)
    _assert_close(wake_cells, 128000.0, rel=1e-12)
    expected_default = nose_cells + wing_cells + base_cells
    _assert_close(default["budget"]["nominal_cells_order"], expected_default, rel=1e-9)
    assert 4.0e6 < default["budget"]["nominal_cells_order"] < 4.3e6
    assert default["budget"]["budget_warning"] is not None
    assert default["budget"]["within_limits"] is True
    assert default["budget"]["max_boxes_trimmed"] is False
    # Exact recipe envelope checks.
    nose_b = by_role["nose"][0]
    _assert_close(nose_b["geometry_box"]["axial_range_m"][0], body0)
    _assert_close(nose_b["geometry_box"]["axial_range_m"][1], body0 + 3.0 * D)
    _assert_close(nose_b["geometry_box"]["transverse_half_extent_m"]["e1"], D)
    wing_b = by_role["main_wing"][0]
    _assert_close(wing_b["geometry_box"]["axial_range_m"][0], x_wing0 - 0.25 * D)
    _assert_close(wing_b["geometry_box"]["axial_range_m"][1], x_wing1 + 0.50 * D)
    _assert_close(wing_b["geometry_box"]["transverse_half_extent_m"]["e1"], tip + 0.25 * D)
    base_b = by_role["tail_base"][0]
    _assert_close(base_b["geometry_box"]["axial_range_m"][0], x_tail - 0.25 * D)
    _assert_close(base_b["geometry_box"]["axial_range_m"][1], x_tail + 0.25 * D)
    _assert_close(base_b["geometry_box"]["transverse_half_extent_m"]["e1"], 0.65 * D)
    for role, h_div in (("nose", 30.0), ("main_wing", 30.0), ("tail_base", 24.0)):
        b = by_role[role][0]
        assert b["source"] == "geometry_semantics" and b["confidence"] == "high"
        _assert_close(b["target_cell_size"]["h_m"], D / h_div, rel=1e-9)

    # Flow aligned with the body axis: wake box added; total ~4.17M (order of magnitude).
    axis_dir = g["axis"]["direction"]
    with_flow = _check_advice(build(analyzed, flow=list(axis_dir)))
    assert [b["role"] for b in with_flow["boxes"]] == [
        "nose", "main_wing", "tail_base", "wake"]
    _assert_close(with_flow["budget"]["nominal_cells_order"],
                  expected_default + wake_cells, rel=1e-9)
    assert 4.15e6 < with_flow["budget"]["nominal_cells_order"] < 4.20e6  # author: ~4.17M
    assert with_flow["budget"]["budget_warning"] is not None
    assert "not a measured count or guarantee" in with_flow["budget"]["budget_warning"]
    wake_b = _role_map(with_flow)["wake"][0]
    assert wake_b["frame"] == "flow_axis" and wake_b["confidence"] == "medium"
    _assert_close(wake_b["target_cell_size"]["h_m"], D / 20.0, rel=1e-9)
    assert wake_b["geometry_box"]["axial_range_m"] == [0.0, 4.0 * D]
    _assert_close(wake_b["geometry_box"]["length_D"]["axial"], 4.0, rel=1e-9)
    start = wake_b["evidence"]["anchor"]["start_point_m"]
    # start = tail point (body end along axis) + 0.06D along flow.
    origin = g["axis"]["origin_m"]
    tail_point = [origin[i] + body1 * axis_dir[i] for i in range(3)]
    _assert_vec_close(start, [tail_point[i] + 0.06 * D * axis_dir[i] for i in range(3)],
                      rel=1e-7, abs_tol=1e-8)
    _assert_close(wake_b["evidence"]["anchor"]["body_tail_axial_m"], body1)
    assert with_flow["reference"]["flow"]["status"] == "known"
    assert with_flow["reference"]["slenderness"]["is_slender"] is True

    # Lobes + wake: 4 wing boxes (one per detected angle) at h=D/27, with cap room.
    lobes = _check_advice(build(analyzed, flow=list(axis_dir),
                                options={"wing_box_mode": "lobes"},
                                budget={"max_boxes": 10}))
    roles = [b["role"] for b in lobes["boxes"]]
    assert roles.count("main_wing") == 4
    assert roles.count("nose") == 1 and roles.count("tail_base") == 1 and roles.count("wake") == 1
    lobe_boxes = _role_map(lobes)["main_wing"]
    assert [b["evidence"]["lobe_angle_deg"] for b in lobe_boxes] == angles
    for b in lobe_boxes:
        assert b["frame"] == "body_axis"
        _assert_close(b["target_cell_size"]["h_m"], D / 27.0, rel=1e-9)
        _assert_close(b["target_cell_size"]["h_over_D"], 1.0 / 27.0, rel=1e-8)
        _assert_close(b["geometry_box"]["axial_range_m"][0], x_wing0 - 0.25 * D, rel=1e-9)
        _assert_close(b["geometry_box"]["axial_range_m"][1], x_wing1 + 0.50 * D, rel=1e-9)
        assert b["subrole"] == "outer_wing_lobe"
    _assert_close(lobes["budget"]["nominal_cells_order"],
                  sum(b["budget_estimate"]["uniform_fill_cells_order"] for b in lobes["boxes"]),
                  rel=1e-10)
    assert lobes["withheld"] == []
    assert lobes["status"] == ADVISORY

    after = _file_fingerprint(h5)
    assert before == after, "read-only NASA fixture changed during analysis"
    print(f"    NASA M1 read-only: D={D:.9f} m L/D={ratio:.4f} default_nominal="
          f"{default['budget']['nominal_cells_order']:.1f} with_flow_nominal="
          f"{with_flow['budget']['nominal_cells_order']:.1f}")


def test_real_ansr_sb_stl_read_only():
    """Optional real ANSR SB STL fixture (read-only, mm STL)."""
    candidates = [
        ROOT / "aero_opt_plugin" / "cases" / "ansr_sb.stl",
        ROOT / "data" / "runs" / "ansr" / "ansr_sb.stl",
    ]
    stl = next((p for p in candidates if p.is_file()), None)
    if stl is None:
        print("  skip ANSR SB STL fixture (local file absent)")
        return
    from cfdautopipe import geometry_semantics as G

    before = _file_fingerprint(stl)
    expected_default = 324000.0 + 11681.28
    summary = {}
    # STL has no unit metadata.  The *same* file can be read by geometry_semantics
    # with either caller-declared unit; the advice layer must pass D_m through
    # unchanged, flag that units are unconfirmed, and not rescale anything.
    # Neither D value below is asserted as a physical truth.
    unit_expectations = {"mm": 0.0009998927922738542, "m": 0.9998927922738542}
    for declared_unit, expected_D in unit_expectations.items():
        analyzed = G.analyze_file(stl, units=declared_unit)
        g = analyzed["geometry_semantics"]
        D = g["D_m"]
        ratio = g["L_m"] / D
        assert D == pytestless_approx(expected_D, 1e-12), (declared_unit, D)
        assert 6.9 <= ratio <= 7.1, (declared_unit, ratio)
        assert abs(ratio - 7.0016) < 0.02, (declared_unit, ratio)
        assert g["layout_family"] == "body_only"
        assert g["wing_groups"] == []
        assert g["low_confidence"] is False and g["needs_confirmation"] is False
        assert g["unsupported"] is False and g["questions"] == []
        kinds = [s["kind"] for s in g["segments"]]
        assert "nose" in kinds and "mid_body" in kinds and "tail_base" in kinds
        assert "tail_cone" not in kinds
        body_end = g["body_span_m"][1]

        default = _check_advice(build(analyzed))
        assert default["status"] == ADVISORY and default["partial"] is True
        assert [b["role"] for b in default["boxes"]] == ["nose", "tail_base"]
        assert default["reference"]["slenderness"]["is_slender"] is False  # L/D ~7.0 < 8
        assert default["reference"]["L_over_D"] == pytestless_approx(ratio, 1e-9)
        # D comes straight from upstream semantics (no hidden 1000x rescale).
        assert default["reference"]["D_m"] == D
        assert default["reference"]["D_auto_geometry_m"] == D
        assert default["reference"]["D_source"] == "geometry_semantics"
        note = default["reference"]["D_units_note"]
        assert "caller-declared input units" in note and "not re-verified" in note
        assert any("unit" in lim.lower() and "confirm" in lim.lower()
                   for lim in default["limitations"])
        assert any(w0["role"] == "wake" and w0["code"] == "Q_WAKE_FLOW_REQUIRED"
                   for w0 in default["withheld"])
        by_role = _role_map(default)
        _assert_close(by_role["nose"][0]["geometry_box"]["axial_range_m"][0], g["body_span_m"][0])
        _assert_close(by_role["nose"][0]["geometry_box"]["axial_range_m"][1], g["body_span_m"][0] + 3 * D)
        _assert_close(by_role["tail_base"][0]["geometry_box"]["axial_range_m"][0], body_end - 0.25 * D)
        _assert_close(by_role["tail_base"][0]["geometry_box"]["axial_range_m"][1], body_end + 0.25 * D)
        body_start = g["body_span_m"][0]
        _assert_vec_close(by_role["nose"][0]["geometry_box"]["axial_range_D"],
                          [body_start / D, body_start / D + 3.0], rel=1e-7, abs_tol=1e-6)
        _assert_close(by_role["nose"][0]["target_cell_size"]["h_m"], D / 30.0, rel=1e-9)
        _assert_close(by_role["tail_base"][0]["target_cell_size"]["h_m"], D / 24.0, rel=1e-9)
        _assert_close(by_role["nose"][0]["target_cell_size"]["h_over_D"], 1.0 / 30.0, rel=1e-8)
        # Dimensionless uniform-fill cell estimate is invariant to declared units.
        _assert_close(default["budget"]["nominal_cells_order"], expected_default, rel=1e-9)
        assert default["budget"]["budget_warning"] is None
        assert default["budget"]["within_limits"] is True
        assert default["axial_partition"]["is_slender"] is False
        assert default["axial_partition"]["chunks"] and all(
            c["covered_by_advisory_box"] is True for c in default["axial_partition"]["chunks"]
            if c["kind"] in ("nose", "tail_base"))

        axis_dir = g["axis"]["direction"]
        with_flow = _check_advice(build(analyzed, flow=list(axis_dir)))
        assert [b["role"] for b in with_flow["boxes"]] == ["nose", "tail_base", "wake"]
        _assert_close(with_flow["budget"]["nominal_cells_order"], expected_default + 128000.0, rel=1e-9)
        assert with_flow["budget"]["budget_warning"] is None
        wake_b = _role_map(with_flow)["wake"][0]
        assert wake_b["frame"] == "flow_axis" and wake_b["confidence"] == "medium"
        _assert_close(wake_b["target_cell_size"]["h_m"], D / 20.0, rel=1e-9)
        _assert_vec_close(wake_b["geometry_box"]["axial_range_m"], [0.0, 4.0 * D], rel=1e-8, abs_tol=1e-12)
        _assert_vec_close(wake_b["geometry_box"]["axial_range_D"], [0.0, 4.0], rel=1e-7)
        _assert_close(wake_b["evidence"]["anchor"]["body_tail_axial_m"], g["body_span_m"][1])
        assert with_flow["reference"]["flow"]["status"] == "known"
        # No wings: lobes option is harmless and changes nothing except options echo.
        lobes = _check_advice(build(analyzed, flow=list(axis_dir),
                                    options={"wing_box_mode": "lobes"},
                                    budget={"max_boxes": 10}))
        assert [b["role"] for b in lobes["boxes"]] == ["nose", "tail_base", "wake"]
        assert lobes["withheld"] == []
        assert lobes["status"] == ADVISORY
        _assert_close(lobes["budget"]["nominal_cells_order"], expected_default + 128000.0, rel=1e-9)
        summary[declared_unit] = (D, ratio, default["budget"]["nominal_cells_order"],
                                  with_flow["budget"]["nominal_cells_order"])
        after = _file_fingerprint(stl)
        assert before == after, "read-only ANSR STL fixture changed during analysis"
    # Same file, same dimensionless geometry; only the declared input unit changes.
    _assert_close(summary["m"][0] / summary["mm"][0], 1000.0, rel=1e-9)
    assert summary["mm"][1] == pytestless_approx(summary["m"][1], 1e-12)
    assert summary["mm"][2] == pytestless_approx(324000.0 + 11681.28, 1e-9)
    assert summary["m"][2] == pytestless_approx(324000.0 + 11681.28, 1e-9)
    print(f"    ANSR SB read-only: units=mm D={summary['mm'][0]:.9f} m; units=m "
          f"D={summary['m'][0]:.9f} m (unit-needs-confirmation); L/D={summary['mm'][1]:.4f}; "
          f"nominal(mm)={summary['mm'][2]:.1f} + wake={summary['mm'][3]:.1f}")


# ---------------------------------------------------------------------------
# Standalone runner (scripts/run_all_tests.py executes this file directly)
# ---------------------------------------------------------------------------
def _run_all():
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    failed = []
    t_all = time.perf_counter()
    for name, fn in fns:
        t0 = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            failed.append((name, exc))
            print(f"  FAIL {name} ({time.perf_counter() - t0:.2f}s): "
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
        else:
            print(f"  ok   {name} ({time.perf_counter() - t0:.2f}s)")
    elapsed = time.perf_counter() - t_all
    print(f"\nroute-A refinement advice tests: {len(fns) - len(failed)}/{len(fns)} passed, "
          f"failed={len(failed)}, elapsed={elapsed:.2f}s")
    if failed:
        print("failed tests: " + ", ".join(n for n, _ in failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
