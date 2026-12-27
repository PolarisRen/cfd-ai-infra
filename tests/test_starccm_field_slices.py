"""Offline, fully isolated tests for STAR-CCM+ final-export field-slice backfill.

No STAR-CCM+ process is started here; all job stores, run dirs, `.sim` files
and CSVs live in temporary directories and are synthetic.  Real headless
verification records (if any) are not distributed with this public repository.

Run:
    python tests/test_starccm_field_slices.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import struct
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import field_slices as FS  # noqa: E402
from cfdautopipe import field_slices_backfill as FB  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import starccm_field_slices as SFS  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402

JOB_ID = "run_20260101T000000_sc0001"
BOUNDS = (-1.0, 2.0, -1.0, 1.0, -0.5, 0.5)
CENTER = (0.5, 0.0, 0.0)


def _png_size(raw: bytes):
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert raw[12:16] == b"IHDR"
    return struct.unpack(">II", raw[16:24])


def _make_job(data_root: Path, job_id: str = JOB_ID) -> Path:
    store = data_root / "job_progress"
    ts0 = "2026-01-01T00:00:00+08:00"
    ts1 = "2026-01-01T00:00:05+08:00"
    w = JP.ProgressWriter(store_dir=str(store), job_id=job_id, meta={
        "job_id": job_id, "study_id": "unit_study", "route": "B",
        "case_id": "unit_case", "status": "running", "started_at": ts0})
    w.job_created(status="running", ts=ts0)
    w.job_finished("completed", ts=ts1,
                   outcome={"grade": "unconverged", "convergence_claimed": False,
                            "verification_level": "CUSTOM_RUN_LIFECYCLE"})
    return store / job_id


def _fake_macro_export(sim_path, out_dir, *, home=None, timeout_s=SFS.DEFAULT_TIMEOUT_S,
                       planes=None, center=None, dimension="3d"):
    """Write STAR-shaped CSV + manifest without launching STAR-CCM+."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dim = "2d" if str(dimension or "3d").lower() == "2d" else "3d"
    planes_list = SFS.normalize_planes(planes, dimension=dim)
    center_vals = list(CENTER) if center is None else [float(c) for c in center]
    planes_out = []
    for p in planes_list:
        sid, axis = p["id"], p["axis"]
        ai = "xyz".index(axis)
        pos = center_vals[ai] if p["position"] is None else float(p["position"])
        # 16 x 12 real-shaped sample grid on the plane, with one deliberate empty
        # bin region (only when z-plane spans both x and y) to exercise nulls.
        u_axis = {"x": "y", "y": "x", "z": "x"}[axis]
        v_axis = {"x": "z", "y": "z", "z": "y"}[axis]
        ui, vi = "xyz".index(u_axis), "xyz".index(v_axis)
        bounds = BOUNDS
        ulo, uhi = bounds[2 * ui], bounds[2 * ui + 1]
        vlo, vhi = bounds[2 * vi], bounds[2 * vi + 1]
        rows = []
        nu, nv = 18, 14
        for j in range(nv):
            for i in range(nu):
                # leave a 6x6 block unsampled for the z plane to verify nulls
                if axis == "z" and 6 <= i <= 11 and 4 <= j <= 9:
                    continue
                u = ulo + (i + 0.5) / nu * (uhi - ulo)
                v = vlo + (j + 0.5) / nv * (vhi - vlo)
                coords = [0.0, 0.0, 0.0]
                coords[ai] = pos
                coords[ui] = u
                coords[vi] = v
                vm = 1.0 + 0.1 * i + 0.05 * j
                pr = 100.0 + 2.0 * i - 3.0 * j
                rows.append([coords[0], vm, pr, coords[0], coords[1], coords[2]])
        csv_name = f"{sid}.csv"
        with (out / csv_name).open("w", encoding="utf-8", newline="") as fh:
            wr = csv.writer(fh, quoting=csv.QUOTE_MINIMAL)
            wr.writerow(["Position (m)", "Velocity: Magnitude (m/s)", "Pressure (Pa)",
                         "X (m)", "Y (m)", "Z (m)"])
            for r in rows:
                wr.writerow([repr(x) for x in r])
        planes_out.append({
            "id": sid, "axis": axis,
            "plane": {"x": "yz", "y": "zx", "z": "xy"}[axis],
            "normal": [1.0 if axis == a else 0.0 for a in ("x", "y", "z")],
            "position": pos, "origin": [pos if a == axis else center_vals[i] for i, a in enumerate("xyz")],
            "status": "ok", "error": None, "csv": csv_name,
            "csv_bytes": (out / csv_name).stat().st_size, "rows": len(rows),
            "columns": ["Position (m)", "Velocity: Magnitude (m/s)", "Pressure (Pa)",
                        "X (m)", "Y (m)", "Z (m)"],
            "column_index": {"x": 3, "y": 4, "z": 5,
                             "velocity-magnitude": 1, "pressure": 2},
            "extract_vertex_data": False,
        })
    manifest = {
        "schema": SFS.EXPORT_SCHEMA, "status": "ok", "error": None,
        "star_version": "{'ReleaseNumber': '18.04.008', 'PresentationVersion': '2306'}",
        "sim_file": Path(sim_path).name, "sim_bytes": Path(sim_path).stat().st_size,
        "opened_existing_simulation": True, "saved_simulation": False,
        "solver_iterations": 0, "mesher_runs": 0, "dimension": dim,
        "center": center_vals, "center_source": "fv_region_extents",
        "bounds": list(BOUNDS), "regions": ["fluid"], "representation": "Volume Mesh",
        "field_functions": {"velocity-magnitude": "VelocityMagnitude",
                            "pressure": "Pressure", "position": "Position"},
        "planes": planes_out, "errors": [],
        "generated_at": "2026-01-02T03:04:05+08:00", "elapsed_ms": 1,
    }
    (out / "macro_field_slices.json").write_text(json.dumps(manifest), encoding="utf-8")
    return {"ok": True, "status": "ok", "manifest": manifest,
            "process": {"exit_code": 0, "timed_out": False, "elapsed_s": 0.01,
                        "stdout_sha256": "0" * 64, "stderr_sha256": "0" * 64},
            "sim_before": {"sha256": FB._sha256_file(Path(sim_path))},
            "sim_unchanged": True, "macro_sha256": "1" * 64}


