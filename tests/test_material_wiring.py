"""B1: material preset values must reach Fluent (never silently ignored).

Selecting "water" used to fill the GUI but the solver ran air. This pins the
wiring: constant presets are written; a compressible case keeps ideal-gas and
warns instead of applying a wrong density.

Run: python tests/test_material_wiring.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import materials
from cfdautopipe.config import SimulationConfig


class _Prop:
    def __init__(self):
        self.option = None
        self.value = None


class _Mat:
    def __init__(self):
        self.density = _Prop()
        self.viscosity = _Prop()
        self.thermal_conductivity = _Prop()
        self.specific_heat = _Prop()


class _Fluid:
    def __init__(self):
        self._d = {"air": _Mat()}

    def __getitem__(self, k):
        return self._d[k]

    def __call__(self):
        return list(self._d)

    def __iter__(self):
        return iter(self._d)


class _Sess:
    def __init__(self):
        self.fluid = _Fluid()
        self.setup = types.SimpleNamespace(
            materials=types.SimpleNamespace(fluid=self.fluid))


def test_constant_preset_reaches_fluent():
    sess = _Sess()
    res = tools.set_material(sess, material="", density=998.2,
                             viscosity=0.001003, thermal_conductivity=0.6,
                             specific_heat=4182.0, compressible=False)
    assert res["ok"] is True, res
    mat = sess.fluid["air"]
    assert mat.density.option == "constant"
    assert mat.density.value == 998.2
    assert mat.viscosity.value == 0.001003
    assert mat.thermal_conductivity.value == 0.6
    assert mat.specific_heat.value == 4182.0
    assert (res["data"]["applied"]["density"]) == 998.2


def test_compressible_keeps_ideal_gas_and_warns():
    sess = _Sess()
    res = tools.set_material(sess, material="", density=998.2,
                             viscosity=0.001003, compressible=True)
    assert res["ok"] is True, res
    mat = sess.fluid["air"]
    assert mat.density.option == "ideal-gas"
    assert mat.density.value is None          # constant value NOT applied
    assert res["data"]["warnings"], "a compressible case must warn"
    assert "忽略常量密度" in res["data"]["warnings"][0]


def test_no_density_keeps_ideal_gas():
    # legacy safety: no configured density -> ideal-gas, so a far-field case
    # whose zone lives in the .cas (not the config) still runs.
    sess = _Sess()
    res = tools.set_material(sess, material="", density=None, compressible=False)
    assert res["ok"] is True, res
    assert sess.fluid["air"].density.option == "ideal-gas"


def test_is_compressible():
    plain = SimulationConfig.from_dict({"name": "p"})
    assert materials.is_compressible(plain) is False
    farfield = SimulationConfig.from_dict({
        "name": "f", "boundary": {"boundaries": {
            "far": {"type": "pressure-far-field", "mach": 0.7}}}})
    assert materials.is_compressible(farfield) is True
    density_based = SimulationConfig.from_dict({
        "name": "d", "fluid": {"model": "density-based"}})
    assert materials.is_compressible(density_based) is True


def test_default_plan_wires_material():
    from cfdautopipe import planner

    cfg = SimulationConfig.from_dict({
        "name": "j", "output_dir": ".", "case_file": "c.cas.h5",
        "fluid": {"density": 998.2, "viscosity": 0.001003}})
    plan = planner.default_plan(cfg)
    step = next((s for s in plan if s["tool"] == "set_material"), None)
    assert step is not None, [s["tool"] for s in plan]
    assert step["args"]["density"] == 998.2
    assert step["args"]["viscosity"] == 0.001003


if __name__ == "__main__":
    test_constant_preset_reaches_fluent()
    test_compressible_keeps_ideal_gas_and_warns()
    test_no_density_keeps_ideal_gas()
    test_is_compressible()
    test_default_plan_wires_material()
    print("all material-wiring tests passed")
