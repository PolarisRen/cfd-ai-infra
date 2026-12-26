"""Default 2D/3D field slices (velocity magnitude + pressure) sampled from the live solver.

What this module is
-------------------
``results.field_slices`` is an opt-out default: unless disabled, a finished
Fluent run samples

* ``dimension == "2d"`` -> one full-span ``xy_plane`` slice (normal ``z`` at z=0
  / the domain z-center) with variables ``velocity-magnitude`` + ``pressure``;
* ``dimension == "3d"`` -> three orthogonal mid-domain slices:
  ``x_mid`` (YZ plane at x=x_center), ``y_mid`` (ZX plane at y=y_center) and
  ``z_mid`` (XY plane at z=z_center), same default variables.

Coordinates come from the real Fluent session's boundary-surface vertices
(``bounds``); if those cannot be read the sampler records an explicit
``unavailable`` reason and never invents a center.  ``center`` may be
overridden in config (see :func:`normalize_slice_config`).

Truthfulness rules
------------------
* Plane surfaces are created in the live solver session (``plane_surface``
  settings API) and scalar values are read with PyFluent
  ``fields.field_data.get_field_data`` (element/face values at first, nodal
  fallback when the counts do not match the geometry).
* Values are aggregated by binning real face samples into a regular grid whose
  longest side is at most ``max_grid`` (hard cap 96).  Empty bins stay
  ``null``; no interpolation / filling is performed.  Per-variable ``min``,
  ``max``, ``mean`` are computed from the finite raw samples.
* A failed plane/field is stored with ``status: "unavailable"`` and a
  ``reason``; nothing is replaced by zero.  Sampling never fails the solve.
* PNG images are rendered from the binned grid (Pillow, optional) and stored
  with SHA-256 in ``<output_dir>/field_slices/``.  If Pillow is missing the
  data JSON is still written and ``png`` stays ``None``.
* The job-progress event/metrics payload contains only the bounded summary
  (metadata + stats + relative artefact refs), never the numeric grids.

Config (``results.field_slices``)::

    field_slices:
      enabled: true                 # default true; false turns sampling off
      variables: [velocity-magnitude, pressure]   # default; aliases from field_watch
      max_grid: 96                  # 8..96, longest grid side
      center: null                  # optional [x, y, z] override of auto center
      planes: null                  # optional explicit list overriding the default
      # - {id: wake_plane, axis: x, position: 1.5}   # axis x|y|z; position omitted = center
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import numbers
import os
import re
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from cfdautopipe.field_watch import WATCH_VARIABLE_ALIASES, WATCH_VARIABLES

logger = logging.getLogger("cfdautopipe.field_slices")

FIELD_SLICES_SCHEMA = "cfdautopipe.field_slices.v1"
FIELD_SLICES_SUFFIX = "_field_slices.json"
FIELD_SLICES_DIRNAME = "field_slices"
DEFAULT_SLICE_VARIABLES = ("velocity-magnitude", "pressure")
DEFAULT_MAX_GRID = 96
MAX_GRID_HARD_CAP = 96
MIN_MAX_GRID = 8
MAX_PLANES = 6
MAX_VARIABLES = 6
MAX_ERRORS = 40
MAX_COORD = 1.0e9
MAX_PNG_BYTES = 4 * 1024 * 1024
PLANE_KEYS = ("id", "axis", "position")
SLICE_CONFIG_KEYS = ("enabled", "variables", "max_grid", "center", "planes")
_SLICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
_AXIS_U = {"x": "y", "y": "x", "z": "x"}
_AXIS_V = {"x": "z", "y": "z", "z": "y"}
_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}
_PLANE_NAME = {"x": "yz", "y": "zx", "z": "xy"}
_FLUENT_METHOD = {"x": "yz-plane", "y": "zx-plane", "z": "xy-plane"}
_AXIS_ALIASES = {
    "x": "x", "yz": "x", "yz-plane": "x", "x-normal": "x",
    "y": "y", "zx": "y", "zx-plane": "y", "y-normal": "y",
    "z": "z", "xy": "z", "xy-plane": "z", "z-normal": "z",
}
_SURFACE_PREFIX = "cfa_s_"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _norm_dimension(dimension: Any) -> str:
    s = str(dimension or "3d").strip().lower()
    return "2d" if s == "2d" else "3d"


def _disabled_slice_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "variables": list(DEFAULT_SLICE_VARIABLES),
        "max_grid": DEFAULT_MAX_GRID,
        "center": None,
        "planes": None,
    }


def normalize_slice_config(raw: Any, *, dimension: str = "3d") -> dict[str, Any]:
    """Validate/normalize ``results.field_slices``; raise ``ValueError`` on bad input.

    ``None`` or an empty mapping yields the enabled default policy.  Use
    ``enabled: false`` to turn sampling off.
    """
    dim = _norm_dimension(dimension)
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ValueError("results.field_slices must be a mapping")
    unknown = sorted(str(k) for k in raw.keys() if str(k) not in SLICE_CONFIG_KEYS)
    if unknown:
        raise ValueError(
            "results.field_slices: unknown key(s) " + ", ".join(unknown)
            + " (supported: enabled, variables, max_grid, center, planes)")

    enabled_raw = raw.get("enabled", True)
    if not isinstance(enabled_raw, bool):
        raise ValueError("results.field_slices.enabled must be true or false")
    enabled = bool(enabled_raw)

    max_raw = raw.get("max_grid", DEFAULT_MAX_GRID)
    if isinstance(max_raw, bool) or not isinstance(max_raw, int):
        raise ValueError("results.field_slices.max_grid must be an integer")
    if max_raw < MIN_MAX_GRID or max_raw > MAX_GRID_HARD_CAP:
        raise ValueError(
            f"results.field_slices.max_grid must be between {MIN_MAX_GRID} and "
            f"{MAX_GRID_HARD_CAP} (JSON/UI size cap)")

    vars_raw = raw.get("variables", list(DEFAULT_SLICE_VARIABLES))
    if isinstance(vars_raw, (str, bytes)) or not isinstance(vars_raw, (list, tuple)):
        raise ValueError("results.field_slices.variables must be a list of variable names")
    variables: list[str] = []
    for item in vars_raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("results.field_slices.variables entries must be non-empty strings")
        key = item.strip().lower().replace("_", "-").replace(" ", "-")
        canon = WATCH_VARIABLE_ALIASES.get(key)
        if canon is None or canon not in WATCH_VARIABLES:
            raise ValueError(
                f"results.field_slices.variables: unsupported variable {item!r} "
                f"(supported: {', '.join(sorted(WATCH_VARIABLES))})")
        if canon == "z-velocity" and dim == "2d":
            raise ValueError("results.field_slices.variables: z-velocity is not available in a 2d case")
        if canon not in variables:
            variables.append(canon)
    if len(variables) > MAX_VARIABLES:
        raise ValueError(f"results.field_slices.variables: at most {MAX_VARIABLES} variables")
    if enabled and not variables:
        raise ValueError("results.field_slices.variables: at least one variable is required when enabled")

    center_raw = raw.get("center")
    center: Optional[list[float]] = None
    if center_raw is not None:
        if isinstance(center_raw, (str, bytes)) or not isinstance(center_raw, (list, tuple)) \
                or len(center_raw) != 3:
            raise ValueError("results.field_slices.center must be [x, y, z] or null")
        vals: list[float] = []
        for i, item in enumerate(center_raw):
            f = _finite(item)
            if f is None or abs(f) > MAX_COORD:
                raise ValueError(
                    f"results.field_slices.center[{i}] must be a finite number within ±{MAX_COORD:g}")
            vals.append(float(f))
        if dim == "2d" and vals[2] != 0.0:
            raise ValueError("results.field_slices.center z must be 0 in a 2d case")
        center = vals

    planes_raw = raw.get("planes")
    planes: Optional[list[dict[str, Any]]] = None
    if planes_raw is not None:
        if isinstance(planes_raw, (str, bytes)) or not isinstance(planes_raw, (list, tuple)):
            raise ValueError("results.field_slices.planes must be a list of {id?, axis, position?} mappings")
        if not planes_raw:
            raise ValueError("results.field_slices.planes: must contain at least one plane "
                             "(omit the key for the automatic default, or set enabled: false)")
        if len(planes_raw) > MAX_PLANES:
            raise ValueError(f"results.field_slices.planes: at most {MAX_PLANES} planes")
        planes = []
        seen: set[str] = set()
        for idx, item in enumerate(planes_raw):
            if not isinstance(item, Mapping):
                raise ValueError(f"results.field_slices.planes[{idx}] must be a mapping")
            extra = sorted(str(k) for k in item.keys() if str(k) not in PLANE_KEYS)
            if extra:
                raise ValueError(f"results.field_slices.planes[{idx}]: unknown key(s) {', '.join(extra)}")
            axis_raw = str(item.get("axis") or "").strip().lower()
            axis = _AXIS_ALIASES.get(axis_raw)
            if axis is None:
                raise ValueError(
                    f"results.field_slices.planes[{idx}].axis must be one of x, y, z "
                    "(or yz-plane / zx-plane / xy-plane)")
            if dim == "2d" and axis != "z":
                raise ValueError(
                    f"results.field_slices.planes[{idx}].axis must be z in a 2d case "
                    "(a full 2D field is an XY plane; other normals would only cut a line)")
            pid = item.get("id")
            if pid is None:
                base = f"{axis}_custom"
                cand = base if idx == 0 and base not in seen else f"{base}_{idx + 1}"
                pid = cand
            if not isinstance(pid, str) or not _SLICE_ID_RE.match(pid.strip()):
                raise ValueError(
                    f"results.field_slices.planes[{idx}].id must be 1-32 chars of letters, digits, "
                    "'_', '.', '-', starting with a letter or digit")
            pid = pid.strip()
            if pid.lower() in seen:
                raise ValueError(f"results.field_slices.planes[{idx}].id: duplicate id {pid!r}")
            seen.add(pid.lower())
            pos_raw = item.get("position")
            position: Optional[float] = None
            if pos_raw is not None:
                f = _finite(pos_raw)
                if f is None or abs(f) > MAX_COORD:
                    raise ValueError(
                        f"results.field_slices.planes[{idx}].position must be a finite number "
                        f"within ±{MAX_COORD:g}")
                if dim == "2d" and axis == "z" and float(f) != 0.0:
                    raise ValueError(
                        f"results.field_slices.planes[{idx}].position must be 0 for the XY plane in a 2d case")
                position = float(f)
            planes.append({"id": pid, "axis": axis, "position": position})
    return {
        "enabled": enabled,
        "variables": variables,
        "max_grid": int(max_raw),
        "center": center,
        "planes": planes,
    }


def slice_policy_name(config: Mapping[str, Any], dimension: str) -> str:
    if not config.get("enabled", True):
        return "disabled"
    if config.get("planes") is not None:
        return "custom_planes"
    return "default_2d_single_xy" if _norm_dimension(dimension) == "2d" else "default_3d_three_orthogonal"


def plane_surface_name_for_slice(slice_id: str) -> str:
    return (_SURFACE_PREFIX + re.sub(r"[^A-Za-z0-9_.-]", "_", str(slice_id)))[:64]


# ---------------------------------------------------------------------------
# PyFluent live-session helpers (imports happen lazily so offline tests work)
# ---------------------------------------------------------------------------
def _as_array(value: Any) -> Any:
    import numpy as np

    try:
        arr = np.asarray(value)
    except Exception:  # noqa: BLE001
        arr = np.asarray(value.tolist() if hasattr(value, "tolist") else value)
    return arr


def _surface_object(raw: Any, surface_name: str) -> Any:
    if isinstance(raw, Mapping):
        if surface_name in raw:
            return raw[surface_name]
        # enum-keyed payload for a single surface object
        for key in (getattr(raw, "keys", lambda: [])() or []):
            if str(getattr(key, "value", key)) == surface_name:
                return raw[key]
        if len(raw) == 1:
            only = next(iter(raw.values()))
            if not isinstance(only, Mapping):
                return only
        # The payload itself may be enum-keyed (SurfaceData-like mapping).
        return raw
    return raw


def _surface_attr(raw: Any, surface_name: str, names: Sequence[str]) -> Any:
    """Extract a SurfaceData field regardless of wrapper/mapping shape."""
    candidates = {re.sub(r"[^a-z]", "", n.lower()) for n in names}
    holder = _surface_object(raw, surface_name)
    # object attributes
    for name in names:
        if hasattr(holder, name) and not isinstance(holder, Mapping):
            val = getattr(holder, name)
            if val is not None:
                return val
    if isinstance(holder, Mapping):
        for key, val in holder.items():
            kname = re.sub(r"[^a-z]", "", str(getattr(key, "value", key)).lower())
            if kname in candidates and val is not None:
                return val
    # Object-style SurfaceData may be wrapped inside the dict even if the raw
    # mapping had a different key shape.
    if not isinstance(holder, Mapping):
        for name in names:
            if hasattr(holder, name):
                return getattr(holder, name)
    raise KeyError(
        f"surface data for {surface_name!r} has none of {list(names)} "
        f"(type={type(raw).__name__})")


def _coords_3d(arr: Any) -> Any:
    """Return an ``(N, 3)`` float ndarray or raise ValueError."""
    import numpy as np

    a = _as_array(arr)
    if a.dtype == object or a.dtype.kind not in "fiub":
        try:
            a = a.astype(float)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"non-numeric coordinates: {exc}") from exc
    a = np.asarray(a, dtype=float)
    if a.ndim == 1:
        if a.size == 0 or a.size % 3 != 0:
            raise ValueError(f"coordinates have {a.size} values, not a multiple of 3")
        a = a.reshape(-1, 3)
    elif a.ndim > 2:
        a = a.reshape(-1, 3)
    if a.ndim != 2 or a.shape[1] != 3:
        raise ValueError(f"coordinates have unexpected shape {a.shape}")
    if a.shape[0] == 0:
        raise ValueError("empty coordinate array")
    if not np.all(np.isfinite(a)):
        raise ValueError("non-finite coordinates in plane geometry")
    return a


def _flatten_scalar(arr: Any) -> Any:
    import numpy as np

    a = _as_array(arr)
    if a.dtype == object:
        try:
            a = a.astype(float)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"non-numeric scalar data: {exc}") from exc
    a = np.asarray(a, dtype=float).reshape(-1)
    if a.size == 0:
        raise ValueError("empty scalar array")
    return a


def _existing_names(coll: Any) -> set[str]:
    try:
        if hasattr(coll, "get_object_names"):
            return {str(n) for n in coll.get_object_names()}
        if hasattr(coll, "keys"):
            return {str(n) for n in coll.keys()}
    except Exception:  # noqa: BLE001
        pass
    return set()


def _ensure_plane_surface(sess: Any, sname: str, axis: str, position: float) -> None:
    """Create/reconfigure one Fluent plane surface for a slice."""
    try:
        ps = sess.settings.results.surfaces.plane_surface
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"PyFluent plane_surface settings API unavailable: {type(exc).__name__}: {exc}") from exc
    names = _existing_names(ps)
    if sname not in names:
        try:
            ps.create(sname)
        except Exception as exc:  # noqa: BLE001 - mapping fallback below
            create_exc = exc
        else:
            create_exc = None
    else:
        create_exc = None
    method = _FLUENT_METHOD[axis]
    errors: list[str] = []
    try:
        child = ps[sname]
        child.method = method
        setattr(child, axis, float(position))
        return
    except Exception as exc1:  # noqa: BLE001 - try the mapping setter used by older wrappers
        errors.append(f"attribute assignment: {type(exc1).__name__}: {exc1}")
    try:
        ps[sname] = {"method": method, axis: float(position), "bounded": False}
        return
    except Exception as exc2:  # noqa: BLE001
        errors.append(f"mapping assignment: {type(exc2).__name__}: {exc2}")
    detail = "; ".join(errors)
    if create_exc is not None:
        detail = f"create: {type(create_exc).__name__}: {create_exc}; " + detail
    raise RuntimeError(f"could not create Fluent plane surface {sname!r} ({method} {axis}={position}): {detail}")


def _session_bounds(sess: Any) -> tuple[dict[str, list[float]], list[str]]:
    """Read the domain bounding box from real boundary-surface vertices.

    Returns ``(bounds, warnings)``; raises RuntimeError when no real vertex data
    can be obtained.  Interior/cfa_* helper surfaces are skipped so the probe does
    not pull the whole volume mesh or our own slice surfaces.
    """
    import numpy as np

    fd = getattr(getattr(sess, "fields", None), "field_data", None)
    if fd is None:
        raise RuntimeError("session has no fields.field_data (PyFluent live session required)")
    try:
        from ansys.fluent.core.fields.field_data_interfaces import (
            SurfaceDataType, SurfaceFieldDataRequest,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"PyFluent SurfaceFieldDataRequest unavailable: {exc}") from exc
    try:
        raw_names = fd.surfaces()
        raw_names = raw_names() if callable(raw_names) else raw_names
        names = [str(n) for n in list(raw_names)]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"could not list Fluent surfaces for domain bounds: {type(exc).__name__}: {exc}") from exc
    if not names:
        raise RuntimeError("Fluent session reported no surfaces; domain bounds unavailable")
    filtered = [n for n in names
                if not n.lower().startswith("interior")
                and not n.lower().startswith(_SURFACE_PREFIX)
                and not n.lower().startswith("cfa_w_")]
    if not filtered:
        filtered = list(names)
    warnings: list[str] = []
    vertices: list[Any] = []
    batch_err: Optional[str] = None
    try:
        raw = fd.get_field_data(SurfaceFieldDataRequest(
            data_types=[SurfaceDataType.Vertices], surfaces=filtered))
        got = 0
        for sname in filtered:
            try:
                arr = _surface_attr(raw, sname, ("vertices", "Vertices"))
                vertices.append(_coords_3d(arr))
                got += 1
            except Exception:  # noqa: BLE001
                continue
        if got == 0:
            raise RuntimeError("batch returned no vertices")
    except Exception as exc:  # noqa: BLE001 - per-surface fallback
        batch_err = f"{type(exc).__name__}: {exc}"
        vertices = []
        for sname in filtered:
            try:
                raw = fd.get_field_data(SurfaceFieldDataRequest(
                    data_types=[SurfaceDataType.Vertices], surfaces=[sname]))
                arr = _surface_attr(raw, sname, ("vertices", "Vertices"))
                vertices.append(_coords_3d(arr))
            except Exception:  # noqa: BLE001
                continue
    if not vertices:
        raise RuntimeError(
            "could not read vertices of any boundary surface for domain bounds"
            + (f" (batch: {batch_err})" if batch_err else ""))
    allv = np.concatenate(vertices, axis=0)
    bounds: dict[str, list[float]] = {}
    for i, axis in enumerate(("x", "y", "z")):
        lo = float(np.min(allv[:, i]))
        hi = float(np.max(allv[:, i]))
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raise RuntimeError(f"non-finite domain bounds on axis {axis}")
        bounds[axis] = [lo, hi]
    if len(vertices) < len(filtered):
        warnings.append(
            f"bounds read from {len(vertices)}/{len(filtered)} boundary surfaces; "
            "unreadable surfaces skipped")
    return bounds, warnings


def _slices_from_config(config: Mapping[str, Any], dimension: str,
                        center: Any, bounds: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Turn normalized config + resolved center/bounds into concrete plane specs."""
    dim = _norm_dimension(dimension)
    explicit = config.get("planes")
    specs: list[dict[str, Any]] = []
    if explicit is not None:
        for item in explicit:
            axis = item["axis"]
            pos = item.get("position")
            if pos is None:
                if center is None:
                    raise RuntimeError(
                        f"slice {item['id']!r} has no position and no center is available")
                pos = float(center[_AXIS_INDEX[axis]])
            specs.append({"id": item["id"], "axis": axis, "position": float(pos),
                          "source": "config_plane"})
        return specs
    if dim == "2d":
        if center is None:
            raise RuntimeError("2D default slice needs a domain center or results.field_slices.center")
        z = float(center[2])
        if z != 0.0:
            # A 2D Fluent mesh lives at z=0; z-center from real bounds is 0.
            raise RuntimeError(f"2D default xy_plane requires z=0 center, got z={z!r}")
        return [{"id": "xy_plane", "axis": "z", "position": z, "source": "default_2d"}]
    if center is None:
        raise RuntimeError("3D default slices need a domain center or results.field_slices.center")
    return [
        {"id": "x_mid", "axis": "x", "position": float(center[0]), "source": "default_3d"},
        {"id": "y_mid", "axis": "y", "position": float(center[1]), "source": "default_3d"},
        {"id": "z_mid", "axis": "z", "position": float(center[2]), "source": "default_3d"},
    ]