def test_normalize_planes_defaults_and_validation():
    p3 = SFS.normalize_planes(None, dimension="3d")
    assert [(p["id"], p["axis"], p["position"]) for p in p3] == [
        ("x_mid", "x", None), ("y_mid", "y", None), ("z_mid", "z", None)]
    p2 = SFS.normalize_planes(None, dimension="2d")
    assert p2 == [{"id": "xy_plane", "axis": "z", "position": None}]
    custom = SFS.normalize_planes("x:1.5,y_mid:y:center,wake:z:0.25", dimension="3d")
    assert custom == [
        {"id": "x_mid", "axis": "x", "position": 1.5},
        {"id": "y_mid", "axis": "y", "position": None},
        {"id": "wake", "axis": "z", "position": 0.25},
    ]
    for bad in ("q", "x:notanumber", "x:nan", "bad id:x:0", "dup:x:0,dup:y:0", "x:x:0:x:1"):
        try:
            SFS.normalize_planes(bad)
        except SFS.StarCCMFieldSlicesError:
            pass
        else:
            raise AssertionError(f"invalid planes accepted: {bad!r}")
    for bad in (0, True, 97, "96"):
        try:
            SFS._resolve_max_grid(bad)
        except SFS.StarCCMFieldSlicesError:
            pass
        else:
            raise AssertionError(f"invalid max_grid accepted: {bad!r}")
    for bad in (1, 5000, "x", float("nan")):
        try:
            SFS._resolve_timeout(bad)
        except SFS.StarCCMFieldSlicesError:
            pass
        else:
            raise AssertionError(f"invalid timeout accepted: {bad!r}")


def test_read_xyz_csv_and_binning_keeps_nulls():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        p = tmp / "z.csv"
        with p.open("w", encoding="utf-8", newline="") as fh:
            wr = csv.writer(fh)
            wr.writerow(["Position (m)", "Velocity: Magnitude (m/s)", "Pressure (Pa)",
                         "X (m)", "Y (m)", "Z (m)"])
            wr.writerow(["0", "1.0", "10", "0", "0", "0"])
            wr.writerow(["1", "2.0", "20", "1", "0", "0"])
            wr.writerow(["0", "3.0", "30", "0", "1", "0"])
            wr.writerow(["1", "4.0", "40", "1", "1", "0"])
        parsed = SFS.read_xyz_csv(p)
        assert parsed["rows"] == 4 and parsed["columns"]["x"] == "X (m)"
        assert parsed["variables"]["velocity-magnitude"] == [1.0, 2.0, 3.0, 4.0]
        bins = SFS._prepare_bins(parsed["x"], parsed["y"], 8)
        assert (bins["nx"], bins["ny"]) == (4, 4)  # sparse: grid shrinks to >=4 per side
        agg = SFS._aggregate_values(parsed["variables"]["velocity-magnitude"], bins)
        assert agg["available"] is True and agg["sample_count"] == 4
        assert agg["min"] == 1.0 and agg["max"] == 4.0
        # 4 samples occupy only 4 of 16 bins -> other bins stay null, never 0
        flat = [v for row in agg["values"] for v in row]
        assert sum(1 for v in flat if v is None) == 12
        assert sorted(v for v in flat if v is not None) == [1.0, 2.0, 3.0, 4.0]

        # bad rows fail closed
        bad = tmp / "bad.csv"
        bad.write_text('"X (m)","Y (m)","Z (m)"\n0,oops,0\n', encoding="utf-8")
        try:
            SFS.read_xyz_csv(bad)
        except SFS.StarCCMFieldSlicesError as exc:
            assert "invalid numeric value" in str(exc)
        else:
            raise AssertionError("non-numeric CSV row must fail closed")


