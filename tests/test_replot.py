"""Replot (补图): re-export failed contours WITHOUT solving.

States:
  1. three conditions met -> replot runs, SOLVE NOT called, marker updated,
     contour_failures -> [];
  2. replot output bad -> P1/P2 gate blocks, contour_failures stays non-empty;
  3. no marker / data missing -> skip + trace (never claim a replot);
  4. completed case with EMPTY contour_failures -> untouched, no warning;
  5. replot failure leaves NO half-baked path in the marker (files unchanged);
  6. OLD marker (no contour_failures field) -> skip + trace "标记版本旧".

Run: python tests/test_replot.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.service.solve as S              # noqa: E402
from cfdautopipe.config import SimulationConfig    # noqa: E402


class _TuiFile:
    def read_case(self, *a, **k):
        pass

    def read_data(self, *a, **k):
        pass


class _Sess:
    def __init__(self):
        self.tui = type("T", (), {"file": _TuiFile()})()

    def exit(self):
        pass


def _case(td, name="c1"):
    d = Path(td) / name
    d.mkdir(parents=True, exist_ok=True)
    cfg = SimulationConfig.from_dict({"name": name, "output_dir": str(d),
                                      "results": {"contours": {
                                          "enabled": True,
                                          "fields": ["pressure"],
                                          "surfaces": ["wall"]}}})
    (d / f"{name}.cas.h5").write_text("x", encoding="utf-8")
    (d / f"{name}.dat.h5").write_text("x", encoding="utf-8")
    return cfg


def _prod(case):
    p = Path(case.output_dir) / "p.txt"
    p.write_text("x", encoding="utf-8")
    return str(p)


def _patched(export_fn):
    """Patch launch_fluent/_export_contours/execute/procguard for a replot run."""
    import cfdautopipe.procguard as pg
    orig = (S.launch_fluent, S._export_contours, S.execute, pg.GUARD.close)
    calls = {"execute": 0}
    S.launch_fluent = lambda *a, **k: _Sess()
    S._export_contours = export_fn
    S.execute = lambda *a, **k: calls.__setitem__("execute",
                                                  calls["execute"] + 1)
    pg.GUARD.close = lambda *a, **k: None
    return orig, calls


def _restore(orig):
    S.launch_fluent, S._export_contours, S.execute, pg_close = orig
    import cfdautopipe.procguard as pg
    pg.GUARD.close = pg_close


def test_1_replot_ok_no_solve():
    def export(sess, case, out_root, files):
        files.append("good.png")
        return []

    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        S.write_completion_marker(c, {"success": True, "diverged": False,
                                      "timeout": False, "errored": False,
                                      "converged": True, "files": [_prod(c)],
                                      "contour_failures": ["p: 空"]})
        orig, calls = _patched(export)
        try:
            rep = S.replot_case(c)
        finally:
            _restore(orig)
        m = json.loads(S.completion_marker_path(c).read_text(encoding="utf-8"))
    assert rep["success"] and calls["execute"] == 0
    assert m["contour_failures"] == []
    assert "good.png" in " ".join(m["files"])


def test_2_bad_image_stays_failed():
    def export(sess, case, out_root, files):
        return ["p: contour PNG not written or empty"]

    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        S.write_completion_marker(c, {"success": True, "diverged": False,
                                      "timeout": False, "errored": False,
                                      "converged": True, "files": [_prod(c)],
                                      "contour_failures": ["p: 空"]})
        orig, _calls = _patched(export)
        try:
            rep = S.replot_case(c)
        finally:
            _restore(orig)
        m = json.loads(S.completion_marker_path(c).read_text(encoding="utf-8"))
    assert rep["success"] and m["contour_failures"], m


def test_3_no_marker_or_data_skips():
    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        orig, _c = _patched(lambda *a: [])
        try:
            rep = S.replot_case(c)              # no marker at all
        finally:
            _restore(orig)
    assert rep["skipped"] and "无完成标记" in rep["message"]


def test_4_empty_failures_untouched():
    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        S.write_completion_marker(c, {"success": True, "diverged": False,
                                      "timeout": False, "errored": False,
                                      "converged": True, "files": [_prod(c)],
                                      "contour_failures": []})
        orig, _c = _patched(lambda *a: [])
        try:
            rep = S.replot_case(c)
        finally:
            _restore(orig)
    assert rep["skipped"] and "无缺图" in rep["message"]


def test_5_failure_leaves_no_halfbaked_path():
    def export(sess, case, out_root, files):
        files.append("halfbaked.png")          # produced then failed
        raise RuntimeError("render boom")

    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        S.write_completion_marker(c, {"success": True, "diverged": False,
                                      "timeout": False, "errored": False,
                                      "converged": True, "files": [_prod(c)],
                                      "contour_failures": ["p: 空"]})
        before = S.completion_marker_path(c).read_text(encoding="utf-8")
        orig, _c = _patched(export)
        try:
            rep = S.replot_case(c)
        finally:
            _restore(orig)
        after = S.completion_marker_path(c).read_text(encoding="utf-8")
    assert "replot failed" in rep["message"]
    assert "halfbaked" not in after and before == after


def test_6_old_marker_skips_with_trace():
    with tempfile.TemporaryDirectory() as td:
        c = _case(td)
        # OLD marker: no contour_failures field (still valid for completion)
        S.completion_marker_path(c).write_text(json.dumps({
            "success": True, "diverged": False, "timeout": False,
            "errored": False, "converged": True, "files": [_prod(c)]}),
            encoding="utf-8")
        orig, _c = _patched(lambda *a: [])
        try:
            rep = S.replot_case(c)
        finally:
            _restore(orig)
    assert rep["skipped"] and "标记版本旧" in rep["message"]


if __name__ == "__main__":
    test_1_replot_ok_no_solve()
    test_2_bad_image_stays_failed()
    test_3_no_marker_or_data_skips()
    test_4_empty_failures_untouched()
    test_5_failure_leaves_no_halfbaked_path()
    test_6_old_marker_skips_with_trace()
    print("all replot tests passed")
