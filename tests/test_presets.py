# -*- coding: utf-8 -*-
"""Calculation-settings presets: extends -> deep merge -> provenance -> sha256.

Run: python tests/test_presets.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import (SimulationConfig, load_and_validate,  # noqa: E402
                                load_sim, to_plain_dict)
from cfdautopipe.errors import ConfigError  # noqa: E402
from cfdautopipe.materials import is_compressible  # noqa: E402
from cfdautopipe.presets import (PresetError, load_preset_sim,  # noqa: E402
                                 resolve_preset_file, write_resolved_config)

PRESETS = ROOT / "presets"
EXAMPLE = ROOT / "examples" / "cylinder2d_re100_preset.yaml"

def _write(dir_path: Path, name: str, text: str) -> Path:
    p = dir_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _raises(exc_type, fn, *must_contain):
    try:
        fn()
    except exc_type as exc:
        msg = str(exc)
        for needle in must_contain:
            assert needle in msg, (needle, msg)
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"expected {exc_type.__name__}, got {type(exc).__name__}: {exc}") from exc
    raise AssertionError(f"expected {exc_type.__name__}, nothing raised")


def test_deep_merge_order_and_sources():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write(d, "base.yaml", """
name: base-name
fluid: {model: pressure-based, viscosity_model: laminar, time: steady,
        density: 1.0, viscosity: 0.1}
solve:
  max_iterations: 10
  convergence: {residuals: 1.0e-4}
  pyfluent_overrides: {"a.b": 1, "b.c": 1}
results:
  fields: [pressure]
  reference: {area: 1.0, length: 1.0}
""")
        _write(d, "scene.yaml", """
extends: base.yaml
fluid: {energy: true}
solve:
  max_iterations: 20
  convergence: {residuals: 1.0e-5}
results:
  fields: [pressure, velocity]
  reference: {area: 2.0}
""")
        _write(d, "extra.yaml", """
solve:
  convergence: {residuals: 2.0e-5}
  pyfluent_overrides: {"b.c": 2, "extra": true}
""")
        case = _write(d, "case.yaml", """
extends: [scene.yaml, extra.yaml]
name: case-name
fluid: {viscosity: 0.01}
solve: {max_iterations: 30}
results:
  reference: {length: 3.0}
""")
        r = resolve_preset_file(case)
        c = r.config
        # list order: scene (and its parent base) first, then extra, then case
        assert [layer.label for layer in r.layers] == [
            "preset:base.yaml", "preset:scene.yaml",
            "preset:extra.yaml", "case"], r.layers
        assert [layer.kind for layer in r.layers] == [
            "preset", "preset", "preset", "case"]
        # scalars/lists from the later layer win; mappings merge by key
        assert c["name"] == "case-name"
        assert c["fluid"]["density"] == 1.0           # kept from base
        assert c["fluid"]["viscosity"] == 0.01        # case override
        assert c["fluid"]["energy"] is True           # scene
        assert c["solve"]["max_iterations"] == 30     # case
        assert c["solve"]["convergence"]["residuals"] == 2.0e-5  # extra > scene
        assert c["results"]["fields"] == ["pressure", "velocity"]  # list atomic
        assert c["results"]["reference"] == {
            "area": 2.0, "length": 3.0}                # recursive: base length -> case
        assert c["solve"]["pyfluent_overrides"] == {
            "a.b": 1, "b.c": 2, "extra": True}         # recursive dict merge
        # provenance: every final leaf has the layer that last wrote it
        s = r.sources
        assert s["name"] == "case"
        assert s["fluid.density"] == "preset:base.yaml"
        assert s["fluid.viscosity"] == "case"
        assert s["fluid.energy"] == "preset:scene.yaml"
        assert s["solve.max_iterations"] == "case"
        assert s["solve.convergence.residuals"] == "preset:extra.yaml"
        assert s["results.fields"] == "preset:scene.yaml"
        assert s["results.reference.area"] == "preset:scene.yaml"
        assert s["results.reference.length"] == "case"
        assert s["solve.pyfluent_overrides.a.b"] == "preset:base.yaml"
        assert s["solve.pyfluent_overrides.b.c"] == "preset:extra.yaml"
        assert s["solve.pyfluent_overrides.extra"] == "preset:extra.yaml"
        # no container path is left in sources when its leaves were recorded
        assert "results.reference" not in s and "fluid" not in s
        # the same merged dict is accepted by the canonical loader entry
        cfg = load_sim(case)
        assert cfg.name == "case-name" and cfg.solve.max_iterations == 30
        assert cfg.fluid.density == 1.0 and cfg.fluid.viscosity == 0.01
        assert cfg._preset_resolution.sha256 == r.sha256


def test_null_deletes_inherited_keys_and_type_replacement():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write(d, "base2.yaml", """
name: base2
fluid: {model: pressure-based, custom: {keep: 1, drop: 2}}
solve:
  pyfluent_overrides: {x: 1, y: 2}
  monitors: [a, b]