def _grid_dims(span_u: float, span_v: float, max_grid: int,
               n_samples: Optional[int] = None) -> tuple[int, int]:
    """Longest side <= max_grid, aspect preserved, each side >= 4.

    When real face samples are sparse the grid is reduced so the bin count
    does not exceed the sample count; otherwise most bins would be empty and
    the PNG would look like a grid of holes.  Empty bins still stay null.
    """
    mg = max(MIN_MAX_GRID, min(MAX_GRID_HARD_CAP, int(max_grid)))
    if span_u <= 0.0 or span_v <= 0.0:
        raise ValueError("plane sample footprint is degenerate (zero u/v extent)")
    ratio = span_v / span_u
    if ratio >= 1.0:
        ny = mg
        nx = max(4, min(mg, int(round(mg / ratio))))
    else:
        nx = mg
        ny = max(4, min(mg, int(round(mg * ratio))))
    # Keep on average at least ~4 real samples per bin when data is sparse;
    # this avoids a visually misleading grid of white holes while staying a
    # pure bin-mean downsampling of real samples (no interpolation).
    target_bins = (max(16, int(n_samples) // 4)
                   if n_samples is not None and n_samples > 0 else None)
    if target_bins is not None and nx * ny > target_bins:
        scale = math.sqrt(float(target_bins) / float(nx * ny))
        nx = max(4, int(math.floor(nx * scale)))
        ny = max(4, int(math.floor(ny * scale)))
        while nx * ny > target_bins and (nx > 4 or ny > 4):
            if nx >= ny and nx > 4:
                nx -= 1
            elif ny > 4:
                ny -= 1
            else:
                break
    return max(4, min(mg, nx)), max(4, min(mg, ny))


def _read_scalar_on_plane(fd: Any, sname: str, field_name: str, *, node_value: bool,
                          expected: int) -> Any:
    from ansys.fluent.core.fields.field_data_interfaces import ScalarFieldDataRequest

    raw = fd.get_field_data(ScalarFieldDataRequest(
        field_name=field_name, surfaces=[sname], node_value=bool(node_value),
        boundary_value=True))
    if isinstance(raw, Mapping):
        if sname in raw:
            payload = raw[sname]
        elif len(raw) == 1:
            payload = next(iter(raw.values()))
        else:
            raise RuntimeError(f"field {field_name!r} response has no entry for {sname!r}")
    else:
        payload = raw
    vals = _flatten_scalar(payload)
    if vals.size != expected:
        raise RuntimeError(
            f"field {field_name!r} returned {int(vals.size)} samples for {expected} "
            f"{'nodes' if node_value else 'faces'} on {sname!r}")
    return vals


def _read_var_arrays(fd: Any, sname: str, var: str, *, node_value: bool,
                     expected: int, dimension: str) -> Any:
    spec = WATCH_VARIABLES.get(var)
    if spec is None:
        raise RuntimeError(f"unsupported slice variable {var!r}")
    import numpy as np

    if spec["kind"] == "direct":
        return _read_scalar_on_plane(fd, sname, spec["fields"][0],
                                     node_value=node_value, expected=expected)
    if spec["kind"] == "magnitude":
        # Prefer Fluent's own velocity-magnitude scalar when available.
        try:
            return _read_scalar_on_plane(fd, sname, "velocity-magnitude",
                                         node_value=node_value, expected=expected)
        except Exception:  # noqa: BLE001 - derive from real velocity components
            pass
        comps = [c for c in spec["components"]
                 if not (dimension == "2d" and c == "z-velocity")]
        total = np.zeros(expected, dtype=float)
        for comp in comps:
            arr = _read_scalar_on_plane(fd, sname, comp, node_value=node_value,
                                        expected=expected)
            total = total + arr * arr
        out = np.sqrt(total)
        return out
    if spec["kind"] == "vorticity":
        errs: list[str] = []
        for direct in spec.get("fields", ["vorticity-magnitude"]):
            try:
                return _read_scalar_on_plane(fd, sname, direct,
                                             node_value=node_value, expected=expected)
            except Exception as exc:  # noqa: BLE001
                errs.append(f"{direct}: {exc}")
        comps = (["vorticity-z"] if dimension == "2d"
                 else ["vorticity-x", "vorticity-y", "vorticity-z"])
        total = np.zeros(expected, dtype=float)
        try:
            for comp in comps:
                arr = _read_scalar_on_plane(fd, sname, comp, node_value=node_value,
                                            expected=expected)
                total = total + arr * arr
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"vorticity-magnitude unavailable (direct: {'; '.join(errs)}; "
                f"components {comps}: {exc})") from exc
        return np.sqrt(total)
    raise RuntimeError(f"unsupported slice variable kind {spec.get('kind')!r}")


