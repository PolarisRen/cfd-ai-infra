"""YAML save/create with the three guards. Moved verbatim out of ``webui/app.py``.

The guards, in order, because each prevents a different way of losing data:
  1 external change - ``expect_mtime`` compares for EQUALITY within 10 ms, not "newer than": a file
    restored from a backup, or copied over with an old timestamp, is still a file somebody else changed.
  2 backup - the current text is copied to ``<dir>/.bak/<name>.bak.<timestamp>`` before any write; if
    the backup fails, nothing is written at all.
  3 validation - the new text is written to a side file in the SAME directory (so relative geometry
    paths still resolve), parsed with the canonical loader, and only then replaces the original with
    os.replace. A config that does not load can therefore never land.

Why a separate module: these three functions are the only thing standing between an edit and a lost
config, and they are easier to keep honest when the file has no NiceGUI import in it. Their behaviour is
unchanged - the existing four tests import them through ``webui.app`` and still pass.
"""
from __future__ import annotations

import datetime
import os
from pathlib import Path

from cfdautopipe.config import load_and_validate

#: Backup directory name (hidden, beside the YAML; ``.gitignore`` ignores ``.bak/``).
BAK_DIRNAME = ".bak"


def validate_text(content: str, p: Path) -> tuple[bool, str]:
    """Write ``content`` beside ``p`` and let the canonical loader judge it."""
    p = Path(str(p))
    tmp = p.with_name(p.name + ".tmp_validate")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(content, encoding="utf-8")
        load_and_validate(str(tmp))
    except Exception as exc:  # noqa: BLE001 - any loader failure means "do not save"
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, f"配置解析失败，已拒绝保存：{type(exc).__name__}: {exc}"
    return True, str(tmp)


def create_yaml_text(path, content: str) -> tuple[bool, str]:
    """Create a NEW yaml after validating it; refuses if it already exists."""
    p = Path(str(path))
    if p.exists():
        return False, f"文件已存在，请用保存：{p}"
    ok, info = validate_text(content, p)
    if not ok:
        return False, info
    try:
        os.replace(info, p)
    except OSError as exc:
        try:
            Path(info).unlink()
        except OSError:
            pass
        return False, f"保存失败：{exc}"
    return True, f"已新建 {p}"


def save_yaml_text(path, content: str, *, expect_mtime: float | None = None):
    """Backup -> validate -> atomic replace. Returns ``(ok, message)``."""
    p = Path(str(path))
    if not p.is_file():
        return False, f"文件不存在：{p}"
    if expect_mtime is not None:
        try:
            if abs(p.stat().st_mtime - float(expect_mtime)) > 0.01:
                return False, ("文件在外部已被修改（编辑器打开后有人改过它）。"
                               "请重新载入后再保存。")
        except OSError as exc:
            return False, f"读取文件状态失败：{exc}"
    try:
        old_text = p.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"读取原文件失败：{exc}"

    try:
        bak = p.parent / BAK_DIRNAME
        bak.mkdir(exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        (bak / f"{p.name}.bak.{ts}").write_text(old_text, encoding="utf-8")
    except OSError as exc:
        return False, f"备份失败，已拒绝保存：{exc}"

    ok, info = validate_text(content, p)
    if not ok:
        return False, info
    try:
        os.replace(info, p)
    except OSError as exc:
        try:
            Path(info).unlink()
        except OSError:
            pass
        return False, f"保存失败：{exc}"
    return True, "已保存"
