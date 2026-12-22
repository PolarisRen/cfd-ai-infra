"""GeometryError hierarchy and report contract.

Run: python tests/test_geometry_error.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.errors import GeometryError


def test_geometry_error_is_cfdpipe_error():
    from cfdautopipe.errors import CfdPipeError

    assert issubclass(GeometryError, CfdPipeError)
    exc = GeometryError("unsupported geometry", hint="convert to stl")
    assert exc.code == "geometry"
    assert exc.to_dict() == {"success": False, "message": "unsupported geometry",
                             "error": "geometry", "hint": "convert to stl"}


if __name__ == "__main__":
    test_geometry_error_is_cfdpipe_error()
    print("all geometry-error tests passed")
