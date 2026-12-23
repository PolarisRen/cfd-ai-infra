"""PyPrimeMesh integration (real headless meshing, with boundary layers).

Verified on ANSYS 2025 R1 / ansys-meshing-prime 0.10.4
(``scripts/probe_prime_v3b.py 200`` -> surface 4.5s, ``n_prism_cells=110``):

    import_cad -> PartSummary gate -> Surfer.mesh_topo_faces(constant_size)
    -> PrismControl(growth params + LABELS glob scope) -> AutoMesh -> export .msh

Design notes (all probe-verified):

* **PartSummary gate** runs first; an empty part (no topo faces / face
  zonelets) stops with a human message instead of meshing nothing.
* **Characteristic scale**: :data:`DEFAULT_PRIME_SIZE` is the probe-measured
  C-grid size; a coarser->finer bisection is the fallback when it fails.
* **Boundary layers** use the ``Add Boundary Layers`` equivalent at the Prime
  API level (``PrismControl``). The scope is built **by code** as a glob from
  *exact* label matches (never a user glob passthrough); an empty scope is
  fail-closed (empty scope == zero layers == a silent lie).
* **Unit convention**: ``bl_first_height`` is in the SAME unit as ``units``
  (geometry units), NOT metres. A magnitude sanity check rejects a first height
  larger than 10% of the domain size (almost always a metre/mm mix-up).
* ``GetGrowthParams`` is unimplemented in 0.10.4, so the read-back is skipped
  and the **runtime product** (``PartSummary.n_prism_cells``) is the acceptance.
* Zero prism cells while boundary layers were requested is **fail-closed**
  (never a silent no-layer delivery).
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("cfdautopipe.prime_mesh")

#: probe-measured characteristic size for the bundled C-grid (airfoil.scdoc);
#: `probe_prime_v3b.py 200` -> surface mesh ok in 4.5s. Fallback sizes coarser.
DEFAULT_PRIME_SIZE = 200.0
#: coarser -> finer fallback when the requested/default size fails.
_FALLBACK_SIZES: Tuple[float, ...] = (400.0, 200.0, 100.0, 50.0)


class _Timeout:
    """Sentinel: a single surface stage exceeded its timeout (fail-closed)."""


_TIMEOUT = _Timeout()


def _mesh_topo_faces_with_timeout(prime: Any, model: Any, part: Any,
                                  topo: Any, size: float,
                                  timeout: Optional[float]) -> Any:
    """Run the blocking gRPC surface call under a wall-clock timeout.

    Python cannot kill a thread, so "timeout" here means **abandon**: the call
    keeps running in a **daemon** worker (so a stuck gRPC call can never block
    process exit) while we stop waiting. The caller then leaves
    ``launch_prime`` (which terminates the server) so the orphan call dies on a
    broken connection - that exception is caught and logged here (never a bare
    stderr trace). Returns the SurferResults, ``None`` on error, or ``_TIMEOUT``.
    """
    box: Dict[str, Any] = {}

    def _work() -> None:
        try:
            box["r"] = prime.Surfer(model).mesh_topo_faces(
                part_id=part.id, topo_faces=topo,
                params=prime.SurferParams(model=model, constant_size=size))
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc
            logger.warning("prime surface size=%g call abandoned (kernel "
                           "terminated): %s", size, exc)

    t = threading.Thread(target=_work, daemon=True)
    t.start()
    t.join(timeout=float(timeout) if timeout else None)
    if t.is_alive():
        return _TIMEOUT
    if "err" in box:
        return None
    return box.get("r")


def _remesh_face_zonelets_with_timeout(prime: Any, model: Any, part: Any,
                                       zonelets: Any, size: float,
                                       timeout: Optional[float]) -> Any:
    """Daemon/timeout wrapper for faceted parts without topology (STL).

    ``Surfer.mesh_topo_faces`` has no topo faces to act on for a faceted STL
    import; it leaves the raw CAD triangles in place (long end-cap spokes).
    ``Surfer.remesh_face_zonelets`` actually re-triangulates those zonelets.
    The same abandon-on-timeout contract as the topo-face helper applies.
    """
    box: Dict[str, Any] = {}

    def _work() -> None:
        try:
            box["r"] = prime.Surfer(model).remesh_face_zonelets(
                part_id=part.id, face_zonelets=zonelets, edge_zonelets=[],
                params=prime.SurferParams(model=model, constant_size=size))
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc
            logger.warning("prime remesh_face_zonelets size=%g call abandoned "
                           "(kernel terminated): %s", size, exc)

    t = threading.Thread(target=_work, daemon=True)
    t.start()
    t.join(timeout=float(timeout) if timeout else None)
    if t.is_alive():
        return _TIMEOUT
    if "err" in box:
        return None
    return box.get("r")


def available() -> bool:
    try:
        import ansys.meshing.prime as _p  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _prime_root() -> Optional[str]:
    """Locate the Prime install (contains runPrime.bat)."""
    import os
    env = os.environ.get("PRIME_ROOT")
    if env and Path(env, "runPrime.bat").is_file():
        return env
    awp = os.environ.get("AWP_ROOT251") or os.environ.get("ANSYSDIR")
    if awp:
        cand = Path(awp) / "meshing" / "Prime"
        if (cand / "runPrime.bat").is_file():
            return str(cand)
    return None


def _assemble_glob(names: List[str]) -> str:
    """Build a glob from exact names via their longest common prefix.

    User input is never passed through as a glob (a bad user pattern would
    silently match nothing -> empty scope -> zero layers). "airfoil_upper",
    "airfoil_lower" -> "airfoil_*". A single name stays exact.
    """
    names = [str(n) for n in names if str(n).strip()]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    import os

    pre = os.path.commonprefix(names)
    # trim to a separator boundary so the glob cannot bleed into a sibling
    cut = max(pre.rfind("_"), pre.rfind("-"), pre.rfind("."))
    pre = pre[:cut + 1] if cut >= 0 else pre
    return (pre + "*") if pre else ""


def _resolve_wall_glob(labels: List[str], bl_walls: List[str]) -> Tuple[str, List[str]]:
    """Resolve config wall names to a Prime label glob (exact-first).

    Returns ``(glob, missing)``. Uses ``mesh_advisor._match_zones`` (exact-first)
    - the same matcher as the watertight path, so the two cannot drift.
    """
    from cfdautopipe import mesh_advisor

    if not bl_walls:
        return "", ["<no bl_walls declared>"]
    matched: List[str] = []
    missing: List[str] = []
    bare_labels = {str(z).lower().replace("origin-", ""): z for z in labels}
    for w in bl_walls:
        m = mesh_advisor._match_zones(labels, str(w))
        if not m:
            # The CAD/import name (origin-airfoil_te) differs from the Prime label (airfoil_te).
            bare = str(w).lower().replace("origin-", "")
            if bare in bare_labels:
                m = [bare_labels[bare]]
        if not m:
            cand = [z for z in labels if str(z).lower().endswith(str(w).lower().replace("origin-", ""))]
            if len(cand) == 1:
                m = cand
        if not m:
            missing.append(str(w))
        for z in m:
            if z not in matched:
                matched.append(z)
    return _assemble_glob(matched), missing


def _unit_sanity(first_height: Optional[float], size: Optional[float]) -> Optional[str]:
    """Reject a first height that suggests a metre/mm unit mix-up."""
    if first_height is None:
        return None
    try:
        fh = float(first_height)
        sz = float(size) if size else None
    except (TypeError, ValueError):
        return f"first_height 不是数值: {first_height!r}"
    if fh <= 0:
        return f"first_height 必须为正: {fh}"
    if sz and sz > 0 and fh > 0.1 * sz:
        return (f"first_height={fh} 超过域尺寸 {sz} 的 10%：疑似单位错误。"
                "bl_first_height 必须与 geometry.units 同单位（非米制）。")
    return None


def _summary(prime: Any, model: Any, part: Any) -> Any:
    return part.get_summary(prime.PartSummaryParams(model=model, print_mesh=True))


#: cell-quality measures we read back (raw, no threshold - the wiring batch is
#: read-only; the threshold decision waits for more probe samples).
_QUALITY_MEASURES = ("SKEWNESS", "ASPECTRATIO", "INVERSEORTHOGONAL")


def _read_volume_quality(prime: Any, model: Any, warnings: List[str]) -> Dict[str, Any]:
    """Native Prime volume-quality read (structured, not a transcript).

    Returns ``{"quality_source": "prime-api", "quality_metrics": {...}}`` on
    success, or ``{"quality_source": "n/a-prime-api", "quality_error": ...}`` on
    failure - **always with an open warning** (never a silent fallback to the
    bare ``n/a-prime`` marker).
    """
    try:
        measures = [getattr(prime.CellQualityMeasure, n) for n in _QUALITY_MEASURES]
        res = prime.VolumeSearch(model).get_volume_quality_summary(
            prime.VolumeQualitySummaryParams(model=model,
                                             cell_quality_measures=measures))
        if getattr(res, "error_code", 0):
            raise RuntimeError(f"error_code={getattr(res, 'error_code', None)}")
        metrics: Dict[str, Any] = {}
        for rp in (getattr(res, "quality_results_part", None) or []):
            name = str(getattr(rp, "measure_name", "") or "")
            if not name:
                continue
            metrics[name] = {
                "min": getattr(rp, "min_quality", None),
                "max": getattr(rp, "max_quality", None),
                "n_found": getattr(rp, "n_found", None),
                "limit": getattr(rp, "quality_limit", None),
            }
        if not metrics:
            raise RuntimeError("quality API returned no measures")
        return {"quality_source": "prime-api", "quality_metrics": metrics}
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        warnings.append(f"质量 API 调用失败：{reason}")
        logger.warning("prime volume quality read failed: %s", reason)
        return {"quality_source": "n/a-prime-api", "quality_error": reason}


def mesh_geometry(geometry_file: str, out_case: str, *,
                  target_size: Optional[float] = None,
                  local_size: Optional[float] = None,
                  local_zones: Optional[List[str]] = None,
                  boundary_layers: int = 0,
                  bl_walls: Optional[List[str]] = None,
                  zone_names: Optional[List[str]] = None,
                  bl_first_height: Optional[float] = None,
                  bl_growth: Optional[float] = None,
                  units: str = "mm",
                  on_progress: Optional[Any] = None,
                  stage_timeout: float = 600.0,
                  remesh_surface: bool = False) -> Dict[str, Any]:
    """Headless Prime meshing -> Fluent-Meshing ``.msh`` (with prisms if asked).

    ``bl_first_height`` is in ``units`` (geometry units), NOT metres.
    ``remesh_surface=True`` re-triangulates faceted (no-topology) inputs such
    as STL with ``Surfer.remesh_face_zonelets`` instead of the no-op topo-face
    path; it is opt-in so the default behaviour is unchanged.
    """
    def _fail(msg: str, stage: str, **extra: Any) -> Dict[str, Any]:
        return {"success": False, "files": [], "failure_stage": stage,
                "message": msg, "engine_used": "ansys-meshing", **extra}

    try:
        import ansys.meshing.prime as prime
        from ansys.meshing.prime.internals.config import ConnectionType
    except Exception as exc:  # noqa: BLE001
        return _fail(f"ansys-meshing-prime not installed: {exc}", "env")

    # The declared geometry unit must reach Prime explicitly. ImportCadParams
    # defaults to MM regardless of this wrapper's ``units`` argument; ignoring
    # it silently mislabels a metre CAD as millimetres (1000x coordinate blow-up
    # when the unitless legacy .msh is later read by Fluent as metres).
    _unit_names = {"m": "M", "mm": "MM", "cm": "CM", "um": "UM", "in": "IN", "ft": "FT"}
    _unit_key = str(units or "").strip().lower()
    if _unit_key not in _unit_names:
        return _fail(
            f"unsupported geometry units {units!r}; expected one of {sorted(_unit_names)}",
            "units")
    unit_enum = getattr(prime.LengthUnit, _unit_names[_unit_key])

    src = Path(geometry_file)
    if not src.is_file():
        return _fail(f"geometry not found: {src}", "input")
    out = Path(out_case)
    out.parent.mkdir(parents=True, exist_ok=True)
    msh = out.with_suffix(".msh")

    size = float(target_size) if target_size else DEFAULT_PRIME_SIZE
    # never let the bundled-C-grid probe value masquerade as user intent
    size_source = "explicit" if target_size else "default-prime"
    want_bl = int(boundary_layers or 0) > 0
    warnings: List[str] = []

    try:
        with prime.launch_prime(prime_root=_prime_root(),
                                connection_type=ConnectionType.GRPC_INSECURE) as ps:
            model = ps.model
            if on_progress is not None:
                try:
                    on_progress(1, 7, "import")
                except Exception:  # noqa: BLE001
                    pass
            res = prime.FileIO(model).import_cad(
                src.as_posix(), prime.ImportCadParams(model=model, length_unit=unit_enum))
            if getattr(res, "error_code", 0):
                return _fail(f"Prime import_cad failed: {res.error_code}",
                             "part_gate")

            # ---- PartSummary gate (fail-closed on empty CAD) -------------
            rows = []
            for p in list(model.parts):
                try:
                    s = _summary(prime, model, p)
                    rows.append((p, getattr(s, "n_topo_faces", 0) or 0,
                                 getattr(s, "n_face_zonelets", 0) or 0))
                except Exception:  # noqa: BLE001
                    rows.append((p, 0, 0))
            cand = next(((p, tf) for (p, tf, fz) in rows if tf > 0), None)
            if cand is None:
                cand = next(((p, fz) for (p, tf, fz) in rows if fz > 0), None)
            if cand is None:
                return _fail(
                    "Prime 导入得到空 part（无拓扑面/面片）：请检查 CAD "
                    "（需单一闭合实体，STEP 优先）", "part_gate",
                    parts=[getattr(p, "name", "?") for (p, _tf, _fz) in rows])
            part = cand[0]
            topo = list(part.get_topo_faces())
            use_remesh = bool(remesh_surface) and not topo
            surface_zonelets: List[int] = []
            if use_remesh:
                surface_zonelets = [int(x) for x in part.get_face_zonelets()]
                if not surface_zonelets:
                    return _fail(
                        "remesh_surface=True 需要 faceted part 的 face zonelets，"
                        "但该 part 没有可重构的面 zonelet", "surface")
            elif remesh_surface and topo:
                warnings.append(
                    "remesh_surface=True 仅适用于无拓扑面的 faceted 输入（如 STL）；"
                    "该 part 有拓扑面，仍使用 mesh_topo_faces。")

            # ---- optional body-local size (HardSizing on labels) ----------
            # Without this, a 300 mm farfield size also controls the airfoil surface, so a 10 mm
            # boundary-layer-capable surface is impossible. The pattern mirrors Fluent Meshing's
            # Add Local Sizing but uses Prime's SizeControl.
            if local_size and local_size > 0 and local_zones:
                labels = [str(x) for x in part.get_labels()]
                glob, missing = _resolve_wall_glob(labels, list(local_zones))
                if missing or not glob:
                    return _fail(
                        f"local sizing zones not found in Prime labels: {missing}; "
                        f"available={labels}", "local_sizing")
                try:
                    sc = model.control_data.create_size_control(prime.SizingType.HARD)
                    sc.set_suggested_name("cfa_local")
                    sc.set_scope(prime.ScopeDefinition(
                        model=model, entity_type=prime.ScopeEntity.FACEZONELETS,
                        evaluation_type=prime.ScopeEvaluationType.LABELS,
                        label_expression=glob))
                    sc.set_hard_sizing_params(prime.HardSizingParams(
                        model=model, min=float(local_size), growth_rate=1.2))
                    logger.info("prime local size=%g on %s", local_size, glob)
                except Exception as exc:  # noqa: BLE001
                    return _fail(f"Prime local sizing failed: {exc}", "local_sizing")

            # ---- surface mesh (adaptive coarse->fine) --------------------
            if on_progress is not None:
                try:
                    on_progress(2, 7, "surface")
                except Exception:  # noqa: BLE001
                    pass
            sizes = [size] + [s for s in _FALLBACK_SIZES if s != size]
            n_bands = len(sizes)
            sres = None
            used = size
            timed_out = None
            for k, sz in enumerate(sizes, 1):
                # heartbeat: the GUI must always answer "which band, how long,
                # how many left" - never a silent spinner.
                if on_progress is not None:
                    try:
                        on_progress(2, 7, "surface",
                                    detail=f"size={sz:g}（第 {k}/{n_bands} 档）")
                    except Exception:  # noqa: BLE001
                        pass
                t0 = time.time()
                if use_remesh:
                    r = _remesh_face_zonelets_with_timeout(
                        prime, model, part, surface_zonelets, sz,
                        timeout=stage_timeout)
                else:
                    r = _mesh_topo_faces_with_timeout(
                        prime, model, part, topo, sz, timeout=stage_timeout)
                if r is _TIMEOUT:
                    # fail-closed: do NOT try the next band, do NOT degrade to
                    # another engine. Abandoning the call + leaving the
                    # launch_prime context kills the kernel.
                    timed_out = sz
                    logger.warning("prime surface size=%g timed out after %gs",
                                   sz, stage_timeout)
                    break
                if r is None:
                    continue  # orphan exception already logged by the helper
                elapsed = time.time() - t0
                if getattr(r, "error_code", 0) == 0:
                    sres, used = r, sz
                    logger.info("prime surface size=%g -> %.1fs", sz, elapsed)
                    break
                logger.info("prime surface size=%g failed (error_code=%s, %.1fs)",
                            sz, getattr(r, "error_code", None), elapsed)
            if timed_out is not None:
                return _fail(
                    f"表面网格 size={timed_out:g} 超 {stage_timeout:g}s 未完成，"
                    "已中止（可调 mesh.stage_timeout_sec）", "surface_timeout")
            if sres is None:
                return _fail("Prime 表面网格生成失败（所有尺寸档均失败）",
                             "surface")
            size = used

            # ---- boundary layers (PrismControl; LABELS glob scope) -------
            n_prism = 0
            if want_bl:
                # 2025 R1: enable stair-step compression so thin TE sections shrink/cut instead of
                # failing the whole AutoMesh. Measured API: PrismStairStep.set_default(...).
                try:
                    prime.PrismStairStep.set_default(check_proximity=True,
                                                     gap_factor_scale=0.2)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"PrismStairStep 设置失败：{exc}")
                fh = bl_first_height
                msg = _unit_sanity(fh, size)
                if msg:
                    return _fail(msg, "bl_units")
                labels = [str(x) for x in part.get_labels()]
                glob, missing = _resolve_wall_glob(labels, list(bl_walls or []))
                if missing or not glob:
                    return _fail(
                        "边界层壁面名未在 Prime labels 中解析到："
                        f"{missing}；请核对 bl_walls（可用 labels: {labels}）",
                        "bl_scope")
                ctl = model.control_data.create_prism_control()
                try:
                    ctl.set_suggested_name("cfa_bl")
                except Exception:  # noqa: BLE001
                    pass
                ctl.set_growth_params(prime.PrismControlGrowthParams(
                    model=model,
                    offset_type=prime.PrismControlOffsetType.UNIFORM,
                    n_layers=int(boundary_layers),
                    growth_rate=float(bl_growth or 1.2),
                    first_height=float(fh) if fh is not None else None))
                ctl.set_surface_scope(prime.ScopeDefinition(
                    model=model, entity_type=prime.ScopeEntity.FACEZONELETS,
                    evaluation_type=prime.ScopeEvaluationType.LABELS,
                    label_expression=glob))
                if on_progress is not None:
                    try:
                        on_progress(3, 7, "boundary_layers")
                    except Exception:  # noqa: BLE001
                        pass

            # ---- volume mesh --------------------------------------------
            if on_progress is not None:
                try:
                    on_progress(4, 7, "volume")
                except Exception:  # noqa: BLE001
                    pass
            amparams = prime.AutoMeshParams(
                model=model, max_size=size,
                volume_fill_type=prime.VolumeFillType.TET,
                prism=prime.PrismParams(model=model),
                tet=prime.TetParams(model=model))
            if want_bl:
                amparams.prism_control_ids = [ctl.id]
            amres = prime.AutoMesh(model).mesh(part_id=part.id,
                                               automesh_params=amparams)
            if getattr(amres, "error_code", 0):
                return _fail(
                    f"Prime 体网格失败: {getattr(amres, 'message', '')}",
                    "volume")

            s = _summary(prime, model, part)
            n_prism = int(getattr(s, "n_prism_cells", 0) or 0)
            if want_bl and n_prism <= 0:
                # runtime product is the acceptance; a "green" control with zero
                # prism cells is a delivery that does not match the request.
                return _fail(
                    "请求了边界层但 Prime 产物 n_prism_cells=0：拒绝交付"
                    "（参数绿灯不等于层生成）", "zero_layers")

            # ---- native quality read (read-only; no threshold this batch) --
            quality = _read_volume_quality(prime, model, warnings)

            # ---- export .msh (cff_format=False required on 0.10.4) -------
            if on_progress is not None:
                try:
                    on_progress(6, 7, "export")
                except Exception:  # noqa: BLE001
                    pass
            # Prime exports one merged "wall" unless the face zonelets carry their own zones. Create a face
            # zone per wall label first, so Fluent gets airfoil_upper/lower/te as separate boundary zones
            # (measured: without this the .msh had a single wall zone and CL/CD could not be reported).
            _zone_names = []
            _zone_skipped = []
            try:
                _labels = [str(l) for l in part.get_labels()]
                _candidates = [str(x) for x in (zone_names or [])] + \
                    [str(x) for x in (bl_walls or [])]
                _want = []
                for _w in _candidates:
                    _bare = _w.lower().replace("origin-", "")
                    _hit = [l for l in _labels
                            if str(l).lower().replace("origin-", "") == _bare]
                    if not _hit:
                        _tail = [l for l in _labels
                                 if str(l).lower().replace("origin-", "").endswith(_bare)]
                        _hit = _tail if len(_tail) == 1 else []
                    if _hit and str(_hit[0]) not in _want:
                        _want.append(str(_hit[0]))
                if not _want:
                    # no usable config names: convert every named CAD label (generic fallback)
                    _want = list(_labels)
                for _label in _want:
                    # Isolate each label: a body/volume label (for example
                    # poc_all_bodies) has no face entities and must not abort the
                    # loop before later face labels (sym-1/sym-2) get zones.
                    try:
                        _npp = prime.NamePatternParams(model=model)
                        _topo = list(part.get_topo_faces_of_label_name_pattern(
                            str(_label), _npp))
                        _zlets = [] if _topo else list(
                            part.get_face_zonelets_of_label_name_pattern(
                                str(_label), _npp))
                        if not _topo and not _zlets:
                            _zone_skipped.append(str(_label))
                            continue
                        _zres = model.create_zone(str(_label), prime.ZoneType.FACE)
                        _zid = int(getattr(_zres, "zone_id", 0) or 0)
                        if not _zid:
                            raise RuntimeError(f"create_zone({_label}) returned no id")
                        if _topo:
                            part.add_topo_entities_to_zone(_zid, _topo)
                            _zone_names.append(f"{_label}({len(_topo)} topo)")
                        else:
                            part.add_zonelets_to_zone(_zid, _zlets)
                            _zone_names.append(f"{_label}({len(_zlets)})")
                    except Exception as _one_exc:  # noqa: BLE001
                        warnings.append(
                            f"按 label 建面区跳过 {_label}: "
                            f"{type(_one_exc).__name__}: {_one_exc}")
                if _zone_names:
                    warnings.append("导出前按 label 建面区：" + ", ".join(_zone_names))
                if _zone_skipped:
                    warnings.append(
                        "以下 label 没有面实体，未建 FACE zone（体积/实体标签不应作为面区）："
                        + ", ".join(_zone_skipped))
            except Exception as _exc:  # noqa: BLE001
                warnings.append(f"按 label 建面区失败（导出可能合并 wall）：{type(_exc).__name__}: {_exc}")
            prime.FileIO(model).export_fluent_meshing_mesh(
                msh.as_posix(),
                prime.ExportFluentMeshingMeshParams(model=model,
                                                    cff_format=False))
            if not msh.is_file() or msh.stat().st_size <= 0:
                return _fail("Prime 导出未产生 .msh", "export")

            try:
                _n_cells = int(getattr(s, "n_cells", 0) or 0)
            except Exception:  # noqa: BLE001
                _n_cells = 0
            out = {"success": True, "engine_used": "ansys-meshing",
                   "n_cells": _n_cells,
                   "files": [str(msh)], "warnings": warnings,
                   "target_size": size, "size_source": size_source,
                   "n_prism_cells": n_prism,
                   "boundary_layers": int(boundary_layers or 0),
                   "length_unit": unit_enum.name,
                   "surface_strategy": ("remesh_face_zonelets"
                                        if use_remesh else "mesh_topo_faces"),
                   "final_labels": [str(x) for x in part.get_labels()],
                   "message": (f"Prime mesh written: {msh.name}"
                               + (f" (+{n_prism} prism cells)" if want_bl
                                  else ""))}
            if unit_enum != prime.LengthUnit.M:
                warnings.append(
                    f"Prime 导入/导出坐标单位为 {unit_enum.name}；legacy .msh 不带单位，"
                    "Fluent 读回可能按 m 解释：交付前必须回读核对 bbox/体积并做单位换算。")
            out.update(quality)
            return out
    except Exception as exc:  # noqa: BLE001
        return _fail(f"Prime meshing failed: {type(exc).__name__}: {exc}",
                     "exception")