def _render_png(grid_2d: Any, path: Path, *, title: str, unit: str,
                vmin: float, vmax: float) -> dict[str, Any]:
    """Render one grid (row 0 = vmin) to PNG with a color scale; return metadata."""
    import numpy as np

    try:
        from PIL import Image, ImageDraw
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Pillow unavailable; PNG not rendered: {type(exc).__name__}: {exc}") from exc
    g = np.asarray(grid_2d, dtype=float)
    if g.ndim != 2 or g.shape[0] < 2 or g.shape[1] < 2:
        raise ValueError(f"invalid grid shape for PNG: {g.shape}")
    finite = np.isfinite(g)
    if not np.any(finite):
        raise ValueError("grid has no finite values for PNG")
    if not (math.isfinite(vmin) and math.isfinite(vmax)):
        vmin = float(np.nanmin(g))
        vmax = float(np.nanmax(g))
    span = vmax - vmin
    norm = np.zeros_like(g, dtype=float)
    norm[finite] = 0.0 if span <= 0.0 else np.clip((g[finite] - vmin) / span, 0.0, 1.0)
    # Blue -> cyan -> green -> yellow -> red (no external colormap dependency).
    stops = np.array([[0.20, 0.22, 0.70], [0.10, 0.62, 0.86],
                      [0.15, 0.78, 0.42], [0.98, 0.82, 0.12],
                      [0.84, 0.12, 0.10]], dtype=float)
    pos = norm * (len(stops) - 1)
    lo = np.floor(pos).astype(int)
    lo = np.clip(lo, 0, len(stops) - 2)
    frac = (pos - lo)[..., None]
    rgb = stops[lo] * (1.0 - frac) + stops[lo + 1] * frac
    rgb = np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)
    rgba = np.zeros((g.shape[0], g.shape[1], 4), dtype=np.uint8)
    rgba[..., :3] = rgb
    rgba[..., 3] = np.where(finite, 255, 0)
    # numpy rows are top-down; grid row 0 is vmin, so flip vertically for display.
    rgba = np.flipud(rgba)
    grid_img = Image.fromarray(rgba, mode="RGBA")
    target_w = 420
    target_h = max(120, min(420, int(round(target_w * g.shape[0] / g.shape[1]))))
    img = grid_img.resize((target_w, target_h), resample=Image.NEAREST)
    # White background + colorbar + title strip.
    pad_top, pad_side, bar_w, bar_gap = 30, 10, 14, 8
    bar_x = pad_side + target_w + bar_gap
    vmax_label = f"{vmax:.4g}"
    vmin_label = f"{vmin:.4g}"
    # Reserve enough right margin that scientific-notation color-scale labels
    # (e.g. 5.784e+04) are never clipped by the canvas edge.
    _probe = ImageDraw.Draw(Image.new("RGB", (1, 1), (255, 255, 255)))
    label_w = max(24, int(math.ceil(max(
        _probe.textlength(vmax_label), _probe.textlength(vmin_label)))) + 6)
    canvas_w = bar_x + bar_w + label_w
    canvas_h = target_h + pad_top + 12
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (255, 255, 255, 255))
    # Draw opaque background behind data so NaN bins read white, not transparent.
    bg = Image.new("RGBA", (target_w, target_h), (255, 255, 255, 255))
    img = Image.alpha_composite(bg, img)
    canvas.paste(img, (pad_side, pad_top))
    # Vertical colorbar (top = vmax, bottom = vmin).
    bar = np.zeros((target_h, bar_w, 3), dtype=np.uint8)
    ramp = np.linspace(1.0, 0.0, target_h)
    bpos = ramp * (len(stops) - 1)
    blo = np.clip(np.floor(bpos).astype(int), 0, len(stops) - 2)
    bfrac = (bpos - blo)[:, None]
    bar_rgb = stops[blo] * (1.0 - bfrac) + stops[blo + 1] * bfrac
    bar[:] = np.clip(np.round(bar_rgb[:, None, :] * 255.0), 0, 255).astype(np.uint8)
    canvas.paste(Image.fromarray(bar, mode="RGB"), (bar_x, pad_top))
    draw = ImageDraw.Draw(canvas)
    draw.text((pad_side, 6), f"{title}  [{unit}]  min={vmin:.6g} max={vmax:.6g}",
              fill=(20, 20, 20, 255))
    draw.text((bar_x + bar_w + 3, pad_top - 14), vmax_label,
              fill=(20, 20, 20, 255))
    draw.text((bar_x + bar_w + 3, pad_top + target_h - 2), vmin_label,
              fill=(20, 20, 20, 255))
    if img.getbbox() is None:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # Write PNG into the tmp path explicitly (Pillow uses the suffix only if format is None).
    canvas.convert("RGB").save(tmp, format="PNG", optimize=True)
    if tmp.stat().st_size > MAX_PNG_BYTES:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"rendered PNG exceeds {MAX_PNG_BYTES} bytes")
    os.replace(tmp, path)
    raw = path.read_bytes()
    return {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def _slice_doc_stub(*, slice_id: str, spec: Mapping[str, Any],
                    config: Mapping[str, Any]) -> dict[str, Any]:
    axis = spec["axis"]
    return {
        "id": slice_id,
        "axis": axis,
        "normal": [1.0 if axis == a else 0.0 for a in ("x", "y", "z")],
        "position": float(spec["position"]),
        "plane": _PLANE_NAME[axis],
        "axes": {"u": _AXIS_U[axis], "v": _AXIS_V[axis], "normal": axis},
        "unit": "m",
        "bounds": None,
        "nx": None,
        "ny": None,
        "grid": None,
        "variables": {},
        "surface": plane_surface_name_for_slice(slice_id),
        "sampling_source": "pyfluent.fields.field_data.plane_surface_or_interior",
        "status": "unavailable",
        "reason": None,
        "sample_count": 0,
        "binned_count": 0,
        "warnings": [],
    }


def _unavailable_doc(*, dimension: str, config: Mapping[str, Any],
                     step: Any, time_s: Any, iteration: Any,
                     errors: list[dict[str, Any]],
                     center: Any = None, center_source: Optional[str] = None,
                     bounds: Any = None, sampled_at: Optional[str] = None) -> dict[str, Any]:
    variables = list(config.get("variables") or DEFAULT_SLICE_VARIABLES)
    return {
        "schema": FIELD_SLICES_SCHEMA,
        "dimension": _norm_dimension(dimension),
        "policy": slice_policy_name(config, dimension),
        "status": "unavailable",
        "variables": variables,
        "units": {v: WATCH_VARIABLES[v]["unit"] for v in variables if v in WATCH_VARIABLES},
        "max_grid": int(config.get("max_grid") or DEFAULT_MAX_GRID),
        "center": [float(c) for c in center] if isinstance(center, Sequence) and not isinstance(center, (str, bytes)) and len(center) == 3 else None,
        "center_source": center_source,
        "bounds": bounds,
        "surface_unit": "m",
        "grid_cap": MAX_GRID_HARD_CAP,
        "step": step if isinstance(step, int) and not isinstance(step, bool) else None,
        "time_s": _finite(time_s),
        "iteration": iteration if isinstance(iteration, int) and not isinstance(iteration, bool) else None,
        "sampled_at": sampled_at or _now_iso(),
        "sampling_source": "pyfluent.fields.field_data.plane_surface_or_interior",
        "slices": [],
        "errors": errors[:MAX_ERRORS],
        "note": ("real live Fluent plane-surface samples binned onto a bounded regular grid; "
                 "empty bins and failed reads stay null/unavailable and are never replaced by 0"),
    }


def sample_field_slices(sess: Any, *, dimension: str = "3d",
                        variables: Sequence[str] = DEFAULT_SLICE_VARIABLES,
                        max_grid: int = DEFAULT_MAX_GRID,
                        center: Optional[Sequence[float]] = None,
                        planes: Optional[Sequence[Mapping[str, Any]]] = None,
                        step: Any = None, time_s: Any = None,
                        iteration: Any = None) -> dict[str, Any]:
    """Sample default/configured slices from a live PyFluent session.

    Returns the full JSON-ready document.  Per-slice failures are recorded on
    that slice (``status='unavailable'`` + ``reason``); this function does not
    raise for unavailable solver data.
    """
    import numpy as np

    dim = _norm_dimension(dimension)
    cfg_norm = normalize_slice_config(
        {"enabled": True, "variables": list(variables), "max_grid": int(max_grid),
         "center": list(center) if center is not None else None,
         "planes": list(planes) if planes is not None else None},
        dimension=dim)
    vars_ = list(cfg_norm["variables"])
    units = {v: WATCH_VARIABLES[v]["unit"] for v in vars_}
    errors: list[dict[str, Any]] = []
    bounds: Optional[dict[str, list[float]]] = None
    center_vals: Optional[list[float]] = None
    center_source: Optional[str] = None

    if cfg_norm["center"] is not None:
        center_vals = [float(x) for x in cfg_norm["center"]]
        center_source = "config"
    else:
        try:
            bounds, bwarn = _session_bounds(sess)
            for w in bwarn:
                errors.append({"stage": "domain_bounds", "slice": None, "error": str(w)[:400]})
            center_vals = [
                float((bounds[a][0] + bounds[a][1]) / 2.0) for a in ("x", "y", "z")
            ]
            if dim == "2d":
                center_vals[2] = 0.0 if bounds["z"][0] == bounds["z"][1] == 0.0 else center_vals[2]
            center_source = "fluent_surface_bounds"
        except Exception as exc:  # noqa: BLE001
            errors.append({"stage": "domain_bounds", "slice": None,
                           "error": f"{type(exc).__name__}: {exc}"[:400]})
    try:
        specs = _slices_from_config(cfg_norm, dim, center_vals, bounds)
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"[:400]
        errors.append({"stage": "plane_planning", "slice": None, "error": msg})
        doc = _unavailable_doc(dimension=dim, config=cfg_norm, step=step, time_s=time_s,
                               iteration=iteration, errors=errors, center=center_vals,
                               center_source=center_source, bounds=bounds)
        return doc

    doc = _unavailable_doc(dimension=dim, config=cfg_norm, step=step, time_s=time_s,
                           iteration=iteration, errors=errors, center=center_vals,
                           center_source=center_source, bounds=bounds)
    fd = getattr(getattr(sess, "fields", None), "field_data", None)
    if fd is None:
        errors.append({"stage": "field_data", "slice": None,
                       "error": "session has no fields.field_data (PyFluent live session required)"})
        for spec in specs:
            stub = _slice_doc_stub(slice_id=spec["id"], spec=spec, config=cfg_norm)
            stub["reason"] = "session has no fields.field_data"
            doc["slices"].append(stub)
        return doc

    for spec in specs:
        sid = spec["id"]
        axis = spec["axis"]
        pos = float(spec["position"])
        sname = plane_surface_name_for_slice(sid)
        use_interior = False
        if dim == "2d" and axis == "z" and pos == 0.0:
            # Fluent 2025 R1 solver sessions do not expose plane-surface
            # creation in 2D ("results/surfaces/plane-surface object is not
            # active").  In 2D the solver's own interior surface covers the
            # full fluid mesh (faces + vertices over the whole domain), so it
            # is sampled directly.  If none exists we still try plane_surface
            # (newer/3D-like sessions may allow it) and otherwise fail closed.
            try:
                raw_names = fd.surfaces()
                raw_names = raw_names() if callable(raw_names) else raw_names
                interior = [str(n) for n in list(raw_names)
                            if str(n).lower().startswith("interior")
                            and not str(n).lower().startswith(_SURFACE_PREFIX)]
                if interior:
                    sname = interior[0]
                    use_interior = True
            except Exception:  # noqa: BLE001 - fall back to plane_surface attempt
                use_interior = False
        sl = _slice_doc_stub(slice_id=sid, spec=spec, config=cfg_norm)
        try:
            if not use_interior:
                _ensure_plane_surface(sess, sname, axis, pos)
            else:
                sl["surface_kind"] = "interior_surface"
                sl["sampling_source"] = "pyfluent.fields.field_data.interior_surface"
            # --- geometry: prefer face centroids (element values), fallback nodes.
            mode = "face"
            try:
                from ansys.fluent.core.fields.field_data_interfaces import (
                    SurfaceDataType, SurfaceFieldDataRequest,
                )
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"PyFluent SurfaceFieldDataRequest unavailable: {exc}") from exc
            coords = None
            geom_err: Optional[str] = None
            try:
                raw_geom = fd.get_field_data(SurfaceFieldDataRequest(
                    data_types=[SurfaceDataType.FacesCentroid], surfaces=[sname]))
                arr = _surface_attr(raw_geom, sname,
                                    ("face_centroids", "face-centroids", "FacesCentroid",
                                     "faces_centroid", "centroids", "centroid"))
                coords = _coords_3d(arr)
            except Exception as exc:  # noqa: BLE001
                geom_err = f"{type(exc).__name__}: {exc}"
            node_value = False
            if coords is None:
                mode = "node"
                try:
                    raw_geom = fd.get_field_data(SurfaceFieldDataRequest(
                        data_types=[SurfaceDataType.Vertices], surfaces=[sname]))
                    arr = _surface_attr(raw_geom, sname, ("vertices", "Vertices"))
                    coords = _coords_3d(arr)
                except Exception as exc2:  # noqa: BLE001
                    raise RuntimeError(
                        f"could not read {sname!r} plane sample coordinates "
                        f"(faces: {geom_err}; nodes: {type(exc2).__name__}: {exc2})") from exc2
                node_value = True
            n_samples = int(coords.shape[0])

            # --- values per requested variable (face/element mode first).
            raw_arrays: dict[str, Any] = {}
            var_errors: dict[str, str] = {}
            for var in vars_:
                try:
                    raw_arrays[var] = _read_var_arrays(
                        fd, sname, var, node_value=node_value,
                        expected=n_samples, dimension=dim)
                except Exception as exc:  # noqa: BLE001
                    err = f"{type(exc).__name__}: {exc}"
                    if mode == "face":
                        # Try nodal fallback for this variable only.
                        try:
                            from ansys.fluent.core.fields.field_data_interfaces import (
                                SurfaceDataType, SurfaceFieldDataRequest,
                            )
                            raw_v = fd.get_field_data(SurfaceFieldDataRequest(
                                data_types=[SurfaceDataType.Vertices], surfaces=[sname]))
                            var_arr = _surface_attr(raw_v, sname, ("vertices", "Vertices"))
                            vcoords = _coords_3d(var_arr)
                            vals = _read_var_arrays(fd, sname, var, node_value=True,
                                                    expected=int(vcoords.shape[0]), dimension=dim)
                            # If all variables fall back to nodes, coordinates must be nodes;
                            # for a per-variable fallback keep its own coordinates in raw_arrays.
                            raw_arrays[var] = vals
                            var_errors[var] = f"__NODE_COORDS__{int(vcoords.shape[0])}"
                            continue
                        except Exception as exc2:  # noqa: BLE001
                            err = f"{err}; nodal fallback: {type(exc2).__name__}: {exc2}"
                    var_errors[var] = err
            # Resolve mixed per-variable fallbacks: simplest honest route is to
            # keep single coordinate set per slice; if any var required nodes and
            # counts differ, re-read geometry as nodes for the whole slice.
            if any(str(e).startswith("__NODE_COORDS__") for e in var_errors.values()):
                modes = {v: ("node" if str(var_errors.get(v, "")).startswith("__NODE_COORDS__") else mode)
                         for v in raw_arrays}
                if len(set(modes.values())) > 1 or mode != "node":
                    # Re-read all variables in node mode for consistent geometry.
                    try:
                        raw_v = fd.get_field_data(SurfaceFieldDataRequest(
                            data_types=[SurfaceDataType.Vertices], surfaces=[sname]))
                        vcoords = _coords_3d(_surface_attr(raw_v, sname, ("vertices", "Vertices")))
                        if not any(str(e).startswith("__NODE_COORDS__") for e in var_errors.values()):
                            raise RuntimeError("no node fallback needed")
                        # Recompute every variable at nodes; failures are recorded per variable.
                        new_arrays: dict[str, Any] = {}
                        new_errors: dict[str, str] = {}
                        for var in vars_:
                            try:
                                new_arrays[var] = _read_var_arrays(
                                    fd, sname, var, node_value=True,
                                    expected=int(vcoords.shape[0]), dimension=dim)
                            except Exception as exc3:  # noqa: BLE001
                                new_errors[var] = f"{type(exc3).__name__}: {exc3}"
                        coords = vcoords
                        node_value = True
                        raw_arrays = new_arrays
                        var_errors = new_errors
                    except Exception as exc4:  # noqa: BLE001
                        errors.append({"stage": "field_data", "slice": sid,
                                       "error": f"node fallback failed: {type(exc4).__name__}: {exc4}"[:400]})
            for var in list(var_errors):
                if str(var_errors[var]).startswith("__NODE_COORDS__"):
                    # Node fallback succeeded but slice coords stayed mixed: mark
                    # the variable unavailable rather than mixing coordinate sets.
                    var_errors[var] = "node fallback required a different coordinate set"
                    raw_arrays.pop(var, None)
                if var in var_errors:
                    errors.append({"stage": "scalar_field", "slice": sid, "variable": var,
                                   "error": str(var_errors[var])[:400]})

            iu, iv = _AXIS_INDEX[_AXIS_U[axis]], _AXIS_INDEX[_AXIS_V[axis]]
            u = coords[:, iu]
            v = coords[:, iv]
            umin, umax = float(np.min(u)), float(np.max(u))
            vmin, vmax = float(np.min(v)), float(np.max(v))
            nx, ny = _grid_dims(umax - umin, vmax - vmin, cfg_norm["max_grid"],
                                n_samples)
            eps_u = (umax - umin) * 1e-12 + 1e-300
            eps_v = (vmax - vmin) * 1e-12 + 1e-300
            ix = np.floor((u - umin) / (umax - umin + eps_u) * nx).astype(int)
            iy = np.floor((v - vmin) / (vmax - vmin + eps_v) * ny).astype(int)
            ix = np.clip(ix, 0, nx - 1)
            iy = np.clip(iy, 0, ny - 1)
            bins = iy * nx + ix
            sl["bounds"] = {"u": [umin, umax], "v": [vmin, vmax]}
            sl["nx"], sl["ny"] = int(nx), int(ny)
            uc = [umin + (i + 0.5) * (umax - umin) / nx for i in range(nx)]
            vc = [vmin + (j + 0.5) * (vmax - vmin) / ny for j in range(ny)]
            sl["grid"] = {"u": [float(x) for x in uc], "v": [float(x) for x in vc],
                          "layout": "values[j][i]: j indexes v (v_min at j=0), i indexes u (u_min at i=0)"}
            sl["sample_count"] = n_samples
            sl["geometry_mode"] = "faces_centroid" if mode == "face" and not node_value else "vertices"
            sl["surface"] = sname
            sl["warnings"] = sl.get("warnings") or []
            ok_vars: list[str] = []
            for var in vars_:
                vals = raw_arrays.get(var)
                if vals is None:
                    unit = units.get(var)
                    sl["variables"][var] = {
                        "unit": unit, "available": False, "values": None,
                        "min": None, "max": None, "mean": None,
                        "sample_count": 0, "binned_count": 0,
                        "reason": var_errors.get(var, "variable unavailable"),
                    }
                    continue
                arr = np.asarray(vals, dtype=float)
                if arr.size != n_samples:
                    errors.append({"stage": "binning", "slice": sid, "variable": var,
                                   "error": f"sample count {arr.size} != geometry count {n_samples}"[:400]})
                    sl["variables"][var] = {
                        "unit": units.get(var), "available": False, "values": None,
                        "min": None, "max": None, "mean": None,
                        "sample_count": 0, "binned_count": 0,
                        "reason": "sample count mismatch",
                    }
                    continue
                finite = np.isfinite(arr)
                n_finite = int(np.count_nonzero(finite))
                if n_finite == 0:
                    sl["variables"][var] = {
                        "unit": units.get(var), "available": False, "values": None,
                        "min": None, "max": None, "mean": None,
                        "sample_count": int(arr.size), "binned_count": 0,
                        "reason": "all sampled values are non-finite",
                    }
                    continue
                sums = np.bincount(bins[finite], weights=arr[finite],
                                   minlength=nx * ny).astype(float)
                counts = np.bincount(bins[finite], minlength=nx * ny).astype(int)
                grid = np.full(nx * ny, np.nan, dtype=float)
                nz = counts > 0
                grid[nz] = sums[nz] / counts[nz]
                grid2 = grid.reshape(ny, nx)
                values_out: list[list[Optional[float]]] = []
                for j in range(ny):
                    row: list[Optional[float]] = []
                    for i in range(nx):
                        val = grid2[j, i]
                        row.append(round(float(val), 9) if math.isfinite(float(val)) else None)
                    values_out.append(row)
                fvals = arr[finite]
                sl["variables"][var] = {
                    "unit": units.get(var), "available": True, "values": values_out,
                    "min": float(np.min(fvals)), "max": float(np.max(fvals)),
                    "mean": float(np.mean(fvals)),
                    "sample_count": int(arr.size), "binned_count": int(np.count_nonzero(nz)),
                    "nonfinite_count": int(arr.size - n_finite),
                    "aggregation": "mean of real finite face/node samples in each bin",
                }
                ok_vars.append(var)
            total_bins = nx * ny
            per_var_bins = [int((sl["variables"][v].get("binned_count") or 0))
                            for v in ok_vars]
            sl["binned_count"] = int(max(per_var_bins) if per_var_bins else 0)
            # PNG per available variable is rendered later by the recorder (keeps
            # this sampler pure/injectable); status reflects honest availability.
            if ok_vars and len(ok_vars) == len(vars_):
                sl["status"] = "ok"
                sl["reason"] = None
            elif ok_vars:
                sl["status"] = "partial"
                missing = [v for v in vars_ if v not in ok_vars]
                sl["reason"] = "missing variables: " + ", ".join(missing)
            else:
                sl["status"] = "unavailable"
                sl["reason"] = "no requested variable could be sampled on this plane"
            sl["_empty_bins"] = int(max(total_bins - sl["binned_count"], 0))
        except Exception as exc:  # noqa: BLE001
            sl["status"] = "unavailable"
            sl["reason"] = f"{type(exc).__name__}: {exc}"[:400]
            errors.append({"stage": "plane", "slice": sid,
                           "error": sp_safe(sl["reason"])})
        doc["slices"].append(sl)

    statuses = [s.get("status") for s in doc["slices"]]
    if statuses and all(s == "ok" for s in statuses):
        doc["status"] = "sampled"
    elif any(s in ("ok", "partial") for s in statuses):
        doc["status"] = "partial"
    else:
        doc["status"] = "unavailable"
    doc["errors"] = errors[:MAX_ERRORS]
    return doc


