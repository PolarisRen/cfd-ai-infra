# STAR-CCM+ 2306 通用驱动（第一阶段）

状态：第一阶段实现完成（2026-12-26）。目标是用**一个 Python 通用驱动 + 一个配置驱动的
Java 宏 + 一份普通 CFDAutoPipe YAML** 跑不同外流算例，而不是一个算例一个宏。
旧的球体专用用户路径 `solver: starccm`（`examples/starccm_sphere_3d.yaml`、
`cfdautopipe/starccm_sphere.py`、`starccm_assets/sphere_e2e/`）**保持不变**；通用驱动是
`geometry.parametric.starccm_generic` 的显式 opt-in。

> 所有真实短跑都是**工程路径 smoke**：自建/内置粗网格、低迭代预算，不能当作验证级 CFD、
> 网格无关性结论或工程签审依据。是否收敛以宏写出的 `macro_summary.json` /
> `run_summary.json` 的 `converged` 与残差/力历史为准。

## 1. 组件与文件

| 组件 | 位置 | 作用 |
|---|---|---|
| Python 通用驱动 | `cfdautopipe/starccm_generic.py` | YAML 校验、plan/preflight、job_config 生成、审批门、headless 启动与 Job Object/timeout 监督、JSON 事件/历史解析、重开读回校验、run_lifecycle/结果/记忆登记 |
| 通用配置驱动宏 | `cfdautopipe/starccm_assets/generic/macros/StarCCMGenericMacro.java` | 读 `job_config.json`：STL 导入→区域→物理/材料→边界→Resurfacer/Trimmer/Prism 网格→报告→分块求解→保存 `.sim`，写事件/进度/历史/摘要/结构化错误 |
| 通用读回宏 | `cfdautopipe/starccm_assets/generic/macros/StarCCMGenericReadbackMacro.java` | 在**新 STAR-CCM+ server** 重开 `.sim`（只读），按 job_config 的 region/边界/报告名读回，写 `readback_summary.json` |
| 通用资产 | `cfdautopipe/starccm_assets/generic/inputs/cylinder_domain.stl` | 自建 3D 薄片圆柱 STL（由内置圆柱几何生成，供 `builtin_shape: cylinder_external_thin3d` / 示例路径使用） |
| 示例 YAML | `examples/starccm_generic_sphere.yaml`、`examples/starccm_generic_cylinder.yaml` | 同一驱动+同一宏的两个算例：球（SST，内置 shape）与圆柱（层流，STL 路径） |
| 离线测试 | `tests/test_starccm_generic_driver.py` | 配置/支持矩阵/fail-closed、plan/preflight、审批/超时/进程树清理、fake 宏事件与完整流程、球/圆柱/续算/只读读回、旧路径兼容 |

两个宏内**没有**写死 `sphere_wall` / `fluid_domain_v2` / `cylinder_domain` / 报告名 /
入口速度等算例常量；它们只读 `job_config.json`。`job_config.json` 由 Python 在 run 目录中
生成（`schema: starccm.generic.job_config.v1`），并随 run 快照归档。

## 2. 入口与集成（最少侵入）

- `cfdautopipe/preflight.py::run_ready(cfg)`：`solver: starccm` 且有 generic 标记时调用
  `starccm_generic.preflight`，否则仍走 `starccm_sphere.preflight`。
- `cfdautopipe/service/solve.py::execute(cfg, ...)`：`starccm` 路由按
  `starccm_generic.is_generic_case(cfg)` 分派；审批/结果摘要/记忆仍走原来的共享路径。
- `cfdautopipe/cli.py`：`cfdautopipe dry-run <yaml>` 自动分派到通用 plan/preflight
  （只读，不启动求解器）；`cfdautopipe run` / `approve-run` 通过 service + run_approval 生效。
- MCP `run_case`：不需要专门的新工具；`solver: starccm` + generic YAML 会经同一
  service.run_case 路由。未确认时返回 `status="approval_required"` + `plan`/`preflight`
  且 `heavy_started=false`、不创建项目 run/job store；批准后返回 `job_id` / `run_id` /
  `run_dir` / forces / `stop_reason` / `readback_ok` / `starccm_summary` 等字段。
