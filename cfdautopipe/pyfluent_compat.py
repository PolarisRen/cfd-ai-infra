"""Compatibility shims for ``ansys-fluent-core``.

Two issues are worked around here (both local, no upstream changes):

* **Malformed idle-timeout launch command** - 0.42.1 emits
  ``-command="(set-session-idle-timeoutPLF+<n>)"`` (a stray ``PLF+`` literal
  instead of a space), which can abort launch. :func:`patch_idle_timeout`
  restores the correct ``(set-session-idle-timeout <n>)``.
* **Scratch files in the system temp dir** - :func:`project_temp_dir` redirects
  ``TMP``/``TEMP``/``TMPDIR`` to ``<root>/.tmp`` for the duration of the
  launch, so Fluent's server-info / transcript files stay in the project.

:func:`launch_fluent` wraps both around ``fl.launch_fluent``.
"""
from __future__ import annotations

import math
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

_patched = False
_silenced = False
_events_patched = False


def patch_event_info() -> bool:
    """Keep PyFluent's missing-value event parser from killing its thread.

    Fluent 2025 R1 emits event fields that are empty strings where PyFluent
    0.42.1 expects an int; ``EventsManager._process_streaming`` has no try/except
    around ``_construct_event_info``, so the listener thread dies with
    ``ValueError: invalid literal for int() with base 10: ''``. The workaround
    returns a tolerant event object for malformed events only; real numeric
    events keep the original behavior.
    """
    global _events_patched
    if _events_patched:
        return True
    try:
        from ansys.fluent.core.streaming_services.events_streaming import (
            EventsManager,
        )
    except Exception:  # noqa: BLE001
        return False
    original = EventsManager._construct_event_info

    class _TolerantEventInfo:
        error_code = 0
        message = ""

        def __init__(self, event) -> None:
            self.name = getattr(event, "name", "")

        def __getattr__(self, _name):
            return 0

    def _safe_construct(self, response, event):
        try:
            return original(self, response, event)
        except (ValueError, TypeError):
            return _TolerantEventInfo(event)

    try:
        EventsManager._construct_event_info = _safe_construct
        _events_patched = True
        return True
    except Exception:  # noqa: BLE001
        return False


def silence_exit_disconnect() -> None:
    """Install message-specific noise filters for known-benign PyFluent logs.

    Two benign messages are filtered (each on its own narrowly-named logger;
    we never lower a logger's level, so real diagnostics stay visible):

    * ``pyfluent.networking`` - the expected "disconnected / ended abnormally"
      logged at ERROR when a session is closed (``sess.exit()`` /
      ``cleanup_on_exit``). It does *not* mean the run failed; a real mid-run
      crash still surfaces through the step results / failure report.
    * ``pyfluent.object_model`` - "Failed to subscribe event ... isReadOnly",
      emitted when polling attributes PyFluent reports as read-only (see
      ``services/object_model.py:_get_cached_attr``). Other ``pyfluent.*``
      loggers (launcher/services/transcript) are left untouched: the launcher
      log is the only connect-failure clue, so no blanket silencing.
    """
    global _silenced
    if _silenced:
        return
    import logging

    class _Filter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            try:
                return ("disconnected / ended abnormally"
                        not in record.getMessage())
            except Exception:  # noqa: BLE001
                return True

    class _ReadOnlyFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            try:
                msg = record.getMessage()
                return not ("Failed to subscribe event" in msg
                            and "isReadOnly" in msg)
            except Exception:  # noqa: BLE001
                return True

    logging.getLogger("pyfluent.networking").addFilter(_Filter())
    logging.getLogger("pyfluent.object_model").addFilter(_ReadOnlyFilter())
    _silenced = True


def patch_idle_timeout() -> bool:
    """Fix the malformed ``set-session-idle-timeout`` launch command."""
    global _patched
    if _patched:
        return True
    try:
        from ansys.fluent.core.launcher import standalone_launcher as _sl
    except Exception:  # noqa: BLE001
        return False

    def _construct_timeout_arg(idle_timeout_seconds: int) -> str:
        minutes = math.ceil(idle_timeout_seconds / 60) + 1
        return f' -command="(set-session-idle-timeout {minutes})"'

    try:
        _sl.StandaloneLauncher._construct_timeout_arg = staticmethod(
            _construct_timeout_arg)
        _patched = True
        return True
    except Exception:  # noqa: BLE001
        return False


@contextmanager
def project_temp_dir(root: Optional[Any] = None) -> Iterator[Path]:
    """Point ``TMP``/``TEMP``/``TMPDIR`` at ``<root>/.tmp`` while active."""
    base = Path(root) if root else Path.cwd()
    tmp = base / ".tmp"
    try:
        tmp.mkdir(parents=True, exist_ok=True)
    except OSError:
        tmp = base
    old = {k: os.environ.get(k) for k in ("TMP", "TEMP", "TMPDIR")}
    for k in ("TMP", "TEMP", "TMPDIR"):
        os.environ[k] = str(tmp)
    try:
        yield tmp
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def clean_project_temp(root: Optional[Any] = None) -> None:
    """Best-effort removal of the project scratch dir contents."""
    import shutil

    tmp = (Path(root) if root else Path.cwd()) / ".tmp"
    if not tmp.is_dir():
        return
    for child in tmp.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink()
        except OSError:
            pass


def launch_fluent(fl_module: Any, root: Optional[Any] = None,
                  **kwargs: Any) -> Any:
    """``launch_fluent`` with the compat patches applied.

    ``fl_module`` may be the ``ansys.fluent.core`` module *or* the
    ``launch_fluent`` callable itself. ``root`` is the project root for the
    scratch ``.tmp`` dir (default: cwd). On launch failure the scratch dir is
    cleaned so failed attempts don't accumulate.

    Besides redirecting ``TMP``/``TEMP``, the Fluent process **working
    directory** is set to ``<root>/.tmp`` (via ``cwd=``) so its ``FM_*``
    working dirs and ``cadImport*/cortexerror/fluent-*-error`` logs land in the
    scratch dir instead of the project root.
    """
    try:
        from cfdautopipe.envprobe import ensure_awp_root

        ensure_awp_root()  # set AWP_ROOT<ver> when the env doesn't inherit it
    except Exception:  # noqa: BLE001
        pass
    patch_idle_timeout()
    patch_event_info()
    silence_exit_disconnect()
    fn = getattr(fl_module, "launch_fluent", fl_module)
    try:
        with project_temp_dir(root) as tmp:
            kwargs.setdefault("cwd", str(tmp))
            session = fn(**kwargs)
    except Exception:
        clean_project_temp(root)
        raise
    # register the session so a crash/close can still reclaim its process tree
    try:
        from cfdautopipe import procguard

        procguard.GUARD.track(session)
    except Exception:  # noqa: BLE001
        pass
    return session


#: Original wrapper captured at import time so tests/development can monkeypatch
#: ``pyfluent_compat.launch_fluent`` and still be recognized as an injected
#: launcher (usable without installing ``ansys-fluent-core``).
_ORIGINAL_LAUNCH_FLUENT = launch_fluent
