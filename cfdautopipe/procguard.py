"""Process-tree guarding so Fluent sessions never outlive the run.

Exit priority (see the design review):

1. **Session object alive** -> ask PyFluent to ``exit()`` normally. This is the
   only path that lets Fluent flush its own files, so it is always tried first.
2. **Session dead / unresponsive** -> hard-kill the whole process tree with
   ``psutil`` (``children(recursive=True)`` so solver/MPI children are covered).
3. **Platform** - on Windows ``terminate()`` *is* ``TerminateProcess`` (a hard
   kill), so the tree is stopped outright; the two-step ``SIGTERM -> SIGKILL``
   grace period is only used on POSIX.

Startup residue is only **listed** (:func:`scan_residue`), never auto-killed:
the user confirms.

PID reuse guard
---------------
``fluent_host_pid`` / ``cortex_pid`` are two independent trees, so both are
handled. Before any hard-kill we re-check the process identity captured when the
session was tracked (``create_time`` + ``name``); if it no longer matches, the
PID was reused by an unrelated process and we **log instead of killing**.

Verified against **ansys-fluent-core 0.42.1** (``session.py`` copies
``connection_properties`` from the Fluent connection; ``fluent_connection.py``
exposes ``fluent_host_pid`` / ``cortex_pid``). These attributes have changed
across minor releases - re-run ``tests/test_procguard.py`` after a PyFluent bump.
"""
from __future__ import annotations

import atexit
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("cfdautopipe.procguard")

#: substrings that identify Fluent-related processes in :func:`scan_residue`
FLUENT_NAMES: Tuple[str, ...] = (
    "fluent", "cortex", "fl_mpi", "fluent_mpi", "smpd", "hydra", "mpiexec",
)


def _psutil():
    try:
        import psutil

        return psutil
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    """True when ``psutil`` is importable (hard-kill fallback is usable)."""
    return _psutil() is not None


def pids_from_session(session: Any) -> List[int]:
    """All candidate PIDs from a PyFluent session (host + cortex trees)."""
    if session is None:
        return []
    out: List[int] = []
    try:
        props = getattr(session, "connection_properties", None)
        for attr in ("fluent_host_pid", "cortex_pid"):
            pid = getattr(props, attr, None)
            if pid:
                pid = int(pid)
                if pid not in out:
                    out.append(pid)
    except Exception:  # noqa: BLE001
        pass
    return out


def descendants(root_pid: int) -> set:
    """Live descendant PIDs of ``root_pid`` (ppid-chain reachable, recursive).

    Ownership is by the process tree, not a time window: callers diff this set
    to find what a call SPAWNED, so concurrent calls do not kill each other's
    children (P1-1 归属 diff). Empty without psutil (conservative: kill nothing).
    """
    ps = _psutil()
    if ps is None:
        return set()
    try:
        return {p.pid for p in
                ps.Process(int(root_pid)).children(recursive=True)}
    except Exception:  # noqa: BLE001
        return set()


def kill_tree(pids: Any) -> List[int]:
    """Hard-kill the given PIDs (terminate, then kill survivors). Returns killed."""
    ps = _psutil()
    if ps is None:
        return []
    procs = []
    for pid in list(pids or []):
        try:
            procs.append(ps.Process(int(pid)))
        except Exception:  # noqa: BLE001
            pass
    for p in procs:
        try:
            p.terminate()
        except Exception:  # noqa: BLE001
            pass
    try:
        ps.wait_procs(procs, timeout=5)
    except Exception:  # noqa: BLE001
        pass
    killed: List[int] = []
    for p in procs:
        try:
            if p.is_running():
                p.kill()
                killed.append(p.pid)
        except Exception:  # noqa: BLE001
            pass
    return killed


