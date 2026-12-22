"""Parameter table derived from the repository's field classification.

Hard rules this module exists to enforce
    * the form only offers ``applied`` / ``gate`` fields - a field the repository calls ``dead`` must never
      be editable, and a ``reserved`` one must not look live;
    * enumerations come from ``cfdautopipe.config.enum_of(path)`` (the repository's own declaration), never
      from tuples invented here. The previous hand-written list said mesh engines were
      ``auto/prime/workbench`` while the repo says ``auto/fluent-meshing/ansys-meshing``;
    * an emptied number means "use the default", which is expressed by DELETING the key - writing ``None``
      into a required float made ``SimulationConfig.from_dict`` raise ``TypeError`` (measured at
      ``config.py:567``);
    * the draft dict is the only editable state; the YAML text is its serialisation.

Pure module: no NiceGUI import, so all of it is testable.
"""
from __future__ import annotations

import copy as _copy

from cfdautopipe.config import enum_of, normalize_config
from cfdautopipe.service.artifacts import yaml_with_header

from webui import fieldmap as _fieldmap

#: Boundary types the pipeline can actually apply (mirrors ``cfdautopipe.boundary.SUPPORTED``).
BC_TYPES = ("pressure-far-field", "velocity-inlet", "pressure-outlet", "wall", "symmetry")

#: Per-type boundary parameter widgets: type -> ordered [(key, label, kind, options)].
#: Keys are exactly the ones ``cfdautopipe/boundary.py`` reads for that type; anything else would be a
#: setting that "looks applied but is never read".
BOUNDARY_FIELDS = {
    "pressure-far-field": (
        ("gauge_pressure", "表压 (Pa)", "number", None),
        ("mach", "马赫数", "number", None),
        ("direction", "方向 (a b c)", "text", None),
        ("temperature", "温度 (K)", "number", None),
        ("turbulent_intensity", "湍流强度 (%)", "number", None),
    ),
    "velocity-inlet": (
        ("magnitude", "流速 (m/s)", "number", None),
        ("direction", "方向 (a b c)", "text", None),
        ("temperature", "温度 (K)", "number", None),
        ("turbulent_intensity", "湍流强度 (%)", "number", None),
    ),
    "pressure-outlet": (
        ("initial_gauge_pressure", "静压 (Pa)", "number", None),
        ("gauge_pressure", "表压 (Pa)", "number", None),
        ("temperature", "温度 (K)", "number", None),
        ("turbulent_intensity", "湍流强度 (%)", "number", None),
        ("turbulent_viscosity_ratio", "湍流粘度比", "number", None),
        ("prevent_reverse_flow", "防回流", "bool", None),
        ("backflow_turbulent_intensity", "回流通量强度 (%)", "number", None),
        ("backflow_turbulent_viscosity_ratio", "回流粘度比", "number", None),
        ("backflow_total_temperature", "回流总温 (K)", "number", None),
    ),
    "wall": (
        ("temperature", "温度 (K)", "number", None),
        ("heat_flux", "热流 (W/m²)", "number", None),
    ),
    "symmetry": (),
}


def boundary_fields(btype: str) -> list:
    """Widget specs for a boundary type; an unsupported type yields none (and the UI must refuse it)."""
    return [{"key": k, "label": lab, "kind": kind, "options": opts}
            for k, lab, kind, opts in BOUNDARY_FIELDS.get(str(btype), ())]


def cleanup_boundary_params(draft: dict, zone: str, new_type: str) -> tuple:
    """Drop parameters the new type does not read. Returns ``(draft, removed_keys)``.

    Switching velocity-inlet -> wall must delete ``magnitude``: leaving it behind means the YAML says the
    inlet velocity is set while the solver (a wall) never reads it - "设了但没用", the exact failure the
    operator cannot see.
    """
    bnd = dict(((draft or {}).get("boundary") or {}).get("boundaries") or {})
    spec = dict(bnd.get(zone) or {})
    allowed = {k for k, *_ in BOUNDARY_FIELDS.get(str(new_type), ())}
    removed = [k for k in spec if k != "type" and k not in allowed]
    for k in removed:
        spec.pop(k, None)
    spec["type"] = str(new_type)
    bnd[str(zone)] = spec
    out = dict(draft or {})
    out["boundary"] = {**(out.get("boundary") or {}), "boundaries": bnd}
    return out, removed


