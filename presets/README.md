# 计算设置预设（`extends`）

面向复算的「基础数值基线 → 场景模板 → 算例覆盖」三层机制。实现见
[`cfdautopipe/presets.py`](../cfdautopipe/presets.py)，入口仍是
`cfdautopipe.config.load_and_validate` / `load_sim`（均支持 `extends`）；
`cfdautopipe.presets.load_preset_sim(path)` 是预设感知的等价入口，返回的 config 带
`_preset_resolution`（来源、层文件 SHA、resolved SHA）。

## 预设清单与字段归属

| 层 | 文件 | 放什么 | 不放什么 |
|---|---|---|---|
| 基础数值基线 | [`common_numerics.yaml`](common_numerics.yaml) | 空间二阶离散（梯度 least-squares-cell-based、压力 second-order、动量 second-order-upwind）经 `solve.pyfluent_overrides`；`solve.convergence.residuals: 1e-5`；`solve.parallel: 0`；`results.fields/export_formats/save_format(h5)`；`report.auto/format` | 瞬态项（`transient_time_step`、`unsteady-2nd-order`、`max_iter_per_time_step`、PISO）；仅可压项（`energy`、温度/k/omega/density 离散）；几何/边界/输出路径；`solve.monitors`（报告名是算例专属） |
| 二维不可压层流瞬态 | [`incomp_laminar_transient.yaml`](incomp_laminar_transient.yaml) | `extends: common_numerics.yaml`；pressure-based / laminar / transient / `energy:false` / `operating_pressure:0`；`solve.max_iterations:600`（**时间步数**）、`transient_time_step:0.05`、`initialize:hybrid`、`p_v_coupling:PISO`；`unsteady-2nd-order`；`transient_controls.max_iter_per_time_step:20` | `density`/`viscosity`（Re/介质，算例覆盖）；`restart_file`（续算算例覆盖 `initialize:auto/none`）；边界名、参考值 |
| 二维可压缩 RANS 稳态 | [`comp_rans_steady.yaml`](comp_rans_steady.yaml) | `extends: common_numerics.yaml`；pressure-based / `k-omega-sst` / steady / `energy:true` / `operating_pressure:0`；`specific_heat:1004.675`、`thermal_conductivity:0.025761258`（Pr=0.72@300K）；`solve.max_iterations:4000`、`initialize:standard`、`p_v_coupling:SIMPLE`；温度/k/omega/density 的 second-order-upwind；`results.fields` 加 temperature | 任何瞬态/PISO 项；`density`（保持 ideal-gas 路径）；`viscosity`（常量会盖掉 Sutherland）；边界 zone 名、参考值、攻角方向 |
| 算例覆盖示例 | [`examples/cylinder2d_re100_preset.yaml`](../examples/cylinder2d_re100_preset.yaml) | `extends: ../presets/incomp_laminar_transient.yaml`；Re=100 的 density=1 / viscosity=0.01；网格 case 路径；inlet/outlet/cylinder/top/bottom 边界；`results.forces/reference`；新 `output_dir` | 重复写 PISO/dt/内迭代/离散等已由预设提供的值 |

适用范围：`common_numerics` 的三条空间离散点路径按 **pressure-based** Fluent 2025R1 设置树
核验（两份计算设置文档都是压力基）。density-based 求解器的 methods 树不同（例如 amg-c/nut
键），若改用 density-based 需在算例层 `null` 掉这三条并换成经实机读回的键；本基线不声称直接
适用于 density-based。

## 合并规则（`presets.py` 的唯一实现）

1. `extends` 可以是预设路径字符串，或路径列表（**从左到右**应用，后者覆盖前者）。路径相对于
   声明它的那个 YAML 文件所在目录解析。预设自身也可再 `extends`（场景模板即如此）。
