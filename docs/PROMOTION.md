# 推广素材与发布文案：CFDAutoPipe v1.5.0

[简体中文](PROMOTION.md) | [English](PROMOTION.en.md) · [README](../README.md)


> **当前定位（2027-01-01，v1.7.7）：** 本页是 v1.5.0 的**历史推广素材与样稿**（保留供追溯，版本号、发布链接、CI 与测试数字属于当时）。原文中的“证据与验证平台/验证平台”等口号已过时，本次将样稿中的定位措辞替换为当前的**“证据记录与工作流平台”**；当前定位还明确：不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品，是 Fluent/STAR 的本地执行、逐次审批、证据与只读工作台层。**当前无验证级结果，2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。** 请勿把本页 v1.5.0 的版本/CI/测试记录当作当前状态；当前状态见 [README](../README.md)、[当前能力与边界](current_capabilities_and_limits.md)、[项目状态](project_status_20270101.md) 与 [CI 说明](../.github/workflows/README.md)。
> **用途与边界。** 本页是维护者与贡献者可直接使用的发布素材包，不是“项目已验证、可生产使用或可替代工程判断”的声明。下面的事实均可在这个仓库、图源说明与公开 Release 中核对。推广图与动图是派生素材，不是新的求解运行，也不是验证级证据。

## 1. 发布链接与统一口径

- **仓库**：<https://github.com/PolarisRen/cfd-ai-infra>
- **v1.5.0 Release**：<https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0>
- **10 分钟离线快速上手**：[简体中文](tutorials/quickstart_offline_workflow.md) · [English](tutorials/quickstart_offline_workflow.en.md)
- **图源、哈希与限制**：[docs/images/README.md](images/README.md)
- **一句话**：CFDAutoPipe 是一个确定性的本地 CFD 证据记录与工作流平台（Fluent/STAR 的本地执行、逐次审批、证据与只读工作台层）；Python API、CLI、MCP 与只读工作台 UI 适配器共用同一套显式工作流。核心不内嵌 LLM/AI 模型或聊天服务，不生成通用算例、不是求解器替代品；重计算需要用户显式批准。当前主工作台是 DSH 只读工作台，旧 NiceGUI 原型仅作历史/备用。

必须同时说明的身份与边界：

- 本项目**不是 Ansys 或 Siemens 的官方项目**，与两家公司没有隶属或背书关系；“证据记录与工作流平台”指组织、记录、保留审批/运行证据/报告/引用的工具，不代表“验证通过”；**当前无验证级结果，2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）**。
- 真实网格划分或求解仍需要本机已授权的 ANSYS 安装与用户明确批准。离线演示、fake/mock 后端与社区草案卡都不是真实求解结果。
- fake/mock 后端只能显式启用，`auto` 永远不选 fake；模拟结果统一标记 `simulated`。
- Re=100 圆柱算例是真实的初步记录：单网格、单时间步、连续性残差从未低于 `1e-5`（记录 `not_converged`），**不是验证级结果**，不能作为设计输入。

## 2. 素材清单（均在仓库内）

