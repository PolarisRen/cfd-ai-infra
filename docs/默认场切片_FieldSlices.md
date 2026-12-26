# 默认速度/压力场切片（`results.field_slices`）

> 状态（v1.7.1）：后端采样、进度投影、只读 API 与测试已实现；`RunLifecycle` adapter 与 STAR 显式 `not_sampled`/unsupported 状态已加入；**公开只读工作台 UI 已接入** `metrics.field_slices` 摘要、真实 PNG 与缺失空态（见 §5.2）；新增已完成旧 run 的只读最终导出回填（`final_export_backfill`）与 post-terminal 进度投影（见 §5.3）。
> 本文中的“真实环境采样”指在本地 Fluent 2025 R1 + PyFluent 0.42.1 环境只读重开已有 solved case/data 后采样；相关内部验证记录不随公开仓库分发，也不是求解收敛或验证级结论。

## 1. 默认规则

| 维度 | 默认切面 | 位置 | 默认变量 | 网格上限 |
|---|---|---|---|---|
| `2d` | 1 个全场 `xy_plane`（XY 面，法向 z） | z = 0（2D 域 z 包围盒中心；真实包围盒 `[-10,30]×[-15,15]×[0,0]` → 中心 `[10,0,0]`） | `velocity-magnitude` (m/s) + `pressure` (Pa) | 最长边 ≤ 96 |
| `3d` | 3 个过域中心的正交中面：`x_mid`（YZ 面）、`y_mid`（ZX 面）、`z_mid`（XY 面） | `[xc, yc, zc]`，各轴取真实域包围盒中心（实测算例 `x∈[-35,57]` → `x_mid at x=11`；`y_mid at y=0`；`z_mid at z=0`） | 同上 | 每面 ≤ 96×96 |

- **不配置即默认开启**：`results.field_slices` 缺省/`null`/`{}` 都会规范化为 `{"enabled": true, "variables": ["velocity-magnitude","pressure"], "max_grid": 96, "center": null, "planes": null}`（`cfdautopipe.field_slices.normalize_slice_config`，`SimulationConfig.from_dict` 载入时校验，非法值抛 `ConfigError`）。
- **中心来自真实数据**：默认读取 live Fluent 会话边界表面顶点包围盒（`center_source: fluent_surface_bounds`）；读不到时不猜坐标——显式 `unavailable` + `errors[stage=domain_bounds]`，或由用户配置中心。Fluent 顶点坐标单位为 m。
- **失败不编造**：单个面/变量不可用写 `status: unavailable/partial`、`values: null`、`reason`、`errors`；空格为 `null`；不补 0、不插值、不伪造 PNG。采样在终态 best-effort 执行，任何异常不会让求解失败。
- **旧任务不伪造**：没有 `field_slices` 事件的任务详情返回 `metrics.field_slices = {"available": false, "status": "not_sampled", "slices": [], "reason": "no_field_slices_event"}`；只有真实采样 JSON 才写 `field_slices` artifact/事件。

## 2. 配置覆盖/关闭

```yaml
results:
  field_slices:
    enabled: true                       # false = 完全关闭（不采样、不落盘、不伪造）
    variables: [velocity-magnitude, pressure]
    max_grid: 96                        # 8..96（硬上限 96，防止 JSON/PNG 爆炸）
    center: null                        # 或 [x, y, z]（2D 要求 z=0）；覆盖自动中心来源
    planes: null                        # null=按维度自动默认；或显式列表覆盖：
    # planes:
    #   - {id: wake_x, axis: x, position: 1.5}   # 位置省略 => 用 center 对应轴
    #   - {id: mid_y, axis: y}                   # axis 也接受 yz/zx/xy(-plane) 别名
```

- 允许的键仅 `enabled / variables / max_grid / center / planes`；未知键/类型错误/重复 id/2D 非 XY 面/2D 非零 z 在 YAML 载入即 `ConfigError`。
- 变量支持 `field_watch` 的全部别名：`pressure`、`x/y/z-velocity`、`velocity-magnitude`（优先读 Fluent 自己的 `velocity-magnitude`，缺失时由真实速度分量合成）、`vorticity-magnitude`（优先 `vorticity-mag`，否则由涡量分量合成）；2D 禁用 `z-velocity`。
- `presets/common_numerics.yaml` 已显式写入默认基线（继承该基线的场景/算例自动获得默认策略）；`enabled: false` 可逐算例覆盖关闭。

