"""C10 moments + C2 y+ wiring (fake session, no ANSYS).

Probe facts (2025 R1): get_forces option in [forces, moments,
center-of-pressure]; get_area_weighted_avg(report_of="y-plus") returns a value.

Run: python tests/test_moments_yplus_wiring.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig
from cfdautopipe.service.solve import (_extract_moments, _extract_yplus,
                                       format_moments, format_yplus)

RAW_M = {
    "w1": {"total-moment": [1.0, 2.0, 3.0],
           "total-moment-coeff": [0.1, 0.2, 0.3]},
    "w2": {"total-moment": [4.0, 5.0, 6.0],
           "total-moment-coeff": [0.4, 0.5, 0.6]},
    "net": {"total-moment": [99.0, 99.0, 99.0]},
}


def _sess(get_forces=None, yplus=None):
    report = SimpleNamespace(get_forces=get_forces or (lambda **k: RAW_M))
    si = SimpleNamespace(get_area_weighted_avg=yplus or (
        lambda **k: {"airfoil_upper": 30.0, "Net": 30.0}))
    report.surface_integrals = si
    return SimpleNamespace(settings=SimpleNamespace(
        results=SimpleNamespace(report=report)))


def test_moments_net_sum_and_option():
    seen = {}

    def gf(**kw):
        seen.update(kw)
        return RAW_M

    cfg = SimulationConfig.from_dict({
        "name": "m", "results": {"moments": ["w1", "w2"],
                                 "moment_center": [1.0, 2.0, 3.0]}})
    data = _extract_moments(_sess(gf), cfg)
    assert seen["option"] == "moments"
    assert seen["momentum_center"] == [1.0, 2.0, 3.0]
    assert data["moments_complete"] is True
    assert all(abs(a - b) < 1e-9
               for a, b in zip(data["net_total_moment"], [5.0, 7.0, 9.0]))
    assert all(abs(a - b) < 1e-9
               for a, b in zip(data["net_total_moment_coeff"],
                               [0.5, 0.7, 0.9]))
    text = format_moments(data)
    assert "Net 总力矩" in text and "w1" in text


def test_moments_none_when_unconfigured():
    cfg = SimulationConfig.from_dict({"name": "m"})
    assert _extract_moments(_sess(), cfg) is None


def test_yplus_query_and_format():
    seen = {}

    def aw(**kw):
        seen.update(kw)
        return {"airfoil_upper": 30.0, "Net": 30.0}

    cfg = SimulationConfig.from_dict({
        "name": "y", "results": {"forces": ["airfoil_upper"]}})
    data = _extract_yplus(_sess(yplus=aw), cfg)
    assert seen["report_of"] == "y-plus"
    assert seen["surface_names"] == ["airfoil_upper"]
    assert data["complete"] is True and data["per_surface"]["airfoil_upper"] == 30.0
    assert "y+ 实测" in format_yplus(data)


if __name__ == "__main__":
    test_moments_net_sum_and_option()
    test_moments_none_when_unconfigured()
    test_yplus_query_and_format()
    print("all moments/y+ wiring tests passed")
