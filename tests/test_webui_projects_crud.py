"""Fail-closed project/file CRUD tests (path containment, collisions)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import projects


def _project(root, name):
    return projects.create_project(name, root=root)


def test_rename_project_and_marker():
    with tempfile.TemporaryDirectory() as td:
        p = _project(td, "a")
        q = projects.rename_project(p, "b", root=td)
        assert q.is_dir() and (q / "project.json").is_file()
        assert '"name": "b"' in (q / "project.json").read_text(encoding="utf-8")


def test_rename_rejects_collision_and_traversal():
    with tempfile.TemporaryDirectory() as td:
        p = _project(td, "a")
        _project(td, "b")
        for bad in ("b", "../outside"):
            try:
                projects.rename_project(p, bad, root=td)
                assert False, bad
            except projects.ProjectError:
                pass


def test_delete_project_and_containment():
    with tempfile.TemporaryDirectory() as td:
        p = _project(td, "a")
        projects.delete_project(p, root=td)
        assert not p.exists()
        outside = Path(td).parent / "not-a-project"
        try:
            projects.delete_project(outside, root=td)
            assert False
        except projects.ProjectError:
            pass


def test_file_rename_delete_is_contained():
    with tempfile.TemporaryDirectory() as td:
        p = _project(td, "a")
        f = p / "inputs" / "x.scdoc"
        f.write_text("x", encoding="utf-8")
        q = projects.rename_project_file(p, f, "y.scdoc", root=td)
        assert q.name == "y.scdoc" and not f.exists()
        projects.delete_project_file(p, q, root=td)
        assert not q.exists()
        outside = Path(td) / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        try:
            projects.delete_project_file(p, outside, root=td)
            assert False
        except projects.ProjectError:
            pass


if __name__ == "__main__":
    test_rename_project_and_marker()
    test_rename_rejects_collision_and_traversal()
    test_delete_project_and_containment()
    test_file_rename_delete_is_contained()
    print("all project CRUD checks passed (4)")
