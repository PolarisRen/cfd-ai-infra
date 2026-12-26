"""Per-job focus metrics for the read-only workbench overview.

The ledger is a small sidecar JSON file (``<data_root>/job_focus.json`` by
default; override with ``CFDAUTOPIPE_JOB_FOCUS_FILE``).  It is deliberately
separate from immutable ``job_meta.json``, progress events and result/snapshot
evidence.  Only the controlled CLI in this module and the single user-confirmed
``POST /api/job_focus`` workbench endpoint write it:

    python -m cfdautopipe.job_focus set --job-id <job_id> --metrics lift,roll_moment
    python -m cfdautopipe.job_focus clear --job-id <job_id>
    python -m cfdautopipe.job_focus list

Selectors ``--study-id`` / ``--trial-id`` are also accepted by ``set`` and
``clear`` so a focus list can be prepared before a future job appears.  The
HTTP workbench API reads this ledger and exposes only that one controlled write
endpoint for focus confirmation; all other endpoints are read-only and POSTs such
as run/approve/cancel or other paths return 404.
The separate run-derived ``<run_dir>/focus_metrics.json`` sidecar is written
only by run/postprocess scripts via :func:`write_focus_metrics_sidecar`; the
HTTP API only reads it as final-result evidence.

Every displayed value is read from an existing real record (progress event
samples, reconstructed metrics, or final result/snapshot artifacts).  Missing
data is never zero-filled, extrapolated, or substituted with a different force
component.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
FOCUS_CONFIG_VERSION = 1
FOCUS_SCHEMA_VERSION = "workbench.job_focus.v1"
FOCUS_REGISTRY_VERSION = 1
FOCUS_FILENAME = "job_focus.json"
FOCUS_METRICS_FILENAME = "focus_metrics.json"
FOCUS_METRICS_SCHEMA = "cfdautopipe.focus_metrics.v1"
MAX_METRICS = 4
MAX_CONFIG_BYTES = 1024 * 1024
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
MAX_NOTE_LEN = 500
DEFAULT_METRIC_IDS: Tuple[str, ...] = ("continuity", "total_force_x", "roll_moment")
_ACTIVE_STATUSES = ("pending_approval", "queued", "running")
_TABLES = ("jobs", "studies", "trials")
_SELECTOR_TABLE = {"job_id": "jobs", "study_id": "studies", "trial_id": "trials"}


class FocusConfigError(ValueError):
    """Invalid focus configuration, selector or CLI argument."""


# ---------------------------------------------------------------------------
# Metric registry (single source of truth for ids, labels, units and timing)
# ---------------------------------------------------------------------------
_SPECS: Sequence[Dict[str, Any]] = (
    {
        "id": "lift", "label_zh": "升力", "label_en": "Lift",
        "unit": "N", "category": "force", "timing": "final_result",
        "source_field": "snapshot.forces.wind_N.lift",
        "availability_zh": "仅最终结果（风轴归一化力报告；后端若上报真实每步风轴分量则自动按步显示）",
        "availability_en": "Final result only (wind-axis normalized force report; a real per-step wind-axis sample, if later reported, is shown automatically)",
        "note_zh": "升力取风轴 lift，不是机体 X 向力，也不由净力 X 冒充。",
        "note_en": "Lift is the wind-axis lift component, never body X force or net force X.",
    },
    {
        "id": "drag", "label_zh": "阻力", "label_en": "Drag",
        "unit": "N", "category": "force", "timing": "final_result",
        "source_field": "snapshot.forces.wind_N.drag",
        "availability_zh": "仅最终结果（风轴归一化力报告）",
        "availability_en": "Final result only (wind-axis normalized force report)",
        "note_zh": "阻力取风轴 drag，不是机体 X 向力。",
        "note_en": "Drag is the wind-axis drag component, never body X force.",
    },
    {
        "id": "side_force", "label_zh": "侧向力", "label_en": "Side force",
        "unit": "N", "category": "force", "timing": "final_result",
        "source_field": "snapshot.forces.wind_N.side",
        "availability_zh": "仅当归一化力报告显式给出风轴 side 分量时可用",
        "availability_en": "Only when the normalized force report explicitly provides the wind-axis side component",
        "note_zh": "当前二维 XY 流动方向只报告 drag/lift；side 未上报时显示不适用，不用 Fz 冒充。",
        "note_en": "For the current 2-D XY flow direction only drag/lift are reported; an unreported side value is not replaced by Fz.",
    },
    {
        "id": "roll_moment", "label_zh": "横滚力矩 Mx", "label_en": "Rolling moment Mx",
        "unit": "N·m", "category": "moment", "timing": "live_step_or_final_result",
        "source_field": "moments.net_total_moment[0] / snapshot.moments.body_Nm.Mx",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力矩向量的 X 分量（绕 X 轴的横滚/滚转力矩），单位 N·m；不是报告系数。",
        "note_en": "Body-axis total moment vector X component (rolling moment about X), in N·m; not a reported coefficient.",
    },
    {
        "id": "pitch_moment", "label_zh": "俯仰力矩 My", "label_en": "Pitching moment My",
        "unit": "N·m", "category": "moment", "timing": "live_step_or_final_result",
        "source_field": "moments.net_total_moment[1] / snapshot.moments.body_Nm.My",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力矩向量的 Y 分量，单位 N·m；不是报告系数。",
        "note_en": "Body-axis total moment vector Y component, in N·m; not a reported coefficient.",
    },
    {
        "id": "yaw_moment", "label_zh": "偏航力矩 Mz", "label_en": "Yawing moment Mz",
        "unit": "N·m", "category": "moment", "timing": "live_step_or_final_result",
        "source_field": "moments.net_total_moment[2] / snapshot.moments.body_Nm.Mz",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力矩向量的 Z 分量，单位 N·m；不是报告系数。",
        "note_en": "Body-axis total moment vector Z component, in N·m; not a reported coefficient.",
    },
    {
        "id": "CL", "label_zh": "升力系数 CL", "label_en": "Lift coefficient CL",
        "unit": "1", "category": "coefficient", "timing": "live_step_or_final_result",
        "source_field": "snapshot.coefficients.CL / result.forces.CL / events.forces.CL",
        "availability_zh": "每步实时（若样本含 CL）或最终抽取/最终结果（归一化力报告）",
        "availability_en": "Per-step live if the sample carries CL, otherwise final extraction/final result from the normalized force report",
    },
    {
        "id": "CD", "label_zh": "阻力系数 CD", "label_en": "Drag coefficient CD",
        "unit": "1", "category": "coefficient", "timing": "live_step_or_final_result",
        "source_field": "snapshot.coefficients.CD / result.forces.CD / events.forces.CD",
        "availability_zh": "每步实时（若样本含 CD）或最终抽取/最终结果（归一化力报告）",
        "availability_en": "Per-step live if the sample carries CD, otherwise final extraction/final result from the normalized force report",
    },
    {
        "id": "Cx", "label_zh": "轴向力系数 Cx", "label_en": "Axial force coefficient Cx",
        "unit": "1", "category": "coefficient", "timing": "final_result",
        "source_field": "result.raw_forces.net['net-total-force-coeff'][0]",
        "availability_zh": "仅终态最终原始报告（Fluent 报告的总力系数向量 X 分量）；活跃阶段等待最终结果",
        "availability_en": "Final raw report at terminal state only (X component of the solver-reported total force coefficient vector); active jobs wait for the final result",
        "note_zh": "来自最终原始报告的求解器报告系数；不要与归一化 drag 系数 CD 混用。",
        "note_en": "Solver-reported coefficient from the final raw report; do not mix it with the normalized drag coefficient CD.",
    },
    {
        "id": "continuity", "label_zh": "连续性残差", "label_en": "Continuity residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.continuity / samples.continuity",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "energy", "label_zh": "能量残差", "label_en": "Energy residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.energy / samples.energy",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "x_velocity", "label_zh": "X 向速度残差", "label_en": "X-velocity residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.x-velocity / samples.x-velocity",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "y_velocity", "label_zh": "Y 向速度残差", "label_en": "Y-velocity residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.y-velocity / samples.y-velocity",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "z_velocity", "label_zh": "Z 向速度残差", "label_en": "Z-velocity residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.z-velocity / samples.z-velocity",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "nut", "label_zh": "湍流黏性残差", "label_en": "Turbulent viscosity residual",
        "unit": "1", "category": "residual", "timing": "live_step",
        "source_field": "metrics.residuals.latest.nut / samples.nut",
        "availability_zh": "每步迭代实时上报；旧任务仅最终记录可得时显示终值",
        "availability_en": "Per-step live; legacy final-only jobs show a final value only when available",
    },
    {
        "id": "total_force_x", "label_zh": "净总力 X", "label_en": "Net force X",
        "unit": "N", "category": "force", "timing": "live_step_or_final_result",
        "source_field": "events.forces.net_total[0] / snapshot.forces.body_N.Fx",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力 X 分量；仅是原始向量分量，不是升力。",
        "note_en": "Body-axis total force X component; a raw vector component, never lift.",
    },
    {
        "id": "total_force_y", "label_zh": "净总力 Y", "label_en": "Net force Y",
        "unit": "N", "category": "force", "timing": "live_step_or_final_result",
        "source_field": "events.forces.net_total[1] / snapshot.forces.body_N.Fy",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力 Y 分量；不等同于风轴升力 lift。",
        "note_en": "Body-axis total force Y component; not the wind-axis lift.",
    },
    {
        "id": "total_force_z", "label_zh": "净总力 Z", "label_en": "Net force Z",
        "unit": "N", "category": "force", "timing": "live_step_or_final_result",
        "source_field": "events.forces.net_total[2] / snapshot.forces.body_N.Fz",
        "availability_zh": "每步实时（若有真实样本）或最终抽取/最终结果",
        "availability_en": "Per-step live if reported, otherwise final extraction/result",
        "note_zh": "机体坐标系总力 Z 分量；不等同于风轴侧向力 side。",
        "note_en": "Body-axis total force Z component; not the wind-axis side force.",
    },
    {
        "id": "lift_to_drag", "label_zh": "升阻比 L/D", "label_en": "Lift-to-drag ratio",
        "unit": "1", "category": "coefficient", "timing": "live_step_or_final_result",
        "source_field": "CL/CD（终态 result/snapshot 的 CL、CD；活动任务用真实事件 CL、CD）",
        "availability_zh": "终态优先由最终 artifact 的真实 CL/CD 计算；活动任务可用真实事件 CL、CD 计算；CD 为 0 或缺失时不可用",
        "availability_en": "At terminal state computed from real CL/CD in the final artifact, if present; active jobs may use real event CL/CD; unavailable when CD is zero or missing",
        "note_zh": "按气动惯例，L/D = C_L/C_D，为量纲一的风轴升阻比；C_L、C_D 取同一来源层级/同一参考量的真实风轴系数，不用机体轴总力 X 冒充阻力；CD 为 0 或缺失时不计算，绝不用 0 或无穷大填充。",
        "note_en": "By the standard aerodynamic convention L/D = C_L/C_D is the dimensionless wind-axis lift-to-drag ratio; C_L and C_D come from the same source tier/reference quantities and body-axis Fx is never used as drag; never computed when CD is zero or missing, and never filled with zero or infinity.",
    },
    {
        "id": "reattachment_length_ratio", "label_zh": "再附着长度 RL/h", "label_en": "Reattachment length RL/h",
        "unit": "1", "category": "coefficient", "timing": "final_result",
        "source_field": "result.rl_from_tauw_probes[-1]",
        "availability_zh": "仅终态：Bull BFS 真实壁面剪切应力（tau_w）QoI 探针给出的 RL/h 序列最后一个数值；历史运行没有该字段时不可用",
        "availability_en": "Final result only: last value of the real wall shear stress (tau_w) QoI probe series for Bull BFS RL/h; unavailable when an older run lacks the field",
        "note_zh": "再附着长度 RL 除以台阶高度 h（量纲一）；本指标取 run 后处理得到的真实壁面剪切应力 τ_w 探针终值，其定义为下壁面流向剪切由负转正的线性插值零点。Bull (2013) §4.6.2.1 原文以距底壁 0.01h 处流向速度由负转正定义 RL，并以 Table 4.3 对照 Kim et al. (1987) 的 7.0±1；两种定义不可混称（本项目同算例 τ_w 法 6.2989、0.01h 速度法 6.1404）。仅单网格且未严格收敛时，只作对照/趋势，不作验证级结论。",
        "note_en": "Reattachment length RL normalized by step height h (dimensionless). The value is the final real wall-shear-stress (tau_w) probe from run postprocessing, defined by the linear zero crossing where bottom-wall streamwise shear changes from negative to positive. Bull (2013) §4.6.2.1 measured RL on a line 0.01 above the bottom wall by the backward-to-forward streamwise velocity sign change, and compared with Kim et al. (1987) 7.0±1 in Table 4.3. The two definitions must not be conflated (same-run values here: tau_w 6.2989 vs 0.01h velocity 6.1404). With one grid and strict convergence unmet, treat only as a comparison/trend, not validation-level evidence.",
    },
    {
        "id": "max_mach", "label_zh": "最大 Mach", "label_en": "Maximum Mach",
        "unit": "1", "category": "coefficient", "timing": "final_result",
        "source_field": "focus_metrics.json:max_mach / result.max_mach (field_mach_number.csv 的 mach-number 列最大值)",
        "availability_zh": "仅终态：优先读取 run 目录只读派生 sidecar focus_metrics.json 的 max_mach（由最终场导出 CSV 的 mach-number 列取最大值）；缺失时不可用",
        "availability_en": "Final result only: prefers max_mach in the run-directory read-only focus_metrics.json sidecar (maximum of the mach-number column in the final exported field CSV); unavailable when absent",
        "note_zh": "当地 Mach 数为 M = |V|/a（理想气体 a = sqrt(γRT)，量纲一）；本指标取最终导出的真实节点场 mach-number 列的最大值，不用来流 Mach、初始段、旧 run 或解析估计替代。近壁节点最大值受网格/后处理位置影响，仅作终态观察，不作验证级结论。",
        "note_en": "Local Mach number is M = |V|/a (ideal gas a = sqrt(gamma R T), dimensionless); the metric is the maximum of the mach-number column in the real final exported nodal field, never replaced by freestream Mach, an earlier segment, another run, or an analytic estimate. A near-wall nodal maximum depends on mesh/postprocessing location and is a final-state observation, not validation-level evidence.",
    },
    {
        "id": "shock_position_xc", "label_zh": "上表面激波位置 x/c", "label_en": "Upper-surface shock location x/c",
        "unit": "1", "category": "coefficient", "timing": "final_result",
        "source_field": "focus_metrics.json:shock_position_xc / result.shock_position_xc (postprocess_summary.json cp.evaluation_vs_reference.shock_upper_from_Cp.x_over_c)",
        "availability_zh": "仅终态：优先读取 run 目录只读派生 sidecar focus_metrics.json 的 shock_position_xc（后处理由上表面 Cp 正梯度检测得到的 x/c）；缺失时不可用",
        "availability_en": "Final result only: prefers shock_position_xc in the run-directory read-only focus_metrics.json sidecar (upper-surface x/c from Cp positive-gradient detection in postprocess); unavailable when absent",
        "note_zh": "上表面激波位置代理：对最终上表面 Cp(x) 在 x/c∈[0.25,0.86] 内等距取 500 点线性插值，取最大正 dCp/dx 的位置（并要求 dCp/dx>0.25 检测到正梯度）。它是 Cp 梯度代理而非激波中心直接测量，受测点分布/离散与网格影响；本项目的参考 Cp 为二次再分发风洞数据，不能据此作验证级激波捕捉声明。Spalart & Allmaras (1994) 对 RAE2822 的激波位置讨论仅作模型/稳态局限背景，不是本算例对照。",
        "note_en": "Upper-surface shock-location proxy: linearly resample final upper-surface Cp(x) on 500 equally spaced x/c in [0.25,0.86] and take the location of maximum positive dCp/dx (requiring dCp/dx>0.25 to detect a positive gradient). It is a Cp-gradient proxy, not a direct shock-centre measurement, and depends on station spacing and mesh. The reference Cp used here is secondary redistributed wind-tunnel data, so this cannot support a validation-level shock-capturing claim. Spalart & Allmaras (1994) RAE2822 shock-location discussions provide model/steady-state context only and are not a same-case comparison.",
    },
)

METRIC_REGISTRY: Dict[str, Dict[str, Any]] = OrderedDict((spec["id"], dict(spec)) for spec in _SPECS)
METRIC_IDS: Tuple[str, ...] = tuple(METRIC_REGISTRY.keys())
_RESIDUAL_IDS = tuple(mid for mid, spec in METRIC_REGISTRY.items() if spec["category"] == "residual")
_FORCE_IDS = ("lift", "drag", "side_force", "total_force_x", "total_force_y", "total_force_z")
_MOMENT_IDS = ("roll_moment", "pitch_moment", "yaw_moment")
# Cx is intentionally NOT an event-extractable coefficient: its registry
# contract is final raw report only (see _cx_from_result / resolve_metric).
_COEF_IDS = ("CL", "CD")
_FORCE_COMPONENT = {"total_force_x": 0, "total_force_y": 1, "total_force_z": 2}
_MOMENT_COMPONENT = {"roll_moment": 0, "pitch_moment": 1, "yaw_moment": 2}
_WIND_KEYS = {"lift": "lift", "drag": "drag", "side_force": "side"}


def registry_rows() -> List[Dict[str, str]]:
    """Public read-only registry rows (id/labels/unit/category/timing/source)."""
    out: List[Dict[str, str]] = []
    for spec in METRIC_REGISTRY.values():
        out.append({
            "id": spec["id"], "label": spec["label_zh"], "label_zh": spec["label_zh"],
            "label_en": spec["label_en"], "unit": spec["unit"], "category": spec["category"],
            "availability": spec["timing"], "timing": spec["timing"],
            "source_field": spec["source_field"], "availability_zh": spec["availability_zh"],
            "availability_en": spec["availability_en"],
        })
    return out


# ---------------------------------------------------------------------------
# Ledger read / write (atomic, tolerant reads, strict fail-closed writes)
# ---------------------------------------------------------------------------
def focus_file_path(data_root: Optional[os.PathLike[str] | str] = None, *,
                    config_path: Optional[os.PathLike[str] | str] = None,
                    env_override: bool = True) -> Path:
    """Resolve the sidecar ledger path.

    Precedence: explicit ``config_path`` > ``CFDAUTOPIPE_JOB_FOCUS_FILE`` (or
    legacy alias ``CFDAUTOPIPE_JOB_FOCUS_PATH``) > ``<data_root>/job_focus.json``
    > ``centralized_data_root(<repo>)/job_focus.json``.
    """
    if config_path is not None and str(config_path).strip():
        return Path(config_path).expanduser()
    if env_override:
        raw = os.environ.get("CFDAUTOPIPE_JOB_FOCUS_FILE") or os.environ.get("CFDAUTOPIPE_JOB_FOCUS_PATH")
        if raw and str(raw).strip():
            return Path(raw).expanduser()
    if data_root is not None and str(data_root).strip():
        return Path(data_root) / FOCUS_FILENAME
    from cfdautopipe.paths import centralized_data_root
    return centralized_data_root(ROOT) / FOCUS_FILENAME


def _empty_config() -> Dict[str, Any]:
    return {"version": FOCUS_CONFIG_VERSION, "jobs": {}, "studies": {}, "trials": {}}


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        n = float(value)
    elif isinstance(value, str):
        try:
            n = float(value.strip())
        except (TypeError, ValueError):
            return None
    else:
        return None
    return n if math.isfinite(n) else None


def _opt_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _normalise_note_for_read(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    return text[:MAX_NOTE_LEN]


def _dedupe_known_metrics(raw: Any) -> List[str]:
    """Tolerant read-side normalisation (unknown ids ignored, order kept)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        tokens: Iterable[Any] = raw.split(",")
    elif isinstance(raw, (list, tuple, set)):
        tokens = raw
    else:
        return []
    out: List[str] = []
    for token in tokens:
        if not isinstance(token, str):
            continue
        mid = token.strip()
        if mid in METRIC_REGISTRY and mid not in out:
            out.append(mid)
        if len(out) >= MAX_METRICS:
            break
    return out


