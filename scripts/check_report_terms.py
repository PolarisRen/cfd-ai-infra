#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check user-facing reports and docs for unclear wording or unsafe content.

This is an offline, standard-library-only checker for plain-language reporting.
It scans Markdown, text, JSON, HTML and reStructuredText by default and looks
for:

* internal team slang (for example Chinese shorthand used in planning chats);
* local absolute paths;
* secret-like values (API keys, tokens, private keys, credential assignments);
* misuse of validation-level wording for drafts, diagnostics or simulations.

Technical content is whitelisted in a narrow and documented way: fenced code
blocks and inline code in Markdown, technical JSON keys/enum values, HTML
comments and script/style blocks, test-fixture directories, and the normative
style-guide files themselves. Secrets and local paths are still checked in raw
text (including code examples), with placeholder examples allowed.

Exit codes: 0 = no findings, 1 = findings, 2 = usage or I/O error.

Usage:
    python scripts/check_report_terms.py --root .
    python scripts/check_report_terms.py --root . docs/ README.md
    python scripts/check_report_terms.py --root . --json
    python scripts/check_report_terms.py --list-rules

See docs/REPORT_STYLE_GUIDE.md and docs/REPORT_STYLE_GUIDE.en.md.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Iterator

DEFAULT_EXTENSIONS = (".md", ".markdown", ".txt", ".rst", ".json", ".html", ".htm")

# Directories that never contain user-facing report prose (or hold fixtures).
SKIP_DIR_NAMES = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "dist", "build", ".tox", "tests", "fixtures", "__fixtures__", "golden",
}

# Normative / self-referential files: they must quote forbidden examples.
EXEMPT_BASENAMES = {
    "AGENTS.md",
    "REPORT_STYLE_GUIDE.md",
    "REPORT_STYLE_GUIDE.en.md",
    "check_report_terms.py",
    "test_report_terms.py",
}
EXEMPT_REL_PATHS = {
    "AGENTS.md",
    ".github/AGENTS.md",
    "docs/REPORT_STYLE_GUIDE.md",
    "docs/REPORT_STYLE_GUIDE.en.md",
    "scripts/check_report_terms.py",
    "tests/test_report_terms.py",
}

# Rule modes:
#   "prose"          - jargon rule, scanned after code/URL masking
#   "validation"     - heuristic: weak evidence + validation claim w/o negation
#   "path"           - local absolute path, scanned in raw text
#   "secret"         - secret-like value, scanned in raw text and redacted
#   "secret_assign"  - key/value assignment with a placeholder-aware value


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    pattern: re.Pattern[str]
    suggestion: str
    label: str = ""
    mode: str = "prose"
    allow_patterns: tuple[re.Pattern[str], ...] = ()
    # For secret_assign: the regex group holding the candidate value.
    value_group: int = 1
    # For validation rules: language of the weak-evidence markers.
    validation_lang: str = "zh"


@dataclass
class Finding:
    path: str
    line: int
    column: int
    rule: str
    category: str
    term: str
    suggestion: str
    message: str
    severity: str = "error"


@dataclass
class ScanResult:
    root: str
    files_scanned: int
    files: list[str]
    findings: list[Finding]
    errors: list[dict]
    files_skipped_exempt: int = 0

    def to_json(self) -> dict:
        by_category: dict[str, int] = {}
        by_rule: dict[str, int] = {}
        for f in self.findings:
            by_category[f.category] = by_category.get(f.category, 0) + 1
            by_rule[f.rule] = by_rule.get(f.rule, 0) + 1
        files_with = len({f.path for f in self.findings})
        return {
            "ok": not self.findings and not self.errors,
            "root": self.root,
            "files_scanned": self.files_scanned,
            "files_with_findings": files_with,
            "finding_count": len(self.findings),
            "findings": [asdict(f) for f in self.findings],
            "summary": {
                "by_category": dict(sorted(by_category.items())),
                "by_rule": dict(sorted(by_rule.items())),
            },
            "errors": self.errors,
        }


