"""Pure tests for the live residual-rebound kill signal."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.convergence import check_divergence


def test_rebound_after_min_iter():
    assert check_divergence([1e-2, 2e-2, 3e-2, 4e-2, 5e-2], 60) is True


def test_one_wiggle_is_not_enough():
    assert check_divergence([1e-2, 3e-2, 2e-2, 4e-2, 5e-2], 60) is False


def test_early_rebound_is_ignored():
    assert check_divergence([1e-2, 2e-2, 3e-2, 4e-2, 5e-2], 30) is False


def test_hard_value_after_hard_iter():
    assert check_divergence([1.2], 120) is True
    assert check_divergence([1.2], 90) is False


def test_nonfinite_does_not_trigger():
    assert check_divergence([float("nan"), float("inf")], 200) is False


if __name__ == "__main__":
    test_rebound_after_min_iter()
    test_one_wiggle_is_not_enough()
    test_early_rebound_is_ignored()
    test_hard_value_after_hard_iter()
    test_nonfinite_does_not_trigger()
    print("all divergence checks passed (5)")