#: Section -> Chinese group label. Unknown sections fall back to their raw name.
SECTION_LABELS = {
    "": "基本",
    "boundary": "边界",
    "fluid": "流体",
    "physics": "物理（参考）",
    "mesh": "网格",
    "solve": "求解",
    "results": "结果",
    "geometry": "几何",
    "report": "报告",
}

#: Section order in the form; anything not listed goes last, alphabetically.
SECTION_ORDER = ("", "boundary", "mesh", "fluid", "solve", "results", "geometry", "report", "physics")

#: Human labels for the fields worth naming. Unlisted paths fall back to the raw path, never invented.
LABELS = {
    "": {"name": "配置名 name", "dimension": "维度", "case_file": "case 文件",
         "output_dir": "输出目录"},
    "boundary": {"boundaries": "边界表（见下）", "use_case_bcs": "沿用 case 的边界"},
    "fluid": {"model": "求解器", "time": "时间", "viscosity_model": "湍流模型",
              "density": "密度 (kg/m³)", "viscosity": "粘度 (kg/m·s)",
              "thermal_conductivity": "导热系数", "specific_heat": "比热",
              "energy": "能量方程", "operating_pressure": "操作压力 (Pa)",
              "gravity_enabled": "重力", "gravity": "重力矢量",
              "temperature": "温度 (K)（未接线）", "radiation": "辐射（未接线）",
              "radiation_model": "辐射模型（未接线）", "multiphase": "多相（未接线）"},
    "physics": {"mach": "马赫数（参考，不写入 Fluent）",
                "aoa_deg": "攻角（参考，不写入 Fluent）"},
    "mesh": {"engine": "网格引擎", "method": "网格方法", "level": "层级 level",
             "target_size": "目标尺寸", "growth_rate": "增长率", "domain_size": "域尺寸",
             "refinement": "面网格细化", "refinements": "局部细化",
             "inflation_layers": "边界层层数", "bl_first_height": "首层高度（units）",
             "bl_growth": "边界层增长率", "bl_walls": "边界层面 (bl_walls)",
             "bl_target_y_plus": "目标 y+", "quality_targets": "质量目标",
             "body_name_expr": "body 名", "stage_timeout_sec": "阶段超时 (s)"},
    "solve": {"max_iterations": "最大迭代", "parallel": "并行进程",
              "p_v_coupling": "压力-速度耦合", "monitors": "监测量",
              "convergence": "收敛判据", "transient_time_step": "时间步长",
              "autosave_every": "自动保存间隔", "restart_file": "重启文件",
              "stall_timeout_sec": "停滞超时 (s)"},
    "results": {"forces": "力输出区域", "moments": "力矩区域", "moment_center": "力矩中心",
                "fields": "导出物理量", "export_formats": "导出格式",
                "save_format": "case 保存格式", "reference": "参考值",
                "pressure_plane": "压力面", "contours": "云图",
                "force_zone_ids": "力 zone id"},
    "geometry": {"file": "几何文件", "units": "几何单位", "parametric": "参数化几何"},
    "report": {"auto": "自动报告", "format": "报告格式"},
}

#: Fields whose widget is a multi-select over a known set (or over the boundary table).
MULTI = {
    "results.forces": "boundaries",
    "results.moments": "boundaries",
    "mesh.bl_walls": "zones",
    "results.fields": "list",
    "results.export_formats": "enum",
    "mesh.quality_targets": "quality",
    "mesh.refinements": "text",
    "solve.monitors": "text",
}

#: Explicit option sets for list-valued fields whose enum the schema does not declare.
FIELD_OPTIONS = {
    # Only values the pipeline actually exports today; listing unsupported names would promise capability
    # the exporter does not have (the export step is export_plane_pressure).
    "results.fields": ["velocity", "pressure"],
}

