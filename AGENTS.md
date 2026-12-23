# AGENTS.md — Rules for AI maintainers / 给后续 AI 维护者的规则

This file is mandatory for every AI coding assistant, reviewer, or orchestration agent that works on this repository, including lead agents and delegated subagents. Read it before writing anything a user can see. **本文件对后续接手本仓库的所有 AI（包括主代理、子代理、审查者）具有强制约束力；写入任何用户可见内容前先读本文件。** Lead agents must pass this file and the style guides below to every subagent, and must check their deliverables against it. 主代理须在启动子代理时转交本文件与下方语言规范，并在合并前检查其交付。

## 1. What counts as user-facing / 适用范围

These rules apply to everything a user, contributor, or future maintainer reads:

- generated calculation reports (Markdown, Word, PowerPoint, PDF, HTML), status updates, release notes, summaries, and report templates;
- README files, docs, guides, knowledge-base cards, issue/PR templates, and UI text (labels, buttons, tooltips, banners, help text, error messages, and empty states);
- commits, PR descriptions, review comments, and chat replies that describe results or limitations.

Only genuine code, schema field names, status enum values, log excerpts, and offline test fixtures are exempt (see §6). Internal team slang is never acceptable just because the audience is technical. 只有真正的代码、字段名、状态枚举、日志摘录和离线测试夹具豁免；读者是工程师也不能成为使用内部口语的理由。

## 2. Plain language is required / 必须使用平实语言

Write for a competent CFD engineer who has never seen the project's internal discussions. Say what happened, what it means, what is uncertain, and what the reader should do next. Use short, direct sentences. Prefer the concrete term over the abstract one. 面向熟悉 CFD、但不了解项目内部讨论的读者写作：说清发生了什么、结果意味着什么、还有什么不确定、下一步该做什么。

Do not use internal team slang, management speak, or shorthand from planning discussions. 不得使用内部团队口语、管理话术或规划讨论中的简写。

| Prohibited / 禁止 | Use instead / 改为 |
|---|---|
| 收口 | 完成、汇总、结束、定稿 |
| 兜底 | 备用方案、默认做法、保底措施 |
| 链路 | 流程、步骤、调用顺序 |
| 门控 | 检查、校验、准入门槛 |
| 落盘 | 保存到文件、写入文件 |
| 跑通 | 运行成功、可以运行 |
| 拍板 | 决定、确认 |
| 对齐（内部沟通义） | 保持一致、统一、确认 |
| 闭环（管理义） | 完整流程、完成一轮并检查结果 |
| 赋能 | 帮助、提升能力 |
| 抓手 | 措施、手段 |
| 颗粒度 | 详细程度、精度 |
| 告警 | 警告（Warning）；安全事件用安全警报（Alert） |
| 新同事 | 新人 |
| 记录库总数 | 记录数量、已发布记录数（不要披露内部库的总数） |
| legacy | 旧版、较早版本、原有做法（English: older version / previous implementation） |
| 内部 QA | 内部测试、内部质量检查（English: internal testing / quality checks） |
| ADR 共识 | 已确认的设计决定（English: documented design decision） |
| plan executed | 计划已完成（English: completed as planned） |
| new colleague | newcomer |
| 本机绝对路径（如 `C:\Users\...`、`/home/...`） | 仓库相对路径或公开链接；需要示例时用占位符 |

Everyday technical uses are not slang: for example phase alignment, a closed-loop controller, or gate-controlled hardware may keep their normal technical names. Do not mechanically replace them; judge the meaning. 普通技术含义不算内部用语：相位对齐、闭环控制、门控器件等应保留正常技术名称，按语义判断，不要机械替换。

The complete glossary, report structure, status vocabulary, and worked examples are in:

- English: [docs/REPORT_STYLE_GUIDE.en.md](docs/REPORT_STYLE_GUIDE.en.md)
- 中文：[docs/REPORT_STYLE_GUIDE.md](docs/REPORT_STYLE_GUIDE.md)

## 3. Warnings and safety alerts are different / 必须区分警告与安全警报

- **Warning（警告）**: a non-fatal condition that needs attention. Results may still be usable, with stated limits. Example: “流程完成，存在警告，请先看限制。”
- **Alert（安全警报）**: a safety-critical or urgent condition that requires immediate action or may cause harm. Example: “安全警报：压力超过允许值，请立即停止运行。”

Never merge the two meanings under “告警”. In UI copy, logs, and reports keep the English or Chinese terms distinct and explain what happened. 不得用“告警”混淆两者；界面、日志和报告要保留 Warning/Alert 或“警告/安全警报”的区别。