def normalise_entry(raw: Any) -> Optional[Dict[str, Any]]:
    """Validate/normalise one config entry for tolerant reads."""
    if isinstance(raw, (list, tuple)):
        metrics = _dedupe_known_metrics(raw)
        if not metrics:
            return None
        return {"metrics": metrics}
    if not isinstance(raw, Mapping):
        return None
    metrics = _dedupe_known_metrics(raw.get("metrics"))
    if not metrics:
        return None
    entry: Dict[str, Any] = {"metrics": metrics}
    updated_at = raw.get("updated_at")
    if isinstance(updated_at, str) and updated_at.strip():
        entry["updated_at"] = updated_at.strip()[:64]
    note = _normalise_note_for_read(raw.get("note"))
    if note:
        entry["note"] = note
    return entry


def _read_config_file(path: Path, *, strict: bool) -> Dict[str, Any]:
    try:
        if path.is_symlink():
            raise FocusConfigError("job focus config must not be a symlink")
        if not path.exists():
            return _empty_config()
        st = path.stat()
        if st.st_size > MAX_CONFIG_BYTES:
            raise FocusConfigError("job focus config is too large")
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, Mapping):
            raise FocusConfigError("job focus config root must be a JSON object")
        version = raw.get("version", FOCUS_CONFIG_VERSION)
        if version != FOCUS_CONFIG_VERSION:
            raise FocusConfigError(f"unsupported job focus config version: {version!r}")
        cfg = _empty_config()
        for table in _TABLES:
            src = raw.get(table)
            if not isinstance(src, Mapping):
                continue
            for key, val in src.items():
                if not isinstance(key, str) or not key.strip():
                    continue
                entry = normalise_entry(val)
                if entry is not None:
                    cfg[table][key.strip()] = entry
        return cfg
    except FocusConfigError:
        if strict:
            raise
        return _empty_config()
    except Exception as exc:  # noqa: BLE001 - missing/corrupt ledger is just "no config"
        if strict:
            raise FocusConfigError(f"job focus config is unreadable: {type(exc).__name__}") from exc
        return _empty_config()