def test_build_doc_pngs_and_provenance_shape():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sim = tmp / "external_sphere.sim"
        sim.write_bytes(b"fake sim bytes")
        export_dir = tmp / "export"
        export_dir.mkdir()
        exp = _fake_macro_export(sim, export_dir)
        built = SFS.build_doc_from_exports(
            exp["manifest"], export_dir, tmp / "job" / "field_slices",
            name="unit_case", max_grid=24, generated_at="2026-01-02T03:04:05+08:00",
            job_id=JOB_ID, sim_rel="external_sphere.sim",
            sim_sha256=FB._sha256_file(sim), sim_bytes=sim.stat().st_size,
            macro_sha256="a" * 64, dimension="3d",
            planes_requested=SFS.normalize_planes(None, dimension="3d"))
        doc = built["doc"]
        assert doc["schema"] == FS.FIELD_SLICES_SCHEMA
        assert doc["status"] == "sampled" and doc["driver"] == "starccm"
        assert doc["policy"] == "default_3d_three_orthogonal"
        assert doc["source"] == SFS.BACKFILL_SOURCE
        assert doc["source_stage"] == "final_result"
        assert doc["realtime"] is False and doc["live_step"] is False
        assert doc["center"] == list(CENTER)
        assert len(doc["slices"]) == 3
        assert [s["id"] for s in doc["slices"]] == ["x_mid", "y_mid", "z_mid"]
        assert [s["axis"] for s in doc["slices"]] == ["x", "y", "z"]
        for s in doc["slices"]:
            assert s["status"] == "ok" and s["sample_count"] > 0
            assert s["nx"] <= 24 and s["ny"] <= 24 and s["nx"] >= 4 and s["ny"] >= 4
            for var in SFS.BACKFILL_VARIABLES:
                vi = s["variables"][var]
                assert vi["available"] is True and vi["unit"] == FS.WATCH_VARIABLES[var]["unit"]
                assert len(vi["values"]) == s["ny"] and len(vi["values"][0]) == s["nx"]
                png_path = tmp / "job" / vi["png"]["file"]
                raw = png_path.read_bytes()
                assert hashlib.sha256(raw).hexdigest() == vi["png"]["sha256"]
                assert _png_size(raw)[0] > 100
        # z plane deliberately omitted samples -> some bins stay null
        zvals = doc["slices"][2]["variables"]["velocity-magnitude"]["values"]
        assert any(v is None for row in zvals for v in row)
        assert doc["slices"][2]["variables"]["velocity-magnitude"]["binned_count"] < \
            doc["slices"][2]["nx"] * doc["slices"][2]["ny"]
        prov = doc["provenance"]
        assert prov["kind"] == SFS.BACKFILL_SOURCE and prov["driver"] == "starccm"
        assert prov["realtime"] is False and prov["live_step"] is False
        assert prov["sim"]["sha256"] == FB._sha256_file(sim)
        assert len(prov["source_csv"]) == 3 and len(prov["outputs"]) == 6
        # API-safe summary carries URLs but no absolute host paths
        summ = built["summary"]
        assert summ["available"] is True and summ["status"] == "sampled"
        assert summ["driver"] == "starccm" and summ["realtime"] is False
        for s in summ["slices"]:
            for vn, vi in s["variables"].items():
                assert vi["png"]["url"].startswith(f"/api/jobs/{JOB_ID}/field_slices/")
                assert vi["png"]["url"].endswith(".png")
        blob = json.dumps(summ)
        assert str(tmp) not in blob and "\\\\" not in blob
        # the summary survives the job_progress whitelist unchanged in key fields
        cleaned = JP._clean_slice_summary(summ)
        assert cleaned["available"] is True and cleaned["status"] == "sampled"
        assert cleaned["driver"] == "starccm" and cleaned["source"] == SFS.BACKFILL_SOURCE
        assert cleaned["source_stage"] == "final_result" and cleaned["supported"] is True
        assert len(cleaned["slices"]) == 3
        assert cleaned["slices"][0]["variables"]["pressure"]["png"]["url"].startswith("/api/jobs/")


