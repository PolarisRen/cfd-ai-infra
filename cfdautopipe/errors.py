"""Unified error hierarchy for CFDAutoPipe.

One base class (:class:`CfdPipeError`) with a stable ``code`` per domain, so
callers can catch broadly (``except CfdPipeError``) or by domain
(``except DriverError``), and every error can be turned into the
``{"success": False, ...}`` report shape used across the codebase via
:meth:`CfdPipeError.to_dict` / :func:`as_report`.

This module has no intra-package imports (safe to import anywhere).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

#: tool-report statuses (the contract the agent/UI consumes).
STATUSES = ("ok", "error", "timeout", "need_install", "need_license",
            "need_refine")


class CfdPipeError(Exception):
    """Base class for all CFDAutoPipe errors."""

    code = "cfdautopipe"

    def __init__(self, message: str = "", *, hint: str = "",
                 detail: Optional[Any] = None,
                 context: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.detail = detail
        self.context = context or {}

    @property
    def status(self) -> str:
        """Tool-report status: the ``code`` when it is one of :data:`STATUSES`,
        else the generic ``"error"``."""
        return self.code if self.code in STATUSES else "error"

    def to_dict(self) -> Dict[str, Any]:
        """Report shape used by the service/GUI/MCP layers."""
        out: Dict[str, Any] = {"success": False, "message": self.message,
                               "error": self.code}
        if self.hint:
            out["hint"] = self.hint
        if self.detail is not None:
            out["detail"] = self.detail
        if self.context:
            out["context"] = self.context
        return out

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message or super().__str__()


# --- configuration / input --------------------------------------------------
class ConfigError(CfdPipeError):
    """Simulation YAML missing or malformed."""
    code = "config"


class GeometryError(CfdPipeError):
    """Geometry import/parse problem."""
    code = "geometry"


# --- environment ------------------------------------------------------------
class EnvError(CfdPipeError):
    """ANSYS not installed / not licensed / backend unavailable."""
    code = "env"


class NeedInstallError(EnvError):
    """A required component/package (ANSYS, pyfluent, …) is not installed."""
    code = "need_install"


class NeedLicenseError(EnvError):
    """ANSYS license is unavailable or not authorized for this feature."""
    code = "need_license"


#: substrings that mark an ANSYS license denial / license-server problem. A
#: denied checkout often reaches us as a generic socket/stream error, so the
#: TEXT - not the exception type - is what tells the two apart.
LICENSE_MARKERS = (
    "license", "vendor daemon", "error:-97", "-97,121",
    "stream removed", "connection reset", "10054",
    "ended abnormally", "disconnected", "fatal error",
)


def looks_like_license(msg: Any) -> bool:
    """True when ``msg`` carries an ANSYS license-denial / server signature.

    Single detection source (shared by the GUI error text and any future status
    classification) so the mapping cannot drift between call sites.
    """
    m = str(msg or "").lower()
    return any(k in m for k in LICENSE_MARKERS)


# --- mesh -------------------------------------------------------------------
class MeshError(CfdPipeError):
    """Meshing failed or produced an unacceptable mesh."""
    code = "mesh"


class NeedRefineError(MeshError):
    """Mesh quality is below target; refine the body size and regenerate."""
    code = "need_refine"


# --- solve / drivers --------------------------------------------------------
class SolveError(CfdPipeError):
    """Solver setup or iteration failed."""
    code = "solve"


class DriverError(CfdPipeError):
    """A backend driver (Fluent/Workbench/Mechanical) failed."""
    code = "driver"


class FluentDriverError(DriverError):
    """Fluent launch/read/solve/write failed."""
    code = "driver.fluent"


class WorkbenchError(DriverError):
    """Workbench project orchestration failed."""
    code = "driver.workbench"


# --- tools / agent ----------------------------------------------------------
class ToolError(CfdPipeError):
    """An atomic agent tool failed."""
    code = "tool"


class LLMError(CfdPipeError):
    """LLM client/planner/explainer failed."""
    code = "llm"


def as_report(exc: BaseException) -> Dict[str, Any]:
    """Convert any exception to the standard ``{"success": False, ...}`` dict."""
    if isinstance(exc, CfdPipeError):
        return exc.to_dict()
    return {"success": False, "message": str(exc) or exc.__class__.__name__,
            "error": exc.__class__.__name__}
