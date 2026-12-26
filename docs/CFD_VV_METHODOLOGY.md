# CFD 验证与确认（V&V）方法学参考资料

> 本文是一份**公开的方法学阅读笔记与路线参考**，不是 CFDAutoPipe 已通过任何验证的声明。
> 文中四篇文献来自公开可查的题录与全文（个别仅核对到摘要，已在条目中明确标注）；
> 它们未作为 `knowledge/evidence/` 的已核验证据卡入库，不能当作具体算例的验收阈值或数值真值。
> 关注指标与精度要求应由用户针对项目选定；本仓库不自动替用户设定关注指标或验收线。
> 本文不随附任何 PDF/HTML 原件，仅给出 DOI/稳定链接供读者自行核对。

## 1. 为什么整理这些资料

CFDAutoPipe 现有能力侧重于**确定性执行流程与证据留存**：配置校验、审批记录、运行/网格/结果记录、结构化结果、报告导出和只读工作台。要把这些流程推进为正式的 V&V 工作流，仍需明确区分：

- **代码验证（code verification）**：确认离散方程与实现是否正确，常用精度阶测试与制造解方法（MMS）；
- **解验证（solution verification）**：估计给定网格/时间步下的离散、迭代与统计误差，如 GCI；
- **确认（validation）**：在声明的工况与关注量下，把计算结果与实验或高保真参考数据比较，并说明不确定度；
- **不确定度量化（UQ）**：区分输入参数不确定度、数值误差与模型形式（model-form）不确定度。

下列文献分别从模型形式 UQ、MMS/自适应网格/LES 验证、中文 V&V 综述和工业 CFD 展望四个角度提供了可操作的参考。

## 2. 已核对文献与要点

### 2.1 Matha (2025)：Reynolds 应力特征空间扰动（EPF）用于模型形式不确定度

- **文献**：Marcel Matha, *Estimating Turbulence Modeling Uncertainty for Turbomachinery Flows Using Physics-Constrained Eigenspace Perturbations of the Reynolds Stress Tensor*, Doctoral dissertation (Dr.-Ing.), Ruhr-Universität Bochum, 2025.
- **DOI / 链接**：<https://doi.org/10.13154/294-13451>；公开在 RUB OPUS：<https://hss-opus.ub.ruhr-uni-bochum.de/opus4/13451>
- **核对程度**：题录与公开全文 PDF 已核对（183 页，开放获取，无 Creative Commons 许可；仅作阅读参考，不再分发原件）。
- **可操作要点**：
  1. EPF 在 Reynolds 应力各向异性张量的特征值与特征向量上施加物理可实现扰动，得到关注量的**模型形式扰动范围**；它不是置信区间，也不保证包络实验或 DNS 参考值。
  2. 论文强调自研实现需要先做实现验证（未扰动时退化回原 RANS、扰动可实现性、迹/能量一致等），再讨论物理预测能力。
  3. 壁面边界层中把各向同性极限当作可接受扰动可能违背近壁物理；EPF 结果的解释受近壁网格、壁面处理与扰动方式限制。
  4. 极端扰动点常导致稳态 RANS 不收敛；论文只保留通过收敛判据的扰动解，并建议把未扰动 RANS 基准纳入区间构造说明。
  5. 论文的应用背景是多排压气机 RANS 与涡轮机械；这些具体数值区间不能直接移植到圆柱 Re=100 或 NACA 0012 算例。
- **对 CFDAutoPipe 的映射**：近期在报告中把“数值离散误差”与“模型形式未量化项”分栏写明；EPF 属于中期/远期研究选项，需要求解器能够修改应力/产生项并具备多套网格与充分验证数据。

### 2.2 Bull (2013)：自适应网格下的湍流模型、MMS 与 LES 验证

- **文献**：Jonathan R. Bull, *Turbulence Models with Adaptive Meshing for Industrial CFD*, EngD thesis, Imperial College London, February 2013.
- **DOI / 链接**：<https://doi.org/10.25560/11050>
- **核对程度**：题录与公开全文（325 页，Imperial SPIRAL 开放获取）已核对。注意这是 **EngD** 学位论文，不是博士（PhD）论文，也不是剑桥大学论文；工业合作方为 Rolls-Royce Submarines，语境是压水堆核安全相关的单相高 Re 湍流，不是翼型外流。
- **可操作要点**：
  1. 第 4 章对 k-ε RANS 方程（含 k、ε、ν_T）做制造解验证（MMS）与观测阶统计，用多套网格核对实现精度阶；这为“流程能运行成功 ≠ 代码验证”提供了清晰范例。
  2. 验证与确认分层：MMS 只说明方程实现与离散阶数符合预期，随后的二维后台阶实验对照才讨论模型的预测偏差。
  3. 自适应网格可在大幅减少节点数的同时得到相近的某些积分量，但对局部速度和近壁高梯度区域的表现依赖目标量、壁面处理和网格；不能把“自适应”当作自动更准。
  4. 论文还讨论了张量动态 LES 模型与滤波器、三维后台阶与 DNS/实验/CFX 的跨代码对照，以及入口湍流生成方式对结果可达数倍的影响。
- **对 CFDAutoPipe 的映射**：近期可先落地“网格序列 + 收敛/精度阶测试 + 明确的误差分栏”；MMS、自适应网格与动态 LES 需要求解器支持源项/网格误差估计，列为后续研究方向。

### 2.3 陈江涛等（2023）：《计算流体力学验证与确认研究进展》