2. 应用顺序：先父预设（递归、从左到右），再当前文件自身的键；最终即 base → scene → case。
3. 映射（dict）与映射：按 key 递归合并。
4. 标量或列表：整体覆盖（列表是原子值，不做逐元素合并），并清除被覆盖子树下旧来源。
5. `null`：删除继承来的同名键（任意深度，包括整段映射或 `pyfluent_overrides` 的单个点路径）。
   resolved config 中不会保留字面 null。`{}` 不是删除：它按空映射合并，继承键保留。
6. `extends` 在 resolved config 中被消费掉，不再输出（resolved YAML 可直接交回现有 loader/
   runner）。顶层没有 `extends` 就声明 `extends` 的 dict 入口会 `ConfigError`，不会静默忽略。
7. 严格校验（仅用于 `extends` 解析链）：每层先经 `normalize_config` 归一化旧版别名，再
   拒绝未知顶层键、以及 `SimulationConfig` 及已声明 dataclass 段（geometry/mesh/fluid/
   physics/boundary/solve/results/report 等）里的未知键；自由容器（边界映射、reference、
   convergence、pyfluent_overrides 等）是用户数据，不下钻。普通不含 `extends` 的 YAML 仍走
   原有 warn-only 行为，既有 examples/tests 不变。
8. 缺文件、循环引用（含自引用）、非字符串/空 `extends` 都抛 `PresetError`（`ConfigError`
   子类）。同一预设经不同分支重复出现（菱形）不是循环，按出现顺序重复应用。

## 来源记录、resolved 输出与哈希

- `resolve_preset_file(path)` 返回 `ResolvedPreset`：
  - `config`：合并后的普通 dict（canonical key，无 `extends`）；
  - `sources`：每个最终**叶子**路径 → 最后写入它的层标签（入口算例为 `case`，预设为
    `preset:<该文件 extends 列表中的引用文本>`；直接解析某个预设文件时，该入口文件自身
    这一层也记为 `case`）；列表/标量按整体归属一个来源；
  - `layers`：合并顺序的层清单（`kind`/`label`/`path`/`reference`/原始文件 `sha256`/`extends`）；
  - `resolved_yaml`：`yaml.safe_dump(config, sort_keys=True, allow_unicode=True)` 的确定性文本；
  - `sha256`：`resolved_yaml` UTF-8 字节的 SHA-256。键顺序/注释/行尾/相对或绝对入口路径
    不影响它；配置内容变则变。
- `write_resolved_config(resolved, yaml_path)` 写出的 YAML 字节与参与哈希的字节完全一致
  （文件 SHA-256 == `resolved.sha256`），并写 `<yaml_path>.provenance.json`（层文件路径与
  原始 SHA、每个叶子的来源、resolved SHA）。可用 `provenance=False` 关闭 sidecar。
- 相对路径（`geometry.file` / `case_file` / `restart_file` / `output_dir`）始终按**入口算例
  YAML 所在目录**解析（沿用 `SimulationConfig.from_file`），预设里写的相对路径也一样。
  resolved YAML 只有在放回同一目录（或把其中路径改成绝对/相对正确位置）时才保持路径语义；
  写入运行记录目录作快照时请连同 provenance 与 resolved SHA 一起记录。
- `load_and_validate(path, overrides=...)` 重建 config 时会保留 `_preset_resolution`，但它
  记录的是文件级基础；运行时 overrides 改变后的有效配置不在该哈希里。

## 场景依据、传递通道与未建模项

- **依据**：[计算设置_二维圆柱Re100.md](../docs/计算设置_二维圆柱Re100.md)、
  [计算设置_二维NACA0012.md](../docs/计算设置_二维NACA0012.md)（两份均为只读参考）、
  [NASA TMR 2D NACA 0012 证据卡](../knowledge/evidence/nasa-tmr-naca0012-2d.yaml)
  （`NASA-TMR-NACA0012-2D-001..004`），以及 Fluent 2025 R1 实际设置读回记录（内部诊断记录，
  不随公开仓库分发）。这些记录只用于核对设置项，不是网格无关/验证通过结论；预设只固化设置，
  不把任何结果当收敛证明。
