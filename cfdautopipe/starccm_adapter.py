"""P1 offline skeleton for a Simcenter STAR-CCM+ 2306 adapter.

This module is deliberately independent of the Fluent/PyFluent execution path
and of the optional shared :mod:`cfdautopipe.solver_backend` module (which may
land on a separate branch).  It provides three offline-only pieces:

* read-only detection of a local STAR-CCM+ installation (``STARCCM_HOME``,
  common install roots, top-level or standard ``star/bin`` /
  ``star/lib/win64/.../lib`` executables and a version string taken from
  layout metadata such as ``star/RELEASE_NOTES``).  Detection never executes
  the solver or any subprocess, never reads licence files, and never returns
  absolute paths or licence values.
* a deterministic dry-run plan: inputs, suggested Java macro path/preview,
  output directory, bounded budget and approval requirements.
* a deterministic fake STAR-CCM+ 2306 backend that is explicit opt-in only.
  ``auto`` never resolves to fake; simulated results carry provenance markers.

No real STAR-CCM+ solver call, mesh import, ``.sim`` parser or licence check is
implemented here.  P2 (a real ``drivers/starccm.py``) requires a licensed
STAR-CCM+ 2306 installation and a separate contract test.
"""
from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

SCHEMA_CAPABILITIES = "starccm.capabilities.v1"
SCHEMA_DETECT = "starccm.detect.v1"
SCHEMA_DRY_RUN = "starccm.dry_run.v1"
SCHEMA_FAKE_STATUS = "starccm.fake_status.v1"
SCHEMA_FAKE_RESULT = "starccm.fake_result.v1"
SCHEMA_RUN_RESULT = "starccm.run_result.v1"

SOLVER_NAME = "Simcenter STAR-CCM+"
BASELINE_VERSION = "2306"
SUPPORTED_VERSIONS = (BASELINE_VERSION,)
EXECUTABLE_NAMES = ("starccm+", "starccm+.bat", "starccm+.exe", "starccmw.bat")
ENV_HOME = "STARCCM_HOME"

#: Licence environment variables are only checked for presence.  Values are
#: never copied into a result, logged, or passed to a subprocess.
LICENCE_ENV_NAMES = (
    "CDLMD_LICENSE_FILE",
    "LM_LICENSE_FILE",
    "SIEMENS_LICENSE_FILE",
    "STARCCM_LICENSE_FILE",
)

ENV_STARCCM_BACKEND = "CFDAUTOPIPE_STARCCM_BACKEND"
ENV_STARCCM_FAKE = "CFDAUTOPIPE_STARCCM_FAKE"
ENV_STARCCM_FAKE_SCENARIO = "CFDAUTOPIPE_STARCCM_FAKE_SCENARIO"
ENV_STARCCM_FAKE_SEED = "CFDAUTOPIPE_STARCCM_FAKE_SEED"
ENV_FAKE_SCENARIO_FALLBACK = "CFDAUTOPIPE_FAKE_SCENARIO"
ENV_FAKE_SEED_FALLBACK = "CFDAUTOPIPE_FAKE_SEED"

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_VERSION_SIDECARS = ("version.txt", "VERSION", "version", "starccm.version")
_RELEASE_NOTES_RELPATHS = (
    ("star", "RELEASE_NOTES"),
    ("RELEASE_NOTES",),
)

FAKE_SCENARIOS = ("steady_converge", "steady_diverge")
DEFAULT_FAKE_SCENARIO = "steady_converge"

_BACKEND_ALIASES = {
    "auto": "auto",
    "real": "real",
    "starccm": "real",
    "starccm-real": "real",
    "2306": "real",
    "fake": "fake",
    "mock": "fake",
    "starccm-fake": "fake",
    "simulated": "fake",
}
STARCCM_BACKENDS = ("auto", "real", "fake")


def _env_get(env: Mapping[str, Any], key: str) -> Optional[str]:
    """Case-insensitive env lookup (Windows env keys are case-insensitive)."""
    if key in env:
        value = env[key]
        return None if value is None else str(value)
    lower = key.lower()
    for name, value in env.items():
        if str(name).lower() == lower:
            return None if value is None else str(value)
    return None


# ---------------------------------------------------------------------------
# Capabilities
# ---------------------------------------------------------------------------


