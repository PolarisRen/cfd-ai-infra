"""Official STAR-CCM+ 2306 built-in sphere external-flow route.

This module is the STAR-CCM+ backend behind the existing YAML/MCP/CLI user
path (``solver: starccm``): no separate command line or manual registration is
required from users.  It uses only the existing ``run_lifecycle`` store/UI path
and leaves the Fluent dispatch untouched for ``solver: fluent`` (default).

Supported template: ``sphere_external`` (3D box 1.5x0.8x0.8 m minus r=0.1 m
sphere, 4-layer Prism, 6,964-cell coarse mesh, constant-density steady RANS SST
k-omega All-y+).  The route is an engineering path smoke, NOT validation-level
and NOT a general arbitrary-geometry STAR-CCM+ mesher/solver.

User flow:
  * helper calls :func:`plan` / :func:`preflight` (read-only);
  * the existing MCP ``run_case`` without approval returns ``approval_required``
    with the plan and preflight (no run registered, no solver started);
  * after explicit user confirmation the assistant calls ``run_case`` with
    ``approve=True, approved_by=...``; the existing ``run_approval`` record is
    hash/scope/budget verified before :func:`run_case` creates the project run.
"""
from __future__ import annotations

import codecs
import csv
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import logging
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent / "starccm_assets" / "sphere_e2e"

from cfdautopipe import run_approval  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.run_lifecycle import run_lifecycle  # noqa: E402

LOGGER = logging.getLogger("cfa.starccm.sphere_e2e")

SOLVER_ID = "starccm"
SOLVER_LABEL = "Simcenter STAR-CCM+ 2306 (18.04.008-R8)"
DEFAULT_PROJECT = "starccm_sphere_3d"
DEFAULT_TEMPLATE = "sphere_external"
SUPPORTED_TEMPLATES = (DEFAULT_TEMPLATE,)
DEFAULT_REFERENCE_LENGTH_M = 0.2
SPHERE_RADIUS_M = 0.1
SPHERE_AREA_M2 = math.pi * SPHERE_RADIUS_M * SPHERE_RADIUS_M
SPHERE_DENSITY = 1.18415
SPHERE_VISCOSITY = 1.85508e-5
SPHERE_INLET_U = 0.5
DEFAULT_SOLVER_TIMEOUT_S = 300.0
DEFAULT_READBACK_TIMEOUT_S = 150.0
MAX_ITERATIONS_BOUNDS = (1, 5000)
MAX_WALL_MS_BOUNDS = (1000, 3600000)
SOLVER_TIMEOUT_BOUNDS = (10.0, 3600.0)
_LICENCE_ENV_NAMES = ("CDLMD_LICENSE_FILE", "LM_LICENSE_FILE",
                      "SIEMENS_PLM_LICENSE_FILE", "SPLMD_LICENSE_FILE")
_LAUNCHER_REL = Path("star") / "bin" / "starccm+.bat"
_KNOWN_INSTALLS = ()

# Windows job-object helpers (bounded process tree only).
CREATE_NO_WINDOW = 0x08000000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


class _JOB_BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD)]


