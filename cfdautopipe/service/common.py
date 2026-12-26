"""Moved verbatim from the service monolith."""
from __future__ import annotations

import csv  # noqa: F401
import json
import logging
import os  # noqa: F401
import re
import sys  # noqa: F401
from pathlib import Path  # noqa: F401
from typing import Any, Dict, List, Optional, Sequence  # noqa: F401

from cfdautopipe.config import SimulationConfig  # noqa: F401

logger = logging.getLogger("cfdautopipe.service")


logger = logging.getLogger("cfdautopipe.service")




_RUN_LOG_HANDLERS: Dict[str, Any] = {}
#: 账1 - a shared log path may have >1 holder; only the LAST close detaches.
_RUN_LOG_REFS: Dict[str, int] = {}
#: 账2 - when the file handler cannot attach, the reason is kept (visible state).
_RUN_LOG_ATTACH_FAILED: Dict[str, str] = {}


def _ensure_stderr_handler() -> None:
    """账2: if the file handler cannot attach, logs still reach stderr."""
    root = logging.getLogger()
    for h in root.handlers:
        # a stderr StreamHandler (FileHandler carries baseFilename)
        if isinstance(h, logging.StreamHandler) and not hasattr(h, "baseFilename"):
            return
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    sh.setLevel(logging.INFO)
    root.addHandler(sh)


def ensure_run_logfile(out_dir: Any, name: str) -> Optional[str]:
    """Attach a stdlib FileHandler ``<out_dir>/<name>.log`` to the root logger.

    GUI / MCP / batch previously had no disk log (logging was only configured
    in cli.py), so the 57 ``logger.info`` diagnostics were lost. This is the
    minimal "日志可达" fix (P0-5): a plain FileHandler + the existing logger
    discipline - no new logging framework. Idempotent per path AND refcounted
    (账1): a second holder of the same path does NOT get a second handler, and
    the first ``close`` does not yank it from under the second.
    """
    key = ""
    try:
        out = Path(str(out_dir))
        out.mkdir(parents=True, exist_ok=True)
        path = str((out / f"{name}.log").resolve())
        key = path
        if path in _RUN_LOG_HANDLERS:
            _RUN_LOG_REFS[path] = _RUN_LOG_REFS.get(path, 1) + 1
            return path
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        fh.setLevel(logging.INFO)
        root = logging.getLogger()
        root.addHandler(fh)
        if root.level > logging.INFO or root.level == logging.NOTSET:
            root.setLevel(logging.INFO)
        _RUN_LOG_HANDLERS[path] = fh
        _RUN_LOG_REFS[path] = 1
        return path
    except Exception as exc:  # noqa: BLE001
        # 账2: attach failed -> do not lose logs, record the failed state.
        _RUN_LOG_ATTACH_FAILED[key or str(name)] = str(exc)
        _ensure_stderr_handler()
        return None


def close_run_logfile(path: Any) -> None:
    """Refcounted flush+close+detach (账1: only the last holder closes)."""
    try:
        key = str(Path(str(path)).resolve())
        if key not in _RUN_LOG_HANDLERS:
            return
        refs = _RUN_LOG_REFS.get(key, 1) - 1
        if refs > 0:
            _RUN_LOG_REFS[key] = refs
            return
        _RUN_LOG_REFS.pop(key, None)
        fh = _RUN_LOG_HANDLERS.pop(key, None)
        if fh is not None:
            try:
                fh.flush()
            except Exception:  # noqa: BLE001
                pass
            logging.getLogger().removeHandler(fh)
            fh.close()
    except Exception:  # noqa: BLE001
        pass


#: P1-3 event stream - a JSONL sibling of the run logfile (same dir / same
#: lifecycle; NOT a second accounting system). Audit-only: batch resume keeps
#: reading <case>.completed.json as the single completion source (frozen).
RUN_EVENTS_SUFFIX = ".events.jsonl"