def _build_capabilities() -> Dict[str, Any]:
    return {
        "schema": SCHEMA_CAPABILITIES,
        "solver": SOLVER_NAME,
        "baseline_version": BASELINE_VERSION,
        "supported_versions": list(SUPPORTED_VERSIONS),
        "adapter_stage": "P1_offline_skeleton",
        "real_execution": False,
        "real_backend_implemented": False,
        "detection": {
            "supported": True,
            "read_only": True,
            "executes_solver": False,
            "runs_subprocess": False,
            "redacts_paths": True,
            "redacts_licence_values": True,
            "statuses": [
                "not_installed",
                "licence_unavailable",
                "out_of_baseline",
                "detected",
            ],
        },
        "dry_run": {
            "supported": True,
            "executes_solver": False,
            "writes_files": False,
            "includes_suggested_java_macro": True,
            "macro_generated": False,
            "macro_api_validated": False,
            "requires_explicit_approval_for_real_run": True,
        },
        "fake_backend": {
            "supported": True,
            "explicit_opt_in": True,
            "auto_selectable": False,
            "simulated": True,
            "deterministic": True,
            "executes_solver": False,
            "provenance_marker": True,
            "scenarios": list(FAKE_SCENARIOS),
        },
        "macro_generation": False,
        "sim_file_parsing": False,
        "out_of_baseline_versions": "unsupported; require separate verification",
        "limitations": [
            "Offline skeleton only: no STAR-CCM+ solver or real Java macro API call is implemented.",
            "Read-only detection does not execute starccm+ and cannot confirm licence availability.",
            "Real STAR-CCM+ 2306 contract tests require a licensed installation and explicit approval.",
        ],
    }


#: Public, read-only capability declaration for the 2306 baseline.
STARCCM_2306_CAPABILITIES = _build_capabilities()


def capabilities() -> Dict[str, Any]:
    """Return a defensive copy of the STAR-CCM+ 2306 capability declaration."""
    return copy.deepcopy(STARCCM_2306_CAPABILITIES)


# ---------------------------------------------------------------------------
# Read-only detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _InstallCandidate:
    """Internal candidate; paths are intentionally never exported."""

    install_dir: Path
    executable: Path
    source: str
    version: Optional[str]
    version_source: str


def _infer_version(text: Any) -> Optional[str]:
    """Extract a STAR-CCM+ style release string (e.g. ``2306``) from text."""
    if text is None:
        return None
    value = str(text)
    # Dotted form: 23.06, 23.060, 24.04
    m = re.search(r"(?<!\d)(2[0-9])\.0?([1-9]|1[0-2])(?:\.\d+)*(?!\d)", value)
    if m:
        return f"{m.group(1)}{int(m.group(2)):02d}"
    # Compact YYMM form: 2306, 2404, 2210
    m = re.search(r"(?<!\d)(2[0-9])(0[1-9]|1[0-2])(?:\.\d+)*(?!\d)", value)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    return None


def _release_notes_version(text: Any) -> Optional[str]:
    """Read the explicit presentation version from STAR-CCM+ RELEASE_NOTES.

    Standard installations record both a legacy release number (for example
    ``18.04.008``) and the product baseline (``presentation_version="2306"``).
    Only the explicit presentation version is trusted here so the legacy
    number is not misreported as a 1804 baseline.
    """
    if text is None:
        return None
    value = str(text)
    m = re.search(
        r"(?im)^\s*presentation_version\s*=\s*[\"']?([0-9]{4})(?![0-9])",
        value,
    )
    if m:
        return _infer_version(m.group(1))
    return None


def _common_install_bases(env: Mapping[str, Any]) -> List[Path]:
    bases: List[Path] = []
    for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        raw = _env_get(env, key)
        if raw:
            bases.append(Path(raw))
    if os.name == "nt":
        for drive in ("C", "D", "E"):
            bases.append(Path(f"{drive}:\\Program Files"))
        bases.append(Path("C:\\Program Files (x86)"))
    else:
        bases.extend([Path("/opt"), Path("/usr/local")])
    seen = set()
    out: List[Path] = []
    for base in bases:
        key = os.path.normcase(str(base))
        if key not in seen:
            seen.add(key)
            out.append(base)
    return out


def _candidate_roots(env: Mapping[str, Any]) -> List[Tuple[Path, str]]:
    """Return ``(root, source)`` candidates; existence is checked by caller."""
    roots: List[Tuple[Path, str]] = []
    home = _env_get(env, ENV_HOME)
    if home and home.strip():
        roots.append((Path(home.strip()).expanduser(), "env"))
    for base in _common_install_bases(env):
        for vendor in ("Siemens", "CD-adapco"):
            roots.append((base / vendor, "scan"))
    seen = set()
    unique: List[Tuple[Path, str]] = []
    for path, source in roots:
        key = (os.path.normcase(str(path)), source)
        if key not in seen:
            seen.add(key)
            unique.append((path, source))
    return unique