class _JOB_INFO(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOB_BASIC),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _WindowsJob:
    def __init__(self) -> None:
        self.handle = None
        self.info_set = False
        if os.name == "nt":
            k = ctypes.windll.kernel32
            k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
            k.CreateJobObjectW.restype = wt.HANDLE
            k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int,
                                                  ctypes.c_void_p, wt.DWORD]
            k.SetInformationJobObject.restype = wt.BOOL
            k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
            k.AssignProcessToJobObject.restype = wt.BOOL
            k.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
            k.TerminateJobObject.restype = wt.BOOL
            k.CloseHandle.argtypes = [wt.HANDLE]
            k.CloseHandle.restype = wt.BOOL
            self.k32 = k
            self.handle = k.CreateJobObjectW(None, None)
            if self.handle:
                info = _JOB_INFO()
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                self.info_set = bool(k.SetInformationJobObject(
                    self.handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                    ctypes.byref(info), ctypes.sizeof(info)))

    def assign(self, proc: subprocess.Popen) -> bool:
        if os.name == "nt" and self.handle:
            return bool(self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)))
        return False

    def terminate(self) -> None:
        if os.name == "nt" and self.handle:
            self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if os.name == "nt" and self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_props(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw or raw.lstrip().startswith("#") or "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def read_force_history(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def write_json_atomic(path: Path, payload: Any) -> None:
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _log_line(text: str) -> None:
    LOGGER.info("%s", text)


def _run_bounded(
    cmd: List[str],
    cwd: Path,
    env: Dict[str, str],
    timeout_s: float,
    out_prefix: str,
    *,
    line_cb: Optional[Callable[[str, str], None]] = None,
    tick_cb: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    """Run a child with a Windows job object, bounded timeout and live lines."""
    stdout_raw = cwd / f"{out_prefix}_stdout.bin"
    stderr_raw = cwd / f"{out_prefix}_stderr.bin"
    stdout_txt = cwd / f"{out_prefix}_stdout.txt"
    stderr_txt = cwd / f"{out_prefix}_stderr.txt"
    q: "queue.Queue[Tuple[str, Optional[str]]]" = queue.Queue()
    raw_files = {}
    txt_files = {}
    for kind, raw_path, txt_path in (("out", stdout_raw, stdout_txt),
                                     ("err", stderr_raw, stderr_txt)):
        raw_files[kind] = raw_path.open("wb")
        txt_files[kind] = txt_path.open("w", encoding="utf-8", newline="\n")

    def reader(kind: str, stream) -> None:
        dec = codecs.getincrementaldecoder("gbk")("replace")
        pending = ""
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                raw_files[kind].write(chunk)
                raw_files[kind].flush()
                txt = dec.decode(chunk)
                if txt:
                    txt_files[kind].write(txt)
                    txt_files[kind].flush()
                    pending += txt
                    parts = pending.split("\n")
                    pending = parts.pop()
                    for line in parts:
                        q.put((kind, line.rstrip("\r")))
            tail = dec.decode(b"", final=True)
            if tail:
                txt_files[kind].write(tail)
                pending += tail
            if pending:
                for line in pending.splitlines():
                    q.put((kind, line.rstrip("\r")))
        finally:
            try:
                stream.close()
            finally:
                q.put((kind, None))

    job = _WindowsJob()
    started = time.perf_counter()
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        bufsize=0,
    )
    assigned = job.assign(proc)
    threads = [
        threading.Thread(target=reader, args=("out", proc.stdout), daemon=True),
        threading.Thread(target=reader, args=("err", proc.stderr), daemon=True),
    ]
    for t in threads:
        t.start()
    timed_out = False
    done_streams = 0
    last_tick = 0.0
    try:
        while True:
            try:
                kind, line = q.get(timeout=0.08)
                if line is None:
                    done_streams += 1
                elif line_cb is not None:
                    line_cb(kind, line)
            except queue.Empty:
                pass
            rc = proc.poll()
            if rc is not None:
                # drain remaining lines and reader sentinels
                try:
                    while True:
                        kind, line = q.get_nowait()
                        if line is None:
                            done_streams += 1
                        elif line_cb is not None:
                            line_cb(kind, line)
                except queue.Empty:
                    pass
                if done_streams >= 2:
                    break
            if time.perf_counter() - started >= timeout_s:
                timed_out = True
                job.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                break
            if tick_cb is not None and time.perf_counter() - last_tick >= 0.25:
                last_tick = time.perf_counter()
                try:
                    tick_cb()
                except Exception as exc:  # noqa: BLE001 - observer callback must not kill solver
                    LOGGER.warning("tick_cb error: %s: %s", type(exc).__name__, exc)
            time.sleep(0.02)
    finally:
        for t in threads:
            t.join(timeout=3.0)
        for fh in list(raw_files.values()) + list(txt_files.values()):
            try:
                fh.close()
            except Exception:
                pass
        job.close()
    elapsed = round(time.perf_counter() - started, 3)
    result = {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "elapsed_s": elapsed,
        "job_assigned": assigned,
        "job_info_set": job.info_set,
        "stdout_file": stdout_raw.name,
        "stderr_file": stderr_raw.name,
        "stdout_bytes": stdout_raw.stat().st_size if stdout_raw.is_file() else 0,
        "stderr_bytes": stderr_raw.stat().st_size if stderr_raw.is_file() else 0,
        "stdout_sha256": sha256_file(stdout_raw) if stdout_raw.is_file() else None,
        "stderr_sha256": sha256_file(stderr_raw) if stderr_raw.is_file() else None,
    }
    return result


def _truthy_flag(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    raw = str(value).strip().lower()
    if raw in ("1", "true", "yes", "on", "y"):
        return True
    if raw in ("0", "false", "no", "off", "n"):
        return False
    return default


def _asset_specs() -> Dict[str, Path]:
    return {
        "stl": HERE / "inputs" / "fluid_domain_v2.stl",
        "macro": HERE / "macros" / "SphereE2EMacro.java",
        "readback_macro": HERE / "macros" / "SphereReadbackMacro.java",
    }


def resolve_starccm_home(explicit: Optional[str] = None) -> Optional[Path]:
    """Locate the STAR-CCM+ 2306 install root (launcher ``star/bin/starccm+.bat``)."""
    raw_candidates: List[Path] = []
    for value in (explicit, os.environ.get("CFDAUTOPIPE_STARCCM_HOME"),
                  os.environ.get("STARCCM_HOME")):
        if value and str(value).strip():
            raw_candidates.append(Path(str(value).strip()).expanduser())
    raw_candidates.extend(_KNOWN_INSTALLS)
    for cand in raw_candidates:
        try:
            if cand.is_file() and cand.name.lower() == "starccm+.bat":
                # .../star/bin/starccm+.bat -> install root is parents[2]
                if len(cand.parents) >= 3:
                    return cand.parents[2].resolve()
                continue
            if (cand / _LAUNCHER_REL).is_file():
                return cand.resolve()
            if (cand / "starccm+.bat").is_file():
                # pointed directly at the bin directory
                return cand.resolve().parent
        except OSError:
            continue
    return None


def _conv_int(conv: Mapping[str, Any], key: str, default: int,
              lo: int, hi: int) -> int:
    try:
        value = int(conv.get(key, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"solve.convergence.{key} 必须是整数") from exc
    if not (lo <= value <= hi):
        raise ValueError(f"solve.convergence.{key}={value} 超出允许范围 [{lo}, {hi}]")
    return value


def _conv_float(conv: Mapping[str, Any], key: str, default: float,
                lo: float, hi: float) -> float:
    try:
        value = float(conv.get(key, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"solve.convergence.{key} 必须是数字") from exc
    if not (lo <= value <= hi):
        raise ValueError(f"solve.convergence.{key}={value} 超出允许范围 [{lo}, {hi}]")
    return value


def sphere_params(cfg: SimulationConfig) -> Dict[str, Any]:
    """Extract user-level STAR-CCM+ built-in sphere parameters from the config."""
    conv = dict(getattr(cfg.solve, "convergence", {}) or {})
    parametric = dict(getattr(cfg.geometry, "parametric", {}) or {})
    template = str(parametric.get("starccm_template") or DEFAULT_TEMPLATE).strip()
    max_iterations = int(cfg.solve.max_iterations)
    if not (MAX_ITERATIONS_BOUNDS[0] <= max_iterations <= MAX_ITERATIONS_BOUNDS[1]):
        raise ValueError(
            f"solve.max_iterations={max_iterations} 超出允许范围 {MAX_ITERATIONS_BOUNDS}")
    chunk = _conv_int(conv, "chunk_iterations", 25, 1, max_iterations)
    res_target = _conv_float(conv, "residual_target", 1.0e-4, 1.0e-10, 1.0)
    force_tol = _conv_float(conv, "force_rel_tol", 1.0e-3, 1.0e-10, 1.0)
    force_window = _conv_int(conv, "force_window_chunks", 4, 2, 100)
    max_wall_ms = _conv_int(conv, "max_wall_ms", 240000,
                            MAX_WALL_MS_BOUNDS[0], MAX_WALL_MS_BOUNDS[1])
    solver_timeout = _conv_float(conv, "solver_timeout_s", DEFAULT_SOLVER_TIMEOUT_S,
                                 SOLVER_TIMEOUT_BOUNDS[0], SOLVER_TIMEOUT_BOUNDS[1])
    return {
        "solver": str(getattr(cfg, "solver", "fluent") or "fluent").lower(),
        "case_name": str(cfg.name),
        "template": template,
        "project": DEFAULT_PROJECT,
        "max_iterations": max_iterations,
        "chunk_iterations": chunk,
        "residual_target": res_target,
        "force_rel_tol": force_tol,
        "force_window_chunks": force_window,
        "max_wall_ms": max_wall_ms,
        "solver_timeout_s": solver_timeout,
        "readback_timeout_s": DEFAULT_READBACK_TIMEOUT_S,
        "realtime": _truthy_flag(conv.get("realtime", True), True),
        "reference_length_m": getattr(cfg.geometry, "reference_length", None),
    }


def plan(cfg: SimulationConfig) -> Dict[str, Any]:
    """Read-only user-facing plan; never launches a solver or writes files."""
    params = sphere_params(cfg)
    assets: Dict[str, Any] = {}
    for key, path in _asset_specs().items():
        exists = path.is_file()
        assets[key] = {
            "name": path.name,
            "exists": exists,
            "bytes": path.stat().st_size if exists else None,
            "sha256": sha256_file(path) if exists else None,
        }
    home = resolve_starccm_home()
    launcher = (home / _LAUNCHER_REL) if home is not None else None
    return {
        "schema": "starccm.sphere_plan.v1",
        "solver": SOLVER_ID,
        "solver_label": SOLVER_LABEL,
        "case_name": params["case_name"],
        "template": params["template"],
        "supported_templates": list(SUPPORTED_TEMPLATES),
        "project": DEFAULT_PROJECT,
        "run_location": f"projects/{DEFAULT_PROJECT}/runs/<new timestamp>_<label>",
        "parameters": {
            k: params[k] for k in (
                "max_iterations", "chunk_iterations", "residual_target",
                "force_rel_tol", "force_window_chunks", "max_wall_ms",
                "solver_timeout_s", "readback_timeout_s", "realtime",
                "reference_length_m")
        },
        "geometry": "内置球体模板：1.5×0.8×0.8 m 箱形流道减 r=0.1 m 球；STL 312,866 B",
        "mesh": {
            "summary": "Resurfacer+Trimmer+Prism；BaseSize 0.05 m；Prism 4 层/总厚 0.008 m/1.2",
            "expected_cells": 6964, "expected_interior_faces": 20128,
            "expected_vertices": 8835, "coarse_unvalidated": True,
        },
        "physics": "3D Steady 常密度不可压气体 + Segregated Flow + RANS SST k-ω + KwAllYplusWallTreatment",
        "boundaries": {
            "inlet": "0.5 m/s，湍流强度 0.01，湍流粘度比 10",
            "outlet": "压力边界 gauge 0 Pa",
            "side_walls": "Symmetry（ymin/ymax/zmin/zmax）",
            "sphere_wall": "Wall",
        },
        "reference": {"rho_kg_m3": SPHERE_DENSITY, "U_m_s": SPHERE_INLET_U,
                      "area_m2": SPHERE_AREA_M2, "length_m": DEFAULT_REFERENCE_LENGTH_M,
                      "drag_axis": "x", "lift_axis": "y"},
        "stop_criteria": {
            "converged_if": "全方程最大残差 <= residual_target 且最后 force_window_chunks 个样本 CD 相对极差 <= force_rel_tol",
            "otherwise": f"到 max_iterations={params['max_iterations']} 或 max_wall_ms={params['max_wall_ms']} 停止，如实标记 converged=false（数值警告，不是路径失败）",
        },
        "realtime_observability": "run_lifecycle 自动写项目 run、job_progress、heartbeat、force/residual 样本；UI 通过 /api/jobs/<job_id> 实时读取",
        "approval_required": True,
        "executes_solver": False,
        "estimated_runtime_s": [60, 120],
        "assets": assets,
        "executable_found": bool(launcher and launcher.is_file()),
        "limits": [
            "内置 6,964 cells 粗网格，无网格无关性/y+ 校核；仅工程路径 smoke，非验证级",
            "不是任意几何/网格自动生成器，不是完整 P2，也不是 SUBOFF/PMM",
            "未导出 VTK/体积场或原生场云图；输出为真实力/系数、残差/力历史 CSV/JSON/PNG、原生 .sim 与重开读回",
        ],
    }


def preflight(cfg: SimulationConfig) -> Dict[str, Any]:
    """Read-only launch preflight for the STAR-CCM+ built-in sphere route."""
    errors: List[str] = []
    warnings: List[str] = [
        "内置球体模板为 6,964 cells 粗网格，无网格无关性/y+ 校核；结果仅工程路径 smoke，不是验证级 CFD",
        "STAR-CCM+ 许可是否实际可检出只有在运行时由 ccmpsuite checkout 日志确认（本预检不启动许可服务）",
    ]
    checks: Dict[str, Any] = {}
    try:
        plan_doc = plan(cfg)
        params = sphere_params(cfg)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
                "errors": [f"STAR-CCM+ 参数无效：{type(exc).__name__}: {exc}"],
                "warnings": warnings, "checks": checks, "plan": None,
                "approval_required": True, "executes_solver": False}

    if params["solver"] != SOLVER_ID:
        errors.append(f"cfg.solver 应为 starccm，当前为 {params['solver']!r}")
    if params["template"] not in SUPPORTED_TEMPLATES:
        errors.append(
            f"不支持的 STAR-CCM+ 模板 {params['template']!r}；当前只支持 {list(SUPPORTED_TEMPLATES)}")
    if str(cfg.dimension).lower() != "3d":
        errors.append("内置球体模板只支持 dimension=3d")
    if str(cfg.fluid.time).lower() != "steady":
        errors.append("内置球体模板只支持 fluid.time=steady（稳态 RANS SST）")
    if str(cfg.fluid.viscosity_model).lower() != "k-omega-sst":
        errors.append("内置球体模板只支持 fluid.viscosity_model=k-omega-sst（RANS SST k-omega）")
    if bool(cfg.fluid.energy):
        errors.append("内置球体模板为常密度不可压，fluid.energy 必须为 false")
    # The legacy built-in sphere template is a fixed single-phase steady SST
    # template. Do not accept fields that it cannot apply: silently ignoring a
    # requested multiphase/gravity/radiation model would make the evidence look
    # like it exercised physics that never ran.
    multiphase = str(getattr(cfg.fluid, "multiphase", "none") or "none").strip().lower()
    if multiphase not in ("none", ""):
        errors.append(
            f"内置球体模板只支持单相 fluid.multiphase=none，当前为 {multiphase!r}；"
            "VOF/多相只能使用独立研究原型，不能通过该模板执行")
    if bool(getattr(cfg.fluid, "gravity_enabled", False)):
        errors.append("内置球体模板不施加重力，fluid.gravity_enabled 必须为 false")
    rad_model = str(getattr(cfg.fluid, "radiation_model", "none") or "none").strip().lower()
    if bool(getattr(cfg.fluid, "radiation", False)) or rad_model not in ("none", ""):
        errors.append("内置球体模板不施加辐射模型，fluid.radiation 必须为 false 且 radiation_model=none")
    if bool(getattr(cfg.fluid, "acoustics_fwh", False)):
        errors.append("内置球体模板不施加声学 FWH，fluid.acoustics_fwh 必须为 false")
    ref_len = params.get("reference_length_m")
    if ref_len is None:
        errors.append("缺少 geometry.reference_length（内置球体模板固定为 0.2 m）")
    elif abs(float(ref_len) - DEFAULT_REFERENCE_LENGTH_M) > 1.0e-9:
        errors.append(
            f"内置球体模板 geometry.reference_length 固定为 {DEFAULT_REFERENCE_LENGTH_M} m，当前为 {ref_len}")
    density = cfg.fluid.density
    if density is not None and abs(float(density) - SPHERE_DENSITY) > 1.0e-7:
        errors.append(
            f"内置模板物性固定为空气 rho={SPHERE_DENSITY} kg/m3，当前 fluid.density={density}")
    viscosity = cfg.fluid.viscosity
    if viscosity is not None and abs(float(viscosity) - SPHERE_VISCOSITY) > 1.0e-10:
        errors.append(
            f"内置模板物性固定为 mu={SPHERE_VISCOSITY} Pa·s，当前 fluid.viscosity={viscosity}")

    ref = dict(getattr(cfg.results, "reference", {}) or {})
    expected_ref = {"density": SPHERE_DENSITY, "velocity": SPHERE_INLET_U,
                    "area": SPHERE_AREA_M2, "length": DEFAULT_REFERENCE_LENGTH_M}
    for key, wanted in expected_ref.items():
        if key in ref and ref[key] is not None:
            try:
                if abs(float(ref[key]) - wanted) > max(1.0e-10, 1.0e-6 * abs(wanted)):
                    errors.append(
                        f"内置模板 results.reference.{key} 固定为 {wanted}，当前为 {ref[key]}")
            except (TypeError, ValueError):
                errors.append(f"results.reference.{key} 必须是数字")

    boundaries = cfg.boundary.boundaries or {}
    expected_bounds = ("inlet", "outlet", "sphere_wall", "walls_ymin", "walls_ymax",
                       "walls_zmin", "walls_zmax")
    missing_bounds = [name for name in expected_bounds if name not in boundaries]
    if missing_bounds:
        errors.append("内置球体模板缺少边界声明：" + ", ".join(missing_bounds))
    inlet = boundaries.get("inlet") if isinstance(boundaries.get("inlet"), Mapping) else {}
    if inlet.get("magnitude") is not None:
        try:
            if abs(float(inlet.get("magnitude")) - SPHERE_INLET_U) > 1.0e-9:
                errors.append(
                    f"内置模板入口速度固定为 {SPHERE_INLET_U} m/s，当前 boundary.inlet.magnitude={inlet.get('magnitude')}")
        except (TypeError, ValueError):
            errors.append("boundary.inlet.magnitude 必须是数字")

    home = resolve_starccm_home()
    launcher = (home / _LAUNCHER_REL) if home is not None else None
    exe_ok = bool(launcher and launcher.is_file())
    checks["executable"] = {"found": exe_ok, "name": launcher.name if exe_ok else None,
                            "baseline": "2306"}
    if not exe_ok:
        errors.append(
            "未找到 STAR-CCM+ 2306 可执行文件（star\\bin\\starccm+.bat）；"
            "请确认安装并设置 CFDAUTOPIPE_STARCCM_HOME 或 STARCCM_HOME")
    license_env = [k for k in _LICENCE_ENV_NAMES if str(os.environ.get(k) or "").strip()]
    bundled_license = False
    if home is not None:
        try:
            bundled_license = any((p / "license.dat").is_file()
                                  for p in (home, home.parent))
        except OSError:
            bundled_license = False
    checks["licence"] = {
        "environment_configured": bool(license_env),
        "bundled_license_file_present": bool(bundled_license),
        "runtime_checkout_required": True,
    }
    if not license_env and not bundled_license:
        errors.append(
            "未检测到 STAR-CCM+ 许可配置（CDLMD_LICENSE_FILE/LM_LICENSE_FILE 等未设置，安装目录下也无 license.dat）")

    assets = plan_doc.get("assets") or {}
    missing_assets = [k for k, v in assets.items() if not v.get("exists")]
    available_assets = [k for k, v in assets.items() if v.get("exists")]
    checks["assets"] = {"ok": not missing_assets, "available": available_assets,
                        "missing": missing_assets,
                        "sha256": {k: v.get("sha256") for k, v in assets.items()}}
    if missing_assets:
        errors.append("STAR-CCM+ 内置资产缺失：" + ", ".join(missing_assets))

    try:
        probe = home if home is not None else REPO
        free_mb = round(shutil.disk_usage(str(probe)).free / (1024 * 1024), 1)
    except OSError:
        free_mb = None
    disk_ok = True if free_mb is None else free_mb >= 200.0
    checks["resources"] = {"disk_free_mb": free_mb, "disk_ok": disk_ok,
                           "cpu_count": os.cpu_count(), "solver_processes": 1,
                           "parallel": 1, "job_object_timeout_guard": True}
    if not disk_ok:
        errors.append(f"磁盘可用空间不足：{free_mb} MB（至少需要 200 MB）")

    return {
        "ok": not errors, "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
        "template": params["template"], "case_name": params["case_name"],
        "errors": errors, "warnings": warnings, "checks": checks,
        "plan": plan_doc, "fix_suggestions": [],
        "approval_required": True, "executes_solver": False,
        "preflight_checked_solver": False,
    }


def _derive_history_csv(history: Dict[str, Any], out_path: Path) -> List[Dict[str, Any]]:
    rows = history.get("history") or []
    res_keys: List[str] = []
    for row in rows:
        for k in (row.get("residuals") or {}):
            if k not in res_keys:
                res_keys.append(k)
    res_keys.sort()
    cols = ["iteration", "chunk", "wall_ms", "Fx", "Fy", "Fz", "CD", "CL", "Cz",
            "CD_monitor", "residual_max"] + ["residual_" + k for k in res_keys]
    with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for row in rows:
            f = row.get("forces") or {}
            r = row.get("residuals") or {}
            rec: Dict[str, Any] = {
                "iteration": row.get("iteration"), "chunk": row.get("chunk"),
                "wall_ms": row.get("wall_ms"), "Fx": f.get("Fx"), "Fy": f.get("Fy"),
                "Fz": f.get("Fz"), "CD": f.get("CD"), "CL": f.get("CL"),
                "Cz": f.get("Cz"), "CD_monitor": f.get("CD_monitor"),
                "residual_max": row.get("residual_max"),
            }
            for k in res_keys:
                rec["residual_" + k] = r.get(k)
            w.writerow(rec)
    return rows


def _make_history_png(rows: List[Dict[str, Any]], out_path: Path) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return False
    if not rows:
        return False
    xs = [r.get("iteration") for r in rows]
    fig, axes = plt.subplots(2, 1, figsize=(9.5, 7.5), sharex=True,
                             gridspec_kw={"height_ratios": [1.25, 1.0]})
    ax = axes[0]
    keys = sorted({k for r in rows for k in (r.get("residuals") or {})})
    for k in keys:
        ys = [(r.get("residuals") or {}).get(k) for r in rows]
        ax.semilogy(xs, ys, marker=".", ms=3, label=k)
    ax.set_ylabel("Residuals (log scale)")
    ax.grid(True, which="both", alpha=0.25)
    if keys:
        ax.legend(fontsize=8, ncol=min(3, len(keys)))
    ax.set_title("STAR-CCM+ 2306 sphere coarse mesh: residuals & force history (engineering smoke, unvalidated)")
    ax2 = axes[1]
    ax2.plot(xs, [(r.get("forces") or {}).get("CD") for r in rows], marker="o", ms=3, label="CD (x drag)")
    ax2.plot(xs, [(r.get("forces") or {}).get("CL") for r in rows], marker=".", ms=4, label="CL (y lift)")
    ax2.set_xlabel("Iteration")
    ax2.set_ylabel("Coefficient")
    ax2.grid(True, alpha=0.25)
    ax2.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)
    return True


def _collect_line_payload(line: str) -> Tuple[str, str]:
    s = line.strip()
    if s.startswith("CFDAUTOPIPE_E2E_"):
        body = s[len("CFDAUTOPIPE_E2E_"):]
        if "=" in body:
            k, v = body.split("=", 1)
            return k.strip(), v.strip()
        return body.strip(), ""
    return "", ""


def _fetch_ui_snapshot(api_base: str, job_id: str) -> Optional[Dict[str, Any]]:
    try:
        url = api_base.rstrip("/") + "/api/jobs/" + job_id
        with urllib.request.urlopen(url, timeout=2.0) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
        job = doc.get("job") or {}
        metrics = job.get("metrics") or {}
        return {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "http_ok": bool(doc.get("ok")),
            "job_id": job.get("job_id"),
            "status": job.get("status"),
            "stage": (job.get("stage") or {}).get("id"),
            "progress": job.get("progress"),
            "heartbeat_state": (job.get("heartbeat") or {}).get("state"),
            "heartbeat_age_s": (job.get("heartbeat") or {}).get("age_s"),
            "iterations_completed": job.get("iterations_completed"),
            "residual_latest": metrics.get("residuals", {}).get("latest"),
            "force_latest": (metrics.get("forces", {}).get("samples") or [None])[-1],
            "log_tail_count": len((job.get("log_tail") or {}).get("lines") or []),
            "artifacts_count": len((job.get("artifacts_summary") or [])),
        }
    except Exception as exc:  # noqa: BLE001
        return {"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "http_ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _compare_readback(summary: Dict[str, str], setup: Dict[str, str],
                      rb: Dict[str, str], last_row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, expected: Any, actual: Any) -> None:
        checks.append({"name": name, "ok": bool(ok),
                       "expected": expected, "actual": actual})

    def close(a: Any, b: Any, rel: float = 1e-5, abs_tol: float = 1e-8) -> bool:
        try:
            x = float(a); y = float(b)
        except (TypeError, ValueError):
            return False
        if not (math.isfinite(x) and math.isfinite(y)):
            return False
        return abs(x - y) <= max(abs_tol, rel * max(abs(x), abs(y)))

    it_summary = summary.get("iterations", "")
    it_rb = rb.get("iteration", "")
    add("iteration_readback_equals_solver", str(it_rb) == str(it_summary),
        it_summary, it_rb)
    if last_row is not None:
        add("iteration_history_equals_solver", str(last_row.get("iteration")) == str(it_summary),
            it_summary, last_row.get("iteration"))
    for key in ("mesh.cells", "mesh.interior_faces", "mesh.vertices", "mesh.fv_region_cells"):
        add(key + "_readback_equals_setup", rb.get(key) == setup.get(key),
            setup.get(key), rb.get(key))
    for key in ("physics.3d", "physics.steady", "physics.gas", "physics.segregated_flow",
                "physics.constant_density", "physics.turbulent", "physics.rans",
                "physics.sst_kw", "physics.kw_all_yplus_wall_treatment"):
        add(key + "_true_in_readback", rb.get(key) == "true", "true", rb.get(key))
    add("physics.laminar_false_in_readback", rb.get("physics.laminar") == "false",
        "false", rb.get("physics.laminar"))
    for key in ("mesh.base_size_m", "mesh.prism_layers", "mesh.prism_total_thickness",
                "mesh.prism_stretching", "mesh.has_prism"):
        add(key + "_readback_equals_setup", rb.get(key) == setup.get(key),
            setup.get(key), rb.get(key))
    bounds = rb.get("boundaries", "")
    add("boundaries_contain_expected",
        all(tok in bounds for tok in (
            "inlet:InletBoundary", "outlet:PressureBoundary",
            "walls_ymin:SymmetryBoundary", "walls_ymax:SymmetryBoundary",
            "walls_zmin:SymmetryBoundary", "walls_zmax:SymmetryBoundary",
            "sphere_wall:WallBoundary")), "7 expected boundary types", bounds)
    for key in ("final.Fx", "final.Fy", "final.Fz", "final.CD", "final.CL", "final.Cz"):
        add(key + "_readback_equals_solver", close(summary.get(key), rb.get(key)),
            summary.get(key), rb.get(key))
    if last_row is not None:
        lf = last_row.get("forces") or {}
        add("history_final_CD_equals_solver", close(lf.get("CD"), summary.get("final.CD")),
            summary.get("final.CD"), lf.get("CD"))
        add("history_final_CL_equals_solver", close(lf.get("CL"), summary.get("final.CL")),
            summary.get("final.CL"), lf.get("CL"))
        add("history_final_Fx_equals_solver", close(lf.get("Fx"), summary.get("final.Fx")),
            summary.get("final.Fx"), lf.get("Fx"))
    ok = all(c["ok"] for c in checks)
    return {"schema": "starccm.sphere_e2e.readback_check.v1", "all_ok": ok,
            "checks_total": len(checks), "checks_passed": sum(1 for c in checks if c["ok"]),
            "checks": checks}


def _write_manifest(run_dir: Path, out_path: Path) -> Dict[str, Any]:
    items = []
    skip = {out_path.name, out_path.name + ".tmp"}
    for p in sorted(run_dir.rglob("*")):
        if not p.is_file() or p.is_symlink() or p.name in skip:
            continue
        rel = str(p.relative_to(run_dir)).replace("\\", "/")
        items.append({"path": rel, "bytes": p.stat().st_size,
                      "sha256": sha256_file(p)})
    doc = {"schema": "starccm.sphere_e2e.artifact_manifest.v1",
           "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "run_dir": str(run_dir), "files": items}
    write_json_atomic(out_path, doc)
    return doc


def _public_preflight(pf: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "ok": bool(pf.get("ok")),
        "errors": list(pf.get("errors") or []),
        "warnings": list(pf.get("warnings") or []),
        "checks": dict(pf.get("checks") or {}),
        "executes_solver": False,
        "preflight_checked_solver": False,
    }


def run_case(
    cfg: SimulationConfig,
    *,
    approval: Optional[Mapping[str, Any]] = None,
    approval_artifact: Optional[str] = None,
    project: str = DEFAULT_PROJECT,
    project_root: Optional[str] = None,
    registry_path: Optional[str] = None,
    data_root: Optional[str] = None,
    ui_api: str = "http://127.0.0.1:8765",
    owner_label: str = "cfdautopipe.starccm_sphere",
) -> Dict[str, Any]:
    """Execute the built-in STAR-CCM+ sphere case through the existing lifecycle.

    Requires an explicit, scope-bound approval record created/verified by the
    existing ``run_approval`` / MCP / CLI confirmation gate.  Without approval
    this function only returns the plan + preflight (no project run, no job
    store entry, no solver process, no files written).
    """
    pf = preflight(cfg)
    if not pf.get("ok"):
        return {
            "success": False, "ok": False, "status": "preflight_failed",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "template": (pf.get("plan") or {}).get("template"),
            "heavy_started": False, "run_registered": False,
            "approval_required": True,
            "message": "STAR-CCM+ preflight 未通过：" + "；".join(pf.get("errors") or []),
            "errors": list(pf.get("errors") or []),
            "warnings": list(pf.get("warnings") or []),
            "preflight": _public_preflight(pf), "plan": pf.get("plan"),
        }
    if approval is None:
        return {
            "success": False, "ok": False, "status": "approval_required",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "template": (pf.get("plan") or {}).get("template"),
            "heavy_started": False, "run_registered": False,
            "approval_required": True, "requires_user_confirmation": True,
            "message": (
                "需要用户明确确认后才启动 STAR-CCM+：请先向用户展示计划/预算/停止条件/"
                "已知限制，用户确认后再带 approve=True、approved_by=用户标识 调用；"
                "本次未启动求解、未创建运行记录。"),
            "approval": {"status": "required", "required": True, "recorded": False},
            "plan": pf.get("plan"), "preflight": _public_preflight(pf),
        }
    try:
        verified = run_approval.verify_approval_record(approval, cfg)
    except run_approval.ApprovalError as exc:
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "heavy_started": False, "run_registered": False,
            "message": f"run not started: approval rejected: {exc}",
            "approval": run_approval.rejection_summary(exc),
        }
    scope_budget = dict((verified.get("scope") or {}).get("budget") or {})
    try:
        approved_timeout = float(scope_budget["timeout_s"])
    except (KeyError, TypeError, ValueError):
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "heavy_started": False, "run_registered": False,
            "message": "run not started: approval scope has no numeric budget.timeout_s",
            "approval": run_approval.rejection_summary(run_approval.ApprovalError(
                "approval scope timeout_s is missing or invalid", "budget_mismatch")),
        }
    if approved_timeout < 10.0 or approved_timeout > 3600.0:
        return {
            "success": False, "ok": False, "status": "approval_rejected",
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "heavy_started": False, "run_registered": False,
            "message": f"run not started: approved timeout_s={approved_timeout} outside [10, 3600]",
            "approval": run_approval.rejection_summary(run_approval.ApprovalError(
                "approval scope timeout_s is outside the supported bounds", "budget_mismatch")),
        }
    params = sphere_params(cfg)
    max_iter = int(params["max_iterations"])
    chunk_iter = int(params["chunk_iterations"])
    res_target = float(params["residual_target"])
    force_rel_tol = float(params["force_rel_tol"])
    force_window = int(params["force_window_chunks"])
    max_wall_ms = int(params["max_wall_ms"])
    solver_timeout_s = min(float(params["solver_timeout_s"]), approved_timeout)
    readback_timeout_s = min(float(params["readback_timeout_s"]), approved_timeout)
    realtime = bool(params["realtime"])
    cfg._starccm_budget = dict(scope_budget)
    stl_src = HERE / "inputs" / "fluid_domain_v2.stl"
    macro_src = HERE / "macros" / "SphereE2EMacro.java"
    rb_macro_src = HERE / "macros" / "SphereReadbackMacro.java"
    home = resolve_starccm_home()
    assert home is not None  # preflight verified executable
    launcher = home / _LAUNCHER_REL
    project_root_path = Path(project_root) if project_root is not None else REPO / "projects"
    registry_path_value = (Path(registry_path) if registry_path is not None
                           else REPO / "projects" / "results_db.json")
    command_preview = ["cmd.exe", "/d", "/c", "call", str(launcher),
                       "-batch", "<project_run_dir>\\inputs\\SphereE2EMacro.java",
                       "-np", "1"]
    approval_summary = run_approval.approval_summary(verified, artifact_path=approval_artifact)
    run = None
    run_dir: Optional[Path] = None
    manifest_doc: Optional[Dict[str, Any]] = None
    state: Dict[str, Any] = {
        "setup": {}, "summary": {}, "last_history_iter": 0, "last_progress_iter": 0,
        "last_ui_sample": 0.0, "ui_observations": [], "ui_error": None,
        "force_history_mtime": None, "last_heartbeat": 0.0, "setup_refreshed": False,
    }
    solver_result: Dict[str, Any] = {}
    readback_result: Dict[str, Any] = {}
    try:
        LOGGER.setLevel(logging.INFO)
        run = run_lifecycle(
            cfg, project=project, project_root=str(project_root_path),
            run_label="sphere_e2e",
            title="STAR-CCM+ 2306 外流球体 RANS SST（内置球体模板）",
            goal="内置球体模板：6964-cell 粗网格 + 4 层 Prism + 常密度 RANS SST k-ω All-y+；有界分块求解、力/残差历史、重开读回；工程 smoke 非验证级",
            heartbeat_interval_s=1.0, poll_interval_s=0.25,
            auto_sync_force_history=True, attach_log=True,
            owner_label=owner_label,
            max_iterations=max_iter,
            command=command_preview,
            snapshot_files={"geometry_stl": str(stl_src), "solver_macro": str(macro_src),
                            "readback_macro": str(rb_macro_src),
                            "driver_module": str(Path(__file__).resolve())},
            snapshot_metadata={
                "workflow": "starccm_sphere_e2e",
                "solver": SOLVER_LABEL,
                "solver_id": SOLVER_ID,
                "template": params["template"],
                "case_kind": "external_flow_sphere_in_box_STL",
                "approval_id": verified.get("approval_id"),
                "approval_source": verified.get("source"),
                "approved_by": verified.get("approved_by"),
                "budget": scope_budget,
                "mesh": "Resurfacer+Trimmer+Prism, base 0.05 m, 4 prism layers total 0.008 m",
                "physics": "3D steady constant-density gas, segregated flow, RANS SST k-omega, KwAllYplusWallTreatment",
                "reference": {"rho": SPHERE_DENSITY, "U": SPHERE_INLET_U,
                              "area": SPHERE_AREA_M2, "length": DEFAULT_REFERENCE_LENGTH_M},
                "limits": [
                    "coarse mesh (6964 cells), no grid independence",
                    "engineering path smoke, not validation-level", "not SUBOFF/PMM",
                ],
            },
            approval=verified,
            registry_path=str(registry_path_value), data_root=data_root,
        )
        run.start()
        run_dir = run.run_dir
        assert run_dir is not None
        fh_path = run_dir / "force_history.json"
        inputs_dir = run_dir / "inputs"
        inputs_dir.mkdir(exist_ok=True)
        shutil.copyfile(stl_src, inputs_dir / "fluid_domain_v2.stl")
        shutil.copyfile(macro_src, inputs_dir / "SphereE2EMacro.java")
        shutil.copyfile(rb_macro_src, inputs_dir / "SphereReadbackMacro.java")
        run.watch_force_history(fh_path)
        env = dict(os.environ)
        env["STARCCM_HOME"] = str(home)
        env["CFDAUTOPIPE_E2E_MAX_ITER"] = str(max_iter)
        env["CFDAUTOPIPE_E2E_CHUNK"] = str(chunk_iter)
        env["CFDAUTOPIPE_E2E_MAX_WALL_MS"] = str(max_wall_ms)
        env["CFDAUTOPIPE_E2E_RES_TARGET"] = str(res_target)
        env["CFDAUTOPIPE_E2E_FORCE_REL_TOL"] = str(force_rel_tol)
        env["CFDAUTOPIPE_E2E_FORCE_WINDOW"] = str(force_window)
        env["CFDAUTOPIPE_E2E_STL"] = str(inputs_dir / "fluid_domain_v2.stl")
        command = ["cmd.exe", "/d", "/c", "call", str(launcher), "-batch",
                   str(inputs_dir / "SphereE2EMacro.java"), "-np", "1"]
        LOGGER.info("run_dir=%s", run_dir)
        LOGGER.info("command=%s", subprocess.list2cmdline(command))
        LOGGER.info("geometry/hash: %s sha256=%s", stl_src.name, sha256_file(stl_src))
        run.stage("launch", message="启动 STAR-CCM+ 2306 headless：导入 STL、设置物理/边界、生成 Prism 网格")
        run.note(f"Launcher={launcher.name}; max_iterations={max_iter}; timeout={solver_timeout_s}s")

        def _enter_iterate_from_setup() -> None:
            """Use the macro-written setup file so live stage does not wait on buffered stdout."""
            if state.get("setup_refreshed"):
                return
            setup_path = run_dir / "macro_setup.properties"
            if not setup_path.is_file():
                return
            state["setup"] = read_props(setup_path)
            state["setup_refreshed"] = True
            try:
                if run.current_stage == "launch":
                    run.stage("iterate", message=f"STAR-CCM+ RANS SST 求解迭代（预算 {max_iter} 步）")
                run.refresh_resolved_snapshot(
                    files={"geometry_stl_run": str(inputs_dir / "fluid_domain_v2.stl"),
                           "solver_macro_run": str(inputs_dir / "SphereE2EMacro.java"),
                           "macro_setup": str(setup_path),
                           "mesh_report": str(run_dir / "mesh_report.txt")},
                    readback={"starccm_setup": state["setup"]},
                    metadata={"mesh_cells": state["setup"].get("mesh.cells"),
                              "prism_layers": state["setup"].get("mesh.prism_layers")})
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("refresh after setup failed: %s", exc)

        def on_line(kind: str, line: str) -> None:
            if kind == "err":
                if line.strip():
                    _log_line("[stderr] " + line.strip())
                return
            key, val = _collect_line_payload(line)
            if key:
                _log_line("[" + key + "] " + val)
            elif any(tok in line for tok in ("Done importing", "Executing Mesh Operation",
                                              "Mesh Operation", "Saving:", "error:", "Error",
                                              "Exception", "WARNING", "Warning")):
                _log_line("[solver] " + line.strip())
            if key == "SETUP_READY":
                _enter_iterate_from_setup()
            elif key == "CHUNK":
                _drain_history()

        def _drain_history() -> None:
            doc = read_force_history(fh_path)
            rows = doc.get("history") or []
            if not rows:
                return
            last = rows[-1]
            it = last.get("iteration")
            if isinstance(it, int) and it > state["last_progress_iter"]:
                state["last_progress_iter"] = it
                state["last_history_iter"] = it
                try:
                    run.sync_force_history()
                    run.progress(done=it, total=max_iter,
                                 message=f"STAR-CCM+ RANS SST 迭代 {it}/{max_iter}")
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("progress sync failed: %s", exc)

        def tick() -> None:
            _enter_iterate_from_setup()
            _drain_history()
            now = time.monotonic()
            if now - state["last_heartbeat"] >= 0.9:
                state["last_heartbeat"] = now
                try:
                    run.heartbeat()
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("heartbeat failed: %s", exc)
            if realtime and now - state["last_ui_sample"] >= 0.45:
                state["last_ui_sample"] = now
                snap = _fetch_ui_snapshot(ui_api, str(run.job_id))
                if snap:
                    if snap.get("http_ok") is False:
                        state["ui_error"] = snap.get("error")
                    elif state.get("ui_observations"):
                        prev = state["ui_observations"][-1]
                        if (snap.get("status") == prev.get("status") and
                                snap.get("stage") == prev.get("stage") and
                                (snap.get("progress") or {}).get("current") ==
                                (prev.get("progress") or {}).get("current") and
                                snap.get("http_ok") == prev.get("http_ok") and
                                now - state.get("last_ui_write", 0.0) < 5.0):
                            return
                    state["ui_observations"].append(snap)
                    state["last_ui_write"] = now
                    try:
                        write_json_atomic(run_dir / "ui_live_observations.json",
                                          {"job_id": run.job_id, "api": ui_api,
                                           "observations": state["ui_observations"]})
                    except Exception:
                        pass

        solver_result = _run_bounded(command, run_dir, env, solver_timeout_s,
                                     "starccm", line_cb=on_line, tick_cb=tick)
        _drain_history()
        state["summary"] = read_props(run_dir / "macro_summary.properties")
        summary = state["summary"]
        setup = state["setup"] or read_props(run_dir / "macro_setup.properties")
        history = read_force_history(run_dir / "force_history.json")
        rows = history.get("history") or []
        if solver_result.get("exit_code") != 0 or solver_result.get("timed_out"):
            raise RuntimeError(
                f"STAR-CCM+ solver failed: exit_code={solver_result.get('exit_code')} "
                f"timed_out={solver_result.get('timed_out')} elapsed={solver_result.get('elapsed_s')}s")
        if not summary or not rows or not (run_dir / "external_sphere.sim").is_file():
            raise RuntimeError("STAR-CCM+ solver exited 0 but required outputs are missing")

        run.stage("extract", message="提取残差/力/阻力系数历史并生成 CSV/PNG")
        csv_path = run_dir / "force_history.csv"
        _derive_history_csv(history, csv_path)
        png_path = run_dir / "history_plots.png"
        try:
            _make_history_png(rows, png_path)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("history plot failed: %s: %s", type(exc).__name__, exc)
        LOGGER.info("history rows=%d, final_iteration=%s, stop=%s, converged=%s",
                    len(rows), summary.get("iterations"), summary.get("stop_reason"),
                    summary.get("converged"))

        run.stage("save", message="保存最终 .sim；新 STAR-CCM+ server 重开读回")
        rb_cmd = ["cmd.exe", "/d", "/c", "call", str(launcher), "-batch",
                  str(inputs_dir / "SphereReadbackMacro.java"), "-np", "1"]

        def rb_line(kind: str, line: str) -> None:
            if kind == "out":
                key, val = _collect_line_payload(line)
                if key:
                    _log_line("[readback:" + key + "] " + val)
            elif line.strip():
                _log_line("[readback:stderr] " + line.strip())

        readback_result = _run_bounded(rb_cmd, run_dir, env, readback_timeout_s,
                                       "readback", line_cb=rb_line)
        rb = read_props(run_dir / "readback_summary.properties")
        if readback_result.get("exit_code") != 0 or readback_result.get("timed_out") or not rb:
            raise RuntimeError(
                f"STAR-CCM+ readback failed: exit_code={readback_result.get('exit_code')} "
                f"timed_out={readback_result.get('timed_out')}")
        check = _compare_readback(summary, setup, rb, rows[-1] if rows else None)
        write_json_atomic(run_dir / "readback_check.json", check)
        if not check.get("all_ok"):
            bad = [c["name"] for c in check["checks"] if not c["ok"]]
            raise RuntimeError("readback consistency check failed: " + ", ".join(bad[:10]))

        final_f = {
            "Fx": float(summary.get("final.Fx")) if summary.get("final.Fx") else None,
            "Fy": float(summary.get("final.Fy")) if summary.get("final.Fy") else None,
            "Fz": float(summary.get("final.Fz")) if summary.get("final.Fz") else None,
            "CD": float(summary.get("final.CD")) if summary.get("final.CD") else None,
            "CL": float(summary.get("final.CL")) if summary.get("final.CL") else None,
            "Cz": float(summary.get("final.Cz")) if summary.get("final.Cz") else None,
        }
        residual_final = {k[len("final_residual."):]: float(v)
                          for k, v in summary.items()
                          if k.startswith("final_residual.") and v}
        converged_flag = summary.get("converged") == "true"
        summary_doc = {
            "schema": "starccm.sphere_e2e.run_summary.v1",
            "solver": "Simcenter STAR-CCM+ 2306",
            "solver_version": setup.get("solver.version"),
            "solver_product": setup.get("solver.product"),
            "backend": "starccm-real-headless",
            "simulated": False,
            "full_p2_implemented": False,
            "validation_level": "engineering_path_smoke_unvalidated",
            "template": params["template"],
            "mesh": {
                "cells": int(setup.get("mesh.cells", 0) or 0),
                "interior_faces": int(setup.get("mesh.interior_faces", 0) or 0),
                "vertices": int(setup.get("mesh.vertices", 0) or 0),
                "base_size_m": setup.get("mesh.base_size_m"),
                "prism_layers": setup.get("mesh.prism_layers"),
                "prism_total_thickness": setup.get("mesh.prism_total_thickness"),
                "prism_stretching": setup.get("mesh.prism_stretching"),
                "mesh_report": setup.get("mesh.report"),
                "geometry": "fluid_domain_v2.stl: box 1.5x0.8x0.8 m minus sphere r=0.1 m",
            },
            "physics": {
                "3d": setup.get("physics.3d") == "true",
                "steady": setup.get("physics.steady") == "true",
                "single_component_gas": setup.get("physics.gas") == "true",
                "segregated_flow": setup.get("physics.segregated_flow") == "true",
                "constant_density": setup.get("physics.constant_density") == "true",
                "turbulent": setup.get("physics.turbulent") == "true",
                "rans": setup.get("physics.rans") == "true",
                "sst_kw": setup.get("physics.sst_kw") == "true",
                "kw_all_yplus_wall_treatment": setup.get("physics.kw_all_yplus_wall_treatment") == "true",
                "material": setup.get("material.name"),
                "density_kg_m3": SPHERE_DENSITY,
                "viscosity_pa_s": SPHERE_VISCOSITY,
                "laminar": setup.get("physics.laminar") == "true",
            },
            "boundaries": setup.get("boundaries"),
            "inlet": {"velocity_m_s": SPHERE_INLET_U, "turbulence_intensity": 0.01,
                      "turbulent_viscosity_ratio": 10.0},
            "initial_velocity_m_s": [0.5, 0.0, 0.0],
            "reference": {"rho_kg_m3": SPHERE_DENSITY, "U_m_s": SPHERE_INLET_U,
                          "area_m2": SPHERE_AREA_M2, "length_m": DEFAULT_REFERENCE_LENGTH_M,
                          "drag_axis": "x", "lift_axis": "y"},
            "solve": {
                "iterations": int(summary.get("iterations", "0") or 0),
                "max_iterations": int(summary.get("max_iterations", "0") or 0),
                "chunk_iterations": int(summary.get("chunk_iterations", "0") or 0),
                "chunks": int(summary.get("chunks", "0") or 0),
                "stop_reason": summary.get("stop_reason"),
                "converged": converged_flag,
                "residual_target": float(summary.get("residual_target", "0") or 0),
                "force_rel_tol": float(summary.get("force_rel_tol", "0") or 0),
                "force_window_chunks": int(summary.get("force_window_chunks", "0") or 0),
                "final_residual_max": float(summary.get("final_residual_max", "nan") or "nan"),
                "final_residuals": residual_final,
                "server_wall_ms": int(summary.get("total_wall_ms", "0") or 0),
            },
            "final": final_f,
            "converged": converged_flag,
            "readback_ok": True,
            "readback_checks_passed": check.get("checks_passed"),
            "readback_checks_total": check.get("checks_total"),
            "solver_process": solver_result,
            "readback_process": readback_result,
            "history_rows": len(rows),
            "approval": approval_summary,
            "files": [],
            "limits": [
                "粗网格 6,964 cells；未做网格无关性、y+ 校核、实验/文献验证",
                "仅用于证明 STAR-CCM+ 2306 真机端到端工程路径（Prism+RANS SST+力报告+生命周期+重开读回）",
                "不是验证级 CFD 结果，不是完整 P2，不是 SUBOFF/PMM",
                "历史平台振荡/未收敛时必须按 converged=false 与 warning 展示；最终样本不是验证级阻力系数",
            ],
        }
        key_files = [
            "external_sphere.sim", "force_history.json", "force_history.csv",
            "history_plots.png", "residuals.csv", "mesh_report.txt",
            "macro_setup.properties", "macro_summary.properties",
            "readback_summary.properties", "readback_check.json",
            "starccm_stdout.bin", "starccm_stderr.bin",
            "readback_stdout.bin", "readback_stderr.bin",
            "ui_live_observations.json",
        ]
        artifact_files = [str(run_dir / name) for name in key_files
                          if (run_dir / name).is_file()]
        summary_doc["files"] = artifact_files
        summary_doc["files_sha256"] = {
            Path(p).name: sha256_file(Path(p)) for p in artifact_files}
        write_json_atomic(run_dir / "run_summary.json", summary_doc)
        artifact_files.append(str(run_dir / "run_summary.json"))
        if approval_artifact and Path(approval_artifact).is_file():
            artifact_files.append(str(approval_artifact))
        LOGGER.info("readback all_ok=%s (%s/%s)", check.get("all_ok"),
                    check.get("checks_passed"), check.get("checks_total"))

        manifest_doc = _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        try:
            run.refresh_resolved_snapshot(
                files={Path(p).name: p for p in artifact_files + [str(run_dir / "artifact_manifest.json")]},
                readback={"run_summary": summary_doc, "readback": rb,
                          "readback_check": check},
                metadata={"mesh_cells": summary_doc["mesh"]["cells"],
                          "stop_reason": summary_doc["solve"]["stop_reason"],
                          "converged": converged_flag})
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("final snapshot refresh failed: %s", exc)

        run.stage("cleanup", message="校验产物哈希、写 manifest，完成生命周期登记")
        manifest_doc = _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        warnings = [
            "coarse mesh: 6964 cells; no grid independence / y+ study",
            "engineering path smoke, not validation-level; not SUBOFF/PMM",
        ]
        if not converged_flag:
            warnings.append("solver did not satisfy residual + force-window convergence criteria; treat as unconverged engineering smoke")
        final_result = {
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "template": params["template"],
            "success": True, "ok": True,
            "converged": converged_flag,
            "CL": final_f["CL"], "CD": final_f["CD"],
            "Fx": final_f["Fx"], "Fy": final_f["Fy"], "Fz": final_f["Fz"],
            "forces_complete": True,
            "iterations": summary_doc["solve"]["iterations"],
            "stop_reason": summary_doc["solve"]["stop_reason"],
            "final_residuals": residual_final,
            "reference": summary_doc["reference"],
            "mesh": summary_doc["mesh"],
            "physics": summary_doc["physics"],
            "readback_ok": True,
            "validation_level": "engineering_path_smoke_unvalidated",
            "approval": approval_summary,
            "files": artifact_files + [str(run_dir / "artifact_manifest.json")],
            "mesh_warnings": warnings,
            "message": (
                "STAR-CCM+ 2306 sphere external-flow engineering path finished: "
                f"iterations={summary_doc['solve']['iterations']}, "
                f"stop={summary_doc['solve']['stop_reason']}, converged={converged_flag}, "
                f"CD={final_f['CD']}, CL={final_f['CL']}, readback_ok=true"
            ),
        }
        final_result["starccm_summary"] = summary_doc
        final_result["readback_check"] = check
        res = run.succeed(final_result)
        manifest_doc = _write_manifest(run_dir, run_dir / "artifact_manifest.json")
        out = dict(res)
        out.update({
            "ok": True, "success": True, "solver": SOLVER_ID,
            "solver_label": SOLVER_LABEL, "template": params["template"],
            "job_id": run.job_id, "run_id": res.get("run_id") or run.run_id,
            "run_dir": str(run_dir), "status": "completed",
            "approval_required": True, "heavy_started": True,
            "approval": approval_summary,
            "ui_live_url": (ui_api.rstrip("/") + "/api/jobs/" + str(run.job_id)) if realtime else None,
            "ui_live_observations": len(state["ui_observations"]),
            "ui_error": state.get("ui_error"),
            "validation_level": "engineering_path_smoke_unvalidated",
            "limits": summary_doc["limits"],
        })
        # Automatic terminal default field slices for the legacy built-in
        # sphere route: the run is already finalized; a failure here only
        # appends an explicit unavailable marker to the job store.
        try:
            from cfdautopipe import starccm_field_slices as _SFS

            _writer = getattr(run, "writer", None)
            _auto = _SFS.auto_backfill_after_run(
                cfg, job_id=run.job_id,
                job_store_dir=(getattr(_writer, "store_dir", None)
                               if _writer is not None else None),
                run_dir=run_dir, sim_rel="external_sphere.sim",
                dimension=str(getattr(cfg, "dimension", "3d") or "3d"))
            if isinstance(_auto, Mapping) and isinstance(_auto.get("summary"), Mapping):
                out["field_slices"] = dict(_auto["summary"])
            out["field_slices_auto"] = {
                k: _auto.get(k) for k in
                ("enabled", "attempted", "status", "ok", "reason", "event_seq", "warning")
            }
            if _auto.get("warning"):
                LOGGER.warning("auto field slices: %s", _auto.get("warning"))
            elif _auto.get("status") in ("backfilled", "already_backfilled"):
                LOGGER.info("auto field slices: %s event_seq=%s",
                            _auto.get("status"), _auto.get("event_seq"))
        except Exception as exc:  # noqa: BLE001 - hook must never affect the finished run
            LOGGER.warning("auto field slices hook failed: %s: %s", type(exc).__name__, exc)
            out["field_slices_auto"] = {
                "enabled": None, "attempted": False, "status": "skipped",
                "ok": False, "reason": "hook_error",
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
        return out
    except BaseException as exc:  # noqa: BLE001
        LOGGER.error("STAR-CCM+ sphere route failed: %s: %s", type(exc).__name__, exc)
        partial = {
            "solver": SOLVER_ID, "solver_label": SOLVER_LABEL,
            "template": params["template"],
            "success": False, "ok": False, "status": "failed",
            "validation_level": "engineering_path_smoke_unvalidated",
            "approval": approval_summary,
            "error": f"{type(exc).__name__}: {exc}",
            "message": f"STAR-CCM+ 运行失败: {type(exc).__name__}: {exc}",
            "files": [str(p) for p in (
                (run_dir / "external_sphere.sim") if run_dir else None,
                (run_dir / "force_history.json") if run_dir else None,
                (run_dir / "macro_summary.properties") if run_dir else None,
                (run_dir / "starccm_stdout.txt") if run_dir else None,
                (run_dir / "readback_stdout.txt") if run_dir else None,
            ) if p and p.is_file()],
        }
        if run is not None and run_dir is not None:
            try:
                run.fail(f"{type(exc).__name__}: {exc}", result=partial)
                _write_manifest(run_dir, run_dir / "artifact_manifest.json")
            except Exception as exc2:  # noqa: BLE001
                LOGGER.error("run.fail also failed: %s: %s", type(exc2).__name__, exc2)
        out = dict(partial)
        if run is not None:
            out.update({"job_id": run.job_id, "run_id": run.run_id,
                        "run_dir": str(run_dir) if run_dir else None,
                        "approval": approval_summary})
        return out
