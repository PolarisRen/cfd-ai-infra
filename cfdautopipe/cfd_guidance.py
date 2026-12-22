"""Short, pure workflow guidance shared by MCP tools, resources and prompts.

Stdlib only; no I/O, no network, no Fluent, no model calls.  The guidance is deliberately
small and honest: it tells an assistant how to turn an engineering question into a physical /
mathematical problem and what this platform can (and cannot) currently do.  It is not
physics data and never overrides tool outputs, evidence flags or user approval.
"""
from __future__ import annotations

from typing import Any

GUIDE_TOPICS = ("problem_framing", "supported", "yplus", "validation")
GUIDE_LANGUAGES = ("zh", "en")

#: MCP resource URI -> topic (shared source with get_cfd_workflow_guide).
GUIDE_RESOURCE_URIS = {
    "cfdautopipe://guides/problem-framing": "problem_framing",
    "cfdautopipe://guides/capabilities": "supported",
    "cfdautopipe://guides/yplus": "yplus",
    "cfdautopipe://guides/validation": "validation",
}

_TITLES = {
    "problem_framing": {"zh": "工程问题→物理问题→数学问题→证据/确认", "en": "Engineering -> physics -> mathematics -> evidence/confirmation"},
    "supported": {"zh": "当前平台能做什么、不能做什么", "en": "What this platform can and cannot do now"},
    "yplus": {"zh": "Y+ 离线初值工具用法与边界", "en": "Y+ offline initial-guess tool: use and limits"},
    "validation": {"zh": "ARL-TR-4929 与验证口径", "en": "ARL-TR-4929 and validation wording"},
}

_GUIDES_ZH = {
    "problem_framing": (
        "先用白话问清 1–2 个关键点：①你关心的工程结果是什么（阻力/滚转/热/其他）？"
        "②哪些输入已经确认（几何、来流、网格/边界条件或已有运行结果）？不要一次盘问长表。\n"
        "路径：工程问题→物理问题（流动状态、关键量、适用假设）→数学问题（方程/模型/边界条件/所需数据）"
        "→证据与确认（来源、证据等级、哪些只是假设、缺什么）。\n"
        "缺项就返回 needs_input 并列出最少补充项；不确定就说不确定，不编造平台能力或数值。"
        "重计算（求解、几何读取等）必须先说明计划/预算/停止条件并等用户明确批准；默认只用只读/离线初值工具。"
    ),
    "supported": (
        "当前 MCP 可直接用：离线平板 Y+ 初值估算（estimate_boundary_layer_yplus，需 U/L/rho 与 mu 或 nu、"
        "target_y_plus 必传；out_of_range 等状态原样保留）；ARL-TR-4929 相邻 CFD 参考与离线 dry-run 计划；"
        "平台能力/流程指南；以及已有 env 探测、运行记录、知识检索、预检等只读工具。\n"
        "不能或未做：通用三维几何自动识别/重建；自动启动求解或网格（run_case 在 DSH 默认被 env 禁用，"
        "需用户明确批准）；把 Y+ 初值或 ARL 计划说成验证级/实验结论；保证 Y+ 在可压缩、旋转或强逆压梯度下成立。"
        "平台路线 B 优先：用已有模型/网格、边界命名和参数走通工况→计算→结构化结果；路线 A（CAD 自动建域/画网格）暂缓，"
        "不要造大平台。（注意：ARL 研究计划里的 route A/B 是该项目内部选项，不要与平台路线混称。）"
    ),
    "yplus": (
        "输入（SI）：U (m/s)、L (m，平板流向前缘到关注点的 x，不是弹径)、rho (kg/m3)、mu (Pa·s) 或 nu (m2/s) "
        "二者互斥、target_y_plus（必传，无默认）。可选：correlation、target_location=wall_distance|cell_centroid、"
        "growth_ratio、estimate_layers 或 layer_count、source、assumptions。\n"
        "输出含 Re/Cf/u_tau/wall_distance/first_cell_height（注意 height_factor 约定）与启发式层数/总厚，"
        "以及 status/warnings/validity/provenance。它是不可压、光滑、零压梯度、常物性平板初估；"
        "U>100 m/s 等会触发 out_of_range，只作公式参考，不是求解后 y+。真实 y+ 必须求解后检查壁面分布；"
        "候选空气物性与默认目标只作说明、需用户确认，绝不自动应用。"
    ),
    "validation": (
        "ARL-TR-4929 是 CFD++ 6.1.1、稳态 k-epsilon-R 的计算报告，不是实验测量；实验对照只来自其图中他人数据。"
        "其 Table A-1/A-2 是论文自己的 CFD 值，只能作相邻参考：我们 8.5 d 卵形头部半径未核，论文 d=20 mm "
        "与我们 1 m 尺度/Re 差约 50 倍，且模型 SA≠k-epsilon-R。不得说“验证级/实验验证/直接复现”。\n"
        "现有 ANSR A（Ma 0.60、alpha 0、SA）600 次未收敛，只能作有界工程参考，不能当 alpha=2 论文对照值。"
        "plan_arl4929_validation 只返回离线计划/预算/缺口，不启动求解；论文数值不得进入收敛判据。"
    ),
}

