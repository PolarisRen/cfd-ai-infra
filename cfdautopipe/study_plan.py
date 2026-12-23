"""Deterministic offline study-plan / case-matrix builder for route B P0.

The module is pure Python data orchestration:

* input: a user goal (requested outputs + factors), optional mesh manifest
  (``MeshInventory`` / mapping / YAML file), optional explicit zone bindings,
  optional user-supplied mesh variants (already-deflected meshes), reference
  data and flow values;
* output: a JSON-serialisable, compact, reviewable ``plan`` with a stable
  ``plan_hash``, explicit ``questions`` / ``assumptions`` and deterministic
  ``cases``;
* no Fluent launch, no solver call, no report writing and no auto execution.

Only dimensions actually modeled by the current solver configuration are
expanded: Mach, alpha (deg) and delta via an explicitly declared user mesh
variant.  Beta and spin/rates are not modeled: requesting them yields
structured ``needs_input`` questions and no fabricated condition (null /
NOT_RUN).  Outputs requiring stability/control derivatives are declared as
postprocessor outputs with status NOT_RUN; formulas never enter solver YAML.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe.mesh_contract import (
    DEFAULT_REQUIRED_ROLES,
    MeshInventory,
    ZoneBinding,
    bind_roles,
    canonical_json,
    file_fingerprint,
    mesh_inventory_from_source,
    sha256_canonical,
)

PLAN_VERSION = "1.0"
STUDY_SCHEMA_VERSION = "1.0"
DEFAULT_TEMPLATE_ID = "steady_aero_study"
DEFAULT_ANALYSIS_TYPE = "steady_aero_study"

HASH_EXCLUDED_KEYS = frozenset({"plan_hash", "created_at", "review", "validation"})
PLAN_ID_EXCLUDED_KEYS = frozenset({
    "plan_id", "plan_hash", "created_at", "review", "validation",
})

SUPPORTED_FACTORS: Tuple[str, ...] = ("mach", "alpha_deg", "delta_deg",
                                      "mesh_variant_key")

FACTOR_ALIASES: Dict[str, str] = {
    "mach": "mach",
    "mach_number": "mach",
    "mach_numbers": "mach",
    "alpha": "alpha_deg",
    "alphas": "alpha_deg",
    "alpha_deg": "alpha_deg",
    "aoa": "alpha_deg",
    "aoa_deg": "alpha_deg",
    "delta": "delta_deg",
    "deltas": "delta_deg",
    "delta_deg": "delta_deg",
    "mesh_variant": "mesh_variant_key",
    "mesh_variant_key": "mesh_variant_key",
    "mesh_variant_keys": "mesh_variant_key",
    "variant": "mesh_variant_key",
    "variants": "mesh_variant_key",
    "beta": "beta_deg",
    "betas": "beta_deg",
    "beta_deg": "beta_deg",
    "side_slip": "beta_deg",
    "sideslip": "beta_deg",
    "sideslip_deg": "beta_deg",
    "spin": "spin",
    "spin_rate": "spin",
    "spin_rpm": "spin",
    "roll_rate": "roll_rate",
    "pitch_rate": "pitch_rate",
    "yaw_rate": "yaw_rate",
    "rudder_deg": "rudder_deg",
    "aileron_deg": "aileron_deg",
    "elevator_deg": "elevator_deg",
}

#: factors known to be unsupported by the current solver/config model
UNMODELED_FACTORS: Dict[str, str] = {
    "beta_deg": "sideslip beta is not modeled by the current solver configuration",
    "spin": "spin / rotational-rate flow is not modeled by the current solver configuration",
    "roll_rate": "body rates / dynamics are not modeled by the current steady solver configuration",
    "pitch_rate": "body rates / dynamics are not modeled by the current steady solver configuration",
    "yaw_rate": "body rates / dynamics are not modeled by the current steady solver configuration",
    "rudder_deg": "rudder deflection has no independent solver dimension; delta only via user mesh_variant_key",
    "aileron_deg": "aileron deflection has no independent solver dimension; delta only via user mesh_variant_key",
    "elevator_deg": "elevator deflection has no independent solver dimension; delta only via user mesh_variant_key",
}

OUTPUT_REGISTRY: Dict[str, Dict[str, Any]] = {
    "CL": {
        "aliases": ["cl", "lift_coefficient"],
        "owner": "solver_snapshot_or_postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "flow.velocity_m_s", "flow.density_kg_m3"],
    },
    "CD": {
        "aliases": ["cd", "drag_coefficient"],
        "owner": "solver_snapshot_or_postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "flow.velocity_m_s", "flow.density_kg_m3"],
    },
    "CY": {
        "aliases": ["cy", "side_force_coefficient", "side_coefficient"],
        "owner": "postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "flow.velocity_m_s", "flow.density_kg_m3"],
    },
    "C_roll": {
        "aliases": ["Cl", "C_l", "roll_moment", "rolling_moment",
                    "roll_moment_coefficient", "rolling_moment_coefficient"],
        "owner": "postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3"],
    },
    "C_pitch": {
        "aliases": ["Cm", "C_m", "pitch_moment", "pitching_moment",
                    "pitch_moment_coefficient", "pitching_moment_coefficient"],
        "owner": "postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3"],
    },
    "C_yaw": {
        "aliases": ["Cn", "C_n", "yaw_moment", "yawing_moment",
                    "yaw_moment_coefficient", "yawing_moment_coefficient"],
        "owner": "postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3"],
    },
    "static_margin": {
        "aliases": ["SM", "SM_d", "static_stability_margin"],
        "owner": "postprocessor",
        "unit": "1",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3", "alpha_sweep"],
    },
    "center_of_pressure": {
        "aliases": ["x_CP", "x_cp", "center_of_pressure", "centre_of_pressure"],
        "owner": "postprocessor",
        "unit": "m",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3", "alpha_sweep"],
    },
    "neutral_point": {
        "aliases": ["x_NP", "x_np", "neutral_point"],
        "owner": "postprocessor",
        "unit": "m",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3", "alpha_sweep"],
    },
    "trim_deflection": {
        "aliases": ["delta_trim", "delta_trim_deg", "trim_deflection"],
        "owner": "postprocessor",
        "unit": "deg",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3", "delta_variants"],
    },
    "static_stability": {
        "aliases": ["static_stability", "静稳定性"],
        "owner": "postprocessor",
        "unit": "mixed",
        "needs": ["reference.S_ref_m2", "reference.d_ref_m",
                  "reference.moment_center", "flow.velocity_m_s",
                  "flow.density_kg_m3", "alpha_sweep"],
    },
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_name(value: Any, default: str = "study") -> str:
    text = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or default)).strip("_")
    return text[:48] or default


def _finite_num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _jsonable_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable_copy(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _canonical_output(name: str) -> Optional[str]:
    raw = str(name).strip()
    if not raw:
        return None
    if raw in OUTPUT_REGISTRY:
        return raw
    for cid, meta in OUTPUT_REGISTRY.items():
        if raw in (meta.get("aliases") or []):
            return cid
    low = raw.casefold()
    hits = []
    for cid, meta in OUTPUT_REGISTRY.items():
        names = [cid] + list(meta.get("aliases") or [])
        if any(low == str(x).casefold() for x in names):
            hits.append(cid)
    hits = sorted(set(hits))
    return hits[0] if len(hits) == 1 else None


def _factor_key(raw: Any) -> str:
    text = str(raw or "").strip()
    low = text.casefold()
    return FACTOR_ALIASES.get(low, text)


def _fmt_number(value: Optional[float]) -> str:
    if value is None:
        return "unknown"
    text = f"{float(value):g}"
    return text.replace("-", "m").replace(".", "p")


def _normalize_axes(raw_axes: Any) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    raw = raw_axes if isinstance(raw_axes, Mapping) else {}
    defaults = {"lift_axis": "y", "drag_axis": "x", "moment_axis": "z"}
    out: Dict[str, Any] = {}
    issues: List[Dict[str, Any]] = []
    for key, default in defaults.items():
        val = raw.get(key)
        if val is None:
            val = default
        text = str(val).strip().lower()
        if text not in ("x", "y", "z"):
            issues.append({
                "id": f"study.axes.{key}.invalid",
                "kind": "invalid_axis",
                "field": f"axes.{key}",
                "prompt": f"axes.{key} 必须是 x/y/z，收到 {val!r}",
                "why": "现有求解器/config 只接受 x/y/z 轴选择；不会猜测坐标轴。",
                "required": True,
                "required_for": ["solver_yaml", "reference"],
            })
            text = default
        out[key] = text
    for extra in ("body_x_aft", "normal_axis", "side_axis",
                  "pitch_moment_axis", "alpha_plane", "coordinate_system"):
        if extra in raw and raw[extra] is not None:
            out[extra] = _jsonable_copy(raw[extra])
    out["assumption_defaults"] = not any(k in raw for k in defaults)
    return out, issues


def _normalize_reference(raw_ref: Any, axes: Mapping[str, Any]
                         ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    ref = dict(raw_ref) if isinstance(raw_ref, Mapping) else {}
    issues: List[Dict[str, Any]] = []

    def pick(*keys: str) -> Any:
        for k in keys:
            if k in ref and ref[k] is not None:
                return ref[k]
        return None

    def positive(key: str, *aliases: str) -> Optional[float]:
        raw = pick(key, *aliases)
        if raw is None:
            issues.append({
                "id": f"study.reference.{key}.missing",
                "kind": "missing_reference",
                "field": f"reference.{key}",
                "prompt": f"请提供 reference.{key}（正有限数值）；不会使用默认 1.0/0。",
                "why": "系数/力矩/CP/稳定性派生需要显式参考量，缺失时保持 null/NOT_RUN。",
                "required": True,
                "required_for": ["outputs", "solver_yaml"],
            })
            return None
        f = _finite_num(raw)
        if f is None or f <= 0:
            issues.append({
                "id": f"study.reference.{key}.invalid",
                "kind": "invalid_reference",
                "field": f"reference.{key}",
                "prompt": f"reference.{key} 必须是正有限数值，收到 {raw!r}",
                "why": "拒绝伪造/默认参考量。",
                "required": True,
                "required_for": ["outputs", "solver_yaml"],
            })
            return None
        return f

    s_ref = positive("S_ref_m2", "S_ref", "area")
    d_ref = positive("d_ref_m", "d_ref", "L_ref_moment", "length")
    raw_center = pick("moment_center", "center", "moment_center_m")
    center = None
    if raw_center is not None:
        if isinstance(raw_center, (list, tuple)) and len(raw_center) == 3:
            vals = [_finite_num(x) for x in raw_center]
            if all(x is not None for x in vals):
                center = [float(x) for x in vals]  # type: ignore[arg-type]
        if center is None:
            issues.append({
                "id": "study.reference.moment_center.invalid",
                "kind": "invalid_reference",
                "field": "reference.moment_center",
                "prompt": "reference.moment_center 必须是 3 个有限数值 [x,y,z]",
                "why": "力矩系数/CP 需要真实矩心；不会用 0 向量顶替。",
                "required": True,
                "required_for": ["outputs", "solver_yaml"],
            })
    semantic = pick("moment_center_semantic")
    semantic_txt = str(semantic) if semantic is not None else "unknown"
    if semantic_txt not in ("CG", "reference", "other", "nose", "unknown"):
        semantic_txt = "unknown"
    x_cg = _finite_num(pick("x_cg_m"))
    x_ref = _finite_num(pick("x_ref_m"))
    out = {
        "S_ref_m2": s_ref,
        "d_ref_m": d_ref,
        "moment_center": center,
        "moment_center_semantic": semantic_txt,
        "x_cg_m": x_cg,
        "x_ref_m": x_ref,
        "axes": dict(axes),
        "units": {"S_ref": "m^2", "d_ref": "m", "moment_center": "m"},
        "sign_status": "pending",
    }
    return out, issues


def _normalize_flow(raw_flow: Any, raw_ref: Any
                    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    flow = dict(raw_flow) if isinstance(raw_flow, Mapping) else {}
    ref = dict(raw_ref) if isinstance(raw_ref, Mapping) else {}
    issues: List[Dict[str, Any]] = []

    def pick_many(sources: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> Any:
        for src in sources:
            for k in keys:
                if k in src and src[k] is not None:
                    return src[k]
        return None

    def positive_field(field: str, keys: Sequence[str], required: bool = True) -> Optional[float]:
        raw = pick_many([flow, ref], keys)
        if raw is None:
            if required:
                issues.append({
                    "id": f"study.flow.{field}.missing",
                    "kind": "missing_flow",
                    "field": f"flow.{field}",
                    "prompt": f"请提供 flow.{field}（正有限数值）；不会按大气关系猜测。",
                    "why": "系数 q 需要真实来流速度与密度；缺失时保持 null/NOT_RUN。",
                    "required": True,
                    "required_for": ["outputs", "solver_yaml"],
                })
            return None
        f = _finite_num(raw)
        if f is None or f <= 0:
            if required:
                issues.append({
                    "id": f"study.flow.{field}.invalid",
                    "kind": "invalid_flow",
                    "field": f"flow.{field}",
                    "prompt": f"flow.{field} 必须是正有限数值，收到 {raw!r}",
                    "why": "不伪造默认来流数值。",
                    "required": True,
                    "required_for": ["outputs", "solver_yaml"],
                })
            return None
        return f

    velocity = positive_field("velocity_m_s", ("velocity_m_s", "velocity", "V_m_s"))
    density = positive_field("density_kg_m3", ("density_kg_m3", "density", "rho_kg_m3"))
    gauge = pick_many([flow], ("gauge_pressure_pa", "gauge_pressure"))
    op_press = pick_many([flow], ("operating_pressure_pa", "operating_pressure"))
    temp = pick_many([flow], ("static_temperature_k", "static_temperature", "temperature"))
    out = {
        "velocity_m_s": velocity,
        "density_kg_m3": density,
        "gauge_pressure_pa": _finite_num(gauge),
        "operating_pressure_pa": _finite_num(op_press),
        "static_temperature_k": _finite_num(temp),
        "energy": flow.get("energy") if isinstance(flow.get("energy"), bool) else None,
        "reynolds": _finite_num(flow.get("reynolds")),
        "altitude_m": _finite_num(flow.get("altitude_m")),
    }
    return out, issues


def _normalize_factors(raw_factors: Any) -> Tuple[Dict[str, Dict[str, Any]],
                                                  List[Dict[str, Any]]]:
    normalized: Dict[str, Dict[str, Any]] = {}
    issues: List[Dict[str, Any]] = []
    raw_map = raw_factors if isinstance(raw_factors, Mapping) else {}
    grouped: Dict[str, List[Tuple[str, Any]]] = {}
    for raw_key, raw_val in raw_map.items():
        key = _factor_key(raw_key)
        if not key:
            continue
        grouped.setdefault(key, []).append((str(raw_key), raw_val))

    for key in sorted(grouped):
        entries = grouped[key]
        if len(entries) > 1:
            values_for_issue = [
                {"raw_key": rk, "value": _jsonable_copy(rv)}
                for rk, rv in entries
            ]
            try:
                first_canon = canonical_json(_jsonable_copy(entries[0][1]))
                conflict = any(
                    canonical_json(_jsonable_copy(rv)) != first_canon
                    for _rk, rv in entries[1:]
                )
            except Exception:  # noqa: BLE001
                conflict = any(rv != entries[0][1] for _rk, rv in entries[1:])
            issues.append({
                "id": f"study.factor.{key}.duplicate_alias",
                "kind": "duplicate_factor_alias",
                "factor": key,
                "raw_keys": [rk for rk, _rv in entries],
                "aliases": values_for_issue,
                "conflict": bool(conflict),
                "prompt": (
                    f"factors 中同一 canonical 维度 {key!r} 出现多个别名声明 "
                    f"{[rk for rk, _rv in entries]}"
                    + ("，且值不一致" if conflict else "（即使值相同也不静默取第一个）")
                ),
                "why": "同义别名/重复 canonical factor 不静默取第一个；必须确认唯一维度声明。",
                "required": True,
                "required_for": ["case_matrix"],
            })

    for key in sorted(grouped):
        raw_val = grouped[key][0][1]
        raw_list = list(raw_val) if isinstance(raw_val, (list, tuple)) else [raw_val]
        values: List[Any] = []
        invalid: List[Any] = []
        if key in ("mach", "alpha_deg", "delta_deg"):
            nums: List[float] = []
            has_none = raw_val is None or isinstance(raw_val, (list, tuple)) and len(raw_val) == 0
            for item in raw_list:
                if item is None:
                    has_none = True
                    continue
                f = _finite_num(item)
                if f is None:
                    invalid.append(item)
                    continue
                if key == "mach" and f < 0:
                    invalid.append(item)
                    continue
                nums.append(float(f))
            nums = sorted(set(nums))
            values = list(nums)
            if has_none:
                values.append(None)
            if invalid:
                issues.append({
                    "id": f"study.factor.{key}.invalid_value",
                    "kind": "invalid_factor_value",
                    "factor": key,
                    "values": _jsonable_copy(invalid),
                    "prompt": (
                        f"factor {key} 含非法值 {invalid!r}；仅接受有限数值"
                        + ("（mach >= 0）" if key == "mach" else "")
                        + "，非法值不会展开为工况。"
                    ),
                    "why": "条件未知/非法保持 null，不填 0 或伪造。",
                    "required": True,
                    "required_for": ["case_matrix"],
                })
            if not values:
                values = [None]
            if has_none and key in ("mach", "alpha_deg"):
                already = any(q.get("factor") == key for q in issues)
                qid = (f"study.factor.{key}.missing" if not already
                       else f"study.factor.{key}.unknown_value")
                issues.append({
                    "id": qid,
                    "kind": "missing_factor",
                    "factor": key,
                    "prompt": f"请提供 factors.{key} 的完整数值列表；None/空值保持 null 且对应工况 NOT_RUN。",
                    "why": "来流 Mach/alpha 是当前可建模的必需工况条件；不猜默认值。",
                    "required": True,
                    "required_for": ["case_matrix", "outputs"],
                })
        elif key == "mesh_variant_key":
            keys: List[str] = []
            has_none = raw_val is None or isinstance(raw_val, (list, tuple)) and len(raw_val) == 0
            for item in raw_list:
                if item is None:
                    has_none = True
                    continue
                if not isinstance(item, str) or not item.strip():
                    invalid.append(item)
                else:
                    keys.append(item.strip())
            values = sorted(set(keys))
            if has_none:
                values.append(None)
            if invalid:
                issues.append({
                    "id": f"study.factor.{key}.invalid_value",
                    "kind": "invalid_factor_value",
                    "factor": key,
                    "values": _jsonable_copy(invalid),
                    "prompt": f"factor {key} 必须是 mesh_variants 的字符串 key 或列表",
                    "why": "变体只接受显式声明的 key。",
                    "required": True,
                    "required_for": ["case_matrix"],
                })
            if not values:
                values = [None]
            if has_none:
                already = any(q.get("factor") == key for q in issues)
                qid = (f"study.factor.{key}.missing" if not already
                       else f"study.factor.{key}.unknown_value")
                issues.append({
                    "id": qid,
                    "kind": "missing_factor",
                    "factor": key,
                    "prompt": f"factor {key} 含 None/空值；请提供完整值列表，未知项保持 null/NOT_RUN。",
                    "why": "空/未知维度不生成可执行工况。",
                    "required": True,
                    "required_for": ["case_matrix"],
                })
        else:
            # unsupported/unmodeled factor: keep raw requested values for questions only
            values = [_jsonable_copy(x) for x in raw_list if x is not None]
            if not values and raw_val is None:
                values = []
        normalized[key] = {
            "values": values,
            "invalid_values": _jsonable_copy(invalid),
            "requested_as": _jsonable_copy(raw_val),
            "supported": key in SUPPORTED_FACTORS,
        }
    # Mach/alpha absent entirely are explicit unknown factors
    for key in ("mach", "alpha_deg"):
        if key not in normalized:
            normalized[key] = {
                "values": [None], "invalid_values": [], "requested_as": None,
                "supported": True,
            }
            issues.append({
                "id": f"study.factor.{key}.missing",
                "kind": "missing_factor",
                "factor": key,
                "prompt": f"请提供 factors.{key}（数值或列表）；缺失保持 null 且工况 NOT_RUN。",
                "why": "来流 Mach/alpha 是当前可建模的必需工况条件；不猜默认值。",
                "required": True,
                "required_for": ["case_matrix", "outputs"],
            })
    for key in sorted(normalized):
        if key in ("mach", "alpha_deg"):
            continue
        if key in ("delta_deg", "mesh_variant_key"):
            vals = normalized[key].get("values") or []
            has_issue = any(q.get("factor") == key for q in issues)
            if vals == [None] and not has_issue:
                issues.append({
                    "id": f"study.factor.{key}.missing",
                    "kind": "missing_factor",
                    "factor": key,
                    "prompt": (
                        f"请提供 factors.{key} 的有效值或显式网格变体；缺失保持 null 并标 NOT_RUN。"
                    ),
                    "why": "空/无效维度不展开为伪造工况。",
                    "required": True,
                    "required_for": ["case_matrix"],
                })
        if key not in SUPPORTED_FACTORS:
            reason = UNMODELED_FACTORS.get(
                key, f"factor {key!r} is not supported by the current solver/config model")
            entry = normalized[key]
            issues.append({
                "id": f"study.factor.{key}.unsupported",
                "kind": "unsupported_factor",
                "factor": key,
                "values": _jsonable_copy(entry.get("values") or []),
                "prompt": (
                    f"factor {key!r} 当前未建模（{reason}）；不会生成伪造工况。"
                    "请移除该维度或交由后续扩展。"
                ),
                "why": "仅 Mach、alpha 与用户已有变体 mesh_variant_key/delta_deg 可建模。",
                "required": True,
                "required_for": ["case_matrix", "solver_yaml"],
            })
    return normalized, issues


def _normalize_variants(raw_variants: Any) -> Tuple[Dict[str, Dict[str, Any]],
                                                     List[Dict[str, Any]]]:
    out: Dict[str, Dict[str, Any]] = {}
    issues: List[Dict[str, Any]] = []
    if raw_variants is None:
        return out, issues
    items: List[Tuple[str, Any]] = []
    if isinstance(raw_variants, Mapping):
        items = [(str(k), v) for k, v in raw_variants.items()]
    elif isinstance(raw_variants, (list, tuple)):
        for entry in raw_variants:
            if isinstance(entry, Mapping):
                key = entry.get("key", entry.get("name", entry.get("mesh_variant_key")))
                items.append((str(key) if key is not None else "", entry))
            else:
                issues.append({
                    "id": "study.mesh_variants.invalid_entry",
                    "kind": "invalid_mesh_variant",
                    "prompt": "mesh_variants 列表条目必须是带 key 的对象",
                    "why": "变体必须显式标识。",
                    "required": True,
                    "required_for": ["case_matrix"],
                })
    else:
        raise ValueError("mesh_variants must be a mapping or list")
    for key, raw in items:
        key = str(key or "").strip()
        if not key:
            issues.append({
                "id": "study.mesh_variants.missing_key",
                "kind": "invalid_mesh_variant",
                "prompt": "mesh_variants 条目缺少非空 key",
                "why": "变体只通过显式 key 引用。",
                "required": True,
                "required_for": ["case_matrix"],
            })
            continue
        if key in out:
            issues.append({
                "id": f"study.mesh_variants.{key}.duplicate",
                "kind": "duplicate_mesh_variant",
                "variant": key,
                "prompt": f"mesh_variants key {key!r} 重复",
                "why": "一个变体 key 只能指向一个网格。",
                "required": True,
                "required_for": ["case_matrix"],
            })
            continue
        if isinstance(raw, str):
            raw_map: Mapping[str, Any] = {"mesh_file": raw}
        elif isinstance(raw, Mapping):
            raw_map = raw
        else:
            issues.append({
                "id": f"study.mesh_variants.{key}.invalid",
                "kind": "invalid_mesh_variant",
                "variant": key,
                "prompt": f"mesh_variants[{key!r}] 必须是路径或对象",
                "why": "变体需要已有网格路径。",
                "required": True,
                "required_for": ["case_matrix"],
            })
            continue
        path = raw_map.get("mesh_file", raw_map.get("path", raw_map.get("file")))
        path_str = str(path) if path is not None and str(path).strip() else None
        declared_sha = raw_map.get("sha256")
        fp = file_fingerprint(path_str, declared_sha)
        raw_delta = raw_map.get("delta_deg", raw_map.get("delta"))
        delta = _finite_num(raw_delta)
        if raw_delta is not None and delta is None:
            issues.append({
                "id": f"study.mesh_variants.{key}.invalid_delta",
                "kind": "invalid_variant_delta",
                "variant": key,
                "prompt": f"mesh_variants[{key!r}].delta_deg 必须是有限数值或 null",
                "why": "delta 只作为用户变体的声明属性，不能猜测。",
                "required": True,
                "required_for": ["case_matrix"],
            })
        out[key] = {
            "key": key,
            "mesh_file": path_str,
            "bytes": fp["bytes"],
            "sha256": fp["sha256"],
            "sha256_source": fp["sha256_source"],
            "exists": bool(fp["exists"]),
            "delta_deg": delta,
            "label": raw_map.get("label"),
            "source": "user_mesh_variant",
            "warnings": list(fp["warnings"]),
        }
    return out, issues


def _normalize_goal(goal: Any) -> Dict[str, Any]:
    if isinstance(goal, str):
        return {"summary": goal}
    if isinstance(goal, Mapping):
        return dict(goal)
    if isinstance(goal, (list, tuple)):
        return {"outputs": list(goal)}
    return {}


def _safe_prefix(goal: Mapping[str, Any], template_id: str) -> str:
    raw = goal.get("name") or goal.get("id") or template_id or "study"
    return _safe_name(raw, "study")


def _question_sort_key(q: Mapping[str, Any]) -> str:
    return str(q.get("id") or "")


def compute_plan_hash(plan: Mapping[str, Any]) -> str:
    """Deterministic hash of the plan excluding timestamp/review/validation."""
    if not isinstance(plan, Mapping):
        raise ValueError("plan must be a mapping")
    body = {k: v for k, v in plan.items()
            if k not in HASH_EXCLUDED_KEYS and k != "plan_hash"}
    return sha256_canonical(body)


def _compute_plan_id(plan: Mapping[str, Any]) -> str:
    body = {k: v for k, v in plan.items() if k not in PLAN_ID_EXCLUDED_KEYS}
    return "study-" + sha256_canonical(body)[:12]


def build_study_plan(
    goal: Any = None,
    *,
    inventory: Optional[MeshInventory | Mapping[str, Any] | str | os.PathLike] = None,
    binding: Optional[ZoneBinding | Mapping[str, Any]] = None,
    bindings: Optional[Mapping[str, Any]] = None,
    required_roles: Sequence[str] = DEFAULT_REQUIRED_ROLES,
    case_insensitive: bool = False,
    deliverables: Optional[Sequence[str]] = None,
    outputs: Optional[Sequence[str]] = None,
    factors: Optional[Mapping[str, Any]] = None,
    mesh_variants: Optional[Mapping[str, Any] | Sequence[Any]] = None,
    reference: Optional[Mapping[str, Any]] = None,
    flow: Optional[Mapping[str, Any]] = None,
    axes: Optional[Mapping[str, Any]] = None,
    solver_setup: Optional[Mapping[str, Any]] = None,
    solve: Optional[Mapping[str, Any]] = None,
    template_id: Optional[str] = None,
    out_dir: Optional[str | os.PathLike] = None,
    plan_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a deterministic offline study plan / case matrix.

    Nothing is executed or written; use :func:`write_study_bundle` explicitly
    to persist plan.json/plan.md and ready-case YAML drafts.
    """
    goal_map = _normalize_goal(goal)
    requested_template = template_id or goal_map.get("template_id") or goal_map.get("template")
    if isinstance(requested_template, Mapping):
        requested_template = requested_template.get("id")
    template = str(requested_template or DEFAULT_TEMPLATE_ID)
    analysis_type = str(goal_map.get("analysis_type") or DEFAULT_ANALYSIS_TYPE)
    goal_summary = str(goal_map.get("summary") or goal_map.get("goal") or "")

    # ----- inventory / binding ------------------------------------------
    if isinstance(inventory, MeshInventory):
        inv = inventory
    elif inventory is not None:
        inv = mesh_inventory_from_source(inventory)
    else:
        inv = None

    questions: List[Dict[str, Any]] = []
    seen_qids: set = set()

    def add_question(q: Mapping[str, Any]) -> None:
        qid = str(q.get("id") or "")
        if not qid or qid in seen_qids:
            return
        seen_qids.add(qid)
        questions.append(dict(q))

    binding_obj: Optional[ZoneBinding]
    if isinstance(binding, ZoneBinding):
        binding_obj = binding
    elif isinstance(binding, Mapping):
        binding_obj = ZoneBinding.from_dict(binding)
    elif inv is not None:
        # explicit bindings are authoritative ONLY when supplied; when None,
        # bind_roles consumes inventory.bindings as its single effective source.
        binding_obj = bind_roles(inv, explicit_bindings=bindings,
                                 required_roles=required_roles,
                                 case_insensitive=case_insensitive)
    else:
        binding_obj = None
    if inv is None:
        add_question({
            "id": "mesh_inventory.missing",
            "kind": "missing_mesh_inventory",
            "prompt": "缺少已有网格/边界库存（manifest/YAML 或 MeshInventory）；请提供真实 zone 名与类型。",
            "why": "没有真实 inventory 不能确认 farfield/测力壁绑定；不会启动 Fluent 读取或猜 zone。",
            "required": True,
            "required_for": ["zone_binding", "solver_yaml"],
        })
    if binding_obj is not None:
        if binding_obj.needs_input:
            if not binding_obj.questions:
                add_question({
                    "id": "zone_binding.input_required",
                    "kind": "zone_binding_needs_input",
                    "prompt": "zone binding 未解析完成，请提供显式 bindings 或 role_hints。",
                    "why": "关键求解角色必须显式确认；不会自动猜测。",
                    "required": True,
                    "required_for": ["zone_binding", "solver_yaml"],
                })
            for q in binding_obj.questions:
                add_question(q)
        # cross-role conflicts are explicit questions, never silently accepted
        far = binding_obj.bound_zones("farfield")
        walls = binding_obj.bound_zones("force_wall")
        overlap = sorted(set(far) & set(walls))
        if overlap:
            add_question({
                "id": "zone_binding.role_overlap",
                "kind": "role_overlap",
                "candidates": overlap,
                "prompt": f"同一 zone 同时被绑定为 farfield 与 force_wall: {overlap}",
                "why": "同一 zone 不能同时是来流边界和测力壁；请重新指定。",
                "required": True,
                "required_for": ["zone_binding", "solver_yaml"],
            })
        # inventory mesh existence question (baseline; variants may supply their own)
        if inv is not None:
            if not inv.mesh_file:
                add_question({
                    "id": "mesh.file.missing",
                    "kind": "missing_mesh_file",
                    "prompt": "manifest.model/mesh.file 缺失；请提供已有网格/case 文件路径。",
                    "why": "已有网格是路线 B 的输入前提；不自动生成/下载/启动 Fluent。",
                    "required": True,
                    "required_for": ["solver_yaml"],
                })
            elif not isinstance(inv.sha256_source, str) or inv.bytes is None:
                add_question({
                    "id": "mesh.file.not_found",
                    "kind": "mesh_file_not_found",
                    "path": inv.mesh_file,
                    "prompt": f"mesh.file 不存在或不可读: {inv.mesh_file}",
                    "why": "纯离线阶段无法计算哈希/确认网格；请提供真实已有网格路径。",
                    "required": True,
                    "required_for": ["solver_yaml"],
                })
    # binding needs input makes all cases blocked via binding question ids
    binding_qids = sorted({str(q.get("id")) for q in (binding_obj.questions if binding_obj else [])}
                          | ({"zone_binding.role_overlap"} if binding_obj and sorted(set(binding_obj.bound_zones("farfield")) & set(binding_obj.bound_zones("force_wall"))) else set()))
    global_qids = []
    if inv is None:
        global_qids.append("mesh_inventory.missing")

    # ----- outputs -------------------------------------------------------
    raw_outputs: List[Any] = []
    if outputs is not None:
        raw_outputs = list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
    elif deliverables is not None:
        raw_outputs = list(deliverables) if isinstance(deliverables, (list, tuple)) else [deliverables]
    elif goal_map.get("outputs") is not None:
        v = goal_map["outputs"]
        raw_outputs = list(v) if isinstance(v, (list, tuple)) else [v]
    elif goal_map.get("deliverables") is not None:
        v = goal_map["deliverables"]
        raw_outputs = list(v) if isinstance(v, (list, tuple)) else [v]
    raw_outputs = [x for x in raw_outputs if str(x).strip()]
    if not raw_outputs:
        raw_outputs = ["CL", "CD"]
        add_question({
            "id": "goal.outputs.defaulted",
            "kind": "outputs_defaulted",
            "prompt": "未显式给出 outputs/deliverables 或为空；已默认请求 CL 与 CD。",
            "why": "便于审阅，不代表用户已验证目标；请确认或提供 outputs 列表。",
            "required": False,
            "required_for": ["goal"],
        })
    outputs_map: Dict[str, Dict[str, Any]] = {}
    output_order: List[str] = []
    for raw_out in raw_outputs:
        raw_name = str(raw_out).strip()
        cid = _canonical_output(raw_name)
        if cid is None:
            oid = raw_name.casefold().replace(" ", "_") or "unknown_output"
            add_question({
                "id": f"study.output.{oid}.unsupported",
                "kind": "unsupported_output",
                "output": raw_name,
                "prompt": f"输出 {raw_name!r} 不在当前已知输出注册表中；不会伪造结果或公式。",
                "why": "只接受显式登记的输出；未知输出保持 NOT_RUN。",
                "required": True,
                "required_for": ["outputs"],
            })
            outputs_map[oid] = {
                "id": oid, "requested_as": raw_name, "owner": None,
                "unit": None, "needs": [], "status": "NOT_RUN",
                "reason": "unsupported_output",
            }
            output_order.append(oid)
            continue
        if cid not in outputs_map:
            meta = OUTPUT_REGISTRY[cid]
            outputs_map[cid] = {
                "id": cid,
                "requested_as": raw_name,
                "owner": meta.get("owner"),
                "unit": meta.get("unit"),
                "needs": list(meta.get("needs") or []),
                "status": "NOT_RUN",
                "reason": "dry_run_not_computed",
            }
            output_order.append(cid)
    if not output_order:
        add_question({
            "id": "goal.outputs.missing",
            "kind": "missing_outputs",
            "prompt": "请提供至少一个研究输出（如 CL/CD/CY/roll_moment/pitch_moment/yaw_moment/static_margin）。",
            "why": "没有输出目标无法定义可审查的结果契约。",
            "required": True,
            "required_for": ["outputs"],
        })
    known_outputs = [cid for cid in output_order if cid in OUTPUT_REGISTRY]
    needs_moments = any(
        any(str(n).startswith("reference.moment_center") for n in OUTPUT_REGISTRY[cid].get("needs", []))
        for cid in known_outputs)
    needs_coeff = bool(known_outputs) or bool(outputs_map)

    # ----- mesh variants / reference / flow / axes ----------------------
    raw_variants = mesh_variants if mesh_variants is not None else (
        goal_map.get("mesh_variants") or goal_map.get("mesh_variant") or inv.model.get("mesh_variants")
        if inv is not None else None)
    try:
        variants, variant_issues = _normalize_variants(raw_variants)
    except ValueError as exc:
        variants, variant_issues = {}, [{
            "id": "study.mesh_variants.invalid",
            "kind": "invalid_mesh_variants",
            "prompt": str(exc),
            "why": "mesh_variants 格式非法。",
            "required": True, "required_for": ["case_matrix"],
        }]
    for qi in variant_issues:
        add_question(qi)

    inv_model = inv.model if inv is not None and isinstance(inv.model, Mapping) else {}
    raw_axes = axes if axes is not None else (
        goal_map.get("axes") if goal_map.get("axes") is not None else inv_model.get("axes"))
    axes_norm, axis_issues = _normalize_axes(raw_axes)
    for qi in axis_issues:
        add_question(qi)
    raw_ref = reference if reference is not None else (
        goal_map.get("reference") if goal_map.get("reference") is not None
        else inv_model.get("reference"))
    ref_norm, ref_issues = _normalize_reference(raw_ref, axes_norm)
    for qi in ref_issues:
        add_question(qi)
    if not needs_moments:
        # moment center only required when moment-based outputs are requested
        moment_qids = {q["id"] for q in ref_issues}
        has_center_q = any("moment_center" in qid for qid in moment_qids)
        if has_center_q and ref_norm.get("moment_center") is None:
            # remove the moment_center missing question for pure force outputs
            questions = [q for q in questions if "moment_center" not in str(q.get("id"))]
            seen_qids = {q["id"] for q in questions}
    raw_flow = flow if flow is not None else (
        goal_map.get("flow") if goal_map.get("flow") is not None else inv_model.get("flow"))
    flow_norm, flow_issues = _normalize_flow(raw_flow, raw_ref)
    if not needs_coeff:
        flow_issues = [q for q in flow_issues if not str(q.get("id", "")).startswith("study.flow.")]
    for qi in flow_issues:
        add_question(qi)
    ref_flow_qids = sorted({q["id"] for q in ref_issues if q["id"] in seen_qids}
                           | {q["id"] for q in flow_issues if q["id"] in seen_qids})
    # moment_center requirement only applies to moment-derived outputs
    if needs_moments and ref_norm.get("moment_center") is None and not any(
            "moment_center" in qid for qid in seen_qids):
        q = {
            "id": "study.reference.moment_center.missing",
            "kind": "missing_reference",
            "field": "reference.moment_center",
            "prompt": "请提供 reference.moment_center [x,y,z]（力矩/CP/稳定性输出需要真实矩心）。",
            "why": "不能用力矩零点 0 顶替 CG/参考点。",
            "required": True, "required_for": ["outputs", "solver_yaml"],
        }
        add_question(q)
    else:
        pass
    if needs_moments and ref_norm.get("moment_center") is None:
        if "study.reference.moment_center.missing" not in seen_qids:
            # only add if the earlier positive() did not already add a missing issue
            if not any("moment_center" in qid for qid in seen_qids):
                add_question({
                    "id": "study.reference.moment_center.missing",
                    "kind": "missing_reference",
                    "field": "reference.moment_center",
                    "prompt": "请提供 reference.moment_center [x,y,z]（力矩/CP/稳定性输出需要真实矩心）。",
                    "why": "不能用力矩零点 0 顶替 CG/参考点。",
                    "required": True, "required_for": ["outputs", "solver_yaml"],
                })
    ref_flow_qids = sorted({q["id"] for q in ref_issues if q["id"] in seen_qids}
                           | {q["id"] for q in flow_issues if q["id"] in seen_qids})

    # ----- factors -------------------------------------------------------
    raw_factors = factors if factors is not None else (
        goal_map.get("factors") if goal_map.get("factors") is not None else {})
    if not isinstance(raw_factors, Mapping):
        add_question({
            "id": "study.factors.invalid",
            "kind": "invalid_factors",
            "prompt": "factors 必须是 mapping（维度 -> 标量/列表）",
            "why": "矩阵展开需要确定性结构。",
            "required": True, "required_for": ["case_matrix"],
        })
        raw_factors = {}
    factor_norm, factor_issues = _normalize_factors(raw_factors)
    for qi in factor_issues:
        add_question(qi)
    unsupported_names = [k for k in sorted(factor_norm) if k not in SUPPORTED_FACTORS]
    unsupported_qids = sorted(f"study.factor.{k}.unsupported" for k in unsupported_names)
    factor_qids_by_key: Dict[str, List[str]] = {}
    for k in ("mach", "alpha_deg", "delta_deg", "mesh_variant_key"):
        ids = sorted(q["id"] for q in factor_issues
                     if q.get("factor") == k and q["id"] in seen_qids)
        factor_qids_by_key[k] = ids
    # Plan-level required questions block ALL cases.  Only variant-selection
    # questions are case-local (they belong to the particular variant/delta
    # choice); they are attached to the affected case during expansion.
    _case_local_kinds = {
        "missing_mesh_variant", "ambiguous_delta_variant",
        "missing_delta_variant", "variant_delta_mismatch",
        "variant_delta_undeclared",
    }
    global_blockers = sorted({
        str(q.get("id"))
        for q in questions
        if str(q.get("id")) in seen_qids and q.get("required", True)
        and not (
            q.get("kind") in _case_local_kinds
            or (q.get("kind") == "mesh_file_not_found"
                and str(q.get("id", "")).startswith(("study.variant.", "study.mesh_variants.")))
        )
    } | set(global_qids) | set(binding_qids) | set(ref_flow_qids)
      | set(unsupported_qids))

    # ----- build variant/delta choices ----------------------------------
    requested_factor_keys = set(factor_norm.keys())
    variant_requested = "mesh_variant_key" in requested_factor_keys
    delta_requested = "delta_deg" in requested_factor_keys
    choices: List[Dict[str, Any]] = []

    def _variant_choice(v: Mapping[str, Any], *, requested_key: Optional[str],
                        requested_delta: Optional[float],
                        blocking: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        blocks = list(blocking or [])
        if not v.get("mesh_file"):
            blocks.append("mesh.file.missing")
        elif not v.get("exists"):
            qid = f"study.mesh_variants.{v.get('key')}.file_not_found"
            if qid not in seen_qids:
                add_question({
                    "id": qid, "kind": "mesh_file_not_found",
                    "variant": v.get("key"), "path": v.get("mesh_file"),
                    "prompt": f"mesh variant {v.get('key')!r} 文件不存在/不可读: {v.get('mesh_file')}",
                    "why": "纯离线阶段不看 Fluent；已有变体网格必须真实可读。",
                    "required": True, "required_for": ["solver_yaml"],
                })
            blocks.append(qid)
        declared_delta = v.get("delta_deg")
        return {
            "variant": {
                "key": v.get("key"),
                "mesh_file": v.get("mesh_file"),
                "bytes": v.get("bytes"),
                "sha256": v.get("sha256"),
                "sha256_source": v.get("sha256_source"),
                "exists": bool(v.get("exists")),
                "delta_deg": declared_delta,
                "label": v.get("label"),
                "source": v.get("source", "user_mesh_variant"),
            },
            "requested_key": requested_key,
            "requested_delta": requested_delta,
            "declared_delta": declared_delta,
            "blocking_questions": sorted(set(blocks)),
        }

    def _blocked_choice(*, key: Optional[str], requested_key: Optional[str],
                        requested_delta: Optional[float], blocks: Sequence[str],
                        mesh_file: Optional[str] = None) -> Dict[str, Any]:
        return {
            "variant": {
                "key": key, "mesh_file": mesh_file, "bytes": None,
                "sha256": None, "sha256_source": None, "exists": bool(
                    mesh_file and Path(str(mesh_file)).is_file()),
                "delta_deg": None, "label": None, "source": "unresolved",
            },
            "requested_key": requested_key,
            "requested_delta": requested_delta,
            "declared_delta": None,
            "blocking_questions": sorted(set(blocks)),
        }

    if variant_requested and delta_requested:
        key_vals = list(factor_norm["mesh_variant_key"]["values"])
        delta_vals = list(factor_norm["delta_deg"]["values"])
        for kv in key_vals:
            for dv in delta_vals:
                blocks: List[str] = []
                if kv is None:
                    blocks.extend(factor_qids_by_key["mesh_variant_key"])
                    if not blocks:
                        blocks.append("study.factor.mesh_variant_key.invalid_value")
                    choices.append(_blocked_choice(key=None, requested_key=None,
                                                   requested_delta=dv, blocks=blocks))
                    continue
                if dv is None:
                    blocks.extend(factor_qids_by_key["delta_deg"])
                    if not blocks:
                        blocks.append("study.factor.delta_deg.invalid_value")
                    choices.append(_blocked_choice(key=kv, requested_key=kv,
                                                   requested_delta=None, blocks=blocks))
                    continue
                v = variants.get(kv)
                if v is None:
                    qid = f"study.variant.{kv}.missing"
                    if qid not in seen_qids:
                        add_question({
                            "id": qid, "kind": "missing_mesh_variant",
                            "variant": kv,
                            "candidates": sorted(variants),
                            "prompt": f"mesh_variant_key {kv!r} 未在 mesh_variants 中定义；请提供已有变体网格。",
                            "why": "delta 只能通过用户已有偏转变体表达，平台不旋转/变形网格。",
                            "required": True, "required_for": ["case_matrix", "solver_yaml"],
                        })
                    blocks.append(qid)
                    choices.append(_blocked_choice(key=kv, requested_key=kv,
                                                   requested_delta=dv, blocks=blocks))
                    continue
                declared = v.get("delta_deg")
                if declared is None:
                    qid = f"study.variant.{kv}.delta_undeclared"
                    if qid not in seen_qids:
                        add_question({
                            "id": qid, "kind": "variant_delta_undeclared",
                            "variant": kv, "requested_delta_deg": dv,
                            "prompt": f"mesh_variants[{kv!r}] 未声明 delta_deg，无法确认其对应的 δ={dv}",
                            "why": "不假设未声明的偏转变体就是指定 δ。",
                            "required": True, "required_for": ["case_matrix"],
                        })
                    blocks.append(qid)
                    choices.append(_variant_choice(v, requested_key=kv, requested_delta=dv,
                                                   blocking=blocks))
                elif abs(float(declared) - float(dv)) > 1e-9:
                    qid = f"study.variant.{kv}.delta_mismatch"
                    if qid not in seen_qids:
                        add_question({
                            "id": qid, "kind": "variant_delta_mismatch",
                            "variant": kv, "requested_delta_deg": dv,
                            "declared_delta_deg": declared,
                            "prompt": f"mesh_variants[{kv!r}] 声明 δ={declared} 与请求 δ={dv} 不一致",
                            "why": "变体必须与请求偏转一致；不自动重命名/变形。",
                            "required": True, "required_for": ["case_matrix"],
                        })
                    blocks.append(qid)
                    choices.append(_variant_choice(v, requested_key=kv, requested_delta=dv,
                                                   blocking=blocks))
                else:
                    choices.append(_variant_choice(v, requested_key=kv, requested_delta=dv))
    elif variant_requested:
        for kv in factor_norm["mesh_variant_key"]["values"]:
            blocks = []
            if kv is None:
                blocks.extend(factor_qids_by_key["mesh_variant_key"])
                if not blocks:
                    blocks.append("study.factor.mesh_variant_key.invalid_value")
                choices.append(_blocked_choice(key=None, requested_key=None,
                                               requested_delta=None, blocks=blocks))
                continue
            v = variants.get(kv)
            if v is None:
                qid = f"study.variant.{kv}.missing"
                if qid not in seen_qids:
                    add_question({
                        "id": qid, "kind": "missing_mesh_variant", "variant": kv,
                        "candidates": sorted(variants),
                        "prompt": f"mesh_variant_key {kv!r} 未在 mesh_variants 中定义；请提供已有变体网格。",
                        "why": "变体只按显式 key 引用。",
                        "required": True, "required_for": ["case_matrix", "solver_yaml"],
                    })
                blocks.append(qid)
                choices.append(_blocked_choice(key=kv, requested_key=kv,
                                               requested_delta=None, blocks=blocks))
            else:
                choices.append(_variant_choice(v, requested_key=kv, requested_delta=None))
    elif delta_requested:
        for dv in factor_norm["delta_deg"]["values"]:
            blocks = []
            if dv is None:
                blocks.extend(factor_qids_by_key["delta_deg"])
                if not blocks:
                    blocks.append("study.factor.delta_deg.invalid_value")
                choices.append(_blocked_choice(key=None, requested_key=None,
                                               requested_delta=None, blocks=blocks))
                continue
            matches = [v for v in variants.values()
                       if v.get("delta_deg") is not None
                       and abs(float(v["delta_deg"]) - float(dv)) <= 1e-9]
            if len(matches) == 1:
                v = matches[0]
                choices.append(_variant_choice(v, requested_key=None, requested_delta=dv))
            elif len(matches) > 1:
                qid = f"study.variant.delta_deg.{_fmt_number(dv)}.ambiguous"
                if qid not in seen_qids:
                    add_question({
                        "id": qid, "kind": "ambiguous_delta_variant",
                        "requested_delta_deg": dv,
                        "candidates": sorted(v["key"] for v in matches),
                        "prompt": f"δ={dv} 对应多个 mesh_variants: {sorted(v['key'] for v in matches)}；请用 mesh_variant_key 明确选择。",
                        "why": "一个 δ 多个候选时不猜测。",
                        "required": True, "required_for": ["case_matrix"],
                    })
                blocks.append(qid)
                choices.append(_blocked_choice(
                    key=None, requested_key=None, requested_delta=dv,
                    blocks=blocks, mesh_file=matches[0].get("mesh_file")))
            else:
                qid = f"study.variant.delta_deg.{_fmt_number(dv)}.missing"
                if qid not in seen_qids:
                    add_question({
                        "id": qid, "kind": "missing_delta_variant",
                        "requested_delta_deg": dv,
                        "candidates": sorted(variants),
                        "prompt": (
                            f"请求 δ={dv}° 但 mesh_variants 中没有声明的已有偏转变体；"
                            "请提供该 δ 对应的已偏转变体网格。平台不会旋转/变形网格。"
                        ),
                        "why": "delta 只能经用户已有变体表达；缺失则 NOT_RUN/null，不伪造。",
                        "required": True, "required_for": ["case_matrix", "solver_yaml"],
                    })
                blocks.append(qid)
                choices.append(_blocked_choice(key=None, requested_key=None,
                                               requested_delta=dv, blocks=blocks))
    else:
        # baseline inventory mesh
        if inv is not None and inv.mesh_file:
            baseline = {
                "key": "baseline",
                "mesh_file": inv.mesh_file,
                "bytes": inv.bytes,
                "sha256": inv.sha256,
                "sha256_source": inv.sha256_source,
                "exists": bool(inv.bytes is not None and inv.mesh_file and Path(inv.mesh_file).is_file()),
                "delta_deg": _finite_num(inv_model.get("delta_deg")),
                "label": "baseline",
                "source": "inventory_mesh",
            }
            baseline_choice = _variant_choice(baseline, requested_key=None,
                                              requested_delta=None)
            if not baseline["exists"] and "mesh.file.not_found" in seen_qids:
                baseline_choice["blocking_questions"] = sorted(
                    set(baseline_choice["blocking_questions"]) | {"mesh.file.not_found"})
            choices.append(baseline_choice)
        else:
            blocks = ["mesh_inventory.missing"] if inv is None else ["mesh.file.missing"]
            choices.append(_blocked_choice(key=None, requested_key=None,
                                           requested_delta=None, blocks=blocks))

    # stable order of variant/delta choices
    def _choice_key(c: Mapping[str, Any]) -> Tuple[Any, ...]:
        v = c.get("variant") or {}
        return (
            str(v.get("key") or ""),
            c.get("requested_delta") is None,
            float(c.get("requested_delta") if c.get("requested_delta") is not None else 0.0),
            str(c.get("requested_key") or ""),
        )

    choices = sorted(choices, key=_choice_key)
    mach_vals = list(factor_norm["mach"]["values"])
    alpha_vals = list(factor_norm["alpha_deg"]["values"])

    # ensure blocked choice questions are in the plan questions registry
    # (questions may be added above after block construction; collect later)
    prefix = _safe_prefix(goal_map, template)
    out_root = str((Path(out_dir) / "runs").resolve()) if out_dir is not None else "runs"

    # ----- expand deterministic case matrix -----------------------------
    cases: List[Dict[str, Any]] = []
    index = 0
    for mach in mach_vals:
        for alpha in alpha_vals:
            for choice in choices:
                index += 1
                case_id = f"case_{index:04d}"
                config_name = f"{prefix}_{case_id}"
                blocks: List[str] = []
                blocks.extend(global_blockers)
                if mach is None:
                    blocks.extend(factor_qids_by_key["mach"])
                if alpha is None:
                    blocks.extend(factor_qids_by_key["alpha_deg"])
                blocks.extend(choice.get("blocking_questions") or [])
                # a binding/direct question not yet in global blockers?
                blocks.extend(binding_qids)
                blocks = sorted(set(x for x in blocks if x))
                variant = dict(choice["variant"])
                requested_delta = choice.get("requested_delta")
                delta_cond = requested_delta if requested_delta is not None else variant.get("delta_deg")
                conditions = {
                    "mach": mach,
                    "alpha_deg": alpha,
                    "beta_deg": None,
                    "spin": None,
                    "delta_deg": delta_cond,
                    "mesh_variant_key": variant.get("key"),
                }
                factors_case = {
                    "mach": mach,
                    "alpha_deg": alpha,
                    "delta_deg": delta_cond,
                    "mesh_variant_key": variant.get("key"),
                }
                roles = ["study_case"]
                if delta_requested or variant.get("delta_deg") is not None:
                    if delta_cond is not None and abs(float(delta_cond)) <= 1e-12:
                        roles.append("control_anchor")
                    else:
                        roles.append("control_delta")
                readiness = "needs_input" if blocks else "ready_for_review"
                case = {
                    "case_id": case_id,
                    "config_name": config_name,
                    "yaml_relpath": f"cases/{config_name}.yaml",
                    "output_dir": str((Path(out_root) / case_id)) if out_dir is not None else f"runs/{case_id}",
                    "roles": roles,
                    "status": "NOT_RUN",
                    "readiness": readiness,
                    "blocking_questions": blocks,
                    "factors": factors_case,
                    "conditions": conditions,
                    "mesh_variant_key": variant.get("key"),
                    "variant": variant,
                    "runtime": {
                        "executed": False,
                        "reported": False,
                        "result_status": "NOT_RUN",
                    },
                }
                cases.append(case)

    # collect any questions added during choice building (variant file missing etc.)
    # add_question already registered them in questions; refresh seen_qids
    seen_qids = {q["id"] for q in questions}
    # case blockers may reference questions added later; filter unknown IDs? keep
    # all referenced IDs are real question ids; ensure every blocker has question
    # (variant file questions added in _variant_choice).
    for case in cases:
        unknown_blocks = [x for x in case["blocking_questions"] if x not in seen_qids]
        if unknown_blocks:
            # keep the block explicit; it is a factor/binding id from issue list
            pass

    # ----- plan-level questions / assumptions / registry ----------------
    # References / flows questions only if outputs are known and need them; all
    # our known outputs need reference+velocity/density.
    questions = sorted(questions, key=_question_sort_key)
    needs_input_qs = [q for q in questions if q.get("required", True)]
    plan_status = "needs_input" if needs_input_qs else "ready_for_review"
    if plan_status == "ready_for_review" and not cases:
        plan_status = "needs_input"
    assumptions = [
        {
            "id": "A1_generation_only",
            "text": "dry-run 仅展开并审查工况矩阵；不启动 Fluent、不执行求解、不生成或修改报告。",
            "needs_user_confirmation": False,
        },
        {
            "id": "A2_delta_via_user_variants",
            "text": "delta 只通过用户提供的已有偏转变体网格（mesh_variants）表达；平台不旋转/生成网格。",
            "needs_user_confirmation": True,
        },
        {
            "id": "A3_unmodeled_beta_spin",
            "text": "beta 侧滑与 spin/体轴角速率当前未建模；请求这些维度时保持 needs_input/NOT_RUN，条件为 null，不伪造 0。",
            "needs_user_confirmation": False,
        },
        {
            "id": "A4_unknown_conditions_null",
            "text": "未提供或非法的 Mach/alpha/reference/flow 条件保持 null/NOT_RUN，不使用 0/1.0 或大气默认值猜测。",
            "needs_user_confirmation": False,
        },
        {
            "id": "A5_derived_outputs_not_solver_yaml",
            "text": "静稳定性/操纵性/CP/中性点/配平派生量仅登记为后处理器输出（NOT_RUN），绝不写入 solver YAML；本轮不实现 stability.py 公式。",
            "needs_user_confirmation": False,
        },
    ]
    if axes_norm.get("assumption_defaults"):
        assumptions.append({
            "id": "A6_default_axes_pending_confirmation",
            "text": "未显式给 axes 时使用现有 config 默认 lift=y/drag=x/moment=z；轴系与符号约定待用户确认，不当作已验证物理口径。",
            "needs_user_confirmation": True,
        })
    if any(flow_norm.get(k) is None for k in ("gauge_pressure_pa", "static_temperature_k")):
        assumptions.append({
            "id": "A7_optional_flow_defaults",
            "text": "未提供的可选 farfield gauge/temperature 在生成的 YAML 中省略，沿用现有 SimulationConfig 默认，不代表已确认工况；请审阅。",
            "needs_user_confirmation": True,
        })

    outputs_public = {
        cid: outputs_map[cid] for cid in output_order if cid in outputs_map
    }
    study_payload: Dict[str, Any] = {
        "schema_version": STUDY_SCHEMA_VERSION,
        "goal_summary": goal_summary,
        "requested_outputs": [str(x) for x in raw_outputs],
        "outputs": outputs_public,
        "factors": {
            k: _jsonable_copy(v) for k, v in sorted(factor_norm.items())
        },
        "supported_factors": list(SUPPORTED_FACTORS),
        "unmodeled_conditions": {
            "beta_deg": {"supported": False, "status": "NOT_RUN", "value": None,
                         "reason": UNMODELED_FACTORS["beta_deg"]},
            "spin": {"supported": False, "status": "NOT_RUN", "value": None,
                     "reason": UNMODELED_FACTORS["spin"]},
        },
        "unsupported_factors": {
            k: {
                "requested_values": _jsonable_copy(factor_norm[k].get("values") or []),
                "supported": False,
                "status": "NOT_RUN",
                "reason": UNMODELED_FACTORS.get(k, "unsupported factor for current solver/config model"),
                "question_id": f"study.factor.{k}.unsupported",
            }
            for k in unsupported_names
        },
        "mesh_variants": {k: _jsonable_copy(v) for k, v in sorted(variants.items())},
        "axes": axes_norm,
        "reference": ref_norm,
        "flow": flow_norm,
        "solver_setup": _jsonable_copy(dict(solver_setup or (
            goal_map.get("solver_setup") if isinstance(goal_map.get("solver_setup"), Mapping) else {}))),
        "solve": _jsonable_copy(dict(solve or (
            goal_map.get("solve") if isinstance(goal_map.get("solve"), Mapping) else {}))),
        "conventions": {
            "alpha_unit": "deg",
            "delta_unit": "deg",
            "farfield_direction": "[cos(alpha), sin(alpha), 0] in solver XY plane",
            "sign_status": "pending_user_confirmation_and_nonzero_alpha_check",
            "delta_representation": "user-supplied already-deflected mesh variant; never written as a solver field",
            "unmodeled": ["beta_deg", "spin", "roll_rate", "pitch_rate", "yaw_rate"],
        },
        "out_of_scope": [
            "automatic CAD", "automatic mesh generation", "Fluent execution",
            "stability derivative formula implementation", "report generation/modification",
            "beta/sideslip", "spin", "body rates", "dynamic stability", "closed-loop control",
        ],
    }
    plan: Dict[str, Any] = {
        "plan_version": PLAN_VERSION,
        "template": {
            "id": template,
            "version": "0.1.0",
            "domain": "cfd",
            "analysis_type": analysis_type,
        },
        "status": plan_status,
        "goal": {
            "summary": goal_summary,
            "requested_outputs": [str(x) for x in raw_outputs],
            "canonical_outputs": [cid for cid in output_order if cid in OUTPUT_REGISTRY],
            "out_of_scope": list(study_payload["out_of_scope"]),
        },
        "study": study_payload,
        "mesh_inventory": inv.to_dict() if inv is not None else None,
        "zone_binding": binding_obj.to_dict() if binding_obj is not None else None,
        "mesh_variants": study_payload["mesh_variants"],
        "reference": ref_norm,
        "axes": axes_norm,
        "flow": flow_norm,
        "solver_setup": study_payload["solver_setup"],
        "solve": study_payload["solve"],
        "questions": questions,
        "assumptions": assumptions,
        "limitations": [
            "离线 dry-run：未运行求解器、未生成报告，未验证数值/收敛/网格无关性。",
            "当前仅展开 Mach、alpha（°）与用户已有网格变体（mesh_variant_key/delta_deg）；beta、spin、角速率等保持 NOT_RUN/null。",
            "delta 仅由 mesh_variants 中用户已有偏转变体表达；不旋转/变形/生成网格。",
            "静态稳定/操纵导数、CP、SM、配平属于后处理输出；本轮仅登记状态 NOT_RUN，不实现公式。",
            "参考量/轴向/符号约定待用户确认；未确认默认值不表示已验证。",
        ],
        "outputs": outputs_public,
        "cases": cases,
        "case_count": len(cases),
        "artifacts": {
            "plan_json": "plan.json",
            "plan_md": "plan.md",
            "cases_dir": "cases",
            "case_yaml": [c["yaml_relpath"] for c in cases],
        },
        "plan_hash_algorithm": {
            "algorithm": "sha256(canonical JSON: sort_keys, compact separators, UTF-8)",
            "excluded_keys": sorted(HASH_EXCLUDED_KEYS),
            "note": "timestamps/review/validation are excluded from plan_hash",
        },
        "review": {
            "confirmed": False,
            "confirmed_at": None,
            "confirmed_by": None,
            "confirmed_plan_hash": None,
        },
    }
    plan["created_at"] = now_iso()
    plan["plan_id"] = _compute_plan_id(plan)
    checks = [
        {
            "id": "mesh_inventory",
            "status": "PASS" if inv is not None else "FAIL",
            "blocks": inv is None,
            "message": ("mesh inventory assembled offline" if inv is not None
                        else "mesh inventory missing"),
        },
        {
            "id": "zone_binding",
            "status": ("PASS" if binding_obj is not None and not binding_obj.needs_input
                       and not any(q.get("id") == "zone_binding.role_overlap" for q in questions)
                       else ("NOT_RUN" if binding_obj is None else "FAIL")),
            "blocks": bool(binding_qids),
            "message": ("required roles bound exactly" if binding_obj is not None and not binding_obj.needs_input
                        and not any(q.get("id") == "zone_binding.role_overlap" for q in questions)
                        else "zone binding needs explicit input / conflict"),
        },
        {
            "id": "factors",
            "status": ("PASS" if not any(q.get("kind", "").startswith("factor")
                                        or q.get("kind") in (
                                            "unsupported_factor", "missing_factor",
                                            "invalid_factor_value", "missing_mesh_variant",
                                            "missing_delta_variant", "ambiguous_delta_variant",
                                            "variant_delta_mismatch", "variant_delta_undeclared",
                                            "duplicate_factor_alias", "invalid_mesh_variant",
                                            "duplicate_mesh_variant", "invalid_variant_delta",
                                            "mesh_file_not_found")
                                        for q in questions)
                       else "FAIL"),
            "blocks": any(q.get("kind") in (
                "unsupported_factor", "missing_factor", "invalid_factor_value",
                "missing_mesh_variant", "missing_delta_variant",
                "ambiguous_delta_variant", "variant_delta_mismatch",
                "variant_delta_undeclared", "duplicate_factor_alias") for q in questions),
            "message": "supported factors expanded deterministically; unsupported/missing listed",
        },
        {
            "id": "reference_flow",
            "status": ("PASS" if not ref_flow_qids else "FAIL"),
            "blocks": bool(ref_flow_qids),
            "message": ("reference/flow conditions present" if not ref_flow_qids
                        else "reference/flow input missing or invalid"),
        },
        {
            "id": "solver_preflight",
            "status": "NOT_RUN",
            "blocks": False,
            "message": "plan is dry-run only; no solver/preflight execution performed",
        },
    ]
    plan["validation"] = {"checked_at": now_iso(), "checks": checks}
    plan["plan_hash"] = compute_plan_hash(plan)
    return plan


def iter_cases(plan: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Return the plan's deterministic case list (does not execute anything)."""
    cases = plan.get("cases") if isinstance(plan, Mapping) else None
    return list(cases) if isinstance(cases, list) else []


def dry_run(plan_or_goal: Any = None, **kwargs: Any) -> Dict[str, Any]:
    """Return a compact offline review/dry-run summary; never executes."""
    if isinstance(plan_or_goal, Mapping) and "cases" in plan_or_goal and "plan_hash" in plan_or_goal:
        plan = dict(plan_or_goal)
    else:
        plan = build_study_plan(plan_or_goal, **kwargs)
    cases = iter_cases(plan)
    preview = []
    for c in cases:
        preview.append({
            "case_id": c.get("case_id"),
            "config_name": c.get("config_name"),
            "variant_key": c.get("mesh_variant_key"),
            "conditions": _jsonable_copy(c.get("conditions") or {}),
            "readiness": c.get("readiness"),
            "status": c.get("status"),
            "blocking_questions": list(c.get("blocking_questions") or []),
        })
    return {
        "plan_id": plan.get("plan_id"),
        "plan_hash": plan.get("plan_hash"),
        "status": plan.get("status"),
        "case_count": len(cases),
        "ready_case_count": sum(1 for c in cases if c.get("readiness") == "ready_for_review"),
        "blocked_case_count": sum(1 for c in cases if c.get("readiness") != "ready_for_review"),
        "needs_input": plan.get("status") == "needs_input",
        "missing_inputs": [
            {"id": q.get("id"), "kind": q.get("kind"),
             "prompt": q.get("prompt"), "required_for": q.get("required_for")}
            for q in (plan.get("questions") or []) if q.get("required", True)
        ],
        "unsupported_factors": plan.get("study", {}).get("unsupported_factors", {}),
        "unmodeled_conditions": plan.get("study", {}).get("unmodeled_conditions", {}),
        "assumptions": list(plan.get("assumptions") or []),
        "case_preview": preview,
        "executed": False,
        "solver_started": False,
        "report_generated": False,
        "artifacts_written": False,
    }


def render_case_solver_config(plan: Mapping[str, Any], case: Mapping[str, Any]
                              ) -> Optional[Dict[str, Any]]:
    """Build a pure solver-YAML config dict for a ready case; None if blocked.

    Only solver-necessary fields are emitted.  Derived outputs / stability /
    plan hash / review / assumptions never enter the solver YAML.
    """
    if not isinstance(plan, Mapping) or not isinstance(case, Mapping):
        return None
    if case.get("readiness") != "ready_for_review":
        return None
    if case.get("blocking_questions"):
        return None
    binding = plan.get("zone_binding") or {}
    b = binding.get("bindings") or {}
    far_zones = (b.get("farfield") or {}).get("zones") or []
    wall_zones = (b.get("force_wall") or {}).get("zones") or []
    if len(far_zones) != 1 or not wall_zones:
        return None
    cond = case.get("conditions") or {}
    mach = _finite_num(cond.get("mach"))
    alpha = _finite_num(cond.get("alpha_deg"))
    if mach is None or alpha is None:
        return None
    variant = case.get("variant") or {}
    mesh_file = variant.get("mesh_file")
    if not mesh_file:
        return None
    ref = plan.get("reference") or {}
    flow = plan.get("flow") or {}
    axes = plan.get("axes") or {}
    study = plan.get("study") or {}
    outputs_map = plan.get("outputs") or {}
    needs_moments = any(
        any(str(n).startswith("reference.moment_center")
            for n in (entry.get("needs") or []))
        for entry in outputs_map.values()
        if isinstance(entry, Mapping)
    )
    farfield = str(far_zones[0])
    wall_list = [str(x) for x in wall_zones]
    # boundary: farfield + explicit physical wall zones
    boundaries: Dict[str, Any] = {}
    far_spec: Dict[str, Any] = {"type": "pressure-far-field", "mach": float(mach)}
    if flow.get("gauge_pressure_pa") is not None:
        far_spec["gauge_pressure"] = float(flow["gauge_pressure_pa"])
    if flow.get("static_temperature_k") is not None:
        far_spec["temperature"] = float(flow["static_temperature_k"])
    rad = math.radians(float(alpha))
    far_spec["direction"] = [math.cos(rad), math.sin(rad), 0.0]
    boundaries[farfield] = far_spec
    for wall in wall_list:
        if wall != farfield:
            boundaries[wall] = {"type": "wall"}
    results_cfg: Dict[str, Any] = {"forces": wall_list}
    if needs_moments:
        results_cfg["moments"] = wall_list
    if ref.get("moment_center") is not None:
        results_cfg["moment_center"] = list(ref["moment_center"])
    ref_cfg: Dict[str, Any] = {}
    if ref.get("S_ref_m2") is not None:
        ref_cfg["area"] = float(ref["S_ref_m2"])
    if ref.get("d_ref_m") is not None:
        ref_cfg["length"] = float(ref["d_ref_m"])
    if flow.get("velocity_m_s") is not None:
        ref_cfg["velocity"] = float(flow["velocity_m_s"])
    if flow.get("density_kg_m3") is not None:
        ref_cfg["density"] = float(flow["density_kg_m3"])
    for src_key, dst_key in (("lift_axis", "lift_axis"),
                             ("drag_axis", "drag_axis"),
                             ("moment_axis", "moment_axis")):
        if axes.get(src_key) in ("x", "y", "z"):
            ref_cfg[dst_key] = axes[src_key]
    if ref_cfg:
        results_cfg["reference"] = ref_cfg

    solver_setup = plan.get("solver_setup") or {}
    fluid_cfg: Dict[str, Any] = {}
    for k in ("model", "viscosity_model", "time", "energy"):
        if k in solver_setup and solver_setup[k] is not None:
            fluid_cfg[k] = solver_setup[k]
    if flow.get("operating_pressure_pa") is not None:
        fluid_cfg["operating_pressure"] = float(flow["operating_pressure_pa"])
    if flow.get("static_temperature_k") is not None:
        fluid_cfg["temperature"] = float(flow["static_temperature_k"])
    if flow.get("energy") is not None:
        fluid_cfg["energy"] = bool(flow["energy"])
    geometry_cfg: Dict[str, Any] = {
        "file": "",
        "units": str(solver_setup.get("geometry_units")
                     or (plan.get("mesh_inventory") or {}).get("units")
                     or "m"),
    }
    if ref.get("d_ref_m") is not None:
        geometry_cfg["reference_length"] = float(ref["d_ref_m"])
    cfg: Dict[str, Any] = {
        "name": str(case.get("config_name")),
        "dimension": str(solver_setup.get("dimension") or "3d"),
        "mesh_mode": str(solver_setup.get("mesh_mode") or "manual"),
        "case_file": str(mesh_file),
        "geometry": geometry_cfg,
        "boundary": {"boundaries": boundaries},
        "results": results_cfg,
        "report": {"auto": False, "format": "md"},
        "output_dir": str(case.get("output_dir") or "runs/" + str(case.get("case_id"))),
    }
    if fluid_cfg:
        cfg["fluid"] = fluid_cfg
    solve_cfg = dict(plan.get("solve") or {})
    if solve_cfg:
        cfg["solve"] = _jsonable_copy(solve_cfg)
    return cfg


def render_case_yaml(plan: Mapping[str, Any], case: Mapping[str, Any]) -> Optional[str]:
    """Render solver YAML text for a ready case (None if blocked)."""
    cfg = render_case_solver_config(plan, case)
    if cfg is None:
        return None
    try:
        import yaml
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("PyYAML is required to render case YAML") from exc
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


def render_plan_markdown(plan: Mapping[str, Any]) -> str:
    """Compact human-reviewable plan summary (not a solver report)."""
    lines: List[str] = []
    lines.append(f"# Study plan {plan.get('plan_id', '?')}")
    lines.append("")
    lines.append(f"- status: **{plan.get('status', '?')}**")
    lines.append(f"- plan_version: {plan.get('plan_version', '?')}")
    lines.append(f"- plan_hash: `{plan.get('plan_hash', '')}`")
    lines.append(f"- created_at: {plan.get('created_at', '')}")
    template = plan.get("template") or {}
    lines.append(f"- template: {template.get('id', '?')} / {template.get('analysis_type', '?')}")
    lines.append(f"- case_count: {plan.get('case_count', 0)}")
    goal = plan.get("goal") or {}
    if goal.get("summary"):
        lines.append(f"- goal: {goal.get('summary')}")
    lines.append(f"- outputs: {', '.join(goal.get('canonical_outputs') or []) or '-'}")
    lines.append("")
    lines.append("## Cases")
    lines.append("")
    lines.append("| case_id | readiness | status | variant | mach | alpha_deg | delta_deg |")
    lines.append("|---|---|---|---|---|---|---|")
    for c in iter_cases(plan):
        cond = c.get("conditions") or {}
        lines.append(
            "| {case} | {ready} | {status} | {variant} | {mach} | {alpha} | {delta} |".format(
                case=c.get("case_id"), ready=c.get("readiness"),
                status=c.get("status"), variant=c.get("mesh_variant_key"),
                mach=cond.get("mach"), alpha=cond.get("alpha_deg"),
                delta=cond.get("delta_deg")))
    lines.append("")
    lines.append("## Questions")
    lines.append("")
    qs = plan.get("questions") or []
    if not qs:
        lines.append("- none")
    for q in qs:
        lines.append(f"- `{q.get('id')}`: {q.get('prompt')}")
    lines.append("")
    lines.append("## Assumptions")
    lines.append("")
    for a in plan.get("assumptions") or []:
        confirm = " (needs user confirmation)" if a.get("needs_user_confirmation") else ""
        lines.append(f"- {a.get('id')}: {a.get('text')}{confirm}")
    lines.append("")
    lines.append("## Notes")
    lines.append("")
    lines.append("- Dry-run only: no Fluent launch, no solver execution, no result report written.")
    lines.append("- Derived stability/control outputs are postprocessor NOT_RUN placeholders and are excluded from solver YAML.")
    return "\n".join(lines) + "\n"


def write_study_bundle(plan: Mapping[str, Any], out_dir: str | os.PathLike,
                       *, write_yaml: bool = True) -> Dict[str, Any]:
    """Write plan.json, plan.md and (ready cases only) YAML drafts offline."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    plan_path = out / "plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    md_path = out / "plan.md"
    md_path.write_text(render_plan_markdown(plan), encoding="utf-8")
    written: List[str] = []
    skipped: List[str] = []
    if write_yaml:
        for case in iter_cases(plan):
            if case.get("readiness") != "ready_for_review":
                skipped.append(str(case.get("case_id")))
                continue
            text = render_case_yaml(plan, case)
            if text is None:
                skipped.append(str(case.get("case_id")))
                continue
            target = out / str(case.get("yaml_relpath"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            written.append(str(target))
    return {
        "out_dir": str(out.resolve()),
        "plan_json": str(plan_path),
        "plan_md": str(md_path),
        "plan_hash": plan.get("plan_hash"),
        "case_yaml_written": written,
        "skipped_cases": skipped,
        "executed": False,
        "report_written": False,
    }
