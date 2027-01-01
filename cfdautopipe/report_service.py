"""Explicit on-demand report export facade (outer wiring layer).

This is the *outer* entry point that connects the read-only
:mod:`cfdautopipe.report_context` builder with the built-in
:mod:`cfdautopipe.report_exporters` exporters (Markdown default, DOCX via
``exporter="docx"``).  It is pure offline code: it
never imports Fluent/solver/stability modules, never launches a solver and
never mutates its inputs (snapshot/plan/stability files or mappings).

Public library entrypoint
-------------------------
``export_report_files(snapshots, *, plan=None, stability_result=None,
output=None, manifest=None, output_dir=None, run_dir=None,
write_manifest=True, exporter=..., language=None, lang=None, context_case_id=None,
generated_at=None, aggregates=None, snapshot_errors=None,
embed_figures=False, figure_base_dir=None) -> dict``

* ``snapshots`` accepts a snapshot mapping, a snapshot file path, a run output
  directory (all ``*_result_snapshot*.json`` files directly inside it are
  picked up, sorted by name), or a mixed list/tuple of those.  Directories are
  NOT searched recursively.  ``run_dir`` is an optional convenience alias
  appended to ``snapshots``.
* ``plan`` / ``stability_result`` are optional mapping or JSON/YAML/JSON file
  paths forwarded to the builder.  Missing files / malformed JSON / invalid
  schema degrade to structured context errors (FAIL/WARN), NOT_RUN/null values
  and are never silently ignored or fabricated.
* ``output`` is the report path.  When omitted, a fresh
  ``<case>_report_<UTC timestamp>.<md|docx>`` file is created in ``output_dir`` (or
  next to the snapshot input when that is a file/directory, else the current
  directory).  An existing explicit output path is refused.
* ``manifest`` is an optional manifest path.  When omitted and
  ``write_manifest`` is true, a fresh ``<output stem>.manifest.json`` next to
  the report is written.  ``write_manifest=False`` skips the manifest file
  (the manifest dictionary is still returned).  An existing explicit manifest
  path is refused.
* **No-clobber:** newly created output/manifest files are reserved with
  ``O_CREAT|O_EXCL``; auto-generated names get a numeric suffix on collision.
  Zero-byte reservations left behind by a failed export are removed.
* Without an explicit ``generated_at`` both the context and the manifest use
  their own current UTC timestamp.  Passing a fixed ``generated_at`` makes
  exports reproducible (the context_hash itself always excludes timestamps).
* ``embed_figures=True`` is DOCX-only (other exporters fail explicitly with
  ``figure_embedding_unsupported``).  It validates declared figure files
  (relative paths resolve against ``figure_base_dir``) and declared SHA-256,
  embeds verified raster images with a numbered caption directly after each
  image, and records ``figure_embedding`` in the manifest.  Default is off.

Returned summary (always JSON-compatible, never raises for bad inputs)::

    {
      "ok": bool,                 # True iff the report file (and requested manifest) exported
      "status": "completed" | "completed_with_warnings" | "failed",
      "context_status": "PASS" | "WARN" | "FAIL" | "NOT_RUN" | None,
      "context_hash": str | None,
      "output": str | None,       # path of the written Markdown or DOCX report
      "output_sha256": str | None,
      "output_bytes": int | None,
      "language": "zh" | "en" | None,
      "manifest_path": str | None,
      "manifest": dict | None,    # full manifest (same dict as written to manifest_path)
      "errors": [...],            # export errors + context errors (structured dicts)
      "warnings": [...],          # manifest warnings + context warnings
      "context_errors": [...],
      "context_warnings": [...],
    }

``ok`` reflects whether the report export succeeded; a report documenting a
FAIL/WARN/NOT_RUN context is still a successful export
(``status="completed_with_warnings"``) and carries the context errors in
``errors``/``context_errors`` together with ``context_status``.

CLI entrypoint: ``python -m cfdautopipe report-export ...``.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe import report_context as _rc
from cfdautopipe import report_exporters as _re

#: Values accepted by the ``engine`` option of the outer report hook.
REPORT_CONTEXT_ENGINE = "report_context"
LEGACY_ENGINE = "legacy"

_SNAPSHOT_NAME_RE = re.compile(r"result_snapshot(?:\.[^/\\]+)?\.json$", re.IGNORECASE)
_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _stamp_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _safe_filename_part(value: Any, default: str = "study") -> str:
    s = _INVALID_FILENAME_RE.sub("_", str(value if value is not None else ""))
    s = re.sub(r"\s+", "_", s).strip(" ._")
    return (s[:80] or default)


def _summary_base() -> Dict[str, Any]:
    return {
        "ok": False,
        "status": "failed",
        "context_status": None,
        "context_hash": None,
        "output": None,
        "output_sha256": None,
        "output_bytes": None,
        "language": None,
        "manifest_path": None,
        "manifest": None,
        "errors": [],
        "warnings": [],
        "context_errors": [],
        "context_warnings": [],
        "evidence": None,
    }


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"code": str(code), "message": str(message)}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def _attach_context_feedback(summary: Dict[str, Any], ctx: Mapping[str, Any]) -> None:
    summary["context_status"] = ctx.get("status")
    summary["context_hash"] = ctx.get("context_hash")
    c_errs = [e for e in (ctx.get("errors") or []) if isinstance(e, Mapping)]
    c_warns = list(ctx.get("warnings") or [])
    summary["context_errors"] = c_errs
    summary["context_warnings"] = c_warns
    summary["errors"].extend(c_errs)
    summary["warnings"].extend(c_warns)


def _discover_snapshots(directory: Path) -> List[str]:
    """Return snapshot files directly inside ``directory`` (no recursion)."""
    try:
        children = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [str(p) for p in children
            if p.is_file() and _SNAPSHOT_NAME_RE.search(p.name)]


def _expand_snapshot_inputs(snapshots: Any, run_dir: Any = None) -> Tuple[List[Any], List[Path]]:
    """Normalize input specs to builder entries, expanding run-directory inputs.

    Returns ``(entries, base_dirs)`` where ``base_dirs`` are path hints for a
    default output location (never used for reading/writing anything else).
    """
    raw: List[Any] = []
    if snapshots is None:
        pass
    elif isinstance(snapshots, (Mapping, str, os.PathLike)):
        raw.append(snapshots)
    else:
        try:
            raw.extend(list(snapshots))
        except TypeError:
            raw.append(snapshots)
    if run_dir is not None:
        if isinstance(run_dir, (str, os.PathLike)):
            raw.append(run_dir)
        else:
            try:
                raw.extend(list(run_dir))
            except TypeError:
                raw.append(run_dir)

    entries: List[Any] = []
    base_dirs: List[Path] = []
    for item in raw:
        if isinstance(item, (str, os.PathLike)):
            p = Path(item)
            if p.is_dir():
                base_dirs.append(p)
                found = _discover_snapshots(p)
                if found:
                    entries.extend(found)
                else:
                    entries.append({
                        "kind": "snapshot_error",
                        "path": str(p),
                        "error": (f"no result snapshot files (*_result_snapshot.json / "
                                  f"*_result_snapshot.<token>.json) found in directory: {p}"),
                    })
            else:
                entries.append(str(p))
                if p.parent != Path("") and p.parent.exists():
                    base_dirs.append(p.parent)
        else:
            entries.append(item)
    return entries, base_dirs


def _reserve_new(path: Path, kind: str) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    """Atomically create an empty placeholder for a brand-new output file."""
    try:
        if path.exists() or path.is_symlink():
            return None, _err(f"{kind}_exists",
                              f"refusing to overwrite existing {kind}: {path}", path=str(path))
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, _err(f"{kind}_write_failed",
                          f"cannot prepare directory for {kind} {path}: "
                          f"{type(exc).__name__}: {exc}", path=str(path))
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        return None, _err(f"{kind}_exists",
                          f"refusing to overwrite existing {kind}: {path}", path=str(path))
    except OSError as exc:
        return None, _err(f"{kind}_write_failed",
                          f"cannot create {kind} {path}: {type(exc).__name__}: {exc}",
                          path=str(path))
    try:
        os.close(fd)
    except OSError:
        pass
    return path, None


def _reserve_unique(path: Path, kind: str) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    """Reserve ``path`` or the first free ``<stem>_N<suffix>`` variant."""
    last_err: Optional[Dict[str, Any]] = None
    for i in range(0, 1000):
        cand = path if i == 0 else path.with_name(f"{path.stem}_{i + 1}{path.suffix}")
        res, err = _reserve_new(cand, kind)
        if res is not None:
            return res, None
        last_err = err
        if not (err and str(err.get("code")) == f"{kind}_exists"):
            return None, err
    return None, last_err or _err(f"{kind}_write_failed",
                                 f"could not find a free name for {kind}: {path}")


def _remove_empty_placeholder(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        if path.is_file() and path.stat().st_size == 0:
            path.unlink()
    except OSError:
        pass


def _default_output_base(output_dir: Any, base_dirs: Sequence[Path], output: Any) -> Path:
    if output_dir is not None and str(output_dir).strip() != "":
        return Path(output_dir)
    if output is not None and str(output).strip() != "":
        return Path(output).parent
    if base_dirs:
        return base_dirs[0]
    return Path.cwd()


def _default_manifest_path(output_path: Path) -> Path:
    stem = output_path.stem if output_path.suffix else output_path.name
    return output_path.with_name(stem + ".manifest.json")


def export_report_files(
    snapshots: Any = None,
    *,
    plan: Any = None,
    stability_result: Any = None,
    saturation: Any = None,
    saturation_stats: Any = None,
    saturation_evidence: Any = None,
    output: Any = None,
    output_path: Any = None,
    manifest: Any = None,
    manifest_path: Any = None,
    output_dir: Any = None,
    run_dir: Any = None,
    write_manifest: bool = True,
    exporter: Any = _re.EXPORTER_NAME,
    lang: Optional[str] = None,
    language: Optional[str] = None,
    context_case_id: Optional[str] = None,
    generated_at: Optional[str] = None,
    aggregates: Any = None,
    snapshot_errors: Any = None,
    embed_figures: bool = False,
    figure_base_dir: Any = None,
    include_evidence: bool = True,
    kb_dir: Any = None,
) -> Dict[str, Any]:
    """Build a ReportContext from supplied inputs and export a report + manifest.

    See the module docstring for the input contract, no-clobber guarantees and
    the returned summary shape.  Never raises for invalid inputs/outputs; all
    failures are captured as ``ok=False`` with structured ``errors``.
    Built-in exporters are Markdown (default) and DOCX (``exporter="docx"``).
    ``output_path`` / ``manifest_path`` are convenience aliases for ``output``
    / ``manifest`` (matching the exporter's parameter names); supplying both
    forms with different values is rejected.
    """
    try:
        try:
            requested_language = _rc.resolve_language_pair(language=language, lang=lang)
        except ValueError as exc:
            summary = _summary_base()
            summary["errors"].append(_err("invalid_language", str(exc)))
            return summary
        if output is not None and output_path is not None and str(output) != str(output_path):
            summary = _summary_base()
            summary["errors"].append(_err(
                "invalid_arguments",
                "'output' and 'output_path' were both supplied with different values"))
            return summary
        if output is None:
            output = output_path
        if manifest is not None and manifest_path is not None and str(manifest) != str(manifest_path):
            summary = _summary_base()
            summary["errors"].append(_err(
                "invalid_arguments",
                "'manifest' and 'manifest_path' were both supplied with different values"))
            return summary
        if manifest is None:
            manifest = manifest_path
        return _export_report_files_impl(
            snapshots, plan=plan, stability_result=stability_result,
            saturation=saturation, saturation_stats=saturation_stats,
            saturation_evidence=saturation_evidence,
            output=output, manifest=manifest, output_dir=output_dir,
            run_dir=run_dir, write_manifest=write_manifest, exporter=exporter,
            lang=requested_language, context_case_id=context_case_id,
            generated_at=generated_at, aggregates=aggregates,
            snapshot_errors=snapshot_errors,
            embed_figures=bool(embed_figures),
            figure_base_dir=figure_base_dir,
            include_evidence=bool(include_evidence),
            kb_dir=kb_dir,
        )
    except Exception as exc:  # noqa: BLE001 - facade must stay structured/non-throwing
        summary = _summary_base()
        summary["errors"].append(_err(
            "report_export_failed",
            f"unexpected report export failure: {type(exc).__name__}: {exc}"))
        return summary


def _export_report_files_impl(
    snapshots: Any,
    *,
    plan: Any,
    stability_result: Any,
    saturation: Any,
    saturation_stats: Any,
    saturation_evidence: Any,
    output: Any,
    manifest: Any,
    output_dir: Any,
    run_dir: Any,
    write_manifest: bool,
    exporter: Any,
    lang: Optional[str],
    context_case_id: Optional[str],
    generated_at: Optional[str],
    aggregates: Any,
    snapshot_errors: Any,
    embed_figures: bool = False,
    figure_base_dir: Any = None,
    include_evidence: bool = True,
    kb_dir: Any = None,
) -> Dict[str, Any]:
    summary = _summary_base()
    entries, base_dirs = _expand_snapshot_inputs(snapshots, run_dir=run_dir)

    # Explicit path shape errors are reported before touching the filesystem.
    if output is not None and str(output).strip() == "":
        summary["errors"].append(_err(
            "invalid_output_path", "output path must be a non-empty path when supplied"))
        return summary
    if manifest is not None and str(manifest).strip() == "":
        summary["errors"].append(_err(
            "invalid_manifest_path", "manifest path must be a non-empty path when supplied"))
        return summary
    if manifest is not None and not write_manifest:
        summary["errors"].append(_err(
            "manifest_option_conflict",
            "manifest path supplied together with write_manifest=False"))
        return summary

    if not entries:
        summary["errors"].append(_err(
            "no_snapshot_inputs",
            "no snapshot inputs supplied; pass a snapshot JSON path, run output "
            "directory containing *_result_snapshot*.json, or a snapshot mapping"))
        return summary

    # Build context first (pure/read-only) so failures on output paths can still
    # report context_hash/context_status for diagnostics.
    try:
        ctx = _rc.build_report_context(
            entries, plan=plan, stability_result=stability_result,
            saturation=saturation, saturation_stats=saturation_stats,
            saturation_evidence=saturation_evidence,
            aggregates=aggregates, snapshot_errors=snapshot_errors,
            generated_at=generated_at, lang=lang,
            context_case_id=context_case_id,
            include_evidence=include_evidence, kb_dir=kb_dir)
    except Exception as exc:  # noqa: BLE001
        summary["errors"].append(_err(
            "context_build_failed",
            f"report context build failed: {type(exc).__name__}: {exc}"))
        return summary
    _attach_context_feedback(summary, ctx)
    meta_obj = ctx.get("meta") if isinstance(ctx, Mapping) else None
    summary["language"] = (meta_obj.get("lang") if isinstance(meta_obj, Mapping) else None)

    # Default output extension follows the requested built-in exporter.
    try:
        _exp_for_ext = _re.get_exporter(exporter) if isinstance(exporter, str) else exporter
        _out_ext = str(getattr(_exp_for_ext, "output_format", "md") or "md").lower()
        if not _out_ext.isalnum():
            _out_ext = "md"
    except Exception:  # invalid exporter is reported later by export_report
        _out_ext = "md"

    # ----- output path: explicit no-clobber or fresh default ---------------
    out_reserved: Optional[Path] = None
    man_reserved: Optional[Path] = None
    explicit_output = output is not None and str(output).strip() != ""
    if explicit_output:
        out_candidate = Path(output)
        out_reserved, out_err = _reserve_new(out_candidate, "output")
        if out_reserved is None:
            summary["errors"].append(out_err or _err("output_write_failed",
                                                      "cannot create output path"))
            return summary
    else:
        base = _default_output_base(output_dir, base_dirs, output)
        case_part = _safe_filename_part(ctx.get("case_id"), "study")
        default_out = base / f"{case_part}_report_{_stamp_utc()}.{_out_ext}"
        out_reserved, out_err = _reserve_unique(default_out, "output")
        if out_reserved is None:
            summary["errors"].append(out_err or _err("output_write_failed",
                                                      "cannot create default output path"))
            return summary

    # ----- manifest path: explicit no-clobber or fresh default --------------
    try:
        if write_manifest:
            if manifest is not None:
                man_reserved, man_err = _reserve_new(Path(manifest), "manifest")
                if man_reserved is None:
                    _remove_empty_placeholder(out_reserved)
                    summary["errors"].append(man_err or _err("manifest_write_failed",
                                                              "cannot create manifest path"))
                    return summary
            else:
                default_man = _default_manifest_path(out_reserved)
                man_reserved, man_err = _reserve_unique(default_man, "manifest")
                if man_reserved is None:
                    _remove_empty_placeholder(out_reserved)
                    summary["errors"].append(man_err or _err("manifest_write_failed",
                                                              "cannot create default manifest path"))
                    return summary

        # ----- export (placeholder files are atomically replaced on success) -
        try:
            manifest_obj = _re.export_report(
                ctx, out_reserved,
                manifest_path=man_reserved,
                exporter=exporter,
                generated_at=generated_at,
                embed_figures=embed_figures,
                figure_base_dir=figure_base_dir,
                include_evidence=include_evidence, kb_dir=kb_dir)
        except Exception as exc:  # noqa: BLE001 - exporter normally returns a manifest
            _remove_empty_placeholder(out_reserved)
            _remove_empty_placeholder(man_reserved)
            summary["errors"].append(_err(
                "report_export_exception",
                f"report exporter raised: {type(exc).__name__}: {exc}"))
            return summary

        if not isinstance(manifest_obj, Mapping):
            _remove_empty_placeholder(out_reserved)
            _remove_empty_placeholder(man_reserved)
            summary["errors"].append(_err(
                "report_export_invalid_manifest",
                "report exporter did not return a manifest mapping"))
            return summary

        # Anything not actually written must not leave an empty placeholder.
        if not manifest_obj.get("ok"):
            if not manifest_obj.get("output"):
                _remove_empty_placeholder(out_reserved)
            if not manifest_obj.get("manifest_written"):
                _remove_empty_placeholder(man_reserved)

        # Audit semantics for failure manifests: a *non-empty* manifest that
        # the exporter actually wrote (e.g. BrokenExporter.render raises after
        # the manifest path was requested) is intentionally kept as the audit
        # record: ok=False, manifest_written=True and a real manifest_path.
        # By contrast, a manifest whose atomic write failed/never happened
        # (manifest_written=False) or whose placeholder was cleaned must not
        # leak a dangling path into the summary.  Normalize by the actual
        # on-disk state so summary["manifest_path"] and summary["manifest"]
        # agree with what a caller can open.
        manifest_written = bool(manifest_obj.get("manifest_written"))
        manifest_path_out: Optional[str] = None
        if manifest_written:
            raw_m_path = manifest_obj.get("manifest_path")
            try:
                m_ok = bool(raw_m_path) and Path(str(raw_m_path)).is_file() \
                    and Path(str(raw_m_path)).stat().st_size > 0
            except OSError:
                m_ok = False
            if m_ok:
                manifest_path_out = str(raw_m_path)
            else:
                manifest_written = False
                _remove_empty_placeholder(man_reserved)
        manifest_for_summary = dict(manifest_obj)
        manifest_for_summary["manifest_written"] = manifest_written
        manifest_for_summary["manifest_path"] = manifest_path_out

        # Assemble final summary: manifest errors first, then context errors.
        summary["manifest"] = manifest_for_summary
        summary["status"] = str(manifest_obj.get("status") or "failed")
        summary["ok"] = bool(manifest_obj.get("ok"))
        summary["output"] = manifest_obj.get("output_path") if manifest_obj.get("output") else None
        summary["output_sha256"] = manifest_obj.get("output_sha256")
        summary["output_bytes"] = manifest_obj.get("output_bytes")
        summary["manifest_path"] = manifest_path_out
        summary["evidence"] = manifest_obj.get("evidence")
        context_errs = summary.get("context_errors") or []
        context_warns = summary.get("context_warnings") or []
        summary["errors"] = list(manifest_obj.get("errors") or []) + list(context_errs)
        summary["warnings"] = list(manifest_obj.get("warnings") or []) + list(context_warns)
        return summary
    except Exception as exc:  # noqa: BLE001
        _remove_empty_placeholder(out_reserved)
        _remove_empty_placeholder(man_reserved)
        summary["errors"].append(_err(
            "report_export_failed",
            f"report export failed: {type(exc).__name__}: {exc}"))
        return summary


#: Convenience alias with the same signature/semantics as :func:`export_report_files`.
export_report = export_report_files

__all__ = ["export_report_files", "export_report", "REPORT_CONTEXT_ENGINE", "LEGACY_ENGINE"]
