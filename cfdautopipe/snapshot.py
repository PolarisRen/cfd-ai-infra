"""Environment snapshot for reproducibility and traceability.

Records the Python/OS, key package versions, the detected ANSYS install and the
*simulation-relevant* environment variables so a result can be tied to the exact
setup that produced it. Written next to the run artifacts (``env_snapshot.json``).

Only an explicit allow-list of environment variables is captured (never API
keys, usernames or host names), so a snapshot is safe to attach to a report.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

_TRACKED_PACKAGES = (
    "ansys-fluent-core", "ansys-meshing-prime", "ansys-mechanical-core",
    "PyYAML", "mcp", "openai", "python-docx", "numpy", "pandas",
)

#: Environment variables worth recording (simulation environment only).
#: Prefixes are matched with ``str.startswith``; this is a strict allow-list, so
#: anything not listed here (OPENAI_API_KEY, USERNAME, COMPUTERNAME, ...) is
#: never written.
_ENV_ALLOW = (
    "ANSYSDIR",
    "AWP_ROOT",
    "PYFLUENT",
    "FLUENT",
    "ANSYS",
    "CUDA_VISIBLE_DEVICES",
    "OMP_NUM_THREADS",
)

#: Belt-and-braces: even if a future allow-list entry looks secret-like, drop it.
_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")

#: paths already snapshotted in this process (dedup ``ensure`` calls).
_WRITTEN: set = set()


def _safe_env() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name, value in os.environ.items():
        if not name.startswith(_ENV_ALLOW):
            continue
        if any(m in name.upper() for m in _SECRET_MARKERS):
            continue
        out[name] = value
    return out


def collect() -> Dict[str, Any]:
    """Collect a JSON-serialisable snapshot of the current environment."""
    data: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "executable": sys.executable,
    }
    try:
        from importlib.metadata import PackageNotFoundError, version

        pkgs: Dict[str, str] = {}
        for name in _TRACKED_PACKAGES:
            try:
                pkgs[name] = version(name)
            except PackageNotFoundError:
                continue
        data["packages"] = pkgs
    except Exception:  # noqa: BLE001
        data["packages"] = {}
    try:
        from cfdautopipe.envprobe import detect_latest

        inst = detect_latest()
        if inst is not None:
            data["ansys"] = {"version": inst.version, "root": inst.root}
    except Exception:  # noqa: BLE001
        pass
    data["env"] = _safe_env()
    return data


def write(path: Optional[str] = None) -> str:
    """Write the snapshot to ``path`` (unconditionally) and return it."""
    out = Path(path) if path else Path.cwd() / "env_snapshot.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(collect(), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    _WRITTEN.add(str(out.resolve()))
    return str(out)


def ensure(output_dir: Optional[str] = None) -> Optional[str]:
    """Write ``<output_dir>/env_snapshot.json`` once per process.

    Sunk to every run entry point (solve / mesh-chain / agent / artifacts) so
    *any* path leaves an environment record. Returns the path, or ``None`` if
    the directory could not be written.
    """
    if not output_dir:
        return None
    target = Path(output_dir) / "env_snapshot.json"
    key = str(target.resolve())
    if key in _WRITTEN:
        return str(target)
    try:
        return write(str(target))
    except OSError:
        return None


def summary_line() -> str:
    """One-line summary for logs/reports."""
    d = collect()
    ansys = (d.get("ansys") or {}).get("version", "n/a")
    return (f"python {d.get('python')} | ansys {ansys} | "
            f"{d.get('platform', '')}")
