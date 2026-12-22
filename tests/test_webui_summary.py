"""Settings summary: what changed, readable without opening the YAML.

The case that motivated this: prose said "Mach 0.7, 攻角 3.0" while the config carried force zones
without the ``origin-`` prefix that extraction had returned. A summary computed from the config can
expose that; a summary computed from prose cannot.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_summary.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.app import default_baseline
from webui.summary import (all_rows, diff_rows, mesh_line,
                           provenance_line, summarize)


def test_unchanged_defaults_are_not_listed():
    base = {"name": "x", "dimension": "3d", "solve": {"max_iterations": 5}}
    rows = diff_rows(base, base)
    assert rows == [], rows


def test_a_changed_value_is_listed_with_its_old_value():
    base = {"solve": {"max_iterations": 5}}
    rows = diff_rows({"solve": {"max_iterations": 9}}, base)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["path"] == "solve.max_iterations" and row["changed"] is True
    assert row["value"] == "9" and row["was"] == "5", row


def test_new_fields_are_listed_as_not_existing_before():
    rows = diff_rows({"physics": {"mach": 0.7}}, {})
    row = [r for r in rows if r["path"] == "physics.mach"][0]
    assert row["was"] == "（不存在）", row
    assert "马赫数" in row["label"], row


def test_lists_are_compared_as_lists_not_as_text():
    base = {"results": {"forces": ["a"]}}
    assert diff_rows({"results": {"forces": ["a"]}}, base) == []
    rows = diff_rows({"results": {"forces": ["a", "b"]}}, base)
    assert rows and rows[0]["value"] == "a, b", rows


def test_types_are_coerced_when_comparing():
    """5 vs "5" is the same setting; otherwise every AI edit would look like a change."""
    assert diff_rows({"solve": {"max_iterations": "5"}}, {"solve": {"max_iterations": 5}}) == []


def test_boundaries_are_one_line_not_one_row_per_name():
    data = {"boundary": {"boundaries": {"inlet": {}, "outlet": {}, "wall": {}}}}
    rows = all_rows(data)
    hits = [r for r in rows if r["path"].startswith("boundary.boundaries")]
    assert len(hits) == 1, hits
    assert "inlet" in hits[0]["value"] and "outlet" in hits[0]["value"], hits


def test_full_mode_returns_every_field():
    base = default_baseline("x")
    rows = summarize(base, base, full=True)
    paths = {r["path"] for r in rows}
    for expected in ("name", "dimension", "fluid.model", "solve.max_iterations"):
        assert expected in paths, (expected, sorted(paths)[:12])


def test_diff_mode_on_a_baseline_is_empty():
    base = default_baseline("x")
    assert summarize(base, base) == []


def test_a_real_suggestion_diff_is_non_empty_and_labelled():
    base = default_baseline("airfoil", "3d")
    merged = {**base, "results": {**(base.get("results") or {}),
                                  "forces": ["origin-airfoil_upper"]}}
    rows = summarize(merged, base)
    hit = [r for r in rows if r["path"] == "results.forces"]
    assert hit and "origin-airfoil_upper" in hit[0]["value"], rows


def test_empty_value_is_readable():
    rows = all_rows({"case_file": None, "results": {"moments": []}})
    values = {r["path"]: r["value"] for r in rows}
    assert values["case_file"] == "（空）", values
    assert values["results.moments"] == "（空）", values


# ---------------------------------------------------------------------------
# Provenance and mesh: asked for after a run whose config silently reused a template and whose mesh
# settings nobody could see. Both lines come from the produced data, not from a template string.
# ---------------------------------------------------------------------------


def test_provenance_names_the_template_and_history():
    notes = ["[理由] 复用知识库模板：demo", "[理由] 规则解析：Mach=0.7",
             "[理由] 历史成功工况 2452 条；最近：patch"]
    line = provenance_line(notes)
    assert "知识库模板 demo" in line, line
    assert "历史成功工况 2452 条" in line, line
    assert "规则解析" in line, line


def test_provenance_flags_an_unavailable_llm():
    line = provenance_line(["[警告] LLM 不可用，本次只用了规则/历史案例：no key"])
    assert "LLM 不可用" in line, line


def test_provenance_says_so_when_nothing_was_reused():
    line = provenance_line(["[理由] 模型直接给出"])
    assert "未见模板或历史复用" in line, line


def test_mesh_line_lists_the_real_values():
    line = mesh_line({"mesh": {"engine": "auto", "size": 0.01, "inflation": 12}})
    assert "engine=auto" in line and "size=0.01" in line and "inflation=12" in line, line


def test_mesh_line_states_when_the_section_is_missing():
    assert "没有 mesh 段" in mesh_line({}), mesh_line({})


def test_mesh_line_reports_an_all_default_section():
    line = mesh_line({"mesh": {"engine": ""}})
    assert "默认" in line, line


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all summary checks passed ({len(fns)})")
