"""Declarative map of which Fluent GUI operations the platform replaces.

Users coming from the Fluent GUI ask "I used to click X - where is that here?".
This module answers that with an explicit coverage matrix so the boundary of the
automation is visible instead of guessed. Exposed as an MCP tool
(``list_capabilities``) and rendered into the user manual.

Coverage values:
    ``full``    - the tool reproduces the operation faithfully
    ``partial`` - supported for common cases only (see note)
    ``none``    - not covered; use a journal/script or the GUI
"""
from __future__ import annotations

from typing import Any, Dict, List

#: (Fluent GUI path, tool, coverage, note)
CAPABILITY_MATRIX: List[Dict[str, str]] = [
    {"gui": "File → Read → Case / Data", "tool": "read_case",
     "coverage": "full", "note": "支持 .cas/.msh，含 HDF5 (.cas.h5/.msh.h5)"},
    {"gui": "File → Write → Case / Data", "tool": "write_case",
     "coverage": "full", "note": ""},
    {"gui": "File → Export → ASCII", "tool": "export_plane_pressure",
     "coverage": "partial", "note": "仅截面（xy/yz/zx）压力 CSV"},
    {"gui": "File → Import → CAD", "tool": "read_geometry / mesh_chain",
     "coverage": "partial", "note": "读取包围盒+面区域；或直接生成体网格"},
    {"gui": "Define → Materials", "tool": "set_material_ideal_gas",
     "coverage": "partial", "note": "仅 air/理想气体；其它材料需脚本"},
    {"gui": "Define → Operating Conditions", "tool": "set_operating_conditions",
     "coverage": "partial", "note": "操作压力/重力；不含密度场"},
    {"gui": "Define → Boundary Conditions", "tool": "set_boundary",
     "coverage": "partial",
     "note": "pressure-far-field / velocity-inlet / pressure-outlet / wall / "
             "symmetry 由 PyFluent 自动施加；其余类型（如 mass-flow-inlet）"
             "仅在 .jou 注释，需手动设置"},
    {"gui": "Define → Cell Zone Conditions", "tool": "—",
     "coverage": "none", "note": "未覆盖"},
    {"gui": "Define → Solver", "tool": "set_solver_time",
     "coverage": "partial", "note": "steady/transient；不含压力-速度耦合格式"},
    {"gui": "Solve → Methods", "tool": "—",
     "coverage": "none", "note": "未覆盖（用 Fluent 默认格式）"},
    {"gui": "Solve → Controls (URF)", "tool": "—",
     "coverage": "none", "note": "未覆盖（用默认 URF）"},
    {"gui": "Solve → Initialize", "tool": "initialize",
     "coverage": "partial",
     "note": "求解前自动 hybrid/standard 初始化（solve.initialize: auto|hybrid|"
             "standard|none；auto 仅在案例无 .dat 数据时初始化）"},
    {"gui": "Solve → Monitors", "tool": "set_monitors",
     "coverage": "partial", "note": "残差收敛准则 + report plots"},
    {"gui": "Solve → Run Calculation", "tool": "iterate",
     "coverage": "full", "note": ""},
    {"gui": "Report → Forces", "tool": "report_forces",
     "coverage": "full", "note": "Net 压力/粘性/合力；可换算 CL/CD"},
    {"gui": "Report → Surface Integrals", "tool": "export_plane_pressure",
     "coverage": "partial", "note": "仅截面压力"},
    {"gui": "File → Auto Save", "tool": "set_autosave",
     "coverage": "full", "note": ""},
]

_COVERAGE_LABEL = {"full": "完整", "partial": "部分", "none": "未覆盖"}


def list_capabilities() -> List[Dict[str, str]]:
    """Return the coverage matrix (list of rows)."""
    return [dict(row) for row in CAPABILITY_MATRIX]


def coverage_summary() -> Dict[str, int]:
    """Count rows per coverage level."""
    out = {"full": 0, "partial": 0, "none": 0}
    for row in CAPABILITY_MATRIX:
        out[row["coverage"]] = out.get(row["coverage"], 0) + 1
    return out


def capability_report(lang: str = "zh") -> str:
    """Human-readable text table of the matrix."""
    zh = str(lang).lower().startswith("zh")
    head = ("Fluent GUI 路径", "对应工具", "覆盖", "备注") if zh else (
        "Fluent GUI path", "Tool", "Coverage", "Note")
    lines = ["| " + " | ".join(head) + " |",
             "|" + "---|" * len(head)]
    for row in CAPABILITY_MATRIX:
        cov = _COVERAGE_LABEL[row["coverage"]] if zh else row["coverage"]
        lines.append(f"| {row['gui']} | {row['tool']} | {cov} | {row['note']} |")
    return "\n".join(lines)


def as_dict() -> Dict[str, Any]:
    """Full machine-readable view (rows + summary)."""
    return {"rows": list_capabilities(), "summary": coverage_summary()}
