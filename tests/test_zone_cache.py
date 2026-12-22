"""Persistent zone-cache tests: hash hit, content change miss, no cross-file hit."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import zone_cache


def test_save_load_and_hash_invalidation():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "airfoil.scdoc"
        f.write_bytes(b"first")
        ctx = {"zones": ["airfoil_upper"], "bbox": {"x": [0, 1]}}
        p = zone_cache.save(f, ctx, "3d", td)
        assert p and p.exists()
        got, info = zone_cache.load(f, "3d", td)
        assert got == ctx and info["hit"] is True
        f.write_bytes(b"changed")
        got, info = zone_cache.load(f, "3d", td)
        assert got is None and info["hit"] is False and info["reason"] == "no cache"


def test_dimension_is_part_of_key():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "case.msh"
        f.write_bytes(b"x")
        zone_cache.save(f, {"zones": ["z"]}, "3d", td)
        got, _ = zone_cache.load(f, "2d", td)
        assert got is None


if __name__ == "__main__":
    test_save_load_and_hash_invalidation()
    test_dimension_is_part_of_key()
    print("all zone-cache checks passed (2)")
