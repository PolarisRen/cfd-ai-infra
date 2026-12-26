"""Discovery-based dead-configuration lock.

Purpose
-------
A config field that is parsed/serialised but never APPLIED by an execution
module is a silent lie: the run "succeeds" while the setting does nothing.

判例⑩ (引用点≠施加点): the machine produces FACTS ONLY - for each field, WHERE
it is referenced and in what ROLE (arg / assign / branch / read / dynamic). It
does NOT guess whether a branch changes behaviour; a field is a GATE only when a
human registers it in :data:`GATE_FIELDS` (the single human semantic-injection
point). This avoids building a new false-green machine out of branch heuristics.

Six states per field (:func:`field_status`) - precedence is fixed and explicit:
    gate            registered in :data:`GATE_FIELDS` (human, with a reason)
    reserved        预留 reason AND zero sites: a reserved interface, kept with
                    its 解除条件 (reserved != never; an unconditional reserve is
                    a renamed morgue). Derived, never hand-listed; the derived
                    set must equal :data:`RESERVED_EXPECTED` both ways.
    reference-only  has sites but all are read/branch/into NON_APPLY
    unknown         only dynamic access (getattr) - NEVER reported as dead
                    (a false-red is catchable by the cross-check; a silent dead
                    is not)
    dead            no sites at all AND no reserved reason
    applied         has an arg/assign site whose callee/target is not NON_APPLY

Deleted fields are NOT a state: they live in :data:`REMOVED_KEYS` with their
deletion reason, because "not consumed" and "no longer exists" are different
concepts and mixing them hides the second kind.

Consuming vs. excluded modules
------------------------------
Consumption = the field reaches a real action. Metadata / pass-through /
 presentation modules are excluded (schema, form_map, validation, gui, report,
 service/common serialisation, artifacts, llm schema, self_knowledge). Within
 consumer modules, :data:`NON_APPLY_CALLEES` names (and whole functions such as
 ``_config_static_warnings``) are reference-only contexts.

Outer secondary consumers
-------------------------
Solver core no longer owns optional presentation.  ``report_hook.py`` runs
after ``service.execute`` returns and legitimately consumes ``report.auto`` /
``report.format`` to decide whether/how to render a report.  It is registered
in :data:`SECONDARY_CONSUMER_MODULES` (not in the core CONSUMER_MODULES).  For
these modules ONLY, local aliases of a config section are resolved by the facts
layer (e.g. ``rc = getattr(cfg, "report", None)`` -> ``rc.auto`` is a
``report.auto`` site), and a literal ``getattr(rc, "format", ...)`` is
classified by the same value-flow rule as a direct attribute access instead of
the generic dynamic-only bucket.  This is a scoped rule, not a whitelist
erase: a dead field with no real site in the hook still goes red.

GATE_FIELDS / NON_APPLY_CALLEES discipline
------------------------------------------
Both are whitelists: adding an entry opens a hole, so every entry carries a
reason and is frozen (schema comment). No reason -> no entry.

Run:
    python scripts/check_config_consumption.py [--json]
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "cfdautopipe"

#: modules whose references can count as real consumption (see module docstring).
CONSUMER_MODULES = [
    "cfdautopipe/tools.py",
    "cfdautopipe/planner.py",
    "cfdautopipe/fluent_mesh.py",
    "cfdautopipe/boundary.py",
    "cfdautopipe/materials.py",
    "cfdautopipe/agent.py",
    "cfdautopipe/runpolicy.py",
    "cfdautopipe/results.py",
    "cfdautopipe/meshing.py",
    "cfdautopipe/service/solve.py",
    "cfdautopipe/service/mesh.py",
    "cfdautopipe/service/env.py",
    # rule 12 (ledger §16.1af): convergence.py is the judgement layer - it reads
    # solve.convergence (the residual threshold) to DRIVE the verdict, so it is a
    # real consumer, not a presentation module. monitors.py is the single monitor
    # API wrapper; it consumes no config field today (specs are code-side) and is
    # therefore deliberately NOT listed here until it reads config.
    "cfdautopipe/convergence.py",
]

#: Outer secondary consumers: modules outside the solver core that legitimately
#: consume config fields after a solve returns (presentation / orchestration).
#: Each entry carries a reason. Only these modules get section-alias resolution
#: and value-flow classification of literal getattr accesses; the rest of the
#: scan keeps the strict dynamic-only -> unknown rule.
SECONDARY_CONSUMER_MODULES: Dict[str, str] = {
    "cfdautopipe/report_hook.py": (
        "外层可选报告钩子（CLI/demo 在 service.execute 返回后调用）："
        "按 report.auto / report.format 决定是否及以何格式写报告；不进入求解核心"
    ),
    "cfdautopipe/field_watch.py": (
        "瞬态 driver 的实时流场探针模块：读取 results.watch（启用/步数/变量/探针）"
        "驱动点探针采样与 *_field_history.json 写入；只读流场，不改变求解方程"
    ),
    "cfdautopipe/field_slices.py": (
        "运行终态默认场切片模块：读取 results.field_slices（enabled/变量/网格上限/"
        "中心/切面覆盖）驱动 Fluent 面采样、PNG/JSON 落盘；只读流场，不改变求解方程"
    ),
}

#: 判例⑩ fact layer: contexts that are NOT application (reference-only). Names
#: are matched against BOTH a call's callee name and the enclosing function name
#: (so ``_config_static_warnings`` excludes its whole body). FROZEN whitelist:
#: every entry carries a reason; adding one opens a hole -> accounting required.
NON_APPLY_CALLEES: Dict[str, str] = {
    # -- logging / terminal output (pure diagnostics) --
    "info": "logger method (pure log)",
    "debug": "logger method (pure log)",
    "warning": "logger/warning constructor (pure log)",
    "error": "logger/warning constructor (pure log)",
    "critical": "logger method (pure log)",
    "exception": "logger method (pure log)",
    "log": "logger method (pure log)",
    "print": "terminal output (pure display)",
    # -- value coercion / display --
    "str": "value coercion for display",
    "int": "value coercion",
    "float": "value coercion",
    "bool": "truthiness coercion",
    "repr": "display",
    "format": "string formatting (display)",
    "len": "size probe (display/decision on a derived value, not the field)",
    # -- json serialization --
    "dumps": "json serialization",
    "dump": "json serialization",
    "loads": "json parse",
    # -- dynamic access: unknown, NOT apply (never reported dead) --
    "getattr": "dynamic access -> unknown, not an application site",
    # -- serialization / accounting / warning construction --
    "to_config_dict": "config serialization",
    "append_run_event": "run-audit event stream",
    "_reject": "run-audit rejection event",
    "_plan_args_fingerprint": "run-audit fingerprint",
    "add_warning": "validation warning constructor",
    "add_error": "validation error constructor",
    "add_info": "validation info constructor",
    "_skip_notice": "report skip-notice constructor",
    # -- whole warning-builder functions (exclude their entire body) --
    "_config_static_warnings": "warning constructor - all cfg refs inside are refs",
    "_collect_config_warnings": "warning collector - refs only",
}

#: transparent coercions: the value still flows OUTWARD to the enclosing call,
#: so they are skipped (not terminal) when determining the site kind.
TRANSPARENT_COERCIONS = {"str", "int", "float", "bool", "format", "repr"}

#: 判例⑩ human semantic registry: a field is a GATE only when listed here, with
#: a reason. 门控界线 = 改变行为 (拒绝 config / 改变执行路径 / 改变施加集);
#: 仅被分支读取产出告警/日志 = 引用 (not a gate). FROZEN: add -> accounting.
#: A gate must have NO apply site at the facts layer - that is what
#: gate_lock() enforces by reading classify_status() directly (never
#: field_status(), which short-circuits on this registry and would make the
#: check read its own answer).
GATE_FIELDS: Dict[str, str] = {
    "boundary.use_case_bcs": "分支改变施加集（case 自带 BCs vs 显式 boundaries）+ 拒绝空边界 config",
    "mesh_mode": "分支改变执行路径（引擎网格 vs 用户已备网格）",
    "fluid.energy": "分支改变施加集（energy 方程启用与否），见 solve._apply_energy",
    # report.auto REMOVED by review ruling (b): it has an apply site
    # (solve.py:49 `_auto_report`), so it is `applied`, not a gate. The
    # "改变产出物" semantic lives in NON_CONSUMED as a sidecar note instead of
    # occupying a state (an exception list here would break snapshot
    # homogeneity: gate=4 mixing an applied field forces permanent human
    # translation in every audit read).
}

#: fields APPLIED only through a dynamic path (getattr), invisible to the static
#: scan -> machine marks them ``unknown`` (never ``dead``); this registry is the
#: human confirmation of the application site. FROZEN: add -> accounting.
#:
#: EMPTY BY DESIGN (getattr slice): the four fields that used to live here
#: (mesh.level / mesh.body_name_expr / mesh.bl_target_y_plus /
#: solve.stall_timeout_sec) now use direct attribute access after their
#: getattr defaults were proven identical to the dataclass defaults, so the
#: static scan sees them and they are ``applied``. The registry is KEPT (not
#: deleted) because it is the mechanism for the next dynamic-only field - and it
#: is now locked by stale_dynamic_applied(): an entry whose field is no longer
#: ``unknown`` goes red, the same discipline as stale_whitelist().
DYNAMIC_APPLIED: Dict[str, str] = {}

#: APPLIED fields that carry a human semantic note in NON_CONSUMED (the note has
#: no other home). This is a strict exception registry, NOT a blanket licence:
#: an entry must (a) have a NON_CONSUMED reason and (b) actually be `applied`;
#: stale_whitelist() skips these, and applied_note_violations() re-checks them
#: from the other side, so an entry that stops being applied goes red.
#: Review ruling (b): report.auto is here because it has an apply site in the
#: outer report_hook.py - it is NOT a gate. Rejected alternative: keeping it in
#: GATE_FIELDS, which would have mixed an applied field into a gate-only
#: snapshot and made every audit read need human translation.
APPLIED_NOTES: Dict[str, str] = {
    "report.auto": "改变产出物：外层 report_hook.attach_optional_report 按此决定是否产出报告（report_hook.py 有施加点，故为 applied）",
}

#: config dataclass section name -> owning class. ``""`` = SimulationConfig
#: top level (scalars such as name / output_dir / case_file).
_SECTION_CLASS = {
    "geometry": "GeometryConfig",
    "mesh": "MeshConfig",
    "fluid": "FluidSetup",
    # `physics` MUST be listed here or config_fields() treats it as a TOP-LEVEL field
    # and never enumerates its children: the config would advertise one path called
    # `physics` while the view declares `physics.reynolds` and friends. Adding a
    # section to SimulationConfig therefore requires adding it here - the two are one
    # declaration split across two files, which is why the omission is easy to make.
    "physics": "PhysicsConfig",
    "boundary": "BoundaryConfig",
    "solve": "SolveConfig",
    "results": "ResultsConfig",
    "report": "ReportConfig",
}

#: Fields not APPLIED (reference-only / dead / unknown), each with a reason.
#: NOTE: an APPLIED field may also be listed here when it carries a human
#: semantic note that has no other home - those are registered in
#: :data:`APPLIED_NOTES` and skipped by stale_whitelist() (which would otherwise
#: call an applied entry stale); applied_note_violations() re-checks them.
NON_CONSUMED: Dict[str, str] = {
    # -- journal-only / NOT-EXECUTED (优化清单 §8) ---------------------------
    # ② 预留（§16.1am）: operating/reference temperature 节点存在（探针 attrs 证）
    # 但覆盖场景（含 energy 开）中 set-var 报 "not active" -> 接线不可行（无效应=假绿），
    # 保留字段 + GUI 禁用，待新版/新物性模型再验。
    "fluid.temperature": ("预留（未接线）: operating/reference temperature 在覆盖场景未激活（§16.1am 探针）。"
                          "解除条件=PyFluent 修复 settings 活性代理（影子 session set-var 成功且解响应）"
                          "或工具物性场景扩展到需参考温度的模型（Sutherland 类）——任一满足即重开接线评估"),
    # batch 4 roadmap 定案：以下为**预留接口**（Fluent 真实能力，journal 仅
    # NOT-EXECUTED 注释，未接线）——保留字段待接线，非残渣（不删）。每条附
    # **解除条件**（预留≠永远不接；无条件的预留=换名停尸）。
    "fluid.radiation": "预留接口：Fluent 辐射模型（journal NOT-EXECUTED）。解除条件=roadmap 立项辐射传热 → 接线 set_radiation",
    "fluid.radiation_model": "预留接口：辐射模型选择。解除条件=roadmap 立项辐射传热 → 接线",
    "fluid.multiphase": "预留接口：多相模型（journal NOT-EXECUTED）。解除条件=roadmap 立项多相 → 接线",
    "fluid.acoustics_fwh": "预留接口：FWH 声学（journal NOT-EXECUTED）。解除条件=roadmap 立项 FWH 声学 → 接线",
    "fluid.fwh_receivers": "预留接口：FWH 接收点文件。解除条件=roadmap 立项 FWH 声学 → 接线",
    "fluid.custom": "预留接口：用户自定义物性扩展位。解除条件=roadmap 立项自定义物性注入 → 接线",
    # -- review slice 4: mesh.refinement is reference-only (判例⑩) -----------
    "mesh.refinement": "未接线（no-op）: to_config_dict 投影 + solve._config_static_warnings 只读发告警；无施加点",
    # -- legacy / reserved ---------------------------------------------------
    "geometry.parametric": "预留接口：参数化几何扩展位（已投影进 to_config_dict，暂无功能消费者）。解除条件=roadmap 立项参数化几何工作流 → 接线",
    "physics.user_intent": "接线中：preflight 经 physics_rules 读取它触发传热规则；属性读取未被静态扫描计。解除条件=分析器支持属性读取后移除本条",
    "geometry.reference_length": "接线中：mesh_expert 读取它推导网格尺寸（0.3x 全局 / 0.03x 局部）；静态扫描只看赋值/调用位，属性读取未计。解除条件=分析器支持属性读取后移除本条",
    "geometry.domain_type": "接线中：solid_only 时 recommend_for 追加外流场告警；同属属性读取未计。解除条件=分析器支持属性读取后移除本条",
    # solve.urf WAS reserved here (pen 6a) and is no longer: pen 5+6b landed the
    # apply site (service/solve.py, beside p_v_coupling) and the handler patch, so
    # the field is APPLIED and a 预留 reason would be a stale whitelist entry -
    # which is precisely what the stale-whitelist lock is for.
    # -- physics section (L4a): addresses entered BEFORE their consumers ------
    # docs/schema_strategy.md:70-73 rules that the tier-`trigger` paths enter
    # TOGETHER with the rules that consume them, because drip-feeding them creates
    # half-filled containers (the "22 hanging items" shape). This is that entry: the
    # addresses exist, their consumers do not yet, so each is declared with the
    # trigger it waits on. NOT reserved - `trigger` and `reserved` are different
    # states (see the module docstring): a triggered path has a named arrival
    # condition, a reserved one has a release condition.
    "physics.reynolds": "tier=trigger (schema_strategy.md:65)：声明随 L4a 建址，消费规则未落地",
    "physics.compressible": "tier=trigger (schema_strategy.md:65)：同上",
    "physics.turbulence": "tier=trigger (schema_strategy.md:65)：同上（叶 near_wall_treatment）",
    "physics.material": "tier=trigger (schema_strategy.md:65)：同上（叶 name）",
    # -- physics tier-`now` but behaviour undeclared -> RESERVED ---------------
    # schema_strategy.md:64 lists these two as tier `now`: the PATH is declared, the
    # BEHAVIOUR is not. That is exactly the reserved shape (cf. solve.urf between pen
    # 6a and pen 5+6b), so they carry 预留 plus a release condition.
    "physics.mach": "预留接口：schema_strategy.md:64 列为 tier=now（路径已声明、行为未定，无消费者）。"
                    "解除条件=首个读取该字段的规则落地时转正",
    "physics.aoa_deg": "预留接口：schema_strategy.md:64 列为 tier=now（路径已声明、行为未定，无消费者）。"
                       "解除条件=首个读取该字段的规则落地时转正",
    # NOTE: `solver.formulation` is ALSO a tier-`trigger` path in
    # schema_strategy.md:65 and is deliberately NOT registered here YET: there is no
    # `solver` section in the config (the section is spelled `solve`), so the path is
    # not a config field and a whitelist entry for it would be a reason with no
    # object - which the stale-whitelist lock correctly refuses. It is registered in
    # the same commit that gives it an address.
    # -- APPLIED, note only (see APPLIED_NOTES; ruling (b)) ------------------
    "report.auto": "改变产出物：外层 report_hook.attach_optional_report 按此决定是否产出报告（report_hook.py 有施加点，故为 applied，非 gate）",
}

#: THE state sequence, in canonical display order. Single source: the generator
#: and the map-file lock both import THIS - a hand-written second list in the
#: generator is exactly how the file drifts from the live facts.
STATES = ("applied", "gate", "reference-only", "dead", "reserved", "unknown")

#: marker of a RESERVED (预留) whitelist reason. Only THIS marker derives the
#: reserved state: "未接线" was measured to span three different machine states
#: (dead / reference-only / already-removed) and is therefore not a clean basis.
RESERVED_MARKER = "预留"

#: DERIVED reserved set - reserved = 预留 reason AND machine status == dead
#: (reference-only explicitly excluded, e.g. mesh.refinement). Derived from the
#: registry + facts, never hand-listed for consumption; the frozen expectation
#: below exists only so a change in either direction goes red.
RESERVED_EXPECTED: Set[str] = {
    "fluid.acoustics_fwh", "fluid.custom", "fluid.fwh_receivers",
    "fluid.multiphase", "fluid.radiation", "fluid.radiation_model",
    "fluid.temperature", "geometry.parametric",
    # pen 5+6b: "solve.urf" was removed from this set. It entered as a reserved
    # interface in pen 6a and became APPLIED once the apply site and the handler
    # patch landed, so the set goes 9 -> 8. The count assertion in
    # tests/test_consumption_ledger_locks.py moves with it.
    # L4a: physics.mach / physics.aoa_deg enter as reserved (tier `now`, behaviour
    # undeclared), so the set goes 8 -> 10. Only these TWO: the tier-`trigger` paths
    # are a different state and do not belong here.
    "physics.mach", "physics.aoa_deg",
}

#: fields DELETED from the schema (slice 5). Kept as a SEPARATE registry from
#: :data:`NON_CONSUMED`: "not consumed" and "no longer exists" are different
#: concepts, and mixing them is exactly why these entries survived unnoticed
#: (the stale check only looked at fields that still exist). Reasons migrate
#: VERBATIM plus their origin, because the reason text is the deletion decision
#: record - deleting an entry would burn the ledger to buy tidiness.
REMOVED_KEYS: Dict[str, str] = {
    # slice 5 batch 2 - workbench-legacy knobs (PyFluent path is always headless)
    "project_file": "slice5/b2 删除：仅未接通的 Workbench 路径使用",
    "headless": "slice5/b2 删除：PyFluent 路径恒无界面；仅 legacy 驱动使用",
    # slice 5 batch 3 - display/legacy config (env-determined or display-only)
    "ansys_version": "slice5/b3 删除：reference-only（意图未落地）；仅发版本不匹配告警，不强制选版本",
    "results.surfaces": "slice5/b3 删除：仅报告/导出清单使用，无独立动作",
    "results.plots": "slice5/b3 删除：仅报告/导出清单使用，无独立动作",
    "results.monitor_history": "slice5/b3 删除：仅 GUI/报告展示，未写入 Fluent",
    "results.power": "slice5/b3 删除：功率 UDF 为离线产物，未接线求解",
    # slice 5 batch 1 - internal state migrated out of the user-facing config
    "mesh.final_zones": "slice5/b1 迁出：面名确认状态持久化（非运行时动作）→ <out>/<name>.state.json",
    "mesh.zone_diff_confirmed": "slice5/b1 迁出：确认状态持久化（非运行时动作）→ <out>/<name>.state.json",
}


# ---------------------------------------------------------------------------
# config schema inventory
# ---------------------------------------------------------------------------

#: str(path) -> parsed AST. See _parse.
_PARSE_CACHE: Dict[str, ast.Module] = {}


def _parse(path: Path) -> ast.Module:
    """Parse a module, MEMOISED.

    ``config.py`` does not change while the checker runs, and it used to be
    re-parsed once per attribute node (measured: 595 parses of the SAME file
    inside one ``_collect_sites()`` call). The cache is an equivalence
    transformation - the same bytes give the same AST - not a relaxation.

    The returned tree is SHARED; callers must not mutate it.
    """
    key = str(path)
    tree = _PARSE_CACHE.get(key)
    if tree is None:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        _PARSE_CACHE[key] = tree
    return tree


def _dataclass_fields(tree: ast.Module) -> Dict[str, List[str]]:
    """Class name -> ordered field names (AnnAssign targets)."""
    out: Dict[str, List[str]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        fields: List[str] = []
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append(stmt.target.id)
        if fields:
            out[node.name] = fields
    return out


def config_fields() -> Dict[str, str]:
    """Return ``{dotted_path: owner_class}`` for every config field."""
    tree = _parse(PKG / "config.py")
    by_class = _dataclass_fields(tree)
    top = by_class.get("SimulationConfig", [])
    paths: Dict[str, str] = {}
    section_names = set(_SECTION_CLASS)
    for name in top:
        if name not in section_names:
            paths[name] = "SimulationConfig"
    for section, cls in _SECTION_CLASS.items():
        for name in by_class.get(cls, []):
            paths[f"{section}.{name}"] = cls
    return paths


# ---------------------------------------------------------------------------
# 判例⑩ site classifier (facts only)
# ---------------------------------------------------------------------------

def _chains(node: ast.AST):
    """Yield dotted attribute chains found anywhere under ``node``."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute):
            parts = _chain_parts(sub)
            if parts:
                yield parts


