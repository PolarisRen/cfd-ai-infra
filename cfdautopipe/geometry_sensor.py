"""Geometry sensor: a small, honest summary of a model for the LLM's context.

Why not hand the file to the model
    A .scdoc is opaque to it; what it can reason about is a few numbers: bounding box, part/face counts, and a
    hint about whether the geometry looks like a fluid domain or a solid. This module produces exactly that,
    and nothing it cannot prove:

      * the reader is INJECTABLE (``reader=``) so the summary logic is testable with no CAD and no licence;
      * the default reader uses PyPrimeMesh when it can open the file, otherwise it returns ``source="none"``
        with an explicit reason - a summary must never pretend it measured something;
      * the domain hint is a *hint* (thin-z -> 2D/quasi-3D), labelled as such, because a thin box can also be
        a solid plate.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

#: Extensions a CAD reader can be expected to open.
CAD_EXTS = (".scdoc", ".scdocx", ".scd", ".step", ".stp", ".x_t", ".xt", ".iges", ".igs")


def _fmt_bbox(bbox) -> Optional[List[float]]:
    try:
        values = [float(v) for v in bbox]
    except Exception:  # noqa: BLE001
        return None
    if len(values) == 6:                       # min/max triples -> extents
        return [round(values[3] - values[0], 6), round(values[4] - values[1], 6),
                round(values[5] - values[2], 6)]
    if len(values) == 3:
        return [round(v, 6) for v in values]
    return None


def dimension_hint(bbox) -> tuple:
    """``(hint, reason)`` from extents: only a HINT - a thin solid plate looks the same as a 2D domain."""
    ext = _fmt_bbox(bbox)
    if not ext or min(ext) <= 0:
        return "", "包围盒不可用"
    smallest, largest = min(ext), max(ext)
    if largest / smallest >= 20:
        return "2d/quasi-3d", (f"最小/最大尺寸比 1:{largest / smallest:.0f}（薄片方向 {ext.index(smallest)} 轴）："
                               "疑似二维/准三维，仍以边界与工况为准")
    return "3d", f"三向尺寸相近（{ext}）：按三维处理"


def prime_root() -> str:
    """Directory that CONTAINS runPrime.bat (…\v251\meshing\Prime), or "".

    Measured: launch_prime(prime_root="…\\v251") failed with "runPrime.bat not found in …v251" - the root
    must be the Prime folder itself, not the Ansys installation root.
    """
    import os

    from pathlib import Path as _P

    candidates = []
    for name, value in os.environ.items():
        if name.startswith("AWP_ROOT") and value:
            candidates.append(_P(value) / "meshing" / "Prime")
    for cand in candidates:
        if (cand / "runPrime.bat").is_file():
            return str(cand)
    return ""


def _degenerate(bb) -> bool:
    try:
        return not (float(bb.xmin) < float(bb.xmax) and float(bb.ymin) < float(bb.ymax)
                    and float(bb.zmin) < float(bb.zmax)) or abs(float(bb.xmin)) > 1e300
    except Exception:  # noqa: BLE001
        return True


def default_reader(file_path: str, *, prime_module=None, launch=None,
                   root: Optional[str] = None) -> Dict[str, Any]:
    """PyPrimeMesh summary: bbox from the imported geometry's TOPO faces.

    Measured chain (2025 R1 + ansys-meshing-prime 0.10.4):
      launch_prime(prime_root=<…/meshing/Prime>) -> 4 s;
      import_cad(.scdoc) -> 42 s, parts: airfoil_10_te / object3dairfoilsurface / component1;
      face_zonelets are 0 on a PURE CAD import; the topology lives in topo_faces (component1: 10);
      SurfaceUtilities.get_bounding_box_of_zonelets(topo_faces) returned the correct box
      (x -19998.5..24998) - same values as the Fluent geometry path.
    So: collect topo_faces across parts, ask for the box, refuse degenerate values.
    """
    try:
        prime = prime_module or __import__("ansys.meshing.prime", fromlist=["prime"])
    except Exception as exc:  # noqa: BLE001
        return {"source": "none", "reason": f"PyPrimeMesh 不可用：{type(exc).__name__}: {exc}"}
    prime_dir = root or prime_root()
    if not prime_dir:
        return {"source": "none",
                "reason": "找不到 runPrime.bat（需要 AWP_ROOT251/meshing/Prime）"}
    launcher = launch or getattr(prime, "launch_prime", None)
    if not callable(launcher):
        return {"source": "none", "reason": "launch_prime 不可用"}
    client = None
    try:
        client = launcher(prime_root=prime_dir, ui_mode="no_gui", timeout=120)
        model = client.model
        params = prime.ImportCadParams(model=model)
        try:
            params.length_unit = prime.LengthUnit.MM      # 显式单位，不靠 CAD 声明
        except Exception:  # noqa: BLE001 - older/newer enum names
            pass
        prime.FileIO(model).import_cad(str(file_path), params)
        topo = []
        for part in model.parts:
            try:
                topo.extend(list(part.get_topo_faces()))
            except Exception:  # noqa: BLE001 - a part without topology is skipped, not fatal
                continue
        if not topo:
            return {"source": "none", "reason": "导入后没有 topo faces（纯 CAD 且无拓扑）"}
        bb = prime.SurfaceUtilities(model).get_bounding_box_of_zonelets(topo)
        if _degenerate(bb):
            return {"source": "none", "reason": f"退化 bbox（{getattr(bb, 'xmin', '?')}）"}
        return {"source": "prime",
                "bbox": {"x": [float(bb.xmin), float(bb.xmax)],
                         "y": [float(bb.ymin), float(bb.ymax)],
                         "z": [float(bb.zmin), float(bb.zmax)]},
                "parts": len(list(model.parts)), "units": "mm"}
    except Exception as exc:  # noqa: BLE001
        return {"source": "none", "reason": f"Prime 读取失败：{type(exc).__name__}: {exc}"}
    finally:
        if client is not None:
            try:
                client.exit()
            except Exception:  # noqa: BLE001
                pass


def get_model_summary(file_path: str, *,
                      reader: Optional[Callable[[str], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Return ``{ok, path, bytes, bbox, parts, faces, dimension_hint, source, reason}``.

    ``ok`` is True only when a reader actually produced a bounding box. A file that exists but cannot be read
    yields ``ok=False`` plus the reason - the caller decides whether to mention it to the model.
    """
    raw = str(file_path or "").strip()
    summary: Dict[str, Any] = {"ok": False, "path": raw, "bytes": 0, "bbox": None,
                               "parts": None, "faces": None, "dimension_hint": "",
                               "hint_reason": "", "source": "none", "reason": ""}
    if not raw:
        summary["reason"] = "未提供模型路径"
        return summary
    path = Path(raw)
    if not path.is_file():
        summary["reason"] = f"文件不存在：{path}"
        return summary
    summary["bytes"] = path.stat().st_size
    if path.suffix.lower() not in CAD_EXTS:
        summary["reason"] = f"后缀不是可读 CAD（{path.suffix}）"
        return summary

    fn = reader or reader_for_default()
    try:
        data = fn(raw) or {}
    except Exception as exc:  # noqa: BLE001
        summary["reason"] = f"读取器抛错：{type(exc).__name__}: {exc}"
        return summary
    summary["source"] = str(data.get("source") or "none")
    bbox = _fmt_bbox(data.get("bbox"))
    if bbox:
        summary["bbox"] = bbox
        hint, why = dimension_hint(bbox)
        summary["dimension_hint"] = hint
        summary["hint_reason"] = why
        summary["ok"] = True
    else:
        summary["reason"] = str(data.get("reason") or "读取器没有给出包围盒")
    for key in ("parts", "faces"):
        value = data.get(key)
        if isinstance(value, int):
            summary[key] = value
    if summary["ok"] and not summary["parts"] and not summary["faces"]:
        summary["reason"] = "仅有包围盒，未取到 parts/faces（部分格式的限制）"
    return summary