results:
  fields: [pressure]
  reference: {area: 1.0, length: 2.0}
""")
        child = _write(d, "child2.yaml", """
extends: base2.yaml
name: child2
fluid: {custom: {drop: null, add: 3}}
solve: {pyfluent_overrides: {x: null}}
results: {fields: [velocity]}
""")
        r = resolve_preset_file(child)
        c = r.config
        assert c["fluid"]["custom"] == {"keep": 1, "add": 3}   # null deletes one key
        assert c["solve"]["pyfluent_overrides"] == {"y": 2}    # null deletes one override
        assert c["results"]["reference"] == {"area": 1.0, "length": 2.0}
        assert "solve.pyfluent_overrides.x" not in r.sources
        assert "fluid.custom.drop" not in r.sources
        assert r.sources["fluid.custom.keep"] == "preset:base2.yaml"
        assert r.sources["fluid.custom.add"] == "case"
        assert r.sources["solve.pyfluent_overrides.y"] == "preset:base2.yaml"
        # null at a mapping root removes the whole inherited block
        nuked = _write(d, "nuked.yaml", """
extends: base2.yaml
name: nuked
solve: {pyfluent_overrides: null}
""")
        rn = resolve_preset_file(nuked)
        assert "pyfluent_overrides" not in rn.config["solve"]
        assert not [k for k in rn.sources if k.startswith("solve.pyfluent_overrides")]
        # {} is an empty merge, NOT a delete (inherited keys stay)
        empty = _write(d, "empty.yaml", """
extends: base2.yaml
name: empty
solve: {pyfluent_overrides: {}}
""")
        re = resolve_preset_file(empty)
        assert re.config["solve"]["pyfluent_overrides"] == {"x": 1, "y": 2}
        # scalar/list replacing a mapping drops all descendant sources
        typed = _write(d, "typed.yaml", """
