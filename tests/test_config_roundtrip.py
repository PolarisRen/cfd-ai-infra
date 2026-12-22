"""Config projection lock (review R1-R4).

``to_config_dict`` must be a FAITHFUL projection of ``SimulationConfig``: no
field silently dropped (a missing field = a silent reset to default on any
clone/sweep/batch). R4 (full round-trip) is the real contract; R1-R3 are the
diagnostic decomposition. Failures report the SET DIFFERENCE, not a bare bool.

Run: python tests/test_config_roundtrip.py
"""
import dataclasses
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import (GeometryConfig, MeshConfig, FluidSetup,   # noqa: E402
                                BoundaryConfig, SolveConfig, ResultsConfig,
                                ReportConfig, SimulationConfig)
from cfdautopipe.service.common import to_config_dict                    # noqa: E402

#: free-form (zone -> spec) sections: their keys are user data, not a schema
DYNAMIC_SECTIONS = {"boundary"}
SECTION_TYPES = {"geometry": GeometryConfig, "mesh": MeshConfig,
                 "fluid": FluidSetup, "boundary": BoundaryConfig,
                 "solve": SolveConfig, "results": ResultsConfig,
                 "report": ReportConfig}


def _cfg():
    return SimulationConfig.from_dict({
        "name": "rt", "output_dir": ".",
        "geometry": {"file": "", "parametric": {"chord": 1.0}},
        "mesh": {"refinement": {"box": 1}},
        "solve": {"stall_timeout_sec": 123, "max_iterations": 7},
    })


def test_R1_top_level_keys():
    d = to_config_dict(_cfg())
    fields = {f.name for f in dataclasses.fields(SimulationConfig)}
    assert set(d) == fields, ("missing", fields - set(d), "extra", set(d) - fields)


def test_R2_section_keys():
    d = to_config_dict(_cfg())
    bad = []
    for s, cls in SECTION_TYPES.items():
        if s in DYNAMIC_SECTIONS:
            continue
        ff = {f.name for f in dataclasses.fields(cls)}
        dk = set((d.get(s) or {}).keys())
        if dk != ff:
            bad.append((s, sorted(ff - dk), sorted(dk - ff)))
    assert not bad, bad


def test_R3_values_equal():
    cfg = _cfg()
    d = to_config_dict(cfg)
    assert d["geometry"]["parametric"] == cfg.geometry.parametric
    assert d["mesh"]["refinement"] == cfg.mesh.refinement
    assert d["solve"]["stall_timeout_sec"] == cfg.solve.stall_timeout_sec
    assert d["solve"]["max_iterations"] == cfg.solve.max_iterations


def test_R4_roundtrip_identity():
    cfg = _cfg()
    d1 = to_config_dict(cfg)
    d2 = to_config_dict(SimulationConfig.from_dict(d1))
    assert d2 == d1, ("round-trip drift",
                      {k: (d1.get(k), d2.get(k)) for k in d1 if d1.get(k) != d2.get(k)})


def test_string_boundary_layer_numbers_are_parsed_as_floats():
    from cfdautopipe.config import SimulationConfig

    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".",
        "geometry": {"file": "a.scdoc", "units": "mm"},
        "mesh": {"inflation_layers": 40,
                 "bl_first_height": "0.0256866",
                 "bl_target_y_plus": "30.0"},
    })
    assert cfg.mesh.bl_first_height == 0.0256866, cfg.mesh.bl_first_height
    assert cfg.mesh.bl_target_y_plus == 30.0, cfg.mesh.bl_target_y_plus


def test_geometry_reference_length_is_a_number_and_domain_type_loads():
    from cfdautopipe.config import SimulationConfig

    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".",
        "geometry": {"file": "a.scdoc", "units": "mm",
                     "reference_length": "1000.0", "domain_type": "solid_only"},
    })
    assert cfg.geometry.reference_length == 1000.0
    assert cfg.geometry.domain_type == "solid_only"


if __name__ == "__main__":
    test_R1_top_level_keys()
    test_R2_section_keys()
    test_R3_values_equal()
    test_R4_roundtrip_identity()
    print("all config-roundtrip tests passed")
