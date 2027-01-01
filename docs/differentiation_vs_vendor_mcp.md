# 与厂商 MCP、MetaOpenFOAM/Foam-Agent 的定位区别（v1.7.7）

> **先说明外部引用边界**：本文提到 **STAR-CCM+ 2612 原生 MCP** 以及学术工具 **MetaOpenFOAM**、**Foam-Agent**，是根据用户/评审提到的外部趋势作定位讨论，并不意味着本项目已经独立核验了它们的版本号、当前功能清单、许可、性能、可用性或任何对比数据。厂商和学术工具的准确信息请以其官方文档、发布说明和论文为准；本文不贬低、不替代选型测试，也不做基准排名。

## 一句话

CFDAutoPipe **不卖“自动生成通用算例”或“AI 自动改设置”**。它把力气放在 **Fluent/STAR 的本地执行、逐次审批/预算、失败隔离、只读工作台、哈希血缘、不可覆盖运行、报告中的可核验 EV 引用，以及知识库 `verified` 规则**——也就是厂商自动化/学术自动化之外的**工程证据与治理层**。

## 我们是什么、不是什么

- **是什么**：单算例 Fluent / 受限 STAR-CCM+ 的本地执行、审批、读回、证据记录与只读工作台层（证据记录与工作流平台）。外部助手经 MCP 接入；当前实际接入 DSH。
- **不是什么**：不是求解器替代品，不生成通用算例，不内置 LLM/AI 模型，不是通用多物理场平台，不接入 OpenFOAM（这是用户决定，不写成隐式路线图），也**没有验证级结果**。**2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。**

## 对比维度（外部趋势 vs 本项目）

下表是对不同**定位**的比较，不是对第三方当前能力的尽调或功能承诺；标记“据外部提及/待核验”的内容请以官方资料为准。

| 维度 | 厂商原生 MCP / 学术 Agent 工具（外部趋势，未独立核验） | CFDAutoPipe 的工程证据/治理定位 |
|---|---|---|
| 主要目标 | 厂商 MCP 通常朝“模型/助手直接连接并自动化自身求解生态”的方向发展；MetaOpenFOAM、Foam-Agent 等学术工具探索面向 OpenFOAM/研究流程的自动化与智能体编排（具体范围与版本未独立核验） | 不追求通用自动生成算例/AI 改设置；把审批、预算、执行隔离、证据、只读展示与报告引用做成可检查的本地层 |
| 求解器范围 | 厂商方案通常围绕其自家生态；学术工具可能与 OpenFOAM 相关（具体支持范围、版本、维护状态待核验） | **Fluent + STAR-CCM+ 2306 受限子集**的跨产品本地执行层；不是单一厂商绑定，但当前**无开源后端**，且**不接入 OpenFOAM** |
| 自动建配置/改设置 | 通用/厂商自动化可能覆盖更多“从描述到设置”的生成与修改场景；是否可用、效果和安全边界需以其官方资料与你的工况验证为准 | 不做“AI 自动改设置”；使用可审阅 YAML、确定性校验、预检、dry-run 与显式批准，未知/不支持项 fail-closed |
| 审批/预算/失败隔离 | 各工具设计不同，不能一概而论 | 逐次审批绑定 YAML/有效配置/输出目录/预算；低层求解原语同样需要审批/校验约束；失败保留明确状态，不把“跑完”写成“验证通过” |
| 运行证据与不可覆盖 | 自动化工具的输出/日志策略各有不同；本仓库不据外部宣传推断 | 运行目录追加、不覆盖旧证据；输入/配置/产物哈希血缘；运行快照、进度事件、力/残差/场切片与只读读回；fake 与真实运行有明确标记 |
| 只读工作台 | 厂商工具有各自的监控/控制界面；本仓库不评价其范围 | 当前主工作台为 **DSH 只读工作台**：五页签、方案 B 研究资产卡（仅非验证等级）、当前 KB 与历史地图区分、历史 ANSR 分区、产物只读索引；不启动/控制求解，唯一受控写入是用户亲自确认关注指标 |
| 报告与知识引用 | 通用自动化通常重点在生成/控制流程；引用核验程度因工具而异 | 报告可带 verified-EV 引用附录：source/item 双 `verified`、文件哈希/缺失 fail-closed、无匹配显式 no_match/unavailable、不补造、无绝对路径；知识库 `verified` 是来源/引用审查，不是本地 CFD 验证 |
| 最合适的人 | 想快速探索自动生成/修改算例、广泛自动化或 OpenFOAM 智能体流程的用户，应先直接评估这些工具与官方文档 | 已有 Fluent/STAR 本地许可、重视逐次审批、可追溯证据、不可覆盖运行和只读治理界面的工程/研究团队 |

