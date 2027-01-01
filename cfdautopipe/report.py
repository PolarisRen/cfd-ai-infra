"""Consolidated Markdown report from existing artifacts (offline, no ANSYS).

Turns the scattered outputs (workflow JSON, mesh history, residuals, forces,
pressure CSV, summary) into one deliverable report. Pure read + template - it
never launches Fluent.

CLI:
    python -m cfdautopipe.report <config.yaml>
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from cfdautopipe.config import SimulationConfig
from cfdautopipe.report_i18n import (
    localize_known_message,
    normalize_language,
    pick_language,
    resolve_language_pair,
)


def _effective_language(cfg: SimulationConfig, lang: Optional[str] = None,
                        language: Optional[str] = None) -> str:
    """Resolve explicit selector > ``cfg.report.language`` > historical zh."""
    explicit = resolve_language_pair(language=language, lang=lang)
    configured = getattr(getattr(cfg, "report", None), "language", None)
    return pick_language(explicit=explicit, configured=configured, default="zh")


def _en_message(value: Any) -> str:
    return localize_known_message(value, "en")

def _read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _simulated_marker(cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    """Return provenance when this run's artifacts came from the fake backend."""
    if str(getattr(cfg, "_cfa_solver_backend", "") or "").lower() == "fake":
        return {"scenario": getattr(cfg, "_cfa_fake_scenario", None)}
    out_dir = Path(cfg.output_dir)
    meta = _read_json(out_dir / f"{cfg.name}_residuals.meta.json")
    if isinstance(meta, dict) and (meta.get("simulated") is True
                                   or str(meta.get("backend") or "") == "fake"):
        return {"scenario": meta.get("scenario")}
    snaps = sorted(
        out_dir.glob(f"{cfg.name}*result_snapshot*.json"),
        key=lambda p: p.stat().st_mtime if p.stat().st_size >= 0 else 0,
        reverse=True)
    for snap_path in snaps:
        snap = _read_json(snap_path)
        if not isinstance(snap, dict):
            continue
        prov = snap.get("provenance") if isinstance(snap.get("provenance"), dict) else {}
        if snap.get("simulated") is True or prov.get("simulated") is True:
            scenario = snap.get("scenario") or prov.get("scenario")
            return {"scenario": scenario}
    result_json = _read_json(out_dir / f"{cfg.name}.result.json")
    if isinstance(result_json, dict) and result_json.get("simulated") is True:
        return {"scenario": result_json.get("scenario")}
    return None


def _simulated_banner(info: Dict[str, Any], *, lang: str = "zh") -> List[str]:
    scenario = info.get("scenario")
    extra = f"；场景 scenario={scenario}" if scenario else ""
    if lang == "en":
        return ["> **SIMULATED RUN (not a real CFD solve)** — backend=fake"
                + (f", scenario={scenario}" if scenario else "")
                + ". Results are for development/testing only and must NOT be used as verification results.",
                ""]
    return [f"> **模拟运行（非真实求解）** — backend=fake{extra}。"
            "结果仅用于开发/测试，不可作为验证结果或正式交付依据。", ""]


