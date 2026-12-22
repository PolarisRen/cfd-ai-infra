"""Offline flat-plate boundary-layer Y+ calculator (pure stdlib, no side effects).

中文说明
========
本模块只做一件事：按公开可核实的平板边界层摩阻关联式，把来流速度 U、特征长度 L、
密度 rho、动力黏度 mu（或互斥的运动黏度 nu）、目标 y+ 换算成近壁距离，供网格设计
初估使用。它不调用求解器/网络、不写文件、不修改入参，导入时无业务副作用。

核心公式链（SI 单位）::

    nu   = mu / rho
    Re   = rho * U * L / mu = U * L / nu
    Cf   = correlation(Re)                  # 默认 schlichting_local
    tau_w = 0.5 * Cf * rho * U^2
    u_tau = sqrt(tau_w / rho) = U * sqrt(Cf / 2)
    wall_distance_m = y+ * nu / u_tau = y+ * mu / (rho * u_tau)
    first_cell_height_m = height_factor * wall_distance_m

默认关联式 ``schlichting_local``（CFD Online 工具最终有效式 / CFD-Wiki 明示式，
页面/文献归为 Schlichting 经验局部式；9版教材页式未核）::

    Cf = (2*log10(Re) - 0.65)^(-2.3)

其它已核实/经典关联式只能通过 ``correlation=...`` 显式选择，并在结果中回显公式、
来源、适用范围与警告：

* ``white_0026``（别名 ``cadence_white_026``）
                             Cadence 页面实现式: Cf = 0.026 * Re^(-1/7)
                             （页面二手归给 White 5th ed. p.467；原书页/式未独立核实）
* ``schlichting_gersten_0058`` (别名 ``simscale_0058``)
                             SimScale 页面实现式: Cf = 0.058 * Re^(-0.2)
                             （0.058 为页面 JS 常数，未在可核教材原文核实恰好同值）
* ``schultz_grunov_0370``   CFD-Wiki 表: Cf = 0.370 * (log10(Re))^(-2.584)
* ``laminar_blasius``       层流局部式（仅显式选择）: Cf = 0.664 * Re^(-1/2)

长度口径（严格区分，不混为同一个字段）：
* ``target_location="wall_distance"``（默认）: ``height_factor=1.0``，表示从壁面到
  目标 y+ 位置的单倍物理壁面距离；
* ``target_location="cell_centroid"``（别名/``convention="cell_center_first_layer"``）:
  ``height_factor=2.0``，假设目标 y+ 位于第一层单元中心、中心距壁面约为首层高度的
  一半，故``first_cell_height_m = 2 * wall_distance_m``；这是近似首层厚度（对应
  SimScale 页面展示口径），不是对任意网格节点定义的保证。
``wall_distance_m`` 始终是单倍壁面距离；``first_cell_height_m`` 始终带
``height_factor`` 和约定说明。

流态守卫（工程假设，不是普适定律）：
* ``Re < 5e5``: 判为层流区；默认/湍流关联式不会被当作合格初值（``status`` 和
  ``validity.status`` 为 ``out_of_range``，保留数值仅作公式对照/敏感性参考）。
  层流平板可在确认后显式选 ``correlation="laminar_blasius"``。
* ``5e5 <= Re < 1e6``: 过渡带，``validity.status="caution_transitional"`` 并警告；
  湍流式只是带过渡敏感性的估算，层流式则超出其范围。
* ``Re >= 1e6``: 判为湍流区；层流式不再适用。Schlichting 默认式来源写明
  ``Re < 1e9``，达到/超过 1e9 时同样降为 ``out_of_range``。
* ``U > 100 m/s``: 对常温空气可能已接近/超过 Ma~0.3，触发不可压/压缩性外推
  ``out_of_range``（未输入温度/声速，仅为工程筛查）。

层数/增长率（可选，启发式，不是规范）：
* ``growth_ratio`` 默认 1.2，合法范围 ``1 < g <= 1.5``；``g > 1.3`` 警告可能
  降低边界层分辨率（cchihin/yPlusCalculator README）。
* ``estimate_layers`` 默认关闭；开启时按 cchihin 启发式：
  ``delta = 0.37*L/Re^0.2``，``n_cont = ln(delta*(g-1)/y1+1)/ln(g)``，
  ``n = ceil(n_cont)``，``total = y1*(g^n-1)/(g-1)``，其中 ``y1`` 是单倍
  ``wall_distance_m``（与 cchihin 原口径一致；即使 ``height_factor=2`` 也不把
  ``first_cell_height_m`` 混入该公式）。
* ``layer_count`` 可显式给出 1..500 的层数，总厚同样按单倍 ``wall_distance_m``
  几何级数计算，并与 ``delta`` 估算比较覆盖提示；与 ``estimate_layers=True`` 互斥。

重要边界
========
所有关联式都是**不可压、光滑平板、零压力梯度、常物性**的平板摩阻初估，默认式假定
全湍流。它们不是对真实翼型、带翼弹体、压力梯度、分离、粗糙度、壁温、可压缩流或
尾迹的 y+ 保证。真实 y+ 是求解后的诊断量，必须检查求解器壁面 y+ 分布、边界层内
层数/增长率/网格质量与网格收敛。调研未能核实一个可访问的、名为 "CFD Tools" 的
Y+ 计算器站点，因此本模块不把任何公式归因于该名称；来源与证据强度见
``CORRELATIONS`` / ``REFERENCES`` / ``describe_correlations()``。

公开 API
========
* :func:`estimate_boundary_layer` — 主计算，返回 JSON 可序列化 dict；
  ``status`` 为 ``"ok"`` / ``"out_of_range"`` / ``"needs_input"`` / ``"invalid_input"``。
* :func:`y_plus_first_layer` — 便捷入口，参数同主计算，返回同一结构化结果。
* :func:`describe_inputs` / ``INPUT_GUIDE`` — 中英输入科普/确认指南（只读副本）。
* :func:`suggested_defaults` — 典型空气与工程选项候选，**不会自动生效**。
* :func:`describe_correlations` / ``CORRELATIONS`` / ``REFERENCES`` — 公式清单与引用。
* :func:`main` — CLI 入口（``python -m cfdautopipe.boundary_layer_yplus ...``）。

English summary
===============
Pure offline flat-plate boundary-layer estimate. Default correlation is Schlichting's
local turbulent correlation ``Cf=(2*log10(Re)-0.65)^(-2.3)``. ``wall_distance_m`` is
always the single wall-normal distance from the wall to the target y+ location.
``first_cell_height_m`` is ``height_factor*wall_distance_m`` (factor 1 for
``wall_distance``, factor 2 only for the explicit cell-centroid convention). This is an
engineering initial estimate for incompressible, smooth, zero-pressure-gradient,
constant-property flat-plate flow - never a validation of a real CFD mesh. Verify the
solved wall y+ field in the solver before relying on any number from this module.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import numbers
import sys
from typing import Any, Sequence


SCHEMA_VERSION = "yplus.v1"
MODULE_VERSION = "1.0.0"

_UNSET: Any = object()

DEFAULT_CORRELATION = "schlichting_local"
CORRELATION_IDS = (
    "schlichting_local",
    "white_0026",
    "schlichting_gersten_0058",
    "schultz_grunov_0370",
    "laminar_blasius",
)
CORRELATION_ALIASES = {
    "simscale_0058": "schlichting_gersten_0058",
    "cadence_white_026": "white_0026",
}

DEFAULT_TARGET_LOCATION = "wall_distance"
TARGET_LOCATION_HEIGHT_FACTOR = {
    "wall_distance": 1.0,
    "cell_centroid": 2.0,
}
TARGET_LOCATION_ALIASES = {
    "cell_center_first_layer": "cell_centroid",
}

DEFAULT_GROWTH_RATIO = 1.2
GROWTH_RATIO_MIN_EXCLUSIVE = 1.0
GROWTH_RATIO_MAX_INCLUSIVE = 1.5
GROWTH_RATIO_WARN_ABOVE = 1.3
GROWTH_RATIO_SLOW_BELOW = 1.05
MAX_LAYER_COUNT = 500
MAX_HEURISTIC_LAYERS = 10000
LARGE_LAYER_COUNT_WARN_ABOVE = 200

RE_VERY_LOW = 1.0e4
RE_LAMINAR_MAX = 5.0e5
RE_TRANSITION_END = 1.0e6
SCHLICHTING_RE_MAX_EXCLUSIVE = 1.0e9
COMPRESSIBILITY_SPEED_GUARD_M_S = 100.0

REFERENCE_Y_PLUS_VALUES = (0.5, 1.0, 5.0, 30.0, 50.0, 100.0)

SOURCE_VALUES = ("unspecified", "assumed_default", "user_confirmed")

RESEARCH_REPORT_PATH = "docs/调研_Y+计算器_CFD工具与公式_20261220.md"
RESEARCH_REPORT_SHA256 = (
    "daeca0ee5fd3c96b8921b03078095d4652750ec10bb3d5317e21f39add5a1797"
)
RESEARCH_SNAPSHOT_DATE = "2026-12-20"

INPUT_FIELDS_ORDER = (
    "velocity_m_s",
    "characteristic_length_m",
    "density_kg_m3",
    "dynamic_viscosity_pa_s",
    "kinematic_viscosity_m2_s",
    "target_y_plus",
    "correlation",
    "target_location",
    "growth_ratio",
    "estimate_layers",
    "layer_count",
    "source",
    "assumptions",
)


# ---------------------------------------------------------------------------
# Correlation catalogue and references (all public metadata are JSON-safe)
# ---------------------------------------------------------------------------

REFERENCES: list[dict[str, Any]] = [
    {
        "key": "cfd_online_yplus",
        "citation": (
            "CFD Online - Y+ Wall Distance Estimation tool and CFD-Wiki "
            "'Y plus wall distance estimation' (Wiki last modified 2011-06-13; "
            "tool page has no visible publication date; accessed 2026-12-20)."
        ),
        "urls": [
            "https://www.cfd-online.com/Tools/yplus.php",
            "https://www.cfd-online.com/Wiki/Y_plus_wall_distance_estimation",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/cfd-online_Tools_yplus.html; cfd-online_Wiki_Yplus.html",
        "used_for_zh": (
            "默认 schlichting_local 局部式 Cf=(2*log10(Re)-0.65)^(-2.3) 及其"
            "“Re<1e9、光滑平板湍流局部摩阻、单倍壁面距离”的口径；工具内联 JS "
            "前三个 Cf 赋值均被最后一行覆盖，最终只用该式。CFD Online 页面把它归给"
            " Schlichting（称 eq. 21.16 脚注），CFD-Wiki 参考文献列 Schlichting 7th ed. "
            "(1979)；Schlichting & Gersten 9th ed. (2017) 的版本/DOI 已核，但该式在9版的"
            "页码/式号未核，故只标“实现来自 CFD Online/Wiki 归为 Schlichting 的经验关联”。"
        ),
        "used_for_en": (
            "Default schlichting_local correlation Cf=(2*log10(Re)-0.65)^(-2.3), "
            "its Re<1e9 statement, turbulent local flat-plate scope, and single "
            "wall-distance convention. The earlier JS Cf assignments are dead. CFD Online "
            "attributes it to Schlichting (eq. 21.16 footnote) and CFD-Wiki cites "
            "Schlichting 7th ed. (1979); the 9th edition (2017) metadata/DOI was verified "
            "but the equation page/number in that edition was not, so this is labelled "
            "a CFD Online/Wiki-attributed empirical Schlichting correlation."
        ),
    },
    {
        "key": "cfd_wiki_skin_friction",
        "citation": (
            "CFD Online / CFD-Wiki - 'Skin friction coefficient' "
            "(Wiki last modified 2016-01-14; accessed 2026-12-20)."
        ),
        "urls": [
            "https://www.cfd-online.com/Wiki/Skin_friction_coefficient",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/cfd-online_Wiki_Skin_friction.html",
        "used_for_zh": (
            "其它平板湍流摩阻式对照表：Schultz-Grunov 0.370*[log10(Re)]^(-2.584)、"
            "0.074、0.0576、0.0592、Schlichting 等；该页也提示局部与总/平均摩阻需区分，"
            "不能整表照抄。0.058 并非该表列出的教材式，仅来自 SimScale 页面 JS。"
        ),
        "used_for_en": (
            "Alternative flat-plate turbulent skin-friction table including "
            "Schultz-Grunov 0.370*[log10(Re)]^(-2.584), 0.074, 0.0576, 0.0592 and "
            "Schlichting expressions; the page warns that local and total/average "
            "coefficients must not be conflated. The 0.058 constant is not listed "
            "there; it comes only from the SimScale page JS."
        ),
    },
    {
        "key": "cadence_yplus",
        "citation": (
            "Cadence Fidelity - Y+ Calculator, page JS and 'The Math' section, "
            "secondhand citing Frank M. White, Fluid Mechanics, 5th ed., p.467 "
            "(current page accessed 2026-12-20; no publication date shown). The White "
            "book page/equation/local-vs-average definition was NOT independently verified."
        ),
        "urls": [
            "https://www.cadence.com/en_US/home/tools/system-analysis/computational-fluid-dynamics/y-plus.html",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/cadence_y-plus.html",
        "used_for_zh": (
            "white_0026（别名 cadence_white_026）: Cadence 页面 JS/公式 Cf=0.026*Re^(-1/7)，"
            "在 Cadence 实现口径中作为局部 Cf 代入壁面剪应力；输出单倍壁面间距 Δs；"
            "页面未声明 Re 上下限；White 原书页码/式号/局部或平均定义未独立核实（二手）。"
        ),
        "used_for_en": (
            "white_0026 (alias cadence_white_026): Cadence page JS/formula "
            "Cf=0.026*Re^(-1/7), used as local Cf in Cadence's wall-shear calculation; "
            "single wall spacing Δs; no Re bound stated; White's original page/equation "
            "and local-vs-average definition remain secondhand-unverified."
        ),
    },
    {
        "key": "simscale_yplus",
        "citation": (
            "SimScale - 'Y+ Calculator - Instantly Calculate First Wall Distance for CFD' "
            "(Peter Selmeczy; published 2025-09-04, modified 2026-09-02; accessed 2026-12-20)."
        ),
        "urls": [
            "https://www.simscale.com/blog/y-plus-calculator/",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/simscale_blog_y-plus-calculator.html",
        "used_for_zh": (
            "schlichting_gersten_0058（别名 simscale_0058）: 页面计算 JS 用 "
            "Cf=0.058*Re^(-0.2)，并把单倍壁面距离再乘 2 作为展示的 First Layer "
            "Thickness。页面未声明 Re 范围；0.058 是页面 JS 的经验常数，本次未在可核"
            "教材原文找到恰好同值，不能当作已证实的 Schlichting/Gersten 书式，也不能"
            "把页面 ×2 值与其它工具的 1× 壁面距离直接混比。"
        ),
        "used_for_en": (
            "schlichting_gersten_0058 (alias simscale_0058): page JS uses "
            "Cf=0.058*Re^(-0.2) and multiplies the single wall distance by 2 for "
            "the displayed 'First Layer Thickness'. No Re range is stated. The 0.058 "
            "constant is an empirical page-JS value; an exact match was not found in "
            "verifiable textbook originals here, so it is not claimed as a verified "
            "Schlichting/Gersten textbook equation."
        ),
    },
    {
        "key": "cchihin_yplus",
        "citation": (
            "cchihin/yPlusCalculator GitHub repository (created/pushed 2026-11-02; "
            "snapshot referenced 2026-12-20; no license declared in repository at snapshot)."
        ),
        "urls": [
            "https://github.com/cchihin/yPlusCalculator",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/open_source_snippets_20261220.md; github_ivanpujol_README.md",
        "used_for_zh": (
            "层数/总厚启发式来源（个人开源实现，不是标准或权威规范）：默认 g=1.2，"
            "delta=0.37*L/Re^0.2，n_cont=ln(delta*(g-1)/y1+1)/ln(g)，n=ceil(n_cont)，"
            "总厚 y1*(g^n-1)/(g-1)，其 y1 为单倍壁面距离；README 提醒 g>~1.3 可能"
            "降低边界层分辨率。"
        ),
        "used_for_en": (
            "Source of the optional layer-count/stack heuristic (personal open-source "
            "project, not a standard): default g=1.2, delta=0.37*L/Re^0.2, geometric "
            "series with y1 as single wall distance; README warns g>~1.3 may reduce "
            "boundary-layer resolution."
        ),
    },
    {
        "key": "openfoam_yplus",
        "citation": (
            "OpenFOAM-dev source code - src/functionObjects/field/yPlus/yPlus.C and "
            "yPlus.H (master snapshot read 2026-12-20)."
        ),
        "urls": [
            "https://github.com/OpenFOAM/OpenFOAM-dev/blob/master/src/functionObjects/field/yPlus/yPlus.C",
            "https://github.com/OpenFOAM/OpenFOAM-dev/blob/master/src/functionObjects/field/yPlus/yPlus.H",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/open_source_snippets_20261220.md",
        "used_for_zh": (
            "说明 y+ 是求解后诊断量：yPlus 由近壁距离、有效黏度和速度梯度场计算并输出"
            "壁面 patch 的统计；不是网格前设计公式，也不是本模块计算出的预测值。"
        ),
        "used_for_en": (
            "Shows that y+ is a post-solution diagnostic computed from near-wall "
            "distance, effective viscosity and velocity gradient; it is not a "
            "pre-mesh guarantee."
        ),
    },
    {
        "key": "blasius_laminar",
        "citation": (
            "H. Blasius (1908), 'Grenzschichten in Flüssigkeiten mit kleiner Reibung', "
            "Zeitschrift für Mathematik und Physik 56, pp.1-37 (zbMATH 2642029 metadata; "
            "original scan not accessed). Textbook local relation Cf=0.664*Re_x^(-1/2) "
            "as summarized in boundary-layer texts; Schlichting & Gersten, Boundary-Layer "
            "Theory, 9th ed., Springer, 2017, DOI 10.1007/978-3-662-52919-5 (book metadata "
            "verified; specific equation page not independently checked)."
        ),
        "urls": [],
        "evidence_snapshot": (
            "Textbook standard recorded in the research report; 0.664 coefficient not "
            "verified verbatim from Blasius's original or fetched web pages. NACA TM 1256 "
            "English translation details remain secondhand/unverified in the report."
        ),
        "used_for_zh": (
            "显式层流选项 laminar_blasius：局部摩阻 0.664/sqrt(Re_x)，仅建议 "
            "Re_x 小于约 5e5、层流、不可压、零压梯度光滑平板；不要用平均式 "
            "1.328/sqrt(Re_L) 代替局部式去算 u_tau。Blasius 1908 只作经典层流"
            "边界层来源，不支撑其湍流式或网格 y+ 目标。"
        ),
        "used_for_en": (
            "Explicit laminar option laminar_blasius: local Cf=0.664/sqrt(Re_x) for "
            "Re_x up to about 5e5 on a smooth incompressible zero-pressure-gradient "
            "flat plate; do not substitute the average 1.328/sqrt(Re_L) into u_tau."
        ),
    },
    {
        "key": "spalding_1961",
        "citation": (
            "D. B. Spalding, 'A Single Formula for the Law of the Wall', "
            "Journal of Applied Mechanics 28(3), 1961, pp.455-458. "
            "DOI: 10.1115/1.3641728 (Crossref/OpenAlex verified). "
            "Metadata verified; full text not read."
        ),
        "urls": ["https://doi.org/10.1115/1.3641728"],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/literature_check_notes_20261220.md; references_yplus_20261220.bib",
        "used_for_zh": (
            "仅作“单一壁面律统一描述粘性底层-缓冲层-对数律”的概念来源，用于解释 y+ "
            "作为内区无量纲坐标的意义；全文公式未核，不支撑任何具体首层高度、Cf 常数"
            "或 1/30/50 的 y+ 目标。"
        ),
        "used_for_en": (
            "Conceptual source for a single law-of-the-wall formula spanning the "
            "viscous/buffer/log layers and the meaning of y+; full text not read, so it "
            "supports no specific first-layer height, Cf constant or y+ target."
        ),
    },
    {
        "key": "menter_1994",
        "citation": (
            "F. R. Menter, 'Two-equation eddy-viscosity turbulence models for engineering "
            "applications', AIAA Journal 32(8), 1994, pp.1598-1605. DOI: 10.2514/3.12149. "
            "Metadata and public abstract checked; full text not accessed."
        ),
        "urls": ["https://doi.org/10.2514/3.12149"],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/literature_check_notes_20261220.md",
        "used_for_zh": (
            "只作 SST 湍流模型来源；公开摘要未规定 y+≈1，不能写成 Menter 1994 要求。"
            "壁面解析常取 y+≈1 或更低属于工程实践/求解器文档建议，须按实际模型确认。"
        ),
        "used_for_en": (
            "SST turbulence-model provenance only; the public abstract does not prescribe "
            "y+≈1. Wall-resolved y+ about 1 is engineering practice/solver guidance, not "
            "a requirement from this paper."
        ),
    },
    {
        "key": "choi_kim_2010",
        "citation": (
            "Jung-Kyu Choi, Hyoung-Tae Kim, 'A Study of using Wall Function for Numerical "
            "Analysis of High Reynolds Number Turbulent Flow', Journal of the Society of "
            "Naval Architects of Korea 47(5), 2010, pp.647-655. "
            "DOI: 10.3744/snak.2010.47.5.647. Metadata/public abstract checked; full text not read."
        ),
        "urls": ["https://doi.org/10.3744/snak.2010.47.5.647"],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/literature_check_notes_20261220.md",
        "used_for_zh": (
            "摘要级证据：高 Re 流动中壁面函数/高 y1+ 的对数律有效范围随 Re 变化；"
            "超出该范围时壁面剪应力误差显著。不能从摘要外推具体范围公式，也不能支持"
            "“所有模型 30/50 都对”；具体范围需查模型/求解器文档并做求解后检查。"
        ),
        "used_for_en": (
            "Abstract-level evidence: for high-Re wall-function use the valid log-law y1+ "
            "range varies with Re, and exceeding it causes significant wall-shear error. "
            "No specific range formula is inferred here; no single 30/50 target is universal."
        ),
    },
    {
        "key": "park_lee_2018",
        "citation": (
            "Dong Woo Park, Sang Bong Lee, 'The sensitivity of ship resistance to "
            "wall-adjacent grids and near-wall treatments', International Journal of Naval "
            "Architecture and Ocean Engineering 10(6), 2018, pp.683-691. "
            "DOI: 10.1016/j.ijnaoe.2017.12.003. Metadata/public abstract checked; "
            "publisher full text not accessed."
        ),
        "urls": ["https://doi.org/10.1016/j.ijnaoe.2017.12.003"],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/literature_check_notes_20261220.md",
        "used_for_zh": (
            "摘要级、KCS 船型特定证据：壁面相邻网格高度/近壁处理会显著影响摩擦速度"
            "估算与阻力；说明必须做近壁网格/壁面处理检查与敏感性验证，不证明某个 y+ "
            "通用数值或任何 Y+ 计算器本身权威。"
        ),
        "used_for_en": (
            "Abstract-level, KCS-specific evidence that wall-adjacent grid height and "
            "near-wall treatment noticeably affect friction-velocity estimation and "
            "resistance. Supports near-wall/grid-sensitivity checks, not a universal y+ "
            "number or the authority of any calculator."
        ),
    },
    {
        "key": "ercoftac_bpg_2000",
        "citation": (
            "ERCOFTAC Best Practice Guidelines: Industrial Computational Fluid Dynamics "
            "of Single-Phase Flows (first edition completed January 2000; ERCOFTAC official "
            "electronic edition lists ISBN 978-0-9955779-2-3). Official overview pages "
            "checked 2026-12-20; full text not read; editor-name attribution partly secondhand."
        ),
        "urls": [
            "https://www.ercoftac.org/publications/ercoftac_best_practice_guidelines/",
        ],
        "evidence_snapshot": "docs/调研证据_Y+计算器_20261220/literature_check_notes_20261220.md",
        "used_for_zh": (
            "只作行业最佳实践框架：网格设计、网格/模型敏感性检查、区分数值与模型误差；"
            "官网概述未列具体 y+ 数值条款，本次未读全文，故不引用任何具体 y+ 阈值或条款号；"
            "编辑署名（如 Wintergerste）未在所核官方页面独立核实，属二手。"
        ),
        "used_for_en": (
            "Industry best-practice framework for mesh design, mesh/model sensitivity and "
            "separating numerical from model error; the official overview gives no specific "
            "y+ numeric clause and the full text was not read, so no threshold is quoted. "
            "Editor attribution (e.g. Wintergerste) was not independently verified on the "
            "official page checked and remains secondhand."
        ),
    },
    {
        "key": "research_report",
        "citation": (
            "Y+ calculator research report: docs/调研_Y+计算器_CFD工具与公式_20261220.md "
            "(snapshot 2026-12-20), SHA256 "
            "daeca0ee5fd3c96b8921b03078095d4652750ec10bb3d5317e21f39add5a1797."
        ),
        "urls": [],
        "evidence_snapshot": RESEARCH_REPORT_PATH,
        "used_for_zh": (
            "本模块的公式常数、测试向量、口径与“CFD Tools”未核实说明均以该调研报告"
            "及其证据目录为准；证据访问日期为 2026-12-20，非实时联网结果。"
        ),
        "used_for_en": (
            "Research basis for constants, vectors, conventions and the unverified "
            "'CFD Tools' attribution note; snapshot dated 2026-12-20."
        ),
    },
]


CORRELATIONS: dict[str, dict[str, Any]] = {
    "schlichting_local": {
        "id": "schlichting_local",
        "default": True,
        "aliases": [],
        "label": {
            "zh": "Schlichting 局部摩阻式（默认；实现来自 CFD Online 最终有效 JS / CFD-Wiki 明示式）",
            "en": "Schlichting local correlation (default; implementation from CFD Online effective JS / CFD-Wiki formula)",
        },
        "formula": "Cf = (2*log10(Re) - 0.65)^(-2.3)",
        "assumed_regime": "turbulent",
        "source": {
            "zh": (
                "CFD Online Y+ 工具内联 JS 最终有效式（前三次 Cf 赋值被覆盖）及 "
                "CFD-Wiki 'Y plus wall distance estimation'；用于光滑平板湍流局部摩阻；"
                "CFD-Wiki 注明 Re_x < 1e9。CFD Online 页面把它归为 Schlichting "
                "（称 eq. 21.16 脚注），CFD-Wiki 列 Schlichting 7th ed. (1979)；"
                "Schlichting & Gersten 9th ed. (2017) 版本/DOI 已核但该式页码/式号未核，"
                "故只标为公开实现/经验关联，不声称已在9版原文逐页核实。"
            ),
            "en": (
                "CFD Online Y+ tool effective JS assignment and CFD-Wiki "
                "'Y plus wall distance estimation'; turbulent smooth flat-plate "
                "local skin friction; Wiki states Re_x < 1e9. CFD Online attributes it "
                "to Schlichting (eq. 21.16 footnote) and CFD-Wiki cites Schlichting 7th "
                "ed. (1979). Schlichting & Gersten 9th ed. (2017) metadata/DOI is verified, "
                "but the equation page/number there is not; this is an implementation/"
                "empirical correlation attribution, not a page-verified 9th-edition quotation."
            ),
        },
        "source_urls": [
            "https://www.cfd-online.com/Tools/yplus.php",
            "https://www.cfd-online.com/Wiki/Y_plus_wall_distance_estimation",
        ],
        "evidence_strength": {
            "zh": (
                "公开工具页内联 JS 离线执行 + CFD-Wiki 公式明示 + cchihin/michaelisakov "
                "独立实现同式；基准输入数值已复算一致。它是教科书经验关联的公开实现式，"
                "不是某篇原创论文的验证结论，9版教材页码/式号未核。"
            ),
            "en": (
                "Effective public page JS executed offline, formula shown on CFD-Wiki, and "
                "same form independently implemented by cchihin/michaelisakov; baseline "
                "vector reproduced. It is a public implementation of an empirical textbook "
                "correlation, not an original-paper validation; the 9th-edition page/equation "
                "was not checked."
            ),
        },
        "applicable_re": {
            "zh": (
                "来源写明 Re < 1e9，用于光滑平板湍流局部摩阻；未写 Re 下限。本模块"
                "另设工程守卫：Re < 5e5 时默认/湍流式判为 out_of_range，5e5 <= Re < 1e6 "
                "仅作过渡带谨慎估算。"
            ),
            "en": (
                "Source states Re < 1e9 for turbulent smooth flat-plate local skin "
                "friction and gives no lower bound. This module adds an engineering "
                "guard: turbulent results below Re=5e5 are out_of_range; 5e5<=Re<1e6 "
                "is transitional caution only."
            ),
        },
        "assumptions": {
            "zh": [
                "全湍流、不可压、光滑平板、零压力梯度、常物性。",
                "Cf 为局部摩阻估算，不是全板平均摩阻。",
                "Re_x 用参考位置 L_ref 作为局部 x；U 为当地边界层外缘速度。",
            ],
            "en": [
                "Fully turbulent, incompressible, smooth flat plate, zero pressure gradient, constant properties.",
                "Cf is a local estimate, not an average over the whole plate.",
                "Re_x uses L_ref as the local streamwise location x; U is the local edge velocity.",
            ],
        },
        "caveats": {
            "zh": [
                "默认式只用于全湍流假设；低 Re 层流/过渡不能静默套用。",
                "真实压力梯度、分离、粗糙度、来流湍流度、壁温/变物性、可压缩性不在公式内。",
                "它是经验关联，不是第一性原理保证；教科书9版具体页码/式号未在本次核查中确认。",
                "实际 y+ 必须在求解后检查壁面分布，而不是用本结果担保。",
            ],
            "en": [
                "The default assumes fully turbulent flow; do not silently apply it to laminar/transitional low-Re cases.",
                "Pressure gradient, separation, roughness, freestream turbulence, wall temperature/variable properties and compressibility are not modelled.",
                "It is an empirical correlation, not a first-principles guarantee; the 9th-edition page/equation was not confirmed in this review.",
                "Actual y+ must be verified from the solved wall field.",
            ],
        },
        "re_range_undeclared": False,
        "declared_upper_exclusive": SCHLICHTING_RE_MAX_EXCLUSIVE,
    },
    "white_0026": {
        "id": "white_0026",
        "default": False,
        "aliases": ["cadence_white_026"],
        "label": {
            "zh": "Cadence 0.026 页面实现式（别名 cadence_white_026；页面二手归给 White 5th ed. p.467，原书未核）",
            "en": "Cadence 0.026 page-implemented correlation (alias cadence_white_026; page secondhand cites White 5th ed. p.467, original not checked)",
        },
        "formula": "Cf = 0.026 * Re^(-1/7)",
        "assumed_regime": "turbulent",
        "source": {
            "zh": (
                "Cadence Fidelity Y+ Calculator 的页面 JS 与 'The Math' 区块；页面注明"
                "基于 Frank M. White, Fluid Mechanics, 5th edition, page 467。此为二手引用："
                "White 原书页码/式号、0.026 是否跨版次一致以及原书局部/平均定义均未独立核实；"
                "在 Cadence 的 JS 实现口径里它作为局部 Cf 使用。页面未声明 Re 上下限。"
            ),
            "en": (
                "Cadence Fidelity Y+ Calculator page JS and 'The Math' section, which "
                "secondhand cite Frank M. White, Fluid Mechanics, 5th ed., p.467. The "
                "original page/equation, edition consistency and local-vs-average "
                "definition were NOT independently verified; Cadence's JS uses it as local "
                "Cf in its wall-shear calculation. The page states no Re limits."
            ),
        },
        "source_urls": [
            "https://www.cadence.com/en_US/home/tools/system-analysis/computational-fluid-dynamics/y-plus.html",
        ],
        "evidence_strength": {
            "zh": "页面明示公式 + 内联 JS 离线执行，证据仅到 Cadence 页面实现层；White 原书为二手未核。",
            "en": "Formula stated on page and page JS executed offline: evidence is at the Cadence page-implementation level only; White's original book is secondhand/unverified.",
        },
        "applicable_re": {
            "zh": (
                "Cadence 页面未声明 Re 适用上下限；只可视为所选的平板经验式估算，"
                "不表示落在已验证范围。本模块仍执行 Re<5e5 流态守卫与 U>100 m/s 压缩性守卫。"
            ),
            "en": (
                "The Cadence page declares no Re range; treat this as an empirical "
                "flat-plate estimate only, not a verified range. Regime and "
                "compressibility guards still apply."
            ),
        },
        "assumptions": {
            "zh": [
                "湍流平板边界层（页面使用者的默认流态背景）；不可压、光滑、零压梯度、常物性。",
                "输出 Δs 是单倍壁面间距（wall spacing），不是本模块的 cell-centroid ×2 首层厚度。",
            ],
            "en": [
                "Turbulent flat-plate boundary layer background; incompressible, smooth, zero pressure gradient, constant properties.",
                "The page outputs single wall spacing Δs, not the x2 cell-centroid first-cell thickness.",
            ],
        },
        "caveats": {
            "zh": [
                "页面未声明 Re 上下限；低/高 Re 外推没有页面保证。",
                "0.026 是 Cadence 页面实现常数；不要声称已在 White 原书核实，也不要与 CFD-Wiki 的 0.0576/0.0592 或 0.074 混用。",
                "只对单倍壁面距离口径负责；与 SimScale 展示的 ×2 值比较时必须先统一口径。",
            ],
            "en": [
                "No Re bounds are declared on the page; low/high-Re extrapolation is not guaranteed.",
                "0.026 is the Cadence page-implementation constant; do not claim it was verified in White's original, and do not conflate it with CFD-Wiki's 0.0576/0.0592 or 0.074.",
                "Single wall-distance convention only; normalise conventions before comparing with SimScale's x2 display.",
            ],
        },
        "re_range_undeclared": True,
        "declared_upper_exclusive": None,
    },
    "schlichting_gersten_0058": {
        "id": "schlichting_gersten_0058",
        "default": False,
        "aliases": ["simscale_0058"],
        "label": {
            "zh": "SimScale 0.058 页面实现式（别名 simscale_0058；0.058 为页面 JS 经验常数，未在可核教材原文找到同值）",
            "en": "SimScale 0.058 page-implemented correlation (alias simscale_0058; 0.058 is a page-JS empirical constant, exact textbook match not found in checked originals)",
        },
        "formula": "Cf = 0.058 * Re^(-0.2)",
        "assumed_regime": "turbulent",
        "source": {
            "zh": (
                "SimScale Y+ Calculator 博客内嵌工具的计算 JS；页面文字称工作基于 "
                "'Schlichting and Gersten method'。本模块显式采用页面 JS 中的常数 0.058；"
                "本次未在可核实原版 Schlichting/Gersten 教材页找到恰好 0.058 的原文"
                "（CFD-Wiki 列 0.0576 与 0.0592，不等同于 0.058），故只标为 SimScale "
                "页面实现的经验常数，不写成教材原文已证实，也不当作 CFD Online 的 "
                "Schlichting 局部式。"
            ),
            "en": (
                "SimScale Y+ Calculator embedded JS; page text says it works using the "
                "'Schlichting and Gersten method'. This module uses the page-JS constant "
                "0.058 explicitly. An exact 0.058 match was not found in verifiable "
                "Schlichting/Gersten originals in this review (CFD-Wiki lists 0.0576 and "
                "0.0592, which are different); it is therefore labelled a SimScale "
                "page-implemented empirical constant, not a verified textbook equation "
                "and not CFD Online's Schlichting local formula."
            ),
        },
        "source_urls": [
            "https://www.simscale.com/blog/y-plus-calculator/",
        ],
        "evidence_strength": {
            "zh": (
                "页面内联 JS 逐式复算；页面未排版公式、未声明 Re 上下限，也未解释末尾 ×2 "
                "的来源；0.058 的教材原文归属未核实（仅页面实现/经验常数）。"
            ),
            "en": (
                "Page JS reproduced step by step; page shows no typeset formula, states no "
                "Re limits, and does not explain the final x2. Textbook attribution of "
                "0.058 was not verified; page implementation/empirical constant only."
            ),
        },
        "applicable_re": {
            "zh": (
                "SimScale 页面未声明 Re 适用上下限；本模块不人为编造范围。仍执行 "
                "Re<5e5 流态守卫与 U>100 m/s 压缩性守卫。"
            ),
            "en": (
                "No Re bounds are stated on the SimScale page; none are fabricated. "
                "Regime and compressibility guards still apply."
            ),
        },
        "assumptions": {
            "zh": [
                "全湍流、不可压、光滑平板、零压梯度、常物性。",
                "页面展示的 First Layer Thickness 为 2*y_wall（假定目标 y+ 在第一层单元中心）；本模块的 wall_distance_m 始终为单倍 y_wall，只有 target_location=cell_centroid 时才给 2 倍的 first_cell_height_m。",
            ],
            "en": [
                "Fully turbulent, incompressible, smooth flat plate, zero pressure gradient, constant properties.",
                "The page's displayed 'First Layer Thickness' is 2*y_wall (cell-centroid convention); wall_distance_m here stays single, and first_cell_height_m is doubled only for cell_centroid.",
            ],
        },
        "caveats": {
            "zh": [
                "页面未声明 Re 上下限，低/高 Re 外推没有页面保证。",
                "0.058 只在 SimScale 页面 JS/相关文字中有据；不要写成 Schlichting 或 White 原书已证实的常数，也不要与 0.0592/0.0576 混同。",
                "必须区分单倍壁面距离与页面 ×2 的首层厚度；把两者相减归因于公式差异是错误的。",
            ],
            "en": [
                "No Re bounds are stated; low/high-Re extrapolation is not guaranteed by the page.",
                "0.058 is evidenced only by the SimScale page JS/text; do not claim it was verified in a Schlichting or White original, and do not conflate it with 0.0592/0.0576.",
                "Keep single wall distance separate from the page's x2 first-cell thickness; never attribute the x2 difference to the correlation itself.",
            ],
        },
        "re_range_undeclared": True,
        "declared_upper_exclusive": None,
    },
    "schultz_grunov_0370": {
        "id": "schultz_grunov_0370",
        "default": False,
        "aliases": [],
        "label": {
            "zh": "Schultz-Grunov 0.370 式（CFD-Wiki 摩阻表；进阶显式选项）",
            "en": "Schultz-Grunov 0.370 correlation (CFD-Wiki skin-friction table; explicit advanced option)",
        },
        "formula": "Cf = 0.370 * (log10(Re))^(-2.584)",
        "assumed_regime": "turbulent",
        "source": {
            "zh": (
                "CFD-Wiki 'Skin friction coefficient' 表列为 Schultz-Grunov 式；"
                "ivanpujol 开源实现误将其名为 Schlichting，本模块不采用该误名，也不把它"
                "当作 Schlichting 或默认局部式。Schultz-Grunow 原始论文本次未取得/核验，"
                "系数 0.370 归属仅来自 CFD-Wiki/Schultz-Grunow 列表记载。"
            ),
            "en": (
                "CFD-Wiki 'Skin friction coefficient' table lists this as the "
                "Schultz-Grunov correlation; the ivanpujol open-source implementation "
                "mislabels it as Schlichting, which this module does not do. The original "
                "Schultz-Grunow paper was not obtained/checked; the 0.370 attribution is "
                "from CFD-Wiki's Schultz-Grunov listing only."
            ),
        },
        "source_urls": [
            "https://www.cfd-online.com/Wiki/Skin_friction_coefficient",
        ],
        "evidence_strength": {
            "zh": "仅见 CFD-Wiki 表；本次未逐页核验原始文献。该页并列多种平板摩阻式并提示局部/总摩阻区别，表中式并非都适合作局部式。",
            "en": "CFD-Wiki table only; primary sources were not checked here. The page mixes correlations and warns about local versus total skin friction.",
        },
        "applicable_re": {
            "zh": (
                "CFD-Wiki 表未给本式明确 Re 适用上下限；作为进阶显式选项，不能宣称为"
                "已验证范围。仍执行 Re<5e5 流态守卫与 U>100 m/s 压缩性守卫。"
            ),
            "en": (
                "The Wiki table states no explicit Re bounds for this expression; "
                "use only as an explicit advanced option. Regime and compressibility "
                "guards still apply."
            ),
        },
        "assumptions": {
            "zh": [
                "按光滑平板湍流局部摩阻式对照使用；不可压、零压梯度、常物性。",
                "不同来源对其局部/总摩阻口径存在混用，需自行核对原文献后再用于工程决策。",
            ],
            "en": [
                "Used here as a smooth flat-plate turbulent local-skin-friction comparison; incompressible, zero pressure gradient, constant properties.",
                "Sources vary in local/total interpretation; verify the primary reference before engineering use.",
            ],
        },
        "caveats": {
            "zh": [
                "证据强度低于默认 Schlichting 式；仅显式选择时使用。",
                "高 Re 外推不确定度大；实际 y+ 仍必须求解后验证。",
            ],
            "en": [
                "Lower evidence strength than the default; explicit selection only.",
                "High-Re extrapolation is uncertain; verify the solved y+ field.",
            ],
        },
        "re_range_undeclared": True,
        "declared_upper_exclusive": None,
    },
    "laminar_blasius": {
        "id": "laminar_blasius",
        "default": False,
        "aliases": [],
        "label": {
            "zh": "Blasius 层流平板局部式（仅显式选择，用于 Re_x 小于约 5e5 的层流初估）",
            "en": "Blasius laminar flat-plate local correlation (explicit option for Re_x up to about 5e5)",
        },
        "formula": "Cf = 0.664 * Re^(-1/2)",
        "assumed_regime": "laminar",
        "source": {
            "zh": (
                "经典平板层流边界层局部摩阻标准式 0.664/sqrt(Re_x)（Blasius 解；"
                "教科书如 Schlichting & Gersten, Boundary-Layer Theory, 9th ed., Springer, "
                "2017, DOI 10.1007/978-3-662-52919-5）。Blasius 1908 仅作层流边界层"
                "经典来源，原论文扫描未访问；0.664 是标准教科书局部式，报告未逐页核过"
                "原书/原文，且不支撑任何湍流式或 y+ 网格目标。明确不采用平均式 "
                "1.328/sqrt(Re_L) 去代替局部式计算 u_tau。"
            ),
            "en": (
                "Classical laminar flat-plate local skin-friction relation "
                "0.664/sqrt(Re_x) (Blasius; textbooks such as Schlichting & Gersten, "
                "Boundary-Layer Theory, 9th ed., Springer, 2017, DOI "
                "10.1007/978-3-662-52919-5). Blasius 1908 is the classical laminar "
                "boundary-layer source; the original scan was not accessed. 0.664 is the "
                "standard textbook local coefficient, not page-verified here, and supports "
                "neither turbulent correlations nor any mesh y+ target. The average "
                "1.328/sqrt(Re_L) is deliberately not substituted into u_tau."
            ),
        },
        "source_urls": [],
        "evidence_strength": {
            "zh": "教科书标准局部式；非本次公开页面逐字核验项，仅作为显式层流分支。",
            "en": "Textbook standard local relation; not a verbatim-checked fetched-page formula, available only as an explicit laminar branch.",
        },
        "applicable_re": {
            "zh": (
                "Re_x 小于约 5e5 的层流、不可压、零压力梯度、光滑平板；本模块在 "
                "Re_L >= 5e5 时判 out_of_range，在 Re_L < 1e4 时另作极低 Re 守卫。"
            ),
            "en": (
                "Laminar incompressible zero-pressure-gradient smooth flat plate "
                "with Re_x below about 5e5. Results at Re>=5e5 are out_of_range; "
                "Re<1e4 is additionally flagged as very low Reynolds number."
            ),
        },
        "assumptions": {
            "zh": [
                "层流、不可压、光滑平板、零压力梯度、常物性。",
                "0.664 为局部摩阻系数；不能把平均摩阻 1.328/sqrt(Re_L) 代入局部 u_tau 公式。",
            ],
            "en": [
                "Laminar, incompressible, smooth flat plate, zero pressure gradient, constant properties.",
                "0.664 is the local coefficient; do not use the average 1.328/sqrt(Re_L) for local u_tau.",
            ],
        },
        "caveats": {
            "zh": [
                "只适用于 Re_x 小于约 5e5 的层流；实际转捩受扰动/粗糙度/压力梯度影响，过渡区需用户确认。",
                "若 Re>=5e5，层流结果仅作公式对照，不是合格初值。",
            ],
            "en": [
                "Applies only below about Re_x=5e5; actual transition is disturbance/roughness/pressure-gradient dependent and must be confirmed.",
                "For Re>=5e5 the laminar value is formula comparison only, not a qualified initial estimate.",
            ],
        },
        "re_range_undeclared": False,
        "declared_upper_exclusive": RE_LAMINAR_MAX,
    },
}


def _correlation_lookup(raw: Any) -> tuple[str | None, str | None]:
    """Return (canonical_id, alias_used) or (None, None)."""
    if not isinstance(raw, str):
        return None, None
    if raw in CORRELATIONS:
        return raw, None
    canonical = CORRELATION_ALIASES.get(raw)
    if canonical is not None:
        return canonical, raw
    return None, None


def describe_correlations(lang: str = "zh") -> dict[str, Any]:
    """Return a fresh, JSON-serializable catalogue of correlations and references."""
    if lang not in ("zh", "en"):
        raise ValueError("lang must be 'zh' or 'en'")
    rows: list[dict[str, Any]] = []
    for cid in CORRELATION_IDS:
        c = CORRELATIONS[cid]
        rows.append(
            {
                "id": c["id"],
                "is_default": c["default"],
                "aliases": list(c["aliases"]),
                "label": c["label"][lang],
                "formula": c["formula"],
                "assumed_regime": c["assumed_regime"],
                "source": c["source"][lang],
                "source_urls": list(c["source_urls"]),
                "evidence_strength": c["evidence_strength"][lang],
                "applicable_re_range": c["applicable_re"][lang],
                "assumptions": list(c["assumptions"][lang]),
                "caveats": list(c["caveats"][lang]),
                "re_range_undeclared": c["re_range_undeclared"],
                "declared_upper_exclusive": c["declared_upper_exclusive"],
            }
        )
    refs = []
    for ref in REFERENCES:
        refs.append(
            {
                "key": ref["key"],
                "citation": ref["citation"],
                "urls": list(ref["urls"]),
                "evidence_snapshot": ref["evidence_snapshot"],
                "used_for": ref["used_for_zh" if lang == "zh" else "used_for_en"],
            }
        )
    return {
        "language": lang,
        "default_correlation": DEFAULT_CORRELATION,
        "aliases": dict(CORRELATION_ALIASES),
        "correlations": rows,
        "references": refs,
        "cfd_tools_attribution_note": (
            "调研未能核实一个可访问的、名为 'CFD Tools' 的 Y+ 计算器站点；"
            "本模块不把任何公式归因于该名称。"
            if lang == "zh"
            else "The research could not verify an accessible Y+ calculator site named "
            "'CFD Tools'; no formula here is attributed to that name."
        ),
    }


# ---------------------------------------------------------------------------
# Suggested air candidates (never applied automatically)
# ---------------------------------------------------------------------------


def _air_candidates(lang: str) -> list[dict[str, Any]]:
    rows = [
        {
            "id": "generic_room_air_approx",
            "rho_kg_m3": 1.225,
            "mu_Pa_s": 1.8e-5,
            "label_zh": "通用常温常压空气数量级近似（候选，不是唯一标准）",
            "label_en": "Generic room-temperature air order-of-magnitude candidate (not a unique standard)",
            "source_zh": (
                "教学/工程常用近似值（如本任务背景给出的 1.225 kg/m^3、1.8e-5 Pa*s）；"
                "只是向用户展示的候选，必须按实际温度、压力/高度、湿度或物性表确认。"
            ),
            "source_en": (
                "Common textbook/engineering order-of-magnitude approximation "
                "(1.225 kg/m^3, 1.8e-5 Pa*s); a candidate to show the user only. "
                "Confirm actual temperature, pressure/altitude and properties."
            ),
        },
        {
            "id": "cfd_online_page_default",
            "rho_kg_m3": 1.205,
            "mu_Pa_s": 1.82e-5,
            "label_zh": "CFD Online 工具页面默认空气（候选）",
            "label_en": "CFD Online tool page default air (candidate)",
            "source_zh": (
                "CFD Online Y+ 工具页面默认值；页面称密度/黏度为海平面、室温 20°C 空气。"
                "仅作候选，来源页面默认值不是本模块默认，也不保证适合实际工况。"
            ),
            "source_en": (
                "CFD Online Y+ tool page defaults, described there as sea-level "
                "room-temperature (20°C) air. Candidate only; not applied here."
            ),
        },
        {
            "id": "cadence_page_default",
            "rho_kg_m3": 1.225,
            "mu_Pa_s": 1.7894e-5,
            "label_zh": "Cadence Y+ Calculator 页面默认值（候选）",
            "label_en": "Cadence Y+ Calculator page defaults (candidate)",
            "source_zh": (
                "Cadence 页面表单默认值（rho=1.225, mu=1.7894e-5）；页面未完整声明对应"
                "温度/压力状态，仅作候选，必须按实际工况确认。"
            ),
            "source_en": (
                "Cadence page form defaults (rho=1.225, mu=1.7894e-5); page does not "
                "fully state the temperature/pressure state. Candidate only."
            ),
        },
        {
            "id": "simscale_page_default",
            "rho_kg_m3": 1.196,
            "mu_Pa_s": 1.82928e-5,
            "label_zh": "SimScale Y+ Calculator 页面默认值（候选）",
            "label_en": "SimScale Y+ Calculator page defaults (candidate)",
            "source_zh": (
                "SimScale 页面表单默认值（rho=1.196, mu=1.82928e-5）；页面未声明对应"
                "温度/压力状态，且其页面默认 y+=50、L=5 m 只是演示设置，不能当适用性验证。"
            ),
            "source_en": (
                "SimScale page form defaults (rho=1.196, mu=1.82928e-5); temperature/"
                "pressure state is not stated. Its page defaults y+=50 and L=5 m are "
                "demo settings, not validation."
            ),
        },
    ]
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(
            {
                "id": row["id"],
                "label": row["label_zh" if lang == "zh" else "label_en"],
                "rho_kg_m3": row["rho_kg_m3"],
                "mu_Pa_s": row["mu_Pa_s"],
                "nu_m2_s": row["mu_Pa_s"] / row["rho_kg_m3"],
                "source": row["source_zh" if lang == "zh" else "source_en"],
            }
        )
    return copy.deepcopy(out)


def suggested_defaults(lang: str = "zh") -> dict[str, Any]:
    """Return candidate air properties/engineering options; NEVER auto-applied.

    ``target_y_plus`` is intentionally ``None`` here: it must be chosen/confirmed by
    the user or dictated by the turbulence model and solver documentation. To use an
    air candidate, the caller passes its rho/mu explicitly and sets
    ``source="user_confirmed"`` only after actual user confirmation; otherwise use
    ``source="assumed_default"`` (which produces a warning).
    """
    if lang not in ("zh", "en"):
        raise ValueError("lang must be 'zh' or 'en'")
    if lang == "zh":
        return {
            "language": "zh",
            "status": "candidate_only_not_applied",
            "requires_explicit_user_confirmation": True,
            "note": (
                "以下只是向用户展示的典型空气候选与工程选项候选，本函数不会把它们"
                "应用到计算，也不表示用户已确认。必须先解释具体数值/温度/压力/模型，"
                "由用户确认后调用方再显式传参并把 source 设为 'user_confirmed'；若只是"
                "临时采用假设默认值，请传 source='assumed_default' 并保留警告。"
            ),
            "engineering_options": {
                "correlation": DEFAULT_CORRELATION,
                "target_location": DEFAULT_TARGET_LOCATION,
                "growth_ratio": DEFAULT_GROWTH_RATIO,
                "estimate_layers": False,
                "layer_count": None,
            },
            "target_y_plus": None,
            "target_y_plus_guidance": {
                "wall_resolved": "壁面解析（低 Re RANS/解析粘性底层、LES/DES 等常见起点）：目标 y+ 常取约 1 或更低，按模型/求解器文档确认。",
                "wall_function": "壁面函数/高 Re RANS：常见初值 y+ 约 30–50，部分模型/资料给 30–100 或更高；必须核对实际模型与求解器文档，不能绝对化。",
                "buffer_layer": "约 5–30 的缓冲层通常不作为壁面函数的推荐目标；需按模型确认。",
                "rule": "本模块不提供静默的目标 y+ 默认值；必须由用户/模型确认后传入。",
            },
            "typical_air_candidates": _air_candidates("zh"),
            "how_to_confirm": [
                "先问清用途：壁面解析还是壁面函数？具体湍流模型/壁面处理/求解器是什么？",
                "展示一个最贴近工况的空气候选（含 rho、mu、nu 数值与适用条件），并说明来源页面默认值彼此不同。",
                "请用户按实际温度/压力/高度确认或提供自己的物性值；不要问都不问就套 1.225/1.8e-5。",
                "同时确认 U、L 的物理含义与目标 y+；确认后再传 source='user_confirmed'。",
            ],
        }
    return {
        "language": "en",
        "status": "candidate_only_not_applied",
        "requires_explicit_user_confirmation": True,
        "note": (
            "These are candidate air properties and engineering options to show the "
            "user; this function applies nothing and does not confirm anything. After "
            "actual confirmation, pass values explicitly with source='user_confirmed'. "
            "If temporary assumed defaults are used, pass source='assumed_default' so "
            "the warning remains visible."
        ),
        "engineering_options": {
            "correlation": DEFAULT_CORRELATION,
            "target_location": DEFAULT_TARGET_LOCATION,
            "growth_ratio": DEFAULT_GROWTH_RATIO,
            "estimate_layers": False,
            "layer_count": None,
        },
        "target_y_plus": None,
        "target_y_plus_guidance": {
            "wall_resolved": "Wall-resolved low-Re RANS / LES / DES: a common starting target is y+ about 1 or lower, subject to model/solver documentation.",
            "wall_function": "Wall functions / high-Re RANS: common initial targets around y+ 30-50, with 30-100 or higher quoted for some models; confirm the actual model and solver guide.",
            "buffer_layer": "The buffer layer (about 5-30) is generally not a recommended wall-function target; confirm with the model.",
            "rule": "No silent target-y+ default is applied; it must be chosen/confirmed by the user/model and passed explicitly.",
        },
        "typical_air_candidates": _air_candidates("en"),
        "how_to_confirm": [
            "Ask whether the intent is wall-resolved or wall-function modelling, and which turbulence model/solver is used.",
            "Show the closest air candidate with rho, mu and nu values plus its context; page defaults differ.",
            "Ask the user to confirm properties for the actual temperature/pressure/altitude (or supply their own).",
            "Confirm U, L meaning and target y+; only then pass source='user_confirmed'.",
        ],
    }


# ---------------------------------------------------------------------------
# Bilingual input guide for LLM / dialogue layer (read-only reference data)
# ---------------------------------------------------------------------------

_ZH_INPUTS: dict[str, dict[str, Any]] = {
    "velocity_m_s": {
        "api_parameter": "velocity_m_s",
        "cli_option": "--velocity",
        "symbol": "U",
        "unit": "m/s",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "边界层外缘速度（通常近似来流速度）",
        "name_zh": "边界层外缘速度（来流速度）",
        "name_en": "Boundary-layer edge / freestream velocity",
        "plain": "流体流过物体或平板有多快。应取你关心的壁面位置处、边界层外缘的当地流速；对平板通常近似来流速度，但对带翼弹体/翼型，吸力峰、压缩区等局部外缘速度可能明显不同于远场来流。",
        "example": "例如典型外流 50 m/s（约 180 km/h）；低速对照可试 5 m/s。这里只是示例，不是默认推荐值，必须由用户确认。",
        "common_reference": "没有通用固定范围。U > 100 m/s 时会触发不可压/压缩性外推警告（对常温空气可能接近或超过 Ma≈0.3），需要温度/声速/可压缩方法另行确认。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清：要估算哪个壁面位置？该处边界层外缘速度大约多少 m/s？若用户只给 km/h，调用方先换算成 m/s 再传入；不要用远场速度自动替代局部吸力峰速度。",
        "constraints": "必须是有限实数且 U > 0；单位 m/s。bool、字符串、NaN、Inf、空值均拒绝。",
    },
    "characteristic_length_m": {
        "api_parameter": "characteristic_length_m",
        "cli_option": "--length",
        "symbol": "L",
        "unit": "m",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "参考长度（平板局部 Re_x 的流向位置 x）",
        "name_zh": "参考长度（局部 Re_x 的流向位置 x）",
        "name_en": "Reference length L (streamwise location x for local Re_x)",
        "plain": "在平板模型里，L 是从平板前缘量到你要估算位置的流向距离 x，用来构造局部 Re_x = rho*U*L/mu。它不是可以随便填的机长、直径或弦长；对翼型/带翼弹体，这些长度只能作为某个参考位置的粗略代理，不能保证当地 y+。",
        "example": "例如基准示例 L = 1.0 m；对照可试短板 0.1 m 或长板 2.0 m。必须请用户说明 L 具体是什么。",
        "common_reference": "平板边界层局部估算建议取关注位置的前缘距离 x；不同长度会改变 Re，也会改变 U 随 x 的边界层发展（本工具不积分沿程，仅按该参考位置估算）。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清：L 是什么？是平板前缘到关注点的距离，还是弦长/直径/机长？若用户给的是带翼弹体直径，提醒这只是参考位置初估，吸力面/翼尖/后缘等局部值需用求解器局部外缘速度/壁面剪切复核。",
        "constraints": "必须是有限实数且 L > 0；单位 m。",
    },
    "density_kg_m3": {
        "api_parameter": "density_kg_m3",
        "cli_option": "--density",
        "symbol": "rho",
        "unit": "kg/m^3",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "流体密度",
        "name_zh": "流体密度",
        "name_en": "Fluid density",
        "plain": "单位体积流体的质量。它影响 Re、壁面剪应力 tau_w，以及给定 y+ 所需的壁面距离。气体密度随温度、压力/高度变化，不能只说“空气”而不确认具体数值。",
        "example": "常温常压空气候选（不是自动默认）：约 1.225 kg/m^3（通用近似），或 CFD Online 页面 1.205、Cadence 页面 1.225、SimScale 页面 1.196；必须按实际温度/高度/物性表确认。",
        "common_reference": "三种公开空气候选值约 1.196–1.225 kg/m^3；水约 998 kg/m^3 仅作示例，本模型仍按平板常物性处理。若是气体而输入接近液体密度（如 1000 kg/m^3），应提醒核对单位/物性。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清：流体是什么？温度/压力/高度大约多少？采用哪个 rho 值、来源是什么？若使用典型空气候选，必须向用户展示数值并以实际工况确认，不能伪称 user_confirmed。",
        "constraints": "必须是有限实数且 rho > 0；单位 kg/m^3。",
    },
    "dynamic_viscosity_pa_s": {
        "api_parameter": "dynamic_viscosity_pa_s",
        "cli_option": "--viscosity",
        "symbol": "mu",
        "unit": "Pa*s = kg/(m*s)",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "动力黏度（与运动黏度二选一）",
        "name_zh": "动力黏度",
        "name_en": "Dynamic viscosity",
        "plain": "流体抵抗剪切变形的能力，和密度一起决定运动黏度 nu = mu/rho。必须给出实际流体/温度下的值；若用户只有运动黏度 nu，可改传 kinematic_viscosity_m2_s，但两者互斥，不能同时传。",
        "example": "常温空气候选（不是自动默认）：1.8e-5 Pa*s（通用近似），或 CFD Online 1.82e-5、Cadence 1.7894e-5、SimScale 1.82928e-5；需按实际物性确认。",
        "common_reference": "常温常压空气约 1.8e-5 Pa*s 量级；不同来源/温度在约 1.79e-5–1.83e-5 之间。水的动力黏度约 1e-3 Pa*s 仅作示例，本模型不自动识别流体种类。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清：是否有实测值、物性表值或温度/压力条件？若用户只有 nu，明确改问 kinematic_viscosity_m2_s；若同时提供 mu 与 nu，不静默覆盖，本模块返回字段级错误（两者互斥）。",
        "constraints": "必须是有限实数且 mu > 0；单位 Pa*s（即 kg/(m*s)、N*s/m^2）。不可与 kinematic_viscosity_m2_s 同时提供。",
    },
    "kinematic_viscosity_m2_s": {
        "api_parameter": "kinematic_viscosity_m2_s",
        "cli_option": "--kinematic-viscosity",
        "symbol": "nu",
        "unit": "m^2/s",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "运动黏度（动力黏度的互斥替代）",
        "name_zh": "运动黏度",
        "name_en": "Kinematic viscosity",
        "plain": "nu = mu/rho。可以直接用 nu 代替 mu 作为输入，但仍需提供 rho，以便回显换算的 mu = rho*nu 并计算以 Pa 为单位的壁面剪应力 tau_w。两者只能二选一；同时给出会被拒绝而不是静默覆盖。",
        "example": "例如常温空气 nu 约 1.47e-5 m^2/s（由 1.8e-5 / 1.225 得来，仅作数量级示例；必须按实际物性确认）。",
        "common_reference": "常温常压空气约 1.4e-5–1.6e-5 m^2/s 量级；具体须由确认后的 rho 和 mu 换算或直接查物性表。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清 nu 的来源/对应温度压力。不要把 mu 的数值误填到 nu；调用方应带着单位向用户复述。若已有 mu，则不需要同时问 nu。",
        "constraints": "必须是有限实数且 nu > 0；单位 m^2/s。不可与 dynamic_viscosity_pa_s 同时提供。",
    },
    "target_y_plus": {
        "api_parameter": "target_y_plus",
        "cli_option": "--yplus",
        "symbol": "y+",
        "unit": "无量纲（dimensionless；y+ = y*u_tau/nu）",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "目标 y+（必须由用户/模型确认，无静默默认）",
        "name_zh": "目标 y+",
        "name_en": "Target y+",
        "plain": "y+ 是壁面无量纲距离，表示所关心位置离壁面有多少个黏性长度 nu/u_tau。目标 y+ 并非越小越好或越大越好，必须匹配近壁湍流模型、壁面处理与网格策略。本模块不会替用户选择目标 y+。",
        "example": "壁面解析对照示例 y+ = 1；壁面函数对照示例 y+ = 30、50、100（仅作档位示例，须由用户/模型确认，不是推荐默认）。",
        "common_reference": "壁面解析的低 Re 模型/解析粘性底层常用起点约为 1 或更低；壁面函数/高 Re 模型常见初值约 30–50，部分模型/资料给 30–100 或更高；约 5–30 的缓冲层通常不推荐作壁面函数目标。最终以具体模型和求解器文档为准。",
        "user_confirmation_required": True,
        "confirm_guidance": "先问用途和模型：壁面解析还是壁面函数？具体湍流模型、壁面处理、求解器版本是什么？把对应候选档位解释给用户并请其确认，然后才传 target_y_plus。不要把 1 或 30 当万能答案。",
        "constraints": "必须是有限实数且 target_y_plus > 0；无量纲。若目标 y+ 不在常见档位附近只给提示性警告，不限制用户自定义。",
        "target_levels": {
            "wall_resolved": {
                "label": "壁面解析（低 Re RANS / 解析粘性底层、LES/DES 等）",
                "typical_y_plus": "约 1 或更低",
                "note": "常见起点而非绝对标准；必须按所选模型/求解器文档确认。",
            },
            "wall_function": {
                "label": "壁面函数 / 高 Re RANS",
                "typical_y_plus": "约 30–50，部分模型/资料 30–100 或更高",
                "note": "必须让目标 y+ 落在所选模型的对数律适用区，不能对所有模型说“30 一定对”。",
            },
            "buffer_layer": {
                "label": "缓冲层（约 5–30）",
                "typical_y_plus": "通常不作为壁面函数推荐目标",
                "note": "是否需要加密或采用增强壁面处理取决于模型，请问用户/查模型文档。",
            },
            "rule": "无静默默认：target_y_plus 缺失时返回 needs_input，不返回数字。",
        },
    },
    "correlation": {
        "api_parameter": "correlation",
        "cli_option": "--correlation",
        "symbol": "Cf(Re)",
        "unit": "选择项（关联式 id）",
        "required": False,
        "has_default": True,
        "default": DEFAULT_CORRELATION,
        "name": "平板摩阻关联式",
        "name_zh": "平板摩阻关联式",
        "name_en": "Flat-plate skin-friction correlation",
        "plain": "决定如何由 Re 估算局部摩阻系数 Cf，进而得到 u_tau 和壁面距离。默认 schlichting_local 是 CFD Online 最终有效式 / CFD-Wiki 的 Schlichting 局部式；其他式仅显式选择。所有式都只是不可压、光滑、零压梯度、常物性平板的平板初估，不是对真实构型的保证。",
        "example": "默认即可复现 CFD Online 的 Schlichting 局部式；要对照 Cadence 选 white_0026（或别名 cadence_white_026）；要对照 SimScale 的单倍距离选 schlichting_gersten_0058（或别名 simscale_0058）；要层流初估须显式选 laminar_blasius；schultz_grunov_0370 为进阶对照。",
        "common_reference": "公开式在同一基准下只让单倍 y_wall 在约 6.87–7.79 um 间变化（约 13% 极差），但流态选错可差约 2 倍，长度口径 ×1/×2 差 2 倍，因此先确认流态和口径，再谈公式小数位。",
        "user_confirmation_required": False,
        "confirm_guidance": "如果用户未指定，默认 Schlichting 式是可解释的工程起点，但需说明它是全湍流平板初估；若 Re 估计值 < 5e5，先向用户确认是层流还是过渡/湍流，再显式决定是否改用 laminar_blasius。不要盲套默认湍流式。",
        "constraints": "合法 id：schlichting_local（默认）、white_0026（别名 cadence_white_026）、schlichting_gersten_0058（别名 simscale_0058）、schultz_grunov_0370、laminar_blasius。",
        "options": list(CORRELATION_IDS),
    },
    "target_location": {
        "api_parameter": "target_location（别名参数 convention，可用值 cell_center_first_layer）",
        "cli_option": "--target-location（别名 --convention）",
        "symbol": "height_factor",
        "unit": "约定（无量纲因子 1 或 2）",
        "required": False,
        "has_default": True,
        "default": DEFAULT_TARGET_LOCATION,
        "name": "长度约定 / 目标位置口径",
        "name_zh": "长度约定 / 目标位置口径",
        "name_en": "Length convention / target location",
        "plain": "严格区分“壁面到目标 y+ 位置的距离”和“第一层单元高度”。wall_distance 表示单倍物理壁面距离（CFD Online/Cadence 的口径）；cell_centroid 表示假定目标 y+ 在第一层单元中心，首层厚度近似为单倍距离的 2 倍（SimScale 页面展示口径）。结果永远同时给出 wall_distance_m 和带 height_factor 的 first_cell_height_m，禁止把两者混成同一个字段。",
        "example": "要复现 CFD Online/Cadence 的单倍 Δs 用默认 wall_distance；要复现 SimScale 页面显示的 1.5530e-5 m（基准 y+=1）需用 correlation=schlichting_gersten_0058（别名 simscale_0058）并设 target_location=cell_centroid（height_factor=2）；也可以传 convention=cell_center_first_layer。",
        "common_reference": "本模块默认 wall_distance（height_factor=1.0）；只有明确需要“第一层单元中心达标”的近似首层厚度时才选 cell_centroid（height_factor=2.0）。实际节点/壁面定义或增长率较大时，×2 只是近似，需要按网格工具定义复核。",
        "user_confirmation_required": True,
        "confirm_guidance": "问清：用户/网格工具要的是壁面距离还是第一层单元高度？目标 y+ 定义在单元中心、节点还是壁面？把 ×1/×2 区别和假设讲清后再选；不要把 ×2 与别家 1× 数字直接相减归因于公式差异。",
        "constraints": "合法值：wall_distance（默认，1×）、cell_centroid（2×）。别名 cell_center_first_layer 会规范化为 cell_centroid；同时给 target_location 与 convention 且冲突时返回 invalid_input。",
        "options": {
            "wall_distance": {
                "height_factor": 1.0,
                "label": "单倍壁面距离（默认；从壁面到目标 y+ 位置的物理距离）",
                "note": "first_cell_height_m = wall_distance_m；不代表实际第一层单元高度一定如此。",
            },
            "cell_centroid": {
                "height_factor": 2.0,
                "label": "第一层单元中心达标时的近似首层厚度（可传 convention=cell_center_first_layer）",
                "note": "first_cell_height_m = 2*wall_distance_m；假设第一层单元中心约在半层高处（SimScale 页面 *2 对应此口径），是近似而非任意网格的保证。",
            },
        },
    },
    "growth_ratio": {
        "api_parameter": "growth_ratio",
        "cli_option": "--growth",
        "symbol": "g",
        "unit": "无量纲（相邻层厚度之比，>1）",
        "required": False,
        "has_default": True,
        "default": DEFAULT_GROWTH_RATIO,
        "name": "棱柱层增长率（工程选项，默认 1.2）",
        "name_zh": "棱柱层增长率",
        "name_en": "Prism-layer growth ratio",
        "plain": "下一层棱柱网格比上一层厚多少：第 i 层厚度 h_i = h_1 * g^(i-1)。常用约 1.1–1.2；太小会让层数/网格量增加，太大（报告引 cchihin README：g > ~1.3）可能降低边界层内分辨率、造成相邻尺寸跳变。",
        "example": "默认 1.2 是可选启发式/两个开源实现的常用值；也可试 1.1（更慢增长）或 1.25–1.5（会因 >1.3 被警告）。最终增长率需用户/网格策略确认，不是唯一标准。",
        "common_reference": "合法范围 1 < g <= 1.5；默认 1.2；g > 1.3 警告；1 < g < 1.05 也提示增长很慢可能增加层数/网格量。g <= 1 或 g > 1.5 拒绝。",
        "user_confirmation_required": False,
        "confirm_guidance": "只在需要总厚度/棱柱层几何时重点询问增长率；若未询问而使用默认 1.2，建议在结果说明里标为工程假设，必要时 source='assumed_default' 并请用户确认。",
        "constraints": "有限实数，严格满足 1.0 < growth_ratio <= 1.5；bool/字符串/NaN/Inf/空值拒绝。>1.3 警告但不拒绝（<=1.5）。",
    },
    "estimate_layers": {
        "api_parameter": "estimate_layers",
        "cli_option": "--estimate-layers",
        "symbol": "n_est",
        "unit": "布尔开关（默认 false）",
        "required": False,
        "has_default": True,
        "default": False,
        "name": "是否启用 cchihin 层数启发式估算",
        "name_zh": "启用层数/总厚启发式估算",
        "name_en": "Enable cchihin layer-count heuristic",
        "plain": "默认关闭。开启时用 cchihin/yPlusCalculator README 的可复现启发式估算覆盖 delta99 的几何层数与总厚度：delta=0.37*L/Re^0.2，n_cont=ln(delta*(g-1)/y1+1)/ln(g)，n=ceil(n_cont)，总厚=y1*(g^n-1)/(g-1)，其中 y1 是单倍 wall_distance_m。它只是该个人开源项目的几何启发式，不是标准答案、不是“必须具备的层数”，也不认证网格质量或壁面函数适用性。",
        "example": "例如想快速看“若按 g=1.2 从单倍壁面距离 y1 按几何级数长到 delta99 需要多少层”才开启；日常只看 y+/壁面距离时保持 false。",
        "common_reference": "该启发式仅针对湍流平板 delta≈0.37L/Re^0.2；不能与层流关联式 laminar_blasius 混用。基准 Schlichting 工况 y+=1、g=1.2 时得到约 34 层、总厚约 18.49 mm（是该启发式的结果，不是规范）。",
        "user_confirmation_required": False,
        "confirm_guidance": "问清用户是否真的需要层数/总厚估算，还是只要第一层高度；若开启，要强调这是启发式且总厚以单倍 wall_distance_m 为 y1，即使 height_factor=2 也不会改用它。",
        "constraints": "必须是 bool（不接受字符串/数字）；与显式 layer_count 互斥；层流关联式下开启会返回 invalid_input。",
    },
    "layer_count": {
        "api_parameter": "layer_count",
        "cli_option": "--layers",
        "symbol": "n",
        "unit": "层数（无量纲计数）",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "显式棱柱层数（可选，用于总厚/覆盖提示）",
        "name_zh": "显式棱柱层数",
        "name_en": "Explicit prism-layer count",
        "plain": "如果你已经决定用多少层，可显式给出，模块按单倍 wall_distance_m 作为 y1、增长率 g 的几何级数计算总厚度，并与 delta99 估算比较是否覆盖不足。它是用户显式选择，不是本模块推荐的必备层数；与 estimate_layers=true 互斥。",
        "example": "例如显式 n=10、g=1.2；若用户未指定层数，宁可先不算总厚，不要凭空宣称“必须 34 层”。",
        "common_reference": "合法整数 1..500；常用棱柱层数随策略/厚度/求解器而变（示例 cchihin 启发式算得约 34 层，不是标准）。总厚以单倍 wall_distance_m 为基准，不把 ×2 first_cell_height_m 混入；覆盖不足只是几何提示，不表示棱柱层必须铺满 delta99。",
        "user_confirmation_required": False,
        "confirm_guidance": "问清用户是否有指定层数/网格策略；显式层数与启发式估算二选一。若只是想知道需要多少层，可用 estimate_layers=true 并说明其启发式来源。",
        "constraints": "严格正整数（不接受 10.0、字符串、bool），1 <= layer_count <= 500；不可与 estimate_layers=true 同时使用。",
    },
    "source": {
        "api_parameter": "source",
        "cli_option": "--source",
        "symbol": "provenance",
        "unit": "枚举字符串",
        "required": False,
        "has_default": True,
        "default": "unspecified",
        "name": "输入来源/确认状态声明",
        "name_zh": "输入来源/确认状态声明",
        "name_en": "Input provenance / confirmation declaration",
        "plain": "由调用方声明这些输入/选项是否经过用户确认。默认 unspecified，不伪造已确认：只有用户明确确认物性、目标 y+、关联式/长度约定后才可传 user_confirmed；若只是临时采用典型空气或工程默认值，传 assumed_default（结果会带警告）；不传则保持 unspecified。本模块不能独立核验确认过程，只如实记录调用方声明。",
        "example": "用户确认 20°C 空气 1.205/1.82e-5 与 y+=1 后传 --source user_confirmed；如果只是临时用 1.225/1.8e-5 试算还没问用户，传 assumed_default 让结果保留“未确认”警告。",
        "common_reference": "合法值：unspecified（默认）、assumed_default、user_confirmed。不得用默认值 / 普通演示自动填成 user_confirmed。",
        "user_confirmation_required": False,
        "confirm_guidance": "问清用户是否已确认物性、目标 y+ 与关键选项；只有真的确认了才由调用方传 user_confirmed。若用了 suggested_defaults 里的候选值但没问过用户，必须用 assumed_default 或先补齐确认。",
        "constraints": "合法枚举字符串：unspecified、assumed_default、user_confirmed；其他值返回 invalid_input（None 视为 unspecified）。",
        "options": ["unspecified", "assumed_default", "user_confirmed"],
    },
    "assumptions": {
        "api_parameter": "assumptions",
        "cli_option": "--assume（可重复）",
        "symbol": "notes",
        "unit": "字符串或字符串列表",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "调用方附加假设元数据（原样回显）",
        "name_zh": "调用方附加假设",
        "name_en": "Caller-supplied assumption notes",
        "plain": "可选的调用方说明（例如“物性按用户提供的 25°C 空气表值”“仅用于某参考截面初估”）。只回显，不参与公式，也不代替默认假设。",
        "example": "例如传 assumptions=[\"按用户提供的 25°C 空气物性表值\"] 或字符串。",
        "common_reference": "可选；传字符串或字符串列表；非字符串元素会返回 invalid_input。",
        "user_confirmation_required": False,
        "confirm_guidance": "若用户说明了特定工况/限制，可把要点放这里，帮助后续审阅结果时保留上下文。",
        "constraints": "None、字符串或字符串列表/元组；其他类型或元素非字符串返回 invalid_input。",
    },
}

_EN_INPUTS: dict[str, dict[str, Any]] = {
    "velocity_m_s": {
        "api_parameter": "velocity_m_s",
        "cli_option": "--velocity",
        "symbol": "U",
        "unit": "m/s",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "Boundary-layer edge (freestream) velocity",
        "name_zh": "边界层外缘速度（来流速度）",
        "name_en": "Boundary-layer edge / freestream velocity",
        "plain": "How fast the fluid passes the body or plate. Use the local flow speed at the boundary-layer edge of the wall location you care about. On a flat plate this is often close to the freestream value, but on a winged projectile or airfoil the local edge speed near a suction peak or compression region can differ substantially from the far-field speed.",
        "example": "Typical external-flow example: 50 m/s (about 180 km/h); low-speed comparison: 5 m/s. These are examples, not recommended defaults; confirm with the user.",
        "common_reference": "No universal range. U > 100 m/s triggers an incompressible/compressibility extrapolation warning (for room-temperature air, Ma may approach/exceed 0.3); temperature, sound speed and a compressible method need separate confirmation.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask which wall location is being estimated and its local edge velocity in m/s. If the user gives km/h, convert to m/s before calling. Do not silently replace a local suction-peak speed with the far-field value.",
        "constraints": "Finite real number with U > 0; unit m/s. bool, strings, NaN, Inf and null are rejected.",
    },
    "characteristic_length_m": {
        "api_parameter": "characteristic_length_m",
        "cli_option": "--length",
        "symbol": "L",
        "unit": "m",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "Reference length L (streamwise location x for local Re_x)",
        "name_zh": "参考长度（局部 Re_x 的流向位置 x）",
        "name_en": "Reference length L (streamwise location x for local Re_x)",
        "plain": "In the flat-plate model, L is the streamwise distance x from the leading edge to the location being estimated, used to form the local Reynolds number Re_x = rho*U*L/mu. It is not an arbitrary vehicle length, diameter or chord; for an airfoil or winged body those lengths are only crude surrogates for a reference station and do not guarantee local y+.",
        "example": "Baseline example L = 1.0 m; short/long comparison values 0.1 m or 2.0 m. Ask the user what L actually represents.",
        "common_reference": "For a local flat-plate estimate prefer the leading-edge distance x of the location of interest. Different lengths change Re, and this tool does not integrate boundary-layer development along x; it evaluates the chosen reference station.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask: what is L - leading-edge distance to the point of interest, chord, diameter or fuselage length? If a winged-body diameter is used, explain that it gives a reference-station flat-plate estimate only; suction side, wingtip and aft-body local values need solver local edge velocity/wall shear verification.",
        "constraints": "Finite real number with L > 0; unit m.",
    },
    "density_kg_m3": {
        "api_parameter": "density_kg_m3",
        "cli_option": "--density",
        "symbol": "rho",
        "unit": "kg/m^3",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "Fluid density",
        "name_zh": "流体密度",
        "name_en": "Fluid density",
        "plain": "Mass per unit volume of fluid. It affects Re, wall shear stress tau_w and the wall distance needed for a given y+. Gas density varies with temperature and pressure/altitude; do not just say 'air' without confirming a value.",
        "example": "Room-temperature ambient air candidates (not auto defaults): about 1.225 kg/m^3 as a generic approximation, or page defaults 1.205 (CFD Online), 1.225 (Cadence), 1.196 (SimScale); confirm against actual temperature/altitude or a property table.",
        "common_reference": "The three public air candidates span roughly 1.196-1.225 kg/m^3. Water near 998 kg/m^3 is only an example; this model still treats it as constant-property flat-plate flow. If a gas input is near liquid density (e.g. 1000 kg/m^3), ask the user to check units/properties.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask what fluid it is, approximate temperature/pressure/altitude, which rho to use and its source. If showing a typical-air candidate, display the exact number and ask for actual-condition confirmation; never claim user_confirmed without it.",
        "constraints": "Finite real number with rho > 0; unit kg/m^3.",
    },
    "dynamic_viscosity_pa_s": {
        "api_parameter": "dynamic_viscosity_pa_s",
        "cli_option": "--viscosity",
        "symbol": "mu",
        "unit": "Pa*s = kg/(m*s)",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "Dynamic viscosity (mutually exclusive with kinematic viscosity)",
        "name_zh": "动力黏度",
        "name_en": "Dynamic viscosity",
        "plain": "Fluid resistance to shear deformation. Together with density it gives kinematic viscosity nu = mu/rho. Use the actual fluid/temperature value. If only nu is available, pass kinematic_viscosity_m2_s instead; the two are mutually exclusive and must not both be passed.",
        "example": "Room-temperature air candidates (not auto defaults): 1.8e-5 Pa*s as a generic approximation, or page defaults 1.82e-5 (CFD Online), 1.7894e-5 (Cadence), 1.82928e-5 (SimScale); confirm actual properties.",
        "common_reference": "Room-temperature ambient air is on the order of 1.8e-5 Pa*s; public defaults/temperature states span about 1.79e-5 to 1.83e-5. Water near 1e-3 Pa*s is only an example; the fluid type is not auto-detected.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask whether a measured value, property-table value, or temperature/pressure condition is available. If only nu is known, switch to kinematic_viscosity_m2_s. If both mu and nu are supplied, do not silently overwrite: this module returns a field-level error (mutually exclusive).",
        "constraints": "Finite real number with mu > 0; unit Pa*s = kg/(m*s) = N*s/m^2. Must not be supplied together with kinematic_viscosity_m2_s.",
    },
    "kinematic_viscosity_m2_s": {
        "api_parameter": "kinematic_viscosity_m2_s",
        "cli_option": "--kinematic-viscosity",
        "symbol": "nu",
        "unit": "m^2/s",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "Kinematic viscosity (mutually exclusive alternative to dynamic viscosity)",
        "name_zh": "运动黏度",
        "name_en": "Kinematic viscosity",
        "plain": "nu = mu/rho. You may pass nu instead of mu, but rho is still required so the module can echo the implied mu = rho*nu and compute tau_w in Pa. Supply only one of mu and nu; providing both is rejected rather than silently overwritten.",
        "example": "For room-temperature air, nu is about 1.47e-5 m^2/s from 1.8e-5 / 1.225 (order-of-magnitude example only; confirm actual properties).",
        "common_reference": "Room-temperature ambient air is roughly 1.4e-5 to 1.6e-5 m^2/s; use a confirmed rho/mu conversion or property table.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask for the nu source and corresponding temperature/pressure. Do not accidentally enter a mu value as nu; restate units to the user. If mu is already known, no need to ask for nu as well.",
        "constraints": "Finite real number with nu > 0; unit m^2/s. Must not be supplied together with dynamic_viscosity_pa_s.",
    },
    "target_y_plus": {
        "api_parameter": "target_y_plus",
        "cli_option": "--yplus",
        "symbol": "y+",
        "unit": "dimensionless (y+ = y*u_tau/nu)",
        "required": True,
        "has_default": False,
        "default": None,
        "name": "Target y+ (must be confirmed by the user/model; no silent default)",
        "name_zh": "目标 y+",
        "name_en": "Target y+",
        "plain": "y+ is a dimensionless wall distance: how many viscous lengths nu/u_tau separate a location from the wall. There is no universally best target y+; it must match the near-wall turbulence model, wall treatment and meshing strategy. This module never chooses target y+ silently.",
        "example": "Wall-resolved comparison example y+ = 1; wall-function comparison values y+ = 30, 50, 100 (level examples only, to be confirmed by the user/model, not recommended defaults).",
        "common_reference": "Wall-resolved low-Re models / resolving the viscous sublayer often start around y+ about 1 or lower. Wall functions/high-Re models commonly start around 30-50, with some models/sources quoting 30-100 or higher. The buffer layer (about 5-30) is usually not a recommended wall-function target. Follow the actual model and solver documentation.",
        "user_confirmation_required": True,
        "confirm_guidance": "First ask the intended use and model: wall-resolved or wall-function? Which turbulence model, wall treatment and solver version? Explain the relevant candidate levels, get user confirmation, and only then pass target_y_plus. Never present 1 or 30 as a universal answer.",
        "constraints": "Finite real number with target_y_plus > 0; dimensionless. Unusual values only produce an advisory warning, not a hard cap.",
        "target_levels": {
            "wall_resolved": {
                "label": "Wall-resolved (low-Re RANS / resolve viscous sublayer, LES/DES, etc.)",
                "typical_y_plus": "About 1 or lower",
                "note": "Common starting point, not an absolute rule; confirm the selected model/solver documentation.",
            },
            "wall_function": {
                "label": "Wall functions / high-Re RANS",
                "typical_y_plus": "About 30-50; some models/sources quote 30-100 or higher",
                "note": "Place target y+ in the log-law range appropriate for the chosen model; do not assert '30 is always right'.",
            },
            "buffer_layer": {
                "label": "Buffer layer (about 5-30)",
                "typical_y_plus": "Usually not a recommended wall-function target",
                "note": "Refinement or enhanced wall treatment depends on the model; ask/check documentation.",
            },
            "rule": "No silent default: omitted target_y_plus returns needs_input, never a number.",
        },
    },
    "correlation": {
        "api_parameter": "correlation",
        "cli_option": "--correlation",
        "symbol": "Cf(Re)",
        "unit": "selection (correlation id)",
        "required": False,
        "has_default": True,
        "default": DEFAULT_CORRELATION,
        "name": "Flat-plate skin-friction correlation",
        "name_zh": "平板摩阻关联式",
        "name_en": "Flat-plate skin-friction correlation",
        "plain": "Determines how local skin friction Cf is estimated from Re, hence u_tau and wall distance. Default schlichting_local is the effective CFD Online JS / CFD-Wiki Schlichting local formula; all others are explicit opt-ins. Every formula is an incompressible, smooth, zero-pressure-gradient, constant-property flat-plate estimate, not a guarantee for a real configuration.",
        "example": "Default reproduces CFD Online's Schlichting local formula; white_0026 (alias cadence_white_026) for Cadence comparison; schlichting_gersten_0058 (alias simscale_0058) for SimScale's single-wall-distance comparison; laminar_blasius only when the user explicitly chooses a laminar estimate; schultz_grunov_0370 is an advanced comparison option.",
        "common_reference": "At the baseline input the public correlations move single wall distance only within about 6.87-7.79 um (about 13% spread), while a wrong flow regime changes it by about 2x and the x1/x2 convention changes it by 2x. Confirm regime and convention before debating last digits of a correlation.",
        "user_confirmation_required": False,
        "confirm_guidance": "If unspecified, default Schlichting is an explainable engineering starting point, but state its fully turbulent flat-plate assumption. If estimated Re < 5e5, ask the user whether the case is laminar or transitional/turbulent before explicitly choosing laminar_blasius or accepting a flagged extrapolation. Do not blindly apply the default turbulent formula at low Re.",
        "constraints": "Allowed ids: schlichting_local (default), white_0026 (alias cadence_white_026), schlichting_gersten_0058 (alias simscale_0058), schultz_grunov_0370, laminar_blasius.",
        "options": list(CORRELATION_IDS),
    },
    "target_location": {
        "api_parameter": "target_location (alias parameter convention; value alias cell_center_first_layer)",
        "cli_option": "--target-location (alias --convention)",
        "symbol": "height_factor",
        "unit": "convention (dimensionless factor 1 or 2)",
        "required": False,
        "has_default": True,
        "default": DEFAULT_TARGET_LOCATION,
        "name": "Length convention / target-location definition",
        "name_zh": "长度约定 / 目标位置口径",
        "name_en": "Length convention / target location",
        "plain": "Strictly distinguish the physical wall distance to the target y+ location from the first-cell height. wall_distance is the single wall distance (CFD Online/Cadence convention); cell_centroid assumes target y+ is at the first-cell centroid, so the approximate first-cell height is twice the single distance (SimScale display convention). Results always give wall_distance_m and a separate first_cell_height_m with its height_factor.",
        "example": "Use default wall_distance to match CFD Online/Cadence single spacing; to reproduce SimScale's displayed 1.5530e-5 m (baseline y+=1), use correlation=schlichting_gersten_0058 (alias simscale_0058) with target_location=cell_centroid (height_factor=2), or pass convention=cell_center_first_layer.",
        "common_reference": "Default is wall_distance (height_factor=1.0). Choose cell_centroid (height_factor=2.0) only when the approximate 'first-cell centroid reaches target y+' convention is explicitly wanted. For node/wall-based definitions or large growth, x2 is only an approximation; verify the mesh-tool definition.",
        "user_confirmation_required": True,
        "confirm_guidance": "Ask whether the user/mesh tool needs wall distance or first-cell height, and whether target y+ is defined at the cell centroid, node or wall. Explain the x1/x2 distinction and assumptions before choosing; never subtract a x2 number from another tool's x1 number and attribute the difference to a correlation.",
        "constraints": "Allowed values: wall_distance (default, 1x), cell_centroid (2x). Alias cell_center_first_layer normalises to cell_centroid; conflicting target_location and convention values return invalid_input.",
        "options": {
            "wall_distance": {
                "height_factor": 1.0,
                "label": "Single wall distance (default; physical distance from wall to target y+ location)",
                "note": "first_cell_height_m = wall_distance_m; actual first-cell height need not equal that wall distance.",
            },
            "cell_centroid": {
                "height_factor": 2.0,
                "label": "Approximate first-cell height when target y+ is at the first-cell centroid (alias convention=cell_center_first_layer)",
                "note": "first_cell_height_m = 2*wall_distance_m; assumes the first-cell centroid is about half a cell height from the wall (matches SimScale page x2), an approximation not a guarantee for every mesh.",
            },
        },
    },
    "growth_ratio": {
        "api_parameter": "growth_ratio",
        "cli_option": "--growth",
        "symbol": "g",
        "unit": "dimensionless (adjacent layer thickness ratio, >1)",
        "required": False,
        "has_default": True,
        "default": DEFAULT_GROWTH_RATIO,
        "name": "Prism-layer growth ratio (engineering option, default 1.2)",
        "name_zh": "棱柱层增长率",
        "name_en": "Prism-layer growth ratio",
        "plain": "How much thicker each next prism layer is: h_i = h_1 * g^(i-1). Values around 1.1-1.2 are common. Too close to 1 increases layer count/cost; too large (the cchihin README warns g > ~1.3) may reduce boundary-layer resolution and create adjacent-cell jumps.",
        "example": "Default 1.2 is a common option in the cited open-source implementations and heuristic; 1.1 (slower growth) or 1.25-1.5 (values >1.3 get a warning) are also possible. Confirm the final choice with the user/mesh strategy; it is not a unique standard.",
        "common_reference": "Allowed range 1 < g <= 1.5; default 1.2; g > 1.3 warns; 1 < g < 1.05 also notes slow growth may increase layers/cost. g <= 1 or g > 1.5 is rejected.",
        "user_confirmation_required": False,
        "confirm_guidance": "Focus on growth ratio when stack thickness/prism geometry is wanted. If default 1.2 is used without asking, describe it as an engineering assumption; consider source='assumed_default' to keep the unconfirmed warning visible.",
        "constraints": "Finite real number with 1.0 < growth_ratio <= 1.5; bool/strings/NaN/Inf/null rejected. Values >1.3 warn but remain valid up to 1.5.",
    },
    "estimate_layers": {
        "api_parameter": "estimate_layers",
        "cli_option": "--estimate-layers",
        "symbol": "n_est",
        "unit": "boolean switch (default false)",
        "required": False,
        "has_default": True,
        "default": False,
        "name": "Enable cchihin layer-count heuristic",
        "name_zh": "启用层数/总厚启发式估算",
        "name_en": "Enable cchihin layer-count heuristic",
        "plain": "Off by default. When enabled, uses the reproducible cchihin/yPlusCalculator README heuristic to estimate geometric layers and total thickness to delta99: delta=0.37*L/Re^0.2, n_cont=ln(delta*(g-1)/y1+1)/ln(g), n=ceil(n_cont), total=y1*(g^n-1)/(g-1), where y1 is the single wall_distance_m. It is a heuristic from a personal open-source project, not a standard answer, not a required layer count, and does not certify mesh quality or wall-function suitability.",
        "example": "Enable only to see 'how many geometric layers from single wall distance y1 would reach delta99 at g=1.2?'; keep false when only y+/wall distance is needed.",
        "common_reference": "The heuristic assumes a turbulent flat plate with delta about 0.37*L/Re^0.2 and cannot be mixed with laminar_blasius. For the baseline Schlichting case at y+=1, g=1.2 it gives about 34 layers and 18.49 mm total thickness - a heuristic result, not a code requirement.",
        "user_confirmation_required": False,
        "confirm_guidance": "Ask whether layer count/total thickness is actually needed or just the first-layer height. If enabled, emphasise the heuristic and that total thickness uses single wall_distance_m as y1, even when height_factor=2.",
        "constraints": "Must be a bool (not a string/number); mutually exclusive with explicit layer_count; returns invalid_input with laminar_blasius.",
    },
    "layer_count": {
        "api_parameter": "layer_count",
        "cli_option": "--layers",
        "symbol": "n",
        "unit": "layer count (dimensionless integer)",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "Explicit prism-layer count (optional, for total thickness/coverage hint)",
        "name_zh": "显式棱柱层数",
        "name_en": "Explicit prism-layer count",
        "plain": "If you have already chosen a layer count, pass it explicitly. The module sums the geometric series with single wall_distance_m as y1 and growth g, and compares the total stack with the delta99 estimate for a coverage hint. It is a user choice, not a layer count recommended as mandatory by this module; mutually exclusive with estimate_layers=true.",
        "example": "For example an explicit n=10 with g=1.2. If the user has not chosen a layer count, it is better to omit the stack estimate than to claim '34 layers are mandatory'.",
        "common_reference": "Valid integer 1..500; practical prism-layer counts depend on strategy/thickness/solver (the cchihin heuristic gives about 34 for the baseline, not a standard). Total stack uses single wall_distance_m, never the x2 first_cell_height_m; under-coverage is only a geometric hint, not a claim that prisms must fill delta99.",
        "user_confirmation_required": False,
        "confirm_guidance": "Ask whether the user has a specified layer count/mesh strategy; explicit count and heuristic estimation are alternatives. If they only want a suggestion, use estimate_layers=true and explain its heuristic source.",
        "constraints": "Strict positive integer (10.0, strings and bool rejected), 1 <= layer_count <= 500; cannot be combined with estimate_layers=true.",
    },
    "source": {
        "api_parameter": "source",
        "cli_option": "--source",
        "symbol": "provenance",
        "unit": "enum string",
        "required": False,
        "has_default": True,
        "default": "unspecified",
        "name": "Input provenance / confirmation declaration",
        "name_zh": "输入来源/确认状态声明",
        "name_en": "Input provenance / confirmation declaration",
        "plain": "Declared by the caller to record whether inputs/options were confirmed with the user. Default is unspecified and never fakes confirmation: pass user_confirmed only after the user has explicitly confirmed properties, target y+ and options; pass assumed_default for temporary typical-air/engineering defaults (a warning is emitted); otherwise leave unspecified. The module records the caller's declaration and cannot independently verify the confirmation process.",
        "example": "After the user confirms 20 C air at 1.205/1.82e-5 and y+=1, pass --source user_confirmed. If 1.225/1.8e-5 are only being tried temporarily before asking the user, pass assumed_default so the unconfirmed warning remains.",
        "common_reference": "Allowed values: unspecified (default), assumed_default, user_confirmed. Never automatically set user_confirmed just because a default/demo value was used.",
        "user_confirmation_required": False,
        "confirm_guidance": "Check whether the user actually confirmed properties, target y+ and key options; only then pass user_confirmed. If a suggested_defaults candidate was used without asking the user, pass assumed_default or complete the confirmation first.",
        "constraints": "Allowed enum strings: unspecified, assumed_default, user_confirmed; anything else returns invalid_input (None is treated as unspecified).",
        "options": ["unspecified", "assumed_default", "user_confirmed"],
    },
    "assumptions": {
        "api_parameter": "assumptions",
        "cli_option": "--assume (repeatable)",
        "symbol": "notes",
        "unit": "string or list of strings",
        "required": False,
        "has_default": False,
        "default": None,
        "name": "Caller-supplied assumption notes (echoed verbatim)",
        "name_zh": "调用方附加假设",
        "name_en": "Caller-supplied assumption notes",
        "plain": "Optional caller notes, e.g. 'properties taken from the user-supplied 25 C air table' or 'reference-station initial estimate only'. They are echoed only; they do not change the formulas or replace the default assumptions.",
        "example": "For example assumptions=[\"properties from the user-supplied 25 C air table\"] or a single string.",
        "common_reference": "Optional; a string or list of strings. Non-string elements return invalid_input.",
        "user_confirmation_required": False,
        "confirm_guidance": "Record any special operating condition/limitation stated by the user here so later review keeps the context.",
        "constraints": "None, a string, or a list/tuple of strings; other types or non-string elements return invalid_input.",
    },
}


def _build_guide(lang: str) -> dict[str, Any]:
    if lang == "zh":
        return {
            "language": "zh",
            "title": "边界层 Y+ 平板初估计算器：输入指南",
            "scope_statement": (
                "适用场景：外流、不可压、光滑平板、零压力梯度、常物性、默认全湍流的边界层"
                "网格初估（膜状边界层平板模型）。不适用于把同一默认式硬套到可压缩高速、"
                "强压力梯度、分离、粗糙壁、壁面传热/变物性、旋转/曲率、多相、翼尖/后缘/"
                "尾迹或内流管流；这些情况应改用相应边界层/求解器方法并验证。"
            ),
            "cfd_tools_note": (
                "调研未能核实一个可访问的、名为 'CFD Tools' 的 Y+ 计算器站点（cfdtools.com "
                "是 DHCAE Tools 公司站，无 Y+ 工具）。本模块不把任何公式归因于该名称；"
                "已核实来源为 CFD Online、Cadence Fidelity、SimScale，以及经典层流式与"
                " cchihin 开源层数启发式。"
            ),
            "authority_note": (
                "公开计算器/平板关联式只是可追溯的工程起点，不是对用户真实翼型、带翼弹体、"
                "管道或可压缩外流的验证结论。真实外流沿物面局部 u_tau 和边界层状态变化，"
                "不存在全机唯一 y+；本工具的结果只对应给定 U、L 的平板参考位置。核查未发现"
                "任何论文支持“Y+ 计算器普遍权威”或一个目标通吃所有模型；壁面解析约 y+≈1、"
                "壁面函数约 30–50 只是常见工程实践而非普适规范（Menter 1994 只是 SST 来源，"
                "其公开摘要并未规定 y+≈1）；近壁处理敏感性和 y1+ 有效范围研究（Choi & Kim "
                "2010；Park & Lee 2018，均为摘要级、未读全文）支持的是求解后检查 y+ 分布、"
                "近壁网格/壁面处理一致性与网格无关性。"
            ),
            "inputs": copy.deepcopy(_ZH_INPUTS),
            "target_y_plus_summary": (
                "先确定用途/湍流模型，再选目标 y+：壁面解析常用约 1 或更低；壁面函数常用"
                "约 30–50（部分模型/资料 30–100 或更高）；约 5–30 的缓冲层通常需特别确认。"
                "以上都不是绝对规则，必须核对具体求解器/模型文档并由用户/模型确认；"
                "本模块不设静默目标 y+ 默认。"
            ),
            "typical_air_reference": {
                "status": "candidate_only_not_auto_applied",
                "statement": (
                    "以下只是可向用户展示的典型空气候选，用于科普和商量，不是本模块默认值，"
                    "也不是唯一标准。空气物性随温度、压力/高度、湿度变化；来源页面默认值"
                    "也彼此不同。必须展示具体 rho/mu（及换算的 nu）、来源与工况，由用户按"
                    "实际温度/高度确认，或提供自己的物性表值。"
                ),
                "candidates": _air_candidates("zh"),
            },
            "suggested_engineering_options": {
                "status": "candidate_only_not_auto_applied",
                "correlation": DEFAULT_CORRELATION,
                "target_location": DEFAULT_TARGET_LOCATION,
                "growth_ratio": DEFAULT_GROWTH_RATIO,
                "estimate_layers": False,
                "target_y_plus": None,
                "note": (
                    "工程选项默认/候选仍需在输出中明示；目标 y+ 无静默默认。若未向用户确认"
                    "而采用候选空气或默认选项，调用方应传 source='assumed_default'（结果带"
                    "警告），不能伪称 user_confirmed。"
                ),
            },
            "workflow": [
                "先问用途/湍流模型/壁面处理（壁面解析还是壁面函数），据此与用户/模型确认目标 y+，不要静默选择。",
                "再收集 U、L、rho、mu（或互斥的 nu）的数值、单位与来源；解释 L 是局部平板位置 x 而不是任意机长/直径。",
                "如用户想要“空气默认”，展示典型空气候选的具体数值并请其按实际温度/高度确认；不把候选自动填成用户已确认。",
                "按需确认关联式（默认 Schlichting 局部式）、长度约定 wall_distance(1×) 还是 cell_centroid(2×)、增长率或是否要层数启发式估算。",
                "调用 estimate_boundary_layer(...)，回显 inputs、results、validity、assumptions、warnings、provenance；低 Re/高 Ma/过渡带等要明确解释警告。",
                "解释 wall_distance_m 与 first_cell_height_m（含 height_factor）的区别，并说明这只是网格初值；求解后检查壁面 y+ 分布、边界层内层数/增长率/网格质量与网格收敛。",
                "若采用临时假设默认值，传 source='assumed_default' 并保留未确认警告；用户实际确认后才传 source='user_confirmed'。",
            ],
            "units_and_conventions": {
                "canonical_si": "U [m/s]、L [m]、rho [kg/m^3]、mu [Pa*s = kg/(m*s)]、nu [m^2/s]、growth_ratio 与 y+ 无量纲。",
                "conversion_note": "本模块只收 SI；用户若给 km/h、mm、cSt 等，由调用方先换算并在向用户复述时带上单位。",
                "yplus_definition": "y+ = y*u_tau/nu；u_tau=sqrt(tau_w/rho)=U*sqrt(Cf/2)；wall_distance_m=y+*nu/u_tau=y+*mu/(rho*u_tau)。",
                "first_cell_height": "first_cell_height_m = height_factor*wall_distance_m；height_factor=1.0（wall_distance，默认）或 2.0（cell_centroid/cell_center_first_layer，近似第一层单元中心达标）。",
                "layer_stack": "总厚启发式按单倍 wall_distance_m 作为 y1；不使用 ×2 first_cell_height_m 混算。",
            },
            "api_usage_example": (
                "estimate_boundary_layer(velocity_m_s=50, characteristic_length_m=1.0, "
                "density_kg_m3=1.225, dynamic_viscosity_pa_s=1.8e-5, target_y_plus=1, "
                "growth_ratio=1.2, estimate_layers=True, source='assumed_default')"
            ),
            "reference_pointer": (
                "详细公式常数、适用范围、证据分级与引用见 describe_correlations('zh') / "
                "CORRELATIONS / REFERENCES；其中 White 5th ed. p.467 与 0.058 教材原文归属、"
                "Schlichting 9th ed. 具体页码/式号、若干论文全文均为未核实/二手项。"
            ),
        }
    return {
        "language": "en",
        "title": "Flat-plate boundary-layer Y+ estimator: input guide",
        "scope_statement": (
            "Intended scope: external-flow, incompressible, smooth flat-plate, zero-pressure-"
            "gradient, constant-property boundary-layer initial estimates (default fully "
            "turbulent). Do not force this model onto compressible high-speed flow, strong "
            "pressure gradients, separation, rough walls, wall heat transfer/variable "
            "properties, rotation/curvature, multiphase flow, wingtips/aft bodies/wakes or "
            "internal pipe flow; use appropriate boundary-layer/solver methods and verify."
        ),
        "cfd_tools_note": (
            "The research could not verify an accessible Y+ calculator site named 'CFD Tools' "
            "(cfdtools.com is DHCAE Tools' company site without a Y+ calculator). No formula "
            "here is attributed to that name. Verified sources are CFD Online, Cadence "
            "Fidelity, SimScale, plus the classical laminar relation and cchihin's open-source "
            "layer-count heuristic."
        ),
        "authority_note": (
            "Public calculators and flat-plate correlations are traceable engineering starting "
            "points, not validation of a real airfoil, winged projectile, pipe or compressible "
            "external flow. Local u_tau and boundary-layer state vary over a real surface, so "
            "there is no single whole-vehicle y+. Results correspond only to a flat-plate "
            "reference station with the supplied U and L. The review found no paper supporting "
            "'Y+ calculators are universally authoritative' or one target for every model; "
            "wall-resolved y+ about 1 and wall-function 30-50 are common engineering practice, "
            "not universal rules (Menter 1994 is SST provenance only; its public abstract "
            "does not prescribe y+ about 1). Near-wall sensitivity/effective-range studies "
            "(Choi & Kim 2010; Park & Lee 2018, abstract-level only, full texts not read) "
            "support post-solve y+ distribution, near-wall treatment consistency and grid-"
            "independence checks."
        ),
        "inputs": copy.deepcopy(_EN_INPUTS),
        "target_y_plus_summary": (
            "First establish intended use/turbulence model, then choose target y+: wall-resolved "
            "starting values are commonly about y+ 1 or lower; wall functions commonly start "
            "around 30-50 (some models/sources 30-100 or higher); the buffer layer about 5-30 "
            "needs special confirmation. None of these is an absolute rule: confirm the actual "
            "model/solver documentation and the user's/model's choice. No silent target-y+ "
            "default is set."
        ),
        "typical_air_reference": {
            "status": "candidate_only_not_auto_applied",
            "statement": (
                "These are typical air candidates to explain and discuss with the user, not "
                "defaults applied by this module and not a unique standard. Air properties vary "
                "with temperature, pressure/altitude and humidity; public page defaults also "
                "differ. Show the exact rho/mu (and derived nu), source and context, and ask the "
                "user to confirm against actual conditions or provide property-table values."
            ),
            "candidates": _air_candidates("en"),
        },
        "suggested_engineering_options": {
            "status": "candidate_only_not_auto_applied",
            "correlation": DEFAULT_CORRELATION,
            "target_location": DEFAULT_TARGET_LOCATION,
            "growth_ratio": DEFAULT_GROWTH_RATIO,
            "estimate_layers": False,
            "target_y_plus": None,
            "note": (
                "Engineering option defaults/candidates must still be echoed. There is no "
                "silent target-y+ default. If air candidates or default options are used "
                "without user confirmation, pass source='assumed_default' (warning retained); "
                "do not claim user_confirmed."
            ),
        },
        "workflow": [
            "Ask intended use/turbulence model/wall treatment (wall-resolved or wall-function) and confirm target y+ with the user/model; never choose it silently.",
            "Collect U, L, rho, mu (or the mutually exclusive nu) with values, units and provenance. Explain that L is the local flat-plate location x, not an arbitrary vehicle length/diameter.",
            "If the user wants 'air defaults', show specific typical-air candidates and ask for confirmation for actual temperature/altitude; never treat a candidate as user-confirmed automatically.",
            "Confirm correlation (default Schlichting local), length convention wall_distance (1x) vs cell_centroid (2x), growth ratio and whether any layer heuristic is wanted.",
            "Call estimate_boundary_layer(...) and report inputs, results, validity, assumptions, warnings and provenance. Clearly explain low-Re, transitional and high-Mach warnings.",
            "Explain wall_distance_m versus first_cell_height_m (including height_factor). State that this is a mesh initial estimate; afterwards check the solved wall y+ distribution, near-wall layer count/growth/mesh quality and grid convergence.",
            "For temporary assumed defaults, pass source='assumed_default' and retain the unconfirmed warning. Pass source='user_confirmed' only after actual user confirmation.",
        ],
        "units_and_conventions": {
            "canonical_si": "U [m/s], L [m], rho [kg/m^3], mu [Pa*s = kg/(m*s)], nu [m^2/s], growth_ratio and y+ dimensionless.",
            "conversion_note": "Only SI inputs are accepted; callers convert from km/h, mm, cSt, etc. and restate units when confirming with the user.",
            "yplus_definition": "y+ = y*u_tau/nu; u_tau=sqrt(tau_w/rho)=U*sqrt(Cf/2); wall_distance_m=y+*nu/u_tau=y+*mu/(rho*u_tau).",
            "first_cell_height": "first_cell_height_m = height_factor*wall_distance_m; height_factor=1.0 for wall_distance (default) or 2.0 for cell_centroid/cell_center_first_layer (approximate centroid target).",
            "layer_stack": "The layer-stack heuristic uses single wall_distance_m as y1; it never mixes in the x2 first_cell_height_m.",
        },
        "api_usage_example": (
            "estimate_boundary_layer(velocity_m_s=50, characteristic_length_m=1.0, "
            "density_kg_m3=1.225, dynamic_viscosity_pa_s=1.8e-5, target_y_plus=1, "
            "growth_ratio=1.2, estimate_layers=True, source='assumed_default')"
        ),
        "reference_pointer": (
            "For constants, scope, evidence grading and citations see "
            "describe_correlations('en') / CORRELATIONS / REFERENCES. White 5th ed. p.467 "
            "and any textbook-original attribution of 0.058, the Schlichting 9th-edition "
            "page/equation, and several paper full texts remain secondhand/unverified items."
        ),
    }


INPUT_GUIDE: dict[str, dict[str, Any]] = {
    "zh": _build_guide("zh"),
    "en": _build_guide("en"),
}


def describe_inputs(lang: str = "zh") -> dict[str, Any]:
    """Return a fresh copy of the bilingual input guide for one language.

    The guide is reference data for an LLM/dialogue layer: it explains every input in
    plain language, units, examples, typical air candidates (never auto-applied) and
    which fields must be confirmed with the user/model. It performs no calculation.
    """
    if lang not in INPUT_GUIDE:
        raise ValueError("lang must be 'zh' or 'en'")
    return copy.deepcopy(INPUT_GUIDE[lang])


# ---------------------------------------------------------------------------
# Validation / response helpers
# ---------------------------------------------------------------------------


def _safe_repr(value: Any) -> str:
    try:
        text = repr(value)
    except Exception:  # pragma: no cover - defensive against hostile __repr__
        text = "<unrepresentable>"
    return text if len(text) <= 160 else text[:157] + "..."


def _err(
    field: str,
    code: str,
    message_zh: str,
    message_en: str,
    received: Any = _UNSET,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "field": field,
        "code": code,
        "message": message_zh,
        "message_zh": message_zh,
        "message_en": message_en,
    }
    if received is not _UNSET:
        row["received_repr"] = _safe_repr(received)
    return row


def _warn(
    code: str,
    severity: str,
    message_zh: str,
    message_en: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message_zh,
        "message_zh": message_zh,
        "message_en": message_en,
    }


def _is_missing(value: Any) -> bool:
    return value is _UNSET or value is None


def _parse_finite_real(value: Any) -> tuple[float | None, bool]:
    """Return (float, valid_type_and_finite). Reject bool, str, NaN, Inf, complex."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None, False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, False
    if not math.isfinite(number):
        return None, False
    return number, True


