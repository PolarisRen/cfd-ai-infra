"""Overrides: the trunk wins, and a failing path names itself.

The dangerous shape this prevents: the YAML trunk says ``fluid.viscosity_model: k-epsilon-standard`` while an
advanced override says ``models.viscous.model: k-omega``. Both would "apply", the solver would run k-omega,
and the report would print k-epsilon. Two books. So:

  * an edit that lands on a trunk field is written to the TRUNK, not to overrides (``precedence_target``);
  * a conflict that slipped in anyway is reported (``conflicts``) and the caller must refuse to run;
  * ``tools.apply_pyfluent_api`` stops at the first bad path and puts the PATH in the message.

The tool is exercised with a fake session, so no Fluent and no licence are needed.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_override_precedence.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import tools
from cfdautopipe.config import SimulationConfig, normalize_config
from cfdautopipe.planner import default_plan
from webui import fluent_reflect as R


class Leaf:
    def __init__(self, value, allowed=None):
        self._v = value
        self._allowed = allowed

    def get_state(self):
        return self._v

    def allowed_values(self):
        if self._allowed is None:
            raise AttributeError
        return list(self._allowed)


class Node:
    """A stand-in that behaves like a Fluent settings branch: writing a leaf stores the VALUE in it."""

    def __init__(self, **kw):
        object.__setattr__(self, "_kids", dict(kw))

    def __getattr__(self, name):
        kids = object.__getattribute__(self, "_kids")
        if name in kids:
            return kids[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        kids = object.__getattribute__(self, "_kids")
        if name in kids and isinstance(kids[name], Leaf):
            kids[name]._v = value          # Fluent 写的是叶子状态，不是替换叶子对象
            return
        kids[name] = value


class FakeSetup:
    def __init__(self, tree):
        self._tree = tree

    def __getattr__(self, name):
        if name in self._tree:
            return self._tree[name]
        raise AttributeError(name)


class FakeSess:
    def __init__(self, tree):
        self.settings = Node(setup=FakeSetup(tree))


def test_planner_runs_overrides_after_the_trunk_and_before_iterate():
    cfg = SimulationConfig.from_dict(normalize_config({
        "name": "t", "solve": {"pyfluent_overrides": {"models.viscous.model": "k-omega"}}}))
    names = [s["tool"] for s in default_plan(cfg)]
    assert "apply_pyfluent_api" in names, names
    assert names.index("apply_pyfluent_api") < names.index("iterate"), names
    assert names.index("apply_pyfluent_api") > names.index("set_viscous_model"), names


def test_no_step_is_emitted_when_there_are_no_overrides():
    cfg = SimulationConfig.from_dict(normalize_config({"name": "t"}))
    names = [s["tool"] for s in default_plan(cfg)]
    assert "apply_pyfluent_api" not in names, names


def test_apply_tool_writes_a_known_path_and_reads_back():
    sess = FakeSess({"models": Node(viscous=Node(model=Leaf("k-epsilon",
                                                           allowed=["k-epsilon", "k-omega"])))})
    res = tools.apply_pyfluent_api(sess, {"models.viscous.model": "k-omega"})
    assert res.get("ok") is True, res
    assert res["data"]["applied"] == ["models.viscous.model"]
    assert sess.settings.setup.models.viscous.model.get_state() == "k-omega"


def test_an_unknown_path_fails_with_the_path_in_the_message():
    sess = FakeSess({"models": Node(viscous=Node(model=Leaf("k-epsilon")))})
    res = tools.apply_pyfluent_api(sess, {"models.viscous.nope": 1})
    assert res.get("ok") is False
    text = str(res.get("message", "")) + str(res.get("next_hint", ""))
    assert "models.viscous.nope" in text, text


def test_a_value_outside_allowed_values_is_refused_with_the_path():
    sess = FakeSess({"models": Node(viscous=Node(model=Leaf("k-epsilon",
                                                           allowed=["k-epsilon"])))})
    res = tools.apply_pyfluent_api(sess, {"models.viscous.model": "k-omega"})
    assert res.get("ok") is False
    assert "models.viscous.model" in (str(res.get("message", "")) + str(res.get("next_hint", "")))


def test_the_first_failure_stops_the_loop():
    sess = FakeSess({"models": Node(viscous=Node(model=Leaf("k-epsilon",
                                                           allowed=["k-epsilon"])))})
    res = tools.apply_pyfluent_api(sess, {
        "models.viscous.model": "k-epsilon",        # fine
        "models.viscous.missing": 1,                # fails here
        "models.viscous.model2": 2,                 # must not be attempted
    })
    assert res.get("ok") is False
    assert "missing" in (str(res.get("message", "")) + str(res.get("next_hint", "")))


def test_the_trunk_wins_when_an_edit_lands_on_a_trunk_field():
    """An edit on a mapped path must be written to the trunk, not to overrides."""
    editable = ["fluid.viscosity_model", "solve.max_iterations"]
    assert R.precedence_target("models.viscous.model", editable) == "fluid.viscosity_model"
    assert R.precedence_target("models.viscous.model", ["mesh.target_size"]) == ""


def test_conflict_between_trunk_and_override_is_visible():
    draft = {"fluid": {"viscosity_model": "k-epsilon-standard"}}
    found = R.conflicts(draft, {"models.viscous.model": "k-omega"})
    assert found and found[0]["main"] == "fluid.viscosity_model"
    assert R.conflicts(draft, {"models.viscous.model": "k-epsilon-standard"}) == []


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all override-precedence checks passed ({len(fns)})")