def sp_safe(text: Any, limit: int = 400) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()[:limit] or "field slice unavailable"


# ---------------------------------------------------------------------------
# PNG rendering + public summaries
# ---------------------------------------------------------------------------
def _safe_name(value: Any, limit: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]", "_", str(value or "run")).strip("._-")
    return (s or "run")[:limit]


def render_doc_pngs(doc: dict[str, Any], out_dir: Path, name: str) -> list[Path]:
    """Render PNGs for all available slice/variables in ``doc``; attach metadata."""
    written: list[Path] = []
    base = _safe_name(name)
    for sl in doc.get("slices") or []:
        if not isinstance(sl, dict):
            continue
        sid = _safe_name(sl.get("id"), 32)
        for var, vinfo in (sl.get("variables") or {}).items():
            if not isinstance(vinfo, dict) or not vinfo.get("available"):
                if isinstance(vinfo, dict):
                    vinfo["png"] = None
                continue
            vals = vinfo.get("values")
            if not isinstance(vals, list) or not vals:
                vinfo["png"] = None
                vinfo.setdefault("png_reason", "no grid values")
                continue
            try:
                import numpy as np

                g = np.full((len(vals), len(vals[0])), np.nan, dtype=float)
                for j, row in enumerate(vals):
                    for i, x in enumerate(row):
                        if x is not None:
                            g[j, i] = float(x)
                png_name = f"{base}_{sid}_{_safe_name(var, 32)}.png"
                p = out_dir / FIELD_SLICES_DIRNAME / png_name
                meta = _render_png(g, p, title=f"{sid} / {var}",
                                   unit=str(vinfo.get("unit") or ""),
                                   vmin=float(vinfo.get("min")),
                                   vmax=float(vinfo.get("max")))
                vinfo["png"] = {"file": f"{FIELD_SLICES_DIRNAME}/{meta['file']}",
                                "sha256": meta["sha256"], "bytes": meta["bytes"]}
                written.append(p)
            except Exception as exc:  # noqa: BLE001 - PNG is optional, data stays truthful
                vinfo["png"] = None
                vinfo["png_reason"] = f"{type(exc).__name__}: {exc}"[:240]
    return written


