"""Small runtime resource guard for launching Fluent/ANSYS messing tasks.

Read-only OS queries; no process launching.  The guard prevents repeating the
    measured failure where the CAD/Discovery converter could not start because the
    system commit/pagefile was exhausted while C: was nearly full.  The data root
    defaults to the local workspace directory; it may be on any non-system drive
    (never C:) so temporary growth does not fill the OS drive silently.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _gb(value: int) -> float:
    return round(float(value) / 1024**3, 2)


def memory_report() -> Dict[str, Any]:
    """Physical + system commit free GB as exposed by MEMORYSTATUSEX."""
    if sys.platform != "win32":
        return {"available": False, "reason": "non-Windows"}
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    try:
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    if not ok:
        return {"available": False, "reason": "GlobalMemoryStatusEx failed"}
    return {
        "available": True,
        "load_pct": int(status.dwMemoryLoad),
        "total_phys_gb": _gb(status.ullTotalPhys),
        "free_phys_gb": _gb(status.ullAvailPhys),
        "total_commit_gb": _gb(status.ullTotalPageFile),
        "free_commit_gb": _gb(status.ullAvailPageFile),
    }


def disk_report() -> Dict[str, Dict[str, float]]:
    rows: Dict[str, Dict[str, float]] = {}
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = f"{letter}:"
        root = Path(drive + os.sep)
        try:
            if not root.exists():
                continue
            u = shutil.disk_usage(str(root))
            rows[drive] = {"free_gb": _gb(u.free), "total_gb": _gb(u.total)}
        except OSError:
            continue
    return rows


def resource_report(data_root: Path | None = None) -> Dict[str, Any]:
    mem = memory_report()
    disks = disk_report()
    data_drive = ""
    if data_root is not None:
        resolved = Path(data_root).resolve()
        data_drive = resolved.drive.upper()
    data_drive_non_system = bool(data_drive) and data_drive != "C:"
    return {
        "memory": mem,
        "disks": disks,
        "data_root": str(Path(data_root).resolve()) if data_root else "",
        "data_drive": data_drive,
        "data_drive_non_system": data_drive_non_system,
    }


def require_resources(
    data_root: Path | None = None,
    *,
    min_free_phys_gb: float = 4.0,
    min_free_commit_gb: float = 8.0,
    min_c_free_gb: float = 2.0,
    min_data_free_gb: float = 20.0,
) -> Dict[str, Any]:
    """Fail closed before launching if memory/C headroom is too small.

    Thresholds are deliberately conservative and can be adjusted by the caller;
    the returned report is written into probe manifests for reproducibility.
    """
    report = resource_report(data_root)
    mem = report["memory"]
    disks = report["disks"]
    problems = []
    if not mem.get("available"):
        problems.append("memory status unavailable")
    else:
        if mem["free_phys_gb"] < min_free_phys_gb:
            problems.append(f"free physical {mem['free_phys_gb']} GB < {min_free_phys_gb} GB")
        if mem["free_commit_gb"] < min_free_commit_gb:
            problems.append(f"free commit {mem['free_commit_gb']} GB < {min_free_commit_gb} GB")
    c_free = disks.get("C:", {}).get("free_gb")
    if c_free is None or c_free < min_c_free_gb:
        problems.append(f"C: free {c_free} GB < {min_c_free_gb} GB (pagefile/temp headroom)")
    drv = report.get("data_drive")
    if not drv or not report.get("data_drive_non_system"):
        problems.append(
            f"data root {report.get('data_root')} must be on a non-system drive (not C:)"
        )
    else:
        d_free = disks.get(drv, {}).get("free_gb")
        if d_free is None or d_free < min_data_free_gb:
            problems.append(f"{drv} free {d_free} GB < {min_data_free_gb} GB (data root headroom)")
    if problems:
        raise RuntimeError("insufficient resources before Fluent launch: " + "; ".join(problems))
    return report