| 素材 | 内容与规格 | 链接 |
|---|---|---|
| `docs/images/social_preview.png` | **v1.5.0 社交预览图（历史素材）**：1280×640 RGB PNG。深色背景上使用真实 Re=100 力历史图，加标题、v1.5.0 徽标、历史副标题“确定性本地 CFD 证据记录与工作流平台”（旧口号，已过时；当前定位为“证据记录与工作流平台”）、三项特点及限制条。**图片尚未重生成；作为当前主视觉使用前需重生成/替换并附当前非验证级说明。派生素材，不是新数据或验证证据。** | [PNG](images/social_preview.png) |
| `docs/images/cylinder_re100_evidence.gif` | 真实 Re=100 运行动图：力历史 → 主双周期窗 → 限制说明卡。1280×840，3 帧，无限循环。 | [GIF](images/cylinder_re100_evidence.gif) |
| `docs/images/cylinder_re100_force_history.png` | 力历史原图（真实运行记录，未改动）。3214×1864。 | [PNG](images/cylinder_re100_force_history.png) |
| `docs/images/cylinder_re100_primary_window.png` | 主双周期窗原图。3154×1684。 | [PNG](images/cylinder_re100_primary_window.png) |
| `docs/images/cylinder_re100_residual_history.png` | 残差历史原图：连续性残差始终高于 `1e-5`。3184×1384。 | [PNG](images/cylinder_re100_residual_history.png) |
| `docs/images/workbench_public_ui_qa.gif` | 公开只读工作台 UI：浅色主题悬停公式帮助 → 深色主题限制说明。1280×1024，2 帧。**画面为浏览器测试示例数据，不是求解器结果。** | [GIF](images/workbench_public_ui_qa.gif) |
| `docs/tutorials/quickstart_offline_workflow.md` / `.en.md` | 10 分钟离线教程：一键安装 → `detect` → `dry-run` → 知识库校验 → 审批记录 → 耗时估算 → 离线批量规划 → 阅读 Re=100 结果与限制；全程不启动求解器。 | [教程](tutorials/quickstart_offline_workflow.md) · [EN](tutorials/quickstart_offline_workflow.en.md) |
| `docs/images/README.md` | 图源、统计量、SHA-256、逐帧说明与完整限制。 | [图源说明](images/README.md) |
| `README.md` / `README.en.md` | 中文默认项目说明与英文对应页；含 30 秒 Demo、安装、能力与边界。 | [中文](../README.md) · [English](../README.en.md) |
| `docs/UPDATING.md` / `docs/UPDATING.en.md` | 安全更新与维护者发布流程。 | [中文](UPDATING.md) · [EN](UPDATING.en.md) |

**社交预览图与动图的署名**：*CFDAutoPipe contributors（维护者：PolarisRen）*，CC-BY-4.0。代码与脚本为 GPL-3.0-or-later。二次编辑请注明修改并保留同样的限制说明。

**社交图及动图均为展示用派生素材。** `social_preview.png` 由已公开的真实力历史图缩放、加圆角与说明条合成，没有改动曲线、坐标轴、图例或数值，也没有新增仿真数据；分辨率降低后小字号标注以原图和 [图源说明](images/README.md) 为准。

## 3. 可直接发布的短帖

### 3.1 中文短帖（微博 / 朋友圈 / 群，约 150 字）

> CFDAutoPipe v1.5.0：确定性本地 CFD 证据记录与工作流平台。STAR-CCM+ 2306 离线部分新增 Java macro 仅预览生成器与离线日志解析器；公开只读工作台支持通用 Alt（左/右/AltGraph）锁定，更新器加强稳定版本回退与重试校验。仍不启动真实求解器；Re=100 仍非验证级。

发布时附：<https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> 与仓库链接；配图优先用 `docs/images/cylinder_re100_evidence.gif`（或在重生成后使用社交卡；旧 `docs/images/social_preview.png` 含已过时口号，需同时附当前定位/限制说明）。

### 3.2 英文 short post（X / LinkedIn / Reddit，约 80 words）

> CFDAutoPipe v1.5.0 is out: a deterministic local CFD evidence-recording and workflow toolkit. STAR-CCM+ 2306 adds P2 offline pieces: a Java-macro preview generator and an offline log parser. The public read-only workbench locks help with Alt (left/right/AltGraph), and the safe updater handles stable-tag fallback and verification retries. No real solver is started; the Re = 100 cylinder record remains preliminary, not validation-grade. Not affiliated with Ansys or Siemens.

Link: <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> · prefer `docs/images/cylinder_re100_evidence.gif` (or a regenerated social card; the existing `docs/images/social_preview.png` has an outdated slogan) with its limits caption.

## 4. 中文长帖（知乎 / 公众号 / CSDN）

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

## 5. English long post（Show HN / Reddit）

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

## 6. 表述边界：可以怎么说，不要怎么说

