"""Offline tests for live flow-field probes (results.watch).

No Fluent is launched, no real job store or historical data is touched (only
temporary directories + injected fake PyFluent-shaped sessions).  Run:
    python tests/test_field_watch_live.py
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import field_watch as FW  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import run_progress as RP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.errors import ConfigError  # noqa: E402
import cfdautopipe.service.solve as S  # noqa: E402
import cfdautopipe.tools as T  # noqa: E402

CLIENT = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
SRC = CLIENT.read_text(encoding="utf-8")
NODE = shutil.which("node")


# ---------------------------------------------------------------------------
# Fake PyFluent-shaped objects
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


class _FakePointChild:
    def __init__(self, name):
        self.name = name
        self.point = None


class _FakePointSurfaces:
    """Mirrors settings.results.surfaces.point_surface (create + __setitem__)."""

    def __init__(self, *, mode="create"):
        self.mode = mode
        self.created = []
        self._objs = {}

    def get_object_names(self):
        return list(self._objs)

    def create(self, name):
        if self.mode == "mapping":
            raise AttributeError("create unavailable; use mapping API")
        if name in self._objs:
            raise RuntimeError("already exists")
        self._objs[name] = _FakePointChild(name)
        self.created.append(name)
        return name

    def __getitem__(self, name):
        return self._objs[name]

    def __setitem__(self, name, value):
        if name not in self._objs:
            self._objs[name] = _FakePointChild(name)
            self.created.append(name)
        for key, val in value.items():
            setattr(self._objs[name], key, val)


class _FakeFieldData:
    """Mirrors sess.fields.field_data.get_field_data(ScalarFieldDataRequest)."""

    def __init__(self):
        self.values = {}   # field_name -> {surface_name: array/list}
        self.calls = []

    def get_field_data(self, req):
        fname = getattr(req, "field_name", None)
        surfaces = list(getattr(req, "surfaces", []))
        self.calls.append((type(req).__name__, fname, tuple(surfaces)))
        if fname not in self.values:
            raise KeyError(f"scalar field {fname!r} is not available")
        table = self.values[fname]
        return {s: table[s] for s in surfaces if s in table}


class _FakeSess:
    def __init__(self, *, point_mode="create"):
        self.transcript = _Transcript()
        self.point_surfaces = _FakePointSurfaces(mode=point_mode)
        self.field_data = _FakeFieldData()
        self.settings = SimpleNamespace(
            solution=SimpleNamespace(run_calculation=SimpleNamespace(
                transient_controls=SimpleNamespace(max_iterations_per_time_step=20))),
            results=SimpleNamespace(surfaces=SimpleNamespace(point_surface=self.point_surfaces)),
        )
        self.fields = SimpleNamespace(field_data=self.field_data)


def _surf(name):
    return FW.surface_name_for_probe(name)


def _set_values(sess, **fields):
    """fields: variable key with '_' instead of '-' -> {probe_name: [values]}"""
    out = {}
    for key, by_probe in fields.items():
        canonical = key.replace("_", "-")
        out[canonical] = {_surf(pn): vals for pn, vals in by_probe.items()}
    sess.field_data.values = out


# ---------------------------------------------------------------------------
# 1. YAML config validation
# ---------------------------------------------------------------------------
def test_watch_config_validation_and_normalization():
    assert FW.normalize_watch_config(None) == {"enabled": False, "every_n_steps": 1,
                                               "variables": [], "probes": []}
    assert FW.normalize_watch_config({})["enabled"] is False
    raw = {
        "enabled": True, "every_n_steps": 5,
        "variables": ["pressure", "velocity_magnitude", "u", "v", "vorticity"],
        "probes": [{"name": "wake", "x": 2.0, "y": -0.5},
                   {"name": "near-wall", "x": 0.5, "y": 1.0, "z": 0.0}],
    }
    norm = FW.normalize_watch_config(raw, dimension="2d", time_model="transient")
    assert norm["enabled"] is True and norm["every_n_steps"] == 5
    assert norm["variables"] == ["pressure", "velocity-magnitude", "x-velocity",
                                 "y-velocity", "vorticity-magnitude"]
    assert norm["probes"] == [{"name": "wake", "x": 2.0, "y": -0.5, "z": 0.0},
                              {"name": "near-wall", "x": 0.5, "y": 1.0, "z": 0.0}]
    # disabled is allowed without probes/variables
    off = FW.normalize_watch_config({"enabled": False, "every_n_steps": 3},
                                    dimension="3d", time_model="steady")
    assert off["enabled"] is False and off["every_n_steps"] == 3 and off["probes"] == []

    good = {"enabled": True, "probes": [{"name": "wake", "x": 2.0, "y": 0.0}]}

    def bad(mod, needle):
        import copy
        raw2 = copy.deepcopy(good)
        mod(raw2)
        try:
            FW.normalize_watch_config(raw2, dimension="2d", time_model="transient")
        except ValueError as exc:
            assert needle in str(exc), (needle, str(exc))
            return
        raise AssertionError(f"expected ValueError containing {needle!r} for {raw2!r}")

    bad(lambda d: d.update(enabled="yes"), "enabled")
    bad(lambda d: d.update(every_n_steps=0), "every_n_steps")
    bad(lambda d: d.update(every_n_steps=True), "every_n_steps")
    bad(lambda d: d.update(every_n_steps=2.5), "every_n_steps")
    bad(lambda d: d.update(variables=["pressure", "bogus"]), "unsupported variable")
    bad(lambda d: d.update(variables=["z-velocity"]), "z-velocity")
    bad(lambda d: d.update(variables="pressure"), "variables must be a list")
    bad(lambda d: d.pop("probes"), "at least one point probe")
    bad(lambda d: d.update(probes=[]), "at least one point probe")
    bad(lambda d: d["probes"][0].pop("x"), "probes[0].x")
    bad(lambda d: d["probes"][0].update(y=float("nan")), "probes[0].y")
    bad(lambda d: d["probes"][0].update(x=float("inf")), "probes[0].x")
    bad(lambda d: d["probes"][0].update(z=0.25), "probes[0].z")
    bad(lambda d: d["probes"][0].update(name="has space"), "name")
    bad(lambda d: d.update(probes=[{"name": "a", "x": 1, "y": 0},
                                   {"name": "A", "x": 2, "y": 0}]), "duplicate probe name")
    bad(lambda d: d["probes"][0].update(radius=1.0), "unknown key")
    bad(lambda d: d.update(lines=[{"name": "l"}]), "lines")
    bad(lambda d: d.update(snapshots={"enabled": True}), "snapshots")
    try:
        FW.normalize_watch_config(good, dimension="2d", time_model="steady")
    except ValueError as exc:
        assert "fluid.time: transient" in str(exc), exc
    else:
        raise AssertionError("steady watch must be rejected")

    # SimulationConfig.from_dict integrates it (fail-visible ConfigError) and
    # exposes a plain dict for serialization.
    base = {
        "name": "watch_cfg", "dimension": "2d", "fluid": {"time": "transient"},
        "solve": {"max_iterations": 10, "transient_time_step": 0.05},
        "results": {"watch": good},
    }
    cfg = SimulationConfig.from_dict(base)
    assert cfg.results.watch["enabled"] is True
    assert cfg.results.watch["probes"][0] == {"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0}
    assert cfg.results.watch["variables"] == ["pressure"]
    bad_cfg = dict(base, results={"watch": {"enabled": True, "probes": []}})
    try:
        SimulationConfig.from_dict(bad_cfg)
    except ConfigError as exc:
        assert "results.watch" in str(exc)
    else:
        raise AssertionError("invalid watch must raise ConfigError")
    assert SimulationConfig.from_dict({"name": "plain"}).results.watch == {
        "enabled": False, "every_n_steps": 1, "variables": [], "probes": []}


# ---------------------------------------------------------------------------
# 2. Sampling via the real PyFluent API contract (fake session)
# ---------------------------------------------------------------------------
def _as_arr(vals):
    try:
        import numpy as np
        return np.asarray(vals, dtype=float)
    except Exception:  # noqa: BLE001 - list also accepted by FW._flatten_values
        return list(vals)


def test_sampling_reads_real_scalars_via_pyfluent_contract():
    probes = [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
              {"name": "near", "x": 0.5, "y": -0.25, "z": 1.5}]
    variables = ["pressure", "x-velocity", "velocity-magnitude", "vorticity-magnitude"]
    sess = _FakeSess()
    vals = {
        "pressure": {"wake": [101.3], "near": [99.8]},
        "x-velocity": {"wake": [4.0], "near": [3.0]},
        "y-velocity": {"wake": [3.0], "near": [4.0]},
        "z-velocity": {"wake": [0.0], "near": [12.0]},
        "vorticity-mag": {"wake": [5.5], "near": [6.5]},
    }
    sess.field_data.values = {k: {_surf(pn): _as_arr(v) for pn, v in vv.items()}
                              for k, vv in vals.items()}
    rows, errors = FW.sample_watch_fields(sess, probes, variables, dimension="3d")
    assert errors == [], errors
    assert len(sess.point_surfaces.created) == 2
    for probe, child in zip(probes, sess.point_surfaces._objs.values()):
        assert child.point == [probe["x"], probe["y"], probe["z"]]
    # The real ScalarFieldDataRequest objects were used with field/surface names.
    request_names = {c[0] for c in sess.field_data.calls}
    assert request_names == {"ScalarFieldDataRequest"}, request_names
    assert {c[1] for c in sess.field_data.calls} == {
        "pressure", "x-velocity", "y-velocity", "z-velocity", "vorticity-mag"}
    assert all(set(c[2]) == {_surf("wake"), _surf("near")} for c in sess.field_data.calls)
    got = {(r["probe"], r["variable"]): r["value"] for r in rows}
    assert len(rows) == 8, rows
    assert got[("wake", "pressure")] == 101.3
    assert got[("near", "pressure")] == 99.8
    assert got[("wake", "x-velocity")] == 4.0
    assert abs(got[("wake", "velocity-magnitude")] - 5.0) < 1e-12
    assert abs(got[("near", "velocity-magnitude")] - 13.0) < 1e-12
    assert got[("wake", "vorticity-magnitude")] == 5.5
    # Second call reuses already existing point surfaces (no duplicates).
    rows2, errors2 = FW.sample_watch_fields(sess, probes, variables, dimension="3d")
    assert errors2 == [] and len(rows2) == 8
    assert len(sess.point_surfaces.created) == 2

    # 2D: no z-velocity request; magnitude uses x/y; vorticity falls back to components.
    sess2 = _FakeSess(point_mode="mapping")
    sess2.field_data.values = {
        "pressure": {_surf("wake"): _as_arr([100.0])},
        "x-velocity": {_surf("wake"): _as_arr([3.0])},
        "y-velocity": {_surf("wake"): _as_arr([4.0])},
        "vorticity-z": {_surf("wake"): _as_arr([-2.5])},
    }
    rows3, errors3 = FW.sample_watch_fields(
        sess2, [{"name": "wake", "x": 1.0, "y": 0.0, "z": 0.0}],
        ["pressure", "velocity-magnitude", "vorticity-magnitude"], dimension="2d")
    assert errors3 == [], errors3
    got3 = {r["variable"]: r["value"] for r in rows3}
    assert abs(got3["velocity-magnitude"] - 5.0) < 1e-12
    assert abs(got3["vorticity-magnitude"] - 2.5) < 1e-12
    assert sess2.point_surfaces._objs[_surf("wake")].point == [1.0, 0.0, 0.0]
    requested = {c[1] for c in sess2.field_data.calls}
    assert "z-velocity" not in requested and "vorticity-magnitude" in requested
    assert "vorticity-z" in requested


def test_sampling_accepts_real_pyfluent_float32_and_vorticity_mag_name():
    import numpy as np

    probes = [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0}]
    sess = _FakeSess()
    values = {
        "pressure": [12.5],
        "x-velocity": [2.0],
        "y-velocity": [3.0],
        "vorticity-mag": [0.75],
    }
    sess.field_data.values = {
        fname: {_surf("wake"): np.asarray(vals, dtype=np.float32)}
        for fname, vals in values.items()
    }
    rows, errors = FW.sample_watch_fields(
        sess, probes,
        ["pressure", "x-velocity", "y-velocity", "velocity-magnitude",
         "vorticity-magnitude"], dimension="2d")
    assert errors == [], errors
    got = {r["variable"]: r["value"] for r in rows}
    assert got["pressure"] == 12.5
    assert got["x-velocity"] == 2.0 and got["y-velocity"] == 3.0
    assert abs(got["velocity-magnitude"] - math.hypot(2.0, 3.0)) < 1e-6
    assert got["vorticity-magnitude"] == 0.75
    # Real 2025 R1 naming is used first, not the old mistaken spelling.
    requested = [c[1] for c in sess.field_data.calls]
    assert "vorticity-mag" in requested
    assert "vorticity-magnitude" not in requested
    # numpy real scalars (incl. float32) are finite values; bools/complex are not.
    assert FW._finite(np.float32(1.25)) == 1.25
    assert FW._finite(np.int32(2)) == 2.0
    assert FW._finite(np.bool_(True)) is None
    assert FW._finite(1 + 2j) is None

    # Older-compatible spelling still works as a fallback when the primary is absent.
    sess_old = _FakeSess()
    sess_old.field_data.values = {
        "vorticity-magnitude": {_surf("wake"): np.asarray([0.5], dtype=np.float32)}}
    rows_old, errors_old = FW.sample_watch_fields(
        sess_old, probes, ["vorticity-magnitude"], dimension="2d")
    assert errors_old == [], errors_old
    assert rows_old[0]["value"] == 0.5


def test_sampling_failures_are_errors_never_zero_values():
    probes = [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
              {"name": "near", "x": 0.5, "y": 0.0, "z": 0.0}]
    # pressure available for wake only; near -> no value returned for that surface.
    sess = _FakeSess()
    sess.field_data.values = {
        "pressure": {_surf("wake"): _as_arr([101.0])},
        "x-velocity": {_surf("wake"): _as_arr([2.0]), _surf("near"): _as_arr([0.0])},
    }
    rows, errors = FW.sample_watch_fields(
        sess, probes, ["pressure", "x-velocity", "velocity-magnitude"], dimension="2d")
    got = {(r["probe"], r["variable"]): r["value"] for r in rows}
    assert got == {("wake", "pressure"): 101.0,
                   ("wake", "x-velocity"): 2.0, ("near", "x-velocity"): 0.0}
    assert len(rows) == 3
    err_keys = {(e["probe"], e["variable"]) for e in errors}
    assert ("near", "pressure") in err_keys
    # velocity-magnitude needs y-velocity which is unavailable -> errors, no rows
    assert ("wake", "velocity-magnitude") in err_keys
    assert ("near", "velocity-magnitude") in err_keys
    assert all("error" in e and e["error"] for e in errors)
    # A missing 'near' pressure value must not appear as 0 anywhere.
    assert ("near", "pressure") not in got

    # Multi-value array for a point surface is rejected (not averaged silently).
    sess_bad = _FakeSess()
    sess_bad.field_data.values = {"pressure": {_surf("wake"): _as_arr([1.0, 2.0])}}
    rows_b, errors_b = FW.sample_watch_fields(
        sess_bad, [probes[0]], ["pressure"], dimension="2d")
    assert rows_b == [] and len(errors_b) == 1
    assert "expected 1" in errors_b[0]["error"]

    # Point-surface creation failure -> every variable/probe errored, no rows.
    class _BrokenPS:
        def get_object_names(self):
            return []
        def create(self, name):
            raise RuntimeError("no permission")
        def __setitem__(self, name, value):
            raise RuntimeError("no permission")
    sess_c = _FakeSess()
    sess_c.settings.results.surfaces.point_surface = _BrokenPS()
    rows_c, errors_c = FW.sample_watch_fields(sess_c, probes[:1], ["pressure"], dimension="2d")
    assert rows_c == [] and len(errors_c) == 1
    assert "could not create Fluent point surface" in errors_c[0]["error"]


# ---------------------------------------------------------------------------
# 3. Recorder: atomic field_history file, cadence, honest failures
# ---------------------------------------------------------------------------
def _recorder_cfg(out_dir, *, every=2, variables=None, probes=None, name="field_case"):
    return SimpleNamespace(
        name=name, dimension="2d", output_dir=str(out_dir),
        fluid=SimpleNamespace(time="transient"),
        results=SimpleNamespace(watch={
            "enabled": True, "every_n_steps": every,
            "variables": variables or ["pressure", "velocity-magnitude"],
            "probes": probes or [{"name": "wake", "x": 2.0, "y": 0.0},
                                 {"name": "near", "x": 0.5, "y": 0.0}],
        }),
    )


def test_recorder_writes_field_history_atomically_and_honestly():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        calls = []
        vals = {2: 103.0, 4: 106.0}

        def fake_sampler(sess, probes, variables, dimension="3d"):
            calls.append((probes, variables, dimension))
            step = fake_sampler.step
            rows = []
            for p in probes:
                rows.append({"probe": p["name"], "variable": "pressure",
                             "value": vals.get(step, 0.0) + (0.5 if p["name"] == "near" else 0.0)})
                rows.append({"probe": p["name"], "variable": "velocity-magnitude",
                             "value": 5.0 + step})
            return rows, []

        cfg = _recorder_cfg(out)
        rec = FW.FieldHistoryRecorder(cfg, out, sampler=fake_sampler)
        assert rec.enabled is True and rec.path == out / "field_case_field_history.json"
        for step in range(1, 6):
            fake_sampler.step = step
            rec.maybe_sample(object(), step, step * 0.05)
        assert [c[2] for c in calls] == ["2d", "2d"]  # only steps 2 and 4
        path = rec.path
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["schema"] == FW.FIELD_HISTORY_SCHEMA
        assert doc["variables"] == ["pressure", "velocity-magnitude"]
        assert doc["units"] == {"pressure": "Pa", "velocity-magnitude": "m/s"}
        assert [p["name"] for p in doc["probes"]] == ["wake", "near"]
        assert doc["steps_completed"] == 4
        assert doc["errors"] == []
        assert len(doc["rows"]) == 8, doc["rows"]
        assert [r["step"] for r in doc["rows"]] == [2, 2, 2, 2, 4, 4, 4, 4]
        assert [r["time_s"] for r in doc["rows"]] == [0.1, 0.1, 0.1, 0.1, 0.2, 0.2, 0.2, 0.2]
        first = doc["rows"][0]
        assert first == {"step": 2, "time_s": 0.1, "probe": "wake",
                         "variable": "pressure", "value": 103.0, "unit": "Pa"}
        assert doc["rows"][2]["value"] == 103.5  # near probe value
        assert doc["rows"][3]["value"] == 7.0    # 5.0 + step 2
        assert doc["sampling_source"] == "pyfluent.fields.field_data.point_surface"
        assert not list(out.glob("*.tmp"))
        rec.finalize(steps_completed=5, final_time_s=0.25)
        doc2 = json.loads(path.read_text(encoding="utf-8"))
        assert doc2["steps_completed"] == 5 and doc2["final_time_s"] == 0.25
        assert doc2["finished_at"] and doc2["rows"] == doc["rows"]

    # Sampler raising -> error recorded, no rows/zeros invented, run not broken.
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)

        def boom(*a, **k):
            raise RuntimeError("session field service unavailable")

        rec = FW.FieldHistoryRecorder(_recorder_cfg(out, every=1), out, sampler=boom)
        assert rec.maybe_sample(object(), 1, 0.05) is True
        doc = json.loads(rec.path.read_text(encoding="utf-8"))
        assert doc["rows"] == []
        assert len(doc["errors"]) == 1 and "session field service unavailable" in doc["errors"][0]["error"]
        assert doc["errors"][0]["step"] == 1 and doc["errors"][0]["time_s"] == 0.05
        assert rec.maybe_sample(object(), 2, 0.1) is True
        doc2 = json.loads(rec.path.read_text(encoding="utf-8"))
        assert len(doc2["errors"]) == 2 and doc2["rows"] == []

    # Disabled watch never writes or samples.
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        cfg = SimpleNamespace(name="off_case", dimension="2d", output_dir=str(out),
                              fluid=SimpleNamespace(time="transient"),
                              results=SimpleNamespace(watch={"enabled": False}))
        rec = FW.FieldHistoryRecorder(cfg, out, sampler=lambda *a, **k: ([], []))
        assert rec.enabled is False
        assert rec.maybe_sample(object(), 1, 0.05) is False
        assert not (out / "off_case_field_history.json").exists()
        assert rec.finalize() is None


# ---------------------------------------------------------------------------
# 4. Transient driver -> field_history -> run_progress -> /api/jobs detail
# ---------------------------------------------------------------------------
def _transient_cfg(out_dir, *, name="field_watch_case", watch=None, max_iterations=4):
    mesh = Path(out_dir).parent / "mesh" / "case_mesh.msh.h5"
    mesh.parent.mkdir(parents=True, exist_ok=True)
    mesh.write_bytes(b"fake-mesh-not-fluent")
    data = {
        "name": name, "dimension": "2d", "output_dir": str(out_dir),
        "case_file": str(mesh), "geometry": {"file": "", "units": "m"},
        "fluid": {"model": "pressure-based", "viscosity_model": "laminar",
                  "time": "transient", "density": 1.0, "viscosity": 0.01,
                  "energy": False, "operating_pressure": 0.0},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet", "magnitude": 1.0, "direction": [1.0, 0.0, 0.0]},
            "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "wall": {"type": "wall", "no_slip": True}}},
        "solve": {"max_iterations": max_iterations, "parallel": 2, "transient_time_step": 0.05},
        "results": {"forces": ["wall"], "force_zone_ids": [1], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0,
            "lift_axis": "y", "drag_axis": "x"}, "watch": watch},
        "report": {"auto": False, "format": "md"},
    }
    return SimulationConfig.from_dict(data)


def _driver_patches(sess, fake_iterate, fake_apply_plan):
    forces = {"CL": 0.00127, "CD": 5.512, "forces_complete": True,
              "zones": ["wall"], "flow_direction": [1.0, 0.0],
              "net_total": [2.756, 0.00064, 0.0],
              "net_pressure": [1.34, 0.0005, 0.0],
              "net_viscous": [1.41, 0.0001, 0.0]}
    return [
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


class _PatchStack:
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


def test_transient_driver_writes_and_projects_live_field_probes():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        data_root = td / "data"
        store = data_root / "job_progress"
        out_dir = data_root / "runs" / "field_watch" / "run1"
        cfg = _transient_cfg(out_dir, watch={
            "enabled": True, "every_n_steps": 2,
            "variables": ["pressure", "velocity-magnitude", "vorticity-magnitude"],
            "probes": [{"name": "wake", "x": 2.0, "y": 0.0},
                       {"name": "near", "x": 0.5, "y": 0.0}],
        }, max_iterations=4)
        sess = _FakeSess()
        calls = {"iterate": 0}
        live_seen = {}
        mc = {"ok": True, "data": {"n": 20, "residual_source": "transcript",
                                   "converged": False, "diverged": False, "timeout": False,
                                   "errored": False}}

        def fake_apply_plan(sess_arg, plan, pause_event=None, on_step=None, **kwargs):
            results = []
            for st in plan:
                tool = st.get("tool")
                data = ({"CL": 0.00127, "CD": 5.512, "forces_complete": True,
                         "net_total": [2.756, 0.00064, 0.0]} if tool == "report_forces"
                        else f"{tool}-ok")
                res = {"ok": True, "data": data}
                results.append({"step": st, **res})
                if on_step is not None:
                    on_step(st, res)
            return results

        def fake_iterate(sess_arg, n, stall_timeout=None, time_steps=None, **kw):
            calls["iterate"] += 1
            k = calls["iterate"]
            assert int(time_steps) == 1
            # Live flow field values change every step (simulating real solver data).
            _set_values(
                sess_arg,
                pressure={"wake": [100.0 + 1.5 * k], "near": [100.0 + 0.25 * k]},
                x_velocity={"wake": [2.0 + k], "near": [0.5 * k]},
                y_velocity={"wake": [2.0], "near": [-1.0]},
                vorticity_z={"wake": [0.5 * k], "near": [-0.25 * k]},
            )
            residuals = {"continuity": [0.05 / (1 + k + j) for j in range(int(n))]}
            data = dict(mc["data"])
            data.update({"residuals": residuals, "flow_time_s": round(k * 0.05, 6),
                         "time_step": k})
            if k == 2:
                time.sleep(0.6)  # let run_progress' 0.5 s projection throttle elapse
            return {"ok": True, "data": data}

        def on_progress(done, total):
            if done == 2 and not live_seen:
                with mock.patch.object(W, "_central_data_root", return_value=data_root):
                    listing = W.jobs_list(status="all", limit=20, order="updated")
                    job = next(j for j in listing["jobs"] if j["status"] == "running")
                    det = W.jobs_detail(job["job_id"])
                live_seen.update({"job_id": job["job_id"], "status": job["status"],
                                  "detail_ok": det["ok"],
                                  "fields": det["job"]["metrics"]["fields"]})

        env = {"CFDAUTOPIPE_DATA_ROOT": str(data_root)}
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="unit-test", source="user_conversation")
        patches = _driver_patches(sess, fake_iterate, fake_apply_plan)
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with _PatchStack(patches):
                res = S.run_fluent_plan(cfg, approval=approval,
                                        on_progress=on_progress)
        assert res["success"] is True, res
        assert calls["iterate"] == 4
        # Live projection was visible while the job was still running.
        assert live_seen["status"] == "running" and live_seen["detail_ok"] is True
        live_fields = live_seen["fields"]
        assert live_fields["available"] is True and live_fields["source"] == "events"
        assert live_fields["series"]["wake"]["pressure"] == [{"i": 2, "t": 0.1, "v": 103.0}]
        assert live_fields["latest"]["near"]["pressure"]["value"] == 100.5

        fw_path = out_dir / "field_watch_case_field_history.json"
        assert fw_path.is_file()
        assert str(fw_path) in (res.get("files") or [])
        doc = json.loads(fw_path.read_text(encoding="utf-8"))
        assert doc["steps_completed"] == 4 and doc["finished_at"]
        assert doc["errors"] == []
        assert [r["step"] for r in doc["rows"]] == [2, 2, 2, 2, 2, 2, 4, 4, 4, 4, 4, 4]
        by_key = {(r["step"], r["probe"], r["variable"]): r["value"] for r in doc["rows"]}
        assert by_key[(2, "wake", "pressure")] == 103.0
        assert by_key[(4, "wake", "pressure")] == 106.0
        assert abs(by_key[(2, "wake", "velocity-magnitude")] - math.sqrt(16.0 + 4.0)) < 1e-9
        assert abs(by_key[(4, "near", "velocity-magnitude")] - math.sqrt(4.0 + 1.0)) < 1e-9
        assert by_key[(4, "wake", "vorticity-magnitude")] == 2.0
        assert all("unit" in r and r["time_s"] in (0.1, 0.2) for r in doc["rows"])
        assert not fw_path.with_name(fw_path.name + ".tmp").exists()

        job_dir = next(p for p in store.iterdir() if p.is_dir())
        raw_events = [json.loads(ln) for ln in (job_dir / "progress.jsonl")
                      .read_text(encoding="utf-8").splitlines() if ln.strip()]
        f_events = [e for e in raw_events if e.get("type") == "sample_batch" and e.get("fields")]
        assert f_events, "no sample_batch.fields event emitted"
        assert all(len(json.dumps(e, ensure_ascii=False).encode("utf-8")) <= JP.MAX_EVENT_LINE_BYTES
                   for e in raw_events)
        assert any(e["fields"].get("rows") for e in f_events)

        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CFDAUTOPIPE_JOB_STORE_DIR", None)
            with mock.patch.object(W, "_central_data_root", return_value=data_root):
                det = W.jobs_detail(job_id := live_seen["job_id"])
        assert det["ok"] is True and det["job"]["job_id"] == job_id
        job = det["job"]
        assert job["status"] == "completed" and job["outcome"]["convergence_claimed"] is False
        # Existing metrics still work alongside fields.
        assert job["metrics"]["forces"]["available"] is True
        assert job["metrics"]["residuals"]["available"] is True
        fields = job["metrics"]["fields"]
        assert fields["available"] is True and fields["sample_count"] == 12
        assert fields["variables"] == ["pressure", "velocity-magnitude", "vorticity-magnitude"]
        assert fields["units"] == {"pressure": "Pa", "velocity-magnitude": "m/s",
                                   "vorticity-magnitude": "1/s"}
        assert [p["name"] for p in fields["probes"]] == ["wake", "near"]
        assert fields["probes"][0]["x"] == 2.0 and fields["probes"][1]["x"] == 0.5
        assert fields["series"]["wake"]["pressure"] == [
            {"i": 2, "t": 0.1, "v": 103.0}, {"i": 4, "t": 0.2, "v": 106.0}]
        assert fields["latest"]["wake"]["pressure"] == {
            "value": 106.0, "step": 4, "time_s": 0.2, "unit": "Pa", "at": fields["updated_at"]}
        blob = json.dumps(det, ensure_ascii=False)
        assert str(td) not in blob and str(store) not in blob
        assert str(fw_path) not in blob


# ---------------------------------------------------------------------------
# 5. run_progress / job_progress projection: chunking, bounds, honest empties
# ---------------------------------------------------------------------------
def _progress_cfg(out_dir, name="proj_case"):
    return SimpleNamespace(name=name, dimension="2d", output_dir=str(out_dir),
                           fluid=SimpleNamespace(time="transient"),
                           solve=SimpleNamespace(max_iterations=100),
                           results=SimpleNamespace(reference={}, watch={"enabled": False}))


def _history_doc(name, rows, errors=None, probes=None, variables=None):
    return {
        "schema": FW.FIELD_HISTORY_SCHEMA, "name": name, "dimension": "2d",
        "every_n_steps": 1, "variables": variables or ["pressure", "velocity-magnitude"],
        "probes": probes or [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0}],
        "units": {"pressure": "Pa", "velocity-magnitude": "m/s"},
        "sampling_source": "pyfluent.fields.field_data.point_surface",
        "rows": rows, "errors": errors or [],
    }


def test_progress_projection_chunks_bounds_and_sanitizes():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out = td / "work"
        out.mkdir()
        store = td / "store"
        name = "proj_case"
        hist_path = out / f"{name}_field_history.json"
        rows = []
        for step in range(1, 31):  # 30 steps x 2 probes x 2 vars = 120 rows in one write
            for pn, offset in (("wake", 0.0), ("near", 100.0)):
                for var, unit, base in (("pressure", "Pa", 1.0), ("velocity-magnitude", "m/s", 2.0)):
                    rows.append({"step": step, "time_s": step * 0.05, "probe": pn,
                                 "variable": var, "value": offset + base * step, "unit": unit})
        hist_path.write_text(json.dumps(_history_doc(
            name, rows, probes=[{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
                                {"name": "near", "x": 0.5, "y": 0.0, "z": 0.0}])),
            encoding="utf-8")
        prog = RP.GenericRunProgress(_progress_cfg(out, name), store_dir=store)
        assert prog.enabled is True
        prog.session_launched()
        prog._sync_field_history(force=True)
        # Rewrite with appended real row + invalid/NaN row + recorded error.
        rows2 = list(rows) + [
            {"step": 31, "time_s": 1.55, "probe": "wake", "variable": "pressure", "value": 31.0},
            {"step": 31, "time_s": 1.55, "probe": "wake", "variable": "pressure", "value": float("nan")},
            {"step": 31, "time_s": 1.55, "probe": "wake", "variable": "pressure", "value": "oops"},
            {"step": 31, "time_s": 1.55, "probe": "wake", "variable": "pressure", "value": True},
        ]
        errs = [{"step": 31, "time_s": 1.55, "probe": "near", "variable": "pressure",
                 "error": "session field service unavailable"}]
        hist_path.write_text(json.dumps(_history_doc(
            name, rows2, errors=errs,
            probes=[{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
                    {"name": "near", "x": 0.5, "y": 0.0, "z": 0.0}])), encoding="utf-8")
        prog._sync_field_history(force=True)
        prog.finalize({"success": True, "converged": False, "message": "unit"})
        job_dir = next(p for p in store.iterdir() if p.is_dir())
        raw = [json.loads(ln) for ln in (job_dir / "progress.jsonl")
               .read_text(encoding="utf-8").splitlines() if ln.strip()]
        f_events = [e for e in raw if e.get("type") == "sample_batch" and e.get("fields")]
        assert len(f_events) >= 4, len(f_events)  # 120 rows chunked + 1 appended + error event
        assert all(len(json.dumps(e, ensure_ascii=False).encode("utf-8")) <= 16384 for e in raw)
        assert any(e["fields"].get("errors") for e in f_events)
        sent_rows = [r for e in f_events for r in (e["fields"].get("rows") or [])]
        assert len(sent_rows) == 121, len(sent_rows)
        js = JP.JobStore(store_dir=store, data_root=td / "data", reconstruct=False)
        det = js.get_job(prog.job_id)["job"]
        fields = det["metrics"]["fields"]
        assert fields["available"] is True and fields["source"] == "events"
        assert fields["sample_count"] == 121
        assert fields["variables"] == ["pressure", "velocity-magnitude"]
        assert [p["name"] for p in fields["probes"]] == ["wake", "near"]
        assert fields["units"] == {"pressure": "Pa", "velocity-magnitude": "m/s"}
        assert fields["sampling_source"] == "pyfluent.fields.field_data.point_surface"
        assert len(fields["series"]["wake"]["pressure"]) == 31
        assert fields["series"]["wake"]["pressure"][-1] == {"i": 31, "t": 1.55, "v": 31.0}
        assert fields["latest"]["wake"]["pressure"]["value"] == 31.0
        assert len(fields["errors"]) == 1
        assert fields["errors"][0]["error"] == "session field service unavailable"
        assert fields["errors"][0]["probe"] == "near" and fields["errors"][0]["step"] == 31
        assert len(fields["series"]["near"]["velocity-magnitude"]) == 30
        # No duplicate events were emitted by finalize after both syncs.
        assert len([e for e in raw if e.get("type") == "sample_batch" and (e.get("fields") or {}).get("rows")]) == len(
            [e for e in f_events if e["fields"].get("rows")])

        # Cap: > MAX_SAMPLE_POINTS points for one probe/variable keep the latest.
        store2 = td / "store2"
        out2 = td / "work2"
        out2.mkdir()
        rows_cap = [{"step": i, "time_s": i * 0.1, "probe": "wake", "variable": "pressure",
                     "value": float(i)} for i in range(1, 306)]
        (out2 / "cap_case_field_history.json").write_text(json.dumps(_history_doc(
            "cap_case", rows_cap, probes=[{"name": "wake", "x": 1.0, "y": 0.0, "z": 0.0}],
            variables=["pressure"], )), encoding="utf-8")
        prog2 = RP.GenericRunProgress(_progress_cfg(out2, "cap_case"), store_dir=store2)
        prog2.session_launched()
        prog2.finalize({"success": True, "converged": False, "message": "unit"})
        js2 = JP.JobStore(store_dir=store2, data_root=td / "data2", reconstruct=False)
        fields2 = js2.get_job(prog2.job_id)["job"]["metrics"]["fields"]
        pts = fields2["series"]["wake"]["pressure"]
        assert len(pts) == JP.MAX_SAMPLE_POINTS == 300
        assert [pts[0]["i"], pts[-1]["i"]] == [6, 305]
        assert fields2["latest"]["wake"]["pressure"]["value"] == 305.0
        assert fields2["sample_count"] == 305

        # Old job / no field samples: explicit honest empty metric, no fake series.
        meta = {"job_id": "legacy_unit", "study_id": "legacy", "study_title": "legacy",
                "route": "B", "mesh": {}, "heartbeat_interval_s": 10.0, "stale_after_s": 60.0}
        ev = {"v": 1, "seq": 1, "ts": "2026-12-20T21:00:00+08:00", "type": "job_created",
              "job_id": "legacy_unit", "status": "running"}
        legacy = JP.project_job_detail(meta, {"events": [ev]}, now="2026-12-20T21:00:10+08:00")
        lf = legacy["metrics"]["fields"]
        assert lf["available"] is False and lf["series"] == {} and lf["latest"] == {}
        assert lf["reason"] == "no_field_samples"
        assert lf["errors"] == [] and lf["source"] is None

        # Only errors (no values) -> not available, errors preserved, no zeros.
        meta_e = dict(meta, job_id="err_only")
        ev_e = dict(ev, job_id="err_only", type="sample_batch", seq=2,
                    fields={"rows": [{"probe": "wake", "variable": "pressure", "value": "bad"}],
                            "errors": [{"probe": "wake", "variable": "pressure", "step": 2,
                                        "error": "field unavailable"}]})
        eo = JP.project_job_detail(meta_e, {"events": [ev, ev_e]},
                                   now="2026-12-20T21:00:10+08:00")
        ef = eo["metrics"]["fields"]
        assert ef["available"] is False and ef["series"] == {}
        assert ef["reason"] == "only_field_sample_errors"
        assert len(ef["errors"]) == 1 and ef["errors"][0]["error"] == "field unavailable"
        assert ef["sample_count"] == 0


def test_progress_projection_keeps_new_errors_across_multiple_syncs():
    """Failed samples appended after the first sync must still reach the API.

    Regression from real Fluent validation: step-1 errors were projected, but
    step-2 errors disappeared because the sliced ``new_errs`` list was compared
    against the global seen offset.
    """
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out = td / "work"
        out.mkdir()
        store = td / "store"
        name = "err_case"
        hist_path = out / f"{name}_field_history.json"
        micro = {"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0}
        errs1 = [{"step": 1, "time_s": 0.05, "probe": "wake", "variable": "pressure",
                  "error": f"missing value {i}"} for i in range(10)]
        hist_path.write_text(json.dumps(_history_doc(
            name, [], errors=errs1, probes=[micro], variables=["pressure"])),
            encoding="utf-8")
        prog = RP.GenericRunProgress(_progress_cfg(out, name), store_dir=store)
        prog.session_launched()
        prog._sync_field_history(force=True)
        errs2 = errs1 + [
            {"step": 2, "time_s": 0.1, "probe": "wake", "variable": "pressure",
             "error": f"missing value {10 + i}"} for i in range(10)]
        hist_path.write_text(json.dumps(_history_doc(
            name, [], errors=errs2, probes=[micro], variables=["pressure"])),
            encoding="utf-8")
        prog._sync_field_history(force=True)
        prog.finalize({"success": True, "converged": False, "message": "unit"})
        job_dir = next(p for p in store.iterdir() if p.is_dir())
        raw = [json.loads(ln) for ln in (job_dir / "progress.jsonl")
               .read_text(encoding="utf-8").splitlines() if ln.strip()]
        err_events = [e for e in raw if e.get("type") == "sample_batch"
                      and (e.get("fields") or {}).get("errors")]
        assert len(err_events) == 2, len(err_events)
        assert all(len(e["fields"]["errors"]) <= 10 for e in err_events)
        js = JP.JobStore(store_dir=store, data_root=td / "data", reconstruct=False)
        fields = js.get_job(prog.job_id)["job"]["metrics"]["fields"]
        assert fields["available"] is False
        assert fields["reason"] == "only_field_sample_errors"
        assert fields["sample_count"] == 0
        assert fields["series"] == {} and fields["latest"] == {}
        assert len(fields["errors"]) == 20
        assert [e["step"] for e in fields["errors"]] == [1] * 10 + [2] * 10


# ---------------------------------------------------------------------------
# 6. UI: pure chart/panel render under Node (no browser), bilingual + help
# ---------------------------------------------------------------------------
def _extract_js_function(src, name):
    start = src.index("function %s(" % name)
    m = re.search(r"\)\s*\{", src[start:])
    assert m, name
    brace = start + m.end() - 1
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced JS function: " + name)


def _run_node_program(program):
    assert NODE, "node is required for UI renders"
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "program.js"
        path.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(path)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
        assert proc.returncode == 0, (proc.returncode, proc.stderr[:2000])
        return proc.stdout


def test_client_field_watch_helpers_and_bilingual_help_contract():
    assert NODE
    check = subprocess.run([NODE, "--check", str(CLIENT)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
    assert check.returncode == 0, check.stderr[-1500:]
    # Bilingual dictionary keys exist in both zh and en blocks (2 occurrences each).
    for key in ("detailFieldsTitle", "detailFieldsUnavailable", "detailFieldsWaiting",
                "detailFieldsWaitingMore", "detailFieldsNote", "detailFieldsXTime",
                "detailFieldsXIter", "detailFieldsLatest", "detailFieldsErrors",
                "detailFieldsProbe", "detailFieldsVariable", "detailFieldsAll"):
        assert SRC.count('"' + key + '":') >= 2, key
    assert SRC.count('"fieldWatch": {') == 1
    assert "data-help': 'fieldWatch'" in SRC and "'data-help': 'fieldWatch'" in SRC
    # Help entry has title/body in both languages.
    block = SRC[SRC.index("const HELP_ENTRIES = {"):SRC.index("const ICON_PATHS = {")]
    entry = block[block.index('"fieldWatch": {'):]
    entry = entry[:entry.index('"strouhal": {')]
    assert '"zh": {' in entry and '"en": {' in entry
    assert entry.count('"title":') == 2 and entry.count('"body":') == 2
    # No new network/control calls in the added components.
    for fn in ("fieldHistorySeries", "FieldHistoryChart", "FieldWatchPanel"):
        fsrc = _extract_js_function(SRC, fn)
        for bad in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "localStorage",
                    "http://", "https://", "innerHTML", "dangerouslySetInnerHTML"):
            assert bad not in fsrc, (fn, bad)
    assert "function FieldHistoryChart(" in SRC and "fieldHistorySeries(fields)" in SRC
    assert "metrics.fields" in SRC or "const fields = (metrics.fields" in SRC

    sup = re.search(r"const SUPERSCRIPT = \{.*?\};", SRC, re.S).group(0)
    fns = "\n".join(_extract_js_function(SRC, n) for n in
                    ("toSup", "fmtSci", "toNum", "fieldHistorySeries",
                     "FieldHistoryChart", "FieldWatchPanel"))
    T = {
        "detailFieldsTitle": "实时流场探针（关注量，仅真实采样）",
        "detailFieldsUnavailable": "未配置流场探针，或还没有探针采样数据",
        "detailFieldsWaiting": "等待按步采样的探针数据；不画占位曲线。",
        "detailFieldsWaitingMore": "等待更多探针采样点（已有 {n} 点；单点不画曲线）",
        "detailFieldsNote": "仅画真实采样",
        "detailFieldsXTime": "物理时间 t (s)", "detailFieldsXIter": "迭代步",
        "detailFieldsLatest": "最新", "detailFieldsSource": "来源", "detailFieldsSamples": "采样点",
        "detailFieldsErrors": "采样失败 {n} 次：失败或缺失值只记录错误，不用 0 补齐。",
        "detailFieldsProbe": "探针", "detailFieldsVariable": "变量", "detailFieldsAll": "全部",
    }
    series = {}
    values = {
        "wake": {"pressure": [101.0, 102.0, 103.5], "velocity-magnitude": [5.0, 5.5, 6.0]},
        "near": {"pressure": [100.0, 100.5, 100.75], "velocity-magnitude": [1.0, 1.25, 1.5]},
    }
    for pn, by_var in values.items():
        series[pn] = {}
        for vn, vals in by_var.items():
            series[pn][vn] = [{"i": k + 1, "t": round((k + 1) * 0.05, 4), "v": v}
                              for k, v in enumerate(vals)]
    fields = {
        "available": True, "source": "events",
        "probes": [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
                   {"name": "near", "x": 0.5, "y": 0.0, "z": 0.0}],
        "variables": ["pressure", "velocity-magnitude"],
        "units": {"pressure": "Pa", "velocity-magnitude": "m/s"},
        "latest": {"wake": {"pressure": {"value": 103.5, "step": 3, "time_s": 0.15, "unit": "Pa"}},
                   "near": {"pressure": {"value": 100.75, "step": 3, "time_s": 0.15, "unit": "Pa"}}},
        "series": series,
        "errors": [{"error": "vorticity field unavailable", "step": 2}],
        "sample_count": 12,
    }
    program = "\n".join([
        "const h = (type, props, ...children) => { const p = props || {}; if (typeof type === 'function') return type(Object.assign({}, p, { children })); return { type, props: p, children }; };",
        "const React = { Fragment: 'Fragment', useState: (init) => [globalThis.__hookInit !== undefined ? globalThis.__hookInit.shift() : init, () => {}] };",
        "globalThis.__hookInit = undefined;",
        "const T = " + json.dumps(T, ensure_ascii=False) + ";",
        sup,
        fns,
        "const fields = " + json.dumps(fields, ensure_ascii=False) + ";",
        "const walk = (node, out = []) => { if (node == null) return out; if (Array.isArray(node)) { node.forEach(n => walk(n, out)); return out; } if (typeof node === 'object') { out.push(node); walk(node.children, out); } return out; };",
        "const texts = (node) => walk(node).filter(n => n.type === 'text').map(n => (n.children || []).filter(c => typeof c === 'string' || typeof c === 'number').join(''));",
        "const allText = (node) => { const out = []; const rec = (n) => { if (n == null) return; if (typeof n === 'string' || typeof n === 'number') { out.push(String(n)); return; } if (Array.isArray(n)) { n.forEach(rec); return; } if (typeof n === 'object') { (n.children || []).forEach(rec); } }; rec(node); return out.join(' '); };",
        "const out = {};",
        "const norm = fieldHistorySeries(fields);",
        "out.norm = { panels: norm.panels.length, probes: norm.probes, variables: norm.variables, sampleCount: norm.sampleCount, errors: norm.errors.length, available: norm.available };",
        "const chart = FieldHistoryChart({ T, fields, running: false });",
        "const nodes = walk(chart);",
        "const polys = nodes.filter(n => n.type === 'polyline');",
        "out.chart = { polys: polys.map(p => ({ cls: p.props.className, n: String(p.props.points).trim().split(/\\s+/).length })),",
        "  circles: nodes.filter(n => n.type === 'circle').length,",
        "  texts: texts(chart),",
        "  aria: (nodes.find(n => n.type === 'svg') || { props: {} }).props['aria-label'] || '',",
        "  boxClass: chart.props.className, boxHelp: chart.props['data-help'], panels: nodes.filter(n => n.type === 'g').map(g => [g.props['data-probe'], g.props['data-variable']]) };",
        "const iterFields = JSON.parse(JSON.stringify(fields)); Object.keys(iterFields.series).forEach(pn => Object.keys(iterFields.series[pn]).forEach(vn => iterFields.series[pn][vn].forEach(pt => { delete pt.t; })));",
        "out.iterLabel = texts(FieldHistoryChart({ T, fields: iterFields, running: false })).join('|');",
        "const one = FieldHistoryChart({ T, fields: { series: { wake: { pressure: [{ i: 1, t: 0.05, v: 101 }] } }, units: { pressure: 'Pa' } }, running: true });",
        "out.one = { svgs: walk(one).filter(n => n.type === 'svg').length, text: allText(one), cls: one.props.className };",
        "const noneRun = FieldHistoryChart({ T, fields: {}, running: true });",
        "const noneDone = FieldHistoryChart({ T, fields: { available: false, series: {} }, running: false });",
        "out.noneRun = { svgs: walk(noneRun).filter(n => n.type === 'svg').length, text: allText(noneRun) };",
        "out.noneDone = { svgs: walk(noneDone).filter(n => n.type === 'svg').length, text: allText(noneDone) };",
        "const dirty = JSON.parse(JSON.stringify(fields)); dirty.series.wake.pressure.push({ i: 4, t: 0.2, v: null }, { i: 5, t: 0.25, v: 'bad' });",
        "out.dirty = norm_panels(dirty);",
        "function norm_panels(f) { return fieldHistorySeries(f).panels.find(p => p.probe === 'wake' && p.variable === 'pressure').pts.length; }",
        "const panelAll = FieldWatchPanel({ T, fields, running: true });",
        "const pnodes = walk(panelAll);",
        "out.panelAll = { selects: pnodes.filter(n => n.type === 'select').length, chips: pnodes.filter(n => n.props && n.props.className === 'cfdwb-field-chip').length, polys: pnodes.filter(n => n.type === 'polyline').length, errors: pnodes.filter(n => n.props && n.props.className === 'cfdwb-field-errors').map(n => (n.children || []).join('')).join('|'), options: pnodes.filter(n => n.type === 'option').map(n => (n.children || []).join('')) };",
        "globalThis.__hookInit = ['wake', 'all'];",
        "const panelProbe = FieldWatchPanel({ T, fields, running: true }); const pp = walk(panelProbe);",
        "out.panelProbe = { polys: pp.filter(n => n.type === 'polyline').length, probes: pp.filter(n => n.type === 'polyline').map(n => n.props.className), chips: pp.filter(n => n.props && n.props.className === 'cfdwb-field-chip').map(n => n.props['data-probe']) };",
        "globalThis.__hookInit = ['all', 'pressure'];",
        "const panelVar = FieldWatchPanel({ T, fields, running: true }); const pv = walk(panelVar);",
        "out.panelVar = { polys: pv.filter(n => n.type === 'polyline').length, vars: pv.filter(n => n.type === 'polyline').map(n => n.props.className), chips: pv.filter(n => n.props && n.props.className === 'cfdwb-field-chip').map(n => n.props['data-variable']) };",
        "process.stdout.write(JSON.stringify(out));",
    ])
    out = json.loads(_run_node_program(program))
    assert out["norm"] == {"panels": 4, "probes": ["wake", "near"],
                           "variables": ["pressure", "velocity-magnitude"],
                           "sampleCount": 12, "errors": 1, "available": True}
    assert out["chart"]["boxClass"].endswith("cfdwb-field-chart-box")
    assert out["chart"]["boxHelp"] == "fieldWatch"
    assert len(out["chart"]["polys"]) == 4
    assert all(p["n"] == 3 for p in out["chart"]["polys"])
    classes = [p["cls"] for p in out["chart"]["polys"]]
    assert classes.count("force-line field-series series-pressure") == 2
    assert classes.count("force-line field-series series-velocity-magnitude") == 2
    assert out["chart"]["circles"] == 12  # 3 dots x 4 panels
    assert ["wake", "pressure"] in out["chart"]["panels"] and ["near", "velocity-magnitude"] in out["chart"]["panels"]
    aria = out["chart"]["aria"]
    for token in ("wake", "near", "pressure", "velocity-magnitude", "3 pts", "latest", "104 Pa"):
        assert token in aria, (token, aria)
    joined = "|".join(out["chart"]["texts"])
    assert "wake · pressure" in joined and "最新: 104 Pa" in joined
    assert "物理时间 t (s)" in joined
    assert "迭代步" in out["iterLabel"] and "物理时间" not in out["iterLabel"]
    assert out["one"]["svgs"] == 0 and "已有 1 点" in out["one"]["text"], out["one"]
    assert out["one"]["cls"] == "cfdwb-live-empty"
    assert out["noneRun"]["svgs"] == 0 and "等待按步采样" in out["noneRun"]["text"]
    assert out["noneDone"]["svgs"] == 0 and "未配置流场探针" in out["noneDone"]["text"]
    assert out["dirty"] == 3  # null/string values were dropped, not coerced to 0
    assert out["panelAll"]["selects"] == 2 and out["panelAll"]["chips"] == 4
    assert out["panelAll"]["polys"] == 4
    assert "采样失败 1 次" in out["panelAll"]["errors"]
    assert "全部" in out["panelAll"]["options"] and "wake" in out["panelAll"]["options"]
    assert out["panelProbe"]["polys"] == 2 and len(out["panelProbe"]["chips"]) == 2
    assert out["panelProbe"]["chips"] == ["wake", "wake"]
    assert out["panelVar"]["polys"] == 2 and out["panelVar"]["chips"] == ["pressure", "pressure"]
    assert all("series-pressure" in c for c in out["panelVar"]["vars"])


_LIVE_FIELD_BROWSER_DRIVER = r"""
import fs from 'node:fs';
import { spawn } from 'node:child_process';
const env = process.env;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const report = { checks: {}, failures: [], pageErrors: [] };
function check(name, cond, detail) {
  report.checks[name] = { ok: !!cond, detail: detail === undefined ? null : detail };
  if (!cond) report.failures.push({ name, detail: detail === undefined ? null : detail });
}
const profile = env.QA_PROFILE_DIR;
fs.rmSync(profile, { recursive: true, force: true });
const edge = spawn(env.QA_EDGE, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', '--disable-background-networking', '--disable-sync',
  '--user-data-dir=' + profile, '--remote-debugging-port=' + env.QA_CDP_PORT,
  '--remote-debugging-address=127.0.0.1', '--window-size=1440,1000', 'about:blank'
], { stdio: 'ignore' });
let ws = null, seq = 0;
const pending = new Map();
async function connect() {
  let page = null;
  for (let i = 0; i < 120; i++) {
    try {
      const list = await (await fetch('http://127.0.0.1:' + env.QA_CDP_PORT + '/json/list')).json();
      page = list.find((x) => x.type === 'page');
      if (page) break;
    } catch (e) { /* waiting for DevTools */ }
    await sleep(150);
  }
  if (!page) throw new Error('no Edge page target');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      report.pageErrors.push(String((m.params.exceptionDetails.exception || {}).description || m.params.exceptionDetails.text));
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send('Page.enable'); await send('Runtime.enable');
  return send;
}
let send = null;
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception || r.exceptionDetails));
  return r.result.value;
}
async function waitFor(cond, timeout = 15000) {
  const t = Date.now();
  while (Date.now() - t < timeout) {
    try { if (await ev(cond)) return true; } catch (e) { /* retry */ }
    await sleep(120);
  }
  throw new Error('timeout waiting for: ' + cond);
}
const clickCard = (title) => ev(`(() => { const c = [...document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card')].find(x => x.innerText.includes(${JSON.stringify(title)})); if (!c) return false; const b = c.querySelector('button.cfdwb-jobs-btn-link') || c.querySelector('button'); if (!b) return false; b.click(); return true; })()`);
const fieldInfo = `(() => { const blk = document.querySelector('.cfdwb-field-watch-block'); if (!blk) return { present: false }; const polys = [...blk.querySelectorAll('.cfdwb-field-chart-box svg.cfdwb-force-chart polyline')]; const svg = blk.querySelector('svg[role=img]'); return { present: true, title: (blk.querySelector('.cfdwb-live-col-title') || {}).innerText || '', selects: blk.querySelectorAll('select').length, chips: [...blk.querySelectorAll('.cfdwb-field-chip')].map(x => x.innerText.replace(/\\s+/g, ' ').trim()), polys: polys.length, polyClasses: polys.map(p => p.getAttribute('class')), pts: polys.map(p => String(p.getAttribute('points') || '').trim().split(/\\s+/).length), empty: [...blk.querySelectorAll('.cfdwb-live-empty')].map(x => x.innerText.replace(/\\s+/g, ' ').trim()), text: blk.innerText.replace(/\\s+/g, ' ').trim(), aria: svg ? (svg.getAttribute('aria-label') || '') : '', overflow: document.documentElement.scrollWidth - window.innerWidth, help: !!blk.querySelector('[data-help="fieldWatch"]') }; })()`;
try {
  send = await connect();
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: 'http://127.0.0.1:' + env.QA_HTTP_PORT + '/index.html?lang=zh-CN&t=' + Date.now() + '#tab=tasks' });
  await waitFor("document.readyState === 'complete' && !!document.querySelector('.cfdwb-root') && document.body.innerText.includes('QA 实时流场探针夹具')");
  await sleep(300);
  check('open_fields_job', await clickCard('QA 实时流场探针夹具'));
  await waitFor("!!document.querySelector('.cfdwb-detail-title') && document.body.innerText.includes('实时流场探针')");
  await sleep(350);
  const zh = await ev(fieldInfo);
  check('zh_fields_block_real_samples', zh.present && zh.selects === 2 && zh.chips.length === 4 && zh.polys === 4 && zh.polyClasses.filter(c => /series-pressure/.test(c)).length === 2 && zh.polyClasses.filter(c => /series-velocity-magnitude/.test(c)).length === 2 && zh.pts.every(n => n === 3), zh);
  check('zh_fields_latest_and_labels', zh.text.includes('wake · pressure') && zh.text.includes('103 Pa') && zh.text.includes('near-wall') && zh.text.includes('53.0 Pa') && zh.text.includes('物理时间 t (s)') && zh.aria.includes('wake pressure'), zh);
  check('zh_fields_no_overflow_and_help', zh.overflow <= 1 && zh.help, { overflow: zh.overflow, help: zh.help });
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await sleep(350);
  const m390 = await ev("(() => { const blk = document.querySelector('.cfdwb-field-watch-block'); return { overflow: document.documentElement.scrollWidth - window.innerWidth, blk: blk ? Math.round(blk.getBoundingClientRect().width) : 0 }; })()");
  check('zh_fields_mobile_390_no_overflow', m390.overflow <= 1 && m390.blk > 0, m390);
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await ev("(() => { const b = [...document.querySelectorAll('button')].find(x => x.innerText.includes('返回任务列表')); if (b) b.click(); return true; })()");
  await waitFor("document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length === 2");
  await sleep(250);
  check('open_empty_job', await clickCard('QA 无探针采样夹具'));
  await waitFor("!!document.querySelector('.cfdwb-detail-title') && document.body.innerText.includes('QA 无探针采样夹具')");
  await sleep(350);
  const empty = await ev(fieldInfo);
  check('empty_fields_state_no_fake_curve', empty.present && empty.polys === 0 && empty.empty.length === 1 && empty.empty[0].includes('等待按步采样的探针数据') && empty.chips.length === 0, empty);
  await ev("(() => { const b = [...document.querySelectorAll('button')].find(x => x.innerText.includes('返回任务列表')); if (b) b.click(); return true; })()");
  await waitFor("document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length === 2");
  await sleep(250);
  await send('Page.navigate', { url: 'http://127.0.0.1:' + env.QA_HTTP_PORT + '/index.html?lang=en-US&t=' + Date.now() + '#tab=tasks' });
  await sleep(1500);
  try {
    await waitFor("document.readyState === 'complete' && !!document.querySelector('.cfdwb-root') && document.body.innerText.includes('QA 实时流场探针夹具')", 8000);
  } catch (e) {
    report.enNavDebug = await ev("({ state: document.readyState, root: !!document.querySelector('.cfdwb-root'), cards: document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length, has: document.body.innerText.includes('QA 实时流场探针夹具'), body: document.body.innerText.slice(0, 700), url: location.href })").catch((x) => String(x));
    report.enNavDebug.errors = report.pageErrors;
    report.enNavDebug.api = await ev("fetch('http://127.0.0.1:8765/api/jobs?status=all&limit=20&order=updated').then(r => r.text()).then(t => t.slice(0, 260))").catch((x) => String(x));
    report.enNavDebug.tail = await ev("document.body.innerText.slice(700, 1900)").catch((x) => String(x));
    throw e;
  }
  await sleep(300);
  check('open_fields_job_en', await clickCard('QA 实时流场探针夹具'));
  await waitFor("!!document.querySelector('.cfdwb-field-watch-block')");
  await sleep(300);
  const en = await ev(fieldInfo);
  check('en_fields_block', en.present && en.title.includes('Live flow-field probes') && en.text.includes('Samples') && en.text.includes('Physical time t (s)') && en.overflow <= 1, en);
  check('no_page_errors', report.pageErrors.length === 0, report.pageErrors);
} catch (e) {
  report.failures.push({ name: 'driver_exception', detail: String(e && e.stack || e) + ' DEBUG=' + JSON.stringify(report.enNavDebug || null) });
}
try { fs.writeFileSync(env.QA_OUT_JSON, JSON.stringify(report)); } catch (e) {}
try { if (ws) ws.close(); } catch (e) {}
try { edge.kill(); } catch (e) {}
process.exit(report.failures.length ? 1 : 0);
"""


def _live_harness_html(api_port):
    """Minimal local harness for this test: routes /api to the temp API server."""
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>CFDAutoPipe live field-watch QA harness</title>
<link rel="icon" href="data:,">
<style>
  html, body { margin: 0; padding: 0; width: 100%; min-height: 100%; background: #F3F5FB; }
  #root { width: 100%; min-height: 100vh; }
  #root > div { height: auto !important; overflow: visible !important; min-height: 100vh; }
</style>
</head>
<body>
<div id="root"></div>
<script src="/react.production.min.js"></script>
<script src="/react-dom.production.min.js"></script>
<script>
(function () {
  var API_PORT = __API_PORT__;
  var realFetch = window.fetch.bind(window);
  var registrations = {};
  var mainComponent = null;
  window.__ModuleLoader__ = {
    load: function (mod) {
      registrations[mod.id] = mod.factory(function (name) {
        if (name === 'react') return window.React;
        throw new Error('QA harness require: unsupported module ' + name);
      });
    }
  };
  window.fetch = function (url, options) {
    var u = String(url);
    if (u.indexOf('http://127.0.0.1:8765/api/') === 0) {
      u = 'http://127.0.0.1:' + API_PORT + u.slice('http://127.0.0.1:8765'.length);
    }
    return realFetch(u, options);
  };
  var script = document.createElement('script');
  script.src = '/client.js?t=' + Date.now();
  script.onload = function () {
    var mod = registrations['@local/cfd-workbench'];
    if (!mod || !mod.apply) throw new Error('module did not register');
    var ctx = {
      get: function () { return undefined; },
      slots: {
        inject: function (key, cb) { return cb(); },
        register: function (def, component) {
          if (def.name === 'main') mainComponent = component;
          return function () {};
        }
      }
    };
    mod.apply(ctx);
    if (!mainComponent) throw new Error('main component not registered');
    ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(mainComponent));
  };
  script.onerror = function () { throw new Error('failed to load /client.js'); };
  document.body.appendChild(script);
})();
</script>
</body>
</html>
""".replace("__API_PORT__", str(int(api_port)))