## 3. 采样与产物

实现：`cfdautopipe/field_slices.py`；接入点：`cfdautopipe/service/solve.py::run_fluent_plan`（求解/后处理完成、`sess` 关闭前的终态，Fluent 稳态与瞬态路径均覆盖）。

### 3.1 Fluent 采样路径（真实 API）

- **3D**：`sess.settings.results.surfaces.plane_surface.create("cfa_s_<id>")` → `child.method = "yz-plane"/"zx-plane"/"xy-plane"` → `child.x/y/z = position`；`sess.fields.field_data.get_field_data(SurfaceFieldDataRequest(data_types=[FacesCentroid], surfaces=[sname]))` 取面心坐标；`ScalarFieldDataRequest(field_name=..., surfaces=[sname], node_value=False, boundary_value=True)` 取面值（数量不匹配时回退节点/顶点，再不行该变量 unavailable）。
- **2D（Fluent 2025 R1 实测）**：`results/surfaces/plane-surface` 对象在 2D solver 中报 `api-checks-before-command-or-query: object is not active`（实际调用返回该错误；内部验证日志不随公开仓库分发）。因此 2D 默认采样求解器自带的全域 `interior*` 表面（实测 `interior:<...>`，包含全部内部网格面：187,477 面 / 63,235 顶点，包围盒与域一致）；若某个 2D case 没有 interior 表面，则仍尝试 plane_surface，再失败则显式 `unavailable`。`surface_kind` 记录 `interior_surface` 或 plane 面；`sampling_source` 记录在 slice 上。
- **分箱/降采样**：真实网格面心（或节点）坐标投影到该面 u/v 轴，按维度/纵横比取 `nx×ny`（每边 ≤ `max_grid`）；当真实样本数少于网格箱数时自动缩小网格（避免大部分箱为空）。每个箱的值 = 落入该箱的真实有限样本均值；没有样本的箱 = `null`。`min/max/mean` 由真实原始有限样本计算；另记 `sample_count`、`binned_count`、`nonfinite_count`、`geometry_mode`、`surface`、`surface_kind`。
- **面坐标轴约定**：`x_mid`（法向 x）`u=y, v=z`；`y_mid`（法向 y）`u=x, v=z`；`z_mid`（法向 z）`u=x, v=y`；`xy_plane` 同 z 面。`values[j][i]` 中 `j` 沿 v（v_min 在 j=0）、`i` 沿 u（u_min 在 i=0）；`grid.u`/`grid.v` 是箱中心坐标（单位 m）。
- **PNG**：Pillow 直接由分箱网格渲染（蓝→青→绿→黄→红，白=空箱，含简单标题/min/max/色条；无 matplotlib 依赖）；可选依赖缺失时 JSON 仍写、`png: null` + `png_reason`。

### 3.2 产物与数据结构

`<output_dir>/<name>_field_slices.json`（`schema: "cfdautopipe.field_slices.v1"`，紧凑 JSON）顶层：

