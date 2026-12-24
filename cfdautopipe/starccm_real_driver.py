"""Minimal real STAR-CCM+ 2306 headless P2 *contract* driver.

Scope and limits
----------------
This module is intentionally narrowly scoped.  It provides an explicitly
approved entrypoint that runs one verified minimal Java macro in a real
``starccm+.bat -batch ... -np 1`` process:

* read the real 2306 version through ``star.base.neo.ClientVersion`` and the
  active simulation's ``getStarVersion()`` property;
* obtain the active batch ``Simulation`` (or create a minimal root through
  ``ApplicationManager`` / ``SimulationApplication``);
* query a few basic Simulation objects and save a minimal ``.sim``.

It does **not** import geometry, create a mesh, configure physics, run the
mesher or solver, parse ``.sim`` results, or implement the general
``drivers/starccm.py`` backend.  It does not change
``starccm_adapter.run_starccm()`` defaults and ``auto`` can never select it:
the entrypoint refuses to do anything unless ``approve=True`` and a non-empty
``approval_ref`` are supplied by the caller.

Returned/public result mappings contain no absolute local paths, no licence
values and no raw stdout/stderr text.  Raw logs are written only into the
caller-provided local private output directory and may contain local paths.
Existing output directories or ``.sim`` files are never overwritten.
"""
from __future__ import annotations

import ast
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional

from cfdautopipe import starccm_adapter as _adapter

SCHEMA_CAPABILITIES = "starccm.real_p2_contract.capabilities.v1"
SCHEMA_PLAN = "starccm.real_p2_contract.plan.v1"
SCHEMA_CONTRACT = "starccm.real_p2_contract.v1"
CONTRACT_SCOPE = "minimal_headless_macro_contract_only"
MACRO_CLASS = "P2MinimalContractMacro"
MACRO_FILENAME = "P2MinimalContractMacro.java"
SIM_FILENAME = "minimal_contract_2306.sim"
STDOUT_FILENAME = "contract_stdout.bin"
STDERR_FILENAME = "contract_stderr.bin"
RESULT_FILENAME = "contract_result.json"
MARKER_PREFIX = "CFDAUTOPIPE_P2_"
DEFAULT_TIMEOUT_S = 150.0
MAX_TIMEOUT_S = 600.0

