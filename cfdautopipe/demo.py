"""One-click demo: run a bundled example end-to-end.

``python -m cfdautopipe demo``            real solve (needs ANSYS + explicit approval)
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
             on_progress: Optional[Any] = None,
             approval: Optional[Dict[str, Any]] = None,
             approve: bool = False, approved_by: Optional[str] = None,
             approval_ref: Optional[str] = None,
             approval_file: Optional[str] = None,
             source: str = "cli") -> Dict[str, Any]:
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

    if offline:
        arts = service.generate_artifacts(cfg, out_dir=cfg.output_dir, lang="zh")
        files = list(arts.values())
        return {"success": True, "offline": True, "files": files,
                "name": cfg.name,
                "message": "demo (offline): artifacts generated, no ANSYS used"}

    approval_record = approval
    if approval_record is None:
        from cfdautopipe import run_approval

        try:
            approval_record = run_approval.resolve_args(
                cfg, approve=bool(approve), approved_by=approved_by,
                approval_ref=approval_ref, approval_file=approval_file,
                source=source)
        except run_approval.ApprovalError as exc:
            return {"success": False, "status": "approval_rejected",
                    "name": cfg.name, "code": exc.code, "files": [],
                    "message": f"run not started: approval rejected [{exc.code}] {exc}",
                    "approval": run_approval.rejection_summary(exc)}
    if approval_record is None:
        from cfdautopipe import run_approval

        msg = run_approval.APPROVAL_REQUIRED_MESSAGE
        return {"success": False, "status": "approval_required",
                "name": cfg.name, "code": "approval_required", "files": [],
                "approval_required": True, "requires_user_confirmation": True,
                "heavy_started": False, "run_registered": False, "message": msg,
                "approval": run_approval.required_summary(msg)}

    arts = service.generate_artifacts(cfg, out_dir=cfg.output_dir, lang="zh")
    files = list(arts.values())
    report = service.execute(cfg, on_progress=on_progress,
                             approval=approval_record)
    report["files"] = files + list(report.get("files") or [])
    return report
