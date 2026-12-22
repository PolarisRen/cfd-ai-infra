"""LLM/workflow mesh vocabulary aliases must normalize, unknown values must not."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import normalize_config


def test_watertight_poly_hexcore_maps_to_auto():
    out = normalize_config({"mesh": {"method": "watertight_poly_hexcore",
                                     "engine": "fluent_meshing"}})
    assert out["mesh"]["method"] == "auto"
    assert out["mesh"]["engine"] == "fluent-meshing"


def test_poly_hexcore_alias_maps_to_poly():
    out = normalize_config({"mesh": {"method": "poly-hexcore"}})
    assert out["mesh"]["method"] == "poly"


def test_unknown_value_is_not_invented():
    out = normalize_config({"mesh": {"method": "definitely_not_a_mesh"}})
    assert out["mesh"]["method"] == "definitely_not_a_mesh"


if __name__ == "__main__":
    test_watertight_poly_hexcore_maps_to_auto()
    test_poly_hexcore_alias_maps_to_poly()
    test_unknown_value_is_not_invented()
    print("all mesh-alias checks passed (3)")
