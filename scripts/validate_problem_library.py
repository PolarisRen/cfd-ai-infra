#!/usr/bin/env python
"""Offline validator entry point for knowledge/problems + knowledge/recipes.

Usage (repo root):
    python scripts/validate_problem_library.py
    python scripts/validate_problem_library.py --ci
    python scripts/validate_problem_library.py --ci --json
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.problem_library import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
