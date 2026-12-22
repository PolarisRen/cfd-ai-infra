"""Base report generation for the WebUI, and the literature boundary it must not contradict.

``cfdautopipe.report.write_report(cfg, fmt=...)`` needs only the cfg; the report module already
appends the "判断边界" section, so the boundary sentence is present by construction rather than by us
pasting it in. The generated file is still checked for it so a report that silently loses the
boundary is reported instead of being accepted.

``LITERATURE_NOTICE`` is asserted to be a sentence that already lives in ``cfdautopipe/report.py``, so the
UI cannot drift into promising something the pipeline refuses to do.
"""
from __future__ import annotations

from pathlib import Path

#: Must match the wording in cfdautopipe/report.py ("判断边界"). "占位" is written as 未实现, never as
#: 即将支持: the pipeline states plainly that no such comparison exists.
LITERATURE_NOTICE = "本系统不提供与文献/实验参考值的自动比对（未实现）。"


def reports_dir(project_path, run_dir=None) -> Path:
    """Where a generated report goes: the project's reports/, or the run dir if there is no project."""
    if project_path:
        d = Path(str(project_path)) / "reports"
    elif run_dir:
        d = Path(str(run_dir)) / "reports"
    else:
        d = Path("projects") / "webui_reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def generate_base_report(cfg, *, fmt: str = "docx", out_path=None) -> dict:
    """Write the standard report. Returns ``{"ok", "path", "message", "has_notice"}``."""
    from cfdautopipe import report as R

    try:
        path = R.write_report(cfg, path=str(out_path) if out_path else None, fmt=fmt)
    except Exception as exc:  # noqa: BLE001 - a report must never break the session
        return {"ok": False, "path": "", "has_notice": False,
                "message": f"{type(exc).__name__}: {exc}"}
    p = Path(str(path))
    return {"ok": p.is_file(), "path": str(p),
            "has_notice": _contains_notice(p),
            "message": "已生成" if p.is_file() else "生成后找不到文件"}


def _contains_notice(path) -> bool:
    """True when the file mentions the literature boundary. docx is zipped, so read its XML text."""
    try:
        p = Path(str(path))
        if not p.is_file():
            return False
        if p.suffix.lower() == ".docx":
            import zipfile

            with zipfile.ZipFile(p) as z:
                names = [n for n in z.namelist() if n.startswith("word/") and n.endswith(".xml")]
                blob = "".join(z.read(n).decode("utf-8", "replace") for n in names)
            return (("文献" in blob and "不提供" in blob)
                    or ("literature" in blob.lower()
                        and "does not perform automatic comparison" in blob))
        text = p.read_text(encoding="utf-8", errors="replace")
        return (("文献" in text and "不提供" in text)
                or ("literature" in text.lower()
                    and "does not perform automatic comparison" in text))
    except Exception:  # noqa: BLE001
        return False
