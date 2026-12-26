"""Run a simulation as a killable subprocess, and read what it produced from disk.

Why a subprocess instead of the in-process ``service.execute`` thread
    Two phase-3 requirements cannot both be met in-process:
      * a faithful terminal - the run's own ``<out>/<name>.log`` contains only logger lines (measured:
        61 lines, no Fluent iteration table); the iteration table goes to the process's stdout. Only a
        child process's stdout can be shown.
      * a precise hard stop - ``pause_event`` pauses BETWEEN steps (tools.py:1081) and cannot abort a
        running Fluent launch; an in-process kill would have to guess by process name, which can hit a
        Fluent the user launched elsewhere. A child's PID is exactly ours to kill.
    The single front door is preserved: ``python -m cfdautopipe.cli run <yaml>`` calls
    ``load_sim`` -> ``service.execute`` (cli.py:cmd_run), the same two functions the UI used before.

Nothing here writes to the workspace except the run directory it is given.
"""
from __future__ import annotations

import collections
import datetime
import json
import subprocess
import sys
import threading
from pathlib import Path

from cfdautopipe import procguard

from webui.projects import write_run_json

#: How many stdout lines are kept in memory. A long Fluent run prints a lot; the file keeps the rest.
MAX_LINES = 2000

#: Statuses a run can be in. "cancelled" is distinct from "failed" on purpose: a run the operator
#: stopped is not a broken pipeline, and telling them apart matters when reading a project later.
RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"


def build_command(yaml_path, *, python: str | None = None, auto_mesh: bool = True,
                  backend: str = "auto", approve: bool = False,
                  approved_by: str | None = None,
                  approval_ref: str | None = None,
                  approval_file: str | None = None) -> list:
    """The argv for one run. A list, never a shell string: paths with spaces must survive.

    Real execution is fail-closed: without ``approval_file`` or an explicit
    ``approve=True`` + ``approved_by`` the command carries no approval and the
    CLI refuses it (exit 2, no solver/run).  Callers must obtain user
    confirmation first; this function never invents an approver.
    """
    exe = python or sys.executable
    cmd = [exe, "-u", "-m", "cfdautopipe.cli", "run", str(yaml_path)]
    if auto_mesh:
        cmd.append("--auto-mesh")
    if backend and backend != "auto":
        cmd.extend(["--backend", str(backend)])
    file_arg = str(approval_file).strip() if approval_file else ""
    if file_arg:
        if approve or approved_by or approval_ref:
            raise ValueError(
                "approval_file cannot be combined with approve/approved_by/approval_ref")
        cmd.extend(["--approval-file", file_arg])
    elif approve:
        by = str(approved_by).strip() if approved_by is not None else ""
        if not by:
            raise ValueError("approve=True requires a non-empty approved_by")
        cmd.extend(["--approve", "--approved-by", by])
        ref = str(approval_ref).strip() if approval_ref is not None else ""
        if ref:
            cmd.extend(["--approval-ref", ref])
    elif approved_by or approval_ref:
        raise ValueError("approved_by/approval_ref require approve=True or approval_file")
    return cmd


