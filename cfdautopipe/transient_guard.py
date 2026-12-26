"""Transient time-stepping guard and resolved-config snapshot builder.

Why this module exists (measured in this repository): in Fluent transient
mode ``tui.solve.iterate(n)`` performs ``n`` inner iterations inside the
CURRENT time step.  It does not advance physical time.  Real time stepping is
``tui.solve.dual_time_iterate(time_steps, n)`` (exposed as
``tools.iterate(sess, n_inner, time_steps=N)``).  A run whose saved data stayed
at flow-time 0 / time-step 0 had therefore never been advanced, even though
``iterate()`` returned success.

The module is import-safe without Fluent and has no solver side effects:

* :func:`preflight_iterate` - fail-closed intent gate.  A transient session
  cannot be advanced by ``iterate(n)`` (``time_steps=None``); callers must pass
  ``time_steps=N`` or explicitly opt into inner-only iterations.
* :func:`check_clock_advance` - pure verification of the parsed
  ``Flow time = ..., time step = ...`` clock.  Starting from zero is allowed,
  but after advancing the clock must move.
* :class:`TransientStepGuard` - stateful wrapper that records every batch
  (requested steps, inner iterations, clock before/after, warnings/errors).
* :func:`build_resolved_config_snapshot` /
  :func:`write_resolved_config_snapshot` - JSON snapshot of the fully resolved
  :class:`~cfdautopipe.config.SimulationConfig`, solver read-back dict, input
  file hashes, software versions and timestamp.

Only the standard library is required.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import sys
import tempfile
import threading
import weakref
from dataclasses import fields, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

RESOLVED_CONFIG_SCHEMA = "cfdautopipe.resolved_config.v1"
GUARD_SNAPSHOT_SCHEMA = "cfdautopipe.transient_guard.v1"

TRANSIENT = "transient"
STEADY = "steady"
_UNSTEADY_PREFIXES = ("transient", "unsteady")
_INTENTS = ("auto", "advance_time", "inner_only")


class TransientGuardError(RuntimeError):
    """Raised when a guarded solver call violates the transient contract."""

    def __init__(self, code: str, message: str, details: Optional[Mapping[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details = dict(details or {})


# ---------------------------------------------------------------------------
# Time-model resolution and preflight
# ---------------------------------------------------------------------------
def _unwrap_value(value: Any) -> Any:
    """Unwrap a PyFluent ``{option: ..., value: ...}`` mapping if present."""
    if isinstance(value, Mapping):
        if "value" in value and set(value) <= {"option", "value"}:
            return _unwrap_value(value.get("value"))
        return value.get("value") if "value" in value and "option" in value else value
    return value


def normalize_time_model(value: Any) -> Optional[str]:
    """Map config/Fluent spellings to ``transient`` / ``steady`` (or None)."""
    value = _unwrap_value(value)
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text == STEADY:
        return STEADY
    if any(text.startswith(prefix) for prefix in _UNSTEADY_PREFIXES):
        return TRANSIENT
    return None


def _read_solver_state(container: Any) -> Any:
    if container is None:
        return None
    get_state = getattr(container, "get_state", None)
    if callable(get_state):
        try:
            state = get_state()
        except Exception:  # noqa: BLE001 - unreadable state is "unknown"
            state = None
        if isinstance(state, Mapping) and state.get("time") is not None:
            return state.get("time")
    try:
        return getattr(container, "time", None)
    except Exception:  # noqa: BLE001
        return None


def resolve_time_model(target: Any) -> Optional[str]:
    """Read ``fluid.time`` from a config or the live solver time from a session.

    Returns ``"transient"``, ``"steady"`` or ``None`` when the object exposes
    neither (e.g. a minimal fake session in old unit tests).
    """
    if target is None:
        return None
    if isinstance(target, (str, bool, int, float)):
        return normalize_time_model(target)
    if isinstance(target, Mapping):
        fluid_map = target.get("fluid")
        if isinstance(fluid_map, Mapping):
            mapped = normalize_time_model(fluid_map.get("time"))
            if mapped is not None:
                return mapped
        mapped = normalize_time_model(target.get("time"))
        if mapped is not None:
            return mapped
    # Typed SimulationConfig (or any object with .fluid.time).
    fluid = getattr(target, "fluid", None)
    if fluid is not None:
        mapped = normalize_time_model(getattr(fluid, "time", None))
        if mapped is not None:
            return mapped
    # Live PyFluent session: tools.set_solver_time writes setup.general.solver.time,
    # while some wrappers expose settings.setup.general.solver.
    for path in (("setup", "general", "solver"),
                 ("settings", "setup", "general", "solver"),
                 ("solver",)):
        node: Any = target
        try:
            for name in path:
                node = getattr(node, name)
            mapped = normalize_time_model(_read_solver_state(node))
        except Exception:  # noqa: BLE001
            mapped = None
        if mapped is not None:
            return mapped
    return None


def _as_positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    if isinstance(value, str) and str(int(value)) != value.strip():
        return None
    return number


def preflight_iterate(target: Any = None, *, n: Any,
                      time_steps: Any = None,
                      intent: str = "auto",
                      fluid_time: Any = None) -> Dict[str, Any]:
    """Decide which Fluent solve call is allowed before it is made.

    ``intent``:
      * ``advance_time`` - the caller wants to advance physical time.  On a
        transient session ``time_steps=N>=1`` is mandatory and the call must
        use ``dual_time_iterate(N, n)``.  On a steady session this is a normal
        steady ``iterate(n)`` (time_steps is ignored with a warning).
      * ``inner_only`` - explicit request for inner iterations in the current
        time step.  Allowed on transient sessions, but it never counts as time
        advancement and carries an ``inner_only_no_time_advance`` warning.
      * ``auto`` - legacy-compatible: transient + ``time_steps=None`` is
        blocked (the original failure mode); steady/unknown sessions behave as
        before.
    """
    warnings: List[str] = []
    intent_norm = str(intent or "auto").strip().lower()
    if intent_norm not in _INTENTS:
        return {"ok": False, "code": "invalid_iterate_intent",
                "error": f"unknown intent {intent!r}; expected one of {list(_INTENTS)}",
                "mode": "blocked", "intent": intent_norm,
                "n_inner": None, "time_steps": None, "time_model": None,
                "requires_clock_check": False, "warnings": []}
    try:
        n_inner = int(n)
    except (TypeError, ValueError):
        n_inner = None
    if n_inner is None or n_inner <= 0:
        return {"ok": False, "code": "invalid_inner_iterations",
                "error": f"inner iterations must be a positive integer, got {n!r}",
                "mode": "blocked", "intent": intent_norm, "n_inner": n_inner,
                "time_steps": time_steps, "time_model": None,
                "requires_clock_check": False, "warnings": []}
    if time_steps is not None:
        steps = _as_positive_int(time_steps)
        if steps is None or steps < 1:
            return {"ok": False, "code": "invalid_time_steps",
                    "error": (f"time_steps must be a positive integer >= 1, got "
                              f"{time_steps!r}; None means inner-only iteration and "
                              "must never be used to advance transient time"),
                    "mode": "blocked", "intent": intent_norm, "n_inner": n_inner,
                    "time_steps": None, "time_model": None,
                    "requires_clock_check": False, "warnings": []}
        time_steps = steps
    model = normalize_time_model(fluid_time)
    if model is None:
        model = resolve_time_model(target)
    base = {"ok": True, "code": "", "error": "", "mode": "",
            "intent": intent_norm, "n_inner": n_inner, "time_steps": time_steps,
            "time_model": model, "requires_clock_check": False,
            "warnings": warnings}

    if intent_norm == "inner_only":
        if model == TRANSIENT:
            if time_steps is not None:
                return dict(base, ok=False, code="inner_only_with_time_steps",
                            error=("intent='inner_only' conflicts with time_steps="
                                   f"{time_steps}; omit time_steps for inner-only "
                                   "or use intent='advance_time' to step time"),
                            mode="blocked")
            warnings.append("inner_only_no_time_advance")
            return dict(base, mode="inner_only")
        if time_steps is not None and model == STEADY:
            return dict(base, ok=False, code="inner_only_with_time_steps",
                        error="steady intent='inner_only' must not pass time_steps",
                        mode="blocked")
        return dict(base, mode="steady_iterate")

    if model == TRANSIENT:
        if time_steps is None:
            return dict(
                base, ok=False, code="transient_time_steps_required",
                mode="blocked",
                error=("fluid.time is transient: iterate(n) without time_steps only "
                       "runs inner iterations in the current time step and does NOT "
                       "advance flow-time/time-step. Pass time_steps=N to use "
                       "dual_time_iterate(N, n), or pass intent='inner_only' "
                       "explicitly if inner-only iteration is really intended."))
        return dict(base, mode="transient_time_steps",
                    requires_clock_check=True)

    if model == STEADY:
        if time_steps is not None:
            warnings.append("steady_time_steps_ignored")
        return dict(base, mode="steady_iterate")

    # Unknown time model (minimal fake session / unreadable solver state).
    if time_steps is not None:
        return dict(base, mode="transient_time_steps",
                    requires_clock_check=False,
                    warnings=warnings + ["time_model_unknown"])
    if intent_norm == "advance_time":
        return dict(
            base, ok=False, code="time_steps_required_for_advance",
            mode="blocked",
            error=("cannot verify that fluid.time is steady and time_steps is "
                   "None: advancing time requires time_steps=N>=1 "
                   "(dual_time_iterate(N, n))"))
    warnings.append("time_model_unknown")
    return dict(base, mode="steady_iterate")


# ---------------------------------------------------------------------------
# Clock parsing / advance assertion
# ---------------------------------------------------------------------------
def _finite_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clock_int(value: Any) -> Optional[int]:
    number = _finite_float(value)
    if number is None or not number.is_integer():
        return None
    return int(number)


def normalize_clock(clock: Any) -> Optional[Dict[str, Any]]:
    """Return ``{flow_time_s, time_step}`` when both fields are valid."""
    if not isinstance(clock, Mapping):
        return None
    flow_time = _finite_float(clock.get("flow_time_s"))
    step = _clock_int(clock.get("time_step"))
    if flow_time is None or step is None:
        return None
    return {"flow_time_s": flow_time, "time_step": step}


def clock_from_iteration_result(result: Any) -> Optional[Dict[str, Any]]:
    """Extract the solver clock from a ``tools.iterate``-style result dict."""
    if not isinstance(result, Mapping):
        return None
    data = result.get("data") if isinstance(result.get("data"), Mapping) else result
    return normalize_clock(data)


def check_clock_advance(before: Any, after: Any, *,
                        expected_steps: int = 1) -> Dict[str, Any]:
    """Assert flow-time/time-step moved forward after advancing time.

    ``before=None`` means no previous clock is known: starting from zero is
    allowed, so the check then requires a positive post-step flow time and
    ``time_step >= expected_steps`` (a frozen 0/0 is rejected).  With a
    baseline both values must strictly increase and the step index must
    advance by at least ``expected_steps``.
    """
    expected = _as_positive_int(expected_steps)
    if expected is None or expected < 1:
        return {"ok": False, "code": "invalid_expected_steps",
                "error": f"expected_steps must be >= 1, got {expected_steps!r}"}
    before_n = normalize_clock(before)
    after_n = normalize_clock(after)
    if after_n is None:
        return {"ok": False, "code": "transient_clock_unavailable",
                "error": ("solver transcript did not report a usable 'Flow time = ..., "
                          "time step = ...' clock; cannot prove time advanced"),
                "before": before_n, "after": after_n,
                "expected_steps": expected, "baseline_used": None}
    if before_n is None:
        if after_n["flow_time_s"] <= 0.0 or after_n["time_step"] < expected:
            return {"ok": False, "code": "transient_clock_not_advanced",
                    "error": (f"after advancing {expected} time step(s), solver clock is "
                              f"flow_time_s={after_n['flow_time_s']!r}, "
                              f"time_step={after_n['time_step']}; expected "
                              f"flow_time_s>0 and time_step>={expected} (starting at "
                              "0 is allowed, staying at 0 is not)"),
                    "before": None, "after": after_n,
                    "expected_steps": expected, "baseline_used": "assumed_zero"}
        return {"ok": True, "code": "", "error": "",
                "before": {"flow_time_s": 0.0, "time_step": 0},
                "after": after_n,
                "delta_flow_time_s": after_n["flow_time_s"],
                "delta_time_step": after_n["time_step"],
                "expected_steps": expected, "baseline_used": "assumed_zero"}
    delta_time = after_n["flow_time_s"] - before_n["flow_time_s"]
    delta_step = after_n["time_step"] - before_n["time_step"]
    if delta_time <= 0.0 or delta_step <= 0:
        return {"ok": False, "code": "transient_clock_not_advanced",
                "error": (f"flow-time/time-step did not advance: before "
                          f"flow_time_s={before_n['flow_time_s']!r}, "
                          f"time_step={before_n['time_step']} -> after "
                          f"flow_time_s={after_n['flow_time_s']!r}, "
                          f"time_step={after_n['time_step']} (delta_flow_time_s="
                          f"{delta_time!r}, delta_time_step={delta_step})"),
                "before": before_n, "after": after_n,
                "delta_flow_time_s": delta_time,
                "delta_time_step": delta_step,
                "expected_steps": expected, "baseline_used": "previous"}
    if delta_step < expected:
        return {"ok": False, "code": "transient_time_steps_incomplete",
                "error": (f"requested {expected} time step(s) but solver time_step only "
                          f"advanced by {delta_step}: {before_n['time_step']} -> "
                          f"{after_n['time_step']}"),
                "before": before_n, "after": after_n,
                "delta_flow_time_s": delta_time,
                "delta_time_step": delta_step,
                "expected_steps": expected, "baseline_used": "previous"}
    return {"ok": True, "code": "", "error": "",
            "before": before_n, "after": after_n,
            "delta_flow_time_s": delta_time,
            "delta_time_step": delta_step,
            "expected_steps": expected, "baseline_used": "previous"}


#: Last verified clock per live session (used by tools.iterate).
_SESSION_CLOCKS: "weakref.WeakKeyDictionary[Any, Dict[str, Any]]" = weakref.WeakKeyDictionary()
_SESSION_CLOCKS_LOCK = threading.Lock()


def _ledger_get(sess: Any) -> Optional[Dict[str, Any]]:
    if sess is None:
        return None
    try:
        with _SESSION_CLOCKS_LOCK:
            value = _SESSION_CLOCKS.get(sess)
        return dict(value) if isinstance(value, Mapping) else None
    except Exception:  # noqa: BLE001 - non-weakrefable session -> no tracking
        return None


def _ledger_set(sess: Any, clock: Optional[Dict[str, Any]]) -> bool:
    if sess is None or clock is None:
        return False
    try:
        with _SESSION_CLOCKS_LOCK:
            _SESSION_CLOCKS[sess] = dict(clock)
        return True
    except Exception:  # noqa: BLE001
        return False


def reset_session_clock(sess: Any) -> None:
    """Forget the ledger entry for ``sess`` (e.g. after loading a new case)."""
    if sess is None:
        return
    try:
        with _SESSION_CLOCKS_LOCK:
            _SESSION_CLOCKS.pop(sess, None)
    except Exception:  # noqa: BLE001
        pass


def validate_and_record_clock(sess: Any, after: Any, *,
                              requested_steps: int) -> Dict[str, Any]:
    """Validate ``after`` against the last clock seen for ``sess``.

    The ledger is updated only on success, so a stalled batch cannot silently
    become the new baseline.
    """
    before = _ledger_get(sess)
    outcome = check_clock_advance(before, after, expected_steps=requested_steps)
    if outcome.get("ok"):
        outcome["tracked"] = _ledger_set(sess, outcome.get("after"))
    return outcome


# ---------------------------------------------------------------------------
# Stateful guard
# ---------------------------------------------------------------------------
def _guard_failure(code: str, message: str, *,
                   data: Optional[Mapping[str, Any]] = None,
                   status: str = "error") -> Dict[str, Any]:
    return {"ok": False, "status": status, "code": str(code),
            "error": str(message), "data": dict(data or {})}


def _normalize_baseline(baseline: Any) -> Optional[Dict[str, Any]]:
    if baseline is None:
        return None
    if isinstance(baseline, Mapping):
        return normalize_clock(baseline)
    if isinstance(baseline, (tuple, list)) and len(baseline) == 2:
        return normalize_clock({"flow_time_s": baseline[0], "time_step": baseline[1]})
    return None


class TransientStepGuard:
    """Stateful transient stepping wrapper with per-batch audit records.

    ``step_fn`` (optional) has the signature
    ``step_fn(sess, n_inner, time_steps=..., stall_timeout=...)`` and must
    return a ``tools.iterate``-style dict.  By default ``tools.iterate`` is
    used.  ``baseline`` may be ``{"flow_time_s": ..., "time_step": ...}`` or
    ``(flow_time_s, time_step)`` for a restart; with no baseline the first
    batch is checked as "started from zero" and later batches against the
    previous verified clock.
    """

    def __init__(self, sess: Any = None, *, fluid_time: Any = None,
                 baseline: Any = None,
                 step_fn: Optional[Callable[..., Dict[str, Any]]] = None,
                 stall_timeout: Optional[float] = None,
                 reset_ledger: bool = False) -> None:
        self.sess = sess
        self.fluid_time = fluid_time
        self._step_fn = step_fn
        self._stall_timeout = stall_timeout
        self.records: List[Dict[str, Any]] = []
        if reset_ledger:
            reset_session_clock(sess)
        self.last_clock = _normalize_baseline(baseline)
        if self.last_clock is None:
            self.last_clock = _ledger_get(sess)

    def _record(self, **row: Any) -> None:
        payload = {"seq": len(self.records) + 1}
        payload.update(row)
        self.records.append(_jsonable(payload))

    def _invoke(self, n_inner: int, time_steps: Optional[int]) -> Dict[str, Any]:
        if self._step_fn is not None:
            return self._step_fn(self.sess, int(n_inner), time_steps=time_steps,
                                 stall_timeout=self._stall_timeout)
        from cfdautopipe import tools

        return tools.iterate(self.sess, int(n_inner),
                             stall_timeout=self._stall_timeout,
                             time_steps=time_steps)

    def advance(self, n_inner: int, time_steps: Optional[int] = None) -> Dict[str, Any]:
        """Advance transient time by ``time_steps`` steps (inner iterations each)."""
        pre = preflight_iterate(self.sess, n=n_inner, time_steps=time_steps,
                                intent="advance_time", fluid_time=self.fluid_time)
        if not pre.get("ok"):
            self._record(action="advance", ok=False, code=pre.get("code"),
                         error=pre.get("error"), n_inner=pre.get("n_inner"),
                         requested_time_steps=pre.get("time_steps"),
                         warnings=list(pre.get("warnings") or []))
            return _guard_failure(pre.get("code") or "transient_preflight_failed",
                                  pre.get("error") or "transient preflight failed",
                                  data={"guard": pre})
        if pre.get("mode") == "steady_iterate":
            result = self._invoke(int(n_inner), None)
            ok = bool(isinstance(result, Mapping) and result.get("ok"))
            self._record(action="advance", ok=ok, mode="steady_iterate",
                         n_inner=int(n_inner), requested_time_steps=None,
                         time_model=pre.get("time_model"),
                         code=(None if ok else (result or {}).get("code")),
                         error=(None if ok else (result or {}).get("error")),
                         warnings=list(pre.get("warnings") or []))
            return result

        requested = int(pre["time_steps"])
        before = dict(self.last_clock) if self.last_clock else None
        result = self._invoke(int(n_inner), requested)
        if not isinstance(result, Mapping) or not result.get("ok"):
            code = (result.get("code") if isinstance(result, Mapping) else None) or "iterate_failed"
            error = (result.get("error") if isinstance(result, Mapping) else None) or "iterate failed"
            self._record(action="advance", ok=False, mode=pre.get("mode"),
                         n_inner=int(n_inner), requested_time_steps=requested,
                         time_model=pre.get("time_model"), code=code, error=error,
                         clock_before=before,
                         warnings=list(pre.get("warnings") or []))
            return result if isinstance(result, Dict) else _guard_failure(code, error)
        after = clock_from_iteration_result(result)
        check = check_clock_advance(before, after, expected_steps=requested)
        if not check.get("ok"):
            self._record(action="advance", ok=False, mode=pre.get("mode"),
                         n_inner=int(n_inner), requested_time_steps=requested,
                         time_model=pre.get("time_model"), code=check.get("code"),
                         error=check.get("error"), clock_before=before,
                         clock_after=after,
                         delta_flow_time_s=check.get("delta_flow_time_s"),
                         delta_time_step=check.get("delta_time_step"),
                         warnings=list(pre.get("warnings") or []))
            data = {"guard": check, "iterate": result,
                    "warnings": list(pre.get("warnings") or [])}
            return _guard_failure(check.get("code") or "transient_clock_not_advanced",
                                  check.get("error") or "transient time did not advance",
                                  data=data)
        self.last_clock = dict(check["after"])
        _ledger_set(self.sess, self.last_clock)
        self._record(action="advance", ok=True, mode=pre.get("mode"),
                     n_inner=int(n_inner), requested_time_steps=requested,
                     time_model=pre.get("time_model"), clock_before=before,
                     clock_after=self.last_clock,
                     delta_flow_time_s=check.get("delta_flow_time_s"),
                     delta_time_step=check.get("delta_time_step"),
                     warnings=list(pre.get("warnings") or []))
        return result

    def inner_only(self, n_inner: int) -> Dict[str, Any]:
        """Explicit inner-only iteration; audited as non-time-advancing."""
        pre = preflight_iterate(self.sess, n=n_inner, time_steps=None,
                                intent="inner_only", fluid_time=self.fluid_time)
        if not pre.get("ok"):
            self._record(action="inner_only", ok=False, code=pre.get("code"),
                         error=pre.get("error"), n_inner=pre.get("n_inner"))
            return _guard_failure(pre.get("code") or "transient_preflight_failed",
                                  pre.get("error") or "transient preflight failed",
                                  data={"guard": pre})
        before = dict(self.last_clock) if self.last_clock else None
        result = self._invoke(int(n_inner), None)
        after = clock_from_iteration_result(result)
        ok = bool(isinstance(result, Mapping) and result.get("ok"))
        warnings = list(pre.get("warnings") or [])
        self._record(action="inner_only", ok=ok, mode=pre.get("mode"),
                     n_inner=int(n_inner), requested_time_steps=None,
                     time_model=pre.get("time_model"), clock_before=before,
                     clock_after=after, warnings=warnings,
                     code=(None if ok else (result or {}).get("code")),
                     error=(None if ok else (result or {}).get("error")))
        if isinstance(result, Mapping):
            # Make the inner-only nature visible to the caller without
            # pretending that physical time advanced.
            data = result.get("data")
            if ok and isinstance(data, dict):
                data.setdefault("warnings", warnings)
                data.setdefault("time_advanced", False)
            return result
        return _guard_failure("iterate_failed", "iterate returned no result dict")

    def snapshot(self) -> Dict[str, Any]:
        """JSON-serialisable audit trail of every guarded call."""
        return {"schema": GUARD_SNAPSHOT_SCHEMA,
                "time_model": resolve_time_model(self.sess) or normalize_time_model(self.fluid_time),
                "last_clock": dict(self.last_clock) if self.last_clock else None,
                "records": list(self.records)}


# ---------------------------------------------------------------------------
# Resolved configuration snapshot
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> Any:
    """Recursively convert config/dataclass values into strict JSON values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return value.as_posix()
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_jsonable(item) for item in sorted(value, key=str)]
    if hasattr(value, "value") and not callable(getattr(value, "value")):
        return _jsonable(getattr(value, "value"))
    return str(value)