class ProcTimeout(Exception):
    """Raised by :func:`run_with_timeout` when the worker outlived the budget.

    Carries the ownership-diff evidence: ``new_pids`` (spawned descendants seen
    at the deadline) and ``killed`` (those actually reclaimed).
    """

    def __init__(self, label: str, timeout: float, new_pids: Any,
                 killed: Any) -> None:
        super().__init__(f"{label} timed out after {timeout:.0f}s")
        self.label = label
        self.timeout = timeout
        self.new_pids = set(new_pids or ())
        self.killed = list(killed or [])


def run_with_timeout(fn: Any, timeout: float, label: str,
                     on_timeout: Any = None) -> Any:
    """Run ``fn`` in a daemon thread; hard timeout with tree reclaim.

    On timeout: the NEW descendants of this process (ownership diff, ppid-chain
    reachable - P1-1) are handed to ``on_timeout(new_pids)`` BEFORE they are
    killed, so a caller can snapshot the process chain, then
    :func:`kill_tree` reclaims them and :class:`ProcTimeout` is raised. The
    worker thread is abandoned (daemon: never blocks interpreter exit). A worker
    exception is re-raised to the caller. Returns ``fn``'s value on success.

    Same single primitive used by the MCP timeout wrapper and the Word COM
    scripts (判例库双向复用).
    """
    import os
    import threading

    box: dict = {}

    def _work() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    root = os.getpid()
    before = descendants(root)
    th = threading.Thread(target=_work, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        new = descendants(root) - before
        if on_timeout is not None:
            try:
                on_timeout(new)
            except Exception:  # noqa: BLE001
                pass
        killed = kill_tree(new) if new else []
        raise ProcTimeout(label, timeout, new, killed)
    if "error" in box:
        raise box["error"]
    return box.get("value")


def pid_from_session(session: Any) -> Optional[int]:
    """Best-effort primary Fluent PID (first of :func:`pids_from_session`)."""
    pids = pids_from_session(session)
    return pids[0] if pids else None


def pid_alive(pid: Optional[int]) -> bool:
    """True when ``pid`` exists. Without psutil, assume alive (conservative)."""
    if not pid:
        return False
    ps = _psutil()
    if ps is None:
        return True
    try:
        return bool(ps.pid_exists(int(pid)))
    except Exception:  # noqa: BLE001
        return False


def proc_identity(pid: Optional[int]) -> Optional[Dict[str, Any]]:
    """Capture ``create_time`` + ``name`` so a reused PID can be detected."""
    ps = _psutil()
    if not pid or ps is None:
        return None
    try:
        proc = ps.Process(int(pid))
        with proc.oneshot():
            return {"pid": int(pid), "create_time": proc.create_time(),
                    "name": proc.name()}
    except Exception:  # noqa: BLE001
        return None


def _same_process(pid: int, expect: Dict[str, Any]) -> bool:
    """True when the live process at ``pid`` matches the captured identity."""
    current = proc_identity(pid)
    if current is None:
        return False
    want_ct = expect.get("create_time")
    if want_ct is not None and abs(current.get("create_time", 0.0) - want_ct) > 0.001:
        return False
    want_name = expect.get("name")
    if want_name and current.get("name") and want_name != current["name"]:
        return False
    return True


def api_exit(session: Any, timeout: float = 30.0) -> bool:
    """Call ``session.exit()`` in a daemon thread so a hang cannot block us."""
    if session is None:
        return False
    box: Dict[str, Any] = {}

    def _run() -> None:
        try:
            session.exit()
            box["ok"] = True
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    thread = threading.Thread(target=_run, name="procguard-exit", daemon=True)
    thread.start()
    thread.join(timeout)
    return bool(box.get("ok"))


def terminate_tree(pid: Optional[int], grace: float = 5.0,
                   expect: Optional[Dict[str, Any]] = None) -> str:
    """Stop ``pid`` and all descendants. Returns the action that was taken.

    When ``expect`` (a captured :func:`proc_identity`) no longer matches the
    live process, the PID has been reused: log and return ``"pid-reused"``
    *without* killing anything.
    """
    ps = _psutil()
    if not pid or ps is None:
        return "noop"
    try:
        root = ps.Process(int(pid))
    except Exception:  # noqa: BLE001
        return "already-gone"
    if expect is not None and not _same_process(int(pid), expect):
        logger.warning("procguard: pid %s looks reused (expected %s); not killing",
                       pid, expect)
        return "pid-reused"
    try:
        procs = root.children(recursive=True)
    except Exception:  # noqa: BLE001
        procs = []
    procs.append(root)
    for proc in procs:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    if os.name == "posix":
        _, alive = ps.wait_procs(procs, timeout=grace)
        for proc in alive:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        return "killed" if alive else "terminated"
    # Windows: terminate() is TerminateProcess (no grace to wait out); kill()
    # is the same hard stop, so just confirm nothing survived.
    _, alive = ps.wait_procs(procs, timeout=grace)
    for proc in alive:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    return "killed"


def tree_pids(pid: Optional[int]) -> List[int]:
    """All descendant PIDs of ``pid`` (diagnostics / live verification)."""
    ps = _psutil()
    if not pid or ps is None:
        return []
    try:
        return [p.pid for p in ps.Process(int(pid)).children(recursive=True)]
    except Exception:  # noqa: BLE001
        return []


def describe_session(session: Any) -> Dict[str, Any]:
    """Diagnostic: the candidate roots and the tree hanging off each one.

    Run this against a live session to confirm both the host and cortex roots
    cover the solver / MPI children before relying on the hard-kill fallback.
    """
    pids = pids_from_session(session)
    return {"roots": pids, "trees": {p: tree_pids(p) for p in pids}}


def close_session(session: Any, pids: Optional[List[int]] = None,
                  expects: Optional[Dict[int, Dict[str, Any]]] = None,
                  grace: float = 5.0, timeout: float = 30.0) -> Dict[str, Any]:
    """Reclaim a session: normal exit first, hard-kill the trees as fallback.

    ``pids`` defaults to both the host and cortex trees; ``expects`` maps each
    PID to its captured identity so a reused PID is never killed.

    Before the normal exit we snapshot the whole descendant tree: Fluent's MPI
    launchers (``mpiexec`` / ``hydra_pmi_proxy``) get reparented once the root
    exits, so a post-exit ``children()`` walk would miss them and leak orphans.
    """
    pids = list(pids) if pids is not None else pids_from_session(session)
    expects = expects or {}
    # snapshot descendants BEFORE exit (with identities, to survive PID reuse)
    descendants: List[Tuple[int, Dict[str, Any]]] = []
    seen: set = set(pids)
    for pid in pids:
        for child in tree_pids(pid):
            if child in seen:
                continue
            seen.add(child)
            ident = proc_identity(child)
            if ident is not None:
                descendants.append((child, ident))
    action = "noop"
    if not pids or any(pid_alive(p) for p in pids):
        if api_exit(session, timeout=timeout):
            action = "api-exit"
    for pid in pids:
        if pid_alive(pid):
            act = terminate_tree(pid, grace=grace, expect=expects.get(pid))
            if act != "noop":
                action = act
    # reclaim descendants that outlived the root (reparented MPI orphans)
    for pid, ident in descendants:
        if pid_alive(pid) and _same_process(pid, ident):
            terminate_tree(pid, grace=grace, expect=ident)
            action = "killed-descendant"
    return {"action": action, "pid": pids[0] if pids else None, "pids": pids}


class SessionGuard:
    """Tracks live Fluent sessions and reclaims them on exit."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._refs: List[Tuple[Any, str, List[int], Dict[int, Dict[str, Any]]]] = []
        self._atexit_registered = False

    def install_atexit(self) -> None:
        if not self._atexit_registered:
            atexit.register(self.close_all)
            self._atexit_registered = True

    def track(self, session: Any, label: str = "fluent") -> Any:
        """Remember ``session`` (weakly) + its PID identities for later reclaim."""
        if session is None:
            return session
        import weakref

        pids = pids_from_session(session)
        expects = {p: proc_identity(p) for p in pids}
        expects = {p: ident for p, ident in expects.items() if ident is not None}
        with self._lock:
            self._refs.append((weakref.ref(session), label, pids, expects))
        self.install_atexit()
        return session

    def release(self, session: Any, grace: float = 5.0) -> Dict[str, Any]:
        """Stop tracking ``session``; hard-kill its trees if still alive."""
        pids: List[int] = []
        expects: Dict[int, Dict[str, Any]] = {}
        with self._lock:
            kept = []
            for ref, label, ref_pids, ref_expects in self._refs:
                if ref() is session:
                    pids, expects = ref_pids, ref_expects
                else:
                    kept.append((ref, label, ref_pids, ref_expects))
            self._refs = kept
        if not pids:
            pids = pids_from_session(session)
        if any(pid_alive(p) for p in pids):
            return close_session(session, pids=pids, expects=expects, grace=grace)
        return {"action": "released", "pid": pids[0] if pids else None,
                "pids": pids}

    def close(self, session: Any, grace: float = 5.0,
              timeout: float = 30.0) -> Dict[str, Any]:
        """Reclaim a tracked session, snapshotting its tree BEFORE it exits.

        Prefer this over ``session.exit(); release(session)``: the snapshot must
        happen while the root is alive, otherwise reparented MPI children leak.
        """
        pids: List[int] = []
        expects: Dict[int, Dict[str, Any]] = {}
        with self._lock:
            kept = []
            for ref, label, ref_pids, ref_expects in self._refs:
                if ref() is session:
                    pids, expects = ref_pids, ref_expects
                else:
                    kept.append((ref, label, ref_pids, ref_expects))
            self._refs = kept
        return close_session(session, pids=pids or None, expects=expects,
                             grace=grace, timeout=timeout)

    def close_all(self, grace: float = 5.0, timeout: float = 30.0) -> List[Dict[str, Any]]:
        """Reclaim every tracked session (atexit / GUI close). Idempotent."""
        with self._lock:
            refs, self._refs = self._refs, []
        out: List[Dict[str, Any]] = []
        for ref, label, pids, expects in refs:
            session = ref()
            if session is None:
                continue
            if pids and not any(pid_alive(p) for p in pids):
                continue  # already exited normally
            res = close_session(session, pids=pids, expects=expects,
                                grace=grace, timeout=timeout)
            res["label"] = label
            out.append(res)
        return out


#: process-wide guard; every session launched through the compat wrapper lands here
GUARD = SessionGuard()


def scan_residue(names: Tuple[str, ...] = FLUENT_NAMES) -> List[Dict[str, Any]]:
    """List running Fluent-related processes (never kills them).

    Used for the startup sweep: the caller shows the list and asks the user
    whether to reclaim them - auto-killing would risk other users' sessions.
    """
    ps = _psutil()
    if ps is None:
        return []
    out: List[Dict[str, Any]] = []
    # ``cmdline`` is deliberately NOT requested: this function only reports pid/name/create_time, and
    # asking for the command line made the ITERATOR raise OSError [WinError 87] on a process whose
    # memory cannot be read - the exception happens inside process_iter(), before the loop body, so the
    # try/except below could never catch it. Measured on this machine: 128 processes deny cmdline access,
    # and the whole scan died on one of them.
    for proc in ps.process_iter(["pid", "name", "create_time"]):
        try:
            info = proc.info
            name = (info.get("name") or "").lower()
            if any(key in name for key in names):
                out.append({"pid": info.get("pid"), "name": info.get("name"),
                            "create_time": info.get("create_time")})
        except Exception:  # noqa: BLE001
            continue
    return out


def startup_notice() -> str:
    """A one-line warning about leftover Fluent processes (never kills them)."""
    rows = scan_residue()
    if not rows:
        return ""
    pids = ", ".join(str(r.get("pid")) for r in rows[:8])
    return (f"检测到 {len(rows)} 个疑似遗留 Fluent 进程（pid: {pids}）。"
            "本程序不会自动终止它们；如需清理，请用 `cfdautopipe orphans` "
            "查看后自行确认结束。")