def load_config(data_root: Optional[os.PathLike[str] | str] = None, *,
                config_path: Optional[os.PathLike[str] | str] = None,
                strict: bool = False) -> Dict[str, Any]:
    """Load the ledger; missing/corrupt JSON yields an empty config when tolerant."""
    path = focus_file_path(data_root, config_path=config_path)
    return _read_config_file(path, strict=strict)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
        tmp = None  # type: ignore[assignment]
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def write_focus_metrics_sidecar(run_dir: os.PathLike[str] | str,
                                metrics: Mapping[str, Any], *,
                                job_id: Optional[str] = None,
                                generated_at: Any = None) -> Path:
    """Write the read-only-derived ``focus_metrics.json`` sidecar in a run dir.

    This helper is for run/postprocess scripts (never for the read-only HTTP
    API).  It writes only the new sidecar file atomically and never touches an
    existing ``result.json`` / ``run.json`` / case/data artifact.  Each metric
    entry records the real value plus source, derivation, source SHA-256 and
    timestamp; an unavailable metric is stored as ``null``.
    """
    run_path = Path(run_dir).expanduser()
    try:
        if run_path.is_symlink() or not run_path.is_dir():
            raise FocusConfigError("focus metrics sidecar target must be an existing non-symlink run directory")
    except OSError as exc:
        raise FocusConfigError(f"focus metrics sidecar target is unreadable: {type(exc).__name__}") from exc
    if not isinstance(metrics, Mapping):
        raise FocusConfigError("focus metrics sidecar metrics must be a mapping")
    stamp = _now_iso(generated_at)
    clean_metrics: Dict[str, Any] = {}
    for raw_id, entry in metrics.items():
        mid = str(raw_id or "").strip()
        if mid not in METRIC_REGISTRY:
            raise FocusConfigError(f"unknown metric id for focus metrics sidecar: {raw_id!r}")
        if entry is None:
            clean_metrics[mid] = None
            continue
        if not isinstance(entry, Mapping):
            raise FocusConfigError(f"focus metrics sidecar entry for {mid} must be an object or null")
        raw_value = entry.get("value")
        if raw_value is None:
            clean_metrics[mid] = None
            continue
        val = _finite(raw_value)
        if val is None:
            raise FocusConfigError(f"focus metrics sidecar value for {mid} must be a finite number or null")
        source = entry.get("source")
        derivation = entry.get("derivation")
        source_sha = entry.get("source_sha256")
        for name, text in (("source", source), ("derivation", derivation),
                           ("source_sha256", source_sha)):
            if not isinstance(text, str) or not text.strip():
                raise FocusConfigError(f"focus metrics sidecar entry for {mid} needs non-empty {name}")
        item: Dict[str, Any] = {
            "value": float(val),
            "source": source.strip(),
            "derivation": derivation.strip(),
            "source_sha256": source_sha.strip().lower(),
            "generated_at": _now_iso(entry.get("generated_at") or generated_at),
        }
        for key in ("source_bytes", "source_rows"):
            got = _opt_int(entry.get(key))
            if got is not None:
                item[key] = got
        for key in ("secondary_source", "secondary_source_sha256", "note"):
            got = entry.get(key)
            if isinstance(got, str) and got.strip():
                item[key] = got.strip()
        clean_metrics[mid] = item
    doc: Dict[str, Any] = {
        "schema": FOCUS_METRICS_SCHEMA,
        "generated_at": stamp,
        "metrics": clean_metrics,
    }
    if isinstance(job_id, str) and job_id.strip():
        doc["job_id"] = job_id.strip()
    target = run_path / FOCUS_METRICS_FILENAME
    try:
        if target.is_symlink():
            raise FocusConfigError("focus metrics sidecar path must not be a symlink")
    except OSError as exc:
        raise FocusConfigError(f"focus metrics sidecar path is unreadable: {type(exc).__name__}") from exc
    _atomic_write_json(target, doc)
    return target


def _now_iso(now: Any = None) -> str:
    if isinstance(now, datetime):
        dt = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if isinstance(now, str) and now.strip():
        return now.strip()
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_selector(*, job_id: Any = None, study_id: Any = None,
                       trial_id: Any = None) -> Tuple[str, str]:
    provided = [(k, v) for k, v in (("job_id", job_id), ("study_id", study_id),
                                    ("trial_id", trial_id)) if v is not None]
    if len(provided) != 1:
        raise FocusConfigError("provide exactly one of --job-id / --study-id / --trial-id")
    kind, raw = provided[0]
    if not isinstance(raw, str) or not raw.strip():
        raise FocusConfigError(f"{kind} must be a non-empty string")
    value = raw.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise FocusConfigError(f"{kind} contains control characters")
    if len(value) > 200:
        raise FocusConfigError(f"{kind} is too long")
    if kind == "job_id":
        from cfdautopipe.job_progress import validate_job_id
        if not validate_job_id(value):
            raise FocusConfigError("invalid job id (expected ^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$)")
    return kind, value


def validate_metrics(raw: Any) -> List[str]:
    """Strict CLI validation: unknown ids, empty input and >4 distinct items fail."""
    if raw is None:
        raise FocusConfigError("--metrics is required (comma-separated metric ids)")
    if isinstance(raw, str):
        tokens: List[Any] = [raw]
    elif isinstance(raw, (list, tuple)):
        tokens = list(raw)
    else:
        raise FocusConfigError("metrics must be a comma-separated string or a list")
    flat: List[str] = []
    for token in tokens:
        if isinstance(token, str):
            flat.extend(part.strip() for part in token.split(","))
        else:
            raise FocusConfigError("metric ids must be strings")
    out: List[str] = []
    unknown: List[str] = []
    for mid in flat:
        if not mid:
            continue
        if mid not in METRIC_REGISTRY:
            unknown.append(mid)
            continue
        if mid not in out:
            out.append(mid)
    if unknown:
        raise FocusConfigError(
            "unknown metric id(s): " + ", ".join(unknown) +
            "; supported: " + ", ".join(METRIC_IDS))
    if not out:
        raise FocusConfigError("at least one metric id is required")
    if len(out) > MAX_METRICS:
        raise FocusConfigError(f"at most {MAX_METRICS} focus metrics per task (got {len(out)})")
    return out


