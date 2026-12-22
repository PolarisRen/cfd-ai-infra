"""B7: wall roughness is fail-closed rejected (no API path on 2025R1).

Silently accepting ``roughness`` produced a mesh/run that ignored it. Until a
version exposes a real apply path, validation must refuse it with plain language.

Run: python tests/test_roughness_reject.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig
from cfdautopipe.validation import validate_config


def _cfg(spec):
    return SimulationConfig.from_dict({
        "name": "r", "boundary": {"boundaries": {"walls": spec}}})


def test_roughness_height_rejected():
    for key in ("roughness", "roughness_height"):
        res = validate_config(_cfg({"type": "wall", key: 0.045}))
        assert not res.ok, key
        assert any(i.code == "boundary.roughness_not_supported"
                   for i in res.errors), [i.code for i in res.errors]


def test_plain_wall_passes():
    res = validate_config(_cfg({"type": "wall"}))
    assert res.ok, [i.message for i in res.errors]


if __name__ == "__main__":
    test_roughness_height_rejected()
    test_plain_wall_passes()
    print("all roughness-reject tests passed")
