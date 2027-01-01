"""Read-only research/validation asset catalog for the CFD workbench.

The built-in catalog below is public-safe: it contains study-level facts that
already appear in the public project status notes (no real private job ids,
no local paths, no private run artifacts).  Both the private and the public
trees can therefore serve the same base catalog.

A private deployment may enrich or replace the base entries with an optional
fixed-path JSON overlay (``configs/research_catalog.json``, falling back to
``data/research_catalog.json``, or the path in
``CFDAUTOPIPE_RESEARCH_CATALOG``).  The HTTP API never accepts a path, never
scans a directory and never returns file contents; only whitelisted metadata
is projected.  Relative report/artifact paths are validated against a fixed
root allowlist before they can appear in a response.
"""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = "cfdautopipe.research_catalog.v1"
DEFAULT_OVERLAY_REL = ("data", "research_catalog.json")
OVERLAY_CANDIDATES = (
    ("configs", "research_catalog.json"),
    DEFAULT_OVERLAY_REL,
)
OVERLAY_ENV = "CFDAUTOPIPE_RESEARCH_CATALOG"
MAX_OVERLAY_BYTES = 512 * 1024
MAX_ENTRIES = 64
MAX_ASSETS = 160

GRADE_LABELS: Dict[str, Dict[str, str]] = {
    "not_validated": {"zh": "未验证（非验证级）", "en": "Not validated"},
    "diagnostic_only": {"zh": "仅诊断", "en": "Diagnostic only"},
    "not_signoff_gci": {"zh": "GCI 未签收", "en": "GCI not signed off"},
}
ALLOWED_GRADES = frozenset(GRADE_LABELS)

ALLOWED_SOLVERS = frozenset(("fluent", "starccm", "mixed", "other"))
ALLOWED_ARTIFACT_KINDS = frozenset(
    ("report", "figure", "data", "script", "summary", "case", "other"))
ALLOWED_FIELD_SLICE_STATUSES = frozenset(
    ("not_recorded", "sampled", "partial", "not_sampled", "unknown"))
SAFE_PATH_ROOTS = frozenset(
    ("data", "docs", "output", "out", "reports", "examples", "knowledge", "templates"))

FIELD_SLICE_LABELS: Dict[str, Dict[str, str]] = {
    "not_recorded": {"zh": "未记录", "en": "Not recorded"},
    "sampled": {"zh": "已采样", "en": "Sampled"},
    "partial": {"zh": "部分采样", "en": "Partially sampled"},
    "not_sampled": {"zh": "未采样", "en": "Not sampled"},
    "unknown": {"zh": "未知", "en": "Unknown"},
}
FIELD_SLICE_NOTES: Dict[str, Dict[str, str]] = {
    "not_recorded": {
        "zh": "目录未记录场切片覆盖情况；不外推、不补图。",
        "en": "The catalog does not record field-slice coverage; nothing is inferred or invented.",
    },
    "sampled": {
        "zh": "关联运行的目录记录为已采样；仅终态只读导出/回填的真实场图，不是求解期实时。",
        "en": "Linked runs are recorded as sampled; these are terminal read-only exported/backfilled real field slices, not live during solve.",
    },
    "partial": {
        "zh": "仅部分关联运行记录为已采样；未采样运行不补图。",
        "en": "Only some linked runs are recorded as sampled; unsampled runs are never filled in.",
    },
    "not_sampled": {
        "zh": "关联运行未记录场切片采样；不显示占位图。",
        "en": "No field-slice sampling is recorded for linked runs; no placeholder image is shown.",
    },
    "unknown": {
        "zh": "场切片覆盖情况未知；不外推。",
        "en": "Field-slice coverage is unknown; nothing is inferred.",
    },
}

ENTRY_FIELDS: Tuple[str, ...] = (
    "id", "title", "study_id", "category", "category_label", "solver",
    "status", "status_label", "validation_grade", "grade_label", "summary",
    "limitations", "linked_job_ids", "linked_jobs", "report_links",
    "evidence_dates", "field_slice_coverage", "artifacts",
)
PAYLOAD_FIELDS: Tuple[str, ...] = (
    "ok", "schema_version", "read_only", "catalog_source", "overlay_present",
    "count", "entries", "assets", "warnings",
)