#: One-line human explanation per field, shown behind a "?" next to the label.
FIELD_HELP = {
    "mesh.bl_walls": "下拉里是模型的全部 zone；已选中的是翼面壁面。边界层只贴在这些面上。",
    "mesh.quality_targets": "网格质量门槛：最小正交性 ≥ 0.1、最大偏斜 ≤ 0.85 是常用下限。",
    "mesh.inflation_layers": "边界层层数；0 表示不生成边界层。开启后必须选 bl_walls。",
    "mesh.bl_first_height": (
        "首层高度，单位 = geometry.units（mm 时 0.25 mm 填 0.25，不是 0.00025）。"
        "0.000257 在 mm 下只有 0.257 µm，会导致棱柱质量崩溃。"),
    "mesh.bl_target_y_plus": "目标 y+；用于推荐首层高度。与 bl_first_height 的单位换算不是同一字段。",
    "mesh.growth_rate": "体网格增长率，常用 1.1–1.3；越大网格越少、越容易不收敛。",
    "results.fields": "求解后导出的物理量；当前导出实现支持 velocity / pressure，仅影响后处理。",
    "boundary.use_case_bcs": "沿用 case 自带的边界类型；关闭时以本表为准。",
    "fluid.energy": "跨声速（Mach>0.3）必须开启，否则能量方程不求解。",
    "solve.max_iterations": "最大迭代步数；外流稳态常用 500–2000。",
}

#: Fields that need no control here: boundary table, dictionaries edited as YAML, or consequences.
SKIP = {"boundary.boundaries", "output_dir", "case_file", "geometry.file"}

#: Group label for a section.
#: ``MAP_ERROR`` is set when the classification could not be read; the form must then be read-only.


def _group(section: str) -> str:
    return SECTION_LABELS.get(section, section)


def _label(path: str) -> str:
    section, _, rest = path.partition(".")
    return (LABELS.get(section, {}) or {}).get(rest) or path


def _enum(path: str) -> list:
    """``enum_of`` for a path, tolerantly: top-level keys have no section and it raises KeyError."""
    try:
        return list(enum_of(path) or [])
    except Exception:  # noqa: BLE001 - a field without a declared enum is simply not an enum
        return []


def _kind(path: str, default_text: str):
    """Infer the widget kind. Enums always win: the repository declares them."""
    if path in MULTI:
        tag = MULTI[path]
        if tag == "enum":
            opts = _enum(path)
            return ("multiselect", opts) if opts else ("text", None)
        if tag == "list":
            return ("multiselect", list(FIELD_OPTIONS.get(path) or []))
        return (tag, None)
    opts = _enum(path)
    if opts:
        return "select", list(opts)
    d = str(default_text or "").strip()
    if d in ("True", "False"):
        return "bool", None
    if d in ("None", ""):
        return "text", None
    try:
        float(d)
        return "number", None
    except ValueError:
        return "text", None


def build(fmap=None, *, root=None):
    """Render-ready description of the form.

    Returns ``{"groups", "rows", "reserved", "reference", "error", "summary"}`` where ``rows`` is an
    ordered list of ``(group, label, path, kind, options)``.
    """
    try:
        fm = fmap or _fieldmap.load(root=root)
    except _fieldmap.FieldMapError as exc:
        return {"groups": [], "rows": [], "reserved": [], "reference": [],
                "error": str(exc), "summary": {}}

    sections = fm.by_section()
    order = [s for s in SECTION_ORDER if s in sections] + \
            sorted(s for s in sections if s not in SECTION_ORDER)
    rows, reserved, reference = [], [], []
    for section in order:
        group = _group(section)
        for path in sections[section]:
            if path in SKIP:
                continue
            status = fm.status_of(path)
            if status in _fieldmap.HIDDEN:
                continue
            label = _label(path)
            if status == "reserved":
                reserved.append((group, label, path))
                continue
            if status in ("reference-only", "unknown"):
                reference.append((group, label, path, status))
                continue
            kind, options = _kind(path, fm.default_of(path))
            if status == "gate":
                label = label + "（条件生效）"
            rows.append((group, label, path, kind, options))
    groups = []
    for row in rows:
        if row[0] not in groups:
            groups.append(row[0])
    statuses = {path: fm.status_of(path) for path in fm.entries}
    return {"groups": groups, "rows": rows, "reserved": reserved,
            "reference": reference, "error": "", "summary": _fieldmap.summary(fm),
            "statuses": statuses}


#: Module-level view so callers/tests can import the classic names. If the classification cannot be
#: read, ``SPECS`` is empty and ``MAP_ERROR`` explains why - the UI must then refuse to edit.
_BOOT = build()
SPECS = tuple(_BOOT["rows"])
GROUPS = tuple(_BOOT["groups"])
RESERVED = tuple(_BOOT["reserved"])
REFERENCE = tuple(_BOOT["reference"])
MAP_ERROR = _BOOT["error"]
FIELD_SUMMARY = _BOOT["summary"]
#: path -> applied/gate/reserved/... for the status badges in the form.
STATUSES = _BOOT["statuses"]

