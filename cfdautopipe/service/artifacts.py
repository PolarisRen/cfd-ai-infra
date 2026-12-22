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
from cfdautopipe.service.solve import *  # noqa: F401,F403
from cfdautopipe.service.solve import _force_udf_c  # noqa: F401


def mesh_summary_text(cfg: SimulationConfig, lang: str = "zh",
                      plan: Optional[Dict[str, Any]] = None,
                      dims: Optional[Sequence[float]] = None) -> str:
    """Human summary of the requested mesh, with a **geometric** cell estimate.

    The estimate uses the real geometry ``dims`` (bbox extents) when available:
    ``cells ~= volume / global_max_size**3``. ``plan`` (a
    ``mesh_advisor.recommend_sizing`` sizing_plan) supplies the global MaxSize
    and body size when present; otherwise the explicit ``target_size`` is used.
    Without ``dims`` the count is reported as unknown (never a fabricated
    constant - the old ``elements_target`` default was always 500k).
    """
    mesh = cfg.mesh
    plan = plan or {}
    dom = plan.get("domain") or {}
    bod = plan.get("body") or {}
    bl = plan.get("boundary_layer") or {}
    try:
        explicit = float(mesh.target_size) if mesh.target_size else None
    except (TypeError, ValueError):
        explicit = None
    domain_max = dom.get("max_size")
    body_size = bod.get("size")
    eff_body = explicit if explicit else body_size
    global_max = domain_max or eff_body or explicit

    estimate = "—"
    est_note = ("；单元数需几何（先预览或在决策链中导入）" if lang == "zh"
                else "; cell count needs geometry (preview or chain import)")
    if dims and len(dims) >= 3 and global_max and global_max > 0:
        try:
            vol = float(dims[0]) * float(dims[1]) * float(dims[2])
            if vol > 0:
                n = int(vol / (float(global_max) ** 3))
                estimate = f"{n:,}"
                est_note = ("（按全域最大尺寸的粗估，未计体局部加密）" if lang == "zh"
                            else " (rough, global MaxSize only; body refinement excluded)")
        except (TypeError, ValueError):
            pass
    shown = f"{explicit:g}" if explicit else ("—" if lang == "zh" else "—")
    body_shown = f"{eff_body:g}" if eff_body else ("—" if lang == "zh" else "—")
    dom_shown = f"{domain_max:g}" if domain_max else ("auto" if lang == "zh" else "auto")
    layers = int(bl.get("layers") or mesh.inflation_layers or 0)
    nref = len(mesh.refinements or [])
    unit = (cfg.geometry.units or "mm").lower()
    note = ""
    if mesh.target_size and unit != "m":
        note = ("；注意：尺寸单位是 "
                f"{unit}，Fluent Meshing 默认 SI，请在引擎把几何单位设为 {unit} 或做换算"
                if lang == "zh" else
                f"; note: size unit is {unit}; Fluent Meshing expects SI - set geometry "
                f"units to {unit} or convert")
    # Input-contract honesty note (§16.1p ④): names are not solver semantics.
    naming_note = (
        "；命名：边界名（inlet/outlet/wall）取自网格生成阶段的带名 zone，"
        "未命名边界仅列出交还、不臆造；命名责任在网格生成阶段"
        if lang == "zh" else
        "; naming: boundary names (inlet/outlet/wall) come from named zones "
        "produced at the meshing stage; unnamed boundaries are listed only and "
        "never invented - naming is the meshing stage's job")
    if lang == "zh":
        return (
            f"网格引擎：{mesh.engine}；方法：{mesh.method}；档位 level：{mesh.level}；"
            f"显式 target_size：{shown}；生效 body：{body_shown}；全域 MaxSize：{dom_shown}；"
            f"边界层：{layers} 层；区域加密 {nref} 处；预估单元数约 {estimate}{est_note}{note}"
            f"{naming_note}"
        )
    return (
        f"engine: {mesh.engine}; method: {mesh.method}; level: {mesh.level}; "
        f"explicit target_size: {shown}; effective body: {body_shown}; "
        f"global MaxSize: {dom_shown}; inflation layers: {layers}; "
        f"sizing regions: {nref}; estimated cells ~{estimate}{est_note}{note}"
        f"{naming_note}"
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------




def validate_config(cfg: SimulationConfig,
                    known_zones: Optional[List[str]] = None,
                    known_reports: Optional[List[str]] = None,
                    known_zone_types: Optional[Dict[str, str]] = None,
                    ) -> Dict[str, Any]:
    """Run the deep validator; return summary for the GUI.

    ``known_zones`` (real face names) enables the boundary/force name check;
    ``known_reports`` (case report definitions) enables the A4 monitor check;
    ``known_zone_types`` (zone -> real type) enables the silent-retype gate;
    omit any for the offline path (the skipped check stays visible in ``text``).
    """
    from cfdautopipe.validation import validate_config as _run, validation_report_text

    result = _run(cfg, known_zones=known_zones, known_reports=known_reports,
                  known_zone_types=known_zone_types)
    return {
        "ok": result.ok,
        "text": validation_report_text(result),
        "errors": [i.message for i in result.errors],
        "sections": [i.section for i in result.errors],
        "warnings": [i.message for i in result.warnings],
    }


# ---------------------------------------------------------------------------
# Artifact generation (offline, always available)
# ---------------------------------------------------------------------------




def _checklist_lines(cfg: SimulationConfig, lang: str) -> List[str]:
    if lang == "zh":
        lines = [
            "ANSYS 手动操作清单（由 CFDAutoPipe 按当前配置生成）",
            "=" * 40,
            "1. 环境：确认已安装 ANSYS（版本由环境决定；建议 2025R1）。",
        ]
    else:
        lines = [
            "ANSYS manual checklist (generated from the current configuration)",
            "=" * 40,
            "1. Environment: ANSYS installed (version is environment-determined; 2025R1 recommended).",
        ]
    if cfg.solve.p_v_coupling:
        if lang == "zh":
            lines.append(
                f"注意：本案例求解使用 {cfg.solve.p_v_coupling} 压力-速度耦合（省内存）。"
                "基于本案例继续计算时，请按物理特性选择耦合格式（coupled 通常收敛更快）。")
        else:
            lines.append(
                f"Note: this case solves with {cfg.solve.p_v_coupling} pressure-velocity "
                "coupling (lower memory). For follow-up runs choose the scheme per "
                "physics (coupled often converges faster).")
    geo = cfg.geometry
    units = geo.units
    if geo.file:
        if lang == "zh":
            lines += [
                f"2. 几何：在 Workbench 的 Geometry 中导入模型：{geo.file}",
                f"   确认单位与模型一致（{units}），并将入口/出口/壁面建为命名选择。",
            ]
        else:
            lines += [
                f"2. Geometry: import the model in Workbench: {geo.file}",
                f"   Keep units consistent ({units}); name the inlet/outlet/walls zones.",
            ]
    else:
        if cfg.case_file:
            lines.append(("2. 几何：未提供 CAD，将直接使用已有网格/案例："
                          f"{cfg.case_file}" if lang == "zh" else
                          f"2. Geometry: none given; will solve existing case: {cfg.case_file}"))
        else:
            lines.append(("2. 几何：未提供 CAD，请使用已有网格或先补几何。" if lang == "zh"
                          else "2. Geometry: none given; use an existing mesh or add CAD first."))
    if lang == "zh":
        lines += [
            f"3. 网格（引擎 {cfg.mesh.engine}，方法 {cfg.mesh.method}）：目标尺寸 "
            f"{cfg.mesh.target_size or '默认'}，增长率 {cfg.mesh.growth_rate}，"
            f"边界层 {cfg.mesh.inflation_layers} 层",
        ]
        for r in cfg.mesh.refinements or []:
            lines.append(f"      区域加密 - {r.get('region')}: "
                         f"size={r.get('target_size', '默认')} "
                         f"growth={r.get('growth_rate', '默认')}")
        lines += [
            f"4. Fluent 数据模型：维度 {cfg.dimension}，solver {cfg.fluid.model}，"
            f"viscous {cfg.fluid.viscosity_model}，time {cfg.fluid.time}，温度 {cfg.fluid.temperature} K。",
            f"5. 边界条件（名称须与命名选择一致）：",
        ]
    else:
        lines += [
            f"3. Mesh (engine {cfg.mesh.engine}, method {cfg.mesh.method}): target size "
            f"{cfg.mesh.target_size or 'default'}, growth {cfg.mesh.growth_rate}, "
            f"layers {cfg.mesh.inflation_layers}",
        ]
        for r in cfg.mesh.refinements or []:
            lines.append(f"      region sizing - {r.get('region')}: "
                         f"size={r.get('target_size', 'default')} "
                         f"growth={r.get('growth_rate', 'default')}")
        lines += [
            f"4. Fluent data model: dimension {cfg.dimension}, solver {cfg.fluid.model}, "
            f"viscous {cfg.fluid.viscosity_model}, time {cfg.fluid.time}, temperature {cfg.fluid.temperature} K.",
            "5. Boundary conditions (zone names must match named selections):",
        ]
    for name, spec in (cfg.boundary.boundaries or {}).items():
        params = ", ".join(f"{k}={v}" for k, v in spec.items() if k != "type")
        lines.append(f"      - {name}: {spec.get('type', '?')}  {params}")
    if lang == "zh":
        lines += [
            f"6. 求解：迭代 {cfg.solve.max_iterations} 次，并行 {cfg.solve.parallel or '自动'}；初始化后运行。",
            f"7. 结果：导出 {', '.join(cfg.results.fields)}（格式 {', '.join(cfg.results.export_formats)}）。",
            f"8. 产物目录：{cfg.output_dir}",
        ]
    else:
        lines += [
            f"6. Solve: {cfg.solve.max_iterations} iterations, parallel {cfg.solve.parallel or 'auto'}.",
            f"7. Results: {', '.join(cfg.results.fields)} "
            f"({', '.join(cfg.results.export_formats)}).",
            f"8. Output: {cfg.output_dir}",
        ]
    return lines




def checklist_text(cfg: SimulationConfig, lang: str = "zh") -> str:
    """Render a step-by-step manual checklist for ANSYS."""
    return "\n".join(_checklist_lines(cfg, lang)) + "\n"




def yaml_with_header(cfg_dict: Dict[str, Any],
                     header: Optional[list] = None) -> str:
    """Serialise ``cfg_dict`` to YAML, prefixed by ``#`` comment lines.

    One shared header writer (F2 explicit save + F6-a scheme persist): the
    header carries "incomplete"/"not-in-form" notes so that state travels with
    the file instead of living only in the log.
    """
    import yaml

    body = yaml.safe_dump(cfg_dict, allow_unicode=True, sort_keys=False,
                          default_flow_style=False)
    if header:
        return "\n".join(f"# {ln}" for ln in header) + "\n" + body
    return body


def generate_artifacts(cfg: SimulationConfig, out_dir: Optional[str] = None,
                       lang: str = "zh", header: Optional[list] = None,
                       product_only: bool = False,
                       known_zone_types: Optional[Dict[str, str]] = None,
                       ) -> Dict[str, str]:
    """Write YAML + solver journal + manual checklist into the output dir.

    ``header`` (optional) adds ``#`` comment lines at the top of the YAML (see
    :func:`yaml_with_header`). ``product_only`` (§17) makes the write a
    mesh-product writeback: if an existing ``<name>.yaml`` at the target already
    exists, any physics/solver semantic change is refused (fail-closed).
    Returns a mapping of kind -> absolute path.
    """
    from cfdautopipe.drivers.fluent import build_journal
    from cfdautopipe.errors import ConfigError
    from cfdautopipe.paths import guard_output_dir
    from cfdautopipe.writeback import guard_product_writeback

    out = Path(out_dir or cfg.output_dir)
    _blocked = guard_output_dir(out)
    if _blocked:
        raise ConfigError(_blocked)
    out.mkdir(parents=True, exist_ok=True)

    cfg_dict = to_config_dict(cfg)
    yaml_path = out / f"{cfg.name}.yaml"
    if product_only and yaml_path.is_file():
        import yaml as _yaml

        try:
            old = _yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            old = {}
        _msg = guard_product_writeback(old if isinstance(old, dict) else {},
                                       cfg_dict)
        if _msg:
            raise ConfigError(_msg)
    yaml_path.write_text(yaml_with_header(cfg_dict, header), encoding="utf-8")

    jou_path = out / f"{cfg.name}.jou"
    jou_path.write_text(build_journal(cfg, known_zone_types=known_zone_types),
                        encoding="utf-8")

    cl_path = out / f"{cfg.name}_checklist.txt"
    cl_path.write_text(checklist_text(cfg, lang), encoding="utf-8")

    artifacts = {
        "yaml": str(yaml_path),
        "journal": str(jou_path),
        "checklist": str(cl_path),
    }

    # post-processing spec + optional power UDF
    post = out / f"{cfg.name}_postprocess.txt"
    post.write_text(_postprocess_text(cfg, lang), encoding="utf-8")
    artifacts["postprocess"] = str(post)
    if cfg.results.forces:
        fudf = out / f"{cfg.name}_forces_udf.c"
        fudf.write_text(_force_udf_c(cfg), encoding="utf-8")
        artifacts["force_udf"] = str(fudf)

    # environment snapshot for reproducibility/traceability
    try:
        from cfdautopipe import snapshot

        snap = snapshot.ensure(str(out))
        if snap:
            artifacts["env_snapshot"] = snap
    except Exception as exc:  # noqa: BLE001
        logger.info("env snapshot skipped: %s", exc)

    return artifacts




def _postprocess_text(cfg: SimulationConfig, lang: str = "zh") -> str:
    r = cfg.results
    if lang == "zh":
        lines = [f"后处理规格：{cfg.name}", "=" * 36]
        if r.forces:
            lines.append(f"受力报告面：{', '.join(r.forces)}  (Fx/Fy/Fz 与系数)")
        if r.moments:
            lines.append(f"力矩报告面：{', '.join(r.moments)}")
            lines.append("力矩中心 (x,y,z)：" + ", ".join(f"{c:g}" for c in r.moment_center))
        cont = r.contours or {}
        if cont.get("enabled"):
            lines.append("云图导出：" + ", ".join(cont.get("fields", [])))
            lines.append("云图位置/面：" + ", ".join(cont.get("surfaces", [])))
        else:
            lines.append("云图导出：未启用")
    else:
        lines = [f"Post-processing spec: {cfg.name}", "=" * 36]
        if r.forces:
            lines.append(f"Force report surfaces: {', '.join(r.forces)} (Fx/Fy/Fz & coeffs)")
        if r.moments:
            lines.append(f"Moment report surfaces: {', '.join(r.moments)}")
            lines.append("Moment center (x,y,z): " + ", ".join(f"{c:g}" for c in r.moment_center))
        cont = r.contours or {}
        if cont.get("enabled"):
            lines.append("Contour export: " + ", ".join(cont.get("fields", [])))
            lines.append("Contour surfaces: " + ", ".join(cont.get("surfaces", [])))
        else:
            lines.append("Contour export: disabled")
    return "\n".join(lines) + "\n"




_POWER_UDF_ROTATION = """\
/* CFDAutoPipe power UDF (rotation): P = torque x angular velocity.
   Compile in Fluent: Define -> User-Defined -> Functions -> Compiled,
   then hook the report/execute. Adjust OMEGA_RPM per case.
*/
#include "udf.h"
#define OMEGA_RPM %(rpm)g        /* rotational speed, rpm                */
#define OMEGA    (OMEGA_RPM * 2.0 * M_PI / 60.0)  /* rad/s              */

DEFINE_EXECUTE_ON_LOADING(power_rot_once, libname)
{
    Message("Rotation power UDF loaded (omega=%%g rad/s). "
            "Get torque in Fluent reports and multiply by OMEGA.\\n",
            OMEGA);
}
"""



_POWER_UDF_LINEAR = """\
/* CFDAutoPipe power UDF (translation): P = drag force x flow speed.
   Compute the force on the report surface in Fluent and multiply by V.
*/
#include "udf.h"
#define V_MPS %(vel)g           /* freestream / body speed, m/s          */

DEFINE_EXECUTE_ON_LOADING(power_lin_once, libname)
{
    Message("Linear power UDF loaded (V=%%g m/s). "
            "Get drag force on the surface in Fluent reports and "
            "multiply by V.\\n", V_MPS);
}
"""




def _assign_case_dir(clone: SimulationConfig, base_out: Any,
                     seen: Optional[set]) -> SimulationConfig:
    """Give a batch case its own output dir ``<base_out>/<sanitized name>``.

    Name is sanitized with the SHARED ``sanitize_case_name`` (single source).
    A collision (two cases mapping to one dir) is a hard error - auto suffixing
    would hide "different parameters, indistinguishable name", which is exactly
    the untraceability this gate exists to prevent.
    """
    name = sanitize_case_name(clone.name) or "case"
    d = str(Path(str(base_out)) / name)
    if seen is not None:
        if d in seen:
            raise ValueError(f"sanitized case name collision: {d}")
        seen.add(d)
    clone.output_dir = d
    return clone


def make_sweep_cases(
    cfg: SimulationConfig,
    boundary_name: str,
    kind: str,
    values: Sequence[float],
    seen: Optional[set] = None,
) -> List[SimulationConfig]:
    """Clone a config into one case per swept value.

    kind:
      ``magnitude`` - override velocity-inlet magnitude
      ``angle``     - angle of attack: rotate the inlet direction in the XY
                      plane (2D airfoil convention: 0 deg = +X flow)
    """
    import math

    out: List[SimulationConfig] = []
    for raw in values:
        val = float(raw)
        clone = SimulationConfig.from_dict(to_config_dict(cfg))
        spec = clone.boundary.boundaries.get(boundary_name)
        if spec is None:
            spec = clone.boundary.boundaries.setdefault(
                boundary_name, {"type": "velocity-inlet"})
        spec.pop("angle", None)
        if kind == "magnitude":
            spec["magnitude"] = val
            spec.pop("direction", None)
            suffix = f"v{val:g}"
        elif kind == "angle":
            a = math.radians(val)
            spec["direction"] = [round(math.cos(a), 6),
                                 round(math.sin(a), 6), 0.0]
            suffix = f"a{val:g}"
        else:
            continue
        clone.name = f"{cfg.name}_{suffix}"
        _assign_case_dir(clone, cfg.output_dir, seen)
        out.append(clone)
    return out




def make_sweep_matrix(
    cfg: SimulationConfig,
    specs: Sequence[Dict[str, Any]],
) -> List[SimulationConfig]:
    """Cross-product sweep over several parameters.

    ``specs`` = list of dicts with ``boundary`` / ``kind`` / ``values``.
    Case names nest, e.g. ``name_v5_a8``.
    """
    cases: List[SimulationConfig] = [cfg]
    seen: set = set()
    for spec in specs:
        boundary = spec["boundary"]
        kind = spec["kind"]
        values = spec["values"]
        expanded: List[SimulationConfig] = []
        for case in cases:
            expanded.extend(make_sweep_cases(case, boundary, kind, values,
                                             seen=seen))
        cases = expanded
    return cases


# ---------------------------------------------------------------------------
# Workbench-style parameters (generic dotted-path variables)
# ---------------------------------------------------------------------------




def parameter_paths(cfg: SimulationConfig, prefix: str = "") -> List[str]:
    """List numeric/scalar leaf paths usable as batch variables."""
    data = to_config_dict(cfg)

    def walk(node, base):
        out = []
        if isinstance(node, dict):
            for k, v in node.items():
                out += walk(v, f"{base}.{k}" if base else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                out += walk(v, f"{base}[{i}]")
        else:
            if isinstance(node, (int, float)) and not isinstance(node, bool):
                out.append(base)
        return out

    return sorted(walk(data, ""))






def _deep_set(node, path: str, value) -> None:
    import re

    parts = re.split(r"[.\[]", path)
    cur = node
    for part in parts[:-1]:
        part = part.rstrip("]")
        if not part:
            continue
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    last = parts[-1].rstrip("]")
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value




def apply_parameter(cfg: SimulationConfig, path: str, value,
                    seen: Optional[set] = None) -> SimulationConfig:
    """Return a clone with the dotted-path parameter overridden."""
    data = to_config_dict(cfg)
    _deep_set(data, path, value)
    clone = SimulationConfig.from_dict(data)
    clone.name = f"{cfg.name}_{_param_suffix(path, value)}"
    _assign_case_dir(clone, cfg.output_dir, seen)
    return clone




def parameter_matrix(cfg: SimulationConfig,
                     params: Sequence[Dict[str, Any]]) -> List[SimulationConfig]:
    """Cross-product over ``params`` = [{"path": ..., "values": [...]}]. """
    cases: List[SimulationConfig] = [cfg]
    seen: set = set()
    for spec in params:
        path = spec["path"]
        expanded = []
        for case in cases:
            for value in spec["values"]:
                expanded.append(apply_parameter(case, path, value, seen=seen))
        cases = expanded
    return cases




def _param_suffix(path: str, value) -> str:
    leaf = path.split(".")[-1].split("[")[0].replace(" ", "_")
    try:
        num = float(value)
        return f"{leaf}{num:g}"
    except (TypeError, ValueError):
        return f"{leaf}_{str(value).strip()[:12]}"




def save_workflow(cfg: SimulationConfig, path: str,
                  product_only: bool = False) -> str:
    """Persist a runnable workflow (config snapshot) as JSON.

    ``product_only`` (§17) refuses a physics/solver semantic change against an
    existing snapshot at ``path`` (mesh-product writeback policy).
    """
    import json

    from cfdautopipe.errors import ConfigError
    from cfdautopipe.paths import guard_output_dir
    from cfdautopipe.writeback import guard_product_writeback

    out = Path(path)
    _blocked = guard_output_dir(out)
    if _blocked:
        raise ConfigError(_blocked)
    _new = to_config_dict(cfg)
    if product_only and out.is_file():
        try:
            _old = json.loads(out.read_text(encoding="utf-8")).get("config", {})
        except Exception:  # noqa: BLE001
            _old = {}
        _msg = guard_product_writeback(_old if isinstance(_old, dict) else {},
                                       _new)
        if _msg:
            raise ConfigError(_msg)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": "1",
        "name": cfg.name,
        "config": _new,
        "note": "CFDAutoPipe workflow snapshot: replay with run_workflow().",
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return str(out)




def run_workflow(path: str) -> Dict[str, Any]:
    """Replay a saved workflow: regenerate artifacts and execute the case."""
    import json

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    cfg = SimulationConfig.from_dict(payload["config"])
    generate_artifacts(cfg, out_dir=cfg.output_dir, lang="zh")
    return execute(cfg)




def plan_outputs_text(cfg: SimulationConfig, lang: str = "zh") -> str:
    """What ``run`` / ``generate`` will produce (shown on the last step)."""
    lines = [checklist_text(cfg, lang)]
    lines.append("")
    if lang == "zh":
        lines.append("将生成的产物：")
    else:
        lines.append("Artifacts that will be produced:")
    lines.append(f"  - {cfg.name}.yaml          配置")
    lines.append(f"  - {cfg.name}.jou          Fluent 求解脚本")
    lines.append(f"  - {cfg.name}_checklist.txt   手动操作清单")
    lines.append(f"  - {cfg.name}_postprocess.txt 后处理规格（受力/力矩/云图）")
    lines.append(f"  - {cfg.name}.msh/.msh.h5  网格（网格阶段产出）")
    lines.append(f"  - {cfg.name}.cas/.cas.h5  案例/求解结果（需真实 ANSYS 驱动）")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Execution (optional; requires Ansys drivers + license)
# ---------------------------------------------------------------------------


#: case/mesh file suffixes, most complete first (meshing may write HDF5).


def generate_report(cfg: SimulationConfig, path: Optional[str] = None,
                    lang: Optional[str] = None, fmt: str = "md") -> Dict[str, Any]:
    """Generate the consolidated report (``fmt``: ``md`` or ``docx``)."""
    from cfdautopipe.report import write_report

    try:
        p = write_report(cfg, path, lang, fmt=fmt)
        return {"success": True, "file": p, "message": f"report written: {p}"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "file": "", "message": f"report failed: {exc}"}
