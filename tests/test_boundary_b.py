"""③ B: case + empty boundaries must be an explicit, fail-closed declaration.

Four states (single validator source):
  1. case_file + empty boundaries + no switch -> ERROR (fix inline);
  2. switch on -> WARNING (same config_warnings channel: "declared, unverified");
  3. no case_file (geometry-only) -> the old boundary.none warning;
  4. boundaries non-empty + switch -> boundaries win + WARNING (dual declaration).

Run: python tests/test_boundary_b.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig          # noqa: E402
from cfdautopipe.validation import ConfigValidator       # noqa: E402
from cfdautopipe.service.solve import _config_static_warnings  # noqa: E402


def _check(cfg):
    v = ConfigValidator(cfg)
    v.check_boundaries()
    return v


def test_1_missing_switch_errors_with_inline_fix():
    cfg = SimulationConfig.from_dict({
        "name": "t", "case_file": "c.cas", "boundary": {"boundaries": {}}})
    v = _check(cfg)
    errs = [i for i in v.result.errors if i.code == "boundary.none_with_case"]
    assert errs, [i.code for i in v.result.issues]
    assert "use_case_bcs" in errs[0].message and "boundaries" in errs[0].message


def test_2_switch_on_warns_same_channel():
    cfg = SimulationConfig.from_dict({
        "name": "t", "case_file": "c.cas",
        "boundary": {"boundaries": {}, "use_case_bcs": True}})
    v = _check(cfg)
    assert not v.result.errors
    assert any(i.code == "boundary.use_case_bcs" for i in v.result.warnings)
    # same-source channel: also a run config_warning
    assert any("未经校验" in w for w in _config_static_warnings(cfg))


def test_3_geometry_only_none_warning():
    cfg = SimulationConfig.from_dict({
        "name": "t", "geometry": {"file": "x.step"}})
    v = _check(cfg)
    assert not v.result.errors
    assert any(i.code == "boundary.none" for i in v.result.warnings)


def test_4_dual_declaration_warns_boundaries_win():
    cfg = SimulationConfig.from_dict({
        "name": "t", "case_file": "c.cas",
        "boundary": {"boundaries": {"in": {"type": "wall"}},
                     "use_case_bcs": True}})
    v = _check(cfg)
    assert not v.result.errors
    assert any("以 boundaries 为准" in i.message for i in v.result.warnings)
    # same-source channel: also a run config_warning, same wording
    assert any("以 boundaries 为准" in w for w in _config_static_warnings(cfg))


if __name__ == "__main__":
    test_1_missing_switch_errors_with_inline_fix()
    test_2_switch_on_warns_same_channel()
    test_3_geometry_only_none_warning()
    test_4_dual_declaration_warns_boundaries_win()
    print("all boundary-b tests passed")
