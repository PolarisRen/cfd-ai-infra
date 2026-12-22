"""Tests for the Fluent process guardian (orphan prevention).

Run: python tests/test_procguard.py
"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import procguard as pg


def _spawn_sleeper():
    """A real child process we can terminate to exercise the tree logic."""
    proc = subprocess.Popen([sys.executable, "-c",
                             "import time; time.sleep(60)"])
    time.sleep(0.6)
    return proc


class _FakeSession:
    """A PyFluent look-alike that owns a real child process."""

    def __init__(self, pid: int, fail_exit: bool = False) -> None:
        self._pid = pid
        self._fail_exit = fail_exit
        props = type("P", (), {})()
        props.fluent_host_pid = pid
        props.cortex_pid = None
        self.connection_properties = props
        self.exited = False

    def exit(self) -> None:
        if self._fail_exit:
            raise RuntimeError("exit refused")
        import psutil

        try:
            pr = psutil.Process(self._pid)
            pr.terminate()
            pr.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        self.exited = True


def test_pid_from_session():
    sess = _FakeSession(4242)
    assert pg.pid_from_session(sess) == 4242
    assert pg.pid_from_session(None) is None
    assert pg.pid_from_session(object()) is None


def test_pid_alive():
    assert pg.pid_alive(None) is False
    assert pg.pid_alive(0) is False
    proc = _spawn_sleeper()
    try:
        assert pg.pid_alive(proc.pid) is True
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_terminate_tree_kills_child():
    proc = _spawn_sleeper()
    action = pg.terminate_tree(proc.pid)
    assert action in ("terminated", "killed")
    proc.wait(timeout=5)
    assert not pg.pid_alive(proc.pid)


def test_terminate_tree_already_gone():
    assert pg.terminate_tree(999999999) == "already-gone"


def test_pids_from_session_both_roots():
    class _S:
        connection_properties = type(
            "P", (), {"fluent_host_pid": 111, "cortex_pid": 222})()

    assert pg.pids_from_session(_S()) == [111, 222]
    assert pg.pid_from_session(_S()) == 111

    class _S2:
        connection_properties = type(
            "P", (), {"fluent_host_pid": 111, "cortex_pid": 111})()

    assert pg.pids_from_session(_S2()) == [111]   # deduped


def test_terminate_tree_refuses_reused_pid():
    """P2.1: a mismatched identity must NOT be killed."""
    proc = _spawn_sleeper()
    try:
        wrong = {"create_time": 1.0, "name": "totally-different"}
        assert pg.terminate_tree(proc.pid, expect=wrong) == "pid-reused"
        assert pg.pid_alive(proc.pid) is True     # left untouched
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_terminate_tree_accepts_matching_identity():
    proc = _spawn_sleeper()
    ident = pg.proc_identity(proc.pid)
    assert ident is not None
    action = pg.terminate_tree(proc.pid, expect=ident)
    assert action in ("terminated", "killed")
    proc.wait(timeout=5)
    assert not pg.pid_alive(proc.pid)


def test_release_and_close_all_idempotent():
    """P2.3: release/close_all are safe to call repeatedly."""
    proc = _spawn_sleeper()
    sess = _FakeSession(proc.pid, fail_exit=True)
    guard = pg.SessionGuard()
    guard.track(sess)
    assert guard.release(sess)["action"] in ("terminated", "killed")
    assert guard.release(sess)["action"] == "released"   # second call no-op
    proc.wait(timeout=5)
    assert guard.close_all() == []
    assert guard.close_all() == []                        # twice is fine


def test_close_session_api_exit_first():
    proc = _spawn_sleeper()
    sess = _FakeSession(proc.pid)
    res = pg.close_session(sess)
    assert res["action"] == "api-exit" and sess.exited is True
    proc.wait(timeout=5)


def test_close_session_hard_kill_fallback():
    proc = _spawn_sleeper()
    sess = _FakeSession(proc.pid, fail_exit=True)
    res = pg.close_session(sess)
    assert res["action"] in ("terminated", "killed")
    proc.wait(timeout=5)
    assert not pg.pid_alive(proc.pid)


def test_guard_release_kills_leftover():
    proc = _spawn_sleeper()
    sess = _FakeSession(proc.pid, fail_exit=True)
    guard = pg.SessionGuard()
    guard.track(sess)
    res = guard.release(sess)
    assert res["action"] in ("terminated", "killed")
    proc.wait(timeout=5)
    assert not pg.pid_alive(proc.pid)


def test_guard_close_all():
    proc = _spawn_sleeper()
    sess = _FakeSession(proc.pid, fail_exit=True)
    guard = pg.SessionGuard()
    guard.track(sess)
    out = guard.close_all()
    assert any(r.get("pid") == proc.pid for r in out)
    proc.wait(timeout=5)
    assert not pg.pid_alive(proc.pid)
    # a dead session is skipped, not re-processed
    assert guard.close_all() == []


def test_tree_pids_covers_grandchildren():
    """P2.2: recursive children must reach a grandchild (solver-like)."""
    parent = subprocess.Popen([
        sys.executable, "-c",
        "import subprocess,sys,time;"
        "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        "time.sleep(60)"])
    try:
        time.sleep(1.2)
        tree = pg.tree_pids(parent.pid)
        assert len(tree) >= 1, "grandchild not found in the process tree"
    finally:
        pg.terminate_tree(parent.pid)
        parent.wait(timeout=5)


def test_describe_session():
    proc = _spawn_sleeper()
    try:
        info = pg.describe_session(_FakeSession(proc.pid))
        assert info["roots"] == [proc.pid]
        assert proc.pid in info["trees"]
    finally:
        proc.terminate()
        proc.wait(timeout=5)


class _ReparentSession:
    """exit() kills only the root; the child is reparented (orphaned)."""

    def __init__(self, pid: int) -> None:
        self._pid = pid
        props = type("P", (), {})()
        props.fluent_host_pid = pid
        props.cortex_pid = None
        self.connection_properties = props

    def exit(self) -> None:
        import psutil

        try:
            psutil.Process(self._pid).terminate()
        except Exception:  # noqa: BLE001
            pass


def test_close_session_reclaims_reparented_children():
    """Fluent's MPI launchers get reparented on exit; the pre-exit snapshot
    must still reclaim them (regression: they used to leak as orphans)."""
    root = subprocess.Popen([
        sys.executable, "-c",
        "import subprocess,sys,time;"
        "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
        "time.sleep(60)"])
    try:
        time.sleep(1.5)
        kids = pg.tree_pids(root.pid)
        assert kids, "expected a child process to leak-test against"
        pg.close_session(_ReparentSession(root.pid))
        time.sleep(1.0)
        assert not pg.pid_alive(root.pid)
        for k in kids:
            assert not pg.pid_alive(k), f"reparented child {k} leaked"
    finally:
        pg.terminate_tree(root.pid)
        try:
            root.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass


def test_scan_residue_is_list():
    rows = pg.scan_residue()
    assert isinstance(rows, list)
    for r in rows:
        assert {"pid", "name"} <= set(r)


if __name__ == "__main__":
    test_pid_from_session()
    test_pid_alive()
    test_terminate_tree_kills_child()
    test_terminate_tree_already_gone()
    test_pids_from_session_both_roots()
    test_terminate_tree_refuses_reused_pid()
    test_terminate_tree_accepts_matching_identity()
    test_close_session_api_exit_first()
    test_close_session_hard_kill_fallback()
    test_guard_release_kills_leftover()
    test_guard_close_all()
    test_release_and_close_all_idempotent()
    test_tree_pids_covers_grandchildren()
    test_describe_session()
    test_close_session_reclaims_reparented_children()
    test_scan_residue_is_list()
    print("all procguard tests passed")
