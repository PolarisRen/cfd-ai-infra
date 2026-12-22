# 无 ANSYS 开发环境与 Fluent Fake 后端指南

本文说明如何在不安装 ANSYS / `ansys-fluent-core` 的机器上开发、调试和测试 CFDAutoPipe，并明确 fake 后端的能力边界、数据隔离、真实性标识和真实 Fluent 发版前检查清单。实现方案见 `.tmp/执行方案_无ANSYS开发环境与FluentMock改造.md`（仓库内临时文档，不随发布包分发）。

## 1. 目标与原则

- 无 ANSYS 机器上仅安装 Python 3.10+ 与核心依赖即可运行离线测试基线；真实求解器/可选可视化用例以退出码 77 显式跳过并记录原因。
- `cfdautopipe run <yaml> --backend fake|mock` 可通过显式开启的 fake 后端驱动 CLI、WebUI 子进程、MCP、进度事件、快照、报告、工作台展示整条链路。
- **默认安全**：`auto` 永远不会解析到 fake；未显式开启且没有 ANSYS 时保持 `need_install` 行为。
- **真实性可识别**：fake 结果在快照、结果 JSON、日志/残差元数据、报告、运行历史、工作台与进度记录中均带 `simulated` / `backend=fake` 标记，不进入验证级结论。
- **数据隔离**：开发运行默认写入 `.tmp/` 下的独立数据根、job store、内存库与锁文件，不污染真实 `data/`、`projects/` 与运行历史。
- **最小侵入**：真实启动路径仍经 `pyfluent_compat.launch_fluent` 与既有业务代码；fake 只替换会话来源，不模拟物理精度。

## 2. 安装（不含 ANSYS）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

- 核心依赖：PyYAML、NumPy、NiceGUI；`dev` extra 仅含 `pytest`/`ruff` 等开发工具，**不包含任何 ANSYS 包**。
- 可选：`.[report]`（Word 报告与绘图）、`.[mcp]`（本地 MCP 服务）、`.[viz]`（PyVista 图像）。缺少这些可选依赖时相关测试会显式 `skip`，不影响离线核心基线。
- 需要真实求解器时另装 `.[ansys]`（以及 `.[prime]`/`.[mechanical]`），并具备本地授权安装。参见 `README.md` 的依赖说明。

## 3. 快速上手（fake 后端）

### 3.1 一键开发脚本

```powershell
# 查看集中设置的隔离环境变量
python scripts/dev_env.py --print

# 用 fake 后端运行一个已有 case 的 YAML
python scripts/dev_env.py --run-yaml examples/pipe_flow.yaml --no-report

# 仅几何 → auto-mesh → solve（fake mesher）
python scripts/dev_env.py --scenario geometry_only --run-yaml path\to\geom.yaml --auto-mesh

# 启动 WebUI（当前进程环境带 fake 后端与隔离目录）
python scripts/dev_env.py --webui

# 运行离线测试层
python scripts/dev_env.py --tests
```

`scripts/dev_env.py` 是跨平台 Python 脚本，会在当前环境子进程中设置：

| 变量 | 开发默认值 | 作用 |
|---|---|---|
| `CFDAUTOPIPE_SOLVER_BACKEND` | `fake` | 选择 fake 后端（仅该子进程） |
| `CFDAUTOPIPE_FAKE_SCENARIO` | `steady_converge` | fake 场景名（可用 `--scenario` 覆盖） |
| `CFDAUTOPIPE_FAKE_SEED` | 未设置（场景自带固定种子） | 覆盖确定性随机种子 |
| `CFDAUTOPIPE_DATA_ROOT` | `.tmp/dev-data` | 集中数据根（历史/几何哈希等） |
| `CFDAUTOPIPE_JOB_STORE_DIR` | `.tmp/dev-job-store` | 工作台 job store |
| `CFDAUTOPIPE_JOB_FOCUS_FILE` | `.tmp/dev-job-focus.json` | 焦点任务文件 |
| `CFDAUTOPIPE_MEMORY_DB` | `.tmp/dev-memory/results_db.json` | 运行历史 JSON 库 |
| `CFDAPIPE_FLUENT_LOCK` | `.tmp/dev-fluent.lock` | 进程间运行锁 |

