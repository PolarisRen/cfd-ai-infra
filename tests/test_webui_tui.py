"""The escape hatch: raw TUI commands run after the solve, each logged, first failure stops.

Why a tool and not "just put it in the YAML"
    A TUI block is a sequence with side effects. If command 3 of 5 fails, the operator must learn WHICH one,
    not get a generic failure - and the run must not continue as if it worked. Both are asserted here with
    fake sessions (no Fluent).

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_tui.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import tools
from cfdautopipe.config import SimulationConfig, normalize_config
from cfdautopipe.planner import default_plan


class FakeScheme:
    def __init__(self, fail_on=""):
        self.calls = []
        self.fail_on = fail_on

    def eval(self, expr):
        self.calls.append(expr)
        if self.fail_on and self.fail_on in expr:
            raise RuntimeError("scheme error")


class FakeSess:
    """No ``tui.execute``: exercises the Scheme channel pyfluent actually provides."""

    def __init__(self, fail_on=""):
        self.scheme = FakeScheme(fail_on)


class FakeSessWithExecute(FakeSess):
    def __init__(self, fail_on=""):
        super().__init__(fail_on)
        self.fail_on = fail_on
        self.tui = type("T", (), {"execute": self._exec})()

    def _exec(self, cmd):
        self.scheme.calls.append(cmd)
        if self.fail_on and self.fail_on in cmd:
            raise RuntimeError("tui error")


def test_planner_appends_tui_after_iterate():
    cfg = SimulationConfig.from_dict(normalize_config(
        {"name": "t", "solve": {"custom_tui": ["/solve/iterate 5"]}}))
    names = [s["tool"] for s in default_plan(cfg)]
    assert "tui" in names, names
    assert names.index("tui") > names.index("iterate"), names


def test_no_tui_step_without_commands():
    cfg = SimulationConfig.from_dict(normalize_config({"name": "t"}))
    assert "tui" not in [s["tool"] for s in default_plan(cfg)]


def test_commands_run_in_order_through_the_scheme_channel():
    sess = FakeSess()
    res = tools.tui(sess, ["/a", "/b"])
    assert res.get("ok") is True, res
    assert len(sess.scheme.calls) == 2
    assert "ti-menu-load-string" in sess.scheme.calls[0]


def test_the_tui_execute_channel_is_preferred_when_present():
    sess = FakeSessWithExecute()
    res = tools.tui(sess, ["/a"])
    assert res.get("ok") is True, res
    assert sess.scheme.calls == ["/a"], "应当走 tui.execute 而不是 scheme"


def test_first_failure_stops_and_names_the_command():
    sess = FakeSess(fail_on="/bad")
    res = tools.tui(sess, ["/ok", "/bad", "/never"])
    assert res.get("ok") is False, res
    text = str(res.get("message", "")) + str(res.get("next_hint", ""))
    assert "/bad" in text, text
    assert len(sess.scheme.calls) == 2, "失败之后不许继续执行"


def test_blank_lines_are_skipped():
    sess = FakeSess()
    res = tools.tui(sess, ["", "   ", "/a"])
    assert res.get("ok") is True and res["data"]["executed"] == 1, res
    assert len(sess.scheme.calls) == 1


def test_quotes_are_escaped_so_a_command_cannot_break_the_scheme_string():
    sess = FakeSess()
    tools.tui(sess, ['/define "quoted"'])
    assert '\\"' in sess.scheme.calls[0], sess.scheme.calls[0]   # \" 被转义，命令不能打断字符串


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all TUI checks passed ({len(fns)})")
