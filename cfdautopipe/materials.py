"""Material property presets and application policy (single source).

The GUI preset dropdown and the solver wiring read the **same** table, so a
selected preset cannot diverge from what reaches Fluent. A compressible case
(pressure-far-field boundary or density-based solver) must keep ideal-gas
density; a constant preset there is refused with a plain-language warning rather
than silently producing a wrong-physics run.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

#: code -> (label, properties). Properties mirror the GUI form fields.
MATERIAL_PRESETS: Dict[str, Tuple[str, Dict[str, Any]]] = {
    "air": ("空气 Air", {"density": 1.225, "viscosity": 1.789e-5,
                         "temperature": 298.15,
                         "thermal_conductivity": 0.0242,
                         "specific_heat": 1006.43}),
    "water": ("水 Water (20C)", {"density": 998.2, "viscosity": 0.001003,
                                 "temperature": 293.15,
                                 "thermal_conductivity": 0.6,
                                 "specific_heat": 4182.0}),
    "oil": ("轻油 Light oil (40C)", {"density": 870.0, "viscosity": 0.02,
                                     "temperature": 313.15,
                                     "thermal_conductivity": 0.14,
                                     "specific_heat": 1900.0}),
    "helium": ("氦气 Helium", {"density": 0.1785, "viscosity": 1.97e-5,
                               "temperature": 293.15,
                               "thermal_conductivity": 0.151,
                               "specific_heat": 5193.0}),
}

#: property keys the presets carry (and the solver can apply).
PROP_KEYS = ("density", "viscosity", "thermal_conductivity", "specific_heat")


def is_compressible(cfg: Any) -> bool:
    """True when the case must keep ideal-gas density.

    A compressible case is one with a ``pressure-far-field`` boundary, a
    density-based solver, or an explicitly configured Mach number. For these a
    constant-density preset is physically wrong, so the caller keeps ideal-gas
    and warns instead of applying the preset.
    """
    fluid = getattr(cfg, "fluid", None)
    if str(getattr(fluid, "model", "") or "").lower().startswith("density"):
        return True
    bounds = getattr(getattr(cfg, "boundary", None), "boundaries", {}) or {}
    for spec in bounds.values():
        if not isinstance(spec, dict):
            continue
        btype = str(spec.get("type", "") or "").replace("_", "-").strip().lower()
        if btype in ("pressure-far-field", "pressure-farfield"):
            return True
        if spec.get("mach") is not None or spec.get("mach_number") is not None:
            return True
    return False


def preset_properties(code: str) -> Optional[Dict[str, Any]]:
    """Properties for a preset code (or ``None``)."""
    entry = MATERIAL_PRESETS.get(str(code or "").lower())
    return dict(entry[1]) if entry else None
