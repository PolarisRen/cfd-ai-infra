"""One-click full test run with an on-disk result record (跑批留痕).

Each ``tests/test_*.py`` is a standalone script; this runs them with the SAME
interpreter, in parallel (one subprocess per file, isolated), with a timeout per
file, then writes a machine-readable record so a collection run is
reproducible/auditable ("全绿" must be a FILE, not a claim).

Skip semantics
--------------
A test script may exit with code ``77`` (see ``tests/_harness.py::skip``) to
declare an explicit skip (for example an optional dependency such as PyVista or
the real ANSYS package is unavailable).  A skip is recorded and counted
separately; it is NOT a failure.

Layer markers
-------------
A test file may declare its layer(s) in the first 40 lines with a comment::

    # layer: unit
    # layer: fake-integration
    # layer: real-solver

Default layer is ``unit``.  The default run executes ``unit`` and
``fake-integration`` only; ``real-solver`` files run only when requested via
``--layers unit,fake-integration,real-solver`` or ``--include-real``.

Output: output/test_run.json (gitignored) + a one-line stdout summary.
Run: python -u scripts/run_all_tests.py
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
OUT = ROOT / "output" / "test_run.json"
TIMEOUT_S = 60
DEFAULT_LAYERS = ("unit", "fake-integration")
ALL_LAYERS = ("unit", "fake-integration", "real-solver")
SKIP_EXIT = 77
_LAYER_RE = re.compile(r"^\s*#\s*layers?\s*:\s*([A-Za-z0-9_,\-\s]+?)\s*$")


def _layer_markers(f: Path) -> List[str]:
    """Read optional ``# layer: ...`` markers from the file header."""
    try:
        lines = f.read_text(encoding="utf-8", errors="replace").splitlines()[:40]
    except OSError:
        return ["unit"]
    found: List[str] = []
    for line in lines:
        match = _LAYER_RE.match(line)
        if not match:
            continue
        for item in re.split(r"[,\s]+", match.group(1)):
            item = item.strip().lower()
            if item and item not in found:
                found.append(item)
    return found or ["unit"]


def _child_env(test_file: Optional[Path] = None) -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    old = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + old if old else "")
    if test_file is not None:
        # Parallel test files must not contend for the workspace runtime slot:
        # give each subprocess its own lock file under output/.test_locks/.
        lock_dir = OUT.parent / ".test_locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        env["CFDAPIPE_FLUENT_LOCK"] = str(lock_dir / f"{test_file.stem}.lock")
    return env


def _run_one(f: Path, layers: Sequence[str], timeout_s: float) -> Dict[str, Any]:
    t = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, str(f)], cwd=str(ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_s, env=_child_env(f),
        )
        code = proc.returncode
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if code == 0:
            status = "pass"
        elif code == SKIP_EXIT:
            status = "skip"
        else:
            status = "fail"
    except subprocess.TimeoutExpired as exc:
        code = -1
        status = "timeout"
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        err = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        text = (out + err).strip()
    if status == "pass":
        tail = text.splitlines()[-1] if text else ""
    elif status == "skip":
        skip_lines = [ln for ln in text.splitlines() if ln.strip().startswith("SKIP:")]
        tail = skip_lines[-1] if skip_lines else (text.splitlines()[-1] if text else "skipped")
    else:
        tail = text[-1600:]
    return {"file": f.name, "layers": list(layers), "status": status, "exit": code,
            "elapsed": round(time.time() - t, 2), "tail": tail}


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layers", default=",".join(DEFAULT_LAYERS),
                        help="comma-separated layers to execute "
                             "(default: unit,fake-integration)")
    parser.add_argument("--include-real", action="store_true",
                        help="also run real-solver layer tests (requires ANSYS)")
    parser.add_argument("--jobs", type=int, default=4,
                        help="parallel test processes (default: 4; 1 = serial)")
    parser.add_argument("--timeout", type=float, default=TIMEOUT_S,
                        help=f"per-file timeout seconds (default: {TIMEOUT_S})")
    parser.add_argument("--list", action="store_true",
                        help="list test files with their layers and exit")
    parser.add_argument("--pattern", default="test_*.py",
                        help="glob pattern under tests/ (default: test_*.py)")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    files = sorted(TESTS.glob(args.pattern))
    in_layers = [item.strip().lower() for item in str(args.layers).split(",")
                 if item.strip()]
    if args.include_real and "real-solver" not in in_layers:
        in_layers.append("real-solver")
    if args.list:
        for f in files:
            print(f"{','.join(_layer_markers(f)):32s} {f.name}")
        return 0

    selected: List[tuple] = []
    results: List[Dict[str, Any]] = []
    for f in files:
        layers = _layer_markers(f)
        if any(layer in in_layers for layer in layers):
            selected.append((f, layers))
        else:
            reason = f"layer not selected: {', '.join(layers)} (requested: {', '.join(in_layers)})"
            results.append({"file": f.name, "layers": list(layers), "status": "skip",
                            "exit": None, "elapsed": 0.0,
                            "tail": f"SKIP: {reason}"})

    jobs = max(1, int(args.jobs or 1))
    t0 = time.time()
    completed = 0
    total_selected = len(selected)
    if jobs == 1:
        for i, (f, layers) in enumerate(selected, 1):
            row = _run_one(f, layers, float(args.timeout))
            results.append(row)
            print(f"[{i}/{total_selected}] {row['status']:7s} {row['elapsed']:5.1f}s {row['file']}",
                  flush=True)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {
                pool.submit(_run_one, f, layers, float(args.timeout)): (f, layers)
                for f, layers in selected
            }
            for fut in concurrent.futures.as_completed(futures):
                row = fut.result()
                results.append(row)
                completed += 1
                print(f"[{completed}/{total_selected}] {row['status']:7s} "
                      f"{row['elapsed']:5.1f}s {row['file']}", flush=True)

    results.sort(key=lambda r: r["file"])
    passed = sum(r["status"] == "pass" for r in results)
    skipped = sum(r["status"] == "skip" for r in results)
    record = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.executable,
        "timeout_s": float(args.timeout),
        "layers": list(in_layers),
        "jobs": jobs,
        "total": len(results),
        "pass": passed,
        "fail": sum(r["status"] == "fail" for r in results),
        "timeout": sum(r["status"] == "timeout" for r in results),
        "skip": skipped,
        "elapsed": round(time.time() - t0, 1),
        "results": results,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n== {passed}/{len(results)} passed, skip={skipped}, "
          f"fail={record['fail']}, timeout={record['timeout']}, "
          f"{record['elapsed']}s; record -> {OUT.relative_to(ROOT)} ==",
          flush=True)
    return 0 if record["fail"] == 0 and record["timeout"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
