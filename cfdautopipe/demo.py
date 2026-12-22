"""One-click demo: run a bundled example end-to-end.

``python -m cfdautopipe demo``            real solve (needs ANSYS)
``python -m cfdautopipe demo --offline``  generate artifacts only (no ANSYS)

Uses the repository ``examples/naca0012_platform.yaml`` (a real, runnable case).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

_EXAMPLE_NAME = "naca0012_platform.yaml"


def examples_dir() -> Path:
    """Repository ``examples/`` dir (this file is ``cfdautopipe/demo.py``)."""
    return Path(__file__).resolve().parent.parent / "examples"


def example_config() -> Path:
    return examples_dir() / _EXAMPLE_NAME


def run_demo(offline: bool = False, iterations: Optional[int] = None,
             on_progress: Optional[Any] = None) -> Dict[str, Any]:
    """Run the bundled example; returns a report dict."""
    from cfdautopipe import service
    from cfdautopipe.config import load_sim

    cfg_path = example_config()
    if not cfg_path.is_file():
        return {"success": False, "files": [],
                "message": f"example not found: {cfg_path} "
                           "(run from the repository checkout)"}
    cfg = load_sim(cfg_path)
    if iterations is not None:
        cfg.solve.max_iterations = int(iterations)

    arts = service.generate_artifacts(cfg, out_dir=cfg.output_dir, lang="zh")
    files = list(arts.values())
    if offline:
        return {"success": True, "offline": True, "files": files,
                "name": cfg.name,
                "message": "demo (offline): artifacts generated, no ANSYS used"}
    report = service.execute(cfg, on_progress=on_progress)
    report["files"] = files + list(report.get("files") or [])
    return report