### 3.2 显式选择后端

| 来源 | 示例 | 说明 |
|---|---|---|
| CLI | `cfdautopipe run case.yaml --backend mock` 或 `--backend fake` | 仅本次运行；帮助文本标注 `DEV/TEST ONLY` |
| 环境变量 | `CFDAUTOPIPE_SOLVER_BACKEND=fake` | 便于 WebUI 子进程、MCP、IDE/CI 继承；`mock` 等价 |
| 环境变量（二次开关） | `CFDAUTOPIPE_DEV_FAKE=1` | 未设置后端变量时显式开启 fake |
| 默认 | `auto` | 保持现有真实 PyFluent 路径；无 ANSYS 返回 `need_install`，**不会**回退到 fake |

优先级：显式且非 `auto` 的 CLI 后端 > `CFDAUTOPIPE_SOLVER_BACKEND` > `CFDAUTOPIPE_DEV_FAKE=1` > `auto`。

```powershell
# CLI 直接运行
python -m cfdautopipe run case.yaml --backend mock --no-report

# 环境变量方式（CLI/WebUI 子进程/MCP 通用）
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"
$env:CFDAUTOPIPE_FAKE_SCENARIO = "steady_slow"
python -m cfdautopipe run case.yaml --backend auto
```

`demo --offline` 行为不变（不启动任何求解器）。

### 3.3 报告导出

```powershell
# 从模拟快照导出 Markdown 报告与 manifest（带模拟标识）
python -m cfdautopipe report-export out\case_result_snapshot.json --out out\report.md --json

# 传统报告入口同样带模拟标识
python -m cfdautopipe report case.yaml --format md
```

模拟报告的 Markdown / DOCX 头部有醒目标识：`模拟运行（非真实求解）` / `SIMULATED RUN (not a real CFD solve)`；`report-export` 的 manifest 含 `simulated: true` 与 `simulated_cases`；`ReportContext` 状态为 `WARN` 并在警告文本中包含 `simulated_run`。

## 4. Fake 后端覆盖范围与契约

fake 只保证 **PyFluent 接口与数据结构形状**，不保证物理正确性。核心模块：`cfdautopipe/solver_backend.py`、`cfdautopipe/testing/fake_fluent.py`、`cfdautopipe/testing/fake_mesher.py`、`cfdautopipe/testing/scenarios/*.json`。

已覆盖的会话表面：

| 表面 | 覆盖情况 |
|---|---|
| `setup.general.solver` / `operating_conditions` | 稳态/瞬态、求解器类型、操作压力、重力读写与回读 |
| `setup.boundary_conditions` | family/zone 列表、`set_zone_type`、velocity-inlet / pressure-outlet / pressure-far-field / wall / symmetry 参数树 |
| `setup.materials.fluid` | 材料属性（密度 option/value、黏度、导热系数、比热） |
| `setup.models` / `setup.viscous_model` | energy、viscous、radiation、multiphase 及 TUI 回退路径 |
| `tui.file.read_case/read_data/write_case_data` | 读取存在性校验、占位 `.cas/.dat` 写出、restart 数据读入 |
| `tui.mesh.scale/check/quality`、`tui.solve.initialize` | 缩放记录、可解析的 domain extents / 质量输出、hybrid/standard 初始化 |
| `tui.solve.iterate` / `dual_time_iterate` | 稳态残差表与瞬态 `Flow time = ..., time step = ...` 输出 |
| `transcript.*` / `execute_tui` / `scheme.eval` | 回调与迭代捕获、TUI 记录、URF `rpsetvar/rpgetvar` 回读 |
| `settings` 树 | `solution.methods`、`transient_controls`、`monitor`、`report_definitions`、`file.auto_save/export`、`results.report/graphics` 等；可用于 `tools.apply_plan` 与 `webui.fluent_reflect.snapshot` |
| 结果提取 | `get_forces`（forces/moments）、`surface_integrals.get_area_weighted_avg(y-plus)`、云图 PNG（≥1 KiB 合法 PNG）、截面压力 CSV |
| 网格/几何 | 通过 fake backend 路由的 `import_geometry`、`mesh_geometry`（Prime / Fluent Meshing）、`evaluate_quality` 返回确定性夹具与可解析质量日志 |
| 生命周期 | `exit()` 幂等并可中断长时间 iterate；无真实 Fluent PID，`procguard.close` 不会误杀本进程 |

