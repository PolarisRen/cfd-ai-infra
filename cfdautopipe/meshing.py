"""网格控制：尺寸函数、局部加密、边界层。

将网格参数转换为 Fluent journal 命令，供 Fluent 求解前调用。
所有尺寸单位为米（SI），与 config.py 中的几何单位一致。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence


@dataclass
class MeshSizing:
    """全局网格尺寸设置。"""

    base_size: float = 0.01
    max_size: float = 0.1
    min_size: float = 0.001
    growth_rate: float = 1.2
    elements_target: int = 500_000

    def validate(self) -> None:
        if self.base_size <= 0:
            raise ValueError("base_size 必须为正数")
        if self.max_size < self.base_size:
            raise ValueError("max_size 不能小于 base_size")
        if self.min_size > self.base_size:
            raise ValueError("min_size 不能大于 base_size")
        if not (0.8 < self.growth_rate <= 2.0):
            raise ValueError("growth_rate 应在 (0.8, 2.0] 区间")
        if self.elements_target < 100:
            raise ValueError("elements_target 至少为 100")


@dataclass
class LocalRefinement:
    """局部网格加密区域。"""

    name: str
    box: tuple = (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    target_size: float = 0.005
    bias: float = 1.0

    def validate(self) -> None:
        if not self.name:
            raise ValueError("局部加密区域必须命名")
        if len(self.box) != 6:
            raise ValueError("box 必须为 (xmin, ymin, zmin, xmax, ymax, zmax)")
        xmin, ymin, zmin, xmax, ymax, zmax = self.box
        if not (xmin < xmax and ymin < ymax and zmin < zmax):
            raise ValueError("box 尺寸必须为正")
        if self.target_size <= 0:
            raise ValueError("target_size 必须为正数")


@dataclass
class BoundaryLayer:
    """边界层网格（y+ 控制）。"""

    enabled: bool = False
    first_height: float = 0.0001
    layers: int = 10
    growth: float = 1.15
    mid_height: float = 0.001
    target_y_plus: float = 30.0

    def validate(self) -> None:
        if self.enabled:
            if self.first_height <= 0:
                raise ValueError("first_height 必须为正数")
            if self.layers < 1:
                raise ValueError("layers 至少为 1")
            if not (1.0 < self.growth <= 2.0):
                raise ValueError("growth 应在 (1.0, 2.0]")
            if self.mid_height < self.first_height:
                raise ValueError("mid_height 不能小于 first_height")

    @property
    def total_height(self) -> float:
        if not self.enabled:
            return 0.0
        total = 0.0
        h = self.first_height
        for _ in range(self.layers):
            total += h
            h *= self.growth
        return total


@dataclass
class MeshPlan:
    """完整网格方案，聚合全局尺寸、局部加密与边界层。"""

    sizing: MeshSizing = field(default_factory=MeshSizing)
    refinements: List[LocalRefinement] = field(default_factory=list)
    boundary_layer: BoundaryLayer = field(default_factory=BoundaryLayer)
    algorithm: str = "poly_hedge"
    method: str = "tet"

    def validate(self) -> None:
        self.sizing.validate()
        self.boundary_layer.validate()
        for r in self.refinements:
            r.validate()
        if self.algorithm not in ("poly_hedge", "hedge", "dual", "pave", "wm"):
            raise ValueError(f"不支持的网格算法: {self.algorithm}")
        if self.method not in ("tet", "hex", "prism"):
            raise ValueError(f"不支持的网格方法: {self.method}")

    @property
    def total_cells_estimate(self) -> int:
        base = self.sizing.elements_target
        extra = 0
        for r in self.refinements:
            ratio = (self.sizing.base_size / r.target_size) ** 3
            vol = abs(r.box[3] - r.box[0]) * abs(r.box[4] - r.box[1]) * abs(r.box[5] - r.box[2])
            if vol > 0:
                extra += int(vol / (r.target_size ** 3) * 0.5)
        return base + extra

    def to_fluent_commands(self) -> List[str]:
        cmds = ["// ===== Mesh Setup ====="]
        cmds.append(f"define/grid/sizing/base_size {self.sizing.base_size:.6e}")
        cmds.append(f"define/grid/sizing/max_size {self.sizing.max_size:.6e}")
        cmds.append(f"define/grid/sizing/min_size {self.sizing.min_size:.6e}")
        cmds.append(f"define/grid/growth_rate {self.sizing.growth_rate:.3f}")
        for r in self.refinements:
            xmin, ymin, zmin, xmax, ymax, zmax = r.box
            cmds.append(
                f"define/grid/sizing/local {r.name} "
                f"{xmin:.6e} {ymin:.6e} {zmin:.6e} "
                f"{xmax:.6e} {ymax:.6e} {zmax:.6e} {r.target_size:.6e}"
            )
        if self.boundary_layer.enabled:
            bl = self.boundary_layer
            cmds.append("define/grid/boundary_layer/enable on")
            cmds.append(f"define/grid/boundary_layer/first_height {bl.first_height:.6e}")
            cmds.append(f"define/grid/boundary_layer/layers {bl.layers}")
            cmds.append(f"define/grid/boundary_layer/growth {bl.growth:.3f}")
            cmds.append(f"define/grid/boundary_layer/mid_height {bl.mid_height:.6e}")
        cmds.append(f"mesh/method {self.method}")
        cmds.append(f"mesh/algorithm {self.algorithm}")
        cmds.append("mesh/generate")
        return cmds

    def summary(self) -> str:
        lines = [
            f"算法: {self.algorithm} / {self.method}",
            f"基础尺寸: {self.sizing.base_size:.6e} m",
            f"目标单元数: {self.sizing.elements_target:,}",
            f"估算总单元数: {self.total_cells_estimate:,}",
            f"局部加密区域: {len(self.refinements)} 个",
        ]
        if self.boundary_layer.enabled:
            bl = self.boundary_layer
            lines.append(
                f"边界层: {bl.layers} 层, 首层 {bl.first_height:.6e} m, "
                f"总厚 {self.boundary_layer.total_height:.6e} m"
            )
        return "\n".join(lines)


def build_mesh_plan(
    sizing: Optional[MeshSizing] = None,
    refinements: Optional[Sequence[LocalRefinement]] = None,
    boundary_layer: Optional[BoundaryLayer] = None,
    algorithm: str = "poly_hedge",
    method: str = "tet",
) -> MeshPlan:
    """便捷构造函数。"""
    plan = MeshPlan(
        sizing=sizing or MeshSizing(),
        refinements=list(refinements or []),
        boundary_layer=boundary_layer or BoundaryLayer(),
        algorithm=algorithm,
        method=method,
    )
    plan.validate()
    return plan


def compute_y_plus(
    u_inf: float,
    nu: float,
    y_wall: float,
    rho: float = 1.225,
) -> float:
    """估算壁面 y+ 值（基于对数律）。

    u_inf: 来流速度 (m/s)
    nu: 运动黏度 (m^2/s)
    y_wall: 壁面距离 (m)
    rho: 流体密度 (kg/m^3)
    """
    if u_inf <= 0 or nu <= 0 or y_wall <= 0 or rho <= 0:
        raise ValueError("y+ 计算参数必须为正数")
    mu = nu * rho
    u_tau = _estimate_friction_velocity(u_inf, y_wall, rho, nu)
    return (u_tau * y_wall) / nu


def _estimate_friction_velocity(
    u_inf: float, y_wall: float, rho: float, nu: float
) -> float:
    """用 Blasius 平板近似估算摩擦速度 u_tau。"""
    x = y_wall * 10.0
    if x <= 0:
        return u_inf * 0.05
    re_x = (u_inf * x) / nu
    if re_x < 5e5:
        c_f = 0.664 / math.sqrt(re_x)
    else:
        c_f = 0.455 / (math.log10(re_x) - 8.5) ** 2
    c_f = max(c_f, 1e-6)
    return u_inf * math.sqrt(c_f / 2.0)