# Verified against Simcenter STAR-CCM+ 2306 (18.04.008-R8) in a real
# single-process headless batch run.  Keep this macro minimal: any change here
# must be re-validated in the licensed 2306 environment.
MINIMAL_CONTRACT_MACRO_JAVA = '''import java.io.File;

import star.base.neo.ClientVersion;
import star.common.Simulation;
import star.common.StarMacro;
import star.coremodule.ApplicationManager;
import star.coremodule.RootProcessObject;
import star.coremodule.SimulationApplication;
import star.coremodule.SimulationProcessObject;

/**
 * CFDAutoPipe STAR-CCM+ 2306 minimal real P2 contract macro.
 *
 * Scope: read the real client/product version, obtain the active batch
 * Simulation (or create a minimal root using the documented 2306 API),
 * query a few basic objects and save a minimal .sim.  No geometry import,
 * meshing, solver iteration, mesh generation or physics is performed.
 */
public class P2MinimalContractMacro extends StarMacro {

    @Override
    public void execute() {
        try {
            System.out.println("CFDAUTOPIPE_P2_BEGIN");
            System.out.println("CFDAUTOPIPE_P2_CLIENT_VERSION=" + ClientVersion.getVersion());
            System.out.println("CFDAUTOPIPE_P2_PRODUCT="
                    + ClientVersion.getInstalledProductVersionPlatform());

            Simulation sim = getActiveSimulation();
            String source;
            if (sim != null) {
                source = "active_simulation";
            } else {
                RootProcessObject root = ApplicationManager.getSingleton()
                        .getApplication(SimulationApplication.APPLICATION_TYPE)
                        .createRoot();
                SimulationProcessObject spo = (SimulationProcessObject) root;
                sim = spo.getSimulation();
                source = "created_root_via_ApplicationManager";
            }
            System.out.println("CFDAUTOPIPE_P2_SIM_SOURCE=" + source);
            if (sim == null) {
                throw new IllegalStateException("no_simulation_object_available");
            }

            System.out.println("CFDAUTOPIPE_P2_SIM_PRESENT=true");
            System.out.println("CFDAUTOPIPE_P2_SIM_NAME=" + sim.getPresentationName());
            System.out.println("CFDAUTOPIPE_P2_SIM_STAR_VERSION=" + sim.getStarVersion());
            System.out.println("CFDAUTOPIPE_P2_SIM_REGIONS="
                    + sim.getRegionManager().getRegions().size());
            System.out.println("CFDAUTOPIPE_P2_UNITS_MANAGER_PRESENT="
                    + (sim.getUnitsManager() != null));

            File out = new File("minimal_contract_2306.sim");
            if (out.exists()) {
                throw new IllegalStateException("refusing_to_overwrite_existing_sim");
            }
            String savePath = out.getAbsolutePath();
            System.out.println("CFDAUTOPIPE_P2_SAVE_TARGET=" + savePath);
            sim.saveState(savePath);
            System.out.println("CFDAUTOPIPE_P2_SAVE_RETURNED=true");
            System.out.println("CFDAUTOPIPE_P2_SAVE_EXISTS=" + out.exists());
            System.out.println("CFDAUTOPIPE_P2_SAVE_BYTES=" + out.length());
            System.out.println("CFDAUTOPIPE_P2_DONE");
        } catch (Throwable t) {
            System.out.println("CFDAUTOPIPE_P2_ERROR=" + t.getClass().getName()
                    + ": " + t.getMessage());
            t.printStackTrace(System.out);
            if (t instanceof RuntimeException) {
                throw (RuntimeException) t;
            }
            throw new RuntimeException("CFDAutoPipe P2 minimal contract macro failed", t);
        }
    }
}
'''


def real_p2_contract_capabilities() -> Dict[str, Any]:
    """Return the narrow capability declaration for this minimal contract."""
    return {
        "schema": SCHEMA_CAPABILITIES,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "stage": "P2_minimal_headless_contract_only",
        "scope": CONTRACT_SCOPE,
        "explicit_approval_required": True,
        "auto_selectable": False,
        "default_behavior_changed": False,
        "read_only_preflight": True,
        "real_process_invoked_only_when_approved": True,
        "geometry_import": False,
        "meshing": False,
        "physics_configuration": False,
        "solver_run": False,
        "results_extraction": False,
        "sim_file_parsing": False,
        "writes_minimal_sim": True,
        "redacts_local_paths_in_result": True,
        "timeout_bounds_seconds": [1.0, MAX_TIMEOUT_S],
        "limits": [
            "Only the minimal headless Simulation/version/save contract is verified.",
            "No mesh, physics, solver iteration, force report or result extraction is implemented.",
            "Contract success is not full P2 completion and is not validation evidence for CFD results.",
            "Requires a licensed STAR-CCM+ 2306 installation and explicit approve=True with approval_ref.",
        ],
    }


