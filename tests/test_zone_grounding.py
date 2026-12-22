"""Q1/Q2/Q8: zone-name gate and forces message (core validation path).

Run: python tests/test_zone_grounding.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import validation
from cfdautopipe.config import SimulationConfig
from cfdautopipe.service.solve import format_forces


def _cfg():
    cfg = SimulationConfig.from_dict(
        {"name": "x", "geometry": {"file": ""}, "output_dir": ".",
         "results": {"forces": ["airfoil_upper"]}})
    cfg.boundary.boundaries["inlet"] = {"type": "velocity-inlet",
                                        "magnitude": 10.0}
    return cfg


def test_validate_known_zones():
    cfg = _cfg()
    # known_zones omitted -> name check skipped (offline path)
    assert validation.validate_config(cfg).ok
    # provided -> real names pass
    assert validation.validate_config(
        cfg, known_zones=["airfoil_upper", "inlet"]).ok
    # mismatched list -> both boundary and force names flagged
    res = validation.validate_config(cfg, known_zones=["wall"])
    codes = {i.code for i in res.errors}
    assert "boundary.unknown_zone" in codes
    assert "results.unknown_force_zone" in codes


def test_format_forces_layering():
    empty = format_forces({"forces_complete": False, "zones": [],
                           "error": "no wall zones configured (results.forces is empty)"})
    assert "未配置受力面" in empty
    assert "仅供演示" not in empty            # misleading prefix removed
    missing = format_forces({"forces_complete": False, "zones": ["a"],
                             "error": "none found", "missing_zones": ["a"]})
    assert "未匹配" in missing
    assert "仅供演示" not in missing


if __name__ == "__main__":
    test_validate_known_zones()
    test_format_forces_layering()
    print("all zone-grounding tests passed")
