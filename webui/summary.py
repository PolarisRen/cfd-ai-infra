"""Human-readable settings summary: what the config ACTUALLY says, compared to the default baseline.

Why this exists
    The chat pane explains itself in prose, and prose can disagree with the file. In the run that
    prompted this, the rationale said "Mach 0.7, 攻角 3.0" while the config wrote force zones
    ``airfoil_upper`` where extraction had produced ``origin-airfoil_upper``. A summary built from the
    YAML, not from the rationale, is the only one that can expose that.

Design
    ``diff_rows`` compares a merged config against the baseline the AI started from and returns only
    what changed, with the baseline value alongside, so "AI 改了什么" is one glance instead of a
    line-by-line reading. ``summarize`` produces the full table (the "显示全部" toggle). Values are
    formatted for humans (list -> "a, b", dict -> "{…}" / count), never as raw YAML.
"""
from __future__ import annotations

#: Section order and per-section field labels. Only fields worth showing are listed; everything else
#: still appears in the "all" mode via the generic walker, so nothing is hidden silently.
_LABELS = {
    "physics": {"mach": "马赫数", "aoa_deg": "攻角(°)", "reynolds": "雷诺数"},
    "fluid": {"model": "求解器", "time": "时间", "temperature": "温度(K)",
              "viscosity_model": "湍流模型", "operating_pressure": "操作压力(Pa)",
              "material": "材料", "density": "密度", "viscosity": "粘度"},
    "geometry": {"file": "几何文件", "units": "几何单位"},
    "mesh": {"engine": "网格引擎", "size": "网格尺寸", "inflation": "边界层数"},
    "solve": {"max_iterations": "迭代次数", "parallel": "并行数", "urf": "松弛因子"},
    "results": {"forces": "力输出区域", "moments": "力矩区域", "export_formats": "导出格式",
                "fields": "导出物理量", "reference": "参考值"},
    "boundary": {"boundaries": "边界条件"},
    "report": {"auto": "自动报告", "format": "报告格式"},
    "output_dir": None,
    "case_file": None,
}

#: Fields that deserve their own line even though they live in a nested section.
_SCALARS = ("output_dir", "case_file", "dimension")


def _fmt(value) -> str:
    if value is None or value == "":
        return "（空）"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        if not value:
            return "（空）"
        keys = list(value)[:6]
        more = "" if len(value) <= 6 else f" …共 {len(value)} 项"
        return ", ".join(str(k) for k in keys) + more
    if isinstance(value, (list, tuple)):
        if not value:
            return "（空）"
        return ", ".join(str(v) for v in list(value)[:8]) + (
            f" …共 {len(value)} 项" if len(value) > 8 else "")
    return str(value)


def _walk(data: dict, prefix: str = ""):
    """Yield ``(dotted_path, value)`` for scalars and non-empty containers."""
    for key, value in (data or {}).items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value and not _is_leaf_dict(path):
            for item in _walk(value, path):
                yield item
        else:
            yield path, value


def _is_leaf_dict(path: str) -> bool:
    """``boundary.boundaries`` is shown as ONE line, not exploded into every boundary."""
    return path in ("boundary.boundaries", "solve.urf", "results.reference")


def _label(path: str) -> str:
    parts = path.split(".")
    if len(parts) == 1:
        return {"output_dir": "输出目录", "case_file": "case 文件",
                "dimension": "维度", "name": "名称"}.get(parts[0], parts[0])
    section, field = parts[0], ".".join(parts[1:])
    return _LABELS.get(section, {}).get(field) or f"{section}.{field}"


def diff_rows(merged: dict, baseline: dict) -> list:
    """Rows for settings whose value differs from the baseline (or is new)."""
    base_flat = dict(_walk(baseline or {}))
    rows = []
    for path, value in _walk(merged or {}):
        old = base_flat.get(path, "（不存在）")
        if _same(old, value):
            continue
        rows.append({"path": path, "label": _label(path),
                     "value": _fmt(value), "was": _fmt(old),
                     "changed": True})
    return rows


def all_rows(merged: dict) -> list:
    """Every shown setting, changed or not (the "显示全部" mode)."""
    return [{"path": p, "label": _label(p), "value": _fmt(v),
             "was": "", "changed": False}
            for p, v in _walk(merged or {})]


def summarize(merged: dict, baseline: dict | None = None, full: bool = False) -> list:
    """``diff`` by default, ``all`` when ``full`` - both as plain row dicts for a table."""
    if full or baseline is None:
        return all_rows(merged)
    return diff_rows(merged, baseline)


def _same(a, b) -> bool:
    """Compare loosely: 5 and "5" are the same setting, dict order is irrelevant."""
    if isinstance(a, dict) and isinstance(b, dict):
        return _fmt(a) == _fmt(b)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return [str(x) for x in a] == [str(x) for x in b]
    return str(a) == str(b)

def mesh_line(data: dict) -> str:
    """The mesh settings as one line, ALWAYS shown (not only when they changed).

    Asked for directly: "我也不知道网格设置如何". A run whose mesh came from a template or from the
    defaults is exactly the case where the operator does not know, so this line never hides.
    """
    mesh = (data or {}).get("mesh") or {}
    if not isinstance(mesh, dict) or not mesh:
        return "网格：（配置里没有 mesh 段）"
    parts = []
    for key in ("engine", "size", "growth", "inflation", "bl_first", "quality_targets",
                "boundary_layer"):
        if key in mesh and mesh[key] not in (None, "", [], {}):
            parts.append(f"{key}={_fmt(mesh[key])}")
    if not parts:
        parts = [f"{k}={_fmt(v)}" for k, v in mesh.items() if v not in (None, "", [], {})]
    return "网格：" + ("; ".join(parts) if parts else "（全部为默认/空）")


def provenance_line(notes) -> str:
    """Where the suggestion came from, derived from the notes that were actually produced.

    "复用知识库模板 demo" and "历史成功工况 2452 条" are not inventions of the UI: advisor says them, and
    they mean part of the config came from someone else's case. Stating that before the operator approves
    is the difference between reviewing a proposal and trusting a black box.
    """
    text = " / ".join(str(n) for n in (notes or []))
    found = []
    if "知识库模板" in text:
        name = ""
        for n in notes or []:
            flag = "知识库模板："
            if flag in str(n):
                name = str(n).split(flag, 1)[1].strip()
                break
        found.append(f"知识库模板 {name}".strip())
    if "历史成功工况" in text:
        count = ""
        for n in notes or []:
            flag = "历史成功工况 "
            if flag in str(n):
                count = str(n).split(flag, 1)[1].split("条", 1)[0].strip()
                break
        found.append(f"历史成功工况 {count} 条".strip())
    if "规则解析" in text:
        found.append("规则解析")
    if "LLM" in text and "不可用" in text:
        found.append("⚠️ LLM 不可用（仅规则/历史）")
    if not found:
        return "来源：LLM 直接生成（未见模板或历史复用）"
    return "来源：" + "；".join(found)