- `mcp_server.py` 未修改（其 deliverable hash 测试保持通过）。

## 3. 支持矩阵（第一阶段）

### 3.1 已支持并经过真实 STAR-CCM+ 2306 短验证

| 能力 | 取值 | 说明 |
|---|---|---|
| 维度/时间 | `dimension: 3d`、`fluid.time: steady` | 其他值 fail-closed |
| 流模型 | `fluid.model: pressure-based`（宏内 `SegregatedFlowModel`） | 仅此一种 |
| 材料 | 单组分常密度气体 `SingleComponentGasModel + ConstantDensityModel` | 密度/粘性来自 `fluid.density` / `fluid.viscosity` |
| 湍流 | `fluid.viscosity_model: laminar` 或 `k-omega-sst` | SST 同时启用 RANS + KOmegaTurbulence + SstKwTurbModel + KwAllYplusWallTreatment；入口缺省 TI=0.01、TVR=10 |
| 几何输入 | `input.builtin_shape: sphere_external` / `cylinder_external_thin3d`，或 `input.stl: <path>` | STL 以 `OneSurfacePerPatch` 导入（单位 m，tessellation tolerance 1e-5） |
| 区域 | 单区域（导入产生）；`region: <name>` 可显式选择 | 多区域且未指定/仍有歧义时 fail-closed |
| 网格 | `operations` 为 `resurfacer` / `trimmer` / `prism` 的非空子集 | 按 canonical 顺序创建 `AutoMeshOperation`；`base_size_m`；`prism.{layers,total_thickness_m,stretching}`。代码允许子集，但真实短验证只覆盖了三者全选 + Prism 参数 |
| 边界（按 STL patch 名批量） | `velocity-inlet`、`pressure-outlet`、`wall`（no-slip）、`symmetry` | 入口：速度大小（沿边界法向流入；v1 只接受 +x 法向的 x-min 入口）+ SST 湍流强度/粘性比；出口：静压；类型映射到 `InletBoundary`/`PressureBoundary`/`WallBoundary`/`SymmetryBoundary` |
| 报告 | `ForceReport`（力 N）与 `ForceCoefficientReport`（CD/CL/Cz 向量） | 名称/参考面积/密度/速度可显式配置；省略 `reports` 时由 `results.forces` + `results.reference` 派生 |
| 求解预算 | `solve.max_iterations`、`solve.convergence.chunk_iterations / residual_target / force_rel_tol / force_window_chunks / max_wall_ms / solver_timeout_s / readback_timeout_s / realtime` | 分块 `SimulationIterator.run(n, true)`；每块写历史/事件并检查残差+主 CD 相对极差；`-np 1`，最多 1 核 |
| 已有 `.sim` | `input.sim` + `continue: true`（续算、另存新 `.sim`）；或 `readback_only: true`（只读读回，不求解） | `continue` 保留原 sim 的设置，YAML 的 physics/boundaries/reports 作为读回校验预期；`output.sim_file` 不能覆盖已存在文件 |
| 输出 | `output.sim_file` | `macro_setup.json` / `macro_summary.json` / `force_history.json` / `events.jsonl` / `live_status.json` / `readback_summary.json` / `readback_check.json` / `run_summary.json` / `artifact_manifest.json` 等由驱动固定命名 |

### 3.2 明确未支持（校验/宏阶段 fail-closed）

- 物理：理想气体（`fluid.custom.density_model: ideal-gas`、`physics.compressible: true`）、
  density-based、transient、能量/辐射/多相/重力、除 laminar 与 k-omega-sst 以外的湍流模型。
- 网格：`boi`、`sizing`（局部加密列表）、`wtm`（薄壁/壁厚网格）、多面体/四面体等其他 mesher；
  只接受上述三种操作的子集。