def preflight_real_p2_contract(
    *,
    env: Optional[Mapping[str, Any]] = None,
    detect_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Read-only preflight; never spawns a process and never writes files."""
    detector = _adapter.detect_starccm if detect_fn is None else detect_fn
    detection = detector(env=env)
    if not isinstance(detection, Mapping):
        detection = {"status": "unknown"}
    status = str(detection.get("status") or "unknown")
    ready = (
        status == "detected"
        and detection.get("baseline_match") is True
        and detection.get("version") == _adapter.BASELINE_VERSION
    )
    return {
        "schema": SCHEMA_PLAN,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "scope": CONTRACT_SCOPE,
        "status": "ready_for_explicit_approval" if ready else "not_ready",
        "ready_for_explicit_approval": ready,
        "executes_solver": False,
        "spawns_process": False,
        "writes_files": False,
        "detection": dict(detection),
        "approval": {
            "required": True,
            "explicit_approve_argument": True,
            "approval_ref_required": True,
        },
        "outputs_requested_only_when_approved": {
            "fresh_output_directory_required": True,
            "macro_file": MACRO_FILENAME,
            "sim_file": SIM_FILENAME,
            "stdout_log": STDOUT_FILENAME,
            "stderr_log": STDERR_FILENAME,
            "result_json": RESULT_FILENAME,
        },
        "constraints": [
            "Read-only preflight: no process is launched and nothing is written.",
            "auto never selects this entrypoint; the caller must pass approve=True and approval_ref.",
            "No mesh, solver, physics, results extraction or .sim parsing is implemented.",
            "Local paths and licence values are not reported in returned mappings.",
        ],
    }


def _approval_refusal(approval_ref: Any) -> Dict[str, Any]:
    return {
        "schema": SCHEMA_CONTRACT,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "scope": CONTRACT_SCOPE,
        "status": "approval_required",
        "success": False,
        "verified_minimal_contract": False,
        "full_p2_implemented": False,
        "simulated": False,
        "approved": False,
        "executes_solver": False,
        "writes_files": False,
        "process_invoked": False,
        "real_starccm_process_invoked": False,
        "solver_run": False,
        "meshing_run": False,
        "approval": {
            "required": True,
            "approved": False,
            "approval_ref_supplied": bool(
                isinstance(approval_ref, str) and approval_ref.strip()
            ),
        },
        "message": (
            "Explicit approve=True and a non-empty approval_ref are required "
            "before starting the minimal real STAR-CCM+ 2306 contract."
        ),
    }


def _preflight_failure(preflight: Mapping[str, Any], *, approved: bool,
                       approval_ref: str) -> Dict[str, Any]:
    status = str(
        (preflight.get("detection") or {}).get("status") or "unknown"
    )
    return {
        "schema": SCHEMA_CONTRACT,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "scope": CONTRACT_SCOPE,
        "status": f"preflight_{status}",
        "success": False,
        "verified_minimal_contract": False,
        "full_p2_implemented": False,
        "simulated": False,
        "approved": approved,
        "executes_solver": False,
        "writes_files": False,
        "process_invoked": False,
        "real_starccm_process_invoked": False,
        "solver_run": False,
        "meshing_run": False,
        "approval": {
            "required": True,
            "approved": approved,
            "approval_ref": approval_ref,
        },
        "preflight": dict(preflight),
        "message": (
            "Preflight did not confirm a licensed, detected STAR-CCM+ 2306 "
            "installation; no process was started and nothing was written."
        ),
    }


def _failure_result(
    *,
    status: str,
    message: str,
    approved: bool,
    approval_ref: Optional[str],
    detail: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "schema": SCHEMA_CONTRACT,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "scope": CONTRACT_SCOPE,
        "status": status,
        "success": False,
        "verified_minimal_contract": False,
        "full_p2_implemented": False,
        "simulated": False,
        "approved": approved,
        "executes_solver": False,
        "writes_files": False,
        "process_invoked": False,
        "real_starccm_process_invoked": False,
        "solver_run": False,
        "meshing_run": False,
        "approval": {
            "required": True,
            "approved": approved,
            "approval_ref": approval_ref,
        },
        "message": message,
    }
    if detail:
        result["detail"] = dict(detail)
    return result


def _resolve_launcher(
    env_map: Mapping[str, Any], executable: Any
) -> Optional[Path]:
    if os.name == "nt":
        allowed = {"starccm+.bat", "starccm+.exe", "starccmw.bat"}
    else:
        allowed = {"starccm+", "starccm+.bat", "starccm+.exe"}
    if executable is not None:
        candidate = Path(str(executable)).expanduser()
        try:
            if candidate.is_file() and candidate.name.lower() in allowed:
                return candidate
        except OSError:
            return None
        return None
    try:
        roots = _adapter._candidate_roots(env_map)
        installs = _adapter._collect_installs(env_map, roots, shutil.which)
    except Exception:  # noqa: BLE001 - fail closed on resolution errors
        return None
    for install in installs:
        exe = install.executable
        if (
            install.version == _adapter.BASELINE_VERSION
            and exe.name.lower() in allowed
        ):
            try:
                if exe.is_file():
                    return exe
            except OSError:
                continue
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_markers(text: str) -> Dict[str, str]:
    markers: Dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith(MARKER_PREFIX):
            continue
        body = line[len(MARKER_PREFIX):]
        if "=" in body:
            key, value = body.split("=", 1)
            markers[key.strip()] = value.strip()
        elif body.strip():
            markers[body.strip()] = "true"
    return markers


def _parse_star_version(raw: Optional[str]) -> Dict[str, Optional[str]]:
    parsed: Dict[str, Optional[str]] = {
        "presentation_version": None,
        "release_number": None,
        "release_date": None,
        "build_arch": None,
        "build_env": None,
    }
    if not raw:
        return parsed
    mapping: Optional[Mapping[str, Any]] = None
    try:
        value = ast.literal_eval(raw)
        if isinstance(value, Mapping):
            mapping = value
    except (ValueError, SyntaxError):
        mapping = None
    if mapping is not None:
        keys = {
            "presentation_version": "PresentationVersion",
            "release_number": "ReleaseNumber",
            "release_date": "ReleaseDate",
            "build_arch": "BuildArch",
            "build_env": "BuildEnv",
        }
        for out_key, in_key in keys.items():
            item = mapping.get(in_key)
            if item is not None:
                parsed[out_key] = str(item)
        return parsed
    for out_key, pattern in (
        ("presentation_version", r"PresentationVersion['\"]\s*:\s*['\"]([^'\"]+)"),
        ("release_number", r"ReleaseNumber['\"]\s*:\s*['\"]([^'\"]+)"),
    ):
        match = re.search(pattern, raw)
        if match:
            parsed[out_key] = match.group(1)
    return parsed


def _decode_log(data: bytes) -> str:
    try:
        return data.decode("gbk")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def _count_error_categories(stdout_text: str, stderr_text: str,
                            markers: Mapping[str, str]) -> Dict[str, int]:
    combined = stdout_text + "\n" + stderr_text
    return {
        "macro_error_marker": 1 if "ERROR" in markers else 0,
        "java_exception_lines": len(
            re.findall(r"(?im)^\s*(?:Exception|Caused by:|[A-Za-z0-9_.]+Exception\b)", combined)
        ),
        "stack_trace_lines": len(
            re.findall(r"(?im)^\s*at\s+[A-Za-z0-9_.$]+\(", combined)
        ),
        "licence_error_lines": len(
            re.findall(r"(?im)(?:licen[cs]e.{0,80}(?:error|fail|denied|unavailable)|"
                       r"(?:error|fail).{0,40}licen[cs]e)", combined)
        ),
        "fatal_lines": len(
            re.findall(r"(?im)^\s*(?:FATAL|ABORT(?:ED)?)\b", combined)
        ),
    }


def _windows_launch(
    command: list[str],
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
    timeout_s: float,
    child_env: Optional[Mapping[str, str]],
) -> Dict[str, Any]:
    import ctypes.wintypes as wt

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wt.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wt.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wt.DWORD),
            ("SchedulingClass", wt.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wt.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wt.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wt.BOOL
    kernel32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    kernel32.TerminateJobObject.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    job = kernel32.CreateJobObjectW(None, None)
    job_info_set = False
    if job:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        job_info_set = bool(kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)))
    started = time.perf_counter()
    job_assigned = False
    timed_out = False
    exit_code: Optional[int] = None
    try:
        with stdout_path.open("wb") as out_f, stderr_path.open("wb") as err_f:
            proc = subprocess.Popen(
                command,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
                env=None if child_env is None else dict(child_env),
            )
            if job:
                job_assigned = bool(kernel32.AssignProcessToJobObject(
                    job, int(proc._handle)))
            while proc.poll() is None:
                if time.perf_counter() - started >= timeout_s:
                    timed_out = True
                    break
                time.sleep(0.1)
            if proc.poll() is None:
                if job:
                    kernel32.TerminateJobObject(job, 1)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            exit_code = proc.returncode
    finally:
        if job:
            kernel32.CloseHandle(job)
    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "job_assigned": job_assigned,
        "job_info_set": job_info_set,
        "platform": "windows",
    }


def _launch_batch(
    launcher: Path,
    macro_path: Path,
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
    timeout_s: float,
    env_map: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Launch only the minimal batch macro; bounded by timeout/job object."""
    name = launcher.name.lower()
    if os.name == "nt":
        if name.endswith(".bat") or name.endswith(".cmd"):
            command = [
                "cmd.exe", "/d", "/c", "call", str(launcher),
                "-batch", str(macro_path), "-np", "1",
            ]
        else:
            command = [
                str(launcher), "-batch", str(macro_path), "-np", "1",
            ]
        child_env = None if env_map is None else {
            str(key): str(value) for key, value in env_map.items()
            if value is not None
        }
        return _windows_launch(
            command, cwd, stdout_path, stderr_path, timeout_s, child_env)
    command = [str(launcher), "-batch", str(macro_path), "-np", "1"]
    child_env = None if env_map is None else {
        str(key): str(value) for key, value in env_map.items()
        if value is not None
    }
    started = time.perf_counter()
    timed_out = False
    exit_code: Optional[int] = None
    with stdout_path.open("wb") as out_f, stderr_path.open("wb") as err_f:
        proc = subprocess.Popen(
            command, cwd=str(cwd), stdin=subprocess.DEVNULL,
            stdout=out_f, stderr=err_f,
            start_new_session=True, env=child_env,
        )
        while proc.poll() is None:
            if time.perf_counter() - started >= timeout_s:
                timed_out = True
                break
            time.sleep(0.1)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, 15)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        exit_code = proc.returncode
    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_s": round(time.perf_counter() - started, 3),
        "job_assigned": False,
        "job_info_set": False,
        "platform": "posix",
    }