def sha256_file(path: Any) -> str:
    """SHA-256 hex digest of a regular file (streamed, no solver involved)."""
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _file_entries(files: Any) -> List[Dict[str, Any]]:
    if files is None:
        return []
    items: List[Tuple[Optional[str], Any]] = []
    if isinstance(files, Mapping):
        for label, spec in sorted(files.items(), key=lambda kv: str(kv[0])):
            items.append((str(label), spec))
    elif isinstance(files, (str, Path)):
        items.append((None, files))
    elif isinstance(files, Iterable):
        for spec in files:
            items.append((None, spec))
    else:
        items.append((None, files))
    entries: List[Dict[str, Any]] = []
    for label, spec in items:
        extra: Dict[str, Any] = {}
        if isinstance(spec, Mapping):
            raw_path = spec.get("path")
            extra = {str(k): v for k, v in spec.items() if k != "path"}
        else:
            raw_path = spec
        if raw_path is None or str(raw_path).strip() == "":
            continue
        path = Path(str(raw_path))
        entry: Dict[str, Any] = {
            "label": label,
            "path": _jsonable(raw_path),
            "exists": path.is_file(),
            "bytes": None,
            "sha256": None,
        }
        if path.is_file():
            try:
                entry["bytes"] = int(path.stat().st_size)
                entry["sha256"] = sha256_file(path)
            except OSError as exc:  # noqa: BLE001 - unreadable file stays visible
                entry["error"] = f"{type(exc).__name__}: {exc}"
        entry.update(_jsonable(extra))
        entries.append(entry)
    return entries