#: Consequences of the project/model choice: shown, not edited here.
READONLY = (
    ("输出", "输出目录", "output_dir"),
    ("输出", "case 文件", "case_file"),
    ("几何", "几何文件", "geometry.file"),
)


# ---------------------------------------------------------------------------
# draft access
# ---------------------------------------------------------------------------

def get_path(data: dict, path: str, default=None):
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def set_path(data: dict, path: str, value) -> dict:
    """Return a COPY with ``path`` set; the input dict is never mutated."""
    out = dict(data or {})
    parts = path.split(".")
    cur = out
    for part in parts[:-1]:
        nxt = cur.get(part)
        cur[part] = dict(nxt) if isinstance(nxt, dict) else {}
        cur = cur[part]
    cur[parts[-1]] = value
    return out


def delete_path(data: dict, path: str) -> dict:
    out = dict(data or {})
    parts = path.split(".")
    cur = out
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            return out
        cur[part] = dict(nxt)
        cur = cur[part]
    cur.pop(parts[-1], None)
    return out


def field_help(path: str) -> str:
    return str(FIELD_HELP.get(path) or "")


def coerce(kind: str, value):
    if kind == "number":
        if value in (None, ""):
            return None
        try:
            num = float(value)
        except (TypeError, ValueError):
            return None
        return int(num) if num.is_integer() else num
    if kind in ("multiselect", "zones", "boundaries"):
        if value is None:
            return []
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return list(value)
    if kind == "quality":
        if not isinstance(value, dict):
            return None
        out = {}
        for key in ("min_orthogonality", "max_skewness"):
            raw = value.get(key)
            try:
                num = float(raw)
            except (TypeError, ValueError):
                continue
            if 0.0 <= num <= 1.0:
                out[key] = num
        return out or None
    if kind == "bool":
        return bool(value)
    if value is None:
        return ""
    return str(value)


def set_field(draft: dict, path: str, kind: str, value) -> tuple:
    """Apply one widget value. Returns ``(draft, action)`` where action is set/deleted/unchanged.

    An empty NUMBER deletes the key so the dataclass default applies - writing None into a required
    float is what raised ``TypeError: float() argument must be a string or a real number, not 'NoneType'``
    inside ``SimulationConfig.from_dict``.
    """
    text = "" if value is None else str(value).strip()
    if kind == "number" and text == "":
        return delete_path(draft, path), "deleted"
    coerced = coerce(kind, value)
    if kind in ("number", "quality") and coerced is None:
        return draft, "invalid"
    if kind == "text" and isinstance(value, (dict, list)):
        # never turn a structure into its repr string (the results.reference bug)
        return draft, "invalid"
    return set_path(draft, path, coerced), "set"


# ---------------------------------------------------------------------------
# boundaries
# ---------------------------------------------------------------------------

def zone_options(zones, zone_types=None) -> list:
    out = []
    for z in zones or []:
        t = (zone_types or {}).get(z, "")
        out.append(f"{z} ({t})" if t else str(z))
    return out


def boundary_names(draft: dict) -> list:
    bnd = ((draft or {}).get("boundary") or {}).get("boundaries") or {}
    return list(bnd) if isinstance(bnd, dict) else []


def boundary_rows(draft: dict, zones=None, zone_types=None) -> list:
    bnd = ((draft or {}).get("boundary") or {}).get("boundaries") or {}
    known = {str(z) for z in (zones or [])}
    rows = []
    for name, spec in (bnd.items() if isinstance(bnd, dict) else []):
        spec = spec if isinstance(spec, dict) else {}
        btype = str(spec.get("type") or "")
        if name in known:
            source = "fluent" if (zone_types or {}).get(name) else "assumed"
        else:
            source = "not-in-model"
        rows.append({"name": str(name), "type": btype, "source": source,
                     "extra": {k: v for k, v in spec.items() if k != "type"}})
    return rows


def ensure_boundaries(draft: dict, zones, zone_types=None) -> tuple:
    out = dict(draft or {})
    bnd = dict(((out.get("boundary") or {}).get("boundaries") or {}))
    added = []
    for z in zones or []:
        if z in bnd:
            continue
        family = str((zone_types or {}).get(z) or "").strip()
        if family in BC_TYPES:
            btype = family
        elif "sym" in str(z).lower():
            # measured: sym-1/sym-2 ended up as walls and blocked the span; the name is the declaration
            btype = "symmetry"
        else:
            btype = "wall"
        bnd[z] = {"type": btype}
        added.append(z)
    out["boundary"] = {**(out.get("boundary") or {}), "boundaries": bnd}
    return out, added


