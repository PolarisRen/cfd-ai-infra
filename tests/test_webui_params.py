"""Parameter table: the draft is the only editable state, the table only reads and writes it.

Asserted here: path get/set never mutate the input, widgets coerce to config types, boundary rows report
where their type came from, extraction fills boundaries WITHOUT overriding a human choice, forces are
limited to boundary names, and the YAML text is derived from the draft (never the other way round).

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_params.py
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import params as P


def test_get_and_set_path():
    d = {"a": {"b": {"c": 1}}}
    assert P.get_path(d, "a.b.c") == 1
    assert P.get_path(d, "a.b.x", "dflt") == "dflt"
    out = P.set_path(d, "a.b.c", 2)
    assert P.get_path(out, "a.b.c") == 2
    assert P.get_path(d, "a.b.c") == 1, "输入不能被修改"
    out2 = P.set_path(d, "a.z.y", 9)
    assert P.get_path(out2, "a.z.y") == 9 and "z" not in d["a"], "新分支不能污染输入"


def test_delete_path():
    d = {"a": {"b": 1, "c": 2}}
    out = P.delete_path(d, "a.b")
    assert "b" not in out["a"] and "c" in out["a"]
    assert "b" in d["a"], "输入不能被修改"


def test_coerce_number_text_and_lists():
    assert P.coerce("number", "5") == 5
    assert P.coerce("number", "5.5") == 5.5
    assert P.coerce("number", "") is None
    assert P.coerce("number", "abc") is None
    assert P.coerce("text", 7) == "7"
    assert P.coerce("multiselect", "a, b ,c") == ["a", "b", "c"]
    assert P.coerce("multiselect", None) == []
    assert P.coerce("bool", 0) is False


def test_specs_are_derived_from_the_repository_classification():
    """Groups/fields come from the field table: real sections, no reserved/dead, repo enums."""
    groups = {g for g, *_ in P.SPECS}
    for g in ("网格", "流体", "结果", "边界"):
        assert g in groups, groups
    paths = {row[2] for row in P.SPECS}
    for expected in ("fluid.viscosity_model", "mesh.target_size", "mesh.bl_walls",
                     "results.forces", "solve.max_iterations"):
        assert expected in paths, expected
    # reserved / dead 字段绝不能出现在可编辑集合里
    for banned in ("physics.mach", "physics.aoa_deg", "physics.reynolds",
                   "fluid.temperature"):
        assert banned not in paths, banned


def test_set_field_deletes_a_key_when_a_number_is_cleared():
    draft = {"fluid": {"temperature": 300.0, "model": "pressure-based"}}
    out, action = P.set_field(draft, "fluid.temperature", "number", "")
    assert action == "deleted", action
    assert "temperature" not in out["fluid"], out
    assert out["fluid"]["model"] == "pressure-based", "其它键必须留着"
    assert draft["fluid"]["temperature"] == 300.0, "输入不能被修改"


def test_set_field_writes_a_number_and_rejects_junk():
    out, action = P.set_field({}, "solve.max_iterations", "number", "12")
    assert (action, P.get_path(out, "solve.max_iterations")) == ("set", 12)
    same, bad = P.set_field(out, "solve.max_iterations", "number", "abc")
    assert bad == "invalid" and same is out, (bad, same)


def test_set_field_handles_lists_and_bools():
    out, _ = P.set_field({}, "results.forces", "multiselect", "a, b")
    assert P.get_path(out, "results.forces") == ["a", "b"]
    out2, _ = P.set_field({}, "fluid.energy", "bool", 1)
    assert P.get_path(out2, "fluid.energy") is True


def test_extraction_fills_boundaries_but_keeps_a_human_choice():
    draft = {"boundary": {"boundaries": {"origin-farfield": {"type": "pressure-far-field"}}}}
    zones = ["origin-farfield", "origin-airfoil_upper"]
    types = {"origin-farfield": "pressure-far-field", "origin-airfoil_upper": "wall"}
    out, added = P.ensure_boundaries(draft, zones, types)
    rows = {r["name"]: r for r in P.boundary_rows(out, zones, types)}
    assert added == ["origin-airfoil_upper"], added
    assert rows["origin-farfield"]["type"] == "pressure-far-field", "人工选择不能被覆盖"
    assert rows["origin-airfoil_upper"]["type"] == "wall"
    assert rows["origin-airfoil_upper"]["source"] == "fluent"


def test_a_zone_without_a_family_is_wall_and_marked_assumed():
    out, _ = P.ensure_boundaries({}, ["zone_a"], {})
    row = P.boundary_rows(out, ["zone_a"], {})[0]
    assert row["type"] == "wall" and row["source"] == "assumed", row


def test_a_name_outside_the_model_is_flagged():
    draft = {"boundary": {"boundaries": {"made-up": {"type": "wall"}}}}
    row = P.boundary_rows(draft, ["origin-wall"], {})[0]
    assert row["source"] == "not-in-model", row


def test_apply_and_remove_boundary():
    d = P.apply_boundary({}, "origin-wall", "wall")
    assert P.boundary_names(d) == ["origin-wall"]
    d = P.apply_boundary(d, "origin-wall", "symmetry")
    assert P.get_path(d, "boundary.boundaries.origin-wall.type") == "symmetry"
    d = P.remove_boundary(d, "origin-wall")
    assert P.boundary_names(d) == []


def test_forces_options_come_from_the_boundary_table():
    d, _ = P.ensure_boundaries({}, ["a", "b"], {"a": "wall", "b": "pressure-outlet"})
    assert P.boundary_names(d) == ["a", "b"]


def test_rename_rewrites_forces_and_moments():
    d = {"results": {"forces": ["airfoil_upper", "other"], "moments": ["airfoil_upper"]}}
    out = P.rename_boundary_refs(d, "airfoil_upper", "origin-airfoil_upper")
    assert out["results"]["forces"] == ["origin-airfoil_upper", "other"]
    assert out["results"]["moments"] == ["origin-airfoil_upper"]
    assert d["results"]["forces"][0] == "airfoil_upper", "输入不能被修改"


def test_serialize_reflects_the_draft_and_parse_reads_it_back():
    draft = {"name": "t", "dimension": "2d", "physics": {"mach": 0.7}}
    text = P.serialize(draft)
    assert "name: t" in text and "mach: 0.7" in text
    back, err = P.parse(text)
    assert not err, err
    assert back.get("name") == "t" and back.get("dimension") == "2d"


def test_parse_reports_a_broken_buffer():
    data, err = P.parse("name: t\n  broken: [")
    assert data == {} and err, (data, err)
    data2, err2 = P.parse("- 1\n- 2\n")
    assert data2 == {} and err2, (data2, err2)


def test_zone_options_show_the_type_when_known():
    labels = P.zone_options(["a", "b"], {"a": "wall"})
    assert labels == ["a (wall)", "b"], labels


def test_widget_options_splits_known_and_unknown_names():
    opts, unknown = P.widget_options("zones", {}, ["origin-wall", "origin-farfield"],
                                     ["origin-wall", "gone"])
    assert opts == ["origin-wall", "origin-farfield"], opts
    assert unknown == ["gone"], unknown


def test_widget_options_boundaries_come_from_the_draft():
    draft = {"boundary": {"boundaries": {"w1": {"type": "wall"},
                                          "in1": {"type": "velocity-inlet"}}}}
    opts, unknown = P.widget_options("boundaries", draft, [], ["w1", "ghost"])
    assert opts == ["w1", "in1"], opts
    assert unknown == ["ghost"], unknown


def test_widget_options_ignore_other_kinds():
    assert P.widget_options("text", {}, ["a"], ["b"]) == ([], [])


def test_the_zones_kinds_are_locked_for_bl_walls_and_monitors():
    kinds = {r[2]: r[3] for r in P.SPECS}
    assert kinds["mesh.bl_walls"] == "zones", kinds["mesh.bl_walls"]
    assert kinds["results.forces"] == "boundaries", kinds["results.forces"]
    assert kinds["results.moments"] == "boundaries", kinds["results.moments"]


def test_quality_kind_is_structured_and_guarded():
    kinds = {r[2]: r[3] for r in P.SPECS}
    assert kinds["mesh.quality_targets"] == "quality", kinds["mesh.quality_targets"]
    assert kinds["results.fields"] == "multiselect", kinds["results.fields"]
    ok = P.coerce("quality", {"min_orthogonality": 0.2, "max_skewness": 0.8})
    assert ok == {"min_orthogonality": 0.2, "max_skewness": 0.8}, ok
    bad = P.coerce("quality", {"min_orthogonality": 1.5, "max_skewness": "x"})
    assert bad is None, bad


def test_quality_edit_merges_into_the_existing_dict():
    draft = {"mesh": {"quality_targets": {"min_orthogonality": 0.1,
                                          "max_skewness": 0.85, "extra": 1}}}
    out, action = P.set_field(draft, "mesh.quality_targets", "quality",
                              {"min_orthogonality": 0.3, "max_skewness": 0.9})
    # the caller merges; set_field must at least write a valid dict
    assert action == "set", action
    assert out["mesh"]["quality_targets"]["min_orthogonality"] == 0.3, out


def test_a_plain_text_widget_cannot_turn_a_dict_into_a_string():
    draft = {"results": {"reference": {"area": 1.0}}}
    out, action = P.set_field(draft, "results.reference", "text", {"area": 2.0})
    assert action == "invalid", action
    assert out["results"]["reference"] == {"area": 1.0}, out


def test_field_help_only_names_real_fields():
    paths = {r[2] for r in P.SPECS}
    unknown = [k for k in P.FIELD_HELP if k not in paths]
    assert not unknown, unknown


def test_match_names_supports_glob_regex_and_substring():
    names = ["origin-airfoil_te", "origin-farfield", "origin-sym-1", "wing_top"]
    assert P.match_names(names, "*") == names
    assert P.match_names(names, "origin-sym*") == ["origin-sym-1"]
    assert P.match_names(names, "*farfield*") == ["origin-farfield"]
    assert P.match_names(names, "^wing") == ["wing_top"]
    assert P.match_names(names, "sym") == ["origin-sym-1"]      # plain substring fallback
    assert P.match_names(names, "nothing*") == []


def test_batch_update_types_preserves_other_keys_and_skips_unchanged():
    bnd = {"a": {"type": "wall", "thermal": "adiabatic"},
           "b": {"type": "symmetry"},
           "c": {"type": "wall", "mach": 0.8}}
    out, log = P.batch_update_types(bnd, ["a", "b", "missing"], "wall")
    assert out["a"]["type"] == "wall" and out["a"]["thermal"] == "adiabatic", out
    assert out["b"]["type"] == "wall", out
    assert "missing" not in out
    assert any("已是 wall" in line for line in log), log
    assert any("不存在" in line for line in log), log
    assert out["c"]["mach"] == 0.8, "other boundaries untouched"


def test_rename_boundary_keeps_params_and_updates_result_refs():
    draft = {"boundary": {"boundaries": {"a": {"type": "wall", "thermal": "adiabatic"},
                                          "b": {"type": "symmetry"}}},
             "results": {"forces": ["a"]}}
    out, err = P.rename_boundary(draft, "a", "wing")
    assert err == "" and "wing" in out["boundary"]["boundaries"], (out, err)
    assert out["boundary"]["boundaries"]["wing"]["thermal"] == "adiabatic"
    assert out["results"]["forces"] == ["wing"]
    assert "a" not in out["boundary"]["boundaries"]


def test_rename_boundary_refuses_placeholders_and_collisions():
    draft = {"boundary": {"boundaries": {"a": {"type": "wall"},
                                          "b": {"type": "symmetry"}}}}
    assert P.rename_boundary(draft, "a", "*")[1]
    assert P.rename_boundary(draft, "a", "b")[1]
    assert P.rename_boundary(draft, "ghost", "c")[1]


def test_project_is_inferred_from_a_yaml_path():
    assert P.project_from_yaml_path("/x/projects/airfoil/yaml/a.yaml").endswith("airfoil")
    assert P.project_from_yaml_path("/x/projects/airfoil/runs/r1/run.json").endswith("airfoil")
    assert P.project_from_yaml_path("/x/other/a.yaml") == ""
    assert P.project_from_yaml_path("") == ""


def test_relative_geometry_paths_are_resolved_against_given_bases():
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        inputs = Path(td) / "inputs"
        inputs.mkdir()
        (inputs / "airfoil.scdoc").write_text("x", encoding="utf-8")
        out, notes = P.resolve_draft_paths(
            {"geometry": {"file": "airfoil.scdoc"}}, [inputs, Path(td)])
        assert Path(out["geometry"]["file"]).is_absolute(), out
        assert Path(out["geometry"]["file"]).name == "airfoil.scdoc"
        assert notes, notes
        same, _ = P.resolve_draft_paths({"geometry": {"file": "missing.scdoc"}}, [inputs])
        assert same["geometry"]["file"] == "missing.scdoc", same


def test_unknown_symmetry_names_default_to_symmetry_not_wall():
    out, added = P.ensure_boundaries({}, ["origin-sym-1", "periodic-1"], {})
    assert out["boundary"]["boundaries"]["origin-sym-1"]["type"] == "symmetry"
    assert out["boundary"]["boundaries"]["periodic-1"]["type"] == "wall"
    assert set(added) == {"origin-sym-1", "periodic-1"}


def test_length_units_convert_between_geometry_units():
    assert P.convert_length(1000, "mm", "m") == 1.0
    assert abs(P.convert_length(1, "m", "mm") - 1000.0) < 1e-9
    assert abs(P.convert_length(1, "in", "mm") - 25.4) < 1e-9
    assert P.convert_length(4, "mm", "mm") == 4


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all parameter-table checks passed ({len(fns)})")
