"""S3-grade gate for post-processing artifacts: "computed right but exported
empty". The gate is exists + size (PNG) / header+data (CSV); an "ok" save that
wrote nothing or wrote a blank/header-only file is NOT ok.

Pre-registered (four synthetic states):
  1. normal PNG (>= PNG_MIN_BYTES)    -> pass
  2. no file written                  -> block
  3. 0-byte PNG                       -> block
  4. header-only CSV                  -> block
Plus: partial contour failure is surfaced per item (not silently skipped).

Run: python tests/test_postprocess_artifacts.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import tools                             # noqa: E402
from cfdautopipe.service.solve import _export_contours    # noqa: E402
from cfdautopipe.config import SimulationConfig           # noqa: E402


class _Contour:
    def __init__(self):
        self.field = None
        self.surfaces_list = None
        self.filled = None

    def display(self):
        pass


class _Contours:
    def __init__(self, sess):
        self._s = sess

    def delete(self, name):
        pass

    def create(self, name):
        return _Contour()


class _Picture:
    def __init__(self, sess):
        self._s = sess

    def save_picture(self, file_name=None):
        self._s.write_png(file_name)


class _Graphics:
    def __init__(self, sess):
        self.contour = _Contours(sess)
        self.picture = _Picture(sess)


class _Ascii:
    def __init__(self, sess):
        self._s = sess

    def ascii(self, file_name=None, **k):
        self._s.write_csv(file_name)


class _File:
    def __init__(self, sess):
        self.export = _Ascii(sess)


class _Results:
    def __init__(self, sess):
        self.graphics = _Graphics(sess)


class _Settings:
    def __init__(self, sess):
        self.results = _Results(sess)
        self.file = _File(sess)


class _Surface:
    def plane_point_n_normal(self, *a, **k):
        pass


class _Sess:
    def __init__(self, png_mode="normal", csv_mode="normal",
                 fail_png_for=()):
        self.png_mode = png_mode
        self.csv_mode = csv_mode
        self.fail_png_for = set(fail_png_for)
        self.settings = _Settings(self)
        self.tui = type("T", (), {"surface": _Surface()})()

    def write_png(self, path):
        if path is None:
            return
        if any(tok in str(path) for tok in self.fail_png_for):
            return                      # silently wrote nothing
        if self.png_mode == "normal":
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 2048)
        elif self.png_mode == "empty":
            Path(path).write_bytes(b"")

    def write_csv(self, path):
        if path is None:
            return
        if self.csv_mode == "normal":
            Path(path).write_text("x,y,pressure\n0,0,1.0\n1,0,2.0\n",
                                  encoding="utf-8")
        elif self.csv_mode == "header_only":
            Path(path).write_text("x,y,pressure\n", encoding="utf-8")


# --- PNG states -----------------------------------------------------------

def test_1_png_normal_ok():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.png"
        r = tools.export_contour(_Sess("normal"), str(p), "pressure", ["wall"])
        assert r["ok"] is True and r["data"]["bytes"] >= tools.PNG_MIN_BYTES


def test_2_png_missing_block():
    with tempfile.TemporaryDirectory() as td:
        r = tools.export_contour(_Sess("none"), str(Path(td) / "c.png"),
                                 "pressure", ["wall"])
        assert r["ok"] is False, r


def test_3_png_empty_block():
    with tempfile.TemporaryDirectory() as td:
        r = tools.export_contour(_Sess("empty"), str(Path(td) / "c.png"),
                                 "pressure", ["wall"])
        assert r["ok"] is False, r


# --- CSV states -----------------------------------------------------------

def test_4_csv_normal_ok():
    with tempfile.TemporaryDirectory() as td:
        r = tools.export_plane_pressure(_Sess(), str(Path(td) / "p.csv"))
        assert r["ok"] is True, r


def test_4b_csv_header_only_block():
    with tempfile.TemporaryDirectory() as td:
        r = tools.export_plane_pressure(
            _Sess(csv_mode="header_only"), str(Path(td) / "p.csv"))
        assert r["ok"] is False
        assert "header-only" in r["error"] or "no data" in r["error"]


# --- partial failure is surfaced ------------------------------------------

def test_5_partial_contour_failure_visible():
    cfg = SimulationConfig.from_dict({
        "name": "c", "geometry": {"file": ""},
        "results": {"contours": {"enabled": True,
                                 "fields": ["pressure", "velocity"],
                                 "surfaces": ["wall"]}},
    })
    files = []
    with tempfile.TemporaryDirectory() as td:
        sess = _Sess(fail_png_for=("velocity",))
        failures = _export_contours(sess, cfg, Path(td), files)
    assert len(failures) == 1 and "velocity" in failures[0], failures
    assert len(files) == 1 and "pressure" in files[0]


if __name__ == "__main__":
    test_1_png_normal_ok()
    test_2_png_missing_block()
    test_3_png_empty_block()
    test_4_csv_normal_ok()
    test_4b_csv_header_only_block()
    test_5_partial_contour_failure_visible()
    print("all postprocess-artifact tests passed")
