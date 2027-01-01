# CFDAutoPipe

[简体中文](README.md) | [English](README.en.md)

**CFDAutoPipe 是一个确定性的本地 CFD 证据记录与工作流平台（工具包）：Fluent/STAR 的本地执行、逐次审批、证据与只读工作台层。** 它把只读分析、dry-run 规划、逐次审批、结果读回、可追溯报告和只读工作台放在一个确定性核心里，外部助手（当前为 DSH）经 MCP 接入。

它**不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品**，**不是**通用多物理场平台；面向已有本地 **Ansys Fluent** 或 **Siemens STAR-CCM+** 安装与商业许可的用户。**当前没有验证级结果**；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。

## 适合谁 / 不适合谁

| 适合 | 不适合 |
|---|---|
| 做单个 Fluent 或受限 STAR-CCM+ 算例，想把配置校验、审批、读回、结果与报告留痕的人 | 想替代 Fluent/STAR-CCM+ 求解器，或需要任意几何/网格/物理全自动流程的人 |
| 需要只读工作台、项目状态、研究资产索引与本地证据链的工程/研究用户 | 要通用多物理场（任意多相、燃烧、辐射、结构、电磁等）的平台用户 |
| 没有 ANSYS 也想调试 CLI/API/MCP、运行离线测试或 fake 后端的人 | 没有商业求解器许可却想直接跑真实案例的人 |
| 想查看已公开的知识卡、字段切片、报告和 GCI 工具边界的研究者 | 需要验证级、统计收敛签收或正式三网格 GCI 结论的人 |

## 5 分钟上手

### 1. 安装（不会启动求解器）

Windows 可在仓库根目录运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

macOS / Linux 使用 `bash install.sh`；前置条件、手动安装和排错见 [INSTALL.md](INSTALL.md)（[English](INSTALL.en.md)）。安装脚本只安装 Python 包与依赖并做离线检查，不启动 Fluent/STAR、不配置许可、不批准运行。

### 2. 离线走一遍（不需要 ANSYS）

