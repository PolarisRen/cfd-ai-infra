'''求解前配置与几何校验（独立重写版）。

本模块在 ANSYS 启动之前对 ``SimulationConfig`` 做只读检查，覆盖名称、输出目录、
几何输入、网格参数、流体模型、边界条件、求解控制与结果提取。检查器由一组
无状态的生成器函数组成：每个函数只负责一个小节并逐条产出
:class:`ValidationIssue`，:class:`ConfigValidator` 负责按固定顺序收集结果。
所有规则都不修改配置，也不接触求解器或外部进程。

外部接口：

* :class:`IssueSeverity`：error / warning / info 三档严重级别；
* :class:`ValidationIssue`：单条检查结果（含稳定编码、小节与可选建议）；
* :class:`ValidationResult`：检查结果聚合，区分 errors / warnings / infos；
* :class:`ConfigValidator`：可按小节单独调用、也可用 :meth:`run_all` 一次执行；
* :func:`validate_config`：便捷入口，返回 :class:`ValidationResult`；
* :func:`validation_report_text`：把结果渲染为纯文本报告。
'''

import logging as _logging
import re as _regex
from builtins import property as _property
from contextlib import suppress as _suppress
from dataclasses import dataclass as _dataclass
from dataclasses import field as _field
from enum import Enum as _Enum
from typing import Any, Dict, Iterable, List, Optional, Tuple

from cfdautopipe import config as _config

BoundaryConfig = _config.BoundaryConfig
FluidSetup = _config.FluidSetup
SimulationConfig = _config.SimulationConfig
enum_of = _config.enum_of

VALID_GEOMETRY_UNITS = _config.VALID_GEOMETRY_UNITS
VALID_MESH_ENGINES = _config.VALID_MESH_ENGINES
VALID_MESH_METHODS = _config.VALID_MESH_METHODS
VALID_MULTIPHASE_MODELS = _config.VALID_MULTIPHASE_MODELS
VALID_RADIATION_MODELS = _config.VALID_RADIATION_MODELS
VALID_SOLVER_MODELS = _config.VALID_SOLVER_MODELS
VALID_SOLVERS = _config.VALID_SOLVERS
VALID_TIME_SETTINGS = _config.VALID_TIME_SETTINGS
VALID_VISCOSITY_MODELS = _config.VALID_VISCOSITY_MODELS

logger = _logging.getLogger("cfdautopipe.validation")

#: case 自带边界条件的声明文案；验证器与运行报告共用同一来源。
VALIDATION_MSG_USE_CASE_BCS = (
    "依赖 case 自带 BCs，未经校验")

#: 显式 boundaries 与 use_case_bcs 同时出现时的文案。
VALIDATION_MSG_DUAL_BC_DECL = (
    "use_case_bcs 与显式 boundaries 并存，以 boundaries 为准")


class IssueSeverity(str, _Enum):
    """单条检查结果的严重级别。"""

    ERROR, WARNING, INFO = (
        "error", "warning", "info")


@_dataclass
class ValidationIssue(object):
    """一条配置检查发现，含级别、编码、描述、小节与可选建议。"""

    severity: IssueSeverity = _field()
    code: str = _field()
    message: str = _field()
    section: str = _field(default="")
    hint: str = _field(default="")

    def __str__(
        self) -> str:
        level_text = self.severity.value.upper()
        rendered = f"[{level_text}] {self.message}"
        if bool(self.hint):
            rendered = f"{rendered} (建议: {self.hint})"
        return rendered