extends: base2.yaml
name: typed
results: {reference: [1, 2]}
""")
        rt = resolve_preset_file(typed)
        assert rt.config["results"]["reference"] == [1, 2]
        assert rt.sources["results.reference"] == "case"
        assert not [k for k in rt.sources if k.startswith("results.reference.")]


def test_missing_cycle_bad_extends_and_unknown_keys_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write(d, "ok.yaml", "name: ok\nfluid: {model: pressure-based}\n")
        _write(d, "a.yaml", "extends: b.yaml\nname: a\n")
        _write(d, "b.yaml", "extends: a.yaml\nname: b\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "a.yaml"),
                "循环引用", "a.yaml", "b.yaml")
        _raises(ConfigError, lambda: resolve_preset_file(d / "a.yaml"), "循环引用")
        _write(d, "self.yaml", "extends: self.yaml\nname: s\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "self.yaml"), "循环引用")
        _write(d, "missing.yaml", "extends: no_such_preset.yaml\nname: m\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "missing.yaml"),
                "不存在", "no_such_preset.yaml")
        _write(d, "bad_type.yaml", "extends: {a: b}\nname: x\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "bad_type.yaml"),
                "extends 必须")
        _write(d, "bad_list.yaml", "extends: []\nname: x\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "bad_list.yaml"),
                "空列表")
        _write(d, "bad_item.yaml", "extends: [ok.yaml, 3]\nname: x\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "bad_item.yaml"),
                "非空路径字符串")
        _write(d, "unknown_top.yaml", "extends: ok.yaml\nname: x\nsovle: {max_iterations: 1}\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "unknown_top.yaml"),
                "未知顶层键", "sovle")
        _write(d, "unknown_section.yaml",
               "extends: ok.yaml\nname: x\nsolve: {totally_unknown: 1}\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "unknown_section.yaml"),
                "未知配置项", "solve.totally_unknown")
        _write(d, "unknown_nested.yaml",
               "extends: ok.yaml\nname: x\nphysics: {turbulence: {bogus: 1}}\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "unknown_nested.yaml"),
                "未知配置项", "physics.turbulence.bogus")
        _write(d, "unknown_top_preset.yaml", "fluid: {model: pressure-based}\nmeshh: {}\n")
        _raises(PresetError, lambda: resolve_preset_file(d / "unknown_top_preset.yaml"),
                "未知顶层键", "meshh")
        _raises(PresetError, lambda: resolve_preset_file(d / "nope.yaml"), "不存在")
        # A dict entry cannot resolve relative extends -> explicit ConfigError, never ignored.
        _raises(ConfigError, lambda: SimulationConfig.from_dict(
            {"name": "x", "extends": "presets/common_numerics.yaml"}),
            "extends", "文件入口")
        # legacy aliases are canonicalised per layer before the strict check
        legacy = _write(d, "legacy.yaml",
                        "extends: ok.yaml\nname: legacy\nfluid: {solver: pressure-based}\n"
                        "solve: {time_step: 0.05}\n")
        rl = resolve_preset_file(legacy)
        assert rl.config["fluid"]["model"] == "pressure-based"
        assert rl.config["solve"]["transient_time_step"] == 0.05


def test_hash_is_stable_content_addressed_and_resolved_yaml_roundtrips():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        # key order / path spelling / cwd must not change the hash
        _write(d, "base_t.yaml", """
name: t
case_file: mesh.cas.h5
output_dir: out
fluid: {model: pressure-based, density: 1.0}
boundary: {use_case_bcs: true}
""")
        (d / "mesh.cas.h5").write_text("x", encoding="utf-8")
        case_a = _write(d, "case_a.yaml", """
extends: base_t.yaml
name: t
fluid: {viscosity: 0.02}
""")
        case_b = _write(d, "case_b.yaml", """
fluid: {viscosity: 0.02}
name: t
extends: base_t.yaml
""")
        old_cwd = os.getcwd()
        try:
            r_a = resolve_preset_file(case_a)
            os.chdir(td)
            r_rel = resolve_preset_file("case_a.yaml")
            os.chdir(str(ROOT))
            r_abs = resolve_preset_file(str(case_a.resolve()))
        finally:
            os.chdir(old_cwd)
        assert r_a.sha256 == r_rel.sha256 == r_abs.sha256
        assert r_a.resolved_yaml == r_rel.resolved_yaml == r_abs.resolved_yaml
        assert r_a.sources == r_rel.sources == r_abs.sources
        assert r_a.sha256 == hashlib.sha256(
            r_a.resolved_yaml.encode("utf-8")).hexdigest()
        assert len(r_a.sha256) == 64
        r_b = resolve_preset_file(case_b)
        assert r_b.sha256 == r_a.sha256, "key order must not change the hash"
        assert "extends" not in r_a.config
        # any effective change changes the hash
        changed = _write(d, "case_changed.yaml", """
