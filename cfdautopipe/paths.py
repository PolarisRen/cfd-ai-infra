"""Output-directory safety guard (fixture hygiene).

Incident 2026-09-25: a mesh-chain run wrote its generated config into
``tests/test_case/airfoil.yaml`` (a version-controlled fixture) because the
output dir resolved into the source tree. Any writeback path must fail closed
when its output dir is inside a git work tree and **not** gitignored.

Ignored areas (``output/``, ``projects/``, ``.tmp/``) and paths outside a git
work tree (e.g. temp dirs) are allowed. Any detection failure allows the write
(best-effort; never blocks offline use).
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

_MESSAGE = (
    "检测到输出目录指向源码树内（受版本管理）：{path}\n"
    "请在第②步显式指定 output_dir（例如 output/ 或仓库外的目录），"
    "避免回写覆盖源码或测试夹具。")


def centralized_data_root(repo_root) -> Path:
    """Project data root lives inside the workspace (``<repo>/data``).

    The project is self-contained and relocatable: copy/package the workspace
    and the data directory travels with it. ``CFDAUTOPIPE_DATA_ROOT`` or
    ``CFDAUTOPIPE_STORAGE_ROOT`` remain optional explicit overrides for unusual
    capacity constraints; no drive-letter scan or junction is required by
    default. Callers that need the physical path still get ``.resolve()``.
    """
    raw = os.environ.get("CFDAUTOPIPE_DATA_ROOT") or os.environ.get("CFDAUTOPIPE_STORAGE_ROOT")
    if raw:
        p = Path(raw)
        if p.name.lower() != "data":
            p = p / "data"
        return p.resolve()
    return (Path(repo_root) / "data").resolve()


def _git(args: list, cwd: Optional[str] = None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                          text=True, timeout=5)


def guard_output_dir(out_dir) -> Optional[str]:
    """Return a human error when ``out_dir`` is a non-ignored git path, else None.

    Resolves through the nearest existing ancestor so a not-yet-created output
    directory is still classified correctly.
    """
    try:
        p = Path(out_dir).resolve()
    except Exception:  # noqa: BLE001
        return None
    probe = p
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        top_r = _git(["rev-parse", "--show-toplevel"], cwd=str(probe))
        if top_r.returncode != 0:
            return None                      # not inside a git work tree
        top = top_r.stdout.strip()
        if not top:
            return None
        ign = _git(["check-ignore", "-q", str(p)], cwd=top)
        if ign.returncode == 0:
            return None                      # gitignored -> safe output area
        if ign.returncode == 1:
            return _MESSAGE.format(path=p)   # tracked / not ignored -> refuse
    except Exception:  # noqa: BLE001
        return None
    return None
