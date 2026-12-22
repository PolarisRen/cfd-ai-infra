"""Pure parsing of a run's JSONL progress/status events for the WebUI."""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional


_MESH_STAGE_LABELS = {
    "import": "导入",
    "surface": "表面网格",
    "describe": "描述几何",
    "boundaries": "更新边界",
    "regions": "更新区域",
    "volume": "体网格",
    "export": "导出",
    "done": "完成",
    "boundary_layers": "边界层",
}


def _phase(message: str) -> str:
    low = message.lower()
    if "报告" in message or "report" in low:
        return "报告"
    if low in _MESH_STAGE_LABELS:
        return "网格"
    if "网格" in message or "mesh" in low or "pzm" in low:
        return "网格"
    if ("fluent" in low or "求解" in message or "迭代" in message
            or "iterate" in low or "solve" in low):
        return "求解"
    if "配置" in message or "启动" in message or "准备" in message:
        return "准备"
    return "运行"


def latest_progress(events: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Return the latest phase/iteration state.

    ``progress`` events carry done/total; ``status`` events carry a human stage
    message.  A status event after a progress event updates the phase without
    erasing the known iteration count.
    """
    phase = "准备"
    done: Optional[int] = None
    total: Optional[int] = None
    message = ""
    stage_label = ""
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("event") or "")
        if kind == "status":
            message = str(ev.get("message") or "")[:300]
            if message:
                phase = _phase(message)
        elif kind == "progress":
            try:
                done = int(ev.get("done"))
            except (TypeError, ValueError):
                done = None
            try:
                total = int(ev.get("total")) if ev.get("total") else None
            except (TypeError, ValueError):
                total = None
            stage = str(ev.get("stage") or "")
            if stage:
                message = stage
                stage_label = _MESH_STAGE_LABELS.get(stage.lower(), stage)
                phase = _phase(stage)
            elif done is not None:
                phase = "求解"
    percent = None
    if done is not None and total and total > 0:
        percent = max(0.0, min(100.0, 100.0 * done / total))
    return {"phase": phase, "done": done, "total": total,
            "percent": percent, "message": message, "stage_label": stage_label}


def progress_label(state: Dict[str, Any]) -> str:
    done, total = state.get("done"), state.get("total")
    stage = str(state.get("stage_label") or "")
    if done is not None and total:
        base = (f"{state.get('phase', '运行')} · {stage}" if stage
                else f"{state.get('phase', '运行')} ·")
        return f"{base} {done}/{total}"
    return str(state.get("phase") or "运行")