_OVERLAY_FIELDS = frozenset((
    "title", "study_id", "category", "category_label", "solver", "status",
    "status_label", "validation_grade", "summary", "limitations",
    "linked_job_ids", "report_links", "evidence_dates", "field_slice_coverage",
    "artifacts",
))
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PATH_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]+$")
_WIN_PATH_RE = re.compile(r"(?i)(?<![A-Za-z])[A-Za-z]:[\\/][^\s\"'<>|]*")
_UNC_PATH_RE = re.compile(r"\\\\[^\\/\s\"'<>|]+\\[^\s\"'<>|]+")
_FILE_URI_RE = re.compile(r"(?i)file://[^\s\"'<>|]+")
_POSIX_ABS_RE = re.compile(r"(?<![\w:/])/(?:home|Users|root|mnt|tmp|opt|var)/[^\s\"'<>|]*")

# Public-safe study-level records.  They intentionally carry no real job ids,
# no local paths and no private artifact entries; overlays may add those only
# in a private tree.
_DEFAULT_ENTRIES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "bull2013_bfs",
        "title": {
            "zh": "Bull 2013 后台阶分离流（BFS）三网格研究",
            "en": "Bull 2013 backward-facing-step (BFS) three-grid study",
        },
        "study_id": "bull2013_bfs_2d",
        "category": "bfs_benchmark",
        "category_label": {"zh": "后台阶分离流基准", "en": "Backward-facing-step benchmark"},
        "solver": "fluent",
        "status": "three_grid_not_all_strict",
        "status_label": {"zh": "三网格未全部严格收敛", "en": "Three grids not all strictly converged"},
        "validation_grade": "not_signoff_gci",
        "summary": {
            "zh": "孤立的三网格 Fluent 2D 后台阶研究（Re_h=132,000），比较三套网格的再附着长度并给出带 caveat 的 GCI 诊断；三套网格均未严格收敛，粗网格 QoI 不稳。",
            "en": "An isolated three-grid Fluent 2D backward-facing-step study (Re_h=132,000) comparing reattachment length with a caveated GCI diagnostic; none of the three grids met the strict convergence criterion and the coarse-grid QoI is not stable.",
        },
        "limitations": [
            {
                "zh": "三套网格均未严格收敛（converged=false）；GCI 只是带 caveat 的后处理估计，不是通过的 GCI。",
                "en": "None of the three grids met strict convergence (converged=false); the GCI is only a caveated post-processing estimate, not a passed GCI.",
            },
            {
                "zh": "未形成正式三网格 GCI；不签收、非验证级，不能作工程签审或设计定型依据。",
                "en": "No formal three-grid GCI was established; not signed off and not validation-grade, and not a basis for engineering sign-off or design freeze.",
            },
            {
                "zh": "只覆盖离散误差，不含 k-epsilon 模型、壁面函数、边界条件与实验不确定度。",
                "en": "Covers discretisation error only; excludes k-epsilon model error, wall-function applicability, boundary-condition assumptions and experimental uncertainty.",
            },
        ],
        "evidence_dates": ["2026-12-27"],
    },
    {
        "id": "naca0012_r2_r3",
        "title": {
            "zh": "NACA 0012 R2/R3 网格收敛研究",
            "en": "NACA 0012 R2/R3 grid-convergence study",
        },
        "study_id": "naca0012_2d",
        "category": "airfoil_grid_convergence",
        "category_label": {"zh": "翼型网格收敛", "en": "Airfoil grid convergence"},
        "solver": "fluent",
        "status": "r2_strict_non_asymptotic_r3_incomplete",
        "status_label": {
            "zh": "R2 严格收敛但非渐近；R3 coarse 未 strict",
            "en": "R2 strict but non-asymptotic; R3 coarse never strict",
        },
        "validation_grade": "not_signoff_gci",
        "summary": {
            "zh": "NACA 0012 2D SST alpha=10° 的第二轮（R2）与第三轮（R3）三网格研究。R2 三套网格严格收敛但观测阶非渐近、粗网格 CD 离群；R3 仅 medium/fine 严格收敛，coarse 始终未 strict。",
            "en": "Second-round (R2) and third-round (R3) three-grid studies for NACA 0012 2D SST at alpha=10 degrees. All three R2 grids were strict but the observed order is non-asymptotic with a coarse-grid CD outlier; in R3 only medium/fine were strict and the coarse grid never met the strict criterion.",
        },
        "limitations": [
            {
                "zh": "R2 虽三套 strict，但 CD 观测阶非渐近、粗网格离群使 GCI_fine 假小，不能称签收级/验证级。",
                "en": "Although all three R2 grids were strict, the CD observed order is non-asymptotic and the coarse-grid outlier makes GCI_fine artificially small; not sign-off-grade or validation-grade.",
            },
            {
                "zh": "R3 coarse 始终未 strict，因此未形成正式三网格 GCI、不签收、非渐近。",
                "en": "The R3 coarse grid never became strict, so R3 did not establish a formal three-grid GCI; not signed off and not asymptotic.",
            },
            {
                "zh": "R3 未复制 R2；诊断 p/GCI 数值仅为算术展示，不得引用为正式 GCI 或网格无关证据。",
                "en": "R3 did not reproduce R2; diagnostic p/GCI values are arithmetic displays only and must not be cited as a formal GCI or grid-independence evidence.",
            },
        ],
        "evidence_dates": ["2026-12-27", "2026-12-29"],
    },
    {
        "id": "rae2822",
        "title": {
            "zh": "RAE2822 跨音速翼型单网格原型",
            "en": "RAE2822 transonic airfoil single-grid prototype",
        },
        "study_id": "rae2822_2d",
        "category": "transonic_airfoil",
        "category_label": {"zh": "跨音速翼型", "en": "Transonic airfoil"},
        "solver": "fluent",
        "status": "single_grid_not_strict",
        "status_label": {"zh": "单网格未严格收敛", "en": "Single grid, not strictly converged"},
        "validation_grade": "diagnostic_only",
        "summary": {
            "zh": "RAE2822 Case 10（M=0.729, alpha=2.31°）单网格 SA 原型，终态 cont1200 达到 max_iters 且 converged=false；参考 Cp 为第三方二次分发的风洞数据。",
            "en": "RAE2822 Case 10 (M=0.729, alpha=2.31 degrees) single-grid SA prototype; the final cont1200 run stopped on max_iters with converged=false. The reference Cp is third-party redistributed wind-tunnel data.",
        },
        "limitations": [
            {
                "zh": "仅一套 24,640 quads 网格，未严格收敛。",
                "en": "Only one 24,640-quad grid, not strictly converged.",
            },
            {
                "zh": "没有三套网格、没有 GCI、没有一手实验不确定度传播；参考 Cp 是二次再分发数据。",
                "en": "No three-grid set, no GCI and no primary experimental uncertainty propagation; the reference Cp is redistributed data.",
            },
            {
                "zh": "不能支撑验证级、网格无关或工程签收结论。",
                "en": "Does not support validation-grade, grid-independence or engineering sign-off conclusions.",
            },
        ],
        "evidence_dates": ["2026-12-26", "2026-12-27"],
    },
    {
        "id": "star_sphere_3d",
        "title": {
            "zh": "STAR-CCM+ 三维球体稳态 RANS 研究",
            "en": "STAR-CCM+ 3D sphere steady RANS study",
        },
        "study_id": "starccm_sphere_3d",
        "category": "starccm_3d_sphere",
        "category_label": {"zh": "STAR 三维球体", "en": "STAR 3D sphere"},
        "solver": "starccm",
        "status": "gci_not_accepted_smoke_only",
        "status_label": {
            "zh": "三网格 GCI 未通过/被拒绝，工程 smoke 级",
            "en": "Three-grid GCI not accepted/rejected; engineering smoke only",
        },
        "validation_grade": "not_signoff_gci",
        "summary": {
            "zh": "STAR-CCM+ 2306 三维稳态单相球体 RANS/SST 研究；三网格运行未得到可接受的 GCI，工程 smoke 结果均为 converged=false。",
            "en": "STAR-CCM+ 2306 3D steady single-phase sphere RANS/SST study; the three-grid runs did not yield an acceptable GCI and the engineering smoke results all have converged=false.",
        },
        "limitations": [
            {
                "zh": "三网格 GCI 未通过/被拒绝，无正式 GCI，不签收、非验证级。",
                "en": "The three-grid GCI was not accepted/rejected; no formal GCI, not signed off and not validation-grade.",
            },
            {
                "zh": "3D 稳态 RANS smoke 只用于路径验证，不能作为定量验证依据。",
                "en": "3D steady RANS smoke is path verification only and cannot support quantitative validation.",
            },
            {
                "zh": "STAR 3D 稳态终态场切片为只读导出/回填，不是求解期实时；2D/瞬态/多相未进产品。",
                "en": "STAR 3D steady terminal field slices are read-only exported/backfilled, not live during solve; 2D/transient/multiphase are not product features.",
            },
        ],
        "evidence_dates": ["2026-12-26", "2026-12-27"],
    },
    {
        "id": "star_cylinder_3d",
        "title": {
            "zh": "STAR-CCM+ 三维圆柱外流稳态 smoke",
            "en": "STAR-CCM+ 3D cylinder external-flow steady smoke",
        },
        "study_id": "starccm_cylinder_3d",
        "category": "starccm_3d_cylinder",
        "category_label": {"zh": "STAR 三维圆柱", "en": "STAR 3D cylinder"},
        "solver": "starccm",
        "status": "steady_smoke_only",
        "status_label": {"zh": "仅稳态工程 smoke", "en": "Steady engineering smoke only"},
        "validation_grade": "not_validated",
        "summary": {
            "zh": "STAR-CCM+ 2306 三维圆柱外流（薄展层流，Re 约 100）的稳态 smoke 路径；用于验证产品驱动与读回路径，不是验证级算例。",
            "en": "A steady smoke path for the STAR-CCM+ 2306 3D cylinder external flow (thin-span laminar, Re about 100); it exercises the product driver and readback path and is not a validation-grade case.",
        },
        "limitations": [
            {
                "zh": "仅工程 smoke/路径验证，不构成验证级或网格无关证据。",
                "en": "Engineering smoke/path verification only; not validation-grade or grid-independence evidence.",
            },
            {
                "zh": "STAR 3D 稳态单相范围不变；STAR 2D、瞬态 URANS 与多相 VOF 未进产品。",
                "en": "The STAR 3D steady single-phase scope is unchanged; STAR 2D, transient URANS and multiphase VOF are not product features.",
            },
        ],
        "evidence_dates": ["2026-12-26"],
    },
    {
        "id": "vof_2d",
        "title": {
            "zh": "Fluent 2D 矩形柱两相 VOF 有界 pilot",
            "en": "Fluent 2D rectangular-cylinder two-phase VOF bounded pilots",
        },
        "study_id": "vof_rectangular_cylinder_2d",
        "category": "multiphase_vof_2d",
        "category_label": {"zh": "二维两相 VOF", "en": "2D two-phase VOF"},
        "solver": "fluent",
        "status": "bounded_trend_pilot_not_stationary",
        "status_label": {
            "zh": "有界机械/趋势 pilot，非统计平稳",
            "en": "Bounded mechanical/trend pilot, not statistically stationary",
        },
        "validation_grade": "not_validated",
        "summary": {
            "zh": "Fluent 2D 矩形柱两相 VOF 有界 pilot：pilot_long_001（250 步/0.25 s）为历史基线，pilot_long_002（500 步/0.5 s）修复顶部回风相并消除首步千级 Fx 脉冲；两者均为机械/趋势 pilot，是普通运行记录而非验证归档。",
            "en": "Fluent 2D rectangular-cylinder two-phase VOF bounded pilots: pilot_long_001 (250 steps/0.25 s) is the historical baseline and pilot_long_002 (500 steps/0.5 s) fixes the top-backflow phase and removes the first-step thousand-level Fx pulse. Both are mechanical/trend pilots and ordinary run records, not verification-archive entries.",
        },
        "limitations": [
            {
                "zh": "非统计收敛：CDx 仍升（pilot_long_002 末 50 步 5.154±0.100）、自由面越过探针、ramp 启动 hump、湍流限幅与启动期 backflow 仍在。",
                "en": "Not statistically converged: CDx is still rising (pilot_long_002 last 50 steps 5.154 +/- 0.100), the free surface passes the probe, the ramp startup hump, turbulence limiter and startup backflow remain.",
            },
            {
                "zh": "仅 2D 单工况、单网格、单 dt；不能报时均 CD、CL_rms、St 或误差 <7%。",
                "en": "2D single case, single mesh and single dt only; do not report a time-averaged CD, CL_rms, St or an error below 7%.",
            },
            {
                "zh": "非统计平稳、非验证级、不签收；VOF 计算未进产品驱动。",
                "en": "Not statistically stationary, not validation-grade and not signed off; VOF compute is not in the product driver.",
            },
        ],
        "evidence_dates": ["2026-12-29", "2027-01-01"],
    },
    {
        "id": "star_urans_40s",
        "title": {
            "zh": "STAR-CCM+ 球体 URANS-SST 12 s→40 s 隔离原型",
            "en": "STAR-CCM+ sphere URANS-SST 12 s to 40 s isolated prototype",
        },
        "study_id": "starccm_sphere_urans_pilot",
        "category": "star_urans_pilot",
        "category_label": {"zh": "STAR URANS 原型", "en": "STAR URANS prototype"},
        "solver": "starccm",
        "status": "asymmetric_quasi_steady_no_shedding",
        "status_label": {
            "zh": "非对称近似定常；未见周期脱落",
            "en": "Asymmetric near-steady; no periodic shedding observed",
        },
        "validation_grade": "not_validated",
        "summary": {
            "zh": "STAR-CCM+ 2306 粗网格球体 URANS-SST 隔离原型，12 s（600 步）续跑至 40 s（2,000 步，dt=0.02 s）；未见周期脱落/极限环，仍为远离零横向力的非对称近似定常解。",
            "en": "STAR-CCM+ 2306 coarse-grid sphere URANS-SST isolated prototype continued from 12 s (600 steps) to 40 s (2,000 steps, dt=0.02 s); no periodic shedding or limit cycle was observed, and it remains an asymmetric near-steady solution far from zero lateral force.",
        },
        "limitations": [
            {
                "zh": "非统计平稳：尾段仍有极小系统漂移，不是签收级时均结果。",
                "en": "Not statistically stationary: a very small systematic drift remains in the tail; not a signed-off time-averaged result.",
            },
            {
                "zh": "单 coarse 网格（4,824 cells）、单 dt、无 y+ 实测，非验证级。",
                "en": "Single coarse mesh (4,824 cells), single dt and no measured y+; not validation-grade.",
            },
            {
                "zh": "隔离研究原型、未进产品；STAR 2D/transient/multiphase 未进产品，不构成产品能力或验证依据。",
                "en": "Isolated research prototype, not in the product; STAR 2D/transient/multiphase are not product features and this is not a product-capability or validation basis.",
            },
        ],
        "evidence_dates": ["2026-12-29", "2027-01-01"],
    },
)


