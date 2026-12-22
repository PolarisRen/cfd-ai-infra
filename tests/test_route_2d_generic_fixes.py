# -*- coding: utf-8 -*-
"""Offline tests for the minimal 2D generic-workflow fixes (no Fluent launch).

Runnable standalone (``python tests/test_route_2d_generic_fixes.py``) without
pytest, like the other standalone tests in this repository.

Covers:
  * boundary 2D flow_direction: a 2-component live flow_direction accepts the
    shared 3-vector spec when z == 0, and a non-zero z fails visibly;
  * 2D force/moment reports omit the 3D-only pressure_coordinate;
  * tools.report_forces forwards `dimension` and planner.default_plan supplies it;
  * tools.apply_pyfluent_api roots `solution.*` overrides at sess.settings.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import boundary, planner, tools  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from cfdautopipe.service.solve import _extract_forces, _extract_moments  # noqa: E402


def _raises(exc_type, fn, *args, match=None, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        if match is not None and str(match) not in str(exc):
            raise AssertionError(f"message {str(exc)!r} missing {match!r}")
        return exc
    raise AssertionError(f"expected {exc_type.__name__} was not raised")


def _approx(a, b, tol=1e-12):
    assert abs(a - b) <= tol, (a, b)


# --------------------------------------------------------------------------
# boundary 2D flow_direction
# --------------------------------------------------------------------------
class _Val:
    def __init__(self):
        self.option = None
        self.value = None


class _Dir2D:
    """2D live flow_direction: only two components exist (third raises IndexError)."""

    def __init__(self):
        self._items = [_Val(), _Val()]

    def __getitem__(self, i):
        return self._items[i]


class _Dir3D:
    def __init__(self):
        self._items = [_Val(), _Val(), _Val()]

    def __getitem__(self, i):
        return self._items[i]


def _inlet_node(direction_obj):
    mom = SimpleNamespace(
        velocity_specification_method=None, velocity_magnitude=_Val(),
        flow_direction=direction_obj, initial_gauge_pressure=_Val(),
        velocity_components=direction_obj,
    )
    return SimpleNamespace(momentum=mom, turbulence=SimpleNamespace(),
                           thermal=SimpleNamespace(temperature=_Val()))


def _farfield_node(direction_obj):
    mom = SimpleNamespace(gauge_pressure=_Val(), mach_number=_Val(),
                          flow_direction=direction_obj)
    return SimpleNamespace(momentum=mom, thermal=SimpleNamespace(temperature=_Val()),
                           turbulence=SimpleNamespace())


def test_velocity_inlet_2d_accepts_zero_third_component():
    node = _inlet_node(_Dir2D())
    boundary._velocity_inlet(node, {"magnitude": 1.0, "direction": [1.0, 0.0, 0.0],
                                    "initial_gauge_pressure": 0.0})
    m = node.momentum
    assert m.velocity_specification_method == "Magnitude and Direction"
    assert m.velocity_magnitude.value == 1.0
    assert (m.flow_direction[0].value, m.flow_direction[1].value) == (1.0, 0.0)
    assert m.velocity_magnitude.option == "value"
    assert m.initial_gauge_pressure.value == 0.0


def test_velocity_inlet_2d_rejects_nonzero_third_component():
    node = _inlet_node(_Dir2D())
    _raises(ValueError, boundary._velocity_inlet, node,
            {"magnitude": 1.0, "direction": [1.0, 0.0, 0.2]},
            match="flow_direction component 3")


def test_velocity_inlet_3d_still_writes_three_components():
    node = _inlet_node(_Dir3D())
    boundary._velocity_inlet(node, {"magnitude": 2.0, "direction": [0.0, 1.0, 0.0]})
    m = node.momentum
    assert [m.flow_direction[i].value for i in range(3)] == [0.0, 1.0, 0.0]


def test_farfield_2d_direction_and_nonzero_third_fails():
    node = _farfield_node(_Dir2D())
    boundary._farfield(node, {"gauge_pressure": 0.0, "mach_number": 0.1,
                              "direction": [1.0, 0.0, 0.0]})
    m = node.momentum
    assert (m.flow_direction[0].value, m.flow_direction[1].value) == (1.0, 0.0)
    assert m.mach_number.value == 0.1
    _raises(ValueError, boundary._farfield, _farfield_node(_Dir2D()),
            {"mach_number": 0.1, "direction": [1.0, 0.0, 0.5]},
            match="flow_direction component 3")


# --------------------------------------------------------------------------
# _extract_forces / _extract_moments 2D
# --------------------------------------------------------------------------
RAW_FORCE = {"cylinder": {"pressure-force": [0.3, 0.0, 0.0],
                          "viscous-force": [0.25, 0.0, 0.0],
                          "total-force": [0.55, 0.0, 0.0]}}
RAW_MOMENT = {"cylinder": {"total-moment": [0.0, 0.0, 0.1],
                           "total-moment-coeff": [0.0, 0.0, 0.2]}}


def _cfg(dimension="2d", **kw):
    data = {"name": "cyl2d", "dimension": dimension, "geometry": {"file": ""},
            "results": {"forces": ["cylinder"], "reference": {
                "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0}}}
    data.update(kw)
    return SimulationConfig.from_dict(data)


def _sess_force(record, raw=None):
    def get_forces(**kwargs):
        record.append(kwargs)
        return RAW_FORCE if raw is None else raw

    return SimpleNamespace(settings=SimpleNamespace(results=SimpleNamespace(
        report=SimpleNamespace(get_forces=get_forces))))


def test_extract_forces_2d_omits_pressure_coordinate():
    calls = []
    data = _extract_forces(_sess_force(calls), _cfg("2d"))
    assert data["forces_complete"] is True
    assert len(calls) == 1
    assert "pressure_coordinate" not in calls[0]
    assert "coordinate_value" not in calls[0]
    assert calls[0]["wall_zones"] == ["cylinder"]
    _approx(data["CD"], 0.55 / (0.5 * 1.0 * 1.0 * 1.0))


def test_extract_forces_3d_keeps_pressure_coordinate():
    calls = []
    data = _extract_forces(_sess_force(calls), _cfg("3d"))
    assert data["forces_complete"] is True
    assert calls[0]["pressure_coordinate"] == "z"
    assert calls[0]["coordinate_value"] == 0.0


def test_extract_forces_2d_with_strict_api_surface():
    # a strict 2D-like API that rejects the 3D-only kwargs must succeed for 2D
    def get_forces(**kwargs):
        if "pressure_coordinate" in kwargs:
            raise TypeError("invalid keyword argument 'pressure_coordinate'")
        return RAW_FORCE

    sess = SimpleNamespace(settings=SimpleNamespace(results=SimpleNamespace(
        report=SimpleNamespace(get_forces=get_forces))))
    data = _extract_forces(sess, _cfg("2d"))
    assert data["forces_complete"] is True
    assert data["net_total"] == [0.55, 0.0, 0.0]


def _moment_cfg(dimension):
    return _cfg(dimension, results={"forces": [], "moments": ["cylinder"],
                                    "reference": {"velocity": 1.0, "density": 1.0, "area": 1.0,
                                                  "length": 1.0, "moment_axis": "z"}})


def test_extract_moments_2d_omits_pressure_coordinate():
    calls = []

    def get_forces(**kwargs):
        calls.append(kwargs)
        return RAW_MOMENT

    sess = SimpleNamespace(settings=SimpleNamespace(results=SimpleNamespace(
        report=SimpleNamespace(get_forces=get_forces))))
    data = _extract_moments(sess, _moment_cfg("2d"))
    assert data["moments_complete"] is True
    assert "pressure_coordinate" not in calls[0]
    assert calls[0]["option"] == "moments"


def test_extract_moments_3d_keeps_pressure_coordinate():
    calls = []

    def get_forces(**kwargs):
        calls.append(kwargs)
        return RAW_MOMENT

    sess = SimpleNamespace(settings=SimpleNamespace(results=SimpleNamespace(
        report=SimpleNamespace(get_forces=get_forces))))
    data = _extract_moments(sess, _moment_cfg("3d"))
    assert data["moments_complete"] is True
    assert calls[0]["pressure_coordinate"] == "z"


# --------------------------------------------------------------------------
# tools.report_forces dimension forwarding + planner
# --------------------------------------------------------------------------
def test_tools_report_forces_forwards_dimension():
    import cfdautopipe.service as service

    seen = []

    def fake_extract(sess, cfg):
        seen.append(cfg.dimension)
        if cfg.dimension == "2d":
            return {"forces_complete": True, "zones": list(cfg.results.forces)}
        return {"forces_complete": False, "error": "3d probe"}

    orig = service._extract_forces
    service._extract_forces = fake_extract
    try:
        r = tools.report_forces(object(), surfaces=["cylinder"],
                                reference={"velocity": 1.0, "density": 1.0, "area": 1.0},
                                name="cyl2d", output_dir=".", dimension="2d")
        assert r["ok"] is True and seen == ["2d"]
        r3 = tools.report_forces(object(), surfaces=["cylinder"], dimension="3d")
        assert r3["ok"] is False and seen == ["2d", "3d"]
    finally:
        service._extract_forces = orig


def test_planner_passes_dimension_to_report_forces():
    for dimension in ("2d", "3d"):
        cfg = _cfg(dimension, results={"forces": ["cylinder"], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0}})
        plan = planner.default_plan(cfg)
        rf = [s for s in plan if s["tool"] == "report_forces"]
        assert len(rf) == 1
        assert rf[0]["args"]["dimension"] == dimension


# --------------------------------------------------------------------------
# tools.apply_pyfluent_api: solution.* rooted at sess.settings
# --------------------------------------------------------------------------
class _Leaf:
    def __init__(self, initial="x", allowed=None):
        self.value = initial
        self._allowed = allowed or ["unsteady-1st-order", "unsteady-2nd-order"]

    def allowed_values(self):
        return list(self._allowed)


class _Methods:
    def __init__(self):
        self.transient_formulation = "unsteady-1st-order"


class _Solution:
    def __init__(self):
        self.methods = _Methods()


class _Setup:
    def __init__(self):
        self.models = SimpleNamespace(viscous=SimpleNamespace(
            model=_Leaf("laminar", ["laminar", "k-omega"])))


class _Settings:
    def __init__(self):
        self.solution = _Solution()
        self.setup = _Setup()


def test_override_solution_path_roots_at_settings():
    s = _Settings()
    r = tools.apply_pyfluent_api(SimpleNamespace(settings=s),
                                 {"solution.methods.transient_formulation": "unsteady-2nd-order"})
    assert r["ok"] is True, r
    assert s.solution.methods.transient_formulation == "unsteady-2nd-order"
    assert r["data"]["applied"] == ["solution.methods.transient_formulation"]


def test_override_solution_path_rejects_disallowed_value():
    s = _Settings()
    s.solution.methods.transient_formulation = _Leaf("unsteady-1st-order")
    r = tools.apply_pyfluent_api(SimpleNamespace(settings=s),
                                 {"solution.methods.transient_formulation": "bogus"})
    assert r["ok"] is False
    assert r["status"] == "bad_override"
    assert s.solution.methods.transient_formulation.value == "unsteady-1st-order"


def test_override_setup_path_still_works():
    s = _Settings()
    r = tools.apply_pyfluent_api(SimpleNamespace(settings=s), {"models.viscous.model": "laminar"})
    assert r["ok"] is True, r
    assert s.setup.models.viscous.model == "laminar"


def test_override_unknown_solution_path_fails_with_path():
    s = _Settings()
    r = tools.apply_pyfluent_api(SimpleNamespace(settings=s),
                                 {"solution.methods.does_not_exist": 1})
    assert r["ok"] is False
    assert "solution.methods.does_not_exist" in r["error"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print("  ok", fn.__name__)
    print(f"all route_2d generic-fix tests passed ({len(fns)})")