_GUIDES_EN = {
    "problem_framing": (
        "First ask only 1-2 plain questions: (1) What engineering result matters (drag, roll, thermal, other)? "
        "(2) Which inputs are already confirmed (geometry, freestream, mesh/boundary conditions, or existing run results)? "
        "Do not interrogate with a long form.\n"
        "Path: engineering problem -> physical problem (flow regime, key quantities, assumptions) -> mathematical problem "
        "(equations/model/boundary conditions/data needed) -> evidence & confirmation (source, evidence level, assumptions, gaps).\n"
        "If data are missing return needs_input with the minimum missing items; say 'uncertain' when uncertain and never invent "
        "platform abilities or numbers. For heavy work (solver, geometry reader, etc.) explain plan/budget/stop conditions and wait "
        "for explicit user approval; by default use only read-only/offline initial-guess tools."
    ),
    "supported": (
        "Available now via MCP: offline flat-plate Y+ initial estimate (estimate_boundary_layer_yplus; requires U/L/rho and mu or nu, "
        "and target_y_plus with no default; out_of_range and other statuses are preserved); ARL-TR-4929 adjacent CFD reference and "
        "offline dry-run plan; capability/workflow guides; existing read-only env probe, run history, knowledge search and preflight tools.\n"
        "Not available / not claimed: general 3D geometry recognition or reconstruction; automatic solver or meshing launch "
        "(run_case is disabled by env in the DSH bundle and needs explicit user approval); calling Y+ estimates or ARL plans "
        "validation-level or experimental evidence; guaranteeing Y+ for compressible, rotating or strong-adverse-gradient flow. "
        "Platform route B has priority: use the existing model/mesh, boundary naming and parameters to run a thin "
        "condition-setup -> computation -> structured-results path; route A (automatic CAD domain/mesh generation) is postponed. "
        "(The route A/B labels inside the ARL research plan are separate plan options.)"
    ),
    "yplus": (
        "Inputs (SI): U (m/s), L (m; streamwise distance from the flat-plate leading edge to the point of interest, NOT diameter), "
        "rho (kg/m3), dynamic viscosity mu (Pa.s) OR kinematic viscosity nu (m2/s) (mutually exclusive), and target_y_plus (REQUIRED, no default). "
        "Optional: correlation, target_location=wall_distance|cell_centroid, growth_ratio, estimate_layers or layer_count, source, assumptions.\n"
        "Outputs include Re/Cf/u_tau/wall_distance/first_cell_height (mind height_factor) plus heuristic layer count/thickness, status, "
        "warnings, validity and provenance. This is an incompressible smooth zero-pressure-gradient constant-property flat-plate estimate; "
        "U>100 m/s triggers out_of_range. It is a formula reference, not a solved y+ and not a y+ distribution. Real y+ must be checked after "
        "a solve. Candidate air properties/default targets are explanations only and are never auto-applied."
    ),
    "validation": (
        "ARL-TR-4929 is a CFD++ 6.1.1 steady k-epsilon-R computational report, not an experiment; experimental comparisons appear only as "
        "third-party curves in its figures. Its Table A-1/A-2 values are the paper's own CFD results and are an adjacent reference only: "
        "our 8.5 d ogive radius is unverified, the paper's 20 mm diameter differs from our 1 m model (~50x scale/Re difference), and our SA "
        "model differs from k-epsilon-R. Never call this validation-level, experimental validation or direct reproduction.\n"
        "Existing ANSR A (Ma 0.60, alpha 0, SA, 600 iterations) is unconverged and is only a bounded engineering reference, not an alpha=2 "
        "paper comparison value. plan_arl4929_validation returns only an offline plan/budget/gaps and starts nothing; paper values are "
        "never convergence criteria."
    ),
}


