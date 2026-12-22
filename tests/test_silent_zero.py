"""Tests for the "never silently replace an explicit value" fixes (item 3).

Run: python tests/test_silent_zero.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import validation
from cfdautopipe.config import SimulationConfig
from cfdautopipe.service.common import _num


def _cfg(**fluid_over):
    fluid = {"density": None, "viscosity": None, "operating_pressure": 101325.0}
    fluid.update(fluid_over)
    return SimulationConfig.from_dict({"name": "z", "fluid": fluid})


def test_num_only_defaults_none():
    assert _num(None, 1.225) == 1.225
    assert _num(0, 1.225) == 0
    assert _num(0.0, 1.2) == 0.0
    assert _num(1.2, 1.2) == 1.2
    assert _num(1.0, 1.2) == 1.0          # illegal value is NOT replaced here


def test_operating_pressure_zero_respected():
    cfg = _cfg(operating_pressure=0.0)
    assert cfg.fluid.operating_pressure == 0.0
    res = validation.validate_config(cfg)
    # 0 is a legal operating pressure (compressible outflow) -> no error
    assert not any(i.code.startswith("fluid.operating_pressure")
                   for i in res.errors)


def test_density_zero_is_validation_error():
    cfg = _cfg(density=0.0)
    res = validation.validate_config(cfg)
    assert "fluid.density_nonpositive" in {i.code for i in res.errors}
    assert not res.ok


def test_viscosity_zero_is_validation_error():
    cfg = _cfg(viscosity=0.0)
    res = validation.validate_config(cfg)
    assert "fluid.viscosity_nonpositive" in {i.code for i in res.errors}


def test_growth_rate_out_of_range_is_validation_error():
    cfg = SimulationConfig.from_dict(
        {"name": "z", "mesh": {"growth_rate": 1.0}})
    res = validation.validate_config(cfg)
    assert "mesh.growth_rate" in {i.code for i in res.errors}
    assert not res.ok


def test_config_keeps_explicit_zero_roundtrip():
    """from_dict must not coerce an explicit 0 into a default."""
    cfg = SimulationConfig.from_dict(
        {"name": "z", "fluid": {"density": 0.0, "viscosity": 0.0,
                                "operating_pressure": 0.0}})
    assert cfg.fluid.density == 0.0
    assert cfg.fluid.viscosity == 0.0
    assert cfg.fluid.operating_pressure == 0.0


if __name__ == "__main__":
    test_num_only_defaults_none()
    test_operating_pressure_zero_respected()
    test_density_zero_is_validation_error()
    test_viscosity_zero_is_validation_error()
    test_growth_rate_out_of_range_is_validation_error()
    test_config_keeps_explicit_zero_roundtrip()
    print("all silent-zero tests passed")
