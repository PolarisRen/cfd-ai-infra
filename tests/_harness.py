"""Shared helpers for standalone test scripts (skip semantics / optional deps).

Exit code 77 is the convention recognized by ``scripts/run_all_tests.py`` as
"explicitly skipped" (not a failure).  Tests can call :func:`skip` directly or
use :func:`optional_import` for optional third-party packages.
"""
from __future__ import annotations

import contextlib
import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator

EXIT_SKIP = 77

_ISOLATED_KEYS = (
    "CFDAUTOPIPE_SOLVER_BACKEND", "CFDAUTOPIPE_DEV_FAKE",
    "CFDAUTOPIPE_FAKE_SCENARIO", "CFDAUTOPIPE_FAKE_SEED",
    "CFDAUTOPIPE_DATA_ROOT", "CFDAUTOPIPE_STORAGE_ROOT",
    "CFDAUTOPIPE_JOB_STORE_DIR", "CFDAUTOPIPE_JOB_FOCUS_FILE",
    "CFDAUTOPIPE_MEMORY_DB", "CFDAPIPE_FLUENT_LOCK",
)


@contextlib.contextmanager
def isolated_env(td: Any, **extra: str) -> Iterator[Dict[str, str]]:
    """Run a test with temp data/job/memory/lock paths (env restored on exit)."""
    managed = list(_ISOLATED_KEYS) + [k for k in extra if k not in _ISOLATED_KEYS]
    saved = {key: os.environ.get(key) for key in managed}
    for key in _ISOLATED_KEYS:
        os.environ.pop(key, None)
    root = Path(str(td))
    defaults = {
        "CFDAUTOPIPE_DATA_ROOT": str(root / "dev-data"),
        "CFDAUTOPIPE_JOB_STORE_DIR": str(root / "dev-job-store"),
        "CFDAUTOPIPE_MEMORY_DB": str(root / "dev-memory" / "results_db.json"),
        "CFDAPIPE_FLUENT_LOCK": str(root / "fluent.lock"),
    }
    defaults.update(extra)
    for key, value in defaults.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)
    try:
        yield dict(os.environ)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def write_case(directory: Any, name: str = "case") -> Path:
    """Create a tiny placeholder case file accepted by the fake session."""
    path = Path(str(directory)) / f"{name}.cas.h5"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("CFDAutoPipe test placeholder case\n", encoding="utf-8")
    return path


def base_config_dict(directory: Any, name: str = "case",
                     case_file: Any = None, **overrides: Any) -> Dict[str, Any]:
    """A valid minimal config dict for fake backend tests."""
    case = Path(str(case_file)) if case_file else write_case(directory, name)
    data: Dict[str, Any] = {
        "name": name,
        "output_dir": str(Path(str(directory)) / "out"),
        "case_file": str(case),
        "boundary": {
            "boundaries": {
                "inlet": {"type": "velocity-inlet", "magnitude": 10.0},
                "outlet": {"type": "pressure-outlet", "gauge_pressure": 0.0},
                "wall": {"type": "wall"},
            }
        },
        "solve": {"max_iterations": 25, "stall_timeout_sec": 30,
                  "convergence": {"residuals": 1e-4}},
        "results": {
            "forces": ["wall"],
            "moments": [],
            "reference": {"velocity": 10.0, "density": 1.225,
                          "area": 1.0, "length": 1.0},
        },
        "fluid": {"viscosity_model": "laminar"},
        "report": {"auto": False},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            merged = dict(data[key])
            for sub_key, sub_value in value.items():
                if isinstance(sub_value, dict) and isinstance(merged.get(sub_key), dict):
                    merged[sub_key] = {**merged[sub_key], **sub_value}
                else:
                    merged[sub_key] = sub_value
            data[key] = merged
        else:
            data[key] = value
    return data


def skip(reason: str) -> None:
    """Print an explicit skip reason and exit with the skip status code."""
    print(f"SKIP: {reason}", flush=True)
    raise SystemExit(EXIT_SKIP)


def optional_import(module: str, *, label: str | None = None):
    """Import an optional dependency or skip the whole test script."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:  # noqa: BLE001
        skip(f"optional dependency {label or module!r} is not installed: {exc}")
        raise  # unreachable, keeps type checkers quiet
