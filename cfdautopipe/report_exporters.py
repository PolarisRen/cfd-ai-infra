"""Minimal built-in Markdown/DOCX report exporters + report manifest API.

This module is intentionally decoupled from the solver, Fluent, report hook and
legacy ``report.py``.  It is pure standard library and consumes only a
``ReportContext`` mapping produced by :mod:`cfdautopipe.report_context` (or an
equivalent legacy 1.0 context).  Rendering is deterministic for a given
context (the export timestamp is only recorded in the manifest).

With the default ``include_evidence=True`` both built-in exporters append a
verified knowledge-base evidence reference appendix.  If the context already
carries ``evidence_matches``/``evidence_citations`` they are rendered as-is;
otherwise :mod:`cfdautopipe.report_evidence` assembles them read-only from the
KB catalog/evidence files.  Missing/unavailable KB data produces an explicit
no-match statement, never a fabricated citation.

The explicit export function writes only to a caller-supplied output path (and
optional manifest path), returns a ``report_manifest`` dictionary even on
failure, and never changes solver/run state or the context object.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe.report_context import (
    REPORT_CONTEXT_SCHEMA_VERSION,
    VALID_STATUSES,
    canonical_json,
    compute_context_hash,
    normalize_report_context,
    sha256_bytes,
)
from cfdautopipe.report_i18n import (
    localize_known_message,
    normalize_language,
    pick_language,
)

EXPORTER_NAME = "builtin_markdown"
EXPORTER_VERSION = "0.1.0"
EXPORTER_FORMAT = "md"
EXPORTER_MEDIA_TYPE = "text/markdown"
TEMPLATE_ID = "report_context_builtin_markdown"
TEMPLATE_VERSION = "0.1.0"
REPORT_MANIFEST_SCHEMA_VERSION = "1.0"

DOCX_EXPORTER_NAME = "builtin_docx"
DOCX_EXPORTER_VERSION = "0.2.0"
DOCX_EXPORTER_FORMAT = "docx"
DOCX_EXPORTER_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCX_TEMPLATE_ID = "report_context_builtin_docx"
DOCX_TEMPLATE_VERSION = "0.2.0"

#: Retired solver-side warning wording.  All-1.0 reference values are
#: ambiguous (a valid unit-normalised 2D case can use them), not
#: automatically dimensionally invalid.  Old snapshots keep their original
#: text, so the renderer clarifies this phrase at display time only.
_RETIRED_REFERENCE_WARNING = "参考值为默认值，CL/CD 量纲无效"
_CLARIFIED_REFERENCE_WARNING = (
    "参考值速度/密度/面积/长度均为 1.0，需确认是否为有意设置"
    "（也可能只是未修改的默认占位）；确认前 CL/CD 仅作暂定"
)
_TRANSIENT_ANALYSIS_HINTS = ("transient", "unsteady", "time_dependent", "time-dependent")
_DOCX_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff")
_DOCX_MAX_FIGURE_BYTES = 32 * 1024 * 1024


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _cell(value: Any) -> str:
    if value is None:
        return "NOT_RUN"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return "NOT_RUN"
        if value == 0:
            return "0"
        return format(value, ".6g") if isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        if not value:
            return "NOT_RUN"
        return "[" + ", ".join(_cell(x) for x in value) + "]"
    if isinstance(value, Mapping):
        if not value:
            return "NOT_RUN"
        try:
            return canonical_json(value)
        except Exception:
            return str(value)
    s = str(value)
    return s if s else "NOT_RUN"


def _line_value(value: Any) -> str:
    if value is None:
        return "NOT_RUN"
    if isinstance(value, str):
        return value if value else "NOT_RUN"
    return _cell(value)


def _clarify_warning(text: Any) -> str:
    """Replace only the retired, misleading reference-value warning phrase."""
    if text is None:
        return ""
    return str(text).replace(_RETIRED_REFERENCE_WARNING, _CLARIFIED_REFERENCE_WARNING)


def _json_safe_copy(value: Any) -> Any:
    return json.loads(canonical_json(value))


def _looks_transient(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return any(hint in text for hint in _TRANSIENT_ANALYSIS_HINTS)


def _is_transient_context(ctx: Mapping[str, Any]) -> bool:
    if _looks_transient(ctx.get("analysis_type")):
        return True
    for case in ctx.get("cases") or []:
        if isinstance(case, Mapping) and _looks_transient(case.get("analysis_type")):
            return True
    return False


def _md_escape_cell(text: Any) -> str:
    s = "" if text is None else str(text)
    return s.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> List[str]:
    lines = ["| " + " | ".join(_md_escape_cell(h) for h in headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    if not rows:
        lines.append("| " + " | ".join("NOT_RUN" if i == 0 else "" for i in range(len(headers))) + " |")
        return lines
    for row in rows:
        cells = list(row) + [""] * max(0, len(headers) - len(row))
        lines.append("| " + " | ".join(_md_escape_cell(c) for c in cells[:len(headers)]) + " |")
    return lines


def _infer_context(context: Any) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Validate and normalize a context without mutating it."""
    warnings: List[str] = []
    if not isinstance(context, Mapping):
        return None, ["context must be a mapping"]
    try:
        ctx = normalize_report_context(context)
    except Exception as exc:
        return None, [f"invalid report context: {exc}"]
    return ctx, warnings


