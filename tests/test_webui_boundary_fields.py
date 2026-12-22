"""Boundary linkage: only the parameters the selected type reads, and stale keys are removed.

Two failure modes this prevents, both silent:
  * a zone switched from velocity-inlet to wall keeps ``magnitude`` - the YAML then claims an inlet
    velocity the solver never reads ("设了但没用");
  * the UI offers a type the pipeline cannot apply (``boundary.SUPPORTED`` has five), so the setting is
    accepted and then skipped at run time.

The review rules are LOCAL (no LLM, no API key): only mechanically fixable problems get a "帮我修正" fix.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_boundary_fields.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import boundary as B
from webui import params as P


def test_the_five_supported_types_have_specs_and_match_boundary_supported():
    assert set(P.BOUNDARY_FIELDS) == set(B.SUPPORTED), (
        set(P.BOUNDARY_FIELDS), set(B.SUPPORTED))


def test_far_field_offers_mach_and_aoa_style_inputs():
    keys = [f["key"] for f in P.boundary_fields("pressure-far-field")]
    assert "mach" in keys and "gauge_pressure" in keys, keys
    assert "direction" in keys and "temperature" in keys, keys


def test_velocity_inlet_offers_magnitude_and_not_mach():
    keys = [f["key"] for f in P.boundary_fields("velocity-inlet")]
    assert "magnitude" in keys and "direction" in keys, keys
    assert "mach" not in keys, keys


def test_pressure_outlet_offers_backflow_controls():
    keys = [f["key"] for f in P.boundary_fields("pressure-outlet")]
    for expected in ("initial_gauge_pressure", "gauge_pressure", "prevent_reverse_flow",
                     "backflow_total_temperature"):
        assert expected in keys, expected


def test_wall_and_symmetry_are_minimal():
    assert [f["key"] for f in P.boundary_fields("wall")] == ["temperature", "heat_flux"]
    assert P.boundary_fields("symmetry") == []
    assert P.boundary_fields("made-up-type") == []


def test_every_spec_key_is_one_boundary_py_reads():
    """A widget for a key boundary.py never reads would be a decorative control."""
    import inspect
    import re

    src = inspect.getsource(B)
    read_keys = set(re.findall(r'spec\.get\("([a-z_]+)"', src))
    for btype, fields in P.BOUNDARY_FIELDS.items():
        for key, *_ in fields:
            assert key in read_keys, (btype, key, "boundary.py 不读这个键")


def test_switching_type_removes_keys_the_new_type_does_not_read():
    draft = {"boundary": {"boundaries": {
        "inlet": {"type": "velocity-inlet", "magnitude": 5.0, "direction": "1 0 0",
                  "temperature": 300.0}}}}
    out, removed = P.cleanup_boundary_params(draft, "inlet", "wall")
    assert set(removed) == {"magnitude", "direction"}, removed
    spec = out["boundary"]["boundaries"]["inlet"]
    assert spec["type"] == "wall" and "magnitude" not in spec, spec
    assert spec["temperature"] == 300.0, "wall 也读温度，必须保留"
    assert draft["boundary"]["boundaries"]["inlet"]["magnitude"] == 5.0, "输入不能被修改"


def test_switching_to_symmetry_removes_every_parameter():
    draft = {"boundary": {"boundaries": {"x": {"type": "wall", "temperature": 3.0}}}}
    out, removed = P.cleanup_boundary_params(draft, "x", "symmetry")
    assert removed == ["temperature"], removed
    assert out["boundary"]["boundaries"]["x"] == {"type": "symmetry"}


def test_review_flags_a_force_zone_that_does_not_exist_and_suggests_a_fix():
    draft = {"results": {"forces": ["airfoil_upper"]},
             "boundary": {"boundaries": {"origin-airfoil_upper": {"type": "wall"}}}}
    issues = P.agent_review(draft, ["origin-airfoil_upper"])
    assert issues and issues[0]["code"] == "results.forces_unknown_zone", issues
    assert issues[0]["fix"]["new"] == "origin-airfoil_upper", issues


def test_review_flags_an_unsupported_boundary_type():
    draft = {"boundary": {"boundaries": {"z": {"type": "pressure-inlet"}}}}
    issues = P.agent_review(draft, ["z"])
    assert any(i["code"] == "boundary.type_unsupported" for i in issues), issues


def test_review_is_silent_for_a_consistent_config():
    draft = {"results": {"forces": ["origin-wall"]},
             "boundary": {"boundaries": {"origin-wall": {"type": "wall"}}}}
    assert P.agent_review(draft, ["origin-wall"]) == []


def test_apply_fix_renames_references_and_reports():
    draft = {"results": {"forces": ["airfoil_upper"]}}
    out, msg = P.apply_review_fix(draft, {"kind": "rename_refs", "old": "airfoil_upper",
                                          "new": "origin-airfoil_upper"})
    assert out["results"]["forces"] == ["origin-airfoil_upper"]
    assert "origin-airfoil_upper" in msg


def test_apply_fix_switches_type_and_reports_the_removed_keys():
    draft = {"boundary": {"boundaries": {"z": {"type": "velocity-inlet", "magnitude": 3}}}}
    out, msg = P.apply_review_fix(draft, {"kind": "boundary_type", "zone": "z", "value": "wall"})
    assert out["boundary"]["boundaries"]["z"]["type"] == "wall"
    assert "magnitude" in msg, msg


def test_apply_fix_with_an_unusable_payload_changes_nothing():
    draft = {"results": {"forces": ["a"]}}
    out, msg = P.apply_review_fix(draft, {"kind": "nonsense"})
    assert out == draft and "无法修正" in msg


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all boundary-linkage checks passed ({len(fns)})")