def run_events_path(out_dir: Any, name: str) -> str:
    out = Path(str(out_dir))
    out.mkdir(parents=True, exist_ok=True)
    return str((out / f"{name}{RUN_EVENTS_SUFFIX}").resolve())


def append_run_event(out_dir: Any, name: str, event: Dict[str, Any]) -> Optional[str]:
    """Append one JSON line to ``<out_dir>/<name>.events.jsonl`` (best-effort).

    Same directory + lifecycle as the logfile; never breaks the run. Records
    ``run_id`` and per-step ``tool/args/result`` so a run can be reconstructed.
    """
    try:
        path = run_events_path(out_dir, name)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        return path
    except Exception:  # noqa: BLE001
        return None


def sanitize_case_name(name: Any) -> str:
    """Directory-safe case name - the SINGLE source for batch directory naming.

    Same rule that ``service.mesh.run_batch`` uses
    (``[^0-9A-Za-z_-]+`` -> ``_``); nothing may re-implement it.
    """
    return re.sub(r"[^0-9A-Za-z_\-]+", "_", str(name or ""))


def _num(value: Any, default: float) -> float:
    """Return ``default`` **only** when ``value is None``.

    Explicit values - including ``0`` - are preserved. Illegal values are left
    for :mod:`cfdautopipe.validation` to reject, so this helper never silently
    substitutes a value the user actually typed.
    """
    return default if value is None else value


