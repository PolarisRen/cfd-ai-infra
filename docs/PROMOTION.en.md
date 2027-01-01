# Promotion kit and post drafts: CFDAutoPipe v1.5.0

[English](PROMOTION.en.md) | [简体中文](PROMOTION.md) · [README](../README.en.md)


> **Current positioning (2027-01-01, v1.7.7):** this page is **historical v1.5.0 promotion material and sample drafts** kept for traceability; its version numbers, release links, CI and test numbers belong to that time. Old slogans such as "evidence-recording and workflow platform" are superseded; old sample positioning below has been replaced with the current **"evidence-recording and workflow platform"** wording. Current positioning also states: it does not generate general-purpose cases, does not embed an LLM/AI model, and is not a solver replacement; it is a local execution, per-run approval, evidence and read-only workbench layer for Fluent/STAR. **There is currently no validation-grade result; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).** Do not treat the v1.5.0 version/CI/test records here as current status; see [README](../README.md), [current capabilities](current_capabilities_and_limits.md), [project status](project_status_20270101.md) and [CI notes](../.github/workflows/README.md).
> **Purpose and limits.** This is a ready-to-use promotion kit for maintainers and contributors. It is not a claim that the project is validated, production-ready or a replacement for engineering judgement. Every fact below can be checked in this repository, the figure index and the public Release. The social card and GIFs are derived presentation assets: they are not new solver runs and not validation-grade evidence.

## 1. Release links and shared wording

- **Repository**: <https://github.com/PolarisRen/cfd-ai-infra>
- **v1.5.0 Release**: <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0>
- **10-minute offline quickstart**: [English](tutorials/quickstart_offline_workflow.en.md) · [简体中文](tutorials/quickstart_offline_workflow.md)
- **Figure provenance, hashes and limits**: [docs/images/README.md](images/README.md)
- **One-line description**: CFDAutoPipe is a deterministic local CFD evidence-recording and workflow platform (a local execution, per-run approval, evidence and read-only workbench layer for Fluent/STAR) with shared explicit workflows across a Python API, CLI, MCP server and read-only workbench UI adapter. The core embeds no LLM/AI model or chat service, does not generate general-purpose cases and is not a solver replacement; heavy computations need explicit user approval. The current main workbench is the DSH read-only workbench; the older NiceGUI prototype is historical/backup only.

Always state these identity and scope limits:

- This is **not an official Ansys or Siemens project**, and it has no affiliation with or endorsement from either company. "Evidence-recording and workflow platform" means tooling that organises, records and retains approval/run evidence, reports and citations; it does not mean "validation passed". **There is currently no validation-grade result; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).**
- Real meshing or solving still requires a licensed local ANSYS installation and the user's explicit approval. Offline demos, the fake/mock backend and community draft cards are not real solver results.
- The fake/mock backend is explicit opt-in only; `auto` never selects fake, and simulated results are marked `simulated`.
- The Re = 100 cylinder case is a real preliminary record: single mesh, single time step, continuity residual never below `1e-5` (recorded `not_converged`), **not validation-grade** and not suitable as design input.

## 2. Assets (all in this repository)

