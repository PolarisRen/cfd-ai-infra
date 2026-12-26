"""Per-run consent records for generic CFD execution (offline, verifiable).

A record is a *caller-declared* approval statement bound to one concrete case:
the YAML bytes, the canonical effective config (including CLI/MCP overrides),
the case name and the effective budget (iterations / stall & mesh timeouts).
It is NOT an SSO login, certificate or cryptographic signature: ``approved_by``
is an identity string supplied by the caller.  What this module can prove is
integrity and binding:

* ``record_sha256`` is the SHA-256 of the canonical JSON of the record itself
  (all fields except ``record_sha256``) - edit one character and it fails;
* an approval file keeps its own SHA-256 in the recorded result, and the file's
  embedded ``record_sha256`` is checked before the file is accepted;
* the scope is recomputed from the current live config at execution time; a
  changed YAML, override, budget or output directory is rejected.

Design rule: this module never reads YAML.  Callers pass an already loaded
``SimulationConfig`` (``config.load_and_validate`` / ``load_sim`` is the one
normalization entry).  Without a record, real execution must fail closed with
``status == "approval_required"`` (no solver launch and no run registration);
the legacy unapproved-run path is intentionally gone.  ``resolve_args`` still
returns ``None`` when no approval options were supplied so callers can tell
"not supplied" apart from "invalid" - ``None`` is never consent.  No user
approval is ever invented here.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

SCHEMA_VERSION = "cfdautopipe.run_approval.v1"
POLICY_VERSION = "run-consent-v1"
ALLOWED_SOURCES = ("cli", "mcp", "user_conversation")
_APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


class ApprovalError(Exception):
    """Structured refusal for a missing/invalid/mismatched approval record."""

    def __init__(self, message: str, code: str = "approval_error",
                 details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = str(message)
        self.details = details

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": False, "code": self.code, "message": self.message,
                "details": self.details}


APPROVAL_REQUIRED_MESSAGE = (
    "run not started: explicit per-run user approval is required for real "
    "simulation execution. Show the case, budget and stop conditions to the "
    "user; after confirmation pass approve=True/--approve with approved_by, "
    "or a verified approval_file/--approval-file. Read-only dry-run/planning "
    "needs no approval."
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    """Local timezone-aware ISO-8601 timestamp (seconds precision)."""
    return _utc_now().astimezone().isoformat(timespec="seconds")


def _new_approval_id() -> str:
    return "apr_" + _utc_now().strftime("%Y%m%dT%H%M%SZ") + "_" + secrets.token_hex(4)


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False,
                      default=str).encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: str | Path) -> str:
    """SHA-256 of a file's raw bytes (raises OSError when unreadable)."""
    return _sha256_bytes(Path(path).read_bytes())


def _record_hash(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return _sha256_bytes(_canonical_json_bytes(body))


def _normalize_sha(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    return text or None


def _safe_name(value: Any, fallback: str = "run") -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "").strip())
    return text[:80] or fallback


