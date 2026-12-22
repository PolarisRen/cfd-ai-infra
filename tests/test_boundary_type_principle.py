"""Boundary-type principle (L2 finding): CAD named selections carry NO BC type
(probed: import -> geometry; surface -> wall; sym never symmetry). So the
deterministic source is an explicit config declaration (b); a name-based
heuristic is hint-only (a) and never auto-applied.

Run: python tests/test_boundary_type_principle.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import boundary
from cfdautopipe.mesh_advisor import symmetry_declaration_hints


def test_hint_flags_undeclared_symmetry():
    hits = symmetry_declaration_hints(
        ["sym-1", "sym-2", "farfield", "airfoil_upper"], {})
    assert len(hits) == 2
    assert any("sym-1" in h for h in hits)
    assert all("不自动推断" in h for h in hits)


def test_hint_silent_when_declared():
    declared = {"sym-1": {"type": "symmetry"}, "sym-2": {"type": "symmetry"}}
    assert symmetry_declaration_hints(["sym-1", "sym-2"], declared) == []


def test_hint_partial_declaration():
    hits = symmetry_declaration_hints(["sym-1", "sym-2"],
                                      {"sym-1": {"type": "symmetry"}})
    assert len(hits) == 1 and "sym-2" in hits[0]


def test_declared_symmetry_is_applied():
    class _Fam:
        def __init__(self):
            self.last = None

        def set_zone_type(self, zone_list, new_type):
            self.last = (list(zone_list), new_type)

    class _S:
        def __init__(self):
            self.bc = _Fam()
            self.setup = types.SimpleNamespace(boundary_conditions=self.bc)

    s = _S()
    assert boundary.apply_boundary(s, "sym-1", {"type": "symmetry"}) == "symmetry"
    assert s.bc.last == (["sym-1"], "symmetry")


def test_mesh_chain_wires_the_hint():
    # source lock: the mesh chain must call the hint (so the log/warnings show)
    src = (Path(__file__).resolve().parent.parent / "cfdautopipe" / "service"
           / "mesh.py").read_text(encoding="utf-8-sig")
    assert "symmetry_declaration_hints" in src


if __name__ == "__main__":
    test_hint_flags_undeclared_symmetry()
    test_hint_silent_when_declared()
    test_hint_partial_declaration()
    test_declared_symmetry_is_applied()
    test_mesh_chain_wires_the_hint()
    print("all boundary-type principle tests passed")
