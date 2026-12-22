"""Shared Fluent TUI command mapping (8b-2).

Single source for the settings that are both **executed** by the PyFluent path
and **recorded** in the generated journal (``.jou``). Having one mapping with
two consumers stops the record from drifting away from what actually runs.

Command names follow the standard Fluent text-menu forms; the exact tokens are
re-verified on the real machine (Q10: form laminar -> the .jou must carry the
matching line). A mapping that has no equivalent returns ``""`` so the caller
can skip it rather than emit a guessed line.
"""
from __future__ import annotations

from pathlib import Path

from cfdautopipe.config import SimulationConfig

#: viscosity_model (config) -> Fluent viscous TUI command.
_VISCOUS_TUI = {
    "inviscid": "/define/models/viscous/inviscid? yes",
    "laminar": "/define/models/viscous/laminar? yes",
    "spalart-allmaras": "/define/models/viscous/spalart-allmaras? yes",
    "k-epsilon": "/define/models/viscous/ke-standard? yes",
    "k-epsilon-standard": "/define/models/viscous/ke-standard? yes",
    "k-epsilon-rng": "/define/models/viscous/ke-rng? yes",
    "k-epsilon-realizable": "/define/models/viscous/ke-realizable? yes",
    "k-omega-standard": "/define/models/viscous/kw-standard? yes",
    "k-omega-sst": "/define/models/viscous/kw-sst? yes",
    "transition-sst": "/define/models/viscous/transition-sst? yes",
    "transition-gamma-retheta": "/define/models/viscous/transition-gamma-retheta? yes",
    "reynolds-stress": "/define/models/viscous/reynolds-stress? yes",
    "scale-adaptive-simulation": "/define/models/viscous/sas? yes",
    "detached-eddy-simulation": "/define/models/viscous/des? yes",
    "les-smagorinsky": "/define/models/viscous/les? yes",
}


def viscous_command(model: str) -> str:
    """Fluent viscous-model TUI command for ``model`` (or ``""``)."""
    return _VISCOUS_TUI.get(str(model or "").lower(), "")


def viscous_models() -> list:
    """The viscous-model names that HAVE a mapping (for skip messages)."""
    return sorted(_VISCOUS_TUI)


#: §13: config ``fluid.model`` -> Fluent ``solver.type`` enum value. The config
#: alias ``density-based`` is not a valid Fluent enum (probed 2025 R1:
#: pressure-based / density-based-implicit / density-based-explicit).
_SOLVER_TYPE = {
    "pressure-based": "pressure-based",
    "density-based": "density-based-implicit",
    "density-based-implicit": "density-based-implicit",
    "density-based-explicit": "density-based-explicit",
}


def solver_type_value(model: str) -> str:
    """Translate ``fluid.model`` to the Fluent ``solver.type`` enum (or "")."""
    return _SOLVER_TYPE.get(str(model or "").lower(), "")


def solver_types() -> list:
    """The solver-type names that HAVE a mapping (for skip messages)."""
    return sorted(_SOLVER_TYPE)


def solver_time_value(time: str) -> str:
    """Config ``fluid.time`` -> Fluent solver ``time`` enum value.

    Fluent 2025 R1 accepts ``steady`` / ``unsteady-1st-order`` /
    ``unsteady-2nd-order`` / ``unsteady-2nd-order-bounded`` - **not** the bare
    ``transient`` the config uses. This is the single translation shared by the
    execute path and the journal record.
    """
    return ("unsteady-1st-order" if str(time or "").lower() == "transient"
            else "steady")


def time_command(cfg: SimulationConfig) -> str:
    """Steady / transient solver TUI command (same translation as execute)."""
    return (f"/define/models/{solver_time_value(cfg.fluid.time)}? yes")


def material_command(cfg: SimulationConfig) -> str:
    """Ideal-gas command for compressible cases; ``""`` for constant presets.

    Constant properties are applied through the PyFluent settings path
    (``tools.set_material``); their TUI menu is version-specific, so the journal
    marks them ``APPLIED-BY-PYFLUENT`` instead of guessing a command.
    """
    from cfdautopipe import materials

    if materials.is_compressible(cfg):
        return ("/define/materials/change-create air air yes ideal-gas "
                "yes no no no no no")
    return ""


def energy_command(cfg: SimulationConfig) -> str:
    """Energy-equation TUI command when enabled (``""`` when off)."""
    return "/define/models/energy? yes" if cfg.fluid.energy else ""


def residual_command(cfg: SimulationConfig) -> str:
    """Residual convergence criteria (skip when unset)."""
    tol = (cfg.solve.convergence or {}).get("residuals")
    if tol is None or tol == "":
        return ""
    return f"/solve/monitors/residual/absolute-criteria {float(tol):g}"


def autosave_command(cfg: SimulationConfig) -> str:
    """Transient auto-save frequency (skip when unset)."""
    every = cfg.solve.autosave_every
    if not every or int(every) <= 0:
        return ""
    return f"/file/auto-save/data-frequency {int(every)}"


def write_command(cfg: SimulationConfig) -> str:
    """Write case+data to the configured path/format."""
    dsfx = {"ascii": "dat", "binary": "dat", "gz": "dat.gz",
            "h5": "dat.h5"}.get(cfg.results.save_format or "ascii", "dat")
    dat = Path(cfg.output_dir) / f"{cfg.name}.{dsfx}"
    return f'file/write-case-data "{dat}"'
