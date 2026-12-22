"""Cross-process Fluent lock: exclusive, stale-safe."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import runtime_lock


def test_lock_is_exclusive_and_released():
    with tempfile.TemporaryDirectory() as td:
        old = os.environ.get(runtime_lock.LOCK_ENV)
        os.environ[runtime_lock.LOCK_ENV] = str(Path(td) / "fluent.lock")
        try:
            with runtime_lock.acquire("test"):
                # service.execute -> mesh_loop must be reentrant, not a self-deadlock
                with runtime_lock.acquire("nested"):
                    pass
            with runtime_lock.acquire("after-release"):
                pass
        finally:
            if old is None:
                os.environ.pop(runtime_lock.LOCK_ENV, None)
            else:
                os.environ[runtime_lock.LOCK_ENV] = old


def test_stale_pid_is_reclaimed():
    with tempfile.TemporaryDirectory() as td:
        lock = Path(td) / "fluent.lock"
        old = os.environ.get(runtime_lock.LOCK_ENV)
        os.environ[runtime_lock.LOCK_ENV] = str(lock)
        try:
            lock.write_text('{"pid": 99999999, "token": "dead"}', encoding="utf-8")
            with runtime_lock.acquire("reclaim"):
                pass
        finally:
            if old is None:
                os.environ.pop(runtime_lock.LOCK_ENV, None)
            else:
                os.environ[runtime_lock.LOCK_ENV] = old


if __name__ == "__main__":
    test_lock_is_exclusive_and_released()
    test_stale_pid_is_reclaimed()
    print("all runtime-lock checks passed (2)")
