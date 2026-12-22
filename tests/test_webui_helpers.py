"""WebUI helpers: the three pure functions behind the file pane, locked without a browser.

The page itself needs a server and a click, which is why it is not covered here - but everything
that can silently misbehave (which file gets picked, whether a binary is previewed as garbage,
whether the tree change detector fires) is a plain function and is asserted below.

Run: python tests/test_webui_helpers.py

RULE FOR THIS FILE: the `__main__` block stays the LAST thing in the file. New tests are
appended ABOVE it. Appending below it silently skips them - the runner lists only the functions
that already existed when the block executed, and still prints "all passed". That happened
twice here; the count 7 -> 11 -> 15 is how it was caught.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.app import (_list_output_tree, _read_text_preview,
                       _tree_signature, build_tree_nodes, create_yaml_text,
                       is_geometry_path, parse_manual_zones, resolve_zones,
                       save_yaml_text, zones_from_ctx)


def test_tree_lists_files_recursively_and_only_files():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a.json").write_text("{}", encoding="utf-8")
        sub = root / "sub"
        sub.mkdir()
        (sub / "b.txt").write_text("x", encoding="utf-8")
        (root / "empty_dir").mkdir()
        got = [p.name for p in _list_output_tree(root)]
        assert got == ["a.json", "b.txt"], got


def test_missing_root_is_empty_not_an_error():
    assert _list_output_tree(Path(tempfile.gettempdir()) / "nope_webui_dir") == []


def test_text_preview_returns_content():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "x.json")
        p.write_text('{"k": 1}', encoding="utf-8")
        assert _read_text_preview(p) == '{"k": 1}'


def test_text_preview_truncates_at_the_limit():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "x.log")
        p.write_text("a" * 500, encoding="utf-8")
        assert len(_read_text_preview(p, limit=100)) == 100


def test_binary_is_placeholdered_not_decoded():
    """A .h5 is not text; decoding it would either raise or spill mojibake into the pane."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "m.h5")
        p.write_bytes(b"\x89HDF\r\n\x1a\n\x00\x00")
        out = _read_text_preview(p)
        assert out.startswith("（.h5"), out
        assert "暂不支持预览" in out, out


def test_signature_changes_when_a_file_is_added():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a").write_text("1", encoding="utf-8")
        before = _tree_signature(_list_output_tree(root))
        (root / "b").write_text("2", encoding="utf-8")
        after = _tree_signature(_list_output_tree(root))
        assert before != after, (before, after)


def test_signature_is_stable_for_an_unchanged_tree():
    """The poller must not rebuild 200 buttons every 2 s when nothing changed."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a").write_text("1", encoding="utf-8")
        f = _list_output_tree(root)
        assert _tree_signature(f) == _tree_signature(f)



# ---------------------------------------------------------------------------
# save_yaml_text: the three guards, each with a case that must FAIL to save.
# ---------------------------------------------------------------------------

_VALID = """name: t
dimension: 3d
geometry:
  file: ""
  units: mm
solve:
  max_iterations: 5
output_dir: "out"
"""


def test_save_accepts_a_valid_config_and_keeps_a_backup():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "a.yaml")
        p.write_text(_VALID, encoding="utf-8")
        new = _VALID.replace("max_iterations: 5", "max_iterations: 7")
        ok, msg = save_yaml_text(p, new)
        assert ok, msg
        assert "max_iterations: 7" in p.read_text(encoding="utf-8")
        baks = list((Path(td) / ".bak").glob("a.yaml.bak.*"))
        assert len(baks) == 1, baks
        assert "max_iterations: 5" in baks[0].read_text(encoding="utf-8")


def test_invalid_yaml_is_refused_and_the_file_is_untouched():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "a.yaml")
        p.write_text(_VALID, encoding="utf-8")
        ok, msg = save_yaml_text(p, "name: t\n  bad indentation: [")
        assert not ok, msg
        assert p.read_text(encoding="utf-8") == _VALID, "a rejected save must not touch the file"
        assert not list(Path(td).glob("*.tmp_validate")), "the validation side file must be removed"


def test_external_modification_is_refused():
    """Editor open at mtime T; someone else writes the file; save must not clobber it."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "a.yaml")
        p.write_text(_VALID, encoding="utf-8")
        seen = p.stat().st_mtime
        import os
        import time

        time.sleep(0.02)
        p.write_text(_VALID.replace("max_iterations: 5", "max_iterations: 99"),
                     encoding="utf-8")
        os.utime(p, (seen + 5, seen + 5))
        ok, msg = save_yaml_text(p, _VALID, expect_mtime=seen)
        assert not ok and ("外部" in msg or "outside" in msg), msg
        assert "max_iterations: 99" in p.read_text(encoding="utf-8"), "must not overwrite"