def test_backfill_job_end_to_end_with_fake_export():
    orig = SFS.export_field_slices_from_sim
    try:
        SFS.export_field_slices_from_sim = _fake_macro_export
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            data_root = tmp / "data"
            job_dir = _make_job(data_root)
            run_dir = tmp / "run"
            run_dir.mkdir()
            sim = run_dir / "external_sphere.sim"
            sim.write_bytes(b"unit test sim content")
            (run_dir / "result.json").write_text("{}", encoding="utf-8")
            old_progress = (job_dir / "progress.jsonl").read_bytes()
            old_meta = (job_dir / "job_meta.json").read_bytes()
            old_sim = sim.read_bytes()
            old_result = (run_dir / "result.json").read_bytes()

            res = SFS.backfill_job_from_starccm_sim(
                job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
                sim_rel="external_sphere.sim", name="unit_case",
                max_grid=24, now="2026-01-02T03:04:05+08:00")
            assert res["ok"] and res["status"] == "backfilled" and res["appended"] is True
            assert res["event_seq"] == 3
            new_progress = (job_dir / "progress.jsonl").read_bytes()
            assert new_progress.startswith(old_progress) and len(new_progress) > len(old_progress)
            assert (job_dir / "job_meta.json").read_bytes() == old_meta
            assert sim.read_bytes() == old_sim
            assert (run_dir / "result.json").read_bytes() == old_result
            assert res["read_only"]["sim_unchanged"] is True
            assert res["read_only"]["run_dir_unchanged"] is True
            last = json.loads(new_progress.splitlines()[-1])
            assert last["type"] == "field_slices" and last["seq"] == 3
            assert len(new_progress.splitlines()[-1]) <= SFS.MAX_EVENT_LINE_BYTES

            # existing JobStore/API projection sees real sampled slices
            det = JP.JobStore(data_root=data_root).get_job(JOB_ID)
            mfs = det["job"]["metrics"]["field_slices"]
            assert mfs["available"] is True and mfs["status"] == "sampled"
            assert mfs["driver"] == "starccm" and mfs["source"] == SFS.BACKFILL_SOURCE
            assert mfs["source_stage"] == "final_result"
            assert mfs["supported"] is True and mfs["realtime"] is False and mfs["live_step"] is False
            assert len(mfs["slices"]) == 3
            assert [s["axis"] for s in mfs["slices"]] == ["x", "y", "z"]
            assert mfs["slices"][0]["sample_count"] == 18 * 14
            # PNGs are served by the existing read-only API helper
            for s in mfs["slices"]:
                for vn, vi in s["variables"].items():
                    url = vi["png"]["url"]
                    fname = url.rsplit("/", 1)[-1]
                    got = W.job_field_slice_png(JOB_ID, fname, data_root=data_root)
                    assert got.get("ok") is True and got.get("content_type") == "image/png"
                    assert got.get("sha256") == vi["png"]["sha256"]
                    assert _png_size(got["bytes"])[0] > 100
            # full grid JSON artifact exists; metrics contain no grids/absolute paths
            art = mfs["artifact"]["file"]
            doc = json.loads((job_dir / art).read_text(encoding="utf-8"))
            assert len(doc["slices"]) == 3 and doc["status"] == "sampled"
            assert "values" not in json.dumps(mfs) and str(tmp) not in json.dumps(mfs)
            manifest = json.loads((job_dir / "field_slices" / "starccm_backfill_manifest.json")
                                  .read_text(encoding="utf-8"))
            assert manifest["read_only"]["sim_unchanged"] is True
            assert manifest["read_only"]["run_dir_unchanged"] is True
            assert manifest["source"] == SFS.BACKFILL_SOURCE and manifest["driver"] == "starccm"
            assert manifest["progress"]["before_sha256"] == hashlib.sha256(old_progress).hexdigest()
            assert (job_dir / "field_slices" / "starccm_export" / "macro_field_slices.json").is_file()
            assert (job_dir / "field_slices" / "starccm_export" / "x_mid.csv").is_file()

            # idempotent second call: no new event, bytes unchanged
            again = SFS.backfill_job_from_starccm_sim(
                job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
                sim_rel="external_sphere.sim", name="unit_case", max_grid=24)
            assert again["status"] == "already_backfilled" and again["appended"] is False
            assert (job_dir / "progress.jsonl").read_bytes() == new_progress
            # different config (max_grid) must refuse instead of silently replacing
            try:
                SFS.backfill_job_from_starccm_sim(
                    job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
                    sim_rel="external_sphere.sim", name="unit_case", max_grid=32)
            except SFS.StarCCMFieldSlicesError as exc:
                assert "refusing to overwrite" in str(exc)
            else:
                raise AssertionError("different config must refuse to overwrite existing backfill")
            assert (job_dir / "progress.jsonl").read_bytes() == new_progress
    finally:
        SFS.export_field_slices_from_sim = orig


