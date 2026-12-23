---
name: CFD 网格生成与质量检查
description: 画 CFD 网格前先定清楚流体域（外流/内流）、曲率捕捉、边界层、局部加密与质量门；用于 Re=100 圆柱绕流、外气动、管道/内流等网格任务，避免把封闭体积测试件当外流场或只做全局粗网格。
when: ["画网格", "网格", "mesh", "曲率捕捉", "边界层", "BL", "BOI", "PrimeMesh", "Fluent Meshing", "STAR-CCM+", "y+"]
---

# CFD 网格生成与质量检查

> 本 skill 是**方法/检查清单**，不是“任意几何一键出合格网格”的承诺。先问清楚问题，再决定外流/内流、2D/3D、尺寸与边界层；没有许可/没有真实运行就只做离线/参数准备，不伪造结果。

## 0. 先问清 4 件事（缺就停）

1. **问题类型**：外流绕物体，还是内流/管道/封闭腔体？
   - 外流圆柱：流体域是“大矩形/C 型远场域减去圆柱孔”，不是 `closed_cylinder.stl` 这种封闭圆柱体积测试件。
   - 内流/封闭腔体：流体域是实际内部体积；壁面/端盖/入口/出口按问题定。
2. **几何与尺度**：原始 CAD 单位（m/mm？）、参考长度 D、来流 U / Mach / Re、温度/密度/黏度、目标 y+。
3. **维度与预算**：2D 还是 3D？允许多少 cells/nodes/内存/时间？粗试算还是正式网格？
4. **求解器/格式**：Fluent Meshing/PyPrimeMesh、STAR-CCM+ 2306、OpenFOAM 等；输出 `.msh`/`.msh.h5`/`.cas.h5` 的接口要求。

## 1. 流体域与边界

### 外流（绕流物体）
- 矩形/C 型域：上游约 **5–10D**、下游约 **15–20D**、横向约 **5–10D**（按阻塞比/尾迹长度校核，不能只套固定值）。
- 物体表面：无滑移壁面；入口：速度入口/来流；出口：压力出口；外边界：远场/对称/滑移按问题。
- 圆柱绕流 Re=100：先确认现有 `data/runs/route_2d/cylinder_re100/` 的 D、域尺寸、2D/3D 和边界口径；不要另造一个不兼容的域。

### 内流/封闭腔体
- 用真实流体体积；不要加外部远场；端盖/圆角/入口管嘴是边界，不是“外部域”。

## 2. 几何与单位（先修，再画）

- **单位**：显式指定 CAD/网格单位（m 或 mm），导入/导出/求解器读回都校验 bbox/体积；不能依赖工具默认值（Prime 默认常是 MM）。
- **拓扑**：优先 STEP/SCDOCX 等 B-rep；STL 仅作表面/测试；检查水密、绕向/法向、自由边、薄面、长条三角。
- **命名**：SpaceClaim/Prime 的 labels 不等于求解器 face zones；把需要的面显式建为 zone，并逐项校验 zone id/名称。体标签（如 `poc_all_bodies`）不要拿去建 FACE zone。
- **质量目标**：记录输入几何 SHA/单位/bbox/体积，供导出后断言。

## 3. 表面网格：曲率捕捉是硬要求

- 圆周分段：**N ≈ πD / edge_length**；圆柱外流目标至少约 **72–144 段**（角度约 2.5°–5°；至少不要出现几十度一段的折线）。
  - 例：D=0.1 m → edge ≈ **2.2–4.4 mm**（12 mm 只有约 26 段，太粗，不能算曲率捕捉）。
  - 例：D=1 m → edge ≈ **22–44 mm**。
- 用曲率/角度 sizing（PrimeMesh `CurvatureSizingParams`，Fluent Meshing Curvature，STAR-CCM+ curvature 等），不是只给一个全局 `target_size`。
- 尾缘/尖角/小圆角单独处理；避免中心扇面长条、极端长宽比三角。
- 表面重构/remesh 后检查三角质量、绕向/法向；绕向混合未修时不要宣称几何完全修复。

