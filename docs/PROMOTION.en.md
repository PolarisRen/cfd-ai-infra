# Promotion kit and post drafts / 推广素材清单与发布文案草稿

[English](PROMOTION.en.md) | [简体中文](PROMOTION.md) · [README](../README.en.md)

This page is a working checklist for maintainers and contributors who want to
share CFDAutoPipe. It is not a claim that the project is validated, production
ready or a replacement for engineering judgement. Everything quoted here can be
checked in this repository; the drafts below keep the same limits as the README
and the figure index.

## 1. Assets to link (all in this repository)

| Asset | What it shows | Link |
|---|---|---|
| `docs/images/cylinder_re100_evidence.gif` | Real Re = 100 cylinder run: force history → primary two-cycle window → limits card. 1280 x 840, 3 frames, 203,899 bytes | [GIF](images/cylinder_re100_evidence.gif) |
| `docs/images/workbench_public_ui_qa.gif` | Public read-only workbench UI: hover-help formulas in light theme, limitations help in dark theme. QA sample data, not solver results. 1280 x 1024, 2 frames, 277,389 bytes | [GIF](images/workbench_public_ui_qa.gif) |
| `docs/images/cylinder_re100_force_history.png` | Original force-history figure (unmodified copy of the recorded run plot) | [PNG](images/cylinder_re100_force_history.png) |
| `docs/images/cylinder_re100_primary_window.png` | Original primary two-cycle window figure | [PNG](images/cylinder_re100_primary_window.png) |
| `docs/images/cylinder_re100_residual_history.png` | Original residual figure showing continuity above the 1e-5 criterion | [PNG](images/cylinder_re100_residual_history.png) |
| `docs/tutorials/quickstart_offline_workflow.md` | 10-minute offline walkthrough: install → detect → dry-run → library validation → approval record → runtime estimate → batch planning → reading the results | [Tutorial](tutorials/quickstart_offline_workflow.en.md) |
| `docs/tutorials/quickstart_offline_workflow.md` | Chinese version of the walkthrough | [教程](tutorials/quickstart_offline_workflow.md) |
| `docs/images/README.md` | Provenance, SHA-256 values, frame-by-frame GIF notes and all limits | [Figure index](images/README.md) |
| `README.md` / `README.md` | Project overview, 30-second demo, capabilities and boundaries | [English](../README.en.md) / [简体中文](../README.md) |

Attribution for reused figures and GIFs: *CFDAutoPipe contributors (maintainer:
PolarisRen)*, CC-BY-4.0. Code is GPL-3.0-or-later. If you crop or re-edit an
asset, say so and keep the same limits text next to it.

## 2. Claims: safe wording and wording to avoid

| Safe wording (supported by this repository) | Avoid |
|---|---|
| "deterministic local workflow, planning, approval and evidence toolkit" | "fully automatic CFD", "AI replaces the CFD engineer", "one-click validated simulation" |
| "real recorded run; preliminary, single-mesh, not validation-grade" | "validated", "converged", "grid-independent", "matches experiment" |
| "the continuity residual never fell below 1e-5; the record is `not_converged`" | quoting the force coefficients without that caveat |
| "offline planning and read-only inspection; heavy work is gated" | "runs Fluent without approval" or implying the demo started a solver |
| "approval record is integrity-bound and caller-declared" | "digital signature", "certified consent", "SSO login" |
| "runtime estimate is an uncalibrated historical analogue; returns `insufficient_data` without enough records" | "predicts runtime", "guaranteed ETA", "predicts convergence" |
| "public read-only workbench UI adapter; QA screenshots show sample data" | presenting UI fixture values as CFD results |

## 3. Short post (English, about 80 words)

> CFDAutoPipe is a deterministic local CFD workflow toolkit: validate a YAML,
> preview the plan, write an approval record, estimate runtime from real local
> records, and plan batches offline — before any solver runs. A new 10-minute
> quickstart walks through all of it on a clean checkout and then reads a real
> Re = 100 cylinder run, including why its continuity residual makes it
> preliminary evidence, not validation-grade. The tutorial never starts Fluent.

Link: repository URL and [quickstart](tutorials/quickstart_offline_workflow.en.md);
attach [cylinder_re100_evidence.gif](images/cylinder_re100_evidence.gif).

## 4. Short post (简体中文, 约 150 字)

> CFDAutoPipe 是一个确定性的本地 CFD 工作流工具包：先校验 YAML、预览方案、
> 写审批记录、用真实本地记录做耗时估算、离线规划批量，再决定是否运行求解器。
> 新写的 10 分钟离线快速上手在干净检出上走完全过程，并带读者看一次真实
> Re=100 圆柱运行：包括为什么连续性残差决定了它只是初步证据，而不是验证级
> 结果。教程全程不启动 Fluent。

链接：仓库地址与[离线快速上手](tutorials/quickstart_offline_workflow.md)；
配图用 [cylinder_re100_evidence.gif](images/cylinder_re100_evidence.gif)。

## 5. Long post outline (English)

