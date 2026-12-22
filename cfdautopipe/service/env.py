"""Moved verbatim from the service monolith."""
from __future__ import annotations

import csv  # noqa: F401
import logging
import os  # noqa: F401
from pathlib import Path  # noqa: F401
from typing import Any, Dict, List, Optional, Sequence  # noqa: F401

from cfdautopipe.config import SimulationConfig  # noqa: F401

logger = logging.getLogger("cfdautopipe.service")


def _kernel_apps(root: str, version_label: str) -> Dict[str, str]:
    """Locate CAD-kernel executables (SpaceClaim/Discovery) for an install.

    Because these are found per release directory (``vNNN``), the matching
    release dir is re-derived from the root and compared by label.
    """
    from cfdautopipe.envprobe import _release_label, _version_dirs

    apps: Dict[str, str] = {}
    for rel in _version_dirs(root):
        if _release_label(rel) != version_label:
            continue
        for key, relpath in (
            ("scdm", ("scdm", "SpaceClaim.exe")),
            ("discovery", ("Discovery", "Discovery.exe")),
            ("workbench", ("Framework", "bin", "Win64", "RunWB2.exe")),
        ):
            cand = os.path.join(rel, *relpath)
            if os.path.isfile(cand) and key not in apps:
                apps[key] = cand
        break
    return apps


# ---------------------------------------------------------------------------
# Config <-> plain dict (used to render YAML from a typed config)
# ---------------------------------------------------------------------------




def detect_environment() -> List[Dict[str, Any]]:
    """Detect installed ANSYS products.

    Returns a list of records (never raises); each record is ready to be
    presented in the GUI step 1.
    """
    from cfdautopipe.envprobe import check_launchers, detect_installs

    records: List[Dict[str, Any]] = []
    for inst in detect_installs():
        # never-raise contract: one broken install must not abort detection
        try:
            apps = _kernel_apps(inst.root, inst.version)
            records.append(
                {
                    "version": inst.version,
                    "root": inst.root,
                    "source": inst.source,
                    "workbench": apps.get("workbench") or inst.workbench_exe,
                    "fluent": inst.fluent_gui_exe or inst.fluent_launcher_exe,
                    "scdm": apps.get("scdm"),
                    "discovery": apps.get("discovery"),
                    "checks": check_launchers(inst),
                    "has_workbench": inst.has_workbench,
                    "has_fluent": inst.has_fluent,
                }
            )
        except Exception:  # noqa: BLE001
            logger.exception("ANSYS install skipped (bad root): %s", inst.root)
    return records


# ---------------------------------------------------------------------------
# Step 3: mesh
# ---------------------------------------------------------------------------