- 边界：mass-flow-inlet/outlet、outflow、pressure-far-field、滑移/移动壁面等；入口方向 v1 不设置
  方向条件（2306 的 inlet BoundaryValues 上 `FlowDirectionOption` / `FlowDirectionProfile` 条件
  不存在，真实短跑已确认），只使用已验证的“沿边界法向流入”默认行为；显式 `direction` 只接受
  +x（单位向量，例如 [1,0,0] 或 [2,0,0]），其他方向以 `unsupported_inlet_direction` fail-closed。
- 报告：仅 ForceReport / ForceCoefficientReport；残差通过 `ResidualMonitor` 读取。不含力矩、
  表面/体积场导出、VTK/云图；`results.reference` 的 drag/lift/moment 轴若填写必须是 x/y/z。
- 多区域有多区域歧义时不自动推断：必须显式 `region`，且其余物理/网格/报告仍按单区域假设。
- 一个 YAML 只对应一个输入几何/一个仿真状态（没有参数扫描/批处理/优化循环）。

遇到以上不支持项会在 Python 校验阶段给出 `GenericConfigError(code, message)`（preflight
`ok=false`，不启动求解器）；若宏运行时遇到意外 API/状态问题，会写 `macro_error.json`
（`{code, stage, message, exception}`）与 `CFDAUTOPIPE_GEN_ERROR*` 标记并以非零退出，
Python 将失败原因原样保留到失败结果中。读回不一致会让 run 失败（不把不一致的读回当成功）。

## 4. 如何写一个新 YAML

以 `examples/starccm_generic_sphere.yaml` / `..._cylinder.yaml` 为模板：

```yaml
name: my_case
solver: starccm                # 必须
dimension: 3d                  # 仅 3d
mesh_mode: manual
geometry:
  units: m                     # 仅 m
  reference_length: 1.0
  domain_type: with_farfield
  parametric:
    starccm_driver: generic    # 可选；存在 starccm_generic 块也会被识别
    starccm_generic:
      schema: starccm.generic.case.v1
      project: my_project      # run_lifecycle 项目名（projects/<project>/runs/...）
      input:
        stl: ../path/to/domain.stl     # 或 builtin_shape / sim
        # part_name: <STL 导入 part 名>  # 缺省 = STL 文件 stem
      mesh:
        operations: [resurfacer, trimmer, prism]
        base_size_m: 0.05
        prism: {layers: 4, total_thickness_m: 0.008, stretching: 1.2}
      reports:                  # 省略时由 results.forces + results.reference 派生
        force: [{name: MyForce, boundary: my_wall}]
        coefficient:
          - {name: MyCoefficient, boundary: my_wall,
             reference_density: 1.0, reference_velocity: 1.0, reference_area_m2: 1.0}
      output: {sim_file: my_case.sim}
fluid:
  model: pressure-based
  viscosity_model: laminar     # 或 k-omega-sst
  time: steady
  density: 1.0
  viscosity: 0.01
  energy: false
boundary:
  boundaries:
    my_inlet: {type: velocity-inlet, magnitude: 1.0, direction: [1.0, 0.0, 0.0]}  # v1: +x 入口
    my_outlet: {type: pressure-outlet, gauge_pressure: 0.0}
    my_wall: {type: wall}
    my_far: {type: symmetry}
solve:
  max_iterations: 200
  convergence:
    chunk_iterations: 20
    residual_target: 0.0001
    force_rel_tol: 0.001
    force_window_chunks: 4
    max_wall_ms: 240000
    solver_timeout_s: 300
    readback_timeout_s: 150
    realtime: true
results:
  forces: [my_wall]
  reference: {velocity: 1.0, density: 1.0, area: 1.0, length: 1.0}
output_dir: "../projects/my_project"
```

要点：

- `geometry.parametric.starccm_generic.input.stl` 的相对路径先按 YAML 所在目录解析，再按仓库根/
  当前目录；`builtin_shape` 使用内置 STL。
- 边界名就是 STL patch 名，必须与该 region 的 boundary 名完全一致；缺失会在宏里
  `boundary_not_found` 失败并列出可用名。未在 YAML 声明的额外边界保留求解器默认类型并在
  setup 的 `unlisted_boundaries` / warnings 里记录。
