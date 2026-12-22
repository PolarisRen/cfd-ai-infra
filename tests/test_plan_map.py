"""Plan values must reach the APPLIED far-field spec; YAML must stop showing empty defaults.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.
Run: python tests/test_plan_map.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import params


def _cfg(farfield=None, bnd_type="pressure-far-field"):
    bnd = {"origin-airfoil_upper": {"type": "wall"}}
    if farfield is not None:
        bnd["origin-farfield"] = farfield
    return {"physics": {"mach": 0.8, "aoa_deg": 3.0},
            "boundary": {"boundaries": bnd}}


def test_physics_mach_and_aoa_are_copied_into_the_farfield():
    out, notes = params.map_plan_config(_cfg({}))
    spec = out["boundary"]["boundaries"]["origin-farfield"]
    assert spec["mach"] == 0.8 and spec["aoa_deg"] == 3.0, spec
    assert any("physics.mach" in n for n in notes), notes
    assert out["physics"]["mach"] == 0.8, "physics kept as reference"


def test_an_existing_farfield_mach_wins_and_is_not_overwritten():
    out, notes = params.map_plan_config(_cfg({"type": "pressure-far-field", "mach": 0.5}))
    assert out["boundary"]["boundaries"]["origin-farfield"]["mach"] == 0.5
    assert not any("mach" in n for n in notes), notes


def test_without_a_farfield_the_mapping_says_so_instead_of_inventing_one():
    out, notes = params.map_plan_config(
        {"physics": {"mach": 0.8}, "boundary": {"boundaries": {"w": {"type": "wall"}}}})
    assert "origin-farfield" not in out["boundary"]["boundaries"]
    assert any("无处写入" in n for n in notes), notes


def test_yaml_pruning_drops_empties_but_keeps_zero_and_false():
    pruned = params.prune_defaults({"a": None, "b": "", "c": [], "d": {}, "e": 0,
                                    "f": False, "g": 1.2,
                                    "boundary": {"boundaries": {"w": {"type": "wall"}}}})
    assert set(pruned) == {"e", "f", "g", "boundary"}, pruned
    assert pruned["e"] == 0 and pruned["f"] is False
    assert pruned["boundary"]["boundaries"]["w"]["type"] == "wall"


def test_serialize_does_not_emit_null_noise():
    text = params.serialize({"name": "x", "physics": {"mach": 0.8},
                             "fluid": {"temperature": None}})
    assert "null" not in text, text
    assert "mach: 0.8" in text, text


def test_quoted_numbers_and_dict_strings_are_coerced():
    draft = {"mesh": {"bl_target_y_plus": "1.0", "growth_rate": "1.2",
                      "inflation_layers": "28"},
             "results": {"reference": "{'area': 1.0, 'length': 1.0}"}}
    out, fixes = params.coerce_types(draft)
    assert out["mesh"]["bl_target_y_plus"] == 1.0, out
    assert out["mesh"]["growth_rate"] == 1.2
    assert out["mesh"]["inflation_layers"] == 28
    assert isinstance(out["results"]["reference"], dict), out
    assert any("bl_target_y_plus" in f for f in fixes), fixes


def test_physics_turbulence_maps_to_the_applied_viscosity_model():
    cfg = {"physics": {"mach": 0.8, "turbulence": "k-omega-sst"},
           "fluid": {"viscosity_model": "laminar"},
           "boundary": {"boundaries": {"origin-farfield": {"type": "pressure-far-field"}}}}
    out, notes = params.map_plan_config(cfg)
    assert out["fluid"]["viscosity_model"] == "k-omega-sst", out["fluid"]
    assert any("viscosity_model" in n for n in notes), notes


def test_an_explicit_viscosity_model_is_not_overwritten():
    cfg = {"physics": {"turbulence": "k-omega-sst"},
           "fluid": {"viscosity_model": "k-epsilon-standard"},
           "boundary": {"boundaries": {"origin-farfield": {"type": "pressure-far-field"}}}}
    out, notes = params.map_plan_config(cfg)
    assert out["fluid"]["viscosity_model"] == "k-epsilon-standard"


def test_a_stringified_reference_is_parsed_not_dicted_as_a_string():
    from cfdautopipe import planner

    assert planner.as_mapping("{'area': 1.0, 'length': 1.0}") == {"area": 1.0, "length": 1.0}
    assert planner.as_mapping({"area": 2.0}) == {"area": 2.0}
    assert planner.as_mapping("") == {}
    assert planner.as_mapping("not a dict") == {}


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all plan-map checks passed ({len(fns)})")
