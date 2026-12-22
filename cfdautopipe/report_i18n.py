"""Small, dependency-free language helpers for the report chain.

The report pipeline supports two presentation languages: Chinese (``zh``,
the historical default) and English (``en``).  This module owns only:

* normalization / precedence of language selectors;
* translation of the *known* solver-generated warning phrases.

Arbitrary user text, file paths, identifiers, and free-form caveats are data,
not template strings.  They are deliberately not machine-translated; the
renderers keep them verbatim rather than inventing meaning.
"""
from __future__ import annotations

import re
from typing import Any, Optional

SUPPORTED_LANGUAGES = ("zh", "en")

_LANGUAGE_ALIASES = {
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "cn": "zh",
    "chinese": "zh",
    "中文": "zh",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "英文": "en",
}


def normalize_language(value: Any, default: str = "zh") -> str:
    """Return ``"zh"`` or ``"en"``; ``None``/blank uses ``default``.

    Common locale variants (``zh-CN``, ``en-US``, ...) are accepted.  Anything
    else raises ``ValueError`` instead of silently producing a mislabelled or
    mixed-language report.
    """
    if value is None or str(value).strip() == "":
        value = default
    if value is None or str(value).strip() == "":
        raise ValueError(
            f"unsupported report language {value!r}; expected one of: zh, en")
    raw = str(value).strip().lower().replace("_", "-")
    try:
        return _LANGUAGE_ALIASES[raw]
    except KeyError as exc:
        raise ValueError(
            f"unsupported report language {value!r}; expected one of: zh, en") from exc


def resolve_language_pair(language: Any = None, lang: Any = None) -> Optional[str]:
    """Resolve the ``language`` / legacy ``lang`` alias pair.

    Returns ``None`` when neither selector was supplied (callers then apply
    configured/default precedence).  Differing non-empty values are rejected
    instead of silently picking one.
    """
    has_language = language is not None and str(language).strip() != ""
    has_lang = lang is not None and str(lang).strip() != ""
    if has_language and has_lang:
        a = normalize_language(language)
        b = normalize_language(lang)
        if a != b:
            raise ValueError(
                f"conflicting language values: language={language!r}, lang={lang!r}")
        return a
    if has_language:
        return normalize_language(language)
    if has_lang:
        return normalize_language(lang)
    return None


def pick_language(explicit: Any = None, configured: Any = None,
                  metadata: Any = None, default: str = "zh") -> str:
    """Apply precedence explicit selector > configured value > context metadata > default."""
    for candidate in (explicit, configured, metadata):
        if candidate is not None and str(candidate).strip() != "":
            return normalize_language(candidate)
    return normalize_language(default)


#: Exact translation pairs for deterministic, solver-owned Chinese messages.
_KNOWN_ZH_EN = {
    "参考值为默认值，CL/CD 量纲无效":
        "Reference values are default placeholders; CL/CD dimensional validity is not established",
    "参考值速度/密度/面积/长度均为 1.0，需确认是否为有意设置"
    "（也可能只是未修改的默认占位）；确认前 CL/CD 仅作暂定":
        "Reference velocity/density/area/length are all 1.0; confirm they were set "
        "intentionally (they may only be unchanged default placeholders). Until confirmed, "
        "CL/CD are provisional only",
    "参考值未设置，CL/CD 未计算":
        "Reference values not set; CL/CD were not computed",
    "本路径未测量质量流量/质量守恒，未核验；不填守恒值 0":
        "Mass flow / mass conservation was not measured or verified on this path; "
        "conservation values are not filled with 0",
    "残差未严格收敛（或证据无效）；仅可作工程参考，不可当作验证级结果":
        "Residual convergence is not strict (or the evidence is invalid); "
        "the results are for engineering reference only and are not validation-grade",
    "受力报告未生成（未配置受力面），升阻力不可用":
        "Force report not generated (no force surfaces configured); lift/drag unavailable",
    "残差来源为空（residual_source 为空）：transcript 未解析出残差序列":
        "Residual source is empty (residual_source blank): no residual series was parsed from the transcript",
    "受力结果不完整（forces_complete=false）":
        "Force results are incomplete (forces_complete=false)",
    "有": "yes",
    "无": "no",
    "未检出": "not detected",
    "收敛": "converged",
    "未收敛": "not converged",
    "低于阈值（单步残差）": "below threshold (single-step residual)",
    "高于阈值（未达判据）": "above threshold (criterion not met)",
}