def apply_boundary(draft: dict, name: str, btype: str) -> dict:
    out = dict(draft or {})
    bnd = dict(((out.get("boundary") or {}).get("boundaries") or {}))
    spec = dict(bnd.get(name) or {})
    old = str(spec.get("type") or "")
    spec["type"] = str(btype)
    if old and old != spec["type"]:
        # Parameters that belonged to the previous type must go: leaving them behind makes a setting
        # look applied when the new type never reads it.
        for key in list(spec):
            if key != "type" and key not in TYPE_PARAMS.get(spec["type"], ()):
                spec.pop(key, None)
    bnd[name] = spec
    out["boundary"] = {**(out.get("boundary") or {}), "boundaries": bnd}
    return out


def rename_boundary(draft: dict, old: str, new: str) -> tuple:
    """Rename one boundary, keeping its params and results refs. Returns ``(draft, error)``.

    Nothing is invented: an unknown old name or a colliding new name is refused with a message.
    """
    old, new = str(old or "").strip(), str(new or "").strip()
    if not new:
        return draft, "新名字不能为空"
    if new in ("*", "?", "zone", "<zone>"):
        return draft, f"名字不能是占位符：{new}"
    out = _copy.deepcopy(draft or {})
    bnd = ((out.get("boundary") or {}).get("boundaries") or {})
    if old not in bnd:
        return draft, f"边界 {old} 不存在"
    if new in bnd:
        return draft, f"边界 {new} 已存在"
    bnd[new] = bnd.pop(old)
    out["boundary"] = {**(out.get("boundary") or {}), "boundaries": bnd}
    out = rename_boundary_refs(out, old, new)
    return out, ""


def remove_boundary(draft: dict, name: str) -> dict:
    out = dict(draft or {})
    bnd = dict(((out.get("boundary") or {}).get("boundaries") or {}))
    bnd.pop(name, None)
    out["boundary"] = {**(out.get("boundary") or {}), "boundaries": bnd}
    return out


def rename_boundary_refs(draft: dict, old: str, new: str) -> dict:
    out = dict(draft or {})
    res = dict(out.get("results") or {})
    for key in ("forces", "moments"):
        vals = res.get(key)
        if isinstance(vals, list):
            res[key] = [new if str(v) == str(old) else v for v in vals]
    out["results"] = res
    return out


#: Parameter keys each boundary type actually consumes (from cfdautopipe/boundary.py).
TYPE_PARAMS = {
    "pressure-far-field": ("gauge_pressure", "mach", "direction", "temperature",
                           "turbulent_intensity"),
    "velocity-inlet": ("magnitude", "direction", "temperature", "turbulent_intensity"),
    "pressure-outlet": ("initial_gauge_pressure", "gauge_pressure", "temperature",
                        "turbulent_intensity", "turbulent_viscosity_ratio",
                        "prevent_reverse_flow", "backflow_turbulent_intensity",
                        "backflow_turbulent_viscosity_ratio", "backflow_total_temperature"),
    "wall": ("temperature", "heat_flux"),
    "symmetry": (),
}


def type_params(btype: str) -> list:
    return list(TYPE_PARAMS.get(str(btype), ()))


# ---------------------------------------------------------------------------
# serialisation
# ---------------------------------------------------------------------------

def serialize(draft: dict) -> str:
    return yaml_with_header(prune_defaults(normalize_config(dict(draft or {}))))


def parse(text: str) -> tuple:
    import yaml

    try:
        data = yaml.safe_load(text or "") or {}
    except Exception as exc:  # noqa: BLE001
        return {}, f"{type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return {}, "顶层不是映射"
    return data, ""


# ---------------------------------------------------------------------------
# agent review (local rules, no LLM)
# ---------------------------------------------------------------------------

