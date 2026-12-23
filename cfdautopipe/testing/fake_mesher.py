"""Deterministic fake mesher / geometry fixtures for offline development.

Used only when the explicit fake backend is active. Produces tiny text
placeholder ``.msh``/``.cas`` files and a synthetic quality log whose metrics
match the real :mod:`cfdautopipe.mesh_advisor` parser, so the existing
mesh-chain logic (recommend -> generate -> quality judge -> report) runs
unchanged.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from cfdautopipe.solver_backend import is_fake_selected
from cfdautopipe.testing.fake_fluent import load_scenario, scenario_from_env

logger = logging.getLogger("cfdautopipe.fake_mesher")

DEFAULT_BBOX = {"x": [-0.5, 1.5], "y": [-0.5, 0.5], "z": [0.0, 0.1]}
DEFAULT_FACE_ZONES = ["wall", "inlet", "outlet", "farfield"]
DEFAULT_QUALITY = {
    "cells": 12345,
    "min_orthogonal_quality": 0.42,
    "max_skewness": 0.38,
}


def _scenario_name(cfg: Any = None) -> Optional[str]:
    if cfg is not None:
        name = getattr(cfg, "_cfa_fake_scenario", None)
        if name:
            return str(name)
    return scenario_from_env()


def _fixture(cfg: Any = None) -> Dict[str, Any]:
    try:
        scenario = load_scenario(_scenario_name(cfg))
    except Exception:  # noqa: BLE001 - a bad env scenario is handled by the solver
        scenario = {}
    mesher = scenario.get("mesher") if isinstance(scenario, dict) else None
    return dict(mesher) if isinstance(mesher, Mapping) else {}


def _cfg_zone_names(cfg: Any) -> List[str]:
    names: List[str] = []
    if cfg is None:
        return names
    try:
        for name in (getattr(getattr(cfg, "boundary", None), "boundaries", None) or {}):
            if str(name) not in names:
                names.append(str(name))
    except Exception:  # noqa: BLE001
        pass
    try:
        for name in (getattr(getattr(cfg, "results", None), "forces", None) or []):
            if str(name) not in names:
                names.append(str(name))
    except Exception:  # noqa: BLE001
        pass
    return names


def _face_zones(cfg: Any = None) -> List[str]:
    fixture = _fixture(cfg)
    zones = fixture.get("face_zones")
    if isinstance(zones, (list, tuple)) and zones:
        return [str(z) for z in zones]
    cfg_zones = _cfg_zone_names(cfg)
    if cfg_zones:
        return cfg_zones
    return list(DEFAULT_FACE_ZONES)


def _bbox(cfg: Any = None) -> Dict[str, List[float]]:
    fixture = _fixture(cfg)
    raw = fixture.get("bbox")
    if isinstance(raw, Mapping):
        out = {}
        for axis in ("x", "y", "z"):
            pair = raw.get(axis)
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                out[axis] = [float(pair[0]), float(pair[1])]
        if out:
            return out
    return {k: list(v) for k, v in DEFAULT_BBOX.items()}


def _dims(cfg: Any = None) -> List[float]:
    fixture = _fixture(cfg)
    raw = fixture.get("dims")
    if isinstance(raw, (list, tuple)) and raw:
        return [float(v) for v in raw]
    bbox = _bbox(cfg)
    return [bbox[a][1] - bbox[a][0] for a in ("x", "y", "z")]


def _quality(cfg: Any = None) -> Dict[str, Any]:
    fixture = _fixture(cfg)
    raw = fixture.get("quality_metrics")
    metrics = dict(DEFAULT_QUALITY)
    if isinstance(raw, Mapping):
        metrics.update({str(k): v for k, v in raw.items()})
    return metrics


def _quality_log_text(cfg: Any = None) -> str:
    metrics = _quality(cfg)
    return (
        "CFDAutoPipe simulated mesh quality log\n"
        f"Minimum orthogonal quality = {float(metrics.get('min_orthogonal_quality', 0.42)):.6g}\n"
        f"Maximum skewness = {float(metrics.get('max_skewness', 0.38)):.6g}\n"
        f"{int(metrics.get('cells', 12345))} cells were created\n"
    )


def _geometry_guard(geometry_file: Any) -> Optional[Dict[str, Any]]:
    src = Path(str(geometry_file))
    if not src.is_file():
        return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                "failure_stage": "input", "failure_kind": "missing_geometry",
                "message": f"geometry not found: {src}"}
    if str(src).lower().endswith((".stl", ".obj")):
        from cfdautopipe.fluent_mesh import _FACET_MSG

        return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                "failure_stage": "input", "failure_kind": "facet_format",
                "message": _FACET_MSG}
    return None


def import_geometry(geometry_file: Any, units: str = "mm",
                    processor_count: int = 4, *, cfg: Any = None,
                    scenario: Optional[str] = None) -> Dict[str, Any]:
    """Fake CAD import: deterministic bbox + face zones, no ANSYS call."""
    guard = _geometry_guard(geometry_file)
    if guard is not None:
        return guard
    bbox = _bbox(cfg)
    dims = _dims(cfg)
    zones = _face_zones(cfg)
    return {
        "success": True,
        "bbox": bbox,
        "dims": dims,
        "face_zones": zones,
        "units": units,
        "simulated": True,
        "message": f"simulated import: {len(zones)} face zones, dims={dims}",
    }


def mesh_geometry(geometry_file: Any, out_mesh: Any, out_case: Any = None,
                  *, cfg: Any = None, on_progress: Any = None,
                  target_size: Optional[float] = None,
                  boundary_layers: Optional[int] = None,
                  sizing_plan: Optional[Mapping[str, Any]] = None,
                  **kwargs: Any) -> Dict[str, Any]:
    """Write placeholder mesh/case + parseable quality log."""
    guard = _geometry_guard(geometry_file)
    if guard is not None:
        return {"success": False, "files": [], "warnings": [],
                "failure_stage": guard.get("failure_stage"),
                "failure_kind": guard.get("failure_kind"),
                "message": guard.get("message")}
    mesh_path = Path(str(out_mesh))
    case_path = Path(str(out_case)) if out_case else mesh_path.with_suffix(".cas")
    mesh_path.parent.mkdir(parents=True, exist_ok=True)
    case_path.parent.mkdir(parents=True, exist_ok=True)
    header = "CFDAutoPipe simulated mesh placeholder\n"
    mesh_path.write_text(
        header + "format=mesh-fixture\n" + f"source={Path(str(geometry_file)).name}\n",
        encoding="utf-8")
    files = [str(mesh_path)]
    if out_case:
        case_path.write_text(
            header + "format=case-fixture\n" + f"source={Path(str(geometry_file)).name}\n",
            encoding="utf-8")
        files.append(str(case_path))
    log_path = mesh_path.parent / f"{mesh_path.stem}_mesh.log"
    log_path.write_text(_quality_log_text(cfg), encoding="utf-8")
    metrics = _quality(cfg)
    zones = _face_zones(cfg)
    if callable(on_progress):
        for idx, stage in ((1, "import"), (2, "surface"), (3, "volume")):
            try:
                on_progress(idx, 3, stage)
            except Exception:  # noqa: BLE001
                pass
    layers = 0
    if boundary_layers is not None:
        try:
            layers = int(boundary_layers)
        except (TypeError, ValueError):
            layers = 0
    n_prism = int(metrics.get("cells", 12345)) if layers > 0 else 0
    return {
        "success": True,
        "files": files,
        "mesh_file": str(mesh_path),
        "case_file": str(case_path) if out_case else "",
        "final_zones": list(zones),
        "warnings": [],
        "log": str(log_path),
        "metrics": dict(metrics),
        "quality_source": "fake-fixture",
        "quality_metrics": dict(metrics),
        "n_prism_cells": n_prism,
        "pid": None,
        "simulated": True,
        "message": f"simulated mesh generated: {len(files)} files, zones={zones}",
    }


def evaluate_quality(mesh_file: Any = "", dimension: str = "3d", *,
                     target_size: float = 0.0, processor_count: int = 2,
                     min_orthogonality: float = 0.10,
                     max_skewness: float = 0.85,
                     cfg: Any = None) -> Dict[str, Any]:
    """Fake mesh quality evaluation using the same judge as the real path."""
    from cfdautopipe import mesh_advisor

    path = Path(str(mesh_file)) if mesh_file else None
    if path is None or not path.is_file():
        return {"success": False, "verdict": "fail", "metrics": {},
                "advice": "", "problems": [f"mesh not found: {mesh_file}"],
                "next_target_size": None,
                "message": f"mesh not found: {mesh_file}"}
    metrics = _quality(cfg)
    info = mesh_advisor._judge(metrics, target_size, min_orthogonality,
                               max_skewness)
    verdict = info["verdict"]
    advice = ("quality is acceptable; proceed to the solver" if verdict == "accept"
              else "quality below target; refine and regenerate")
    return {
        "success": True,
        "verdict": verdict,
        "metrics": metrics,
        "problems": list(info.get("problems") or []),
        "refine_factor": info.get("refine_factor"),
        "next_target_size": info.get("next_target_size"),
        "advice": advice,
        "simulated": True,
        "message": f"verdict={verdict}: {advice}",
    }


def available_for(cfg: Any = None) -> bool:
    """True when the explicit fake backend is active for ``cfg``."""
    return is_fake_selected(cfg)