def _chain_parts(node: ast.AST):
    parts: List[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        parts.reverse()
        return parts
    return None


def _windows(parts: List[str]):
    for size in (3, 2):
        for i in range(0, len(parts) - size + 1):
            yield ".".join(parts[i:i + size])


def _callee_name(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _prefix_of(node: ast.AST) -> List[str]:
    if isinstance(node, ast.Attribute):
        for parts in _chains(node):
            return parts
    elif isinstance(node, ast.Name):
        return [node.id]
    return []


def _within(root: ast.AST, target: ast.AST) -> bool:
    for n in ast.walk(root):
        if n is target:
            return True
    return False


def _parent_map(tree: ast.Module) -> Dict[ast.AST, ast.AST]:
    par: Dict[ast.AST, ast.AST] = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            par[c] = n
    return par


def _func_map(tree: ast.Module) -> Dict[ast.AST, str]:
    """node -> innermost enclosing function name ('' at module level)."""
    m: Dict[ast.AST, str] = {}

    def visit(node: ast.AST, cur: str) -> None:
        for c in ast.iter_child_nodes(node):
            name = c.name if isinstance(
                c, (ast.FunctionDef, ast.AsyncFunctionDef)) else cur
            m[c] = name
            visit(c, name)

    m[tree] = ""
    visit(tree, "")
    return m


def config_field_paths() -> frozenset:
    """The set of valid config paths, MEMOISED (read-only use).

    ``_target_path`` runs per attribute node and only ever tests membership, so
    re-deriving the set each time was pure repetition. Returning a frozenset makes
    the read-only contract structural: a caller cannot mutate the shared value.
    """
    cached = _FIELD_PATHS_CACHE.get("v")
    if cached is None:
        cached = frozenset(config_fields())
        _FIELD_PATHS_CACHE["v"] = cached
    return cached


#: single-entry memo for config_field_paths().
_FIELD_PATHS_CACHE: Dict[str, frozenset] = {}


def _target_path(targets: List[ast.AST]) -> str:
    cfg_paths = config_field_paths()
    for t in targets:
        if isinstance(t, ast.Attribute):
            parts = _chain_parts(t)
            if parts:
                for w in _windows(parts):
                    if w in cfg_paths:
                        return w
    return ""


def _site_kind(attr: ast.Attribute, par: Dict[ast.AST, ast.AST],
               func_of: Dict[ast.AST, str]) -> Dict[str, Any]:
    fn = func_of.get(attr, "")
    node: ast.AST = attr
    p = par.get(node)
    while p is not None:
        if isinstance(p, ast.Call):
            args = list(p.args) + [k.value for k in p.keywords]
            if any(_within(a, attr) for a in args):
                callee = _callee_name(p.func)
                if callee in TRANSPARENT_COERCIONS:
                    # value flows outward -> keep climbing to the real call
                    node = p
                    p = par.get(node)
                    continue
                return {"kind": "arg", "callee": callee, "func": fn}
        if isinstance(p, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            val = getattr(p, "value", None)
            if val is not None and _within(val, attr):
                tgts = list(getattr(p, "targets", []))
                t = getattr(p, "target", None)
                if t is not None:
                    tgts.append(t)
                return {"kind": "assign", "target": _target_path(tgts), "func": fn}
        if isinstance(p, (ast.If, ast.While)) and _within(p.test, attr):
            return {"kind": "branch", "callee": "", "func": fn}
        if isinstance(p, ast.For) and _within(p.iter, attr):
            # iterating a config list drives per-item work (values flow through
            # the loop variable, which a static scan cannot trace)
            return {"kind": "iter", "callee": "", "func": fn}
        if isinstance(p, ast.comprehension) and _within(p.iter, attr):
            return {"kind": "iter", "callee": "", "func": fn}
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
            break
        node = p
        p = par.get(node)
    return {"kind": "read", "callee": "", "func": fn}


def _apply(kind: str, callee: str, func: str) -> bool:
    if func in NON_APPLY_CALLEES:
        return False
    if kind == "arg":
        return callee not in NON_APPLY_CALLEES
    if kind == "assign":
        # an assignment whose target is itself a config path is bookkeeping
        return callee == ""
    if kind == "iter":
        return True
    return False


def _section_prefixes(cfg_paths: Set[str]) -> Set[str]:
    """Valid config section names (first dotted component of any field)."""
    return {p.split(".", 1)[0] for p in cfg_paths if "." in p}


def _secondary_alias_env(tree: ast.Module, cfg_paths: Set[str]) -> Dict[str, List[str]]:
    """Resolve simple local aliases to config sections in a secondary consumer.

    Recognizes ``rc = getattr(cfg, "report", None)``, ``rc = cfg.report`` and
    simple copies/aliases of them.  Returns ``{local_name: [section, ...]}``.
    This is intentionally narrow (one section object per local, source-order
    assignments) and only called for modules in SECONDARY_CONSUMER_MODULES.
    """
    sections = _section_prefixes(cfg_paths)
    env: Dict[str, List[str]] = {}

    def _base_parts(node: ast.AST) -> Optional[List[str]]:
        if isinstance(node, ast.Name):
            return list(env[node.id]) if node.id in env else [node.id]
        if isinstance(node, ast.Attribute):
            parts = _chain_parts(node)
            if parts and parts[0] in env:
                return list(env[parts[0]]) + parts[1:]
            return list(parts) if parts else None
        if (isinstance(node, ast.Call) and _callee_name(node.func) == "getattr"
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)):
            base = _base_parts(node.args[0])
            return (base or []) + [node.args[1].value]
        return None

    def _section_of(parts: Optional[List[str]]) -> Optional[List[str]]:
        if not parts:
            return None
        for i in range(len(parts)):
            if parts[i] in sections:
                return parts[i:]
        return None

    assigns = [n for n in ast.walk(tree)
               if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None]
    assigns.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
    for node in assigns:
        sec = _section_of(_base_parts(node.value))
        if sec is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                env[target.id] = sec
    return env


def _collect_sites() -> Dict[str, List[Dict[str, Any]]]:
    cfg_paths = set(config_fields())
    sites: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_consumers = list(CONSUMER_MODULES) + [
        rel for rel in SECONDARY_CONSUMER_MODULES if rel not in CONSUMER_MODULES]
    for rel in all_consumers:
        path = ROOT / rel
        if not path.is_file():
            continue
        tree = _parse(path)
        par = _parent_map(tree)
        func_of = _func_map(tree)
        fname = path.name
        secondary = rel in SECONDARY_CONSUMER_MODULES
        alias_env = _secondary_alias_env(tree, cfg_paths) if secondary else {}

        def _resolved(parts: List[str], _env: Dict[str, List[str]] = alias_env) -> List[str]:
            if _env and parts and parts[0] in _env:
                return list(_env[parts[0]]) + parts[1:]
            return parts

        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                parts = _chain_parts(node)
                if not parts:
                    continue
                parts = _resolved(parts)
                info = _site_kind(node, par, func_of)
                for w in _windows(parts):
                    if w in cfg_paths:
                        sites[w].append({**info, "apply": _apply(
                            info["kind"], info.get("callee", ""), info["func"]),
                            "file": fname, "line": node.lineno})
                # top-level fields (no section prefix)
                if parts[-1] in cfg_paths and "." not in parts[-1]:
                    sites[parts[-1]].append({**info, "apply": _apply(
                        info["kind"], info.get("callee", ""), info["func"]),
                        "file": fname, "line": node.lineno})
            elif isinstance(node, ast.Call):
                callee = _callee_name(node.func)
                key = None
                prefix: List[str] = []
                if callee == "getattr" and len(node.args) >= 2:
                    key, prefix = node.args[1], _prefix_of(node.args[0])
                    if secondary and isinstance(node.args[0], (ast.Name, ast.Attribute)):
                        prefix = _resolved(prefix)
                elif callee == "get" and isinstance(node.func, ast.Attribute) \
                        and node.args:
                    key, prefix = node.args[0], _prefix_of(node.func.value)
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    for size in (2, 1):
                        for i in range(0, len(prefix) - size + 1):
                            p = ".".join(prefix[i:i + size]) + "." + key.value
                            if p in cfg_paths:
                                if callee == "getattr" and secondary:
                                    # Outer secondary consumers: literal getattr
                                    # participates in the normal value-flow
                                    # classifier (assign/arg/iter -> applied),
                                    # instead of the generic unknown bucket.
                                    flow = _site_kind(node, par, func_of)
                                    sites[p].append({
                                        "kind": flow["kind"],
                                        "apply": _apply(flow["kind"],
                                                        flow.get("callee", ""),
                                                        flow.get("func", "")),
                                        "callee": flow.get("callee", callee),
                                        "func": flow.get("func", func_of.get(node, "")),
                                        "file": fname, "line": node.lineno,
                                        "via": "getattr",
                                    })
                                else:
                                    kind = "dynamic" if callee == "getattr" else "read"
                                    sites[p].append({
                                        "kind": kind, "apply": False, "callee": callee,
                                        "func": func_of.get(node, ""),
                                        "file": fname, "line": node.lineno})
    return sites


def field_mapping() -> Dict[str, List[Dict[str, Any]]]:
    """{dotted_path: [site,...]} for every config field (判例⑩ fact layer)."""
    sites = _collect_sites()
    return {p: sites.get(p, []) for p in config_fields()}


def classify_status(sites: List[Dict[str, Any]]) -> str:
    """FACTS only (判例⑩): the reason-based refinement happens in field_status."""
    if any(s.get("apply") for s in sites):
        return "applied"
    if any(s.get("kind") == "dynamic" for s in sites):
        return "unknown"
    if sites:
        return "reference-only"
    return "dead"


def field_status() -> Dict[str, str]:
    """{dotted_path: applied|gate|reference-only|dead|reserved|unknown}.

    Precedence is fixed and each rule is explicit, so a field can never be
    silently double-classified:

      gate  (human)  >  reserved (预留 reason + zero sites)  >  reference-only
      >  unknown (dynamic-only)  >  dead (zero sites, no reason)
    """
    mapping = field_mapping()
    out: Dict[str, str] = {}
    for p in config_fields():
        if p in GATE_FIELDS:
            out[p] = "gate"
            continue
        st = classify_status(mapping.get(p, []))
        reason = str(NON_CONSUMED.get(p, ""))
        if st == "dead" and RESERVED_MARKER in reason:
            # 预留 reason + zero sites: a reserved interface, not dead acquisition
            out[p] = "reserved"
        else:
            out[p] = st
    return out


def reserved_fields() -> List[str]:
    """预留 interfaces (machine-derived: 预留 reason AND zero sites)."""
    return sorted(p for p, st in field_status().items() if st == "reserved")


def reference_only_fields() -> List[str]:
    """Fields with sites but no applying site (kept SEPARATE from dead)."""
    return sorted(p for p, st in field_status().items() if st == "reference-only")


def dead_fields() -> List[str]:
    """Fields with NO sites and NO reserved reason (the true dead set).

    ONE concept, ONE path: this is the same predicate the ``dead`` counter uses,
    so the list and the count can no longer disagree (the report used to list
    reference-only fields here while counting only dead ones).
    """
    return sorted(p for p, st in field_status().items() if st == "dead")


def unacknowledged_unknown() -> List[str]:
    """Dynamic-only fields not yet human-confirmed in :data:`DYNAMIC_APPLIED`."""
    st = field_status()
    return sorted(p for p, s in st.items()
                  if s == "unknown" and p not in DYNAMIC_APPLIED)


def stale_dynamic_applied() -> List[str]:
    """Entries in :data:`DYNAMIC_APPLIED` that are no longer dynamic-only.

    The symmetric half of :func:`stale_whitelist`: a registry entry whose field
    is now statically visible (or gone from the schema) is a stale
    acknowledgement and must be removed. Without this, the registry silently
    outlives its content - which is exactly what the getattr slice found (all
    four entries were already ``applied`` while the registry still claimed they
    were only reachable via getattr).
    """
    st = field_status()
    schema = set(config_fields())
    return sorted(p for p in DYNAMIC_APPLIED
                  if p not in schema or st.get(p) != "unknown")


def stale_whitelist() -> List[str]:
    """Whitelist entries that must NOT be in :data:`NON_CONSUMED`.

    Two failure modes, one predicate family:

      * the field is APPLIED again -> the whitelist entry is stale;
      * the field is no longer in the schema at all -> it belongs in
        :data:`REMOVED_KEYS`, not here (mix them and a deleted field keeps
        masquerading as an unconsumed one, which is how 9 entries survived).
    """
    st = field_status()
    schema = set(config_fields())
    out = [p for p in NON_CONSUMED if st.get(p) == "applied"
           and p not in APPLIED_NOTES]
    out += [p for p in NON_CONSUMED if p not in schema and p not in APPLIED_NOTES]
    out += [p for p in APPLIED_NOTES if p not in NON_CONSUMED]
    return sorted(set(out))


def applied_note_violations() -> List[str]:
    """``APPLIED_NOTES`` entries must actually be applied (the other side).

    Without this, moving an applied field's note into the exception registry and
    later un-applying it would leave a silent claim. Symmetric to
    :func:`stale_dynamic_applied`.
    """
    st = field_status()
    return sorted(p for p in APPLIED_NOTES if st.get(p) != "applied")


def gate_lock() -> List[str]:
    """Every ``GATE_FIELDS`` entry must still behave like a gate.

    A gate has NO apply site: only branching/read sites. CRITICAL: this reads
    ``classify_status`` (the facts layer) DIRECTLY and never ``field_status()``,
    because field_status short-circuits on GATE_FIELDS - a lock that read it
    would be checking its own answer (the self-reference trap). Three
    conditions, no exception registry:

      * the key must still exist in the schema;
      * its facts-layer status must be ``dead`` or ``reference-only``;
      * it must NOT be ``applied``.
    """
    fm = field_mapping()
    schema = set(config_fields())
    out: List[str] = []
    for key in GATE_FIELDS:
        if key not in schema:
            out.append(f"{key}: gate for a field that is no longer in the schema")
            continue
        facts = classify_status(fm.get(key, []))
        if facts not in ("dead", "reference-only"):
            out.append(f"{key}: facts-layer status is {facts!r}, so it is not a "
                       "branch-only gate (has an apply site or dynamic access)")
    return sorted(out)


def reserved_lock() -> List[str]:
    """Derived reserved set must EQUAL the frozen expectation (both ways).

    Not a count comparison: a count can agree while membership differs, and a
    count-only claim is a hypothesis, not evidence (键名级枚举才算证据).
    """
    derived = set(reserved_fields())
    return sorted(derived ^ RESERVED_EXPECTED)


def removed_key_violations() -> List[str]:
    """``REMOVED_KEYS`` hygiene: real removals, with reasons, actually gone."""
    schema = set(config_fields())
    bad: List[str] = []
    for k, reason in REMOVED_KEYS.items():
        if k in schema:
            bad.append(f"{k}: still in the schema -> not a removal (use NON_CONSUMED)")
        if not reason:
            bad.append(f"{k}: removal without a reason (the reason IS the record)")
        if k in NON_CONSUMED:
            bad.append(f"{k}: present in BOTH NON_CONSUMED and REMOVED_KEYS")
    return sorted(bad)


# ---------------------------------------------------------------------------
# Boundary spec-key lock: example YAML keys must be consumed by boundary.py
# ---------------------------------------------------------------------------

BOUNDARY_CONSUMED_KEYS = {
    "type", "gauge_pressure", "mach", "mach_number", "direction", "temperature",
    "turbulent_intensity", "turbulent_viscosity_ratio", "initial_gauge_pressure",
    "magnitude", "velocity", "heat_flux", "no_slip", "plane", "axis", "value",
    "prevent_reverse_flow", "backflow_turbulent_intensity",
    "backflow_turbulent_viscosity_ratio", "backflow_total_temperature",
}

BOUNDARY_REJECTED_KEYS = {"roughness", "roughness_height"}

BOUNDARY_ALLOWED_KEYS = BOUNDARY_CONSUMED_KEYS


def boundary_key_violations() -> List[Dict[str, str]]:
    """Keys in ``examples/*.yaml`` boundary specs outside the allowed set."""
    import yaml

    out: List[Dict[str, str]] = []
    ex = ROOT / "examples"
    if not ex.is_dir():
        return out
    for path in sorted(ex.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        bounds = ((data.get("boundary") or {}).get("boundaries")
                  or data.get("boundaries") or {})
        if not isinstance(bounds, dict):
            continue
        for zone, spec in bounds.items():
            if not isinstance(spec, dict):
                continue
            for key in spec:
                if key not in BOUNDARY_ALLOWED_KEYS:
                    out.append({"file": path.name, "zone": str(zone), "key": key})
    return out


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    st = field_status()
    mapping = field_mapping()
    # A3: dead list and dead count now come from the SAME predicate.
    dead = dead_fields()
    reserved = reserved_fields()
    reference_only = reference_only_fields()
    unknown = unacknowledged_unknown()
    stale_dynamic = stale_dynamic_applied()
    unlisted = [p for p in dead if p not in NON_CONSUMED]
    stale = stale_whitelist()
    reserved_diff = reserved_lock()
    removed_bad = removed_key_violations()
    gate_bad = gate_lock()
    note_bad = applied_note_violations()
    bkeys = boundary_key_violations()
    ok = (not unlisted and not unknown and not stale and not bkeys
          and not reserved_diff and not removed_bad and not stale_dynamic
          and not gate_bad and not note_bad)
    # NOTE: a local `STATES = (...)` used to shadow the module constant right here.
    # Two copies of one list, and the TEXT report read the module one while the JSON
    # report read the local one - so a category added to one and not the other would
    # have made the two reports disagree. That is the SECTIONS / _SECTION_CLASS defect
    # reproduced in the REPORT layer. The module constant is the single source now,
    # and a parity lock asserts the six categories are exactly it.

    if args.json:
        print(json.dumps({
            "summary": {k: sum(1 for v in st.values() if v == k)
                        for k in STATES},
            "status": st,
            "mapping": mapping,
            "dead": dead,
            "reference-only": reference_only,
            "reserved": reserved,
            "removed": sorted(REMOVED_KEYS),
            "unlisted": unlisted,
            "unacknowledged_unknown": unknown,
            "stale_dynamic_applied": stale_dynamic,
            "gate_lock": gate_bad,
            "applied_note_violations": note_bad,
            "stale": stale,
            "reserved_lock_diff": reserved_diff,
            "removed_key_violations": removed_bad,
            "boundary_key_violations": bkeys, "ok": ok,
        }, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    print("dead-config lock (判例⑩: 施加点 vs 引用点)")
    print(f"  config fields : {len(st)}")
    print("  status        : " + "  ".join(
        f"{k}={sum(1 for v in st.values() if v == k)}" for k in STATES))
    print(f"  not applied   : {len(dead) + len(reference_only) + len(reserved)}"
          f" (dead={len(dead)} + reference-only={len(reference_only)}"
          f" + reserved={len(reserved)})")
    for p in dead:
        print(f"    - {p:32s} [{st[p]:14s}] {NON_CONSUMED.get(p, '!! MISSING REASON !!')}")
    for p in reference_only:
        print(f"    - {p:32s} [{st[p]:14s}] {NON_CONSUMED.get(p, '!! MISSING REASON !!')}")
    for p in reserved:
        print(f"    - {p:32s} [{st[p]:14s}] {NON_CONSUMED.get(p, '!! MISSING REASON !!')}")
    print(f"  removed keys  : {len(REMOVED_KEYS)} (kept as deletion records; "
          "NOT unconsumed fields)")
    if unlisted:
        print("  FAIL unwhitelisted not-applied fields:")
        for p in unlisted:
            print(f"    - {p} [{st[p]}]")
    if unknown:
        print("  FAIL dynamic-only fields not acknowledged in DYNAMIC_APPLIED:")
        for p in unknown:
            print(f"    - {p}")
    if stale_dynamic:
        print("  FAIL stale DYNAMIC_APPLIED entries (no longer dynamic-only):")
        for p in stale_dynamic:
            print(f"    - {p} [{st.get(p, 'not in schema')}]")
    if gate_bad:
        print("  FAIL gate_lock: GATE_FIELDS entries that are not branch-only:")
        for p in gate_bad:
            print(f"    - {p}")
    if note_bad:
        print("  FAIL APPLIED_NOTES entries that are not applied:")
        for p in note_bad:
            print(f"    - {p}")
    if stale:
        print("  FAIL stale whitelist entries (now applied / no longer in schema):")
        for p in stale:
            print(f"    - {p}")
    if reserved_diff:
        print("  FAIL reserved set != frozen expectation (derived vs expected):")
        for p in reserved_diff:
            print(f"    - {p}")
    if removed_bad:
        print("  FAIL REMOVED_KEYS hygiene:")
        for p in removed_bad:
            print(f"    - {p}")
    if bkeys:
        print("  FAIL unknown boundary keys in examples:")
        for v in bkeys:
            print(f"    - {v['file']} {v['zone']}.{v['key']}")
    print("  RESULT:", "green" if ok else "red")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