def run_minimal_headless_contract(
    output_dir: str | os.PathLike[str],
    *,
    approve: bool = False,
    approval_ref: Optional[str] = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    env: Optional[Mapping[str, Any]] = None,
    detect_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    executable: Optional[str | os.PathLike[str]] = None,
) -> Dict[str, Any]:
    """Run the verified minimal headless STAR-CCM+ 2306 contract macro.

    ``approve`` must be exactly ``True`` and ``approval_ref`` must be a
    non-empty string; otherwise this function returns ``approval_required``
    without touching the filesystem or spawning any process.  ``output_dir``
    must be a fresh path that does not exist yet (no overwrite of old logs,
    results or ``.sim`` files is possible).  Returned mappings are sanitized:
    raw logs stay only in the local private ``output_dir``.
    """
    if approve is not True or not isinstance(approval_ref, str) or not approval_ref.strip():
        return _approval_refusal(approval_ref)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError("timeout_s must be a number between 1 and 600 seconds")
    timeout_s = float(timeout_s)
    if not (1.0 <= timeout_s <= MAX_TIMEOUT_S):
        raise ValueError("timeout_s must be between 1 and 600 seconds")

    env_map: Mapping[str, Any] = os.environ if env is None else env
    preflight = preflight_real_p2_contract(env=env_map, detect_fn=detect_fn)
    if not preflight.get("ready_for_explicit_approval"):
        return _preflight_failure(
            preflight, approved=True, approval_ref=approval_ref.strip())

    launcher = _resolve_launcher(env_map, executable)
    if launcher is None:
        return _failure_result(
            status="launcher_unavailable",
            message=(
                "STAR-CCM+ 2306 was detected but no supported launcher could "
                "be resolved; no process was started and nothing was written."
            ),
            approved=True,
            approval_ref=approval_ref.strip(),
        )

    out_dir = Path(output_dir)
    try:
        if out_dir.exists():
            return _failure_result(
                status="output_dir_exists",
                message=(
                    "The output directory already exists; refusing to "
                    "overwrite old logs, results or .sim files."
                ),
                approved=True,
                approval_ref=approval_ref.strip(),
            )
        out_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return _failure_result(
            status="output_dir_exists",
            message="The output directory already exists; refusing to overwrite.",
            approved=True,
            approval_ref=approval_ref.strip(),
        )

    macro_path = out_dir / MACRO_FILENAME
    stdout_path = out_dir / STDOUT_FILENAME
    stderr_path = out_dir / STDERR_FILENAME
    sim_path = out_dir / SIM_FILENAME
    result_path = out_dir / RESULT_FILENAME
    macro_bytes = MINIMAL_CONTRACT_MACRO_JAVA.encode("utf-8")
    with macro_path.open("xb") as handle:
        handle.write(macro_bytes)
    macro_sha = hashlib.sha256(macro_bytes).hexdigest()

    try:
        launch = _launch_batch(
            launcher, macro_path, out_dir, stdout_path, stderr_path,
            timeout_s, None if env is None else env_map,
        )
    except Exception as exc:  # noqa: BLE001 - report controlled failure
        launch = {
            "exit_code": None,
            "timed_out": False,
            "elapsed_s": None,
            "job_assigned": False,
            "job_info_set": False,
            "platform": os.name,
            "launch_exception": type(exc).__name__,
        }

    stdout_bytes = stdout_path.read_bytes() if stdout_path.is_file() else b""
    stderr_bytes = stderr_path.read_bytes() if stderr_path.is_file() else b""
    stdout_text = _decode_log(stdout_bytes)
    stderr_text = _decode_log(stderr_bytes)
    markers = _parse_markers(stdout_text)
    star_version = _parse_star_version(markers.get("SIM_STAR_VERSION"))
    client_version = markers.get("CLIENT_VERSION")
    product = markers.get("PRODUCT")
    license_checkout = bool(
        re.search(r"(?i)1 copy of ccmpsuite checked out", stdout_text)
    )
    license_feature = "ccmpsuite" if license_checkout else None
    error_categories = _count_error_categories(stdout_text, stderr_text, markers)

    sim_meta: Optional[Dict[str, Any]] = None
    if sim_path.is_file():
        sim_meta = {
            "file": SIM_FILENAME,
            "bytes": sim_path.stat().st_size,
            "sha256": _sha256_file(sim_path),
        }

    exit_code = launch.get("exit_code")
    timed_out = bool(launch.get("timed_out"))
    done_marker = "DONE" in markers
    save_returned = markers.get("SAVE_RETURNED", "").lower() == "true"
    save_exists = markers.get("SAVE_EXISTS", "").lower() == "true"
    version_baseline_match = (
        star_version.get("presentation_version") == _adapter.BASELINE_VERSION
        or (
            not star_version.get("presentation_version")
            and isinstance(product, str)
            and "2306" in product
        )
    )
    failure_reason: Optional[str] = None
    if timed_out:
        failure_reason = "timeout"
    elif launch.get("launch_exception"):
        failure_reason = "launch_exception"
    elif exit_code != 0:
        failure_reason = "exit_code_nonzero"
    elif "ERROR" in markers:
        failure_reason = "macro_error"
    elif not done_marker:
        failure_reason = "missing_done_marker"
    elif not version_baseline_match:
        failure_reason = "version_baseline_mismatch"
    elif not (save_returned and save_exists and sim_meta and sim_meta["bytes"] > 0):
        failure_reason = "sim_not_saved"
    success = failure_reason is None
    status = "contract_ok" if success else (
        "timeout" if timed_out else "failed"
    )

    simulation_source = markers.get("SIM_SOURCE")
    simulation_present = markers.get("SIM_PRESENT", "").lower() == "true"
    simulation_name = markers.get("SIM_NAME")
    regions_raw = markers.get("SIM_REGIONS")
    regions = int(regions_raw) if regions_raw and regions_raw.isdigit() else None
    units_manager_present: Optional[bool] = None
    if "UNITS_MANAGER_PRESENT" in markers:
        units_manager_present = (
            markers["UNITS_MANAGER_PRESENT"].lower() == "true"
        )
    marker_keys = sorted(key for key in markers if key not in ("SAVE_TARGET",))

    result: Dict[str, Any] = {
        "schema": SCHEMA_CONTRACT,
        "solver": _adapter.SOLVER_NAME,
        "baseline_version": _adapter.BASELINE_VERSION,
        "scope": CONTRACT_SCOPE,
        "status": status,
        "success": success,
        "verified_minimal_contract": success,
        "full_p2_implemented": False,
        "simulated": False,
        "approved": True,
        "executes_solver": False,
        "writes_files": True,
        "process_invoked": True,
        "real_starccm_process_invoked": True,
        "solver_run": False,
        "meshing_run": False,
        "approval": {
            "required": True,
            "approved": True,
            "approval_ref": approval_ref.strip(),
        },
        "failure_reason": failure_reason,
        "version": {
            "client_version": client_version,
            "release_number": star_version.get("release_number"),
            "presentation_version": star_version.get("presentation_version"),
            "product": product,
            "baseline": _adapter.BASELINE_VERSION,
            "baseline_match": bool(version_baseline_match),
        },
        "licence": {
            "checkout_observed": license_checkout,
            "feature": license_feature,
            "key_reported": False,
            "path_reported": False,
        },
        "simulation": {
            "source": simulation_source,
            "present": simulation_present,
            "name": simulation_name,
            "regions": regions,
            "units_manager_present": units_manager_present,
            "save_returned": save_returned,
            "save_exists_marker": save_exists,
        },
        "process": {
            "exit_code": exit_code,
            "timed_out": timed_out,
            "elapsed_s": launch.get("elapsed_s"),
            "job_assigned": bool(launch.get("job_assigned")),
            "job_info_set": bool(launch.get("job_info_set")),
            "platform": launch.get("platform"),
            "launch_exception_type": launch.get("launch_exception"),
        },
        "error_categories": error_categories,
        "marker_keys_observed": marker_keys,
        "outputs": {
            "macro_file": MACRO_FILENAME,
            "macro_bytes": len(macro_bytes),
            "macro_sha256": macro_sha,
            "sim_file": SIM_FILENAME if sim_meta else None,
            "sim_bytes": sim_meta["bytes"] if sim_meta else None,
            "sim_sha256": sim_meta["sha256"] if sim_meta else None,
            "stdout_log": STDOUT_FILENAME,
            "stderr_log": STDERR_FILENAME,
            "stdout_bytes": len(stdout_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stderr_bytes": len(stderr_bytes),
            "stderr_sha256": hashlib.sha256(stderr_bytes).hexdigest(),
            "result_json": RESULT_FILENAME,
        },
        "message": (
            "Minimal headless STAR-CCM+ 2306 contract passed: version, "
            "Simulation object query and minimal .sim save were observed. "
            "No mesh, solver run, physics result or full P2 driver exists."
            if success else
            "Minimal headless STAR-CCM+ 2306 contract failed; inspect the "
            "local raw log files in the output directory for details."
        ),
    }
    with result_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False, indent=2))
    return result


__all__ = [
    "CONTRACT_SCOPE",
    "MACRO_CLASS",
    "MACRO_FILENAME",
    "MINIMAL_CONTRACT_MACRO_JAVA",
    "RESULT_FILENAME",
    "SCHEMA_CAPABILITIES",
    "SCHEMA_CONTRACT",
    "SCHEMA_PLAN",
    "SIM_FILENAME",
    "STDERR_FILENAME",
    "STDOUT_FILENAME",
    "preflight_real_p2_contract",
    "real_p2_contract_capabilities",
    "run_minimal_headless_contract",
]