| 有仓库依据的说法 | 避免 |
|---|---|
| “确定性的本地 CFD 证据记录与工作流平台（Fluent/STAR 本地执行、审批、证据与只读工作台层）；不是官方 Ansys/Siemens 项目” | “验证平台/已验证平台”“Ansys/Siemens 官方项目”“Fluent 替代品”“通用算例生成器”“内置 AI/LLM 模型”“全自动 CFD”“AI 替代 CFD 工程师” |
| “真实运行记录；单网格、单时间步、初步证据、非验证级” | “已验证”“已收敛”“网格无关”“与实验一致”“可作为设计输入或验收依据” |
| “连续性残差从未低于 1e-5，记录为 `not_converged`” | 只引用力系数或升力平台而不带残差与单网格限制 |
| “显式启用的 fake/mock 后端；auto 永不选 fake，结果标记 simulated” | “免 ANSYS 也能得到真实求解结果”“fake 精度已校准”“auto 会自动改用 mock” |
| “只读批量进度：展示已有批次记录与状态” | “自动批量求解”“可自动恢复或批准批量” |
| “报告可选饱和统计：转录已有统计/证据，缺失为 NOT_RUN，不重算、不代替判断” | “报告自动证明周期饱和”“自动给出验证级结论” |
| “真实 Fluent 2025 R1 点探针小预算检查：单进程、2 个时间步、2 个探针、5 个变量、20 条真实采样值、0 错误；只覆盖采样与错误/进度投影” | “Fluent 全流程验证通过”“求解精度、收敛或网格无关性已验证”“适配所有 Fluent 版本” |
| “STAR-CCM+ 2306 离线适配：P1 只读 detect/dry-run/显式 fake；P2 仅离线 Java macro 预览与日志解析；真实 2306 执行/编译/API 校验/`.sim` 解析未实现” | “已支持 STAR-CCM+ 2306 求解”“可直接运行生成的 Java macro”“可解析 `.sim`”“可替代 STAR-CCM+ 正式流程” |
| “公开工作台帮助锁定：Alt（左右均可，含 AltGraph）；只读、不启动求解” | “只有一侧 Alt 可用”“锁定会执行或修改求解状态” |
| “审批记录绑定 YAML 字节、有效配置、案例、输出目录与预算；`approved_by` 是调用方声明身份” | “数字签名”“认证同意”“SSO 登录”“审计合规认证” |
| “耗时估算是未标定的历史同类运行参考；样本不足返回 `insufficient_data`” | “预测运行时间”“保证 ETA”“预测收敛” |
| “一键安装脚本创建/复用 `.venv` 并做离线校验；ANSYS 相关 extras 仅安装 Python 客户端” | “一键安装即送 ANSYS 或许可”“安装后自动启动 Fluent” |
| “公开只读工作台 UI 的浏览器测试截图是示例数据” | “截图里的数值是 CFD 结果” |
| “5 条残余依赖安全警报因上游尚无修复版而逐条 dismiss 为 `tolerable_risk`” | “零漏洞”“全部已修复”“dismiss 等于已修复” |

中文写作统一使用“警告（warning）”；安全事件或依赖安全警报使用“安全警报（alert）”，不要用同一个词指代两者。

## 7. 发布前检查清单