- 入口湍流参数 `turbulence_intensity` / `turbulent_viscosity_ratio` 只在 `k-omega-sst` 下有效
  （缺省 0.01 / 10.0）；层流下填写会被拒绝。
- `direction` 在 v1 仅供一致性声明/初始速度推导：只接受 +x 方向（缺省 [1,0,0]），求解器沿入口
  面边界法向流入；入口面必须位于 x-min（外法向 +x），其他方向/入口面会在校验阶段被拒绝。
- `results.forces` 同时在未显式配置报告时用于派生报告名（`<boundary>Force` /
  `<boundary>Coefficient`）。
- 续算/只读读回：把 `input` 换成
  `{sim: <existing.sim>, continue: true}` 或 `{sim: <existing.sim>, readback_only: true}`；
  其余 physics/boundaries/reports/mesh 作为读回预期保留。`continue` 时 `--max-iterations`/
  `solve.max_iterations` 是“本次追加”的迭代数（`iteration_offset` 记录续算起点）。
- 不要在本机路径/日志/文档中写许可证值或私有路径；plan/preflight 公开字段不含本机绝对路径。

## 5. 预检 / 审批 / 超时 / 许可 / 进程监督

1. **plan / preflight 只读**：`SG.plan(cfg)` / `SG.preflight(cfg)`（CLI `dry-run` 自动使用）
   不写文件、不启动求解器、不联系许可服务；检查可执行文件（`<STARCCM_HOME>/star/bin/starccm+.bat`）、
   宏/输入资产存在与 sha256、磁盘、预算范围、输入/物理/边界支持矩阵。
2. **用户确认 + 审批**：`starccm_generic.run_case(cfg, approval=None)` 只返回
   `status="approval_required"` + plan/preflight，`heavy_started=false`、`run_registered=false`；
   不创建 run 目录、不写 job store、不注册记忆。审批由现有 `run_approval`
   （CLI `approve-run` / `approve=True, approved_by=...` / MCP）创建，绑定 YAML sha256、
   有效配置 sha256、项目输出目录与预算（`max_iterations`、`stall_timeout_sec`、
   `mesh_stage_timeout_sec`、`timeout_s`）。预算/配置被改动后审批会 `approval_rejected`。
3. **审批超时**：审批 scope 的 `budget.timeout_s` 必须在 10..3600 s；实际每个 STAR-CCM+
   进程超时 = `min(phase_timeout_s, approved_timeout_s)`（求解阶段用 `solver_timeout_s`，
   读回阶段用 `readback_timeout_s`）。
4. **进程监督**：所有 STAR-CCM+ 子进程走共享 `_run_bounded`（`starccm_sphere.py`）：
   Windows Job Object `KILL_ON_JOB_CLOSE`、超时 `TerminateJobObject`、stdout/stderr 原始字节 +
   文本写入文件、进展回调；始终 `-np 1`（不超过 1 核）。超时被记录为 `timed_out=true`，run 失败
   并保留日志/部分产物；测试覆盖了子进程+孙进程在超时后被终止。
5. **许可**：预检只检查许可环境变量是否设置/安装目录是否有 `license.dat` 线索（不记录值、
   不查询许可服务）；真正的 checkout 只在运行时由 STAR-CCM+ 日志确认，许可不可用会使求解
   失败并保留 stderr/stdout。
6. **生命周期**：批准的运行通过 `run_lifecycle` 创建 `projects/<project>/runs/<timestamp>_generic_<mode>`，
   写 job store 事件/heartbeat/stage/progress，自动同步 `force_history.json` 的力/残差样本，
   结束时写 `result.json` 并把新结果**追加**到结果注册表/记忆（旧条目不改写）。失败/超时记录为
   `success=false`。UI 可选：realtime 时轮询现有 `/api/jobs/<job_id>` 并把快照写到
   `ui_live_observations.json`（UI 未启动时不影响 run，只记录 `ui_error`）。这是正常用户运行
   的行为；本任务的离线测试与短验证脚本一律走隔离沙箱，不向实时 job store/registry 写入
   smoke 数据（见第 6、8 节）。