@_dataclass
class ValidationResult(object):
    """一次校验的发现列表及分类视图。"""

    issues: List[ValidationIssue] = _field(default_factory=list)

    def _select(self, severity: IssueSeverity) -> List[ValidationIssue]:
        return [item for item in self.issues if item.severity is severity]

    @_property
    def errors(
        self) -> List[ValidationIssue]:
        return self._select(IssueSeverity.ERROR)

    @_property
    def warnings(
        self) -> List[ValidationIssue]:
        return self._select(IssueSeverity.WARNING)

    @_property
    def infos(
        self) -> List[ValidationIssue]:
        return self._select(IssueSeverity.INFO)

    @_property
    def ok(
        self) -> bool:
        return len(self.errors) == 0

    def add(
        self, issue: ValidationIssue) -> None:
        self.issues.extend((issue,))

    def _append(self, severity: IssueSeverity, code: str, message: str, section: str, hint: str) -> None:
        self.add(ValidationIssue(severity, code, message, section, hint))

    def add_error(
        self, code: str, message: str, section: str = "", hint: str = "") -> None:
        self._append(IssueSeverity.ERROR, code, message, section, hint)

    def add_warning(
        self, code: str, message: str, section: str = "", hint: str = "") -> None:
        self._append(IssueSeverity.WARNING, code, message, section, hint)

    def add_info(
        self, code: str, message: str, section: str = "", hint: str = "") -> None:
        self._append(IssueSeverity.INFO, code, message, section, hint)

    def summary(
        self) -> str:
        parts = (
            f"errors={len(self.errors)}",
            f"warnings={len(self.warnings)}",
            f"infos={len(self.infos)}")
        return ", ".join(parts)


# 常见边界类型、结果场与导出格式（仅用于提示，不做强约束）。
KNOWN_BOUNDARY_TYPES = set(
    "velocity-inlet pressure-inlet mass-flow-inlet free-stream pressure-outlet "
    "outflow mass-flow-outlet wall symmetry periodic pressure-far-field "
    "pressure-farfield fan porous axis".split())

_INLET_TYPES = set(
    "velocity-inlet mass-flow-inlet pressure-inlet free-stream".split())

_OUTLET_TYPES = set(
    "pressure-outlet outflow mass-flow-outlet".split())

KNOWN_RESULT_FIELDS = set(
    "velocity pressure temperature density vorticity turbulent-kinetic-energy "
    "y-plus shear-stress".split())

_RESULT_FORMATS = set(
    "csv png json excel hdf5 vtk paraview".split())

_GEOMETRY_SUFFIXES = tuple(
    "." + item
    for item in "scdoc scdocx step stp scad x_t x_b iges igs stl obj brep prt sldprt msh cas".split())

_NAME_FORBIDDEN = _regex.compile(r'[\\/:*?"<>|]')


@_dataclass(frozen=True)
class _EnumRule:
    path: str
    level: IssueSeverity
    code: str = _field()
    label: str
    hint_word: str
    fold_case: bool = False


_ENUM_RULES: Tuple[_EnumRule, ...] = (
    _EnumRule(path="geometry.units", level=IssueSeverity.ERROR, code="geometry.bad_units", label="非法几何单位", hint_word="可选", fold_case=True),
    _EnumRule(path="mesh.method", level=IssueSeverity.ERROR, code="mesh.bad_method", label="非法网格方法", hint_word="可选"),
    _EnumRule(path="mesh.engine", level=IssueSeverity.ERROR, code="mesh.bad_engine", label="非法网格引擎", hint_word="可选"),
    _EnumRule(path="fluid.model", level=IssueSeverity.ERROR, code="fluid.bad_model", label="非法求解器模型", hint_word="可选"),
    _EnumRule(path="fluid.time", level=IssueSeverity.ERROR, code="fluid.bad_time", label="非法时间设置", hint_word="可选"),
    _EnumRule(path="fluid.viscosity_model", level=IssueSeverity.WARNING, code="fluid.unknown_viscosity", label="未识别的粘性模型", hint_word="常见"),
    _EnumRule(path="fluid.radiation_model", level=IssueSeverity.WARNING, code="fluid.bad_radiation_model", label="未识别的辐射模型", hint_word="可选"),
    _EnumRule(path="fluid.multiphase", level=IssueSeverity.WARNING, code="fluid.bad_multiphase", label="未识别的多相流模型", hint_word="可选"))

_ENUM_BY_PATH = {rule.path: rule for rule in _ENUM_RULES}