- [ ] **Release 已真正公开。** 核对 <https://github.com/PolarisRen/cfd-ai-infra/releases/tag/v1.5.0> 可访问，不是 draft 或 prerelease；标题、tag 与正文一致。若地址或 tag 变更，先改文案和本页链接再发。
- [ ] **README 与双语入口。** 确认 `README.md` 仍是中文默认、`README.en.md` 为英文对应，首屏语言切换、Demo 限制说明、`PROMOTION.md` / `PROMOTION.en.md` 链接均有效；英文对应文件继续使用 `.en.md` 命名。`docs/tutorials/README.md` 与中英教程的版本号、命令和本地链接与 v1.5.0 一致。
- [ ] **社交预览与配图。** 在 GitHub 仓库 Settings → Social preview 上传/更新预览图；现有 `docs/images/social_preview.png` 是 v1.5.0 旧素材、含已过时口号，使用前应重生成/替换，或优先用 `docs/images/cylinder_re100_evidence.gif`；保留“真实运行记录、单网格、单时间步、残差未达 1e-5、非验证级”的说明。不要把派生的社交图当作新的独立证据。
- [ ] **CI 与验证范围。** v1.5.0 当时的 CI/测试数字是历史记录，见 [版本归档](releases/README.md)；当前 `ci` 工作流在静态检查、离线 smoke 与问题库校验之外，还运行完整离线回归（unit + fake-integration，不安装 ANSYS、不跑真实 solver），实际 GitHub Actions 结果需 push 后在 Actions 页面确认（见 [.github/workflows/README.md](../.github/workflows/README.md)）。当前本地公开测试记录见 [项目状态](project_status_20270101.md) 与 [README](../README.md)；`real-solver-contract.yml` 仍是可选自托管真实求解器任务，无相应 runner/许可时不得宣称已运行。历史离线记录、真实 Fluent 点探针检查与真实求解复验不能混写为“全量真实求解已验证”。
- [ ] **安装路径可用。** `install.ps1 -DryRun`（Windows PowerShell）与 `bash install.sh -n` 只打印计划命令，不改文件；默认一键安装创建或复用 `.venv`，以可编辑模式安装默认 extras `mcp,report,viz`，随后运行版本检查与离线知识库校验。脚本不启动 Fluent/ANSYS、不配置许可证、不批准运行；`-WithAnsys` / `--with-ansys` 也只增加 Python 客户端包，本机仍需已授权的 ANSYS 安装。
- [ ] **许可证与署名。** 代码/脚本为 GPL-3.0-or-later；文档、图源、模板、问题/配方卡等为 CC-BY-4.0（第三方材料另有说明的除外）。转载图与 GIF 时署名 *CFDAutoPipe contributors（维护者：PolarisRen）*，注明是否修改并保留限制；不要使用 Ansys 或 Siemens 的标识暗示官方关系。
- [ ] **依赖安全警报如实记录。** 2026-12-23 核对仓库依赖安全警报：`requirements-lock.txt` 最小 pin 更新后，原 55 条中 50 条为 `fixed`、0 条 `open`；其余 5 条因上游尚无已发布修复版而逐条 `dismiss` 为 `tolerable_risk`（orjson 4 条：1 critical、2 high、1 medium；Pillow 1 条：medium），备注为本地回环/可信输入、负责人 PolarisRen、复查日期 2027-01-15。**dismiss 不等于修复**：不要写“零漏洞”或“全部已修复”，也不要整包忽略；复查日前跟踪 `orjson > 3.13.0`、`Pillow > 13.0.0` 的修复发布并回归。
- [ ] **措辞与自动检查。** 发布前运行 `python scripts/check_report_terms.py --root . docs/PROMOTION.md docs/PROMOTION.en.md docs/images/README.md`，应为 0 findings；检查本地 Markdown 链接全部存在；搜索文案与图片元数据中无本机路径、用户名、内部记录、密钥或许可证内容；不把“警告（warning）”与“安全警报（alert）”混写。
- [ ] **不夸大。** 发布文案不得把 fake/mock、社区草案卡、离线估算、相邻 CFD 参考或演示动图写成验证级结果；任何力系数或升力平台出现时，旁边必须保留单网格、单时间步、残差未达 `1e-5` 与“非验证级”的限制。

## 8. 建议发布顺序（发布当天）

1. 确认 Release、`main` CI 与文档链接已就绪；如 README 还需要加社交图预览或 Release 链接，先用小 PR 合并并重跑链接检查。
2. 在 GitHub 仓库 Settings → Social preview 上传/更新预览图（现有旧图口号已过时，需重生成/替换，或优先使用 GIF），打开 Release 页面核对横幅与链接。
3. 先发仓库动态/Release 与短帖（中文朋友圈/群、英文 X/LinkedIn/Reddit），附限制说明；随后在知乎/公众号/CSDN 发中文长帖，在 Show HN/Reddit 发英文长帖，按平台调整标题长度与图片上传方式。
4. 评论或 Issue 中引用结果时，先复述限制再给数字；一周内记录实际提问与反馈，必要时更新本页文案，但不要删除原有边界说明。
