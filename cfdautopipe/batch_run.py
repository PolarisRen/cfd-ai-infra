"""Minimal safe batch planning / execution orchestrator (offline-first).

Two distinct artifacts are used:

* an **immutable batch record** (``cfdautopipe.batch_record`` JSON) written
  exclusively (never overwritten) with ``batch_id``, it includes the plan /
  source hash, per-case YAML / mesh / input-file SHA-256, the case budget and
  expected outputs, the case count, initial per-case status and the approval
  *requirement*.  Its own ``record_sha256`` lets readers detect tampering.
* a **mutable batch state** (``<record>.state.json``) written atomically after
  every case with per-case status/progress, elapsed time, the explicit
  approval evidence actually used, completion-marker hashes and error records.

Safety rules kept by this module:

* planning / validation (``execute=False``) never imports the solver service,
  never launches ANSYS/Fluent and never writes a state file;
* execution requires an explicit approval (``approve=True`` plus
  ``approved_by`` or an approval file bound to batch_id / record_sha256 /
  plan_sha256); a missing or mismatched approval is refused before any case;
* execution is strictly sequential (``max_concurrency`` is fixed at 1);
* every case is re-hashed (YAML, mesh, inputs, aggregate input SHA) before
  execution / resume; any mismatch refuses without touching artifacts;
* existing artifacts are never overwritten: a fresh run refuses a non-empty
  output directory, and resume only skips a completed case when its completion
  marker still matches the recorded marker SHA and products exist.  A previous
  failed/cancelled/incomplete case whose output directory is non-empty stays
  preserved and is reported as ``blocked_existing_artifacts``;
* per-case failures are isolated (continue with the next case) except
  environment / license errors (``errors.looks_like_license``), which abort the
  remaining cases as ``not_run`` with an explicit reason.  KeyboardInterrupt
  records ``cancelled`` and leaves remaining cases ``not_run``;
* budgets: ``max_cases`` limits how many indexed cases may start,
  ``max_total_wall_s`` stops scheduling further cases once the invocation wall
  budget is used, and ``per_case_timeout_s`` caps the existing solver
  ``solve.stall_timeout_sec`` knob and is checked after each case.  A Python
  in-process solver call cannot be hard-killed without risking a leaked Fluent
  session, so timeout enforcement is cooperative and the limitation is
  recorded in the state.

No MCP tool is added here (the read-only MCP tool surface stays unchanged).
A real run still needs the user's explicit approval of the concrete plan and
budget; unit tests use a fake ``execute_fn`` only.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from cfdautopipe.mesh_contract import file_fingerprint, sha256_canonical

BATCH_SCHEMA_VERSION = "1.0"
BATCH_RECORD_KIND = "cfdautopipe.batch_record"
BATCH_STATE_KIND = "cfdautopipe.batch_state"

BATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")

_BUDGET_KEYS = ("max_cases", "per_case_timeout_s", "max_total_wall_s",
                "max_concurrency", "on_case_failure")
_CASE_BUDGET_KEYS = ("per_case_timeout_s",)
_NOT_RUN_REASONS = (
    "max_cases_budget", "wall_budget_exhausted", "per_case_timeout_exceeded",
    "aborted_env_error", "cancelled", "not_scheduled",
)
_CASE_FAILURE_STATUSES = ("failed", "timeout", "blocked_existing_artifacts")


class BatchError(RuntimeError):
    """Structured refusal / failure from the batch layer."""

    def __init__(self, message: str, *, code: str = "batch_error",
                 details: Optional[Any] = None):
        super().__init__(message)
        self.code = code
        self.details = details

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "ok": False, "refused": True, "executed": False,
            "solver_started": False, "code": self.code, "message": str(self),
        }
        if self.details is not None:
            out["details"] = self.details
        return out


class BatchValidationError(BatchError):
    def __init__(self, message: str, *, code: str = "validation_failed",
                 details: Optional[Any] = None):
        super().__init__(message, code=code, details=details)


class BatchApprovalError(BatchError):
    def __init__(self, message: str, *, code: str = "approval_required",
                 details: Optional[Any] = None):
        super().__init__(message, code=code, details=details)


class BatchResumeError(BatchError):
    def __init__(self, message: str, *, code: str = "resume_refused",
                 details: Optional[Any] = None):
        super().__init__(message, code=code, details=details)


# ---------------------------------------------------------------------------
# small deterministic helpers
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _new_batch_id() -> str:
    return f"batch-{_utc_stamp()}-{secrets.token_hex(3)}"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve_path(raw: Any, base: Path) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = base / p
    return str(p.resolve())


def _file_info(path: Any) -> Dict[str, Any]:
    """Current on-disk identity of one file (never trusts declared hashes)."""
    if path is None or not str(path).strip():
        return {"path": None, "bytes": None, "sha256": None,
                "exists": False, "sha256_source": None}
    fp = file_fingerprint(str(path))
    return {"path": fp.get("path"), "bytes": fp.get("bytes"),
            "sha256": fp.get("sha256"), "exists": bool(fp.get("exists")),
            "sha256_source": fp.get("sha256_source")}


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(str(tmp), str(path))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# budgets
# ---------------------------------------------------------------------------

def _positive_number(value: Any, name: str, *, integer: bool = False) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, bool):
        raise BatchValidationError(f"{name} must be a positive number", code="invalid_budget")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise BatchValidationError(f"{name} must be a positive number, got {value!r}",
                                   code="invalid_budget") from exc
    if not math.isfinite(num) or num <= 0:
        raise BatchValidationError(f"{name} must be a positive finite number, got {value!r}",
                                   code="invalid_budget")
    if integer:
        if int(num) != num:
            raise BatchValidationError(f"{name} must be a positive integer, got {value!r}",
                                       code="invalid_budget")
        return int(num)
    return float(num)


def normalize_budget(raw: Any = None) -> Dict[str, Any]:
    """Validate a batch budget.  Only sequential execution is supported."""
    raw_map = raw if isinstance(raw, Mapping) else {}
    if raw is not None and not isinstance(raw, Mapping):
        raise BatchValidationError("budget must be a JSON object", code="invalid_budget")
    unknown = sorted(set(raw_map) - set(_BUDGET_KEYS))
    if unknown:
        raise BatchValidationError(f"unknown budget field(s): {unknown}", code="invalid_budget")
    concurrency = raw_map.get("max_concurrency")
    if concurrency is not None:
        try:
            concurrency_i = int(concurrency)
        except (TypeError, ValueError) as exc:
            raise BatchValidationError("budget.max_concurrency must be 1 (sequential only)",
                                       code="unsupported_concurrency") from exc
        if concurrency_i != 1 or isinstance(concurrency, bool):
            raise BatchValidationError("budget.max_concurrency must be 1; concurrent batch execution is not enabled",
                                       code="unsupported_concurrency")
    on_failure = str(raw_map.get("on_case_failure") or "continue").strip().lower()
    if on_failure != "continue":
        raise BatchValidationError("budget.on_case_failure currently supports only 'continue' (failures are isolated; environment errors abort)",
                                   code="invalid_budget")
    return {
        "max_concurrency": 1,
        "max_cases": _positive_number(raw_map.get("max_cases"), "budget.max_cases", integer=True),
        "per_case_timeout_s": _positive_number(raw_map.get("per_case_timeout_s"),
                                               "budget.per_case_timeout_s"),
        "max_total_wall_s": _positive_number(raw_map.get("max_total_wall_s"),
                                             "budget.max_total_wall_s"),
        "on_case_failure": "continue",
    }


def normalize_case_budget(raw: Any = None) -> Dict[str, Any]:
    raw_map = raw if isinstance(raw, Mapping) else {}
    if raw is not None and not isinstance(raw, Mapping):
        raise BatchValidationError("case budget must be a JSON object", code="invalid_budget")
    unknown = sorted(set(raw_map) - set(_CASE_BUDGET_KEYS))
    if unknown:
        raise BatchValidationError(f"unknown case budget field(s): {unknown}", code="invalid_budget")
    return {
        "per_case_timeout_s": _positive_number(raw_map.get("per_case_timeout_s"),
                                               "case budget.per_case_timeout_s"),
    }


def _tighten_budget(base: Mapping[str, Any], override: Any = None) -> Dict[str, Any]:
    """Apply an execution-time override; it may only tighten, never widen."""
    out = normalize_budget(base)
    if override is None:
        return out
    ov = normalize_budget(override)
    for key in ("max_cases", "per_case_timeout_s", "max_total_wall_s"):
        if ov.get(key) is None:
            continue
        if out.get(key) is None:
            out[key] = ov[key]
        else:
            out[key] = min(out[key], ov[key])
    return out


# ---------------------------------------------------------------------------
# record building / persistence
# ---------------------------------------------------------------------------

def _case_fingerprint(record: Mapping[str, Any], case: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "case_id": case.get("case_id"),
        "plan_sha256": record.get("plan_sha256"),
        "yaml_sha256": (case.get("yaml") or {}).get("sha256"),
        "mesh_sha256": (case.get("mesh") or {}).get("sha256"),
        "inputs_sha256": (case.get("inputs") or {}).get("sha256"),
    }


def _record_binding(record: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "plan_sha256": record.get("plan_sha256"),
        "cases": [_case_fingerprint(record, c) for c in (record.get("cases") or [])],
    }


def _plan_sha_body(record: Mapping[str, Any]) -> Dict[str, Any]:
    source = record.get("source") or {}
    return {
        "schema_version": BATCH_SCHEMA_VERSION,
        "source": {k: source.get(k) for k in ("kind", "plan_id", "plan_hash")},
        "budget": record.get("budget"),
        "blocked_cases": record.get("blocked_cases") or [],
        "cases": [{
            "case_index": c.get("case_index"),
            "case_id": c.get("case_id"),
            "yaml": {"sha256": (c.get("yaml") or {}).get("sha256")},
            "mesh": {"sha256": (c.get("mesh") or {}).get("sha256")},
            "inputs": {"sha256": (c.get("inputs") or {}).get("sha256")},
            "output_dir": c.get("output_dir"),
            "expected_outputs": c.get("expected_outputs"),
            "budget": c.get("budget"),
        } for c in (record.get("cases") or [])],
    }


def _compute_plan_sha(record: Mapping[str, Any]) -> str:
    return sha256_canonical(_plan_sha_body(record))


def _read_yaml_mapping(ypath: Path, case_id: str):
    """Read raw YAML bytes and a parsed mapping without normalizing a config."""
    try:
        raw_bytes = ypath.read_bytes()
    except OSError as exc:
        raise BatchValidationError(f"case {case_id}: cannot read YAML: {exc}",
                                   code="yaml_unreadable") from exc
    try:
        import yaml
        parsed = yaml.safe_load(raw_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise BatchValidationError(f"case {case_id}: YAML parse failed: {exc}",
                                   code="yaml_invalid") from exc
    if not isinstance(parsed, Mapping):
        raise BatchValidationError(f"case {case_id}: YAML root must be a mapping",
                                   code="yaml_invalid")
    return raw_bytes, parsed


def _fingerprint_case(case_id: str, yaml_path: Any, *, output_dir: Any = None,
                      output_base: Optional[Path] = None,
                      expected_outputs: Optional[List[str]] = None,
                      per_case_timeout_s: Optional[float] = None) -> Dict[str, Any]:
    ypath = Path(str(yaml_path)).expanduser().resolve()
    if not ypath.is_file():
        raise BatchValidationError(f"case {case_id}: YAML file not found: {ypath}",
                                   code="yaml_missing")
    raw_bytes, parsed = _read_yaml_mapping(ypath, case_id)
    yaml_sha = _sha256_bytes(raw_bytes)

    base = ypath.parent
    load_error: Optional[str] = None
    cfg = None
    try:
        from cfdautopipe.config import load_sim
        cfg = load_sim(ypath)
    except Exception as exc:  # noqa: BLE001
        load_error = f"{type(exc).__name__}: {exc}"

    if cfg is not None:
        cfg_name = str(cfg.name or case_id)
        case_file = str(cfg.case_file or "").strip() or None
        geo_file = str(cfg.geometry.file or "").strip() or None
        restart_file = str(getattr(cfg.solve, "restart_file", "") or "").strip() or None
        cfg_output = str(cfg.output_dir or "").strip() or None
    else:
        raw_geo = parsed.get("geometry") if isinstance(parsed.get("geometry"), Mapping) else {}
        raw_solve = parsed.get("solve") if isinstance(parsed.get("solve"), Mapping) else {}
        cfg_name = str(parsed.get("name") or case_id)
        case_file = _resolve_path(parsed.get("case_file"), base)
        geo_file = _resolve_path(raw_geo.get("file"), base)
        restart_file = _resolve_path(raw_solve.get("restart_file"), base)
        cfg_output = _resolve_path(parsed.get("output_dir"), base)

    out_base = output_base or base
    if output_dir is not None and str(output_dir).strip():
        out_dir = _resolve_path(output_dir, out_base)
    elif cfg_output:
        out_dir = _resolve_path(cfg_output, base)
    else:
        out_dir = str((base / "runs" / case_id).resolve())

    inputs: List[Dict[str, Any]] = [{
        "role": "yaml", "path": str(ypath), "bytes": len(raw_bytes),
        "sha256": yaml_sha, "exists": True,
    }]
    mesh_entry: Optional[Dict[str, Any]] = None
    if case_file:
        info = _file_info(case_file)
        mesh_entry = {"role": "case_file", **info}
        inputs.append({"role": "case_file", **info})
    if geo_file and geo_file != case_file:
        info = _file_info(geo_file)
        inputs.append({"role": "geometry", **info})
    if restart_file:
        info = _file_info(restart_file)
        inputs.append({"role": "restart_file", **info})
    if mesh_entry is None and geo_file:
        mesh_entry = next((f for f in inputs if f.get("role") == "geometry"), None)
    if mesh_entry is None:
        mesh_entry = {"role": None, "path": None, "bytes": None,
                      "sha256": None, "exists": False, "sha256_source": None}
    mesh_entry = dict(mesh_entry)

    inputs_sha = sha256_canonical([
        {"role": f.get("role"), "path": f.get("path"),
         "sha256": f.get("sha256"), "bytes": f.get("bytes")}
        for f in inputs
    ])
    outputs = [str(x).strip() for x in (expected_outputs or []) if str(x).strip()]
    if not outputs:
        raise BatchValidationError(f"case {case_id}: expected_outputs must be a non-empty list",
                                   code="expected_outputs_missing")
    return {
        "case_id": case_id,
        "name": cfg_name,
        "yaml": {"path": str(ypath), "bytes": len(raw_bytes), "sha256": yaml_sha},
        "mesh": mesh_entry,
        "inputs": {
            "sha256": inputs_sha,
            "files": inputs,
            "complete": all(bool(f.get("exists")) for f in inputs),
        },
        "output_dir": out_dir,
        "expected_outputs": outputs,
        "budget": {"per_case_timeout_s": per_case_timeout_s},
        "config_load_error": load_error,
        "status": "pending",
    }


def _check_case_paths(cases: List[Mapping[str, Any]]) -> None:
    seen_ids: Dict[str, str] = {}
    seen_dirs: List[Tuple[str, str]] = []
    for c in cases:
        cid = str(c.get("case_id") or "")
        if not CASE_ID_RE.fullmatch(cid):
            raise BatchValidationError(f"invalid case_id {cid!r} (allowed: letters, digits, _ . -; max 80)",
                                       code="invalid_case_id")
        key_id = cid.casefold()
        if key_id in seen_ids:
            raise BatchValidationError(f"duplicate case_id: {cid!r}", code="duplicate_case_id")
        seen_ids[key_id] = cid
        out = c.get("output_dir")
        if not out:
            raise BatchValidationError(f"case {cid}: output_dir missing", code="output_dir_missing")
        norm = os.path.normcase(str(Path(str(out)).expanduser().resolve()))
        for other_norm, other_cid in seen_dirs:
            if norm == other_norm:
                raise BatchValidationError(
                    f"cases {other_cid!r} and {cid!r} share output_dir {out!r}; refusing ambiguous/overwriting batch",
                    code="duplicate_output_dir")
            try:
                a, b = Path(norm), Path(other_norm)
                if a in b.parents or b in a.parents:
                    raise BatchValidationError(
                        f"cases {other_cid!r} and {cid!r} have nested output_dir ({other_norm!r} / {norm!r}); refusing",
                        code="nested_output_dir")
            except ValueError:
                pass
        seen_dirs.append((norm, cid))


def _make_record(*, source: Mapping[str, Any], budget: Mapping[str, Any],
                 cases: List[Dict[str, Any]], blocked_cases: List[Dict[str, Any]],
                 batch_id: Optional[str] = None, created_at: Optional[str] = None) -> Dict[str, Any]:
    _check_case_paths(cases)
    if batch_id is None:
        batch_id = _new_batch_id()
    if not BATCH_ID_RE.fullmatch(str(batch_id)):
        raise BatchValidationError(f"invalid batch_id {batch_id!r}", code="invalid_batch_id")
    record: Dict[str, Any] = {
        "kind": BATCH_RECORD_KIND,
        "schema_version": BATCH_SCHEMA_VERSION,
        "batch_id": str(batch_id),
        "created_at": created_at or now_iso(),
        "immutable": True,
        "source": dict(source),
        "budget": dict(budget),
        "case_total": len(cases),
        "approval": {
            "required": True,
            "approved": False,
            "approved_by": None,
            "approved_at": None,
            "approval_ref": None,
            "rule": ("explicit approval required at execution: --approve --approved-by NAME "
                     "(optionally --approval-ref REF) or --approval-file PATH bound to "
                     "batch_id / record_sha256 / plan_sha256; actual approval evidence is "
                     "recorded in the mutable batch state"),
        },
        "blocked_cases": blocked_cases,
        "cases": cases,
        "notes": [
            "planning/validation is offline and never launches Fluent",
            "single concurrency (sequential) only; per-case failures are isolated",
            "existing artifacts are never overwritten; resume requires matching hashes",
            "this record is immutable: never overwrite it; runtime progress lives in <record>.state.json",
        ],
    }
    record["plan_sha256"] = _compute_plan_sha(record)
    record["record_sha256"] = sha256_canonical(record)
    return record


def _build_from_study_plan(plan: Mapping[str, Any], src: Path, *, budget: Any,
                           batch_id: Optional[str], created_at: Optional[str]) -> Dict[str, Any]:
    from cfdautopipe import study_plan as SP

    stored_hash = str(plan.get("plan_hash") or "")
    computed = SP.compute_plan_hash(plan)
    if not stored_hash or stored_hash != computed:
        raise BatchValidationError(
            "study plan_hash mismatch: plan.json changed or lacks plan_hash; refusing to build a batch",
            code="plan_hash_mismatch")
    if plan.get("status") != "ready_for_review":
        raise BatchValidationError(
            f"study plan status is {plan.get('status')!r}, not 'ready_for_review'; resolve questions first",
            code="study_plan_not_ready",
            details=[q.get("id") for q in (plan.get("questions") or []) if isinstance(q, Mapping)])
    goal = plan.get("goal") if isinstance(plan.get("goal"), Mapping) else {}
    expected = [str(x) for x in (goal.get("canonical_outputs") or []) if str(x).strip()]
    if not expected and isinstance(plan.get("outputs"), Mapping):
        expected = [str(k) for k in plan["outputs"].keys()]
    if not expected:
        raise BatchValidationError("study plan has no canonical outputs to bind expected_outputs",
                                   code="expected_outputs_missing")
    batch_budget = normalize_budget(budget)
    bundle_dir = src.parent
    cases: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    for raw_case in SP.iter_cases(plan):
        if raw_case.get("readiness") != "ready_for_review" or raw_case.get("blocking_questions"):
            blocked.append({
                "case_id": raw_case.get("case_id"),
                "readiness": raw_case.get("readiness"),
                "blocking_questions": list(raw_case.get("blocking_questions") or []),
            })
            continue
        yaml_rel = raw_case.get("yaml_relpath") or f"cases/{raw_case.get('config_name')}.yaml"
        yaml_path = (bundle_dir / str(yaml_rel)).resolve()
        case_id = str(raw_case.get("case_id") or f"case_{len(cases) + 1:04d}")
        entry = _fingerprint_case(
            case_id, yaml_path,
            output_dir=raw_case.get("output_dir"),
            output_base=bundle_dir,
            expected_outputs=expected,
            per_case_timeout_s=None,
        )
        entry["case_index"] = len(cases) + 1
        entry["study"] = {
            "readiness": raw_case.get("readiness"),
            "conditions": _jsonable(raw_case.get("conditions") or {}),
            "mesh_variant_key": raw_case.get("mesh_variant_key"),
        }
        cases.append(entry)
    if not cases:
        raise BatchValidationError("study plan has no ready cases", code="no_ready_cases")
    source = {
        "kind": "study_plan",
        "path": str(src),
        "sha256": _file_info(src).get("sha256"),
        "plan_id": plan.get("plan_id"),
        "plan_hash": computed,
    }
    return _make_record(source=source, budget=batch_budget, cases=cases,
                        blocked_cases=blocked, batch_id=batch_id, created_at=created_at)


def _build_from_manifest(doc: Mapping[str, Any], src: Path, *, budget: Any,
                         batch_id: Optional[str], created_at: Optional[str]) -> Dict[str, Any]:
    raw_cases = doc.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise BatchValidationError("manifest must contain a non-empty cases list", code="cases_missing")
    batch_budget = normalize_budget(doc.get("budget"))
    if budget is not None:
        batch_budget = _tighten_budget(batch_budget, budget)
    cases: List[Dict[str, Any]] = []
    for i, rc in enumerate(raw_cases, start=1):
        if not isinstance(rc, Mapping):
            raise BatchValidationError(f"manifest case #{i} must be an object", code="invalid_manifest")
        case_id = str(rc.get("case_id") or f"case_{i:04d}").strip()
        if not CASE_ID_RE.fullmatch(case_id):
            raise BatchValidationError(f"invalid case_id {case_id!r}", code="invalid_case_id")
        yaml_raw = (rc.get("yaml") or rc.get("yaml_file") or rc.get("config_file")
                    or rc.get("config_path")
                    or (rc.get("config") if isinstance(rc.get("config"), str) else None))
        if not isinstance(yaml_raw, str) or not yaml_raw.strip():
            raise BatchValidationError(
                f"case {case_id}: missing yaml path (inline config is not supported; write a YAML file first)",
                code="yaml_missing")
        yaml_path = _resolve_path(yaml_raw, src.parent)
        exp_raw = rc.get("expected_outputs")
        if exp_raw is None:
            exp_raw = rc.get("outputs")
        if not isinstance(exp_raw, (list, tuple)) or not any(str(x).strip() for x in exp_raw):
            raise BatchValidationError(
                f"case {case_id}: expected_outputs must be a non-empty list of output names",
                code="expected_outputs_missing")
        expected = [str(x).strip() for x in exp_raw if str(x).strip()]
        cb = normalize_case_budget(rc.get("budget"))
        entry = _fingerprint_case(
            case_id, yaml_path,
            output_dir=rc.get("output_dir"),
            output_base=src.parent,
            expected_outputs=expected,
            per_case_timeout_s=cb.get("per_case_timeout_s"),
        )
        entry["case_index"] = len(cases) + 1
        cases.append(entry)
    source = {
        "kind": "manifest",
        "path": str(src),
        "sha256": _file_info(src).get("sha256"),
        "title": doc.get("title") or src.stem,
        "plan_id": None,
        "plan_hash": None,
    }
    return _make_record(source=source, budget=batch_budget, cases=cases,
                        blocked_cases=[], batch_id=batch_id, created_at=created_at)


def build_batch_record(source: Any, *, budget: Any = None,
                       batch_id: Optional[str] = None,
                       created_at: Optional[str] = None) -> Dict[str, Any]:
    """Build an immutable batch record from a study plan bundle or manifest.

    Offline only: reads JSON/YAML and hashes input files; never runs a solver.
    """
    src = Path(str(source)).expanduser().resolve()
    if src.is_dir():
        src = src / "plan.json"
    if not src.is_file():
        raise BatchValidationError(f"batch source not found: {src}", code="source_not_found")
    try:
        doc = json.loads(src.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        raise BatchValidationError(f"batch source is not valid JSON: {src} ({exc})",
                                   code="source_invalid") from exc
    if not isinstance(doc, Mapping):
        raise BatchValidationError("batch source must be a JSON object", code="source_invalid")
    if doc.get("kind") == BATCH_RECORD_KIND or (
            "record_sha256" in doc and "batch_id" in doc and "cases" in doc):
        raise BatchValidationError(
            "source is already a batch record; pass it directly to run_batch_record / --execute",
            code="source_is_batch_record")
    if "plan_hash" in doc and isinstance(doc.get("cases"), list) and any(
            isinstance(c, Mapping) and ("readiness" in c or "yaml_relpath" in c)
            for c in doc["cases"]):
        return _build_from_study_plan(doc, src, budget=budget, batch_id=batch_id,
                                      created_at=created_at)
    if isinstance(doc.get("cases"), list):
        return _build_from_manifest(doc, src, budget=budget, batch_id=batch_id,
                                    created_at=created_at)
    raise BatchValidationError(
        "unrecognized batch source: expected a study plan JSON (with plan_hash/cases) or a manifest JSON (with cases)",
        code="source_unrecognized")


def is_batch_record_file(path: Any) -> bool:
    try:
        p = Path(str(path)).expanduser()
        if not p.is_file():
            return False
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
        return isinstance(doc, Mapping) and doc.get("kind") == BATCH_RECORD_KIND
    except Exception:  # noqa: BLE001
        return False


def write_batch_record(record: Mapping[str, Any], path: Any) -> str:
    """Exclusively create the immutable batch record; never overwrites."""
    target = Path(str(path)).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(_jsonable(record), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(data.decode("utf-8"))
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
    except FileExistsError as exc:
        raise BatchError(
            f"batch record already exists: {target}; refusing to overwrite an immutable batch record",
            code="record_exists") from exc
    return str(target.resolve())


def load_batch_record(path: Any) -> Dict[str, Any]:
    p = Path(str(path)).expanduser()
    if not p.is_file():
        raise BatchError(f"batch record not found: {p}", code="record_not_found")
    try:
        rec = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        raise BatchError(f"batch record is not valid JSON: {p} ({exc})",
                         code="record_invalid") from exc
    if not isinstance(rec, Mapping) or rec.get("kind") != BATCH_RECORD_KIND:
        raise BatchError("not a cfdautopipe batch record", code="record_invalid")
    body = {k: v for k, v in rec.items() if k != "record_sha256"}
    if sha256_canonical(body) != rec.get("record_sha256"):
        raise BatchError(
            "batch record integrity check failed (record_sha256 mismatch); refusing to use a modified record",
            code="record_integrity_error")
    if _compute_plan_sha(rec) != rec.get("plan_sha256"):
        raise BatchError("batch record plan_sha256 check failed; refusing a modified record",
                         code="record_integrity_error")
    return dict(rec)


def default_state_path(record_path: Any) -> Path:
    p = Path(str(record_path)).expanduser().resolve()
    return p.with_name(p.stem + ".state.json")


def default_job_store_path(record_path: Any) -> Path:
    p = Path(str(record_path)).expanduser().resolve()
    return p.with_name(p.stem + ".jobs")


# ---------------------------------------------------------------------------
# validation / preflight (read-only)
# ---------------------------------------------------------------------------

def verify_batch_record(record: Mapping[str, Any], *, check_outputs: bool = False) -> Dict[str, Any]:
    """Re-hash every bound input and run the existing config/preflight gates.

    Pure offline/read-only.  Never launches ANSYS/Fluent and never writes.
    """
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    reports: List[Dict[str, Any]] = []
    cases = record.get("cases") if isinstance(record.get("cases"), list) else []
    if not isinstance(record.get("batch_id"), str) or not record.get("batch_id"):
        errors.append({"code": "batch_id_missing", "message": "batch_id missing"})
    if not isinstance(record.get("plan_sha256"), str) or not record.get("plan_sha256"):
        errors.append({"code": "plan_sha_missing", "message": "plan_sha256 missing"})
    if record.get("case_total") != len(cases):
        errors.append({"code": "case_total_mismatch",
                       "message": f"case_total={record.get('case_total')} != len(cases)={len(cases)}"})
    if not cases:
        errors.append({"code": "no_cases", "message": "batch record has no cases"})

    try:
        from cfdautopipe.config import load_sim
        from cfdautopipe import preflight as _preflight
    except Exception as exc:  # noqa: BLE001
        load_sim = None  # type: ignore[assignment]
        _preflight = None  # type: ignore[assignment]
        errors.append({"code": "preflight_unavailable",
                       "message": f"preflight/config modules unavailable: {type(exc).__name__}: {exc}"})

    fp_cache: Dict[str, Dict[str, Any]] = {}

    def current(path: Any) -> Dict[str, Any]:
        key = str(path) if path is not None else ""
        if key not in fp_cache:
            fp_cache[key] = _file_info(path)
        return fp_cache[key]

    normalized_dirs: List[Tuple[str, str]] = []
    for idx, c in enumerate(cases, start=1):
        if not isinstance(c, Mapping):
            errors.append({"code": "invalid_case", "message": f"case #{idx} is not an object"})
            continue
        cid = str(c.get("case_id") or f"case_{idx}")
        c_errs: List[Dict[str, Any]] = []
        c_warns: List[str] = []

        y = c.get("yaml") if isinstance(c.get("yaml"), Mapping) else {}
        y_path = y.get("path")
        y_cur = current(y_path)
        if not y_cur.get("exists"):
            c_errs.append({"code": "yaml_missing", "message": f"YAML not found: {y_path}"})
        elif y_cur.get("sha256") != y.get("sha256"):
            c_errs.append({"code": "yaml_sha256_mismatch",
                           "message": f"YAML SHA-256 differs from batch record: {y_path}"})

        m = c.get("mesh") if isinstance(c.get("mesh"), Mapping) else {}
        m_path = m.get("path")
        if not m_path:
            c_errs.append({"code": "mesh_missing", "message": "no case_file/geometry mesh bound"})
        else:
            m_cur = current(m_path)
            if not m_cur.get("exists"):
                c_errs.append({"code": "mesh_missing", "message": f"mesh/case_file not found: {m_path}"})
            elif m_cur.get("sha256") != m.get("sha256"):
                c_errs.append({"code": "mesh_sha256_mismatch",
                               "message": f"mesh/case_file SHA-256 differs from batch record: {m_path}"})

        inp = c.get("inputs") if isinstance(c.get("inputs"), Mapping) else {}
        in_files = inp.get("files") if isinstance(inp.get("files"), list) else []
        recomputed_files: List[Dict[str, Any]] = []
        for f in in_files:
            if not isinstance(f, Mapping):
                continue
            f_path = f.get("path")
            f_cur = current(f_path)
            if not f_cur.get("exists"):
                c_errs.append({"code": "input_file_missing",
                               "message": f"input ({f.get('role')}) not found: {f_path}"})
            elif f_cur.get("sha256") != f.get("sha256"):
                c_errs.append({"code": "inputs_sha256_mismatch",
                               "message": f"input ({f.get('role')}) SHA-256 differs from batch record: {f_path}"})
            recomputed_files.append({"role": f.get("role"), "path": f_path,
                                     "sha256": f_cur.get("sha256"), "bytes": f_cur.get("bytes")})
        if not in_files:
            c_errs.append({"code": "inputs_missing", "message": "no inputs recorded for case"})
        else:
            recomputed_sha = sha256_canonical(recomputed_files)
            if recomputed_sha != inp.get("sha256"):
                c_errs.append({"code": "inputs_sha256_mismatch",
                               "message": "aggregate inputs SHA-256 does not match batch record"})

        expected = c.get("expected_outputs")
        if not isinstance(expected, list) or not any(str(x).strip() for x in expected):
            c_errs.append({"code": "expected_outputs_missing",
                           "message": "expected_outputs missing/empty"})

        if c.get("config_load_error"):
            c_errs.append({"code": "config_invalid", "message": str(c.get("config_load_error"))})
        run_ready_res: Optional[Mapping[str, Any]] = None
        if load_sim is not None and y_cur.get("exists") and not any(
                e["code"] == "yaml_sha256_mismatch" for e in c_errs):
            cfg = None
            try:
                cfg = load_sim(y_path)
            except Exception as exc:  # noqa: BLE001
                if not c.get("config_load_error"):
                    c_errs.append({"code": "config_invalid",
                                   "message": f"{type(exc).__name__}: {exc}"})
            if cfg is not None and _preflight is not None:
                try:
                    run_ready_res = _preflight.run_ready(cfg)
                except Exception as exc:  # noqa: BLE001
                    c_errs.append({"code": "preflight_failed",
                                   "message": f"run_ready raised {type(exc).__name__}: {exc}"})
                else:
                    for msg in run_ready_res.get("errors") or []:
                        c_errs.append({"code": "preflight_error", "message": str(msg)})
                    for msg in run_ready_res.get("warnings") or []:
                        c_warns.append(str(msg))
                if cfg is not None:
                    try:
                        rec_out = Path(str(c.get("output_dir") or "")).resolve()
                        cfg_out = Path(str(cfg.output_dir or "")).resolve()
                        if str(rec_out).casefold() != str(cfg_out).casefold():
                            c_warns.append("record output_dir differs from the YAML output_dir; the record value is used for execution")
                    except Exception:  # noqa: BLE001
                        pass

        out_dir = c.get("output_dir")
        existing = False
        if out_dir:
            op = Path(str(out_dir))
            if op.exists():
                if op.is_file():
                    existing = True
                else:
                    try:
                        existing = any(op.iterdir())
                    except OSError:
                        existing = True
        if existing:
            c_warns.append("existing_artifacts_in_output_dir")
        if out_dir:
            norm = os.path.normcase(str(Path(str(out_dir)).expanduser().resolve()))
            for other_norm, other_cid in normalized_dirs:
                if norm == other_norm:
                    c_errs.append({"code": "duplicate_output_dir",
                                   "message": f"output_dir duplicates case {other_cid}: {out_dir}"})
                else:
                    try:
                        a, b = Path(norm), Path(other_norm)
                        if a in b.parents or b in a.parents:
                            c_errs.append({"code": "nested_output_dir",
                                           "message": f"output_dir overlaps case {other_cid}: {out_dir}"})
                    except ValueError:
                        pass
            normalized_dirs.append((norm, cid))

        for e in c_errs:
            errors.append({"case_id": cid, **e})
        for w in c_warns:
            warnings.append({"case_id": cid, "message": w})
        reports.append({
            "case_index": c.get("case_index"),
            "case_id": cid,
            "name": c.get("name"),
            "ok": not c_errs,
            "yaml_ok": not any(e["code"] in ("yaml_missing", "yaml_sha256_mismatch") for e in c_errs),
            "mesh_ok": not any(e["code"] in ("mesh_missing", "mesh_sha256_mismatch") for e in c_errs),
            "inputs_ok": not any(e["code"] in ("inputs_sha256_mismatch", "input_file_missing", "inputs_missing") for e in c_errs),
            "config_ok": not any(e["code"] == "config_invalid" for e in c_errs),
            "run_ready": (None if run_ready_res is None else {
                "ok": bool(run_ready_res.get("ok")),
                "errors": [str(x) for x in (run_ready_res.get("errors") or [])],
                "warnings": [str(x) for x in (run_ready_res.get("warnings") or [])],
            }),
            "existing_artifacts": existing,
            "output_dir": out_dir,
            "expected_outputs": expected if isinstance(expected, list) else [],
            "errors": c_errs,
            "warnings": c_warns,
        })
    return {"ok": not errors, "errors": errors, "warnings": warnings, "cases": reports}


# ---------------------------------------------------------------------------
# approval
# ---------------------------------------------------------------------------

def resolve_approval(record: Mapping[str, Any], *, approve: bool = False,
                     approved_by: Any = None, approval_ref: Any = None,
                     approval_file: Any = None,
                     now: Optional[str] = None) -> Dict[str, Any]:
    """Require explicit, bound approval evidence before any execution.

    Either ``approve=True`` with a non-empty ``approved_by`` OR an approval
    JSON file (with ``approved_by`` inside) is accepted.  If the file declares
    ``batch_id`` / ``record_sha256`` / ``plan_sha256`` they must match exactly.
    """
    file_data: Optional[Mapping[str, Any]] = None
    file_path: Optional[str] = None
    file_sha: Optional[str] = None
    if approval_file:
        p = Path(str(approval_file)).expanduser()
        if not p.is_file():
            raise BatchApprovalError(f"approval file not found: {p}", code="approval_file_missing")
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            raise BatchApprovalError(f"approval file is not valid JSON: {exc}",
                                     code="approval_file_invalid") from exc
        if not isinstance(raw, Mapping):
            raise BatchApprovalError("approval file must contain a JSON object",
                                     code="approval_file_invalid")
        if "approved" in raw and raw.get("approved") is not True:
            raise BatchApprovalError("approval file says approved is not true",
                                     code="approval_file_not_approved")
        checks = (("batch_id", record.get("batch_id"), "batch_id"),
                  ("record_sha256", record.get("record_sha256"), "record_sha256"),
                  ("plan_sha256", record.get("plan_sha256"), "plan_sha256"))
        for key, expected, label in checks:
            if raw.get(key) is not None and str(raw.get(key)) != str(expected):
                raise BatchApprovalError(
                    f"approval file {label} does not match this batch record",
                    code="approval_binding_mismatch")
        file_data = raw
        file_path = str(p.resolve())
        file_sha = _file_info(file_path).get("sha256")

    explicit = bool(approve) or file_data is not None
    if not explicit:
        raise BatchApprovalError(
            "execution refused: explicit approval required (--approve --approved-by NAME or --approval-file PATH)",
            code="approval_required")

    by = str(approved_by).strip() if approved_by is not None else ""
    if file_data is not None:
        file_by = file_data.get("approved_by") or file_data.get("by") or ""
        file_by = str(file_by).strip()
        if by and file_by and by.casefold() != file_by.casefold():
            raise BatchApprovalError(
                "approved_by conflicts with the approval file's approved_by",
                code="approval_identity_conflict")
        by = by or file_by
    if not by:
        raise BatchApprovalError(
            "explicit approval requires a non-empty approver identity (--approved-by NAME or approval file approved_by)",
            code="missing_approved_by")

    approval: Dict[str, Any] = {
        "required": True,
        "approved": True,
        "approved_by": by[:160],
        "approved_at": None,
        "approval_ref": None,
        "approval_file": file_path,
        "approval_file_sha256": file_sha,
        "batch_id": record.get("batch_id"),
        "record_sha256": record.get("record_sha256"),
        "plan_sha256": record.get("plan_sha256"),
    }
    if file_data is not None:
        file_at = file_data.get("approved_at")
        if isinstance(file_at, str) and file_at.strip():
            approval["approved_at"] = file_at.strip()[:80]
            approval["approved_at_source"] = "approval_file"
        ref = file_data.get("approval_ref") or file_data.get("ref")
        if ref is not None and str(ref).strip():
            approval["approval_ref"] = str(ref).strip()[:200]
    if not approval["approved_at"]:
        approval["approved_at"] = now or now_iso()
        approval["approved_at_source"] = "run_time"
    if approval_ref is not None and str(approval_ref).strip():
        approval["approval_ref"] = str(approval_ref).strip()[:200]
    return approval


# ---------------------------------------------------------------------------
# batch state helpers
# ---------------------------------------------------------------------------

def _dir_has_entries(path: Any) -> bool:
    if not path:
        return False
    p = Path(str(path))
    try:
        if p.is_file():
            return True
        if not p.exists():
            return False
        return any(p.iterdir())
    except OSError:
        return True


def _case_summary(cases: List[Mapping[str, Any]]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "total": len(cases), "completed": 0, "running": 0, "pending": 0,
        "failed": 0, "timeout": 0, "blocked_existing_artifacts": 0,
        "cancelled": 0, "not_run": 0, "resumed": 0,
    }
    for c in cases:
        st = str(c.get("status") or "pending")
        if st in summary:
            summary[st] += 1
        elif st == "skipped_completed":
            summary["completed"] += 1
        if c.get("resumed") is True:
            summary["resumed"] += 1
    return summary


def _progress_counts(summary: Mapping[str, Any]) -> Dict[str, int]:
    total = int(summary.get("total") or 0)
    completed = int(summary.get("completed") or 0)
    running = int(summary.get("running") or 0)
    failed = (int(summary.get("failed") or 0) + int(summary.get("timeout") or 0)
              + int(summary.get("blocked_existing_artifacts") or 0))
    cancelled = int(summary.get("cancelled") or 0)
    not_run = int(summary.get("not_run") or 0)
    pending = max(0, total - completed - running - failed - cancelled - not_run) + not_run
    return {"total": total, "completed": completed, "running": running,
            "pending": pending, "failed": failed, "cancelled": cancelled}


def _state_case_summaries(cases: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for c in cases[:200]:
        item: Dict[str, Any] = {
            "case_index": c.get("case_index"),
            "case_id": c.get("case_id"),
            "status": c.get("status"),
            "success": bool(c.get("success")) if c.get("status") in (
                "completed", "failed", "timeout", "blocked_existing_artifacts", "cancelled") else False,
            "resumed": bool(c.get("resumed")),
        }
        for key in ("message", "not_run_reason", "error_code"):
            if c.get(key):
                item[key] = str(c.get(key))[:300]
        if c.get("elapsed_s") is not None:
            item["elapsed_s"] = c.get("elapsed_s")
        out.append(item)
    return out


def _save_state(state_path: Path, state: Dict[str, Any], *, ts: str) -> None:
    cases = state.get("cases") or []
    state["case_summary"] = _case_summary(cases)
    state["updated_at"] = ts
    _atomic_write_json(state_path, state)


def _initial_state_case(case: Mapping[str, Any], record: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "case_index": case.get("case_index"),
        "case_id": case.get("case_id"),
        "name": case.get("name"),
        "status": "pending",
        "success": None,
        "resumed": False,
        "elapsed_s": None,
        "started_at": None,
        "finished_at": None,
        "message": None,
        "output_dir": case.get("output_dir"),
        "yaml": dict(case.get("yaml") or {}),
        "mesh": dict(case.get("mesh") or {}),
        "expected_outputs": list(case.get("expected_outputs") or []),
        "fingerprint": _case_fingerprint(record, case),
        "budget": dict(case.get("budget") or {}),
    }


def _load_state(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        raise BatchResumeError(f"batch state is not readable JSON: {path} ({exc})",
                               code="resume_state_invalid") from exc
    if not isinstance(data, Mapping) or data.get("kind") != BATCH_STATE_KIND:
        raise BatchResumeError(f"not a cfdautopipe batch state file: {path}",
                               code="resume_state_invalid")
    return dict(data)


def _verify_completed_case(case: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate that a recorded completed case still has its bound marker/products."""
    try:
        from cfdautopipe.config import load_sim
        from cfdautopipe.service import solve as _solve

        cfg = load_sim(case.get("yaml", {}).get("path"))
        cfg.output_dir = str(case.get("output_dir"))
        mp = _solve.completion_marker_path(cfg)
        if not mp.is_file():
            return {"ok": False, "message": "completion marker missing: %s" % mp}
        cur_sha = _file_info(mp).get("sha256")
        if not cur_sha or cur_sha != case.get("marker_sha256"):
            return {"ok": False, "message": "completion marker SHA-256 differs from the recorded value"}
        if not _solve._marker_says_completed(cfg):
            return {"ok": False, "message": "completion marker invalid or listed products are missing"}
        return {"ok": True, "message": "completed (marker verified)"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"completed case could not be verified: {type(exc).__name__}: {exc}"}


