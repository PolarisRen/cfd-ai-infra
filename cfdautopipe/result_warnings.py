"""Deterministic solver-side quality warnings (no report / LLM dependency).

This is the neutral source for run-quality caveats used by the solver result
and by :func:`cfdautopipe.memory.record_run`.  It may read the simulation
config, the run result and small JSON artifacts written by the solver, but it
never imports the optional report renderer.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def last_residuals(cfg: Any) -> Dict[str, float]:
    """Per-equation last residual from ``{name}_residuals.json``."""
    data = _read_json(Path(cfg.output_dir) / f"{cfg.name}_residuals.json")
    out: Dict[str, float] = {}
    if isinstance(data, dict):
        for eq, series in data.items():
            if isinstance(series, (list, tuple)) and series:
                try:
                    out[str(eq)] = float(series[-1])
                except (TypeError, ValueError):
                    pass
    return out


def convergence_threshold(cfg: Any):
    """The configured residual threshold (``None`` when not set)."""
    try:
        return float((cfg.solve.convergence or {}).get("residuals"))
    except (TypeError, ValueError, AttributeError):
        return None


def convergence_reconciliation(cfg: Any) -> Dict[str, Any]:
    """Cross-check the transcript convergence marker against residual arithmetic."""
    out_dir = Path(cfg.output_dir)
    meta = _read_json(out_dir / f"{cfg.name}_residuals.meta.json")
    data = _read_json(out_dir / f"{cfg.name}_residuals.json")
    marker = meta.get("converged") if isinstance(meta, dict) else None
    thr = convergence_threshold(cfg)
    arith = None
    worst = None
    if isinstance(data, dict) and data and thr is not None:
        for series in data.values():
            if isinstance(series, (list, tuple)) and series:
                try:
                    v = float(series[-1])
                except (TypeError, ValueError):
                    continue
                worst = v if worst is None else max(worst, v)
        if worst is not None:
            arith = worst <= thr
    conflict = (marker is not None and arith is not None
                and bool(marker) != bool(arith))
    return {"marker": marker, "arithmetic": arith, "threshold": thr,
            "worst_last": worst, "conflict": conflict,
            "converged": (False if conflict else marker)}


def summary_warnings(cfg: Any,
                     result: Mapping[str, Any] | None = None) -> List[str]:
    """Return deterministic quality caveats from solver-owned data/result.

    Four config/artifact checks are preserved from the former report helper.
    In addition, structured solver results contribute their mesh / config /
    contour / generic warnings, an explicitly empty residual source and an
    explicitly incomplete force extraction.  Nothing is fabricated for
    missing fields; values are never defaulted to zero.
    """
    warns: List[str] = []
    seen: set[str] = set()

    def add(message: Any) -> None:
        if not isinstance(message, str):
            return
        text = message.strip()
        if not text or text in seen:
            return
        seen.add(text)
        warns.append(text)

    # (1) forces not configured -> no lift/drag at all
    if not (cfg.results.forces or []):
        add("⚠️ 受力报告未生成（未配置受力面），升阻力不可用")

    # (2) residuals vs the configured criterion (per-equation when a mapping)
    last = last_residuals(cfg)
    conv = (cfg.solve.convergence or {}).get("residuals")
    if last and conv is not None:
        if isinstance(conv, dict):
            for eq, tol in conv.items():
                try:
                    tol = float(tol)
                except (TypeError, ValueError):
                    continue
                v = last.get(str(eq))
                if v is not None and v > tol:
                    add(f"⚠️ {eq} 最终残差 {v:.1e} 未达判据 {tol:.1e}，"
                        "结果不宜用于定量判断")
        else:
            try:
                tol = float(conv)
            except (TypeError, ValueError):
                tol = None
            if tol is not None:
                worst = max(last, key=lambda k: last[k])
                if last[worst] > tol:
                    add(f"⚠️ 最终残差 {last[worst]:.1e} 未达判据 {tol:.1e}，"
                        "结果不宜用于定量判断")

    # (3) reference values: empty (neutral) vs all-1.0 (ambiguous, not
    #     automatically invalid).  Unit-normalised cases (e.g. a 2D cylinder
    #     with D=1, U=1, rho=1 and unit span) legitimately use all-1.0 values,
    #     so only flag *unconfirmed* all-1.0 values as needing confirmation.
    #     ``confirmed: true`` / ``source: user_confirmed`` or an explicit
    #     ``basis`` / ``note`` acknowledges the choice and suppresses it.
    ref = cfg.results.reference or {}
    keys = ("velocity", "density", "area", "length")
    if not ref:
        add("参考值未设置，CL/CD 未计算")
    else:
        vals = [ref.get(k) for k in keys]
        if all(v is not None for v in vals):
            try:
                if all(float(v) == 1.0 for v in vals):
                    confirmed = (
                        ref.get("confirmed") is True
                        or str(ref.get("status") or "").strip().lower()
                        in ("confirmed", "user_confirmed")
                        or str(ref.get("source") or "").strip().lower()
                        in ("confirmed", "user_confirmed")
                        or bool(str(ref.get("basis") or "").strip())
                        or bool(str(ref.get("note") or "").strip())
                    )
                    if not confirmed:
                        add("⚠️ 参考值速度/密度/面积/长度均为 1.0，需确认是否为有意设置"
                            "（也可能只是未修改的默认占位）；确认前 CL/CD 仅作暂定")
            except (TypeError, ValueError):
                pass

    # (4) convergence marker vs residual arithmetic cross-check
    rec = convergence_reconciliation(cfg)
    if rec["conflict"]:
        add(f"⚠️ 收敛标记与残差算术矛盾（标记={rec['marker']}，"
            f"末残差判={rec['arithmetic']}，阈值={rec['threshold']:g}）："
            "以算术为准记未收敛，标记侧事实留痕，不静默改判")

    # (5) structured solver result warnings (never borrowed from a renderer)
    if isinstance(result, Mapping):
        for key in ("summary_warnings", "warnings", "mesh_warnings",
                    "config_warnings", "contour_failures"):
            raw = result.get(key)
            if isinstance(raw, (list, tuple)):
                for item in raw:
                    add(item)
        if "residual_source" in result and not str(
                result.get("residual_source") or "").strip():
            add("残差来源为空（residual_source 为空）：transcript 未解析出残差序列")
        if result.get("forces_complete") is False:
            add("受力结果不完整（forces_complete=false）")
    return warns