_RE_FINAL_RESIDUAL = re.compile(
    r"⚠️\s*最终残差\s*([0-9.eE+\-]+)\s*未达判据\s*([0-9.eE+\-]+)，结果不宜用于定量判断")
_RE_EQ_FINAL_RESIDUAL = re.compile(
    r"⚠️\s*([A-Za-z0-9_.+\-]+)\s*最终残差\s*([0-9.eE+\-]+)\s*未达判据\s*([0-9.eE+\-]+)，结果不宜用于定量判断")
_RE_CONVERGENCE_CONFLICT = re.compile(
    r"⚠️\s*收敛标记与残差算术矛盾（标记=(.*?)，末残差判=(.*?)，阈值=(.*?)）："
    r"以算术为准记未收敛，标记侧事实留痕，不静默改判")


def localize_known_message(text: Any, language: str = "zh") -> str:
    """Translate known deterministic messages into ``language``.

    Chinese is returned unchanged (it is already the source language for these
    phrases).  For English, only exact known phrases and the solver's numeric
    warning patterns are translated.  Unknown text is preserved verbatim.
    """
    if text is None:
        return ""
    s = str(text)
    if normalize_language(language) != "en":
        return s
    # The retired, ambiguous phrase is first clarified, then translated.  The
    # replacement is intentionally prefix-free so a leading warning symbol on
    # the original message is preserved exactly once.
    s = s.replace("参考值为默认值，CL/CD 量纲无效",
                  "参考值速度/密度/面积/长度均为 1.0，需确认是否为有意设置"
                  "（也可能只是未修改的默认占位）；确认前 CL/CD 仅作暂定")
    for zh, en in _KNOWN_ZH_EN.items():
        s = s.replace(zh, en)
    s = _RE_EQ_FINAL_RESIDUAL.sub(
        lambda m: (f"⚠️ {m.group(1)} final residual {m.group(2)} does not meet "
                   f"the criterion {m.group(3)}; results are not suitable for quantitative judgement"),
        s)
    s = _RE_FINAL_RESIDUAL.sub(
        lambda m: (f"⚠️ Final residual {m.group(1)} does not meet the criterion "
                   f"{m.group(2)}; results are not suitable for quantitative judgement"),
        s)
    s = _RE_CONVERGENCE_CONFLICT.sub(
        lambda m: (f"⚠️ Convergence marker conflicts with residual arithmetic "
                   f"(marker={m.group(1)}, arithmetic={m.group(2)}, threshold={m.group(3)}): "
                   "the arithmetic verdict (not converged) governs; the marker fact is retained, not silently changed"),
        s)
    s = s.replace("只读研究报告上下文：", "Read-only research report context: ")
    s = s.replace("；输出: ", "; outputs: ")
    s = s.replace("无可用边界/绑定信息（NOT_RUN）",
                  "No boundary/binding information available (NOT_RUN)")
    s = s.replace("无可用网格/模型哈希信息（NOT_RUN）",
                  "No mesh/model hash information available (NOT_RUN)")
    s = s.replace("无残差/收敛证据（NOT_RUN）",
                  "No residual/convergence evidence available (NOT_RUN)")
    s = s.replace("无力/力矩证据（NOT_RUN）",
                  "No force/moment evidence available (NOT_RUN)")
    s = s.replace("只读报告上下文；不调用求解器/Fluent，不重新推导物理量；派生数值仅取自 stability_result；"
                  "方法学调研引用不作为已验证证据。",
                  "Read-only report context; no solver/Fluent is called and no physical quantity is "
                  "re-derived; derived values are taken only from stability_result; methodological "
                  "references are not treated as verified evidence.")
    s = s.replace("NOT_RUN/null 表示未计算或未运行，不代表 0，也不代表验证级通过。",
                  "NOT_RUN/null means not computed or not run; it does not mean 0 and does not "
                  "imply validation-grade acceptance.")
    return s


__all__ = [
    "SUPPORTED_LANGUAGES", "normalize_language", "resolve_language_pair",
    "pick_language", "localize_known_message",
]
