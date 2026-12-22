"""Lightweight local case library: unified case index + project intake helper.

This module is deliberately solver-free: importing a case only copies/hashes
user-supplied input files into ``projects/<id>/input/`` and registers metadata
in ``projects/<id>/project.yaml`` and ``cases/catalog.yaml``.  It never starts
Fluent/Prime, never runs a case, never writes under ``data/`` and never touches
``knowledge/``.

Public entry points:
    import_case(source_path, case_id, ...)  -> dict summary
    validate_library(root=None)             -> dict {ok, errors, ...}

CLI (no installation step needed; both are equivalent):
    python scripts/import_case.py <source> --case-id <id> [--dry-run] ...
    python -m cfdautopipe.case_library import <source> --case-id <id> ...
    python -m cfdautopipe.case_library validate
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_RELPATH = Path("cases") / "catalog.yaml"
TEMPLATE_DIR = REPO_ROOT / "templates" / "case_project"

PROJECT_SCHEMA_ID = "cfdautopipe.cases.project.v1"
CATALOG_SCHEMA_ID = "cfdautopipe.cases.catalog.v1"

STATUS_ENUM = ("draft", "in_progress", "diagnostic_only", "verified", "reference")
STATUS_LABELS = {
    "draft": "草稿（待导入/未开始）",
    "in_progress": "进行中（未验收）",
    "diagnostic_only": "仅诊断（未验收）",
    "verified": "已验收",
    "reference": "外部基准",
}
#: status -> the only allowed validation.evidence_level value
EVIDENCE_FOR_STATUS = {
    "draft": "unassessed",
    "in_progress": "unassessed",
    "diagnostic_only": "diagnostic_only",
    "verified": "internal_verified",
    "reference": "external_reference",
}
EVIDENCE_LEVELS = tuple(dict.fromkeys(EVIDENCE_FOR_STATUS.values()))
#: import_case may create cases as draft or mark an unfinished case in_progress.
#: It must never mint diagnostic_only / verified / reference.
IMPORTABLE_STATUSES = ("draft", "in_progress")
GAP_ASSESSMENTS = ("not_started", "in_review", "supported", "blocked", "unsupported")
CAPABILITY_BOOL_KEYS = ("moving_body", "dynamic_mesh", "added_mass", "six_dof", "udf")

CATALOG_REQUIRED_FIELDS = (
    "id", "title", "status", "status_label", "category", "tags",
    "physics", "geometry", "mesh", "solver", "result_summary",
    "entry_yaml", "knowledge_card", "project_dir", "importable", "updated",
)
PROJECT_REQUIRED_FIELDS = (
    "schema", "id", "title", "status", "category", "tags", "summary",
    "owner", "source", "license", "physics", "geometry", "mesh",
    "input_files", "goal", "intake", "validation", "next_step",
    "created", "updated",
)
INTAKE_REQUIRED_FIELDS = (
    "question", "quantity_of_interest", "reference_case", "constraints",
)
VALIDATION_REQUIRED_FIELDS = (
    "target_quantity", "reference", "doi", "expected", "acceptance",
    "tolerance", "evidence_level", "budget", "approval", "capabilities",
    "next_step",
)
BUDGET_REQUIRED_FIELDS = ("max_iterations", "wall_time_min", "compute_note")
APPROVAL_REQUIRED_FIELDS = (
    "required", "granted", "approved_by", "approved_at", "note",
)
CAPABILITY_REQUIRED_FIELDS = CAPABILITY_BOOL_KEYS + ("gap_assessment", "gap_notes")

DEFAULT_SUMMARY = ""
DEFAULT_NEXT_STEP = (
    "补齐 intake/validation（目标量、参考、验收口径）并做只读 preflight 与 "
    "capability gap 评估；任何真实 meshing/solve 前必须取得用户明确批准。"
)
DEFAULT_GAP_NOTE = (
    "先做 capability gap 评估；不得写一次性求解脚本绕过通用链路；"
    "真实运行前需用户批准。"
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CaseLibraryError(Exception):
    """User-facing refusal (bad metadata, conflict, missing source)."""


# ---------------------------------------------------------------------------
# small file / YAML helpers
# ---------------------------------------------------------------------------

def _resolve_root(root: str | os.PathLike[str] | None) -> Path:
    return (Path(root) if root is not None else REPO_ROOT).expanduser().resolve()


def _today_iso() -> str:
    return date.today().isoformat()


def _check_date(value: Any, field: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        errors.append(f"{field} must be a YYYY-MM-DD string")
        return
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append(f"{field} is not a valid calendar date: {value!r}")


def _is_filled_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_str_or_none(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _rel_path_error(value: str) -> str | None:
    """Return why *value* is not a safe repo-relative POSIX path, or None."""
    if not value or value != value.strip():
        return "must be a non-empty relative path without surrounding whitespace"
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return "must be a repo-relative POSIX path (no drive, no backslash, no leading /)"
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "must not contain empty, '.' or '..' path segments"
    return None


def sha256_file(path: str | os.PathLike[str]) -> str:
    """Stream a file and return its lowercase SHA-256 hex digest."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_yaml(path: Path, *, what: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CaseLibraryError(f"cannot read {what} {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CaseLibraryError(f"{what} is not valid YAML: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CaseLibraryError(f"{what} must be a YAML mapping: {path}")
    return data


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(
        data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=100,
    )


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _normalize_tags(tags: Iterable[str] | str | None) -> list[str] | None:
    if tags is None:
        return None
    raw_items = [tags] if isinstance(tags, str) else list(tags)
    out: list[str] = []
    for item in raw_items:
        for part in re.split(r"[,，]", str(item)):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


# ---------------------------------------------------------------------------
# default document builders (shared by CLI + tests + manual template)
# ---------------------------------------------------------------------------

def default_intake() -> dict[str, Any]:
    return {
        "question": "",
        "quantity_of_interest": "",
        "reference_case": "",
        "constraints": [],
        # Optional audit block for originals that stay outside input/ (read-only).
        "original_location": "",
        "inventory": [],
    }


def default_capabilities() -> dict[str, Any]:
    return {
        "moving_body": False,
        "dynamic_mesh": False,
        "added_mass": False,
        "six_dof": False,
        "udf": False,
        "gap_assessment": "not_started",
        "gap_notes": "",
    }


def default_validation(status: str = "draft", next_step: str = DEFAULT_NEXT_STEP) -> dict[str, Any]:
    return {
        "target_quantity": "",
        "reference": "",
        "doi": "",
        "expected": None,
        "acceptance": "",
        "tolerance": None,
        "evidence_level": EVIDENCE_FOR_STATUS.get(status, "unassessed"),
        "budget": {
            "max_iterations": None,
            "wall_time_min": None,
            "compute_note": "",
        },
        "approval": {
            "required": True,
            "granted": False,
            "approved_by": "",
            "approved_at": None,
            "note": "",
        },
        "capabilities": default_capabilities(),
        "next_step": next_step,
    }


def new_project_document(
    case_id: str,
    *,
    title: str | None = None,
    status: str = "draft",
    category: str | None = None,
    tags: Sequence[str] | None = None,
    source: str | None = None,
    license: str | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    """Return a schema-valid project.yaml mapping for a new project."""
    day = today or _today_iso()
    return {
        "schema": PROJECT_SCHEMA_ID,
        "id": case_id,
        "title": (title or case_id),
        "status": status,
        "category": (category or "user_import"),
        "tags": list(tags or []),
        "summary": DEFAULT_SUMMARY,
        "owner": "",
        "source": (source or "user_supplied"),
        "license": (license or "unknown"),
        "physics": "",
        "geometry": "",
        "mesh": "",
        "input_files": [],
        "goal": "",
        "intake": default_intake(),
        "validation": default_validation(status),
        "next_step": DEFAULT_NEXT_STEP,
        "created": day,
        "updated": day,
    }


# ---------------------------------------------------------------------------
# validation (pure functions; no I/O)
# ---------------------------------------------------------------------------

def _validate_case_id(case_id: Any) -> str | None:
    if not isinstance(case_id, str) or not _ID_RE.match(case_id):
        return (
            "case_id must match ^[a-z0-9][a-z0-9_-]{0,63}$ "
            "(lowercase ASCII letters/digits, '-' or '_', starts with letter/digit)"
        )
    return None


def validate_catalog_entry(entry: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["catalog entry must be a mapping"]
    for field in CATALOG_REQUIRED_FIELDS:
        if field not in entry:
            errors.append(f"missing field: {field}")
    cid = entry.get("id")
    id_err = _validate_case_id(cid)
    if id_err:
        errors.append(id_err)
    for field in ("title", "category", "physics", "geometry", "mesh", "solver", "result_summary"):
        if field in entry and not _is_filled_str(entry.get(field)):
            errors.append(f"{field} must be a non-empty string")
    status = entry.get("status")
    if status not in STATUS_ENUM:
        errors.append(f"status must be one of {list(STATUS_ENUM)}, got {status!r}")
    elif entry.get("status_label") != STATUS_LABELS[status]:
        errors.append(
            f"status_label must be {STATUS_LABELS[status]!r} for status {status!r}"
        )
    tags = entry.get("tags")
    if not isinstance(tags, list) or any(not _is_filled_str(t) for t in tags):
        errors.append("tags must be a list of non-empty strings")
    for field in ("entry_yaml", "knowledge_card", "project_dir"):
        value = entry.get(field)
        if value is None:
            continue
        if not isinstance(value, str):
            errors.append(f"{field} must be a string or null")
            continue
        rel_err = _rel_path_error(value)
        if rel_err:
            errors.append(f"{field} {rel_err}")
    if not isinstance(entry.get("importable"), bool):
        errors.append("importable must be a boolean")
    if entry.get("importable") is True and not isinstance(entry.get("project_dir"), str):
        errors.append("importable=true requires project_dir")
    if "updated" in entry:
        _check_date(entry.get("updated"), "updated", errors)
    return errors


def validate_catalog_data(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["catalog must be a mapping"]
    if data.get("schema") != CATALOG_SCHEMA_ID:
        errors.append(f"schema must be {CATALOG_SCHEMA_ID!r}")
    if "updated" in data:
        _check_date(data.get("updated"), "updated", errors)
    else:
        errors.append("missing field: updated")
    if list(data.get("status_enum") or []) != list(STATUS_ENUM):
        errors.append(f"status_enum must be {list(STATUS_ENUM)}")
    labels = data.get("status_labels")
    if not isinstance(labels, dict) or any(
        labels.get(key) != value for key, value in STATUS_LABELS.items()
    ):
        errors.append("status_labels must map every status to its canonical label")
    cases = data.get("cases")
    if not isinstance(cases, list):
        errors.append("cases must be a list")
        return errors
    seen: set[str] = set()
    for index, entry in enumerate(cases):
        prefix = f"cases[{index}]"
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            prefix = f"cases[{index}] ({entry['id']})"
        for err in validate_catalog_entry(entry):
            errors.append(f"{prefix}: {err}")
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            cid = entry["id"]
            if cid in seen:
                errors.append(f"{prefix}: duplicate case id {cid!r}")
            seen.add(cid)
    return errors


def validate_project_data(project: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(project, dict):
        return ["project must be a mapping"]
    for field in PROJECT_REQUIRED_FIELDS:
        if field not in project:
            errors.append(f"missing field: {field}")
    if project.get("schema") != PROJECT_SCHEMA_ID:
        errors.append(f"schema must be {PROJECT_SCHEMA_ID!r}")
    id_err = _validate_case_id(project.get("id"))
    if id_err:
        errors.append(id_err)
    if not _is_filled_str(project.get("title")):
        errors.append("title must be a non-empty string")
    status = project.get("status")
    if status not in STATUS_ENUM:
        errors.append(f"status must be one of {list(STATUS_ENUM)}, got {status!r}")
    if not _is_filled_str(project.get("category")):
        errors.append("category must be a non-empty string")
    tags = project.get("tags")
    if not isinstance(tags, list) or any(not _is_filled_str(t) for t in tags):
        errors.append("tags must be a list of non-empty strings")
    for field in ("summary", "owner", "source", "license", "physics", "geometry", "mesh", "goal", "next_step"):
        if field in project and not isinstance(project.get(field), str):
            errors.append(f"{field} must be a string")
    for field in ("created", "updated"):
        if field in project:
            _check_date(project.get(field), field, errors)

    # input_files -----------------------------------------------------------
    input_files = project.get("input_files")
    if not isinstance(input_files, list):
        errors.append("input_files must be a list")
    else:
        seen_paths: set[str] = set()
        for i, item in enumerate(input_files):
            prefix = f"input_files[{i}]"
            if not isinstance(item, dict):
                errors.append(f"{prefix} must be a mapping")
                continue
            path = item.get("path")
            if not isinstance(path, str):
                errors.append(f"{prefix}.path must be a string")
            else:
                rel_err = _rel_path_error(path)
                if rel_err:
                    errors.append(f"{prefix}.path {rel_err}")
                elif not path.startswith("input/"):
                    errors.append(f"{prefix}.path must be under input/")
                if path in seen_paths:
                    errors.append(f"{prefix}.path duplicate: {path}")
                seen_paths.add(path)
            size = item.get("bytes")
            if not _is_int(size) or size < 0:
                errors.append(f"{prefix}.bytes must be a non-negative integer")
            sha = item.get("sha256")
            if not isinstance(sha, str) or not _SHA256_RE.match(sha):
                errors.append(f"{prefix}.sha256 must be 64 lowercase hex characters")

    # intake ----------------------------------------------------------------
    intake = project.get("intake")
    if not isinstance(intake, dict):
        errors.append("intake must be a mapping")
    else:
        for field in INTAKE_REQUIRED_FIELDS:
            if field not in intake:
                errors.append(f"intake missing field: {field}")
        for field in ("question", "quantity_of_interest", "reference_case"):
            if field in intake and not isinstance(intake.get(field), str):
                errors.append(f"intake.{field} must be a string")
        constraints = intake.get("constraints")
        if "constraints" in intake and (
            not isinstance(constraints, list)
            or any(not isinstance(c, str) for c in constraints)
        ):
            errors.append("intake.constraints must be a list of strings")
        original_location = intake.get("original_location")
        if original_location is not None:
            if not isinstance(original_location, str):
                errors.append("intake.original_location must be a string")
            elif original_location.strip():
                rel_err = _rel_path_error(original_location)
                if rel_err:
                    errors.append(f"intake.original_location {rel_err}")
        inventory = intake.get("inventory", [])
        if not isinstance(inventory, list):
            errors.append("intake.inventory must be a list")
        else:
            seen_inventory_paths: set[str] = set()
            for j, item in enumerate(inventory):
                prefix = f"intake.inventory[{j}]"
                if not isinstance(item, dict):
                    errors.append(f"{prefix} must be a mapping")
                    continue
                path = item.get("path")
                if not isinstance(path, str):
                    errors.append(f"{prefix}.path must be a string")
                else:
                    rel_err = _rel_path_error(path)
                    if rel_err:
                        errors.append(f"{prefix}.path {rel_err}")
                    if path in seen_inventory_paths:
                        errors.append(f"{prefix}.path duplicate: {path}")
                    seen_inventory_paths.add(path)
                size = item.get("bytes")
                if not _is_int(size) or size < 0:
                    errors.append(f"{prefix}.bytes must be a non-negative integer")
                sha = item.get("sha256")
                if not isinstance(sha, str) or not _SHA256_RE.match(sha):
                    errors.append(f"{prefix}.sha256 must be 64 lowercase hex characters")
                for key in ("kind", "role", "note"):
                    if key in item and not isinstance(item.get(key), str):
                        errors.append(f"{prefix}.{key} must be a string")

    # validation ------------------------------------------------------------
    validation = project.get("validation")
    if not isinstance(validation, dict):
        errors.append("validation must be a mapping")
    else:
        for field in VALIDATION_REQUIRED_FIELDS:
            if field not in validation:
                errors.append(f"validation missing field: {field}")
        for field in ("target_quantity", "reference", "doi", "acceptance", "next_step"):
            if field in validation and not isinstance(validation.get(field), str):
                errors.append(f"validation.{field} must be a string")
        level = validation.get("evidence_level")
        if level not in EVIDENCE_LEVELS:
            errors.append(
                f"validation.evidence_level must be one of {list(EVIDENCE_LEVELS)}, got {level!r}"
            )
        elif status in EVIDENCE_FOR_STATUS and level != EVIDENCE_FOR_STATUS[status]:
            errors.append(
                f"validation.evidence_level must be {EVIDENCE_FOR_STATUS[status]!r} "
                f"when status is {status!r}, got {level!r}"
            )
        budget = validation.get("budget")
        if not isinstance(budget, dict):
            errors.append("validation.budget must be a mapping")
        else:
            for field in BUDGET_REQUIRED_FIELDS:
                if field not in budget:
                    errors.append(f"validation.budget missing field: {field}")
            max_iter = budget.get("max_iterations")
            if max_iter is not None and (not _is_int(max_iter) or max_iter < 0):
                errors.append("validation.budget.max_iterations must be a non-negative integer or null")
            wall = budget.get("wall_time_min")
            if wall is not None and (not _is_number(wall) or wall < 0):
                errors.append("validation.budget.wall_time_min must be a non-negative number or null")
            if "compute_note" in budget and not isinstance(budget.get("compute_note"), str):
                errors.append("validation.budget.compute_note must be a string")
        approval = validation.get("approval")
        if not isinstance(approval, dict):
            errors.append("validation.approval must be a mapping")
        else:
            for field in APPROVAL_REQUIRED_FIELDS:
                if field not in approval:
                    errors.append(f"validation.approval missing field: {field}")
            for field in ("required", "granted"):
                if field in approval and not isinstance(approval.get(field), bool):
                    errors.append(f"validation.approval.{field} must be a boolean")
            for field in ("approved_by", "note"):
                if field in approval and not isinstance(approval.get(field), str):
                    errors.append(f"validation.approval.{field} must be a string")
            if "approved_at" in approval and not _is_str_or_none(approval.get("approved_at")):
                errors.append("validation.approval.approved_at must be a string or null")
        caps = validation.get("capabilities")
        if not isinstance(caps, dict):
            errors.append("validation.capabilities must be a mapping")
        else:
            for key in CAPABILITY_REQUIRED_FIELDS:
                if key not in caps:
                    errors.append(f"validation.capabilities missing field: {key}")
            for key in CAPABILITY_BOOL_KEYS:
                if key in caps and not isinstance(caps.get(key), bool):
                    errors.append(f"validation.capabilities.{key} must be a boolean")
            if "gap_assessment" in caps and caps.get("gap_assessment") not in GAP_ASSESSMENTS:
                errors.append(
                    "validation.capabilities.gap_assessment must be one of "
                    f"{list(GAP_ASSESSMENTS)}"
                )
            if "gap_notes" in caps and not isinstance(caps.get("gap_notes"), str):
                errors.append("validation.capabilities.gap_notes must be a string")
    return errors


def validate_library(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Validate cases/catalog.yaml and every registered local project.yaml."""
    base = _resolve_root(root)
    errors: list[str] = []
    checked_projects = 0
    catalog_path = base / CATALOG_RELPATH
    entries: list[Any] = []
    if not catalog_path.is_file():
        errors.append(f"catalog not found: {CATALOG_RELPATH.as_posix()}")
    else:
        try:
            data = _load_yaml(catalog_path, what="case catalog")
        except CaseLibraryError as exc:
            errors.append(str(exc))
            data = None
        if data is not None:
            errors.extend(validate_catalog_data(data))
            cases = data.get("cases")
            entries = cases if isinstance(cases, list) else []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                cid = entry.get("id")
                prefix = f"case {cid!r}"
                for field in ("entry_yaml", "knowledge_card"):
                    rel = entry.get(field)
                    if isinstance(rel, str) and not _rel_path_error(rel):
                        if not (base / rel).exists():
                            errors.append(f"{prefix}: {field} path does not exist: {rel}")
                project_dir = entry.get("project_dir")
                if isinstance(project_dir, str) and not _rel_path_error(project_dir):
                    pdir = base / project_dir
                    if not pdir.is_dir():
                        errors.append(f"{prefix}: project_dir does not exist: {project_dir}")
                        continue
                    project_path = pdir / "project.yaml"
                    if not project_path.is_file():
                        errors.append(f"{prefix}: missing project.yaml in {project_dir}")
                        continue
                    checked_projects += 1
                    try:
                        project = _load_yaml(project_path, what="project metadata")
                    except CaseLibraryError as exc:
                        errors.append(f"{prefix}: {exc}")
                        continue
                    for err in validate_project_data(project):
                        errors.append(f"{prefix}: {project_dir}/project.yaml: {err}")
                    if project.get("id") != cid:
                        errors.append(
                            f"{prefix}: project.yaml id {project.get('id')!r} != catalog id"
                        )
                    if project.get("status") != entry.get("status"):
                        errors.append(
                            f"{prefix}: project.yaml status {project.get('status')!r} "
                            f"!= catalog status {entry.get('status')!r}"
                        )
    return {
        "ok": not errors,
        "errors": errors,
        "root": str(base),
        "catalog": str(catalog_path),
        "cases": len(entries),
        "projects_checked": checked_projects,
    }


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------

def _collect_source_files(source: Path) -> list[tuple[Path, str]]:
    """Return [(absolute source file, POSIX relative path)] sorted by rel path."""
    if source.is_file():
        return [(source, source.name)]
    if not source.is_dir():
        raise CaseLibraryError(f"source is neither a file nor a directory: {source}")
    files: list[tuple[Path, str]] = []
    for path in sorted(source.rglob("*"), key=lambda p: p.relative_to(source).as_posix()):
        if path.is_file():
            files.append((path, path.relative_to(source).as_posix()))
    if not files:
        raise CaseLibraryError(f"source directory contains no files: {source}")
    return files


def _collect_existing_input_files(input_dir: Path) -> list[tuple[Path, str]]:
    """Existing input/ files, excluding the template input/README.md."""
    files: list[tuple[Path, str]] = []
    for path in sorted(input_dir.rglob("*"), key=lambda p: p.relative_to(input_dir).as_posix()):
        if not path.is_file():
            continue
        rel = path.relative_to(input_dir).as_posix()
        if rel == "README.md":
            continue
        files.append((path, rel))
    return files


def _file_record(path: Path, rel: str) -> dict[str, Any]:
    return {
        "path": f"input/{rel}",
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def _template_text(rel: str, fallback: str) -> str:
    candidate = TEMPLATE_DIR / rel
    try:
        return candidate.read_text(encoding="utf-8")
    except OSError:
        return fallback


def _ensure_template_docs(project_dir: Path) -> None:
    """Create README/work README/input README if absent (never overwrite)."""
    (project_dir / "work").mkdir(parents=True, exist_ok=True)
    (project_dir / "input").mkdir(parents=True, exist_ok=True)
    fallback_project = (
        "# 算例项目说明\n\n本目录由 `templates/case_project/` 创建，元数据见 `project.yaml`；"
        "原始输入在 `input/`，工作草稿在 `work/`。状态与验收口径见 `cases/README.md`。\n"
    )
    fallback_input = (
        "# input/\n\n把用户原始输入文件放在本目录（保持原文件名/格式）。"
        "`input/README.md` 不计入 input_files；不要放求解结果或密钥。\n"
    )
    fallback_work = (
        "# work/\n\n本目录放本地工作草稿（笔记、preflight/plan 草稿等），不是原始输入，不计入 input_files。\n"
    )
    for rel, fallback in (
        ("README.md", fallback_project),
        ("input/README.md", fallback_input),
        ("work/README.md", fallback_work),
    ):
        dst = project_dir / rel
        if not dst.exists():
            _atomic_write_text(dst, _template_text(rel, fallback))


def import_case(
    source_path: str | os.PathLike[str],
    case_id: str,
    title: str | None = None,
    category: str | None = None,
    tags: Iterable[str] | str | None = None,
    source: str | None = None,
    license: str | None = None,
    dry_run: bool = False,
    *,
    force: bool = False,
    root: str | os.PathLike[str] | None = None,
    status: str | None = None,
    next_step: str | None = None,
    today: str | None = None,
    normalize_documents: bool = False,
    normalize_max_bytes: int | None = None,
) -> dict[str, Any]:
    """Copy user inputs into ``projects/<id>/input/`` and register the case.

    Rules (on purpose, keep the library honest):
      * never writes under ``data/`` (no data/runs, no solver, no Fluent);
      * refuses an existing project directory unless ``force=True`` (or the
        source is already inside ``projects/<id>/input/`` = in-place input
        registration of an already initialised project);
      * new projects default to ``status: draft``; re-import preserves an
        existing status and closed statuses (diagnostic_only/verified/reference)
        cannot be changed here;
      * ``dry_run=True`` computes hashes/bytes and the planned metadata changes
        but writes nothing;
      * ``normalize_documents=True`` additionally runs the read-only upload
        normalizer (``cfdautopipe.case_documents``) on the import source and
        writes ``projects/<id>/normalized/manifest.json`` (+ canonical copies)
        unless ``dry_run=True``.  Originals and input_files stay untouched.
    """
    base = _resolve_root(root)
    id_err = _validate_case_id(case_id)
    if id_err:
        raise CaseLibraryError(id_err)
    if tags is not None and not isinstance(tags, (str, list, tuple, set)):
        raise CaseLibraryError("tags must be a string or an iterable of strings")
    if status is not None and status not in IMPORTABLE_STATUSES:
        raise CaseLibraryError(
            f"import_case only accepts status in {list(IMPORTABLE_STATUSES)}; "
            "diagnostic_only/verified/reference must be set by explicit review"
        )
    day = today or _today_iso()
    date_errors: list[str] = []
    _check_date(day, "today", date_errors)
    if date_errors:
        raise CaseLibraryError("; ".join(date_errors))

    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise CaseLibraryError(f"source not found: {src}")

    project_dir = base / "projects" / case_id
    project_dir_resolved = project_dir.resolve()
    input_dir = project_dir / "input"
    input_dir_resolved = input_dir.resolve()
    project_yaml_path = project_dir / "project.yaml"
    catalog_path = base / CATALOG_RELPATH

    # Existing metadata must be valid before we touch anything. --------------
    existing_project: dict[str, Any] | None = None
    if project_dir.exists() and not project_dir.is_dir():
        raise CaseLibraryError(f"project path exists and is not a directory: {project_dir}")
    if project_yaml_path.is_file():
        existing_project = _load_yaml(project_yaml_path, what="existing project.yaml")
        errs = validate_project_data(existing_project)
        if errs:
            raise CaseLibraryError(
                "existing project.yaml is invalid, refusing to modify it: " + "; ".join(errs[:6])
            )
        if existing_project.get("id") != case_id:
            raise CaseLibraryError(
                f"existing project.yaml id {existing_project.get('id')!r} != case_id {case_id!r}"
            )
    catalog_exists = catalog_path.exists()
    if catalog_exists and not catalog_path.is_file():
        raise CaseLibraryError(f"catalog path exists and is not a file: {catalog_path}")
    if catalog_exists:
        catalog = _load_yaml(catalog_path, what="existing case catalog")
        errs = validate_catalog_data(catalog)
        if errs:
            raise CaseLibraryError(
                "existing cases/catalog.yaml is invalid, refusing to modify it: "
                + "; ".join(errs[:6])
            )
        catalog_action = "update"
    else:
        catalog = {
            "schema": CATALOG_SCHEMA_ID,
            "updated": day,
            "status_enum": list(STATUS_ENUM),
            "status_labels": dict(STATUS_LABELS),
            "cases": [],
        }
        catalog_action = "append"

    source_in_input = src == input_dir_resolved or src.is_relative_to(input_dir_resolved)
    in_place = bool(source_in_input and input_dir_resolved.exists())
    if source_in_input and not in_place:
        raise CaseLibraryError(
            f"source resolves inside the target input directory but that directory does not exist yet: {src}"
        )
    if in_place and existing_project is None:
        raise CaseLibraryError(
            "in-place input registration requires an existing, valid projects/<id>/project.yaml; "
            "use --force to initialise metadata for an existing directory"
        )
    if not in_place and project_dir.exists() and not force:
        raise CaseLibraryError(
            f"project directory already exists: {project_dir} "
            "(refusing to overwrite; pass --force to add/replace input files)"
        )
    if src.is_dir() and project_dir_resolved.is_relative_to(src):
        raise CaseLibraryError(
            "source directory must not contain the target project directory "
            f"({project_dir_resolved})"
        )

    # Status: new -> draft (or explicit draft/in_progress); existing -> preserved
    # unless explicitly changed between the two unfinished statuses.
    existing_status = existing_project.get("status") if existing_project is not None else None
    if existing_status is not None:
        if status is not None and existing_status not in IMPORTABLE_STATUSES and status != existing_status:
            raise CaseLibraryError(
                f"cannot change closed status {existing_status!r} to {status!r} via import_case"
            )
        new_status = status if status is not None else existing_status
    else:
        new_status = status or "draft"

    # Files to copy or register ---------------------------------------------
    file_actions: list[dict[str, Any]] = []
    copy_ops: list[tuple[Path, Path]] = []
    if in_place:
        if src == input_dir_resolved:
            collected = _collect_existing_input_files(input_dir_resolved)
        elif src.is_file():
            collected = [(src, src.relative_to(input_dir_resolved).as_posix())]
        else:
            collected = [
                (p, p.relative_to(input_dir_resolved).as_posix())
                for p in sorted(src.rglob("*"), key=lambda q: q.relative_to(src).as_posix())
                if p.is_file()
            ]
        if not collected:
            raise CaseLibraryError(
                f"no input files to register under {input_dir} (README.md is not counted)"
            )
        for path, rel in collected:
            record = _file_record(path, rel)
            record["action"] = "register"
            file_actions.append(record)
    else:
        collected = _collect_source_files(src)
        for path, rel in collected:
            dst = input_dir / Path(rel)
            if not dst.resolve().is_relative_to(input_dir_resolved):
                raise CaseLibraryError(f"unsafe relative path in source: {rel!r}")
            record = _file_record(path, rel)
            record["action"] = "copy"
            file_actions.append(record)
            copy_ops.append((path, dst))

    input_files_by_path = {}
    if existing_project is not None:
        for item in existing_project.get("input_files") or []:
            input_files_by_path[item["path"]] = dict(item)
    for record in file_actions:
        input_files_by_path[record["path"]] = {
            "path": record["path"],
            "bytes": record["bytes"],
            "sha256": record["sha256"],
        }

    # Build updated project.yaml in memory -----------------------------------
    tags_norm = _normalize_tags(tags)
    if existing_project is not None:
        project = copy.deepcopy(existing_project)
        if title is not None:
            if not _is_filled_str(title):
                raise CaseLibraryError("title must be a non-empty string when provided")
            project["title"] = title.strip()
        elif not _is_filled_str(project.get("title")):
            project["title"] = case_id
        if category is not None:
            if not _is_filled_str(category):
                raise CaseLibraryError("category must be a non-empty string when provided")
            project["category"] = category.strip()
        if tags_norm is not None:
            project["tags"] = tags_norm
        if source is not None:
            project["source"] = source
        if license is not None:
            project["license"] = license
        project["status"] = new_status
        project["input_files"] = [input_files_by_path[k] for k in sorted(input_files_by_path)]
        if next_step is not None:
            project["next_step"] = next_step
            project["validation"]["next_step"] = next_step
        elif not isinstance(project.get("next_step"), str) or not project.get("next_step"):
            project["next_step"] = DEFAULT_NEXT_STEP
        project["updated"] = day
    else:
        project = new_project_document(
            case_id,
            title=(title.strip() if isinstance(title, str) and title.strip() else case_id),
            status=new_status,
            category=(category.strip() if isinstance(category, str) and category.strip() else "user_import"),
            tags=tags_norm or [],
            source=source,
            license=license,
            today=day,
        )
        if next_step is not None:
            project["next_step"] = next_step
            project["validation"]["next_step"] = next_step
        project["input_files"] = [input_files_by_path[k] for k in sorted(input_files_by_path)]

    project_errors = validate_project_data(project)
    if project_errors:
        raise CaseLibraryError("generated project.yaml failed validation: " + "; ".join(project_errors[:6]))

    # Build updated catalog in memory ----------------------------------------
    catalog = copy.deepcopy(catalog)
    cases_list = catalog["cases"]
    matches = [
        i for i, item in enumerate(cases_list)
        if isinstance(item, dict) and item.get("id") == case_id
    ]
    if matches:
        index = matches[0]
        entry = copy.deepcopy(cases_list[index])
        catalog_action = "update"
    else:
        index = None
        entry = {}
        catalog_action = "append"
    entry["id"] = case_id
    entry["title"] = project["title"]
    entry["status"] = new_status
    entry["status_label"] = STATUS_LABELS[new_status]
    entry["category"] = project["category"]
    entry["tags"] = list(project["tags"])
    entry["project_dir"] = f"projects/{case_id}"
    entry["importable"] = True
    entry["updated"] = day
    if index is None:
        for key in ("physics", "geometry", "mesh"):
            entry[key] = (project.get(key) or "").strip() or "待补充"
        entry["solver"] = "待补充"
        if existing_project is None:
            entry["result_summary"] = (
                f"尚未计算；已导入并登记 {len(project['input_files'])} 个输入文件，无求解结果。"
            )
        else:
            entry["result_summary"] = (
                f"已登记 {len(project['input_files'])} 个输入文件；"
                "状态/结果以 project.yaml 为准（导入 helper 未生成计算结论）。"
            )
        entry["entry_yaml"] = None
        entry["knowledge_card"] = None
        cases_list.append(entry)
    else:
        for key in ("physics", "geometry", "mesh"):
            old = entry.get(key)
            new = (project.get(key) or "").strip()
            if new and (not isinstance(old, str) or not old.strip() or old.strip() == "待补充"):
                entry[key] = new
        cases_list[index] = entry
    catalog["updated"] = day
    catalog["status_enum"] = list(STATUS_ENUM)
    catalog["status_labels"] = dict(STATUS_LABELS)
    catalog_errors = validate_catalog_data(catalog)
    if catalog_errors:
        raise CaseLibraryError("generated catalog failed validation: " + "; ".join(catalog_errors[:6]))

    summary_files = [
        {"path": r["path"], "bytes": r["bytes"], "sha256": r["sha256"], "action": r["action"]}
        for r in file_actions
    ]
    result: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "written": False,
        "case_id": case_id,
        "title": project["title"],
        "status": new_status,
        "mode": "in_place" if in_place else "copy",
        "project_dir": f"projects/{case_id}",
        "project_yaml": f"projects/{case_id}/project.yaml",
        "catalog": CATALOG_RELPATH.as_posix(),
        "project_action": "update" if existing_project is not None else "create",
        "catalog_action": catalog_action,
        "files": summary_files,
        "catalog_entry": entry,
    }
    if dry_run:
        if normalize_documents:
            result["normalization"] = _normalize_import_source(
                src, project_dir, case_id, input_dir_resolved=input_dir_resolved,
                in_place=in_place, dry_run=True, max_bytes=normalize_max_bytes,
            )
        return result

    # Write phase ------------------------------------------------------------
    for src_file, dst in copy_ops:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst)
    _ensure_template_docs(project_dir)
    _atomic_write_text(project_yaml_path, _dump_yaml(project))
    _atomic_write_text(catalog_path, _dump_yaml(catalog))
    result["written"] = True
    if normalize_documents:
        result["normalization"] = _normalize_import_source(
            src, project_dir, case_id, input_dir_resolved=input_dir_resolved,
            in_place=in_place, dry_run=False, max_bytes=normalize_max_bytes,
        )
    return result


def _normalize_import_source(
    src: Path,
    project_dir: Path,
    case_id: str,
    *,
    input_dir_resolved: Path,
    in_place: bool,
    dry_run: bool,
    max_bytes: int | None,
) -> dict[str, Any]:
    """Optional hook: build projects/<id>/normalized/ from the import source."""
    from cfdautopipe.case_documents import (
        DEFAULT_MAX_BYTES,
        DocumentNormalizationError,
        normalize_documents as normalize_document_assets,
    )

    exclude: tuple[str, ...] = ()
    if in_place and src == input_dir_resolved:
        exclude = ("README.md",)
    try:
        manifest = normalize_document_assets(
            src,
            project_dir / "normalized",
            dry_run=dry_run,
            max_bytes=max_bytes if max_bytes is not None else DEFAULT_MAX_BYTES,
            force=True,
            exclude=exclude,
        )
    except (DocumentNormalizationError, OSError, ValueError) as exc:
        raise CaseLibraryError(f"document normalization failed: {exc}") from exc
    return {
        "manifest": manifest,
        "manifest_path": (
            f"projects/{case_id}/normalized/manifest.json" if not dry_run else None
        ),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _add_import_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source_path", help="user input file or directory (copied into projects/<id>/input/)")
    parser.add_argument("--case-id", dest="case_id", required=True, help="stable lowercase case id")
    parser.add_argument("--title", default=None, help="human-readable title (default: case id)")
    parser.add_argument("--category", default=None, help="category (default: user_import)")
    parser.add_argument("--tags", action="append", default=None, help="comma-separated tags; may be repeated")
    parser.add_argument("--source", default=None, help="provenance text (default: user_supplied)")
    parser.add_argument("--license", default=None, help="license text (default: unknown)")
    parser.add_argument(
        "--status", choices=list(IMPORTABLE_STATUSES), default=None,
        help="draft (new default) or in_progress; closed statuses are set only by review",
    )
    parser.add_argument("--next-step", dest="next_step", default=None, help="override next_step text")
    parser.add_argument("--dry-run", action="store_true", help="hash and preview changes; write nothing")
    parser.add_argument(
        "--force", action="store_true",
        help="allow an existing projects/<id>/ directory; same-name input files are replaced",
    )
    parser.add_argument("--root", default=None, help="workspace root (default: repository root)")
    parser.add_argument(
        "--normalize-documents", dest="normalize_documents", action="store_true",
        help="also inspect inputs with case_documents and write projects/<id>/normalized/manifest.json (dry-run previews only)",
    )
    parser.add_argument(
        "--normalize-max-bytes", dest="normalize_max_bytes", type=int, default=None,
        help="per-file byte limit for --normalize-documents (default: case_documents.DEFAULT_MAX_BYTES)",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="print JSON summary")


def _print_import_result(result: dict[str, Any]) -> None:
    prefix = "[dry-run] 将" if result["dry_run"] else "已"
    print(f"{prefix}导入算例 {result['case_id']}（{result['title']}）→ {result['project_dir']}")
    print(f"  status       : {result['status']}")
    print(f"  project.yaml : {result['project_action']}（{result['project_yaml']}）")
    print(f"  catalog      : {result['catalog_action']}（{result['catalog']}）")
    for item in result["files"]:
        print(
            f"  {item['action']:8s} {item['path']}  bytes={item['bytes']}  sha256={item['sha256']}"
        )
    normalization = result.get("normalization")
    if normalization:
        summary = normalization["manifest"]["summary"]
        target = normalization.get("manifest_path") or f"projects/{result['case_id']}/normalized/manifest.json"
        print(
            f"  normalized: accepted={summary['accepted']} quarantined={summary['quarantined']} "
            f"unsupported={summary['unsupported']} -> {target}"
        )
    if result["dry_run"]:
        print("  （dry-run：未写任何文件）")
    else:
        print("  提示：未启动任何求解；下一步请补全 intake/validation，并先做只读 preflight / capability gap 评估。")


def _run_import(args: argparse.Namespace) -> int:
    try:
        result = import_case(
            args.source_path,
            args.case_id,
            title=args.title,
            category=args.category,
            tags=args.tags,
            source=args.source,
            license=args.license,
            dry_run=args.dry_run,
            force=args.force,
            root=args.root,
            status=args.status,
            next_step=args.next_step,
            normalize_documents=args.normalize_documents,
            normalize_max_bytes=args.normalize_max_bytes,
        )
    except (CaseLibraryError, OSError) as exc:
        print(f"import_case error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_import_result(result)
    return 0


def import_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``scripts/import_case.py`` (no subcommand)."""
    parser = argparse.ArgumentParser(
        prog="import_case.py",
        description="把用户算例输入复制/登记到 projects/<id>/input/ 并更新 cases/catalog.yaml；不启动求解。",
    )
    _add_import_arguments(parser)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return _run_import(args)


def _run_validate(args: argparse.Namespace) -> int:
    report = validate_library(args.root)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if report["ok"]:
            print(
                f"OK: {report['cases']} case(s) in catalog, "
                f"{report['projects_checked']} local project.yaml validated"
            )
        else:
            print(f"INVALID: {len(report['errors'])} error(s)", file=sys.stderr)
            for err in report["errors"]:
                print(f"  - {err}", file=sys.stderr)
    return 0 if report["ok"] else 2


def main(argv: Sequence[str] | None = None) -> int:
    """Module CLI: ``python -m cfdautopipe.case_library {import,validate} ...``."""
    parser = argparse.ArgumentParser(
        prog="python -m cfdautopipe.case_library",
        description="算例索引导入/校验（只复制与登记输入，不启动求解）。",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_import = sub.add_parser("import", help="导入/登记用户算例输入")
    _add_import_arguments(p_import)
    p_import.set_defaults(func=_run_import)
    p_validate = sub.add_parser("validate", help="校验 cases/catalog.yaml 与已登记 project.yaml")
    p_validate.add_argument("--root", default=None, help="workspace root (default: repository root)")
    p_validate.add_argument("--json", dest="as_json", action="store_true", help="print JSON report")
    p_validate.set_defaults(func=_run_validate)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
