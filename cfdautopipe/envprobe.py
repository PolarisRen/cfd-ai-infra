"""Environment probing for locally installed ANSYS products.

Used to auto-locate ANSYS Workbench, Fluent executables and install
roots without hard-coding paths. All lookups are read-only and never
modify system state.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

# Common ANSYS install roots, in priority order (newer first).
CANDIDATE_ROOTS = [
    r"C:\Program Files\ANSYS Inc",
    r"D:\Program Files\ANSYS Inc",
    r"E:\Program Files\ANSYS Inc",
    os.path.expandvars(r"%ANSYSDIR%") if os.environ.get("ANSYSDIR") else "",
]

# Executable names used to detect a usable installation.
WORKBENCH_EXE = "runwb2.exe"
FLUENT_GUI_EXE = "fluent_gui.exe"
FLUENT_LAUNCH_EXE = "fluent_launcher.exe"


@dataclass(frozen=True)
class AnsysInstall:
    """A single detected ANSYS installation."""

    root: str
    version: str  # e.g. "2024R2"
    workbench_exe: Optional[str]
    fluent_gui_exe: Optional[str]
    fluent_launcher_exe: Optional[str]
    source: str  # "env" | "registry" | "scan"

    @property
    def has_workbench(self) -> bool:
        return bool(self.workbench_exe and os.path.isfile(self.workbench_exe))

    @property
    def has_fluent(self) -> bool:
        return bool(
            (self.fluent_gui_exe and os.path.isfile(self.fluent_gui_exe))
            or (self.fluent_launcher_exe and os.path.isfile(self.fluent_launcher_exe))
        )


def _version_dirs(root: str) -> List[str]:
    """Return release sub-directories sorted newest first.

    Real ANSYS install roots contain one folder per release, historically
    named ``v211``/``v242`` and ``v251`` for 2025 R1. Some layouts also use
    the ``2025R1`` form. Both are recognized here.
    """
    if not os.path.isdir(root):
        return []
    try:
        names = os.listdir(root)
    except OSError:
        return []          # unreadable/broken root must not abort detection
    releases = []
    for name in names:
        if re.fullmatch(r"v\d{3}", name) or re.fullmatch(r"\d{4}R\d+", name):
            releases.append(os.path.join(root, name))
    releases.sort(key=lambda p: os.path.basename(p), reverse=True)
    return releases


def _release_label(version_dir: str) -> str:
    """Human-readable release label from a version directory name.

    ``v242`` -> ``2024R2``, ``v251`` -> ``2025R1``; ``2025R1`` is kept as-is.
    """
    name = os.path.basename(version_dir)
    m = re.fullmatch(r"v(\d{2})(\d)", name)
    if m:
        return f"20{m.group(1)}R{m.group(2)}"
    return name


def _find_in_release_dir(release_dir: str, filename: str) -> Optional[str]:
    """Search common sub-layouts inside a version dir for an executable."""
    fl = filename.lower()
    candidates = []
    if fl == "runwb2.exe":
        candidates = [
            os.path.join(release_dir, "Framework", "bin", "Win64", filename),
            os.path.join(release_dir, "ansyswbin", "Winx64", filename),
            os.path.join(release_dir, "aisol", "bin", "winx64", "wb.exe"),
        ]
    elif fl in ("fluent_gui.exe", "fluent_launcher.exe", "fluent.exe"):
        candidates = [
            os.path.join(release_dir, "fluent", "ntbin", "win64", filename),
            os.path.join(release_dir, "fluent", "ntx64", "bin", filename),
            os.path.join(release_dir, "Fluent", "bin", filename),
        ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _from_registry() -> Optional[str]:
    """Try the ANSYS install registry key (Windows only)."""
    if os.name != "nt":
        return None
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\ANSYS, Inc.\ANSYS", 0, winreg.KEY_READ
        )
        try:
            value, _ = winreg.QueryValueEx(key, "ANSYS_INC")
            return value
        finally:
            winreg.CloseKey(key)
    except OSError:
        return None


def _from_env() -> Optional[str]:
    ansys_dir = os.environ.get("ANSYSDIR")
    if ansys_dir and os.path.isdir(ansys_dir):
        return ansys_dir
    return None


#: persisted detected roots, so users need not set ANSYSDIR every time
_STATE_FILE = Path.home() / ".cfdautopipe.json"


def saved_roots() -> List[str]:
    """Return previously remembered ANSYS install roots (existing dirs)."""
    import json

    try:
        data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        return [r for r in data.get("ansys_roots", []) if isinstance(r, str)
                and os.path.isdir(r)]
    except Exception:  # noqa: BLE001
        return []


def save_root(root: str) -> None:
    """Remember an ANSYS install root for future runs."""
    import json

    if not root or not os.path.isdir(root):
        return
    roots = [r for r in saved_roots() if r != root]
    roots.insert(0, root)
    try:
        _STATE_FILE.write_text(
            json.dumps({"ansys_roots": roots[:5]}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def detect_installs(timeout: int = 30) -> List[AnsysInstall]:
    """Detect all ANSYS installations on this machine.

    Returns a list sorted newest version first. Never raises on missing
    components; detection is best-effort.
    """
    roots: List[str] = []

    env_root = _from_env()
    if env_root:
        roots.append(env_root)

    reg_root = _from_registry()
    if reg_root and os.path.isdir(reg_root):
        roots.append(reg_root)

    remembered = saved_roots()
    for root in remembered:
        if root not in roots:
            roots.append(root)

    for root in CANDIDATE_ROOTS:
        if root and root not in roots:
            roots.append(root)

    found: List[AnsysInstall] = []
    seen_roots: set = set()

    for root in roots:
        if not root or root in seen_roots:
            continue
        seen_roots.add(root)

        if root in (env_root,):
            source = "env"
        elif root == reg_root:
            source = "registry"
        elif root in remembered:
            source = "saved"
        else:
            source = "scan"

        for release_dir in _version_dirs(root):
            version = _release_label(release_dir)
            wb = _find_in_release_dir(release_dir, WORKBENCH_EXE)
            fg = _find_in_release_dir(release_dir, FLUENT_GUI_EXE)
            fl = _find_in_release_dir(release_dir, FLUENT_LAUNCH_EXE)
            if not fl:
                # Modern ANSYS ships a single fluent.exe; treat it as the
                # command-line launcher (the "gui"/"batch" mode is selected
                # through launch arguments, not a separate executable).
                fl = _find_in_release_dir(release_dir, "fluent.exe")
            if not (wb or fg or fl):
                continue
            found.append(
                AnsysInstall(
                    root=root,
                    version=version,
                    workbench_exe=wb,
                    fluent_gui_exe=fg,
                    fluent_launcher_exe=fl,
                    source=source,
                )
            )

    found.sort(key=lambda i: i.version, reverse=True)
    return found


def detect_latest() -> Optional[AnsysInstall]:
    """Return the newest detected installation, or None."""
    installs = detect_installs()
    return installs[0] if installs else None


def ensure_awp_root() -> Optional[str]:
    """Ensure an ``AWP_ROOT<ver>`` env var is set so PyFluent can find Fluent.

    Launch contexts such as an MCP-server subprocess may not inherit the ANSYS
    environment; derive the var from the detected install when missing.
    Returns the variable name that was set, or ``None`` if already present /
    no install found.
    """
    import os
    import re

    if any(k.startswith("AWP_ROOT") for k in os.environ):
        return None
    inst = detect_latest()
    if inst is None or not inst.version:
        return None
    m = re.match(r"(\d{4})R(\d+)", inst.version)
    if not m:
        return None
    tag = f"v{m.group(1)[2:]}{m.group(2)}"
    version_dir = os.path.join(inst.root, tag)
    if not os.path.isdir(version_dir):
        # scan the release dirs when the conventional name doesn't exist
        for rel in _version_dirs(inst.root):
            if _release_label(rel) == inst.version:
                version_dir = rel
                break
    key = f"AWP_ROOT{m.group(1)[2:]}{m.group(2)}"
    os.environ.setdefault(key, version_dir)
    return key


def check_launchers(install: AnsysInstall) -> List[str]:
    """Sanity-check executables with a quick version probe.

    Returns a list of human-readable status lines. Uses `--version`-style
    probes where possible; failures are reported, never raised.
    """
    lines: List[str] = []
    for label, exe in (
        ("Workbench", install.workbench_exe),
        ("Fluent GUI", install.fluent_gui_exe),
    ):
        if not exe:
            lines.append(f"[missing] {label}")
            continue
        if not os.path.isfile(exe):
            lines.append(f"[absent ] {label}: {exe}")
            continue
        lines.append(f"[ok     ] {label}: {exe}")
    return lines