def context_for_llm(file_path: Optional[str], *,
                    reader: Optional[Callable] = None) -> Dict[str, Any]:
    """The ``extra_context["geometry"]`` payload: only fields that were measured."""
    if not file_path:
        return {}
    s = get_model_summary(str(file_path), reader=reader)
    out: Dict[str, Any] = {"path": Path(s["path"]).name if s["path"] else "",
                           "source": s["source"]}
    if s["ok"]:
        out.update({"bbox_extents": s["bbox"], "dimension": s["dimension_hint"],
                    "note": s["hint_reason"]})
        if s["parts"]:
            out["parts"] = s["parts"]
        if s["faces"]:
            out["faces"] = s["faces"]
        if s["reason"]:
            out["note"] = (out.get("note") or "") + "；" + s["reason"]
    else:
        out["unavailable"] = s["reason"]
    return out


def reader_for_default() -> Callable[[str], Dict[str, Any]]:
    """The reader used when the caller does not pass one.

    Prime costs ~32 s per import (measured). The click path already has a Fluent bbox for free, and a chat
    turn must not silently pay 32 s for one - so Prime is OPT-IN via CFDAUTOPIPE_PRIME_READER=1 and the
    default returns an explicit "not enabled" reason (which the prompt carries as an unavailable note).
    """
    import os

    if str(os.environ.get("CFDAUTOPIPE_PRIME_READER", "")).strip() in ("1", "true", "yes"):
        return default_reader

    def _meta(_path: str) -> Dict[str, Any]:
        return {"source": "none",
                "reason": "未读取几何尺寸：可点「用 Prime 精确读取（约 32s）」、"
                          "或先点「提取边界」拿 Fluent 的 bbox、或手工填 bbox"}

    return _meta


def six_from_prime(bbox_domain) -> tuple:
    """``{"x":[lo,hi],...}`` -> ``[x0,x1,y0,y1,z0,z1]`` without depending on the WebUI."""
    try:
        x = [float(v) for v in bbox_domain["x"]]
        y = [float(v) for v in bbox_domain["y"]]
        z = [float(v) for v in bbox_domain["z"]]
    except Exception:  # noqa: BLE001
        return None, ["域范围缺少 x/y/z"]
    vals = x + y + z
    if not all(__import__("math").isfinite(v) for v in vals):
        return None, ["域范围含 inf/nan"]
    if x[0] >= x[1] or y[0] >= y[1] or z[0] >= z[1]:
        return None, ["域范围某轴 min>=max"]
    return [x[0], x[1], y[0], y[1], z[0], z[1]], []
