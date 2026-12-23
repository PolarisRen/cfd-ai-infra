# Report Language Style Guide (English)

**English** | [简体中文](REPORT_STYLE_GUIDE.md)

This guide defines the language expected in everything CFDAutoPipe shows to users: calculation reports (Markdown, Word, PowerPoint, PDF, HTML), status updates, release notes, README files, docs, knowledge-base cards, issue/PR templates, and UI text. It exists so that a competent CFD engineer who has never seen our internal discussions can understand what was done, what the result means, and what remains uncertain.

The rules are mandatory for human contributors and AI maintainers alike. See [AGENTS.md](../AGENTS.md) for the short version and the rules for AI agents. Code identifiers, schema field names, enum values, log excerpts, and offline test fixtures are technical content and keep their exact spelling (see [Technical whitelist](#technical-whitelist)).

## 1. Principles

1. **Write for the reader, not for the team.** Assume the reader knows CFD but has not seen our planning notes, chat threads, or internal names.
2. **Say what happened.** Use direct verbs and concrete nouns. Prefer “the run finished with two warnings” to an abstract label.
3. **Separate fact from inference.** State what was measured, computed, cited, estimated, or still unknown.
4. **Keep limits next to the result.** Do not hide uncertainty or unfinished checks in a remote footnote.
5. **Use one term for one concept.** Define acronyms on first use. Prefer the everyday word when it is just as precise.
6. **Be accurate about status.** A simulation is a method, not a validation result. A diagnostic run is not validation-level.
7. **Do not leak private information.** No secrets, personal data, internal paths, internal hosts, or internal database totals.

## 2. Preferred order and style

### Preferred order

Put the outcome first, then the evidence, then the limits:

1. **Outcome sentence** — one or two sentences: what was run, whether it finished, any warnings or safety alerts, and the first thing the reader should check.
2. **Short summary** — key quantities with units and the scope of what they apply to.
3. **Inputs and conditions** — geometry, flow conditions, mesh, time step, solver and version, and settings that affect the result.
4. **Results** — numbers, plots, definitions, statistical windows, and comparison with the reference. Label simulations as simulations.
5. **Status and evidence** — status terms from §4, acceptance criteria, evidence IDs/links, and what has not been checked.
6. **Warnings** — non-fatal conditions, each with its effect on usability. Use a separate **Safety alerts** block when immediate action is required.
7. **Limitations and uncertainty** — what the result cannot be used for, known gaps, and next steps.
8. **References** — public links, EV-IDs, DOIs, or repository-relative files.

Not every document needs every section; omit what does not apply instead of writing filler. Generated reports should keep their existing template structure and put the right content under the right heading.

### Style rules

- Prefer active voice and short sentences. Example: “The solver stopped after 120 iterations.” not “A solver-termination event was observed.”
- Write labels and UI strings as complete, calm instructions: “Flow finished; warnings present. Check the limits first.” rather than terse internal tags.
- Give numbers with units, the definition used, and the statistical window (for example, time-averaged drag over 5–20 s).
- Use a consistent product name, file path, and status spelling throughout a document.
- Use headings and tables to separate states; do not encode status only through color. Give warnings and safety alerts distinct text and placement.
- For English UI copy, use sentence case for buttons and short labels; for Chinese, use full-width punctuation in prose. Keep code and file names in backticks.

## 3. Glossary: prefer / avoid

| Avoid (internal or ambiguous) | Prefer | English |
|---|---|---|
| 收口 | 完成、汇总、结束、定稿 | finished, summarized, closed out in plain words |
| 兜底 | 备用方案、默认做法、保底措施 | fallback, default behavior, safe default |
| 链路 | 流程、步骤、调用顺序 | workflow, steps, call order |
| 门控 | 检查、校验、准入门槛 | check, gate (only as a normal technical term), precondition |
| 落盘 | 保存到文件、写入文件 | save to a file, write to disk |
| 跑通 | 运行成功、可以运行 | runs successfully, is runnable |
| 拍板 | 决定、确认 | decide, approve, confirm |
| 对齐 (team-jargon sense) | 保持一致、统一、确认 | agree, align (geometry only), make consistent |
| 闭环 (management sense) | 完整流程、完成一轮并检查结果 | complete the cycle, follow up; closed loop only in control theory |
| 赋能 | 帮助、提升能力 | help, enable (only as a normal technical verb), support |
| 抓手 | 措施、手段 | measure, action, approach |
| 颗粒度 | 详细程度、精度 | level of detail, granularity (material science only) |
| 告警 | 警告（Warning）；安全事件用安全警报（Alert） | warning; safety alert |
| 新同事 | 新人 | newcomer |
| 记录库总数 | 记录数量、已发布记录数 | number of published records (never internal database totals) |
| legacy | 旧版、较早版本、原有做法 | older version, previous implementation |
| 内部 QA | 内部测试、内部质量检查 | internal testing, quality checks |
| ADR 共识 | 已确认的设计决定 | documented design decision |
| plan executed | 计划已完成 | completed as planned |
| new colleague | newcomer | newcomer |
| warning / alert used interchangeably | warning = non-fatal notice; alert = safety-critical notice | warning vs safety alert |

**Do not mechanically replace normal technical usages.** “Phase alignment”, “closed-loop control”, “gate-controlled device”, or “grid alignment” are ordinary engineering terms and should keep their names. Judge the sense in context. 不要机械替换正常技术术语；请按语义判断。

## 4. Status vocabulary

Use these terms consistently in reports, UI, and knowledge-base cards.

| Term (English) | 中文 | Meaning | Do not imply |
|---|---|---|---|
| Warning | 警告 | A non-fatal condition that needs attention; results may remain usable with stated limits. | Safety-critical danger; do not write “告警”. |
| Safety alert | 安全警报 | A safety-critical or urgent condition requiring immediate action or carrying risk of harm. | A routine numerical warning. |
| Not converged | 未收敛 | Iterations or statistics did not meet the stated convergence criteria. | Usable quantitative result; “done”. |
| Diagnostic only / diagnostic-level | 诊断级 | Run for inspection, troubleshooting, or trend checking only. | Validation, design basis, or acceptance. |
| Engineering feasibility | 工程可行 | Passed the stated engineering screening criteria (for example the repository's ≤5% screening criterion). A screening judgment. | Academic validation or “validation-level”. |
| Academic validation | 学术验证 | Passed predefined acceptance criteria against an independent, high-quality reference, with traceable evidence and required review. | A single simulation, a plausible plot, or a draft. |
| Draft | 草稿 | Proposal or incomplete contribution, not yet reviewed as accepted. | Reviewed or verified. |
| Reviewed | 已评审 | Technical content was reviewed by an independent reviewer. | Results passed acceptance. |
| Verified | 已验证 | Acceptance criteria passed, evidence frozen, and the required independent review completed. | Self-certified, or implied by any single test. |
| Simulation / numerical model | 模拟、仿真、数值模型 | A method used to produce results. | A validation status by itself. |

Never write “验证级 / validation-level / validation-grade”, “已验证 / verified”, or “学术验证 / academic validation” for a draft, a diagnostic run, a preliminary check, or a simulation unless the defined acceptance evidence and review are present and cited. If the status is not yet established, say “diagnostic-level; acceptance not yet checked” or “not converged”.

## 5. Warnings vs safety alerts

Keep two separate concepts and two separate labels:

- **Warning (警告)** — something non-fatal needs attention. Example: “Flow finished with two warnings. The trend is useful for inspection, but the result has not met the convergence criteria; check the limits before using it.”
- **Safety alert (安全警报)** — someone or something may be harmed, or urgent action is needed. Example: “Safety alert: pressure exceeds the allowed limit. Stop the run and reduce the inlet pressure.”

In UI copy, place safety alerts above warnings and use distinct text (and, if color is used, a distinct icon and label). Never use “告警” to cover both, and never downgrade a safety alert to a routine warning.

## 6. Report examples

### Outcome line

- Avoid: `完成 · 有告警`
- Use: `Flow finished with warnings. Check the limits first.`
- 中文避免：“完成·有告警”；中文使用：“流程完成，存在警告，请先看限制。”

### Onboarding copy

- Avoid: “New colleagues can get started in 5 minutes.”
- Use: “Newcomers can get started in 5 minutes.”
- 中文避免：“新同事 5 分钟上手”；中文使用：“新人 5 分钟上手。”

### Diagnostic vs validation

- Avoid: “The simulation reached validation-level.”
- Use: “This was a diagnostic run on one mesh. It is not converged and has not been checked against the acceptance criteria; use it only to inspect trends.”
- 中文避免：“模拟结果已达到验证级”；中文使用：“本次为单网格诊断级试算，尚未收敛，也未对照验收口径检查；仅用于观察趋势。”

### Warnings and safety alerts

- Avoid: “The run has alerts; see the panel.”
- Use: “Warning: residual did not reach the target after 200 iterations; the result is not converged. Safety alert: none.”
- 中文避免：“运行有告警”；中文使用：“警告：残差在 200 次迭代后仍未达到目标，结果未收敛。安全警报：无。”

### Evidence and limits

- Avoid: “Verified by tests.”
- Use: “Offline checks passed (42 checks). This does not establish physical accuracy; mesh sensitivity and experimental comparison have not been checked. Evidence: EV-xxx; case record: `cases/...`.”
- 中文避免：“测试通过，已验证”；中文使用：“离线检查通过（42 项）。这只说明程序检查通过，不代表物理精度；网格敏感性和实验对比尚未核对。证据：EV-xxx；案例记录：`cases/...`。”

### Paths and secrets

- Avoid in a report: `See E:\...\CFDAutoPipe\out\report.docx` or a real token value.
- Use: “See the generated report (`reports/example.md`)” or a repository-relative path. For installation instructions, placeholders such as `C:\Users\<user>\...` are acceptable only in generic examples.

## 7. Prohibited content

1. **Internal jargon** from §3, including “告警”, “新同事”, “legacy”, “内部 QA”, “ADR 共识”, “plan executed”, and internal database totals such as “记录库总数”.
2. **Local absolute paths** in reports and user docs: Windows drive paths, `/Users/...`, `/home/...`, `file:///...`, or private host paths. Use repository-relative paths, public URLs, or clearly marked placeholders in installation examples.
3. **Secrets and private data**: API keys, tokens, passwords, private keys, personal contact details, private IPs, internal hosts, private project names, or unpublished data.
4. **Validation overclaims**: calling a draft, diagnostic run, preliminary check, or simulation “validation-level”, “verified”, or academically validated without the defined evidence and review.
5. **Mixing warning and alert** under one vague label, or hiding a warning or safety alert in color alone.
6. **Missing limits**: presenting a result without its applicability, convergence state, uncertainty, or evidence status when those matter to use.
7. **Rewriting history**: do not edit old reports or data just to make a style check pass. Apply this guide to new or changed user-facing content and handle older material in a separate, reviewed cleanup.

## 8. Technical whitelist

The checker skips user-facing prose rules in these cases:

- fenced code blocks and inline code (`` `...` ``) in Markdown;
- fields of JSON objects whose names are technical identifiers, and technical enum values such as `warning`, `Alert`, `legacy`;
- HTML comments and `<script>`/`<style>` blocks for prose checks;
- directories named `tests/`, `fixtures/`, or `golden/` during a directory scan (test fixtures);
- the normative files themselves (`AGENTS.md`, this guide and its Chinese version, `scripts/check_report_terms.py`, `tests/test_report_terms.py`), which necessarily quote the avoid list.

Secrets and local absolute path patterns are still checked in raw text, including code examples, because a leaked key does not become safe by being inside backticks. Do not use the whitelist as a reason to hide internal jargon in user-facing prose.

## 9. How to check

The checker uses only the Python standard library and does not start a solver, install packages, or access the network.

```text
python scripts/check_report_terms.py --root . docs/ README.md
python scripts/check_report_terms.py --root . --json
python tests/test_report_terms.py
```

- `--root DIR` sets the directory relative to which paths are resolved and reported (default: the current directory).
- Positional paths restrict the scan to files or folders under the root. With no paths, the whole root is scanned using the default document extensions.
- `--extensions .md,.txt,.json,.html,.htm,.rst` changes the set of scanned extensions.
- `--json` prints one machine-readable JSON object with `findings`, counts, and `ok`.
- Exit codes: `0` = no findings; `1` = one or more findings; `2` = usage, root, or I/O error.

A clean scan means the listed wording rules did not match. It does not prove that the technical claims, evidence, or review are correct; a human still has to check those.

## 10. Reviewer checklist

- [ ] Outcome, warnings or safety alerts, and the first limitation appear near the top.
- [ ] No forbidden jargon; warning and safety alert are distinct; normal technical terms are not mechanically replaced.
- [ ] Draft, diagnostic, simulation, engineering feasibility, academic validation, and verified are used with their defined meanings.
- [ ] Evidence, acceptance criteria, uncertainty, and limits are stated or clearly marked “待确认 / to be confirmed”.
- [ ] No secrets, personal data, internal paths, private hosts, or internal database totals.
- [ ] Paths are repository-relative or public links; code identifiers and enum values are unchanged.
- [ ] The checker and offline tests were run for changed files; any remaining findings are recorded honestly.
