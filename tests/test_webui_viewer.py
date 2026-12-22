"""Viewer glue: URL mapping and newest-VTP discovery (no browser needed).

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_webui_viewer.py
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import viewer as W


def test_url_strips_the_projects_prefix():
    root = Path(tempfile.gettempdir()) / "proj"
    vtp = root / "airfoil" / "runs" / "t1" / "run_view.vtp"
    assert W.to_runs_url(vtp, root) == "/runs/airfoil/runs/t1/run_view.vtp"


def test_a_file_outside_the_mount_has_no_url():
    root = Path(tempfile.gettempdir()) / "proj"
    outside = Path(tempfile.gettempdir()) / "elsewhere" / "x.vtp"
    assert W.to_runs_url(outside, root) == ""


def test_latest_vtp_prefers_the_newest_non_empty_file():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "a_view.vtp").write_text("x", encoding="utf-8")
        time.sleep(0.01)
        newest = base / "b_view.vtp"
        newest.write_text("yy", encoding="utf-8")
        (base / "empty_view.vtp").write_text("", encoding="utf-8")
        assert W.latest_vtp(base) == newest


def test_latest_vtp_finds_a_nested_file_and_none_for_an_empty_dir():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "ensight").mkdir()
        nested = base / "ensight" / "run_view.vtp"
        nested.write_text("z", encoding="utf-8")
        assert W.latest_vtp(base) == nested
    with tempfile.TemporaryDirectory() as td:
        assert W.latest_vtp(td) is None


def test_the_html_exposes_loadvtp_and_queues_early_calls():
    html = W.VIEWER_HTML
    assert "window.loadVTP" in html and "vtk-container" in html
    assert "__vtkPending" in html, "容器未就绪时的调用必须排队重试，而不是丢掉"
    assert "unpkg.com" in html, "CDN 不可达时前端需另配本地路径（见注释）"


def test_products_are_scoped_to_the_current_project():
    """A user who never ran anything must not see ANOTHER project's old figure."""
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "proj_a" / "runs" / "r1"
        b = Path(td) / "proj_b" / "runs" / "r2"
        a.mkdir(parents=True); b.mkdir(parents=True)
        (a / "report_figure.png").write_text("a", encoding="utf-8")
        (b / "report_figure.png").write_text("b", encoding="utf-8")
        got = W.newest_in_project(Path(td) / "proj_a", "report_figure.png")
        assert got == a / "report_figure.png", got
        empty = Path(td) / "proj_empty"
        empty.mkdir()
        assert W.newest_in_project(empty, "report_figure.png") is None
        assert W.newest_in_project(None, "report_figure.png") is None


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all viewer checks passed ({len(fns)})")
