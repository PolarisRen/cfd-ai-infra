"""Read-only STAR-CCM+ 2306 probe wrapper for CLI users.

Examples::

    python scripts/starccm_probe.py
    python scripts/starccm_probe.py --json --mode detect
    python scripts/starccm_probe.py --json --mode dry-run --yaml examples/pipe_flow.yaml
    python scripts/starccm_probe.py --json --mode fake

This only reports offline status; it never launches STAR-CCM+ or writes files.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(["starccm-probe", *sys.argv[1:]]))
