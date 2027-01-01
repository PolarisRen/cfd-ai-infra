> **归档说明（2027-01-01）**：本文件是 v1.7.7 时的根 README 完整原文（含全部版本/哈希/审计历史与旧测试记录），为文档入口重构移到 `docs/releases/`；正文与历史事实未改，只把相对链接更正到新位置。当前入口见 [根 README](../../README.md)、[当前能力与边界](../current_capabilities_and_limits.md) 与 [状态索引](../status/README.md)。
>
> **宣传口径历史提示**：原文中的“证据与验证平台”等旧口号属于当时宣传口径，现已过时；当前定位是“证据记录与工作流平台”，且当前没有验证级结果、2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。

# CFDAutoPipe

[简体中文](../../README.md) | [English](../../README.en.md)

**CFDAutoPipe 是一个确定性的本地 CFD 工作流、证据与验证平台：配置校验、方案规划、审批记录、运行记录、结构化结果、报告导出、社区问题/配方库，以及本地 WebUI/工作台入口。**

CFDAutoPipe 把数值工作流尽量显式化：先校验输入、生成可审阅的方案；重计算只在用户明确批准后执行；记录实际发生了什么；再导出可追溯的结果。外部助手可以通过 MCP 接口协调工作流，而核心本身不内嵌 LLM 或聊天服务。

## 30 秒了解

![真实 Re=100 圆柱绕流运行记录动图：力历史、主双周期窗与限制说明](../images/cylinder_re100_evidence.gif)

*真实运行记录（二维层流圆柱，Re=100；单网格、单时间步）。动图只在两张未改动的结果图之间切换并加一帧限制说明，不是新的仿真。来源、哈希与完整注意事项见 [docs/images/README.md](../images/README.md)。*

该记录算到 `t = 90 s`，但连续性残差始终没有低于 `1e-5` 判据（末值 `7.8362e-4`；记录状态 `not_converged`，质量状态为警告）。它是**初步证据，不是验证级结果**——请结合这一点阅读[力时程图](../images/cylinder_re100_force_history.png)、[主双周期窗图](../images/cylinder_re100_primary_window.png)和[残差历史图](../images/cylinder_re100_residual_history.png)。两张曲线图是真实运行记录的原始图，限制说明卡复述了已公开的注意事项（单网格、单时间步、无网格/时间步/计算域无关性研究）。