## 怎么选

- **如果你最主要的需求是“快速自动生成/修改通用算例、开箱即用的 AI 自动化、OpenFOAM 生态”**：厂商原生 MCP 或 MetaOpenFOAM/Foam-Agent 这类工具可能更贴合；请直接查看其最新官方能力、许可、适用求解器与版本，并做自己的小规模验证。
- **如果你已经有 Fluent/STAR 本机许可，关心“谁批准了什么、实际跑了什么、失败怎么保留、证据和报告引用能否核对、工作台能否只读且不暴露到网络”**：CFDAutoPipe 的差异化价值在这个工程证据与治理层，而不是“更会生成算例”。
- 两者**可以互补**：外部助手/自动化工具可以作为入口的一部分，CFDAutoPipe 提供本地审批、执行、证据、只读工作台与可核验引用。当前只实际接入 DSH + MCP，不声称已经集成任何厂商 MCP 或 MetaOpenFOAM/Foam-Agent。
- 无论选哪种工具，真实 Fluent/STAR-CCM+ 求解都需要本机商业许可和明确的逐次审批；本项目不内置 AI 模型、不内置求解器、不提供通用算例生成器。

## 不应由本页或任何宣传声称的事

- 不宣称比厂商或学术工具“更强/更快/更准确”，不做未做过的基准测试或功能对等声明；
- 不宣称“完全自动 CFD”“AI 替代 CFD 工程师”“OpenFOAM 已接入”“多厂商全自动”；
- 不把外部工具的版本号/功能当成已验证事实（尤其 STAR-CCM+ 2612 原生 MCP 仅作外部趋势引用，待独立核验）；
- 不把当前项目写成“验证级”：当前没有验证级结果，也没有正式/签收级 GCI；VOF/STAR URANS 只是研究原型；
- 不把外部复现写成“已由独立第三方验证”：目前外部的独立复现尚无人完成（见 [外部复现指南](external_replication_guide.md)）。

## 相关文档

- [当前能力与边界](current_capabilities_and_limits.md) · [项目状态](project_status_20270101.md) · [外部复现指南](external_replication_guide.md) · [README](../README.md)

## English summary

CFDAutoPipe does **not** sell general-purpose case generation or AI-driven settings editing. It is an engineering evidence-recording and workflow layer for single-case **Fluent / restricted STAR-CCM+** local runs: per-run approval and budget binding, failure isolation, hash lineage, non-overwriting run records, a read-only workbench, verified-EV report citations and `verified` knowledge-base rules. External assistants connect through MCP; the core embeds no LLM/AI model and is not a solver replacement. Vendor-native MCP surfaces (for example the externally mentioned STAR-CCM+ 2612 native MCP) and academic tools such as MetaOpenFOAM/Foam-Agent may cover broader general automation in their own ecosystems; **their exact versions and features are not independently verified here**, and this page makes no benchmark or feature-parity claim. Users whose main need is general automation or OpenFOAM agent workflows should evaluate those tools directly; teams that need auditable local Fluent/STAR approvals, evidence and governance can use CFDAutoPipe, potentially alongside such tools. There is currently no validation-grade result; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written), and external independent reproduction has not yet been performed.