def _missing_requirement(field: str) -> dict[str, Any]:
    zh = _ZH_INPUTS[field]
    en = _EN_INPUTS[field]
    row: dict[str, Any] = {
        "field": field,
        "cli_option": zh["cli_option"],
        "symbol": zh["symbol"],
        "unit": zh["unit"],
        "name_zh": zh["name_zh"],
        "name_en": zh["name_en"],
        "meaning_zh": zh["plain"],
        "meaning_en": en["plain"],
        "example_zh": zh["example"],
        "example_en": en["example"],
        "user_confirmation_required": zh["user_confirmation_required"],
        "silent_default_applied": False,
    }
    if field == "dynamic_viscosity_pa_s":
        row["alternative_field"] = "kinematic_viscosity_m2_s"
        row["alternative_note_zh"] = (
            "也可改为提供运动黏度 kinematic_viscosity_m2_s（单位 m^2/s），"
            "与动力黏度二选一；仍需 rho。"
        )
        row["alternative_note_en"] = (
            "Alternatively provide kinematic_viscosity_m2_s [m^2/s] instead; "
            "supply only one of mu/nu; rho is still required."
        )
    if field == "target_y_plus":
        row["target_levels"] = copy.deepcopy(zh["target_levels"])
    return row


def _invalid_input_response(
    errors: list[dict[str, Any]],
    missing_fields: Sequence[str] = (),
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "invalid_input",
        "message": "输入无效，未执行计算；请按 errors 中的字段、原因与接收值修正后重试。",
        "errors": errors,
        "error_codes": [e["code"] for e in errors],
        "hint": "可运行 python -m cfdautopipe.boundary_layer_yplus --explain 查看输入含义、单位与示例。",
    }
    missing = [
        f for f in INPUT_FIELDS_ORDER if f in set(missing_fields)
    ] + [f for f in dict.fromkeys(missing_fields) if f not in INPUT_FIELDS_ORDER]
    if missing:
        response["missing_inputs"] = missing
        response["missing_requirements"] = [
            _missing_requirement(field) for field in missing
        ]
    return response