def _apply_case_timeout_cap(cfg: Any, effective_budget: Mapping[str, Any],
                            case_budget: Mapping[str, Any]) -> Dict[str, Any]:
    """Cooperatively cap the existing solver stall_timeout_sec knob."""
    info: Dict[str, Any] = {"applied": False}
    per_case = case_budget.get("per_case_timeout_s")
    if per_case is None:
        per_case = effective_budget.get("per_case_timeout_s")
    info["per_case_timeout_s"] = per_case
    if per_case is None:
        return info
    try:
        solve_cfg = cfg.solve
        if solve_cfg is None:
            return info
        existing = solve_cfg.stall_timeout_sec
        if existing is None:
            return info
        capped = max(1, int(math.ceil(float(per_case))))
        if capped < int(existing):
            solve_cfg.stall_timeout_sec = capped
            info.update({"applied": True, "solver_stall_timeout_sec":
                         capped, "previous_stall_timeout_sec": int(existing)})
        else:
            info["solver_stall_timeout_sec"] = int(existing)
    except Exception as exc:  # noqa: BLE001
        info["warning"] = f"could not cap solver stall_timeout_sec: {type(exc).__name__}: {exc}"
    return info


def _summarize_state(state: Mapping[str, Any]) -> Dict[str, Any]:
    cases = state.get("cases") if isinstance(state.get("cases"), list) else []
    return {
        "batch_id": state.get("batch_id"),
        "status": state.get("status"),
        "ok": state.get("ok"),
        "case_total": state.get("case_total"),
        "case_summary": state.get("case_summary") or _case_summary(cases),
        "started_at": state.get("started_at"),
        "finished_at": state.get("finished_at"),
        "updated_at": state.get("updated_at"),
        "resume_count": state.get("resume_count"),
        "cases": [{
            "case_index": c.get("case_index"), "case_id": c.get("case_id"),
            "status": c.get("status"), "success": c.get("success"),
            "resumed": c.get("resumed"), "elapsed_s": c.get("elapsed_s"),
            "message": c.get("message"), "not_run_reason": c.get("not_run_reason"),
        } for c in cases if isinstance(c, Mapping)],
    }