def default_timestamp() -> str:
    """UTC ISO-8601 timestamp with seconds precision."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _software_versions(extra: Any = None) -> Dict[str, Any]:
    try:
        from cfdautopipe import __version__ as package_version
    except Exception:  # noqa: BLE001
        package_version = "unknown"
    data: Dict[str, Any] = {
        "cfdautopipe": str(package_version),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
    }
    if isinstance(extra, Mapping):
        data.update({str(k): _jsonable(v) for k, v in extra.items()})
    return data


def build_resolved_config_snapshot(
        cfg: Any, *, readback: Optional[Mapping[str, Any]] = None,
        files: Any = None, software: Optional[Mapping[str, Any]] = None,
        timestamp: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Build a JSON-safe snapshot of the resolved config and run evidence.

    ``cfg`` may be a typed ``SimulationConfig`` (or any dataclass/mapping).
    ``readback`` is whatever the caller already read back from Fluent
    (boundary conditions, material properties, reference values,
    discretization, turbulence model, ...).  Missing read-back entries are not
    invented here.
    """
    if is_dataclass(cfg) and not isinstance(cfg, type):
        config_dict = _jsonable(cfg)
    elif isinstance(cfg, Mapping):
        config_dict = _jsonable(cfg)
    else:
        raise TypeError("cfg must be a SimulationConfig/dataclass or mapping")
    if readback is not None and not isinstance(readback, Mapping):
        raise TypeError("readback must be a mapping when provided")
    return {
        "schema": RESOLVED_CONFIG_SCHEMA,
        "created_at": str(timestamp) if timestamp is not None else default_timestamp(),
        "time_model": resolve_time_model(cfg),
        "software": _software_versions(software),
        "config": config_dict,
        "runtime_readback": _jsonable(readback) if readback is not None else {},
        "files": _file_entries(files),
        "metadata": _jsonable(metadata) if metadata is not None else {},
    }


def write_resolved_config_snapshot(
        path: Any, cfg: Any, *, readback: Optional[Mapping[str, Any]] = None,
        files: Any = None, software: Optional[Mapping[str, Any]] = None,
        timestamp: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None) -> str:
    """Atomically write :func:`build_resolved_config_snapshot` as UTF-8 JSON."""
    snapshot = build_resolved_config_snapshot(
        cfg, readback=readback, files=files, software=software,
        timestamp=timestamp, metadata=metadata)
    target = Path(str(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot, ensure_ascii=False, indent=2,
                      sort_keys=True, allow_nan=False) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".resolved_config_", suffix=".tmp",
                                     dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_name, str(target))
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return str(target)