1. **Hook.** CFD automation often skips the part that matters: knowing what was
   approved, what actually ran, and what the result is allowed to claim.
2. **What it is.** A deterministic local core with several entry points: Python
   library, CLI, MCP server (read-only by default, heavy tools gated), a local
   workbench, and an optional read-only workbench UI adapter. The core does not
   embed an LLM or chat service.
3. **What you can do in 10 minutes without ANSYS.**
   - install with one command;
   - read-only `detect` (lists installed ANSYS launchers; starts nothing);
   - `dry-run examples/pipe_flow.yaml` (validation, preflight warnings, planned
     stages, journal preview; no Fluent process);
   - validate the community problem/recipe library offline: 6 problems, 8
     recipes, templates OK, 0 cards claiming verification;
   - `approve-run`: an integrity-bound record tied to YAML bytes, effective
     config, case, output directory and budget (caller-declared identity, not a
     signature);
   - `estimate-runtime`: descriptive statistics from real local timing records,
     or `insufficient_data` instead of an invented ETA;
   - `batch-run MANIFEST --out batch.json`: offline validation with immutable
     SHA-256-bound records; execution requires explicit approval and a licensed
     ANSYS installation.
4. **The real Re = 100 demo, with its limits.** Two-dimensional laminar cylinder
   flow on one mesh (~125,356 triangles, no prism layers), one time step,
   0.05–90 s with a restart at 30 s (1,800 samples). Primary window
   75.352–87.303 s, 239 samples: mean C_D 1.36891, lift RMS 0.23516, lift half
   peak-to-peak 0.33304, St 0.16736. The continuity residual never fell below
   the 1e-5 criterion (final 7.8362e-4; `not_converged`); the lift plateau and
   slowly drifting mean drag do not change that. Preliminary evidence only —
   not validation-grade and not design input.
5. **Who it is for.** CFD engineers, researchers and tool builders who want
   reviewable plans, explicit approvals and traceable evidence around existing
   Fluent workflows.
6. **Try it / read more.** Links to the quickstart, figure index and
   architecture; note that a licensed local ANSYS installation and explicit
   approval are required for real meshing or solving.

## 6. Long post outline (简体中文)

1. **引子。** CFD 自动化最容易被跳过的部分：批准了什么、实际跑了什么、结果
   允许被用来声称什么。
2. **这是什么。** 确定性的本地核心，多个入口：Python 库、CLI、MCP server
   （默认只读，重工具必须显式批准）、本地工作台，以及可选的只读工作台 UI 适配器；
   核心不内嵌 LLM 或聊天服务。
3. **不装 ANSYS 的 10 分钟能做什么。**
   - 一键安装；
   - 只读 `detect`（列出已安装的 ANSYS 启动器，不启动任何进程）；
   - `dry-run examples/pipe_flow.yaml`（配置校验、预检警告、计划阶段、
     journal 预览，不启动 Fluent）；
   - 离线校验社区问题/配方库：6 个问题、8 个配方、模板通过，0 张卡声称已验证；
   - `approve-run`：绑定 YAML 字节、有效配置、案例、输出目录与预算的完整性
     记录（调用方声明身份，不是签名）；
   - `estimate-runtime`：只从真实本地计时记录给出描述统计，样本不足时返回
     `insufficient_data`，不编造 ETA；
   - `batch-run MANIFEST --out batch.json`：离线预检并写出带 SHA-256 的不可变
     批次记录；执行需显式批准与本机已授权的 ANSYS。
4. **真实 Re=100 演示与边界。** 二维层流圆柱、单网格（约 125,356 个三角形，
   无边界层棱柱层）、单时间步；0.05–90 s，30 s 处重启，1,800 个样本。
   主统计窗 75.352–87.303 s、239 个样本：平均 C_D 1.36891、升力 RMS 0.23516、
   升力半峰峰值 0.33304、St 0.16736。连续性残差从未低于 1e-5（末值
   7.8362e-4，记录 `not_converged`）；升力平台和缓慢上漂的平均阻力都不能
   改变这一点。它只是初步证据，不是验证级，也不能作为设计输入。
5. **适合谁。** 希望在现有 Fluent 工作流外加上可审阅方案、显式审批与可追溯
   证据的 CFD 工程师、研究者和工具开发者。
6. **开始与延伸阅读。** 链接到快速上手、图源与限制、架构说明；并说明真实
   网格/求解需要本机已授权的 ANSYS 与用户显式批准。

## 7. Publishing checklist

- Keep the limits sentence next to any figure or number (single mesh, single time
  step, continuity residual above 1e-5, not validation-grade).
- Use the repository URL currently listed in
  [CONTRIBUTING.en.md](../CONTRIBUTING.en.md); update drafts if the release URL moves.
- Do not upload solver output, private CAD/mesh files, raw logs, host paths or
  credentials; the public figures index deliberately omits them.
- Use "警告 (warning)" in Chinese copy, not older wording; the public UI
  adapter and new documentation follow that term.
- Credit the figures and GIFs with the attribution above and indicate any edits.
