"""Tests for residual provenance / convergence marker (item 5).

Run: python tests/test_residual_source.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import report
from cfdautopipe.config import SimulationConfig
from cfdautopipe.tools import _capture_iterate, _detect_convergence, _parse_residuals

_LINES = [
    "iter  continuity  x-velocity  y-velocity  energy",
    "1  1.0e+00  1.0e+00  1.0e+00  1.0e+00",
    "2  5.0e-01  4.0e-01  3.0e-01  2.0e-01",
    "3  1.0e-06  1.0e-06  1.0e-06  1.0e-06",
    "Solution is converged",
]


class _Transcript:
    def __init__(self, lines):
        self._lines = lines
        self._cb = None

    def register_callback(self, cb):
        self._cb = cb
        return cb

    def start(self):
        for ln in self._lines:
            self._cb(ln)

    def stop(self):
        pass

    def unregister_callback(self, cb):
        pass


class _TuiSolve:
    def iterate(self, n):
        pass


class _Session:
    def __init__(self, lines, transcript_ok=True):
        self.tui = type("T", (), {"solve": _TuiSolve()})()
        if transcript_ok:
            self.transcript = _Transcript(lines)
        else:
            class _Boom:
                def __getattr__(self, name):
                    raise RuntimeError("no transcript")
            self.transcript = _Boom()


def test_parse_residuals():
    series = _parse_residuals(_LINES)
    assert set(series) == {"continuity", "x-velocity", "y-velocity", "energy"}
    assert series["continuity"] == [1.0, 0.5, 1.0e-6]
    assert series["energy"][-1] == 1.0e-6


def test_detect_convergence():
    assert _detect_convergence(_LINES) is True
    assert _detect_convergence(["iter  continuity", "1 1e0"]) is False


def test_capture_iterate_transcript_source():
    cap = _capture_iterate(_Session(_LINES), 3)
    assert cap["source"] == "transcript"
    assert cap["converged"] is True
    assert cap["residuals"]["continuity"][-1] == 1.0e-6


def test_capture_iterate_first_read_empty():
    """Captured but no series -> source empty, converged False (no marker)."""
    cap = _capture_iterate(_Session(["iter  continuity"]), 3)
    assert cap["source"] == ""
    assert cap["converged"] is False
    assert cap["residuals"] == {}


def test_capture_iterate_no_transcript():
    cap = _capture_iterate(_Session([], transcript_ok=False), 3)
    assert cap["source"] == ""
    assert cap["converged"] is None       # cannot tell -> 未检出


def _cfg(td, residual_tol=1e-5):
    return SimulationConfig.from_dict({
        "name": "case", "output_dir": td,
        "solve": {"convergence": {"residuals": residual_tol}}})


def test_report_renders_provenance_and_marker():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "case_residuals.json").write_text(
            json.dumps({"continuity": [1.0, 1.0e-6]}), encoding="utf-8")
        Path(td, "case_residuals.meta.json").write_text(
            json.dumps({"source": "transcript", "converged": True,
                        "first_read_empty": False}), encoding="utf-8")
        md = "\n".join(report._residual_section(_cfg(td)))
        assert "残差来源：transcript" in md
        assert "收敛标记：有" in md
        assert "| continuity |" in md


def test_report_renders_not_detected_marker():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "case_residuals.json").write_text(
            json.dumps({"continuity": [1.0, 1.0e-2]}), encoding="utf-8")
        Path(td, "case_residuals.meta.json").write_text(
            json.dumps({"source": "transcript", "converged": False,
                        "first_read_empty": False}), encoding="utf-8")
        md = "\n".join(report._residual_section(_cfg(td)))
        assert "收敛标记：无" in md


def test_report_warns_on_empty_first_read():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "case_residuals.meta.json").write_text(
            json.dumps({"source": "", "converged": False,
                        "first_read_empty": True}), encoding="utf-8")
        md = "\n".join(report._residual_section(_cfg(td)))
        assert "未采集（首读为空）" in md


def test_report_omits_when_no_data():
    with tempfile.TemporaryDirectory() as td:
        assert report._residual_section(_cfg(td)) == []


def test_write_residual_meta_helper():
    from cfdautopipe.service.solve import _write_residual_meta

    with tempfile.TemporaryDirectory() as td:
        path = _write_residual_meta(Path(td), "c", {
            "source": "transcript", "converged": True, "first_read_empty": False})
        assert path and Path(path).is_file()
        assert json.loads(Path(path).read_text())["source"] == "transcript"


def test_run_plan_writes_interrupted_meta_on_abort():
    """核对点: an abort after iteration begins must still leave provenance."""
    import cfdautopipe.service.solve as S
    from cfdautopipe import tools

    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "c", "output_dir": td, "case_file": "c.cas.h5",
            "solve": {"max_iterations": 10}})
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="unit-test", source="user_conversation")

        class _Transcript:
            @staticmethod
            def register_callback(_cb):
                return 1

            @staticmethod
            def start():
                pass

            @staticmethod
            def stop():
                pass

            @staticmethod
            def unregister_callback(_cb):
                pass

        class _Sess:
            transcript = _Transcript()

            def exit(self):
                pass

        orig_launch, orig_apply = S.launch_fluent, tools.apply_plan
        S.launch_fluent = lambda *a, **k: _Sess()

        def _abort(_sess, _plan, pause_event=None, on_step=None):
            if on_step:
                on_step({"tool": "iterate"}, {"ok": True})  # iteration began
            raise RuntimeError("aborted mid-run")

        tools.apply_plan = _abort
        try:
            rep = S.run_fluent_plan(cfg, approval=approval)
        finally:
            S.launch_fluent, tools.apply_plan = orig_launch, orig_apply
        assert rep["success"] is False
        meta = json.loads(Path(td, "c_residuals.meta.json").read_text())
        assert meta["interrupted"] is True
        assert meta["first_read_empty"] is True
        assert meta["source"] == ""


def test_report_renders_interrupted_meta():
    with tempfile.TemporaryDirectory() as td:
        Path(td, "case_residuals.meta.json").write_text(
            json.dumps({"source": "", "converged": None,
                        "first_read_empty": True, "interrupted": True}),
            encoding="utf-8")
        md = "\n".join(report._residual_section(_cfg(td)))
        assert "未采集（首读为空）" in md
        assert "收敛标记：未检出" in md


if __name__ == "__main__":
    test_parse_residuals()
    test_detect_convergence()
    test_capture_iterate_transcript_source()
    test_capture_iterate_first_read_empty()
    test_capture_iterate_no_transcript()
    test_report_renders_provenance_and_marker()
    test_report_renders_not_detected_marker()
    test_report_warns_on_empty_first_read()
    test_report_omits_when_no_data()
    test_write_residual_meta_helper()
    test_run_plan_writes_interrupted_meta_on_abort()
    test_report_renders_interrupted_meta()
    print("all residual-source tests passed")
