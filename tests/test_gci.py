#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Offline unit checks for the literature-based three-grid GCI calculator."""
from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.gci import (  # noqa: E402
    gci_three_grid,
    render_gci_report,
    representative_grid_spacing,
)


def test_representative_grid_spacing() -> None:
    h2 = representative_grid_spacing([1.0, 3.0], dimension=2)
    assert abs(h2 - math.sqrt(2.0)) < 1e-12
    h3 = representative_grid_spacing([1.0, 7.0], dimension=3)
    assert abs(h3 - (4.0 ** (1.0 / 3.0))) < 1e-12
    for bad in ([], [1.0, 0.0], [-1.0], [float("nan")]):
        try:
            representative_grid_spacing(bad, dimension=3)
        except ValueError:
            pass
        else:
            raise AssertionError(f"bad spacing samples accepted: {bad}")
    try:
        representative_grid_spacing([1.0], dimension=4)
    except ValueError:
        pass
    else:
        raise AssertionError("bad dimension accepted")


def test_exact_second_order_three_grid() -> None:
    # phi(h) = 10 + 1.5 h^2 at h = 1, 2, 4; r21=r32=2, phi=[11.5,16,34].
    out = gci_three_grid([1.0, 2.0, 4.0], [11.5, 16.0, 34.0], formal_order=2.0)
    assert abs(out["apparent_order_p"] - 2.0) < 1e-10, out["apparent_order_p"]
    assert abs(out["phi_ext21"] - 10.0) < 1e-8, out["phi_ext21"]
    assert abs(out["phi_ext32"] - 10.0) < 1e-8, out["phi_ext32"]
    assert abs(out["r21"] - 2.0) < 1e-12 and abs(out["r32"] - 2.0) < 1e-12
    assert abs(out["GCI_fine_21"] - (1.25 * (4.5 / 11.5) / 3.0)) < 1e-12
    assert abs(out["GCI_medium_32"] - (1.25 * (18.0 / 16.0) / 3.0)) < 1e-12
    assert out["safety_factor"] == 1.25
    assert out["discretization_uncertainty_only"] is True
    assert out["includes_model_or_experimental_uncertainty"] is False
    assert out["meets_celik_asymptotic_range_claim"] is False
    # Input order must not matter; the calculator sorts by increasing h.
    rev = gci_three_grid([4.0, 1.0, 2.0], [34.0, 11.5, 16.0], formal_order=2.0)
    assert abs(rev["apparent_order_p"] - 2.0) < 1e-10
    assert abs(rev["GCI_fine_21"] - out["GCI_fine_21"]) < 1e-12
    # Mapping input with explicit h is accepted.
    mapped = gci_three_grid([{"h": 1.0}, {"h": 2.0}, {"h": 4.0}], [11.5, 16.0, 34.0], formal_order=2.0)
    assert abs(mapped["apparent_order_p"] - 2.0) < 1e-10


def test_safety_factor_rules_and_explicit_override() -> None:
    phi = [11.5, 16.0, 34.0]
    h = [1.0, 2.0, 4.0]
    assert gci_three_grid(h, phi)["safety_factor"] == 3.0  # no formal order -> conservative
    far = gci_three_grid(h, phi, formal_order=1.2)
    assert far["safety_factor"] == 3.0 and "differs" in far["safety_factor_reason"]
    close = gci_three_grid(h, phi, formal_order=1.95)  # p=2 within 10%
    assert close["safety_factor"] == 1.25
    explicit = gci_three_grid(h, phi, fs=2.0)
    assert explicit["safety_factor"] == 2.0
    assert abs(explicit["GCI_fine_21"] - (2.0 * (4.5 / 11.5) / 3.0)) < 1e-12


def test_non_asymptotic_or_invalid_sets_fail_loudly() -> None:
    # Oscillatory convergence (eps32/eps21 < 0)
    try:
        gci_three_grid([1.0, 2.0, 4.0], [11.5, 17.0, 16.0])
    except ValueError as e:
        assert "oscillatory" in str(e).lower()
    else:
        raise AssertionError("oscillatory set accepted")
    # Zero change
    try:
        gci_three_grid([1.0, 2.0, 4.0], [10.0, 10.0, 12.0])
    except ValueError:
        pass
    else:
        raise AssertionError("zero change accepted")
    for h, phi in (
        ([1.0, 2.0], [1.0, 2.0]),
        ([1.0, 1.0, 2.0], [1.0, 2.0, 3.0]),
        ([0.0, 1.0, 2.0], [1.0, 2.0, 3.0]),
        ([1.0, 2.0, 4.0], [1.0, float("nan"), 3.0]),
        ([1.0, 2.0, 4.0], [3.0, 2.0, 1.0]),  # decreasing/invalid order >1 here p would be complex/nonpositive
        ([{"h": 1.0}, {"h": 2.0}, {"cells": 4}], [1.0, 2.0, 3.0]),
    ):
        try:
            gci_three_grid(h, phi)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid input accepted: h={h}, phi={phi}")
    try:
        gci_three_grid([1.0, 2.0, 4.0], [11.5, 16.0, 34.0], fs=0)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid Fs accepted")


def test_render_and_literature_scope() -> None:
    out = gci_three_grid([1.0, 2.0, 4.0], [11.5, 16.0, 34.0], formal_order=2.0)
    text = render_gci_report(out)
    assert "10.1115/1.2960953" in text and "apparent order" in text
    assert "discretisation uncertainty only" in text
    assert "not validation" in out["note_en"] or "not a mesh-independence proof" in out["note_en"]


def main() -> int:
    checks = [
        test_representative_grid_spacing,
        test_exact_second_order_three_grid,
        test_safety_factor_rules_and_explicit_override,
        test_non_asymptotic_or_invalid_sets_fail_loudly,
        test_render_and_literature_scope,
    ]
    for fn in checks:
        fn()
        print("ok ", fn.__name__)
    print(f"all GCI calculator tests passed ({len(checks)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
