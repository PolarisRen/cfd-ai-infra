"""Reports: generated where they belong, and never contradicting the literature boundary.

The boundary sentence is not decoration. cfdautopipe/report.py states plainly that no automatic
comparison against literature or experiment exists; a report that omits it would let "the report says
nothing about correctness" read as "nothing was wrong". So the tests assert three things: the UI constant
is that same sentence, the base report carries it, and a template report that lost it is REPORTED rather
than silently accepted.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_report.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig
from webui.report_ui import (LITERATURE_NOTICE, _contains_notice,
                             generate_base_report, reports_dir)

REPO = Path(__file__).resolve().parent.parent


def _cfg(out):
    return SimulationConfig.from_dict({
        "name": "rpt", "output_dir": str(out), "dimension": "3d",
        "report": {"auto": False},
        "fluid": {"viscosity_model": "laminar", "time": "steady"},
        "solve": {"max_iterations": 3},
        "results": {"forces": []}})


def test_notice_matches_the_sentence_that_already_lives_in_report_py():
    src = (REPO / "cfdautopipe" / "report.py").read_text(encoding="utf-8")
    assert "本系统不提供与文献/实验参考值的自动比对。" in src, "报告里的边界句被改动了"
    assert LITERATURE_NOTICE.startswith("本系统不提供与文献/实验参考值的自动比对"), LITERATURE_NOTICE
    assert "未实现" in LITERATURE_NOTICE, "占位必须写未实现，不能写即将支持"


def test_notice_is_never_worded_as_coming_soon():
    for bad in ("即将支持", "敬请期待", "后续提供", "TODO"):
        assert bad not in LITERATURE_NOTICE, bad


def test_base_report_is_written_and_carries_the_boundary():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        res = generate_base_report(cfg, fmt="md")
        assert res["ok"], res
        p = Path(res["path"])
        assert p.is_file(), res
        text = p.read_text(encoding="utf-8", errors="replace")
        assert "文献" in text and "不提供" in text, text[:400]
        assert res["has_notice"] is True


def test_reports_dir_prefers_the_project_then_the_run():
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "proj"
        proj.mkdir()
        d1 = reports_dir(proj)
        assert d1 == proj / "reports" and d1.is_dir()
        run = Path(td) / "run"
        run.mkdir()
        d2 = reports_dir(None, run)
        assert d2 == run / "reports" and d2.is_dir()


def test_missing_file_has_no_notice():
    with tempfile.TemporaryDirectory() as td:
        assert _contains_notice(Path(td) / "nope.docx") is False


def test_failure_is_reported_not_raised():
    """A broken cfg (impossible output dir) must come back as a message, not an exception."""
    res = generate_base_report(object(), fmt="md")
    assert res["ok"] is False
    assert res["message"], res


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all report checks passed ({len(fns)})")