def list_guide_topics() -> list[dict[str, str]]:
    """Return available topics and resource URIs (no I/O)."""
    uri_by_topic = {v: k for k, v in GUIDE_RESOURCE_URIS.items()}
    return [
        {"topic": t, "title_zh": _TITLES[t]["zh"], "title_en": _TITLES[t]["en"], "resource_uri": uri_by_topic[t]}
        for t in GUIDE_TOPICS
    ]


def normalize_topic(topic: Any) -> str | None:
    """Accept canonical topic names and a few harmless separators/case variants."""
    if not isinstance(topic, str):
        return None
    t = topic.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "problem": "problem_framing", "framing": "problem_framing", "problem_framing": "problem_framing",
        "supported": "supported", "capabilities": "supported", "capability": "supported",
        "yplus": "yplus", "y_plus": "yplus", "y+": "yplus",
        "validation": "validation", "arl": "validation", "arl4929": "validation",
    }
    return aliases.get(t)


def get_guide(topic: str = "problem_framing", lang: str = "zh") -> dict[str, Any]:
    """Return a short guide dict; invalid topic/lang => structured error (never raises)."""
    t = normalize_topic(topic)
    if t is None:
        return {
            "ok": False, "status": "invalid_topic", "error": f"unknown topic: {topic!r}",
            "allowed_topics": list(GUIDE_TOPICS), "allowed_languages": list(GUIDE_LANGUAGES),
            "message": "请使用 problem_framing / supported / yplus / validation（或调用工具列表查看）。",
        }
    l = str(lang).strip().lower() if isinstance(lang, str) else ""
    if l not in GUIDE_LANGUAGES:
        return {
            "ok": False, "status": "invalid_language", "error": f"unsupported lang: {lang!r}",
            "allowed_languages": list(GUIDE_LANGUAGES), "allowed_topics": list(GUIDE_TOPICS),
        }
    text = (_GUIDES_ZH if l == "zh" else _GUIDES_EN)[t]
    return {
        "ok": True,
        "topic": t,
        "language": l,
        "title": _TITLES[t][l],
        "text": text,
        "evidence_level": "process_guidance_not_physics_data",
        "notes": [
            "Guidance is short by design; tool outputs/evidence flags and explicit user approval always take precedence.",
            "Source of truth for the platform tools: cfdautopipe.mcp_server; pure calculators: boundary_layer_yplus.py / arl4929_validation.py.",
        ],
    }


def get_guide_text(topic: str = "problem_framing", lang: str = "zh") -> str:
    """Plain-text guide for MCP resources (shared source with get_guide)."""
    res = get_guide(topic, lang)
    if not res.get("ok"):
        return f"{res.get('error', 'invalid request')}; allowed topics: {', '.join(GUIDE_TOPICS)}"
    return f"# {res['title']}\n\n{res['text']}"


def build_problem_framing_prompt(user_question: str) -> str:
    """Prompt template for MCP prompt cfd_problem_framing (string return, stdlib only)."""
    q = str(user_question or "").strip()
    if not q:
        q = "(用户尚未给出具体问题；请先用一句白话请用户描述工程目标与已知输入。)"
    return (
        "你是 CFD 工程助手的‘问题框架’提示模板。请按下面顺序用简明中文处理，不要编造平台能力或数值。\n"
        "1) 先把用户问题复述成一句工程问题；若信息不足，只问 1–2 个最关键的白话问题（不要长表单）。\n"
        "2) 工程问题→物理问题：说明流动状态/关键量/适用假设，以及哪些输入还需确认。\n"
        "3) 物理问题→数学问题：说明需要的方程/模型/边界条件/数据；缺项用 needs_input 列出最少补充项。\n"
        "4) 证据与确认：区分事实、假设、待确认；引用平台工具返回的来源/证据等级；不要宣称‘验证级/实验验证’。\n"
        "5) 选择当前最小可用工具：只读/离线初值或规划优先；run_case 求解等重计算必须先给计划/预算/停止条件并等用户明确批准。\n"
        "用户原问题：" + q + "\n"
        "可用指南：get_cfd_workflow_guide(topic=problem_framing|supported|yplus|validation)。"
    )


__all__ = [
    "GUIDE_TOPICS", "GUIDE_LANGUAGES", "GUIDE_RESOURCE_URIS", "list_guide_topics",
    "normalize_topic", "get_guide", "get_guide_text", "build_problem_framing_prompt",
]
