"""One-click full test run with an on-disk result record (跑批留痕).

Each ``tests/test_*.py`` is a standalone script; this runs them all with the
SAME interpreter and a 60 s timeout per file, then writes a machine-readable
record so a collection run is reproducible/auditable ("全绿" must be a FILE,
not a claim).

Output: output/test_run.json (gitignored) + a one-line stdout summary.
Run: python -u scripts/run_all_tests.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
OUT = ROOT / "output" / "test_run.json"
TIMEOUT_S = 60


def _run_one(f: Path) -> dict:
    t = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, str(f)], cwd=str(ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT_S,
        )
        code = proc.returncode
        status = "pass" if code == 0 else "fail"
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    except subprocess.TimeoutExpired as exc:
        code = -1
        status = "timeout"
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        err = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        text = (out + err).strip()
    tail = text[-1200:] if status != "pass" else (text.splitlines()[-1] if text else "")
    return {"file": f.name, "status": status, "exit": code,
            "elapsed": round(time.time() - t, 2), "tail": tail}


def main() -> int:
    files = sorted(TESTS.glob("test_*.py"))
    results = []
    t0 = time.time()
    for i, f in enumerate(files, 1):
        row = _run_one(f)
        results.append(row)
        print(f"[{i}/{len(files)}] {row['status']:7s} {row['elapsed']:5.1f}s {row['file']}", flush=True)
    passed = sum(r["status"] == "pass" for r in results)
    record = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.executable,
        "timeout_s": TIMEOUT_S,
        "total": len(results),
        "pass": passed,
        "fail": sum(r["status"] == "fail" for r in results),
        "timeout": sum(r["status"] == "timeout" for r in results),
        "elapsed": round(time.time() - t0, 1),
        "results": results,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n== {passed}/{len(results)} passed, fail={record['fail']}, "
          f"timeout={record['timeout']}, {record['elapsed']}s; record -> {OUT.relative_to(ROOT)} ==",
          flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
