"""Result memory: record runs (conditions -> CL/CD) for reproduction/compare.

A tiny JSON database (no external dependency) that accumulates one entry per
run so users can reproduce cases, compare working conditions and export a
summary CSV.
"""
from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from cfdautopipe.config import SimulationConfig

DEFAULT_DB_PATH = Path("projects") / "results_db.json"
DB_PATH = DEFAULT_DB_PATH


def _db_path() -> Path:
    """Resolve the results DB path; dev overrides keep simulated runs isolated."""
    if Path(DB_PATH) != DEFAULT_DB_PATH:
        return Path(DB_PATH)
    explicit = os.environ.get("CFDAUTOPIPE_MEMORY_DB")
    if explicit and str(explicit).strip():
        return Path(str(explicit))
    data_root = (os.environ.get("CFDAUTOPIPE_DATA_ROOT")
                 or os.environ.get("CFDAUTOPIPE_STORAGE_ROOT"))
    if data_root and str(data_root).strip():
        root = Path(str(data_root))
        if root.name.lower() == "data":
            return root / "memory" / "results_db.json"
        return root / "data" / "memory" / "results_db.json"
    return DEFAULT_DB_PATH


def _resolve_db_path(db_path: Path | str | None = None) -> Path:
    return Path(db_path) if db_path is not None else _db_path()


def _load(db_path: Path | str | None = None) -> List[Dict[str, Any]]:
    try:
        data = json.loads(_resolve_db_path(db_path).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save(entries: List[Dict[str, Any]],
          db_path: Path | str | None = None) -> None:
    path = _resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def record_run(cfg: SimulationConfig, report: Dict[str, Any],
               forces: Dict[str, Any] | None = None,
               usage: Dict[str, Any] | None = None,
               *, db_path: Path | str | None = None) -> Dict[str, Any]:
    """Append one run entry; returns the stored entry.

    Quality warnings come from the neutral solver-side warning collector
    (config/artifacts + the solver's structured result), never from the
    optional report renderer.  A missing/broken report module therefore cannot
    silently erase known warnings.

    ``db_path`` is an optional explicit registry file (used by the run
    lifecycle wrapper and tests so an isolated run never touches the shared
    ``projects/results_db.json``).  Omitting it keeps the historical default.
    """
    f = forces or {}
    try:
        from cfdautopipe.result_warnings import summary_warnings as _warn

        warns = _warn(cfg, report if isinstance(report, dict) else None)
    except Exception:  # noqa: BLE001 - keep solver-result warnings even on fallback
        warns = []
        if isinstance(report, dict):
            for key in ("summary_warnings", "warnings", "mesh_warnings",
                        "config_warnings", "contour_failures"):
                raw = report.get(key)
                if isinstance(raw, (list, tuple)):
                    for item in raw:
                        if (isinstance(item, str) and item.strip()
                                and item.strip() not in warns):
                            warns.append(item.strip())
    entry = {
        "summary_warnings": warns,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": cfg.name,
        "case": cfg.case_file,
        "dimension": cfg.dimension,
        "time_model": cfg.fluid.time,
        "operating_pressure": cfg.fluid.operating_pressure,
        "temperature": cfg.fluid.temperature,
        "max_iterations": cfg.solve.max_iterations,
        "reference": cfg.results.reference,
        "success": bool(report.get("success")),
        "message": report.get("message", ""),
        # M3: the solve failure classification must LIVE in the history ledger,
        # not only in the free-text message (the ledger was blind to S1's codes)
        "diverged": report.get("diverged"),
        "timeout": report.get("timeout"),
        "errored": report.get("errored"),
        "CL": f.get("CL"),
        "CD": f.get("CD"),
        "net_total": f.get("net_total"),
        "files": report.get("files", []),
    }
    simulated = bool(report.get("simulated")
                     or report.get("backend") == "fake"
                     or (isinstance(report.get("provenance"), dict)
                         and report["provenance"].get("simulated") is True))
    if simulated:
        entry["simulated"] = True
        entry["backend"] = "fake"
        scenario = report.get("scenario") or report.get("fake_scenario")
        if not scenario and isinstance(report.get("provenance"), dict):
            scenario = report["provenance"].get("scenario")
        if scenario:
            entry["scenario"] = str(scenario)
    # Item 3: token usage is recorded only when the API returned it (never 0)
    if usage:
        entry["summary_usage"] = dict(usage)
    entries = _load(db_path)
    entries.append(entry)
    _save(entries, db_path)
    return entry


def list_runs(*, include_simulated: bool = True,
              simulated_only: bool = False) -> List[Dict[str, Any]]:
    """List stored runs; simulated entries stay tagged and can be filtered."""
    entries = _load()
    if simulated_only:
        entries = [e for e in entries if e.get("simulated") is True]
    elif not include_simulated:
        entries = [e for e in entries if e.get("simulated") is not True]
    return entries


def export_csv(path: str) -> str:
    entries = _load()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        cols = ["time", "name", "time_model", "operating_pressure", "temperature",
                "max_iterations", "success", "CL", "CD", "net_total"]
        writer.writerow(cols)
        for e in entries:
            writer.writerow([e.get(c, "") for c in cols])
    return str(out)
