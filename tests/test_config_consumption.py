"""Dead-configuration lock (see scripts/check_config_consumption.py).

Fails when a config.py field has no consuming reference and is not whitelisted
with a reason, when a whitelist entry has gone stale (field is now consumed),
or when an example YAML uses a boundary key the shared mapping cannot apply.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from check_config_consumption import (  # noqa: E402
    NON_CONSUMED, boundary_key_violations, config_fields, dead_fields,
    stale_whitelist,
)


def test_no_unwhitelisted_dead_fields():
    unlisted = [p for p in dead_fields() if p not in NON_CONSUMED]
    assert not unlisted, (
        "dead config fields with no whitelist reason: " + ", ".join(unlisted))


def test_no_stale_whitelist_entries():
    stale = stale_whitelist()
    assert not stale, (
        "whitelist entries that are now consumed (remove them): "
        + ", ".join(stale))


def test_example_boundary_keys_are_applicable():
    bad = boundary_key_violations()
    assert not bad, "unknown boundary keys in examples: " + ", ".join(
        f"{v['file']}:{v['zone']}.{v['key']}" for v in bad)


def test_inventory_is_nonempty():
    assert len(config_fields()) >= 50


def test_report_fields_are_applied_by_outer_report_hook():
    """report.auto/format moved from solve core to report_hook (outer layer)."""
    import check_config_consumption as C

    assert C.field_status()["report.auto"] == "applied", C.field_mapping()["report.auto"]
    assert C.field_status()["report.format"] == "applied", C.field_mapping()["report.format"]
    hook = "cfdautopipe/report_hook.py"
    assert hook in C.SECONDARY_CONSUMER_MODULES
    assert C.SECONDARY_CONSUMER_MODULES[hook]
    assert hook not in C.CONSUMER_MODULES
    for field in ("report.auto", "report.format"):
        sites = C.field_mapping()[field]
        applied = [s for s in sites if s.get("apply")]
        assert applied, (field, sites)
        assert all(s["file"] == "report_hook.py" for s in applied), (field, applied)
        assert all(s.get("func") == "attach_optional_report" for s in applied), (field, applied)
        assert not any(s["file"] == "solve.py" and s.get("apply") for s in sites), (
            field, [s for s in sites if s["file"] == "solve.py"])
    # report.format is consumed via a literal getattr on a section alias; the
    # scoped secondary-consumer rule must classify it by flow, not as dynamic-only.
    assert any(s.get("via") == "getattr" and s.get("apply")
               for s in C.field_mapping()["report.format"])
    assert "report.format" not in C.NON_CONSUMED
    assert C.stale_whitelist() == [] and C.applied_note_violations() == []
    assert C.gate_lock() == []


def test_secondary_alias_rule_is_scoped_and_verifies_sites():
    """The rule resolves section aliases, but has no hardcoded field grant."""
    import ast
    import check_config_consumption as C

    cfg_paths = set(config_fields())
    tree = ast.parse(
        'rc = getattr(cfg, "report", None)\n'
        'enabled = bool(rc.auto)\n'
        'alias = rc\n'
        'raw = getattr(alias, "format", "docx")\n'
    )
    env = C._secondary_alias_env(tree, cfg_paths)
    assert env["rc"] == ["report"], env
    assert env["alias"] == ["report"], env
    # Unrelated or unresolvable names are not mapped to config sections.
    other = ast.parse('x = getattr(obj, "whatever", None)\ny = unknown.auto\n')
    assert C._secondary_alias_env(other, cfg_paths) == {}
    # A report_hook that only reads a field without applying it would not be green:
    # the flow classifier still decides applied vs reference-only from the site.
    for field in ("report.auto", "report.format"):
        kinds = [(s["kind"], s["apply"]) for s in C.field_mapping()[field]]
        assert kinds and all(apply for _kind, apply in kinds), (field, kinds)


if __name__ == "__main__":
    test_inventory_is_nonempty()
    test_no_unwhitelisted_dead_fields()
    test_no_stale_whitelist_entries()
    test_example_boundary_keys_are_applicable()
    test_report_fields_are_applied_by_outer_report_hook()
    test_secondary_alias_rule_is_scoped_and_verifies_sites()
    print("all tests passed")
