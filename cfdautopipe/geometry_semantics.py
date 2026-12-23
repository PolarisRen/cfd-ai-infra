"""Offline geometry semantics prototype for route-A (P0-G).

Deterministic, ML-free geometry inspection of a triangulated surface or point
cloud.  The module produces a *proposal* (``geometry_semantics``) with explicit
provenance/confidence per inferred field.  It never launches Fluent/SpaceClaim
and never writes mesh files.

Design principles (see docs/路线A_P0-G几何语义原型_执行记录.md):
  * user declarations / templates win over automatic geometry evidence;
  * automatic inference is deterministic numpy/scipy/vtk/pyvista only;
  * low-confidence or conflicting inference returns ``needs_confirmation``
    and withholds executable A0 box recipes.

CLI examples (run with the project's venv Python)::

    python -m cfdautopipe.geometry_semantics --input body.stl --units m
    python -m cfdautopipe.geometry_semantics --input wall.msh.h5 \
        --h5-zone "model.1:fluid-region-1" --units mm
    python -m cfdautopipe.geometry_semantics --input body.stl --units m \
        --hints '{"segment_count_hint": 4}'
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

SCHEMA_VERSION = "geometry_semantics/0.1"
PROTOTYPE_VERSION = "p0g_prototype/0.1"

_UNIT_TO_M: Dict[str, float] = {
    "m": 1.0, "meter": 1.0, "meters": 1.0,
    "mm": 1e-3, "millimeter": 1e-3, "millimeters": 1e-3,
    "cm": 1e-2, "in": 0.0254, "inch": 0.0254, "ft": 0.3048, "km": 1e3,
}


class GeometryInputError(ValueError):
    """Raised when an input cannot be converted into points/triangles."""


class CliInputError(ValueError):
    """Structured CLI argument/parse error (carries a stable ``kind``)."""

    def __init__(self, message: str, *, kind: str = "invalid_arguments"):
        super().__init__(message)
        self.kind = kind


_LAYOUT_ALIASES: Dict[str, str] = {
    "main_only": "main_wing_only",
    "canard": "canard_main",
    "canard_main_wing": "canard_main",
    "conventional": "main_wing_only",
    "tandem": "tandem_wing",
}
_KNOWN_LAYOUT_FAMILIES = frozenset({
    "body_only", "main_wing_only", "canard_only", "tail_wing_only",
    "canard_main", "canard_main_tail", "canard_main_tandem",
    "tandem_wing", "main_tail",
})


def _finite_float(value: Any, label: str) -> float:
    """Strict finite real-number conversion for hint values (no bool/str/nan/inf)."""
    if isinstance(value, (bool, np.bool_)) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        raise ValueError(f"{label} must be a finite real number, got {value!r}")
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a finite real number: {exc}") from exc
    if not math.isfinite(out):
        raise ValueError(f"{label} must be finite (NaN/Inf are not allowed), got {value!r}")
    return out


# ---------------------------------------------------------------------------
# Input readers (read-only)
# ---------------------------------------------------------------------------

def _unit_scale(units: str) -> float:
    key = str(units).strip().lower()
    if key not in _UNIT_TO_M:
        raise GeometryInputError(f"unsupported length unit {units!r}")
    return _UNIT_TO_M[key]


def _decode_zone_names(group: Any) -> List[str]:
    import h5py  # local import keeps the numpy-only API importable without h5py

    if "name" not in group:
        return []
    arr = group["name"][:]
    raw = b"".join(bytes(x) for x in arr.ravel())
    text = raw.replace(b"\x00", b";").decode("utf-8", "replace")
    return [s.strip() for s in text.split(";") if s.strip()]


def read_flight_h5_surface(
    path: str | Path,
    *,
    zone_name: Optional[str] = None,
    units: str = "mm",
) -> Dict[str, Any]:
    """Read one face zone from a Fluent ``*.msh.h5`` as triangles.

    Verified on the project's NASA TN D-839 M1 mesh (Fluent 2025R1 HDF5).
    Node sections under ``meshes/1/nodes/coords`` are concatenated in sorted
    key order; face connectivity node ids are global 1-based indices into that
    concatenation (numerically verified against the wall bounding box).
    """
    import h5py

    path = Path(path)
    scale = _unit_scale(units)
    with h5py.File(path, "r") as f:
        mesh = f["meshes/1"]
        names = _decode_zone_names(mesh["faces/zoneTopology"])
        node_keys = sorted(mesh["faces/nodes"].keys(), key=int)
        if not names:
            raise GeometryInputError(f"no face zone names in {path}")
        if zone_name is not None:
            if zone_name in names:
                zone_idx = names.index(zone_name)
            else:
                matches = [i for i, n in enumerate(names) if zone_name.lower() in n.lower()]
                if len(matches) != 1:
                    raise GeometryInputError(
                        f"zone {zone_name!r} not uniquely found; candidates={names}"
                    )
                zone_idx = matches[0]
        else:
            # Prefer the model wall zone: a non-interior zone with
            # ':fluid-region-' in its name; fall back to the largest non-aux
            # triangle zone.
            candidates: List[Tuple[int, int]] = []
            for i, n in enumerate(names):
                low = n.lower()
                if any(tag in low for tag in ("farfield", "origin-", "interior", "wing_refinement")):
                    continue
                if i >= len(node_keys):
                    continue
                g = mesh["faces/nodes"][node_keys[i]]
                cnt = int(g["nnodes"].shape[0]) if "nnodes" in g else 0
                if ":fluid-region" in low:
                    candidates.append((cnt, i))
            if not candidates:
                for i, n in enumerate(names):
                    low = n.lower()
                    if any(tag in low for tag in ("farfield", "origin-", "interior")):
                        continue
                    if i < len(node_keys):
                        g = mesh["faces/nodes"][node_keys[i]]
                        candidates.append((int(g["nnodes"].shape[0]), i))
            if not candidates:
                raise GeometryInputError(f"could not auto-select wall zone; names={names}")
            zone_idx = max(candidates)[1]

        selected_name = names[zone_idx]
        g = mesh["faces/nodes"][node_keys[zone_idx]]
        nnodes = np.asarray(g["nnodes"], dtype=np.int64)
        flat_nodes = np.asarray(g["nodes"], dtype=np.int64)
        if nnodes.size == 0:
            raise GeometryInputError(f"zone {selected_name!r} has no faces")
        if np.all(nnodes == 3):
            tri = flat_nodes.reshape(-1, 3)
        else:
            starts = np.concatenate([[0], np.cumsum(nnodes)[:-1]])
            tris: List[np.ndarray] = []
            for s, n in zip(starts, nnodes):
                if n < 3:
                    continue
                poly = flat_nodes[s:s + n]
                for k in range(1, n - 1):
                    tris.append(np.array([poly[0], poly[k], poly[k + 1]], dtype=np.int64))
            tri = np.vstack(tris) if tris else np.empty((0, 3), dtype=np.int64)

        # concatenate coordinates in the same order used by global node ids.
        coord_keys = sorted(mesh["nodes/coords"].keys(), key=int)
        chunks = [np.asarray(mesh["nodes/coords"][k], dtype=np.float64) for k in coord_keys]
        coords = np.vstack(chunks)
        global_ids = np.unique(tri)
        if global_ids.size == 0 or global_ids.min() < 1 or global_ids.max() > len(coords):
            raise GeometryInputError(
                f"invalid global node ids in zone {selected_name!r}: "
                f"min={global_ids.min() if global_ids.size else None}, max={global_ids.max() if global_ids.size else None}, "
                f"coords={len(coords)}"
            )
        remap = np.full(len(coords) + 1, -1, dtype=np.int64)
        remap[global_ids] = np.arange(len(global_ids), dtype=np.int64)
        vertices = coords[global_ids - 1] * scale
        triangles = remap[tri]
        meta = {
            "input_kind": "fluent_hdf5_face_zone",
            "path": str(path),
            "zone_name": selected_name,
            "native_units": str(units),
            "available_zones": names,
            "triangle_count": int(len(triangles)),
            "node_count": int(len(vertices)),
        }
    return {"vertices": vertices, "triangles": triangles, "meta": meta}


def read_surface_file(path: str | Path, *, units: str = "m") -> Dict[str, Any]:
    """Read a triangulated surface file (STL/PLY/VTK/VTP/VTU/OBJ) via PyVista."""
    import pyvista as pv

    path = Path(path)
    scale = _unit_scale(units)
    mesh = pv.read(str(path))
    if not isinstance(mesh, pv.PolyData):
        mesh = mesh.extract_surface()
    mesh = mesh.triangulate()
    vertices = np.asarray(mesh.points, dtype=np.float64) * scale
    faces = np.asarray(mesh.faces, dtype=np.int64)
    if faces.size == 0:
        raise GeometryInputError(f"surface {path} has no faces")
    if not np.all(faces.reshape(-1, 4)[:, 0] == 3):
        raise GeometryInputError(f"surface {path} could not be triangulated")
    triangles = faces.reshape(-1, 4)[:, 1:4]
    meta = {
        "input_kind": "surface_file",
        "path": str(path),
        "native_units": str(units),
        "triangle_count": int(len(triangles)),
        "node_count": int(len(vertices)),
    }
    return {"vertices": vertices, "triangles": triangles, "meta": meta}


def read_points_file(path: str | Path, *, units: str = "m") -> Dict[str, Any]:
    """Read a point cloud from .npy/.npz/.csv/.txt/.xyz."""
    path = Path(path)
    scale = _unit_scale(units)
    suffix = path.suffix.lower()
    if suffix == ".npy":
        pts = np.asarray(np.load(path), dtype=np.float64)
    elif suffix == ".npz":
        z = np.load(path)
        key = "points" if "points" in z.files else z.files[0]
        pts = np.asarray(z[key], dtype=np.float64)
    else:
        head = path.read_text(encoding="utf-8", errors="ignore").splitlines()[:5]
        delimiter = "," if any("," in ln for ln in head) else None
        pts = np.loadtxt(str(path), delimiter=delimiter, dtype=np.float64)
        if pts.ndim == 1:
            pts = pts.reshape(1, -1)
    if pts.ndim != 2 or pts.shape[1] < 3:
        raise GeometryInputError(f"points file {path} must be N x 3, got {pts.shape}")
    pts = pts[:, :3] * scale
    meta = {
        "input_kind": "point_cloud_file",
        "path": str(path),
        "native_units": str(units),
        "node_count": int(len(pts)),
    }
    return {"vertices": pts, "triangles": None, "meta": meta}


def load_geometry(
    path: str | Path,
    *,
    fmt: str = "auto",
    units: str = "m",
    h5_zone: Optional[str] = None,
) -> Dict[str, Any]:
    """Load a surface or point cloud into metres. Read-only."""
    path = Path(path)
    fmt = (fmt or "auto").lower()
    suffix = path.suffix.lower()
    if fmt == "auto":
        if "".join(path.suffixes[-3:]).lower().endswith(".msh.h5") or suffix == ".h5":
            fmt = "h5"
        elif suffix in (".npy", ".npz", ".csv", ".txt", ".xyz"):
            fmt = "points"
        else:
            fmt = "surface"
    if fmt not in ("h5", "surface", "stl", "mesh", "points", "point", "pointcloud"):
        raise GeometryInputError(f"unsupported format {fmt!r}")
    if not path.is_file():
        raise FileNotFoundError(f"input file not found: {path}")
    if fmt == "h5":
        return read_flight_h5_surface(path, zone_name=h5_zone, units=units)
    if fmt in ("surface", "stl", "mesh"):
        return read_surface_file(path, units=units)
    if fmt in ("points", "point", "pointcloud"):
        return read_points_file(path, units=units)
    raise GeometryInputError(f"unsupported format {fmt!r}")


def surface_samples(
    vertices: np.ndarray,
    triangles: Optional[np.ndarray],
    *,
    n_area_samples: int = 120_000,
    seed: int = 20261219,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Deterministic dense samples for radial/cluster analysis.

    For a triangle mesh: all vertices + area-weighted uniform samples on
    triangles (fixed RNG seed).  For point clouds: the given points only.
    """
    vertices = np.asarray(vertices, dtype=np.float64)
    if triangles is None or len(triangles) == 0:
        return vertices.copy(), {"mode": "point_cloud", "n_samples": int(len(vertices))}
    tri = np.asarray(triangles, dtype=np.int64)
    v0 = vertices[tri[:, 0]]
    v1 = vertices[tri[:, 1]]
    v2 = vertices[tri[:, 2]]
    areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
    total = float(areas.sum())
    if not math.isfinite(total) or total <= 0:
        raise GeometryInputError("triangle mesh has zero surface area")
    rng = np.random.default_rng(seed)
    n = int(min(max(20_000, n_area_samples), max(20_000, n_area_samples)))
    idx = rng.choice(len(tri), size=n, p=areas / total)
    r1 = rng.random(n)
    r2 = rng.random(n)
    s1 = np.sqrt(r1)
    w0 = 1.0 - s1
    w1 = s1 * (1.0 - r2)
    w2 = s1 * r2
    samples = (vertices[tri[idx, 0]] * w0[:, None]
               + vertices[tri[idx, 1]] * w1[:, None]
               + vertices[tri[idx, 2]] * w2[:, None])
    # include original vertices so exact tips/endpoints are represented
    samples = np.vstack([vertices, samples])
    return samples, {
        "mode": "triangle_surface",
        "n_area_samples": n,
        "n_samples": int(len(samples)),
        "sampling_seed": int(seed),
        "surface_area_m2": total,
    }


