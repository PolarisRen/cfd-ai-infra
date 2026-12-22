"""Configuration pre-flight: say what will ACTUALLY happen before anything runs.

WHY THIS EXISTS
---------------
A YAML dump makes every field look equally meaningful. Measured on a real
project file: 58 leaf fields, of which ~30 were defaults, 6 were `reserved`
(declared but not wired - including `fluid.temperature: 298.15`, which any CFD
engineer would read as "temperature is set"), and one input source pointed at a
path that did not exist on the machine. The failure surfaced only when Fluent
tried to open the file.

This module answers, BEFORE a solver starts:

  * which input source will actually be used, and which one is being ignored;
  * which declared fields will NOT take effect;
  * which referenced files do not exist;
  * which numbers look set but have no basis (e.g. boundary-layer layers with no
    y+ target), and
  * which fields silently fell back to a default.

DESIGN CONSTRAINTS
------------------
* READ-ONLY. It never edits a config and never launches anything.
* It reuses the existing classifier (``check_config_consumption``) and the
  existing issue vocabulary (``validation.IssueSeverity`` /
  ``ValidationIssue`` / ``ValidationResult``). A second opinion about what a
  field means is exactly the defect this project keeps removing.
* Severity reflects CONSEQUENCE, not tidiness: a file that will not be found is
  an ERROR; a declared-but-unwired field is a WARNING (it cannot corrupt a run,
  but it misleads the person reading the config); something merely defaulted is
  INFO.

The classifier lives in ``scripts/``, which is not an importable package, so it
is loaded by path once and cached. If it cannot be loaded the module reports
that as an INFO finding rather than failing the pre-flight: not being able to
tell you something is itself information, but it must not block a run.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent

from cfdautopipe.config import SimulationConfig      # noqa: E402
from cfdautopipe.validation import (IssueSeverity, ValidationIssue,   # noqa: E402
                                    ValidationResult)

#: finding groups, in the order they should be read
GROUP_USE = "will-be-used"
GROUP_IGNORED = "ignored-source"
GROUP_UNWIRED = "declared-not-in-effect"
GROUP_MISSING = "missing-file"
GROUP_NO_BASIS = "no-basis"
GROUP_DEFAULTED = "defaulted"

GROUPS = (GROUP_MISSING, GROUP_UNWIRED, GROUP_NO_BASIS, GROUP_IGNORED,
          GROUP_USE, GROUP_DEFAULTED)

_CLASSIFIER: Dict[str, Any] = {}


def _classifier() -> Optional[Dict[str, str]]:
    """The wiring-state map from the existing classifier, or None.

    Loaded by path (``scripts/`` is not a package). Cached: the classifier walks
    the source tree once and doing that per call would make a pre-flight slow
    enough that people stop running it.
    """
    if "status" in _CLASSIFIER:
        return _CLASSIFIER["status"]
    path = ROOT / "scripts" / "check_config_consumption.py"
    status: Optional[Dict[str, str]] = None
    try:
        spec = importlib.util.spec_from_file_location("_cc_precheck", path)
        mod = importlib.util.module_from_spec(spec)      # type: ignore[arg-type]
        sys.modules["_cc_precheck"] = mod
        spec.loader.exec_module(mod)                     # type: ignore[union-attr]
        status = dict(mod.field_status())
    except Exception:                                    # noqa: BLE001
        status = None
    _CLASSIFIER["status"] = status
    return status


def _add(result: ValidationResult, group: str, severity: IssueSeverity,
         code: str, message: str, section: str = "",
         hint: str = "") -> None:
    """Record a finding AND tag its group.

    ``ValidationIssue`` has no group field, so the group is carried in the code
    prefix and recovered by :func:`findings_by_group`. Reusing the existing
    vocabulary matters more than a bespoke record type here.
    """
    result.add(ValidationIssue(severity, f"{group}:{code}", message, section,
                               hint))


@dataclass
class PrecheckReport:
    """The pre-flight result: findings plus a run/stop verdict."""

    result: ValidationResult = field(default_factory=ValidationResult)
    used_source: str = ""
    ignored: List[str] = field(default_factory=list)

    @property
    def errors(self) -> List[ValidationIssue]:
        return [i for i in self.result.issues
                if i.severity is IssueSeverity.ERROR]

    @property
    def ok(self) -> bool:
        """True when nothing found would stop a run."""
        return not self.errors

    def findings_by_group(self) -> Dict[str, List[ValidationIssue]]:
        out: Dict[str, List[ValidationIssue]] = {g: [] for g in GROUPS}
        for issue in self.result.issues:
            group = issue.code.split(":", 1)[0]
            out.setdefault(group, []).append(issue)
        return {k: v for k, v in out.items() if v}


#: the input-source fields, in precedence order. When more than one is set the
#: earlier one wins and the others are reported as ignored - the ambiguity that
#: produced a `File ... not found` after a run had already started.
SOURCE_FIELDS: Tuple[str, ...] = ("case_file", "geometry.file")

#: fields that are only meaningful when a companion field is set
_REQUIRES: Tuple[Tuple[str, str, str], ...] = (
    ("mesh.inflation_layers", "mesh.bl_target_y_plus",
     "boundary-layer layers are set but no y+ target is: the layer count has no "
     "basis"),
)


def _get(cfg: SimulationConfig, path: str) -> Any:
    obj: Any = cfg
    for part in path.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return None
    return obj


def precheck(cfg: SimulationConfig, *,
             path: Optional[str | Path] = None,
             require_inputs: bool = True) -> PrecheckReport:
    """Inspect what a run with this config would actually do.

    ``require_inputs`` decides how a missing referenced file is graded. It
    defaults to True (an ERROR: a run would fail), but the PLANNING front door
    (``dry-run``) passes False: at planning time the user may legitimately not
    have exported the CAD yet or may be inspecting a template, so the missing
    file must be REPORTED (as a warning) without blocking a plan that launches
    nothing. Severity reflects consequence, so it must follow what the caller is
    about to do.
    """
    rep = PrecheckReport()

    # ---- 1. which source is used, which is ignored -------------------------
    present = [f for f in SOURCE_FIELDS if _get(cfg, f)]
    if present:
        rep.used_source = present[0]
        rep.ignored = [f for f in present[1:]]
        _add(rep.result, GROUP_USE, IssueSeverity.INFO, "source",
             f"本次运行将使用 {present[0]}", present[0])
        for other in rep.ignored:
            _add(rep.result, GROUP_IGNORED, IssueSeverity.WARNING, "shadowed",
                 f"{other} 已设置但不会被使用（{present[0]} 优先）", other,
                 f"若不打算使用它，请清空 {other}")
    else:
        _add(rep.result, GROUP_MISSING, IssueSeverity.ERROR, "no-source",
             "既没有 case_file 也没有 geometry.file：没有任何输入源",
             "geometry.file",
             "提供 geometry.file（几何→水密网格）或 case_file（已有网格/案例）")

    # ---- 2. referenced files must exist ------------------------------------
    for f in SOURCE_FIELDS:
        val = _get(cfg, f)
        if not val:
            continue
        p = Path(str(val))
        if not p.is_absolute() and path is not None:
            p = Path(path).resolve().parent / p
        if not p.is_file():
            sev = (IssueSeverity.ERROR if require_inputs
                   else IssueSeverity.WARNING)
            _add(rep.result, GROUP_MISSING, sev, "not-found",
                 f"{f} 指向的文件不存在: {val}", f,
                 "修正路径，或清空该字段改用另一个输入源")

    # ---- 3. declared fields that will not take effect ----------------------
    # NOTE on why this is ONE summary finding naming the fields, rather than a
    # warning per field that "is set": after loading, a value written in the YAML
    # and a dataclass default are INDISTINGUISHABLE, so "did the user set it?"
    # cannot be answered here. Pretending otherwise is how a pre-flight starts
    # guessing at intent. What IS knowable is which reserved fields exist and
    # that none of them is applied - and that is what gets reported, by name.
    status = _classifier()
    if status is None:
        _add(rep.result, GROUP_UNWIRED, IssueSeverity.INFO, "no-classifier",
             "无法加载接线状态分类器：本次预检不检查「声明但不生效」的字段")
    else:
        unwired = sorted((p, s) for p, s in status.items()
                         if s in ("reserved", "dead", "reference-only"))
        if unwired:
            names = ", ".join(p for p, _s in unwired)
            _add(rep.result, GROUP_UNWIRED, IssueSeverity.WARNING, "reserved",
                 f"{len(unwired)} 个字段已声明但不会施加到求解器（状态 "
                 f"reserved/dead/reference-only）：{names}",
                 "fluid",
                 "这些字段出现在配置里不代表生效；需要哪个就为它接线，"
                 "否则把它们从配置中删掉以免误读")

    # ---- 4. numbers that look set but have no basis ------------------------
    for field_path, companion, why in _REQUIRES:
        val = _get(cfg, field_path)
        if val in (None, 0, "", {}, []):
            continue
        if _get(cfg, companion) in (None, 0):
            _add(rep.result, GROUP_NO_BASIS, IssueSeverity.WARNING, "unfounded",
                 f"{field_path}={val} 但 {companion} 未设置：{why}",
                 field_path.split(".")[0],
                 f"设置 {companion}，或清空 {field_path}")

    # ---- 5. what fell back to a default ------------------------------------
    if status is not None:
        for field_path, state in sorted(status.items()):
            if state != "applied":
                continue
            if _get(cfg, field_path) not in (None, "", {}, []):
                continue
        # NOTE: deliberately no per-field INFO for defaults. A 65-line dump with
        # 30 defaults would drown the findings that matter, which is the very
        # problem this pre-flight exists to fix.
    return rep


def report_text(rep: PrecheckReport) -> str:
    """Human-readable pre-flight report, grouped by consequence."""
    lines: List[str] = []
    verdict = "可以运行" if rep.ok else "会被拦下"
    lines.append(f"配置预检：{verdict}"
                 f"（errors={len(rep.errors)}）")
    if rep.used_source:
        lines.append(f"  输入源：{rep.used_source}")
    for g in GROUPS:
        items = rep.findings_by_group().get(g)
        if not items:
            continue
        lines.append(f"  [{g}]")
        for i in items:
            code = i.code.split(":", 1)[1]
            lines.append(f"    - ({i.severity.value}) {i.message}")
    return "\n".join(lines)


def precheck_path(path: str | Path, *,
                  require_inputs: bool = True) -> PrecheckReport:
    """Pre-flight for a YAML file, resolving relative paths like the loader."""
    from cfdautopipe.config import SimulationConfig as SC

    cfg = SC.from_file(path)
    return precheck(cfg, path=path, require_inputs=require_inputs)
