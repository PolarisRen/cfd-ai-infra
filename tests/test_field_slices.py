"""Offline tests for default 2D/3D field slices (results.field_slices).

No Fluent is launched; a PyFluent-shaped fake session provides plane-surface
creation, surface geometry (bounds / face centroids) and scalar field data.
Run:
    python tests/test_field_slices.py
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import field_slices as FS  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import run_progress as RP  # noqa: E402
from cfdautopipe import tools as T  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
import cfdautopipe.service.solve as S  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.errors import ConfigError  # noqa: E402
from cfdautopipe.run_lifecycle import field_slices_driver_name, run_lifecycle  # noqa: E402


# ---------------------------------------------------------------------------
# PyFluent-shaped fakes
# ---------------------------------------------------------------------------
class _PlaneChild:
    def __init__(self, name):
        self.name = name
        self.method = None
        self.x = 0.0
        self.y = 0.0
        self.z = 0.0
        self.bounded = True


class _PlaneSurfaces:
    def __init__(self):
        self._objs = {}
        self.created = []

    def get_object_names(self):
        return list(self._objs)

    def create(self, name):
        if name in self._objs:
            raise RuntimeError("already exists")
        self._objs[name] = _PlaneChild(name)
        self.created.append(name)
        return name

    def __getitem__(self, name):
        return self._objs[name]


class _SurfaceData:
    def __init__(self, *, vertices=None, face_centroids=None):
        self.vertices = vertices
        self.face_centroids = face_centroids


class _FakeFieldData:
    """Returns geometry/scalars for plane surfaces derived from domain bounds."""

    def __init__(self, sess):
        self.sess = sess
        self.calls = []
        self.fail_scalars = False
        self.fail_bounds = False
        self.scalar_arrays_override = {}
        self.require_node_mode_fields = set()

    def surfaces(self):
        return ["inlet", "outlet", "wall", "interior:fluid"]

    # ---- geometry helpers ------------------------------------------------
    def _axis_of(self, child):
        return {"yz-plane": 0, "zx-plane": 1, "xy-plane": 2}.get(child.method)

    def _plane_coords(self, sname):
        if sname.lower().startswith("interior"):
            # 2D full-fluid interior surface: a regular mesh spanning the domain.
            nu, nv = 48, 20
            dom = self.sess.domain
            coords = []
            for j in range(nv):
                for i in range(nu):
                    x = dom["x"][0] + (i + 0.5) / nu * (dom["x"][1] - dom["x"][0])
                    y = dom["y"][0] + (j + 0.5) / nv * (dom["y"][1] - dom["y"][0])
                    coords.append([x, y, 0.0])
            return coords
        child = self.sess.plane_surfaces._objs.get(sname)
        if child is None:
            raise KeyError(sname)
        axis = self._axis_of(child)
        if axis is None:
            raise RuntimeError(f"plane surface {sname!r} has no valid method")
        nu, nv = (40, 24) if self.sess.dimension == "3d" else (48, 20)
        dom = self.sess.domain
        bounds = {0: dom["x"], 1: dom["y"], 2: dom["z"]}
        others = [a for a in (0, 1, 2) if a != axis]
        if self.sess.dimension == "2d":
            others = [0, 1]
        iu, iv = others
        lo_u, hi_u = bounds[iu]
        lo_v, hi_v = bounds[iv]
        coords = []
        for j in range(nv):
            for i in range(nu):
                p = [0.0, 0.0, 0.0]
                p[iu] = lo_u + (i + 0.5) / nu * (hi_u - lo_u)
                p[iv] = lo_v + (j + 0.5) / nv * (hi_v - lo_v)
                p[axis] = float(getattr(child, "xyz"[axis]))
                coords.append(p)
        return coords

    def _scalar_values(self, field_name, sname):
        if field_name in self.require_node_mode_fields:
            raise RuntimeError(f"{field_name} needs nodal fallback")
        if sname.lower().startswith("interior"):
            pos = 0.0
        else:
            child = self.sess.plane_surfaces._objs[sname]
            pos = float(getattr(child, "xyz"[self._axis_of(child)]))
        if self.sess.dimension == "2d" and field_name in ("z-velocity", "vorticity-x", "vorticity-y"):
            raise KeyError(f"{field_name} not available in 2d")
        coords = self._plane_coords(sname)
        out = []
        for x, y, z in coords:
            if field_name == "pressure":
                val = 100.0 + 2.5 * x - 1.5 * y + 0.25 * z + 0.1 * pos
            elif field_name == "x-velocity":
                val = 1.0 + 0.2 * x + 0.05 * y
            elif field_name == "y-velocity":
                val = -0.1 + 0.03 * z
            elif field_name == "z-velocity":
                val = 0.02 * y
            elif field_name == "velocity-magnitude":
                zc = 0.0 if self.sess.dimension == "2d" else (0.02 * y)
                val = math.sqrt((1.0 + 0.2 * x + 0.05 * y) ** 2 + (-0.1 + 0.03 * z) ** 2 + zc ** 2)
            elif field_name == "vorticity-mag":
                val = 0.5 + 0.01 * abs(x)
            else:
                raise KeyError(f"scalar field {field_name!r} unavailable")
            out.append(float(val))
        return out

    def get_field_data(self, req):
        cls = type(req).__name__
        surfaces = list(getattr(req, "surfaces", []))
        self.calls.append((cls, surfaces, getattr(req, "field_name", None),
                           getattr(req, "node_value", None)))
        if cls == "SurfaceFieldDataRequest":
            dtypes = [str(getattr(d, "value", d)) for d in getattr(req, "data_types", [])]
            if "vertices" in dtypes:
                if self.fail_bounds and all(not s.startswith("cfa_s_") for s in surfaces):
                    raise RuntimeError("surface geometry unavailable")
                out = {}
                for s in surfaces:
                    dom = self.sess.domain
                    verts = []
                    for x in dom["x"]:
                        for y in dom["y"]:
                            for z in ([0.0] if self.sess.dimension == "2d" else dom["z"]):
                                verts.append([x, y, z])
                    out[s] = _SurfaceData(vertices=verts)
                return out
            if "centroid" in dtypes:
                out = {}
                for s in surfaces:
                    out[s] = _SurfaceData(face_centroids=self._plane_coords(s))
                return out
            raise RuntimeError(f"unsupported surface data request {dtypes!r}")
        if cls == "ScalarFieldDataRequest":
            if self.fail_scalars:
                raise RuntimeError("scalar field service unavailable")
            fname = getattr(req, "field_name", None)
            node_value = bool(getattr(req, "node_value", True))
            out = {}
            for s in surfaces:
                coords = self._plane_coords(s)
                if node_value and fname in self.sess.node_only_fields:
                    out[s] = self._scalar_values(fname, s)
                    continue
                if s in self.scalar_arrays_override:
                    out[s] = self.scalar_arrays_override[s]
                elif fname in self.require_node_mode_fields:
                    if not node_value:
                        raise RuntimeError(f"{fname} faces mismatch")
                    out[s] = self._scalar_values(fname, s)
                else:
                    out[s] = self._scalar_values(fname, s)
            return out
        raise RuntimeError(f"unsupported field data request {cls}")


class _FakeSession:
    def __init__(self, dimension="2d"):
        self.dimension = dimension
        self.domain = {"x": [-1.0, 4.0], "y": [-2.0, 2.0], "z": [0.0, 0.0] if dimension == "2d" else [-1.0, 1.0]}
        self.plane_surfaces = _PlaneSurfaces()
        self.fields = SimpleNamespace(field_data=_FakeFieldData(self))
        self.settings = SimpleNamespace(results=SimpleNamespace(
            surfaces=SimpleNamespace(plane_surface=self.plane_surfaces)))
        self.node_only_fields = set()


# ---------------------------------------------------------------------------
# 1. Config normalization/defaults
# ---------------------------------------------------------------------------
def test_config_defaults_2d_1_plane_3d_3_planes():
    c2 = FS.normalize_slice_config(None, dimension="2d")
    assert c2 == {"enabled": True, "variables": ["velocity-magnitude", "pressure"],
                  "max_grid": 96, "center": None, "planes": None}, c2
    assert FS.slice_policy_name(c2, "2d") == "default_2d_single_xy"
    c3 = FS.normalize_slice_config({}, dimension="3d")
    assert c3["enabled"] is True and c3["variables"] == ["velocity-magnitude", "pressure"]
    assert FS.slice_policy_name(c3, "3d") == "default_3d_three_orthogonal"
    assert FS.normalize_slice_config({"enabled": False})["enabled"] is False
    # aliases / order / override
    ov = FS.normalize_slice_config({
        "enabled": True, "variables": ["speed", "pressure", "speed"], "max_grid": 32,
        "center": [1.0, 2.0, 0.0],
        "planes": [{"id": "wake_x", "axis": "x", "position": 1.5},
                   {"axis": "y", "position": None}],
    }, dimension="3d")
    assert ov["variables"] == ["velocity-magnitude", "pressure"]
    assert ov["max_grid"] == 32 and ov["center"] == [1.0, 2.0, 0.0]
    assert ov["planes"][0] == {"id": "wake_x", "axis": "x", "position": 1.5}
    assert ov["planes"][1]["axis"] == "y" and ov["planes"][1]["position"] is None
    assert FS.slice_policy_name(ov, "3d") == "custom_planes"
    # plane aliases
    pa = FS.normalize_slice_config({"planes": [{"axis": "yz"}, {"axis": "zx-plane"}, {"axis": "xy"}]},
                                   dimension="3d")
    assert [p["axis"] for p in pa["planes"]] == ["x", "y", "z"]
    assert len({p["id"] for p in pa["planes"]}) == 3
    # 2D custom plane must be an XY plane (normal z)
    p2 = FS.normalize_slice_config({"planes": [{"id": "full_xy", "axis": "z", "position": 0.0}]},
                                   dimension="2d")
    assert p2["planes"][0] == {"id": "full_xy", "axis": "z", "position": 0.0}
    bad = [
        ({"bogus": 1}, "unknown key"),
        ({"enabled": "yes"}, "true or false"),
        ({"variables": "pressure"}, "list"),
        ({"variables": ["entropy"]}, "unsupported variable"),
        ({"variables": []}, "at least one variable"),
        ({"max_grid": 97}, "between 8 and 96"),
        ({"max_grid": 7}, "between 8 and 96"),
        ({"max_grid": True}, "integer"),
        ({"center": [0, 0]}, "center"),
        ({"center": [0, 0, 1.0]}, "z must be 0"),  # 2d below
        ({"planes": []}, "at least one plane"),
        ({"planes": [{"axis": "w"}]}, "axis"),
        ({"planes": [{"axis": "x"}]}, "axis must be z"),
        ({"planes": [{"axis": "z", "position": 0.5}]}, "position must be 0"),
        ({"planes": [{"id": "a", "axis": "z"}, {"id": "a", "axis": "z"}]}, "duplicate"),
        ({"planes": [{"axis": "z", "bogus": 1}]}, "unknown key"),
        ({"planes": [{"axis": "z", "position": "x"}]}, "finite number"),
    ]
    for raw, needle in bad:
        dim = "2d" if "z must be 0" in needle or "axis must be z" in needle or "position must be 0" in needle or "duplicate" in needle else "3d"
        try:
            FS.normalize_slice_config(raw, dimension=dim)
        except ValueError as exc:
            assert needle in str(exc), (raw, needle, str(exc))
        else:
            raise AssertionError(f"expected ValueError for {raw!r}")
    # 2D rejects non-XY variables/planes
    for raw in ({"variables": ["z-velocity"]}, {"planes": [{"axis": "x"}]}):
        try:
            FS.normalize_slice_config(raw, dimension="2d")
        except ValueError:
            pass
        else:
            raise AssertionError(f"2d should reject {raw!r}")


def test_simulation_config_integrates_field_slices_defaults_and_errors():
    base = {"name": "slice_cfg", "dimension": "2d", "case_file": "case.cas.h5"}
    cfg = SimulationConfig.from_dict(base)
    assert cfg.results.field_slices["enabled"] is True
    assert cfg.results.field_slices["variables"] == ["velocity-magnitude", "pressure"]
    assert cfg.results.field_slices["planes"] is None
    cfg3 = SimulationConfig.from_dict({"name": "s3", "dimension": "3d"})
    assert cfg3.results.field_slices["max_grid"] == 96
    off = SimulationConfig.from_dict({"name": "off", "results": {"field_slices": {"enabled": False}}})
    assert off.results.field_slices["enabled"] is False
    ov = SimulationConfig.from_dict({"name": "ov", "dimension": "3d", "results": {
        "field_slices": {"variables": ["pressure"], "max_grid": 40, "center": [1, 2, 3],
                         "planes": [{"id": "wake", "axis": "x", "position": 2.0}]}}})
    assert ov.results.field_slices["variables"] == ["pressure"]
    assert ov.results.field_slices["planes"][0]["id"] == "wake"
    for bad in ({"max_grid": 200}, {"bogus": True}, {"variables": ["nope"]},
                {"planes": [{"axis": "q"}]}):
        try:
            SimulationConfig.from_dict({"name": "bad", "results": {"field_slices": bad}})
        except ConfigError:
            pass
        else:
            raise AssertionError(f"expected ConfigError for {bad!r}")


# ---------------------------------------------------------------------------
# 2. Sampling defaults (fake live session)
# ---------------------------------------------------------------------------
def test_2d_default_samples_one_xy_plane_with_velocity_and_pressure():
    sess = _FakeSession("2d")
    doc = FS.sample_field_slices(sess, dimension="2d", max_grid=24, step=3, time_s=0.15)
    assert doc["schema"] == FS.FIELD_SLICES_SCHEMA
    assert doc["policy"] == "default_2d_single_xy"
    assert doc["status"] == "sampled", doc.get("errors")
    assert doc["center_source"] == "fluent_surface_bounds"
    assert doc["center"] == [1.5, 0.0, 0.0]
    assert doc["surface_unit"] == "m"
    assert doc["variables"] == ["velocity-magnitude", "pressure"]
    assert doc["units"] == {"velocity-magnitude": "m/s", "pressure": "Pa"}
    assert doc["step"] == 3 and doc["time_s"] == 0.15
    assert len(doc["slices"]) == 1
    sl = doc["slices"][0]
    assert sl["id"] == "xy_plane" and sl["axis"] == "z" and sl["plane"] == "xy"
    assert sl["normal"] == [0.0, 0.0, 1.0] and sl["position"] == 0.0
    assert sl["axes"] == {"u": "x", "v": "y", "normal": "z"}
    assert sl["unit"] == "m" and sl["status"] == "ok"
    assert 4 <= sl["nx"] <= 24 and 4 <= sl["ny"] <= 24
    assert sl["nx"] > sl["ny"]  # aspect preserved (x span 5 m > y span 4 m)
    assert sl["grid"]["layout"].startswith("values[j][i]")
    assert len(sl["grid"]["u"]) == sl["nx"] and len(sl["grid"]["v"]) == sl["ny"]
    assert -1.0 < sl["bounds"]["u"][0] < sl["bounds"]["u"][1] < 4.0
    assert -2.0 < sl["bounds"]["v"][0] < sl["bounds"]["v"][1] < 2.0
    for var in ("velocity-magnitude", "pressure"):
        vi = sl["variables"][var]
        assert vi["available"] is True and vi["values"]
        assert len(vi["values"]) == sl["ny"] and len(vi["values"][0]) == sl["nx"]
        flat = [v for row in vi["values"] for v in row if v is not None]
        # Values are real bin means bounded by raw sample min/max (never
        # interpolated); a sparse bin stays null rather than being filled.
        assert 0 < len(flat) <= sl["ny"] * sl["nx"]
        assert vi["min"] <= min(flat) + 1e-9 and max(flat) <= vi["max"] + 1e-9
        assert math.isfinite(vi["mean"])
        assert vi["sample_count"] == 48 * 20
        # no zero fabrication: expected pressure is far from zero
        if var == "pressure":
            assert vi["min"] > 90
    # Fluent 2025 R1 solver does not allow plane-surface creation in 2D; the
    # solver's own interior surface is sampled as the full 2D field instead.
    assert sess.plane_surfaces.created == []
    assert sl["surface"] == "interior:fluid"
    assert sl["surface_kind"] == "interior_surface"
    assert sl["sampling_source"].endswith("interior_surface")
    assert doc["errors"] == []


def test_3d_default_samples_three_orthogonal_midplanes_through_domain_center():
    sess = _FakeSession("3d")
    doc = FS.sample_field_slices(sess, dimension="3d", max_grid=20, step=5, time_s=0.5)
    assert doc["status"] == "sampled", doc.get("errors")
    assert doc["policy"] == "default_3d_three_orthogonal"
    assert doc["center_source"] == "fluent_surface_bounds"
    assert doc["center"] == [1.5, 0.0, 0.0]
    assert [s["id"] for s in doc["slices"]] == ["x_mid", "y_mid", "z_mid"]
    expected = {
        "x_mid": ("x", [1.0, 0.0, 0.0], "yz", "y", "z", 1.5),
        "y_mid": ("y", [0.0, 1.0, 0.0], "zx", "x", "z", 0.0),
        "z_mid": ("z", [0.0, 0.0, 1.0], "xy", "x", "y", 0.0),
    }
    for sl in doc["slices"]:
        ax, normal, plane, u, v, pos = expected[sl["id"]]
        assert sl["axis"] == ax and sl["normal"] == normal and sl["plane"] == plane
        assert sl["axes"] == {"u": u, "v": v, "normal": ax}
        assert sl["position"] == pos
        assert sl["status"] == "ok" and sl["reason"] is None
        assert sl["nx"] <= 20 and sl["ny"] <= 20
        assert set(sl["variables"]) == {"velocity-magnitude", "pressure"}
        assert all(vi["available"] for vi in sl["variables"].values())
        assert 4 <= sl["nx"] <= 20 and 4 <= sl["ny"] <= 20
    # positions of the actual created surfaces match the domain center
    objs = sess.plane_surfaces._objs
    assert objs["cfa_s_x_mid"].method == "yz-plane" and objs["cfa_s_x_mid"].x == 1.5
    assert objs["cfa_s_y_mid"].method == "zx-plane" and objs["cfa_s_y_mid"].y == 0.0
    assert objs["cfa_s_z_mid"].method == "xy-plane" and objs["cfa_s_z_mid"].z == 0.0


def test_override_planes_variables_center_and_disable():
    sess = _FakeSession("3d")
    cfg = FS.normalize_slice_config({
        "variables": ["pressure"], "max_grid": 16, "center": [1.0, 1.5, 0.5],
        "planes": [{"id": "wake_x", "axis": "x", "position": 2.0},
                   {"id": "mid_y", "axis": "y"}],
    }, dimension="3d")
    doc = FS.sample_field_slices(sess, dimension="3d", variables=cfg["variables"],
                                 max_grid=cfg["max_grid"], center=cfg["center"],
                                 planes=cfg["planes"])
    assert doc["policy"] == "custom_planes" and doc["status"] == "sampled"
    assert doc["center_source"] == "config" and doc["center"] == [1.0, 1.5, 0.5]
    assert [s["id"] for s in doc["slices"]] == ["wake_x", "mid_y"]
    assert doc["slices"][0]["position"] == 2.0
    assert doc["slices"][1]["position"] == 1.5  # omitted -> center y
    assert list(doc["slices"][0]["variables"]) == ["pressure"]
    assert "velocity-magnitude" not in doc["slices"][0]["variables"]

    # center override lets auto planes work even when bounds reading fails
    s2 = _FakeSession("3d")
    s2.fields.field_data.fail_bounds = True
    doc2 = FS.sample_field_slices(s2, dimension="3d", max_grid=12, center=[1.5, 0.0, 0.0])
    assert doc2["center_source"] == "config" and doc2["status"] == "sampled"
    assert [s["id"] for s in doc2["slices"]] == ["x_mid", "y_mid", "z_mid"]
    assert len(doc2["slices"]) == 3

    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        calls = []
        cfg_obj = SimpleNamespace(name="off_case", dimension="3d", output_dir=str(out),
                                  results=SimpleNamespace(field_slices={"enabled": False}))
        rec = FS.FieldSliceRecorder(cfg_obj, out, sampler=lambda *a, **k: calls.append(1) or {})
        assert rec.enabled is False
        assert rec.capture(object()) is None and calls == []
        assert not (out / "off_case_field_slices.json").exists()
        summary = rec.public_summary()
        assert summary["status"] == "disabled" and summary["available"] is False
        assert summary["slices"] == []


# ---------------------------------------------------------------------------
# 3. Fail-closed behavior
# ---------------------------------------------------------------------------
def test_fail_closed_scalar_bounds_and_sampler_failures():
    # Scalar service down: slices remain metadata-only unavailable, no zeros.
    s = _FakeSession("2d")
    s.fields.field_data.fail_scalars = True
    doc = FS.sample_field_slices(s, dimension="2d", max_grid=16)
    assert doc["status"] == "unavailable"
    sl = doc["slices"][0]
    assert sl["status"] == "unavailable" and sl["reason"]
    assert sl["nx"] and sl["ny"]  # geometry was real; values are explicit nulls
    for var in ("velocity-magnitude", "pressure"):
        vi = sl["variables"][var]
        assert vi["available"] is False and vi["values"] is None
        assert vi["min"] is None and vi["max"] is None and vi["mean"] is None
        assert vi["binned_count"] == 0 and vi["reason"]
    assert doc["errors"] and all("error" in e for e in doc["errors"])
    summary = FS.slices_public_summary(doc)
    assert summary["available"] is False and summary["status"] == "unavailable"
    assert all(v["available"] is False and "values" not in v
               for v in summary["slices"][0]["variables"].values())
    assert all(v.get("png") is None for v in summary["slices"][0]["variables"].values())

    # Bounds unreadable and no configured center: cannot invent a plane center.
    s2 = _FakeSession("3d")
    s2.fields.field_data.fail_bounds = True
    doc2 = FS.sample_field_slices(s2, dimension="3d")
    assert doc2["status"] == "unavailable" and doc2["slices"] == []
    assert doc2["center"] is None and doc2["center_source"] is None
    assert any(e.get("stage") == "domain_bounds" for e in doc2["errors"])
    assert s2.plane_surfaces.created == []
    assert FS.slices_public_summary(doc2)["available"] is False

    # Injected sampler raises: recorder writes explicit unavailable doc, no raise.
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        def boom(sess, config, **kwargs):
            raise RuntimeError("solver field service disconnected")
        cfg = SimpleNamespace(name="fail_case", dimension="3d", output_dir=str(out),
                              results=SimpleNamespace(field_slices=None))
        rec = FS.FieldSliceRecorder(cfg, out, sampler=boom)
        doc3 = rec.capture(object(), step=2, time_s=0.1)
        assert doc3["status"] == "unavailable"
        assert "solver field service disconnected" in doc3["errors"][0]["error"]
        p = out / "fail_case_field_slices.json"
        assert p.is_file() and json.loads(p.read_text(encoding="utf-8"))["errors"]
        summary = rec.public_summary()
        assert summary["available"] is False and summary["status"] == "unavailable"
        assert summary["artifact"]["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
        assert summary["artifact"]["file"] == "fail_case_field_slices.json"


def test_partial_variable_and_node_fallback_are_explicit():
    # One requested variable fails while another succeeds -> partial, null for failed.
    s = _FakeSession("2d")
    orig = s.fields.field_data._scalar_values
    def flaky(field_name, sname):
        if field_name == "pressure":
            raise RuntimeError("pressure field unavailable")
        return orig(field_name, sname)
    # Magnitude direct read should fall back to components; pressure fails hard.
    orig_get = s.fields.field_data.get_field_data
    def patched(req):
        if type(req).__name__ == "ScalarFieldDataRequest":
            fname = getattr(req, "field_name", None)
            sname = list(req.surfaces)[0]
            if fname == "velocity-magnitude":
                raise RuntimeError("velocity-magnitude scalar missing")
            if fname == "pressure":
                raise RuntimeError("pressure field unavailable")
            coords = s.fields.field_data._plane_coords(sname)
            out = []
            for x, y, z in coords:
                if fname == "x-velocity":
                    out.append(1.0 + 0.2 * x + 0.05 * y)
                elif fname == "y-velocity":
                    out.append(-0.1 + 0.03 * z)
                else:
                    raise KeyError(fname)
            return {sname: out}
        return orig_get(req)
    s.fields.field_data.get_field_data = patched
    doc = FS.sample_field_slices(s, dimension="2d", max_grid=16)
    sl = doc["slices"][0]
    assert doc["status"] == "partial" and sl["status"] == "partial"
    vm = sl["variables"]["velocity-magnitude"]
    pr = sl["variables"]["pressure"]
    assert vm["available"] is True and vm["values"] is not None
    # Derived magnitude from real x/y velocity components (no z in 2D).
    row0 = [v for v in vm["values"][0] if v is not None]
    assert row0 and all(v > 0.5 for v in row0)
    assert pr["available"] is False and pr["values"] is None and pr["min"] is None
    assert "pressure" in (sl.get("reason") or "")
    summary = FS.slices_public_summary(doc)
    assert summary["status"] == "partial" and summary["available"] is True
    assert summary["slices"][0]["variables"]["pressure"]["available"] is False


# ---------------------------------------------------------------------------
# 4. Recorder artifact + PNG hash + public summary
# ---------------------------------------------------------------------------
def test_recorder_writes_grid_artifact_and_png_hashes_and_compact_summary():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        cfg = SimpleNamespace(name="slice_case", dimension="3d", output_dir=str(out),
                              results=SimpleNamespace(field_slices={"max_grid": 16}))
        rec = FS.FieldSliceRecorder(cfg, out, sampler=None)
        sess = _FakeSession("3d")
        # sample_field_slices through the recorder uses its own default sampler:
        rec._sampler = lambda s, c, **kw: FS.sample_field_slices(
            s, dimension="3d", variables=c["variables"], max_grid=c["max_grid"], **kw)
        doc = rec.capture(sess, step=4, time_s=0.2)
        assert doc["status"] == "sampled" and len(doc["slices"]) == 3
        p = out / "slice_case_field_slices.json"
        assert p.is_file()
        on_disk = json.loads(p.read_text(encoding="utf-8"))
        assert len(on_disk["slices"]) == 3
        for sl in on_disk["slices"]:
            for var, vi in sl["variables"].items():
                assert vi["available"] is True
                assert isinstance(vi["values"], list) and len(vi["values"]) == sl["ny"]
                assert len(vi["values"][0]) == sl["nx"]
                png = vi["png"]
                assert isinstance(png, dict) and png["file"].startswith("field_slices/")
                fp = out / png["file"]
                assert fp.is_file() and fp.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                raw = fp.read_bytes()
                assert png["sha256"] == hashlib.sha256(raw).hexdigest()
                assert png["bytes"] == len(raw)
                assert png["bytes"] < FS.MAX_PNG_BYTES
        assert len(list((out / "field_slices").glob("*.png"))) == 6
        assert not list(out.glob("*.tmp"))
        summary = rec.public_summary()
        assert summary["available"] is True and summary["status"] == "sampled"
        assert summary["artifact"]["file"] == "slice_case_field_slices.json"
        assert summary["artifact"]["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
        assert summary["center"] == [1.5, 0.0, 0.0]
        assert summary["center_source"] == "fluent_surface_bounds"
        assert len(summary["slices"]) == 3
        blob = json.dumps(summary, ensure_ascii=False)
        assert '"values"' not in blob and '"grid"' not in blob
        assert "field_slices/slice_case_" in blob and str(out) not in blob
        assert len(blob.encode("utf-8")) < 12000
        for sl in summary["slices"]:
            assert sl["nx"] == 16 and sl["ny"] <= 16
            for var, vi in sl["variables"].items():
                assert set(vi) >= {"unit", "available", "min", "max", "mean",
                                   "sample_count", "binned_count", "png"}
                assert vi["png"]["file"].startswith("field_slices/")
                assert "url" not in vi["png"]  # API URL is assigned only when copied


# ---------------------------------------------------------------------------
# 5. Progress event -> job metrics -> API detail / PNG endpoint
# ---------------------------------------------------------------------------
def test_job_metrics_and_png_endpoint_expose_latest_summary_not_grids():
    old_env = os.environ.get("CFDAUTOPIPE_JOB_STORE_DIR")
    old_root = W._central_data_root
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        out = tmp / "out"
        store_dir = tmp / "store"
        os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = str(store_dir)
        try:
            cfg = SimpleNamespace(
                name="slice_job", dimension="2d", output_dir=str(out),
                case_file="", fluid=SimpleNamespace(time="steady"),
                solve=SimpleNamespace(max_iterations=5),
                results=SimpleNamespace(watch=None, field_slices={"max_grid": 16}))
            prog = RP.GenericRunProgress(cfg, started_at=JP.now_local().isoformat(), t0_mono=time.monotonic())
            assert prog.writer is not None
            job_id = prog.job_id
            rec = FS.FieldSliceRecorder(cfg, out)
            sess = _FakeSession("2d")
            doc = rec.capture(sess, step=1, time_s=0.05)
            assert doc["status"] == "sampled"
            summary = rec.public_summary()
            result = {"success": True, "converged": False, "field_slices": summary}
            prog.finalize(result)
            assert prog.writer is not None
            # job detail projection (same function the HTTP API uses)
            store = JP.JobStore(store_dir=store_dir, data_root=tmp)
            det = store.get_job(job_id)
            assert det.get("ok") is True, det
            metrics = det["job"]["metrics"]
            assert "field_slices" in metrics
            fs = metrics["field_slices"]
            assert fs["available"] is True and fs["status"] == "sampled"
            assert fs["updated_at"] and fs["center"] == [1.5, 0.0, 0.0]
            assert fs["variables"] == ["velocity-magnitude", "pressure"]
            assert len(fs["slices"]) == 1
            sl = fs["slices"][0]
            assert sl["id"] == "xy_plane" and sl["status"] == "ok"
            assert sl["nx"] == 16 and sl["ny"] <= 16
            assert set(sl["variables"]) == {"velocity-magnitude", "pressure"}
            for var, vi in sl["variables"].items():
                assert vi["available"] is True and math.isfinite(vi["min"])
                assert vi["png"]["url"].startswith(f"/api/jobs/{job_id}/field_slices/")
                assert vi["png"]["url"].endswith(".png")
                assert "values" not in vi and "grid" not in vi
            blob = json.dumps(fs, ensure_ascii=False)
            assert '"values"' not in blob and '"grid"' not in blob
            assert str(tmp) not in blob
            # unchanged legacy point-probe metrics stay present
            assert metrics["fields"]["available"] is False
            # PNG copied into job store and served through the helper
            url = sl["variables"]["pressure"]["png"]["url"]
            fname = url.rsplit("/", 1)[-1]
            got = W.job_field_slice_png(job_id, fname, data_root=tmp)
            assert got["ok"] is True, got
            png_bytes = got["bytes"]
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            assert hashlib.sha256(png_bytes).hexdigest() == sl["variables"]["pressure"]["png"]["sha256"]
            # traversal / bad names are rejected
            for bad in ("../job_meta.json", "x/../../job_meta.json", "bad.txt",
                        "..%2Fjob_meta.json", "missing.png", ""):
                res = W.job_field_slice_png(job_id, bad, data_root=tmp)
                assert res["ok"] is False and res["http_status"] == 404, (bad, res)
            assert W.job_field_slice_png("../../etc", fname, data_root=tmp)["ok"] is False
            # real HTTP GET on the bridge endpoint
            W._central_data_root = lambda *a, **k: tmp
            srv = W.make_server("127.0.0.1", 0)
            import threading
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            try:
                port = srv.server_address[1]
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}{url}", timeout=5) as resp:
                    assert resp.status == 200
                    assert resp.headers.get("Content-Type") == "image/png"
                    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
                    assert resp.read() == png_bytes
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/jobs/{job_id}", timeout=5) as resp:
                    detail = json.loads(resp.read().decode("utf-8"))
                    assert detail["job"]["metrics"]["field_slices"]["available"] is True
                try:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/jobs/{job_id}/field_slices/nope.png", timeout=5)
                except urllib.error.HTTPError as exc:
                    assert exc.code == 404
                else:
                    raise AssertionError("missing slice PNG should 404")
            finally:
                srv.shutdown(); srv.server_close(); th.join(timeout=2)
        finally:
            W._central_data_root = old_root
            if old_env is None:
                os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            else:
                os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = old_env


def test_old_jobs_without_slices_are_not_fabricated():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        writer = JP.ProgressWriter(store_dir=str(tmp / "store"), job_id="legacy_job",
                                   meta={"job_id": "legacy_job", "study_id": "s",
                                         "status": "running", "started_at": "2026-01-01T00:00:00+08:00"})
        writer.job_created(status="running", ts="2026-01-01T00:00:00+08:00")
        writer.job_finished("completed", ts="2026-01-01T00:00:05+08:00")
        det = JP.JobStore(store_dir=str(tmp / "store"), data_root=tmp).get_job("legacy_job")
        fs = det["job"]["metrics"]["field_slices"]
        assert fs["available"] is False and fs["status"] == "not_sampled"
        assert fs["slices"] == [] and fs["reason"] == "no_field_slices_event"
        # forged event without slices or with bogus status must not claim fields
        forged = JP._clean_slice_summary({"status": "sampled", "available": True,
                                          "slices": [{"id": "x", "status": "ok"}], "extra": "x"})
        assert forged["status"] == "unavailable" and forged["available"] is False
        assert forged["slices"][0]["status"] == "unavailable"
        assert "extra" not in forged
        clean = JP._clean_slice_summary({"status": "sampled", "available": True,
                                         "variables": {"p": {"values": [[1, 2]]}}})
        assert clean.get("available") is False and clean.get("slices") == []
        clean2 = JP._clean_slice_summary({"status": "sampled", "available": True,
                                          "slices": [{"id": "x_plane", "status": "ok",
                                                      "variables": {"pressure": {
                                                          "available": True, "values": [[1, 2]],
                                                          "grid": [1, 2], "min": 1.0, "max": 2.0,
                                                          "png": {"file": "../../job_meta.json",
                                                                  "url": "http://evil/x.png"}}}}]})
        assert clean2["slices"][0]["variables"]["pressure"].get("values") is None
        assert "grid" not in clean2["slices"][0]["variables"]["pressure"]
        assert "png" not in clean2["slices"][0]["variables"]["pressure"]


# ---------------------------------------------------------------------------
# 6. Fluent runner auto-trigger (run_fluent_plan) + RunLifecycle adapter
# ---------------------------------------------------------------------------
class _Transcript:
    def __init__(self):
        self.cb = None

    def register_callback(self, cb):
        self.cb = cb
        return 1

    def start(self):
        pass

    def stop(self):
        pass

    def unregister_callback(self, cb):
        if self.cb is cb:
            self.cb = None


class _RunnerSession(_FakeSession):
    def __init__(self, dimension="2d"):
        super().__init__(dimension)
        self.transcript = _Transcript()
        self.settings.solution = SimpleNamespace(
            run_calculation=SimpleNamespace(
                transient_controls=SimpleNamespace(max_iter_per_time_step=20)))


class _Patches:
    def __init__(self, patches):
        self._patches = patches

    def __enter__(self):
        for p in self._patches:
            p.__enter__()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.__exit__(*exc)
        return False


def _runner_cfg(out_dir, mesh, *, field_slices=None):
    data = {
        "name": "runner_slice_case", "dimension": "2d", "output_dir": str(out_dir),
        "case_file": str(mesh), "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": "transient", "density": 1.0, "viscosity": 0.01,
                  "energy": False, "operating_pressure": 0.0},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet", "magnitude": 1.0,
                      "direction": [1.0, 0.0, 0.0]},
            "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "wall": {"type": "wall", "no_slip": True}}},
        "solve": {"max_iterations": 2, "parallel": 1, "transient_time_step": 0.05},
        "results": {"forces": ["wall"], "force_zone_ids": [1],
                    "reference": {"velocity": 1.0, "density": 1.0, "area": 1.0,
                                  "length": 1.0, "lift_axis": "y", "drag_axis": "x"},
                    "field_slices": {"max_grid": 16} if field_slices is None else field_slices},
        "report": {"auto": False, "format": "md"},
    }
    return SimulationConfig.from_dict(data)


def test_run_fluent_plan_auto_samples_default_slices():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        out_dir = data_root / "runs" / "runner" / "run1"
        mesh = out_dir.parent / "mesh" / "case_mesh.msh.h5"
        mesh.parent.mkdir(parents=True)
        mesh.write_bytes(b"fake-mesh-not-fluent")
        cfg = _runner_cfg(out_dir, mesh)
        sess = _RunnerSession("2d")
        calls = {"iterate": 0}
        forces = {"CL": 0.1, "CD": 1.0, "forces_complete": True,
                  "zones": ["wall"], "flow_direction": [1.0, 0.0],
                  "net_total": [1.0, 0.0, 0.0], "net_pressure": [0.5, 0.0, 0.0],
                  "net_viscous": [0.5, 0.0, 0.0]}

        def fake_apply_plan(sess_arg, plan, pause_event=None, on_step=None, **kwargs):
            results = []
            for st in plan:
                tool = st.get("tool")
                data = ({"CL": 0.1, "CD": 1.0, "forces_complete": True,
                         "net_total": [1.0, 0.0, 0.0]} if tool == "report_forces"
                        else f"{tool}-ok")
                res = {"ok": True, "data": data}
                results.append({"step": st, **res})
                if on_step is not None:
                    on_step(st, res)
            return results

        def fake_iterate(sess_arg, n, stall_timeout=None, time_steps=None, **kwargs):
            calls["iterate"] += 1
            k = calls["iterate"]
            return {"ok": True, "data": {
                "n": int(n),
                "residuals": {"continuity": [0.1 / (k + j) for j in range(int(n))]},
                "flow_time_s": round(k * 0.05, 6), "time_step": k,
                "residual_source": "transcript", "converged": False,
                "diverged": False, "timeout": False, "errored": False}}

        patches = [
            mock.patch.object(T, "apply_plan", fake_apply_plan),
            mock.patch.object(T, "iterate", fake_iterate),
            mock.patch.object(S, "launch_fluent", lambda *a, **k: sess),
            mock.patch.object(S, "_extract_forces", lambda *a, **k: dict(forces)),
            mock.patch.object(S, "_extract_moments", lambda *a, **k: None),
            mock.patch.object(S, "_extract_yplus", lambda *a, **k: None),
            mock.patch.object(S, "_export_contours", lambda *a, **k: []),
            mock.patch.object(S, "_write_residual_meta", lambda *a, **k: None),
            mock.patch("cfdautopipe.viz_utils.export_ensight_and_convert_vtp",
                       lambda *a, **k: {"ok": False, "reason": "unit"}),
            mock.patch("cfdautopipe.run_snapshot.write_run_snapshot",
                       lambda *a, **k: Path(str(a[0].output_dir)) / "unit_snapshot.json"),
            mock.patch("cfdautopipe.procguard.GUARD.close", lambda *a, **k: None),
            mock.patch("cfdautopipe.memory.record_run", lambda *a, **k: None),
        ]
        old_env = os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
        try:
            env = {"CFDAUTOPIPE_DATA_ROOT": str(data_root)}
            with mock.patch.dict(os.environ, env, clear=False):
                with _Patches(patches):
                    res = S.run_fluent_plan(cfg, approval=__import__("cfdautopipe.run_approval", fromlist=["create_approval"]).create_approval(cfg, approved_by="unit-test", source="user_conversation"))
            assert res["success"] is True, res
            assert calls["iterate"] == 2
            fs = res.get("field_slices")
            assert isinstance(fs, dict) and fs["status"] == "sampled", fs
            assert fs["available"] is True and fs["dimension"] == "2d"
            assert [s["id"] for s in fs["slices"]] == ["xy_plane"]
            assert fs["step"] == 2 and abs(fs["time_s"] - 0.1) < 1e-9
            doc_path = out_dir / "runner_slice_case_field_slices.json"
            assert doc_path.is_file()
            assert str(doc_path) in (res.get("files") or [])
            doc = json.loads(doc_path.read_text(encoding="utf-8"))
            assert doc["status"] == "sampled" and len(doc["slices"]) == 1
            pngs = [str(p) for p in (out_dir / "field_slices").glob("*.png")]
            assert len(pngs) == 2 and all(p in (res.get("files") or []) for p in pngs)
            job_ids = [p.name for p in (data_root / "job_progress").iterdir() if p.is_dir()]
            assert len(job_ids) == 1, job_ids
            old_root = W._central_data_root
            W._central_data_root = lambda *a, **k: data_root
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    det = W.jobs_detail(job_ids[0])
            finally:
                W._central_data_root = old_root
            assert det["ok"] is True
            mfs = det["job"]["metrics"]["field_slices"]
            assert mfs["available"] is True and mfs["status"] == "sampled"
            assert mfs["slices"][0]["variables"]["pressure"]["png"]["url"].startswith(
                f"/api/jobs/{job_ids[0]}/field_slices/")
        finally:
            if old_env is not None:
                os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = old_env


def _life_cfg(*, dimension="2d", solver="fluent", field_slices=None,
              parametric=None):
    data = {
        "name": "life_slice_case", "dimension": dimension, "solver": solver,
        "output_dir": ".", "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": "steady", "energy": False, "operating_pressure": 0.0},
        "boundary": {"boundaries": {}},
        "solve": {"max_iterations": 2, "parallel": 1},
        "results": {"field_slices": {} if field_slices is None else field_slices},
        "report": {"auto": False, "format": "md"},
    }
    if parametric is not None:
        data["geometry"]["parametric"] = parametric
    return SimulationConfig.from_dict(data)


def _start_lifecycle(td, cfg, project="slice_life"):
    data_root = td / "data"
    store = td / "store"
    old_env = os.environ.get("CFDAUTOPIPE_JOB_STORE_DIR")
    os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = str(store)
    run = run_lifecycle(
        cfg, project=project, project_root=td / "projects", data_root=data_root,
        job_store_dir=store, registry_path=td / "results_db.json",
        register_memory=False, attach_log=False, heartbeat_interval_s=0.2,
        poll_interval_s=0.05, auto_sync_force_history=False)
    return run, data_root, store, old_env


def _restore_store_env(old_env):
    if old_env is None:
        os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
    else:
        os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = old_env


def test_lifecycle_fluent_capture_attaches_slices_and_api_metrics():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cfg = _life_cfg(dimension="2d", field_slices={"max_grid": 16})
        run, data_root, store, old_env = _start_lifecycle(tmp, cfg, "slice_fluent")
        try:
            run.start()
            summary = run.capture_field_slices(_FakeSession("2d"), step=2, time_s=0.1)
            assert summary["status"] == "sampled" and summary["available"] is True
            assert [s["id"] for s in summary["slices"]] == ["xy_plane"]
            final = run.succeed({"success": True, "converged": False,
                                 "iterations": 2, "message": "unit"})
            fs = final["field_slices"]
            assert fs["status"] == "sampled" and fs["available"] is True
            assert fs["driver"] == "fluent" and fs["step"] == 2
            files = final["files"]
            doc_path = run.run_dir / "life_slice_case_field_slices.json"
            assert doc_path.is_file() and str(doc_path) in files
            pngs = sorted((run.run_dir / "field_slices").glob("*.png"))
            assert len(pngs) == 2 and all(str(p) in files for p in pngs)
            det = JP.JobStore(store_dir=store, data_root=data_root).get_job(run.job_id)
            assert det["ok"] is True
            mfs = det["job"]["metrics"]["field_slices"]
            assert mfs["available"] is True and mfs["status"] == "sampled"
            assert mfs["driver"] == "fluent"
            sl = mfs["slices"][0]
            assert sl["id"] == "xy_plane" and sl["status"] == "ok"
            for var, vi in sl["variables"].items():
                assert vi["available"] is True and math.isfinite(vi["min"])
                url = vi["png"]["url"]
                assert url.startswith(f"/api/jobs/{run.job_id}/field_slices/")
                fname = url.rsplit("/", 1)[-1]
                got = W.job_field_slice_png(run.job_id, fname, data_root=data_root)
                assert got["ok"] is True and got["bytes"].startswith(b"\x89PNG\r\n\x1a\n")
                assert got["sha256"] == vi["png"]["sha256"]
            assert '"values"' not in json.dumps(mfs) and '"grid"' not in json.dumps(mfs)
            saved = json.loads((run.run_dir / "result.json").read_text(encoding="utf-8"))
            assert saved["field_slices"]["status"] == "sampled"
        finally:
            _restore_store_env(old_env)


def test_lifecycle_fluent_without_capture_reports_not_sampled():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        run, data_root, store, old_env = _start_lifecycle(
            tmp, _life_cfg(dimension="2d"), "slice_fluent_nosample")
        try:
            run.start()
            final = run.succeed({"success": True, "converged": False, "message": "unit"})
            fs = final["field_slices"]
            assert fs["available"] is False and fs["status"] == "not_sampled"
            assert fs["reason"] == "runner_did_not_capture_field_slices"
            assert fs["driver"] == "fluent" and fs["supported"] is True
            assert fs["slices"] == [] and fs["policy"] == "not_sampled"
            assert all(not str(f).endswith("_field_slices.json")
                       and not str(f).endswith(".png") for f in final["files"])
            assert not (run.run_dir / "field_slices").exists()
            det = JP.JobStore(store_dir=store, data_root=data_root).get_job(run.job_id)
            mfs = det["job"]["metrics"]["field_slices"]
            assert mfs["available"] is False and mfs["status"] == "not_sampled"
            assert mfs["reason"] == "runner_did_not_capture_field_slices"
            assert mfs["driver"] == "fluent" and mfs["supported"] is True
            assert mfs["slices"] == []
            assert not (store / run.job_id / "field_slices").exists()
            saved = json.loads((run.run_dir / "result.json").read_text(encoding="utf-8"))
            assert saved["field_slices"]["status"] == "not_sampled"
        finally:
            _restore_store_env(old_env)


def test_lifecycle_starccm_reports_unsupported_not_sampled_without_fake_png():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cfg = _life_cfg(dimension="3d", solver="starccm",
                        parametric={"starccm_driver": "generic"})
        run, data_root, store, old_env = _start_lifecycle(
            tmp, cfg, "slice_star_generic")
        try:
            run.start()
            final = run.succeed({"success": True, "converged": False, "message": "unit"})
            fs = final["field_slices"]
            assert fs["available"] is False and fs["status"] == "not_sampled"
            assert fs["driver"] == "starccm_generic"
            assert fs["reason"] == "unsupported_starccm_field_slices"
            assert fs["supported"] is False and fs["slices"] == []
            assert not any("field_slices" in str(f) or str(f).endswith(".png")
                           for f in final["files"])
            det = JP.JobStore(store_dir=store, data_root=data_root).get_job(run.job_id)
            mfs = det["job"]["metrics"]["field_slices"]
            assert mfs["available"] is False and mfs["status"] == "not_sampled"
            assert mfs["driver"] == "starccm_generic"
            assert mfs["reason"] == "unsupported_starccm_field_slices"
            assert mfs["supported"] is False and mfs["slices"] == []
            blob = json.dumps(mfs, ensure_ascii=False)
            assert "png" not in blob and "/field_slices/" not in blob
            assert not (run.run_dir / "field_slices").exists()
            assert not (store / run.job_id / "field_slices").exists()
            saved = json.loads((run.run_dir / "result.json").read_text(encoding="utf-8"))
            assert saved["field_slices"]["reason"] == "unsupported_starccm_field_slices"
        finally:
            _restore_store_env(old_env)


def test_solver_driver_name_and_not_sampled_summary_contract():
    star_generic = SimpleNamespace(
        solver="starccm", dimension="3d",
        geometry=SimpleNamespace(parametric={"starccm_driver": "generic"}))
    star_sphere = SimpleNamespace(
        solver="starccm", dimension="3d",
        geometry=SimpleNamespace(parametric={"starccm_template": "sphere_external",
                                             "builtin": True}))
    star_other = SimpleNamespace(
        solver="starccm", dimension="3d",
        geometry=SimpleNamespace(parametric={}))
    fluent = SimpleNamespace(
        solver="fluent", dimension="2d",
        geometry=SimpleNamespace(parametric={}))
    assert FS.solver_driver_name(star_generic) == "starccm"
    assert field_slices_driver_name(star_generic) == "starccm_generic"
    assert field_slices_driver_name(star_sphere) == "starccm_sphere"
    assert field_slices_driver_name(star_other) == "starccm"
    assert field_slices_driver_name(fluent) == "fluent"
    s = FS.not_sampled_summary("starccm_generic", "unsupported_starccm_field_slices",
                               dimension="3d", supported=False)
    assert s["status"] == "not_sampled" and s["available"] is False
    assert s["supported"] is False and s["slices"] == [] and "png" not in s
    clean = JP._clean_slice_summary(s)
    assert clean["status"] == "not_sampled" and clean["available"] is False
    assert clean["driver"] == "starccm_generic" and clean["supported"] is False
    assert clean["reason"] == "unsupported_starccm_field_slices"
    assert clean["slices"] == []


def test_vof_water_volume_fraction_variable_aliases():
    from cfdautopipe import field_watch as FW

    cfg = FS.normalize_slice_config(
        {"variables": ["water-vof", "phase-2-vof", "pressure"]}, dimension="2d")
    assert cfg["variables"] == ["water-volume-fraction", "pressure"]
    watch = FW.normalize_watch_config(
        {"enabled": True, "probes": [{"name": "p", "x": 0.0, "y": 0.0}],
         "variables": ["water-vof"]},
        dimension="2d", time_model="transient")
    assert watch["variables"] == ["water-volume-fraction"]
    assert FW.WATCH_VARIABLES["water-volume-fraction"]["fields"] == ["phase-2-vof"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all field-slices tests passed ({len(fns)})")