extends: base_t.yaml
name: t
fluid: {viscosity: 0.03}
""")
        assert resolve_preset_file(changed).sha256 != r_a.sha256
        # write resolved YAML + provenance; written bytes hash to resolved.sha256
        out = write_resolved_config(r_a, d / "resolved.yaml")
        written = Path(out["yaml"])
        assert hashlib.sha256(written.read_bytes()).hexdigest() == r_a.sha256
        assert out["sha256"] == r_a.sha256
        prov_path = Path(out["provenance"])
        assert prov_path.is_file() and prov_path.name == "resolved.yaml.provenance.json"
        prov = json.loads(prov_path.read_text(encoding="utf-8"))
        assert prov["sha256"] == r_a.sha256
        assert prov["sources"]["fluid.viscosity"] == "case"
        assert prov["sources"]["fluid.density"] == "preset:base_t.yaml"
        assert [layer["label"] for layer in prov["layers"]] == [
            "preset:base_t.yaml", "case"]
        # The resolved file has no extends and loads through the normal entry,
        # with relative paths resolved against its own (same) directory.
        cfg = load_sim(written)
        assert cfg.name == "t" and cfg.fluid.density == 1.0 and cfg.fluid.viscosity == 0.02
        assert Path(cfg.case_file) == (d / "mesh.cas.h5").resolve()
        assert Path(cfg.output_dir) == (d / "out").resolve()
        assert not hasattr(cfg, "_preset_resolution")  # plain file, no extends chain
        # provenance can be switched off
        out2 = write_resolved_config(r_a, d / "only.yaml", provenance=False)
        assert out2["provenance"] is None
        assert not (d / "only.yaml.provenance.json").exists()


def test_existing_examples_keep_working_and_new_example_matches_baseline():
    # Plain (non-extends) configs still parse with their historical warn-only
    # tolerance for removed/legacy keys.
    for name in ("cylinder2d_re100.yaml", "cylinder2d_re100_saturation.yaml",
                 "naca0012_platform.yaml", "pipe_flow.yaml",
                 "workbench_preflight_demo.yaml"):
        cfg = SimulationConfig.from_file(ROOT / "examples" / name)
        assert cfg.name, name
    pipe = SimulationConfig.from_file(ROOT / "examples" / "pipe_flow.yaml")
    assert pipe.fluid.model == "pressure-based"   # legacy fluid.solver alias
    old = load_sim(ROOT / "examples" / "cylinder2d_re100.yaml")
    assert old.name == "cylinder2d_re100" and old.fluid.time == "transient"
    assert old.solve.transient_time_step == 0.05 and old.solve.p_v_coupling == "PISO"
    assert old.solve.max_iterations == 600
    assert not hasattr(old, "_preset_resolution")
    # New preset-based example: same physical baseline, only the case layer is local.
    new = load_sim(EXAMPLE)
    assert new.name == "cylinder2d_re100_preset"
    assert (new.dimension, new.fluid.time, new.fluid.viscosity_model) == (
        "2d", "transient", "laminar")
    assert new.fluid.energy is False
    assert new.fluid.density == 1.0 and new.fluid.viscosity == 0.01
    assert new.solve.max_iterations == old.solve.max_iterations == 600
    assert new.solve.transient_time_step == old.solve.transient_time_step == 0.05
    assert new.solve.p_v_coupling == old.solve.p_v_coupling == "PISO"
    assert new.solve.convergence["residuals"] == 1.0e-5
    assert new.solve.initialize == "hybrid"
    assert new.solve.pyfluent_overrides["solution.methods.transient_formulation"] == \
        "unsteady-2nd-order"
    assert new.solve.pyfluent_overrides[
        "solution.run_calculation.transient_controls.max_iter_per_time_step"] == 20
    assert new.solve.pyfluent_overrides[
        "solution.methods.spatial_discretization.gradient_scheme"] == \
        "least-square-cell-based"
    assert new.solve.pyfluent_overrides[
        "solution.methods.spatial_discretization.discretization_scheme.mom"] == \
        "second-order-upwind"
    assert new.boundary.boundaries == old.boundary.boundaries
    assert new.results.forces == ["cylinder"]
    assert new.results.reference == old.results.reference
    assert new.results.save_format == old.results.save_format == "h5"
    # The prepared case is an untracked local runtime fixture and is not
    # shipped in the public repository; only path resolution is checked here.
    assert Path(new.case_file).is_absolute()
    assert Path(new.case_file) == Path(old.case_file)
    assert new.output_dir.endswith("workflow_preset_trial")
    assert not new.output_dir.endswith("workflow_trial")
    assert is_compressible(new) is False
    # roundtrip through the serializer and clean dict construction
    plain = to_plain_dict(new)
    assert "extends" not in plain
    assert SimulationConfig.from_dict(plain).name == "cylinder2d_re100_preset"
    # load_preset_sim is the preset-aware alias of the canonical entry
    via_preset = load_preset_sim(EXAMPLE)
    assert via_preset.name == new.name
    assert via_preset._preset_resolution.sha256 == \
        resolve_preset_file(EXAMPLE).sha256


def _assert_common_preset_fields(r):
    c = r.config
    assert "transient_time_step" not in c["solve"]
    assert "p_v_coupling" not in c["solve"]
    assert "fluid" not in c
    assert c["solve"]["parallel"] == 0
    assert c["solve"]["convergence"]["residuals"] == 1.0e-5
    overrides = c["solve"]["pyfluent_overrides"]
    assert overrides == {
        "solution.methods.spatial_discretization.gradient_scheme":
            "least-square-cell-based",
        "solution.methods.spatial_discretization.discretization_scheme.pressure":
            "second-order",
        "solution.methods.spatial_discretization.discretization_scheme.mom":
            "second-order-upwind",
    }, overrides
    assert c["results"]["fields"] == ["pressure", "velocity"]
    assert c["results"]["export_formats"] == ["csv", "png"]
    assert c["results"]["save_format"] == "h5"
    assert c["report"]["auto"] is True and c["report"]["format"] == "docx"
    for path in c["solve"]["pyfluent_overrides"]:
        for transient_or_comp_only in ("transient", "omega", "temperature",
                                       "density", "max_iter"):
            assert transient_or_comp_only not in path, (path, transient_or_comp_only)


def test_scene_templates_resolve_and_are_accepted_by_config_validation():
    common = resolve_preset_file(PRESETS / "common_numerics.yaml")
    _assert_common_preset_fields(common)
    assert [layer.label for layer in common.layers] == ["case"]
    assert all(src == "case" for src in common.sources.values())

    transient = resolve_preset_file(PRESETS / "incomp_laminar_transient.yaml")
    ct = transient.config
    assert [layer.label for layer in transient.layers] == [
        "preset:common_numerics.yaml", "case"]
    assert ct["fluid"] == {
        "model": "pressure-based", "viscosity_model": "laminar",
        "time": "transient", "energy": False, "operating_pressure": 0.0,
    }, ct["fluid"]
    assert "density" not in ct["fluid"] and "viscosity" not in ct["fluid"]
    assert ct["solve"]["max_iterations"] == 600
    assert ct["solve"]["transient_time_step"] == 0.05
    assert ct["solve"]["initialize"] == "hybrid"
    assert ct["solve"]["p_v_coupling"] == "PISO"
    to = ct["solve"]["pyfluent_overrides"]
    assert to["solution.methods.transient_formulation"] == "unsteady-2nd-order"
    assert to["solution.run_calculation.transient_controls.max_iter_per_time_step"] == 20
    assert to["solution.methods.spatial_discretization.gradient_scheme"] == \
        "least-square-cell-based"
    assert transient.sources["solve.convergence.residuals"] == \
        "preset:common_numerics.yaml"
    assert transient.sources["solve.p_v_coupling"] == "case"
    assert transient.sources["fluid.time"] == "case"

    comp = resolve_preset_file(PRESETS / "comp_rans_steady.yaml")
    cc = comp.config
    assert [layer.label for layer in comp.layers] == [
        "preset:common_numerics.yaml", "case"]
    assert cc["fluid"]["model"] == "pressure-based"
    assert cc["fluid"]["viscosity_model"] == "k-omega-sst"
    assert cc["fluid"]["time"] == "steady"
    assert cc["fluid"]["energy"] is True
    assert cc["fluid"]["operating_pressure"] == 0.0
    assert cc["fluid"]["specific_heat"] == 1004.675
    assert abs(cc["fluid"]["thermal_conductivity"] - 0.025761258) < 1e-15
    # constant density/viscosity must NOT be in the compressible template
    assert "density" not in cc["fluid"] and "viscosity" not in cc["fluid"]
    assert "transient_time_step" not in cc["solve"]
    assert cc["solve"]["max_iterations"] == 4000
    assert cc["solve"]["initialize"] == "standard"
    assert cc["solve"]["p_v_coupling"] == "SIMPLE"
    co = cc["solve"]["pyfluent_overrides"]
    for eq in ("temperature", "k", "omega", "density"):
        assert co["solution.methods.spatial_discretization.discretization_scheme." + eq] \
            == "second-order-upwind", (eq, co)
    assert co["solution.methods.spatial_discretization.gradient_scheme"] == \
        "least-square-cell-based"
    assert not any("transient" in k or "max_iter_per_time_step" in k for k in co), co
    assert cc["results"]["fields"] == ["pressure", "velocity", "temperature"]
    assert "solve.convergence.residuals" in comp.sources
    assert comp.sources["solve.convergence.residuals"] == \
        "preset:common_numerics.yaml"

    # Every template field must be accepted by the REAL loader/validator when
    # composed with a minimal case layer (no Fluent; offline only).
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "mesh.cas.h5").write_text("x", encoding="utf-8")
        trans_case = _write(d, "trans_case.yaml", f"""