def _needs_input_response(missing_fields: Sequence[str]) -> dict[str, Any]:
    missing = [
        f for f in INPUT_FIELDS_ORDER if f in set(missing_fields)
    ] + [f for f in dict.fromkeys(missing_fields) if f not in INPUT_FIELDS_ORDER]
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "needs_input",
        "message": (
            "缺少必需输入："
            + "、".join(missing)
            + "。本模块不会静默套用目标 y+ 或物性默认值；请按 missing_requirements "
            "补充（均为 SI 单位），或向用户展示候选值并确认后重试。"
        ),
        "missing_inputs": missing,
        "missing_requirements": [
            _missing_requirement(field) for field in missing
        ],
        "suggestion_note": (
            "典型空气物性仅在 suggested_defaults()/describe_inputs() 中作为候选参考，"
            "必须展示给用户并按实际温度/高度/压力确认后才能采用；不得自动填成 user_confirmed。"
        ),
        "hint": "可运行 python -m cfdautopipe.boundary_layer_yplus --explain 查看完整输入说明。",
    }


def _normalise_location(raw: Any) -> tuple[str | None, float | None]:
    if not isinstance(raw, str):
        return None, None
    canonical = (
        raw
        if raw in TARGET_LOCATION_HEIGHT_FACTOR
        else TARGET_LOCATION_ALIASES.get(raw)
    )
    if canonical is None:
        return None, None
    return canonical, TARGET_LOCATION_HEIGHT_FACTOR[canonical]