- **官方 runner 直接消费的字段**（见 `cfdautopipe/planner.py::default_plan` 与
  `service/solve.py`）：`fluid.model/viscosity_model/time/density/viscosity/energy/
  operating_pressure/thermal_conductivity/specific_heat`、`solve.max_iterations/
  transient_time_step/initialize/p_v_coupling/convergence.residuals/parallel/
  pyfluent_overrides/restart_file`、`results.*`、`report.*`、`boundary.boundaries` 等。
- **经 `solve.pyfluent_overrides` 传递（`apply_pyfluent_api`，在 iterate 之前）**：
  - common：`solution.methods.spatial_discretization.gradient_scheme`、
    `...discretization_scheme.pressure`、`...discretization_scheme.mom`；
  - 瞬态模板：`solution.methods.transient_formulation`、
    `solution.run_calculation.transient_controls.max_iter_per_time_step`；
  - 可压 RANS 模板：`...discretization_scheme.{temperature,k,omega,density}`。
  这些节点名来自 Fluent 2025 R1 设置树读回/实测脚本；本次未启动 Fluent，经
  `apply_pyfluent_api` 的实际写入（尤其整组离散步）仍应在真实运行 setup 读回中逐项确认。
  `solve.p_v_coupling` 走主干 `tools.set_pv_coupling`，不写进 overrides。
- **未建模 / 当前 runner 不施加（不会静默生效，也不能靠猜键名写入）**：
  1. **Sutherland 黏度**（μ_ref=1.716e-5、T_ref=273.11、S=110.56）：schema 无字段；
     `fluid.custom` 是未消费的 reserved 接口；`fluid.viscosity` 是常量，会覆盖材料黏度；
     `apply_pyfluent_api` 的 getattr 路径无法索引 `materials.fluid["air"]`。`comp_rans_steady`
     因此不写 viscosity，并在注释里明确：**当前 runner 不会施加 Sutherland**，需 runner/适配器
     补材料设置并读回；在此之前不能声称满足 TMR 物性。若输入 case 本身已在材料里配好
     Sutherland，模板不写 `fluid.viscosity` 因而不会把它覆盖成常量（但这依赖 case 的既有状态，
     不应假设新 case 自带）。
  2. **远场入口湍流量**：`boundary.py::_farfield` 只消费 `turbulent_intensity`，不消费
     `turbulent_viscosity_ratio`；SST 的 TI=0.052% / μt/μ=0.009 与 SA 的 ν̃/ν=3 均未由模板
     设置（不要写进 pressure-far-field 的键里，会被静默忽略）。
  3. **Prt=0.9**：Fluent 2025 R1 SST 无该数值设置、schema 也无字段；分子 Pr=0.72 由常数
     k/Cp 在 300K 保证。远场点涡修正、壁面 0 热流近似（Fluent 无数值 Adiabatic 枚举）也未建模。
  4. **SA 的湍流离散项**：`fluid.viscosity_model: spalart-allmaras` 可由 schema 表达；但须用
     `null` 删除 SST 模板的 k/omega override，且压力基 SA 的湍流离散键名未经本仓库核验，需
     runner 按 Fluent 读回补上。
  5. **日志级别/verbosity**：现有 schema 无日志字段，未写入；不要伪造键。

## 用法

```python
from cfdautopipe.presets import (
    load_preset_sim, resolve_preset_file, write_resolved_config,
)

cfg = load_preset_sim("examples/cylinder2d_re100_preset.yaml")
res = cfg._preset_resolution               # ResolvedPreset
print(res.sha256, res.sources["solve.p_v_coupling"])
resolved = resolve_preset_file("examples/cylinder2d_re100_preset.yaml")
write_resolved_config(resolved, "some/run_dir/resolved.yaml")   # + .provenance.json
```

仅使用预设、不经过 Python 的现有入口同样可用：`SimulationConfig.from_file(path)`、
`load_and_validate(path)`、`load_sim(path)` 在文件顶层有 `extends` 时先解析合并，再做
原有的相对路径修正与校验。

测试：`python tests/test_presets.py`。