```json
{
  "schema": "cfdautopipe.field_slices.v1", "name": "...", "dimension": "2d",
  "policy": "default_2d_single_xy | default_3d_three_orthogonal | custom_planes",
  "status": "sampled | partial | unavailable",
  "variables": ["velocity-magnitude", "pressure"],
  "units": {"velocity-magnitude": "m/s", "pressure": "Pa"},
  "max_grid": 96, "center": [10.0, 0.0, 0.0], "center_source": "fluent_surface_bounds | config",
  "bounds": {"x": [-10.0, 30.0], "y": [-15.0, 15.0], "z": [0.0, 0.0]},
  "surface_unit": "m", "step": null, "time_s": null, "iteration": null,
  "sampled_at": "ISO...", "sampling_source": "pyfluent.fields.field_data.plane_surface_or_interior",
  "slices": [{
    "id": "xy_plane", "axis": "z", "normal": [0,0,1], "position": 0.0, "plane": "xy",
    "axes": {"u": "x", "v": "y", "normal": "z"}, "unit": "m",
    "status": "ok | partial | unavailable", "reason": null,
    "surface": "interior:... | cfa_s_xy_plane", "surface_kind": "interior_surface | plane_surface",
    "bounds": {"u": [umin, umax], "v": [vmin, vmax]},
    "nx": 96, "ny": 72,
    "grid": {"u": [...nx...], "v": [...ny...], "layout": "values[j][i] ..."},
    "variables": {
      "pressure": {"unit": "Pa", "available": true, "values": [[...]], "min": -0.80, "max": 0.59, "mean": -0.00075,
                   "sample_count": 187477, "binned_count": 13824, "aggregation": "...",
                   "png": {"file": "field_slices/real_2d_xy_plane_pressure.png", "sha256": "...", "bytes": 7088}},
      "velocity-magnitude": {"unit": "m/s", "...": "..."}
    },
    "sample_count": 187477, "binned_count": 13824
  }],
  "errors": [{"stage": "plane | scalar_field | domain_bounds | binning | png", "slice": "...", "variable": "...", "error": "..."}]
}
```

PNG 存 `<output_dir>/field_slices/<name>_<slice_id>_<var>.png`；`variables[var].png = {file, sha256, bytes}`。`result["files"]` 仅追加真实存在的 JSON 与 PNG 路径。`FieldSliceRecorder.public_summary()` 生成无 `values/grid`、无绝对路径的紧凑摘要（≤12KB；3D 三面实测 < 8KB）。

## 4. 进度事件与只读 API

不改 `metrics.fields`/`sample_batch.fields` 点探针历史；新增独立事件键与指标：

1. `GenericRunProgress.finalize(result)`（`cfdautopipe/run_progress.py`）读取 `result["field_slices"]` 摘要，把每个 PNG 复制到 `<job_store>/<job_id>/field_slices/`（重算 SHA-256 并与记录比对；文件名白名单、禁符号链接/越界/超 4MB），然后 `ProgressWriter.field_slices(payload)` 发 `type: "field_slices"` 事件。
2. 事件负载经 `_clean_slice_summary` 白名单/截断：只允许元数据、统计、相对 artifact 文件名与 `/api/jobs/<id>/field_slices/<safe>.png` URL；**不接受 values/grid**；无 slice 的 `sampled/partial` 摘要降级 `unavailable`，不伪造。
3. `job_progress.project_job_detail` 消费 `field_slices` 事件生成 `job.metrics.field_slices`：

```json
{
  "available": true, "status": "sampled", "enabled": true, "dimension": "2d",
  "policy": "default_2d_single_xy", "center": [10.0, 0.0, 0.0], "center_source": "fluent_surface_bounds",
  "bounds": {"x": [-10.0, 30.0], "...": "..."},
  "variables": ["velocity-magnitude", "pressure"], "units": {"velocity-magnitude": "m/s", "pressure": "Pa"},
  "slices": [{"id": "xy_plane", "axis": "z", "plane": "xy", "normal": [0,0,1], "position": 0.0,
              "status": "ok", "nx": 96, "ny": 72, "bounds": {"u": [...], "v": [...]},
              "variables": {"pressure": {"unit": "Pa", "available": true, "min": -0.80, "max": 0.59, "mean": -0.00075,
                                          "png": {"file": "field_slices/....png", "url": "/api/jobs/<id>/field_slices/....png",
                                                  "sha256": "...", "bytes": 7088}}}}],
  "errors": [], "artifact": {"file": "real_2d_field_slices.json", "sha256": "...", "bytes": 170142},
  "updated_at": "ISO..."
}
```

4. `GET /api/jobs/<id>` → `job.metrics.field_slices`（上述摘要；数值网格只在 `<output_dir>/<name>_field_slices.json`）。
5. `GET /api/jobs/<id>/field_slices/<file>.png`（`workbench_api.job_field_slice_png` + `Handler._send_png`）：只读、本地 bridge；校验 job id、文件名正则、非符号链接、真实路径在 job store 对应目录内、≤4MB、PNG 魔数；成功 `Content-Type: image/png` + `X-Content-Type-Options: nosniff` + `X-Content-SHA256`；缺失/非法一律 404，不泄露路径。
6. 旧任务/无事件：`metrics.field_slices = {available:false, status:"not_sampled", slices:[], reason:"no_field_slices_event", updated_at:null}`。