def _default_execute() -> Callable[..., Any]:
    from cfdautopipe import service as _service
    return _service.execute


def _record_cases_fingerprint(record: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [_case_fingerprint(record, c) for c in (record.get("cases") or [])
            if isinstance(c, Mapping)]


# ---------------------------------------------------------------------------
# public entry: plan/validate or run a batch
# ---------------------------------------------------------------------------

def run_batch_record(record: Any, *, record_path: Any = None, state_path: Any = None,
                     execute: bool = False, approve: bool = False,
                     approved_by: Any = None, approval_ref: Any = None,
                     approval_file: Any = None, resume: bool = False,
                     budget_override: Any = None,
                     execute_fn: Optional[Callable[..., Any]] = None,
                     clock: Callable[[], float] = time.monotonic,
                     timestamp: Optional[Callable[[], str]] = None) -> Dict[str, Any]:
    """Validate (default) or execute/resume a batch record.

    ``execute=False`` is a pure offline dry-run/validation: no solver import,
    no subprocess, no state file.  ``execute=True`` requires explicit approval.
    """
    ts = timestamp or now_iso
    if isinstance(record, (str, os.PathLike)):
        record_path = Path(str(record)).expanduser().resolve()
        record = load_batch_record(record_path)
    else:
        if not isinstance(record, Mapping):
            raise BatchValidationError("batch record must be a mapping or record path",
                                       code="record_invalid")
        record = dict(record)
        if "record_sha256" in record:
            body = {k: v for k, v in record.items() if k != "record_sha256"}
            if sha256_canonical(body) != record.get("record_sha256"):
                raise BatchError("batch record integrity check failed (record_sha256 mismatch)",
                                 code="record_integrity_error")
    if record_path is not None:
        record_path = Path(str(record_path)).expanduser().resolve()
    if state_path is None and record_path is not None:
        state_path = default_state_path(record_path)
    state_path = Path(str(state_path)).expanduser().resolve() if state_path is not None else None

    if not execute:
        validation = verify_batch_record(record, check_outputs=True)
        state_summary = None
        if state_path is not None and state_path.is_file():
            try:
                state_summary = _summarize_state(_load_state(state_path))
            except Exception as exc:  # noqa: BLE001
                state_summary = {"read_error": f"{type(exc).__name__}: {exc}"}
        return {
            "ok": bool(validation["ok"]),
            "executed": False,
            "solver_started": False,
            "report_generated": False,
            "status": "validated" if validation["ok"] else "invalid",
            "batch_id": record.get("batch_id"),
            "record_path": str(record_path) if record_path else None,
            "state_path": str(state_path) if state_path else None,
            "record_sha256": record.get("record_sha256"),
            "plan_sha256": record.get("plan_sha256"),
            "case_total": record.get("case_total"),
            "budget": record.get("budget"),
            "approval": {
                "required": True, "approved": False,
                "note": "plan/validate only; execution requires --execute plus explicit approval",
            },
            "cases": [{
                "case_index": c.get("case_index"), "case_id": c.get("case_id"),
                "name": c.get("name"), "status": c.get("status") or "pending",
                "yaml": _jsonable(c.get("yaml")), "mesh": _jsonable(c.get("mesh")),
                "inputs": _jsonable(c.get("inputs")), "output_dir": c.get("output_dir"),
                "expected_outputs": _jsonable(c.get("expected_outputs") or []),
                "budget": _jsonable(c.get("budget") or {}),
                "blocked_reasons": _jsonable(c.get("blocking_questions") or []),
            } for c in (record.get("cases") or []) if isinstance(c, Mapping)],
            "blocked_cases": _jsonable(record.get("blocked_cases") or []),
            "validation": validation,
            "state_summary": state_summary,
        }

    # ---------------- execution path (approval first) --------------------
    if state_path is None:
        if record_path is None:
            raise BatchError(
                "execution requires a persisted batch record path (--out) or an explicit state_path",
                code="record_path_required")
        state_path = default_state_path(record_path)
    approval = resolve_approval(record, approve=approve, approved_by=approved_by,
                                approval_ref=approval_ref, approval_file=approval_file,
                                now=ts())
    validation = verify_batch_record(record, check_outputs=True)
    if not validation["ok"]:
        if resume:
            hash_codes = {"yaml_missing", "yaml_sha256_mismatch", "mesh_missing",
                          "mesh_sha256_mismatch", "inputs_sha256_mismatch",
                          "input_file_missing", "inputs_missing"}
            if any(e.get("code") in hash_codes for e in validation["errors"]):
                raise BatchResumeError(
                    "resume refused: batch input hashes differ from the immutable record",
                    code="hash_binding_mismatch", details=validation["errors"])
            raise BatchResumeError("resume refused: batch validation failed",
                                   code="resume_validation_failed", details=validation["errors"])
        raise BatchError(
            "batch validation failed; refusing execution (no case started)",
            code="validation_failed", details=validation["errors"])

    effective_budget = _tighten_budget(record.get("budget") or {}, budget_override)
    prior_state: Optional[Dict[str, Any]] = None
    if resume:
        if not state_path.is_file():
            raise BatchResumeError(
                f"resume refused: no prior batch state at {state_path}", code="resume_state_missing")
        prior_state = _load_state(state_path)
        if (prior_state.get("batch_id") != record.get("batch_id")
                or prior_state.get("record_sha256") != record.get("record_sha256")
                or prior_state.get("binding") != _record_binding(record)):
            raise BatchResumeError(
                "resume refused: batch record / plan / YAML / mesh / inputs binding differs from the recorded state",
                code="resume_binding_mismatch")
        prior_cases = prior_state.get("cases")
        expected_fps = _record_cases_fingerprint(record)
        if not isinstance(prior_cases, list) or len(prior_cases) != len(expected_fps) or any(
                not isinstance(sc, Mapping) or sc.get("fingerprint") != fp
                for sc, fp in zip(prior_cases, expected_fps)):
            raise BatchResumeError(
                "resume refused: per-case fingerprints in the recorded state do not match the batch record",
                code="resume_binding_mismatch")
    else:
        if state_path.exists():
            raise BatchError(
                f"prior batch state exists at {state_path}; pass --resume to continue it; refusing to overwrite",
                code="state_exists")
        existing = [c.get("case_id") for c in validation["cases"] if c.get("existing_artifacts")]
        if existing:
            raise BatchError(
                f"output directory already contains artifacts for case(s) {existing}; refusing to overwrite (use a new output_dir)",
                code="existing_artifacts", details={"cases": existing})

    # ---------------- ensure record is persisted for provenance ----------
    if record_path is not None and not record_path.exists():
        write_batch_record(record, record_path)

    t_start = clock()
    start_ts = ts()
    job_store = (Path(str(prior_state.get("job_store"))).expanduser()
                 if prior_state and prior_state.get("job_store")
                 else (default_job_store_path(record_path) if record_path is not None
                       else state_path.with_name(state_path.stem + ".jobs")))
    if prior_state is not None:
        state = dict(prior_state)
        cases_state: List[Dict[str, Any]] = [dict(c) for c in state.get("cases") or []]
        state["cases"] = cases_state
        state["resume_count"] = int(state.get("resume_count") or 0) + 1
        state["last_resumed_at"] = start_ts
        state["approval"] = approval
        state.setdefault("approval_history", [])
        state["approval_history"].append(approval)
        state["budget"] = effective_budget
        state.setdefault("budget_history", [])
        state["budget_history"].append(effective_budget)
        state["job_store"] = str(job_store)
        state["executed"] = True
        prev_elapsed = float(state.get("elapsed_s") or 0.0)
        # running/pending from a crashed prior invocation are handled in loop
    else:
        prev_elapsed = 0.0
        cases_state = [_initial_state_case(c, record) for c in (record.get("cases") or [])]
        state = {
            "kind": BATCH_STATE_KIND,
            "schema_version": BATCH_SCHEMA_VERSION,
            "batch_id": record.get("batch_id"),
            "record_path": str(record_path) if record_path else None,
            "record_sha256": record.get("record_sha256"),
            "plan_sha256": record.get("plan_sha256"),
            "binding": _record_binding(record),
            "created_at": start_ts,
            "started_at": start_ts,
            "finished_at": None,
            "updated_at": start_ts,
            "status": "running",
            "ok": False,
            "executed": True,
            "solver_started": None,
            "case_total": record.get("case_total"),
            "budget": effective_budget,
            "budget_history": [effective_budget],
            "approval": approval,
            "approval_history": [approval],
            "resume_count": 0,
            "job_store": str(job_store),
            "cases": cases_state,
            "limitations": [
                "single concurrency/sequential execution; per-case failures are isolated",
                "per_case_timeout_s caps solve.stall_timeout_sec and is checked after each case; an in-process solver call cannot be hard-killed",
                "existing artifacts are never overwritten; resume requires matching record/plan/YAML/mesh/inputs hashes",
            ],
        }
    state["status"] = "running"
    state["ok"] = False
    state["finished_at"] = None
    state["elapsed_s_this_run"] = 0.0
    _save_state(state_path, state, ts=ts())

    execute_fn = execute_fn or _default_execute()
    from cfdautopipe.errors import looks_like_license

    stop_reason: Optional[str] = None
    interrupted = False
    over_budget = False
    env_abort = False

    for entry in cases_state:
        idx = int(entry.get("case_index") or 0)
        if stop_reason is not None:
            if entry.get("status") in ("pending", "running", "not_run"):
                entry.update(status="not_run", success=False,
                             not_run_reason=stop_reason,
                             message=f"not run: {stop_reason}")
                entry["resumed"] = False
            continue
        max_cases = effective_budget.get("max_cases")
        if max_cases is not None and idx > int(max_cases):
            if entry.get("status") != "completed":
                entry.update(status="not_run", success=False, resumed=False,
                             not_run_reason="max_cases_budget",
                             message=f"not run: case_index {idx} exceeds budget.max_cases={max_cases}")
            continue
        if resume and entry.get("status") == "completed":
            check = _verify_completed_case(entry)
            if check["ok"]:
                entry["resumed"] = True
                entry["last_resumed_at"] = ts()
                continue
            entry.update(status="blocked_existing_artifacts", success=False, resumed=False,
                         error_code="completed_artifact_invalid",
                         message=check["message"], finished_at=ts())
            _save_state(state_path, state, ts=ts())
            continue
        out_dir = entry.get("output_dir")
        if _dir_has_entries(out_dir):
            # preserve previous artifacts; never re-run in place
            prev_status = entry.get("status")
            if prev_status in ("pending", "running", "failed", "timeout", "cancelled",
                               "blocked_existing_artifacts", "not_run") or resume:
                entry.update(status="blocked_existing_artifacts", success=False, resumed=False,
                             previous_status=prev_status,
                             error_code="existing_artifacts",
                             message=("existing artifacts in output_dir are preserved and not overwritten; "
                                      "use a new output_dir for a fresh attempt"),
                             finished_at=ts())
                _save_state(state_path, state, ts=ts())
                continue
        max_wall = effective_budget.get("max_total_wall_s")
        elapsed_batch = clock() - t_start
        if max_wall is not None and elapsed_batch >= float(max_wall):
            stop_reason = "wall_budget_exhausted"
            entry.update(status="not_run", success=False, resumed=False,
                         not_run_reason=stop_reason, message=f"not run: {stop_reason}")
            _save_state(state_path, state, ts=ts())
            continue

        # mark running + persist before the call
        entry.update(status="running", success=None, resumed=False,
                     started_at=ts(), finished_at=None, message=None,
                     error_code=None, not_run_reason=None, env_error=False,
                     budget_exceeded=False, within_budget=None)
        for stale in ("cancelled", "timeout", "errored", "diverged", "CL", "CD",
                      "converged", "iterations", "files", "marker_path",
                      "marker_sha256", "job_id", "snapshot_path", "exit_code"):
            entry.pop(stale, None)
        _save_state(state_path, state, ts=ts())

        case_t0 = clock()
        cfg = None
        rep: Dict[str, Any] = {}
        raised_timeout = False
        try:
            from cfdautopipe.config import load_sim
            from cfdautopipe import job_progress as _jp

            cfg = load_sim(entry["yaml"]["path"])
            cfg.output_dir = str(entry["output_dir"])
            timeout_info = _apply_case_timeout_cap(cfg, effective_budget, entry.get("budget") or {})
            entry["timeout_cap"] = timeout_info
            job_id = _jp.new_job_id("run")
            entry["job_id"] = job_id
            summary = _case_summary(cases_state)
            counts = _progress_counts(summary)
            cfg._batch_progress = {
                "study_id": record.get("batch_id"),
                "study_title": (record.get("source") or {}).get("title")
                or f"batch {record.get('batch_id')}",
                "job_id": job_id,
                "store_dir": str(job_store),
                "case_id": entry.get("case_id"),
                "case_label": entry.get("name") or entry.get("case_id"),
                "case_index": idx,
                "case_total": record.get("case_total"),
                "approval": approval,
                "on_case_failure": "continue",
                "budget_summary": {
                    "batch_budget": _jsonable(effective_budget),
                    "per_case_timeout_s": timeout_info.get("per_case_timeout_s"),
                    "solver_stall_timeout_sec": timeout_info.get("solver_stall_timeout_sec"),
                    "budget_is_convergence_target": False,
                },
                "study_progress": {**counts, "cases": _state_case_summaries(cases_state)},
            }
            # The batch-level approval gate above is not enough for the shared
            # service entry: mint a per-case run_approval record bound to the
            # effective config (including output_dir/budget overrides) so the
            # existing service.execute hash/scope check stays intact.
            from cfdautopipe import run_approval as _run_approval

            case_approval = _run_approval.create_approval(
                cfg, approved_by=str(approval.get("approved_by") or ""),
                source="cli", approval_ref=approval.get("approval_ref"))
            rep = execute_fn(cfg, auto_report=False, approval=case_approval)
            if not isinstance(rep, Mapping):
                rep = {"success": False, "errored": True,
                       "message": f"execute returned non-mapping {type(rep).__name__}", "files": []}
            rep = dict(rep)
        except KeyboardInterrupt:
            interrupted = True
            elapsed = round(max(0.0, clock() - case_t0), 3)
            entry.update(status="cancelled", success=False, cancelled=True, resumed=False,
                         elapsed_s=elapsed, finished_at=ts(),
                         message="cancelled by user (KeyboardInterrupt)",
                         error_code="cancelled")
            stop_reason = "cancelled"
            _save_state(state_path, state, ts=ts())
            break
        except TimeoutError as exc:
            elapsed = round(max(0.0, clock() - case_t0), 3)
            rep = {"success": False, "timeout": True, "errored": False,
                   "message": f"TimeoutError: {exc}", "files": []}
            raised_timeout = True
        except Exception as exc:  # noqa: BLE001
            elapsed = round(max(0.0, clock() - case_t0), 3)
            rep = {"success": False, "errored": True,
                   "message": f"{type(exc).__name__}: {exc}", "files": []}
        if not raised_timeout:
            elapsed = round(max(0.0, clock() - case_t0), 3)

        raw_success = rep.get("success") is True
        hard_failure = bool(rep.get("timeout") or rep.get("errored") or rep.get("diverged"))
        success = raw_success and not hard_failure
        if raw_success and hard_failure:
            # never turn a flagged result into a success
            success = False

        marker_path: Optional[str] = None
        marker_sha: Optional[str] = None
        marker_error: Optional[str] = None
        marker_ok = False
        if success and cfg is not None:
            try:
                from cfdautopipe.service import solve as _solve
                _solve.write_completion_marker(cfg, rep)
                if _solve._marker_says_completed(cfg):
                    marker_ok = True
                    mp = _solve.completion_marker_path(cfg)
                    marker_path = str(mp.resolve())
                    marker_sha = _file_info(marker_path).get("sha256")
                else:
                    marker_error = "completion marker written but validation failed (products missing?)"
            except Exception as exc:  # noqa: BLE001
                marker_error = f"{type(exc).__name__}: {exc}"
        elif success and cfg is None:
            marker_error = "no config object available to verify the completion marker"

        if success and not marker_ok:
            # fail-closed: a solve that claims success but cannot be certified
            # by a valid completion marker (products present) is NOT completed.
            success = False
            completion_failure = marker_error or "completion marker invalid or products missing"
        else:
            completion_failure = None

        if success:
            status = "completed"
        elif rep.get("timeout"):
            status = "timeout"
        else:
            status = "failed"
        pc_timeout = (entry.get("budget") or {}).get("per_case_timeout_s")
        if pc_timeout is None:
            pc_timeout = effective_budget.get("per_case_timeout_s")
        exceeded = pc_timeout is not None and elapsed > float(pc_timeout)
        message = str(rep.get("message") or ("ok" if success else "failed"))[:1000]
        if completion_failure:
            message = (message + " [completion not certified: " + completion_failure + "]")[:1200]
        if exceeded:
            message = (message + f" [per_case_timeout_s={pc_timeout} exceeded: elapsed={elapsed}s]")[:1200]
        entry.update({
            "status": status,
            "success": bool(success),
            "resumed": False,
            "elapsed_s": elapsed,
            "finished_at": ts(),
            "message": message,
            "timeout": bool(rep.get("timeout")),
            "errored": bool(rep.get("errored")),
            "diverged": bool(rep.get("diverged")),
            "within_budget": not exceeded,
            "budget_exceeded": bool(exceeded),
            "marker_path": marker_path,
            "marker_sha256": marker_sha,
            "marker_ok": bool(marker_ok),
            "files": [str(f) for f in (rep.get("files") or [])][:200] if isinstance(rep.get("files"), (list, tuple)) else [],
        })
        if completion_failure:
            entry["error_code"] = "completion_marker_invalid"
        if marker_error:
            entry["marker_error"] = marker_error[:500]
        for key in ("CL", "CD", "converged", "iterations"):
            if key in rep:
                entry[key] = rep.get(key)
        if rep.get("snapshot_path") is not None:
            entry["snapshot_path"] = str(rep.get("snapshot_path"))
        if not success and looks_like_license(entry.get("message")):
            entry["env_error"] = True
            stop_reason = "aborted_env_error"
            env_abort = True
        elif exceeded:
            over_budget = True
            stop_reason = "per_case_timeout_exceeded"
        _save_state(state_path, state, ts=ts())

    # any pending/running left (interrupt / env abort / budget stop) are not_run
    if stop_reason is not None:
        for entry in cases_state:
            if entry.get("status") in ("pending", "running"):
                entry.update(status="not_run", success=False, resumed=False,
                             not_run_reason=stop_reason,
                             message=f"not run: {stop_reason}")

    now_ts = ts()
    statuses = [str(e.get("status")) for e in cases_state]
    has_failure = any(s in _CASE_FAILURE_STATUSES for s in statuses)
    has_completed = any(s == "completed" for s in statuses)
    has_not_run = any(s == "not_run" for s in statuses)
    if interrupted or stop_reason == "cancelled":
        final_status = "cancelled"
    elif env_abort or any(e.get("env_error") for e in cases_state):
        final_status = "aborted_env_error"
    elif has_not_run:
        reasons = {e.get("not_run_reason") for e in cases_state if e.get("status") == "not_run"}
        if stop_reason in ("wall_budget_exhausted", "per_case_timeout_exceeded", "max_cases_budget") \
                or reasons <= set(_NOT_RUN_REASONS) - {"aborted_env_error", "cancelled", "not_scheduled"}:
            final_status = "budget_exhausted"
        else:
            final_status = "incomplete"
    elif has_failure and has_completed:
        final_status = "completed_with_failures"
    elif has_failure:
        final_status = "failed"
    elif statuses and all(s == "completed" for s in statuses):
        final_status = "completed"
    else:
        final_status = "incomplete"

    elapsed_this = round(max(0.0, clock() - t_start), 3)
    state.update({
        "status": final_status,
        "ok": final_status == "completed",
        "finished_at": now_ts,
        "updated_at": now_ts,
        "stop_reason": stop_reason,
        "env_abort": bool(env_abort),
        "interrupted": bool(interrupted),
        "over_budget": bool(over_budget),
        "elapsed_s": round(prev_elapsed + elapsed_this, 3),
        "elapsed_s_this_run": elapsed_this,
        "job_store": str(job_store),
    })
    _save_state(state_path, state, ts=now_ts)
    return state


__all__ = [
    "BATCH_SCHEMA_VERSION", "BATCH_RECORD_KIND", "BATCH_STATE_KIND",
    "BatchError", "BatchValidationError", "BatchApprovalError", "BatchResumeError",
    "normalize_budget", "normalize_case_budget", "build_batch_record",
    "is_batch_record_file", "write_batch_record", "load_batch_record",
    "default_state_path", "default_job_store_path", "verify_batch_record",
    "resolve_approval", "run_batch_record",
]