def test_browser_edge_live_field_section_real_react():
    """Isolated headless-Edge check of the real DetailView fields block.

    Skips cleanly if Edge or the bundled React runtime is unavailable; writes
    only to a temp directory and uses synthetic QA jobs (never real Fluent).
    """
    sys.path.insert(0, str(ROOT / "tests"))
    import test_public_workbench_ui as UIPUB

    edge = UIPUB._find_edge()
    react, react_dom = UIPUB._find_react_assets()
    if not (NODE and edge and react and react_dom):
        print("  SKIP browser live-field test (needs node + Edge + bundled React runtime):",
              {"node": bool(NODE), "edge": edge, "react": bool(react and react_dom)})
        return
    import threading
    from datetime import datetime, timedelta, timezone
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    with tempfile.TemporaryDirectory(prefix="cfdwb_fields_qa_",
                                     ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        store = tmp / "store"
        data = tmp / "data"
        (data / "runs").mkdir(parents=True)
        now = datetime.now(timezone.utc)

        def iso(ago):
            return (now - timedelta(seconds=ago)).isoformat(timespec="seconds")

        def meta(job_id, title):
            return {
                "job_id": job_id, "study_id": "study_" + job_id, "route": "B",
                "study_title": title, "goal_summary": "仅用于隔离 UI 测试的合成任务",
                "case_id": "case_" + job_id, "case_label": "case",
                "mesh": {"label": "QA mesh", "sha256": "a" * 64, "cells": 10},
                "owner_label": "qa", "status": "running", "approval": {"required": False},
                "budget_summary": {"iterations_per_case": 5},
                "heartbeat_interval_s": 10, "stale_after_s": 600,
                "limitations": ["合成夹具：仅供隔离测试"],
            }

        w = JP.ProgressWriter(store, meta=meta("qa_fields_live_001", "QA 实时流场探针夹具"),
                              clock=lambda: now - timedelta(seconds=2))
        w.job_created(status="running", ts=iso(20))
        w.status_changed("running", ts=iso(20))
        w.stage_started("iterate", progress={"kind": "determinate", "current": 0,
                                             "target": 5, "unit": "iterations"}, ts=iso(18))
        for step in (1, 2, 3):
            rows = []
            for pn, base in (("wake", 100.0), ("near-wall", 50.0)):
                for vn, mul, unit in (("pressure", 1.0, "Pa"),
                                      ("velocity-magnitude", 0.5, "m/s")):
                    rows.append({"step": step, "time_s": round(step * 0.01, 4), "probe": pn,
                                 "variable": vn, "value": base + mul * step, "unit": unit})
            w.sample_batch(
                residuals={"continuity": [0.1 / (step + 1)]}, iteration=step, ts=iso(15 - step),
                fields={"rows": rows,
                        "probes": [{"name": "wake", "x": 2.0, "y": 0.0, "z": 0.0},
                                   {"name": "near-wall", "x": 0.5, "y": 0.0, "z": 0.0}],
                        "variables": ["pressure", "velocity-magnitude"],
                        "units": {"pressure": "Pa", "velocity-magnitude": "m/s"},
                        "sampling_source": "pyfluent.fields.field_data.point_surface"})
        w.stage_progress("iterate", {"kind": "determinate", "current": 3, "target": 5}, ts=iso(10))
        w.heartbeat(ts=iso(2))

        we = JP.ProgressWriter(store, meta=meta("qa_fields_empty_002", "QA 无探针采样夹具"),
                               clock=lambda: now - timedelta(seconds=2))
        we.job_created(status="running", ts=iso(20))
        we.status_changed("running", ts=iso(20))
        we.stage_started("iterate", progress={"kind": "determinate", "current": 1,
                                              "target": 5}, ts=iso(18))
        we.sample_batch(residuals={"continuity": [0.2]}, iteration=1, ts=iso(15))
        we.heartbeat(ts=iso(2))

        env_patch = {"CFDAUTOPIPE_JOB_STORE_DIR": str(store),
                     "CFDAUTOPIPE_ANS_RUNS_DIR": str(tmp / "ansr"),
                     "CFDAUTOPIPE_JOB_FOCUS_FILE": str(data / "job_focus.json")}
        saved_env = {k: os.environ.get(k) for k in env_patch}
        os.environ.update(env_patch)
        api_srv = static_srv = None
        api_thread = static_thread = None
        try:
            with mock.patch.object(W, "_central_data_root", lambda *a, **k: data):
                api_srv = W.make_server("127.0.0.1", 0)
                api_port = api_srv.server_address[1]
                api_thread = threading.Thread(target=api_srv.serve_forever,
                                              kwargs={"poll_interval": 0.05}, daemon=True)
                api_thread.start()
                client_bytes = CLIENT.read_bytes()
                react_bytes = react.read_bytes()
                react_dom_bytes = react_dom.read_bytes()
                harness = _live_harness_html(api_port).encode("utf-8")

                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, fmt, *args):
                        pass

                    def do_GET(self):  # noqa: N802
                        path = self.path.split("?")[0]
                        if path in ("/", "/index.html"):
                            body, ctype = harness, "text/html; charset=utf-8"
                        elif path == "/client.js":
                            body, ctype = client_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react.production.min.js":
                            body, ctype = react_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react-dom.production.min.js":
                            body, ctype = react_dom_bytes, "text/javascript; charset=utf-8"
                        else:
                            self.send_response(404); self.end_headers(); return
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(body)

                static_srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                http_port = static_srv.server_address[1]
                static_thread = threading.Thread(target=static_srv.serve_forever,
                                                 kwargs={"poll_interval": 0.05}, daemon=True)
                static_thread.start()
                driver = tmp / "fields_browser_driver.mjs"
                driver.write_text(_LIVE_FIELD_BROWSER_DRIVER, encoding="utf-8")
                out_json = tmp / "browser_report.json"
                env = dict(os.environ)
                env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "QA_EDGE": edge,
                            "QA_HTTP_PORT": str(http_port), "QA_CDP_PORT": str(UIPUB._free_port()),
                            "QA_OUT_JSON": str(out_json),
                            "QA_PROFILE_DIR": str(tmp / "edge-profile")})
                proc = subprocess.run([NODE, str(driver)], cwd=str(tmp), env=env,
                                      capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=60)
                report = None
                if out_json.is_file():
                    report = json.loads(out_json.read_text(encoding="utf-8"))
                assert report is not None, (proc.stdout[-1200:], proc.stderr[-1500:])
                assert proc.returncode == 0 and not report.get("failures"), (
                    json.dumps(report.get("failures"), ensure_ascii=False)[:3000])
                assert not report.get("pageErrors"), report["pageErrors"]
                required = ("open_fields_job", "zh_fields_block_real_samples",
                            "zh_fields_latest_and_labels", "zh_fields_no_overflow_and_help",
                            "zh_fields_mobile_390_no_overflow", "open_empty_job",
                            "empty_fields_state_no_fake_curve", "open_fields_job_en",
                            "en_fields_block", "no_page_errors")
                checks = report.get("checks", {})
                missing = [n for n in required if not (isinstance(checks.get(n), dict)
                                                       and checks[n].get("ok") is True)]
                assert not missing, missing
                print("  ok  headless Edge live-field section: %d checks passed (temp data, synthetic jobs)" % len(checks))
        finally:
            for srv in (static_srv, api_srv):
                if srv is not None:
                    try:
                        srv.shutdown(); srv.server_close()
                    except Exception:  # noqa: BLE001
                        pass
            for th in (static_thread, api_thread):
                if th is not None:
                    th.join(timeout=3)
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all live field-watch tests passed ({len(fns)})")
