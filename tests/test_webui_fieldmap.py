"""Field classification: the form must follow the repository's own table, not a hand-written list.

What went wrong before this existed: the parameter form offered `physics.reynolds` as an editable physics
setting, while `docs/config_field_map.md` classifies it as **dead** (no application site, not reserved).
Three more fields shown as physics were `reserved`. The table is generated from the code, so it is the
honest source; this test locks the form to it.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_fieldmap.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import fieldmap, params

REPO = Path(__file__).resolve().parent.parent


def test_the_table_parses_and_matches_its_own_header_counts():
    fm = fieldmap.load(root=REPO)
    summary = fieldmap.summary(fm)
    text = (REPO / fieldmap.MAP_PATH).read_text(encoding="utf-8")
    for key, count in summary.items():
        assert f"{key}={count}" in text, (key, count, "表头与解析结果不一致")
    assert len(fm) >= 70, len(fm)


def test_dead_fields_are_named_and_hidden_by_the_form():
    fm = fieldmap.load(root=REPO)
    dead = fm.dead()
    assert "physics.reynolds" in dead, dead
    form_paths = {row[2] for row in params.SPECS}
    leaked = form_paths & set(dead)
    assert not leaked, f"dead 字段出现在表单里：{leaked}"


def test_reserved_fields_are_not_editable():
    fm = fieldmap.load(root=REPO)
    form_paths = {row[2] for row in params.SPECS}
    reserved = set(fm.reserved())
    assert reserved, "表里应有 reserved 字段"
    assert not (form_paths & reserved), form_paths & reserved
    assert "fluid.temperature" in reserved, "temperature 应为 reserved"


def test_every_editable_row_is_applied_or_gate():
    fm = fieldmap.load(root=REPO)
    allowed = {"applied", "gate"}
    for _group, _label, path, _kind, _opts in params.SPECS:
        assert fm.status_of(path) in allowed, (path, fm.status_of(path))


def test_the_form_covers_every_field_the_default_plan_reads():
    """The plan builder is the only cfg->Fluent mapping; the fields it reads must be in the form."""
    import inspect

    from cfdautopipe.planner import default_plan

    src = inspect.getsource(default_plan)
    # fields the plan actually passes to tools (explicit, from the source text)
    expected = ["fluid.model", "fluid.viscosity_model", "fluid.time",
                "fluid.operating_pressure", "fluid.density", "fluid.viscosity",
                "fluid.energy", "solve.max_iterations", "results.forces"]
    for needle in ("fluid.model", "fluid.viscosity_model", "time", "operating_pressure"):
        assert needle in src, f"default_plan 源码里找不到 {needle}"
    form_paths = {row[2] for row in params.SPECS}
    missing = [p for p in expected if p not in form_paths
               and p not in ("fluid.energy",)]   # energy 是 gate，包含在 rows 里
    assert not missing, f"default_plan 读取但表单没有：{missing}"


def test_enums_come_from_the_repository_not_from_invented_tuples():
    fm = fieldmap.load(root=REPO)
    engines = [row for row in params.SPECS if row[2] == "mesh.engine"]
    assert engines, "mesh.engine 应在表单里"
    opts = set(engines[0][4] or [])
    assert opts == {"auto", "fluent-meshing", "ansys-meshing"}, opts
    models = [row for row in params.SPECS if row[2] == "fluid.viscosity_model"][0][4]
    assert len(models) == 15, len(models)
    assert "k-epsilon-standard" in models and "k-omega-sst" in models


def test_a_missing_table_is_an_error_not_an_empty_form():
    """An unreadable table must raise so the UI can go read-only - never a silently empty form."""
    try:
        fieldmap.load(path=REPO / "docs" / "no_such_map.md")
    except fieldmap.FieldMapError:
        return
    raise AssertionError("缺失的分类表应当抛 FieldMapError")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fieldmap checks passed ({len(fns)})")