| 30 秒能做什么 | 从这里开始 |
|---|---|
| **安装 / 快速开始** | Windows 双击 `install.cmd`，或运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`；macOS/Linux 运行 `bash install.sh`。详见 [INSTALL.md](../../INSTALL.md)（[English](../../INSTALL.en.md)）。 |
| **走一遍离线流程** | [离线快速上手教程](../tutorials/quickstart_offline_workflow.md)（[English](../tutorials/quickstart_offline_workflow.en.md)）：安装、`detect`、`dry-run`、知识库校验、审批记录、耗时估算、离线批量规划，以及如何阅读 Re=100 结果。所有命令在干净检出上即可运行，**全程不会启动 Fluent**。 |
| **核对证据与边界** | [图源、统计量、哈希与限制](../images/README.md)——包括为什么这次单网格运行不是验证级结果。 |
| **看看只读界面** | [公开工作台 UI 动图](../images/workbench_public_ui_qa.gif)——带公式排版的悬停帮助、限制说明与深色主题（浏览器 QA 示例数据，不是求解器结果）。另见[教程索引](../tutorials/README.md)与[公开 UI README](../../integrations/dsh/cfd-workbench-public/README.md)（独立的 `中文 / English` 切换与只读脱敏边界）。 |
| **更新或规划 STAR-CCM+** | [安全更新指南](../UPDATING.md)（[English](../UPDATING.en.md)）与 [STAR-CCM+ 2306 离线适配计划](../STARCCM_2306_ADAPTER_PLAN.md)（[English](../STARCCM_2306_ADAPTER_PLAN.en.md)）。 |
| **体验 STAR-CCM+ 内置球体算例** | [球体配置示例](../../examples/starccm_sphere_3d.yaml)（`solver: starccm`，固定 6,964 单元粗网格，仅工程路径体验、非验证级；需用户明确批准和本机许可）。 |
| **了解 V&V 方法学、只读读回与 v1.7 新功能** | [CFD V&V 方法学参考资料](../CFD_VV_METHODOLOGY.md)、[只读案例信息读回 MVP](../只读案例信息读回_MVP.md)、[默认场切片](../默认场切片_FieldSlices.md) 与 [STAR-CCM+ 通用驱动](../STARCCM_Generic_Driver.md)。 |
| **查看 2027-01-01 项目与研究状态（非验证级）** | [公开项目状态说明](../project_status_20270101.md)（当前 v1.7.7；公开 `HEAD/main=02fab3c`；最新发布 tag `v1.7.6` 对象 `601cbdf`（指向提交 `b2418b1`）；历史 tag `v1.7.5` 对象 `8864500`（指向 `39eecc5`）、`v1.7.4=4398591`、`v1.7.3=68ab52a`；2027-01-01 18:39:30 公开测试记录与 8/10/44 知识库边界）、[GCI 方法与当前状态](../gci_method_celik2008.md)、[NACA 0012 R3 final status](../naca0012_r3_status.md)、[2D VOF pilot status](../vof_pilot_status.md) 与 [STAR URANS pilot status](../star_urans_pilot_status.md)。R3 未形成正式 GCI；VOF 2027-01-01 500 步修复顶部回风相但 CDx 仍升、自由面越过探针，仍非验证级；STAR URANS 40 s 无周期脱落但仍为非对称近似定常解、非统计平稳；v1.7.5 为 VOF 终态场显示补丁（不新增多相求解实现或验证级声明）；v1.7.6 新增只读研究资产目录与报告 EV 引用；v1.7.7 让旧版 report 也默认带 verified-EV 引用附录，不改验证边界，公开知识库计数仍为 8/10/44；公开 v1.7.7 仅做隔离/离线测试，未做真实 DSH 复验。 |
| **v1.7.6–v1.7.7: research assets and evidence citations** | [Research assets and evidence citations](../research_assets_and_evidence_citations.md) (public-safe): read-only `GET /api/research` catalog and UI research/historical distinctions, verified-EV report citations with source-verified/hash-checked rules and explicit no-match behaviour (including the earlier report path in v1.7.7), single-source 110-module parity, and non-validation boundaries. |

> **想转发这个演示？** 图片与 GIF 采用 CC-BY-4.0（署名：*CFDAutoPipe contributors，维护者 PolarisRen*），请连同限制说明一起转发。[推广素材包](../PROMOTION.md)（[English](../PROMOTION.en.md)）提供素材链接、短帖/长帖草稿与安全措辞。

## 项目形态：CFDAutoPipe 是什么（以及不是什么）

CFDAutoPipe 是一个**有多个入口的平台/工具包**，不是某个宿主的单一插件：

- **Python 库**（`cfdautopipe/`）：确定性核心。
- **CLI**（`python -m cfdautopipe ...`）：脚本化、批量规划/执行、审批、离线校验与报告。
- **MCP server**（`cfdautopipe-mcp`）：面向 AI 助手的集成入口；默认只读，重计算需经检查确认。
- **本地 WebUI/工作台**（`webui/`）：查看进度/证据/知识/产物，并通过 CLI 子进程在明确操作下运行；状态来自文件/事件/API。
- **只读工作台 API/UI**（`cfdautopipe/workbench_api.py`；`integrations/` 下的可选宿主适配器）：查看进度、证据、知识和产物，不启动求解器；除用户亲自确认关注指标的唯一受控写入外保持只读。
- **可选宿主适配器**（`integrations/...`）：例如 `integrations/dsh/cfd-workbench-public/` 只是 DSH 宿主的 UI 适配器，不是项目全部，也不定义核心架构。

它不是聊天机器人，不是单一 WebUI，也不是只给 DSH 用的插件。核心不内嵌 LLM 或聊天服务；外部助手通过 MCP/CLI/API 使用平台。

分层边界、依赖方向、执行/审批/证据链和扩展规则见 [ARCHITECTURE.md](../../ARCHITECTURE.md)。

## 包含什么

- **确定性执行辅助**：配置校验、规划、网格/求解器适配、运行快照、结构化结果和报告导出。
- **计算设置预设**（`cfdautopipe/presets.py`、`presets/`、`examples/cylinder2d_re100_preset.yaml`）：通过 YAML 顶层 `extends` 做“基础数值基线 → 场景模板 → 算例覆盖”的递归合并；支持 `null` 删除继承键、严格字段校验、来源追踪与 resolved 配置/基线哈希（`load_preset_sim`、`resolve_preset_file`、`write_resolved_config`）。内置 `common_numerics`、`incomp_laminar_transient`、`comp_rans_steady` 三层预设。
- **受管运行生命周期**（`cfdautopipe/run_lifecycle.py`）：自定义脚本/PyFluent runner 可复用统一的项目 run 目录、`run.json`/结果记录、自动注册到结果库、项目任务进度（阶段/心跳/残差与力样本/日志尾部）与只读工作台视图；`wrap_runner` 可包装既有 runner，`run_approval` 审批仍由调用方在运行前完成。
- **瞬态迭代防错**（`cfdautopipe/transient_guard.py` 与 `tools.iterate`）：瞬态会话必须用 `time_steps=N` 调用 `dual_time_iterate(N, n)` 才能推进物理时间；误把 `iterate(n)` 当时间推进会在预检阶段失败并提示，显式 `intent="inner_only"` 会带警告记录；稳态路径保持 `iterate(n)`。提供读取/记录求解器时钟与迭代守卫快照。
- **只读案例信息读回**（`cfdautopipe/case_inspect.py`、CLI `inspect-case`）：只读解析 Fluent `.cas.h5/.msh.h5/.dat.h5`、STAR-CCM+ `.sim`、项目 run 目录、STL/STEP/SpaceClaim `.scdocx`、Gmsh ASCII v2 `.msh` 等，输出统一 `cfdautopipe.case_inspection.v1` JSON（缺失字段为 `null` + 原因），读取前后校验哈希，绝不保存/初始化/迭代；`--app` 为显式可选的 live 只读重开，默认静态模式无需许可。见 [docs/只读案例信息读回_MVP.md](../只读案例信息读回_MVP.md)。
- **离线网格规模预算**（`cfdautopipe/mesh_budget.py`）：按雷诺数/物性/几何/边界层参数给出离线单元量与内存/运行时数量级初估，返回假设、缺失项与限制，不启动网格生成或求解器。
- **安全批量运行**（`cfdautopipe/batch_run.py`）：不可变 batch record（计划/YAML/网格/输入 SHA-256、预算与审批要求）与可变 state 分离；默认仅离线规划/预检，执行需显式批准（`approve=True` + `approved_by` 或绑定记录的审批文件）；严格单并发、执行/恢复前哈希校验、不覆盖已有产物、支持每案/总墙钟预算与失败隔离。
- **逐次运行同意记录**（`cfdautopipe/run_approval.py`、`approve-run`）：绑定 YAML 字节、规范化有效配置、案例名、输出目录与预算的完整性记录；`approved_by` 是调用方声明身份，不是 SSO/证书/密码学签名，也不会替用户创造同意。
- **离线耗时估算**（`cfdautopipe/runtime_estimate.py`、`estimate-runtime`）：只从本地真实运行记录读取显式计时字段，返回描述统计；样本不足时返回 `insufficient_data` 而不编造 ETA。结果明确标为未标定的历史同类运行参考，不是排期承诺或收敛预测。
- **Route-A PyAnsys 规划适配器**（`cfdautopipe/route_a_pyansys.py`、`scripts/route_a_pyansys_poc.py`）：只构造 JSON 计划并标记 `executable=False`，不启动 SpaceClaim/Discovery/Prime/Fluent/MPI，不签出许可；可选探测已安装的 PyAnsys 包，模块导入不强制依赖。
- **只读工作台 API/UI**：用于查看运行记录与证据，包括 `integrations/dsh/cfd-workbench-public/` 下的可选 DSH 工作台 UI 适配器（悬停帮助、公式解释、运行进度、知识/预检和实时流场观察）。
- **强制逐次运行同意（v1.7.0）**：CLI `run`/`demo`、服务层、MCP `run_case`、批量执行与 WebUI 真实运行默认失败关闭；未提供有效逐次批准（`approve=True` + `approved_by` 或绑定 YAML/配置/预算的 `approval_file`）时返回 `approval_required` / `approval_rejected` 或 `approval_record_failed`，不启动求解、不写运行日志/结果、不登记运行。WebUI 运行前弹出确认对话框，展示工况/求解器/预算摘要，确认后才生成本次审批文件并交给子进程；`dry-run` / 只读规划与离线 demo 无需批准，STAR-CCM+ 入口保留自身“先展示计划/预检、用户确认后再批准”的门禁。
- **默认终态速度/压力场切片（v1.7.0）**：`cfdautopipe/field_slices.py` 与 `results.field_slices` 缺省开启（`enabled: false` 可关闭）；2D 采样 1 个 XY 全场面，3D 采样 3 个过域中心的正交中面，默认导出 `velocity-magnitude` 与 `pressure` 的真实终态 PNG/JSON，并进入运行摘要、进度投影与只读 `/api/jobs/<id>`。采样失败显式写 `unavailable`/`partial` 与原因，不伪造 PNG 或场值；旧任务/未接入路径显示 `not_sampled`；STAR-CCM+ 已有 `.sim` 可显式只读回填，新 generic/sphere 运行在终态后自动只读导出（v1.7.2+；关闭/readback-only/导出失败给出显式 `not_sampled` 或 `unavailable` 原因，不伪造占位图，v1.7.4 帮助文案已更新）。详见 [默认场切片文档](../默认场切片_FieldSlices.md)。
- **关注指标由用户亲自确认（v1.7.0）**：注册表扩展为 22 项（新增 `lift_to_drag`、`reattachment_length_ratio`、`max_mach`、`shock_position_xc` 等）；公开工作台默认将未配置状态标为“系统占位指标（尚未由用户确认）”，面板从 `GET /api/job_focus/options` 读取选项、初始不预选、用户自行勾选 1–4 项并点击确认后才 `POST /api/job_focus` 原子写入本机 `job_focus.json`。该接口是唯一受控写入：仅限 `127.0.0.1` 本机、严格 JSON 白名单字段、允许来源与 CSRF 校验，其余运行/写入/其他 POST 不提供。
- **STAR-CCM+ 通用驱动第一阶段（v1.7.0）**：`cfdautopipe/starccm_generic.py` + 配置驱动的 `StarCCMGenericMacro.java` / `StarCCMGenericReadbackMacro.java` 支持配置化几何/边界/网格/物理子集（球体、自建薄片圆柱示例），并复用运行审批、生命周期与读回校验；`examples/starccm_generic_sphere.yaml`、`examples/starccm_generic_cylinder.yaml` 可离线 `dry-run` / `plan`。仅覆盖已实测的受限子集，不支持任意物理/几何，属工程路径 smoke（未收敛、非验证级）；真实运行仍需本机 STAR-CCM+ 2306、许可证环境与用户批准；旧 `starccm_sphere` 路径保持不变。详见 [STAR-CCM+ 通用驱动文档](../STARCCM_Generic_Driver.md)。
- **公开只读工作台 UI 更新**：每个只读标签页增加“这页是做什么的 / 我现在能做什么 / 先看哪几处 / 哪些结果还不能直接用”的普通人速览；技术细节与 FAQ 默认折叠（原生 `<details>`），关键提示与限制保持展开可见；新增 Fluent / STAR-CCM+ 分类筛选、三段式任务标题（物理问题-项目-具体）、STAR-CCM+ 残差键监控、默认每页 50 条、默认速度/压力场切片与关注指标确认面板。界面除“关注指标确认”外只读，不包含内部 ARL 页面/数据。
- **v1.7.1 工作台窄容器与交互修复**：公开 UI 按真实容器宽度（`ResizeObserver`）自适应，而非只看浏览器窗口：<1280px 将右侧帮助栏收起为顶栏“帮助 / ?”抽屉（固定定位、可滚动、遮罩、Escape/关闭，保留 Tab 与 Alt 左右锁定），<1500px 详情单列，避免真实 DSH 非最大化时曲线被压成约 91px 宽；修复后的公开变体哈希见 `integrations/dsh/cfd-workbench-public/` 文档/测试。关注指标面板全宽、无内部小滚动框、显示友好名称/单位/说明（不显示原始 metric id）、确认栏粘性可见；初始不预选、最多 4 项、取消/Escape 不写入。新人速览默认折叠为一行摘要、启动条紧凑，首屏可见 Bull/RAE 任务卡；进入详情回到顶部并返回时恢复列表滚动；顶栏“刷新全部”同步全局状态、任务列表与当前详情；`order=updated` 同秒按 `finished_at` 降序；中文目标优先并可“查看原文”；空态/错误使用友好文案、不暴露内部码；STAR-CCM+ 残差 `k`、`epsilon` 独立成曲线/图例，不再混入 `other`。
- **v1.7.1 旧任务默认场切片回填与终态后投影**：新增只读模块 `cfdautopipe/field_slices_backfill.py`（`source=final_export_backfill`、`source_stage=final_result`、`realtime=false`、`live_step=false`），仅从已完成旧 run 的终态导出 CSV 生成默认 2D `xy_plane` 的 PNG/有界 JSON/审计 manifest，并原子追加一条 `field_slices` 进度事件；不启动求解、不改旧结果/CSV/旧事件字节、不触碰关注指标 ledger。`job_progress.project_job_detail` 允许 `job_finished` 后追加的切片事件只更新最新指标而不改终态 `status/outcome/finished_at`；API 只暴露白名单相对文件名/哈希/计数/派生说明，不暴露绝对路径或完整网格。PNG 标题标记 `[final export backfill]`，并修正色标右侧留白避免科学计数法被裁切。旧长驻 API 进程需重启一次加载新投影逻辑。详见 [默认场切片文档](../默认场切片_FieldSlices.md)。
- **v1.7.1 关注指标定义与文献口径**：新增公开安全文档 [docs/focus_metrics_definitions.md](../focus_metrics_definitions.md)，统一 `reattachment_length_ratio`（RL/h）、`lift_to_drag`（L/D）、`max_mach`、`shock_position_xc` 与常用残差/力系数的定义、公式、单位、来源和限制，并在 `cfdautopipe/job_focus.py` 的中英文 `note_zh`/`note_en` 同步。RL/h 区分本实现 τ_w 剪切零点与 Bull (2013) DOI 10.25560/11050 §4.6.2.1 的 0.01h 速度零点；Celik et al. (2008) 的 2.2% 仅为该文二维后台阶示例、明确不含建模误差且非通用阈值；Spalart & Allmaras (1994) 的 RAE2822 Case 6/10 讨论仅作模型/稳态局限背景。RAE2822 参考 Cp 是第三方二次再分发风洞数据，并非本仓库一手实验；本文不新增验证级结论、知识库证据或原始文献/数据文件。
- **v1.7.2 STAR-CCM+ 终态真实场切片与自动导出**：新增 `cfdautopipe/starccm_field_slices.py`、只读宏 `starccm_assets/field_slices/macros/StarCCMFieldSlicesMacro.java` 与 `tests/test_starccm_field_slices.py`（10 项）：可只读重开已有 solved `.sim`，用 `PartManager.createPlaneSection()` + `XyzInternalTable` 导出真实 `Velocity Magnitude`/`Pressure`，复用 `field_slices` 渲染 PNG/有界 JSON 并原子追加 `field_slices` 事件（`source=starccm_final_export_backfill`、`source_stage=final_result`、`driver=starccm`、`realtime=false`、`live_step=false`）；不求解、不保存 `.sim`、不改旧结果，超时/缺 manifest/源变化/不安全路径 fail-closed。`starccm_generic.py` 与 `starccm_sphere.py` 在 `run.succeed()` 后自动调用 `auto_backfill_after_run`（默认使用 `results.field_slices`，`enabled:false` 或 `CFDAUTOPIPE_STARCCM_AUTO_FIELD_SLICES=0` 不导出；失败只追加 `unavailable` marker + `STARCCM_FIELD_SLICES_AUTO_FAILED` warning，不改变 run 成功；readback-only 不导出）。旧 run 可用 `python -m cfdautopipe.starccm_field_slices backfill` 回填。公开仓库不包含真实 `.sim`/CSV/PNG/运行 ID 或本机 STAR 安装路径；真实导出/自动接线仍需本机 STAR-CCM+ 2306 与许可证，仅为工程 smoke 级终态场概览，不构成收敛或验证级结论。详见 [默认场切片文档](../默认场切片_FieldSlices.md) §5.4。
- **v1.7.2 旧 Fluent 切片回填血缘**：`field_slices_backfill.py` 的可选 `run_artifacts` 允许为已完成旧 Fluent run（含 NACA 0012 等旧算例）记录 `case/data/result/run_summary` 等运行产物的只读血缘（相对名/角色/字节/SHA-256，`used_for_derivation=false`），明确数值只来自最终导出 CSV，不解析 case/data、不改旧 run；API 经 `job_progress._clean_slice_provenance` 白名单化，只暴露相对名/哈希/字节，不暴露绝对路径或完整网格（合成测试 `test_field_slices_backfill.py` 覆盖）。
- **GCI 离线计算工具与文献口径（2026-12-27）**：新增 `cfdautopipe/gci.py` 与合成测试 `tests/test_gci.py`（5 项），按 Celik et al. (2008) DOI 10.1115/1.2960953 实现代表网格尺度、三网格表观阶/固定点迭代、Richardson 外推、GCI 与安全系数规则；对零变化、振荡、非渐近/非法输入 fail-loud，输出明确仅离散误差、不含建模/实验误差。公开安全说明见 [GCI 计算方法与当前状态](../gci_method_celik2008.md)。已补一次 **Bull 2013 2D BFS 真实三网格研究**（9,571/32,568/56,978 quads，RL/h=7.0727/6.2989/6.2185，p=3.0685、Fs=3、GCI_fine≈2.854%，但三套均未严格收敛、粗网格 QoI 不稳、观测阶偏离名义二阶，**仍非验证级/GCI通过**），摘要见 [Bull 三网格 GCI 研究](../gci_bull2013_three_grid_study.md)。Celik 的 2.2% 仅是该文二维后台阶示例、不含建模误差且不是通用阈值。不新增知识库证据或验证声明。
- **v1.7.2 低层求解原语强制审批**：`service/solve.py` 的 `run_fluent_plan`、`run_fluent_real` 直接调用也必须传入与当前配置绑定的有效 `approval` 记录或 `approval_file`；缺失/伪造/越权/重放失败均返回结构化 `approval_required`/`approval_rejected`，在创建输出目录、启动求解器、写进度/快照前零副作用。`service.execute` 在内部锁内签发仅本次调用有效的内部令牌传给原语，调用结束立即撤销；公开 fake-backend 路径保留，MCP/CLI 审批门不变。测试覆盖 `test_run_approval.py`（12 项）、`test_a3_step_stream.py`、`test_solve_gate.py`、`test_run_snapshot.py`、`test_residual_source.py`、`test_transient_driver.py`、`test_viscous_wiring.py`、`test_field_slices.py`、`test_field_watch_live.py`、`test_generic_run_progress.py` 等公开适配。
- **v1.7.2 AFTER-02 文案与帮助抽屉可访问性**：公开 UI 在任务目标/摘要中把内部测试术语 `smoke`/`smoke test` 规范显示为“短跑检查 / short-run check”（原文仍可“查看原文”，不覆盖/隐藏原始字段）；移动端帮助抽屉打开时初始焦点落在帮助标题 `H2`/“about”导览内容而非关闭按钮，`aria-labelledby` 关联标题与面板，Tab 可到真实关闭/返回按钮，Escape 关闭并恢复“帮助 / ?”按钮焦点；关注面板全宽/友好选项元数据/粘性确认及帮助抽屉/详情/刷新行为由 `tests/test_ui_feedback.py`（4 项；v1.7.3 场景扩展至 27 个无头 Edge 检查）覆盖。
- **v1.7.3 业务新鲜度排序（V172-01）**：默认/`order=updated` 的任务排序改为 **active/running（`pending_approval`/`queued`/`running`）优先且按 `updated_at` 降序**；终态 `completed`/`completed_with_warnings`/`failed`/`cancelled` **主按真实 `finished_at` 降序**，缺失 `finished_at` 才回退 `updated_at`，`started_at` 为稳定二级，同值保持原序。回填只刷新 `updated_at`/provenance 不再把旧任务顶到首页；`workbench_api._job_order_key` 与公开 `client.js` 的 `sortJobsForDisplay` 一致；排序下拉显示“最近结束” / “Recently finished”（option value 仍为 `updated` 以兼容 URL/旧状态）。
- **v1.7.3 帮助抽屉 about 守卫（V172-02）**：打开窄容器帮助抽屉时 `toggleHelpDrawer` 无条件 `setHelpRef({id:'about'})`，不再受先前 hover/focus 残留的 `helpRef` 影响；打开瞬间约 90 ms/首帧过渡期内忽略同一次过渡触发的 `focusin`/`pointerover`（不把标题/焦点覆盖成关闭按钮等真实语义），过渡后正常悬停/焦点可切回具体词条；Alt 锁定、关闭/Escape 与焦点恢复保持。`test_ui_feedback.py` 扩展为 27 个无头 Edge 检查（保留先 hover 其他元素再打开帮助仍 about、过渡事件不覆盖、后续悬停生效、Tab/焦点恢复等回归）。
- **v1.7.3 STAR 近零法向标签（V172-03）**：公开 `fieldSlicePlaneLabel` 对切面位置绝对值 `< 1e-9` 显示为 `0`（保留 `m` 等单位，如 `法向 Z=0 m`），避免 STAR 浮点舍入法向坐标显示为 `e-17`/`-0.0000` 等噪声；真实小坐标如 `0.0001`、`0.001` 及 API 原始数据/完整网格不变。`test_ui_feedback.py` 节点断言覆盖零/近零/小坐标，`test_field_focus_ui.py` 增加合成近零切面渲染断言。
- **离线工程辅助**：边界层第一层网格高度估算、能力探测、工作流指南和 field-watch 辅助。
- **MCP 集成入口**：外部助手默认调用只读工具，重计算前必须请求用户明确批准。
- **社区问题与配方库**（`knowledge/problems/`、`knowledge/recipes/`）：带 JSON Schema、贡献模板、GitHub Issue 表单和离线校验器。种子卡目前是草案/提案，请以每张卡的状态和说明为准。示例几何 STL 二进制文件不随仓库分发，只包含它们的程序化生成问题与配方卡。
- **知识库当前种子**：**8 张问题卡 / 10 张配方卡**（均为 `draft` / `proposed` / `diagnostic_only`；0 `reviewed`、0 `verified`），共 **44 条已核验证据 ID**；新增二维 NACA 0012 高 Re RANS 基准与诊断流程、三维薄展向圆柱网格质量与 Poly-Hexcore Watertight 经验卡（仅内部网格试作，非验证级）。
- **CFD 分析助手 Skill**（[integrations/cfd-skill/SKILL.md](../../integrations/cfd-skill/SKILL.md)）：先问清对象与目的、用白话说明限制，**关注指标必须由用户选择**（助手不得代选或未经确认写入）；重计算前必须得到用户明确确认；内置 STAR-CCM+ 球体用户入口的说明与边界。
- **文档规范化与模板**（`cfdautopipe/case_documents.py`、`templates/documents/`）：只读分类、安全命名、元数据抽取和清单校验；不会启动 Office、浏览器或求解器。
- **只读批量进度**（`cfdautopipe/batch_progress.py`、`/api/batches`、MCP `get_batch_progress`）：只投影已有批量记录/状态，不包含本机路径、错误消息或审批身份，也不会启动、恢复或批准批量运行。
- **安全更新器**（`update.ps1` / `update.cmd` / `update.sh`、`scripts/update_cfdautopipe.py`）：读取已发布版本，仅在用户确认后更新干净的克隆；见 [docs/UPDATING.md](../UPDATING.md)。
- **STAR-CCM+ 2306 适配与内置球体入口**：离线适配器（`cfdautopipe/starccm_adapter.py`、`starccm_macro.py`、`starccm_output.py`，`starccm-probe`）提供只读检测、dry-run 计划与显式 fake 后端；P2 离线部分提供 Java macro 仅预览生成器与离线日志解析器。新增的 **内置球体外流用户入口**（`cfdautopipe/starccm_sphere.py`、`examples/starccm_sphere_3d.yaml`、`cfdautopipe/starccm_assets/`，`solver: starccm`）提供固定 1.5×0.8×0.8 m 流道减 r=0.1 m 球的 3D 稳态 SST k-ω 6,964-cell 粗网格流程：未批准时返回 `approval_required` + 计划/预检且不启动任何进程；经用户明确批准后通过 `run_lifecycle` 记录运行与实时进度并读回 `.sim` 报告与残差/力历史。它是固定模板的**工程路径 smoke/体验，不是验证级 CFD**，不支持任意几何/SUBOFF/PMM。使用真实 STAR-CCM+ 前需本机已安装并设置 `CFDAUTOPIPE_STARCCM_HOME`（或 `STARCCM_HOME`）与许可环境变量；本仓库不内置任何机器路径。见 [docs/STARCCM_2306_ADAPTER_PLAN.md](../STARCCM_2306_ADAPTER_PLAN.md)。
- **报告中的可选饱和统计**（`cfdautopipe/report_saturation.py`）：仅转录已有的瞬态饱和统计/证据，缺失值保留为 `NOT_RUN`，不重算统计量，也不认定验证级通过。
- **网格画法 skill**（[skills/mesh_generation/SKILL.md](../../skills/mesh_generation/SKILL.md)，[English](../../skills/mesh_generation/SKILL.en.md)）：外流/内流流体域选择、曲率捕捉、边界层、BOI 与质量门；配合 [网格专家规则](../网格专家规则.md)、`mesh_advisor`/`prime_mesh` 使用。
- **离线测试与小示例**：不需要运行中的 Fluent 会话即可执行。

- **v1.7.4 P0 fail-closed 物理校验**：`cfdautopipe/validation.py` 的 `_iter_fluid` 对未实现的 `fluid.radiation=True` 或 `fluid.radiation_model != none` 发出 ERROR `fluid.radiation`；对 `fluid.multiphase` 非 `none`/空串发出 ERROR `fluid.multiphase`；对 `fluid.acoustics_fwh=True` 发出 ERROR `fluid.acoustics_fwh`。保留数据驱动 enum 规则警告与 `radiation_none` 等原有提示；VOF/Eulerian、辐射、FWH 尚未在 Fluent 执行链实现，校验不再把它们当无害注记，未实现物理无法通过校验或静默执行。
- **v1.7.4 STAR 旧版球体预检 fail-closed**：`starccm_sphere.preflight` 在 energy 检查后新增拒绝 `fluid.multiphase != none`、`fluid.gravity_enabled=True`、`fluid.radiation=True` 或 `radiation_model != none`、`fluid.acoustics_fwh=True`（中文错误信息；模板固定单相稳态 SST）。`run_case` 在预检失败时返回 `preflight_failed`、`heavy_started=false`，不注册运行、不启动求解器；公开版保留 `_KNOWN_INSTALLS=()` 与离线 fake launcher/许可环境测试适配，不带私有安装路径。
- **v1.7.4 STAR 场切片帮助文案**：公开 `client.js` 更新 `fieldSlicesNotSampled`/`fieldSlicesStarNotWired` 及 STAR 场切片帮助正文（中英文），去掉“STAR 尚未接入/not wired yet”旧说法；说明旧任务需显式回填、新运行在终态后只读导出、不是求解期实时，无记录时不显示占位图；本次仅文案更新，逻辑不变。
- **v1.7.4 文档/发布治理记录**：新增公开安全 [公开项目状态说明](../project_status_20270101.md) 并在 README 链接，记录 v1.7.4 发布版本、历史发布 tag `v1.7.3=68ab52a`、基线 `main=a44ba88`、证据/产品范围边界、公开测试时点与 8/10/44 知识库计数；不包含私有路径、真实 run ID、内部知识库计数或验证级声明。`tests/test_validation_rewrite.py`（9 项）与 `tests/test_starccm_user_path.py`（10 项）新增未实现物理 fail-closed 回归；公开客户端 `node --check` 通过。

- **v1.7.5 VOF 水相体积分数变量支持**：`cfdautopipe/field_watch.py` 的 `WATCH_VARIABLES` 新增 `water-volume-fraction`（`unit=""`、`kind="direct"`、Fluent 字段 `["phase-2-vof"]`），`WATCH_VARIABLE_ALIASES` 新增 `vof`、`water-vof`、`phase-2-vof`、`volume-fraction-water`、`water-volume-fraction` → `water-volume-fraction`；`field_slices.normalize_slice_config`/配置字段与 field-watch 探针均可使用这些别名。它用于孤立 VOF 研究 run 的终态只读导出/回填，**不加入默认单相切片变量集**，也不代表产品求解器实现多相/VOF；公开 `validation.py` 仍拒绝多相计算配置。
- **v1.7.5 2D 默认场切片内面识别修复**：`cfdautopipe/field_slices.py` 的 2D 默认 interior 表面匹配由 `startswith("interior")` 改为 `"interior" in name`（忽略大小写，仍排除生成面前缀），可识别 Fluent 2D/VOF 实际表面名 `default_interior-*`（如内部验证中的 `default_interior-9`）；其它采样、分箱、单位与默认变量逻辑未改。
- **v1.7.5 VOF 终态场图复验与公开边界**：私有工作台真机复验（记录与图不随公开仓库分发）中，两条既有孤立 VOF 研究 job 经终态只读导出后，工作台已可显示真实水相分数 α（`water-volume-fraction`，无量纲）/速度幅值/压力 PNG；其它旧 job 仍可显式回填，缺记录、导出失败或未采样的 job 继续保持 `not_sampled`/显式不可用原因，不显示占位图。公开客户端/测试只使用合成 VOF 变量与表面名夹具，不纳入真实 VOF 扫描、轨迹、图、run ID、旧案例或私有计数；公开证明以本次公开全量测试为准。
- **v1.7.5 测试**：`tests/test_field_slices.py` 新增 `test_vof_water_volume_fraction_variable_aliases`（覆盖 `normalize_slice_config`、`normalize_watch_config` 与 `WATCH_VARIABLES` 字段 `phase-2-vof`），共 16 项通过；`tests/test_field_watch_live.py` 10 项通过。公开知识库仍为 **8 问题 / 10 配方 / 44 证据 ID**。

- **v1.7.6 方案 B：只读研究资产目录**：新增 `GET /api/research`（只读、不启动计算、不写文件、不递归扫描目录、不接受路径查询参数）；私有内置目录覆盖 Bull/RAE/NACA/STAR/VOF/URANS，等级仅 `not_validated`/`diagnostic_only`/`not_signoff_gci`，不存在 `validation_passed`；私有叠加配置（不随公开仓库分发）可加入真实 VOF job IDs/相对报告资产，且**不进入公开仓库**；公开内置目录只提供公开安全摘要。工作台验证归档页顶新增“研究/验证资产”卡片（非绿色等级徽章、限制说明、场切片覆盖、可用时的本机 job 链接、报告索引），旧 ANSR A 保留在下方“历史验证档案”；知识检索/知识地图页区分当前 KB 实时计数与历史快照 v0.1.3（14 来源/104 EV/6 问题/8 配方，旧图不重生成）；产物与环境页新增只读研究资产索引。五页签/首屏/帮助/关注指标保持，公开客户端同步。详见 [研究资产与证据引用说明](../research_assets_and_evidence_citations.md)；公开 `tests/test_research_catalog.py` 5 项、公开 workbench UI 无头 Edge 场景 82 checks。
- **v1.7.6 报告 EV 引用（默认开启）**：新增 `cfdautopipe/report_evidence.py`，只读 catalog 与 `knowledge/evidence/*.yaml`；仅 source 与 item 均为 `verified` 时可用，source 文件 SHA-256 校验/缺失 fail-closed，排除 draft/未注册条目；采用保守、确定性的概念规则（GCI→Celik、壁面/RL→Bull、VOF→Zhong、V&V→Celik scope 等），默认最多 10 条、上限 12 条、单 source 最多 4 条；输出 EV ID、citation_short、year、DOI、locator、quote（≤600）、caveats、topics、support，无绝对路径；无匹配时显式说明、不补造。集成 ReportContext、Markdown、DOCX、report_service 与 CLI `report-export`（默认开启，`--no-evidence` 可关闭、`--kb-dir` 可注入只读 KB 目录）；公开默认无私有目录时返回 unavailable/no_match。EV 是来源证据，**不改 verdict、不升级验证级**；v1.7.6 阶段旧版 `cfdautopipe.report` 不变（v1.7.7 起旧版 report 也默认带附录）。v1.7.6 阶段公开 `tests/test_report_evidence.py` 5 项（v1.7.7 扩为 7 项）；报告相关测试原记录为公开 86 pass+4 skip、私有 91 pass。
- **v1.7.6 公私单主源**：私有首个源码基线 commit `b69d2ed`；当前公开与私有 `cfdautopipe/**/*.py` **110/110 文件字节一致**；公开独有 4 个 fake/testing 模块（`solver_backend.py`、`testing/{__init__,fake_fluent,fake_mesher}.py`）与 10 个 scenarios 已复制入私有；共享 184 个测试中 173 个字节一致，11 个保留公开脱敏/私有真实数据差异（未强行统一）。v1.7.6 已发布：tag `v1.7.6` 对象 `601cbdf`（指向提交 `b2418b1`）；当前公开 `HEAD/main=02fab3c`（tag 后 3 个 docs-only 提交）；v1.7.7 为当前版本（发布提交由 tag 记录；不写未发生 hash）。公开知识库仍为 **8 问题 / 10 配方 / 44 证据 ID**，公开研究边界不变；公开 v1.7.7 仅做隔离/离线测试，未做真实 DSH 复验。

- **v1.7.7 旧版 report 也默认带 verified-EV 引用附录**：旧版 `cfdautopipe.report` 与 `python -m cfdautopipe report` 在 Markdown / DOCX 报告中默认追加 verified-EV 引用附录（`build_report`/`build_docx`/`write_report` 新增 keyword `include_evidence=True, kb_dir=None`；旧版 CLI `report` 提供 `--no-evidence` 与 `--kb-dir`）；复用 `cfdautopipe/report_evidence.py` 的双 `verified`、source 文件 hash/缺失 fail-closed、保守概念规则与确定性排序；旧 `report_hook` 的自动路径调用 `write_report` 时也默认带附录。无匹配仍显式 no_match/unavailable，不补造；EV 仍是来源证据，不改 report verdict、不升级验证级。公开与私有 `cfdautopipe/**/*.py` 当前保持 **110/110 文件字节一致**。公开 `tests/test_report_evidence.py` 扩为 **7 项**（覆盖旧版 MD/DOCX/CLI、verified-only、脱敏、no-match；v1.7.6 为 5 项）。
- **v1.7.7 当前基线与记录**：v1.7.7 未改变 `/api/research`、VOF 终态图、研究/验证资产卡与旧 ANSR 分区代码；公开 v1.7.7 未做真实 DSH 复验，公开证明以隔离/离线测试为准。公开当前 v1.7.7 离线全量记录：**188 收集 / 187 通过 / 1 显式跳过（real-solver 层未选）/ 0 fail / 0 timeout / 86.6 s**（2027-01-01 18:39:30，`output/test_run.json`）。公开知识库仍为 **8 问题 / 10 配方 / 44 证据 ID**；无验证级、无正式/签收级 GCI。

## 当前状态（2027-01-01）

- **当前公开 v1.7.7 离线回归**：共收集 **188 项**，**187 通过、1 项显式跳过（`test_real_solver_contract.py`，未选择 real-solver 层）、0 失败、0 超时**（2027-01-01 18:39:30，86.6 s；结果记录在 `output/test_run.json`，被 Git 忽略）；本版 `tests/test_report_evidence.py` 扩为 **7 项**（旧版 MD/DOCX/CLI、verified-only、脱敏、no-match；v1.7.6 为 5 项），公开只读 workbench UI 场景 **82 checks passed、0 failures**。公开 v1.7.7 仅做隔离/离线测试，未做真实 DSH 复验。未提供浏览器运行时/可选依赖时会显式跳过对应浏览器/可选依赖测试，静态与 Node 语义测试仍运行。测试与规划/审批/耗时估算辅助不会启动真实 Fluent/Ansys 求解；STAR-CCM+ 通用驱动/球体入口/场切片测试使用临时占位 launcher/许可环境变量与 fake session/readback/fake export，不启动真实求解器。
- **上一版 v1.7.6 历史记录** 当前公开 v1.7.6 离线回归：共收集 **188 项**，**187 通过、1 项显式跳过（`test_real_solver_contract.py`，未选择 real-solver 层）、0 失败、0 超时**（2027-01-01 17:45:00，82.4 s；结果记录在 `output/test_run.json`，被 Git 忽略）；本版新增 `tests/test_research_catalog.py`（5 项）与 `tests/test_report_evidence.py`（5 项），公开只读 workbench UI 的隔离无头 Edge 场景 **82 checks passed、0 failures**。上一版 v1.7.5 阶段记录（186 收集/185 通过/1 跳过/100.1 s、75 checks）保留为历史时点。未提供浏览器运行时/可选依赖时会显式跳过对应浏览器/可选依赖测试，静态与 Node 语义测试仍运行。测试与规划/审批/耗时估算辅助不会启动真实 Fluent/Ansys 求解；STAR-CCM+ 通用驱动/球体入口/场切片测试使用临时占位 launcher/许可环境变量与 fake session/readback/fake export，不启动真实求解器。
- **上一版 v1.7.5 历史记录** 本公开 **v1.7.5** 离线回归：共收集 **186 项**，**185 通过、1 项显式跳过（未选择 real-solver 层）、0 失败、0 超时**（2027-01-01 15:44:01，100.1 s；结果记录在 `output/test_run.json`，被 Git 忽略）；公开只读 UI 的隔离无头 Edge 场景在提供本机 React 运行时后 **75 checks passed、0 failures**、5 张截图；工作台场切片/关注确认（20 checks）、关注指标总览（16 checks）、UI 反馈/AFTER-02/V172 场景（27 checks / 7 截图）也通过。未提供浏览器运行时/可选依赖时会显式跳过对应浏览器/可选依赖测试，静态与 Node 语义测试仍运行。测试与规划/审批/耗时估算辅助不会启动真实 Fluent/Ansys 求解；STAR-CCM+ 通用驱动/球体入口/场切片测试使用临时占位 launcher/许可环境变量与 fake session/readback/fake export，不启动真实求解器。
- **研究状态（2026-12-29 / 2027-01-01，非产品功能/非验证级）**：公开项目基线/测试时点与边界见 [公开项目状态说明](../project_status_20270101.md)（当前 v1.7.7；公开 `HEAD/main=02fab3c`；最新发布 tag `v1.7.6` 对象 `601cbdf`（指向提交 `b2418b1`）；历史 tag `v1.7.5` 对象 `8864500`（指向 `39eecc5`）、`v1.7.4=4398591`、`v1.7.3=68ab52a`；2027-01-01 18:39:30 公开记录 188 收集/187 通过/1 显式跳过/86.6 s；公开知识库仍 8 问题/10 配方/44 EV，不含私有知识库计数或私密内容；方案 B 与报告 EV 的公开安全说明见 [研究资产与证据引用说明](../research_assets_and_evidence_citations.md)）。NACA 0012 R3（medium/fine strict；coarse 始终未 strict，最终累计 11,500 步、continuity 窗口 max 7.56e-5 > 1e-5；**未形成正式三网格 GCI、不签收、非渐近**；R2 仍准确但 R3 未成功）。2D VOF 矩形柱：`pilot_long_001` 250 步/0.25 s 为历史基线；**2027-01-01 `pilot_long_002` 500 步/0.5 s** 修复顶部回风相（活动相 `phase-2`/water 设 `Backflow Volume Fraction` alpha=0 并读回；top zone 9 仅启动段 50 次、production 0）并用 50 步 cosine ramp 消除 warmup_1 千级 Fx 脉冲（Fx=−6.255 N/m），但 ramp hump（warmup_26 Fx 35.72 N/m、warmup_25 Fy 480.73 N/m）、outlet 6 启动期 backflow、湍流限幅 1,715 次仍在；production CDx 4.0698±0.6364、末 50 步 5.1540±0.1003 仍升，fs_above α→0.99821 自由面越过 y=0.505，**非统计收敛/非验证级**，不能报时均 CD/CL_rms/St 或误差<7%；两次 VOF pilot 均为普通运行记录，不是验证归档。STAR URANS 40 s（从 12 s 续跑至 2,000 步/40 s、dt=0.02 s、coarse 4,824 cells、2000/2000 步残差≤1e-5、读回 35/35）未见周期脱落/极限环，仍为远离零横向力的非对称近似定常解并有极小系统漂移，**非统计平稳/非验证级/不签收**，单网格单 dt、未进产品。详见 [GCI 方法与当前状态](../gci_method_celik2008.md)、[NACA 0012 R3 final status](../naca0012_r3_status.md)、[2D VOF pilot status](../vof_pilot_status.md)、[STAR URANS pilot status](../star_urans_pilot_status.md)。公开版本为当前 **v1.7.7**（旧版 report 也默认带 verified-EV 引用附录）；公开全量测试数字见上，公开知识库计数仍为 8/10/44（不变）；v1.7.5 为 VOF 终态场显示补丁，v1.7.6 为研究资产目录/报告 EV 与单主源发布，v1.7.7 不改变研究/验证边界。
- V&V 方法学参考资料见 [docs/CFD_VV_METHODOLOGY.md](../CFD_VV_METHODOLOGY.md)（仅公开阅读笔记与 DOI/链接，不含 PDF 原件，也不构成 CFDAutoPipe 已验证的声明）。
- 安全更新流程见 [docs/UPDATING.md](../UPDATING.md)，STAR-CCM+ 2306 离线适配计划见 [docs/STARCCM_2306_ADAPTER_PLAN.md](../STARCCM_2306_ADAPTER_PLAN.md)。

## 重要边界

- 真实网格划分或求解需要本机已授权安装的 ANSYS，并且必须得到用户明确批准。本仓库不再分发 ANSYS 软件、许可证文件或商业求解器输出。
- 离线估算、相邻 CFD 参考和社区卡片都不是实验验证。请始终阅读结果中的收敛性、不确定性和适用性说明；未经验证的贡献不得标记为 `verified`。
- 不要把涉密、私有、个人或第三方受版权保护的材料上传到 Issue、Pull Request 或仓库。详见 [CONTRIBUTING.md](../../CONTRIBUTING.md) 和 [SECURITY.md](../../SECURITY.md)。
- 项目仍在积极开发中；在正式版本发布前接口可能变化。

## 运行结果示例（真实运行；非验证级）

以下图片是已有真实运行记录所生成图表的原图副本（仅重命名）；来源、哈希、
残差历史图与离线横荡诊断图见 [docs/images/README.md](../images/README.md)。
它们用于展示工作流保留的证据，不是验证级结果，也不能证明网格无关或通过验收。

![二维圆柱 Re=100 升力与阻力系数时程，阴影为主双周期统计窗](../images/cylinder_re100_force_history.png)

*单网格二维圆柱 Re=100 层流算例的升力/阻力时程（0.05–90.0 s）。阴影主统计窗
为 75.352–87.303 s：升力幅值趋于准周期平台，而平均阻力仍在缓慢上漂。*

![主双周期窗内放大的升力与阻力样本](../images/cylinder_re100_primary_window.png)

*主双周期窗（239 个样本）：平均阻力系数 1.36891、升力 RMS 0.23516、升力
半峰峰值 0.33304。*

单独的残差历史图显示：单套无边界层棱柱层网格上，重启段连续性残差始终高于
1e-5 判据（末值 7.8362e-4，记录为 `not_converged`）。图片索引另含一张离线
横荡诊断图；它只做离线后处理诊断，不是独立验证，N 通道仍未闭合。

## 界面：公开只读工作台（QA 示例数据）

以下截图来自公开工作台（`integrations/dsh/cfd-workbench-public/`）的隔离无头 Edge 浏览器 QA。画面中的任务、批次、网格、数值与进度均为**测试夹具示例数据，不是求解器结果**；该界面只读为主，唯一受控写入是用户亲自确认关注指标，不启动或控制求解，支持中英文切换，并在悬停帮助中给出公式与限制说明。图源、尺寸与 SHA-256 见 [docs/images/README.md](../images/README.md)。

![公开只读工作台 UI 动图：悬停帮助公式与深色主题（QA 示例数据）](../images/workbench_public_ui_qa.gif)

*公开工作台 UI 动图：悬停帮助、公式排版与深色主题（QA 示例数据，非求解结果）。*

![公开只读工作台运行进度总览：五个只读标签页与悬停帮助](../images/public_workbench_overview.png)

*运行进度总览（QA 示例）：五个只读标签页、只读状态提示与悬停帮助面板。*

![公开只读工作台的 CD/CL 公式排版与结果面板帮助](../images/public_workbench_help.png)

*结果详情与悬停公式帮助（QA 示例，非求解结果）。*

![公开只读工作台在 390 px 移动端宽度下的批量进度与帮助面板](../images/public_workbench_batch_progress.png)

*390 px 移动端宽度下的只读批量进度与帮助面板（QA 示例）。*

## 环境要求

- Python 3.10 或更高版本（主要测试平台为 Windows）。
- 核心依赖：PyYAML、NumPy、NiceGUI（见 `pyproject.toml`）。
- 可选 extras：`.[ansys]`、`.[prime]`、`.[mechanical]`、`.[mcp]`、`.[report]`、`.[viz]`、`.[dev]`（仅 pytest/ruff 等开发工具，不含 ANSYS 包）。ANSYS 相关包需要单独授权的本机安装，不随仓库分发。
- 文档元数据抽取可选使用 `python-docx`、`pypdf` 或 `PyPDF2`（如果已安装）；缺少这些包时会优雅降级。
- `route_a_pyansys.py` 仅在显式请求时探测可选的 `ansys-geometry-core` / `ansys-meshing-prime`；不随仓库分发，离线测试不要求安装。
- 公开 UI 插件是其宿主运行时使用的浏览器模块，不需要额外构建步骤或 JavaScript 包。其隔离浏览器 QA 使用本机 Node.js、Microsoft Edge 和 React 运行时（不随源码树分发）。
- **依赖版本说明（截至 2026-12-22）**：PyFluent 最新版本是 `ansys-fluent-core` **0.45.1**，要求 Python ≥3.12。本项目当前锁定 **0.42.1**（已针对 Fluent 2025 R1 验证）；在当前 Python 3.11 环境下，可安装的最高版本是 **0.43.1**。PyWorkbench（`ansys-workbench-core`）最新为 **0.15.0**（要求 Python ≥3.12），目前不是本项目的运行依赖。升级前应单独做兼容性回归。

## 快速开始

### 一键安装（推荐）

Windows：双击 `install.cmd`，或在仓库根目录的 PowerShell 中运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

macOS/Linux：

```bash
bash install.sh
```

安装脚本会在项目内创建 `.venv`（若已有可用环境则复用）、升级 pip、以可编辑
模式安装 CFDAutoPipe（默认附带推荐 extras `mcp,report,viz`），随后运行
`cfdautopipe --version` 与离线知识库校验。选项：`-CoreOnly`（仅核心：`-e .`）、
`-WithAnsys`（追加 `ansys,prime` extras，需本机已授权安装 ANSYS）、`-All`
（全部 extras，含 `mechanical`）、`-DryRun`（只打印命令）、`-NoUpgradePip`；
macOS/Linux 对应 `--core-only`、`--with-ansys`、`--all`、`--dry-run`、
`--no-upgrade-pip`。脚本不会启动 Fluent/ANSYS、配置许可、批准运行，也不会安装
可选的 DSH 宿主适配器。前置条件与排错见 [INSTALL.md](../../INSTALL.md)
（[English](../../INSTALL.en.md)）。

### 手动安装（备选）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

### 开始使用

```powershell
# 只读环境探测与 dry-run 方案
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml

