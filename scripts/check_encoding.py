"""Fail if any source/doc file is not valid UTF-8.

Guards against a real hazard seen in this repo: PowerShell 5.1's ``Set-Content``
defaults to ANSI, so editing a UTF-8 source with it silently rewrites the file
as GBK - no error at write time, only mojibake / ``UnicodeDecodeError`` at run
time. Run before every commit:

    python scripts/check_encoding.py

Exit codes: 0 = all UTF-8, 1 = at least one file is not.

SCOPE - what "OK" does and does not mean
    "UTF-8 OK" means every scanned file DECODES as UTF-8. It does NOT mean the
    file is BOM-free: a UTF-8 BOM (``EF BB BF``) decodes to a leading U+FEFF and
    passes here. That distinction is not academic - ``tests/test_slice2.py``
    carries a BOM and this checker reports OK for it (measured 2026-10-17), so
    citing this OK to prove "no BOM" is a citation beyond this instrument's
    range. Python executes BOM-prefixed sources, so the BOM is not a defect by
    itself; the point is only that this readout does not answer that question.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("cfdautopipe", "scripts", "tests", "docs")
EXTS = (".py", ".md")


def main() -> int:
    bad: list[tuple[Path, str]] = []
    checked = 0
    for name in SCAN_DIRS:
        base = ROOT / name
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in EXTS:
                continue
            checked += 1
            try:
                path.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                bad.append((path.relative_to(ROOT), str(exc)))
    if bad:
        print(f"non-UTF-8 files ({len(bad)}):")
        for path, exc in bad:
            print(f"  {path}: {exc}")
        return 1
    print(f"UTF-8 OK ({checked} files checked; BOM presence NOT checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
