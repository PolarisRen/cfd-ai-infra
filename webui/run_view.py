"""Pure run-result aggregation for the WebUI.

The UI should not have to know whether a value came from ``run.json`` (new runs),
``*.result.json`` (legacy runs), or a report path buried in a file list.  These helpers
turn a run directory into one small, predictable dict and a download URL; both are
testable without NiceGUI or a browser.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote

from webui.projects import read_run_json

#: URL prefix mounted by ``webui.app`` for ``projects/``.
RUNS_MOUNT = "/runs"


def _number(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _newest_json(paths) -> Dict[str, Any]:
    files = sorted((p for p in paths if p.is_file()),
                   key=lambda p: p.stat().st_mtime)
    if not files:
        return {}
    try:
        data = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _result_from_disk(run_dir: Path, out_dir: Optional[Path]) -> Dict[str, Any]:
    candidates = []
    if out_dir:
        candidates.extend(out_dir.glob("*.result.json"))
    candidates.extend(run_dir.glob("*.result.json"))
    return _newest_json(candidates)


def _find_report(run_dir: Path, record: Dict[str, Any],
                 project_path: Optional[Path],
                 result: Optional[Dict[str, Any]] = None) -> str:
    saved = record.get("report")
    if isinstance(saved, dict) and saved.get("path"):
        p = Path(str(saved["path"]))
        if p.is_file():
            return str(p)

    # Legacy result.json often lists the generated report in ``files``.
    for source in (record, result or {}):
        for raw in source.get("files") or []:
            p = Path(str(raw))
            if p.suffix.lower() == ".docx" and p.is_file():
                return str(p)

    for pattern_dir in (run_dir, run_dir / "reports"):
        if pattern_dir.is_dir():
            docs = sorted(pattern_dir.glob("*.docx"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            if docs and docs[0].is_file():
                return str(docs[0])

    if project_path:
        docs = sorted((project_path / "reports").glob("*.docx"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        if docs and docs[0].is_file():
            return str(docs[0])
    return ""


def summarize_run(run_dir, *, project_path=None) -> Dict[str, Any]:
    """Return one normalized run summary; never raises for missing files.

    Keys are intentionally UI-friendly: ``CL``, ``CD``, ``LD``, ``converged``,
    ``iterations``, ``report_path``, ``report_available``, ``name``, ``status``.
    Legacy runs fall back to the newest ``*.result.json`` and its ``files`` list.
    """
    rd = Path(str(run_dir))
    project = Path(str(project_path)) if project_path else None
    record = read_run_json(rd)
    out_raw = record.get("out_dir") or ""
    out_dir = Path(str(out_raw)) if out_raw else None
    result = record.get("result")
    if not isinstance(result, dict) or not result:
        result = _result_from_disk(rd, out_dir)
    result = result if isinstance(result, dict) else {}

    cl = _number(result.get("CL"))
    cd = _number(result.get("CD"))
    ld = _number(result.get("LD"))
    if ld is None and cl is not None and cd not in (None, 0):
        ld = cl / cd

    report_path = _find_report(rd, record, project, result)
    report_scope = ""
    if report_path:
        try:
            _rp = Path(report_path).resolve()
            report_scope = "run" if _rp.is_relative_to(rd.resolve()) else "project"
        except (OSError, ValueError):
            report_scope = ""
    return {
        "run_dir": str(rd),
        "name": str(record.get("name") or rd.name),
        "status": str(record.get("status") or "?"),
        "CL": cl,
        "CD": cd,
        "LD": ld,
        "converged": result.get("converged"),
        "iterations": result.get("iterations"),
        "max_iterations": result.get("max_iterations"),
        "forces_complete": result.get("forces_complete"),
        "simulated": bool(result.get("simulated")),
        "output_dir": str(out_dir) if out_dir else "",
        "report_path": report_path,
        "report_scope": report_scope,
        "report_available": bool(report_path),
        "simulated": bool(result.get("simulated") or record.get("simulated")),
        "updated": record.get("updated") or "",
    }


def report_url(report_path, projects_root) -> str:
    """Map a report under ``projects/`` to the existing ``/runs`` route.

    Empty string means "not downloadable" (missing file, outside the mount, or
    traversal).  Callers must disable the button rather than showing a dead link.
    """
    if not report_path:
        return ""
    root = Path(str(projects_root)).resolve()
    target = Path(str(report_path)).resolve()
    if not target.is_file():
        return ""
    try:
        rel = target.relative_to(root)
    except ValueError:
        return ""
    return f"{RUNS_MOUNT}/{quote(rel.as_posix())}"