def test_missing_file_is_refused():
    with tempfile.TemporaryDirectory() as td:
        ok, msg = save_yaml_text(Path(td, "nope.yaml"), _VALID)
        assert not ok and "不存在" in msg, msg



# ---------------------------------------------------------------------------
# group_tree: the pane must say WHICH directory and put the newest file first.
# ---------------------------------------------------------------------------


def test_tree_newest_file_is_first_inside_a_directory():
    import os
    import time

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        d = root / "run"
        d.mkdir()
        old = d / "old.txt"
        old.write_text("1", encoding="utf-8")
        time.sleep(0.02)
        new = d / "new.txt"
        new.write_text("2", encoding="utf-8")
        os.utime(old, (100, 100))
        nodes, _ = build_tree_nodes(root)
        run_node = [n for n in nodes if n["id"].endswith("run")][0]
        assert run_node["children"][0]["label"] == "new.txt", run_node["children"]


def test_tree_ids_are_unique():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for sub in ("a", "b"):
            (root / sub).mkdir()
            (root / sub / "same.txt").write_text("x", encoding="utf-8")
        nodes, _ = build_tree_nodes(root)
        ids = [c["id"] for n in nodes for c in n["children"]] + [n["id"] for n in nodes]
        assert len(ids) == len(set(ids)), ids


# ---------------------------------------------------------------------------
# create_yaml_text: the "no file selected yet" path (a new YAML has nowhere to go).
# ---------------------------------------------------------------------------


def test_create_new_yaml_validates_and_writes():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "new.yaml")
        ok, msg = create_yaml_text(p, _VALID)
        assert ok, msg
        assert p.is_file() and "name: t" in p.read_text(encoding="utf-8")
        assert not list(Path(td).glob("*.tmp_validate"))


def test_create_refuses_to_overwrite_an_existing_file():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "x.yaml")
        p.write_text(_VALID, encoding="utf-8")
        ok, msg = create_yaml_text(p, _VALID.replace("t", "u"))
        assert not ok and "已存在" in msg, msg
        assert "name: t" in p.read_text(encoding="utf-8")


def test_create_refuses_invalid_content():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "bad.yaml")
        ok, msg = create_yaml_text(p, "name: t\n  broken: [")
        assert not ok, msg
        assert not p.exists(), "an invalid config must not create the file"


# ---------------------------------------------------------------------------
# Physical-model context: the extractor can return EMPTY (measured: 51 s, 0 zones, the real error
# swallowed into a log line). "Empty" must be recognisable as a FAILURE, not as an empty model.
# ---------------------------------------------------------------------------


def test_zones_from_ctx_reads_zones():
    zones, types = zones_from_ctx({"zones": ["inlet", "wall"],
                                   "zone_types": {"inlet": "velocity-inlet"}})
    assert zones == ["inlet", "wall"], zones
    assert types == {"inlet": "velocity-inlet"}, types


def test_zones_from_ctx_falls_back_to_zone_types_keys():
    zones, types = zones_from_ctx({"zones": [], "zone_types": {"wall": "wall"}})
    assert zones == ["wall"], zones
    assert types == {"wall": "wall"}, types