已知未覆盖/降级项（真实求解仍以真实 Fluent 为准）：

- `field_watch` 实时流场点探针、`arl4929_runtime` 字段读取未实现 fake 字段数据；相关最佳努力路径会记录跳过原因。
- `ResultsExtractor._extract_fields` 在 fake 下显式跳过内存场抽取并返回空列表（不会伪造场文件）；默认报告骨架与残差/力/矩/y+ 仍正常生成。
- `post/export_worker.py` 在 fake 下不启动 Fluent，返回结构化提示 `simulated backend: post-processing export skipped`；WebUI 3D 视图会在日志中提示跳过。
- fake 网格不生成真实大型二进制，只写极小文本占位 `.msh/.cas`；运行时生成，不入库。

## 5. 场景矩阵

场景定义位于 `cfdautopipe/testing/scenarios/*.json`，可通过 `CFDAUTOPIPE_FAKE_SCENARIO` 或 `--scenario`（`dev_env.py`）选择；场景文件也支持任意 JSON 路径。

| 场景 | 关键行为 | 验证目标 |
|---|---|---|
| `steady_converge` | 残差单调下降至阈值以下，输出 `solution is converged`，力/力矩/y+ 夹具有效 | 稳态全链路、报告、进度、快照 |
| `steady_slow` | 残差平台高于阈值，不输出收敛标记 | 未收敛告警、界面状态 |
| `steady_diverge` | 残差增长并在中点输出 `divergence detected` | fail-closed 与分歧检测 |
| `step_error` | `set_material` 注入错误 | 计划步骤失败门控与错误事件 |
| `timeout` | 首条输出延迟 2s；配合 `solve.stall_timeout_sec: 1` 触发 stall watchdog | 超时路径与资源清理 |
| `cancelled` | 每迭代 500ms 的长耗时运行，由 WebUI runner / procguard 终止 | WebUI ⏹ 强制终止、`cancelled` 状态、无残留 |
| `missing_zone` | 省略首个配置边界（默认 `inlet`）；支持 fail 与 `missing_boundary_policy: skip` | 缺失策略、拒绝/跳过路径 |
| `transient` | 多时间步、内层迭代、`Flow time` 输出、force history | 瞬态驱动与快照标签 |
| `restart` | `read_data` 从保存的流场时间/步号继续 | restart 参数、步号与 clock |
| `geometry_only` | fake mesher 生成 `.msh/.cas` 与质量日志，再走 solve | 仅几何 → auto-mesh → solve |

场景字段（JSON）：`scenario`、`seed`、`residual_curve`（`monotonic_decay`/`plateau`/`diverge`）、`residuals.equations/start/end`、`convergence`、`forces`、`moments`、`yplus`、`transient`（`time_step_s`/`inner_iterations`/`start_time_s`）、`restart`、`timing`（`per_iteration_ms`/`first_message_delay_s`）、`events`（`step_error`/`divergence`）、`omit_first_configured`/`omit_zones`、`zones`、`mesher` 夹具等。

> 注意：`solve.stall_timeout_sec` 在配置层为整数秒；测试超时场景请显式设为 `1`（默认 300s 不会在 2s 延迟内触发）。

## 6. 数据隔离与真实性标识

### 6.1 隔离