| Asset | What it is and its format | Link |
|---|---|---|
| `docs/images/social_preview.png` | **v1.5.0 social preview card (historical asset)**: 1280×640 RGB PNG. A real Re = 100 force-history figure on a dark background with the title, v1.5.0 badge, the historical subtitle "确定性本地 CFD 证据记录与工作流平台" (old slogan, superseded; current positioning is "evidence-recording and workflow platform"), three feature lines and a limits footer. **The image has not been regenerated; regenerate/replace it and attach the current non-validation statement before using it as current main visual material. Derived presentation asset, not new data or validation evidence.** | [PNG](images/social_preview.png) |
| `docs/images/cylinder_re100_evidence.gif` | Real Re = 100 run animation: force history → primary two-cycle window → limits card. 1280×840, 3 frames, infinite loop. | [GIF](images/cylinder_re100_evidence.gif) |
| `docs/images/cylinder_re100_force_history.png` | Original force-history figure (real recorded run, unmodified). 3214×1864. | [PNG](images/cylinder_re100_force_history.png) |
| `docs/images/cylinder_re100_primary_window.png` | Original primary two-cycle window figure. 3154×1684. | [PNG](images/cylinder_re100_primary_window.png) |
| `docs/images/cylinder_re100_residual_history.png` | Original residual-history figure: continuity residual stays above `1e-5`. 3184×1384. | [PNG](images/cylinder_re100_residual_history.png) |
| `docs/images/workbench_public_ui_qa.gif` | Public read-only workbench UI: hover formula help in light theme → limitations help in dark theme. 1280×1024, 2 frames. **Browser-QA sample data, not solver results.** | [GIF](images/workbench_public_ui_qa.gif) |
| `docs/tutorials/quickstart_offline_workflow.en.md` / `.md` | 10-minute offline walkthrough: one-command install → `detect` → `dry-run` → knowledge-library validation → approval record → runtime estimate → offline batch planning → reading the Re = 100 results and limits. It never starts a solver. | [EN](tutorials/quickstart_offline_workflow.en.md) · [中文](tutorials/quickstart_offline_workflow.md) |
| `docs/images/README.md` | Provenance, statistics, SHA-256 values, frame-by-frame notes and all limits. | [Figure index](images/README.md) |
| `README.md` / `README.en.md` | Chinese-default project overview and English counterpart, with the 30-second demo, install, capabilities and limits. | [简体中文](../README.md) · [English](../README.en.md) |
| `docs/UPDATING.en.md` / `docs/UPDATING.md` | Safe updating and maintainer release procedure. | [EN](UPDATING.en.md) · [中文](UPDATING.md) |

**Attribution for the social card and GIFs**: *CFDAutoPipe contributors (maintainer: PolarisRen)*, CC-BY-4.0. Code and scripts are GPL-3.0-or-later. If you adapt them, say so and keep the same limits text.

**The social card and GIFs are derived presentation assets.** `social_preview.png` resizes the published real force-history figure and adds rounded corners, title, captions and a limits footer. It does not alter the curve, axes, legend or numbers and adds no simulation data. Small labels are smaller after downscaling; use the original figures and the [figure index](images/README.md) for exact values.

## 3. Ready-to-post short posts

### 3.1 English short post (X / LinkedIn / Reddit, about 80 words)

> CFDAutoPipe v1.5.0 is out: a deterministic local CFD evidence-recording and workflow toolkit. STAR-CCM+ 2306 adds P2 offline pieces: a Java-macro preview generator and an offline log parser. The public read-only workbench locks help with Alt (left/right/AltGraph), and the safe updater handles stable-tag fallback and verification retries. No real solver is started; the Re = 100 cylinder record remains preliminary, not validation-grade. Not affiliated with Ansys or Siemens.

Link: <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> · prefer `docs/images/cylinder_re100_evidence.gif` (or a regenerated social card; the existing `docs/images/social_preview.png` has an outdated slogan) with its limits caption.

### 3.2 Chinese short post (微博 / 朋友圈 / 群, about 150 characters)

> CFDAutoPipe v1.5.0：确定性本地 CFD 证据记录与工作流平台。STAR-CCM+ 2306 离线部分新增 Java macro 仅预览生成器与离线日志解析器；公开只读工作台支持通用 Alt（左/右/AltGraph）锁定，更新器加强稳定版本回退与重试校验。仍不启动真实求解器；Re=100 仍非验证级。

Append: <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> and the repository link; prefer `docs/images/cylinder_re100_evidence.gif` (or a regenerated social card; the existing social preview has an outdated slogan).

## 4. English long post (Show HN / Reddit)

### Title

**Show HN:** `Show HN: CFDAutoPipe – a deterministic local CFD workflow toolkit (v1.5.0)`

**Reddit alternative:** `CFDAutoPipe v1.5.0 – open-source deterministic local CFD evidence-recording and workflow toolkit`

### Body

Hi HN / r/CFD — I maintain CFDAutoPipe, an open-source (GPL-3.0-or-later) deterministic local CFD evidence-recording and workflow platform. Version 1.5.0 is out: <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0>. It is not an official Ansys or Siemens project, not a Fluent replacement, and not a fully automatic CFD system.

