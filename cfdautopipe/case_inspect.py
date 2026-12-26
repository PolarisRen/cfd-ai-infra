"""Read-only case / project information inspection (``cfdautopipe.case_inspection.v1``).

The public entry points are :func:`inspect_case` (structured dict),
:func:`inspect_case_json` and the CLI::

    python -m cfdautopipe inspect-case <file-or-run-dir> [--json]
    python -m cfdautopipe.case_inspect <file-or-run-dir> [--json]

Safety contract
---------------
* Source files are opened read-only (``rb`` / h5py ``r`` / zipfile ``r``).
  Nothing is saved, initialized, iterated or edited.
* The top-level input (and companion files) are SHA-256 hashed before and
  after the read; ``hash_unchanged`` reports the comparison.
* Static reading is the default and needs no Fluent / STAR-CCM+ licence.
  ``--app`` is an explicit opt-in for a live read-only reopen (licence and
  extra wall time required; never saves and never runs solver iterations).
* No user macro / journal / UDF / Python script is ever executed.  The
  optional STAR-CCM+ live readback writes its own fixed-purpose readback
  macro (only two escaped string literals differ) into a private temp
  directory and never opens a user macro.
* Every inspection runs in a killable worker subprocess so a wall-clock
  timeout can be enforced (``--timeout-s``, default 60 s).

Unknown / unavailable fields are ``null`` with a reason in
``missing_fields``; nothing is inferred without saying so.
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "cfdautopipe.case_inspection.v1"
MODULE_VERSION = "1.0.0"
DEFAULT_TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 3600.0
MIN_TIMEOUT_S = 0.05

_REPO = Path(__file__).resolve().parent.parent
_WORKER_MARKER = "__CFDAUTOPIPE_CASE_INSPECT_JSON__"

#: Fixed test-only hook (sleep / injected permission error).  Never used in
#: normal operation.
_TEST_HOOK_ENV = "CFDAUTOPIPE_CASE_INSPECT_TEST_HOOK"

_MAX_METADATA_JSON_BYTES = 16 * 1024 * 1024
_MAX_H5_SETTINGS_BYTES = 64 * 1024 * 1024
_MAX_SIM_TAIL_BYTES = 96 * 1024 * 1024
_MAX_GEOMETRY_BYTES = 768 * 1024 * 1024
_MAX_STEP_PARSE_BYTES = 128 * 1024 * 1024
_MAX_STL_ASCII_BYTES = 96 * 1024 * 1024
_MAX_BOUNDS_NODES = 2_000_000

_RUN_METADATA_READ = (
    "run.json",
    "result.json",
    "run_summary.json",
    "config_snapshot.json",
    "setup_readback.json",
    "readback_summary.properties",
    "mesh_report.txt",
)
_RUN_METADATA_JSON = (
    "run.json",
    "result.json",
    "run_summary.json",
    "config_snapshot.json",
    "setup_readback.json",
)

_FORMAT_BY_SUFFIX = (
    (".cas.h5", "fluent_case_h5", "fluent"),
    (".cas.gz", "fluent_case_legacy", "fluent"),
    (".cas", "fluent_case_legacy", "fluent"),
    (".dat.h5", "fluent_data_h5", "fluent"),
    (".dat.gz", "fluent_data_legacy", "fluent"),
    (".dat", "fluent_data_legacy", "fluent"),
    (".msh.h5", "fluent_mesh_h5", "fluent"),
    (".msh.gz", "mesh_generic", None),
    (".msh", "mesh_generic", None),
    (".sim", "starccm_sim", "starccm"),
    (".stl", "geometry_stl", "geometry"),
    (".step", "geometry_step", "geometry"),
    (".stp", "geometry_step", "geometry"),
    (".scdocx", "geometry_scdocx", "geometry"),
    (".h5", "hdf5_generic", None),
    (".hdf5", "hdf5_generic", None),
)

_FLUENT_FORMATS = {
    "fluent_case_h5", "fluent_case_legacy", "fluent_data_h5",
    "fluent_data_legacy", "fluent_mesh_h5",
}


class CaseInspectError(Exception):
    """Structured failure raised by an inspection reader."""

    def __init__(self, code: str, message: str, *, kind: str = "read_error",
                 stage: Optional[str] = None):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.kind = str(kind)
        self.stage = stage


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _numpy_info() -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    for name in ("numpy", "h5py"):
        try:
            mod = __import__(name)
            out[name] = str(getattr(mod, "__version__", None))
        except Exception:  # noqa: BLE001 - optional dependency probe
            out[name] = None
    return out


def _jsonable(obj: Any) -> Any:
    """Convert numpy / path / bytes values to JSON-safe primitives."""
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj).decode("utf-8", "replace")
    if isinstance(obj, Path):
        return str(obj)
    # numpy scalars / arrays without importing numpy at module import time
    if hasattr(obj, "item") and getattr(obj, "ndim", None) == 0:
        try:
            return _jsonable(obj.item())
        except Exception:  # noqa: BLE001
            pass
    if hasattr(obj, "tolist"):
        try:
            return _jsonable(obj.tolist())
        except Exception:  # noqa: BLE001
            pass
    return str(obj)


def _text_of(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, (list, tuple)):
        return "\n".join(_text_of(v) for v in value)
    return str(value)


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    try:
        f = float(str(value).strip().strip('"'))
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value == int(value) else None
    try:
        s = str(value).strip().strip('"')
        return int(float(s)) if re.fullmatch(r"[-+]?\d+(?:\.0+)?", s) else None
    except (TypeError, ValueError):
        return None


def _fluent_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    s = str(value or "").strip().lower()
    if s in ("#t", "true", "1", "yes"):
        return True
    if s in ("#f", "false", "0", "no"):
        return False
    return None


def _first_present(mapping: Dict[str, Any], keys: Iterable[str],
                   default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _dedupe_keep(items: Iterable[Any]) -> List[Any]:
    out: List[Any] = []
    for item in items:
        if item is None:
            continue
        if item not in out:
            out.append(item)
    return out


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def _exc_to_error(exc: BaseException, stage: str) -> CaseInspectError:
    if isinstance(exc, CaseInspectError):
        if exc.stage is None:
            exc.stage = stage
        return exc
    if isinstance(exc, PermissionError):
        return CaseInspectError("permission_denied", f"{type(exc).__name__}: {exc}",
                                kind="permission_denied", stage=stage)
    if isinstance(exc, FileNotFoundError):
        return CaseInspectError("not_found", f"{type(exc).__name__}: {exc}",
                                kind="not_found", stage=stage)
    if isinstance(exc, IsADirectoryError):
        return CaseInspectError("is_a_directory", f"{type(exc).__name__}: {exc}",
                                kind="bad_input", stage=stage)
    if isinstance(exc, subprocess.TimeoutExpired):
        return CaseInspectError("timeout", "操作超时", kind="timeout", stage=stage)
    if isinstance(exc, MemoryError):
        return CaseInspectError("out_of_memory", f"{type(exc).__name__}: {exc}",
                                kind="read_error", stage=stage)
    if isinstance(exc, OSError):
        winerror = getattr(exc, "winerror", None)
        if winerror in (5, 32, 33) or getattr(exc, "errno", None) in (13,):
            return CaseInspectError("permission_denied", f"{type(exc).__name__}: {exc}",
                                    kind="permission_denied", stage=stage)
        return CaseInspectError("os_error", f"{type(exc).__name__}: {exc}",
                                kind="read_error", stage=stage)
    return CaseInspectError("read_error", f"{type(exc).__name__}: {exc}",
                            kind="read_error", stage=stage)


# ---------------------------------------------------------------------------
# Hash / read-set helpers
# ---------------------------------------------------------------------------

def _looks_like_case_file(name: str) -> bool:
    low = name.lower()
    return low.endswith((".sim", ".cas.h5", ".cas", ".cas.gz", ".msh.h5",
                         ".msh", ".msh.gz", ".dat.h5", ".dat")) or low in ("case.h5", "data.h5")


def _select_primary_case_file(directory: Path) -> Optional[Path]:
    """Pick the most likely final case file inside one run directory."""
    try:
        entries = [p for p in directory.iterdir() if p.is_file()]
    except OSError:
        return None
    by_name = {p.name.lower(): p for p in entries}
    preferred = ("external_sphere.sim", "case.cas.h5", "case.h5", "case.cas",
                 "case.dat.h5", "case.msh.h5", "case.msh")
    for name in preferred:
        p = by_name.get(name)
        if p is not None and p.stat().st_size > 0:
            return p
    sims = [p for p in entries if p.name.lower().endswith(".sim") and p.stat().st_size > 0]
    if sims:
        return max(sims, key=lambda p: (p.stat().st_mtime_ns, p.stat().st_size))
    cases = [p for p in entries if p.name.lower().endswith((".cas.h5", ".cas"))
             and p.stat().st_size > 0]
    if cases:
        return max(cases, key=lambda p: (p.stat().st_mtime_ns, p.stat().st_size))
    for name in ("case.h5",):
        p = by_name.get(name)
        if p is not None and p.stat().st_size > 0:
            return p
    return None


def _companion_candidates_for(path: Path, fmt: str) -> List[Path]:
    """Possible companion files for a single case/data file (same folder)."""
    name = path.name
    low = name.lower()
    folder = path.parent
    out: List[Path] = []
    if fmt in ("fluent_case_h5", "fluent_case_legacy") or low in ("case.h5", "case.cas.h5"):
        if low.endswith(".cas.h5"):
            stem = name[:-7]
            out += [folder / (stem + ".dat.h5"), folder / (stem + ".dat")]
        elif low.endswith(".cas.gz"):
            stem = name[:-7]
            out += [folder / (stem + ".dat.h5"), folder / (stem + ".dat"), folder / (stem + ".dat.gz")]
        elif low.endswith(".cas"):
            stem = name[:-4]
            out += [folder / (stem + ".dat.h5"), folder / (stem + ".dat"), folder / (stem + ".dat.gz")]
        elif low.endswith(".h5"):
            stem = name[:-3]
            out += [folder / (stem + ".dat.h5"), folder / (stem + ".dat"), folder / "data.h5", folder / "data.dat.h5"]
        # common CFDAutoPipe run naming: case.cas.h5 + data.dat.h5
        if low.startswith("case"):
            out += [folder / "data.dat.h5", folder / "data.h5", folder / "data.dat"]
    elif fmt in ("fluent_data_h5", "fluent_data_legacy"):
        if low.endswith(".dat.h5"):
            stem = name[:-7]
            out += [folder / (stem + ".cas.h5"), folder / (stem + ".cas")]
        elif low.endswith(".dat"):
            stem = name[:-4]
            out += [folder / (stem + ".cas.h5"), folder / (stem + ".cas"), folder / (stem + ".cas.gz")]
        elif low == "data.h5":
            out += [folder / "case.cas.h5", folder / "case.h5", folder / "case.cas"]
    seen = set()
    result = []
    for p in out:
        key = str(p).lower()
        if key not in seen and p.is_file() and p.resolve() != path.resolve():
            seen.add(key)
            result.append(p)
    return result


def _collect_run_read_files(run_dir: Path) -> List[Path]:
    """Deterministic read-set inside a run directory (used for hashing)."""
    files: List[Path] = []
    for name in _RUN_METADATA_READ:
        p = run_dir / name
        if p.is_file():
            files.append(p)
    primary = _select_primary_case_file(run_dir)
    if primary is not None:
        files.append(primary)
        low = primary.name.lower()
        if low.endswith(".cas.h5") or low.endswith(".cas") or low == "case.h5":
            fmt = "fluent_case_h5" if low.endswith(".h5") else "fluent_case_legacy"
            if fmt == "fluent_case_h5" and low == "case.h5":
                fmt = "fluent_case_h5"
            for c in _companion_candidates_for(primary, fmt):
                if c.parent.resolve() == run_dir.resolve():
                    files.append(c)
                    break
    uniq: Dict[str, Path] = {}
    for p in files:
        uniq[str(p).lower()] = p
    return sorted(uniq.values(), key=lambda p: p.name.lower())


def hash_path(path: Path) -> Dict[str, Any]:
    """SHA-256 for one file, or a composite of the deterministic run read-set."""
    path = Path(path)
    if path.is_file():
        sha = _sha256_file(path)
        size = path.stat().st_size
        return {
            "scope": "single_file",
            "sha256": sha,
            "bytes": size,
            "files": [{"path": str(path.resolve()), "relative_name": path.name,
                       "sha256": sha, "bytes": size}],
        }
    if path.is_dir():
        files = [p for p in _collect_run_read_files(path) if p.is_file()]
        if not files:
            return {"scope": "directory_read_set", "sha256": None, "bytes": 0, "files": []}
        manifest = []
        total = 0
        for p in files:
            sha = _sha256_file(p)
            size = p.stat().st_size
            total += size
            manifest.append(f"{p.name}\t{sha}\t{size}")
        composite = hashlib.sha256("\n".join(manifest).encode("utf-8")).hexdigest()
        return {
            "scope": "directory_read_set",
            "sha256": composite,
            "bytes": total,
            "files": [{"path": str(p.resolve()), "relative_name": p.name,
                       "sha256": _sha256_file(p), "bytes": p.stat().st_size} for p in files],
        }
    raise FileNotFoundError(str(path))


# ---------------------------------------------------------------------------
# Format detection / input resolution
# ---------------------------------------------------------------------------

def _suffix_format(name: str) -> Optional[Tuple[str, str, Optional[str]]]:
    low = name.lower()
    for suffix, fmt, solver in _FORMAT_BY_SUFFIX:
        if low.endswith(suffix):
            return fmt, suffix, solver
    return None


def _sniff_bytes(path: Path) -> Dict[str, Any]:
    """Small bounded content sniff for unknown extensions and HDF5 kind."""
    try:
        with path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        return {}
    out: Dict[str, Any] = {}
    if head.startswith(b"\x89HDF\r\n\x1a\n"):
        out["kind"] = "hdf5"
    elif head.startswith(b"PK\x03\x04"):
        out["kind"] = "zip"
    elif head.startswith(b"{'Binary':") and b"'ClassName': 'STAR'" in head[:256]:
        out["kind"] = "starccm_sim"
    elif head.startswith(b"$MeshFormat"):
        out["kind"] = "gmsh_msh"
    elif head.lstrip().lower().startswith(b"solid") and b"facet" in head.lower():
        out["kind"] = "stl_ascii"
    elif head.lstrip().upper().startswith(b"ISO-10303-21"):
        out["kind"] = "step"
    elif b"ANSYS" in head or b"Fluent" in head or head.startswith(b"(0 "):
        out["kind"] = "fluent_legacy_or_text"
    return out


def _sniff_hdf5_kind(path: Path) -> Tuple[str, str]:
    """Return (source_format, detail) for an HDF5 file by root layout."""
    try:
        import h5py
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError(
            "h5py_unavailable",
            f"读取 HDF5 需要 h5py，但导入失败：{type(exc).__name__}: {exc}",
            kind="app_unavailable", stage="detect_format")
    try:
        try:
            f = h5py.File(path, "r", locking=False)
        except TypeError:
            f = h5py.File(path, "r")
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError(
            "invalid_hdf5", f"不是有效的 HDF5 文件或已损坏：{type(exc).__name__}: {exc}",
            kind="invalid_file", stage="detect_format")
    try:
        keys = set(f.keys())
        low = path.name.lower()
        if "results" in keys and "meshes" not in keys:
            return "fluent_data_h5", "hdf5:results"
        if "meshes" in keys:
            if "Rampant Variables" in f.get("settings", {}) or low.endswith(".cas.h5") or "case" in low:
                return "fluent_case_h5" if "Rampant Variables" in f.get("settings", {}) else "fluent_mesh_h5", "hdf5:meshes"
            return "fluent_mesh_h5", "hdf5:meshes"
        return "hdf5_generic", "hdf5:root=" + ",".join(sorted(keys)[:12])
    finally:
        try:
            f.close()
        except Exception:  # noqa: BLE001
            pass


def detect_format(path: str | os.PathLike[str], *, sniff_h5: bool = True) -> Dict[str, Any]:
    """Detect what a file is; directories are reported as ``project_run_dir``.

    This is a cheap, bounded, read-only probe.  For ``.h5`` / unknown
    extensions it may sniff HDF5 root keys.
    """
    p = Path(os.fspath(path))
    if p.is_dir():
        return {"source_format": "project_run_dir", "solver": None,
                "detected_by": "filesystem", "notes": ["directory input"]}
    suffix = _suffix_format(p.name)
    info: Dict[str, Any] = {
        "source_format": None, "solver": None, "detected_by": None,
        "matched_extension": None, "notes": [],
    }
    if suffix is not None:
        fmt, ext, solver = suffix
        info.update(source_format=fmt, solver=solver, matched_extension=ext,
                    detected_by="extension")
    elif p.is_file():
        sniff = _sniff_bytes(p)
        kind = sniff.get("kind")
        if kind == "starccm_sim":
            info.update(source_format="starccm_sim", solver="starccm", detected_by="content")
        elif kind == "hdf5":
            fmt, detail = _sniff_hdf5_kind(p)
            info.update(source_format=fmt, detected_by="content",
                        solver="fluent" if fmt.startswith("fluent_") else None,
                        notes=[detail])
        elif kind == "step":
            info.update(source_format="geometry_step", solver="geometry", detected_by="content")
        elif kind == "gmsh_msh":
            info.update(source_format="mesh_generic", solver=None, detected_by="content")
        elif kind == "stl_ascii":
            info.update(source_format="geometry_stl", solver="geometry", detected_by="content")
        elif kind == "zip":
            info.update(source_format="zip_unknown", solver=None, detected_by="content")
        elif kind == "fluent_legacy_or_text":
            info.update(source_format="fluent_mesh_legacy", solver="fluent", detected_by="content")
        else:
            info.update(source_format="unknown", solver=None, detected_by="content")
    else:
        info.update(source_format="missing", solver=None, detected_by=None)
    if info["source_format"] == "hdf5_generic" and sniff_h5 and p.is_file() and p.stat().st_size > 0:
        fmt, detail = _sniff_hdf5_kind(p)
        info.update(source_format=fmt, detected_by="content", notes=list(info["notes"]) + [detail])
        if fmt.startswith("fluent_"):
            info["solver"] = "fluent"
    return info


def resolve_input_path(path: str | os.PathLike[str]) -> Tuple[Path, str, Optional[Dict[str, Any]]]:
    """Resolve a file / run dir / project dir into (path, input_kind, resolution)."""
    raw = Path(os.fspath(path))
    try:
        raw_abs = Path(os.path.abspath(str(raw)))
    except OSError as exc:
        raise _exc_to_error(exc, "resolve_input") from exc
    if not raw_abs.exists():
        raise CaseInspectError("not_found", f"输入路径不存在：{raw_abs}", kind="not_found",
                               stage="resolve_input")
    if raw_abs.is_file():
        return raw_abs, "file", None
    if not raw_abs.is_dir():
        raise CaseInspectError("unsupported_input", f"输入不是普通文件或目录：{raw_abs}",
                               kind="bad_input", stage="resolve_input")
    # directory: is it already a run dir (metadata JSON or a case file at top)?
    top_names = set()
    has_case = False
    try:
        for child in raw_abs.iterdir():
            if child.is_file():
                top_names.add(child.name.lower())
                if _looks_like_case_file(child.name):
                    has_case = True
    except PermissionError as exc:
        raise _exc_to_error(exc, "resolve_input") from exc
    if (top_names & {n.lower() for n in _RUN_METADATA_READ}) or has_case:
        return raw_abs, "directory", None
    runs = raw_abs / "runs"
    if runs.is_dir():
        candidates = []
        try:
            for child in runs.iterdir():
                if child.is_dir():
                    candidates.append(child)
        except PermissionError as exc:
            raise _exc_to_error(exc, "resolve_input") from exc
        if candidates:
            # newest run directory by mtime, deterministic tie-break by name
            latest = max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name))
            return latest, "directory", {
                "resolved_from": str(raw_abs),
                "resolution": "latest_run_in_projects_runs",
                "selected": latest.name,
            }
    raise CaseInspectError(
        "not_a_run_directory",
        f"目录既不是运行目录（缺少 run.json/result.json 等元数据），也没有可识别的 case/几何文件：{raw_abs}",
        kind="bad_input", stage="resolve_input")


# ---------------------------------------------------------------------------
# Result skeleton / bookkeeping
# ---------------------------------------------------------------------------

def _empty_mesh() -> Dict[str, Any]:
    return {
        "cells": None, "faces": None, "interior_faces": None,
        "nodes": None, "vertices": None,
        "dimension": None, "units": None,
        "cell_zones": None, "face_zones": None, "node_zones": None, "zone_count": None,
        "regions": None, "boundaries": None,
        "bounds": None, "bounds_m": None,
        "quality": None, "details": {},
    }


def _empty_result(requested_path: str = "") -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "status": "error",
        "source_path": None,
        "requested_path": str(requested_path or ""),
        "input_kind": None,
        "source_format": None,
        "file_extension": None,
        "detected_by": None,
        "solver": None,
        "version": None,
        "version_detail": None,
        "read_only": True,
        "access_mode": "static-readonly",
        "source_bytes": None,
        "source_sha256_before": None,
        "source_sha256_after": None,
        "hash_unchanged": None,
        "hash_scope": None,
        "companions_unchanged": None,
        "hashed_files": [],
        "companion_files": [],
        "mesh": _empty_mesh(),
        "zones": {"cell": None, "face": None, "node": None, "region": None, "boundary": None},
        "boundaries": None,
        "physics": {"models": None, "solver_type": None, "time": None,
                    "energy": None, "turbulence": None, "details": {}},
        "materials": None,
        "solver_settings": {"discretization": None, "under_relaxation": None,
                            "residual_criteria": None, "raw": {}, "notes": []},
        "reference_values": None,
        "iteration": {"current": None, "max": None, "source": None, "details": {}},
        "convergence": {"converged": None, "stop_reason": None,
                        "latest_residuals": None, "residual_history": None},
        "forces": {"values": None, "forces_complete": None, "reference": None,
                   "reports": None, "history_available": None, "source": None},
        "reports": None,
        "fields": None,
        "geometry": None,
        "run": None,
        "populated_sections": [],
        "missing_fields": [],
        "limitations": [],
        "warnings": [],
        "provenance": {
            "reader": "cfdautopipe.case_inspect",
            "module_version": MODULE_VERSION,
            "schema": SCHEMA,
            "access_mode": "static-readonly",
            "no_solver_started": True,
            "solver_session_started": False,
            "solver_iterations_executed": False,
            "saved_solver_state": False,
            "no_save_or_write_to_source": True,
            "no_arbitrary_code_execution": True,
            "generated_at_utc": _utc_now(),
            "steps": [],
        },
        "error": None,
    }


_GENERIC_LIMITATIONS = [
    "静态只读：不加载求解器会话、不初始化、不迭代、不保存 case/data，不执行用户宏、journal、UDF 或脚本。",
    "静态解析不进行网格检查或质量计算；网格质量字段为 null 表示未验证，不等于质量合格。",
    "缺失字段在 missing_fields 中逐项给出原因；null 不代表 0，空列表只表示确实读到 0 条记录。",
    "结果只描述文件里记录的状态，不表示已收敛、已验证或网格无关。",
]


def _add_missing(res: Dict[str, Any], field: str, reason: str) -> None:
    for item in res["missing_fields"]:
        if item.get("field") == field:
            if reason and reason not in item.get("reason", ""):
                item["reason"] = (item.get("reason", "") + "；" + reason).strip("；")
            return
    res["missing_fields"].append({"field": field, "reason": str(reason)})


def _add_limitation(res: Dict[str, Any], text: str) -> None:
    if text and text not in res["limitations"]:
        res["limitations"].append(text)


def _add_warning(res: Dict[str, Any], text: str) -> None:
    if text and text not in res["warnings"]:
        res["warnings"].append(text)


def _add_step(res: Dict[str, Any], name: str, ok: bool, detail: Any = None) -> None:
    step: Dict[str, Any] = {"name": name, "ok": bool(ok)}
    if detail is not None:
        step["detail"] = detail if isinstance(detail, (str, int, float, bool, type(None))) else _jsonable(detail)
    res["provenance"].setdefault("steps", []).append(step)


def _get_path(obj: Any, dotted: str) -> Any:
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return "__MISSING__"
        cur = cur[part]
    return cur


def _value_filled(value: Any) -> bool:
    if value == "__MISSING__" or value is None:
        return False
    if isinstance(value, dict):
        # a skeleton dict full of null fields is not "filled"
        return any(_value_filled(v) for v in value.values())
    if isinstance(value, list):
        return len(value) > 0
    return True


def _prune_missing(res: Dict[str, Any]) -> None:
    kept = []
    seen = set()
    for item in res.get("missing_fields") or []:
        field = str(item.get("field") or "")
        if not field:
            continue
        if "[" not in field and "*" not in field:
            if _value_filled(_get_path(res, field)):
                continue
        key = (field, item.get("reason"))
        if key in seen:
            continue
        seen.add(key)
        kept.append({"field": field, "reason": str(item.get("reason") or "")})
    res["missing_fields"] = kept


def _compute_populated(res: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    mesh = res.get("mesh") or {}
    if any(mesh.get(k) is not None for k in
           ("cells", "faces", "interior_faces", "nodes", "vertices", "dimension")) or mesh.get("quality"):
        out.append("mesh")
    zones = res.get("zones") or {}
    if any(zones.get(k) is not None for k in ("cell", "face", "node", "region", "boundary")):
        out.append("zones")
    if res.get("boundaries") is not None:
        out.append("boundaries")
    physics = res.get("physics") or {}
    if physics.get("models") is not None or physics.get("solver_type") or physics.get("time") \
            or physics.get("energy") is not None or physics.get("turbulence") or physics.get("details"):
        out.append("physics")
    if res.get("materials") is not None:
        out.append("materials")
    ss = res.get("solver_settings") or {}
    if ss.get("discretization") or ss.get("under_relaxation") or ss.get("residual_criteria") or ss.get("raw"):
        out.append("solver_settings")
    if res.get("reference_values") is not None:
        out.append("reference_values")
    it = res.get("iteration") or {}
    if it.get("current") is not None or it.get("max") is not None:
        out.append("iteration")
    conv = res.get("convergence") or {}
    if conv.get("converged") is not None or conv.get("latest_residuals") or conv.get("residual_history"):
        out.append("convergence")
    forces = res.get("forces") or {}
    if forces.get("values") or forces.get("forces_complete") is not None or forces.get("reports"):
        out.append("forces")
    if res.get("reports"):
        out.append("reports")
    if res.get("fields"):
        out.append("fields")
    if res.get("geometry"):
        out.append("geometry")
    if res.get("run"):
        out.append("run")
    return out


def _finalize(res: Dict[str, Any], t0: float) -> Dict[str, Any]:
    _prune_missing(res)
    res["populated_sections"] = _compute_populated(res)
    for text in _GENERIC_LIMITATIONS:
        _add_limitation(res, text)
    if res.get("error"):
        res["status"] = "error"
    elif res.get("missing_fields"):
        res["status"] = "partial"
    else:
        res["status"] = "ok"
    prov = res.setdefault("provenance", {})
    prov["elapsed_s"] = round(time.perf_counter() - t0, 3)
    prov["finished_at_utc"] = _utc_now()
    prov["python"] = sys.version.split()[0]
    prov["platform"] = sys.platform
    prov["libraries"] = _numpy_info()
    return _jsonable(res)


def _set_error(res: Dict[str, Any], err: CaseInspectError) -> None:
    res["error"] = {
        "code": err.code,
        "kind": err.kind,
        "message": err.message,
        "stage": err.stage,
    }


def _error_result(res: Dict[str, Any], err: CaseInspectError) -> Dict[str, Any]:
    _set_error(res, err)
    _add_step(res, (err.stage or "inspect"), False, f"{err.code}: {err.message}")
    if not res["missing_fields"]:
        _add_missing(res, "*", f"读取失败（{err.code}）：{err.message}")
    return res


def _apply_hash_before(res: Dict[str, Any], hb: Dict[str, Any]) -> None:
    res["source_sha256_before"] = hb.get("sha256")
    res["source_bytes"] = hb.get("bytes")
    res["hash_scope"] = hb.get("scope")


def _apply_hash_after(res: Dict[str, Any], ha: Dict[str, Any],
                      hb: Dict[str, Any]) -> None:
    res["source_sha256_after"] = ha.get("sha256")
    res["hash_unchanged"] = bool(hb.get("sha256") == ha.get("sha256"))
    res["hashed_files"] = ha.get("files") or []
    res["provenance"]["hash_scope"] = ha.get("scope")
    res["provenance"]["hash_algorithm"] = "sha256"
    res["provenance"]["hash_method"] = (
        "single file content hash" if ha.get("scope") == "single_file"
        else "sha256 of sorted 'name<TAB>sha256<TAB>bytes' manifest over the deterministic run read-set"
    )


# ---------------------------------------------------------------------------
# Fluent .cas.h5 / .msh.h5 / .dat.h5 static readers
# ---------------------------------------------------------------------------

def _h5_open_readonly(path: Path):
    import h5py
    try:
        return h5py.File(path, "r", locking=False)
    except TypeError:
        return h5py.File(path, "r")
    except OSError as exc:
        raise CaseInspectError(
            "invalid_hdf5", f"不是有效的 HDF5 文件或已损坏：{type(exc).__name__}: {exc}",
            kind="invalid_file", stage="hdf5_open") from exc


def _h5_text_value(dataset: Any, *, max_bytes: int = _MAX_H5_SETTINGS_BYTES) -> Optional[str]:
    """Read a Fluent HDF5 string dataset as text (single string or list)."""
    try:
        size = None
        try:
            size = int(dataset.id.get_storage_size())
        except Exception:  # noqa: BLE001
            size = None
        if size is not None and size > max_bytes:
            return None
        raw = dataset[()]
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError("hdf5_read_error", f"读取 settings 数据集失败：{exc}",
                               kind="read_error", stage="hdf5_settings") from exc
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw).decode("utf-8", "replace")
    if isinstance(raw, str):
        return raw
    parts = []
    for item in list(raw):
        if isinstance(item, (bytes, bytearray)):
            parts.append(bytes(item).decode("utf-8", "replace"))
        else:
            parts.append(str(item))
    return "\n".join(parts)


def _attr_first_int(group: Any, key: str) -> Optional[int]:
    try:
        if key not in group.attrs:
            return None
        v = group.attrs[key]
        if hasattr(v, "reshape"):
            v = v.reshape(-1)
            return int(v[0]) if len(v) else None
        return int(v)
    except Exception:  # noqa: BLE001
        return None


def _attr_first_text(group: Any, key: str) -> Optional[str]:
    try:
        if key not in group.attrs:
            return None
        v = group.attrs[key]
        if hasattr(v, "reshape"):
            v = v.reshape(-1)
            v = v[0] if len(v) else None
        if isinstance(v, (bytes, bytearray)):
            return bytes(v).decode("utf-8", "replace").strip("\x00").strip()
        return str(v) if v is not None else None
    except Exception:  # noqa: BLE001
        return None


def _decode_zone_names(arr: Any) -> List[str]:
    if arr is None:
        return []
    parts: List[bytes] = []
    try:
        if isinstance(arr, (bytes, bytearray)):
            parts = [bytes(arr)]
        elif isinstance(arr, str):
            parts = [arr.encode("utf-8", "replace")]
        else:
            for item in list(arr.ravel()):
                if isinstance(item, (bytes, bytearray)):
                    parts.append(bytes(item))
                elif isinstance(item, str):
                    parts.append(item.encode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return []
    if not parts:
        return []
    raw = b"".join(parts) if len(parts) == 1 else b";".join(parts)
    raw = raw.replace(b"\x00", b";")
    text = raw.decode("utf-8", "replace")
    return [s.strip() for s in text.split(";") if s.strip()]


_FLUENT_FACE_ZONE_LABELS = {2: "interior", 3: "wall", 9: "pressure-far-field"}
_FLUENT_THREAD_CELL_TYPES = {"fluid", "solid"}
_FLUENT_UNIT_TO_M = {"m": 1.0, "meter": 1.0, "meters": 1.0, "mm": 1e-3,
                     "cm": 1e-2, "in": 0.0254, "ft": 0.3048}


def _parse_thread_headers(thread_text: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    pat = re.compile(r"\((\d+) \((\d+) ([A-Za-z0-9_+\-:.]+) ([^\s()]+) (\d+)\)")
    for m in pat.finditer(thread_text or ""):
        key = (int(m.group(2)), m.group(3), m.group(4))
        if key in seen:
            continue
        seen.add(key)
        out.append({"zone_id": int(m.group(2)), "type": m.group(3),
                    "name": m.group(4), "dimension": int(m.group(5))})
    return out


def _parse_zone_topology(zt: Any, part: str) -> List[Dict[str, Any]]:
    import numpy as np
    names = _decode_zone_names(zt["name"][()]) if "name" in zt else []
    ids = [int(x) for x in np.asarray(zt["id"][()]).reshape(-1).tolist()] if "id" in zt else []
    ztypes = [int(x) for x in np.asarray(zt["zoneType"][()]).reshape(-1).tolist()] if "zoneType" in zt else []
    cell_types = [int(x) for x in np.asarray(zt["cellType"][()]).reshape(-1).tolist()] if "cellType" in zt else []
    face_types = [int(x) for x in np.asarray(zt["faceType"][()]).reshape(-1).tolist()] if "faceType" in zt else []
    dims = [int(x) for x in np.asarray(zt["dimension"][()]).reshape(-1).tolist()] if "dimension" in zt else []
    child = [int(x) for x in np.asarray(zt["childZoneId"][()]).reshape(-1).tolist()] if "childZoneId" in zt else []
    shadow = [int(x) for x in np.asarray(zt["shadowZoneId"][()]).reshape(-1).tolist()] if "shadowZoneId" in zt else []
    min_ids = [int(x) for x in np.asarray(zt["minId"][()]).reshape(-1).tolist()] if "minId" in zt else []
    max_ids = [int(x) for x in np.asarray(zt["maxId"][()]).reshape(-1).tolist()] if "maxId" in zt else []
    n = max(len(names), len(ids), len(ztypes), len(cell_types), len(face_types))
    rows: List[Dict[str, Any]] = []
    for i in range(n):
        row: Dict[str, Any] = {
            "name": names[i] if i < len(names) else None,
            "id": ids[i] if i < len(ids) else None,
            "zone_type": ztypes[i] if i < len(ztypes) else None,
            "kind": part,
        }
        if part == "cells" and i < len(cell_types):
            row["cell_type"] = cell_types[i]
        if part == "faces" and i < len(face_types):
            row["face_type"] = face_types[i]
            if i < len(ztypes):
                row["zone_type_label"] = _FLUENT_FACE_ZONE_LABELS.get(ztypes[i])
        if i < len(dims):
            row["dimension"] = dims[i]
        if i < len(child):
            row["child_zone_id"] = child[i]
        if i < len(shadow):
            row["shadow_zone_id"] = shadow[i]
        if i < len(min_ids):
            row["min_id"] = min_ids[i]
        if i < len(max_ids):
            row["max_id"] = max_ids[i]
        rows.append(row)
    return rows


def _read_fluent_meshes(f: Any, res: Dict[str, Any], *, compute_bounds: bool = True) -> Dict[str, Any]:
    """Fill mesh/zones from all /meshes groups; returns summary dict."""
    mesh = res["mesh"]
    zones = res["zones"]
    cells_total = faces_total = nodes_total = 0
    any_cells = any_faces = any_nodes = False
    dims: List[int] = []
    regions: List[Dict[str, Any]] = []
    units_seen: List[str] = []
    bounds_min = None
    bounds_max = None
    bounds_origin_units = []
    bounds_raw_min = None
    bounds_raw_max = None
    can_compute_bounds = bool(compute_bounds)
    for mid in list(f["meshes"].keys()):
        m = f["meshes"][mid]
        dim = _attr_first_int(m, "dimension")
        if dim is not None:
            dims.append(dim)
        cc = _attr_first_int(m, "cellCount")
        fc = _attr_first_int(m, "faceCount")
        nc = _attr_first_int(m, "nodeCount")
        if cc is not None:
            cells_total += cc
            any_cells = True
        if fc is not None:
            faces_total += fc
            any_faces = True
        if nc is not None:
            nodes_total += nc
            any_nodes = True
        units = _attr_first_text(m, "units")
        if units:
            units_seen.append(units)
        regions.append({"mesh_id": str(mid), "cells": cc, "faces": fc, "nodes": nc,
                        "dimension": dim, "units": units})
        part_rows: Dict[str, Optional[List[Dict[str, Any]]]] = {}
        for part in ("cells", "faces", "nodes"):
            rows: Optional[List[Dict[str, Any]]] = None
            if part in m and "zoneTopology" in m[part]:
                try:
                    rows = _parse_zone_topology(m[part]["zoneTopology"], part)
                except Exception as exc:  # noqa: BLE001
                    _add_warning(res, f"mesh {mid} {part} zoneTopology 解析失败：{type(exc).__name__}: {exc}")
                    rows = None
            if part == "cells":
                if rows is not None:
                    zones["cell"] = (zones["cell"] or []) + rows
            elif part == "faces":
                if rows is not None:
                    zones["face"] = (zones["face"] or []) + rows
            else:
                if rows is not None:
                    zones["node"] = (zones["node"] or []) + rows
        # bounds from node coordinates (bounded by node count)
        if compute_bounds and nc is not None and nc <= _MAX_BOUNDS_NODES:
            try:
                import numpy as np
                coords_root = m["nodes"]["coords"]
                lo = None
                hi = None
                for key in coords_root.keys():
                    xyz = np.asarray(coords_root[key], dtype="float64")
                    if xyz.ndim != 2 or xyz.shape[0] == 0:
                        continue
                    part_lo = xyz.min(axis=0)
                    part_hi = xyz.max(axis=0)
                    lo = part_lo if lo is None else np.minimum(lo, part_lo)
                    hi = part_hi if hi is None else np.maximum(hi, part_hi)
                if lo is not None and hi is not None:
                    rlo = [float(v) for v in lo]
                    rhi = [float(v) for v in hi]
                    bounds_raw_min = rlo if bounds_raw_min is None else [min(a, b) for a, b in zip(bounds_raw_min, rlo)]
                    bounds_raw_max = rhi if bounds_raw_max is None else [max(a, b) for a, b in zip(bounds_raw_max, rhi)]
                    factor = _FLUENT_UNIT_TO_M.get((units or "m").lower())
                    if factor is not None:
                        mlo = [round(v * factor, 9) for v in rlo]
                        mhi = [round(v * factor, 9) for v in rhi]
                        bounds_min = mlo if bounds_min is None else [min(a, b) for a, b in zip(bounds_min, mlo)]
                        bounds_max = mhi if bounds_max is None else [max(a, b) for a, b in zip(bounds_max, mhi)]
                        bounds_origin_units.append(units or "m (assumed SI for .cas/.msh h5 without units attr)")
            except Exception as exc:  # noqa: BLE001
                can_compute_bounds = False
                _add_warning(res, f"mesh {mid} 节点坐标读取失败，bounds 未计算：{type(exc).__name__}: {exc}")
        elif compute_bounds and nc is not None and nc > _MAX_BOUNDS_NODES:
            can_compute_bounds = False
            _add_missing(res, "mesh.bounds", f"节点数 {nc} 超过静态 bounds 计算上限 {_MAX_BOUNDS_NODES}；可用 --no-bounds 或外部工具")
    if any_cells:
        mesh["cells"] = cells_total
    if any_faces:
        mesh["faces"] = faces_total
    if any_nodes:
        mesh["nodes"] = nodes_total
        mesh["vertices"] = nodes_total
    if dims:
        mesh["dimension"] = max(dims)
    if len(units_seen) == 1:
        mesh["units"] = units_seen[0]
    elif units_seen:
        mesh["units"] = ",".join(sorted(set(units_seen)))
    if zones["cell"] is not None:
        mesh["cell_zones"] = len(zones["cell"])
    if zones["face"] is not None:
        mesh["face_zones"] = len(zones["face"])
    if zones["node"] is not None:
        mesh["node_zones"] = len(zones["node"])
    known_zone_counts = [mesh.get(k) for k in ("cell_zones", "face_zones", "node_zones")]
    if any(v is not None for v in known_zone_counts):
        mesh["zone_count"] = sum(v for v in known_zone_counts if v is not None)
    if bounds_min is not None and bounds_max is not None:
        mesh["bounds"] = {"min": bounds_min, "max": bounds_max}
        mesh["bounds_m"] = {"min": bounds_min, "max": bounds_max,
                            "units": "m", "source_units": ",".join(sorted(set(bounds_origin_units)))}
    if bounds_raw_min is not None and bounds_raw_max is not None and mesh.get("bounds_m") is None:
        mesh["bounds"] = {"min": bounds_raw_min, "max": bounds_raw_max, "units": "source units (not converted)"}
    mesh["details"]["meshes"] = regions
    _add_missing(res, "mesh.quality", "Fluent HDF5 网格文件不保存质量汇总；静态模式不做网格检查（需 --app 或既有质量报告）")
    if any_cells and any_faces and not compute_bounds:
        _add_missing(res, "mesh.bounds", "静态 bounds 计算已关闭（--no-bounds）")
    return mesh


def _parse_sexpr_tokens(text: str) -> Any:
    """Tiny safe s-expression reader for Fluent materials; never evaluates code."""
    token_re = re.compile(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()]+')
    stack: List[List[Any]] = [[]]
    for m in token_re.finditer(text or ""):
        tok = m.group(0)
        if tok == "(":
            new: List[Any] = []
            stack[-1].append(new)
            stack.append(new)
        elif tok == ")":
            if len(stack) > 1:
                stack.pop()
        else:
            stack[-1].append(_sexpr_atom(tok))
    return stack[0]


def _sexpr_atom(tok: str) -> Any:
    if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
        return tok[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if tok == "#t":
        return True
    if tok == "#f":
        return False
    if re.fullmatch(r"[-+]?\d+", tok):
        try:
            return int(tok)
        except ValueError:
            pass
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", tok):
        try:
            return float(tok)
        except ValueError:
            pass
    return tok


def _extract_sexpr_value(text: str, key: str) -> Optional[str]:
    m = re.search(r"^\(" + re.escape(key) + r"\s+", text or "", re.M)
    if not m:
        return None
    i = m.end()
    depth = 0
    in_str = False
    esc = False
    for j in range(i, len(text)):
        ch = text[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return text[i:j]
            depth -= 1
    return None


def _parse_fluent_materials(ramp_text: str) -> Optional[List[Dict[str, Any]]]:
    raw = _extract_sexpr_value(ramp_text, "materials")
    if raw is None:
        return None
    try:
        parsed = _parse_sexpr_tokens("(" + raw + ")")
    except Exception:  # noqa: BLE001
        return None
    if not parsed or not isinstance(parsed[0], list):
        return None
    entries = parsed[0]
    # "(" + raw + ")" nests the material-entry list one level deeper
    while (len(entries) == 1 and isinstance(entries[0], list)
           and entries[0] and isinstance(entries[0][0], list)):
        entries = entries[0]
    materials: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        name, phase = entry[0], entry[1]
        if not isinstance(name, str) or not isinstance(phase, str):
            continue
        props: Dict[str, Any] = {}
        for prop in entry[2:]:
            if not isinstance(prop, list) or not prop or not isinstance(prop[0], str):
                continue
            prop_name = prop[0]
            methods: Dict[str, Any] = {}
            for method in prop[1:]:
                if not isinstance(method, list) or not method or not isinstance(method[0], str):
                    continue
                mname = method[0]
                args = method[1:]
                if "." in args:
                    # dotted pair: (method . value) -> only the value after '.'
                    idx = args.index(".")
                    vals = args[idx + 1:]
                    methods[mname] = vals[0] if len(vals) == 1 else vals
                else:
                    if len(args) == 0:
                        methods[mname] = True
                    elif len(args) == 1:
                        methods[mname] = args[0]
                    else:
                        # preserve nested lists as JSON-able values
                        methods[mname] = [_sexpr_simple(v) for v in args]
            props[prop_name] = methods
        materials.append({"name": str(name), "phase": str(phase), "properties": props,
                          "source": "settings/Rampant Variables (materials)"})
    return materials


def _sexpr_simple(value: Any) -> Any:
    if isinstance(value, list):
        if "." in value:
            idx = value.index(".")
            tail = value[idx + 1:]
            return _sexpr_simple(tail[0]) if len(tail) == 1 else [_sexpr_simple(v) for v in tail]
        return [_sexpr_simple(v) for v in value]
    return value


def _ray_fluent_version(res: Dict[str, Any], origin: Optional[str],
                        solver_text: Optional[str], version_text: Optional[str]) -> None:
    res["provenance"]["fluent_origin"] = origin
    res["provenance"]["fluent_solver_text"] = solver_text
    v = None
    detail = {}
    if origin:
        m = re.search(r"ANSYS_FLUENT\s+(\d+(?:\.\d+)*)\s*(?:Build\s+(\d+))?", origin)
        if m:
            v = m.group(1)
            if m.group(2):
                detail["build"] = m.group(2)
    if not v and version_text:
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", version_text)
        if m:
            v = m.group(1)
    if v:
        res["version"] = v
    res["version_detail"] = detail.get("build")
    if origin:
        res["provenance"]["fluent_origin_detail"] = detail


def _fill_fluent_settings(res: Dict[str, Any], settings_keys: Sequence[str],
                          ramp_text: Optional[str], thread_text: Optional[str],
                          source_desc: str) -> None:
    kv: Dict[str, str] = {}
    if ramp_text:
        for k, v in re.findall(r"^\(([^\s()]+)\s+([^\n]*)\)\s*$", ramp_text, re.M):
            kv[k] = v.strip()
    # threads -> boundaries / threads
    threads = _parse_thread_headers(thread_text or "")
    thread_boundaries = []
    for th in threads:
        if th["type"].lower() in _FLUENT_THREAD_CELL_TYPES or th["type"].lower() == "interior":
            continue
        thread_boundaries.append({"name": th["name"], "type": th["type"],
                                  "zone_id": th["zone_id"], "source": "settings/Thread Variables"})
    if thread_boundaries:
        res["boundaries"] = thread_boundaries
    elif res["boundaries"] is None and res["zones"].get("face") is not None:
        # fall back to zone topology without guessing unknown type labels
        derived = []
        for z in res["zones"]["face"]:
            if (z.get("name") or "").lower().startswith("interior"):
                continue
            derived.append({"name": z.get("name"), "type": z.get("zone_type_label"),
                            "zone_id": z.get("id"), "source": "mesh face zoneTopology (static)"})
        res["boundaries"] = derived
        _add_missing(res, "boundaries[].type",
                     "静态 zoneType 仅对 interior/wall/pressure-far-field 映射标签；Thread Variables 不可用，其他边界类型为 null")
    elif thread_text is None and res["boundaries"] is None:
        _add_missing(res, "boundaries", "缺少 settings/Thread Variables，无法静态读取边界列表")
    if ramp_text is None:
        if res["source_format"] == "fluent_case_h5":
            _add_missing(res, "physics", "缺少 settings/Rampant Variables 或超过静态读取上限")
            _add_missing(res, "materials", "缺少 settings/Rampant Variables 或超过静态读取上限")
            _add_missing(res, "reference_values", "缺少 settings/Rampant Variables 或超过静态读取上限")
        return
    res["provenance"]["fluent_settings_source"] = source_desc

    # ---- physics flags
    f = lambda key: _fluent_bool(kv.get(key))  # noqa: E731
    solver_type = None
    seg = f("rp-seg?")
    if seg is True:
        solver_type = "pressure-based"
    time_model = None
    if f("rp-unsteady?") is True:
        time_model = "unsteady"
    elif f("rp-unsteady?") is False:
        time_model = "steady"
    # NOTE: Fluent 2025 R1 HDF5 Rampant Variables does not expose a reliable
    # energy-equation on/off flag ("rf-energy?" was False even when a live
    # read-only reopen reported energy.enabled=True).  Static mode therefore
    # leaves energy as null instead of guessing from that flag.
    energy = None
    turb = None
    if f("rp-lam?") is True:
        turb = "laminar"
    elif f("rp-inviscid?") is True:
        turb = "inviscid"
    elif f("rp-kw?") is True:
        turb = "sst-k-omega" if f("kw-sst-on?") is True else "k-omega"
    elif f("rp-ke?") is True:
        turb = "k-epsilon"
    elif f("rp-sa?") is True:
        turb = "spalart-allmaras"
    elif f("rp-des?") is True:
        turb = "des"
    elif f("rp-les?") is True:
        turb = "les"
    models: List[str] = []
    if solver_type:
        models.append(solver_type)
    if time_model:
        models.append(time_model)
    if turb:
        models.append(turb)
        if turb in ("sst-k-omega", "k-omega", "k-epsilon", "spalart-allmaras"):
            models.append("rans")
    if f("rp-axi?") is True:
        models.append("axisymmetric")
    if f("rp-dual-time?") is True:
        models.append("dual-time")
    models = _dedupe_keep(reversed(models))[::-1]  # stable unique
    # keep a predictable order: solver, time, turbulence, rans, energy, extras
    order = ["pressure-based", "density-based", "steady", "unsteady", "laminar",
             "inviscid", "sst-k-omega", "k-omega", "k-epsilon", "spalart-allmaras",
             "des", "les", "rans", "energy", "axisymmetric", "dual-time"]
    models_sorted = [m for m in order if m in models] + [m for m in models if m not in order]
    pseudo = f("solver/mode/coupled-pseudo-transient")
    res["physics"] = {
        "models": models_sorted,
        "solver_type": solver_type,
        "time": time_model,
        "energy": energy,
        "turbulence": turb,
        "details": {
            "source": "settings/Rampant Variables (rp-* flags)",
            "flags": {k: f(k) for k in (
                "rp-seg?", "rp-unsteady?", "rp-lam?", "rp-inviscid?",
                "rp-kw?", "kw-sst-on?", "rp-ke?", "rp-sa?", "rp-des?", "rp-les?",
                "rp-axi?", "rp-dual-time?", "rp-slm?", "rp-transition-model",
                "kw-sst-on?", "kw-bsl-on?", "kw-std-on?",
            ) if k in kv},
            "pseudo_transient": pseudo,
        },
    }
    if solver_type is None:
        _add_missing(res, "physics.solver_type", "Rampant Variables 中 rp-seg? 缺失/不是 #t；静态模式不进一步推断 density-based")
    if f("rp-kw?") is True and f("kw-sst-on?") is None:
        _add_missing(res, "physics.turbulence", "缺少 kw-sst-on?，仅能确认 k-omega 族")
    _add_missing(res, "physics.energy",
                 "静态 Rampant Variables 没有可靠的 energy 方程开关（rf-energy? 不是能量方程启用标志；本机 NACA case 实测 live readback enabled=true 而该标志为 #f）；需 --app 或 run 记录")

    # ---- materials
    mats = _parse_fluent_materials(ramp_text)
    if mats is not None:
        res["materials"] = mats
    else:
        _add_missing(res, "materials", "settings/Rampant Variables 中未找到可解析的 materials 记录")

    # ---- reference values
    ref_map = {
        "reference-velocity": "velocity_m_s",
        "reference-density": "density_kg_m3",
        "reference-area": "area_m2",
        "reference-length": "length_m",
        "reference-temperature": "temperature_k",
        "reference-pressure": "pressure_pa",
        "reference-viscosity": "viscosity_pa_s",
        "reference-yplus": "yplus",
        "reference-depth": "depth_m",
        "reference-gamma": "gamma",
        "reference-enthalpy": "enthalpy_j_kg",
    }
    ref: Dict[str, Any] = {}
    for key, name in ref_map.items():
        if key in kv:
            num = _to_float(kv[key])
            if num is not None:
                ref[name] = num
            else:
                ref[name] = kv[key]
    if "reference-thread" in kv:
        ref["thread_id"] = _to_int(kv["reference-thread"])
    if "reference-zone" in kv:
        ref["zone"] = kv["reference-zone"].strip('"')
    # resolve reference zone name from cell zone topology
    if ref.get("thread_id") is not None and res["zones"].get("cell"):
        for z in res["zones"]["cell"]:
            if z.get("id") == ref["thread_id"] and z.get("name"):
                ref["zone_name"] = z["name"]
                break
    if ref:
        ref["source"] = "settings/Rampant Variables (reference-*)"
        res["reference_values"] = ref
    else:
        _add_missing(res, "reference_values", "Rampant Variables 中未找到 reference-* 标量")

    # ---- solver settings (raw codes, no invented labels)
    disc_keys = {
        "flow/scheme": "flow_scheme",
        "pressure/scheme": "pressure_scheme",
        "mom/scheme": "momentum_scheme",
        "density/scheme": "density_scheme",
        "k/scheme": "k_scheme",
        "omega/scheme": "omega_scheme",
        "temperature/scheme": "temperature_scheme",
        "energy/scheme": "energy_scheme",
        "pressure/ho-rc-scheme": "pressure_ho_rc_scheme",
        "density/dual-ts-explicit-relax": "density_dual_time_explicit_relax",
    }
    disc: Dict[str, Any] = {}
    for key, name in disc_keys.items():
        if key in kv:
            val = _to_float(kv[key])
            disc[name] = int(val) if val is not None and val == int(val) else (val if val is not None else kv[key])
    under_keys = {
        "pressure/relax": "pressure", "mom/relax": "momentum", "density/relax": "density",
        "k/relax": "tke", "omega/relax": "sdr", "temperature/relax": "energy",
        "turbo/relax": "turbo", "turb-viscosity/relax": "turbulent_viscosity",
        "pressure-correction/relax": "pressure_correction", "body-force/relax": "body_force",
    }
    relax: Dict[str, Any] = {}
    for key, name in under_keys.items():
        if key in kv:
            val = _to_float(kv[key])
            if val is not None:
                relax[name] = val
    crit_raw = kv.get("residuals/settings")
    crit = {"raw": crit_raw} if crit_raw else None
    raw_solver: Dict[str, Any] = {}
    cour = _to_float(kv.get("pressure/cpl-courant-number"))
    if cour is not None:
        raw_solver["courant_number"] = cour
    if pseudo is not None:
        raw_solver["pseudo_transient_enabled"] = pseudo
    if "flow/solve?" in kv:
        raw_solver["flow_solve"] = _fluent_bool(kv["flow/solve?"])
    for key in ("solver/mode/fast", "solver/mode/robust", "solver/mode/default-urfs",
                "solver/mode/preview-defaults", "solver/mode/tight-amg"):
        if key in kv:
            raw_solver[key] = _fluent_bool(kv[key])
    res["solver_settings"] = {
        "discretization": disc or None,
        "under_relaxation": relax or None,
        "residual_criteria": crit,
        "raw": raw_solver,
        "notes": [
            "discretization 中的 scheme 为 Fluent HDF5 设置里的原始数值编码；静态读取不映射为界面名称。",
            "gradient 方法与 pressure-velocity coupling 名称未在静态设置中可靠暴露，未填写。",
        ],
    }
    _add_missing(res, "solver_settings.discretization.labels",
                 "scheme 数值编码未映射为界面名称；需 live readback 或配置文件")
    _add_step(res, "fluent_settings", True, {"keys": len(kv), "boundaries": len(thread_boundaries),
                                            "materials": len(mats or [])})


def _read_fluent_case_or_mesh_h5(f: Any, path: Path, res: Dict[str, Any], *,
                                 compute_bounds: bool = True) -> None:
    root_keys = set(f.keys())
    settings = f.get("settings")
    is_case = "Rampant Variables" in settings if settings is not None else False
    ext = path.name.lower()
    if ext.endswith(".msh.h5"):
        res["source_format"] = "fluent_mesh_h5"
    elif ext.endswith(".cas.h5"):
        res["source_format"] = "fluent_case_h5"
    else:
        res["source_format"] = "fluent_case_h5" if is_case else "fluent_mesh_h5"
    res["solver"] = "fluent"
    _add_step(res, "hdf5_open", True, {"root_keys": sorted(root_keys)})
    if "meshes" not in f:
        raise CaseInspectError("missing_meshes_group", "HDF5 文件没有 /meshes 组", kind="invalid_file",
                               stage="fluent_mesh")
    _read_fluent_meshes(f, res, compute_bounds=compute_bounds)
    _add_step(res, "fluent_mesh", True, {"cells": res["mesh"].get("cells"),
                                         "faces": res["mesh"].get("faces"),
                                         "nodes": res["mesh"].get("nodes")})
    ramp_text = thread_text = None
    origin = solver_text = version_text = None
    if settings is not None:
        try:
            if "Rampant Variables" in settings:
                ramp_text = _h5_text_value(settings["Rampant Variables"])
                if ramp_text is None:
                    _add_warning(res, "settings/Rampant Variables 超过静态读取大小上限，已跳过")
            if "Thread Variables" in settings:
                thread_text = _h5_text_value(settings["Thread Variables"])
            if "Origin" in settings:
                origin = _h5_text_value(settings["Origin"], max_bytes=4096)
            if "Solver" in settings:
                solver_text = _h5_text_value(settings["Solver"], max_bytes=4096)
            if "Version" in settings:
                version_text = _h5_text_value(settings["Version"], max_bytes=4096)
        except CaseInspectError:
            raise
        except Exception as exc:  # noqa: BLE001
            _add_warning(res, f"读取 Fluent settings 文本失败：{type(exc).__name__}: {exc}")
    _ray_fluent_version(res, origin, solver_text, version_text)
    _fill_fluent_settings(res, list(settings.keys()) if settings is not None else [],
                          ramp_text, thread_text, f"settings in {path.name}")
    if not is_case:
        # .msh.h5: physics/reference/materials do not live here
        for field, reason in (
            ("physics", ".msh.h5 网格文件不包含 Rampant Variables 物理/模型设置"),
            ("materials", ".msh.h5 网格文件不包含材料设置"),
            ("reference_values", ".msh.h5 网格文件不包含参考值"),
            ("iteration", "网格文件不包含迭代状态"),
            ("forces", "网格文件不包含力/系数报告"),
        ):
            _add_missing(res, field, reason)
        res["physics"] = {"models": None, "solver_type": None, "time": None,
                          "energy": None, "turbulence": None, "details": {}}
        res["materials"] = None
        res["reference_values"] = None
        res["solver_settings"] = {"discretization": None, "under_relaxation": None,
                                  "residual_criteria": None, "raw": {}, "notes": []}
    else:
        _add_missing(res, "iteration.current",
                     ".cas.h5 不保存当前迭代数；需同 run 的 run.json/result.json 或配套 .dat.h5 残差历史")
        _add_missing(res, "convergence", ".cas.h5 不保存收敛状态或残差历史；需 run 记录或配套 .dat.h5")
        _add_missing(res, "forces.values",
                     ".cas.h5 不保存已计算的力/系数报告值；需 run 的 result.json 或 --app 只读重开计算报告")
    _add_limitation(res, "Fluent .cas.h5/.msh.h5 采用 h5py 静态读取（网格/边界/物理/参考值）；并非 Fluent 重新加载后的语义校验。")


def _read_fluent_data_h5(f: Any, path: Path, res: Dict[str, Any]) -> None:
    res["source_format"] = "fluent_data_h5"
    res["solver"] = "fluent"
    root_keys = set(f.keys())
    settings = f.get("settings")
    origin = solver_text = version_text = None
    if settings is not None:
        try:
            origin = _h5_text_value(settings["Origin"], max_bytes=4096) if "Origin" in settings else None
            solver_text = _h5_text_value(settings["Solver"], max_bytes=4096) if "Solver" in settings else None
            version_text = _h5_text_value(settings["Version"], max_bytes=4096) if "Version" in settings else None
        except Exception as exc:  # noqa: BLE001
            _add_warning(res, f"读取 data settings 失败：{type(exc).__name__}: {exc}")
    _ray_fluent_version(res, origin, solver_text, version_text)
    _add_step(res, "hdf5_open", True, {"root_keys": sorted(root_keys)})
    eq_latest: Dict[str, float] = {}
    eq_detail: Dict[str, Any] = {}
    iter_first = iter_last = None
    try:
        import numpy as np
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError("numpy_unavailable", f"读取残差历史需要 numpy：{exc}",
                               kind="app_unavailable", stage="fluent_data") from exc
    residuals = f.get("results/residuals")
    if residuals is not None:
        try:
            phase_names = list(residuals.keys())
            phase = residuals[phase_names[0]]
            for eq in phase.keys():
                g = phase[eq]
                if "data" not in g:
                    continue
                data = np.asarray(g["data"], dtype="float64")
                if data.ndim == 1:
                    data = data.reshape(-1, 1)
                if data.shape[0] == 0:
                    continue
                last = data[-1]
                v0 = float(last[0]) if len(last) > 0 and np.isfinite(last[0]) else None
                v1 = float(last[1]) if len(last) > 1 and np.isfinite(last[1]) else None
                if v0 is not None:
                    eq_latest[str(eq)] = v0
                entry: Dict[str, Any] = {"rows": int(data.shape[0]), "columns": int(data.shape[1]),
                                         "latest_value": v0, "latest_secondary": v1}
                if "iterations" in g:
                    try:
                        its = np.asarray(g["iterations"], dtype="float64").reshape(-1)
                        its = its[np.isfinite(its)]
                        if len(its):
                            entry["iteration_first"] = float(its[0])
                            entry["iteration_last"] = float(its[-1])
                            iter_first = float(its[0]) if iter_first is None else min(iter_first, float(its[0]))
                            iter_last = float(its[-1]) if iter_last is None else max(iter_last, float(its[-1]))
                    except Exception:  # noqa: BLE001
                        pass
                eq_detail[str(eq)] = entry
        except Exception as exc:  # noqa: BLE001
            _add_warning(res, f"残差历史解析失败：{type(exc).__name__}: {exc}")
    if eq_latest:
        res["convergence"] = {
            "converged": None,
            "stop_reason": None,
            "latest_residuals": eq_latest,
            "residual_history": {
                "phase": phase_names[0] if residuals is not None and len(phase_names) else None,
                "equations": eq_detail,
                "iterations": {"first": iter_first, "last": iter_last},
                "value_semantics": "每行 4 个 float：列 0 记为 latest_value（瞬时残差），列 1 记为 latest_secondary（通常为运行最大值），列 2-3 不解释；残差为求解器缩放后的原始历史值，不与其他案例直接可比。",
                "source": "results/residuals",
            },
        }
        if iter_last is not None:
            res["iteration"] = {"current": int(iter_last) if iter_last == int(iter_last) else iter_last,
                                "max": None, "source": "results/residuals/iterations",
                                "details": {"first": iter_first}}
        _add_missing(res, "convergence.converged", ".dat.h5 不保存收敛判定；需 run 的 result.json")
        _add_missing(res, "convergence.stop_reason", ".dat.h5 不保存停止原因；需 run 的 result.json")
    else:
        _add_missing(res, "convergence.latest_residuals", "data 文件中未找到 results/residuals 数据")
    # fields present in the data file
    try:
        fields: Dict[str, List[str]] = {}
        res_root = f.get("results/1")
        if res_root is not None:
            for ph in res_root.keys():
                phg = res_root[ph]
                if "cells" in phg:
                    fields["cells"] = sorted(str(k) for k in phg["cells"].keys())
                if "faces" in phg:
                    fields["faces"] = sorted(str(k) for k in phg["faces"].keys())
                if fields:
                    break
        if fields:
            res["fields"] = fields
    except Exception as exc:  # noqa: BLE001
        _add_warning(res, f"读取 data 场变量列表失败：{type(exc).__name__}: {exc}")
    _add_missing(res, "mesh", ".dat.h5 只保存解数据，不包含网格拓扑/数量；请同时读取对应 .cas.h5 或 run 目录")
    _add_missing(res, "boundaries", ".dat.h5 不包含边界条件定义")
    _add_missing(res, "physics", ".dat.h5 不包含物理模型设置")
    _add_missing(res, "materials", ".dat.h5 不包含材料设置")
    _add_missing(res, "reference_values", ".dat.h5 不包含参考值")
    _add_missing(res, "forces.values", ".dat.h5 不保存已计算的力/系数报告；需 run 的 result.json 或 --app")
    _add_limitation(res, "Fluent .dat.h5 采用 h5py 静态读取，只返回残差历史/迭代与场变量名，不校验求解器语义。")


def _read_fluent_hdf5_file(path: Path, res: Dict[str, Any], *, compute_bounds: bool = True) -> None:
    f = _h5_open_readonly(path)
    try:
        keys = set(f.keys())
        if "results" in keys and "meshes" not in keys:
            _read_fluent_data_h5(f, path, res)
        elif "meshes" in keys:
            _read_fluent_case_or_mesh_h5(f, path, res, compute_bounds=compute_bounds)
        else:
            res["source_format"] = "hdf5_generic"
            res["provenance"]["hdf5_root_keys"] = sorted(keys)
            raise CaseInspectError(
                "unsupported_hdf5_layout",
                f"无法识别的 HDF5 根布局（keys={sorted(keys)}）；仅支持 Fluent case(.cas.h5/.msh.h5) 与 data(.dat.h5)",
                kind="unsupported_format", stage="hdf5_layout")
    finally:
        try:
            f.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# STAR-CCM+ .sim static metadata reader (no licence, no app launch)
# ---------------------------------------------------------------------------

_STARCCM_MODEL_LABELS = {
    "star.metrics.ThreeDimensionalModel": "3d",
    "star.metrics.TwoDimensionalModel": "2d",
    "star.metrics.AxisymmetricModel": "axisymmetric",
    "star.common.SteadyModel": "steady",
    "star.flow.UnsteadyModel": "unsteady",
    "star.flow.ImplicitUnsteadyModel": "unsteady",
    "star.common.ImplicitUnsteadyModel": "unsteady",
    "star.material.SingleComponentGasModel": "single-component-gas",
    "star.material.MultiComponentGasModel": "multi-component-gas",
    "star.material.SingleComponentLiquidModel": "single-component-liquid",
    "star.segregatedflow.SegregatedFlowModel": "segregated-flow",
    "star.coupledflow.CoupledFlowModel": "coupled-flow",
    "star.flow.ConstantDensityModel": "constant-density",
    "star.flow.IdealGasModel": "ideal-gas",
    "star.flow.EffectiveViscosityModel": "effective-viscosity",
    "star.flow.TwoLayerAllYplusWallTreatment": "two-layer-all-yplus-wall-treatment",
    "star.turbulence.LaminarModel": "laminar",
    "star.turbulence.TurbulentModel": "turbulent",
    "star.turbulence.RansTurbulenceModel": "rans",
    "star.turbulence.LesTurbulenceModel": "les",
    "star.turbulence.DesTurbulenceModel": "des",
    "star.kwturb.SstKwTurbModel": "sst-k-omega",
    "star.kwturb.KwTurbModel": "k-omega",
    "star.kwturb.KwAllYplusWallTreatment": "kw-all-yplus-wall-treatment",
    "star.kwturb.KwLowYplusWallTreatment": "kw-low-yplus-wall-treatment",
    "star.kwturb.KwWallTreatment": "kw-wall-treatment",
    "star.ke.KEpsilonTurbulence": "k-epsilon",
    "star.ke.KeTurbulence": "k-epsilon",
    "star.sa.SpalartAllmarasTurbulence": "spalart-allmaras",
    "star.energy.EnergyModel": "energy",
    "star.energy.SegregatedEnergyModel": "energy",
}

_STARCCM_REPORT_KINDS = {
    "star.flow.ForceReport": "force",
    "star.flow.ForceCoefficientReport": "force_coefficient",
}


def _sim_literal(line: str) -> Optional[Dict[str, Any]]:
    s = re.sub(r"(?<=[0-9])L(?=[,}\]])", "", line)
    s = s.replace(": true", ": True").replace(": false", ": False")
    s = s.replace(", true", ", True").replace(", false", ", False")
    s = s.replace("[true", "[True").replace("[false", "[False")
    try:
        obj = ast.literal_eval(s)
    except Exception:  # noqa: BLE001
        return None
    return obj if isinstance(obj, dict) else None


def _read_starccm_sim_file(path: Path, res: Dict[str, Any]) -> None:
    """Static metadata read of a STAR-CCM+ serialized ``.sim`` file.

    STAR-CCM+ .sim files store textual object metadata after ``StatePosition``
    (records with ``ClassName`` / ``PresentationName`` etc).  Reading that
    portion yields cells/faces/vertices, regions, boundary names, physics model
    classes, iteration and report definitions without a licence.  It does NOT
    evaluate report values (force/coefficient values), boundary condition
    values or material property values; those need ``--app`` live readback.
    """
    res["source_format"] = "starccm_sim"
    res["solver"] = "starccm"
    size = path.stat().st_size
    if size < 64:
        raise CaseInspectError("invalid_starccm_sim", ".sim 文件过小，不是有效的 STAR-CCM+ 文件",
                               kind="invalid_file", stage="sim_header")
    with path.open("rb") as fh:
        head = fh.read(4096)
        if not (head.startswith(b"{'Binary':") and b"'ClassName': 'STAR'" in head):
            raise CaseInspectError("invalid_starccm_sim",
                                   ".sim 文件头不是 STAR-CCM+ 序列化格式（缺少 ClassName: STAR）",
                                   kind="invalid_file", stage="sim_header")
        m = re.search(rb"'StatePosition':\s*(\d+)L?", head)
        if not m:
            raise CaseInspectError("invalid_starccm_sim", ".sim 头部缺少 StatePosition",
                                   kind="invalid_file", stage="sim_header")
        state_position = int(m.group(1))
        if state_position <= 0 or state_position >= size:
            raise CaseInspectError("invalid_starccm_sim",
                                   f".sim StatePosition={state_position} 超出文件大小 {size}",
                                   kind="invalid_file", stage="sim_header")
        tail_bytes = size - state_position
        read_len = min(tail_bytes, _MAX_SIM_TAIL_BYTES)
        fh.seek(state_position)
        tail = fh.read(read_len)
    truncated_tail = read_len < tail_bytes
    if truncated_tail:
        _add_warning(res, f".sim 元数据尾部 {tail_bytes} bytes 超过上限 {_MAX_SIM_TAIL_BYTES}，仅解析前 {read_len} bytes")
        _add_missing(res, "sim_metadata_complete", "仅解析了 StatePosition 之后元数据的有界前缀")
    text = tail.decode("latin-1", "replace")
    res["provenance"]["sim"] = {"state_position": state_position, "file_bytes": size,
                                "tail_bytes": tail_bytes, "tail_read_bytes": read_len,
                                "tail_truncated": truncated_tail}
    star_version = None
    iter_current = None
    fv_records: List[Dict[str, Any]] = []
    regions: Dict[str, Dict[str, Any]] = {}
    boundaries: Dict[str, Dict[str, Any]] = {}
    physics_continuum: List[Dict[str, Any]] = []
    model_classes: List[str] = []
    materials: Dict[Tuple[str, str], Dict[str, Any]] = {}
    report_defs: List[Dict[str, Any]] = []
    stopping: List[str] = []
    star_classes: List[str] = []
    n_records = 0
    keywords = ("'ClassName':", "StarVersion", "SimulationIterator", "FvRepresentation",
                "star.common.Region'", "star.common.Boundary'", "PhysicsContinuum",
                "star.material.Gas'", "star.material.Liquid'", "star.material.Solid'",
                "Report'", "Model'", "WallTreatment'", "StoppingCriterion'", "Solver'")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        if not any(k in line for k in keywords):
            continue
        d = _sim_literal(line)
        if d is None:
            continue
        n_records += 1
        cls = str(d.get("ClassName") or "")
        if cls == "StarVersion":
            if star_version is None or d.get("PresentationVersion"):
                star_version = {
                    "presentation_version": str(d.get("PresentationVersion")) if d.get("PresentationVersion") is not None else None,
                    "release_number": str(d.get("ReleaseNumber")) if d.get("ReleaseNumber") is not None else None,
                    "release_date": str(d.get("ReleaseDate")) if d.get("ReleaseDate") is not None else None,
                    "machine_config": str(d.get("MachineConfig")) if d.get("MachineConfig") is not None else None,
                    "build_arch": str(d.get("BuildArch")) if d.get("BuildArch") is not None else None,
                    "build_env": str(d.get("BuildEnv")) if d.get("BuildEnv") is not None else None,
                }
            continue
        if cls == "star.common.SimulationIterator":
            cur = _to_int(d.get("CurrentIteration"))
            if cur is not None and (iter_current is None or cur > iter_current):
                iter_current = cur
            continue
        if cls == "star.common.FvRepresentation":
            fv_records.append(d)
            continue
        if cls == "star.common.Region":
            name = d.get("PresentationName")
            if isinstance(name, str) and name:
                regions.setdefault(name, {"name": name, "index": _to_int(d.get("Index"))})
            continue
        if cls == "star.common.Boundary":
            name = d.get("PresentationName")
            if isinstance(name, str) and name and "Index" in d:
                boundaries.setdefault(name, {"name": name, "type": None,
                                             "index": _to_int(d.get("Index")),
                                             "source": "sim metadata (static); type unresolved"})
            continue
        if cls == "star.common.PhysicsContinuum":
            physics_continuum.append(d)
            continue
        if cls.startswith("star.") and "Model" in cls and not cls.endswith("Manager") and cls.endswith("Model"):
            model_classes.append(cls)
            continue
        if cls.startswith("star.") and cls.endswith("WallTreatment"):
            model_classes.append(cls)
            continue
        if cls in ("star.material.Gas", "star.material.Liquid", "star.material.Solid"):
            name = d.get("PresentationName")
            if isinstance(name, str) and name:
                kind = cls.rsplit(".", 1)[-1].lower()
                materials.setdefault((name, kind), {
                    "name": name, "phase": kind,
                    "properties": None,
                    "source": "sim metadata (static); property values require --app live readback",
                })
            continue
        if cls.startswith("star.") and "Report" in cls and not cls.endswith(("Option", "Type", "ManualType", "Manager", "Monitor")):
            rname = d.get("PresentationName")
            if isinstance(rname, str) and rname and cls not in (
                    "star.base.report.ReportManager", "star.base.report.PeriodicReportManualType",
                    "star.base.report.PeriodicReportOption", "star.base.report.PeriodicReportType"):
                kind = _STARCCM_REPORT_KINDS.get(cls, "other")
                report_defs.append({"name": rname, "kind": kind, "class": cls})
            continue
        if cls.startswith("star.") and cls.endswith("StoppingCriterion"):
            name = d.get("PresentationName")
            if isinstance(name, str) and name:
                stopping.append(name)
            continue
        if cls.startswith("star.") and cls.endswith("Solver"):
            star_classes.append(cls)
    res["provenance"]["sim"]["parsed_records"] = n_records
    if star_version:
        pv = star_version.get("presentation_version")
        rn = star_version.get("release_number")
        res["version"] = pv or rn
        res["version_detail"] = rn
        res["provenance"]["starccm_version"] = star_version
    if not star_version:
        _add_missing(res, "version", ".sim 元数据中未找到 StarVersion 记录")
    # mesh from FvRepresentation records (dedupe by ObjectId, choose largest cell count)
    if fv_records:
        best = max(fv_records, key=lambda d: (_to_int(d.get("CellCount")) or -1,
                                               _to_int(d.get("InteriorFaceCount")) or -1))
        cells = _to_int(best.get("CellCount"))
        ifaces = _to_int(best.get("InteriorFaceCount"))
        verts = _to_int(best.get("VertexCount"))
        mesh = res["mesh"]
        mesh["cells"] = cells
        mesh["interior_faces"] = ifaces
        if verts is not None:
            mesh["nodes"] = verts
            mesh["vertices"] = verts
        mesh["details"]["fv_representations"] = [
            {"name": d.get("PresentationName"), "cells": _to_int(d.get("CellCount")),
             "interior_faces": _to_int(d.get("InteriorFaceCount")),
             "vertices": _to_int(d.get("VertexCount"))} for d in fv_records[:8]
        ]
        mesh["details"]["counts_source"] = "sim metadata FvRepresentation"
        if len(fv_records) > 1:
            mesh["details"]["multiple_fv_representations"] = len(fv_records)
            _add_warning(res, f".sim 中有 {len(fv_records)} 条 FvRepresentation 记录；网格数量取 CellCount 最大的一条，其余见 mesh.details")
    else:
        _add_missing(res, "mesh.cells", ".sim 元数据中未找到 FvRepresentation（无已保存体网格或为不同版本布局）")
    # zones/boundaries
    if regions:
        region_list = list(regions.values())
        res["zones"]["region"] = region_list
        res["mesh"]["regions"] = len(region_list)
    if boundaries:
        blist = sorted(boundaries.values(), key=lambda b: (b.get("index") if b.get("index") is not None else 10**9, b["name"]))
        res["boundaries"] = blist
        res["zones"]["boundary"] = [{"name": b["name"], "index": b.get("index")} for b in blist]
        res["mesh"]["boundaries"] = len(blist)
        res["mesh"]["face_zones"] = len(blist)
        _add_missing(res, "boundaries[].type",
                     "静态 .sim 元数据中边界名与本体的类型对象通过序列化索引关联，未可靠还原；类型需 --app 只读重开或 run 的 readback_summary.properties")
    if regions:
        res["mesh"]["cell_zones"] = len(regions)

    # physics
    classes_unique = _dedupe_keep(model_classes)
    labels: List[str] = []
    for cls in classes_unique:
        label = _STARCCM_MODEL_LABELS.get(cls)
        if label:
            labels.append(label)
    label_order = ["2d", "3d", "axisymmetric", "steady", "unsteady", "single-component-gas",
                   "multi-component-gas", "single-component-liquid", "segregated-flow",
                   "coupled-flow", "constant-density", "ideal-gas", "effective-viscosity",
                   "turbulent", "rans", "les", "des", "sst-k-omega", "k-omega", "k-epsilon",
                   "spalart-allmaras", "laminar", "kw-all-yplus-wall-treatment",
                   "kw-low-yplus-wall-treatment", "kw-wall-treatment", "energy"]
    labels = _dedupe_keep([l for l in label_order if l in labels])
    solver_type = None
    if "segregated-flow" in labels:
        solver_type = "segregated"
    elif "coupled-flow" in labels:
        solver_type = "coupled"
    time_model = "steady" if "steady" in labels else ("unsteady" if "unsteady" in labels else None)
    if "sst-k-omega" in labels:
        turb = "sst-k-omega"
    elif "k-omega" in labels:
        turb = "k-omega"
    elif "k-epsilon" in labels:
        turb = "k-epsilon"
    elif "spalart-allmaras" in labels:
        turb = "spalart-allmaras"
    elif "laminar" in labels:
        turb = "laminar"
    elif "les" in labels:
        turb = "les"
    elif "des" in labels:
        turb = "des"
    else:
        turb = None
    if any(c.endswith("ThreeDimensionalModel") for c in classes_unique):
        res["mesh"]["dimension"] = 3
    elif any(c.endswith("TwoDimensionalModel") for c in classes_unique):
        res["mesh"]["dimension"] = 2
    if physics_continuum:
        res["physics"] = {
            "models": labels,
            "solver_type": solver_type,
            "time": time_model,
            "energy": True if "energy" in labels else None,
            "turbulence": turb,
            "details": {
                "source": "sim metadata model classes (static)",
                "model_classes": classes_unique,
                "physics_continuum_names": _dedupe_keep([p.get("PresentationName") for p in physics_continuum]),
                "solver_classes": _dedupe_keep(star_classes),
            },
        }
        if "energy" not in labels:
            _add_missing(res, "physics.energy", "静态元数据未发现 energy 模型类；未确认是否启用能量方程")
        if turb is None:
            _add_missing(res, "physics.turbulence", "静态元数据未识别湍流/层流模型类；未确认湍流模型")
    else:
        _add_missing(res, "physics", ".sim 元数据中未找到 PhysicsContinuum")
    # materials
    if materials:
        res["materials"] = list(materials.values())
        _add_missing(res, "materials[].properties",
                     "静态 .sim 只读取材料名/相；密度、黏度等属性值需 --app 只读重开（或 run_summary.json 记录）")
    else:
        _add_missing(res, "materials", ".sim 元数据中未找到已实例化材料（Gas/Liquid/Solid with PresentationName）")
    # iteration
    if iter_current is not None:
        res["iteration"] = {"current": iter_current, "max": None,
                            "source": "sim metadata SimulationIterator", "details": {}}
    else:
        _add_missing(res, "iteration.current", ".sim 元数据中未找到 SimulationIterator")
    # reports / forces
    if report_defs:
        # stable unique by name
        uniq = {}
        for r in report_defs:
            uniq.setdefault(r["name"], r)
        res["reports"] = list(uniq.values())
        res["forces"]["reports"] = list(uniq.values())
        res["forces"]["values"] = {}
        res["forces"]["source"] = "report definitions from sim metadata; numeric values require --app live readback"
        _add_missing(res, "forces.values",
                     "静态 .sim 元数据只保存报告定义（名称/类型），不保存已计算报告值；需 --app 只读重开或 run 的 readback_summary.properties")
        _add_missing(res, "forces.reference",
                     "静态 .sim 元数据未还原 ForceCoefficientReport 的参考面积/密度/速度；需 --app 或 run_summary.json")
    else:
        _add_missing(res, "forces.values", ".sim 元数据中未找到报告定义")
    # solver settings (only raw snippets we can honestly read)
    raw: Dict[str, Any] = {}
    if stopping:
        raw["stopping_criteria"] = _dedupe_keep(stopping)
    if star_classes:
        raw["solver_classes"] = _dedupe_keep(star_classes)
    res["solver_settings"]["raw"] = raw
    res["solver_settings"]["notes"] = [
        "STAR-CCM+ 静态模式只读取求解器/停止准则类名等元数据；离散格式和欠松弛因子未读取。",
    ]
    _add_missing(res, "solver_settings.discretization",
                 "静态 .sim 元数据未读取离散格式/欠松弛参数")
    _add_missing(res, "reference_values",
                 "静态 .sim 元数据未还原参考值；需 --app 或 run_summary.json/readback")
    _add_missing(res, "mesh.quality",
                 "静态 .sim 元数据不做网格检查；需 --app 或 mesh_report.txt")
    _add_missing(res, "convergence",
                 ".sim 本身不保存收敛历史/判据；需 run 的 result.json/run_summary.json 或导出的残差历史")
    if not regions:
        _add_missing(res, "zones.region", ".sim 元数据中未找到 star.common.Region 记录")
    _add_limitation(res, "STAR-CCM+ .sim 静态读取只解析 StatePosition 之后的文本对象元数据（网格计数/区域/边界名/模型类/迭代/报告定义）；不读取求解场、边界数值或报告数值，不是 STAR-CCM+ 重新打开后的语义校验。")
    _add_step(res, "starccm_sim_static", True, {
        "state_position": state_position, "records": n_records,
        "regions": len(regions), "boundaries": len(boundaries),
        "model_classes": len(classes_unique), "reports": len(report_defs or []),
    })


# ---------------------------------------------------------------------------
# Geometry files: STL / STEP / SCDOCX (static, pure Python)
# ---------------------------------------------------------------------------

def _read_stl(path: Path, res: Dict[str, Any]) -> None:
    import struct
    res["source_format"] = "geometry_stl"
    res["solver"] = "geometry"
    size = path.stat().st_size
    if size <= 0:
        raise CaseInspectError("empty_file", "STL 文件为空", kind="invalid_file", stage="stl")
    if size > _MAX_GEOMETRY_BYTES:
        raise CaseInspectError("file_too_large", f"STL 文件 {size} bytes 超过静态度量上限 {_MAX_GEOMETRY_BYTES}",
                               kind="bad_input", stage="stl")
    with path.open("rb") as fh:
        head = fh.read(84)
    is_ascii = False
    header_text = ""
    if head[:5].lower() == b"solid":
        # Could still be binary STL with 'solid' header; check size vs triangles
        if len(head) >= 84:
            n = struct.unpack("<I", head[80:84])[0]
            if size == 84 + 50 * n:
                is_ascii = False
            else:
                is_ascii = True
        else:
            is_ascii = True
    geom: Dict[str, Any] = {
        "kind": "stl",
        "format": None,
        "header": None,
        "triangles": None,
        "vertices": None,
        "unique_vertices": None,
        "bounds": None,
        "bounds_units": "STL 无单位信息；原始数值未缩放",
        "units": None,
        "solid_names": [],
    }
    if not is_ascii:
        if len(head) < 84:
            raise CaseInspectError("invalid_stl", "二进制 STL 头不足 84 字节", kind="invalid_file", stage="stl")
        n = struct.unpack("<I", head[80:84])[0]
        expected = 84 + 50 * n
        if size < expected:
            raise CaseInspectError("invalid_stl", f"二进制 STL 声明 {n} 个三角形需要 {expected} bytes，实际 {size} bytes",
                                   kind="invalid_file", stage="stl")
        header_text = head[:80].split(b"\x00")[0].decode("utf-8", "replace").strip()
        geom["format"] = "binary"
        geom["header"] = header_text
        dtype = __import__("numpy").dtype([("normal", "<f4", (3,)), ("v", "<f4", (3, 3)), ("attr", "<u2")])
        if n > 0:
            arr = __import__("numpy").memmap(path, dtype=dtype, mode="r", offset=84, shape=(n,), order="C")
            try:
                verts = arr["v"]
                geom["triangles"] = int(n)
                geom["vertices"] = int(n * 3)
                lo = verts.min(axis=(0, 1))
                hi = verts.max(axis=(0, 1))
                geom["bounds"] = {"min": [float(x) for x in lo], "max": [float(x) for x in hi]}
                del arr
            except Exception as exc:  # noqa: BLE001
                raise CaseInspectError("invalid_stl", f"二进制 STL 解析失败：{exc}", kind="invalid_file", stage="stl") from exc
        else:
            geom["triangles"] = 0
            geom["vertices"] = 0
    else:
        if size > _MAX_STL_ASCII_BYTES:
            raise CaseInspectError("file_too_large", f"ASCII STL {size} bytes 超过静态解析上限 {_MAX_STL_ASCII_BYTES}",
                                   kind="bad_input", stage="stl")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            raise _exc_to_error(exc, "stl") from exc
        geom["format"] = "ascii"
        solids = re.findall(r"^\s*solid\s+([^\r\n]*)", text, re.M | re.I)
        geom["solid_names"] = [s.strip() for s in solids if s.strip()]
        geom["header"] = geom["solid_names"][0] if geom["solid_names"] else None
        facet_blocks = re.findall(
            r"facet\s+normal\s+[^\n]+\s+outer\s+loop\s+"
            r"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
            r"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
            r"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
            r"endloop\s+endfacet", text, re.I)
        if not facet_blocks and "facet" in text.lower():
            # tolerate extra whitespace / line structure
            coords = re.findall(r"vertex\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)", text, re.I)
            if len(coords) % 3 == 0:
                facet_blocks = [tuple(v for xyz in coords[i:i + 3] for v in xyz)
                                for i in range(0, len(coords), 3)]
        if not facet_blocks:
            raise CaseInspectError("invalid_stl", "ASCII STL 中未找到有效的 facet/vertex 记录",
                                   kind="invalid_file", stage="stl")
        import numpy as np
        arr = np.asarray(facet_blocks, dtype="float64")
        if arr.ndim != 2 or arr.shape[1] != 9 or not np.all(np.isfinite(arr)):
            raise CaseInspectError("invalid_stl", "ASCII STL 顶点坐标无法解析或含非有限值",
                                   kind="invalid_file", stage="stl")
        geom["triangles"] = int(arr.shape[0])
        geom["vertices"] = int(arr.shape[0] * 3)
        geom["bounds"] = {"min": [float(x) for x in arr.reshape(-1, 3).min(axis=0)],
                          "max": [float(x) for x in arr.reshape(-1, 3).max(axis=0)]}
        try:
            # unique vertices (rounded) only for reasonably sized ASCII STLs
            if arr.shape[0] <= 1_000_000:
                geom["unique_vertices"] = int(len(np.unique(np.round(arr.reshape(-1, 3), 9), axis=0)))
        except Exception:  # noqa: BLE001
            pass
    res["geometry"] = geom
    res["mesh"]["details"]["triangles"] = geom.get("triangles")
    _add_missing(res, "geometry.units", "STL 不携带单位；bounds 为原始数值（视为源单位，未缩放）")
    _add_missing(res, "physics", "几何文件不含求解物理设置")
    _add_missing(res, "boundaries", "STL 不含求解边界条件定义（法向/实体名不等同于边界类型）")
    _add_missing(res, "forces.values", "几何文件不含力/系数结果")
    _add_limitation(res, "STL 为静态三角面统计/包围盒读取；不检查封闭性、法向一致性、自交或网格质量。")
    _add_step(res, "stl_geometry", True, {"triangles": geom["triangles"], "format": geom["format"]})


_STEP_POINT_RE = re.compile(
    r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)\s*\)",
    re.I,
)


def _read_step(path: Path, res: Dict[str, Any]) -> None:
    import numpy as np
    res["source_format"] = "geometry_step"
    res["solver"] = "geometry"
    size = path.stat().st_size
    if size <= 0:
        raise CaseInspectError("empty_file", "STEP 文件为空", kind="invalid_file", stage="step")
    if size > _MAX_STEP_PARSE_BYTES:
        raise CaseInspectError("file_too_large", f"STEP 文件 {size} bytes 超过静态解析上限 {_MAX_STEP_PARSE_BYTES}",
                               kind="bad_input", stage="step")
    try:
        text = path.read_bytes().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        raise _exc_to_error(exc, "step") from exc
    if "ISO-10303-21" not in text[:4096].upper():
        raise CaseInspectError("invalid_step", "缺少 ISO-10303-21 头，不是有效的 STEP 文本文件",
                               kind="invalid_file", stage="step")
    header: Dict[str, Any] = {}
    m = re.search(r"HEADER\s*;(.*?)ENDSEC\s*;", text, re.S | re.I)
    if m:
        h = m.group(1)
        fm = re.search(r"FILE_DESCRIPTION\s*\((.*?)\)\s*;", h, re.S | re.I)
        fn = re.search(r"FILE_NAME\s*\((.*?)\)\s*;", h, re.S | re.I)
        fs = re.search(r"FILE_SCHEMA\s*\((.*?)\)\s*;", h, re.I)
        if fm:
            header["description"] = [s.strip().strip("'") for s in re.findall(r"'([^']*)'", fm.group(1))]
        if fn:
            strs = re.findall(r"'([^']*)'", fn.group(1))
            header["file_name"] = strs[0] if strs else None
            header["file_name_fields"] = strs
        if fs:
            header["schema"] = [s.strip() for s in re.findall(r"'([^']*)'", fs.group(1))]
    # stop at DATA section for point scanning (exclude complex header strings)
    data_start = re.search(r"\bDATA\s*;", text, re.I)
    body = text[data_start.end():] if data_start else text
    counts: Dict[str, int] = {}
    for entity in ("MANIFOLD_SOLID_BREP", "CLOSED_SHELL", "OPEN_SHELL", "ADVANCED_FACE",
                   "FACE_SURFACE", "CARTESIAN_POINT", "EDGE_CURVE", "VERTEX_POINT",
                   "AXIS2_PLACEMENT_3D", "CYLINDRICAL_SURFACE", "PLANE"):
        n = len(re.findall(r"\b" + entity + r"\s*\(", body, re.I))
        if n:
            counts[entity] = n
    # product names (best effort)
    product_names = []
    for pm in re.finditer(r"PRODUCT\s*\(\s*'([^']*)'\s*,\s*'([^']*)'", body, re.I):
        product_names.append(pm.group(2) or pm.group(1))
    # points bounds (cap number of points parsed to keep memory bounded)
    pts = []
    for i, pm in enumerate(_STEP_POINT_RE.finditer(body)):
        if i >= 2_000_000:
            break
        try:
            pts.append((float(pm.group(1)), float(pm.group(2)), float(pm.group(3))))
        except ValueError:
            continue
    bounds = None
    if pts:
        a = np.asarray(pts, dtype="float64")
        a = a[np.all(np.isfinite(a), axis=1)]
        if len(a):
            bounds = {"min": [float(x) for x in a.min(axis=0)],
                      "max": [float(x) for x in a.max(axis=0)]}
    units = None
    um = re.search(r"SI_UNIT\s*\(\s*(?:\$\s*,\s*)?\.([A-Z]+)\.", body, re.I)
    cm = re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'([^']*)'", body, re.I)
    if cm:
        units = cm.group(1)
    elif um:
        units = {"MILLI": "mm", "CENTI": "cm", "DECI": "dm", "KILO": "km"}.get(um.group(1).upper(), "m")
        if um.group(1).upper() not in ("MILLI", "CENTI", "DECI", "KILO"):
            units = "m"
    geom = {
        "kind": "step",
        "format": "ISO-10303-21",
        "header": header,
        "entity_counts": counts,
        "product_names": _dedupe_keep(product_names)[:50],
        "solids": counts.get("MANIFOLD_SOLID_BREP"),
        "triangles": None,
        "vertices": counts.get("CARTESIAN_POINT"),
        "bounds": bounds,
        "bounds_units": "STEP 源长度单位（未换算）",
        "units": units,
    }
    res["geometry"] = geom
    _add_missing(res, "geometry.triangles", "STEP 为 B-rep 边界表示，未三角化；静态读取不生成网格")
    if counts.get("CARTESIAN_POINT") and not bounds:
        _add_missing(res, "geometry.bounds", "STEP 中 CARTESIAN_POINT 坐标格式未匹配或超过解析上限")
    _add_missing(res, "geometry.units", "STEP 单位未确认") if units is None else None
    _add_missing(res, "physics", "几何文件不含求解物理设置")
    _add_missing(res, "boundaries", "STEP 不含求解边界条件定义")
    _add_missing(res, "forces.values", "几何文件不含力/系数结果")
    _add_limitation(res, "STEP 为静态文本头/实体计数/CARTESIAN_POINT 包围盒读取；不验证 B-rep 拓扑、实体有效性或单位换算。")
    _add_step(res, "step_geometry", True, {"entities": counts, "points_for_bounds": len(pts), "units": units})


def _read_scdocx(path: Path, res: Dict[str, Any]) -> None:
    res["source_format"] = "geometry_scdocx"
    res["solver"] = "geometry"
    size = path.stat().st_size
    if size <= 0:
        raise CaseInspectError("empty_file", "scdocx 文件为空", kind="invalid_file", stage="scdocx")
    info: Dict[str, Any] = {
        "kind": "scdocx", "format": "SpaceClaim zip container", "application": None,
        "app_version": None, "units": None, "length_unit": None, "body_count": None,
        "views": None, "document_version": None, "max_saved_major_version": None,
        "import_source": None, "zip_entries": [], "triangles": None, "bounds": None,
    }
    try:
        with zipfile.ZipFile(path, "r") as z:
            names = z.namelist()
            has_document = "SpaceClaim/document.xml" in names
            info["zip_entries"] = names[:200]
            def read_member(name: str, limit: int = 1024 * 1024) -> Optional[bytes]:
                try:
                    zi = z.getinfo(name)
                    if zi.file_size > limit:
                        return None
                    return z.read(name)
                except Exception:  # noqa: BLE001
                    return None
            app = read_member("docProps/app.xml")
            if app:
                t = app.decode("utf-8", "replace")
                for tag, key in (("Application", "application"), ("LengthType", "length_unit"),
                                 ("AppVersion", "app_version")):
                    mm = re.search(r"<" + tag + r">([^<]*)</" + tag + r">", t)
                    if mm:
                        info[key] = mm.group(1).strip()
                if info.get("length_unit"):
                    info["units"] = info["length_unit"]
            vers = read_member("SpaceClaim/versions.xml")
            if vers:
                t = vers.decode("utf-8", "replace")
                mm = re.search(r"<HighestSavedFromMajorReleases>\s*<int>([^<]+)</int>", t)
                if mm:
                    info["max_saved_major_version"] = mm.group(1).strip()
            doc = read_member("SpaceClaim/document.xml", limit=4 * 1024 * 1024)
            if doc:
                t = doc.decode("utf-8", "replace")
                mm = re.search(r'<Document[^>]*\bversion="([^"]+)"', t)
                if mm:
                    info["document_version"] = mm.group(1)
                mm = re.search(r"<importPath>([^<]*)</importPath>", t)
                if mm and mm.group(1).strip():
                    info["import_source"] = mm.group(1).strip()
            render = read_member("SpaceClaim/Graphics/renderlist.xml", limit=2 * 1024 * 1024)
            if render:
                t = render.decode("utf-8", "replace")
                body_ids = re.findall(r"<Body\b[^>]*\bId=\"([^\"]+)\"", t)
                if body_ids:
                    info["body_count"] = len(set(body_ids))
                else:
                    info["body_count"] = len(re.findall(r"<Body\b", t))
                views = re.findall(r"<View\b[^>]*\bViews=\"(\d+)\"", t)
                if not views:
                    views = [str(len(re.findall(r"<View\b", t)))]
                info["views"] = _to_int(views[0])
                box = re.search(r"<View\b[^>]*\bBox=\"([^\"]+)\"", t)
                if box:
                    try:
                        nums = [float(x) for x in box.group(1).split(",")]
                        if len(nums) == 6 and all(math.isfinite(x) for x in nums):
                            info["bounds"] = {
                                "min": [min(nums[0], nums[3]), min(nums[1], nums[4]), min(nums[2], nums[5])],
                                "max": [max(nums[0], nums[3]), max(nums[1], nums[4]), max(nums[2], nums[5])],
                                "source": "SpaceClaim/Graphics/renderlist.xml View Box (文档单位，未换算)",
                            }
                    except ValueError:
                        pass
    except zipfile.BadZipFile as exc:
        raise CaseInspectError("invalid_scdocx", f"不是有效的 SpaceClaim/ZIP 容器：{exc}",
                               kind="invalid_file", stage="scdocx") from exc
    except OSError as exc:
        raise _exc_to_error(exc, "scdocx") from exc
    if not has_document:
        raise CaseInspectError("invalid_scdocx", "ZIP 中缺少 SpaceClaim/document.xml，不像 scdocx",
                               kind="invalid_file", stage="scdocx")
    info["bounds_units"] = info.get("length_unit") or "unknown"
    res["geometry"] = info
    _add_missing(res, "geometry.triangles", "scdocx 为 CAD 容器，静态读取不三角化")
    _add_missing(res, "geometry.units", "scdocx 单位未确认") if info.get("units") is None else None
    _add_missing(res, "physics", "几何文件不含求解物理设置")
    _add_missing(res, "boundaries", "scdocx 容器不含求解边界条件定义")
    _add_missing(res, "forces.values", "几何文件不含力/系数结果")
    _add_limitation(res, "scdocx 为 ZIP 容器内 XML 元数据静态读取（应用/单位/版本/实体数/包围盒）；不验证 CAD 几何，也不启动 SpaceClaim。")
    _add_step(res, "scdocx_geometry", True, {"application": info.get("application"),
                                             "body_count": info.get("body_count")})


# ---------------------------------------------------------------------------
# Legacy Fluent / Gmsh .msh (static, partial where binary)
# ---------------------------------------------------------------------------

def _read_legacy_or_gmsh(path: Path, fmt: str, res: Dict[str, Any]) -> None:
    size = path.stat().st_size
    if size <= 0:
        raise CaseInspectError("empty_file", f"{path.name} 为空文件", kind="invalid_file", stage="legacy")
    with path.open("rb") as fh:
        head = fh.read(8192)
    text_head = head.decode("utf-8", "replace")
    res["provenance"]["legacy_header_excerpt"] = text_head[:400]
    # Gmsh ASCII .msh v2.x
    if text_head.lstrip().startswith("$MeshFormat"):
        res["source_format"] = "mesh_generic"
        res["solver"] = None
        res["provenance"]["mesh_dialect"] = "gmsh_ascii_or_binary"
        m = re.search(r"\$MeshFormat\s+([^\r\n]+)", text_head)
        fmt_line = m.group(1).strip() if m else ""
        parts = fmt_line.split()
        version = parts[0] if parts else None
        binary_flag = parts[1] if len(parts) > 1 else None
        is_binary = binary_flag not in (None, "0")
        res["version_detail"] = version
        res["geometry"] = {"kind": "gmsh_msh", "format": "Gmsh " + (version or "?"),
                           "binary": is_binary, "physical_groups": [], "triangles": None}
        if not is_binary and version and version.startswith("2"):
            if size > _MAX_STEP_PARSE_BYTES:
                _add_warning(res, f"Gmsh .msh {size} bytes 超过静态解析上限，仅读取文件头")
            else:
                text = path.read_bytes().decode("utf-8", "replace")
                groups: List[Dict[str, Any]] = []
                pm = re.search(r"\$PhysicalNames\s*\r?\n(\d+)\r?\n(.*?)\$EndPhysicalNames", text, re.S)
                if pm:
                    for line in pm.group(2).splitlines():
                        mm = re.match(r'\s*(\d+)\s+(\d+)\s+"([^"]*)"', line)
                        if mm:
                            dim = int(mm.group(1))
                            groups.append({"dimension": dim, "tag": int(mm.group(2)), "name": mm.group(3),
                                           "kind": {0: "point", 1: "curve", 2: "surface", 3: "volume"}.get(dim)})
                res["geometry"]["physical_groups"] = groups
                nm = re.search(r"\$Nodes\s*\r?\n\s*(\d+)\s*\r?\n", text)
                em = re.search(r"\$Elements\s*\r?\n\s*(\d+)\s*\r?\n", text)
                if nm:
                    res["mesh"]["nodes"] = int(nm.group(1))
                    res["mesh"]["vertices"] = int(nm.group(1))
                if em:
                    n_elem = int(em.group(1))
                    res["mesh"]["elements"] = n_elem
                    res["mesh"]["details"]["elements_total"] = n_elem
                    # count element types from 3D element blocks (type + number of tags per element)
                    # v2 element line: elm-number elm-type number-of-tags <tags...> node1 ...
                    em_block = re.search(r"\$Elements\s*\r?\n\s*\d+\s*\r?\n(.*?)\$EndElements", text, re.S)
                    if em_block:
                        type_counts: Dict[str, int] = {}
                        type_names = {1: "line(2-node)", 2: "triangle(3-node)", 3: "quad(4-node)",
                                      4: "tetrahedron(4-node)", 5: "hexahedron(8-node)", 6: "prism(6-node)",
                                      7: "pyramid(5-node)", 15: "point"}
                        for line in em_block.group(1).splitlines():
                            cols = line.split()
                            if len(cols) >= 3 and cols[1].isdigit():
                                t = int(cols[1])
                                tn = type_names.get(t, f"gmsh_type_{t}")
                                type_counts[tn] = type_counts.get(tn, 0) + 1
                        if type_counts:
                            res["mesh"]["details"]["element_types"] = type_counts
                        vol = sum(v for k, v in type_counts.items() if "(4-node)" in k and "tetra" in k)
                        if vol:
                            res["mesh"]["elements_3d"] = sum(v for k, v in type_counts.items()
                                                              if any(w in k for w in ("tetra", "hexa", "prism", "pyramid")))
                _add_missing(res, "mesh.quality", "Gmsh 静态读取不计算网格质量")
                _add_missing(res, "mesh.bounds", "Gmsh 静态读取不解析全部节点坐标")
        else:
            _add_missing(res, "mesh.cells", f"Gmsh {version or '?'}（binary={is_binary}）超过静态解析范围；需 gmsh/求解器读取")
        res["mesh"]["details"]["gmsh_version"] = version
        res["mesh"]["details"]["binary"] = is_binary
        _add_missing(res, "physics", "网格文件不含求解物理设置")
        _add_missing(res, "boundaries", "Gmsh physical groups 不是求解器边界类型；未映射为 boundaries")
        _add_missing(res, "forces.values", "网格文件不含力/系数结果")
        _add_limitation(res, "Gmsh .msh 静态模式只支持 ASCII v2 的 PhysicalNames/Nodes/Elements 计数；不验证网格有效性，不转换为 Fluent 边界。")
        _add_step(res, "gmsh_msh", True, {"version": version, "binary": is_binary})
        return
    # Fluent legacy text-ish header
    if fmt in ("fluent_case_legacy", "fluent_data_legacy", "fluent_mesh_h5", "mesh_generic"):
        is_fluent = any(k in text_head for k in ("ANSYS", "Fluent", "fluent")) or text_head.lstrip().startswith(("(0 ", "(4 ", "(1 "))
        if is_fluent:
            res["source_format"] = fmt if fmt.startswith("fluent_") else "fluent_mesh_legacy"
            res["solver"] = "fluent"
            m = re.search(r"ANSYS\s+Fluent\s+([0-9][0-9A-Za-z.\- ]*)", text_head, re.I)
            if m:
                res["version"] = m.group(1).strip()[:32]
            elif re.search(r"written by ANSYS Meshing", text_head, re.I):
                res["version_detail"] = "written by ANSYS Meshing (version not in header excerpt)"
            _add_missing(res, "mesh", "Fluent legacy 二进制 .cas/.msh 的静态解析未实现；仅识别文件头。请用 --app 只读重开或先转换为 .h5")
            _add_missing(res, "boundaries", "Fluent legacy 二进制 .cas/.msh 的静态解析未实现；仅识别文件头")
            _add_missing(res, "physics", "Fluent legacy 二进制/文本 .cas 的静态解析未实现；仅识别文件头")
            _add_missing(res, "materials", "Fluent legacy 文件的静态解析未实现；仅识别文件头")
            _add_missing(res, "reference_values", "Fluent legacy 文件的静态解析未实现；仅识别文件头")
            _add_missing(res, "forces.values", "Fluent legacy 文件不含求解结果或需要 --app 读取")
            _add_limitation(res, "Fluent legacy .cas/.msh/.dat 静态模式只返回文件头识别与大小；完整读取需 --app（PyFluent 只读重开）。")
            _add_step(res, "legacy_fluent_header", True, {"excerpt": text_head[:120]})
            return
    raise CaseInspectError("unsupported_format",
                           f"未识别的 .msh/.cas 内容（文件头既不是 Gmsh 也不是 Fluent）：{text_head[:80]!r}",
                           kind="unsupported_format", stage="legacy")


# ---------------------------------------------------------------------------
# Per-file dispatcher
# ---------------------------------------------------------------------------

def _inspect_single_file(path: Path, res: Dict[str, Any], *, fmt_info: Optional[Dict[str, Any]] = None,
                         data_file: Optional[Path] = None, companions: Sequence[Path] = (),
                         compute_bounds: bool = True) -> None:
    """Static inspection of one file; fills ``res`` (hashes are managed by caller)."""
    fmt_info = fmt_info or detect_format(path)
    fmt = fmt_info.get("source_format")
    res["source_format"] = fmt
    res["detected_by"] = fmt_info.get("detected_by")
    if path.stat().st_size == 0:
        raise CaseInspectError("empty_file", f"文件为空（0 bytes）：{path}", kind="invalid_file", stage="open")
    low = path.name.lower()
    # HDF5 family: .cas.h5/.dat.h5/.msh.h5 or generic .h5/.hdf5 sniffed
    if fmt in ("fluent_case_h5", "fluent_data_h5", "fluent_mesh_h5", "hdf5_generic"):
        _read_fluent_hdf5_file(path, res, compute_bounds=compute_bounds)
    elif fmt == "starccm_sim":
        _read_starccm_sim_file(path, res)
    elif fmt == "geometry_stl":
        _read_stl(path, res)
    elif fmt == "geometry_step":
        _read_step(path, res)
    elif fmt == "geometry_scdocx":
        _read_scdocx(path, res)
    elif fmt == "fluent_case_legacy":
        _read_legacy_or_gmsh(path, fmt, res)
    elif fmt in ("mesh_generic",) or low.endswith((".msh", ".msh.gz")):
        _read_legacy_or_gmsh(path, fmt or "mesh_generic", res)
    elif fmt in ("fluent_data_legacy",):
        _read_legacy_or_gmsh(path, fmt, res)
    elif fmt == "zip_unknown":
        raise CaseInspectError("unsupported_format", "ZIP 容器，但不是受支持的格式（仅支持 SpaceClaim .scdocx）",
                               kind="unsupported_format", stage="dispatch")
    else:
        raise CaseInspectError("unsupported_format",
                               f"不支持的文件格式：{path.name}（支持 .sim/.cas/.cas.h5/.dat.h5/.msh/.msh.h5/.h5/.stl/.step/.scdocx 与项目 run 目录）",
                               kind="unsupported_format", stage="dispatch")
    # ---- companion data file for Fluent case (.dat/.dat.h5)
    if fmt == "fluent_case_h5":
        cand = None
        if data_file is not None:
            cand = Path(os.path.abspath(str(data_file)))
            if not cand.is_file():
                _add_missing(res, "convergence.residual_history", f"指定的 --data 文件不存在：{cand}")
                _add_warning(res, f"--data 文件不存在：{cand}")
                cand = None
        else:
            for p in list(companions) + _companion_candidates_for(path, fmt):
                pname = p.name.lower()
                looks_like_data = pname.endswith((".dat", ".dat.h5", ".h5")) or pname.startswith("data.")
                if looks_like_data and p.is_file() and p.resolve() != path.resolve():
                    cand = p
                    break
        if cand is not None and cand.is_file():
            comp = _inspect_companion_data(cand, res)
            if comp is not None:
                res["companion_files"].append(comp)
            else:
                _add_warning(res, f"配套数据文件 {cand.name} 无法静态解析；保留 case 结果")
        else:
            _add_missing(res, "convergence.residual_history",
                         "未找到配套 .dat/.dat.h5（可用 --data 指定）；.cas.h5 本身不含残差历史")
        if res.get("convergence", {}).get("latest_residuals"):
            _add_missing(res, "iteration.current", ".cas.h5 不含迭代数，且未从配套数据文件读到有效迭代")
            _add_missing(res, "convergence.converged", "未找到 run 的 result.json；仅状态文件不给出收敛判定")
            _add_missing(res, "convergence.stop_reason", "未找到 run 的 result.json；仅状态文件不给出停止原因")
    # companions hashing for non-auto primary types explicitly supplied
    if companions and fmt != "fluent_case_h5":
        for cp in companions:
            cp = Path(os.path.abspath(str(cp)))
            if not cp.is_file():
                continue
            if all(Path(c.get("path", "")).resolve() != cp.resolve() for c in res["companion_files"] if c.get("path")):
                try:
                    hb = _sha256_file(cp)
                    after = _sha256_file(cp)
                    res["companion_files"].append({
                        "path": str(cp), "role": "explicit_companion",
                        "source_format": detect_format(cp).get("source_format"),
                        "bytes": cp.stat().st_size,
                        "sha256_before": hb, "sha256_after": after,
                        "hash_unchanged": hb == after,
                    })
                except Exception as exc:  # noqa: BLE001
                    _add_warning(res, f"companion {cp} 哈希失败：{exc}")


def _inspect_companion_data(data_path: Path, res: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Read a Fluent .dat.h5 residual history and merge into a case result."""
    comp: Dict[str, Any] = {"path": str(data_path.resolve()), "role": "fluent_data",
                            "source_format": None, "bytes": None,
                            "sha256_before": None, "sha256_after": None, "hash_unchanged": None}
    sub = _empty_result(str(data_path))
    sub["requested_path"] = str(data_path)
    sub["source_path"] = str(data_path)
    sub["input_kind"] = "file"
    try:
        hb = _sha256_file(data_path)
        comp["sha256_before"] = hb
        comp["bytes"] = data_path.stat().st_size
        fi = detect_format(data_path)
        sub["source_format"] = fi.get("source_format")
        comp["source_format"] = fi.get("source_format")
        if fi.get("source_format") == "fluent_data_h5":
            _read_fluent_hdf5_file(data_path, sub)
        elif fi.get("source_format") == "fluent_data_legacy":
            _read_legacy_or_gmsh(data_path, "fluent_data_legacy", sub)
        else:
            sub["error"] = {"code": "unsupported_companion", "kind": "unsupported_format",
                            "message": f"配套文件不是受支持的 Fluent data 格式：{fi.get('source_format')}",
                            "stage": "companion"}
        ha = _sha256_file(data_path)
        comp["sha256_after"] = ha
        comp["hash_unchanged"] = hb == ha
        if not comp["hash_unchanged"]:
            _add_warning(res, f"配套数据文件在读取期间发生变化：{data_path.name}")
        if sub.get("error"):
            _add_warning(res, f"配套数据文件 {data_path.name}: {sub['error'].get('message')}")
            return comp
        # merge iteration / convergence / fields
        if sub["iteration"].get("current") is not None:
            res["iteration"].update({"current": sub["iteration"]["current"],
                                     "source": f"{data_path.name}: " + str(sub["iteration"].get("source") or "")})
        if sub.get("convergence", {}).get("latest_residuals"):
            res["convergence"].update({
                "latest_residuals": sub["convergence"].get("latest_residuals"),
                "residual_history": sub["convergence"].get("residual_history"),
            })
        if sub.get("fields"):
            res["fields"] = sub["fields"]
        if sub.get("version") and not res.get("version"):
            res["version"] = sub["version"]
        for mf in sub.get("missing_fields", []):
            if mf.get("field", "").startswith(("convergence.", "mesh", "boundaries", "physics", "materials",
                                                "reference_values", "forces")):
                # only carry reasons relevant to the data file, not its non-applicable sections
                if mf.get("field") in ("convergence.converged", "convergence.stop_reason"):
                    _add_missing(res, mf["field"], mf.get("reason", ""))
        _add_step(res, "fluent_companion_data", True, {"file": data_path.name,
                                                       "residual_equations": len(sub["convergence"].get("latest_residuals") or {})})
    except CaseInspectError as exc:
        comp["error"] = {"code": exc.code, "kind": exc.kind, "message": exc.message}
        _add_warning(res, f"配套数据文件 {data_path.name} 读取失败：{exc.code}: {exc.message}")
        try:
            comp["sha256_after"] = _sha256_file(data_path)
            comp["hash_unchanged"] = comp["sha256_after"] == comp["sha256_before"]
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        err = _exc_to_error(exc, "companion")
        comp["error"] = {"code": err.code, "kind": err.kind, "message": err.message}
        _add_warning(res, f"配套数据文件 {data_path.name} 读取失败：{type(exc).__name__}: {exc}")
    return comp


