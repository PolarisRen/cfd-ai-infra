# 当前能力与边界（v1.7.7）

> 这是新用户先读的一页。历史版本、完整审计记录和旧测试数字保留在 [版本归档](releases/README.md) 与 [状态索引](status/README.md)；当前版本为 **v1.7.7**。本页不写私有环境、真实运行 ID 或内部知识库计数。

## 一句话定位

CFDAutoPipe 是**单算例 Fluent / 受限 STAR-CCM+ 的本地执行、逐次审批、读回、证据与只读工作台层（证据记录与工作流平台）**。它记录“做了什么、得到什么、为什么不能直接签收”；**不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品**，不是通用多物理场平台，也不提供验证级/签章级 CFD 结论。**当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。**

## 今天能做什么

| 能做 | 说明与入口 |
|---|---|
| 本地配置校验、dry-run 规划、耗时估算与批量规划 | 纯离线可运行；规划/预检不启动求解器。见 [离线教程](tutorials/quickstart_offline_workflow.md)。 |
| 真实运行前逐次审批 | CLI、service、MCP、批量与 WebUI 都要有效审批记录；缺失/篡改/过期/不匹配 fail-closed。审批是自述同意，不是身份认证。 |
| 受限 Fluent / STAR-CCM+ 真实执行与只读读回 | 单算例、单相路径为核心；STAR-CCM+ 2306 只支持明确列出的受限子集。真实运行需要本机商业许可。 |
| 运行快照、结构化结果、只读案例信息读回 | 读取 `.cas.h5/.dat.h5/.sim/.msh.h5` 或项目 run 目录；支持 `inspect-case`。见 [只读案例信息读回](只读案例信息读回_MVP.md)。 |
| 终态速度/压力场切片 | Fluent 2D 默认一个 XY 面、3D 三个正交中面；STAR-CCM+ 3D 稳态在 `run.succeed()` 后只读导出三正交中面。**均为终态/回填，不是求解期实时**；2D STAR 仅离线参数测试。缺失/未采样明确说明、不显示占位假图。见 [默认场切片](默认场切片_FieldSlices.md)。 |
| Markdown / DOCX 报告与 verified-EV 引用 | 报告由只读上下文导出；当前 v1.7.7 起新报告路径和旧版 `cfdautopipe.report` 路径都默认带 verified-EV 引用附录，可用 `--no-evidence` / `include_evidence=False` 关闭。EV 是来源证据，**不改 verdict、不升级验证级**；无匹配显式 no_match/unavailable。见 [研究资产与证据引用](research_assets_and_evidence_citations.md)。 |
| 只读工作台（五页签） | 当前主工作台是 **DSH 只读工作台**：运行进度、验证归档、知识与预检、知识地图、产物与环境；除用户亲自确认关注指标外只读，不启动/控制求解。公开 UI 说明见 [公开工作台 UI README](../integrations/dsh/cfd-workbench-public/README.en.md)；`webui/` 是旧 NiceGUI 原型（`legacy`，不是当前主工作台）。 |
| 方案 B：只读研究资产目录 | `GET /api/research` 只读、不启动计算、不写文件、不递归扫描目录、不接受路径查询参数。等级只允许 `not_validated` / `diagnostic_only` / `not_signoff_gci`，**不存在 `validation_passed`**。公开内置只含公开安全摘要，不包含内部叠加层/本地 job ID。验证归档有研究/验证资产卡（非绿色等级、限制、场切片覆盖、本机 job 链接、报告索引），旧 ANSR A 保留在“历史验证档案”；知识页区分当前 KB 与历史地图 v0.1.3；产物页只读索引。 |
| 公开知识库与社区卡片 | **8 张问题卡 / 10 张配方卡 / 44 条 verified 证据**（0 reviewed、0 verified）；均是草案/诊断、不是验证结论。知识库校验用 `kb validate`。 |
| GCI 离线工具 | 按 Celik et al. (2008) 做离散误差计算，对零变化/振荡/非渐近/非法输入 fail-loud；**当前项目没有正式/签收级 GCI**。见 [GCI 方法与当前状态](gci_method_celik2008.md)。 |
| 离线测试与无 ANSYS 开发 | 默认运行 `unit + fake-integration` 层，fake 只验证编排与数据契约；真实求解器层不在默认测试内。见 [无 ANSYS 开发](开发环境_无ANSYS.md)。 |

## 今天不能做什么（及边界）

