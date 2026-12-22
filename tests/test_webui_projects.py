"""Project layout: the pure functions behind the WebUI project tree.

Everything asserted here is a way to lose a file or land it in the wrong place, so none of it
depends on a browser: name validation, path containment, collision handling, half-copy cleanup,
disk-space refusal, run directory uniqueness, and NOT adopting the Tk GUI's project folders.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_projects.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.projects import (MARKER, ProjectError, check_name, create_project,
                            import_file, is_project, list_projects, list_runs,
                            new_run_dir, project_dir, read_run_json, safe_join,
                            write_run_json)


def test_create_project_makes_four_dirs_and_a_marker():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        for sub in ("inputs", "yaml", "runs", "reports"):
            assert (p / sub).is_dir(), sub
        meta = json.loads((p / MARKER).read_text(encoding="utf-8"))
        assert meta["name"] == "alpha" and meta["schema"] == 1, meta


def test_create_project_is_idempotent_and_keeps_the_marker():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        marker = p / MARKER
        first = marker.read_text(encoding="utf-8")
        create_project("alpha", td)
        assert marker.read_text(encoding="utf-8") == first, "创建不能覆盖已有项目元数据"


def test_names_that_could_escape_are_refused():
    for bad in ("", "  ", ".", "..", "a/b", "a\\b", ".hidden", "x" * 65, "有中文"):
        try:
            check_name(bad)
        except ProjectError:
            continue
        raise AssertionError(f"应当拒绝的项目名：{bad!r}")


def test_list_projects_skips_folders_without_a_marker():
    """Tk GUI folders (projects/my_simulation ...) have no marker and must not be adopted."""
    with tempfile.TemporaryDirectory() as td:
        create_project("alpha", td)
        (Path(td) / "my_simulation").mkdir()
        (Path(td) / "my_simulation" / "run.log").write_text("x", encoding="utf-8")
        names = [r["name"] for r in list_projects(td)]
        assert names == ["alpha"], names


def test_safe_join_refuses_traversal_and_absolute_paths():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        assert safe_join(root, "a/b.txt").name == "b.txt"
        for bad in ("../escape.txt", "a/../../escape.txt", str(root / "abs.txt")):
            try:
                safe_join(root, bad)
            except ProjectError:
                continue
            raise AssertionError(f"应当拒绝：{bad!r}")


def test_import_copies_into_inputs_only():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        src = Path(td) / "case.msh"
        src.write_bytes(b"x" * 1024)
        info = import_file(p, str(src))
        assert info["dest"] == p / "inputs" / "case.msh", info
        assert (p / "inputs" / "case.msh").stat().st_size == 1024
        assert not list((p / "inputs").glob("*.part")), "成功后不应残留 .part"


def test_import_does_not_overwrite_a_same_named_input():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        src = Path(td) / "case.msh"
        src.write_bytes(b"first")
        import_file(p, str(src))
        src.write_bytes(b"second")
        info = import_file(p, str(src))
        assert info["dest"].name == "case_1.msh", info
        assert (p / "inputs" / "case.msh").read_bytes() == b"first", "旧输入不能被覆盖"


def test_import_cleans_up_a_half_copy():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        src = Path(td) / "case.msh"
        src.write_bytes(b"x" * 16)

        def broken_copy(a, b):
            Path(b).write_bytes(b"half")
            raise OSError("disk fell over")

        try:
            import_file(p, str(src), copy_fn=broken_copy)
        except OSError as exc:
            assert "disk fell over" in str(exc)
        else:
            raise AssertionError("半拷贝必须抛错")
        assert not list((p / "inputs").iterdir()), "半拷贝不能留下任何文件"


def test_import_refuses_when_free_space_is_insufficient():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        src = Path(td) / "big.msh"
        src.write_bytes(b"x" * 1024)

        import webui.projects as P
        real = P.shutil.disk_usage
        P.shutil.disk_usage = lambda _p: type("U", (), {"free": 100, "total": 200, "used": 100})()
        try:
            import_file(p, str(src))
        except ProjectError as exc:
            assert "磁盘余量不足" in str(exc), exc
        else:
            raise AssertionError("余量不足必须拒绝")
        finally:
            P.shutil.disk_usage = real


def test_import_refuses_a_relative_or_missing_source():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        for src in ("relative.msh", str(Path(td) / "nope.msh"), td):
            try:
                import_file(p, src)
            except ProjectError:
                continue
            raise AssertionError(f"应当拒绝：{src!r}")


def test_run_dirs_are_unique_and_sortable():
    import datetime

    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        stamp = datetime.datetime(2026, 10, 21, 13, 5, 0)
        a = new_run_dir(p, now=stamp)
        b = new_run_dir(p, now=stamp)
        assert a != b, "同一秒内两次运行必须落在不同目录"
        assert a.name.startswith("20261021-130500"), a.name
        assert sorted([a.name, b.name])[0] == a.name, "名字必须可按时间排序"


def test_run_json_roundtrip_and_cancel_marker():
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        write_run_json(run, status="running", pid=123, config="config.yaml")
        assert read_run_json(run)["status"] == "running"
        write_run_json(run, status="cancelled", pid=123)
        assert read_run_json(run)["status"] == "cancelled"
        assert not list(run.glob("run.json.part")), "原子写不应残留 .part"


def test_list_runs_is_newest_first():
    import datetime

    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        old = new_run_dir(p, now=datetime.datetime(2026, 1, 1, 0, 0, 0))
        new = new_run_dir(p, now=datetime.datetime(2026, 6, 1, 0, 0, 0))
        write_run_json(old, status="done")
        write_run_json(new, status="failed")
        names = [r["name"] for r in list_runs(p)]
        assert names[0] == new.name, names
        assert names == [new.name, old.name], names


def test_run_dir_is_absolute_even_when_the_project_path_is_relative():
    """A relative run dir inside a YAML produced runs/<ts>/projects/<p>/runs/<ts> - a doubled path."""
    with tempfile.TemporaryDirectory() as td:
        p = create_project("alpha", td)
        run = new_run_dir(p)
        assert run.is_absolute(), run
        assert "projects" not in run.parts[1:2], run.parts[:3]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all project-layout checks passed ({len(fns)})")