extends: {(PRESETS / 'incomp_laminar_transient.yaml').as_posix()}
name: trans_probe
dimension: 2d
mesh_mode: manual
case_file: mesh.cas.h5
fluid: {{density: 1.0, viscosity: 0.01}}
boundary:
  boundaries:
    inlet: {{type: velocity-inlet, magnitude: 1.0, direction: [1.0, 0.0, 0.0]}}
    outlet: {{type: pressure-outlet, gauge_pressure: 0.0}}
    wall: {{type: wall}}
output_dir: out_trans
""")
        cfg_t = load_and_validate(trans_case)
        assert cfg_t.fluid.time == "transient" and cfg_t.fluid.energy is False
        assert cfg_t.solve.transient_time_step == 0.05
        assert cfg_t.solve.pyfluent_overrides[
            "solution.run_calculation.transient_controls.max_iter_per_time_step"] == 20

        comp_case = _write(d, "comp_case.yaml", f"""
extends: {(PRESETS / 'comp_rans_steady.yaml').as_posix()}
name: comp_probe
dimension: 2d
mesh_mode: manual
case_file: mesh.cas.h5
boundary:
  boundaries:
    farfield: {{type: pressure-far-field, mach: 0.15, gauge_pressure: 183151.0219,
                temperature: 300.0, direction: [1.0, 0.0, 0.0]}}
    airfoil: {{type: wall}}