# 离线校验社区问题/配方库
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# 生成单次运行审批记录并查看离线耗时估算
.\.venv\Scripts\python.exe -m cfdautopipe approve-run case.yaml --approved-by NAME --out approval.json
.\.venv\Scripts\python.exe -m cfdautopipe estimate-runtime --yaml case.yaml --json

# 离线规划批量运行（真实执行需显式批准与授权求解环境）
.\.venv\Scripts\python.exe -m cfdautopipe batch-run STUDY_BUNDLE --out batch.json

# 打印 Route-A PyAnsys dry-run 计划（不启动服务、不签出许可）
.\.venv\Scripts\python.exe scripts\route_a_pyansys_poc.py --dry-run --pretty

# 可选：审阅方案并明确批准后，才运行算例
.\.venv\Scripts\python.exe -m cfdautopipe run examples/pipe_flow.yaml
```

MCP 服务器入口为 `cfdautopipe-mcp`（先安装 `mcp` extra）。`examples/pipe_flow.yaml` 需要用户自行提供 CAD 文件；详见示例注释和包内配置参考。

### 无 ANSYS 开发（显式 fake 后端）

在没有 ANSYS 的机器上做缺陷修复、UI/CLI/MCP 调试与 CI，可只安装核心依赖与 `dev` extra（`pip install -e ".[dev]"`），并显式选择确定性的 fake 后端：

```powershell
python -m cfdautopipe run case.yaml --backend mock   # 或 --backend fake
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"              # WebUI/MCP 子进程同样适用
python scripts/dev_env.py --print                     # 集中设置 .tmp/ 隔离开发路径
python scripts/dev_env.py --webui                     # 以 fake 后端启动工作台
python scripts/dev_env.py --run-yaml case.yaml --auto-mesh
python -u scripts/run_all_tests.py --jobs 4           # unit + fake-integration 层
```

`auto` 永远不会解析到 fake；无 ANSYS 时仍返回 `need_install`。模拟运行在快照、结果、报告、运行历史、工作台与任务进度中统一标记 `simulated` / `backend=fake`，并默认写入 `.tmp/` 隔离路径。fake 只验证编排与数据契约，不保证物理数值精度。完整指南（场景矩阵、覆盖范围、真实 Fluent 发版冒烟清单与 CI 分层）见 [docs/开发环境_无ANSYS.md](../开发环境_无ANSYS.md)。

## 仓库结构

| 路径 | 用途 |
|---|---|
| `cfdautopipe/` | 核心库、适配器、校验、快照、报告、文档辅助与 MCP 接口 |
| `presets/` | 可复用计算设置预设（`common_numerics` / `incomp_laminar_transient` / `comp_rans_steady`） |
| `cfdautopipe/starccm_assets/` | STAR-CCM+ 内置球体模板所需的小型 STL 与固定 Java 宏 |
| `webui/` | 只读工作台 UI 与 API |
| `integrations/dsh/cfd-workbench-public/` | 公开只读工作台 UI 插件变体 |
| `integrations/cfd-skill/` | CFD 分析助手 Skill（用户选择关注指标、明确确认后重计算） |
| `examples/` | 小示例配置（示例 STL 几何二进制文件不随仓库分发） |
| `cases/`、`templates/` | 通用算例索引/Schema，以及项目、问题、配方和文档模板 |
| `knowledge/problems/`、`knowledge/recipes/` | 社区问题与配方卡、Schema 和目录 |
| `docs/` | 公开技术参考、贡献与上传指南 |
| `tests/` | 离线单元与集成测试（本地求解器夹具不随仓库分发） |
| `scripts/` | 精选工具和离线校验脚本 |
| `.github/` | Issue/PR 模板，以及已启用的离线校验工作流 |

## 开发检查

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

离线测试运行器会并发执行随仓库提供的 `tests/test_*.py`，并在 `output/` 下写出机器可读记录（该目录被 Git 忽略）。测试文件用 `# layer: unit|fake-integration|real-solver` 声明层级，默认只运行 `unit + fake-integration`；脚本可用退出码 77 显式记录跳过（缺少可选依赖或真实求解器包）。部分测试是需显式开启的慢测，或需要可选依赖/本地求解器夹具；前置条件不满足时会跳过。本仓库没有测试会在未显式选择的情况下启动求解器。详见 [docs/开发环境_无ANSYS.md](../开发环境_无ANSYS.md)。

