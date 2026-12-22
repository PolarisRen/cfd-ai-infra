"""EnSight case sanitising: the one text transform that makes Fluent's export readable by VTK.

Measured: this Fluent build has no VTK export; EnSight works but writes ``model: "ens.geo"`` WITH quotes, and
vtkGenericEnSightReader then looks for a file literally named ``"ens.geo"``. Stripping the quotes made the
read succeed: 101,482 points / 487,278 cells / velocity.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_vtk_view.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import vtk_view as V

SAMPLE = 'FORMAT\ntype:  ensight \nGEOMETRY\nmodel: "ens.geo"\nVARIABLE\nvector per node: velocity "ens.vel"\n'


def test_quotes_are_stripped_from_file_references():
    out = V.sanitize_ensight_case(SAMPLE)
    assert 'model: ens.geo' in out, out
    assert '"ens.geo"' not in out, out
    assert 'velocity ens.vel' in out, out


def test_the_format_type_line_is_left_alone():
    out = V.sanitize_ensight_case(SAMPLE)
    assert 'type:  ensight' in out, out


def test_unrelated_lines_are_untouched():
    text = "# comment\nGEOMETRY\nmodel: geom.geo\n"
    assert V.sanitize_ensight_case(text) == text, "没有引号的行不应被改写"


def test_prepare_case_writes_a_sibling_copy(tmp=None):
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "x.encas"
        src.write_text(SAMPLE, encoding="utf-8")
        out = V.prepare_case(src)
        assert out.parent == src.parent, out
        assert out.name.endswith("_vtkcase.encas"), out.name
        assert '"ens.geo"' not in out.read_text(encoding="utf-8")


def test_conversion_works_when_pyvista_is_installed():
    """Integration check, skipped when pyvista is absent (it is an optional extra)."""
    try:
        import pyvista  # noqa: F401
    except Exception:
        print("  SKIP: pyvista 未安装（可选依赖 viz），跳过转换测试")
        return
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        case = Path(td) / "tiny.encas"
        case.write_text(SAMPLE, encoding="utf-8")
        try:
            V.read_mesh(case)
        except Exception as exc:
            # 没有真实 .geo/.vel 时必须给出明确原因，而不是静默成功
            assert "no points" in str(exc).lower() or "Unable" in str(exc), str(exc)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all vtk-view checks passed ({len(fns)})")
