# 配置字段分类表（机器骨架 / MACHINE）

> 本文件由 `scripts/gen_config_field_map.py` 生成，可复跑（复跑只更新本文件）。
> 人工出处/扰动结论/人工接线断言在 **sidecar** `docs/config_field_map.manual.md`，生成器**永不触碰**（防冲：可复跑不得抹掉审计痕迹）。

- 字段数：84
- 状态分布：applied=63  gate=3  reference-only=1  dead=7  reserved=10  unknown=0
- 状态口径（判例⑩ + 切片六口径 A）：applied=有 arg/assign/iter 施加站点；gate=登记于 `GATE_FIELDS`；reference-only=仅 read/branch/进 NON_APPLY；**reserved=理由含“预留”且无施加点**（预留接口，带解除条件，非残渣）；dead=无站点且非预留；unknown=仅动态(getattr)访问，**不判死**。

| 字段 | 默认值 | 接线状态(机器) | 施加站点(示例) |
|---|---|---|---|
| `boundary.boundaries` | {} | applied | iter@planner.py:277 |
| `boundary.missing_boundary_names` | [] | applied | arg@solve.py:1622 |
| `boundary.missing_boundary_policy` | fail | applied | assign@solve.py:1621 |
| `boundary.use_case_bcs` | False | gate | branch@solve.py:1481 |
| `case_file` | None | applied | assign@planner.py:252 |
| `dimension` | 3d | applied | arg@planner.py:316 |
| `fluid.acoustics_fwh` | False | reserved | - |
| `fluid.custom` | {} | reserved | - |
| `fluid.density` | None | applied | assign@planner.py:256 |
| `fluid.energy` | False | gate | branch@planner.py:285 |
| `fluid.fwh_receivers` | None | reserved | - |
| `fluid.gravity` | [0.0, -9.81, 0.0] | applied | assign@planner.py:267 |
| `fluid.gravity_enabled` | False | applied | assign@planner.py:266 |
| `fluid.model` | pressure-based | applied | assign@planner.py:261 |
| `fluid.multiphase` | none | reserved | - |
| `fluid.operating_pressure` | 101325.0 | applied | assign@planner.py:265 |
| `fluid.radiation` | False | reserved | - |
| `fluid.radiation_model` | none | reserved | - |
| `fluid.specific_heat` | None | applied | assign@planner.py:259 |
| `fluid.temperature` | 298.15 | reserved | - |
| `fluid.thermal_conductivity` | None | applied | assign@planner.py:258 |
| `fluid.time` | steady | applied | dynamic@planner.py:52 |
| `fluid.viscosity` | None | applied | assign@planner.py:257 |
| `fluid.viscosity_model` | laminar | applied | assign@planner.py:263 |
| `geometry.domain_type` | with_farfield | dead | - |
| `geometry.file` |  | applied | branch@solve.py:417 |
| `geometry.parametric` | {} | reserved | - |
| `geometry.reference_length` | None | dead | - |
| `geometry.units` | mm | applied | arg@solve.py:1667 |
| `mesh.bl_first_height` | None | applied | read@mesh.py:549 |
| `mesh.bl_growth` | 1.2 | applied | read@mesh.py:551 |
| `mesh.bl_target_y_plus` | None | applied | assign@mesh.py:369 |
| `mesh.bl_walls` | [] | applied | arg@mesh.py:103 |
| `mesh.body_name_expr` | * | applied | assign@mesh.py:412 |
| `mesh.domain_size` | None | applied | assign@mesh.py:477 |
| `mesh.engine` | auto | applied | assign@mesh.py:279 |
| `mesh.growth_rate` | 1.2 | applied | arg@mesh.py:380 |
| `mesh.inflation_layers` | 0 | applied | read@mesh.py:290 |
| `mesh.level` | medium | applied | assign@mesh.py:370 |
| `mesh.method` | auto | applied | arg@mesh.py:380 |
| `mesh.quality_targets` | QualityTargetsConfig(min_orthogonality=0.1, max_skewness=0.85) | applied | arg@mesh.py:655 |
| `mesh.refinement` | {} | reference-only | branch@solve.py:1478 |
| `mesh.refinements` | [] | applied | arg@mesh.py:466 |
| `mesh.stage_timeout_sec` | 600 | applied | assign@mesh.py:95 |
| `mesh.target_size` | None | applied | assign@mesh.py:135 |
| `mesh_mode` | auto | gate | - |
| `name` | _ | applied | arg@planner.py:315 |
| `output_dir` | output | applied | arg@planner.py:247 |
| `physics.aoa_deg` | None | reserved | - |
| `physics.compressible` | False | dead | - |
| `physics.mach` | None | reserved | - |
| `physics.material` | PhysicsConfig.MaterialConfig(name='') | dead | - |
| `physics.reynolds` | None | dead | - |
| `physics.turbulence` | PhysicsConfig.TurbulenceConfig(near_wall_treatment='') | dead | - |
| `physics.user_intent` |  | dead | - |
| `report.auto` | True | applied | assign@report_hook.py:132 |
| `report.format` | docx | applied | assign@report_hook.py:183 |
| `report.language` | zh | applied | assign@report_hook.py:149 |
| `results.contours` | {} | applied | assign@solve.py:1224 |
| `results.export_formats` | ['csv', 'png'] | applied | iter@results.py:51 |
| `results.field_slices` | {'enabled': True, 'variables': ['velocit | applied | assign@field_slices.py:1301 |
| `results.fields` | ['velocity', 'pressure'] | applied | iter@results.py:81 |
| `results.force_zone_ids` | [] | applied | assign@solve.py:803 |
| `results.forces` | [] | applied | read@planner.py:158 |
| `results.moment_center` | [0.0, 0.0, 0.0] | applied | arg@solve.py:956 |
| `results.moments` | [] | applied | arg@solve.py:1108 |
| `results.pressure_plane` | {} | applied | read@planner.py:160 |
| `results.reference` | {} | applied | dynamic@planner.py:55 |
| `results.save_format` | ascii | applied | arg@planner.py:250 |
| `results.watch` | {'enabled': False, 'every_n_steps': 1, ' | applied | assign@field_watch.py:431 |
| `solve.autosave_every` | 0 | applied | branch@planner.py:287 |
| `solve.convergence` | {} | applied | arg@planner.py:292 |
| `solve.custom_tui` | [] | applied | branch@planner.py:307 |
| `solve.initialize` | auto | applied | assign@tools.py:254 |
| `solve.max_iterations` | 200 | applied | arg@planner.py:304 |
| `solve.monitors` | [] | applied | arg@planner.py:293 |
| `solve.p_v_coupling` |  | applied | branch@planner.py:294 |
| `solve.parallel` | 0 | applied | arg@solve.py:1613 |
| `solve.pyfluent_overrides` | {} | applied | arg@planner.py:300 |
| `solve.restart_file` | None | applied | branch@planner.py:270 |
| `solve.stall_timeout_sec` | 300 | applied | arg@planner.py:305 |
| `solve.transient_time_step` | None | applied | branch@planner.py:282 |
| `solve.urf` | UrfConfig(pressure=None, momentum=None) | applied | branch@solve.py:2371 |
| `solver` | fluent | applied | assign@tools.py:244 |