def agent_review(draft: dict, zones=None, zone_types=None) -> list:
    """Problems worth a chat message, each with a LOCAL fix. No AI call, so it works without a key.

    This is deliberately narrow: only issues whose fix is mechanical and safe. Anything needing judgement
    stays in the issue list for the human.
    """
    out = []
    known = [str(z) for z in (zones or [])]
    known_set = set(known)
    bnd = ((draft or {}).get("boundary") or {}).get("boundaries") or {}
    if isinstance(bnd, dict):
        for name, spec in bnd.items():
            btype = str((spec or {}).get("type") or "")
            if btype and btype not in BC_TYPES:
                out.append({"level": "ERROR", "code": "boundary.type_unsupported",
                            "message": f"边界 {name} 的类型 {btype} 不在可执行的 5 类里，运行时会跳过它。",
                            "fix": {"kind": "boundary_type", "zone": str(name),
                                    "value": "wall"}})
    res = (draft or {}).get("results") or {}
    for key in ("forces", "moments"):
        for zone in (res.get(key) or []):
            if known_set and str(zone) not in known_set:
                guess = suggest_zone_fix(str(zone), known)
                out.append({"level": "ERROR", "code": f"results.{key}_unknown_zone",
                            "message": (f"{key} 指向了不存在的边界 {zone}"
                                        + (f"，最接近的是 {guess}" if guess else "")),
                            "fix": ({"kind": "rename_refs", "old": str(zone),
                                     "new": guess} if guess else None)})
    return out


def apply_review_fix(draft: dict, fix: dict) -> tuple:
    """Apply one review fix. Returns ``(draft, message)``; an unusable fix changes nothing."""
    kind = str((fix or {}).get("kind") or "")
    if kind == "rename_refs":
        old, new = str(fix.get("old") or ""), str(fix.get("new") or "")
        if not old or not new:
            return dict(draft or {}), "无法修正：缺少目标名字"
        return rename_boundary_refs(draft, old, new), f"已把 {old} 改为 {new}"
    if kind == "boundary_type":
        zone, value = str(fix.get("zone") or ""), str(fix.get("value") or "wall")
        out, removed = cleanup_boundary_params(draft, zone, value)
        msg = f"已把边界 {zone} 的类型改为 {value}"
        if removed:
            msg += f"（删除了不适用的旧参数：{', '.join(removed)}）"
        return out, msg
    return dict(draft or {}), "无法修正：未知的修正类型"


def suggest_zone_fix(name: str, known) -> str:
    """The most plausible zone name for ``name``, or ``""`` when nothing is close."""
    import difflib

    cands = [str(k) for k in (known or [])]
    if not cands:
        return ""
    hits = difflib.get_close_matches(str(name), cands, n=1, cutoff=0.6)
    if hits:
        return hits[0]
    tail = str(name).split("-")[-1]
    for cand in cands:
        if cand.endswith(tail) or cand.split("-")[-1] == tail:
            return cand
    return ""


def default_mesh(target_size=None, bl_walls=None) -> dict:
    """A legal starter mesh: enums from the repository, values a reviewer can defend.

    Why a default exists: an empty ``mesh`` block is not "no opinion", it is "cannot run" - the engine and
    method are what the auto-mesh chain reads. These are deliberately conservative (auto engine/method,
    medium level, 1.2 growth, 10 inflation layers, y+ target 1) and every one of them is visible in the form.
    """
    return {
        "engine": "auto",
        "method": "auto",
        "level": "medium",
        "growth_rate": 1.2,
        "domain_size": None,
        "target_size": target_size,
        "inflation_layers": 10,
        "bl_first_height": None,
        "bl_growth": 1.2,
        "bl_target_y_plus": 1.0,
        "bl_walls": list(bl_walls or []),
        "quality_targets": {"min_orthogonality": 0.1, "max_skewness": 0.85},
    }


def widget_options(kind: str, draft: dict, zones, current) -> tuple:
    """``(options, unknown)`` for a zones/boundaries multiselect.

    zones  -> the extracted zone names; boundaries -> the current boundary table; other kinds -> no options.
    ``unknown`` lists configured names that are NOT in the model, so the UI can say so instead of silently
    dropping them (a name that survives in YAML but never appears in a dropdown is exactly "half wired").
    """
    if kind == "zones":
        options = [str(z) for z in (zones or [])]
    elif kind == "boundaries":
        options = [str(n) for n in boundary_names(draft or {})]
    else:
        return [], []
    cur = [str(v) for v in (current or [])]
    return options, [v for v in cur if v not in options]


