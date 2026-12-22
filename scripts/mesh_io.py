"""Fluent legacy face-based ``.msh`` anatomizer (format layer).

Contract: **state format facts + label inferences + refuse on failed ledger**.
A silent, plausible-looking number is excluded by design.

Four levels (never mixed - downstream criteria may use only L1/L2; using L3 is
only allowed with an explicit "inferred" label):

  L1 structure  counts / cell_zones / face_zones / boundary_faces (right|left=0)
  L2 geometry   cell_centroids / cell_quality           (pure computation)
  L3 inferred   flags: has_bl / n_bodies / multi_domain  (heuristic, labelled)
  L4 ledger     Reconciliation - hard gate; ok=False -> downstream must refuse

No naming ("this body is the airfoil") lives here - that is the caller/probe
layer's job (naming policy varies by scenario: airfoil / pipe / CHT).
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# payload section header: (30XX (zone first last type [extra]) \n (
_SEC = re.compile(
    rb"\((\d{4}) \((\d+) ([0-9a-fA-F]+) ([0-9a-fA-F]+) ([0-9a-fA-F]+)"
    rb"((?: [0-9a-fA-F]+)*)\)\s*\n\(")
# manifest line: (10 (zone first last type))
_MAN = re.compile(
    rb"^\((\d{2}) \((\d+) ([0-9a-fA-F]+) ([0-9a-fA-F]+) ([0-9a-fA-F]+)\)\)$",
    re.MULTILINE)


@dataclass
class CellZone:
    id: int
    first: int
    last: int
    type: Optional[str]
    n_cells: int
    name: Optional[str] = None    # input-contract: unnamed -> None (never "")


@dataclass
class FaceZone:
    id: int
    first: int
    last: int
    type: Optional[str]
    name: Optional[str] = None    # input-contract: unnamed -> None (never "")


@dataclass
class Counts:
    nodes: int
    faces_total: int
    faces_boundary: int
    faces_interior: int
    cells: int


@dataclass
class QualityStats:
    n_tri: int
    aspect_max: Optional[float]
    aspect_median: Optional[float]
    angle_min: Optional[float]


@dataclass
class Reconciliation:
    checks: List[Tuple[str, bool, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c[1] for c in self.checks)


@dataclass
class MeshAnatomy:
    counts: Counts
    cell_zones: List[CellZone]
    face_zones: List[FaceZone]
    boundary_faces: List[Tuple[int, Tuple[int, int, int], int]]  # (zone, nodes, side_cell)
    interior_faces: List[Tuple[int, int, int, int]]  # (zone, c0, c1, dummy)
    nodes: np.ndarray
    face_quality: QualityStats
    flags: Dict[str, Any]
    ledger: Reconciliation


def _parse_zone_types(data: bytes) -> Dict[int, Tuple[str, str]]:
    """Map zone id -> (type, name) from the trailing ``(45 (id type name)())``."""
    t = data.decode("latin-1")
    out: Dict[int, Tuple[str, str]] = {}
    for m in re.finditer(r"\(45 \((\d+) (\w+) (\w+)\)", t):
        out[int(m.group(1))] = (m.group(2), m.group(3))
    return out


def _section_bounds(data: bytes) -> List[Tuple[int, int, int, int, int, int, int]]:
    """Return [(sec_id, zid, first, last, type, payload_start, payload_end)]."""
    ms = list(_SEC.finditer(data))
    out = []
    for i, m in enumerate(ms):
        if i + 1 < len(ms):
            end = ms[i + 1].start()
        else:
            # last section: bound by the trailing ASCII zone text
            tail = data.find(b"\n(45 ", m.end())
            if tail < 0:
                tail = data.find(b"\n(39 ", m.end())
            end = tail if tail > 0 else len(data)
        out.append((int(m.group(1)), int(m.group(2)), int(m.group(3), 16),
                    int(m.group(4), 16), int(m.group(5)), m.end(), end))
    return out


def parse_msh(path: str) -> MeshAnatomy:
    data = Path(path).read_bytes()
    # manifest
    man = {}
    for m in _MAN.finditer(data):
        man[int(m.group(1))] = int(m.group(4), 16)
    man_nodes = man.get(10, 0)
    man_faces = man.get(13, 0)
    man_cells = man.get(12, 0)

    zones = _parse_zone_types(data)
    bounds = _section_bounds(data)

    nodes_parts, boundary, interior = [], [], []
    cell_n = 0
    max_cell = 0
    cell_zones: List[CellZone] = []
    face_zones: List[FaceZone] = []
    for sec, zid, first, last, typ, p0, p1 in bounds:
        n = last - first + 1
        if n <= 0:
            continue
        if sec == 3010:                       # nodes: 3 x double
            arr = np.frombuffer(data, dtype="<f8", count=n * 3, offset=p0)
            nodes_parts.append(arr.reshape(n, 3))
        elif sec == 2012:                     # cells: 1 int (type) each
            cell_n += n
            zt, zn = zones.get(zid, (None, None))
            cell_zones.append(CellZone(zid, first, last, zt, n, zn))
        elif sec == 2013:                     # faces: layout depends on export
            per = (p1 - p0) / n if n else 0.0
            recs = []
            if abs(per - 20.0) < 1.0:
                # fixed 5-int record: (v0, v1, v2, right, left) - all-triangle
                arr = struct.unpack_from("<%di" % (5 * n), data, p0)
                for i in range(n):
                    recs.append((arr[5 * i], arr[5 * i + 1], arr[5 * i + 2],
                                 arr[5 * i + 3], arr[5 * i + 4]))
            else:
                # variable: (nv, v0..v(nv-1), right, left)
                pos = p0
                for _ in range(n):
                    nv = struct.unpack_from("<i", data, pos)[0]
                    pos += 4
                    v = struct.unpack_from("<%di" % nv, data, pos)
                    pos += 4 * nv
                    rc, lc = struct.unpack_from("<2i", data, pos)
                    pos += 8
                    recs.append((v[0], v[1], v[2], rc, lc))
            for (a0, a1, a2, rc, lc) in recs:
                max_cell = max(max_cell, rc, lc)
                if rc == 0 or lc == 0:
                    side = lc if rc == 0 else rc
                    boundary.append((zid, (a0, a1, a2), side))
                else:
                    interior.append((zid, rc, lc, (a0, a1, a2)))
            zt, zn = zones.get(zid, (None, None))
            face_zones.append(FaceZone(zid, first, last, zt, zn))

    if cell_n == 0:
        # face-based grids may omit the (2012) cell section: cells are implied
        # by face adjacency (max right/left id).
        cell_n = max_cell
    nodes = (np.concatenate(nodes_parts, axis=0) if nodes_parts
             else np.zeros((0, 3)))
    quality = _quality(boundary, nodes)
    counts = Counts(nodes=sum(len(p) for p in nodes_parts),
                    faces_total=len(boundary) + len(interior),
                    faces_boundary=len(boundary),
                    faces_interior=len(interior), cells=cell_n)
    anatomy = MeshAnatomy(counts=counts, cell_zones=cell_zones,
                          face_zones=face_zones, boundary_faces=boundary,
                          interior_faces=interior, nodes=nodes,
                          face_quality=quality, flags={},
                          ledger=Reconciliation())
    _ledger(anatomy, man_nodes, man_faces, man_cells)
    return anatomy


def _quality(boundary, nodes: np.ndarray) -> QualityStats:
    if not len(boundary) or not len(nodes):
        return QualityStats(0, None, None, None)
    v = np.array([f[1] for f in boundary], dtype=np.int64) - 1  # 1-based -> 0
    v = np.clip(v, 0, len(nodes) - 1)
    pts = nodes[v]                                   # (N,3,3)
    e = np.stack([pts[:, 0] - pts[:, 1], pts[:, 1] - pts[:, 2],
                  pts[:, 2] - pts[:, 0]], axis=1)
    elen = np.linalg.norm(e, axis=2)
    emax = elen.max(axis=1)
    # PINNED aspect definition: longest_edge / shortest_altitude
    #   = longest^2 / (2*area)   (CFD-standard; not max_edge/min_edge)
    cross = np.cross(e[:, 0], e[:, 1])
    area2 = np.linalg.norm(cross, axis=1)            # = 2*area
    good = area2 > 1e-30
    aspect = np.where(good, emax * emax / np.maximum(area2, 1e-30), np.nan)
    # min interior angle
    ang = []
    for i in range(3):
        a = -e[:, i]
        b = e[:, (i + 1) % 3]
        cos = np.sum(a * b, axis=1) / (np.linalg.norm(a, axis=1)
                                       * np.linalg.norm(b, axis=1) + 1e-30)
        ang.append(np.degrees(np.arccos(np.clip(cos, -1, 1))))
    angmin = np.min(np.stack(ang, axis=1), axis=1)
    return QualityStats(
        n_tri=int(len(boundary)),
        aspect_max=float(np.nanmax(aspect)) if np.any(good) else None,
        aspect_median=float(np.nanmedian(aspect)) if np.any(good) else None,
        angle_min=float(np.nanmin(angmin)))


def edge_lengths(a: MeshAnatomy) -> np.ndarray:
    """All face-edge lengths (boundary + interior) - for min-size diagnostics."""
    tris = [f[1] for f in a.boundary_faces]
    tris += [f[3] for f in a.interior_faces]
    if not tris or not len(a.nodes):
        return np.zeros(0)
    v = np.clip(np.array(tris, dtype=np.int64) - 1, 0, len(a.nodes) - 1)
    pts = a.nodes[v]
    e = np.stack([pts[:, 0] - pts[:, 1], pts[:, 1] - pts[:, 2],
                  pts[:, 2] - pts[:, 0]], axis=1)
    return np.linalg.norm(e, axis=2).ravel()


def _ledger(a: MeshAnatomy, man_nodes: int, man_faces: int,
            man_cells: int) -> None:
    ztype = _zone_name_count(a)
    a.ledger.checks = [
        ("node_sum", a.counts.nodes == man_nodes,
         f"{a.counts.nodes} vs {man_nodes}"),
        ("face_sum", a.counts.faces_total == man_faces,
         f"{a.counts.faces_total} vs {man_faces}"),
        ("cell_sum", a.counts.cells == man_cells,
         f"{a.counts.cells} vs {man_cells}"),
    ]
    ncomp = _cell_components(a)
    allowed = {1, ztype} if ztype else {1}
    a.ledger.checks.append(
        ("conn_zones", ncomp in allowed,
         f"{ncomp} components, allowed {sorted(allowed)}"))


def _zone_name_count(a: MeshAnatomy) -> int:
    return len([z for z in a.cell_zones if z.type])


def _dsu_find(parent, x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _cell_components(a: MeshAnatomy) -> int:
    n = a.counts.cells
    if n <= 0:
        return 0
    parent = list(range(n + 1))
    for _z, c0, c1, _ in a.interior_faces:
        if 1 <= c0 <= n and 1 <= c1 <= n:
            r0, r1 = _dsu_find(parent, c0), _dsu_find(parent, c1)
            if r0 != r1:
                parent[r0] = r1
    roots = {_dsu_find(parent, c) for c in range(1, n + 1)}
    return len(roots)


def boundary_shells(a: MeshAnatomy) -> List[Dict[str, Any]]:
    """Connected components of boundary faces (by shared nodes) - UNNAMED.

    Returns ``[{cells, n_faces, bbox_min, bbox_max}]``; naming is the caller's
    job (airfoil "smallest bbox" / pipe "highest wall share" / CHT "solid type").
    """
    bf = a.boundary_faces
    if not bf:
        return []
    parent: Dict[int, int] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[rx] = ry

    for _z, nodes, _side in bf:
        union(nodes[0], nodes[1])
        union(nodes[1], nodes[2])
    groups: Dict[int, Dict[str, Any]] = {}
    for _z, nodes, side in bf:
        r = find(nodes[0])
        g = groups.setdefault(r, {"cells": set(), "n_faces": 0,
                                  "bbox_min": None, "bbox_max": None})
        g["n_faces"] += 1
        if side:
            g["cells"].add(side)
        for nid in nodes:
            p = a.nodes[nid - 1] if 1 <= nid <= len(a.nodes) else None
            if p is None:
                continue
            if g["bbox_min"] is None:
                g["bbox_min"] = p.copy()
                g["bbox_max"] = p.copy()
            else:
                g["bbox_min"] = np.minimum(g["bbox_min"], p)
                g["bbox_max"] = np.maximum(g["bbox_max"], p)
    out = []
    for g in groups.values():
        g["cells"] = sorted(g["cells"])
        out.append(g)
    out.sort(key=lambda g: g["n_faces"], reverse=True)
    return out


def decompose_bodies(a: MeshAnatomy) -> List[Dict[str, Any]]:
    """Cell-connectivity bodies (UNNAMED): ``[{cells:[...], n_cells:int}]``."""
    n = a.counts.cells
    if n <= 0:
        return []
    parent = list(range(n + 1))
    for _z, c0, c1, _ in a.interior_faces:
        if 1 <= c0 <= n and 1 <= c1 <= n:
            r0, r1 = _dsu_find(parent, c0), _dsu_find(parent, c1)
            if r0 != r1:
                parent[r0] = r1
    groups: Dict[int, List[int]] = {}
    for c in range(1, n + 1):
        groups.setdefault(_dsu_find(parent, c), []).append(c)
    out = [{"cells": v, "n_cells": len(v)} for v in groups.values()]
    out.sort(key=lambda g: g["n_cells"], reverse=True)
    return out


def boundary_faces_by_bbox_planes(a: MeshAnatomy) -> Dict[str, Any]:
    """L2 pure geometry: split boundary faces into on/off the bbox planes.

    NO semantics - "the off-plane set is the body" is an external-flow C-grid
    assumption and lives in the CALLER (probe) layer, never here. Tolerance is
    derived: ``diag * 1e-6``. ``applicable`` is False when the split is
    degenerate (off-plane empty, or ~all/off) - e.g. a curved farfield, where
    the criterion does not hold (caller must fail-visible).
    """
    bf = a.boundary_faces
    if not bf or not len(a.nodes):
        return {"on_plane": [], "off_plane": [], "applicable": False,
                "tol": None}
    v = np.clip(np.array([f[1] for f in bf], dtype=np.int64) - 1, 0,
                len(a.nodes) - 1)
    cent = a.nodes[v].mean(axis=1)
    lo, hi = a.nodes.min(axis=0), a.nodes.max(axis=0)
    tol = float(np.linalg.norm(hi - lo)) * 1e-6
    on = np.zeros(len(bf), dtype=bool)
    for ax in range(3):
        on |= ((np.abs(cent[:, ax] - lo[ax]) < tol)
               | (np.abs(cent[:, ax] - hi[ax]) < tol))
    on_plane = [f for f, o in zip(bf, on) if o]
    off_plane = [f for f, o in zip(bf, on) if not o]
    n = len(bf)
    applicable = bool(off_plane) and len(off_plane) < 0.99 * n
    return {"on_plane": on_plane, "off_plane": off_plane,
            "applicable": applicable, "tol": tol}


def _face_aspects(faces, nodes: np.ndarray) -> np.ndarray:
    if not faces or not len(nodes):
        return np.zeros(0)
    v = np.clip(np.array([f[1] for f in faces], dtype=np.int64) - 1, 0,
                len(nodes) - 1)
    pts = nodes[v]
    e = np.stack([pts[:, 0] - pts[:, 1], pts[:, 1] - pts[:, 2],
                  pts[:, 2] - pts[:, 0]], axis=1)
    emax = np.linalg.norm(e, axis=2).max(axis=1)
    area2 = np.linalg.norm(np.cross(e[:, 0], e[:, 1]), axis=1)
    return emax * emax / np.maximum(area2, 1e-30)


def detect_boundary_layers(a: MeshAnatomy):
    """INFERRED, three-state: ``(value, evidence)`` with value in True/None.

    Never returns False (a heuristic cannot prove ABSENCE). Anchor chain
    (degradation ladder, so every file has a path):

      1. **geometry anchor** (off-plane = body, when applicable): slender
         evidence must dominate on the BODY side; evidence on the farfield
         side is a **misread** -> None (the export's zone types are lossy, so
         a type anchor would be a no-op).
      2. **type anchor** (wall face zones) for internal flow / non-splittable
         geometry.
      3. else -> None + evidence (suspended, never a false binary).

    Slenderness threshold = 100x the global median face aspect (pinned
    aspect = longest_edge / shortest_altitude).
    """
    ev: List[str] = []
    bf = a.boundary_faces
    if not bf or not len(a.nodes):
        return None, ["no boundary faces / nodes"]
    qg = _quality(bf, a.nodes)
    if not qg.aspect_median:
        return None, ev + ["cannot compute aspect"]
    thr = 100.0 * qg.aspect_median

    sp = boundary_faces_by_bbox_planes(a)
    if sp["applicable"]:
        b = int((_face_aspects(sp["off_plane"], a.nodes) > thr).sum())
        f = int((_face_aspects(sp["on_plane"], a.nodes) > thr).sum())
        ev.append(f"geom anchor: body slender={b}, farfield slender={f} "
                  f"(thr={thr:.1f})")
        if b <= 0 and f <= 0:
            return None, ev + ["no slender evidence"]
        if b > f:
            return True, ev + ["inferred: slender dominant on BODY -> layer"]
        return None, ev + ["slender evidence on FARFIELD -> misread -> None"]

    wall_ids = {z.id for z in a.face_zones
                if (z.type or "").lower() == "wall"}
    wall = [x for x in bf if x[0] in wall_ids]
    if not wall:
        return None, ev + ["no wall zone (anchor absent)"]
    cells = {x[2] for x in wall if x[2]}
    if len(cells) < 3:
        return None, ev + ["too few wall-adjacent cells"]
    asp = _face_aspects(wall, a.nodes)
    ev.append(f"type anchor: {len(wall)} wall faces, max aspect "
              f"{asp.max() if len(asp) else 0:.1f} (thr={thr:.1f})")
    if len(asp) and asp.max() > thr:
        return True, ev + ["inferred: slender wall layer present"]
    return None, ev + ["no slender-layer evidence on wall faces"]


if __name__ == "__main__":
    import json
    import sys
    args = sys.argv[1:]
    p = args[0] if args else str(Path(__file__).resolve().parent.parent
                                 / "output" / "prime_e2e" / "airfoil.msh")
    an = parse_msh(p)
    shells = boundary_shells(an)
    rep = {
        "file": p,
        "counts": an.counts.__dict__,
        "cell_zones": [z.__dict__ for z in an.cell_zones],
        "face_zones": [z.__dict__ for z in an.face_zones],
        "face_quality": an.face_quality.__dict__,
        "ledger": {"ok": an.ledger.ok,
                   "checks": [{"name": n, "ok": ok, "detail": d}
                              for n, ok, d in an.ledger.checks]},
        "shells": [{"n_faces": s["n_faces"], "n_cells": len(s["cells"]),
                    "bbox_min": (s["bbox_min"].tolist()
                                 if s["bbox_min"] is not None else None),
                    "bbox_max": (s["bbox_max"].tolist()
                                 if s["bbox_max"] is not None else None)}
                   for s in shells],
        "n_cell_bodies": len(decompose_bodies(an)),
        "bbox_split": {k: (len(v) if isinstance(v, list) else v)
                       for k, v in
                       boundary_faces_by_bbox_planes(an).items()},
        "has_bl_inferred": detect_boundary_layers(an)[0],
    }
    print(json.dumps(rep, ensure_ascii=False, indent=2))