- **不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品**：本工具是 Fluent/STAR 的本地执行、审批、证据与只读工作台层，外部助手经 MCP 接入。**当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。**
- **不能替代商业求解器**：本仓库不分发 ANSYS Fluent、STAR-CCM+、许可证或商业算例输出；真实网格/求解需要本机已授权安装 + 商业许可 + 用户明确批准。
- **不是通用多物理场平台**：Fluent 多相/VOF 计算配置仍被 `validation.py` 拒绝；辐射、声学 FWH、能量等未实现项 fail-closed；STAR-CCM+ 不支持理想气体/可压缩、瞬态、能量、多相、任意几何/网格/其他 mesher/力矩等。不要把 VOF/URANS 研究原型当成产品功能。
- **没有验证级算例、没有正式/签收级 GCI**：Bull 三网格全部未严格收敛，只能给带 caveat 的后处理估计；NACA 0012 R2 三套严格收敛但非渐近，R3 未形成正式 GCI；2.2% 仅 Celik 原文二维后台阶示例，不是通用阈值。
- **VOF / STAR URANS 仅是隔离研究原型**：VOF pilot 顶部回风相/启动脉冲已改善，但 CDx 仍上升、自由面越过探针，非统计收敛；STAR URANS 40 s 无周期脱落但仍为非对称近似定常解、非统计平稳。两者均未进产品驱动、不是验证归档。
- **不提供通用验证签收**：WARN / NOT_RUN / 未收敛不能被写成 PASS 或验证级；社区卡片 `verified` 指来源/引用审查，不是本地 CFD 验证。
- **离线/隔离测试不等于真实求解复验**：公开 v1.7.7 记录为 **188 收集 / 187 通过 / 1 显式跳过 / 0 fail / 0 timeout，86.6 s**（2027-01-01 18:39:30），跳过的是 `test_real_solver_contract.py`（real-solver 层未选）；测试和规划辅助不会自动启动求解器。公开证明以隔离/离线测试为准，不声称真实求解器或真实 DSH 复验。
- **历史地图不是当前 KB**：历史知识地图 v0.1.3（14 来源/104 EV/6 问题/8 配方，数据截止 2026-12-23）仍是旧快照，未重新生成；当前公开 KB 是 8/10/44，以校验结果为准。

## 工作台五页与方案 B

当前主工作台是 **DSH 只读工作台**；旧 `webui/` 是 `legacy` NiceGUI 原型，保留作备用/功能对照，不是当前主工作台。主工作台只读，只有用户亲自确认关注指标是受控写入。

1. **运行进度**：任务总览、关注指标、残差/力/场切片摘要与详情；唯一受控写入是用户在关注指标面板亲自确认 1–4 项，之后原子更新本机 `job_focus.json`，不启动求解、不改方案。
2. **验证归档**：顶部“研究/验证资产”卡 + 下方“历史验证档案”；旧 ANSR A 保留原 caveat。
3. **知识与预检**：当前 KB 校验计数与能力/限制。
4. **知识地图**：历史知识地图快照，明确标注旧、只读、非实时。
5. **产物与环境**：只读研究资产索引/报告链接；路径相对展示，不提供下载/打开，不暴露绝对路径。

研究资产 API 与 UI 的规则详见 [研究资产与证据引用说明](research_assets_and_evidence_citations.md)；公开状态与历史记录见 [2027-01-01 项目状态](project_status_20270101.md) 与 [版本归档](releases/README.md)。

## 演示与证据（非验证级）

![真实 Re=100 圆柱绕流记录动图](images/cylinder_re100_evidence.gif)

*真实记录示例：单网格二维圆柱 Re=100；记录 `not_converged`，不是验证级结果。来源/哈希/限制见 [图片索引](images/README.md)。*

![公开只读工作台 UI 动图（QA 示例数据）](images/workbench_public_ui_qa.gif)

*公开只读工作台 QA 示例数据，不是求解器结果；用于展示悬停帮助、公式排版与只读界面。*

## 接下来读什么

- [状态索引](status/README.md) · [版本归档](releases/README.md) · [2027-01-01 项目状态](project_status_20270101.md)
- [研究资产与证据引用](research_assets_and_evidence_citations.md) · [默认场切片](默认场切片_FieldSlices.md) · [STAR-CCM+ 通用驱动](STARCCM_Generic_Driver.md)
- [GCI 方法与当前状态](gci_method_celik2008.md) · [Bull 三网格](gci_bull2013_three_grid_study.md) · [NACA 0012 R3](naca0012_r3_status.md) · [VOF pilot](vof_pilot_status.md) · [STAR URANS pilot](star_urans_pilot_status.md)
- [外部复现指南](external_replication_guide.md) · [与厂商 MCP、MetaOpenFOAM/Foam-Agent 的定位区别](differentiation_vs_vendor_mcp.md)
- [安装指南](../INSTALL.md) · [离线快速上手](tutorials/quickstart_offline_workflow.md) · [贡献指南](../CONTRIBUTING.md)

## English summary

CFDAutoPipe is a deterministic local **evidence-recording and workflow platform (toolkit)**: a local execution, approval, evidence and read-only workbench layer for **single-case Fluent / restricted STAR-CCM+**. It does **not** generate general-purpose cases, does not embed an LLM/AI model, is **not** a solver replacement, is **not** a general multiphysics platform, and claims **no validation-grade case and no formal/signed-off GCI**. VOF and STAR URANS are isolated research prototypes, not product features. External assistants connect through MCP. The current main workbench is the DSH read-only workbench; `webui/` is the older NiceGUI prototype (`legacy`). Real runs require a locally licensed commercial solver and explicit user approval; offline/fake tests verify orchestration and data contracts only. The public v1.7.7 test record is 188 collected / 187 passed / 1 explicit skip / 0 failed / 0 timed out in 86.6 s. The public knowledge base has 8 problem cards / 10 recipe cards / 44 verified evidence items. **No validation-grade result exists yet; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).** See the Chinese sections above and the [status index](status/README.md) / [release archive](releases/README.md) for details.
