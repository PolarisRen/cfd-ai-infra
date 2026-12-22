---
name: 共轭传热（CHT）稳态仿真
description: 固体导热 + 流体对流耦合，Fluent 原生（无需 Workbench）
when: ["共轭传热", "CHT", "换热", "散热器", "热耦合"]
---
# 前置
1. 几何必须同时包含流体域与固体域（两个 cell zone），并在 Fluent 中确认为独立的 cell zone。
2. 固体材料需要 k（导热系数）/ ρ / cp；流体材料同样。

# 执行步骤
1. 打开能量方程（energy = true）。
2. 流体域与固体域的接触面必须成对：interface（coupled wall）或共形网格（conformal）。
3. 固体域关闭流动方程（cell zone condition: solid）。
4. 稳态求解，压力-速度耦合用 SIMPLE；能量方程残差目标 ≤ 1e-6。
5. 先跑等温/冷态 50 步稳定流场，再打开能量耦合。
6. 提取：固体最高温度、流体进出口温升、界面热流（wall heat flux）。

# 判据
- 能量残差 ≤ 1e-6，且进出口能量守恒误差 < 2%。
- 固体最高温度在两次 100 步之间变化 < 0.5 K。
- 报告写清环境温度、热源功率与固体材料参数来源。
