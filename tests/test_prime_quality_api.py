"""Prime quality-API admission lock (offline).

This is the **admission contract** for the future "wire Prime quality into
mesh_quality_report" batch: it asserts the installed PyPrimeMesh really exposes
the read API we plan to consume, so that batch has a green precondition.

It is offline (no session) and skips when Prime is not importable (consistent
with the other prime tests).

Run: python tests/test_prime_quality_api.py
     .venv\\Scripts\\python.exe tests/test_prime_quality_api.py   # exercises the assert
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_CLASSES = ("SurfaceQualitySummaryParams", "SurfaceQualitySummaryResults",
            "VolumeQualitySummaryParams", "VolumeQualitySummaryResults",
            "SurfaceQualityResult", "VolumeQualityResultsPart",
            "CellQualityMeasure", "FaceQualityMeasure")


def test_prime_quality_api_exists():
    try:
        import ansys.meshing.prime as prime
    except Exception as exc:  # noqa: BLE001
        print(f"prime not installed - admission lock skipped ({exc})")
        return
    for n in _CLASSES:
        assert hasattr(prime, n), f"missing prime class: {n}"
    assert hasattr(prime.SurfaceSearch, "get_surface_quality_summary")
    assert hasattr(prime.VolumeSearch, "get_volume_quality_summary")


if __name__ == "__main__":
    test_prime_quality_api_exists()
    print("all prime quality-API admission tests passed")
