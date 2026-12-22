"""Write the machine-readable ``results.json`` contract (2.0 hard contract).

Contract: ``docs/contracts/results.schema.json``.
Convergence rule: residual threshold first, then trailing-window stability;
``converged`` is true only when ``convergence.state == "converged"`` and
``convergence.severity == "ok"``.

The writer is deliberately independent of the solver: callers pass the
coefficients/convergence verdict collected from the run.  Flow conditions
(``mach`` / ``alpha_deg``) are explicit inputs (or come from a caller-supplied
``conditions`` mapping); this module never reads the non-existent
``cfg.fluid.mach`` / ``cfg.fluid.aoa_deg`` attributes, so unknown conditions
are stored as JSON ``null`` rather than fabricated zeros.

New payloads use ``schema_version == "2.0"``.  The legacy flat ``"1.0"`` shape
is still accepted by :func:`validate_payload` for compatibility with archived
payloads; no legacy values are invented or defaulted during validation.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

SCHEMA_VERSION = "2.0"
_SUPPORTED_SCHEMA_VERSIONS = ("1.0", "2.0")

_REQUIRED_TOP = (
    "schema_version", "case_id", "grid_id", "mach", "alpha_deg", "spin",
    "coefficients", "residuals", "convergence", "converged", "iterations",
    "wall_time_s", "reference", "solver", "geometry_hash",
)
_REQUIRED_COEFF = ("CL", "CD", "CM")
_REQUIRED_CONV = (
    "state", "severity", "threshold", "residual_max_last", "samples", "window",
)


def converged_from(convergence: Mapping[str, Any]) -> bool:
    """The one place that maps a convergence verdict to the boolean."""
    return (convergence.get("state") == "converged"
            and convergence.get("severity") == "ok")


def validate_payload(payload: Mapping[str, Any]) -> None:
    missing = [k for k in _REQUIRED_TOP if k not in payload]
    if missing:
        raise ValueError(f"results.json missing required field(s): {missing}")
    if payload.get("schema_version") not in _SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"unsupported results.json schema_version: {payload.get('schema_version')!r} "
            f"(supported: {_SUPPORTED_SCHEMA_VERSIONS})")
    for field in ("mach", "alpha_deg", "spin"):
        value = payload.get(field)
        if value is None and field != "spin":
            continue
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(float(value))):
            raise ValueError(
                f"results.json field {field!r} must be a finite number"
                + (" or null" if field != "spin" else ""))
    coeff = payload.get("coefficients") or {}
    miss_c = [k for k in _REQUIRED_COEFF if k not in coeff]
    if miss_c:
        raise ValueError(f"coefficients missing required field(s): {miss_c}")
    conv = payload.get("convergence") or {}
    miss_v = [k for k in _REQUIRED_CONV if k not in conv]
    if miss_v:
        raise ValueError(f"convergence missing required field(s): {miss_v}")
    if conv["state"] not in {"converged", "not_converged", "insufficient"}:
        raise ValueError(f"bad convergence.state: {conv['state']!r}")
    if conv["severity"] not in {"ok", "minor", "major"}:
        raise ValueError(f"bad convergence.severity: {conv['severity']!r}")
    if bool(payload["converged"]) != converged_from(conv):
        raise ValueError(
            "converged does not match convergence.state/severity "
            f"({payload['converged']} vs {converged_from(conv)})")
    if "simulated" in payload and not isinstance(payload.get("simulated"), bool):
        raise ValueError("results.json field 'simulated' must be a boolean when present")


def build_results_payload(
    cfg: Any,
    *,
    coefficients: Mapping[str, Any],
    convergence: Mapping[str, Any],
    grid_id: str,
    iterations: int,
    wall_time_s: float,
    residuals: Optional[Mapping[str, Any]] = None,
    mach: Optional[float] = None,
    alpha_deg: Optional[float] = None,
    conditions: Optional[Mapping[str, Any]] = None,
    spin: float = 0.0,
    solver: Optional[Mapping[str, Any]] = None,
    geometry_hash: str = "",
    artifacts: Optional[Mapping[str, str]] = None,
    simulated: bool = False,
    scenario: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the completed-run payload; unknown mach/alpha stay ``None``.

    ``mach`` / ``alpha_deg`` come only from explicit arguments or the optional
    ``conditions`` mapping (keys ``mach``/``mach_number`` and
    ``alpha_deg``/``aoa_deg``).  They are never read from ``cfg.fluid`` and
    never defaulted to ``0``.  Callers that need derived stability/CP/SM
    outputs must require a real Mach/alpha value themselves.
    """
    ref = dict(getattr(getattr(cfg, "results", None), "reference", {}) or {})
    s_ref = ref.get("S_ref", ref.get("area", 1.0))
    l_mom = ref.get("L_ref_moment", ref.get("length", 1.0))
    l_roll = ref.get("L_ref_roll", l_mom)
    x_ref = ref.get("x_ref_cal", ref.get("x_ref", 0.0))
    fluid = getattr(cfg, "fluid", None)
    cond = conditions if isinstance(conditions, Mapping) else {}

    def _pick_condition(value: Any, *keys: str) -> Any:
        if value is not None:
            return value
        for key in keys:
            if key in cond and cond[key] is not None:
                return cond[key]
        return None

    mach = _pick_condition(mach, "mach", "mach_number")
    alpha_deg = _pick_condition(alpha_deg, "alpha_deg", "aoa_deg")
    if mach is not None:
        if (isinstance(mach, bool) or not isinstance(mach, (int, float))
                or not math.isfinite(float(mach))):
            raise ValueError("mach must be a finite number or null")
        mach = float(mach)
    if alpha_deg is not None:
        if (isinstance(alpha_deg, bool) or not isinstance(alpha_deg, (int, float))
                or not math.isfinite(float(alpha_deg))):
            raise ValueError("alpha_deg must be a finite number or null")
        alpha_deg = float(alpha_deg)
    spin = float(spin)
    solver = dict(solver or {})
    solver.setdefault("code", "fluent")
    solver.setdefault("version", "unknown")
    solver.setdefault(
        "turbulence_model", str(getattr(fluid, "viscosity_model", "unknown"))
    )
    residuals = dict(residuals or {"final": float(convergence["residual_max_last"])})
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": str(getattr(cfg, "name", "case")),
        "grid_id": str(grid_id),
        "mach": mach,
        "alpha_deg": alpha_deg,
        "spin": float(spin),
        "coefficients": {k: float(v) for k, v in coefficients.items()},
        "residuals": residuals,
        "convergence": dict(convergence),
        "converged": converged_from(convergence),
        "iterations": int(iterations),
        "wall_time_s": float(wall_time_s),
        "reference": {
            "S_ref": float(s_ref),
            "L_ref_moment": float(l_mom),
            "L_ref_roll": float(l_roll),
            "x_ref_cal": float(x_ref),
        },
        "solver": solver,
        "geometry_hash": str(geometry_hash or "unknown"),
        "artifacts": dict(artifacts or {}),
    }
    is_sim = bool(simulated) or str(getattr(cfg, "_cfa_solver_backend", "") or "").lower() == "fake"
    if is_sim:
        payload["simulated"] = True
        payload["provenance"] = {
            "backend": "fake",
            "simulated": True,
            **({"scenario": str(scenario)} if scenario else {}),
        }
    validate_payload(payload)
    return payload


