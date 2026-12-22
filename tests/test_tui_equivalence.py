"""TUI record <-> settings execution equivalence lock (8b-2 follow-up).

For the five settings whose *record* is a TUI line but whose *execution* goes
through the settings/tools path, this asserts the two sides stay equivalent.
A recording fake session captures what the tools actually set; the mapping
output is parsed from its own command (never a hard-coded expectation, so the
test cannot drift in lock-step with the mapping).

Run: python tests/test_tui_equivalence.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_tui, tools
from cfdautopipe.config import SimulationConfig
from cfdautopipe.drivers.fluent import build_journal

_UNSET = "__unset__"


class _Eq:
    def __init__(self, rec):
        self._rec = rec
        self.check_convergence = False
        self._crit = _UNSET

    @property
    def absolute_criteria(self):
        return self._crit

    @absolute_criteria.setter
    def absolute_criteria(self, v):
        self._crit = v
        self._rec["residual"] = v


class _Eqs:
    def __init__(self, rec, names):
        self._rec = rec
        self._names = names
        self._eqs = {n: _Eq(rec) for n in names}

    def __call__(self):
        return list(self._names)

    def __getattr__(self, name):
        if name in self._eqs:
            return self._eqs[name]
        raise AttributeError(name)      # force alignment with real code


class _Solver:
    def __init__(self, rec):
        self._rec = rec
        self._time = _UNSET

    @property
    def time(self):
        return self._time

    @time.setter
    def time(self, v):
        self._time = v
        self._rec["time"] = v


class _Density:
    def __init__(self, rec):
        self._rec = rec
        self._option = _UNSET

    @property
    def option(self):
        return self._option

    @option.setter
    def option(self, v):
        self._option = v
        self._rec["material"] = v


class _AutoSave:
    def __init__(self, rec):
        self._rec = rec
        self._root = _UNSET
        self._freq = _UNSET

    @property
    def root_name(self):
        return self._root

    @root_name.setter
    def root_name(self, v):
        self._root = v
        self._rec["autosave_root"] = v

    @property
    def data_frequency(self):
        return self._freq

    @data_frequency.setter
    def data_frequency(self, v):
        self._freq = v
        self._rec["autosave_freq"] = v


class _Sess:
    """Records exactly what the tools set (explicit __unset__ otherwise)."""

    def __init__(self):
        self.rec = {}
        eqs = _Eqs(self.rec, ["continuity", "energy"])
        self.setup = type("S", (), {})()
        self.setup.general = type("G", (), {"solver": _Solver(self.rec)})()
        self.setup.materials = type("M", (), {
            "fluid": {"air": type("A", (), {"density": _Density(self.rec)})()}})()
        self.settings = type("Set", (), {})()
        self.settings.solution = type("So", (), {
            "monitor": type("Mo", (), {"residual": type("R", (), {
                "equations": eqs})()})()})()
        self.settings.file = type("F", (), {"auto_save": _AutoSave(self.rec)})()


def _cfg(**over):
    data = {"name": "e", "output_dir": ".", "case_file": "c.cas.h5",
            "fluid": {"time": "transient", "viscosity_model": "laminar"},
            # a farfield boundary makes the case compressible, so the material
            # record is the ideal-gas command (B1); constant presets record as
            # APPLIED-BY-PYFLUENT instead.
            "boundary": {"boundaries": {"far": {
                "type": "pressure-far-field", "mach": 0.7}}},
            "solve": {"convergence": {"residuals": 1e-4}, "autosave_every": 50},
            "results": {"save_format": "h5"}}
    data.update(over)
    return SimulationConfig.from_dict(data)


def test_time_equivalence():
    cfg = _cfg()
    sess = _Sess()
    assert tools.set_solver_time(sess, cfg.fluid.time)["ok"]
    # config "transient" is translated to a valid Fluent enum value
    assert sess.rec.get("time") == "unsteady-1st-order"
    assert fluent_tui.solver_time_value("transient") == "unsteady-1st-order"
    assert "unsteady" in fluent_tui.time_command(cfg)
    steady = _cfg(fluid={"time": "steady", "viscosity_model": "laminar"})
    assert "steady" in fluent_tui.time_command(steady)
    assert "unsteady" not in fluent_tui.time_command(steady)


def test_material_equivalence():
    cfg = _cfg()
    sess = _Sess()
    assert tools.set_material_ideal_gas(sess, "air")["ok"]
    assert sess.rec.get("material") == "ideal-gas"
    assert "ideal-gas" in fluent_tui.material_command(cfg)


def test_residual_equivalence():
    cfg = _cfg()
    sess = _Sess()
    tol = cfg.solve.convergence["residuals"]
    assert tools.set_monitors(sess, residuals=tol)["ok"]
    cmd = fluent_tui.residual_command(cfg)
    # parse the tolerance out of the mapping command (no hard-coded value)
    assert sess.rec.get("residual") == float(tol)
    assert float(cmd.split()[-1]) == float(tol)


def test_residual_unset_is_explicit():
    """residuals unset -> mapping "" and the tool sets nothing (code ran)."""
    cfg = _cfg(solve={"convergence": {}})
    sess = _Sess()
    assert tools.set_monitors(sess, residuals=None)["ok"]     # path executed
    assert "residual" not in sess.rec                        # explicit sentinel
    assert fluent_tui.residual_command(cfg) == ""


def test_autosave_equivalence():
    cfg = _cfg()
    sess = _Sess()
    assert tools.set_autosave(sess, cfg.name, cfg.solve.autosave_every)["ok"]
    assert sess.rec.get("autosave_freq") == 50
    assert fluent_tui.autosave_command(cfg).split()[-1] == "50"
    # unset -> no mapping line, tool sets nothing
    off = _cfg(solve={"convergence": {"residuals": 1e-4}, "autosave_every": 0})
    assert fluent_tui.autosave_command(off) == ""


def test_write_equivalence():
    """Both sides derive the write line from the same cfg (semantic equality)."""
    cfg = _cfg()
    line = fluent_tui.write_command(cfg)
    assert line in build_journal(cfg)


if __name__ == "__main__":
    test_time_equivalence()
    test_material_equivalence()
    test_residual_equivalence()
    test_residual_unset_is_explicit()
    test_autosave_equivalence()
    test_write_equivalence()
    print("all tui-equivalence tests passed")
