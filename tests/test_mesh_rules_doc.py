"""The mesh-rules document must match the code it describes.

Method (assertion style): re-render the document from cfdautopipe.mesh_expert and compare with the file on disk.
Any threshold edit that is not followed by `python scripts/gen_mesh_rules_doc.py` fails here.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_mesh_rules_doc.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import mesh_expert as E


def _render():
    sys.path.insert(0, str(ROOT / "scripts"))
    import gen_mesh_rules_doc

    return gen_mesh_rules_doc.render()


def test_the_doc_is_the_renderers_idempotent_output():
    text = (ROOT / "docs" / "网格专家规则.md").read_text(encoding="utf-8")
    assert _render() == text, "docs/网格专家规则.md 与代码不一致：重新运行 scripts/gen_mesh_rules_doc.py"


def test_every_numeric_rule_appears_with_its_code_value():
    text = (ROOT / "docs" / "网格专家规则.md").read_text(encoding="utf-8")
    for prefix, yplus, _why in E.TURB_Y_PLUS:
        assert prefix in text, prefix
        assert f"{yplus:g}" in text, (prefix, yplus)
    for key, value in E.QUALITY_TARGETS.items():
        assert f"{value:g}" in text, (key, value)
    assert f"{E.QUALITY_LIMITS['max_skewness']['above']:g}" in text
    assert f"{E.QUALITY_LIMITS['min_orthogonality']['below']:g}" in text
    assert f"max_rounds={E.REFINE['max_rounds']}" in text
    assert f"{E.AIR_RHO:g}" in text and f"{E.AIR_MU:g}" in text


def test_the_doc_does_not_promise_the_unwired_workflow():
    text = (ROOT / "docs" / "网格专家规则.md").read_text(encoding="utf-8")
    assert "fault-tolerant" in text and "尚未接线" in text, "必须写明尚未接线的能力"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all mesh-rules-doc checks passed ({len(fns)})")