def write_results_json(cfg: Any, payload: Mapping[str, Any],
                       path: Optional[str | Path] = None) -> str:
    validate_payload(payload)
    out = Path(path) if path else (
        Path(getattr(cfg, "output_dir", ".")) / f"{getattr(cfg, 'name', 'case')}_results.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return str(out)


# ---------------------------------------------------------------------------
# v2 nested snapshot API compatibility re-exports.
# The canonical implementation lives in ``cfdautopipe.run_snapshot`` so the
# completed flat results contract above stays untouched for existing callers.
# ---------------------------------------------------------------------------

def build_result_snapshot(cfg: Any, **kwargs: Any) -> Dict[str, Any]:
    """Build a nested v2 run snapshot (delegates to ``run_snapshot``)."""
    from cfdautopipe.run_snapshot import build_result_snapshot as _build

    return _build(cfg, **kwargs)


def validate_snapshot(snapshot: Mapping[str, Any]) -> None:
    """Validate a nested v2 snapshot (delegates to ``run_snapshot``)."""
    from cfdautopipe.run_snapshot import validate_snapshot as _validate

    return _validate(snapshot)


def write_result_snapshot(cfg: Any, snapshot: Mapping[str, Any],
                          path: Optional[str | Path] = None) -> str:
    """Atomically write a nested v2 snapshot without overwriting files."""
    from cfdautopipe.run_snapshot import write_result_snapshot as _write

    return _write(cfg, snapshot, path=path)


def load_result_snapshot(path: str | Path) -> Dict[str, Any]:
    """Read/normalize a v2 snapshot or legacy flat payload."""
    from cfdautopipe.run_snapshot import load_result_snapshot as _load

    return _load(path)


def upgrade_legacy_v1(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Upgrade a legacy flat 1.0 payload into a minimal compatibility view."""
    from cfdautopipe.run_snapshot import upgrade_legacy_v1 as _upgrade

    return _upgrade(payload)
