"""Core zone-name validation: a boundary named like a BC family is rejected.

Migrated from test_zone_names_purity.py (the GUI mixin/source-lock parts are gone).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import service  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def test_validation_rejects_family_named_boundary():
    cfg = SimulationConfig.from_dict({
        "name": "m",
        "geometry": {"file": "g.step"},
        "boundary": {"boundaries": {"wall": {"type": "wall"}}},
    })
    res = service.validate_config(cfg, known_zones=["blade", "sym-1"])
    assert res["ok"] is False
    assert any("wall" in e for e in res["errors"]), res["errors"]


def test_validation_accepts_real_zone_name():
    cfg = SimulationConfig.from_dict({
        "name": "m",
        "geometry": {"file": "g.step"},
        "boundary": {"boundaries": {"blade": {"type": "wall"}}},
    })
    res = service.validate_config(cfg, known_zones=["blade", "sym-1"])
    assert res["ok"] is True, res["errors"]


if __name__ == "__main__":
    test_validation_rejects_family_named_boundary()
    test_validation_accepts_real_zone_name()
    print("all core zone-name tests passed")