def map_plan_config(cfg: dict, zones=None) -> tuple:
    """Copy reserved ``physics.mach/aoa_deg`` into the APPLIED far-field spec.

    Measured: a plan writes ``physics.mach: 0.8`` (reserved, address-only) while the solver reads
    ``boundary.boundaries.<farfield>.mach``; the UI then shows neither, and the run would ignore it.
    Returns ``(config, notes)``; an existing boundary value is never overwritten.
    """
    out = _copy.deepcopy(cfg or {})
    notes = []
    ph = out.get("physics") or {}
    mach, aoa = ph.get("mach"), ph.get("aoa_deg")
    if mach is None and aoa is None:
        return out, notes
    bnd = (out.get("boundary") or {}).get("boundaries") or {}
    target = None
    for name, spec in bnd.items():
        if isinstance(spec, dict) and str(spec.get("type")) == "pressure-far-field":
            target = (name, spec)
            break
    if target is None:
        for name, spec in bnd.items():
            if "farfield" in str(name).lower() or "far-field" in str(name).lower():
                target = (name, spec if isinstance(spec, dict) else {})
                if not isinstance(spec, dict):
                    bnd[name] = target[1]
                break
    if target is None:
        notes.append("[提示] 计划里的 mach/aoa 无处写入：没有 pressure-far-field 边界"
                     "（先提取边界，或新增一个远场边界）")
        return out, notes
    name, spec = target
    _turb = ph.get("turbulence")
    _model = (_turb if isinstance(_turb, str)
              else (_turb or {}).get("model") if isinstance(_turb, dict) else "")
    if _model:
        from cfdautopipe.config import enum_of

        _fluid = out.setdefault("fluid", {})
        _cur = str(_fluid.get("viscosity_model") or "")
        if _cur in ("", "laminar") and str(_model) in enum_of("fluid.viscosity_model"):
            _fluid["viscosity_model"] = str(_model)
            notes.append(f"[映射] physics.turbulence {_model} → fluid.viscosity_model"
                         "（physics 为 reserved，生效字段在 fluid）")
    if mach is not None and spec.get("mach") is None:
        spec["mach"] = float(mach)
        notes.append(f"[映射] physics.mach {mach} → boundary.boundaries.{name}.mach"
                     "（physics 为 reserved，不驱动求解）")
    if aoa is not None and spec.get("aoa_deg") is None:
        spec["aoa_deg"] = float(aoa)
        notes.append(f"[映射] physics.aoa_deg {aoa} → boundary.boundaries.{name}.aoa_deg")
    return out, notes


def prune_defaults(node):
    """Drop empty values for YAML output only: None / '' / [] / {} are removed, False and 0 are kept.

    ``normalize_config`` fills EVERY schema default, so the preview showed ``material.name: ''`` and dozens of
    ``null`` lines even when a plan set only a few values - the YAML looked unrelated to the plan.
    """
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            pruned = prune_defaults(value)
            if pruned is None:
                continue
            if isinstance(pruned, str) and pruned == "":
                continue
            if isinstance(pruned, (list, dict)) and len(pruned) == 0:
                continue
            out[key] = pruned
        return out
    if isinstance(node, list):
        return [prune_defaults(item) for item in node]
    return node


_DICT_PATHS = ("mesh.quality_targets", "mesh.refinement", "results.reference",
               "results.contours", "results.pressure_plane", "fluid.custom",
               "solve.convergence", "solve.urf", "geometry.parametric")


def coerce_types(draft: dict) -> tuple:
    """Normalise JSON-typed values the LLM writes as strings.

    Measured in a real saved YAML: ``mesh.bl_target_y_plus: '1.0'`` (quoted number, breaks the numeric
    widget) and ``results.reference`` held the Python repr of a dict as one string. Returns
    ``(draft, fixes)``; unparseable values are left for the validator to report.
    """
    import ast as _ast

    out = _copy.deepcopy(draft or {})
    fixes = []
    _NUMERIC_EXTRA = ("mesh.bl_target_y_plus", "mesh.bl_first_height")
    for _group, _label, path, kind, _opts in SPECS:
        if kind != "number" and path not in _NUMERIC_EXTRA:
            continue
        value = get_path(out, path)
        if isinstance(value, str) and value.strip():
            try:
                out = set_path(out, path, float(value))
                fixes.append(f"{path}: str→number")
            except ValueError:
                pass
    for path in _DICT_PATHS:
        value = get_path(out, path)
        if isinstance(value, str) and value.strip():
            parsed = None
            try:
                parsed = _ast.literal_eval(value)
            except (ValueError, SyntaxError):
                try:
                    import yaml as _yaml

                    parsed = _yaml.safe_load(value)
                except Exception:  # noqa: BLE001
                    parsed = None
            if isinstance(parsed, dict):
                out = set_path(out, path, parsed)
                fixes.append(f"{path}: str→dict")
    return out, fixes


