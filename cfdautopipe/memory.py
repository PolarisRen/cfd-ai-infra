"""Result memory: record runs (conditions -> CL/CD) for reproduction/compare.

A tiny JSON database (no external dependency) that accumulates one entry per
run so users can reproduce cases, compare working conditions and export a
summary CSV.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List

from cfdautopipe.config import SimulationConfig

DB_PATH = Path("projects") / "results_db.json"


def _load() -> List[Dict[str, Any]]:
    try:
        data = json.loads(DB_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save(entries: List[Dict[str, Any]]) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2),
                       encoding="utf-8")


def record_run(cfg: SimulationConfig, report: Dict[str, Any],
               forces: Dict[str, Any] | None = None,
               usage: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Append one run entry; returns the stored entry.

    Quality warnings come from the neutral solver-side warning collector
    (config/artifacts + the solver's structured result), never from the
    optional report renderer.  A missing/broken report module therefore cannot
    silently erase known warnings.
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
    # Item 3: token usage is recorded only when the API returned it (never 0)
    if usage:
        entry["summary_usage"] = dict(usage)
    entries = _load()
    entries.append(entry)
    _save(entries)
    return entry


def list_runs() -> List[Dict[str, Any]]:
    return _load()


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
