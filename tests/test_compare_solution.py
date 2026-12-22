"""Slice 4 ④: the perturbation verdict enum is fixed BEFORE any live run.

三态：响亮 / 静默错误 / 静默等价（+ 无法判定 when a metric is missing）。
Threshold is relative to the default; integral preferred, residual L2 fallback.

Run: python tests/test_compare_solution.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from compare_solution import VERDICTS, classify  # noqa: E402


def test_enum_is_locked():
    assert VERDICTS == ("响亮", "静默错误", "静默等价", "无法判定")


def test_loud_when_diverged_or_errored():
    base = {"ok": True, "integral": 1.0}
    assert classify(base, {"ok": True, "diverged": True, "integral": 9.0})["verdict"] == "响亮"
    assert classify(base, {"ok": False, "integral": 1.0})["verdict"] == "响亮"
    assert classify({"ok": True, "errored": True, "integral": 1.0}, base)["verdict"] == "响亮"


def test_silent_wrong_above_threshold():
    base = {"ok": True, "integral": 1.0}
    pert = {"ok": True, "integral": 1.05}          # 5% >= 1%
    r = classify(base, pert, metric="integral", rel_tol=0.01)
    assert r["verdict"] == "静默错误" and abs(r["rel"] - 0.05) < 1e-9


def test_silent_equivalent_below_threshold():
    base = {"ok": True, "integral": 1.0}
    pert = {"ok": True, "integral": 1.001}         # 0.1% < 1%
    assert classify(base, pert, rel_tol=0.01)["verdict"] == "静默等价"


def test_residual_fallback_metric():
    base = {"ok": True, "residuals_l2": 1e-4}
    pert = {"ok": True, "residuals_l2": 5e-4}      # 4x
    r = classify(base, pert, metric="residuals_l2", rel_tol=1e-3)
    assert r["verdict"] == "静默错误"


def test_missing_metric_is_undecidable():
    assert classify({"ok": True}, {"ok": True}, metric="integral")["verdict"] == "无法判定"


if __name__ == "__main__":
    test_enum_is_locked()
    test_loud_when_diverged_or_errored()
    test_silent_wrong_above_threshold()
    test_silent_equivalent_below_threshold()
    test_residual_fallback_metric()
    test_missing_metric_is_undecidable()
    print("all compare-solution tests passed")
