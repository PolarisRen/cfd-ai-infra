"""Numeric unit tests: y+ helpers + validation enum tables (item 8).

Run: python tests/test_numeric_units.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import validation as VAL
from cfdautopipe.config import SimulationConfig
from cfdautopipe.mesh_advisor import _inverse_y_plus
from cfdautopipe.meshing import compute_y_plus


def test_compute_y_plus_monotonic_and_positive():
    speed, nu, rho = 10.0, 1.5e-5, 1.225
    vals = [compute_y_plus(speed, nu, y, rho)
            for y in (1e-6, 1e-5, 1e-4, 1e-3)]
    assert all(v > 0 for v in vals)
    assert vals == sorted(vals) and vals[0] < vals[-1]


def test_compute_y_plus_rejects_nonpositive():
    for kwargs in ({"u_inf": 0.0}, {"nu": 0.0}, {"y_wall": 0.0}, {"rho": 0.0},
                   {"u_inf": -1.0}, {"nu": -1.0}):
        args = {"u_inf": 10.0, "nu": 1.5e-5, "y_wall": 1e-5, "rho": 1.225}
        args.update(kwargs)
        try:
            compute_y_plus(**args)
            assert False, f"{kwargs} should raise"
        except ValueError:
            pass


def test_inverse_y_plus_roundtrip():
    speed, nu, rho = 10.0, 1.5e-5, 1.225
    for target in (1.0, 30.0, 300.0):
        y = _inverse_y_plus(speed, nu, rho, target)
        assert y is not None and y > 0
        got = compute_y_plus(speed, nu, y, rho)
        assert abs(got - target) / target < 1e-3, (target, got)


def test_inverse_y_plus_invalid_returns_none():
    assert _inverse_y_plus(0.0, 1.5e-5, 1.225, 30.0) is None
    assert _inverse_y_plus(10.0, 0.0, 1.225, 30.0) is None
    assert _inverse_y_plus(10.0, 1.5e-5, 1.225, 0.0) is None


def _cfg(**mesh_fluid):
    data = {"name": "n", "geometry": {"file": ""}, "output_dir": "."}
    data.update(mesh_fluid)
    return SimulationConfig.from_dict(data)


def _codes(result, kind="errors"):
    return {i.code for i in getattr(result, kind)}


def test_enum_tables_wellformed():
    tables = {
        "VALID_GEOMETRY_UNITS": VAL.VALID_GEOMETRY_UNITS,
        "VALID_MESH_METHODS": VAL.VALID_MESH_METHODS,
        "VALID_MESH_ENGINES": VAL.VALID_MESH_ENGINES,
        "VALID_SOLVER_MODELS": VAL.VALID_SOLVER_MODELS,
        "VALID_VISCOSITY_MODELS": VAL.VALID_VISCOSITY_MODELS,
        "VALID_RADIATION_MODELS": VAL.VALID_RADIATION_MODELS,
        "VALID_MULTIPHASE_MODELS": VAL.VALID_MULTIPHASE_MODELS,
        "VALID_TIME_SETTINGS": VAL.VALID_TIME_SETTINGS,
        "KNOWN_BOUNDARY_TYPES": VAL.KNOWN_BOUNDARY_TYPES,
        "KNOWN_RESULT_FIELDS": VAL.KNOWN_RESULT_FIELDS,
    }
    for name, table in tables.items():
        assert table, f"{name} is empty"
        assert all(isinstance(v, str) and v == v.lower() for v in table), name
    # inlet/outlet helper sets must be subsets of the known boundary types
    assert VAL._INLET_TYPES <= VAL.KNOWN_BOUNDARY_TYPES
    assert VAL._OUTLET_TYPES <= VAL.KNOWN_BOUNDARY_TYPES


def test_valid_mesh_engines_accepted():
    for engine in VAL.VALID_MESH_ENGINES:
        res = VAL.validate_config(_cfg(mesh={"engine": engine}))
        assert "mesh.bad_engine" not in _codes(res), engine


def test_invalid_mesh_engine_rejected():
    res = VAL.validate_config(_cfg(mesh={"engine": "nonsense"}))
    assert "mesh.bad_engine" in _codes(res)


def test_valid_viscosity_models_accepted():
    for model in VAL.VALID_VISCOSITY_MODELS:
        res = VAL.validate_config(_cfg(fluid={"viscosity_model": model}))
        assert "fluid.unknown_viscosity" not in _codes(res, "warnings"), model


def test_valid_geometry_units_accepted():
    for unit in VAL.VALID_GEOMETRY_UNITS:
        res = VAL.validate_config(_cfg(geometry={"file": "", "units": unit}))
        assert "geometry.units" not in _codes(res), unit


def test_valid_mesh_methods_accepted():
    for method in VAL.VALID_MESH_METHODS:
        res = VAL.validate_config(_cfg(mesh={"method": method}))
        assert "mesh.bad_method" not in _codes(res), method


if __name__ == "__main__":
    test_compute_y_plus_monotonic_and_positive()
    test_compute_y_plus_rejects_nonpositive()
    test_inverse_y_plus_roundtrip()
    test_inverse_y_plus_invalid_returns_none()
    test_enum_tables_wellformed()
    test_valid_mesh_engines_accepted()
    test_invalid_mesh_engine_rejected()
    test_valid_viscosity_models_accepted()
    test_valid_geometry_units_accepted()
    test_valid_mesh_methods_accepted()
    print("all numeric unit tests passed")