- **文献**：陈江涛、肖维、赵炜、张培红、杨福军、金韬、郭勇颜、吴晓军、陈坚强、王瑞利、李立，《计算流体力学验证与确认研究进展》，《力学进展》2023, 53(3): 626–660.
- **DOI / 链接**：<https://doi.org/10.6052/1000-0992-23-012>
- **核对程度**：题录与官方 HTML 全文已核对（中文综述，144 篇参考文献；未发现明确 CC 许可，仅作阅读参考，不再分发全文）。
- **可操作要点**：
  1. 明确区分**验证**（是否正确地求解方程）与**确认**（是否求解了正确的方程）；多软件结果散布可暴露实现、网格、模型与边界差异，不能把名义相同的模型视为必然一致。
  2. 介绍从规划（含 PIRT/关注量定义）、验证、确认到可信度评价的流程；关注量与精度要求应由用户先定义。
  3. 代码验证方法包括简单测试、精度阶测试、网格/时间步收敛、代码间对照与 MMS；解验证需考虑迭代、离散与统计（非定常平均时长）误差。
  4. GCI/Richardson 外推需记录网格加密比、观测阶与安全因子，并说明光滑解假设在激波/间断附近的局限。
  5. 确认度量应同时报告数值不确定度与试验不确定度，不能只给一个相对误差百分比；权威标模（如 NASA TMR、ERCOFTAC 等）与数据版本需可追溯。
- **对 CFDAutoPipe 的映射**：适合作为 V&V 计划模板、报告分层与基准数据卡字段设计的参考；本文只提供方法学框架，不替代具体算例的领域评审。

### 2.4 Mani & Dorgan (2023)：工业航空航天 CFD 技术展望（摘要级）

- **文献**：Mori Mani, Andrew J. Dorgan, *A Perspective on the State of Aerospace Computational Fluid Dynamics Technology*, *Annual Review of Fluid Mechanics* 55(1): 431–457, 2023.
- **DOI / 链接**：<https://doi.org/10.1146/annurev-fluid-120720-124800>（Crossref 许可：CC BY 4.0）
- **核对程度**：**仅核对题录与官方摘要**；出版社页面/PDF 对自动获取返回 HTTP 403，未取得全文。因此下文只作高层方向参考，不引用正文细节或具体数值。注意作者是 Mani 与 Dorgan，不是 Spalart 等。
- **可操作要点（均来自摘要层面）**：几何处理、湍流模型、高阶数值算法与面向输出的自适应网格是工业 CFD 的关键主题；摘要强调模型不确定度、数值算法与网格自适应的重要性，并展望“分析认证（certification by analysis）”与基于模型的设计。
- **对 CFDAutoPipe 的映射**：作为路线图背景，说明为什么需要把验证/确认、UQ 与可复现报告纳入流程；不将其摘要表述当作本仓库任何算例的验证依据。

## 3. 与 CFDAutoPipe 当前能力的对应建议

| 环节 | 近期可做（不夸大） | 后续研究 |
|---|---|---|
| 用户关注量与验收口径 | 在项目开始前由用户选定关注指标、精度要求与停止条件；报告列出未量化项 | 多工况自动比较与敏感性汇总 |
| 代码验证 | 固定小算例的网格/时间步序列、观测阶测试、可复现脚本与回归记录 | 在支持自定义源项的求解器上试点 MMS |
| 解验证 | 记录残差、力/力矩窗口、非定常统计窗口与 GCI；区分“流程能运行成功”“诊断记录”“满足验证要求的证据” | 伴随误差估计、目标导向自适应 |
| 确认 | 与 TMR/文献基准对照时写明工况、几何、网格、入口湍流与数据来源；不把参考散布当容差阈值 | 带不确定度的确认度量、模型形式 UQ（如 EPF） |
| 报告与归档 | 报告固定列出：求解器版本、网格/时间步、边界条件、统计窗口、误差来源、限制与未完成项 | 结构化基准数据卡与自动化后处理 |

## 4. 明确限制

- 本文是阅读笔记，不是系统综述，也未对上述文献的全部结论做独立复现。
- 文中提到的论文均未作为 CFDAutoPipe 知识库的已核验 EV 条目入库；若后续要引用其具体数值或条款，须按 `knowledge/REVIEW_CHECKLIST.md` 单独核验、登记证据卡并遵守原文献许可。
- 上述文献的适用范围不同（压气机 RANS、核安全热工水力、通用航空 CFD 等）；不能把其结论直接外推到圆柱 Re=100、NACA 0012 高 Re RANS 或 STAR-CCM+ 内置球体模板。
- CFDAutoPipe 的离线估算、单网格诊断或流程 smoke 均不是经过验证的结果；只有满足声明的验收标准、冻结核对证据并经独立评审的结果才能按相应等级表述。

## 5. 参考文献

1. Matha, M. (2025). *Estimating Turbulence Modeling Uncertainty for Turbomachinery Flows Using Physics-Constrained Eigenspace Perturbations of the Reynolds Stress Tensor* [Doctoral dissertation, Ruhr-Universität Bochum]. https://doi.org/10.13154/294-13451
2. Bull, J. R. (2013). *Turbulence Models with Adaptive Meshing for Industrial CFD* [EngD thesis, Imperial College London]. https://doi.org/10.25560/11050
3. 陈江涛, 肖维, 赵炜, 张培红, 杨福军, 金韬, 郭勇颜, 吴晓军, 陈坚强, 王瑞利, 李立. (2023). 计算流体力学验证与确认研究进展. *力学进展, 53*(3), 626–660. https://doi.org/10.6052/1000-0992-23-012
4. Mani, M., & Dorgan, A. J. (2023). A Perspective on the State of Aerospace Computational Fluid Dynamics Technology. *Annual Review of Fluid Mechanics, 55*(1), 431–457. https://doi.org/10.1146/annurev-fluid-120720-124800