- 开发脚本/CI 使用独立的 `CFDAUTOPIPE_DATA_ROOT`、`CFDAUTOPIPE_JOB_STORE_DIR`、`CFDAUTOPIPE_JOB_FOCUS_FILE`、`CFDAUTOPIPE_MEMORY_DB`、`CFDAPIPE_FLUENT_LOCK`，均位于 `.tmp/`（已被 `.gitignore` 忽略）。
- `memory.record_run` 尊重 `CFDAUTOPIPE_MEMORY_DB` / `CFDAUTOPIPE_DATA_ROOT`，模拟记录带 `simulated: true`、`backend: "fake"`、`scenario`；`list_runs(include_simulated=False)` 或 `simulated_only=True` 可过滤/筛选。
- 未设置环境变量时，`memory` 默认路径仍为 `projects/results_db.json`（向后兼容）；fake 运行不会主动写入该真实库，除非用户显式把隔离变量指向那里。
- 测试与开发默认不写真实 `data/`、`projects/`；占位网格/报告产物按运行目录落在临时/输出目录。

### 6.2 标记位置

| 产物 | 标记 |
|---|---|
| 调用结果 dict | `simulated: true`、`backend: "fake"`、`scenario: "..."`、`provenance: {backend: "fake", simulated: true, scenario: "..."}`、成功时 `status: "simulated"` |
| 结果快照 `*_result_snapshot*.json` | 顶层 `simulated: true`、`backend: "fake"`、`scenario`；`provenance.backend="fake"`、`provenance.simulated=true`；`solver.version="fake-dev"`；`quality.caveats` 含 `simulated_run`（severity `major`），因此 `quality.status` 不会为 `PASS` |
| 残差元数据 `*_residuals.meta.json` | `simulated: true`、`backend: "fake"`、`scenario` |
| CLI `*.result.json` / 控制台 | `simulated: true`、`backend`、`scenario`；控制台打印 `simulated: true (... 模拟运行，非真实求解)` |
| 传统报告 `report.py`（Markdown/DOCX） | 头部醒目 `模拟运行（非真实求解）` / `SIMULATED RUN` 引用块 |
| `report-export`（Markdown/DOCX + manifest） | 报告头部模拟标识；manifest `simulated: true`、`simulated_cases`；上下文状态 `WARN`，警告文本含 `simulated_run` |
| WebUI | 运行区顶部显示 `🧪 模拟运行模式（fake backend · scenario=...）` 横幅；结果摘要显示模拟标识；`run.json`/`result.json` 与 `run_view.summarize_run` 返回 `simulated` |
| 运行历史 `memory` / 工作台 | 条目带 `simulated/backend/scenario`；工作台/ MCP `list_runs` 返回这些字段 |
| 工作台进度 job store | `job_finished.outcome.simulated=true`，并写入 `GENERIC_RUN_SIMULATED` 警告事件 |
| 网格记录 | fake 网格报告/历史记录带 `simulated: true` |

真实后端的既有字段与值不变：真实快照不包含 `simulated` 与 `provenance.backend`，既有测试契约保持兼容（读取时把缺失视为非模拟）。

## 7. WebUI 与 MCP

### 7.1 WebUI

```powershell
python scripts/dev_env.py --webui
```

- 页面顶部显示模拟运行横幅（来自 `solver_backend.select_backend`）。
- 点击“运行此配置”时，WebUI 将解析到的后端通过 `--backend` 传给子进程（`webui/runner.py` 的 `build_command/start_yaml_run`），并继承隔离环境变量。
- 子进程内的 `service.execute` 经 `solver_backend.launch_session` 使用 fake 会话，事件流、步骤条、终端日志、报告和结果卡片走真实生产代码路径。
- “⏹ 强制终止”仍由 `procguard.terminate_tree(子进程 pid)` 终止子进程树，状态记为 `cancelled`（区别于失败）；fake 场景 `cancelled` 提供可观察的长耗时迭代用于验证。
- “提取边界 / 读取反射快照 / 打开 Fluent 原生界面”的启动点已统一走后端接口；fake 下返回最小 settings/setup 树和默认/夹具边界，用于界面调试。“打开原生界面”在 fake 下不会打开真实 Fluent 窗口。

