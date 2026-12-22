"""Zone matcher: exact-first (no substring over-match).

Root of two incidents: ``_match_zones('airfoil_upper')`` also matched
``origin-airfoil_upper`` (a geometry zone) via substring -> BL scope
contamination and the final_zones writeback pollution.

Run: python tests/test_zone_matcher.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.mesh_advisor import _match_zones


def test_exact_first_blocks_substring_overmatch():
    zones = ["airfoil_upper", "origin-airfoil_upper", "airfoil_lower",
             "origin-airfoil_lower", "farfield"]
    assert _match_zones(zones, "airfoil_upper") == ["airfoil_upper"]
    assert _match_zones(zones, "airfoil_lower") == ["airfoil_lower"]


def test_substring_fallback_when_no_exact():
    zones = ["origin-airfoil_upper", "origin-airfoil_lower"]
    assert set(_match_zones(zones, "airfoil")) == set(zones)


def test_glob_still_works():
    zones = ["airfoil_upper", "airfoil_lower", "farfield"]
    assert _match_zones(zones, "airfoil_*") == ["airfoil_upper", "airfoil_lower"]
    assert _match_zones(zones, "*") == zones


def test_exclude_honored_on_exact():
    zones = ["sym-1", "sym-2", "airfoil_upper"]
    assert _match_zones(zones, "sym-1", exclude=r"sym") == []


def test_wildcard_returns_all():
    assert _match_zones(["a", "b"], "*") == ["a", "b"]


if __name__ == "__main__":
    test_exact_first_blocks_substring_overmatch()
    test_substring_fallback_when_no_exact()
    test_glob_still_works()
    test_exclude_honored_on_exact()
    test_wildcard_returns_all()
    print("all zone-matcher tests passed")