# ---------------------------------------------------------------------------
# Project run directory reader
# ---------------------------------------------------------------------------

def _load_json_doc(path: Path, res: Dict[str, Any], max_bytes: int = _MAX_METADATA_JSON_BYTES) -> Any:
    try:
        size = path.stat().st_size
        if size > max_bytes:
            _add_warning(res, f"{path.name} 大小 {size} bytes 超过元数据读取上限 {max_bytes}，已跳过解析")
            return None
        raw = path.read_bytes()
    except Exception as exc:  # noqa: BLE001
        _add_warning(res, f"读取 {path.name} 失败：{type(exc).__name__}: {exc}")
        return None
    if not raw.strip():
        return None
    try:
        return json.loads(raw.decode("utf-8-sig", "replace"))
    except Exception as exc:  # noqa: BLE001
        _add_warning(res, f"{path.name} JSON 解析失败：{type(exc).__name__}: {exc}")
        return None


def _read_props(path: Path, res: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            _add_warning(res, f"{path.name} 超过 properties 读取上限，已跳过")
            return out
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    except Exception as exc:  # noqa: BLE001
        _add_warning(res, f"读取 {path.name} 失败：{type(exc).__name__}: {exc}")
    return out


def _detect_solver_from_texts(texts: Iterable[Any]) -> Optional[str]:
    for t in texts:
        if t is None:
            continue
        s = str(t).lower()
        if "star-ccm" in s or "starccm" in s or "simcenter star" in s:
            return "starccm"
        if "fluent" in s or "ansys" in s:
            return "fluent"
    return None


_FORCE_KEYS = {"CL", "CD", "CY", "CX", "CN", "Cl", "Cm", "Cn", "Cz", "Cx", "Cy",
               "CDp", "CDv", "CD_monitor", "CL_monitor", "Fx", "Fy", "Fz", "Mx", "My", "Mz",
               "drag", "lift", "side_force", "residual_max"}


def _extract_forces_from_mapping(values: Dict[str, Any], source: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(values, dict):
        return out
    for k, v in values.items():
        key = str(k)
        if key in ("reference", "forces_complete", "step", "iteration", "source"):
            continue
        if key in _FORCE_KEYS or key.startswith("CD_") or key.startswith("CL_"):
            f = _to_float(v)
            if f is not None:
                out[key] = f
    return out


def _parse_recorded_boundaries(value: Any, source: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if value is None:
        return out
    if isinstance(value, str):
        # "inlet:InletBoundary,outlet:PressureBoundary,walls_ymin/walls_ymax:SymmetryBoundary"
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                names, btype = part.rsplit(":", 1)
                btype = btype.strip() or None
                for n in re.split(r"\s*/\s*", names.strip()):
                    if n:
                        out.append({"name": n, "type": btype, "source": source})
            else:
                out.append({"name": part, "type": None, "source": source})
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str):
                out.append({"name": str(k), "type": v, "source": source})
            elif isinstance(v, dict):
                out.append({"name": str(k), "type": v.get("type") or v.get("boundary_type"), "source": source})
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                out.extend(_parse_recorded_boundaries(item, source))
            elif isinstance(item, dict):
                name = item.get("name") or item.get("zone") or item.get("boundary")
                if name:
                    out.append({"name": str(name), "type": item.get("type") or item.get("boundary_type"),
                                "zone_id": item.get("zone_id") or item.get("id"), "source": source})
    dedup: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for b in out:
        dedup.setdefault((b.get("name"), b.get("type")), b)
    return list(dedup.values())


def _merge_boundaries(primary: Optional[List[Dict[str, Any]]],
                      fallback: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    if not primary and not fallback:
        return primary if primary is not None else fallback
    if not primary:
        return fallback
    if not fallback:
        return primary
    fb_by_name = {b.get("name"): b for b in fallback if b.get("name")}
    merged: List[Dict[str, Any]] = []
    seen = set()
    for b in primary:
        nm = b.get("name")
        row = dict(b)
        fb = fb_by_name.get(nm)
        if fb:
            if not row.get("type") and fb.get("type"):
                row["type"] = fb.get("type")
                row["type_source"] = fb.get("source")
            if row.get("zone_id") is None and fb.get("zone_id") is not None:
                row["zone_id"] = fb.get("zone_id")
        merged.append(row)
        seen.add(nm)
    for b in fallback:
        if b.get("name") not in seen:
            merged.append(dict(b))
    return merged


def _merge_recorded_into_mesh(res: Dict[str, Any], mesh_rec: Any, src: str) -> None:
    if isinstance(mesh_rec, str):
        res["mesh"]["details"].setdefault("recorded_text", {})[src] = mesh_rec[:1200]
        return
    if not isinstance(mesh_rec, dict):
        return
    mesh = res["mesh"]
    mapping = {
        "cells": ("cells", "cell_count", "mesh_cells", "n_cells"),
        "interior_faces": ("interior_faces", "interior_face_count", "n_interior_faces"),
        "faces": ("faces", "face_count", "n_faces"),
        "vertices": ("vertices", "vertex_count", "nodes", "node_count", "n_nodes"),
        "regions": ("regions", "region_count"),
        "boundaries": ("boundaries", "boundary_count"),
    }
    for target, keys in mapping.items():
        val = _first_present(mesh_rec, keys)
        if val is None:
            continue
        if target in ("cells", "interior_faces", "faces", "vertices", "regions", "boundaries"):
            ival = _to_int(val)
        else:
            ival = val
        if ival is None:
            continue
        if target == "vertices":
            if mesh.get("vertices") is None:
                mesh["vertices"] = ival
            if mesh.get("nodes") is None:
                mesh["nodes"] = ival
        elif mesh.get(target) is None:
            mesh[target] = ival
    if mesh_rec.get("dimension") is not None and mesh.get("dimension") is None:
        d = mesh_rec.get("dimension")
        if isinstance(d, str) and d.strip().lower() in ("2d", "2"):
            mesh["dimension"] = 2
        elif isinstance(d, str) and d.strip().lower() in ("3d", "3"):
            mesh["dimension"] = 3
        else:
            di = _to_int(d)
            if di is not None:
                mesh["dimension"] = di
    if mesh_rec.get("mesh_report") is not None and mesh.get("quality") is None:
        raw_report = mesh_rec.get("mesh_report")
        parsed = None
        if isinstance(raw_report, dict):
            parsed = raw_report
        elif isinstance(raw_report, str):
            try:
                parsed = ast.literal_eval(raw_report)
            except Exception:  # noqa: BLE001
                parsed = None
        q: Dict[str, Any] = {"source": f"{src} mesh.mesh_report (recorded; not re-verified)",
                             "raw": raw_report if isinstance(raw_report, (str, dict)) else _text_of(raw_report)}
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                q[str(k)] = v
        mesh["quality"] = q
    if mesh_rec.get("geometry") is not None:
        mesh["details"].setdefault("recorded_geometry", {})[src] = mesh_rec.get("geometry")
    for k, v in mesh_rec.items():
        if k in ("cells", "interior_faces", "faces", "vertices", "nodes", "regions",
                 "boundaries", "dimension", "mesh_report", "geometry"):
            continue
        mesh["details"].setdefault("recorded", {}).setdefault(src, {})[str(k)] = _jsonable(v)
    if mesh_rec.get("base_size_m") is not None:
        mesh["details"].setdefault("recorded", {}).setdefault(src, {})["base_size_m"] = _to_float(mesh_rec.get("base_size_m")) or mesh_rec.get("base_size_m")
    if mesh.get("nodes") is not None and mesh.get("vertices") is None:
        mesh["vertices"] = mesh["nodes"]
    if mesh.get("nodes") is None and mesh.get("vertices") is not None:
        mesh["nodes"] = mesh["vertices"]


_STARCCM_RECORDED_LABELS = {
    "3d": "3d", "2d": "2d", "steady": "steady", "unsteady": "unsteady",
    "single_component_gas": "single-component-gas", "multi_component_gas": "multi-component-gas",
    "segregated_flow": "segregated-flow", "coupled_flow": "coupled-flow",
    "constant_density": "constant-density", "ideal_gas": "ideal-gas",
    "turbulent": "turbulent", "rans": "rans", "sst_kw": "sst-k-omega",
    "kw_all_yplus_wall_treatment": "kw-all-yplus-wall-treatment",
    "kw_low_yplus_wall_treatment": "kw-low-yplus-wall-treatment",
    "laminar": "laminar", "energy": "energy",
}


def _merge_recorded_into_physics(res: Dict[str, Any], phys_rec: Any, src: str) -> None:
    physics = res["physics"]
    if phys_rec is None:
        return
    if isinstance(phys_rec, str):
        physics["details"].setdefault("recorded_text", {})[src] = phys_rec[:2000]
        return
    if not isinstance(phys_rec, dict):
        return
    physics["details"].setdefault("recorded", {})[src] = _jsonable(phys_rec)
    labels: List[str] = []
    for k, v in phys_rec.items():
        if v is True and k in _STARCCM_RECORDED_LABELS:
            labels.append(_STARCCM_RECORDED_LABELS[k])
    if physics.get("models") is None and labels:
        physics["models"] = _dedupe_keep(labels)
    if physics.get("solver_type") is None:
        if phys_rec.get("segregated_flow") is True:
            physics["solver_type"] = "segregated"
        elif phys_rec.get("coupled_flow") is True:
            physics["solver_type"] = "coupled"
    if physics.get("time") is None:
        if phys_rec.get("steady") is True:
            physics["time"] = "steady"
        elif phys_rec.get("steady") is False:
            physics["time"] = "unsteady"
    if physics.get("turbulence") is None:
        if phys_rec.get("sst_kw") is True:
            physics["turbulence"] = "sst-k-omega"
        elif phys_rec.get("laminar") is True:
            physics["turbulence"] = "laminar"
    if physics.get("energy") is None and isinstance(phys_rec.get("energy"), bool):
        physics["energy"] = phys_rec.get("energy")


def _populate_run_from_documents(res: Dict[str, Any], docs: Dict[str, Any],
                                 rb_props: Dict[str, str], run_dir: Path) -> None:
    run = docs.get("run.json") if isinstance(docs.get("run.json"), dict) else {}
    result = docs.get("result.json") if isinstance(docs.get("result.json"), dict) else {}
    summary = docs.get("run_summary.json") if isinstance(docs.get("run_summary.json"), dict) else {}
    config_snap = docs.get("config_snapshot.json") if isinstance(docs.get("config_snapshot.json"), dict) else {}
    config = config_snap.get("config") if isinstance(config_snap.get("config"), dict) else {}
    meta = config_snap.get("metadata") if isinstance(config_snap.get("metadata"), dict) else {}
    summary_solve = summary.get("solve") if isinstance(summary.get("solve"), dict) else {}
    summary_iteration = summary.get("iteration") if isinstance(summary.get("iteration"), dict) else {}
    res["source_format"] = "project_run_dir"
    res["detected_by"] = "filesystem"
    # ---- solver / version
    solver = _detect_solver_from_texts([
        result.get("solver"), summary.get("solver"), summary.get("solver_product"),
        meta.get("solver"), meta.get("solver_id"), meta.get("solver_label"),
        config.get("solver"), run.get("solver"),
        summary.get("schema") if str(summary.get("schema", "")).startswith("starccm.") else None,
        rb_props.get("STAR_VERSION"),
    ])
    if solver is None and run_dir.name.lower().find("starccm") >= 0:
        solver = None  # name is only a weak hint; do not force
    if solver:
        res["solver"] = solver
    summary_solver_text = str(summary.get("solver") or "")
    if res["solver"] == "starccm" or summary_solver_text:
        mm = re.search(r"(STAR-CCM\+?\s*)(\d{4})", summary_solver_text, re.I)
        if mm:
            res["version"] = mm.group(2)
        elif summary.get("solver_version"):
            res["version"] = str(summary.get("solver_version"))
    if summary.get("solver_version"):
        res["version_detail"] = str(summary.get("solver_version"))
    if rb_props.get("STAR_VERSION"):
        res["provenance"]["readback_star_version"] = rb_props.get("STAR_VERSION")
    # ---- run state
    started = run.get("started_at") or run.get("started") or result.get("started_at") or summary.get("started")
    finished = run.get("finished_at") or run.get("finished") or result.get("finished_at") or summary.get("finished")
    elapsed = _to_float(run.get("elapsed_s") or result.get("elapsed_s") or summary.get("elapsed_s"))
    res["run"] = {
        "name": result.get("name") or run.get("name") or run.get("run_name") or summary.get("run_name"),
        "project": run.get("project") or summary.get("project") or meta.get("project"),
        "run_id": run.get("run_id") or result.get("run_id") or summary.get("run_id"),
        "job_id": run.get("job_id") or result.get("job_id") or summary.get("job_id"),
        "status": run.get("status") or run.get("job_status") or result.get("status"),
        "result_status": result.get("status"),
        "success": result.get("success") if "success" in result else run.get("success"),
        "stage": run.get("stage"),
        "exit_code": run.get("exit_code"),
        "started_at": started,
        "finished_at": finished,
        "elapsed_s": elapsed,
        "message": result.get("message") or run.get("message"),
        "error": run.get("error") or result.get("error"),
        "readback_ok": result.get("readback_ok") if "readback_ok" in result else None,
        "run_dir": run.get("run_dir") or result.get("run_dir") or str(run_dir),
    }
    # ---- iteration
    it = res["iteration"]
    it_sources = []
    for value, src in ((run.get("iteration"), "run.json:iteration"),
                       (result.get("iterations"), "result.json:iterations"),
                       (summary_iteration.get("iterations_done"), "run_summary.json:iteration.iterations_done"),
                       (summary_solve.get("iterations"), "run_summary.json:solve.iterations")):
        iv = _to_int(value)
        if iv is not None:
            it["current"] = iv
            it["source"] = src
            it_sources.append(src)
            break
    max_it = None
    for value, src in ((result.get("max_iterations"), "result.json:max_iterations"),
                       (summary_solve.get("max_iterations"), "run_summary.json:solve.max_iterations"),
                       (_get_path(config, "solve.max_iterations"), "config_snapshot.json:config.solve.max_iterations"),
                       (run.get("max_iterations"), "run.json:max_iterations")):
        mv = _to_int(value)
        if mv is not None:
            max_it = mv
            it["max"] = mv
            break
    if it_sources and summary_iteration.get("stop_reason"):
        it["details"]["stop_reason"] = summary_iteration.get("stop_reason")
    if it.get("current") is None:
        _add_missing(res, "iteration.current", "run.json/result.json/run_summary.json 中均无迭代数字段")
    # ---- convergence
    conv = res["convergence"]
    conv_sources = []
    if "converged" in result:
        conv["converged"] = result.get("converged")
        conv_sources.append("result.json:converged")
    elif "converged" in summary:
        conv["converged"] = summary.get("converged")
        conv_sources.append("run_summary.json:converged")
    elif "converged" in summary_solve:
        conv["converged"] = summary_solve.get("converged")
        conv_sources.append("run_summary.json:solve.converged")
    stop_reason = (result.get("stop_reason") or summary_iteration.get("stop_reason")
                   or summary_solve.get("stop_reason"))
    if stop_reason:
        conv["stop_reason"] = str(stop_reason)
    latest_res = None
    if isinstance(run.get("latest_residuals"), dict):
        latest_res = run.get("latest_residuals")
        conv_sources.append("run.json:latest_residuals")
    elif isinstance(result.get("final_residuals"), dict):
        latest_res = result.get("final_residuals")
        conv_sources.append("result.json:final_residuals")
    elif isinstance(summary_solve.get("final_residuals"), dict):
        latest_res = summary_solve.get("final_residuals")
        conv_sources.append("run_summary.json:solve.final_residuals")
    elif isinstance(result.get("residuals"), dict):
        latest_res = result.get("residuals")
        conv_sources.append("result.json:residuals")
    if isinstance(latest_res, dict) and latest_res:
        conv["latest_residuals"] = {str(k): _to_float(v) for k, v in latest_res.items()
                                    if _to_float(v) is not None}
        conv["latest_residuals_source"] = ",".join(s for s in conv_sources if "residual" in s)
    if result.get("steady_converged") is not None:
        conv.setdefault("details", {})["steady_converged"] = result.get("steady_converged")
    if result.get("final_residual_max") is not None:
        conv.setdefault("details", {})["final_residual_max"] = result.get("final_residual_max")
    for name in ("residual_history.json", "residuals.csv"):
        p = run_dir / name
        if p.is_file():
            conv.setdefault("details", {})["residual_history_file"] = name
            break
    if conv.get("converged") is None:
        _add_missing(res, "convergence.converged", "run 记录未给出 converged 判定")
    if conv.get("latest_residuals") is None:
        _add_missing(res, "convergence.latest_residuals", "run 记录中未找到残差字段；若 run 目录含 case/data 文件将从静态读取补充")
    # ---- forces
    forces = res["forces"]
    fvals: Dict[str, float] = {}
    f_sources: List[str] = []
    for cand, src in ((result, "result.json"), (run.get("latest_forces"), "run.json:latest_forces"),
                      (summary.get("final"), "run_summary.json:final"),
                      (summary.get("final_forces"), "run_summary.json:final_forces")):
        if isinstance(cand, dict):
            got = _extract_forces_from_mapping(cand, src)
            for k, v in got.items():
                if k not in fvals:
                    fvals[k] = v
                    if src not in f_sources:
                        f_sources.append(src)
    # readback_summary.properties (STAR-CCM+ readback) keys final.Fx / final.CD / final.CD_monitor
    rb_vals = {}
    for k, v in rb_props.items():
        if k.startswith("final.") and k != "final.CD_monitor" or k == "final.CD_monitor":
            f = _to_float(v)
            if f is not None:
                rb_vals[k.split(".", 1)[1]] = f
    if rb_vals:
        for k, v in rb_vals.items():
            if k not in fvals:
                fvals[k] = v
        if "readback_summary.properties" not in f_sources:
            f_sources.append("readback_summary.properties")
    if fvals:
        forces["values"] = fvals
        forces["source"] = "+".join(f_sources)
    if "forces_complete" in result:
        forces["forces_complete"] = result.get("forces_complete")
    elif isinstance(run.get("latest_forces"), dict) and "forces_complete" in run["latest_forces"]:
        forces["forces_complete"] = run["latest_forces"].get("forces_complete")
    ref = result.get("reference")
    if ref is None and isinstance(run.get("latest_forces"), dict):
        ref = run["latest_forces"].get("reference")
    if ref is None:
        ref = summary.get("reference")
    if ref is not None:
        forces["reference"] = _jsonable(ref)
    for name in ("force_history.json", "force_history.csv", "force_history_fluent.dat"):
        if (run_dir / name).is_file():
            forces["history_available"] = True
            forces["history_file"] = name
            break
    if forces["history_available"] is None:
        forces["history_available"] = False
    if forces.get("values") is None:
        _add_missing(res, "forces.values", "run 记录中未找到力/系数数值；若 run 目录含 case 文件不会凭空产生报告值")
    # readback report definitions if any
    rb_reports = {}
    for k, v in rb_props.items():
        if k.startswith("report.") or k.startswith("reports."):
            rb_reports[k] = v
    # ---- mesh / boundaries / physics / materials / reference from recorded summaries
    for cand, src in ((summary.get("mesh"), "run_summary.json:mesh"), (result.get("mesh"), "result.json:mesh")):
        if cand is not None:
            _merge_recorded_into_mesh(res, cand, src)
    mesh_cells_result = _first_present(result, ("mesh_cells", "cells"))
    if res["mesh"].get("cells") is None and _to_int(mesh_cells_result) is not None:
        res["mesh"]["cells"] = _to_int(mesh_cells_result)
    # config snapshot: files roles / software
    cfg_files = config_snap.get("files")
    if isinstance(cfg_files, list):
        res["run"]["config_files"] = [
            {"label": f.get("label"), "path": f.get("path"), "exists": f.get("exists"),
             "bytes": f.get("bytes"), "sha256": f.get("sha256")}
            for f in cfg_files[:20] if isinstance(f, dict)
        ]
        for f in cfg_files:
            if isinstance(f, dict) and str(f.get("label", "")).lower() in ("mesh", "mesh_file", "case_file") \
                    and res["mesh"].get("cells") is None and f.get("bytes") is not None:
                res["mesh"]["details"].setdefault("config_snapshot_files", []).append(
                    {"label": f.get("label"), "path": f.get("path"), "bytes": f.get("bytes")})
    software = config_snap.get("software")
    if software:
        res["provenance"]["config_snapshot_software"] = _jsonable(software)
    # boundaries recorded
    recorded_b = None
    bsrc = None
    for cand, src in ((summary.get("boundaries"), "run_summary.json:boundaries"),
                      (result.get("boundaries"), "result.json:boundaries")):
        if cand is not None:
            parsed = _parse_recorded_boundaries(cand, src)
            if parsed:
                recorded_b, bsrc = parsed, src
                break
    if recorded_b:
        res["boundaries"] = recorded_b
        if any(b.get("type") is None for b in recorded_b):
            _add_missing(res, "boundaries[].type", "run 记录中部分边界没有类型")
    # physics recorded
    for cand, src in ((summary.get("physics"), "run_summary.json:physics"),
                      (result.get("physics"), "result.json:physics")):
        if cand is not None:
            _merge_recorded_into_physics(res, cand, src)
    # materials recorded (starccm summary: physics.material + density/viscosity)
    recorded_mat: List[Dict[str, Any]] = []
    if isinstance(summary.get("physics"), dict):
        sp = summary["physics"]
        mname = sp.get("material")
        if mname:
            props: Dict[str, Any] = {}
            if _to_float(sp.get("density_kg_m3")) is not None:
                props["density_kg_m3"] = _to_float(sp.get("density_kg_m3"))
            if _to_float(sp.get("viscosity_pa_s")) is not None:
                props["viscosity_pa_s"] = _to_float(sp.get("viscosity_pa_s"))
            recorded_mat.append({"name": str(mname), "phase": None, "properties": props or None,
                                 "source": "run_summary.json:physics (material/density/viscosity)"})
    if recorded_mat:
        res["materials"] = recorded_mat
    # reference recorded
    ref_rec = summary.get("reference") if isinstance(summary.get("reference"), dict) else None
    if ref_rec:
        rv: Dict[str, Any] = {}
        rmap = {"velocity_m_s": "velocity_m_s", "U_m_s": "velocity_m_s",
                "density_kg_m3": "density_kg_m3", "rho_kg_m3": "density_kg_m3",
                "area_m2": "area_m2", "length_m": "length_m"}
        for k, v in ref_rec.items():
            f = _to_float(v)
            target = rmap.get(k)
            if target and f is not None:
                rv[target] = f
            else:
                rv[k] = _jsonable(v)
        if rv:
            rv["source"] = "run_summary.json:reference"
            res["reference_values"] = rv
    # solver settings recorded
    srec: Dict[str, Any] = {}
    for key in ("scheme", "pressure_velocity_coupling", "alpha_deg", "mach", "reynolds",
                "reynolds_number", "steady_converged", "converged", "stop_reason"):
        if key in result:
            srec[key] = _jsonable(result.get(key))
    cfg_solve = config.get("solve") if isinstance(config.get("solve"), dict) else {}
    for key in ("scheme", "solver_type", "discretization", "pressure_velocity_coupling"):
        if key in cfg_solve:
            srec.setdefault(key, _jsonable(cfg_solve.get(key)))
    if srec:
        res["solver_settings"]["raw"]["recorded"] = srec
        res["solver_settings"]["notes"].append("recorded 字段来自 run 的 result.json/config_snapshot，原样保留，非静态解析。")
    # limits / warnings / validation level
    for w in result.get("mesh_warnings") or []:
        _add_warning(res, f"mesh_warning(recorded): {w}")
    for w in summary.get("warnings") or []:
        if isinstance(w, str) and len(w) < 500:
            _add_warning(res, f"run_summary warning(recorded): {w}")
    vl = result.get("validation_level") or summary.get("validation_level")
    if vl:
        res["run"]["validation_level"] = vl
        _add_limitation(res, f"运行记录标注的验证等级：{vl}（本读回工具不改变、不升级该结论）。")
    for lim in summary.get("limits") or []:
        if isinstance(lim, str):
            _add_limitation(res, f"run_summary.limits(recorded): {lim}")
    if result.get("workflow_evidence") is not None:
        res["run"]["workflow_evidence"] = _jsonable(result.get("workflow_evidence"))
    # residual max / iterations from summary solve
    if summary_solve.get("final_residual_max") is not None:
        res["convergence"].setdefault("details", {})["final_residual_max"] = summary_solve.get("final_residual_max")
    # macro run records (stage05 style) markers
    markers = run.get("markers")
    if isinstance(markers, list) and markers:
        picked = {}
        for m in markers:
            if isinstance(m, str) and "=" in m:
                k, v = m.split("=", 1)
                if any(k.startswith(p) for p in ("CFDAUTOPIPE_NEXT_REGION", "CFDAUTOPIPE_NEXT_BOUNDARIES_COUNT",
                                                 "CFDAUTOPIPE_NEXT_CELLS", "CFDAUTOPIPE_NEXT_FACES",
                                                 "CFDAUTOPIPE_NEXT_NODES", "CFDAUTOPIPE_NEXT_MESH_REPORT")):
                    picked[k] = v[:500]
        if picked:
            res["run"]["macro_markers"] = picked
    res["provenance"]["run_documents"] = {
        name: {"keys": sorted(doc.keys())[:60] if isinstance(doc, dict) else type(doc).__name__}
        for name, doc in docs.items() if doc is not None
    }
    if rb_props:
        res["provenance"]["readback_properties"] = {"fields": sorted(rb_props.keys())[:80]}
    res["provenance"]["access_mode"] = "files-only"
    res["access_mode"] = "files-only"


def _inspect_run_dir(run_dir: Path, res: Dict[str, Any], *, companion: Any = None,
                     data_file: Any = None, compute_bounds: bool = True,
                     deep_case: bool = True) -> None:
    files = _collect_run_read_files(run_dir)
    if not files:
        raise CaseInspectError("not_a_run_directory",
                               f"目录中没有可读的运行元数据或 case 文件：{run_dir}",
                               kind="bad_input", stage="run_dir")
    res["source_format"] = "project_run_dir"
    docs: Dict[str, Any] = {}
    for name in _RUN_METADATA_JSON:
        p = run_dir / name
        if p.is_file():
            docs[name] = _load_json_doc(p, res)
    rb_props = {}
    p = run_dir / "readback_summary.properties"
    if p.is_file():
        rb_props = _read_props(p, res)
    _add_step(res, "run_metadata", True, {"files": [f.name for f in files]})
    _populate_run_from_documents(res, docs, rb_props, run_dir)
    # embedded primary case readback (static)
    primary = _select_primary_case_file(run_dir)
    if deep_case and primary is not None:
        try:
            hb = _sha256_file(primary)
            fi = detect_format(primary)
            sub = _empty_result(str(primary))
            sub["requested_path"] = str(primary)
            sub["source_path"] = str(primary)
            sub["input_kind"] = "file"
            sub["file_extension"] = primary.name
            sub["source_format"] = fi.get("source_format")
            sub["detected_by"] = fi.get("detected_by")
            try:
                _inspect_single_file(primary, sub, fmt_info=fi,
                                     data_file=Path(os.path.abspath(str(data_file))) if data_file else None,
                                     compute_bounds=compute_bounds)
            except CaseInspectError as exc:
                _set_error(sub, exc)
            except Exception as exc:  # noqa: BLE001
                _set_error(sub, _exc_to_error(exc, "embedded_case"))
            sub = _finalize(sub, time.perf_counter())
            sub["source_sha256_before"] = hb
            sub["source_sha256_after"] = _sha256_file(primary)
            sub["hash_unchanged"] = sub["source_sha256_before"] == sub["source_sha256_after"]
            _merge_embedded_case(res, sub, primary, run_dir)
        except Exception as exc:  # noqa: BLE001
            _add_warning(res, f"目录内主文件 {primary.name} 静态读取失败：{type(exc).__name__}: {exc}")
    elif primary is None:
        _add_missing(res, "embedded_case", "run 目录内未找到可识别的 .cas/.sim/.h5 case 文件；仅返回 JSON 记录字段")


def _merge_embedded_case(res: Dict[str, Any], sub: Dict[str, Any], primary: Path,
                         run_dir: Path) -> None:
    """Merge the static readback of the run's primary case file into a run-dir result."""
    rel = primary.name
    emb = {
        "file": rel,
        "source_format": sub.get("source_format"),
        "status": sub.get("status"),
        "source_sha256_before": sub.get("source_sha256_before"),
        "source_sha256_after": sub.get("source_sha256_after"),
        "hash_unchanged": sub.get("hash_unchanged"),
        "populated_sections": sub.get("populated_sections"),
        "access_mode": "static-readonly",
    }
    res["provenance"]["embedded_case"] = emb
    if sub.get("error"):
        _add_warning(res, f"目录内主文件 {rel} 读取错误：{sub['error'].get('code')}: {sub['error'].get('message')}")
    if sub.get("source_format"):
        res["provenance"]["embedded_case_format"] = sub.get("source_format")
    # solver/version
    if res.get("solver") is None and sub.get("solver"):
        res["solver"] = sub["solver"]
    elif res.get("solver") and sub.get("solver") and res["solver"] != sub["solver"]:
        _add_warning(res, f"run 记录的 solver={res['solver']} 与目录内主文件识别结果 {sub['solver']} 不一致；保持 run 记录并保留主文件条目于 provenance.embedded_case")
    if sub.get("version") and (res.get("version") is None or str(res.get("version")) in ("", "None")):
        res["version"] = sub["version"]
        if sub.get("version_detail") and not res.get("version_detail"):
            res["version_detail"] = sub.get("version_detail")
    # mesh: fill missing / null values from the actual file
    smesh = sub.get("mesh") or {}
    mesh = res["mesh"]
    for key in ("cells", "faces", "interior_faces", "nodes", "vertices", "dimension", "units",
                "cell_zones", "face_zones", "node_zones", "zone_count", "regions", "boundaries",
                "bounds", "bounds_m", "quality"):
        if mesh.get(key) is None and smesh.get(key) is not None:
            mesh[key] = smesh.get(key)
    if isinstance(smesh.get("details"), dict) and smesh["details"]:
        mesh.setdefault("details", {})
        mesh["details"]["embedded_case"] = _jsonable(smesh["details"])
        mesh["details"].setdefault("counts_source", f"{rel} ({sub.get('source_format')})")
    # zones
    szones = sub.get("zones") or {}
    for key in ("cell", "face", "node", "region", "boundary"):
        if res["zones"].get(key) is None and szones.get(key) is not None:
            res["zones"][key] = szones[key]
    # boundaries: recorded types fill static nulls
    if sub.get("boundaries") is not None:
        res["boundaries"] = _merge_boundaries(sub.get("boundaries"), res.get("boundaries"))
    # physics: prefer recorded details + static structure; if res has recorded labels use them,
    # otherwise take static; merge details
    sphys = sub.get("physics") or {}
    if res["physics"].get("models") is None and sphys.get("models") is not None:
        res["physics"]["models"] = sphys["models"]
    for key in ("solver_type", "time", "energy", "turbulence"):
        if res["physics"].get(key) is None and sphys.get(key) is not None:
            res["physics"][key] = sphys.get(key)
    if sphys.get("details"):
        res["physics"].setdefault("details", {})["embedded_case"] = _jsonable(sphys["details"])
    # materials
    if sub.get("materials"):
        if res.get("materials"):
            # enrich recorded materials with static names; keep recorded numeric properties
            existing = {m.get("name"): m for m in res["materials"] if isinstance(m, dict)}
            merged = []
            for m in sub["materials"]:
                nm = m.get("name")
                if nm in existing:
                    row = dict(m)
                    rec_props = existing[nm].get("properties")
                    if rec_props:
                        row["properties"] = rec_props
                        row["properties_source"] = existing[nm].get("source")
                    merged.append(row)
                else:
                    merged.append(m)
            for nm, m in existing.items():
                if all(nm != x.get("name") for x in merged):
                    merged.append(m)
            res["materials"] = merged
        else:
            res["materials"] = sub["materials"]
    # reference values: static case values win; recorded fill missing keys
    if sub.get("reference_values"):
        if not res.get("reference_values"):
            res["reference_values"] = sub["reference_values"]
        else:
            merged_ref = dict(sub["reference_values"])
            for k, v in (res.get("reference_values") or {}).items():
                if k not in merged_ref or merged_ref.get(k) is None:
                    merged_ref[k] = v
            merged_ref.setdefault("source", sub["reference_values"].get("source"))
            res["reference_values"] = merged_ref
    # solver settings: fill static details but keep recorded raw
    ss = res["solver_settings"]
    sss = sub.get("solver_settings") or {}
    for key in ("discretization", "under_relaxation", "residual_criteria"):
        if ss.get(key) is None and sss.get(key) is not None:
            ss[key] = sss.get(key)
    if sss.get("raw"):
        ss.setdefault("raw", {})["embedded_case"] = _jsonable(sss["raw"])
    for note in sss.get("notes") or []:
        if note not in ss.setdefault("notes", []):
            ss["notes"].append(note)
    # iteration: only if run JSON had none; data-file iteration is less authoritative than run JSON
    if res["iteration"].get("current") is None and sub["iteration"].get("current") is not None:
        src = sub["iteration"].get("source") or "embedded_case"
        res["iteration"]["current"] = sub["iteration"]["current"]
        res["iteration"]["source"] = f"{rel}: {src}"
    # convergence residual history from companion data read in sub
    sconv = sub.get("convergence") or {}
    if res["convergence"].get("latest_residuals") is None and sconv.get("latest_residuals"):
        res["convergence"]["latest_residuals"] = sconv["latest_residuals"]
        res["convergence"]["latest_residuals_source"] = f"{rel}: {sconv.get('source') or 'companion data residuals'}"
    if res["convergence"].get("residual_history") is None and sconv.get("residual_history"):
        res["convergence"]["residual_history"] = sconv["residual_history"]
    for k, v in (sconv.get("details") or {}).items():
        res["convergence"].setdefault("details", {}).setdefault(k, v)
    if sub.get("fields") and not res.get("fields"):
        res["fields"] = sub["fields"]
    # reports from static reader (e.g. STAR-CCM+ report definitions)
    if sub.get("reports"):
        res["reports"] = sub["reports"]
        if not res["forces"].get("reports"):
            res["forces"]["reports"] = sub["reports"]
    if sub.get("forces", {}).get("values") and not res["forces"].get("values"):
        res["forces"]["values"] = sub["forces"]["values"]
        res["forces"]["source"] = f"{rel} (static report values)"
    for comp in sub.get("companion_files") or []:
        if comp and all(c.get("path") != comp.get("path") for c in res.get("companion_files") or []):
            res.setdefault("companion_files", []).append(comp)
    # bring missing reasons from the embedded read for fields still missing on the merged result
    for mf in sub.get("missing_fields") or []:
        field = mf.get("field")
        if not field or field == "*":
            continue
        if field == "boundaries[].type":
            # recorded boundary types from run docs may have filled every static null
            if res.get("boundaries") and all(b.get("type") for b in res["boundaries"]):
                continue
        if field in ("physics", "materials", "reference_values", "solver_settings.discretization",
                     "solver_settings.under_relaxation", "solver_settings.residual_criteria",
                     "zones.region"):
            if not _value_filled(_get_path(res, field)):
                _add_missing(res, f"embedded_case.{field}", mf.get("reason", ""))
            continue
        cur = _get_path(res, field)
        if cur == "__MISSING__" or not _value_filled(cur):
            _add_missing(res, field, mf.get("reason", ""))
    for lim in sub.get("limitations") or []:
        if lim not in _GENERIC_LIMITATIONS:
            _add_limitation(res, lim)
    if sub.get("warnings"):
        for w in sub["warnings"]:
            _add_warning(res, f"{rel}: {w}")


# ---------------------------------------------------------------------------
# In-process orchestrator
# ---------------------------------------------------------------------------

def _inspect_in_process(
    path: str | os.PathLike[str],
    *,
    app: bool = False,
    app_engine: str = "auto",
    companion: Optional[Sequence[str | os.PathLike[str]]] = None,
    data_file: Optional[str | os.PathLike[str]] = None,
    compute_bounds: bool = True,
    requested_path: Optional[str] = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Static inspection body (no parent timeout wrapper).

    Normally called by the worker subprocess; exposed for embedding/tests.
    The caller is responsible for a wall-clock bound when calling directly.
    """
    del max_bytes  # reserved for future size caps; fixed bounds are used now
    t0 = time.perf_counter()
    req = os.path.abspath(os.fspath(requested_path or path))
    res = _empty_result(req)
    prov = res["provenance"]
    prov["requested_path"] = req
    prov["access_mode"] = "static-readonly"
    resolved = None
    hb = None
    try:
        resolved, kind, resolution = resolve_input_path(path)
        res["requested_path"] = req
        res["source_path"] = str(resolved)
        res["input_kind"] = kind
        if resolution:
            prov["resolution"] = resolution
        res["file_extension"] = resolved.name if resolved.is_file() else None
        hb = hash_path(resolved)
        _apply_hash_before(res, hb)
        fi = detect_format(resolved)
        if resolved.is_file():
            res["source_format"] = fi.get("source_format")
            res["detected_by"] = fi.get("detected_by")
            if fi.get("solver"):
                res["solver"] = fi.get("solver")
        _add_step(res, "resolve_input", True, {"resolved": str(resolved), "kind": kind})
        _add_step(res, "hash_before", True, {"sha256": hb.get("sha256"), "scope": hb.get("scope")})
        companions = [Path(os.path.abspath(os.fspath(p))) for p in (companion or [])]
        if resolved.is_dir():
            _inspect_run_dir(resolved, res, companion=companions, data_file=data_file,
                             compute_bounds=compute_bounds)
        else:
            _inspect_single_file(resolved, res, fmt_info=fi,
                                 data_file=Path(os.path.abspath(os.fspath(data_file))) if data_file else None,
                                 companions=companions, compute_bounds=compute_bounds)
        if app and resolved.is_file():
            _apply_live_readback(resolved, res, fi, app_engine=app_engine, deadline=t0 + timeout_s,
                                 timeout_s=timeout_s)
        elif app and resolved.is_dir():
            _add_warning(res, "--app 只对单文件生效；run 目录走纯文件读取与目录内主文件的静态解析")
    except CaseInspectError as exc:
        _set_error(res, exc)
        _add_step(res, exc.stage or "inspect", False, f"{exc.code}: {exc.message}")
        if not res["missing_fields"]:
            _add_missing(res, "*", f"读取失败（{exc.code}）：{exc.message}")
    except Exception as exc:  # noqa: BLE001
        err = _exc_to_error(exc, "inspect")
        _set_error(res, err)
        _add_step(res, err.stage or "inspect", False, f"{err.code}: {err.message}")
        if not res["missing_fields"]:
            _add_missing(res, "*", f"读取失败（{err.code}）：{err.message}")
    # ---- post hash verification (always, even after an error above)
    if resolved is not None and hb is not None:
        try:
            ha = hash_path(resolved)
            _apply_hash_after(res, ha, hb)
            _add_step(res, "hash_after", True, {"sha256": ha.get("sha256"),
                                                "unchanged": res["hash_unchanged"]})
            if not res["hash_unchanged"] and res.get("error") is None:
                _set_error(res, CaseInspectError(
                    "source_changed_during_read",
                    "源文件/读取集合的 SHA-256 在读取前后发生变化；可能有外部进程同时修改（本工具只读打开）",
                    kind="source_changed", stage="hash_after"))
                _add_warning(res, "哈希前后不一致：源文件在检查期间被外部修改。")
            prov["worker_hash_before"] = hb.get("sha256")
            prov["worker_hash_after"] = ha.get("sha256")
        except Exception as exc:  # noqa: BLE001
            err = _exc_to_error(exc, "hash_after")
            if res.get("error") is None:
                _set_error(res, err)
            _add_step(res, "hash_after", False, f"{err.code}: {err.message}")
    comps = res.get("companion_files") or []
    if comps:
        res["companions_unchanged"] = all(c.get("hash_unchanged") is not False for c in comps)
        if res["companions_unchanged"] is False and res.get("error") is None:
            _set_error(res, CaseInspectError(
                "companion_changed_during_read", "配套文件在读取前后哈希不一致",
                kind="source_changed", stage="hash_after"))
    return _finalize(res, t0)


def _apply_live_readback(path: Path, res: Dict[str, Any], fmt_info: Dict[str, Any], *,
                         app_engine: str, deadline: float, timeout_s: float) -> None:
    """Opt-in live read-only reopen. Only reached with ``--app``."""
    fmt = res.get("source_format") or fmt_info.get("source_format")
    engine = (app_engine or "auto").lower()
    if fmt == "starccm_sim":
        engine = "starccm" if engine in ("auto", "starccm") else engine
    elif fmt in _FLUENT_FORMATS:
        engine = "fluent" if engine in ("auto", "fluent") else engine
    elif fmt in ("geometry_stl", "geometry_step", "geometry_scdocx"):
        _add_warning(res, "--app 对几何文件未启用实时应用读取；本轮只有静态几何信息（STL/STEP/scdocx）")
        return
    else:
        _add_warning(res, f"--app 不支持该格式（{fmt}）；仅返回静态结果")
        return
    remaining = max(5.0, deadline - time.perf_counter())
    try:
        if engine == "starccm":
            _live_starccm_readback(path, res, timeout_s=remaining)
        elif engine == "fluent":
            data_path = None
            for comp in res.get("companion_files") or []:
                cp = comp.get("path")
                if comp.get("role") == "fluent_data" and cp and Path(cp).is_file():
                    data_path = Path(cp)
                    break
            _live_fluent_readback(path, res, data_path=data_path, timeout_s=remaining)
        else:
            raise CaseInspectError("app_engine_mismatch",
                                   f"--app-engine={app_engine} 与检测到的格式 {fmt} 不匹配",
                                   kind="bad_input", stage="app")
    except CaseInspectError as exc:
        _set_error(res, exc)
        _add_step(res, "app_readback", False, f"{exc.code}: {exc.message}")
        _add_warning(res, f"实时只读重开失败：{exc.code}: {exc.message}；已保留静态读取结果")
    except Exception as exc:  # noqa: BLE001
        err = _exc_to_error(exc, "app_readback")
        if err.kind == "read_error":
            err = CaseInspectError("app_failed", f"实时只读重开失败：{type(exc).__name__}: {exc}",
                                   kind="app_failed", stage="app_readback")
        _set_error(res, err)
        _add_step(res, "app_readback", False, f"{err.code}: {err.message}")
        _add_warning(res, f"实时只读重开失败：{err.code}: {err.message}；已保留静态读取结果")


def inspect_case(
    path: str | os.PathLike[str],
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    app: bool = False,
    app_engine: str = "auto",
    companion: Optional[Sequence[str | os.PathLike[str]]] = None,
    data_file: Optional[str | os.PathLike[str]] = None,
    compute_bounds: bool = True,
    in_process: bool = False,
    env: Optional[Dict[str, str]] = None,
    _worker_cmd: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Inspect one case/geometry file or project run directory (read-only).

    Static mode (default) runs in a killable worker subprocess with a wall
    clock timeout.  It never launches Fluent/STAR-CCM+ and never writes to
    source files.  ``app=True`` explicitly opts into a live read-only reopen
    (licence required, never saves, never iterates).
    """
    requested = os.path.abspath(os.fspath(path))
    try:
        timeout_val = float(timeout_s)
    except (TypeError, ValueError):
        timeout_val = -1.0
    if not (MIN_TIMEOUT_S <= timeout_val <= MAX_TIMEOUT_S):
        res = _empty_result(requested)
        _error_result(res, CaseInspectError(
            "bad_timeout", f"timeout_s 必须在 [{MIN_TIMEOUT_S}, {MAX_TIMEOUT_S}] 秒内，收到 {timeout_s!r}",
            kind="bad_input", stage="args"))
        return _finalize(res, time.perf_counter())
    if in_process:
        return _inspect_in_process(
            path, app=app, app_engine=app_engine, companion=companion, data_file=data_file,
            compute_bounds=compute_bounds, requested_path=requested, timeout_s=timeout_val)
    t0 = time.perf_counter()
    res = _empty_result(requested)
    try:
        resolved, kind, resolution = resolve_input_path(path)
    except CaseInspectError as exc:
        _error_result(res, exc)
        return _finalize(res, t0)
    except Exception as exc:  # noqa: BLE001
        _error_result(res, _exc_to_error(exc, "resolve_input"))
        return _finalize(res, t0)
    res["requested_path"] = requested
    res["source_path"] = str(resolved)
    res["input_kind"] = kind
    res["file_extension"] = resolved.name if resolved.is_file() else None
    try:
        fi = detect_format(resolved)
        if resolved.is_file():
            res["source_format"] = fi.get("source_format")
            res["detected_by"] = fi.get("detected_by")
            if fi.get("solver"):
                res["solver"] = fi.get("solver")
        else:
            res["source_format"] = "project_run_dir"
    except CaseInspectError as exc:
        _error_result(res, exc)
        return _finalize(res, t0)
    if resolution:
        res["provenance"]["resolution"] = resolution
    try:
        hb = hash_path(resolved)
    except Exception as exc:  # noqa: BLE001
        _error_result(res, _exc_to_error(exc, "hash_before"))
        return _finalize(res, t0)
    _apply_hash_before(res, hb)

    cmd = list(_worker_cmd) if _worker_cmd else [
        sys.executable, "-m", "cfdautopipe.case_inspect", "--_worker",
        "--path", str(resolved), "--requested-path", requested,
        "--timeout-s", str(timeout_val),
    ]
    if _worker_cmd:
        cmd += ["--_worker", "--path", str(resolved), "--requested-path", requested,
                "--timeout-s", str(timeout_val)]
    if app:
        cmd.append("--app")
        cmd += ["--app-engine", str(app_engine or "auto")]
    for cp in companion or []:
        cmd += ["--companion", os.path.abspath(os.fspath(cp))]
    if data_file:
        cmd += ["--data", os.path.abspath(os.fspath(data_file))]
    if not compute_bounds:
        cmd.append("--no-bounds")
    child_env = os.environ.copy()
    child_env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    if env:
        child_env.update({str(k): str(v) for k, v in env.items()})
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = None
    timed_out = False
    out_b = err_b = b""
    kill_report: Dict[str, Any] = {}
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(_REPO), env=child_env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        try:
            out_b, err_b = proc.communicate(timeout=timeout_val)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_report = _kill_process_tree(proc)
            try:
                out_b, err_b = proc.communicate(timeout=8)
            except Exception:  # noqa: BLE001
                out_b = out_b or b""
                err_b = err_b or b""
    except Exception as exc:  # noqa: BLE001
        # failed to even start the worker
        err = _exc_to_error(exc, "worker_start")
        res["source_sha256_before"] = hb.get("sha256")
        try:
            ha = hash_path(resolved)
            _apply_hash_after(res, ha, hb)
        except Exception:  # noqa: BLE001
            pass
        _error_result(res, err)
        res["provenance"]["worker"] = {"started": False, "error": f"{type(exc).__name__}: {exc}"}
        return _finalize(res, t0)

    stdout_text = (out_b or b"").decode("utf-8", "replace")
    stderr_text = (err_b or b"").decode("utf-8", "replace")
    parsed: Optional[Dict[str, Any]] = None
    marker_pos = stdout_text.rfind(_WORKER_MARKER)
    if marker_pos >= 0 and not timed_out:
        payload_text = stdout_text[marker_pos + len(_WORKER_MARKER):]
        # worker writes marker + compact JSON + "\n"; tolerate trailing whitespace
        line = payload_text.splitlines()[0] if payload_text.splitlines() else ""
        try:
            parsed = json.loads(line)
            if not isinstance(parsed, dict) or parsed.get("schema") != SCHEMA:
                parsed = None
        except Exception:  # noqa: BLE001
            parsed = None
    if parsed is not None:
        res = parsed
        res["requested_path"] = requested
        if not res.get("source_path"):
            res["source_path"] = str(resolved)
        if resolution:
            res.setdefault("provenance", {})["resolution"] = resolution
    else:
        # worker timeout or crash: assemble a structured error result from what we know
        _apply_hash_before(res, hb)
        if timed_out:
            err = CaseInspectError(
                "timeout",
                f"只读检查超过 {timeout_val:g}s，已终止 worker 进程树（包含其子进程）；未完成字段不猜测",
                kind="timeout", stage="worker")
            _add_missing(res, "*", f"检查在 {timeout_val:g}s 内未完成，worker 已被终止")
        else:
            rc = proc.returncode if proc is not None else None
            tail = (stderr_text or "").strip().splitlines()[-1:] or [""]
            err = CaseInspectError(
                "worker_failed",
                f"检查 worker 异常结束（exit={rc}）：{tail[0][:400]}",
                kind="app_failed" if rc not in (None, 0) and "permission" in stderr_text.lower() else "read_error",
                stage="worker")
            _add_missing(res, "*", f"worker 异常结束（exit={rc}），没有收到结果 JSON")
        _error_result(res, err)
        res["status"] = "error"
        res["populated_sections"] = []
        if app:
            # --app was requested: a live read-only session may have been
            # started and was killed together with the worker tree.
            res["provenance"]["no_solver_started"] = False
            res["provenance"]["solver_session_started"] = None
            res["provenance"]["solver_iterations_executed"] = False
            res["provenance"]["saved_solver_state"] = False
            if timed_out:
                res["provenance"]["app_timeout_note"] = (
                    "worker was killed on timeout; any live read-only session it started "
                    "was terminated with the worker tree")
    # ---- parent-side end-to-end hash verification
    timed_report = {
        "worker_pid": proc.pid if proc is not None else None,
        "exit_code": proc.returncode if proc is not None else None,
        "timed_out": timed_out,
        "stdout_bytes": len(out_b or b""),
        "stderr_bytes": len(err_b or b""),
        "stderr_tail": (stderr_text or "")[-800:],
    }
    if timed_out:
        timed_report.update(kill_report)
    try:
        ha = hash_path(resolved)
        res["source_sha256_before"] = hb.get("sha256")
        res["source_sha256_after"] = ha.get("sha256")
        res["hash_unchanged"] = bool(hb.get("sha256") == ha.get("sha256"))
        res["hashed_files"] = ha.get("files") or []
        res["source_bytes"] = hb.get("bytes")
        res["hash_scope"] = ha.get("scope")
        prov = res.setdefault("provenance", {})
        prov["hash_scope"] = ha.get("scope")
        prov["hash_algorithm"] = "sha256"
        prov["hash_method"] = (
            "single file content hash" if ha.get("scope") == "single_file"
            else "sha256 of sorted 'name<TAB>sha256<TAB>bytes' manifest over the deterministic run read-set")
        if not res["hash_unchanged"]:
            if res.get("error") is None:
                _set_error(res, CaseInspectError(
                    "source_changed_during_read",
                    "源文件/读取集合的 SHA-256 在检查前后发生变化；可能有外部进程同时修改（本工具只读打开）",
                    kind="source_changed", stage="hash_after"))
                _add_warning(res, "哈希前后不一致：源文件在检查期间被外部修改。")
            if res.get("status") != "error":
                res["status"] = "error"
    except Exception as exc:  # noqa: BLE001
        err2 = _exc_to_error(exc, "hash_after")
        if res.get("error") is None:
            _set_error(res, err2)
        res["status"] = "error"
    prov = res.setdefault("provenance", {})
    prov["worker"] = timed_report
    prov["total_elapsed_s"] = round(time.perf_counter() - t0, 3)
    prov["timeout_s"] = timeout_val
    if timed_out:
        prov["access_mode"] = "static-readonly"
        res.setdefault("populated_sections", [])
        res = _finalize(res, t0 - (prov.get("total_elapsed_s") or 0))
        res["provenance"]["worker"] = timed_report
        res["provenance"]["total_elapsed_s"] = round(time.perf_counter() - t0, 3)
        return res
    if parsed is not None:
        # recompute status/missing after parent hash updates
        if res.get("error"):
            res["status"] = "error"
        else:
            _prune_missing(res)
            res["populated_sections"] = _compute_populated(res)
            res["status"] = "partial" if res.get("missing_fields") else "ok"
    return _jsonable(res)


def _kill_process_tree(proc: subprocess.Popen) -> Dict[str, Any]:
    """Terminate a worker process and all descendants (only our own worker)."""
    info: Dict[str, Any] = {"killed_process_tree": False, "terminated_pids": []}
    if proc is None:
        return info
    if proc.poll() is not None:
        info["killed_process_tree"] = True
        return info
    pids: List[int] = []
    try:
        import psutil
        try:
            root = psutil.Process(proc.pid)
            children = root.children(recursive=True)
        except psutil.Error:
            children = []
        pids = [c.pid for c in children]
        for c in children:
            try:
                c.terminate()
            except psutil.Error:
                pass
        try:
            root.terminate()
        except psutil.Error:
            pass
        gone, alive = psutil.wait_procs(children + [root], timeout=2.0)
        for p in alive:
            try:
                p.kill()
                info["terminated_pids"].append(p.pid)
            except psutil.Error:
                pass
        info["killed_process_tree"] = True
        info["children_seen"] = pids
    except Exception:  # noqa: BLE001 - fall back to taskkill / kill
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=10, check=False,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                info["taskkill_used"] = True
            else:
                proc.kill()
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    try:
        proc.wait(timeout=6)
    except Exception:  # noqa: BLE001
        pass
    info["worker_exit_code_after_kill"] = proc.returncode
    return info


def inspect_case_json(path: str | os.PathLike[str], **kwargs: Any) -> str:
    """Return the inspection result as pretty UTF-8 JSON (may still contain nulls)."""
    return json.dumps(inspect_case(path, **kwargs), ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Live readback (opt-in --app only).  Defined below; never called in static mode.
# ---------------------------------------------------------------------------

def _clean_state(value: Any, *, depth: int = 0) -> Any:
    """Make PyFluent get_state() output JSON-safe without dumping huge blobs."""
    if depth > 6:
        return "..."
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _clean_state(v, depth=depth + 1) for k, v in list(value.items())[:80]}
    if isinstance(value, (list, tuple)):
        return [_clean_state(v, depth=depth + 1) for v in list(value)[:80]]
    if hasattr(value, "item"):
        try:
            return _clean_state(value.item(), depth=depth + 1)
        except Exception:  # noqa: BLE001
            pass
    return repr(value)[:300]


def _live_fluent_readback(path: Path, res: Dict[str, Any], *, data_path: Optional[Path] = None,
                          timeout_s: float) -> None:
    """Opt-in live read-only reopen of a Fluent case/mesh via PyFluent.

    Read-only contract: launches a fresh 1-process solver session, reads the
    case/mesh (+ optional data), reads settings via get_state only, exits
    WITHOUT calling any initialize/iterate/write/save API.  No user journal or
    UDF is executed.  Licence and wall time are required.
    """
    fmt = res.get("source_format")
    if fmt not in ("fluent_case_h5", "fluent_mesh_h5", "fluent_case_legacy") and not (
            fmt == "mesh_generic" and path.name.lower().endswith((".msh", ".msh.gz"))):
        raise CaseInspectError("app_not_supported",
                               f"Fluent live readback 仅支持 case/mesh 文件（当前 {fmt}）；.dat 文件请随 case 一起用 --data 传入",
                               kind="app_unavailable", stage="app_readback")
    if timeout_s < 15:
        raise CaseInspectError("app_timeout_budget", f"剩余时间 {timeout_s:.1f}s 不足以启动 Fluent 只读重开",
                               kind="app_unavailable", stage="app_readback")
    try:
        import ansys.fluent.core as fl
        from cfdautopipe import pyfluent_compat
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError("fluent_pyfluent_unavailable",
                               f"PyFluent/ANSYS Fluent 库不可用：{type(exc).__name__}: {exc}",
                               kind="app_unavailable", stage="app_readback") from exc
    dim = _to_int((res.get("mesh") or {}).get("dimension")) or 3
    t0 = time.perf_counter()
    sess = None
    tmp_root = Path(tempfile.mkdtemp(prefix="cfdautopipe_case_inspect_fluent_"))
    live: Dict[str, Any] = {"engine": "fluent", "dimension": dim, "steps": {}}
    try:
        try:
            sess = pyfluent_compat.launch_fluent(
                fl, root=str(tmp_root), mode="solver", dimension=int(dim), precision="double",
                processor_count=1, start_timeout=max(30.0, min(180.0, timeout_s - 10.0)),
                cleanup_on_exit=True, start_watchdog=False, ui_mode="no_gui",
                start_transcript=False)
        except Exception as exc:  # noqa: BLE001
            raise CaseInspectError("fluent_launch_failed",
                                   f"Fluent 只读启动失败（许可/安装/超时）：{type(exc).__name__}: {str(exc)[:400]}",
                                   kind="app_unavailable", stage="app_readback") from exc
        live["launch_s"] = round(time.perf_counter() - t0, 2)

        def cap(name: str, fn: Any) -> Any:
            try:
                val = _clean_state(fn())
                live["steps"][name] = {"ok": True}
                return val
            except Exception as exc:  # noqa: BLE001
                live["steps"][name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
                return None

        if fmt in ("fluent_mesh_h5", "fluent_mesh_legacy") or (
                fmt == "mesh_generic" and path.name.lower().endswith((".msh", ".msh.gz"))):
            cap("read_mesh", lambda: sess.settings.file.read_mesh(file_name=str(path)))
        else:
            cap("read_case", lambda: sess.tui.file.read_case('"' + path.as_posix() + '"'))
            if data_path is not None and data_path.is_file():
                cap("read_data", lambda: sess.tui.file.read_data('"' + data_path.as_posix() + '"'))
        solver_state = cap("general_solver", lambda: sess.settings.setup.general.solver.get_state())
        viscous_state = cap("models_viscous", lambda: sess.settings.setup.models.viscous.get_state())
        energy_state = cap("models_energy", lambda: sess.settings.setup.models.energy.get_state())
        bc_state = cap("boundary_conditions", lambda: sess.settings.setup.boundary_conditions.get_state())
        ref_state = cap("reference_values", lambda: sess.settings.setup.reference_values.get_state())
        materials_state = None
        try:
            mats = sess.settings.setup.materials
            materials_state = _clean_state(mats.get_state())
        except Exception as exc:  # noqa: BLE001
            live["steps"]["materials"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
        report_vals: Dict[str, float] = {}
        report_names: List[str] = []
        try:
            rd = sess.solution.report_definitions
            state = rd.get_state()
            if isinstance(state, dict):
                names = list(state.keys())
                # only force/coefficient-like report definitions, bounded count
                report_names = [n for n in names if re.search(
                    r"(^|_)(cd|cl|cy|force|drag|lift|moment|coefficient|coeff)", str(n), re.I)][:8]
            if report_names:
                raw = rd.compute(report_defs=report_names)
                live["report_compute_raw"] = repr(raw)[:1200]
                items = [raw] if isinstance(raw, dict) else [x for x in (raw or []) if isinstance(x, dict)]
                for item in items:
                    for rn in report_names:
                        if rn in item:
                            val = item[rn]
                            if isinstance(val, (list, tuple)) and val:
                                val = val[0]
                            fval = _to_float(val)
                            if fval is not None:
                                report_vals[f"{rn}"] = fval
        except Exception as exc:  # noqa: BLE001
            live["steps"]["report_definitions"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
        live["captured"] = {
            "general_solver": solver_state, "models_viscous": viscous_state,
            "models_energy": energy_state,
            "reference_values": ref_state,
            "materials": materials_state,
            # boundary_conditions can be large; keep a compact family→zone-name map only
            "boundary_families": ({k: (list(v.keys()) if isinstance(v, dict) else str(v)[:200])
                                   for k, v in bc_state.items()} if isinstance(bc_state, dict) else None),
        }
        _merge_fluent_live(res, live, solver_state, viscous_state, energy_state,
                           bc_state, ref_state, report_vals, report_names)
        live["readback_ok"] = True
    finally:
        live["elapsed_s"] = round(time.perf_counter() - t0, 2)
        if sess is not None:
            try:
                sess.exit()
                live["exit_called"] = True
            except Exception as exc:  # noqa: BLE001
                live["exit_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        prov = res.setdefault("provenance", {})
        prov["app_readback"] = live
        prov["access_mode"] = "app+static-readonly"
        prov["no_solver_started"] = False
        prov["solver_session_started"] = bool(sess is not None)
        prov["solver_iterations_executed"] = False
        prov["saved_solver_state"] = False
        res["access_mode"] = "app+static-readonly"
        # Fluent may still be releasing transcript/log handles briefly after
        # sess.exit(); retry cleanup so our own temp directory does not linger.
        for _attempt in range(8):
            try:
                shutil.rmtree(tmp_root, ignore_errors=False)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.4)


def _merge_fluent_live(res: Dict[str, Any], live: Dict[str, Any], solver_state: Any,
                       viscous_state: Any, energy_state: Any, bc_state: Any,
                       ref_state: Any, report_vals: Dict[str, float],
                       report_names: Sequence[str]) -> None:
    reads_ok = [k for k, v in (live.get("steps") or {}).items()
                if isinstance(v, dict) and v.get("ok") and k in ("read_case", "read_mesh")]
    if not reads_ok:
        raise CaseInspectError("fluent_read_failed",
                               "Fluent 只读重开没有成功读取 case/mesh；详见 provenance.app_readback.steps",
                               kind="app_failed", stage="app_readback")
    physics = res["physics"]
    if isinstance(solver_state, dict):
        solver = solver_state.get("solver") or solver_state.get("type")
        tm = solver_state.get("time")
        if isinstance(solver, str) and solver:
            physics["solver_type"] = "pressure-based" if "pressure" in solver.lower() else (
                "density-based" if "density" in solver.lower() else solver)
        if isinstance(tm, str) and tm:
            physics["time"] = str(tm).lower()
    if isinstance(viscous_state, dict):
        model = viscous_state.get("model")
        if isinstance(model, str) and model:
            m = model.lower()
            if "laminar" in m:
                physics["turbulence"] = "laminar"
            elif "inviscid" in m:
                physics["turbulence"] = "inviscid"
            elif m == "k-omega" or "k-omega" in m or "kw" in m:
                submodel = str(viscous_state.get("k_omega_model") or "").lower()
                physics["turbulence"] = "sst-k-omega" if "sst" in submodel else "k-omega"
            elif "sst" in m:
                physics["turbulence"] = "sst-k-omega"
            elif "k-epsilon" in m or "ke" == m:
                physics["turbulence"] = "k-epsilon"
            elif "spalart" in m or m == "sa":
                physics["turbulence"] = "spalart-allmaras"
            else:
                physics["turbulence"] = model
            if physics["turbulence"] not in ("laminar", "inviscid"):
                base_models = list(physics.get("models") or [])
                for stale in ("k-omega", "sst-k-omega", "k-epsilon", "spalart-allmaras"):
                    if stale != physics["turbulence"] and stale in base_models:
                        base_models.remove(stale)
                if physics["turbulence"] not in base_models:
                    base_models.append(physics["turbulence"])
                physics["models"] = base_models
    if isinstance(energy_state, dict) and isinstance(energy_state.get("enabled"), bool):
        physics["energy"] = energy_state.get("enabled")
    # canonical model list rebuild
    models = set(physics.get("models") or [])
    if physics.get("solver_type"):
        models.add(physics["solver_type"])
    if physics.get("time"):
        models.add(physics["time"])
    if physics.get("turbulence"):
        models.add(physics["turbulence"])
        if physics["turbulence"] in ("sst-k-omega", "k-omega", "k-epsilon", "spalart-allmaras"):
            models.add("rans")
    if physics.get("energy") is True:
        models.add("energy")
    order = ["pressure-based", "density-based", "steady", "unsteady", "laminar", "inviscid",
             "sst-k-omega", "k-omega", "k-epsilon", "spalart-allmaras", "des", "les",
             "rans", "energy", "axisymmetric", "dual-time"]
    if models:
        physics["models"] = [m for m in order if m in models] + sorted(m for m in models if m not in order)
    # boundaries from PyFluent boundary_conditions state
    if isinstance(bc_state, dict) and bc_state:
        allowed = {b.get("name") for b in (res.get("boundaries") or []) if isinstance(b, dict) and b.get("name")}
        new_bounds = _parse_fluent_bc_state(bc_state, restrict_names=allowed or None)
        if new_bounds:
            res["boundaries"] = _merge_boundaries(new_bounds, res.get("boundaries"))
    # reference values
    if isinstance(ref_state, dict) and ref_state:
        ref = dict(res.get("reference_values") or {})
        mapping = {"area": "area_m2", "length": "length_m", "velocity": "velocity_m_s",
                   "density": "density_kg_m3", "temperature": "temperature_k",
                   "pressure": "pressure_pa", "viscosity": "viscosity_pa_s",
                   "yplus": "yplus", "depth": "depth_m", "gamma": "gamma"}
        for k, v in ref_state.items():
            name = mapping.get(str(k), str(k))
            num = _to_float(v)
            if num is not None:
                ref[name] = num
        ref["source"] = "live readback: setup.reference_values.get_state()"
        res["reference_values"] = ref
    # forces from computed report definitions
    if report_vals:
        vals = dict(res["forces"].get("values") or {})
        for name, val in report_vals.items():
            key = name.strip()
            if key.lower() in ("cd", "drag_coefficient"):
                key = "CD"
            elif key.lower() in ("cl", "lift_coefficient"):
                key = "CL"
            vals[str(key)] = float(val)
        res["forces"]["values"] = vals
        res["forces"]["source"] = ((res["forces"].get("source") or "") + "+live fluent report compute").strip("+")
    res["provenance"].setdefault("app_readback", live)


_FLUENT_BC_PSEUDO_FAMILIES = {"non_reflecting_bc", "perforated_wall", "settings", "interior"}


def _parse_fluent_bc_state(bc_state: Dict[str, Any],
                           restrict_names: Optional[set] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for family, zones in bc_state.items():
        if not isinstance(zones, dict):
            continue
        fam = str(family)
        if fam.lower() in _FLUENT_BC_PSEUDO_FAMILIES:
            continue
        btype = fam.replace("_", "-")
        for name, _state in zones.items():
            if str(name).startswith("_"):
                continue
            if restrict_names is not None and str(name) not in restrict_names:
                continue
            out.append({"name": str(name), "type": btype,
                        "source": "live readback: setup.boundary_conditions"})
    return out


# Fixed-purpose Java template for the opt-in STAR-CCM+ live read-only readback.
# Only three placeholders are substituted (two escaped absolute paths and a
# list of report-name string literals); no user macro code is ever injected.
_STARCCM_LIVE_MACRO_TEMPLATE = r'''import java.io.File;
import java.io.PrintWriter;
import java.util.LinkedHashMap;
import java.util.Map;

import star.base.report.ReportManager;
import star.common.*;
import star.flow.*;
import star.kwturb.*;
import star.material.*;
import star.meshing.*;
import star.metrics.ThreeDimensionalModel;
import star.segregatedflow.SegregatedFlowModel;
import star.turbulence.*;

/**
 * CFDAutoPipe case_inspect read-only readback macro (fixed template, generated
 * into a private temp directory).  Opens the .sim read-only, reads mesh /
 * boundaries / physics / iteration / material / report values, writes a
 * properties file, then kills its own Simulation server.  It performs no
 * initialize, iterate, mesh operation, saveState or user macro execution.
 */
public class CaseInspectReadbackMacro extends StarMacro {
    private static final String SIM_PATH = @SIM_PATH@;
    private static final String OUT_PATH = @OUT_PATH@;
    private static final String[] REPORT_NAMES = @REPORT_NAMES@;

    private static String fmt(double v) {
        return (Double.isNaN(v) || Double.isInfinite(v)) ? "" : Double.toString(v);
    }

    private static void put(Map<String, String> out, String key, String value) {
        out.put(key, value == null ? "" : String.valueOf(value).replace("\r", " ").replace("\n", " "));
    }

    @Override
    public void execute() {
        Simulation sim = null;
        Map<String, String> out = new LinkedHashMap<String, String>();
        try {
            File simFile = new File(SIM_PATH);
            put(out, "sim.exists", String.valueOf(simFile.isFile()));
            put(out, "sim.bytes", String.valueOf(simFile.length()));
            sim = new Simulation(simFile.getCanonicalPath());
            put(out, "sim.name", String.valueOf(sim.getPresentationName()));
            put(out, "sim.version", String.valueOf(sim.getStarVersion()));

            int ri = 0;
            int totalBoundaries = 0;
            try {
                for (Region region : sim.getRegionManager().getRegions()) {
                    put(out, "region." + ri + ".name", String.valueOf(region.getPresentationName()));
                    int bi = 0;
                    for (Boundary b : region.getBoundaryManager().getBoundaries()) {
                        put(out, "boundary." + ri + "." + bi + ".region", String.valueOf(region.getPresentationName()));
                        put(out, "boundary." + ri + "." + bi + ".name", String.valueOf(b.getPresentationName()));
                        put(out, "boundary." + ri + "." + bi + ".type",
                                String.valueOf(b.getBoundaryType().getClass().getSimpleName()));
                        bi++;
                    }
                    put(out, "region." + ri + ".boundaryCount", String.valueOf(bi));
                    totalBoundaries += bi;
                    ri++;
                }
            } catch (Throwable t) {
                put(out, "regions.error", t.getClass().getName() + ": " + t.getMessage());
            }
            put(out, "region.count", String.valueOf(ri));
            put(out, "boundary.count", String.valueOf(totalBoundaries));

            PhysicsContinuum pc = null;
            try {
                for (Continuum c : sim.getContinuumManager().getObjects()) {
                    if (c instanceof PhysicsContinuum) {
                        pc = (PhysicsContinuum) c;
                        put(out, "physics.continuum", String.valueOf(c.getPresentationName()));
                        break;
                    }
                }
                if (pc != null) {
                    ModelManager mm = pc.getModelManager();
                    boolean b3d = mm.hasModel(ThreeDimensionalModel.class) != null;
                    boolean steady = mm.hasModel(SteadyModel.class) != null;
                    boolean gas = mm.hasModel(SingleComponentGasModel.class) != null;
                    boolean seg = mm.hasModel(SegregatedFlowModel.class) != null;
                    boolean cd = mm.hasModel(ConstantDensityModel.class) != null;
                    boolean lam = mm.hasModel(LaminarModel.class) != null;
                    boolean turb = mm.hasModel(TurbulentModel.class) != null;
                    boolean rans = mm.hasModel(RansTurbulenceModel.class) != null;
                    boolean sst = mm.hasModel(SstKwTurbModel.class) != null;
                    boolean yplus = mm.hasModel(KwAllYplusWallTreatment.class) != null;
                    put(out, "physics.3d", String.valueOf(b3d));
                    put(out, "physics.steady", String.valueOf(steady));
                    put(out, "physics.gas", String.valueOf(gas));
                    put(out, "physics.segregated_flow", String.valueOf(seg));
                    put(out, "physics.constant_density", String.valueOf(cd));
                    put(out, "physics.laminar", String.valueOf(lam));
                    put(out, "physics.turbulent", String.valueOf(turb));
                    put(out, "physics.rans", String.valueOf(rans));
                    put(out, "physics.sst_kw", String.valueOf(sst));
                    put(out, "physics.kw_all_yplus_wall_treatment", String.valueOf(yplus));
                    put(out, "physics.gas_present", String.valueOf(gas));
                }
            } catch (Throwable t) {
                put(out, "physics.error", t.getClass().getName() + ": " + t.getMessage());
            }

            try {
                if (pc != null && pc.getModelManager().hasModel(SingleComponentGasModel.class) != null) {
                    SingleComponentGasModel gasModel = pc.getModelManager().getModel(SingleComponentGasModel.class);
                    Gas gas = (Gas) gasModel.getMaterial();
                    put(out, "material.name", String.valueOf(gas.getPresentationName()));
                    ConstantMaterialPropertyMethod dm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                            .getMaterialProperty(ConstantDensityProperty.class).getMethod();
                    ConstantMaterialPropertyMethod vm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                            .getMaterialProperty(DynamicViscosityProperty.class).getMethod();
                    put(out, "material.density_kg_m3", fmt(dm.getQuantity().getValue()));
                    put(out, "material.viscosity_pa_s", fmt(vm.getQuantity().getValue()));
                }
            } catch (Throwable t) {
                put(out, "material.error", t.getClass().getName() + ": " + t.getMessage());
            }

            try {
                FvRepresentation fv = (FvRepresentation) sim.getRepresentationManager().getDefaultFvRepresentation();
                put(out, "mesh.cells", String.valueOf(fv.getCellCount()));
                put(out, "mesh.interior_faces", String.valueOf(fv.getInteriorFaceCount()));
                put(out, "mesh.vertices", String.valueOf(fv.getVertexCount()));
            } catch (Throwable t) {
                put(out, "mesh.error", t.getClass().getName() + ": " + t.getMessage());
            }

            try {
                put(out, "iteration", String.valueOf(sim.getSimulationIterator().getCurrentIteration()));
            } catch (Throwable t) {
                put(out, "iteration.error", t.getClass().getName() + ": " + t.getMessage());
            }

            try {
                ReportManager rm = sim.getReportManager();
                for (int i = 0; i < REPORT_NAMES.length; i++) {
                    String rn = REPORT_NAMES[i];
                    String prefix = "report." + rn;
                    try {
                        Object ro = rm.getReport(rn);
                        if (ro instanceof ForceCoefficientReport) {
                            ForceCoefficientReport cr = (ForceCoefficientReport) ro;
                            Vector3 c = cr.getValue();
                            double mon = cr.getReportMonitorValue();
                            put(out, prefix + ".kind", "force_coefficient");
                            put(out, prefix + ".coeff.x", fmt(c.x));
                            put(out, prefix + ".coeff.y", fmt(c.y));
                            put(out, prefix + ".coeff.z", fmt(c.z));
                            put(out, prefix + ".monitor", fmt(mon));
                        } else if (ro instanceof ForceReport) {
                            Vector3 f = ((ForceReport) ro).getValue();
                            put(out, prefix + ".kind", "force");
                            put(out, prefix + ".force.x", fmt(f.x));
                            put(out, prefix + ".force.y", fmt(f.y));
                            put(out, prefix + ".force.z", fmt(f.z));
                        } else {
                            put(out, prefix + ".kind", ro == null ? "null" : "other");
                        }
                    } catch (Throwable t) {
                        put(out, prefix + ".error", t.getClass().getName() + ": " + t.getMessage());
                    }
                }
            } catch (Throwable t) {
                put(out, "reports.error", t.getClass().getName() + ": " + t.getMessage());
            }
            put(out, "readback_ok", "true");
        } catch (Throwable t) {
            put(out, "error", t.getClass().getName() + ": " + t.getMessage());
        } finally {
            try {
                PrintWriter w = new PrintWriter(OUT_PATH, "UTF-8");
                for (Map.Entry<String, String> e : out.entrySet()) {
                    w.println(e.getKey() + "=" + e.getValue());
                }
                w.close();
            } catch (Throwable t) {
                System.out.println("CFDAUTOPIPE_CASEINSPECT_WRITE_ERROR=" + t.getMessage());
            }
            if (sim != null) {
                try {
                    sim.kill();
                } catch (Throwable t) {
                    System.out.println("CFDAUTOPIPE_CASEINSPECT_KILL_ERROR=" + t.getMessage());
                }
            }
        }
    }
}
'''


def _java_string(value: str) -> str:
    out = ['"']
    for ch in str(value):
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 32 <= code < 127:
            out.append(ch)
        else:
            for i in range(0, len(ch.encode("utf-16-be")) // 2):
                cu = ch.encode("utf-16-be")[i * 2:i * 2 + 2]
                out.append("\\u%04x" % int.from_bytes(cu, "big"))
    out.append('"')
    return "".join(out)


def _live_starccm_readback(path: Path, res: Dict[str, Any], *, timeout_s: float) -> None:
    """Opt-in generic STAR-CCM+ headless read-only readback via a generated macro.

    Reuses the proven Sphere/Cylinder macro pattern but generalises over
    regions, boundaries, physics flags, mesh counts, iteration, material and
    report names discovered statically.  The source .sim is opened read-only
    in a separate batch server in a private temp working directory; nothing is
    saved.  Licence and wall time are required.
    """
    if timeout_s < 15:
        raise CaseInspectError("app_timeout_budget", f"剩余时间 {timeout_s:.1f}s 不足以启动 STAR-CCM+ 只读重开",
                               kind="app_unavailable", stage="app_readback")
    try:
        from cfdautopipe import starccm_sphere as SS
    except Exception as exc:  # noqa: BLE001
        raise CaseInspectError("starccm_adapter_unavailable",
                               f"无法导入 starccm_sphere：{type(exc).__name__}: {exc}",
                               kind="app_unavailable", stage="app_readback") from exc
    home = SS.resolve_starccm_home()
    launcher = (Path(home) / "star" / "bin" / "starccm+.bat") if home else None
    if not home or not launcher or not launcher.is_file():
        raise CaseInspectError("starccm_not_found",
                               "未找到 STAR-CCM+ 可执行文件（star/bin/starccm+.bat）；可设置 CFDAUTOPIPE_STARCCM_HOME 或 STARCCM_HOME",
                               kind="app_unavailable", stage="app_readback")
    report_names = [r.get("name") for r in (res.get("reports") or []) if isinstance(r, dict) and r.get("name")]
    # if the static report scan missed definitions, leave live report reading empty rather than guessing names
    tmpdir = Path(tempfile.mkdtemp(prefix="cfdautopipe_case_inspect_"))
    t0 = time.perf_counter()
    live: Dict[str, Any] = {"engine": "starccm", "report_names_requested": report_names,
                            "macro": "CaseInspectReadbackMacro (fixed template)"}
    try:
        macro_path = tmpdir / "CaseInspectReadbackMacro.java"
        out_path = tmpdir / "case_inspect_readback.properties"
        sim_abs = str(path.resolve())
        template = _STARCCM_LIVE_MACRO_TEMPLATE
        template = template.replace("@SIM_PATH@", _java_string(sim_abs))
        template = template.replace("@OUT_PATH@", _java_string(str(out_path.resolve())))
        template = template.replace("@REPORT_NAMES@",
                                    "new String[]{" + ", ".join(_java_string(n) for n in report_names) + "}")
        macro_path.write_text(template, encoding="ascii")
        env = dict(os.environ)
        env["STARCCM_HOME"] = str(home)
        cmd = ["cmd.exe", "/d", "/c", "call", str(launcher), "-batch", str(macro_path), "-np", "1"]
        budget = max(5.0, min(timeout_s - 2.0, 600.0))
        run = SS._run_bounded(cmd, tmpdir, env, budget, "caseinspect")
        live.update({
            "command": subprocess.list2cmdline(cmd),
            "cwd": str(tmpdir),
            "timeout_s": budget,
            "exit_code": run.get("exit_code"),
            "timed_out": run.get("timed_out"),
            "process_elapsed_s": run.get("elapsed_s"),
            "stdout_bytes": run.get("stdout_bytes"),
            "stderr_bytes": run.get("stderr_bytes"),
        })
        if run.get("timed_out"):
            raise CaseInspectError("app_timeout",
                                   f"STAR-CCM+ 只读重开超过 {budget:g}s，已由作业对象终止",
                                   kind="timeout", stage="app_readback")
        props: Dict[str, str] = {}
        if out_path.is_file():
            for line in out_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line and not line.lstrip().startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    props[k.strip()] = v.strip()
        if not props:
            tail = ""
            try:
                tail = (tmpdir / "caseinspect_stderr.txt").read_text(encoding="utf-8", errors="replace")[-500:]
                if not tail.strip():
                    tail = (tmpdir / "caseinspect_stdout.txt").read_text(encoding="utf-8", errors="replace")[-500:]
            except Exception:  # noqa: BLE001
                pass
            raise CaseInspectError("app_failed",
                                   f"STAR-CCM+ 只读重开未产出结果（exit={run.get('exit_code')}）：{tail.strip()[-300:]}",
                                   kind="app_failed", stage="app_readback")
        live["props_keys"] = len(props)
        if props.get("error"):
            raise CaseInspectError("app_failed", f"STAR-CCM+ 只读宏返回错误：{props['error'][:400]}",
                                   kind="app_failed", stage="app_readback")
        if props.get("readback_ok") == "true":
            live["readback_ok"] = True
        _merge_starccm_live(res, props, live)
    finally:
        live["elapsed_s"] = round(time.perf_counter() - t0, 2)
        prov = res.setdefault("provenance", {})
        prov["app_readback"] = live
        # this point is only reached after the launcher was resolved and the
        # live readback was actually attempted (success or structured failure)
        prov["access_mode"] = "app+static-readonly"
        prov["no_solver_started"] = False
        prov["solver_session_started"] = bool(live.get("exit_code") is not None)
        prov["solver_iterations_executed"] = False
        prov["saved_solver_state"] = False
        res["access_mode"] = "app+static-readonly"
        shutil.rmtree(tmpdir, ignore_errors=True)


_STARCCM_LIVE_PHYS_KEYS = {
    "physics.3d": "3d", "physics.steady": "steady", "physics.gas": "single-component-gas",
    "physics.segregated_flow": "segregated-flow", "physics.constant_density": "constant-density",
    "physics.laminar": "laminar", "physics.turbulent": "turbulent", "physics.rans": "rans",
    "physics.sst_kw": "sst-k-omega", "physics.kw_all_yplus_wall_treatment": "kw-all-yplus-wall-treatment",
}


def _merge_starccm_live(res: Dict[str, Any], props: Dict[str, str], live: Dict[str, Any]) -> None:
    if props.get("readback_ok") != "true":
        raise CaseInspectError("app_failed", "STAR-CCM+ 只读宏未标记 readback_ok=true",
                               kind="app_failed", stage="app_readback")
    mesh = res["mesh"]
    # boundaries & regions
    boundaries: List[Dict[str, Any]] = []
    region_names: List[str] = []
    try:
        nreg = _to_int(props.get("region.count")) or 0
        for ri in range(nreg):
            rn = props.get(f"region.{ri}.name")
            if rn:
                region_names.append(rn)
            nb = _to_int(props.get(f"region.{ri}.boundaryCount")) or 0
            for bi in range(nb):
                nm = props.get(f"boundary.{ri}.{bi}.name")
                bt = props.get(f"boundary.{ri}.{bi}.type") or None
                if nm:
                    boundaries.append({"name": nm, "type": bt, "region": props.get(f"boundary.{ri}.{bi}.region"),
                                       "source": "STAR-CCM+ live readback (Boundary.getBoundaryType)"})
    except Exception:  # noqa: BLE001
        boundaries = []
    if boundaries:
        res["boundaries"] = boundaries
        res["zones"]["boundary"] = [{"name": b["name"], "type": b["type"]} for b in boundaries]
        mesh["boundaries"] = len(boundaries)
        mesh["face_zones"] = len(boundaries)
    if region_names:
        res["zones"]["region"] = [{"name": n, "index": i} for i, n in enumerate(region_names)]
        mesh["regions"] = len(region_names)
        mesh["cell_zones"] = len(region_names)
    for key, target in (("mesh.cells", "cells"), ("mesh.interior_faces", "interior_faces"),
                        ("mesh.vertices", "vertices")):
        val = _to_int(props.get(key))
        if val is not None:
            mesh[target] = val
            if target == "vertices":
                mesh["nodes"] = val
    # physics flags
    flags: Dict[str, bool] = {}
    for key in _STARCCM_LIVE_PHYS_KEYS:
        b = _fluent_bool(props.get(key))
        if b is not None:
            flags[key] = b
    if flags:
        physics = res["physics"]
        labels = set(physics.get("models") or [])
        for key, label in _STARCCM_LIVE_PHYS_KEYS.items():
            if flags.get(key) is True:
                labels.add(label)
        if flags.get("physics.laminar") is True:
            labels.discard("turbulent")
            labels.discard("rans")
        if flags.get("physics.steady") is True:
            labels.add("steady")
        order = ["2d", "3d", "axisymmetric", "steady", "unsteady", "single-component-gas",
                 "multi-component-gas", "single-component-liquid", "segregated-flow",
                 "coupled-flow", "constant-density", "ideal-gas", "effective-viscosity",
                 "turbulent", "rans", "les", "des", "sst-k-omega", "k-omega", "k-epsilon",
                 "spalart-allmaras", "laminar", "kw-all-yplus-wall-treatment",
                 "kw-low-yplus-wall-treatment", "kw-wall-treatment", "energy"]
        physics["models"] = [m for m in order if m in labels] + sorted(m for m in labels if m not in order)
        if flags.get("physics.segregated_flow") is True:
            physics["solver_type"] = "segregated"
        if flags.get("physics.steady") is True:
            physics["time"] = "steady"
        if flags.get("physics.sst_kw") is True:
            physics["turbulence"] = "sst-k-omega"
        elif flags.get("physics.laminar") is True:
            physics["turbulence"] = "laminar"
        elif flags.get("physics.turbulent") is True:
            physics["turbulence"] = physics.get("turbulence") or "turbulent"
        if flags.get("physics.3d") is True:
            mesh["dimension"] = 3
        physics.setdefault("details", {})["live_starccm"] = {
            "flags": flags,
            "continuum": props.get("physics.continuum"),
            "version": props.get("sim.version"),
        }
        if physics.get("models") and "turbulent" in physics["models"] and "rans" in physics["models"] \
                and physics.get("turbulence") not in ("sst-k-omega", "k-omega", "k-epsilon", "spalart-allmaras"):
            physics["turbulence"] = physics["turbulence"] or None
    # material
    mname = props.get("material.name")
    if mname:
        mats = res.get("materials") or []
        target = None
        for m in mats:
            if isinstance(m, dict) and str(m.get("name", "")).lower() == mname.lower():
                target = m
                break
        if target is None:
            target = {"name": mname, "phase": None, "properties": None, "source": "STAR-CCM+ live readback"}
            mats.append(target)
        props_map = dict(target.get("properties") or {}) if isinstance(target.get("properties"), dict) else {}
        dens = _to_float(props.get("material.density_kg_m3"))
        visc = _to_float(props.get("material.viscosity_pa_s"))
        if dens is not None:
            props_map["density_kg_m3"] = dens
        if visc is not None:
            props_map["viscosity_pa_s"] = visc
        if props_map:
            target["properties"] = props_map
            target["properties_source"] = "STAR-CCM+ live readback (ConstantMaterialPropertyMethod)"
        res["materials"] = mats
    # iteration
    it = _to_int(props.get("iteration"))
    if it is not None:
        res["iteration"] = {"current": it, "max": res["iteration"].get("max"),
                            "source": "STAR-CCM+ live readback (SimulationIterator)",
                            "details": res["iteration"].get("details") or {}}
    # reports / forces
    live_reports: List[Dict[str, Any]] = []
    values: Dict[str, float] = dict(res["forces"].get("values") or {})
    for rn in live.get("report_names_requested") or []:
        prefix = f"report.{rn}."
        kind = props.get(prefix + "kind")
        if not kind:
            continue
        if kind == "force":
            fx = _to_float(props.get(prefix + "force.x"))
            fy = _to_float(props.get(prefix + "force.y"))
            fz = _to_float(props.get(prefix + "force.z"))
            live_reports.append({"name": rn, "kind": "force", "class": "star.flow.ForceReport",
                                 "source": "STAR-CCM+ live readback"})
            if fx is not None:
                if rn in ("SphereForce", "CylinderForce") and "Fx" not in values:
                    values.update({"Fx": fx, "Fy": fy, "Fz": fz})
                    values = {k: v for k, v in values.items() if v is not None}
                else:
                    values[f"{rn}.Fx"] = fx
                    if fy is not None:
                        values[f"{rn}.Fy"] = fy
                    if fz is not None:
                        values[f"{rn}.Fz"] = fz
        elif kind == "force_coefficient":
            cx = _to_float(props.get(prefix + "coeff.x"))
            cy = _to_float(props.get(prefix + "coeff.y"))
            cz = _to_float(props.get(prefix + "coeff.z"))
            mon = _to_float(props.get(prefix + "monitor"))
            live_reports.append({"name": rn, "kind": "force_coefficient", "class": "star.flow.ForceCoefficientReport",
                                 "source": "STAR-CCM+ live readback"})
            if cx is not None:
                if rn in ("SphereDragCoefficient", "CylinderDragCoefficient") and "CD" not in values:
                    values["CD"] = cx
                    if cy is not None:
                        values["CL"] = cy
                    if cz is not None:
                        values["Cz"] = cz
                    if mon is not None:
                        values["CD_monitor"] = mon
                else:
                    values[f"{rn}.x"] = cx
                    if cy is not None:
                        values[f"{rn}.y"] = cy
                    if cz is not None:
                        values[f"{rn}.z"] = cz
                    if mon is not None:
                        values[f"{rn}.monitor"] = mon
    if live_reports:
        res["reports"] = live_reports
        res["forces"]["reports"] = live_reports
    if values:
        res["forces"]["values"] = {k: float(v) for k, v in values.items() if _to_float(v) is not None}
        res["forces"]["source"] = "STAR-CCM+ live readback (report compute)"
    # remove missing entries that live readback just resolved
    resolved_prefixes = []
    if res.get("boundaries") and all(b.get("type") for b in res["boundaries"]):
        resolved_prefixes.append("boundaries[].type")
    if res["forces"].get("values"):
        resolved_prefixes.append("forces.values")
    if mname and res.get("materials") and all(isinstance(m, dict) and m.get("properties") for m in res["materials"]):
        resolved_prefixes.append("materials[].properties")
    if resolved_prefixes:
        res["missing_fields"] = [mf for mf in res.get("missing_fields") or []
                                 if not any(str(mf.get("field", "")).startswith(p.split("[")[0] if "[" in p else p)
                                            for p in resolved_prefixes)]
    if it is not None:
        res["missing_fields"] = [mf for mf in res.get("missing_fields") or []
                                 if mf.get("field") not in ("iteration.current",)]



# ---------------------------------------------------------------------------
# Human-readable summary / exit codes / CLI
# ---------------------------------------------------------------------------

def exit_code_for_result(result: Dict[str, Any]) -> int:
    """CLI exit-code mapping for an inspection result."""
    err = result.get("error")
    if not err and result.get("status") in ("ok", "partial"):
        return 0
    code = str((err or {}).get("code") or "")
    kind = str((err or {}).get("kind") or "")
    if kind in ("bad_input", "not_found", "unsupported_format"):
        return 2
    if kind in ("permission_denied", "app_unavailable", "app_failed"):
        return 3
    if code in ("bad_timeout",):
        return 2
    return 1


def _fmt_num(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def format_summary(result: Dict[str, Any]) -> str:
    """Compact Chinese text summary for humans (JSON stays canonical)."""
    lines: List[str] = []
    src = result.get("source_path") or result.get("requested_path") or "?"
    lines.append(f"案例信息（{SCHEMA}）")
    lines.append(f"来源: {src}")
    fmt = result.get("source_format") or "unknown"
    solver = result.get("solver") or "-"
    ver = result.get("version") or "-"
    lines.append(f"格式: {fmt} | solver: {solver} | version: {ver} | 状态: {result.get('status')} | 访问: {result.get('access_mode')}")
    lines.append(f"只读: {result.get('read_only')} | SHA-256 前后一致: {result.get('hash_unchanged')} "
                 f"({str(result.get('source_sha256_before'))[:12]}… → {str(result.get('source_sha256_after'))[:12]}…)")
    mesh = result.get("mesh") or {}
    if any(mesh.get(k) is not None for k in ("cells", "faces", "interior_faces", "nodes", "vertices")):
        lines.append("网格: " + ", ".join(f"{k}={_fmt_num(mesh.get(k))}" for k in
                                          ("cells", "faces", "interior_faces", "nodes", "vertices")
                                          if mesh.get(k) is not None)
                     + (f", dim={mesh.get('dimension')}" if mesh.get("dimension") is not None else "")
                     + (f", 单元区={mesh.get('cell_zones')}" if mesh.get("cell_zones") is not None else "")
                     + (f", 面区={mesh.get('face_zones')}" if mesh.get("face_zones") is not None else "")
                     + (f", 区域={mesh.get('regions')}" if mesh.get("regions") is not None else "")
                     + (f", 边界={mesh.get('boundaries')}" if mesh.get("boundaries") is not None else ""))
    else:
        lines.append("网格: 未读取到网格数量")
    if mesh.get("bounds") or mesh.get("bounds_m"):
        b = mesh.get("bounds_m") or mesh.get("bounds")
        lines.append(f"包围盒: min={b.get('min')} max={b.get('max')}")
    if mesh.get("quality"):
        lines.append(f"网格质量(记录值): {json.dumps(mesh.get('quality'), ensure_ascii=False, default=str)[:240]}")
    bl = result.get("boundaries")
    if isinstance(bl, list):
        lines.append("边界: " + (", ".join(f"{b.get('name')}({b.get('type') or '类型null'})" for b in bl)
                                if bl else "(0 条)"))
    phys = result.get("physics") or {}
    if phys.get("models") is not None:
        lines.append("物理/模型: " + (", ".join(phys.get("models") or []) or "(无)"))
    mats = result.get("materials")
    if isinstance(mats, list):
        names = []
        for m in mats:
            nm = m.get("name") if isinstance(m, dict) else str(m)
            props = m.get("properties") if isinstance(m, dict) else None
            if isinstance(props, dict) and ("density" in props or "density_kg_m3" in props):
                d = props.get("density") or {}
                if isinstance(d, dict) and isinstance(d.get("constant"), (int, float)):
                    nm += f"(constant={d['constant']})"
                if props.get("density_kg_m3") is not None:
                    nm += f"(density={props['density_kg_m3']})"
            names.append(str(nm))
        lines.append("材料: " + (", ".join(names) if names else "(0 个)"))
    ref = result.get("reference_values")
    if isinstance(ref, dict) and ref:
        keep = {k: v for k, v in ref.items() if k != "source" and v is not None}
        lines.append("参考值: " + ", ".join(f"{k}={_fmt_num(v)}" for k, v in list(keep.items())[:12]))
    it = result.get("iteration") or {}
    conv = result.get("convergence") or {}
    lines.append(f"迭代: {_fmt_num(it.get('current'))}"
                 + (f" / max={it.get('max')}" if it.get("max") is not None else "")
                 + f" (来源 {it.get('source')}) | 收敛: {conv.get('converged')} | 停止原因: {conv.get('stop_reason')}")
    if isinstance(conv.get("latest_residuals"), dict) and conv["latest_residuals"]:
        lines.append("最新残差(记录值): " + ", ".join(
            f"{k}={_fmt_num(v)}" for k, v in list(conv["latest_residuals"].items())[:10]))
    forces = result.get("forces") or {}
    if isinstance(forces.get("values"), dict) and forces["values"]:
        lines.append("力/系数: " + ", ".join(f"{k}={_fmt_num(v)}" for k, v in forces["values"].items())
                     + (f" (来源 {forces.get('source')})" if forces.get("source") else ""))
    elif forces.get("reports"):
        lines.append("报告定义: " + ", ".join(f"{r.get('name')}[{r.get('kind')}]" for r in forces["reports"] if isinstance(r, dict)))
    geom = result.get("geometry")
    if isinstance(geom, dict):
        extra = {k: geom.get(k) for k in ("kind", "format", "triangles", "vertices", "unique_vertices", "solid_count",
                                          "solids", "body_count", "units", "length_unit")
                 if geom.get(k) is not None}
        lines.append("几何: " + ", ".join(f"{k}={v}" for k, v in extra.items()))
        if geom.get("bounds"):
            lines.append(f"几何包围盒: {geom.get('bounds')}")
    run = result.get("run")
    if isinstance(run, dict):
        lines.append("运行记录: " + ", ".join(
            f"{k}={run.get(k)}" for k in ("name", "status", "success", "exit_code", "elapsed_s") if run.get(k) is not None))
        if run.get("validation_level"):
            lines.append(f"验证等级(记录值): {run.get('validation_level')}")
    missing = result.get("missing_fields") or []
    if missing:
        lines.append(f"缺失字段 ({len(missing)}):")
        for m in missing[:14]:
            reason = str(m.get("reason") or "")
            lines.append(f"  - {m.get('field')}: {reason[:180]}")
        if len(missing) > 14:
            lines.append(f"  ... 另有 {len(missing) - 14} 项见 --json")
    err = result.get("error")
    if err:
        lines.append(f"错误: {err.get('code')} [{err.get('kind')}] {err.get('message')}")
    prov = result.get("provenance") or {}
    lines.append(f"读取方式: {prov.get('access_mode')} | 启动求解器: {not prov.get('no_solver_started', True) and '是(仅显式 --app)' or '否'} | "
                 f"耗时: {prov.get('total_elapsed_s', prov.get('elapsed_s'))}s")
    lines.append("提示: 静态读取不验证网格质量/收敛性；缺省字段为 null，原因见 missing_fields；--json 为机器可读完整结果。")
    return "\n".join(lines)


def _safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        try:
            sys.stdout.buffer.write((text + "\n").encode(enc, errors="replace"))
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            print(text.encode("ascii", "backslashreplace").decode("ascii"))


def run_cli(args: argparse.Namespace) -> int:
    """Execute the CLI action attached to parsed ``inspect-case`` arguments."""
    try:
        if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - StringIO / captured streams have no reconfigure
        pass
    out_path = getattr(args, "out", None)
    if out_path:
        # never let --out overwrite a source file that is part of the read set
        out_abs = Path(os.path.abspath(str(out_path)))
        try:
            resolved, _, _ = resolve_input_path(args.path)
            protected = {resolved.resolve()} if resolved.is_file() else set()
            if resolved.is_dir():
                protected |= {p.resolve() for p in _collect_run_read_files(resolved)}
            if out_abs in protected:
                _safe_print(f"拒绝写入：--out 指向将要读取的源文件 {out_abs}（只读检查不允许覆盖源文件）")
                return 2
        except Exception:  # noqa: BLE001 - resolution errors are reported by inspect_case
            pass
    result = inspect_case(
        args.path,
        timeout_s=getattr(args, "timeout_s", DEFAULT_TIMEOUT_S),
        app=bool(getattr(args, "app", False)),
        app_engine=getattr(args, "app_engine", "auto"),
        companion=getattr(args, "companion", None) or None,
        data_file=getattr(args, "data_file", None),
        compute_bounds=bool(getattr(args, "compute_bounds", True)),
    )
    if out_path:
        try:
            out_abs = Path(os.path.abspath(str(out_path)))
            out_abs.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(out_abs, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        except Exception as exc:  # noqa: BLE001
            _safe_print(f"写入 --out 失败：{type(exc).__name__}: {exc}")
            return 4
    if getattr(args, "json", False):
        enc = (getattr(sys.stdout, "encoding", "") or "").lower()
        ascii_only = not enc.replace("-", "").replace("_", "").startswith("utf")
        _safe_print(json.dumps(result, ensure_ascii=ascii_only, indent=2))
    else:
        _safe_print(format_summary(result))
        if out_path:
            _safe_print(f"JSON 已写入: {os.path.abspath(str(out_path))}")
    return exit_code_for_result(result)


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cfdautopipe inspect-case",
        description="只读检查 CFD case/几何文件或项目 run 目录（默认静态、不启动求解器；哈希前后校验）")
    parser.add_argument("path", help=".sim/.cas/.cas.h5/.dat.h5/.msh/.msh.h5/.h5/.stl/.step/.scdocx 文件或 run 目录")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    parser.add_argument("--timeout-s", dest="timeout_s", type=float, default=DEFAULT_TIMEOUT_S,
                        help=f"worker 墙钟超时秒数（默认 {DEFAULT_TIMEOUT_S:g}；超时终止 worker 进程树）")
    parser.add_argument("--app", dest="app", action="store_true",
                        help="显式启用只读重开真实应用（需要许可，耗时；不保存/不迭代/不执行用户宏）")
    parser.add_argument("--no-app", dest="app", action="store_false", help="仅静态读取（默认）")
    parser.add_argument("--app-engine", dest="app_engine", choices=["auto", "fluent", "starccm"],
                        default="auto", help="--app 使用的应用（默认 auto）")
    parser.add_argument("--data", dest="data_file", default=None,
                        help="可选的 Fluent 配套 .dat/.dat.h5（默认自动发现同目录同名 data 文件）")
    parser.add_argument("--companion", action="append", default=[],
                        help="可选的配套文件（可重复）；仅做哈希并记录，不会执行")
    parser.add_argument("--out", default=None,
                        help="可选：把 JSON 结果另存到新文件（禁止指向源输入；不修改任何源文件）")
    parser.add_argument("--no-bounds", dest="compute_bounds", action="store_false",
                        help="不计算网格/几何包围盒（大网格更快）")
    parser.set_defaults(func=run_cli, app=False, compute_bounds=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    # hidden worker mode (spawned by inspect_case)
    if "--_worker" in argv_list:
        return _worker_main(argv_list)
    parser = _build_cli_parser()
    args = parser.parse_args(argv_list)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        _safe_print(f"inspect-case 内部错误：{type(exc).__name__}: {exc}")
        return 4


def _worker_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="cfdautopipe.case_inspect --_worker")
    parser.add_argument("--_worker", action="store_true")
    parser.add_argument("--path", required=True)
    parser.add_argument("--requested-path", default=None)
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--app-engine", default="auto")
    parser.add_argument("--companion", action="append", default=[])
    parser.add_argument("--data", default=None)
    parser.add_argument("--no-bounds", dest="compute_bounds", action="store_false")
    parser.set_defaults(compute_bounds=True, app=False)
    args = parser.parse_args(list(argv))
    t0 = time.perf_counter()
    hook = os.environ.get(_TEST_HOOK_ENV, "")
    try:
        if hook.startswith("sleep:"):
            time.sleep(max(0.0, min(600.0, float(hook.split(":", 1)[1]))))
        if hook == "permission_denied":
            raise PermissionError("injected test permission error")
        result = _inspect_in_process(
            args.path, app=bool(args.app), app_engine=args.app_engine,
            companion=args.companion, data_file=args.data,
            compute_bounds=bool(args.compute_bounds),
            requested_path=args.requested_path or args.path, timeout_s=args.timeout_s)
    except CaseInspectError as exc:
        res = _empty_result(args.requested_path or args.path)
        _error_result(res, exc)
        result = _finalize(res, t0)
    except Exception as exc:  # noqa: BLE001
        res = _empty_result(args.requested_path or args.path)
        _error_result(res, _exc_to_error(exc, "worker"))
        result = _finalize(res, t0)
    try:
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        data = (_WORKER_MARKER + payload + "\n").encode("utf-8")
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"worker serialization failed: {type(exc).__name__}: {exc}\n")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