def validate_note(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise FocusConfigError("note must be a string")
    text = raw.strip()
    if any(ord(ch) < 32 and ch not in "\t" for ch in text):
        raise FocusConfigError("note contains control characters")
    if len(text) > MAX_NOTE_LEN:
        raise FocusConfigError(f"note is too long (max {MAX_NOTE_LEN} characters)")
    return text or None


def set_focus(metrics: Any, *, job_id: Any = None, study_id: Any = None,
              trial_id: Any = None, note: Any = None,
              data_root: Optional[os.PathLike[str] | str] = None,
              config_path: Optional[os.PathLike[str] | str] = None,
              now: Any = None) -> Dict[str, Any]:
    kind, selector = _validate_selector(job_id=job_id, study_id=study_id, trial_id=trial_id)
    ids = validate_metrics(metrics)
    clean_note = validate_note(note)
    path = focus_file_path(data_root, config_path=config_path)
    cfg = _read_config_file(path, strict=True)
    entry: Dict[str, Any] = {"metrics": ids, "updated_at": _now_iso(now)}
    if clean_note:
        entry["note"] = clean_note
    table = _SELECTOR_TABLE[kind]
    cfg[table][selector] = entry
    _atomic_write_json(path, cfg)
    return {"ok": True, "action": "set", "target": {"type": kind, "id": selector},
            "entry": entry, "config_path": str(path), "config": cfg}


def clear_focus(*, job_id: Any = None, study_id: Any = None, trial_id: Any = None,
                data_root: Optional[os.PathLike[str] | str] = None,
                config_path: Optional[os.PathLike[str] | str] = None) -> Dict[str, Any]:
    kind, selector = _validate_selector(job_id=job_id, study_id=study_id, trial_id=trial_id)
    path = focus_file_path(data_root, config_path=config_path)
    cfg = _read_config_file(path, strict=True)
    table = _SELECTOR_TABLE[kind]
    removed = selector in cfg[table]
    if removed:
        del cfg[table][selector]
        _atomic_write_json(path, cfg)
    return {"ok": True, "action": "clear", "target": {"type": kind, "id": selector},
            "removed": removed, "config_path": str(path), "config": cfg}


# ---------------------------------------------------------------------------
# Read-only JSON artifact cache / resolution
# ---------------------------------------------------------------------------
_JSON_CACHE: "OrderedDict[Tuple[str, int, int], Any]" = OrderedDict()
_JSON_CACHE_LOCK = threading.RLock()
_JSON_CACHE_MAX = 48


def _read_json_cached(path: Path, limit: int = MAX_ARTIFACT_BYTES) -> Optional[Any]:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        st = path.stat()
        if st.st_size <= 0 or st.st_size > limit:
            return None
        key = (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None
    with _JSON_CACHE_LOCK:
        if key in _JSON_CACHE:
            _JSON_CACHE.move_to_end(key)
            return _JSON_CACHE[key]
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - a half-written/bad artifact is simply unavailable
        return None
    with _JSON_CACHE_LOCK:
        _JSON_CACHE[key] = doc
        _JSON_CACHE.move_to_end(key)
        while len(_JSON_CACHE) > _JSON_CACHE_MAX:
            _JSON_CACHE.popitem(last=False)
    return doc


def _find_single_file(directory: Path, suffix: str) -> Optional[Path]:
    try:
        cands = sorted(
            (p for p in directory.iterdir()
             if p.is_file() and not p.is_symlink() and not p.name.startswith(".")
             and p.name.endswith(suffix)),
            key=lambda p: p.name)
    except OSError:
        return None
    return cands[0] if cands else None


def _safe_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:  # noqa: BLE001
        return False


def _vec3(value: Any) -> Optional[List[float]]:
    """Accept [x,y,z], {x,y,z}, {Fx,Fy,Fz} or {Mx,My,Mz} vectors only."""
    if isinstance(value, Mapping):
        for key in ("vector", "vec", "value", "total", "net_total", "body_N", "body_Nm"):
            if key in value and value.get(key) is not None:
                nested = _vec3(value.get(key))
                if nested is not None:
                    return nested
        out: List[float] = []
        for keys in (("x", "X", "fx", "Fx", "FX", "mx", "Mx", "MX"),
                     ("y", "Y", "fy", "Fy", "FY", "my", "My", "MY"),
                     ("z", "Z", "fz", "Fz", "FZ", "mz", "Mz", "MZ")):
            found: Optional[float] = None
            for key in keys:
                if key in value:
                    found = _finite(value.get(key))
                    if found is not None:
                        break
            if found is None:
                return None
            out.append(found)
        return out
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        comps = [_finite(value[0]), _finite(value[1]), _finite(value[2])]
        if any(c is None for c in comps):
            return None
        return [float(c) for c in comps]  # type: ignore[arg-type]
    return None


def _residual_matches(metric_id: str, eq: Any) -> bool:
    s = str(eq or "").strip().lower().replace("_", "-")
    compact = s.replace("-", "").replace(" ", "")
    if metric_id == "continuity":
        return "continu" in s
    if metric_id == "energy":
        return "energy" in s
    if metric_id == "nut":
        return ("nut" in s) or ("turb" in s) or ("visc" in s)
    axis = metric_id[0] if metric_id.endswith("_velocity") else ""
    if axis in ("x", "y", "z"):
        return compact in (axis + "velocity", axis + "vel", "v" + axis, axis) or (axis + "-velocity") in s
    return False


def _payload_metric(payload: Any, metric_id: str) -> Optional[Tuple[float, str]]:
    """Extract one metric from a recorded force/moment payload (never invents)."""
    if not isinstance(payload, Mapping):
        return None
    if metric_id in _WIND_KEYS:
        key = _WIND_KEYS[metric_id]
        wind = payload.get("wind_N")
        if isinstance(wind, Mapping):
            val = _finite(wind.get(key))
            if val is not None:
                return val, f"wind_N.{key}"
        return None
    if metric_id in _FORCE_COMPONENT:
        idx = _FORCE_COMPONENT[metric_id]
        vec: Optional[List[float]] = None
        for key in ("net_total", "body_N", "total_force", "net_force"):
            if key in payload:
                vec = _vec3(payload.get(key))
                if vec is not None:
                    return vec[idx], f"{key}[{idx}]"
        if any(k in payload for k in ("Fx", "Fy", "Fz", "fx", "fy", "fz")):
            vec = _vec3(payload)
            if vec is not None:
                return vec[idx], f"Fx/Fy/Fz[{idx}]"
        return None
    if metric_id in _MOMENT_COMPONENT:
        idx = _MOMENT_COMPONENT[metric_id]
        for key in ("net_total_moment", "body_Nm", "total_moment", "net_moment", "moment_vector"):
            if key in payload:
                vec = _vec3(payload.get(key))
                if vec is not None:
                    return vec[idx], f"{key}[{idx}]"
        if any(k in payload for k in ("Mx", "My", "Mz", "mx", "my", "mz")):
            vec = _vec3(payload)
            if vec is not None:
                return vec[idx], f"Mx/My/Mz[{idx}]"
        return None
    if metric_id in ("CL", "CD"):
        for key in (metric_id, metric_id.lower()):
            val = _finite(payload.get(key))
            if val is not None:
                return val, key
        coeff = payload.get("coefficients")
        if isinstance(coeff, Mapping):
            val = _finite(coeff.get(metric_id))
            if val is not None:
                return val, f"coefficients.{metric_id}"
        return None
    return None


def _wind_from_normalized(forces: Any) -> Optional[Dict[str, Any]]:
    """Mirror run_snapshot wind projection from a normalized force report.

    Only a complete normalized report (``net_total`` + ``flow_direction``) is
    accepted; raw Fluent per-zone rows are never interpreted here.
    """
    if not isinstance(forces, Mapping) or forces.get("forces_complete") is not True:
        return None
    net = _vec3(forces.get("net_total"))
    flow = forces.get("flow_direction")
    if net is None or not isinstance(flow, (list, tuple)) or len(flow) < 2:
        return None
    fx0, fy0 = _finite(flow[0]), _finite(flow[1])
    if fx0 is None or fy0 is None:
        return None
    norm = math.hypot(fx0, fy0)
    if norm <= 0:
        return None
    fx, fy = fx0 / norm, fy0 / norm
    return {
        "drag": net[0] * fx + net[1] * fy,
        "lift": -net[0] * fy + net[1] * fx,
        "side": None,
    }


def _cx_from_result(result: Any) -> Optional[Tuple[float, str]]:
    """Cx comes only from the terminal raw force report, never from events.

    Accepted raw sources are the aggregate Fluent-reported total force
    coefficient vector (``raw_forces.net['net-total-force-coeff'][0]``),
    an equivalent top-level aggregate key, or an unambiguous single-zone raw
    report.  Normalized ``forces.Cx`` and event/sample ``Cx`` are deliberately
    ignored so the registry's final-only contract cannot be bypassed.
    """
    if not isinstance(result, Mapping):
        return None
    raw = result.get("raw_forces")
    if isinstance(raw, Mapping):
        net = raw.get("net")
        if isinstance(net, Mapping):
            vec = net.get("net-total-force-coeff")
            if isinstance(vec, (list, tuple)) and len(vec) >= 1:
                val = _finite(vec[0])
                if val is not None:
                    return val, "result.raw_forces.net['net-total-force-coeff'][0]"
        vec = raw.get("net-total-force-coeff")
        if isinstance(vec, (list, tuple)) and len(vec) >= 1:
            val = _finite(vec[0])
            if val is not None:
                return val, "result.raw_forces['net-total-force-coeff'][0]"
        zones: List[Mapping[str, Any]] = []
        for key, zd in raw.items():
            if key in ("net", "net-along-direction") or not isinstance(zd, Mapping):
                continue
            if "total-force-coeff" in zd:
                zones.append(zd)
        if len(zones) == 1:
            vec = zones[0].get("total-force-coeff")
            if isinstance(vec, (list, tuple)) and len(vec) >= 1:
                val = _finite(vec[0])
                if val is not None:
                    return val, "result.raw_forces.<zone>['total-force-coeff'][0]"
    return None


def _artifact_time(result: Optional[Mapping[str, Any]], snapshot: Optional[Mapping[str, Any]],
                   detail: Mapping[str, Any]) -> Optional[str]:
    candidates: List[Any] = []
    if isinstance(result, Mapping):
        candidates.append(result.get("finished_at"))
    if isinstance(snapshot, Mapping):
        run = snapshot.get("run")
        if isinstance(run, Mapping):
            candidates.append(run.get("finished_at"))
        candidates.append(snapshot.get("created_at"))
    candidates.extend([detail.get("finished_at"), detail.get("updated_at")])
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


class _FocusResolver:
    """One resolution pass over the existing read-only job projections."""

    def __init__(self, data_root: Optional[os.PathLike[str] | str] = None,
                 store_dir: Optional[os.PathLike[str] | str] = None):
        from cfdautopipe.paths import centralized_data_root
        self.data_root = Path(data_root).resolve() if data_root is not None else centralized_data_root(ROOT)
        self.store_dir = Path(store_dir).resolve() if store_dir is not None else self._default_store_dir()
        self._meta_cache: Dict[str, Optional[Mapping[str, Any]]] = {}
        self._art_cache: Dict[str, Dict[str, Any]] = {}
        self._recon_index: Optional[Dict[str, Path]] = None
        self._project_runs_index: Optional[Dict[str, Path]] = None

    def _default_store_dir(self) -> Path:
        from cfdautopipe.job_progress import resolve_store_dir
        try:
            return resolve_store_dir(self.data_root)
        except Exception:  # noqa: BLE001
            return self.data_root / "job_progress"

    # ---- existing artifact discovery (read-only) -----------------------
    def _job_meta(self, detail: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        job_id = str(detail.get("job_id") or "")
        if not job_id:
            return None
        if job_id in self._meta_cache:
            return self._meta_cache[job_id]
        meta: Optional[Mapping[str, Any]] = None
        for candidate in (self.store_dir / job_id / "job_meta.json",
                          self.data_root / "job_progress" / job_id / "job_meta.json"):
            if candidate.is_symlink():
                continue
            doc = _read_json_cached(candidate, limit=2 * 1024 * 1024)
            if isinstance(doc, Mapping):
                meta = doc
                break
        self._meta_cache[job_id] = meta
        return meta

    def _recon_run_dir(self, job_id: str) -> Optional[Path]:
        if not job_id:
            return None
        if self._recon_index is None:
            index: Dict[str, Path] = {}
            try:
                from cfdautopipe.job_progress import _allowed_run_dirs, _stable_reconstructed_id
                route_root = self.data_root / "runs" / "route_b"
                if route_root.is_dir() and not route_root.is_symlink():
                    for run_dir in _allowed_run_dirs(route_root):
                        try:
                            rel_key = "runs/route_b/" + run_dir.resolve().relative_to(route_root.resolve()).as_posix()
                        except Exception:  # noqa: BLE001
                            continue
                        index[_stable_reconstructed_id(rel_key)] = run_dir
            except Exception:  # noqa: BLE001
                index = {}
            self._recon_index = index
        return self._recon_index.get(job_id)

    def _project_run_dir(self, job_id: str) -> Optional[Path]:
        """Find a lifecycle project run directory by its recorded ``job_id``.

        ``RunLifecycle`` writes ``projects/<project>/runs/<run>/run.json`` with
        the job id even when the run lives outside ``data_root`` (in which case
        ``trial_output_ref`` cannot be a data-root-relative path).  This is a
        generic read-only lookup; it does not assume any project or solver name.
        """
        if not job_id:
            return None
        if self._project_runs_index is None:
            index: Dict[str, Path] = {}
            roots: List[Path] = []
            for base in (ROOT / "projects", self.data_root / "projects",
                         self.data_root.parent / "projects"):
                try:
                    root = base.resolve()
                except Exception:  # noqa: BLE001
                    continue
                if root in roots:
                    continue
                try:
                    if not root.is_dir() or root.is_symlink():
                        continue
                except OSError:
                    continue
                roots.append(root)
            for root in roots:
                try:
                    projects = sorted(root.iterdir(), key=lambda p: p.name)
                except OSError:
                    continue
                for project in projects:
                    try:
                        if not project.is_dir() or project.is_symlink():
                            continue
                        runs = project / "runs"
                        if not runs.is_dir() or runs.is_symlink():
                            continue
                        run_dirs = sorted(runs.iterdir(), key=lambda p: p.name)
                    except OSError:
                        continue
                    for run_dir in run_dirs:
                        try:
                            if not run_dir.is_dir() or run_dir.is_symlink():
                                continue
                        except OSError:
                            continue
                        doc = _read_json_cached(run_dir / "run.json", limit=1024 * 1024)
                        if not isinstance(doc, Mapping):
                            continue
                        jid = doc.get("job_id")
                        if not isinstance(jid, str) or not jid.strip():
                            continue
                        if not _safe_under(run_dir, root):
                            continue
                        index.setdefault(jid.strip(), run_dir)
            self._project_runs_index = index
        return self._project_runs_index.get(job_id)

    def _run_dir_from_meta(self, meta: Optional[Mapping[str, Any]]) -> Optional[Path]:
        if not isinstance(meta, Mapping):
            return None
        ref = meta.get("trial_output_ref")
        rel: Optional[str] = None
        if isinstance(ref, str):
            rel = ref
        elif isinstance(ref, Mapping):
            for key in ("run_relpath", "relpath", "dir"):
                if isinstance(ref.get(key), str) and ref.get(key).strip():
                    rel = ref.get(key)
                    break
        if not rel:
            return None
        rel = rel.replace("\\", "/").strip("/")
        if not rel:
            return None
        try:
            run_dir = (self.data_root / rel).resolve()
        except Exception:  # noqa: BLE001
            return None
        if not _safe_under(run_dir, self.data_root):
            return None
        try:
            if not run_dir.is_dir() or run_dir.is_symlink():
                return None
        except OSError:
            return None
        return run_dir

    def _artifacts(self, detail: Mapping[str, Any]) -> Dict[str, Any]:
        job_id = str(detail.get("job_id") or "")
        if job_id in self._art_cache:
            return self._art_cache[job_id]
        meta = self._job_meta(detail)
        run_dir = self._run_dir_from_meta(meta)
        if run_dir is None and job_id:
            run_dir = self._recon_run_dir(job_id)
        if run_dir is None and job_id:
            run_dir = self._project_run_dir(job_id)
        snapshot: Any = None
        result: Any = None
        focus_metrics: Any = None
        if run_dir is not None and run_dir.is_dir() and not run_dir.is_symlink():
            sp = _find_single_file(run_dir, "_snapshot.json")
            rp = _find_single_file(run_dir, "_result.json")
            if rp is None:
                # RunLifecycle writes the canonical final result as ``result.json``
                # (its sibling ``<name>.result.json`` is a summary).  Prefer the
                # canonical file and never accept a symlink.
                canonical = run_dir / "result.json"
                try:
                    if canonical.is_file() and not canonical.is_symlink() \
                            and _safe_under(canonical, run_dir):
                        rp = canonical
                except OSError:
                    rp = None
            if sp is not None:
                got = _read_json_cached(sp, limit=MAX_ARTIFACT_BYTES)
                snapshot = got if isinstance(got, Mapping) else None
            if rp is not None:
                got = _read_json_cached(rp, limit=MAX_ARTIFACT_BYTES)
                result = got if isinstance(got, Mapping) else None
            fp_sidecar = run_dir / FOCUS_METRICS_FILENAME
            try:
                if fp_sidecar.is_file() and not fp_sidecar.is_symlink() \
                        and _safe_under(fp_sidecar, run_dir):
                    got = _read_json_cached(fp_sidecar, limit=MAX_ARTIFACT_BYTES)
                    focus_metrics = got if isinstance(got, Mapping) else None
            except OSError:
                focus_metrics = None
        out = {"meta": meta, "run_dir": run_dir, "snapshot": snapshot, "result": result,
               "focus_metrics": focus_metrics}
        self._art_cache[job_id] = out
        return out

    # ---- selector resolution -------------------------------------------
    def _selector_entry(self, job: Mapping[str, Any], detail: Mapping[str, Any],
                        config: Mapping[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        job_id = str(detail.get("job_id") or job.get("job_id") or "")
        jobs_table = config.get("jobs") if isinstance(config.get("jobs"), Mapping) else {}
        if job_id and job_id in jobs_table:
            entry = normalise_entry(jobs_table.get(job_id))
            if entry is not None:
                return entry, "job"
        studies = config.get("studies") if isinstance(config.get("studies"), Mapping) else {}
        trials = config.get("trials") if isinstance(config.get("trials"), Mapping) else {}
        if studies or trials:
            meta = self._job_meta(detail) or {}
            if studies:
                candidates = [detail.get("study_id"), job.get("study_id"), meta.get("study_id")]
                for sid in candidates:
                    if isinstance(sid, str) and sid in studies:
                        entry = normalise_entry(studies.get(sid))
                        if entry is not None:
                            return entry, "study"
            if trials:
                candidates = [detail.get("trial_id"), job.get("trial_id"), meta.get("trial_id"),
                              detail.get("case_id"), job.get("case_id")]
                for tid in candidates:
                    if isinstance(tid, str) and tid in trials:
                        entry = normalise_entry(trials.get(tid))
                        if entry is not None:
                            return entry, "trial"
                arts = self._artifacts(detail)
                result = arts.get("result")
                if isinstance(result, Mapping) and isinstance(result.get("trial_id"), str):
                    tid = result.get("trial_id")
                    if tid in trials:
                        entry = normalise_entry(trials.get(tid))
                        if entry is not None:
                            return entry, "trial"
        return None, "default"

    # ---- candidate extraction ------------------------------------------
    def _events_candidate(self, detail: Mapping[str, Any], metric_id: str) -> Optional[Dict[str, Any]]:
        if metric_id == "Cx":
            # Final raw report only; never read Cx from events or samples.
            return None
        metrics = detail.get("metrics") if isinstance(detail.get("metrics"), Mapping) else {}
        block = metrics.get("forces" if (metric_id in _FORCE_IDS or metric_id in _COEF_IDS) else "moments")
        if not isinstance(block, Mapping):
            return None
        net = block.get("net")
        top = _payload_metric(net, metric_id)
        if top is None and metric_id in ("CL", "CD"):
            val = _finite(block.get(metric_id.lower()))
            if val is not None:
                top = (val, f"metrics.forces.{metric_id.lower()}")
        samples = block.get("samples") if isinstance(block.get("samples"), list) else []
        sample_hit: Optional[Dict[str, Any]] = None
        for s in reversed(samples):
            if not isinstance(s, Mapping):
                continue
            vals = s.get("values") if isinstance(s.get("values"), Mapping) else s
            hit = _payload_metric(vals, metric_id)
            if hit is not None:
                sample_hit = {"hit": hit, "i": _opt_int(s.get("i")),
                              "at": s.get("at") if isinstance(s.get("at"), str) else None}
                break
        if top is None and sample_hit is None:
            return None
        if top is not None:
            value, field = top
            if sample_hit is not None:
                iteration = sample_hit["i"]
                at = sample_hit["at"] or block.get("updated_at")
            else:
                iteration = _opt_int(net.get("iteration")) if isinstance(net, Mapping) else None
                at = block.get("updated_at")
            # A per-step force/moment payload may carry CL/CD but not the vector
            # requested; ensure sample_hit itself carries the same metric.
            if sample_hit is None and samples:
                # No matched sample: a top-level net value is the final extraction.
                pass
            source_field = f"metrics.{'forces' if (metric_id in _FORCE_IDS or metric_id in _COEF_IDS) else 'moments'}.net ({field})"
        else:
            assert sample_hit is not None
            value, field = sample_hit["hit"]
            iteration = sample_hit["i"]
            at = sample_hit["at"] or block.get("updated_at")
            source_field = f"metrics.{'forces' if (metric_id in _FORCE_IDS or metric_id in _COEF_IDS) else 'moments'}.samples ({field})"
        stage = "live_step" if (iteration is not None and iteration > 0) else "final_extraction"
        if isinstance(at, str) and not at.strip():
            at = None
        if not isinstance(at, str):
            at = None
        return {"value": value, "iteration": iteration, "at": at,
                "source_stage": stage, "source_field": source_field}

    def _events_residual_candidate(self, detail: Mapping[str, Any], metric_id: str) -> Optional[Dict[str, Any]]:
        metrics = detail.get("metrics") if isinstance(detail.get("metrics"), Mapping) else {}
        residuals = metrics.get("residuals")
        if not isinstance(residuals, Mapping):
            return None
        latest = residuals.get("latest") if isinstance(residuals.get("latest"), Mapping) else {}
        samples = residuals.get("samples") if isinstance(residuals.get("samples"), Mapping) else {}
        eqs: List[str] = []
        for source in (latest, samples):
            for eq in source.keys():
                if eq not in eqs and _residual_matches(metric_id, eq):
                    eqs.append(str(eq))
        eqs.sort()
        for eq in eqs:
            value = _finite(latest.get(eq))
            iteration: Optional[int] = None
            seq = samples.get(eq)
            if isinstance(seq, list):
                for pt in reversed(seq):
                    if not isinstance(pt, Mapping):
                        continue
                    v = _finite(pt.get("v"))
                    if v is not None:
                        if value is None:
                            value = v
                        iteration = _opt_int(pt.get("i"))
                        break
            if value is None:
                continue
            at = residuals.get("updated_at")
            return {"value": float(value), "iteration": iteration,
                    "at": at if isinstance(at, str) else None,
                    "source_stage": "live_step", "source_field": f"metrics.residuals.{eq}"}
        return None

    def _final_residual_candidate(self, detail: Mapping[str, Any], metric_id: str) -> Optional[Dict[str, Any]]:
        arts = self._artifacts(detail)
        snap = arts.get("snapshot") if isinstance(arts.get("snapshot"), Mapping) else None
        res = arts.get("result") if isinstance(arts.get("result"), Mapping) else None
        at = _artifact_time(res, snap, detail)
        if isinstance(res, Mapping):
            finals: List[Any] = []
            if isinstance(res.get("residuals_final"), Mapping):
                finals.append(res.get("residuals_final"))
            if isinstance(res.get("residual_series"), Mapping):
                finals.append({k: (v[-1] if isinstance(v, (list, tuple)) and v else None)
                               for k, v in res["residual_series"].items()})
            for mapping in finals:
                for eq, raw in mapping.items():
                    if _residual_matches(metric_id, eq):
                        val = _finite(raw)
                        if val is not None:
                            return {"value": val, "iteration": None, "at": at,
                                    "source_stage": "final_result",
                                    "source_field": f"result.residuals ({eq})"}
        if isinstance(snap, Mapping) and isinstance(snap.get("residuals"), Mapping):
            by = snap["residuals"].get("by_equation")
            if isinstance(by, Mapping):
                for eq, seq in by.items():
                    if not _residual_matches(metric_id, eq):
                        continue
                    val = None
                    if isinstance(seq, (list, tuple)):
                        for raw in reversed(seq):
                            val = _finite(raw)
                            if val is not None:
                                break
                    else:
                        val = _finite(seq)
                    if val is not None:
                        return {"value": val, "iteration": None, "at": at,
                                "source_stage": "final_result",
                                "source_field": f"snapshot.residuals.by_equation.{eq}[-1]"}
        return None

    def _final_candidate(self, detail: Mapping[str, Any], metric_id: str) -> Optional[Dict[str, Any]]:
        arts = self._artifacts(detail)
        snap = arts.get("snapshot") if isinstance(arts.get("snapshot"), Mapping) else None
        res = arts.get("result") if isinstance(arts.get("result"), Mapping) else None
        if snap is None and res is None:
            return None
        at = _artifact_time(res, snap, detail)

        def hit(value: float, field: str) -> Dict[str, Any]:
            return {"value": float(value), "iteration": None, "at": at,
                    "source_stage": "final_result", "source_field": field}

        if metric_id in _WIND_KEYS:
            key = _WIND_KEYS[metric_id]
            forces = snap.get("forces") if isinstance(snap, Mapping) else None
            wind = forces.get("wind_N") if isinstance(forces, Mapping) else None
            if isinstance(wind, Mapping) and isinstance(forces, Mapping) \
                    and forces.get("forces_complete") is not False:
                val = _finite(wind.get(key))
                if val is not None:
                    return hit(val, f"snapshot.forces.wind_N.{key}")
            rf = res.get("forces") if isinstance(res, Mapping) else None
            if isinstance(rf, Mapping) and rf.get("forces_complete") is not False:
                wind2 = rf.get("wind_N")
                if isinstance(wind2, Mapping):
                    val = _finite(wind2.get(key))
                    if val is not None:
                        return hit(val, f"result.forces.wind_N.{key}")
                derived = _wind_from_normalized(rf)
                if derived is not None:
                    val = _finite(derived.get(key))
                    if val is not None:
                        return hit(val, f"result.forces (normalized net_total × flow_direction) [{key}]")
            return None

        if metric_id in _FORCE_COMPONENT:
            idx = _FORCE_COMPONENT[metric_id]
            sf = snap.get("forces") if isinstance(snap, Mapping) else None
            if isinstance(sf, Mapping) and sf.get("forces_complete") is not False:
                vec = _vec3(sf.get("body_N"))
                if vec is not None:
                    return hit(vec[idx], f"snapshot.forces.body_N.{('Fx','Fy','Fz')[idx]}")
            rf = res.get("forces") if isinstance(res, Mapping) else None
            if isinstance(rf, Mapping) and rf.get("forces_complete") is not False:
                vec = _vec3(rf.get("net_total"))
                src = f"result.forces.net_total[{idx}]"
                if vec is None:
                    vec = _vec3(rf.get("body_N"))
                    src = f"result.forces.body_N[{idx}]"
                if vec is not None:
                    return hit(vec[idx], src)
            return None

        if metric_id in _MOMENT_COMPONENT:
            idx = _MOMENT_COMPONENT[metric_id]
            sm = snap.get("moments") if isinstance(snap, Mapping) else None
            if isinstance(sm, Mapping) and sm.get("moments_complete") is not False:
                vec = _vec3(sm.get("body_Nm"))
                if vec is not None:
                    return hit(vec[idx], f"snapshot.moments.body_Nm.{('Mx','My','Mz')[idx]}")
            rm = res.get("moments") if isinstance(res, Mapping) else None
            if isinstance(rm, Mapping) and rm.get("moments_complete") is not False:
                for key in ("net_total_moment", "net_moment", "moment", "body_Nm"):
                    vec = _vec3(rm.get(key))
                    if vec is not None:
                        return hit(vec[idx], f"result.moments.{key}[{idx}]")
            return None

        if metric_id in ("CL", "CD"):
            sc = snap.get("coefficients") if isinstance(snap, Mapping) else None
            if isinstance(sc, Mapping):
                val = _finite(sc.get(metric_id))
                if val is not None:
                    return hit(val, f"snapshot.coefficients.{metric_id}")
            rf = res.get("forces") if isinstance(res, Mapping) else None
            if isinstance(rf, Mapping):
                val = _finite(rf.get(metric_id))
                if val is not None:
                    return hit(val, f"result.forces.{metric_id}")
            rc = res.get("coefficients") if isinstance(res, Mapping) else None
            if isinstance(rc, Mapping):
                val = _finite(rc.get(metric_id))
                if val is not None:
                    return hit(val, f"result.coefficients.{metric_id}")
            return None

        if metric_id == "Cx":
            got = _cx_from_result(res)
            if got is not None:
                return hit(got[0], got[1])
            return None

        if metric_id == "reattachment_length_ratio":
            probes = res.get("rl_from_tauw_probes") if isinstance(res, Mapping) else None
            if not isinstance(probes, (list, tuple)) or not probes:
                return None
            # The registry contract is the last entry of the real probe list
            # (not an earlier probe and not an interpolated/derived substitute).
            val = _finite(probes[-1])
            if val is None:
                return None
            return hit(val, "result.rl_from_tauw_probes[-1]")
        return None

    def _events_coefficient_pair(self, detail: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """Real event CL/CD pair used only to derive the lift-to-drag ratio."""
        cl = self._events_candidate(detail, "CL")
        cd = self._events_candidate(detail, "CD")
        if cl is None or cd is None:
            return None
        cl_val, cd_val = _finite(cl.get("value")), _finite(cd.get("value"))
        if cl_val is None or cd_val is None:
            return None
        cl_iter = _opt_int(cl.get("iteration"))
        cd_iter = _opt_int(cd.get("iteration"))
        live = (cl.get("source_stage") == "live_step" or cd.get("source_stage") == "live_step")
        if live:
            iters = [i for i in (cl_iter, cd_iter) if i is not None and i > 0]
            iteration = max(iters) if iters else None
            stage = "live_step"
        else:
            iteration = None
            stage = "final_extraction"
        return {
            "cl": float(cl_val), "cd": float(cd_val),
            "cl_field": str(cl.get("source_field") or "events CL"),
            "cd_field": str(cd.get("source_field") or "events CD"),
            "stage": stage, "iteration": iteration,
            "at": cd.get("at") or cl.get("at"),
        }

    def _final_coefficient_pair(self, detail: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """CL/CD from final artifacts for the derived L/D metric.

        The existing CL/CD registry resolution is left untouched; this helper
        only adds the real final-result top-level ``CL``/``CD`` (NACA/RAE
        custom-runner result files) and lowercase ``forces.cl/cd`` /
        ``final_forces.cl/cd`` layouts after the established final fields.
        """
        arts = self._artifacts(detail)
        snap = arts.get("snapshot") if isinstance(arts.get("snapshot"), Mapping) else None
        res = arts.get("result") if isinstance(arts.get("result"), Mapping) else None
        if snap is None and res is None:
            return None
        found: Dict[str, Tuple[float, str]] = {}
        for mid in ("CL", "CD"):
            fin = self._final_candidate(detail, mid)
            if fin is not None:
                val = _finite(fin.get("value"))
                if val is not None:
                    found[mid] = (val, str(fin.get("source_field") or f"final {mid}"))
                    continue
            hit: Optional[Tuple[float, str]] = None
            if isinstance(res, Mapping):
                val = _finite(res.get(mid))
                if val is not None:
                    hit = (val, f"result.{mid}")
                if hit is None:
                    for block_name in ("forces", "final_forces"):
                        block = res.get(block_name)
                        if not isinstance(block, Mapping):
                            continue
                        for key in (mid.lower(), mid):
                            val = _finite(block.get(key))
                            if val is not None:
                                hit = (val, f"result.{block_name}.{key}")
                                break
                        if hit is not None:
                            break
            if hit is None:
                return None
            found[mid] = hit
        return {
            "cl": float(found["CL"][0]), "cd": float(found["CD"][0]),
            "cl_field": found["CL"][1], "cd_field": found["CD"][1],
            "stage": "final_result", "iteration": None,
            "at": _artifact_time(res, snap, detail),
        }

    def _focus_sidecar_metric(self, detail: Mapping[str, Any],
                              metric_id: str) -> Optional[Dict[str, Any]]:
        """Read one numeric metric from the run-directory focus sidecar only."""
        arts = self._artifacts(detail)
        doc = arts.get("focus_metrics") if isinstance(arts, Mapping) else None
        if not isinstance(doc, Mapping):
            return None
        metrics = doc.get("metrics")
        if not isinstance(metrics, Mapping) or metric_id not in metrics:
            return None
        entry = metrics.get(metric_id)
        if not isinstance(entry, Mapping):
            return None
        val = _finite(entry.get("value"))
        if val is None:
            return None
        source_field = f"{FOCUS_METRICS_FILENAME}:{metric_id}"
        src = entry.get("source")
        if isinstance(src, str):
            text = src.strip()
            safe_source = bool(text) and len(text) <= 320 and "\\" not in text \
                and text[1:2] != ":" and str(self.data_root) not in text \
                and str(ROOT) not in text
            if safe_source:
                try:
                    safe_source = not Path(text).is_absolute()
                except Exception:  # noqa: BLE001
                    safe_source = False
            if safe_source:
                source_field += f" ({text})"
        stamp = entry.get("generated_at") or doc.get("generated_at")
        at = stamp.strip() if isinstance(stamp, str) and stamp.strip() else None
        return {"value": float(val), "iteration": None, "at": at,
                "source_stage": "final_result", "source_field": source_field}

    def _result_scalar_candidate(self, detail: Mapping[str, Any],
                                 keys: Sequence[str]) -> Optional[Dict[str, Any]]:
        """Generic fallback: exact numeric top-level keys in the final result."""
        arts = self._artifacts(detail)
        res = arts.get("result") if isinstance(arts, Mapping) else None
        snap = arts.get("snapshot") if isinstance(arts, Mapping) else None
        if not isinstance(res, Mapping):
            return None
        at = _artifact_time(res, snap if isinstance(snap, Mapping) else None, detail)
        for key in keys:
            val = _finite(res.get(key))
            if val is not None:
                return {"value": val, "iteration": None, "at": at,
                        "source_stage": "final_result",
                        "source_field": f"result.{key}"}
        return None

    def _lift_to_drag_candidate(self, detail: Mapping[str, Any], *,
                                active: bool) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Derive L/D from a real same-tier CL/CD pair (never zero-filled)."""
        ev = self._events_coefficient_pair(detail)
        fin = self._final_coefficient_pair(detail)
        order = (ev, fin) if active else (fin, ev)
        for pair in order:
            if pair is None:
                continue
            cl_val, cd_val = pair["cl"], pair["cd"]
            if cd_val == 0.0:
                return None, "not_applicable"
            value = cl_val / cd_val
            if not math.isfinite(value):
                return None, "not_applicable"
            return {
                "value": float(value),
                "iteration": pair.get("iteration") if pair.get("stage") == "live_step" else None,
                "at": pair.get("at"),
                "source_stage": pair.get("stage"),
                "source_field": f"CL/CD ({pair['cl_field']} ÷ {pair['cd_field']})",
            }, None
        return None, ("awaiting_final_result" if active else "not_reported")

    @staticmethod
    def _stage_labels(source_stage: str, iteration: Optional[int]) -> Tuple[str, str]:
        if source_stage == "live_step":
            if iteration is not None and iteration > 0:
                return f"第 {iteration} 步实时", f"Live · step {iteration}"
            return "实时上报", "Live reported"
        if source_stage == "final_extraction":
            return "最终抽取", "Final extraction"
        if source_stage == "final_result":
            return "最终结果·仅终态", "Final result · final state only"
        return "未上报", "Not reported"

    @staticmethod
    def _missing_labels(reason: str) -> Tuple[str, str]:
        if reason == "awaiting_final_result":
            return "等待最终结果", "Awaiting final result"
        if reason == "not_applicable":
            return "不适用（缺失）", "Not applicable (missing)"
        return "未上报", "Not reported"

    def _metric_item(self, spec: Mapping[str, Any], candidate: Optional[Dict[str, Any]],
                     *, missing_reason: Optional[str] = None,
                     source_override: Optional[str] = None) -> Dict[str, Any]:
        mid = str(spec["id"])
        base: Dict[str, Any] = {
            "id": mid,
            "label": spec["label_zh"],
            "label_zh": spec["label_zh"],
            "label_en": spec["label_en"],
            "unit": spec["unit"],
            "category": spec["category"],
            "availability": spec["timing"],
            "timing": spec["timing"],
            "availability_zh": spec["availability_zh"],
            "availability_en": spec["availability_en"],
            "requested": True,
        }
        if candidate is not None:
            stage = str(candidate.get("source_stage") or "final_result")
            if source_override:
                stage = source_override
            iteration = candidate.get("iteration") if stage == "live_step" else None
            zh, en = self._stage_labels(stage, _opt_int(iteration))
            base.update({
                "available": True,
                "value": float(candidate["value"]),
                "source_stage": stage,
                "stage_label": zh,
                "stage_label_en": en,
                "iteration": _opt_int(iteration),
                "at": candidate.get("at"),
                "source_field": candidate.get("source_field") or spec["source_field"],
                "reason": None,
            })
            return base
        reason = missing_reason or "not_reported"
        # Side force: the normalized 2-D XY flow projection explicitly reports
        # side=null; this is a real "not applicable", not a missing report.
        if mid == "side_force" and reason != "awaiting_final_result":
            reason = "not_applicable"
        zh, en = self._missing_labels(reason)
        base.update({
            "available": False,
            "value": None,
            "source_stage": "none",
            "stage_label": zh,
            "stage_label_en": en,
            "iteration": None,
            "at": None,
            "source_field": spec["source_field"],
            "reason": reason,
        })
        if mid == "side_force":
            base["note_zh"] = spec.get("note_zh")
            base["note_en"] = spec.get("note_en")
        return base

    def resolve_metric(self, job: Mapping[str, Any], detail: Mapping[str, Any],
                       metric_id: str) -> Dict[str, Any]:
        spec = METRIC_REGISTRY[metric_id]
        status = str(detail.get("status") or job.get("status") or "")
        active = status in _ACTIVE_STATUSES
        reconstructed = bool(detail.get("reconstructed") is True or job.get("reconstructed") is True)
        category = spec["category"]

        if category == "residual":
            ev = self._events_residual_candidate(detail, metric_id)
            if ev is not None:
                if reconstructed:
                    # Reconstructed metrics are final-record projections only;
                    # never label them as live per-step data.
                    ev = dict(ev)
                    ev["source_stage"] = "final_result"
                    ev["iteration"] = None
                return self._metric_item(spec, ev)
            if reconstructed or not active:
                fin = self._final_residual_candidate(detail, metric_id)
                if fin is not None:
                    return self._metric_item(spec, fin)
            if active:
                return self._metric_item(spec, None, missing_reason="not_reported")
            return self._metric_item(spec, None,
                                     missing_reason="not_applicable" if reconstructed else "not_reported")

        # RL/h is a final-state QoI only: active jobs never display a value from
        # events or a partial artifact; legacy terminal runs without the probe
        # field remain explicitly unavailable (never zero or interpolated).
        if metric_id == "reattachment_length_ratio":
            if active:
                return self._metric_item(spec, None, missing_reason="awaiting_final_result")
            side = self._focus_sidecar_metric(detail, metric_id)
            if side is not None:
                return self._metric_item(spec, side)
            fin = self._final_candidate(detail, metric_id)
            if fin is not None:
                return self._metric_item(spec, fin)
            return self._metric_item(spec, None, missing_reason="not_reported")

        # L/D is derived from a real same-tier CL/CD pair: terminal jobs prefer
        # the final artifact, active jobs prefer real events, with a real
        # fallback to the other tier when one is absent.  CD==0 is unavailable.
        if metric_id == "lift_to_drag":
            if not active:
                side = self._focus_sidecar_metric(detail, metric_id)
                if side is not None:
                    return self._metric_item(spec, side)
            cand, reason = self._lift_to_drag_candidate(detail, active=active)
            if cand is not None:
                return self._metric_item(spec, cand)
            return self._metric_item(spec, None,
                                     missing_reason=reason or ("awaiting_final_result" if active else "not_reported"))

        # Final-only derived QoIs: a validated sidecar in the run directory is
        # authoritative; exact numeric result fields are an honest fallback.
        # No estimate is made from unrelated fields when both are absent.
        if metric_id in ("max_mach", "shock_position_xc"):
            if active:
                return self._metric_item(spec, None, missing_reason="awaiting_final_result")
            side = self._focus_sidecar_metric(detail, metric_id)
            if side is not None:
                return self._metric_item(spec, side)
            keys = (("max_mach", "max_mach_number") if metric_id == "max_mach"
                    else ("shock_position_xc", "shock_upper_x_over_c"))
            cand = self._result_scalar_candidate(detail, keys)
            if cand is not None:
                return self._metric_item(spec, cand)
            return self._metric_item(spec, None, missing_reason="not_reported")

        # Cx is contractually final-raw-only: active jobs always report the
        # unified awaiting-final state, and terminal jobs never fall back to
        # events/samples or normalized forces when the raw coefficient is
        # absent.
        if metric_id == "Cx":
            if active:
                return self._metric_item(spec, None, missing_reason="awaiting_final_result")
            fin = self._final_candidate(detail, metric_id)
            if fin is not None:
                return self._metric_item(spec, fin)
            return self._metric_item(spec, None,
                                     missing_reason="not_applicable" if reconstructed else "not_reported")

        # Forces / moments / coefficients (CL/CD).  Events samples are real
        # records; a final artifact is preferred for terminal jobs, while a
        # genuine per-step sample is preferred while a job is still active.
        ev = self._events_candidate(detail, metric_id)
        if active:
            if ev is not None:
                return self._metric_item(spec, ev)
            fin = self._final_candidate(detail, metric_id)
            if fin is not None:
                return self._metric_item(spec, fin)
            return self._metric_item(spec, None, missing_reason="awaiting_final_result")
        fin = self._final_candidate(detail, metric_id)
        if fin is not None:
            return self._metric_item(spec, fin)
        if ev is not None:
            if reconstructed and ev.get("source_stage") != "live_step":
                return self._metric_item(spec, ev, source_override="final_result")
            return self._metric_item(spec, ev)
        return self._metric_item(spec, None,
                                 missing_reason="not_applicable" if reconstructed else "not_reported")

    def resolve(self, job: Mapping[str, Any], *, detail: Optional[Mapping[str, Any]] = None,
                config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        det: Mapping[str, Any] = detail if isinstance(detail, Mapping) else job
        cfg: Mapping[str, Any] = config if isinstance(config, Mapping) else load_config(self.data_root)
        entry, source = self._selector_entry(job, det, cfg)
        configured = entry is not None
        requested = list(entry["metrics"]) if entry is not None else list(DEFAULT_METRIC_IDS)
        items = [self.resolve_metric(job, det, mid) for mid in requested if mid in METRIC_REGISTRY]
        return {
            "schema_version": FOCUS_SCHEMA_VERSION,
            "registry_version": FOCUS_REGISTRY_VERSION,
            "configured": configured,
            "source": source if configured else "default",
            "requested": [m["id"] for m in items] if configured else [],
            "metrics_requested": [m["id"] for m in items] if configured else [],
            "effective_metrics": [m["id"] for m in items],
            "default": not configured,
            "default_metrics": list(DEFAULT_METRIC_IDS),
            "max_metrics": MAX_METRICS,
            "note": entry.get("note") if entry is not None else None,
            "updated_at": entry.get("updated_at") if entry is not None else None,
            "metrics": items,
        }


def resolve_focus_for_job(job: Mapping[str, Any], *, detail: Optional[Mapping[str, Any]] = None,
                          config: Optional[Mapping[str, Any]] = None,
                          data_root: Optional[os.PathLike[str] | str] = None,
                          store_dir: Optional[os.PathLike[str] | str] = None,
                          resolver: Optional[_FocusResolver] = None) -> Dict[str, Any]:
    """Resolve one job's focus payload using only existing real records."""
    r = resolver if resolver is not None else _FocusResolver(data_root=data_root, store_dir=store_dir)
    try:
        return r.resolve(job, detail=detail, config=config)
    except Exception:  # noqa: BLE001 - a broken artifact must never break the jobs API
        cfg: Mapping[str, Any] = config if isinstance(config, Mapping) else _empty_config()
        return {
            "schema_version": FOCUS_SCHEMA_VERSION,
            "registry_version": FOCUS_REGISTRY_VERSION,
            "configured": False,
            "source": "default",
            "requested": [],
            "metrics_requested": [],
            "effective_metrics": list(DEFAULT_METRIC_IDS),
            "default": True,
            "default_metrics": list(DEFAULT_METRIC_IDS),
            "max_metrics": MAX_METRICS,
            "note": None,
            "updated_at": None,
            "metrics": [
                {
                    "id": mid, "label": METRIC_REGISTRY[mid]["label_zh"],
                    "label_zh": METRIC_REGISTRY[mid]["label_zh"],
                    "label_en": METRIC_REGISTRY[mid]["label_en"],
                    "unit": METRIC_REGISTRY[mid]["unit"],
                    "category": METRIC_REGISTRY[mid]["category"],
                    "availability": METRIC_REGISTRY[mid]["timing"],
                    "timing": METRIC_REGISTRY[mid]["timing"],
                    "availability_zh": METRIC_REGISTRY[mid]["availability_zh"],
                    "availability_en": METRIC_REGISTRY[mid]["availability_en"],
                    "requested": True, "available": False, "value": None,
                    "source_stage": "none", "stage_label": "未上报", "stage_label_en": "Not reported",
                    "iteration": None, "at": None,
                    "source_field": METRIC_REGISTRY[mid]["source_field"],
                    "reason": "not_reported",
                }
                for mid in DEFAULT_METRIC_IDS
            ],
        }


def attach_focus_to_jobs_payload(payload: Dict[str, Any],
                                 details_by_id: Optional[Mapping[str, Mapping[str, Any]]] = None,
                                 *, data_root: Optional[os.PathLike[str] | str] = None,
                                 store_dir: Optional[os.PathLike[str] | str] = None,
                                 config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Attach read-only ``focus`` to each job summary of a ``/api/jobs`` payload."""
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return payload
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        return payload
    resolver = _FocusResolver(data_root=data_root, store_dir=store_dir)
    cfg = config if isinstance(config, Mapping) else load_config(resolver.data_root)
    details = details_by_id if isinstance(details_by_id, Mapping) else {}
    for item in jobs:
        if not isinstance(item, dict):
            continue
        det = details.get(str(item.get("job_id") or ""))
        try:
            item["focus"] = resolver.resolve(item, detail=det if isinstance(det, Mapping) else None, config=cfg)
        except Exception:  # noqa: BLE001
            item["focus"] = resolve_focus_for_job(item, detail=det if isinstance(det, Mapping) else None,
                                                  config=cfg, resolver=resolver)
    return payload


# ---------------------------------------------------------------------------
# Controlled CLI
# ---------------------------------------------------------------------------
def _add_path_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-root", default=None,
                        help="data root containing job_focus.json (default: centralized data root)")
    parser.add_argument("--config", default=None,
                        help="explicit job_focus.json path (takes precedence over --data-root/env)")


def _add_selector_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--job-id", default=None, help="job id (primary key)")
    group.add_argument("--study-id", default=None, help="study id selector (existing or future jobs)")
    group.add_argument("--trial-id", default=None, help="trial id selector (existing or future jobs)")


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m cfdautopipe.job_focus",
        description="Read-only ledger of per-job focus metrics for the workbench overview (only this CLI writes it).")
    sub = ap.add_subparsers(dest="command", required=True)
    p_set = sub.add_parser("set", help="set/replace the focus metrics for one job/study/trial selector")
    _add_selector_args(p_set)
    p_set.add_argument("--metrics", action="append", required=True, metavar="ID[,ID...]",
                       help="comma-separated metric ids in display order (max 4; duplicates deduped). Supported: "
                            + ", ".join(METRIC_IDS))
    p_set.add_argument("--note", default=None, help="optional short note shown next to the focus list")
    _add_path_args(p_set)
    p_clear = sub.add_parser("clear", help="remove the focus entry for one selector")
    _add_selector_args(p_clear)
    _add_path_args(p_clear)
    p_list = sub.add_parser("list", help="print the ledger JSON (tolerant of missing/corrupt file)")
    _add_path_args(p_list)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    data_root = args.data_root
    config_path = args.config
    # An explicit CLI --data-root is a deliberate test/override location and
    # takes precedence over the environment alias; API readers still honour
    # CFDAUTOPIPE_JOB_FOCUS_FILE first so a scratch ledger can annotate the
    # real read-only data root without writing into it.
    if config_path is None and data_root is not None and str(data_root).strip():
        config_path = str(Path(data_root) / FOCUS_FILENAME)
    try:
        if args.command == "set":
            result = set_focus(args.metrics, job_id=args.job_id, study_id=args.study_id,
                               trial_id=args.trial_id, note=args.note,
                               data_root=data_root, config_path=config_path)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "clear":
            result = clear_focus(job_id=args.job_id, study_id=args.study_id,
                                 trial_id=args.trial_id, data_root=data_root,
                                 config_path=config_path)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "list":
            cfg = load_config(data_root=data_root, config_path=config_path)
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
    except FocusConfigError as exc:
        print(f"job_focus error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"job_focus I/O error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("job_focus error: unknown command", file=sys.stderr)
    return 2


__all__ = [
    "FOCUS_CONFIG_VERSION", "FOCUS_SCHEMA_VERSION", "FOCUS_REGISTRY_VERSION",
    "FOCUS_FILENAME", "FOCUS_METRICS_FILENAME", "FOCUS_METRICS_SCHEMA",
    "MAX_METRICS", "DEFAULT_METRIC_IDS", "METRIC_REGISTRY",
    "METRIC_IDS", "FocusConfigError", "registry_rows", "focus_file_path",
    "load_config", "normalise_entry", "validate_metrics", "validate_note",
    "write_focus_metrics_sidecar",
    "set_focus", "clear_focus", "resolve_focus_for_job",
    "attach_focus_to_jobs_payload", "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
