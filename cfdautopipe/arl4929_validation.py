"""Offline ARL-TR-4929 / ANSR alpha=2 validation helpers (pure stdlib, no side effects).

用途（仅离线）：
  * 固化论文 ARL-TR-4929（DeSpirito 2009）Table A-1/A-2 的 SB、Ma=0.60、alpha=2 deg
    参照值与来源/边界标签；论文数值只作对照，绝不进入收敛判据。
  * 提供可单测的纯函数：alpha=2 deg 来流/风轴/体轴向量、总力 -> 体轴/风轴系数、
    力矩参考点平移 M_new = M_old + (r_old - r_new) x F、力矩系数、xcp 与割线导数；
    缺少原始量或没有显式确认的论文轴符号映射时返回 status="needs_data"，不静默猜。
  * 提供干跑计划（路径 A 默认；路径 B 仅条件性规划）、预算/守卫/收敛判据与
    “现有 A3/route 入口不改代码是否够用”的缺口快照。
  * 不 import Fluent/PyFluent，不联网，不写文件，不启动任何进程；没有 execute 入口。

重要边界：
  * 坐标约定是本模块显式选定的离线约定，不是从 Fluent/PyFluent 文档或论文原文
    证明的符号体系；即使纯函数自测通过，也不能据此宣称与 Fluent 或论文的轴/符号
    已经一致。实际运行前必须在受控环境读回/验证，并保留 assumptions/needs_confirmation。
  * 论文是 CFD++ k-epsilon-R 计算报告（不是实验）；与我们的 ANSR 几何未确认逐点一致
    （8.5 d 卵形半径待核）、Re 差约 50 倍。结果只能作相邻 CFD 参考，不称验证级。
"""
from __future__ import annotations

import copy
import math
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "arl4929_validation.v1"
MODULE_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# 1. Frozen case / reference constants (our ANSR A; d=1 m full-scale model)
# ---------------------------------------------------------------------------
D_M = 1.0
V_MS = 204.1754
RHO_KG_M3 = 1.225012
T_K = 288.15
P_PA = 101325.0
MACH = 0.60
ALPHA_DEG = 2.0
ALPHA_RAD = math.radians(ALPHA_DEG)
SPIN_PD_OVER_2V = 0.315
WALL_TEMPERATURE_K = 288.15
WALL_ZONE = "ansr_sb.1:fluid-region-1"
SPIN_AXIS_ORIGIN_M = [0.0, 0.0, 0.0]
SPIN_AXIS_DIRECTION = [-1.0, 0.0, 0.0]

AREA_M2 = math.pi * D_M * D_M / 4.0
Q_INF_PA = 0.5 * RHO_KG_M3 * V_MS * V_MS
QA_N = Q_INF_PA * AREA_M2
MOMENT_LENGTH_M = D_M

#: Paper Appendix A moment reference point: 4.036 cal from nose.  Our model has 1 cal = 1 d = 1 m.
X_REF_CAL = 4.036
X_REF_M = X_REF_CAL * D_M
MOMENT_REFERENCE_POINT_M = [X_REF_M, 0.0, 0.0]

EVIDENCE_PDF = {
    "path": "benchmarks/fluent/ARL-TR-4929.pdf",
    "bytes": 1666467,
    "sha256": "22929564C9AB2995D978B0B0172EA5C9C7119860A8EE091BE17C8DD0038D0AC5",
    "pdf_pages": 46,
}

TARGET_CASE = {
    "case_name": "ARL-TR-4929_adjacent_SB_M060_A2_spin0315",
    "tail": "SB",
    "geometry": "7-cal ANSR standard base (flat base), body_only; 2-cal secant ogive + 5-cal cylinder; 8.5 d ogive radius unverified",
    "mach": MACH,
    "alpha_deg": ALPHA_DEG,
    "alpha_sign_convention": "positive alpha tilts far-field flow direction from +X toward +Y in our offline XY convention (unconfirmed vs Fluent/paper axis definitions)",
    "spin_pd_over_2V": SPIN_PD_OVER_2V,
    "wall_zone": WALL_ZONE,
    "spin_axis_origin_m": SPIN_AXIS_ORIGIN_M,
    "spin_axis_direction": SPIN_AXIS_DIRECTION,
    "T_K": T_K,
    "p_Pa": P_PA,
    "wall_temperature_K": WALL_TEMPERATURE_K,
    "d_m": D_M,
    "L_body_m": 7.0 * D_M,
    "area_m2": AREA_M2,
    "velocity_m_s": V_MS,
    "density_kg_m3": RHO_KG_M3,
    "dynamic_pressure_Pa": Q_INF_PA,
    "q_times_area_N": QA_N,
    "moment_reference_point_m": MOMENT_REFERENCE_POINT_M,
    "moment_reference_length_m": MOMENT_LENGTH_M,
    "turbulence_model_requested": "Spalart-Allmaras (managed entry readback; NOT a claim that managed entry supports alpha=2 without offline wrapper)",
    "solver": "Fluent density-based implicit, steady, absolute velocity, energy on, ideal-gas air + Sutherland (existing A3 baseline)",
}

# ---------------------------------------------------------------------------
# 2. Paper reference table (ARL-TR-4929, standard-base, alpha=2 deg, Ma=0.60)
# ---------------------------------------------------------------------------
PAPER_REFERENCE = {
    "source_report": "ARL-TR-4929, James DeSpirito, CFD Prediction of Magnus Effect in Subsonic to Supersonic Flight, September 2009",
    "pdf": EVIDENCE_PDF,
    "table_A1": {
        "title": "Static aerodynamic coefficient data: standard-base configuration, 7-cal. ANSR",
        "pdf_page": 34,
        "printed_page": 26,
        "row": {"Mach": 0.60, "alpha_deg": 2.0},
    },
    "table_A2": {
        "title": "Aerodynamic derivative data: standard-base configuration, 7-cal. ANSR",
        "pdf_page": 35,
        "printed_page": 27,
        "row": {"Mach": 0.60, "alpha_deg": 2.0},
    },
    "moment_reference_point": {
        "cal_from_nose": X_REF_CAL,
        "pdf_page": 33,
        "printed_page": 25,
        "quote": "Moment reference point is 4.036 cal. from nose in these tables.",
    },
    "paper_conditions": {
        "tail": "SB",
        "mach": 0.60,
        "alpha_deg": 2.0,
        "spin_pd_over_2V": 0.315,
        "farfield_T_K": 288.0,
        "farfield_p_Pa": 101325.0,
        "wall_T_K": 288.0,
        "paper_diameter_m": 0.02,
        "paper_length_m": 0.14,
        "note": "Paper gives Mach, alpha, T/P (288 K, 101.325 kPa), spin definition and d=20 mm; it does not state U, rho, mu, Re or altitude numerically.",
    },
    "static_coefficients": {
        "CX": 0.2866,
        "CXb": 0.1853,
        "CXf": 0.1013,
        "CY": -0.0114,
        "CN": 0.0837,
        "Cl": -0.0179,
        "Cm": 0.1772,
        "Cn": -0.0043,
        "xcp_cal": 1.9183,
    },
    "derivative_coefficients_optional": {
        "CN_alpha": 2.3975,
        "Cm_alpha": 5.0772,
        "Clp": -0.0570,
        "CYp_alpha": -1.0337,
        "Cnp_alpha": -0.3926,
        "Cmq_plus_Cm_alphadot": -30.06,
        "Cmq_plus_Cm_alphadot_note": (
            "Table A-2 gives one value per Mach row (not per alpha). Report says pitch damping was "
            "computed separately with steady lunar coning in a rotating reference frame; it is NOT "
            "derivable from a single static alpha=2 run and must be reported NOT_RUN by this pilot."
        ),
    },
    "value_origin": (
        "Paper's own CFD values (CFD++ 6.1.1 steady RANS k-epsilon-R on SB-1 for the main steady matrix; "
        "cubic k-epsilon was used for RANS/LES starting solutions and Appendix rows are not individually "
        "tagged by model). NOT experimental measurements. Experimental comparison curves in Figs. 3-10 cite "
        "BRL-MR-775 / BRL-R-876 / BRL-R-1720 and are not numerically tabulated in the local PDF."
    ),
    "alpha0_context_for_existing_A_only": {
        "static": {"CX": 0.2837, "CY": -0.0009, "CN": -0.0007, "Cl": -0.0179, "Cm": 0.0020, "Cn": 0.0023},
        "derivative": {"Clp": -0.0567},
        "note": (
            "Only axial force and rolling moment are physically nonzero at alpha=0 (report PDF p.15 / printed p.7); "
            "small CN/CY/Cn/Cm are table rounding residuals. Existing ANSR A is alpha=0 and cannot validate Magnus."
        ),
    },
}

#: Flags that MUST accompany any use of PAPER_REFERENCE.
PAPER_REFERENCE_FLAGS = {
    "reference_kind": "adjacent_cfd_reference",
    "is_experimental_measurement": False,
    "is_validation_level": False,
    "geometry_pointwise_identity_confirmed": False,
    "reynolds_similarity_confirmed": False,
    "paper_diameter_m": 0.02,
    "our_diameter_m": 1.0,
    "scale_ratio": 50.0,
    "paper_Re_D_approx": 2.797e5,
    "our_Re_D_approx": 1.398e7,
    "paper_turbulence_model": "CFD++ three-equation k-epsilon-R (main steady RANS)",
    "our_managed_model": "Fluent 2025 R1 Spalart-Allmaras, vorticity-based production, enhanced wall treatment on, curvature/corner-flow corrections off",
    "model_difference_note": (
        "Different code, turbulence closure and mesh family. Our A3 readback does not establish an SA-noft2/SA-ft2 variant; "
        "do not claim the models match. Differences cannot be attributed to mesh error alone."
    ),
    "not_for_convergence_criteria": True,
    "not_experiment": True,
    "image_or_text_citation": "Table A-1 p.34/printed p.26 and Table A-2 p.35/printed p.27; moment ref p.33/printed p.25",
    "source_pdf_sha256": EVIDENCE_PDF["sha256"],
}

#: Preliminary candidate axis mapping only.  NOT confirmed; never auto-applied to paper symbols.
#: Two alternatives are listed because the paper's body-axis positive senses (x/y/z, Cm/Cn axes)
#: are not established by the numeric tables alone and our Fluent global axes are arbitrary.
CANDIDATE_AXIS_MAPPINGS = [
    {
        "name": "candidate_A_xy_plane_normal_along_plusY",
        "confirmed": False,
        "note": "If our +Y is the paper's normal-force axis in the alpha plane (alpha in our XY plane), +Z side; signs unconfirmed.",
        "CX": {"quantity": "body_Cx", "sign": 1.0},
        "CN": {"quantity": "body_Cy", "sign": 1.0},
        "CY": {"quantity": "body_Cz", "sign": 1.0},
        "Cl": {"quantity": "CMx_xref", "sign": 1.0},
        "Cm": {"quantity": "CMy_xref", "sign": 1.0},
        "Cn": {"quantity": "CMz_xref", "sign": 1.0},
    },
    {
        "name": "candidate_B_xz_plane_normal_along_plusZ",
        "confirmed": False,
        "note": "If our +Z is the paper's vertical/normal-force axis and paper y is horizontal side; signs unconfirmed.",
        "CX": {"quantity": "body_Cx", "sign": 1.0},
        "CN": {"quantity": "body_Cz", "sign": 1.0},
        "CY": {"quantity": "body_Cy", "sign": 1.0},
        "Cl": {"quantity": "CMx_xref", "sign": 1.0},
        "Cm": {"quantity": "CMy_xref", "sign": 1.0},
        "Cn": {"quantity": "CMz_xref", "sign": 1.0},
    },
]

