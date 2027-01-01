# CFDAutoPipe 架构总览

[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

[简体中文 README](README.md) | [English README](README.en.md)

> 一句话：**CFDAutoPipe 是一个确定性的本地 CFD 证据记录与工作流平台：Fluent/STAR 的本地执行、逐次审批、证据与只读工作台层。**
> 它不生成通用算例、不内置 LLM/AI 模型、不是求解器替代品；外部助手经 MCP 接入。当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。
> 它不是一个聊天插件，不是单一 WebUI，也不是 DSH 专用插件。下文旧架构图与历史章节保留作为基线；当前主工作台/旧 WebUI 与已知边界见 §4.4、§8 和 [当前能力与边界](docs/current_capabilities_and_limits.md)。

本文说明各层职责、依赖方向和扩展边界，供贡献者和使用者判断“一段代码应该放哪里、入口应该走哪条路径”。

## 1. 系统上下文

```text
                          ┌─────────────────────────────────────────┐
                          │        使用者 / 外部 AI 助手            │
                          └───────┬───────────┬───────────┬─────────┘
                                  │           │           │
                    ┌─────────────▼──┐  ┌─────▼──────┐  ┌─▼──────────────┐
                    │ CLI / Python   │  │ MCP server │  │ 本地 WebUI      │
                    │ API            │  │            │  │ / 可选宿主适配器 │
                    └─────────────┬──┘  └─────┬──────┘  └─┬──────────────┘
                                  │           │           │
                    ┌─────────────▼───────────▼───────────▼─────────────┐
                    │ 入口层（薄接口）：参数解析 / 只读展示 / 调用前门   │
                    └────────────────────────┬─────────────────────────┘
                                             │ 只能经统一前门
                    ┌────────────────────────▼─────────────────────────┐
                    │ 契约与规划层：配置校验、物理规则、预检、方案/批量计划 │
                    └────────────────────────┬─────────────────────────┘
                                             │ 用户明确批准 + 预算
                    ┌────────────────────────▼─────────────────────────┐
                    │ 受管执行层：求解/网格适配器、进程守卫、超时/清理      │
                    └────────────────────────┬─────────────────────────┘
                                             │ 原子写出、失败保留
                    ┌────────────────────────▼─────────────────────────┐
                    │ 证据与结果层：运行快照、进度事件、力/残差/场探针、结果 │
                    └────────────────────────┬─────────────────────────┘
                                             │ 只读
                    ┌────────────────────────▼─────────────────────────┐
                    │ 报告与知识层：Markdown/DOCX 报告、知识证据、问题/配方 │
                    └─────────────────────────────────────────────────┘
```

> **当前状态说明（v1.7.7，2027-01-01）：** 上面的架构图与旧分层名称保留为历史/依赖基线。图中“本地 WebUI / 可选宿主适配器”里的 `webui/` 现明确为**旧 NiceGUI 工作台原型（`legacy`，备用/功能对照，不是当前主工作台）**；**当前主工作台是 DSH 只读工作台**（方案 B 研究/验证资产卡、当前 KB 与历史地图区分、历史 ANSR 分区、产物只读索引），经只读 Workbench API/UI 与 `integrations/dsh/` 接入。当前无验证级结果；2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）。

## 2. 设计原则

1. **确定性核心，薄接口**：CLI、MCP、WebUI、宿主适配器只做输入/展示/调用，不复制业务规则。
2. **显式契约**：配置先过 `load_and_validate`，再做预检；未知/不支持项 fail-closed。
3. **重计算需批准**：真实网格/求解必须有用户明确批准、预算和超时；只读/规划路径不启动求解器。
4. **证据优先**：运行留下输入哈希、配置、进度、原始结果和限制；不能算就明确失败，不伪造成功。
5. **接口可替换**：DSH/其他宿主是可选的 `integrations/` 适配器，不属于核心依赖。
6. **知识是数据，不是可执行代码**：问题/配方卡通过 schema 和校验器进入，状态必须如实。

## 3. 分层与模块

| 层 | 主要位置 | 职责 | 不应该做什么 |
|---|---|---|---|
| 入口层 | `cfdautopipe/cli.py`、`mcp_server.py`、`webui/`（旧 NiceGUI 原型，`legacy`）、`integrations/` | 参数解析、展示、只读/受限工具、调用前检查 | 不自己拼求解流程、不绕过校验、不伪造批准 |
| 契约与规划 | `config.py`、`validation.py`、`physics_rules.py`、`preflight.py`、`planner.py`、`study_plan.py`、`mesh_advisor.py`、`route_a_*`、`geometry_semantics.py` | 把意图固化成可审阅方案/计划 | 不启动重型求解；不确定字段不猜默认 |
| 受管执行 | `service/execute.py`、`service/solve.py`、`batch_run.py`、`run_approval.py`、`drivers/`、`prime_mesh.py`、`fluent_mesh.py`、`procguard.py`、`runtime_lock.py` | 在批准/预算内调用 PyFluent/Prime 等，失败隔离与清理 | 不被 WebUI/适配器绕过；不静默重试或覆盖旧证据 |
| 证据与结果 | `run_snapshot.py`、`job_progress.py`、`run_progress.py`、`results.py`、`results_json.py`、`field_watch.py`、`history.py`、`runtime_estimate.py` | 运行快照、事件/进度、结构化结果、场探针、历史统计 | 不编造 ETA、场值或收敛结论 |
| 报告与知识 | `report*.py`、`kb.py`、`knowledge_service.py`、`problem_library.py`、`case_documents.py`、`case_library.py`、`knowledge/`、`templates/` | 可追溯报告（Markdown/DOCX、中英文）、证据/问题/配方/文档规范化 | 知识卡不执行；未验证不写 verified；不伪造引用 |

## 4. 入口边界

### 4.1 Python API

- 包：`cfdautopipe/`
- 典型前门：`cfdautopipe.config.load_and_validate` → `cfdautopipe.preflight.run_ready` → `cfdautopipe.service.execute`。
- 核心模块不依赖 DSH、Node、React 或特定 LLM。

### 4.2 CLI

- 入口：`cfdautopipe = cfdautopipe.cli:main`（`pyproject.toml`）。
- 典型命令：`detect`、`dry-run`、`run`、`approve-run`、`estimate-runtime`、`batch-run`、`report-export`。
- 默认只读/离线；真实运行需要明确参数/批准与本地许可。

### 4.3 MCP server

- 入口：`cfdautopipe-mcp = cfdautopipe.mcp_server:main`。
- 默认只读/规划工具；重计算工具受 `CFDAUTOPIPE_MCP_DISABLE_HEAVY` 和逐次批准参数约束。
- 不含 LLM 服务，只向外部助手暴露工具/资源/提示词。

### 4.4 工作台：当前主工作台与旧原型

- **当前主工作台 = DSH 只读工作台**：`cfdautopipe/workbench_api.py` + `integrations/dsh/cfd-workbench-public/`（公开只读 UI 适配器；DSH 宿主内部适配）提供五个只读页签——运行进度、验证归档、知识与预检、知识地图、产物与环境。验证归档含方案 B 研究/验证资产卡与历史 ANSR 分区；知识页区分当前 KB 与历史地图 v0.1.3 旧快照；产物页为只读索引。它不启动/控制求解，除用户亲自确认关注指标的唯一受控写入外只读；本地 Workbench API 默认仅回环地址，无内置认证/TLS，不应暴露到网络。
- **旧 NiceGUI 工作台原型（`legacy`）**：`webui/` 保留作备用/功能对照，不是当前主工作台，也不代表当前只读工作台的安全边界。其既有配置编辑、校验、进度/报告查看以及明确操作下经 CLI 子进程运行等历史能力按原代码与限制保留；不要把它当作 DSH 只读工作台。
- **工作台/适配器不持有独立业务状态**：状态来自文件、事件、API 或规范前门。

### 4.5 宿主适配器

- 位置：`integrations/`。
- 目前公开的是 `integrations/dsh/cfd-workbench-public/`（DSH 宿主 UI 适配器），只调用只读 API/公开接口。
- 它不是项目核心，也不是贡献的唯一入口；核心安装、CLI、MCP 和本地 WebUI 不依赖它。

## 5. 关键执行链（安全与可复现）

```text
意图 / YAML / 配置
  → load_and_validate（唯一规范归一化入口）
  → preflight.run_ready / 物理规则 / 能力检查
  → 规划（planner / study_plan / batch record）
  → 批准记录（run_approval / batch approval；真实重计算必须由用户明确同意）
  → service.execute（预算、超时、进程守卫、runtime lock）
  → 运行目录（不覆盖旧证据；输入/配置哈希）
  → job_progress / run_progress / results_json / field_history
  → 报告（Markdown/DOCX、zh/en）
  → 只读展示 / 知识引用
```

**失败语义**：未收敛、缺产物、超时、环境/许可错误、取消、批准不匹配都保留明确状态；不能把“流程跑完”写成“验证通过”。

## 6. 依赖方向与硬约束

1. `cfdautopipe/`（核心）不得在模块导入时强制依赖可选 Ansys/MCP/report 包；重依赖按 extra 延迟导入。
2. `webui/` 与 `integrations/` 不得绕过 `load_and_validate`/`service.execute` 直接调用求解器。
3. `knowledge/` 与 `templates/` 是数据/文档；通过 `scripts/validate_problem_library.py` 校验，不承载可执行业务逻辑。
4. 真实重计算必须经过批准/预算/进程守卫；只读入口不得触发求解。
5. 运行产物只追加新目录/新记录；续跑必须校验输入/计划/配置哈希。
6. 文本文件使用 LF（`.gitattributes`），保证字节固定测试在 Windows/Linux 一致。

## 7. 知识库与社区扩展

- 证据：`knowledge/evidence/`（仅已核验 EV，严格引用）。
- 问题：`knowledge/problems/`（what：物理定义、几何/边界/物性、目标量、参考/验收、难点）。
- 配方：`knowledge/recipes/`（how：solver/方法/设置/证据/局限；一题可多配方）。
- 状态：`proposed → draft → reviewed → verified → deprecated`；**verified 必须满足 reviewed_by/at + 冻结证据/case**，不能自评。
- 贡献入口：GitHub Issue 表单 → 维护者分类 → PR/代录 → 离线校验 → 领域审查 → 合并/credit。
- 内容许可：问题/配方卡、文档、报告模板 **CC-BY-4.0**；代码/脚本 **GPL-3.0-or-later**。

## 8. 已知边界（当前 v1.7.7，2027-01-01）

- **验证状态与下一主线**：当前**没有验证级结果，也没有正式/签收级 GCI**。Bull 三套网格并非全部严格收敛，只能给带 caveat 的后处理估计；NACA 0012 R2 三套严格收敛但非渐近，R3 未形成正式 GCI；2.2% 仅是 Celik 原文二维后台阶示例，不含建模误差、不是通用阈值。**2D 层流圆柱 Re=100 验证是下一主线（未完成，不预写通过）**；外部独立复现目前尚无人完成，不能写成“已被验证”。
- **VOF / STAR URANS 是隔离研究原型，不是产品功能**：VOF pilot 顶部回风相/启动脉冲已改善，但 CDx 仍上升、自由面越过探针，非统计收敛；STAR URANS 40 s 无周期脱落但仍是非对称近似定常解、非统计平稳。Fluent 多相/VOF 计算仍被校验拒绝；STAR 2D/transient/multiphase 未进产品。
- **商业求解器依赖**：真实执行依赖本地已授权安装的 **Ansys Fluent** 与 **Siemens STAR-CCM+ 2306 受限子集**。不是单一厂商绑定，但当前**没有开源求解器后端**，也**不接入 OpenFOAM**（这是用户决定，不写成隐式路线图或承诺）；两者都不是本仓库自带求解器或许可证。
- **审批自述**：`approved_by` 是调用方自述同意，绑定 YAML/有效配置/输出目录/预算的完整性记录，**不是 SSO、数字签名或身份认证**；低层求解原语与真实运行入口仍 fail-closed。
- **工作台/方案 B 边界**：当前主工作台是 DSH 只读工作台（五页签、方案 B 研究/验证资产卡、当前 KB vs 历史地图、历史 ANSR 分区、产物只读索引）；`GET /api/research` 只读，等级仅 `not_validated` / `diagnostic_only` / `not_signoff_gci`，不存在 `validation_passed`；历史知识地图 v0.1.3（14/104/6/8）是旧快照、未重新生成；公开 KB 为 8/10/44。旧 `webui/` 是 `legacy` NiceGUI 原型，不是当前主工作台。工作台/API 仅本机回环，无内置认证/TLS，不应暴露到网络；除用户确认关注指标外只读。
- **自动化与其他缺口**：自动建域/画网格仍是 planning-only 骨架；批量真实多工况、优化器/DOE、外部在线 API、NWPU 模板独立复核等仍未完成。fake/离线测试只验证编排与数据契约，不代表真实求解器或物理精度。

### 历史快照：2026-12-23 已知边界（保留原文；部分已被后来状态取代）

- PyGeometry/PyPrimeMesh 的自动建域/画网格适配只有 **planning-only** 骨架；真实几何/网格/Fluent 回读尚未执行，需用户批准。
- 实时流场探针、批量执行、逐次批准/耗时估算已完成离线/mock 验证；真实 Fluent 多工况尚未运行。
- `approved_by` 是调用者声明，不是 SSO/证书/密码学签名；当前不是“无批准绝对无法运行”的硬门。
- 核心仍保留少量历史兼容常量/文案；公开 UI、README、知识库已清理，脱敏扫描非 blocker。
- 在线 API/Qwen4 切换、气动优化器/DOE、NWPU 模板独立复核等仍属后续工作。

## 9. 新增代码放哪里

| 你要加的东西 | 放哪里 |
|---|---|
| 新配置字段/校验/物理规则 | `cfdautopipe/config.py` / `validation.py` / `physics_rules.py` + tests |
| 新求解/网格适配 | `cfdautopipe/drivers/` 或独立模块，经 `service.execute` 接线 |
| 新 CLI 命令 | `cfdautopipe/cli.py`，复用现有前门 |
| 新 MCP 工具 | `cfdautopipe/mcp_server.py`，默认只读/受限，并更新工具契约测试 |
| 新 WebUI 视图 | `webui/` 或公开 UI 资源；不得持有业务状态 |
| 宿主集成 | `integrations/<host>/`；可选依赖，不影响核心 |
| 新物理问题/解法 | `knowledge/problems/` / `knowledge/recipes/` + 模板 + 校验 |
| 文档/报告模板 | `docs/` / `templates/`（CC-BY-4.0） |

## 10. 相关文档

- [README.md](README.md) / [README.en.md](README.en.md)
- [CONTRIBUTING.md](CONTRIBUTING.md)
- [docs/贡献指南_问题与解法.md](docs/贡献指南_问题与解法.md)
- [docs/文档上传规范.md](docs/文档上传规范.md)
- [docs/UPDATING.md](docs/UPDATING.md) / [English](docs/UPDATING.en.md)
- [docs/STARCCM_2306_ADAPTER_PLAN.md](docs/STARCCM_2306_ADAPTER_PLAN.md) / [English](docs/STARCCM_2306_ADAPTER_PLAN.en.md)
- [当前能力与边界](docs/current_capabilities_and_limits.md)
- [与厂商 MCP、MetaOpenFOAM/Foam-Agent 的定位区别](docs/differentiation_vs_vendor_mcp.md)
- [外部复现指南](docs/external_replication_guide.md)
