"""8a: boundary types are applied through one shared mapping (record==execute).

The fake session is **stub-strict**: each group exposes ONLY the attributes the
real ansys-fluent-core 2025 R1 settings stubs declare (settings_251.pyi), so a
wrong attribute name (e.g. ``momentum.velocity`` or ``thermal.q``) raises
AttributeError here instead of silently passing a permissive mock.

Stub surface used (class -> attributes touched):
  velocity_inlet_child.momentum  (momentum_10): velocity_specification_method,
      velocity_magnitude, velocity_components, flow_direction, gauge_pressure
  pressure_outlet_child.momentum (momentum_9):  gauge_pressure
  wall_child.momentum            (momentum_11): shear_condition
  wall_child.thermal             (thermal_6):   thermal_condition, material,
      heat_flux, temperature, heat_transfer_coeff, free_stream_temp
  pressure_far_field_child.momentum  (momentum_7): gauge_pressure, mach_number,
      flow_direction
  pressure_far_field_child.thermal   (thermal_4): temperature
  pressure_far_field_child.turbulence(turbulence_2): turbulent_intensity

Run: python tests/test_boundary.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import boundary, planner, tools
from cfdautopipe.config import SimulationConfig


class _Val:
    """option/value leaf (gauge_pressure / mach_number / velocity_magnitude...)."""

    def __init__(self):
        self.option = None
        self.value = None


class _Dir:
    """flow_direction: ListObject[flow_direction_child] (option/value each)."""

    def __init__(self):
        self._items = [_Val(), _Val(), _Val()]

    def __getitem__(self, i):
        return self._items[i]


class _Turb:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _MomVelocityInlet:                      # momentum_10
    def __init__(self):
        self.velocity_specification_method = None
        self.velocity_magnitude = _Val()
        self.velocity_components = _Dir()
        self.flow_direction = _Dir()
        self.gauge_pressure = _Val()
        self.initial_gauge_pressure = _Val()
        # deliberately NO `velocity` - the stub does not have it


class _VelocityInletChild:
    def __init__(self):
        self.momentum = _MomVelocityInlet()
        self.turbulence = _Turb(turbulent_intensity=None,
                                turbulent_viscosity_ratio=None)
        self.thermal = _Turb(temperature=_Val())


class _MomPressureOutlet:                     # momentum_9
    def __init__(self):
        self.gauge_pressure = _Val()
        self.prevent_reverse_flow = None


class _PressureOutletChild:
    def __init__(self):
        self.momentum = _MomPressureOutlet()
        self.turbulence = _Turb(backflow_turbulent_intensity=None,
                                backflow_turbulent_viscosity_ratio=None)
        self.thermal = _Turb(backflow_total_temperature=_Val())


class _MomWall:                               # momentum_11
    def __init__(self):
        self.shear_condition = None


class _ThermalWall:                           # thermal_6
    def __init__(self):
        self.thermal_condition = None
        self.heat_flux = _Val()
        self.temperature = _Val()
        self.heat_transfer_coeff = _Val()
        self.free_stream_temp = _Val()
        # deliberately NO `q`


class _WallChild:
    def __init__(self):
        self.momentum = _MomWall()
        self.thermal = _ThermalWall()


class _MomFarField:                           # momentum_7
    def __init__(self):
        self.gauge_pressure = _Val()
        self.mach_number = _Val()
        self.flow_direction = _Dir()


class _ThermalFarField:                       # thermal_4
    def __init__(self):
        self.temperature = _Val()


class _TurbulenceFarField:                    # turbulence_2
    def __init__(self):
        self.turbulent_intensity = None


class _FarFieldChild:
    def __init__(self):
        self.momentum = _MomFarField()
        self.thermal = _ThermalFarField()
        self.turbulence = _TurbulenceFarField()


class _Families:
    def __init__(self):
        self.pressure_far_field = {}
        self.velocity_inlet = {}
        self.pressure_outlet = {}
        self.wall = {}
        self.symmetry = {}
        self.zone_types = []

    def set_zone_type(self, zone_list, new_type):
        self.zone_types.append((list(zone_list), new_type))


class _Sess:
    def __init__(self):
        self.setup = type("S", (), {"boundary_conditions": _Families()})()
        bcs = self.setup.boundary_conditions
        bcs.velocity_inlet["inlet"] = _VelocityInletChild()
        bcs.pressure_outlet["out"] = _PressureOutletChild()
        bcs.wall["w"] = _WallChild()
        bcs.symmetry["sym"] = object()
        bcs.pressure_far_field["ff"] = _FarFieldChild()


def test_velocity_inlet():
    s = _Sess()
    assert boundary.apply_boundary(
        s, "inlet", {"type": "velocity-inlet", "magnitude": 10.0}) == \
        "velocity-inlet"
    mom = s.setup.boundary_conditions.velocity_inlet["inlet"].momentum
    # no direction -> "Magnitude, Normal to Boundary" (was wrongly "Magnitude";
    # 现存断言修正：从编码病灶改为编码契约，引 A+ 真机 E2 条)
    assert mom.velocity_specification_method == "Magnitude, Normal to Boundary"
    # contract-pin (NOT a world-pin): guards OUR code against drifting off the
    # empirically-known allowed set; a Fluent version that changes the set can
    # only be caught by a real-machine re-check (E2 is the precedent).
    assert mom.velocity_specification_method in boundary._VELOCITY_SPEC_METHODS
    assert mom.velocity_magnitude.value == 10.0
    assert mom.velocity_magnitude.option == "value"
    assert ("inlet",) == tuple(s.setup.boundary_conditions.zone_types[0][0])


def test_pressure_outlet():
    s = _Sess()
    boundary.apply_boundary(s, "out", {"type": "pressure-outlet",
                                       "gauge_pressure": 0.0})
    g = s.setup.boundary_conditions.pressure_outlet["out"].momentum.gauge_pressure
    assert g.value == 0.0


def test_velocity_inlet_turbulence_and_temperature():
    s = _Sess()
    boundary.apply_boundary(s, "inlet", {
        "type": "velocity-inlet", "magnitude": 10.0,
        "turbulent_intensity": 0.05, "turbulent_viscosity_ratio": 10,
        "temperature": 300.0})
    z = s.setup.boundary_conditions.velocity_inlet["inlet"]
    assert z.turbulence.turbulent_intensity == 0.05
    assert z.turbulence.turbulent_viscosity_ratio == 10
    assert z.thermal.temperature.value == 300.0


def test_pressure_outlet_backflow():
    s = _Sess()
    boundary.apply_boundary(s, "out", {
        "type": "pressure-outlet", "gauge_pressure": 0.0,
        "prevent_reverse_flow": True, "backflow_turbulent_intensity": 0.06,
        "backflow_turbulent_viscosity_ratio": 12,
        "backflow_total_temperature": 310.0})
    z = s.setup.boundary_conditions.pressure_outlet["out"]
    assert z.momentum.prevent_reverse_flow is True
    assert z.turbulence.backflow_turbulent_intensity == 0.06
    assert z.turbulence.backflow_turbulent_viscosity_ratio == 12
    assert z.thermal.backflow_total_temperature.value == 310.0


def test_wall_thermal():
    s = _Sess()
    boundary.apply_boundary(s, "w", {"type": "wall", "temperature": 300.0,
                                     "heat_flux": 5.0})
    th = s.setup.boundary_conditions.wall["w"].thermal
    assert th.temperature.value == 300.0
    assert th.heat_flux.value == 5.0


def test_symmetry_is_type_only():
    s = _Sess()
    assert boundary.apply_boundary(s, "sym", {"type": "symmetry"}) == "symmetry"
    assert s.setup.boundary_conditions.zone_types[-1][1] == "symmetry"


def test_farfield_core_quantities():
    s = _Sess()
    boundary.apply_boundary(s, "ff", {"type": "pressure-far-field", "mach": 0.7,
                                      "gauge_pressure": 0.0,
                                      "direction": [1.0, 0.0, 0.0],
                                      "temperature": 288.0,
                                      "turbulent_intensity": 0.05})
    m = s.setup.boundary_conditions.pressure_far_field["ff"].momentum
    assert m.mach_number.value == 0.7
    assert m.gauge_pressure.value == 0.0
    assert m.flow_direction[0].value == 1.0
    assert m.flow_direction[1].value == 0.0
    ff = s.setup.boundary_conditions.pressure_far_field["ff"]
    assert ff.thermal.temperature.value == 288.0
    assert ff.turbulence.turbulent_intensity == 0.05


def test_unsupported_type_raises():
    s = _Sess()
    try:
        boundary.apply_boundary(s, "x", {"type": "mass-flow-inlet"})
    except ValueError:
        pass
    else:
        raise AssertionError("unsupported type must raise")


def test_tool_delegates():
    s = _Sess()
    res = tools.set_boundary(s, "inlet", {"type": "velocity-inlet",
                                          "magnitude": 5.0})
    assert res["ok"] is True, res
    assert res["data"]["type"] == "velocity-inlet"


def test_stub_surface_all_types():
    """Generic lock: every applied type must run against the stub-strict mock.

    A wrong attribute name (the class of bug this test exists for) would raise
    AttributeError here for ANY of the four types, not just velocity-inlet.
    """
    s = _Sess()
    specs = {
        "inlet": {"type": "velocity-inlet", "magnitude": 1.0,
                  "direction": [1.0, 0.0, 0.0], "turbulent_intensity": 0.05,
                  "turbulent_viscosity_ratio": 10, "temperature": 300.0},
        "out": {"type": "pressure-outlet", "gauge_pressure": 0.0,
                "prevent_reverse_flow": True,
                "backflow_turbulent_intensity": 0.06,
                "backflow_turbulent_viscosity_ratio": 12,
                "backflow_total_temperature": 310.0},
        "w": {"type": "wall", "temperature": 300.0, "heat_flux": 1.0},
        "sym": {"type": "symmetry"},
        "ff": {"type": "pressure-far-field", "mach": 0.7, "gauge_pressure": 0.0,
               "direction": [1.0, 0.0, 0.0], "temperature": 288.0,
               "turbulent_intensity": 0.05},
    }
    for zone, spec in specs.items():
        boundary.apply_boundary(s, zone, spec)   # AttributeError -> fail
    # derived method, direction branch (E2): with a direction -> "Magnitude and
    # Direction" (the two branches are pinned in this file + test_velocity_inlet)
    assert (s.setup.boundary_conditions.velocity_inlet["inlet"].momentum
            .velocity_specification_method == "Magnitude and Direction")


def test_planner_emits_all_supported_types():
    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".",
        "boundary": {"boundaries": {
            "in": {"type": "velocity-inlet", "magnitude": 1.0},
            "out": {"type": "pressure-outlet", "gauge_pressure": 0.0},
            "w": {"type": "wall"},
            "sym": {"type": "symmetry"},
            "ff": {"type": "pressure-far-field", "mach": 0.7},
            "weird": {"type": "mass-flow-inlet"}}}})
    plan = planner.default_plan(cfg)
    zones = {s["args"]["zone"] for s in plan if s["tool"] == "set_boundary"}
    assert zones == {"in", "out", "w", "sym", "ff"}, zones


def test_journal_marks_supported_applied():
    from cfdautopipe.drivers.fluent import build_journal

    cfg = SimulationConfig.from_dict({
        "name": "x", "output_dir": ".",
        "boundary": {"boundaries": {
            "in": {"type": "velocity-inlet", "magnitude": 1.0},
            "weird": {"type": "mass-flow-inlet"}}}})
    jou = build_journal(cfg)
    assert "APPLIED-BY-PYFLUENT: in : velocity-inlet" in jou
    assert "NOT-EXECUTED: weird : mass-flow-inlet" in jou


if __name__ == "__main__":
    test_velocity_inlet()
    test_pressure_outlet()
    test_velocity_inlet_turbulence_and_temperature()
    test_pressure_outlet_backflow()
    test_wall_thermal()
    test_symmetry_is_type_only()
    test_farfield_core_quantities()
    test_unsupported_type_raises()
    test_tool_delegates()
    test_stub_surface_all_types()
    test_planner_emits_all_supported_types()
    test_journal_marks_supported_applied()
    print("all boundary tests passed")
