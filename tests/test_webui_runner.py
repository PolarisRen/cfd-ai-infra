"""Runner: one subprocess per run, killable, and its evidence read exactly once.

The fake child scripts below stand in for the real CLI so the interesting behaviour - line capture
order, JSONL cursors that neither duplicate nor lose a record, a status that distinguishes "cancelled"
from "failed", a hard stop that returns, argv that survives spaces - is asserted without Fluent.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_runner.py
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.projects import create_project, new_run_dir, read_run_json
from webui.runner import (CANCELLED, DONE, FAILED, MAX_LINES, build_command,
                          start_command, start_yaml_run)


def _fake(code: str) -> list:
    return [sys.executable, "-u", "-c", code]


def _wait_status(handle, want, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if handle.refresh() == want:
            return handle.status
        time.sleep(0.05)
    raise AssertionError(f"status never became {want!r}; last={handle.status!r} "
                         f"lines={list(handle.lines)[-5:]}")


def test_command_is_an_argv_list_with_auto_mesh():
    cmd = build_command("a b/c.yaml", python="py.exe", auto_mesh=True)
    assert cmd[0] == "py.exe" and "-u" in cmd
    assert cmd[-1] == "--auto-mesh", cmd
    assert "a b/c.yaml" in cmd, "含空格的路径必须是单个 argv 元素"
    assert not build_command("x.yaml", python="py.exe", auto_mesh=False)[-1] == "--auto-mesh"


def test_command_forwards_only_explicit_approval():
    cmd = build_command("x.yaml", python="py.exe", auto_mesh=False)
    assert not any(a in cmd for a in ("--approve", "--approved-by",
                                      "--approval-ref", "--approval-file")), cmd
    cmd2 = build_command("x.yaml", python="py.exe", auto_mesh=False,
                         approve=True, approved_by="alice", approval_ref="R-1")
    i = cmd2.index("--approve")
    assert cmd2[i + 1:i + 3] == ["--approved-by", "alice"], cmd2
    assert cmd2[i + 3:i + 5] == ["--approval-ref", "R-1"], cmd2
    cmd3 = build_command("x.yaml", python="py.exe", auto_mesh=False,
                         approval_file="a b/approval.json")
    assert cmd3[-2:] == ["--approval-file", "a b/approval.json"], cmd3
    for bad in ({"approve": True},
                {"approved_by": "alice"},
                {"approval_ref": "R-1"},
                {"approve": True, "approved_by": "alice",
                 "approval_file": "approval.json"}):
        try:
            build_command("x.yaml", **bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"incomplete/conflicting approval accepted: {bad}")


def test_start_yaml_run_without_approval_is_refused_by_cli():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_yaml_run(Path("examples") / "naca0012_platform.yaml",
                           run_dir=run, python=sys.executable, auto_mesh=False,
                           cwd=Path(__file__).resolve().parent.parent)
        _wait_status(h, FAILED, timeout=30)
        assert h.exit_code == 2, (h.exit_code, list(h.lines)[-5:])
        text = "\n".join(h.lines)
        assert "approval required" in text.lower() or "approval_required" in text, text


def test_stdout_lines_are_captured_in_order_and_once():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_command(_fake("print('one'); print('two'); print('three')"),
                          run_dir=run)
        _wait_status(h, DONE)
        lines = h.take_lines()
        assert lines[:3] == ["one", "two", "three"], lines
        assert h.take_lines() == [], "第二次取不能重复返回旧行"


def test_events_are_read_once_and_never_duplicated():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        ev = run / "r.events.jsonl"
        code = (
            "import json,pathlib,time\n"
            "p=pathlib.Path(r'%s')\n"
            "def w(d):\n"
            "    with open(p,'a',encoding='utf-8') as f: f.write(json.dumps(d)+chr(10))\n"
            "w({'event':'run_start','run_id':'x'})\n"
            "w({'event':'step','tool':'read_case','ok':True})\n"
            "w({'event':'step','tool':'iterate','ok':True})\n"
        ) % str(ev)
        h = start_command(_fake(code), run_dir=run, events_path=ev)
        _wait_status(h, DONE)
        first = h.take_events()
        assert [e.get("event") for e in first] == ["run_start", "step", "step"], first
        assert h.take_events() == [], "事件游标必须只前进"
        assert h.step_names() == ["read_case", "iterate"], h.step_names()


def test_half_written_event_line_is_left_for_the_next_poll():
    """A writer caught mid-line must neither crash the reader nor lose the record."""
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        ev = run / "r.events.jsonl"
        ev.write_text('{"event":"step","tool":"a","ok":true}\n{"event":"step","tool":"b"',
                      encoding="utf-8")
        h = start_command(_fake("pass"), run_dir=run, events_path=ev)
        _wait_status(h, DONE)
        got = h.take_events()
        assert len(got) == 1 and got[0]["tool"] == "a", got
        with open(ev, "a", encoding="utf-8") as fh:
            fh.write('}\n')
        got2 = h.take_events()
        assert len(got2) == 1 and got2[0]["tool"] == "b", got2


def test_nonzero_exit_is_failed_with_its_code():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_command(_fake("import sys; print('boom'); sys.exit(3)"), run_dir=run)
        _wait_status(h, FAILED)
        assert h.exit_code == 3, h.exit_code
        assert read_run_json(run)["status"] == FAILED


def test_stop_kills_a_sleeping_child_and_marks_it_cancelled():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_command(_fake("import time; print('started'); time.sleep(120)"), run_dir=run)
        time.sleep(0.8)                      # let it start and print
        t0 = time.time()
        action = h.stop(grace=2.0)
        elapsed = time.time() - t0
        assert elapsed < 15, f"停不下来：{elapsed:.1f}s"
        assert h.status == CANCELLED, (h.status, action)
        assert h.proc.poll() is not None, "子进程必须真的结束"
        assert read_run_json(run)["status"] == CANCELLED, read_run_json(run)
        assert any("started" in l for l in list(h.lines)), list(h.lines)


def test_cancelled_is_not_reported_as_failed():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_command(_fake("import time; time.sleep(60)"), run_dir=run)
        time.sleep(0.5)
        h.stop(grace=2.0)
        assert h.status == CANCELLED and h.status != FAILED


def test_line_buffer_is_bounded():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        code = "\n".join(f"print({i})" for i in range(MAX_LINES + 500))
        h = start_command(_fake(code), run_dir=run)
        _wait_status(h, DONE, timeout=40)
        assert len(h.lines) <= MAX_LINES, len(h.lines)


def test_paths_with_spaces_survive_the_argv():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        spaced = Path(td) / "a dir with spaces"
        spaced.mkdir()
        h = start_command(_fake(f"import pathlib; print(pathlib.Path(r'{spaced}').is_dir())"),
                          run_dir=run)
        _wait_status(h, DONE)
        assert "True" in " ".join(h.take_lines()), list(h.lines)


def test_start_yaml_run_writes_run_json_immediately():
    """A run directory must explain itself even if the process dies before printing anything."""
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_yaml_run(Path(td) / "nope.yaml", run_dir=run,
                           python=sys.executable)
        rec = read_run_json(run)
        assert rec.get("pid") == h.pid, rec
        assert rec.get("status") in ("running", "failed"), rec
        assert "cfdautopipe.cli" in " ".join(rec.get("command") or []), rec
        h.refresh()


def test_child_writes_utf8_so_the_terminal_is_not_mojibake():
    """A real run showed Chinese log lines as mojibake: the child wrote GBK, the reader decoded utf-8.
    The child environment now forces UTF-8, and this asserts a Chinese line survives the round trip."""
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        h = start_command(_fake("print('网格已生成 迭代 12')"), run_dir=run)
        _wait_status(h, DONE)
        joined = " ".join(h.take_lines())
        assert "网格已生成" in joined, repr(joined)
        assert "迭代" in joined, repr(joined)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all runner checks passed ({len(fns)})")