def _clean_text(value: Any, max_len: int = 1200) -> str:
    if value is None:
        return ""
    s = str(value).replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = _WIN_PATH_RE.sub("[hidden]", s)
    s = _UNC_PATH_RE.sub("[hidden]", s)
    s = _FILE_URI_RE.sub("[hidden]", s)
    s = _POSIX_ABS_RE.sub("[hidden]", s)
    if len(s) > max_len:
        s = s[: max(0, max_len - 1)] + "\u2026"
    return s


def _bilingual(value: Any, max_len: int = 1200,
               fallback: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    if isinstance(value, dict):
        zh = _clean_text(value.get("zh", value.get("zh-CN", "")), max_len)
        en = _clean_text(value.get("en", value.get("en-US", "")), max_len)
    else:
        zh = _clean_text(value, max_len)
        en = zh
    if not zh and en:
        zh = en
    if not en and zh:
        en = zh
    if not zh and not en and fallback is not None:
        return {"zh": str(fallback.get("zh") or ""), "en": str(fallback.get("en") or "")}
    return {"zh": zh, "en": en}


def _slug(value: Any, default: str, allowed: Optional[Iterable[str]] = None,
          max_len: int = 64) -> str:
    s = re.sub(r"[^a-z0-9_.-]+", "_", str(value or "").strip().lower())
    s = s.strip("_")[:max_len]
    if not s:
        return default
    if allowed is not None and s not in allowed:
        return default
    return s


def _entry_id(value: Any) -> str:
    s = str(value or "").strip()
    return s if _ID_RE.match(s) else ""


def _safe_rel_path(value: Any) -> str:
    s = str(value or "").strip().replace("\\", "/")
    if not s or len(s) > 240 or s.startswith("/") or s.startswith("//"):
        return ""
    if re.match(r"^[A-Za-z]:", s):
        return ""
    parts = s.split("/")
    if any((not p or p in (".", "..")) for p in parts):
        return ""
    if any(not _PATH_COMPONENT_RE.match(p) for p in parts):
        return ""
    if parts[0].lower() not in SAFE_PATH_ROOTS:
        return ""
    return "/".join(parts)


def _iso_date(value: Any) -> str:
    s = str(value or "").strip()
    if not _DATE_RE.match(s):
        return ""
    try:
        date.fromisoformat(s)
    except ValueError:
        return ""
    return s


def _job_ids(value: Any, *, limit: int = 16) -> List[str]:
    if not isinstance(value, list):
        return []
    out: List[str] = []
    seen: Set[str] = set()
    for item in value[:limit]:
        if not isinstance(item, str):
            continue
        s = item.strip()
        if not s or not _JOB_ID_RE.match(s) or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _safe_dates(value: Any, *, limit: int = 16) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: Set[str] = set()
    for item in value[:limit * 2]:
        s = _iso_date(item)
        if s:
            out.add(s)
    return sorted(out)[:limit]


def _file_available(rel: str) -> bool:
    if not rel:
        return False
    try:
        return ROOT.joinpath(*rel.split("/")).is_file()
    except OSError:
        return False


def _norm_report_links(raw: Any, warnings: List[str], eid: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw[:24]:
        if isinstance(item, str):
            info: Dict[str, Any] = {"name": item}
        elif isinstance(item, dict):
            info = item
        else:
            continue
        name = _safe_rel_path(info.get("name", info.get("path")))
        if not name:
            warnings.append("report_path_rejected:" + eid)
            continue
        label = _bilingual(info.get("label") or name, max_len=300)
        out.append({
            "name": name,
            "label": label,
            "kind": "report",
            "date": _iso_date(info.get("date")),
            "description": _bilingual(info.get("description") or "", max_len=600),
            "available": _file_available(name),
        })
    return out


def _norm_artifacts(raw: Any, warnings: List[str], eid: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw[:48]:
        if isinstance(item, str):
            info: Dict[str, Any] = {"name": item}
        elif isinstance(item, dict):
            info = item
        else:
            continue
        name = _safe_rel_path(info.get("name", info.get("path")))
        if not name:
            warnings.append("artifact_path_rejected:" + eid)
            continue
        kind = _slug(info.get("kind"), "other", allowed=ALLOWED_ARTIFACT_KINDS, max_len=24)
        out.append({
            "name": name,
            "kind": kind,
            "date": _iso_date(info.get("date")),
            "description": _bilingual(info.get("description") or "", max_len=600),
            "available": _file_available(name),
        })
    return out


def _norm_field_slice(raw: Any, warnings: List[str], eid: str) -> Dict[str, Any]:
    info = raw if isinstance(raw, dict) else {}
    status = _slug(info.get("status"), "not_recorded",
                   allowed=ALLOWED_FIELD_SLICE_STATUSES, max_len=24)
    if isinstance(raw, dict) and info.get("status") and status == "not_recorded" \
            and str(info.get("status")).strip().lower() not in ALLOWED_FIELD_SLICE_STATUSES:
        warnings.append("field_slice_status_rejected:" + eid)
    return {
        "status": status,
        "status_label": _bilingual(info.get("status_label"),
                                   fallback=FIELD_SLICE_LABELS.get(status)),
        "sampled_job_ids": _job_ids(info.get("sampled_job_ids")),
        "note": _bilingual(info.get("note"), fallback=FIELD_SLICE_NOTES.get(status)),
    }


def _linked_jobs(job_ids: List[str], available: Optional[Iterable[str]]) -> List[Dict[str, Any]]:
    avail: Set[str] = set()
    if available is not None:
        avail = {str(x) for x in available}
    return [{"job_id": j, "available": j in avail} for j in job_ids]


def _norm_entry(raw: Dict[str, Any], warnings: List[str],
                available: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    eid = _entry_id(raw.get("id"))
    if not eid:
        warnings.append("entry_id_rejected")
        return None
    grade_raw = str(raw.get("validation_grade") or "").strip().lower()
    if grade_raw in ALLOWED_GRADES:
        grade = grade_raw
    else:
        if grade_raw:
            warnings.append("grade_rejected:" + eid)
        grade = "not_validated"
    status = _slug(raw.get("status"), "unclassified", max_len=64)
    if status in ("validation_passed", "passed", "validated", "verified", "signoff_ok"):
        warnings.append("status_rejected:" + eid)
        status = "unclassified"
    solver = _slug(raw.get("solver"), "other", allowed=ALLOWED_SOLVERS, max_len=24)
    category = _slug(raw.get("category"), "other", max_len=64)
    study_id = _slug(raw.get("study_id"), eid, max_len=96)
    limitations_raw = raw.get("limitations")
    limitations: List[Dict[str, str]] = []
    if isinstance(limitations_raw, list):
        for item in limitations_raw[:16]:
            b = _bilingual(item, max_len=700)
            if b.get("zh") or b.get("en"):
                limitations.append(b)
    job_ids = _job_ids(raw.get("linked_job_ids"))
    title = _bilingual(raw.get("title") or eid, max_len=200)
    return {
        "id": eid,
        "title": title,
        "study_id": study_id,
        "category": category,
        "category_label": _bilingual(raw.get("category_label"), max_len=100,
                                     fallback={"zh": category, "en": category}),
        "solver": solver,
        "status": status,
        "status_label": _bilingual(raw.get("status_label"), max_len=160,
                                   fallback={"zh": status, "en": status}),
        "validation_grade": grade,
        "grade_label": {"zh": GRADE_LABELS[grade]["zh"], "en": GRADE_LABELS[grade]["en"]},
        "summary": _bilingual(raw.get("summary") or "", max_len=1600),
        "limitations": limitations,
        "linked_job_ids": job_ids,
        "linked_jobs": _linked_jobs(job_ids, available),
        "report_links": _norm_report_links(raw.get("report_links"), warnings, eid),
        "evidence_dates": _safe_dates(raw.get("evidence_dates")),
        "field_slice_coverage": _norm_field_slice(raw.get("field_slice_coverage"), warnings, eid),
        "artifacts": _norm_artifacts(raw.get("artifacts"), warnings, eid),
    }


def _overlay_path(catalog_path: Any = None) -> Optional[Path]:
    if catalog_path is not None:
        return Path(str(catalog_path))
    env = os.environ.get(OVERLAY_ENV, "").strip()
    if env:
        return Path(env)
    for rel in OVERLAY_CANDIDATES:
        candidate = ROOT.joinpath(*rel)
        if candidate.is_file():
            return candidate
    return ROOT.joinpath(*DEFAULT_OVERLAY_REL)


def _load_overlay(catalog_path: Any = None) -> Tuple[List[Dict[str, Any]], bool, bool, List[str]]:
    """Return (raw overlay entries, replace_defaults, present, warnings)."""
    warnings: List[str] = []
    path = _overlay_path(catalog_path)
    if path is None:
        return [], False, False, warnings
    try:
        if not path.is_file() or path.is_symlink():
            return [], False, False, warnings
        if path.stat().st_size > MAX_OVERLAY_BYTES:
            warnings.append("overlay_too_large")
            return [], False, False, warnings
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - overlay errors degrade to built-in defaults
        warnings.append("overlay_unreadable")
        return [], False, False, warnings
    if not isinstance(raw, dict):
        warnings.append("overlay_not_object")
        return [], False, True, warnings
    raw_entries = raw.get("entries")
    if isinstance(raw_entries, dict):
        items: List[Any] = []
        for key, value in list(raw_entries.items())[:MAX_ENTRIES]:
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("id", key)
                items.append(item)
            else:
                warnings.append("overlay_entry_rejected")
    elif isinstance(raw_entries, list):
        items = list(raw_entries)[:MAX_ENTRIES]
    elif raw_entries is None:
        items = []
    else:
        warnings.append("overlay_entries_rejected")
        items = []
    clean: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            warnings.append("overlay_entry_rejected")
            continue
        clean.append(item)
    return clean, raw.get("replace_defaults") is True, True, warnings


def _merge_entries(defaults: List[Dict[str, Any]], overlay: List[Dict[str, Any]],
                   replace_defaults: bool, warnings: List[str]) -> List[Dict[str, Any]]:
    base = [] if replace_defaults else [copy.deepcopy(e) for e in defaults]
    index = {str(e.get("id")): i for i, e in enumerate(base)}
    for raw in overlay:
        eid = _entry_id(raw.get("id"))
        if not eid:
            warnings.append("overlay_entry_id_rejected")
            continue
        fields = {k: copy.deepcopy(raw[k]) for k in _OVERLAY_FIELDS if k in raw}
        if eid in index:
            base[index[eid]].update(fields)
        else:
            item = {"id": eid}
            item.update(fields)
            if len(base) >= MAX_ENTRIES:
                warnings.append("overlay_entry_limit")
                continue
            base.append(item)
            index[eid] = len(base) - 1
    return base


def _collect_assets(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for entry in entries:
        eid = str(entry.get("id") or "")
        study_id = str(entry.get("study_id") or "")
        for item in list(entry.get("report_links") or []) + list(entry.get("artifacts") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            if not name or name in seen:
                continue
            seen.add(name)
            out.append({
                "entry_id": eid,
                "study_id": study_id,
                "name": name,
                "kind": str(item.get("kind") or "other"),
                "date": str(item.get("date") or ""),
                "description": copy.deepcopy(item.get("description") or {"zh": "", "en": ""}),
                "label": copy.deepcopy(item.get("label") or item.get("description")
                                       or {"zh": "", "en": ""}),
                "available": bool(item.get("available")),
            })
            if len(out) >= MAX_ASSETS:
                return out
    out.sort(key=lambda a: (a.get("date") or "", a.get("name") or ""), reverse=True)
    return out


def _dedupe_warnings(warnings: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for w in warnings:
        s = _clean_text(w, max_len=100)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
        if len(out) >= 40:
            break
    return out


def list_research(*, catalog_path: Any = None,
                  available_job_ids: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Project the built-in research catalog plus an optional fixed overlay.

    ``catalog_path`` is for operator/test use only; the HTTP handler never
    accepts a path from a request.  ``available_job_ids`` only controls the
    read-only ``linked_jobs[].available`` flag, never file access.
    """
    raw_defaults = [copy.deepcopy(e) for e in _DEFAULT_ENTRIES]
    overlay_entries, replace_defaults, present, warnings = _load_overlay(catalog_path)
    merged = _merge_entries(raw_defaults, overlay_entries, replace_defaults, warnings)
    entries: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    for raw in merged[:MAX_ENTRIES]:
        try:
            entry = _norm_entry(raw, warnings, available_job_ids)
        except Exception:  # noqa: BLE001 - one malformed entry must not kill the catalog
            warnings.append("overlay_entry_rejected")
            continue
        if entry is None or entry["id"] in seen_ids:
            continue
        seen_ids.add(entry["id"])
        entries.append(entry)
    warnings = _dedupe_warnings(warnings)
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "read_only": True,
        "catalog_source": "builtin+overlay" if present else "builtin",
        "overlay_present": bool(present),
        "count": len(entries),
        "entries": entries,
        "assets": _collect_assets(entries),
        "warnings": warnings,
    }


def decorate_job_availability(payload: Dict[str, Any],
                              available_job_ids: Iterable[str]) -> Dict[str, Any]:
    """Recompute ``linked_jobs[].available`` from the current job store."""
    if not isinstance(payload, dict):
        return payload
    avail = {str(x) for x in (available_job_ids or [])}
    for entry in payload.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        ids = _job_ids(entry.get("linked_job_ids"))
        entry["linked_jobs"] = _linked_jobs(ids, avail)
    return payload


def empty_research_payload(message: str = "research catalog is temporarily unavailable") -> Dict[str, Any]:
    """Structured, path-free unavailable payload used by the HTTP handler."""
    return {
        "ok": False,
        "schema_version": SCHEMA_VERSION,
        "read_only": True,
        "catalog_source": "unavailable",
        "overlay_present": False,
        "count": 0,
        "entries": [],
        "assets": [],
        "warnings": [],
        "message": _clean_text(message, max_len=200),
    }