def test_backfill_refuses_when_live_or_fluent_slices_exist():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_id = "run_20260101T000000_sc0002"
        store = data_root / "job_progress"
        w = JP.ProgressWriter(store_dir=str(store), job_id=job_id, meta={
            "job_id": job_id, "study_id": "unit_study", "route": "B",
            "case_id": "unit_case", "status": "running",
            "started_at": "2026-01-01T00:00:00+08:00"})
        w.job_created(status="running", ts="2026-01-01T00:00:00+08:00")
        # Simulate a job that already has a sampled Fluent/live field_slices event.
        w.field_slices({
            "available": True, "status": "sampled", "driver": "fluent", "supported": True,
            "dimension": "3d", "variables": ["velocity-magnitude", "pressure"],
            "slices": [{"id": "z_mid", "axis": "z", "status": "ok", "nx": 8, "ny": 8,
                        "variables": {"pressure": {"available": True, "unit": "Pa",
                                                   "min": 0.0, "max": 1.0, "mean": 0.5,
                                                   "sample_count": 4, "binned_count": 4}}}],
        }, ts="2026-01-01T00:00:03+08:00")
        w.job_finished("completed", ts="2026-01-01T00:00:05+08:00",
                       outcome={"grade": "unconverged", "convergence_claimed": False,
                                "verification_level": "CUSTOM_RUN_LIFECYCLE"})
        job_dir = store / job_id
        run_dir = tmp / "run"
        run_dir.mkdir()
        (run_dir / "external_sphere.sim").write_bytes(b"sim")
        old = (job_dir / "progress.jsonl").read_bytes()
        try:
            SFS.backfill_job_from_starccm_sim(
                job_dir=job_dir, run_dir=run_dir, job_id=job_id,
                sim_rel="external_sphere.sim")
        except SFS.StarCCMFieldSlicesError as exc:
            assert "already has a sampled field_slices event" in str(exc)
        else:
            raise AssertionError("existing sampled event must not be overwritten")
        assert (job_dir / "progress.jsonl").read_bytes() == old
        assert not (job_dir / "field_slices").exists()


def test_backfill_refuses_unsafe_or_missing_inputs():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_id = "run_20260101T000000_sc0003"
        job_dir = _make_job(data_root, job_id)
        run_dir = tmp / "run"
        run_dir.mkdir()
        outside = tmp / "outside.sim"
        outside.write_bytes(b"outside")
        (run_dir / "real.sim").write_bytes(b"sim")
        old = (job_dir / "progress.jsonl").read_bytes()
        for rel in ("../outside.sim", str(outside), "missing.sim", "real.txt"):
            try:
                SFS.backfill_job_from_starccm_sim(
                    job_dir=job_dir, run_dir=run_dir, job_id=job_id, sim_rel=rel)
            except SFS.StarCCMFieldSlicesError:
                pass
            else:
                raise AssertionError(f"unsafe/missing sim_rel accepted: {rel!r}")
        assert (job_dir / "progress.jsonl").read_bytes() == old
        assert not (job_dir / "field_slices").exists()


