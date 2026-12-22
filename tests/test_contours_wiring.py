"""B6: contour fields export to PNG via results.graphics (probe-confirmed).

Scope note: this file tests WIRING ONLY (field mapping / surfaces / display /
saved list / toggle). The artifact-completeness gate (empty/blank exports are
refused) is covered by ``test_postprocess_artifacts.py`` (six states) - do not
re-add it here, do not delete it there.

Run: python tests/test_contours_wiring.py
"""
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe.config import SimulationConfig
from cfdautopipe.service.solve import _export_contours


class _ContourObj:
    def __init__(self):
        self.field = None
        self.surfaces_list = None
        self.filled = None
        self.displayed = 0

    def display(self):
        self.displayed += 1


class _ContourNS:
    def __init__(self):
        self.created = []

    def delete(self, name):
        pass

    def create(self, name):
        o = _ContourObj()
        self.created.append((name, o))
        return o


class _Picture:
    def __init__(self):
        self.saved = []
        self.x_resolution = None
        self.y_resolution = None

    def save_picture(self, file_name):
        self.saved.append(file_name)
        # write a REAL PNG >= the product gate threshold (single source:
        # tools.PNG_MIN_BYTES) - the artifact-completeness gate now demands it.
        Path(file_name).write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"0" * tools.PNG_MIN_BYTES)


class _Graphics:
    def __init__(self):
        self.contour = _ContourNS()
        self.picture = _Picture()


class _Sess:
    def __init__(self):
        self.settings = types.SimpleNamespace(
            results=types.SimpleNamespace(graphics=_Graphics()))


def test_export_contour_maps_field_and_saves():
    with tempfile.TemporaryDirectory() as td:
        png = Path(td) / "x.png"
        sess = _Sess()
        res = tools.export_contour(sess, str(png), "velocity", ["wall"])
        assert res["ok"] is True, res
        name, obj = sess.settings.results.graphics.contour.created[0]
        assert isinstance(obj.field, str) and obj.field  # field set
        assert obj.surfaces_list == ["wall"]
        assert obj.displayed == 1
        assert sess.settings.results.graphics.picture.saved == [str(png)]


def test_export_contours_respects_toggle_and_collects_files():
    cfg = SimulationConfig.from_dict({
        "name": "c", "results": {"contours": {
            "enabled": True, "fields": ["pressure"], "surfaces": ["wall"]}}})
    with tempfile.TemporaryDirectory() as td:
        sess = _Sess()
        files = []
        _export_contours(sess, cfg, Path(td), files)
        assert len(files) == 1 and files[0].endswith("_contour.png")
    # disabled -> no export
    cfg2 = SimulationConfig.from_dict({
        "name": "c", "results": {"contours": {"enabled": False}}})
    files2 = []
    _export_contours(_Sess(), cfg2, Path("."), files2)
    assert files2 == []


if __name__ == "__main__":
    test_export_contour_maps_field_and_saves()
    test_export_contours_respects_toggle_and_collects_files()
    print("all contours-wiring tests passed")
