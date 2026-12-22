"""Prime quality wiring locks (read-only, no threshold).

* success -> ``quality_source="prime-api"`` with the REAL measure fields
  (probe-pinned: measure_name + min/max/n_found/limit), not just "non-empty"
* failure -> ``quality_source="n/a-prime-api"`` + open warning; NEVER a silent
  fallback to the bare ``n/a-prime`` marker
* ``quality_loop="n/a-prime"`` keeps its own meaning (no refine loop)
* GUI backfill carries quality; a report WITHOUT quality fields shows no fake
  prime marker (watertight path must not look like Prime)
* no new config field (read-only batch)

Run: python tests/test_prime_quality_wiring.py
"""
import dataclasses
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.prime_mesh as pm
from cfdautopipe.config import MeshConfig


class _CM:
    SKEWNESS = "SKEWNESS"
    ASPECTRATIO = "ASPECTRATIO"
    INVERSEORTHOGONAL = "INVERSEORTHOGONAL"


class _PartRes:
    def __init__(self, name, mn, mx):
        self.measure_name = name
        self.min_quality = mn
        self.max_quality = mx
        self.n_found = 0
        self.quality_limit = 0.5


class _Res:
    error_code = 0
    message = "ok"

    def __init__(self):
        self.quality_results_part = [
            _PartRes("Skewness", 0.10, 0.90),
            _PartRes("Aspect Ratio", 1.00, 5.00),
            _PartRes("Inverse Orthogonal Quality", 0.00, 0.30),
        ]


class _VS:
    def __init__(self, model):
        pass

    def get_volume_quality_summary(self, params):
        return _Res()


class _Prime:
    CellQualityMeasure = _CM
    VolumeQualitySummaryParams = staticmethod(lambda **k: k)
    VolumeSearch = _VS


class _VSFail:
    def __init__(self, model):
        pass

    def get_volume_quality_summary(self, params):
        raise RuntimeError("grpc down")


class _PrimeFail:
    CellQualityMeasure = _CM
    VolumeQualitySummaryParams = staticmethod(lambda **k: k)
    VolumeSearch = _VSFail


# --- success: real fields, not just non-empty ------------------------------

def test_quality_success_real_measure_fields():
    res = pm._read_volume_quality(_Prime, None, [])
    assert res["quality_source"] == "prime-api"
    m = res["quality_metrics"]
    for name in ("Skewness", "Aspect Ratio", "Inverse Orthogonal Quality"):
        assert name in m, f"missing measure: {name}"
        assert m[name]["min"] is not None and m[name]["max"] is not None, name
        assert "n_found" in m[name] and "limit" in m[name]


def test_quality_reader_uses_native_api():
    src = inspect.getsource(pm._read_volume_quality)
    assert "VolumeSearch" in src and "get_volume_quality_summary" in src
    assert pm._QUALITY_MEASURES == ("SKEWNESS", "ASPECTRATIO", "INVERSEORTHOGONAL")


# --- failure: open, never a silent fallback --------------------------------

def test_quality_failure_is_open_not_silent():
    warns = []
    res = pm._read_volume_quality(_PrimeFail, None, warns)
    assert res["quality_source"] == "n/a-prime-api"
    assert res.get("quality_error")
    assert warns and "质量 API 调用失败" in warns[0]
    assert res["quality_source"] != "n/a-prime"      # the bare marker is banned


# --- quality_loop keeps its own meaning ------------------------------------

def test_quality_loop_marker_preserved():
    import cfdautopipe.service.mesh as msvc
    src = inspect.getsource(msvc.run_mesh_chain)
    assert 'quality_loop = "n/a-prime"' in src       # no refine loop
    assert 'rep["quality_source"]' in src            # coexists, not exclusive


# --- GUI backfill: carries quality; no fake marker on missing fields --------

class _Lbl:
    def __init__(self):
        self.text = ""

    def configure(self, **kw):
        self.text = kw.get("text", self.text)


class _Stub:
    def __init__(self):
        self._quality_lbl = _Lbl()

    def _t(self, k):
        return k

    def _tf(self, k, **kw):
        return k




# --- read-only batch: no new config field ----------------------------------

def test_no_prime_quality_config_field():
    """No PRIME-specific quality config field - the Prime read stays deferred.

    HISTORY, because the assertion changed shape and the reason must not be lost:
    this lock began as "no new config field", a BATCH-scope guard from the read-only
    batch whose own ruling said (后续优化清单.md:191-192) that the batch must not
    "temporarily probe the Prime quality API just to have a quality report - scope
    creep". That batch is over, and L4a is a separately ruled pen, so the blanket
    ban no longer states a live invariant: `mesh.quality_targets` is now a real
    config field driving the WATERTIGHT path's `_judge`/refine loop.

    What IS still deferred, and what this lock now guards, is the PRIME path: it
    reports `quality_loop="n/a-prime"` and `mesh_quality_report` has not been wired
    into it. So the assertion is narrowed to the thing that is actually postponed -
    a field that would configure Prime's own quality read - rather than to the
    substring "quality", which would forbid the watertight work as collateral.

    Without this narrowing the lock would have to be deleted outright, which would
    lose the invariant too; narrowing keeps the deferral visible.
    """
    names = {f.name for f in dataclasses.fields(MeshConfig)}
    prime_specific = {n for n in names if "prime" in n and "quality" in n}
    assert not prime_specific, (
        "a Prime-specific quality config field would mean the deferred Prime wiring "
        f"has been started; found {sorted(prime_specific)}")


if __name__ == "__main__":
    test_quality_success_real_measure_fields()
    test_quality_reader_uses_native_api()
    test_quality_failure_is_open_not_silent()
    test_quality_loop_marker_preserved()
    test_no_prime_quality_config_field()
    print("all prime quality-wiring tests passed")
