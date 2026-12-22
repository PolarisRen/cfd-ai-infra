"""Manual bbox parsing: a failed parse can never look like a valid bbox.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_bbox_input.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.bbox_input import parse_bbox_inputs


def test_three_pairs_become_a_six_element_bbox():
    bbox, errs = parse_bbox_inputs("-0.2, 2.0", "-1, 1", "0, 0.1")
    assert errs == [] and bbox == [-0.2, 2.0, -1.0, 1.0, 0.0, 0.1], (bbox, errs)


def test_an_empty_axis_is_an_error_and_the_bbox_is_none():
    bbox, errs = parse_bbox_inputs("-0.2, 2.0", "", "0, 1")
    assert bbox is None, bbox
    assert any("不能为空" in e for e in errs), errs


def test_a_single_number_is_rejected_with_the_expected_shape():
    bbox, errs = parse_bbox_inputs("2.0", "-1, 1", "0, 1")
    assert bbox is None and any("两个数" in e for e in errs), (bbox, errs)


def test_non_numeric_text_is_rejected():
    bbox, errs = parse_bbox_inputs("a, b", "-1, 1", "0, 1")
    assert bbox is None and any("不是数字" in e for e in errs), (bbox, errs)


def test_min_must_be_strictly_less_than_max():
    bbox, errs = parse_bbox_inputs("2, 2", "-1, 1", "0, 1")
    assert bbox is None and any("min 必须小于 max" in e for e in errs), (bbox, errs)


def test_inf_and_nan_are_refused():
    assert parse_bbox_inputs("0, inf", "-1, 1", "0, 1")[0] is None
    assert parse_bbox_inputs("nan, 1", "-1, 1", "0, 1")[0] is None


def test_whitespace_and_chinese_comma_are_accepted():
    bbox, errs = parse_bbox_inputs(" 0 ， 2 ", "-1,1", "0,0.5")
    assert errs == [] and bbox == [0.0, 2.0, -1.0, 1.0, 0.0, 0.5], (bbox, errs)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all bbox-input checks passed ({len(fns)})")
