"""bbox -> extents: shapes, finiteness and the axis order that the LLM will read.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_bbox_extents.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.bbox_input import bbox_to_extents


def test_a_three_item_bbox_is_already_extents():
    ext, errs, mode = bbox_to_extents([2.2, 2.0, 0.1])
    assert (ext, errs, mode) == ([2.2, 2.0, 0.1], [], "extents")


def test_a_six_item_bbox_is_minmax_and_yields_per_axis_extents():
    ext, errs, mode = bbox_to_extents([-0.2, 2.0, -1.0, 1.0, 0.0, 0.1])
    assert errs == [] and mode == "minmax", (errs, mode)
    assert ext == [2.2, 2.0, 0.1], ext          # 轴序是 [x,y,z]，不是 [xmin,ymin,zmin]


def test_infinity_in_a_three_item_bbox_is_refused():
    ext, errs, mode = bbox_to_extents([math.inf, 1.0, 1.0])
    assert ext is None and "inf" in errs[0] and mode == "", (ext, errs, mode)


def test_nan_in_a_six_item_bbox_is_refused():
    ext, errs, _mode = bbox_to_extents([0, math.nan, 0, 1, 0, 1])
    assert ext is None and "inf/nan" in errs[0], (ext, errs)


def test_a_reversed_axis_in_a_six_item_bbox_names_the_axis():
    ext, errs, _mode = bbox_to_extents([1, 0, 0, 1, 0, 1])
    assert ext is None and "x 轴 min>=max" in errs[0], (ext, errs)


def test_a_three_item_bbox_has_no_minmax_semantics():
    """[1,1,1] is a legal 1x1x1 box - the previous plan wrongly used it as an invalid case."""
    ext, errs, mode = bbox_to_extents([1, 1, 1])
    assert ext == [1.0, 1.0, 1.0] and errs == [] and mode == "extents"


def test_wrong_lengths_and_non_numbers_are_refused():
    assert bbox_to_extents([1, 2, 3, 4])[0] is None
    assert bbox_to_extents(["a", "b", "c"])[0] is None
    assert bbox_to_extents(None)[0] is None


def test_domain_dict_becomes_the_interleaved_six_in_axis_order():
    from webui.bbox_input import bbox_from_domain

    six, errs = bbox_from_domain({"x": [-19998.49, 24997.97], "y": [-29999.36, 29999.36],
                                  "z": [-75.0, 25.0]})
    assert errs == [], errs
    assert six == [-19998.49, 24997.97, -29999.36, 29999.36, -75.0, 25.0], six


def test_a_missing_axis_or_reversed_axis_is_refused():
    from webui.bbox_input import bbox_from_domain

    assert bbox_from_domain({"x": [0, 1]})[0] is None
    assert bbox_from_domain({"x": [1, 0], "y": [0, 1], "z": [0, 1]})[0] is None


def test_a_prime_result_becomes_state_updates_with_explicit_mm():
    from webui.bbox_input import prime_result_to_state

    updates, errs = prime_result_to_state(
        {"source": "prime", "units": "mm",
         "bbox": {"x": [-19998.5, 24998.0], "y": [-29999.4, 29999.4], "z": [-75.0, 25.0]}})
    assert errs == [], errs
    assert updates["geometry_bbox"] == [-19998.5, 24998.0, -29999.4, 29999.4, -75.0, 25.0]
    assert updates["geometry_bbox_source"] == "prime"
    assert updates["geometry_bbox_unit"] == "mm"
    assert updates["geometry_bbox_kind"] == "geometry"
    assert updates["prefill"][0].startswith("-19998.5"), updates["prefill"]


def test_a_failed_prime_result_writes_nothing():
    from webui.bbox_input import prime_result_to_state

    updates, errs = prime_result_to_state({"source": "none", "reason": "退化 bbox（1.79e+308）"})
    assert updates is None and "退化" in errs[0], (updates, errs)
    updates2, errs2 = prime_result_to_state(
        {"source": "prime", "units": "mm", "bbox": {"x": [1, 0], "y": [0, 1], "z": [0, 1]}})
    assert updates2 is None and errs2, (updates2, errs2)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all bbox-extents checks passed ({len(fns)})")
