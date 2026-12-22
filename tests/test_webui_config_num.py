"""Null safety in config parsing: an emptied form field used to crash validation.

The measured failure: the parameter table wrote ``None`` for an emptied number, and
``SimulationConfig.from_dict`` did ``float(raw.get("temperature", 298.15))`` - the default only applies to
a MISSING key, so ``float(None)`` raised ``TypeError: float() argument must be a string or a real number,
not 'NoneType'``. The UI could only report "校验无法运行", with no field name.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_config_num.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import ConfigError, SimulationConfig, normalize_config
from cfdautopipe.validation import validate_config


def _cfg(fluid=None):
    data = {"name": "t", "fluid": dict(fluid or {})}
    return SimulationConfig.from_dict(normalize_config(data))


def test_none_temperature_falls_back_to_the_default():
    assert _cfg({"temperature": None}).fluid.temperature == 298.15


def test_blank_temperature_falls_back_to_the_default():
    assert _cfg({"temperature": "   "}).fluid.temperature == 298.15


def test_a_numeric_string_is_converted():
    assert _cfg({"temperature": "288"}).fluid.temperature == 288.0


def test_junk_temperature_names_the_field():
    try:
        _cfg({"temperature": "abc"})
    except ConfigError as exc:
        assert "temperature" in str(exc), exc
        assert "298.15" in str(exc), exc
        return
    raise AssertionError("非法温度必须抛 ConfigError")


def test_none_operating_pressure_falls_back_to_the_default():
    assert _cfg({"operating_pressure": None}).fluid.operating_pressure == 101325.0


def test_validation_survives_a_none_temperature():
    """Even if a None reaches the config object, validation must not raise."""
    cfg = _cfg()
    cfg.fluid.temperature = None
    res = validate_config(cfg)
    assert res is not None
    assert not [i for i in res.issues if str(i.severity).endswith("ERROR")]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all numeric-coercion checks passed ({len(fns)})")
