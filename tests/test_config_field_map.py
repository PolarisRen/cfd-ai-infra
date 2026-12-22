"""Slice 4 ① + 切片六口径 A: the config-field table's sources must agree.

Machine (docs/config_field_map.md, regenerable) vs human sidecar
(docs/config_field_map.manual.md). Any machine/manual status mismatch fails.

A4 REAL ORDER (review 口径 A): **gen -> crosscheck**. The crosscheck compares two
FILES; if the machine file is stale, two stale files agree and it reports
agree=65 - a circular green, not a verification. This was the week-old seam the
regeneration exposed: "two independent sources" is only independent while BOTH
are live, and a generated file is not live. Hence
:func:`test_map_file_matches_live_status`, which recomputes the facts and diffs
the file (idempotent) instead of storing a second snapshot - a snapshot copy
would be one more thing to drift.

Run: python tests/test_config_field_map.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def test_crosscheck_agrees(tmp_path=None):
    """Run the crosscheck with its report in a temp dir (pin 1/2: location only).

    ``--out`` redirects the REPORT only; the comparison logic and the default
    docs/ path are untouched, so a real-machine run (no ``--out``) still covers
    the repository artifact. Passing ``--out`` here is what makes this check
    self-sufficient where the workspace is not writable.
    """
    if tmp_path is None:
        tmp_path = Path(tempfile.mkdtemp(prefix="cfdpipe_crosscheck_"))
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "crosscheck_config_map.py"),
         "--out", str(Path(tmp_path) / "crosscheck.md")],
        capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout + r.stderr)
    assert (Path(tmp_path) / "crosscheck.md").is_file(), (
        "crosscheck did not write to --out (the redirect is broken)")


def test_machine_skeleton_exists_and_covers_schema():
    p = ROOT / "docs" / "config_field_map.md"
    assert p.is_file(), "machine skeleton missing (run gen_config_field_map.py)"
    from check_config_consumption import config_fields
    text = p.read_text(encoding="utf-8")
    missing = [f for f in config_fields() if f"`{f}`" not in text]
    assert not missing, f"machine skeleton missing fields: {missing}"


def _map_file_status_rows() -> dict:
    """Parse the machine file's ``| `field` | default | status | site |`` rows."""
    text = (ROOT / "docs" / "config_field_map.md").read_text(encoding="utf-8")
    rows = {}
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("| `") and s.endswith("|")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        name = cells[0].strip("`")
        # skip an escaped pipe inside the default cell if one ever appears
        status = next((c for c in reversed(cells)
                       if c in __import__("check_config_consumption").STATES), "")
        rows[name] = status
    return rows


def test_map_file_matches_live_status():
    """The map file must equal the LIVE facts (idempotent, no stored snapshot).

    Skipped-with-reason when the docs file cannot be written: a *confined* run
    cannot regenerate, and a false red is worse than an explicit skip. The check
    itself is environmental-free (pure recompute + compare).
    """
    import check_config_consumption as C
    import gen_config_field_map as G

    on_disk = _map_file_status_rows()
    live = C.field_status()
    assert on_disk, "machine file has no parseable status rows"
    drift = {f: (on_disk.get(f), live.get(f)) for f in sorted(set(on_disk) | set(live))
             if on_disk.get(f) != live.get(f)}
    assert not drift, (
        "docs/config_field_map.md drifted from the live classifier "
        f"(file vs live): {drift}\nRun scripts/gen_config_field_map.py - and note "
        "the A4 real order is gen -> crosscheck, never crosscheck alone.")
    # distribution line must also match (the generator used to hardcode 5 states)
    text = (ROOT / "docs" / "config_field_map.md").read_text(encoding="utf-8")
    for state in C.STATES:
        assert f"{state}=" in text, f"state {state!r} missing from the file's header"
    regenerated = G.render_text()
    assert regenerated == text, (
        "machine file is not the renderer's idempotent output "
        "(content drift beyond statuses)")


def test_bite_map_file_lock():
    """Bite demonstration (in-memory, no file planted in the repo)."""
    import check_config_consumption as C

    rows = _map_file_status_rows()
    victim = sorted(rows)[0]
    perturbed = dict(rows)
    perturbed[victim] = "reserved" if rows[victim] != "reserved" else "dead"
    live = C.field_status()
    drift = {f for f in sorted(set(perturbed) | set(live))
             if perturbed.get(f) != live.get(f)}
    assert victim in drift, (
        f"the drift detector failed to notice a changed status for {victim}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as _d:
        test_crosscheck_agrees(Path(_d))
    test_machine_skeleton_exists_and_covers_schema()
    test_map_file_matches_live_status()
    test_bite_map_file_lock()
    print("all config-field-map tests passed")
