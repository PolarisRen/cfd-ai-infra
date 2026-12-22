#!/usr/bin/env python
"""Import/register a user case into projects/<id>/input/ + cases/catalog.yaml.

Solver-free: computes bytes/SHA-256, copies or registers inputs, updates metadata.
It never launches Fluent/Prime/StarCCM+, never writes under data/ or knowledge/.

Usage (from the repository root):
    python scripts/import_case.py <source_path> --case-id <id> [--dry-run] [--force]
    python -m cfdautopipe.case_library import <source_path> --case-id <id> ...
    python -m cfdautopipe.case_library validate
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.case_library import import_main  # noqa: E402


if __name__ == "__main__":
    sys.exit(import_main())