What it does: validate YAML → preview a plan → write an explicit approval record → run only after approval → record what actually ran → export structured results and reports. Entry points are a Python API, CLI, MCP server (read-only by default; heavy tools require explicit approval), local WebUI and an optional read-only workbench UI adapter. The core embeds no LLM or chat service. Real meshing or solving still requires a licensed local ANSYS installation and the user's explicit approval.

What's new in v1.5.0:

- **STAR-CCM+ 2306 P2 offline pieces:** a Java-macro preview-only generator (explicit `UNCONFIRMED_API_*` placeholders; `execute()` deliberately throws `UnsupportedOperationException`, so it is not a runnable real macro) and a standard-library offline log parser (residuals, monitors, total force/moment, drag/lift coefficients, convergence and licence/fatal diagnostics; it never invents values, parses `.sim` or starts a solver). Eleven offline contract tests were added. Real 2306 execution, Java compilation/API validation, licensing and stdout capture remain unimplemented.
- **Generic Alt lock in the public read-only workbench:** Alt on either side (left or right) and AltGraph all lock the current help entry; releasing Alt or window blur unlocks. Implementation and copy now use generic Alt, and isolated headless-Edge QA grew to 69 checks (6/6 UI test methods passing) while remaining read-only and never starting a solver.
- **Hardened safe updater:** automatic checks consider stable SemVer tags only and fail explicitly when no stable tag exists; an explicit `--repo` drives both the API lookup and the tag fallback; if the checkout is already at the target commit but the `.venv` version is stale, it retries reinstall and verification. All 21 update tests pass.
- **Promotion assets and bilingual cleanup:** a 1280×640 social preview card and asset index were added; Chinese and English docs use consistent generic-Alt wording, with Chinese as the default `README.md`, and the version is 1.5.0.

The explicit fake/mock backend, read-only batch progress, optional saturation statistics and the small-budget real Fluent point-probe check introduced in v1.4.0 remain available. The Fluent point-probe check covers only probe sampling, error recording and progress projection — not flow convergence, grid independence or physical accuracy.

Real-run example and honest limits. The figure below is from a real Re = 100 2D laminar cylinder record: 0.05–90 s, 1,800 samples, a single mesh (~125,356 triangles, no boundary-layer prism layers) and a single time step. Primary window 75.352–87.303 s, 239 samples: mean C_D 1.36891, lift RMS 0.23516, St 0.16736. Computing to t = 90 s is not convergence: the continuity residual never fell below `1e-5` (final 7.8362e-4, recorded `not_converged`), and the 5 s mean drag still drifts upward. It is preliminary evidence only — not validation-grade and not design input. The demo GIFs are derived presentation assets, the workbench screenshots contain browser-QA sample data (not solver results), approval records are caller-declared integrity bindings (not signatures), and runtime estimates are uncalibrated historical analogues that return `insufficient_data` without enough real records.

