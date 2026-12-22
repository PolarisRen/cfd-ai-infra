"""3D post-processing must never fail a run and must never claim a file it did not write.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_viz_utils.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _harness import skip as _skip  # noqa: E402
from cfdautopipe import viz_utils as V


class FailingSess:
    class tui:
        class file:
            class export:
                @staticmethod
                def ensight(base):
                    raise RuntimeError("no display")


class FakeSess:
    def __init__(self, size=1024):
        self._size = size
        outer = self

        class tui:
            class file:
                class export:
                    @staticmethod
                    def ensight(base):
                        Path(str(base) + ".encas").write_text(
                            'FORMAT\ntype: ensight\nGEOMETRY\nmodel: "x.geo"\n', encoding="utf-8")


def test_a_failing_export_returns_a_reason_not_an_exception():
    with tempfile.TemporaryDirectory() as td:
        res = V.export_ensight_and_convert_vtp(FailingSess(), td)
        assert res["ok"] is False, res
        assert "EnSight" in res["reason"], res


def test_no_case_file_is_reported_as_missing_not_as_success():
    class NoFile:
        class tui:
            class file:
                class export:
                    @staticmethod
                    def ensight(base):
                        return None
    with tempfile.TemporaryDirectory() as td:
        res = V.export_ensight_and_convert_vtp(NoFile(), td)
        assert res["ok"] is False and "case" in res["reason"], res


def test_the_env_flag_disables_it():
    old = os.environ.get(V.ENV_FLAG)
    os.environ[V.ENV_FLAG] = "0"
    try:
        with tempfile.TemporaryDirectory() as td:
            res = V.export_ensight_and_convert_vtp(FakeSess(), td)
            assert res["ok"] is False and "跳过" in res["reason"], res
    finally:
        if old is None:
            os.environ.pop(V.ENV_FLAG, None)
        else:
            os.environ[V.ENV_FLAG] = old


def test_viz_is_on_by_default():
    old = os.environ.pop(V.ENV_FLAG, None)
    try:
        assert V.viz_enabled() is True
    finally:
        if old is not None:
            os.environ[V.ENV_FLAG] = old


def test_report_figure_without_a_source_returns_empty():
    with tempfile.TemporaryDirectory() as td:
        assert V.generate_report_figure(Path(td) / "nope.encas", Path(td) / "f.png") == ""
    assert V.render_vtp_to_png(Path(tempfile.gettempdir()) / "nope.vtp") == ""


def test_a_2d_case_renders_one_plane_and_a_3d_case_renders_three():
    three = V.views_for("3d")
    two = V.views_for("2d")
    assert len(three) == 3 and len(two) == 1, (three, two)
    assert two[0][1] == "xy" and "2D" in two[0][0], two
    assert {v for _t, v in three} == {"iso", "xy", "yz"}, three


def test_a_planar_mesh_is_auto_detected_as_2d_for_the_report_figure():
    import json
    from unittest import mock

    try:
        import numpy as np
        import pyvista as pv
    except ImportError as exc:  # optional viz extra
        _skip(f"optional dependency pyvista not installed: {exc}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        grid = pv.ImageData(dimensions=(24, 18, 1)).cast_to_unstructured_grid()
        grid.point_data["pressure"] = np.linspace(0.0, 1.0, grid.n_points)
        src = root / "flat.vtu"
        grid.save(str(src))
        history = root / "flat_residuals.json"
        history.write_text(
            json.dumps({"continuity": [1.0, 0.2, 0.04]}), encoding="utf-8")
        target = root / "flat_report.png"
        seen = []
        original_views = V.views_for

        def capture(dimension):
            seen.append(dimension)
            return original_views(dimension)

        assert V._is_xy_planar(grid)
        assert len(V._report_views(grid, "3d")) == 1
        with mock.patch.object(V, "views_for", capture):
            made = V.generate_report_figure(
                str(src), str(target), residuals_json=str(history),
                dimension="3d")
        assert made == str(target) and target.stat().st_size > 5000, made
        assert seen == ["2d"], seen


def test_missing_cjk_font_falls_back_to_english_without_glyph_warnings():
    import warnings
    from unittest import mock

    try:
        import numpy as np
        import pyvista as pv
    except ImportError as exc:  # optional viz extra
        _skip(f"optional dependency pyvista not installed: {exc}")

    assert V._CJK_FONT_CANDIDATES[:2] == ("Microsoft YaHei", "SimHei")
    assert V._pick_cjk_font({"Arial"}) is None
    assert V._pick_cjk_font({"SimHei"}) == "SimHei"
    english = V._report_labels(False)
    assert english["no_residuals"] == "No residual history"
    caption = V._localized_caption(V.views_for("2d")[0][0], english)
    assert "2D plane" in caption and "平面" not in caption, caption
    assert V._report_labels(True)["no_residuals"] == "无残差记录"

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        grid = pv.ImageData(dimensions=(20, 14, 1)).cast_to_unstructured_grid()
        grid.point_data["pressure"] = np.linspace(0.0, 1.0, grid.n_points)
        src = root / "flat_no_font.vtu"
        grid.save(str(src))
        target = root / "no_font_report.png"
        with mock.patch.object(V, "_configure_plot_fonts", lambda _mpl: False):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                made = V.generate_report_figure(
                    str(src), str(target), dimension="3d")
        assert made == str(target) and target.stat().st_size > 5000, made
        glyph_warnings = [
            str(item.message) for item in caught
            if "Glyph" in str(item.message)
            or "missing from" in str(item.message)
        ]
        assert not glyph_warnings, glyph_warnings


def test_export_forwards_dimension_to_the_report_figure():
    from unittest import mock

    from webui import vtk_view as vtk_view_module

    captured = {}

    class WritingSess:
        class tui:
            class file:
                class export:
                    @staticmethod
                    def ensight(base):
                        Path(str(base) + ".encas").write_text(
                            "FORMAT\n", encoding="utf-8")

    def fake_write_vtp(master, target):
        Path(target).write_bytes(b"vtp")
        return {"path": str(target), "points": 12, "bytes": 11}

    def fake_report(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return "report.png"

    with tempfile.TemporaryDirectory() as td:
        with mock.patch.object(vtk_view_module, "write_vtp", fake_write_vtp), \
                mock.patch.object(V, "render_vtp_to_png",
                                  lambda *a, **k: "view.png"), \
                mock.patch.object(V, "generate_report_figure", fake_report):
            result = V.export_ensight_and_convert_vtp(
                WritingSess(), td, dimension="2d")
    assert result["ok"] is True, result
    assert result["vtp"].endswith("run_view.vtp"), result
    assert captured["kwargs"]["dimension"] == "2d", captured
    assert captured["kwargs"]["residuals_json"] is None, captured


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all viz checks passed ({len(fns)})")