def doc_png_paths(doc: Mapping[str, Any], out_dir: Path) -> list[Path]:
    out: list[Path] = []
    root = Path(out_dir)
    for sl in doc.get("slices") or []:
        if not isinstance(sl, Mapping):
            continue
        for vinfo in (sl.get("variables") or {}).values():
            if not isinstance(vinfo, Mapping):
                continue
            png = vinfo.get("png")
            if not isinstance(png, Mapping):
                continue
            rel = str(png.get("file") or "")
            if not rel:
                continue
            p = (root / rel).resolve()
            try:
                p.relative_to(root.resolve())
            except Exception:  # noqa: BLE001
                continue
            if p.is_file() and not p.is_symlink():
                out.append(p)
    return out


def slices_public_summary(doc: Any) -> dict[str, Any]:
    """Bounded metadata/stats summary (no numeric grids, no absolute paths)."""
    if not isinstance(doc, Mapping):
        return {"available": False, "status": "unavailable", "slices": [],
                "errors": [{"stage": "summary", "error": "no field-slices artifact"}]}
    slices_out: list[dict[str, Any]] = []
    any_ok = False
    for sl in (doc.get("slices") or [])[:MAX_PLANES]:
        if not isinstance(sl, Mapping):
            continue
        status = str(sl.get("status") or "unavailable")
        if status in ("ok", "partial"):
            any_ok = True
        vars_out: dict[str, Any] = {}
        for var, vinfo in list((sl.get("variables") or {}).items())[:MAX_VARIABLES]:
            if not isinstance(vinfo, Mapping):
                continue
            png = vinfo.get("png")
            png_out = None
            if isinstance(png, Mapping):
                rel = str(png.get("file") or "")
                png_out = {
                    "file": rel[:160] if rel else None,
                    "sha256": png.get("sha256") if isinstance(png.get("sha256"), str) else None,
                    "bytes": png.get("bytes") if isinstance(png.get("bytes"), int) else None,
                }
            entry: dict[str, Any] = {
                "unit": vinfo.get("unit"),
                "available": bool(vinfo.get("available")),
                "min": _finite(vinfo.get("min")),
                "max": _finite(vinfo.get("max")),
                "mean": _finite(vinfo.get("mean")),
                "sample_count": vinfo.get("sample_count") if isinstance(vinfo.get("sample_count"), int) else None,
                "binned_count": vinfo.get("binned_count") if isinstance(vinfo.get("binned_count"), int) else None,
                "png": png_out,
            }
            if vinfo.get("reason"):
                entry["reason"] = sp_safe(vinfo.get("reason"), 240)
            if vinfo.get("png_reason"):
                entry["png_reason"] = sp_safe(vinfo.get("png_reason"), 240)
            vars_out[str(var)[:80]] = entry
        bounds_out = None
        b = sl.get("bounds")
        if isinstance(b, Mapping):
            bounds_out = {}
            for k in ("u", "v"):
                pair = b.get(k)
                if isinstance(pair, (list, tuple)) and len(pair) == 2 \
                        and _finite(pair[0]) is not None and _finite(pair[1]) is not None:
                    bounds_out[k] = [float(pair[0]), float(pair[1])]
        item: dict[str, Any] = {
            "id": str(sl.get("id") or "")[:40],
            "axis": sl.get("axis") if sl.get("axis") in ("x", "y", "z") else None,
            "plane": sl.get("plane"),
            "normal": [float(x) for x in sl.get("normal") or [] if _finite(x) is not None][:3],
            "position": _finite(sl.get("position")),
            "axes": sl.get("axes") if isinstance(sl.get("axes"), Mapping) else None,
            "unit": sl.get("unit") or "m",
            "status": status if status in ("ok", "partial", "unavailable") else "unavailable",
            "reason": sp_safe(sl.get("reason"), 300) if sl.get("reason") else None,
            "bounds": bounds_out,
            "nx": sl.get("nx") if isinstance(sl.get("nx"), int) else None,
            "ny": sl.get("ny") if isinstance(sl.get("ny"), int) else None,
            "sample_count": sl.get("sample_count") if isinstance(sl.get("sample_count"), int) else None,
            "binned_count": sl.get("binned_count") if isinstance(sl.get("binned_count"), int) else None,
            "variables": vars_out,
            "pngs": {k: v.get("png") for k, v in vars_out.items()
                     if isinstance(v.get("png"), Mapping) and v["png"].get("file")},
        }
        slices_out.append(item)
    errors_out: list[dict[str, Any]] = []
    for e in (doc.get("errors") or [])[:8]:
        if not isinstance(e, Mapping):
            continue
        ent = {"error": sp_safe(e.get("error"), 280)}
        for k in ("stage", "slice", "variable"):
            val = e.get(k)
            if isinstance(val, str) and val.strip():
                ent[k] = val.strip()[:60]
        errors_out.append(ent)
    status = str(doc.get("status") or ("sampled" if any_ok else "unavailable"))
    if status not in ("sampled", "partial", "unavailable", "disabled"):
        status = "sampled" if any_ok else "unavailable"
    return {
        "available": bool(any_ok),
        "schema": FIELD_SLICES_SCHEMA,
        "status": status,
        "dimension": doc.get("dimension"),
        "policy": doc.get("policy"),
        "variables": [str(v)[:80] for v in (doc.get("variables") or [])][:MAX_VARIABLES],
        "units": {str(k)[:80]: str(v)[:30]
                  for k, v in list((doc.get("units") or {}).items())[:MAX_VARIABLES]},
        "max_grid": doc.get("max_grid"),
        "center": doc.get("center") if isinstance(doc.get("center"), list) else None,
        "center_source": doc.get("center_source"),
        "bounds": doc.get("bounds") if isinstance(doc.get("bounds"), Mapping) else None,
        "surface_unit": doc.get("surface_unit") or "m",
        "step": doc.get("step"),
        "time_s": _finite(doc.get("time_s")),
        "iteration": doc.get("iteration"),
        "sampled_at": doc.get("sampled_at"),
        "sampling_source": doc.get("sampling_source"),
        "slices": slices_out,
        "errors": errors_out,
    }


