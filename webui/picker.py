"""A server-side file picker: browse drives and folders, click a file, get its path.

Why not the browser's file dialog
    A browser cannot hand the server a local path - that is a security boundary, not a missing feature.
    The alternative that keeps the "no browser upload" rule is to browse the SERVER's filesystem, which
    on a single-user workstation is the operator's own machine.

``open_in_explorer`` is a convenience, not the picker: the browser cannot receive what the operator
selects in Explorer, so the path is still chosen here and handed back to the page.
"""
from __future__ import annotations

import os
import string
import subprocess
import sys
from pathlib import Path

#: Extensions worth showing first; the picker still lists everything.
INTERESTING = {".scdoc", ".scdocx", ".step", ".stp", ".x_t", ".xt", ".iges", ".igs",
               ".msh", ".msh.h5", ".cas", ".cas.h5", ".yaml", ".yml"}


def list_drives() -> list:
    """Roots to start from: every drive letter that exists, plus the repository root."""
    out = []
    if sys.platform == "win32":
        for letter in string.ascii_uppercase:
            root = Path(f"{letter}:\\")
            try:
                if root.exists():
                    out.append(str(root))
            except OSError:
                continue
    else:
        out = ["/"]
    return out


def list_dir(path) -> dict:
    """``{"path", "dirs", "files", "error"}`` for one directory.

    Unreadable entries are skipped rather than failing the listing: a folder with a permission problem
    must not make the picker unusable for its siblings.
    """
    p = Path(str(path)).expanduser()
    result = {"path": str(p), "dirs": [], "files": [], "error": ""}
    try:
        if not p.is_dir():
            result["error"] = f"不是目录：{p}"
            return result
        for entry in sorted(p.iterdir(), key=lambda e: e.name.lower()):
            try:
                if entry.is_dir():
                    result["dirs"].append(entry.name)
                elif entry.is_file():
                    result["files"].append(entry.name)
            except OSError:
                continue
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def parent_of(path) -> str:
    p = Path(str(path))
    try:
        if p.is_dir():
            up = p.parent
        else:
            up = p.parent
        return str(up if up != p else p)
    except OSError:
        return str(p)


def is_probably_data_file(name: str) -> bool:
    low = str(name).lower()
    return any(low.endswith(ext) for ext in INTERESTING)


def resolve_selection(current_dir, name) -> str:
    """Join a clicked name onto the current directory, or return an absolute path unchanged."""
    n = Path(str(name)).expanduser()
    if n.is_absolute():
        return str(n)
    return str(Path(str(current_dir)) / str(name))


def open_in_explorer(path) -> dict:
    """Reveal ``path`` in the OS file manager (Windows: highlight the file).

    Local convenience only - it cannot feed a selection back into the page, and on a non-Windows host
    it does nothing useful, so it reports rather than pretends.
    """
    p = Path(str(path)).expanduser()
    if not p.exists():
        return {"ok": False, "message": f"路径不存在：{p}"}
    try:
        if sys.platform == "win32":
            if p.is_dir():
                subprocess.Popen(["explorer", str(p)])
            else:
                subprocess.Popen(["explorer", "/select,", str(p)])
            return {"ok": True, "message": f"已在资源管理器中打开：{p}"}
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)])
            return {"ok": True, "message": f"已在 Finder 中打开：{p}"}
        subprocess.Popen(["xdg-open", str(p.parent)])
        return {"ok": True, "message": f"已打开所在目录：{p.parent}"}
    except Exception as exc:  # noqa: BLE001 - a convenience must never raise
        return {"ok": False, "message": f"打开失败：{type(exc).__name__}: {exc}"}

#: Extensions a run can actually start from.
MODEL_EXTS = (".scdoc", ".scdocx", ".scd", ".step", ".stp", ".x_t", ".xt", ".iges", ".igs",
              ".msh", ".msh.h5", ".cas", ".cas.h5")


def validate_model(path) -> dict:
    """``{"ok", "message", "path", "bytes"}`` for a candidate physical model.

    The local GUI validated its inputs before a run; the WebUI used to accept anything and let Fluent
    fail later with "geometry not found". This is the check that belongs at the point of entry.
    """
    raw = str(path or "").strip()
    if not raw:
        return {"ok": False, "message": "还没有选择物理模型", "path": "", "bytes": 0}
    p = Path(raw).expanduser()
    try:
        if not p.exists():
            return {"ok": False, "message": f"路径不存在：{p}", "path": str(p), "bytes": 0}
        if p.is_dir():
            return {"ok": False, "message": f"这是一个目录，不是文件：{p}",
                    "path": str(p), "bytes": 0}
        low = p.name.lower()
        if not any(low.endswith(ext) for ext in MODEL_EXTS):
            return {"ok": False,
                    "message": f"后缀不在可识别范围内（{', '.join(MODEL_EXTS)}）：{p.name}",
                    "path": str(p), "bytes": 0}
        size = p.stat().st_size
        if size <= 0:
            return {"ok": False, "message": f"文件为空：{p}", "path": str(p), "bytes": 0}
    except OSError as exc:
        return {"ok": False, "message": f"读取失败：{exc}", "path": str(p), "bytes": 0}
    return {"ok": True, "message": f"模型可用（{p.name}，{size / 1e6:.1f} MB）",
            "path": str(p.resolve()), "bytes": size}
