# CFDAutoPipe 架构总览

[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

[简体中文 README](README.md) | [English README](README.en.md)

> 一句话：**CFDAutoPipe 是一个确定性的本地 CFD 工作流、证据与验证平台。**
> 它不是一个聊天插件，不是单一 WebUI，也不是 DSH 专用插件。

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
| 入口层 | `cfdautopipe/cli.py`、`mcp_server.py`、`webui/`、`integrations/` | 参数解析、展示、只读/受限工具、调用前检查 | 不自己拼求解流程、不绕过校验、不伪造批准 |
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

### 4.4 WebUI / 工作台

- `webui/`：本地 NiceGUI 工作台原型，可查看项目/产物、编辑/校验 YAML，并在明确操作下通过 CLI 子进程执行（有进程终止/保存护栏）。
- `cfdautopipe/workbench_api.py` + `integrations/dsh/cfd-workbench-public/`：只读看板/宿主 UI 适配器，用于查看进度、证据、知识和产物。
- **WebUI/适配器不持有独立业务状态**：状态来自文件、事件、API 或规范前门。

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

## 8. 已知边界（截至 2026-12-23）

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
