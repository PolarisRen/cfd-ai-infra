"""Fluent transcript parsers: the exact strings Fluent prints, including the unit parenthesis.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_fluent_parse.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.fluent_mesh import _parse_domain_extents

REAL = """Domain Extents:
  x-coordinate: min (m) = -1.999849e+01, max (m) = 2.499797e+01
  y-coordinate: min (m) = -2.999936e+01, max (m) = 2.999936e+01
  z-coordinate: min (m) = -7.500000e-02, max (m) = 2.500000e-02
"""


def test_the_unit_parenthesis_is_tolerated():
    """Measured: Fluent prints "min (m) ="; the old regex required "min =" and returned {} silently."""
    bbox = _parse_domain_extents(REAL)
    assert bbox == {"x": [-19.99849, 24.99797], "y": [-29.99936, 29.99936],
                    "z": [-0.075, 0.025]}, bbox


def test_a_version_without_the_unit_still_parses():
    bbox = _parse_domain_extents(
        "x-coordinate: min = -1.0, max = 1.0\ny-coordinate: min = -2, max = 2")
    assert bbox["x"] == [-1.0, 1.0] and bbox["y"] == [-2.0, 2.0], bbox
    assert "z" not in bbox


def test_garbage_yields_an_empty_mapping_not_a_crash():
    assert _parse_domain_extents("no coordinates here") == {}


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fluent-parse checks passed ({len(fns)})")