# ---------------------------------------------------------------------------
# Physics / correlation helpers
# ---------------------------------------------------------------------------


def _regime_for_re(re: float) -> str:
    if re < RE_LAMINAR_MAX:
        return "laminar"
    if re < RE_TRANSITION_END:
        return "transitional"
    return "turbulent"


def _cf_for_correlation(correlation_id: str, re: float) -> float:
    """Evaluate Cf for a canonical id; raise ValueError if undefined/non-finite."""
    if correlation_id == "schlichting_local":
        base = 2.0 * math.log10(re) - 0.65
        if not math.isfinite(base) or base <= 0.0:
            raise ValueError("Schlichting base 2*log10(Re)-0.65 must be positive")
        cf = base ** (-2.3)
    elif correlation_id == "white_0026":
        cf = 0.026 * (re ** (-1.0 / 7.0))
    elif correlation_id == "schlichting_gersten_0058":
        cf = 0.058 * (re ** (-0.2))
    elif correlation_id == "schultz_grunov_0370":
        log_re = math.log10(re)
        if not math.isfinite(log_re) or log_re <= 0.0:
            raise ValueError("Schultz-Grunov log10(Re) must be positive")
        cf = 0.370 * (log_re ** (-2.584))
    elif correlation_id == "laminar_blasius":
        cf = 0.664 / math.sqrt(re)
    else:
        raise ValueError(f"unknown correlation id: {correlation_id!r}")
    if not math.isfinite(cf) or cf <= 0.0:
        raise ValueError("Cf is not finite and positive")
    return cf