def match_names(names, pattern: str) -> list:
    """Filter boundary names with a glob (``origin-sym*``), a regex (``^wing``) or a plain substring.

    Order is preserved so the table is stable; an empty pattern or ``*`` matches everything.
    """
    import fnmatch
    import re as _re

    pat = str(pattern or "").strip()
    out = []
    if not pat or pat == "*":
        return [str(n) for n in (names or [])]
    looks_regex = any(ch in pat for ch in "^$(){}|+\\")
    has_wildcard = any(ch in pat for ch in "*?[")
    for name in names or []:
        name = str(name)
        hit = False
        if looks_regex:
            try:
                hit = _re.search(pat, name) is not None
            except _re.error:
                hit = False
        if not hit:
            hit = fnmatch.fnmatchcase(name, pat)
        if not hit and not has_wildcard and not looks_regex:
            hit = pat.lower() in name.lower()
        if hit:
            out.append(name)
    return out


def batch_update_types(boundaries: dict, target_names, new_type: str) -> tuple:
    """Set ``type`` on the given boundaries, preserving every other key.

    Returns ``(new_boundaries, log)``. A name that is absent is skipped (no invented rows); an unchanged type is
    skipped and logged. Nothing here touches the draft of the caller - it returns a new dict.
    """
    out = _copy.deepcopy(boundaries or {})
    log = []
    new_type = str(new_type or "").strip()
    for name in target_names or []:
        name = str(name)
        spec = out.get(name)
        if not isinstance(spec, dict):
            log.append(f"{name}: 不存在（跳过）")
            continue
        old = str(spec.get("type") or "")
        if old == new_type:
            log.append(f"{name}: 已是 {new_type}（跳过）")
            continue
        spec["type"] = new_type
        log.append(f"{name}: {old or '(空)'} → {new_type}")
    return out, log


def project_from_yaml_path(yaml_path, projects_root=None) -> str:
    """``projects/<name>/yaml/x.yaml`` -> the project directory, else "".

    Measured: a YAML loaded from the project tree could not be saved after a reload because
    ``state["project_path"]`` was empty and the operator was told "YAML 属于项目" with no way forward.
    """
    from pathlib import Path as _P

    if not yaml_path:
        return ""
    p = _P(str(yaml_path)).resolve()
    parts = p.parts
    if "projects" in parts:
        i = parts.index("projects")
        if i + 2 < len(parts) and parts[i + 2] in ("yaml", "runs", "inputs"):
            return str(_P(*parts[: i + 2]))
    return ""


def resolve_draft_paths(draft: dict, bases=None) -> tuple:
    """Make geometry.file / case_file absolute when the YAML stored a relative path.

    Measured: a YAML with ``geometry.file: airfoil.scdoc`` reached the mesher as-is -> "geometry not found:
    airfoil.scdoc", regardless of how many boundaries were extracted. Returns ``(draft, notes)``; a path that
    cannot be resolved from any base is left unchanged (and the caller must say so).
    """
    from pathlib import Path as _P

    out = _copy.deepcopy(draft or {})
    notes = []
    search = [_P(str(b)) for b in (bases or []) if b]
    for key in ("geometry.file", "case_file"):
        value = get_path(out, key)
        if not value:
            continue
        raw = _P(str(value))
        if raw.is_absolute():
            if raw.is_file():
                continue
            notes.append(f"{key} 指向的文件不存在：{raw}")
            continue
        for base in search:
            cand = (base / raw).resolve()
            if cand.is_file():
                out = set_path(out, key, str(cand))
                notes.append(f"{key}: {value} → {cand}")
                break
        else:
            if key == "geometry.file":
                notes.append(f"{key} 是相对路径且未找到：{value}")
            # case_file may legitimately point at a mesh that will be generated later: stay quiet
    return out, notes


def convert_length(value, src_unit: str, dst_unit: str) -> float:
    """Convert a length between geometry units (mm/cm/m/in). Pure and exact."""
    factors = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "inch": 0.0254}
    src = factors.get(str(src_unit).lower())
    dst = factors.get(str(dst_unit).lower())
    if not src or not dst:
        raise ValueError(f"unsupported length units: {src_unit!r} -> {dst_unit!r}")
    return float(value) * src / dst
