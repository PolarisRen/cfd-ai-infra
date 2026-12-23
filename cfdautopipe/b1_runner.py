"""B1 managed runner for existing-mesh → Fluent smoke trials (offline-testable).

This module wires the semantic operations from
``cfdautopipe.b1_solver_adapter.build_adapter_plan`` to a managed PyFluent
backend.  It is STRICTLY bounded to the approved B1 smoke envelope:

    mode solver, hidden no_gui, double precision, 4 processes,
    <= 5 iterations, wall-clock <= 300 s, no early convergence stop,
    no automatic continuation / retry, refuse existing outputs.

Real Fluent is launched ONLY by ``PyFluentBackend.launch`` when the real
caller invokes ``run_b1_trial``.  Importing this module never launches
Fluent.  Unit/offline validation uses the injectable backend/lock/resources
hooks (see ``scripts/verify_b1_runner_offline.py``).

Evidence truthfulness: results/snapshot fields are populated from the backend
readbacks and actual files.  Missing/failed reads raise explicit failures;
unsupported Fluent APIs raise ``BackendUnsupportedAPI`` instead of skipping.
A smoke completion is labelled ``OK_B1_SMOKE_PATH_DIAGNOSTIC_ONLY`` and is
never a convergence/validation claim.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe import b1_solver_adapter as A
from cfdautopipe.paths import centralized_data_root

B1_SCHEMA_VERSION = "b1.runner.v0"

STATUS_OK = "OK_B1_SMOKE_PATH_DIAGNOSTIC_ONLY"
STATUS_REFUSED_EXISTING_OUTPUT = "REFUSED_EXISTING_OUTPUT"
STATUS_OUTPUT_POLICY = "REFUSED_OUTPUT_POLICY"
STATUS_INVALID_PLAN = "INVALID_PLAN"
STATUS_BUDGET_POLICY = "REFUSED_BUDGET_POLICY_VIOLATION"
STATUS_LOCK_BUSY = "FAILED_LOCK_BUSY"
STATUS_RESOURCES = "FAILED_RESOURCES"
STATUS_LAUNCH = "FAILED_LAUNCH"
STATUS_MESH_LOAD = "FAILED_MESH_LOAD"
STATUS_MESH_SHA = "FAILED_MESH_SHA_MISMATCH"
STATUS_PREFLIGHT = "FAILED_PREFLIGHT_READBACK"
STATUS_UNSUPPORTED = "FAILED_UNSUPPORTED_FLUENT_API"
STATUS_SETUP_APPLY = "FAILED_SETUP_APPLY"
STATUS_INITIALIZE = "FAILED_INITIALIZE"
STATUS_WALL_CLOCK = "FAILED_WALL_CLOCK"
STATUS_ITERATE = "FAILED_ITERATE"
STATUS_ITER_DIVERGED = "FAILED_ITERATION_DIVERGED"
STATUS_ITER_NONFINITE = "FAILED_ITERATION_NONFINITE"
STATUS_NEGATIVE_VOLUME = "FAILED_ITERATION_NEGATIVE_VOLUME"
STATUS_FORCE_EXTRACT = "FAILED_FORCE_EXTRACTION"
STATUS_MOMENT_EXTRACT = "FAILED_MOMENT_EXTRACTION"
STATUS_SAVE = "FAILED_SAVE_CASE_DATA"
STATUS_CLEANUP = "FAILED_CLEANUP_RESIDUE"
STATUS_SCRATCH_CLEANUP = "FAILED_CLEANUP_SCRATCH"
STATUS_LOCK_RELEASE = "FAILED_RUNTIME_LOCK_RELEASE"
STATUS_POSTRUN = "FAILED_POSTRUN_READBACK"
STATUS_TRANSCRIPT = "FAILED_TRANSCRIPT_WRITE"
STATUS_SNAPSHOT = "FAILED_SNAPSHOT_WRITE"
STATUS_RESULT_WRITE = "FAILED_RESULT_WRITE"
STATUS_UNEXPECTED = "FAILED_UNEXPECTED_ERROR"

# Hard B1-smoke envelope.  These are deliberately NOT business defaults:
# a future fresh 100-iteration trial requires a separately approved build /
# explicit different policy, not silently exceeding these live-run limits.
HARD_MAX_ITERATIONS = 5
HARD_PROCESSOR_COUNT = 4
HARD_WALL_CLOCK_S = 300.0
# EXPERIMENTAL between-step report probes (explicit live_force_moment_probes=True
# only; default OFF).  They are synchronous Fluent report calls with no safe
# preemption: this reserve only avoids starting one near the deadline.
LIVE_PROBE_MIN_REMAINING_S = 2.0
LIVE_PROBE_MAX_PAYLOAD_BYTES = 12000
RESOURCE_MIN_PHYS_GB = 4.0
RESOURCE_MIN_COMMIT_GB = 8.0
RESOURCE_MIN_C_GB = 5.0
RESOURCE_MIN_DATA_GB = 20.0
_WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = centralized_data_root(_WORKSPACE_ROOT)
DEFAULT_ALLOWED_OUTPUT_ROOTS = (DATA_ROOT / "runs" / "route_b",)
# Staged bounded retry for scratch rmtree.  There are 12 attempts and eleven
# inter-attempt sleep slots: 0.10+0.20+0.30+0.50+0.75+1.00+1.00+1.25+1.50+
# 2.00+2.00 = 10.60 s maximum scheduled wait.  This is safety-cleanup time,
# not solver wall-clock budget; failure remains fail-closed after the bound.
SCRATCH_CLEANUP_ATTEMPTS = 12
SCRATCH_CLEANUP_DELAYS_S = (0.10, 0.20, 0.30, 0.50, 0.75, 1.00, 1.00, 1.25, 1.50, 2.00, 2.00)
LAUNCH_ABORT_WAIT_S = 10.0
TRANSCRIPT_SUFFIX = "_transcript.txt"
PLAN_REFUSAL_STAGES = {"validate_plan"}

PRESTART_STATUSES = {
    STATUS_REFUSED_EXISTING_OUTPUT, STATUS_INVALID_PLAN, STATUS_BUDGET_POLICY,
    STATUS_OUTPUT_POLICY, STATUS_LOCK_BUSY, STATUS_RESOURCES, STATUS_MESH_SHA,
}


class RunnerFailure(RuntimeError):
    def __init__(self, status: str, code: str, message: str, *, stage: Optional[str] = None,
                 detail: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.stage = stage
        self.detail = detail


class BackendUnsupportedAPI(RunnerFailure):
    """A real backend API/path required by the approved plan is unavailable."""

    def __init__(self, api: str, message: str, *, detail: Any = None):
        super().__init__(STATUS_UNSUPPORTED, "UNSUPPORTED_FLUENT_API",
                         f"{api}: {message}", stage=None, detail=detail)
        self.api = api


# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------
def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def sha256_file(path: Any) -> str:
    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _vec3(value: Any) -> Optional[List[float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    out = [_finite(x) for x in value]
    if any(x is None for x in out):
        return None
    return [float(x) for x in out]  # type: ignore[arg-type]


def _unwrap(value: Any) -> Any:
    """Unwrap PyFluent quantity dicts ({option:'value', value:x}) recursively."""
    if isinstance(value, Mapping):
        if "value" in value and len(value) == 2 and "option" in value:
            return _unwrap(value.get("value"))
        return {k: _unwrap(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_unwrap(v) for v in value]
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    try:
        if isinstance(value, (int, float)):
            v = float(value)
            return v if math.isfinite(v) else str(value)
    except Exception:  # noqa: BLE001
        pass
    return str(value)


def _atomic_write_new_text(path: Path, text: str) -> None:
    """Create a new file (never overwrite), atomically publish when possible."""
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing file: {path}")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _write_json_new(path: Path, payload: Mapping[str, Any]) -> None:
    _atomic_write_new_text(path, json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n")


def _output_paths(plan: Mapping[str, Any]) -> Dict[str, Path]:
    ex = (plan.get("config") or {}).get("execution") or {}
    return {k: Path(str(ex.get(k))) for k in
            ("output_dir", "case_out", "data_out", "snapshot_out", "transcript_out", "result_out")}


def _file_fp(path: Path) -> Dict[str, Any]:
    try:
        st = path.stat()
        return {"path": str(path), "exists": True, "bytes": int(st.st_size),
                "sha256": sha256_file(path)}
    except OSError:
        return {"path": str(path), "exists": False, "bytes": None, "sha256": None}


def _path_within(path: Any, root: Any, *, allow_equal: bool = False) -> bool:
    """Windows-aware containment check after resolving symlinks/non-existing tails."""
    try:
        p = Path(str(path)).resolve(strict=False)
        r = Path(str(root)).resolve(strict=False)
        pn, rn = os.path.normcase(str(p)), os.path.normcase(str(r))
        if pn == rn:
            return bool(allow_equal)
        return os.path.commonpath([pn, rn]) == rn
    except (OSError, ValueError):
        return False


def _cleanup_scratch_dir(scratch_root: Optional[Path], *,
                         attempts: int = SCRATCH_CLEANUP_ATTEMPTS,
                         delays: Sequence[float] = SCRATCH_CLEANUP_DELAYS_S,
                         sleep_fn: Callable[[float], None] = time.sleep,
                         rmtree_fn: Callable[..., Any] = shutil.rmtree) -> Dict[str, Any]:
    """Remove only this run's scratch dir, with bounded staged retry.

    Returns an explicit result consumed by the cleanup gate; failure is never
    silently downgraded to a warning.  Default 12 attempts / <=10.6 s scheduled
    wait is safety cleanup, independent of solver wall-clock; permanent
    occupancy still fails closed.  Injectable sleep/rmtree for offline tests.
    """
    if scratch_root is None:
        return {"root": None, "cleaned": True, "attempts": 0, "errors": []}
    root = Path(scratch_root)
    errors: List[str] = []
    if not root.exists() and not root.is_symlink():
        return {"root": str(root), "cleaned": True, "attempts": 0, "errors": []}
    n = max(1, int(attempts))
    used = 0
    for i in range(n):
        used = i + 1
        try:
            rmtree_fn(str(root))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")
        if not root.exists() and not root.is_symlink():
            return {"root": str(root), "cleaned": True, "attempts": used, "errors": errors}
        if i < n - 1:
            idx = min(i, len(delays) - 1)
            sleep_fn(float(delays[idx]) if len(delays) else 0.1)
    return {"root": str(root), "cleaned": False, "attempts": used, "errors": errors}


def _own_scratch_cwd_holder_identities(scratch_root: Optional[Path], *,
                                       pg_module: Any = None,
                                       own_pid: Optional[int] = None) -> Dict[int, Dict[str, Any]]:
    """Ownership proof by unique scratch cwd: any *other* process whose cwd is
    inside this run's private scratch root was launched by this task (for
    example PyFluent's detached watchdog inherited the scratch .tmp cwd).
    Only identity-checked PIDs are returned; current runner PID is excluded.
    """
    if scratch_root is None:
        return {}
    try:
        if pg_module is None:
            from cfdautopipe import procguard as pg_module
        ps = pg_module._psutil()
    except Exception:  # noqa: BLE001
        return {}
    if ps is None:
        return {}
    holder_pid = os.getpid() if own_pid is None else int(own_pid)
    out: Dict[int, Dict[str, Any]] = {}
    try:
        for proc in ps.process_iter(["pid", "name"]):
            try:
                pid = int(proc.info.get("pid"))
                if pid == holder_pid:
                    continue
                cwd = str(proc.cwd())
                if not _path_within(cwd, scratch_root, allow_equal=True):
                    continue
                ident = pg_module.proc_identity(pid)
                if ident:
                    out[pid] = ident
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return out


def _scratch_lock_diagnostics(scratch_root: Optional[Path], *,
                              pg_module: Any = None,
                              own_pid: Optional[int] = None) -> Dict[str, Any]:
    """Non-destructive diagnostics when scratch removal still fails: list
    processes whose cwd is inside this scratch root (including the runner PID
    if cwd restoration failed) and the remaining filesystem entries."""
    if scratch_root is None:
        return {"cwd_holders": [], "remaining_entries": [], "error": None}
    root = Path(scratch_root)
    runner_pid = os.getpid() if own_pid is None else int(own_pid)
    out: Dict[str, Any] = {"root": str(root), "cwd_holders": [], "remaining_entries": [],
                           "remaining_files": 0, "remaining_dirs": 0, "scan_errors": []}
    try:
        if pg_module is None:
            from cfdautopipe import procguard as pg_module
        ps = pg_module._psutil()
        if ps is not None:
            for proc in ps.process_iter(["pid", "name"]):
                try:
                    pid = int(proc.info.get("pid"))
                    cwd = str(proc.cwd())
                    if _path_within(cwd, root, allow_equal=True):
                        out["cwd_holders"].append({"pid": pid, "name": proc.info.get("name"),
                                                   "cwd": cwd, "is_runner_pid": pid == runner_pid})
                except Exception:  # noqa: BLE001
                    continue
    except Exception as exc:  # noqa: BLE001
        out["scan_errors"].append(f"process cwd scan: {type(exc).__name__}: {exc}")
    try:
        if root.exists() or root.is_symlink():
            entries = sorted(root.rglob("*"))
            out["remaining_dirs"] = sum(1 for p in entries if p.is_dir())
            out["remaining_files"] = sum(1 for p in entries if p.is_file() or p.is_symlink())
            for p in entries[:100]:
                out["remaining_entries"].append({"path": str(p.relative_to(root)),
                                                 "is_dir": p.is_dir(),
                                                 "bytes": p.stat().st_size if p.is_file() else None})
    except Exception as exc:  # noqa: BLE001
        out["scan_errors"].append(f"remaining entries scan: {type(exc).__name__}: {exc}")
    return out


def _own_extra_identities(scratch_tmp: Optional[Path]) -> Dict[int, Dict[str, Any]]:
    """Own Fluent/MPI processes whose cwd is this task's unique scratch .tmp.

    Same ownership test used by the verified A3 runner: never kill by name or
    global residue alone; only PIDs proven to belong to this task's scratch
    directory and re-checked by identity before termination.
    """
    if scratch_tmp is None:
        return {}
    try:
        from cfdautopipe import procguard
        ps = procguard._psutil()
    except Exception:  # noqa: BLE001
        return {}
    if ps is None:
        return {}
    out: Dict[int, Dict[str, Any]] = {}
    try:
        names = procguard.FLUENT_NAMES
        scratch_norm = str(scratch_tmp.resolve()).lower()
        for proc in ps.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if not any(k in name for k in names):
                    continue
                cwd = str(proc.cwd()).lower()
                if cwd == scratch_norm or cwd.startswith(scratch_norm + os.sep):
                    ident = procguard.proc_identity(proc.info["pid"])
                    if ident:
                        out[int(proc.info["pid"])] = ident
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return out


# --------------------------------------------------------------------------
# pure report normalizers (raw Fluent get_forces payload -> snapshot blocks)
# --------------------------------------------------------------------------
def normalize_force_report(raw: Mapping[str, Any], zones: Sequence[str],
                           reference: Mapping[str, Any],
                           flow_direction: Sequence[float]) -> Dict[str, Any]:
    """Parse actual Fluent force report; require every configured wall zone."""
    if not isinstance(raw, Mapping):
        raise ValueError("get_forces(forces) returned non-mapping")
    flow = A.normalize_direction(flow_direction)
    if flow is None:
        raise ValueError("invalid flow_direction for force normalization")
    per: Dict[str, Any] = {}
    missing: List[str] = []
    raw_used: Dict[str, Any] = {}
    net_p = [0.0, 0.0, 0.0]
    net_v = [0.0, 0.0, 0.0]
    for z in zones:
        z = str(z)
        zd = raw.get(z)
        if not isinstance(zd, Mapping):
            # exact zone key is required; never fabricate a zero/missing zone
            missing.append(z)
            continue
        p = _vec3(zd.get("pressure-force"))
        v = _vec3(zd.get("viscous-force"))
        t = _vec3(zd.get("total-force"))
        if t is None and p is not None and v is not None:
            t = [p[i] + v[i] for i in range(3)]
        if p is None or v is None or t is None:
            missing.append(z)
            continue
        per[z] = {"pressure": p, "viscous": v, "total": t,
                  "matched_zone": z, "match": "exact"}
        raw_used[z] = _jsonable(dict(zd))
        for i in range(3):
            net_p[i] += p[i]
            net_v[i] += v[i]
    net_t = [net_p[i] + net_v[i] for i in range(3)]
    complete = bool(zones) and not missing
    out: Dict[str, Any] = {
        "forces_complete": complete, "zones": [str(x) for x in zones],
        "missing_zones": missing, "per_zone": per,
        "net_pressure": net_p, "net_viscous": net_v, "net_total": net_t,
        "flow_direction": flow,
        "method": "fluent.settings.results.report.get_forces(option='forces',domain='mixture')",
        "raw_report": raw_used,
    }
    if complete:
        try:
            v_inf = float(reference.get("velocity", 0) or 0)
            rho = float(reference.get("density", 0) or 0)
            area = float(reference.get("area", 0) or 0)
            q = 0.5 * rho * v_inf * v_inf * area
            li = {"x": 0, "y": 1, "z": 2}[str(reference.get("lift_axis", "y")).lower()]
            di = {"x": 0, "y": 1, "z": 2}[str(reference.get("drag_axis", "x")).lower()]
            if q > 0 and abs(flow[2]) <= 1e-9:
                fx, fy = flow[0], flow[1]
                norm = math.hypot(fx, fy) or 1.0
                fx, fy = fx / norm, fy / norm
                out["CD"] = (net_t[di] * fx + net_t[li] * fy) / q
                out["CL"] = (-net_t[di] * fy + net_t[li] * fx) / q
                out["coefficient_axes"] = {"lift": "xyz"[li], "drag": "xyz"[di]}
                out["flow_direction_xy"] = [fx, fy]
            else:
                out["CL"] = None
                out["CD"] = None
                out["coefficient_note"] = "not computed: reference incomplete or flow not in XY plane"
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            out["CL"] = None
            out["CD"] = None
            out["coefficient_note"] = f"not computed: {exc}"
    else:
        out["CL"] = None
        out["CD"] = None
    return out


def normalize_moment_report(raw: Mapping[str, Any], zones: Sequence[str],
                            reference: Mapping[str, Any],
                            center: Sequence[float], axis_name: str,
                            flow_direction: Sequence[float]) -> Dict[str, Any]:
    """Parse actual Fluent moment report; require every configured wall zone."""
    if not isinstance(raw, Mapping):
        raise ValueError("get_forces(moments) returned non-mapping")
    center_v = _vec3(center)
    if center_v is None:
        raise ValueError("invalid moment center")
    axes = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}
    axis_v = axes.get(str(axis_name or "z").lower())
    if axis_v is None:
        raise ValueError(f"invalid moment axis: {axis_name!r}")
    per: Dict[str, Any] = {}
    missing: List[str] = []
    raw_used: Dict[str, Any] = {}
    net_m = [0.0, 0.0, 0.0]
    net_c = [0.0, 0.0, 0.0]
    along = []
    for z in zones:
        z = str(z)
        zd = raw.get(z)
        if not isinstance(zd, Mapping):
            missing.append(z)
            continue
        total = _vec3(zd.get("total-moment"))
        coeff = _vec3(zd.get("total-moment-coeff"))
        if total is None or coeff is None:
            missing.append(z)
            continue
        per[z] = {"total_moment": total, "total_moment_coeff": coeff,
                  "matched_zone": z, "match": "exact"}
        raw_used[z] = _jsonable(dict(zd))
        for i in range(3):
            net_m[i] += total[i]
            net_c[i] += coeff[i]
        along.append({"zone": z,
                      "total_moment_along_axis": _finite(zd.get("total-moment-along-axis")),
                      "total_moment_coeff_along_axis": _finite(zd.get("total-moment-coeff-along-axis")),
                      "pressure_moment": _vec3(zd.get("pressure-moment")),
                      "viscous_moment": _vec3(zd.get("viscous-moment"))})
    complete = bool(zones) and not missing
    return {
        "moments_complete": complete, "zones": [str(x) for x in zones],
        "missing_zones": missing, "center": center_v, "axis": axis_v,
        "axis_name": str(axis_name).lower(), "flow_direction": list(flow_direction),
        "net_total_moment": net_m, "net_total_moment_coeff": net_c,
        "per_zone": per, "along_axis": along,
        "method": "fluent.settings.results.report.get_forces(option='moments',domain='mixture')",
        "raw_report": raw_used,
    }


def _live_probe_payload(normalized: Mapping[str, Any], core_keys: Sequence[str],
                        extra_keys: Sequence[str], *,
                        probe_s: Optional[float] = None) -> Dict[str, Any]:
    """Compact truthful payload for a live between-iteration probe sample.

    Core normalized quantities are always kept.  Raw per-zone quantities are
    added only while the bounded event payload stays under the progress
    writer's line-size envelope, so a live sample cannot force an oversize
    progress event.
    """
    base = {k: _jsonable(normalized[k]) for k in core_keys if k in normalized}
    if probe_s is not None:
        f = _finite(probe_s)
        if f is not None and f >= 0:
            base["probe_s"] = round(float(f), 4)
    extras: Dict[str, Any] = {}
    for k in extra_keys:
        if k in normalized and normalized[k] is not None:
            extras[str(k)] = _jsonable(normalized[k])
    candidate = dict(base)
    candidate.update(extras)
    try:
        size = len(json.dumps(candidate, ensure_ascii=False, default=str).encode("utf-8"))
    except Exception:  # noqa: BLE001
        return base
    return candidate if size <= LIVE_PROBE_MAX_PAYLOAD_BYTES else base


def _tail_new_residuals(raw_residuals: Any, steps: int) -> Dict[str, List[Any]]:
    """Keep only the newest ``steps`` readings per equation of a call.

    Real transcript callbacks can replay the previous residual row before the
    new row(s), so a successful single-step call may return 2 values per
    equation while the legacy chunk path can return ``n + echo`` values.
    Taking the trailing ``steps`` values drops replayed history without
    discarding legitimate new readings when a backend returns fewer rows.
    """
    rr: Dict[str, List[Any]] = {}
    if not isinstance(raw_residuals, Mapping):
        return rr
    n = int(steps) if steps is not None else 0
    for eq, vals in raw_residuals.items():
        if isinstance(vals, (list, tuple)):
            seq = list(vals)
            if n > 0 and len(seq) > n:
                seq = seq[-n:]
            rr[str(eq)] = seq
    return rr


def _residual_value_same(a: Any, b: Any) -> bool:
    fa, fb = _finite(a), _finite(b)
    if fa is None or fb is None:
        return fa is None and fb is None
    return fa == fb


def _partial_new_residuals(raw_residuals: Any,
                           prior_series: Mapping[str, List[float]]
                           ) -> Tuple[Dict[str, List[Any]], bool]:
    """Conservatively drop a replayed previous row from failed-call partials.

    A failed call has no reliable new-row count.  Only when every equation's
    first returned row exactly repeats the previous recorded last row is that
    single leading row treated as transcript replay and removed.  Otherwise
    the returned partial values are preserved as-is (existing fake partial
    contract).  ``iterations_completed`` is never advanced here.
    """
    pairs = [(str(eq), list(vals)) for eq, vals in
             (raw_residuals.items() if isinstance(raw_residuals, Mapping) else ())
             if isinstance(vals, (list, tuple))]
    if not pairs:
        return {}, False
    replay_confirmed = True
    for eq, seq in pairs:
        prev = prior_series.get(eq)
        if not seq or not isinstance(prev, (list, tuple)) or not prev \
                or not _residual_value_same(seq[0], prev[-1]):
            replay_confirmed = False
            break
    if not replay_confirmed:
        return {eq: seq for eq, seq in pairs}, False
    cleaned = {eq: seq[1:] for eq, seq in pairs}
    if not any(cleaned.values()):
        return {}, True
    return cleaned, True


# --------------------------------------------------------------------------
# load-stage gate (full preflight gate is adapter.validate_live_readback)
# --------------------------------------------------------------------------
def _load_gate_issues(plan: Mapping[str, Any], rb: Mapping[str, Any]) -> List[Dict[str, Any]]:
    cfg = plan["config"]
    roles = cfg.get("roles") or {}
    issues: List[Dict[str, Any]] = []
    if rb.get("mesh_loaded") is not True:
        issues.append({"code": "MESH_LOAD_FAILED", "message": "mesh_loaded readback is not true"})
    exp = (cfg.get("mesh") or {}).get("sha256_expected")
    got = str(rb.get("mesh_sha256") or "").upper()
    if exp and got != str(exp).upper():
        issues.append({"code": "MESH_SHA_MISMATCH", "message": "loaded mesh SHA differs from pinned expected",
                       "detail": {"expected": exp, "got": got or None}})
    zmap = A._zone_map(rb)  # pure helper, same readback shape as adapter
    for z in roles.get("fluid_cell_zones") or []:
        ze = zmap.get(z)
        if not isinstance(ze, Mapping):
            issues.append({"code": "FLUID_ZONE_MISSING_LIVE", "message": f"fluid zone {z!r} missing live"})
        elif not A._has_solver_include(ze):
            issues.append({"code": "FLUID_ZONE_NOT_SOLVER_INCLUDED", "message": f"fluid zone {z!r} not solver-included"})
    for z in roles.get("solid_cell_zones") or []:
        ze = zmap.get(z)
        if not isinstance(ze, Mapping):
            if roles.get("exclude_solid_zone"):
                issues.append({"code": "SOLID_ZONE_NOT_FOUND_FOR_CHECK", "message": f"expected solid zone {z!r} missing live"})
        elif (not ze.get("excluded_verified") is True) and A._has_solver_include(ze):
            issues.append({"code": "SOLID_ZONE_NOT_EXCLUDED", "message": f"solid zone {z!r} is still solver-included/active", "detail": ze})
    for z, ze in zmap.items():
        if str(ze.get("type", "")).lower() in ("solid", "solid-cell") and ze.get("excluded_verified") is not True:
            if A._has_solver_include(ze) and not any(i.get("code") == "SOLID_ZONE_NOT_EXCLUDED" for i in issues):
                issues.append({"code": "SOLID_ZONE_NOT_EXCLUDED", "message": f"solid zone {z!r} is active live", "detail": ze})
    bmap = rb.get("boundary_zones") if isinstance(rb.get("boundary_zones"), Mapping) else {}
    for z in roles.get("farfield_zones") or []:
        ze = bmap.get(z)
        if not isinstance(ze, Mapping) or ze.get("present") is False:
            issues.append({"code": "FARFIELD_ZONE_MISSING_LIVE", "message": f"farfield zone {z!r} missing live"})
    for z in roles.get("force_wall_zones") or []:
        ze = bmap.get(z)
        if not isinstance(ze, Mapping) or ze.get("present") is False:
            issues.append({"code": "FORCE_WALL_MISSING_LIVE", "message": f"force wall {z!r} missing live"})
    return issues


# --------------------------------------------------------------------------
# snapshot bridge
# --------------------------------------------------------------------------
def snapshot_status_for_failure(status: str) -> Tuple[str, str]:
    if status == STATUS_WALL_CLOCK:
        return "timeout", "iterate"
    if status in (STATUS_REFUSED_EXISTING_OUTPUT, STATUS_INVALID_PLAN, STATUS_BUDGET_POLICY):
        return "bad_config", "validate"
    if status == STATUS_LOCK_BUSY:
        return "busy", "validate"
    if status in (STATUS_MESH_LOAD, STATUS_MESH_SHA):
        return "failed", "mesh"
    return "failed", "solve"


def _snapshot_cfg(plan: Mapping[str, Any], solver_version: Optional[str] = None) -> Any:
    """Build a SimulationConfig-shaped view for run_snapshot v2 from adapter config."""
    from cfdautopipe.config import SimulationConfig
    cfg = plan["config"]
    roles = cfg.get("roles") or {}
    boundaries: Dict[str, Any] = {}
    ff = dict((cfg.get("boundary") or {}).get("farfield") or {})
    for z in roles.get("farfield_zones") or []:
        boundaries[str(z)] = dict(ff)
    for z, wc in ((cfg.get("boundary") or {}).get("walls") or {}).items():
        if z not in boundaries:
            spec: Dict[str, Any] = {"type": "wall"}
            if isinstance(wc, Mapping):
                th = wc.get("thermal")
                if isinstance(th, Mapping) and str(th.get("mode", "")).lower() in ("temperature", "isothermal"):
                    spec["temperature"] = float(th.get("temperature_k"))
            boundaries[z] = spec
    fluid_in = cfg.get("fluid") or {}
    ref = cfg.get("reference") or {}
    results_in = cfg.get("results") or {}
    mc = results_in.get("moment_center") or [0.0, 0.0, 0.0]
    ex = cfg.get("execution") or {}
    solve_cfg = {
        "max_iterations": int((cfg.get("solve") or {}).get("max_iterations_effective") or 0),
        # Smoke policy is explicit no-convergence-stop/claim; do not pass the
        # study YAML threshold to the snapshot arithmetic as a pass target.
        "convergence": {},
        "parallel": int(ex.get("processor_count") or 0),
        "monitors": [],
    }
    fluid = {
        "model": fluid_in.get("model"), "viscosity_model": fluid_in.get("viscosity_model"),
        "time": fluid_in.get("time"), "energy": bool(fluid_in.get("energy")),
        "operating_pressure": fluid_in.get("operating_pressure"),
        "temperature": fluid_in.get("temperature"),
    }
    if fluid_in.get("operating_pressure") is None:
        fluid.pop("operating_pressure", None)
    if fluid_in.get("temperature") is None:
        fluid.pop("temperature", None)
    results = {
        "forces": list(results_in.get("forces") or []),
        "moments": list(results_in.get("moments") or []),
        "moment_center": list(mc) if isinstance(mc, (list, tuple)) else [0.0, 0.0, 0.0],
        "reference": dict(ref),
        "save_format": "h5",
    }
    data: Dict[str, Any] = {
        "name": cfg.get("name"), "dimension": cfg.get("dimension"),
        "mesh_mode": "manual", "case_file": (cfg.get("mesh") or {}).get("file"),
        "geometry": {"file": "", "units": cfg.get("geometry_units") or "m"},
        "fluid": fluid, "boundary": {"boundaries": boundaries},
        "results": results, "solve": solve_cfg, "output_dir": ex.get("output_dir"),
    }
    out = SimulationConfig.from_dict(data)
    if solver_version:
        out._solver_version = str(solver_version)
    return out


def build_b1_snapshot(plan: Mapping[str, Any], run_result: Mapping[str, Any], *,
                      status: str, stage: str, forces: Optional[Mapping[str, Any]] = None,
                      moments: Optional[Mapping[str, Any]] = None,
                      residual_series: Optional[Mapping[str, Any]] = None,
                      res_meta: Optional[Mapping[str, Any]] = None,
                      transcript_path: Optional[Path] = None,
                      solver_version: Optional[str] = None) -> Dict[str, Any]:
    """Bridge a real B1 runner result into run_snapshot v2 + b1 metadata.

    Top-level v2 fields come from run_snapshot.build_result_snapshot using the
    actual runner readbacks/forces/moments/residuals; a ``b1_adapter`` block
    adds plan/mesh hashes, live readbacks, cleanup and diagnostic-only status.
    """
    from cfdautopipe import run_snapshot as RS
    cfg = _snapshot_cfg(plan, solver_version=solver_version)
    ex = plan["config"]["execution"]
    success = bool(run_result.get("ok"))
    rs_result = {
        "success": success,
        "status": status if not success else "success",
        "message": str(run_result.get("error") or
                       ("B1 smoke path diagnostic only; convergence not claimed" if success else status)),
        "iterations": run_result.get("iterations_completed"),
        "iterations_done": run_result.get("iterations_completed"),
        "wall_time_s": run_result.get("wall_time_s"),
        "warnings": list(run_result.get("warnings") or []),
        "files": [str(ex.get(k)) for k in ("case_out", "data_out", "transcript_out") if ex.get(k)],
    }
    meta = dict(res_meta or {})
    meta.setdefault("converged", False)
    meta.setdefault("source", "transcript" if residual_series else "none")
    meta.setdefault("iterations", run_result.get("iterations_completed"))
    snap = RS.build_result_snapshot(
        cfg, result=rs_result, run_id=str(ex.get("trial_id") or cfg.name),
        status=status, stage=stage, started_at=run_result.get("started_at"),
        finished_at=run_result.get("finished_at"),
        wall_time_s=run_result.get("wall_time_s"), forces=forces, moments=moments,
        res_meta=meta, residual_series=residual_series,
        log_path=str(transcript_path) if transcript_path and transcript_path.is_file() else None,
        provenance_source="cfdautopipe.b1_runner",
    )
    snap["b1_adapter"] = _jsonable({
        "schema_version": B1_SCHEMA_VERSION,
        "adapter_plan_sha256": plan.get("adapter_plan_sha256"),
        "solver_config_sha256": plan.get("solver_config_sha256"),
        "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY",
        "convergence_claimed": False,
        "not_claimed": ["convergence", "grid independence", "validated CL/CD/CM", "production aerodynamic result"],
        "trial_id": ex.get("trial_id"),
        "mesh": run_result.get("mesh"),
        "budget": run_result.get("budget"),
        "runtime_lock": run_result.get("runtime_lock"),
        "resources_before": run_result.get("resources_before"),
        "timings_s": run_result.get("timings_s"),
        "operation_log": run_result.get("operation_log"),
        "preflight_gate": run_result.get("preflight_gate"),
        "preflight_readback": run_result.get("preflight_readback"),
        "load_readback": run_result.get("load_readback"),
        "init": run_result.get("init"),
        "iteration_flags": run_result.get("iteration_flags"),
        "residual_source": run_result.get("residual_source"),
        "residuals_final": run_result.get("residuals_final"),
        "raw_forces": run_result.get("raw_forces"),
        "raw_moments": run_result.get("raw_moments"),
        "forces_normalized": forces,
        "moments_normalized": moments,
        "save": run_result.get("save"),
        "cleanup": run_result.get("cleanup"),
        "postrun_gate": run_result.get("postrun_gate"),
        "postrun_readback": run_result.get("postrun_readback"),
        "runner_status": run_result.get("status") or status,
        "status": run_result.get("status") or status,
        "error_code": run_result.get("error_code"),
        "error": run_result.get("error"),
    })
    RS.validate_snapshot(snap)
    return snap


# --------------------------------------------------------------------------
# real PyFluent backend (only constructed/launched when runner actually runs)
# --------------------------------------------------------------------------
class _SessionView:
    """Small attribute view so shared tools.* helpers can use a real session."""

    def __init__(self, session: Any):
        self._session = session

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)

    @property
    def settings(self) -> Any:
        return self._session.settings

    @property
    def setup(self) -> Any:
        return self._session.settings.setup

    @property
    def solution(self) -> Any:
        return getattr(self._session, "solution", None)

    @property
    def tui(self) -> Any:
        return self._session.tui


class PyFluentBackend:
    """Real Fluent operations.  No import/launch happens at module import."""

    def __init__(self, plan: Mapping[str, Any], *,
                 launcher: Optional[Callable[[Path, int], Any]] = None,
                 procguard_module: Any = None,
                 own_extra_finder: Optional[Callable[[Optional[Path]], Mapping[int, Mapping[str, Any]]]] = None,
                 scratch_cwd_holder_finder: Optional[Callable[[Optional[Path]], Mapping[int, Mapping[str, Any]]]] = None,
                 sleep_fn: Callable[[float], None] = time.sleep,
                 launch_abort_wait_s: float = LAUNCH_ABORT_WAIT_S):
        self.plan = plan
        self.cfg = plan["config"]
        self._launcher = launcher
        self._pg = procguard_module
        self._own_extra_finder = own_extra_finder
        self._scratch_cwd_holder_finder = scratch_cwd_holder_finder
        self._sleep = sleep_fn
        self._launch_abort_wait_s = max(0.0, float(launch_abort_wait_s))
        self.session: Any = None
        self._launched = False
        self._launch_in_progress = False
        self._launch_done = threading.Event()
        self._launch_done.set()
        self._abort_event = threading.Event()
        self._launch_lock = threading.Lock()
        self.abort_info: Dict[str, Any] = {}
        self._mesh_loaded = False
        self._mesh_sha: Optional[str] = None
        self._tr_lines: List[str] = []
        self._tr_cb: Any = None
        self._tr_obj: Any = None
        self._scratch_root: Optional[Path] = None
        self._scratch_tmp: Optional[Path] = None
        self.launch_info: Dict[str, Any] = {}
        self.load_info: Dict[str, Any] = {}

    def _pgmod(self) -> Any:
        if self._pg is not None:
            return self._pg
        from cfdautopipe import procguard
        return procguard

    def _find_own_extra(self) -> Dict[int, Dict[str, Any]]:
        try:
            finder = self._own_extra_finder or _own_extra_identities
            got = finder(self._scratch_tmp)
            return dict(got or {}) if isinstance(got, Mapping) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _find_scratch_cwd_holders(self) -> Dict[int, Dict[str, Any]]:
        """Processes (not just Fluent-named) whose cwd is this run's scratch.

        PyFluent's optional detached watchdog is a pythonw/cmd process outside
        FLUENT_NAMES; cwd ownership plus identity re-check is the proof used
        before any termination.  Injectable finder for offline tests.
        """
        try:
            if self._scratch_cwd_holder_finder is not None:
                got = self._scratch_cwd_holder_finder(self._scratch_root)
            else:
                got = _own_scratch_cwd_holder_identities(self._scratch_root, pg_module=self._pgmod())
            return dict(got or {}) if isinstance(got, Mapping) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _reap_identities(self, own_extra: Mapping[int, Mapping[str, Any]]) -> List[Dict[str, Any]]:
        pg = self._pgmod()
        reaped: List[Dict[str, Any]] = []
        for pid, ident in own_extra.items():
            try:
                if pg.pid_alive(pid) and pg._same_process(pid, ident):
                    reaped.append({"pid": pid, "action": pg.terminate_tree(pid, grace=5.0, expect=ident)})
            except Exception as exc:  # noqa: BLE001
                reaped.append({"pid": pid, "error": f"{type(exc).__name__}: {exc}"})
        return reaped

    def _close_session_direct(self, sess: Any, label: str = "close") -> Dict[str, Any]:
        pg = self._pgmod()
        try:
            return {"action": label, "close": _jsonable(pg.GUARD.close(sess))}
        except Exception as exc:  # noqa: BLE001
            out: Dict[str, Any] = {"action": label, "close_error": f"{type(exc).__name__}: {exc}"}
            try:
                exit_fn = getattr(sess, "exit", None)
                if callable(exit_fn):
                    out["exit_result"] = _jsonable(exit_fn())
            except Exception as exc2:  # noqa: BLE001
                out["exit_error"] = f"{type(exc2).__name__}: {exc2}"
            return out

    # ---- low-level state readers -------------------------------------
    @staticmethod
    def _st(obj: Any, what: str) -> Dict[str, Any]:
        try:
            v = obj.get_state()
        except Exception as exc:  # noqa: BLE001
            raise BackendUnsupportedAPI(what, f"get_state unavailable: {exc}") from exc
        if not isinstance(v, Mapping):
            raise BackendUnsupportedAPI(what, f"unexpected state type {type(v).__name__}")
        return dict(v)

    @staticmethod
    def _names(parent: Any, family: str, label: str) -> List[str]:
        try:
            acc = getattr(parent, family)
            if callable(acc):
                raw = acc()
            else:
                raw = acc
            if isinstance(raw, Mapping):
                raw = list(raw.keys())
            if raw is None:
                return []
            return [str(x) for x in list(raw)]
        except Exception as exc:  # noqa: BLE001
            raise BackendUnsupportedAPI(label, f"cannot enumerate zones: {exc}") from exc

    def _bc_families(self) -> Dict[str, List[str]]:
        bc = self.session.settings.setup.boundary_conditions
        out: Dict[str, List[str]] = {}
        for fam in ("wall", "pressure_far_field", "pressure_outlet",
                    "velocity_inlet", "symmetry", "pressure_inlet", "mass_flow_inlet"):
            try:
                out[fam] = self._names(bc, fam, f"boundary_conditions.{fam}")
            except BackendUnsupportedAPI:
                continue
        if not out:
            raise BackendUnsupportedAPI("boundary_conditions", "no boundary-condition family readable")
        return out

    @staticmethod
    def _family_type(fam: str) -> str:
        return fam.replace("_", "-")

    def _boundary_readback(self) -> Dict[str, Any]:
        fams = self._bc_families()
        bmap: Dict[str, Any] = {}
        for fam, names in fams.items():
            for n in names:
                bmap[n] = {"present": True, "type": self._family_type(fam)}
        return bmap

    def _read_cell_zones(self) -> Dict[str, Any]:
        cz = self.session.settings.setup.cell_zone_conditions
        fluid_names = self._names(cz, "fluid", "cell_zone_conditions.fluid")
        solid_names = self._names(cz, "solid", "cell_zone_conditions.solid")
        roles = self.cfg.get("roles") or {}
        expected_solid = [str(x) for x in (roles.get("solid_cell_zones") or [])]
        exclude = bool(roles.get("exclude_solid_zone"))
        zmap: Dict[str, Any] = {}
        for n in fluid_names:
            zmap[n] = {"name": n, "type": "fluid", "active": True, "solver_include": True}
        for n in solid_names:
            zmap[n] = {"name": n, "type": "solid", "active": True, "solver_include": True}
        excluded_note: Dict[str, Any] = {"attempted": False}
        if exclude and expected_solid:
            if not all(x in solid_names for x in expected_solid):
                # Do not try to "fix" an unexpected zone map silently.
                excluded_note = {"attempted": False, "reason": "expected solid zone not in initial solid list",
                                 "initial_fluid": fluid_names, "initial_solid": solid_names}
            else:
                try:
                    mz = self.session.settings.mesh.modify_zones
                    res = mz.deactivate_cell_zone(cell_deactivate_list=list(expected_solid))
                    excluded_note = {"attempted": True, "api": "settings.mesh.modify_zones.deactivate_cell_zone",
                                     "result": _jsonable(res)}
                except Exception as exc:  # noqa: BLE001
                    raise BackendUnsupportedAPI(
                        "settings.mesh.modify_zones.deactivate_cell_zone",
                        f"solid-zone exclusion API unavailable/failed (not skipped): {exc}") from exc
                # Re-enumerate actual solver-side cell-zone groups after the command.
                # On 2025R1 the whole "solid" settings group becomes inactive once
                # its last solid zone is deactivated (real smoke5 log:
                # "Deactivating cell zone ansr_sb." then api-get-var: the object
                # is not active for setup/cell-zone-conditions/solid).  That
                # specific response after a successful deactivation means there
                # are zero active solid zones, not an unsupported API; any other
                # enumeration error still fails closed.
                fluid_after = self._names(cz, "fluid", "cell_zone_conditions.fluid(after-deactivate)")
                solid_group_inactive = False
                try:
                    solid_after = self._names(cz, "solid", "cell_zone_conditions.solid(after-deactivate)")
                except BackendUnsupportedAPI as exc:
                    if "object is not active" in str(exc).lower():
                        solid_after = []
                        solid_group_inactive = True
                    else:
                        raise
                excluded_note["solid_group_inactive_after_deactivate"] = solid_group_inactive
                excluded_note.update({"fluid_after": fluid_after, "solid_after": solid_after})
                for n in expected_solid:
                    if n not in solid_after and n not in fluid_after:
                        zmap[n] = {"name": n, "type": "solid", "active": False,
                                   "solver_include": False, "excluded_verified": True,
                                   "present_in_active_cell_zone_lists": False}
                    else:
                        zmap[n] = {"name": n, "type": "solid", "active": True,
                                   "solver_include": True, "excluded_verified": False}
                for n in fluid_after:
                    if n not in zmap or zmap[n].get("excluded_verified") is not True:
                        zmap[n] = {"name": n, "type": "fluid", "active": True, "solver_include": True}
        return {"cell_zones": zmap, "solid_exclusion": excluded_note,
                "initial_fluid": fluid_names, "initial_solid": solid_names}

    # ---- backend methods used by runner ------------------------------
    def _fluent_launch_kwargs(self, scratch_root: Path, processor_count: int) -> Dict[str, Any]:
        """Pure launch kwargs (offline-testable).

        start_watchdog=False is deliberate: with cleanup_on_exit=True PyFluent
        otherwise starts a detached pythonw watchdog inherited into this
        run's scratch .tmp cwd.  That process is not a Fluent-named process,
        is untracked by procguard/own-extra, and can keep .tmp as its cwd for
        longer than the cleanup poll (WinError 32 on rmtree).  The B1 runner
        already owns deterministic close/reap/atexit cleanup.
        """
        timeout = _finite((self.cfg.get("solve") or {}).get("wall_clock_timeout_s")) or 300.0
        return {
            "root": str(scratch_root), "mode": "solver", "ui_mode": "no_gui",
            "precision": "double", "processor_count": int(processor_count),
            "start_timeout": min(600.0, max(1.0, float(timeout))),
            "cleanup_on_exit": True, "start_watchdog": False,
        }

    def _default_launcher(self, scratch_root: Path, processor_count: int) -> Any:
        from cfdautopipe import pyfluent_compat, solver_backend as _sb
        return _sb.launch_session(
            None, launch_fn=pyfluent_compat.launch_fluent,
            **self._fluent_launch_kwargs(scratch_root, processor_count))

    def launch(self, scratch_root: Path, processor_count: int) -> Dict[str, Any]:
        t = time.perf_counter()
        self._scratch_root = Path(scratch_root)
        self._scratch_tmp = self._scratch_root / ".tmp"
        self._abort_event.clear()
        self._launch_done.clear()
        self._launch_in_progress = True
        with self._launch_lock:
            self.abort_info = {}
        launcher = self._launcher or self._default_launcher
        try:
            sess = launcher(self._scratch_root, int(processor_count))
        except BaseException:
            self._launch_in_progress = False
            self._launch_done.set()
            raise
        late = False
        with self._launch_lock:
            if self._abort_event.is_set():
                late = True
            else:
                self.session = sess
        if late:
            info = self._close_session_direct(sess, label="late_launch_session_closed")
            with self._launch_lock:
                self.abort_info.update({"late_launch_session_reclaimed": info})
            self._launch_in_progress = False
            self._launch_done.set()
            raise RunnerFailure(STATUS_WALL_CLOCK, "LAUNCH_ABORTED_LATE_SESSION",
                                "launch completed after abort/timeout; late session reclaimed",
                                stage="managed_session.launch", detail=_jsonable(info))
        self._launched = True
        self.launch_info = {"launch_s": round(time.perf_counter() - t, 2),
                            "processor_count": int(processor_count),
                            "mode": "solver", "ui_mode": "no_gui", "precision": "double"}
        try:
            if self._abort_event.is_set():
                raise RunnerFailure(STATUS_WALL_CLOCK, "LAUNCH_ABORTED_AFTER_TRANSCRIPT",
                                    "launch abort arrived before transcript setup; session reclaimed",
                                    stage="managed_session.launch")
            # Transcript is required for real residual/failure evidence. If it is
            # unavailable, fail explicitly instead of continuing blind.
            tr = sess.transcript
            self._tr_obj = tr
            self._tr_cb = tr.register_callback(lambda m: self._tr_lines.append(str(m)))
            tr.start()
            self.launch_info["transcript_started"] = True
            if self._abort_event.is_set():
                raise RunnerFailure(STATUS_WALL_CLOCK, "LAUNCH_ABORTED_AFTER_TRANSCRIPT",
                                    "launch abort arrived during transcript setup; session reclaimed",
                                    stage="managed_session.launch")
        except BaseException as exc:
            with self._launch_lock:
                if self.session is sess:
                    self.session = None
            info = self._close_session_direct(sess, label="launch_failure_close")
            with self._launch_lock:
                self.abort_info.update({"launch_failure_reclaimed": info})
            if isinstance(exc, (BackendUnsupportedAPI, RunnerFailure)):
                raise
            raise BackendUnsupportedAPI("session.transcript.register_callback/start",
                                        f"transcript capture unavailable: {exc}") from exc
        finally:
            self._launch_in_progress = False
            self._launch_done.set()
        return dict(self.launch_info)

    def abort(self) -> None:
        """Safety abort: close current session or reap own scratch processes.

        If launch is still in flight (session None), records abort and reaps
        only Fluent/MPI processes whose cwd is this run's scratch; the launch
        worker itself re-checks the abort event on return and closes any
        late-arriving session.
        """
        self._abort_event.set()
        info: Dict[str, Any] = {"abort_requested": True, "session_was_none": False}
        try:
            with self._launch_lock:
                sess = self.session
                if sess is not None:
                    self.session = None
                else:
                    info["session_was_none"] = True
            if sess is not None:
                info["close"] = self._close_session_direct(sess, label="abort_close")
            else:
                own = self._find_own_extra()
                info["own_extra_identities"] = _jsonable(list(own.keys()))
                info["own_extra_reaped"] = _jsonable(self._reap_identities(own))
        except Exception as exc:  # noqa: BLE001
            info["abort_error"] = f"{type(exc).__name__}: {exc}"
        with self._launch_lock:
            self.abort_info.update(info)

    def load_mesh(self, mesh_file: str) -> Dict[str, Any]:
        t = time.perf_counter()
        low = mesh_file.lower()
        try:
            if low.endswith(".msh.h5") or low.endswith(".msh") or low.endswith(".msh.gz"):
                self.session.settings.file.read_mesh(file_name=mesh_file)
                method = "settings.file.read_mesh"
            elif low.endswith(".cas.h5") or low.endswith(".cas") or low.endswith(".cas.gz"):
                self.session.tui.file.read_case('"%s"' % mesh_file)
                method = "tui.file.read_case"
            else:
                raise BackendUnsupportedAPI("mesh.load_existing", f"unsupported mesh suffix: {mesh_file}")
        except BackendUnsupportedAPI:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_MESH_LOAD, "MESH_LOAD_API_ERROR",
                                f"mesh read failed: {type(exc).__name__}: {exc}") from exc
        self._mesh_loaded = True
        self._mesh_sha = sha256_file(mesh_file)
        self.load_info = {"method": method, "read_mesh_s": round(time.perf_counter() - t, 2),
                          "mesh_sha256": self._mesh_sha}
        return dict(self.load_info)

    def read_load_readback(self) -> Dict[str, Any]:
        if not self._mesh_loaded:
            return {"mesh_loaded": False, "mesh_sha256": None}
        if self._mesh_sha is None:
            self._mesh_sha = sha256_file(self.cfg["mesh"]["file"])
        rb = self._read_cell_zones()
        return {"mesh_loaded": True, "mesh_sha256": self._mesh_sha,
                "cell_zones": rb["cell_zones"], "solid_exclusion": rb["solid_exclusion"],
                "boundary_zones": self._boundary_readback()}

    def read_setup_readback(self) -> Dict[str, Any]:
        st = self.session.settings
        # ---- actual boundary families after retype/setup ----
        fams = self._bc_families()
        type_by_name = {n: self._family_type(fam) for fam, names in fams.items() for n in names}
        bmap: Dict[str, Any] = {}
        bc = st.setup.boundary_conditions
        for z in (self.cfg["roles"].get("farfield_zones") or []):
            entry: Dict[str, Any] = {"present": z in type_by_name, "type": type_by_name.get(z)}
            try:
                zs = self._st(bc.pressure_far_field[z], f"boundary_conditions.pressure_far_field[{z}]")
                mom = zs.get("momentum") if isinstance(zs.get("momentum"), Mapping) else {}
                th = zs.get("thermal") if isinstance(zs.get("thermal"), Mapping) else {}
                turb = zs.get("turbulence") if isinstance(zs.get("turbulence"), Mapping) else {}
                entry.update({
                    "mach": _finite(_unwrap(mom.get("mach_number"))),
                    "gauge_pressure": _finite(_unwrap(mom.get("gauge_pressure"))),
                    "direction": _unwrap(mom.get("flow_direction")),
                    "temperature": _finite(_unwrap(th.get("temperature"))),
                    "turbulent_viscosity_ratio": _finite(_unwrap(turb.get("turbulent_viscosity_ratio_profile",
                                                                        turb.get("turbulent_viscosity_ratio")))),
                    "turbulence_specification": _unwrap(turb.get("turbulence_specification")),
                    "raw_state": _jsonable(zs),
                })
            except BackendUnsupportedAPI as exc:
                # If actual zone is not pressure-far-field this is a live type
                # failure rather than unsupported API; record it and let gate fail.
                entry["present"] = z in type_by_name
                entry["state_error"] = str(exc)
            bmap[z] = entry
        wall_rb: Dict[str, Any] = {}
        for z in (self.cfg["roles"].get("force_wall_zones") or []):
            entry = {"present": z in type_by_name, "type": type_by_name.get(z)}
            try:
                wz = bc.wall[z]
                ws = self._st(wz, f"boundary_conditions.wall[{z}]")
                mom = ws.get("momentum") if isinstance(ws.get("momentum"), Mapping) else {}
                th = ws.get("thermal") if isinstance(ws.get("thermal"), Mapping) else {}
                entry["type"] = "wall" if z in type_by_name else entry.get("type")
                wall_rb[z] = {
                    "present": True, "type": "wall",
                    "thermal_condition": _unwrap(th.get("thermal_condition")),
                    "temperature_k": _finite(_unwrap(th.get("temperature"))),
                    "thermal_material": _unwrap(th.get("material")),
                    "wall_motion": _unwrap(mom.get("wall_motion")),
                    "rotating": _unwrap(mom.get("rotating")),
                    "relative": _unwrap(mom.get("relative")),
                    "rotation_speed_rad_s": _finite(_unwrap(mom.get("rotation_speed"))),
                    "rotation_axis_origin_m": _unwrap(mom.get("rotation_axis_origin")),
                    "rotation_axis_direction_m": _unwrap(mom.get("rotation_axis_direction")),
                    "shear_condition": _unwrap(mom.get("shear_condition")),
                    "raw_state": _jsonable(ws),
                }
            except BackendUnsupportedAPI as exc:
                wall_rb[z] = {"present": False, "type": entry.get("type"), "state_error": str(exc)}
            bmap[z] = dict(wall_rb[z])
        # ---- solver state / models / material / reference ----
        solver_state = self._st(st.setup.general.solver, "setup.general.solver")
        energy_state = self._st(st.setup.models.energy, "setup.models.energy")
        visc_state = self._st(st.setup.models.viscous, "setup.models.viscous")
        mat_name = (self.cfg.get("material_profile") or {}).get("working_fluid") or "air"
        mat_state = self._st(st.setup.materials.fluid[mat_name], f"setup.materials.fluid[{mat_name}]")
        rv_state = self._st(st.setup.reference_values, "setup.reference_values")
        mat_density = mat_state.get("density") if isinstance(mat_state.get("density"), Mapping) else {}
        mat_visc = mat_state.get("viscosity") if isinstance(mat_state.get("viscosity"), Mapping) else {}
        mat_suth = mat_visc.get("sutherland") if isinstance(mat_visc.get("sutherland"), Mapping) else {}
        material_readback: Dict[str, Any] = {
            "working_fluid": mat_name,
            "density_option": _unwrap(mat_density.get("option")),
            "viscosity_option": _unwrap(mat_visc.get("option")),
            "sutherland": _unwrap(mat_suth),
            "specific_heat": _unwrap(mat_state.get("specific_heat")),
            "thermal_conductivity": _unwrap(mat_state.get("thermal_conductivity")),
            "molecular_weight": _unwrap(mat_state.get("molecular_weight")),
            "raw_state": _jsonable(mat_state),
        }
        ref_rb: Dict[str, Any] = {}
        for k in ("area", "length", "velocity", "density", "temperature"):
            if rv_state.get(k) is not None:
                ref_rb[k] = _finite(_unwrap(rv_state.get(k)))
        ref_rb["raw_state"] = _jsonable(rv_state)
        vz = visc_state.get("model")
        return {
            "boundary_zones": bmap, "wall_conditions": wall_rb,
            "solver_state": {"type": _unwrap(solver_state.get("type")),
                             "time": _unwrap(solver_state.get("time"))},
            "energy_enabled": bool(_unwrap(energy_state.get("enabled"))),
            "viscous_model": str(_unwrap(vz) or "").lower(),
            "material_state": material_readback,
            "reference_values": ref_rb,
        }

    def setup_solver_and_time(self, model: str, time_model: str) -> Dict[str, Any]:
        from cfdautopipe import tools
        view = _SessionView(self.session)
        res = tools.set_solver_type(view, model)
        if not res.get("ok"):
            raise RunnerFailure(STATUS_SETUP_APPLY, "SOLVER_TYPE_APPLY_FAILED", str(res.get("error")))
        data = res.get("data") or {}
        if data.get("type") is None:
            raise BackendUnsupportedAPI("tools.set_solver_type", f"no verified mapping for model {model!r}: {data}")
        r2 = tools.set_solver_time(view, time_model)
        if not r2.get("ok"):
            raise RunnerFailure(STATUS_SETUP_APPLY, "SOLVER_TIME_APPLY_FAILED", str(r2.get("error")))
        return {"solver": _jsonable(res), "time": _jsonable(r2)}

    def setup_energy(self, enabled: bool) -> Dict[str, Any]:
        from cfdautopipe import tools
        res = tools.set_energy(_SessionView(self.session), bool(enabled))
        if not res.get("ok"):
            raise RunnerFailure(STATUS_SETUP_APPLY, "ENERGY_APPLY_FAILED", str(res.get("error")))
        return _jsonable(res)

    def setup_viscous(self, model: str) -> Dict[str, Any]:
        # A3-verified settings sequence on this Fluent version: set
        # setup.models.viscous.model then read the model back.
        try:
            vm = self.session.settings.setup.models.viscous
            vm.model = model
            st = vm.get_state()
        except Exception as exc:  # noqa: BLE001
            raise BackendUnsupportedAPI("setup.models.viscous.model", f"{type(exc).__name__}: {exc}") from exc
        got = _unwrap(st.get("model")) if isinstance(st, Mapping) else None
        if str(got or "").lower() != str(model).lower():
            raise RunnerFailure(STATUS_SETUP_APPLY, "VISCOUS_APPLY_VERIFY_FAILED",
                                f"viscous model set {model!r}, read back {got!r}")
        return {"ok": True, "model": got}

    def setup_material(self, fluid: Mapping[str, Any], profile: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
        st = self.session.settings
        if not isinstance(profile, Mapping):
            raise BackendUnsupportedAPI("setup.material", "explicit material profile is required; refusing silent generic fallback")
        mat_name = str(profile.get("working_fluid") or "")
        if not mat_name:
            raise RunnerFailure(STATUS_SETUP_APPLY, "MATERIAL_NAME_MISSING", "profile.material.working_fluid required")
        mat = st.setup.materials.fluid[mat_name]
        density_option = str(profile.get("density_option") or "").lower()
        if density_option != "ideal-gas":
            raise BackendUnsupportedAPI("setup.material.density", f"unsupported density_option {density_option!r}")
        try:
            mat.density.option = "ideal-gas"
            if str(profile.get("viscosity_option") or "").lower() == "sutherland":
                mat.viscosity.option = "sutherland"
            for key, node in (("specific_heat", mat.specific_heat),
                              ("thermal_conductivity", mat.thermal_conductivity)):
                if profile.get(key) is not None:
                    try:
                        node.option = "constant"
                        node.value = float(profile[key])
                    except Exception as exc:  # noqa: BLE001
                        raise BackendUnsupportedAPI(f"setup.material.{key}", f"cannot set constant: {exc}") from exc
            # Read back first: historical A3 default Sutherland coefficients already
            # equal the requested profile. Only try setters if readback mismatches.
            st_now = self._st(mat, "materials.fluid")
            suth = ((st_now.get("viscosity") or {}).get("sutherland") or {}) if isinstance(st_now.get("viscosity"), Mapping) else {}
            for key, expected in ((profile.get("sutherland") or {}).items() if isinstance(profile.get("sutherland"), Mapping) else ()):
                got = _finite(suth.get(key))
                exp = _finite(expected)
                if got is None or exp is None or abs(got - exp) > 1e-9 * max(1.0, abs(exp)):
                    try:
                        node = getattr(mat.viscosity.sutherland, key)
                        if hasattr(node, "value"):
                            node.option = "value"
                            node.value = float(expected)
                        else:
                            raise AttributeError("no .value")
                    except Exception as exc:  # noqa: BLE001
                        raise BackendUnsupportedAPI("setup.material.sutherland",
                                                    f"cannot set {key} and readback mismatch: {exc}") from exc
        except BackendUnsupportedAPI:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_SETUP_APPLY, "MATERIAL_APPLY_FAILED", f"{type(exc).__name__}: {exc}") from exc
        return {"material": mat_name, "density_option": "ideal-gas",
                "viscosity_option": str(profile.get("viscosity_option") or "").lower()}

    def setup_farfields(self, zones: Sequence[str], spec: Mapping[str, Any]) -> Dict[str, Any]:
        bc = self.session.settings.setup.boundary_conditions
        # Explicit retype/apply on every bound zone; never assume names/prefixes.
        try:
            walls = set(self._names(bc, "wall", "boundary_conditions.wall"))
            to_retype = [z for z in zones if z in walls]
            if to_retype:
                retype = bc.set_zone_type(zone_list=list(to_retype), new_type="pressure-far-field")
            else:
                retype = None
        except BackendUnsupportedAPI:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_SETUP_APPLY, "FARFIELD_RETYPE_FAILED", f"{type(exc).__name__}: {exc}") from exc
        from cfdautopipe import boundary as BND
        results: Dict[str, Any] = {"retype_result": _jsonable(retype), "zones": {}}
        for z in zones:
            sp = {"type": "pressure-far-field", "mach": spec.get("mach"),
                  "gauge_pressure": spec.get("gauge_pressure"),
                  "temperature": spec.get("temperature"), "direction": spec.get("direction"),
                  "retype": True}
            try:
                applied = BND.apply_boundary(self.session, str(z), sp)
            except Exception as exc:  # noqa: BLE001
                raise RunnerFailure(STATUS_SETUP_APPLY, "FARFIELD_APPLY_FAILED",
                                    f"{z}: {type(exc).__name__}: {exc}") from exc
            results["zones"][str(z)] = {"apply": _jsonable(applied)}
        # Turbulence viscosity ratio: A3 retype yielded 10 by default. If a
        # requested ratio is not readable/matching, the live preflight gate
        # below fails explicitly (we do not set an unverified field here).
        return results

    def setup_walls(self, wall_conditions: Mapping[str, Any]) -> Dict[str, Any]:
        if not wall_conditions:
            raise BackendUnsupportedAPI("setup.walls", "no wall conditions provided; refusing silent skip")
        bc = self.session.settings.setup.boundary_conditions
        out: Dict[str, Any] = {}
        for z, cond in wall_conditions.items():
            try:
                wz = bc.wall[str(z)]
                entry: Dict[str, Any] = {}
                th = cond.get("thermal") if isinstance(cond.get("thermal"), Mapping) else None
                if th:
                    mode = str(th.get("mode", "")).lower()
                    if mode in ("temperature", "isothermal"):
                        try:
                            wz.thermal.thermal_condition = "Temperature"
                            wz.thermal.temperature.value = float(th.get("temperature_k"))
                        except Exception as exc:  # noqa: BLE001
                            raise BackendUnsupportedAPI("wall.thermal.temperature",
                                                        f"{z}: {exc}") from exc
                    elif mode == "heat_flux":
                        try:
                            wz.thermal.thermal_condition = "Heat Flux"
                            wz.thermal.heat_flux.value = float(th.get("heat_flux_w_m2", 0.0))
                        except Exception as exc:  # noqa: BLE001
                            raise BackendUnsupportedAPI("wall.thermal.heat_flux", f"{z}: {exc}") from exc
                    elif mode == "adiabatic":
                        try:
                            wz.thermal.thermal_condition = "Heat Flux"
                            wz.thermal.heat_flux.value = 0.0
                        except Exception as exc:  # noqa: BLE001
                            raise BackendUnsupportedAPI("wall.thermal.adiabatic", f"{z}: {exc}") from exc
                    else:
                        raise BackendUnsupportedAPI("wall.thermal", f"unsupported thermal mode {mode!r}")
                mo = cond.get("motion") if isinstance(cond.get("motion"), Mapping) else None
                if mo:
                    mode = str(mo.get("mode", "")).lower()
                    mom = wz.momentum
                    if mode == "rotating":
                        try:
                            mom.wall_motion = "Moving Wall"
                            mom.relative = False
                            mom.rotating = True
                            for prop, val in (("rotation_axis_origin", list(mo.get("axis_origin_m") or [])),
                                              ("rotation_axis_direction", list(mo.get("axis_direction_m") or []))):
                                try:
                                    setattr(mom, prop, val)
                                except Exception:
                                    mom.set_state({prop: val})
                            sp = float(mo.get("angular_speed_rad_s"))
                            try:
                                mom.rotation_speed.option = "value"
                                mom.rotation_speed.value = sp
                            except Exception:
                                mom.rotation_speed = sp
                        except Exception as exc:  # noqa: BLE001
                            raise BackendUnsupportedAPI("wall.momentum.rotating", f"{z}: {exc}") from exc
                    elif mode == "stationary":
                        try:
                            mom.wall_motion = "Stationary Wall"
                        except Exception as exc:  # noqa: BLE001
                            raise BackendUnsupportedAPI("wall.momentum.stationary", f"{z}: {exc}") from exc
                    else:
                        raise BackendUnsupportedAPI("wall.motion", f"unsupported motion mode {mode!r}")
                out[str(z)] = entry
            except BackendUnsupportedAPI:
                raise
            except Exception as exc:  # noqa: BLE001
                raise RunnerFailure(STATUS_SETUP_APPLY, "WALL_APPLY_FAILED", f"{z}: {type(exc).__name__}: {exc}") from exc
        return out

    def setup_reference_values(self, reference: Mapping[str, Any]) -> Dict[str, Any]:
        rv = self.session.settings.setup.reference_values
        values = {k: float(reference[k]) for k in ("area", "length", "velocity", "density", "temperature")
                  if reference.get(k) is not None}
        if not values:
            raise BackendUnsupportedAPI("setup.reference_values", "no reference values supplied")
        try:
            rv.set_state(dict(values))
            method = "set_state"
        except Exception as exc:  # noqa: BLE001
            try:
                for k, v in values.items():
                    setattr(rv, k, v)
                method = "individual_attrs"
            except Exception as exc2:  # noqa: BLE001
                raise BackendUnsupportedAPI("setup.reference_values",
                                            f"set_state: {exc}; attrs: {exc2}") from exc2
        return {"method": method, "requested": values}

    def setup_convergence_monitors(self, convergence: Any, monitors: Any,
                                   *, stop_on_convergence: bool,
                                   stop_on_residual: bool = False) -> Dict[str, Any]:
        if not stop_on_convergence:
            return {"applied": False, "policy": "smoke_no_early_stop",
                    "requested_convergence_recorded_only": _jsonable(convergence),
                    "monitors_requested_recorded_only": _jsonable(monitors)}
        # Not used by the approved smoke (policy is stop_on_convergence=false).
        # Implement explicit unsupported if someone tries to enable early stop
        # in this hard-capped version rather than silently ignoring it.
        raise BackendUnsupportedAPI("setup.convergence_monitors",
                                    "early-stop convergence policy is not supported by B1 smoke runner")

    def initialize(self, method: str) -> Dict[str, Any]:
        from cfdautopipe import tools
        view = _SessionView(self.session)
        res = tools.initialize(view, method)
        if not res.get("ok"):
            raise RunnerFailure(STATUS_INITIALIZE, "INITIALIZE_FAILED", str(res.get("error")))
        # Live state readback is mandatory; unavailable API is explicit failure.
        try:
            st_after = self.session.solution.initialization.get_state()
        except Exception as exc:  # noqa: BLE001
            raise BackendUnsupportedAPI("solution.initialization.get_state",
                                        f"initialization readback unavailable: {exc}") from exc
        return {"ok": True, "method": method, "result": _jsonable(res),
                "state_after": _jsonable(st_after)}

    def iterate_chunk(self, n: int) -> Dict[str, Any]:
        from cfdautopipe import tools
        view = _SessionView(self.session)
        res = tools.iterate(view, int(n))
        data = res.get("data") if isinstance(res.get("data"), Mapping) else {}
        residuals = data.get("residuals") if isinstance(data.get("residuals"), Mapping) else {}
        # tools._capture_iterate parses transcript; require real parsed residuals.
        nonfinite = [eq for eq, vals in residuals.items() if any(_finite(v) is None for v in vals)]
        lines = list(self._tr_lines)
        neg_markers = ("negative volume", "negative cell volume", "non-positive volume", "invalid cell volume")
        neg = any(any(m in ln.lower() for m in neg_markers) for ln in lines)
        out = {"ok": bool(res.get("ok")), "requested": int(n), "returned": int(n),
               "residuals": _jsonable(residuals), "residual_source": data.get("residual_source") or "",
               "diverged": bool(data.get("diverged")) or (not bool(res.get("ok")) and res.get("code") == "solve_diverged"),
               "nan_or_inf": bool(nonfinite) or bool(data.get("timeout")),
               "negative_volume": bool(neg), "nonfinite_equations": nonfinite,
               "error": None if res.get("ok") else str(res.get("error") or res.get("code") or "iterate failed"),
               "code": res.get("code")}
        return out

    def _report_args(self, *, option: str, zones: Sequence[str], direction: Sequence[float],
                     center: Sequence[float], axis: Sequence[float]) -> Dict[str, Any]:
        return {"option": option, "domain": "mixture", "wall_zones": [str(z) for z in zones],
                "direction_vector": [float(x) for x in direction],
                "momentum_center": [float(x) for x in center],
                "momentum_axis": [float(x) for x in axis],
                "pressure_coordinate": "z", "coordinate_value": 0.0}

    def get_forces_raw(self, zones: Sequence[str], reference: Mapping[str, Any],
                       direction: Sequence[float], moment_center: Sequence[float],
                       moment_axis: Sequence[float]) -> Dict[str, Any]:
        args = self._report_args(option="forces", zones=zones, direction=direction,
                                 center=moment_center, axis=moment_axis)
        try:
            raw = self.session.settings.results.report.get_forces(**args)
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_FORCE_EXTRACT, "GET_FORCES_API_ERROR",
                                f"{type(exc).__name__}: {exc}") from exc
        if not isinstance(raw, Mapping) or not raw:
            raise RunnerFailure(STATUS_FORCE_EXTRACT, "GET_FORCES_EMPTY",
                                "get_forces returned no data (unsolved/invalid report)")
        return dict(raw)

    def get_moments_raw(self, zones: Sequence[str], reference: Mapping[str, Any],
                        direction: Sequence[float], moment_center: Sequence[float],
                        moment_axis: Sequence[float]) -> Dict[str, Any]:
        args = self._report_args(option="moments", zones=zones, direction=direction,
                                 center=moment_center, axis=moment_axis)
        try:
            raw = self.session.settings.results.report.get_forces(**args)
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_MOMENT_EXTRACT, "GET_MOMENTS_API_ERROR",
                                f"{type(exc).__name__}: {exc}") from exc
        if not isinstance(raw, Mapping) or not raw:
            raise RunnerFailure(STATUS_MOMENT_EXTRACT, "GET_MOMENTS_EMPTY",
                                "get_forces(moments) returned no data")
        return dict(raw)

    def save_case_data(self, case_out: str, data_out: str) -> Dict[str, Any]:
        from cfdautopipe import tools
        res = tools.write_case(self.session, case_out)
        if not res.get("ok"):
            raise RunnerFailure(STATUS_SAVE, "WRITE_CASE_DATA_FAILED", str(res.get("error")))
        return _jsonable(res)

    def cleanup(self) -> Dict[str, Any]:
        pg = self._pgmod()
        out: Dict[str, Any] = {}
        try:
            # If a launch is still in flight (e.g. after wall-clock timeout),
            # abort it and wait a bounded time for the worker to reclaim a
            # late-arriving session before scanning residue.
            if self._launch_in_progress:
                self._abort_event.set()
                waited = self._launch_done.wait(max(0.0, self._launch_abort_wait_s))
                out["launch_worker_abort_waited"] = bool(waited)
                out["launch_worker_abort_wait_s"] = self._launch_abort_wait_s
                out["launch_worker_abort_wait_timed_out"] = bool(not waited)
                if not waited:
                    own_now = self._find_own_extra()
                    out["launch_worker_late_reap"] = _jsonable(self._reap_identities(own_now))
            own_extra = self._find_own_extra()
            if self._tr_obj is not None:
                try:
                    self._tr_obj.stop()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    if self._tr_cb is not None:
                        self._tr_obj.unregister_callback(self._tr_cb)
                except Exception:  # noqa: BLE001
                    pass
            # Drop our transcript references after stopping/unregistering; no
            # file callback was requested by the runner (start() with no file),
            # so no parent-side transcript file handle should remain.
            self._tr_obj = None
            self._tr_cb = None
            with self._launch_lock:
                sess = self.session
                self.session = None
            if sess is not None:
                out["close"] = _jsonable(pg.GUARD.close(sess))
            # GUARD.close reclaims the host/cortex trees; mpiexec/hydra
            # launchers may be reparented or outside those trees.  Reap only
            # our own scratch-cwd processes captured above and re-check PID
            # identity before each termination (real smoke5 exposed this gap).
            self._sleep(0.5)
            reaped = self._reap_identities(own_extra)
            if reaped:
                out["own_extra_reaped"] = _jsonable(reaped)
                self._sleep(0.2)
            out["own_extra_identities_checked"] = _jsonable(list(own_extra.keys()))
            # Any other process whose cwd is this run's unique scratch root is
            # also ours (e.g. PyFluent's detached pythonw/cmd watchdog, which is
            # outside FLUENT_NAMES and otherwise keeps .tmp locked with
            # WinError 32).  Re-check identity immediately before termination.
            cwd_holders = self._find_scratch_cwd_holders()
            out["scratch_cwd_holder_identities_checked"] = _jsonable(list(cwd_holders.keys()))
            reaped_holders = self._reap_identities(cwd_holders)
            if reaped_holders:
                out["scratch_cwd_holders_reaped"] = _jsonable(reaped_holders)
                self._sleep(0.2)
            residue = pg.scan_residue()
            out["residue_after"] = _jsonable(residue)
            with self._launch_lock:
                in_flight = bool(self._launch_in_progress)
                if self.abort_info:
                    out["abort_info"] = _jsonable(self.abort_info)
                out["late_launch_reclaim_recorded"] = bool(
                    "late_launch_session_reclaimed" in self.abort_info)
            out["launch_worker_in_flight_at_cleanup_return"] = in_flight
            if in_flight:
                # Fail closed: a launcher worker that outlives the bounded
                # wait may still return and reclaim a late session later.
                # Do not claim cleanup is clean solely because the current
                # residue snapshot is empty; the result records the
                # unresolved in-flight state for monitoring/manual recheck.
                out["cleanup_fail_closed_reason"] = "LAUNCH_WORKER_STILL_IN_FLIGHT_AFTER_BOUNDED_WAIT"
                out["cleanup_ok"] = False
            else:
                out["cleanup_ok"] = bool(residue == [])
        except Exception as exc:  # noqa: BLE001
            out["cleanup_error"] = f"{type(exc).__name__}: {exc}"
            out["cleanup_ok"] = False
            try:
                out["residue_after"] = _jsonable(pg.scan_residue())
            except Exception:  # noqa: BLE001
                out["residue_after"] = [{"error": "residue scan failed"}]
        return out

    def transcript_text(self) -> str:
        return "\n".join(self._tr_lines)


# --------------------------------------------------------------------------
# runner implementation
# --------------------------------------------------------------------------
def _base_result(plan: Mapping[str, Any]) -> Dict[str, Any]:
    cfg = plan.get("config") or {}
    ex = cfg.get("execution") or {}
    return {
        "schema_version": B1_SCHEMA_VERSION, "ok": False, "status": "NOT_RUN",
        "error_code": None, "error": None, "stage": None,
        "trial_id": ex.get("trial_id"), "adapter_plan_sha256": plan.get("adapter_plan_sha256"),
        "solver_config_sha256": plan.get("solver_config_sha256"),
        "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY",
        "convergence_claimed": False, "iterations_requested": None,
        "iterations_effective": None, "iterations_completed": 0,
        "budget": {}, "started_at": now_iso(), "finished_at": None, "wall_time_s": None,
        "mesh": {}, "runtime_lock": None, "resources_before": None,
        "launch": None, "read_mesh": None, "timings_s": {}, "scratch": None,
        "operation_log": [], "operations_executed": [], "operations_not_executed": [],
        "load_readback": None, "preflight_readback": None, "preflight_gate": None,
        "preflight_load_gate": None, "init": None, "iteration_flags": None,
        "residual_series": {}, "residuals_final": {}, "residual_source": None,
        "raw_forces": None, "raw_moments": None, "forces": None, "moments": None,
        "save": None, "result_files": [], "cleanup": None, "cleanup_done": False,
        "postrun_gate": None, "postrun_readback": None,
        "snapshot_written": False, "snapshot_path": None, "snapshot_error": None,
        "transcript_written": False, "transcript_path": None,
        "result_path": None, "result_written": False, "result_write_error": None,
        "warnings": [], "not_claimed": ["convergence", "grid independence", "validated forces/moments", "production result"],
        "solver_version": None, "transcript_text_tail": None,
    }


def _prelaunch_failure(plan: Mapping[str, Any], failure: RunnerFailure, t0: float,
                       clock: Callable[[], float]) -> Dict[str, Any]:
    res = _base_result(plan)
    res.update({"ok": False, "status": failure.status, "error_code": failure.code,
                "error": failure.message, "stage": failure.stage,
                "detail": failure.detail, "finished_at": now_iso(),
                "wall_time_s": round(max(0.0, clock() - t0), 3)})
    return res


def _policy_check(plan: Mapping[str, Any]) -> None:
    if not isinstance(plan, Mapping) or not isinstance(plan.get("config"), Mapping):
        raise RunnerFailure(STATUS_INVALID_PLAN, "INVALID_PLAN", "adapter plan/config missing")
    if plan.get("status") != A.STATUS_PLAN_READY:
        raise RunnerFailure(STATUS_INVALID_PLAN, "PLAN_NOT_READY",
                            f"adapter plan status is {plan.get('status')!r}, expected {A.STATUS_PLAN_READY!r}",
                            detail={"issues": plan.get("issues")})
    cfg = plan["config"]
    solve = cfg.get("solve") or {}
    ex = cfg.get("execution") or {}
    roles = cfg.get("roles") or {}
    req = _finite(solve.get("max_iterations_requested"))
    cap = _finite(solve.get("max_iterations_cap"))
    eff = _finite(solve.get("max_iterations_effective"))
    timeout = _finite(solve.get("wall_clock_timeout_s"))
    procs = _finite(ex.get("processor_count"))
    if not (eff is not None and eff >= 1 and int(eff) == eff):
        raise RunnerFailure(STATUS_BUDGET_POLICY, "MISSING_EFFECTIVE_ITERATION_BUDGET",
                            f"effective iteration budget invalid: {solve.get('max_iterations_effective')!r}")
    if int(eff) > HARD_MAX_ITERATIONS:
        raise RunnerFailure(STATUS_BUDGET_POLICY, "HARD_ITERATION_CAP_EXCEEDED",
                            f"effective iterations {int(eff)} exceeds B1 smoke hard cap {HARD_MAX_ITERATIONS}")
    if req is None or int(req) < int(eff):
        raise RunnerFailure(STATUS_BUDGET_POLICY, "INVALID_REQUESTED_VS_EFFECTIVE",
                            f"requested iterations {req!r} inconsistent with effective {eff!r}")
    if cap is None or int(cap) > HARD_MAX_ITERATIONS or int(eff) > int(cap):
        raise RunnerFailure(STATUS_BUDGET_POLICY, "INVALID_POLICY_CAP",
                            f"execution cap {cap!r}/effective {eff!r} violates hard smoke cap {HARD_MAX_ITERATIONS}")
    if timeout is None or timeout <= 0 or timeout > HARD_WALL_CLOCK_S:
        raise RunnerFailure(STATUS_BUDGET_POLICY, "WALL_CLOCK_LIMIT_OUT_OF_RANGE",
                            f"wall_clock_timeout_s={timeout!r} not in (0, {HARD_WALL_CLOCK_S}]")
    if procs is None or int(procs) != HARD_PROCESSOR_COUNT:
        raise RunnerFailure(STATUS_BUDGET_POLICY, "PROCESSOR_COUNT_MISMATCH",
                            f"processor_count={procs!r}, B1 smoke requires {HARD_PROCESSOR_COUNT}")
    if solve.get("stop_on_convergence") is not False:
        raise RunnerFailure(STATUS_BUDGET_POLICY, "EARLY_STOP_MUST_BE_FALSE",
                            "B1 smoke requires stop_on_convergence=false")
    if not roles.get("farfield_zones") or not roles.get("force_wall_zones"):
        raise RunnerFailure(STATUS_INVALID_PLAN, "ROLES_MISSING", "farfield/force_wall roles missing")
    if not (cfg.get("mesh") or {}).get("file"):
        raise RunnerFailure(STATUS_INVALID_PLAN, "MESH_FILE_MISSING", "mesh file missing")
    if not ex.get("output_dir"):
        raise RunnerFailure(STATUS_INVALID_PLAN, "OUTPUT_DIR_MISSING", "output_dir missing")
    for k in ("case_out", "data_out", "snapshot_out", "transcript_out", "result_out"):
        if not ex.get(k):
            raise RunnerFailure(STATUS_INVALID_PLAN, "OUTPUT_PATH_MISSING", f"execution.{k} missing")
    if cfg.get("solve", {}).get("initialize_method", "hybrid") not in ("hybrid", "standard", "auto"):
        raise RunnerFailure(STATUS_INVALID_PLAN, "UNSUPPORTED_INIT_METHOD", "unsupported initialize_method")
    # A missing expected far-field turbulence ratio is allowed for generic
    # plans; whatever is configured is still checked by the live gate.


def _call_with_deadline(fn: Callable[[], Any], deadline: float, clock: Callable[[], float],
                        abort_fn: Optional[Callable[[], None]], stage: str) -> Any:
    remaining = deadline - clock()
    if remaining <= 0:
        if abort_fn:
            try:
                abort_fn()
            except Exception:  # noqa: BLE001
                pass
        raise RunnerFailure(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                            f"wall-clock budget exhausted before/at {stage}", stage=stage)
    box: Dict[str, Any] = {}
    err: List[BaseException] = []
    done = threading.Event()

    def work() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            err.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=work, name=f"b1-{stage}", daemon=True)
    worker.start()
    if not done.wait(max(0.0, remaining)):
        if abort_fn:
            try:
                abort_fn()
            except Exception:  # noqa: BLE001
                pass
        raise RunnerFailure(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                            f"wall-clock budget {remaining:.3f}s exceeded at {stage}", stage=stage)
    if err:
        raise err[0]
    return box.get("value")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# --------------------------------------------------------------------------
# optional live job progress (best-effort only; never affects trial results)
# --------------------------------------------------------------------------
_OP_TO_PROGRESS_STAGE: Dict[str, str] = {
    "managed_session.launch": "launch",
    "mesh.load_existing": "mesh_preflight",
    "live_preflight.zones": "mesh_preflight",
    "setup.solver_type_and_time": "setup",
    "setup.energy": "setup",
    "setup.material": "setup",
    "setup.viscous": "setup",
    "setup.boundaries_farfield": "setup",
    "setup.walls_thermal_motion": "setup",
    "setup.reference_values": "setup",
    "setup.convergence_monitors": "setup",
    "initialize": "initialize",
    "iterate_with_budget": "iterate",
    "extract_forces": "extract",
    "extract_moments": "extract",
    "save_case_data_new_paths": "save",
    "cleanup_and_residue_gate": "cleanup",
    "emit_run_snapshot": "cleanup",
}

_PROGRESS_STAGE_MESSAGES: Dict[str, str] = {
    "launch": "launching managed Fluent session",
    "mesh_preflight": "loading existing mesh",
    "setup": "applying solver setup",
    "initialize": "initializing flow field",
    "iterate": "iterating within approved budget",
    "extract": "extracting forces and moments",
    "save": "saving case and data to new paths",
    "cleanup": "cleanup, residue gate and evidence publication",
}

_PROGRESS_DIAG_LOCK = threading.Lock()
_PROGRESS_LAST_DIAGNOSTICS: Dict[str, Any] = {"job_id": None, "diagnostics": []}


def _progress_diag_entry(job_id: Any, message: Any, stage: Any = None) -> Dict[str, Any]:
    return {
        "job_id": str(job_id) if job_id else None,
        "stage": str(stage) if stage else "progress",
        "source": "progress_store",
        "message": str(message)[:600],
    }


def _publish_progress_run_diagnostics(job_id: Any,
                                      diagnostics: Sequence[Mapping[str, Any]]) -> None:
    with _PROGRESS_DIAG_LOCK:
        _PROGRESS_LAST_DIAGNOSTICS["job_id"] = str(job_id) if job_id else None
        _PROGRESS_LAST_DIAGNOSTICS["diagnostics"] = [dict(d) for d in list(diagnostics)[:100]]


def get_last_progress_diagnostics() -> Dict[str, Any]:
    """In-memory best-effort progress diagnostics from the last enabled run.

    These diagnostics never enter the runner result/snapshot and never change
    the solver status.  They exist so progress-store write failures remain
    observable without altering trial evidence.
    """
    with _PROGRESS_DIAG_LOCK:
        return {
            "job_id": _PROGRESS_LAST_DIAGNOSTICS.get("job_id"),
            "diagnostics": [dict(d) for d in _PROGRESS_LAST_DIAGNOSTICS.get("diagnostics", [])],
        }


def reset_progress_diagnostics() -> None:
    with _PROGRESS_DIAG_LOCK:
        _PROGRESS_LAST_DIAGNOSTICS["job_id"] = None
        _PROGRESS_LAST_DIAGNOSTICS["diagnostics"] = []


def _progress_stage_for(raw_stage: Any) -> Optional[str]:
    if raw_stage is None:
        return None
    s = str(raw_stage).strip()
    if not s:
        return None
    if s in ("plan", "approval", "launch", "mesh_preflight", "setup",
             "initialize", "iterate", "extract", "save", "cleanup"):
        return s
    low = s.lower()
    if low.startswith(("managed_session", "launch")):
        return "launch"
    if low.startswith(("mesh", "read_mesh", "read_load", "live_preflight")):
        return "mesh_preflight"
    if low.startswith("setup"):
        return "setup"
    if low.startswith("init"):
        return "initialize"
    if low.startswith(("iterate", "iter")):
        return "iterate"
    if low.startswith(("extract", "force", "moment")):
        return "extract"
    if low.startswith("save"):
        return "save"
    if low.startswith(("cleanup", "emit_run_snapshot", "postrun", "evidence",
                       "result", "snapshot")):
        return "cleanup"
    return None


def _progress_error_fields_from_values(*, code: Any, message: Any,
                                       raw_stage: Any) -> Dict[str, Any]:
    raw_s = str(raw_stage) if raw_stage is not None and str(raw_stage).strip() else None
    mapped = _progress_stage_for(raw_s)
    msg = str(message) if message is not None and str(message).strip() else "run failed"
    fields: Dict[str, Any] = {
        "code": str(code) if code is not None and str(code).strip() else "FAILED",
        "raw_message_sanitized": msg,
        "what_happened": msg,
    }
    if mapped:
        fields["stage"] = mapped
    if raw_s and raw_s != mapped:
        fields["technical_stage"] = raw_s
    return fields


def _progress_error_fields_from_res(res: Mapping[str, Any]) -> Dict[str, Any]:
    m = res if isinstance(res, Mapping) else {}
    return _progress_error_fields_from_values(
        code=m.get("error_code") or m.get("status") or "FAILED",
        message=m.get("error") or m.get("status") or "run failed",
        raw_stage=m.get("stage"))


def _progress_trial_output_ref(plan: Mapping[str, Any], data_root: Any) -> Optional[Dict[str, str]]:
    """Internal output reference relative to an explicit data root.

    Only a real output directory under ``<data_root>/runs/route_b`` qualifies.
    The returned value is relative POSIX text (never an absolute path) and is
    consumed only by JobStore for skip/log-tail allowlisting.
    """
    if data_root is None:
        return None
    try:
        cfg = plan.get("config") if isinstance(plan, Mapping) else None
        ex = cfg.get("execution") if isinstance(cfg, Mapping) and isinstance(cfg.get("execution"), Mapping) else {}
        raw = ex.get("output_dir")
        if not raw:
            return None
        root = Path(str(data_root)).resolve()
        out = Path(str(raw)).resolve()
        rel = out.relative_to(root)
        parts = rel.parts
        if len(parts) < 3 or parts[0].lower() != "runs" or parts[1].lower() != "route_b":
            return None
        rest = parts[2:]
        if any(p in ("", ".", "..") for p in rest):
            return None
        # Match JobStore's allowlist key: literal "runs/route_b/" prefix plus
        # the actual run directory path relative to that route root.
        return {"run_relpath": "runs/route_b/" + "/".join(rest)}
    except Exception:  # noqa: BLE001
        return None


def _build_progress_meta(plan: Mapping[str, Any], res: Mapping[str, Any], *,
                         job_id: str, heartbeat_interval_s: float,
                         job_context: Optional[Mapping[str, Any]] = None,
                         data_root: Optional[Any] = None) -> Dict[str, Any]:
    cfg = plan.get("config") if isinstance(plan, Mapping) and isinstance(plan.get("config"), Mapping) else {}
    ex = cfg.get("execution") if isinstance(cfg.get("execution"), Mapping) else {}
    trial_id = str(ex.get("trial_id") or cfg.get("name") or "b1_trial")
    trial_name = str(ex.get("trial_name") or cfg.get("name") or trial_id)
    mesh_cfg = cfg.get("mesh") if isinstance(cfg.get("mesh"), Mapping) else {}
    mesh_path = str(mesh_cfg.get("file") or "")
    mesh_sha: Any = None
    if isinstance(res, Mapping):
        mesh_res = res.get("mesh") if isinstance(res.get("mesh"), Mapping) else {}
        mesh_sha = mesh_res.get("sha256_before") or mesh_res.get("sha256_expected")
    if not mesh_sha:
        mesh_sha = mesh_cfg.get("sha256_expected")
    if isinstance(mesh_sha, str):
        mesh_sha = mesh_sha.lower()
    budget = res.get("budget") if isinstance(res, Mapping) and isinstance(res.get("budget"), Mapping) else {}
    meta: Dict[str, Any] = {
        "job_id": job_id,
        "study_id": trial_id,
        "study_title": trial_name,
        "route": "B",
        "goal_summary": (f"B1 managed smoke path for {trial_name} "
                         "(diagnostic only; convergence not claimed)"),
        "case_id": trial_id,
        "case_label": trial_name,
        "case_index": 1,
        "case_total": 1,
        "mesh": {"label": Path(mesh_path).name if mesh_path else None, "sha256": mesh_sha},
        "owner_label": "b1_runner",
        "budget_summary": dict(budget),
        "heartbeat_interval_s": float(heartbeat_interval_s),
        "initial_status": "running",
        "status": "running",
        "started_at": str((res.get("started_at") if isinstance(res, Mapping) else None) or _now()),
        "on_case_failure": "stop_study",
        "report_requested": False,
        "limitations": [
            "B1 smoke path is diagnostic-only; no convergence or validation claim",
            f"hard-capped at <= {HARD_MAX_ITERATIONS} iterations and <= {HARD_WALL_CLOCK_S:g} s wall clock",
        ],
    }
    if isinstance(job_context, Mapping):
        for k, v in job_context.items():
            if str(k) in ("job_id", "schema_version", "trial_output_ref"):
                continue
            meta[str(k)] = v
    trial_ref = _progress_trial_output_ref(plan, data_root)
    if trial_ref is not None:
        meta["trial_output_ref"] = trial_ref
    return meta


class _RunProgressRecorder:
    """Best-effort bridge between run_b1_trial milestones and ProgressWriter.

    All writer calls are swallowed/captured as local diagnostics.  Nothing in
    this class mutates the runner result, status, budget, cleanup gate or
    snapshot.  The heartbeat thread is stopped and joined before job_finished.
    """

    def __init__(self, writer: Any, *, job_id: str, operations: Sequence[str],
                 iterations_effective: Any, heartbeat_interval_s: Any,
                 diagnostics_sink: Optional[Callable[[Mapping[str, Any]], None]] = None):
        self.writer = writer
        self.job_id = str(job_id)
        iv = _finite(heartbeat_interval_s)
        self.heartbeat_interval_s = float(iv) if iv is not None and iv > 0 else 10.0
        self.diagnostics_sink = diagnostics_sink
        self.diagnostics: List[Dict[str, Any]] = []
        self._diag_lock = threading.RLock()
        self._errors_seen = 0
        self._stage_totals: Dict[str, int] = {}
        for op in operations:
            st = _OP_TO_PROGRESS_STAGE.get(str(op))
            if st:
                self._stage_totals[st] = self._stage_totals.get(st, 0) + 1
        self._stage_completed: Dict[str, int] = {}
        self._stage_started_mono: Dict[str, float] = {}
        self.started_stages: set[str] = set()
        self.finished_stages: set[str] = set()
        self.current_stage: Optional[str] = None
        eff = _finite(iterations_effective)
        self.iterations_effective = int(eff) if eff is not None and eff > 0 else 0
        self.error_emitted = False
        self.cleanup_info: Optional[Dict[str, Any]] = None
        self.artifacts: Dict[str, Dict[str, Any]] = {}
        self._hb_stop = threading.Event()
        self._hb_thread: Optional[threading.Thread] = None

    # ---- diagnostics ----------------------------------------------------
    def _note_diag(self, message: Any, stage: Any = None) -> None:
        entry = _progress_diag_entry(self.job_id, message, stage or self.current_stage or "progress")
        try:
            with self._diag_lock:
                self.diagnostics.append(entry)
                if len(self.diagnostics) > 100:
                    del self.diagnostics[:-100]
        except Exception:  # noqa: BLE001
            pass
        sink = self.diagnostics_sink
        if sink is not None:
            try:
                sink(dict(entry))
            except Exception:  # noqa: BLE001
                pass

    def _drain_writer_errors(self) -> None:
        try:
            errs = getattr(self.writer, "errors", None)
            snapshot = list(errs) if isinstance(errs, (list, tuple)) else []
        except Exception:  # noqa: BLE001
            snapshot = []
        while self._errors_seen < len(snapshot):
            msg = snapshot[self._errors_seen]
            self._errors_seen += 1
            self._note_diag(f"progress writer: {msg}", self.current_stage or "progress")

    def _safe(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if self.writer is None:
            return None
        try:
            fn = getattr(self.writer, method)
            out = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"{method}: {type(exc).__name__}: {exc}")
            out = None
        self._drain_writer_errors()
        return out

    # ---- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self.writer is None:
            return
        self._safe("job_created", status="running")
        self._safe("status_changed", "running", stage="launch",
                   message="managed B1 execution started")
        self._safe("heartbeat")
        try:
            self._hb_thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f"b1-progress-heartbeat-{self.job_id}",
                daemon=True)
            self._hb_thread.start()
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"heartbeat thread start failed: {type(exc).__name__}: {exc}")

    def _heartbeat_loop(self) -> None:
        while not self._hb_stop.wait(self.heartbeat_interval_s):
            try:
                self._safe("heartbeat")
            except Exception as exc:  # noqa: BLE001
                self._note_diag(f"heartbeat: {type(exc).__name__}: {exc}")
            if self._hb_stop.is_set():
                break

    def _stop_heartbeat(self) -> None:
        try:
            self._hb_stop.set()
        except Exception:  # noqa: BLE001
            pass
        t = self._hb_thread
        if t is not None:
            try:
                if t.is_alive():
                    t.join(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
            if t.is_alive():
                self._note_diag("heartbeat thread did not stop within join timeout")
            self._hb_thread = None
        self._drain_writer_errors()

    # ---- stages ---------------------------------------------------------
    def _stage_elapsed(self, stage: str) -> Optional[float]:
        st = self._stage_started_mono.get(stage)
        if st is None:
            return None
        return round(max(0.0, time.monotonic() - st), 3)

    def _start_stage(self, stage: str, *, progress: Optional[Mapping[str, Any]] = None,
                     message: Optional[str] = None) -> None:
        if stage in self.started_stages or stage in self.finished_stages:
            return
        self.started_stages.add(stage)
        self._stage_started_mono[stage] = time.monotonic()
        self.current_stage = stage
        self._safe("stage_started", stage, progress=progress, message=message)

    def _finish_stage(self, stage: str, status: str = "done", *,
                      duration_s: Optional[float] = None,
                      message: Optional[str] = None,
                      progress: Optional[Mapping[str, Any]] = None) -> None:
        if stage in self.finished_stages:
            return
        self.finished_stages.add(stage)
        if self.current_stage == stage:
            self.current_stage = None
        dur = duration_s if duration_s is not None else self._stage_elapsed(stage)
        self._safe("stage_finished", stage, status=status, duration_s=dur,
                   message=message, progress=progress)

    def before_op(self, op_name: Any) -> None:
        stage = _OP_TO_PROGRESS_STAGE.get(str(op_name))
        if not stage or stage in self.started_stages or stage in self.finished_stages:
            return
        msg = _PROGRESS_STAGE_MESSAGES.get(stage)
        progress: Optional[Dict[str, Any]] = None
        if stage == "iterate":
            if self.iterations_effective > 0:
                progress = {"kind": "determinate", "current": 0,
                            "target": self.iterations_effective,
                            "unit": "iterations", "message": msg}
            else:
                progress = {"kind": "indeterminate", "message": msg}
        elif stage in ("setup", "extract"):
            total = self._stage_totals.get(stage, 0)
            if total > 0:
                progress = {"kind": "determinate", "current": 0, "target": total,
                            "unit": "step", "message": msg}
            else:
                progress = {"kind": "indeterminate", "message": msg}
        else:
            progress = {"kind": "indeterminate", "message": msg}
        self._start_stage(stage, progress=progress, message=msg)

    def op_succeeded(self, op_name: Any, res: Mapping[str, Any],
                     duration_s: Optional[float] = None) -> None:
        try:
            op = str(op_name)
            stage = _OP_TO_PROGRESS_STAGE.get(op)
            if not stage:
                return
            if op == "extract_forces":
                f = res.get("forces") if isinstance(res, Mapping) else None
                if isinstance(f, Mapping) and f.get("forces_complete") is True:
                    payload = {k: _jsonable(f[k]) for k in
                               ("net_total", "net_pressure", "net_viscous", "CL", "CD",
                                "forces_complete") if k in f}
                    self._safe("sample_batch", forces=payload)
            elif op == "extract_moments":
                m = res.get("moments") if isinstance(res, Mapping) else None
                if isinstance(m, Mapping) and m.get("moments_complete") is True:
                    payload = {k: _jsonable(m[k]) for k in
                               ("net_total_moment", "net_total_moment_coeff",
                                "moments_complete") if k in m}
                    self._safe("sample_batch", moments=payload)
            elif op == "save_case_data_new_paths":
                self._collect_artifacts(res, roles=("case", "data"))
            if stage in self.finished_stages:
                return
            self._stage_completed[stage] = self._stage_completed.get(stage, 0) + 1
            completed = self._stage_completed[stage]
            total = max(1, self._stage_totals.get(stage, 1))
            dur = duration_s if duration_s is not None else self._stage_elapsed(stage)
            if stage == "cleanup":
                self._safe("stage_progress", "cleanup",
                           progress={"kind": "indeterminate",
                                     "message": "cleanup complete; publishing evidence"})
                return
            if stage == "iterate":
                self._finish_stage("iterate", "done", duration_s=dur,
                                   message="authorized iteration budget completed")
                return
            if stage == "launch":
                self._finish_stage("launch", "done", duration_s=dur,
                                   message="managed session launched")
                return
            if stage == "initialize":
                self._finish_stage("initialize", "done", duration_s=dur,
                                   message="flow field initialized")
                return
            if stage == "save":
                self._safe("stage_progress", "save",
                           progress={"kind": "indeterminate",
                                     "message": "case and data saved to new paths"},
                           message="save complete")
                self._finish_stage("save", "done", duration_s=dur,
                                   message="case and data saved")
                return
            if stage in ("mesh_preflight", "setup", "extract"):
                prog = {"kind": "determinate", "current": min(completed, total),
                        "target": total, "unit": "step", "message": f"{op} completed"}
                self._safe("stage_progress", stage, progress=prog,
                           message=f"{op} completed")
                if completed >= total:
                    self._finish_stage(stage, "done", duration_s=dur,
                                       message=f"{_PROGRESS_STAGE_MESSAGES.get(stage, stage)} completed",
                                       progress=prog)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"op_succeeded: {type(exc).__name__}: {exc}")

    # ---- iterations and samples ----------------------------------------
    def _emit_iteration_samples(self, residuals: Any, base_iteration: int) -> None:
        if not isinstance(residuals, Mapping) or not residuals:
            return
        clean: Dict[str, List[Any]] = {}
        max_len = 0
        for eq, vals in residuals.items():
            if isinstance(vals, (list, tuple)) and vals:
                seq = list(vals)
                clean[str(eq)] = seq
                max_len = max(max_len, len(seq))
        if max_len <= 0:
            return
        base = max(1, int(base_iteration))
        for j in range(max_len):
            row: Dict[str, List[float]] = {}
            for eq, vals in clean.items():
                if j < len(vals):
                    f = _finite(vals[j])
                    if f is not None:
                        row[eq] = [float(f)]
            if row:
                self._safe("sample_batch", residuals=row, iteration=base + j)

    def iteration_chunk_completed(self, residuals: Any, base_iteration: int,
                                  done: Any, effective: Any) -> None:
        try:
            self._emit_iteration_samples(residuals, base_iteration)
            d = int(done)
            eff = int(effective)
            self._safe("stage_progress", "iterate",
                       progress={"kind": "determinate", "current": d, "target": eff,
                                 "unit": "iterations",
                                 "message": f"{d}/{eff} iterations completed"})
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"iteration_chunk_completed: {type(exc).__name__}: {exc}")

    def iteration_chunk_partial(self, residuals: Any, base_iteration: int) -> None:
        try:
            self._emit_iteration_samples(residuals, base_iteration)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"iteration_chunk_partial: {type(exc).__name__}: {exc}")

    def note_diagnostic(self, message: Any, stage: Any = None) -> None:
        """Record a local progress diagnostic without touching trial results."""
        try:
            self._note_diag(message, stage or "iterate")
        except Exception:  # noqa: BLE001
            pass

    def sample_live_probe(self, *, forces: Optional[Mapping[str, Any]] = None,
                          moments: Optional[Mapping[str, Any]] = None,
                          iteration: Optional[int] = None) -> None:
        """Best-effort incremental force/moment sample tied to a real step."""
        try:
            it: Optional[int]
            try:
                it = int(iteration) if iteration is not None else None
            except (TypeError, ValueError):
                it = None
            if forces is not None:
                self._safe("sample_batch", forces=forces, iteration=it)
            if moments is not None:
                self._safe("sample_batch", moments=moments, iteration=it)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"sample_live_probe: {type(exc).__name__}: {exc}")

    # ---- failures / cleanup / artifacts --------------------------------
    def _emit_error_event(self, fields: Mapping[str, Any]) -> None:
        if self.error_emitted:
            return
        self.error_emitted = True
        code = str(fields.get("code") or "FAILED")
        message = str(fields.get("raw_message_sanitized")
                      or fields.get("what_happened") or "run failed")
        technical = fields.get("technical_stage")
        mapped = fields.get("stage") or _progress_stage_for(technical)
        kwargs: Dict[str, Any] = {}
        if mapped:
            kwargs["stage"] = mapped
        if technical and str(technical) != str(mapped):
            kwargs["technical_stage"] = str(technical)
        self._safe("error", code, message, **kwargs)

    def fail(self, failure: Any) -> None:
        try:
            status = getattr(failure, "status", None)
            code = getattr(failure, "code", None) or status or "FAILED"
            message = getattr(failure, "message", None) or str(failure) or "run failed"
            raw_stage = getattr(failure, "stage", None)
            fields = _progress_error_fields_from_values(
                code=code, message=message, raw_stage=raw_stage)
            self._emit_error_event(fields)
            if self.current_stage is not None:
                self._finish_stage(self.current_stage, "failed",
                                   message=str(fields.get("raw_message_sanitized") or message))
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"fail: {type(exc).__name__}: {exc}")

    def before_failure_cleanup(self, failure: Any) -> None:
        try:
            if failure is None:
                return
            if "cleanup" in self.started_stages or "cleanup" in self.finished_stages:
                return
            self._start_stage(
                "cleanup",
                progress={"kind": "indeterminate",
                          "message": "failure cleanup, residue gate and scratch removal"},
                message="cleanup after failure")
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"before_failure_cleanup: {type(exc).__name__}: {exc}")

    def cleanup_observed(self, combined: Any, failure_path: bool) -> None:
        try:
            m = combined if isinstance(combined, Mapping) else {}
            cleanup_ok = m.get("cleanup_ok") is True
            session_ok = m.get("session_cleanup_ok") is True
            scratch_ok = m.get("scratch_cleaned") is True
            residue = m.get("residue_after")
            residue_count = len(residue) if isinstance(residue, (list, tuple)) else 0
            note = (f"session_cleanup_ok={bool(session_ok)}; "
                    f"scratch_cleaned={bool(scratch_ok)}; residue_count={int(residue_count)}")
            info = {"status": "done" if cleanup_ok else "failed",
                    "cleanup_ok": bool(cleanup_ok),
                    "residue_count": int(residue_count), "note": note}
            self.cleanup_info = info
            self._safe("cleanup", status=info["status"], cleanup_ok=info["cleanup_ok"],
                       residue_count=info["residue_count"], note=note)
            if failure_path and "cleanup" in self.started_stages \
                    and "cleanup" not in self.finished_stages:
                self._finish_stage("cleanup", info["status"], message=note)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"cleanup_observed: {type(exc).__name__}: {exc}")

    @staticmethod
    def _valid_sha(value: Any) -> Optional[str]:
        if isinstance(value, str) and len(value) == 64 \
                and all(ch in "0123456789abcdefABCDEF" for ch in value):
            return value.lower()
        return None

    def _artifact_for(self, aid: str, kind: str, path_value: Any,
                      sha_hint: Any = None) -> Optional[Dict[str, Any]]:
        if not path_value:
            return None
        try:
            p = Path(str(path_value))
            if p.is_symlink() or not p.is_file():
                return None
            st = p.stat()
            if st.st_size <= 0:
                return None
            sha = self._valid_sha(sha_hint)
            if sha is None:
                sha = sha256_file(p).lower()
            return {"id": str(aid), "label": p.name[:180], "kind": kind,
                    "status": "ready", "bytes": int(st.st_size),
                    "sha256": sha, "verified": True}
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"artifact {aid}: {type(exc).__name__}: {exc}")
            return None

    def _remember_artifact(self, art: Optional[Mapping[str, Any]]) -> None:
        if not isinstance(art, Mapping):
            return
        aid = str(art.get("id") or "")
        if not aid or aid in self.artifacts:
            return
        item = dict(art)
        self.artifacts[aid] = item
        self._safe("artifact_available", dict(item))

    def _collect_artifacts(self, res: Any,
                           roles: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        if not isinstance(res, Mapping):
            return list(self.artifacts.values())
        allowed = set(roles) if roles is not None else None
        result_files = res.get("result_files") if isinstance(res.get("result_files"), list) else []
        if allowed is None or "case" in allowed or "data" in allowed:
            for rec in result_files:
                if not isinstance(rec, Mapping):
                    continue
                role = str(rec.get("role") or "")
                if role not in ("case", "data"):
                    continue
                if allowed is not None and role not in allowed:
                    continue
                self._remember_artifact(
                    self._artifact_for(role, role, rec.get("path"), rec.get("sha256")))
        if allowed is None:
            for flag, key, kind in (
                    ("transcript_written", "transcript_path", "transcript"),
                    ("snapshot_written", "snapshot_path", "snapshot"),
                    ("result_written", "result_path", "result")):
                if res.get(flag) is True:
                    self._remember_artifact(
                        self._artifact_for(kind, kind, res.get(key), None))
        return list(self.artifacts.values())

    def _cleanup_info_from_res(self, res: Any) -> Dict[str, Any]:
        if self.cleanup_info is not None:
            return dict(self.cleanup_info)
        m = res if isinstance(res, Mapping) else {}
        c = m.get("cleanup") if isinstance(m.get("cleanup"), Mapping) else {}
        residue = c.get("residue_after") if isinstance(c.get("residue_after"), (list, tuple)) else []
        cleanup_ok = c.get("cleanup_ok") is True
        session_ok = c.get("session_cleanup_ok") is True
        scratch_ok = c.get("scratch_cleaned") is True
        rc = len(residue)
        return {
            "status": "done" if cleanup_ok else "failed",
            "cleanup_ok": bool(cleanup_ok),
            "residue_count": int(rc),
            "note": (f"session_cleanup_ok={bool(session_ok)}; "
                     f"scratch_cleaned={bool(scratch_ok)}; residue_count={int(rc)}"),
        }

    # ---- terminal record ------------------------------------------------
    def finish(self, res: Any) -> None:
        try:
            self._stop_heartbeat()
            if self.writer is None:
                return
            m = res if isinstance(res, Mapping) else {}
            ok = m.get("ok") is True and m.get("status") == STATUS_OK
            raw_warnings = m.get("warnings")
            warnings: List[Any] = []
            if isinstance(raw_warnings, (list, tuple)):
                warnings = [w for w in list(raw_warnings)
                            if w is not None and (not isinstance(w, str) or w.strip())]
            error_fields: Optional[Dict[str, Any]] = None
            if not ok:
                error_fields = _progress_error_fields_from_res(m)
                self._emit_error_event(error_fields)
                if self.current_stage is not None:
                    self._finish_stage(
                        self.current_stage, "failed",
                        message=str(error_fields.get("raw_message_sanitized") or "run failed"))
            elif self.current_stage is not None:
                msg = ("cleanup complete; evidence published"
                       if self.current_stage == "cleanup" else "stage completed")
                self._finish_stage(self.current_stage, "done", message=msg)
            self._collect_artifacts(m)
            artifacts = [dict(a) for a in self.artifacts.values()]
            status = "failed" if not ok else (
                "completed_with_warnings" if warnings else "completed")
            vlevel = m.get("verification_level")
            conv = m.get("convergence_claimed") is True
            if not ok:
                grade = "none"
            else:
                vup = str(vlevel or "").upper()
                if "DIAGNOSTIC" in vup or "SMOKE" in vup or m.get("status") == STATUS_OK:
                    grade = "diagnostic_only"
                elif conv:
                    grade = "converged_unvalidated"
                else:
                    grade = "unconverged"
            outcome = {"grade": grade, "convergence_claimed": bool(conv),
                       "verification_level": vlevel}
            ic_raw = _finite(m.get("iterations_completed"))
            ic = int(ic_raw) if ic_raw is not None and ic_raw >= 0 and float(ic_raw).is_integer() else 0
            finished_at = m.get("finished_at") if isinstance(m.get("finished_at"), str) and m.get("finished_at").strip() else None
            elapsed = m.get("wall_time_s") if _finite(m.get("wall_time_s")) is not None else None
            self._safe(
                "job_finished", status, outcome=outcome, warnings=warnings,
                cleanup=self._cleanup_info_from_res(m), artifacts=artifacts,
                iterations_completed=ic, finished_at=finished_at,
                elapsed_s=elapsed, error=error_fields if not ok else None)
        except Exception as exc:  # noqa: BLE001
            self._note_diag(f"finish: {type(exc).__name__}: {exc}")
        finally:
            self._stop_heartbeat()
            self._drain_writer_errors()
            try:
                _publish_progress_run_diagnostics(self.job_id, self.diagnostics)
            except Exception:  # noqa: BLE001
                pass


def _maybe_start_run_progress(
        plan: Mapping[str, Any], res: Mapping[str, Any], *,
        operations: Sequence[str], iterations_effective: Any,
        progress_factory: Optional[Callable[..., Any]],
        progress_writer: Optional[Any],
        progress_enabled: Optional[bool],
        auto_enable: bool,
        heartbeat_interval_s: Any,
        job_context: Optional[Mapping[str, Any]],
        diagnostics_sink: Optional[Callable[[Mapping[str, Any]], None]],
        data_root: Any = None) -> Optional[_RunProgressRecorder]:
    """Create the live progress writer only after real execution is about to start.

    Any failure here is captured as a local diagnostic and returns ``None``;
    it can never change the trial result.
    """
    if progress_enabled is False:
        return None
    if progress_enabled is None:
        enabled = bool(progress_writer is not None or progress_factory is not None or auto_enable)
    else:
        enabled = bool(progress_enabled)
    if not enabled:
        return None
    reset_progress_diagnostics()
    job_id: Optional[str] = None
    try:
        if not operations:
            return None
        from cfdautopipe import job_progress as JP
        iv = _finite(heartbeat_interval_s)
        iv = float(iv) if iv is not None and iv > 0 else 10.0
        root = Path(str(data_root)).resolve() if data_root is not None else DATA_ROOT.resolve()
        writer: Any = progress_writer
        if writer is not None:
            job_id = str(getattr(writer, "job_id", "") or JP.new_job_id("b1"))
            _build_progress_meta(plan, res, job_id=job_id,
                                 heartbeat_interval_s=iv, job_context=job_context,
                                 data_root=root)
        elif progress_factory is not None:
            job_id = JP.new_job_id("b1")
            meta = _build_progress_meta(plan, res, job_id=job_id,
                                        heartbeat_interval_s=iv, job_context=job_context,
                                        data_root=root)
            try:
                writer = progress_factory(dict(meta))
            except TypeError as first_exc:
                try:
                    writer = progress_factory()
                except Exception:
                    raise first_exc
            if writer is None:
                entry = _progress_diag_entry(job_id, "progress factory returned None", "progress_init")
                _publish_progress_run_diagnostics(job_id, [entry])
                return None
            job_id = str(getattr(writer, "job_id", "") or job_id)
        else:
            store = JP.resolve_store_dir()
            last_exc: Optional[BaseException] = None
            for _attempt in range(4):
                job_id = JP.new_job_id("b1")
                meta = _build_progress_meta(plan, res, job_id=job_id,
                                            heartbeat_interval_s=iv, job_context=job_context,
                                            data_root=root)
                try:
                    writer = JP.ProgressWriter(store, meta=meta, strict=False)
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    try:
                        if (store / job_id).exists():
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                    break
            if writer is None:
                if last_exc is not None:
                    entry = _progress_diag_entry(
                        job_id, f"ProgressWriter init failed: {type(last_exc).__name__}: {last_exc}",
                        "progress_init")
                    _publish_progress_run_diagnostics(job_id, [entry])
                    if diagnostics_sink is not None:
                        try:
                            diagnostics_sink(dict(entry))
                        except Exception:  # noqa: BLE001
                            pass
                return None
        rec = _RunProgressRecorder(
            writer, job_id=str(job_id or ""), operations=operations,
            iterations_effective=iterations_effective,
            heartbeat_interval_s=iv, diagnostics_sink=diagnostics_sink)
        rec.start()
        _publish_progress_run_diagnostics(rec.job_id, rec.diagnostics)
        return rec
    except Exception as exc:  # noqa: BLE001
        try:
            entry = _progress_diag_entry(
                job_id, f"progress init failed: {type(exc).__name__}: {exc}", "progress_init")
            _publish_progress_run_diagnostics(job_id, [entry])
            if diagnostics_sink is not None:
                try:
                    diagnostics_sink(dict(entry))
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        return None


def run_b1_trial(plan: Mapping[str, Any], *,
                 backend_factory: Optional[Callable[[], Any]] = None,
                 lock_factory: Optional[Callable[[], Any]] = None,
                 resource_checker: Optional[Callable[[], Mapping[str, Any]]] = None,
                 temp_base: Optional[Any] = None,
                 data_root: Optional[Any] = None,
                 snapshot_writer: Optional[Callable[..., str]] = None,
                 result_writer: Optional[Callable[[Path, Mapping[str, Any]], None]] = None,
                 publish_replace_fn: Optional[Callable[[str, str], None]] = None,
                 allowed_output_roots: Optional[Sequence[Any]] = None,
                 scratch_cleaner: Optional[Callable[[Path], Mapping[str, Any]]] = None,
                 scratch_cleanup_attempts: int = SCRATCH_CLEANUP_ATTEMPTS,
                 scratch_cleanup_delays: Sequence[float] = SCRATCH_CLEANUP_DELAYS_S,
                 clock: Callable[[], float] = time.monotonic,
                 transcript_suffix: str = TRANSCRIPT_SUFFIX,
                 progress_factory: Optional[Callable[..., Any]] = None,
                 progress_enabled: Optional[bool] = None,
                 progress_heartbeat_interval_s: float = 10.0,
                 progress_writer: Optional[Any] = None,
                 progress_writer_factory: Optional[Callable[..., Any]] = None,
                 enable_progress: Optional[bool] = None,
                 job_context: Optional[Mapping[str, Any]] = None,
                 progress_diagnostics_sink: Optional[Callable[[Mapping[str, Any]], None]] = None,
                 live_per_iteration_results: Optional[bool] = None,
                 live_force_moment_probes: Optional[bool] = None
                 ) -> Dict[str, Any]:
    """Execute one approved B1 smoke according to an adapter plan.

    Dependency injection hooks (all optional) exist for offline mock tests:
    backend_factory(), lock_factory(), resource_checker(), temp_base,
    snapshot_writer(cfg, snapshot, path=...), result_writer(path, dict),
    publish_replace_fn(src, dst) for staged success/failure evidence publication,
    allowed_output_roots, scratch_cleaner.
    Real defaults use PyFluentBackend, runtime_lock, resources, run_snapshot.

    ``live_per_iteration_results`` defaults to None, which enables one-step
    iteration with immediate progress samples only on the real default backend
    path when progress is active (the real CLI default).  Mock/injected-backend
    calls keep the legacy chunked path unless explicitly set to True; False
    always forces the legacy chunked path.  ``live_force_moment_probes``
    defaults to OFF (None/False): the live path then streams only the real
    per-step residual samples and the unchanged final extract_forces /
    extract_moments operations remain the sole canonical force/moment source.
    Only explicit True enables the EXPERIMENTAL between-step force/moment
    probes.  Those probes call the real Fluent results-report API synchronously
    between iterations, are NOT validated against real Fluent, cannot be
    safely preempted, can consume wall-clock time and may cause the outer
    deadline gate to fail-closed; they MUST NOT be enabled for protected real
    smoke runs.
    """
    t0 = clock()
    real_backend_default = backend_factory is None
    requested_progress = progress_enabled if progress_enabled is not None else enable_progress
    effective_progress_factory = progress_factory or progress_writer_factory
    run_data_root = Path(str(data_root)).resolve() if data_root is not None else DATA_ROOT.resolve()
    started_at = now_iso()
    res = _base_result(plan)
    res["started_at"] = started_at
    try:
        _policy_check(plan)
    except RunnerFailure as exc:
        return _prelaunch_failure(plan, exc, t0, clock)
    cfg = plan["config"]
    roles = cfg["roles"]
    solve = cfg["solve"]
    ex = cfg["execution"]
    paths = _output_paths(plan)
    out_dir = paths["output_dir"]
    res.update({"iterations_requested": solve.get("max_iterations_requested"),
                "iterations_effective": solve.get("max_iterations_effective"),
                "budget": {"requested": solve.get("max_iterations_requested"),
                           "cap": solve.get("max_iterations_cap"),
                           "effective": solve.get("max_iterations_effective"),
                           "chunk_size": solve.get("chunk_size"),
                           "wall_clock_timeout_s": solve.get("wall_clock_timeout_s"),
                           "processor_count": ex.get("processor_count"),
                           "stop_on_convergence": False, "hard_max_iterations": HARD_MAX_ITERATIONS,
                           "hard_wall_clock_s": HARD_WALL_CLOCK_S}})
    deadline = t0 + float(solve["wall_clock_timeout_s"])
    # ---- pre-launch source/refusal guards (NO outputs created) ----------
    try:
        allowed_roots = [Path(str(x)) for x in (allowed_output_roots
                                                if allowed_output_roots is not None
                                                else DEFAULT_ALLOWED_OUTPUT_ROOTS)]
        if not any(_path_within(out_dir, root, allow_equal=False) for root in allowed_roots):
            raise RunnerFailure(STATUS_OUTPUT_POLICY, "OUTPUT_OUTSIDE_ALLOWED_ROOT",
                                f"output_dir {out_dir} is outside allowed root(s) {[str(x) for x in allowed_roots]}",
                                stage="prelaunch_guard",
                                detail={"output_dir": str(out_dir), "allowed_roots": [str(x) for x in allowed_roots]})
        for key in ("case_out", "data_out", "snapshot_out", "transcript_out", "result_out"):
            if not _path_within(paths[key], out_dir, allow_equal=False):
                raise RunnerFailure(STATUS_OUTPUT_POLICY, "OUTPUT_PATH_OUTSIDE_OUTPUT_DIR",
                                    f"{key}={paths[key]} is not inside output_dir {out_dir}",
                                    stage="prelaunch_guard")
        if out_dir.is_symlink():
            raise RunnerFailure(STATUS_REFUSED_EXISTING_OUTPUT, "OUTPUT_DIR_SYMLINK_REFUSED",
                                f"refusing symlink output_dir: {out_dir}", stage="prelaunch_guard")
        if out_dir.exists():
            if not out_dir.is_dir():
                raise RunnerFailure(STATUS_REFUSED_EXISTING_OUTPUT, "OUTPUT_DIR_NOT_DIRECTORY",
                                    f"output_dir exists but is not a directory: {out_dir}", stage="prelaunch_guard")
            try:
                if any(out_dir.iterdir()):
                    raise RunnerFailure(STATUS_REFUSED_EXISTING_OUTPUT, "OUTPUT_DIR_NOT_EMPTY",
                                        f"refusing existing non-empty output_dir: {out_dir}", stage="prelaunch_guard",
                                        detail={"output_dir": str(out_dir)})
            except OSError as exc:
                raise RunnerFailure(STATUS_REFUSED_EXISTING_OUTPUT, "OUTPUT_DIR_UNREADABLE",
                                    f"cannot verify output_dir emptiness: {out_dir}: {exc}", stage="prelaunch_guard") from exc
        existing = [str(p) for k, p in paths.items() if k != "output_dir" and (p.exists() or p.is_symlink())]
        if existing:
            raise RunnerFailure(STATUS_REFUSED_EXISTING_OUTPUT, "EXISTING_OUTPUTS",
                                f"refusing to overwrite existing output(s): {existing}", stage="prelaunch_guard",
                                detail={"existing": existing})
        mesh_path = Path(str(cfg["mesh"]["file"]))
        if not mesh_path.is_file():
            raise RunnerFailure(STATUS_MESH_LOAD, "MESH_FILE_NOT_FOUND",
                                f"source mesh not found: {mesh_path}", stage="prelaunch_guard")
        actual_sha = sha256_file(mesh_path)
        exp_sha = str(cfg["mesh"].get("sha256_expected") or "").upper()
        res["mesh"] = {"file": str(mesh_path), "sha256_before": actual_sha,
                       "sha256_expected": exp_sha or None, "bytes_before": mesh_path.stat().st_size}
        if exp_sha and actual_sha != exp_sha:
            raise RunnerFailure(STATUS_MESH_SHA, "MESH_SHA_MISMATCH",
                                "source mesh SHA does not match adapter pinned expected SHA",
                                stage="prelaunch_guard",
                                detail={"expected": exp_sha, "actual": actual_sha})
    except RunnerFailure as exc:
        exc.stage = exc.stage or "prelaunch_guard"
        return _prelaunch_failure(plan, exc, t0, clock)

    backend: Any = None
    lock_cm: Any = None
    lock_entered = False
    scratch_root: Optional[Path] = None
    scratch_tmp: Optional[Path] = None
    old_env: Dict[str, Optional[str]] = {}
    old_cwd: Optional[str] = None
    op_name: Optional[str] = None
    operations = list(plan.get("operations") or [])
    executed: List[str] = []
    backend_cleanup_result: Optional[Dict[str, Any]] = None
    scratch_cleanup_result: Optional[Dict[str, Any]] = None
    env_cwd_restored = False
    failure: Optional[RunnerFailure] = None
    progress: Optional[_RunProgressRecorder] = None
    snapshot_published = False
    snapshot_publish_failed = False
    snap_staging_pending: Optional[Path] = None
    snap_staging_original: Optional[Path] = None
    snap_pending_path: Optional[Path] = None
    res["operations_not_executed"] = [o["op"] for o in operations]

    def abort_backend() -> None:
        if backend is not None and hasattr(backend, "abort"):
            try:
                backend.abort()
            except Exception:  # noqa: BLE001
                pass

    def timed(fn: Callable[[], Any], stage: str) -> Any:
        return _call_with_deadline(fn, deadline, clock, abort_backend, stage)

    def require_time(stage: str) -> None:
        if clock() >= deadline:
            raise RunnerFailure(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                                f"overall wall-clock budget exhausted before/at {stage}",
                                stage=stage, detail={"elapsed_s": round(clock() - t0, 3),
                                                     "limit_s": float(solve["wall_clock_timeout_s"])})

    def restore_env_cwd() -> None:
        nonlocal env_cwd_restored
        if env_cwd_restored:
            return
        cwd_error: Optional[str] = None
        env_errors: List[str] = []
        if old_cwd is not None:
            try:
                os.chdir(old_cwd)
            except OSError as exc:  # noqa: PERF203
                cwd_error = f"{type(exc).__name__}: {exc}"
        for k, v in old_env.items():
            try:
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            except Exception as exc:  # noqa: BLE001
                env_errors.append(f"{k}: {type(exc).__name__}: {exc}")
        try:
            cwd_after = os.getcwd()
        except OSError as exc:  # noqa: PERF203
            cwd_after = None
            if cwd_error is None:
                cwd_error = f"getcwd: {type(exc).__name__}: {exc}"
        cwd_ok = bool(old_cwd is None or (
            cwd_after is not None and
            os.path.normcase(os.path.abspath(cwd_after)) == os.path.normcase(os.path.abspath(old_cwd))))
        res["env_restore"] = {
            "old_cwd": old_cwd,
            "cwd_after": cwd_after,
            "cwd_restored": cwd_ok,
            "cwd_error": cwd_error,
            "env_restored": not env_errors,
            "env_restore_errors": env_errors,
        }
        # If cwd could not be restored, do not mark it done: the finally pass
        # retries once more and diagnostics will show the runner itself as a
        # scratch cwd holder rather than silently hiding a WinError 32 cause.
        env_cwd_restored = bool(cwd_ok)

    def refresh_cleanup_evidence() -> Dict[str, Any]:
        combined: Dict[str, Any] = dict(backend_cleanup_result or {})
        session_ok = bool(combined.get("cleanup_ok") is True and combined.get("residue_after") == [])
        combined["session_cleanup_ok"] = session_ok
        if scratch_cleanup_result is not None:
            combined["scratch_cleanup"] = _jsonable(scratch_cleanup_result)
            combined["scratch_cleaned"] = bool(scratch_cleanup_result.get("cleaned") is True)
        else:
            combined["scratch_cleaned"] = False
        combined["cleanup_ok"] = bool(session_ok and combined.get("scratch_cleaned") is True)
        res["cleanup"] = _jsonable(combined)
        return combined

    def do_backend_cleanup(failure_path: bool = False) -> None:
        nonlocal backend_cleanup_result
        if backend_cleanup_result is not None or backend is None:
            return
        try:
            got = backend.cleanup()
            backend_cleanup_result = dict(got) if isinstance(got, Mapping) else {
                "cleanup_ok": False, "error": "cleanup returned non-mapping"}
        except Exception as exc:  # noqa: BLE001
            backend_cleanup_result = {"cleanup_ok": False, "error": f"{type(exc).__name__}: {exc}"}
        res["cleanup_done"] = True
        if failure_path:
            res["cleanup_after_failure"] = True
        refresh_cleanup_evidence()

    def do_scratch_cleanup() -> None:
        nonlocal scratch_cleanup_result
        if scratch_cleanup_result is not None or scratch_root is None:
            return
        restore_env_cwd()
        try:
            if scratch_cleaner is not None:
                got = scratch_cleaner(scratch_root)
            else:
                got = _cleanup_scratch_dir(scratch_root, attempts=scratch_cleanup_attempts,
                                           delays=scratch_cleanup_delays)
            out = dict(got) if isinstance(got, Mapping) else {
                "cleaned": False, "attempts": 0, "errors": ["scratch_cleaner returned non-mapping"]}
        except Exception as exc:  # noqa: BLE001
            out = {"cleaned": False, "attempts": 0, "errors": [f"{type(exc).__name__}: {exc}"]}
        out["root"] = str(scratch_root)
        out["cleaned"] = bool(out.get("cleaned") is True and not scratch_root.exists() and not scratch_root.is_symlink())
        out["errors"] = list(out.get("errors") or [])
        if not out["cleaned"]:
            # Non-destructive diagnostics for the next real failure: identifies
            # any cwd-holder (including runner PID if cwd restore failed) and
            # remaining files/dirs.  Never changes cleanup_ok or status.
            out["lock_diagnostics"] = _jsonable(_scratch_lock_diagnostics(scratch_root))
        scratch_cleanup_result = out
        if isinstance(res.get("scratch"), Mapping):
            res["scratch"].update({"cleaned": out["cleaned"], "cleanup_attempts": out.get("attempts"),
                                   "cleanup_errors": out["errors"]})
            if out.get("lock_diagnostics") is not None:
                res["scratch"]["lock_diagnostics"] = out["lock_diagnostics"]
        refresh_cleanup_evidence()

    def release_lock_or_fail() -> None:
        nonlocal lock_entered
        if not lock_entered or lock_cm is None:
            return
        try:
            lock_cm.__exit__(None, None, None)
            lock_entered = False
            res["runtime_lock"]["released"] = True
        except Exception as exc:  # noqa: BLE001
            lock_entered = False
            res["runtime_lock"]["released"] = False
            res["runtime_lock"]["release_error"] = f"{type(exc).__name__}: {exc}"
            raise RunnerFailure(STATUS_LOCK_RELEASE, "RUNTIME_LOCK_RELEASE_FAILED",
                                f"runtime lock release failed: {type(exc).__name__}: {exc}",
                                stage="runtime_lock_release",
                                detail={"runtime_lock": _jsonable(res.get("runtime_lock"))}) from exc

    try:
        # ---- managed session lock/resources/scratch ---------------------
        if lock_factory is None:
            from cfdautopipe import runtime_lock
            lock_factory = lambda: runtime_lock.acquire("route-b-b1-smoke")
        try:
            lock_cm = lock_factory()
            lock_info = lock_cm.__enter__()
            lock_entered = True
            res["runtime_lock"] = {"acquired": True, "info": _jsonable(lock_info)}
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__
            if "Busy" in name or "locked" in str(exc).lower() or "已有" in str(exc):
                return _prelaunch_failure(plan, RunnerFailure(STATUS_LOCK_BUSY, "RUNTIME_LOCK_BUSY",
                                                              f"{name}: {exc}", stage="managed_session.launch"), t0, clock)
            return _prelaunch_failure(plan, RunnerFailure(STATUS_LOCK_BUSY, "RUNTIME_LOCK_ERROR",
                                                          f"{name}: {exc}", stage="managed_session.launch"), t0, clock)
        require_time("runtime_lock_acquired")
        if resource_checker is None:
            from cfdautopipe import resources
            root_arg = Path(data_root) if data_root is not None else DATA_ROOT
            def _default_resources() -> Mapping[str, Any]:
                return resources.require_resources(
                    root_arg, min_free_phys_gb=RESOURCE_MIN_PHYS_GB,
                    min_free_commit_gb=RESOURCE_MIN_COMMIT_GB,
                    min_c_free_gb=RESOURCE_MIN_C_GB, min_data_free_gb=RESOURCE_MIN_DATA_GB)
            resource_checker = _default_resources
        try:
            resources_rep = resource_checker()
            res["resources_before"] = _jsonable(resources_rep)
            require_time("resources_checked")
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_RESOURCES, "INSUFFICIENT_RESOURCES",
                                f"{type(exc).__name__}: {exc}", stage="managed_session.launch") from exc
        # scratch/TEMP isolation only after resources ok
        base = Path(temp_base) if temp_base is not None else (Path(data_root) if data_root is not None else DATA_ROOT) / "scratch" / "route_b"
        base.mkdir(parents=True, exist_ok=True)
        scratch_root = Path(tempfile.mkdtemp(prefix=f"b1_{ex.get('trial_id') or 'trial'}_{time.strftime('%Y%m%dT%H%M%S')}_", dir=str(base)))
        scratch_tmp = scratch_root / ".tmp"
        scratch_tmp.mkdir(parents=True, exist_ok=True)
        res["scratch"] = {"root": str(scratch_root), "tmp": str(scratch_tmp)}
        old_cwd = os.getcwd()
        for k in ("TEMP", "TMP", "TMPDIR", "ANSYS_TEMP"):
            old_env[k] = os.environ.get(k)
            os.environ[k] = str(scratch_tmp)
        os.chdir(str(scratch_tmp))
        require_time("scratch_ready")
        if backend_factory is None:
            backend_factory = lambda: PyFluentBackend(plan)
        backend = backend_factory()
        progress = _maybe_start_run_progress(
            plan, res,
            operations=[str(o.get("op")) for o in operations if isinstance(o, Mapping)],
            iterations_effective=solve.get("max_iterations_effective"),
            progress_factory=effective_progress_factory,
            progress_writer=progress_writer,
            progress_enabled=requested_progress,
            auto_enable=real_backend_default,
            heartbeat_interval_s=progress_heartbeat_interval_s,
            job_context=job_context,
            diagnostics_sink=progress_diagnostics_sink,
            data_root=run_data_root)
        _live_requested = (live_per_iteration_results is True or
                           (live_per_iteration_results is None and real_backend_default))
        live_iterations = bool(progress is not None and _live_requested)
        # EXPERIMENTAL, explicit opt-in only (default OFF): real-Fluent safety
        # of between-step report calls is unverified and they cannot be safely
        # preempted.  Default live runs emit per-step residuals only; final
        # extract_forces/extract_moments stay the only canonical force/moment
        # extraction.
        live_probes_enabled = bool(live_iterations and live_force_moment_probes is True)

        # ---- ordered semantic operations --------------------------------
        for op_entry in operations:
            op_name = str(op_entry.get("op"))
            op_t0 = clock()
            params = op_entry.get("params") or {}
            if progress is not None:
                progress.before_op(op_name)
            # op 1 launch
            if op_name == "managed_session.launch":
                res["runtime_lock"]["acquired"] = True
                try:
                    info = timed(lambda: backend.launch(scratch_root, int(ex["processor_count"])),
                                 "managed_session.launch")
                except (BackendUnsupportedAPI, RunnerFailure):
                    raise
                except Exception as exc:  # noqa: BLE001
                    msg = f"{type(exc).__name__}: {exc}"
                    code = "LICENSE_FAILURE" if "license" in msg.lower() or "licen" in msg.lower() else "LAUNCH_FAILED"
                    raise RunnerFailure(STATUS_LAUNCH, code, msg, stage=op_name) from exc
                res["launch"] = _jsonable(info)
                res["timings_s"]["launch_s"] = round(clock() - op_t0, 2)
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "mesh.load_existing":
                info = timed(lambda: backend.load_mesh(str(cfg["mesh"]["file"])), "mesh.load_existing")
                res["read_mesh"] = _jsonable(info)
                res["timings_s"]["read_mesh_s"] = round(clock() - op_t0, 2)
                sha_after = sha256_file(Path(str(cfg["mesh"]["file"])))
                res["mesh"]["sha256_after"] = sha_after
                res["mesh"]["bytes_after"] = Path(str(cfg["mesh"]["file"])).stat().st_size
                if res["mesh"].get("sha256_before") != sha_after:
                    raise RunnerFailure(STATUS_MESH_LOAD, "MESH_CHANGED_DURING_LOAD",
                                        "source mesh SHA changed during read", stage=op_name)
                res["mesh"]["unchanged"] = True
                res["mesh"]["verified"] = bool(
                    res["mesh"].get("sha256_expected")
                    and res["mesh"]["sha256_before"] == sha_after == res["mesh"]["sha256_expected"])
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "live_preflight.zones":
                rb = timed(lambda: backend.read_load_readback(), "live_preflight.zones")
                res["load_readback"] = _jsonable(rb)
                issues = _load_gate_issues(plan, rb)
                res["preflight_load_gate"] = {"ok": not issues, "issues": issues,
                                              "phase": "load_role_and_solid_exclusion"}
                if issues:
                    first = issues[0]
                    raise RunnerFailure(STATUS_PREFLIGHT, str(first.get("code") or "LOAD_READBACK_FAILED"),
                                        str(first.get("message") or "load-stage readback failed"),
                                        stage=op_name, detail={"issues": issues})
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "setup.solver_type_and_time":
                res.setdefault("setup", {})["solver_time"] = _jsonable(timed(
                    lambda: backend.setup_solver_and_time(cfg["fluid"]["model"], cfg["fluid"]["time"]), op_name))
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "setup.energy":
                res.setdefault("setup", {})["energy"] = _jsonable(timed(
                    lambda: backend.setup_energy(bool(cfg["fluid"]["energy"])), op_name))
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "setup.material":
                res.setdefault("setup", {})["material"] = _jsonable(timed(
                    lambda: backend.setup_material(cfg["fluid"], cfg.get("material_profile")), op_name))
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            elif op_name == "setup.viscous":
                res.setdefault("setup", {})["viscous"] = _jsonable(timed(
                    lambda: backend.setup_viscous(cfg["fluid"]["viscosity_model"]), op_name))
                executed.append(op_name)
                if progress is not None:
                    progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))
            else:
                # Remaining ops handled below by name in order.
                if op_name == "setup.boundaries_farfield":
                    res.setdefault("setup", {})["farfield"] = _jsonable(timed(
                        lambda: backend.setup_farfields(roles["farfield_zones"], cfg["boundary"]["farfield"]), op_name))
                elif op_name == "setup.walls_thermal_motion":
                    res.setdefault("setup", {})["walls"] = _jsonable(timed(
                        lambda: backend.setup_walls(cfg["boundary"]["walls"]), op_name))
                elif op_name == "setup.reference_values":
                    res.setdefault("setup", {})["reference"] = _jsonable(timed(
                        lambda: backend.setup_reference_values(cfg["reference"]), op_name))
                elif op_name == "setup.convergence_monitors":
                    res.setdefault("setup", {})["convergence_monitors"] = _jsonable(timed(
                        lambda: backend.setup_convergence_monitors(
                            solve.get("convergence"), solve.get("monitors"),
                            stop_on_convergence=False), op_name))
                    # Full live preflight gate must pass after all setup ops and
                    # before initialize/iterate.
                    full_rb = timed(lambda: backend.read_setup_readback(), "live_preflight.setup_readback")
                    # Merge load readback (mesh/cell zones/solid exclusion) with setup readback.
                    full_rb = dict(full_rb or {})
                    lrb = res.get("load_readback") or {}
                    for k in ("mesh_loaded", "mesh_sha256", "cell_zones", "solid_exclusion"):
                        if k not in full_rb and k in lrb:
                            full_rb[k] = lrb[k]
                    res["preflight_readback"] = _jsonable(full_rb)
                    gate = A.validate_live_readback(plan, full_rb, phase="preflight")
                    res["preflight_gate"] = _jsonable(gate)
                    if not gate.get("ok"):
                        first = gate["issues"][0]
                        raise RunnerFailure(STATUS_PREFLIGHT, str(first.get("code") or "PREFLIGHT_GATE_FAILED"),
                                            str(first.get("message") or "preflight readback gate failed"),
                                            stage=op_name, detail={"issues": gate.get("issues")})
                elif op_name == "initialize":
                    init = timed(lambda: backend.initialize(str(solve.get("initialize_method") or "hybrid")), op_name)
                    init = _jsonable(init)
                    res["init"] = init
                    if not isinstance(init, Mapping) or init.get("ok") is not True or "state_after" not in init:
                        raise RunnerFailure(STATUS_INITIALIZE, "INITIALIZATION_NOT_CONFIRMED",
                                            f"initialize readback missing/incomplete: {init}", stage=op_name)
                    res["init_s"] = round(clock() - op_t0, 2)
                elif op_name == "iterate_with_budget":
                    effective = int(solve["max_iterations_effective"])
                    chunk = int(solve.get("chunk_size") or max(1, effective))
                    done = 0
                    residual_series: Dict[str, List[float]] = {}
                    flags = {"diverged": False, "nan_or_inf": False, "negative_volume": False}
                    chunk_log: List[Dict[str, Any]] = []
                    probe_cfg: Optional[Dict[str, Any]] = None
                    probe_active = {"forces": False, "moments": False}
                    if live_probes_enabled and progress is not None:
                        fz = [str(z) for z in (roles.get("force_wall_zones") or [])]
                        mz = [str(z) for z in (roles.get("moment_wall_zones") or [])]
                        probe_cfg = {
                            "force_zones": fz,
                            "moment_zones": mz,
                            "reference": cfg["reference"],
                            "direction": list(cfg["boundary"]["farfield"]["direction"]),
                            "moment_center": list((cfg.get("results") or {}).get("moment_center")
                                                  or [0.0, 0.0, 0.0]),
                            "moment_axis": _axis_vector(cfg["reference"].get("moment_axis")),
                            "moment_axis_name": str(cfg["reference"].get("moment_axis")),
                        }
                        probe_active["forces"] = bool(fz)
                        probe_active["moments"] = bool(mz)

                    def _probe_live_step(iteration: int) -> None:
                        """EXPERIMENTAL probe (explicit live_force_moment_probes=True).

                        Never raises or alters res.  Real-Fluent safety is not
                        validated and a synchronous report call can cross the
                        deadline; crossing the deadline skips the sample and
                        disables probes so no illegal state is extended.
                        """
                        if probe_cfg is None or progress is None:
                            return
                        remaining = deadline - clock()
                        if remaining <= LIVE_PROBE_MIN_REMAINING_S:
                            for kind in ("forces", "moments"):
                                if probe_active.get(kind):
                                    probe_active[kind] = False
                                    progress.note_diagnostic(
                                        f"live {kind} probe at iteration {iteration} not sampled: "
                                        f"wall-clock remaining {remaining:.3f}s <= reserve "
                                        f"{LIVE_PROBE_MIN_REMAINING_S:g}s; disabled for remaining iterations")
                            return
                        if probe_active.get("forces"):
                            t_probe = clock()
                            try:
                                raw_f = backend.get_forces_raw(
                                    list(probe_cfg["force_zones"]), probe_cfg["reference"],
                                    list(probe_cfg["direction"]),
                                    list(probe_cfg["moment_center"]),
                                    list(probe_cfg["moment_axis"]))
                                now = clock()
                                elapsed = max(0.0, now - t_probe)
                                if now >= deadline:
                                    probe_active["forces"] = False
                                    progress.note_diagnostic(
                                        f"live forces probe at iteration {iteration} crossed "
                                        "wall-clock deadline; not sampled; probes disabled "
                                        "for remaining iterations")
                                    if probe_active.get("moments"):
                                        probe_active["moments"] = False
                                        progress.note_diagnostic(
                                            f"live moments probe at iteration {iteration} not "
                                            "sampled: wall-clock deadline exceeded; disabled "
                                            "for remaining iterations")
                                    return
                                f = normalize_force_report(
                                    raw_f, list(probe_cfg["force_zones"]),
                                    probe_cfg["reference"], probe_cfg["direction"])
                                if f.get("forces_complete") is True:
                                    payload = _live_probe_payload(
                                        f,
                                        ("net_total", "net_pressure", "net_viscous",
                                         "CL", "CD", "forces_complete"),
                                        ("per_zone", "raw_report"),
                                        probe_s=elapsed)
                                    progress.sample_live_probe(forces=payload,
                                                               iteration=iteration)
                                else:
                                    probe_active["forces"] = False
                                    progress.note_diagnostic(
                                        f"live forces probe at iteration {iteration} incomplete; "
                                        f"not sampled: missing_zones={f.get('missing_zones')}; "
                                        "disabled for remaining iterations")
                            except Exception as exc:  # noqa: BLE001
                                probe_active["forces"] = False
                                progress.note_diagnostic(
                                    f"live forces probe at iteration {iteration} failed; not sampled: "
                                    f"{type(exc).__name__}: {exc}; disabled for remaining iterations")
                        if probe_active.get("moments"):
                            remaining_m = deadline - clock()
                            if remaining_m <= LIVE_PROBE_MIN_REMAINING_S:
                                probe_active["moments"] = False
                                progress.note_diagnostic(
                                    f"live moments probe at iteration {iteration} not sampled: "
                                    f"wall-clock remaining {remaining_m:.3f}s <= reserve "
                                    f"{LIVE_PROBE_MIN_REMAINING_S:g}s; disabled for remaining iterations")
                                return
                            t_probe = clock()
                            try:
                                raw_m = backend.get_moments_raw(
                                    list(probe_cfg["moment_zones"]), probe_cfg["reference"],
                                    list(probe_cfg["direction"]),
                                    list(probe_cfg["moment_center"]),
                                    list(probe_cfg["moment_axis"]))
                                now = clock()
                                elapsed = max(0.0, now - t_probe)
                                if now >= deadline:
                                    probe_active["moments"] = False
                                    progress.note_diagnostic(
                                        f"live moments probe at iteration {iteration} crossed "
                                        "wall-clock deadline; not sampled; probes disabled "
                                        "for remaining iterations")
                                    return
                                m = normalize_moment_report(
                                    raw_m, list(probe_cfg["moment_zones"]),
                                    probe_cfg["reference"], probe_cfg["moment_center"],
                                    probe_cfg["moment_axis_name"], probe_cfg["direction"])
                                if m.get("moments_complete") is True:
                                    payload = _live_probe_payload(
                                        m,
                                        ("net_total_moment", "net_total_moment_coeff",
                                         "moments_complete"),
                                        ("per_zone", "along_axis", "raw_report"),
                                        probe_s=elapsed)
                                    progress.sample_live_probe(moments=payload,
                                                               iteration=iteration)
                                else:
                                    probe_active["moments"] = False
                                    progress.note_diagnostic(
                                        f"live moments probe at iteration {iteration} incomplete; "
                                        f"not sampled: missing_zones={m.get('missing_zones')}; "
                                        "disabled for remaining iterations")
                            except Exception as exc:  # noqa: BLE001
                                probe_active["moments"] = False
                                progress.note_diagnostic(
                                    f"live moments probe at iteration {iteration} failed; not sampled: "
                                    f"{type(exc).__name__}: {exc}; disabled for remaining iterations")

                    while done < effective:
                        # Live progress mode requests exactly one authorized step
                        # per backend call so each real iteration can be sampled
                        # immediately; total completed never exceeds effective.
                        n = 1 if live_iterations else min(chunk, effective - done)
                        out = timed(lambda n=n: backend.iterate_chunk(n), "iterate_with_budget")
                        out = out if isinstance(out, Mapping) else {}
                        if not out.get("ok"):
                            # Partial residuals still recorded truthfully; a
                            # leading replayed previous row (if confirmable) is
                            # dropped and never emitted as a new sample.  No
                            # completed-step count is advanced on failure.
                            raw_rr = out.get("residuals") if isinstance(out.get("residuals"), Mapping) else {}
                            rr, replayed_echo = _partial_new_residuals(raw_rr, residual_series)
                            for eq, vals in rr.items():
                                residual_series.setdefault(str(eq), []).extend(
                                    float(x) if _finite(x) is not None else float("nan") for x in vals)
                            res["iterations_completed"] = done
                            res["residual_series"] = _jsonable(residual_series)
                            if progress is not None:
                                if rr:
                                    progress.iteration_chunk_partial(rr, done + 1)
                                elif replayed_echo:
                                    progress.note_diagnostic(
                                        f"partial residuals after iteration {done}: only replayed "
                                        "previous row observed; no new partial sample emitted")
                            raise RunnerFailure(STATUS_ITERATE, str(out.get("code") or "ITERATE_FAILED"),
                                                str(out.get("error") or "iterate chunk failed"),
                                                stage=op_name, detail={"partial_iterations": done})
                        done += n
                        raw_rr = out.get("residuals") if isinstance(out.get("residuals"), Mapping) else {}
                        # Successful calls: keep only the newest n readings per
                        # equation, dropping any replayed previous transcript
                        # row(s).  This applies to both live n=1 and legacy
                        # chunk calls; progress samples use the same trimmed rr.
                        rr = _tail_new_residuals(raw_rr, n)
                        for eq, vals in rr.items():
                            residual_series.setdefault(str(eq), []).extend(
                                float(x) if _finite(x) is not None else float("nan") for x in vals)
                        flags["diverged"] = flags["diverged"] or bool(out.get("diverged"))
                        flags["nan_or_inf"] = flags["nan_or_inf"] or bool(out.get("nan_or_inf"))
                        flags["negative_volume"] = flags["negative_volume"] or bool(out.get("negative_volume"))
                        res["residual_source"] = out.get("residual_source")
                        chunk_log.append({"added": n, "completed": done,
                                          "chunk_s": round(clock() - op_t0, 2) if len(chunk_log) == 0 else None,
                                          **{k: flags[k] for k in flags}})
                        res["iterations_completed"] = done
                        res["residual_series"] = _jsonable(residual_series)
                        if progress is not None:
                            progress.iteration_chunk_completed(rr, done - n + 1, done, effective)
                        if flags["diverged"] or flags["nan_or_inf"] or flags["negative_volume"]:
                            res["iteration_flags"] = flags
                            res["chunk_log"] = _jsonable(chunk_log)
                            if flags["negative_volume"]:
                                raise RunnerFailure(STATUS_NEGATIVE_VOLUME, "NEGATIVE_VOLUME_SIGNAL",
                                                    "negative volume signal detected during iteration", stage=op_name)
                            if flags["nan_or_inf"]:
                                raise RunnerFailure(STATUS_ITER_NONFINITE, "RESIDUAL_NONFINITE",
                                                    "NaN/Inf non-finite solver signal during iteration", stage=op_name)
                            raise RunnerFailure(STATUS_ITER_DIVERGED, "SOLVER_DIVERGED",
                                                "solver divergence signal during iteration", stage=op_name)
                        if live_iterations:
                            _probe_live_step(done)
                    res["iteration_flags"] = flags
                    res["chunk_log"] = _jsonable(chunk_log)
                    res["residuals_final"] = {
                        str(eq): (_finite(vals[-1]) if vals else None)
                        for eq, vals in residual_series.items()}
                    if done != effective:
                        raise RunnerFailure(STATUS_ITERATE, "ITERATION_COUNT_SHORT",
                                            f"completed {done} != authorized {effective}", stage=op_name)
                    res["iterations_completed"] = done
                    res["iterate_s"] = round(clock() - op_t0, 2)
                elif op_name == "extract_forces":
                    raw = timed(lambda: backend.get_forces_raw(
                        list(roles["force_wall_zones"]), cfg["reference"],
                        list(cfg["boundary"]["farfield"]["direction"]),
                        list((cfg.get("results") or {}).get("moment_center") or [0.0, 0.0, 0.0]),
                        _axis_vector(cfg["reference"].get("moment_axis"))), op_name)
                    res["raw_forces"] = _jsonable(raw)
                    try:
                        f = normalize_force_report(raw, list(roles["force_wall_zones"]),
                                                   cfg["reference"], cfg["boundary"]["farfield"]["direction"])
                    except Exception as exc:  # noqa: BLE001
                        raise RunnerFailure(STATUS_FORCE_EXTRACT, "FORCE_REPORT_PARSE_FAILED",
                                            f"{type(exc).__name__}: {exc}", stage=op_name) from exc
                    res["forces"] = _jsonable(f)
                    if not f.get("forces_complete"):
                        raise RunnerFailure(STATUS_FORCE_EXTRACT, "FORCE_REPORT_INCOMPLETE",
                                            f"missing force zones: {f.get('missing_zones')}",
                                            stage=op_name, detail={"missing_zones": f.get("missing_zones")})
                elif op_name == "extract_moments":
                    if not roles.get("moment_wall_zones"):
                        raise RunnerFailure(STATUS_MOMENT_EXTRACT, "NO_MOMENT_ZONES", "extract_moments called without zones", stage=op_name)
                    mc = list((cfg.get("results") or {}).get("moment_center") or [0.0, 0.0, 0.0])
                    axis_v = _axis_vector(cfg["reference"].get("moment_axis"))
                    raw = timed(lambda: backend.get_moments_raw(
                        list(roles["moment_wall_zones"]), cfg["reference"],
                        list(cfg["boundary"]["farfield"]["direction"]), mc, axis_v), op_name)
                    res["raw_moments"] = _jsonable(raw)
                    try:
                        m = normalize_moment_report(raw, list(roles["moment_wall_zones"]),
                                                    cfg["reference"], mc,
                                                    str(cfg["reference"].get("moment_axis")),
                                                    list(cfg["boundary"]["farfield"]["direction"]))
                    except Exception as exc:  # noqa: BLE001
                        raise RunnerFailure(STATUS_MOMENT_EXTRACT, "MOMENT_REPORT_PARSE_FAILED",
                                            f"{type(exc).__name__}: {exc}", stage=op_name) from exc
                    res["moments"] = _jsonable(m)
                    if not m.get("moments_complete"):
                        raise RunnerFailure(STATUS_MOMENT_EXTRACT, "MOMENT_REPORT_INCOMPLETE",
                                            f"missing moment zones: {m.get('missing_zones')}",
                                            stage=op_name, detail={"missing_zones": m.get("missing_zones")})
                elif op_name == "save_case_data_new_paths":
                    out_dir.mkdir(parents=True, exist_ok=True)
                    for k in ("case_out", "data_out"):
                        p = paths[k]
                        if p.exists() or p.is_symlink():
                            raise RunnerFailure(STATUS_SAVE, "OUTPUT_APPEARED_BEFORE_SAVE",
                                                f"refusing to overwrite {k}: {p}", stage=op_name)
                    save_info = timed(lambda: backend.save_case_data(str(paths["case_out"]), str(paths["data_out"])), op_name)
                    res["save"] = _jsonable(save_info)
                    fps = []
                    for role_name, key in (("case", "case_out"), ("data", "data_out")):
                        fp = _file_fp(paths[key])
                        fps.append({"role": role_name, **fp})
                    res["result_files"] = fps
                    if not all(_file_fp(paths[k])["exists"] and _file_fp(paths[k])["bytes"] > 0 for k in ("case_out", "data_out")):
                        raise RunnerFailure(STATUS_SAVE, "SAVED_FILE_MISSING_OR_EMPTY",
                                            f"saved case/data not present non-empty: {fps}", stage=op_name)
                elif op_name == "cleanup_and_residue_gate":
                    do_backend_cleanup(failure_path=False)
                    do_scratch_cleanup()
                    combined = refresh_cleanup_evidence()
                    if combined.get("session_cleanup_ok") is not True or combined.get("residue_after") != []:
                        raise RunnerFailure(STATUS_CLEANUP, "CLEANUP_NOT_CLEAN",
                                            "session/residue cleanup not clean after termination", stage=op_name,
                                            detail={"cleanup": combined})
                    if combined.get("scratch_cleaned") is not True:
                        raise RunnerFailure(STATUS_SCRATCH_CLEANUP, "SCRATCH_CLEANUP_FAILED",
                                            "task scratch directory could not be removed after bounded polling retries",
                                            stage=op_name, detail={"cleanup": combined})
                elif op_name == "emit_run_snapshot":
                    # handled after cleanup/postrun assembly below
                    pass
                else:
                    raise RunnerFailure(STATUS_INVALID_PLAN, "UNKNOWN_OPERATION",
                                        f"unknown semantic operation: {op_name}", stage=op_name)
                if op_name != "emit_run_snapshot":
                    res["timings_s"][op_name] = round(clock() - op_t0, 2)
                    executed.append(op_name)
                    if progress is not None:
                        progress.op_succeeded(op_name, res, round(clock() - op_t0, 2))

        # ---- postrun readback gate + snapshot publication ----------------
        # (emit_run_snapshot is the last semantic operation in the corrected plan)
        if "cleanup_and_residue_gate" not in executed:
            raise RunnerFailure(STATUS_CLEANUP, "CLEANUP_NOT_EXECUTED", "cleanup operation did not run")
        # The runtime lock is released on the success path BEFORE evidence is
        # published, so a release failure can never be reported as success.
        release_lock_or_fail()
        require_time("postrun")
        if not res.get("residual_series"):
            raise RunnerFailure(STATUS_POSTRUN, "RESIDUALS_MISSING", "no residual series parsed from iteration transcript")
        residuals_final = res.get("residuals_final") or {}
        nonfinite_res = [eq for eq, v in residuals_final.items() if _finite(v) is None]
        flags = res.get("iteration_flags") or {"diverged": False, "nan_or_inf": False, "negative_volume": False}
        flags = dict(flags)
        flags["nan_or_inf"] = bool(flags.get("nan_or_inf")) or bool(nonfinite_res)
        res["iteration_flags"] = flags
        save_files = {str(x.get("role")): x for x in res.get("result_files", [])}
        case_ok = bool((save_files.get("case") or {}).get("exists")) and int((save_files.get("case") or {}).get("bytes") or 0) > 0
        data_ok = bool((save_files.get("data") or {}).get("exists")) and int((save_files.get("data") or {}).get("bytes") or 0) > 0
        forces = res.get("forces") if isinstance(res.get("forces"), Mapping) else {}
        moments = res.get("moments") if isinstance(res.get("moments"), Mapping) else None
        post_rb: Dict[str, Any] = {
            "iterations_requested": int(solve["max_iterations_effective"]),
            "iterations_completed": int(res.get("iterations_completed") or 0),
            "diverged": bool(flags.get("diverged")), "nan_or_inf": bool(flags.get("nan_or_inf")),
            "negative_volume": bool(flags.get("negative_volume")),
            "residuals": residuals_final,
            "forces_complete": bool(forces.get("forces_complete")),
            "force_zones_measured": list((forces.get("per_zone") or {}).keys()),
            "forces": forces,
            "moments_complete": bool(moments.get("moments_complete")) if isinstance(moments, Mapping) else False,
            "moments": moments or {},
            "case_saved": case_ok, "data_saved": data_ok,
            "result_files": res.get("result_files") or [],
            "snapshot_written": False,
            "cleanup": res.get("cleanup") or {},
        }
        res["postrun_readback"] = _jsonable(post_rb)
        pre_gate = A.validate_live_readback(plan, post_rb, phase="postrun", require_snapshot=False)
        require_time("postrun_pre_gate")
        res["postrun_gate_before_snapshot"] = _jsonable(pre_gate)
        if not pre_gate.get("ok"):
            first = pre_gate["issues"][0]
            raise RunnerFailure(STATUS_POSTRUN, str(first.get("code") or "POSTRUN_GATE_FAILED"),
                                str(first.get("message") or "postrun readback gate failed"),
                                stage="postrun_gate", detail={"issues": pre_gate.get("issues")})
        # Snapshot embeds this real pre-publication gate; the final gate with
        # snapshot_written=true is recorded in the result JSON after write/readback.
        res["postrun_gate"] = _jsonable(pre_gate)
        # transcript file (real captured text; no fabricated solver output)
        try:
            tr_text = backend.transcript_text() if hasattr(backend, "transcript_text") else ""
        except Exception as exc:  # noqa: BLE001
            tr_text = ""
            res["warnings"].append(f"transcript_text error: {type(exc).__name__}: {exc}")
        header = (f"# B1 runner transcript log\n# trial_id={ex.get('trial_id')}\n"
                  f"# adapter_plan_sha256={plan.get('adapter_plan_sha256')}\n"
                  f"# status_at_write={STATUS_OK}\n# convergence_claimed=false\n"
                  f"# solver_transcript_lines={len(tr_text.splitlines()) if tr_text else 0}\n")
        tr_path = paths["transcript_out"]
        if tr_path.exists() or tr_path.is_symlink():
            raise RunnerFailure(STATUS_TRANSCRIPT, "TRANSCRIPT_PATH_EXISTS", f"refusing overwrite transcript: {tr_path}", stage="emit_run_snapshot")
        require_time("transcript_write")
        _atomic_write_new_text(tr_path, header + (tr_text if tr_text else "# (no solver transcript lines captured)\n") + "\n")
        require_time("transcript_written")
        res["transcript_written"] = True
        res["transcript_path"] = str(tr_path)
        res["transcript_text_tail"] = "\n".join(tr_text.splitlines()[-40:]) if tr_text else ""
        # snapshot via public run_snapshot v2 builder/writer
        res["finished_at"] = _now()
        res["wall_time_s"] = round(max(0.0, clock() - t0), 3)
        require_time("snapshot_build")
        try:
            # The snapshot is built before the final snapshot_written flag is
            # verified; provide an honest success view of the in-memory run
            # result (res["ok"] is set true only after final gate below).
            snap_run_view = dict(res)
            snap_run_view["ok"] = True
            snap_run_view["status"] = STATUS_OK
            snap = build_b1_snapshot(plan, snap_run_view, status="success", stage="complete",
                                     forces=forces, moments=moments,
                                     residual_series=res["residual_series"],
                                     res_meta={"source": res.get("residual_source") or "transcript",
                                               "converged": False,
                                               "iterations": res.get("iterations_completed")},
                                     transcript_path=tr_path, solver_version=res.get("solver_version"))
        except Exception as exc:  # noqa: BLE001
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_BUILD_FAILED",
                                f"{type(exc).__name__}: {exc}", stage="emit_run_snapshot") from exc
        if snapshot_writer is None:
            from cfdautopipe import run_snapshot as RS
            snapshot_writer = RS.write_result_snapshot
        require_time("snapshot_write")
        snap_path = paths["snapshot_out"]
        snap_staging = snap_path.with_name(
            f".{snap_path.name}.staging.{os.getpid()}.{threading.get_ident()}")
        if snap_staging.exists() or snap_staging.is_symlink():
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_STAGING_EXISTS",
                                f"staging path already exists: {snap_staging}", stage="emit_run_snapshot")
        try:
            snap_cfg = _snapshot_cfg(plan, solver_version=res.get("solver_version"))
            # Write to a private staging path first.  The success snapshot is
            # atomically published to its target only after deadline + schema
            # validation, so a slow write cannot leave a success-named file
            # when the wall-clock budget expired.
            written = snapshot_writer(snap_cfg, snap, path=snap_staging)
        except Exception as exc:  # noqa: BLE001
            snapshot_publish_failed = True
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_WRITE_FAILED",
                                f"{type(exc).__name__}: {exc}", stage="emit_run_snapshot") from exc
        staging_written = Path(str(written or snap_staging))
        if not staging_written.is_file() or staging_written.stat().st_size <= 0:
            snapshot_publish_failed = True
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_FILE_NOT_FOUND",
                                f"snapshot writer returned but staging file not non-empty: {staging_written}", stage="emit_run_snapshot")
        try:
            from cfdautopipe import run_snapshot as RS
            loaded = RS.load_result_snapshot(str(staging_written))
            RS.validate_snapshot(loaded)
        except Exception as exc:  # noqa: BLE001
            snapshot_publish_failed = True
            try:
                if staging_written.exists():
                    staging_written.unlink()
            except OSError:
                pass
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_READBACK_VALIDATION_FAILED",
                                f"{type(exc).__name__}: {exc}", stage="emit_run_snapshot") from exc
        snap_staging_pending = staging_written
        snap_staging_original = snap_staging
        snap_pending_path = snap_path
        require_time("snapshot_written")
        if snap_path.exists() or snap_path.is_symlink():
            snapshot_publish_failed = True
            try:
                if staging_written.exists():
                    staging_written.unlink()
            except OSError:
                pass
            raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_PATH_APPEARED",
                                f"refusing to overwrite existing snapshot target: {snap_path}", stage="emit_run_snapshot")
        # Both snapshot and result are staged first; actual atomic
        # publication happens only in success finalization while the overall
        # deadline still holds.
        snap_written_path = snap_path
        post_rb["snapshot_written"] = True
        post_rb["snapshot_path"] = str(snap_written_path)
        res["postrun_readback"] = _jsonable(post_rb)
        require_time("postrun_final_gate")
        final_gate = A.validate_live_readback(plan, post_rb, phase="postrun", require_snapshot=True)
        res["postrun_gate"] = _jsonable(final_gate)
        res["snapshot_written"] = True
        res["snapshot_path"] = str(snap_written_path)
        res["timings_s"]["postrun_snapshot_s"] = round(clock() - op_t0, 2)
        if not final_gate.get("ok"):
            first = final_gate["issues"][0]
            raise RunnerFailure(STATUS_POSTRUN, str(first.get("code") or "POSTRUN_GATE_FAILED"),
                                str(first.get("message") or "final postrun readback gate failed"),
                                stage="emit_run_snapshot", detail={"issues": final_gate.get("issues")})
        require_time("result_publish")
        res["ok"] = True
        res["status"] = STATUS_OK
        executed.append("emit_run_snapshot")
    except BackendUnsupportedAPI as exc:
        failure = exc
        failure.stage = failure.stage or op_name or "runner"
        if progress is not None:
            progress.fail(failure)
    except RunnerFailure as exc:
        failure = exc
        failure.stage = failure.stage or op_name or "runner"
        if progress is not None:
            progress.fail(failure)
    except BaseException as exc:  # noqa: BLE001
        failure = RunnerFailure(STATUS_UNEXPECTED, "UNEXPECTED_EXCEPTION",
                                f"{type(exc).__name__}: {exc}", stage=op_name or "runner")
        if progress is not None:
            progress.fail(failure)
    finally:
        if progress is not None:
            progress.before_failure_cleanup(failure)
        # cleanup must happen on every failure path once backend exists.
        if backend is not None and backend_cleanup_result is None:
            do_backend_cleanup(failure_path=True)
        # restore environment / cwd and remove this run's task scratch root
        # (bounded poll; failure is recorded into cleanup gate/evidence)
        restore_env_cwd()
        do_scratch_cleanup()
        combined = refresh_cleanup_evidence()
        if progress is not None:
            progress.cleanup_observed(combined, failure is not None)
        if failure is not None:
            if combined.get("session_cleanup_ok") is not True:
                res["warnings"].append("session/residue cleanup not clean after failure")
            if combined.get("scratch_cleaned") is not True:
                res["warnings"].append("scratch cleanup not clean after failure")
            if snap_staging_pending is not None:
                for pending in (snap_staging_pending, snap_staging_original):
                    try:
                        if pending is not None and pending.exists():
                            pending.unlink()
                    except OSError:
                        pass
                snap_staging_pending = None
        if lock_entered and lock_cm is not None:
            try:
                lock_cm.__exit__(None, None, None)
                lock_entered = False
                res["runtime_lock"]["released"] = True
            except Exception as exc:  # noqa: BLE001
                lock_entered = False
                res["runtime_lock"]["released"] = False
                res["runtime_lock"]["release_error"] = f"{type(exc).__name__}: {exc}"
                if failure is not None:
                    res["warnings"].append(f"runtime lock release failed after failure: {type(exc).__name__}: {exc}")
                else:
                    failure = RunnerFailure(STATUS_LOCK_RELEASE, "RUNTIME_LOCK_RELEASE_FAILED",
                                            f"runtime lock release failed: {type(exc).__name__}: {exc}",
                                            stage="runtime_lock_release")
        res["finished_at"] = res.get("finished_at") or _now()
        res["wall_time_s"] = round(max(0.0, clock() - t0), 3)

    res["operations_executed"] = list(executed)
    res["operations_not_executed"] = [str(o.get("op")) for o in operations
                                      if str(o.get("op")) not in executed]
    # ---- failure postprocessing / best-effort failure evidence ----------
    if failure is not None:
        res["ok"] = False
        res["status"] = failure.status
        res["error_code"] = failure.code
        res["error"] = failure.message
        res["stage"] = failure.stage
        if failure.detail is not None:
            res["detail"] = _jsonable(failure.detail)
        # If the backend actually launched, try to preserve failure snapshot
        # and result JSON. Never claim success; never overwrite a published
        # snapshot; snapshot write failure itself is explicit.
        launched = bool(res.get("launch")) and bool((res.get("scratch") or {}).get("root"))
        if launched and res.get("cleanup_done") and not snapshot_published and not snapshot_publish_failed:
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                tr_path = paths["transcript_out"]
                if not tr_path.exists() and not tr_path.is_symlink():
                    try:
                        tr_text = backend.transcript_text() if backend is not None and hasattr(backend, "transcript_text") else ""
                    except Exception:  # noqa: BLE001
                        tr_text = ""
                    try:
                        _atomic_write_new_text(tr_path, (
                            f"# B1 runner transcript log (FAILED)\n# trial_id={ex.get('trial_id')}\n"
                            f"# adapter_plan_sha256={plan.get('adapter_plan_sha256')}\n# status={failure.status}\n"
                            f"# error={failure.message}\n# convergence_claimed=false\n") +
                            (tr_text if tr_text else "# (no solver transcript lines captured)\n") + "\n")
                        res["transcript_written"] = True
                        res["transcript_path"] = str(tr_path)
                    except Exception as exc:  # noqa: BLE001
                        res["warnings"].append(f"failure transcript write failed: {type(exc).__name__}: {exc}")
                rs_status, rs_stage = snapshot_status_for_failure(failure.status)
                snap = build_b1_snapshot(plan, res, status=rs_status, stage=rs_stage,
                                         forces=res.get("forces"), moments=res.get("moments"),
                                         residual_series=res.get("residual_series") or {},
                                         res_meta={"source": res.get("residual_source") or "none",
                                                   "converged": False,
                                                   "iterations": res.get("iterations_completed")},
                                         transcript_path=tr_path if tr_path.is_file() else None,
                                         solver_version=res.get("solver_version"))
                if snapshot_writer is None:
                    from cfdautopipe import run_snapshot as RS
                    snapshot_writer = RS.write_result_snapshot
                if paths["snapshot_out"].exists() or paths["snapshot_out"].is_symlink():
                    res["warnings"].append("failure snapshot not written: snapshot path already exists")
                else:
                    snap_cfg = _snapshot_cfg(plan, solver_version=res.get("solver_version"))
                    written = snapshot_writer(snap_cfg, snap, path=paths["snapshot_out"])
                    sp = Path(str(written or paths["snapshot_out"]))
                    if sp.is_file() and sp.stat().st_size > 0:
                        res["snapshot_written"] = True
                        res["snapshot_path"] = str(sp)
                        res["snapshot_is_failure_evidence"] = True
                    else:
                        res["warnings"].append("failure snapshot writer returned without non-empty file")
            except Exception as exc:  # noqa: BLE001
                res["snapshot_error"] = f"{type(exc).__name__}: {exc}"
                res.setdefault("warnings", []).append(f"failure snapshot bridge did not publish: {type(exc).__name__}: {exc}")
        # result JSON only when outputs were launched (pre-launch failures do not create dirs)
        if launched:
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                rpath = paths["result_out"]
                if rpath.exists() or rpath.is_symlink():
                    raise FileExistsError(f"refusing to overwrite result: {rpath}")
                res["result_path"] = str(rpath)
                res["result_written"] = True
                try:
                    (result_writer or _write_json_new)(rpath, res)
                except Exception:
                    res["result_written"] = False
                    res["result_path"] = None
                    raise
            except Exception as exc:  # noqa: BLE001
                res["result_write_error"] = f"{type(exc).__name__}: {exc}"
                if res["status"] != STATUS_RESULT_WRITE:
                    res["warnings"].append(f"result JSON write failed: {type(exc).__name__}: {exc}")
                res["ok"] = False
        if progress is not None:
            progress.finish(res)
        return res

    # success finalization: snapshot and result are both staged first.  A
    # final pre-commit deadline check locks the commit decision; once the
    # atomic publication sequence starts, success is never downgraded only in
    # memory.  Any publication failure rolls back/archives an orphan snapshot
    # (and a late-moved success result) before writing one consistent failure
    # result; canonical success snapshot and result are never left as a mixed
    # success/failure pair.
    if res.get("ok") is True:
        atomic_replace = publish_replace_fn or os.replace
        committed = False
        snap_replace_attempted = False
        result_replace_attempted = False
        result_published = False

        def discard_pending_snapshot() -> None:
            nonlocal snap_staging_pending
            for pending in (snap_staging_pending, snap_staging_original):
                try:
                    if pending is not None and pending.exists():
                        pending.unlink()
                except OSError as exc:
                    res["warnings"].append(f"could not discard snapshot staging file: {exc}")
            snap_staging_pending = None

        def archive_attempted_target(target: Optional[Path], attempted: bool, kind: str) -> bool:
            nonlocal snapshot_published, result_published
            if not attempted or target is None:
                return False
            try:
                present = target.exists() or target.is_symlink()
            except OSError:
                present = False
            if not present:
                return False
            base = target.with_name(f"{target.name}.orphan_{kind}.{os.getpid()}.{threading.get_ident()}")
            orphan = base
            n = 1
            while orphan.exists() or orphan.is_symlink():
                orphan = base.with_name(f"{base.name}.{n}")
                n += 1
            try:
                atomic_replace(str(target), str(orphan))
                res[f"orphan_{kind}_path"] = str(orphan)
                res[f"orphan_{kind}_archived"] = True
                res["warnings"].append(f"orphan {kind} archived from canonical evidence path: {orphan}")
                if kind == "snapshot":
                    snapshot_published = False
                else:
                    result_published = False
                return True
            except Exception as exc:  # noqa: BLE001
                try:
                    target.unlink()
                    res[f"orphan_{kind}_archived"] = False
                    res[f"orphan_{kind}_path"] = None
                    res[f"{kind}_target_removed_after_archive_failure"] = True
                    res[f"orphan_{kind}_archive_error"] = f"{type(exc).__name__}: {exc}"
                    res["warnings"].append(
                        f"orphan {kind} archive failed; removed canonical target to prevent inconsistency: "
                        f"{type(exc).__name__}: {exc}")
                except Exception as exc2:  # noqa: BLE001
                    res[f"orphan_{kind}_archived"] = False
                    res[f"orphan_{kind}_path"] = None
                    res[f"orphan_{kind}_archive_error"] = (
                        f"archive: {type(exc).__name__}: {exc}; unlink: {type(exc2).__name__}: {exc2}")
                    res["warnings"].append(f"orphan {kind} rollback failed: {res[f'orphan_{kind}_archive_error']}")
                if kind == "snapshot":
                    snapshot_published = False
                else:
                    result_published = False
                return False

        def archive_snapshot_if_attempted() -> bool:
            return archive_attempted_target(snap_pending_path, snap_replace_attempted, "snapshot")

        def archive_result_if_attempted() -> bool:
            return archive_attempted_target(rpath, result_replace_attempted, "result")

        def fail_publication(status: str, code: str, message: str, stage: str) -> None:
            nonlocal snapshot_published
            res["ok"] = False
            res["status"] = status
            res["error_code"] = code
            res["error"] = message
            res["stage"] = stage
            res["snapshot_written"] = False
            res["snapshot_path"] = None
            snapshot_published = False
            discard_pending_snapshot()

        out_dir.mkdir(parents=True, exist_ok=True)
        rpath = paths["result_out"]
        rpath_staging = rpath.with_name(
            f".{rpath.name}.staging.{os.getpid()}.{threading.get_ident()}")
        writer = result_writer or _write_json_new

        def rewrite_result_staging() -> None:
            if rpath_staging.exists() or rpath_staging.is_symlink():
                rpath_staging.unlink()
            res["result_path"] = str(rpath)
            res["result_written"] = True
            writer(rpath_staging, res)

        def publish_staged_result_final() -> None:
            nonlocal result_published
            if rpath.exists() or rpath.is_symlink():
                raise FileExistsError(f"refusing to overwrite result: {rpath}")
            atomic_replace(str(rpath_staging), str(rpath))
            result_published = True
            res["result_written"] = True
            res["result_path"] = str(rpath)

        try:
            if res.get("ok") is True and clock() >= deadline:
                res["deadline_failed_before_evidence_publish"] = True
                fail_publication(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                                 "overall wall-clock budget exhausted before evidence staging", "evidence_publish")
            if rpath.exists() or rpath.is_symlink():
                raise FileExistsError(f"refusing to overwrite result: {rpath}")
            if rpath_staging.exists() or rpath_staging.is_symlink():
                raise FileExistsError(f"result staging path already exists: {rpath_staging}")
            res["result_path"] = str(rpath)
            res["result_written"] = True
            writer(rpath_staging, res)
            if res.get("ok") is True and clock() >= deadline:
                res["deadline_failed_during_evidence_staging"] = True
                fail_publication(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                                 "overall wall-clock budget exhausted during evidence staging", "evidence_publish")
                rewrite_result_staging()
            # Final deadline decision before the commit point.  After this
            # check passes, a successful two-file commit is authoritative and
            # is never turned into FAILED_WALL_CLOCK only in memory.
            if res.get("ok") is True and clock() >= deadline:
                res["deadline_failed_before_commit"] = True
                fail_publication(STATUS_WALL_CLOCK, "WALL_CLOCK_TIMEOUT",
                                 "overall wall-clock budget exhausted at commit point check", "evidence_publish")
                rewrite_result_staging()

            if res.get("ok") is True:
                commit_started = True
                try:
                    if (snap_staging_pending is None or snap_pending_path is None or
                            not snap_staging_pending.is_file() or
                            snap_staging_pending.stat().st_size <= 0):
                        raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_STAGING_MISSING",
                                            "validated snapshot staging file is missing before publication",
                                            stage="emit_run_snapshot")
                    if snap_pending_path.exists() or snap_pending_path.is_symlink():
                        raise RunnerFailure(STATUS_SNAPSHOT, "SNAPSHOT_PATH_APPEARED",
                                            f"refusing to overwrite existing snapshot target: {snap_pending_path}",
                                            stage="emit_run_snapshot")
                    snap_replace_attempted = True
                    atomic_replace(str(snap_staging_pending), str(snap_pending_path))
                    snap_staging_pending = None
                    snapshot_published = True
                except Exception as exc:  # noqa: BLE001
                    if snap_replace_attempted:
                        archive_snapshot_if_attempted()
                    res["warnings"].append(f"snapshot atomic publication failed: {type(exc).__name__}: {exc}")
                    fail_publication(getattr(exc, "status", STATUS_SNAPSHOT),
                                     getattr(exc, "code", "SNAPSHOT_PUBLISH_FAILED"),
                                     str(getattr(exc, "message", f"{type(exc).__name__}: {exc}")),
                                     "emit_run_snapshot")
                    rewrite_result_staging()
                if res.get("ok") is True:
                    try:
                        if rpath.exists() or rpath.is_symlink():
                            raise FileExistsError(f"refusing to overwrite result: {rpath}")
                        result_replace_attempted = True
                        atomic_replace(str(rpath_staging), str(rpath))
                        result_published = True
                        committed = True
                        res["result_written"] = True
                        res["result_path"] = str(rpath)
                        # Commit complete: no deadline downgrade after this
                        # point; both canonical evidence files carry success.
                    except Exception as exc:  # noqa: BLE001
                        if result_replace_attempted:
                            archive_result_if_attempted()
                        if snap_replace_attempted:
                            archive_snapshot_if_attempted()
                        res["warnings"].append(f"result atomic publication failed: {type(exc).__name__}: {exc}")
                        fail_publication(STATUS_RESULT_WRITE, "RESULT_JSON_PUBLISH_FAILED",
                                         f"result JSON atomic publication failed: {type(exc).__name__}: {exc}",
                                         "result_json_publish")
                        rewrite_result_staging()
                if not res.get("ok") is True:
                    publish_staged_result_final()
            else:
                publish_staged_result_final()
        except Exception as exc:  # noqa: BLE001
            if committed:
                res["warnings"].append(f"post-commit auxiliary exception ignored: {type(exc).__name__}: {exc}")
            else:
                if res.get("ok") is True:
                    fail_publication(getattr(exc, "status", STATUS_RESULT_WRITE),
                                     getattr(exc, "code", "EVIDENCE_PUBLISH_FAILED"),
                                     f"{type(exc).__name__}: {exc}", "evidence_publish")
                    res["result_write_error"] = f"{type(exc).__name__}: {exc}"
                else:
                    res["result_write_error"] = res.get("result_write_error") or f"{type(exc).__name__}: {exc}"
                    res["warnings"].append(f"evidence publication path failed: {type(exc).__name__}: {exc}")
                if result_replace_attempted:
                    archive_result_if_attempted()
                if snap_replace_attempted:
                    archive_snapshot_if_attempted()
                try:
                    if not committed and not result_published:
                        rewrite_result_staging()
                        publish_staged_result_final()
                except Exception as exc2:  # noqa: BLE001
                    res["result_written"] = False
                    res["result_path"] = None
                    res["result_write_error"] = f"{type(exc2).__name__}: {exc2}"
                    res["warnings"].append(f"failure result JSON publication failed: {type(exc2).__name__}: {exc2}")
                    if snap_replace_attempted:
                        archive_snapshot_if_attempted()
        finally:
            try:
                if rpath_staging.exists():
                    rpath_staging.unlink()
            except OSError as exc:
                res["warnings"].append(f"could not discard result staging file: {exc}")
            discard_pending_snapshot()
            if not committed:
                if snap_replace_attempted:
                    archive_snapshot_if_attempted()
                snapshot_published = False
    if progress is not None:
        progress.finish(res)
    return res


def _axis_vector(name: Any) -> List[float]:
    """Axis letter/vector helper for extraction arguments (no hidden physics)."""
    if isinstance(name, (list, tuple)) and len(name) == 3:
        v = A.normalize_direction(name)
        if v is not None:
            return v
    m = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}
    return m.get(str(name or "z").strip().lower(), [0.0, 0.0, 1.0])