def _assess_validity(
    re: float,
    u_inf: float,
    correlation_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    info = CORRELATIONS[correlation_id]
    assumed = info["assumed_regime"]
    regime = _regime_for_re(re)
    warnings: list[dict[str, Any]] = []
    out_reasons: list[str] = []
    caution_transitional = False

    def mark_out(code: str) -> None:
        if code not in out_reasons:
            out_reasons.append(code)

    if re < RE_VERY_LOW:
        mark_out("very_low_reynolds_number")
        warnings.append(
            _warn(
                "very_low_reynolds_number",
                "warning",
                (
                    f"Re_L={re:.6g} < 1e4：极低雷诺数，薄边界层和常用平板摩阻关联的"
                    "前提明显变弱；结果仅作数量级外推，不是合格初值。"
                ),
                (
                    f"Re_L={re:.6g} < 1e4: very low Reynolds number; thin-boundary-layer "
                    "and flat-plate correlation assumptions are weak. Order-of-magnitude "
                    "extrapolation only, not a qualified initial estimate."
                ),
            )
        )

    if re < RE_LAMINAR_MAX:
        if assumed == "turbulent":
            mark_out("low_reynolds_turbulent_mismatch")
            warnings.append(
                _warn(
                    "low_reynolds_turbulent_mismatch",
                    "warning",
                    (
                        f"Re_L={re:.6g} < 5e5（常用层流/转捩工程阈值），但所选关联式 "
                        f"{correlation_id} 假定全湍流。湍流式会给出偏小约 2 倍的壁面距离"
                        "（该 Re 下仅可作公式对照），不能作为合格初值；请先确认流态，"
                        "层流平板可在用户确认后显式选择 laminar_blasius。"
                    ),
                    (
                        f"Re_L={re:.6g} < 5e5 (common engineering laminar/transition "
                        f"threshold), but correlation {correlation_id} assumes fully "
                        "turbulent flow. It can underpredict wall distance by roughly 2x "
                        "there; this is formula comparison only, not a qualified estimate. "
                        "Confirm the regime; for a laminar flat plate explicitly choose "
                        "laminar_blasius after user confirmation."
                    ),
                )
            )
    elif re < RE_TRANSITION_END:
        if assumed == "laminar":
            mark_out("transitional_regime_laminar_mismatch")
            warnings.append(
                _warn(
                    "transitional_regime_sensitivity",
                    "warning",
                    (
                        f"Re_L={re:.6g} 位于过渡带（5e5 <= Re_L < 1e6）：所选 Blasius "
                        "层流局部式通常仅用于 Re_x 小于约 5e5 的层流平板；过渡区可能已"
                        "转捩，层流结果仅作公式对照，不是合格初值。请与用户/模型确认流态。"
                    ),
                    (
                        f"Re_L={re:.6g} is in the transitional band (5e5 <= Re_L < 1e6): "
                        "the Blasius laminar local relation is intended only up to about "
                        "Re_x=5e5. Transition may already occur; formula comparison only, "
                        "not a qualified estimate. Confirm the regime with the user/model."
                    ),
                )
            )
        else:
            caution_transitional = True
            warnings.append(
                _warn(
                    "transitional_regime_sensitivity",
                    "warning",
                    (
                        f"Re_L={re:.6g} 位于过渡带（5e5 <= Re_L < 1e6）：所选湍流关联式 "
                        f"{correlation_id} 假定全湍流；实际转捩起点/长度受来流湍流度、"
                        "表面粗糙度、压力梯度、前缘扰动等影响。该估算需与用户/模型确认"
                        "并谨慎使用，不能当作完全发展湍流的合格初值。"
                    ),
                    (
                        f"Re_L={re:.6g} is in the transitional band (5e5 <= Re_L < 1e6): "
                        f"correlation {correlation_id} assumes fully turbulent flow. "
                        "Actual transition onset/length depends on freestream turbulence, "
                        "roughness, pressure gradient and leading-edge disturbances. Treat "
                        "as a cautionary estimate needing user/model confirmation."
                    ),
                )
            )
    else:
        if assumed == "laminar":
            mark_out("laminar_correlation_out_of_range")
            warnings.append(
                _warn(
                    "laminar_correlation_out_of_range",
                    "warning",
                    (
                        f"Re_L={re:.6g} >= 1e6（湍流区），所选 Blasius 层流局部式仅适用于"
                        " Re_x 小于约 5e5 的层流平板；结果仅作公式对照/外推，不能作为"
                        "合格初值。请改用适合湍流工况的关联式并确认流态。"
                    ),
                    (
                        f"Re_L={re:.6g} >= 1e6 (turbulent regime): the Blasius laminar "
                        "local relation applies only below about Re_x=5e5. Formula "
                        "comparison/extrapolation only; choose a turbulent correlation "
                        "and confirm the regime."
                    ),
                )
            )

    if correlation_id == "schlichting_local" and re >= SCHLICHTING_RE_MAX_EXCLUSIVE:
        mark_out("schlichting_re_above_1e9")
        warnings.append(
            _warn(
                "schlichting_re_above_1e9",
                "warning",
                (
                    f"Re_L={re:.6g} >= 1e9：所选 Schlichting 局部式来源（CFD Online / "
                    "CFD-Wiki）写明适用于 Re < 1e9；已超出声明范围，数值仅作外推参考，"
                    "不是合格初值。"
                ),
                (
                    f"Re_L={re:.6g} >= 1e9: the selected Schlichting local formula's "
                    "sources (CFD Online / CFD-Wiki) state Re < 1e9. This is outside the "
                    "stated range; extrapolation reference only, not a qualified estimate."
                ),
            )
        )

    if info["re_range_undeclared"]:
        warnings.append(
            _warn(
                "correlation_reynolds_range_not_declared",
                "warning",
                (
                    f"所选关联式 {correlation_id} 的来源页面未声明 Re 适用上下限；"
                    "本结果只表示按该经验式得到的平板估算，不表示落在已验证范围内"
                    "（本模块不人为编造其上下限）。"
                ),
                (
                    f"The source page for correlation {correlation_id} declares no Re "
                    "limits. This is an empirical flat-plate estimate only, not a claim "
                    "of being in a verified range; no bounds are invented here."
                ),
            )
        )
        if re > SCHLICHTING_RE_MAX_EXCLUSIVE:
            warnings.append(
                _warn(
                    "high_reynolds_extrapolation",
                    "warning",
                    (
                        f"Re_L={re:.6g} > 1e9：高雷诺数下所选经验式的外推不确定度增大，"
                        "且来源未声明适用上界；请谨慎使用并结合求解器/实验校核。"
                    ),
                    (
                        f"Re_L={re:.6g} > 1e9: high-Reynolds-number extrapolation of "
                        "this empirical correlation is more uncertain and its source "
                        "states no upper bound. Use cautiously and verify."
                    ),
                )
            )

    compressibility_triggered = u_inf > COMPRESSIBILITY_SPEED_GUARD_M_S
    if compressibility_triggered:
        mark_out("compressibility_extrapolation")
        warnings.append(
            _warn(
                "compressibility_extrapolation",
                "warning",
                (
                    f"U={u_inf:.6g} m/s > 100 m/s：对常温空气（声速约 340 m/s）可能已"
                    "接近或超过 Ma≈0.3；本模型按不可压、常物性平板处理，未含温度、"
                    "声速、壁温、激波与可压缩修正，高速结果仅作外推参考，不应作为"
                    "合格工程初值。请确认马赫数并改用可压缩边界层/求解器方法。"
                ),
                (
                    f"U={u_inf:.6g} m/s > 100 m/s: for room-temperature air (sound speed "
                    "about 340 m/s) Ma may approach/exceed 0.3. This model is "
                    "incompressible, constant-property flat plate and contains no "
                    "temperature, sound speed, wall-temperature, shock or compressibility "
                    "correction. High-speed output is extrapolation reference only, not "
                    "a qualified engineering initial estimate; confirm Mach and use a "
                    "compressible boundary-layer/solver method."
                ),
            )
        )

    if out_reasons:
        validity_status = "out_of_range"
    elif caution_transitional:
        validity_status = "caution_transitional"
    elif info["re_range_undeclared"]:
        validity_status = "estimate_only_no_stated_range"
    else:
        validity_status = "within_stated_range"

    re_notes = [
        (
            "流态阈值是低扰动光滑平板工程假设：Re_L < 5e5 判为层流区，5e5 <= Re_L < 1e6 "
            "判为过渡带，Re_L >= 1e6 判为湍流区；实际转捩受来流湍流度、粗糙度、压力梯度、"
            "前缘扰动等影响，这些阈值不是普适定律。"
        ),
        f"所选关联式 {correlation_id}：{info['formula']}；假定流态={assumed}；{info['source']['zh']}",
        f"关联式 Re 范围说明：{info['applicable_re']['zh']}",
    ]
    if out_reasons:
        re_notes.append("超范围/仅外推参考原因代码：" + ", ".join(out_reasons))
    if caution_transitional:
        re_notes.append("过渡带谨慎：数值需结合用户/模型确认，不能当作完全发展湍流的合格初值。")

    validity: dict[str, Any] = {
        "status": validity_status,
        "regime_detected": regime,
        "regime_thresholds": {
            "laminar": "Re_L < 5e5",
            "transitional": "5e5 <= Re_L < 1e6",
            "turbulent": "Re_L >= 1e6",
            "assumption_zh": "低扰动光滑平板工程阈值假设，不是普适转捩定律。",
            "assumption_en": "Engineering thresholds for a low-disturbance smooth flat plate, not a universal transition law.",
        },
        "correlation_id": correlation_id,
        "correlation_assumed_flow_regime": assumed,
        "correlation_re_range": info["applicable_re"]["zh"],
        "correlation_re_range_en": info["applicable_re"]["en"],
        "re_notes": re_notes,
        "out_of_range_reasons": list(out_reasons),
        "compressibility_screen": {
            "velocity_threshold_m_s": COMPRESSIBILITY_SPEED_GUARD_M_S,
            "triggered": compressibility_triggered,
            "note_zh": (
                "未输入温度/声速；U>100 m/s 是对常温空气 Ma 可能接近/超过 0.3 的工程筛查，"
                "不是精确马赫数计算。"
            ),
            "note_en": (
                "No temperature/sound speed input; U>100 m/s is an engineering screen for "
                "room-temperature air possibly approaching/exceeding Ma=0.3, not an exact Mach calculation."
            ),
        },
    }
    return validity, warnings


def _compute_layer_geometry(
    correlation_id: str,
    re: float,
    characteristic_length_m: float,
    wall_distance_m: float,
    growth_ratio: float,
    estimate_layers: bool,
    layer_count: int | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return (geometry, error). Geometry always uses single wall_distance as y1."""
    if not estimate_layers and layer_count is None:
        return None, None
    assumed = CORRELATIONS[correlation_id]["assumed_regime"]
    if assumed == "laminar":
        if estimate_layers:
            return None, _err(
                "estimate_layers",
                "heuristic_requires_turbulent_correlation",
                (
                    "estimate_layers=True 使用 cchihin 全湍流平板 δ 与层数启发式，"
                    "不能与层流关联式 laminar_blasius 混用；请改用适合湍流的关联式，"
                    "或关闭 estimate_layers 后显式给 layer_count。"
                ),
                (
                    "estimate_layers=True uses the cchihin fully turbulent flat-plate "
                    "delta/layer heuristic and cannot be mixed with laminar_blasius. "
                    "Use a turbulent correlation, or disable estimate_layers and pass "
                    "an explicit layer_count."
                ),
            )
        delta_formula = "delta99 = 5.0 * L_ref / sqrt(Re_L) (Blasius laminar flat-plate estimate)"
        delta_source = (
            "Blasius 层流平板 δ99 估算（仅作覆盖提示；cchihin 全湍流启发式不用于层流）"
        )
    else:
        delta_formula = (
            "delta99 = 0.37 * L_ref / Re_L^0.2 "
            "(cchihin/yPlusCalculator turbulent flat-plate heuristic)"
        )
        delta_source = (
            "cchihin/yPlusCalculator README/Python 几何启发式（个人开源实现，不是标准或规范）"
        )
    try:
        if assumed == "laminar":
            delta = 5.0 * characteristic_length_m / math.sqrt(re)
        else:
            delta = 0.37 * characteristic_length_m / (re ** 0.2)
        if not math.isfinite(delta) or delta <= 0.0:
            raise ValueError("non-finite or non-positive delta estimate")

        n_cont: float | None
        n_layers_estimate: int | None
        if estimate_layers:
            ratio = delta * (growth_ratio - 1.0) / wall_distance_m
            if not math.isfinite(ratio):
                raise ValueError("layer heuristic ratio is not finite")
            n_cont = math.log1p(ratio) / math.log(growth_ratio)
            if not math.isfinite(n_cont) or n_cont <= 0.0:
                raise ValueError("layer heuristic n_cont is not finite and positive")
            if n_cont > MAX_HEURISTIC_LAYERS:
                return None, _err(
                    "estimate_layers",
                    "layer_estimate_too_large",
                    (
                        f"启发式估算层数 n_cont={n_cont:.6g} 超过本模块数值上限 "
                        f"{MAX_HEURISTIC_LAYERS}，无法给出稳定的总厚估算；请检查首层高度/"
                        "增长率/Re，或改用显式 layer_count。"
                    ),
                    (
                        f"Heuristic n_cont={n_cont:.6g} exceeds the module numeric guard "
                        f"{MAX_HEURISTIC_LAYERS}; no stable stack estimate is produced. "
                        "Check wall distance/growth/Re or use an explicit layer_count."
                    ),
                    n_cont,
                )
            n = int(math.ceil(n_cont))
            if n < 1:
                n = 1
            if n > MAX_HEURISTIC_LAYERS:
                return None, _err(
                    "estimate_layers",
                    "layer_estimate_too_large",
                    (
                        f"启发式估算层数 n={n} 超过本模块数值上限 {MAX_HEURISTIC_LAYERS}；"
                        "请检查输入或改用显式 layer_count。"
                    ),
                    (
                        f"Heuristic layer count n={n} exceeds the numeric guard "
                        f"{MAX_HEURISTIC_LAYERS}; check inputs or use explicit layer_count."
                    ),
                    n,
                )
            mode = "cchihin_heuristic"
            n_layers_estimate = n
        else:
            assert layer_count is not None
            n = int(layer_count)
            mode = "explicit_layer_count"
            n_cont = None
            n_layers_estimate = None

        if n == 1:
            total = wall_distance_m
            last = wall_distance_m
        else:
            log_g = math.log(growth_ratio)
            total = wall_distance_m * math.expm1(n * log_g) / (growth_ratio - 1.0)
            last = wall_distance_m * math.exp((n - 1) * log_g)
        coverage_ratio = total / delta
        total_mm = total * 1.0e3
        total_um = total * 1.0e6
        delta_mm = delta * 1.0e3
        delta_um = delta * 1.0e6
        last_mm = last * 1.0e3
        last_um = last * 1.0e6
        finite_values = (
            delta,
            delta_mm,
            delta_um,
            total,
            total_mm,
            total_um,
            last,
            last_mm,
            last_um,
            coverage_ratio,
        )
        if not all(math.isfinite(x) and x > 0.0 for x in finite_values):
            raise ValueError("layer geometry is not finite and positive")
    except (ArithmeticError, ValueError, OverflowError) as exc:
        return None, _err(
            "layer_count" if not estimate_layers else "estimate_layers",
            "layer_geometry_numeric_range",
            (
                "层数/总厚几何计算超出有限数值范围或无法稳定计算"
                f"（{type(exc).__name__}）；请调整首层距离、增长率、层数或 Re 后重试。"
            ),
            (
                "Layer-count/stack geometry exceeded the finite numeric range or could "
                f"not be evaluated ({type(exc).__name__}); adjust wall distance, growth, "
                "layer_count or Re."
            ),
        )
    return (
        {
            "mode": mode,
            "delta_m": delta,
            "delta_mm": delta_mm,
            "delta_um": delta_um,
            "delta_formula": delta_formula,
            "delta_source": delta_source,
            "n_cont": n_cont,
            "n_layers": n,
            "n_layers_estimate": n_layers_estimate,
            "total_stack_height_m": total,
            "total_stack_height_mm": total_mm,
            "total_stack_height_um": total_um,
            "last_layer_height_m": last,
            "last_layer_height_mm": last_mm,
            "last_layer_height_um": last_um,
            "stack_coverage_ratio": coverage_ratio,
            "covers_delta_estimate": bool(total >= delta),
        },
        None,
    )


def _sensitivity_block(
    selected_correlation: str,
    re: float,
    u_inf: float,
    rho: float,
    mu_eff: float,
    target_y_plus: float,
    height_factor: float,
    selected_wall_distance_m: float,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    regime = _regime_for_re(re)
    for cid in CORRELATION_IDS:
        info = CORRELATIONS[cid]
        assumed = info["assumed_regime"]
        consistent = (
            regime == "laminar" if assumed == "laminar" else re >= RE_LAMINAR_MAX
        )
        row: dict[str, Any] = {
            "correlation": cid,
            "formula": info["formula"],
            "assumed_flow_regime": assumed,
            "available": False,
            "Cf": None,
            "u_tau_m_s": None,
            "wall_distance_m": None,
            "wall_distance_um": None,
            "first_cell_height_m": None,
            "first_cell_height_um": None,
            "relative_to_selected_pct": None,
            "consistent_with_reynolds_regime": consistent,
            "note_zh": "",
            "note_en": "",
        }
        try:
            cf = _cf_for_correlation(cid, re)
            tau_w = 0.5 * cf * rho * (u_inf ** 2)
            u_tau = math.sqrt(tau_w / rho)
            wall = target_y_plus * mu_eff / (rho * u_tau)
            cell_h = height_factor * wall
            wall_um = wall * 1.0e6
            cell_h_um = cell_h * 1.0e6
            rel_pct = (wall / selected_wall_distance_m - 1.0) * 100.0
            values = (cf, tau_w, u_tau, wall, cell_h, wall_um, cell_h_um, rel_pct)
            if not all(math.isfinite(x) for x in values):
                raise ValueError("non-finite sensitivity value")
            row.update(
                {
                    "available": True,
                    "Cf": cf,
                    "u_tau_m_s": u_tau,
                    "wall_distance_m": wall,
                    "wall_distance_um": wall_um,
                    "first_cell_height_m": cell_h,
                    "first_cell_height_um": cell_h_um,
                    "relative_to_selected_pct": rel_pct,
                    "note_zh": (
                        "与当前 Re 流态带一致" if consistent
                        else "与当前 Re 流态带不一致，仅供公式对照，不应作为合格初值"
                    ),
                    "note_en": (
                        "Consistent with current Re regime band"
                        if consistent
                        else "Inconsistent with current Re regime band; comparison only, not a qualified estimate"
                    ),
                }
            )
        except (ArithmeticError, ValueError, OverflowError) as exc:
            row["note_zh"] = f"当前 Re 下该式无有限可用值（{type(exc).__name__}），仅作不可用对照。"
            row["note_en"] = f"No finite usable value at this Re ({type(exc).__name__}); unavailable comparison."
        rows.append(row)
    return {
        "qualifier_zh": (
            "同一 Re_L、nu、目标 y+ 与同一长度约定下切换关联式的对比；仅说明公式选择差异，"
            "不是真实误差或置信区间。与流态带不一致的式仅作对照，不应直接采用。"
        ),
        "qualifier_en": (
            "Comparison of correlations at the same Re_L, nu, target y+ and length "
            "convention; shows formula-choice differences only, not a true error or "
            "confidence interval. Rows inconsistent with the Re regime are comparison only."
        ),
        "selected_correlation": selected_correlation,
        "selected_wall_distance_m": selected_wall_distance_m,
        "height_factor": height_factor,
        "wall_distance_range_um": (
            min(r["wall_distance_um"] for r in rows if r["available"])
            if any(r["available"] for r in rows)
            else None
        ),
        "rows": rows,
    }


def _reference_table_block(
    nu_m2_s: float,
    u_tau_m_s: float,
    height_factor: float,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for ty in REFERENCE_Y_PLUS_VALUES:
        row: dict[str, Any] = {
            "target_y_plus": ty,
            "available": False,
            "wall_distance_m": None,
            "wall_distance_mm": None,
            "wall_distance_um": None,
            "first_cell_height_m": None,
            "first_cell_height_mm": None,
            "first_cell_height_um": None,
        }
        try:
            wall = ty * nu_m2_s / u_tau_m_s
            cell_h = height_factor * wall
            vals = (
                wall,
                wall * 1.0e3,
                wall * 1.0e6,
                cell_h,
                cell_h * 1.0e3,
                cell_h * 1.0e6,
            )
            if not all(math.isfinite(x) and x > 0.0 for x in vals):
                raise ValueError("non-finite table entry")
            row.update(
                {
                    "available": True,
                    "wall_distance_m": wall,
                    "wall_distance_mm": vals[1],
                    "wall_distance_um": vals[2],
                    "first_cell_height_m": cell_h,
                    "first_cell_height_mm": vals[4],
                    "first_cell_height_um": vals[5],
                }
            )
        except (ArithmeticError, ValueError, OverflowError):
            pass
        rows.append(row)
    return {
        "qualifier": (
            "估算参考，不代替直接计算/实际 y+ 验证；目标 y+ 档位须结合湍流模型、"
            "壁面处理与求解器文档，由用户/模型确认。"
        ),
        "qualifier_en": (
            "Estimate reference only; not a substitute for direct calculation or "
            "verification of actual y+. Target levels must be confirmed with the "
            "turbulence model, wall treatment and solver documentation."
        ),
        "basis": (
            "同一 Re_L/Cf/u_tau/nu 与当前 height_factor 下，y_wall=y+*nu/u_tau，"
            "first_cell_height_m=height_factor*wall_distance_m。"
        ),
        "basis_en": (
            "Same Re_L/Cf/u_tau/nu and current height_factor: y_wall=y+*nu/u_tau, "
            "first_cell_height_m=height_factor*wall_distance_m."
        ),
        "height_factor": height_factor,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# Main public calculation API
# ---------------------------------------------------------------------------


def estimate_boundary_layer(
    velocity_m_s: Any = _UNSET,
    characteristic_length_m: Any = _UNSET,
    density_kg_m3: Any = _UNSET,
    dynamic_viscosity_pa_s: Any = _UNSET,
    target_y_plus: Any = _UNSET,
    *,
    kinematic_viscosity_m2_s: Any = _UNSET,
    correlation: Any = DEFAULT_CORRELATION,
    target_location: Any = _UNSET,
    growth_ratio: Any = DEFAULT_GROWTH_RATIO,
    estimate_layers: Any = False,
    layer_count: Any = None,
    source: Any = "unspecified",
    assumptions: Any = None,
    convention: Any = None,
) -> dict[str, Any]:
    """Estimate the flat-plate wall distance for a target y+.

    All quantities are canonical SI. Required inputs are ``velocity_m_s`` (U > 0),
    ``characteristic_length_m`` (L > 0), ``density_kg_m3`` (rho > 0),
    ``dynamic_viscosity_pa_s`` (mu > 0) OR the mutually exclusive
    ``kinematic_viscosity_m2_s`` (nu > 0), and ``target_y_plus`` (> 0, never
    defaulted). ``rho`` is required in either viscosity path so tau_w in Pa can be
    reported. The return value is a deterministic JSON-serializable dict (tested with
    ``json.dumps(..., allow_nan=False)``); input objects are never mutated.

    ``correlation`` defaults to ``schlichting_local`` (turbulent flat-plate estimate).
    See :data:`CORRELATIONS` for the explicit alternatives. Low-Re turbulent misuse
    and high-Mach extrapolation return ``status="out_of_range"`` with the numerical
    estimate retained only as a clearly flagged comparison/extrapolation reference.
    Transitional results at 5e5 <= Re < 1e6 carry ``caution_transitional``.

    ``wall_distance_m`` is always the single physical wall distance
    ``y+ * nu / u_tau``. ``first_cell_height_m`` is
    ``height_factor * wall_distance_m`` where ``height_factor=1.0`` for
    ``target_location="wall_distance"`` (default) and ``2.0`` for
    ``target_location="cell_centroid"`` (alias ``convention="cell_center_first_layer"``).

    ``growth_ratio`` defaults to 1.2 and must be in ``(1.0, 1.5]``; >1.3 warns.
    ``layer_count`` (optional explicit positive integer 1..500) or
    ``estimate_layers=True`` (optional cchihin heuristic) produce total prism-stack
    and delta99 coverage hints; they are mutually exclusive, and both use the single
    ``wall_distance_m`` as y1, never the doubled first-cell height.
    """
    errors: list[dict[str, Any]] = []
    missing: list[str] = []

    def require_positive(
        value: Any, field: str, label_zh: str, label_en: str
    ) -> float | None:
        if _is_missing(value):
            missing.append(field)
            return None
        parsed, ok = _parse_finite_real(value)
        if not ok or parsed is None:
            errors.append(
                _err(
                    field,
                    "must_be_finite_real",
                    (
                        f"{label_zh}必须是有限数值（不接受 bool、字符串、NaN、Inf "
                        f"或空值）；收到 {_safe_repr(value)}。"
                    ),
                    (
                        f"{label_en} must be a finite real number (bool, strings, NaN, "
                        f"Inf and null are rejected); received {_safe_repr(value)}."
                    ),
                    value,
                )
            )
            return None
        if parsed <= 0.0:
            errors.append(
                _err(
                    field,
                    "must_be_positive",
                    f"{label_zh}必须 > 0；收到 {parsed!r}。",
                    f"{label_en} must be > 0; received {parsed!r}.",
                    value,
                )
            )
            return None
        return parsed

    u_inf = require_positive(velocity_m_s, "velocity_m_s", "速度 U ", "Velocity U")
    length_ref = require_positive(
        characteristic_length_m,
        "characteristic_length_m",
        "特征长度 L ",
        "Characteristic length L",
    )
    rho = require_positive(
        density_kg_m3, "density_kg_m3", "密度 rho ", "Density rho"
    )
    target_yplus = require_positive(
        target_y_plus, "target_y_plus", "目标 y+ ", "Target y+"
    )

    dynamic_given = not _is_missing(dynamic_viscosity_pa_s)
    kinematic_given = not _is_missing(kinematic_viscosity_m2_s)
    mu_input: float | None = None
    nu_input: float | None = None
    if dynamic_given and kinematic_given:
        diagnostic_zh = ""
        diagnostic_en = ""
        mu_probe, ok_mu = _parse_finite_real(dynamic_viscosity_pa_s)
        nu_probe, ok_nu = _parse_finite_real(kinematic_viscosity_m2_s)
        if ok_mu and ok_nu and mu_probe is not None and nu_probe is not None:
            if mu_probe > 0.0 and nu_probe > 0.0 and rho is not None:
                try:
                    mu_from_nu = rho * nu_probe
                    if math.isfinite(mu_from_nu) and mu_from_nu > 0.0:
                        rel_pct = abs(mu_probe - mu_from_nu) / mu_probe * 100.0
                        if rel_pct <= 1.0e-6:
                            diagnostic_zh = (
                                f"两者换算一致（rho*nu={mu_from_nu:.6g} Pa*s，"
                                f"相对差约 {rel_pct:.3g}%），但仍请只保留一个输入。"
                            )
                            diagnostic_en = (
                                f"The conversion is consistent (rho*nu={mu_from_nu:.6g} "
                                f"Pa*s, relative difference about {rel_pct:.3g}%), but "
                                "still supply only one input."
                            )
                        else:
                            diagnostic_zh = (
                                f"两者换算不一致（rho*nu={mu_from_nu:.6g} Pa*s，"
                                f"mu={mu_probe:.6g} Pa*s，相对差约 {rel_pct:.3g}%）；"
                                "请核对物性并只保留一个输入。"
                            )
                            diagnostic_en = (
                                f"The conversion is inconsistent (rho*nu={mu_from_nu:.6g} "
                                f"Pa*s vs mu={mu_probe:.6g} Pa*s, relative difference "
                                f"about {rel_pct:.3g}%); check properties and supply only one."
                            )
                except (ArithmeticError, ValueError, OverflowError):
                    pass
        errors.append(
            _err(
                "dynamic_viscosity_pa_s",
                "conflicting_viscosity_inputs",
                (
                    "不能同时提供 dynamic_viscosity_pa_s（mu）与 "
                    "kinematic_viscosity_m2_s（nu）；两者互斥，请二选一，不静默覆盖。"
                    + diagnostic_zh
                ),
                (
                    "Do not provide both dynamic_viscosity_pa_s (mu) and "
                    "kinematic_viscosity_m2_s (nu); they are mutually exclusive. "
                    "Choose one; no silent overwrite. " + diagnostic_en
                ),
            )
        )
    elif dynamic_given:
        mu_input = require_positive(
            dynamic_viscosity_pa_s,
            "dynamic_viscosity_pa_s",
            "动力黏度 mu ",
            "Dynamic viscosity mu",
        )
    elif kinematic_given:
        nu_input = require_positive(
            kinematic_viscosity_m2_s,
            "kinematic_viscosity_m2_s",
            "运动黏度 nu ",
            "Kinematic viscosity nu",
        )
    else:
        missing.append("dynamic_viscosity_pa_s")

    corr_id: str | None = None
    alias_used: str | None = None
    if not isinstance(correlation, str):
        errors.append(
            _err(
                "correlation",
                "invalid_correlation_type",
                (
                    "correlation 必须是关联式 id 字符串；合法值："
                    + ", ".join(CORRELATION_IDS)
                    + "。"
                ),
                (
                    "correlation must be a correlation-id string; allowed: "
                    + ", ".join(CORRELATION_IDS)
                    + "."
                ),
                correlation,
            )
        )
    else:
        corr_id, alias_used = _correlation_lookup(correlation)
        if corr_id is None:
            aliases_text = (
                "；别名：" + ", ".join(f"{k}->{v}" for k, v in CORRELATION_ALIASES.items())
                if CORRELATION_ALIASES
                else ""
            )
            errors.append(
                _err(
                    "correlation",
                    "unknown_correlation",
                    (
                        f"未知关联式 {correlation!r}；合法值："
                        + ", ".join(CORRELATION_IDS)
                        + aliases_text
                        + "。"
                    ),
                    (
                        f"Unknown correlation {correlation!r}; allowed: "
                        + ", ".join(CORRELATION_IDS)
                        + "."
                    ),
                    correlation,
                )
            )

    target_location_given = target_location is not _UNSET
    tl_key: str | None = None
    tl_factor: float | None = None
    if target_location_given:
        tl_key, tl_factor = _normalise_location(target_location)
    elif convention is None or convention is _UNSET:
        tl_key, tl_factor = DEFAULT_TARGET_LOCATION, TARGET_LOCATION_HEIGHT_FACTOR[
            DEFAULT_TARGET_LOCATION
        ]
    if target_location_given and (tl_key is None or tl_factor is None):
        errors.append(
            _err(
                "target_location",
                "invalid_target_location",
                (
                    "target_location 必须是 'wall_distance'（默认，1x）或 "
                    "'cell_centroid'（2x；可用别名 'cell_center_first_layer'）；"
                    f"收到 {_safe_repr(target_location)}。"
                ),
                (
                    "target_location must be 'wall_distance' (default, 1x) or "
                    "'cell_centroid' (2x; alias 'cell_center_first_layer'); "
                    f"received {_safe_repr(target_location)}."
                ),
                target_location,
            )
        )
    conv_key: str | None = None
    conv_factor: float | None = None
    convention_given = convention is not None and convention is not _UNSET
    if convention_given:
        conv_key, conv_factor = _normalise_location(convention)
        if conv_key is None or conv_factor is None:
            errors.append(
                _err(
                    "convention",
                    "invalid_convention",
                    (
                        "convention 必须是 'wall_distance'、'cell_centroid' 或别名 "
                        f"'cell_center_first_layer'；收到 {_safe_repr(convention)}。"
                    ),
                    (
                        "convention must be 'wall_distance', 'cell_centroid' or alias "
                        f"'cell_center_first_layer'; received {_safe_repr(convention)}."
                    ),
                    convention,
                )
            )
    location_key: str | None = None
    height_factor: float | None = None
    if target_location_given and tl_key is not None and tl_factor is not None:
        location_key, height_factor = tl_key, tl_factor
        if convention_given and conv_key is not None and conv_factor is not None:
            if conv_factor != tl_factor:
                errors.append(
                    _err(
                        "convention",
                        "conflicting_location_convention",
                        (
                            f"target_location={target_location!r} 与 convention="
                            f"{convention!r} 指定了不同的长度口径（height_factor "
                            f"{tl_factor:g} vs {conv_factor:g}）；请只保留一种口径。"
                        ),
                        (
                            f"target_location={target_location!r} and convention="
                            f"{convention!r} specify conflicting length conventions "
                            f"(height_factor {tl_factor:g} vs {conv_factor:g}); keep one."
                        ),
                    )
                )
                location_key, height_factor = None, None
    elif not target_location_given and convention_given and conv_key is not None and conv_factor is not None:
        location_key, height_factor = conv_key, conv_factor
    elif not target_location_given and not convention_given:
        location_key = DEFAULT_TARGET_LOCATION
        height_factor = TARGET_LOCATION_HEIGHT_FACTOR[DEFAULT_TARGET_LOCATION]

    growth_value: float | None = None
    if _is_missing(growth_ratio):
        errors.append(
            _err(
                "growth_ratio",
                "must_be_finite_real",
                "growth_ratio 必须是有限数值；省略时默认 1.2，但不接受 null/空值。",
                "growth_ratio must be a finite real number; omit it for default 1.2, but null is invalid.",
                growth_ratio,
            )
        )
    else:
        parsed_growth, ok_growth = _parse_finite_real(growth_ratio)
        if not ok_growth or parsed_growth is None:
            errors.append(
                _err(
                    "growth_ratio",
                    "must_be_finite_real",
                    (
                        "growth_ratio 必须是有限数值（不接受 bool、字符串、NaN、Inf "
                        f"或空值）；收到 {_safe_repr(growth_ratio)}。"
                    ),
                    (
                        "growth_ratio must be a finite real number (bool, strings, NaN, "
                        f"Inf and null rejected); received {_safe_repr(growth_ratio)}."
                    ),
                    growth_ratio,
                )
            )
        elif not (
            parsed_growth > GROWTH_RATIO_MIN_EXCLUSIVE
            and parsed_growth <= GROWTH_RATIO_MAX_INCLUSIVE
        ):
            errors.append(
                _err(
                    "growth_ratio",
                    "growth_ratio_out_of_range",
                    (
                        "growth_ratio 必须满足 1 < g <= 1.5（默认 1.2；g > 1.3 会警告"
                        f"边界层分辨率风险）；收到 {parsed_growth!r}。"
                    ),
                    (
                        "growth_ratio must satisfy 1 < g <= 1.5 (default 1.2; g > 1.3 "
                        f"triggers a resolution warning); received {parsed_growth!r}."
                    ),
                    growth_ratio,
                )
            )
        else:
            growth_value = parsed_growth

    estimate_layers_value: bool | None = None
    if not isinstance(estimate_layers, bool):
        errors.append(
            _err(
                "estimate_layers",
                "must_be_bool",
                (
                    "estimate_layers 必须是布尔值 true/false（不接受字符串或数字）；"
                    f"收到 {_safe_repr(estimate_layers)}。"
                ),
                (
                    "estimate_layers must be a bool true/false (not a string or number); "
                    f"received {_safe_repr(estimate_layers)}."
                ),
                estimate_layers,
            )
        )
    else:
        estimate_layers_value = estimate_layers

    layer_count_value: int | None = None
    if layer_count is not None:
        if isinstance(layer_count, bool) or not isinstance(layer_count, numbers.Integral):
            errors.append(
                _err(
                    "layer_count",
                    "must_be_positive_integer",
                    (
                        "layer_count 必须是整数（不接受 10.0、字符串、bool、null）；"
                        f"正整数范围 1..{MAX_LAYER_COUNT}；收到 {_safe_repr(layer_count)}。"
                    ),
                    (
                        "layer_count must be an integer (10.0, strings, bool, null are "
                        f"rejected), in 1..{MAX_LAYER_COUNT}; received {_safe_repr(layer_count)}."
                    ),
                    layer_count,
                )
            )
        else:
            count_int = int(layer_count)
            if count_int < 1 or count_int > MAX_LAYER_COUNT:
                errors.append(
                    _err(
                        "layer_count",
                        "layer_count_out_of_range",
                        (
                            f"layer_count 必须在 1..{MAX_LAYER_COUNT} 范围内；"
                            f"收到 {count_int}。"
                        ),
                        (
                            f"layer_count must be in 1..{MAX_LAYER_COUNT}; "
                            f"received {count_int}."
                        ),
                        layer_count,
                    )
                )
            else:
                layer_count_value = count_int

    if (
        estimate_layers_value is True
        and layer_count_value is not None
        and layer_count is not None
    ):
        errors.append(
            _err(
                "layer_count",
                "mutually_exclusive_with_estimate_layers",
                (
                    "estimate_layers=True（cchihin 启发式估算）与显式 layer_count 互斥；"
                    "请二选一，不要同时指定。"
                ),
                (
                    "estimate_layers=True (cchihin heuristic) and explicit layer_count "
                    "are mutually exclusive; choose one."
                ),
                layer_count,
            )
        )

    source_value: str | None = None
    if source is None or source is _UNSET:
        source_value = "unspecified"
    elif not isinstance(source, str):
        errors.append(
            _err(
                "source",
                "invalid_source",
                (
                    "source 必须是 'unspecified'、'assumed_default' 或 "
                    f"'user_confirmed'；收到 {_safe_repr(source)}。"
                ),
                (
                    "source must be 'unspecified', 'assumed_default' or "
                    f"'user_confirmed'; received {_safe_repr(source)}."
                ),
                source,
            )
        )
    elif source not in SOURCE_VALUES:
        errors.append(
            _err(
                "source",
                "invalid_source",
                (
                    f"未知 source={source!r}；合法值：unspecified、assumed_default、"
                    "user_confirmed。"
                ),
                (
                    f"Unknown source={source!r}; allowed: unspecified, assumed_default, "
                    "user_confirmed."
                ),
                source,
            )
        )
    else:
        source_value = source

    caller_assumptions: list[str] = []
    if assumptions is None:
        caller_assumptions = []
    elif isinstance(assumptions, str):
        caller_assumptions = [assumptions]
    elif isinstance(assumptions, (list, tuple)):
        if all(isinstance(item, str) for item in assumptions):
            caller_assumptions = list(assumptions)
        else:
            errors.append(
                _err(
                    "assumptions",
                    "invalid_assumptions",
                    (
                        "assumptions 为字符串列表时每个元素都必须是字符串；"
                        f"收到 {_safe_repr(assumptions)}。"
                    ),
                    (
                        "When assumptions is a list, every element must be a string; "
                        f"received {_safe_repr(assumptions)}."
                    ),
                    assumptions,
                )
            )
    else:
        errors.append(
            _err(
                "assumptions",
                "invalid_assumptions",
                (
                    "assumptions 只能是 null、字符串或字符串列表/元组；"
                    f"收到 {_safe_repr(assumptions)}。"
                ),
                (
                    "assumptions must be null, a string, or a list/tuple of strings; "
                    f"received {_safe_repr(assumptions)}."
                ),
                assumptions,
            )
        )

    if errors:
        return _invalid_input_response(errors, missing)
    if missing:
        return _needs_input_response(missing)

    assert u_inf is not None
    assert length_ref is not None
    assert rho is not None
    assert target_yplus is not None
    assert corr_id is not None
    assert location_key is not None and height_factor is not None
    assert growth_value is not None
    assert estimate_layers_value is not None
    assert source_value is not None
    assert (mu_input is not None) != (nu_input is not None)

    if estimate_layers_value and corr_id == "laminar_blasius":
        return _invalid_input_response(
            [
                _err(
                    "estimate_layers",
                    "heuristic_requires_turbulent_correlation",
                    (
                        "estimate_layers=True 使用 cchihin 全湍流平板 δ 与层数启发式，"
                        "不能与层流关联式 laminar_blasius 混用；请改用适合湍流的关联式，"
                        "或关闭 estimate_layers 后显式给 layer_count。"
                    ),
                    (
                        "estimate_layers=True uses the cchihin fully turbulent flat-plate "
                        "delta/layer heuristic and cannot be mixed with laminar_blasius. "
                        "Use a turbulent correlation, or disable estimate_layers and pass "
                        "an explicit layer_count."
                    ),
                )
            ]
        )

    def numerical_error(field: str, detail_zh: str, detail_en: str) -> dict[str, Any]:
        return _invalid_input_response(
            [
                _err(
                    field,
                    "numerical_range_exceeded",
                    (
                        "输入数值的物理量级超出本模块可稳定表示的双精度范围"
                        f"（{detail_zh}）；请检查 U、L、rho、mu/nu、目标 y+ 等是否合理。"
                    ),
                    (
                        "The physical magnitude exceeds the finite double-precision "
                        f"range handled by this module ({detail_en}); check U, L, rho, "
                        "mu/nu, target y+ and other inputs."
                    ),
                )
            ]
        )

    try:
        if mu_input is not None:
            mu_eff = mu_input
            nu_eff = mu_input / rho
        else:
            assert nu_input is not None
            nu_eff = nu_input
            mu_eff = rho * nu_input
        if not (math.isfinite(mu_eff) and mu_eff > 0.0):
            return numerical_error(
                "dynamic_viscosity_pa_s", "等效动力黏度 mu=rho*nu 非有限或非正", "mu=rho*nu is not finite and positive"
            )
        if not (math.isfinite(nu_eff) and nu_eff > 0.0):
            return numerical_error(
                "kinematic_viscosity_m2_s", "运动黏度 nu=mu/rho 非有限或非正", "nu=mu/rho is not finite and positive"
            )
        re = rho * u_inf * length_ref / mu_eff
        if not (math.isfinite(re) and re > 0.0):
            return numerical_error("Re", "Re_L=rho*U*L/mu 非有限或非正", "Re_L=rho*U*L/mu is not finite and positive")
    except (ArithmeticError, ValueError, OverflowError):
        return numerical_error("Re", "物性/Re 计算溢出或下溢", "property/Re calculation overflow or underflow")

    try:
        cf = _cf_for_correlation(corr_id, re)
    except (ArithmeticError, ValueError, OverflowError) as exc:
        return _invalid_input_response(
            [
                _err(
                    "correlation",
                    "correlation_undefined_or_nonfinite",
                    (
                        f"所选关联式 {corr_id} 在 Re_L={re:.6g} 下无法给出有限正 Cf"
                        f"（{type(exc).__name__}；可能 Re 过小/过大或定义域不满足）；"
                        "请检查输入或改用适用关联式。"
                    ),
                    (
                        f"Correlation {corr_id} cannot produce a finite positive Cf at "
                        f"Re_L={re:.6g} ({type(exc).__name__}; Re may be too small/large "
                        "or outside the domain). Check inputs or choose an applicable correlation."
                    ),
                )
            ]
        )

    try:
        tau_w = 0.5 * cf * rho * (u_inf ** 2)
        if not (math.isfinite(tau_w) and tau_w > 0.0):
            return numerical_error("tau_w_Pa", "壁面剪应力 tau_w 非有限或非正", "wall shear tau_w is not finite and positive")
        u_tau = math.sqrt(tau_w / rho)
        if not (math.isfinite(u_tau) and u_tau > 0.0):
            return numerical_error("u_tau_m_s", "摩擦速度 u_tau 非有限或非正", "friction velocity u_tau is not finite and positive")
        wall_distance = target_yplus * mu_eff / (rho * u_tau)
        first_cell_height = height_factor * wall_distance
        wall_mm = wall_distance * 1.0e3
        wall_um = wall_distance * 1.0e6
        cell_mm = first_cell_height * 1.0e3
        cell_um = first_cell_height * 1.0e6
        core_values = (
            cf,
            tau_w,
            u_tau,
            wall_distance,
            first_cell_height,
            wall_mm,
            wall_um,
            cell_mm,
            cell_um,
        )
        if not all(math.isfinite(x) and x > 0.0 for x in core_values):
            return numerical_error("wall_distance_m", "壁面距离/首层高度换算非有限", "wall/first-cell height conversion is not finite")
    except (ArithmeticError, ValueError, OverflowError):
        return numerical_error("wall_distance_m", "摩阻/摩擦速度/壁面距离计算溢出或下溢", "Cf/u_tau/wall distance calculation overflow or underflow")

    layer_geom, layer_error = _compute_layer_geometry(
        corr_id,
        re,
        length_ref,
        wall_distance,
        growth_value,
        estimate_layers_value,
        layer_count_value,
    )
    if layer_error is not None:
        return _invalid_input_response([layer_error])

    validity, physics_warnings = _assess_validity(re, u_inf, corr_id)
    warnings: list[dict[str, Any]] = []
    if source_value == "assumed_default":
        warnings.append(
            _warn(
                "assumed_default_not_user_confirmed",
                "warning",
                (
                    "调用方标记 source='assumed_default'：输入/物性或选项为假设默认值，"
                    "尚未确认为用户选定；请向用户展示具体数值、来源与影响并请其确认。"
                ),
                (
                    "The caller set source='assumed_default': inputs, properties or "
                    "options are assumed defaults, not user-confirmed choices. Show "
                    "the exact values/source and ask the user to confirm."
                ),
            )
        )

    growth_warnings: list[dict[str, Any]] = []
    if growth_value > GROWTH_RATIO_WARN_ABOVE:
        growth_warnings.append(
            _warn(
                "growth_ratio_above_1p3",
                "warning",
                (
                    f"growth_ratio={growth_value:.6g} > 1.3：相邻棱柱层尺寸增长较快，"
                    "可能降低边界层内分辨率或造成单元尺寸跳变（cchihin/yPlusCalculator "
                    "README 提醒 g>~1.3 的风险）；请检查棱柱层质量并结合求解器/网格试验确认。"
                ),
                (
                    f"growth_ratio={growth_value:.6g} > 1.3: adjacent prism layers grow "
                    "quickly, which may reduce near-wall resolution or create cell-size "
                    "jumps (cchihin README warns about g>~1.3). Check prism quality and "
                    "confirm with the solver/mesh study."
                ),
            )
        )
    elif growth_value < GROWTH_RATIO_SLOW_BELOW:
        growth_warnings.append(
            _warn(
                "growth_ratio_close_to_one",
                "info",
                (
                    f"growth_ratio={growth_value:.6g} < 1.05：增长很慢，达到同样总厚度"
                    "需要更多层和单元；请确认层数/网格成本（合法范围 1 < g <= 1.5）。"
                ),
                (
                    f"growth_ratio={growth_value:.6g} < 1.05: slow growth requires more "
                    "layers/cells for the same total thickness; confirm layer count and "
                    "mesh cost (valid range 1 < g <= 1.5)."
                ),
            )
        )
    warnings.extend(growth_warnings)
    warnings.extend(physics_warnings)
    if rho > 100.0 or rho < 0.01:
        warnings.append(
            _warn(
                "density_property_range_check",
                "warning",
                (
                    f"密度 rho={rho:.6g} kg/m^3 的量级明显偏离常温常压空气（约 1.2 kg/m^3）；"
                    "请确认这是实际液体/高压或低压气体物性，还是单位/数值误填。本模块不自动"
                    "识别流体种类，仍按所选平板常物性模型计算（水约 998 kg/m^3 仅作量级对照）。"
                ),
                (
                    f"Density rho={rho:.6g} kg/m^3 is far from room-temperature ambient air "
                    "(about 1.2 kg/m^3); confirm whether this is a real liquid/high- or "
                    "low-pressure gas property or a unit/value mistake. Fluid type is not "
                    "auto-detected; the flat-plate constant-property model is still used."
                ),
            )
        )

    layer_estimate_meta: dict[str, Any] | None = None
    if layer_geom is not None:
        n_for_warning = layer_geom["n_layers"]
        if n_for_warning > LARGE_LAYER_COUNT_WARN_ABOVE:
            warnings.append(
                _warn(
                    "large_layer_count",
                    "info",
                    (
                        f"层数 n={n_for_warning} 较大（> {LARGE_LAYER_COUNT_WARN_ABOVE}），"
                        "可能显著增加网格量/计算成本；请确认这是有意选择并检查总厚度/尺寸过渡。"
                    ),
                    (
                        f"Layer count n={n_for_warning} is large (> {LARGE_LAYER_COUNT_WARN_ABOVE}) "
                        "and may significantly increase cell count/cost; confirm it is "
                        "intentional and check stack thickness/cell-size transition."
                    ),
                )
            )
        if not layer_geom["covers_delta_estimate"]:
            warnings.append(
                _warn(
                    "prism_stack_below_delta_estimate",
                    "warning",
                    (
                        f"按单倍 wall_distance_m 基准，n={layer_geom['n_layers']} 层、"
                        f"growth_ratio={growth_value:.6g} 的棱柱总厚度约 "
                        f"{layer_geom['total_stack_height_mm']:.6g} mm，小于平板 δ99 估算约 "
                        f"{layer_geom['delta_mm']:.6g} mm（覆盖比 "
                        f"{layer_geom['stack_coverage_ratio']:.4g}）。若目标是覆盖到边界层外缘，"
                        "可调整层数/增长率；棱柱层不一定必须铺满 δ99，最终须按求解器棱柱策略、"
                        "外层尺寸过渡与网格质量确认。"
                    ),
                    (
                        f"Using single wall_distance_m as y1, the n={layer_geom['n_layers']} "
                        f"layer stack at growth_ratio={growth_value:.6g} totals about "
                        f"{layer_geom['total_stack_height_mm']:.6g} mm, below the flat-plate "
                        f"delta99 estimate about {layer_geom['delta_mm']:.6g} mm (coverage "
                        f"ratio {layer_geom['stack_coverage_ratio']:.4g}). If the intent is "
                        "to cover through the boundary-layer edge, adjust layers/growth; "
                        "prisms need not always fill delta99, and solver strategy, outer "
                        "size transition and mesh quality must be checked."
                    ),
                )
            )
        layer_estimate_meta = {
            "enabled": True,
            "mode": layer_geom["mode"],
            "stack_basis": "wall_distance_m",
            "stack_basis_note_zh": (
                "总厚/层数启发式按 cchihin 原口径以单倍 wall_distance_m 为 y1 累加；"
                "即使 height_factor=2，也不使用 ×2 的 first_cell_height_m 混算。"
            ),
            "stack_basis_note_en": (
                "Layer-count/stack heuristic accumulates with single wall_distance_m as y1, "
                "matching cchihin's convention; even when height_factor=2, the x2 "
                "first_cell_height_m is never substituted."
            ),
            "delta_formula": layer_geom["delta_formula"],
            "delta_source": layer_geom["delta_source"],
            "note_zh": (
                "层数/总厚为所选几何估算，不是求解器棱柱层设置的标准答案；"
                "最终须按求解器壁面处理、网格质量和求解后 y+ 分布确认。"
            ),
            "note_en": (
                "Layer count/stack is the selected geometric estimate, not a standard "
                "answer for solver prism settings; confirm via the solver wall treatment, "
                "mesh quality and post-solve y+ field."
            ),
            "delta_qualifier_zh": (
                "平板 δ99 估算，仅用于几何覆盖提示；不是实际边界层厚度认证，也不表示"
                "棱柱层必须铺满 δ99 或层数是标准答案。"
            ),
            "delta_qualifier_en": (
                "Flat-plate delta99 estimate for a geometric coverage hint only; not a "
                "certified boundary-layer thickness and not a claim that prisms must "
                "fill delta99 or that the layer count is a standard."
            ),
            "n_cont": layer_geom["n_cont"],
            "n_layers": layer_geom["n_layers"],
            "n_layers_estimate": layer_geom["n_layers_estimate"],
            "delta_m": layer_geom["delta_m"],
            "delta_mm": layer_geom["delta_mm"],
            "delta_um": layer_geom["delta_um"],
            "total_stack_height_m": layer_geom["total_stack_height_m"],
            "total_stack_height_mm": layer_geom["total_stack_height_mm"],
            "total_stack_height_um": layer_geom["total_stack_height_um"],
            "last_layer_height_m": layer_geom["last_layer_height_m"],
            "last_layer_height_mm": layer_geom["last_layer_height_mm"],
            "last_layer_height_um": layer_geom["last_layer_height_um"],
            "stack_coverage_ratio": layer_geom["stack_coverage_ratio"],
            "covers_delta_estimate": layer_geom["covers_delta_estimate"],
        }

    selected_info = CORRELATIONS[corr_id]
    if layer_geom is None:
        layer_estimate_meta = {
            "enabled": False,
            "mode": None,
            "stack_basis": None,
            "stack_basis_note_zh": None,
            "stack_basis_note_en": None,
            "delta_formula": None,
            "delta_source": None,
            "delta_qualifier_zh": None,
            "delta_qualifier_en": None,
            "n_cont": None,
            "n_layers": None,
            "n_layers_estimate": None,
            "delta_m": None,
            "delta_mm": None,
            "delta_um": None,
            "total_stack_height_m": None,
            "total_stack_height_mm": None,
            "total_stack_height_um": None,
            "last_layer_height_m": None,
            "last_layer_height_mm": None,
            "last_layer_height_um": None,
            "stack_coverage_ratio": None,
            "covers_delta_estimate": None,
            "note_zh": "未启用层数/总厚度几何估算（estimate_layers=false 且未给 layer_count）。",
            "note_en": "Layer-count/stack geometry was not requested (estimate_layers=false and no layer_count).",
        }

    warning_codes = [w["code"] for w in warnings]
    validity_status = validity["status"]
    overall_status = "out_of_range" if validity_status == "out_of_range" else "ok"
    if overall_status == "out_of_range":
        message = (
            "已按所选平板关联式给出参考数值，但结果超出适用范围或流态/压缩性守卫"
            "（validity.status='out_of_range'），不属于合格初值；仅作公式对照/敏感性参考。"
            "请先与用户确认流态、关联式和工况，并在求解后检查壁面 y+ 分布。"
        )
    elif validity_status == "caution_transitional":
        message = (
            "计算完成（平板边界层初估），但 Re_L 位于过渡带（caution_transitional）："
            "湍流假定/转捩敏感性需与用户/模型确认；结果仅作初估，实际 y+ 须在求解后验证。"
        )
    else:
        message = (
            "计算完成（平板边界层初估）。结果用于网格初设，不是实际 y+ 的保证；"
            "请在求解后检查壁面 y+ 分布、边界层内层数/增长率/网格质量及网格收敛。"
        )

    inputs_echo: dict[str, Any] = {
        "U_inf_m_s": u_inf,
        "L_ref_m": length_ref,
        "rho_kg_m3": rho,
        "mu_Pa_s": mu_input,
        "nu_input_m2_s": nu_input,
        "target_yplus": target_yplus,
        "correlation": corr_id,
        "target_location": location_key,
        "height_factor": height_factor,
        "growth_ratio": growth_value,
        "estimate_layers": estimate_layers_value,
        "layer_count": layer_count_value,
        "source": source_value,
        "assumptions": list(caller_assumptions),
    }
    if alias_used is not None:
        inputs_echo["correlation_alias_input"] = alias_used
    input_units = {
        "U_inf_m_s": "m/s",
        "L_ref_m": "m",
        "rho_kg_m3": "kg/m^3",
        "mu_Pa_s": "Pa*s = kg/(m*s)",
        "nu_input_m2_s": "m^2/s",
        "target_yplus": "dimensionless",
        "growth_ratio": "dimensionless ratio (1 < g <= 1.5)",
        "height_factor": "dimensionless (1.0 wall_distance / 2.0 cell_centroid)",
        "layer_count": "count",
    }
    results: dict[str, Any] = {
        "Re": re,
        "nu_m2_s": nu_eff,
        "mu_Pa_s": mu_eff,
        "rho_kg_m3": rho,
        "Cf": cf,
        "tau_w_Pa": tau_w,
        "u_tau_m_s": u_tau,
        "wall_distance_m": wall_distance,
        "wall_distance_mm": wall_mm,
        "wall_distance_um": wall_um,
        "height_factor": height_factor,
        "first_cell_height_m": first_cell_height,
        "first_cell_height_mm": cell_mm,
        "first_cell_height_um": cell_um,
        "wall_distance_formula": "wall_distance_m = target_yplus * nu / u_tau = target_yplus * mu / (rho * u_tau)",
        "first_cell_height_formula": "first_cell_height_m = height_factor * wall_distance_m",
        "first_cell_height_convention_note_zh": (
            "wall_distance_m 始终是单倍物理壁面距离；first_cell_height_m 由 height_factor "
            "决定：wall_distance=1.0；cell_centroid=2.0（假设第一层单元中心在约半层高处，"
            "是近似首层厚度，不是任意网格的保证）。"
        ),
        "first_cell_height_convention_note_en": (
            "wall_distance_m is always single physical wall distance; first_cell_height_m "
            "uses height_factor: 1.0 for wall_distance and 2.0 for cell_centroid (assumes "
            "first-cell centroid at about half height; approximate, not guaranteed for "
            "every mesh)."
        ),
        "delta_m": layer_geom["delta_m"] if layer_geom is not None else None,
        "delta_mm": layer_geom["delta_mm"] if layer_geom is not None else None,
        "delta_um": layer_geom["delta_um"] if layer_geom is not None else None,
        "n_layers": layer_geom["n_layers"] if layer_geom is not None else None,
        "n_layers_estimate": (
            layer_geom["n_layers_estimate"] if layer_geom is not None else None
        ),
        "total_stack_height_m": (
            layer_geom["total_stack_height_m"] if layer_geom is not None else None
        ),
        "total_stack_height_mm": (
            layer_geom["total_stack_height_mm"] if layer_geom is not None else None
        ),
        "total_stack_height_um": (
            layer_geom["total_stack_height_um"] if layer_geom is not None else None
        ),
        "last_layer_height_m": (
            layer_geom["last_layer_height_m"] if layer_geom is not None else None
        ),
        "stack_coverage_ratio": (
            layer_geom["stack_coverage_ratio"] if layer_geom is not None else None
        ),
        "stack_covers_delta_estimate": (
            layer_geom["covers_delta_estimate"] if layer_geom is not None else None
        ),
        "layer_stack_basis": "wall_distance_m" if layer_geom is not None else None,
    }

    assumptions_list: list[str] = [
        (
            "不可压、光滑平板、零压力梯度、常物性（incompressible, smooth flat plate, "
            "zero pressure gradient, constant properties）；不是任意翼型/带翼弹体/"
            "分离/粗糙壁/可压缩流/内流管的 y+ 保证。"
        ),
        (
            "U 是估算位置处边界层外缘速度；L 是自平板前缘起算的流向位置 x，"
            "用于局部 Re_x = rho*U*L/mu = U*L/nu；非平板/有压力梯度外形只作参考初估。"
        ),
        (
            f"所选关联式 {corr_id}：{selected_info['formula']}；假定流态="
            f"{selected_info['assumed_regime']}；{selected_info['source']['zh']} "
            f"范围说明：{selected_info['applicable_re']['zh']}"
        ),
        (
            "局部量链：tau_w=0.5*Cf*rho*U^2；u_tau=sqrt(tau_w/rho)=U*sqrt(Cf/2)；"
            "wall_distance_m=y+*nu/u_tau=y+*mu/(rho*u_tau)；Cf 为平板局部摩阻估算。"
        ),
    ]
    if location_key == "wall_distance":
        assumptions_list.append(
            "长度约定 target_location='wall_distance'：height_factor=1.0，"
            "first_cell_height_m=wall_distance_m；实际第一层单元高度/节点位置取决于"
            "网格工具定义，不能把 wall_distance 自动当成单元高度。"
        )
    else:
        assumptions_list.append(
            "长度约定 target_location='cell_centroid'（别名 cell_center_first_layer）："
            "假设目标 y+ 位于第一层单元中心、中心距壁面约为首层高度的 1/2，因此 "
            "first_cell_height_m=2.0*wall_distance_m (height_factor=2.0)，是近似首层厚度"
            "（对应 SimScale 页面展示口径）；wall_distance_m 始终是单倍物理壁面距离，"
            "两种口径不得混比。"
        )
    if layer_geom is not None:
        if layer_geom["mode"] == "cchihin_heuristic":
            assumptions_list.append(
                "层数/总厚启发式：cchihin/yPlusCalculator README 的几何级数（个人开源"
                "项目，不是标准），delta=0.37*L/Re^0.2，n_cont=ln(delta*(g-1)/y1+1)/ln(g)，"
                "n=ceil(n_cont)，total=y1*(g^n-1)/(g-1)；y1=单倍 wall_distance_m，"
                "不使用 ×2 first_cell_height_m 混算；结果不是必备层数或网格质量认证。"
            )
        else:
            assumptions_list.append(
                "显式 layer_count 的总厚按单倍 wall_distance_m 作为 y1 的几何级数估算，"
                "并与 δ99 平板估算比较覆盖提示；不是 cchihin 推荐层数，也不表示棱柱层"
                "必须铺满 δ99，最终按求解器棱柱策略/网格质量确认。"
            )
    else:
        assumptions_list.append(
            "未启用层数/总厚度几何估算（estimate_layers=false 且未给 layer_count）；"
            "growth_ratio 仅作为网格工程选项回显。"
        )
    if source_value == "user_confirmed":
        assumptions_list.append(
            "输入来源由调用方声明为 source='user_confirmed'；本离线模块不能独立核验"
            "确认过程，只如实记录调用方声明。"
        )
    elif source_value == "assumed_default":
        assumptions_list.append(
            "输入来源标记为 source='assumed_default'：属于假设默认值，未视为用户确认；"
            "需向用户展示具体数值/来源并确认。"
        )
    else:
        assumptions_list.append(
            "未声明用户确认来源（source='unspecified'）；若采用了典型空气物性/建议值，"
            "须先向用户展示具体数值与来源并按实际工况确认，不得自动记为 user_confirmed。"
        )
    assumptions_list.append(
        "真实 y+ 是求解后诊断量（例如 OpenFOAM yPlus 由近壁距离、有效黏度与速度梯度"
        "场计算）；求解后必须检查壁面 y+ 分布（min/max/avg）、边界层内层数/增长率/"
        "网格质量及网格收敛，不能把本工具当成实际 y+ 的担保。"
    )
    for note in caller_assumptions:
        assumptions_list.append(f"调用方补充假设：{note}")

    sensitivity = _sensitivity_block(
        corr_id,
        re,
        u_inf,
        rho,
        mu_eff,
        target_yplus,
        height_factor,
        wall_distance,
    )
    reference_table = _reference_table_block(nu_eff, u_tau, height_factor)

    confirmation_notes = {
        "user_confirmed": (
            "调用方声明用户已确认输入/选项；本模块无法独立核验确认过程。"
        ),
        "assumed_default": (
            "调用方声明这些值属于假设默认值，尚未视为用户确认；请向用户展示并确认。"
        ),
        "unspecified": (
            "未声明输入来源；未把任何值伪称为 user_confirmed。"
        ),
    }
    provenance: dict[str, Any] = {
        "calculator": "cfdautopipe.boundary_layer_yplus",
        "module_version": MODULE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "input_source": source_value,
        "user_confirmed": source_value == "user_confirmed",
        "confirmation_note": confirmation_notes[source_value],
        "correlation_id": corr_id,
        "correlation_formula": selected_info["formula"],
        "correlation_source": selected_info["source"]["zh"],
        "correlation_source_urls": list(selected_info["source_urls"]),
        "correlation_evidence_strength": selected_info["evidence_strength"]["zh"],
        "research_snapshot": {
            "report_path": RESEARCH_REPORT_PATH,
            "report_sha256": RESEARCH_REPORT_SHA256,
            "retrieved": RESEARCH_SNAPSHOT_DATE,
        },
        "cfd_tools_attribution_note": (
            "调研未能核实一个可访问的、名为 'CFD Tools' 的公开 Y+ 计算器站点；"
            "本模块不把任何公式归因于该名称。"
        ),
        "validation_requirement": (
            "实际 y+ 需在求解后检查壁面分布；本模块不启动求解器、不联网、不写文件。"
        ),
    }
    if alias_used is not None:
        provenance["correlation_alias_used"] = alias_used

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": overall_status,
        "message": message,
        "inputs": inputs_echo,
        "input_units": input_units,
        "results": results,
        "layer_estimate": layer_estimate_meta,
        "validity": validity,
        "assumptions": assumptions_list,
        "warnings": warnings,
        "warning_codes": warning_codes,
        "sensitivity": sensitivity,
        "reference_y_plus_table": reference_table,
        "provenance": provenance,
    }
    return result


def y_plus_first_layer(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Convenience entry point returning the same structured result as the main API.

    Accepts the same positional/keyword arguments as :func:`estimate_boundary_layer`.
    It never guesses a missing target y+; requests a missing target/other required
    input return ``status="needs_input"``.
    """
    return estimate_boundary_layer(*args, **kwargs)


# ---------------------------------------------------------------------------
# Command-line interface (offline, stdout/stderr only; never writes files)
# ---------------------------------------------------------------------------

_CLI_DESCRIPTION = (
    "平板边界层 Y+ / 壁面距离离线初估计算器（纯 stdlib；不联网、不写文件、不调用 Fluent）。\n"
    "适用范围：不可压、光滑平板、零压力梯度、常物性、默认全湍流的网格初估；\n"
    "不是实际翼型/带翼弹体/可压缩/分离流的 y+ 保证，求解后必须检查壁面 y+ 分布。\n"
    "核心公式：Re=rho*U*L/mu；tau_w=0.5*Cf*rho*U^2；u_tau=sqrt(tau_w/rho)；\n"
    "wall_distance_m=y+*mu/(rho*u_tau)=y+*nu/u_tau；first_cell_height_m=height_factor*wall_distance_m。\n"
    "默认关联式 schlichting_local: Cf=(2*log10(Re)-0.65)^(-2.3)（CFD Online 最终有效式 / CFD-Wiki）。\n"
    "长度口径：--target-location wall_distance（默认，1x，单倍壁面距离）或 cell_centroid（2x，近似首层厚度）。\n"
    "目标 y+ 必须显式给出（--yplus）；不设静默默认。默认增长率 1.2（合法 1<g<=1.5；>1.3 警告）。\n"
    "输入缺失返回结构化 needs_input；非法值返回 invalid_input；二者退出码 2。\n"
    "超出适用范围/高速压缩性/低 Re 盲套湍流式返回 out_of_range（保留外推参考数值），退出码 3。\n"
    "未核实名为 'CFD Tools' 的站点；本工具不把公式归因于该名称。"
)

_CLI_EPILOG = """\
输入单位（只收 SI）:
  --velocity U [m/s]             边界层外缘速度（不是任意远场值自动替代局部值）
  --length L [m]                 平板局部 Re_x 的流向位置 x（不是任意机长/直径）
  --density rho [kg/m^3]         密度（空气候选须按实际温度/压力/高度确认）
  --viscosity mu [Pa*s]          动力黏度；与 --kinematic-viscosity nu [m^2/s] 互斥
  --yplus y+ [无量纲]            目标 y+，必须由用户/模型确认（如壁面解析约1；壁面函数常见30-50，按模型文档）
  --correlation ID               默认 schlichting_local；可选 white_0026（别名 cadence_white_026）、
                                 schlichting_gersten_0058（别名 simscale_0058）、schultz_grunov_0370、laminar_blasius
  --target-location VALUE        wall_distance（默认，height_factor=1）或 cell_centroid（height_factor=2；
                                 别名 --convention cell_center_first_layer）
  --growth g                     增长率，默认 1.2；合法 1<g<=1.5，g>1.3 会警告
  --layers N                     显式棱柱层数 1..500（可选；按单倍 wall_distance_m 累加总厚）
  --estimate-layers              开启 cchihin 启发式层数/总厚估算（默认关；与 --layers 互斥；仅湍流式）
  --source VALUE                 unspecified（默认）/ assumed_default / user_confirmed
  --assume TEXT                  追加调用方假设说明，可重复

示例:
  python -m cfdautopipe.boundary_layer_yplus --velocity 50 --length 1.0 --density 1.225 --viscosity 1.8e-5 --yplus 1
  python -m cfdautopipe.boundary_layer_yplus --velocity 50 --length 1.0 --density 1.225 --viscosity 1.8e-5 --yplus 1 --json
  python -m cfdautopipe.boundary_layer_yplus --velocity 50 --length 1.0 --density 1.225 --viscosity 1.8e-5 --yplus 30 --correlation simscale_0058 --target-location cell_centroid
  python -m cfdautopipe.boundary_layer_yplus --velocity 50 --length 1.0 --density 1.225 --viscosity 1.8e-5 --yplus 1 --estimate-layers --growth 1.2
  python -m cfdautopipe.boundary_layer_yplus --kinematic-viscosity 1.4693877551020408e-5 --density 1.225 --velocity 50 --length 1.0 --yplus 1
  python -m cfdautopipe.boundary_layer_yplus --explain [--json]

说明:
  --explain 只打印输入指南/关联式/空气候选，不执行计算（即使同时给了计算参数）。
  典型空气候选（1.225/1.8e-5 等）只是候选，不会自动套用，也不伪造 user_confirmed。
  退出码: 0=ok；2=needs_input 或 invalid_input（含参数语法/数值转换错误）；3=out_of_range（仅外推参考）。
  关联式归属: 0.026 为 Cadence 页面实现（页面二手归给 White 5th ed. p.467，原书未核）；
  0.058 为 SimScale 页面 JS 经验常数（未在可核教材原文找到恰好同值）；0.370 仅据 CFD-Wiki
  Schultz-Grunov 列表；0.664/sqrt(Re) 为教科书标准层流局部式（未逐页核原书）。详见 --explain。
"""

_CONSOLE_TRANSLATE = str.maketrans(
    {
        "–": "-",
        "—": "-",
        "≈": "~",
        "≤": "<=",
        "≥": ">=",
        "×": "x",
        "→": "->",
        "·": "*",
        "²": "^2",
        "³": "^3",
        "µ": "u",
        "μ": "u",
        "ν": "nu",
        "ρ": "rho",
        "δ": "delta",
        "τ": "tau",
    }
)

_FLOAT_CLI_OPTIONS = (
    ("velocity", "velocity_m_s", "--velocity", "速度 U"),
    ("length", "characteristic_length_m", "--length", "特征长度 L"),
    ("density", "density_kg_m3", "--density", "密度 rho"),
    ("viscosity", "dynamic_viscosity_pa_s", "--viscosity", "动力黏度 mu"),
    (
        "kinematic_viscosity",
        "kinematic_viscosity_m2_s",
        "--kinematic-viscosity",
        "运动黏度 nu",
    ),
    ("yplus", "target_y_plus", "--yplus", "目标 y+"),
    ("growth", "growth_ratio", "--growth", "增长率 g"),
)


class _CLIArgumentError(Exception):
    """Internal exception used to render argparse errors as structured CLI output."""


class _YPlusArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise _CLIArgumentError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _YPlusArgumentParser(
        prog="python -m cfdautopipe.boundary_layer_yplus",
        description=_CLI_DESCRIPTION,
        epilog=_CLI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--velocity",
        metavar="U",
        default=None,
        help="边界层外缘速度（m/s，有限且 >0）",
    )
    parser.add_argument(
        "--length",
        metavar="L",
        default=None,
        help="平板局部 Re_x 的参考流向长度 x（m，有限且 >0）",
    )
    parser.add_argument(
        "--density",
        metavar="RHO",
        default=None,
        help="流体密度 rho（kg/m^3，有限且 >0）",
    )
    parser.add_argument(
        "--viscosity",
        metavar="MU",
        default=None,
        help="动力黏度 mu（Pa*s，有限且 >0）；与 --kinematic-viscosity 互斥",
    )
    parser.add_argument(
        "--kinematic-viscosity",
        dest="kinematic_viscosity",
        metavar="NU",
        default=None,
        help="运动黏度 nu（m^2/s，有限且 >0）；与 --viscosity 互斥，仍需 --density",
    )
    parser.add_argument(
        "--yplus",
        metavar="YPLUS",
        default=None,
        help="目标 y+（无量纲，有限且 >0）；必须由用户/模型确认，无静默默认",
    )
    parser.add_argument(
        "--correlation",
        metavar="ID",
        default=None,
        help=(
            "摩阻关联式 id（默认 schlichting_local；可选 white_0026/cadence_white_026、"
            "schlichting_gersten_0058/simscale_0058、schultz_grunov_0370、laminar_blasius）"
        ),
    )
    parser.add_argument(
        "--target-location",
        dest="target_location",
        metavar="VALUE",
        default=None,
        help=(
            "长度口径（默认 wall_distance，1x 单倍壁面距离；cell_centroid 或别名 "
            "cell_center_first_layer 为 2x 近似首层厚度）"
        ),
    )
    parser.add_argument(
        "--convention",
        metavar="VALUE",
        default=None,
        help="--target-location 的别名（wall_distance / cell_centroid / cell_center_first_layer）",
    )
    parser.add_argument(
        "--growth",
        metavar="G",
        default=None,
        help="棱柱层增长率 g（默认 1.2；合法 1<g<=1.5，g>1.3 警告）",
    )
    parser.add_argument(
        "--layers",
        metavar="N",
        default=None,
        help=(
            "显式棱柱层数（可选，严格整数 1..500）；按单倍 wall_distance_m 的几何级数"
            "算总厚/覆盖提示；与 --estimate-layers 互斥"
        ),
    )
    parser.add_argument(
        "--estimate-layers",
        dest="estimate_layers",
        action="store_true",
        help=(
            "开启 cchihin 启发式层数/总厚估算（默认关闭；仅湍流平板关联式；与 --layers 互斥；"
            "其 y1 为单倍 wall_distance_m）"
        ),
    )
    parser.add_argument(
        "--source",
        metavar="VALUE",
        default=None,
        help=(
            "输入来源声明（默认 unspecified；assumed_default 会带未确认警告；"
            "只有用户实际确认后才可传 user_confirmed）"
        ),
    )
    parser.add_argument(
        "--assume",
        action="append",
        metavar="TEXT",
        default=None,
        help="调用方附加假设说明，可重复传入",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="只向 stdout 输出干净的 JSON（错误/缺项同样输出结构化 JSON；退出码仍非零）",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="只打印输入指南、目标 y+ 分层说明、空气候选、关联式清单与引用，不执行计算",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"cfdautopipe.boundary_layer_yplus {MODULE_VERSION} (schema {SCHEMA_VERSION})",
    )
    return parser


def _json_text(obj: Any) -> str:
    # Pure-ASCII JSON is safe on every console/locale and remains clean machine-readable
    # JSON; json.loads restores all Chinese/English strings exactly.
    return json.dumps(obj, ensure_ascii=True, allow_nan=False, indent=2)


def _format_explain_human() -> str:
    guide = describe_inputs("zh")
    cats = describe_correlations("zh")
    suggestions = suggested_defaults("zh")
    lines: list[str] = [
        guide["title"],
        "=" * 68,
        "",
        "【适用范围与权威边界】",
        guide["scope_statement"],
        "",
        guide["authority_note"],
        "",
        "【“CFD Tools”名称核查】",
        guide["cfd_tools_note"],
        "",
        "【目标 y+ 分层建议（必须由用户/模型确认，无静默默认）】",
        guide["target_y_plus_summary"],
        "",
        "【输入指南】",
    ]
    for field in INPUT_FIELDS_ORDER:
        item = guide["inputs"][field]
        flags = [
            f"API={item['api_parameter']}",
            f"CLI={item['cli_option']}",
            f"符号={item['symbol']}",
            f"单位={item['unit']}",
        ]
        if item["required"]:
            flags.append("必需")
        else:
            flags.append("可选")
        if item["has_default"]:
            flags.append(f"默认={item['default']!r}")
        else:
            flags.append("无静默默认")
        if item["user_confirmation_required"]:
            flags.append("需用户确认")
        lines.append(f"- {field}  [{'；'.join(flags)}]")
        lines.append(f"  名称: {item['name']}")
        lines.append(f"  大白话: {item['plain']}")
        lines.append(f"  示例/参考: {item['example']}")
        lines.append(f"  常用说明: {item['common_reference']}")
        lines.append(f"  确认/追问: {item['confirm_guidance']}")
        lines.append(f"  合法约束: {item['constraints']}")
        if "target_levels" in item:
            for level_key in ("wall_resolved", "wall_function", "buffer_layer"):
                lv = item["target_levels"][level_key]
                lines.append(
                    f"    * {lv['label']}: {lv['typical_y_plus']}；{lv['note']}"
                )
        if field == "target_location":
            for opt, detail in item["options"].items():
                lines.append(
                    f"    * {opt} (height_factor={detail['height_factor']}): {detail['label']} - {detail['note']}"
                )
        if field == "correlation":
            lines.append("    * 完整公式/来源/适用范围/证据强度见下方【关联式清单】。")
        lines.append("")

    lines.extend(["【典型空气候选（只作展示/确认候选，不自动应用）】", guide["typical_air_reference"]["statement"], ""])
    for cand in suggestions["typical_air_candidates"]:
        lines.append(f"- {cand['id']}: {cand['label']}")
        lines.append(
            f"  rho={cand['rho_kg_m3']:.6g} kg/m^3, mu={cand['mu_Pa_s']:.6g} Pa*s, "
            f"nu={cand['nu_m2_s']:.6g} m^2/s"
        )
        lines.append(f"  来源/限制: {cand['source']}")
    lines.append("")
    lines.extend(["【建议工程选项（候选，不自动应用；target_y_plus 无默认）】", suggestions["note"], ""])
    opts = suggestions["engineering_options"]
    lines.append(
        "  correlation={correlation!r}, target_location={target_location!r}, growth_ratio={growth_ratio!r}, "
        "estimate_layers={estimate_layers!r}, layer_count={layer_count!r}".format(**opts)
    )
    lines.append("")
    lines.extend(["【对话收集流程（供 LLM/助手）】"])
    for idx, step in enumerate(guide["workflow"], start=1):
        lines.append(f"  {idx}. {step}")
    lines.append("")
    lines.extend(["【关联式清单（公式/来源/适用范围/证据强度）】"])
    for row in cats["correlations"]:
        alias = f"；别名={', '.join(row['aliases'])}" if row["aliases"] else ""
        default = "；默认" if row["is_default"] else ""
        lines.append(f"- {row['id']}{default}{alias}")
        lines.append(f"  Cf: {row['formula']}；假定流态: {row['assumed_regime']}")
        lines.append(f"  名称: {row['label']}")
        lines.append(f"  来源: {row['source']}")
        lines.append(f"  适用范围: {row['applicable_re_range']}")
        lines.append(f"  证据强度/限制: {row['evidence_strength']}")
        for caveat in row["caveats"]:
            lines.append(f"    - {caveat}")
        if row["source_urls"]:
            lines.append("    URL: " + "; ".join(row["source_urls"]))
        lines.append("")
    lines.append("【口径与单位】")
    for key, value in guide["units_and_conventions"].items():
        lines.append(f"- {key}: {value}")
    lines.append("")
    lines.append(f"【API 示例】{guide['api_usage_example']}")
    lines.append(guide["reference_pointer"])
    lines.append("")
    lines.append("【引用来源（含未核实/二手说明）】")
    for ref in cats["references"]:
        lines.append(f"- [{ref['key']}] {ref['citation']}")
        lines.append(f"  用途/限制: {ref['used_for']}")
        if ref["urls"]:
            lines.append("  URL: " + "; ".join(ref["urls"]))
        lines.append(f"  本地证据快照: {ref['evidence_snapshot']}")
    return "\n".join(lines)


def _format_nonresult_human(result: dict[str, Any]) -> str:
    status = result.get("status")
    lines = [f"状态: {status}", result.get("message", "")]
    if status == "needs_input":
        lines.append("")
        lines.append("缺少的必需输入：")
        for req in result.get("missing_requirements", []):
            lines.append(
                f"- {req['field']}（CLI {req['cli_option']}；符号 {req['symbol']}；单位 {req['unit']}；"
                "无静默默认）"
            )
            lines.append(f"  名称: {req['name_zh']} / {req['name_en']}")
            lines.append(f"  含义: {req['meaning_zh']}")
            lines.append(f"  示例: {req['example_zh']}")
            if req.get("alternative_field"):
                lines.append(f"  替代: {req['alternative_note_zh']}")
            if req.get("user_confirmation_required"):
                lines.append("  此字段需由用户/模型确认，不能自动猜测。")
        if result.get("suggestion_note"):
            lines.append("")
            lines.append(result["suggestion_note"])
    elif status == "invalid_input":
        lines.append("")
        lines.append("字段级错误：")
        for err in result.get("errors", []):
            received = (
                f"；收到: {err['received_repr']}" if "received_repr" in err else ""
            )
            lines.append(
                f"- [{err['field']}] {err['code']}: {err['message_zh']}{received}"
            )
        if result.get("missing_inputs"):
            lines.append("同时缺少输入: " + ", ".join(result["missing_inputs"]))
    if result.get("hint"):
        lines.extend(["", result["hint"]])
    return "\n".join(lines)


def _format_result_human(result: dict[str, Any]) -> str:
    if result.get("status") not in ("ok", "out_of_range"):
        return _format_nonresult_human(result)
    inp = result["inputs"]
    res = result["results"]
    val = result["validity"]
    prov = result["provenance"]
    lines: list[str] = [
        f"状态: {result['status']}（模型适用范围: {val['status']}）",
        result["message"],
    ]
    if result["status"] == "out_of_range":
        lines.extend(
            [
                "",
                "!! 注意：以下数字仅为外推/公式对照参考，不属于合格工程初值；",
                "!! 请先确认流态、关联式、目标 y+ 与压缩性限制，并在求解后检查实际 y+ 分布。",
            ]
        )
    lines.extend(["", "【输入回显（SI）】"])
    lines.append(
        f"  U = {inp['U_inf_m_s']:.6g} m/s；L = {inp['L_ref_m']:.6g} m；"
        f"rho = {inp['rho_kg_m3']:.6g} kg/m^3"
    )
    mu_in = "未提供（由 rho*nu 换算）" if inp["mu_Pa_s"] is None else f"{inp['mu_Pa_s']:.6g} Pa*s"
    nu_in = "未提供（由 mu/rho 换算）" if inp["nu_input_m2_s"] is None else f"{inp['nu_input_m2_s']:.6g} m^2/s"
    lines.append(f"  mu 输入 = {mu_in}；nu 输入 = {nu_in}")
    lines.append(
        f"  target_yplus = {inp['target_yplus']:.6g}（无量纲）；correlation = {inp['correlation']}；"
        f"target_location = {inp['target_location']}（height_factor={res['height_factor']:g}）"
    )
    lines.append(
        f"  growth_ratio = {inp['growth_ratio']:.6g}；estimate_layers = {inp['estimate_layers']}；"
        f"layer_count = {inp['layer_count'] if inp['layer_count'] is not None else '未指定'}"
    )
    lines.append(
        f"  source = {inp['source']}（user_confirmed={str(prov['user_confirmed']).lower()}；"
        f"{prov['confirmation_note']}）"
    )
    lines.extend(["", "【计算结果（内部全精度；此处约 6 位有效数字）】"])
    lines.append(
        f"  Re = {res['Re']:.6g}；nu = {res['nu_m2_s']:.6g} m^2/s；"
        f"等效 mu = {res['mu_Pa_s']:.6g} Pa*s"
    )
    lines.append(
        f"  Cf = {res['Cf']:.6g}（{val['correlation_id']}）；tau_w = {res['tau_w_Pa']:.6g} Pa；"
        f"u_tau = {res['u_tau_m_s']:.6g} m/s"
    )
    lines.append(
        f"  wall_distance = {res['wall_distance_m']:.6g} m = {res['wall_distance_mm']:.6g} mm "
        f"= {res['wall_distance_um']:.6g} um (micron)  [单倍物理壁面距离]"
    )
    lines.append(
        f"  first_cell_height = {res['first_cell_height_m']:.6g} m = {res['first_cell_height_mm']:.6g} mm "
        f"= {res['first_cell_height_um']:.6g} um (micron)  [height_factor={res['height_factor']:g}；"
        f"target_location={inp['target_location']}]"
    )
    if res["delta_m"] is not None:
        lines.append(
            f"  delta99 estimate = {res['delta_m']:.6g} m = {res['delta_mm']:.6g} mm = "
            f"{res['delta_um']:.6g} um；n_layers = {res['n_layers']}；"
            f"total_stack_height = {res['total_stack_height_m']:.6g} m = {res['total_stack_height_mm']:.6g} mm"
        )
        lines.append(
            f"  堆叠基准 = {res['layer_stack_basis']}（单倍 wall_distance；不混用 x2 first_cell_height）；"
            f"coverage_ratio = {res['stack_coverage_ratio']:.6g}；"
            f"covers_delta_estimate = {res['stack_covers_delta_estimate']}"
        )
    else:
        lines.append("  层数/总厚/δ99 覆盖提示未启用（estimate_layers=false 且未给 layer_count）。")
    lines.extend(["", "【公式、流态与适用范围】"])
    lines.append(f"  Cf 公式: {val['correlation_id']} -> {prov['correlation_formula']}")
    lines.append(f"  流态判定: {val['regime_detected']}（Re_L < 5e5 层流区；5e5 <= Re_L < 1e6 过渡带；Re_L >= 1e6 湍流区；工程阈值假设）")
    lines.append(f"  关联式来源: {prov['correlation_source']}")
    lines.append(f"  关联式 Re 范围/说明: {val['correlation_re_range']}")
    if val["out_of_range_reasons"]:
        lines.append("  超范围/外推原因代码: " + ", ".join(val["out_of_range_reasons"]))
    lines.extend(["", "【假设】"])
    for item in result["assumptions"]:
        lines.append(f"  - {item}")
    lines.extend(["", "【警告】"])
    if result["warnings"]:
        for warn in result["warnings"]:
            lines.append(f"  - [{warn['severity']}/{warn['code']}] {warn['message']}")
    else:
        lines.append("  无显式警告；但实际 y+ 仍必须在求解后检查，不能把本结果当成保证。")
    lines.extend(["", "【敏感性说明（同一 Re_L 下切换关联式；仅说明公式选择差异，非真实误差置信区间）】"])
    for row in result["sensitivity"]["rows"]:
        marker = "*" if row["correlation"] == result["sensitivity"]["selected_correlation"] else " "
        if row["available"]:
            lines.append(
                f" {marker} {row['correlation']}: Cf={row['Cf']:.6g}, u_tau={row['u_tau_m_s']:.6g} m/s, "
                f"wall_distance={row['wall_distance_um']:.6g} um, first_cell_height={row['first_cell_height_um']:.6g} um, "
                f"相对所选={row['relative_to_selected_pct']:+.3f}%；{row['note_zh']}"
            )
        else:
            lines.append(f" {marker} {row['correlation']}: {row['note_zh']}")
    lines.append(
        "  说明: 同一基准下公开湍流式单倍距离差异约 13% 量级；流态错配可差约 2 倍，x1/x2 口径差 2 倍。"
    )
    lines.extend(["", "【常用目标 y+ 档位参考】"])
    lines.append("  " + result["reference_y_plus_table"]["qualifier"])
    for row in result["reference_y_plus_table"]["rows"]:
        if row["available"]:
            lines.append(
                f"  y+={row['target_y_plus']:g}: wall_distance={row['wall_distance_um']:.6g} um "
                f"({row['wall_distance_mm']:.6g} mm)；first_cell_height={row['first_cell_height_um']:.6g} um "
                f"({row['first_cell_height_mm']:.6g} mm, height_factor={res['height_factor']:g})"
            )
        else:
            lines.append(f"  y+={row['target_y_plus']:g}: 当前数值范围下不可用")
    lines.extend(
        [
            "",
            "【来源与提醒】",
            f"  source={inp['source']}；user_confirmed（调用方声明）={str(prov['user_confirmed']).lower()}；"
            "本模块无法独立核验确认过程。",
            "  调研报告快照: " + prov["research_snapshot"]["report_path"]
            + "（SHA256=" + prov["research_snapshot"]["report_sha256"] + "）",
            f"  {prov['cfd_tools_attribution_note']}",
            "  本工具仅给平板摩阻初值；求解后请查看壁面 y+ 分布(min/max/avg)、边界层内层数/增长率/网格质量与网格收敛。",
        ]
    )
    return "\n".join(lines)


def _exit_code_for_status(status: str) -> int:
    if status == "ok":
        return 0
    if status == "out_of_range":
        return 3
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns process exit code (0 ok, 2 input issues, 3 out_of_range)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            # Emit UTF-8 consistently for interactive terminals and captured pipes.
            # Python's Windows console writer already uses UTF-8; doing it explicitly
            # also avoids GBK/ cp1252 mismatch when another process captures stdout.
            stream.reconfigure(
                encoding="utf-8",
                errors="backslashreplace" if stream is sys.stdout else "replace",
            )
        except (AttributeError, ValueError):
            pass
    parser = _build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = parser.parse_args(raw_argv)
    except _CLIArgumentError as exc:
        cli_err = _err(
            "cli_arguments",
            "invalid_cli_usage",
            f"命令行参数错误：{exc}。可运行 --help 或 --explain 查看用法/输入指南。",
            (
                f"Command-line argument error: {exc}. Run --help or --explain for "
                "usage/input guidance."
            ),
        )
        if "--json" in raw_argv:
            sys.stdout.write(_json_text(_invalid_input_response([cli_err])) + "\n")
        else:
            sys.stderr.write(parser.format_usage())
            sys.stderr.write(f"错误: {exc}\n")
        return 2

    if args.explain:
        if args.as_json:
            bundle = {
                "guide": describe_inputs("zh"),
                "correlations": describe_correlations("zh"),
                "suggested_defaults": suggested_defaults("zh"),
            }
            sys.stdout.write(_json_text(bundle) + "\n")
        else:
            sys.stdout.write(_format_explain_human().translate(_CONSOLE_TRANSLATE) + "\n")
        return 0

    kwargs: dict[str, Any] = {}
    conversion_errors: list[dict[str, Any]] = []
    for attr, field, option, label in _FLOAT_CLI_OPTIONS:
        raw = getattr(args, attr)
        if raw is None:
            continue
        try:
            kwargs[field] = float(raw)
        except (TypeError, ValueError, OverflowError):
            conversion_errors.append(
                _err(
                    field,
                    "not_a_number",
                    (
                        f"{option} 的值必须是可解析的数值（{label}，SI 单位）；"
                        f"收到 {_safe_repr(raw)}。"
                    ),
                    (
                        f"The value of {option} must be parseable as a number "
                        f"({label}, SI units); received {_safe_repr(raw)}."
                    ),
                    raw,
                )
            )
    if args.layers is not None:
        try:
            # Reject non-integer spellings such as "10.0" or "1e1" just like the API rejects floats.
            stripped = args.layers.strip()
            if not stripped or not (
                stripped.isdigit()
                or (
                    stripped[0] in "+-"
                    and len(stripped) > 1
                    and stripped[1:].isdigit()
                )
            ):
                raise ValueError("not an integer")
            kwargs["layer_count"] = int(stripped, 10)
        except (TypeError, ValueError, OverflowError):
            conversion_errors.append(
                _err(
                    "layer_count",
                    "not_an_integer",
                    (
                        f"--layers 必须是严格整数（不接受 10.0、科学记数法或文本），"
                        f"正整数范围 1..{MAX_LAYER_COUNT}；收到 {_safe_repr(args.layers)}。"
                    ),
                    (
                        "--layers must be a strict integer (not 10.0, scientific notation or text) "
                        f"in 1..{MAX_LAYER_COUNT}; received {_safe_repr(args.layers)}."
                    ),
                    args.layers,
                )
            )
    if args.correlation is not None:
        kwargs["correlation"] = args.correlation
    if args.target_location is not None:
        kwargs["target_location"] = args.target_location
    if args.convention is not None:
        kwargs["convention"] = args.convention
    if args.estimate_layers:
        kwargs["estimate_layers"] = True
    if args.source is not None:
        kwargs["source"] = args.source
    if args.assume is not None:
        kwargs["assumptions"] = args.assume

    if conversion_errors:
        result = _invalid_input_response(conversion_errors)
    else:
        result = estimate_boundary_layer(**kwargs)

    if args.as_json:
        sys.stdout.write(_json_text(result) + "\n")
    else:
        text = (
            _format_result_human(result)
            if result.get("status") in ("ok", "out_of_range")
            else _format_nonresult_human(result)
        )
        sys.stdout.write(text.translate(_CONSOLE_TRANSLATE) + "\n")
    return _exit_code_for_status(str(result.get("status", "invalid_input")))


__all__ = [
    "SCHEMA_VERSION",
    "MODULE_VERSION",
    "DEFAULT_CORRELATION",
    "CORRELATION_IDS",
    "CORRELATION_ALIASES",
    "CORRELATIONS",
    "REFERENCES",
    "INPUT_GUIDE",
    "INPUT_FIELDS_ORDER",
    "DEFAULT_GROWTH_RATIO",
    "DEFAULT_TARGET_LOCATION",
    "TARGET_LOCATION_HEIGHT_FACTOR",
    "estimate_boundary_layer",
    "y_plus_first_layer",
    "describe_inputs",
    "describe_correlations",
    "suggested_defaults",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
