# 配置字段分类表（人工 sidecar / MANUAL）

> **生成器永不触碰本文件**（防冲：`scripts/gen_config_field_map.py` 只写
> `docs/config_field_map.md`）。此处是**人工**栏：进解路径/文档出处 · 扰动测试结论 ·
> 接线状态(人工断言)。判据 §16.1af 规则 8：每行须有**出处**或标**待验**；纸上裁定不入账。
> 人工断言与机器骨架的 diff 见 `docs/config_field_map.crosscheck.md`（**两份独立来源对账**）。
>
> 文档出处缩写：**FUG**=Fluent User's Guide；**TUG**=Fluent Theory Guide。
> 人工状态取值同机器六态：applied / gate / reference-only / reserved / dead / unknown。
> **reserved** = 理由含“预留”且机器无施加点（reference-only 明确排除）；预留位不是残渣：每条带**解除条件**。

| 字段 | 进解路径/文档出处 | 扰动测试结论 | 接线状态(人工断言) |
|---|---|---|---|
| `name` | 全链标识/输出命名（引擎侧） | 不入解 | applied |
| `dimension` | FUG Solver：case/mesh 维度决定 2ddp/3ddp 启动；网格生成侧忽略（3D-only） | 错维→Fluent 读取报错（响亮） | applied |
| `mesh_mode` | 分支判断：引擎网格 vs 用户已备网格（改变执行路径） | 待验 | gate |
| `output_dir` | 全流程产物写入文件（引擎侧） | 不入解 | applied |
| `case_file` | 读 case 进入求解（引擎侧） | 不入解（输入） | applied |
| `geometry.file` | CAD 导入（引擎侧） | 不入解（输入） | applied |
| `geometry.units` | FUG Units：几何单位；BL 首层单位校验 | 不入解（单位换算） | applied |
| `geometry.parametric` | **预留接口**：参数化几何扩展位。解除条件=roadmap 立项参数化几何工作流 → 接线 | 不入解 | reserved |
| `mesh.method` | FUG Meshing：fill 方法（poly/tetra…） | 待验 | applied |
| `mesh.engine` | 分支判断：Prime vs Fluent Meshing | 待验 | applied |
| `mesh.target_size` | FUG Meshing：全域 MaxSize | 命中网格密度 | applied |
| `mesh.level` | getattr → 体尺寸 L/{30,50,80}（mesh_advisor） | 命中网格密度 | applied |
| `mesh.domain_size` | FUG Meshing：远场全域尺寸（=extent/100 缺省） | 命中网格密度 | applied |
| `mesh.stage_timeout_sec` | `service/mesh.py` `float(...)` → 单阶段超时检查 | 不入解（超时门） | applied |
| `mesh.growth_rate` | FUG Meshing：增长率 | 待验 | applied |
| `mesh.inflation_layers` | FUG Meshing：边界层数 | 命中近壁网格 | applied |
| `mesh.refinement` | **无施加点**：仅序列化 + 警告（判例⑩） | 不入解 | reference-only |
| `mesh.refinements` | FUG Meshing：局部尺寸控制 | 待验 | applied |
| `mesh.bl_walls` | FUG：Add Boundary Layers 作用壁面 | 待验 | applied |
| `mesh.bl_first_height` | FUG wall y+：首层高度（与 units 同） | 命中 y+ | applied |
| `mesh.bl_target_y_plus` | getattr → 边界层决策（agent） | 命中 y+ | applied |
| `mesh.bl_growth` | FUG：边界层增长率 | 待验 | applied |
| `mesh.body_name_expr` | getattr → 局部尺寸作用体 | 待验 | applied |
| `fluid.model` | FUG Solver：pressure-based / density-based | **真机 NACA：density-based-implicit 失败（响亮）**→可默认（§16.1an） | applied |
| `fluid.viscosity_model` | FUG Viscous Model：层流/湍流 | 错选→收敛但物理错（静默） | applied |
| `fluid.time` | FUG Solver：steady / transient | 错选→稳态解失真 | applied |
| `fluid.density` | FUG Materials：密度（可压忽略常量） | 入解（物性） | applied |
| `fluid.viscosity` | FUG Materials：粘度 | 入解（物性） | applied |
| `fluid.temperature` | **预留（未接线）**：探针证 `operating_temperature`/`reference_temperature` 节点存在，但覆盖场景（含 energy 开）set-var 报 "not active" → 接线不可行（无效应接线=假绿），字段保留 + GUI 禁用（§16.1am） | 不接线 | reserved |
| `fluid.radiation` | **预留接口**：Fluent 辐射模型。解除条件=roadmap 立项辐射传热 → 接线 | 不入解 | reserved |
| `fluid.radiation_model` | **预留接口**：辐射模型选择。解除条件=roadmap 立项辐射传热 → 接线 | 不入解 | reserved |
| `fluid.energy` | 分支判断：`_apply_energy` 分支决定是否启用能量方程（TUG Energy） | 不入解本身（改变施加集） | gate |
| `fluid.multiphase` | **预留接口**：多相模型。解除条件=roadmap 立项多相 → 接线 | 不入解 | reserved |
| `fluid.thermal_conductivity` | FUG Materials：导热系数（energy 时） | 入解（能量） | applied |
| `fluid.specific_heat` | FUG Materials：比热（energy 时） | 入解（能量） | applied |
| `fluid.acoustics_fwh` | **预留接口**：FWH 声学。解除条件=roadmap 立项 FWH 声学 → 接线 | 不入解 | reserved |
| `fluid.fwh_receivers` | **预留接口**：FWH 接收点文件。解除条件=roadmap 立项 FWH 声学 → 接线 | 不入解 | reserved |
| `fluid.operating_pressure` | FUG Operating Conditions：操作压力 | 入解（可压/浮力） | applied |
| `fluid.gravity_enabled` | FUG Operating Conditions：重力开关 | 入解（动量源） | applied |
| `fluid.gravity` | FUG Operating Conditions：重力矢量 | 入解（动量源） | applied |
| `fluid.custom` | **预留接口**：用户自定义物性扩展位。解除条件=roadmap 立项自定义物性注入 → 接线 | 不入解 | reserved |
| `boundary.boundaries` | FUG Boundary Conditions：边界施加 | 入解（边界） | applied |
| `boundary.use_case_bcs` | 分支判断：分支改变施加集（case 自带 vs 显式）+ 拒绝空边界 | 不入解（改变施加集） | gate |
| `solve.max_iterations` | 迭代次数（引擎侧） | 不入解（收敛控制） | applied |
| `solve.transient_time_step` | FUG Solver：瞬态时间步 | 入解（瞬态） | applied |
| `solve.autosave_every` | FUG：瞬态自动保存间隔 | 不入解（IO） | applied |
| `solve.monitors` | FUG Monitors：监控量 | 不入解（输出） | applied |
| `solve.convergence` | FUG Convergence Criteria | 不入解（判据） | applied |
| `solve.parallel` | 并行进程（引擎侧） | 不入解 | applied |
| `solve.p_v_coupling` | FUG Solver：压力-速度耦合 | 入解（数值） | applied |
| `solve.initialize` | FUG Initialization：初始化方法 | 不入解（初值） | applied |
| `solve.restart_file` | FUG：读 data 续算 | 入解（初场） | applied |
| `solve.stall_timeout_sec` | getattr → planner iterate stall_timeout | 不入解（看门狗） | applied |
| `solve.urf` | 施加点=`service/solve.py`（照 `p_v_coupling` 同位置，迭代前设置）；工具 `tools.set_urf()` 走 **probe 实测**的 `rpsetvar` 通道（`pressure/relax`、`mom/relax`），写入后**读回校验**，`None`=不动该寄存器。原为预留接口，pen 5+6b 落地施加点后转 applied | 入解（数值） | applied |
| `mesh.quality_targets` | 施加点=`service/mesh.py` 质量回路（传入 `mesh_quality_report` → `_judge` 三级分档）；叶 `min_orthogonality`/`max_skewness` = **原 `mesh_advisor` 常量 `ORTHO_ACCEPT`/`SKEW_ACCEPT` 退役后的唯一来源**（默认值与退役常量同值，故行为不变）。叶名取自视图声明（`canonical.yaml:91,95`）。**登记差异**：`Agent报告:1265` 的 Q4 目标为 `0.15/0.95`，其表头为「目标值」且以"等"结尾——**目标非契约**，待真判据到来再裁 | 入解（判据） | applied |
| `physics.reynolds` | tier=`trigger`（`schema_strategy.md:65`）：地址随 L4a 建，消费规则未落地 | 不入解（未消费） | dead |
| `physics.compressible` | 同上 | 不入解（未消费） | dead |
| `physics.turbulence` | 同上（叶 `near_wall_treatment`） | 不入解（未消费） | dead |
| `physics.material` | 同上（叶 `name`） | 不入解（未消费） | dead |
| `physics.mach` | **预留接口**：`schema_strategy.md:64` 列为 tier=`now`（路径已声明、行为未定，无消费者）。解除条件=首个读取该字段的规则落地时转正 | 不入解（未消费） | reserved |
| `physics.aoa_deg` | **预留接口**：同上 | 不入解（未消费） | reserved |
| `results.fields` | 迭代→`_query_field`/`_dump_field` | 不入解（后处理） | applied |
| `results.export_formats` | 迭代→`_write_export` | 不入解（后处理） | applied |
| `results.forces` | FUG Report：力报告面 | 不入解（后处理） | applied |
| `results.moments` | FUG Report：力矩 | 不入解（后处理） | applied |
| `results.moment_center` | FUG Report：力矩中心 | 不入解（后处理） | applied |
| `results.contours` | FUG Graphics：云图导出 | 不入解（后处理） | applied |
| `results.reference` | FUG Report：CL/CD 参考值 | 不入解（后处理） | applied |
| `results.save_format` | 保存格式（引擎侧） | 不入解（IO） | applied |
| `results.pressure_plane` | 平面压力 CSV 导出 | 不入解（后处理） | applied |
| `results.force_zone_ids` | 力 UDF 作用壁面 | 不入解（后处理） | applied |
| `results.field_slices` | 运行终态默认速度幅值/压力场切片（2D=1 个 XY 面，3D=3 个正交中面；只读场采样，JSON/PNG 写入文件） | 不入解（后处理） | applied |
| `report.auto` | 分支判断：分支决定是否产出报告 | 不入解（改变产出物）（改变产出物；有施加点，非 gate —— 裁定(b)） | applied |
| `report.format` | 报告格式（报告层） | 不入解 | applied |