def disabled_slice_summary(dimension: str = "3d") -> dict[str, Any]:
    return {
        "available": False, "schema": FIELD_SLICES_SCHEMA, "status": "disabled",
        "enabled": False, "dimension": _norm_dimension(dimension),
        "policy": "disabled", "variables": [], "units": {}, "slices": [],
        "errors": [], "reason": "results.field_slices.enabled is false",
    }


class FieldSliceRecorder:
    """Per-run writer for ``<output_dir>/<name>_field_slices.json`` (+ PNGs).

    Never raises from :meth:`capture`; failures are written as an explicit
    ``unavailable`` document.  ``sampler`` is injectable for offline tests and
    has the signature ``sampler(sess, config, *, step, time_s, iteration)``.
    """

    def __init__(self, cfg: Any, out_dir: Optional[Any] = None,
                 sampler: Optional[Callable[..., dict[str, Any]]] = None):
        self.cfg = cfg
        self.name = _safe_name(getattr(cfg, "name", "") or "run")
        self.dimension = _norm_dimension(getattr(cfg, "dimension", "3d"))
        self.config_error: Optional[str] = None
        results = getattr(cfg, "results", None)
        raw = getattr(results, "field_slices", None) if results is not None else None
        try:
            self.config = normalize_slice_config(raw, dimension=self.dimension)
        except Exception as exc:  # noqa: BLE001 - misconfig never breaks the solve
            self.config = _disabled_slice_config()
            self.config_error = f"{type(exc).__name__}: {exc}"
            logger.info("field slice sampling disabled: %s", exc)
        self.enabled = bool(self.config.get("enabled"))
        self._sampler = sampler
        try:
            out = Path(str(out_dir if out_dir is not None else getattr(cfg, "output_dir", ".") or "."))
            self.out_dir = out
            self.path: Optional[Path] = out / f"{self.name}{FIELD_SLICES_SUFFIX}"
        except Exception:  # noqa: BLE001
            self.out_dir = Path(".")
            self.path = None
        self._doc: Optional[dict[str, Any]] = None
        self._png_paths: list[Path] = []
        self.last_error: Optional[str] = None
        self.last_artifact: Optional[dict[str, Any]] = None

    def capture(self, sess: Any, *, step: Any = None, time_s: Any = None,
                iteration: Any = None) -> Optional[dict[str, Any]]:
        if not self.enabled:
            return None
        step_i = step if isinstance(step, int) and not isinstance(step, bool) else None
        iter_i = iteration if isinstance(iteration, int) and not isinstance(iteration, bool) else None
        t_s = _finite(time_s)
        try:
            if self._sampler is None:
                doc = sample_field_slices(
                    sess, dimension=self.dimension,
                    variables=list(self.config.get("variables") or DEFAULT_SLICE_VARIABLES),
                    max_grid=int(self.config.get("max_grid") or DEFAULT_MAX_GRID),
                    center=self.config.get("center"),
                    planes=self.config.get("planes"),
                    step=step_i, time_s=t_s, iteration=iter_i)
            else:
                doc = self._sampler(sess, self.config, step=step_i, time_s=t_s,
                                    iteration=iter_i)
            if not isinstance(doc, Mapping):
                raise RuntimeError(f"slice sampler returned {type(doc).__name__}, expected mapping")
            doc = json.loads(json.dumps(doc, ensure_ascii=False, allow_nan=False))
        except Exception as exc:  # noqa: BLE001 - record honest failure, keep solve alive
            self.last_error = f"{type(exc).__name__}: {exc}"[:500]
            doc = _unavailable_doc(
                dimension=self.dimension, config=self.config, step=step_i, time_s=t_s,
                iteration=iter_i,
                errors=[{"stage": "sampling", "slice": None,
                         "error": self.last_error}])
        doc.setdefault("schema", FIELD_SLICES_SCHEMA)
        doc["name"] = self.name
        doc["dimension"] = self.dimension
        doc["policy"] = slice_policy_name(self.config, self.dimension)
        doc["variables"] = list(self.config.get("variables") or DEFAULT_SLICE_VARIABLES)
        doc["units"] = {v: WATCH_VARIABLES[v]["unit"] for v in doc["variables"]
                        if v in WATCH_VARIABLES}
        doc["max_grid"] = int(self.config.get("max_grid") or DEFAULT_MAX_GRID)
        doc["step"] = step_i
        doc["time_s"] = t_s
        doc["iteration"] = iter_i
        doc["sampled_at"] = doc.get("sampled_at") or _now_iso()
        doc.setdefault("errors", [])
        if not isinstance(doc.get("errors"), list):
            doc["errors"] = []
        try:
            self._png_paths = render_doc_pngs(doc, self.out_dir, self.name)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"PNG rendering: {type(exc).__name__}: {exc}"[:500]
            doc["errors"] = list(doc.get("errors") or []) + [
                {"stage": "png", "slice": None, "error": self.last_error}]
        self._doc = doc
        if self.path is None:
            return doc
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            raw = (json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                   + "\n").encode("utf-8")
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, self.path)
            self.last_artifact = {
                "file": self.path.name,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"slice artifact write: {type(exc).__name__}: {exc}"[:500]
            logger.info("field slices write failed: %s", exc)
        return doc

    @property
    def doc(self) -> Optional[dict[str, Any]]:
        return self._doc

    def png_paths(self) -> list[Path]:
        return list(self._png_paths or doc_png_paths(self._doc or {}, self.out_dir))

    def public_summary(self, doc: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        if not self.enabled:
            return disabled_slice_summary(self.dimension)
        target = doc if doc is not None else self._doc
        summary = slices_public_summary(target)
        summary["enabled"] = True
        if self.config_error:
            summary["config_error"] = self.config_error[:300]
        if self.path is not None and self.last_artifact is not None:
            summary["artifact"] = dict(self.last_artifact)
        return summary


# ---------------------------------------------------------------------------
# Runner adapters (RunLifecycle / manual Fluent scripts / explicit runners)
# ---------------------------------------------------------------------------
def solver_driver_name(cfg: Any) -> str:
    """Base solver label (``fluent``/``starccm``) for slice summaries.

    STAR-CCM+ template sub-labels (generic/sphere) are resolved by
    ``run_lifecycle.field_slices_driver_name`` so this module does not
    bypass the reserved ``geometry.parametric`` config gate.
    """
    solver = str(getattr(cfg, "solver", "") or "fluent").strip().lower()
    if solver in ("starccm", "star-ccm", "star-ccm+"):
        return "starccm"
    return solver or "fluent"


def not_sampled_summary(driver: str, reason: str, *, dimension: str = "3d",
                        supported: bool = True, enabled: bool = True) -> dict[str, Any]:
    """Explicit honest terminal state when no field slices were captured.

    Used for drivers that cannot sample (STAR-CCM+ in this backend), or for a
    runner path that never invoked :class:`FieldSliceRecorder`.  No slice,
    variable value, PNG or URL is fabricated.
    """
    return {
        "schema": FIELD_SLICES_SCHEMA,
        "available": False,
        "enabled": bool(enabled),
        "supported": bool(supported),
        "status": "not_sampled",
        "dimension": _norm_dimension(dimension),
        "policy": "not_sampled",
        "driver": str(driver or "unknown")[:40],
        "reason": str(reason or "not_sampled")[:240],
        "variables": [],
        "units": {},
        "slices": [],
        "errors": [],
    }


def capture_runner_field_slices(cfg: Any, sess: Any, out_dir: Optional[Any] = None,
                                *, step: Any = None, time_s: Any = None,
                                iteration: Any = None,
                                sampler: Optional[Callable[..., dict[str, Any]]] = None,
                                ) -> dict[str, Any]:
    """One-call adapter for runner code with a live solver session.

    Returns a JSON-safe ``{"enabled", "summary", "files", "artifact"}`` dict.
    Never raises for sampling/IO failures: failures are recorded inside the
    summary (``status='unavailable'`` + errors).  Call while the live session
    is still open (before ``sess.exit()`` / ``procguard.GUARD.close``).
    """
    driver = solver_driver_name(cfg)
    dimension = _norm_dimension(getattr(cfg, "dimension", "3d"))
    try:
        rec = FieldSliceRecorder(cfg, out_dir, sampler=sampler)
        dimension = rec.dimension
        if not rec.enabled:
            summary = rec.public_summary()
            summary.setdefault("driver", driver)
            return {"enabled": False, "summary": summary, "files": [],
                    "artifact": None}
        if sess is None:
            summary = not_sampled_summary(driver, "not_sampled:no_live_session",
                                          dimension=dimension, supported=True)
            return {"enabled": True, "summary": summary, "files": [],
                    "artifact": None}
        rec.capture(sess, step=step, time_s=time_s, iteration=iteration)
        summary = rec.public_summary()
        summary.setdefault("driver", driver)
        files: list[str] = []
        if rec.path is not None and rec.path.is_file():
            files.append(str(rec.path))
        for png in rec.png_paths():
            if png.is_file() and str(png) not in files:
                files.append(str(png))
        return {"enabled": True, "summary": summary, "files": files,
                "artifact": dict(rec.last_artifact) if rec.last_artifact else None}
    except Exception as exc:  # noqa: BLE001 - runner adapter is best-effort
        summary = not_sampled_summary(driver, "unavailable:runner_adapter_error",
                                      dimension=dimension, supported=True)
        summary["status"] = "unavailable"
        summary["policy"] = "unavailable"
        summary["errors"] = [{"stage": "runner_adapter",
                              "error": f"{type(exc).__name__}: {exc}"[:300]}]
        return {"enabled": True, "summary": summary, "files": [], "artifact": None}


def publish_slices_to_writer(writer: Any, out_dir: Optional[Any],
                             summary: Any, *, ts: Any = None) -> Optional[dict[str, Any]]:
    """Copy real slice PNGs into the job store and emit one ``field_slices`` event.

    Shared by ``GenericRunProgress`` and ``RunLifecycle``.  Numeric grids never
    travel in the event; a PNG URL is added only after a safe copy of the real
    file (allowlisted name, no symlink/escape, size-bounded, SHA-256 match when
    recorded).  A summary without slices (e.g. explicit ``not_sampled``) is
    still emitted as metadata so API/UI can show the honest state.
    """
    if writer is None or not isinstance(summary, Mapping):
        return None
    job_id = str(getattr(writer, "job_id", "") or "")
    if not job_id:
        return None
    try:
        png_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png$")
        payload: dict[str, Any] = dict(summary)
        out_slices: list[dict[str, Any]] = []
        try:
            out_path = Path(out_dir).resolve() if out_dir is not None else None
        except Exception:  # noqa: BLE001
            out_path = None
        job_dir = getattr(writer, "job_dir", None)
        dest_dir = (Path(job_dir) / FIELD_SLICES_DIRNAME) if job_dir is not None else None
        for sl in list(summary.get("slices") or [])[:12]:
            if not isinstance(sl, Mapping):
                continue
            sl2 = dict(sl)
            vars_out: dict[str, Any] = {}
            for var, vinfo in list((sl.get("variables") or {}).items())[:8]:
                if not isinstance(vinfo, Mapping):
                    continue
                vi = dict(vinfo)
                png = vi.get("png")
                if isinstance(png, Mapping):
                    png2 = dict(png)
                    url = None
                    rel = png.get("file")
                    if out_path is not None and dest_dir is not None \
                            and isinstance(rel, str) \
                            and rel.startswith(FIELD_SLICES_DIRNAME + "/"):
                        fname = rel[len(FIELD_SLICES_DIRNAME) + 1:]
                        if "/" not in fname and "\\" not in fname and ".." not in fname \
                                and png_re.match(fname):
                            try:
                                src = (out_path / rel).resolve()
                                src.relative_to(out_path)
                                if src.is_file() and not src.is_symlink():
                                    raw = src.read_bytes()
                                    want_sha = png.get("sha256")
                                    if len(raw) <= MAX_PNG_BYTES and (
                                            not isinstance(want_sha, str)
                                            or hashlib.sha256(raw).hexdigest() == want_sha):
                                        dest_dir.mkdir(parents=True, exist_ok=True)
                                        dest = dest_dir / fname
                                        if dest.is_symlink():
                                            raise RuntimeError("slice PNG destination is a symlink")
                                        tmp = dest.with_name(dest.name + ".tmp")
                                        tmp.write_bytes(raw)
                                        os.replace(tmp, dest)
                                        url = f"/api/jobs/{job_id}/field_slices/{fname}"
                            except Exception:  # noqa: BLE001
                                url = None
                    if url:
                        png2["url"] = url
                    else:
                        vi["png_reason"] = str(
                            vi.get("png_reason") or "PNG file unavailable for API serving")[:240]
                    vi["png"] = png2
                vars_out[str(var)] = vi
            sl2["variables"] = vars_out
            sl2["pngs"] = {
                k: v["png"] for k, v in vars_out.items()
                if isinstance(v.get("png"), Mapping) and v.get("png")
            }
            out_slices.append(sl2)
        payload["slices"] = out_slices
        if ts is not None:
            payload["updated_at"] = ts
        fn = getattr(writer, "field_slices", None)
        if callable(fn):
            return fn(payload, ts=ts)
        emit = getattr(writer, "_emit", None)
        if callable(emit):
            return emit("field_slices", {"field_slices": payload}, ts=ts)
        return None
    except Exception as exc:  # noqa: BLE001 - progress projection is best-effort
        logger.info("field slices progress publish skipped: %s: %s",
                    type(exc).__name__, exc)
        return None
