"""Cross-process guard for ANSYS/Fluent jobs.

WebUI runs a CLI child process and MCP can call service.execute from another
process; without a shared lock both can start Fluent and race for the license.
The lock is a small JSON file with an owner token. A dead PID is treated as
stale, so a crashed run does not brick the workspace.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

LOCK_ENV = "CFDAPIPE_FLUENT_LOCK"
_OWNER = None          # process-local reentrant owner
_GUARD = threading.Lock()


class BusyError(RuntimeError):
    """Another process owns the Fluent job slot."""


def lock_path() -> Path:
    raw = os.environ.get(LOCK_ENV)
    if raw:
        return Path(raw)
    # package root, NOT cwd: the WebUI run child has cwd=<run_dir>, while MCP
    # runs from the repo root. Both must resolve to the same lock file.
    root = Path(__file__).resolve().parent.parent / "projects" / ".runtime"
    return root / "fluent.lock"


def _pid_alive(pid: int) -> bool:
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _is_stale(path: Path) -> bool:
    data = _read(path)
    try:
        return not _pid_alive(int(data.get("pid")))
    except (TypeError, ValueError):
        return True


def fluent_processes() -> list:
    """PIDs of live Fluent processes (best effort; empty if psutil unavailable)."""
    try:
        import psutil

        out = []
        for p in psutil.process_iter(["pid", "name"]):
            name = str((p.info or {}).get("name") or "").lower()
            if name in ("fluent.exe", "fluent"):
                out.append(int(p.info["pid"]))
        return out
    except Exception:  # noqa: BLE001
        return []


@contextmanager
def acquire(label: str = "fluent") -> Iterator[dict]:
    """Acquire the process-shared job slot, reentrant within one process.

    service.execute may call mesh_loop in the same process; nested acquisition
    must not deadlock. Only the outermost exit removes the lock file.
    """
    global _OWNER
    with _GUARD:
        if _OWNER is not None:
            _OWNER["depth"] += 1
            _OWNER["nested"] += 1
            payload = dict(_OWNER)
        else:
            path = lock_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            token = uuid.uuid4().hex
            payload = {"pid": os.getpid(), "token": token, "label": label,
                       "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            for attempt in range(2):
                try:
                    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(payload, fh, ensure_ascii=False, indent=2)
                    break
                except FileExistsError:
                    if attempt == 0 and _is_stale(path):
                        try:
                            path.unlink()
                        except OSError:
                            pass
                        continue
                    other = _read(path)
                    raise BusyError(
                        f"已有 ANSYS/Fluent 任务在运行（pid={other.get('pid', '?')}, "
                        f"label={other.get('label', '?')}）；请稍后再试")
            _OWNER = {"token": token, "depth": 1, "nested": 0,
                      "pid": os.getpid(), "label": label}
            payload = dict(_OWNER)
    try:
        yield payload
    finally:
        with _GUARD:
            if _OWNER is None:
                return
            _OWNER["depth"] -= 1
            if _OWNER["depth"] <= 0:
                token = _OWNER.get("token")
                _OWNER = None
                current = _read(lock_path())
                if current.get("token") == token:
                    try:
                        lock_path().unlink()
                    except OSError:
                        pass