def test_export_fail_closed_on_missing_manifest_timeout_and_sim_change():
    import cfdautopipe.starccm_sphere as SP

    orig_run = SP._run_bounded
    orig_home = SP.resolve_starccm_home
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "fakehome"
            launcher = home / "star" / "bin" / "starccm+.bat"
            launcher.parent.mkdir(parents=True)
            launcher.write_text("@echo off\n", encoding="utf-8")
            sim = tmp / "case.sim"
            sim.write_bytes(b"original sim")
            out = tmp / "out"
            SP.resolve_starccm_home = lambda explicit=None: home

            # (a) macro exits 0 but writes no manifest -> must raise
            def _no_manifest(cmd, cwd, env, timeout_s, prefix, **kw):
                (Path(cwd) / f"{prefix}_stdout.txt").write_text(
                    "CFDAUTOPIPE_FIELD_SLICES_STATUS=failed\n", encoding="utf-8")
                return {"exit_code": 0, "timed_out": False, "elapsed_s": 0.01}
            SP._run_bounded = _no_manifest
            try:
                SFS.export_field_slices_from_sim(sim, out, timeout_s=60)
            except SFS.StarCCMFieldSlicesError as exc:
                assert "produced no manifest" in str(exc)
            else:
                raise AssertionError("missing manifest must fail closed")

            # (b) timeout is a failure even if a stale/partial ok manifest exists
            def _timeout(cmd, cwd, env, timeout_s, prefix, **kw):
                (Path(cwd) / "macro_field_slices.json").write_text(
                    json.dumps({"schema": SFS.EXPORT_SCHEMA, "status": "ok", "planes": []}),
                    encoding="utf-8")
                return {"exit_code": 1, "timed_out": True, "elapsed_s": timeout_s}
            SP._run_bounded = _timeout
            try:
                SFS.export_field_slices_from_sim(sim, out, timeout_s=60)
            except SFS.StarCCMFieldSlicesError as exc:
                assert "timed out" in str(exc)
            else:
                raise AssertionError("timed-out export must fail closed")

            # (c) source .sim modified during export -> refuse result
            def _touch_sim(cmd, cwd, env, timeout_s, prefix, **kw):
                sim.write_bytes(b"changed sim")
                (Path(cwd) / "macro_field_slices.json").write_text(
                    json.dumps({"schema": SFS.EXPORT_SCHEMA, "status": "ok", "planes": []}),
                    encoding="utf-8")
                return {"exit_code": 0, "timed_out": False, "elapsed_s": 0.01}
            SP._run_bounded = _touch_sim
            try:
                SFS.export_field_slices_from_sim(sim, out, timeout_s=60)
            except SFS.StarCCMFieldSlicesError as exc:
                assert "source .sim changed" in str(exc)
            else:
                raise AssertionError("changed .sim must fail closed")

            # (d) macro manifest status failed -> clear error, no silent success
            def _failed(cmd, cwd, env, timeout_s, prefix, **kw):
                (Path(cwd) / "macro_field_slices.json").write_text(
                    json.dumps({"schema": SFS.EXPORT_SCHEMA, "status": "failed",
                                "errors": ["field function Pressure unavailable"]}),
                    encoding="utf-8")
                return {"exit_code": 0, "timed_out": False, "elapsed_s": 0.01}
            SP._run_bounded = _failed
            try:
                SFS.export_field_slices_from_sim(sim, out, timeout_s=60)
            except SFS.StarCCMFieldSlicesError as exc:
                assert "field function Pressure unavailable" in str(exc)
            else:
                raise AssertionError("failed macro manifest must raise")
    finally:
        SP._run_bounded = orig_run
        SP.resolve_starccm_home = orig_home


def _make_terminal_star_job(data_root: Path, job_id: str) -> Path:
    """Completed job whose terminal marker is the lifecycle's explicit not_sampled."""
    store = data_root / "job_progress"
    w = JP.ProgressWriter(store_dir=str(store), job_id=job_id, meta={
        "job_id": job_id, "study_id": "unit_study", "route": "B",
        "case_id": "unit_case", "status": "running",
        "started_at": "2026-01-01T00:00:00+08:00"})
    w.job_created(status="running", ts="2026-01-01T00:00:00+08:00")
    w.field_slices(FS.not_sampled_summary(
        "starccm_generic", "unsupported_starccm_field_slices",
        dimension="3d", supported=False), ts="2026-01-01T00:00:03+08:00")
    w.job_finished("completed", ts="2026-01-01T00:00:05+08:00",
                   outcome={"grade": "unconverged", "convergence_claimed": False,
                            "verification_level": "CUSTOM_RUN_LIFECYCLE"})
    return store / job_id