## 6. 运行命令

```bash
# 只读：校验 + 预检 + 计划（不启动）
.venv/Scripts/python.exe -m cfdautopipe dry-run examples/starccm_generic_sphere.yaml

# 审批（绑定 YAML/预算），再执行
.venv/Scripts/python.exe -m cfdautopipe approve-run examples/starccm_generic_sphere.yaml \
    --out projects/starccm_generic_smoke/sphere.approval.json --approved-by user --timeout-s 900
.venv/Scripts/python.exe -m cfdautopipe run examples/starccm_generic_sphere.yaml \
    --approval-file projects/starccm_generic_smoke/sphere.approval.json
```

MCP 侧用同一 `run_case(yaml_path=..., reference_length=..., approve=True, approved_by=...,
max_iterations=..., timeout_s=...)`；`solver: starccm` + generic YAML 自动进入通用驱动。
内部短验证使用独立脚本与隔离沙箱（project_root / job_store / data_root / registry 均指向临时
或专用目录），不写默认工作台的 `projects/`、`data/job_progress`、`projects/results_db.json`；
相关脚本、归档与结果属于内部验证记录，不随公开仓库分发。公开仓库的离线测试全部使用临时目录的
project_root / registry / data_root / job_store_dir（`run_case` 提供可选 `job_store_dir` 透传参数），
不会出现在工作台默认列表里，也不会启动真实 STAR-CCM+。

## 7. 与旧路径/骨架的关系

- `starccm_sphere.py`（旧用户路径）：完全保留；`examples/starccm_sphere_3d.yaml` 无 generic
  标记，继续走专用球体宏 `SphereE2EMacro.java` / `SphereReadbackMacro.java`。其测试
  `tests/test_starccm_user_path.py` 仍全套通过。
- `starccm_adapter.py` / `starccm_macro.py` / `starccm_output.py`：分别是离线能力探测/计划、
  离线宏预览与日志解析骨架；通用驱动不使用它们，也不改变它们的默认行为/公开契约。
- `starccm_real_driver.py`：只做最小 headless 契约验证，不参与通用算例路径，保持原样。
- `case_inspect.py` / `run_lifecycle.py` / `run_approval.py`：原样复用，没有为通用路径新增审批
  类型或改写生命周期语义。
- 旧结果目录、旧注册表条目、知识库与公开 UI 契约未修改；真实短验证只使用新项目名并写入隔离
  沙箱或临时目录，不污染默认工作台列表。内部验证的归档位置与清理记录不随公开仓库分发。

## 8. 真实环境短验证摘要（内部记录，不随公开仓库分发）

内部在 STAR-CCM+ 2306 环境中用同一通用驱动与 `StarCCMGenericMacro.java`（`-np 1`）做过有限
工程路径 smoke：覆盖球体 `new`、薄片圆柱 `new`、球体重开 `continue` 与仅重开 `readback`。这些
运行仅用于确认配置生成、宏启动、日志/读回解析与生命周期衔接可执行；**均未达到求解收敛，不是
验证级结果**。原始 `job_id`、归档目录、逐次结果 JSON、完整运行日志与清理记录属于内部验证记录，
不随公开仓库分发；公开仓库只保留离线 fake-runner 与硬编码 fake readback 测试。

短验证中发现并修复的两个 STAR-CCM+ 2306 API 细节（通用驱动已包含对应处理）：

1. inlet 边界（设为 `InletBoundary` 后）的 `BoundaryValues` 上没有 `FlowDirectionOption` /
   `FlowDirectionProfile` 条件，设置会抛 `NeoException: Condition not found in ConditionManager`。
   → 不设置入口方向条件，只支持沿边界法向（+x 的 x-min 入口）流入；其他方向在配置校验阶段
   `unsupported_inlet_direction` 失败关闭（fail-closed）。
