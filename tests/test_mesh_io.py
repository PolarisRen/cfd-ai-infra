"""mesh_io anatomizer fixtures (format facts + ledger gate).

Fixture 1: synthetic micro-mesh (hand-computed quality).
Fixture 2: the real output/prime_e2e/airfoil.msh (format + ledger).

Run: python tests/test_mesh_io.py
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mesh_io import (boundary_shells, decompose_bodies, parse_msh)  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _write_msh(path, nodes, faces, cells, manifest=None, zid=0,
               zone_text="(45 (1 fluid fluid)())\n"):
    """Minimal legacy face-based .msh (manifest + binary payload sections)."""
    m = manifest or (len(nodes), len(faces), len(cells))
    b = bytearray()
    b += b'(0 "synthetic")\n'
    b += b'(4 (60 0 0 1 2 4 4 4 8 8 8 4))\n'
    b += b'(0 comment)\n'
    b += (f'(10 (0 1 {m[0]:x} 0))\n(13 (0 1 {m[1]:x} 0))\n'
          f'(12 (0 1 {m[2]:x} 0))\n').encode()
    b += (f'(3010 (0 1 {len(nodes):x} 2 3)\n(').encode()
    for x, y, z in nodes:
        b += struct.pack("<3d", x, y, z)
    b += b'))'
    b += (f'(2013 ({zid} 1 {len(faces):x} 3)\n(').encode()
    for f in faces:
        b += struct.pack("<6i", *f)
    b += b'))'
    b += (f'(2012 (0 1 {len(cells):x} 1)\n(').encode()
    for c in cells:
        b += struct.pack("<i", c)
    b += b'))\n' + zone_text.encode()
    Path(path).write_bytes(bytes(b))


def test_synthetic_two_triangles():
    import tempfile
    nodes = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)]
    # two right triangles sharing edge (2,3); both boundary (lc=0), cell=1
    faces = [(3, 1, 2, 3, 1, 0), (3, 2, 4, 3, 1, 0)]
    cells = [1]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "micro.msh"
        _write_msh(p, nodes, faces, cells)
        a = parse_msh(str(p))
    assert a.counts.nodes == 4
    assert a.counts.faces_total == 2 and a.counts.faces_boundary == 2
    assert a.counts.cells == 1
    assert a.ledger.ok, a.ledger.checks
    q = a.face_quality
    # pinned aspect = longest_edge / shortest_altitude = longest^2/(2*area)
    # right tri legs 1,1: longest=sqrt2, area=0.5 -> aspect = 2/(1) = 2.0
    assert abs(q.aspect_median - 2.0) < 1e-6
    assert abs(q.angle_min - 45.0) < 1e-6              # 45/45/90
    assert len(boundary_shells(a)) == 1
    assert len(decompose_bodies(a)) == 1


def test_degenerate_triangle_flagged():
    import tempfile
    nodes = [(0, 0, 0), (1, 0, 0), (2, 0, 0)]          # collinear -> degenerate
    faces = [(3, 1, 2, 3, 1, 0)]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "degen.msh"
        _write_msh(p, nodes, faces, [1])
        a = parse_msh(str(p))
    assert a.counts.faces_boundary == 1
    assert a.face_quality.angle_min is not None
    assert a.face_quality.angle_min < 1.0              # near-zero angle


def test_ledger_refuses_on_bad_manifest():
    import tempfile
    nodes = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    faces = [(3, 1, 2, 3, 1, 0)]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "bad.msh"
        # manifest claims 99 nodes but payload has 3 -> ledger must fail
        _write_msh(p, nodes, faces, [1], manifest=(99, 1, 1))
        a = parse_msh(str(p))
    assert a.ledger.ok is False
    assert any(n == "node_sum" and not ok for n, ok, _ in a.ledger.checks)


def test_synthetic_pipe_no_farfield():
    """Fixture 3: an internal-flow pipe stub - all boundary = wall, no farfield."""
    import tempfile
    n = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
         (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    quads = [(1, 2, 3, 4), (5, 6, 7, 8), (1, 2, 6, 5),
             (3, 4, 8, 7), (1, 4, 8, 5), (2, 3, 7, 6)]
    faces = []
    for (a, b, c, d) in quads:
        faces += [(3, a, b, c, 1, 0), (3, a, c, d, 1, 0)]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "pipe.msh"
        _write_msh(p, n, faces, [1], zid=2,
                   zone_text="(45 (2 wall wall)())\n")
        a = parse_msh(str(p))
    assert a.counts.nodes == 8
    assert a.counts.faces_boundary == 12 and a.counts.cells == 1
    assert a.ledger.ok, a.ledger.checks
    assert len(boundary_shells(a)) == 1               # one closed box surface
    assert len(decompose_bodies(a)) == 1
    assert [z.type for z in a.face_zones] == ["wall"]  # no farfield; all wall
    assert a.flags is not None
    from mesh_io import detect_boundary_layers
    value, _ev = detect_boundary_layers(a)
    assert value is None                              # no BL in a plain box


def _slender_mesh(tmpdir):
    """3 fat tris + 1 sliver, distinct wall-adjacent cells (1..4)."""
    nodes = [(0, 0, 0), (1, 0, 0), (0, 1, 0),
             (2, 0, 0), (3, 0, 0), (2, 1, 0),
             (4, 0, 0), (5, 0, 0), (4, 1, 0),
             (10, 0, 0), (20, 0, 0), (15, 0.001, 0)]      # sliver (aspect ~1e4)
    faces = [(3, 1, 2, 3, 1, 0), (3, 4, 5, 6, 2, 0),
             (3, 7, 8, 9, 3, 0), (3, 10, 11, 12, 4, 0)]
    return nodes, faces


def test_boundary_layers_positive_wall():
    import tempfile
    nodes, faces = _slender_mesh(None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "bl.msh"
        _write_msh(p, nodes, faces, [1, 2, 3, 4], zid=2,
                   zone_text="(45 (2 wall wall)())\n")
        a = parse_msh(str(p))
    from mesh_io import detect_boundary_layers
    value, ev = detect_boundary_layers(a)
    assert value is True, (value, ev)          # slender WALL layer -> True


def test_boundary_layers_negative_nonwall():
    """Slender faces on a NON-wall zone must NOT be read as a prism layer."""
    import tempfile
    nodes, faces = _slender_mesh(None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "notwall.msh"
        _write_msh(p, nodes, faces, [1, 2, 3, 4], zid=2,
                   zone_text="(45 (2 pressure-far-field farfield)())\n")
        a = parse_msh(str(p))
    from mesh_io import detect_boundary_layers
    value, ev = detect_boundary_layers(a)
    assert value is None, (value, ev)          # anchor absent -> None (not True)


def test_bbox_plane_classifier_and_guard():
    import tempfile
    from mesh_io import boundary_faces_by_bbox_planes
    nodes = [(0, 0, 0), (2, 0, 0), (0, 2, 0),          # z=0 plane face (on)
             (1, 1, 0.5), (1.5, 1, 0.5), (1, 1.5, 0.5),  # interior (off-plane)
             (0, 0, 1), (2, 0, 1), (0, 2, 1)]           # set bbox z-hi = 1
    faces = [(3, 1, 2, 3, 1, 0), (3, 4, 5, 6, 1, 0)]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mix.msh"
        _write_msh(p, nodes, faces, [1])
        a = parse_msh(str(p))
    sp = boundary_faces_by_bbox_planes(a)
    assert len(sp["on_plane"]) == 1 and len(sp["off_plane"]) == 1
    assert sp["applicable"] is True
    # all faces on a plane -> not applicable (guard)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "allplane.msh"
        _write_msh(p, nodes, [faces[0]], [1])
        a2 = parse_msh(str(p))
    assert boundary_faces_by_bbox_planes(a2)["applicable"] is False


def test_real_airfoil_msh():
    p = ROOT / "output" / "prime_e2e" / "airfoil.msh"
    if not p.is_file():
        print("airfoil.msh absent - real-fixture skipped")
        return
    a = parse_msh(str(p))
    assert a.counts.nodes == 111618
    assert a.counts.faces_total == 736661
    assert a.counts.cells == 315403
    assert a.counts.faces_boundary == 211600
    assert a.counts.faces_interior == 525061
    assert a.ledger.ok, a.ledger.checks
    assert len(decompose_bodies(a)) == 1
    # bbox-plane body split (pure geometry) is applicable and clean
    from mesh_io import (boundary_faces_by_bbox_planes,
                         detect_boundary_layers)
    sp = boundary_faces_by_bbox_planes(a)
    assert sp["applicable"] is True
    assert len(sp["off_plane"]) == 1154
    # has_bl re-trial: slender evidence sits on the FARFIELD side -> None
    value, _ev = detect_boundary_layers(a)
    assert value is None, _ev


def test_zone_name_exposed_and_unnamed_not_guessed():
    """Input contract: named zone -> name surfaced; unnamed -> listed, not guessed.

    Locks the two halves of §16.1p contract ④ (带名 zone 直用 / 未命名列出交还、
    不猜). Unnamed means ``name is None`` - never "" and never a placeholder.
    """
    import tempfile
    n = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    faces = [(3, 1, 2, 3, 1, 0)]
    with tempfile.TemporaryDirectory() as td:
        # half 1 - named zone: the trailing (45) carries type + name
        p = Path(td) / "named.msh"
        _write_msh(p, n, faces, [1], zid=2,
                   zone_text="(45 (2 wall inlet)())\n")
        a = parse_msh(str(p))
        assert a.face_zones[0].type == "wall"
        assert a.face_zones[0].name == "inlet"        # name survives parsing
        # half 2 - unnamed zone: no (45) entry for zone 2
        p2 = Path(td) / "unnamed.msh"
        _write_msh(p2, n, faces, [1], zid=2,
                   zone_text="(45 (9 fluid fluid)())\n")
        b = parse_msh(str(p2))
        assert len(b.face_zones) == 1                 # listed, not dropped
        assert b.face_zones[0].id == 2
        assert b.face_zones[0].type is None           # not guessed
        assert b.face_zones[0].name is None           # not guessed (no "" / no placeholder)
        # the unnamed-zone half also holds for cell zones
        assert b.cell_zones[0].name is None


if __name__ == "__main__":
    test_synthetic_two_triangles()
    test_degenerate_triangle_flagged()
    test_ledger_refuses_on_bad_manifest()
    test_synthetic_pipe_no_farfield()
    test_boundary_layers_positive_wall()
    test_boundary_layers_negative_nonwall()
    test_bbox_plane_classifier_and_guard()
    test_zone_name_exposed_and_unnamed_not_guessed()
    test_real_airfoil_msh()
    print("all mesh_io tests passed")
