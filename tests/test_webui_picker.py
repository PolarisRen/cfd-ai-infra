"""File picker helpers: browsing must not be able to escape logic errors into the page.

Checked here: drives are enumerable, a directory listing reports unreadable paths instead of raising,
a name clicked in a listing joins onto the current directory, an absolute path is left alone, and the
"interesting" filter recognises both .msh and .msh.h5 (a naive suffix match on ".h5" would hide the
second one's family, and a naive ".msh" match would miss the .h5 variant).

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_picker.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.picker import (INTERESTING, is_probably_data_file, list_dir,
                          list_drives, open_in_explorer, parent_of,
                          resolve_selection, validate_model)


def test_list_dir_separates_dirs_and_files():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "b.txt").write_text("x", encoding="utf-8")
        (root / "sub").mkdir()
        res = list_dir(root)
        assert res["dirs"] == ["sub"], res
        assert res["files"] == ["b.txt"], res
        assert res["error"] == ""


def test_list_dir_reports_a_missing_directory_instead_of_raising():
    res = list_dir(Path(tempfile.gettempdir()) / "nope_picker_dir")
    assert res["dirs"] == [] and res["files"] == []
    assert res["error"], res


def test_clicked_name_joins_onto_the_current_directory():
    with tempfile.TemporaryDirectory() as td:
        assert resolve_selection(td, "a.msh") == str(Path(td) / "a.msh")


def test_absolute_selection_is_returned_unchanged():
    with tempfile.TemporaryDirectory() as td:
        target = str(Path(td) / "a.msh")
        assert resolve_selection("C:\\somewhere", target) == target


def test_parent_of_walks_up_one_level():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        child = root / "x"
        child.mkdir()
        assert parent_of(child) == str(root), parent_of(child)


def test_data_file_filter_knows_the_h5_variants():
    for name in ("case.cas.h5", "mesh.msh.h5", "geo.scdoc", "a.step", "x.x_t", "c.yaml"):
        assert is_probably_data_file(name), name
    for name in ("notes.txt", "image.png", "a.h5"):
        assert not is_probably_data_file(name), name


def test_interesting_extensions_cover_case_and_mesh_forms():
    assert ".cas.h5" in INTERESTING and ".msh.h5" in INTERESTING
    assert ".scdoc" in INTERESTING


def test_drives_are_listed_on_every_platform():
    drives = list_drives()
    assert drives, "至少要能看到一个入口"
    assert all(isinstance(d, str) and d for d in drives), drives


def test_open_in_explorer_reports_a_missing_path_without_raising():
    res = open_in_explorer(Path(tempfile.gettempdir()) / "nope_picker_dir")
    assert res["ok"] is False
    assert "不存在" in res["message"], res


def test_validate_model_accepts_a_real_model():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td, "a.scdoc")
        p.write_bytes(b"x" * 4096)
        res = validate_model(p)
        assert res["ok"] and res["bytes"] == 4096, res
        assert Path(res["path"]).is_absolute(), res


def test_validate_model_rejects_the_wrong_suffix_and_empty_files():
    with tempfile.TemporaryDirectory() as td:
        wrong = Path(td, "notes.txt")
        wrong.write_bytes(b"x")
        assert validate_model(wrong)["ok"] is False
        empty = Path(td, "empty.scdoc")
        empty.write_bytes(b"")
        res = validate_model(empty)
        assert res["ok"] is False and "为空" in res["message"], res


def test_validate_model_reports_a_directory():
    with tempfile.TemporaryDirectory() as td:
        res = validate_model(td)
        assert res["ok"] is False and "目录" in res["message"], res


def test_validate_model_reports_an_empty_choice():
    res = validate_model("")
    assert res["ok"] is False and "还没有" in res["message"], res


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all picker checks passed ({len(fns)})")