def test_zones_from_ctx_reads_geometry_face_zones():
    zones, types = zones_from_ctx({"face_zones": ["inlet", "outlet"]})
    assert zones == ["inlet", "outlet"], zones
    assert types == {"inlet": "", "outlet": ""}, types


def test_zones_from_ctx_empty_stays_empty():
    """The whole point: an empty result must not be dressed up as success by the caller."""
    assert zones_from_ctx({"zones": [], "zone_types": {}, "reports": []}) == ([], {})
    assert zones_from_ctx(None) == ([], {})


# ---------------------------------------------------------------------------
# Manual boundary fallback: the extractor fails on this machine (launcher 10054), so the operator
# must be able to state the names - and the UI must know the difference between "from the model"
# and "typed by a human".
# ---------------------------------------------------------------------------


def test_manual_zones_split_on_commas_semicolons_and_whitespace():
    assert parse_manual_zones("inlet, outlet; wing") == ["inlet", "outlet", "wing"]
    assert parse_manual_zones("inlet outlet\nwing") == ["inlet", "outlet", "wing"]
    assert parse_manual_zones("  inlet ,, inlet , wall  ") == ["inlet", "wall"]


def test_manual_zones_strip_quotes_and_ignore_empty_input():
    assert parse_manual_zones('"inlet", \'wall\'') == ["inlet", "wall"]
    assert parse_manual_zones("") == []
    assert parse_manual_zones(None) == []


def test_resolve_zones_prefers_the_live_model():
    zones, source = resolve_zones(["inlet", "wall"], "ignored, names")
    assert zones == ["inlet", "wall"] and source == "fluent", (zones, source)


def test_resolve_zones_falls_back_to_manual_and_says_so():
    zones, source = resolve_zones([], "inlet, outlet")
    assert zones == ["inlet", "outlet"] and source == "manual", (zones, source)


def test_resolve_zones_reports_none_rather_than_pretending():
    zones, source = resolve_zones([], "")
    assert zones == [] and source == "none", (zones, source)


def test_resolve_zones_ignores_blank_extracted_entries():
    zones, source = resolve_zones(["", "  "], "wall")
    assert (zones, source) == (["wall"], "manual"), (zones, source)


def test_geometry_paths_take_the_importer_route():
    for name in ("a.scdoc", "b.STEP", "c.stp", "d.x_t", "e.iges"):
        assert is_geometry_path(name), name
    for name in ("a.cas.h5", "b.msh", "c.cas", "d.msh.h5"):
        assert not is_geometry_path(name), name


def test_build_tree_nodes_prefixes_and_counts():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a.json").write_text("{}", encoding="utf-8")
        run1 = root / "run1"
        run1.mkdir()
        (run1 / "x.txt").write_text("x", encoding="utf-8")
        (run1 / "y.txt").write_text("y", encoding="utf-8")
        nodes, id_map = build_tree_nodes(root)
        labels = [n["label"] for n in nodes]
        assert any(l.startswith("（根目录）") and "(1)" in l for l in labels), labels
        assert any(l.startswith("run1/") and "(2)" in l for l in labels), labels
        assert all(n["id"].startswith("D::") for n in nodes), [n["id"] for n in nodes]
        file_ids = [c["id"] for n in nodes for c in n["children"]]
        assert all(i.startswith("F::") for i in file_ids), file_ids
        assert len([v for v in id_map.values() if v is not None]) == 3


def test_build_tree_nodes_marks_the_more_row():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        d = root / "big"
        d.mkdir()
        for i in range(5):
            (d / f"f{i}.txt").write_text("x", encoding="utf-8")
        nodes, id_map = build_tree_nodes(root, max_per_dir=2)
        node = [n for n in nodes if n["id"].endswith("big")][0]
        more = [c for c in node["children"] if c["id"].startswith("M::")]
        assert len(more) == 1 and "另有 3 个" in more[0]["label"], node["children"]
        assert id_map[more[0]["id"]] is None


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all webui helper checks passed ({len(fns)})")
