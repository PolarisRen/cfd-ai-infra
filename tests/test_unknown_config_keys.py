"""Slice 5 钉1: unknown / removed config keys are called out, never silent.

Policy: generic, TWO-TIER, fail-open WARNING (never error):
  * a key in the known-removed set -> "已废弃" (removed; update notes);
  * any other unknown key        -> "未知配置项（可能拼写错误）";
Legacy aliases are translated BEFORE detection (no double report).

Run: python tests/test_unknown_config_keys.py
"""
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig  # noqa: E402


def _capture(fn):
    recs = []

    class _H(logging.Handler):
        def emit(self, r):
            recs.append(r.getMessage())

    h = _H()
    logging.getLogger("cfdautopipe.config").addHandler(h)
    logging.getLogger("cfdautopipe.config").setLevel(logging.WARNING)
    try:
        result = fn()
    finally:
        logging.getLogger("cfdautopipe.config").removeHandler(h)
    return result, "\n".join(recs)


def test_removed_keys_warn_deprecated_and_still_parse():
    data = {"name": "t", "headless": True,
            "results": {"power": {}, "fields": ["pressure"]}}
    cfg, log = _capture(lambda: SimulationConfig.from_dict(data))
    assert cfg.name == "t"                      # fail-open: still parses
    assert "已废弃" in log and "headless" in log and "results.power" in log


def test_unknown_key_warns_possible_typo():
    data = {"name": "t", "meshh": {"target_size": 1}}   # top-level typo
    cfg, log = _capture(lambda: SimulationConfig.from_dict(data))
    assert cfg.name == "t"
    assert "可能拼写错误" in log and "meshh" in log


def test_legacy_alias_not_double_reported():
    # top-level legacy "boundaries" is translated -> must NOT warn
    data = {"name": "t", "boundaries": {"in": {"type": "wall"}}}
    cfg, log = _capture(lambda: SimulationConfig.from_dict(data))
    assert cfg.boundary.boundaries == {"in": {"type": "wall"}}
    assert "boundaries" not in log


def test_clean_config_no_warning():
    data = {"name": "t", "mesh": {"target_size": 1},
            "results": {"contours": {"surfaces": ["wall"]}}}  # container inner ok
    cfg, log = _capture(lambda: SimulationConfig.from_dict(data))
    assert log.strip() == "", log


if __name__ == "__main__":
    test_removed_keys_warn_deprecated_and_still_parse()
    test_unknown_key_warns_possible_typo()
    test_legacy_alias_not_double_reported()
    test_clean_config_no_warning()
    print("all unknown-config-key tests passed")
