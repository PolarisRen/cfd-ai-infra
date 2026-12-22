"""Run preflight: a draft may be saved, but it may not be LAUNCHED without the essentials.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_preflight.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.preflight import run_ready


def _cfg(tmp, **kw):
    geo = Path(tmp) / "m.scdoc"
    geo.write_text("x", encoding="utf-8")
    base = {
        "name": "t", "dimension": "3d",
        "geometry": {"file": str(geo), "units": "mm", "reference_length": 1000.0},
        "boundary": {"boundaries": {"origin-farfield": {"type": "pressure-far-field"}}},
        "mesh": {"inflation_layers": 0},
        "fluid": {"energy": False, "viscosity_model": "laminar"},
    }
    for key, value in kw.items():
        if isinstance(value, dict):
            base.setdefault(key, {}).update(value)
        else:
            base[key] = value
    return base


def test_the_empty_baseline_is_refused_not_launched():
    res = run_ready({"name": "ai_config", "dimension": "3d"})
    assert res["ok"] is False, res
    joined = " ".join(res["errors"])
    assert "几何文件" in joined and "边界条件" in joined, res


def test_a_complete_minimal_case_passes():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(td))
    assert res["ok"] is True, res


def test_boundary_layers_without_walls_are_refused():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(td, mesh={"inflation_layers": 28, "bl_walls": []}))
    assert res["ok"] is False
    assert any("bl_walls" in e for e in res["errors"]), res


def test_transonic_without_energy_or_turbulence_is_refused():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(td, physics={"mach": 0.8}))
    joined = " ".join(res["errors"])
    assert res["ok"] is False
    assert "能量方程" in joined and "层流" in joined, res


def test_transonic_with_energy_and_turbulence_passes():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(
            td, physics={"mach": 0.8},
            fluid={"energy": True, "viscosity_model": "k-omega-sst"}))
    assert res["ok"] is True, res


def test_solid_only_is_a_hard_block_not_a_warning():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(td, geometry={"domain_type": "solid_only"}))
    assert res["ok"] is False
    assert any("solid_only" in e and "外流场" in e for e in res["errors"]), res


def test_a_boundary_mach_counts_as_the_intent():
    with tempfile.TemporaryDirectory() as td:
        res = run_ready(_cfg(
            td, boundary={"boundaries": {"ff": {"type": "pressure-far-field", "mach": 0.8}}}))
    assert res["ok"] is False and any("能量方程" in e for e in res["errors"]), res


def test_project_tree_is_nested_and_scoped():
    import tempfile

    from webui.projects import tree_nodes

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        a = root / "proj_a"
        (a / "inputs").mkdir(parents=True)
        (a / "yaml").mkdir()
        (a / "inputs" / "m.scdoc").write_text("x", encoding="utf-8")
        (a / "yaml" / "c.yaml").write_text("name: x", encoding="utf-8")
        (a / "plans").mkdir()
        (a / "plans" / "p1.md").write_text("# plan", encoding="utf-8")
        (a / "mesh" / "case1").mkdir(parents=True)
        (a / "mesh" / "case1" / "m.msh.h5").write_text("x", encoding="utf-8")
        nodes = tree_nodes([{"name": "A", "path": a}], selected=str(a),
                           runs_by_path={str(a): [{"name": "run1", "status": "done"}]})
        node = nodes[0]
        assert node["selected"] is True
        assert [Path(p).name for p in node["inputs"]] == ["m.scdoc"]
        assert [Path(p).name for p in node["yamls"]] == ["c.yaml"]
        assert [Path(p).name for p in node["meshes"]] == ["m.msh.h5"], node["meshes"]
        assert [Path(p).name for p in node["plans"]] == ["p1.md"], node["plans"]
        assert node["runs"][0]["status"] == "done"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all preflight checks passed ({len(fns)})")
