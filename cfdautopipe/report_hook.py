"""Outer optional-report trigger (CLI / demo entrypoints).

The solver core (``cfdautopipe.service.solve``) never imports this module and
never writes a report.  Entrypoints call :func:`attach_optional_report` only
after ``service.execute`` has returned a solver result.  Report generation is
best-effort and never changes the solve success/exit classification; failures
are recorded in ``result["auto_report"]`` and logged, while explicit report
commands keep reporting their own errors directly.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("cfdautopipe.report_hook")

_REPORT_CONTEXT_ENGINES = frozenset({
    "report_context", "report-context", "reportcontext", "builtin_markdown", "v2",
})
_LEGACY_ENGINES = frozenset({"legacy", "legacy_markdown", "legacy-markdown", "default", ""})


def _summary_error_text(summary: Dict[str, Any]) -> str:
    parts = []
    for e in summary.get("errors") or []:
        if isinstance(e, dict):
            code = str(e.get("code") or "").strip()
            msg = str(e.get("message") or "").strip()
            parts.append(f"{code}: {msg}" if code and msg else (msg or code))
        elif e:
            parts.append(str(e))
    return "; ".join(p for p in parts[:4] if p) or str(summary.get("status") or "report export failed")


def _attach_report_context_report(cfg: Any, result: Dict[str, Any], info: Dict[str, Any],
                                  *, plan: Any = None,
                                  stability_result: Any = None,
                                  saturation: Any = None,
                                  saturation_stats: Any = None,
                                  saturation_evidence: Any = None,
                                  language: str = "zh") -> Dict[str, Any]:
    """Explicit opt-in branch: built-in Markdown exporter over ReportContext.

    Runs only after the solver returned; failures are captured in
    ``result["auto_report"]`` and never change solve success/exit state.
    Output is always a fresh file: the exporter never overwrites existing files.
    """
    info["engine"] = "report_context"
    try:
        snapshot_path = result.get("snapshot_path")
        if not snapshot_path or not Path(str(snapshot_path)).is_file():
            raise FileNotFoundError(
                f"result snapshot not available for report_context report: {snapshot_path!r}")
        from cfdautopipe import report_service as _rs

        summary = _rs.export_report_files(
            [str(snapshot_path)],
            plan=plan,
            stability_result=stability_result,
            saturation=saturation,
            saturation_stats=saturation_stats,
            saturation_evidence=saturation_evidence,
            output=None,
            manifest=None,
            output_dir=str(getattr(cfg, "output_dir", "") or "output"),
            write_manifest=True,
            language=language,
        )
        ok = bool(summary.get("ok"))
        output = summary.get("output")
        info.update({
            "ok": ok,
            "files": [output] if ok and output else [],
            "error": "" if ok else _summary_error_text(summary),
            "status": summary.get("status"),
            "context_status": summary.get("context_status"),
            "context_hash": summary.get("context_hash"),
            "output": output,
            "manifest_path": summary.get("manifest_path"),
            "warnings": list(summary.get("warnings") or []),
        })
        if ok and output:
            files = list(result.get("files") or [])
            if output not in files:
                files.append(str(output))
            result["files"] = files
            logger.info("optional report_context report generated (%s)", output)
        else:
            logger.warning("optional report_context report failed (non-fatal): %s",
                           info.get("error"))
    except Exception as exc:  # noqa: BLE001 - report must never fail the solve
        info.update({
            "ok": False,
            "files": [],
            "error": f"{type(exc).__name__}: {exc}",
        })
        logger.warning("optional report_context report failed (non-fatal): %s", exc)
    result["auto_report"] = info
    return result


def attach_optional_report(cfg: Any, result: Dict[str, Any],
                           auto_report: Optional[bool] = None, *,
                           engine: Optional[str] = None,
                           plan: Any = None,
                           stability_result: Any = None,
                           saturation: Any = None,
                           saturation_stats: Any = None,
                           saturation_evidence: Any = None,
                           language: Optional[str] = None) -> Dict[str, Any]:
    """Optionally write the configured report after a completed solver call.

    ``auto_report=None`` follows ``cfg.report.auto`` (the historical default);
    explicit ``False`` disables it; ``True`` requests it.  Missing report
    dependencies / template failures are captured as
    ``result["auto_report"] = {"requested": True, "ok": False, "error": ...}``
    without flipping ``result["success"]``.

    ``engine`` is an explicit opt-in: ``None``/``"legacy"`` keeps the
    historical ``report.py`` behavior unchanged.  ``"report_context"`` routes
    to :func:`cfdautopipe.report_service.export_report_files` and exports a
    fresh built-in Markdown report + manifest from ``result["snapshot_path"]``.
    Optional ``plan`` / ``stability_result`` are forwarded only in that mode.
    ``language`` (``"zh"``/``"en"``) overrides ``cfg.report.language``; when
    omitted the configured report language (default ``"zh"``) is used.
    """
    if not isinstance(result, dict):
        return result
    rc = getattr(cfg, "report", None)
    if auto_report is None:
        enabled = bool(rc.auto) if rc is not None and hasattr(rc, "auto") else True
    else:
        enabled = bool(auto_report)
    info: Dict[str, Any] = {
        "requested": bool(enabled),
        "ok": None,
        "files": [],
        "error": "",
    }
    if not enabled:
        result["auto_report"] = info
        return result

    from cfdautopipe.report_i18n import normalize_language

    configured_language = "zh"
    if rc is not None and hasattr(rc, "language"):
        configured_language = rc.language
    try:
        report_language = normalize_language(
            language if language is not None else configured_language)
    except ValueError as exc:
        info.update({"ok": False, "files": [], "error": f"ValueError: {exc}"})
        result["auto_report"] = info
        logger.warning("optional report failed (non-fatal): %s", info["error"])
        return result

    engine_name = str(engine if engine is not None
                      else getattr(rc, "engine", "legacy") or "legacy").strip().lower()
    if engine_name in _REPORT_CONTEXT_ENGINES:
        if saturation is None:
            saturation = result.get("saturation")
        if saturation_stats is None:
            saturation_stats = result.get("saturation_stats")
        if saturation_evidence is None:
            saturation_evidence = result.get("saturation_evidence")
        return _attach_report_context_report(
            cfg, result, info, plan=plan, stability_result=stability_result,
            saturation=saturation, saturation_stats=saturation_stats,
            saturation_evidence=saturation_evidence,
            language=report_language)
    if engine_name not in _LEGACY_ENGINES:
        info.update({
            "ok": False,
            "files": [],
            "error": f"ValueError: unknown report engine {engine_name!r}",
        })
        result["auto_report"] = info
        logger.warning("optional report failed (non-fatal): %s", info["error"])
        return result

    raw_fmt = getattr(rc, "format", "docx") if rc is not None else "docx"
    fmt = str(raw_fmt or "docx")
    fmts = ["md", "docx"] if fmt == "both" else [fmt]
    generated = []
    try:
        from cfdautopipe import report as _rpt

        status = "success" if result.get("success") else "failed"
        message = str(result.get("message", "") or "")
        for one_fmt in fmts:
            generated.append(str(_rpt.write_report(
                cfg, fmt=one_fmt, status=status, message=message,
                language=report_language)))
        files = list(result.get("files") or [])
        files.extend(generated)
        result["files"] = files
        info.update({"ok": True, "files": generated, "error": ""})
        logger.info("optional report generated (%s)", ", ".join(generated))
    except Exception as exc:  # noqa: BLE001 - report must never fail the solve
        if generated:
            files = list(result.get("files") or [])
            files.extend(generated)
            result["files"] = files
        info.update({
            "ok": False,
            "files": generated,
            "error": f"{type(exc).__name__}: {exc}",
        })
        logger.warning("optional report failed (non-fatal): %s", exc)
    result["auto_report"] = info
    return result
