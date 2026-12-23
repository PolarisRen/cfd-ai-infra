"""Moved verbatim from the service monolith."""
from __future__ import annotations

import csv  # noqa: F401
import logging
import os  # noqa: F401
from pathlib import Path  # noqa: F401
from typing import Any, Dict, List, Optional, Sequence  # noqa: F401

from cfdautopipe.config import SimulationConfig  # noqa: F401

logger = logging.getLogger("cfdautopipe.service")
from cfdautopipe.service.common import *  # noqa: F401,F403
from cfdautopipe.service.common import _num  # noqa: F401
from cfdautopipe.service.artifacts import *  # noqa: F401,F403


def _inherit_backend(src: SimulationConfig, dst: SimulationConfig) -> SimulationConfig:
    """Keep the resolved backend selection on cloned configs."""
    for attr in ("_cfa_solver_backend", "_cfa_fake_scenario"):
        if hasattr(src, attr):
            try:
                setattr(dst, attr, getattr(src, attr))
            except Exception:  # noqa: BLE001
                pass
    return dst


def _import_geometry_for(cfg: SimulationConfig) -> Dict[str, Any]:
    """Call the geometry importer without breaking 3-arg test doubles."""
    from cfdautopipe import fluent_mesh
    from cfdautopipe import solver_backend as _sb

    args = (cfg.geometry.file, cfg.geometry.units, cfg.solve.parallel or 4)
    if _sb.is_fake_selected(cfg):
        return fluent_mesh.import_geometry(*args, cfg=cfg)
    return fluent_mesh.import_geometry(*args)


def _tag_engine(rep: Dict[str, Any], engine: str) -> Dict[str, Any]:
    """Copy a meshing report and stamp the engine that actually ran."""
    out = dict(rep)
    out["engine_used"] = engine
    return out


