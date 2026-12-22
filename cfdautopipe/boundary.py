"""Boundary-condition application - ONE mapping shared by the PyFluent plan
tool (``tools.set_boundary``) and the direct solve path
(``service.solve._apply_boundary_conditions``), so record == execute.

Only the types in :data:`SUPPORTED` are applied; anything else is rejected
(fail-closed). Primary quantities raise on failure; secondary ones (wall
thermal) are best-effort so a version difference cannot abort a run.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("cfdautopipe.boundary")

#: boundary types this module can actually apply to a live session.
SUPPORTED = ("pressure-far-field", "velocity-inlet", "pressure-outlet",
             "wall", "symmetry")

_FARFIELD = ("pressure-far-field", "pressure-farfield")

#: velocity-inlet ``velocity_specification_method`` allowed values.
#: PROVENANCE: live Fluent echo via scripts/probe_bc_retype_live.py
#: ("Magnitude" is_not_in (...)), Fluent 2025R1 / v251, 2026-09-30.
#: This is a SNAPSHOT of empirically-known truth, not world truth - it pins OUR
#: code against drifting off the proven set; it cannot catch a Fluent version
#: that changes the set (that needs a real-machine re-check, as E2 showed).
_VELOCITY_SPEC_METHODS = ("Magnitude and Direction", "Components",
                          "Magnitude, Normal to Boundary")


def normalize_type(btype: Any) -> str:
    """``Pressure_Far_Field`` -> ``pressure-far-field`` (one spelling)."""
    return str(btype or "").replace("_", "-").strip().lower()


def is_supported(btype: Any) -> bool:
    return normalize_type(btype) in SUPPORTED


#: verdicts of the silent-retype decision table (single source of truth)
VERDICT_MATCH = "match"            # same type
VERDICT_REDUNDANT = "redundant"    # same type + retype declared (harmless)
VERDICT_EXPLICIT = "explicit"      # different + retype:true (allowed)
VERDICT_UNDECLARED = "undeclared"  # different + no retype (forbidden)
VERDICT_UNCHECKED = "unchecked"    # no type readout (skip, visibly)


def evaluate_retype(spec_type: Any, known_type: Optional[str],
                    retype: Any) -> str:
    """The ONE decision table, shared by validation, execution and journal.

    Principle: silent retyping is the disease, explicit retyping is an
    operation - the gate blocks "type differs and nobody knows", never "type
    differs". Returns one of the ``VERDICT_*`` codes; callers map a code to
    their own carrier (ERROR/raise, journal comment, report info). Never
    re-implements the table.
    """
    want = normalize_type(spec_type)
    if known_type is None:
        return VERDICT_UNCHECKED
    declared = bool(retype)
    if normalize_type(known_type) == want:
        return VERDICT_REDUNDANT if declared else VERDICT_MATCH
    return VERDICT_EXPLICIT if declared else VERDICT_UNDECLARED


def _current_zone_type(bc: Any, zone: str) -> Optional[str]:
    """Read a zone's CURRENT boundary type (its BC family), else None.

    Same technique as ``service.solve.list_case_context`` (iterate the BC
    families and their zone members) so both layers agree on the type source.
    Returns None when unreadable (no session data) - NEVER a guess.
    """
    try:
        for fam in list(bc()):
            try:
                node = getattr(bc, fam)
                if zone in [str(z) for z in list(node())]:
                    return str(fam)
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return None
    return None


def _retype_gate(current: Optional[str], btype: str, zone: str,
                 spec: Dict[str, Any]) -> None:
    """The silent-retype gate (one table, mirrored by validation).

    Principle: SILENT retyping is the disease, EXPLICIT retyping is an
    operation. We block "type differs and nobody knows", never "type differs".

    The verdict comes from the shared :func:`evaluate_retype`; this function
    only maps it to the EXECUTION carrier (logger + raise). Runtime logging is
    kept here on purpose - the logger and the journal are two carriers with two
    audiences (the operator watching the log vs the auditor reading the .jou).

    * unchecked  -> no block + RETYPE-CHECK-SKIPPED (visible skip)
    * match      -> pass
    * redundant  -> pass (+ note: declared but already matches)
    * explicit   -> allow + RETYPE record
    * undeclared -> raise (fail-visible)
    """
    verdict = evaluate_retype(spec.get("type"), current, spec.get("retype"))
    if verdict == VERDICT_UNCHECKED:
        logger.info("RETYPE-CHECK-SKIPPED: %s (type unreadable)", zone)
    elif verdict == VERDICT_REDUNDANT:
        logger.info("retype declared but type already matches: %s (%s)",
                    zone, btype)
    elif verdict == VERDICT_EXPLICIT:
        logger.info("RETYPE: %s %s -> %s (explicit)", zone,
                    normalize_type(current), btype)
    elif verdict == VERDICT_UNDECLARED:
        raise ValueError(
            f"silent retype forbidden: zone {zone!r} is "
            f"{normalize_type(current)!r} but spec asks {btype!r} without "
            f"'retype: true'; add retype: true to declare the intended type "
            f"change")




def _zone_families(bc: Any) -> Dict[str, List[str]]:
    """Map every live boundary zone to its family (``wall``, ``pressure_far_field``, ...)."""
    out: Dict[str, List[str]] = {}
    raw_groups = getattr(bc, "child_names", None)
    groups = list(raw_groups) if isinstance(raw_groups, (list, tuple, set)) else []
    # child_names can be incomplete on some versions; probe the families we know
    for extra in ("wall", "velocity_inlet", "pressure_inlet", "pressure_outlet",
                  "pressure_far_field", "symmetry", "interior", "mass_flow_inlet"):
        if extra not in groups:
            groups.append(extra)
    for group in groups:
        try:
            node = getattr(bc, group)
            keys_fn = getattr(node, "keys", None)
            if not callable(keys_fn):
                continue
            keys = keys_fn()
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(keys, (list, tuple, set, type({}.keys()))):
            continue
        for key in list(keys)[:1000]:
            out.setdefault(str(key), []).append(str(group))
    return out


_FAMILY = {"pressure-far-field": "pressure_far_field", "pressure-farfield": "pressure_far_field",
           "velocity-inlet": "velocity_inlet", "pressure-outlet": "pressure_outlet",
           "wall": "wall", "symmetry": "symmetry"}


def resolve_zone_name(bc: Any, wanted: str, family: Optional[str] = None) -> Optional[str]:
    """Find the live zone that corresponds to a config name.

    Measured: config used the import-time ``origin-airfoil_te`` while the solver case exposed
    ``airfoil_upper``/``airfoil_lower``; ``bc.wall["origin-..."]`` then raised AttributeError. Exact match wins,
    then the ``origin-`` prefix is stripped, then case-insensitive, then a unique suffix match.
    """
    families = _zone_families(bc)
    if family:
        # prefer a zone that really belongs to the target family; an import-time origin-* name may be stale
        pool = [n for n, fams in families.items() if family in fams]
        for name in pool:
            if name == wanted:
                return name
        bare = str(wanted).lower().replace("origin-", "")
        for name in pool:
            if name.lower().replace("origin-", "") == bare:
                return name
        tail = [n for n in pool if n.lower().replace("origin-", "").endswith(bare)]
        if len(tail) == 1:
            return tail[0]
        return None
    if wanted in families:
        return wanted
    bare = str(wanted).lower().replace("origin-", "")
    for name in families:
        if name.lower() == str(wanted).lower():
            return name
    for name in families:
        if name.lower().replace("origin-", "") == bare:
            return name
    tail = [n for n in families if n.lower().replace("origin-", "").endswith(bare)]
    if len(tail) == 1:
        return tail[0]
    return None

def apply_boundary(sess: Any, zone: str, spec: Dict[str, Any],
                   known_type: Optional[str] = None) -> str:
    """Apply ``spec`` to ``zone`` on a live session; returns the applied type.

    Raises on an unsupported type, on a *silent* retype (type differs and the
    spec does not declare ``retype: true``), or on a failed *primary* setting -
    the caller decides whether that aborts the run (direct path) or fails the
    step (plan). ``known_type`` supplies the zone's current type when the caller
    already read it; otherwise it is read from the session.
    """
    btype = normalize_type(spec.get("type"))
    if btype not in SUPPORTED:
        raise ValueError(f"unsupported boundary type: {btype!r}")
    bc = sess.setup.boundary_conditions
    # the solver case may expose the post-import name (airfoil_te) instead of the config name
    family = _FAMILY.get(btype)
    live = (resolve_zone_name(bc, zone, family) or resolve_zone_name(bc, zone)
            or zone)
    current = known_type if known_type is not None else _current_zone_type(
        bc, live)
    _retype_gate(current, btype, live, spec)
    _ensure_type(bc, live, btype)
    zone = resolve_zone_name(bc, live, family) or live
    if btype in _FARFIELD:
        _farfield(bc.pressure_far_field[zone], spec)
    elif btype == "velocity-inlet":
        _velocity_inlet(bc.velocity_inlet[zone], spec)
    elif btype == "pressure-outlet":
        _pressure_outlet(bc.pressure_outlet[zone], spec)
    elif btype == "wall":
        _wall(bc.wall[zone], spec)
    # symmetry: assigning the type is the whole job
    return btype


def _ensure_type(bc: Any, zone: str, btype: str) -> None:
    """Best-effort zone-type assignment (a no-op when already correct).

    Deliberately not fatal: if the type is wrong the family access below
    (``bc.<family>[zone]``) raises, which is the real gate.
    """
    try:
        bc.set_zone_type(zone_list=[zone], new_type=btype)
    except Exception:  # noqa: BLE001
        pass


def _set(node: Any, value: Any) -> None:
    node.option = "value"
    node.value = float(value)


def _set_flow_direction(z: Any, direction: Any) -> None:
    """Write a configured flow direction into the live component list.

    2D solver meshes expose only two ``flow_direction`` components (the
    out-of-plane component does not exist).  Writing the third component of a
    3-vector such as ``[1, 0, 0]`` into a 2D pin therefore raises IndexError;
    the zero z-component is simply skipped for a 2D boundary.  A NON-zero
    component beyond the available dimensions is a real conflict (2D flow
    cannot carry out-of-plane velocity) and fails visibly instead of being
    silently dropped.  3D behaviour is unchanged (three components written).
    """
    components = list(direction or [])[:3]
    flow_direction = z.momentum.flow_direction
    available = 0
    for i, comp in enumerate(components):
        try:
            _set(flow_direction[i], comp)
            available += 1
        except IndexError:
            if float(comp) != 0.0:
                raise ValueError(
                    f"flow_direction component {i + 1} ({comp!r}) is not "
                    f"available on this boundary: mesh exposes {available} "
                    "direction component(s), so the flow has no out-of-plane "
                    "velocity component")
            logger.info("flow_direction[%d]=%r not present on this boundary "
                        "(2D mesh); zero component skipped", i, comp)


def _farfield(z: Any, spec: Dict[str, Any]) -> None:
    if spec.get("gauge_pressure") is not None:
        _set(z.momentum.gauge_pressure, spec["gauge_pressure"])
    mach = spec.get("mach", spec.get("mach_number"))
    if mach is not None:
        _set(z.momentum.mach_number, mach)
    d = spec.get("direction") or spec.get("flow_direction")
    if not d and spec.get("aoa_deg") is not None:
        # only an angle was given: rotate a declared freestream direction about a declared axis
        from cfdautopipe.vector import rotate_direction

        d = rotate_direction(spec.get("freestream_direction") or [1.0, 0.0, 0.0],
                             float(spec["aoa_deg"]),
                             spec.get("rotation_axis") or [0.0, 0.0, 1.0])
    if d:
        _set_flow_direction(z, d)
    if spec.get("temperature") is not None:
        try:
            z.thermal.temperature.value = float(spec["temperature"])
        except Exception:  # noqa: BLE001 - thermal is inactive when energy is off
            logger.info("farfield temperature skipped (thermal inactive)")
    if spec.get("turbulent_intensity") is not None:
        z.turbulence.turbulent_intensity = float(spec["turbulent_intensity"])


def _velocity_inlet(z: Any, spec: Dict[str, Any]) -> None:
    mag = spec.get("magnitude", spec.get("velocity"))
    if mag is not None:
        # momentum_10 exposes velocity_magnitude (there is NO `velocity`); pin
        # the method so the magnitude field is unambiguously the one set.
        # The method is DERIVED from whether a direction is supplied: with a
        # direction "Magnitude and Direction", without one "Magnitude, Normal
        # to Boundary". A bare "Magnitude" is rejected by Fluent 2025R1 (E2).
        z.momentum.velocity_specification_method = (
            "Magnitude and Direction" if spec.get("direction")
            else "Magnitude, Normal to Boundary")
        _set(z.momentum.velocity_magnitude, mag)
    d = spec.get("direction")
    if d:
        _set_flow_direction(z, d)
    if spec.get("initial_gauge_pressure") is not None:
        _set(z.momentum.initial_gauge_pressure, spec["initial_gauge_pressure"])
    # B8: inlet turbulence + temperature (probed 2025 R1 tree)
    if spec.get("turbulent_intensity") is not None:
        z.turbulence.turbulent_intensity = float(spec["turbulent_intensity"])
    if spec.get("turbulent_viscosity_ratio") is not None:
        z.turbulence.turbulent_viscosity_ratio = float(
            spec["turbulent_viscosity_ratio"])
    if spec.get("temperature") is not None:
        z.thermal.temperature.value = float(spec["temperature"])


def _pressure_outlet(z: Any, spec: Dict[str, Any]) -> None:
    g = spec.get("gauge_pressure")
    if g is not None:
        _set(z.momentum.gauge_pressure, g)
    # B8: backflow controls (probed 2025 R1 tree)
    if spec.get("prevent_reverse_flow") is not None:
        z.momentum.prevent_reverse_flow = bool(spec["prevent_reverse_flow"])
    if spec.get("backflow_turbulent_intensity") is not None:
        z.turbulence.backflow_turbulent_intensity = float(
            spec["backflow_turbulent_intensity"])
    if spec.get("backflow_turbulent_viscosity_ratio") is not None:
        z.turbulence.backflow_turbulent_viscosity_ratio = float(
            spec["backflow_turbulent_viscosity_ratio"])
    if spec.get("backflow_total_temperature") is not None:
        z.thermal.backflow_total_temperature.value = float(
            spec["backflow_total_temperature"])


def _wall(z: Any, spec: Dict[str, Any]) -> None:
    """Wall thermal is best-effort (knobs vary by version); motion defaults
    to stationary no-slip, which is the common case."""
    if spec.get("temperature") is not None:
        try:
            z.thermal.temperature.value = float(spec["temperature"])
        except Exception:  # noqa: BLE001
            pass
    if spec.get("heat_flux") is not None:
        try:
            z.thermal.heat_flux.value = float(spec["heat_flux"])
        except Exception:  # noqa: BLE001
            pass