```powershell
# 只读环境探测、dry-run 方案与知识库校验
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

`examples/pipe_flow.yaml` 需要你自己提供 CAD 文件；离线教程见 [quickstart_offline_workflow.md](docs/tutorials/quickstart_offline_workflow.md)（[English](docs/tutorials/quickstart_offline_workflow.en.md)）。

### 3. 当前主工作台与旧原型（无 ANSYS 时可先试旧原型）

当前主工作台是 **DSH 只读工作台**（宿主 + 公开只读 UI 适配器 `integrations/dsh/cfd-workbench-public/`）：五个页签，包含方案 B 研究/验证资产卡、当前 KB 与历史地图区分、历史 ANSR 分区和产物只读索引；不启动/控制求解，除用户亲自确认关注指标外只读。

`webui/` 是**旧 NiceGUI 工作台原型（`legacy`，保留作备用/功能对照，不是当前主工作台）**。无 ANSYS 时可在 fake 后端试跑它：

```powershell
.\.venv\Scripts\python.exe scripts\dev_env.py --webui
```

脚本用 fake 后端启动旧原型，按启动输出打开即可。旧原型的编辑/通过 CLI 子进程运行等历史能力按原代码与限制保留，不应把它当作当前 DSH 只读工作台的安全边界。fake 只验证编排与数据契约，不代表物理数值精度。详见 [无 ANSYS 开发](docs/开发环境_无ANSYS.md) 与[公开工作台 UI 说明](integrations/dsh/cfd-workbench-public/README.md)。

### 4. 真实求解

真实网格/求解需要本机已有授权的商业求解器，并且每次都先取得用户明确同意；审批要绑定到本次 YAML、有效配置、输出目录和预算（`approve-run` + `run --approval-file` 路径，或等价的显式批准）。本页不提供可直接启动求解的一行命令；请先读 [INSTALL.md](INSTALL.md)、示例 YAML 注释与对应驱动文档。

## 核心功能

- **确定性校验与规划**：配置/物理规则校验、dry-run、耗时估算、离线批量规划与只读案例信息读回；离线也能查询明确的能力/限制说明（MCP 15 个工具、4 个只读指南资源）。
- **逐次审批**：CLI、service、MCP、批量与 WebUI 的真实运行都要求审批记录；缺失、篡改、过期或不匹配时 fail-closed。审批是自述同意，不是身份认证。
- **Fluent / 受限 STAR-CCM+ 执行**：以单算例、单相路径为核心；Fluent 支持范围与 STAR-CCM+ 2306 受限子集明确列出支持/不支持项，不支持项会被拒绝，不会静默执行。
- **读回、结果与报告**：运行快照、结构化结果、只读案例信息读回；报告可导出 Markdown / DOCX，并带来源证据（EV）引用附录。
- **verified-EV 报告引用**：`cfdautopipe/report_evidence.py` 只读知识库；要求 source 与 item 双 `verified`，文件哈希/缺失 fail-closed；无匹配显式说明、不补造、不含绝对路径。当前 v1.7.7 起，新报告路径与旧版 `cfdautopipe.report` 路径都默认带附录，可用 `--no-evidence` / `include_evidence=False` 关闭；EV 是来源证据，不改 verdict、不升级验证级。
- **终态场切片**：Fluent 2D（一个 XY 面）/3D（三个正交中面）默认开启；STAR-CCM+ 3D 稳态在 `run.succeed()` 后只读导出三正交中面。均为终态采样/回填，不是求解期实时；2D STAR 仅离线参数测试，缺失/未采样明确说明、不显示占位图。
- **只读工作台与方案 B**：当前主工作台是 DSH 只读工作台，五个页签（运行进度、验证归档、知识与预检、知识地图、产物与环境）；`GET /api/research` 提供只读研究资产目录，等级只有 `not_validated` / `diagnostic_only` / `not_signoff_gci`，不存在 `validation_passed`。验证归档的研究资产卡、历史 ANSR 分区、当前 KB 与历史地图区分、产物页只读索引见 [研究资产与证据引用说明](docs/research_assets_and_evidence_citations.md)；`webui/` 是旧 NiceGUI 原型（`legacy`）。
- **知识、报告与工具**：公开知识库为 **8 张问题卡 / 10 张配方卡 / 44 条 verified 证据**（0 reviewed/0 verified）；GCI 离线工具只做离散误差计算，不是验证签收工具；支持预设、运行生命周期、只读读回、批量规划、文档模板与只读演示。

## 可信边界与验证状态（当前 v1.7.7）

- **当前版本 v1.7.7**；公开仓库的发布/测试/版本记录见 [项目状态说明](docs/project_status_20270101.md) 与[版本记录索引](docs/releases/README.md)。历史版本与审计原文保留在 `docs/releases/` 的完整 README 归档中。
- **定位与下一主线**：不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品；是 Fluent/STAR 的本地执行、审批、证据与只读工作台层，外部助手经 MCP 接入。**当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。**
- **没有验证级算例，也没有正式/签收级 GCI。** Bull 三网格研究的三套网格并未全部严格收敛，只能给带 caveat 的后处理估计；NACA 0012 R3 未形成正式 GCI，R2 严格收敛但非渐近；2.2% 只是 Celik 原文二维后台阶示例，不是通用阈值。
- **VOF 与 STAR URANS 是隔离研究原型，不是产品功能。** VOF pilot 顶部回风相/启动脉冲已改善，但 CDx 仍上升、自由面越过探针，非统计收敛；STAR URANS 40 s 无周期脱落但仍是非对称近似定常解、非统计平稳。Fluent 多相/VOF 计算仍被校验拒绝；STAR 2D/transient/multiphase 未进产品。
- **商业求解器依赖**：真实 Fluent/STAR-CCM+ 运行需要本机商业许可；本仓库不分发求解器、许可证或真实商业算例输出。fake 后端和离线测试验证的是编排/数据契约，不是物理精度。
- **离线测试 vs 真实 solver**：公开 v1.7.7 的本地记录为 **188 收集 / 187 通过 / 1 显式跳过 / 0 fail / 0 timeout，86.6 s**（2027-01-01 18:39:30；`test_real_solver_contract.py` 未选 real-solver 层）。公开证明以隔离/离线测试为准，不声称真实求解器或真实 DSH 复验；测试/规划不会自动启动求解器。
- **公开知识库 8/10/44 保持不变**；内部历史知识地图 v0.1.3（14 来源/104 EV/6 问题/8 配方）是旧快照，未重新生成、也不代表当前计数。
- 完整边界清单与新用户三分钟速览见 [当前能力与边界](docs/current_capabilities_and_limits.md)。

## 30 秒看看它留下什么

![二维圆柱 Re=100 真实运行记录动图（非验证级）](docs/images/cylinder_re100_evidence.gif)

*真实运行记录示例：单网格二维层流圆柱 Re=100；记录 `not_converged`，只是初步/工程证据，不是验证级结果。来源与哈希见 [图片索引](docs/images/README.md)。*

![公开只读工作台 UI 动图（QA 示例数据，非求解结果）](docs/images/workbench_public_ui_qa.gif)

*公开只读工作台 QA 示例（不是求解器结果）：悬停帮助、公式排版与深色主题；五页签包含运行进度、验证归档、知识与预检、知识地图、产物与环境。界面图源与测试边界见 [图片索引](docs/images/README.md)。*

## 文档导航

| 想了解 | 先读 |
|---|---|
| 新用户当前能做什么/不能做什么 | [当前能力与边界](docs/current_capabilities_and_limits.md)；[状态索引](docs/status/README.md) |
| 当前版本、发布与完整历史 | [2027-01-01 项目状态](docs/project_status_20270101.md)；[版本记录索引](docs/releases/README.md)；[完整历史 README（中文）](docs/releases/README_FULL_v1.7.7.md) / [English](docs/releases/README_FULL.en.md) |
| 方案 B、研究资产与报告 EV | [研究资产与证据引用说明](docs/research_assets_and_evidence_citations.md) |
| 场切片、STAR 驱动与读回 | [默认场切片](docs/默认场切片_FieldSlices.md)；[STAR-CCM+ 通用驱动](docs/STARCCM_Generic_Driver.md)；[只读案例信息读回](docs/只读案例信息读回_MVP.md) |
| GCI 与各条研究线 | [GCI 方法与当前状态](docs/gci_method_celik2008.md)；[Bull 三网格](docs/gci_bull2013_three_grid_study.md)；[NACA 0012 R3](docs/naca0012_r3_status.md)；[VOF pilot](docs/vof_pilot_status.md)；[STAR URANS pilot](docs/star_urans_pilot_status.md) |
| 安装、离线流程与 STAR 规划 | [安装指南](INSTALL.md)（[English](INSTALL.en.md)）；[离线快速上手](docs/tutorials/quickstart_offline_workflow.md)；[STAR-CCM+ 2306 适配计划](docs/STARCCM_2306_ADAPTER_PLAN.md) |
| 外部复现与定位比较 | [外部复现指南](docs/external_replication_guide.md)；[复现报告 Issue 表单](.github/ISSUE_TEMPLATE/reproduction_report.yml)；[与厂商 MCP、MetaOpenFOAM/Foam-Agent 的定位区别](docs/differentiation_vs_vendor_mcp.md) |
| 贡献、更新与安全 | [贡献指南](CONTRIBUTING.md)；[安全更新流程](docs/UPDATING.md)；[安全政策](SECURITY.md)（[English](SECURITY.en.md)）；[V&V 方法学阅读笔记](docs/CFD_VV_METHODOLOGY.md) |

> 旧 README 中的完整版本号、哈希、审计历史、旧测试记录与研究结论已原文搬到 [docs/releases/README_FULL_v1.7.7.md](docs/releases/README_FULL_v1.7.7.md)（[English archive](docs/releases/README_FULL.en.md)），仅修正相对链接；历史版本/审计记录保留原文，当前状态以本页、当前能力边界页和最新状态索引为准。

## 许可、引用与贡献

- **代码与脚本**：GPL-3.0-or-later（见 [LICENSE](LICENSE)）；**社区卡片、文档与报告/论文模板**：除非另有说明，CC-BY-4.0（署名 *CFDAutoPipe contributors，维护者 PolarisRen*），见 [CONTENT_LICENSE.md](CONTENT_LICENSE.md)。
- 引用信息见 [CITATION.cff](CITATION.cff)；第三方材料与声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 欢迎贡献问题/配方、文档和缺陷报告；先读 [CONTRIBUTING.md](CONTRIBUTING.md)，不要把涉密、私有或个人材料上传到 Issue/PR；漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。