def _guard_output(cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    """Fail closed when the output dir is a non-ignored path in the source tree.

    A mesh-chain writeback must never spill into a version-controlled directory
    (fixture-hygiene incident 2026-09-25). Returns a failure report, or None.
    """
    from cfdautopipe.paths import guard_output_dir

    msg = guard_output_dir(cfg.output_dir)
    if msg:
        return {"success": False, "files": [], "engine_used": None,
                "failure_stage": "output_dir", "failure_kind": "tracked_dir",
                "message": msg}
    return None




def run_prime_mesh(cfg: SimulationConfig, *,
                   on_progress: Optional[Any] = None) -> Dict[str, Any]:
    """Mesh the configured geometry with Ansys Prime Mesh (headless).

    ``on_progress`` is forwarded to Prime so the GUI shows import/surface/BL/
    volume stages (it used to be dropped here, leaving the status stuck on
    "启动网格内核…" for the whole run). ``mesh.stage_timeout_sec`` bounds each
    surface band (fail-closed on timeout).
    """
    from cfdautopipe import prime_mesh
    from cfdautopipe import solver_backend as _sb

    if not cfg.geometry.file:
        return _tag_engine(
            {"success": False, "message": "no geometry file configured",
             "files": []}, "ansys-meshing")
    out_mesh = Path(cfg.output_dir) / f"{cfg.name}.msh"
    if _sb.is_fake_selected(cfg):
        from cfdautopipe.testing import fake_mesher

        rep = fake_mesher.mesh_geometry(
            cfg.geometry.file, str(out_mesh), cfg=cfg,
            on_progress=on_progress, target_size=cfg.mesh.target_size,
            boundary_layers=cfg.mesh.inflation_layers,
            zone_names=list((cfg.boundary.boundaries or {}).keys()),
            units=cfg.geometry.units)
        rep["engine_used"] = "ansys-meshing"
        rep["simulated"] = True
        return _tag_engine(rep, "ansys-meshing")
    try:
        stage_timeout = float(cfg.mesh.stage_timeout_sec)
    except (TypeError, ValueError):
        stage_timeout = 600.0
    return _tag_engine(
        prime_mesh.mesh_geometry(
            cfg.geometry.file, str(out_mesh),
            target_size=cfg.mesh.target_size,
            boundary_layers=cfg.mesh.inflation_layers,
            bl_walls=list(cfg.mesh.bl_walls or []),
            bl_first_height=cfg.mesh.bl_first_height,
            bl_growth=cfg.mesh.bl_growth,
            zone_names=list((cfg.boundary.boundaries or {}).keys()),
            units=cfg.geometry.units,
            on_progress=on_progress,
            stage_timeout=stage_timeout),
        "ansys-meshing")




def run_fluent_mesh(cfg: SimulationConfig,
                    on_progress: Optional[Any] = None,
                    target_size: Optional[float] = None,
                    sizing_plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Mesh the configured geometry with Fluent Meshing (watertight workflow).

    ``on_progress(done, total, stage)`` is forwarded to the workflow so the
    GUI/agent can show stage-level progress. ``target_size`` overrides
    ``cfg.mesh.target_size``; ``sizing_plan`` (domain/body/boundary-layer) is
    forwarded to the generate step for segmented sizing.
    """
    from cfdautopipe import fluent_mesh
    from cfdautopipe import solver_backend as _sb

    if not cfg.geometry.file:
        return _tag_engine(
            {"success": False, "message": "no geometry file configured",
             "files": []}, "fluent-meshing")
    out_mesh = Path(cfg.output_dir) / f"{cfg.name}.msh"
    out_case = Path(cfg.output_dir) / f"{cfg.name}.cas"
    size = target_size if target_size is not None else cfg.mesh.target_size
    if _sb.is_fake_selected(cfg):
        from cfdautopipe.testing import fake_mesher

        rep = _tag_engine(
            fake_mesher.mesh_geometry(
                cfg.geometry.file, str(out_mesh), str(out_case), cfg=cfg,
                on_progress=on_progress, target_size=size,
                boundary_layers=cfg.mesh.inflation_layers,
                sizing_plan=sizing_plan,
                zone_names=list((cfg.boundary.boundaries or {}).keys()),
                units=cfg.geometry.units),
            "fluent-meshing")
        rep["simulated"] = True
        if sizing_plan:
            rep["size_source"] = "sizing-plan"
        elif size:
            rep["size_source"] = "config-explicit-global"
            rep.setdefault("warnings", []).append(
                "尺寸来源：GUI 显式值，作为全域 MaxSize（未走决策链 plan）")
        else:
            rep["size_source"] = "default"
        return rep
    rep = _tag_engine(
        fluent_mesh.mesh_geometry(
            cfg.geometry.file, str(out_mesh), str(out_case),
            target_size=size,
            growth_rate=cfg.mesh.growth_rate,
            boundary_layers=cfg.mesh.inflation_layers,
            method=cfg.mesh.method,
            dimension=cfg.dimension,
            processor_count=cfg.solve.parallel or 4,
            units=cfg.geometry.units,
            on_progress=on_progress,
            sizing_plan=sizing_plan,
            bl_first_height=cfg.mesh.bl_first_height,
            bl_growth=cfg.mesh.bl_growth,
            bl_walls=list(cfg.mesh.bl_walls or []),
        ),
        "fluent-meshing")
    # P0: label where the size came from - a direct run's target_size is the
    # global MaxSize (explicit), a chain run uses the segmented sizing_plan.
    if sizing_plan:
        rep["size_source"] = "sizing-plan"
    elif size:
        rep["size_source"] = "config-explicit-global"
        rep.setdefault("warnings", []).append(
            "尺寸来源：GUI 显式值，作为全域 MaxSize（未走决策链 plan）")
    else:
        rep["size_source"] = "default"
    return rep




def _slim_recommendation(rec: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rec:
        return None
    return {k: rec.get(k) for k in
            ("success", "target_size", "domain_size", "boundary_layers",
             "first_height", "units", "sizing_plan", "rationale", "warnings",
             "message")}




def _persist_mesh_record(cfg: SimulationConfig, rep: Dict[str, Any],
                         kind: str) -> Dict[str, Any]:
    """Write a workflow JSON snapshot + append a JSONL history record.

    Only paths and parsed metrics are stored (never the mesh binary, never the
    transcript). Augments the report with ``workflow_json`` and ``history``.
    """
    from cfdautopipe import history

    out_root = Path(cfg.output_dir)
    wf = ""
    try:
        out_root.mkdir(parents=True, exist_ok=True)
        wf = save_workflow(cfg, str(out_root / f"{cfg.name}_workflow.json"))
    except Exception as exc:  # noqa: BLE001
        logger.info("workflow snapshot skipped: %s", exc)

    rounds = []
    for r in rep.get("rounds") or []:
        ev = r.get("evaluate") or {}
        rounds.append({"round": r.get("round"), "target_size": r.get("target_size"),
                       "verdict": ev.get("verdict"), "metrics": ev.get("metrics")})
    record = {
        "kind": kind,
        "name": cfg.name,
        "geometry": cfg.geometry.file,
        "units": cfg.geometry.units,
        "hash": history.geometry_hash(cfg.geometry.file, cfg.geometry.units),
        "engine_used": rep.get("engine_used"),
        "final_verdict": rep.get("final_verdict"),
        "warnings": list(rep.get("warnings") or []),
        "failure_stage": rep.get("failure_stage"),
        "failure_kind": rep.get("failure_kind"),
        "zone_diff": rep.get("zone_diff"),
        "final_zones": list(rep.get("final_zones") or []),
        "pid": rep.get("pid"),
        "recommendation": _slim_recommendation(rep.get("recommendation")),
        "rounds": rounds,
        "files": [str(f) for f in (rep.get("files") or [])],
        "workflow_json": wf,
    }
    if rep.get("simulated"):
        record["simulated"] = True
    hist = ""
    try:
        hist = history.append_record(record)
    except Exception as exc:  # noqa: BLE001
        logger.info("history append skipped: %s", exc)
    out = dict(rep)
    out["workflow_json"] = wf
    out["history"] = hist
    return out




def run_mesh(cfg: SimulationConfig,
             on_progress: Optional[Any] = None) -> Dict[str, Any]:
    """Dispatch meshing to the engine selected in ``cfg.mesh.engine``.

    ``fluent-meshing`` -> Fluent Meshing watertight workflow;
    ``ansys-meshing``  -> Prime Mesh (the only engine that produces boundary
    layers on 2025 R1);
    ``auto``           -> ``ansys-meshing`` FIRST when boundary layers are
    requested (watertight BL is a platform TODO), degrading to watertight only
    if Prime fails at the **gate** stage (empty/invalid CAD); otherwise Fluent
    first. A zero-layer Prime result is NOT degraded (it is a failed delivery).

    The report always carries ``engine_used`` and, on a degraded fallback,
    ``degraded: true`` + ``degraded_reason`` (never silent). Before returning, a
    workflow JSON snapshot is written and a JSONL history record is appended.
    """
    from cfdautopipe import fluent_mesh, mesh_advisor, prime_mesh
    from cfdautopipe import solver_backend as _sb

    blocked = _guard_output(cfg)
    if blocked:
        return blocked
    engine = (cfg.mesh.engine or "auto").lower()
    # direct path: no advisor rec -> cfg is the authority (chain). Resolve once
    # and hand the engines the resolved int (they never re-resolve).
    bl_value, bl_warn = mesh_advisor.resolve_boundary_layers(
        None, cfg.mesh.inflation_layers)
    bl_layers = bl_value if bl_value is not None else 0
    want_bl = bl_layers > 0
    from cfdautopipe.config import SimulationConfig
    from cfdautopipe.service import to_config_dict

    rcfg = _inherit_backend(cfg, SimulationConfig.from_dict(to_config_dict(cfg)))
    rcfg.mesh.inflation_layers = bl_layers
    _none = {"success": False, "files": [], "engine_used": None,
             "message": "no meshing engine available: install "
                        "ansys-fluent-core (watertight) or ansys-meshing-prime"}

    if _sb.is_fake_selected(cfg):
        if engine == "ansys-meshing":
            rep = run_prime_mesh(rcfg, on_progress=on_progress)
        else:
            rep = run_fluent_mesh(rcfg, on_progress=on_progress)
        rep["simulated"] = True
    elif engine == "fluent-meshing":
        rep = run_fluent_mesh(rcfg, on_progress=on_progress)
    elif engine == "ansys-meshing":
        rep = run_prime_mesh(rcfg, on_progress=on_progress)
    elif engine == "auto" and want_bl and prime_mesh.available():
        # user wants layers -> Prime first; degrade to watertight ONLY when the
        # geometry cannot be handled (gate/input/env) - never on zero layers.
        rep = run_prime_mesh(rcfg, on_progress=on_progress)
        if (not rep.get("success")
                and rep.get("failure_stage") in ("part_gate", "input", "env")):
            wrep = run_fluent_mesh(rcfg, on_progress=on_progress)
            wrep["engine_used"] = "fluent-meshing"
            wrep["degraded"] = True
            wrep["degraded_reason"] = (
                "BL 需求未被满足：Prime 引擎无法处理该几何"
                f"（{rep.get('message', '')}）；已回退水密（无边界层）")
            rep = wrep
    elif engine == "auto" and fluent_mesh.available():
        rep = run_fluent_mesh(rcfg, on_progress=on_progress)
    elif engine == "auto" and prime_mesh.available():
        rep = run_prime_mesh(rcfg, on_progress=on_progress)
    else:
        rep = _none
    if bl_warn:
        rep.setdefault("warnings", []).append(bl_warn)
        logger.warning("%s", bl_warn)
    rep["boundary_layers"] = bl_value     # None = undetermined (honest)
    return _persist_mesh_record(cfg, rep, "mesh")




def _inlet_speed(cfg: SimulationConfig) -> float:
    """First velocity-inlet magnitude in the config (0.0 when absent)."""
    for spec in (cfg.boundary.boundaries or {}).values():
        try:
            if str(spec.get("type", "")).lower().startswith("velocity"):
                return float(spec.get("magnitude", 0.0) or 0.0)
        except (AttributeError, TypeError, ValueError):
            continue
    return 0.0




def recommend_mesh(cfg: SimulationConfig, *,
                   speed: Optional[float] = None,
                   length: Optional[float] = None,
                   domain_length: Optional[float] = None,
                   body_name_expr: Optional[str] = None,
                   target_y_plus: Optional[float] = None,
                   level: Optional[str] = None) -> Dict[str, Any]:
    """Recommend-only: import the CAD (bbox + face zones) then recommend sizing.

    No mesh is generated. This is the **single sizing source** for CAD geometry,
    used by the GUI "自动分析并采用建议" so it agrees with the Agent's mesh_chain
    (both call :func:`mesh_advisor.recommend_sizing`).
    """
    from cfdautopipe import fluent_mesh, mesh_advisor
    from cfdautopipe import solver_backend as _sb

    if not cfg.geometry.file:
        return {"success": False, "message": "no geometry file configured"}
    imp = _import_geometry_for(cfg)
    if not imp.get("success"):
        return {"success": False, "message": imp.get("message"), "import": imp}
    if target_y_plus is None:
        # Deterministic (agent-free) path still honours the YAML field.
        target_y_plus = float(cfg.mesh.bl_target_y_plus or 0.0)
    level = (level or cfg.mesh.level or "medium").lower()
    rec = mesh_advisor.recommend_sizing(
        imp.get("dims"), imp.get("face_zones"),
        length=length or 0.0, domain_length=domain_length or 0.0,
        units=cfg.geometry.units,
        body_name_expr=(body_name_expr
                        or cfg.mesh.body_name_expr or "*"),
        speed=speed if speed is not None else _inlet_speed(cfg),
        rho=_num(cfg.fluid.density, 1.225), mu=_num(cfg.fluid.viscosity, 1.789e-5),
        target_y_plus=target_y_plus, level=level,
        growth_rate=cfg.mesh.growth_rate, method=cfg.mesh.method)
    return {"success": bool(rec.get("success")), "recommendation": rec,
            "import": imp, "message": rec.get("message", "")}


def run_mesh_chain(cfg: SimulationConfig, *,
                   speed: Optional[float] = None,
                   length: Optional[float] = None,
                   domain_length: Optional[float] = None,
                   body_name_expr: Optional[str] = None,
                   target_y_plus: Optional[float] = None,
                   level: Optional[str] = None,
                   max_rounds: int = 2,
                   on_progress: Optional[Any] = None) -> Dict[str, Any]:
    """Walk the mesh decision chain: import -> recommend -> generate -> report.

    Fluent is launched only in ``import_geometry`` (to read bbox + face zones)
    and in ``mesh_geometry`` (to generate). ``recommend_sizing`` and the quality
    report are pure. On a ``refine`` verdict the **body** size shrinks; the
    farfield size is left alone.

    ``body_name_expr`` selects the body zones for local sizing; when ``None``
                       the config value (``cfg.mesh.body_name_expr``, default ``"*"``) is used, so
    callers need not thread it through.
    """
    from cfdautopipe import fluent_mesh, mesh_advisor
    from cfdautopipe import solver_backend as _sb

    blocked = _guard_output(cfg)
    if blocked:
        return blocked
    if body_name_expr is None:
        body_name_expr = cfg.mesh.body_name_expr or "*"
    # the sizing level is the GUI's field unless a caller (Agent) overrides it
    level = (level or cfg.mesh.level or "medium").lower()
    if target_y_plus is None:
        # Keep the serialized YAML field wired after removing the old Agent.
        target_y_plus = float(cfg.mesh.bl_target_y_plus or 0.0)

    try:
        from cfdautopipe import snapshot

        Path(cfg.output_dir).mkdir(parents=True, exist_ok=True)
        snapshot.ensure(cfg.output_dir)
    except Exception as exc:  # noqa: BLE001
        logger.info("env snapshot skipped: %s", exc)

    imp = _import_geometry_for(cfg)
    if not imp.get("success"):
        # three-part failure: stage + kind + next step (see item P1)
        stage = imp.get("failure_stage") or "import"
        kind = imp.get("failure_kind") or "unknown"
        msg = (f"{imp.get('message', 'import failed')}  "
               f"[stage={stage}, kind={kind}]；"
               "重试会在新的干净会话中重新导入")
        return _persist_mesh_record(cfg, {
            "success": False, "rounds": [], "import": imp,
            "recommendation": None, "final_verdict": "fail", "files": [],
            "engine_used": None,
            "failure_stage": stage, "failure_kind": kind,
            "message": msg}, "mesh_chain")

    rec = mesh_advisor.recommend_sizing(
        imp.get("dims"), imp.get("face_zones"),
        length=length or 0.0,
        domain_length=domain_length or 0.0,
        units=cfg.geometry.units,
        body_name_expr=body_name_expr,
        speed=speed if speed is not None else _inlet_speed(cfg),
        rho=_num(cfg.fluid.density, 1.225),
        mu=_num(cfg.fluid.viscosity, 1.789e-5),
        target_y_plus=target_y_plus,
        level=level,
        growth_rate=cfg.mesh.growth_rate,
        method=cfg.mesh.method)
    if not rec.get("success"):
        return _persist_mesh_record(cfg, {
            "success": False, "rounds": [], "import": imp,
            "recommendation": rec, "final_verdict": "fail", "files": [],
            "engine_used": None,
            "message": rec.get("message", "no recommendation")}, "mesh_chain")

    # B5: resolve the user's per-region refinements against the imported face
    # zones now (an unmatched region is fail-closed, never a silent no-op).
    try:
        ref_specs = mesh_advisor.resolve_refinements(
            cfg.mesh.refinements, imp.get("face_zones") or [])
    except ValueError as exc:
        return _persist_mesh_record(cfg, {
            "success": False, "rounds": [], "import": imp,
            "recommendation": rec, "final_verdict": "fail", "files": [],
            "engine_used": None, "message": str(exc)}, "mesh_chain")
    plan = dict(rec["sizing_plan"])
    if ref_specs:
        plan["body"] = {**plan.get("body", {}), "refinements": ref_specs}
    # an explicit farfield MaxSize overrides the advisor's domain/100
    try:
        dom_explicit = float(cfg.mesh.domain_size) if cfg.mesh.domain_size else None
    except (TypeError, ValueError):
        dom_explicit = None
    if dom_explicit and dom_explicit > 0:
        plan["domain"] = {**plan.get("domain", {}), "max_size": dom_explicit}
    # P0: an explicit GUI/config target_size means "use my number": it overrides
    # the advisor's body size (L/50). Never write a value and then ignore it.
    try:
        explicit = float(cfg.mesh.target_size) if cfg.mesh.target_size else None
    except (TypeError, ValueError):
        explicit = None
    if explicit and explicit > 0:
        target = explicit
        body_size_source = "config-explicit"
    else:
        target = float(rec["target_size"])
        body_size_source = "advisor"
    rounds: List[Dict[str, Any]] = []
    files: List[str] = []
    engine_used: Optional[str] = None
    warnings: List[str] = []
    pid: Optional[int] = None
    final_zones: List[str] = []
    final = "fail"
    degraded = False
    degraded_reason = ""
    quality_loop = ""
    quality_source = ""
    quality_metrics = None
    quality_error = ""
    surface_sizing = ""
    # A: boundary layers require Prime. If BL is requested and the engine allows
    # it, generate via Prime (same auto+BL rule as run_mesh) instead of the
    # watertight path - otherwise the Agent would compute BL params but deliver
    # a layer-less mesh ("话两头、货一头").
    from cfdautopipe import prime_mesh as _pm

    # Authority chain (four states): rec int / None+cfg>0 / None+cfg==0 /
    # None+cfg missing. ``bl_value`` may be None (undetermined) - the engine
    # meshes with 0 but the report keeps the honest value.
    bl_value, bl_warn = mesh_advisor.resolve_boundary_layers(
        rec.get("boundary_layers"), cfg.mesh.inflation_layers)
    bl_layers = bl_value if bl_value is not None else 0
    if bl_warn:
        warnings.append(bl_warn)
        logger.warning("%s", bl_warn)
    # give the watertight loop the SAME resolved count (no second resolution)
    plan["boundary_layer"] = {**plan.get("boundary_layer", {}),
                              "layers": bl_layers}
    want_bl = bl_layers > 0
    engine = (cfg.mesh.engine or "auto").lower()
    prime_done = False
    if want_bl and engine in ("auto", "ansys-meshing") and _pm.available():
        from cfdautopipe.config import SimulationConfig
        from cfdautopipe.fluent_mesh import _first_height_in_units
        from cfdautopipe.service import to_config_dict

        plan_bl = (rec.get("sizing_plan") or {}).get("boundary_layer") or {}
        rec_units = ((rec.get("sizing_plan") or {}).get("units")
                     or cfg.geometry.units)
        fh_m = plan_bl.get("first_height")
        fh_units = (_first_height_in_units(fh_m, rec_units)
                    if fh_m is not None else None)
        pcfg = _inherit_backend(
            cfg, SimulationConfig.from_dict(to_config_dict(cfg)))
        # (a)+fail-visible: Prime's surface has ONLY a global constant_size
        # (subset/scoped sizes are ignored - probe §16.1m). Feed the GLOBAL
        # domain size, never the (fine) body size - that was the 600s death.
        global_size = float(rec.get("domain_size") or target)
        pcfg.mesh.target_size = global_size
        pcfg.mesh.inflation_layers = bl_layers
        if fh_units is not None:
            pcfg.mesh.bl_first_height = fh_units
        if plan_bl.get("growth"):
            pcfg.mesh.bl_growth = plan_bl["growth"]
        pgen = run_prime_mesh(pcfg, on_progress=on_progress)
        pgen["quality_loop"] = "n/a-prime"
        if pgen.get("success"):
            engine_used = "ansys-meshing"
            files = pgen.get("files") or []
            warnings = list(pgen.get("warnings") or [])
            # fail-visible: Prime surface is global-only, NOT body-resolved
            warnings.append(
                "Prime 表面为全域尺寸(domain_max)且无体局部加密：LE/TE 未解析，"
                "网格非生产级（两级表面机制在 Prime 不可用；见 §16.1m）")
            surface_sizing = "global-only"
            quality_loop = "n/a-prime"
            quality_source = pgen.get("quality_source") or ""
            quality_metrics = pgen.get("quality_metrics")
            quality_error = pgen.get("quality_error") or ""
            rounds.append({
                "round": 1, "target_size": global_size,
                "generate": {"success": True, "files": files, "log": "",
                             "message": pgen.get("message")},
                "warnings": warnings,
                "evaluate": {"success": True, "verdict": "accept",
                             "metrics": {"n_prism_cells":
                                         pgen.get("n_prism_cells")},
                             "problems": [],
                             "advice": "Prime 路：自适应尺寸 + n_prism_cells "
                                       "验收，未运行水密质量加密循环",
                             "next_target_size": None}})
            final = "accept"
            prime_done = True
        elif pgen.get("failure_stage") in ("part_gate", "input", "env"):
            degraded = True
            degraded_reason = (
                "BL 需求未被满足：Prime 引擎无法处理该几何"
                f"（{pgen.get('message', '')}）；已回退水密（无边界层）")
        else:
            # zero_layers / surface / volume / export: failed delivery.
            # Do NOT degrade (that would silently ship a layer-less mesh).
            engine_used = "ansys-meshing"
            warnings = list(pgen.get("warnings") or [])
            rounds.append({
                "round": 1, "target_size": target,
                "generate": {"success": False, "files": [], "log": "",
                             "message": pgen.get("message")},
                "warnings": warnings, "evaluate": None})
            final = "fail"
            prime_done = True
    bl_warning = ""
    if want_bl and not prime_done and not degraded \
            and str(cfg.mesh.engine or "").lower() != "fluent-meshing":
        bl_warning = (
            "BL 需求未被本路径执行：请使用 engine=fluent-meshing（TUI scoped prism）"
            "或 engine=ansys-meshing（Prime）")
        logger.warning("%s", bl_warning)

    if not prime_done:
        _fl_local = None
        if str(cfg.mesh.engine or "").lower() == "fluent-meshing":
            try:
                from cfdautopipe.mesh_advisor import _UNIT_TO_M

                _ref_len = getattr(getattr(cfg, "geometry", None), "reference_length", None)
                if _ref_len and float(_ref_len) > 0:
                    _bl_frac = 0.005 if int(cfg.mesh.inflation_layers or 0) > 0 else 0.03
                    _fl_local = round(_bl_frac * float(_ref_len), 6)
                    _walls = [k for k, v in (cfg.boundary.boundaries or {}).items()
                              if str((v or {}).get("type") or "").lower() == "wall"]
                    plan["domain"] = {**plan.get("domain", {}), "max_size": float(target)}
                    plan["body"] = {"size": float(_fl_local), "zones": _walls}
            except Exception:  # noqa: BLE001
                _fl_local = None
        for i in range(1, max_rounds + 1):
            plan = dict(plan)
            plan["body"] = {**plan.get("body", {}),
                            "size": _fl_local if _fl_local else target}
            try:
                gen = run_fluent_mesh(cfg, on_progress=on_progress,
                                      sizing_plan=plan)
            except Exception as exc:  # noqa: BLE001
                # never let a single geometry's crash escape: record it as a fail
                gen = {"success": False, "files": [], "warnings": [],
                       "message": f"mesh generation failed: {exc}"}
            engine_used = gen.get("engine_used")
            files = gen.get("files") or []
            warnings = list(gen.get("warnings") or [])
            pid = gen.get("pid")
            final_zones = list(gen.get("final_zones") or [])
            entry: Dict[str, Any] = {
                "round": i, "target_size": target,
                "generate": {"success": gen.get("success"), "files": files,
                             "log": gen.get("log", ""),
                             "message": gen.get("message")},
                "warnings": warnings,
            }
            if not gen.get("success") or not files:
                entry["evaluate"] = None
                rounds.append(entry)
                final = "fail"
                break
            ev = mesh_advisor.mesh_quality_report(
                log_file=gen.get("log", ""), mesh_file=files[0],
                target_size=target,
                # the ACCEPT band comes from the config, not from a module constant:
                # the number the user can set must be the number that judges.
                min_orthogonality=cfg.mesh.quality_targets.min_orthogonality,
                max_skewness=cfg.mesh.quality_targets.max_skewness)
            entry["evaluate"] = {k: ev.get(k) for k in
                                 ("success", "verdict", "metrics", "problems",
                                  "advice", "next_target_size")}
            rounds.append(entry)
            final = ev.get("verdict", "fail")
            # a mesh that passes quality but had optional-task failures is not a
            # clean "accept" -> downgrade so the warnings are not lost
            if final == "accept" and warnings:
                final = "accept_with_warnings"
            if final in ("accept", "accept_with_warnings"):
                break
            if (final not in ("accept", "accept_with_warnings")
                    and body_size_source == "config-explicit" and i < max_rounds):
                _advice = ((rec.get("sizing_plan") or {}).get("body") or {}).get("size")
                if _advice and abs(float(_advice) - float(target)) > 1e-9:
                    warnings.append(
                        f"显式 body={target:g} 质量 verdict={final}；按几何推荐 body={float(_advice):g} 重试一次")
                    target = float(_advice)
                    body_size_source = "advisor-fallback"
                    continue
            if (final == "refine" and i < max_rounds
                    and ev.get("next_target_size")):
                if body_size_source == "config-explicit":
                    # explicit value wins: surface the advice, do not override
                    warnings.append(
                        f"质量建议 body={ev['next_target_size']}，"
                        f"但已按显式尺寸保留 body={target:g}（显式优先）")
                    break
                target = ev["next_target_size"]
                continue
            break
    if bl_warning and bl_warning not in warnings:
        warnings.append(bl_warning)
    zone_diff = (mesh_advisor.diff_zone_names(imp.get("face_zones") or [],
                                              final_zones)
                 if final_zones else None)
    # (a) hint-only: symmetry-looking zones that are not declared in config
    for _h in mesh_advisor.symmetry_declaration_hints(
            final_zones, cfg.boundary.boundaries):
        warnings.append(_h)
        logger.warning("%s", _h)
    rep: Dict[str, Any] = {
        "success": final in ("accept", "accept_with_warnings"),
        "rounds": rounds, "import": imp,
        "recommendation": rec, "final_verdict": final, "files": files,
        "engine_used": engine_used, "warnings": warnings, "pid": pid,
        "final_zones": final_zones, "zone_diff": zone_diff,
        "body_size": target, "body_size_source": body_size_source,
        "boundary_layers": bl_value,   # None = undetermined (honest value)
        "message": f"mesh chain finished: verdict={final}"
                   f"（body={target:g}，来源={body_size_source}）"}
    if degraded:
        rep["degraded"] = True
        rep["degraded_reason"] = degraded_reason
        rep["message"] += "（degraded: " + degraded_reason + "）"
    if quality_loop:
        rep["quality_loop"] = quality_loop
    if surface_sizing:
        rep["surface_sizing"] = surface_sizing
    if quality_source:
        # native Prime quality, read-only (no verdict this batch). The
        # watertight path has no such fields -> two engines stay separate.
        rep["quality_source"] = quality_source
        if quality_metrics is not None:
            rep["quality_metrics"] = quality_metrics
        if quality_error:
            rep["quality_error"] = quality_error
    if _sb.is_fake_selected(cfg):
        rep["simulated"] = True
    return _persist_mesh_record(cfg, rep, "mesh_chain")




def run_batch(geometries: Sequence[str],
              cfg: Optional[Any] = None,
              *,
              output_dir: Optional[str] = None,
              name_prefix: str = "batch",
              on_progress: Optional[Any] = None,
              **chain_kwargs: Any) -> Dict[str, Any]:
    """Run the mesh chain over several geometries and summarise the verdicts.

    Each geometry runs in its own ``output_dir/<name>`` (no file collisions)
    and appends its own history records via :func:`run_mesh_chain`. The returned
    summary is also written to ``<output_dir>/batch_summary.json`` so a batch can
    be exported / diffed without touching the GUI.

    ``cfg`` may be a :class:`SimulationConfig` or a plain dict; ``chain_kwargs``
    (``level``, ``target_y_plus``, ``body_name_expr``, …) are forwarded.
    """
    import json
    import re

    base = (to_config_dict(cfg) if isinstance(cfg, SimulationConfig)
            else dict(cfg or {}))
    out_root = Path(output_dir or base.get("output_dir") or "output/batch")

    results: List[Dict[str, Any]] = []
    for i, geom in enumerate(geometries or []):
        stem = sanitize_case_name(Path(geom).stem) or f"geom{i + 1}"
        name = f"{name_prefix}_{stem}" if name_prefix else stem
        data = dict(base)
        data["name"] = name
        data["geometry"] = {**(base.get("geometry") or {}), "file": geom}
        data["output_dir"] = str(out_root / name)
        sub = SimulationConfig.from_dict(data)
        try:
            r = run_mesh_chain(sub, on_progress=on_progress, **chain_kwargs)
        except Exception as exc:  # noqa: BLE001
            r = {"success": False, "final_verdict": "fail", "rounds": [],
                 "files": [], "message": f"batch item failed: {exc}"}
        rounds = r.get("rounds") or []
        metrics = ((rounds[-1].get("evaluate") or {}).get("metrics")
                   if rounds else {}) or {}
        results.append({
            "geometry": geom, "name": name,
            "verdict": r.get("final_verdict") or "fail",
            "cells": metrics.get("cells"),
            "rounds": len(rounds),
            "files": r.get("files") or [],
            "message": r.get("message"),
        })

    verdicts = [r["verdict"] for r in results]
    summary: Dict[str, Any] = {
        "total": len(results),
        # "accept" counts the success side, including warning-bearing accepts,
        # so accept + refine + fail always equals total (no verdict dropped).
        "accept": sum(1 for v in verdicts if v in ("accept", "accept_with_warnings")),
        "accept_with_warnings": sum(1 for v in verdicts
                                    if v == "accept_with_warnings"),
        "refine": sum(1 for v in verdicts if v == "refine"),
        "fail": sum(1 for v in verdicts if v == "fail"),
        "results": results,
        "summary_file": "",
        "next_hint": "查看历史 history.list_verdicts() / history.find_by_hash()，"
                     "或打开 summary_file 导出汇总",
    }
    try:
        out_root.mkdir(parents=True, exist_ok=True)
        sf = out_root / "batch_summary.json"
        sf.write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                      encoding="utf-8")
        summary["summary_file"] = str(sf)
    except OSError as exc:  # noqa: BLE001
        logger.info("batch summary write skipped: %s", exc)
    return summary