def _executable_search_paths(directory: Path) -> Iterable[Path]:
    """Yield standard STAR-CCM+ launcher locations below ``directory``."""
    if os.name == "nt":
        names = ("starccm+.bat", "starccmw.bat", "starccm+.exe", "starccm+")
    else:
        names = EXECUTABLE_NAMES
    search_dirs = (directory, directory / "bin", directory / "star" / "bin")
    for sub in search_dirs:
        for name in names:
            yield sub / name
    win64 = directory / "star" / "lib" / "win64"
    try:
        env_dirs = sorted(os.listdir(win64)) if win64.is_dir() else []
    except OSError:
        env_dirs = []
    lib_dirs = [win64 / name / "lib" for name in env_dirs]
    lib_dirs.append(win64 / "lib")
    for lib_dir in lib_dirs:
        for name in ("starccm+.exe", "starccmw.bat"):
            yield lib_dir / name


def _find_executable_in_dir(directory: Path) -> Optional[Path]:
    try:
        if not directory.is_dir():
            return None
    except OSError:
        return None
    for candidate in _executable_search_paths(directory):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _install_root_from_executable(executable: Path) -> Optional[Path]:
    """Map a standard launcher path back to the STAR-CCM+ install root."""
    parent = executable.parent
    if parent.name.lower() == "bin" and parent.parent.name.lower() == "star":
        return parent.parent.parent
    # star/lib/win64/<environment>/lib/starccm+.exe
    try:
        names = [p.name.lower() for p in executable.parents[:6]]
    except OSError:
        names = []
    if (
        len(names) >= 6
        and names[0] == "lib"
        and names[2] == "win64"
        and names[3] == "lib"
        and names[4] == "star"
    ):
        return executable.parents[5]
    return None


def _list_starccm_children(directory: Path) -> List[Path]:
    """List direct child directories that look like STAR-CCM+ installs."""
    try:
        if not directory.is_dir():
            return []
        names = os.listdir(directory)
    except OSError:
        return []
    children = []
    for name in sorted(names):
        if "star-ccm" not in name.lower():
            continue
        child = directory / name
        try:
            if child.is_dir():
                children.append(child)
        except OSError:
            continue
    return children


def _version_for_candidate(install_dir: Path, executable: Path) -> Tuple[Optional[str], str]:
    search_dirs = [install_dir]
    if executable.parent.name.lower() == "bin":
        search_dirs.append(executable.parent)
    if not any(os.path.normcase(str(d)) == os.path.normcase(str(install_dir / "star"))
               for d in search_dirs):
        search_dirs.append(install_dir / "star")
    for directory in search_dirs:
        for name in _VERSION_SIDECARS:
            sidecar = directory / name
            try:
                if not sidecar.is_file() or sidecar.stat().st_size > 65536:
                    continue
                text = sidecar.read_text(encoding="utf-8", errors="replace")[:512]
            except OSError:
                continue
            version = _infer_version(text)
            if version:
                return version, "sidecar"
    for install_root in (install_dir, executable.parent):
        for relpath in _RELEASE_NOTES_RELPATHS:
            notes = install_root.joinpath(*relpath)
            try:
                if not notes.is_file() or notes.stat().st_size > 65536:
                    continue
                text = notes.read_text(encoding="utf-8", errors="replace")[:4096]
            except OSError:
                continue
            version = _release_notes_version(text)
            if version:
                return version, "release_notes"
    labels = [install_dir.name]
    if install_dir.name.lower() == "bin":
        labels.append(install_dir.parent.name)
    if install_dir.name.lower() == "star":
        labels.extend((install_dir.parent.name,))
    labels.append(executable.name)
    for label in labels:
        version = _infer_version(label)
        if version:
            if label == executable.name:
                return version, "executable"
            return version, "install_dir_name"
    return None, "unknown"


def _which(which_func: Callable[..., Optional[str]], name: str,
           path_var: Optional[str]) -> Optional[str]:
    try:
        return which_func(name, path=path_var or "")
    except TypeError:
        return which_func(name)


