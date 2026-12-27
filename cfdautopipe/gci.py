"""Three-grid GCI / Richardson-extrapolation calculator (offline only).

Implements the procedure and notation of Celik et al., "Procedure for
Estimation and Reporting of Discretization Uncertainty in CFD," ASME
Journal of Fluids Engineering 130(7), 078001 (2008), DOI 10.1115/1.2960953
(the public calculator is an offline post-processor; this module does not add literature evidence entries).

This module is a post-processor for user-supplied grids and QoI values.  It
does not create grids, run solvers, or claim that any particular case is in
the asymptotic range.  GCI estimates discretisation uncertainty only; it
does NOT include modelling, boundary-condition, statistical, or experimental
uncertainty.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence
import math


def representative_grid_spacing(samples: Sequence[float], *, dimension: int = 3) -> float:
    """Return Celik's representative grid spacing h from cell volumes (3D)
    or face areas (2D).

    ``samples`` are the individual cell volumes (dimension=3) or face areas
    (dimension=2); h = (mean sample)^(1/dimension).
    """
    if dimension not in (2, 3):
        raise ValueError("dimension must be 2 or 3")
    if not samples:
        raise ValueError("samples must be non-empty")
    vals = [float(x) for x in samples]
    if any((not math.isfinite(v)) or v <= 0 for v in vals):
        raise ValueError("samples must be finite and positive")
    return (sum(vals) / len(vals)) ** (1.0 / dimension)


def _apparent_order(phi1: float, phi2: float, phi3: float,
                    r21: float, r32: float) -> tuple[float, float, float]:
    """Solve Celik Eq. (3a)-(3c) by fixed-point iteration.

    Returns (p, eps21, eps32).  Raises ValueError for zero/oscillatory
    changes, which cannot be assigned a positive apparent order by this
    procedure without further treatment.
    """
    e21 = phi2 - phi1
    e32 = phi3 - phi2
    if e21 == 0.0 or e32 == 0.0:
        raise ValueError("zero solution change between grids; check grid/QoI")
    ratio = e32 / e21
    if ratio < 0.0:
        raise ValueError("oscillatory grid convergence (eps32/eps21 < 0); "
                         "do not report a positive apparent order without a suitable treatment")
    s = 1.0 if ratio > 0.0 else 0.0
    p = abs(math.log(abs(ratio))) / math.log(r21)  # first term, q(p) omitted
    if not math.isfinite(p) or p <= 0.0:
        raise ValueError("could not initialize positive apparent order")
    for _ in range(200):
        # q(p) in Celik's Eq. (3b); s = sign(eps32/eps21) = +1 here.
        num = r21 ** p - s
        den = r32 ** p - s
        if num <= 0.0 or den <= 0.0:
            raise ValueError("apparent order iteration left the valid domain")
        q = math.log(num / den)
        p_new = abs(math.log(abs(ratio)) + q) / math.log(r21)
        if not math.isfinite(p_new) or p_new <= 0.0:
            raise ValueError("apparent order is not positive/finite")
        if abs(p_new - p) <= 1e-12 * max(1.0, abs(p_new)):
            return p_new, e21, e32
        p = p_new
    # Fixed-point convergence is expected for well-behaved three-grid sets.
    raise ValueError("apparent-order fixed-point iteration did not converge")


def gci_three_grid(
    h: Sequence[float | Mapping[str, Any]],
    phi: Sequence[float],
    *,
    fs: float | None = None,
    formal_order: float | None = None,
) -> dict[str, Any]:
    """Compute Celik (2008) three-grid apparent order and GCI.

    Parameters
    ----------
    h, phi:
        Three representative grid spacings and the corresponding QoI values,
        any input order (sorted by increasing h internally: h1<h2<h3,
        phi1=finest, phi3=coarsest).  ``h`` entries may also be mappings
        with ``{"h": value}`` or ``{"cells": n}``/``{"samples": [...]}``
        (the latter two are converted to h only when unambiguous; prefer
        explicit representative h values).
    fs:
        Safety factor.  If omitted, 1.25 is used only when ``formal_order``
        is supplied and |p_obs-p_formal|/p_formal <= 0.1; otherwise the
        conservative 3.0 is used.  Pass an explicit value to override.
    formal_order:
        Formal order of accuracy of the discretisation (optional).  It is
        only used for the Fs rule; the reported p is the observed order.

    Returns a JSON-safe dict with the formula values and explicit caveats.
    Raises ValueError for invalid inputs, non-monotone solutions, or a
    non-positive apparent order.  The result is never a validation claim.
    """
    if len(h) != 3 or len(phi) != 3:
        raise ValueError("exactly three grids/QoIs are required for this three-grid GCI")
    hs: list[float] = []
    for item in h:
        if isinstance(item, Mapping):
            if "h" not in item:
                raise ValueError("mapping h entries must contain explicit representative h")
            item = item["h"]
        val = float(item)
        if not math.isfinite(val) or val <= 0.0:
            raise ValueError("h values must be finite and positive")
        hs.append(val)
    phis = [float(x) for x in phi]
    if any(not math.isfinite(v) for v in phis):
        raise ValueError("phi values must be finite")
    order = sorted(range(3), key=lambda i: hs[i])
    h1, h2, h3 = (hs[i] for i in order)
    phi1, phi2, phi3 = (phis[i] for i in order)
    if not (h1 < h2 < h3):
        raise ValueError("three distinct grid spacings are required (h1<h2<h3)")
    r21 = h2 / h1
    r32 = h3 / h2
    if r21 <= 1.0 or r32 <= 1.0:
        raise ValueError("grid refinement ratios must exceed 1")
    p, e21, e32 = _apparent_order(phi1, phi2, phi3, r21, r32)
    if fs is None:
        if formal_order is not None and formal_order > 0:
            rel = abs(p - float(formal_order)) / float(formal_order)
            fs_used = 1.25 if rel <= 0.1 else 3.0
            fs_reason = "formal_order within 10% -> 1.25" if rel <= 0.1 else "formal_order differs >10% -> 3.0"
        else:
            fs_used = 3.0
            fs_reason = "no formal order supplied -> conservative 3.0"
    else:
        fs_used = float(fs)
        if not math.isfinite(fs_used) or fs_used <= 0:
            raise ValueError("fs must be finite and positive")
        fs_reason = "explicit user-supplied Fs"
    rp = r21 ** p
    rp32 = r32 ** p
    if rp <= 1.0 or rp32 <= 1.0:
        raise ValueError("r^p must exceed 1")
    phi_ext21 = (rp * phi1 - phi2) / (rp - 1.0)
    phi_ext32 = (rp32 * phi2 - phi3) / (rp32 - 1.0)
    e_a21 = abs((phi1 - phi2) / phi1) if phi1 != 0.0 else None
    e_a32 = abs((phi2 - phi3) / phi2) if phi2 != 0.0 else None
    e_ext21 = abs((phi_ext21 - phi1) / phi_ext21) if phi_ext21 != 0.0 else None
    gci_fine = (fs_used * abs((phi1 - phi2) / phi1) / (rp - 1.0)) if phi1 != 0.0 else None
    gci_medium = (fs_used * abs((phi2 - phi3) / phi2) / (rp32 - 1.0)) if phi2 != 0.0 else None
    return {
        "schema": "cfdautopipe.gci_three_grid.v1",
        "method": "Celik et al. 2008, ASME J. Fluids Eng. 130(7) 078001",
        "doi": "10.1115/1.2960953",
        "h": [h1, h2, h3],
        "phi": [phi1, phi2, phi3],
        "r21": r21,
        "r32": r32,
        "phi_ext21": phi_ext21,
        "phi_ext32": phi_ext32,
        "apparent_order_p": p,
        "eps21": e21,
        "eps32": e32,
        "e_a21": e_a21,
        "e_a32": e_a32,
        "e_ext21": e_ext21,
        "safety_factor": fs_used,
        "safety_factor_reason": fs_reason,
        "GCI_fine_21": gci_fine,
        "GCI_medium_32": gci_medium,
        "discretization_uncertainty_only": True,
        "includes_model_or_experimental_uncertainty": False,
        "meets_celik_asymptotic_range_claim": False,
        "note_zh": "仅离散误差的 Celik 三网格 GCI 后处理；不替代网格无关性证明/模型验证/实验不确定度，不给出验证级通过结论。",
        "note_en": "Celik three-grid GCI for discretisation uncertainty only; not a mesh-independence proof, model validation, or experimental uncertainty estimate.",
    }


def render_gci_report(result: Mapping[str, Any]) -> str:
    """Small human-readable summary (for docs/CLI experiments; no claims)."""
    return "\n".join([
        "Three-grid GCI (Celik et al. 2008, DOI 10.1115/1.2960953)",
        f"h = {result['h']}; r21={result['r21']:.6g}, r32={result['r32']:.6g}",
        f"phi = {result['phi']}",
        f"apparent order p = {result['apparent_order_p']:.6g}",
        f"phi_ext21 = {result['phi_ext21']:.6g}, phi_ext32 = {result['phi_ext32']:.6g}",
        f"GCI_fine_21 = {result.get('GCI_fine_21')}",
        f"GCI_medium_32 = {result.get('GCI_medium_32')}",
        f"Fs = {result['safety_factor']:.3g} ({result['safety_factor_reason']})",
        "Scope: discretisation uncertainty only; excludes modelling/experimental uncertainty.",
    ])
