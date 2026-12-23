"""PyFluent Meshing integration (watertight workflow).

Preferred over the raw PyPrimeMesh API: the *Watertight Geometry* workflow
is a guided, fully scriptable chain (import -> surface mesh -> describe ->
volume mesh -> boundary layers) that Fluent itself keeps consistent, so it
avoids the low-level ``Volumes are not up to date`` pitfalls of driving
``compute_closed_volumes`` / ``extract_volumes`` by hand.

Requires: ``pip install ansys-fluent-core`` and a Fluent Meshing license.
API details drift across releases - every step is guarded and logged so the
platform degrades gracefully and reports the first hard failure.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("cfdautopipe.fluent_mesh")

#: mesh.method -> Fluent "VolumeFill" argument.
#: 2025 R1 allowed values: polyhedra | poly-hexcore | hexcore | tetrahedral.
_METHOD_TO_FILL = {
    "auto": "polyhedra",
    "poly": "polyhedra",
    "polyhedra": "polyhedra",
    "poly-hexcore": "poly-hexcore",
    "tetra": "tetrahedral",
    "tet": "tetrahedral",
    "tetrahedral": "tetrahedral",
    "hexa": "hexcore",
    "hexcore": "hexcore",
}

#: watertight workflow task names (guarded - some releases rename/merge them).
_T_IMPORT = "Import Geometry"
_T_SURFACE = "Generate the Surface Mesh"
_T_DESCRIBE = "Describe Geometry"
_T_UPDATE_BOUNDARIES = "Update Boundaries"
_T_UPDATE_REGIONS = "Update Regions"
#: B-class fix: the real prism/boundary-layer args live on the
#: ``AddBoundaryLayers`` command (datamodel_251 meshing.py), NOT on the volume
#: task. The old volume-task ``PrismLayers`` key does not exist anywhere.
_T_BL = "Add Boundary Layers"
_T_VOLUME = "Generate the Volume Mesh"

_FLUID_ONLY = "The geometry consists of only fluid regions with no voids"

#: A2: facet formats are preview-only; the watertight workflow needs CAD.
_FACET_EXTS = (".stl", ".obj")
_FACET_MSG = (
    "面片格式（STL/OBJ）仅用于本地预览；Fluent Meshing 水密工作流只接受 CAD"
    "（.scdoc/.step）。下一步：①在 SpaceClaim 中另存为 STEP/SCDOC 后重试；"
    "或②在「工具→网格决策链」选择该 CAD 并 engine=ansys-meshing 走 Prime 路；"
    "或③在②步导入已有 .msh/.cas。")


def _is_facet(path: Any) -> bool:
    try:
        return str(path).lower().endswith(_FACET_EXTS)
    except Exception:  # noqa: BLE001
        return False


def available() -> bool:
    """True when ansys-fluent-core is importable (or fake backend is active)."""
    try:
        from cfdautopipe import solver_backend as _sb

        if _sb.is_fake_selected():
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        import ansys.fluent.core as _fl  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _parse_domain_extents(text: str) -> Dict[str, List[float]]:
    """Parse ``/mesh/check`` "Domain extents" into ``{axis: [min, max]}``."""
    bbox: Dict[str, List[float]] = {}
    for axis in ("x", "y", "z"):
        # Fluent prints "min (m) = -1.999849e+01" - the unit parenthesis is optional in some builds, so it
        # must be tolerated; requiring "min =" (no unit) made this parser silently return {} (measured).
        m = re.search(
            rf"{axis}-coordinate:\s*min\s*(?:\([^)]*\))?\s*=\s*"
            rf"([-+]?\d+\.?\d*(?:[eE][-+]?\d+)?)"
            rf"\s*,\s*max\s*(?:\([^)]*\))?\s*=\s*"
            rf"([-+]?\d+\.?\d*(?:[eE][-+]?\d+)?)", text)
        if m:
            bbox[axis] = [float(m.group(1)), float(m.group(2))]
    return bbox


def _parse_face_zones(text: str) -> List[str]:
    """Parse ``boundary/manage/list`` rows into face-zone names."""
    zones: List[str] = []
    for ln in text.splitlines():
        m = re.match(r"^\s*\d+\s+(\S+)\s+(\S+)\s+\d+\s+\d+\s+\d+\s*$", ln)
        if m and m.group(1) not in zones:
            zones.append(m.group(1))
    return zones


#: how long to wait for the async transcript chunk holding the zone list, and
#: when to re-issue the listing while waiting (a lost chunk is quicker to
#: recover by re-asking than by waiting out the full timeout).
_ZONE_LIST_TIMEOUT_S = 8.0
_ZONE_LIST_RESEND_AT_S = 3.0


def _wait_face_zones(meshing: Any, transcript: List[str],
                     timeout: Optional[float] = None,
                     resend_at: Optional[float] = None) -> tuple:
    """Issue ``boundary/manage/list`` and wait for its transcript chunk.

    PyFluent delivers the Fluent transcript in **async chunks**, so parsing
    immediately after the command (or closing the session right after) drops the
    tail - the list output never reaches the in-memory transcript. This waits,
    re-issuing the listing once mid-way, and returns ``(zones, kind)`` where
    ``kind`` is one of:

    * ``"ok"``           - zone rows parsed
    * ``"no_output"``    - nothing arrived (timeout)
    * ``"unparseable"``  - output arrived but no zone rows matched
    """
    timeout = _ZONE_LIST_TIMEOUT_S if timeout is None else timeout
    resend_at = _ZONE_LIST_RESEND_AT_S if resend_at is None else resend_at
    start = len(transcript)
    try:
        meshing.tui.boundary.manage.list()
    except Exception as exc:  # noqa: BLE001
        logger.info("boundary/manage/list failed: %s", exc)
        return [], "no_output"
    t0 = time.time()
    resent = False
    while True:
        zones = _parse_face_zones("\n".join(transcript[start:]))
        if zones:
            return zones, "ok"
        elapsed = time.time() - t0
        if not resent and elapsed >= resend_at:
            resent = True
            try:
                meshing.tui.boundary.manage.list()
            except Exception:  # noqa: BLE001
                pass
        if elapsed >= timeout:
            break
        time.sleep(0.2)
    arrived = "\n".join(transcript[start:]).strip()
    return [], ("unparseable" if arrived else "no_output")


def _read_face_zones(meshing: Any, transcript: List[str]) -> List[str]:
    """Zone names only (convenience wrapper around :func:`_wait_face_zones`)."""
    zones, _kind = _wait_face_zones(meshing, transcript)
    return zones


def _validate_sizing_zones(zones: List[str],
                           final_zones: List[str]) -> List[str]:
    """Local-sizing zones absent from the final (post-Update-Boundaries) list."""
    from cfdautopipe import mesh_advisor

    return [z for z in zones
            if not mesh_advisor._match_zones(final_zones, str(z))]


def import_geometry(geometry_file: str, units: str = "mm",
                    processor_count: int = 4, *, cfg: Any = None) -> Dict[str, Any]:
    """Import-only: launch Fluent Meshing, return ``bbox`` + ``face_zones``.

    No meshing is generated. Keeps Fluent's only "read the CAD" cost in one
    place; the returned ``dims`` / ``face_zones`` feed the pure
    :func:`cfdautopipe.mesh_advisor.recommend_sizing`.
    """
    src = Path(geometry_file)
    if not src.is_file():
        return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                "failure_stage": "input", "failure_kind": "missing_geometry",
                "message": f"geometry not found: {src}"}
    if _is_facet(src):
        return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                "failure_stage": "import", "failure_kind": "facet_format",
                "message": _FACET_MSG}

    from cfdautopipe import solver_backend as _sb

    if _sb.is_fake_selected(cfg):
        from cfdautopipe.testing import fake_mesher

        return fake_mesher.import_geometry(str(src), units, processor_count,
                                           cfg=cfg)

    from cfdautopipe.pyfluent_compat import launch_fluent

    if not _sb.real_backend_available(launch_fluent):
        try:
            import ansys.fluent.core as _fl  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                    "failure_stage": "env", "failure_kind": "missing_dependency",
                    "message": f"ansys-fluent-core not installed: {exc}"}

    transcript: List[str] = []
    meshing = None
    zones: List[str] = []
    zone_kind = "no_output"
    try:
        _ensure_awp_root()
        meshing = _sb.launch_real_session(
            launch_fn=launch_fluent, mode="meshing", precision="double",
            processor_count=processor_count or 4, start_timeout=600,
            cleanup_on_exit=True)
        try:
            meshing.transcript.register_callback(
                lambda m: transcript.append(str(m)))
            meshing.transcript.start()
        except Exception:  # noqa: BLE001
            pass
        meshing.workflow.InitializeWorkflow(WorkflowType="Watertight Geometry")
        _execute(meshing, _T_IMPORT,
                 {"FileName": src.resolve().as_posix(),
                  "LengthUnit": units}, severity="critical")
        meshing.execute_tui("/mesh/check")
        # wait for the async transcript chunk (do NOT parse/close immediately)
        zones, zone_kind = _wait_face_zones(meshing, transcript)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "bbox": {}, "dims": [], "face_zones": [],
                "failure_stage": "import", "failure_kind": "exception",
                "transcript_tail": "\n".join(transcript[-50:]),
                "message": f"import failed: {exc}"}
    finally:
        if meshing is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(meshing)
            except Exception:  # noqa: BLE001
                try:
                    meshing.exit()
                except Exception:  # noqa: BLE001
                    pass

    text = "\n".join(transcript)
    bbox = _parse_domain_extents(text)
    dims = [bbox[a][1] - bbox[a][0] for a in ("x", "y", "z") if a in bbox]
    if not zones:
        if zone_kind == "unparseable":
            msg = ("imported, but the face-zone list output could not be parsed "
                   "(unexpected format)")
        else:
            msg = ("imported, but the session produced no face-zone list output "
                   f"within {_ZONE_LIST_TIMEOUT_S:.0f}s")
        return {"success": False, "bbox": bbox, "dims": dims, "face_zones": [],
                "failure_stage": "read_face_zones", "failure_kind": zone_kind,
                "transcript_tail": "\n".join(transcript[-50:]),
                "message": msg}
    return {"success": True, "bbox": bbox, "dims": dims, "face_zones": zones,
            "units": units,
            "message": f"imported: {len(zones)} face zones, dims={dims}"}


def _ensure_awp_root() -> None:
    """Set ``AWP_ROOT<ver>`` from the detected install if missing.

    Needed in launch contexts (e.g. an MCP-server subprocess) that don't inherit
    the ANSYS environment; PyFluent otherwise cannot locate Fluent.
    """
    try:
        from cfdautopipe.envprobe import ensure_awp_root

        ensure_awp_root()
    except Exception:  # noqa: BLE001
        pass


def _task(meshing: Any, name: str) -> Optional[Any]:
    try:
        return meshing.workflow.TaskObject[name]
    except Exception:  # noqa: BLE001
        return None


def _execute(meshing: Any, name: str, state: Optional[Dict[str, Any]] = None,
             severity: str = "optional",
             warnings: Optional[List[str]] = None) -> bool:
    """Set arguments (if any) and execute a workflow task.

    ``severity="critical"`` re-raises on failure so the caller aborts before a
    defective mesh is generated; ``severity="optional"`` logs the failure and
    appends it to ``warnings`` so the final verdict can be downgraded.
    """
    critical = str(severity).lower() == "critical"
    task = _task(meshing, name)
    if task is None:
        msg = f"watertight task not found: {name!r}"
        if critical:
            raise RuntimeError(msg)
        logger.info("fluent-mesh: %s, skipped", msg)
        if warnings is not None:
            warnings.append(msg)
        return False
    if state:
        try:
            task.Arguments.set_state(state)
        except Exception as exc:  # noqa: BLE001
            if critical:
                raise
            logger.info("fluent-mesh: could not set %r args: %s", name, exc)
            if warnings is not None:
                warnings.append(f"{name}: could not set args: {exc}")
    try:
        task.Execute()
        return True
    except Exception as exc:  # noqa: BLE001
        if critical:
            raise
        logger.info("fluent-mesh: task %r skipped: %s", name, exc)
        if warnings is not None:
            warnings.append(f"{name}: {exc}")
        return False


def _tui_write(meshing: Any, command: str, path: Path) -> None:
    """Call a ``file/write-*`` TUI command, retrying with a quoted path."""
    fn = getattr(meshing.tui.file, command)
    posix = path.as_posix()
    try:
        fn(posix)
    except Exception:  # noqa: BLE001
        fn(f'"{posix}"')


def _write_mesh(meshing: Any, out_mesh: Path) -> None:
    _tui_write(meshing, "write_mesh", out_mesh)


def _write_case(meshing: Any, out_case: Path) -> None:
    """Best-effort case export (mesh + settings) for the solver hand-off."""
    try:
        _tui_write(meshing, "write_case", out_case)
    except Exception as exc:  # noqa: BLE001
        logger.info("fluent-mesh: write_case skipped: %s", exc)


def _add_local_sizing(meshing: Any, body_size: float,
                      zones: Optional[List[str]] = None,
                      domain_size: Optional[float] = None,
                      warnings: Optional[List[str]] = None) -> str:
    """Add a local size so the body is fine without touching the farfield.

    When ``zones`` are given the zone-scoped **face size** control is
    *critical*: a name mismatch aborts (otherwise the refinement silently does
    nothing while the mesh still looks valid). Without zones an optional
    **curvature** control is used; its failure only records a warning.
    """
    task = _task(meshing, "Add Local Sizing")
    if task is None:
        msg = "Add Local Sizing task unavailable"
        logger.info("fluent-mesh: %s, skipped", msg)
        if warnings is not None:
            warnings.append(msg)
        return ""

    if zones:
        state = {
            "AddChild": "yes", "BOIControlName": "body",
            "BOIExecution": "Face Size", "BOISize": float(body_size),
            # CAD imported from labels: BOIFaceZoneList silently does nothing here; the GUI journal
            # uses BOIFaceLabelList with BOIZoneorLabel=label (measured 10 mm vs 30 mm wall face counts).
            "BOIZoneorLabel": "label", "BOIFaceLabelList": list(zones),
        }
        try:
            task.Arguments.set_state(state)
            if hasattr(task, "AddChildAndUpdate"):
                task.AddChildAndUpdate(DeferUpdate=False)
            else:
                task.Execute()
            logger.info("fluent-mesh: local sizing via face label on %s", zones)
            return "face size"
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"local sizing on zones {list(zones)} failed: {exc}") from exc

    state = {
        "AddChild": "yes", "BOIControlName": "body",
        "BOIExecution": "curvature", "BOICurvatureNormalAngle": 18.0,
        "BOIMinSize": float(body_size),
        "BOIMaxSize": float(domain_size or body_size * 20.0),
    }
    try:
        task.Arguments.set_state(state)
        task.Execute()
        logger.info("fluent-mesh: local sizing via curvature")
        return "curvature"
    except Exception as exc:  # noqa: BLE001
        logger.info("fluent-mesh: local sizing curvature skipped: %s", exc)
        if warnings is not None:
            warnings.append(f"Add Local Sizing (curvature): {exc}")
        return ""


def _add_local_sizings(meshing: Any, specs: List[Dict[str, Any]],
                       warnings: Optional[List[str]] = None) -> str:
    """Apply one zone-scoped local size per refinement spec (B5).

    Each spec is ``{"name","size","zones","region","growth_rate"}`` already
    resolved to concrete zones by :func:`mesh_advisor.resolve_refinements`. A
    zone-scoped failure is **critical** (raises): the refinement would otherwise
    silently do nothing. ``growth_rate`` per region is not a face-size control
    parameter, so it is recorded as a warning rather than ignored in silence.
    """
    task = _task(meshing, "Add Local Sizing")
    if task is None:
        msg = "Add Local Sizing task unavailable"
        logger.info("fluent-mesh: %s, skipped", msg)
        if warnings is not None:
            warnings.append(msg)
        return ""
    done: List[str] = []
    for _i, spec in enumerate(specs):
        if not spec.get("zones") or spec.get("size") in (None, ""):
            continue
        name = str(spec.get("name") or f"refine_{_i + 1}")
        if spec.get("growth_rate") not in (None, ""):
            warnings.append(
                f"refinement {spec.get('region')!r}: per-region growth_rate "
                "不受 Add Local Sizing 支持，已按全局 growth_rate 处理")
        # Cadence matters here: the workflow task is a compound task. The proven
        # journal path (and the one used by _add_local_sizing above) is label +
        # exact "Face Size" + AddChildAndUpdate(DeferUpdate=False). Lower-case
        # "face size"/BOIFaceZoneList silently produced no refinement before.
        state = {
            "AddChild": "yes", "BOIControlName": name,
            "BOIExecution": "Face Size", "BOISize": float(spec["size"]),
            "BOIZoneorLabel": "label", "BOIFaceLabelList": list(spec["zones"]),
        }
        try:
            task.Arguments.set_state(state)
            if hasattr(task, "AddChildAndUpdate"):
                task.AddChildAndUpdate(DeferUpdate=False)
            else:
                task.Execute()
            done.append(name)
            logger.info("fluent-mesh: refinement %s -> %s on %s",
                        spec.get("region"), spec["size"], spec["zones"])
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"refinement {spec.get('region')!r} sizing on zones "
                f"{spec['zones']} failed: {exc}") from exc
    logger.info("fluent-mesh: %d refinement local sizing(s) applied", len(done))
    return ",".join(done)


def _first_height_in_units(value_m: float, units: str) -> float:
    """Convert a physics first-cell height (metres) to the geometry units."""
    from cfdautopipe import mesh_advisor

    unit_m = mesh_advisor._UNIT_TO_M.get(str(units).lower(), 1.0)
    return float(value_m) / unit_m


def _add_boundary_layers(meshing: Any, *, layers: int,
                         first_height: Optional[float] = None,
                         growth: Optional[float] = None,
                         zones: Optional[List[str]] = None,
                         warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    """Apply boundary layers on the **Add Boundary Layers** task (B-class fix).

    2025 R1 datamodel keys: ``AddChild`` / ``BLControlName`` / ``NumberOfLayers``
    / ``FirstHeight`` / ``Rate`` / ``ZoneSelectionList``. The old code set
    ``PrismLayers``/``NumberOfLayers`` on the *volume* task, where the key does
    not exist (silently ignored -> boundary layers never applied). Executes
    critical and **read-backs** the state, failing closed on a silent drop.
    """
    state: Dict[str, Any] = {"AddChild": "yes", "BLControlName": "cfd_bl",
                             "NumberOfLayers": int(layers)}
    if first_height is not None:
        state["FirstHeight"] = float(first_height)
    if growth is not None:
        state["Rate"] = float(growth)
    if zones:
        state["ZoneSelectionList"] = list(zones)
    _execute(meshing, _T_BL, state, severity="critical", warnings=warnings)
    task = _task(meshing, _T_BL)
    if task is None:
        raise RuntimeError("Add Boundary Layers task not found after execute")
    try:
        got = task.Arguments.get_state() or {}
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"boundary-layer read-back failed: {exc}") from exc
    missing = [k for k in state if k not in got]
    if missing:
        raise RuntimeError(
            "boundary-layer args did not land (silent drop): "
            f"missing={missing} got_keys={sorted(got)}")
    return got


def _resolve_written(out: Path) -> Optional[Path]:
    """Return the file Fluent actually wrote for a requested name.

    Fluent 2025 R1 defaults to HDF5, appending ``.h5`` to the requested name
    (``foo.msh`` -> ``foo.msh.h5``, ``foo.cas`` -> ``foo.cas.h5``); older
    releases honour the name verbatim.
    """
    for cand in (out, Path(str(out) + ".h5"), out.with_suffix(".h5")):
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except OSError:  # noqa: PERF203
            continue
    return None


#: ordered workflow stages -> progress callback payload.
STAGES = ("import", "surface", "describe", "boundaries", "regions",
          "volume", "export", "done")
_TOTAL_STAGES = len(STAGES) - 1  # "done" is the terminal marker, not a step


def mesh_geometry(
    geometry_file: str,
    out_mesh: str,
    out_case: Optional[str] = None,
    target_size: Optional[float] = None,
    growth_rate: float = 1.2,
    boundary_layers: int = 0,
    method: str = "auto",
    dimension: str = "3d",
    processor_count: int = 4,
    units: str = "mm",
    on_progress: Optional[Any] = None,
    sizing_plan: Optional[Dict[str, Any]] = None,
    bl_first_height: Optional[float] = None,
    bl_growth: Optional[float] = None,
    bl_walls: Optional[List[str]] = None,
    region_name: str = "component1-fluid",
    boundary_types: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Generate a volume mesh with the Fluent Meshing watertight workflow.

    Writes the mesh (``.msh`` -> ``.msh.h5`` on 2025 R1) and, best-effort, the
    matching case (``.cas`` -> ``.cas.h5``) so the solver stage has a case to
    read. Returns ``{"success", "files", "message"}`` where ``files`` lists the
    paths actually written (mesh first, then case); mirrors
    :func:`cfdautopipe.prime_mesh.mesh_geometry` so callers can swap engines.

    ``sizing_plan`` (from :func:`cfdautopipe.mesh_advisor.recommend_sizing`)
    splits the size into segments: ``domain.max_size`` -> global ``MaxSize``
    (farfield), ``body.size`` -> ``Add Local Sizing`` (geometry), and
    ``boundary_layer.layers`` -> prism layers. ``target_size``/``boundary_layers``
    remain as simple overrides when no plan is given.

    ``on_progress(done, total, stage)`` (optional) is invoked as each workflow
    stage starts; ``stage`` is a stable key from :data:`STAGES` (e.g.
    ``"surface"``, ``"volume"``) for the caller to localise.
    """

    def _step(index: int, stage: str) -> None:
        if on_progress is None:
            return
        try:
            on_progress(index, _TOTAL_STAGES, stage)
        except Exception:  # noqa: BLE001
            pass

    from cfdautopipe import solver_backend as _sb

    src = Path(geometry_file)
    if not src.is_file():
        return {"success": False, "files": [],
                "failure_stage": "input", "failure_kind": "missing_geometry",
                "message": f"geometry not found: {src}"}
    if _is_facet(src):
        return {"success": False, "files": [],
                "failure_stage": "input", "failure_kind": "facet_format",
                "message": _FACET_MSG}
    if _sb.is_fake_selected():
        from cfdautopipe.testing import fake_mesher

        rep = fake_mesher.mesh_geometry(
            str(src), out_mesh, out_case,
            on_progress=on_progress, target_size=target_size,
            boundary_layers=boundary_layers, sizing_plan=sizing_plan,
            bl_first_height=bl_first_height, bl_growth=bl_growth,
            bl_walls=bl_walls, units=units)
        rep.setdefault("engine_used", "fluent-meshing")
        rep["simulated"] = True
        return rep

    from cfdautopipe.pyfluent_compat import launch_fluent

    if not _sb.real_backend_available(launch_fluent):
        try:
            import ansys.fluent.core as _fl  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "files": [],
                    "failure_stage": "env", "failure_kind": "missing_dependency",
                    "message": f"ansys-fluent-core not installed: {exc}"}

    out = Path(out_mesh)
    out.parent.mkdir(parents=True, exist_ok=True)
    case = Path(out_case) if out_case else out.with_suffix(".cas")

    # Fluent Meshing is 3D-only; ``dimension`` is accepted for API parity but
    # the watertight workflow always builds a 3D mesh.
    fill = _METHOD_TO_FILL.get(str(method).lower(), "poly")

    # Split the size into segments (farfield vs body vs boundary layer).
    plan = sizing_plan or {}
    dom = plan.get("domain") or {}
    bod = plan.get("body") or {}
    bl = plan.get("boundary_layer") or {}
    domain_max = dom.get("max_size")
    body_size = bod.get("size")
    body_zones = bod.get("zones")
    # The BL count is resolved ONCE at the entry (run_mesh / run_mesh_chain);
    # here a plan value is authoritative only when it is explicitly present
    # (``is not None``) - never a truthiness fallback that eats a real 0.
    if bl.get("layers") is not None:
        boundary_layers = int(bl["layers"])
    global_max = domain_max if domain_max else target_size
    # boundary-layer inputs: explicit overrides > sizing_plan > defaults
    bl_units = plan.get("units") or units
    bl_first = (bl_first_height if bl_first_height is not None
                else bl.get("first_height"))
    bl_rate = bl_growth if bl_growth is not None else bl.get("growth")
    bl_wall_names = list(bl_walls or bl.get("zones") or [])

    transcript: List[str] = []
    local_sizing = ""
    warnings: List[str] = []
    final_zones: List[str] = []
    meshing = None
    pid: Optional[int] = None
    try:
        _ensure_awp_root()
        meshing = _sb.launch_real_session(
            launch_fn=launch_fluent, mode="meshing", precision="double",
            processor_count=processor_count or 4, start_timeout=600,
            cleanup_on_exit=True)
        try:
            from cfdautopipe import procguard

            pid = procguard.pid_from_session(meshing)
        except Exception:  # noqa: BLE001
            pid = None
        try:
            meshing.transcript.register_callback(
                lambda m: transcript.append(str(m)))
            meshing.transcript.start()
        except Exception:  # noqa: BLE001
            pass

        # 1) watertight geometry workflow
        meshing.workflow.InitializeWorkflow(WorkflowType="Watertight Geometry")

        # 2) import geometry (absolute posix path avoids Windows escaping)
        _step(1, "import")
        _execute(meshing, _T_IMPORT,
                 {"FileName": src.resolve().as_posix(),
                  "LengthUnit": units}, severity="critical",
                 warnings=warnings)

        # 3) body local sizing (keeps the farfield global size untouched)
        if body_size:
            local_sizing = _add_local_sizing(
                meshing, float(body_size), body_zones,
                float(domain_max) if domain_max else None, warnings)
        # 3b) per-region refinements (B5): one zone-scoped control each
        for _spec in (bod.get("refinements") or []):
            if _spec.get("zones"):
                _add_local_sizings(meshing, [_spec], warnings)

        # 4) surface mesh + global (farfield) sizing
        _step(2, "surface")
        surface_state: Dict[str, Any] = {}
        controls: Dict[str, Any] = {}
        if global_max:
            controls["MaxSize"] = float(global_max)
        if growth_rate:
            controls["GrowthRate"] = float(growth_rate)
        if controls:
            surface_state["CFDSurfaceMeshControls"] = controls
        # Trailing-edge clusters are deliberately built by the local BOI and
        # boundary-layer stack. Fluent's auto surface remesh tends to collapse
        # them at a sharp TE, so keep the user's clustering (FDL field
        # SurfaceMeshPreferences/AutoSurfaceRemesh).
        surface_state["SurfaceMeshPreferences"] = {
            "ShowSurfaceMeshPreferences": True,
            "AutoSurfaceRemesh": "no",
        }
        _execute(meshing, _T_SURFACE, surface_state or None,
                 severity="critical", warnings=warnings)

        # 4) describe geometry (fluid-only, no voids) + region bookkeeping
        _step(3, "describe")
        _execute(meshing, _T_DESCRIBE, {"SetupType": _FLUID_ONLY},
                 severity="optional", warnings=warnings)
        _step(4, "boundaries")
        # BL path: the config-driven Update Boundaries below is the ONLY boundary transaction.
        # Fluent's Update Boundaries is a one-shot state machine; a generic execution here leaves
        # sym as wall, and a later set_state is ignored (measured 849k instead of 210k cells).
        if not (boundary_layers and boundary_types):
            _execute(meshing, _T_UPDATE_BOUNDARIES, severity="critical",
                     warnings=warnings)
        # Read the FINAL zone list (post-Update-Boundaries). It feeds both the
        # item-7 secondary sizing check and the caller's import-vs-final diff
        # (P2b: the import-only list is only an estimate).
        final_zones, zone_kind = _wait_face_zones(meshing, transcript)
        if body_zones:
            if final_zones:
                unmatched = _validate_sizing_zones(body_zones, final_zones)
                if unmatched:
                    raise RuntimeError(
                        "local sizing zones missing from the final zone list "
                        f"after Update Boundaries: {unmatched}; "
                        f"final zones: {final_zones}")
            else:
                warnings.append("could not re-read the final zone list for the "
                                f"local-sizing secondary check ({zone_kind})")
        if boundary_types:
            from cfdautopipe import mesh_advisor as _ma

            labels: List[str] = []
            types: List[str] = []
            for name, btype in boundary_types.items():
                # never rewrite a wall -> wall: Fluent's Update Boundaries treats the whole
                # old/new mapping as one transaction and can leave symmetry as wall.
                if str(btype).lower() == "wall" and not boundary_layers:
                    continue
                matched = _ma._match_zones(final_zones, str(name))
                target = next((z for z in matched
                               if not str(z).lower().startswith("origin-")),
                              matched[0] if matched else "")
                if (target and str(target).lower().startswith("origin-")
                        and str(target)[7:] in final_zones):
                    target = str(target)[7:]
                if not target:
                    warnings.append(f"Update Boundaries: {name!r} not found in final zones")
                    continue
                if target in labels:
                    continue
                labels.append(target)
                types.append(str(btype))
            if labels:
                _execute(meshing, _T_UPDATE_BOUNDARIES, {
                    "BoundaryLabelList": labels,
                    "BoundaryLabelTypeList": types,
                    "OldBoundaryLabelList": labels,
                    "OldBoundaryLabelTypeList": ["wall"] * len(labels),
                }, severity="critical", warnings=warnings)
                # re-read after the explicit type update; this is the state scoped-prism sees
                final_zones, zone_kind = _wait_face_zones(meshing, transcript)

        _step(5, "regions")
        _execute(meshing, _T_UPDATE_REGIONS, severity="optional",
                 warnings=warnings)

        # 5a) boundary layers via the DIRECT TUI scoped-prism command.
        # Scope must be built from YAML (not name guessing): retype every declared boundary before
        # only-walls runs, otherwise sym* stays a wall and receives the prisms instead of the airfoil.
        if boundary_layers and boundary_layers > 0:
            from cfdautopipe import mesh_advisor as _ma
            bl_zones: List[str] = []
            for w in bl_wall_names:
                matched = _ma._match_zones(final_zones, str(w))
                if not matched:
                    raise RuntimeError(
                        f"boundary-layer wall {w!r} not found in final zones: "
                        f"{final_zones}")
                for z in matched:
                    # Scoped-prism scope uses the post-Update-Boundaries label,
                    # not the raw origin-* geometry import name. If the label
                    # was merged away (e.g. origin-airfoil_te with TE merge),
                    # do NOT fall back to the geometry zone: it is not a wall
                    # and produces invalid prisms.
                    target = str(z)
                    if target.startswith("origin-"):
                        stripped = target[7:]
                        if stripped in final_zones:
                            target = stripped
                        else:
                            warnings.append(
                                f"boundary-layer wall {z!r} was merged away "
                                f"({stripped!r} not in final zones); skipped")
                            continue
                    if target not in bl_zones:
                        bl_zones.append(target)
            fh_units = None
            if bl_first_height is not None:
                fh_units = float(bl_first_height)
            elif bl.get("first_height") is not None:
                fh_units = _first_height_in_units(bl["first_height"], bl_units)
            fh = float(fh_units or 0.002)
            rate = float(bl_rate or 1.2)
            layers = int(boundary_layers)
            # A .pzmcontrol file carries the Scope that the interactive TUI loses in headless
            # mode. The GUI's native prism-controls row is the format source:
            #   ("name" "uniform" fh layers lastAspect rate meshObj regions "*"
            #    "only-walls|selected-face-zones" "zones" #t)
            # Missing the "*" region scope and the trailing #t made Fluent read the
            # file but select no face zones.
            pzm = Path(out).with_suffix(".pzmcontrol")
            _scope_zones = " ".join(bl_zones) if bl_zones else "*"
            _scope_mode = "selected-face-zones" if bl_zones else "only-walls"
            pzm.write_text(
                ";;Scoped Prisms\n"
                ";; Name Parameters Scope\n"
                "(\n"
                f'("cfa_bl" "uniform" {fh:g} {layers} 1.5 {rate:g} '
                f'"{region_name}" "fluid-regions" "*" "{_scope_mode}" '
                f'"{_scope_zones}" #t)\n'
                ")\n"
                ";;Zone-specific Prisms\n"
                ";; Id Growth-method Parameters Offset-method \n"
                "(\n"
                ")\n",
                encoding="utf-8")
            try:
                meshing.tui.mesh.scoped_prisms.read(str(pzm))
            except Exception as exc:
                raise RuntimeError(f"scoped_prisms.read({pzm}) failed: {exc}") from exc

        # 5b) volume mesh
        _step(6, "volume")
        volume_state: Dict[str, Any] = {"VolumeFill": fill}
        _execute(meshing, _T_VOLUME, volume_state, severity="critical",
                 warnings=warnings)

        # 6) export mesh (+ case for the solver hand-off)
        _step(7, "export")
        _write_mesh(meshing, out)
        _write_case(meshing, case)
        _step(7, "done")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "files": [], "warnings": warnings,
                "pid": pid,
                "message": f"Fluent Meshing watertight workflow failed: {exc}"}
    finally:
        if meshing is not None:
            # procguard snapshots the tree BEFORE exiting (MPI children get
            # reparented on exit), then reclaims it; exit() alone can leak them
            try:
                from cfdautopipe import procguard

                procguard.GUARD.close(meshing)
            except Exception:  # noqa: BLE001
                try:
                    meshing.exit()
                except Exception:  # noqa: BLE001
                    pass

    # 2025 R1 writes HDF5 by default: "<name>.msh" -> "<name>.msh.h5".
    written = _resolve_written(out)
    if written is None:
        return {"success": False, "files": [],
                "message": "workflow completed but no mesh was written"}
    case_written = _resolve_written(case)
    files = [str(written)]
    if case_written is not None:
        files.append(str(case_written))

    # Persist the meshing transcript so quality can be judged without Fluent.
    log_path = written.with_suffix(written.suffix + ".log")
    try:
        log_path.write_text("\n".join(transcript), encoding="utf-8")
    except OSError:
        log_path = None

    msg = f"watertight volume mesh written: {written.name}"
    if case_written is not None:
        msg += f" (+ case {case_written.name})"
    if warnings:
        msg += f" ({len(warnings)} warning(s))"
    return {"success": True, "files": files,
            "log": str(log_path) if log_path else "",
            "local_sizing": local_sizing,
            "boundary_layers": int(boundary_layers or 0),
            "warnings": warnings, "pid": pid,
            "final_zones": final_zones,
            "message": msg}
