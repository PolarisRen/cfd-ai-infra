"""Tests for the Fluent capability matrix.

Run: python tests/test_capabilities.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import capabilities as C


def test_capability_matrix_shape():
    rows = C.list_capabilities()
    assert rows
    for r in rows:
        assert {"gui", "tool", "coverage", "note"} <= set(r)
        assert r["coverage"] in ("full", "partial", "none")
    s = C.coverage_summary()
    assert s["full"] >= 1 and s["partial"] >= 1 and s["none"] >= 1
    assert sum(s.values()) == len(rows)


def test_capability_matrix_tools_exist():
    """Every tool named in the matrix must be a real registered tool."""
    from cfdautopipe import tools

    names = set(tools.TOOLS)
    for r in C.list_capabilities():
        tool = r["tool"]
        if tool == "—":
            assert r["coverage"] == "none", r
            continue
        tokens = [t.strip() for t in tool.split("/") if t.strip()]
        assert tokens, r
        for tok in tokens:
            assert tok in names, f"{tok} 在能力矩阵里但不在 tools.TOOLS"
        # a fully-covered path must not be a placeholder
        assert r["coverage"] != "full" or tokens, r


def test_capability_report_text():
    txt = C.capability_report("zh")
    assert "Fluent GUI 路径" in txt
    assert "完整" in txt and "未覆盖" in txt
    d = C.as_dict()
    assert "rows" in d and "summary" in d


if __name__ == "__main__":
    test_capability_matrix_shape()
    test_capability_matrix_tools_exist()
    test_capability_report_text()
    print("all capabilities tests passed")