def _mesh_section(cfg: SimulationConfig,
                  notices: Optional[List[str]] = None,
                  seen: Optional[set] = None) -> List[str]:
    try:
        from cfdautopipe import history

        h = history.geometry_hash(cfg.geometry.file, cfg.geometry.units)
        recs = history.find_by_hash(h)
    except Exception as exc:  # noqa: BLE001
        # error-skip (data SHOULD exist but the history read blew up) -> trace,
        # unlike the legitimate "no data" path below which stays silent.
        _skip_notice(notices, seen, "mesh-section", exc)
        recs = []
    if not recs:
        return []  # no data -> omit the section entirely (no debug text)
    rec = recs[-1]
    rounds = rec.get("rounds") or []
    last = rounds[-1] if rounds else {}
    metrics = last.get("metrics") or {}
    reco = rec.get("recommendation") or {}
    rows = [
        ("网格引擎", rec.get("engine_used")),
        ("网格结论", rec.get("final_verdict")),
        ("目标尺寸", last.get("target_size", reco.get("target_size"))),
        ("边界层层数", reco.get("boundary_layers")),
        ("单元数", metrics.get("cells")),
        ("最小正交质量", metrics.get("min_orthogonal_quality")),
        ("最大偏斜", metrics.get("max_skewness")),
    ]
    out = ["| 项 | 值 |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows if v is not None]
    return out + [""]


def _residual_provenance(meta: Any) -> List[str]:
    """Render the residual source + convergence marker (item 5)."""
    if not isinstance(meta, dict):
        return []
    src = meta.get("source") or ""
    src_txt = "transcript（Fluent 输出）" if src == "transcript" else "未采集（首读为空）"
    conv = meta.get("converged")
    conv_txt = {True: "有", False: "无", None: "未检出"}.get(conv, "未检出")
    return [f"- 残差来源：{src_txt}", f"- 收敛标记：{conv_txt}"]


def _residual_section(cfg: SimulationConfig) -> List[str]:
    out_dir = Path(cfg.output_dir)
    is_transient = str(getattr(cfg.fluid, "time", "") or "").strip().lower() == "transient"
    data = _read_json(out_dir / f"{cfg.name}_residuals.json")
    meta = _read_json(out_dir / f"{cfg.name}_residuals.meta.json")
    if not isinstance(data, dict) or not data:
        # first read produced nothing: surface the warning instead of hiding it
        if isinstance(meta, dict) and meta.get("first_read_empty"):
            return _residual_provenance(meta) + [""]
        return []  # no data -> omit the section
    # The threshold comes from the SAME helper the verdict uses, so the report cannot
    # judge by a different number than convergence.assess_steady does. Reading the config
    # directly (the previous form) left thr=None whenever the user had not set the value,
    # while the verdict silently defaulted to 1e-3 - two criteria, one of them invisible.
    from cfdautopipe import convergence as _conv

    try:
        thr, thr_src = _conv._threshold(cfg)
    except Exception:  # noqa: BLE001
        thr, thr_src = 1e-3, "default"
    out = _residual_provenance(meta)
    out.append(f"- 判定阈值：{thr:g}（来源：{thr_src}）")
    if is_transient:
        out.append("- 说明：瞬态计算的残差表为各时间步内迭代的末值，不代表力统计进入饱和或验证级收敛。")
    if out:
        out += [""]
    out += ["| 方程 | 末值残差 | 收敛阈值 | 末值判据状态 |", "|---|---|---|---|"]
    for eq, series in data.items():
        last = None
        if isinstance(series, (list, tuple)) and series:
            try:
                last = float(series[-1])
            except (TypeError, ValueError):
                last = None
        if last is None:
            out.append(f"| {eq} | {series} | — | — |")
            continue
        if thr is None:
            out.append(f"| {eq} | {last:.3e} | — | — |")
        else:
            if is_transient:
                state = "低于阈值（单步残差）" if last <= thr else "高于阈值（未达判据）"
            else:
                state = "收敛" if last <= thr else "未收敛"
            out.append(f"| {eq} | {last:.3e} | {thr:.1e} | {state} |")
    rec = _convergence_reconciliation(cfg)
    if rec["conflict"]:
        out += ["",
                f"**收敛矛盾**：transcript 标记 = {rec['marker']}，算术判 = "
                f"{rec['arithmetic']}（阈值 {rec['threshold']:g}）；"
                "以算术为准记未收敛，标记侧事实留痕，不静默改判。"]
    return out + [""]


def _forces_section(cfg: SimulationConfig) -> List[str]:
    """Do not dump raw XYZ force vectors into the main report.

    The engineer-facing numbers are CL/CD/L/D in 结果摘要; wall-by-wall vectors belong in an appendix
    (or the forces file itself). Keeping only the coefficient lines avoids the "database dump" look.
    """
    out_dir = Path(cfg.output_dir)
    for cand in (out_dir / f"{cfg.name}_forces.txt", out_dir / "cfa_forces.csv"):
        if not cand.is_file():
            continue
        try:
            text = cand.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        # raw CL=/CD= lines would duplicate 结果摘要; the forces file stays the appendix.
        return []
    return []


def _pressure_section(cfg: SimulationConfig) -> List[str]:
    out_dir = Path(cfg.output_dir)
    cands = sorted(out_dir.glob(f"{cfg.name}*pressure*.csv"))
    if not cands:
        return []
    p = cands[0]
    try:
        with p.open(encoding="utf-8", errors="ignore") as fh:
            rows = list(csv.reader(fh))[:6]
    except OSError:
        return []
    out: List[str] = []
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return out + [""]


def _setup_section(cfg: SimulationConfig) -> List[str]:
    fluid = cfg.fluid
    solve = cfg.solve
    is_transient = str(fluid.time or "").strip().lower() == "transient"
    rows = [
        ("求解器", fluid.model or "pressure-based"),
        ("湍流模型", fluid.viscosity_model),
        ("稳态/瞬态", fluid.time),
        ("温度 (K)", fluid.temperature),
        ("操作压力 (Pa)", fluid.operating_pressure),
        ("最大时间步数" if is_transient else "最大迭代步数", solve.max_iterations),
        ("并行核数", solve.parallel or "自动"),
        ("监测", ", ".join(solve.monitors or []) or "—"),
    ]
    out = ["| 项 | 值 |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows if v not in (None, "")]
    return out + [""]


def _boundary_section(cfg: SimulationConfig) -> List[str]:
    bounds = cfg.boundary.boundaries or {}
    if not bounds:
        return []
    units = {"velocity-inlet": "m/s", "mass-flow-inlet": "kg/s",
             "pressure-inlet": "Pa", "pressure-outlet": "Pa",
             "pressure-far-field": "Pa"}
    out = ["| 面/区域 | 类型 | 值 | 单位 |", "|---|---|---|---|"]
    for name, spec in bounds.items():
        if not isinstance(spec, dict):
            continue
        btype = str(spec.get("type", ""))
        val = spec.get("magnitude", spec.get("gauge_pressure",
                                            spec.get("value", "—")))
        unit = units.get(btype.replace("_", "-").lower(), "—")
        out.append(f"| {name} | {btype} | {val} | {unit} |")
    return out + [""]


def _objective_line(cfg: SimulationConfig) -> str:
    """One sentence describing what this run computes (data, not judgement)."""
    subj = Path(cfg.geometry.file).name if cfg.geometry.file else cfg.name
    conds: List[str] = []
    for _name, spec in (cfg.boundary.boundaries or {}).items():
        if not isinstance(spec, dict):
            continue
        btype = str(spec.get("type", "")).replace("_", "-").lower()
        if btype in ("pressure-far-field", "pressure-farfield"):
            mach = spec.get("mach", spec.get("mach_number"))
            gauge = spec.get("gauge_pressure")
            if mach is not None:
                conds.append(f"马赫数 {mach}")
            if gauge is not None:
                conds.append(f"远场表压 {gauge} Pa")
        elif btype == "velocity-inlet" and spec.get("magnitude") is not None:
            conds.append(f"入口速度 {spec['magnitude']} m/s")
    outs: List[str] = []
    if cfg.results.forces:
        outs.append("升力/阻力系数")
    if (cfg.results.pressure_plane or {}).get("enabled"):
        outs.append("截面压力分布")
    if not outs:
        outs.append("场变量")
    cond = ("，工况：" + "、".join(conds)) if conds else ""
    time_txt = {"transient": "瞬态", "steady": "稳态"}.get(
        str(cfg.fluid.time or "").strip().lower(), str(cfg.fluid.time or ""))
    return (f"本次仿真对 {subj} 进行 {time_txt} "
            f"{cfg.fluid.viscosity_model or '数值'} 数值模拟{cond}，"
            f"输出 {'、'.join(dict.fromkeys(outs))}。")


def _load_mesh_metrics(cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    try:
        from cfdautopipe import history

        h = history.geometry_hash(cfg.geometry.file, cfg.geometry.units)
        recs = history.find_by_hash(h)
    except Exception:  # noqa: BLE001
        recs = []
    if not recs:
        return None
    rec = recs[-1]
    rounds = rec.get("rounds") or []
    last = rounds[-1] if rounds else {}
    m = last.get("metrics") or {}
    return {"cells": m.get("cells"),
            "min_orthogonal_quality": m.get("min_orthogonal_quality"),
            "max_skewness": m.get("max_skewness")}


def _residual_stats(cfg: SimulationConfig):
    """Return ``(max last residual, actual step count)`` from residuals.json."""
    data = _read_json(Path(cfg.output_dir) / f"{cfg.name}_residuals.json")
    if not isinstance(data, dict):
        return None, 0
    vals: List[float] = []
    steps = 0
    for series in data.values():
        if isinstance(series, (list, tuple)) and series:
            steps = max(steps, len(series))
            try:
                vals.append(float(series[-1]))
            except (TypeError, ValueError):
                pass
    return (max(vals) if vals else None), steps


def _last_residuals(cfg: SimulationConfig) -> Dict[str, float]:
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


def _convergence_threshold(cfg: SimulationConfig):
    """The ONE residual threshold (same value the residual section uses)."""
    try:
        return float((cfg.solve.convergence or {}).get("residuals"))
    except (TypeError, ValueError):
        return None


def _convergence_reconciliation(cfg: SimulationConfig) -> Dict[str, Any]:
    """M1: cross-check the transcript convergence MARKER vs the residual
    ARITHMETIC (last value vs the SAME threshold).

    Never corrects silently: on a conflict the conservative side (not
    converged) is reported and the marker's claim is KEPT as evidence. A
    conflict is a real finding (the two signals disagreed), not something to
    smooth over.
    """
    out_dir = Path(cfg.output_dir)
    meta = _read_json(out_dir / f"{cfg.name}_residuals.meta.json")
    data = _read_json(out_dir / f"{cfg.name}_residuals.json")
    marker = meta.get("converged") if isinstance(meta, dict) else None
    thr = _convergence_threshold(cfg)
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


def summary_warnings(cfg: SimulationConfig) -> List[str]:
    """Deterministic quality caveats for a run's result summary (Item 1).

    Pure: compares config + artifacts only, zero LLM. Four independent
    branches; nothing is emitted when everything is normal (no crying wolf).
    The implementation lives in the neutral solver-side
    :mod:`cfdautopipe.result_warnings`; this wrapper remains for report/legacy
    callers, while the solver result and memory records do not depend on this
    report module.
    """
    from cfdautopipe.result_warnings import summary_warnings as _neutral

    return _neutral(cfg)


def _parse_forces_text(text: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, label in (("net_pressure", "Net Pressure"),
                       ("net_viscous", "Net Viscous"),
                       ("net_total", "Net Total")):
        m = re.search(rf"{label}\s*:\s*\(([^)]+)\)", text)
        if m:
            try:
                out[key] = [float(x) for x in m.group(1).split()][:3]
            except ValueError:
                pass
    for key in ("CL", "CD"):
        m = re.search(rf"\b{key}\s*=\s*([-\d.eE+]+)", text)
        if m:
            try:
                out[key] = float(m.group(1))
            except ValueError:
                pass
    return out


def _load_forces(cfg: SimulationConfig) -> Optional[Dict[str, Any]]:
    out_dir = Path(cfg.output_dir)
    j = _read_json(out_dir / f"{cfg.name}_forces.json")
    if isinstance(j, dict) and j:
        return j
    for cand in (out_dir / f"{cfg.name}_forces.txt",
                 out_dir / "cfa_forces.csv"):
        if cand.is_file():
            try:
                parsed = _parse_forces_text(
                    cand.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
            if parsed:
                return parsed
    return None


def build_result_summary(cfg: SimulationConfig) -> List[str]:
    """Section 六: pure data assembly (no judgement, missing -> skip)."""
    wf = _read_json(Path(cfg.output_dir) / f"{cfg.name}_workflow.json")
    data = (wf or {}).get("config") if isinstance(wf, dict) else None
    data = data if isinstance(data, dict) else {}
    fluid = data.get("fluid") or {}
    solve = data.get("solve") or {}
    geo = data.get("geometry") or {}

    lines: List[str] = []

    # deterministic quality caveats first (Item 1); none when all normal
    warns = summary_warnings(cfg)
    if warns:
        lines += ["**结果可用性提示**：", *[f"- {w}" for w in warns], ""]

    geom = geo.get("file") or cfg.geometry.file or ""
    dim = data.get("dimension") or cfg.dimension
    time_mode = fluid.get("time") or cfg.fluid.time
    if geom:
        lines += [f"本次仿真对 {Path(geom).name} 进行了 {dim} {time_mode} 数值模拟。", ""]

    m = _load_mesh_metrics(cfg)
    if m and m.get("cells"):
        parts = [f"共 {int(m['cells']):,} 个单元"]
        if m.get("min_orthogonal_quality") is not None:
            parts.append(f"最小正交质量 {float(m['min_orthogonal_quality']):.3f}")
        if m.get("max_skewness") is not None:
            parts.append(f"最大偏斜度 {float(m['max_skewness']):.3f}")
        lines += [f"**网格**：{'，'.join(parts)}。", ""]

    last_res, steps = _residual_stats(cfg)
    max_iter = solve.get("max_iterations") or cfg.solve.max_iterations
    thr = _convergence_threshold(cfg)
    is_transient = str(time_mode or "").strip().lower() == "transient"
    if steps or max_iter:
        parts = []
        model = fluid.get("viscosity_model") or cfg.fluid.viscosity_model or ""
        if model:
            parts.append(f"采用 {model}")
        if is_transient:
            if steps:
                parts.append(f"保存 {int(steps)} 个残差采样点（每时间步可含多次内迭代）")
            if max_iter:
                parts.append(f"配置最多 {int(max_iter)} 个时间步")
        else:
            iters = steps or max_iter
            if iters:
                parts.append(f"迭代 {int(iters)} 步")
        if last_res is not None:
            if thr is not None:
                if last_res > thr:
                    parts.append(f"末步残差 {last_res:.1e} 高于判据 {thr:.1e}（未达收敛判据）")
                else:
                    parts.append(f"末步残差 {last_res:.1e} 不高于判据 {thr:.1e}")
            else:
                parts.append(f"末步残差 {last_res:.1e}（未设残差判据）")
        if parts:
            lines += [f"**求解**：{'，'.join(parts)}。", ""]

    bounds = ((data.get("boundary") or {}).get("boundaries")
              or cfg.boundary.boundaries or {})
    if bounds:
        lines.append("**边界条件**：")
        for name, spec in bounds.items():
            if not isinstance(spec, dict):
                continue
            btype = spec.get("type", "")
            val = spec.get("magnitude", spec.get("gauge_pressure",
                                                spec.get("value", "")))
            lines.append(f"- {name}: {btype} = {val}")
        lines.append("")

    # CL/CD only: the Net force vectors are already shown in 结果分析 (受力),
    # so repeating them here would be redundant.
    forces = _load_forces(cfg)
    if forces:
        cl, cd = forces.get("CL"), forces.get("CD")
        parts: List[str] = []
        if is_transient:
            # A terminal flow-time sample is not a cycle mean / saturation
            # statistic.  Never present it as the main result of a transient run.
            if cl is not None:
                parts.append(f"- 末步瞬时升力系数 CL = {float(cl):.4f}")
            if cd is not None:
                parts.append(f"- 末步瞬时阻力系数 CD = {float(cd):.4f}")
            if cl is not None and cd:
                parts.append(f"- 末步瞬时升降比 L/D = {float(cl) / float(cd):.2f}"
                             "（单时刻数值，非周期统计或性能指标）")
            if parts:
                lines += ["**末步瞬时力系数（单时刻；不代表周期平均、饱和统计或时间平均）**：",
                          *parts, ""]
        else:
            if cl is not None:
                parts.append(f"- **升力系数 CL = {float(cl):.4f}**")
            if cd is not None:
                parts.append(f"- **阻力系数 CD = {float(cd):.4f}**")
            if cl is not None and cd:
                parts.append(f"- **升阻比 L/D = {float(cl) / float(cd):.2f}**")
            if parts:
                ref_pending = any("参考值" in w and "暂定" in w for w in warns)
                heading = ("**主要结果（参考值待确认，CL/CD 仅作暂定）**："
                           if ref_pending else "**主要结果**：")
                lines += [heading, *parts, ""]

    out_dir = Path(cfg.output_dir)
    files = sorted(p.name for p in out_dir.glob(f"{cfg.name}*")) \
        if out_dir.is_dir() else []
    if files:
        lines.append("**产物文件**：")
        lines += [f"- {a}" for a in files]
        lines.append("")
    return lines


def _archive_existing(path: Path) -> None:
    """Keep history: move an existing report to a timestamped sibling."""
    if not path.is_file():
        return
    ts = time.strftime("%Y%m%d_%H%M%S")
    archive = path.with_name(f"{path.stem}_{ts}{path.suffix}")
    try:
        path.replace(archive)
    except OSError:
        pass


def _setup_matplotlib() -> Optional[Any]:
    """Return ``matplotlib.pyplot`` with an Agg backend + CJK font, or None."""
    try:
        import warnings

        import matplotlib

        matplotlib.use("Agg")
        matplotlib.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei"]
        matplotlib.rcParams["axes.unicode_minus"] = False
        warnings.filterwarnings("ignore", message=".*does not have a glyph.*")
        import matplotlib.pyplot as plt

        return plt
    except Exception:  # noqa: BLE001 - matplotlib is optional
        return None


def _plot_residuals(cfg: SimulationConfig, out_dir: Path,
                    lang: str = "zh") -> Optional[Path]:
    plt = _setup_matplotlib()
    if plt is None:
        return None
    data = _read_json(out_dir / f"{cfg.name}_residuals.json")
    if not isinstance(data, dict) or not data:
        return None
    fig, ax = plt.subplots(figsize=(8, 5))
    plotted = False
    for eq, series in data.items():
        if not isinstance(series, (list, tuple)) or not series:
            continue
        try:
            vals = [float(x) for x in series]
        except (TypeError, ValueError):
            continue
        pts = [(i + 1, v) for i, v in enumerate(vals) if v > 0]
        if not pts:
            continue
        ax.semilogy([p[0] for p in pts], [p[1] for p in pts],
                    label=eq, linewidth=1)
        plotted = True
    if not plotted:
        plt.close(fig)
        return None
    if normalize_language(lang) == "en":
        ax.set_xlabel("Iteration")
        ax.set_ylabel("Residual")
    else:
        ax.set_xlabel("迭代步")
        ax.set_ylabel("残差")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(loc="upper right", fontsize=8)
    path = out_dir / "residuals.png"
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return path


def _read_pressure_xy(cfg: SimulationConfig):
    cands = sorted(Path(cfg.output_dir).glob(f"{cfg.name}*pressure*.csv"))
    if not cands:
        return None
    p = cands[0]
    xs: List[float] = []
    ys: List[float] = []
    try:
        with p.open(encoding="utf-8", errors="ignore") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            ix, ip = 1, -1
            if header:
                for i, h in enumerate(header):
                    hl = h.strip().lower()
                    if "x" in hl and ("coordinate" in hl or hl == "x"):
                        ix = i
                    if "pressure" in hl or hl == "p":
                        ip = i
            for row in reader:
                try:
                    xs.append(float(row[ix]))
                    ys.append(float(row[ip]))
                except (ValueError, IndexError):
                    continue
    except OSError:
        return None
    return (xs, ys) if xs else None


def _plot_pressure(cfg: SimulationConfig, out_dir: Path,
                   lang: str = "zh") -> Optional[Path]:
    plt = _setup_matplotlib()
    if plt is None:
        return None
    data = _read_pressure_xy(cfg)
    if not data:
        return None
    xs, ys = data
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.scatter(xs, ys, s=4, alpha=0.6)
    ax.set_xlabel("x")
    ax.set_ylabel("Pressure (Pa)" if normalize_language(lang) == "en" else "压力 (Pa)")
    ax.grid(True, alpha=0.3)
    path = out_dir / "pressure_distribution.png"
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return path


_SKIP_TAG = "error-skipped"


def _skip_notice(notices: Optional[List[str]], seen: Optional[set],
                 key: str, exc: Exception) -> None:
    """Record an error-skipped item ONCE (dedup by ``key``); never raises.

    Absence二分法: a legitimate "no data" absence stays silent; an ERROR
    absence (data should exist but generation failed) must leave a trace -
    logger (triage) + the report body notice (fail-visible本体).
    """
    try:
        if seen is not None:
            if key in seen:
                return
            seen.add(key)
        tag = f"{key}({_SKIP_TAG}:{type(exc).__name__})"
        if notices is not None:
            notices.append(tag)
        logger.warning("report item error-skipped: %s", tag)
    except Exception:  # noqa: BLE001
        pass


def build_figures(cfg: SimulationConfig,
                  notices: Optional[List[str]] = None,
                  seen: Optional[set] = None,
                  lang: str = "zh") -> Dict[str, str]:
    """Generate optional report figures; returns ``{kind: filename}``.

    Degrades to ``{}`` when matplotlib is absent or the data is missing. A
    figure that RAISES is recorded as an error-skipped notice (not silently
    dropped) and never interrupts the other figures.
    """
    out_dir = Path(cfg.output_dir)
    out: Dict[str, str] = {}
    for kind, fn in (("residuals", _plot_residuals),
                     ("pressure", _plot_pressure)):
        try:
            path = fn(cfg, out_dir, lang)
            if path is not None:
                out[kind] = path.name
        except Exception as exc:  # noqa: BLE001 - a bad figure must not break report
            _skip_notice(notices, seen, f"figure:{kind}", exc)
    return out


def _mesh_section_en(cfg: SimulationConfig,
                     notices: Optional[List[str]] = None,
                     seen: Optional[set] = None) -> List[str]:
    try:
        from cfdautopipe import history

        h = history.geometry_hash(cfg.geometry.file, cfg.geometry.units)
        recs = history.find_by_hash(h)
    except Exception as exc:  # noqa: BLE001
        _skip_notice(notices, seen, "mesh-section", exc)
        recs = []
    if not recs:
        return []
    rec = recs[-1]
    rounds = rec.get("rounds") or []
    last = rounds[-1] if rounds else {}
    metrics = last.get("metrics") or {}
    reco = rec.get("recommendation") or {}
    rows = [
        ("Grid engine", rec.get("engine_used")),
        ("Mesh verdict", rec.get("final_verdict")),
        ("Target size", last.get("target_size", reco.get("target_size"))),
        ("Boundary-layer layers", reco.get("boundary_layers")),
        ("Cells", metrics.get("cells")),
        ("Min orthogonal quality", metrics.get("min_orthogonal_quality")),
        ("Max skewness", metrics.get("max_skewness")),
    ]
    out = ["| Item | Value |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows if v is not None]
    return out + [""]


def _residual_provenance_en(meta: Any) -> List[str]:
    if not isinstance(meta, dict):
        return []
    src = meta.get("source") or ""
    src_txt = "transcript (Fluent output)" if src == "transcript" else "not collected (first read empty)"
    conv = meta.get("converged")
    conv_txt = {True: "yes", False: "no", None: "not detected"}.get(conv, "not detected")
    return [f"- Residual source: {src_txt}", f"- Convergence marker: {conv_txt}"]


def _residual_section_en(cfg: SimulationConfig) -> List[str]:
    out_dir = Path(cfg.output_dir)
    is_transient = str(getattr(cfg.fluid, "time", "") or "").strip().lower() == "transient"
    data = _read_json(out_dir / f"{cfg.name}_residuals.json")
    meta = _read_json(out_dir / f"{cfg.name}_residuals.meta.json")
    if not isinstance(data, dict) or not data:
        if isinstance(meta, dict) and meta.get("first_read_empty"):
            return _residual_provenance_en(meta) + [""]
        return []
    from cfdautopipe import convergence as _conv

    try:
        thr, thr_src = _conv._threshold(cfg)
    except Exception:  # noqa: BLE001
        thr, thr_src = 1e-3, "default"
    out = _residual_provenance_en(meta)
    out.append(f"- Decision threshold: {thr:g} (source: {thr_src})")
    if is_transient:
        out.append("- Note: Residual histories for a transient run are end-of-inner-iteration values "
                   "within each time step; they do not by themselves establish force-statistic "
                   "saturation or validation-grade convergence.")
    if out:
        out += [""]
    out += ["| Equation | Final residual | Convergence threshold | Final-value criterion state |",
            "|---|---|---|---|"]
    for eq, series in data.items():
        last = None
        if isinstance(series, (list, tuple)) and series:
            try:
                last = float(series[-1])
            except (TypeError, ValueError):
                last = None
        if last is None:
            out.append(f"| {eq} | {series} | — | — |")
            continue
        if thr is None:
            out.append(f"| {eq} | {last:.3e} | — | — |")
        else:
            if is_transient:
                state = ("below threshold (single-step residual)" if last <= thr
                         else "above threshold (criterion not met)")
            else:
                state = "converged" if last <= thr else "not converged"
            out.append(f"| {eq} | {last:.3e} | {thr:.1e} | {state} |")
    rec = _convergence_reconciliation(cfg)
    if rec["conflict"]:
        out += ["",
                f"**Convergence conflict**: transcript marker = {rec['marker']}, arithmetic verdict = "
                f"{rec['arithmetic']} (threshold {rec['threshold']:g}). The arithmetic verdict "
                "(not converged) governs; the marker-side fact is retained, not silently reclassified."]
    return out + [""]


def _setup_section_en(cfg: SimulationConfig) -> List[str]:
    fluid = cfg.fluid
    solve = cfg.solve
    is_transient = str(fluid.time or "").strip().lower() == "transient"
    rows = [
        ("Solver", fluid.model or "pressure-based"),
        ("Turbulence model", fluid.viscosity_model),
        ("Steady/transient", fluid.time),
        ("Temperature (K)", fluid.temperature),
        ("Operating pressure (Pa)", fluid.operating_pressure),
        ("Maximum time steps" if is_transient else "Maximum iterations", solve.max_iterations),
        ("Parallel processes", solve.parallel or "auto"),
        ("Monitors", ", ".join(solve.monitors or []) or "—"),
    ]
    out = ["| Item | Value |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows if v not in (None, "")]
    return out + [""]


def _boundary_section_en(cfg: SimulationConfig) -> List[str]:
    bounds = cfg.boundary.boundaries or {}
    if not bounds:
        return []
    units = {"velocity-inlet": "m/s", "mass-flow-inlet": "kg/s",
             "pressure-inlet": "Pa", "pressure-outlet": "Pa",
             "pressure-far-field": "Pa"}
    out = ["| Zone / region | Type | Value | Unit |", "|---|---|---|---|"]
    for name, spec in bounds.items():
        if not isinstance(spec, dict):
            continue
        btype = str(spec.get("type", ""))
        val = spec.get("magnitude", spec.get("gauge_pressure",
                                            spec.get("value", "—")))
        unit = units.get(btype.replace("_", "-").lower(), "—")
        out.append(f"| {name} | {btype} | {val} | {unit} |")
    return out + [""]


def _objective_line_en(cfg: SimulationConfig) -> str:
    subj = Path(cfg.geometry.file).name if cfg.geometry.file else cfg.name
    conds: List[str] = []
    for _name, spec in (cfg.boundary.boundaries or {}).items():
        if not isinstance(spec, dict):
            continue
        btype = str(spec.get("type", "")).replace("_", "-").lower()
        if btype in ("pressure-far-field", "pressure-farfield"):
            mach = spec.get("mach", spec.get("mach_number"))
            gauge = spec.get("gauge_pressure")
            if mach is not None:
                conds.append(f"Mach number {mach}")
            if gauge is not None:
                conds.append(f"far-field gauge pressure {gauge} Pa")
        elif btype == "velocity-inlet" and spec.get("magnitude") is not None:
            conds.append(f"inlet velocity {spec['magnitude']} m/s")
    outs: List[str] = []
    if cfg.results.forces:
        outs.append("lift/drag coefficients")
    if (cfg.results.pressure_plane or {}).get("enabled"):
        outs.append("section pressure distribution")
    if not outs:
        outs.append("field variables")
    cond = ("; conditions: " + ", ".join(conds)) if conds else ""
    time_txt = {"transient": "transient", "steady": "steady"}.get(
        str(cfg.fluid.time or "").strip().lower(), str(cfg.fluid.time or ""))
    return (f"This simulation performs a {time_txt} "
            f"{cfg.fluid.viscosity_model or 'numerical'} numerical simulation of {subj}{cond}, "
            f"and outputs {', '.join(dict.fromkeys(outs))}.")


def _build_result_summary_en(cfg: SimulationConfig) -> List[str]:
    wf = _read_json(Path(cfg.output_dir) / f"{cfg.name}_workflow.json")
    data = (wf or {}).get("config") if isinstance(wf, dict) else None
    data = data if isinstance(data, dict) else {}
    fluid = data.get("fluid") or {}
    solve = data.get("solve") or {}
    geo = data.get("geometry") or {}

    lines: List[str] = []
    warns = summary_warnings(cfg)
    if warns:
        lines += ["**Result-usability notes**:",
                  *[f"- {_en_message(w)}" for w in warns], ""]

    geom = geo.get("file") or cfg.geometry.file or ""
    dim = data.get("dimension") or cfg.dimension
    time_mode = fluid.get("time") or cfg.fluid.time
    if geom:
        lines += [f"This simulation performed a {dim} {time_mode} numerical simulation of "
                  f"{Path(geom).name}.", ""]

    m = _load_mesh_metrics(cfg)
    if m and m.get("cells"):
        parts = [f"{int(m['cells']):,} cells"]
        if m.get("min_orthogonal_quality") is not None:
            parts.append(f"minimum orthogonal quality {float(m['min_orthogonal_quality']):.3f}")
        if m.get("max_skewness") is not None:
            parts.append(f"maximum skewness {float(m['max_skewness']):.3f}")
        lines += [f"**Mesh**: {', '.join(parts)}.", ""]

    last_res, steps = _residual_stats(cfg)
    max_iter = solve.get("max_iterations") or cfg.solve.max_iterations
    thr = _convergence_threshold(cfg)
    is_transient = str(time_mode or "").strip().lower() == "transient"
    if steps or max_iter:
        parts: List[str] = []
        model = fluid.get("viscosity_model") or cfg.fluid.viscosity_model or ""
        if model:
            parts.append(f"uses {model}")
        if is_transient:
            if steps:
                parts.append(f"saved {int(steps)} residual sampling points (each time step may "
                             "contain multiple inner iterations)")
            if max_iter:
                parts.append(f"configured for at most {int(max_iter)} time steps")
        else:
            iters = steps or max_iter
            if iters:
                parts.append(f"{int(iters)} iterations")
        if last_res is not None:
            if thr is not None:
                if last_res > thr:
                    parts.append(f"final-step residual {last_res:.1e} is above criterion {thr:.1e} "
                                 "(convergence criterion not met)")
                else:
                    parts.append(f"final-step residual {last_res:.1e} does not exceed criterion {thr:.1e}")
            else:
                parts.append(f"final-step residual {last_res:.1e} (no residual criterion configured)")
        if parts:
            lines += [f"**Solve**: {', '.join(parts)}.", ""]

    bounds = ((data.get("boundary") or {}).get("boundaries")
              or cfg.boundary.boundaries or {})
    if bounds:
        lines.append("**Boundary conditions**:")
        for name, spec in bounds.items():
            if not isinstance(spec, dict):
                continue
            btype = spec.get("type", "")
            val = spec.get("magnitude", spec.get("gauge_pressure", spec.get("value", "")))
            lines.append(f"- {name}: {btype} = {val}")
        lines.append("")

    forces = _load_forces(cfg)
    if forces:
        cl, cd = forces.get("CL"), forces.get("CD")
        parts: List[str] = []
        if is_transient:
            if cl is not None:
                parts.append(f"- Final-step instantaneous lift coefficient CL = {float(cl):.4f}")
            if cd is not None:
                parts.append(f"- Final-step instantaneous drag coefficient CD = {float(cd):.4f}")
            if cl is not None and cd:
                parts.append(f"- Final-step instantaneous lift-to-drag ratio L/D = {float(cl) / float(cd):.2f}"
                             " (single-time value, not a cycle mean or performance metric)")
            if parts:
                lines += ["**Final-step instantaneous force coefficients (single time; not a cycle mean, "
                          "saturation statistic, or time average)**:", *parts, ""]
        else:
            if cl is not None:
                parts.append(f"- **Lift coefficient CL = {float(cl):.4f}**")
            if cd is not None:
                parts.append(f"- **Drag coefficient CD = {float(cd):.4f}**")
            if cl is not None and cd:
                parts.append(f"- **Lift-to-drag ratio L/D = {float(cl) / float(cd):.2f}**")
            if parts:
                ref_pending = any("参考值" in w and "暂定" in w for w in warns)
                heading = ("**Primary results (reference values pending confirmation; CL/CD provisional only)**:"
                           if ref_pending else "**Primary results**:")
                lines += [heading, *parts, ""]

    out_dir = Path(cfg.output_dir)
    files = sorted(p.name for p in out_dir.glob(f"{cfg.name}*")) if out_dir.is_dir() else []
    if files:
        lines.append("**Artifact files**:")
        lines += [f"- {a}" for a in files]
        lines.append("")
    return lines


def _build_report_en(cfg: SimulationConfig, no_timestamp: bool = False,
                     status: str = "", message: str = "") -> str:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    notices: List[str] = []
    seen: set = set()
    figures = build_figures(cfg, notices, seen, lang="en")
    sim_info = _simulated_marker(cfg)

    sections: List[Any] = []
    sections.append(("Overview", [
        "| Item | Value |", "|---|---|",
        f"| Geometry model | {Path(cfg.geometry.file).name if cfg.geometry.file else '—'} |",
        f"| Length unit | {cfg.geometry.units} |",
        f"| Dimension | {cfg.dimension} |",
        f"| Output directory | {cfg.output_dir} |",
        "", _objective_line_en(cfg), "",
    ]))
    mesh = _mesh_section_en(cfg, notices, seen)
    if mesh:
        sections.append(("Mesh information", mesh))
    sections.append(("Solver settings", _setup_section_en(cfg)))
    bounds = _boundary_section_en(cfg)
    if bounds:
        sections.append(("Boundary conditions", bounds))
    resid = _residual_section_en(cfg)
    if resid:
        body = list(resid)
        if figures.get("residuals"):
            body += [f"![Residual convergence curves]({figures['residuals']})", ""]
        sections.append(("Convergence history", body))
    res: List[str] = []
    forces = _forces_section(cfg)
    if forces:
        res += ["### Forces", "", *forces]
    pressure = _pressure_section(cfg)
    if pressure:
        res += ["### Section pressure", "", *pressure]
    _pfig = figures.get("pressure")
    if not _pfig:
        _p = next(iter(sorted(Path(cfg.output_dir).glob("pressure*.png"))), None)
        _pfig = _p.name if _p is not None else None
    if _pfig:
        res += [f"![Pressure contour]({_pfig})", ""]
    if res:
        sections.append(("Results", res))
    summary = _build_result_summary_en(cfg)
    if summary:
        sections.append(("Result summary", summary))
    limits: List[str] = []
    _model = str(getattr(cfg.fluid, "viscosity_model", "") or "").strip().lower()
    _laminar_like = _model in ("", "laminar", "inviscid", "euler", "none")
    if int(getattr(cfg.mesh, "inflation_layers", 0) or 0) <= 0 and not _laminar_like:
        limits.append("No turbulent boundary layer (inflation layers) was generated for this run: "
                      "for high-Reynolds-number external flows, drag coefficient CD is sensitive "
                      "to near-wall resolution. Values are for reference only and are not suitable "
                      "for high-accuracy drag-polar analysis; near-wall resolution and a "
                      "mesh-sensitivity study are required.")
    if str(getattr(cfg.fluid, "time", "") or "").strip().lower() == "transient":
        limits.append("This is a transient run: force coefficients and residuals are final-step "
                      "(single-time) records and include no cycle averaging, saturation statistics, "
                      "or time-step/grid-independence verification.")
    if str(getattr(cfg.boundary, "missing_boundary_policy", "fail")).lower() == "skip":
        limits.append("Some boundaries were absent from the mesh and explicitly skipped by configuration; "
                      "results carry WARN_BOUNDARY_SKIPPED and the relevant force integrals exclude "
                      "the missing boundaries.")
    if limits:
        sections.append(("Known limitations", limits + [""]))
    sections.append(("Interpretation boundary", [
        "This system does not perform automatic comparison against literature or experimental reference values.",
        "The report presents run results and convergence status; whether the results are physically "
        "reasonable requires human judgement against reference data.",
        "",
    ]))

    lines: List[str] = [
        "# CFD Simulation Report",
        "",
    ]
    if sim_info:
        lines += _simulated_banner(sim_info, lang="en")
    lines += [
        "| Item | Value |",
        "|---|---|",
        f"| Case name | {cfg.name} |",
        f"| Report date | {ts[:10]} |",
        "| Report version | v1 |",
        "| Author / affiliation | Not provided (not recorded in run artifacts) |",
        "| Archive ID | Not provided (not recorded in run artifacts) |",
        "",
    ]
    if not no_timestamp:
        lines += [f"> Generated at: {ts}", ""]
    if status:
        state = "success" if status == "success" else "failed"
        note = f"> Run status: {state}"
        if status == "success":
            note += (" (workflow execution completed only; does not imply residual convergence "
                     "or validated results)")
        elif message:
            note += f" — {message}"
        lines += [note, ""]
    for i, (title, body) in enumerate(sections):
        lines += [f"## {i + 1}. {title}", "", *body]
    lines += [f"_CFDAutoPipe automatically generated report · Case: {cfg.name} · "
              "Review results together with convergence status and applicability limits_", ""]
    if notices:
        lines += ["## Generation warnings", ""]
        lines += [f"- {n} (omitted because of an error, not because data are absent)" for n in notices]
        lines += [""]
    return "\n".join(lines)


def _append_legacy_evidence(markdown: str, language: str, *,
                            include_evidence: bool = True,
                            kb_dir: Any = None) -> str:
    """Append the shared verified-EV appendix to a legacy Markdown report.

    All verification, hash checking, controlled matching and path scrubbing is
    delegated to :mod:`cfdautopipe.report_evidence`; this wrapper only places
    the rendered appendix at the end of the existing report text.  Report
    verdict/status/numeric content is never modified.
    """
    if not include_evidence:
        return markdown
    try:
        from cfdautopipe import report_evidence as _rev
        block = _rev.assemble_report_evidence(text=markdown, kb_dir=kb_dir)
        appendix = _rev.render_evidence_appendix(block, language=language)
    except Exception:
        try:
            from cfdautopipe import report_evidence as _rev
            block = _rev.unavailable_block(
                "evidence_assembler_unavailable",
                warning="report evidence assembler unavailable; no verified evidence cited",
            )
            appendix = _rev.render_evidence_appendix(block, language=language)
        except Exception:
            if str(language or "").lower().startswith("en"):
                appendix = [
                    "## Knowledge-base evidence references", "",
                    "No verified knowledge-base evidence matched (no citation was fabricated).",
                    "",
                ]
            else:
                appendix = [
                    "## 知识库证据引用", "",
                    "未匹配到已核验知识库证据（不自动补造引用）。", "",
                ]
    if not appendix:
        return markdown
    return str(markdown).rstrip() + "\n\n" + "\n".join(appendix).rstrip() + "\n"


def build_report(cfg: SimulationConfig, lang: Optional[str] = None,
                 no_timestamp: bool = False,
                 status: str = "", message: str = "", *,
                 language: Optional[str] = None,
                 include_evidence: bool = True,
                 kb_dir: Any = None) -> str:
    """Return the consolidated Markdown report as a string.

    ``no_timestamp=True`` omits the generation time so identical inputs produce
    identical output (diff-friendly for batch runs). ``status``/``message``
    record the run outcome (a failed run keeps only the sections it has data
    for, plus the failure reason).
    """
    selected_language = _effective_language(cfg, lang, language)
    if selected_language == "en":
        return _append_legacy_evidence(
            _build_report_en(cfg, no_timestamp=no_timestamp,
                             status=status, message=message),
            selected_language, include_evidence=include_evidence, kb_dir=kb_dir)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    notices: List[str] = []
    seen: set = set()
    figures = build_figures(cfg, notices, seen)
    sim_info = _simulated_marker(cfg)

    # Build only the sections that have data (empty ones are omitted).
    sections: List[Any] = []
    sections.append(("概述", [
        "| 项 | 值 |", "|---|---|",
        f"| 几何模型 | {Path(cfg.geometry.file).name if cfg.geometry.file else '—'} |",
        f"| 长度单位 | {cfg.geometry.units} |",
        f"| 维度 | {cfg.dimension} |",
        f"| 输出目录 | {cfg.output_dir} |",
        "", _objective_line(cfg), "",
    ]))
    mesh = _mesh_section(cfg, notices, seen)
    if mesh:
        sections.append(("网格信息", mesh))
    sections.append(("求解设置", _setup_section(cfg)))
    bounds = _boundary_section(cfg)
    if bounds:
        sections.append(("边界条件", bounds))
    resid = _residual_section(cfg)
    if resid:
        body = list(resid)
        if figures.get("residuals"):
            body += [f"![残差收敛曲线]({figures['residuals']})", ""]
        sections.append(("收敛历史", body))
    res: List[str] = []
    forces = _forces_section(cfg)
    if forces:
        res += ["### 受力", "", *forces]
    pressure = _pressure_section(cfg)
    if pressure:
        res += ["### 截面压力", "", *pressure]
    # Always attach a pressure image when the run produced one, even if no pressure CSV exists.
    _pfig = figures.get("pressure")
    if not _pfig:
        _p = next(iter(sorted(Path(cfg.output_dir).glob("pressure*.png"))), None)
        _pfig = _p.name if _p is not None else None
    if _pfig:
        res += [f"![压力云图]({_pfig})", ""]
    if res:
        sections.append(("结果分析", res))
    summary = build_result_summary(cfg)
    if summary:
        sections.append(("结果摘要", summary))
    # CAPABILITY BOUNDARY, not an empty slot. "Reference: none provided" would read as
    # "waiting for the user to fill it in"; what is true is that no automatic comparison
    # against literature or experimental data exists at all. Stated in the report so that
    # "the report says nothing about correctness" cannot be read as "nothing was wrong".
    limits: List[str] = []
    _model = str(getattr(cfg.fluid, "viscosity_model", "") or "").strip().lower()
    _laminar_like = _model in ("", "laminar", "inviscid", "euler", "none")
    if int(getattr(cfg.mesh, "inflation_layers", 0) or 0) <= 0 and not _laminar_like:
        limits.append("本次计算未生成湍流边界层（膨胀层）：对高雷诺数外流，阻力系数 CD "
                      "对近壁分辨敏感，仅供参考，不可直接用于高精度阻力极曲线分析；"
                      "需补充近壁分辨/网格敏感性评估。")
    if str(getattr(cfg.fluid, "time", "") or "").strip().lower() == "transient":
        limits.append("本报告为瞬态计算：力系数与残差均为末步（单时刻）记录，"
                      "不含周期平均、饱和统计或时间步/网格无关性验证。")
    if str(getattr(cfg.boundary, "missing_boundary_policy", "fail")).lower() == "skip":
        limits.append("部分边界在网格中缺失并按配置显式跳过；结果中带有 "
                      "WARN_BOUNDARY_SKIPPED，相关力积分不包含缺失边界。")
    if limits:
        sections.append(("已知局限", limits + [""]))
    sections.append(("判断边界", [
        "本系统不提供与文献/实验参考值的自动比对。",
        "报告给出运行结果与收敛状态；结果在物理上是否合理，需人工对照参考数据判断。",
        "",
    ]))

    # Cover page + metadata
    lines: List[str] = [
        "# CFD 仿真报告",
        "",
    ]
    if sim_info:
        lines += _simulated_banner(sim_info, lang="zh")
    lines += [
        "| 项 | 值 |",
        "|---|---|",
        f"| 案例名称 | {cfg.name} |",
        f"| 报告日期 | {ts[:10]} |",
        "| 报告版本 | v1 |",
        "| 作者 / 单位 | 未提供（运行记录未包含） |",
        "| 归档编号 | 未提供（运行记录未包含） |",
        "",
    ]
    if not no_timestamp:
        lines += [f"> 生成时间：{ts}", ""]
    if status:
        state = "成功" if status == "success" else "失败"
        note = f"> 运行状态：{state}"
        if status == "success":
            note += "（仅表示求解流程执行完成，不代表残差收敛或结果通过验证）"
        elif message:
            note += f" —— {message}"
        lines += [note, ""]

    numerals = "一二三四五六七八九十"
    for i, (title, body) in enumerate(sections):
        num = numerals[i] if i < len(numerals) else str(i + 1)
        lines += [f"## {num}、{title}", "", *body]
    lines += [f"_CFDAutoPipe 自动生成报告 · 案例：{cfg.name} · 结果需结合收敛状态与适用边界审阅_", ""]
    if notices:
        # 缺席二分法: error-skipped items are collected in ONE fixed block
        # (assertable, hard to miss) - a legitimate "no data" absence is not.
        lines += ["## 生成警告", ""]
        lines += [f"- {n}（因错缺席，非无数据）" for n in notices]
        lines += [""]
    return _append_legacy_evidence(
        "\n".join(lines), selected_language,
        include_evidence=include_evidence, kb_dir=kb_dir)


def _add_runs(paragraph: Any, text: str) -> None:
    """Render inline ``**bold**`` (the report markdown uses it heavily)."""
    for token in re.split(r"(\*\*.+?\*\*)", str(text)):
        if not token:
            continue
        if token.startswith("**") and token.endswith("**") and len(token) > 4:
            run = paragraph.add_run(token[2:-2])
            run.bold = True
        else:
            paragraph.add_run(token)


def _add_md_table(doc: Any, rows: List[List[str]]) -> None:
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    try:
        table.style = "Table Grid"
    except Exception:  # noqa: BLE001 - style may be missing
        pass
    for i, row in enumerate(rows):
        for j in range(cols):
            cell = table.cell(i, j)
            cell.text = ""
            _add_runs(cell.paragraphs[0], row[j] if j < len(row) else "")
    for j in range(cols):  # bold header
        for p in table.cell(0, j).paragraphs:
            for r in p.runs:
                r.bold = True


def _md_to_docx(doc: Any, md: str, base_dir: Optional[str] = None,
                notices: Optional[List[str]] = None,
                seen: Optional[set] = None) -> None:
    """Render the simple Markdown report into a python-docx Document.

    ``base_dir`` resolves relative image paths (the report lives in the output
    dir, but the process cwd may differ). An image that fails is recorded as an
    error-skipped notice (回流到 build_docx 的同一警告集), never silent.
    """
    lines = md.splitlines()
    i, first_heading = 0, True
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("```"):  # code fence
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            p = doc.add_paragraph("\n".join(block))
            for r in p.runs:
                r.font.name = "Consolas"
            continue
        if s.startswith("|"):  # table block
            rows: List[List[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip()
                         for c in lines[i].strip().strip("|").split("|")]
                if not all(set(c) <= set("-: ") for c in cells if c):
                    rows.append(cells)
                i += 1
            _add_md_table(doc, rows)
            continue
        img = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", s)
        if img:
            path = img.group(2)
            if base_dir and not Path(path).is_absolute():
                path = str(Path(base_dir) / path)
            try:
                from docx.shared import Inches
                from cfdautopipe.image_ops import crop_whitespace

                _cropped = crop_whitespace(path)
                doc.add_picture(str(_cropped or path), width=Inches(6))
                cap = doc.add_paragraph()
                _add_runs(cap, img.group(1) or Path(path).stem)
                for _r in cap.runs:
                    _r.italic = True
            except Exception as exc:  # noqa: BLE001 - missing/unreadable image
                _skip_notice(notices, seen, f"docx-image:{Path(path).name}", exc)
                doc.add_paragraph(img.group(1))
            i += 1
            continue
        if s.startswith("#"):
            level = len(s) - len(s.lstrip("#"))
            text = s[level:].strip()
            _add_runs(doc.add_heading("", level=0 if first_heading else min(level, 4)), text)
            first_heading = False
            i += 1
            continue
        if s.startswith("> "):
            _add_runs(doc.add_paragraph(style="Quote"), s[2:])
            i += 1
            continue
        if s.startswith("- "):
            _add_runs(doc.add_paragraph(style="List Bullet"), s[2:])
            i += 1
            continue
        _add_runs(doc.add_paragraph(), s)
        i += 1


def build_docx(cfg: SimulationConfig, path: Optional[str] = None,
               lang: Optional[str] = None, no_timestamp: bool = False,
               status: str = "", message: str = "",
               *, language: Optional[str] = None,
               include_evidence: bool = True,
               kb_dir: Any = None) -> str:
    """Write the report as a Word ``.docx`` (needs ``python-docx``)."""
    from docx import Document

    selected_language = _effective_language(cfg, lang, language)
    notices: List[str] = []
    seen: set = set()
    md = build_report(cfg, lang=selected_language, no_timestamp=no_timestamp,
                      status=status, message=message,
                      include_evidence=include_evidence, kb_dir=kb_dir)
    doc = Document()
    _md_to_docx(doc, md, base_dir=str(cfg.output_dir), notices=notices,
                seen=seen)
    if notices:
        if selected_language == "en":
            doc.add_heading("Generation warnings", level=1)
            for n in notices:
                doc.add_paragraph(
                    f"{n} (omitted because of an error, not because data are absent)",
                    style="List Bullet")
        else:
            doc.add_heading("生成警告", level=1)
            for n in notices:
                doc.add_paragraph(f"{n}（因错缺席，非无数据）", style="List Bullet")
    out = Path(path) if path else (
        Path(cfg.output_dir) / f"{cfg.name}_report.docx")
    out.parent.mkdir(parents=True, exist_ok=True)
    _archive_existing(out)
    doc.save(str(out))
    return str(out)


def write_report(cfg: SimulationConfig, path: Optional[str] = None,
                 lang: Optional[str] = None, no_timestamp: bool = False,
                 fmt: Optional[str] = None,
                 status: str = "", message: str = "",
                 *, language: Optional[str] = None,
                 include_evidence: bool = True,
                 kb_dir: Any = None) -> str:
    """Write the report to ``path`` (Markdown by default; ``fmt="docx"``).

    ``fmt`` is inferred from the extension when not given.
    """
    selected_language = _effective_language(cfg, lang, language)
    if fmt is None:
        fmt = "docx" if str(path or "").lower().endswith(".docx") else "md"
    if fmt.lower() == "docx":
        return build_docx(cfg, path, selected_language, no_timestamp=no_timestamp,
                          status=status, message=message,
                          include_evidence=include_evidence, kb_dir=kb_dir)
    out = Path(path) if path else (
        Path(cfg.output_dir) / f"{cfg.name}_report.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    _archive_existing(out)
    out.write_text(build_report(cfg, selected_language, no_timestamp=no_timestamp,
                                status=status, message=message,
                                include_evidence=include_evidence, kb_dir=kb_dir),
                   encoding="utf-8")
    return str(out)


def main(argv: Optional[List[str]] = None) -> int:
    from cfdautopipe.config import load_sim

    ap = argparse.ArgumentParser(
        description="Build a Markdown / Word report from run artifacts.")
    ap.add_argument("config", help="simulation YAML")
    ap.add_argument("--out", default="", help="output path (.md / .docx)")
    ap.add_argument("--format", choices=["md", "docx"], default="",
                    help="output format (inferred from --out extension)")
    ap.add_argument("--no-timestamp", action="store_true",
                    help="omit the generation time (deterministic output)")
    ap.add_argument("--language", "--lang", dest="language",
                    choices=["zh", "en"], default=None,
                    help="report language (default: report.language from YAML, else zh)")
    ap.add_argument("--no-evidence", action="store_true",
                    help="do not auto-assemble verified knowledge-base evidence citations")
    ap.add_argument("--kb-dir", default=None,
                    help="optional read-only knowledge base directory (catalog.yaml + evidence/)")
    args = ap.parse_args(argv)
    cfg = load_sim(args.config)
    written = write_report(cfg, args.out or None,
                           no_timestamp=args.no_timestamp,
                           fmt=args.format or None,
                           language=args.language,
                           include_evidence=not bool(args.no_evidence),
                           kb_dir=args.kb_dir or None)
    print(f"wrote: {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
