"""§12+C3: boundary layers must be set on the Add Boundary Layers task with the
real datamodel keys, and read back (fail-closed).

The old code set ``PrismLayers``/``NumberOfLayers`` on the volume task, where no
such key exists (silently ignored -> BL never applied). Run:
python tests/test_bl_wiring.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import fluent_mesh as fm


class _Task:
    def __init__(self, drop=False):
        self.drop = drop
        self.Arguments = self
        self._state = {}

    def set_state(self, state):
        self._state.update(state)

    def get_state(self):
        return {} if self.drop else dict(self._state)

    def Execute(self):
        pass


class _Workflow:
    def __init__(self, task):
        self.TaskObject = {fm._T_BL: task}


class _Meshing:
    def __init__(self, task):
        self.workflow = _Workflow(task)


def test_bl_task_gets_real_keys():
    task = _Task()
    got = fm._add_boundary_layers(_Meshing(task), layers=5, first_height=1e-2,
                                  growth=1.2, zones=["airfoil_upper"])
    assert "PrismLayers" not in task._state
    assert task._state["NumberOfLayers"] == 5
    assert task._state["FirstHeight"] == 1e-2
    assert task._state["Rate"] == 1.2
    assert task._state["ZoneSelectionList"] == ["airfoil_upper"]
    assert task._state["AddChild"] == "yes"
    assert "BLControlName" in task._state
    assert got, "read-back must return the applied state"


def test_bl_readback_fail_closed():
    task = _Task(drop=True)
    try:
        fm._add_boundary_layers(_Meshing(task), layers=5)
        assert False, "a silent drop must fail closed"
    except RuntimeError as exc:
        assert "silent drop" in str(exc)


def test_first_height_unit_conversion():
    assert abs(fm._first_height_in_units(1e-5, "mm") - 1e-2) < 1e-12
    assert abs(fm._first_height_in_units(1e-5, "m") - 1e-5) < 1e-12


def test_no_prismlayers_in_product_source():
    # lock against reintroducing the dead volume-task key (comments may mention
    # it historically, so match the dict-key assignment form only)
    src = Path(fm.__file__).read_text(encoding="utf-8")
    assert '"PrismLayers":' not in src and "'PrismLayers':" not in src, \
        "volume-task PrismLayers must not return"


def test_watertight_bl_is_never_silent():
    # 2025R1/PyFluent does not create the prism control in the watertight
    # workflow; a requested BL must warn loudly, not silently produce zero.
    src = Path(fm.__file__).read_text(encoding="utf-8")
    assert "scoped_prisms.read" in src and "only-walls" in src
    assert "不生效" not in src


if __name__ == "__main__":
    test_bl_task_gets_real_keys()
    test_bl_readback_fail_closed()
    test_first_height_unit_conversion()
    test_no_prismlayers_in_product_source()
    test_watertight_bl_is_never_silent()
    print("all boundary-layer wiring tests passed")
