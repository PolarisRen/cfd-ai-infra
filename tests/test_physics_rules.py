"""Physics rules are data, not per-case ifs: three unrelated cases must classify differently."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import math

from cfdautopipe.vector import rotate_direction
from cfdautopipe.physics_rules import apply_suggestions, check_physics_rules


def _ids(suggestions):
    return {s["id"] for s in suggestions}


def test_water_pipe_does_not_get_compressible_advice():
    water = {
        "physics": {"mach": 0.0, "reynolds": 5000},
        "fluid": {"energy": False, "viscosity_model": "laminar"},
        "boundary": {"boundaries": {
            "inlet": {"type": "velocity-inlet"}, "outlet": {"type": "pressure-outlet"}}},
    }
    s = check_physics_rules(water)
    assert "compressible_energy" not in _ids(s), s
    assert "compressible_laminar" not in _ids(s), s
    assert not [x for x in s if x["severity"] == "error"], s


def test_airfoil_at_mach_point_7_gets_energy_and_turbulence_advice():
    airfoil = {
        "physics": {"mach": 0.7},
        "fluid": {"energy": False, "viscosity_model": "laminar"},
        "boundary": {"boundaries": {"ff": {"type": "pressure-far-field"}}},
    }
    s = check_physics_rules(airfoil)
    ids = _ids(s)
    assert "compressible_energy" in ids and "compressible_laminar" in ids, s
    fixed = apply_suggestions(airfoil, s)
    assert fixed["fluid"]["energy"] is True
    assert fixed["fluid"]["viscosity_model"] == "k-omega-sst"


def test_heat_intent_enables_energy_even_at_zero_mach():
    box = {
        "physics": {"mach": 0.0},
        "fluid": {"energy": False, "viscosity_model": "k-omega-sst"},
        "boundary": {"boundaries": {"wall1": {"type": "wall"}}},
    }
    s = check_physics_rules(box, user_intent="帮我算机箱散热")
    assert "heat_transfer_energy" in _ids(s), s
    fixed = apply_suggestions(box, s)
    assert fixed["fluid"]["energy"] is True


def test_symmetry_pattern_is_checked_per_boundary():
    cfg = {
        "physics": {"mach": 0.0},
        "fluid": {"energy": True, "viscosity_model": "k-omega-sst"},
        "boundary": {"boundaries": {
            "origin-sym-1": {"type": "wall"},
            "origin-sym-2": {"type": "symmetry"},
            "inlet": {"type": "velocity-inlet"}}},
    }
    s = [x for x in check_physics_rules(cfg) if x["id"] == "symmetry_boundary"]
    assert len(s) == 1 and "origin-sym-1" in s[0]["message"], s
    fixed = apply_suggestions(cfg, s)
    assert fixed["boundary"]["boundaries"]["origin-sym-1"]["type"] == "symmetry"


def test_angle_of_attack_rotates_a_declared_freestream_direction():
    v = rotate_direction([1.0, 0.0, 0.0], 3.0, [0.0, 0.0, 1.0])
    assert abs(v[0] - math.cos(math.radians(3.0))) < 1e-12
    assert abs(v[1] - math.sin(math.radians(3.0))) < 1e-12
    assert abs(v[2]) < 1e-12
    # not hard-coded: a different base/axis works too
    w = rotate_direction([0.0, 1.0, 0.0], 90.0, [1.0, 0.0, 0.0])
    assert abs(w[2] - 1.0) < 1e-12
    assert rotate_direction([2.0, 0.0, 0.0], 0.0) == [1.0, 0.0, 0.0]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all physics-rule checks passed ({len(fns)})")
