---
name: NACA0012 外气动仿真
description: 使用 Fluent 进行二维外气动分析（稳态、升阻力）
when: ["NACA0012", "外气动", "机翼", "airfoil"]
---
# 执行步骤
1. 确认边界：必须有 inlet、outlet、airfoil（wall）。
2. 设置模型：稳态（steady），湍流模型 k-epsilon-standard。
3. 结果提取：对 airfoil 的力输出（forces），参考值取弦长 1 m、来流方向。
4. 网格：边界层 ≥ 10 层，目标 y+ ≤ 1。

# 判据
- 残差下降 ≥ 3 个量级；升力系数趋于稳定。
- 报告必须写清参考面积与来流条件。
