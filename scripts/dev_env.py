#!/usr/bin/env python
"""Cross-platform development launcher for the no-ANSYS fake backend.

Sets the isolated development data/job/memory/lock paths under ``.tmp/`` and
can run a YAML through the CLI, launch the WebUI, or run the offline test
suite.  Production defaults are untouched; the fake backend is only active in
the child process launched by this script.

Examples::

    python scripts/dev_env.py --print
    python scripts/dev_env.py --run-yaml examples/pipe_flow.yaml --auto-mesh
    python scripts/dev_env.py --webui
    python scripts/dev_env.py --tests
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent


def build_env(*, scenario: str = "steady_converge",
              seed: Optional[int] = None,
              backend: str = "fake") -> Dict[str, str]:
    """Return a child environment isolated under ``.tmp/`` with fake backend."""
    env = dict(os.environ)
    tmp_root = ROOT / ".tmp"
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
        "CFDAUTOPIPE_SOLVER_BACKEND": str(backend),
        "CFDAUTOPIPE_FAKE_SCENARIO": str(scenario),
        "CFDAUTOPIPE_DATA_ROOT": str(tmp_root / "dev-data"),
        "CFDAUTOPIPE_JOB_STORE_DIR": str(tmp_root / "dev-job-store"),
        "CFDAUTOPIPE_JOB_FOCUS_FILE": str(tmp_root / "dev-job-focus.json"),
        "CFDAUTOPIPE_MEMORY_DB": str(tmp_root / "dev-memory" / "results_db.json"),
        "CFDAPIPE_FLUENT_LOCK": str(tmp_root / "dev-fluent.lock"),
    })
    if seed is not None:
        env["CFDAUTOPIPE_FAKE_SEED"] = str(int(seed))
    else:
        env.pop("CFDAUTOPIPE_FAKE_SEED", None)
    return env


def ensure_dev_dirs() -> None:
    """Create only the ignored ``.tmp/`` development directories."""
    for rel in ("dev-data", "dev-job-store", "dev-memory", ".cache"):
        (ROOT / ".tmp" / rel).mkdir(parents=True, exist_ok=True)


def _bootstrap() -> int:
    venv = ROOT / ".venv"
    if not venv.exists():
        print(f"[dev_env] creating virtualenv: {venv}")
        rc = subprocess.run([sys.executable, "-m", "venv", str(venv)]).returncode
        if rc != 0:
            return rc
    py = venv / ("Scripts" if os.name == "nt" else "bin") / (
        "python.exe" if os.name == "nt" else "python")
    print(f"[dev_env] installing core + dev extras with {py}")
    return subprocess.run([str(py), "-m", "pip", "install", "-e", ".[dev]"],
                          cwd=str(ROOT)).returncode


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", default="steady_converge",
                        help="fake scenario name (default: steady_converge)")
    parser.add_argument("--seed", type=int, default=None,
                        help="deterministic fake scenario seed")
    parser.add_argument("--backend", default="fake",
                        help="backend forwarded to the CLI (default: fake)")
    parser.add_argument("--print", action="store_true",
                        help="print the isolated environment variables and exit")
    parser.add_argument("--bootstrap", action="store_true",
                        help="create .venv and pip install -e .[dev] (no ANSYS)")
    parser.add_argument("--run-yaml", default=None,
                        help="run this YAML through `cfdautopipe run --backend ...`")
    parser.add_argument("--auto-mesh", action="store_true",
                        help="forward --auto-mesh to the CLI run")
    parser.add_argument("--no-report", action="store_true",
                        help="forward --no-report to the CLI run")
    parser.add_argument("--webui", action="store_true",
                        help="launch the NiceGUI workbench with the dev env")
    parser.add_argument("--tests", action="store_true",
                        help="run scripts/run_all_tests.py with the dev env")
    args = parser.parse_args(argv)

    ensure_dev_dirs()
    env = build_env(scenario=args.scenario, seed=args.seed, backend=args.backend)
    if args.print or not (args.bootstrap or args.run_yaml or args.webui or args.tests):
        for key in ("CFDAUTOPIPE_SOLVER_BACKEND", "CFDAUTOPIPE_FAKE_SCENARIO",
                    "CFDAUTOPIPE_FAKE_SEED", "CFDAUTOPIPE_DATA_ROOT",
                    "CFDAUTOPIPE_JOB_STORE_DIR", "CFDAUTOPIPE_JOB_FOCUS_FILE",
                    "CFDAUTOPIPE_MEMORY_DB", "CFDAPIPE_FLUENT_LOCK"):
            if key in env:
                print(f"{key}={env[key]}")
        return 0

    if args.bootstrap:
        rc = _bootstrap()
        if rc != 0:
            return rc

    commands: List[List[str]] = []
    if args.run_yaml:
        cmd = [sys.executable, "-u", "-m", "cfdautopipe.cli", "run",
               str(args.run_yaml), "--backend", str(args.backend)]
        if args.auto_mesh:
            cmd.append("--auto-mesh")
        if args.no_report:
            cmd.append("--no-report")
        commands.append(cmd)
    if args.webui:
        commands.append([sys.executable, "-m", "webui.app"])
    if args.tests:
        commands.append([sys.executable, "-u", str(ROOT / "scripts" / "run_all_tests.py")])

    for cmd in commands:
        print("[dev_env] ->", " ".join(cmd), flush=True)
        rc = subprocess.run(cmd, cwd=str(ROOT), env=env).returncode
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