def test_auto_backfill_after_run_enabled_config_and_disable_paths():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_id = "run_20260101T000000_au0001"
        job_dir = _make_terminal_star_job(data_root, job_id)
        run_dir = tmp / "run"
        run_dir.mkdir()
        (run_dir / "case.sim").write_bytes(b"sim")
        old = (job_dir / "progress.jsonl").read_bytes()
        calls = []

        def fake_backfill(**kwargs):
            calls.append(kwargs)
            return {"ok": True, "status": "backfilled", "event_seq": 4,
                    "summary": {"available": True, "status": "sampled",
                                "driver": "starccm", "slices": []}}

        cfg = SimpleNamespace(dimension="3d", results=SimpleNamespace(
            field_slices={"enabled": True, "max_grid": 32,
                          "center": [0.1, 0.2, 0.3],
                          "planes": [{"id": "wake", "axis": "z", "position": 0.0}]}))
        res = SFS.auto_backfill_after_run(
            cfg, job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="case.sim", backfill_fn=fake_backfill)
        assert res["enabled"] is True and res["ok"] is True
        assert res["attempted"] is True and res["status"] == "backfilled"
        assert res["event_seq"] == 4 and res["summary"]["status"] == "sampled"
        assert len(calls) == 1
        c = calls[0]
        assert c["job_dir"] == job_dir and c["job_id"] == job_id
        assert c["run_dir"] == run_dir and c["sim_rel"] == "case.sim"
        assert c["max_grid"] == 32 and c["dimension"] == "3d"
        assert c["planes"] == [{"id": "wake", "axis": "z", "position": 0.0}]
        assert c["center"] == [0.1, 0.2, 0.3]
        assert c["timeout_s"] == SFS.AUTO_BACKFILL_TIMEOUT_S
        # The helper itself does not write progress; the injected backfill owns it.
        assert (job_dir / "progress.jsonl").read_bytes() == old

        # disabled in config -> no export call, no event, not_sampled remains
        def must_not_call(**kwargs):
            raise AssertionError("disabled config must not call the export")

        cfg_off = SimpleNamespace(dimension="3d", results=SimpleNamespace(
            field_slices={"enabled": False}))
        off = SFS.auto_backfill_after_run(
            cfg_off, job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="case.sim", backfill_fn=must_not_call)
        assert off["enabled"] is False and off["status"] == "disabled"
        assert off["attempted"] is False
        assert (job_dir / "progress.jsonl").read_bytes() == old
        mfs = JP.JobStore(data_root=data_root).get_job(job_id)["job"]["metrics"]["field_slices"]
        assert mfs["available"] is False and mfs["status"] == "not_sampled"
        assert mfs["slices"] == []

        # emergency env kill switch -> disabled without export
        old_env = os.environ.get(SFS.AUTO_BACKFILL_ENV)
        os.environ[SFS.AUTO_BACKFILL_ENV] = "0"
        try:
            env_off = SFS.auto_backfill_after_run(
                cfg, job_id=job_id, job_store_dir=data_root / "job_progress",
                run_dir=run_dir, sim_rel="case.sim", backfill_fn=must_not_call)
        finally:
            if old_env is None:
                os.environ.pop(SFS.AUTO_BACKFILL_ENV, None)
            else:
                os.environ[SFS.AUTO_BACKFILL_ENV] = old_env
        assert env_off["status"] == "disabled" and env_off["reason"] == "env_disabled"
        assert env_off["attempted"] is False

        # cfg without a results.field_slices attribute behaves as the enabled default
        calls.clear()
        default = SFS.auto_backfill_after_run(
            SimpleNamespace(dimension="3d"), job_id=job_id,
            job_store_dir=data_root / "job_progress", run_dir=run_dir,
            sim_rel="case.sim", backfill_fn=fake_backfill)
        assert default["enabled"] is True and default["status"] == "backfilled"
        assert len(calls) == 1 and calls[0]["max_grid"] == SFS.DEFAULT_MAX_GRID
        # explicit timeout is bounded and forwarded
        calls.clear()
        SFS.auto_backfill_after_run(
            cfg, job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="case.sim", timeout_s=45.0,
            backfill_fn=fake_backfill)
        assert calls[0]["timeout_s"] == 45.0


