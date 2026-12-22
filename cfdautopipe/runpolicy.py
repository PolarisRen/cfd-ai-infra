"""Run-start policy decisions (a consuming module for the dead-config lock).

Kept out of ``config.py`` (which the lock excludes as metadata) so that fields
such as ``solve.initialize`` have an explicit consumer.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def case_has_data(cfg: Any) -> bool:
    """True when a solved ``.dat`` accompanies the case (data exists).

    A freshly meshed case has no data, so the first iteration would otherwise
    start from a garbage field; a case+data (e.g. a delivered NACA case) must
    not be re-initialized.
    """
    # A5: an explicitly configured restart data file also means data exists.
    rf = getattr(getattr(cfg, "solve", None), "restart_file", None)
    if rf:
        try:
            if Path(rf).is_file():
                return True
        except Exception:  # noqa: BLE001
            pass
    out = Path(cfg.output_dir)
    cands = list(out.glob(f"{cfg.name}.dat*"))
    if getattr(cfg, "case_file", None):
        p = Path(cfg.case_file)
        stem = p.name.split(".cas")[0]
        cands += list(p.parent.glob(f"{stem}.dat*"))
    return any(c.is_file() for c in cands)


def initialize_method(cfg: Any) -> str:
    """``hybrid`` / ``standard`` for the configured initialize mode."""
    mode = str(getattr(cfg.solve, "initialize", "auto") or "auto").lower()
    return mode if mode in ("hybrid", "standard") else "hybrid"


def should_initialize(cfg: Any) -> bool:
    """Whether the run should initialize before iterating."""
    mode = str(getattr(cfg.solve, "initialize", "auto") or "auto").lower()
    if mode == "none":
        return False
    if mode in ("hybrid", "standard"):
        return True
    return not case_has_data(cfg)