def _finding(
    level: IssueSeverity, code: str, text: str, section: str = "", hint: str = "") -> ValidationIssue:
    return ValidationIssue(severity=level, code=code, message=text, section=section, hint=hint)


def _err(code: str, text: str, section: str = "", hint: str = "") -> ValidationIssue:
    return _finding(IssueSeverity.ERROR, code, text, section, hint)


def _warn(code: str, text: str, section: str = "", hint: str = "") -> ValidationIssue:
    return _finding(IssueSeverity.WARNING, code, text, section, hint)


def _note(code: str, text: str, section: str = "", hint: str = "") -> ValidationIssue:
    return _finding(IssueSeverity.INFO, code, text, section, hint)


def _float_or_none(raw: Any) -> Optional[float]:
    with _suppress((ValueError, TypeError)):
        return float(raw)
    return None


def _enum_findings(cfg: SimulationConfig, rule: _EnumRule) -> Iterable[ValidationIssue]:
    section_name, _, field_name = rule.path.partition(".")
    holder = getattr(cfg, section_name)
    raw = getattr(holder, field_name)
    probe = str(raw).lower() if rule.fold_case else raw
    accepted = enum_of(rule.path)
    if probe in accepted:
        return None
    yield _finding(rule.level, rule.code, f"{rule.label}: {raw}", rule.path, f"{rule.hint_word}: {sorted(accepted)}")