class RunHandle:
    """One child process plus the cursors used to read its evidence exactly once."""

    def __init__(self, command, run_dir, out_dir, events_path=None, *, cwd=None):
        self.command = list(command)
        self.run_dir = Path(str(run_dir))
        self.out_dir = Path(str(out_dir)) if out_dir else None
        self.events_path = Path(str(events_path)) if events_path else None
        self.lines = collections.deque(maxlen=MAX_LINES)
        self.events = []
        self.status = RUNNING
        self.exit_code = None
        self.started = datetime.datetime.now().isoformat(timespec="seconds")
        self.finished = ""
        self._events_consumed = 0
        self._events_offset = 0
        self._lines_consumed = 0
        self._lock = threading.Lock()
        self._stop_requested = False
        self.proc = subprocess.Popen(
            self.command, cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            # The child must WRITE utf-8: on Windows a Python child defaults to the console code
            # page (GBK here), and decoding that as utf-8 turned every Chinese log line into
            # mojibake in the terminal pane - observed on a real run before this line existed.
            env=_child_env(),
            creationflags=_no_window_flag())
        self.pid = self.proc.pid
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        write_run_json(self.run_dir, status=RUNNING, pid=self.pid,
                       command=self.command, started=self.started,
                       out_dir=str(self.out_dir) if self.out_dir else "",
                       events=str(self.events_path) if self.events_path else "")

    def _read_stdout(self) -> None:
        try:
            for line in self.proc.stdout:  # type: ignore[union-attr]
                with self._lock:
                    self.lines.append(line.rstrip("\r\n"))
        except Exception:  # noqa: BLE001 - a closed pipe at exit is normal
            pass

    # -- polling -----------------------------------------------------------------
    def take_lines(self) -> list:
        with self._lock:
            new = list(self.lines)[self._lines_consumed:]
            self._lines_consumed = len(self.lines)
        return new

    def take_events(self) -> list:
        """New JSONL events since the last call; tolerant of a half-written trailing line."""
        if not self.events_path or not self.events_path.is_file():
            return []
        out = []
        try:
            with open(self.events_path, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self._events_offset)
                for raw in fh:
                    if not raw.endswith("\n"):
                        break                      # half-written: leave it for the next poll
                    self._events_offset += len(raw.encode("utf-8"))
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        rec = json.loads(raw)
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(rec, dict):
                        out.append(rec)
                        self.events.append(rec)
        except OSError:
            return []
        self._events_consumed += len(out)
        return out

    def step_names(self) -> list:
        """Ordered ``tool`` names from the events seen so far (the stepper's data)."""
        names = []
        for ev in self.events:
            if ev.get("event") == "step" and ev.get("tool"):
                names.append(str(ev["tool"]))
        return names

    # -- lifecycle ---------------------------------------------------------------
    def refresh(self) -> str:
        """Update status from the process state. Returns the status."""
        if self.status != RUNNING:
            return self.status
        rc = self.proc.poll()
        if rc is None:
            return self.status
        self.exit_code = int(rc)
        self.finished = datetime.datetime.now().isoformat(timespec="seconds")
        if self._stop_requested:
            self.status = CANCELLED
        elif rc == 0:
            self.status = DONE
        else:
            self.status = FAILED
        write_run_json(self.run_dir, status=self.status, pid=self.pid,
                       exit_code=self.exit_code, started=self.started,
                       finished=self.finished,
                       out_dir=str(self.out_dir) if self.out_dir else "",
                       command=self.command)
        return self.status

    def stop(self, grace: float = 5.0) -> str:
        """Terminate the child tree. Returns procguard's action word."""
        self._stop_requested = True
        try:
            action = procguard.terminate_tree(self.pid, grace=grace)
        except Exception:  # noqa: BLE001 - a stop must never raise at the UI
            action = "error"
        try:
            self.proc.wait(timeout=max(grace, 1.0) + 3)
        except Exception:  # noqa: BLE001
            pass
        self.refresh()
        if self.status == RUNNING:            # still alive: record the intent honestly
            self.status = CANCELLED
            write_run_json(self.run_dir, status=CANCELLED, pid=self.pid,
                           started=self.started, command=self.command)
        return action


def _child_env() -> dict:
    """Environment for the child: force UTF-8 on its stdout/stderr."""
    import os

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _no_window_flag() -> int:
    """Keep the child console hidden on Windows (no flashing window per run)."""
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def start_command(command, *, run_dir, out_dir=None, events_path=None, cwd=None) -> RunHandle:
    """Start an explicit argv. Tests use this with a fake script instead of the real CLI."""
    return RunHandle(command, run_dir, out_dir, events_path, cwd=cwd)


def start_yaml_run(yaml_path, *, run_dir, out_dir=None, events_path=None, cwd=None,
                   python=None, auto_mesh=True, backend="auto",
                   approve=False, approved_by=None, approval_ref=None,
                   approval_file=None) -> RunHandle:
    """Start one run through the CLI front door."""
    return RunHandle(build_command(yaml_path, python=python, auto_mesh=auto_mesh,
                                   backend=backend, approve=approve,
                                   approved_by=approved_by, approval_ref=approval_ref,
                                   approval_file=approval_file),
                     run_dir, out_dir, events_path, cwd=cwd)
