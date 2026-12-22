"""PyMechanical integration (scaffold).

Ansys Mechanical automation via ``ansys-mechanical-core`` (structural).
Provides availability check and a guarded script runner; used by the
platform to offer Mechanical-side operations (geometry/mesh/solve) without
opening the GUI manually.

Requires: ``pip install ansys-mechanical-core`` + Mechanical license.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def available() -> bool:
    try:
        import ansys.mechanical.core as _m  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def run_script(script: Optional[str] = None,
               project: Optional[str] = None,
               version: Optional[str] = None) -> Dict[str, Any]:
    """Launch Mechanical and run an optional Python script.

    Returns ``{"success": bool, "message": str}``.
    """
    try:
        from ansys.mechanical.core import launch_mechanical
    except Exception as exc:  # noqa: BLE001
        return {"success": False,
                "message": f"ansys-mechanical-core not installed: {exc}"}
    mech = None
    try:
        kwargs: Dict[str, Any] = {"start_instance": True}
        if project:
            kwargs["project_file"] = project
        if version:
            kwargs["version"] = version
        # ANSYS 2025 R1 (251, pre-SP04) only supports insecure gRPC transport
        mech = None
        for extra in ({"transport_mode": "insecure"}, {}):
            try:
                mech = launch_mechanical(**{**kwargs, **extra})
                break
            except Exception:  # noqa: BLE001
                continue
        if mech is None:
            raise RuntimeError("Mechanical launch failed")
        if script:
            mech.run_python_script(script)
        return {"success": True, "message": "mechanical script executed"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": f"mechanical failed: {exc}"}
    finally:
        if mech is not None:
            try:
                mech.exit()
            except Exception:  # noqa: BLE001
                pass