results:
  reference: {{velocity: 52.0828426644, density: 2.1268190426, area: 1.0, length: 1.0}}
output_dir: out_comp
""")
        cfg_c = load_and_validate(comp_case)
        assert cfg_c.fluid.time == "steady" and cfg_c.fluid.energy is True
        assert cfg_c.fluid.viscosity_model == "k-omega-sst"
        assert cfg_c.fluid.density is None and cfg_c.fluid.viscosity is None
        assert cfg_c.solve.transient_time_step is None
        assert cfg_c.solve.p_v_coupling == "SIMPLE"
        assert is_compressible(cfg_c) is True
        assert cfg_c._preset_resolution.sources["fluid.energy"] == \
            f"preset:{(PRESETS / 'comp_rans_steady.yaml').as_posix()}"
        assert cfg_c._preset_resolution.sources[
            "solve.pyfluent_overrides.solution.methods.spatial_discretization."
            "discretization_scheme.k"] == \
            f"preset:{(PRESETS / 'comp_rans_steady.yaml').as_posix()}"
        # SA entry via schema + null deletion of the SST-only override keys.
        sa_case = _write(d, "sa_case.yaml", f"""
extends: {comp_case.as_posix()}
name: sa_probe
fluid: {{viscosity_model: spalart-allmaras}}
solve:
  pyfluent_overrides:
    "solution.methods.spatial_discretization.discretization_scheme.k": null
    "solution.methods.spatial_discretization.discretization_scheme.omega": null
""")
        cfg_sa = load_sim(sa_case)
        assert cfg_sa.fluid.viscosity_model == "spalart-allmaras"
        assert cfg_sa.fluid.energy is True
        so = cfg_sa.solve.pyfluent_overrides
        assert not any(k.endswith(".k") or k.endswith(".omega") for k in so), so
        assert any(k.endswith(".temperature") for k in so)
        assert any(k.endswith(".density") for k in so)
        assert cfg_sa._preset_resolution.sources["fluid.viscosity_model"] == "case"


def main():
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print(f"  ok  {name}")
    print(f"all presets tests passed ({len(tests)})")


if __name__ == "__main__":
    main()