def test_auto_backfill_after_run_failure_records_unavailable_not_fake_sampled():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_id = "run_20260101T000000_au0002"
        job_dir = _make_terminal_star_job(data_root, job_id)
        run_dir = tmp / "run"
        run_dir.mkdir()
        (run_dir / "case.sim").write_bytes(b"sim")
        old_progress = (job_dir / "progress.jsonl").read_bytes()
        old_meta = (job_dir / "job_meta.json").read_bytes()

        def failing_backfill(**kwargs):
            raise SFS.StarCCMFieldSlicesError("Simulated STAR export timeout")

        cfg = SimpleNamespace(dimension="3d", results=SimpleNamespace(
            field_slices={"enabled": True}))
        res = SFS.auto_backfill_after_run(
            cfg, job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="case.sim", backfill_fn=failing_backfill)
        assert res["ok"] is False and res["status"] == "failed"
        assert res["attempted"] is True and res["reason"] == SFS.AUTO_FAILURE_REASON
        assert res["marker_appended"] is True
        assert res["summary"]["status"] == "unavailable"
        assert res["summary"]["available"] is False and res["summary"]["slices"] == []
        assert "Simulated STAR export timeout" in json.dumps(res["summary"])
        # job_meta and old events untouched; warning + unavailable event appended
        assert (job_dir / "job_meta.json").read_bytes() == old_meta
        new_progress = (job_dir / "progress.jsonl").read_bytes()
        assert new_progress.startswith(old_progress)
        evs = [json.loads(x) for x in new_progress.splitlines()]
        assert evs[-1]["type"] == "field_slices"
        assert evs[-1]["field_slices"]["status"] == "unavailable"
        assert evs[-1]["field_slices"]["driver"] == "starccm"
        assert evs[-2]["type"] == "warning"
        assert evs[-2]["code"] == "STARCCM_FIELD_SLICES_AUTO_FAILED"
        det = JP.JobStore(data_root=data_root).get_job(job_id)
        job = det["job"]
        assert job["status"] == "completed"      # run success/status unchanged
        mfs = job["metrics"]["field_slices"]
        assert mfs["available"] is False and mfs["status"] == "unavailable"
        assert mfs["driver"] == "starccm" and mfs["supported"] is True
        assert mfs["realtime"] is False and mfs["slices"] == []
        assert mfs["reason"] == SFS.AUTO_FAILURE_REASON
        assert "Simulated STAR export timeout" in json.dumps(mfs["errors"])
        blob = json.dumps(mfs)
        assert "png" not in blob and str(tmp) not in blob
        # Repeating the same failure is idempotent (no duplicate marker/warning).
        SFS.auto_backfill_after_run(
            cfg, job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="case.sim", backfill_fn=failing_backfill)
        assert (job_dir / "progress.jsonl").read_bytes() == new_progress


def test_auto_backfill_after_run_skips_when_no_writer_or_sim_and_never_raises():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_id = "run_20260101T000000_au0003"
        job_dir = _make_terminal_star_job(data_root, job_id)
        run_dir = tmp / "run"
        run_dir.mkdir()
        cfg = SimpleNamespace(dimension="3d", results=SimpleNamespace(
            field_slices={"enabled": True}))
        called = []

        def spy(**kwargs):
            called.append(kwargs)
            return {"ok": True, "status": "backfilled", "summary": {}}

        # No job writer / no job id -> skipped, never raises, no export launched.
        r1 = SFS.auto_backfill_after_run(cfg, job_id=None, job_store_dir=None,
                                         run_dir=run_dir, sim_rel="missing.sim",
                                         backfill_fn=spy)
        assert r1["status"] == "skipped" and r1["attempted"] is False and called == []
        r2 = SFS.auto_backfill_after_run(cfg, job_id=job_id, job_store_dir=None,
                                         run_dir=run_dir, sim_rel="missing.sim",
                                         backfill_fn=spy)
        assert r2["status"] == "skipped" and r2["reason"] == "job_store_unavailable"
        assert called == []
        # Missing .sim with a valid job store: no export; explicit unavailable marker.
        old = (job_dir / "progress.jsonl").read_bytes()
        r3 = SFS.auto_backfill_after_run(cfg, job_id=job_id,
                                         job_store_dir=data_root / "job_progress",
                                         run_dir=run_dir, sim_rel="missing.sim",
                                         backfill_fn=spy)
        assert r3["status"] == "skipped" and r3["reason"] == "sim_file_missing"
        assert r3["attempted"] is False and called == []
        assert r3["marker_appended"] is True and r3["summary"]["status"] == "unavailable"
        assert (job_dir / "progress.jsonl").read_bytes().startswith(old)
        mfs = JP.JobStore(data_root=data_root).get_job(job_id)["job"]["metrics"]["field_slices"]
        assert mfs["available"] is False and mfs["status"] == "unavailable"
        assert "sim_file_missing" in json.dumps(mfs)
        # Invalid field_slices config never breaks the finished run.
        bad = SFS.auto_backfill_after_run(
            SimpleNamespace(dimension="3d", results=SimpleNamespace(
                field_slices={"enabled": "yes"})),
            job_id=job_id, job_store_dir=data_root / "job_progress",
            run_dir=run_dir, sim_rel="missing.sim", backfill_fn=spy)
        assert bad["status"] == "skipped" and bad["reason"] == "invalid_field_slices_config"
        assert called == []


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all STAR-CCM+ field-slices tests passed ({len(fns)})")