def _rx(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(pattern, flags)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

JARGON_ZH: list[tuple[str, str, str, str, tuple[str, ...]]] = [
    # (id suffix, pattern, suggestion, label, allowed-context patterns)
    ("shoukou", "收口", "完成、汇总、结束", "收口", (r"验收口径",)),
    ("doudi", "兜底", "备用方案、默认做法、保底措施", "兜底", ()),
    ("lianlu", "链路", "流程、步骤、调用顺序", "链路", ()),
    ("menkong", "门控", "检查、校验、准入门槛", "门控",
     (r"门控(?:循环单元|开关|时钟|逻辑|电路|信号|器件)",)),
    ("luopan", "落盘", "保存到文件、写入文件", "落盘", ()),
    ("paotong", "跑通", "运行成功、可以运行", "跑通", ()),
    ("paiban", "拍板", "决定、确认", "拍板", ()),
    ("duiqi", "对齐", "保持一致、统一、确认", "对齐",
     (r"(?:相位|时间|坐标|网格|轴向|周向|径向|左|右|居中|两端|垂直|水平)对齐",
      r"对齐(?:方式|到|网格|坐标|精度|误差|偏差)")),
    ("bihuan", "闭环", "完整流程、反馈回路（控制理论义）", "闭环",
     (r"闭环(?:控制|系统|反馈|响应|稳定性|回路|传递函数)",)),
    ("funeng", "赋能", "帮助、提升能力", "赋能", ()),
    ("zhuashou", "抓手", "措施、手段", "抓手", ()),
    ("kelidu", "颗粒度", "详细程度、精度", "颗粒度", ()),
    ("gaojing", "告警", "警告（Warning）；安全事件用安全警报（Alert）", "告警", ()),
    ("xintongshi", "新同事", "新人", "新同事", ()),
]

JARGON_OTHER: list[tuple[str, str, str, str]] = [
    # (id suffix, pattern, suggestion, label)
    ("jilu_ku", r"记录库(?:总数|总量|计数)", "记录数量、已发布记录数；不要披露内部库总数", "记录库总数"),
    ("legacy", r"(?i)\blegacy\b", "旧版、较早版本、原有做法（older version / previous implementation）", "legacy"),
    ("internal_qa", r"(?i)\binternal\s+QA\b|内部\s*QA", "内部测试、内部质量检查（internal testing / quality checks）", "内部 QA"),
    ("adr", r"(?i)\bADR(?:s)?\b", "设计决定、已确认的设计决定（design decision）", "ADR"),
    ("plan_executed", r"(?i)\bplan[\s_-]+executed\b", "计划已完成（completed as planned）", "plan executed"),
]

VALIDATION_ZH_WEAK = _rx(
    r"草稿|诊断(?:级|结果|试算)?|试算|模拟(?:结果)?|仿真(?:结果)?|初步(?:检查|结果|试算)?|冒烟|"
    r"mock|smoke[\s-]*test|draft|diagnostic|simulation|preliminary",
    re.IGNORECASE,
)
VALIDATION_EN_WEAK = _rx(
    r"\b(?:draft|diagnostic(?:[- ]only)?|simulation|preliminary|mock|smoke[\s-]*test)\b",
    re.IGNORECASE,
)
NEGATION_RE = _rx(
    r"非验证级|并非|不是|不属于|不构成|不算|不等同?于?|不能|不可|不得|不应|尚未|未达到|"
    r"未通过|未经验证|未经?验证|未做|没有|而非|而不是|区别于|"
    r"\bnot\b|\bno\b|\bnever\b|\bwithout\b|\bcannot\b|\bneither\b|\brather\s+than\b|"
    r"\binstead\s+of\b|\bvs\.?\b|\bversus\b",
    re.IGNORECASE,
)
UPGRADE_NEGATION = _rx(
    r"并非|不是|不属于|不构成|不算|不等同?于?|不能|不可|不得|不应|尚未|未达到|未通过|"
    r"未经验证|未经?验证|没有|而非|而不是|"
    r"\bnot\b|\bno\b|\bnever\b|\bcannot\b|\brather\s+than\b|\binstead\s+of\b",
    re.IGNORECASE,
)

# Placeholder examples that are acceptable in generic installation docs.
PLACEHOLDER_PATH_RE = _rx(
    r"(?i)(?:<[^>\n]*>|\{[^}\n]*\}|%[A-Za-z_][A-Za-z0-9_]*%|"
    r"\$env:[A-Za-z_][A-Za-z0-9_]*|\$\{?[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}?|"
    r"\.\.\.|…|\\path\\to\\|\\you\\|\\your\\|\\yourname\\|\\your-name\\|"
    r"\\username\\|\\user\\|\\example\\|\\sample\\|"
    r"/(?:you|your|yourname|your-name|username|user|example|sample)(?:/|$))"
)

PLACEHOLDER_SECRET_VALUE_RE = _rx(
    r"^(?:(?i:<[^>]*>|\{[^}]*\}|%[A-Za-z_][A-Za-z0-9_]*%|\$\{?[A-Za-z_][A-Za-z0-9_:.-]*\}?|"
    r"your[_-]?.*|example.*|sample.*|placeholder.*|dummy.*|redacted|changeme.*|change[_-]me.*|"
    r"x{3,}|\*{3,}|\.{3}|…|none|null|true|false|required|optional|string)|"
    r"[A-Z][A-Z0-9_]{5,})$"
)
PLACEHOLDER_TOKEN_RE = _rx(
    r"(?i)example|placeholder|redacted|dummy|your[_-]?|x{8,}|0{8,}|\.{3}|…"
)

SECRET_RULES: list[Rule] = [
    Rule("secret.private_key", "secret",
         _rx(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"), "删除私钥内容并改用安全注入方式", "私钥样值", "secret"),
    Rule("secret.openai", "secret",
         _rx(r"\bsk-(?:proj-|ant-|live-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}\b"),
         "删除或改用环境变量；不要把令牌写进文档", "令牌样值", "secret"),
    Rule("secret.github", "secret",
         _rx(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
         "删除或改用环境变量；不要把令牌写进文档", "GitHub 令牌样值", "secret"),
    Rule("secret.aws", "secret",
         _rx(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
         "删除或改用环境变量；不要公开访问密钥", "访问密钥样值", "secret"),
    Rule("secret.slack", "secret",
         _rx(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
         "删除或改用安全注入方式", "令牌样值", "secret"),
    Rule("secret.google", "secret",
         _rx(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
         "删除或改用安全注入方式", "API 密钥样值", "secret"),
    Rule("secret.jwt", "secret",
         _rx(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
         "删除令牌；改用认证服务注入", "JWT 样值", "secret"),
    Rule("secret.bearer", "secret",
         _rx(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
         "删除令牌；不要把 Authorization 值写进文档", "Bearer 令牌样值", "secret"),
    Rule("secret.assignment", "secret",
         _rx(r"(?i)\b(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|"
             r"client[_-]?secret|secret[_-]?key|password|passwd)\b\s*[:=]\s*[\"']?([^\s\"'`,;，。；]{8,})"),
         "不要把口令或密钥写进文档；改用环境变量或占位符", "凭据赋值样值", "secret_assign"),
]

PATH_RULES: list[Rule] = [
    Rule("local_path.windows", "local-path",
         _rx(r"(?i)(?<![A-Za-z0-9_/])[A-Za-z]:[\\/][^\s`\"'<>|，。；、：！？（）【】「」)\]]+"),
         "改用仓库相对路径或公开链接；示例中可使用占位符", "Windows 本机绝对路径", "path"),
    Rule("local_path.unix_home", "local-path",
         _rx(r"(?<![\w:./])/(?:Users|home)/[^\s`\"'<>|，。；、：！？（）【】「」)\]]+"),
         "改用仓库相对路径或公开链接；示例中可使用占位符", "Unix 用户主目录绝对路径", "path"),
    Rule("local_path.file_url", "local-path",
         _rx(r"(?i)\bfile:///[^\s`\"'<>|，。；、：！？（）【】「」)\]]+"),
         "删除本机 file URL；改用仓库相对路径或公开链接", "本机 file URL", "path"),
]


def build_rules() -> list[Rule]:
    rules: list[Rule] = []
    for suffix, pattern, suggestion, label, allow in JARGON_ZH:
        rules.append(Rule(
            f"jargon.zh.{suffix}", "jargon", _rx(pattern), suggestion, label, "prose",
            tuple(_rx(p) for p in allow),
        ))
    for suffix, pattern, suggestion, label in JARGON_OTHER:
        rules.append(Rule(f"jargon.en.{suffix}" if suffix in {"legacy", "internal_qa", "adr", "plan_executed"} else f"jargon.zh.{suffix}",
                          "jargon", _rx(pattern), suggestion, label, "prose"))
    rules.extend(PATH_RULES)
    rules.extend(SECRET_RULES)
    rules.extend([
        Rule(
            "validation.zh.level", "validation", _rx(r"验证级"),
            "草稿、诊断级和模拟不能写成验证级；写清实际状态与限制",
            "验证级", "validation", validation_lang="zh",
        ),
        Rule(
            "validation.en.level", "validation",
            _rx(r"(?i)\bvalidation[\s-]*(?:level|grade)\b"),
            "Drafts, diagnostics and simulations are not validation-level; state the actual status and limits",
            "validation-level", "validation", validation_lang="en",
        ),
        Rule(
            "validation.zh.claimed", "validation",
            _rx(r"(?:草稿|诊断(?:级|结果)?|试算|模拟(?:结果)?|仿真(?:结果)?|初步(?:检查|结果)?)"
                r"[^。；;\n]{0,16}?(?:即|就是|属于|可作为|视同|等同于|达到|构成|升级为|算作)"
                r"[^。；;\n]{0,8}?(?:已验证|验证通过|学术验证|实验验证|通过验收)"
                r"(?!的?(?:参考|对照|比较|输入|基础|依据|线索))"),
            "没有验收证据时，把状态写成诊断级/未收敛，并说明限制", "草稿/诊断/模拟被写成验证通过", "validation",
            validation_lang="zh",
        ),
        Rule(
            "validation.en.claimed", "validation",
            _rx(r"(?i)\b(?:draft|diagnostic(?:[- ]only)?|simulation|preliminary|mock|smoke[\s-]*test)\b"
                r"[^.\n]{0,30}\b(?:is|are|as|becomes?|counts?\s+as|equals?)\b[^.\n]{0,20}"
                r"\b(?:experimentally\s+validated|academically\s+validated|verified)\b"),
            "Do not call a draft, diagnostic run or simulation validated/verified without acceptance evidence",
            "draft/diagnostic/simulation called validated", "validation",
            validation_lang="en",
        ),
    ])
    return rules


RULES: list[Rule] = build_rules()


# ---------------------------------------------------------------------------
# Masking helpers (all preserve string length so columns stay correct)
# ---------------------------------------------------------------------------

HTML_HIDDEN_RE = re.compile(
    r"<!--.*?(?:-->|$)|<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>",
    re.IGNORECASE | re.DOTALL,
)


def _blank(match: re.Match[str]) -> str:
    """Replace all non-newline characters with spaces."""
    return re.sub(r"[^\n]", " ", match.group(0))


def _mask_html_hidden(text: str) -> str:
    return HTML_HIDDEN_RE.sub(_blank, text)


FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")


def _mask_markdown_inline(line: str) -> str:
    """Mask inline code spans and URLs while keeping string length."""
    chars = list(line)
    n = len(line)
    i = 0
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = j - i
            close = line.find("`" * ticks, j)
            if close != -1:
                end = close + ticks
                for k in range(i, end):
                    if chars[k] != "\n":
                        chars[k] = " "
                i = end
                continue
            i = j
            continue
        i += 1
    masked = "".join(chars)
    masked = re.sub(r"https?://[^\s<>()\[\]`'\"]+", _blank, masked)
    return masked


def _mask_urls(line: str) -> str:
    return re.sub(r"https?://[^\s<>()\[\]`'\"]+", _blank, line)


def _mask_json_keys(line: str) -> str:
    """Blank quoted JSON object keys (strings followed by a colon)."""
    chars = list(line)
    n = len(line)
    i = 0
    while i < n:
        if line[i] == '"':
            j = i + 1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == '"':
                    break
                j += 1
            if j < n:
                k = j + 1
                while k < n and line[k] in " \t":
                    k += 1
                if k < n and line[k] == ":":
                    for t in range(i, j + 1):
                        chars[t] = " "
                i = j + 1
                continue
        i += 1
    return "".join(chars)


def _prose_lines(text: str, ext: str) -> Iterator[tuple[str, str]]:
    """Yield (raw_line, prose_line) pairs for one file."""
    raw_lines = text.splitlines()
    if ext in {".html", ".htm"}:
        prose_text = _mask_html_hidden(text)
        prose_lines = prose_text.splitlines()
        for raw, prose in zip(raw_lines, prose_lines):
            yield raw, _mask_urls(prose)
        return

    if ext == ".json":
        for raw in raw_lines:
            yield raw, _mask_json_keys(raw)
        return

    if ext == ".md" or ext == ".markdown":
        prose_text = _mask_html_hidden(text)
        prose_lines = prose_text.splitlines()
        fence_char = ""
        fence_len = 0
        for raw, prose in zip(raw_lines, prose_lines):
            m = FENCE_OPEN_RE.match(prose)
            if fence_char:
                close = FENCE_CLOSE_RE.match(prose)
                if close and close.group(1)[0] == fence_char and len(close.group(1)) >= fence_len:
                    fence_char = ""
                    fence_len = 0
                yield raw, " " * len(prose)
                continue
            if m:
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                yield raw, " " * len(prose)
                continue
            yield raw, _mask_markdown_inline(prose)
        return

    if ext == ".rst":
        for raw in raw_lines:
            yield raw, _mask_markdown_inline(raw)
        return

    for raw in raw_lines:
        yield raw, _mask_urls(raw)


# ---------------------------------------------------------------------------
# Rule checks
# ---------------------------------------------------------------------------


def _allowed_spans(line: str, patterns: tuple[re.Pattern[str], ...]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern in patterns:
        for m in pattern.finditer(line):
            spans.append((m.start(), m.end()))
    return spans


def _sentence_bounds(line: str, start: int, end: int) -> tuple[int, int]:
    left = 0
    i = start - 1
    while i >= 0:
        ch = line[i]
        if ch in "。！？!?；;\n":
            left = i + 1
            break
        if ch == "." and (i + 1 >= len(line) or line[i + 1].isspace()):
            left = i + 1
            break
        i -= 1
    right = len(line)
    j = end
    while j < len(line):
        ch = line[j]
        if ch in "。！？!?；;\n":
            right = j + 1
            break
        if ch == "." and (j + 1 >= len(line) or line[j + 1].isspace()):
            right = j + 1
            break
        j += 1
    return left, right


def _validation_level_overclaim(prefix: str, sentence: str, lang: str) -> bool:
    """A weak-evidence marker before the claim, with no negation in the sentence."""
    weak = VALIDATION_ZH_WEAK if lang == "zh" else VALIDATION_EN_WEAK
    return bool(weak.search(prefix)) and not bool(NEGATION_RE.search(sentence))


def _json_technical_value(prefix: str) -> bool:
    """True if prefix ends inside a string value of a technical JSON key."""
    key_re = (
        r'"(?:status|state|kind|type|mode|code|level|severity|warning|alert|field|key|id|name|'
        r'flag|enum|reason|category|value)"\s*:\s*"[^"\n]*$'
    )
    return re.search(key_re, prefix, re.IGNORECASE) is not None


LIMITS_CONTEXT_RE = re.compile(
    r'"[^"\n]*(?:limits?|avoid|prohibit|forbid|misuse|pitfall|not_?recommended|invalid|'
    r'anti[_-]?pattern)[^"\n]*"\s*:\s*"[^"\n]*$',
    re.IGNORECASE,
)


def _is_limits_context(prefix: str) -> bool:
    """True when a string value describes prohibited use under a limits/anti-pattern key."""
    return LIMITS_CONTEXT_RE.search(prefix) is not None


def _is_placeholder_secret_value(value: str) -> bool:
    v = value.strip().strip("\"'`")
    if not v:
        return True
    if v.lower().startswith(("http://", "https://")):
        return True
    if PLACEHOLDER_SECRET_VALUE_RE.match(v):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9_]{5,}", v):
        return True
    return False


def _is_secret_token_placeholder(matched: str, rule: Rule) -> bool:
    if rule.id == "secret.assignment":
        return False  # handled via value group
    if rule.id == "secret.private_key":
        return False
    return bool(PLACEHOLDER_TOKEN_RE.search(matched))


def _path_token(raw_line: str, start: int, matched: str) -> str:
    """Extend a path match past angle/brace placeholders for placeholder checks."""
    tail = raw_line[start:]
    token = re.split(r"[\s，。；、：！？（）【】「」]", tail, maxsplit=1)[0]
    return token or matched


def _message_for(rule: Rule, matched: str) -> tuple[str, str]:
    """Return (term, message) with secret and path matches redacted."""
    if rule.category == "secret":
        return "<redacted secret>", f"疑似{rule.label}；请删除或脱敏，不要在报告或日志中复述原值。建议：{rule.suggestion}"
    if rule.category == "local-path":
        if re.match(r"(?i)file:", matched):
            redacted = "file:///<local path>"
        elif re.match(r"[A-Za-z]:[\\/]", matched):
            redacted = matched[:2] + "<local path>"
        else:
            redacted = "<local path>"
        return redacted, f"{rule.label}；建议：{rule.suggestion}"
    if rule.category == "validation":
        return (rule.label or matched), f"疑似验证级误用；建议：{rule.suggestion}"
    return (rule.label or matched), f"内部用语；建议改为：{rule.suggestion}"


def check_line(
    rel_path: str,
    lineno: int,
    raw_line: str,
    prose_line: str,
) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[tuple[str, int, int]] = set()

    def add(rule: Rule, column: int, matched: str, message: str | None = None) -> None:
        key = (rule.id, lineno, column)
        if key in seen:
            return
        seen.add(key)
        term, default_message = _message_for(rule, matched)
        findings.append(Finding(
            path=rel_path, line=lineno, column=column + 1, rule=rule.id,
            category=rule.category, term=term, suggestion=rule.suggestion,
            message=message or default_message,
        ))

    for rule in RULES:
        if rule.mode == "prose":
            allowed = _allowed_spans(prose_line, rule.allow_patterns) if rule.allow_patterns else []
            for m in rule.pattern.finditer(prose_line):
                if any(s <= m.start() < e for s, e in allowed):
                    continue
                if rule.id == "jargon.en.legacy" and _json_technical_value(raw_line[:m.start()]):
                    continue
                add(rule, m.start(), m.group(0))
        elif rule.mode == "validation":
            for m in rule.pattern.finditer(prose_line):
                if rule.id == "validation.zh.level":
                    left, right = _sentence_bounds(prose_line, m.start(), m.end())
                    if not _validation_level_overclaim(prose_line[left:m.start()], prose_line[left:right], "zh"):
                        continue
                elif rule.id == "validation.en.level":
                    left, right = _sentence_bounds(prose_line, m.start(), m.end())
                    if not _validation_level_overclaim(prose_line[left:m.start()], prose_line[left:right], "en"):
                        continue
                elif rule.id == "validation.zh.claimed":
                    if _is_limits_context(raw_line[:m.start()]):
                        continue
                    if UPGRADE_NEGATION.search(m.group(0)):
                        continue
                elif rule.id == "validation.en.claimed":
                    if _is_limits_context(raw_line[:m.start()]):
                        continue
                    left, right = _sentence_bounds(prose_line, m.start(), m.end())
                    sent = prose_line[left:right]
                    if NEGATION_RE.search(sent):
                        continue
                add(rule, m.start(), m.group(0))
        elif rule.mode == "secret":
            for m in rule.pattern.finditer(raw_line):
                matched = m.group(0)
                if _is_secret_token_placeholder(matched, rule):
                    continue
                add(rule, m.start(), matched)
        elif rule.mode == "secret_assign":
            for m in rule.pattern.finditer(raw_line):
                value = m.group(rule.value_group) if rule.value_group <= (m.lastindex or 0) else ""
                if not value or _is_placeholder_secret_value(value):
                    continue
                add(rule, m.start(), m.group(0))
        elif rule.mode == "path":
            for m in rule.pattern.finditer(raw_line):
                token = _path_token(raw_line, m.start(), m.group(0))
                if PLACEHOLDER_PATH_RE.search(token):
                    continue
                add(rule, m.start(), m.group(0))

    # De-duplicate: keep the earliest rule finding for an identical location/rule.
    findings.sort(key=lambda f: (f.line, f.column, f.rule))
    return findings


# ---------------------------------------------------------------------------
# File discovery and reading
# ---------------------------------------------------------------------------


@dataclass
class InputFile:
    absolute: Path
    relative: str
    extension: str


def _normalize_extensions(value: str) -> set[str]:
    result: set[str] = set()
    for part in value.split(","):
        part = part.strip().lower()
        if not part:
            continue
        if not part.startswith("."):
            part = "." + part
        result.add(part)
    return result


def _is_excluded(rel: str, excludes: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(rel, pattern) for pattern in excludes)


def _compute_rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _is_exempt(absolute: Path, relative: str) -> bool:
    if absolute.name in EXEMPT_BASENAMES or relative in EXEMPT_REL_PATHS:
        return True
    # `.../tests/test_report_terms.py` etc. when the root is deeper than repo root.
    return False


def discover_files(
    root: Path,
    paths: list[str],
    extensions: set[str],
    excludes: list[str],
) -> tuple[list[InputFile], list[dict], int]:
    files: list[InputFile] = []
    errors: list[dict] = []
    skipped_exempt = 0
    seen: set[Path] = set()

    targets: list[tuple[Path, str | None]] = []
    if paths:
        for raw in paths:
            p = Path(raw)
            target = p if p.is_absolute() else root / p
            if not target.exists():
                errors.append({"path": raw, "message": "path does not exist"})
                continue
            targets.append((target, raw))
    else:
        targets.append((root, None))

    def consider(file_path: Path, explicit: bool) -> None:
        nonlocal skipped_exempt
        if file_path.is_dir():
            return
        resolved = file_path.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        rel = _compute_rel(file_path, root)
        if _is_excluded(rel, excludes):
            return
        if _is_exempt(file_path, rel):
            skipped_exempt += 1
            return
        ext = file_path.suffix.lower()
        if ext not in extensions:
            return
        files.append(InputFile(file_path, rel, ext))

    for target, _raw in targets:
        if target.is_file():
            consider(target, explicit=True)
            continue
        if not target.is_dir():
            errors.append({"path": str(target), "message": "not a regular file or directory"})
            continue
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in SKIP_DIR_NAMES
            )
            for name in sorted(filenames):
                consider(Path(dirpath) / name, explicit=False)

    files.sort(key=lambda f: f.relative)
    return files, errors, skipped_exempt


def read_text(path: Path) -> str | None:
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        return None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def scan_files(root: Path, files: list[InputFile]) -> tuple[list[Finding], list[dict]]:
    findings: list[Finding] = []
    errors: list[dict] = []
    for item in files:
        try:
            text = read_text(item.absolute)
        except OSError as exc:
            errors.append({"path": item.relative, "message": f"cannot read file: {exc}"})
            continue
        if text is None:
            continue
        for lineno, (raw_line, prose_line) in enumerate(_prose_lines(text, item.extension), 1):
            findings.extend(check_line(item.relative, lineno, raw_line, prose_line))
    findings.sort(key=lambda f: (f.path, f.line, f.column, f.rule))
    return findings, errors


def scan(
    root: Path,
    paths: list[str] | None = None,
    extensions: set[str] | None = None,
    excludes: list[str] | None = None,
) -> ScanResult:
    paths = paths or []
    extensions = extensions or set(DEFAULT_EXTENSIONS)
    excludes = excludes or []
    files, errors, skipped_exempt = discover_files(root, paths, extensions, excludes)
    findings, scan_errors = scan_files(root, files)
    errors.extend(scan_errors)
    return ScanResult(
        root=str(root),
        files_scanned=len(files),
        files=[f.relative for f in files],
        findings=findings,
        errors=errors,
        files_skipped_exempt=skipped_exempt,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Check user-facing reports/docs for internal jargon, local absolute "
            "paths, secret-like values, and validation-level overclaims."
        ),
    )
    parser.add_argument("paths", nargs="*", help="files or folders to scan (default: the whole --root)")
    parser.add_argument("--root", default=".", help="root directory for resolving and displaying paths")
    parser.add_argument("--json", action="store_true", help="print a machine-readable JSON report")
    parser.add_argument(
        "--extensions",
        default=",".join(DEFAULT_EXTENSIONS),
        help="comma-separated extensions to scan (default: %(default)s)",
    )
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="GLOB",
        help="additional relative-path glob to exclude (repeatable)",
    )
    parser.add_argument("--list-rules", action="store_true", help="list rule ids and suggestions, then exit")
    return parser


def print_rules(as_json: bool) -> None:
    rows = [
        {
            "id": rule.id, "category": rule.category, "mode": rule.mode,
            "label": rule.label, "suggestion": rule.suggestion,
        }
        for rule in RULES
    ]
    if as_json:
        print(json.dumps({"rules": rows}, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            print(f"{row['id']}: {row['suggestion']}")


def _emit(json_mode: bool, result: ScanResult | None, errors: list[dict] | None = None) -> None:
    if json_mode:
        if result is not None:
            payload = result.to_json()
        else:
            payload = {"ok": False, "findings": [], "finding_count": 0, "errors": errors or []}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if result is None:
        for err in errors or []:
            print(f"error: {err.get('path', '')}: {err.get('message', '')}", file=sys.stderr)
        return
    if result.findings:
        for f in result.findings:
            print(f"{f.path}:{f.line}:{f.column}: {f.rule}: {f.term} — {f.message}")
    for err in result.errors:
        print(f"error: {err.get('path', '')}: {err.get('message', '')}", file=sys.stderr)
    if result.findings:
        files_with = len({f.path for f in result.findings})
        print(
            f"{len(result.findings)} finding(s) in {files_with} of {result.files_scanned} "
            f"scanned file(s)."
        )
    else:
        print(f"No findings in {result.files_scanned} scanned file(s).")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_rules:
        print_rules(args.json)
        return 0

    root = Path(args.root)
    if not root.exists():
        errors = [{"path": args.root, "message": "root directory does not exist"}]
        _emit(args.json, None, errors)
        return 2
    if not root.is_dir():
        errors = [{"path": args.root, "message": "root is not a directory"}]
        _emit(args.json, None, errors)
        return 2

    extensions = _normalize_extensions(args.extensions)
    if not extensions:
        errors = [{"path": args.extensions, "message": "no valid extensions given"}]
        _emit(args.json, None, errors)
        return 2

    result = scan(root, args.paths, extensions, args.exclude)
    _emit(args.json, result)
    if result.errors:
        return 2
    return 1 if result.findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
