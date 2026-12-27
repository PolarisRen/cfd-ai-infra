"""Offline tests for read-only final-export backfill of default 2D field slices.

All job stores/CSVs are temporary; no real job store/run output is written.
Run:
    python tests/test_field_slices_backfill.py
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import field_slices as FS  # noqa: E402
from cfdautopipe import field_slices_backfill as FB  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402


JOB_ID = "run_20260101T000000_bf0001"


def _make_existing_job(data_root: Path) -> Path:
    """Create a minimal completed job through the real ProgressWriter."""
    store = data_root / "job_progress"
    ts0 = "2026-01-01T00:00:00+08:00"
    ts1 = "2026-01-01T00:00:05+08:00"
    w = JP.ProgressWriter(store_dir=str(store), job_id=JOB_ID, meta={
        "job_id": JOB_ID, "study_id": "unit_study", "route": "B",
        "case_id": "unit_case", "status": "running", "started_at": ts0})
    w.job_created(status="running", ts=ts0)
    w.job_finished("completed", ts=ts1,
                   outcome={"grade": "unconverged", "convergence_claimed": False,
                            "verification_level": "CUSTOM_RUN_LIFECYCLE"})
    return store / JOB_ID


def _write_bull_like_csv(path: Path):
    """Node samples over x[-1,2] y[0,2] with known functions."""
    rows = []
    node = 0
    for j in range(12):
        y = 2.0 * j / 11.0
        for i in range(21):
            x = -1.0 + 3.0 * i / 20.0
            node += 1
            p = 100.0 + 2.0 * x - 3.0 * y
            u = 1.0 + 0.1 * x
            v = -0.2 + 0.05 * y
            m = math.hypot(u, v) + 0.001  # small deliberate cross-check delta
            rows.append([node, x, y, p, u, v, m, 0.1, 0.2])
    with path.open("w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(["nodenumber", "x-coordinate", "y-coordinate", "pressure",
                     "x-velocity", "y-velocity", "velocity-magnitude",
                     "turb-kinetic-energy", "turb-diss-rate"])
        for r in rows:
            wr.writerow(r)
    return rows


def _write_rae_like_csvs(run_dir: Path):
    """Separate pressure/mag/x/y CSVs with identical node coordinates."""
    grid = []
    node = 0
    for j in range(9):
        y = -1.0 + 2.0 * j / 8.0
        for i in range(17):
            x = -2.0 + 4.0 * i / 16.0
            node += 1
            u = 2.0 + 0.05 * x
            v = -0.1 + 0.02 * y
            grid.append((node, x, y, 1000.0 + 5.0 * x + 7.0 * y,
                         math.hypot(u, v), u, v))
    specs = {
        "field_pressure.csv": ("pressure", 3),
        "field_velocity_magnitude.csv": ("velocity-magnitude", 4),
        "field_x_velocity.csv": ("x-velocity", 5),
        "field_y_velocity.csv": ("y-velocity", 6),
    }
    for fname, (col, idx) in specs.items():
        with (run_dir / fname).open("w", encoding="utf-8", newline="") as fh:
            wr = csv.writer(fh)
            wr.writerow(["nodenumber", "x-coordinate", "y-coordinate", col])
            for g in grid:
                wr.writerow([g[0], g[1], g[2], g[idx]])
    return grid


def _png_size(raw: bytes):
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert raw[12:16] == b"IHDR"
    return struct.unpack(">II", raw[16:24])


def test_backfill_single_csv_job_event_metrics_api_and_provenance():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_dir = _make_existing_job(data_root)
        run_dir = tmp / "run"
        run_dir.mkdir()
        csv_path = run_dir / "export_interior.csv"
        rows = _write_bull_like_csv(csv_path)
        src_hash = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        src_mtime = csv_path.stat().st_mtime_ns
        old_progress = (job_dir / "progress.jsonl").read_bytes()
        old_meta = (job_dir / "job_meta.json").read_bytes()

        ts = "2026-01-02T03:04:05+08:00"
        res = FB.backfill_job_from_exports(
            job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
            name="unit_bull_like", max_grid=16, now=ts,
            variables={
                "pressure": {"file": "export_interior.csv", "column": "pressure"},
                "velocity-magnitude": {"file": "export_interior.csv",
                                       "column": "velocity-magnitude"},
            },
            crosscheck={"mag_var": "velocity-magnitude",
                        "x": {"file": "export_interior.csv", "column": "x-velocity"},
                        "y": {"file": "export_interior.csv", "column": "y-velocity"}},
        )
        assert res["ok"] is True and res["status"] == "backfilled" and res["appended"] is True
        old_max_seq = max(json.loads(ln)["seq"] for ln in old_progress.splitlines() if ln.strip())
        assert res["event_seq"] == old_max_seq + 1
        # old progress bytes are an exact prefix (nothing deleted/modified)
        new_progress = (job_dir / "progress.jsonl").read_bytes()
        assert new_progress.startswith(old_progress) and len(new_progress) > len(old_progress)
        assert res["progress_before"]["sha256"] == hashlib.sha256(old_progress).hexdigest()
        assert res["progress_after"]["sha256"] == hashlib.sha256(new_progress).hexdigest()
        # source CSV and job meta untouched
        assert csv_path.stat().st_mtime_ns == src_mtime
        assert hashlib.sha256(csv_path.read_bytes()).hexdigest() == src_hash
        assert (job_dir / "job_meta.json").read_bytes() == old_meta
        # files created under job_dir/field_slices
        out_dir = job_dir / "field_slices"
        doc_path = out_dir / "unit_bull_like_field_slices.json"
        assert doc_path.is_file()
        assert (out_dir / "backfill_manifest.json").is_file()
        pngs = sorted(out_dir.glob("*.png"))
        assert len(pngs) == 2
        for p in pngs:
            raw = p.read_bytes()
            w, h = _png_size(raw)
            assert w >= 300 and h >= 100, (p.name, w, h)
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        assert doc["schema"] == FS.FIELD_SLICES_SCHEMA
        assert doc["source"] == "final_export_backfill" and doc["source_stage"] == "final_result"
        assert doc["driver"] == "fluent" and doc["realtime"] is False and doc["live_step"] is False
        assert doc["sampled_at"] == ts and doc["generated_at"] == ts
        sl = doc["slices"][0]
        assert sl["id"] == "xy_plane" and sl["axis"] == "z" and sl["plane"] == "xy"
        assert sl["position"] == 0.0 and sl["normal"] == [0.0, 0.0, 1.0]
        assert sl["axes"] == {"u": "x", "v": "y", "normal": "z"}
        assert sl["nx"] <= 16 and sl["ny"] <= 16 and len(sl["variables"]["pressure"]["values"]) == sl["ny"]
        assert all(len(r) == sl["nx"] for r in sl["variables"]["pressure"]["values"])
        assert sl["sample_count"] == len(rows)
        # real raw statistics, not fabricated / zero-filled
        pvals = [r[3] for r in rows]
        mvals = [r[6] for r in rows]
        assert abs(sl["variables"]["pressure"]["min"] - min(pvals)) < 1e-9
        assert abs(sl["variables"]["pressure"]["max"] - max(pvals)) < 1e-9
        assert abs(sl["variables"]["velocity-magnitude"]["max"] - max(mvals)) < 1e-9
        assert doc["provenance"]["realtime"] is False and doc["provenance"]["live_step"] is False
        assert doc["provenance"]["kind"] == "final_export_backfill"
        assert doc["provenance"]["row_count"] == len(rows)
        assert doc["provenance"]["source_csv"][0]["sha256"] == src_hash
        assert doc["provenance"]["source_csv"][0]["name"] == "export_interior.csv"
        assert doc["provenance"]["source_csv"][0]["rows"] == len(rows)
        assert doc["provenance"]["cross_check_max_abs_diff"] is not None
        assert abs(doc["provenance"]["cross_check_max_abs_diff"]
                   - max(abs(math.hypot(r[4], r[5]) - r[6]) for r in rows)) < 1e-9

        # JobMetrics projection via the existing JobStore/API helper
        det = JP.JobStore(store_dir=str(data_root / "job_progress"),
                          data_root=data_root).get_job(JOB_ID)
        assert det["ok"] is True and det["job"]["status"] == "completed"
        mfs = det["job"]["metrics"]["field_slices"]
        assert mfs["available"] is True and mfs["status"] == "sampled"
        assert mfs["source"] == "final_export_backfill" and mfs["source_stage"] == "final_result"
        assert mfs["driver"] == "fluent" and mfs["supported"] is True
        assert mfs["realtime"] is False and mfs["live_step"] is False
        assert mfs["sampled_at"] == ts and mfs["generated_at"] == ts
        assert mfs["updated_at"] == ts and mfs["errors"] == []
        prov = mfs["provenance"]
        assert prov["kind"] == "final_export_backfill"
        assert prov["realtime"] is False and prov["live_step"] is False
        assert prov["source_csv"][0]["name"] == "export_interior.csv"
        assert prov["source_csv"][0]["sha256"] == src_hash
        assert prov["source_csv"][0]["rows"] == len(rows)
        assert prov["cross_check_rows"] == len(rows)
        assert "derivation" in prov and "no solver" in prov["derivation"]
        assert mfs["artifact"]["file"] == "field_slices/unit_bull_like_field_slices.json"
        assert mfs["artifact"]["sha256"] == hashlib.sha256(doc_path.read_bytes()).hexdigest()
        msl = mfs["slices"][0]
        assert msl["id"] == "xy_plane" and msl["status"] == "ok"
        for vn in ("velocity-magnitude", "pressure"):
            vi = msl["variables"][vn]
            assert vi["available"] is True and math.isfinite(vi["min"]) and math.isfinite(vi["max"])
            assert "values" not in vi and "grid" not in vi
            url = vi["png"]["url"]
            assert url.startswith(f"/api/jobs/{JOB_ID}/field_slices/")
            fname = url.rsplit("/", 1)[-1]
            got = W.job_field_slice_png(JOB_ID, fname, data_root=data_root)
            assert got["ok"] is True, got
            assert got["sha256"] == vi["png"]["sha256"]
            assert _png_size(got["bytes"])[0] >= 300
        blob = json.dumps(mfs, ensure_ascii=False)
        assert '"values"' not in blob and '"grid"' not in blob
        assert str(tmp) not in blob and "\\\\" not in blob and "export_interior.csv" in blob
        # manifest records hashes/counts and untouched list
        manifest = json.loads((out_dir / "backfill_manifest.json").read_text(encoding="utf-8"))
        assert manifest["schema"] == FB.BACKFILL_MANIFEST_SCHEMA
        assert manifest["progress"]["before_sha256"] == hashlib.sha256(old_progress).hexdigest()
        assert manifest["progress"]["after_sha256"] == hashlib.sha256(new_progress).hexdigest()
        assert manifest["source_csv"][0]["sha256"] == src_hash

        # Idempotent second call: no duplicate event, progress unchanged.
        res2 = FB.backfill_job_from_exports(
            job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
            name="unit_bull_like", max_grid=16, now="2026-01-02T04:00:00+08:00",
            variables={
                "pressure": {"file": "export_interior.csv", "column": "pressure"},
                "velocity-magnitude": {"file": "export_interior.csv",
                                       "column": "velocity-magnitude"},
            },
        )
        assert res2["status"] == "already_backfilled" and res2["appended"] is False
        assert (job_dir / "progress.jsonl").read_bytes() == new_progress
        # Changing source contents with an existing backfill fails closed.
        with csv_path.open("a", encoding="utf-8") as fh:
            fh.write("\n")
        try:
            FB.backfill_job_from_exports(
                job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
                name="unit_bull_like", max_grid=16,
                variables={
                    "pressure": {"file": "export_interior.csv", "column": "pressure"},
                    "velocity-magnitude": {"file": "export_interior.csv",
                                           "column": "velocity-magnitude"},
                },
            )
        except FB.BackfillError as exc:
            assert "differs" in str(exc)
        else:
            raise AssertionError("different source with existing backfill must fail closed")
        assert (job_dir / "progress.jsonl").read_bytes() == new_progress


def test_backfill_multi_csv_crosscheck_and_derived_values():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_dir = _make_existing_job(data_root)
        run_dir = tmp / "rae_run"
        run_dir.mkdir()
        grid = _write_rae_like_csvs(run_dir)
        # Lineage-only solved case/data + result manifest (not field sources).
        (run_dir / "case.cas.h5").write_bytes(b"unit-test-case-bytes")
        (run_dir / "data.dat.h5").write_bytes(b"unit-test-data-bytes-more")
        (run_dir / "result.json").write_bytes(b'{"unit":true}\n')
        res = FB.backfill_job_from_exports(
            job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
            name="unit_rae_like", max_grid=16, now="2026-01-02T05:00:00+08:00",
            variables={
                "velocity-magnitude": {"file": "field_velocity_magnitude.csv",
                                       "column": "velocity-magnitude"},
                "pressure": {"file": "field_pressure.csv", "column": "pressure"},
            },
            crosscheck={"mag_var": "velocity-magnitude",
                        "x": {"file": "field_x_velocity.csv", "column": "x-velocity"},
                        "y": {"file": "field_y_velocity.csv", "column": "y-velocity"}},
            run_artifacts=[
                {"role": "case", "file": "case.cas.h5", "used_for_derivation": False},
                {"role": "data", "file": "data.dat.h5", "used_for_derivation": False},
                {"role": "result_manifest", "file": "result.json", "used_for_derivation": False},
            ],
        )
        assert res["status"] == "backfilled"
        mfs = JP.JobStore(store_dir=str(data_root / "job_progress"),
                          data_root=data_root).get_job(JOB_ID)["job"]["metrics"]["field_slices"]
        assert mfs["available"] is True and mfs["source"] == "final_export_backfill"
        names = sorted(s["name"] for s in mfs["provenance"]["source_csv"])
        assert names == ["field_pressure.csv", "field_velocity_magnitude.csv",
                         "field_x_velocity.csv", "field_y_velocity.csv"]
        # Coordinates consistent, cross-check zero for synthetic hypot data
        assert mfs["provenance"]["cross_check_max_abs_diff"] == 0.0
        arts = mfs["provenance"]["run_artifacts"]
        assert [a["role"] for a in arts] == ["case", "data", "result_manifest"]
        for ent in arts:
            p = run_dir / ent["name"]
            assert ent["name"] == ent["path"] and ent["used_for_derivation"] is False
            assert ent["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
            assert ent["bytes"] == p.stat().st_size
        for ent in mfs["provenance"]["source_csv"]:
            p = run_dir / ent["name"]
            assert ent["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
            assert ent["rows"] == len(grid)
        # Verify one grid bin is the real mean of its enclosed node samples.
        doc = json.loads(Path(res["doc_path"]).read_text(encoding="utf-8"))
        sl = doc["slices"][0]
        values = sl["variables"]["pressure"]["values"]
        nx, ny = sl["nx"], sl["ny"]
        b = sl["bounds"]
        lo_x, hi_x, lo_y, hi_y = b["u"][0], b["u"][1], b["v"][0], b["v"][1]
        sums = {}
        for node, x, y, p, m, u, v in grid:
            ix = min(nx - 1, max(0, int(math.floor((x - lo_x) / (hi_x - lo_x + (hi_x - lo_x) * 1e-12) * nx))))
            iy = min(ny - 1, max(0, int(math.floor((y - lo_y) / (hi_y - lo_y + (hi_y - lo_y) * 1e-12) * ny))))
            sums.setdefault((iy, ix), []).append(p)
        for (iy, ix), vals in sums.items():
            assert values[iy][ix] is not None
            assert abs(values[iy][ix] - sum(vals) / len(vals)) < 1e-6
        # no absolute paths in API/metrics provenance
        blob = json.dumps(mfs, ensure_ascii=False)
        assert str(tmp) not in blob and "\\\\" not in blob


def test_backfill_fail_closed_on_bad_sources_and_provenance_whitelist():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_dir = _make_existing_job(data_root)
        run_dir = tmp / "run"
        run_dir.mkdir()
        (run_dir / "bad.csv").write_text("nodenumber, x-coordinate\n1,2\n", encoding="utf-8")
        old = (job_dir / "progress.jsonl").read_bytes()
        for variables in (
            {"pressure": {"file": "bad.csv", "column": "pressure"},
             "velocity-magnitude": {"file": "bad.csv", "column": "velocity-magnitude"}},
            {"pressure": {"file": "../escape.csv", "column": "pressure"},
             "velocity-magnitude": {"file": "bad.csv", "column": "velocity-magnitude"}},
        ):
            try:
                FB.backfill_job_from_exports(
                    job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID,
                    name="bad", variables=variables)
            except FB.BackfillError:
                pass
            else:
                raise AssertionError(f"expected BackfillError for {variables}")
        assert (job_dir / "progress.jsonl").read_bytes() == old
        assert not (job_dir / "field_slices").exists()
        # Provenance sanitizer keeps safe relative/digest fields and strips abs paths.
        good_sha = "a" * 64
        clean = JP._clean_slice_summary({
            "status": "sampled", "available": True, "dimension": "2d",
            "source": "final_export_backfill", "source_stage": "final_result",
            "driver": "fluent", "supported": True, "realtime": False, "live_step": False,
            "generated_at": "2026-01-02T00:00:00+08:00",
            "slices": [{"id": "xy_plane", "status": "ok",
                        "variables": {"pressure": {"available": True, "min": 1.0,
                                                   "png": {"file": "field_slices/a.png",
                                                           "url": "/api/jobs/x/field_slices/a.png"}}}}],
            "provenance": {
                "kind": "final_export_backfill", "realtime": False, "live_step": False,
                "derivation": "read-only", "row_count": 10,
                "source_csv": [{"name": "export.csv", "path": "/abs/secret.csv",
                                "sha256": good_sha, "rows": 10, "bytes": 100},
                               {"name": "../evil.csv", "sha256": good_sha}],
                "outputs": [{"kind": "png", "file": "field_slices/a.png",
                             "sha256": good_sha, "bytes": 100},
                            {"kind": "png", "file": "/abs/a.png", "sha256": good_sha}],
                "run_artifacts": [
                    {"role": "case", "name": "case.cas.h5", "path": "case.cas.h5",
                     "sha256": good_sha, "bytes": 10, "used_for_derivation": False},
                    {"role": "data", "name": "data.dat.h5", "path": "../secret.dat.h5",
                     "sha256": good_sha, "bytes": 20, "used_for_derivation": False},
                    {"role": "data2", "name": "data2.dat.h5", "path": "data2.dat.h5",
                     "sha256": good_sha, "bytes": 20, "used_for_derivation": True},
                ],
                "manifest": "../../evil.json",
            },
        })
        p = clean["provenance"]
        assert p["kind"] == "final_export_backfill" and p["row_count"] == 10
        assert len(p["source_csv"]) == 1 and p["source_csv"][0]["name"] == "export.csv"
        assert "path" not in p["source_csv"][0]  # absolute path stripped
        assert len(p["outputs"]) == 1 and p["outputs"][0]["file"] == "field_slices/a.png"
        assert len(p["run_artifacts"]) == 1 and p["run_artifacts"][0]["role"] == "case"
        assert p["run_artifacts"][0]["used_for_derivation"] is False
        assert "manifest" not in p


def test_backfill_relative_coordinate_mismatch_fails_closed():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        data_root = tmp / "data"
        job_dir = _make_existing_job(data_root)
        run_dir = tmp / "run"
        run_dir.mkdir()
        _write_rae_like_csvs(run_dir)
        # Corrupt coordinates in one CSV so files no longer describe same nodes.
        p = run_dir / "field_pressure.csv"
        rows = list(csv.reader(p.open(encoding="utf-8")))
        rows[1][1] = "999.0"
        with p.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(rows)
        old = (job_dir / "progress.jsonl").read_bytes()
        try:
            FB.backfill_job_from_exports(
                job_dir=job_dir, run_dir=run_dir, job_id=JOB_ID, name="mismatch",
                variables={
                    "velocity-magnitude": {"file": "field_velocity_magnitude.csv",
                                           "column": "velocity-magnitude"},
                    "pressure": {"file": "field_pressure.csv", "column": "pressure"},
                })
        except FB.BackfillError as exc:
            assert "coordinate mismatch" in str(exc)
        else:
            raise AssertionError("coordinate mismatch must fail closed")
        assert (job_dir / "progress.jsonl").read_bytes() == old
        assert not (job_dir / "field_slices").exists()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all field-slices backfill tests passed ({len(fns)})")
