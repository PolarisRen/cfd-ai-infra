"""Read-only STAR-CCM+ final-export backfill of default 2D/3D field slices.

STAR-CCM+ 2306 solved ``.sim`` files can be re-opened headlessly in batch mode
by ``StarCCMFieldSlicesMacro.java`` (read-only: it never calls ``saveState``
and never runs the mesher or solver).  The macro creates plane sections in
memory, extracts the real ``Velocity Magnitude`` and ``Pressure`` samples on
them with ``XyzInternalTable`` and exports one CSV per plane.  This module
turns those CSVs into the same bounded ``field_slices.v1`` document that live
Fluent sampling produces (same ``_grid_dims`` / ``_render_png`` bin-mean
downsampling and PNG renderer), then appends one truthful ``field_slices``
event to an existing job's ``progress.jsonl``.

Truthful provenance contract
----------------------------
* ``source="starccm_final_export_backfill"``, ``source_stage="final_result"``,
  ``driver="starccm"``, ``supported=true``, ``status="sampled"`` (or
  ``partial`` when a plane/variable is unavailable), ``realtime=false``,
  ``live_step=false``.
* Values are bin-means of the real STAR-CCM+ plane-section table samples; no
  interpolation or zero-filling is done, empty bins stay ``null``.
* The existing ``.sim`` / run directory and every existing job event are left
  untouched (byte-for-byte for old events; only one event is appended).
* A job that already has a sampled field-slices event is refused; re-running
  the same STAR backfill is a no-op.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe import field_slices as FS
from cfdautopipe import field_slices_backfill as FB

MODULE_DIR = Path(__file__).resolve().parent
MACRO_PATH = (MODULE_DIR / "starccm_assets" / "field_slices" / "macros"
              / "StarCCMFieldSlicesMacro.java")
EXPORT_SCHEMA = "starccm.field_slices.export.v1"
BACKFILL_SCHEMA = "cfdautopipe.starccm_field_slices.manifest.v1"
BACKFILL_SOURCE = "starccm_final_export_backfill"
BACKFILL_STAGE = "final_result"
BACKFILL_SAMPLING_SOURCE = "starccm.xyz_internal_table.plane_section"
BACKFILL_LIBRARY = "cfdautopipe.starccm_field_slices.v1"
BACKFILL_VARIABLES = ("velocity-magnitude", "pressure")
DEFAULT_MAX_GRID = 96
DEFAULT_TIMEOUT_S = 240.0
MIN_TIMEOUT_S = 30.0
MAX_TIMEOUT_S = 900.0
MAX_EVENT_LINE_BYTES = FB.MAX_EVENT_LINE_BYTES
EXPORT_DIRNAME = "starccm_export"
DEFAULT_PLANES_3D = (("x_mid", "x", None), ("y_mid", "y", None), ("z_mid", "z", None))
DEFAULT_PLANES_2D = (("xy_plane", "z", None),)
_PLANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
_CSV_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.csv$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


class StarCCMFieldSlicesError(RuntimeError):
    """Raised when STAR-CCM+ field-slice export/backfill fails closed."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _now_iso() -> str:
    return FB._now_iso()


def _sha256_file(path: Path) -> str:
    return FB._sha256_file(path)


def _safe_name(value: Any, limit: int = 40) -> str:
    return FS._safe_name(value, limit)


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def normalize_planes(planes: Any = None, *, dimension: str = "3d") -> List[Dict[str, Any]]:
    """Normalize plane requests to ``[{id, axis, position|None}]``.

    ``None`` means the default: 3D -> three orthogonal centre planes
    ``x_mid/y_mid/z_mid``; 2D -> one ``xy_plane`` (normal z).  Entries may be
    mappings, ``"id:axis:position"`` strings, ``"axis:position"`` or ``"axis"``
    (position ``center``/omitted = domain centre).
    """
    dim = "2d" if str(dimension or "3d").strip().lower() == "2d" else "3d"
    if planes is None:
        base = DEFAULT_PLANES_2D if dim == "2d" else DEFAULT_PLANES_3D
        return [{"id": pid, "axis": axis, "position": None} for pid, axis, _ in base]
    if isinstance(planes, str):
        raw_items: List[Any] = [p.strip() for p in planes.split(",") if p.strip()]
    elif isinstance(planes, Sequence) and not isinstance(planes, (bytes, bytearray)):
        raw_items = list(planes)
    else:
        raise StarCCMFieldSlicesError("planes must be a list of plane specs or a comma string")
    out: List[Dict[str, Any]] = []
    for item in raw_items:
        pid: Any = None
        pos: Any = None
        if isinstance(item, Mapping):
            extra = set(item) - {"id", "axis", "position"}
            if extra:
                raise StarCCMFieldSlicesError(f"plane spec has unknown key(s): {sorted(extra)}")
            axis = str(item.get("axis") or "").strip().lower()
            pid = item.get("id")
            pos = item.get("position")
        elif isinstance(item, str):
            parts = [p.strip() for p in item.split(":")]
            if len(parts) == 1:
                axis = parts[0].lower()
            elif len(parts) == 2:
                axis, pos = parts[0].lower(), parts[1]
            elif len(parts) == 3:
                pid, axis, pos = parts[0], parts[1].lower(), parts[2]
            else:
                raise StarCCMFieldSlicesError(f"invalid plane spec: {item!r}")
        else:
            raise StarCCMFieldSlicesError(f"invalid plane spec: {item!r}")
        if axis not in ("x", "y", "z"):
            raise StarCCMFieldSlicesError(f"plane axis must be x|y|z, got {axis!r}")
        if pid is None or str(pid).strip() == "":
            pid = "xy_plane" if (dim == "2d" and axis == "z") else f"{axis}_mid"
        pid = str(pid).strip()
        if not _PLANE_ID_RE.match(pid):
            raise StarCCMFieldSlicesError(f"invalid plane id: {pid!r}")
        if pos is None or (isinstance(pos, str) and pos.strip().lower() in ("", "center")):
            pos_val: Optional[float] = None
        else:
            if isinstance(pos, bool):
                raise StarCCMFieldSlicesError(f"plane {pid}: position must be a number or 'center'")
            try:
                pos_val = float(pos)
            except (TypeError, ValueError) as exc:
                raise StarCCMFieldSlicesError(
                    f"plane {pid}: position must be a number or 'center', got {pos!r}") from exc
            if not math.isfinite(pos_val):
                raise StarCCMFieldSlicesError(f"plane {pid}: position must be finite")
        out.append({"id": pid, "axis": axis, "position": pos_val})
    if not out:
        raise StarCCMFieldSlicesError("at least one plane is required")
    if len(out) > FS.MAX_PLANES:
        raise StarCCMFieldSlicesError(f"at most {FS.MAX_PLANES} planes are supported")
    ids = [p["id"] for p in out]
    if len(set(ids)) != len(ids):
        raise StarCCMFieldSlicesError("duplicate plane id in request")
    return out


def _planes_env(planes: Sequence[Mapping[str, Any]]) -> str:
    parts = []
    for p in planes:
        pos = p.get("position")
        pos_s = "center" if pos is None else format(float(pos), ".17g")
        parts.append(f"{p['id']}:{p['axis']}:{pos_s}")
    return ",".join(parts)


def _parse_center(value: Any) -> Optional[List[float]]:
    if value is None:
        return None
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",")]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        parts = list(value)
    else:
        raise StarCCMFieldSlicesError("center must be 'x,y,z' or a 3-item list")
    if len(parts) != 3:
        raise StarCCMFieldSlicesError("center must have exactly 3 components")
    out: List[float] = []
    for p in parts:
        f = _as_float(p)
        if f is None:
            raise StarCCMFieldSlicesError(f"center component is not finite: {p!r}")
        out.append(f)
    return out


def _resolve_timeout(timeout_s: Any) -> float:
    f = _as_float(timeout_s)
    if f is None:
        raise StarCCMFieldSlicesError("timeout_s must be a finite number")
    if not (MIN_TIMEOUT_S <= f <= MAX_TIMEOUT_S):
        raise StarCCMFieldSlicesError(
            f"timeout_s={f} outside allowed bounds [{MIN_TIMEOUT_S}, {MAX_TIMEOUT_S}]")
    return f


def _resolve_max_grid(max_grid: Any) -> int:
    if isinstance(max_grid, bool) or not isinstance(max_grid, (int, float)):
        raise StarCCMFieldSlicesError("max_grid must be an integer")
    if isinstance(max_grid, float) and not max_grid.is_integer():
        raise StarCCMFieldSlicesError("max_grid must be an integer")
    v = int(max_grid)
    if not (FS.MIN_MAX_GRID <= v <= FS.MAX_GRID_HARD_CAP):
        raise StarCCMFieldSlicesError(
            f"max_grid={v} outside allowed bounds [{FS.MIN_MAX_GRID}, {FS.MAX_GRID_HARD_CAP}]")
    return v


