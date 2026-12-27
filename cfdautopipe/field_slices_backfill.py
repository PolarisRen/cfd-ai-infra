"""Read-only backfill of default 2D field slices from final exported Fluent CSVs.

For already-finished jobs whose live run predates field-slice capture, this
module derives the default ``xy_plane`` velocity-magnitude + pressure slice from
the run's **final exported CSV(s)** (node coordinates + values), renders bounded
PNG(s), stores the grid JSON + audit manifest under
``<job_dir>/field_slices/`` and appends one ``field_slices`` event to the job's
``progress.jsonl`` (atomic rewrite preserving every old byte/event).

Truthful provenance contract
----------------------------
* ``source="final_export_backfill"``, ``source_stage="final_result"``,
  ``driver="fluent"``, ``supported=true``, ``status="sampled"``,
  ``realtime=false``, ``live_step=false``.
* Values are bin-means of the real final CSV node samples (same bounded
  ``_grid_dims`` / ``_render_png`` code as live slices); no solver is started,
  no interpolation or zero-filling is done, and no old result/CSV/case/data/
  image is modified.
* The source CSV relative names, SHA-256, row/byte counts, derivation text and
  generated timestamp are recorded in ``provenance`` (exposed in the API
  summary) and in ``field_slices/backfill_manifest.json``.  Only relative
  names/digests/counts/reason labels are exposed through job metrics.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe import field_slices as FS

BACKFILL_SCHEMA = "cfdautopipe.field_slices_backfill.v1"
BACKFILL_MANIFEST_SCHEMA = "cfdautopipe.field_slices_backfill.manifest.v1"
BACKFILL_SOURCE = "final_export_backfill"
BACKFILL_STAGE = "final_result"
BACKFILL_SAMPLING_SOURCE = "final_export_csv_backfill"
BACKFILL_LIBRARY = "cfdautopipe.field_slices_backfill.v1"
BACKFILL_VARIABLES = ("velocity-magnitude", "pressure")
DEFAULT_MAX_GRID = 96
MAX_EVENT_LINE_BYTES = 16 * 1024
_X_COLUMNS = ("x-coordinate", "x")
_Y_COLUMNS = ("y-coordinate", "y")


class BackfillError(RuntimeError):
    """Raised when source CSV/job-store inputs are missing or inconsistent."""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel_source_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BackfillError("source file name must be a non-empty relative path")
    raw = value.replace("\\", "/").strip()
    p = Path(raw)
    if p.is_absolute() or raw.startswith("/") or ".." in p.parts:
        raise BackfillError(f"source file must stay inside the run directory: {value!r}")
    return raw


def _resolve_inside(run_dir: Path, rel_name: str) -> Path:
    root = run_dir.resolve()
    p = (root / rel_name).resolve()
    try:
        p.relative_to(root)
    except Exception as exc:  # noqa: BLE001
        raise BackfillError(f"source path escapes run directory: {rel_name!r}") from exc
    if not p.is_file() or p.is_symlink():
        raise BackfillError(f"source CSV missing or not a regular file: {rel_name!r}")
    return p


def read_nodal_csv(path: Path, required_columns: Sequence[str]) -> Dict[str, Any]:
    """Read a Fluent exported nodal CSV (UTF-8/UTF-8-BOM, whitespace headers)."""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            try:
                header_raw = next(reader)
            except StopIteration as exc:
                raise BackfillError(f"{path.name}: empty CSV") from exc
            header = [h.strip() for h in header_raw]
            if not header or any(not h for h in header) or len(set(header)) != len(header):
                raise BackfillError(f"{path.name}: invalid/duplicate CSV header")
            idx = {h: i for i, h in enumerate(header)}
            missing = [c for c in required_columns if c not in idx]
            if missing:
                raise BackfillError(f"{path.name}: missing column(s) {missing}")
            need = list(dict.fromkeys(required_columns))
            cols: Dict[str, List[float]] = {c: [] for c in need}
            xs: List[float] = []
            ys: List[float] = []
            nodes: Optional[List[int]] = [] if "nodenumber" in idx else None
            row_count = 0
            for lineno, row in enumerate(reader, start=2):
                if not row or not any(str(c).strip() for c in row):
                    continue
                if len(row) < len(header):
                    raise BackfillError(
                        f"{path.name} row {lineno}: expected {len(header)} columns, got {len(row)}")
                try:
                    xs.append(float(row[idx["x-coordinate"]]))
                    ys.append(float(row[idx["y-coordinate"]]))
                    if nodes is not None:
                        nodes.append(int(float(row[idx["nodenumber"]])))
                    for c in need:
                        cols[c].append(float(row[idx[c]]))
                except (TypeError, ValueError, IndexError) as exc:
                    raise BackfillError(f"{path.name} row {lineno}: invalid numeric value") from exc
                row_count += 1
    except BackfillError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BackfillError(f"{path.name}: CSV read failed: {type(exc).__name__}: {exc}") from exc
    if row_count <= 0:
        raise BackfillError(f"{path.name}: no data rows")
    return {
        "name": path.name,
        "header": header,
        "rows": row_count,
        "x": xs,
        "y": ys,
        "nodes": nodes,
        "columns": cols,
    }


def _cross_check_arrays(mag: Sequence[float], u: Sequence[float],
                        v: Sequence[float]) -> Dict[str, Any]:
    if not (len(mag) == len(u) == len(v)):
        raise BackfillError("velocity cross-check row count mismatch")
    max_abs = 0.0
    max_rel = 0.0
    finite_rows = 0
    nonfinite = 0
    for m, uu, vv in zip(mag, u, v):
        if not (math.isfinite(m) and math.isfinite(uu) and math.isfinite(vv)):
            nonfinite += 1
            continue
        finite_rows += 1
        ref = math.hypot(uu, vv)
        diff = abs(ref - m)
        max_abs = max(max_abs, diff)
        denom = max(abs(m), 1e-12)
        max_rel = max(max_rel, diff / denom)
    return {"rows": finite_rows, "nonfinite_rows": nonfinite,
            "max_abs_diff": max_abs, "max_rel_diff": max_rel}


def _grid_from_xy(x: Sequence[float], y: Sequence[float], values: Sequence[float],
                  max_grid: int, min_fill: float = 0.85) -> Dict[str, Any]:
    import numpy as np

    xa = np.asarray(x, dtype=float)
    ya = np.asarray(y, dtype=float)
    va = np.asarray(values, dtype=float)
    if not (xa.ndim == ya.ndim == va.ndim == 1 and xa.size == ya.size == va.size):
        raise BackfillError("coordinate/value array length mismatch")
    finite_xy = np.isfinite(xa) & np.isfinite(ya)
    if int(np.count_nonzero(finite_xy)) == 0:
        raise BackfillError("no finite coordinates in exported CSV")
    xa, ya, va = xa[finite_xy], ya[finite_xy], va[finite_xy]
    n = int(xa.size)
    xmin, xmax = float(np.min(xa)), float(np.max(xa))
    ymin, ymax = float(np.min(ya)), float(np.max(ya))
    nx, ny = FS._grid_dims(xmax - xmin, ymax - ymin, int(max_grid), n)
    eps_x = (xmax - xmin) * 1e-12 + 1e-300
    eps_y = (ymax - ymin) * 1e-12 + 1e-300
    # Sparse/unstructured exported node clouds (e.g. curvilinear C-grids) can
    # leave most bins empty at max_grid; shrink the bounded grid in real data
    # space until >= min_fill of its cells contain actual samples.  Empty
    # outside/airfoil cells still stay null; nothing is interpolated/zeroed.
    ix = iy = bins = None
    fill = 0.0
    for _ in range(64):
        ix = np.clip(np.floor((xa - xmin) / (xmax - xmin + eps_x) * nx).astype(int), 0, nx - 1)
        iy = np.clip(np.floor((ya - ymin) / (ymax - ymin + eps_y) * ny).astype(int), 0, ny - 1)
        bins = iy * nx + ix
        fill = float(np.unique(bins).size) / float(max(1, nx * ny))
        if fill >= float(min_fill):
            break
        new_nx = max(4, int(math.floor(nx * 0.9)))
        new_ny = max(4, int(math.floor(ny * 0.9)))
        if new_nx >= nx and new_ny >= ny:
            break
        nx, ny = new_nx, new_ny
    finite_v = np.isfinite(va)
    n_finite = int(np.count_nonzero(finite_v))
    if n_finite == 0:
        raise BackfillError("exported CSV has no finite values for variable")
    sums = np.bincount(bins[finite_v], weights=va[finite_v], minlength=nx * ny).astype(float)
    counts = np.bincount(bins[finite_v], minlength=nx * ny).astype(int)
    grid = np.full(nx * ny, np.nan, dtype=float)
    nz = counts > 0
    grid[nz] = sums[nz] / counts[nz]
    grid2 = grid.reshape(ny, nx)
    rows: List[List[Optional[float]]] = []
    for j in range(ny):
        row: List[Optional[float]] = []
        for i in range(nx):
            val = float(grid2[j, i])
            row.append(round(val, 9) if math.isfinite(val) else None)
        rows.append(row)
    fv = va[finite_v]
    return {
        "nx": int(nx), "ny": int(ny),
        "fill": float(fill), "fill_target": float(min_fill),
        "xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax,
        "uc": [float(xmin + (i + 0.5) * (xmax - xmin) / nx) for i in range(nx)],
        "vc": [float(ymin + (j + 0.5) * (ymax - ymin) / ny) for j in range(ny)],
        "values": rows,
        "grid2": grid2,
        "min": float(np.min(fv)), "max": float(np.max(fv)), "mean": float(np.mean(fv)),
        "sample_count": n, "binned_count": int(np.count_nonzero(nz)),
        "nonfinite_count": int(va.size - n_finite),
        "nonfinite_xy_count": int(np.count_nonzero(~finite_xy)),
    }


def _atomic_write_bytes(path: Path, data: bytes, *, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            try:
                os.chmod(tmp_name, mode)
            except OSError:
                pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_job_store(job_dir: Path, job_id: str) -> Tuple[Dict[str, Any], Path, bytes, List[Dict[str, Any]]]:
    from cfdautopipe import job_progress as JP

    if not JP.validate_job_id(job_id):
        raise BackfillError(f"invalid job_id {job_id!r}")
    if not job_dir.is_dir() or job_dir.is_symlink():
        raise BackfillError("job directory missing or symlink")
    meta_path = job_dir / "job_meta.json"
    progress_path = job_dir / "progress.jsonl"
    if not meta_path.is_file() or meta_path.is_symlink():
        raise BackfillError("job_meta.json missing or symlink")
    if not progress_path.is_file() or progress_path.is_symlink():
        raise BackfillError("progress.jsonl missing or symlink")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(meta, Mapping) or str(meta.get("job_id") or "") != job_id:
        raise BackfillError("job_meta.json job_id mismatch")
    raw = progress_path.read_bytes()
    events: List[Dict[str, Any]] = []
    for i, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except Exception as exc:  # noqa: BLE001
            raise BackfillError(f"progress.jsonl line {i} is invalid JSON") from exc
        if not isinstance(ev, dict):
            raise BackfillError(f"progress.jsonl line {i} is not an object")
        events.append(ev)
    if not events or not any(e.get("type") == "job_created" for e in events):
        raise BackfillError("progress.jsonl has no job_created event")
    return dict(meta), progress_path, raw, events


def _event_envelope(meta: Mapping[str, Any], *, seq: int, ts: str,
                    event_type: str) -> Dict[str, Any]:
    return {
        "v": 1, "seq": int(seq), "ts": ts, "type": event_type,
        "job_id": str(meta.get("job_id") or ""),
        "study_id": str(meta.get("study_id") or ""),
        "route": str(meta.get("route") or "B"),
        "case_id": str(meta.get("case_id") or ""),
    }


def _find_backfill_event(events: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    for ev in reversed(list(events)):
        if ev.get("type") != "field_slices":
            continue
        fs = ev.get("field_slices")
        if not isinstance(fs, Mapping):
            continue
        prov = fs.get("provenance")
        if isinstance(prov, Mapping) and prov.get("kind") == BACKFILL_SOURCE:
            return ev
    return None


def _source_digest_list(provenance: Mapping[str, Any]) -> List[Tuple[str, str]]:
    out = []
    for ent in provenance.get("source_csv") or []:
        if isinstance(ent, Mapping):
            out.append((str(ent.get("name") or ""), str(ent.get("sha256") or "")))
    return sorted(out)


def backfill_job_from_exports(
    *,
    job_dir: Path | str,
    run_dir: Path | str,
    job_id: str,
    name: str,
    variables: Mapping[str, Mapping[str, str]],
    crosscheck: Optional[Mapping[str, Any]] = None,
    run_artifacts: Optional[Sequence[Mapping[str, Any]]] = None,
    max_grid: int = DEFAULT_MAX_GRID,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """Derive + store default 2D field slices for one existing job (read-only on run dir).

    ``variables`` maps canonical variable -> ``{"file": relative CSV name,
    "column": CSV column}``.  ``crosscheck`` optionally names x/y velocity
    columns used only for a recorded consistency check against
    velocity-magnitude; those CSVs' hashes/rows are also recorded.  Re-running
    with identical source hashes is a no-op (no duplicate event); differing
    existing backfill raises :class:`BackfillError`.

    ``run_artifacts`` optionally records lineage-only artifacts (e.g. the
    solved ``case.cas.h5``/``data.dat.h5`` and ``result.json`` whose final
    export produced the CSV): each entry needs ``role`` + relative ``file``;
    the function hashes/statistics them from ``run_dir`` and marks
    ``used_for_derivation=false`` (values come only from the CSV columns).
    """
    job_dir = Path(job_dir)
    run_dir = Path(run_dir)
    if set(variables) != set(BACKFILL_VARIABLES):
        raise BackfillError(f"backfill default variables required: {list(BACKFILL_VARIABLES)}")
    vars_order = list(BACKFILL_VARIABLES)
    file_columns: Dict[str, set] = {}
    file_roles: Dict[str, List[str]] = {}

    def _add(file_value: Any, col: str, role: str) -> None:
        rel = _rel_source_name(file_value)
        file_columns.setdefault(rel, set()).update(("x-coordinate", "y-coordinate", col))
        file_roles.setdefault(rel, [])
        if role not in file_roles[rel]:
            file_roles[rel].append(role)

    for var in vars_order:
        spec = variables[var]
        if not isinstance(spec, Mapping):
            raise BackfillError(f"variable {var!r} source must be a mapping")
        _add(spec.get("file"), str(spec.get("column") or var), var)
    cc_spec = None
    if isinstance(crosscheck, Mapping):
        mag_var = str(crosscheck.get("mag_var") or "velocity-magnitude")
        xs = crosscheck.get("x") if isinstance(crosscheck.get("x"), Mapping) else None
        ys = crosscheck.get("y") if isinstance(crosscheck.get("y"), Mapping) else None
        if xs and ys and mag_var in variables:
            cc_spec = {"mag_var": mag_var,
                       "x_file": _rel_source_name(xs.get("file")),
                       "x_column": str(xs.get("column") or "x-velocity"),
                       "y_file": _rel_source_name(ys.get("file")),
                       "y_column": str(ys.get("column") or "y-velocity")}
            _add(cc_spec["x_file"], cc_spec["x_column"], "velocity cross-check")
            _add(cc_spec["y_file"], cc_spec["y_column"], "velocity cross-check")
    # Resolve + hash source files first (idempotency check uses these hashes).
    resolved: Dict[str, Path] = {}
    file_hashes: Dict[str, str] = {}
    source_names = sorted(file_columns)
    for rel in source_names:
        path = _resolve_inside(run_dir, rel)
        resolved[rel] = path
        file_hashes[rel] = _sha256_file(path)
    # Optional solved-case/data lineage files (hashed read-only; not parsed and
    # not used as numeric field sources).
    lineage_artifacts: List[Dict[str, Any]] = []
    if run_artifacts is not None:
        if not isinstance(run_artifacts, (list, tuple)):
            raise BackfillError("run_artifacts must be a list")
        for ent in list(run_artifacts)[:8]:
            if not isinstance(ent, Mapping):
                raise BackfillError("run_artifacts entry must be a mapping")
            role = str(ent.get("role") or "").strip()
            if not role or len(role) > 40:
                raise BackfillError("run_artifacts role must be a short non-empty string")
            rel = _rel_source_name(ent.get("file"))
            if rel in resolved:
                path = resolved[rel]
                digest = file_hashes[rel]
            else:
                path = _resolve_inside(run_dir, rel)
                digest = _sha256_file(path)
            if ent.get("used_for_derivation", False) is not False:
                raise BackfillError("run_artifacts are lineage-only; used_for_derivation must be false")
            lineage_artifacts.append({
                "role": role[:40], "name": path.name, "path": rel,
                "sha256": digest, "bytes": int(path.stat().st_size),
                "used_for_derivation": False,
            })

    try:
        meta, progress_path, old_raw, events = _read_job_store(job_dir, job_id)
    except BackfillError:
        raise
    existing_ev = _find_backfill_event(events)
    expected_digest = sorted((Path(rel).name, file_hashes[rel]) for rel in source_names)
    if existing_ev is not None:
        existing_fs = existing_ev.get("field_slices") or {}
        existing_prov = existing_fs.get("provenance") if isinstance(existing_fs, Mapping) else None
        if isinstance(existing_prov, Mapping) and _source_digest_list(existing_prov) == expected_digest:
            manifest_path = job_dir / FS.FIELD_SLICES_DIRNAME / "backfill_manifest.json"
            return {
                "ok": True, "job_id": job_id, "status": "already_backfilled",
                "appended": False, "event_seq": existing_ev.get("seq"),
                "summary": dict(existing_fs), "manifest": str(manifest_path),
                "manifest_exists": manifest_path.is_file(),
            }
        raise BackfillError(
            "existing final_export_backfill field_slices event differs from current source CSVs; refusing to overwrite")

    generated_at = now if isinstance(now, str) and now.strip() else _now_iso()
    # Read every referenced CSV once with only required columns.
    parsed: Dict[str, Dict[str, Any]] = {}
    source_csv: List[Dict[str, Any]] = []
    for rel in source_names:
        path = resolved[rel]
        cols = sorted(set(file_columns[rel]) | ({"nodenumber"} if "nodenumber" in file_columns[rel] else set()))
        # x/y columns may be named with alias variants only for unusual exports;
        # standard Fluent exports use x-coordinate / y-coordinate.
        data = read_nodal_csv(path, sorted(file_columns[rel]))
        parsed[rel] = data
        source_csv.append({
            "name": path.name, "path": rel,
            "role": ", ".join(sorted(file_roles.get(rel) or [])),
            "sha256": file_hashes[rel], "rows": int(data["rows"]),
            "bytes": int(path.stat().st_size),
        })
    # All files must describe the same node set/order.
    base_rel = source_names[0]
    base = parsed[base_rel]
    for rel in source_names[1:]:
        other = parsed[rel]
        if other["rows"] != base["rows"]:
            raise BackfillError(
                f"row count mismatch between {base_rel} ({base['rows']}) and {rel} ({other['rows']})")
        if any(abs(a - b) > 1e-9 for a, b in zip(base["x"], other["x"])) \
                or any(abs(a - b) > 1e-9 for a, b in zip(base["y"], other["y"])):
            raise BackfillError(f"node coordinate mismatch between {base_rel} and {rel}")
        if base.get("nodes") is not None and other.get("nodes") is not None \
                and list(base["nodes"]) != list(other["nodes"]):
            raise BackfillError(f"nodenumber mismatch between {base_rel} and {rel}")
    n_samples = int(base["rows"])

    def _col(rel: str, column: str) -> List[float]:
        try:
            return parsed[rel]["columns"][column]
        except KeyError as exc:
            raise BackfillError(f"column {column!r} was not read from {rel}") from exc

    # Build grids (default 2D XY plane; axis z, position 0, u=x, v=y).
    grids: Dict[str, Dict[str, Any]] = {}
    for var in vars_order:
        spec = variables[var]
        rel = _rel_source_name(spec.get("file"))
        col = str(spec.get("column") or var)
        grids[var] = _grid_from_xy(base["x"], base["y"], _col(rel, col), int(max_grid))
    nx, ny = grids[vars_order[0]]["nx"], grids[vars_order[0]]["ny"]
    xmin, xmax = grids[vars_order[0]]["xmin"], grids[vars_order[0]]["xmax"]
    ymin, ymax = grids[vars_order[0]]["ymin"], grids[vars_order[0]]["ymax"]
    for var in vars_order[1:]:
        g = grids[var]
        if (g["nx"], g["ny"]) != (nx, ny):
            raise BackfillError("variable grids have inconsistent shapes")

    # Optional x/y velocity cross-check (recorded only; direct CSV value is used).
    crosscheck_summary: Optional[Dict[str, Any]] = None
    if cc_spec is not None and cc_spec["x_file"] in parsed and cc_spec["y_file"] in parsed:
        u = _col(cc_spec["x_file"], cc_spec["x_column"])
        v = _col(cc_spec["y_file"], cc_spec["y_column"])
        mag_rel = _rel_source_name(variables[cc_spec["mag_var"]]["file"])
        mag = _col(mag_rel, str(variables[cc_spec["mag_var"]].get("column") or cc_spec["mag_var"]))
        crosscheck_summary = _cross_check_arrays(mag, u, v)

    base_name = FS._safe_name(name, 40)
    if not base_name:
        raise BackfillError("empty backfill name")
    out_dir = job_dir / FS.FIELD_SLICES_DIRNAME
    out_dir.mkdir(parents=True, exist_ok=True)
    # Do not follow/overwrite a symlinked artifacts dir.
    if out_dir.is_symlink():
        raise BackfillError("job field_slices directory is a symlink")
    json_name = f"{base_name}_field_slices.json"
    png_entries: List[Dict[str, Any]] = []
    doc_vars: Dict[str, Any] = {}
    for var in vars_order:
        g = grids[var]
        unit = FS.WATCH_VARIABLES[var]["unit"]
        png_name = f"{base_name}_xy_plane_{FS._safe_name(var, 40)}.png"
        png_path = out_dir / png_name
        title = f"xy_plane / {var} [final export backfill]"
        png_meta = FS._render_png(
            g["grid2"], png_path, title=title, unit=unit,
            vmin=float(g["min"]), vmax=float(g["max"]))
        rel_file = f"{FS.FIELD_SLICES_DIRNAME}/{png_name}"
        png_meta = {"file": rel_file, "sha256": png_meta["sha256"], "bytes": png_meta["bytes"]}
        png_entries.append({
            "kind": "png", "variable": var, "file": rel_file,
            "sha256": png_meta["sha256"], "bytes": png_meta["bytes"],
        })
        doc_vars[var] = {
            "unit": unit, "available": True, "values": g["values"],
            "min": g["min"], "max": g["max"], "mean": g["mean"],
            "sample_count": g["sample_count"], "binned_count": g["binned_count"],
            "nonfinite_count": g["nonfinite_count"],
            "aggregation": "mean of real finite final-export nodal samples in each bin",
            "png": png_meta,
        }

    provenance: Dict[str, Any] = {
        "kind": BACKFILL_SOURCE,
        "source": BACKFILL_SOURCE,
        "source_stage": BACKFILL_STAGE,
        "sampling_mode": BACKFILL_SOURCE,
        "derivation": (
            "read-only bin-mean of final exported Fluent CSV nodal samples onto a bounded "
            "2D XY grid (u=x, v=y, row 0=y_min); sparse/unstructured node clouds shrink "
            "grid to >=85% occupied cells, empty bins stay null; same renderer as live "
            "slices; no solver launch, no interpolation, no zero-filling, no old result/CSV modified"),
        "generated_at": generated_at,
        "library": BACKFILL_LIBRARY,
        "realtime": False,
        "live_step": False,
        "row_count": n_samples,
        "grid_cells": int(nx * ny),
        "grid_fill": float(grids[vars_order[0]]["fill"]),
        "grid_fill_min": float(grids[vars_order[0]]["fill_target"]),
        "source_csv": source_csv,
        "outputs": list(png_entries),
        "manifest": f"{FS.FIELD_SLICES_DIRNAME}/backfill_manifest.json",
        "notes": "derived from final exported CSV; not realtime/live-step sampling",
    }
    if crosscheck_summary is not None:
        provenance["cross_check_rows"] = int(crosscheck_summary["rows"])
        provenance["cross_check_max_abs_diff"] = float(crosscheck_summary["max_abs_diff"])
    if lineage_artifacts:
        provenance["run_artifacts"] = lineage_artifacts

    doc: Dict[str, Any] = {
        "schema": FS.FIELD_SLICES_SCHEMA,
        "name": base_name,
        "dimension": "2d",
        "policy": "default_2d_single_xy",
        "status": "sampled",
        "source": BACKFILL_SOURCE,
        "source_stage": BACKFILL_STAGE,
        "driver": "fluent",
        "supported": True,
        "enabled": True,
        "realtime": False,
        "live_step": False,
        "variables": vars_order,
        "units": {v: FS.WATCH_VARIABLES[v]["unit"] for v in vars_order},
        "max_grid": int(max_grid),
        "center": [float((xmin + xmax) / 2.0), float((ymin + ymax) / 2.0), 0.0],
        "center_source": "export_csv_coordinate_bounds",
        "bounds": {"x": [xmin, xmax], "y": [ymin, ymax], "z": [0.0, 0.0]},
        "surface_unit": "m",
        "step": None, "time_s": None, "iteration": None,
        "sampled_at": generated_at,
        "generated_at": generated_at,
        "sampling_source": BACKFILL_SAMPLING_SOURCE,
        "slices": [{
            "id": "xy_plane", "axis": "z", "normal": [0.0, 0.0, 1.0],
            "position": 0.0, "plane": "xy",
            "axes": {"u": "x", "v": "y", "normal": "z"}, "unit": "m",
            "status": "ok", "reason": None,
            "bounds": {"u": [xmin, xmax], "v": [ymin, ymax]},
            "nx": nx, "ny": ny,
            "grid": {"u": grids[vars_order[0]]["uc"], "v": grids[vars_order[0]]["vc"],
                     "layout": "values[j][i]: j indexes y (y_min at j=0), i indexes x (x_min at i=0)"},
            "sample_count": n_samples,
            "binned_count": int(max(g["binned_count"] for g in grids.values())),
            "geometry_mode": "export_csv_nodes",
            "surface": "final_export_csv",
            "surface_kind": "final_export_backfill",
            "sampling_source": BACKFILL_SAMPLING_SOURCE,
            "source": BACKFILL_SOURCE,
            "source_stage": BACKFILL_STAGE,
            "warnings": [],
            "variables": doc_vars,
        }],
        "errors": [],
        "provenance": provenance,
    }
    doc_bytes = (json.dumps(doc, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")) + "\n").encode("utf-8")
    doc_path = out_dir / json_name
    _atomic_write_bytes(doc_path, doc_bytes)
    doc_sha = _sha256_bytes(doc_bytes)
    doc_bytes_len = len(doc_bytes)

    summary = FS.slices_public_summary(doc)
    summary.update({
        "schema": FS.FIELD_SLICES_SCHEMA,
        "available": True, "enabled": True, "supported": True,
        "status": "sampled", "dimension": "2d", "policy": "default_2d_single_xy",
        "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
        "driver": "fluent", "sampling_mode": BACKFILL_SOURCE,
        "realtime": False, "live_step": False,
        "sampled_at": generated_at, "generated_at": generated_at,
        "sampling_source": BACKFILL_SAMPLING_SOURCE,
        "variables": vars_order,
        "units": {v: FS.WATCH_VARIABLES[v]["unit"] for v in vars_order},
        "max_grid": int(max_grid),
        "center": doc["center"], "center_source": doc["center_source"],
        "bounds": doc["bounds"], "surface_unit": "m",
        "step": None, "time_s": None, "iteration": None, "errors": [],
    })
    # Add controlled API PNG URLs to both per-variable png and slice pngs map.
    for sl in summary.get("slices") or []:
        if not isinstance(sl, dict):
            continue
        for vn, vi in (sl.get("variables") or {}).items():
            if not isinstance(vi, dict) or not isinstance(vi.get("png"), dict):
                continue
            png = vi["png"]
            fname = Path(str(png.get("file") or "")).name
            if fname:
                png["url"] = f"/api/jobs/{job_id}/field_slices/{fname}"
        sl["pngs"] = {vn: vi.get("png") for vn, vi in (sl.get("variables") or {}).items()
                      if isinstance(vi, dict) and isinstance(vi.get("png"), dict)}
    prov_summary = json.loads(json.dumps(provenance, ensure_ascii=False))
    prov_summary["outputs"] = list(provenance.get("outputs") or []) + [{
        "kind": "field_slices_json", "file": f"{FS.FIELD_SLICES_DIRNAME}/{json_name}",
        "sha256": doc_sha, "bytes": doc_bytes_len,
    }]
    summary["provenance"] = prov_summary
    summary["artifact"] = {
        "file": f"{FS.FIELD_SLICES_DIRNAME}/{json_name}",
        "sha256": doc_sha, "bytes": doc_bytes_len,
    }
    # Event envelope + atomic append (preserve every old event/byte).
    max_seq = max((int(e.get("seq") or 0) for e in events), default=0)
    seq = max_seq + 1
    event = _event_envelope(meta, seq=seq, ts=generated_at, event_type="field_slices")
    event["field_slices"] = summary
    event_line = json.dumps(event, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")) + "\n"
    event_bytes = event_line.encode("utf-8")
    if len(event_bytes) > MAX_EVENT_LINE_BYTES:
        raise BackfillError(
            f"field_slices event line is {len(event_bytes)} bytes (> {MAX_EVENT_LINE_BYTES})")
    old_sha = _sha256_bytes(old_raw)
    old_mode = None
    try:
        old_mode = os.stat(progress_path).st_mode & 0o777
    except OSError:
        old_mode = None
    prefix = old_raw
    if prefix and not prefix.endswith(b"\n"):
        prefix = prefix + b"\n"
    new_raw = prefix + event_bytes
    _atomic_write_bytes(progress_path, new_raw, mode=old_mode)
    new_sha = _sha256_bytes(new_raw)

    manifest: Dict[str, Any] = {
        "schema": BACKFILL_MANIFEST_SCHEMA,
        "job_id": job_id, "generated_at": generated_at,
        "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
        "driver": "fluent", "supported": True, "realtime": False, "live_step": False,
        "run_dir_name": run_dir.name,
        "source_csv": source_csv,
        "cross_check": crosscheck_summary,
        "outputs": prov_summary["outputs"],
        "event": {"seq": seq, "type": "field_slices", "ts": generated_at,
                  "line_bytes": len(event_bytes)},
        "progress": {"file": "progress.jsonl",
                     "before_sha256": old_sha, "before_bytes": len(old_raw),
                     "after_sha256": new_sha, "after_bytes": len(new_raw)},
        "untouched": ["job_meta.json", "result.json", "run.json", "config_snapshot.json",
                      "source CSVs", "existing progress events", "existing result images"],
        "notes": provenance["notes"],
    }
    manifest_path = out_dir / "backfill_manifest.json"
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2,
                                 allow_nan=False) + "\n").encode("utf-8")
    _atomic_write_bytes(manifest_path, manifest_bytes)
    manifest_sha = _sha256_bytes(manifest_bytes)
    return {
        "ok": True, "job_id": job_id, "status": "backfilled", "appended": True,
        "event_seq": seq, "event_ts": generated_at,
        "event_line_bytes": len(event_bytes),
        "progress_before": {"sha256": old_sha, "bytes": len(old_raw)},
        "progress_after": {"sha256": new_sha, "bytes": len(new_raw)},
        "summary": summary, "artifact": summary["artifact"],
        "pngs": png_entries,
        "manifest": {"file": f"{FS.FIELD_SLICES_DIRNAME}/backfill_manifest.json",
                     "sha256": manifest_sha, "bytes": len(manifest_bytes)},
        "cross_check": crosscheck_summary,
        "doc_path": str(doc_path), "manifest_path": str(manifest_path),
    }
