"""Reflection: snapshot safety, override validation, and "the main field wins".

Everything here runs on FAKE nodes - no Fluent, no licence. The three things that can silently produce a
wrong run are covered: a value that cannot be serialised, an override the session would reject, and an
override that contradicts the YAML main field.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_fluent_reflect.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui import fluent_reflect as R


# --- fake Fluent settings nodes -------------------------------------------------------------

class Leaf:
    def __init__(self, value, allowed=None, default=None):
        self._v = value
        self._allowed = allowed
        self._default = default

    def get_state(self):
        return self._v

    def allowed_values(self):
        if self._allowed is None:
            raise AttributeError("no allowed_values")
        return list(self._allowed)

    def default_value(self):
        return self._default


class Qty:
    """Stand-in for ansys.units.Quantity."""

    def __init__(self, value, unit="m"):
        self.value = value
        self.unit = unit


class FakeNode:
    def __init__(self, children=None):
        self._children = dict(children or {})

    def get_active_child_names(self):
        return list(self._children)

    def __getattr__(self, name):
        if name in self._children:
            return self._children[name]
        raise AttributeError(name)


class FakeSetup:
    def __init__(self, children=None):
        self._children = dict(children or {})

    def __getattr__(self, name):
        if name in self._children:
            return self._children[name]
        raise AttributeError(name)


class FakeSess:
    def __init__(self, setup):
        self.settings = type("S", (), {"setup": setup})()


# --- json safety ----------------------------------------------------------------------------

def test_json_safe_passes_primitives_and_containers():
    assert R._json_safe(1) == (1, True)
    assert R._json_safe("a") == ("a", True)
    assert R._json_safe(None) == (None, True)
    assert R._json_safe([1, "a"]) == ([1, "a"], True)
    assert R._json_safe({"k": True}) == ({"k": True}, True)


def test_json_safe_turns_a_quantity_into_a_tagged_primitive():
    safe, ok = R._json_safe(Qty(5.0, "m"))
    assert ok and safe == {"__quantity__": 5.0, "unit": "m"}, safe
    # and it must survive an actual dump (this is why the helper exists)
    json.dumps(safe)


def test_json_safe_unknown_objects_become_strings_not_failures():
    class Weird:
        def __str__(self):
            return "weird"

        def __repr__(self):
            return "weird"

    safe, ok = R._json_safe(Weird())
    assert ok and isinstance(safe, str), (safe, ok)


# --- snapshot -------------------------------------------------------------------------------

def test_snapshot_walks_named_children_and_reports_kinds():
    setup = FakeSetup({
        "models": FakeNode({
            "viscous": FakeNode({"model": Leaf("k-epsilon",
                                               allowed=["k-epsilon", "k-omega"])}),
        }),
        "reference_values": FakeNode({"area": Leaf(1.0)}),
    })
    snap = R.snapshot(FakeSess(setup), subtrees=("models", "reference_values"))
    assert snap["models.viscous.model"]["kind"] == "enum", snap
    assert snap["models.viscous.model"]["allowed"] == ["k-epsilon", "k-omega"]
    assert snap["reference_values.area"]["kind"] == "number"


def test_snapshot_respects_the_node_budget():
    many = FakeNode({f"n{i}": Leaf(i) for i in range(50)})
    snap = R.snapshot(FakeSess(FakeSetup({"models": many})), subtrees=("models",),
                      max_nodes=10)
    assert len(snap) <= 10, len(snap)


def test_snapshot_records_an_error_for_one_bad_branch_without_dying():
    class Boom:
        def get_active_child_names(self):
            raise RuntimeError("inactive")

        def __getattr__(self, name):
            raise RuntimeError("inactive")

    setup = FakeSetup({"models": Boom(), "reference_values": FakeNode({"area": Leaf(2.0)})})
    snap = R.snapshot(FakeSess(setup), subtrees=("models", "reference_values"))
    assert "reference_values.area" in snap, "其它分支必须仍然被采集"
    assert any(v.get("kind") == "error" for v in snap.values()), snap


def test_snapshot_without_a_session_shape_is_reported_not_raised():
    class Nope:
        @property
        def settings(self):
            raise RuntimeError("no session")

    snap = R.snapshot(Nope())
    assert "__error__" in snap, snap


# --- cache ----------------------------------------------------------------------------------

def test_cache_round_trip_and_key_changes_with_mtime():
    with tempfile.TemporaryDirectory() as td:
        case = Path(td) / "a.cas.h5"
        case.write_text("x", encoding="utf-8")
        k1 = R.cache_key(case, "3d")
        assert R.load_snapshot(td, k1) == {}
        R.save_snapshot({"models.viscous.model": {"kind": "enum"}}, td, k1)
        assert R.load_snapshot(td, k1)["models.viscous.model"]["kind"] == "enum"
        import os

        os.utime(case, (1000, 1000))          # 显式改 mtime：sleep 不可靠，键是按整秒取的
        assert R.cache_key(case, "3d") != k1, "case 变了，缓存键必须变"


# --- overrides ------------------------------------------------------------------------------

def test_validate_overrides_accepts_a_known_path_and_value():
    snap = {"models.viscous.model": {"kind": "enum", "allowed": ["k-epsilon", "k-omega"]}}
    assert R.validate_overrides({"models.viscous.model": "k-omega"}, snap) == []


def test_validate_overrides_rejects_unknown_path_and_bad_value_and_type():
    snap = {"models.viscous.model": {"kind": "enum", "allowed": ["k-epsilon"]},
            "reference_values.area": {"kind": "number", "allowed": []}}
    bad = R.validate_overrides({"nope.path": 1}, snap)
    assert bad and "路径" in bad[0]["reason"], bad
    bad2 = R.validate_overrides({"models.viscous.model": "k-omega"}, snap)
    assert bad2 and "允许值" in bad2[0]["reason"], bad2
    bad3 = R.validate_overrides({"reference_values.area": "abc"}, snap)
    assert bad3 and "类型" in bad3[0]["reason"], bad3


def test_main_field_wins_over_an_override():
    assert R.precedence_target("models.viscous.model",
                               ["fluid.viscosity_model"]) == "fluid.viscosity_model"
    assert R.precedence_target("models.viscous.model", ["mesh.target_size"]) == ""
    assert R.precedence_target("some.other.path", ["fluid.viscosity_model"]) == ""


def test_conflicts_detect_two_books():
    draft = {"fluid": {"viscosity_model": "k-epsilon-standard"}}
    found = R.conflicts(draft, {"models.viscous.model": "k-omega"})
    assert len(found) == 1, found
    assert found[0]["main"] == "fluid.viscosity_model"
    assert R.conflicts(draft, {"models.viscous.model": "k-epsilon-standard"}) == []
    assert R.conflicts(draft, {"unmapped.path": 1}) == []


def test_canonical_value_maps_fluent_spelling_to_the_repository():
    assert R.canonical_value("models.viscous.model", "k-omega") == "k-omega-standard"
    assert R.canonical_value("models.viscous.model", "k-omega-standard") == "k-omega-standard"
    assert R.canonical_value("models.viscous.model", 3) == 3
    assert R.canonical_value("general.solver.time", "steady") == "steady"


# --- search ---------------------------------------------------------------------------------

def test_filter_paths_is_case_insensitive_and_bounded():
    paths = ["models.viscous.model", "models.radiation.model", "boundary_conditions.inlet"]
    assert R.filter_paths(paths, "VISC") == ["models.viscous.model"]
    assert R.filter_paths(paths, "") == paths
    assert len(R.filter_paths([f"p{i}" for i in range(100)], "p", limit=5)) == 5


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all reflection checks passed ({len(fns)})")
