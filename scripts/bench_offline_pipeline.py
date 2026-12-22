#!/usr/bin/env python
"""Repeatable offline benchmark: transcript parsing, snapshot write, report render.

Uses deterministic synthetic residuals and the fake backend's snapshot contract
only; no solver, network or wall-clock values leak into result data.  Writes
output/bench_offline.json (gitignored).

Run: python scripts/bench_offline_pipeline.py [--iterations 2000]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _synthetic_transcript(iterations: int) -> list[str]:
    equations = ["continuity", "x-velocity", "y-velocity", "z-velocity"]
    lines = ["iter  " + "  ".join(equations)]
    for i in range(1, iterations + 1):
        decay = 10.0 ** (-min(8.0, 1.0 + i * 0.005))
        lines.append(
            f"{i:5d}  " + "  ".join(f"{decay * (1 + eq * 0.1):.6e}"
                                    for eq in range(len(equations))))
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=2000)
    parser.add_argument("--out", default=str(ROOT / "output" / "bench_offline.json"))
    args = parser.parse_args(argv)
    n = max(10, int(args.iterations))
    from cfdautopipe import tools
    from cfdautopipe.config import SimulationConfig
    from cfdautopipe.report import build_report
    from cfdautopipe.run_snapshot import build_result_snapshot, write_result_snapshot

    lines = _synthetic_transcript(n)
    t0 = time.perf_counter()
    series = tools._parse_residuals(lines)
    parse_s = time.perf_counter() - t0
    assert series and len(series["continuity"]) == n

    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "bench", "output_dir": td,
            "boundary": {"boundaries": {"wall": {"type": "wall"}}},
            "solve": {"max_iterations": n, "convergence": {"residuals": 1e-4}},
            "results": {"forces": ["wall"],
                        "reference": {"velocity": 10.0, "density": 1.225,
                                      "area": 1.0, "length": 1.0}},
        })
        result = {"success": True, "message": "bench", "name": "bench",
                  "simulated": True, "scenario": "steady_converge",
                  "residual_source": "transcript", "converged": True,
                  "forces_complete": True, "CL": 0.35, "CD": 0.04,
                  "files": []}
        t0 = time.perf_counter()
        snap = build_result_snapshot(
            cfg, result=result, run_id="bench",
            residual_series={k: v[:200] for k, v in series.items()},
            forces={"forces_complete": True, "CL": 0.35, "CD": 0.04,
                    "net_total": [0.04, 0.35, 0.0],
                    "net_pressure": [0.03, 0.25, 0.0],
                    "net_viscous": [0.01, 0.10, 0.0],
                    "per_zone": {}, "zones": ["wall"]},
            res_meta={"source": "transcript", "converged": True})
        snap_path = write_result_snapshot(cfg, snap)
        snapshot_s = time.perf_counter() - t0
        assert Path(snap_path).is_file()

        (Path(td) / "bench_residuals.json").write_text(
            json.dumps({k: v[:200] for k, v in series.items()}), encoding="utf-8")
        (Path(td) / "bench_residuals.meta.json").write_text(
            json.dumps({"source": "transcript", "converged": True,
                        "simulated": True, "backend": "fake", "scenario": "steady_converge"}),
            encoding="utf-8")
        t0 = time.perf_counter()
        report_text = build_report(cfg, lang="zh", no_timestamp=True)
        report_s = time.perf_counter() - t0
        assert "模拟运行（非真实求解）" in report_text

    out = {
        "iterations": n,
        "transcript_lines": len(lines),
        "parse_transcript_s": round(parse_s, 6),
        "snapshot_build_write_s": round(snapshot_s, 6),
        "report_render_s": round(report_s, 6),
        "data_digest": math.floor(parse_s * 1e6),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
