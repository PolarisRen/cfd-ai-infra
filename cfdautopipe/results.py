"""Post-solve result extraction and reporting.

Extracts requested field data and writes a human-readable run summary.
Field extraction uses PyFluent when available; otherwise it produces the
report skeleton and marks field data as "not extracted" so the pipeline
still yields an artifact.
"""
from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from cfdautopipe.config import SimulationConfig

logger = logging.getLogger("cfdautopipe.results")


@dataclass
class RunReport:
    """Aggregated outcome of a full pipeline run."""

    name: str
    success: bool
    stages: Dict[str, str] = field(default_factory=dict)
    extracted_fields: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    message: str = ""


class ResultsExtractor:
    """Collect results from solve output."""

    def __init__(self, cfg: SimulationConfig) -> None:
        self.cfg = cfg
        self.out = Path(cfg.output_dir)

    def extract(self, solve_result: Optional[Dict[str, Any]] = None) -> RunReport:
        self.out.mkdir(parents=True, exist_ok=True)
        report = RunReport(name=self.cfg.name, success=bool(solve_result or {}))
        if solve_result:
            report.success = bool(solve_result.get("success", False))
            report.stages["solve"] = solve_result.get("message", "")
            if solve_result.get("residuals"):
                self._dump_residuals(solve_result["residuals"])
        fields = self._extract_fields()
        report.extracted_fields = fields
        for fmt in self.cfg.results.export_formats:
            path = self._write_export(fmt)
            if path:
                report.files.append(str(path))
        self._write_summary(report)
        report.message = "results processed"
        return report

    def _extract_fields(self) -> List[str]:
        extracted: List[str] = []
        dat = self.out / f"{self.cfg.name}.dat"
        if not dat.is_file():
            return extracted
        from cfdautopipe import solver_backend as _sb

        if _sb.is_fake_selected(self.cfg):
            logger.info("simulated backend: skipping in-memory field extraction "
                        "(no real Fluent field data; marked simulated)")
            return extracted
        if not _sb.real_backend_available():
            logger.info("pyfluent not available; skipping in-memory field extraction")
            return extracted

        from cfdautopipe.pyfluent_compat import launch_fluent as _compat

        try:
            fluent = _sb.launch_session(self.cfg, launch_fn=_compat, mode="solver",
                                        dimension=3, precision="double")
            try:
                fluent.case_file.read(str(dat))
                for f in self.cfg.results.fields:
                    try:
                        data = self._query_field(fluent, f)
                        self._dump_field(f, data)
                        extracted.append(f)
                    except Exception as exc:  # noqa: BLE001 - per-field is optional
                        logger.warning("field '%s' extraction failed: %s", f, exc)
            finally:
                try:
                    from cfdautopipe import procguard

                    procguard.GUARD.close(fluent)
                except Exception:  # noqa: BLE001
                    try:
                        fluent.exit()
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("field extraction session failed: %s", exc)
        return extracted

    def _query_field(self, fluent: Any, name: str) -> Any:
        mapping = {
            "velocity": ("velocity",),
            "pressure": ("pressure",),
            "temperature": ("temperature",),
        }
        key = mapping.get(name)
        if not key:
            raise ValueError(f"unknown field: {name}")
        return fluent.results.field_data.keyed_mesh_variables[key[0]]

    def _dump_field(self, name: str, data: Any) -> None:
        path = self.out / f"{self.cfg.name}_{name}.json"
        try:
            payload = json.loads(data) if isinstance(data, str) else data
        except (TypeError, ValueError):
            payload = {"raw": str(data)}
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        logger.info("wrote field: %s", path)

    def _dump_residuals(self, residuals: Dict[str, Any]) -> None:
        path = self.out / f"{self.cfg.name}_residuals.json"
        path.write_text(json.dumps(residuals, indent=2), encoding="utf-8")

    def _write_export(self, fmt: str) -> Optional[str]:
        dat = self.out / f"{self.cfg.name}.dat"
        if not dat.is_file():
            return None
        if fmt == "csv":
            csv_path = self.out / f"{self.cfg.name}_summary.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["quantity", "value"])
                w.writerow(["file", dat.name])
            return str(csv_path)
        if fmt == "png":
            # PNG export requires a GUI/graphics backend; note it for later.
            return None
        return None

    def _write_summary(self, report: RunReport) -> None:
        summary = self.out / f"{self.cfg.name}_summary.txt"
        lines = [
            f"CFDAutoPipe run: {report.name}",
            f"success: {report.success}",
            f"message: {report.message}",
            "",
            "stages:",
        ]
        for stage, detail in report.stages.items():
            lines.append(f"  - {stage}: {detail}")
        lines += ["", "extracted fields: " + (", ".join(report.extracted_fields) or "-")]
        lines += ["", "files:"]
        lines += [f"  - {f}" for f in report.files]
        summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        logger.info("summary written: %s", summary)
