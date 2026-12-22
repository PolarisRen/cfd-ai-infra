"""Geometry sensor: measure only what the reader proves; missing data is stated, not invented.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_geometry_sensor.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import geometry_sensor as G


def _fake(**kw):
    def reader(_path):
        return kw
    return reader


def _touch(td, name="m.scdoc"):
    p = Path(td) / name
    p.write_bytes(b"x" * 128)
    return p


def test_a_thin_box_is_reported_as_a_2d_hint_with_a_reason():
    with tempfile.TemporaryDirectory() as td:
        s = G.get_model_summary(str(_touch(td)),
                                reader=_fake(source="prime", bbox=[0, 0, 0, 2.0, 0.5, 0.005],
                                             parts=1, faces=6))
        assert s["ok"] is True and s["bbox"] == [2.0, 0.5, 0.005], s
        assert s["dimension_hint"] == "2d/quasi-3d" and "1:400" in s["hint_reason"], s


def test_a_cubic_box_is_3d():
    with tempfile.TemporaryDirectory() as td:
        s = G.get_model_summary(str(_touch(td)),
                                reader=_fake(bbox=[0, 0, 0, 1, 1.2, 1.1], parts=2, faces=20))
        assert s["ok"] is True and s["dimension_hint"] == "3d", s
        assert s["parts"] == 2 and s["faces"] == 20


def test_min_max_and_extent_triples_are_both_accepted():
    assert G._fmt_bbox([0, 0, 0, 3, 4, 5]) == [3.0, 4.0, 5.0]
    assert G._fmt_bbox([3, 4, 5]) == [3.0, 4.0, 5.0]
    assert G._fmt_bbox("nonsense") is None


def test_a_reader_that_cannot_measure_yields_ok_false_and_a_reason():
    with tempfile.TemporaryDirectory() as td:
        s = G.get_model_summary(str(_touch(td)),
                                reader=_fake(source="none", reason="PyPrimeMesh 不可用"))
        assert s["ok"] is False and "PyPrimeMesh" in s["reason"], s


def test_missing_file_and_wrong_suffix_are_named():
    assert G.get_model_summary(str(Path(tempfile.gettempdir()) / "nope.scdoc"))["ok"] is False
    with tempfile.TemporaryDirectory() as td:
        s = G.get_model_summary(str(_touch(td, "m.txt")))
        assert s["ok"] is False and "后缀" in s["reason"], s


def test_a_raising_reader_becomes_a_reason_not_an_exception():
    def boom(_p):
        raise RuntimeError("cad exploded")
    with tempfile.TemporaryDirectory() as td:
        s = G.get_model_summary(str(_touch(td)), reader=boom)
        assert s["ok"] is False and "cad exploded" in s["reason"], s


def test_context_for_llm_only_carries_measured_fields():
    with tempfile.TemporaryDirectory() as td:
        ctx = G.context_for_llm(str(_touch(td)),
                                reader=_fake(source="prime", bbox=[0, 0, 0, 2, 0.5, 0.1],
                                             parts=1, faces=8))
        assert ctx["bbox_extents"] == [2.0, 0.5, 0.1] and ctx["dimension"] == "2d/quasi-3d", ctx
        ctx2 = G.context_for_llm(str(_touch(td)), reader=_fake(reason="无法读取"))
        assert "bbox_extents" not in ctx2 and "unavailable" in ctx2, ctx2
        assert G.context_for_llm(None) == {}


class _BB:
    def __init__(self, xmin, xmax, ymin, ymax, zmin, zmax):
        self.xmin, self.xmax = xmin, xmax
        self.ymin, self.ymax = ymin, ymax
        self.zmin, self.zmax = zmin, zmax


class _Part:
    def __init__(self, topo):
        self._topo = topo

    def get_topo_faces(self):
        return list(self._topo)


class _Surf:
    def __init__(self, box):
        self._box = box

    def get_bounding_box_of_zonelets(self, ids):
        assert len(ids) > 0, "不得在空 topo 上取 bbox"
        return self._box


class _Model:
    def __init__(self, parts, box):
        self.parts = parts
        self._box = box

    def get_surface_utilities(self):
        return _Surf(self._box)


class _FileIO:
    def __init__(self, model, record):
        self._m, self._rec = model, record

    def import_cad(self, path, params):
        self._rec["length_unit"] = getattr(params, "length_unit", None)
        return type("R", (), {"error_code": 0})()


class _Client:
    def __init__(self, model):
        self.model = model
        self.exited = False

    def exit(self):
        self.exited = True


class _Prime:
    class LengthUnit:
        MM = "MM"

    class ImportCadParams:
        def __init__(self, model=None):
            self.length_unit = None

    def __init__(self, box, parts):
        self.FileIO = lambda model: _FileIO(model, self.__dict__.setdefault("record", {}))
        self.SurfaceUtilities = lambda model: _Surf(box)
        self._parts = parts
        self.record = {}

    class model_cls:
        pass


def _fake_prime(box, parts):
    record = {}

    class Prime:
        LengthUnit = type("LU", (), {"MM": "MM"})

        class ImportCadParams:
            def __init__(self, model=None):
                self.length_unit = None

        @staticmethod
        def FileIO(model):
            return _FileIO(model, record)

        @staticmethod
        def SurfaceUtilities(model):
            return _Surf(box)

    model = type("M", (), {"parts": parts})()
    client = _Client(model)
    return Prime, (lambda **kw: client), record


def test_prime_reader_uses_topo_faces_and_explicit_mm():
    box = _BB(0, 2, 0, 0.5, 0, 0.1)
    Prime, launch, record = _fake_prime(box, [_Part([]), _Part([1, 2])])
    with tempfile.NamedTemporaryFile(suffix=".scdoc") as f:
        out = G.default_reader(f.name, prime_module=Prime, launch=launch, root="X:/Prime")
    assert out["source"] == "prime", out
    assert out["bbox"] == {"x": [0, 2], "y": [0, 0.5], "z": [0, 0.1]}, out
    assert record["length_unit"] == "MM", record


def test_prime_reader_refuses_a_degenerate_box():
    box = _BB(1.79e308, -1.79e308, 0, 1, 0, 1)
    Prime, launch, _ = _fake_prime(box, [_Part([1])])
    with tempfile.NamedTemporaryFile(suffix=".scdoc") as f:
        out = G.default_reader(f.name, prime_module=Prime, launch=launch, root="X:/Prime")
    assert out["source"] == "none" and "退化" in out["reason"], out


def test_prime_reader_refuses_when_no_topo_faces_exist():
    Prime, launch, _ = _fake_prime(_BB(0, 1, 0, 1, 0, 1), [_Part([])])
    with tempfile.NamedTemporaryFile(suffix=".scdoc") as f:
        out = G.default_reader(f.name, prime_module=Prime, launch=launch, root="X:/Prime")
    assert out["source"] == "none" and "topo" in out["reason"], out


def test_prime_reader_without_a_root_says_so():
    """The machine HAS AWP_ROOT251 set, so the env must be cleared for this case, not assumed empty."""
    import os
    from unittest.mock import patch

    Prime, launch, _ = _fake_prime(_BB(0, 1, 0, 1, 0, 1), [_Part([1])])
    with tempfile.NamedTemporaryFile(suffix=".scdoc") as f, patch.dict(
            os.environ, {"AWP_ROOT251": ""}, clear=False):
        out = G.default_reader(f.name, prime_module=Prime, launch=launch, root="")
    assert out["source"] == "none" and "runPrime" in out["reason"], out


def test_the_default_reader_is_metadata_only_unless_prime_is_opted_in(monkeypatch=None):
    import os
    from unittest.mock import patch

    with patch.dict(os.environ, {"CFDAUTOPIPE_PRIME_READER": ""}, clear=False):
        out = G.reader_for_default()("whatever.scdoc")
    assert out["source"] == "none" and "未读取几何尺寸" in out["reason"], out
    with patch.dict(os.environ, {"CFDAUTOPIPE_PRIME_READER": "1"}, clear=False):
        assert G.reader_for_default() is G.default_reader


def test_context_for_llm_does_not_pay_the_prime_cost_by_default():
    import tempfile
    from pathlib import Path as _P

    with tempfile.TemporaryDirectory() as td:
        f = _P(td) / "m.scdoc"
        f.write_bytes(b"x")
        ctx = G.context_for_llm(str(f))
    assert "bbox_extents" not in ctx and "unavailable" in ctx, ctx


def test_a_problem_bbox_is_reordered_into_the_state_six():
    six, errs = G.six_from_prime({"x": [-19998.5, 24998.0], "y": [-29999.4, 29999.4],
                                  "z": [-75.0, 25.0]})
    assert errs == [], errs
    assert six == [-19998.5, 24998.0, -29999.4, 29999.4, -75.0, 25.0], six


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all geometry-sensor checks passed ({len(fns)})")