![Lift and drag coefficient histories for a real Re = 100 2D laminar cylinder run](https://raw.githubusercontent.com/PolarisRen/cfd-ai-infra/v1.5.0/docs/images/cylinder_re100_force_history.png)

*Real recorded run: Re = 100 2D laminar cylinder, single mesh, single time step. The shaded primary two-cycle window is 75.352–87.303 s. The continuity residual never fell below `1e-5`; this is preliminary evidence, not validation-grade.*

Try it without ANSYS: Windows users can double-click `install.cmd` or run the `install.ps1` PowerShell command; macOS/Linux users can run `bash install.sh`. Then follow the [10-minute offline quickstart](https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/tutorials/quickstart_offline_workflow.en.md), which never starts a solver. Only `run` and `batch-run --execute` can start a solver, and both require explicit approval plus a licensed local ANSYS installation.

**Links:** repository <https://github.com/PolarisRen/cfd-ai-infra> · v1.5.0 Release <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> · quickstart <https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/tutorials/quickstart_offline_workflow.en.md> · figure provenance and limits <https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/images/README.md>

Feedback and contributions are welcome; the project is under active development. Not affiliated with Ansys or Siemens.

## 5. Chinese long post (知乎 / 公众号 / CSDN)

### 标题：给 CFD 自动化补上审批、证据与边界——CFDAutoPipe v1.5.0

CFD 自动化的难点，不只是把脚本串起来，而是事后能答清楚：批准了什么、实际跑了什么、结果允许支撑什么结论。CFDAutoPipe v1.5.0 已发布，它是一个确定性的本地 CFD 证据记录与工作流平台，重点就是把这三点做成可检查、可复现的流程。需要先说明：它不是 Ansys 或 Siemens 的官方项目，也不宣称“替代 Fluent”或“全自动 CFD”。

它的做法很朴素：先校验 YAML 并预览方案，需要重计算时由用户显式批准并留下审批记录，之后才可能启动求解器；运行后保留残差、力历史等记录，再导出结构化结果、报告与饱和统计。入口包括 Python API、CLI、MCP（默认只读，重计算工具需显式批准）、本地工作台与可选的只读工作台 UI 适配器；核心不内嵌 LLM 或聊天服务。真实网格划分或求解仍需要本机已授权的 ANSYS 安装与用户批准。

v1.5.0 的主要更新：

- **STAR-CCM+ 2306 P2 离线部分**：新增 Java macro 仅预览生成器（显式 `UNCONFIRMED_API_*` 占位，`execute()` 故意抛出 `UnsupportedOperationException`，不是可直接运行的真实 macro）与纯标准库离线日志解析器（残差、监测点、总力/力矩、阻力/升力系数、收敛与许可/致命错误诊断；不编造数值、不解析 `.sim`、不启动求解器）。新增 11 项离线契约测试；真实 2306 执行、Java 编译/API 校验、许可与 stdout 捕获仍未实现。
- **公开只读工作台：通用 Alt 锁定**：任意一侧 Alt（左右均可）与 AltGraph 均可锁定当前帮助条目，松开或窗口失焦解锁；文案与实现同步为通用 Alt，隔离无头 Edge QA 扩充到 69 checks（6/6 项 UI 测试通过），仍只读、不启动求解器。
- **更稳健的安全更新器**：自动检查只考虑稳定 SemVer tag，没有稳定 tag 时明确失败而不是静默；显式 `--repo` 同时作用于 API 查询与 tag 回退；代码已在目标提交但 `.venv` 版本不一致时会重试重装与校验。更新测试 21 项全部通过。
- **推广素材与双语材料**：新增 1280×640 社交预览图与素材索引；中英文文档统一 Alt 文案，中文仍为默认 `README.md`，英文对应文件使用 `.en.md`。

v1.4.0 引入的显式 fake/mock 后端、只读批量进度、报告可选饱和统计与真实 Fluent 点探针小预算检查继续保留；后者只覆盖点探针采样、错误记录与进度投影，不证明流动收敛、网格无关或求解精度。

![真实 Re=100 二维层流圆柱升力与阻力系数时程](https://raw.githubusercontent.com/PolarisRen/cfd-ai-infra/v1.5.0/docs/images/cylinder_re100_force_history.png)

*图：真实运行记录，Re=100 二维层流圆柱的升力/阻力历史；单网格、单时间步，阴影为主双周期统计窗 75.352–87.303 s。连续性残差从未低于 `1e-5`，仅作初步证据，不是验证级结果。*

这张图值得配着限制一起看。它来自一次 Re=100 的二维层流圆柱计算：单网格（约 125,356 个三角形、无边界层棱柱层）、单时间步，记录范围 0.05–90 s、1,800 个样本。主统计窗 75.352–87.303 s、239 个样本：平均阻力系数 1.36891、升力 RMS 0.23516、St 0.16736。但连续性残差从未低于 `1e-5`（末值 7.8362e-4，记录为 `not_converged`），5 s 平均阻力仍在缓慢上漂。因此它只是初步证据，不是验证级结果，也不能作为设计输入。完整数值、来源、哈希与离线诊断图的限制见[图源说明](https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/images/README.md)。

想自己试，不需要先装 ANSYS。Windows 可双击 `install.cmd`，或运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`；macOS/Linux 运行 `bash install.sh`。随后照[10 分钟离线快速上手](https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/tutorials/quickstart_offline_workflow.md)完成 `detect`、`dry-run`、知识库校验、审批记录、耗时估算与批量规划，全程不启动求解器。它适合希望把审批、证据与诚实边界放回 CFD 工作流的工程师、研究者和工具开发者；项目仍在积极开发中，欢迎通过 Issue/PR 反馈。

**发布链接**：仓库 <https://github.com/PolarisRen/cfd-ai-infra> · Release <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> · 快速上手 <https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/tutorials/quickstart_offline_workflow.md> · 图源与限制 <https://github.com/PolarisRen/cfd-ai-infra/blob/main/docs/images/README.md>

## 6. Claims: safe wording and wording to avoid

| Supported wording (evidence in this repository) | Avoid |
|---|---|
| "Deterministic local CFD evidence-recording and workflow platform (local Fluent/STAR execution, approval, evidence and read-only workbench layer); not an official Ansys/Siemens project" | "Verification platform / validated platform", "Official Ansys/Siemens project", "Fluent replacement", "general-purpose case generator", "built-in AI/LLM model", "fully automatic CFD", "AI replaces CFD engineers" |
| "Real recorded run; single mesh, single time step, preliminary, not validation-grade" | "validated", "converged", "grid-independent", "matches experiment", "ready for design input or acceptance" |
| "Continuity residual never fell below `1e-5`; recorded `not_converged`" | Quoting force coefficients or the lift plateau without the residual and single-mesh limits |
| "Explicit fake/mock backend; `auto` never selects fake, results are marked `simulated`" | "Real solver results without ANSYS", "fake accuracy is calibrated", "auto switches to mock" |
| "Read-only batch progress: displays existing batch records and states" | "Automatic batch solving", "automatically resumes or approves batches" |
| "Optional report saturation statistics: transcribes existing stats/evidence, keeps missing as `NOT_RUN`, no recomputation or automatic judgement" | "Report proves periodic saturation", "automatically issues a validation-grade conclusion" |
| "Real Fluent 2025 R1 point-probe check: serial, 2 time steps, 2 probes, 5 variables, 20 real sample values, 0 errors; covers sampling, error recording and progress projection only" | "Full Fluent pipeline validated", "solver accuracy, convergence or grid independence proven", "works with every Fluent version" |
| "STAR-CCM+ 2306 offline adapter: P1 read-only detect/dry-run/explicit fake; P2 offline Java-macro preview and log parser only; real 2306 execution/compilation/API validation/`.sim` parsing not implemented" | "STAR-CCM+ 2306 solving supported", "generated Java macro is directly runnable", "can parse `.sim`", "production replacement for STAR-CCM+" |
| "Public workbench help lock: Alt (left or right, including AltGraph); read-only, never starts a solver" | "Only one side's Alt works", "locking executes or modifies solver state" |
| "Approval record binds YAML bytes, effective config, case, output directory and budget; `approved_by` is caller-declared" | "Digital signature", "certified consent", "SSO login", "audit compliance certified" |
| "Runtime estimate is an uncalibrated historical analogue; returns `insufficient_data` without enough records" | "Predicts runtime", "guaranteed ETA", "predicts convergence" |
| "One-click installer creates/reuses `.venv` and runs offline checks; ANSYS extras only install Python client packages" | "One click installs ANSYS or a licence", "starts Fluent automatically after install" |
| "Public read-only workbench screenshots contain browser-QA sample data" | "The values in the screenshot are CFD results" |
| "Five residual dependency security alerts are individually dismissed as `tolerable_risk` because no upstream patched release exists" | "Zero vulnerabilities", "all fixed", "dismissed means fixed" |

Use "warning" only for a warning and "security alert" (or "Dependabot security alert") for safety/security events; do not use one word for both. Chinese copy follows the same rule: “警告（warning）” versus “安全警报（alert）”.

## 7. Publishing checklist

- [ ] **Release is actually public.** Check that <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> resolves and is neither draft nor prerelease; title, tag and notes agree. If the URL or tag changes, update the drafts and this page first.
- [ ] **README and bilingual entry points.** Confirm `README.md` is still the Chinese default and `README.en.md` is the English counterpart; the top language switch, 30-second demo limits, and links to `PROMOTION.md` / `PROMOTION.en.md` all work. English counterparts keep the `.en.md` naming. The version number, commands and local links in `docs/tutorials/README.md` and both quickstarts agree with v1.5.0.
- [ ] **Social preview and attachments.** Upload/update the preview under GitHub repository Settings → Social preview; the existing `docs/images/social_preview.png` is a v1.5.0 asset with an outdated slogan, so regenerate/replace it before use or prefer `docs/images/cylinder_re100_evidence.gif`. Keep the caption (real run, single mesh, single time step, continuity residual above `1e-5`, not validation-grade). Do not present the derived card as separate evidence.
- [ ] **CI and scope of checks.** v1.5.0-era CI/test numbers below are historical (see the [release archive](releases/README.md)); the current `ci` workflow now also runs the full offline regression (unit + fake-integration, no ANSYS and no real solver) in addition to static checks, offline smoke and library validation. Actual GitHub Actions results must be confirmed after push (see [.github/workflows/README.md](../.github/workflows/README.md)); current local public test records are in the [project status](project_status_20270101.md) and [README](../README.md). `real-solver-contract.yml` remains an optional self-hosted real-solver job; do not claim it ran without a matching runner/licence. Historical offline records, the real Fluent point-probe check and real-solver re-verification must not be merged into "all real solver layers validated".
- [ ] **Install path works.** `install.ps1 -DryRun` (Windows PowerShell) and `bash install.sh -n` print planned commands without changing files. The default one-click install creates or reuses `.venv`, installs editable with the default extras `mcp,report,viz`, then runs the version check and offline knowledge-library validation. The scripts never start Fluent/ANSYS, configure licences or approve runs; `-WithAnsys` / `--with-ansys` only add Python client packages and still require a licensed local ANSYS installation.
- [ ] **Licence and attribution.** Code/scripts are GPL-3.0-or-later; docs, figures, templates and problem/recipe cards are CC-BY-4.0 unless a file states otherwise for third-party material. When reposting figures or GIFs, credit *CFDAutoPipe contributors (maintainer: PolarisRen)*, indicate changes and keep the limits. Never use Ansys or Siemens marks to imply official status.
- [ ] **Dependency security alerts are reported honestly.** As checked on 2026-12-23, after the minimal `requirements-lock.txt` pin refresh, 50 of the original 55 Dependabot security alerts are `fixed` and 0 are `open`; the remaining 5 have no upstream patched release and were individually dismissed as `tolerable_risk` (four orjson alerts: 1 critical, 2 high, 1 medium; one Pillow alert: medium), with a note recording local loopback/trusted inputs, owner PolarisRen and review date 2027-01-15. **Dismissed is not fixed**: do not write "zero vulnerabilities" or "all fixed", and do not ignore whole packages. Before the review date, track patched releases of `orjson > 3.13.0` and `Pillow > 13.0.0` and rerun regression checks.
- [ ] **Wording and automated checks.** Run `python scripts/check_report_terms.py --root . docs/PROMOTION.md docs/PROMOTION.en.md docs/images/README.md` and expect 0 findings. Check every local Markdown link resolves; search drafts and image metadata for host paths, usernames, internal records, keys or licence content; keep “警告 (warning)” and “安全警报 (alert)” distinct.
- [ ] **No exaggeration.** Do not present fake/mock runs, community draft cards, offline estimates, adjacent CFD references or demo animations as validation-grade results. Whenever force coefficients or the lift plateau appear, keep the single-mesh, single-time-step caveat, the continuity residual above `1e-5` and the "not validation-grade" statement next to them.

## 8. Suggested publishing order (release day)

1. Confirm the Release, green `main` CI and working documentation links. If the README still needs a social-preview or Release link, merge a small PR first and rerun the link checks.
2. Upload/update the preview under GitHub repository Settings → Social preview (the existing card has an outdated slogan; regenerate/replace it or prefer the GIF), then open the Release page and verify its banner and links.
3. Publish the Release/repository update and short posts first (Chinese community/WeChat moments, English X/LinkedIn/Reddit) with the limits caption. Then publish the Chinese long post on Zhihu/WeChat/CSDN and the English long post on Show HN/Reddit, adapting title length and image uploads per platform.
4. In comments or issues, restate the limits before quoting numbers. Record real questions and feedback during the first week and update this kit when needed, but never remove the existing limits.
