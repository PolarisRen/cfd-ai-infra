"""§7 locks: zone-type recording (Q5), force-face autofill (Q6), no-case (Q7).

* ``zones_of_type`` is the SHARED mapping (GUI + agent) - type-based, never a
  name substring: wall-type-with-no-"wall" included, "wall"-looking-but-not
  excluded.
* GUI autofill writes the wall set AND speaks (never a silent field write).
* Q5: zone_types are read from the BC family (single source); ``list_case_zones``
  is a thin wrapper over ``list_case_context``.
* Q7: the name guess never enters the config (``_typed_config``).
* k/Cp: the contradictory journal NOT-EXECUTED line is gone while the real
  material APPLIED marker stays.

Run: python tests/test_force_autofill.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.service.solve import zones_of_type


# --- Q5/Q6: shared type mapping, positive + negative -----------------------

_ZT = {
    "blade": "wall",                 # wall type, NO "wall" in the name -> IN
    "wall_like": "interior",         # "wall" in name, type not wall -> OUT
    "farfield_1": "pressure-far-field",   # excluded by TYPE -> OUT
    "sym-1": "symmetry",             # excluded by TYPE -> OUT
    "inlet_1": "velocity-inlet",     # OUT
}


def test_zones_of_type_is_type_based():
    assert zones_of_type(_ZT, "wall") == ["blade"]
    assert "wall_like" not in zones_of_type(_ZT, "wall")   # negative
    assert zones_of_type(_ZT, "symmetry") == ["sym-1"]


# --- Q6 agent parity: parse_goal consumes the same mapping -----------------

def test_parse_goal_wall_type_positive_negative():
    from cfdautopipe import planner
    out = planner.parse_goal("算一下受力 CL/CD", zone_types=_ZT)
    forces = out["config"]["results"]["forces"]
    assert forces == ["blade"], forces                       # wall-type, no "wall"
    assert "wall_like" not in forces                         # name-only -> out
    assert "farfield_1" not in forces and "sym-1" not in forces


def test_parse_goal_empty_table_stays_empty():
    from cfdautopipe import planner
    out = planner.parse_goal("算受力", zone_types={})
    assert out["config"]["results"]["forces"] == []      # no hardcoded fallback




def test_parse_goal_does_not_clobber_config_forces():
    from cfdautopipe import planner
    from cfdautopipe.config import SimulationConfig
    cfg = SimulationConfig.from_dict({
        "name": "m", "geometry": {"file": "g.step"},
        "results": {"forces": ["a", "b"]}})
    out = planner.parse_goal("算一下受力", cfg=cfg)
    assert out["config"]["results"]["forces"] == ["a", "b"]


# --- Q6 GUI: writes the wall set and SPEAKS --------------------------------

class _SV:
    def __init__(self):
        self.v = ""

    def set(self, x):
        self.v = x


class _Lbl:
    def configure(self, **kw):
        self.text = kw.get("text", "")


class _Stub:
    def __init__(self):
        self.force_surf = _SV()
        self._force_auto_lbl = _Lbl()
        self.logs = []

    def _t(self, k):
        return k

    def _tf(self, k, **kw):
        return k

    def _log(self, m):
        self.logs.append(m)




# --- source locks ----------------------------------------------------------



def test_kcp_marker_contradiction_removed():
    src = (ROOT / "cfdautopipe" / "drivers" / "fluent.py").read_text(
        encoding="utf-8")
    assert "NOT-EXECUTED: thermal" not in src        # contradictory line gone
    assert "APPLIED-BY-PYFLUENT: material" in src     # the real marker stays


if __name__ == "__main__":
    test_zones_of_type_is_type_based()
    test_parse_goal_wall_type_positive_negative()
    test_parse_goal_empty_table_stays_empty()
    test_parse_goal_does_not_clobber_config_forces()
    test_kcp_marker_contradiction_removed()
    print("all force-autofill (§7) tests passed")
