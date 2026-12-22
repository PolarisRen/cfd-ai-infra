"""Generate docs/网格专家规则.md from cfdautopipe.mesh_expert (single source of truth).

Why generated: the document states numeric thresholds (y+, quality, refine steps). If it were hand-written, a
code change would silently leave a doc that contradicts the implementation - worse than no doc. The companion
test re-runs this renderer and fails on any drift.

Run: python scripts/gen_mesh_rules_doc.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import mesh_expert as E  # noqa: E402

OUT = ROOT / "docs" / "网格专家规则.md"


def render() -> str:
    lines = [
        "# 网格专家规则（由代码生成，勿手改）",
        "",
        "> 本文件由 `scripts/gen_mesh_rules_doc.py` 从 `cfdautopipe/mesh_expert.py` 生成。",
        "> 修改阈值请改代码常量，然后重新运行该脚本；`tests/test_mesh_rules_doc.py` 会拦下文档与代码不一致。",
        "",
        "## 1. 壁面 y+ 与湍流模型",
        "",
        "| 湍流模型（前缀匹配） | 推荐 y+ | 理由 |",
        "|---|---|---|",
    ]
    for prefix, yplus, why in E.TURB_Y_PLUS:
        lines.append(f"| `{prefix}` | {yplus:g} | {why} |")
    lines += [
        "",
        "未识别的模型按 **y+ ≈ 1（近壁解析）** 处理，并在建议里说明原因。",
        "",
        "首层高度由 `mesh_advisor.recommend_sizing` 依据来流速度、密度、粘度与该目标 y+ 计算；",
        "缺少 `fluid.temperature`（且给的是马赫数）时**拒绝计算**——声速不能编。",
        "",
        "## 2. 网格质量：请求目标 vs 判定红线",
        "",
        "| 指标 | 请求目标（写入 `mesh.quality_targets`） | 判定红线（触发精化） |",
        "|---|---|---|",
    ]
    lines.append(f"| 最小正交性 | {E.QUALITY_TARGETS['min_orthogonality']:g} "
                 f"| 低于 {E.QUALITY_LIMITS['min_orthogonality']['below']:g} |")
    lines.append(f"| 最大偏斜度 | {E.QUALITY_TARGETS['max_skewness']:g} "
                 f"| 高于 {E.QUALITY_LIMITS['max_skewness']['above']:g} |")
    lines += [
        "",
        "请求目标与判定红线**故意不同**：先向 mesher 要 0.85，超过 0.9 才认为失败并精化。",
        "",
        "## 3. 有界精化（最多 2 轮）",
        "",
        f"`run_mesh_loop(max_rounds={E.REFINE['max_rounds']})`：推荐 → 生成 → 评估 → 精化，逐轮记录参数与判定。",
        "",
        "| 触发条件 | 动作 | 来源常量 |",
        "|---|---|---|",
        f"| `max_skewness` > {E.QUALITY_LIMITS['max_skewness']['above']:g} "
        f"| `target_size` × {E.REFINE['size_factor']:g} | `REFINE['size_factor']` |",
        f"| `min_orthogonality` < {E.QUALITY_LIMITS['min_orthogonality']['below']:g} "
        f"| `growth_rate` − {E.REFINE['growth_step']:g}（下限 {E.REFINE['growth_floor']:g}） "
        "| `REFINE['growth_step'/'growth_floor']` |",
        f"| 实测 y+ 与目标偏离超过 ±{E.REFINE['yplus_tolerance'] * 100:.0f}% "
        "| 首层高度按 1/比值 缩放 | `REFINE['yplus_tolerance']` |",
        "| 质量已达标 | 停止，接受 | — |",
        "| 无可用的确定性调整 | 停止，交人工（不瞎试） | — |",
        "",
        "循环状态：`no_recommendation` / `no_rounds` / `accepted` / `unverified` / `generate_failed` / "
        "`not_converged`。生成失败**立即停止**并注明轮次；参数无变化的一轮不会重复。",
        "",
        "## 4. 缺省物性（有就用，没有才默认，且必须出声）",
        "",
        f"- 未提供 `fluid.density` → 标准空气 `{E.AIR_RHO:g}` kg/m³（附警告行）；",
        f"- 未提供 `fluid.viscosity` → `{E.AIR_MU:g}` kg/(m·s)（附警告行）；",
        f"- 声速用 `a = sqrt(gamma R T)`，`gamma={E.GAMMA:g}`、`R={E.R_AIR:g}` J/(kg·K)；",
        "- **只给马赫数却缺温度** → 直接拒绝（声速不可编）。",
        "",
        "## 5. 工作流选择与已知边界",
        "",
        "- `.scdoc/.step/.x_t/...` 干净 CAD → **Watertight Geometry**（仓库已实现）；",
        "- `.stl/.msh` 面网格 → **Prime** 路径；`fault-tolerant` 工作流**尚未接线**，不要在 UI 上承诺；",
        "- 质量判定依赖评估步骤给出的 `metrics`（`max_skewness` / `min_orthogonality` / `y_plus`）；",
        "  缺指标时只会停止并说明，不会猜测。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