### 7.2 MCP

```powershell
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"
$env:CFDAUTOPIPE_MCP_ALLOW_ANY = "1"   # 仅本地开发放宽路径白名单；生产请用 CFDAUTOPIPE_MCP_ROOTS
python -m cfdautopipe.mcp_server --list-tools
```

- `run_case` 调用 `service.execute`，fake 下返回结构包含 `simulated: true`、`backend: "fake"`、`scenario`。
- `CFDAUTOPIPE_MCP_DISABLE_HEAVY=1` 等既有限制保持不变；`list_runs` 返回 `simulated/backend/scenario` 字段。
- MCP 为可选 extra：未安装 `mcp` 时，相关测试显式跳过。

## 8. 测试与分层

测试文件为独立脚本，`scripts/run_all_tests.py` 以子进程执行并输出 `output/test_run.json`。

```powershell
# 默认层：unit + fake-integration，4 路并发
python -u scripts/run_all_tests.py --jobs 4

# 分类查看/筛选
python -u scripts/run_all_tests.py --list
python -u scripts/run_all_tests.py --layers unit --jobs 4
python -u scripts/run_all_tests.py --layers unit,fake-integration --jobs 4
python -u scripts/run_all_tests.py --layers real-solver --include-real --jobs 1 --timeout 1800
```

- **层级标记**：测试文件开头可写 `# layer: unit` / `# layer: fake-integration` / `# layer: real-solver`（默认 `unit`）。未请求的层记录为 `skip`（原因 `layer not selected`），不计失败。
- **显式跳过**：`tests/_harness.py::skip(reason)` 打印 `SKIP: ...` 并以退出码 **77** 退出；运行器把 77 记为 `skip`（`reason` 保存在 `tail`），不计失败。缺少 `pyvista`/`ansys`/`mcp` 等可选依赖用此约定。
- **结果记录**：`output/test_run.json` 保留既有字段（`when/python/timeout_s/delta/total/pass/fail/timeout/elapsed/results`），新增 `skip`、`layers`、`jobs`，每条结果带 `layers` 与 `status: pass|fail|skip|timeout`。
- 新增 fake 测试：
  - `tests/test_fake_backend_resolution.py`：后端解析、别名、优先级、默认安全（`auto` 不返回 fake；无 ANSYS 返回 `need_install`）、runner 参数。
  - `tests/test_fake_backend_session_contract.py`：会话表面、全计划步骤、残差解析、力/矩/y+、反射快照、瞬态 force history。
  - `tests/test_fake_backend_scenarios.py`：场景矩阵（收敛/缓慢/发散/步骤错误/超时/缺失 zone/瞬态/restart/仅几何）。
  - `tests/test_fake_backend_e2e.py`：CLI `--backend mock`、WebUI 子进程成功/终止、报告/export、运行摘要。
  - `tests/test_fake_backend_isolation.py`：数据隔离、provenance、快照兼容、门控回归。
  - `tests/test_fake_backend_mcp.py`：MCP fake/重工具门控/运行历史。
  - `tests/test_real_solver_contract.py`：`real-solver` 层，无 ANSYS 时显式跳过。

离线测试基线在无 ANSYS、无 PyVista 的机器上应为 `fail=0`，可选依赖/真实求解器用例记为 `skip`。

## 9. 性能基准

```powershell
python scripts/bench_offline_pipeline.py --iterations 2000
```

输出 `output/bench_offline.json`，包含合成残差 transcript 解析、快照构建+写入、报告渲染耗时；输入确定性、不提交基准产物。用于残差解析/快照/报告优化的前后对比（建议固定机器与迭代数）。

## 10. CI/CD