# ---------------------------------------------------------------------------
# STAR-CCM+ batch invocation
# ---------------------------------------------------------------------------
def _read_manifest(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def export_field_slices_from_sim(
    sim_path: Path | str,
    out_dir: Path | str,
    *,
    home: Optional[str | Path] = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    planes: Any = None,
    center: Any = None,
    dimension: str = "3d",
) -> Dict[str, Any]:
    """Open an existing .sim read-only and export real plane-section CSVs.

    Runs ``starccm+.bat -batch StarCCMFieldSlicesMacro.java -np 1`` inside a
    Windows job object with a hard timeout.  Returns the macro manifest and
    process evidence; raises :class:`StarCCMFieldSlicesError` when the export
    failed, timed out or touched the source ``.sim``.
    """
    sim_path = Path(sim_path)
    out_dir = Path(out_dir)
    if not sim_path.is_file():
        raise StarCCMFieldSlicesError(f"simulation file not found: {sim_path.name}")
    if sim_path.suffix.lower() != ".sim":
        raise StarCCMFieldSlicesError("input must be a .sim file")
    if not MACRO_PATH.is_file():
        raise StarCCMFieldSlicesError(f"STAR-CCM+ field-slice macro missing: {MACRO_PATH.name}")
    timeout_s = _resolve_timeout(timeout_s)
    dim = "2d" if str(dimension or "3d").strip().lower() == "2d" else "3d"
    planes_list = normalize_planes(planes, dimension=dim)
    center_list = _parse_center(center)

    from cfdautopipe.starccm_sphere import _run_bounded, resolve_starccm_home

    star_home = resolve_starccm_home(str(home) if home is not None else None)
    if star_home is None:
        raise StarCCMFieldSlicesError(
            "STAR-CCM+ 2306 home not found (set CFDAUTOPIPE_STARCCM_HOME or STARCCM_HOME)")
    launcher = star_home / "star" / "bin" / "starccm+.bat"
    if not launcher.is_file():
        raise StarCCMFieldSlicesError(f"STAR-CCM+ launcher missing: {launcher.name}")

    out_dir.mkdir(parents=True, exist_ok=True)
    if out_dir.is_symlink():
        raise StarCCMFieldSlicesError("export directory is a symlink")
    manifest_path = out_dir / "macro_field_slices.json"
    if manifest_path.is_file():
        # Never let a stale manifest from an earlier run masquerade as success.
        manifest_path.unlink()

    before = {
        "sha256": _sha256_file(sim_path),
        "bytes": sim_path.stat().st_size,
        "mtime_ns": sim_path.stat().st_mtime_ns,
    }
    env = dict(os.environ)
    env["STARCCM_HOME"] = str(star_home)
    env["CFDAUTOPIPE_SLICE_SIM"] = str(sim_path.resolve())
    env["CFDAUTOPIPE_SLICE_OUT"] = str(out_dir.resolve())
    env["CFDAUTOPIPE_SLICE_PLANES"] = _planes_env(planes_list)
    env["CFDAUTOPIPE_SLICE_DIMENSION"] = dim
    if center_list is not None:
        env["CFDAUTOPIPE_SLICE_CENTER"] = ",".join(format(x, ".17g") for x in center_list)
    else:
        env.pop("CFDAUTOPIPE_SLICE_CENTER", None)
    cmd = ["cmd.exe", "/d", "/c", "call", str(launcher),
           "-batch", str(MACRO_PATH), "-np", "1"]
    proc = _run_bounded(cmd, out_dir, env, timeout_s, "starccm_field_slices")
    after = {
        "sha256": _sha256_file(sim_path),
        "bytes": sim_path.stat().st_size,
        "mtime_ns": sim_path.stat().st_mtime_ns,
    }
    if after["sha256"] != before["sha256"]:
        raise StarCCMFieldSlicesError("source .sim changed during read-only export; refusing result")
    if proc.get("timed_out"):
        raise StarCCMFieldSlicesError(
            f"STAR-CCM+ field-slice export timed out after {timeout_s:.0f}s "
            f"(bounded process tree terminated; exit_code={proc.get('exit_code')})")

    manifest = _read_manifest(manifest_path)
    stdout_txt = out_dir / "starccm_field_slices_stdout.txt"
    marker_status = ""
    if stdout_txt.is_file():
        try:
            text = stdout_txt.read_text(encoding="utf-8", errors="replace")
            for line in reversed(text.splitlines()):
                if line.startswith("CFDAUTOPIPE_FIELD_SLICES_STATUS="):
                    marker_status = line.split("=", 1)[1].strip()
                    break
        except Exception:  # noqa: BLE001
            marker_status = ""
    if manifest is None:
        raise StarCCMFieldSlicesError(
            "STAR-CCM+ field-slice macro produced no manifest "
            f"(exit_code={proc.get('exit_code')}; marker={marker_status or 'none'})")
    if manifest.get("schema") != EXPORT_SCHEMA:
        raise StarCCMFieldSlicesError("STAR-CCM+ field-slice manifest schema mismatch")
    status = str(manifest.get("status") or "")
    if status not in ("ok", "partial", "failed"):
        raise StarCCMFieldSlicesError(f"STAR-CCM+ field-slice manifest has invalid status {status!r}")
    if marker_status and marker_status != status:
        raise StarCCMFieldSlicesError(
            f"STAR-CCM+ field-slice stdout marker {marker_status!r} != manifest status {status!r}")
    if status == "failed":
        errs = manifest.get("errors") or []
        detail = str(manifest.get("error") or (errs[-1] if errs else "unknown error"))
        raise StarCCMFieldSlicesError(f"STAR-CCM+ field-slice export failed: {detail[:400]}")
    return {
        "ok": True,
        "status": status,
        "manifest": manifest,
        "manifest_path": str(manifest_path),
        "export_dir": str(out_dir),
        "process": proc,
        "stdout_marker": marker_status,
        "sim_before": before,
        "sim_after": after,
        "sim_unchanged": True,
        "planes_requested": planes_list,
        "center_requested": center_list,
        "dimension": dim,
        "macro_path": str(MACRO_PATH),
        "macro_sha256": _sha256_file(MACRO_PATH),
    }


# ---------------------------------------------------------------------------
# CSV parsing + binning
# ---------------------------------------------------------------------------
def _header_base(header: str) -> str:
    s = str(header or "").strip().lower()
    s = re.sub(r"\s*[\(\[]([^\)\]]*)[\)\]]\s*$", "", s).strip()
    return s


def _detect_columns(header: Sequence[str]) -> Dict[str, int]:
    roles: Dict[str, int] = {"x": -1, "y": -1, "z": -1,
                             "velocity-magnitude": -1, "pressure": -1}
    for i, h in enumerate(header):
        base = _header_base(h)
        if roles["x"] < 0 and (base in ("x", "x-coordinate", "x coordinate") or base.startswith("x ")):
            roles["x"] = i
        elif roles["y"] < 0 and (base in ("y", "y-coordinate", "y coordinate") or base.startswith("y ")):
            roles["y"] = i
        elif roles["z"] < 0 and (base in ("z", "z-coordinate", "z coordinate") or base.startswith("z ")):
            roles["z"] = i
        elif roles["velocity-magnitude"] < 0 and base in (
                "velocity: magnitude", "velocity magnitude", "velocitymagnitude",
                "magnitude of velocity", "velocity-magnitude"):
            roles["velocity-magnitude"] = i
        elif roles["pressure"] < 0 and base in ("pressure", "pressure (pa)"):
            roles["pressure"] = i
    return roles


def _role_matches(header: str, role: str) -> bool:
    base = _header_base(header)
    if role == "x":
        return base in ("x", "x-coordinate", "x coordinate") or base.startswith("x ")
    if role == "y":
        return base in ("y", "y-coordinate", "y coordinate") or base.startswith("y ")
    if role == "z":
        return base in ("z", "z-coordinate", "z coordinate") or base.startswith("z ")
    if role == "velocity-magnitude":
        return base in ("velocity: magnitude", "velocity magnitude", "velocitymagnitude",
                        "magnitude of velocity", "velocity-magnitude")
    if role == "pressure":
        return base in ("pressure", "pressure (pa)")
    return False


def read_xyz_csv(path: Path | str, column_index: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Read one STAR-CCM+ ``XyzInternalTable`` CSV export.

    Returns coordinates, per-variable value lists (``None`` when the column is
    absent) and the header.  Rows with non-numeric/missing fields raise: a
    garbled export is never silently dropped.
    """
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            try:
                header_raw = next(reader)
            except StopIteration as exc:
                raise StarCCMFieldSlicesError(f"{path.name}: empty CSV") from exc
            header = [str(h).strip() for h in header_raw]
            if not header or any(not h for h in header) or len(set(header)) != len(header):
                raise StarCCMFieldSlicesError(f"{path.name}: invalid/duplicate CSV header")
            roles = _detect_columns(header)
            if isinstance(column_index, Mapping):
                for role in roles:
                    raw = column_index.get(role)
                    if raw is None:
                        continue
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)) \
                            or not float(raw).is_integer():
                        raise StarCCMFieldSlicesError(f"{path.name}: column index for {role} invalid")
                    idx = int(raw)
                    if idx < -1 or idx >= len(header):
                        raise StarCCMFieldSlicesError(f"{path.name}: column index out of range for {role}")
                    if idx >= 0 and not _role_matches(header[idx], role):
                        raise StarCCMFieldSlicesError(
                            f"{path.name}: column {idx} ({header[idx]!r}) does not look like {role}")
                    roles[role] = idx
            for role in ("x", "y", "z"):
                if roles[role] < 0:
                    raise StarCCMFieldSlicesError(f"{path.name}: missing {role} coordinate column")
            need = max([roles["x"], roles["y"], roles["z"]]
                       + [i for i in (roles["velocity-magnitude"], roles["pressure"]) if i >= 0])
            xs: List[float] = []
            ys: List[float] = []
            zs: List[float] = []
            vmag: Optional[List[float]] = [] if roles["velocity-magnitude"] >= 0 else None
            pres: Optional[List[float]] = [] if roles["pressure"] >= 0 else None
            row_count = 0
            for lineno, row in enumerate(reader, start=2):
                if not row or not any(str(c).strip() for c in row):
                    continue
                if len(row) <= need:
                    raise StarCCMFieldSlicesError(
                        f"{path.name} row {lineno}: expected at least {need + 1} columns, got {len(row)}")
                try:
                    x = float(row[roles["x"]])
                    y = float(row[roles["y"]])
                    z = float(row[roles["z"]])
                    v = float(row[roles["velocity-magnitude"]]) if vmag is not None else None
                    p = float(row[roles["pressure"]]) if pres is not None else None
                except (TypeError, ValueError, IndexError) as exc:
                    raise StarCCMFieldSlicesError(
                        f"{path.name} row {lineno}: invalid numeric value") from exc
                xs.append(x)
                ys.append(y)
                zs.append(z)
                if vmag is not None:
                    vmag.append(v)  # type: ignore[arg-type]
                if pres is not None:
                    pres.append(p)  # type: ignore[arg-type]
                row_count += 1
    except StarCCMFieldSlicesError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise StarCCMFieldSlicesError(f"{path.name}: CSV read failed: {type(exc).__name__}: {exc}") from exc
    if row_count <= 0:
        raise StarCCMFieldSlicesError(f"{path.name}: no data rows")
    columns = {role: (header[idx] if idx >= 0 else None) for role, idx in roles.items()}
    return {
        "name": path.name,
        "header": header,
        "rows": row_count,
        "x": xs, "y": ys, "z": zs,
        "variables": {"velocity-magnitude": vmag, "pressure": pres},
        "columns": columns,
        "column_index": dict(roles),
    }


def _prepare_bins(u: Sequence[float], v: Sequence[float], max_grid: int) -> Dict[str, Any]:
    import numpy as np

    ua = np.asarray(u, dtype=float)
    va = np.asarray(v, dtype=float)
    if ua.ndim != 1 or va.ndim != 1 or ua.size != va.size or ua.size == 0:
        raise StarCCMFieldSlicesError("coordinate array length mismatch")
    ok = np.isfinite(ua) & np.isfinite(va)
    if not bool(np.any(ok)):
        raise StarCCMFieldSlicesError("no finite coordinates in exported plane CSV")
    uf = ua[ok]
    vf = va[ok]
    umin, umax = float(np.min(uf)), float(np.max(uf))
    vmin, vmax = float(np.min(vf)), float(np.max(vf))
    n = int(uf.size)
    nx, ny = FS._grid_dims(umax - umin, vmax - vmin, int(max_grid), n)
    eps_u = (umax - umin) * 1e-12 + 1e-300
    eps_v = (vmax - vmin) * 1e-12 + 1e-300
    ix = np.clip(np.floor((uf - umin) / (umax - umin + eps_u) * nx).astype(int), 0, nx - 1)
    iy = np.clip(np.floor((vf - vmin) / (vmax - vmin + eps_v) * ny).astype(int), 0, ny - 1)
    bins = iy * nx + ix
    fill = float(np.unique(bins).size) / float(max(1, nx * ny))
    return {
        "ok_mask": ok, "bins": bins, "nx": int(nx), "ny": int(ny),
        "umin": umin, "umax": umax, "vmin": vmin, "vmax": vmax,
        "uc": [float(umin + (i + 0.5) * (umax - umin) / nx) for i in range(nx)],
        "vc": [float(vmin + (j + 0.5) * (vmax - vmin) / ny) for j in range(ny)],
        "fill": fill, "coord_samples": n,
        "nonfinite_xy_count": int(ua.size - n),
    }


def _aggregate_values(values: Optional[Sequence[float]], bins_info: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    import numpy as np

    if values is None:
        return None
    arr = np.asarray(values, dtype=float)
    ok = bins_info["ok_mask"]
    if arr.shape != ok.shape:
        raise StarCCMFieldSlicesError("value/coordinate array length mismatch")
    a = arr[ok]
    finite = np.isfinite(a)
    n_finite = int(np.count_nonzero(finite))
    if n_finite == 0:
        return {"available": False, "reason": "all sampled values are non-finite",
                "sample_count": int(arr.size), "binned_count": 0}
    bins = bins_info["bins"]
    nx, ny = int(bins_info["nx"]), int(bins_info["ny"])
    sums = np.bincount(bins[finite], weights=a[finite], minlength=nx * ny).astype(float)
    counts = np.bincount(bins[finite], minlength=nx * ny).astype(int)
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
    fv = a[finite]
    return {
        "available": True, "grid2": grid2, "values": rows,
        "min": float(np.min(fv)), "max": float(np.max(fv)), "mean": float(np.mean(fv)),
        "sample_count": int(arr.size), "binned_count": int(np.count_nonzero(nz)),
        "nonfinite_count": int(arr.size - n_finite),
        "aggregation": "mean of real finite STAR-CCM+ plane-section table samples in each bin",
    }


# ---------------------------------------------------------------------------
# document construction (same field_slices.v1 shape as live/Fluent backfill)
# ---------------------------------------------------------------------------
def _policy_name(dim: str, slices: Sequence[Mapping[str, Any]],
                 center: Optional[Sequence[float]]) -> str:
    if dim == "2d":
        if len(slices) == 1 and slices[0].get("axis") == "z" and slices[0].get("id") == "xy_plane":
            return "default_2d_single_xy"
        return "custom_planes"
    if [str(s.get("id")) for s in slices] == ["x_mid", "y_mid", "z_mid"] \
            and [s.get("axis") for s in slices] == ["x", "y", "z"]:
        if isinstance(center, Sequence) and len(center) == 3:
            try:
                same = all(abs(float(s.get("position")) - float(center[i])) <= 1e-12
                           for i, s in enumerate(slices))
            except (TypeError, ValueError):
                same = False
            if same:
                return "default_3d_three_orthogonal"
    return "custom_planes"


def build_doc_from_exports(
    manifest: Mapping[str, Any],
    export_dir: Path | str,
    png_dir: Path | str,
    *,
    name: str,
    max_grid: int = DEFAULT_MAX_GRID,
    generated_at: Optional[str] = None,
    job_id: Optional[str] = None,
    sim_rel: Optional[str] = None,
    sim_sha256: Optional[str] = None,
    sim_bytes: Optional[int] = None,
    macro_sha256: Optional[str] = None,
    dimension: Optional[str] = None,
    export_meta: Optional[Mapping[str, Any]] = None,
    planes_requested: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a ``field_slices.v1`` doc + PNGs from real STAR export CSVs.

    Returns ``{"doc": ..., "summary": ..., "pngs": [...], "source_csv": [...],
    "doc_bytes": ..., "doc_sha256": ...}``.  Nothing is written for the doc
    itself here; PNGs are written into ``png_dir``.
    """
    export_dir = Path(export_dir)
    png_dir = Path(png_dir)
    max_grid = _resolve_max_grid(max_grid)
    generated_at = generated_at or _now_iso()
    base_name = _safe_name(name, 40)
    if not base_name:
        raise StarCCMFieldSlicesError("empty field-slice name")
    if str(manifest.get("schema") or "") != EXPORT_SCHEMA:
        raise StarCCMFieldSlicesError("STAR-CCM+ export manifest schema mismatch")
    if str(manifest.get("status") or "") not in ("ok", "partial"):
        raise StarCCMFieldSlicesError("STAR-CCM+ export manifest is not ok/partial")
    dim = "2d" if str(dimension or manifest.get("dimension") or "3d").strip().lower() == "2d" else "3d"

    raw_bounds = manifest.get("bounds")
    if not (isinstance(raw_bounds, Sequence) and not isinstance(raw_bounds, (str, bytes))
            and len(raw_bounds) == 6 and all(_as_float(x) is not None for x in raw_bounds)):
        raise StarCCMFieldSlicesError("STAR-CCM+ export manifest has no finite domain bounds")
    bx = [float(raw_bounds[0]), float(raw_bounds[1])]
    by = [float(raw_bounds[2]), float(raw_bounds[3])]
    bz = [float(raw_bounds[4]), float(raw_bounds[5])]
    bounds = {"x": bx, "y": by, "z": bz}
    domain_scale = max(1.0, bx[1] - bx[0], by[1] - by[0], bz[1] - bz[0])
    raw_center = manifest.get("center")
    if isinstance(raw_center, Sequence) and len(raw_center) == 3 \
            and all(_as_float(x) is not None for x in raw_center):
        center = [float(x) for x in raw_center]
    else:
        center = [(bounds[a][0] + bounds[a][1]) / 2.0 for a in ("x", "y", "z")]
    center_source = str(manifest.get("center_source") or "fv_region_extents")[:40]

    planes_in = manifest.get("planes")
    if not isinstance(planes_in, Sequence) or not planes_in:
        raise StarCCMFieldSlicesError("STAR-CCM+ export manifest has no planes")
    errors: List[Dict[str, Any]] = []
    for i, e in enumerate(manifest.get("errors") or []):
        if i >= 16:
            break
        errors.append({"stage": "starccm_export", "error": FS.sp_safe(e, 300)})

    slices: List[Dict[str, Any]] = []
    png_entries: List[Dict[str, Any]] = []
    source_csv: List[Dict[str, Any]] = []
    total_rows = 0
    grid_cells = 0
    for p in planes_in:
        if not isinstance(p, Mapping):
            continue
        sid = str(p.get("id") or "")
        axis = str(p.get("axis") or "")
        if not _PLANE_ID_RE.match(sid) or axis not in ("x", "y", "z"):
            errors.append({"stage": "plane", "slice": sid[:40], "error": "invalid plane id/axis in export"})
            continue
        pos = _as_float(p.get("position"))
        if pos is None:
            errors.append({"stage": "plane", "slice": sid, "error": "plane has no finite position"})
            continue
        normal_raw = p.get("normal")
        if isinstance(normal_raw, Sequence) and len(normal_raw) == 3 \
                and all(_as_float(x) is not None for x in normal_raw):
            normal = [float(x) for x in normal_raw]
        else:
            normal = [1.0 if axis == a else 0.0 for a in ("x", "y", "z")]
        axes = {"u": FS._AXIS_U[axis], "v": FS._AXIS_V[axis], "normal": axis}
        sl: Dict[str, Any] = {
            "id": sid, "axis": axis, "normal": normal, "position": pos,
            "plane": FS._PLANE_NAME[axis], "axes": axes, "unit": "m",
            "status": "unavailable", "reason": None,
            "bounds": None, "nx": None, "ny": None, "grid": None,
            "variables": {}, "sample_count": 0, "binned_count": 0,
            "geometry_mode": "starccm_xyz_internal_table",
            "surface": f"cfa_field_slice_{sid}",
            "surface_kind": "starccm_plane_section",
            "sampling_source": BACKFILL_SAMPLING_SOURCE,
            "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
            "warnings": [],
        }
        if str(p.get("status") or "") != "ok":
            sl["reason"] = FS.sp_safe(p.get("error") or "STAR-CCM+ plane export failed", 400)
            errors.append({"stage": "plane", "slice": sid, "error": sl["reason"]})
            slices.append(sl)
            continue
        csv_name = str(p.get("csv") or "")
        if not _CSV_NAME_RE.match(csv_name):
            sl["reason"] = "invalid exported CSV name"
            errors.append({"stage": "plane", "slice": sid, "error": sl["reason"]})
            slices.append(sl)
            continue
        csv_path = export_dir / csv_name
        try:
            if not csv_path.is_file() or csv_path.is_symlink():
                raise StarCCMFieldSlicesError(f"exported CSV missing: {csv_name}")
            parsed = read_xyz_csv(csv_path, p.get("column_index") if isinstance(p.get("column_index"), Mapping) else None)
            if isinstance(p.get("rows"), int) and int(p["rows"]) != int(parsed["rows"]):
                raise StarCCMFieldSlicesError(
                    f"{csv_name}: row count {parsed['rows']} != manifest rows {p['rows']}")
            coords = [parsed["x"], parsed["y"], parsed["z"]]
            ai = FS._AXIS_INDEX[axis]
            iu = FS._AXIS_INDEX[axes["u"]]
            iv = FS._AXIS_INDEX[axes["v"]]
            u = coords[iu]
            v = coords[iv]
            deviation = max(abs(float(c) - pos) for c in coords[ai])
            if deviation > 1e-4 * domain_scale:
                raise StarCCMFieldSlicesError(
                    f"exported samples are not on the requested {axis}={pos:g} plane "
                    f"(max normal deviation {deviation:.3g} m)")
            if deviation > 1e-9 * domain_scale:
                sl["warnings"].append(
                    f"samples deviate from requested plane by up to {deviation:.3g} m")
            sl["normal_deviation_max"] = float(deviation)
            bins_info = _prepare_bins(u, v, max_grid)
            sl["bounds"] = {"u": [bins_info["umin"], bins_info["umax"]],
                            "v": [bins_info["vmin"], bins_info["vmax"]]}
            sl["nx"] = int(bins_info["nx"])
            sl["ny"] = int(bins_info["ny"])
            sl["grid"] = {"u": bins_info["uc"], "v": bins_info["vc"],
                          "layout": "values[j][i]: j indexes v (v_min at j=0), i indexes u (u_min at i=0)"}
            sl["sample_count"] = int(parsed["rows"])
            sl["fill"] = float(bins_info["fill"])
            sl["row_count"] = int(parsed["rows"])
            ok_vars: List[str] = []
            for var in BACKFILL_VARIABLES:
                unit = FS.WATCH_VARIABLES[var]["unit"]
                agg = _aggregate_values(parsed["variables"].get(var), bins_info)
                if agg is None:
                    sl["variables"][var] = {
                        "unit": unit, "available": False, "values": None,
                        "min": None, "max": None, "mean": None,
                        "sample_count": 0, "binned_count": 0,
                        "reason": f"{var} column not exported by STAR-CCM+ table",
                    }
                    errors.append({"stage": "scalar_field", "slice": sid, "variable": var,
                                   "error": f"{var} column not exported"})
                    continue
                if not agg.get("available"):
                    sl["variables"][var] = {
                        "unit": unit, "available": False, "values": None,
                        "min": None, "max": None, "mean": None,
                        "sample_count": agg.get("sample_count", 0), "binned_count": 0,
                        "reason": agg.get("reason", "variable unavailable"),
                    }
                    errors.append({"stage": "scalar_field", "slice": sid, "variable": var,
                                   "error": agg.get("reason", "variable unavailable")})
                    continue
                png_name = f"{base_name}_{FS._safe_name(sid, 32)}_{FS._safe_name(var, 32)}.png"
                png_path = png_dir / png_name
                png_meta = FS._render_png(
                    agg["grid2"], png_path,
                    title=f"{sid} / {var} [STAR-CCM+ final export]",
                    unit=unit, vmin=float(agg["min"]), vmax=float(agg["max"]))
                rel_file = f"{FS.FIELD_SLICES_DIRNAME}/{png_name}"
                sl["variables"][var] = {
                    "unit": unit, "available": True, "values": agg["values"],
                    "min": agg["min"], "max": agg["max"], "mean": agg["mean"],
                    "sample_count": agg["sample_count"], "binned_count": agg["binned_count"],
                    "nonfinite_count": agg["nonfinite_count"],
                    "aggregation": agg["aggregation"],
                    "png": {"file": rel_file, "sha256": png_meta["sha256"], "bytes": png_meta["bytes"]},
                }
                png_entries.append({
                    "kind": "png", "variable": var, "file": rel_file,
                    "sha256": png_meta["sha256"], "bytes": png_meta["bytes"],
                })
                ok_vars.append(var)
            sl["binned_count"] = int(max(
                [int((sl["variables"][v].get("binned_count") or 0)) for v in ok_vars] or [0]))
            if len(ok_vars) == len(BACKFILL_VARIABLES):
                sl["status"] = "ok"
                sl["reason"] = None
            elif ok_vars:
                sl["status"] = "partial"
                sl["reason"] = "missing variables: " + ", ".join(
                    v for v in BACKFILL_VARIABLES if v not in ok_vars)
            else:
                sl["status"] = "unavailable"
                sl["reason"] = "no requested variable could be sampled on this plane"
            total_rows += int(parsed["rows"])
            grid_cells += int(bins_info["nx"]) * int(bins_info["ny"])
            source_csv.append({
                "name": csv_path.name,
                "path": f"{FS.FIELD_SLICES_DIRNAME}/{EXPORT_DIRNAME}/{csv_path.name}",
                "role": f"{sid} ({axis}={pos:g} m): x/y/z + velocity-magnitude + pressure samples",
                "sha256": _sha256_file(csv_path),
                "rows": int(parsed["rows"]),
                "bytes": int(csv_path.stat().st_size),
            })
        except Exception as exc:  # noqa: BLE001
            sl["status"] = "unavailable"
            sl["reason"] = FS.sp_safe(f"{type(exc).__name__}: {exc}", 400)
            errors.append({"stage": "plane", "slice": sid, "error": sl["reason"]})
        slices.append(sl)

    statuses = [s.get("status") for s in slices]
    if statuses and all(s == "ok" for s in statuses):
        status = "sampled"
    elif any(s in ("ok", "partial") for s in statuses):
        status = "partial"
    else:
        status = "unavailable"
    if status == "unavailable":
        # Fail closed: no real data could be attached; do not emit a sampled-looking doc.
        raise StarCCMFieldSlicesError(
            "no STAR-CCM+ plane produced usable field samples: "
            + "; ".join(str(e.get("error") or "") for e in errors[:4])[:500])

    policy = _policy_name(dim, slices, center)
    sim_file = str(manifest.get("sim_file") or "")[:160]
    sim_info: Dict[str, Any] = {"file": sim_file}
    if sim_sha256:
        sim_info["sha256"] = str(sim_sha256)
    if isinstance(sim_bytes, int):
        sim_info["bytes"] = int(sim_bytes)
    if sim_rel:
        sim_info["run_relative_path"] = str(sim_rel)[:200]
    macro_info = {"file": "StarCCMFieldSlicesMacro.java"}
    if macro_sha256:
        macro_info["sha256"] = str(macro_sha256)
    provenance: Dict[str, Any] = {
        "kind": BACKFILL_SOURCE,
        "source": BACKFILL_SOURCE,
        "source_stage": BACKFILL_STAGE,
        "sampling_mode": BACKFILL_SOURCE,
        "derivation": (
            "read-only STAR-CCM+ 2306 batch macro opened the existing solved .sim, created plane "
            "sections in memory, extracted real Velocity Magnitude + Pressure samples with "
            "XyzInternalTable and exported CSV; Python bin-means those real samples onto bounded "
            "grids with the existing field_slices renderer; no solver/mesher run, no saveState, "
            "no interpolation, no zero-filling"),
        "generated_at": generated_at,
        "library": BACKFILL_LIBRARY,
        "realtime": False,
        "live_step": False,
        "row_count": int(total_rows),
        "grid_cells": int(grid_cells),
        "source_csv": source_csv,
        "outputs": list(png_entries),
        "manifest": f"{FS.FIELD_SLICES_DIRNAME}/starccm_backfill_manifest.json",
        "notes": "derived from a read-only STAR-CCM+ final export of an existing .sim; not realtime/live-step sampling",
        "driver": "starccm",
        "sim": sim_info,
        "macro": macro_info,
        "star_version": str(manifest.get("star_version") or "")[:300],
        "read_only": True,
        "saved_simulation": False,
        "solver_iterations": 0,
        "mesher_runs": 0,
        "planes": [{"id": s["id"], "axis": s["axis"], "position": s["position"]}
                   for s in slices],
        "planes_requested": [
            {"id": str(p.get("id")), "axis": str(p.get("axis")),
             "position": None if p.get("position") is None else float(p.get("position"))}
            for p in (planes_requested if planes_requested is not None else slices)
        ],
        "dimension": dim,
        "max_grid": int(max_grid),
        "variables": list(BACKFILL_VARIABLES),
    }
    if isinstance(export_meta, Mapping) and export_meta:
        provenance["export"] = json.loads(json.dumps(export_meta, ensure_ascii=False))
    doc: Dict[str, Any] = {
        "schema": FS.FIELD_SLICES_SCHEMA,
        "name": base_name,
        "dimension": dim,
        "policy": policy,
        "status": status,
        "source": BACKFILL_SOURCE,
        "source_stage": BACKFILL_STAGE,
        "driver": "starccm",
        "supported": True,
        "enabled": True,
        "realtime": False,
        "live_step": False,
        "variables": list(BACKFILL_VARIABLES),
        "units": {v: FS.WATCH_VARIABLES[v]["unit"] for v in BACKFILL_VARIABLES},
        "max_grid": int(max_grid),
        "center": center,
        "center_source": center_source,
        "bounds": bounds,
        "surface_unit": "m",
        "step": None, "time_s": None, "iteration": None,
        "sampled_at": generated_at,
        "generated_at": generated_at,
        "sampling_source": BACKFILL_SAMPLING_SOURCE,
        "slices": slices,
        "errors": errors[:FS.MAX_ERRORS],
        "provenance": provenance,
    }
    doc_bytes = (json.dumps(doc, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")) + "\n").encode("utf-8")
    doc_sha = FB._sha256_bytes(doc_bytes)
    summary = _summary_from_doc(doc, job_id=job_id)
    return {
        "doc": doc, "summary": summary, "pngs": png_entries, "source_csv": source_csv,
        "doc_bytes": doc_bytes, "doc_sha256": doc_sha,
    }


def _summary_from_doc(doc: Mapping[str, Any], *, job_id: Optional[str]) -> Dict[str, Any]:
    summary = FS.slices_public_summary(doc)
    summary.update({
        "schema": FS.FIELD_SLICES_SCHEMA,
        "available": bool(summary.get("available")),
        "enabled": True, "supported": True,
        "status": doc.get("status"),
        "dimension": doc.get("dimension"), "policy": doc.get("policy"),
        "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
        "driver": "starccm", "sampling_mode": BACKFILL_SOURCE,
        "realtime": False, "live_step": False,
        "sampled_at": doc.get("sampled_at"), "generated_at": doc.get("generated_at"),
        "sampling_source": BACKFILL_SAMPLING_SOURCE,
        "variables": list(doc.get("variables") or []),
        "units": dict(doc.get("units") or {}),
        "max_grid": doc.get("max_grid"),
        "center": doc.get("center"), "center_source": doc.get("center_source"),
        "bounds": doc.get("bounds"), "surface_unit": "m",
        "step": None, "time_s": None, "iteration": None, "errors": [],
    })
    for sl in summary.get("slices") or []:
        if not isinstance(sl, dict):
            continue
        for vn, vi in (sl.get("variables") or {}).items():
            if not isinstance(vi, dict) or not isinstance(vi.get("png"), dict):
                continue
            png = vi["png"]
            fname = Path(str(png.get("file") or "")).name
            if job_id and fname:
                png["url"] = f"/api/jobs/{job_id}/field_slices/{fname}"
        sl["pngs"] = {vn: vi.get("png") for vn, vi in (sl.get("variables") or {}).items()
                      if isinstance(vi, dict) and isinstance(vi.get("png"), dict)}
    summary["errors"] = list(doc.get("errors") or [])
    return summary


# ---------------------------------------------------------------------------
# job-store backfill
# ---------------------------------------------------------------------------
def _find_our_event(events: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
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


def _find_other_sampled_event(events: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    for ev in reversed(list(events)):
        if ev.get("type") != "field_slices":
            continue
        fs = ev.get("field_slices")
        if not isinstance(fs, Mapping):
            continue
        prov = fs.get("provenance")
        if isinstance(prov, Mapping) and prov.get("kind") == BACKFILL_SOURCE:
            continue
        if str(fs.get("status") or "") in ("sampled", "partial") or fs.get("available") is True:
            return ev
    return None


def _existing_backfill_provenance(job_dir: Path, event: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    fs = event.get("field_slices") if isinstance(event, Mapping) else None
    if not isinstance(fs, Mapping):
        return None
    art = fs.get("artifact")
    if not isinstance(art, Mapping):
        return None
    rel = art.get("file") if isinstance(art.get("file"), str) else None
    if not isinstance(rel, str) or not rel.startswith("field_slices/") or ".." in rel or "\\" in rel:
        return None
    p = (job_dir / rel).resolve()
    try:
        p.relative_to(job_dir.resolve())
    except Exception:  # noqa: BLE001
        return None
    if not p.is_file() or p.is_symlink():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    prov = doc.get("provenance") if isinstance(doc, dict) else None
    return prov if isinstance(prov, Mapping) else None


def _snapshot_tree(root: Path) -> Dict[str, List[Any]]:
    snap: Dict[str, List[Any]] = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        try:
            if p.is_symlink():
                snap[rel] = ["symlink", os.readlink(p)]
            elif p.is_file():
                st = p.stat()
                snap[rel] = ["file", int(st.st_size), int(st.st_mtime_ns)]
            elif p.is_dir():
                snap[rel] = ["dir"]
        except OSError:
            snap[rel] = ["unreadable"]
    return snap


def _existing_config_matches(prov: Mapping[str, Any], *, sim_sha256: str,
                             planes: Sequence[Mapping[str, Any]], max_grid: int,
                             dimension: str) -> bool:
    sim = prov.get("sim") if isinstance(prov.get("sim"), Mapping) else {}
    if str(sim.get("sha256") or "") != sim_sha256:
        return False
    if list(prov.get("variables") or []) != list(BACKFILL_VARIABLES):
        return False
    try:
        existing_planes = [{"id": str(p.get("id")), "axis": str(p.get("axis")),
                            "position": None if _as_float(p.get("position")) is None
                            else float(p["position"])}
                           for p in (prov.get("planes_requested") or [])]
    except Exception:  # noqa: BLE001
        return False
    if existing_planes != list(planes):
        return False
    if int(prov.get("max_grid") or 0) != int(max_grid):
        return False
    if str(prov.get("dimension") or "") != str(dimension):
        return False
    return True


def backfill_job_from_starccm_sim(
    *,
    job_dir: Path | str,
    run_dir: Path | str,
    job_id: str,
    sim_rel: str,
    max_grid: int = DEFAULT_MAX_GRID,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    home: Optional[str | Path] = None,
    name: Optional[str] = None,
    planes: Any = None,
    center: Any = None,
    dimension: str = "3d",
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """Export slices from ``run_dir/sim_rel`` and attach them to one finished job.

    Read-only on ``run_dir`` (snapshot + .sim SHA checked before/after); only
    writes new files under ``job_dir/field_slices`` and appends one
    ``field_slices`` event to ``job_dir/progress.jsonl``.
    """
    job_dir = Path(job_dir)
    run_dir = Path(run_dir)
    max_grid = _resolve_max_grid(max_grid)
    timeout_s = _resolve_timeout(timeout_s)
    dim = "2d" if str(dimension or "3d").strip().lower() == "2d" else "3d"
    planes_list = normalize_planes(planes, dimension=dim)
    center_list = _parse_center(center)
    try:
        rel = FB._rel_source_name(sim_rel)
    except FB.BackfillError as exc:
        raise StarCCMFieldSlicesError(str(exc)) from exc
    if not rel.lower().endswith(".sim"):
        raise StarCCMFieldSlicesError("sim_rel must name a .sim file inside the run directory")
    try:
        sim_path = FB._resolve_inside(run_dir, rel)
    except FB.BackfillError as exc:
        raise StarCCMFieldSlicesError(str(exc)) from exc
    if not run_dir.is_dir() or run_dir.is_symlink():
        raise StarCCMFieldSlicesError("run directory missing or symlink")
    sim_sha = _sha256_file(sim_path)
    sim_bytes = int(sim_path.stat().st_size)
    sim_mtime_ns = int(sim_path.stat().st_mtime_ns)

    try:
        meta, progress_path, old_raw, events = FB._read_job_store(job_dir, job_id)
    except FB.BackfillError as exc:
        raise StarCCMFieldSlicesError(str(exc)) from exc

    existing_ours = _find_our_event(events)
    if existing_ours is not None:
        prov = _existing_backfill_provenance(job_dir, existing_ours)
        if prov is None:
            raise StarCCMFieldSlicesError(
                "existing starccm_final_export_backfill event has no readable artifact; refusing to overwrite")
        if _existing_config_matches(prov, sim_sha256=sim_sha, planes=planes_list,
                                    max_grid=max_grid, dimension=dim):
            manifest_path = job_dir / FS.FIELD_SLICES_DIRNAME / "starccm_backfill_manifest.json"
            return {
                "ok": True, "job_id": job_id, "status": "already_backfilled",
                "appended": False, "event_seq": existing_ours.get("seq"),
                "summary": dict(existing_ours.get("field_slices") or {}),
                "manifest": str(manifest_path), "manifest_exists": manifest_path.is_file(),
            }
        raise StarCCMFieldSlicesError(
            "existing starccm_final_export_backfill field_slices event differs from current "
            "sim/config; refusing to overwrite")
    other = _find_other_sampled_event(events)
    if other is not None:
        raise StarCCMFieldSlicesError(
            "job already has a sampled field_slices event; refusing to overwrite it with a STAR backfill")

    run_before = _snapshot_tree(run_dir)
    slices_dir = job_dir / FS.FIELD_SLICES_DIRNAME
    if slices_dir.is_symlink():
        raise StarCCMFieldSlicesError("job field_slices directory is a symlink")
    slices_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = slices_dir / f".starccm_export_tmp_{os.getpid()}"
    if tmp_dir.exists():
        # Only ever remove our own scratch directory inside job_dir/field_slices.
        resolved_tmp = tmp_dir.resolve()
        try:
            resolved_tmp.relative_to(slices_dir.resolve())
        except Exception as exc:  # noqa: BLE001
            raise StarCCMFieldSlicesError("unsafe temporary export directory") from exc
        shutil.rmtree(resolved_tmp, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=False)

    generated_at = now if isinstance(now, str) and now.strip() else _now_iso()
    export_dir = slices_dir / EXPORT_DIRNAME
    try:
        try:
            exp = export_field_slices_from_sim(
                sim_path, tmp_dir, home=home, timeout_s=timeout_s,
                planes=planes_list, center=center_list, dimension=dim)
        except StarCCMFieldSlicesError:
            raise
        # Move raw exports/logs into job_dir/field_slices/starccm_export atomically per file.
        if export_dir.is_symlink():
            raise StarCCMFieldSlicesError("export directory is a symlink")
        export_dir.mkdir(parents=True, exist_ok=True)
        moved: List[str] = []
        for src in sorted(tmp_dir.iterdir()):
            if not src.is_file() or src.is_symlink():
                continue
            data = src.read_bytes()
            FB._atomic_write_bytes(export_dir / src.name, data)
            moved.append(src.name)
        manifest_file = export_dir / "macro_field_slices.json"
        manifest = _read_manifest(manifest_file)
        if manifest is None:
            raise StarCCMFieldSlicesError("exported macro manifest missing after move")
        proc = exp["process"]
        base_name = _safe_name(name if name else job_id, 40)
        built = build_doc_from_exports(
            manifest, export_dir, slices_dir,
            name=base_name, max_grid=max_grid, generated_at=generated_at,
            job_id=job_id, sim_rel=rel, sim_sha256=sim_sha, sim_bytes=sim_bytes,
            macro_sha256=exp.get("macro_sha256"), dimension=dim,
            planes_requested=planes_list,
            export_meta={
                "macro": "StarCCMFieldSlicesMacro.java",
                "macro_sha256": exp.get("macro_sha256"),
                "status": manifest.get("status"),
                "star_version": manifest.get("star_version"),
                "elapsed_s": proc.get("elapsed_s"),
                "exit_code": proc.get("exit_code"),
                "timed_out": bool(proc.get("timed_out")),
                "stdout_sha256": proc.get("stdout_sha256"),
                "stderr_sha256": proc.get("stderr_sha256"),
                "planes_requested": planes_list,
                "center_requested": center_list,
                "dimension": dim,
            })
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # Re-check read-only guarantees after the export (before publishing anything).
    sim_after_sha = _sha256_file(sim_path)
    sim_after_bytes = int(sim_path.stat().st_size)
    sim_after_mtime_ns = int(sim_path.stat().st_mtime_ns)
    if sim_after_sha != sim_sha or sim_after_bytes != sim_bytes:
        raise StarCCMFieldSlicesError("source .sim changed during backfill; refusing to publish")
    run_after = _snapshot_tree(run_dir)
    if run_after != run_before:
        changed = sorted(set(run_after) ^ set(run_before)
                         | {k for k in set(run_after) & set(run_before) if run_after[k] != run_before[k]})
        raise StarCCMFieldSlicesError(
            "run directory changed during read-only backfill; refusing to publish: "
            + ", ".join(changed[:5]))

    doc = built["doc"]
    doc_bytes = built["doc_bytes"]
    doc_name = f"{base_name}_field_slices.json"
    doc_path = slices_dir / doc_name
    FB._atomic_write_bytes(doc_path, doc_bytes)
    doc_sha = FB._sha256_bytes(doc_bytes)
    doc_len = len(doc_bytes)

    summary = built["summary"]
    summary["artifact"] = {"file": f"{FS.FIELD_SLICES_DIRNAME}/{doc_name}",
                           "sha256": doc_sha, "bytes": doc_len}
    provenance = doc["provenance"]
    prov_summary = json.loads(json.dumps(provenance, ensure_ascii=False))
    prov_summary["outputs"] = list(provenance.get("outputs") or []) + [{
        "kind": "field_slices_json", "file": f"{FS.FIELD_SLICES_DIRNAME}/{doc_name}",
        "sha256": doc_sha, "bytes": doc_len,
    }]
    summary["provenance"] = prov_summary
    summary["artifact"] = {"file": f"{FS.FIELD_SLICES_DIRNAME}/{doc_name}",
                           "sha256": doc_sha, "bytes": doc_len}

    max_seq = max((int(e.get("seq") or 0) for e in events), default=0)
    seq = max_seq + 1
    event = FB._event_envelope(meta, seq=seq, ts=generated_at, event_type="field_slices")
    event["field_slices"] = summary
    event_line = json.dumps(event, ensure_ascii=False, allow_nan=False,
                            separators=(",", ":")) + "\n"
    event_bytes = event_line.encode("utf-8")
    if len(event_bytes) > MAX_EVENT_LINE_BYTES:
        raise StarCCMFieldSlicesError(
            f"field_slices event line is {len(event_bytes)} bytes (> {MAX_EVENT_LINE_BYTES})")
    old_sha = FB._sha256_bytes(old_raw)
    try:
        old_mode = os.stat(progress_path).st_mode & 0o777
    except OSError:
        old_mode = None
    prefix = old_raw
    if prefix and not prefix.endswith(b"\n"):
        prefix = prefix + b"\n"
    new_raw = prefix + event_bytes
    FB._atomic_write_bytes(progress_path, new_raw, mode=old_mode)
    new_sha = FB._sha256_bytes(new_raw)

    manifest_doc: Dict[str, Any] = {
        "schema": BACKFILL_SCHEMA,
        "job_id": job_id, "generated_at": generated_at,
        "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
        "driver": "starccm", "supported": True, "realtime": False, "live_step": False,
        "run_dir_name": run_dir.name,
        "sim": {"name": sim_path.name, "path": rel, "sha256": sim_sha, "bytes": sim_bytes,
                "mtime_ns": sim_mtime_ns,
                "sha256_after": sim_after_sha, "bytes_after": sim_after_bytes,
                "mtime_ns_after": sim_after_mtime_ns},
        "macro": {"file": "StarCCMFieldSlicesMacro.java", "sha256": exp.get("macro_sha256")},
        "export": {
            "dir": f"{FS.FIELD_SLICES_DIRNAME}/{EXPORT_DIRNAME}",
            "files": moved,
            "manifest": f"{FS.FIELD_SLICES_DIRNAME}/{EXPORT_DIRNAME}/macro_field_slices.json",
            "star_version": manifest.get("star_version"),
            "elapsed_s": proc.get("elapsed_s"),
            "exit_code": proc.get("exit_code"),
            "timed_out": bool(proc.get("timed_out")),
            "stdout_file": f"{FS.FIELD_SLICES_DIRNAME}/{EXPORT_DIRNAME}/starccm_field_slices_stdout.txt",
            "stderr_file": f"{FS.FIELD_SLICES_DIRNAME}/{EXPORT_DIRNAME}/starccm_field_slices_stderr.txt",
            "stdout_sha256": proc.get("stdout_sha256"),
            "stderr_sha256": proc.get("stderr_sha256"),
        },
        "config": {"dimension": dim, "max_grid": max_grid, "variables": list(BACKFILL_VARIABLES),
                   "planes_requested": planes_list, "center_requested": center_list},
        "source_csv": provenance.get("source_csv") or [],
        "outputs": prov_summary["outputs"],
        "event": {"seq": seq, "type": "field_slices", "ts": generated_at,
                  "line_bytes": len(event_bytes)},
        "progress": {"file": "progress.jsonl",
                     "before_sha256": old_sha, "before_bytes": len(old_raw),
                     "after_sha256": new_sha, "after_bytes": len(new_raw)},
        "read_only": {
            "sim_sha256_before": sim_sha, "sim_sha256_after": sim_after_sha,
            "sim_bytes_before": sim_bytes, "sim_bytes_after": sim_after_bytes,
            "sim_mtime_ns_before": sim_mtime_ns, "sim_mtime_ns_after": sim_after_mtime_ns,
            "sim_unchanged": True, "run_dir_unchanged": True,
            "run_dir_files_snapshotted": len(run_before),
            "saved_simulation": False, "solver_iterations": 0, "mesher_runs": 0,
        },
        "untouched": ["job_meta.json", "result.json", "run.json", "config_snapshot.json",
                      "run directory (including the .sim)", "existing progress events",
                      "existing result images"],
        "notes": "STAR-CCM+ plane sections + XyzInternalTable were created in memory only; the .sim was never saved; values are real exported samples binned by field_slices renderer",
    }
    manifest_bytes = (json.dumps(manifest_doc, ensure_ascii=False, indent=2,
                                 allow_nan=False) + "\n").encode("utf-8")
    manifest_path = slices_dir / "starccm_backfill_manifest.json"
    FB._atomic_write_bytes(manifest_path, manifest_bytes)
    manifest_sha = FB._sha256_bytes(manifest_bytes)
    return {
        "ok": True, "job_id": job_id, "status": "backfilled", "appended": True,
        "event_seq": seq, "event_ts": generated_at,
        "event_line_bytes": len(event_bytes),
        "progress_before": {"sha256": old_sha, "bytes": len(old_raw)},
        "progress_after": {"sha256": new_sha, "bytes": len(new_raw)},
        "summary": summary, "artifact": summary["artifact"],
        "pngs": built["pngs"],
        "manifest": {"file": f"{FS.FIELD_SLICES_DIRNAME}/starccm_backfill_manifest.json",
                     "sha256": manifest_sha, "bytes": len(manifest_bytes)},
        "read_only": manifest_doc["read_only"],
        "export": manifest_doc["export"],
        "doc_path": str(doc_path), "manifest_path": str(manifest_path),
    }


# ---------------------------------------------------------------------------
# automatic terminal hook for new STAR-CCM+ runs
# ---------------------------------------------------------------------------
AUTO_BACKFILL_TIMEOUT_S = 120.0
AUTO_BACKFILL_ENV = "CFDAUTOPIPE_STARCCM_AUTO_FIELD_SLICES"
AUTO_BACKFILL_TIMEOUT_ENV = "CFDAUTOPIPE_STARCCM_AUTO_FIELD_SLICES_TIMEOUT_S"
AUTO_FAILURE_REASON = "starccm_field_slices_auto_export_failed"
AUTO_FAILURE_SAMPLING_MODE = "starccm_field_slices_auto_failure"


def _env_disabled(name: str) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return False
    return str(raw).strip().lower() in ("0", "false", "no", "off", "disabled", "none")


def _auto_failure_summary(*, dimension: str, reason: str, error: str,
                          generated_at: str) -> Dict[str, Any]:
    units = {v: FS.WATCH_VARIABLES[v]["unit"] for v in BACKFILL_VARIABLES}
    err_text = str(error or reason)[:400]
    return {
        "schema": FS.FIELD_SLICES_SCHEMA,
        "available": False, "enabled": True, "supported": True,
        "status": "unavailable", "dimension": dimension, "policy": "unavailable",
        "source": BACKFILL_SOURCE, "source_stage": BACKFILL_STAGE,
        "driver": "starccm", "sampling_mode": AUTO_FAILURE_SAMPLING_MODE,
        "realtime": False, "live_step": False,
        "sampled_at": generated_at, "generated_at": generated_at,
        "sampling_source": BACKFILL_SAMPLING_SOURCE,
        "variables": list(BACKFILL_VARIABLES), "units": units,
        "slices": [],
        "reason": str(reason or AUTO_FAILURE_REASON)[:240],
        "errors": [{"stage": "auto_backfill", "error": err_text}],
        "provenance": {
            "kind": BACKFILL_SOURCE, "source": BACKFILL_SOURCE,
            "source_stage": BACKFILL_STAGE,
            "sampling_mode": AUTO_FAILURE_SAMPLING_MODE,
            "generated_at": generated_at,
            "library": BACKFILL_LIBRARY,
            "realtime": False, "live_step": False,
            "derivation": (
                "automatic terminal STAR-CCM+ field-slice export was attempted after the run "
                "finished successfully but failed; the run result is unchanged and no slices "
                "or images were fabricated"),
            "notes": "automatic STAR-CCM+ field-slice export failed; no sampled field data",
        },
    }


def _append_auto_failure(
    job_dir: Path | str, job_id: str, *, dimension: str, error: str,
    reason: str = AUTO_FAILURE_REASON, now: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Append an explicit ``field_slices`` unavailable marker (+ warning) after a terminal run.

    Never raises and never overwrites an existing sampled field-slices event.
    Returns the summary stored on the event, or ``None`` when the store is unusable.
    """
    job_dir = Path(job_dir)
    try:
        meta, progress_path, old_raw, events = FB._read_job_store(job_dir, job_id)
    except Exception:  # noqa: BLE001 - reporting must never break the run
        return None
    # Never downgrade real sampled slices (ours or another driver's).
    for ev in reversed(events):
        if ev.get("type") != "field_slices":
            continue
        fs = ev.get("field_slices") if isinstance(ev.get("field_slices"), Mapping) else {}
        prov = fs.get("provenance") if isinstance(fs.get("provenance"), Mapping) else {}
        if str(fs.get("status") or "") in ("sampled", "partial") and fs.get("available") is True:
            return dict(fs)
        if prov.get("sampling_mode") == AUTO_FAILURE_SAMPLING_MODE \
                and fs.get("reason") == str(reason)[:240]:
            return dict(fs)
        break
    ts = now if isinstance(now, str) and now.strip() else _now_iso()
    summary = _auto_failure_summary(dimension=dimension, reason=reason, error=error,
                                    generated_at=ts)
    max_seq = max((int(e.get("seq") or 0) for e in events), default=0)
    warn = FB._event_envelope(meta, seq=max_seq + 1, ts=ts, event_type="warning")
    warn.update({
        "code": "STARCCM_FIELD_SLICES_AUTO_FAILED", "severity": "warning",
        "message": (f"automatic STAR-CCM+ field-slice export failed: {str(error)[:450]}")[:600],
    })
    ev = FB._event_envelope(meta, seq=max_seq + 2, ts=ts, event_type="field_slices")
    ev["field_slices"] = summary
    lines = [json.dumps(warn, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
             json.dumps(ev, ensure_ascii=False, allow_nan=False, separators=(",", ":"))]
    for line in lines:
        if len(line.encode("utf-8")) + 1 > MAX_EVENT_LINE_BYTES:
            return None
    prefix = old_raw
    if prefix and not prefix.endswith(b"\n"):
        prefix = prefix + b"\n"
    new_raw = prefix + ("\n".join(lines) + "\n").encode("utf-8")
    try:
        old_mode = os.stat(progress_path).st_mode & 0o777
    except OSError:
        old_mode = None
    try:
        FB._atomic_write_bytes(progress_path, new_raw, mode=old_mode)
    except Exception:  # noqa: BLE001
        return None
    return summary


def auto_backfill_after_run(
    cfg: Any = None,
    *,
    job_id: Optional[str] = None,
    job_store_dir: Optional[Path | str] = None,
    run_dir: Optional[Path | str] = None,
    sim_rel: Optional[str] = None,
    dimension: Optional[str] = None,
    timeout_s: Optional[float] = None,
    home: Optional[str | Path] = None,
    backfill_fn: Optional[Callable[..., Mapping[str, Any]]] = None,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """Best-effort automatic final-export slicing after a successful STAR run.

    Design contract:
    * ``results.field_slices.enabled`` (or its default: true when absent) decides
      whether to export; ``CFDAUTOPIPE_STARCCM_AUTO_FIELD_SLICES=0`` is an
      emergency kill switch.  When disabled nothing is launched and no event is
      written (the run's own ``not_sampled`` marker stays).
    * When enabled, calls ``backfill_fn`` (default
      :func:`backfill_job_from_starccm_sim`) after the run has already
      succeeded, honoring configured ``max_grid`` / ``planes`` / ``center`` /
      ``dimension``.  STAR always exports ``velocity-magnitude`` + ``pressure``.
    * Never raises: export failures/timeouts append one explicit
      ``field_slices`` ``status="unavailable"`` marker (with ``errors`` and a
      ``warning`` event) to the job store and return a structured failure; the
      run's success/status/result files are never modified.
    * ``backfill_fn`` is injectable for tests; monkeypatching
      ``backfill_job_from_starccm_sim`` also works.
    """
    info: Dict[str, Any] = {
        "enabled": None, "attempted": False, "ok": False,
        "status": "skipped", "reason": None,
    }
    try:
        dim = str(dimension or getattr(cfg, "dimension", "3d") or "3d").strip().lower()
        dim = "2d" if dim == "2d" else "3d"
        results = getattr(cfg, "results", None) if cfg is not None else None
        raw = getattr(results, "field_slices", None) if results is not None else None
        try:
            norm = FS.normalize_slice_config(raw, dimension=dim)
        except Exception as exc:  # noqa: BLE001 - bad config must not break a finished run
            info.update({"enabled": None, "status": "skipped",
                         "reason": "invalid_field_slices_config",
                         "warning": f"{type(exc).__name__}: {exc}"[:300]})
            return info
        info["enabled"] = bool(norm["enabled"])
        if _env_disabled(AUTO_BACKFILL_ENV):
            info.update({"enabled": False, "status": "disabled", "reason": "env_disabled"})
            return info
        if not norm["enabled"]:
            info.update({"ok": True, "status": "disabled",
                         "reason": "results.field_slices.enabled is false"})
            return info
        info["enabled"] = True

        if timeout_s is None:
            raw_t = os.environ.get(AUTO_BACKFILL_TIMEOUT_ENV)
            if raw_t and str(raw_t).strip():
                try:
                    timeout_s = float(raw_t)
                except ValueError:
                    timeout_s = AUTO_BACKFILL_TIMEOUT_S
            else:
                timeout_s = AUTO_BACKFILL_TIMEOUT_S
        try:
            timeout_s = _resolve_timeout(timeout_s)
        except Exception:  # noqa: BLE001
            timeout_s = AUTO_BACKFILL_TIMEOUT_S
        info["timeout_s"] = timeout_s

        missing: Optional[str] = None
        if not isinstance(job_id, str) or not job_id.strip():
            missing = "no_job_id"
        elif job_store_dir is None:
            missing = "job_store_unavailable"
        elif not isinstance(sim_rel, str) or not sim_rel.strip():
            missing = "no_sim_rel"
        elif run_dir is None or not Path(run_dir).is_dir():
            missing = "run_dir_missing"
        elif not (Path(run_dir) / sim_rel).is_file():
            missing = "sim_file_missing"
        if missing:
            info.update({"ok": False, "status": "skipped", "reason": missing,
                         "warning": f"automatic STAR-CCM+ field-slice export skipped: {missing}"})
            if missing in ("run_dir_missing", "sim_file_missing") \
                    and job_store_dir is not None and isinstance(job_id, str) and job_id.strip():
                marker = _append_auto_failure(Path(job_store_dir) / job_id, job_id,
                                              dimension=dim, error=missing, now=now)
                if marker is not None:
                    info["summary"] = marker
                    info["marker_appended"] = True
            return info

        job_dir = Path(job_store_dir) / job_id
        fn = backfill_fn if backfill_fn is not None else backfill_job_from_starccm_sim
        warnings: List[str] = []
        if list(norm["variables"]) != list(BACKFILL_VARIABLES):
            warnings.append(
                "STAR-CCM+ automatic field slices always export velocity-magnitude + pressure; "
                "configured variables were " + ",".join(str(v) for v in norm["variables"]))
        try:
            res = fn(job_dir=job_dir, run_dir=Path(run_dir), job_id=job_id, sim_rel=sim_rel,
                     max_grid=int(norm["max_grid"]), timeout_s=float(timeout_s), home=home,
                     planes=norm["planes"], center=norm["center"], dimension=dim, now=now)
            if not (isinstance(res, Mapping) and res.get("ok")):
                raise StarCCMFieldSlicesError("backfill did not report success")
            summary = res.get("summary") if isinstance(res.get("summary"), Mapping) else {}
            info.update({
                "attempted": True, "ok": True,
                "status": str(res.get("status") or "backfilled"),
                "event_seq": res.get("event_seq"),
                "summary": dict(summary), "artifact": res.get("artifact"),
                "warnings": warnings,
            })
            return info
        except Exception as exc:  # noqa: BLE001 - export must never fail the finished run
            err = f"{type(exc).__name__}: {exc}"
            info.update({"attempted": True, "ok": False, "status": "failed",
                         "reason": AUTO_FAILURE_REASON, "error": err[:400],
                         "warning": f"{AUTO_FAILURE_REASON}: {err[:300]}",
                         "warnings": warnings})
            marker = _append_auto_failure(job_dir, job_id, dimension=dim, error=err, now=now)
            if marker is not None:
                info["summary"] = marker
                info["marker_appended"] = True
            return info
    except Exception as exc:  # noqa: BLE001 - auto hook is strictly best-effort
        info.update({"ok": False, "status": "skipped",
                     "reason": "auto_backfill_internal_error",
                     "error": f"{type(exc).__name__}: {exc}"[:400]})
        return info


# ---------------------------------------------------------------------------
# raw export helper (no job store) + CLI
# ---------------------------------------------------------------------------
def export_and_render(
    sim_path: Path | str,
    out_dir: Path | str,
    *,
    name: Optional[str] = None,
    max_grid: int = DEFAULT_MAX_GRID,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    home: Optional[str | Path] = None,
    planes: Any = None,
    center: Any = None,
    dimension: str = "3d",
) -> Dict[str, Any]:
    """Raw export + PNG/doc rendering into ``out_dir`` (no job store touched)."""
    out_dir = Path(out_dir)
    sim_path = Path(sim_path)
    max_grid = _resolve_max_grid(max_grid)
    timeout_s = _resolve_timeout(timeout_s)
    dim = "2d" if str(dimension or "3d").strip().lower() == "2d" else "3d"
    planes_list = normalize_planes(planes, dimension=dim)
    center_list = _parse_center(center)
    out_dir.mkdir(parents=True, exist_ok=True)
    export_dir = out_dir / EXPORT_DIRNAME
    if export_dir.exists() and export_dir.is_symlink():
        raise StarCCMFieldSlicesError("export directory is a symlink")
    export_dir.mkdir(parents=True, exist_ok=True)
    exp = export_field_slices_from_sim(
        sim_path, export_dir, home=home, timeout_s=timeout_s,
        planes=planes_list, center=center_list, dimension=dim)
    manifest = exp["manifest"]
    base_name = _safe_name(name if name else sim_path.stem, 40)
    generated_at = _now_iso()
    built = build_doc_from_exports(
        manifest, export_dir, out_dir / FS.FIELD_SLICES_DIRNAME,
        name=base_name, max_grid=max_grid, generated_at=generated_at,
        job_id=None, sim_rel=None, sim_sha256=exp["sim_before"]["sha256"],
        sim_bytes=exp["sim_before"]["bytes"], macro_sha256=exp.get("macro_sha256"),
        dimension=dim, planes_requested=planes_list, export_meta={
            "macro": "StarCCMFieldSlicesMacro.java",
            "macro_sha256": exp.get("macro_sha256"),
            "status": manifest.get("status"),
            "star_version": manifest.get("star_version"),
            "elapsed_s": exp["process"].get("elapsed_s"),
            "exit_code": exp["process"].get("exit_code"),
            "timed_out": bool(exp["process"].get("timed_out")),
            "stdout_sha256": exp["process"].get("stdout_sha256"),
            "stderr_sha256": exp["process"].get("stderr_sha256"),
            "planes_requested": planes_list,
            "center_requested": center_list,
            "dimension": dim,
        })
    doc_path = out_dir / f"{base_name}_field_slices.json"
    FB._atomic_write_bytes(doc_path, built["doc_bytes"])
    summary_path = out_dir / f"{base_name}_field_slices_summary.json"
    FB._atomic_write_bytes(summary_path, (json.dumps(built["summary"], ensure_ascii=False,
                                                    indent=2, allow_nan=False) + "\n").encode("utf-8"))
    return {
        "ok": True, "status": "exported",
        "sim": {"path": str(sim_path), "sha256": exp["sim_before"]["sha256"],
                "bytes": exp["sim_before"]["bytes"], "unchanged": exp["sim_unchanged"]},
        "macro_status": manifest.get("status"),
        "manifest_path": exp["manifest_path"],
        "doc_path": str(doc_path), "summary_path": str(summary_path),
        "summary": built["summary"], "pngs": built["pngs"],
        "source_csv": built["source_csv"],
        "process": exp["process"],
    }


def _print_result(result: Mapping[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return
    status = result.get("status")
    print(f"STAR-CCM+ field slices: {status} (job={result.get('job_id', '-')})")
    if result.get("event_seq") is not None:
        print(f"  event_seq={result.get('event_seq')} appended={result.get('appended')}")
    summ = result.get("summary") or {}
    if summ:
        print(f"  slices={len(summ.get('slices') or [])} variables={','.join(summ.get('variables') or [])} "
              f"status={summ.get('status')} available={summ.get('available')}")
        for sl in summ.get("slices") or []:
            print(f"  - {sl.get('id')} axis={sl.get('axis')} pos={sl.get('position')} "
                  f"nx={sl.get('nx')} ny={sl.get('ny')} samples={sl.get('sample_count')} status={sl.get('status')}")
    if result.get("artifact"):
        print(f"  artifact={result['artifact'].get('file')}")
    if result.get("doc_path"):
        print(f"  doc_path={result['doc_path']}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m cfdautopipe.starccm_field_slices",
        description="Read-only STAR-CCM+ 2306 field-slice export/backfill "
                    "(Velocity Magnitude + Pressure; no solve/mesh).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def _common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--max-grid", type=int, default=DEFAULT_MAX_GRID)
        p.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
        p.add_argument("--home", default=None, help="STAR-CCM+ install root (auto-detected by default)")
        p.add_argument("--planes", default=None,
                       help="comma list id:axis:center|position (e.g. x_mid:x:center,y_mid:y:center,z_mid:z:center)")
        p.add_argument("--center", default=None, help="domain centre override 'x,y,z' (metres)")
        p.add_argument("--dimension", choices=("3d", "2d"), default="3d")
        p.add_argument("--json", action="store_true")

    p_back = sub.add_parser("backfill", help="export from an existing run .sim and attach to one job store job")
    p_back.add_argument("--job-id", required=True)
    p_back.add_argument("--job-store", default=str(Path("data") / "job_progress"))
    p_back.add_argument("--run-dir", required=True)
    p_back.add_argument("--sim-rel", required=True, help=".sim path relative to --run-dir")
    p_back.add_argument("--name", default=None)
    _common(p_back)

    p_exp = sub.add_parser("export", help="raw read-only export from a .sim (no job store)")
    p_exp.add_argument("--sim", required=True)
    p_exp.add_argument("--out", required=True)
    p_exp.add_argument("--name", default=None)
    _common(p_exp)

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.cmd == "backfill":
            job_store = Path(args.job_store).resolve()
            job_dir = job_store / args.job_id
            res = backfill_job_from_starccm_sim(
                job_dir=job_dir, run_dir=Path(args.run_dir), job_id=args.job_id,
                sim_rel=args.sim_rel, max_grid=args.max_grid, timeout_s=args.timeout_s,
                home=args.home, name=args.name, planes=args.planes, center=args.center,
                dimension=args.dimension)
        else:
            res = export_and_render(
                args.sim, args.out, name=args.name, max_grid=args.max_grid,
                timeout_s=args.timeout_s, home=args.home, planes=args.planes,
                center=args.center, dimension=args.dimension)
        _print_result(res, bool(args.json))
        return 0
    except (StarCCMFieldSlicesError, FB.BackfillError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