2. `ReportManager.getReport(name)` 对不存在的报告名**抛异常**而不是返回 null（新算例首次创建
   报告时触发 `report_setup_failed`）。→ 增加 `findExistingReport`（try/catch → null），
   新建时跳过预查，续算缺报告时返回结构化 `report_not_found`。

内部早期 API 调适失败记录未计入上述摘要，且不随公开仓库分发。

## 9. 已知限制与剩余风险

- 物理/网格覆盖范围是“已实测子集”，不是完整 STAR-CCM+ 建模器；理想气体、其他湍流模型、
  BOI/sizing/WTM 等需后续在 2306 真机上逐项验证后再启用。
- 入口方向：v1 不设置 STAR 方向条件，只支持已验证的 +x 法向 x-min 入口；斜置/多入口面或非 +x
  方向需后续查清 2306 的方向条件 API（`FlowDirectionProfile`/`FlowDirectionOption`/
  `InletVelocityOption` 在 2306 上的注册方式）并真机验证后再放开，当前 fail-closed。
- `continue` 只保留原 sim 设置；若想改物理/边界/网格请新建 run 或后续增加“修改已有 sim”
  阶段。`continue` 的读回会把原 sim 的 mesh/physics/边界与 YAML 预期对比，不一致即失败。
- 读回校验覆盖 iteration、mesh 计数/设置、物理标志、材料、边界类型、入口/出口值、报告存在
  与数值一致性；不解析场数据、不做网格质量/收敛性证明。
- 多区域：只允许单选区/显式 `region`；跨区域边界名同名时读回映射可能歧义（第一阶段不使用）。
- 结果力/系数来自 `ForceReport` / `ForceCoefficientReport` 的 solver 报告值；参考量约定
  drag=x、lift=y、side=z。短跑/粗网格数值不具验证意义。
- 真实运行依赖本机 STAR-CCM+ 2306 安装与许可；CI 离线测试用 fake 宏进程替换
  `_run_bounded`，不证明 Java 运行路径（Java 宏已用 2306 API jar 做 `javac` 编译检查，
  真实短跑见第 8 节）。
- `cfdautopipe/starccm_assets/generic/inputs/cylinder_domain.stl` 是自建薄片圆柱 STL 的副本；
  与 Fluent 主交付网格/官方教程无关，不应当作验证数据。

## 10. 未来持久服务 / Python API 迁移点

- **任务契约已独立**：`generic_params(cfg)` → `build_job_config(...)` → `job_config.json`；
  宏只依赖该 JSON + cwd 文件约定（`macro_*.json`、`force_history.json`、`events.jsonl`、
  `live_status.json`、`readback_summary.json`）。持久服务/远程 worker 可以直接把这套 JSON
  契约放到任意隔离工作目录，无需改宏。
- **执行器可替换**：`run_case` 中启动/监督部分集中在 `_run_bounded` 调用与回调
  （`on_line`/`rb_line`/`tick`）；迁移到队列 worker 时替换这一层即可，进度/事件解析
  （`read_events`、`force_history.json`、`live_status.json`）与读回比较
  （`compare_readback`）可原样复用。
- **审批/生命周期**：审批记录是 JSON + sha256 自校验，不依赖单进程；生命周期 job store 是
  磁盘事件流（`data/job_progress/<job_id>`），已适合被服务轮询。持久服务化时可把
  `projects/<project>/runs/<run>` 目录当作作业根，把 `job_config.json` / `events.jsonl` /
  `macro_error.json` 当状态接口。
- **后续扩展点**：宏内 `configurePhysics` / `configureMesh` / `prepareReports` 按支持矩阵逐步
  加模型（每个新模型都应先真实 2306 短验证再打开校验白名单）；理想气体需要新增
  `IdealGasModel` 分支与 readback 标志；BOI/sizing/WTM 需要新增 mesher 默认值设置与读回字段。
  Python 侧支持矩阵常量（`SUPPORTED_*`）与校验函数是唯一开关。
- **并行尺度**：当前固定 `-np 1` 且驱动按单作业串行监督；持久服务化后可在外层队列并发多个
  作业，但要保留每作业 Job Object 与审批/资源隔离，避免互相影响。