> 进程内 JSON 序列化深度：`job_progress._jsonable` 深度上限由 8 调到 12，以容纳 `job.metrics.field_slices.slices[].variables[].png.*` 多层结构（仍为有界深度）。

## 5. 真实环境采样摘要（内部记录，不随公开仓库分发）

内部在 Fluent 2025 R1 + PyFluent 0.42.1 环境做过只读重开采样验证：对已有 solved 的 2D 与 3D
case/data 读取场数据并采样，不迭代、不改源文件，前后对源文件做 SHA-256 与 mtime 校验。2D 默认
单 XY 全场面、3D 三个正交中面，中心来自真实表面包围盒；采样摘要、PNG/JSON 产物以及进度投影/
只读 API 的字段与 PNG 端点均按 §1–§4 契约工作。2D 首次尝试观察到 `plane-surface` 在 2D solver
报 `object is not active`，随后采用求解器自带全域 interior 表面路径（无合适表面时仍显式
`unavailable`，不伪造场值）。

原始 case/data 路径、job/run ID、归档目录、验证脚本与结果文件属于内部验证记录，**不随公开
仓库分发**；这些记录仅用于工程审计，不构成验证级结论。公开仓库的自动化验证依赖下述离线
fake-session 与合成夹具测试，不要求本机安装 Fluent 或 STAR-CCM+。

### 5.1 Runner 覆盖、adapter 与显式未采样状态

| Runner / 路径 | 默认场切片行为 | 公开验证方式 |
|---|---|---|
| `service.solve.run_fluent_plan`（通用 Fluent 新 runner，稳态/瞬态终态） | **自动采样**：关闭会话前调用 `FieldSliceRecorder.capture`，`result["field_slices"]` + `files`（JSON/PNG）→ `GenericRunProgress.finalize` 发布 | fake session 端到端 `test_run_fluent_plan_auto_samples_default_slices`；内部真实环境采样记录见本节摘要 |
| `run_lifecycle` 手动 Fluent 脚本（通用 adapter） | 脚本在退出/终态前调用 `capture_field_slices(sess)`；`RunLifecycle.finish` 合并 `field_slices` 摘要与 JSON/PNG 文件、发布 `field_slices` 事件 | fake session `test_lifecycle_fluent_capture_attaches_slices_and_api_metrics` |
| 其他 `RunLifecycle` Fluent 脚本未调用 capture | **不伪造**；`finish` 写 `status: "not_sampled"`, `driver: "fluent"`, `supported: true`, `reason: "runner_did_not_capture_field_slices"`，`slices: []`，无 PNG/URL | `test_lifecycle_fluent_without_capture_reports_not_sampled` |
| `starccm_generic.run_case` / `starccm_sphere.run_case`（经 `RunLifecycle`） | **不支持真实场切片**；`finish` 基于 `solver: starccm` 写显式 `status: "not_sampled"`, `driver: "starccm_generic" | "starccm_sphere" | "starccm"`, `supported: false`, `reason: "unsupported_starccm_field_slices"`, `slices: []`；无 PNG、无 URL、无伪图；`result.json`/`result["field_slices"]`/`/api/jobs/<id>` 的 `metrics.field_slices` 同步可见 | `test_lifecycle_starccm_reports_unsupported_not_sampled_without_fake_png`、`test_solver_driver_name_and_not_sampled_summary_contract` |
| `service.solve.run_fluent_real` 旧回退路径 | **尚未接入**；不伪造。后续可在 contour 导出之后、成功返回之前调用 `capture_runner_field_slices(cfg, sess, out_root)`，把产物并入 `files` 与返回摘要，并确保失败分支不宣称采样成功 | 当前版本未改动该路径 |
| `b1_runner.run_b1_trial`（PyFluentBackend + 自有进度记录） | **尚未接入**（结果/进度完成方式与 `RunLifecycle` 不同）；其 job 无 `field_slices` 事件时 API 仍显式 `status: "not_sampled", reason: "no_field_slices_event"`。后续可在 session 关闭前调用 `capture_runner_field_slices` 并把摘要/文件并入结果后再完成记录 | 当前版本保留显式未采样状态 |

