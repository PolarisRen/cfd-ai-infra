"""Offline validator for the community problem & recipe library.

Pure local validation: no Fluent, no browser, no network.  Problems
(``knowledge/problems``) describe *what* physical question is being asked;
recipes (``knowledge/recipes``) describe *how* someone tried to solve it.
Literature evidence (``knowledge/evidence``) stays read-only and authoritative
for external facts; cases (``cases/catalog.yaml``) remain the local case index.

CLI:
    python scripts/validate_problem_library.py
    python scripts/validate_problem_library.py --ci
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

PROBLEM_SCHEMA_ID = "cfdautopipe.community.problem.v1"
PROBLEM_CATALOG_SCHEMA_ID = "cfdautopipe.community.problems.catalog.v1"
RECIPE_SCHEMA_ID = "cfdautopipe.community.recipe.v1"
RECIPE_CATALOG_SCHEMA_ID = "cfdautopipe.community.recipes.catalog.v1"

PROBLEM_STATUSES = ("proposed", "draft", "reviewed", "verified", "deprecated")
PROBLEM_STATUS_LABELS = {
    "proposed": "提议（线索/待整理）",
    "draft": "草稿/待评审",
    "reviewed": "问题定义已评审（不代表已有验证解法）",
    "verified": "已验证（至少一个关联配方已验收）",
    "deprecated": "已废弃/合并",
}
RECIPE_STATUSES = ("proposed", "draft", "diagnostic_only", "reviewed", "verified", "deprecated")
RECIPE_STATUS_LABELS = {
    "proposed": "提议（思路/未验证）",
    "draft": "草稿（方法已记，未验收）",
    "diagnostic_only": "仅诊断（未验收，不可作验证结论）",
    "reviewed": "方法已评审（不代表已验收）",
    "verified": "已验收（有冻结证据与审查记录）",
    "deprecated": "已废弃/被取代",
}
PROBLEM_TYPES = ("benchmark", "application", "method", "open_question")
APPROACH_TYPES = ("cfd_solver", "analytical", "literature_method", "postprocessing", "hybrid", "other")
LICENSES = ("pending", "CC-BY-4.0", "CC0-1.0", "GPL-3.0-or-later", "GPL-3.0-only", "other")
EVIDENCE_KINDS = (
    "case_record", "snapshot", "result_json", "report",
    "literature_evidence", "reasoning", "none",
)
VERIFIED_PATH_PREFIXES = ("cases/", "knowledge/", "benchmarks/", "docs/")

PROBLEM_REQUIRED = (
    "schema", "id", "title", "status", "status_reason", "problem_type", "domain",
    "summary", "regime", "governing_equations", "nondimensional_groups",
    "geometry", "boundary_conditions", "fluid_properties", "target_quantities",
    "acceptance", "known_pitfalls", "related_evidence", "related_cases",
    "related_recipes", "authors", "source", "license", "license_note",
    "reviewed_by", "reviewed_at", "created", "updated", "tags",
)
RECIPE_REQUIRED = (
    "schema", "id", "title", "status", "status_reason", "problem_ids",
    "approach_type", "solver", "summary", "method_summary", "mesh_and_geometry",
    "model_and_turbulence", "numerical_settings", "postprocessing",
    "validation_evidence", "limitations", "known_pitfalls", "related_evidence",
    "related_cases", "authors", "source", "license", "license_note",
    "reviewed_by", "reviewed_at", "created", "updated", "tags",
)
PROBLEM_ENTRY_REQUIRED = (
    "id", "title", "status", "status_label", "problem_type", "domain", "summary",
    "file", "related_evidence", "related_cases", "related_recipes", "updated",
)
RECIPE_ENTRY_REQUIRED = (
    "id", "title", "status", "status_label", "problem_ids", "approach_type",
    "solver", "summary", "file", "related_evidence", "related_cases", "updated",
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class LibraryError(Exception):
    """Unreadable/invalid YAML file where a mapping is required."""


def _load_yaml(path: Path, what: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise LibraryError(f"{what}: cannot read YAML {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise LibraryError(f"{what}: YAML root must be a mapping: {path}")
    return data


def _req_str(m: dict[str, Any], key: str, prefix: str, errors: list[str]) -> None:
    v = m.get(key)
    if not isinstance(v, str) or not v.strip():
        errors.append(f"{prefix}: {key} must be a non-empty string")


def _str_list(v: Any, key: str, prefix: str, errors: list[str], *, allow_empty: bool = True) -> None:
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
        errors.append(f"{prefix}: {key} must be a list of non-empty strings")
    elif not allow_empty and not v:
        errors.append(f"{prefix}: {key} must not be empty")


def _id(v: Any, key: str, prefix: str, errors: list[str]) -> None:
    if not isinstance(v, str) or not _ID_RE.match(v):
        errors.append(f"{prefix}: {key} must match ^[a-z0-9][a-z0-9-]{{2,63}}$")


def _date(v: Any, key: str, prefix: str, errors: list[str], *, nullable: bool = False) -> None:
    if v is None and nullable:
        return
    if not isinstance(v, str) or not _DATE_RE.match(v):
        errors.append(f"{prefix}: {key} must be a YYYY-MM-DD date" + (" or null" if nullable else ""))
        return
    try:
        date.fromisoformat(v)
    except ValueError:
        errors.append(f"{prefix}: {key} is not a valid calendar date: {v!r}")


def _check_required(m: dict[str, Any], fields: Iterable[str], prefix: str, errors: list[str]) -> None:
    for f in fields:
        if f not in m:
            errors.append(f"{prefix}: missing field: {f}")


def _safe_rel(ref: str) -> bool:
    if not ref or ref != ref.strip() or "\\" in ref or ref.startswith("/") or re.match(r"^[A-Za-z]:", ref):
        return False
    return all(part not in ("", ".", "..") for part in ref.split("/"))


def _review_fields(m: dict[str, Any], prefix: str, errors: list[str], *, required: bool) -> None:
    _str_list(m.get("reviewed_by", []), "reviewed_by", prefix, errors)
    _date(m.get("reviewed_at"), "reviewed_at", prefix, errors, nullable=True)
    if required:
        rb, ra = m.get("reviewed_by"), m.get("reviewed_at")
        if not (isinstance(rb, list) and rb and all(isinstance(x, str) and x.strip() for x in rb)):
            errors.append(f"{prefix}: status {m.get('status')!r} requires non-empty reviewed_by")
        if not isinstance(ra, str) or not _DATE_RE.match(ra):
            errors.append(f"{prefix}: status {m.get('status')!r} requires reviewed_at date")


def validate_problem_card(
    card: Any,
    *,
    evidence_ids: set[str] | None = None,
    case_status: dict[str, str] | None = None,
    recipe_status: dict[str, str] | None = None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(card, dict):
        return ["problem card must be a mapping"]
    prefix = f"problem {card.get('id', '?')!r}"
    _check_required(card, PROBLEM_REQUIRED, prefix, errors)
    if card.get("schema") != PROBLEM_SCHEMA_ID:
        errors.append(f"{prefix}: schema must be {PROBLEM_SCHEMA_ID!r}")
    _id(card.get("id"), "id", prefix, errors)
    for k in (
        "title", "status_reason", "summary", "regime", "governing_equations",
        "geometry", "boundary_conditions", "fluid_properties", "acceptance",
        "source",
    ):
        _req_str(card, k, prefix, errors)
    for k in ("license_note",):
        if not isinstance(card.get(k), str):
            errors.append(f"{prefix}: {k} must be a string (use '' when not needed)")
    status = card.get("status")
    if status not in PROBLEM_STATUSES:
        errors.append(f"{prefix}: status must be one of {list(PROBLEM_STATUSES)}, got {status!r}")
    if card.get("problem_type") not in PROBLEM_TYPES:
        errors.append(f"{prefix}: problem_type must be one of {list(PROBLEM_TYPES)}")
    if card.get("license") not in LICENSES:
        errors.append(f"{prefix}: license must be one of {list(LICENSES)} (pending until maintainers decide)")
    _str_list(card.get("domain"), "domain", prefix, errors, allow_empty=False)
    _str_list(card.get("nondimensional_groups"), "nondimensional_groups", prefix, errors)
    _str_list(card.get("known_pitfalls"), "known_pitfalls", prefix, errors)
    _str_list(card.get("tags"), "tags", prefix, errors)
    _str_list(card.get("authors"), "authors", prefix, errors, allow_empty=False)
    for k in ("related_evidence", "related_cases", "related_recipes"):
        _str_list(card.get(k), k, prefix, errors)
    if evidence_ids is not None:
        for eid in card.get("related_evidence") or []:
            if eid not in evidence_ids:
                errors.append(f"{prefix}: related_evidence id not found in knowledge/evidence: {eid!r}")
    if case_status is not None:
        for cid in card.get("related_cases") or []:
            if cid not in case_status:
                errors.append(f"{prefix}: related_cases id not found in cases/catalog.yaml: {cid!r}")
    if recipe_status is not None:
        for rid in card.get("related_recipes") or []:
            if rid not in recipe_status:
                errors.append(f"{prefix}: related_recipes id not found in recipe catalog: {rid!r}")
    tq = card.get("target_quantities")
    if not isinstance(tq, list) or not tq:
        errors.append(f"{prefix}: target_quantities must be a non-empty list")
    else:
        for i, item in enumerate(tq):
            ip = f"{prefix}: target_quantities[{i}]"
            if not isinstance(item, dict):
                errors.append(f"{ip} must be a mapping")
                continue
            for k in ("name", "definition"):
                if not isinstance(item.get(k), str) or not item[k].strip():
                    errors.append(f"{ip}: {k} must be a non-empty string")
            if "unit" in item and item["unit"] is not None and not isinstance(item["unit"], str):
                errors.append(f"{ip}: unit must be a string or null")
            if "note" in item and not isinstance(item["note"], str):
                errors.append(f"{ip}: note must be a string")
    _review_fields(card, prefix, errors, required=status in ("reviewed", "verified"))
    if status == "verified":
        verified_recipes = [
            rid for rid in (card.get("related_recipes") or [])
            if recipe_status is not None and recipe_status.get(rid) == "verified"
        ]
        if not verified_recipes:
            errors.append(f"{prefix}: status 'verified' requires a related recipe whose status is 'verified'")
    _date(card.get("created"), "created", prefix, errors)
    _date(card.get("updated"), "updated", prefix, errors)
    return errors


def validate_recipe_card(
    card: Any,
    *,
    evidence_ids: set[str] | None = None,
    case_status: dict[str, str] | None = None,
    problem_ids_known: set[str] | None = None,
    root: Path | None = None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(card, dict):
        return ["recipe card must be a mapping"]
    prefix = f"recipe {card.get('id', '?')!r}"
    _check_required(card, RECIPE_REQUIRED, prefix, errors)
    if card.get("schema") != RECIPE_SCHEMA_ID:
        errors.append(f"{prefix}: schema must be {RECIPE_SCHEMA_ID!r}")
    _id(card.get("id"), "id", prefix, errors)
    for k in (
        "title", "status_reason", "solver", "summary", "method_summary",
        "mesh_and_geometry", "model_and_turbulence", "numerical_settings",
        "postprocessing", "source",
    ):
        _req_str(card, k, prefix, errors)
    if not isinstance(card.get("license_note"), str):
        errors.append(f"{prefix}: license_note must be a string")
    status = card.get("status")
    if status not in RECIPE_STATUSES:
        errors.append(f"{prefix}: status must be one of {list(RECIPE_STATUSES)}, got {status!r}")
    if card.get("approach_type") not in APPROACH_TYPES:
        errors.append(f"{prefix}: approach_type must be one of {list(APPROACH_TYPES)}")
    if card.get("license") not in LICENSES:
        errors.append(f"{prefix}: license must be one of {list(LICENSES)} (pending until maintainers decide)")
    _str_list(card.get("problem_ids"), "problem_ids", prefix, errors, allow_empty=False)
    if problem_ids_known is not None:
        for pid in card.get("problem_ids") or []:
            if pid not in problem_ids_known:
                errors.append(f"{prefix}: problem_ids entry not found in problem catalog: {pid!r}")
    for k in ("limitations", "known_pitfalls", "related_evidence", "related_cases", "tags", "authors"):
        _str_list(card.get(k), k, prefix, errors, allow_empty=(k not in ("authors",)))
    if evidence_ids is not None:
        for eid in card.get("related_evidence") or []:
            if eid not in evidence_ids:
                errors.append(f"{prefix}: related_evidence id not found in knowledge/evidence: {eid!r}")
    if case_status is not None:
        for cid in card.get("related_cases") or []:
            if cid not in case_status:
                errors.append(f"{prefix}: related_cases id not found in cases/catalog.yaml: {cid!r}")
    ev = card.get("validation_evidence")
    qualifying = False
    if not isinstance(ev, list):
        errors.append(f"{prefix}: validation_evidence must be a list")
        ev = []
    else:
        for i, item in enumerate(ev):
            ip = f"{prefix}: validation_evidence[{i}]"
            if not isinstance(item, dict):
                errors.append(f"{ip} must be a mapping")
                continue
            for k in ("kind", "ref", "note"):
                if not isinstance(item.get(k), str) or (k != "note" and not item[k].strip()):
                    errors.append(f"{ip}: {k} must be a non-empty string" if k != "note" else f"{ip}: note must be a string")
            kind, ref = item.get("kind"), item.get("ref")
            if kind not in EVIDENCE_KINDS:
                errors.append(f"{ip}: kind must be one of {list(EVIDENCE_KINDS)}")
                continue
            if not isinstance(ref, str):
                continue
            if kind == "case_record":
                if case_status is not None and ref not in case_status:
                    errors.append(f"{ip}: case_record ref not in cases/catalog.yaml: {ref!r}")
                if case_status is not None and case_status.get(ref) == "verified":
                    qualifying = True
            elif kind == "literature_evidence":
                if evidence_ids is not None and ref not in evidence_ids:
                    errors.append(f"{ip}: literature_evidence ref not in knowledge/evidence: {ref!r}")
            elif kind in ("snapshot", "result_json", "report"):
                if not _safe_rel(ref):
                    errors.append(f"{ip}: {kind} ref must be a repo-relative POSIX path")
                elif not ref.startswith(VERIFIED_PATH_PREFIXES):
                    errors.append(f"{ip}: {kind} ref must live under one of {list(VERIFIED_PATH_PREFIXES)}")
                elif root is not None and status == "verified":
                    if not (root / ref).is_file():
                        errors.append(f"{ip}: verified evidence file does not exist: {ref}")
                    else:
                        qualifying = True
    _review_fields(card, prefix, errors, required=status in ("reviewed", "verified"))
    if status == "diagnostic_only" and not any(
        isinstance(x, dict) and x.get("kind") not in (None, "none") for x in ev
    ):
        errors.append(f"{prefix}: diagnostic_only requires at least one non-'none' validation_evidence entry")
    if status == "verified" and not qualifying:
        errors.append(
            f"{prefix}: status 'verified' requires qualifying evidence: a verified case_record, "
            "or an existing snapshot/result_json/report file under an allowed public directory"
        )
    _date(card.get("created"), "created", prefix, errors)
    _date(card.get("updated"), "updated", prefix, errors)
    return errors


def _load_evidence_ids(root: Path) -> set[str]:
    ids: set[str] = set()
    ev_dir = root / "knowledge" / "evidence"
    if not ev_dir.is_dir():
        return ids
    for p in sorted(ev_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict):
            for item in data.get("items") or []:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    ids.add(item["id"])
    return ids


def _load_case_status(root: Path, errors: list[str]) -> dict[str, str]:
    path = root / "cases" / "catalog.yaml"
    try:
        data = _load_yaml(path, "cases catalog")
    except LibraryError as exc:
        errors.append(str(exc))
        return {}
    out: dict[str, str] = {}
    cases = data.get("cases")
    if not isinstance(cases, list):
        errors.append("cases/catalog.yaml: cases must be a list")
        return out
    for entry in cases:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            out[entry["id"]] = str(entry.get("status", ""))
    return out


def _catalog_header(
    data: dict[str, Any], schema_id: str, statuses: tuple[str, ...],
    labels: dict[str, str], prefix: str, errors: list[str],
) -> None:
    if data.get("schema") != schema_id:
        errors.append(f"{prefix}: schema must be {schema_id!r}")
    _date(data.get("updated"), "updated", prefix, errors)
    if list(data.get("status_enum") or []) != list(statuses):
        errors.append(f"{prefix}: status_enum must be {list(statuses)}")
    if data.get("status_labels") != labels:
        errors.append(f"{prefix}: status_labels must be exactly the canonical mapping")
    if data.get("default_license") not in LICENSES:
        errors.append(f"{prefix}: default_license must be one of {list(LICENSES)}")


def _load_catalog_entries(
    root: Path, rel: str, schema_id: str, statuses: tuple[str, ...],
    labels: dict[str, str], key: str, entry_required: tuple[str, ...],
    errors: list[str],
) -> list[dict[str, Any]]:
    path = root / rel
    try:
        data = _load_yaml(path, rel)
    except LibraryError as exc:
        errors.append(str(exc))
        return []
    _catalog_header(data, schema_id, statuses, labels, rel, errors)
    entries = data.get(key)
    if not isinstance(entries, list):
        errors.append(f"{rel}: {key} must be a list")
        return []
    ok: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, entry in enumerate(entries):
        ep = f"{rel}: {key}[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{ep} must be a mapping")
            continue
        _check_required(entry, entry_required, ep, errors)
        _id(entry.get("id"), "id", ep, errors)
        eid = entry.get("id")
        if isinstance(eid, str):
            if eid in seen:
                errors.append(f"{ep}: duplicate id {eid!r}")
            seen.add(eid)
        if entry.get("status") not in statuses:
            errors.append(f"{ep}: invalid status {entry.get('status')!r}")
        elif entry.get("status_label") != labels[entry["status"]]:
            errors.append(f"{ep}: status_label must be {labels[entry['status']]!r}")
        _date(entry.get("updated"), "updated", ep, errors)
        f = entry.get("file")
        if not isinstance(f, str) or not _safe_rel(f):
            errors.append(f"{ep}: file must be a repo-relative POSIX path")
        ok.append(entry)
    return ok


def validate_library(root: str | Path | None = None) -> dict[str, Any]:
    base = (Path(root) if root is not None else REPO_ROOT).resolve()
    errors: list[str] = []
    evidence_ids = _load_evidence_ids(base)
    case_status = _load_case_status(base, errors)

    p_entries = _load_catalog_entries(
        base, "knowledge/problems/catalog.yaml", PROBLEM_CATALOG_SCHEMA_ID,
        PROBLEM_STATUSES, PROBLEM_STATUS_LABELS, "problems", PROBLEM_ENTRY_REQUIRED, errors,
    )
    r_entries = _load_catalog_entries(
        base, "knowledge/recipes/catalog.yaml", RECIPE_CATALOG_SCHEMA_ID,
        RECIPE_STATUSES, RECIPE_STATUS_LABELS, "recipes", RECIPE_ENTRY_REQUIRED, errors,
    )
    r_entries_by_id = {e.get("id"): e for e in r_entries if isinstance(e.get("id"), str)}
    p_entries_by_id = {e.get("id"): e for e in p_entries if isinstance(e.get("id"), str)}
    recipe_status = {k: str(v.get("status")) for k, v in r_entries_by_id.items()}

    problems: dict[str, dict[str, Any]] = {}
    recipes: dict[str, dict[str, Any]] = {}
    problem_ids = set(p_entries_by_id)
    recipe_ids = set(r_entries_by_id)

    for entry in p_entries:
        eid = entry.get("id")
        f = entry.get("file")
        prefix = f"problem {eid!r}"
        if not isinstance(f, str) or not _safe_rel(f) or not f.startswith("knowledge/problems/cards/"):
            errors.append(f"{prefix}: file must be under knowledge/problems/cards/")
            continue
        try:
            card = _load_yaml(base / f, prefix)
        except LibraryError as exc:
            errors.append(str(exc))
            continue
        errors.extend(validate_problem_card(
            card, evidence_ids=evidence_ids, case_status=case_status, recipe_status=recipe_status,
        ))
        for field in ("id", "title", "status", "problem_type", "domain", "summary",
                      "related_evidence", "related_cases", "related_recipes", "updated"):
            if card.get(field) != entry.get(field):
                errors.append(f"{prefix}: catalog {field} does not match card file {f}")
        if isinstance(eid, str):
            problems[eid] = card

    for entry in r_entries:
        eid = entry.get("id")
        f = entry.get("file")
        prefix = f"recipe {eid!r}"
        if not isinstance(f, str) or not _safe_rel(f) or not f.startswith("knowledge/recipes/cards/"):
            errors.append(f"{prefix}: file must be under knowledge/recipes/cards/")
            continue
        try:
            card = _load_yaml(base / f, prefix)
        except LibraryError as exc:
            errors.append(str(exc))
            continue
        errors.extend(validate_recipe_card(
            card, evidence_ids=evidence_ids, case_status=case_status,
            problem_ids_known=problem_ids, root=base,
        ))
        for field in ("id", "title", "status", "problem_ids", "approach_type", "solver",
                      "summary", "related_evidence", "related_cases", "updated"):
            if card.get(field) != entry.get(field):
                errors.append(f"{prefix}: catalog {field} does not match card file {f}")
        if isinstance(eid, str):
            recipes[eid] = card

    # Every card file under cards/ must be registered in its catalog; otherwise
    # an unregistered card can silently bypass catalog parity and link checks.
    for kind, rel_dir, entries in (
        ("problem", "knowledge/problems/cards", p_entries),
        ("recipe", "knowledge/recipes/cards", r_entries),
    ):
        registered = {
            e.get("file") for e in entries if isinstance(e.get("file"), str)
        }
        card_dir = base / rel_dir
        if card_dir.is_dir():
            for card_path in sorted(card_dir.rglob("*.y*ml")):
                rel_path = card_path.relative_to(base).as_posix()
                if rel_path not in registered:
                    errors.append(
                        f"{kind} card file is not registered in catalog: {rel_path}"
                    )

    # Bidirectional problem <-> recipe links, no dangling references.
    for pid, pcard in problems.items():
        for rid in pcard.get("related_recipes") or []:
            if rid not in recipes:
                errors.append(f"problem {pid!r}: related recipe missing: {rid!r}")
            elif pid not in (recipes[rid].get("problem_ids") or []):
                errors.append(f"problem {pid!r}: related_recipe {rid!r} does not list problem in problem_ids")
    for rid, rcard in recipes.items():
        for pid in rcard.get("problem_ids") or []:
            if pid not in problems:
                errors.append(f"recipe {rid!r}: problem_ids references missing problem: {pid!r}")
            elif rid not in (problems[pid].get("related_recipes") or []):
                errors.append(f"recipe {rid!r}: problem {pid!r} does not list recipe in related_recipes")

    return {
        "ok": not errors,
        "errors": errors,
        "root": str(base),
        "problems": len(problems),
        "recipes": len(recipes),
        "evidence_ids": len(evidence_ids),
        "cases": len(case_status),
        "verified_problems": [k for k, v in problems.items() if v.get("status") == "verified"],
        "verified_recipes": [k for k, v in recipes.items() if v.get("status") == "verified"],
    }


def validate_templates(root: str | Path | None = None) -> list[str]:
    base = (Path(root) if root is not None else REPO_ROOT).resolve()
    errors: list[str] = []
    for rel, fn, expected_schema in (
        ("templates/problem/problem.yaml", validate_problem_card, PROBLEM_SCHEMA_ID),
        ("templates/recipe/recipe.yaml", validate_recipe_card, RECIPE_SCHEMA_ID),
    ):
        try:
            card = _load_yaml(base / rel, "template")
        except LibraryError as exc:
            errors.append(str(exc))
            continue
        if card.get("schema") != expected_schema:
            errors.append(f"{rel}: schema must be {expected_schema!r}")
        errors.extend(validate_problem_card(card) if fn is validate_problem_card else validate_recipe_card(card))
    return [f"template: {e}" for e in errors]


def _markdown_links(text: str) -> list[str]:
    # Remove fenced code blocks and inline code before scanning links.
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", "", text)
    links: list[str] = []
    for m in re.finditer(r"!?\[[^\]]*\]\(([^)\n]+)\)", text):
        target = m.group(1).strip()
        if target.startswith("<") and ">" in target:
            target = target[1:target.index(">")]
        else:
            target = target.split(" ", 1)[0]
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        links.append(target.split("#", 1)[0])
    return links


PUBLIC_SCAN_DIRS = (
    "knowledge/problems", "knowledge/recipes", "templates/problem", "templates/recipe",
    ".github/ISSUE_TEMPLATE",
)
PUBLIC_SCAN_FILES = (
    ".github/pull_request_template.md", ".github/workflows/validate-problem-library.yml",
    ".github/workflows/README.md", ".github/requirements-problem-library.lock.txt",
    "docs/贡献指南_问题与解法.md", "CONTRIBUTING.md",
)
_FORBIDDEN_SUFFIXES = (
    ".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".zip", ".7z", ".rar", ".tar", ".gz",
    ".sim", ".cas", ".dat", ".h5", ".msh", ".scdoc", ".scdocx", ".png", ".jpg", ".jpeg",
    ".gif", ".fig", ".stl", ".step", ".x_t", ".x_b", ".exe", ".dll", ".bin",
)
_SECRET_OR_PRIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("windows absolute path", re.compile(r"(?i)(?<![A-Za-z0-9])[A-Za-z]:[\\/]")),
    ("UNC user path", re.compile(r"(?i)\\\\Users\\")),
    ("unix home path", re.compile(r"(?i)/(?:Users|home)/[A-Za-z0-9_.-]+")),
    ("ignored runs path", re.compile(r"(?i)\bdata/runs/")),
    ("private project path", re.compile(r"(?i)projects/[a-z0-9_-]+/input/")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("api-like token", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("credential assignment", re.compile(r"(?i)\b(?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}")),
    ("internal legacy term", re.compile(r"军软|软著|内部单位|保密资格|GJB\s*\d+")),
)


def _public_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for d in PUBLIC_SCAN_DIRS:
        base = root / d
        if base.is_dir():
            files.extend(p for p in sorted(base.rglob("*")) if p.is_file())
    for f in PUBLIC_SCAN_FILES:
        p = root / f
        if p.is_file():
            files.append(p)
    return files


def scan_public_files(root: str | Path | None = None) -> list[str]:
    """Offline hygiene: no private paths, secrets, binaries, or broken local links."""
    base = (Path(root) if root is not None else REPO_ROOT).resolve()
    errors: list[str] = []
    for path in _public_files(base):
        rel = path.relative_to(base).as_posix()
        size = path.stat().st_size
        if size > 512 * 1024:
            errors.append(f"ci: {rel}: file too large for a public community card/doc ({size} bytes > 524288)")
        if any(path.name.lower().endswith(sfx) for sfx in _FORBIDDEN_SUFFIXES):
            errors.append(f"ci: {rel}: binary/archive/third-party document suffix is not allowed in public cards")
            continue
        raw = path.read_bytes()
        if b"\x00" in raw:
            errors.append(f"ci: {rel}: binary file (NUL byte) is not allowed")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"ci: {rel}: public community file must be UTF-8 text")
            continue
        for label, pat in _SECRET_OR_PRIVATE_PATTERNS:
            if pat.search(text):
                errors.append(f"ci: {rel}: forbidden {label} detected")
        if path.suffix.lower() == ".md":
            for target in _markdown_links(text):
                if not target:
                    continue
                target_path = (path.parent / target).resolve()
                try:
                    target_path.relative_to(base)
                except ValueError:
                    errors.append(f"ci: {rel}: local markdown link escapes repository: {target}")
                    continue
                if not target_path.exists():
                    errors.append(f"ci: {rel}: broken local markdown link: {target}")
    return errors


def run_validation(root: str | Path | None = None, *, ci: bool = False) -> dict[str, Any]:
    base = (Path(root) if root is not None else REPO_ROOT).resolve()
    report = validate_library(base)
    errors = list(report["errors"])
    template_errors = validate_templates(base)
    errors.extend(template_errors)
    ci_errors: list[str] = []
    if ci:
        ci_errors = scan_public_files(base)
        errors.extend(ci_errors)
    report["errors"] = errors
    report["ok"] = not errors
    report["templates_ok"] = not template_errors
    report["ci_checked"] = bool(ci)
    report["ci_ok"] = not ci_errors if ci else None
    return report


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="validate_problem_library.py",
        description="校验社区问题库(knowledge/problems)与解法/配方库(knowledge/recipes)；离线、只读。",
    )
    parser.add_argument("--root", default=None, help="workspace root (default: repository root)")
    parser.add_argument("--ci", action="store_true", help="also run offline public hygiene: private paths, secrets, binaries, local links")
    parser.add_argument("--json", dest="as_json", action="store_true", help="print JSON report")
    args = parser.parse_args(list(argv) if argv is not None else None)
    report = run_validation(args.root, ci=args.ci)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["ok"]:
        extra = f", ci={'ok' if report['ci_ok'] else 'failed'}" if args.ci else ""
        print(
            f"OK: {report['problems']} problem(s), {report['recipes']} recipe(s), "
            f"templates ok{extra}; verified problems={len(report['verified_problems'])}, "
            f"verified recipes={len(report['verified_recipes'])}"
        )
    else:
        print(f"INVALID: {len(report['errors'])} error(s)", file=sys.stderr)
        for err in report["errors"]:
            print(f"  - {err}", file=sys.stderr)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