## 4. Status and evidence language / 状态与证据用语

- **Draft（草稿）**, **diagnostic only / diagnostic-level（诊断级）**, **preliminary checks**, and **simulations（模拟/仿真）** are not validation-level. A run, a plausible-looking plot, or a single-grid simulation must not be described as “验证级”, “已验证”, “validation-level”, “experimentally validated”, or equivalent. 不得把草稿、诊断、初步检查或模拟/仿真写成验证级或已验证。
- Use **未收敛 (not converged)**, **诊断级 (diagnostic only)**, **工程可行 (engineering feasibility)**, **学术验证 (academic validation)**, and **已验证 (verified)** only according to their defined criteria. “工程可行” is a screening judgment, not validation-level. 工程可行是筛选判断，不等于学术验证。
- “已验证/verified” and “学术验证/academic validation” require stated acceptance criteria, traceable frozen evidence, and the independent review required by the knowledge-base rules. Do not self-certify. 已验证与学术验证必须有明确的验收口径、可追溯的冻结证据和独立复核，不能自封。
- State limits and uncertainty next to the result, not only in a footnote far away. Cite evidence (EV-ID, DOI, file, hash) or say clearly that a claim is an estimate or needs confirmation. 限制、不确定度、证据来源或“待确认”要写在结果附近，不能藏着不说。
- Separate what was observed or computed from what is inferred. Label simulations as simulations. 观察/计算结果与推断要分开，模拟要标明是模拟。

## 5. Privacy and security / 隐私与安全

- Never include API keys, tokens, passwords, private keys, personal data, internal hostnames/IPs, private project names, local absolute paths, or internal database totals in user-facing content. 用户可见内容不得包含密钥、令牌、密码、私钥、个人信息、内部主机/地址、私有项目名、本机绝对路径或内部库总数。
- Use repository-relative paths (`docs/...`) or public URLs. Example placeholders such as `C:\Users\<user>\...` are for generic install instructions only, not for reports of real runs. 使用仓库相对路径或公开链接；占位符只用于通用安装说明。
- If you find a secret-like value, do not copy it into a report, issue, chat reply, or scan output. Fix or redact it and record only the file, line, and rule. 发现密钥样值时不要在报告或对话中复述，只记录位置与规则。

## 6. Technical whitelist / 技术白名单

Code identifiers, schema keys, enum values (for example `warning`, `Alert`, `legacy`, `warning_code`), fenced code blocks, test fixtures under `tests/`, and quoted log excerpts are technical content and may keep their exact spelling. Do not rename public code, API fields, or enum values to satisfy the prose rules. Explain them in plain language when they appear in user-facing text (for example: “the `warning` field is the list of non-fatal warnings”). 代码标识符、模式字段名、枚举值、测试夹具和日志摘录保留原样；不要为了文字规范改 API、字段名或状态枚举，在面向用户的文字中用平实语言解释它们。

## 7. Required checks before finishing / 交付前必须检查

1. Run the offline check on every report, README, guide, or UI text you created or changed:

   ```text
   python scripts/check_report_terms.py --root . <changed files or folders>
   ```

   Treat any finding in files you touched as blocking; fix the wording instead of disabling the rule. 对自己改动的文件，任何检查结果都要修到通过。

2. Run the offline tests (standard library only; no solver or network):

   ```text
   python tests/test_report_terms.py
   ```

3. A full-repository scan (`python scripts/check_report_terms.py --root .`) may still list older files awaiting cleanup. Do not claim it passed if it did not, and do not bulk-rewrite unrelated historical reports or old data to make it green. Record the remaining files for a separate cleanup. 全仓扫描可能仍有历史文档待清理；不能谎称通过，也不要在无关任务里大面积改写历史报告或旧数据。

4. Review the rendering the user will see, not only the source text: check headings, tables, captions, status labels, warnings, and limitations in the final report or UI. 检查最终呈现给用户的版本，而不只是源文本。

5. When a new recurring slang term is found, add it to the style guides and `scripts/check_report_terms.py` with an offline test in `tests/test_report_terms.py`. 新增常见内部用语时，同步更新规范、检查脚本与离线测试。

## 8. Files / 相关文件

- [Report style guide (English)](docs/REPORT_STYLE_GUIDE.en.md)
- [报告语言规范（中文）](docs/REPORT_STYLE_GUIDE.md)
- [Checker](scripts/check_report_terms.py) and [offline tests](tests/test_report_terms.py)