STAR-CCM+ 2306 侧结论：现有仓库 Java 宏（`starccm_assets/generic/macros/StarCCMGenericMacro.java`、
`sphere_e2e/macros/SphereE2EMacro.java`）只导出 residuals CSV，没有 Scene / PlaneSection / Image /
field-function 导出代码；新增 3 个正交切面（2D 一个 XY 面）并导出真实速度/压力图需要新的 Java
API 工程与 STAR 许可证验证，不在当前实现范围内，因此明确显示 `not_sampled` /
`unsupported_starccm_field_slices`，不伪造图、不修改旧 STAR 结果。

**与 UI 的接口契约**：`/api/jobs/<id>` 的 `metrics.field_slices` 恒有 `available: bool`、`status`
（`sampled | partial | unavailable | disabled | not_sampled`）、`slices: []`（始终为 list）；并含
`driver`（`fluent | starccm_generic | starccm_sphere | starccm`）、`supported: bool`、`reason`。
只有 `available === true` 且某切片 `status in {ok, partial}`、变量 `available === true` 且
`png.url` 非空时才应渲染图；`not_sampled` 时 UI 按 `reason` 显示明确空态
（`unsupported_starccm_field_slices` / `runner_did_not_capture_field_slices` /
`no_field_slices_event`），不得显示占位图或伪造场。PNG 端点仍为
`GET /api/jobs/<id>/field_slices/<file>.png`。

### 5.2 只读工作台 UI 集成

- 任务详情展示「默认速度 / 压力场」摘要（切面数/变量数/状态）与可展开面板；只渲染后端
  `metrics.field_slices` 的真实采样 PNG（URL 经白名单正则校验，拒绝非
  `/api/jobs/<id>/field_slices/<file>.png` 的地址），显示最小/最大/均值与单位；`not_sampled`/
  `disabled`/`unavailable` 及 STAR 未接入均显示明确原因，不显示占位图。中英文文案齐备。
- 面板只读：不提供采样/重算按钮，不发起 POST。相关 UI 契约/无头浏览器测试为
  `tests/test_field_focus_ui.py`（与用户确认关注指标共用）与
  `tests/test_public_workbench_ui.py`。

### 5.3 已完成旧 run 的只读最终导出回填（`final_export_backfill`，v1.7.1）

针对字段采样代码上线前已完成、但已有最终导出 CSV 的真实 run，新增离线模块 `cfdautopipe/field_slices_backfill.py` 与测试 `tests/test_field_slices_backfill.py`（4 项）。它**不启动 Fluent/STAR、不求解，也不重新跑网格**：只读源 run 的最终导出 CSV（坐标 + 值），复用 `field_slices` 同一 `_grid_dims` / `_render_png` 代码生成默认 2D 单个 `xy_plane`（轴 z、位置 0、u=x、v=y）的 `velocity-magnitude` + `pressure` PNG、有界 JSON 与审计 manifest，写入 `<job_dir>/field_slices/`；随后向 `<job_dir>/progress.jsonl` **原子追加**一条 `field_slices` 事件（旧文件字节为精确前缀，不改旧事件/旧进度/旧结果/CSV/case/data/旧图，不触碰 `data/job_focus.json`）。