def _collect_installs(
    env: Mapping[str, Any],
    roots: Iterable[Any],
    which_func: Callable[..., Optional[str]],
) -> List[_InstallCandidate]:
    raw: List[Tuple[Path, Path, str]] = []
    seen_exe = set()

    def add(install_dir: Path, executable: Path, source: str) -> None:
        try:
            key = os.path.normcase(str(executable.resolve()))
        except OSError:
            key = os.path.normcase(str(executable))
        if key in seen_exe:
            return
        seen_exe.add(key)
        normalized = _install_root_from_executable(executable)
        if normalized is not None:
            install_dir = normalized
        raw.append((install_dir, executable, source))

    for item in roots:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            root, source = item[0], str(item[1])
        else:
            root, source = item, "scan"
        path = Path(root).expanduser()
        try:
            if path.is_file():
                if path.name.lower() in EXECUTABLE_NAMES:
                    add(path.parent, path, source)
                continue
        except OSError:
            continue
        executable = _find_executable_in_dir(path)
        if executable is not None:
            add(path, executable, source)
        for child in _list_starccm_children(path):
            child_exe = _find_executable_in_dir(child)
            if child_exe is not None:
                add(child, child_exe, source)

    path_var = _env_get(env, "PATH")
    if path_var:
        path_names = (
            ("starccm+.bat", "starccmw.bat", "starccm+.exe", "starccm+")
            if os.name == "nt" else EXECUTABLE_NAMES
        )
        for name in path_names:
            found = _which(which_func, name, path_var)
            if found:
                exe = Path(found)
                try:
                    if exe.is_file():
                        add(exe.parent, exe, "path")
                except OSError:
                    continue

    installs: List[_InstallCandidate] = []
    for install_dir, executable, source in raw:
        version, version_source = _version_for_candidate(install_dir, executable)
        installs.append(_InstallCandidate(
            install_dir=install_dir, executable=executable, source=source,
            version=version, version_source=version_source))
    source_rank = {"env": 0, "path": 1, "scan": 2}
    installs.sort(key=lambda c: (
        0 if c.version == BASELINE_VERSION else 1,
        source_rank.get(c.source, 9),
        0 if c.version else 1,
    ))
    return installs


def _licence_state(env: Mapping[str, Any]) -> Dict[str, Any]:
    configured = any(bool((_env_get(env, name) or "").strip())
                     for name in LICENCE_ENV_NAMES)
    return {
        "status": "configured_unverified" if configured else "not_configured",
        "env_configured": configured,
        "checked_by": "environment_presence_only",
        "verified": False,
        "solver_licence_checked_out": False,
        "key_reported": False,
    }


def _executable_kind(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".bat"):
        return "batch_wrapper"
    if lower.endswith(".exe"):
        return "windows_executable"
    return "launcher"