def _validate_approved_at(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApprovalError("approved_at must be a timezone-aware ISO-8601 timestamp",
                            "missing_approved_at")
    text = value.strip()
    if len(text) > 80:
        raise ApprovalError("approved_at is too long", "invalid_approved_at")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ApprovalError(f"approved_at is not a valid ISO-8601 timestamp: {text!r}",
                            "invalid_approved_at") from exc
    if parsed.tzinfo is None:
        raise ApprovalError("approved_at must include a timezone offset (e.g. +08:00 or Z)",
                            "invalid_approved_at")
    return text


def _clean_identity(value: Any) -> str:
    text = str(value or "").strip() if isinstance(value, str) else ""
    if not text:
        raise ApprovalError("approved_by is required (non-empty identity string)",
                            "missing_approved_by")
    if len(text) > 120 or any(ch in text for ch in "\r\n\t"):
        raise ApprovalError("approved_by must be <=120 characters and single-line",
                            "invalid_approved_by")
    return text


def _clean_ref(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > 200 or any(ch in text for ch in "\r\n"):
        raise ApprovalError("approval_ref must be <=200 characters and single-line",
                            "invalid_approval_ref")
    return text


def build_run_scope(cfg: Any, *, timeout_s: Optional[float] = None,
                    budget: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Build the hash/budget scope bound by an approval for ``cfg``.

    Uses the typed config directly (direct attribute access for the locked
    fields) and the single config serializer ``config.to_plain_dict`` for the
    effective-config hash.  The caller must already have applied any CLI/MCP
    overrides to ``cfg`` (e.g. MCP reference_length/max_iterations/output_dir).
    """
    from cfdautopipe.config import to_plain_dict

    yaml_path = getattr(cfg, "_source_yaml_path", None)
    yaml_abs: Optional[str] = None
    yaml_sha: Optional[str] = None
    if isinstance(yaml_path, (str, os.PathLike)) and str(yaml_path).strip():
        try:
            p = Path(yaml_path).resolve()
            yaml_abs = str(p)
            if p.is_file():
                yaml_sha = file_sha256(p)
        except OSError:
            yaml_sha = None
    config_sha = _sha256_bytes(_canonical_json_bytes(to_plain_dict(cfg)))
    budget_scope: Dict[str, Any] = {
        "max_iterations": cfg.solve.max_iterations,
        "stall_timeout_sec": cfg.solve.stall_timeout_sec,
        "mesh_stage_timeout_sec": cfg.mesh.stage_timeout_sec,
    }
    if timeout_s is not None:
        budget_scope["timeout_s"] = float(timeout_s)
    if isinstance(budget, Mapping):
        for key, value in budget.items():
            key_s = str(key)
            if key_s and key_s not in budget_scope:
                budget_scope[key_s] = value
    return {
        "case_name": str(cfg.name),
        "dimension": str(cfg.dimension),
        "solver": {
            "fluid_model": str(cfg.fluid.model),
            "time": str(cfg.fluid.time),
            "viscosity_model": str(cfg.fluid.viscosity_model),
        },
        "output_dir": str(cfg.output_dir),
        "yaml_path": yaml_abs,
        "yaml_sha256": yaml_sha,
        "config_sha256": config_sha,
        "budget": budget_scope,
    }


def create_approval(cfg: Any, *, approved_by: str, source: str = "cli",
                    approved_at: Optional[str] = None,
                    approval_ref: Optional[str] = None,
                    approval_id: Optional[str] = None,
                    timeout_s: Optional[float] = None,
                    budget: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Create and hash a fresh per-run approval record for ``cfg``.

    ``approved_at`` defaults to the current local timezone time; if supplied it
    must be timezone-aware.  ``approved_by`` is caller-declared identity, not an
    authenticated principal.  The returned record carries ``record_sha256``.
    """
    if not isinstance(source, str) or source not in ALLOWED_SOURCES:
        raise ApprovalError(
            f"source must be one of {list(ALLOWED_SOURCES)}", "invalid_source")
    by = _clean_identity(approved_by)
    at = _validate_approved_at(approved_at if approved_at is not None else now_iso())
    ref = _clean_ref(approval_ref)
    if approval_id is None:
        aid = _new_approval_id()
    else:
        aid = str(approval_id).strip()
        if not _APPROVAL_ID_RE.match(aid):
            raise ApprovalError("approval_id has an invalid format", "invalid_approval_id")
    record: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "approval_id": aid,
        "approved_by": by,
        "approved_at": at,
        "approval_ref": ref,
        "source": source,
        "recorded_at": now_iso(),
        "scope": build_run_scope(cfg, timeout_s=timeout_s, budget=budget),
    }
    record["record_sha256"] = _record_hash(record)
    return record


def _compare_scope(record_scope: Mapping[str, Any], cfg: Any, *,
                   timeout_s: Optional[float] = None) -> None:
    current = build_run_scope(cfg, timeout_s=timeout_s)
    if not isinstance(record_scope, Mapping):
        raise ApprovalError("approval scope is missing", "scope_incomplete")
    if str(record_scope.get("case_name") or "") != str(current["case_name"]):
        raise ApprovalError(
            "approval scope case_name does not match the current case "
            f"({record_scope.get('case_name')!r} != {current['case_name']!r})",
            "case_name_mismatch")
    rec_yaml = _normalize_sha(record_scope.get("yaml_sha256"))
    cur_yaml = current.get("yaml_sha256")
    if cur_yaml is None and rec_yaml is not None:
        raise ApprovalError(
            "cannot verify the YAML binding: current config has no readable YAML source",
            "yaml_unavailable")
    if cur_yaml is not None and rec_yaml != cur_yaml:
        raise ApprovalError(
            "approval scope YAML SHA-256 does not match the current YAML file",
            "yaml_hash_mismatch",
            {"approved": rec_yaml, "current": cur_yaml})
    rec_cfg = _normalize_sha(record_scope.get("config_sha256"))
    if rec_cfg != current["config_sha256"]:
        raise ApprovalError(
            "approval scope effective-config SHA-256 does not match the current config "
            "(check case/overrides/budget/output_dir)",
            "config_hash_mismatch",
            {"approved": rec_cfg, "current": current["config_sha256"]})
    if str(record_scope.get("output_dir", "")) != current["output_dir"]:
        raise ApprovalError(
            "approval scope output_dir does not match the current config",
            "output_dir_mismatch")
    rec_budget = record_scope.get("budget")
    if not isinstance(rec_budget, Mapping) or "max_iterations" not in rec_budget:
        raise ApprovalError("approval scope budget is missing or incomplete",
                            "scope_incomplete")
    cur_budget = current["budget"]
    for key in ("max_iterations", "stall_timeout_sec", "mesh_stage_timeout_sec"):
        if key not in rec_budget or rec_budget.get(key) != cur_budget.get(key):
            raise ApprovalError(
                f"approval scope budget.{key} does not match the current config "
                f"({rec_budget.get(key)!r} != {cur_budget.get(key)!r})",
                "budget_mismatch")
    if timeout_s is not None:
        if "timeout_s" not in rec_budget:
            raise ApprovalError(
                "approval scope has no timeout_s budget but this call passes a timeout",
                "budget_mismatch")
        try:
            approved_timeout = float(rec_budget.get("timeout_s"))
        except (TypeError, ValueError) as exc:
            raise ApprovalError("approval scope timeout_s is not numeric",
                                "budget_mismatch") from exc
        if abs(approved_timeout - float(timeout_s)) > 1e-9:
            raise ApprovalError(
                f"approval scope budget.timeout_s does not match ({approved_timeout} != {timeout_s})",
                "budget_mismatch")


def verify_approval_record(record: Any, cfg: Any = None, *,
                           timeout_s: Optional[float] = None) -> Dict[str, Any]:
    """Verify record self-hash and (when ``cfg`` is given) live scope binding.

    Returns a deep copy of the record on success; raises :class:`ApprovalError`
    with a stable ``code`` otherwise.
    """
    if not isinstance(record, Mapping):
        raise ApprovalError("approval record must be a JSON object", "invalid_record")
    rec = copy.deepcopy(dict(record))
    if rec.get("schema_version") != SCHEMA_VERSION:
        raise ApprovalError(
            f"unsupported approval schema_version: {rec.get('schema_version')!r}",
            "schema_version_mismatch")
    if rec.get("policy_version") != POLICY_VERSION:
        raise ApprovalError(
            f"approval policy_version mismatch: {rec.get('policy_version')!r} != {POLICY_VERSION!r}",
            "policy_version_mismatch")
    aid = rec.get("approval_id")
    if not isinstance(aid, str) or not _APPROVAL_ID_RE.match(aid):
        raise ApprovalError("approval_id is missing or invalid", "invalid_approval_id")
    try:
        _clean_identity(rec.get("approved_by"))
        _validate_approved_at(rec.get("approved_at"))
    except ApprovalError:
        raise
    if rec.get("source") not in ALLOWED_SOURCES:
        raise ApprovalError(
            f"approval source must be one of {list(ALLOWED_SOURCES)}", "invalid_source")
    if not isinstance(rec.get("scope"), Mapping):
        raise ApprovalError("approval scope must be an object", "scope_incomplete")
    stored_hash = _normalize_sha(rec.get("record_sha256"))
    if stored_hash is None or not _HEX64_RE.match(stored_hash):
        raise ApprovalError("approval record_sha256 is missing or invalid",
                            "missing_record_hash")
    computed = _record_hash(rec)
    if computed != stored_hash:
        raise ApprovalError(
            "approval record_sha256 does not match the record content (tampered or corrupted)",
            "record_hash_mismatch",
            {"stored": stored_hash, "computed": computed})
    if cfg is not None:
        _compare_scope(rec["scope"], cfg, timeout_s=timeout_s)
    return rec


def load_approval_file(path: str | Path, cfg: Any = None, *,
                       timeout_s: Optional[float] = None) -> Dict[str, Any]:
    """Read + verify a complete approval file and return the stored record.

    The file must be a complete record with ``record_sha256``; its embedded
    hash is verified before the file is accepted.  The returned record records
    the file path and file SHA-256 (``approval_file``/``approval_file_sha256``)
    and has its own recomputed ``record_sha256`` covering those provenance
    fields.  Scope binding against ``cfg`` is verified when ``cfg`` is given.
    """
    if path is None or not str(path).strip():
        raise ApprovalError("approval file path is required", "approval_file_missing")
    p = Path(str(path)).expanduser()
    if not p.is_file():
        raise ApprovalError(f"approval file not found: {p}", "approval_file_missing")
    try:
        raw = p.read_bytes()
        fsha = _sha256_bytes(raw)
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ApprovalError(f"approval file is unreadable or not valid JSON: {exc}",
                            "approval_file_invalid") from exc
    if not isinstance(data, dict):
        raise ApprovalError("approval file must contain a JSON object",
                            "approval_file_invalid")
    if data.get("approved") is False:
        raise ApprovalError("approval file explicitly says approved=false",
                            "approval_file_not_approved")
    # First verify the embedded hash on the file body itself.
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ApprovalError(
            f"approval file schema_version mismatch: {data.get('schema_version')!r}",
            "schema_version_mismatch")
    if data.get("policy_version") != POLICY_VERSION:
        raise ApprovalError(
            f"approval file policy_version mismatch: {data.get('policy_version')!r}",
            "policy_version_mismatch")
    embedded = _normalize_sha(data.get("record_sha256"))
    if embedded is None or not _HEX64_RE.match(embedded):
        raise ApprovalError("approval file has no valid record_sha256",
                            "missing_record_hash")
    computed = _record_hash(data)
    if computed != embedded:
        raise ApprovalError(
            "approval file record_sha256 does not match its content (tampered or edited)",
            "record_hash_mismatch",
            {"stored": embedded, "computed": computed})
    record = {k: copy.deepcopy(v) for k, v in data.items() if k != "record_sha256"}
    record["recorded_via"] = "approval_file"
    record["approval_file"] = str(p.resolve())
    record["approval_file_sha256"] = fsha
    record["source_record_sha256"] = embedded
    record["record_sha256"] = _record_hash(record)
    return verify_approval_record(record, cfg, timeout_s=timeout_s)


def verify_approval_file(path: str | Path, cfg: Any = None, *,
                         timeout_s: Optional[float] = None) -> Dict[str, Any]:
    """Convenience: load, verify record-hash/file-hash/scope of an approval file."""
    rec = load_approval_file(path, cfg, timeout_s=timeout_s)
    # The file may have changed between the read and now; check again.
    p = Path(str(path))
    actual = file_sha256(p)
    if actual != rec.get("approval_file_sha256"):
        raise ApprovalError("approval file changed after it was read",
                            "approval_file_hash_mismatch",
                            {"expected": rec.get("approval_file_sha256"), "actual": actual})
    return rec


def write_approval_file(record: Mapping[str, Any], path: str | Path, *,
                        overwrite: bool = False) -> Dict[str, Any]:
    """Write a complete, verified approval record as JSON.

    Refuses to overwrite an existing file unless ``overwrite=True``.  Returns
    path, bytes and both the record and file SHA-256.
    """
    verified = verify_approval_record(record)
    p = Path(str(path)).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(verified, ensure_ascii=False, indent=2) + "\n"
    if p.exists() and not overwrite:
        raise ApprovalError(f"approval file already exists (refusing to overwrite): {p}",
                            "approval_file_exists")
    if overwrite:
        tmp = p.with_name(p.name + f".tmp-{secrets.token_hex(4)}")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, p)
    else:
        with p.open("x", encoding="utf-8") as fh:
            fh.write(text)
    raw = p.read_bytes()
    return {"path": str(p.resolve()), "bytes": len(raw),
            "file_sha256": _sha256_bytes(raw),
            "record_sha256": verified["record_sha256"],
            "approval_id": verified["approval_id"]}


def write_approval_artifact(record: Mapping[str, Any], cfg: Any) -> str:
    """Persist the verified record beside the run output as
    ``<output_dir>/<name>.<approval_id>.approval.json`` (idempotent, no clobber
    of a different record under the same path)."""
    verified = verify_approval_record(record)
    out = Path(str(cfg.output_dir))
    out.mkdir(parents=True, exist_ok=True)
    fname = (f"{_safe_name(cfg.name)}.{verified['approval_id']}.approval.json")
    target = out / fname
    text = json.dumps(verified, ensure_ascii=False, indent=2) + "\n"
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ApprovalError(f"existing approval artifact is unreadable: {target}",
                                "approval_artifact_conflict") from exc
        if isinstance(existing, Mapping) and existing.get("record_sha256") == verified["record_sha256"]:
            return str(target.resolve())
        raise ApprovalError(
            f"an approval artifact with different content already exists: {target}",
            "approval_artifact_conflict")
    tmp = target.with_name(target.name + f".tmp-{secrets.token_hex(4)}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return str(target.resolve())


def approval_summary(record: Optional[Mapping[str, Any]] = None, *,
                     artifact_path: Optional[str] = None) -> Dict[str, Any]:
    """Compact result/progress-facing summary; never invents an approval."""
    if record is None:
        return {
            "status": "unrecorded",
            "required": False,
            "recorded": False,
            "approval_id": None,
            "approved_by": None,
            "approved_at": None,
            "approval_ref": None,
            "source": None,
            "policy_version": POLICY_VERSION,
            "record_sha256": None,
            "artifact_path": None,
            "message": ("no per-run approval record was supplied; this run does not claim "
                        "user approval"),
        }
    rec = dict(record)
    summary = {
        "status": "recorded",
        "required": True,
        "recorded": True,
        "approval_id": rec.get("approval_id"),
        "approved_by": rec.get("approved_by"),
        "approved_at": rec.get("approved_at"),
        "approval_ref": rec.get("approval_ref"),
        "source": rec.get("source"),
        "policy_version": rec.get("policy_version"),
        "schema_version": rec.get("schema_version"),
        "record_sha256": rec.get("record_sha256"),
        "scope": copy.deepcopy(rec.get("scope")),
        "artifact_path": artifact_path,
        "note": ("caller-declared approval identity bound to case/YAML/config/budget; "
                 "record hash + scope were verified; not SSO/cryptographic signing"),
    }
    if rec.get("approval_file"):
        summary["approval_file"] = rec.get("approval_file")
        summary["approval_file_sha256"] = rec.get("approval_file_sha256")
        summary["recorded_via"] = rec.get("recorded_via")
    return summary


def rejection_summary(exc: ApprovalError) -> Dict[str, Any]:
    return {"status": "rejected", "required": True, "recorded": False,
            "code": exc.code, "message": exc.message}


def required_summary(message: Optional[str] = None, *,
                     code: str = "approval_required") -> Dict[str, Any]:
    """Summary for a refusal where no approval record was supplied."""
    text = str(message or APPROVAL_REQUIRED_MESSAGE)
    return {
        "status": "required",
        "required": True,
        "recorded": False,
        "approval_id": None,
        "approved_by": None,
        "approved_at": None,
        "approval_ref": None,
        "record_sha256": None,
        "code": code,
        "message": text,
    }


def resolve_args(cfg: Any, *, approve: bool = False, approved_by: Any = None,
                 approval_ref: Any = None, approval_file: Any = None,
                 source: str = "cli", timeout_s: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Shared CLI/MCP argument resolution.

    * ``approval_file`` alone -> load/verify complete approval file (bound to cfg)
    * ``approve=True`` + ``approved_by`` -> create a fresh record (clock now)
    * no approval options -> ``None`` (not supplied; real execution callers
      must fail closed with ``approval_required``, never treat it as consent)
    * invalid combinations raise :class:`ApprovalError` (no record is created)
    """
    file_arg = str(approval_file).strip() if approval_file is not None else ""
    if file_arg:
        if approve or approved_by or approval_ref:
            raise ApprovalError(
                "--approval-file cannot be combined with --approve/--approved-by/--approval-ref",
                "approval_args_conflict")
        return load_approval_file(file_arg, cfg, timeout_s=timeout_s)
    if approved_by and not approve:
        raise ApprovalError("approved_by requires explicit approve/--approve",
                            "approval_not_declared")
    if approve:
        if not approved_by:
            raise ApprovalError("approve/--approve requires approved_by/--approved-by NAME",
                                "missing_approved_by")
        return create_approval(cfg, approved_by=str(approved_by), source=source,
                               approval_ref=approval_ref, timeout_s=timeout_s)
    if approval_ref:
        raise ApprovalError("approval_ref requires explicit approve/--approve",
                            "approval_not_declared")
    return None