# ---------------------------------------------------------------------------
# Vector helpers / axis fitting
# ---------------------------------------------------------------------------

def _unit(v: Sequence[float]) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64)
    n = float(np.linalg.norm(arr))
    if not math.isfinite(n) or n <= 0:
        raise GeometryInputError(f"zero/invalid vector {v!r}")
    return arr / n


def _basis(u: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    u = _unit(u)
    ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = _unit(np.cross(u, ref))
    e2 = _unit(np.cross(u, e1))
    return e1, e2


def _slab_line_fit(points: np.ndarray, direction: Sequence[float],
                   *, n_slabs: int = 40, refine_direction: bool = False
                   ) -> Tuple[np.ndarray, np.ndarray, float]:
    """Fit a line along direction; return (origin point at a=0, direction, rms/R?).

    The returned third value is an absolute RMS perpendicular residual in
    input length units.  Slab centres use medians to resist wing lobes.
    """
    u = _unit(direction)
    P = np.asarray(points, dtype=np.float64)
    for _ in range(3 if refine_direction else 1):
        e1, e2 = _basis(u)
        a = P @ u
        p1 = P @ e1
        p2 = P @ e2
        lo, hi = float(a.min()), float(a.max())
        if hi <= lo:
            raise GeometryInputError("degenerate point spread along axis")
        edges = np.linspace(lo, hi, n_slabs + 1)
        idx = np.clip(np.digitize(a, edges) - 1, 0, n_slabs - 1)
        rows = []
        for i in range(n_slabs):
            sel = idx == i
            if int(sel.sum()) >= 5:
                rows.append((float(np.median(a[sel])),
                             float(np.median(p1[sel])),
                             float(np.median(p2[sel])),
                             int(sel.sum())))
        if len(rows) < 3:
            # fallback: least-squares line through all points along u
            origin = P.mean(axis=0) - np.dot(P.mean(axis=0), u) * u
            return origin, u, 0.0
        arr = np.array(rows, dtype=np.float64)
        x, c1, c2 = arr[:, 0], arr[:, 1], arr[:, 2]
        # two-pass robust weighted polynomial fit (drop >3 MAD residual slabs)
        mask = np.ones(len(x), dtype=bool)
        for _pass in range(2):
            if int(mask.sum()) < 3:
                break
            b1, a1 = np.polyfit(x[mask], c1[mask], 1)
            b2, a2 = np.polyfit(x[mask], c2[mask], 1)
            res = np.hypot(c1 - (a1 + b1 * x), c2 - (a2 + b2 * x))
            med = float(np.median(res[mask]))
            mad = float(np.median(np.abs(res[mask] - med))) + 1e-15
            new_mask = res <= med + 3.5 * 1.4826 * mad
            if new_mask.sum() >= 3:
                mask = new_mask
        b1, a1 = np.polyfit(x[mask], c1[mask], 1)
        b2, a2 = np.polyfit(x[mask], c2[mask], 1)
        origin = a1 * e1 + a2 * e2  # point on fitted line where a==0
        res = np.hypot(c1[mask] - (a1 + b1 * x[mask]),
                       c2[mask] - (a2 + b2 * x[mask]))
        rms = float(np.sqrt(np.mean(res ** 2)))
        if refine_direction:
            u_new = _unit(u + b1 * e1 + b2 * e2)
            # re-express origin on same physical line: o = intercept in old
            # frame; shifting direction slightly leaves the line through the
            # same central region (a=0 point is kept).
            u = u_new
        else:
            break
    return origin, u, rms


# ---------------------------------------------------------------------------
# Radial profile & segmentation
# ---------------------------------------------------------------------------

def radial_profile(
    samples: np.ndarray,
    origin: Sequence[float],
    direction: Sequence[float],
    *,
    n_bins: int = 160,
    n_theta: int = 72,
) -> Dict[str, Any]:
    """Compute robust axial body radius profile ignoring azimuthal lobes."""
    P = np.asarray(samples, dtype=np.float64)
    o = np.asarray(origin, dtype=np.float64)
    u = _unit(direction)
    e1, e2 = _basis(u)
    rel = P - o
    a = rel @ u
    p1 = rel @ e1
    p2 = rel @ e2
    r = np.hypot(p1, p2)
    lo, hi = float(a.min()), float(a.max())
    if hi - lo <= 0:
        raise GeometryInputError("zero axial extent")
    edges = np.linspace(lo, hi, n_bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    idx = np.clip(np.digitize(a, edges) - 1, 0, n_bins - 1)
    theta = np.mod(np.arctan2(p2, p1), 2.0 * np.pi)
    R = np.full(n_bins, np.nan, dtype=np.float64)
    Rmax = np.full(n_bins, np.nan, dtype=np.float64)
    az_used = np.zeros(n_bins, dtype=np.int32)
    counts = np.zeros(n_bins, dtype=np.int32)
    theta_ids = np.minimum((theta / (2.0 * np.pi) * n_theta).astype(np.int64), n_theta - 1)
    for i in range(n_bins):
        sel = idx == i
        cnt = int(sel.sum())
        counts[i] = cnt
        if cnt < 6:
            continue
        rr = r[sel]
        tt = theta_ids[sel]
        rmax_t = np.full(n_theta, -1.0)
        np.maximum.at(rmax_t, tt, rr)
        occ = rmax_t[rmax_t >= 0.0]
        if occ.size < 3:
            continue
        R[i] = float(np.median(occ))
        Rmax[i] = float(rr.max())
        az_used[i] = int(occ.size)
    valid = np.isfinite(R)
    if int(valid.sum()) < 3:
        raise GeometryInputError("insufficient radial profile bins")
    R_filled = np.interp(centers, centers[valid], R[valid])
    # light 3-bin rolling median to suppress facet noise
    if n_bins >= 5:
        pad = np.pad(R_filled, 1, mode="edge")
        R_smooth = np.median(np.vstack([pad[:-2], pad[1:-1], pad[2:]]), axis=0)
    else:
        R_smooth = R_filled.copy()
    return {
        "lo": lo, "hi": hi, "L": hi - lo,
        "centers": centers, "edges": edges,
        "R_raw": R, "R_max": Rmax, "R": R_smooth,
        "valid_mask": valid, "azimuth_bins_used": az_used,
        "counts": counts, "n_bins": n_bins,
        "valid_fraction": float(valid.mean()),
    }


def _plateau_value(R: np.ndarray, start_idx: int, end_idx: int) -> float:
    seg = R[start_idx:max(start_idx + 1, end_idx)]
    return float(np.percentile(seg, 95))


def segment_axial_body(
    profile: Mapping[str, Any],
    *,
    D_m: float,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Segment nose / mid_body / tail_cone / tail_base from radial profile."""
    x = np.asarray(profile["centers"], dtype=np.float64)
    R = np.asarray(profile["R"], dtype=np.float64)
    lo = float(profile["lo"])
    hi = float(profile["hi"])
    L = hi - lo
    valid = np.asarray(profile["valid_mask"], dtype=bool)
    R_ref = max(float(D_m) / 2.0, 1e-12)
    rs = R / R_ref
    s = (x - lo) / L
    # slope per normalized axial coordinate s
    slope = np.gradient(rs, s) if len(rs) > 2 else np.zeros_like(rs)
    # --- nose end: first crossing near plateau + line-fit refinement --------
    nose_indices = np.where((rs >= 0.995) & (s > 0.0))[0]
    nose_start_r = float(np.median(rs[:max(1, len(rs) // 40)]))
    has_nose = nose_start_r < 0.45 and float(rs.max()) >= 0.9 and len(nose_indices) > 0
    questions: List[str] = []
    warnings: List[str] = []
    evidence: Dict[str, Any] = {
        "R_ref_m": R_ref, "nose_start_r_over_Rref": nose_start_r,
        "max_r_over_Rref": float(rs.max()),
    }
    if has_nose:
        approx_idx = int(nose_indices[0])
        plateau = _plateau_value(R, approx_idx, min(len(R), approx_idx + max(8, len(R) // 8)))
        # fit radial curve in the last rising part before approximate nose end
        win_start = max(0, approx_idx - max(12, len(R) // 8))
        sel = np.where((np.arange(len(R)) >= win_start) & (np.arange(len(R)) <= approx_idx + 2)
                       & (R > 0.55 * plateau))[0]
        x_nose = float(x[approx_idx])
        if len(sel) >= 4:
            coef = np.polyfit(x[sel], R[sel], 1)
            if coef[0] > 1e-9:
                x_fit = float((plateau - coef[1]) / coef[0])
                if x[approx_idx] - 0.08 * L <= x_fit <= x[approx_idx] + 0.04 * L:
                    x_nose = x_fit
        x_nose = float(np.clip(x_nose, lo, hi))
        nose_conf = "high" if nose_start_r < 0.30 else "medium"
        nose_evidence = {
            "approx_crossing_x_m": float(x[approx_idx]),
            "plateau_R_m": plateau,
            "start_r_over_Rref": nose_start_r,
            "start_r_expected_small": nose_start_r < 0.30,
        }
    else:
        x_nose = lo
        nose_conf = "medium" if nose_start_r < 0.75 else "low"
        nose_evidence = {"reason": "no clearly rising pointed nose detected",
                         "start_r_over_Rref": nose_start_r}
        if nose_start_r >= 0.75:
            warnings.append("nose tip does not start near axis; nose/mid boundary is ambiguous")

    # --- tail cone: descending radius after the max-radius region -----------
    peak_idx = int(np.argmax(R))
    end_r = float(np.median(R[max(0, len(R) - max(2, len(R) // 50)):]))
    tail_ratio = end_r / max(R_ref, 1e-12)
    has_tail_cone = False
    x_tail_start = hi
    tail_conf = "high"
    tail_evidence: Dict[str, Any] = {"end_r_over_Rref": tail_ratio}
    if tail_ratio < 0.965 and peak_idx < len(R) - 4:
        plateau_tail = _plateau_value(R, max(0, peak_idx), min(len(R), peak_idx + max(5, len(R) // 8)))
        # last index at/above 0.99*plateau before descending below 0.97
        below = np.where((np.arange(len(R)) > peak_idx) & (R < 0.985 * plateau_tail))[0]
        if below.size:
            approx_tail = int(below[0])
            # refine by line fit on descending part where R in [0.55,0.97]*plateau
            win = np.where((np.arange(len(R)) >= approx_tail - 2)
                           & (R >= 0.50 * plateau_tail) & (R <= 0.98 * plateau_tail)
                           & (np.arange(len(R)) >= peak_idx))[0]
            x_ts = float(x[approx_tail])
            if len(win) >= 4:
                coef = np.polyfit(x[win], R[win], 1)
                if coef[0] < -1e-9:
                    x_fit = float((plateau_tail - coef[1]) / coef[0])
                    if x[approx_tail] - 0.08 * L <= x_fit <= x[approx_tail] + 0.08 * L:
                        x_ts = x_fit
            x_tail_start = float(np.clip(x_ts, max(x_nose, lo), hi))
            has_tail_cone = (hi - x_tail_start) > 0.015 * L
            tail_conf = "high" if tail_ratio < 0.90 else "medium"
            tail_evidence.update({
                "approx_departure_x_m": float(x[approx_tail]),
                "plateau_R_m": plateau_tail,
                "end_r_over_Rref": tail_ratio,
            })
    else:
        tail_evidence["reason"] = "no significant radius decrease near tail (flat/cylindrical base or blunt end)"

    # --- build segments ------------------------------------------------------
    x_nose = float(np.clip(x_nose, lo, min(max(lo, hi), hi)))
    if x_nose <= lo + 0.005 * L:
        # no meaningful nose interval: still emit zero-length nose marker? keep
        # a nose segment only when there is evidence of a pointed/rising start.
        nose_segment_present = False
    else:
        nose_segment_present = True
    mid_end = x_tail_start if has_tail_cone else hi
    segments: List[Dict[str, Any]] = []
    if nose_segment_present:
        segments.append({
            "name": "nose", "kind": "nose",
            "x_start": float(lo), "x_end": float(x_nose),
            "source": "auto", "confidence": nose_conf,
            "evidence": nose_evidence,
        })
    mid_start = x_nose if nose_segment_present else lo
    mid_len = mid_end - mid_start
    mid_spread = float(np.percentile(R[(x >= mid_start) & (x <= mid_end)], 95)
                       - np.percentile(R[(x >= mid_start) & (x <= mid_end)], 5)) if mid_len > 0 else 0.0
    mid_conf = "high" if mid_len > 0.08 * L and mid_spread < 0.08 * R_ref else (
        "medium" if mid_len > 0.03 * L else "low")
    if mid_len > 0:
        segments.append({
            "name": "mid_body", "kind": "mid_body",
            "x_start": float(mid_start), "x_end": float(mid_end),
            "source": "auto", "confidence": mid_conf,
            "evidence": {
                "length_over_L": float(mid_len / L),
                "radial_spread_over_Rref": float(mid_spread / R_ref),
            },
        })
    if has_tail_cone and hi > x_tail_start:
        segments.append({
            "name": "tail_cone", "kind": "tail_cone",
            "x_start": float(x_tail_start), "x_end": float(hi),
            "source": "auto", "confidence": tail_conf,
            "evidence": tail_evidence,
        })
    # tail_base is a zero-length marker at the flat/end plane
    segments.append({
        "name": "tail_base", "kind": "tail_base",
        "x_start": float(hi), "x_end": float(hi),
        "source": "auto", "confidence": "high" if tail_ratio >= 0.55 else "medium",
        "evidence": {"end_r_over_Rref": tail_ratio, "zero_length_marker": True},
    })
    evidence.update({
        "x_nose_end_m": float(x_nose),
        "x_tail_cone_start_m": float(x_tail_start) if has_tail_cone else None,
        "has_tail_cone": bool(has_tail_cone),
        "tail_end_r_over_Rref": tail_ratio,
        "nose_present": nose_segment_present,
        "body_span_m": [float(lo), float(hi)],
    })
    return segments, {"evidence": evidence, "warnings": warnings, "questions": questions}


# ---------------------------------------------------------------------------
# Wing / canard lobe detection
# ---------------------------------------------------------------------------

def detect_wing_groups(
    samples: np.ndarray,
    *,
    origin: Sequence[float],
    direction: Sequence[float],
    profile: Mapping[str, Any],
    D_m: float,
    n_theta_grid: int = 72,
    n_x_grid: int = 96,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Detect azimuthal/axial radial-excess lobes and merge lobes into groups."""
    from scipy import ndimage

    P = np.asarray(samples, dtype=np.float64)
    o = np.asarray(origin, dtype=np.float64)
    u = _unit(direction)
    e1, e2 = _basis(u)
    rel = P - o
    a = rel @ u
    p1 = rel @ e1
    p2 = rel @ e2
    r = np.hypot(p1, p2)
    theta = np.mod(np.arctan2(p2, p1), 2.0 * np.pi)
    lo, hi = float(profile["lo"]), float(profile["hi"])
    L = hi - lo
    centers = np.asarray(profile["centers"], dtype=np.float64)
    R_prof = np.asarray(profile["R"], dtype=np.float64)
    Rb = np.interp(a, centers, R_prof)
    R_ref = max(float(D_m) / 2.0, 1e-12)
    excess = r - Rb
    e_thresh = 0.12 * R_ref
    sel = excess > e_thresh
    info: Dict[str, Any] = {
        "excess_threshold_m": e_thresh,
        "candidate_points": int(sel.sum()),
        "n_x_grid": n_x_grid, "n_theta_grid": n_theta_grid,
    }
    if int(sel.sum()) < 20:
        info["reason"] = "no significant radial-excess lobes"
        return [], info
    aa = a[sel]
    tt = theta[sel]
    ee = excess[sel]
    rr = r[sel]
    gx = np.clip(((aa - lo) / L * n_x_grid).astype(np.int64), 0, n_x_grid - 1)
    gt = np.minimum((tt / (2.0 * np.pi) * n_theta_grid).astype(np.int64), n_theta_grid - 1)
    # grid stores max excess per cell
    grid = np.zeros((n_x_grid, n_theta_grid), dtype=np.float64)
    np.maximum.at(grid, (gx, gt), ee)
    mask = grid > e_thresh
    # tile theta 3x so lobes crossing theta=0/2pi stay connected
    tile = np.tile(mask, (1, 3))
    lab, nlab = ndimage.label(tile, structure=np.ones((3, 3), dtype=int))
    mid = lab[:, n_theta_grid:2 * n_theta_grid]
    lobe_ids = [int(x) for x in np.unique(mid) if x != 0]
    lobes: List[Dict[str, Any]] = []
    if len(lobe_ids) == 0:
        info["reason"] = "no components after clustering"
        return [], info
    # map each selected sample to its cell label in middle tile
    sample_lab = mid[gx, gt]
    for lid in lobe_ids:
        sm = sample_lab == lid
        if int(sm.sum()) < 20:
            continue
        xs = aa[sm]
        ths = tt[sm]
        # circular mean/range for this lobe
        # unwrap around first theta to handle wrap
        ref = ths[0]
        dtheta = (ths - ref + np.pi) % (2.0 * np.pi) - np.pi
        mean_theta = (ref + float(np.median(dtheta))) % (2.0 * np.pi)
        th_vals = (mean_theta + ((ths - mean_theta + np.pi) % (2.0 * np.pi) - np.pi))
        x_min, x_max = float(xs.min()), float(xs.max())
        ex_max = float(ee[sm].max())
        tip_r = float(rr[sm].max())
        if (x_max - x_min) < 0.003 * L:
            continue
        if ex_max < 0.30 * R_ref:
            continue
        # global bbox of sample points belonging to this lobe
        pts_lobe = P[sel][sm]
        lobes.append({
            "lobe_id": int(lid),
            "x_min": x_min, "x_max": x_max,
            "theta_center_rad": float(mean_theta),
            "theta_center_deg": float(math.degrees(mean_theta)),
            "theta_min_rad": float(np.percentile(th_vals, 5)),
            "theta_max_rad": float(np.percentile(th_vals, 95)),
            "theta_width_deg": float(math.degrees(np.percentile(th_vals, 95) - np.percentile(th_vals, 5))),
            "tip_r_m": tip_r,
            "max_excess_m": ex_max,
            "sample_count": int(sm.sum()),
            "bbox_m": {
                "x": [float(pts_lobe[:, 0].min()), float(pts_lobe[:, 0].max())],
                "y": [float(pts_lobe[:, 1].min()), float(pts_lobe[:, 1].max())],
                "z": [float(pts_lobe[:, 2].min()), float(pts_lobe[:, 2].max())],
            },
        })
    if not lobes:
        info["reason"] = "no lobe passed radial-extent/span filters"
        return [], info
    # union-find merge lobes whose x intervals overlap strongly
    parent = list(range(len(lobes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(lobes)):
        for j in range(i + 1, len(lobes)):
            a0, a1 = lobes[i]["x_min"], lobes[i]["x_max"]
            b0, b1 = lobes[j]["x_min"], lobes[j]["x_max"]
            inter = max(0.0, min(a1, b1) - max(a0, b0))
            shorter = max(1e-12, min(a1 - a0, b1 - b0))
            if inter / shorter >= 0.45:
                union(i, j)
    comps: Dict[int, List[int]] = {}
    for i in range(len(lobes)):
        comps.setdefault(find(i), []).append(i)
    groups: List[Dict[str, Any]] = []
    for gi, (_, members) in enumerate(sorted(comps.items(), key=lambda kv: min(lobes[i]["x_min"] for i in kv[1]))):
        lm = [lobes[i] for i in members]
        x_min = float(min(l["x_min"] for l in lm))
        x_max = float(max(l["x_max"] for l in lm))
        pts_mask = np.zeros(len(P), dtype=bool)
        # recover samples belonging to merged lobes by cell labels
        member_ids = {l["lobe_id"] for l in lm}
        pts_mask = np.zeros(len(P), dtype=bool)
        pts_mask[sel] = np.isin(sample_lab, list(member_ids))
        pts_g = P[pts_mask]
        if len(pts_g) == 0:
            continue
        tip_r = max(l["tip_r_m"] for l in lm)
        raw_angles = sorted(float(l["theta_center_deg"]) % 360.0 for l in lm)
        # Merge lobe fragments split by the theta=0/360 seam: circular gaps
        # <20 deg between lobe centres belong to one physical wing/lobe.
        merged_angles: List[float] = []
        for ang in raw_angles:
            if merged_angles and (ang - merged_angles[-1]) < 20.0:
                merged_angles[-1] = 0.5 * (merged_angles[-1] + ang)
            else:
                merged_angles.append(ang)
        if len(merged_angles) >= 2 and (360.0 - merged_angles[-1] + merged_angles[0]) < 20.0:
            w0, w1 = merged_angles[0], merged_angles[-1]
            # circular mean of seam-adjacent angles
            merged_angles[0] = (0.5 * (w0 + (w1 - 360.0))) % 360.0
            merged_angles.pop()
        angles = [float(a % 360.0) for a in merged_angles]
        sorted_angles = sorted(angles)
        if len(sorted_angles) >= 2:
            gaps = [((sorted_angles[(k + 1) % len(sorted_angles)] - sorted_angles[k]) % 360.0)
                    for k in range(len(sorted_angles))]
            theta_width = float(360.0 - max(gaps))
        else:
            theta_width = float(max(l["theta_width_deg"] for l in lm))
        # sweep estimate: leading-edge x as function of radial distance
        rr_g = r[pts_mask]
        aa_g = a[pts_mask]
        radial_min, radial_max = float(np.min(rr_g)), float(np.max(rr_g))
        sweep_deg = None
        swept = None
        if radial_max - radial_min > 0.25 * R_ref and len(rr_g) > 30:
            edges_r = np.linspace(radial_min, radial_max, 6)
            le_x, le_r = [], []
            for k in range(5):
                m = (rr_g >= edges_r[k]) & (rr_g <= edges_r[k + 1])
                if int(m.sum()) >= 3:
                    le_x.append(float(np.percentile(aa_g[m], 2)))
                    le_r.append(float((edges_r[k] + edges_r[k + 1]) * 0.5))
            if len(le_x) >= 3:
                ddx = le_x[-1] - le_x[0]
                ddr = max(le_r[-1] - le_r[0], 1e-12)
                sweep_deg = float(math.degrees(math.atan2(ddx, ddr)))
                swept = bool(sweep_deg > 20.0)
        group = {
            "id": f"wing_group_{gi + 1}",
            "kind": "wing_group",  # classified below
            "count": int(len(angles)),
            "bbox_m": {
                "x": [float(pts_g[:, 0].min()), float(pts_g[:, 0].max())],
                "y": [float(pts_g[:, 1].min()), float(pts_g[:, 1].max())],
                "z": [float(pts_g[:, 2].min()), float(pts_g[:, 2].max())],
            },
            "x_range": [x_min, x_max],
            "x_range_rel_L": [float((x_min - lo) / L), float((x_max - lo) / L)],
            "x_center_rel_L": float(((0.5 * (x_min + x_max)) - lo) / L),
            "angle_or_span": {
                "lobe_angles_deg": angles,
                "angular_envelope_deg": theta_width,
                "tip_radius_m": float(tip_r),
                "tip_radius_over_D": float(tip_r / max(D_m, 1e-12)),
                "overall_span_m": float(2.0 * tip_r),
            },
            "lobe_count": int(len(angles)),
            "sweep_estimate_deg": sweep_deg,
            "swept": swept,
            "source": "auto",
            "confidence": "high",
            "evidence": {
                "n_samples": int(len(pts_g)),
                "raw_lobe_centers_deg": raw_angles,
                "lobe_centers_deg": angles,
                "lobe_x_ranges": [[l["x_min"], l["x_max"]] for l in lm],
                "max_excess_over_Rref": float(max(l["max_excess_m"] for l in lm) / R_ref),
                "merge_rule": "x_interval_overlap>=0.45_of_shorter",
            },
        }
        groups.append(group)
    info["lobe_count"] = len(lobes)
    info["group_count"] = len(groups)
    return groups, info


def classify_layout(
    groups: List[Dict[str, Any]],
    *,
    L_m: float,
) -> Tuple[str, List[Dict[str, Any]], List[str], List[str], bool]:
    """Assign wing-group kinds and layout family from axial ordering."""
    questions: List[str] = []
    warnings: List[str] = []
    low = False
    if not groups:
        return "body_only", groups, questions, warnings, low
    gs = sorted(groups, key=lambda g: g["x_center_rel_L"])
    for g in gs:
        g["kind"] = "wing_group"
        g["confidence"] = "high"
    # single group
    if len(gs) == 1:
        g = gs[0]
        c = g["x_center_rel_L"]
        if 0.42 <= c <= 0.48:
            g["kind"] = "wing_group"
            g["confidence"] = "low"
            g["evidence"]["classification_rule"] = (
                f"single group in canard/main gray zone (x_center_rel_L={c:.3f}); left unclassified"
            )
            low = True
            questions.append(
                f"{g['id']} center at {c:.2f}L lies in canard/main gray zone; classification uncertain"
            )
            return "wing_layout_ambiguous", gs, questions, warnings, low
        if c < 0.42:
            g["kind"] = "canard"
            g["confidence"] = "medium"
            layout = "canard_only"
            warnings.append("single forward wing group interpreted as canard with medium confidence")
        elif c > 0.88 and g["angle_or_span"]["tip_radius_over_D"] < 0.9:
            g["kind"] = "tail_wing"
            g["confidence"] = "medium"
            layout = "tail_wing_only"
            warnings.append("single small aft wing group interpreted as tail_wing with medium confidence")
        else:
            g["kind"] = "main_wing"
            layout = "main_wing_only"
        g["evidence"]["classification_rule"] = f"single group, x_center_rel_L={c:.3f}"
        return layout, gs, questions, warnings, low
    # multiple groups: forward (<0.45) = canard; later groups main/tail/tandem
    forward = [g for g in gs if g["x_center_rel_L"] < 0.45]
    aft = [g for g in gs if g["x_center_rel_L"] >= 0.45]
    for g in forward:
        g["kind"] = "canard"
        g["evidence"]["classification_rule"] = "x_center_rel_L<0.45 with later wing group"
    if len(forward) > 1:
        # multiple forward clusters: ambiguous whether separate canard rows
        for g in forward:
            g["confidence"] = "low"
        low = True
        questions.append(
            "detected multiple forward wing groups; cannot unambiguously classify as a single canard set"
        )
    for g in aft:
        g["kind"] = "main_wing"
    if len(aft) >= 2:
        # last group near tail & small -> tail_wing; otherwise tandem
        last = aft[-1]
        prev = aft[-2]
        tip_last = last["angle_or_span"]["tip_radius_over_D"]
        tip_prev = prev["angle_or_span"]["tip_radius_over_D"]
        sep = last["x_center_rel_L"] - prev["x_center_rel_L"]
        if last["x_center_rel_L"] > 0.87 and tip_last < 0.9 * max(tip_prev, 1e-9):
            last["kind"] = "tail_wing"
            last["evidence"]["classification_rule"] = "aft-most group, x_center_rel>0.87, smaller tip radius"
        elif sep > 0.12:
            last["kind"] = "tandem_wing"
            last["evidence"]["classification_rule"] = "second aft wing group separated by >0.12L; tandem layout"
            last["confidence"] = "medium"
        else:
            for g in aft[-2:]:
                g["confidence"] = "low"
            low = True
            questions.append(
                "multiple aft wing groups are too close axially to distinguish main/tandem/tail; please confirm"
            )
    if forward and any(g["kind"] == "main_wing" for g in aft):
        if any(g["kind"] == "tail_wing" for g in aft):
            layout = "canard_main_tail"
        elif any(g["kind"] == "tandem_wing" for g in aft):
            layout = "canard_main_tandem"
        else:
            layout = "canard_main"
    elif any(g["kind"] == "tandem_wing" for g in aft):
        layout = "tandem_wing"
    elif any(g["kind"] == "tail_wing" for g in aft):
        layout = "main_tail"
    else:
        layout = "main_wing_only"
    # ambiguous forward/aft gray zone
    for g in gs:
        c = g["x_center_rel_L"]
        if 0.42 <= c <= 0.48:
            g["confidence"] = "low"
            low = True
            questions.append(
                f"{g['id']} center at {c:.2f}L lies in canard/main gray zone; classification uncertain"
            )
    return layout, gs, questions, warnings, low


# ---------------------------------------------------------------------------
# Hints and A0 proposal
# ---------------------------------------------------------------------------

def _apply_hints(
    result: Dict[str, Any],
    *,
    bounds_m: Tuple[float, float],
    hints: Optional[Mapping[str, Any]],
) -> Tuple[List[str], List[str], bool, Dict[str, Any]]:
    """Apply user/template declarations. Returns questions, warnings, conflict, meta."""
    geo = result["geometry_semantics"]
    questions: List[str] = []
    warnings: List[str] = []
    conflict = False
    meta: Dict[str, Any] = {"provided": bool(hints) if isinstance(hints, Mapping) else hints is not None, "used": []}
    if hints is None:
        return questions, warnings, conflict, meta
    if not isinstance(hints, Mapping):
        questions.append("hints must be a JSON object/mapping; invalid hints rejected")
        meta["provided"] = True
        meta["rejected"] = ["hints"]
        return questions, warnings, True, meta
    if not hints:
        return questions, warnings, conflict, meta
    lo, hi = bounds_m
    L = hi - lo
    raw_src = hints.get("declared_source", hints.get("source", "user_declared"))
    src = str(raw_src) if isinstance(raw_src, str) and raw_src in ("user_declared", "template") else "user_declared"

    # ---- explicit segments --------------------------------------------------
    segments_declared = "segments" in hints and hints["segments"] is not None
    declared_segments_valid = False
    declared_positive_count: Optional[int] = None
    if segments_declared:
        raw = hints["segments"]
        meta["segments_source"] = src
        hint_units = hints.get("units", "m")
        if hint_units is None:
            hint_units = "m"
        try:
            hscale = _unit_scale(str(hint_units))
        except Exception as exc:
            hscale = None
            conflict = True
            questions.append(
                f"hints.units={hint_units!r} is not a supported length unit ({exc}); segments declaration rejected"
            )
            meta.setdefault("rejected", []).append("segments")
        if hscale is not None:
            if not isinstance(raw, list) or not raw:
                conflict = True
                questions.append("hints.segments must be a non-empty list of segment objects; declaration rejected")
                meta.setdefault("rejected", []).append("segments")
            else:
                tol_gap = max(1e-9, 0.01 * L)
                tol_overlap = max(1e-9, 0.005 * L)
                new_segs: List[Dict[str, Any]] = []
                errors: List[str] = []
                prev_end = lo
                for i, item in enumerate(raw):
                    if not isinstance(item, Mapping):
                        errors.append(f"hints.segments[{i}] must be an object/mapping; declaration rejected")
                        break
                    xs = item.get("x_start", item.get("start"))
                    xe = item.get("x_end", item.get("end"))
                    if xs is None or xe is None:
                        errors.append(f"hints.segments[{i}] missing required x_start/x_end; declaration rejected")
                        break
                    try:
                        xs_v = _finite_float(xs, f"hints.segments[{i}].x_start")
                        xe_v = _finite_float(xe, f"hints.segments[{i}].x_end")
                    except ValueError as exc:
                        errors.append(f"{exc}; declaration rejected")
                        break
                    xs_m, xe_m = xs_v * hscale, xe_v * hscale
                    if not (math.isfinite(xs_m) and math.isfinite(xe_m)):
                        errors.append(f"hints.segments[{i}] becomes non-finite after unit conversion; declaration rejected")
                        break
                    if xe_m < xs_m - 1e-12:
                        errors.append(
                            f"hints.segments[{i}] has negative length (x_end < x_start: {xs_m:.6g}..{xe_m:.6g}); declaration rejected"
                        )
                        break
                    if xe_m <= xs_m + 1e-12:
                        errors.append(
                            f"hints.segments[{i}] must have positive length (x_end > x_start, got {xs_m:.6g}..{xe_m:.6g}); declaration rejected"
                        )
                        break
                    if i == 0:
                        if abs(xs_m - lo) > tol_gap:
                            errors.append(
                                f"hints.segments first segment starts at {xs_m:.6g}, not geometry x_min {lo:.6g}; declaration rejected"
                            )
                    else:
                        if xs_m < prev_end - tol_overlap:
                            errors.append(
                                f"hints.segments[{i}] overlaps/out-of-order previous end ({xs_m:.6g} < {prev_end:.6g}); declaration rejected"
                            )
                        elif abs(xs_m - prev_end) > tol_gap:
                            errors.append(
                                f"hints.segments[{i}] has a gap from previous end ({prev_end:.6g} -> {xs_m:.6g}); declaration rejected"
                            )
                    kind = str(item.get("kind") or ("nose" if i == 0 else ("tail" if i == len(raw) - 1 else "mid_body")))
                    name = str(item.get("name") or f"section_{i + 1}")
                    new_segs.append({
                        "name": name, "kind": kind,
                        "x_start": float(xs_m), "x_end": float(xe_m),
                        "source": src, "confidence": "high",
                        "evidence": {"declared": True, "declared_units": str(hint_units)},
                    })
                    prev_end = xe_m
                if new_segs and len(new_segs) == len(raw):
                    if abs(new_segs[-1]["x_end"] - hi) > tol_gap:
                        errors.append(
                            f"hints.segments last segment ends at {new_segs[-1]['x_end']:.6g}, not geometry x_max {hi:.6g}; declaration rejected"
                        )
                if errors or len(new_segs) != len(raw):
                    conflict = True
                    questions.extend(errors)
                    if not errors:
                        questions.append("hints.segments could not be validated; declaration rejected")
                    meta.setdefault("rejected", []).append("segments")
                else:
                    # consistency check against auto nose boundary if available
                    auto_nose = next((s for s in geo["segments"] if s["kind"] == "nose"), None)
                    if auto_nose and abs(auto_nose["x_end"] - new_segs[0]["x_end"]) > 0.12 * L:
                        warnings.append(
                            "user-declared first segment boundary differs from auto nose estimate by >12%L; user value kept"
                        )
                    geo["segments"] = new_segs
                    meta["used"].append("segments")
                    declared_segments_valid = True
                    declared_positive_count = len(new_segs)

    # ---- segment_count_hint -------------------------------------------------
    if "segment_count_hint" in hints and hints["segment_count_hint"] is not None:
        cnt_hint = hints["segment_count_hint"]
        cnt_err: Optional[str] = None
        n_want: Optional[int] = None
        if isinstance(cnt_hint, (bool, np.bool_)):
            cnt_err = "must be a positive integer; bool is not accepted"
        elif isinstance(cnt_hint, (int, np.integer)):
            n_want = int(cnt_hint)
        elif isinstance(cnt_hint, (float, np.floating)):
            val = float(cnt_hint)
            if not math.isfinite(val):
                cnt_err = "must be finite (NaN/Inf are not allowed)"
            elif not val.is_integer():
                cnt_err = "must be an integer"
            else:
                n_want = int(val)
        else:
            cnt_err = f"must be a positive integer (got {type(cnt_hint).__name__}: {cnt_hint!r})"
        if cnt_err is None and (n_want is None or n_want <= 0):
            cnt_err = "must be a positive integer (>0)"
        if cnt_err is not None:
            conflict = True
            geo["low_confidence"] = True
            questions.append(f"segment_count_hint={cnt_hint!r} is invalid: {cnt_err}; rejected")
            meta.setdefault("rejected", []).append("segment_count_hint")
        elif segments_declared:
            if declared_segments_valid:
                if n_want != declared_positive_count:
                    conflict = True
                    geo["low_confidence"] = True
                    questions.append(
                        f"segment_count_hint={n_want} conflicts with the declared segments list "
                        f"({declared_positive_count} positive-length segments); please confirm intended segmentation"
                    )
                else:
                    meta["used"].append("segment_count_hint(matches_declared)")
        else:
            base_segs = [s for s in geo["segments"]
                         if s["kind"] in ("nose", "mid_body", "tail_cone")]
            n_auto = len(base_segs)
            if n_want == n_auto:
                for s in geo["segments"]:
                    if s["kind"] != "tail_base":
                        s["source"] = src
                        s["evidence"]["user_segment_count_confirmed"] = n_want
                meta["used"].append("segment_count_hint(match)")
            else:
                # Build N intervals: keep auto boundaries when possible and
                # split the longest intervals.  The result is an explicit
                # unconfirmed candidate: any mismatch with automatic body
                # segment count always requires user confirmation and withholds
                # the A0 proposal.
                boundaries = sorted({lo, hi} | {float(s["x_end"]) for s in base_segs if lo < s["x_end"] < hi})
                # if too many boundaries for N, drop closest interior boundaries
                while len(boundaries) - 1 > n_want:
                    # drop interior boundary that creates shortest adjacent interval
                    cand = []
                    for k in range(1, len(boundaries) - 1):
                        span = boundaries[k + 1] - boundaries[k - 1]
                        cand.append((span, k))
                    _, k_drop = min(cand)
                    boundaries.pop(k_drop)
                while len(boundaries) - 1 < n_want:
                    # split longest interval in half
                    spans = [boundaries[k + 1] - boundaries[k] for k in range(len(boundaries) - 1)]
                    k = int(np.argmax(spans))
                    boundaries.insert(k + 1, 0.5 * (boundaries[k] + boundaries[k + 1]))
                new_segs = []
                for i in range(n_want):
                    xa, xb = float(boundaries[i]), float(boundaries[i + 1])
                    if i == 0:
                        kind = "nose"
                    elif i == n_want - 1:
                        kind = "tail_cone" if any(s["kind"] == "tail_cone" for s in geo["segments"]) else "mid_body"
                    else:
                        kind = "mid_body"
                    new_segs.append({
                        "name": f"section_{i + 1}", "kind": kind,
                        "x_start": xa, "x_end": xb,
                        "source": src, "confidence": "medium",
                        "evidence": {
                            "segment_count_hint": n_want,
                            "auto_segment_count": n_auto,
                            "boundaries": "kept geometric boundary and split longest interval(s)"
                            if n_want > n_auto else "merged shortest adjacent auto intervals",
                        },
                    })
                new_segs.append({
                    "name": "tail_base", "kind": "tail_base",
                    "x_start": float(hi), "x_end": float(hi),
                    "source": src, "confidence": "high",
                    "evidence": {"zero_length_marker": True, "segment_count_hint": n_want},
                })
                geo["segments"] = new_segs
                meta["used"].append("segment_count_hint(remapped)")
                conflict = True
                geo["low_confidence"] = True
                questions.append(
                    f"user declared {n_want} segments; auto radius profile suggested {n_auto} body segments. "
                    "Proposed boundaries keep geometric feature(s) and split/merge the longest interval; "
                    "exact stations require confirmation before use (A0 withheld)."
                )
                if n_want > 2 * max(1, n_auto):
                    questions.append("segment_count_hint is much larger than geometry-supported segments")

    # ---- layout_family ------------------------------------------------------
    auto_layout = geo.get("layout_family", "unknown")
    layout_field: Optional[str] = None
    layout_val: Any = None
    layout_src: Optional[str] = None
    if "layout_family" in hints and hints["layout_family"] is not None:
        layout_field, layout_val, layout_src = "layout_family", hints["layout_family"], src
    elif "template_layout" in hints and hints["template_layout"] is not None:
        layout_field, layout_val, layout_src = "template_layout", hints["template_layout"], "template"
    elif "template" in hints and hints["template"] is not None:
        layout_field, layout_val, layout_src = "template", hints["template"], "template"
    # Two template aliases with different values are ambiguous -> reject both.
    if (hints.get("template_layout") is not None and hints.get("template") is not None
            and layout_field in ("template_layout", "template")
            and str(hints.get("template_layout")).strip() != str(hints.get("template")).strip()):
        conflict = True
        geo["low_confidence"] = True
        geo["layout_family_auto_evidence"] = auto_layout
        geo["layout_confidence"] = "low"
        questions.append(
            "both template_layout and template were provided with different values; template declaration rejected "
            f"and automatic layout evidence {auto_layout!r} recorded"
        )
        meta.setdefault("rejected", []).append("template")
        layout_field = None
    if layout_field is not None:
        geo["layout_family_auto_evidence"] = auto_layout
        if not isinstance(layout_val, str) or not layout_val.strip():
            conflict = True
            geo["low_confidence"] = True
            geo["layout_confidence"] = "low"
            questions.append(
                f"{layout_field} must be a non-empty string naming a recognized layout family; "
                f"got {layout_val!r}; declaration rejected and automatic layout {auto_layout!r} kept"
            )
            meta.setdefault("rejected", []).append(layout_field)
        else:
            declared_layout = layout_val.strip()
            decl_norm = _LAYOUT_ALIASES.get(declared_layout, declared_layout)
            if decl_norm not in _KNOWN_LAYOUT_FAMILIES:
                conflict = True
                geo["low_confidence"] = True
                geo["layout_confidence"] = "low"
                questions.append(
                    f"{layout_field}={declared_layout!r} is not a recognized layout family; "
                    f"declaration rejected and automatic layout evidence {auto_layout!r} kept "
                    f"(valid: {sorted(_KNOWN_LAYOUT_FAMILIES)})"
                )
                meta.setdefault("rejected", []).append(layout_field)
            else:
                geo["layout_family"] = declared_layout
                geo["layout_family_source"] = layout_src
                geo["layout_family_canonical"] = decl_norm
                meta["used"].append("template" if layout_src == "template" else "layout_family")
                if decl_norm != auto_layout:
                    conflict = True
                    geo["low_confidence"] = True
                    geo["layout_confidence"] = "low"
                    label = "template layout" if layout_src == "template" else "user-declared layout_family"
                    questions.append(
                        f"{label} {layout_field}={declared_layout!r} (canonical {decl_norm!r}) conflicts with "
                        f"automatic geometry evidence {auto_layout!r}; please confirm intended layout/segments"
                    )

    return questions, warnings, conflict, meta


def _confidence_from_evidence(
    *,
    axis_residual_m: float,
    R_ref_m: float,
    valid_fraction: float,
    segments: List[Dict[str, Any]],
    wing_groups: List[Dict[str, Any]],
    layout_low: bool,
) -> Tuple[str, str, Dict[str, Any]]:
    rel_resid = axis_residual_m / max(R_ref_m, 1e-12)
    axis_conf = "high" if rel_resid < 0.04 else ("medium" if rel_resid < 0.12 else "low")
    d_conf = "high" if axis_conf == "high" and valid_fraction >= 0.35 else (
        "medium" if axis_conf != "low" and valid_fraction >= 0.15 else "low")
    return axis_conf, d_conf, {"axis_residual_over_Rref": float(rel_resid),
                               "valid_profile_fraction": float(valid_fraction)}


def propose_a0(
    geo: Mapping[str, Any],
) -> Dict[str, Any]:
    """Create non-executable A0 box hints from geometry_semantics (or withhold)."""
    withheld = {
        "status": "withheld_needs_confirmation",
        "hint_only": True,
        "boxes": None,
        "budget_estimate": None,
        "reason": "geometry_semantics needs_confirmation/low_confidence; no executable mesh recipe emitted",
    }
    if geo.get("needs_confirmation") or geo.get("low_confidence") or geo.get("unsupported"):
        return withheld
    D = float(geo["D_m"])
    L = float(geo["L_m"])
    axis = geo["axis"]
    origin = np.asarray(axis["origin_m"], dtype=np.float64)
    u = _unit(axis["direction"])
    e1, e2 = _basis(u)
    segs = geo["segments"]
    body_span = geo.get("body_span_m") or [float(segs[0]["x_start"]), float(max(s["x_end"] for s in segs))]
    x0, x1 = float(body_span[0]), float(body_span[1])
    nose = next((s for s in segs if s["kind"] == "nose" and s["x_end"] > s["x_start"]), None)
    wings = geo.get("wing_groups", [])
    boxes: List[Dict[str, Any]] = []
    if nose is not None:
        nx0 = x0 - 0.5 * D
        nx1 = max(float(nose["x_end"]) + 0.3 * D, x0 + 3.0 * D)
        _add_box(boxes, origin, u, e1, e2, D, "nose_roi", "nose", nx0, nx1, 1.0 * D, 1.0 * D, D / 30.0)
    # wing ROI hint: one combined box per wing group (hint only)
    for g in wings:
        gx0 = float(g["x_range"][0]) - 0.25 * D
        gx1 = float(g["x_range"][1]) + 0.5 * D
        half = float(g["angle_or_span"]["tip_radius_m"]) + 0.25 * D
        _add_box(boxes, origin, u, e1, e2, D, f"{g['id']}_roi", g["kind"],
                 gx0, gx1, max(half, 1.0 * D), max(half, 1.0 * D), D / 30.0)
    # wake hint from tail end; optional per user's A0 description
    tail_x = x1
    tip_max = max([float(g["angle_or_span"]["tip_radius_m"]) for g in wings] + [0.5 * D])
    wake_half = max(1.2 * D, 1.1 * tip_max)
    _add_box(boxes, origin, u, e1, e2, D, "wake_roi", "wake", tail_x, tail_x + 4.0 * D,
             wake_half, wake_half, D / 20.0)
    vol_d3 = sum(b["length_D"]["x"] * b["length_D"]["y"] * b["length_D"]["z"] for b in boxes)
    est_cells = 0.0
    for b in boxes:
        h = float(b["h_m"])
        est_cells += (b["length_m"]["x"] * b["length_m"]["y"] * b["length_m"]["z"]) / max(h ** 3, 1e-30)
    budget_warning = None
    if est_cells > 1_500_000:
        budget_warning = (
            "nominal uniform-fill estimate exceeds 1.5M cells; this is only an upper-bound hint. "
            "Treat as arena/budget warning: coarsen h, split per-lobe, or omit the combined wing box before any real meshing."
        )
    out = {
        "status": "suggested_hint_only_not_executable",
        "hint_only": True,
        "note": "A0 prototype hint; not a mesh recipe. h_D values are conservative starting ratios.",
        "boxes": boxes,
        "budget_estimate": {
            "sum_box_volume_D3": float(vol_d3),
            "nominal_cells_order": float(est_cells),
            "method": "sum(Lx*Ly*Lz/h^3) of boxes; excludes body/farfield and growth transitions; order-of-magnitude only",
        },
        "reference": {"D_m": D, "L_m": L, "flow_axis": [float(x) for x in u],
                      "note": "box axes are expressed in the semantic body-axis frame; rotate to flow axes when alpha != 0"},
    }
    out["budget_warning"] = budget_warning
    return out


def _add_box(boxes: List[Dict[str, Any]], origin: np.ndarray, u: np.ndarray,
             e1: np.ndarray, e2: np.ndarray, D_m: float, name: str, role: str,
             a0: float, a1: float, half1: float, half2: float, h: float) -> None:
    center = origin + 0.5 * (a0 + a1) * u
    lx, ly, lz = float(a1 - a0), float(2.0 * half1), float(2.0 * half2)
    D = max(float(D_m), 1e-30)
    boxes.append({
        "name": name, "role": role,
        "axial_range_m": [float(a0), float(a1)],
        "center_m": [float(x) for x in center],
        "length_m": {"x": lx, "y": ly, "z": lz},
        "length_D": {"x": lx / D, "y": ly / D, "z": lz / D},
        "axes": {"x": [float(x) for x in u], "y": [float(x) for x in e1],
                 "z": [float(x) for x in e2]},
        "h_m": float(h),
        "h_over_D": float(h / D),
    })


# ---------------------------------------------------------------------------
# Main analysis API
# ---------------------------------------------------------------------------

def _parse_axis(axis: Any) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """Return (direction, explicit_origin_or_None) from user axis spec."""
    if axis is None:
        return None, None  # type: ignore[return-value]
    origin = None
    direction = axis
    if isinstance(axis, Mapping):
        origin = axis.get("origin_m", axis.get("origin"))
        direction = axis.get("direction", axis.get("vector"))
        if direction is None and "axis" in axis:
            direction = axis["axis"]
        if direction is None:
            raise GeometryInputError("axis mapping must include a 'direction' (or 'axis') vector")
    if isinstance(direction, str):
        key = direction.strip().lower()
        if key in ("x", "+x"):
            direction = [1.0, 0.0, 0.0]
        elif key == "-x":
            direction = [-1.0, 0.0, 0.0]
        elif key in ("y", "+y"):
            direction = [0.0, 1.0, 0.0]
        elif key == "-y":
            direction = [0.0, -1.0, 0.0]
        elif key in ("z", "+z"):
            direction = [0.0, 0.0, 1.0]
        elif key == "-z":
            direction = [0.0, 0.0, -1.0]
        elif "," in key:
            try:
                direction = [float(x.strip()) for x in key.split(",")]
            except ValueError as exc:
                raise GeometryInputError(f"invalid axis string {direction!r}; use x/y/z or 'vx,vy,vz'") from exc
        else:
            raise GeometryInputError(f"unsupported axis {direction!r}; use x/y/z or 'vx,vy,vz'")
    try:
        d_arr = np.asarray(direction, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GeometryInputError(f"axis direction must be three finite numbers: {exc}") from exc
    if d_arr.ndim != 1 or d_arr.shape[0] != 3:
        raise GeometryInputError(f"axis direction must have exactly 3 components, got shape {d_arr.shape}")
    if not np.isfinite(d_arr).all():
        raise GeometryInputError("axis direction contains NaN/Inf")
    norm = float(np.linalg.norm(d_arr))
    if not math.isfinite(norm) or norm <= 0:
        raise GeometryInputError("axis direction must be a non-zero finite vector")
    u = d_arr / norm
    o = None
    if origin is not None:
        try:
            o_arr = np.asarray(origin, dtype=np.float64)
        except (TypeError, ValueError, OverflowError) as exc:
            raise GeometryInputError(f"axis origin must be three finite numbers: {exc}") from exc
        if o_arr.ndim != 1 or o_arr.shape[0] != 3:
            raise GeometryInputError(f"axis origin must have exactly 3 components, got shape {o_arr.shape}")
        if not np.isfinite(o_arr).all():
            raise GeometryInputError("axis origin contains NaN/Inf")
        o = o_arr
    return u, o


def analyze_geometry(
    vertices: np.ndarray,
    triangles: Optional[np.ndarray] = None,
    *,
    axis: Any = None,
    hints: Optional[Mapping[str, Any]] = None,
    n_bins: int = 160,
    n_area_samples: int = 120_000,
    provenance: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Analyze geometry (coordinates in metres) into ``geometry_semantics``.

    Parameters
    ----------
    vertices:
        (N, 3) coordinates in metres.  If ``triangles`` is None this is a
        point cloud; otherwise a triangulated surface.
    triangles:
        Optional (M, 3) integer vertex indices.
    axis:
        Optional user axis: ``"x"``/``"y"``/``"z"``, a 3-vector direction
        (nose -> tail), or ``{"direction": [...], "origin_m": [...]}``.
    hints:
        Optional user/template declarations:
        ``segment_count_hint``, ``segments`` (list with x_start/x_end/name/kind,
        in ``hint_units`` or metres), ``layout_family``, ``declared_source``
        ("user_declared" or "template"), optional ``units`` for segment hints.
    """
    t0 = time.perf_counter()
    try:
        P = np.asarray(vertices, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GeometryInputError(f"vertices must be an N x 3 numeric array: {exc}") from exc
    if P.ndim != 2 or P.shape[1] != 3:
        raise GeometryInputError(f"vertices must be N x 3, got shape {P.shape}")
    if len(P) < 4:
        raise GeometryInputError(f"vertices must contain at least 4 points, got {len(P)}")
    if not np.isfinite(P).all():
        bad = np.argwhere(~np.isfinite(P))
        first = bad[0].tolist() if len(bad) else []
        raise GeometryInputError(
            f"vertices contain {len(bad)} non-finite coordinate value(s) (NaN/Inf), first at index {first}"
        )
    tri: Optional[np.ndarray] = None
    if triangles is not None:
        try:
            tri_raw = np.asarray(triangles)
        except Exception as exc:  # ragged/object arrays etc.
            raise GeometryInputError(f"triangles must be an M x 3 integer array: {exc}") from exc
        if tri_raw.ndim != 2 or tri_raw.shape[1] != 3:
            raise GeometryInputError(f"triangles must be M x 3, got shape {tri_raw.shape}")
        if tri_raw.shape[0] == 0:
            raise GeometryInputError("triangles is empty; pass triangles=None for a point cloud")
        if not np.issubdtype(tri_raw.dtype, np.integer) or isinstance(
            tri_raw.dtype, (np.bool_,)
        ) or tri_raw.dtype == np.bool_:
            raise GeometryInputError(f"triangles must contain integer vertex indices, got dtype {tri_raw.dtype}")
        tri = tri_raw.astype(np.int64, copy=False)
        if int(tri.min()) < 0 or int(tri.max()) >= len(P):
            raise GeometryInputError(
                f"triangle vertex index out of range: min={int(tri.min())}, max={int(tri.max())}, "
                f"valid range is [0, {len(P) - 1}]"
            )
    if isinstance(n_bins, (bool, np.bool_)) or not isinstance(n_bins, (int, np.integer)) or int(n_bins) < 3:
        raise GeometryInputError(f"n_bins must be an integer >= 3, got {n_bins!r}")
    if isinstance(n_area_samples, (bool, np.bool_)) or not isinstance(
        n_area_samples, (int, np.integer)
    ) or int(n_area_samples) < 1:
        raise GeometryInputError(f"n_area_samples must be a positive integer, got {n_area_samples!r}")
    if provenance is not None and not isinstance(provenance, Mapping):
        raise GeometryInputError("provenance must be a mapping when provided")
    # hints type is validated in _apply_hints so semantic hint errors become
    # a withheld result; a non-mapping hints value is recorded as a conflict.
    samples, sample_meta = surface_samples(P, tri, n_area_samples=n_area_samples)
    # ---- axis ---------------------------------------------------------------
    user_dir, user_origin = _parse_axis(axis)
    if user_dir is not None:
        if user_origin is None:
            origin_fit, u, axis_rms = _slab_line_fit(samples, user_dir, refine_direction=False)
            origin = origin_fit
            origin_source = "fitted_offset_along_user_direction"
        else:
            origin, u = user_origin, user_dir
            _, _, axis_rms = _slab_line_fit(samples, u, refine_direction=False)
            origin_source = "user_given"
        axis_source = "user"
    else:
        # PCA initial direction; robust slab-centre line refinement.
        cov = np.cov(samples.T)
        vals, vecs = np.linalg.eigh(cov)
        u0 = _unit(vecs[:, int(np.argmax(vals))])
        # canonical sign: align largest-magnitude global component positive
        k = int(np.argmax(np.abs(u0)))
        if u0[k] < 0:
            u0 = -u0
        origin, u, axis_rms = _slab_line_fit(samples, u0, refine_direction=True)
        origin_source = "pca_plus_robust_slab_line_fit"
        axis_source = "pca_auto"

    # ---- radial profile, orient sign for auto axis --------------------------
    profile = radial_profile(samples, origin, u, n_bins=n_bins)
    R_ref_first = max(float(np.percentile(profile["R"], 98.0)), 1e-12)
    sign_flipped = False
    edge_n = max(2, len(profile["R"]) // 20)
    R_start = float(np.median(profile["R"][:edge_n]))
    R_end = float(np.median(profile["R"][-edge_n:]))
    axis_warnings: List[str] = []
    # Flip only when the start end is clearly a wide body end (not a pointed
    # tail cone whose radius simply approaches zero).  A nose-first axis has
    # a narrow start; a reversed axis has start radius near full body radius.
    if (axis_source == "pca_auto" and R_start > R_end * 1.15
            and R_start > 0.60 * R_ref_first):
        # reverse direction so that the low-radius end is the nose (a_min)
        u = -u
        sign_flipped = True
        profile = radial_profile(samples, origin, u, n_bins=n_bins)
        R_start, R_end = R_end, R_start
    elif axis_source == "user" and R_start > R_end * 1.15 and R_start > 1e-12:
        axis_warnings.append(
            "user axis points such that start radius exceeds end radius; kept user direction (check nose->tail sign)"
        )
    centers = np.asarray(profile["centers"], dtype=np.float64)
    R = np.asarray(profile["R"], dtype=np.float64)
    valid_mask = np.asarray(profile["valid_mask"], dtype=bool)
    R_ref = max(float(np.percentile(R, 98.0)), 1e-12)
    D_m = 2.0 * R_ref
    L_m = float(profile["L"])
    lo, hi = float(profile["lo"]), float(profile["hi"])
    # overall max radius (includes wings) is evidence only, never D
    rel = samples - origin
    r_all = np.hypot(rel @ _basis(u)[0], rel @ _basis(u)[1])
    max_r_all = float(r_all.max())
    # effective valid fraction (point clouds can be sparse in axial bins but
    # still have enough stations for interpolation)
    valid_frac_raw = float(profile["valid_fraction"])
    n_valid = int(valid_mask.sum())
    if sample_meta["mode"] == "point_cloud":
        eff_valid_frac = min(1.0, n_valid / 8.0)
    else:
        eff_valid_frac = valid_frac_raw

    # ---- segment axial body ------------------------------------------------
    segments, seg_meta = segment_axial_body(profile, D_m=D_m)
    warnings: List[str] = list(axis_warnings) + list(seg_meta.get("warnings", []))
    questions: List[str] = list(seg_meta.get("questions", []))

    # ---- wings --------------------------------------------------------------
    wing_groups, wing_info = detect_wing_groups(
        samples, origin=origin, direction=u, profile=profile, D_m=D_m
    )
    layout_family, wing_groups, w_questions, w_warnings, layout_low = classify_layout(
        wing_groups, L_m=L_m
    )
    questions.extend(w_questions)
    warnings.extend(w_warnings)
    layout_family_source = "auto"

    axis_conf, d_conf, conf_evidence = _confidence_from_evidence(
        axis_residual_m=axis_rms,
        R_ref_m=R_ref,
        valid_fraction=eff_valid_frac,
        segments=segments,
        wing_groups=wing_groups,
        layout_low=layout_low,
    )
    axis_evidence = {
        "fit_rms_perp_m": float(axis_rms),
        "fit_rms_over_Rref": float(axis_rms / R_ref),
        "sign_flipped_to_nose_first": bool(sign_flipped),
        "origin_determination": origin_source,
        "sample_mode": sample_meta["mode"],
    }
    D_evidence = {
        "method": "D=2*percentile(98) of azimuth-median body radius R_body(x); wings excluded by per-azimuth median",
        "R_ref_m": float(R_ref),
        "max_r_all_samples_m": max_r_all,
        "max_r_all_over_Rref": float(max_r_all / R_ref),
        "valid_profile_bins": n_valid,
        "valid_profile_fraction_raw": valid_frac_raw,
        "valid_profile_fraction_effective": float(eff_valid_frac),
        "D_not_from_wing_span": True,
        "axis_confidence": axis_conf,
        "axis_residual_over_Rref": conf_evidence["axis_residual_over_Rref"],
    }

    # ---- determine low confidence before hints -----------------------------
    seg_low = any(s["confidence"] == "low" for s in segments)
    wing_low = any(g["confidence"] == "low" for g in wing_groups)
    base_low = bool(layout_low or seg_low or wing_low or axis_conf == "low" or d_conf == "low")

    geo: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "coordinate_system": {
            "input_units": provenance.get("input_units", "m") if provenance else "m",
            "length_unit": "m",
            "axis_origin_m": [float(x) for x in origin],
            "axis_direction": [float(x) for x in u],
            "axis_source": axis_source,
            "axis_confidence": axis_conf,
            "axis_evidence": axis_evidence,
            "transverse_basis": {
                "e1": [float(x) for x in _basis(u)[0]],
                "e2": [float(x) for x in _basis(u)[1]],
            },
        },
        "D_m": float(D_m),
        "D_source": "auto",
        "L_m": float(L_m),
        "L_source": "auto",
        "D_confidence": d_conf,
        "D_evidence": D_evidence,
        "axis": {
            "origin_m": [float(x) for x in origin],
            "direction": [float(x) for x in u],
            "source": axis_source,
            "confidence": axis_conf,
            "evidence": axis_evidence,
        },
        "body_span_m": [lo, hi],
        "segments": segments,
        "wing_groups": wing_groups,
        "layout_family": layout_family,
        "layout_family_source": layout_family_source,
        "layout_confidence": "low" if layout_low else "high",
        "wing_detection_evidence": wing_info,
        "sampling": sample_meta,
        "questions": questions,
        "warnings": warnings,
        "low_confidence": base_low,
        "needs_confirmation": False,
        "unsupported": False,
    }
    result: Dict[str, Any] = {"geometry_semantics": geo}
    # ---- apply user / template declarations (win over auto evidence) ------
    h_questions, h_warnings, conflict, hint_meta = _apply_hints(
        result, bounds_m=(lo, hi), hints=hints
    )
    geo = result["geometry_semantics"]
    geo["questions"] = _uniq(questions + h_questions)
    geo["warnings"] = _uniq(warnings + h_warnings)
    # recompute aggregate confidence after hints
    final_low = bool(geo.get("low_confidence") or base_low or conflict)
    geo["low_confidence"] = final_low
    geo["needs_confirmation"] = bool(final_low or conflict or geo.get("unsupported"))
    if geo["needs_confirmation"] and not geo["questions"]:
        geo["questions"].append("automatic geometry inference has low confidence; please confirm segments/layout")
    result["geometry_semantics"] = geo
    result["a0_roi_boxes_or_budget"] = propose_a0(geo)
    # ---- provenance ---------------------------------------------------------
    prov = dict(provenance or {})
    prov.update({
        "prototype": PROTOTYPE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "method": "deterministic PCA/robust slab-line fit + axial radial profile + radial-excess lobe clustering (numpy/scipy/pyvista); no ML; no Fluent",
        "n_vertices": int(len(P)),
        "n_triangles": int(len(tri)) if tri is not None else 0,
        "n_samples": int(len(samples)),
        "hint_meta": hint_meta,
        "runtime_s": None,  # filled by analyze_file / caller wrapper below
    })
    result["provenance"] = prov
    # measure total runtime within analyze_geometry (excluding I/O for file path)
    result["provenance"]["runtime_analysis_s"] = round(time.perf_counter() - t0, 4)
    return result


def _uniq(items: Iterable[str]) -> List[str]:
    out: List[str] = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out


def analyze_file(
    path: str | Path,
    *,
    fmt: str = "auto",
    units: str = "m",
    h5_zone: Optional[str] = None,
    axis: Any = None,
    hints: Optional[Mapping[str, Any]] = None,
    n_bins: int = 160,
    n_area_samples: int = 120_000,
) -> Dict[str, Any]:
    """Read a file read-only and run :func:`analyze_geometry`.

    ``units`` describes the native units of the input file/point cloud; output
    coordinates are always metres.  Source files are never modified.
    """
    t0 = time.perf_counter()
    loaded = load_geometry(path, fmt=fmt, units=units, h5_zone=h5_zone)
    t_load = time.perf_counter() - t0
    meta = dict(loaded.get("meta") or {})
    meta["input_units_native"] = str(units)
    meta["input_units"] = str(units)
    meta["load_s"] = round(t_load, 4)
    res = analyze_geometry(
        loaded["vertices"],
        loaded.get("triangles"),
        axis=axis,
        hints=hints,
        n_bins=n_bins,
        n_area_samples=n_area_samples,
        provenance=meta,
    )
    res["provenance"]["runtime_total_s"] = round(time.perf_counter() - t0, 4)
    res["provenance"]["runtime_s"] = res["provenance"]["runtime_total_s"]
    return res


def _json_default(obj: Any) -> Any:
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"not JSON serializable: {type(obj).__name__}")


def _load_hints(args: argparse.Namespace) -> Optional[Dict[str, Any]]:
    hints: Optional[Dict[str, Any]] = None
    if getattr(args, "hints_file", None):
        try:
            text = Path(args.hints_file).read_text(encoding="utf-8")
        except Exception as exc:
            raise CliInputError(
                f"cannot read --hints-file {args.hints_file!r}: {exc}", kind="invalid_hints"
            ) from exc
        hints = _parse_hints_json_object(text, "--hints-file")
    if getattr(args, "hints", None) is not None:
        inline = _parse_hints_json_object(args.hints, "--hints")
        if hints is not None:
            hints.update(inline)
        else:
            hints = inline
    return hints


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"non-standard JSON constant {value!r} is not allowed")


def _parse_hints_json_object(text: str, label: str) -> Dict[str, Any]:
    try:
        obj = json.loads(text, parse_constant=_reject_json_constant)
    except Exception as exc:
        raise CliInputError(f"{label} is not valid JSON: {exc}", kind="invalid_hints") from exc
    if not isinstance(obj, dict):
        raise CliInputError(
            f"{label} must be a JSON object, got {type(obj).__name__}", kind="invalid_hints"
        )
    return obj


class _StructuredArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliInputError(message, kind="invalid_arguments")


def _cli_axis_from_args(args: argparse.Namespace, unit_scale: float) -> Any:
    """Validate/convert CLI --axis/--origin before analysis; raises CliInputError."""
    if args.axis is None:
        if args.origin is not None:
            raise CliInputError("--origin requires --axis", kind="invalid_arguments")
        return None
    try:
        u, _ = _parse_axis(args.axis)
    except GeometryInputError as exc:
        raise CliInputError(f"invalid --axis {args.axis!r}: {exc}", kind="invalid_axis") from exc
    if args.origin is None:
        return [float(x) for x in u]
    parts = args.origin.split(",")
    if len(parts) != 3:
        raise CliInputError(
            f"--origin must be 'x,y,z' in native units, got {args.origin!r}", kind="invalid_origin"
        )
    try:
        vals = [float(p.strip()) for p in parts]
    except Exception as exc:
        raise CliInputError(
            f"invalid --origin {args.origin!r}: must be 3 finite numbers", kind="invalid_origin"
        ) from exc
    if not all(math.isfinite(v) for v in vals):
        raise CliInputError(f"invalid --origin {args.origin!r}: contains NaN/Inf", kind="invalid_origin")
    origin_m = [v * unit_scale for v in vals]
    if not all(math.isfinite(v) for v in origin_m):
        raise CliInputError("--origin values become non-finite after unit conversion", kind="invalid_origin")
    return {"direction": [float(x) for x in u], "origin_m": origin_m}


def _cli_error_kind(exc: BaseException) -> str:
    if isinstance(exc, CliInputError):
        return exc.kind
    if isinstance(exc, GeometryInputError):
        return "geometry_input"
    if isinstance(exc, FileNotFoundError):
        return "input_error"
    if isinstance(exc, OSError):
        return "input_error"
    return "analysis_error"


def _emit_cli_error(exc: BaseException, input_path: Optional[str]) -> None:
    kind = _cli_error_kind(exc)
    err = {
        "error": f"{type(exc).__name__}: {exc}",
        "kind": kind,
        "message": str(exc),
        "input": input_path,
    }
    sys.stderr.write(json.dumps(err, ensure_ascii=False, default=_json_default) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _StructuredArgumentParser(
        description="P0-G offline geometry semantics prototype (no Fluent/SpaceClaim)."
    )
    parser.add_argument("--input", required=True, help="STL/PLY/VTK surface, Fluent *.msh.h5 face zone, or point cloud (.npy/.npz/.csv/.txt/.xyz)")
    parser.add_argument("--format", default="auto", choices=["auto", "surface", "stl", "h5", "points"])
    parser.add_argument("--units", default="m", help="native length units of input (m/mm/cm/in/ft/km); output always metres")
    parser.add_argument("--h5-zone", default=None, help="face zone name for .msh.h5 (auto: model wall zone)")
    parser.add_argument("--axis", default=None, help="user axis: x|y|z or vx,vy,vz (nose -> tail); default PCA auto")
    parser.add_argument("--origin", default=None, help="optional user axis origin 'x,y,z' in input units")
    parser.add_argument("--hints", default=None, help="inline JSON hints (segment_count_hint/segments/layout_family/declared_source)")
    parser.add_argument("--hints-file", default=None, help="path to JSON hints file")
    parser.add_argument("--n-bins", type=int, default=160)
    parser.add_argument("--n-area-samples", type=int, default=120_000)
    parser.add_argument("--output", default=None, help="write JSON here instead of stdout")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON (default compact)")
    try:
        args = parser.parse_args(argv)
    except CliInputError as exc:
        _emit_cli_error(exc, None)
        return 2
    try:
        # Parameter validation and hints/axis parsing all live inside the
        # unified error boundary: bad JSON/axis/origin/units => rc=2 structured
        # JSON on stderr, never a raw traceback.
        unit_scale = _unit_scale(args.units)
        if args.n_bins is None or int(args.n_bins) < 3:
            raise CliInputError(f"--n-bins must be an integer >= 3, got {args.n_bins!r}", kind="invalid_arguments")
        if args.n_area_samples is None or int(args.n_area_samples) < 1:
            raise CliInputError(
                f"--n-area-samples must be a positive integer, got {args.n_area_samples!r}",
                kind="invalid_arguments",
            )
        hints = _load_hints(args)
        axis = _cli_axis_from_args(args, unit_scale)
        result = analyze_file(
            args.input, fmt=args.format, units=args.units, h5_zone=args.h5_zone,
            axis=axis, hints=hints, n_bins=args.n_bins, n_area_samples=args.n_area_samples,
        )
        text = json.dumps(
            result, ensure_ascii=False, indent=2 if args.pretty else None, default=_json_default
        )
        if args.output:
            try:
                out = Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text + "\n", encoding="utf-8")
            except Exception as exc:
                raise CliInputError(
                    f"cannot write --output {args.output!r}: {exc}", kind="output_error"
                ) from exc
        else:
            sys.stdout.write(text + "\n")
        return 0
    except Exception as exc:  # CLI returns structured error, non-zero
        _emit_cli_error(exc, getattr(args, "input", None))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
