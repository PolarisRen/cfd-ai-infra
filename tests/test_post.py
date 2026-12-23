"""Post-processing render tests: no Fluent, no display.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_post.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _harness import skip as _skip  # noqa: E402

try:
    import numpy as np
    import pyvista as pv
except ImportError as exc:  # optional viz extra
    _skip(f"optional dependency pyvista/numpy not installed: {exc}")

from cfdautopipe import post


def test_a_native_grid_renders_a_slice_with_a_scalar_bar():
    with tempfile.TemporaryDirectory() as td:
        grid = pv.ImageData(dimensions=(30, 20, 3)).cast_to_unstructured_grid()
        grid.point_data["pressure"] = np.linspace(0.0, 1.0, grid.n_points)
        src = Path(td) / "case.vtu"
        grid.save(str(src))
        out = Path(td) / "p.png"
        path, reason = post.render_contour(str(src), str(out), "pressure")
        assert path == out and not reason, reason
        assert out.stat().st_size > 1000


def test_a_missing_result_file_is_a_message_not_an_exception():
    with tempfile.TemporaryDirectory() as td:
        path, reason = post.render_contour(str(Path(td) / "no.vtu"),
                                           str(Path(td) / "x.png"), "pressure")
        assert path is None
        assert "未找到结果文件" in reason, reason


def test_a_fluent_case_is_refused_with_the_export_instruction():
    with tempfile.TemporaryDirectory() as td:
        case = Path(td) / "x.cas.h5"
        case.write_bytes(b"not really hdf5")
        path, reason = post.render_contour(str(case), str(Path(td) / "x.png"), "pressure")
        assert path is None
        assert "EnSight" in reason, reason


def test_an_absent_variable_lists_what_is_available():
    with tempfile.TemporaryDirectory() as td:
        grid = pv.ImageData(dimensions=(10, 10, 2)).cast_to_unstructured_grid()
        grid.point_data["velocity"] = np.ones((grid.n_points, 3))
        src = Path(td) / "c.vtu"
        grid.save(str(src))
        path, reason = post.render_contour(str(src), str(Path(td) / "c.png"), "pressure")
        assert path is None
        assert "velocity" in reason, reason


def test_encas_is_copied_to_a_case_before_reading():
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "m.encas"
        src.write_text("FORMAT\ntype: ensight gold\n", encoding="utf-8")
        target, reason = post.prepare_case(str(src))
        assert target is not None and target.suffix == ".case", reason
        assert target.is_file()


def test_a_config_zone_name_resolves_to_the_live_solver_zone():
    from cfdautopipe import boundary

    class Node:
        def __init__(self, names):
            self._names = names

        def keys(self):
            return list(self._names)

    class BC:
        child_names = ["wall", "pressure_far_field"]

        @property
        def wall(self):
            return Node(["airfoil_upper", "airfoil_lower", "airfoil_te"])

        @property
        def pressure_far_field(self):
            return Node(["farfield"])

    bc = BC()
    assert boundary.resolve_zone_name(bc, "airfoil_upper") == "airfoil_upper"
    assert boundary.resolve_zone_name(bc, "origin-airfoil_te") == "airfoil_te"
    assert boundary.resolve_zone_name(bc, "farfield") == "farfield"
    assert boundary.resolve_zone_name(bc, "does-not-exist") is None


def test_export_asks_for_pressure_positionally():
    from types import SimpleNamespace

    captured = {}

    class Export:
        def ensight(self, *args):
            captured["args"] = args

    sess = SimpleNamespace(tui=SimpleNamespace(file=SimpleNamespace(export=Export())))
    with tempfile.TemporaryDirectory() as td:
        out = post.export_ensight(sess, str(Path(td) / "x.encas"))
    assert str(out).endswith("x.encas")
    args = captured["args"]
    assert args[0].endswith("x.encas")
    assert args[1:] == ("pressure", "velocity-magnitude"), args


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all post checks passed ({len(fns)})")