- `.github/workflows/ci.yml`：日常门禁，仅安装核心 + `dev` extra，不安装 ANSYS。
  - `static-checks`：编译检查 + `scripts/validate_problem_library.py --ci --json`。
  - `unit-tests`：Windows/Linux × Python 3.10/3.12，执行 `unit` 层。
  - `fake-integration`：Windows/Linux Python 3.12，执行 `unit,fake-integration` 层。
  - `package-smoke`：`cfdautopipe --version`、`demo --offline`、`dev_env.py --print`。
- `.github/workflows/real-solver-contract.yml`：独立周期/手动任务，跑在带授权 ANSYS 的自托管 runner（`runs-on: [self-hosted, ansys]`，按组织实际调整），执行 `real-solver` 层；可用 `smoke_yaml` 输入运行完整真实冒烟。发版前必须执行并留档。
- 外部 action 固定到经核实的 commit SHA；升级前需按 `.github/workflows/README.md` 复核；组织未启用 Actions 时可本地运行同样命令。

## 11. 真实 Fluent 发版前检查清单

fake 后端不能替代真实 Fluent 契约验证。发布前在带授权 ANSYS 的机器上至少完成：

1. 安装 `.[ansys]`（含验证过的 `ansys-fluent-core==0.42.1`）、`.[prime]`、`.[report]`、`.[dev]`，确认 `python -c "import ansys.fluent.core"` 成功。
2. 运行 `python -u scripts/run_all_tests.py --layers real-solver --include-real --jobs 1 --timeout 1800`，并单独运行 `tests/test_webui_gui_launch.py` 的 ANSYS 枚举检查（无 ANSYS 时该文件以 skip 记录）。
3. 选择一个已审阅的真实 case YAML，在**不设置任何 fake 环境变量**的情况下执行：

   ```powershell
   $env:CFDAUTOPIPE_REAL_SMOKE_YAML = "path\to\real_case.yaml"
   python tests/test_real_solver_contract.py
   ```

   或直接 `python -m cfdautopipe run path\to\real_case.yaml --backend pyfluent`，核对：
   - 成功/失败门控与 `_verified` 语义未被放宽；
   - 残差、力/矩/y+、快照、报告与基线版本一致；
   - 真实快照不出现 `simulated` / `provenance.backend=fake`；
   - 真实数据仍写入真实数据目录（未被开发隔离变量误指向）。
4. 对改动过的真实启动/应用路径（`service.solve._apply_*`、`tools.apply_plan`、`fluent_mesh`、`prime_mesh`、`mesh_advisor`、`results.py`、`post/export_worker`、`webui/app`、`b1_runner`）做至少一次 GUI/无 GUI 冒烟，保留日志与变更点对照。
5. 确认未安装 ANSYS 的普通机器默认路径仍返回 `need_install`，且 `auto` 不触发 fake；`demo --offline` 行为不变。
6. 在 PR/发布说明中附上真实冒烟日志位置与结果摘要（不提交受限数据/大二进制）。

## 12. 常见问题

- **`unknown fake scenario ...`**：检查 `CFDAUTOPIPE_FAKE_SCENARIO` 或场景文件名，可用 `available_scenarios()`/查看 `cfdautopipe/testing/scenarios/`。
- **默认 `run` 返回 `need_install`**：这是默认安全行为；开发调试请显式 `--backend fake|mock` 或设置 `CFDAUTOPIPE_SOLVER_BACKEND=fake`。
- **测试被标记 `skip`**：查看 `output/test_run.json` 中该条目的 `tail`；缺少 `pyvista`/`ansys`/`mcp` 等可选依赖时属于设计内跳过。
- **超时场景未触发**：`solve.stall_timeout_sec` 为整数秒，测试请设为 `1`；fake `timeout` 场景首条输出延迟 2s。
- **模拟结果不能导出真实图片**：fake 后端不执行真实 Fluent EnSight/场抽取，`post/export_worker.py` 返回明确跳过提示；请使用真实后端做图像验证。
