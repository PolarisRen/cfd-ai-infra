"""P1-1: _run_with_timeout must RETURN on time and reclaim spawned processes.

The old ``with ThreadPoolExecutor(...)`` waited in __exit__, so the timeout was
a no-op. Now: daemon worker + join(timeout); on timeout, kill only the NEW
descendants of this process (ownership diff, ppid-chain) -> no orphans.

Run: python tests/test_timeout_reclaim.py
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.mcp_server import _run_with_timeout  # noqa: E402
from cfdautopipe import procguard                     # noqa: E402


def test_1_returns_on_time_without_waiting_for_worker():
    spawned = []

    def fn():
        p = subprocess.Popen([sys.executable, "-c",
                              "import time; time.sleep(60)"])
        spawned.append(p)
        time.sleep(60)          # the worker itself blocks (abandoned on timeout)
        return {"ok": True}

    t0 = time.time()
    res = _run_with_timeout(fn, 1.5, "probe")
    elapsed = time.time() - t0
    assert res.get("status") == "timeout", res
    # real timeout: returned promptly, did NOT block ~60s in __exit__
    assert elapsed < 12, f"blocked for {elapsed:.1f}s"
    assert "ownership diff" in res["message"]


def test_2_spawned_child_is_reclaimed_no_orphan():
    spawned = []

    def fn():
        p = subprocess.Popen([sys.executable, "-c",
                              "import time; time.sleep(60)"])
        spawned.append(p)
        time.sleep(60)
        return {"ok": True}

    res = _run_with_timeout(fn, 1.5, "probe")
    assert res.get("status") == "timeout", res
    assert spawned, "spawned child missing"
    time.sleep(0.5)
    assert not procguard.pid_alive(spawned[0].pid), "orphan child not reclaimed"


def test_3_success_path_returns_value():
    res = _run_with_timeout(lambda: {"success": True, "x": 1}, 5, "fast")
    assert res == {"success": True, "x": 1}


def test_4_double_kill_is_idempotent():
    # killing already-dead pids must not raise (double-reclaim, no race)
    procguard.kill_tree([999999999])


# --- generic primitive: procguard.run_with_timeout (used by the COM scripts) ---

def test_5_primitive_on_timeout_receives_spawned_pids():
    spawned = []
    seen = []

    def fn():
        p = subprocess.Popen([sys.executable, "-c",
                              "import time; time.sleep(60)"])
        spawned.append(p)
        time.sleep(60)
        return {"ok": True}

    raised = False
    try:
        procguard.run_with_timeout(fn, 1.5, "probe",
                                   on_timeout=lambda pids: seen.extend(pids))
    except procguard.ProcTimeout:
        raised = True
    assert raised, "timeout must raise ProcTimeout"
    assert spawned and spawned[0].pid in seen, \
        "on_timeout must receive the SPAWNED pids (chain snapshot)"
    time.sleep(0.5)
    assert not procguard.pid_alive(spawned[0].pid), "orphan not reclaimed"


def test_6_primitive_success_returns_value():
    assert procguard.run_with_timeout(lambda: {"ok": 1}, 5, "fast") == {"ok": 1}


def test_7_primitive_reraises_worker_error():
    def boom():
        raise ValueError("x")

    try:
        procguard.run_with_timeout(boom, 5, "boom")
    except ValueError:
        pass
    else:
        raise AssertionError("worker exception must propagate")


if __name__ == "__main__":
    test_1_returns_on_time_without_waiting_for_worker()
    test_2_spawned_child_is_reclaimed_no_orphan()
    test_3_success_path_returns_value()
    test_4_double_kill_is_idempotent()
    test_5_primitive_on_timeout_receives_spawned_pids()
    test_6_primitive_success_returns_value()
    test_7_primitive_reraises_worker_error()
    print("all timeout-reclaim tests passed")
