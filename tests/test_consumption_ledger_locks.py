"""Locks for the consumption ledger's sixth state and registries.

Covers the review slice that split "not consumed" from "no longer exists" and
made 预留 (reserved) a real state instead of a hand list:

  * the DERIVED reserved set equals the frozen expectation (both ways, by key
    NAME - a count can agree while membership differs, and a count-only claim
    is a hypothesis, not evidence);
  * the ``dead`` list and the ``dead`` count come from ONE predicate (they used
    to disagree: the report listed reference-only fields while counting only
    dead ones);
  * a whitelist key that is no longer in the schema must live in REMOVED_KEYS
    (this is the check that was missing when 9 deleted fields kept masquerading
    as unconsumed ones);
  * REMOVED_KEYS entries carry a reason and do not overlap NON_CONSUMED.

Bite demonstration (ledgered discipline: every lock must be shown to bite) is
performed in-process below, using a temporary copy of the registry - never a
file planted in the repository root.

Run: python tests/test_consumption_ledger_locks.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import check_config_consumption as C   # noqa: E402


def test_reserved_derivation_equals_expectation():
    """Derived reserved set == frozen expectation, by name (not by count)."""
    derived = set(C.reserved_fields())
    diff = derived ^ C.RESERVED_EXPECTED
    assert not diff, (
        "reserved set drift (symmetric difference by key name): "
        f"{sorted(diff)}; derived={sorted(derived)} "
        f"expected={sorted(C.RESERVED_EXPECTED)}")
    # Frozen number: it exists so a change in EITHER direction goes red. pen 6a
    # moved 8 -> 9 by adding `solve.urf` as a reserved interface; pen 5+6b moved it
    # back 9 -> 8 by landing the apply site, which made that field APPLIED; L4a moves
    # 8 -> 10 by entering `physics.mach` / `physics.aoa_deg` as reserved (tier `now`,
    # behaviour undeclared). The set is asserted by name directly above; this line is
    # only the count freeze.
    assert len(derived) == 10, f"reserved count is {len(derived)}, expected 10"


def test_reserved_requires_both_reason_and_zero_sites():
    """reference-only is NOT reserved, even though it is not applied."""
    st = C.field_status()
    for key in C.reserved_fields():
        assert C.RESERVED_MARKER in str(C.NON_CONSUMED.get(key, "")), (
            f"{key} is reserved without a 预留 reason")
        assert st[key] == "reserved", f"{key} status is {st[key]}"
    # the deliberate exclusion: it has a no-op reason, NOT a 预留 reason
    assert st.get("mesh.refinement") == "reference-only", (
        "mesh.refinement must stay reference-only, not become reserved")


def test_dead_list_and_count_share_one_predicate():
    """dead list == fields whose status is dead (no second path)."""
    st = C.field_status()
    listed = C.dead_fields()
    counted = sorted(p for p, s in st.items() if s == "dead")
    assert listed == counted, (
        f"dead list and dead count disagree: list={listed} count={counted}")
    # and reference-only is reported separately, not folded in
    assert not set(C.reference_only_fields()) & set(listed), (
        "reference-only leaked into the dead list again")


def test_six_states_partition_all_fields():
    """The states partition the schema: no field is unclassified or double."""
    st = C.field_status()
    states = ("applied", "gate", "reference-only", "dead", "reserved", "unknown")
    for s in states:
        assert s in states
    unknown_states = {v for v in st.values()} - set(states)
    assert not unknown_states, f"unexpected state(s): {unknown_states}"
    assert sum(1 for v in st.values() if v in states) == len(st)


def test_removed_keys_hygiene():
    """Removals: real (not in schema), reasoned, and not double-registered."""
    bad = C.removed_key_violations()
    assert not bad, bad
    schema = set(C.config_fields())
    for key, reason in C.REMOVED_KEYS.items():
        assert key not in schema, f"{key} is still in the schema"
        assert reason, f"{key} has no deletion record"
        assert key not in C.NON_CONSUMED, f"{key} is double-registered"


def test_stale_whitelist_catches_both_modes():
    """A whitelist key that is applied OR gone from the schema goes red.

    Applied entries registered in APPLIED_NOTES are the deliberate exception
    (their note has no other home); they are re-checked from the other side by
    applied_note_violations().
    """
    st = C.field_status()
    schema = set(C.config_fields())
    stale = set(C.stale_whitelist())
    expected = {p for p in C.NON_CONSUMED
                if st.get(p) == "applied" and p not in C.APPLIED_NOTES}
    expected |= {p for p in C.NON_CONSUMED
                 if p not in schema and p not in C.APPLIED_NOTES}
    expected |= {p for p in C.APPLIED_NOTES if p not in C.NON_CONSUMED}
    assert stale == expected, (stale, expected)
    assert not stale, f"whitelist has stale entries: {sorted(stale)}"
    # the exception registry is itself locked from the other side
    assert C.applied_note_violations() == [], C.applied_note_violations()


def test_bite_demonstration(tmp_copy=None):
    """Show the reserved lock BITES: perturb the expectation -> symmetric diff.

    In-process (no file planted in the repo); this is the ledgered bite
    discipline for this lock file.
    """
    original = C.RESERVED_EXPECTED
    try:
        C.RESERVED_EXPECTED = set(original) - {"geometry.parametric"}
        diff = C.reserved_lock()
        assert diff == ["geometry.parametric"], (
            f"the lock failed to bite on a removed expectation: {diff}")
        C.RESERVED_EXPECTED = set(original) | {"fluid.does_not_exist"}
        diff2 = C.reserved_lock()
        assert diff2 == ["fluid.does_not_exist"], (
            f"the lock failed to bite on an invented expectation: {diff2}")
    finally:
        C.RESERVED_EXPECTED = original
    assert C.reserved_lock() == [], "lock did not return to green after restore"


#: The six categories, taken FROM THE GENERATOR - never restated here. A hardcoded
#: copy would be a second hand-kept list of one fact, which is the SECTIONS /
#: _SECTION_CLASS defect reproduced in the ASSERTION layer: the data layer had one
#: (config fields), the normalisation layer had one (STATES shadowed inside main()),
#: and this is the third landing point. The generator's constant is the single source.
CATEGORIES = list(C.STATES)


def parity_violations(summary: dict, total: int) -> list:
    """Structural criterion, not a line count: every category present, and the sum
    of the categories EQUALS the total.

    Why this shape: a report can show six categories and still be incomplete, and it
    can sum to the total while a category is missing (the omitted one just does not
    appear). Requiring BOTH catches each direction on its own.
    """
    out = []
    for c in CATEGORIES:
        if c not in summary:
            out.append(f"category {c!r} is MISSING from the report (a category that is "
                       "absent reads as 'zero' and hides an increment)")
    missing = [c for c in CATEGORIES if c not in summary]
    if not missing:
        s = sum(summary[c] for c in CATEGORIES)
        if s != total:
            out.append(f"categories sum to {s} but total is {total} - "
                       f"{total - s} field(s) are in no category")
    return out


def test_report_categories_are_complete_and_sum_to_total():
    """THE ACCEPTANCE CRITERION: every position accounted for, item by item.

    "The ledger is green" says the locks did not fire. It does NOT say the account is
    complete - that was the exact gap through which dead=4 entered unnoticed, because
    the acceptance line printed a PARTIAL classification and the gap equalled precisely
    the omitted positions.
    """
    st = C.field_status()
    summary = {c: sum(1 for v in st.values() if v == c) for c in CATEGORIES}
    v = parity_violations(summary, len(st))
    assert v == [], v


def test_bite_a_dropped_category_is_caught():
    """The bite BUILDS ITS OWN CASE from CATEGORIES - it never borrows today's data.

    Dropping one category and showing the assertion fires proves the lock can fail.
    A lock that cannot fail is indistinguishable from no lock, and a bite that reads
    the live registry would decay the moment the registry legitimately changes.
    """
    st = C.field_status()
    full = {c: sum(1 for v in st.values() if v == c) for c in CATEGORIES}
    assert parity_violations(full, len(st)) == [], "the report must start complete"

    dropped = CATEGORIES[0]
    partial = {k: v for k, v in full.items() if k != dropped}
    v = parity_violations(partial, len(st))
    assert v, f"dropping category {dropped!r} was NOT detected"
    assert any(dropped in item for item in v), v


def test_bite_sum_mismatch_is_caught():
    """The other direction: all six present but the arithmetic does not close."""
    st = C.field_status()
    summary = {c: sum(1 for v in st.values() if v == c) for c in CATEGORIES}
    summary[CATEGORIES[0]] += 1          # invent a field that does not exist
    v = parity_violations(summary, len(st))
    assert v, "a sum/total mismatch was NOT detected"
    assert any("sum to" in item for item in v), v


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all consumption-ledger locks passed ({len(fns)})")