def detect_starccm(
    *,
    env: Optional[Mapping[str, Any]] = None,
    candidate_roots: Optional[Iterable[Any]] = None,
    which_func: Optional[Callable[..., Optional[str]]] = None,
) -> Dict[str, Any]:
    """Read-only STAR-CCM+ detection.

    Never launches the solver, never runs any subprocess, never reads licence
    files.  The returned mapping contains no install paths, no executable
    paths and no environment values.  Possible ``status`` values are
    ``not_installed``, ``licence_unavailable``, ``out_of_baseline`` and
    ``detected``.  ``detected`` still means "not verified for real execution":
    the P1 adapter never launches a solver and licence availability is only
    inferred from environment presence.
    """
    env_map: Mapping[str, Any] = os.environ if env is None else env
    roots = _candidate_roots(env_map) if candidate_roots is None else list(candidate_roots)
    which_fn = shutil.which if which_func is None else which_func
    installs = _collect_installs(env_map, roots, which_fn)
    licence = _licence_state(env_map)

    if not installs:
        return {
            "schema": SCHEMA_DETECT,
            "solver": SOLVER_NAME,
            "baseline_version": BASELINE_VERSION,
            "status": "not_installed",
            "installed": False,
            "version": None,
            "version_known": False,
            "version_source": "none",
            "baseline_match": False,
            "executable": {"found": False, "name": None, "kind": None},
            "source": "none",
            "candidate_count": 0,
            "licence": licence,
            "read_only": True,
            "solver_started": False,
            "real_execution_ready": False,
            "notes": [
                "No STAR-CCM+ executable found via STARCCM_HOME, PATH or common install directories.",
                "No solver or subprocess was launched; paths and licence values are not reported.",
            ],
        }

    chosen = installs[0]
    baseline_match = chosen.version == BASELINE_VERSION
    if not baseline_match:
        status = "out_of_baseline"
        notes = [
            f"Detected STAR-CCM+ version {chosen.version or 'unknown'} is outside the {BASELINE_VERSION} baseline.",
            "Out-of-baseline versions require separate verification; real execution is not supported in P1.",
        ]
    elif not licence["env_configured"]:
        status = "licence_unavailable"
        notes = [
            "STAR-CCM+ 2306 executable metadata found, but no licence environment configuration was observed.",
            "Licence availability was not verified; no solver was launched.",
        ]
    else:
        status = "detected"
        notes = [
            "STAR-CCM+ 2306 executable metadata and a licence environment setting were found.",
            "Licence availability is unverified and real execution is not implemented in the P1 offline skeleton.",
        ]
    executable_name = chosen.executable.name
    return {
        "schema": SCHEMA_DETECT,
        "solver": SOLVER_NAME,
        "baseline_version": BASELINE_VERSION,
        "status": status,
        "installed": True,
        "version": chosen.version,
        "version_known": chosen.version is not None,
        "version_source": chosen.version_source,
        "baseline_match": baseline_match,
        "executable": {
            "found": True,
            "name": executable_name,
            "kind": _executable_kind(executable_name),
        },
        "source": chosen.source,
        "candidate_count": len(installs),
        "licence": licence,
        "read_only": True,
        "solver_started": False,
        "real_execution_ready": False,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Dry-run plan
# ---------------------------------------------------------------------------


def _cfg_get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def build_dry_run_plan(
    cfg: Any = None,
    *,
    yaml_path: Optional[str] = None,
    output_dir: Optional[str] = None,
    case_file: Optional[str] = None,
    name: Optional[str] = None,
    max_iterations: Optional[int] = None,
    wall_time_s: Optional[float] = None,
    max_cores: Optional[int] = None,
) -> Dict[str, Any]:
    """Build a deterministic STAR-CCM+ 2306 dry-run plan without writing files.

    ``cfg`` may be a ``SimulationConfig``-like object or a mapping.  Nothing is
    created on disk and no solver/macro is executed.  The suggested Java macro
    is a comment-only preview explicitly marked as not generated and not
    validated against the STAR-CCM+ 2306 Java API.
    """
    case_name = str(name or _cfg_get(cfg, "name") or "starccm_case")
    out_dir_value = output_dir or _cfg_get(cfg, "output_dir") or f"output/{case_name}_starccm"
    out_dir = Path(str(out_dir_value))
    case_path = case_file or _cfg_get(cfg, "case_file")
    if not case_path and cfg is None:
        case_path = None

    solve = _cfg_get(cfg, "solve")
    iterations = _positive_int(
        max_iterations if max_iterations is not None else _cfg_get(solve, "max_iterations"),
        100,
    )
    wall = _positive_float(wall_time_s, 1800.0)
    cores = _positive_int(max_cores, 4)

    inputs: List[Dict[str, Any]] = []
    if yaml_path:
        inputs.append({
            "role": "simulation_plan",
            "path": str(yaml_path),
            "required": False,
            "present": Path(str(yaml_path)).is_file(),
        })
    if case_path:
        inputs.append({
            "role": "case_or_mesh",
            "path": str(case_path),
            "required": True,
            "present": Path(str(case_path)).is_file(),
        })
    else:
        inputs.append({
            "role": "case_or_mesh",
            "path": None,
            "required": True,
            "present": False,
            "note": "Provide a licensed STAR-CCM+ .sim or mesh input before any P2 real execution.",
        })
    geometry = _cfg_get(cfg, "geometry")
    geometry_file = _cfg_get(geometry, "file") if geometry is not None else None
    if geometry_file and str(geometry_file) != str(case_path):
        inputs.append({
            "role": "geometry",
            "path": str(geometry_file),
            "required": False,
            "present": Path(str(geometry_file)).is_file(),
        })

    macro_path = out_dir / f"{case_name}_starccm2306.java"
    macro_preview = [
        "// CFDAutoPipe STAR-CCM+ 2306 Java macro skeleton (P1 dry-run preview only)",
        "// NOT GENERATED, NOT VALIDATED against a real 2306 Java API, DO NOT EXECUTE.",
        f"// case: {case_name}",
        f"// input: {case_path if case_path else '(to be supplied)'}",
        f"// output directory: {out_dir}",
        f"// budget: max_iterations={iterations}, wall_time_s={wall:g}, max_cores={cores}",
        "// TODO(P2): import .sim or mesh through verified STAR-CCM+ 2306 Java API calls.",
        "// TODO(P2): apply physics, boundaries, materials and reference values from a validated YAML.",
        "// TODO(P2): run with monitoring, write results.json, log and provenance hashes.",
        "// TODO(P2): require an approval record and a licensed 2306 installation.",
    ]

    return {
        "schema": SCHEMA_DRY_RUN,
        "status": "planned_dry_run",
        "mode": "dry_run",
        "solver": SOLVER_NAME,
        "solver_version": BASELINE_VERSION,
        "name": case_name,
        "executes_solver": False,
        "simulated": False,
        "writes_files": False,
        "inputs": inputs,
        "macro": {
            "language": "java",
            "suggested_path": str(macro_path),
            "generated": False,
            "executable": False,
            "api_calls_validated": False,
            "preview_lines": macro_preview,
            "note": (
                "Suggested output path and non-executable comment preview only; "
                "STAR-CCM+ 2306 macro generation/validation belongs to P2."
            ),
        },
        "output": {
            "directory": str(out_dir),
            "results_json": str(out_dir / "results.json"),
            "log": str(out_dir / f"{case_name}_starccm2306.log"),
            "provenance_json": str(out_dir / "provenance.json"),
        },
        "budget": {
            "max_iterations": iterations,
            "wall_time_s": wall,
            "max_cores": cores,
            "planning_only": True,
        },
        "approval": {
            "required": True,
            "status": "required_before_real_execution",
            "explicit_user_approval": True,
            "licenced_installation_required": True,
            "contract_test_required": True,
            "note": "P1 dry-run never launches STAR-CCM+; P2 real execution additionally requires licensed 2306 and approval.",
        },
        "constraints": [
            "Offline dry-run only; no solver, Java macro, licence check or .sim parsing is performed.",
            "auto never selects the fake backend; fake execution must be explicitly requested.",
            "Simulated results must carry simulated provenance and must never be reported as real solver results.",
            f"Only STAR-CCM+ {BASELINE_VERSION} is in baseline; other versions require separate verification.",
        ],
    }


# ---------------------------------------------------------------------------
# Fake STAR-CCM+ 2306 backend (explicit opt-in only)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StarCCMBackendSelection:
    """Result of resolving a STAR-CCM+ backend request."""

    name: str
    requested: str = "auto"
    source: str = "default"
    simulated: bool = False
    scenario: Optional[str] = None
    detection_status: Optional[str] = None


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in _TRUTHY


def _scenario_from_env(env: Mapping[str, Any]) -> str:
    raw = (_env_get(env, ENV_STARCCM_FAKE_SCENARIO)
           or _env_get(env, ENV_FAKE_SCENARIO_FALLBACK) or "")
    return raw.strip() or DEFAULT_FAKE_SCENARIO


def _seed_from_env(env: Mapping[str, Any]) -> Optional[int]:
    raw = (_env_get(env, ENV_STARCCM_FAKE_SEED)
           or _env_get(env, ENV_FAKE_SEED_FALLBACK) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def normalize_starccm_backend(value: Any) -> str:
    raw = str(value or "auto").strip().lower()
    canonical = _BACKEND_ALIASES.get(raw)
    if canonical is None:
        raise ValueError(
            f"unknown STAR-CCM+ backend {value!r}; expected one of "
            f"{', '.join(STARCCM_BACKENDS)} (aliases: mock, starccm-fake, starccm, real)")
    return canonical


def resolve_starccm_backend(
    backend: Any = None,
    *,
    env: Optional[Mapping[str, Any]] = None,
) -> StarCCMBackendSelection:
    """Resolve explicit CLI/env selection; ``auto`` never resolves to fake.

    Fake requires an explicit request through the backend argument
    (``fake``/``mock``/``starccm-fake``/``simulated``), or
    ``CFDAUTOPIPE_STARCCM_BACKEND=fake`` or ``CFDAUTOPIPE_STARCCM_FAKE=1``.
    Generic Fluent flags such as ``CFDAUTOPIPE_SOLVER_BACKEND=fake`` do not
    turn STAR-CCM+ ``auto`` into fake.
    """
    env_map = os.environ if env is None else env
    requested_raw = str(backend if backend is not None else "").strip().lower()
    if requested_raw and requested_raw != "auto":
        canonical = normalize_starccm_backend(requested_raw)
        return StarCCMBackendSelection(
            name=canonical, requested=requested_raw, source="cli",
            simulated=canonical == "fake",
            scenario=(_scenario_from_env(env_map) if canonical == "fake" else None))

    env_raw = (_env_get(env_map, ENV_STARCCM_BACKEND) or "").strip().lower()
    if env_raw and env_raw != "auto":
        canonical = normalize_starccm_backend(env_raw)
        return StarCCMBackendSelection(
            name=canonical, requested=env_raw, source="env",
            simulated=canonical == "fake",
            scenario=(_scenario_from_env(env_map) if canonical == "fake" else None))

    if _truthy(_env_get(env_map, ENV_STARCCM_FAKE)):
        return StarCCMBackendSelection(
            name="fake", requested="auto", source="env", simulated=True,
            scenario=_scenario_from_env(env_map))

    return StarCCMBackendSelection(
        name="auto", requested="auto", source="default",
        simulated=False, scenario=None)


def select_starccm_backend(
    backend: Any = None,
    *,
    env: Optional[Mapping[str, Any]] = None,
    detect_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> StarCCMBackendSelection:
    """Resolve a selection for execution-like callers without ever faking auto.

    For ``auto``, detection is consulted.  A detected 2306 installation
    resolves to ``real``; otherwise the explicit detection status
    (``not_installed``/``licence_unavailable``/``out_of_baseline``) is kept.
    Fake is returned only when explicitly selected.
    """
    env_map = os.environ if env is None else env
    resolved = resolve_starccm_backend(backend, env=env_map)
    if resolved.simulated or resolved.name != "auto":
        return resolved
    detector = detect_starccm if detect_fn is None else detect_fn
    detection = detector(env=env_map)
    status = str(detection.get("status") or "not_installed")
    if status == "detected":
        return StarCCMBackendSelection(
            name="real", requested=resolved.requested, source=resolved.source,
            simulated=False, scenario=None, detection_status=status)
    return StarCCMBackendSelection(
        name=status, requested=resolved.requested, source=resolved.source,
        simulated=False, scenario=None, detection_status=status)


def simulated_provenance(scenario: Optional[str] = None) -> Dict[str, Any]:
    """Provenance block fields compatible with the shared fake-backend marker."""
    block: Dict[str, Any] = {
        "backend": "fake",
        "simulated": True,
        "solver": "starccm",
        "solver_version": BASELINE_VERSION,
        "real_solver_invoked": False,
    }
    if scenario:
        block["scenario"] = str(scenario)
    return block


def mark_simulated_result(
    result: Any,
    *,
    scenario: Optional[str] = None,
) -> Any:
    """Attach simulated provenance markers to a result mapping in place."""
    if not isinstance(result, dict):
        return result
    result["simulated"] = True
    result["backend"] = "fake"
    result["solver"] = "starccm"
    result["solver_version"] = BASELINE_VERSION
    result["real_solver_invoked"] = False
    if scenario:
        result["scenario"] = str(scenario)
        result.setdefault("fake_scenario", str(scenario))
    previous = result.get("provenance")
    block = dict(previous) if isinstance(previous, dict) else {}
    block.update(simulated_provenance(scenario))
    result["provenance"] = block
    if result.get("success") and not result.get("status"):
        result["status"] = "simulated"
    return result


def is_simulated_result(result: Any) -> bool:
    """True when a result/snapshot mapping carries the simulated marker."""
    if not isinstance(result, Mapping):
        return False
    if result.get("simulated") is True:
        return True
    provenance = result.get("provenance")
    return isinstance(provenance, Mapping) and provenance.get("simulated") is True


class FakeStarCCM2306Backend:
    """Deterministic simulated STAR-CCM+ 2306 backend; never launches a solver."""

    name = "fake"
    solver = "starccm"
    version = BASELINE_VERSION
    simulated = True
    executes_solver = False

    def __init__(
        self,
        *,
        scenario: Optional[str] = None,
        seed: Optional[int] = None,
    ) -> None:
        selected = scenario or DEFAULT_FAKE_SCENARIO
        if selected not in FAKE_SCENARIOS:
            raise ValueError(
                f"unknown STAR-CCM+ fake scenario {selected!r}; expected one of "
                f"{', '.join(FAKE_SCENARIOS)}")
        self.scenario = selected
        self.seed = int(seed) if seed is not None else 0

    def capabilities(self) -> Dict[str, Any]:
        return capabilities()

    def solve(self, cfg: Any = None) -> Dict[str, Any]:
        case_name = str(_cfg_get(cfg, "name") or "starccm_fake_case")
        solve = _cfg_get(cfg, "solve")
        requested_iterations = _positive_int(
            _cfg_get(solve, "max_iterations"), 100)
        digest = hashlib.sha256(
            f"{self.scenario}|{self.seed}|{case_name}".encode("utf-8")).digest()
        converge = self.scenario == "steady_converge"
        iterations_done = min(requested_iterations, 37 + digest[0] % 11) if converge else requested_iterations
        residual_scale = 1e-3 if converge else 10.0
        residuals = {
            "continuity": round((0.2 + digest[1] / 255.0) * residual_scale, 9),
            "x-momentum": round((0.15 + digest[2] / 255.0) * residual_scale, 9),
            "y-momentum": round((0.15 + digest[3] / 255.0) * residual_scale, 9),
            "z-momentum": round((0.15 + digest[4] / 255.0) * residual_scale, 9),
        }
        result: Dict[str, Any] = {
            "schema": SCHEMA_FAKE_RESULT,
            "name": case_name,
            "solver": "starccm",
            "solver_version": BASELINE_VERSION,
            "backend": "fake",
            "scenario": self.scenario,
            "seed": self.seed,
            "simulated": True,
            "success": bool(converge),
            "status": "simulated" if converge else "simulated_failed",
            "verified": False,
            "executes_solver": False,
            "real_solver_invoked": False,
            "fabricated_for_testing": True,
            "converged": bool(converge),
            "iterations_done": iterations_done,
            "residuals": residuals,
            "CL": round(0.2 + digest[5] / 2550.0, 6) if converge else None,
            "CD": round(0.02 + digest[6] / 25500.0, 6) if converge else None,
            "provenance": simulated_provenance(self.scenario),
            "message": (
                "Simulated STAR-CCM+ 2306 fake-backend result; "
                "no STAR-CCM+ solver, licence or real mesh was used."
            ),
        }
        return mark_simulated_result(result, scenario=self.scenario)


def fake_status(*, env: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Describe the explicit-opt-in fake backend without running anything."""
    return {
        "schema": SCHEMA_FAKE_STATUS,
        "solver": "starccm",
        "solver_version": BASELINE_VERSION,
        "backend": "fake",
        "simulated": True,
        "explicit_opt_in_required": True,
        "auto_selectable": False,
        "deterministic": True,
        "executes_solver": False,
        "real_solver_invoked": False,
        "supported_scenarios": list(FAKE_SCENARIOS),
        "default_scenario": DEFAULT_FAKE_SCENARIO,
        "selection_controls": {
            "backend_argument_aliases": ["fake", "mock", "starccm-fake", "simulated"],
            "env_backend": ENV_STARCCM_BACKEND,
            "env_dev_flag": ENV_STARCCM_FAKE,
        },
        "auto_resolution": "real_if_detected_else_detection_status; never fake",
        "provenance": simulated_provenance(),
    }


def run_starccm(
    cfg: Any = None,
    *,
    backend: Any = None,
    env: Optional[Mapping[str, Any]] = None,
    detect_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Single explicit entrypoint; P1 only supports simulated fake runs.

    No real backend is implemented.  ``auto`` resolves through read-only
    detection and returns an explicit non-simulated failure status; it never
    selects fake and never invokes a solver or subprocess.
    """
    env_map = os.environ if env is None else env
    selection = select_starccm_backend(backend, env=env_map, detect_fn=detect_fn)
    if selection.simulated:
        seed = _seed_from_env(env_map)
        return FakeStarCCM2306Backend(scenario=selection.scenario, seed=seed).solve(cfg)
    if selection.name == "real":
        return {
            "schema": SCHEMA_RUN_RESULT,
            "solver": "starccm",
            "solver_version": BASELINE_VERSION,
            "backend": "starccm",
            "simulated": False,
            "success": False,
            "status": "real_backend_not_implemented",
            "verified": False,
            "executes_solver": False,
            "real_solver_invoked": False,
            "message": (
                "P1 offline skeleton has no real STAR-CCM+ backend. "
                "P2 requires a licensed STAR-CCM+ 2306 installation, "
                "a validated Java macro and explicit approval."
            ),
            "provenance": {
                "backend": "none",
                "simulated": False,
                "real_solver_invoked": False,
                "solver_version": BASELINE_VERSION,
                "requires_real_2306_contract_test": True,
            },
        }
    return {
        "schema": SCHEMA_RUN_RESULT,
        "solver": "starccm",
        "solver_version": BASELINE_VERSION,
        "backend": "none",
        "simulated": False,
        "success": False,
        "status": selection.name,
        "verified": False,
        "executes_solver": False,
        "real_solver_invoked": False,
        "message": {
            "not_installed": "STAR-CCM+ 2306 is not installed or not detectable on this machine.",
            "licence_unavailable": "STAR-CCM+ 2306 licence configuration was not observed; no solver was launched.",
            "out_of_baseline": f"Detected STAR-CCM+ version is outside the {BASELINE_VERSION} baseline.",
        }.get(selection.name, f"STAR-CCM+ backend unavailable: {selection.name}"),
        "provenance": {
            "backend": "none",
            "simulated": False,
            "real_solver_invoked": False,
            "solver_version": BASELINE_VERSION,
        },
    }