def _iter_name(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    sim_name = cfg.name
    if not sim_name or not sim_name.strip():
        yield _err("name.empty", "仿真名称不能为空", "name", "请在 YAML 顶层提供 name")
        return None
    if len(sim_name) > 80:
        yield _warn("name.too_long", f"仿真名称过长（{len(sim_name)} 字符）", "name", "建议控制在 80 字符以内以避免路径过长")
    if _NAME_FORBIDDEN.search(sim_name):
        yield _warn("name.invalid_chars", "名称含文件系统非法字符", "name", "避免使用反斜杠、斜杠、冒号、星号、问号、引号、尖括号、竖线")


def _iter_solver(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    raw = str(getattr(cfg, "solver", "fluent") or "fluent").strip().lower()
    if raw not in VALID_SOLVERS:
        yield _err("solver.bad_value", f"非法求解器类型: {raw}", "solver",
                   f"可选: {sorted(VALID_SOLVERS)}")


def _iter_output(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    out_dir = cfg.output_dir
    if not out_dir or not str(out_dir).strip():
        yield _err("output.empty", "输出目录不能为空", "output_dir")


def _iter_geometry(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    geometry = cfg.geometry
    if not geometry.file:
        if not geometry.parametric and not cfg.case_file:
            yield _warn("geometry.empty", "未提供几何文件且无参数化定义", "geometry", "提供 geometry.file、geometry.parametric 或 case_file 之一")
        return None
    yield from _enum_findings(cfg, _ENUM_BY_PATH["geometry.units"])
    lowered = geometry.file.lower()
    if not lowered.endswith(_GEOMETRY_SUFFIXES):
        yield _warn("geometry.unknown_ext", f"几何文件扩展名不常见: {geometry.file}", "geometry.file", "确认该格式可被 ANSYS Geometry 组件识别")
    if lowered.endswith((".stl", ".obj")):
        mode = str(cfg.mesh_mode).lower()
        engine = str(cfg.mesh.engine).lower()
        if mode != "manual" and engine in ("auto", "fluent-meshing") and not cfg.case_file:
            suffix = geometry.file.rsplit(".", 1)[-1]
            yield _err("geometry.facet_not_meshable", f"面片格式 {suffix} 仅用于本地预览；水密网格工作流只接受 CAD（.scdoc/.step）。下一步：①在 SpaceClaim 另存为 STEP/SCDOC 后重试；或②在「工具→网格决策链」选择该 CAD 并 engine=ansys-meshing 走 Prime 路；或③在②步导入已有 .msh/.cas。", "geometry.file", "STL/OBJ 不能直接进入 Fluent Meshing 水密工作流")


def _iter_mesh(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    mesh = cfg.mesh
    yield from _enum_findings(cfg, _ENUM_BY_PATH["mesh.method"])
    yield from _enum_findings(cfg, _ENUM_BY_PATH["mesh.engine"])
    for index, refinement in enumerate(mesh.refinements or []):
        named = isinstance(refinement, dict) and bool(refinement.get("region"))
        if not named:
            yield _warn("mesh.region_unnamed", f"第 {index + 1} 条区域加密缺少 region 名称，已忽略", "mesh.refinements")
        if named:
            raw_size = refinement.get("target_size")
            if raw_size is not None:
                numeric_size = _float_or_none(raw_size)
                if numeric_size is None or numeric_size <= 0:
                    yield _err("mesh.region_size", f"区域 {refinement['region']} 的 target_size 必须为正数", "mesh.refinements")
    target_size = mesh.target_size
    if target_size is not None:
        if target_size <= 0:
            yield _err("mesh.size_nonpositive", f"目标单元尺寸必须为正: {target_size}", "mesh.target_size")
        elif target_size < 1e-6:
            yield _warn("mesh.size_tiny", f"目标单元尺寸过小（{target_size}），可能导致网格爆炸", "mesh.target_size", "核对几何单位，尺寸应与几何量纲一致")
    growth = mesh.growth_rate
    if growth <= 1.0:
        yield _err("mesh.growth_rate", f"网格增长因子必须大于 1: {growth}", "mesh.growth_rate", "常用 1.1 至 1.4")
    elif growth > 3.0:
        yield _warn("mesh.growth_rate_large", f"网格增长因子偏大: {growth}", "mesh.growth_rate", "过大的增长因子会显著降低网格质量")
    layers = mesh.inflation_layers
    if layers < 0:
        yield _err("mesh.inflation_negative", f"膨胀层数不能为负: {layers}", "mesh.inflation_layers")
    if target_size is not None and cfg.geometry.file:
        yield _note("mesh.units", f"网格尺寸 {target_size} 采用几何单位 {cfg.geometry.units}", "mesh", "确认 target_size 与几何单位一致")


def _iter_fluid(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    fluid = cfg.fluid
    for enum_path in ("fluid.model", "fluid.time", "fluid.viscosity_model"):
        yield from _enum_findings(cfg, _ENUM_BY_PATH[enum_path])
    if fluid.time == "steady" and fluid.model == "density-based":
        yield _warn("fluid.density_steady", "密度基求解器在稳态下通常仅适用于可压缩流动", "fluid", "若为不可压流动建议改用 pressure-based")
    density = fluid.density
    if density is not None and density <= 0:
        yield _err("fluid.density_nonpositive", f"流体密度必须为正: {density}", "fluid.density")
    viscosity = fluid.viscosity
    if viscosity is not None and viscosity <= 0:
        yield _err("fluid.viscosity_nonpositive", f"流体粘度必须为正: {viscosity}", "fluid.viscosity")
    temperature = fluid.temperature
    if temperature is not None and temperature <= 0:
        yield _err("fluid.temperature_abs", f"温度必须为绝对温度且为正: {temperature}", "fluid.temperature", "温度单位应为 K")
    rad_model = str(getattr(fluid, "radiation_model", "none") or "none").strip().lower()
    if bool(fluid.radiation) or rad_model not in ("none", ""):
        yield _err(
            "fluid.radiation",
            "辐射模型尚未在 Fluent 执行链中实施，不能执行；请设 fluid.radiation=false 且 "
            "radiation_model=none，或等待后续实现",
            "fluid.radiation",
        )
    yield from _enum_findings(cfg, _ENUM_BY_PATH["fluid.radiation_model"])
    if bool(fluid.radiation) and rad_model == "none":
        yield _warn("fluid.radiation_none", "radiation=True 但 radiation_model=none，请选择 p1/do/s2s/rosseland", "fluid.radiation_model")
    yield from _enum_findings(cfg, _ENUM_BY_PATH["fluid.multiphase"])
    multiphase = str(getattr(fluid, "multiphase", "none") or "none").strip().lower()
    if multiphase not in ("none", ""):
        yield _err(
            "fluid.multiphase",
            f"多相流（{multiphase}）尚未在 Fluent 执行链中实施，不能执行；当前仅支持 "
            "fluid.multiphase=none，VOF/Eulerian 只能用于隔离研究原型",
            "fluid.multiphase",
        )
    if bool(getattr(fluid, "acoustics_fwh", False)):
        yield _err(
            "fluid.acoustics_fwh",
            "声学 FWH 尚未在 Fluent 执行链中实施，不能执行；请设 fluid.acoustics_fwh=false",
            "fluid.acoustics_fwh",
        )


def _iter_boundary_params(name: str, kind: Optional[str], spec: Dict[str, Any]) -> Iterable[ValidationIssue]:
    params = {key: value for key, value in spec.items() if key != "type"}
    if kind in _INLET_TYPES:
        amplitude = params.get("magnitude", params.get("value"))
        if amplitude is None:
            yield _err("boundary.inlet_no_magnitude", f"入口边界 {name} 缺少速度或流量幅值", f"boundary.{name}", "请提供 magnitude 或 value")
        elif isinstance(amplitude, (int, float)) and amplitude <= 0:
            yield _warn("boundary.inlet_negative", f"入口边界 {name} 幅值为非正: {amplitude}", f"boundary.{name}")
    if kind == "wall":
        rough_keys = [key for key in ("roughness", "roughness_height") if params.get(key) is not None]
        if rough_keys:
            rough_key = rough_keys[0]
            yield _err("boundary.roughness_not_supported", f"壁面 {name} 设置了粗糙度（{rough_key}）：当前版本无法通过 API 自动施加，已拒绝该配置（不静默忽略）。请在 Fluent 内手动设置，或删除该字段。", f"boundary.{name}", "手动设置：Fluent > Boundary Conditions > 壁面 > Momentum > Wall Roughness（Record Journal 可留证）")
        if bool(params.get("adhesion")):
            yield _note("boundary.adhesion", f"壁面 {name} 已启用粘附边界", f"boundary.{name}")
    if kind in _OUTLET_TYPES:
        reference = params.get("reference", params.get("pressure"))
        if reference is None:
            yield _warn("boundary.outlet_no_ref", f"出口边界 {name} 未提供参考压力", f"boundary.{name}", "建议提供 reference 或 pressure，默认 0 Pa")


def _iter_boundary_balance(boundary: BoundaryConfig) -> Iterable[ValidationIssue]:
    kinds = [spec.get("type") for spec in boundary.boundaries.values() if isinstance(spec, dict)]
    inlets = sum(1 for kind in kinds if kind in _INLET_TYPES)
    outlets = sum(1 for kind in kinds if kind in _OUTLET_TYPES)
    if inlets == 0 and outlets == 0:
        return None
    if inlets == 0:
        yield _warn("balance.no_inlet", "定义了出口但缺少入口", "boundary", "内部流动至少需要一个入口")
    if outlets == 0:
        yield _warn("balance.no_outlet", "定义了入口但缺少出口", "boundary", "内部流动至少需要一个出口")


def _iter_boundaries(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    boundary_cfg = cfg.boundary
    entries = boundary_cfg.boundaries
    if not entries:
        if cfg.case_file and not boundary_cfg.use_case_bcs:
            yield _err("boundary.none_with_case", "case_file 存在但 boundaries 为空：请补 `boundary.use_case_bcs: true`（声明依赖案例自带 BCs）或填写 `boundaries`", "boundary", "case 已自带 BCs 时用 boundary.use_case_bcs: true 显式声明")
        if boundary_cfg.use_case_bcs:
            yield _warn("boundary.use_case_bcs", VALIDATION_MSG_USE_CASE_BCS, "boundary")
        if not cfg.case_file and not boundary_cfg.use_case_bcs:
            yield _warn("boundary.none", "未定义任何边界条件", "boundary", "至少应定义入口与出口边界")
        return None
    if boundary_cfg.use_case_bcs:
        yield _warn("boundary.dual_bc_decl", VALIDATION_MSG_DUAL_BC_DECL, "boundary")
    for boundary_name, entry in entries.items():
        if not isinstance(entry, dict):
            yield _err("boundary.not_dict", f"边界 {boundary_name} 的定义必须是映射", f"boundary.{boundary_name}")
        if isinstance(entry, dict):
            kind = entry.get("type")
            if not kind:
                yield _err("boundary.no_type", f"边界 {boundary_name} 缺少 type 字段", f"boundary.{boundary_name}", "请为每个边界指定 type")
            elif kind not in KNOWN_BOUNDARY_TYPES:
                yield _warn("boundary.unknown_type", f"边界 {boundary_name} 使用了未识别的类型: {kind}", f"boundary.{boundary_name}", f"常见类型: {sorted(KNOWN_BOUNDARY_TYPES)}")
            yield from _iter_boundary_params(boundary_name, kind, entry)
    yield from _iter_boundary_balance(boundary_cfg)


def _iter_zone_names(cfg: SimulationConfig, known_zones: Optional[List[str]]) -> Iterable[ValidationIssue]:
    if known_zones is None:
        return None
    from cfdautopipe import mesh_advisor as _mesh_advisor
    faces = list(known_zones)
    available = f"可用面名：{faces[:12]}" if faces else "（名单为空）"
    for boundary_name in (cfg.boundary.boundaries or {}):
        if not _mesh_advisor._match_zones(faces, str(boundary_name)):
            yield _err("boundary.unknown_zone", f"边界名 {boundary_name!r} 不在几何/案例的面名列表中", "boundary.boundaries", available)
    for force_zone in (cfg.results.forces or []):
        if not _mesh_advisor._match_zones(faces, str(force_zone)):
            yield _err("results.unknown_force_zone", f"受力面 {force_zone!r} 不在几何/案例的面名列表中", "results.forces", available)


def _iter_boundary_types(cfg: SimulationConfig, known_zone_types: Optional[Dict[str, str]]) -> Iterable[ValidationIssue]:
    if known_zone_types is None:
        yield _note("boundary.type_consistency_unchecked", "类型一致性未检查（无类型读数）", "boundary", "读 case 后重试以核对边界类型与区域类型是否一致")
        return None
    from cfdautopipe import boundary as _boundary_mod
    readouts = {str(key): str(value) for key, value in known_zone_types.items()}
    for boundary_name, entry in (cfg.boundary.boundaries or {}).items():
        is_mapping = isinstance(entry, dict)
        kind = entry.get("type") if is_mapping else None
        actual = readouts.get(str(boundary_name)) if kind else None
        if actual is not None:
            verdict = _boundary_mod.evaluate_retype(kind, actual, entry.get("retype"))
            wanted = _boundary_mod.normalize_type(kind)
            current = _boundary_mod.normalize_type(actual)
            section_name = f"boundary.{boundary_name}"
            if verdict == _boundary_mod.VERDICT_REDUNDANT:
                yield _note("boundary.retype_redundant", f"边界 {boundary_name} 声明了改型但类型已一致（{wanted}）", section_name)
            elif verdict == _boundary_mod.VERDICT_EXPLICIT:
                yield _note("boundary.retype_explicit", f"显式改型：{boundary_name} 从 {current} → {wanted}", section_name)
            elif verdict == _boundary_mod.VERDICT_UNDECLARED:
                yield _err("boundary.retype_undeclared", f"边界 {boundary_name} 指定类型 {wanted}，但区域真实类型是 {current}；若确需改型请显式声明 retype: true（禁止静默改型）", section_name, "在该边界定义中加 retype: true 以声明有意的类型变更")


def _iter_monitors(cfg: SimulationConfig, known_reports: Optional[List[str]]) -> Iterable[ValidationIssue]:
    if known_reports is None:
        return None
    declared = [str(item) for item in known_reports]
    available = f"可用 report 定义：{declared[:12]}" if declared else "（案例未定义任何 report definition）"
    for monitor in (cfg.solve.monitors or []):
        if str(monitor) not in declared:
            yield _err("solve.unknown_monitor", f"监视器 {monitor!r} 不在案例的 report definitions 中", "solve.monitors", available)


def _iter_solve(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    solve = cfg.solve
    iteration_cap = solve.max_iterations
    if iteration_cap <= 0:
        yield _err("solve.iterations", f"最大迭代数必须为正: {iteration_cap}", "solve.max_iterations")
    elif iteration_cap > 100000:
        yield _warn("solve.iterations_large", f"最大迭代数偏大: {iteration_cap}", "solve.max_iterations", "过大的上限会拖长失败运行的耗时")
    phase = cfg.fluid.time
    time_step = solve.transient_time_step
    if phase == "transient":
        if time_step is None:
            yield _err("solve.no_time_step", "瞬态仿真必须指定时间步长", "solve.transient_time_step")
        elif time_step <= 0:
            yield _err("solve.time_step_nonpositive", f"时间步长必须为正: {time_step}", "solve.transient_time_step")
    if phase == "steady" and time_step is not None:
        yield _warn("solve.steady_time_step", "稳态仿真中设置了时间步长，将被忽略", "solve.transient_time_step")
    cores = solve.parallel
    if cores < 0:
        yield _err("solve.parallel_negative", f"并行核数不能为负: {cores}", "solve.parallel")
    elif cores > 256:
        yield _warn("solve.parallel_large", f"并行核数偏大: {cores}", "solve.parallel", "确认硬件支持该并行规模")
    convergence = solve.convergence
    if convergence:
        raw_tol = convergence.get("residuals")
        if raw_tol is not None:
            numeric_tol = _float_or_none(raw_tol)
            if numeric_tol is None:
                yield _err("solve.bad_residual_tol", f"残差收敛容差不是数值: {raw_tol}", "solve.convergence.residuals")
            elif numeric_tol <= 0 or numeric_tol >= 1:
                yield _warn("solve.residual_tol_range", f"残差收敛容差超出常用范围: {numeric_tol}", "solve.convergence.residuals", "常用 1e-3 至 1e-6")


def _iter_results(cfg: SimulationConfig) -> Iterable[ValidationIssue]:
    results = cfg.results
    if not results.fields:
        yield _warn("results.no_fields", "未指定任何提取字段", "results.fields", "至少提取 velocity 或 pressure")
    for field_name in results.fields:
        if field_name.lower() not in KNOWN_RESULT_FIELDS:
            yield _warn("results.unknown_field", f"未识别的结果场: {field_name}", "results.fields", f"常见: {sorted(KNOWN_RESULT_FIELDS)}")
    if not results.export_formats:
        yield _warn("results.no_export", "未指定导出格式", "results.export_formats", "建议至少保留 csv 或 png")
    for export_format in results.export_formats:
        if export_format.lower() not in _RESULT_FORMATS:
            yield _warn("results.unknown_format", f"未识别的导出格式: {export_format}", "results.export_formats", "支持 csv / png / json / excel / hdf5 / vtk / paraview")


class ConfigValidator(object):
    """按小节组织检查并累计发现的配置校验器；各 check_* 可单独调用、返回自身，run_all 一次执行。"""

    def __init__(
        self, cfg: SimulationConfig, known_zones: Optional[List[str]] = None,
        known_reports: Optional[List[str]] = None, known_zone_types: Optional[Dict[str, str]] = None) -> None:
        self.cfg, self.result = cfg, ValidationResult()
        self.known_zones, self.known_reports, self.known_zone_types = (
            known_zones, known_reports, known_zone_types)

    def _absorb(self, findings: Iterable[ValidationIssue]) -> "ConfigValidator":
        self.result.issues.extend(findings)
        chained = self
        return chained

    def check_name(
        self) -> "ConfigValidator":
        return self._absorb(_iter_name(self.cfg))

    def check_solver(
        self) -> "ConfigValidator":
        return self._absorb(_iter_solver(self.cfg))

    def check_ansys_version(
        self) -> "ConfigValidator":
        return self._absorb(())

    def check_output_dir(
        self) -> "ConfigValidator":
        return self._absorb(_iter_output(self.cfg))

    def _check_enum(
        self, path: str) -> None:
        self.result.issues.extend(_enum_findings(self.cfg, _ENUM_BY_PATH[path]))

    def check_geometry(
        self) -> "ConfigValidator":
        return self._absorb(_iter_geometry(self.cfg))

    def check_mesh(
        self) -> "ConfigValidator":
        return self._absorb(_iter_mesh(self.cfg))

    def check_fluid(
        self) -> "ConfigValidator":
        return self._absorb(_iter_fluid(self.cfg))

    def _check_boundary_params(self, name: str, bc_type: Optional[str], spec: Dict[str, Any]) -> None:
        self.result.issues.extend(_iter_boundary_params(name, bc_type, spec))

    def _check_boundary_balance(
        self, boundary: BoundaryConfig) -> None:
        self.result.issues.extend(_iter_boundary_balance(boundary))

    def check_boundaries(
        self) -> "ConfigValidator":
        return self._absorb(_iter_boundaries(self.cfg))

    def check_solve(
        self) -> "ConfigValidator":
        return self._absorb(_iter_solve(self.cfg))

    def check_results(
        self) -> "ConfigValidator":
        return self._absorb(_iter_results(self.cfg))

    def check_zone_names(
        self) -> "ConfigValidator":
        return self._absorb(_iter_zone_names(self.cfg, self.known_zones))

    def check_boundary_types(
        self) -> "ConfigValidator":
        return self._absorb(_iter_boundary_types(self.cfg, self.known_zone_types))

    def check_monitor_names(
        self) -> "ConfigValidator":
        return self._absorb(_iter_monitors(self.cfg, self.known_reports))

    def run_all(
        self) -> ValidationResult:
        checks = (
            self.check_name,
            self.check_solver,
            self.check_ansys_version,
            self.check_output_dir,
            self.check_geometry,
            self.check_mesh,
            self.check_fluid,
            self.check_boundaries,
            self.check_zone_names,
            self.check_boundary_types,
            self.check_monitor_names,
            self.check_solve,
            self.check_results)
        for run_check in checks:
            run_check()
        result = self.result
        for item in result.issues:
            emit = logger.info
            if item.severity is IssueSeverity.ERROR:
                emit = logger.error
            elif item.severity is IssueSeverity.WARNING:
                emit = logger.warning
            emit("%s", item)
        logger.info("校验完成: %s", result.summary())
        return result


def validate_config(
    cfg: SimulationConfig, known_zones: Optional[List[str]] = None,
    known_reports: Optional[List[str]] = None, known_zone_types: Optional[Dict[str, str]] = None) -> ValidationResult:
    """对配置执行全部检查，并返回聚合结果；三个 known_* 参数控制在线核对，省略时保持离线路径的可见跳过语义。"""
    validator = ConfigValidator(cfg, known_zones=known_zones, known_reports=known_reports, known_zone_types=known_zone_types)
    return validator.run_all()


def validation_report_text(
    result: ValidationResult) -> str:
    """把一次校验结果排版为供 CLI 与日志使用的纯文本报告。"""
    report_lines = [
        "配置校验报告",
        "====================",
        ""]
    verdict = "通过" if result.ok else "未通过"
    report_lines.append(f"{verdict}：{result.summary()}")
    report_lines.append("")
    groups = (
        ("错误", result.errors),
        ("警告", result.warnings),
        ("信息", result.infos))
    for heading, entries in groups:
        if entries:
            report_lines.append(f"[{heading} {len(entries)}]")
            for entry in entries:
                report_lines.append(f"  {entry}")
            report_lines.append("")
    return "\n".join(report_lines).rstrip() + "\n"