- `job_progress.project_job_detail` 允许 `job_finished` 之后追加的 `field_slices` 仅更新最新切片指标，不改变终态 `status`/`outcome`/`finished_at`；历史/旧任务不因此被伪造成 live。若运行中的长驻 API 进程早于本次逻辑启动，需要重启一次才能加载新的投影行为；数据回填本身不需要重写。
- **Provenance 契约**：`metrics.field_slices` 顶层保留并暴露 `source="final_export_backfill"`、`source_stage="final_result"`、`driver="fluent"`、`supported=true`、`available=true`、`status="sampled"`、`sampling_mode="final_export_backfill"`、`realtime=false`、`live_step=false`、`sampled_at` / `generated_at`、`sampling_source="final_export_csv_backfill"`。其中 `sampled_at`/`generated_at` 是回填生成时间，不是原运行当时的实时步或终态采样时间；PNG 标题标记 `[final export backfill]` 以避免与实时采样混淆。
- 嵌套 `provenance` 只保留白名单元数据：`kind`、`source`、`source_stage`、`sampling_mode`、`derivation`、`library`、`generated_at`、`realtime`、`live_step`、`row_count`、`grid_cells`、`grid_fill`、`grid_fill_min`、`source_csv`（`name`/`path`/`role`/`sha256`/`rows`/`bytes`）、`cross_check_rows`、`cross_check_max_abs_diff`、`outputs`（`kind`/`variable`?/`file`/`sha256`/`bytes`）、`manifest`、`notes`；`artifact` 为 job 内 `field_slices/<name>_field_slices.json` 的摘要与哈希。**API 仅暴露相对文件名、哈希、计数、派生说明与固定标签，不暴露绝对路径或私密数据根**；完整网格数值只存于该 JSON，审计 manifest 在 `<job_dir>/field_slices/backfill_manifest.json`（记录 progress before/after SHA-256、事件 seq、源 CSV 哈希/行数、输出哈希、`untouched` 列表）。
- 交叉检查只比较 CSV 自带的 `velocity-magnitude` 与 `hypot(x-velocity, y-velocity)` 并记录 `cross_check_max_abs_diff`，不修改源值、不生成额外曲线。源文件/坐标不一致、缺列、非法网格、已存在回填与源哈希冲突等均 fail-closed（`BackfillError`），不写入半成品。
- `field_slices._render_png` 同时修正右侧色标留白，保证科学计数法标签（如 `5.784e+04`）不被画布裁切。公开仓库与测试仅使用合成 CSV 与临时 job store；内部真实回填的原始 run 数据、报告、内部哈希与 run ID 不随公开仓库分发，也不构成验证级结论。


**未完成/边界**（不掩盖）：
- STAR-CCM+ generic/sphere **未接真实场采样**（仅后端显式状态，见上表）；`results.field_slices`
  的启用/变量/切面配置对 STAR 没有实际采样效果（但关闭/错误配置仍被 config 校验）。
- `run_fluent_real` 旧回退与 `b1_runner` 尚未接入自动采样（仅 `run_fluent_plan` 原生自动触发；
  手动 Fluent 脚本走 `RunLifecycle` adapter）。
- 采样只在终态执行一次（无瞬态每步切片历史/动画）；耗时取决于会话与网格规模。
- UI 集成已有静态、Node 与无头浏览器断言；真实宿主内对运行中任务的目视验收仍以宿主实测为准，
  不把合成夹具当真实运行证据。
- 真实环境采样是只读重开已 solved 算例，不是求解收敛或验证级；2D 使用 interior 全域面（非显式
  平面切割），其几何/面值来自真实 Fluent 内部表面。

## 6. 测试与命令

```powershell
python tests\test_field_slices.py          # 15 项：默认 2D=1/3D=3、中心/轴/变量、覆盖/关闭、失败关闭、fake 采样、PNG 哈希、job 事件/API/PNG 端点/旧任务不伪造、run_fluent_plan 自动触发、RunLifecycle capture / STAR 显式 not_sampled 状态
python tests\test_field_slices_backfill.py # 4 项：合成 CSV 回填网格/统计/PNG、原子追加与旧字节保留、provenance/API 白名单、幂等与源变更拒绝、坏源/坐标不一致失败关闭、job_finished 后字段切片投影
python tests\test_field_focus_ui.py       # 场切片 UI 与关注指标确认入口：合成 2D/3D/STAR/空态，Node 渲染；Node + Edge + 本地 React 可用时运行无头浏览器场景，写入仅临时 ledger
python tests\test_public_workbench_ui.py  # 公开只读工作台 UI 静态/Node/无头 Edge 契约
python scripts\check_config_consumption.py # results.field_slices 计入已消费字段（当前 84 项）
python scripts\gen_config_field_map.py
python scripts\crosscheck_config_map.py
```

真实环境采样脚本、命令、原始路径与结果归档属于内部验证记录，不随公开仓库分发。