def _source_hash_lines(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = []
    ch = ctx.get("context_hash")
    if ch:
        lines.append(f"- Context hash (sha256): `{ch}`")
    else:
        lines.append("- Context hash (sha256): NOT_RUN（context 未声明；manifest 将记录重算值）")
    sources = ctx.get("sources") if isinstance(ctx.get("sources"), Mapping) else {}
    snap_sources = sources.get("snapshots") if isinstance(sources.get("snapshots"), list) else []
    if snap_sources:
        lines.append("- Snapshot sources:")
        for s in snap_sources:
            if not isinstance(s, Mapping):
                continue
            lines.append(
                f"  - case_id={_line_value(s.get('case_id'))}; origin={_line_value(s.get('origin'))}; "
                f"path={_line_value(s.get('path'))}; sha256={_line_value(s.get('sha256'))}"
            )
    else:
        lines.append("- Snapshot sources: NOT_RUN")
    for key, label in (("plan", "Plan source"), ("stability_result", "Stability source")):
        src = sources.get(key)
        if isinstance(src, Mapping):
            lines.append(
                f"- {label}: path={_line_value(src.get('path'))}; sha256={_line_value(src.get('sha256'))}; "
                f"origin={_line_value(src.get('origin'))}"
            )
        else:
            lines.append(f"- {label}: NOT_RUN")
    prov = ctx.get("provenance") if isinstance(ctx.get("provenance"), Mapping) else {}
    if prov:
        lines.append(
            f"- Provenance: builder={_line_value(prov.get('context_builder'))} "
            f"v={_line_value(prov.get('context_builder_version'))}; "
            f"plan_hash={_line_value(prov.get('plan_hash'))}; read_only={_line_value(prov.get('read_only'))}"
        )
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
    src_files = meta.get("source_files") if isinstance(meta.get("source_files"), list) else []
    if src_files:
        lines.append("- Source files: " + "; ".join(f"`{f}`" for f in src_files))
    return lines


def _render_study(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 研究目标与方案", ""]
    plan = ctx.get("plan")
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    if not isinstance(plan, Mapping) and not study:
        lines.extend(["未提供 study plan（NOT_RUN）。", ""])
        return lines
    goal = study.get("goal") if isinstance(study.get("goal"), Mapping) else (
        plan.get("goal") if isinstance(plan, Mapping) and isinstance(plan.get("goal"), Mapping) else {})
    lines.append(f"- 目标: {_line_value(goal.get('summary') or goal.get('description') or goal.get('objective'))}")
    lines.append(f"- Plan id: {_line_value(study.get('plan_id') or (plan.get('plan_id') if isinstance(plan, Mapping) else None))}")
    lines.append(f"- Plan hash: {_line_value(study.get('plan_hash') or (plan.get('plan_hash') if isinstance(plan, Mapping) else None))}")
    lines.append(f"- Plan status: {_line_value(plan.get('status') if isinstance(plan, Mapping) else None)}")
    lines.append(f"- Template id/version: {_line_value(((study.get('template') or {}).get('id') if isinstance(study.get('template'), Mapping) else None))} / "
                 f"{_line_value(((study.get('template') or {}).get('version') if isinstance(study.get('template'), Mapping) else None))}")
    outputs = study.get("outputs")
    if isinstance(outputs, list) and outputs:
        lines.append("- Requested outputs: " + ", ".join(_line_value(x) for x in outputs))
    else:
        lines.append("- Requested outputs: NOT_RUN")
    # outputs as normalized in plan/study if available
    plan_outputs = None
    if isinstance(plan, Mapping):
        st = plan.get("study") if isinstance(plan.get("study"), Mapping) else {}
        plan_outputs = (plan.get("outputs") or study.get("outputs") or goal.get("canonical_outputs")
                        or goal.get("outputs") or st.get("outputs"))
    if isinstance(plan_outputs, Mapping):
        lines.append("- Output contract:")
        for oid, meta_o in plan_outputs.items():
            if isinstance(meta_o, Mapping):
                lines.append(
                    f"  - {oid}: status={_line_value(meta_o.get('status'))}; owner={_line_value(meta_o.get('owner'))}; "
                    f"reason={_line_value(meta_o.get('reason'))}"
                )
    elif isinstance(plan_outputs, list) and plan_outputs:
        lines.append("- Output contract: " + ", ".join(_line_value(x) for x in plan_outputs))
    assumptions = study.get("assumptions")
    if isinstance(assumptions, list) and assumptions:
        lines.append("- Assumptions:")
        for a in assumptions[:20]:
            lines.append(f"  - {_line_value(a.get('message') if isinstance(a, Mapping) else a)}")
    questions = study.get("questions")
    if isinstance(questions, list) and questions:
        lines.append("- Open questions / missing inputs (required):")
        for q in questions[:30]:
            if isinstance(q, Mapping):
                lines.append(
                    f"  - {_line_value(q.get('id'))}: required={_line_value(q.get('required', True))}; "
                    f"{_line_value(q.get('prompt') or q.get('why'))}"
                )
    lines.append(f"- Aggregates: {_line_value(ctx.get('aggregates') if ctx.get('aggregates') is not None else None)}")
    lines.append("")
    return lines


def _render_case_table(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 工况与运行状态", ""]
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    rows = tables.get("cases_rows") if isinstance(tables.get("cases_rows"), list) else []
    headers = ["case_id", "config_name", "run_status", "raw_status", "derived_status", "status",
               "mach", "alpha_deg", "planned_delta_deg", "mesh_variant", "converged",
               "forces_complete", "quality"]
    if rows:
        lines.extend(_md_table(headers, rows))
    elif ctx.get("cases"):
        # derive a minimal table for a non-builder context
        derived_rows = []
        for c in ctx.get("cases") or []:
            if not isinstance(c, Mapping):
                continue
            cond = c.get("conditions") if isinstance(c.get("conditions"), Mapping) else {}
            flags = c.get("flags") if isinstance(c.get("flags"), Mapping) else {}
            planned = c.get("planned_conditions") if isinstance(c.get("planned_conditions"), Mapping) else {}
            derived_rows.append([
                _cell(c.get("case_id")), _cell(c.get("config_name")),
                _cell((c.get("run") or {}).get("status") if isinstance(c.get("run"), Mapping) else None),
                _cell(c.get("raw_status")), _cell(c.get("derived_status")), _cell(c.get("status")),
                _cell(cond.get("mach")), _cell(cond.get("alpha_deg")), _cell(planned.get("delta_deg")),
                _cell(planned.get("mesh_variant_key")), _cell(c.get("converged")),
                _cell(flags.get("forces_complete")), _cell((c.get("quality") or {}).get("status")
                                                           if isinstance(c.get("quality"), Mapping) else None),
            ])
        lines.extend(_md_table(headers, derived_rows))
    else:
        lines.extend(_md_table(headers, []))
    lines.append("")
    if not rows and not ctx.get("cases"):
        lines.append("_无工况数据（NOT_RUN）。_")
        lines.append("")
    return lines


def _render_reference_and_conditions(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 条件、参考量与坐标/符号约定", ""]
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    plan = ctx.get("plan") if isinstance(ctx.get("plan"), Mapping) else {}
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    plan_study = plan.get("study") if isinstance(plan.get("study"), Mapping) else {}
    reference_any = None
    axes_any = None
    sign_any = None
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        if reference_any is None and isinstance(c.get("reference"), Mapping) and c.get("reference"):
            reference_any = c.get("reference")
        if axes_any is None and c.get("axes") is not None:
            axes_any = c.get("axes")
        if sign_any is None and c.get("sign") is not None:
            sign_any = c.get("sign")
    if reference_any is None and isinstance(plan_study.get("reference"), Mapping):
        reference_any = plan_study.get("reference")
    if reference_any is None and isinstance(study.get("reference"), Mapping):
        reference_any = study.get("reference")
    if axes_any is None:
        axes_any = plan_study.get("axes") or study.get("axes")
    if sign_any is None:
        sign_any = plan.get("conventions") or plan_study.get("conventions") or study.get("conventions")
    lines.append(f"- Reference: {_line_value(reference_any)}")
    lines.append(f"- Axes: {_line_value(axes_any)}")
    lines.append(f"- Sign conventions: {_line_value(sign_any)}")
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    conv = stability.get("conventions")
    if isinstance(conv, Mapping):
        lines.append(f"- Stability convention status: {_line_value(conv.get('status'))}")
        if conv.get("canonical_target") is not None:
            lines.append(f"- Stability target convention: {_line_value(conv.get('canonical_target'))}")
        if conv.get("reasons"):
            lines.append(f"- Convention reasons: {'; '.join(str(x) for x in conv.get('reasons') or [])}")
    lines.append("")
    lines.append("### 逐工况参考/约定")
    ref_rows = []
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        cond = c.get("conditions") if isinstance(c.get("conditions"), Mapping) else {}
        planned = c.get("planned_conditions") if isinstance(c.get("planned_conditions"), Mapping) else {}
        ref = c.get("reference") if isinstance(c.get("reference"), Mapping) else {}
        ref_rows.append([
            _cell(c.get("case_id")), _cell(cond.get("mach")), _cell(cond.get("alpha_deg")),
            _cell(cond.get("beta_deg")), _cell(planned.get("delta_deg")),
            _cell(planned.get("mesh_variant_key")),
            _cell(ref.get("S_ref_m2")), _cell(ref.get("d_ref_m")),
            _cell(c.get("sign") if c.get("sign") is not None else None),
        ])
    lines.extend(_md_table(["case_id", "mach", "alpha_deg", "beta_deg", "planned_delta_deg",
                            "mesh_variant", "S_ref_m2", "d_ref_m", "sign"], ref_rows))
    lines.append("")
    return lines


def _render_forces(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 力、力矩与系数", ""]
    transient = _is_transient_context(ctx)
    if transient:
        lines.append("> **瞬态读数提示**：下表 CL/CD/CM 为最后记录的单个时刻（末步瞬时值），"
                     "不是周期平均、饱和统计或时间平均；未附力时程统计时，不得将其作为主要性能结果。")
        lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    rows = tables.get("forces_rows") if isinstance(tables.get("forces_rows"), list) else []
    force_headers = ["case_id", "CL", "CD", "CM", "body_force_N", "body_moment_Nm",
                     "forces_complete", "moments_complete"]
    if transient:
        force_headers[1:4] = ["CL（末步瞬时）", "CD（末步瞬时）", "CM（末步瞬时）"]
    lines.extend(_md_table(force_headers, rows))
    lines.append("")
    lines.append("### 残差与收敛证据")
    lines.append("")
    residual_rows = tables.get("residual_rows") if isinstance(tables.get("residual_rows"), list) else []
    lines.extend(_md_table(["case_id", "equation/final", "last/final value", "threshold", "state", "raw_status"], residual_rows))
    lines.append("")
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    unconverged = [str(c.get("case_id")) for c in cases
                   if isinstance(c, Mapping) and c.get("snapshot_present") and c.get("converged") is not True]
    if unconverged:
        lines.append("> 收敛提示：run_status=success 仅表示求解流程执行完成，不等于残差收敛；"
                     f"以下工况未达严格收敛判据，相关数值仅作诊断：{', '.join(unconverged)}。")
        lines.append("")
    if cases:
        lines.append("### 收敛 flags（逐工况）")
        conv_rows = []
        for c in cases:
            if not isinstance(c, Mapping):
                continue
            conv = c.get("convergence") if isinstance(c.get("convergence"), Mapping) else {}
            flags = c.get("flags") if isinstance(c.get("flags"), Mapping) else {}
            conv_rows.append([
                _cell(c.get("case_id")), _cell(flags.get("converged") if "converged" in flags else c.get("converged")),
                _cell(flags.get("strict_convergence")),
                _cell(conv.get("state")), _cell(conv.get("severity")), _cell(conv.get("evidence_status", conv.get("evidence"))),
                _cell(c.get("convergence_claimed")), _cell(c.get("raw_status")),
            ])
        lines.extend(_md_table(["case_id", "converged", "strict_convergence", "state", "severity",
                                "evidence", "claimed", "raw_status"], conv_rows))
        lines.append("")
    return lines


def _render_stability(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 稳定性与派生结果", ""]
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    present = bool(stability.get("present"))
    status = stability.get("status") if stability.get("status") in VALID_STATUSES else "NOT_RUN"
    lines.append(f"- Stability result present: {_line_value(present)}")
    lines.append(f"- Stability overall status: {_line_value(status)}")
    if isinstance(stability.get("narrative"), Mapping):
        lines.append(f"- Stability summary: {_line_value(stability['narrative'].get('summary'))}")
        lines.append(f"- Trim summary: {_line_value(stability['narrative'].get('trim'))}")
    elif stability.get("narrative") is not None:
        lines.append(f"- Stability narrative: {_line_value(stability.get('narrative'))}")
    if stability.get("plan_hash") is not None or stability.get("plan_hash_matches") is not None:
        lines.append(f"- Stability plan hash: {_line_value(stability.get('plan_hash'))}; "
                     f"matches={_line_value(stability.get('plan_hash_matches'))}")
    lines.append("- 约定：状态仅 PASS/WARN/FAIL/NOT_RUN；NOT_RUN 与 FAIL 的 value 保持 null 并显示 NOT_RUN；"
                 "不在此处重算物理量，也不把未收敛或工程参考标成验证级 PASS。")
    lines.append("")
    rows = tables.get("stability_summary_rows") if isinstance(tables.get("stability_summary_rows"), list) else []
    if not rows and isinstance(stability.get("metrics"), list):
        rows = []
        for m in stability.get("metrics") or []:
            if isinstance(m, Mapping):
                rows.append([
                    _cell(m.get("id")), _cell(m.get("status")), _cell(m.get("value")), _cell(m.get("unit")),
                    "; ".join(str(x) for x in (m.get("reasons") or [])),
                    "; ".join(str(x) for x in (m.get("caveats") or [])),
                ])
    lines.append("### 派生指标摘要")
    lines.append("")
    lines.extend(_md_table(["metric_id", "status", "value", "unit", "reasons", "caveats"], rows))
    lines.append("")
    case_rows = tables.get("stability_cases_rows") if isinstance(tables.get("stability_cases_rows"), list) else []
    lines.append("### 逐工况派生/稳定性指标")
    lines.append("")
    lines.extend(_md_table(["case_id", "config_name", "status", "C_N", "C_m", "C_m_CG",
                            "alpha_deg", "delta_deg", "reasons", "caveats"], case_rows))
    lines.append("")
    trim_rows = tables.get("trim_rows") if isinstance(tables.get("trim_rows"), list) else []
    lines.append("### Trim 表")
    lines.append("")
    if trim_rows:
        trim_cols = max((len(r) for r in trim_rows if isinstance(r, list)), default=1)
        trim_headers = ["trim_status_or_1", "value_or_2", "unit_or_3", "reasons_or_4", "extra"][:trim_cols]
        if trim_cols > len(trim_headers):
            trim_headers = [f"trim_col{i + 1}" for i in range(trim_cols)]
        lines.extend(_md_table(trim_headers, trim_rows))
    else:
        lines.append("_无 trim 结果（NOT_RUN）。_")
    lines.append("")
    return lines


def _sat_num(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return "NOT_RUN" if value is None else str(value).lower()
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return format(float(value), ".6g")
    return str(value)


def _sat_missing(value: Any, en: bool) -> str:
    if value is None:
        return "NOT_RUN (not supplied by source)" if en else "NOT_RUN（源未提供）"
    return _sat_num(value)


def _sat_range(values: Any) -> str:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        return "NOT_RUN"
    return f"{_sat_num(values[0])}–{_sat_num(values[1])}"


def _render_saturation(ctx: Mapping[str, Any], *, en: bool = False) -> List[str]:
    """Render the optional saturation statistics / verification status block.

    Only present when the context carries a ``saturation`` block (supplied by
    the caller); legacy contexts render exactly as before.  Numbers are
    transcribed from the normalized block and never recomputed here.
    """
    sat = ctx.get("saturation")
    if not isinstance(sat, Mapping):
        return []
    status = sat.get("status") if sat.get("status") in VALID_STATUSES else "NOT_RUN"
    grade = sat.get("grade") or ("not_validation_grade" if sat.get("present") else "NOT_RUN")
    present = bool(sat.get("present"))
    lines: List[str] = [
        "## Saturation statistics and verification status" if en
        else "## 饱和统计与验证状态", "",
    ]
    if en:
        lines.append(f"- Section status: {status}; validation grade: not validation-grade ({grade})")
        lines.append("- Scope: the report layer only transcribes existing saturation statistics/evidence; "
                     "it does not recompute physical quantities or certify a validation-grade result.")
    else:
        lines.append(f"- 区块状态: {status}；验证等级: 非验证级（{grade}）")
        lines.append("- 口径: 报告层仅转录已有饱和统计/证据；不重算物理量，不认定验证级 PASS。")
    if not present:
        lines.append("- Data status: NOT_RUN (no usable saturation statistics/evidence); missing values are not filled with 0."
                     if en else "- 数据状态: NOT_RUN（未找到可用的饱和统计/验证证据；缺失值不填 0）。")
    lines.append("")

    # convergence / residual / quality status
    res = sat.get("residuals") if isinstance(sat.get("residuals"), Mapping) else {}
    has_res = any(res.get(k) is not None for k in (
        "converged", "convergence_state", "threshold", "residual_max_last",
        "quality_status", "mass_flow_status", "forces_complete")) or bool(res.get("equations"))
    if en:
        lines.append("### Convergence, residuals, and quality")
        lines.append("")
        if has_res:
            conv = "NOT_RUN" if res.get("converged") is None else str(bool(res.get("converged"))).lower()
            fc = "true" if res.get("forces_complete") is True else (
                "false" if res.get("forces_complete") is False else "NOT_RUN")
            lines.append(f"- converged={conv}; state={_sat_num(res.get('convergence_state'))}; "
                         f"residual_max_last={_sat_num(res.get('residual_max_last'))}; "
                         f"threshold={_sat_num(res.get('threshold'))}; quality_status={_sat_num(res.get('quality_status'))}; "
                         f"mass_flow/conservation={_sat_num(res.get('mass_flow_status'))}; forces_complete={fc}")
        else:
            lines.append("- Residual/convergence/quality evidence: NOT_RUN (not supplied by source).")
    else:
        lines.append("### 残差、收敛与质量状态")
        lines.append("")
        if has_res:
            conv = "NOT_RUN" if res.get("converged") is None else str(bool(res.get("converged"))).lower()
            fc = "true" if res.get("forces_complete") is True else (
                "false" if res.get("forces_complete") is False else "NOT_RUN")
            lines.append(f"- converged={conv}；state={_sat_num(res.get('convergence_state'))}；"
                         f"residual_max_last={_sat_num(res.get('residual_max_last'))}；"
                         f"threshold={_sat_num(res.get('threshold'))}；quality_status={_sat_num(res.get('quality_status'))}；"
                         f"mass_flow/质量守恒={_sat_num(res.get('mass_flow_status'))}；forces_complete={fc}")
        else:
            lines.append("- 残差/收敛/质量证据: NOT_RUN（源未提供）。")
    lines.append("")
    equations = res.get("equations") if isinstance(res.get("equations"), Mapping) else {}
    if equations:
        lines.append("#### Residual equation summary (source values; N = samples)" if en
                     else "#### 残差方程摘要（来源数值；N 为样本数）")
        lines.append("")
        eq_rows = []
        for eq in sorted(equations):
            rec = equations.get(eq) if isinstance(equations.get(eq), Mapping) else {}
            eq_rows.append([eq, _sat_num(rec.get("n")), _sat_num(rec.get("first")),
                            _sat_num(rec.get("last")), _sat_num(rec.get("min")), _sat_num(rec.get("max"))])
        lines.extend(_md_table(["equation", "N", "first", "last", "min", "max"], eq_rows))
        lines.append("")

    # primary window and force statistics
    pw = sat.get("primary_window") if isinstance(sat.get("primary_window"), Mapping) else {}
    lines.append("### Primary statistics window" if en else "### 主统计窗")
    lines.append("")
    if any(pw.get(k) is not None for k in ("t_from_s", "t_to_s", "n_samples", "n_cycles",
                                           "sample_t_first_s", "sample_t_last_s")):
        if en:
            lines.append(f"- Window t={_sat_num(pw.get('t_from_s'))}–{_sat_num(pw.get('t_to_s'))} s; "
                         f"sample times {_sat_num(pw.get('sample_t_first_s'))}–{_sat_num(pw.get('sample_t_last_s'))} s; "
                         f"samples={_sat_num(pw.get('n_samples'))}; cycles={_sat_num(pw.get('n_cycles'))}")
        else:
            lines.append(f"- 窗口 t={_sat_num(pw.get('t_from_s'))}–{_sat_num(pw.get('t_to_s'))} s；"
                         f"样本时刻 {_sat_num(pw.get('sample_t_first_s'))}–{_sat_num(pw.get('sample_t_last_s'))} s；"
                         f"样本数={_sat_num(pw.get('n_samples'))}；周期数={_sat_num(pw.get('n_cycles'))}")
    else:
        lines.append("- Primary statistics window: NOT_RUN (not supplied by source)." if en
                     else "- 主统计窗: NOT_RUN（源未提供）。")
    lines.append("")
    fs = sat.get("force_stats") if isinstance(sat.get("force_stats"), Mapping) else {}
    cd = fs.get("CD") if isinstance(fs.get("CD"), Mapping) else {}
    cl = fs.get("CL") if isinstance(fs.get("CL"), Mapping) else {}
    rows = []
    if en:
        entry_labels = [("Mean", "mean"), ("RMS (about mean)", "rms"),
                        ("Half peak-to-peak amplitude", "amplitude"),
                        ("Minimum", "min"), ("Maximum", "max")]
        lines.append("#### Force statistics in the primary window")
    else:
        entry_labels = [("均值 mean", "mean"), ("RMS（相对均值）", "rms"),
                        ("半峰峰值幅值 half peak-to-peak", "amplitude"),
                        ("最小值 min", "min"), ("最大值 max", "max")]
        lines.append("#### 主统计窗力系数统计")
    lines.append("")
    for label, key in entry_labels:
        rows.append([label, _sat_missing(cd.get(key), en), _sat_missing(cl.get(key), en)])
    rows.append(["CD pressure mean" if en else "CD 压力分量均值",
                 _sat_missing(fs.get("CD_pressure_mean"), en), "—"])
    rows.append(["CD viscous mean" if en else "CD 黏性分量均值",
                 _sat_missing(fs.get("CD_viscous_mean"), en), "—"])
    lines.extend(_md_table(["Metric", "CD", "CL"] if en else ["指标", "CD", "CL"], rows))
    lines.append("")
    if en:
        lines.append(f"- St = {_sat_missing(fs.get('St'), en)}; T_mean = {_sat_missing(fs.get('T_mean_s'), en)} s")
    else:
        lines.append(f"- St = {_sat_missing(fs.get('St'), en)}；T_mean = {_sat_missing(fs.get('T_mean_s'), en)} s")
    lines.append("")

    # saturation assessment and descriptive growth-window observations
    lines.append("### Saturation assessment" if en else "### 饱和判断")
    lines.append("")
    assess = sat.get("assessment") if isinstance(sat.get("assessment"), Mapping) else {}
    if assess.get("provided") and (assess.get("verdict") or assess.get("text")):
        val = " — ".join(str(x) for x in (assess.get("verdict"), assess.get("text")) if x)
        lines.append(f"- Source assessment (verbatim): {val}" if en
                     else f"- 来源饱和判定（原文转录）: {val}")
    else:
        lines.append("- Saturation assessment: NOT_RUN (the source evidence supplies no structured verdict; "
                     "the report layer lists evidence only and does not substitute a verdict)." if en
                     else "- 饱和判定: NOT_RUN（源证据未提供结构化判定；报告层仅列统计证据，不代替判定）。")
    obs = sat.get("observations") if isinstance(sat.get("observations"), Mapping) else None
    if obs:
        first = obs.get("first_window") if isinstance(obs.get("first_window"), Mapping) else {}
        last = obs.get("last_window") if isinstance(obs.get("last_window"), Mapping) else {}
        tail = obs.get("tail") if isinstance(obs.get("tail"), Mapping) else {}
        if en:
            lines.append(f"- Growth-window overview (descriptive summary of supplied windows only; not a saturation criterion): "
                         f"{_sat_num(obs.get('n_windows'))} windows; CL half peak-to-peak amplitude "
                         f"{_sat_num(first.get('CL_amplitude'))} (first) → {_sat_num(last.get('CL_amplitude'))} (last); "
                         f"tail {_sat_num(tail.get('n_windows'))} windows ({_sat_num(tail.get('t_from_s'))}–{_sat_num(tail.get('t_to_s'))} s) "
                         f"range: CL amplitude {_sat_range(tail.get('CL_amplitude_range'))}, "
                         f"CD mean {_sat_range(tail.get('CD_mean_range'))}.")
        else:
            lines.append(f"- 增长窗概览（仅对来源窗口做描述性概括，不是饱和判据）: {_sat_num(obs.get('n_windows'))} 个窗口；"
                         f"CL 半峰峰值幅值 {_sat_num(first.get('CL_amplitude'))}（首窗）→ {_sat_num(last.get('CL_amplitude'))}（末窗）；"
                         f"尾部 {_sat_num(tail.get('n_windows'))} 窗（{_sat_num(tail.get('t_from_s'))}–{_sat_num(tail.get('t_to_s'))} s）范围: "
                         f"CL 幅值 {_sat_range(tail.get('CL_amplitude_range'))}，CD 均值 {_sat_range(tail.get('CD_mean_range'))}。")
    lines.append("")

    # window-choice sensitivity
    lines.append("### Window-choice sensitivity" if en else "### 窗口选择敏感度")
    lines.append("")
    sens = sat.get("window_sensitivity") if isinstance(sat.get("window_sensitivity"), list) else []
    if sens:
        srows = []
        for w in sens:
            if not isinstance(w, Mapping):
                continue
            label = w.get("label")
            if not label:
                label = f"{_sat_num(w.get('t_from_s'))}-{_sat_num(w.get('t_to_s'))} s"
            srows.append([label, _sat_num(w.get("n_samples")), _sat_missing(w.get("CD_mean"), en),
                          _sat_missing(w.get("CL_mean"), en), _sat_missing(w.get("CL_rms"), en),
                          _sat_missing(w.get("CL_amplitude"), en)])
        headers = (["Window", "Samples", "CD mean", "CL mean", "CL RMS", "CL half peak-to-peak amplitude"] if en
                   else ["窗口", "样本数", "CD 均值", "CL 均值", "CL RMS", "CL 半峰峰值幅值"])
        lines.extend(_md_table(headers, srows))
    else:
        lines.append("- Window-sensitivity rows: NOT_RUN (not supplied by source)." if en
                     else "- 窗口敏感度: NOT_RUN（源未提供）。")
    lines.append("")

    # missing fields / warnings / sources
    missing = [str(x) for x in (sat.get("missing_fields") or []) if x]
    if en:
        lines.append("- Missing fields (kept empty; not filled with 0 or extrapolated): "
                     + (", ".join(missing) if missing else "none"))
    else:
        lines.append("- 缺失字段（保持空态，未填 0、未外推）: "
                     + (", ".join(missing) if missing else "无"))
    warn_codes = [str(x) for x in (sat.get("warnings") or []) if x]
    if warn_codes:
        lines.append("- Section warning codes: " + ", ".join(warn_codes) if en
                     else "- 区块警告码: " + ", ".join(warn_codes))
    lines.append("")
    lines.append("### Data sources" if en else "### 数据来源")
    lines.append("")
    src_rows = []
    for src_item in sat.get("sources") or []:
        if isinstance(src_item, Mapping):
            src_rows.append([_cell(src_item.get("kind")), _cell(src_item.get("format")),
                             _cell(src_item.get("path") or "inline"), _cell(src_item.get("sha256") or "—")])
    if src_rows:
        lines.extend(_md_table(["kind", "format", "path", "sha256"], src_rows))
    else:
        lines.append("- No source record (NOT_RUN)." if en else "- 无来源记录（NOT_RUN）。")
    lines.append("")
    return lines


def _render_quality(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 质量、警告与关键 Caveat", ""]
    status = ctx.get("status") if ctx.get("status") in VALID_STATUSES else "NOT_RUN"
    lines.append(f"- Context overall status: {_line_value(status)}")
    errors = ctx.get("errors") if isinstance(ctx.get("errors"), list) else []
    warnings = ctx.get("warnings") if isinstance(ctx.get("warnings"), list) else []
    caveats = ctx.get("caveats") if isinstance(ctx.get("caveats"), list) else []
    checks = ctx.get("checks") if isinstance(ctx.get("checks"), list) else []
    lines.append("")
    lines.append("### 检查")
    lines.append("")
    check_rows = []
    for ch in checks:
        if isinstance(ch, Mapping):
            check_rows.append([
                _cell(ch.get("case_id")), _cell(ch.get("id")),
                _cell(ch.get("status")), _line_value(ch.get("message")),
            ])
    lines.extend(_md_table(["case_id", "check", "status", "message"], check_rows))
    lines.append("")
    lines.append("### 结构化错误/警告")
    lines.append("")
    if errors:
        err_rows = []
        for e in errors:
            if isinstance(e, Mapping):
                err_rows.append([
                    _cell(e.get("severity")), _cell(e.get("code")), _cell(e.get("case_id")),
                    _cell(e.get("source")), _cell(e.get("path")),
                    _cell(_clarify_warning(e.get("message", ""))),
                ])
        lines.extend(_md_table(["severity", "code", "case_id", "source", "path", "message"], err_rows))
    else:
        lines.append("_无输入/一致性错误。_")
    lines.append("")
    lines.append("### 关键 Caveat / 限制")
    lines.append("")
    if caveats:
        cav_rows = []
        for cav in caveats:
            if isinstance(cav, Mapping):
                cav_rows.append([
                    _cell(cav.get("severity")), _cell(cav.get("case_id") or "-"),
                    _cell(cav.get("id")), _cell(cav.get("source")),
                    _line_value(_clarify_warning(cav.get("message", ""))),
                ])
            else:
                cav_rows.append(["-", "-", "-", "caveat", _line_value(_clarify_warning(cav))])
        lines.extend(_md_table(["severity", "case_id", "id", "source", "message"], cav_rows))
    else:
        lines.append("_context 未报告额外 caveat；请仍结合各工况收敛/质量状态审阅。_")
    lines.append("")
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    plan_limits = study.get("limitations") if isinstance(study.get("limitations"), list) else []
    stab_limits = stability.get("limitations") if isinstance(stability.get("limitations"), list) else []
    limitations = []
    for lim in list(stab_limits) + list(plan_limits):
        text = _line_value(lim)
        if text not in limitations:
            limitations.append(text)
    if limitations:
        lines.append("### 方法/适用范围限制")
        lines.append("")
        for lim in limitations[:30]:
            lines.append(f"- {lim}")
        lines.append("")
    if warnings:
        lines.append("### 警告文本")
        lines.append("")
        for w in warnings:
            lines.append(f"- {_line_value(_clarify_warning(w))}")
        lines.append("")
    lines.append("- 本报告由只读 ReportContext 离线渲染；不启动 Fluent/求解器，不重新推导数值，不伪造图表或数据。")
    lines.append("")
    return lines


def _render_artifacts_and_figures(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## 工件与源文件清单", ""]
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    art_rows = []
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        for art in c.get("artifacts") or []:
            if isinstance(art, Mapping):
                art_rows.append([
                    _cell(c.get("case_id")), _cell(art.get("role")), _cell(art.get("path")),
                    _cell(art.get("kind")), _cell(art.get("exists")), _cell(art.get("bytes")),
                    _cell(art.get("sha256")),
                ])
    lines.extend(_md_table(["case_id", "role", "path", "kind", "exists", "bytes", "sha256"], art_rows))
    lines.append("")
    figures = ctx.get("figures") if isinstance(ctx.get("figures"), list) else []
    lines.append("### 登记图件（仅路径引用，无外链）")
    lines.append("")
    if figures:
        fig_rows = []
        for f in figures:
            if isinstance(f, Mapping):
                fig_rows.append([_cell(f.get("kind")), _cell(f.get("path")), _cell(f.get("caption")),
                                 _cell(f.get("exists")), _cell(f.get("sha256"))])
        lines.extend(_md_table(["kind", "path", "caption", "exists", "sha256"], fig_rows))
    else:
        lines.append("_无登记图件（NOT_RUN；未生成或未登记图表）。_")
    lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    mesh_rows = tables.get("mesh_rows") if isinstance(tables.get("mesh_rows"), list) else []
    lines.append("### 网格/输入哈希")
    lines.append("")
    lines.extend(_md_table(["case_id", "grid_id", "mesh_sha256", "yaml_sha256", "snapshot_sha256"], mesh_rows))
    lines.append("")
    return lines


def _render_legacy_sections(ctx: Mapping[str, Any]) -> List[str]:
    lines = ["## 旧版 Context 摘要（1.0 兼容）", ""]
    sections = ctx.get("sections") if isinstance(ctx.get("sections"), Mapping) else {}
    for key in ("objective", "setup", "boundary", "mesh", "residuals", "forces", "warnings"):
        lines.append(f"### {key}")
        lines.append("")
        lines.append(str(sections.get(key) or "NOT_RUN"))
        lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    for key in ("residual_rows", "forces_rows", "mesh_rows"):
        rows = tables.get(key)
        if isinstance(rows, list) and rows:
            lines.append(f"### {key}")
            lines.append("")
            max_cols = max((len(r) for r in rows if isinstance(r, list)), default=1)
            lines.extend(_md_table([f"col{i}" for i in range(max_cols)],
                                   [[_cell(v) for v in (r if isinstance(r, list) else [r])] for r in rows]))
            lines.append("")
    figs = ctx.get("figures") if isinstance(ctx.get("figures"), list) else []
    lines.append("### figures")
    lines.append("")
    for f in figs:
        if isinstance(f, Mapping):
            lines.append(f"- {_cell(f.get('caption'))}: `{_cell(f.get('path'))}`")
    if not figs:
        lines.append("- NOT_RUN")
    lines.append("")
    return lines


def _en_message(value: Any) -> str:
    return localize_known_message(_clarify_warning(value), "en")


def _render_study_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Study objective and plan", ""]
    plan = ctx.get("plan")
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    if not isinstance(plan, Mapping) and not study:
        lines.extend(["No study plan provided (NOT_RUN).", ""])
        return lines
    goal = study.get("goal") if isinstance(study.get("goal"), Mapping) else (
        plan.get("goal") if isinstance(plan, Mapping) and isinstance(plan.get("goal"), Mapping) else {})
    lines.append(f"- Goal: {_line_value(goal.get('summary') or goal.get('description') or goal.get('objective'))}")
    lines.append(f"- Plan id: {_line_value(study.get('plan_id') or (plan.get('plan_id') if isinstance(plan, Mapping) else None))}")
    lines.append(f"- Plan hash: {_line_value(study.get('plan_hash') or (plan.get('plan_hash') if isinstance(plan, Mapping) else None))}")
    lines.append(f"- Plan status: {_line_value(plan.get('status') if isinstance(plan, Mapping) else None)}")
    template = study.get("template") if isinstance(study.get("template"), Mapping) else {}
    lines.append(f"- Template id/version: {_line_value(template.get('id'))} / {_line_value(template.get('version'))}")
    outputs = study.get("outputs")
    if isinstance(outputs, list) and outputs:
        lines.append("- Requested outputs: " + ", ".join(_line_value(x) for x in outputs))
    else:
        lines.append("- Requested outputs: NOT_RUN")
    plan_outputs = None
    if isinstance(plan, Mapping):
        st = plan.get("study") if isinstance(plan.get("study"), Mapping) else {}
        plan_outputs = (plan.get("outputs") or study.get("outputs") or goal.get("canonical_outputs")
                        or goal.get("outputs") or st.get("outputs"))
    if isinstance(plan_outputs, Mapping):
        lines.append("- Output contract:")
        for oid, meta_o in plan_outputs.items():
            if isinstance(meta_o, Mapping):
                lines.append(
                    f"  - {oid}: status={_line_value(meta_o.get('status'))}; owner={_line_value(meta_o.get('owner'))}; "
                    f"reason={_line_value(meta_o.get('reason'))}"
                )
    elif isinstance(plan_outputs, list) and plan_outputs:
        lines.append("- Output contract: " + ", ".join(_line_value(x) for x in plan_outputs))
    assumptions = study.get("assumptions")
    if isinstance(assumptions, list) and assumptions:
        lines.append("- Assumptions:")
        for a in assumptions[:20]:
            lines.append(f"  - {_line_value(a.get('message') if isinstance(a, Mapping) else a)}")
    questions = study.get("questions")
    if isinstance(questions, list) and questions:
        lines.append("- Open questions / missing inputs (required):")
        for q in questions[:30]:
            if isinstance(q, Mapping):
                lines.append(
                    f"  - {_line_value(q.get('id'))}: required={_line_value(q.get('required', True))}; "
                    f"{_line_value(q.get('prompt') or q.get('why'))}"
                )
    lines.append(f"- Aggregates: {_line_value(ctx.get('aggregates') if ctx.get('aggregates') is not None else None)}")
    lines.append("")
    return lines


def _source_hash_lines_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = []
    ch = ctx.get("context_hash")
    if ch:
        lines.append(f"- Context hash (sha256): `{ch}`")
    else:
        lines.append("- Context hash (sha256): NOT_RUN (not declared; the manifest records the recomputed value)")
    sources = ctx.get("sources") if isinstance(ctx.get("sources"), Mapping) else {}
    snap_sources = sources.get("snapshots") if isinstance(sources.get("snapshots"), list) else []
    if snap_sources:
        lines.append("- Snapshot sources:")
        for s in snap_sources:
            if not isinstance(s, Mapping):
                continue
            lines.append(
                f"  - case_id={_line_value(s.get('case_id'))}; origin={_line_value(s.get('origin'))}; "
                f"path={_line_value(s.get('path'))}; sha256={_line_value(s.get('sha256'))}"
            )
    else:
        lines.append("- Snapshot sources: NOT_RUN")
    for key, label in (("plan", "Plan source"), ("stability_result", "Stability source")):
        src = sources.get(key)
        if isinstance(src, Mapping):
            lines.append(
                f"- {label}: path={_line_value(src.get('path'))}; sha256={_line_value(src.get('sha256'))}; "
                f"origin={_line_value(src.get('origin'))}"
            )
        else:
            lines.append(f"- {label}: NOT_RUN")
    prov = ctx.get("provenance") if isinstance(ctx.get("provenance"), Mapping) else {}
    if prov:
        lines.append(
            f"- Provenance: builder={_line_value(prov.get('context_builder'))} "
            f"v={_line_value(prov.get('context_builder_version'))}; "
            f"plan_hash={_line_value(prov.get('plan_hash'))}; read_only={_line_value(prov.get('read_only'))}"
        )
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
    src_files = meta.get("source_files") if isinstance(meta.get("source_files"), list) else []
    if src_files:
        lines.append("- Source files: " + "; ".join(f"`{f}`" for f in src_files))
    return lines


def _render_case_table_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Cases and run status", ""]
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    rows = tables.get("cases_rows") if isinstance(tables.get("cases_rows"), list) else []
    headers = ["case_id", "config_name", "run_status", "raw_status", "derived_status", "status",
               "mach", "alpha_deg", "planned_delta_deg", "mesh_variant", "converged",
               "forces_complete", "quality"]
    if rows:
        lines.extend(_md_table(headers, rows))
    elif ctx.get("cases"):
        derived_rows = []
        for c in ctx.get("cases") or []:
            if not isinstance(c, Mapping):
                continue
            cond = c.get("conditions") if isinstance(c.get("conditions"), Mapping) else {}
            flags = c.get("flags") if isinstance(c.get("flags"), Mapping) else {}
            planned = c.get("planned_conditions") if isinstance(c.get("planned_conditions"), Mapping) else {}
            derived_rows.append([
                _cell(c.get("case_id")), _cell(c.get("config_name")),
                _cell((c.get("run") or {}).get("status") if isinstance(c.get("run"), Mapping) else None),
                _cell(c.get("raw_status")), _cell(c.get("derived_status")), _cell(c.get("status")),
                _cell(cond.get("mach")), _cell(cond.get("alpha_deg")), _cell(planned.get("delta_deg")),
                _cell(planned.get("mesh_variant_key")), _cell(c.get("converged")),
                _cell(flags.get("forces_complete")), _cell((c.get("quality") or {}).get("status")
                                                           if isinstance(c.get("quality"), Mapping) else None),
            ])
        lines.extend(_md_table(headers, derived_rows))
    else:
        lines.extend(_md_table(headers, []))
    lines.append("")
    if not rows and not ctx.get("cases"):
        lines.append("_No case data (NOT_RUN)._")
        lines.append("")
    return lines


def _render_reference_and_conditions_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Conditions, reference values, and coordinate/sign conventions", ""]
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    plan = ctx.get("plan") if isinstance(ctx.get("plan"), Mapping) else {}
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    plan_study = plan.get("study") if isinstance(plan.get("study"), Mapping) else {}
    reference_any = None
    axes_any = None
    sign_any = None
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        if reference_any is None and isinstance(c.get("reference"), Mapping) and c.get("reference"):
            reference_any = c.get("reference")
        if axes_any is None and c.get("axes") is not None:
            axes_any = c.get("axes")
        if sign_any is None and c.get("sign") is not None:
            sign_any = c.get("sign")
    if reference_any is None and isinstance(plan_study.get("reference"), Mapping):
        reference_any = plan_study.get("reference")
    if reference_any is None and isinstance(study.get("reference"), Mapping):
        reference_any = study.get("reference")
    if axes_any is None:
        axes_any = plan_study.get("axes") or study.get("axes")
    if sign_any is None:
        sign_any = plan.get("conventions") or plan_study.get("conventions") or study.get("conventions")
    lines.append(f"- Reference: {_line_value(reference_any)}")
    lines.append(f"- Axes: {_line_value(axes_any)}")
    lines.append(f"- Sign conventions: {_line_value(sign_any)}")
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    conv = stability.get("conventions")
    if isinstance(conv, Mapping):
        lines.append(f"- Stability convention status: {_line_value(conv.get('status'))}")
        if conv.get("canonical_target") is not None:
            lines.append(f"- Stability target convention: {_line_value(conv.get('canonical_target'))}")
        if conv.get("reasons"):
            lines.append(f"- Convention reasons: {'; '.join(str(x) for x in conv.get('reasons') or [])}")
    lines.append("")
    lines.append("### Per-case reference values / conventions")
    ref_rows = []
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        cond = c.get("conditions") if isinstance(c.get("conditions"), Mapping) else {}
        planned = c.get("planned_conditions") if isinstance(c.get("planned_conditions"), Mapping) else {}
        ref = c.get("reference") if isinstance(c.get("reference"), Mapping) else {}
        ref_rows.append([
            _cell(c.get("case_id")), _cell(cond.get("mach")), _cell(cond.get("alpha_deg")),
            _cell(cond.get("beta_deg")), _cell(planned.get("delta_deg")),
            _cell(planned.get("mesh_variant_key")),
            _cell(ref.get("S_ref_m2")), _cell(ref.get("d_ref_m")),
            _cell(c.get("sign") if c.get("sign") is not None else None),
        ])
    lines.extend(_md_table(["case_id", "mach", "alpha_deg", "beta_deg", "planned_delta_deg",
                            "mesh_variant", "S_ref_m2", "d_ref_m", "sign"], ref_rows))
    lines.append("")
    return lines


def _render_forces_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Forces, moments, and coefficients", ""]
    transient = _is_transient_context(ctx)
    if transient:
        lines.append("> **Transient reading note**: The CL/CD/CM values below are the last recorded "
                     "single-time values (final-step instantaneous values); they are not cycle means, "
                     "saturation statistics, or time averages. Without force-history statistics, they "
                     "must not be treated as primary performance results.")
        lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    rows = tables.get("forces_rows") if isinstance(tables.get("forces_rows"), list) else []
    force_headers = ["case_id", "CL", "CD", "CM", "body_force_N", "body_moment_Nm",
                     "forces_complete", "moments_complete"]
    if transient:
        force_headers[1:4] = ["CL (final-step instantaneous)", "CD (final-step instantaneous)",
                              "CM (final-step instantaneous)"]
    lines.extend(_md_table(force_headers, rows))
    lines.append("")
    lines.append("### Residuals and convergence evidence")
    lines.append("")
    residual_rows = tables.get("residual_rows") if isinstance(tables.get("residual_rows"), list) else []
    lines.extend(_md_table(["case_id", "equation/final", "last/final value", "threshold", "state", "raw_status"], residual_rows))
    lines.append("")
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    unconverged = [str(c.get("case_id")) for c in cases
                   if isinstance(c, Mapping) and c.get("snapshot_present") and c.get("converged") is not True]
    if unconverged:
        lines.append("> Convergence warning: run_status=success only means the solver workflow completed; "
                     "it does not mean the residuals converged. The following cases did not meet the "
                     f"strict convergence criterion; their values are for diagnostics only: {', '.join(unconverged)}.")
        lines.append("")
    if cases:
        lines.append("### Convergence flags (per case)")
        conv_rows = []
        for c in cases:
            if not isinstance(c, Mapping):
                continue
            conv = c.get("convergence") if isinstance(c.get("convergence"), Mapping) else {}
            flags = c.get("flags") if isinstance(c.get("flags"), Mapping) else {}
            conv_rows.append([
                _cell(c.get("case_id")), _cell(flags.get("converged") if "converged" in flags else c.get("converged")),
                _cell(flags.get("strict_convergence")),
                _cell(conv.get("state")), _cell(conv.get("severity")), _cell(conv.get("evidence_status", conv.get("evidence"))),
                _cell(c.get("convergence_claimed")), _cell(c.get("raw_status")),
            ])
        lines.extend(_md_table(["case_id", "converged", "strict_convergence", "state", "severity",
                                "evidence", "claimed", "raw_status"], conv_rows))
        lines.append("")
    return lines


def _render_stability_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Stability and derived results", ""]
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    present = bool(stability.get("present"))
    status = stability.get("status") if stability.get("status") in VALID_STATUSES else "NOT_RUN"
    lines.append(f"- Stability result present: {_line_value(present)}")
    lines.append(f"- Stability overall status: {_line_value(status)}")
    if isinstance(stability.get("narrative"), Mapping):
        lines.append(f"- Stability summary: {_line_value(stability['narrative'].get('summary'))}")
        lines.append(f"- Trim summary: {_line_value(stability['narrative'].get('trim'))}")
    elif stability.get("narrative") is not None:
        lines.append(f"- Stability narrative: {_line_value(stability.get('narrative'))}")
    if stability.get("plan_hash") is not None or stability.get("plan_hash_matches") is not None:
        lines.append(f"- Stability plan hash: {_line_value(stability.get('plan_hash'))}; "
                     f"matches={_line_value(stability.get('plan_hash_matches'))}")
    lines.append("- Convention: statuses are limited to PASS/WARN/FAIL/NOT_RUN; the value stays null and "
                 "displays NOT_RUN for NOT_RUN and FAIL. Physical quantities are not recomputed here, and "
                 "unconverged or engineering-reference results are not labelled validation-grade PASS.")
    lines.append("")
    rows = tables.get("stability_summary_rows") if isinstance(tables.get("stability_summary_rows"), list) else []
    if not rows and isinstance(stability.get("metrics"), list):
        rows = []
        for m in stability.get("metrics") or []:
            if isinstance(m, Mapping):
                rows.append([
                    _cell(m.get("id")), _cell(m.get("status")), _cell(m.get("value")), _cell(m.get("unit")),
                    "; ".join(str(x) for x in (m.get("reasons") or [])),
                    "; ".join(str(x) for x in (m.get("caveats") or [])),
                ])
    lines.append("### Derived metric summary")
    lines.append("")
    lines.extend(_md_table(["metric_id", "status", "value", "unit", "reasons", "caveats"], rows))
    lines.append("")
    case_rows = tables.get("stability_cases_rows") if isinstance(tables.get("stability_cases_rows"), list) else []
    lines.append("### Per-case derived / stability metrics")
    lines.append("")
    lines.extend(_md_table(["case_id", "config_name", "status", "C_N", "C_m", "C_m_CG",
                            "alpha_deg", "delta_deg", "reasons", "caveats"], case_rows))
    lines.append("")
    trim_rows = tables.get("trim_rows") if isinstance(tables.get("trim_rows"), list) else []
    lines.append("### Trim table")
    lines.append("")
    if trim_rows:
        trim_cols = max((len(r) for r in trim_rows if isinstance(r, list)), default=1)
        trim_headers = ["trim_status_or_1", "value_or_2", "unit_or_3", "reasons_or_4", "extra"][:trim_cols]
        if trim_cols > len(trim_headers):
            trim_headers = [f"trim_col{i + 1}" for i in range(trim_cols)]
        lines.extend(_md_table(trim_headers, trim_rows))
    else:
        lines.append("_No trim results (NOT_RUN)._")
    lines.append("")
    return lines


def _render_quality_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Quality, warnings, and key caveats", ""]
    status = ctx.get("status") if ctx.get("status") in VALID_STATUSES else "NOT_RUN"
    lines.append(f"- Overall context status: {_line_value(status)}")
    errors = ctx.get("errors") if isinstance(ctx.get("errors"), list) else []
    warnings = ctx.get("warnings") if isinstance(ctx.get("warnings"), list) else []
    caveats = ctx.get("caveats") if isinstance(ctx.get("caveats"), list) else []
    checks = ctx.get("checks") if isinstance(ctx.get("checks"), list) else []
    lines.append("")
    lines.append("### Checks")
    lines.append("")
    check_rows = []
    for ch in checks:
        if isinstance(ch, Mapping):
            check_rows.append([
                _cell(ch.get("case_id")), _cell(ch.get("id")),
                _cell(ch.get("status")), _line_value(_en_message(ch.get("message"))),
            ])
    lines.extend(_md_table(["case_id", "check", "status", "message"], check_rows))
    lines.append("")
    lines.append("### Structured errors / warnings")
    lines.append("")
    if errors:
        err_rows = []
        for e in errors:
            if isinstance(e, Mapping):
                err_rows.append([
                    _cell(e.get("severity")), _cell(e.get("code")), _cell(e.get("case_id")),
                    _cell(e.get("source")), _cell(e.get("path")),
                    _cell(_en_message(e.get("message", ""))),
                ])
        lines.extend(_md_table(["severity", "code", "case_id", "source", "path", "message"], err_rows))
    else:
        lines.append("_No input/consistency errors._")
    lines.append("")
    lines.append("### Key caveats / limitations")
    lines.append("")
    if caveats:
        cav_rows = []
        for cav in caveats:
            if isinstance(cav, Mapping):
                cav_rows.append([
                    _cell(cav.get("severity")), _cell(cav.get("case_id") or "-"),
                    _cell(cav.get("id")), _cell(cav.get("source")),
                    _line_value(_en_message(cav.get("message", ""))),
                ])
            else:
                cav_rows.append(["-", "-", "-", "caveat", _line_value(_en_message(cav))])
        lines.extend(_md_table(["severity", "case_id", "id", "source", "message"], cav_rows))
    else:
        lines.append("_No additional caveats were reported by the context; review each case's "
                     "convergence/quality status._")
    lines.append("")
    stability = ctx.get("stability") if isinstance(ctx.get("stability"), Mapping) else {}
    study = ctx.get("study") if isinstance(ctx.get("study"), Mapping) else {}
    plan_limits = study.get("limitations") if isinstance(study.get("limitations"), list) else []
    stab_limits = stability.get("limitations") if isinstance(stability.get("limitations"), list) else []
    limitations = []
    for lim in list(stab_limits) + list(plan_limits):
        text = _en_message(_line_value(lim))
        if text not in limitations:
            limitations.append(text)
    if limitations:
        lines.append("### Method / applicability limitations")
        lines.append("")
        for lim in limitations[:30]:
            lines.append(f"- {lim}")
        lines.append("")
    if warnings:
        lines.append("### Warning text")
        lines.append("")
        for w in warnings:
            lines.append(f"- {_line_value(_en_message(w))}")
        lines.append("")
    lines.append("- This report was rendered offline from the read-only ReportContext; no Fluent/solver "
                 "was launched, no quantities were re-derived, and no figures or data were fabricated.")
    lines.append("")
    return lines


def _render_artifacts_and_figures_en(ctx: Mapping[str, Any]) -> List[str]:
    lines: List[str] = ["## Artifacts and source-file inventory", ""]
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    art_rows = []
    for c in cases:
        if not isinstance(c, Mapping):
            continue
        for art in c.get("artifacts") or []:
            if isinstance(art, Mapping):
                art_rows.append([
                    _cell(c.get("case_id")), _cell(art.get("role")), _cell(art.get("path")),
                    _cell(art.get("kind")), _cell(art.get("exists")), _cell(art.get("bytes")),
                    _cell(art.get("sha256")),
                ])
    lines.extend(_md_table(["case_id", "role", "path", "kind", "exists", "bytes", "sha256"], art_rows))
    lines.append("")
    figures = ctx.get("figures") if isinstance(ctx.get("figures"), list) else []
    lines.append("### Registered figures (path references only; no external links)")
    lines.append("")
    if figures:
        fig_rows = []
        for f in figures:
            if isinstance(f, Mapping):
                fig_rows.append([_cell(f.get("kind")), _cell(f.get("path")), _cell(f.get("caption")),
                                 _cell(f.get("exists")), _cell(f.get("sha256"))])
        lines.extend(_md_table(["kind", "path", "caption", "exists", "sha256"], fig_rows))
    else:
        lines.append("_No registered figures (NOT_RUN; none generated or registered)._")
    lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    mesh_rows = tables.get("mesh_rows") if isinstance(tables.get("mesh_rows"), list) else []
    lines.append("### Mesh / input hashes")
    lines.append("")
    lines.extend(_md_table(["case_id", "grid_id", "mesh_sha256", "yaml_sha256", "snapshot_sha256"], mesh_rows))
    lines.append("")
    return lines


def _render_legacy_sections_en(ctx: Mapping[str, Any]) -> List[str]:
    lines = ["## Legacy Context summary (1.0 compatibility)", ""]
    sections = ctx.get("sections") if isinstance(ctx.get("sections"), Mapping) else {}
    for key in ("objective", "setup", "boundary", "mesh", "residuals", "forces", "warnings"):
        lines.append(f"### {key}")
        lines.append("")
        lines.append(_en_message(sections.get(key) or "NOT_RUN"))
        lines.append("")
    tables = ctx.get("tables") if isinstance(ctx.get("tables"), Mapping) else {}
    for key in ("residual_rows", "forces_rows", "mesh_rows"):
        rows = tables.get(key)
        if isinstance(rows, list) and rows:
            lines.append(f"### {key}")
            lines.append("")
            max_cols = max((len(r) for r in rows if isinstance(r, list)), default=1)
            lines.extend(_md_table([f"col{i}" for i in range(max_cols)],
                                   [[_cell(v) for v in (r if isinstance(r, list) else [r])] for r in rows]))
            lines.append("")
    figs = ctx.get("figures") if isinstance(ctx.get("figures"), list) else []
    lines.append("### figures")
    lines.append("")
    for f in figs:
        if isinstance(f, Mapping):
            lines.append(f"- {_cell(f.get('caption'))}: `{_cell(f.get('path'))}`")
    if not figs:
        lines.append("- NOT_RUN")
    lines.append("")
    return lines


def _simulated_cases(ctx: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    cases = ctx.get("cases") if isinstance(ctx.get("cases"), list) else []
    return [c for c in cases
            if isinstance(c, Mapping)
            and (c.get("simulated") is True
                 or str(c.get("backend") or "") == "fake")]


def _evidence_appendix_lines(
    ctx: Mapping[str, Any],
    *,
    language: str,
    include_evidence: bool,
    kb_dir: Any = None,
    loader: Any = None,
    max_citations: Any = None,
) -> List[str]:
    """Render verified-KB citations (fail-closed, never mutates ``ctx``)."""
    if not include_evidence:
        return []
    try:
        from cfdautopipe import report_evidence as _rev
        block = _rev.ensure_report_evidence(
            ctx, include_evidence=True, kb_dir=kb_dir, loader=loader,
            max_citations=(_rev.DEFAULT_MAX_CITATIONS
                           if max_citations is None else max_citations))
        if block is None:
            return []
        return _rev.render_evidence_appendix(block, language=language)
    except Exception:
        try:
            from cfdautopipe import report_evidence as _rev
            block = _rev.unavailable_block(
                "evidence_assembler_unavailable",
                max_citations=(_rev.DEFAULT_MAX_CITATIONS
                               if max_citations is None else max_citations),
                warning="report evidence assembler unavailable; no verified evidence cited",
            )
            return _rev.render_evidence_appendix(block, language=language)
        except Exception:
            if str(language or "").lower().startswith("en"):
                return [
                    "## Knowledge-base evidence references", "",
                    "No verified knowledge-base evidence matched (no citation was fabricated).",
                    "",
                ]
            return [
                "## 知识库证据引用", "",
                "未匹配到已核验知识库证据（不自动补造引用）。", "",
            ]


def _render_markdown_en(ctx: Mapping[str, Any], language: str, *,
                        include_evidence: bool = True,
                        kb_dir: Any = None, loader: Any = None,
                        max_citations: Any = None) -> str:
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
    lines: List[str] = []
    title_id = ctx.get("case_id") or "report-context"
    lines.append(f"# CFD Research Report Summary: {title_id}")
    lines.append("")
    simulated = _simulated_cases(ctx)
    if simulated:
        scenario = simulated[0].get("scenario")
        lines.append("> **SIMULATED RUN (not a real CFD solve)** — backend=fake"
                     + (f", scenario={scenario}" if scenario else "")
                     + ". Results are for development/testing only and must NOT be used as verification results.")
        lines.append("")
    lines.append(f"- Generated at (context meta.generated_at): {_line_value(meta.get('generated_at'))}")
    lines.append(f"- Context schema version: {_line_value(ctx.get('schema_version'))}")
    lines.append(f"- Domain / analysis_type: {_line_value(ctx.get('domain'))} / {_line_value(ctx.get('analysis_type'))}")
    lines.append(f"- Overall context status: {_line_value(ctx.get('status'))}")
    lines.append(f"- Language: {language}")
    if _is_transient_context(ctx):
        sat_block = ctx.get("saturation")
        if isinstance(sat_block, Mapping):
            lines.append("- Reading note: transient/unsteady analysis; the force coefficient table gives "
                         "final-step single-time instantaneous values. Cycle/saturation statistics are "
                         "reported separately in the saturation statistics and verification status section.")
        else:
            lines.append("- Reading note: transient/unsteady analysis; the force coefficient table gives "
                         "final-step single-time instantaneous values and includes no cycle statistics.")
    lines.append("")
    lines.extend(_render_study_en(ctx))
    lines.extend(["## Sources and hashes", ""])
    lines.extend(_source_hash_lines_en(ctx))
    lines.append("")
    has_structured = bool(ctx.get("cases")) or bool(ctx.get("plan")) or bool((ctx.get("stability") or {}).get("present")) or ctx.get("schema_version") == "1.1"
    if not has_structured:
        lines.extend(_render_legacy_sections_en(ctx))
    lines.extend(_render_case_table_en(ctx))
    lines.extend(_render_reference_and_conditions_en(ctx))
    lines.extend(_render_forces_en(ctx))
    lines.extend(_render_stability_en(ctx))
    lines.extend(_render_saturation(ctx, en=True))
    lines.extend(_render_quality_en(ctx))
    lines.extend(_render_artifacts_and_figures_en(ctx))
    if ctx.get("schema_version") == "1.0" and (ctx.get("sections") or {}):
        lines.extend(["## Legacy sections text", ""])
        for k, v in (ctx.get("sections") or {}).items():
            lines.append(f"### {k}")
            lines.append("")
            lines.append(_en_message(v) if v is not None else "NOT_RUN")
            lines.append("")
    lines.extend(_evidence_appendix_lines(
        ctx, language="en", include_evidence=include_evidence,
        kb_dir=kb_dir, loader=loader, max_citations=max_citations))
    lines.append("---")
    lines.append("_No external links, new dependencies, or LLM used; this file was rendered by the "
                 "built-in Markdown exporter from a read-only ReportContext._")
    lines.append("")
    return "\n".join(lines)


def render_markdown(context: Mapping[str, Any], language: Optional[str] = None, *,
                    include_evidence: bool = True,
                    kb_dir: Any = None, loader: Any = None,
                    max_citations: Any = None) -> str:
    """Render a deterministic human-readable Markdown study summary.

    Pure function over context content; no network/solver access and no
    mutation of ``context``.  With ``include_evidence=True`` (default) it may
    read the local read-only verified knowledge base to assemble the evidence
    appendix (unless the context already records ``evidence_matches``).
    Raises ``ValueError`` for a structurally invalid context (export_report
    catches and records it in the manifest).
    """
    ctx, problems = _infer_context(context)
    if ctx is None:
        raise ValueError("; ".join(problems))
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
    selected = pick_language(explicit=language, metadata=meta.get("lang"), default="zh")
    if selected == "en":
        return _render_markdown_en(
            ctx, selected, include_evidence=include_evidence, kb_dir=kb_dir,
            loader=loader, max_citations=max_citations)
    lines: List[str] = []
    title_id = ctx.get("case_id") or "report-context"
    lines.append(f"# CFD 研究报告摘要：{title_id}")
    lines.append("")
    simulated = _simulated_cases(ctx)
    if simulated:
        scenario = simulated[0].get("scenario")
        lines.append("> **模拟运行（非真实求解）** — backend=fake"
                     + (f"，场景 scenario={scenario}" if scenario else "")
                     + "。结果仅用于开发/测试，不可作为验证结果或正式交付依据。")
        lines.append("")
    lines.append(f"- 生成日期（context meta.generated_at）: {_line_value(meta.get('generated_at'))}")
    lines.append(f"- Context schema version: {_line_value(ctx.get('schema_version'))}")
    lines.append(f"- Domain / analysis_type: {_line_value(ctx.get('domain'))} / {_line_value(ctx.get('analysis_type'))}")
    lines.append(f"- Overall context status: {_line_value(ctx.get('status'))}")
    display_language = _line_value(meta.get('lang')) if language is None else selected
    lines.append(f"- Language: {display_language}")
    if _is_transient_context(ctx):
        sat_block = ctx.get("saturation")
        if isinstance(sat_block, Mapping):
            lines.append("- 读数提示: 瞬态/非定常分析；力系数表为末步单时刻瞬时值；周期/饱和统计另见“饱和统计与验证状态”区块。")
        else:
            lines.append("- 读数提示: 瞬态/非定常分析；力系数表为末步单时刻瞬时值，未附周期统计。")
    lines.append("")
    lines.extend(_render_study(ctx))
    lines.extend(["## 来源与哈希", ""])
    lines.extend(_source_hash_lines(ctx))
    lines.append("")
    # If a legacy 1.0 minimal context lacks structured cases/stability, show its legacy data too.
    has_structured = bool(ctx.get("cases")) or bool(ctx.get("plan")) or bool(ctx.get("stability", {}).get("present")) or ctx.get("schema_version") == "1.1"
    if not has_structured:
        lines.extend(_render_legacy_sections(ctx))
    lines.extend(_render_case_table(ctx))
    lines.extend(_render_reference_and_conditions(ctx))
    lines.extend(_render_forces(ctx))
    lines.extend(_render_stability(ctx))
    lines.extend(_render_saturation(ctx, en=False))
    lines.extend(_render_quality(ctx))
    lines.extend(_render_artifacts_and_figures(ctx))
    if ctx.get("schema_version") == "1.0" and (ctx.get("sections") or {}):
        # Keep old section text visible for legacy readers even if also structured fields were added.
        lines.extend(["## 旧版 sections 文本", ""])
        for k, v in (ctx.get("sections") or {}).items():
            lines.append(f"### {k}")
            lines.append("")
            lines.append(str(v) if v is not None else "NOT_RUN")
            lines.append("")
    lines.extend(_evidence_appendix_lines(
        ctx, language="zh", include_evidence=include_evidence,
        kb_dir=kb_dir, loader=loader, max_citations=max_citations))
    lines.append("---")
    lines.append("_无外链、无新依赖、无 LLM；本文件由内置 Markdown exporter 从只读 ReportContext 渲染。_")
    lines.append("")
    return "\n".join(lines)


class MarkdownExporter:
    """Minimal exporter protocol implementation (render only)."""

    name = EXPORTER_NAME
    version = EXPORTER_VERSION
    output_format = EXPORTER_FORMAT
    media_type = EXPORTER_MEDIA_TYPE

    def render(self, context: Mapping[str, Any], *, language: Optional[str] = None,
               include_evidence: bool = True, kb_dir: Any = None,
               loader: Any = None, max_citations: Any = None) -> str:
        return render_markdown(
            context, language=language, include_evidence=include_evidence,
            kb_dir=kb_dir, loader=loader, max_citations=max_citations)

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name, "version": self.version,
            "format": self.output_format, "media_type": self.media_type,
            "template_id": TEMPLATE_ID, "template_version": TEMPLATE_VERSION,
        }


def _docx_clean_text(text: str) -> str:
    return str(text).replace("`", "").replace("**", "")


def _docx_emphasis(text: str) -> Tuple[str, bool]:
    text = str(text).strip()
    if (len(text) > 2 and text.startswith("_") and text.endswith("_")
            and not text.startswith("__") and not text.endswith("__")):
        return _docx_clean_text(text[1:-1]), True
    return _docx_clean_text(text), False


def _docx_split_table_row(line: str) -> List[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    cells: List[str] = []
    for part in re.split(r"(?<!\\)\|", raw):
        text = part.strip().replace("\\|", "|").replace("\\\\", "\\")
        text = text.replace("<br>", "\n").replace("`", "")
        cells.append(text)
    return cells


def _docx_style_font(style, *, size: float, bold: bool = False) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    style.font.name = "Calibri"
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), "Calibri")
    rfonts.set(qn("w:hAnsi"), "Calibri")
    rfonts.set(qn("w:eastAsia"), "Microsoft YaHei")


def _docx_display_width(text: Any) -> int:
    """Rough rendered width: CJK/full-width glyphs count double."""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(text))


def _docx_add_table(doc, header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Emu, Pt, RGBColor

    ncols = max(len(header), max((len(r) for r in rows), default=0))
    if ncols == 0:
        return
    table = doc.add_table(rows=1 + len(rows), cols=ncols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    # Constrain the table to the page content width; columns get proportional
    # fixed widths (long columns wrap inside the cell, never past the margin).
    section = doc.sections[-1]
    try:
        content_width = int(section.page_width - section.left_margin - section.right_margin)
    except Exception:  # noqa: BLE001
        content_width = int(Cm(26.5))
    content_width = max(content_width, int(Cm(8.0)))
    weights = []
    for j in range(ncols):
        texts = [header[j] if j < len(header) else ""]
        texts += [r[j] if j < len(r) else "" for r in rows]
        longest = max((_docx_display_width(t) for t in texts), default=6)
        weights.append(float(min(38, max(6, longest))))
    total_weight = sum(weights) or 1.0
    widths = [max(int(Cm(1.15)), int(content_width * w / total_weight)) for w in weights]
    if sum(widths) > content_width:
        widths = [int(w * content_width / sum(widths)) for w in widths]
    for j in range(ncols):
        table.columns[j].width = Emu(widths[j])

    tbl_pr = table._tbl.tblPr
    layout = tbl_pr.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        try:
            tbl_pr.insert_element_before(
                layout, "w:tblCellMar", "w:tblLook", "w:tblCaption",
                "w:tblDescription", "w:tblPrChange")
        except Exception:  # noqa: BLE001
            tbl_pr.append(layout)
    layout.set(qn("w:type"), "fixed")
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        try:
            tbl_pr.insert_element_before(tbl_w, "w:jc", "w:tblCellSpacing",
                                         "w:tblInd", "w:tblBorders", "w:tblLayout",
                                         "w:tblCellMar", "w:tblLook", "w:tblCaption",
                                         "w:tblDescription", "w:tblPrChange")
        except Exception:  # noqa: BLE001
            tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(max(1, int(sum(widths) / 635))))
    tbl_w.set(qn("w:type"), "dxa")
    cell_mar = OxmlElement("w:tblCellMar")
    for side, value in (("top", 25), ("left", 65), ("bottom", 25), ("right", 65)):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(value))
        el.set(qn("w:type"), "dxa")
        cell_mar.append(el)
    try:
        tbl_pr.insert_element_before(
            cell_mar, "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
    except Exception:  # noqa: BLE001
        tbl_pr.append(cell_mar)
    # Grid columns must carry the same widths as the cells for fixed layout.
    for j, grid_col in enumerate(table._tbl.tblGrid.gridCol_lst):
        if j < len(widths):
            grid_col.set(qn("w:w"), str(max(1, int(widths[j] / 635))))

    font_size = 7.5 if ncols >= 8 else 8.5

    def shade(cell, fill_color: Optional[str]) -> None:
        if not fill_color:
            return
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:fill"), fill_color)
        try:
            tc_pr.insert_element_before(
                shd, "w:noWrap", "w:tcMar", "w:textDirection",
                "w:tcFitText", "w:vAlign", "w:hideMark")
        except Exception:  # noqa: BLE001
            tc_pr.append(shd)

    def fill(cell, text: str, *, bold: bool = False, row_idx: int = 0) -> None:
        cell.text = ""
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        para = cell.paragraphs[0]
        para.paragraph_format.space_after = Pt(0)
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.line_spacing = 1.0
        run = para.add_run(str(text))
        run.bold = bold
        run.font.size = Pt(font_size)
        if bold:
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            shade(cell, "1F4E79")
        elif row_idx % 2 == 0:
            shade(cell, "F2F5F8")

    for j in range(ncols):
        fill(table.rows[0].cells[j], header[j] if j < len(header) else "", bold=True)
    for r_idx, row in enumerate(rows, start=1):
        for j in range(ncols):
            cell = table.rows[r_idx].cells[j]
            fill(cell, row[j] if j < len(row) else "", bold=False, row_idx=r_idx)
    for r_idx, row in enumerate(table.rows):
        for j, cell in enumerate(row.cells):
            if j < len(widths):
                cell.width = Emu(widths[j])
        tr_pr = row._tr.get_or_add_trPr()
        if r_idx == 0:
            header_el = OxmlElement("w:tblHeader")
            try:
                tr_pr.insert_element_before(header_el, "w:tblHeader", "w:tblCellSpacing",
                                            "w:jc", "w:hidden", "w:ins", "w:del",
                                            "w:trPrChange")
            except Exception:  # noqa: BLE001
                tr_pr.append(header_el)
        cant_split = OxmlElement("w:cantSplit")
        try:
            tr_pr.insert_element_before(cant_split, "w:trHeight", "w:tblHeader",
                                        "w:tblCellSpacing", "w:jc", "w:hidden",
                                        "w:ins", "w:del", "w:trPrChange")
        except Exception:  # noqa: BLE001
            tr_pr.append(cant_split)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(5)


def _prepare_docx_figures(ctx: Mapping[str, Any],
                          base_dir: Optional[str | os.PathLike[str]] = None
                          ) -> Tuple[List[Tuple[Dict[str, Any], bytes]], List[Dict[str, Any]]]:
    """Validate declared local figures read-only before embedding.

    Only regular local files with a raster suffix and a sane size are read.
    A declared ``sha256`` must be well-formed and match the bytes; when it is
    absent the actual hash is computed and reported as unverified.  Returns
    ``([(entry, image_bytes), ...], skipped)``.
    """
    raw_figures = ctx.get("figures") if isinstance(ctx.get("figures"), list) else []
    base = Path(base_dir) if base_dir not in (None, "") else None
    base_resolved = base.resolve() if base is not None else None
    prepared: List[Tuple[Dict[str, Any], bytes]] = []
    skipped: List[Dict[str, Any]] = []
    for position, fig in enumerate(raw_figures, start=1):
        if not isinstance(fig, Mapping):
            continue
        raw_path = fig.get("path")
        caption = str(fig.get("caption") or "").strip()
        kind = str(fig.get("kind") or "figure")

        def skip(reason: str, path_value: Any = raw_path) -> None:
            skipped.append({"position": position, "path": str(path_value) if path_value is not None else "",
                            "caption": caption, "reason": reason})

        if not isinstance(raw_path, str) or not raw_path.strip():
            skip("missing_path")
            continue
        raw_path = raw_path.strip()
        if "://" in raw_path:
            skip("remote_path_not_allowed")
            continue
        if fig.get("exists") is False:
            skip("marked_not_found")
            continue
        p = Path(raw_path)
        if not p.is_absolute() and base is not None:
            p = base / p
        try:
            resolved = p.resolve(strict=True)
        except (OSError, RuntimeError):
            skip("not_found")
            continue
        if not Path(raw_path).is_absolute() and base_resolved is not None:
            try:
                resolved.relative_to(base_resolved)
            except ValueError:
                skip("path_outside_base_dir")
                continue
        if not resolved.is_file():
            skip("not_a_regular_file")
            continue
        if resolved.suffix.lower() not in _DOCX_IMAGE_SUFFIXES:
            skip(f"unsupported_image_type:{resolved.suffix.lower() or 'none'}")
            continue
        try:
            size = resolved.stat().st_size
        except OSError:
            skip("stat_failed")
            continue
        if size <= 0:
            skip("empty_file")
            continue
        if size > _DOCX_MAX_FIGURE_BYTES:
            skip("file_too_large")
            continue
        try:
            data = resolved.read_bytes()
        except OSError:
            skip("read_failed")
            continue
        actual_sha = hashlib.sha256(data).hexdigest()
        declared_raw = fig.get("sha256")
        declared = str(declared_raw).strip().lower() if declared_raw is not None else ""
        declared_ok = False
        if declared:
            if not re.fullmatch(r"[0-9a-f]{64}", declared):
                skip("invalid_declared_sha256")
                continue
            if declared != actual_sha:
                skip("sha256_mismatch")
                continue
            declared_ok = True
        if not caption:
            caption = resolved.name
        prepared.append(({
            "position": position, "path": raw_path, "resolved_path": str(resolved),
            "caption": caption, "kind": kind, "bytes": len(data), "sha256": actual_sha,
            "sha256_declared": bool(declared), "sha256_verified": declared_ok,
        }, data))
    return prepared, skipped


def _embed_docx_figures(doc, ctx: Mapping[str, Any], *,
                        base_dir: Optional[str | os.PathLike[str]] = None,
                        language: str = "zh") -> Dict[str, Any]:
    """Embed verified figures with a numbered caption directly after each image."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Emu, Pt, RGBColor

    prepared, skipped = _prepare_docx_figures(ctx, base_dir=base_dir)
    section = doc.sections[-1]
    try:
        content_width = int(section.page_width - section.left_margin - section.right_margin)
    except Exception:  # noqa: BLE001
        content_width = int(Cm(16.5))
    max_width = Emu(max(int(Cm(6.0)), min(content_width, int(Cm(16.5)))))
    embedded: List[Dict[str, Any]] = []
    for entry, data in prepared:
        try:
            doc.add_picture(io.BytesIO(data), width=max_width)
            pic_para = doc.paragraphs[-1]
            pic_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pic_para.paragraph_format.keep_with_next = True
            pic_para.paragraph_format.space_before = Pt(8)
            pic_para.paragraph_format.space_after = Pt(2)
        except Exception as exc:  # noqa: BLE001 - a bad image must not fail the whole report
            skipped.append({
                "position": entry.get("position"), "path": entry.get("path"),
                "caption": entry.get("caption"),
                "reason": f"embed_failed: {type(exc).__name__}: {exc}"[:240],
            })
            continue
        n = len(embedded) + 1
        entry = dict(entry)
        entry["index"] = n
        entry["embedded"] = True
        embedded.append(entry)
        try:
            cap = doc.add_paragraph(style="Caption")
        except KeyError:
            cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap.paragraph_format.keep_together = True
        cap.paragraph_format.space_before = Pt(0)
        cap.paragraph_format.space_after = Pt(9)
        prefix = "Figure" if normalize_language(language) == "en" else "图"
        cap_run = cap.add_run(f"{prefix} {n}  {entry['caption']}")
        cap_run.italic = True
        cap_run.font.size = Pt(8.5)
        cap_run.font.color.rgb = RGBColor(0x40, 0x40, 0x40)
    return {"requested": True, "embedded": embedded, "skipped": skipped}


def _docx_add_field(paragraph, instruction: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {instruction} "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(end)


def _normalize_docx_zip(data: bytes) -> bytes:
    """Make the OOXML ZIP deterministic (fixed entry order/timestamps)."""
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(data), "r") as zin:
        items = [(zi.filename, zin.read(zi.filename)) for zi in zin.infolist()]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, payload in items:
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16
            zout.writestr(zi, payload)
    return out.getvalue()


def _render_docx_bundle(context: Mapping[str, Any], *, language: Optional[str] = None,
                        embed_figures: bool = False,
                        figure_base_dir: Optional[str | os.PathLike[str]] = None,
                        include_evidence: bool = True,
                        kb_dir: Any = None, loader: Any = None,
                        max_citations: Any = None,
                        ) -> Tuple[bytes, Dict[str, Any]]:
    """Render deterministic DOCX bytes plus a figure-embedding audit record."""
    ctx, problems = _infer_context(context)
    if ctx is None:
        raise ValueError("; ".join(problems))
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
    selected = pick_language(explicit=language, metadata=meta.get("lang"), default="zh")
    markdown = render_markdown(
        ctx, language=selected, include_evidence=include_evidence,
        kb_dir=kb_dir, loader=loader, max_citations=max_citations)
    if selected == "en":
        markdown = markdown.replace(
            "this file was rendered by the built-in Markdown exporter from a read-only ReportContext.",
            "this file was rendered by the built-in DOCX exporter from the same read-only ReportContext as the Markdown report.",
        )
    else:
        markdown = markdown.replace(
            "本文件由内置 Markdown exporter 从只读 ReportContext 渲染。",
            "本文件由内置 DOCX exporter（与 Markdown 同源）从只读 ReportContext 渲染。",
        )
    if embed_figures:
        if selected == "en":
            markdown = markdown.replace(
                "### Registered figures (path references only; no external links)",
                "### Registered figures (verified embedded images appear after the table below)",
            )
        else:
            markdown = markdown.replace(
                "### 登记图件（仅路径引用，无外链）",
                "### 登记图件（已校验的嵌入图见下表之后）",
            )
    try:
        from docx import Document
        from docx.enum.section import WD_ORIENT
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"python-docx is required for DOCX report export: {type(exc).__name__}: {exc}") from exc

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width = Cm(29.7)
    section.page_height = Cm(21.0)
    section.top_margin = Cm(1.6)
    section.bottom_margin = Cm(1.6)
    section.left_margin = Cm(1.6)
    section.right_margin = Cm(1.6)

    _docx_style_font(doc.styles["Normal"], size=9.5)
    try:
        doc.styles["Normal"].paragraph_format.line_spacing = 1.12
        doc.styles["Normal"].paragraph_format.space_after = Pt(4)
    except Exception:  # noqa: BLE001
        pass
    for name, size, bold in (("Title", 18, True), ("Heading 1", 14, True),
                             ("Heading 2", 11, True), ("Heading 3", 10.5, True)):
        try:
            _docx_style_font(doc.styles[name], size=size, bold=bold)
            doc.styles[name].paragraph_format.keep_with_next = True
        except KeyError:
            pass
    title_id = str(ctx.get("case_id") or "report-context")
    header = section.header.paragraphs[0]
    if selected == "en":
        header.text = f"CFDAutoPipe · CFD Research Report Summary · {title_id}"
    else:
        header.text = f"CFDAutoPipe · CFD 研究报告摘要 · {title_id}"
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for run in header.runs:
        run.font.size = Pt(8)
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
    footer = section.footer.paragraphs[0]
    if selected == "en":
        footer.text = ("CFDAutoPipe read-only report · generated offline from ReportContext; "
                       "no solver launched and no physical quantities recomputed.")
    else:
        footer.text = "CFDAutoPipe 只读报告 · 由 ReportContext 离线生成；不启动求解器、不重算物理量。"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.font.size = Pt(7.5)
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
    footer2 = section.footer.add_paragraph()
    footer2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer2.add_run("Page " if selected == "en" else "第 ")
    _docx_add_field(footer2, "PAGE")
    footer2.add_run(" of " if selected == "en" else " 页 / 共 ")
    _docx_add_field(footer2, "NUMPAGES")
    footer2.add_run("" if selected == "en" else " 页")
    for run in footer2.runs:
        run.font.size = Pt(7.5)
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
    props = doc.core_properties
    props.title = "CFD Research Report Summary" if selected == "en" else "CFD 研究报告摘要"
    props.author = "CFDAutoPipe"
    props.subject = "Read-only ReportContext export"
    props.last_modified_by = "CFDAutoPipe"
    props.created = datetime(2026, 1, 1, 0, 0, 0)
    props.modified = datetime(2026, 1, 1, 0, 0, 0)
    props.revision = 1

    figure_embedding: Dict[str, Any] = {"requested": bool(embed_figures),
                                        "embedded": [], "skipped": []}
    figures_inserted = False
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("|"):
            rows: List[List[str]] = []
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(_docx_split_table_row(lines[j]))
                j += 1
            if len(rows) >= 2 and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in rows[1]):
                _docx_add_table(doc, rows[0], rows[2:])
            else:
                _docx_add_table(doc, rows[0], rows[1:])
            header_cells = [str(c).strip().lower() for c in rows[0]] if rows else []
            if (embed_figures and not figures_inserted
                    and "caption" in header_cells and "path" in header_cells):
                figure_embedding = _embed_docx_figures(
                    doc, ctx, base_dir=figure_base_dir, language=selected)
                figures_inserted = True
            i = j
            continue
        if stripped.startswith("#### "):
            p = doc.add_paragraph(_docx_clean_text(stripped[5:].strip()), style="Heading 3")
            p.paragraph_format.keep_with_next = True
        elif stripped.startswith("### "):
            p = doc.add_paragraph(_docx_clean_text(stripped[4:].strip()), style="Heading 2")
            p.paragraph_format.keep_with_next = True
        elif stripped.startswith("## "):
            p = doc.add_paragraph(_docx_clean_text(stripped[3:].strip()), style="Heading 1")
            p.paragraph_format.keep_with_next = True
        elif stripped.startswith("# "):
            p = doc.add_paragraph(_docx_clean_text(stripped[2:].strip()), style="Title")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif stripped == "---":
            pass
        elif stripped.startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.35)
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(5)
            run = p.add_run(_docx_clean_text(stripped[2:].strip()))
            run.italic = True
            run.font.size = Pt(9)
            run.font.color.rgb = RGBColor(0x33, 0x33, 0x33)
        else:
            m = re.match(r"^(\s*)-\s+(.*)$", line)
            if m:
                level = min(2, len(m.group(1)) // 2)
                style = "List Bullet" if level == 0 else f"List Bullet {level + 1}"
                text, italic = _docx_emphasis(m.group(2))
                try:
                    p = doc.add_paragraph(text, style=style)
                except KeyError:
                    p = doc.add_paragraph(text, style="List Bullet")
                    p.paragraph_format.left_indent = Cm(0.75 + 0.5 * level)
                if italic:
                    for run in p.runs:
                        run.italic = True
            else:
                text, italic = _docx_emphasis(stripped)
                p = doc.add_paragraph(text)
                if italic:
                    for run in p.runs:
                        run.italic = True
        i += 1

    if embed_figures and not figures_inserted:
        figure_embedding = _embed_docx_figures(
            doc, ctx, base_dir=figure_base_dir, language=selected)

    info = {"figure_embedding": figure_embedding}
    buf = io.BytesIO()
    doc.save(buf)
    return _normalize_docx_zip(buf.getvalue()), info


def render_docx_bytes(context: Mapping[str, Any], *, language: Optional[str] = None,
                      embed_figures: bool = False,
                      figure_base_dir: Optional[str | os.PathLike[str]] = None,
                      include_evidence: bool = True,
                      kb_dir: Any = None, loader: Any = None,
                      max_citations: Any = None) -> bytes:
    """Render a read-only ReportContext to deterministic DOCX bytes.

    By default no figure files are read and no figures are embedded; the
    verified-KB evidence appendix may be assembled read-only unless the
    context already carries ``evidence_matches`` or
    ``include_evidence=False``.  Output is byte-stable for a given context and
    KB state.  With
    ``embed_figures=True`` figures declared in the context are validated
    (regular local raster file, size limit, declared SHA-256 match when
    present) and embedded with a numbered caption directly after each image.
    The image is capped at the page content width.  ``figure_base_dir``
    resolves relative figure paths.
    """
    data, _info = _render_docx_bundle(
        context, language=language, embed_figures=embed_figures,
        figure_base_dir=figure_base_dir, include_evidence=include_evidence,
        kb_dir=kb_dir, loader=loader, max_citations=max_citations)
    return data


class DocxExporter:
    """Built-in DOCX exporter; same ReportContext input and failure semantics."""

    name = DOCX_EXPORTER_NAME
    version = DOCX_EXPORTER_VERSION
    output_format = DOCX_EXPORTER_FORMAT
    media_type = DOCX_EXPORTER_MEDIA_TYPE
    encoding = "binary"

    def render_bytes(self, context: Mapping[str, Any], *, language: Optional[str] = None,
                     embed_figures: bool = False,
                     figure_base_dir: Optional[str | os.PathLike[str]] = None,
                     include_evidence: bool = True,
                     kb_dir: Any = None, loader: Any = None,
                     max_citations: Any = None) -> bytes:
        return render_docx_bytes(
            context, language=language, embed_figures=embed_figures,
            figure_base_dir=figure_base_dir, include_evidence=include_evidence,
            kb_dir=kb_dir, loader=loader, max_citations=max_citations)

    def render_bytes_with_info(self, context: Mapping[str, Any], *,
                               language: Optional[str] = None,
                               embed_figures: bool = False,
                               figure_base_dir: Optional[str | os.PathLike[str]] = None,
                               include_evidence: bool = True,
                               kb_dir: Any = None, loader: Any = None,
                               max_citations: Any = None,
                               ) -> Tuple[bytes, Dict[str, Any]]:
        """Variant used by :func:`export_report` to record figure audit info."""
        return _render_docx_bundle(
            context, language=language, embed_figures=embed_figures,
            figure_base_dir=figure_base_dir, include_evidence=include_evidence,
            kb_dir=kb_dir, loader=loader, max_citations=max_citations)

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name, "version": self.version,
            "format": self.output_format, "media_type": self.media_type,
            "template_id": DOCX_TEMPLATE_ID, "template_version": DOCX_TEMPLATE_VERSION,
        }


_BUILTIN_EXPORTERS: Dict[str, Any] = {
    EXPORTER_NAME: MarkdownExporter(),
    "markdown": MarkdownExporter(),
    "md": MarkdownExporter(),
    DOCX_EXPORTER_NAME: DocxExporter(),
    "docx": DocxExporter(),
}


def get_exporter(name: str = EXPORTER_NAME) -> Any:
    try:
        return _BUILTIN_EXPORTERS[name]
    except KeyError as exc:
        raise ValueError(f"unknown report exporter: {name!r}") from exc


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent), delete=False) as fh:
            tmp_name = fh.name
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_name, path)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _snapshot_hash_entries(ctx: Mapping[str, Any]) -> List[Dict[str, Any]]:
    sources = ctx.get("sources") if isinstance(ctx.get("sources"), Mapping) else {}
    snaps = sources.get("snapshots") if isinstance(sources.get("snapshots"), list) else []
    out: List[Dict[str, Any]] = []
    for s in snaps:
        if not isinstance(s, Mapping):
            continue
        out.append({
            "case_id": s.get("case_id"),
            "config_name": s.get("config_name"),
            "origin": s.get("origin"),
            "path": s.get("path"),
            "sha256": s.get("sha256"),
            "snapshot_path": s.get("path"),
            "snapshot_sha256": s.get("sha256"),
            "legacy_flat": s.get("legacy_flat"),
            "snapshot_schema_version": s.get("snapshot_schema_version"),
        })
    out.sort(key=lambda x: (str(x.get("case_id") or ""), str(x.get("path") or ""),
                            str(x.get("sha256") or ""), str(x.get("origin") or "")))
    return out


def export_report(
    context: Mapping[str, Any],
    output_path: str | os.PathLike[str],
    *,
    manifest_path: Optional[str | os.PathLike[str]] = None,
    exporter: Any = EXPORTER_NAME,
    generated_at: Optional[str] = None,
    language: Optional[str] = None,
    embed_figures: bool = False,
    figure_base_dir: Optional[str | os.PathLike[str]] = None,
    include_evidence: bool = True,
    kb_dir: Any = None,
) -> Dict[str, Any]:
    """Explicitly render and write a report; always returns a manifest dict.

    No automatic write occurs to any run directory: ``output_path`` is
    mandatory and specified by the caller.  Invalid context, hash mismatch,
    render failure or write failure are captured as a ``failed`` manifest
    instead of raising / mutating solver state.  On success the manifest's
    ``output`` records exact bytes and sha256; when ``manifest_path`` is given
    the same manifest is also written there (explicitly requested).

    ``include_evidence`` (default True) attaches verified-KB citations to the
    render copy only and records a path-free ``evidence`` summary in the
    manifest; it never changes context verdict/status or numeric fields.
    """
    export_time = generated_at or _now_iso()
    manifest: Dict[str, Any] = {
        "schema_version": REPORT_MANIFEST_SCHEMA_VERSION,
        "manifest_version": REPORT_MANIFEST_SCHEMA_VERSION,
        "generated_at": export_time,
        "language": None,
        "context_schema_version": None,
        "context_hash": None,
        "context_hash_declared": None,
        "context_hash_matches": False,
        "quality_status": None,
        "snapshot_hashes": [],
        "plan_hash": None,
        "exporter": {"name": EXPORTER_NAME, "version": EXPORTER_VERSION,
                     "format": EXPORTER_FORMAT, "media_type": EXPORTER_MEDIA_TYPE},
        "exporter_name": EXPORTER_NAME,
        "exporter_version": EXPORTER_VERSION,
        "template": {"id": TEMPLATE_ID, "version": TEMPLATE_VERSION},
        "template_id": TEMPLATE_ID,
        "template_version": TEMPLATE_VERSION,
        "output": None,
        "output_path": None,
        "output_bytes": None,
        "output_sha256": None,
        "status": "failed",
        "ok": False,
        "completed_with_warnings": False,
        "reason": "",
        "errors": [],
        "warnings": [],
        "figure_embedding": {"requested": bool(embed_figures), "embedded": [], "skipped": []},
        "evidence": {
            "enabled": bool(include_evidence),
            "status": "not_evaluated",
            "count": 0,
            "evidence_ids": [],
            "warnings": [],
        },
        "manifest_path": str(manifest_path) if manifest_path is not None else None,
        "manifest_written": False,
        "context_modified": False,
        "solver_state_modified": False,
        "read_only_inputs": True,
    }

    def _fail(code: str, message: str, *, warnings: Optional[List[str]] = None) -> Dict[str, Any]:
        manifest["status"] = "failed"
        manifest["ok"] = False
        manifest["completed_with_warnings"] = False
        manifest["reason"] = message
        manifest["errors"].append({"code": code, "message": message})
        if warnings:
            manifest["warnings"].extend(warnings)
        manifest["completed_with_warnings"] = False
        return manifest

    def _write_manifest_if_requested(m: Dict[str, Any]) -> Dict[str, Any]:
        if manifest_path is None:
            return m
        mp = Path(manifest_path)
        m["manifest_path"] = str(mp)
        m["manifest_written"] = True
        try:
            _atomic_write_bytes(mp, (json.dumps(m, ensure_ascii=False, indent=2, sort_keys=False) + "\n").encode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            m["manifest_written"] = False
            m["status"] = "failed"
            m["ok"] = False
            m["completed_with_warnings"] = False
            m["reason"] = f"manifest write failed: {type(exc).__name__}: {exc}"
            m["errors"].append({"code": "manifest_write_failed", "message": m["reason"]})
        return m

    if not isinstance(context, Mapping):
        return _write_manifest_if_requested(_fail("invalid_context", f"context must be a mapping, got {type(context).__name__}"))
    if output_path is None or not isinstance(output_path, (str, os.PathLike)) or str(output_path).strip() == "":
        return _write_manifest_if_requested(_fail("invalid_output_path", "an explicit output_path is required; no automatic run-directory writes"))

    # Validate/normalize a copy without touching the caller's object.
    try:
        ctx = normalize_report_context(context)
        raw_ctx_json = canonical_json(context)
    except Exception as exc:  # noqa: BLE001
        return _write_manifest_if_requested(_fail("invalid_context", f"invalid report context: {type(exc).__name__}: {exc}"))
    try:
        ctx_meta = ctx.get("meta") if isinstance(ctx.get("meta"), Mapping) else {}
        selected_language = pick_language(
            explicit=language, metadata=ctx_meta.get("lang"), default="zh")
    except ValueError as exc:
        return _write_manifest_if_requested(_fail("invalid_language", str(exc)))
    manifest["language"] = selected_language

    # Hash the caller-supplied context content itself; normalizing optional
    # defaults for rendering must not change the declared content hash.
    computed_hash = compute_context_hash(context)
    declared_hash = context.get("context_hash")
    manifest["context_schema_version"] = ctx.get("schema_version")
    manifest["context_hash"] = computed_hash
    manifest["context_hash_declared"] = declared_hash
    manifest["context_hash_matches"] = bool(declared_hash == computed_hash) if declared_hash is not None else (ctx.get("schema_version") == "1.0")
    manifest["quality_status"] = ctx.get("status")
    _sim_cases = [c for c in (ctx.get("cases") or [])
                  if isinstance(c, Mapping)
                  and (c.get("simulated") is True or str(c.get("backend") or "") == "fake")]
    manifest["simulated"] = bool(_sim_cases)
    if _sim_cases:
        manifest["simulated_cases"] = [
            {"case_id": c.get("case_id"), "scenario": c.get("scenario")}
            for c in _sim_cases]
    manifest["snapshot_hashes"] = _snapshot_hash_entries(ctx)
    manifest["plan_hash"] = (ctx.get("provenance") or {}).get("plan_hash") if isinstance(ctx.get("provenance"), Mapping) else None
    if declared_hash is not None and not manifest["context_hash_matches"]:
        return _write_manifest_if_requested(_fail(
            "context_hash_mismatch",
            f"declared context_hash {declared_hash!r} does not match recomputed {computed_hash!r}",
        ))
    if ctx.get("schema_version") == "1.0":
        manifest["warnings"].append("legacy 1.0 context: context_hash recomputed because none was declared")

    # Choose exporter.
    try:
        exp = get_exporter(exporter) if isinstance(exporter, str) else exporter
        if exp is None or not (callable(getattr(exp, "render", None)) or callable(getattr(exp, "render_bytes", None))):
            raise ValueError("exporter must provide render(context) or render_bytes(context)")
        exp_info = {
            "name": str(getattr(exp, "name", EXPORTER_NAME)),
            "version": str(getattr(exp, "version", EXPORTER_VERSION)),
            "format": str(getattr(exp, "output_format", EXPORTER_FORMAT)),
            "media_type": str(getattr(exp, "media_type", EXPORTER_MEDIA_TYPE)),
        }
        manifest["exporter"] = exp_info
        manifest["exporter_name"] = exp_info["name"]
        manifest["exporter_version"] = exp_info["version"]
        if hasattr(exp, "describe") and callable(getattr(exp, "describe")):
            desc = exp.describe()
            if isinstance(desc, Mapping) and desc.get("template_id"):
                manifest["template"] = {"id": desc.get("template_id"),
                                        "version": desc.get("template_version")}
                manifest["template_id"] = desc.get("template_id")
                manifest["template_version"] = desc.get("template_version")
    except Exception as exc:  # noqa: BLE001
        return _write_manifest_if_requested(_fail("exporter_not_available", f"{type(exc).__name__}: {exc}"))

    if embed_figures and not callable(getattr(exp, "render_bytes_with_info", None)):
        return _write_manifest_if_requested(_fail(
            "figure_embedding_unsupported",
            "embed_figures=True is only supported by the built-in DOCX exporter "
            f"(got {exp_info['name']!r}, format={exp_info['format']!r})",
        ))

    # Render using the normalized copy (the caller's context is never touched).
    # A shallow copy with meta.lang updated lets both built-in and third-party
    # exporters see an explicit output language without altering the hash of
    # the caller-supplied context.
    render_ctx: Dict[str, Any] = dict(ctx)
    render_meta: Dict[str, Any] = dict(ctx.get("meta") or {}) if isinstance(ctx.get("meta"), Mapping) else {}
    render_meta["lang"] = selected_language
    render_ctx["meta"] = render_meta
    # Assemble/attach verified-KB citations to the render copy only.  The
    # caller's context and its declared/computed context_hash are untouched.
    # Evidence warnings stay in manifest["evidence"], never in the quality
    # status/verdict or the top-level warning list.
    try:
        from cfdautopipe import report_evidence as _rev
        if include_evidence:
            block = _rev.ensure_report_evidence(
                ctx, include_evidence=True, kb_dir=kb_dir)
            if block is None:
                block = _rev.disabled_block()
        else:
            block = _rev.disabled_block()
        render_ctx["evidence_matches"] = block
        render_ctx["evidence_citations"] = [
            dict(card) for card in (block.get("matches") or [])
        ]
        manifest["evidence"] = _rev.evidence_summary(block)
    except Exception:
        # A missing/broken evidence adapter must not fail report export and
        # must never fabricate a citation.  Record an explicit unavailable
        # marker instead (no exception text: it may contain local paths).
        try:
            from cfdautopipe import report_evidence as _rev
            block = _rev.unavailable_block(
                "evidence_assembler_unavailable",
                warning="report evidence assembler unavailable; no verified evidence cited",
            )
            render_ctx["evidence_matches"] = block
            render_ctx["evidence_citations"] = []
            manifest["evidence"] = _rev.evidence_summary(block)
        except Exception:
            render_ctx["evidence_matches"] = {
                "schema_version": "cfdautopipe.report.evidence_citations.v1",
                "enabled": True,
                "status": "unavailable",
                "count": 0,
                "max_citations": 10,
                "matches": [],
                "evidence_ids": [],
                "no_match_reason": "evidence_assembler_unavailable",
                "warnings": [
                    "report evidence assembler unavailable; no verified evidence cited"
                ],
                "evidence_scope": "literature_or_source_evidence_not_local_validation",
            }
            render_ctx["evidence_citations"] = []
            manifest["evidence"] = {
                "enabled": True,
                "status": "unavailable",
                "count": 0,
                "evidence_ids": [],
                "warnings": list(render_ctx["evidence_matches"]["warnings"]),
                "no_match_reason": "evidence_assembler_unavailable",
            }
    # Text exporters return str; binary exporters (DOCX) return bytes via
    # render_bytes(context). Both go through the same atomic write/manifest.
    try:
        if callable(getattr(exp, "render_bytes", None)):
            if embed_figures:
                rendered = exp.render_bytes_with_info(
                    render_ctx, embed_figures=True, figure_base_dir=figure_base_dir)
                if not (isinstance(rendered, tuple) and len(rendered) == 2):
                    raise TypeError("exporter.render_bytes_with_info returned an invalid result")
                data, render_info = rendered
                if isinstance(render_info, Mapping) and isinstance(
                        render_info.get("figure_embedding"), Mapping):
                    manifest["figure_embedding"] = _json_safe_copy(
                        render_info["figure_embedding"])
            else:
                data = exp.render_bytes(render_ctx)
            if not isinstance(data, (bytes, bytearray)):
                raise TypeError("exporter.render_bytes returned non-bytes")
            data = bytes(data)
            encoding = str(getattr(exp, "encoding", "binary"))
        else:
            text = exp.render(render_ctx)
            if not isinstance(text, str):
                raise TypeError("exporter.render returned non-string")
            data = text.encode("utf-8")
            encoding = str(getattr(exp, "encoding", "utf-8"))
    except Exception as exc:  # noqa: BLE001
        return _write_manifest_if_requested(_fail("render_error", f"{type(exc).__name__}: {exc}"))

    if embed_figures:
        fig_info = manifest.get("figure_embedding") or {}
        for skipped in fig_info.get("skipped") or []:
            if isinstance(skipped, Mapping):
                manifest["warnings"].append(
                    f"figure_not_embedded: {skipped.get('path') or '<unknown>'} "
                    f"({skipped.get('reason') or 'unknown'})")
        for embedded in fig_info.get("embedded") or []:
            if isinstance(embedded, Mapping) and not embedded.get("sha256_declared"):
                manifest["warnings"].append(
                    f"figure_sha256_not_declared: {embedded.get('path') or '<unknown>'} "
                    f"(computed {embedded.get('sha256')})")
        if not (fig_info.get("embedded") or fig_info.get("skipped")):
            manifest["warnings"].append(
                "figure_embedding_requested_but_no_figures_declared")

    out_path = Path(output_path)
    try:
        _atomic_write_bytes(out_path, data)
    except Exception as exc:  # noqa: BLE001
        return _write_manifest_if_requested(_fail("output_write_failed", f"{type(exc).__name__}: {exc}"))

    manifest["output"] = {
        "path": str(output_path),
        "format": exp_info["format"],
        "encoding": encoding,
        "bytes": len(data),
        "sha256": sha256_bytes(data),
        "media_type": exp_info["media_type"],
    }
    manifest["output_path"] = str(output_path)
    manifest["output_bytes"] = len(data)
    manifest["output_sha256"] = manifest["output"]["sha256"]
    context_warn = (
        ctx.get("status") != "PASS"
        or bool(ctx.get("errors"))
        or bool(ctx.get("warnings"))
        or bool(manifest["warnings"])
    )
    manifest["completed_with_warnings"] = bool(context_warn)
    manifest["status"] = "completed_with_warnings" if context_warn else "completed"
    manifest["ok"] = True
    manifest["reason"] = (
        "report exported; context contains WARN/FAIL/NOT_RUN or warnings (see quality_status/errors)"
        if context_warn else "report exported"
    )
    return _write_manifest_if_requested(manifest)


# Explicit alias used by callers/tests.
export_report_context = export_report


__all__ = [
    "EXPORTER_NAME", "EXPORTER_VERSION", "EXPORTER_FORMAT", "EXPORTER_MEDIA_TYPE",
    "TEMPLATE_ID", "TEMPLATE_VERSION", "REPORT_MANIFEST_SCHEMA_VERSION",
    "DOCX_EXPORTER_NAME", "DOCX_EXPORTER_VERSION", "DOCX_EXPORTER_FORMAT",
    "DOCX_EXPORTER_MEDIA_TYPE", "DOCX_TEMPLATE_ID", "DOCX_TEMPLATE_VERSION",
    "MarkdownExporter", "DocxExporter", "get_exporter", "render_markdown",
    "render_docx_bytes", "export_report",
    "export_report_context",
]