ALLOWED_MAPPING_QUANTITIES = {
    "body_Cx", "body_Cy", "body_Cz",
    "wind_CD", "wind_CN", "wind_CY",
    "CMx_xref", "CMy_xref", "CMz_xref",
}

# ---------------------------------------------------------------------------
# 3. Pure math helpers
# ---------------------------------------------------------------------------
def _finite_float(value: Any, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number (bool/str/None rejected); got {value!r}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite; got {value!r}")
    if positive and out <= 0.0:
        raise ValueError(f"{name} must be > 0; got {value!r}")
    return out


def _vec3(value: Any, name: str) -> list[float]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a 3-element numeric sequence; got {type(value).__name__}")
    if len(value) != 3:
        raise ValueError(f"{name} must have exactly 3 components; got {len(value)}")
    return [_finite_float(v, f"{name}[{i}]") for i, v in enumerate(value)]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(float(a[i]) * float(b[i]) for i in range(3))


def _cross(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _norm(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _round_list(values: Sequence[float], digits: int = 12) -> list[float]:
    return [round(float(v), digits) for v in values]


def _axpy3(a: float, x: Sequence[float], b: float, y: Sequence[float]) -> list[float]:
    return [a * float(x[i]) + b * float(y[i]) for i in range(3)]


def freestream_direction(alpha_deg: float = ALPHA_DEG, *, sign: float = 1.0) -> list[float]:
    """Unit freestream direction in our body-fixed Fluent frame for the offline XY convention.

    Definition: +X is body axial from nose to base (also the existing A3 alpha=0 flow/drag
    direction).  For alpha > 0 the far-field flow direction is rotated from +X toward +Y by
    alpha: u_hat = (cos alpha, sign*sin alpha, 0).  At alpha=0 this returns [1, 0, 0], exactly
    the existing A3 flow_direction.  Whether Fluent's pressure-far-field expects this sign for
    the paper's "+alpha" is NOT proven here and must be confirmed in the controlled run.
    """
    a = math.radians(_finite_float(alpha_deg, "alpha_deg"))
    sgn = _finite_float(sign, "sign")
    if sgn not in (-1.0, 1.0):
        raise ValueError("sign must be +1.0 or -1.0")
    if abs(a) >= math.pi / 2.0:
        raise ValueError("offline convention supports |alpha_deg| < 90 only")
    u = [math.cos(a), sgn * math.sin(a), 0.0]
    n = _norm(u)
    return [u[0] / n, u[1] / n, 0.0]


def wind_axes(alpha_deg: float = ALPHA_DEG, *, sign: float = 1.0) -> dict[str, Any]:
    """Return orthonormal axes for our offline XY convention.

    flow_direction d = (cos a, sign*sin a, 0) (drag/wind-axis streamwise direction).
    normal_direction n = (-sign*sin a, cos a, 0) = R_z(sign*a) * (0,1,0).
    lateral_direction l = (0,0,1).
    Then (d, n, l) is right-handed (d x n = l) and at alpha=0 reduces to (+X,+Y,+Z),
    matching existing A3 CD=Fx/(qA) and its +Y "CL" component.  At alpha=+2 deg,
    d=(0.9993908270...,0.0348994967...,0), n=(-0.0348994967...,0.9993908270...,0).
    This is a declared offline convention, not a claim that Fluent/paper signs are identical.
    """
    d = freestream_direction(alpha_deg, sign=sign)
    n = [-d[1], d[0], 0.0]
    l = [0.0, 0.0, 1.0]
    return {
        "alpha_deg": _finite_float(alpha_deg, "alpha_deg"),
        "alpha_rad": math.radians(float(alpha_deg)),
        "sign": _finite_float(sign, "sign"),
        "flow_direction": d,
        "normal_direction": n,
        "lateral_direction": l,
        "convention": "offline_XY_body_fixed: d=(cos, sign*sin, 0), n=(-sign*sin, cos, 0), l=(0,0,1); d x n = l",
        "orthonormal_expected": True,
        "needs_confirmation": [
            "offline XY convention vs Fluent pressure-far-field flow_direction sign for paper '+' alpha",
            "which Fluent transverse axis corresponds to paper CN normal force vs CY side force and their signs",
        ],
    }


def coefficients_from_total_force(
    force_N: Sequence[float],
    q_times_area_N: float = QA_N,
    alpha_deg: float = ALPHA_DEG,
    *,
    sign: float = 1.0,
) -> dict[str, Any]:
    """Convert a total force vector (global/body axes as returned by existing A3) to coefficients.

    Body components: Cx_body=Fx/(qA), Cy_body=Fy/(qA), Cz_body=Fz/(qA).
    Wind-axis components (offline XY convention): CD_wind=F.d/(qA), CN_wind=F.n/(qA),
    CY_wind=F.l/(qA).  Output does NOT assert paper CN/CY equality; map explicitly later.
    """
    F = _vec3(force_N, "force_N")
    qa = _finite_float(q_times_area_N, "q_times_area_N", positive=True)
    axes = wind_axes(alpha_deg, sign=sign)
    d, n, l = axes["flow_direction"], axes["normal_direction"], axes["lateral_direction"]
    return {
        "status": "computed",
        "q_times_area_N": qa,
        "alpha_deg": axes["alpha_deg"],
        "force_N": F,
        "flow_direction": d,
        "normal_direction": n,
        "lateral_direction": l,
        "body_coefficients": {
            "body_Cx": F[0] / qa,
            "body_Cy": F[1] / qa,
            "body_Cz": F[2] / qa,
        },
        "wind_axis_coefficients": {
            "wind_CD": _dot(F, d) / qa,
            "wind_CN": _dot(F, n) / qa,
            "wind_CY": _dot(F, l) / qa,
        },
        "definitions": {
            "body": "C_i = F_i / (q_inf * A), components in global/body axes as returned by Fluent",
            "wind": "C_D=F.d/(qA); C_N,w=F.n/(qA); C_Y,w=F.l/(qA); d=(cos, sign*sin,0), n=(-sign*sin,cos,0), l=(0,0,1)",
        },
        "assumptions": [
            "Fluent total force vector uses same +X,+Y,+Z axes as existing A3 report (no hidden frame rotation applied)",
            "our offline XY flow rotation convention; sign/axis vs paper not yet confirmed",
        ],
        "needs_confirmation": axes["needs_confirmation"],
    }


def shift_moment(
    moment_about_old_Nm: Sequence[float],
    force_N: Sequence[float],
    old_center_m: Sequence[float],
    new_center_m: Sequence[float],
) -> dict[str, Any]:
    """Translate a moment vector from old reference point to new one.

    Exact vector identity for a force system: M_new = M_old + (r_old - r_new) x F.
    Sign check: a pure force F applied at r_F has M_old=(r_F-r_old)xF, and
    M_old+(r_old-r_new)xF=(r_F-r_new)xF=M_new.
    For old=(0,0,0), new=(x_ref,0,0): delta=(0, x_ref*Fz, -x_ref*Fy).
    """
    M_old = _vec3(moment_about_old_Nm, "moment_about_old_Nm")
    F = _vec3(force_N, "force_N")
    r_old = _vec3(old_center_m, "old_center_m")
    r_new = _vec3(new_center_m, "new_center_m")
    dr = [r_old[i] - r_new[i] for i in range(3)]
    delta = _cross(dr, F)
    M_new = [M_old[i] + delta[i] for i in range(3)]
    return {
        "status": "computed",
        "formula": "M_new = M_old + (r_old - r_new) x F",
        "old_center_m": r_old,
        "new_center_m": r_new,
        "r_old_minus_r_new_m": dr,
        "force_N": F,
        "moment_old_Nm": M_old,
        "delta_moment_Nm": delta,
        "moment_new_Nm": M_new,
        "inverse_identity": "M_old = M_new + (r_new - r_old) x F",
    }


def moment_coefficients(
    moment_Nm: Sequence[float],
    q_times_area_N: float = QA_N,
    reference_length_m: float = MOMENT_LENGTH_M,
) -> dict[str, Any]:
    """C_M,i = M_i / (q_inf * A * d_ref). Returns vector in N*m basis and coefficients."""
    M = _vec3(moment_Nm, "moment_Nm")
    qa = _finite_float(q_times_area_N, "q_times_area_N", positive=True)
    L = _finite_float(reference_length_m, "reference_length_m", positive=True)
    denom = qa * L
    return {
        "status": "computed",
        "denominator_Nm": denom,
        "reference_length_m": L,
        "moment_Nm": M,
        "vector": [M[0] / denom, M[1] / denom, M[2] / denom],
        "CMx": M[0] / denom,
        "CMy": M[1] / denom,
        "CMz": M[2] / denom,
        "definition": "C_M,i = M_i / (q_inf * A * d_ref); component name CMx/CMy/CMz refers to global/body Fluent axes unless a paper mapping is explicitly supplied",
    }


def xcp_from_coefficients(Cm: float, CN: float, x_ref_cal: float = X_REF_CAL) -> dict[str, Any]:
    """Single-point xcp estimate: xcp = x_ref - Cm/CN (in cal/d units, nose origin)."""
    cm = _finite_float(Cm, "Cm")
    cn = _finite_float(CN, "CN")
    xref = _finite_float(x_ref_cal, "x_ref_cal")
    if abs(cn) < 1.0e-6:
        return {
            "status": "needs_data",
            "reason": "CN is ~0; xcp = x_ref - Cm/CN is ill-conditioned. Report not defined (alpha=0 has CN~0).",
            "Cm": cm, "CN": cn, "x_ref_cal": xref,
        }
    return {
        "status": "computed",
        "xcp_cal": xref - cm / cn,
        "xcp_d": xref - cm / cn,
        "x_ref_cal": xref,
        "formula": "xcp = x_ref - Cm/CN (x measured from nose, cal/d)",
        "kind": "single_point_estimate_not_a_derivative_fit",
    }


def secant_derivatives(paper_coefficients: Mapping[str, Any], alpha_deg: float = ALPHA_DEG, spin: float = SPIN_PD_OVER_2V) -> dict[str, Any]:
    """Single-point secant approximations from alpha=2 total coefficients; NOT independent derivative fits.

    Fail-closed: non-numeric/non-finite inputs, alpha=0, or spin <= 0 return status='needs_data'
    with an explicit reason instead of raising ZeroDivisionError or fabricating finite derivatives.
    """
    try:
        a = math.radians(_finite_float(alpha_deg, "alpha_deg"))
        p = _finite_float(spin, "spin")
    except Exception as exc:  # noqa: BLE001
        return {"status": "needs_data", "reason": f"invalid alpha_deg or spin: {exc}"}
    if a == 0.0:
        return {"status": "needs_data", "reason": "alpha=0: derivatives not defined from a single zero-alpha point"}
    if p <= 0.0:
        return {
            "status": "needs_data",
            "reason": (
                "spin p = p*d/(2V) must be finite and > 0 for Clp/CYpalpha/Cnpalpha secant "
                f"approximations; got {p!r}. Refusing division by zero / non-physical spin."
            ),
            "input_spin_p": p,
            "input_alpha_deg": float(alpha_deg),
        }
    if not isinstance(paper_coefficients, Mapping):
        return {"status": "needs_data", "reason": "paper_coefficients must be a mapping of total coefficients"}
    out: dict[str, Any] = {
        "status": "computed",
        "kind": "single_point_secant_approximation",
        "caveat": "Not equivalent to paper Table A-2 derivative fits; only for bounded order-of-magnitude cross-check.",
        "alpha_deg": float(alpha_deg), "alpha_rad": a, "spin_p": p,
        "Cmq_plus_Cm_alphadot": {
            "status": "not_run",
            "reason": "Requires independent steady lunar-coning/rotating-frame calculation or dynamic derivative method; not derivable from a single static alpha=2 steady run.",
        },
    }
    mapping = {
        "CNα_secant": ("CN", a),
        "Cmα_secant": ("Cm", a),
        "Clp_secant": ("Cl", p),
        "CYpα_secant": ("CY", p * a),
        "Cnpα_secant": ("Cn", p * a),
    }
    vals: dict[str, float] = {}
    for name, (key, denom) in mapping.items():
        if key in paper_coefficients:
            try:
                val = _finite_float(paper_coefficients[key], key) / denom
            except Exception as exc:  # noqa: BLE001
                return {"status": "needs_data", "reason": f"invalid coefficient {key!r} for {name}: {exc}"}
            if not math.isfinite(val):
                return {"status": "needs_data", "reason": f"non-finite secant derivative {name} for {key!r}"}
            vals[name] = val
    out["values"] = vals
    return out


# ---------------------------------------------------------------------------
# 4. Raw A3/Fluent extraction & paper conversion (fail-closed on missing data)
# ---------------------------------------------------------------------------
def _needs(missing: Sequence[str], *, reason: str, **extra: Any) -> dict[str, Any]:
    out = {"status": "needs_data", "missing": list(missing), "reason": reason}
    out.update(extra)
    return out


def extract_a3_raw_sections(forces_section: Any, moment_section: Any) -> dict[str, Any]:
    """Extract total force/moment vectors from existing postprocess JSON sections.

    Expected shape mirrors real `wall.forces` and `wall.moment` from
    `a3_postprocess_*.json`: status='measured', used_zone_key=WALL_ZONE,
    and the COMPLETE component set pressure_force_N / viscous_force_N / total_force_N
    for forces and pressure_moment_Nm / viscous_moment_Nm / total_moment_Nm for moments
    (each a 3-vector of finite numbers), plus center_m[3] for the moment's old origin.
    The three components must be complete as a set and pressure + viscous must equal total
    within 1e-7 * scale; a half-set (e.g. pressure without viscous or without total) is
    rejected as needs_data rather than silently skipped. Real A3 postprocess sections
    always carry all three. Minimal total-only sections are NOT accepted by this strict contract.
    Missing/unsupported/mismatched input returns status='needs_data' (never zero-fills).
    """
    missing: list[str] = []
    if not isinstance(forces_section, Mapping):
        missing.append("forces_section")
    if not isinstance(moment_section, Mapping):
        missing.append("moment_section")
    if missing:
        return _needs(missing, reason="forces or moment section absent; no zero-fill")

    if forces_section.get("status") != "measured":
        missing.append("forces.status=='measured'")
    if moment_section.get("status") != "measured":
        missing.append("moment.status=='measured'")
    if forces_section.get("used_zone_key") != WALL_ZONE:
        missing.append(f"forces.used_zone_key=={WALL_ZONE!r}")
    if moment_section.get("used_zone_key") != WALL_ZONE:
        missing.append(f"moment.used_zone_key=={WALL_ZONE!r}")

    F = pF = vF = M = pM = vM = None
    for name, section, key in (("total_force_N", forces_section, "total_force_N"),):
        try:
            F = _vec3(section.get(key), name)
        except Exception as exc:  # noqa: BLE001
            missing.append(f"{name}: {exc}")
    try:
        M = _vec3(moment_section.get("total_moment_Nm"), "total_moment_Nm")
    except Exception as exc:  # noqa: BLE001
        missing.append(f"total_moment_Nm: {exc}")

    # Complete pressure/viscous/total set is REQUIRED for both forces and moments.
    # A half-set (e.g. pressure present but viscous absent) must fail closed, never be skipped.
    for label, section, pkey, vkey, tkey in (
        ("force", forces_section, "pressure_force_N", "viscous_force_N", "total_force_N"),
        ("moment", moment_section, "pressure_moment_Nm", "viscous_moment_Nm", "total_moment_Nm"),
    ):
        present = [k for k in (pkey, vkey, tkey) if k in section]
        absent = [k for k in (pkey, vkey, tkey) if k not in section]
        if absent:
            missing.append(f"{label}_components_incomplete: missing {absent} (present={present}; pressure/viscous/total must be a complete set)")
        if not absent:
            try:
                p = _vec3(section[pkey], pkey); v = _vec3(section[vkey], vkey); t = _vec3(section[tkey], tkey)
                scale = max(1.0, max(abs(x) for x in p + v + t))
                diff = max(abs((p[i] + v[i]) - t[i]) for i in range(3))
                if diff > 1e-7 * scale:
                    missing.append(f"{label}_pressure_plus_viscous_consistency(diff={diff:.3e})")
            except Exception as exc:  # noqa: BLE001
                missing.append(f"{label}_components_unparseable: {exc}")

    old_center = None
    if "center_m" not in moment_section:
        missing.append("moment.center_m (old moment reference point; not assumed)")
    else:
        try:
            old_center = _vec3(moment_section.get("center_m"), "moment.center_m")
        except Exception as exc:  # noqa: BLE001
            missing.append(f"moment.center_m: {exc}")

    if missing:
        return _needs(missing, reason="required raw A3 force/moment fields missing or inconsistent; refusing to fabricate paper coefficients")

    return {
        "status": "ok",
        "source": "A3-style postprocess sections (wall.forces / wall.moment)",
        "used_zone_key": WALL_ZONE,
        "total_force_N": F,
        "total_moment_Nm": M,
        "moment_center_m": old_center,
        "components_complete": True,
        "force_components_present": [k for k in ("pressure_force_N", "viscous_force_N", "total_force_N") if k in forces_section],
        "moment_components_present": [k for k in ("pressure_moment_Nm", "viscous_moment_Nm", "total_moment_Nm") if k in moment_section],
    }


def extract_a3_raw_from_document(doc: Any) -> dict[str, Any]:
    """Convenience wrapper for a full postprocess JSON document: reads doc['wall']['forces'|'moment']."""
    if not isinstance(doc, Mapping):
        return _needs(["postprocess_document"], reason="document is not a JSON object")
    wall = doc.get("wall")
    if not isinstance(wall, Mapping):
        return _needs(["wall"], reason="postprocess document has no wall section")
    return extract_a3_raw_sections(wall.get("forces"), wall.get("moment"))


def _validate_axis_mapping(axis_mapping: Any) -> tuple[dict[str, dict[str, Any]] | None, list[str]]:
    missing: list[str] = []
    if not isinstance(axis_mapping, Mapping):
        return None, ["axis_mapping (must be an explicit mapping object)"]
    if axis_mapping.get("confirmed") is not True:
        missing.append("axis_mapping.confirmed==True (candidate mappings are unconfirmed)")
    out: dict[str, dict[str, Any]] = {}
    for symbol in ("CX", "CN", "CY", "Cl", "Cm", "Cn"):
        spec = axis_mapping.get(symbol)
        if not isinstance(spec, Mapping):
            missing.append(f"axis_mapping.{symbol}")
            continue
        q = spec.get("quantity")
        if q not in ALLOWED_MAPPING_QUANTITIES:
            missing.append(f"axis_mapping.{symbol}.quantity in {sorted(ALLOWED_MAPPING_QUANTITIES)}")
            continue
        try:
            sg = _finite_float(spec.get("sign"), f"axis_mapping.{symbol}.sign")
        except Exception as exc:  # noqa: BLE001
            missing.append(f"axis_mapping.{symbol}.sign: {exc}")
            continue
        if sg not in (-1.0, 1.0):
            missing.append(f"axis_mapping.{symbol}.sign must be +1 or -1")
            continue
        out[symbol] = {"quantity": q, "sign": sg}
    return (out if not missing else None), missing


def convert_total_force_moment_to_paper(
    total_force_N: Any,
    total_moment_about_old_Nm: Any,
    old_center_m: Any,
    *,
    alpha_deg: float = ALPHA_DEG,
    alpha_sign: float = 1.0,
    q_times_area_N: float = QA_N,
    moment_ref_length_m: float = MOMENT_LENGTH_M,
    new_center_m: Sequence[float] = MOMENT_REFERENCE_POINT_M,
    axis_mapping: Any = None,
) -> dict[str, Any]:
    """Strict conversion: compute vector quantities; emit paper symbols only with explicit mapping.

    Always (when raw quantities valid) returns:
      * body force coefficients (body_Cx/Cy/Cz)
      * wind-axis coefficients under our offline XY convention (wind_CD/wind_CN/wind_CY)
      * moment shifted to new_center_m [default 4.036 m] and its coefficients (CMx_xref/CMy_xref/CMz_xref)
    Paper-symbol coefficients (CX/CN/CY/Cl/Cm/Cn) are produced ONLY if axis_mapping is explicitly
    supplied with confirmed=True and all six symbol->quantity/sign entries.  Otherwise status is
    'needs_data' with missing=['paper_axis_mapping'] and the unconfirmed values stay under
    'computed_vector_quantities'; nothing is forced into paper symbols.
    """
    try:
        F = _vec3(total_force_N, "total_force_N")
        M_old = _vec3(total_moment_about_old_Nm, "total_moment_about_old_Nm")
        r_old = _vec3(old_center_m, "old_center_m")
        r_new = _vec3(new_center_m, "new_center_m")
    except Exception as exc:  # noqa: BLE001
        return _needs(["total_force_N", "total_moment_about_old_Nm", "old_center_m"], reason=f"invalid raw vector: {exc}")
    try:
        qa = _finite_float(q_times_area_N, "q_times_area_N", positive=True)
        L = _finite_float(moment_ref_length_m, "moment_ref_length_m", positive=True)
    except Exception as exc:  # noqa: BLE001
        return _needs(["q_times_area_N", "moment_ref_length_m"], reason=f"invalid reference constant: {exc}")

    try:
        force_conv = coefficients_from_total_force(F, qa, alpha_deg, sign=alpha_sign)
        mshift = shift_moment(M_old, F, r_old, r_new)
        mcoef_old = moment_coefficients(M_old, qa, L)
        mcoef_new = moment_coefficients(mshift["moment_new_Nm"], qa, L)
    except Exception as exc:  # noqa: BLE001
        return _needs(["alpha_deg", "alpha_sign"], reason=f"conversion failed: {exc}")

    vector_quantities = {
        "body_Cx": force_conv["body_coefficients"]["body_Cx"],
        "body_Cy": force_conv["body_coefficients"]["body_Cy"],
        "body_Cz": force_conv["body_coefficients"]["body_Cz"],
        "wind_CD": force_conv["wind_axis_coefficients"]["wind_CD"],
        "wind_CN": force_conv["wind_axis_coefficients"]["wind_CN"],
        "wind_CY": force_conv["wind_axis_coefficients"]["wind_CY"],
        "CMx_xref": mcoef_new["CMx"],
        "CMy_xref": mcoef_new["CMy"],
        "CMz_xref": mcoef_new["CMz"],
    }
    base = {
        "schema_version": SCHEMA_VERSION,
        "alpha_deg": float(alpha_deg),
        "alpha_sign": float(alpha_sign),
        "q_times_area_N": qa,
        "moment_denominator_Nm": qa * L,
        "old_center_m": r_old,
        "new_center_m": r_new,
        "new_center_cal_from_nose": r_new[0] / D_M,
        "force_conversion": force_conv,
        "moment_shift": mshift,
        "moment_coefficients_about_old_center": mcoef_old,
        "moment_coefficients_about_xref": mcoef_new,
        "computed_vector_quantities": vector_quantities,
        "assumptions": [
            "Fluent total force/moment vectors are in global +X,+Y,+Z as in existing A3 postprocess JSON",
            "Body axis +X is nose->base and Q_inf*A uses d=1 m, S=pi*d^2/4 (qA=%.12g N)" % qa,
            "Paper moment reference point taken as 4.036 cal from nose = 4.036 m for our d=1 m model; moment reference length tentatively d (not explicitly stated in report text)",
            "Our offline XY alpha=+2 deg convention d=(cos,+sin,0), n=(-sin,cos,0), l=(0,0,1) is a declared assumption, not a Fluent/paper sign proof",
        ],
        "needs_confirmation": list(force_conv["needs_confirmation"]) + [
            "paper x/y/z body-axis positive senses vs our Fluent +X/+Y/+Z (especially CN vs CY and Cm vs Cn axes/signs)",
            "paper moment reference length (tentatively d/cal; not explicitly written in report text)",
            "paper alpha sign convention: whether alpha=+2 deg corresponds to our flow_direction=(cos,+sin,0) or its mirror",
        ],
    }
    if axis_mapping is None:
        return _needs(
            ["paper_axis_mapping"],
            reason=(
                "Vector force/moment conversion computed, but no confirmed paper axis/sign mapping was supplied. "
                "Refusing to label body_Cy/Cz or CMy/CMz as paper CN/CY/Cm/Cn. See computed_vector_quantities and "
                "CANDIDATE_AXIS_MAPPINGS (all confirmed=False)."
            ),
            **base,
        )
    mapping, map_missing = _validate_axis_mapping(axis_mapping)
    if mapping is None:
        return _needs(map_missing, reason="axis_mapping incomplete or not confirmed; paper symbols not computed", **base)

    paper: dict[str, float] = {}
    for symbol, spec in mapping.items():
        paper[symbol] = spec["sign"] * vector_quantities[spec["quantity"]]
    out = dict(base)
    out.update({
        "status": "computed_under_supplied_mapping",
        "paper_coefficients": paper,
        "mapping_used": mapping,
        "mapping_confirmed_by_caller": True,
        "still_not_validated": True,
        "note": "Computed under caller-supplied mapping; the module cannot prove this mapping matches Fluent/paper axes. Not a validation-level claim.",
    })
    if "CN" in paper and "Cm" in paper:
        xcp = xcp_from_coefficients(paper["Cm"], paper["CN"], X_REF_CAL)
        out["xcp"] = xcp
        if xcp.get("status") == "computed":
            paper["xcp_cal"] = xcp["xcp_cal"]
    out["secant_derivatives"] = secant_derivatives(paper, alpha_deg, SPIN_PD_OVER_2V)
    return out


def convert_a3_raw_section_to_paper(
    forces_section: Any,
    moment_section: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    """Fail-closed pipeline: extract A3 postprocess sections then convert; missing raw -> needs_data."""
    raw = extract_a3_raw_sections(forces_section, moment_section)
    if raw.get("status") != "ok":
        return raw
    out = convert_total_force_moment_to_paper(
        raw["total_force_N"], raw["total_moment_Nm"], raw["moment_center_m"], **kwargs
    )
    out["raw_extraction"] = raw
    return out


# ---------------------------------------------------------------------------
# 5. Existing A3 applicability & static entry snapshot
# ---------------------------------------------------------------------------
EXISTING_A3_NOT_APPLICABLE = {
    "applicable_as_alpha2_reference_value": False,
    "verdict": "不能把现有 A3 结果当作本次 alpha=+2 deg 论文参照的“我们值”。",
    "reasons": [
        "alpha mismatch: accepted A3 is alpha=0 deg (flow_direction [1,0,0]); target paper row is alpha=+2.0 deg and requires nonzero normal force / pitching moment / Magnus moment.",
        "spin: A3 uses the same dimensionless p*d/(2V)=0.315, but at alpha=0 a spinning body of revolution has zero Magnus side force/moment by symmetry (paper PDF p.15 gives only axial force and rolling moment as physical); spin alone cannot stand in for alpha=2.",
        "model mismatch vs paper: accepted A3 is Fluent Spalart-Allmaras; ARL-TR-4929 is CFD++ steady RANS k-epsilon-R. Existing docs do not establish an SA-noft2/SA-ft2 variant.",
        "convergence: A3 medium/coarse 600-iteration runs are explicitly unconverged (residuals ~3-5e-3 oscillatory plateau; CD/CL and pressure/viscous components drifting; mass imbalance 68.6%/34.4% rhoVA).",
        "outputs: existing postprocess moments are about origin [0,0,0] and only Mx/C_roll is extracted; no Cm/Cn about x_ref=4.036 m, no alpha=2 wind-axis force decomposition, no full-wall y+ distribution, no moment history.",
    ],
    "allowed_use": "Only the alpha=0 row (CX=0.2837, Cl=-0.0179, Clp=-0.0567) can be used as a limited order/sign sanity context; not Magnus, not validation.",
}

# Snapshot facts from source reading on 2026-12-20 (not imports; re-verify hashes before any real run).
EXISTING_ENTRY_SNAPSHOT = {
    "run_ansr_a3_solver.py": {
        "sha256": "6EEB3B817858525E6E082638CFF5677BEB4651FB5944C89012729E492F2CFDF8",
        "supports_sa": True,
        "supports_chunked_iterations": True,
        "supports_alpha_2_by_parameters_only": False,
        "blocking_facts": [
            "CLI (argparse lines ~527-537) has --mesh/--a2-validation/--out/--case-out/--iterations/--chunk/--solver-type/--force; NO --alpha, --flow-direction, or --turbulence-model.",
            "flow direction hard-coded [1,0,0] in force readback (~line 197), plan (~line 567), far-field application (~line 676), and setup gate (~line 416).",
            "plan alpha_deg hard-coded 0.0 (~line 569).",
            "Viscous model hard-set to 'spalart-allmaras' (~line 646); only SA is supported/read back. No k-epsilon-R/SST option.",
            "Body setup/reference values hard-coded T=288.15 K, V=204.1754, d=1 m, p=0 gauge, spin about [-1,0,0] OMEGA; chunk loop requests --iterations pieces and saves only at end (no built-in early-stop on convergence).",
        ],
    },
    "continue_ansr_a3_solver.py": {
        "sha256": "8EBCF69BA43B7A9F119230FC4B7BC9278CF9E1F18E87F2B82B770AAAD5DEC9A0",
        "supports_sa": True,
        "supports_chunked_iterations": True,
        "supports_alpha_2_by_parameters_only": False,
        "blocking_facts": [
            "Loads an explicit saved case/data pair (--case-in/--data-in); it cannot introduce alpha=2 into an existing alpha=0 case.",
            "CLI has --iterations/--chunk/--courant/--iteration-offset and paths only; no flow-direction/alpha option.",
            "Can set CFL via --courant (default 1.0) and required --iteration-offset for continuation; useful only after an alpha=2 first-run case exists.",
        ],
    },
    "postprocess_ansr_a3.py": {
        "sha256": "AEAA24C3B7A3D418AFEEE23FAE1AB4540A3F9E7A57E0F1B36E02939F79CDF709",
        "supports_sa": True,
        "supports_alpha_2_by_parameters_only": False,
        "blocking_facts": [
            "FORCE_AXIS=[1,0,0], MOMENT_CENTER_M=[0,0,0], ROLL_AXIS=[1,0,0] hard-coded (~lines 86-88).",
            "coeff axes drag +X / lift +Y / alpha_deg 0.0 hard-coded (~line 504); only C_roll about +X is extracted; no Cm/Cn about x_ref=4.036 m.",
            "y+ queries only aggregate area-weighted average and facet max; distribution.status='unmeasured' by design. No full-wall distribution extraction.",
            "Read-only loader is a Fluent session (initialize_called=false, iterate_called=false) and still requires resource gate, lock, serial execution and user approval.",
        ],
    },
    "run_ansr_a2_volume.py": {
        "sha256": "B480964DE46D5C7E27BEFB25A4A107D0AD55A4B3984DB0A7C52C44B7FF0ABE6F",
        "supports_sa": False,
        "supports_chunked_iterations": False,
        "supports_alpha_2_by_parameters_only": False,
        "blocking_facts": [
            "Meshing-only FTM runner; BL_STATE hard-coded uniform 30 layers / Rate 1.15 / FirstHeight 0.001 mm and readback hard-checked against 30/0.001/1.15 (~lines 57-75, 683-700); no CLI for FirstHeight/layers/Rate.",
            "No solver configuration; only relevant to conditional Path B new-grid branch, which still needs a scratch-local parameterized copy.",
        ],
    },
}

EXISTING_ENTRY_VERDICT = {
    "can_achieve_alpha2_SA_600_by_parameters_only": False,
    "what_existing_supports": [
        "SA density-based implicit steady setup/readback and chunked iterations (first run 150, continuation can add 450 at CFL 1.0 with --iteration-offset 150) — but only for its hard-coded alpha=0/+X flow case.",
        "Postprocess read-only extraction of force vector (Fx/Fy/Fz), total moment vector about origin [0,0,0], C_roll about +X, y+ aggregate avg/max, six-farfield mass flow — for an existing saved case.",
    ],
    "gaps_requiring_new_scratch_local_implementation": [
        "alpha=+2 deg far-field flow_direction on all six pressure-far-field zones + readback/gate replacement for the frozen direction; no existing CLI supports it.",
        "Frozen wind/body axis sign mapping and raw force/moment extraction at alpha=2 (including My/Mz about origin or direct moment at x_ref=4.036 m, with moment history per chunk) — existing postprocess only extracts Mx/C_roll.",
        "Optional CFL=1.0-from-start and intermediate save/early-stop at chunk boundaries if the plan requires it — existing first-run loop has no break or intermediate case save.",
        "Path B only: inject new BL FirstHeight/layers/Rate into a scratch-local derived meshing wrapper and verify readback/HDF5 flags; existing A2 runner hard-codes old values.",
        "Read-only full-wall y+ distribution extraction (quantiles/area fraction/field sampling) — existing postprocess marks distribution unmeasured.",
    ],
    "no_production_scripts_modified": True,
    "no_wrapper_executed_or_created_in_this_round": True,
}

# ---------------------------------------------------------------------------
# 6. Dry-run plan, budgets, guards, convergence criteria
# ---------------------------------------------------------------------------
BUDGETS = {
    "mesh_path_B_only": {
        "max_sessions": 1,
        "hard_wall_timeout_s": 900,
        "processor_count": 4,
        "auto_retry": False,
        "on_failure": "stop; keep new evidence; do not solve; do not retry",
        "bl_candidate": {
            "OffsetMethodType": "uniform",
            "NumberOfLayers": 30,
            "Rate": 1.15,
            "FirstHeight_mm": 0.002336076,
            "first_height_um": 2.336076,
            "target_location": "cell_centroid (height_factor=2; module output out_of_range)",
            "StairStep": True,
            "BLZoneList": [WALL_ZONE],
            "note": "Planning candidate only; module status out_of_range (compressibility_extrapolation), inputs assumed; existing measured y+ with 1 um is 0.405/0.450 so thickening may violate y+<=0.5. Not executed.",
        },
        "local_sizing_scale_recommended": 1.0,
        "region_size_mm": 2525.0,
        "note": "Path B conditional only; default is Path A with no new mesh.",
    },
    "solver_path_A_or_B": {
        "max_sessions": 1,
        "two_stage_allowed": {"first_max_iterations": 150, "continuation_max_iterations_if_preapproved": 450, "total_max_iterations": 600},
        "total_max_iterations": 600,
        "chunk": 25,
        "hard_wall_timeout_s": 1800,
        "processor_count": 4,
        "auto_retry": False,
        "auto_continue": False,
        "recommended_cfl": 1.0,
        "cfl_note": "Existing first-run entry defaults/reads back 5.0 and continuation supports --courant 1.0; starting at CFL=1.0 requires scratch-local wrapper set/readback. 5.0->1.0 two-stage is the previously observed route.",
        "iterations_budget_note": "Budget proposal only; convergence is NOT implied by completing 600 iterations.",
    },
    "postprocess_readonly": {
        "max_sessions": 1,
        "hard_wall_timeout_s": 300,
        "read_only": True,
        "initialize_called": False,
        "iterate_called": False,
        "writes_case_or_data": False,
        "auto_retry": False,
        "note": "Still a Fluent read-only load; requires approval, resource gate, lock and serial execution. Existing script takes ~30 s historically, not calibrated for new run.",
    },
}

RESOURCE_GUARDS = {
    "require_resources_proposed": {
        "min_free_phys_gb": 4.0,
        "min_free_commit_gb": 8.0,
        "min_c_free_gb": 5.0,
        "min_data_free_gb": 20.0,
    },
    "existing_a3_launch": {"processor_count": 4, "start_timeout_s": 600.0, "cleanup_on_exit": True},
    "single_heavy_session_at_a_time": True,
    "runtime_lock_label_proposed": "ansr-arl4929-validation",
    "scratch_isolation": {
        "temp_tmp_tmpdir_ansys_temp": "route to this run's scratch under data/scratch/route_a_pilot/<run>/",
        "copy_scdocx_to_scratch_before_import": True,
        "snapshot_or_redirect_ansys_user_dirs": True,
        "do_not_delete_user_files_or_old_evidence": True,
    },
    "process_cleanup": "procguard by this-run ownership only; no blind kill; report residue_after; no automatic retry",
    "c_free_planning_time_GiB": 5.0323,
    "c_free_note": "Read-only planning-time snapshot; only ~0.032 GiB above 5.0 GiB gate. NOT current at launch; must re-run require_resources and re-check live free space and user approval before any heavy launch.",
}

CONVERGENCE_CRITERIA = {
    "important": "Paper Table A-1/A-2 values are a reference comparison only and are NEVER inputs to these convergence criteria.",
    "strict_fail_closed_policy": (
        "Every supplied history entry must be a mapping with a finite iteration and finite numeric "
        "CX/CN/Cm/Cl/Cn; invalid entries outside the window are NOT ignored. Missing inputs/data "
        "never pass. converged=True only when every criterion below passes its strict rule."
    ),
    "history_validity": {
        "required_fields": ["iteration", "CX", "CN", "Cm", "Cl", "Cn"],
        "rules": "all entries (entire supplied history) must be mappings; iteration finite >= 0; all five coefficients present, real numeric (not bool), finite; duplicate iteration checkpoints rejected. Any invalid entry fails all history-dependent criteria.",
    },
    "residuals": {
        "criterion": "each required normalized residual drops at least 3 orders of magnitude from its initial value (final <= 1e-3 * initial) AND no sustained upward residual trend in the last-100-iteration window",
        "required_keys": ["continuity", "x-velocity", "y-velocity", "z-velocity", "energy"],
        "optional_nut": "reported but not required for the 3-order rule unless lead adds it",
        "trend": (
            "requires a finite non-negative 'residuals' mapping with all required_keys in EVERY valid "
            "last-window checkpoint. Sustained upward trend = two consecutive positive step differences "
            "(three consecutive checkpoints strictly rising) for any required key. Planning text only says "
            "'末段无持续上升'; this module resolves that ambiguity fail-closed with this explicit definition."
        ),
        "missing_data_policy": "if initial/final residuals or last-window per-checkpoint residuals are unavailable/invalid -> criterion not passed; report needs_data; never infer convergence from force plateau",
    },
    "force_moment_stability": {
        "window": "checkpoints in (max_iter-100, max_iter]; require >=4 valid checkpoints, adjacent iteration spacing <=25, span (last-first) >=75",
        "symbols": ["CX", "CN", "Cm", "Cl"],
        "max_relative_excursion_pct": 0.5,
        "strict_less_than": True,
        "definition": "(max - min) / abs(mean) * 100 within window must be STRICTLY < 0.5 (exactly 0.5 fails; numeric guard: value >= 0.5 - 1e-9 percentage point is treated as boundary and fails; zero mean fails); end-to-end pct also reported",
        "trend": "no sustained upward trend over window checkpoints: two consecutive positive step differences (three consecutive checkpoints strictly rising) for any of CX/CN/Cm/Cl/Cn fails",
        "missing_data_policy": "fewer than 4 valid checkpoints, spacing/span insufficient, invalid history entries, missing symbol or unjudgeable trend -> not passed",
    },
    "cn_stability": {
        "symbol": "Cn",
        "max_abs_range": 5.0e-4,
        "definition": "max(Cn)-min(Cn) within the valid last-window checkpoints <= 5e-4 (absolute, dimensionless) AND no sustained upward trend (same consecutive-increase rule as above)",
        "note": "Small Magnus coefficient (~-0.0043 in paper); absolute criterion proposed and must be pre-registered.",
    },
    "mass_imbalance": {
        "criterion": "abs(sum of six far-field raw algebraic mass flows) / (rho_ref * V_ref * A_ref) <= 1%",
        "threshold_pct": 1.0,
        "missing_data_policy": "missing/non-finite/negative value -> not passed",
        "legacy_diagnostic_not_used": "abs(net)/sum(abs(per-zone)) is diagnostic only; never used as pass criterion",
    },
    "y_plus": {
        "criterion": "actual measured full-wall y+ distribution available; max finite and strictly > 0 and <= 0.5 on first-cell-centroid definition (paper PDF p.12); if min present it must be finite >= 0 and min <= max; area fraction/target band reported",
        "aggregate_only_is_not_enough": True,
        "invalid_value_policy": "distribution_status=='measured' with missing/non-numeric/non-finite/negative/non-positive max, or min>max / negative min, fails (needs_data/not converged); never passed",
        "missing_distribution_policy": "if only area-weighted avg / facet max are present, mark y_plus_distribution missing and overall not converged",
    },
    "on_any_failure": {
        "label": "bounded_unconverged",
        "allowed_claim": "有界未收敛的 alpha=2 对照结果（仅工程参考）",
        "forbidden_claims": ["已收敛", "验证级", "论文验证通过", "网格无关", "GCI 已做"],
    },
}


def _has_sustained_upward(values: Sequence[float]) -> bool:
    """True iff any two consecutive step differences are strictly positive.

    Equivalently: three consecutive checkpoints strictly rise (v[i+2] > v[i+1] > v[i]).
    This is the explicit fail-closed operationalization of the planning text '末段无持续上升'
    (which does not itself give a formula).  A single uptick is not 'sustained'; repeated rises are.
    """
    return any(values[i + 2] > values[i + 1] > values[i] for i in range(len(values) - 2))


def evaluate_convergence(
    history: Sequence[Mapping[str, Any]],
    *,
    residuals_initial: Mapping[str, Any] | None = None,
    residuals_final: Mapping[str, Any] | None = None,
    mass_imbalance_pct: float | None = None,
    y_plus: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Strict, fail-closed convergence evaluator (pure; missing/invalid data NEVER passes).

    Rules (also mirrored in CONVERGENCE_CRITERIA):
      * History validity: `history` must be a non-empty sequence; EVERY supplied entry (including
        entries outside the final window) must be a mapping with finite numeric iteration >= 0
        and finite numeric CX/CN/Cm/Cl/Cn present (bool/str/None/NaN/Inf rejected). Duplicate
        iteration checkpoints are rejected.  Any bad entry fails all history-dependent criteria;
        invalid entries are never silently filtered out.
      * Window / trend: checkpoints in (last_iteration - 100, last_iteration].  The window must
        contain at least 4 valid checkpoints, adjacent iteration gaps <= 25, and span
        (last_window_iteration - first_window_iteration) >= 75.  Insufficient window/spacing => fail.
      * Residuals: for each required normalized residual, finite initial > 0 and final >= 0 with
        final <= 1e-3 * initial.  Trend: EVERY last-window checkpoint must carry a finite
        non-negative `residuals` mapping with all required keys; sustained upward trend (three
        consecutive checkpoints strictly rising; two consecutive positive step differences) in
        any required key fails.  Missing per-checkpoint residuals => residual criterion fails
        (needs_data), even if initial/final alone show a big drop.
      * CX/CN/Cm/Cl: (max - min)/abs(mean)*100 within the valid window must be STRICTLY < 0.5
        (exactly 0.5 fails; numeric guard treats >= 0.5 - 1e-9 percentage point as boundary fail;
        a zero/ill-conditioned mean fails).  No sustained upward trend
        (same consecutive-increase rule) in CX/CN/Cm/Cl/Cn.  Fewer than 4 valid checkpoints or
        inadequate spacing/span fails.
      * Cn: max(Cn)-min(Cn) <= 5e-4 over the valid window AND no sustained upward trend.
      * Mass imbalance: finite pct in [0, 1.0] (<=1%); missing/non-finite/negative fails.
      * y+: distribution_status == 'measured'; max must be real numeric (not bool), finite and
        STRICTLY > 0, and <= 0.5.  If `min` is present it must be real finite >= 0 and <= max;
        otherwise fail.  Aggregate-only dictionaries (area_weighted_avg/facet_max without
        distribution_status/max) fail with missing distribution.  Negative/NaN/Inf max fails.
    Overall converged=True and label 'converged_all_preregistered_criteria_passed' ONLY if every
    criterion above passes.  Otherwise converged=False, label 'bounded_unconverged'.  Paper
    reference values are never inputs.  Never raises on incomplete/malformed data.
    """
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "converged": False,
        "label": "bounded_unconverged",
        "criteria": {},
        "missing": [],
        "notes": [
            "Paper reference values are not used here; convergence is judged only from run history and diagnostics.",
            "Strict fail-closed policy: any invalid/missing input fails the affected criterion(s); converged=True only if all pre-registered criteria pass.",
        ],
    }
    required_res = list(CONVERGENCE_CRITERIA["residuals"]["required_keys"])
    coef_symbols = ("CX", "CN", "Cm", "Cl", "Cn")

    # ------------------------------------------------------------------
    # History validity + last-100-iteration window (fail-closed on EVERY entry)
    # ------------------------------------------------------------------
    window_detail: dict[str, Any] = {
        "passed": False,
        "history_valid": False,
        "window_valid": False,
        "window": "last 100 iterations: (last_iter-100, last_iter]",
        "point_count": 0,
        "missing": [],
        "invalid_entries": [],
    }
    bad: list[str] = window_detail["invalid_entries"]
    pts: list[dict[str, Any]] = []
    raw_entries: list[Any] | None
    if not isinstance(history, Sequence) or isinstance(history, (str, bytes)):
        bad.append(f"history is not a sequence of checkpoint objects (type={type(history).__name__})")
        raw_entries = None
    else:
        raw_entries = list(history)
        if not raw_entries:
            bad.append("history is empty")
    if raw_entries is not None:
        for idx, p in enumerate(raw_entries):
            if not isinstance(p, Mapping):
                bad.append(f"history[{idx}] is not a mapping/object (type={type(p).__name__})")
                continue
            try:
                it = _finite_float(p.get("iteration"), f"history[{idx}].iteration")
                if it < 0:
                    raise ValueError("iteration must be >= 0")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"history[{idx}].iteration invalid: {exc}")
                continue
            row: dict[str, Any] = {"iteration": it}
            row_ok = True
            for sym in coef_symbols:
                if sym not in p:
                    bad.append(f"history[{idx}] missing required field {sym!r}")
                    row_ok = False
                    continue
                try:
                    row[sym] = _finite_float(p.get(sym), f"history[{idx}].{sym}")
                except Exception as exc:  # noqa: BLE001
                    bad.append(f"history[{idx}].{sym} invalid: {exc}")
                    row_ok = False
            if row_ok:
                row["residuals"] = p.get("residuals")
                pts.append(row)
    if raw_entries is not None and not bad:
        iters = [p["iteration"] for p in pts]
        if len(set(iters)) != len(iters):
            bad.append("duplicate iteration checkpoints present; refusing ambiguous window/trend")
        else:
            pts.sort(key=lambda p: p["iteration"])
            window_detail["history_valid"] = True
    win: list[dict[str, Any]] = []
    if window_detail["history_valid"]:
        last_it = pts[-1]["iteration"]
        win = [p for p in pts if (last_it - 100.0) < p["iteration"] <= last_it]
        window_detail["last_iteration"] = last_it
        window_detail["first_window_iteration"] = win[0]["iteration"] if win else None
        window_detail["last_window_iteration"] = win[-1]["iteration"] if win else None
        window_detail["point_count"] = len(win)
        if len(win) < 4:
            window_detail["missing"].append(f"at least 4 valid checkpoints in last 100 iterations (got {len(win)})")
        if len(win) >= 2:
            witers = [p["iteration"] for p in win]
            gaps = [witers[i + 1] - witers[i] for i in range(len(witers) - 1)]
            window_detail["max_gap_iterations"] = max(gaps)
            window_detail["span_iterations"] = witers[-1] - witers[0]
            if max(gaps) > 25.0 + 1e-9:
                window_detail["missing"].append(f"adjacent checkpoint spacing <=25 iterations (max gap {max(gaps)})")
            if window_detail["span_iterations"] < 75.0 - 1e-9:
                window_detail["missing"].append(f"window checkpoint span >=75 iterations (got {window_detail['span_iterations']})")
        window_detail["window_valid"] = not window_detail["missing"]
    window_ok = bool(window_detail["history_valid"] and window_detail["window_valid"])
    if not window_detail["history_valid"]:
        window_detail["missing"].append("history validity: " + "; ".join(bad[:8]) + (f" (+{len(bad) - 8} more)" if len(bad) > 8 else ""))
    window_detail["passed"] = False
    out["criteria"]["force_moment_stability"] = window_detail

    # ------------------------------------------------------------------
    # Force / moment stability (strict <0.5%) + sustained-upward trend
    # ------------------------------------------------------------------
    stab = window_detail
    stab["relative_excursion_pct"] = {}
    stab["end_to_end_pct"] = {}
    stab["sustained_upward"] = {}
    stab["missing_symbols"] = []
    if window_ok:
        zero_mean_symbols: list[str] = []
        for sym in ("CX", "CN", "Cm", "Cl"):
            vals = [p[sym] for p in win]
            mean = sum(vals) / len(vals)
            if abs(mean) > 1e-15:
                rng_pct: float | None = (max(vals) - min(vals)) / abs(mean) * 100.0
            else:
                rng_pct = None
                zero_mean_symbols.append(sym)
            e2e_pct: float | None = (
                abs(vals[-1] - vals[0]) / abs(vals[0]) * 100.0 if abs(vals[0]) > 1e-15 else None
            )
            stab["relative_excursion_pct"][sym] = rng_pct
            stab["end_to_end_pct"][sym] = e2e_pct
            stab["sustained_upward"][sym] = _has_sustained_upward(vals)
        # Strictly <0.5%; numeric guard treats values within 1e-9 percentage point of the
        # mathematical boundary (including rounding of exactly 0.5%) as boundary -> fail.
        rel_limit = 0.5
        rel_eps = 1.0e-9
        rel_ok = bool(
            not zero_mean_symbols
            and all(v is not None and math.isfinite(v) and v < rel_limit - rel_eps for v in stab["relative_excursion_pct"].values())
        )
        trend_ok = not any(stab["sustained_upward"].values())
        stab["relative_excursion_strictly_lt_0p5"] = rel_ok
        stab["zero_mean_symbols"] = zero_mean_symbols
        stab["boundary_guard"] = {"limit_pct": rel_limit, "eps_pct": rel_eps, "rule": "value >= 0.5 - 1e-9 fails"}
        stab["trend_ok"] = trend_ok
        stab["passed"] = bool(rel_ok and trend_ok)
        if not rel_ok:
            out["missing"].append("CX/CN/Cm/Cl relative excursion strictly <0.5% (0.5% boundary/zero-mean fails)")
        if not trend_ok:
            out["missing"].append("sustained upward coefficient trend in: " + ",".join(k for k, v in stab["sustained_upward"].items() if v))
    else:
        stab["passed"] = False
        out["missing"].extend(window_detail["missing"] or ["valid last-100-iteration checkpoint window"])

    # ------------------------------------------------------------------
    # Magnus moment Cn stability: abs range <=5e-4 + no sustained upward trend
    # ------------------------------------------------------------------
    cn_detail: dict[str, Any] = {"passed": False, "missing": [], "max_abs_range": None, "threshold": 5.0e-4, "sustained_upward": None}
    if window_ok:
        cnvals = [p["Cn"] for p in win]
        rng = max(cnvals) - min(cnvals)
        sustained_cn = _has_sustained_upward(cnvals)
        cn_detail["max_abs_range"] = rng
        cn_detail["sustained_upward"] = sustained_cn
        cn_detail["passed"] = bool(rng <= 5.0e-4 and not sustained_cn)
        if rng > 5.0e-4:
            out["missing"].append("Cn abs range <=5e-4")
        if sustained_cn:
            out["missing"].append("sustained upward Cn trend")
    else:
        cn_detail["missing"] = ["valid last-100-iteration window"]
    out["criteria"]["cn_stability"] = cn_detail

    # ------------------------------------------------------------------
    # Residual drop >=3 orders + per-checkpoint last-window trend
    # ------------------------------------------------------------------
    res_detail: dict[str, Any] = {
        "passed": False, "drop_ok": False, "trend_ok": False, "ratios": {}, "threshold_ratio": 1.0e-3,
        "missing": [], "trend_missing": [], "sustained_upward_keys": [], "trend_series": {},
    }
    if not isinstance(residuals_initial, Mapping) or not isinstance(residuals_final, Mapping):
        res_detail["missing"].append("residuals_initial/residuals_final")
    else:
        for k in required_res:
            try:
                r0 = _finite_float(residuals_initial.get(k), f"residuals_initial.{k}", positive=True)
                r1 = _finite_float(residuals_final.get(k), f"residuals_final.{k}")
            except Exception:  # noqa: BLE001
                res_detail["missing"].append(k)
                continue
            if r1 < 0:
                res_detail["missing"].append(k)
                continue
            res_detail["ratios"][k] = r1 / r0
        res_detail["drop_ok"] = bool((not res_detail["missing"]) and all(v <= 1.0e-3 for v in res_detail["ratios"].values()))
    if not res_detail["drop_ok"]:
        out["missing"].extend(res_detail["missing"] or ["residual_drop>=3_orders"])
    trend_missing: list[str] = []
    sustained_keys: list[str] = []
    series: dict[str, list[float]] = {}
    if not window_ok:
        trend_missing.append("valid last-100-iteration window for residual trend")
    else:
        for k in required_res:
            vals: list[float] | None = []
            for p in win:
                rm = p.get("residuals")
                if not isinstance(rm, Mapping) or k not in rm:
                    trend_missing.append(f"{k}@iter{p['iteration']}")
                    vals = None
                    break
                try:
                    v = _finite_float(rm.get(k), f"residuals.{k}")
                    if v < 0:
                        raise ValueError("negative residual")
                    vals.append(v)
                except Exception as exc:  # noqa: BLE001
                    trend_missing.append(f"{k}@iter{p['iteration']} invalid: {exc}")
                    vals = None
                    break
            if vals is not None:
                series[k] = vals
                if _has_sustained_upward(vals):
                    sustained_keys.append(k)
    res_detail["trend_series"] = series
    res_detail["sustained_upward_keys"] = sustained_keys
    res_detail["trend_missing"] = trend_missing
    res_detail["trend_ok"] = bool((not trend_missing) and (not sustained_keys) and len(series) == len(required_res))
    res_detail["passed"] = bool(res_detail["drop_ok"] and res_detail["trend_ok"])
    if not res_detail["trend_ok"]:
        if trend_missing:
            out["missing"].append(
                "last-window per-checkpoint residuals for trend missing/invalid: " + ", ".join(trend_missing[:6])
                + (f" (+{len(trend_missing) - 6} more)" if len(trend_missing) > 6 else "")
            )
        if sustained_keys:
            out["missing"].append("sustained upward residual trend in: " + ",".join(sustained_keys))
    out["criteria"]["residuals"] = res_detail

    # ------------------------------------------------------------------
    # Mass imbalance <=1% (non-negative finite pct)
    # ------------------------------------------------------------------
    mass_detail: dict[str, Any] = {"passed": False, "threshold_pct": 1.0}
    try:
        pct = _finite_float(mass_imbalance_pct, "mass_imbalance_pct")
        if pct < 0:
            raise ValueError("mass_imbalance_pct must be >= 0")
        mass_detail["value_pct"] = pct
        mass_detail["passed"] = bool(0.0 <= pct <= 1.0)
    except Exception as exc:  # noqa: BLE001
        mass_detail["missing"] = ["mass_imbalance_pct"]
        mass_detail["reason"] = str(exc)
        out["missing"].append("mass_imbalance_pct")
    out["criteria"]["mass_imbalance"] = mass_detail
    if not mass_detail["passed"] and "missing" not in mass_detail:
        out["missing"].append("mass imbalance <=1%")

    # ------------------------------------------------------------------
    # y+ distribution: measured, finite numeric max STRICTLY > 0 and <=0.5; optional min sanity
    # ------------------------------------------------------------------
    yp_detail: dict[str, Any] = {"passed": False, "threshold_max": 0.5, "requires_distribution": True, "errors": []}
    if not isinstance(y_plus, Mapping):
        yp_detail["missing"] = ["y_plus"]
        out["missing"].append("y_plus")
    else:
        dist_status = y_plus.get("distribution_status")
        ymax = y_plus.get("max")
        ymin = y_plus.get("min")
        yp_detail["distribution_status"] = dist_status
        ymax_f: float | None = None
        ymin_f: float | None = None
        if dist_status != "measured":
            yp_detail["missing"] = ["y_plus distribution (status == 'measured')"]
            out["missing"].append("y_plus distribution")
        if "max" not in y_plus:
            yp_detail["errors"].append("y_plus.max missing")
        else:
            try:
                ymax_f = _finite_float(ymax, "y_plus.max")
                if ymax_f <= 0.0:
                    yp_detail["errors"].append(f"y_plus.max must be > 0; got {ymax_f!r}")
            except Exception as exc:  # noqa: BLE001
                yp_detail["errors"].append(f"y_plus.max invalid: {exc}")
        if "min" in y_plus:
            try:
                ymin_f = _finite_float(ymin, "y_plus.min")
                if ymin_f < 0.0:
                    yp_detail["errors"].append(f"y_plus.min must be >= 0; got {ymin_f!r}")
            except Exception as exc:  # noqa: BLE001
                yp_detail["errors"].append(f"y_plus.min invalid: {exc}")
        yp_detail["max"] = ymax_f
        yp_detail["min"] = ymin_f
        if ymin_f is not None and ymax_f is not None and ymin_f > ymax_f:
            yp_detail["errors"].append(f"y_plus.min {ymin_f!r} > y_plus.max {ymax_f!r} (contradictory distribution)")
        if dist_status == "measured":
            if yp_detail["errors"]:
                yp_detail["missing"] = ["valid finite positive y_plus.max (and consistent min if present)"]
                out["missing"].extend(yp_detail["errors"])
            elif ymax_f is not None and ymax_f <= 0.5:
                yp_detail["passed"] = True
            elif ymax_f is not None:
                out["missing"].append("y+ facet max <=0.5")
        # aggregate-only dict: dist_status != measured already missing; even if someone sets
        # distribution_status='measured' without max, the missing/errors above prevent passing.
    out["criteria"]["y_plus"] = yp_detail

    all_pass = all(isinstance(c, Mapping) and c.get("passed") is True for c in out["criteria"].values())
    out["converged"] = bool(all_pass)
    out["label"] = "converged_all_preregistered_criteria_passed" if all_pass else "bounded_unconverged"
    out["allowed_claim"] = (
        "满足预注册收敛判据的 alpha=2 对照结果（仍非验证级/仍仅相邻 CFD 参考）"
        if all_pass else "有界未收敛的 alpha=2 对照结果（仅工程参考，不称收敛/验证级/基准）"
    )
    out["missing"] = sorted(set(str(x) for x in out["missing"]))
    out["paper_reference_used_in_gate"] = False
    return out


# ---------------------------------------------------------------------------
# 7. Dry-run plan builder (no side effects)
# ---------------------------------------------------------------------------
def candidate_axis_mapping(index: int = 0) -> dict[str, Any]:
    """Return a deep copy of a candidate mapping, always confirmed=False."""
    m = copy.deepcopy(CANDIDATE_AXIS_MAPPINGS[index])
    m["confirmed"] = False
    return m


def build_dry_run_plan(route: str = "A") -> dict[str, Any]:
    """Return JSON-serializable dry-run plan for Path A (default) or conditional Path B.

    NEVER executes anything.  Every heavy stage is 'awaiting_approval_not_implemented';
    only offline pure helpers/tests are 'offline_ready'.
    """
    route_u = str(route).upper()
    if route_u not in ("A", "B"):
        raise ValueError("route must be 'A' or 'B'")
    plan: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "module_version": MODULE_VERSION,
        "stage": "arl4929_offline_dry_run",
        "dry_run": True,
        "execute_supported": False,
        "heavy_processes_started": 0,
        "production_scripts_modified": False,
        "new_grid_generated": False,
        "route": route_u,
        "route_recommendation": "A (reuse existing accepted medium mesh stairstep2; no new mesh); B conditional only",
        "target_case": copy.deepcopy(TARGET_CASE),
        "paper_reference": copy.deepcopy(PAPER_REFERENCE),
        "paper_reference_flags": copy.deepcopy(PAPER_REFERENCE_FLAGS),
        "candidate_axis_mappings_unconfirmed": copy.deepcopy(CANDIDATE_AXIS_MAPPINGS),
        "paper_axis_mapping_status": "unconfirmed -> paper-symbol conversion returns needs_data unless explicit confirmed mapping supplied",
        "budgets": copy.deepcopy(BUDGETS),
        "resource_guards": copy.deepcopy(RESOURCE_GUARDS),
        "convergence_criteria": copy.deepcopy(CONVERGENCE_CRITERIA),
        "existing_entry_snapshot": copy.deepcopy(EXISTING_ENTRY_SNAPSHOT),
        "existing_entry_verdict": copy.deepcopy(EXISTING_ENTRY_VERDICT),
        "existing_a3_not_applicable": copy.deepcopy(EXISTING_A3_NOT_APPLICABLE),
        "needs_user_confirmation": [
            {"id": "Q1", "item": "Accept ARL-TR-4929 as adjacent CFD reference only (geometry/Re not pointwise confirmed; not experiment/validation-level)? Resolve 8.5 d ogive provenance separately.", "recommended": "accept adjacent-reference label; do not claim validation-level"},
            {"id": "Q2", "item": "Confirm trial case SB / Ma=0.60 / alpha=+2.0 deg / p*d/(2V)=0.315 / T=288.15 K / p=101325 Pa (paper row at 288 K/101.325 kPa; our existing config 288.15 K).", "recommended": "yes (YAML optional case A2)"},
            {"id": "Q3", "item": "Choose Path A (reuse existing medium mesh, recommended) or Path B (new Y+ BL mesh).", "recommended": "Path A first; no mesh session"},
            {"id": "Q4", "item": "Only if Path B: confirm Y+ inputs U=204.1754 m/s, L=7.0 m, rho=1.225012 kg/m3, mu=1.7894e-5 Pa.s, target y+=0.5, default Schlichting, g=1.15, 30 layers, cell_centroid, FirstHeight=0.002336076 mm, and accept risk measured y+ may exceed 0.5.", "recommended": "not needed for Path A; if B, user must confirm; existing 1 um/30/1.15 already measured y+ 0.405/0.450"},
            {"id": "Q5", "item": "Confirm turbulence model scope: SA only (existing managed entry readback); k-epsilon-R/SST are unsupported by current entry and require separate offline implementation/test approval.", "recommended": "SA only; disclose model mismatch vs paper"},
            {"id": "Q6", "item": "Approve offline implementation + tests of scratch-local alpha=+2 wrapper, moment extraction at x_ref=4.036 m, axis/sign mapping, and optional BL injection. No production script edits.", "recommended": "approve offline implementation only; no Fluent launch"},
            {"id": "Q7", "item": "Approve bounded heavy budget and resource handling: Path A solver max 1 session (<=600 iter, <=1800 s, no auto retry) + read-only postprocess <=300 s; Path B adds 1 mesh session <=900 s; live C: gate and user confirmation required (planning-time C: 5.0323 GiB only ~0.032 GiB above 5.0 GiB).", "recommended": "approve offline first; heavy runs remain blocked until explicit approval and live resource gate pass"},
            {"id": "Q8", "item": "Confirm x_ref=4.036 d=4.036 m from nose and the exact alpha sign / wind-body axis / paper CN/CY/Cm/Cn sign mapping after offline verification.", "recommended": "freeze/test offline; CANDIDATE_AXIS_MAPPINGS are unconfirmed"},
        ],
        "not_implemented_in_this_round": [
            "scratch-local derived Fluent solver wrapper for alpha=+2 deg (not created/executed; production run_ansr_a3_solver.py untouched)",
            "scratch-local derived meshing wrapper for new BL parameters (Path B only; not created/executed)",
            "read-only full-wall y+ distribution extractor and alpha=2 moment-history extractor (only pure postprocessing functions here)",
            "any Fluent/FTM/MPI/heavy run or mesh/solver/postprocess execution",
        ],
        "offline_ready_now": [
            "PAPER_REFERENCE constants with flags and page citations",
            "pure vector/force/moment/coefficient conversion + synthetic self-tests",
            "evaluate_convergence pre-registered gate (missing data -> not converged)",
            "this dry-run plan and static existing-entry gap assessment",
        ],
    }
    if route_u == "A":
        plan["stages"] = [
            {"id": "O0", "name": "offline reference/conversion/gate selftests", "heavy": False, "status": "offline_ready"},
            {"id": "S1", "name": "bounded alpha=+2 SA solver on existing medium stairstep2 mesh", "heavy": True, "max_sessions": 1, "hard_wall_timeout_s": 1800, "status": "awaiting_user_approval_not_implemented_requires_scratch_local_wrapper"},
            {"id": "P1", "name": "read-only postprocess (moments at x_ref=4.036 m, y+ distribution, mass flow)", "heavy": True, "max_sessions": 1, "hard_wall_timeout_s": 300, "status": "awaiting_user_approval_not_implemented_requires_readonly_extractor"},
            {"id": "R1", "name": "offline comparison table + convergence evaluation", "heavy": False, "status": "offline_ready"},
        ]
        plan["mesh_stage"] = None
        plan["reuse_mesh"] = {
            "basename": "ansr_A_volume_stairstep2.msh.h5",
            "sha256": "95B70A1B1814449BDF1AC42BB93D8974FC8845529EA417766F8109927B3A518B",
            "validation": "volume_validation_stairstep2.json",
            "cells_total": 514226, "fluid_cells": 511589, "solid_cells": 2637,
            "bl": "uniform 30 layers / Rate 1.15 / FirstHeight 0.001 mm; measured y+ avg 0.405106, facet max 0.449743 (single point, alpha=0 aggregate only)",
            "note": "Reuse only after live validation/hash checks; does not fix alpha=0 or unconverged status by itself.",
        }
    else:
        plan["stages"] = [
            {"id": "O0", "name": "offline reference/conversion/gate selftests", "heavy": False, "status": "offline_ready"},
            {"id": "M1", "name": "bounded FTM new-BL mesh session (conditional Path B)", "heavy": True, "max_sessions": 1, "hard_wall_timeout_s": 900, "status": "awaiting_user_approval_not_implemented_requires_scratch_local_meshing_wrapper"},
            {"id": "S1", "name": "bounded alpha=+2 SA solver on new mesh after mesh gate", "heavy": True, "max_sessions": 1, "hard_wall_timeout_s": 1800, "status": "awaiting_user_approval_not_implemented_requires_scratch_local_wrapper"},
            {"id": "P1", "name": "read-only postprocess", "heavy": True, "max_sessions": 1, "hard_wall_timeout_s": 300, "status": "awaiting_user_approval_not_implemented_requires_readonly_extractor"},
            {"id": "R1", "name": "offline comparison table + convergence evaluation", "heavy": False, "status": "offline_ready"},
        ]
        plan["mesh_stage"] = copy.deepcopy(BUDGETS["mesh_path_B_only"])
        plan["reuse_mesh"] = None
    plan["output_comparison_template"] = [
        {"quantity": "CX", "paper": 0.2866, "ours": "NOT_RUN", "definition": "total body-axial force coefficient; mapping/axis to confirm"},
        {"quantity": "CY", "paper": -0.0114, "ours": "NOT_RUN", "definition": "side-force coefficient; axis/sign mapping unconfirmed"},
        {"quantity": "CN", "paper": 0.0837, "ours": "NOT_RUN", "definition": "normal-force coefficient; axis/sign mapping unconfirmed"},
        {"quantity": "Cl", "paper": -0.0179, "ours": "NOT_RUN", "definition": "roll moment about x; raw Fluent Mx vs paper sign mapping to confirm"},
        {"quantity": "Cm", "paper": 0.1772, "ours": "NOT_RUN", "definition": "pitching moment about x_ref=4.036 m; axis/sign mapping unconfirmed"},
        {"quantity": "Cn", "paper": -0.0043, "ours": "NOT_RUN", "definition": "Magnus/side moment about x_ref=4.036 m; axis/sign mapping unconfirmed"},
        {"quantity": "xcp_cal", "paper": 1.9183, "ours": "NOT_RUN", "definition": "xcp=x_ref-Cm/CN, single-point estimate"},
        {"quantity": "CN_alpha", "paper": 2.3975, "ours": "NOT_RUN/single-point secant only", "definition": "paper derivative; ours only secant approximation"},
        {"quantity": "Cm_alpha", "paper": 5.0772, "ours": "NOT_RUN/single-point secant only", "definition": "paper derivative; ours only secant approximation"},
        {"quantity": "Clp", "paper": -0.0570, "ours": "NOT_RUN/single-point secant only", "definition": "paper derivative; ours only secant approximation"},
        {"quantity": "CYp_alpha", "paper": -1.0337, "ours": "NOT_RUN/single-point secant only", "definition": "paper derivative; ours only secant approximation"},
        {"quantity": "Cnp_alpha", "paper": -0.3926, "ours": "NOT_RUN/single-point secant only", "definition": "paper derivative; ours only secant approximation"},
        {"quantity": "Cmq_plus_Cm_alphadot", "paper": -30.06, "ours": "NOT_RUN", "definition": "requires lunar coning/rotating reference frame; not derivable from single static alpha=2 run"},
        {"quantity": "residuals/mass_imbalance/y_plus_distribution", "paper": "not tabulated", "ours": "NOT_RUN", "definition": "pre-registered convergence gate; see CONVERGENCE_CRITERIA"},
    ]
    return plan


# ---------------------------------------------------------------------------
# 8. Built-in lightweight self-test (also exercised by tests/test_arl4929_validation.py)
# ---------------------------------------------------------------------------
def run_self_tests() -> dict[str, Any]:
    """Deterministic synthetic arithmetic self-tests; no file/network/heavy I/O."""
    a = math.radians(2.0)
    c, s = math.cos(a), math.sin(a)
    # 1) directions / orthonormal axes
    d = freestream_direction(2.0)
    assert abs(d[0] - c) < 1e-15 and abs(d[1] - s) < 1e-15 and d[2] == 0.0
    assert max(abs(x - y) for x, y in zip(freestream_direction(0.0), [1.0, 0.0, 0.0])) < 1e-15
    ax = wind_axes(2.0)
    Dv, Nv, Lv = ax["flow_direction"], ax["normal_direction"], ax["lateral_direction"]
    assert abs(_dot(Dv, Dv) - 1) < 1e-15 and abs(_dot(Nv, Nv) - 1) < 1e-15
    assert abs(_dot(Dv, Nv)) < 1e-15 and abs(_dot(Dv, Lv)) < 1e-15
    cr = _cross(Dv, Nv)
    assert max(abs(cr[i] - Lv[i]) for i in range(3)) < 1e-15
    # 2) synthetic force conversion, independently computed expected values
    F = [1000.0, 100.0, 50.0]
    conv = coefficients_from_total_force(F, 2000.0, 2.0)
    exp_CD = (1000.0 * c + 100.0 * s) / 2000.0
    exp_CNw = (-1000.0 * s + 100.0 * c) / 2000.0
    assert abs(conv["wind_axis_coefficients"]["wind_CD"] - exp_CD) < 1e-15
    assert abs(conv["wind_axis_coefficients"]["wind_CN"] - exp_CNw) < 1e-15
    assert abs(conv["wind_axis_coefficients"]["wind_CY"] - 0.025) < 1e-15
    assert abs(conv["body_coefficients"]["body_Cx"] - 0.5) < 1e-15
    # 3) synthetic moment shift: F=(1000,100,50), M_old=(10,20,30), r_old=0, r_new=(4.036,0,0)
    sh = shift_moment([10.0, 20.0, 30.0], F, [0.0, 0.0, 0.0], [4.036, 0.0, 0.0])
    exp = [10.0, 20.0 + 4.036 * 50.0, 30.0 - 4.036 * 100.0]
    assert max(abs(sh["moment_new_Nm"][i] - exp[i]) for i in range(3)) < 1e-12
    back = shift_moment(sh["moment_new_Nm"], F, [4.036, 0.0, 0.0], [0.0, 0.0, 0.0])
    assert max(abs(back["moment_new_Nm"][i] - [10.0, 20.0, 30.0][i]) for i in range(3)) < 1e-12
    # pure force at r_new -> zero moment about r_new
    rF = [4.036, 0.0, 0.0]
    M_old_pf = _cross([rF[i] - 0.0 for i in range(3)], F)
    sh_pf = shift_moment(M_old_pf, F, [0.0, 0.0, 0.0], rF)
    assert max(abs(v) for v in sh_pf["moment_new_Nm"]) < 1e-9
    # 4) paper self-consistency identities
    pc = PAPER_REFERENCE["static_coefficients"]; pd = PAPER_REFERENCE["derivative_coefficients_optional"]
    assert abs(pc["CN"] - pd["CN_alpha"] * a) < 2e-4
    assert abs(pc["Cm"] - pd["Cm_alpha"] * a) < 3e-4
    assert abs(pc["Cl"] - pd["Clp"] * SPIN_PD_OVER_2V) < 1e-4
    assert abs(pc["Cn"] - pd["Cnp_alpha"] * SPIN_PD_OVER_2V * a) < 3e-5
    assert abs(pc["xcp_cal"] - (X_REF_CAL - pd["Cm_alpha"] / pd["CN_alpha"])) < 2e-4
    # 5) fail-closed: no mapping => needs_data; candidate unconfirmed => needs_data
    res = convert_total_force_moment_to_paper(F, sh_pf["moment_new_Nm"], [4.036, 0.0, 0.0])
    assert res["status"] == "needs_data" and "paper_axis_mapping" in res["missing"]
    cmap = candidate_axis_mapping(0)
    res2 = convert_total_force_moment_to_paper(F, sh_pf["moment_new_Nm"], [4.036, 0.0, 0.0], axis_mapping=cmap)
    assert res2["status"] == "needs_data" and any("confirmed" in m for m in res2["missing"])
    # explicitly confirmed synthetic mapping
    cm = copy.deepcopy(cmap); cm["confirmed"] = True
    res3 = convert_total_force_moment_to_paper(F, sh_pf["moment_new_Nm"], [4.036, 0.0, 0.0], axis_mapping=cm)
    assert res3["status"] == "computed_under_supplied_mapping"
    # missing moment section => needs_data
    ex = extract_a3_raw_sections({"status": "measured", "used_zone_key": WALL_ZONE, "total_force_N": F}, None)
    assert ex["status"] == "needs_data" and "moment_section" in ex["missing"]
    # 6) convergence evaluator: all pass synthetic vs failure/missing
    hist = []
    for it in (100, 200, 475, 500, 525, 550, 575, 600):
        entry = {"iteration": it, "CX": 0.2866, "CN": 0.0837, "Cm": 0.1772, "Cl": -0.0179, "Cn": -0.0043}
        if it >= 525:  # per-checkpoint last-window residual trend data (strict requirement)
            entry["residuals"] = {k: 1.0e-4 for k in CONVERGENCE_CRITERIA["residuals"]["required_keys"]}
        hist.append(entry)
    init = {k: 1.0 for k in CONVERGENCE_CRITERIA["residuals"]["required_keys"]}
    fin = {k: 1.0e-4 for k in init}
    yp = {"distribution_status": "measured", "max": 0.45}
    ok = evaluate_convergence(hist, residuals_initial=init, residuals_final=fin, mass_imbalance_pct=0.5, y_plus=yp)
    assert ok["converged"] is True and ok["paper_reference_used_in_gate"] is False
    bad = evaluate_convergence(hist, residuals_initial=init, residuals_final={k: 1.0e-2 for k in init}, mass_imbalance_pct=0.5, y_plus=yp)
    assert bad["converged"] is False and bad["label"] == "bounded_unconverged"
    agg_only = evaluate_convergence(hist, residuals_initial=init, residuals_final=fin, mass_imbalance_pct=0.5,
                                    y_plus={"area_weighted_avg": 0.405, "facet_max": 0.450})
    assert agg_only["converged"] is False and "y_plus distribution" in agg_only["missing"]
    neg_yp = evaluate_convergence(hist, residuals_initial=init, residuals_final=fin, mass_imbalance_pct=0.5,
                                  y_plus={"distribution_status": "measured", "max": -0.1})
    assert neg_yp["converged"] is False and neg_yp["criteria"]["y_plus"]["passed"] is False
    bad_hist = evaluate_convergence(list(hist) + ["garbage"], residuals_initial=init, residuals_final=fin, mass_imbalance_pct=0.5, y_plus=yp)
    assert bad_hist["converged"] is False and bad_hist["criteria"]["force_moment_stability"]["passed"] is False
    # 7) dry-run plan flags + deep-copy isolation
    pa = build_dry_run_plan("A"); pb = build_dry_run_plan("B")
    assert pa["dry_run"] is True and pa["execute_supported"] is False and pa["mesh_stage"] is None and pb["mesh_stage"]["max_sessions"] == 1
    assert pa["existing_entry_verdict"]["can_achieve_alpha2_SA_600_by_parameters_only"] is False
    mach_before = TARGET_CASE["mach"]
    ref_cx_before = PAPER_REFERENCE["static_coefficients"]["CX"]
    pa["target_case"]["mach"] = 99
    pa["paper_reference"]["static_coefficients"]["CX"] = 99
    pa["paper_reference_flags"]["is_validation_level"] = True
    pa["budgets"]["mesh_path_B_only"]["max_sessions"] = 99
    pa["candidate_axis_mappings_unconfirmed"][0]["confirmed"] = True
    pb2 = build_dry_run_plan("A")
    assert TARGET_CASE["mach"] == mach_before and PAPER_REFERENCE["static_coefficients"]["CX"] == ref_cx_before
    assert pb2["target_case"]["mach"] == mach_before and pb2["paper_reference"]["static_coefficients"]["CX"] == ref_cx_before
    assert pb2["paper_reference_flags"]["is_validation_level"] is False
    assert pb2["budgets"]["mesh_path_B_only"]["max_sessions"] == 1 and pb2["candidate_axis_mappings_unconfirmed"][0]["confirmed"] is False
    return {"status": "ok", "checks_passed": 7, "heavy_processes_started": 0, "module_version": MODULE_VERSION}


__all__ = [
    "SCHEMA_VERSION", "MODULE_VERSION", "D_M", "V_MS", "RHO_KG_M3", "T_K", "P_PA", "MACH", "ALPHA_DEG", "ALPHA_RAD",
    "SPIN_PD_OVER_2V", "WALL_TEMPERATURE_K", "WALL_ZONE", "SPIN_AXIS_ORIGIN_M", "SPIN_AXIS_DIRECTION",
    "AREA_M2", "Q_INF_PA", "QA_N", "MOMENT_LENGTH_M", "X_REF_CAL", "X_REF_M", "MOMENT_REFERENCE_POINT_M",
    "EVIDENCE_PDF", "TARGET_CASE", "PAPER_REFERENCE", "PAPER_REFERENCE_FLAGS", "CANDIDATE_AXIS_MAPPINGS",
    "ALLOWED_MAPPING_QUANTITIES", "EXISTING_A3_NOT_APPLICABLE", "EXISTING_ENTRY_SNAPSHOT", "EXISTING_ENTRY_VERDICT",
    "BUDGETS", "RESOURCE_GUARDS", "CONVERGENCE_CRITERIA", "freestream_direction", "wind_axes",
    "coefficients_from_total_force", "shift_moment", "moment_coefficients", "xcp_from_coefficients",
    "secant_derivatives", "extract_a3_raw_sections", "extract_a3_raw_from_document", "convert_total_force_moment_to_paper",
    "convert_a3_raw_section_to_paper", "evaluate_convergence", "candidate_axis_mapping", "build_dry_run_plan",
    "run_self_tests",
]
