"""A bounded generate -> evaluate -> refine loop, with the generators injected.

Why injected
    The loop must be testable without Fluent (a mesh generation takes minutes and a licence). The caller
    passes ``generate(params) -> mesh_file`` and ``evaluate(mesh_file) -> verdict``; the defaults bind the
    real ones. The loop itself is pure control flow, so its guarantees are checked offline:

      * it stops after ``max_rounds`` and returns the WHOLE trace (parameters, verdict, reason per round);
      * a generation failure stops immediately and says which round;
      * an evaluation that cannot run is ``unverified`` - never counted as a pass;
      * it never retries the same parameters: a round with no change stops.
"""
from __future__ import annotations

from cfdautopipe.mesh_expert import REFINE

from typing import Any, Callable, Dict, Optional

from cfdautopipe import mesh_expert


def _default_generate(cfg, params: Dict[str, Any]) -> str:
    """Bind the real mesher. Measured bug: this passed cfg=..., which mesh_geometry does not accept."""
    from pathlib import Path

    from cfdautopipe import fluent_mesh, mesh_advisor

    geo = str(getattr(getattr(cfg, "geometry", None), "file", "") or "")
    name = str(getattr(cfg, "name", "") or "case")
    units = str(getattr(getattr(cfg, "geometry", None), "units", "mm") or "mm")
    # mesh_loop bypasses service.run_mesh_chain, so this is the only place the
    # direct/WebUI path can hand per-region refinements to the mesher. Resolve
    # against the configured boundary names now; the mesher will fail loudly if
    # the label does not exist in the imported geometry.
    sizing_plan = None
    try:
        _names = list((getattr(getattr(cfg, "boundary", None), "boundaries", {}) or {}).keys())
        # Config boundary keys carry Fluent's import prefix ("origin-airfoil_te");
        # the mesher's Labels list is post-import ("airfoil_te"). Accept both.
        _names += [n[7:] for n in _names if str(n).startswith("origin-")]
        _refs = mesh_advisor.resolve_refinements(
            getattr(getattr(cfg, "mesh", None), "refinements", []) or [], _names)
        if _refs:
            sizing_plan = {"body": {"refinements": _refs}, "units": units}
    except ValueError as exc:
        raise RuntimeError(f"局部细化区域无法解析：{exc}") from exc
    # Anchor at the PROJECT, not at the geometry file's folder: measured, a relative output_dir resolved
    # against inputs/ and produced projects/<p>/inputs/output/<name>/mesh.
    geo_path = Path(geo).resolve() if geo else Path.cwd()
    base = geo_path.parent.parent if geo_path.parent.name == "inputs" else Path(
        str(getattr(cfg, "output_dir", "") or "output"))
    out_dir = (base / "mesh" / name).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mesh = str(out_dir / f"{name}.msh.h5")
    out_case = str(out_dir / f"{name}.cas.h5")

    # The recommendation params commonly carry inflation_layers=0 (no BL
    # decision) even when YAML explicitly asks for 30. A zero/empty recommendation
    # must not silently erase the user's BL config. Explicit config fields are the
    # fallback for every BL/global value.
    _cm = getattr(cfg, "mesh", None)

    def _pick(key: str, default=None):
        value = params.get(key)
        cfg_value = getattr(_cm, key, None)
        # YAML BL values are the user's source of truth; recommendation params may
        # only fill fields the config left empty. Previously bl_growth=1.1 in YAML
        # was overwritten by the advisor's 1.2.
        if key in ("inflation_layers", "bl_first_height", "bl_growth", "bl_walls"):
            if cfg_value not in (None, "", 0, []):
                return cfg_value
        if value in (None, "", 0):
            if cfg_value not in (None, "", 0, []):
                return cfg_value
        return default if value is None else value

    def _as_float(value):
        try:
            return float(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    _bl_first = _as_float(_pick("bl_first_height"))
    _bl_growth = _as_float(_pick("bl_growth"))
    _bl_walls = list(_pick("bl_walls") or []) or None
    rep = fluent_mesh.mesh_geometry(  # pragma: no cover - needs Fluent
        geo, out_mesh, out_case,
        target_size=_as_float(_pick("target_size")),
        growth_rate=float(_as_float(_pick("growth_rate")) or 1.2),
        boundary_layers=int(_pick("inflation_layers") or 0),
        method=str(_pick("method") or "auto"),
        dimension=str(getattr(cfg, "dimension", "3d") or "3d"),
        units=units,
        sizing_plan=sizing_plan,
        bl_first_height=_bl_first,
        bl_growth=_bl_growth,
        bl_walls=_bl_walls,
    )
    chosen = out_mesh
    if isinstance(rep, dict) and not rep.get("success", True):
        raise RuntimeError("网格生成失败：" + str(rep.get("message") or rep.get("error")
                                               or "mesher 未报告原因")[:400])
    if isinstance(rep, dict):
        files = rep.get("files") or []
        # prefer the file we ASKED for; the workflow may also report its own temp TaskObject files
        if Path(out_mesh).is_file():
            chosen = out_mesh
        elif files:
            chosen = str(files[0])
        elif rep.get("mesh_file"):
            chosen = str(rep["mesh_file"])
        log_path = str(rep.get("log") or "")
        if log_path and Path(log_path).is_file():
            try:
                # the log must sit next to the FILE WE RETURN (the evaluator derives its path from it).
                Path(str(chosen) + ".log").write_text(
                    Path(log_path).read_text(encoding="utf-8", errors="replace"),
                    encoding="utf-8")
            except Exception:  # noqa: BLE001 - evaluation will fall back to Fluent
                pass
    if not Path(str(chosen)).is_file():
        raise RuntimeError(f"网格文件未生成：{chosen}（mesher 返回：{rep!r}）")
    return str(chosen)


def _as_loop_verdict(rep: Dict[str, Any]) -> Dict[str, Any]:
    """Map a quality REPORT (success/verdict) to the loop's vocabulary (status).

    Measured bug: the loop only looked at ``status`` while evaluate_quality/mesh_quality_report return
    ``verdict=pass|refine|fail``, so EVERY generation ended as "unverified" even when the check succeeded.
    """
    rep = dict(rep or {})
    if not rep.get("success"):
        return {**rep, "status": "unverified",
                "reason": str(rep.get("message") or "质量评估不可用")}
    verdict = str(rep.get("verdict") or "").strip().lower()
    status = ("accept" if verdict in ("pass", "accept", "accepted", "ok")
              else "refine" if verdict in ("refine", "warning", "warn")
              else "fail")
    return {**rep, "status": status}


def _default_evaluate(mesh_file: str, cfg) -> Dict[str, Any]:
    """Prefer the PURE report from the mesher log; only fall back to a Fluent launch.

    Measured: evaluate_quality() failed (Fluent read/launch) and every generation came back "unverified"
    even though the mesh existed, so the loop could never accept anything.
    """
    from pathlib import Path

    from cfdautopipe import mesh_advisor

    log_file = str(Path(str(mesh_file) + ".log"))
    if not Path(log_file).is_file():
        log_file = ""
    if log_file:
        rep = mesh_advisor.mesh_quality_report(
            log_file=log_file,
            target_size=float(getattr(getattr(cfg, "mesh", None), "target_size", 0) or 0))
        if rep.get("success"):
            return _as_loop_verdict(rep)
    return _as_loop_verdict(mesh_advisor.evaluate_quality(  # pragma: no cover - needs Fluent
        mesh_file, str(getattr(cfg, "dimension", "3d")),
        target_size=float(getattr(getattr(cfg, "mesh", None), "target_size", 0) or 0)))


def run_mesh_loop(cfg, zones, *, max_rounds: int = REFINE["max_rounds"],
                  generate: Optional[Callable] = None,
                  evaluate: Optional[Callable] = None,
                  params: Optional[Dict[str, Any]] = None,
                  bl_walls=None) -> Dict[str, Any]:
    """Run the mesh loop under the process-shared Fluent job lock."""
    from cfdautopipe import runtime_lock

    try:
        with runtime_lock.acquire("mesh_loop"):
            return _run_mesh_loop_impl(
                cfg, zones, max_rounds=max_rounds, generate=generate,
                evaluate=evaluate, params=params, bl_walls=bl_walls)
    except runtime_lock.BusyError as exc:
        return {"status": "busy", "rounds": [], "params": {}, "mesh_file": "",
                "message": str(exc)}


def _run_mesh_loop_impl(cfg, zones, *, max_rounds: int = REFINE["max_rounds"],
                        generate: Optional[Callable] = None,
                        evaluate: Optional[Callable] = None,
                        params: Optional[Dict[str, Any]] = None,
                        bl_walls=None) -> Dict[str, Any]:
    """Recommend, generate, evaluate and refine at most ``max_rounds`` times.

    Returns ``{"status", "rounds": [...], "params", "mesh_file", "message", "missing"}`` where status is one
    of ``no_recommendation | no_rounds | accepted | unverified | generate_failed | not_converged``.
    """
    trace = []
    if max_rounds <= 0:
        return {"status": "no_rounds", "rounds": [], "params": {},
                "mesh_file": "", "message": "max_rounds<=0：未执行任何网格生成"}

    current = dict(params or {})
    rationale = []
    if not current:
        rec = mesh_expert.recommend_for(cfg, zones, bl_walls=bl_walls)
        if not rec.get("ok"):
            return {"status": "no_recommendation", "rounds": [], "params": {},
                    "missing": rec.get("missing") or [],
                    "mesh_file": "",
                    "message": "缺少物理参数，无法推荐网格：" + ", ".join(rec.get("missing") or [])}
        current = dict(rec["params"])
        rationale = list(rec.get("rationale") or [])

    # Keep the trace honest: if a recommendation omitted a BL/global value, show
    # the config value that _default_generate will actually use.
    _cm = getattr(cfg, "mesh", None)
    for _key in ("inflation_layers", "bl_first_height", "bl_growth", "bl_walls",
                 "target_size", "domain_size", "growth_rate"):
        _val = current.get(_key)
        _cfg_val = getattr(_cm, _key, None)
        if _val in (None, "", 0, [], {}) and _cfg_val not in (None, "", 0, [], {}):
            current[_key] = _cfg_val

    gen = generate or (lambda p: _default_generate(cfg, p))
    ev = evaluate or (lambda m: _default_evaluate(m, cfg))

    mesh_file = ""
    for rnd in range(1, int(max_rounds) + 1):
        try:
            mesh_file = str(gen(current))
        except Exception as exc:  # noqa: BLE001 - a crashed mesher must be reported, not swallowed
            trace.append({"round": rnd, "params": dict(current), "status": "generate_failed",
                          "error": f"{type(exc).__name__}: {exc}", "reason": "", "action": "stop"})
            return {"status": "generate_failed", "rounds": trace, "params": current,
                    "mesh_file": "", "rationale": rationale,
                    "message": f"第 {rnd} 轮网格生成失败：{type(exc).__name__}: {exc}"}
        try:
            verdict = ev(mesh_file) or {}
        except Exception as exc:  # noqa: BLE001
            verdict = {"status": "unverified", "reason": f"{type(exc).__name__}: {exc}"}

        status = str(verdict.get("status") or "").lower()
        if status in ("accept", "accepted", "ok"):
            trace.append({"round": rnd, "params": dict(current), "status": "accepted",
                          "verdict": verdict, "reason": "", "action": "stop"})
            return {"status": "accepted", "rounds": trace, "params": current,
                    "mesh_file": mesh_file, "rationale": rationale,
                    "message": f"第 {rnd} 轮网格质量达标：{mesh_file}"}
        if status in ("unverified", "unknown", ""):
            _why = (str(verdict.get("reason") or verdict.get("message") or "")
                    or "质量评估不可用")
            trace.append({"round": rnd, "params": dict(current), "status": "unverified",
                          "verdict": verdict, "reason": _why, "action": "stop"})
            return {"status": "unverified", "rounds": trace, "params": current,
                    "mesh_file": mesh_file, "rationale": rationale,
                    "message": f"网格已生成，但质量未能评估：{_why}（不能视为通过）"}

        new_params, reason, action = mesh_expert.refine_once(current, verdict)
        trace.append({"round": rnd, "params": dict(current), "status": "rejected",
                      "verdict": verdict, "reason": reason, "action": action})
        if action != "refine" or new_params == current:
            return {"status": "not_converged", "rounds": trace, "params": current,
                    "mesh_file": mesh_file, "rationale": rationale,
                    "message": f"第 {rnd} 轮质量未达标，无法继续精化：{reason}"}
        if rnd == int(max_rounds):
            return {"status": "not_converged", "rounds": trace, "params": new_params,
                    "mesh_file": mesh_file, "rationale": rationale,
                    "message": (f"连续 {rnd} 轮网格质量未达标；最后一轮：{reason}。"
                                "建议人工检查局部加密/边界层设置。")}
        current = new_params
    return {"status": "not_converged", "rounds": trace, "params": current,
            "mesh_file": mesh_file, "rationale": rationale, "message": "未收敛"}