## 4. 边界层（BL）/棱柱

- 目标 y+ 由湍流模型/问题决定（见仓库 `docs/网格专家规则.md`）；用 `mesh_advisor` 估算首层高度，缺温度/物性时不要编声速。
- 首层高度、层数、增长率：常见 10–20 层、growth 1.1–1.2；但必须检查 BL 覆盖、aspect ratio、skewness，不能只看“有 BL”。
- 层流 Re=100 的 2D 圆柱：先确认是否真的需要 prism/BL；有时过厚 BL 反而恶化 aspect ratio；用数值/质量证据决定。
- BL 只加在壁面；不要给入口/出口/远场错加。

## 5. 体网格与局部加密

- 外流尾迹/圆柱近壁/端盖/尖角用 BOI/soft sizing 局部加密；不要只靠全局尺寸。
- 体网格类型按求解器/问题：tet/poly/hexcore；2D 用 quad/trim 等；不要 3D 化 2D 基准。
- 增长/过渡平滑；避免薄向尺寸大于厚度（例如 0.1 m 厚域不要用 0.2 m 全局尺寸）。
- 每轮记录参数→cells/nodes→质量，先小规模试，再放大。

## 6. 质量门（不通过就不交付）

| 指标 | 目标/红线（按问题可更严） |
|---|---|
| max skewness | 请求 ≤0.85；红线 >0.90（或更严） |
| min orthogonal quality | 请求 ≥0.15；红线 <0.10 |
| aspect ratio | 按问题定；BL 可高，但非 BL 区不应异常 |
| 负体积/非正面积/非法形状 | 必须为 0 |
| 单位/bbox/体积 | 与输入几何一致（允许明确误差） |
| zones/labels | 入口/出口/壁面/对称/远场独立可识别 |
| BL 覆盖/y+ | 壁面覆盖、目标 y+（有求解/估计依据时） |

## 7. 工具与仓库入口

- **先看**：`docs/网格专家规则.md`、`cfdautopipe/mesh_advisor.py`、`mesh_expert.py`、`prime_mesh.py`、`route_a_pyansys.py`、`docs/调研_路线A_自动局部加密与尾流BOI.md`。
- **PrimeMesh**：`CurvatureSizingParams` / `ProximitySizingParams` / `PrismControl` / `BoiSizingParams` / `remesh_face_zonelets` 等（以实际安装 API 为准）。
- **Fluent Meshing**：Watertight Geometry（CAD 干净时）/ Fault-tolerant（当前仓库未接线）；检查 zones 与质量。
- **STAR-CCM+ 2306**：自动化网格/曲率/边界层按 2306 API；当前仓库只有 P1 检测/dry-run 与 P2 离线宏/解析器，真实 2306 未实现。
- **其他现成**：OpenFOAM `snappyHexMesh`、Gmsh、Pointwise/ICEM；不要假设仓库已经接入。

## 7.1 一个通用 skill + 算例预设（不要一个算例一个 skill）

- 网格只保留本 skill 作为入口；外气动、内流、CHT 等差异写成 **preset/参数模板**，不新增独立 skill。
- 已有预设：[NACA0012 外气动](presets/external_aero_naca0012.md)、[共轭传热 CHT](presets/conjugate_heat_transfer.md)。
- 新算例先补 preset（几何/域/边界/曲率/BL/BOI/质量门/参考量），再复用本 skill 的通用流程与检查。

## 8. 报告与证据

- 报告必须写：流体域形状/尺寸/边界、几何/单位、曲率分段/表面尺寸、BL/BOI 参数、cells/nodes、质量数字、失败轮次与未做项。
- 未求解/未收敛/未验证就明确写；模拟/测试件（如封闭圆柱体积）不能冒充真实绕流结果。
- 未经用户明确批准，不启动真实 Fluent/STAR-CCM+/MPI 求解或大网格；先只读/离线/小预算。