def to_config_dict(cfg: SimulationConfig) -> Dict[str, Any]:
    """Reconstruct the plain (YAML-shaped) dict from a typed config."""
    return {
        "name": cfg.name,

        "dimension": cfg.dimension,
        "solver": cfg.solver,
        "mesh_mode": cfg.mesh_mode,
        "geometry": {
            "file": cfg.geometry.file,
            "units": cfg.geometry.units,
            "reference_length": cfg.geometry.reference_length,
            "domain_type": cfg.geometry.domain_type,
            # 投影完整性: 写入端(plan_to_patch/_llm_fix)会合并 geometry.parametric
            # 并宣称"never dropped silently"; 不投影=活跃承诺违背 (review R1-R4)
            "parametric": cfg.geometry.parametric,
        },
        "mesh": {
            "method": cfg.mesh.method,
            "engine": cfg.mesh.engine,
            "target_size": cfg.mesh.target_size,
            "level": cfg.mesh.level,
            "domain_size": cfg.mesh.domain_size,
            "stage_timeout_sec": cfg.mesh.stage_timeout_sec,
            "growth_rate": cfg.mesh.growth_rate,
            "inflation_layers": cfg.mesh.inflation_layers,
            "refinements": cfg.mesh.refinements,
            # 投影完整性: 值保留可往返, 但本版本无消费者 (持久化≠消费)。
            # 状态行: 写入端存在 / 消费者为空(legacy) / 见 config_warnings 告警。
            "refinement": cfg.mesh.refinement,
            "bl_walls": cfg.mesh.bl_walls,
            "bl_first_height": cfg.mesh.bl_first_height,
            "bl_target_y_plus": cfg.mesh.bl_target_y_plus,
            "bl_growth": cfg.mesh.bl_growth,
            "body_name_expr": cfg.mesh.body_name_expr,
            # 投影完整性: 缺这一项 = clone/sweep 写盘重读时静默丢字段回落默认
            # (与 solve.urf 同一族缺陷)。叶名与视图声明一致。
            "quality_targets": {
                "min_orthogonality": cfg.mesh.quality_targets.min_orthogonality,
                "max_skewness": cfg.mesh.quality_targets.max_skewness,
            },
        },
        "fluid": {
            "model": cfg.fluid.model,
            "viscosity_model": cfg.fluid.viscosity_model,
            "time": cfg.fluid.time,
            "density": cfg.fluid.density,
            "viscosity": cfg.fluid.viscosity,
            "temperature": cfg.fluid.temperature,
            "radiation": cfg.fluid.radiation,
            "radiation_model": cfg.fluid.radiation_model,
            "energy": cfg.fluid.energy,
            "multiphase": cfg.fluid.multiphase,
            "thermal_conductivity": cfg.fluid.thermal_conductivity,
            "specific_heat": cfg.fluid.specific_heat,
            "acoustics_fwh": cfg.fluid.acoustics_fwh,
            "fwh_receivers": cfg.fluid.fwh_receivers,
            "operating_pressure": cfg.fluid.operating_pressure,
            "gravity_enabled": cfg.fluid.gravity_enabled,
            "gravity": list(cfg.fluid.gravity),
            "custom": cfg.fluid.custom,
        },
        # physics 段是 ADDRESS ONLY（见 PhysicsConfig）：投影它同样是完整性问题——
        # 不投影则 YAML 里写的 mach/aoa_deg 在 clone/sweep 后消失。
        "physics": {
            "user_intent": cfg.physics.user_intent,
            "reynolds": cfg.physics.reynolds,
            "compressible": cfg.physics.compressible,
            "turbulence": {
                "near_wall_treatment": cfg.physics.turbulence.near_wall_treatment,
            },
            "material": {"name": cfg.physics.material.name},
            "mach": cfg.physics.mach,
            "aoa_deg": cfg.physics.aoa_deg,
        },
        "boundary": {"boundaries": cfg.boundary.boundaries,
                     "use_case_bcs": cfg.boundary.use_case_bcs,
                     "missing_boundary_policy": cfg.boundary.missing_boundary_policy,
                     "missing_boundary_names": list(cfg.boundary.missing_boundary_names)},
        "solve": {
            "max_iterations": cfg.solve.max_iterations,
            "transient_time_step": cfg.solve.transient_time_step,
            "autosave_every": cfg.solve.autosave_every,
            "monitors": cfg.solve.monitors,
            "convergence": cfg.solve.convergence,
            "parallel": cfg.solve.parallel,
            "p_v_coupling": cfg.solve.p_v_coupling,
            "initialize": cfg.solve.initialize,
            "restart_file": cfg.solve.restart_file,
            # 投影完整性: runtime 直读原对象 (solver/planner getattr), 经序列化
            # 会丢 → clone/sweep 时 stall 被静默重置为默认 (review 勘误)
            "stall_timeout_sec": cfg.solve.stall_timeout_sec,
            # 高级原生设置：投影像一字段，否则 clone/sweep 会丢掉它
            "pyfluent_overrides": dict(cfg.solve.pyfluent_overrides or {}),
            "custom_tui": list(cfg.solve.custom_tui or []),
            # 预留接口 (pen 6a): 投影以便序列化往返不丢值。不在本 dict 里的字段
            # 会在 clone/sweep 时被静默丢弃——与上面 stall_timeout_sec 记载的
            # 同一缺陷。投影不等于施加：尚无消费者读取它。
            "urf": {
                "pressure": cfg.solve.urf.pressure,
                "momentum": cfg.solve.urf.momentum,
            },
        },
        "results": {
            "fields": cfg.results.fields,
            "export_formats": cfg.results.export_formats,
            "forces": cfg.results.forces,
            "moments": cfg.results.moments,
            "moment_center": cfg.results.moment_center,
            "contours": cfg.results.contours,
            "reference": cfg.results.reference,
            "save_format": cfg.results.save_format,
            "pressure_plane": cfg.results.pressure_plane,
            "force_zone_ids": cfg.results.force_zone_ids,
            "watch": cfg.results.watch,
            "field_slices": cfg.results.field_slices,
        },
        "report": {"auto": cfg.report.auto, "format": cfg.report.format,
                   "language": cfg.report.language},
        "output_dir": cfg.output_dir,
        "case_file": cfg.case_file,
    }


# ---------------------------------------------------------------------------
# Step 1: environment
# ---------------------------------------------------------------------------
