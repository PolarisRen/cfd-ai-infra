"""P4: report "reported less" gate - absence二分法.

A legitimate "no data" absence stays SILENT; an ERROR absence (data should
exist but generation failed) must leave a trace: logger + a report-body notice
in ONE fixed "生成警告" block. Notifications never interrupt generation and are
deduped per item.

Run: python tests/test_report_skip_notices.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import report as R              # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _cfg():
    return SimulationConfig.from_dict({
        "name": "t", "output_dir": tempfile.mkdtemp(),
        "geometry": {"file": "x"}})


def _raise(*a, **k):
    raise RuntimeError("boom")


# --- build_figures: three states ------------------------------------------

def test_state1_figure_error_notice_and_no_interrupt():
    cfg = _cfg()
    o_r, o_p = R._plot_residuals, R._plot_pressure
    R._plot_residuals = _raise
    R._plot_pressure = lambda c, o, *a: Path(o) / "pressure_distribution.png"
    notices, seen = [], set()
    try:
        out = R.build_figures(cfg, notices, seen)
    finally:
        R._plot_residuals, R._plot_pressure = o_r, o_p
    assert any("figure:residuals" in n and "RuntimeError" in n
               for n in notices), notices
    assert "pressure" in out, "generation must not be interrupted"


def test_state2_legit_absence_is_silent():
    cfg = _cfg()
    o_r, o_p = R._plot_residuals, R._plot_pressure
    R._plot_residuals = lambda c, o, *a: None
    R._plot_pressure = lambda c, o, *a: None
    notices, seen = [], set()
    try:
        out = R.build_figures(cfg, notices, seen)
    finally:
        R._plot_residuals, R._plot_pressure = o_r, o_p
    assert notices == [] and out == {}


def test_state3_normal_no_notice():
    cfg = _cfg()
    o_r, o_p = R._plot_residuals, R._plot_pressure
    R._plot_residuals = lambda c, o, *a: Path(o) / "residuals.png"
    R._plot_pressure = lambda c, o, *a: Path(o) / "pressure_distribution.png"
    notices, seen = [], set()
    try:
        out = R.build_figures(cfg, notices, seen)
    finally:
        R._plot_residuals, R._plot_pressure = o_r, o_p
    assert notices == [] and set(out) == {"residuals", "pressure"}


# --- dedup + _mesh_section + docx conduction ------------------------------

def test_dedup_same_item_once():
    n, s = [], set()
    R._skip_notice(n, s, "figure:x", RuntimeError("a"))
    R._skip_notice(n, s, "figure:x", ValueError("b"))
    assert len(n) == 1, n


def test_mesh_section_error_notice():
    import cfdautopipe.history as H
    o = H.geometry_hash
    H.geometry_hash = _raise
    notices, seen = [], set()
    try:
        sec = R._mesh_section(_cfg(), notices, seen)
    finally:
        H.geometry_hash = o
    assert sec == [] and any("mesh-section" in m for m in notices), notices


class _Doc:
    def add_paragraph(self, *a, **k):
        pass

    def add_heading(self, *a, **k):
        pass

    def add_picture(self, *a, **k):
        raise RuntimeError("bad img")


def test_docx_image_conduction():
    notices, seen = [], set()
    R._md_to_docx(_Doc(), "![cap](img.png)", base_dir=None,
                  notices=notices, seen=seen)
    assert any("docx-image" in m for m in notices), notices


def test_report_body_carries_notice_block():
    cfg = _cfg()
    o_r = R._plot_residuals
    R._plot_residuals = _raise
    try:
        md = R.build_report(cfg, no_timestamp=True)
    finally:
        R._plot_residuals = o_r
    assert "生成警告" in md and "figure:residuals" in md, md[-400:]


if __name__ == "__main__":
    test_state1_figure_error_notice_and_no_interrupt()
    test_state2_legit_absence_is_silent()
    test_state3_normal_no_notice()
    test_dedup_same_item_once()
    test_mesh_section_error_notice()
    test_docx_image_conduction()
    test_report_body_carries_notice_block()
    print("all report-skip-notice tests passed")
