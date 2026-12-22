#!/usr/bin/env python
"""Inspect/normalize uploaded case files, reports, papers and data (read-only source).

Default is dry-run: nothing is written.  Add ``--write`` to create
``<out>/files/<kind>/<canonical_name>`` and ``<out>/manifest.json``.  Originals
are never modified; no Office/browser/solver is started and no macro/link is run.

Usage (from the repository root):
    python scripts/normalize_documents.py <source_path> [--out DIR] [--write] [--json]
    python -m cfdautopipe.case_documents normalize <source_path> [--write]
    python -m cfdautopipe.case_documents validate <manifest.json>
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.case_documents import normalize_main  # noqa: E402


if __name__ == "__main__":
    sys.exit(normalize_main())
