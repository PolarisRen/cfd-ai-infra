"""Parse the manual bounding-box inputs. Pure, so it is testable without NiceGUI.

Each axis is entered as ``min,max`` (e.g. ``-0.2, 2.0``) because the state holds a BBOX, not a size: an
asymmetric model (leading edge at x=0, trailing edge at x=2) cannot be represented by "length" without
inventing a centre, and the model would then be described wrongly to the LLM.

Contract: ``parse_bbox_inputs(x, y, z) -> (bbox | None, errors)``. On any error the bbox is **None**, so a
caller cannot accidentally write a half-parsed value into the state.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple


def _axis(value: str, name: str, errors: List[str]) -> Optional[Tuple[float, float]]:
    raw = str(value if value is not None else "").replace("，", ",").strip()
    if not raw:
        errors.append(f"{name} 不能为空（示例 -0.2, 2.0）")
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        errors.append(f"{name} 需要两个数（min,max），收到 {raw!r}")
        return None
    try:
        low, high = float(parts[0]), float(parts[1])
    except ValueError:
        errors.append(f"{name} 不是数字：{raw!r}")
        return None
    if not (math.isfinite(low) and math.isfinite(high)):
        errors.append(f"{name} 不能是 inf/nan")
        return None
    if low >= high:
        errors.append(f"{name} 的 min 必须小于 max（收到 {low:g}, {high:g}）")
        return None
    return low, high


def parse_bbox_inputs(x, y, z) -> Tuple[Optional[List[float]], List[str]]:
    """``([xmin,xmax,ymin,ymax,zmin,zmax] | None, errors)``."""
    errors: List[str] = []
    out: List[float] = []
    for value, name in ((x, "X"), (y, "Y"), (z, "Z")):
        pair = _axis(value, name, errors)
        if pair is None:
            continue
        out.extend(pair)
    if errors or len(out) != 6:
        return None, errors or ["尺寸解析失败"]
    return [float(v) for v in out], []


def bbox_to_extents(bbox) -> Tuple[Optional[List[float]], List[str], str]:
    """``(extents, errors, mode)`` for a 3-item (extents) or 6-item (min/max) bbox.

    Finiteness is enforced for BOTH shapes (an inf/nan must never reach the LLM). min<max is checked ONLY for
    the 6-item shape: a 3-item list has no min/max concept, so ``[1, 1, 1]`` is a legal 1x1x1 box.
    """
    try:
        values = [float(v) for v in list(bbox or [])]
    except (TypeError, ValueError):
        return None, ["bbox 含非数字"], ""
    if any(not math.isfinite(v) for v in values):
        return None, ["bbox 含 inf/nan"], ""
    if len(values) == 3:
        if any(v < 0 for v in values):
            return None, ["bbox 尺寸不能为负"], ""
        return values, [], "extents"
    if len(values) == 6:
        for axis, (lo, hi) in zip("xyz", [(values[0], values[1]), (values[2], values[3]),
                                          (values[4], values[5])]):
            if lo >= hi:
                return None, [f"{axis} 轴 min>=max（{lo:g}, {hi:g}）"], ""
        return [values[1] - values[0], values[3] - values[2],
                values[5] - values[4]], [], "minmax"
    return None, [f"bbox 需要 3 或 6 个数，收到 {len(values)} 个"], ""


def bbox_from_domain(domain) -> Tuple[Optional[List[float]], List[str]]:
    """``{"x": [lo,hi], "y": [...], "z": [...]}`` -> ``[x0,x1,y0,y1,z0,z1]`` (axis order preserved).

    Fluent's ``/mesh/check`` and the geometry import both report per-axis (min, max); the state stores the
    interleaved six so a single list carries everything. Order matters: x0,x1 come first.
    """
    try:
        x = [float(v) for v in domain["x"]]
        y = [float(v) for v in domain["y"]]
        z = [float(v) for v in domain["z"]]
    except Exception:  # noqa: BLE001
        return None, ["域范围缺少 x/y/z"]
    if not all(math.isfinite(v) for v in x + y + z):
        return None, ["域范围含 inf/nan"]
    if x[0] >= x[1] or y[0] >= y[1] or z[0] >= z[1]:
        return None, ["域范围某轴 min>=max"]
    return [x[0], x[1], y[0], y[1], z[0], z[1]], []


def prime_result_to_state(result) -> tuple:
    """``(updates | None, errors)`` for a ``default_reader`` result.

    The UI callback must stay dumb: parse -> if errors, notify + keep state untouched; else update. This
    function is that parse, so the "failure must not write dirty state" rule is testable without NiceGUI.
    """
    if not isinstance(result, dict) or str(result.get("source")) != "prime":
        reason = str((result or {}).get("reason") or "Prime 未返回 bbox")
        return None, [reason]
    six, errs = bbox_from_domain(result.get("bbox") or {})
    if errs:
        return None, errs
    unit = str(result.get("units") or "mm")
    return {"geometry_bbox": six, "geometry_bbox_source": "prime",
            "geometry_bbox_unit": unit, "geometry_bbox_kind": "geometry",
            "prefill": [f"{six[0]:.6g}, {six[1]:.6g}", f"{six[2]:.6g}, {six[3]:.6g}",
                        f"{six[4]:.6g}, {six[5]:.6g}"]}, []