## 安全

不要提交真实的 API key、token、cookie、私钥、个人绝对路径、主机名或私有运行日志。漏洞请按 [SECURITY.md](../../SECURITY.md) 中的方式私下报告。

## 许可证

Copyright (C) 2026 PolarisRen。

**代码与脚本**是自由软件：你可以依据 **GNU General Public License**（由 Free Software Foundation 发布，版本 3，或你选择的任何更高版本）的条款重新分发和/或修改它（SPDX：`GPL-3.0-or-later`）。它按“现状”提供，不附带任何担保；也不保证 MERCHANTABILITY 或 FITNESS FOR A PARTICULAR PURPOSE。完整许可证正文见 [LICENSE](../../LICENSE)。

**社区问题/配方卡、文档以及报告/论文模板**采用 **Creative Commons Attribution 4.0 International License**（SPDX：`CC-BY-4.0`），除非文件或卡片针对第三方材料另有说明。署名：*CFDAutoPipe contributors（维护者：PolarisRen）*。详见 [CONTENT_LICENSE.md](../../CONTENT_LICENSE.md)。代码许可证与内容许可证相互独立。第三方文献证据保留其原始权利；第三方依赖遵循各自的许可证（见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)）。ANSYS、Fluent 及相关名称是 Ansys, Inc. 或其子公司的商标；本项目与 Ansys 没有关联，也不受其背书。
