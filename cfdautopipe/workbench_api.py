"""Local JSON bridge for the CFD workbench panel inside DSH.

The DSH Client UI cannot (and must not) import Python or read repository files
directly.  This stdlib-only localhost HTTP service exposes a small, read-only
interface over existing core functions so the native panel can show:

* environment / knowledge-base / recent-run overview;
* verified evidence search (same ``kb.search_kb`` as MCP/CLI);
* YAML preflight (``config.load_sim`` + ``preflight.run_ready``, no solve);
* example YAML list.

The single write exception is ``POST /api/job_focus``: a local user may
explicitly confirm at most four registered focus metrics for one existing
job/study, stored atomically in the existing ``job_focus.json`` ledger.  It
never starts computation, never accepts a filesystem path, and refuses
non-loopback origins.  Every other data route stays read-only.  Future compute
actions must go through the core service after explicit user consent; they
must not be added here as an easy bypass.

Run:  python -m cfdautopipe.workbench_api [--port 8765]
Bind: 127.0.0.1 only (override with CFDAUTOPIPE_WORKBENCH_HOST).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
DEFAULT_HOST = "127.0.0.1"
MAX_BODY = 64 * 1024
ZH_QUERY_ALIASES = {
    "远场": "far field farfield",
    "攻角": "angle of attack alpha",
    "网格无关性": "grid independence",
}


def _central_data_root(project_root: Path | None = None) -> Path:
    from cfdautopipe.paths import centralized_data_root

    return centralized_data_root(project_root or ROOT)


def _allowed_origin(origin: str | None) -> str | None:
    """Reflect only configured loopback HTTP origins or the DSH desktop app origin.

    The native DeepSeek Harness renderer loads plugin UI under its privileged
    custom scheme (``dsh-app://app``), so its fetches to this loopback bridge
    are cross-site CORS requests.  Browsers may also open the same read-only
    bridge from loopback HTTP origins.  Never reflect arbitrary/null origins
    or a wildcard.
    """
    if not origin:
        return None
    extra = [x.strip().rstrip("/") for x in
             os.environ.get("CFDAUTOPIPE_WORKBENCH_ALLOWED_ORIGINS", "").split(",")
             if x.strip()]
    origin = origin.strip().rstrip("/")
    if origin in extra:
        return origin
    try:
        u = urlparse(origin)
        if u.scheme in ("http", "https") and u.hostname in ("127.0.0.1", "localhost", "::1"):
            return origin
        if (u.scheme == "dsh-app" and u.hostname == "app"
                and u.username is None and u.password is None):
            return origin
    except Exception:  # noqa: BLE001
        pass
    return None


def _expand_query(query: str) -> tuple[str, list[str]]:
    """Bounded zh->en query hints for the small verified corpus (display helper)."""
    q = str(query or "")
    added: list[str] = []
    parts = [q]
    for zh, en in ZH_QUERY_ALIASES.items():
        if zh in q and en not in q:
            parts.append(en)
            added.append(zh)
    return " ".join(parts), added


def _env_overview() -> List[Dict[str, Any]]:
    try:
        from cfdautopipe import envprobe
        return [{"version": i.version, "root": i.root,
                 "workbench": (i.workbench_exe or ""),
                 "fluent": (i.fluent_gui_exe or i.fluent_launcher_exe or "")}
                for i in envprobe.detect_installs(timeout=8)]
    except Exception as exc:  # noqa: BLE001
        return [{"error": f"{type(exc).__name__}: {exc}"}]


def _kb_overview() -> Dict[str, Any]:
    from cfdautopipe import kb
    catalog = kb.load_catalog()
    sources = list(catalog.get("sources") or [])
    items = kb.load_evidence()
    verified_sources = [s for s in sources if s.get("status") == "verified"]
    verified_items = [i for i in items if i.get("status") == "verified"]
    topics = sorted({str(t) for s in sources for t in (s.get("topics") or [])
                     if s.get("status") == "verified"} |
                    {str(t) for i in verified_items for t in (i.get("topics") or [])})
    return {
        "sources": len(sources), "verified_sources": len(verified_sources),
        "evidence": len(items), "verified_evidence": len(verified_items),
        "topics": topics,
    }


def _recent_runs(limit: int = 5) -> Dict[str, Any]:
    try:
        from cfdautopipe.memory import list_runs
        rows = list_runs()
        out = []
        keys = ("time", "name", "success", "message", "CL", "CD", "converged",
                "iterations", "max_iterations", "net_total", "simulated",
                "backend", "scenario")
        for r in list(reversed(rows))[:max(1, min(20, int(limit)))]:
            item = {k: r.get(k) for k in keys if r.get(k) is not None}
            if isinstance(item.get("message"), str):
                item["message"] = item["message"][:200]
            out.append(item)
        return {"ok": True, "total": len(rows), "runs": out}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "total": 0, "runs": [],
                "message": f"{type(exc).__name__}: {exc}"}


def _storage_overview() -> List[Dict[str, Any]]:
    """Disk headroom for the local-only target (GB = GiB for display)."""
    rows: List[Dict[str, Any]] = []
    for drive in ("C:\\", "E:\\", "G:\\"):
        try:
            u = shutil.disk_usage(drive)
            rows.append({"drive": drive[:2], "free_gb": round(u.free / 1024**3, 2),
                         "total_gb": round(u.total / 1024**3, 1),
                         "free_pct": round(100.0 * u.free / max(1, u.total), 1)})
        except OSError:
            continue
    return rows


def overview() -> Dict[str, Any]:
    try:
        kb_info = _kb_overview()
    except Exception as exc:  # noqa: BLE001
        kb_info = {"error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "service": "cfdautopipe-workbench-api",
        "version": _pkg_version(),
        "read_only": False,
        "read_only_except": ["job_focus"],
        "write_scope": ["job_focus"],
        "write_endpoints": ["POST /api/job_focus"],
        "compute_enabled": False,
        "api_root": str(ROOT),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "environment": _env_overview(),
        "knowledge": kb_info,
        "runs": _recent_runs(5),
        "storage": _storage_overview(),
        "data_root": str(_central_data_root()),
        "compute_policy": "user consent required; this panel does not launch solvers",
    }


def _pkg_version() -> str:
    try:
        from cfdautopipe import __version__
        return str(__version__)
    except Exception:  # noqa: BLE001
        return "unknown"


def examples() -> Dict[str, Any]:
    ex_dir = ROOT / "examples"
    rows = []
    for p in sorted(ex_dir.glob("*.yaml")):
        if not p.is_file():
            continue
        rel = f"examples/{p.name}"
        rows.append({"name": p.stem, "path": rel,
                     "preflight_ok": bool(preflight(rel).get("ok"))})
    rows.sort(key=lambda r: (not r["preflight_ok"],
                             0 if r["name"] == "workbench_preflight_demo" else 1,
                             r["path"]))
    return {"ok": True, "root": str(ROOT), "examples": rows}


def research_archive(*, data_root: Path | None = None,
                     catalog_path: Path | str | None = None) -> Dict[str, Any]:
    """Read-only research/validation asset catalog.

    The catalog is built in shared code (public-safe study records) plus an
    optional fixed-path private overlay.  No request parameter reaches this
    function, no directory is scanned and no file contents are returned.  The
    only lookups against ``data_root`` are read-only job-existence checks for
    ids already present in the catalog; they drive ``linked_jobs[].available``.
    """
    from cfdautopipe.research_catalog import (
        empty_research_payload,
        decorate_job_availability,
        list_research,
    )

    try:
        payload = list_research(catalog_path=catalog_path)
    except Exception:  # noqa: BLE001 - never leak host paths/tracebacks
        return empty_research_payload()
    ids: List[str] = []
    for entry in payload.get("entries") or []:
        if isinstance(entry, dict):
            ids.extend(str(x) for x in entry.get("linked_job_ids") or [])
    available: set[str] = set()
    if ids:
        try:
            from cfdautopipe.job_progress import JobStore, validate_job_id

            store = JobStore(data_root=data_root or _central_data_root())
            for job_id in sorted(set(ids)):
                if not validate_job_id(job_id):
                    continue
                try:
                    result = store.get_job(job_id)
                except Exception:  # noqa: BLE001 - one bad store entry is not fatal
                    result = None
                if isinstance(result, dict) and result.get("ok") is True:
                    available.add(job_id)
        except Exception:  # noqa: BLE001 - link availability degrades to false
            available = set()
    return decorate_job_availability(payload, available)


def _ansr_runs_root() -> Path:
    env = os.environ.get("CFDAUTOPIPE_ANS_RUNS_DIR")
    if env:
        return Path(env).resolve()
    return _central_data_root() / "runs" / "ansr"


def _load_small_json(path: Path, limit: int = 2 * 1024 * 1024) -> tuple[dict | None, str | None]:
    """Read one bounded JSON object from a fixed allowlisted path."""
    try:
        if not path.is_file():
            return None, None
        size = path.stat().st_size
        if size > limit:
            return None, f"file too large ({size} bytes)"
        # Accept a UTF-8 BOM: PowerShell/Windows artifact writers may emit one.
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return None, "file is not a JSON object"
        return data, None
    except Exception as exc:  # noqa: BLE001 - malformed artifact must not break API
        return None, f"{type(exc).__name__}: {exc}"


def _ansr_a1_summary(case_dir: Path) -> Dict[str, Any]:
    """Read-only A1 (Fault-tolerant Meshing enclosure + surface) summary.

    Only two fixed allowlisted files below ``<case>/`` are read:
    ``ftm_surface_probe.json`` and ``surface_validation.json``.  No paths
    from the request are used and no Fluent/solver is started.
    """
    probe_path = case_dir / "ftm_surface_probe.json"
    val_path = case_dir / "surface_validation.json"
    probe_raw, probe_err = _load_small_json(probe_path)
    val_raw, val_err = _load_small_json(val_path)
    out: Dict[str, Any] = {
        "found": bool(probe_raw is not None or val_raw is not None),
        "expected_probe_path": str(probe_path),
        "expected_validation_path": str(val_path),
        "status": "not_started",
    }
    if probe_err:
        out["probe_error"] = probe_err
    if val_err:
        out["validation_error"] = val_err
    if not out["found"]:
        return out
    def _d(value):
        return value if isinstance(value, dict) else {}

    def _l(value):
        return value if isinstance(value, list) else []

    if probe_raw is not None:
        plan = _d(probe_raw.get("plan"))
        describe = _d(probe_raw.get("describe_task"))
        boundary = _d(probe_raw.get("boundary_task"))
        surface = _d(probe_raw.get("surface_task"))
        import_task = _d(probe_raw.get("import_task"))
        b_args = _d(boundary.get("arguments"))
        b_bb = _d(b_args.get("BoundingBoxObject"))
        mesh_files = []
        for f in _l(probe_raw.get("mesh_files"))[:8]:
            if isinstance(f, dict) and isinstance(f.get("path"), str):
                mesh_files.append({"path": f["path"], "bytes": f.get("bytes")})
        out["probe"] = {
            "found": True,
            "path": str(probe_path),
            "size_bytes": probe_path.stat().st_size,
            "modified": datetime.fromtimestamp(probe_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "ok": probe_raw.get("ok") is True,
            "stage": plan.get("stage"),
            "workflow": plan.get("workflow"),
            "started_at": probe_raw.get("started_at"),
            "inputs": {
                "geometry_name": Path(str(plan.get("geometry") or "")).name or None,
                "import": probe_raw.get("import_read_back"),
                "describe": probe_raw.get("describe_state_set"),
                "boundary_bounds": probe_raw.get("boundary_bounds"),
                "boundary_bounds_unit": probe_raw.get("boundary_bounds_unit"),
                "boundary_name": b_args.get("ExternalBoundariesName"),
                "size_mode": b_bb.get("SizeRelativeLength"),
                "does_not": _l(plan.get("does_not")),
            },
            "tasks": {
                "import": {"state": import_task.get("State"), "errors": import_task.get("Errors")},
                "describe": {"state": describe.get("State"), "errors": describe.get("Errors"),
                             "command": describe.get("CommandName")},
                "boundary": {"state": boundary.get("State"), "errors": boundary.get("Errors"),
                             "command": boundary.get("CommandName")},
                "surface": {"state": surface.get("State"), "errors": surface.get("Errors"),
                            "command": surface.get("CommandName")},
            },
            "timings": {
                "launch_s": probe_raw.get("launch_s"),
                "initialize_s": probe_raw.get("initialize_s"),
                "import_s": probe_raw.get("import_s"),
                "describe_s": probe_raw.get("describe_s"),
                "boundary_s": probe_raw.get("boundary_s"),
                "surface_s": probe_raw.get("surface_s"),
                "mesh_write_s": probe_raw.get("mesh_write_s"),
                "elapsed_s": probe_raw.get("elapsed_s"),
            },
            "mesh_files": mesh_files,
            "cleanup": _d(probe_raw.get("cleanup")),
            "residue_after": _l(probe_raw.get("residue_after")),
            "residue_check": {
                "count": len(_l(probe_raw.get("residue_after"))),
                "own_residue_unreaped": _l(probe_raw.get("own_residue_unreaped")),
                "reported_only_not_killed": True,
            },
        }
    if val_raw is not None:
        checks = _d(val_raw.get("checks"))
        mesh_path_raw = val_raw.get("mesh_path")
        verification = {
            "file_exists": False, "size_matches": False,
            "hash_matches_current_file": None,
            "hash_recomputed": False,
        }
        if isinstance(mesh_path_raw, str) and mesh_path_raw:
            mp = Path(mesh_path_raw)
            try:
                exists = mp.is_file()
                size_now = mp.stat().st_size if exists else None
                size_matches = bool(exists and size_now == val_raw.get("mesh_bytes"))
                verification.update({"file_exists": exists, "size_matches": size_matches,
                                     "size_bytes_now": size_now})
                # Re-hash small artifacts (current A1 mesh ~0.45 MB); for larger
                # meshes avoid hashing on every UI refresh and compare size.
                if exists and size_matches and size_now <= 8 * 1024 * 1024:
                    h = hashlib.sha256()
                    with mp.open("rb") as fh:
                        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                            h.update(chunk)
                    verification["hash_recomputed"] = True
                    verification["hash_matches_current_file"] = (
                        h.hexdigest().upper() == str(val_raw.get("mesh_sha256") or "").upper())
            except OSError as exc:
                verification["error"] = f"{type(exc).__name__}: {exc}"
        file_verified = bool(
            verification["file_exists"] and verification["size_matches"]
            and verification["hash_matches_current_file"] is not False)
        out["validation"] = {
            "found": True,
            "path": str(val_path),
            "size_bytes": val_path.stat().st_size,
            "modified": datetime.fromtimestamp(val_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "recorded_at": val_raw.get("recorded_at"),
            "valid": checks.get("valid_surface_mesh_for_A1") is True,
            "file_verified": file_verified,
            "file_verification": verification,
            "run": val_raw.get("run"),
            "checks": checks,
            "mesh_path": mesh_path_raw,
            "mesh_bytes": val_raw.get("mesh_bytes"),
            "mesh_sha256": val_raw.get("mesh_sha256"),
            "units": val_raw.get("units"),
            "node_count": val_raw.get("node_count"),
            "face_count": val_raw.get("face_count"),
            "cell_count": val_raw.get("cell_count"),
            "face_zones": _l(val_raw.get("face_zones")),
            "overall_min_mm": val_raw.get("overall_min_mm"),
            "overall_max_mm": val_raw.get("overall_max_mm"),
            "overall_min_m": val_raw.get("overall_min_m"),
            "overall_max_m": val_raw.get("overall_max_m"),
            "surface_quality": val_raw.get("surface_quality_from_transcript"),
            "not_claimed": _l(val_raw.get("not_claimed")),
        }
    valid = (isinstance(out.get("validation"), dict)
             and out["validation"].get("valid") is True
             and out["validation"].get("file_verified") is True)
    probe_ok = isinstance(out.get("probe"), dict) and out["probe"].get("ok") is True
    out["status"] = "surface_mesh_validated" if valid else ("probe_ok_unvalidated" if probe_ok else "incomplete")
    out["ok"] = bool(valid or probe_ok)
    out["next_step"] = (
        "A2 volume mesh/boundary layers and A3 solve require separate explicit user approval; "
        "A1 produced a surface mesh only (no volume cells, no solve, no CL/CD).")
    return out


# ---------------------------------------------------------------------------
# ANSR A2 formal volume meshes + A3 local-engineering-feasibility acceptance
# ---------------------------------------------------------------------------
# Fixed allowlists only.  No path supplied by the HTTP request is used to open
# a file here; every path is assembled from these constants below the managed
# ANSR runs root and bounded with _load_small_json / explicit size checks.

_ANSR_A2_FORMAL: tuple[Dict[str, str], ...] = (
    {"key": "medium", "label": "stairstep2",
     "validation": "volume_validation_stairstep2.json",
     "mesh": "ansr_A_volume_stairstep2.msh.h5"},
    {"key": "coarse", "label": "local_coarse_v6",
     "validation": "volume_validation_local_coarse_v6.json",
     "mesh": "ansr_A_volume_local_coarse_v6.msh.h5"},
)
_ANSR_A2_ARTIFACTS = frozenset(
    {str(spec["validation"]) for spec in _ANSR_A2_FORMAL}
    | {"mesh/" + str(spec["mesh"]) for spec in _ANSR_A2_FORMAL}
)
_ANSR_A1_ROOT_JSON = frozenset({
    "workflow_probe.json", "ftm_surface_probe.json", "surface_validation.json",
})
_ANSR_HASH_LIMIT_BYTES = 256 * 1024 * 1024
_ANSR_SMALL_JSON_LIMIT = 512 * 1024

_ANSR_A3_ACCEPTANCE_FILE = "ansr_A_engineering_acceptance.json"
_ANSR_A3_ACCEPTANCE_SCHEMA = "ansr_a_engineering_acceptance_v1"
_ANSR_A3_ACCEPTED_STATUS = "local_engineering_feasibility_accepted"
_ANSR_A3_VALIDATION_LEVEL = "engineering_bounded_not_validation"
_ANSR_A3_ACCEPTANCE_DATE = "2026-12-19"
_ANSR_A3_ACCEPTANCE_LIMIT = 512 * 1024
_ANSR_A3_RUN_SPECS: Dict[str, tuple[tuple[str, int, int, int], ...]] = {
    # (file name, expected iterations in that segment, audited label offset,
    #  expected number of force-history points)
    "medium": (
        ("a3_first_result_stairstep2.json", 150, 0, 6),
        ("a3_continuation_stairstep2.json", 150, 0, 6),
        # The old continuation script wrote force_history.iteration as
        # 175..450 while the console proves the real global iterations are
        # 325..600.  +150 is applied in memory only; the JSON is never edited.
        ("a3_continuation2_stairstep2.json", 300, 150, 12),
    ),
    "coarse": (
        ("a3_first_result_local_coarse.json", 150, 0, 6),
        # Coarse continuation labels 175..600 are already real global ids.
        ("a3_continuation_local_coarse.json", 450, 0, 18),
    ),
}
_ANSR_A3_EXPECTED_CHECKPOINTS = [25 * i for i in range(1, 25)]
_ANSR_A3_POST_SPECS: Dict[str, tuple[str, str, str]] = {
    "medium": ("a3_postprocess_stairstep2.json",
               "ansr_A_stairstep2_cont2.cas.h5",
               "ansr_A_stairstep2_cont2.dat.h5"),
    "coarse": ("a3_postprocess_local_coarse.json",
               "ansr_A_local_coarse_cont.cas.h5",
               "ansr_A_local_coarse_cont.dat.h5"),
}
_ANSR_A3_FINAL_RESULT_FILES = {
    "medium": ("results/ansr_A_stairstep2_cont2.cas.h5",
               "results/ansr_A_stairstep2_cont2.dat.h5"),
    "coarse": ("results/ansr_A_local_coarse_cont.cas.h5",
               "results/ansr_A_local_coarse_cont.dat.h5"),
}
_ANSR_A3_EVIDENCE_FILES = (
    "A2/volume_validation_stairstep2.json",
    "A2/volume_validation_local_coarse_v6.json",
    "A3/a3_first_result_stairstep2.json",
    "A3/a3_continuation_stairstep2.json",
    "A3/a3_continuation2_stairstep2.json",
    "A3/a3_first_result_local_coarse.json",
    "A3/a3_continuation_local_coarse.json",
    "A3/a3_postprocess_stairstep2.json",
    "A3/a3_postprocess_local_coarse.json",
)
_ANSR_A3_ARTIFACTS = frozenset({
    _ANSR_A3_ACCEPTANCE_FILE,
    "a3_postprocess_stairstep2.json",
    "a3_postprocess_local_coarse.json",
    "a3_first_result_stairstep2.json",
    "a3_continuation_stairstep2.json",
    "a3_continuation2_stairstep2.json",
    "a3_first_result_local_coarse.json",
    "a3_continuation_local_coarse.json",
    "results/ansr_A_stairstep2_cont2.cas.h5",
    "results/ansr_A_stairstep2_cont2.dat.h5",
    "results/ansr_A_local_coarse_cont.cas.h5",
    "results/ansr_A_local_coarse_cont.dat.h5",
})
_ANSR_A3_RECORD_KEYS = frozenset({
    "schema_version", "case", "stage", "status", "validation_level",
    "accepted", "engineering_bounded", "not_strictly_converged",
    "strictly_converged", "convergence_claimed", "grid_independence_claimed",
    "gci_claimed", "theoretical_convergence",
    "statistical_stationarity_claimed", "time_average_validity_claimed",
    "guaranteed_error_le_5pct", "engineering_decision_by_user_2026-12-19",
    "user_acceptance_date", "scope", "acceptance_basis", "freeze",
    "mesh", "a3", "comparison", "caveats", "not_claimed", "evidence",
})
_ANSR_A3_RECORD_REQUIRED_TEXT = {
    "schema_version": _ANSR_A3_ACCEPTANCE_SCHEMA,
    "case": "A",
    "stage": _ANSR_A3_ACCEPTED_STATUS,
    "status": _ANSR_A3_ACCEPTED_STATUS,
    "validation_level": _ANSR_A3_VALIDATION_LEVEL,
    "user_acceptance_date": _ANSR_A3_ACCEPTANCE_DATE,
    "scope": "local_engineering_feasibility_only",
}
_ANSR_A3_RECORD_REQUIRED_BOOLS = {
    "accepted": True,
    "engineering_bounded": True,
    "not_strictly_converged": True,
    "strictly_converged": False,
    "convergence_claimed": False,
    "grid_independence_claimed": False,
    "gci_claimed": False,
    "theoretical_convergence": False,
    "statistical_stationarity_claimed": False,
    "time_average_validity_claimed": False,
    "guaranteed_error_le_5pct": False,
    "engineering_decision_by_user_2026-12-19": True,
}


def _is_finite_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _opt_float(value: Any) -> float | None:
    return float(value) if _is_finite_number(value) else None


def _opt_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _number_list3(value: Any) -> List[float] | None:
    if (isinstance(value, list) and len(value) >= 3
            and all(_is_finite_number(x) for x in value[:3])):
        return [float(x) for x in value[:3]]
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _sanitized_warning_list(raw: Any, limit: int = 16) -> List[str]:
    out: List[str] = []
    if isinstance(raw, list):
        for item in raw[:limit]:
            if isinstance(item, str) and item.strip():
                out.append(item.strip()[:300])
    return out


def _string_list(raw: Any, max_items: int = 64, max_len: int = 4000) -> List[str]:
    out: List[str] = []
    if isinstance(raw, list):
        for item in raw[:max_items]:
            if isinstance(item, str) and item.strip():
                out.append(item.strip()[:max_len])
    return out


def _bounded_json(value: Any, depth: int = 0, max_depth: int = 8,
                  max_items: int = 200, max_str: int = 4000) -> Any:
    """Make a bounded JSON-safe copy of a value read from an allowlisted file."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if not isinstance(value, float) or math.isfinite(value) else None
    if isinstance(value, str):
        return value[:max_str]
    if depth >= max_depth:
        return None
    if isinstance(value, list):
        return [_bounded_json(v, depth + 1, max_depth, max_items, max_str)
                for v in value[:max_items]]
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= max_items:
                break
            if isinstance(k, str):
                out[k[:120]] = _bounded_json(v, depth + 1, max_depth, max_items, max_str)
        return out
    return None


def _dig(data: Any, dotted: str) -> Any:
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _close_num(a: Any, b: Any, tol: float = 1e-6) -> bool:
    if not (_is_finite_number(a) and _is_finite_number(b)):
        return False
    fa, fb = float(a), float(b)
    return abs(fa - fb) <= max(1e-9, tol * max(1.0, abs(fa), abs(fb)))


def _ansr_a2_entry(a2_base: Path, spec: Dict[str, str]) -> Dict[str, Any]:
    """Read and independently re-verify one formal A2 volume-mesh validation."""
    val_name, mesh_name = spec["validation"], spec["mesh"]
    val_path = a2_base / val_name
    mesh_path = a2_base / "mesh" / mesh_name
    entry: Dict[str, Any] = {
        "key": spec["key"], "label": spec["label"], "found": False,
        "status": "not_recorded",
        "validation_file": val_name, "validation_path": str(val_path),
        "validation_error": None, "validation_bytes": None,
        "mesh_file": "mesh/" + mesh_name, "mesh_path": str(mesh_path),
        "units": None, "node_count": None, "face_count": None, "cell_count": None,
        "mesh_bytes": None, "mesh_sha256": None,
        "bounds_mm": None,
        "checks": {}, "required_checks_ok": False,
        "warnings": [], "fluent_vm_warnings": [],
        "file_verification": {
            "file_exists": False, "path_matches_allowlist": False,
            "size_bytes_now": None, "size_matches": False,
            "hash_recomputed": False, "sha256_now": None, "hash_matches": False,
        },
        "verified": False,
    }
    raw, err = _load_small_json(val_path, limit=4 * 1024 * 1024)
    if err:
        entry["validation_error"] = err
    if raw is None:
        return entry
    entry["found"] = True
    try:
        entry["validation_bytes"] = val_path.stat().st_size
    except OSError:
        pass
    if isinstance(raw.get("units"), str):
        entry["units"] = raw["units"][:32]
    for key in ("node_count", "face_count", "cell_count", "mesh_bytes"):
        entry[key] = _opt_int(raw.get(key))
    sha = raw.get("mesh_sha256")
    entry["mesh_sha256"] = sha.strip().upper() if isinstance(sha, str) else None
    bounds_raw = raw.get("bounds_mm") if isinstance(raw.get("bounds_mm"), dict) else {}
    bmin, bmax = _number_list3(bounds_raw.get("min")), _number_list3(bounds_raw.get("max"))
    entry["bounds_mm"] = {"min": bmin, "max": bmax} if bmin and bmax else None
    checks_raw = raw.get("checks") if isinstance(raw.get("checks"), dict) else {}
    checks: Dict[str, Any] = {}
    for k, v in list(checks_raw.items())[:32]:
        if not isinstance(k, str):
            continue
        if isinstance(v, bool):
            checks[k] = v
        elif isinstance(v, str):
            checks[k] = v[:200]
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            checks[k] = v if math.isfinite(float(v)) else None
    entry["checks"] = checks
    fluent_warnings = _sanitized_warning_list(raw.get("fluent_vm_warnings"))
    hdf5 = raw.get("hdf5_summary") if isinstance(raw.get("hdf5_summary"), dict) else {}
    hdf5_warnings = _sanitized_warning_list(hdf5.get("warnings"))
    entry["fluent_vm_warnings"] = fluent_warnings
    entry["warnings"] = list(dict.fromkeys(fluent_warnings + hdf5_warnings))[:16]
    # Positive gate: every recorded check is true, both critical checks are
    # explicitly present and true, and there are no recorded volume warnings.
    required = bool(
        checks and all(v is True for v in checks.values())
        and checks.get("valid_volume_mesh_for_A2") is True
        and checks.get("no_volume_mesh_warnings") is True
        and not entry["warnings"]
    )
    entry["required_checks_ok"] = required
    fv = entry["file_verification"]
    raw_path = raw.get("mesh_path")
    try:
        fv["path_matches_allowlist"] = bool(
            isinstance(raw_path, str) and raw_path.strip()
            and Path(raw_path).resolve() == mesh_path.resolve()
        )
    except (OSError, RuntimeError, ValueError):
        fv["path_matches_allowlist"] = False
    try:
        if mesh_path.is_file():
            fv["file_exists"] = True
            actual_size = mesh_path.stat().st_size
            fv["size_bytes_now"] = actual_size
            recorded_bytes = entry["mesh_bytes"]
            fv["size_matches"] = bool(
                recorded_bytes is not None and actual_size == recorded_bytes)
            recorded_sha = entry["mesh_sha256"]
            if fv["size_matches"] and isinstance(recorded_sha, str) and len(recorded_sha) == 64:
                if actual_size <= _ANSR_HASH_LIMIT_BYTES:
                    now_sha = _sha256_file(mesh_path)
                    fv["hash_recomputed"] = True
                    fv["sha256_now"] = now_sha
                    fv["hash_matches"] = bool(now_sha == recorded_sha)
                else:
                    fv["error"] = f"mesh too large to re-hash ({actual_size} bytes)"
            elif recorded_bytes is not None and not fv["size_matches"]:
                fv["error"] = "size mismatch; hash not recomputed"
    except OSError as exc:
        fv["error"] = f"{type(exc).__name__}: {exc}"
    file_ok = bool(
        fv["path_matches_allowlist"] and fv["file_exists"] and fv["size_matches"]
        and fv["hash_recomputed"] and fv["hash_matches"] and not fv.get("error")
    )
    verified = bool(required and file_ok)
    entry["verified"] = verified
    if verified:
        entry["status"] = "validated"
    elif entry["found"] and not file_ok:
        entry["status"] = "file_verification_failed"
    elif entry["found"]:
        entry["status"] = "recorded_with_caveats"
    return entry


def _ansr_a2_summary(a2_base: Path) -> Dict[str, Any]:
    """Read-only summary of the two formal A2 meshes (stairstep2 + coarse v6).

    Legacy/invalid meshes (stairstep1, uniform1, local_coarse v1..v5, old
    volume_validation_v2.json) are never read or promoted here.  Each formal
    entry is positive only when all checks, size, allowlisted path and
    recomputed SHA256 pass; the aggregate is positive only when both pass.
    """
    out: Dict[str, Any] = {
        "found": False, "status": "not_recorded", "verified": False,
        "all_formal_verified": False, "formal_mesh_count": 0,
        "formal_artifacts": sorted(_ANSR_A2_ARTIFACTS),
        "meshes": {}, "validation_path": None, "validation_error": None,
        "counts": {}, "checks": {}, "warnings": [], "fluent_task_warnings": [],
    }
    entries: Dict[str, Dict[str, Any]] = {}
    for spec in _ANSR_A2_FORMAL:
        try:
            entries[spec["key"]] = _ansr_a2_entry(a2_base, spec)
        except Exception as exc:  # noqa: BLE001 - malformed artifacts must not 500
            entries[spec["key"]] = {
                "key": spec["key"], "label": spec["label"], "found": False,
                "status": "recorded_with_caveats",
                "validation_file": spec["validation"],
                "validation_path": str(a2_base / spec["validation"]),
                "validation_error": f"{type(exc).__name__}: {exc}",
                "validation_bytes": None, "mesh_file": "mesh/" + spec["mesh"],
                "mesh_path": str(a2_base / "mesh" / spec["mesh"]),
                "units": None, "node_count": None, "face_count": None,
                "cell_count": None, "mesh_bytes": None, "mesh_sha256": None,
                "bounds_mm": None, "checks": {}, "required_checks_ok": False,
                "warnings": [], "fluent_vm_warnings": [],
                "file_verification": {
                    "file_exists": False, "path_matches_allowlist": False,
                    "size_bytes_now": None, "size_matches": False,
                    "hash_recomputed": False, "sha256_now": None,
                    "hash_matches": False,
                },
                "verified": False,
            }
    out["meshes"] = entries
    found = [e for e in entries.values() if e.get("found") is True]
    verified = [e for e in entries.values() if e.get("verified") is True]
    out["found"] = bool(found)
    out["formal_mesh_count"] = len(verified)
    out["all_formal_verified"] = len(verified) == len(_ANSR_A2_FORMAL)
    out["verified"] = bool(out["all_formal_verified"])
    if out["verified"]:
        out["status"] = "validated"
    elif not found:
        out["status"] = "not_recorded"
    elif any(e.get("status") == "file_verification_failed" for e in entries.values()):
        out["status"] = "file_verification_failed"
    else:
        out["status"] = "recorded_with_caveats"
    primary = entries["medium"] if entries["medium"].get("found") else (
        entries["coarse"] if entries["coarse"].get("found") else None)
    if primary is not None:
        out["validation_path"] = primary.get("validation_path")
        out["counts"] = {k: primary.get(k) for k in (
            "node_count", "face_count", "cell_count", "mesh_bytes", "mesh_sha256", "units")}
        out["checks"] = primary.get("checks") or {}
        out["warnings"] = list(primary.get("warnings") or [])
        out["fluent_task_warnings"] = list(primary.get("fluent_vm_warnings") or [])
    else:
        out["validation_path"] = entries["medium"]["validation_path"]
    errors: List[str] = []
    for entry in entries.values():
        err = entry.get("validation_error")
        if isinstance(err, str) and err and err not in errors:
            errors.append(err)
    out["validation_error"] = "; ".join(errors) if errors else None
    return out


def _ansr_a3_record_errors(record: Any) -> List[str]:
    """Validate the fixed whitelist/shape of the structured acceptance record."""
    errors: List[str] = []
    if not isinstance(record, dict):
        return ["acceptance record is not a JSON object"]
    unknown = sorted(set(record) - _ANSR_A3_RECORD_KEYS)
    if unknown:
        errors.append("unexpected acceptance fields: " + ", ".join(unknown[:12]))
    for key, expected in _ANSR_A3_RECORD_REQUIRED_TEXT.items():
        if record.get(key) != expected:
            errors.append(f"acceptance field {key} must be {expected!r}")
    for key, expected in _ANSR_A3_RECORD_REQUIRED_BOOLS.items():
        if record.get(key) is not expected:
            errors.append(f"acceptance field {key} must be {expected!r}")
    basis = record.get("acceptance_basis")
    if not isinstance(basis, str) or not basis.strip():
        errors.append("acceptance_basis must be a non-empty string")
    freeze = record.get("freeze")
    if not isinstance(freeze, dict):
        errors.append("freeze must be an object")
    else:
        if freeze.get("frozen_on") != _ANSR_A3_ACCEPTANCE_DATE:
            errors.append("freeze.frozen_on mismatch")
        if freeze.get("no_additional_local_iterations") is not True:
            errors.append("freeze.no_additional_local_iterations must be true")
    if not _string_list(record.get("caveats"), max_items=1):
        errors.append("caveats must be a non-empty list of strings")
    if not isinstance(record.get("not_claimed"), list):
        errors.append("not_claimed must be a list")
    if not isinstance(record.get("evidence"), list) or not record.get("evidence"):
        errors.append("evidence must be a non-empty list")
    for section in ("mesh", "a3", "comparison"):
        if not isinstance(record.get(section), dict):
            errors.append(f"{section} must be an object")
    if isinstance(record.get("mesh"), dict):
        for key in ("medium", "coarse"):
            if not isinstance(record["mesh"].get(key), dict):
                errors.append(f"mesh.{key} must be an object")
    if isinstance(record.get("a3"), dict):
        for key in ("medium", "coarse"):
            if not isinstance(record["a3"].get(key), dict):
                errors.append(f"a3.{key} must be an object")
    return errors[:24]


def _ansr_a3_read_runs(a3_base: Path, mesh_key: str) -> Dict[str, Any]:
    """Read the fixed A3 run records and rebuild the true global checkpoint series.

    Only small JSON records are opened.  For the medium continuation-2 record
    the documented +150 label offset is applied in memory (audited against the
    console); source files are never modified.
    """
    runs: List[Dict[str, Any]] = []
    series: List[tuple[int, float, float, float, float]] = []
    elapsed: List[float] = []
    errors: List[str] = []
    for fname, exp_iters, offset, exp_points in _ANSR_A3_RUN_SPECS[mesh_key]:
        path = a3_base / fname
        raw, err = _load_small_json(path, limit=_ANSR_SMALL_JSON_LIMIT)
        rec: Dict[str, Any] = {
            "file": fname, "found": raw is not None, "error": err,
            "ok": False, "iterations": None, "elapsed_s": None,
            "save_case_ok": False, "convergence_claimed": None,
            "force_history_points": 0, "label_offset_applied": offset,
        }
        if raw is None:
            errors.append(f"{fname}: {err or 'not found'}")
            runs.append(rec)
            continue
        rec["ok"] = raw.get("ok") is True
        save_case = raw.get("save_case") if isinstance(raw.get("save_case"), dict) else {}
        rec["save_case_ok"] = save_case.get("ok") is True
        rec["convergence_claimed"] = raw.get("convergence_claimed")
        iters = raw.get("iterations_done", raw.get("iterations_completed"))
        rec["iterations"] = _opt_int(iters)
        rec["elapsed_s"] = _opt_float(raw.get("elapsed_s"))
        if rec["elapsed_s"] is not None:
            elapsed.append(rec["elapsed_s"])
        if rec["ok"] is not True:
            errors.append(f"{fname}: ok is not true")
        if rec["save_case_ok"] is not True:
            errors.append(f"{fname}: save_case.ok is not true")
        if rec["convergence_claimed"] is not False:
            errors.append(f"{fname}: convergence_claimed is not false")
        if rec["iterations"] != exp_iters:
            errors.append(f"{fname}: iterations {rec['iterations']!r} != {exp_iters}")
        if rec["elapsed_s"] is None or rec["elapsed_s"] < 0:
            errors.append(f"{fname}: elapsed_s missing/invalid")
        history = raw.get("force_history") if isinstance(raw.get("force_history"), list) else []
        parsed = 0
        for idx, item in enumerate(history[:64]):
            if not isinstance(item, dict):
                errors.append(f"{fname}: force_history[{idx}] is not an object")
                continue
            it_raw = _opt_int(item.get("iteration"))
            forces = item.get("forces") if isinstance(item.get("forces"), dict) else {}
            cd = _opt_float(forces.get("CD"))
            cl = _opt_float(forces.get("CL"))
            fp = forces.get("net_pressure_N")
            fv = forces.get("net_viscous_N")
            fx_p = _opt_float(fp[0]) if isinstance(fp, list) and fp else None
            fx_v = _opt_float(fv[0]) if isinstance(fv, list) and fv else None
            if it_raw is None or cd is None or cl is None or fx_p is None or fx_v is None:
                errors.append(f"{fname}: force_history[{idx}] missing numeric iteration/CD/CL/pressure/viscous")
                continue
            series.append((it_raw + offset, cd, cl, fx_p, fx_v))
            parsed += 1
        rec["force_history_points"] = parsed
        if parsed != exp_points or len(history) != exp_points:
            errors.append(f"{fname}: force_history points {len(history)} (parsed {parsed}) != {exp_points}")
        runs.append(rec)
    series.sort(key=lambda row: row[0])
    got = [row[0] for row in series]
    if got != _ANSR_A3_EXPECTED_CHECKPOINTS:
        errors.append(f"{mesh_key}: real iteration checkpoints mismatch: {got}")
    ok = not errors and len(series) == len(_ANSR_A3_EXPECTED_CHECKPOINTS)
    total_elapsed = (round(sum(elapsed), 6)
                     if len(elapsed) == len(_ANSR_A3_RUN_SPECS[mesh_key]) else None)
    return {
        "ok": bool(ok), "series": series if ok else [], "points": series,
        "elapsed_s": elapsed, "total_elapsed_s": total_elapsed,
        "run_records": [spec[0] for spec in _ANSR_A3_RUN_SPECS[mesh_key]],
        "runs": runs, "errors": errors,
    }


def _ansr_a3_read_postprocess(a3_base: Path, mesh_key: str) -> Dict[str, Any]:
    """Read one fixed postprocess summary and extract only whitelisted values."""
    fname, exp_case, exp_data = _ANSR_A3_POST_SPECS[mesh_key]
    path = a3_base / fname
    raw, err = _load_small_json(path, limit=_ANSR_SMALL_JSON_LIMIT)
    summary: Dict[str, Any] = {
        "summary_file": fname, "status": None, "elapsed_s": None,
        "input_case": None, "input_data": None,
        "input_files_hashes_unchanged": False,
        "input_case_sha256": None, "input_data_sha256": None,
        "wall_zone": None, "reference": {}, "forces": {}, "moment": {},
        "y_plus": {}, "mass_flow": {}, "residue_after": [], "missing_items": [],
    }
    out: Dict[str, Any] = {
        "ok": False, "file": fname, "found": raw is not None, "error": err,
        "errors": [], "summary": summary,
    }
    if raw is None:
        out["errors"].append(err or "not found")
        return out
    errors: List[str] = out["errors"]

    def require(cond: bool, message: str) -> None:
        if not cond:
            errors.append(message)

    def dct(value: Any) -> Dict[str, Any]:
        return value if isinstance(value, dict) else {}

    summary["status"] = raw.get("status") if isinstance(raw.get("status"), str) else None
    summary["elapsed_s"] = _opt_float(raw.get("elapsed_s"))
    require(raw.get("status") == "complete" and raw.get("ok") is True
            and raw.get("complete") is True,
            "postprocess status/ok/complete is not complete")
    require(summary["elapsed_s"] is not None and summary["elapsed_s"] >= 0,
            "postprocess elapsed_s invalid")
    missing = raw.get("missing_items")
    summary["missing_items"] = _string_list(missing, max_items=32, max_len=200)
    require(isinstance(missing, list) and not missing, "postprocess missing_items not empty")

    files = dct(raw.get("files"))
    fc, fd = dct(files.get("case")), dct(files.get("data"))
    fc_name = Path(fc["path"]).name if isinstance(fc.get("path"), str) and fc["path"] else None
    fd_name = Path(fd["path"]).name if isinstance(fd.get("path"), str) and fd["path"] else None
    summary["input_case"], summary["input_data"] = fc_name, fd_name
    require(fc_name == exp_case and fd_name == exp_data,
            "postprocess input file names mismatch")
    unchanged = fc.get("sha256_unchanged") is True and fd.get("sha256_unchanged") is True
    summary["input_files_hashes_unchanged"] = bool(unchanged)
    require(unchanged, "postprocess input sha256 not unchanged")
    for target, meta in (("input_case_sha256", fc), ("input_data_sha256", fd)):
        sha = meta.get("sha256_after")
        if isinstance(sha, str) and len(sha.strip()) == 64:
            summary[target] = sha.strip().upper()

    wall = dct(raw.get("wall"))
    zone = wall.get("zone") if isinstance(wall.get("zone"), str) else None
    summary["wall_zone"] = zone
    require(zone == "ansr_sb.1:fluid-region-1", "postprocess wall zone mismatch")

    ref = dct(dct(raw.get("contract")).get("reference"))
    ref_out: Dict[str, Any] = {}
    for key in ("mach", "temperature_K", "velocity_m_s", "density_kg_m3",
                "dynamic_pressure_Pa", "area_m2", "q_times_area_N",
                "roll_reference_length_m"):
        ref_out[key] = _opt_float(ref.get(key))
    summary["reference"] = ref_out
    require(all(v is not None for v in ref_out.values()),
            "postprocess reference values missing")
    q_area = ref_out.get("q_times_area_N")
    if (ref_out.get("dynamic_pressure_Pa") is not None and ref_out.get("area_m2") is not None
            and q_area is not None):
        require(abs(ref_out["dynamic_pressure_Pa"] * ref_out["area_m2"] - q_area)
                <= 1e-6 * max(1.0, abs(q_area)),
                "postprocess dynamic_pressure*area inconsistent with q_times_area_N")

    forces = dct(wall.get("forces"))
    p3 = _number_list3(forces.get("pressure_force_N"))
    v3 = _number_list3(forces.get("viscous_force_N"))
    t3 = _number_list3(forces.get("total_force_N"))
    f_cd, f_cl = _opt_float(forces.get("CD")), _opt_float(forces.get("CL"))
    cdp = p3[0] / q_area if p3 and q_area else None
    cdv = v3[0] / q_area if v3 and q_area else None
    summary["forces"] = {
        "cd": f_cd, "cl": f_cl, "cd_pressure": cdp, "cd_viscous": cdv,
        "pressure_force_N": p3, "viscous_force_N": v3, "total_force_N": t3,
    }
    require(all(v is not None for v in (f_cd, f_cl, cdp, cdv, p3, v3, t3)),
            "postprocess force values missing")
    if f_cd is not None and cdp is not None and cdv is not None:
        require(abs(f_cd - (cdp + cdv)) <= 1e-8 * max(1.0, abs(f_cd)),
                "postprocess CD pressure+viscous mismatch")
        require(forces.get("total_equals_pressure_plus_viscous") is True,
                "postprocess force decomposition flag not true")

    moment = dct(wall.get("moment"))
    moment_units_raw = moment.get("units")
    moment_units = moment_units_raw if isinstance(moment_units_raw, str) else (
        moment_units_raw.get("total") if isinstance(moment_units_raw, dict)
        and isinstance(moment_units_raw.get("total"), str) else None)
    m_out = {
        "axis": moment.get("axis_name") if isinstance(moment.get("axis_name"), str) else None,
        "units": moment_units,
        "mx_total_nm": _opt_float(moment.get("Mx_Nm")),
        "mx_pressure_nm": _opt_float(moment.get("Mx_pressure_Nm")),
        "mx_viscous_nm": _opt_float(moment.get("Mx_viscous_Nm")),
        "c_roll": _opt_float(moment.get("C_roll_about_x_axis")),
        "c_roll_pressure": _opt_float(moment.get("C_roll_pressure_about_x_axis")),
        "c_roll_viscous": _opt_float(moment.get("C_roll_viscous_about_x_axis")),
    }
    summary["moment"] = m_out
    require(m_out["axis"] == "+X", "postprocess moment axis is not +X")
    require(all(m_out[k] is not None for k in (
        "mx_total_nm", "mx_pressure_nm", "mx_viscous_nm", "c_roll",
        "c_roll_pressure", "c_roll_viscous")),
        "postprocess moment values missing")
    require(moment.get("total_equals_pressure_plus_viscous") is True,
            "postprocess moment decomposition flag not true")
    require(moment.get("no_sign_flip") is True, "postprocess moment no_sign_flip not true")

    yp = dct(wall.get("y_plus"))
    aw, fm = dct(yp.get("area_weighted_avg")), dct(yp.get("facet_max"))
    dist = dct(yp.get("distribution"))
    y_out = {
        "units": yp.get("units") if isinstance(yp.get("units"), str) else None,
        "area_weighted_avg": _opt_float(aw.get("value")),
        "facet_max": _opt_float(fm.get("value")),
        "distribution": (dist.get("status") if isinstance(dist.get("status"), str) else "unmeasured"),
    }
    summary["y_plus"] = y_out
    require(y_out["area_weighted_avg"] is not None and y_out["facet_max"] is not None,
            "postprocess y+ values missing")
    require(aw.get("status") == "measured" and fm.get("status") == "measured",
            "postprocess y+ not measured")

    mf = dct(raw.get("mass_flow"))
    rel = _opt_float(mf.get("relative_mass_imbalance"))
    algebraic_sum = _opt_float(mf.get("farfield_algebraic_sum_kg_s"))
    abs_zone_sum = _opt_float(mf.get("farfield_abs_zone_sum_kg_s"))
    imbalance_abs = _opt_float(mf.get("mass_imbalance_abs_kg_s"))
    ref_flow = None
    if all(ref_out.get(k) is not None for k in ("density_kg_m3", "velocity_m_s", "area_m2")):
        ref_flow = (float(ref_out["density_kg_m3"]) * float(ref_out["velocity_m_s"])
                    * float(ref_out["area_m2"]))
    ref_ratio = (imbalance_abs / ref_flow
                 if imbalance_abs is not None and ref_flow else None)
    mf_out = {
        "units": mf.get("units") if isinstance(mf.get("units"), str) else None,
        "domain": mf.get("domain") if isinstance(mf.get("domain"), str) else None,
        "farfield_algebraic_sum_kg_s": algebraic_sum,
        "farfield_abs_zone_sum_kg_s": abs_zone_sum,
        "imbalance_abs_kg_s": imbalance_abs,
        "reference_flow_kg_s": ref_flow,
        "abs_net_imbalance_reference_ratio": ref_ratio,
        "abs_net_imbalance_reference_pct": ref_ratio * 100.0 if ref_ratio is not None else None,
        "conservation_verified": False,
        "relative_imbalance": rel,
        "relative_imbalance_pct": rel * 100.0 if rel is not None else None,
        "relative_imbalance_diagnostic_only": True,
    }
    summary["mass_flow"] = mf_out
    require(mf.get("status") == "measured", "postprocess mass flow not measured")
    require(all(mf_out[k] is not None for k in (
        "farfield_algebraic_sum_kg_s", "farfield_abs_zone_sum_kg_s",
        "imbalance_abs_kg_s", "reference_flow_kg_s",
        "abs_net_imbalance_reference_ratio", "abs_net_imbalance_reference_pct",
        "relative_imbalance", "relative_imbalance_pct")),
        "postprocess mass flow values missing")
    if (algebraic_sum is not None and imbalance_abs is not None
            and abs_zone_sum is not None and abs_zone_sum > 0):
        require(abs(abs(algebraic_sum) - imbalance_abs)
                <= 1e-9 * max(1.0, abs(algebraic_sum)),
                "postprocess mass imbalance absolute value inconsistent with algebraic sum")
        if rel is not None:
            require(abs(imbalance_abs / abs_zone_sum - rel)
                    <= 1e-9 * max(1.0, rel),
                    "postprocess relative_mass_imbalance inconsistent with its abs-zone denominator")
    if ref_flow is not None and q_area is not None and ref_out.get("velocity_m_s"):
        require(abs(ref_flow - 2.0 * q_area / ref_out["velocity_m_s"])
                <= 1e-8 * max(1.0, abs(ref_flow)),
                "postprocess reference rho*V*A inconsistent with 2*q_times_area_N/V")

    cleanup = dct(raw.get("cleanup"))
    observed = dct(cleanup.get("residue_after_observed"))
    residue = observed.get("value")
    summary["residue_after"] = _bounded_json(residue, max_items=32, max_str=200) \
        if isinstance(residue, list) else []
    require(isinstance(residue, list) and len(residue) == 0,
            "postprocess residue_after_observed not empty")
    out["ok"] = not errors
    return out


def _ansr_a3_summary(a3_base: Path,
                     a2_summary: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Read-only verification of the A3 local-engineering acceptance record.

    The record is only positive when:
      * its fixed whitelist schema/status/date/not-strictly-converged fields pass;
      * both formal A2 meshes re-verify (size + SHA256 + checks + no warnings);
      * all fixed A3 run records rebuild 24 true checkpoints 25..600 (with the
        audited +150 label correction for medium continuation-2 only);
      * the fixed postprocess summaries re-extract CD/CL, roll moment, y+ and
        mass flow and remain complete/read-only (input hashes unchanged);
      * the recorded window means/diffs, single-point metrics and elapsed
        totals match the recomputed values; and
      * every small evidence file hash in the record matches disk.
    No solver is launched and no file is written or modified.
    """
    accept_path = a3_base / _ANSR_A3_ACCEPTANCE_FILE
    accept_exists = False
    try:
        accept_exists = accept_path.exists()
    except OSError:
        accept_exists = False
    record, rec_err = _load_small_json(accept_path, limit=_ANSR_A3_ACCEPTANCE_LIMIT)
    out: Dict[str, Any] = {
        "found": record is not None,
        "status": "not_recorded",
        "acceptance_path": str(accept_path),
        "acceptance_error": rec_err,
        "summary_path": str(accept_path),
        "summary_error": rec_err,
        "recorded_status": None,
        "accepted": False,
        "engineering_bounded": False,
        "validation_level": None,
        "not_strictly_converged": None,
        "strictly_converged": None,
        "convergence_claimed": False,
        "theoretical_convergence": None,
        "statistical_stationarity_claimed": None,
        "time_average_validity_claimed": None,
        "guaranteed_error_le_5pct": None,
        "engineering_decision_by_user_2026-12-19": None,
        "user_acceptance_date": None,
        "scope": None,
        "acceptance_basis": None,
        "freeze": {},
        "caveats": [],
        "not_claimed": [],
        "mesh": {},
        "comparison": {},
        "results": {"medium": {}, "coarse": {}},
        "verification": {
            "ok": False, "record_valid": False, "evidence_ok": False,
            "record_errors": [], "checks": {}, "mismatches": [],
        },
        # Legacy-compatible summary keys (no longer sourced from the deleted
        # first_result_summary.json); values are the verified/bounded ones.
        "solver_run_completed": False,
        "iterations_completed": None,
        "final_residuals": None,
        "coefficients": {},
        "force_history": None,
        "cleanup": {},
    }
    if record is None:
        # A present-but-unreadable/malformed acceptance record is NOT "not
        # recorded": it is a red acceptance-unverified state so stale A2/A1
        # positives cannot mask it.  Only a truly missing file stays
        # not_recorded.
        if accept_exists or rec_err:
            message = rec_err or "acceptance record could not be read"
            out["found"] = True
            out["status"] = "acceptance_unverified"
            out["acceptance_error"] = message
            out["summary_error"] = message
            out["accepted"] = False
            out["engineering_bounded"] = False
            out["verification"] = {
                "ok": False, "record_valid": False, "evidence_ok": False,
                "record_errors": [message], "checks": {}, "mismatches": [message],
            }
            out["caveats"] = [
                "验收记录存在但无法读取/畸形（验收记录未通过只读复核，不得作为通过展示）："
                + message
            ]
        return out

    recorded_status = record.get("status")
    out["recorded_status"] = recorded_status if isinstance(recorded_status, str) else None
    record_errors = _ansr_a3_record_errors(record)
    if a2_summary is None:
        try:
            a2_summary = _ansr_a2_summary(a3_base.parent / "A2") \
                if a3_base.name == "A3" else {"verified": False, "meshes": {}}
        except Exception:  # noqa: BLE001
            a2_summary = {"verified": False, "meshes": {}}
    if not isinstance(a2_summary, dict):
        a2_summary = {"verified": False, "meshes": {}}

    run_info = {key: _ansr_a3_read_runs(a3_base, key) for key in ("medium", "coarse")}
    post_info = {key: _ansr_a3_read_postprocess(a3_base, key) for key in ("medium", "coarse")}

    checks_names = ("a2_formal_meshes", "run_records", "postprocess",
                    "comparison", "evidence_hashes")
    checks: Dict[str, bool] = {name: True for name in checks_names}
    mismatches: List[str] = []

    def bad(check: str, message: str) -> None:
        if check in checks:
            checks[check] = False
        if len(mismatches) < 60:
            mismatches.append(message)

    def cmp_num(check: str, label: str, recorded: Any, computed: Any,
                tol: float = 1e-6) -> None:
        if computed is None or not _close_num(recorded, computed, tol):
            bad(check, f"{label}: recorded={recorded!r} computed={computed!r}")

    def cmp_exact(check: str, label: str, recorded: Any, computed: Any) -> None:
        if recorded != computed:
            bad(check, f"{label}: recorded={recorded!r} computed={computed!r}")

    def cmp_bool(check: str, label: str, recorded: Any, computed: Any) -> None:
        if not (isinstance(recorded, bool) and recorded is computed):
            bad(check, f"{label}: recorded={recorded!r} computed={computed!r}")

    def cmp_mapping(check: str, prefix: str, recorded: Any, computed: Any) -> None:
        if not isinstance(recorded, dict) or not isinstance(computed, dict):
            bad(check, f"{prefix}: recorded or recomputed mapping missing")
            return
        for key, cv in computed.items():
            rv = recorded.get(key)
            label = f"{prefix}.{key}"
            if isinstance(cv, bool):
                cmp_bool(check, label, rv, cv)
            elif isinstance(cv, (int, float)) and not isinstance(cv, bool):
                cmp_num(check, label, rv, cv)
            elif isinstance(cv, list):
                cmp_exact(check, label, rv, cv)
            else:
                cmp_exact(check, label, rv, cv)

    # ---- A2 formal meshes vs record.mesh ------------------------------------
    rec_mesh = record.get("mesh") if isinstance(record.get("mesh"), dict) else {}
    rec_a3 = record.get("a3") if isinstance(record.get("a3"), dict) else {}
    a2_ok = a2_summary.get("verified") is True
    if not a2_ok:
        bad("a2_formal_meshes",
            "A2 formal meshes are not both verified (size/SHA256/checks/no_volume_mesh_warnings)")
    a2_meshes = a2_summary.get("meshes") if isinstance(a2_summary.get("meshes"), dict) else {}
    for key in ("medium", "coarse"):
        rm = rec_mesh.get(key) if isinstance(rec_mesh.get(key), dict) else None
        am = a2_meshes.get(key) if isinstance(a2_meshes.get(key), dict) else None
        if not isinstance(rm, dict) or not isinstance(am, dict):
            bad("a2_formal_meshes", f"mesh.{key}: record/A2 summary missing")
            continue
        cmp_exact("a2_formal_meshes", f"mesh.{key}.bytes", rm.get("bytes"), am.get("mesh_bytes"))
        rec_sha = rm.get("sha256").strip().upper() if isinstance(rm.get("sha256"), str) else None
        cmp_exact("a2_formal_meshes", f"mesh.{key}.sha256", rec_sha, am.get("mesh_sha256"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.cells", rm.get("cells"), am.get("cell_count"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.nodes", rm.get("nodes"), am.get("node_count"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.faces", rm.get("faces"), am.get("face_count"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.units", rm.get("units"), am.get("units"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.file", rm.get("file"),
                  "A2/" + str(am.get("mesh_file") or ""))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.validation_file",
                  rm.get("validation_file"),
                  "A2/" + str(am.get("validation_file") or ""))
        cmp_bool("a2_formal_meshes", f"mesh.{key}.verified", am.get("verified"), True)
        cmp_bool("a2_formal_meshes", f"mesh.{key}.valid_volume_mesh_for_A2",
                 rm.get("valid_volume_mesh_for_A2"), True)
        cmp_bool("a2_formal_meshes", f"mesh.{key}.no_volume_mesh_warnings",
                 rm.get("no_volume_mesh_warnings"), True)
        cmp_bool("a2_formal_meshes", f"mesh.{key}.checks_all_true",
                 rm.get("checks_all_true"), am.get("required_checks_ok"))
        rec_bounds = rm.get("bounds_mm") if isinstance(rm.get("bounds_mm"), dict) else {}
        a2_bounds = am.get("bounds_mm") if isinstance(am.get("bounds_mm"), dict) else {}
        cmp_exact("a2_formal_meshes", f"mesh.{key}.bounds_mm.min",
                  rec_bounds.get("min"), a2_bounds.get("min"))
        cmp_exact("a2_formal_meshes", f"mesh.{key}.bounds_mm.max",
                  rec_bounds.get("max"), a2_bounds.get("max"))
        rec_warnings = rm.get("fluent_vm_warnings")
        cmp_exact("a2_formal_meshes", f"mesh.{key}.fluent_vm_warnings",
                  rec_warnings, am.get("fluent_vm_warnings"))
        fc, sc, cc = rm.get("fluid_cells"), rm.get("solid_cells"), rm.get("cells")
        if not (all(_opt_int(x) is not None for x in (fc, sc, cc)) and fc + sc == cc):
            bad("a2_formal_meshes", f"mesh.{key}.fluid_cells+solid_cells != cells")

    # ---- A3 run records vs record.a3 ---------------------------------------
    for key in ("medium", "coarse"):
        ri, pi = run_info[key], post_info[key]
        ra = rec_a3.get(key) if isinstance(rec_a3.get(key), dict) else None
        if not ri["ok"]:
            bad("run_records", f"a3.{key} run records invalid: " + "; ".join(ri["errors"][:4]))
        if ra is None:
            bad("run_records", f"a3.{key} missing in record")
            continue
        cmp_bool("run_records", f"a3.{key}.runs_ok", ra.get("runs_ok"), ri["ok"])
        cmp_exact("run_records", f"a3.{key}.run_records",
                  ra.get("run_records"), ri["run_records"])
        cmp_num("run_records", f"a3.{key}.total_elapsed_s",
                ra.get("total_elapsed_s"), ri["total_elapsed_s"], 1e-6)
        rec_elapsed = ra.get("run_elapsed_s")
        if not (isinstance(rec_elapsed, list) and len(rec_elapsed) == len(ri["elapsed_s"])):
            bad("run_records", f"a3.{key}.run_elapsed_s length mismatch")
        else:
            for idx, (recorded_val, computed_val) in enumerate(zip(rec_elapsed, ri["elapsed_s"])):
                cmp_num("run_records", f"a3.{key}.run_elapsed_s[{idx}]",
                        recorded_val, computed_val, 1e-9)
        cmp_exact("run_records", f"a3.{key}.iterations_completed",
                  ra.get("iterations_completed"), 600 if ri["ok"] else None)
        cmp_bool("run_records", f"a3.{key}.convergence_claimed",
                 ra.get("convergence_claimed"), False)
        exp_case, exp_data = _ANSR_A3_FINAL_RESULT_FILES[key]
        cmp_exact("run_records", f"a3.{key}.final_result_case",
                  ra.get("final_result_case"), exp_case)
        cmp_exact("run_records", f"a3.{key}.final_result_data",
                  ra.get("final_result_data"), exp_data)
        fi = ra.get("final_iterate") if isinstance(ra.get("final_iterate"), dict) else {}
        if ri["ok"]:
            last = ri["series"][-1]
            cmp_exact("run_records", f"a3.{key}.final_iterate.iteration",
                      fi.get("iteration"), last[0])
            cmp_num("run_records", f"a3.{key}.final_iterate.cd", fi.get("cd"), last[1], 1e-8)
            cmp_num("run_records", f"a3.{key}.final_iterate.cl", fi.get("cl"), last[2], 1e-8)
        else:
            bad("run_records", f"a3.{key}.final_iterate cannot be verified")
        a2_cells = a2_meshes.get(key, {}).get("cell_count") \
            if isinstance(a2_meshes.get(key), dict) else None
        cmp_exact("run_records", f"a3.{key}.cells", ra.get("cells"), a2_cells)
        if key == "medium":
            lc = ra.get("force_history_label_correction")
            if not (isinstance(lc, dict)
                    and lc.get("file") == "a3_continuation2_stairstep2.json"
                    and lc.get("offset_added") == 150
                    and lc.get("raw_range") == [175, 450]
                    and lc.get("real_range") == [325, 600]):
                bad("run_records", "a3.medium.force_history_label_correction missing/invalid")
        elif ra.get("force_history_label_correction") not in (None, {}):
            bad("run_records", "a3.coarse unexpected force_history_label_correction")

        # ---- postprocess subtree of this mesh ------------------------------
        ps = pi["summary"]
        if not pi["ok"]:
            bad("postprocess", f"postprocess.{key} invalid: " + "; ".join(pi["errors"][:4]))
        rp = ra.get("postprocess") if isinstance(ra.get("postprocess"), dict) else None
        if rp is None:
            bad("postprocess", f"postprocess.{key} missing in record")
            continue
        scalar_paths = (
            "status", "elapsed_s", "input_case", "input_data",
            "input_files_hashes_unchanged", "input_case_sha256",
            "input_data_sha256", "wall_zone",
            "reference.mach", "reference.temperature_K", "reference.velocity_m_s",
            "reference.density_kg_m3", "reference.dynamic_pressure_Pa",
            "reference.area_m2", "reference.q_times_area_N",
            "reference.roll_reference_length_m",
            "forces.cd", "forces.cl", "forces.cd_pressure", "forces.cd_viscous",
            "moment.axis", "moment.units", "moment.mx_total_nm",
            "moment.mx_pressure_nm", "moment.mx_viscous_nm",
            "moment.c_roll", "moment.c_roll_pressure", "moment.c_roll_viscous",
            "y_plus.units", "y_plus.area_weighted_avg", "y_plus.facet_max",
            "y_plus.distribution",
            "mass_flow.units", "mass_flow.domain",
            "mass_flow.farfield_algebraic_sum_kg_s",
            "mass_flow.farfield_abs_zone_sum_kg_s",
            "mass_flow.imbalance_abs_kg_s",
            "mass_flow.reference_flow_kg_s",
            "mass_flow.abs_net_imbalance_reference_ratio",
            "mass_flow.abs_net_imbalance_reference_pct",
            "mass_flow.conservation_verified",
            "mass_flow.relative_imbalance", "mass_flow.relative_imbalance_pct",
            "mass_flow.relative_imbalance_diagnostic_only",
        )
        prefix = f"postprocess.{key}"
        for path in scalar_paths:
            rv, cv = _dig(rp, path), _dig(ps, path)
            label = f"{prefix}.{path}"
            if isinstance(cv, bool):
                cmp_bool("postprocess", label, rv, cv)
            elif isinstance(cv, (int, float)) and not isinstance(cv, bool):
                cmp_num("postprocess", label, rv, cv)
            else:
                cmp_exact("postprocess", label, rv, cv)
        for vec_path in ("forces.pressure_force_N", "forces.viscous_force_N",
                         "forces.total_force_N"):
            rv, cv = _dig(rp, vec_path), _dig(ps, vec_path)
            if not (isinstance(rv, list) and isinstance(cv, list) and len(rv) == len(cv) == 3):
                bad("postprocess", f"{prefix}.{vec_path} vector mismatch")
            else:
                for idx, (a_val, b_val) in enumerate(zip(rv, cv)):
                    cmp_num("postprocess", f"{prefix}.{vec_path}[{idx}]",
                            a_val, b_val, 1e-9)
        cmp_exact("postprocess", f"{prefix}.residue_after", rp.get("residue_after"), [])
        cmp_exact("postprocess", f"{prefix}.missing_items", rp.get("missing_items"), [])

    # ---- recompute comparison from run histories + postprocess ------------
    med_series = run_info["medium"]["series"] if run_info["medium"]["ok"] else []
    coa_series = run_info["coarse"]["series"] if run_info["coarse"]["ok"] else []
    pm = post_info["medium"]["summary"]
    pc = post_info["coarse"]["summary"]
    q_area_med = _opt_float(_dig(pm, "reference.q_times_area_N"))
    q_area_coa = _opt_float(_dig(pc, "reference.q_times_area_N"))
    q_area = q_area_med if q_area_med is not None else 20054.279286884237
    if (q_area_med is None or q_area_coa is None
            or not _close_num(q_area_med, q_area_coa, 1e-9)):
        bad("comparison", "postprocess q_times_area_N missing/inconsistent between meshes")

    def _mean(rows: List[tuple[int, float, float, float, float]], idx: int) -> float:
        return sum(float(row[idx]) for row in rows) / len(rows)

    computed_windows: Dict[str, Dict[str, Any]] = {}
    if med_series and coa_series:
        for wkey, count in (("last_100", 4), ("last_150", 6), ("last_300", 12)):
            if len(med_series) < count or len(coa_series) < count:
                continue
            mw, cw = med_series[-count:], coa_series[-count:]
            med_cd, coa_cd = _mean(mw, 1), _mean(cw, 1)
            med_cl, coa_cl = _mean(mw, 2), _mean(cw, 2)
            med_cdp, coa_cdp = _mean(mw, 3) / q_area, _mean(cw, 3) / q_area
            med_cdv, coa_cdv = _mean(mw, 4) / q_area, _mean(cw, 4) / q_area
            d_cd = abs(coa_cd - med_cd) / med_cd * 100.0
            d_p = abs(coa_cdp - med_cdp) / med_cdp * 100.0
            d_v = abs(coa_cdv - med_cdv) / med_cdv * 100.0
            computed_windows[wkey] = {
                "checkpoints": [row[0] for row in mw],
                "medium_mean_cd": med_cd, "coarse_mean_cd": coa_cd,
                "relative_diff_cd_pct": d_cd, "cd_within_5pct": d_cd <= 5.0,
                "medium_mean_cl": med_cl, "coarse_mean_cl": coa_cl,
                "mean_cl_abs_diff": abs(coa_cl - med_cl),
                "medium_mean_cd_pressure": med_cdp,
                "coarse_mean_cd_pressure": coa_cdp,
                "pressure_relative_diff_pct": d_p, "pressure_within_5pct": d_p <= 5.0,
                "medium_mean_cd_viscous": med_cdv,
                "coarse_mean_cd_viscous": coa_cdv,
                "viscous_relative_diff_pct": d_v, "viscous_within_5pct": d_v <= 5.0,
            }
    else:
        bad("comparison", "run histories unavailable; window comparison cannot be recomputed")

    computed_final: Dict[str, Any] | None = None
    if q_area:
        p_med_f = pm.get("forces") if isinstance(pm.get("forces"), dict) else {}
        p_coa_f = pc.get("forces") if isinstance(pc.get("forces"), dict) else {}
        need = ("cd", "cl", "cd_pressure", "cd_viscous")
        if all(p_med_f.get(k) is not None and p_coa_f.get(k) is not None for k in need):
            d_cd = abs(p_coa_f["cd"] - p_med_f["cd"]) / p_med_f["cd"] * 100.0
            d_p = abs(p_coa_f["cd_pressure"] - p_med_f["cd_pressure"]) / p_med_f["cd_pressure"] * 100.0
            d_v = abs(p_coa_f["cd_viscous"] - p_med_f["cd_viscous"]) / p_med_f["cd_viscous"] * 100.0
            computed_final = {
                "basis": "600 次保存态后处理末点（重新加载 case/data；与末次 force_history 检查点 CD 差约 2–4e-6）",
                "iteration": 600,
                "medium_cd": p_med_f["cd"], "coarse_cd": p_coa_f["cd"],
                "relative_diff_cd_pct": d_cd, "cd_within_5pct": d_cd <= 5.0,
                "medium_cl": p_med_f["cl"], "coarse_cl": p_coa_f["cl"],
                "cl_abs_diff": abs(p_coa_f["cl"] - p_med_f["cl"]),
                "medium_cd_pressure": p_med_f["cd_pressure"],
                "coarse_cd_pressure": p_coa_f["cd_pressure"],
                "pressure_relative_diff_pct": d_p, "pressure_within_5pct": d_p <= 5.0,
                "medium_cd_viscous": p_med_f["cd_viscous"],
                "coarse_cd_viscous": p_coa_f["cd_viscous"],
                "viscous_relative_diff_pct": d_v, "viscous_within_5pct": d_v <= 5.0,
            }
        else:
            bad("comparison", "postprocess forces unavailable; final point cannot be recomputed")
    else:
        bad("comparison", "q_times_area_N unavailable; final point cannot be recomputed")

    def _cmp_optional_map(prefix: str, recorded: Any, computed: Any) -> None:
        if computed is None:
            bad("comparison", f"{prefix}: recomputation failed")
            return
        cmp_mapping("comparison", prefix, recorded, computed)

    rec_cmp = record.get("comparison") if isinstance(record.get("comparison"), dict) else {}
    rec_wins = rec_cmp.get("windows") if isinstance(rec_cmp.get("windows"), dict) else {}
    for wkey in ("last_100", "last_150", "last_300"):
        _cmp_optional_map(f"comparison.windows.{wkey}",
                          rec_wins.get(wkey), computed_windows.get(wkey))
    _cmp_optional_map("comparison.final_point",
                      rec_cmp.get("final_point"), computed_final)

    computed_sens: Dict[str, float] | None = None
    if computed_final is not None and len(computed_windows) == 3:
        all_diffs = [computed_windows[k]["relative_diff_cd_pct"]
                     for k in ("last_100", "last_150", "last_300")]
        all_diffs.append(computed_final["relative_diff_cd_pct"])
        computed_sens = {
            "cd_relative_diff_pct_min": min(all_diffs),
            "cd_relative_diff_pct_max": max(all_diffs),
        }
    _cmp_optional_map("comparison.window_sensitivity",
                      rec_cmp.get("window_sensitivity"), computed_sens)

    pm_m = pm.get("moment") if isinstance(pm.get("moment"), dict) else {}
    pc_m = pc.get("moment") if isinstance(pc.get("moment"), dict) else {}
    computed_roll: Dict[str, Any] | None = None
    if all(pm_m.get(k) is not None and pc_m.get(k) is not None for k in
           ("mx_total_nm", "mx_pressure_nm", "mx_viscous_nm", "c_roll")):
        computed_roll = {
            "medium_mx_nm": pm_m["mx_total_nm"], "coarse_mx_nm": pc_m["mx_total_nm"],
            "medium_mx_pressure_nm": pm_m["mx_pressure_nm"],
            "coarse_mx_pressure_nm": pc_m["mx_pressure_nm"],
            "medium_mx_viscous_nm": pm_m["mx_viscous_nm"],
            "coarse_mx_viscous_nm": pc_m["mx_viscous_nm"],
            "pressure_mx_sign_flipped":
                (pm_m["mx_pressure_nm"] < 0) != (pc_m["mx_pressure_nm"] < 0),
            "medium_c_roll": pm_m["c_roll"], "coarse_c_roll": pc_m["c_roll"],
            "coarse_vs_medium_c_roll_pct": (pc_m["c_roll"] / pm_m["c_roll"] - 1.0) * 100.0,
        }
    _cmp_optional_map("comparison.roll", rec_cmp.get("roll"), computed_roll)

    pm_y = pm.get("y_plus") if isinstance(pm.get("y_plus"), dict) else {}
    pc_y = pc.get("y_plus") if isinstance(pc.get("y_plus"), dict) else {}
    computed_yp: Dict[str, Any] | None = None
    if all(pm_y.get(k) is not None and pc_y.get(k) is not None for k in
           ("area_weighted_avg", "facet_max")):
        computed_yp = {
            "medium_area_weighted_avg": pm_y["area_weighted_avg"],
            "coarse_area_weighted_avg": pc_y["area_weighted_avg"],
            "coarse_vs_medium_avg_pct":
                (pc_y["area_weighted_avg"] / pm_y["area_weighted_avg"] - 1.0) * 100.0,
            "medium_facet_max": pm_y["facet_max"],
            "coarse_facet_max": pc_y["facet_max"],
            "coarse_vs_medium_max_pct":
                (pc_y["facet_max"] / pm_y["facet_max"] - 1.0) * 100.0,
        }
    _cmp_optional_map("comparison.y_plus", rec_cmp.get("y_plus"), computed_yp)

    pm_mf = pm.get("mass_flow") if isinstance(pm.get("mass_flow"), dict) else {}
    pc_mf = pc.get("mass_flow") if isinstance(pc.get("mass_flow"), dict) else {}
    computed_mf: Dict[str, Any] | None = None
    if all(pm_mf.get(k) is not None and pc_mf.get(k) is not None for k in
           ("farfield_algebraic_sum_kg_s", "farfield_abs_zone_sum_kg_s",
            "imbalance_abs_kg_s", "reference_flow_kg_s",
            "abs_net_imbalance_reference_ratio",
            "abs_net_imbalance_reference_pct", "relative_imbalance_pct")):
        if not _close_num(pm_mf["reference_flow_kg_s"],
                          pc_mf["reference_flow_kg_s"], 1e-9):
            bad("comparison", "postprocess reference_flow_kg_s differs between meshes")
        computed_mf = {
            "medium_algebraic_sum_kg_s": pm_mf["farfield_algebraic_sum_kg_s"],
            "coarse_algebraic_sum_kg_s": pc_mf["farfield_algebraic_sum_kg_s"],
            "net_flow_sign_flipped":
                (pm_mf["farfield_algebraic_sum_kg_s"] < 0)
                != (pc_mf["farfield_algebraic_sum_kg_s"] < 0),
            "medium_abs_zone_sum_kg_s": pm_mf["farfield_abs_zone_sum_kg_s"],
            "coarse_abs_zone_sum_kg_s": pc_mf["farfield_abs_zone_sum_kg_s"],
            "medium_imbalance_abs_kg_s": pm_mf["imbalance_abs_kg_s"],
            "coarse_imbalance_abs_kg_s": pc_mf["imbalance_abs_kg_s"],
            "reference_flow_kg_s": pm_mf["reference_flow_kg_s"],
            "medium_abs_net_imbalance_reference_ratio":
                pm_mf["abs_net_imbalance_reference_ratio"],
            "medium_abs_net_imbalance_reference_pct":
                pm_mf["abs_net_imbalance_reference_pct"],
            "coarse_abs_net_imbalance_reference_ratio":
                pc_mf["abs_net_imbalance_reference_ratio"],
            "coarse_abs_net_imbalance_reference_pct":
                pc_mf["abs_net_imbalance_reference_pct"],
            "conservation_verified": False,
            "medium_relative_imbalance_pct": pm_mf["relative_imbalance_pct"],
            "coarse_relative_imbalance_pct": pc_mf["relative_imbalance_pct"],
            "relative_imbalance_diagnostic_only": True,
        }
    _cmp_optional_map("comparison.mass_flow", rec_cmp.get("mass_flow"), computed_mf)

    med_elapsed = run_info["medium"]["total_elapsed_s"]
    coa_elapsed = run_info["coarse"]["total_elapsed_s"]
    computed_elapsed: Dict[str, float] | None = None
    if med_elapsed is not None and coa_elapsed is not None and med_elapsed > 0:
        computed_elapsed = {
            "medium_total_s": med_elapsed, "coarse_total_s": coa_elapsed,
            "coarse_over_medium_ratio": coa_elapsed / med_elapsed,
            "coarse_speedup_approx": med_elapsed / coa_elapsed,
        }
    _cmp_optional_map("comparison.elapsed", rec_cmp.get("elapsed"), computed_elapsed)

    # ---- evidence small-file hashes ----------------------------------------
    if a3_base.name == "A3":
        evidence_map: Dict[str, Path] = {}
        for rel in _ANSR_A3_EVIDENCE_FILES:
            if rel.startswith("A2/"):
                evidence_map[rel] = a3_base.parent / "A2" / rel[3:]
            elif rel.startswith("A3/"):
                evidence_map[rel] = a3_base / rel[3:]
    else:
        evidence_map = {}
    ev_rec = record.get("evidence")
    if not isinstance(ev_rec, list):
        bad("evidence_hashes", "evidence is not a list")
        ev_rec = []
    seen_ev = set()
    for idx, item in enumerate(ev_rec[:32]):
        if not isinstance(item, dict):
            bad("evidence_hashes", f"evidence[{idx}] is not an object")
            continue
        rel = item.get("path")
        if not isinstance(rel, str) or rel not in evidence_map:
            bad("evidence_hashes", f"evidence[{idx}] path not allowlisted")
            continue
        if rel in seen_ev:
            bad("evidence_hashes", f"evidence duplicate: {rel}")
            continue
        seen_ev.add(rel)
        ev_path = evidence_map[rel]
        try:
            if not ev_path.is_file():
                bad("evidence_hashes", f"evidence {rel} missing on disk")
                continue
            actual_bytes = ev_path.stat().st_size
            cmp_exact("evidence_hashes", f"evidence[{rel}].bytes",
                      item.get("bytes"), actual_bytes)
            rec_ev_sha = item.get("sha256").strip().upper() \
                if isinstance(item.get("sha256"), str) else None
            if actual_bytes > 4 * 1024 * 1024:
                bad("evidence_hashes", f"evidence {rel} too large to hash")
            else:
                cmp_exact("evidence_hashes", f"evidence[{rel}].sha256",
                          rec_ev_sha, _sha256_file(ev_path))
        except OSError as exc:
            bad("evidence_hashes", f"evidence {rel} read error: {type(exc).__name__}: {exc}")
    for rel in _ANSR_A3_EVIDENCE_FILES:
        if rel not in seen_ev:
            bad("evidence_hashes", f"evidence missing allowlisted file: {rel}")

    record_valid = not record_errors
    evidence_ok = bool(all(checks.values()) and not mismatches)
    verification_ok = bool(record_valid and evidence_ok)
    accepted = verification_ok
    engineering_bounded = bool(
        accepted and record.get("validation_level") == _ANSR_A3_VALIDATION_LEVEL
        and record.get("engineering_bounded") is True
        and record.get("not_strictly_converged") is True
    )

    # ---- populate allowlisted output --------------------------------------
    out["status"] = _ANSR_A3_ACCEPTED_STATUS if accepted else "acceptance_unverified"
    out["accepted"] = accepted
    out["engineering_bounded"] = engineering_bounded
    out["verification"] = {
        "ok": verification_ok,
        "record_valid": record_valid,
        "evidence_ok": evidence_ok,
        "record_errors": record_errors[:24],
        "checks": checks,
        "mismatches": mismatches[:60],
    }
    for key in ("validation_level", "user_acceptance_date", "scope", "acceptance_basis"):
        out[key] = record.get(key) if isinstance(record.get(key), str) else None
    for key in ("not_strictly_converged", "strictly_converged", "convergence_claimed",
                "theoretical_convergence", "statistical_stationarity_claimed",
                "time_average_validity_claimed", "guaranteed_error_le_5pct",
                "engineering_decision_by_user_2026-12-19"):
        value = record.get(key)
        out[key] = value if isinstance(value, bool) else None
    out["freeze"] = _bounded_json(record.get("freeze"), max_depth=3, max_items=20, max_str=200) \
        if isinstance(record.get("freeze"), dict) else {}
    caveats = _string_list(record.get("caveats"))
    if not accepted:
        caveats = ["验收记录未通过只读复核（字段/证据不一致或缺失），以下仅为记录文本，不得作为通过展示。"] + caveats
    out["caveats"] = caveats[:64]
    out["not_claimed"] = _string_list(record.get("not_claimed"), max_items=32, max_len=200)
    out["mesh"] = _bounded_json(record.get("mesh"), max_depth=6, max_items=80, max_str=4000) \
        if isinstance(record.get("mesh"), dict) else {}
    out["comparison"] = _bounded_json(rec_cmp, max_depth=8, max_items=200, max_str=4000) \
        if isinstance(rec_cmp, dict) else {}
    for key in ("medium", "coarse"):
        ra = rec_a3.get(key) if isinstance(rec_a3.get(key), dict) else {}
        out["results"][key] = _bounded_json(ra, max_depth=8, max_items=160, max_str=4000) \
            if isinstance(ra, dict) else {}
        if isinstance(out["results"][key], dict):
            out["results"][key]["verify"] = {
                "runs_ok": bool(run_info[key]["ok"]),
                "postprocess_ok": bool(post_info[key]["ok"]),
            }
    all_runs_ok = bool(run_info["medium"]["ok"] and run_info["coarse"]["ok"])
    out["solver_run_completed"] = all_runs_ok
    out["iterations_completed"] = 600 if all_runs_ok else None
    out["convergence_claimed"] = False
    if run_info["medium"]["ok"]:
        out["force_history"] = [
            {"iteration": row[0], "CD": row[1], "CL": row[2]}
            for row in run_info["medium"]["series"]
        ]
        out["coefficients"] = {
            "CD_axial": run_info["medium"]["series"][-1][1],
            "CL_normal_y": run_info["medium"]["series"][-1][2],
        }
    if post_info["medium"]["ok"] and post_info["coarse"]["ok"]:
        out["cleanup"] = {
            "residue_after": [],
            "medium_residue_after": list(pm.get("residue_after") or []),
            "coarse_residue_after": list(pc.get("residue_after") or []),
        }
    return out


def _ansr_probe(case: Any = "A") -> Dict[str, Any]:
    """Read-only view of the local ANSR workflow progress (A0/A1/A2/A3).

    Reads only fixed JSON artifacts below ``<case>/``, ``<root>/A2/`` and
    ``<root>/A3/`` in the managed ANSR runs root; never launches Fluent, writes
    files or accepts arbitrary paths.  Case A uses the verified formal A2
    meshes and the structured A3 local-engineering-feasibility acceptance
    record; other accepted case ids keep their legacy read-only summaries.
    """
    cid = str(case or "A").strip().upper()
    if cid not in ("A", "A2", "B", "C", "D"):
        return {"ok": False, "found": False, "error": f"unknown ANSR case: {case!r}"}
    root = _ansr_runs_root()
    path = root / cid / "workflow_probe.json"
    case_dir = root / cid
    plan: Dict[str, Any] = {}
    try:
        from aero_opt_plugin.cases.run_ansr_case import build_mesh_plan, flow_conditions

        plan = {"mesh_plan": build_mesh_plan(cid), "flow_conditions": flow_conditions(cid)}
    except Exception as exc:  # noqa: BLE001 - plan metadata is optional context
        plan = {"error": f"{type(exc).__name__}: {exc}"}
    base: Dict[str, Any] = {
        "ok": True, "found": False, "case": cid, "expected_path": str(path),
        "consent": "本面板只读：不启动 Fluent、不追加求解；A2 网格有效性与 A3 验收结论以只读证据复核为准。",
        "next_step": "A1 surface mesh is recorded when validated; A2 volume mesh and A3 solve require separate approval",
        "plan": plan,
    }
    try:
        a1 = _ansr_a1_summary(case_dir)
    except Exception as exc:  # noqa: BLE001 - malformed artifacts must not 500 the UI
        a1 = {"found": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    base["a1"] = a1
    if cid == "A":
        a2_base = (root / "A2") if (root / "A2").is_dir() else (case_dir / "A2")
        a3_base = (root / "A3") if (root / "A3").is_dir() else (case_dir / "A3")
        try:
            a2 = _ansr_a2_summary(a2_base)
        except Exception as exc:  # noqa: BLE001
            a2 = {
                "found": False, "status": "recorded_with_caveats", "verified": False,
                "meshes": {}, "counts": {}, "checks": {}, "warnings": [],
                "fluent_task_warnings": [],
                "validation_path": str(a2_base / _ANSR_A2_FORMAL[0]["validation"]),
                "validation_error": f"{type(exc).__name__}: {exc}",
            }
        try:
            a3 = _ansr_a3_summary(a3_base, a2)
        except Exception as exc:  # noqa: BLE001
            accept_path = a3_base / _ANSR_A3_ACCEPTANCE_FILE
            err_text = f"{type(exc).__name__}: {exc}"
            try:
                accept_exists = accept_path.exists()
            except OSError:
                accept_exists = False
            a3 = {
                "found": bool(accept_exists), "status": "acceptance_unverified", "accepted": False,
                "engineering_bounded": False,
                "acceptance_path": str(accept_path),
                "acceptance_error": err_text,
                "summary_path": str(accept_path),
                "summary_error": err_text,
                "caveats": (["验收记录存在但只读复核异常（不得作为通过展示）：" + err_text]
                            if accept_exists else []),
                "verification": {"ok": False, "record_valid": False, "evidence_ok": False,
                                 "record_errors": [err_text], "checks": {},
                                 "mismatches": [err_text]},
                "results": {"medium": {}, "coarse": {}}, "comparison": {},
            }
        base["a2"] = a2
        base["a3"] = a3
        a3_found = a3.get("found") is True
        a3_accepted = bool(a3.get("accepted") is True and a3.get("engineering_bounded") is True)
        a2_ok = bool(a2.get("verified") is True)
        if a3_found and a3_accepted:
            base["consent"] = (
                "用户 2026-12-19 工程决策已接受 ANSR A 本地工程可行性（有界工程参考、未严格收敛、非验证级）；"
                "本面板只读，不启动或追加 Fluent 求解。")
            base["next_step"] = (
                "仅作本地有界工程参考：不是严格收敛、验证级、网格无关、统计平稳或时间平均有效证明，不保证误差≤5%；"
                "不追加本机迭代，不得据此启动新求解。")
            base["latest_stage"] = "A3_local_engineering_feasibility_accepted_bounded"
            base["latest_ok"] = False  # never green as converged/validation-level
        elif a3_found:
            base["consent"] = "A3 验收记录存在但未通过只读复核；本面板只读，不展示为通过。"
            base["next_step"] = "验收记录与现有网格/运行/后处理/证据哈希不一致或缺失；复核通过前不得作为正式验收结论。"
            base["latest_stage"] = "A3_acceptance_unverified"
            base["latest_ok"] = False
        elif a2_ok:
            base["latest_stage"] = "A2_volume_mesh_validated"
            base["latest_ok"] = True
            base["next_step"] = (
                "A2 两套正式体网格 stairstep2 / local_coarse_v6 大小、SHA256、checks、no_volume_mesh_warnings 复核通过；"
                "尚未记录 A3 本地工程可行性验收。")
        elif a2.get("found"):
            base["latest_stage"] = ("A2_volume_mesh_file_verification_failed"
                                    if a2.get("status") == "file_verification_failed"
                                    else "A2_volume_mesh_recorded_with_caveats")
            base["latest_ok"] = False
            base["next_step"] = (
                "A2 体网格校验未全部通过（大小/hash/checks/no_volume_mesh_warnings）；"
                "不得作为正式有效网格或下游验收依据。")
        elif a1.get("status") == "surface_mesh_validated":
            base["latest_stage"] = "A1_surface_mesh_validated"
            base["latest_ok"] = True
        elif a1.get("found"):
            base["latest_stage"] = "A1_probe_recorded"
            base["latest_ok"] = False
        else:
            base["latest_stage"] = "A0"
            base["latest_ok"] = False
    else:
        # Legacy read-only summaries for the other accepted case ids.
        a2_base = case_dir / "A2"
        a3_base = case_dir / "A3"
        a2v_path = a2_base / "volume_validation_v2.json"
        a3s_path = a3_base / "first_result_summary.json"
        a2v, a2v_err = _load_small_json(a2v_path)
        a3s, a3s_err = _load_small_json(a3s_path)
        legacy_a3s = a3s if isinstance(a3s, dict) else None
        a2_ok = bool(a2v and isinstance(a2v.get("checks"), dict)
                     and a2v["checks"].get("valid_volume_mesh_for_A2") is True)
        base["a2"] = {
            "found": a2v is not None,
            "status": "validated" if a2_ok else ("recorded_with_caveats" if a2v else "not_recorded"),
            "validation_path": str(a2v_path),
            "validation_error": a2v_err,
            "counts": ({k: a2v.get(k) for k in ("node_count", "face_count", "cell_count",
                                                 "mesh_bytes", "mesh_sha256", "units")}
                       if isinstance(a2v, dict) else {}),
            "checks": (a2v.get("checks") if isinstance(a2v, dict) else None),
            "warnings": (a2v.get("warnings") if isinstance(a2v, dict) else None),
        }
        if isinstance(a2v, dict):
            a2task = None
            try:
                a2p = a2_base / "a2_volume_probe_v2.json"
                a2raw, _ = _load_small_json(a2p, limit=4 * 1024 * 1024)
                if isinstance(a2raw, dict) and isinstance(a2raw.get("vm_task"), dict):
                    a2task = a2raw["vm_task"].get("Warnings")
            except Exception:  # noqa: BLE001
                a2task = None
            base["a2"]["fluent_task_warnings"] = a2task
        base["a3"] = {
            "found": a3s is not None,
            "status": (a3s.get("status") if isinstance(a3s, dict) else "not_recorded"),
            "summary_path": str(a3s_path),
            "summary_error": a3s_err,
            "convergence_claimed": bool(a3s.get("convergence_claimed")) if isinstance(a3s, dict) else False,
            "solver_run_completed": bool(a3s.get("solver_run_completed")) if isinstance(a3s, dict) else False,
            "iterations_completed": a3s.get("iterations_completed") if isinstance(a3s, dict) else None,
            "final_residuals": a3s.get("final_residuals") if isinstance(a3s, dict) else None,
            "coefficients": a3s.get("coefficients") if isinstance(a3s, dict) else None,
            "force_history": a3s.get("force_history") if isinstance(a3s, dict) else None,
            "caveats": a3s.get("caveats") if isinstance(a3s, dict) else None,
            "cleanup": a3s.get("cleanup") if isinstance(a3s, dict) else None,
        }
        if legacy_a3s is not None and legacy_a3s.get("found") is not False:
            base["consent"] = (
                "A3 first bounded solver run recorded; it is NOT converged and is not a validated "
                "benchmark coefficient; further convergence/mesh refinement requires explicit approval")
            base["next_step"] = (
                "Review A3 first bounded result caveats; improve mesh quality/convergence before "
                "using coefficients for design comparisons")
        base["latest_stage"] = (
            "A3_first_bounded_result_unconverged"
            if legacy_a3s is not None and not legacy_a3s.get("convergence_claimed")
            else ("A3_result" if legacy_a3s is not None else
                  ("A2_volume_mesh_recorded_with_caveats" if isinstance(a2v, dict) and not a2_ok
                   else ("A2_volume_mesh_validated" if a2_ok else
                         ("A1_surface_mesh_validated" if a1.get("status") == "surface_mesh_validated"
                          else ("A1_probe_recorded" if a1.get("found") else "A0"))))))
        base["latest_ok"] = bool(
            (legacy_a3s is not None and legacy_a3s.get("convergence_claimed") is True)
            or (legacy_a3s is None and isinstance(a2v, dict) and a2_ok)
            or (legacy_a3s is None and not isinstance(a2v, dict)
                and ((isinstance(a1.get("validation"), dict) and a1["validation"].get("valid") is True)
                     or (isinstance(a1.get("probe"), dict) and a1["probe"].get("ok") is True))))
    a3_found_any = bool(isinstance(base.get("a3"), dict) and base["a3"].get("found") is True)
    a2_found_any = bool(isinstance(base.get("a2"), dict) and base["a2"].get("found") is True)
    if not path.is_file():
        if a1.get("found") or a3_found_any or a2_found_any:
            return {**base, "found": True, "path": None, "artifact": None}
        return base
    try:
        size = path.stat().st_size
        if size > 2 * 1024 * 1024:
            return {**base, "ok": False, "error": f"probe file too large ({size} bytes)"}
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return {**base, "ok": False, "error": "probe file is not a JSON object"}
    except Exception as exc:  # noqa: BLE001
        return {**base, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    input_plan = raw.get("plan") if isinstance(raw.get("plan"), dict) else {}
    cleanup_raw = raw.get("cleanup") if isinstance(raw.get("cleanup"), dict) else {}
    cleanup = {k: cleanup_raw.get(k) for k in ("action", "pid", "pids") if k in cleanup_raw}
    tasks = []
    raw_tasks = raw.get("tasks") if isinstance(raw.get("tasks"), list) else []
    for t in raw_tasks[:30]:
        if not isinstance(t, dict):
            continue
        tasks.append({
            "name": t.get("name"), "command": t.get("CommandName"),
            "type": t.get("TaskType"), "state": t.get("State"),
            "argument_keys": sorted((t.get("arguments") or {}).keys())
            if isinstance(t.get("arguments"), dict) else [],
        })
    result = {
        **base, "found": True,
        "path": str(path), "size_bytes": size,
        "modified": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "probe_ok": raw.get("ok"),
        "started_at": raw.get("started_at"),
        "launch_s": raw.get("launch_s"), "initialize_s": raw.get("initialize_s"),
        "elapsed_s": raw.get("elapsed_s"),
        "cleanup": cleanup,
        "input": {
            "stage": input_plan.get("stage"),
            "dry_run": input_plan.get("dry_run"),
            "launch": input_plan.get("launch"),
            "actions": input_plan.get("actions") if isinstance(input_plan.get("actions"), list) else [],
            "does_not": input_plan.get("does_not") if isinstance(input_plan.get("does_not"), list) else [],
            "start_timeout_s": input_plan.get("start_timeout_s"),
            "runtime_estimate": input_plan.get("runtime_estimate"),
        },
        "task_names": [str(n) for n in (raw.get("task_names") if isinstance(raw.get("task_names"), list) else [])[:30]],
        "tasks": tasks,
        "artifact": str(path),
    }
    # Keep top-level A0 fields for existing clients/tests; expose latest stage
    # alongside the validated A1 envelope and the A2/A3 summaries.
    if a1.get("status") == "surface_mesh_validated" and not a3_found_any:
        result["next_step"] = (
            "A1 surface mesh validated (no volume cells/solve). A2 volume mesh/boundary layers "
            "and A3 solve require separate explicit user approval.")
    return result


_SENSITIVE_ARTIFACT_RE = re.compile(
    r"(settings|usage_log|results_db|credential|secret|token|password|env_snapshot|telemetry)",
    re.IGNORECASE)
_ARTIFACT_JSON_LIMIT = 256 * 1024


def _artifact_kind(name: str) -> str | None:
    """Allowlist of generated CFD artifacts; private logs/config are never read."""
    low = name.lower()
    if _SENSITIVE_ARTIFACT_RE.search(low) or low.startswith("."):
        return None
    if low == "run.json":
        return "run"
    if low.endswith(".json"):
        if low == _ANSR_A3_ACCEPTANCE_FILE.lower():
            return "acceptance"
        if low.startswith("a3_postprocess_"):
            return "postprocess"
        if low.startswith("a3_") and ("_result" in low or "continuation" in low):
            return "result"
        if "validation" in low:
            return "validation"
        if "result" in low:
            return "result"
        if "residual" in low:
            return "residuals"
        if "workflow" in low or "mesh_record" in low or "force" in low:
            return "workflow"
        if "probe" in low:
            return "probe"
        return "metadata"
    if low.endswith(".docx"):
        return "report"
    if low.endswith(".md"):
        return "report"
    if low.endswith(".png"):
        return "image"
    if low.endswith(".csv"):
        return "data"
    if low.endswith((".msh", ".msh.h5", ".cas.h5", ".case", ".dat", ".h5")):
        return "mesh_or_solution"
    if low.endswith((".log", ".trn")):
        return "log"
    return None


def _artifact_group(project_root: Path, data_root: Path, folder: Path,
                    root_kind: str, max_files: int = 40) -> Dict[str, Any] | None:
    files_out: List[Dict[str, Any]] = []
    status: Any = None
    coefficients: Dict[str, Any] = {}
    latest_mtime = 0.0
    try:
        candidates = sorted(folder.rglob("*"))
    except OSError:
        return None
    for f in candidates:
        try:
            rel_parts = f.relative_to(folder).parts
            rel_posix = "/".join(str(p) for p in rel_parts)
            if any(str(p).startswith(".") for p in rel_parts):
                continue
            # Internal diagnostics/crash evidence are retained on disk for audit
            # but are not user-facing artifacts in the workbench catalog.
            if any(re.search(r"(^|[_\-])(diag|diagnostic|invalid|attempt)", str(p), re.I)
                   for p in rel_parts[:-1]):
                continue
            if any(str(p).lower() == "iterations" or str(p).endswith("_workflow_files")
                   for p in rel_parts[:-1]):
                continue
            if root_kind == "ansr_run" and folder.name == "A2":
                # User-facing A2 deliverables only: the two formal volume
                # meshes (stairstep2 + local_coarse_v6) and their validations.
                # stairstep1/uniform1/local_coarse v1..v5 and all probes stay
                # on disk for audit but are never promoted as formal products.
                if rel_posix not in _ANSR_A2_ARTIFACTS:
                    continue
            elif root_kind == "ansr_run" and folder.name == "A3":
                # User-facing A3 deliverables only: the structured acceptance
                # record, postprocess summaries, run records and final saved
                # case/data for medium + coarse. Intermediate/probe saves and
                # the deleted first_result_summary.json are never listed.
                if rel_posix not in _ANSR_A3_ARTIFACTS:
                    continue
            elif root_kind == "ansr_run" and len(rel_parts) == 1:
                # Keep only the authoritative A0/A1 records at other ANSR
                # roots; exploratory probes/logs remain on disk for audit.
                if f.suffix.lower() == ".json" and f.name not in _ANSR_A1_ROOT_JSON:
                    continue
                if f.suffix.lower() in (".log", ".trn"):
                    continue
            if not f.is_file():
                continue
            kind = _artifact_kind(f.name)
            if kind is None:
                continue
            size = f.stat().st_size
            mtime = f.stat().st_mtime
            latest_mtime = max(latest_mtime, mtime)
            files_out.append({"name": f.relative_to(folder).as_posix(),
                              "kind": kind, "size_bytes": size})
            if (size <= _ARTIFACT_JSON_LIMIT and kind in ("run", "result", "validation")
                    and not (root_kind == "ansr_run" and folder.name in ("A2", "A3"))):
                try:
                    data = json.loads(f.read_text(encoding="utf-8-sig"))
                except Exception:  # noqa: BLE001 - malformed artifact is kept as metadata
                    data = None
                if isinstance(data, dict):
                    if kind == "run":
                        status = data.get("status") or status
                    elif kind == "result":
                        if data.get("success") is not None:
                            status = "done" if data.get("success") else "failed"
                        if status is None and data.get("status") is not None:
                            status = data.get("status")
                        for k in ("CL", "CD", "CM", "converged", "iterations",
                                  "forces_complete", "schema_version"):
                            if k in data and isinstance(data[k], (int, float, bool, str)):
                                coefficients[k] = data[k]
                    elif kind == "validation":
                        checks = data.get("checks") if isinstance(data.get("checks"), dict) else {}
                        if folder.name == "A2":
                            status = ("validated" if checks.get("valid_volume_mesh_for_A2") is True
                                      else "recorded_with_caveats")
                            coefficients["valid_volume_mesh_for_A2"] = bool(checks.get("valid_volume_mesh_for_A2"))
                        else:
                            status = "validated" if checks.get("valid_surface_mesh_for_A1") is True else "invalid"
                        for k in ("units", "node_count", "face_count", "cell_count", "mesh_bytes"):
                            if isinstance(data.get(k), (int, float, bool, str)):
                                coefficients[k] = data[k]
                    if folder.name == "A3" and root_kind == "ansr_run" and kind == "result":
                        status = str(data.get("status") or status or "recorded")
                        coeff = data.get("coefficients") if isinstance(data.get("coefficients"), dict) else {}
                        for src, dst in (("CD_axial", "CD"), ("CL_normal_y", "CL")):
                            if isinstance(coeff.get(src), (int, float)):
                                coefficients[dst] = coeff[src]
                        if isinstance(data.get("iterations_completed"), int):
                            coefficients["iterations"] = data["iterations_completed"]
                        coefficients["converged"] = bool(data.get("convergence_claimed"))
                        final_res = data.get("final_residuals") if isinstance(data.get("final_residuals"), dict) else {}
                        for peak in ("continuity", "energy", "nut"):
                            if peak in final_res:
                                coefficients[f"residual_{peak}"] = final_res[peak]
        except OSError:
            continue
    if not files_out:
        return None
    files_out = files_out[:max_files]
    if root_kind == "ansr_run" and folder.name == "A2":
        try:
            a2_info = _ansr_a2_summary(folder)
        except Exception:  # noqa: BLE001 - malformed artifacts must not break catalog
            a2_info = {"found": False, "status": "recorded_with_caveats",
                       "verified": False, "meshes": {}, "formal_mesh_count": 0}
        status = a2_info.get("status")
        meshes_info = a2_info.get("meshes") if isinstance(a2_info.get("meshes"), dict) else {}
        med_info = meshes_info.get("medium") if isinstance(meshes_info.get("medium"), dict) else {}
        coa_info = meshes_info.get("coarse") if isinstance(meshes_info.get("coarse"), dict) else {}
        coefficients = {
            "valid_volume_mesh_for_A2": bool(a2_info.get("verified") is True),
            "file_verified": bool(a2_info.get("verified") is True),
            "formal_mesh_count": int(a2_info.get("formal_mesh_count") or 0),
            "medium_verified": bool(med_info.get("verified") is True),
            "coarse_verified": bool(coa_info.get("verified") is True),
        }
        for k in ("units", "node_count", "face_count", "cell_count", "mesh_bytes"):
            if med_info.get(k) is not None:
                coefficients[k] = med_info[k]
        if _opt_int(med_info.get("cell_count")) is not None:
            coefficients["cells_medium"] = med_info["cell_count"]
        if _opt_int(coa_info.get("cell_count")) is not None:
            coefficients["cells_coarse"] = coa_info["cell_count"]
    elif root_kind == "ansr_run" and folder.name == "A3":
        try:
            a3_info = _ansr_a3_summary(folder)
        except Exception:  # noqa: BLE001 - malformed artifacts must not break catalog
            a3_info = {"found": False, "status": "acceptance_unverified", "accepted": False}
        status = a3_info.get("status")
        coefficients = {"converged": False}
        if a3_info.get("found") is True:
            coefficients.update({
                "accepted": bool(a3_info.get("accepted") is True),
                "engineering_bounded": bool(a3_info.get("engineering_bounded") is True),
                "not_strictly_converged": a3_info.get("not_strictly_converged") is True,
                "validation_level": a3_info.get("validation_level"),
                "user_acceptance_date": a3_info.get("user_acceptance_date"),
            })
        if a3_info.get("accepted") is True:
            for name, path in (
                ("CD_medium", "results.medium.postprocess.forces.cd"),
                ("CD_coarse", "results.coarse.postprocess.forces.cd"),
                ("CL_medium", "results.medium.postprocess.forces.cl"),
                ("CL_coarse", "results.coarse.postprocess.forces.cl"),
                ("CD_diff_last100_pct", "comparison.windows.last_100.relative_diff_cd_pct"),
                ("CD_diff_final_pct", "comparison.final_point.relative_diff_cd_pct"),
                ("elapsed_medium_s", "results.medium.total_elapsed_s"),
                ("elapsed_coarse_s", "results.coarse.total_elapsed_s"),
                ("C_roll_medium", "results.medium.postprocess.moment.c_roll"),
                ("C_roll_coarse", "results.coarse.postprocess.moment.c_roll"),
                ("y_plus_avg_medium", "results.medium.postprocess.y_plus.area_weighted_avg"),
                ("y_plus_avg_coarse", "results.coarse.postprocess.y_plus.area_weighted_avg"),
            ):
                val = _dig(a3_info, path)
                if _is_finite_number(val):
                    coefficients[name] = float(val)
            coefficients["iterations"] = 600
            if coefficients.get("accepted") is True:
                coefficients["converged"] = False
    try:
        rel = folder.relative_to(project_root).as_posix()
    except ValueError:
        rel = str(folder)
    counts: Dict[str, int] = {}
    for f in files_out:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    return {
        "id": rel, "path": rel, "root_kind": root_kind,
        "title": folder.name, "modified": datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "status": status, "metrics": coefficients, "file_counts": counts,
        "files": files_out,
    }


def _artifacts_overview(limit: int = 12, project_root: Path | None = None,
                        data_root: Path | None = None) -> Dict[str, Any]:
    """Read-only catalog of existing CFD artifacts users care about.

    Scans only generated run directories (projects/*/runs/*, output/*,
    data/runs/ansr/*), skips hidden dirs/secrets, and reads only small
    run/result JSON summaries. Never launches Fluent or writes files.
    """
    proj = project_root or ROOT
    data = data_root or _central_data_root(proj)
    groups: List[Dict[str, Any]] = []
    totals = {"project_runs": 0, "output_dirs": 0, "ansr_runs": 0}
    roots: List[tuple[Path, str]] = []
    try:
        for p in sorted((proj / "projects").glob("*/runs/*")):
            if p.is_dir() and not any(part.startswith(".") for part in p.relative_to(proj).parts):
                roots.append((p, "project_run"))
                totals["project_runs"] += 1
    except OSError:
        pass
    try:
        for p in sorted((proj / "output").iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                roots.append((p, "output_dir"))
                totals["output_dirs"] += 1
    except OSError:
        pass
    try:
        ansr_env = os.environ.get("CFDAUTOPIPE_ANS_RUNS_DIR")
        ansr_root = Path(ansr_env).resolve() if ansr_env else data / "runs" / "ansr"
        for p in sorted(ansr_root.iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                roots.append((p, "ansr_run"))
                totals["ansr_runs"] += 1
    except OSError:
        pass
    for folder, kind in roots:
        g = _artifact_group(proj, data, folder, kind)
        if g:
            groups.append(g)
    groups.sort(key=lambda g: g["modified"], reverse=True)
    n = max(1, min(60, int(limit)))
    return {
        "ok": True, "total_groups": len(groups), "totals": totals,
        "shown": min(len(groups), n), "recent": groups[:n],
        "roots": ["projects/*/runs/*", "output/*", "data/runs/ansr/*"],
    }


def search_knowledge(query: str, topic: str = "", limit: int = 5) -> Dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "message": "query must not be empty", "results": []}
    try:
        n = max(1, min(20, int(limit)))
        expanded, aliases = _expand_query(q)
        from cfdautopipe.kb import search_kb
        rows = search_kb(expanded, limit=n, topic=(str(topic).strip() or None))
        return {"ok": True, "count": len(rows), "results": rows,
                "query": q, "aliases_applied": aliases}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}", "results": []}


def knowledge_evidence(evidence_id: Any) -> Dict[str, Any]:
    """Read-only detail for one verified evidence id (never reads a caller path)."""
    try:
        from cfdautopipe.knowledge_service import get_evidence
        return get_evidence(evidence_id)
    except Exception as exc:  # noqa: BLE001 - sanitized: no paths/tracebacks
        return {"ok": False, "read_only": True,
                "message": f"knowledge service unavailable ({type(exc).__name__})"}


def knowledge_export(qs: Any) -> tuple[int, Any, str | None]:
    """Read-only verified-evidence export.

    Returns ``(status, payload_or_text, content_type_or_None)``; ``None`` means
    the payload is JSON to be passed to ``Handler._send``.  Selectors: repeated
    ``ids``/``evidence_id``/``id`` (or comma-separated), or ``topic``/``q``/
    ``source_id``/``source``/``trust_tier``/``kind`` filters; ``format`` is one
    of json|markdown|md|text|bibtex|ris|endnote_xml|xml.  Only verified evidence
    is selected.  Unknown extra parameters are ignored.
    """
    try:
        from cfdautopipe import knowledge_service as ks
    except Exception as exc:  # noqa: BLE001
        return 503, {"ok": False, "read_only": True,
                     "message": f"knowledge service unavailable ({type(exc).__name__})"}, None

    def _first(*names: str) -> str:
        for name in names:
            vals = qs.get(name) if hasattr(qs, "get") else None
            if not vals:
                continue
            value = vals[0] if isinstance(vals, (list, tuple)) else vals
            if isinstance(value, str) and value.strip():
                return value
        return ""

    try:
        fmt_raw = _first("format") or "json"
        try:
            fmt = ks.normalize_format(fmt_raw)
        except ValueError:
            return 400, {"ok": False, "read_only": True, "code": "unsupported_format",
                         "message": "unsupported export format",
                         "formats": sorted(ks.FORMAT_CONTENT_TYPES)}, None
        raw_ids: list[str] = []
        ids_present = False
        for name in ("ids", "evidence_id", "id"):
            vals = qs.get(name) if hasattr(qs, "get") else None
            if not vals:
                continue
            ids_present = True
            if isinstance(vals, (list, tuple)):
                raw_ids.extend(str(v) for v in vals if str(v).strip())
            else:
                raw_ids.append(str(vals))
        if ids_present and not raw_ids:
            return 400, {"ok": False, "read_only": True, "code": "invalid_ids",
                         "message": "no valid evidence ids were provided"}, None
        ids_arg = ",".join(raw_ids) if raw_ids else None
        # Bound the raw echo but let the service apply/record its 256-char cap.
        q_in = ks.clean_query(_first("q", "query"), max_len=4096)
        expanded, aliases = _expand_query(q_in) if q_in else ("", [])
        pack = ks.build_evidence_pack(
            ids=ids_arg,
            query=expanded,
            topic=_first("topic"),
            source_id=_first("source_id", "source"),
            trust_tier=_first("trust_tier"),
            kind=_first("kind"),
            limit=_first("limit") or None,
        )
        if not pack.get("ok"):
            return int(pack.get("http_status") or 400), pack, None
        pack["query"] = q_in[:ks.MAX_QUERY_LEN]
        pack["aliases_applied"] = list(aliases)
        _ctype, body = ks.render_export(pack, fmt)
        if fmt == "json":
            return 200, pack, None
        return 200, body, ks.FORMAT_CONTENT_TYPES[fmt]
    except Exception as exc:  # noqa: BLE001
        return 500, {"ok": False, "read_only": True,
                     "message": f"knowledge export unavailable ({type(exc).__name__})"}, None


def _resolve_yaml(yaml_path: Any) -> tuple[Path | None, str]:
    """Only YAML files inside the repository may be read by this local bridge."""
    if not isinstance(yaml_path, str) or not yaml_path.strip():
        return None, "yaml_path must not be empty"
    raw = Path(yaml_path)
    p = (ROOT / raw) if not raw.is_absolute() else raw
    try:
        rp = p.resolve()
        rp.relative_to(ROOT.resolve())
    except Exception:  # noqa: BLE001
        return None, "yaml_path must be inside the repository workspace"
    if rp.suffix.lower() not in (".yaml", ".yml"):
        return None, "yaml_path must be a .yaml/.yml file"
    try:
        rel_parts = rp.relative_to(ROOT.resolve()).parts
    except ValueError:
        return None, "yaml_path must be inside the repository workspace"
    if any(part.startswith(".") for part in rel_parts) or _SENSITIVE_ARTIFACT_RE.search(rp.name):
        return None, "yaml_path refers to a hidden/private file and is not allowed"
    if not rp.is_file():
        return None, f"config file not found: {yaml_path}"
    return rp, ""


def preflight(yaml_path: Any) -> Dict[str, Any]:
    """Validate and preflight-check a YAML config without launching anything."""
    rp, err = _resolve_yaml(yaml_path)
    if rp is None:
        return {"ok": False, "errors": [err], "warnings": [], "path": str(yaml_path or "")}
    try:
        from cfdautopipe.config import load_sim
        from cfdautopipe.preflight import run_ready
        cfg = load_sim(rp)
        res = run_ready(cfg)
        return {"ok": bool(res.get("ok")), "errors": list(res.get("errors") or []),
                "warnings": list(res.get("warnings") or []),
                "path": rp.relative_to(ROOT.resolve()).as_posix()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"],
                "warnings": [], "path": rp.relative_to(ROOT.resolve()).as_posix()}


def _job_sort_timestamp(value: Any) -> float:
    """Return a comparable POSIX timestamp for stable secondary job ordering."""
    if not isinstance(value, str) or not value.strip():
        return 0.0
    try:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return 0.0


_JOB_ORDER_ACTIVE = frozenset(("pending_approval", "queued", "running"))
_JOB_ORDER_TERMINAL = frozenset(("completed", "completed_with_warnings", "failed", "cancelled"))


def _job_order_key(job: Any) -> tuple:
    """Business freshness key for the default ``order=updated`` list.

    Active/running work stays first and is ordered by its live update time.
    Finished (or failed/cancelled) work is ordered by the real finish time;
    only a terminal job without ``finished_at`` falls back to ``updated_at``.
    A backfill that only rewrites updated_at/provenance must never make an
    old finished run look fresher than newer runs.  ``started_at`` is a
    stable secondary tie-break; exact ties keep the input order (Python's
    stable sort).
    """
    if not isinstance(job, dict):
        return (2, 0.0, 0.0)
    status = str(job.get("status") or "").strip().lower()
    finished = _job_sort_timestamp(job.get("finished_at"))
    active = status in _JOB_ORDER_ACTIVE or (status not in _JOB_ORDER_TERMINAL and finished <= 0.0)
    started = _job_sort_timestamp(job.get("started_at"))
    if active:
        return (0, -_job_sort_timestamp(job.get("updated_at")), -started)
    primary = finished if finished > 0.0 else _job_sort_timestamp(job.get("updated_at"))
    return (1, -primary, -started)


def jobs_list(*, status: Any = "active", route: Any = None, limit: Any = 50,
              cursor: Any = None, order: Any = None,
              now: Any = None, stale_after_s: Any = None) -> Dict[str, Any]:
    """Read-only job list projection (live progress store + final-only archives)."""
    from cfdautopipe.job_progress import JobStore
    try:
        store = JobStore(data_root=_central_data_root(), stale_after_s=stale_after_s)
        result = store.list_jobs(status=str(status) if status is not None else "active",
                                 route=str(route) if route is not None else None,
                                 limit=limit, cursor=str(cursor) if cursor else None,
                                 order=str(order) if order else None, now=now)
    except Exception as exc:  # noqa: BLE001 - read errors are structured, not path leaks
        return {"ok": False, "schema_version": "workbench.jobs.v1",
                "message": f"job progress projection unavailable ({type(exc).__name__})",
                "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "reporting": {"enabled": False, "mode": "error", "routes": ["B"]},
                "active_count": 0, "studies": [], "jobs": [], "next_cursor": None,
                "warnings": []}
    # Additive solver classification for every returned job (legacy payloads
    # without the field are inferred from owner_label/study_id/case).
    try:
        if (isinstance(result, dict) and result.get("ok") is True
                and isinstance(result.get("jobs"), list)
                and (order is None or str(order).strip().lower() == "updated")):
            # Default/updated means business freshness: active work first by
            # live updated_at; terminal work by real finished_at (updated_at
            # only when a finish time is missing).  Backfill timestamps are
            # provenance and cannot promote old finished runs.
            result["jobs"].sort(key=_job_order_key)
        if (isinstance(result, dict) and result.get("ok") is True
                and isinstance(result.get("jobs"), list)):
            from cfdautopipe.job_progress import infer_job_solver, build_job_title_parts, job_display_title
            for _job in result["jobs"]:
                if isinstance(_job, dict):
                    _job["solver"] = infer_job_solver(_job)
                    if not isinstance(_job.get("title_parts"), dict):
                        _job["title_parts"] = build_job_title_parts(_job)
                    if not _job.get("display_title"):
                        _job["display_title"] = job_display_title(_job["title_parts"], "zh")
                    if not _job.get("display_title_en"):
                        _job["display_title_en"] = job_display_title(_job["title_parts"], "en")
    except Exception:  # noqa: BLE001 - additive field only
        pass
    # Additive read-only focus annotations.  A broken/missing focus ledger or
    # artifact must never affect the existing jobs projection.
    try:
        if (isinstance(result, dict) and result.get("ok") is True
                and isinstance(result.get("jobs"), list) and result["jobs"]):
            from cfdautopipe.job_focus import attach_focus_to_jobs_payload
            details_by_id: Dict[str, Dict[str, Any]] = {}
            try:
                pairs, _focus_warnings, _focus_reporting = store._all_jobs(now)
                for _summary, _detail in pairs:
                    if isinstance(_detail, dict) and _detail.get("job_id"):
                        details_by_id[str(_detail["job_id"])] = _detail
            except Exception:  # noqa: BLE001 - fall back to summary-only focus resolution
                details_by_id = {}
            attach_focus_to_jobs_payload(result, details_by_id=details_by_id,
                                         data_root=store.data_root, store_dir=store.store_dir)
    except Exception:  # noqa: BLE001
        pass
    return result


def jobs_detail(job_id: Any, *, now: Any = None,
                stale_after_s: Any = None) -> Dict[str, Any]:
    """Read-only single job detail; invalid/unknown ids return a 404 marker."""
    from cfdautopipe.job_progress import JobStore, validate_job_id
    if not validate_job_id(job_id):
        return {"ok": False, "not_found": True, "message": "not found"}
    try:
        store = JobStore(data_root=_central_data_root(), stale_after_s=stale_after_s)
        result = store.get_job(job_id, now=now)
    except Exception:  # noqa: BLE001
        return {"ok": False, "not_found": True, "message": "not found"}
    try:
        if isinstance(result, dict) and result.get("ok") is True and isinstance(result.get("job"), dict):
            from cfdautopipe.job_progress import infer_job_solver, build_job_title_parts, job_display_title
            result["job"]["solver"] = infer_job_solver(result["job"])
            if not isinstance(result["job"].get("title_parts"), dict):
                result["job"]["title_parts"] = build_job_title_parts(result["job"])
            if not result["job"].get("display_title"):
                result["job"]["display_title"] = job_display_title(result["job"]["title_parts"], "zh")
            if not result["job"].get("display_title_en"):
                result["job"]["display_title_en"] = job_display_title(result["job"]["title_parts"], "en")
    except Exception:  # noqa: BLE001 - additive field only
        pass
    try:
        if isinstance(result, dict) and result.get("ok") is True and isinstance(result.get("job"), dict):
            from cfdautopipe.job_focus import load_config, resolve_focus_for_job
            config = load_config(data_root=store.data_root)
            result["focus"] = resolve_focus_for_job(
                result["job"], detail=result["job"], config=config,
                data_root=store.data_root, store_dir=store.store_dir)
    except Exception:  # noqa: BLE001 - additive field only; never break detail reads
        pass
    return result


def batches_list(limit: Any = 20) -> Dict[str, Any]:
    """Read-only batch progress list over existing local batch records/states.

    Missing store -> empty list.  Corrupt files degrade to a generic warning;
    never exposes local paths, exception text, approval identities or messages.
    This endpoint cannot start, resume or approve a batch.
    """
    try:
        from cfdautopipe import batch_progress as BP

        return BP.list_batches(limit, data_root=_central_data_root())
    except Exception:  # noqa: BLE001 - never leak host paths/tracebacks
        return {"ok": False, "read_only": True, "total": 0, "batches": [],
                "limit": 20, "has_more": False, "warnings": ["batch_progress_unavailable"],
                "error_code": "batch_progress_unavailable",
                "message": "batch progress is temporarily unavailable"}


def batches_detail(batch_id: Any) -> Dict[str, Any]:
    """Read-only single batch progress; invalid/unknown ids are 404 markers."""
    try:
        from cfdautopipe import batch_progress as BP

        return BP.batch_detail(batch_id, data_root=_central_data_root())
    except Exception:  # noqa: BLE001
        return {"ok": False, "read_only": True,
                "error_code": "batch_progress_unavailable",
                "message": "batch progress is temporarily unavailable"}


_SLICE_PNG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png$")
_SLICE_PNG_MAX_BYTES = 4 * 1024 * 1024


def job_field_slice_png(job_id: Any, filename: Any, *,
                        data_root: Path | None = None) -> Dict[str, Any]:
    """Read one job's copied field-slice PNG (read-only, allowlisted path).

    Only ``<job store>/<valid job id>/field_slices/<safe name>.png`` regular
    files are served; symlinks, traversal and oversized/broken files are
    rejected without leaking host paths.  Returns ``{"ok": True, "bytes": ...,
    "sha256": ..., "content_type": "image/png"}`` or an ``ok=False`` marker.
    """
    from cfdautopipe.job_progress import JobStore, validate_job_id

    if not validate_job_id(job_id):
        return {"ok": False, "http_status": 404, "message": "not found"}
    name = filename if isinstance(filename, str) else ""
    if not _SLICE_PNG_NAME_RE.match(name):
        return {"ok": False, "http_status": 404, "message": "not found"}
    try:
        store = JobStore(data_root=data_root if data_root is not None else _central_data_root())
        root = Path(store.store_dir).resolve()
        job_dir = root / str(job_id)
        if job_dir.is_symlink() or not job_dir.is_dir():
            return {"ok": False, "http_status": 404, "message": "not found"}
        if job_dir.resolve().parent != root:
            return {"ok": False, "http_status": 404, "message": "not found"}
        slices_dir = job_dir / "field_slices"
        if slices_dir.is_symlink() or not slices_dir.is_dir():
            return {"ok": False, "http_status": 404, "message": "not found"}
        if slices_dir.resolve().parent != job_dir.resolve():
            return {"ok": False, "http_status": 404, "message": "not found"}
        p = slices_dir / name
        if p.is_symlink() or not p.is_file():
            return {"ok": False, "http_status": 404, "message": "not found"}
        if p.resolve().parent != slices_dir.resolve():
            return {"ok": False, "http_status": 404, "message": "not found"}
        if p.stat().st_size > _SLICE_PNG_MAX_BYTES:
            return {"ok": False, "http_status": 404, "message": "not found"}
        raw = p.read_bytes()
    except Exception:  # noqa: BLE001 - unreadable artifact is simply not found
        return {"ok": False, "http_status": 404, "message": "not found"}
    if len(raw) < 8 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"ok": False, "http_status": 404, "message": "not found"}
    return {"ok": True, "bytes": raw, "sha256": hashlib.sha256(raw).hexdigest(),
            "content_type": "image/png", "size": len(raw)}


# ---------------------------------------------------------------------------
# User-confirmed job focus metrics (the only write surface)
# ---------------------------------------------------------------------------
JOB_FOCUS_OPTIONS_SCHEMA = "workbench.job_focus.options.v1"
JOB_FOCUS_WRITE_SCHEMA = "workbench.job_focus.v1"
_FOCUS_WRITE_KEYS = frozenset(("job_id", "study_id", "metrics", "note"))
_JOB_FOCUS_WRITE_LOCK = threading.Lock()


def _focus_error(errors: List[str], *, http_status: int = 400,
                 code: str = "invalid_job_focus") -> Dict[str, Any]:
    clean = [str(x)[:300] for x in errors if str(x)] or ["invalid job focus request"]
    return {"ok": False, "errors": clean, "message": clean[0],
            "error_code": code, "http_status": int(http_status)}


def job_focus_options() -> Dict[str, Any]:
    """Registered focus choices for the local user-confirmation form.

    This endpoint never reads or writes the ledger and never selects defaults.
    """
    try:
        from cfdautopipe import job_focus as JF

        rows: List[Dict[str, Any]] = []
        for row in JF.registry_rows():
            rows.append({
                "id": row["id"],
                "label_zh": row["label_zh"],
                "label_en": row["label_en"],
                "unit": row["unit"],
                "category": row["category"],
                "timing": row.get("timing") or row.get("availability"),
                "availability_zh": row.get("availability_zh") or "",
                "availability_en": row.get("availability_en") or "",
            })
        return {
            "ok": True,
            "read_only": True,
            "schema_version": JOB_FOCUS_OPTIONS_SCHEMA,
            "registry_version": int(JF.FOCUS_REGISTRY_VERSION),
            "max_metrics": int(JF.MAX_METRICS),
            "metrics": rows,
        }
    except Exception:  # noqa: BLE001 - never leak internal paths or tracebacks
        return {
            "ok": False,
            "http_status": 503,
            "error_code": "job_focus_options_unavailable",
            "message": "job focus options are temporarily unavailable",
            "metrics": [],
        }


def _validate_focus_submission(payload: Any) -> tuple[Dict[str, Any] | None, List[str]]:
    """Strict ``POST /api/job_focus`` payload validation (no tolerant dedupe)."""
    from cfdautopipe import job_focus as JF
    from cfdautopipe.job_progress import validate_job_id

    if not isinstance(payload, dict):
        return None, ["JSON body must be an object"]
    errors: List[str] = []
    unknown_keys = [k for k in payload.keys() if k not in _FOCUS_WRITE_KEYS]
    if unknown_keys:
        errors.append("unknown field(s): " + ", ".join(str(k)[:40] for k in unknown_keys[:8]))

    has_job = payload.get("job_id") is not None
    has_study = payload.get("study_id") is not None
    kind = ""
    selector = ""
    if has_job and has_study:
        errors.append("provide exactly one of job_id or study_id")
    elif not has_job and not has_study:
        errors.append("job_id or study_id is required")
    else:
        kind = "job_id" if has_job else "study_id"
        raw_sel = payload.get(kind)
        if not isinstance(raw_sel, str):
            errors.append(kind + " must be a non-empty string")
        else:
            selector = raw_sel.strip()
            if not selector:
                errors.append(kind + " must be a non-empty string")
            elif len(selector) > 200:
                errors.append(kind + " is too long")
            elif any(ord(ch) < 32 or ord(ch) == 127 for ch in selector):
                errors.append(kind + " contains control characters")
            elif kind == "job_id" and not validate_job_id(selector):
                errors.append("invalid job_id")

    raw_metrics = payload.get("metrics")
    metrics: List[str] = []
    if not isinstance(raw_metrics, list):
        errors.append("metrics must be a JSON array of registered metric ids")
    elif not raw_metrics:
        errors.append("at least one metric is required")
    else:
        if len(raw_metrics) > int(JF.MAX_METRICS):
            errors.append(f"at most {int(JF.MAX_METRICS)} focus metrics per task")
        seen: set[str] = set()
        duplicates: List[str] = []
        unknown: List[str] = []
        non_strings = 0
        for item in raw_metrics:
            if not isinstance(item, str):
                non_strings += 1
                continue
            mid = item.strip()
            if not mid or mid not in JF.METRIC_REGISTRY:
                unknown.append(mid[:80] if mid else "(empty)")
                continue
            if mid in seen:
                if mid not in duplicates:
                    duplicates.append(mid)
                continue
            seen.add(mid)
            metrics.append(mid)
        if non_strings:
            errors.append("metric ids must be strings")
        if unknown:
            errors.append("unknown metric id(s): " + ", ".join(unknown[:8]))
        if duplicates:
            errors.append("duplicate metric id(s): " + ", ".join(duplicates[:8]))

    note = None
    if "note" in payload:
        try:
            note = JF.validate_note(payload.get("note"))
        except JF.FocusConfigError as exc:
            errors.append(str(exc))

    if errors:
        return None, errors
    return {"kind": kind, "selector": selector, "metrics": metrics, "note": note}, []


def _find_focus_target(store: Any, kind: str, selector: str, now: Any = None
                       ) -> tuple[Dict[str, Any], Dict[str, Any]] | None:
    """Resolve an existing job/study from current records only (no creation)."""
    pairs, _warnings, _reporting = store._all_jobs(now)
    for summary, detail in pairs:
        s = summary if isinstance(summary, dict) else {}
        d = detail if isinstance(detail, dict) else {}
        if kind == "job_id":
            if d.get("job_id") == selector or s.get("job_id") == selector:
                return s, d
        elif str(d.get("study_id") or s.get("study_id") or "") == selector:
            return s, d
    return None


def job_focus_confirm(payload: Any, *, data_root: Any = None, now: Any = None) -> Dict[str, Any]:
    """Validate and atomically persist one explicit user focus confirmation.

    Only registered, distinct metric ids (1..4) for an existing job or study
    are accepted.  The caller cannot supply a path, and the configured ledger
    path is resolved by the existing ``job_focus`` module.  No computation or
    other file is started or written.
    """
    from cfdautopipe import job_focus as JF
    from cfdautopipe.job_progress import JobStore

    clean, errors = _validate_focus_submission(payload)
    if errors or clean is None:
        return _focus_error(errors)
    kind = clean["kind"]
    selector = clean["selector"]
    metrics = clean["metrics"]
    note = clean["note"]
    root = Path(data_root) if data_root is not None else _central_data_root()
    try:
        store = JobStore(data_root=root)
        found = _find_focus_target(store, kind, selector, now)
    except Exception:  # noqa: BLE001 - unreadable job store is a safe 503
        return _focus_error(["job store is temporarily unavailable"], http_status=503,
                            code="job_store_unavailable")
    if found is None:
        label = "job" if kind == "job_id" else "study"
        return _focus_error([f"selected {label} was not found"], http_status=404,
                            code="job_focus_target_not_found")
    try:
        with _JOB_FOCUS_WRITE_LOCK:
            kwargs: Dict[str, Any] = {kind: selector, "note": note,
                                      "data_root": root, "now": now}
            saved = JF.set_focus(metrics, **kwargs)
    except JF.FocusConfigError as exc:
        msg = str(exc)
        low = msg.lower()
        is_conflict = ("job focus config" in low or "symlink" in low
                       or "ledger" in low)
        return _focus_error(
            [msg], http_status=409 if is_conflict else 400,
            code="job_focus_config_conflict" if is_conflict else "invalid_job_focus")
    except OSError:
        return _focus_error(["job focus config could not be saved"], http_status=503,
                            code="job_focus_write_failed")
    except Exception:  # noqa: BLE001 - never leak host paths or tracebacks
        return _focus_error(["job focus confirmation failed"], http_status=503,
                            code="job_focus_write_failed")
    entry = saved.get("entry") if isinstance(saved, dict) else None
    if not isinstance(entry, dict):
        return _focus_error(["job focus confirmation failed"], http_status=503,
                            code="job_focus_write_failed")
    entry_out: Dict[str, Any] = {
        "metrics": list(entry.get("metrics") or []),
        "updated_at": entry.get("updated_at"),
    }
    if entry.get("note"):
        entry_out["note"] = entry.get("note")
    return {
        "ok": True,
        "action": "confirm",
        "schema_version": JOB_FOCUS_WRITE_SCHEMA,
        "target": {"type": kind, "id": selector},
        "entry": entry_out,
        "max_metrics": int(JF.MAX_METRICS),
    }


ARL_RUNS_SCHEMA = "cfdautopipe.arl_runs.v1"
ARL_RUN_PREFIX = "arl4929_alpha2_"
ARL_RUN_LIMIT_MAX = 20
ARL_HEARTBEAT_TIMEOUT_S = 90
ARL_DISPLAY_NAME = "ARL‑TR‑4929 α=+2° 相邻 CFD 对照"
_ARL_FILES = ("run_progress.json", "solver_result.json", "postprocess_result.json", "solver_plan.json")
_ARL_RESULT_MAX_BYTES = 4 * 1024 * 1024
_ARL_SMALL_JSON_MAX_BYTES = 256 * 1024


def _arl_read_json(path: Path, max_bytes: int) -> tuple[dict | None, str | None, bool]:
    """Read one fixed-name JSON file without following symlinks; never expose paths."""
    try:
        if path.is_symlink():
            return None, "unreadable", True
        if not path.is_file():
            return None, None, False
        if path.stat().st_size > max_bytes:
            return None, "too_large", True
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return None, "invalid_json", True
        return raw, None, True
    except FileNotFoundError:
        return None, None, False
    except (ValueError, TypeError, UnicodeError):
        return None, "invalid_json", True
    except OSError:
        return None, "unreadable", True


def _arl_safe_code(value: Any, max_len: int = 120) -> str | None:
    if not isinstance(value, str):
        return None
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    # Labels/status tokens must never smuggle a filesystem path into the index.
    if not s or "/" in s or "\\" in s or ".." in s or re.match(r"^[A-Za-z]:", s):
        return None
    return s[:max_len] if s else None


def _arl_safe_id(value: Any) -> str | None:
    s = value.strip() if isinstance(value, str) else ""
    return s if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", s) else None


def _arl_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _arl_parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or len(s) > 80:
        return None
    try:
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        m = re.search(r"([+-]\d{2})(\d{2})$", s)
        if m:
            s = s[:-5] + m.group(1) + ":" + m.group(2)
        dt = datetime.fromisoformat(s)
        return dt.astimezone() if dt.tzinfo is None else dt
    except (ValueError, TypeError, OverflowError):
        return None


def _arl_iso(value: Any) -> str | None:
    dt = _arl_parse_dt(value)
    return dt.isoformat(timespec="seconds") if dt is not None else None


def _arl_mtime_iso(path: Path) -> tuple[str | None, datetime | None]:
    try:
        if path.is_symlink() or not path.is_file():
            return None, None
        dt = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        return dt.isoformat(timespec="seconds"), dt
    except OSError:
        return None, None


def _arl_cleanup_info(result: Any) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "cleanup_complete": None,
        "scratch_cleanup_complete": None,
        "partial_cleanup": None,
        "is_legacy_cleanup_defect": False,
    }
    if not isinstance(result, dict):
        return info
    sc = result.get("scratch_cleanup") if isinstance(result.get("scratch_cleanup"), dict) else None
    scratch_ok = None
    if sc is not None:
        scratch_ok = bool(sc.get("ok") is True and not sc.get("error")
                          and not result.get("scratch_cleanup_error"))
    explicit_sc = result.get("scratch_cleanup_complete")
    if isinstance(explicit_sc, bool):
        scratch_ok = explicit_sc
    cleanup = result.get("cleanup") if isinstance(result.get("cleanup"), dict) else None
    cleanup_ok = None
    if cleanup is not None:
        cleanup_ok = bool(cleanup.get("ok") is True and not cleanup.get("error")
                          and not cleanup.get("own_extra_error") and not cleanup.get("residue_error"))
    residue_ok = (result.get("residue_after") == []) if "residue_after" in result else None
    explicit_cleanup = result.get("cleanup_complete")
    cleanup_complete = explicit_cleanup if isinstance(explicit_cleanup, bool) else None
    if cleanup_complete is None and (cleanup_ok is not None or residue_ok is not None or scratch_ok is not None):
        cleanup_complete = bool(cleanup_ok is True and residue_ok is True and scratch_ok is True)
    explicit_partial = result.get("partial_cleanup")
    partial = explicit_partial if isinstance(explicit_partial, bool) else None
    if partial is None and cleanup_complete is not None:
        partial = bool((not cleanup_complete)
                       and (cleanup_ok is True or residue_ok is True or scratch_ok is True))
    legacy = ("cleanup_complete" not in result) and (sc is not None and sc.get("ok") is False)
    info.update({
        "cleanup_complete": cleanup_complete,
        "scratch_cleanup_complete": scratch_ok,
        "partial_cleanup": partial,
        "is_legacy_cleanup_defect": bool(legacy),
    })
    return info


def _arl_cleanup_failed(result: Any, info: Dict[str, Any] | None = None) -> bool:
    if not isinstance(result, dict):
        return False
    ci = info if info is not None else _arl_cleanup_info(result)
    outcome = _arl_safe_code(result.get("run_outcome"), 160) or ""
    data_valid = result.get("solver_data_valid") is True or result.get("postprocess_data_valid") is True
    if "cleanup_failed" in outcome:
        return True
    if data_valid and (ci.get("cleanup_complete") is False or result.get("ok") is False):
        return True
    return False


def _arl_result_state(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    outcome = _arl_safe_code(result.get("run_outcome"), 160) or ""
    if (result.get("timed_out") is True or result.get("wall_time_exceeded") is True
            or outcome == "timeout" or outcome.endswith("_timeout")):
        return "timeout"
    info = _arl_cleanup_info(result)
    if _arl_cleanup_failed(result, info):
        return "cleanup_failed"
    if (result.get("ok") is False or outcome.startswith("failed")
            or outcome in ("failed_or_incomplete", "postprocess_failed_or_incomplete")):
        return "failed"
    return "completed"


def _arl_vector_quantities(result: Any) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(result, dict):
        return out
    fm = result.get("force_moment_final") if isinstance(result.get("force_moment_final"), dict) else None
    if fm is None and isinstance(result.get("force_moment"), dict):
        fm = result.get("force_moment")
    if not isinstance(fm, dict):
        return out
    vq = fm.get("vector_quantities") if isinstance(fm.get("vector_quantities"), dict) else None
    if not isinstance(vq, dict):
        return out
    for key in ("wind_CD", "body_Cx", "wind_CN", "body_Cy", "wind_CY", "body_Cz",
                "CMx_xref", "CMy_xref", "CMz_xref"):
        val = _opt_float(vq.get(key))
        if val is not None:
            out[key] = val
    return out


def _arl_yplus_summary(result: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "status": None, "min": None, "avg": None, "max": None,
        "area_fraction_le_target": None, "target": None,
    }
    if not isinstance(result, dict):
        return out
    yp = result.get("y_plus") if isinstance(result.get("y_plus"), dict) else {}
    dist = yp.get("distribution") if isinstance(yp.get("distribution"), dict) else {}
    out["status"] = _arl_safe_code(
        dist.get("distribution_status") or dist.get("status") or yp.get("status"), 60)
    for dst, src in (("min", dist.get("min")), ("avg", dist.get("mean_area_weighted")),
                     ("max", dist.get("max")), ("area_fraction_le_target", dist.get("area_fraction_le_target")),
                     ("target", dist.get("target_y_plus"))):
        out[dst] = _opt_float(src)
    if out["avg"] is None:
        out["avg"] = _opt_float(yp.get("area_weighted_avg"))
    if out["max"] is None:
        out["max"] = _opt_float(yp.get("facet_max"))
    return out


def _arl_paper_status(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    for key in ("force_moment_final", "force_moment"):
        fm = result.get(key)
        if isinstance(fm, dict):
            st = _arl_safe_code(fm.get("paper_coefficients_status"), 80)
            if st:
                return st
    return None


def _arl_limit(value: Any) -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return ARL_RUN_LIMIT_MAX
    return max(1, min(ARL_RUN_LIMIT_MAX, n))


def arl_runs_list(limit: Any = ARL_RUN_LIMIT_MAX, *, data_root: Path | None = None,
                  now: datetime | None = None) -> Dict[str, Any]:
    """Read-only index of ARL alpha=2 runs from fixed relative paths.

    Never accepts caller paths, follows run-dir symlinks, or returns absolute
    paths/raw error strings from the run artifacts.  A broken artifact only
    marks that single run with an error code; the list itself stays available.
    """
    lim = _arl_limit(limit)
    base_root = Path(data_root) if data_root is not None else _central_data_root()
    route_dir = base_root / "runs" / "route_a"
    now_dt = now if isinstance(now, datetime) else datetime.now().astimezone()
    if now_dt.tzinfo is None:
        now_dt = now_dt.astimezone()
    warnings: List[str] = []
    entries: List[Path] = []
    try:
        if route_dir.is_dir() and not route_dir.is_symlink():
            for entry in route_dir.iterdir():
                if not entry.name.startswith(ARL_RUN_PREFIX):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_dir():
                        continue
                    if entry.resolve().parent != route_dir.resolve():
                        continue
                except OSError:
                    continue
                entries.append(entry)
    except OSError:
        warnings.append("arl_route_dir_unavailable")
    runs: List[Dict[str, Any]] = []
    for run_dir in entries:
        try:
            progress, p_err, p_present = _arl_read_json(run_dir / "run_progress.json", _ARL_SMALL_JSON_MAX_BYTES)
            solver_result, s_err, s_present = _arl_read_json(run_dir / "solver_result.json", _ARL_RESULT_MAX_BYTES)
            post_result, pp_err, pp_present = _arl_read_json(run_dir / "postprocess_result.json", _ARL_RESULT_MAX_BYTES)
            plan, plan_err, plan_present = _arl_read_json(run_dir / "solver_plan.json", _ARL_SMALL_JSON_MAX_BYTES)
            errors: List[str] = []
            for fname, err in (("run_progress.json", p_err), ("solver_result.json", s_err),
                               ("postprocess_result.json", pp_err), ("solver_plan.json", plan_err)):
                if err:
                    errors.append(f"{fname}:{err}")
            source_files = [name for name in _ARL_FILES
                            if not (run_dir / name).is_symlink() and (run_dir / name).is_file()]
            final_result = post_result if isinstance(post_result, dict) else solver_result
            final_state = _arl_result_state(final_result)
            p_status = _arl_safe_code(progress.get("status"), 60) if isinstance(progress, dict) else None
            p_stage = _arl_safe_code(progress.get("stage"), 40) if isinstance(progress, dict) else None
            has_live_progress = isinstance(progress, dict)
            if has_live_progress:
                if p_status == "running":
                    state = "running"
                elif p_status == "timeout":
                    state = "timeout"
                elif p_status == "failed":
                    state = "cleanup_failed" if final_state == "cleanup_failed" else "failed"
                elif p_status in ("solver_completed", "postprocess_completed"):
                    state = final_state if final_state in ("cleanup_failed", "failed", "timeout") else "completed"
                else:
                    state = final_state or "failed"
            elif final_state is not None:
                state = final_state
            else:
                state = "error"
                if not errors:
                    errors.append("no_progress_or_result")
            # If the progress file was present but invalid, there is no valid
            # live progress; fall back to result state when available.
            if p_present and p_err and not has_live_progress and final_state is None:
                state = "error"
            if p_present and p_err and not has_live_progress and final_state is not None:
                state = final_state
            run_id = None
            if isinstance(progress, dict):
                run_id = _arl_safe_id(progress.get("run_id"))
            if run_id is None and isinstance(plan, dict):
                run_id = _arl_safe_id(plan.get("run_id"))
            if run_id is None:
                run_id = _arl_safe_id(run_dir.name[len(ARL_RUN_PREFIX):])
            if run_id is None:
                run_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_dir.name)[:120]
            kind = _arl_safe_code(progress.get("kind"), 60) if isinstance(progress, dict) else None
            if kind != "arl4929_alpha2":
                kind = "arl4929_alpha2"
            budget = plan.get("budget") if isinstance(plan, dict) and isinstance(plan.get("budget"), dict) else {}
            solver_target = _arl_int((solver_result or {}).get("iterations_requested"))
            if solver_target is None:
                solver_target = _arl_int(budget.get("iterations_requested"))
            solver_iter = _arl_int((solver_result or {}).get("iterations_added"))
            if solver_iter is None:
                solver_iter = _arl_int((solver_result or {}).get("iterations_requested"))
            if solver_iter is None and solver_target is not None and state == "completed":
                solver_iter = solver_target
            chunk_size = _arl_int(budget.get("chunk")) or 25
            solver_chunks_total = int(math.ceil(solver_target / chunk_size)) if solver_target and solver_target > 0 else None
            solver_chunk = None
            if solver_iter is not None and chunk_size > 0:
                solver_chunk = int(math.ceil(solver_iter / chunk_size))
            p_iter = _arl_int(progress.get("iteration")) if isinstance(progress, dict) else None
            p_target = _arl_int(progress.get("iterations_target")) if isinstance(progress, dict) else None
            p_chunk = _arl_int(progress.get("chunk")) if isinstance(progress, dict) else None
            p_chunks_total = _arl_int(progress.get("chunks_total")) if isinstance(progress, dict) else None
            iteration, target, chunk, chunks_total = p_iter, p_target, p_chunk, p_chunks_total
            if isinstance(progress, dict) and p_stage == "postprocess" and p_status in ("postprocess_completed", "failed", "timeout"):
                if solver_iter is not None:
                    iteration = solver_iter
                if solver_target is not None:
                    target = solver_target
                if not chunks_total and solver_chunks_total:
                    chunks_total = solver_chunks_total
                    chunk = solver_chunk
            elif not isinstance(progress, dict):
                iteration, target = solver_iter, solver_target
                chunk, chunks_total = solver_chunk, solver_chunks_total
            elif p_stage == "solver" and (p_target is None or p_target <= 0) and solver_target:
                target = solver_target
            progress_pct = None
            if target is not None and target > 0 and iteration is not None:
                progress_pct = round(max(0.0, min(100.0, (float(iteration) / float(target)) * 100.0)), 1)
            cleanup = _arl_cleanup_info(final_result)
            elapsed_progress = _opt_float(progress.get("elapsed_s")) if isinstance(progress, dict) else None
            solver_elapsed = _opt_float((solver_result or {}).get("elapsed_s"))
            post_elapsed = _opt_float((post_result or {}).get("elapsed_s"))
            if solver_elapsed is None and isinstance(progress, dict) and p_stage == "solver":
                solver_elapsed = elapsed_progress
            if post_elapsed is None and isinstance(progress, dict) and p_stage == "postprocess":
                post_elapsed = elapsed_progress
            if isinstance(progress, dict) and state == "running":
                elapsed_s = elapsed_progress
            elif solver_elapsed is not None:
                elapsed_s = solver_elapsed
            elif post_elapsed is not None:
                elapsed_s = post_elapsed
            else:
                elapsed_s = elapsed_progress
            total_elapsed_s = None
            if solver_elapsed is not None and post_elapsed is not None:
                total_elapsed_s = round(solver_elapsed + post_elapsed, 2)
            elif solver_elapsed is not None or post_elapsed is not None:
                total_elapsed_s = solver_elapsed if solver_elapsed is not None else post_elapsed
            started_at = None
            if isinstance(progress, dict):
                started_at = _arl_iso(progress.get("started_at"))
            if started_at is None and isinstance(solver_result, dict):
                started_at = _arl_iso(solver_result.get("started_at"))
            if started_at is None and isinstance(post_result, dict):
                started_at = _arl_iso(post_result.get("started_at"))
            updated_at = None
            updated_dt = None
            if isinstance(progress, dict):
                updated_at = _arl_iso(progress.get("updated_at"))
                updated_dt = _arl_parse_dt(progress.get("updated_at"))
            if updated_at is None:
                for name in ("run_progress.json", "postprocess_result.json", "solver_result.json", "solver_plan.json"):
                    m_iso, m_dt = _arl_mtime_iso(run_dir / name)
                    if m_iso is not None:
                        updated_at, updated_dt = m_iso, m_dt
                        break
            heartbeat_age_s = None
            if isinstance(progress, dict) and updated_dt is not None:
                heartbeat_age_s = round(max(0.0, (now_dt - updated_dt).total_seconds()), 1)
            heartbeat_stale = bool(state == "running" and (heartbeat_age_s is None or heartbeat_age_s > ARL_HEARTBEAT_TIMEOUT_S))
            label = _arl_safe_code(final_result.get("label"), 100) if isinstance(final_result, dict) else None
            if label is None and isinstance(progress, dict):
                label = _arl_safe_code(progress.get("label"), 100)
            converged = False
            if isinstance(final_result, dict) and isinstance(final_result.get("converged"), bool):
                converged = final_result.get("converged") is True
            elif isinstance(progress, dict) and isinstance(progress.get("converged"), bool):
                converged = progress.get("converged") is True
            convergence_claimed = None
            if isinstance(final_result, dict) and isinstance(final_result.get("convergence_claimed"), bool):
                convergence_claimed = final_result.get("convergence_claimed") is True
            elif isinstance(progress, dict) and isinstance(progress.get("converged"), bool):
                convergence_claimed = progress.get("converged") is True
            else:
                convergence_claimed = bool(converged)
            ok_val = final_result.get("ok") if isinstance(final_result, dict) and isinstance(final_result.get("ok"), bool) else None
            run_outcome = _arl_safe_code(final_result.get("run_outcome"), 120) if isinstance(final_result, dict) else None
            if run_outcome is None and isinstance(progress, dict):
                run_outcome = _arl_safe_code(progress.get("run_outcome"), 120)
            mass_flow = final_result.get("mass_flow") if isinstance(final_result, dict) and isinstance(final_result.get("mass_flow"), dict) else {}
            if (not mass_flow or _opt_float(mass_flow.get("abs_net_imbalance_to_rhoVA_pct")) is None) and isinstance(solver_result, dict) and final_result is not solver_result:
                mass_flow = solver_result.get("mass_flow") if isinstance(solver_result.get("mass_flow"), dict) else mass_flow
            yplus = _arl_yplus_summary(final_result)
            if (yplus.get("status") is None and all(yplus.get(k) is None for k in ("min", "avg", "max", "area_fraction_le_target"))
                    and isinstance(solver_result, dict) and final_result is not solver_result):
                yplus = _arl_yplus_summary(solver_result)
            vq = _arl_vector_quantities(final_result)
            if not vq and isinstance(solver_result, dict) and final_result is not solver_result:
                vq = _arl_vector_quantities(solver_result)
            paper_status = _arl_paper_status(final_result)
            if paper_status is None and isinstance(solver_result, dict) and final_result is not solver_result:
                paper_status = _arl_paper_status(solver_result)
            solver_data_valid = None
            postprocess_data_valid = None
            for _src in (solver_result, post_result):
                if isinstance(_src, dict):
                    if isinstance(_src.get("solver_data_valid"), bool):
                        solver_data_valid = _src.get("solver_data_valid")
                    if isinstance(_src.get("postprocess_data_valid"), bool):
                        postprocess_data_valid = _src.get("postprocess_data_valid")
            run_obj = {
                "run_id": run_id,
                "kind": "arl4929_alpha2",
                "display_name": ARL_DISPLAY_NAME,
                "state": state,
                "stage": p_stage if isinstance(progress, dict) else ("postprocess" if isinstance(post_result, dict) else ("solver" if isinstance(solver_result, dict) else ("solver" if isinstance(plan, dict) else None))),
                "status": p_status if isinstance(progress, dict) and p_status else state,
                "iteration": iteration,
                "iterations_target": target,
                "chunk": chunk,
                "chunks_total": chunks_total,
                "progress_pct": progress_pct,
                "started_at": started_at,
                "updated_at": updated_at,
                "elapsed_s": elapsed_s,
                "solver_elapsed_s": solver_elapsed,
                "postprocess_elapsed_s": post_elapsed,
                "total_elapsed_s": total_elapsed_s,
                "heartbeat_age_s": heartbeat_age_s,
                "heartbeat_stale": heartbeat_stale,
                "has_live_progress": has_live_progress,
                "ok": ok_val,
                "label": label,
                "converged": bool(converged),
                "convergence_claimed": bool(convergence_claimed),
                "cleanup_complete": cleanup["cleanup_complete"],
                "scratch_cleanup_complete": cleanup["scratch_cleanup_complete"],
                "partial_cleanup": cleanup["partial_cleanup"],
                "solver_data_valid": solver_data_valid,
                "postprocess_data_valid": postprocess_data_valid,
                "run_outcome": run_outcome,
                "paper_coefficients_status": paper_status,
                "key_metrics": vq,
                "yplus_summary": yplus,
                "mass_imbalance_pct": _opt_float(mass_flow.get("abs_net_imbalance_to_rhoVA_pct")),
                "is_legacy_cleanup_defect": bool(cleanup["is_legacy_cleanup_defect"]),
                "source_files": source_files,
                "error": "; ".join(errors) if errors else None,
                "_sort_ts": updated_dt.timestamp() if updated_dt is not None else 0.0,
            }
            runs.append(run_obj)
        except Exception:  # noqa: BLE001 - one malformed run must not break the list
            warnings.append("arl_run_skipped_unreadable")
            continue
    runs.sort(key=lambda r: (r.get("_sort_ts", 0.0), str(r.get("run_id") or "")), reverse=True)
    total = len(runs)
    selected = runs[:lim]
    for r in selected:
        r.pop("_sort_ts", None)
    return {
        "ok": True,
        "read_only": True,
        "schema": ARL_RUNS_SCHEMA,
        "source_scope": "data/runs/route_a/arl4929_alpha2_*",
        "heartbeat_timeout_s": ARL_HEARTBEAT_TIMEOUT_S,
        "limit": lim,
        "total": total,
        "has_more": total > lim,
        "runs": selected,
        "warnings": warnings,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "CFDAutoPipeWorkbench/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # Keep DSH plugin child stdout/stderr quiet; optional debug via env.
        if os.environ.get("CFDAUTOPIPE_WORKBENCH_DEBUG"):
            sys.stderr.write("[workbench-api] " + (fmt % args) + "\n")

    def _headers(self, code: int, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        origin = _allowed_origin(self.headers.get("Origin"))
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")

    def _send(self, data: Any, code: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self._headers(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_raw(self, text: str, content_type: str, code: int = 200) -> None:
        body = text.encode("utf-8")
        self._headers(code, content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_png(self, body: bytes, sha256: str | None = None, code: int = 200) -> None:
        self._headers(code, "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if isinstance(sha256, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", sha256):
            self.send_header("X-Content-SHA256", sha256)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _write_origin_allowed(self) -> bool:
        """Allow local/DSH origins for the single user-confirmation write.

        A browser request carrying an unapproved Origin is refused.  Non-browser
        local calls without Origin remain possible, but browser cross-site
        fetch metadata is refused as well.  This is a CSRF guard, not auth.
        """
        origin = self.headers.get("Origin")
        if origin is not None and not _allowed_origin(origin):
            return False
        if origin is None:
            site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if site == "cross-site":
                return False
        return True

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self.headers.get("Origin")
        if origin and not _allowed_origin(origin):
            self._headers(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._headers(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        try:
            u = urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            qs = parse_qs(u.query)
            if path == "/api/health":
                self._send({"ok": True, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                            "service": "cfdautopipe-workbench-api",
                            "read_only": False,
                            "read_only_except": ["job_focus"],
                            "write_scope": ["job_focus"],
                            "write_endpoints": ["POST /api/job_focus"],
                            "compute_enabled": False})
            elif path == "/api/job_focus/options":
                self._send(job_focus_options())
            elif path == "/api/overview":
                self._send(overview())
            elif path == "/api/examples":
                self._send(examples())
            elif path == "/api/knowledge":
                self._send(search_knowledge(
                    (qs.get("q") or [""])[0],
                    topic=(qs.get("topic") or [""])[0],
                    limit=(qs.get("limit") or ["5"])[0]))
            elif path == "/api/knowledge/maps":
                # Read-only curated knowledge-map snapshots (fixed whitelist).
                try:
                    from cfdautopipe.knowledge_maps import list_maps

                    self._send(list_maps())
                except Exception:  # noqa: BLE001 - never leak host paths/tracebacks
                    self._send({"ok": False, "message": "knowledge maps are temporarily unavailable", "maps": []}, 503)
            elif path.startswith("/api/knowledge/maps/"):
                try:
                    map_id = unquote(path[len("/api/knowledge/maps/"):], errors="strict")
                except Exception:  # noqa: BLE001
                    map_id = ""
                try:
                    from cfdautopipe.knowledge_maps import get_map

                    result = get_map(map_id)
                except Exception:  # noqa: BLE001
                    result = {"ok": False, "http_status": 503,
                              "error": {"code": "maps_unavailable",
                                        "message": "knowledge maps are temporarily unavailable"}}
                if result.get("ok") is True:
                    self._send(result)
                elif result.get("not_found"):
                    self._send({"ok": False, "not_found": True, "message": "knowledge map not found"}, 404)
                else:
                    err = result.get("error") if isinstance(result.get("error"), dict) else {}
                    self._send({"ok": False, "error": {
                        "code": str(err.get("code") or "map_unavailable"),
                        "message": str(err.get("message") or "knowledge map data is currently unavailable"),
                    }}, int(result.get("http_status") or 503))
            elif (path in ("/api/knowledge/evidence", "/api/knowledge/item")
                  or path.startswith("/api/knowledge/evidence/")
                  or path.startswith("/api/knowledge/item/")):
                if path in ("/api/knowledge/evidence", "/api/knowledge/item"):
                    evidence_id = ""
                else:
                    prefix = ("/api/knowledge/evidence/"
                              if path.startswith("/api/knowledge/evidence/")
                              else "/api/knowledge/item/")
                    try:
                        evidence_id = unquote(path[len(prefix):], errors="strict")
                    except Exception:  # noqa: BLE001
                        evidence_id = ""
                result = knowledge_evidence(evidence_id)
                if result.get("ok") is True:
                    self._send(result)
                elif result.get("not_found"):
                    self._send({"ok": False, "not_found": True, "message": "evidence not found"}, 404)
                else:
                    self._send({"ok": False, "message": str(result.get("message") or "knowledge service unavailable")}, 503)
            elif path in ("/api/knowledge/export", "/api/knowledge/citations"):
                status, payload, ctype = knowledge_export(parse_qs(u.query, keep_blank_values=True))
                if ctype is None:
                    self._send(payload, status)
                else:
                    self._send_raw(str(payload), ctype, status)
            elif path == "/api/runs":
                try:
                    n = int((qs.get("limit") or ["5"])[0])
                except ValueError:
                    n = 5
                self._send(_recent_runs(n))
            elif path == "/api/arl_runs":
                try:
                    self._send(arl_runs_list((qs.get("limit") or [str(ARL_RUN_LIMIT_MAX)])[0]))
                except Exception:  # noqa: BLE001 - read-only index degrades safely
                    self._send({"ok": False, "read_only": True,
                                "message": "ARL run index temporarily unavailable", "runs": []}, 503)
            elif path == "/api/ansr/probe":
                self._send(_ansr_probe((qs.get("case") or ["A"])[0]))
            elif path == "/api/artifacts":
                try:
                    n = int((qs.get("limit") or ["12"])[0])
                except ValueError:
                    n = 12
                self._send(_artifacts_overview(n))
            elif path == "/api/research":
                # Read-only research/validation asset catalog (fixed built-in
                # records + optional fixed-path private overlay; no request path).
                try:
                    result = research_archive()
                except Exception:  # noqa: BLE001 - structured, path-free failure
                    from cfdautopipe.research_catalog import empty_research_payload

                    result = empty_research_payload()
                self._send(result, 200 if result.get("ok") is True else 503)
            elif re.match(r"^/api/jobs/[^/]+/field_slices/[^/]+$", path):
                try:
                    parts = path.split("/")
                    job_id = unquote(parts[3], errors="strict")
                    fname = unquote(parts[5], errors="strict")
                except Exception:  # noqa: BLE001
                    job_id, fname = "", ""
                png = job_field_slice_png(job_id, fname)
                if png.get("ok") is True:
                    self._send_png(png["bytes"], png.get("sha256"))
                else:
                    self._send({"ok": False, "message": "not found"}, 404)
            elif path == "/api/jobs":
                self._send(jobs_list(
                    status=(qs.get("status") or ["active"])[0],
                    route=(qs.get("route") or [None])[0],
                    limit=(qs.get("limit") or ["50"])[0],
                    cursor=(qs.get("cursor") or [None])[0],
                    order=(qs.get("order") or [None])[0],
                ))
            elif path.startswith("/api/jobs/"):
                job_id = path[len("/api/jobs/"):]
                result = jobs_detail(job_id)
                if not result.get("ok") and result.get("not_found"):
                    self._send({"ok": False, "message": "not found"}, 404)
                else:
                    self._send(result)
            elif path == "/api/batches":
                result = batches_list((qs.get("limit") or ["20"])[0])
                self._send(result, 200 if result.get("ok") is True else 503)
            elif path.startswith("/api/batches/"):
                try:
                    batch_id = unquote(path[len("/api/batches/"):], errors="strict")
                except Exception:  # noqa: BLE001
                    batch_id = ""
                result = batches_detail(batch_id)
                if result.get("ok") is True:
                    self._send(result)
                elif result.get("not_found"):
                    self._send({"ok": False, "message": "not found"}, 404)
                else:
                    self._send({"ok": False, "read_only": True,
                                "error_code": result.get("error_code") or "batch_progress_unavailable",
                                "message": "batch progress is temporarily unavailable"}, 503)
            else:
                self._send({"ok": False, "message": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._send({"ok": False, "message": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        try:
            u = urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            if path not in ("/api/preflight", "/api/job_focus"):
                self._send({"ok": False, "message": "not found"}, 404)
                return
            if path == "/api/job_focus" and not self._write_origin_allowed():
                self._send({"ok": False, "errors": ["origin not allowed"],
                            "message": "origin not allowed"}, 403)
                return
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send({"ok": False, "errors": ["Content-Type must be application/json"]}, 415)
                return
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                n = 0
            if n < 0 or n > MAX_BODY:
                self._send({"ok": False, "errors": ["request body too large"]}, 413)
                return
            raw = self.rfile.read(n) if n else b""
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:  # noqa: BLE001
                self._send({"ok": False, "errors": ["invalid JSON body"]}, 400)
                return
            if not isinstance(payload, dict):
                self._send({"ok": False, "errors": ["JSON body must be an object"]}, 400)
                return
            if path == "/api/preflight":
                self._send(preflight(payload.get("yaml_path")))
                return
            result = job_focus_confirm(payload)
            status = int(result.get("http_status") or (200 if result.get("ok") is True else 400))
            self._send(result, status)
        except Exception as exc:  # noqa: BLE001
            self._send({"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}, 500)


def make_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, int(port)), Handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Local JSON bridge for the CFD workbench UI (read-only except user-confirmed job focus)")
    ap.add_argument("--host", default=os.environ.get("CFDAUTOPIPE_WORKBENCH_HOST", DEFAULT_HOST))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("CFDAUTOPIPE_WORKBENCH_PORT", str(DEFAULT_PORT))))
    args = ap.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Refusing to bind non-loopback host; CFD workbench API is local-only", file=sys.stderr)
        return 2
    try:
        srv = make_server(args.host, args.port)
    except OSError as exc:
        # Another DSH window/profile may already own the bridge; that is fine.
        print(f"CFD workbench API unavailable on {args.host}:{args.port}: {exc}")
        return 0
    print(f"CFD workbench API (read-only except user-confirmed job focus) on http://{args.host}:{args.port}")
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
