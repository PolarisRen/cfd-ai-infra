"""Live field watch: declared point probes sampled during a transient solve.

What this module is
-------------------
The generic ``cfdautopipe run`` transient driver calls a :class:`FieldHistoryRecorder`
after every completed time step.  When the YAML declares ``results.watch`` the
recorder samples the configured point probes from the *live* PyFluent session
at the configured cadence, and atomically rewrites
``<output_dir>/<name>_field_history.json``.  ``run_progress`` projects newly
written rows into ``job_progress`` ``sample_batch`` events (key ``fields``);
the workbench detail page reads ``metrics.fields`` from ``/api/jobs/<id>``.

Truthfulness rules
------------------
* Only values actually returned by PyFluent for the probe surface at that step
  are written.  Missing/unavailable fields or failed reads are recorded in
  ``errors`` and never replaced by 0, interpolation or extrapolation.
* The file is the single source of truth for the run; progress projection only
  copies rows already written there (same pattern as ``*_force_history.json``).
* Sampling/IO failures never fail the solve: they are logged and (when
  possible) recorded in the history file's ``errors`` list.
* Point probes only in this version.  Line probes and 2D/3D contour snapshots
  are intentionally NOT implemented (unknown config keys fail validation).

Real PyFluent API used (verified against installed ``ansys-fluent-core 0.42.1``
generated 2025 R1 schema; never launched here):
  * ``session.settings.results.surfaces.point_surface`` — point surfaces are
    creatable named objects; ``create(name)`` followed by ``[name].point =
    [x, y, z]`` (fallback ``point_surface[name] = {"point": [...]}``).
  * ``session.fields.field_data.get_field_data(ScalarFieldDataRequest(
    field_name=..., surfaces=[...]))`` — returns ``{surface_name: ndarray}``
    (LiveFieldData, often ``float32`` on Fluent 2025 R1).  ``velocity-magnitude``
    is derived from the real ``x/y/z-velocity`` scalar fields;
    ``vorticity-magnitude`` is read from Fluent's ``vorticity-mag`` scalar field
    (with ``vorticity-magnitude`` as a legacy fallback), else derived from
    ``vorticity-x/y/z`` components.
All of the above is exercised only through injected fake sessions in tests.
"""
from __future__ import annotations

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

logger = logging.getLogger("cfdautopipe.field_watch")

FIELD_HISTORY_SCHEMA = "cfdautopipe.field_history.v1"
FIELD_HISTORY_SUFFIX = "_field_history.json"
MAX_PROBES = 32
MAX_VARIABLES = 8
MAX_ROWS = 50000
MAX_ERRORS = 200
MAX_COORD = 1.0e9
_SURFACE_PREFIX = "cfa_w_"
_PROBE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")

#: canonical variable -> unit / how it is obtained from Fluent scalar fields
WATCH_VARIABLES: dict[str, dict[str, Any]] = {
    "pressure": {"unit": "Pa", "kind": "direct", "fields": ["pressure"]},
    "x-velocity": {"unit": "m/s", "kind": "direct", "fields": ["x-velocity"]},
    "y-velocity": {"unit": "m/s", "kind": "direct", "fields": ["y-velocity"]},
    "z-velocity": {"unit": "m/s", "kind": "direct", "fields": ["z-velocity"],
                   "three_d_only": True},
    "velocity-magnitude": {"unit": "m/s", "kind": "magnitude",
                           "components": ["x-velocity", "y-velocity", "z-velocity"]},
    "vorticity-magnitude": {"unit": "1/s", "kind": "vorticity",
                            "fields": ["vorticity-mag", "vorticity-magnitude"]},
    # VOF secondary-phase volume fraction (water).  Fluent exposes this
    # scalar as phase-2-vof; it is a valid direct field for isolated VOF
    # terminal export and is not part of the default single-phase slice set.
    "water-volume-fraction": {"unit": "", "kind": "direct",
                              "fields": ["phase-2-vof"]},
}

#: accepted YAML aliases -> canonical variable name
WATCH_VARIABLE_ALIASES: dict[str, str] = {
    "p": "pressure",
    "pressure": "pressure",
    "static-pressure": "pressure",
    "u": "x-velocity",
    "x-velocity": "x-velocity",
    "v": "y-velocity",
    "y-velocity": "y-velocity",
    "w": "z-velocity",
    "z-velocity": "z-velocity",
    "speed": "velocity-magnitude",
    "vel-mag": "velocity-magnitude",
    "velocity-magnitude": "velocity-magnitude",
    "vmag": "velocity-magnitude",
    "vorticity": "vorticity-magnitude",
    "omega": "vorticity-magnitude",
    "vorticity-magnitude": "vorticity-magnitude",
    "vof": "water-volume-fraction",
    "water-vof": "water-volume-fraction",
    "phase-2-vof": "water-volume-fraction",
    "volume-fraction-water": "water-volume-fraction",
    "water-volume-fraction": "water-volume-fraction",
}

_WATCH_KEYS = {"enabled", "every_n_steps", "variables", "probes"}
_PROBE_KEYS = {"name", "x", "y", "z"}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _finite(value: Any) -> Optional[float]:
    # Real PyFluent returns numpy scalar dtype (often float32), which is a
    # numbers.Real but not a built-in float.  Reject booleans explicitly.
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _disabled_watch() -> dict[str, Any]:
    return {"enabled": False, "every_n_steps": 1, "variables": [], "probes": []}


def normalize_watch_config(raw: Any, *, dimension: str = "3d",
                           time_model: str = "transient") -> dict[str, Any]:
    """Validate/normalize ``results.watch``; raise ``ValueError`` on bad input.

    Supported keys only: ``enabled``, ``every_n_steps``, ``variables``,
    ``probes``.  Point probes only; line probes and contour/slice snapshots are
    not implemented and are rejected as unknown keys.
    """
    if raw is None:
        return _disabled_watch()
    if not isinstance(raw, Mapping):
        raise ValueError("results.watch must be a mapping")
    if not raw:
        return _disabled_watch()
    unknown = sorted(str(k) for k in raw.keys() if str(k) not in _WATCH_KEYS)
    if unknown:
        raise ValueError(
            "results.watch: unknown key(s) " + ", ".join(unknown)
            + " (supported: enabled, every_n_steps, variables, probes; "
              "line probes and contour snapshots are not implemented)")
    has_content = any(k in raw for k in ("probes", "variables", "every_n_steps"))
    enabled = raw.get("enabled", has_content)
    if not isinstance(enabled, bool):
        raise ValueError("results.watch.enabled must be true or false")

    every_raw = raw.get("every_n_steps", 1)
    if isinstance(every_raw, bool) or not isinstance(every_raw, int):
        raise ValueError("results.watch.every_n_steps must be a positive integer")
    if every_raw < 1 or every_raw > 1_000_000:
        raise ValueError("results.watch.every_n_steps must be between 1 and 1000000")

    dim = str(dimension or "3d").strip().lower()
    if dim not in ("2d", "3d"):
        dim = "3d"
    model = str(time_model or "").strip().lower()

    vars_raw = raw.get("variables", ["pressure"])
    if isinstance(vars_raw, str) or not isinstance(vars_raw, (list, tuple)):
        raise ValueError("results.watch.variables must be a list of variable names")
    variables: list[str] = []
    for item in vars_raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("results.watch.variables entries must be non-empty strings")
        key = item.strip().lower().replace("_", "-").replace(" ", "-")
        canon = WATCH_VARIABLE_ALIASES.get(key)
        if canon is None:
            raise ValueError(
                f"results.watch.variables: unsupported variable {item!r} "
                f"(supported: {', '.join(sorted(WATCH_VARIABLES))})")
        if canon == "z-velocity" and dim == "2d":
            raise ValueError("results.watch.variables: z-velocity is not available in a 2d case")
        if canon not in variables:
            variables.append(canon)
    if len(variables) > MAX_VARIABLES:
        raise ValueError(f"results.watch.variables: at most {MAX_VARIABLES} variables")

    probes_raw = raw.get("probes", [])
    if isinstance(probes_raw, (str, bytes)) or not isinstance(probes_raw, (list, tuple)):
        raise ValueError("results.watch.probes must be a list of {name, x, y, z} mappings")
    if len(probes_raw) > MAX_PROBES:
        raise ValueError(f"results.watch.probes: at most {MAX_PROBES} probes")
    if enabled and not probes_raw:
        raise ValueError("results.watch.probes: at least one point probe is required when enabled")
    if enabled and not variables:
        raise ValueError("results.watch.variables: at least one variable is required when enabled")
    probes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(probes_raw):
        if not isinstance(item, Mapping):
            raise ValueError(f"results.watch.probes[{idx}] must be a mapping with name, x, y, z")
        extra = sorted(str(k) for k in item.keys() if str(k) not in _PROBE_KEYS)
        if extra:
            raise ValueError(f"results.watch.probes[{idx}]: unknown key(s) {', '.join(extra)}")
        name = item.get("name")
        if not isinstance(name, str) or not _PROBE_NAME_RE.match(name.strip()):
            raise ValueError(
                f"results.watch.probes[{idx}].name must be 1-32 chars of letters, digits, '_', '.', '-'; "
                "start with a letter or digit")
        name = name.strip()
        if name.lower() in seen:
            raise ValueError(f"results.watch.probes[{idx}].name: duplicate probe name {name!r}")
        seen.add(name.lower())
        coords: dict[str, float] = {}
        for axis in ("x", "y", "z"):
            if axis == "z" and "z" not in item:
                coords[axis] = 0.0
                continue
            val = item.get(axis)
            f = _finite(val)
            if f is None or abs(f) > MAX_COORD:
                raise ValueError(
                    f"results.watch.probes[{idx}].{axis} must be a finite number within ±{MAX_COORD:g}")
            coords[axis] = float(f)
        if dim == "2d" and coords["z"] != 0.0:
            raise ValueError(f"results.watch.probes[{idx}].z must be 0 (or omitted) in a 2d case")
        probes.append({"name": name, "x": coords["x"], "y": coords["y"], "z": coords["z"]})

    if enabled and model and model != "transient":
        raise ValueError(
            "results.watch: live field probes currently require fluid.time: transient "
            f"(got {model!r})")
    return {
        "enabled": bool(enabled),
        "every_n_steps": int(every_raw),
        "variables": variables,
        "probes": probes,
    }


def surface_name_for_probe(probe_name: str) -> str:
    """Deterministic Fluent point-surface name for one configured probe."""
    return (_SURFACE_PREFIX + re.sub(r"[^A-Za-z0-9_.-]", "_", str(probe_name)))[:64]


def _flatten_values(arr: Any) -> list[float]:
    """Flatten ndarray/list scalar data without importing numpy."""
    if arr is None:
        return []
    if hasattr(arr, "reshape"):
        try:
            seq = list(arr.reshape(-1))
        except Exception:  # noqa: BLE001
            seq = list(arr) if hasattr(arr, "__iter__") and not isinstance(arr, (str, bytes)) else [arr]
    elif isinstance(arr, (list, tuple)):
        seq = []
        stack: list[Any] = [arr]
        while stack:
            item = stack.pop()
            if isinstance(item, (list, tuple)):
                stack.extend(reversed(item))
            else:
                seq.append(item)
    else:
        seq = [arr]
    out: list[float] = []
    for v in seq:
        f = _finite(v)
        if f is None:
            return []
        out.append(f)
    return out


def _ensure_point_surfaces(sess: Any, probes: Sequence[Mapping[str, Any]]) -> None:
    """Create the configured point surfaces once in the live Fluent session."""
    ps = sess.settings.results.surfaces.point_surface
    try:
        if hasattr(ps, "get_object_names"):
            names = set(str(n) for n in ps.get_object_names())
        else:
            names = set(str(n) for n in ps.keys())
    except Exception:  # noqa: BLE001 - older/newer wrappers may not list names
        names = set()
    for probe in probes:
        sname = surface_name_for_probe(probe["name"])
        if sname in names:
            continue
        point = [float(probe["x"]), float(probe["y"]), float(probe["z"])]
        try:
            ps.create(sname)
            ps[sname].point = point
        except Exception as exc:  # noqa: BLE001 - try the 2025R1+ mapping API
            try:
                ps[sname] = {"point": point}
            except Exception as exc2:  # noqa: BLE001
                raise RuntimeError(
                    f"could not create Fluent point surface {sname!r} for probe "
                    f"{probe['name']!r}: {type(exc).__name__}: {exc}; "
                    f"fallback: {type(exc2).__name__}: {exc2}") from exc2
        names.add(sname)


def _scalar_for_surfaces(field_data: Any, field_name: str,
                         surface_names: Sequence[str]) -> dict[str, Any]:
    from ansys.fluent.core.fields.field_data_interfaces import ScalarFieldDataRequest

    data = field_data.get_field_data(
        ScalarFieldDataRequest(field_name=field_name, surfaces=list(surface_names)))
    if not isinstance(data, Mapping):
        raise RuntimeError(f"PyFluent field_data returned {type(data).__name__} for {field_name!r}")
    return data


def _point_value(data: Mapping[str, Any], surface_name: str, label: str) -> float:
    arr = data.get(surface_name)
    if arr is None:
        raise RuntimeError(f"no {label!r} value for surface {surface_name!r}")
    vals = _flatten_values(arr)
    if len(vals) == 0:
        raise RuntimeError(f"empty {label!r} field data for point surface {surface_name!r}")
    if len(vals) != 1:
        raise RuntimeError(
            f"point surface {surface_name!r} returned {len(vals)} {label!r} values; expected 1")
    return float(vals[0])


def sample_watch_fields(sess: Any, probes: Sequence[Mapping[str, Any]],
                        variables: Sequence[str], *, dimension: str = "3d",
                        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read configured point-probe scalars from a live PyFluent session.

    Returns ``(rows, errors)``.  ``rows`` only contains real finite values read
    from Fluent at the probe surfaces; any failed variable/probe read yields an
    error entry instead of a value.  Never raises for per-field failures.
    """
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    dim = "2d" if str(dimension or "").strip().lower() == "2d" else "3d"
    probe_list = [p for p in probes if isinstance(p, Mapping)]
    if not probe_list:
        return rows, errors

    try:
        _ensure_point_surfaces(sess, probe_list)
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"[:400]
        for probe in probe_list:
            for var in variables:
                errors.append({"probe": probe.get("name"), "variable": var, "error": msg})
        return rows, errors

    surface_names = [surface_name_for_probe(p["name"]) for p in probe_list]
    fd = sess.fields.field_data
    cache: dict[str, tuple[Optional[dict[str, Any]], Optional[str]]] = {}

    def get_scalar(field_name: str) -> dict[str, Any]:
        if field_name not in cache:
            try:
                cache[field_name] = (_scalar_for_surfaces(fd, field_name, surface_names), None)
            except Exception as exc:  # noqa: BLE001
                cache[field_name] = (None, f"{type(exc).__name__}: {exc}"[:300])
        data, err = cache[field_name]
        if data is None:
            raise RuntimeError(f"scalar field {field_name!r} unavailable: {err}")
        return data

    def read_components(field_names: Sequence[str], probe_name: str, sname: str) -> float:
        total = 0.0
        for fname in field_names:
            v = _point_value(get_scalar(fname), sname, fname)
            total += v * v
        return math.sqrt(total)

    for var in variables:
        spec = WATCH_VARIABLES.get(var)
        for probe, sname in zip(probe_list, surface_names):
            pname = str(probe.get("name"))
            if spec is None:
                errors.append({"probe": pname, "variable": var,
                               "error": "unsupported watch variable"})
                continue
            try:
                if spec["kind"] == "direct":
                    val = _point_value(get_scalar(spec["fields"][0]), sname, var)
                elif spec["kind"] == "magnitude":
                    comps = list(spec["components"])
                    if dim == "2d":
                        comps = [c for c in comps if c != "z-velocity"]
                    val = read_components(comps, pname, sname)
                elif spec["kind"] == "vorticity":
                    direct_errors: list[str] = []
                    for direct_field in spec.get("fields", ["vorticity-mag"]):
                        try:
                            val = _point_value(get_scalar(direct_field), sname,
                                               direct_field)
                            break
                        except Exception as direct_exc:  # noqa: BLE001
                            direct_errors.append(f"{direct_field}: {direct_exc}")
                    else:
                        comp_fields = (["vorticity-z"] if dim == "2d"
                                       else ["vorticity-x", "vorticity-y", "vorticity-z"])
                        try:
                            val = read_components(comp_fields, pname, sname)
                        except Exception as comp_exc:  # noqa: BLE001
                            raise RuntimeError(
                                f"vorticity-magnitude unavailable (direct: {'; '.join(direct_errors)}; "
                                f"components {comp_fields}: {comp_exc})") from comp_exc
                else:
                    raise RuntimeError(f"unsupported watch variable kind {spec.get('kind')!r}")
                if not math.isfinite(val):
                    raise RuntimeError(f"non-finite {var} value at probe {pname!r}")
                rows.append({"probe": pname, "variable": var, "value": float(val)})
            except Exception as exc:  # noqa: BLE001 - record honestly, never invent 0
                errors.append({"probe": pname, "variable": var,
                               "error": f"{type(exc).__name__}: {exc}"[:400]})
    return rows, errors


class FieldHistoryRecorder:
    """Per-run writer for ``<output_dir>/<name>_field_history.json``.

    Constructor and every public method are non-throwing for runtime/solve
    safety; misconfiguration is reported via ``self.config_error`` and
    ``self.enabled == False``.  Config *validation* already happened in
    :mod:`cfdautopipe.config` (so bad YAML fails loudly before a run starts).
    """

    def __init__(self, cfg: Any, out_dir: Optional[Any] = None,
                 sampler: Optional[Callable[..., tuple[list[dict[str, Any]],
                                                         list[dict[str, Any]]]]] = None):
        self.cfg = cfg
        self.config_error: Optional[str] = None
        self.name = str(getattr(cfg, "name", "") or "run")
        self.dimension = str(getattr(cfg, "dimension", "") or "3d").strip().lower()
        if self.dimension not in ("2d", "3d"):
            self.dimension = "3d"
        fluid = getattr(cfg, "fluid", None)
        time_model = str(getattr(fluid, "time", "transient") or "transient")
        results = getattr(cfg, "results", None)
        raw_watch = getattr(results, "watch", None) if results is not None else None
        try:
            self.watch = normalize_watch_config(raw_watch, dimension=self.dimension,
                                                time_model=time_model)
        except Exception as exc:  # noqa: BLE001 - already validated at config load
            self.watch = _disabled_watch()
            self.config_error = str(exc)
            logger.info("field watch disabled: %s", exc)
        self.enabled = bool(self.watch.get("enabled"))
        self._sampler = sampler or sample_watch_fields
        try:
            out = Path(str(out_dir if out_dir is not None else getattr(cfg, "output_dir", ".") or "."))
            self.path: Optional[Path] = out / f"{self.name}{FIELD_HISTORY_SUFFIX}"
        except Exception:  # noqa: BLE001
            self.path = None
        self._doc: Optional[dict[str, Any]] = None
        self._rows_capped = False
        self.last_error: Optional[str] = None

    # ---- document helpers ------------------------------------------------
    def _new_doc(self) -> dict[str, Any]:
        units = {v: WATCH_VARIABLES[v]["unit"] for v in self.watch["variables"]}
        return {
            "schema": FIELD_HISTORY_SCHEMA,
            "name": self.name,
            "dimension": self.dimension,
            "every_n_steps": self.watch["every_n_steps"],
            "variables": list(self.watch["variables"]),
            "probes": [dict(p) for p in self.watch["probes"]],
            "units": units,
            "sampling_source": "pyfluent.fields.field_data.point_surface",
            "note": ("real point-probe scalars read from the live PyFluent session; "
                     "failed/missing reads are listed in errors and never replaced by 0"),
            "started_at": _now_iso(),
            "updated_at": _now_iso(),
            "steps_completed": 0,
            "rows": [],
            "errors": [],
        }

    def _flush(self) -> Optional[Path]:
        if self.path is None:
            return None
        doc = self._doc
        if doc is None:
            return None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            return self.path
        except Exception as exc:  # noqa: BLE001 - never fail the solve on history IO
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.info("field history write failed: %s", exc)
            return None

    # ---- public API ------------------------------------------------------
    def maybe_sample(self, sess: Any, step: Any, time_s: Any = None) -> bool:
        """Sample once when ``step`` matches ``every_n_steps``; never raises."""
        if not self.enabled:
            return False
        try:
            step_i = int(step)
        except (TypeError, ValueError):
            return False
        every = int(self.watch.get("every_n_steps") or 1)
        if step_i < 1 or every < 1 or step_i % every != 0:
            return False
        t_s = _finite(time_s)
        rows: list[dict[str, Any]] = []
        errs: list[dict[str, Any]] = []
        try:
            rows, errs = self._sampler(sess, self.watch["probes"], self.watch["variables"],
                                       dimension=self.dimension)
            rows = list(rows or [])
            errs = list(errs or [])
        except Exception as exc:  # noqa: BLE001 - record honest failure, keep stepping
            rows, errs = [], [{"probe": None, "variable": None,
                               "error": f"{type(exc).__name__}: {exc}"[:400]}]
        try:
            if self._doc is None:
                self._doc = self._new_doc()
            doc = self._doc
            now = _now_iso()
            units = doc.get("units") or {}
            known_probes = {p["name"] for p in self.watch["probes"]}
            known_vars = set(self.watch["variables"])
            for r in rows:
                if not isinstance(r, Mapping):
                    continue
                pn, vn, val = r.get("probe"), r.get("variable"), _finite(r.get("value"))
                if pn not in known_probes or vn not in known_vars or val is None:
                    continue
                if len(doc["rows"]) >= MAX_ROWS:
                    if not self._rows_capped:
                        self._rows_capped = True
                        doc["errors"].append({"step": step_i, "time_s": t_s, "probe": None,
                                              "variable": None,
                                              "error": f"row cap {MAX_ROWS} reached; newer samples not stored"})
                    break
                row: dict[str, Any] = {"step": step_i, "time_s": t_s, "probe": pn,
                                       "variable": vn, "value": float(val)}
                unit = units.get(vn)
                if unit:
                    row["unit"] = unit
                doc["rows"].append(row)
            for e in errs:
                if len(doc["errors"]) >= MAX_ERRORS:
                    break
                if not isinstance(e, Mapping):
                    continue
                entry: dict[str, Any] = {"step": step_i, "time_s": t_s,
                                         "probe": e.get("probe"), "variable": e.get("variable"),
                                         "error": str(e.get("error") or "field sample failed")[:400]}
                doc["errors"].append(entry)
            doc["steps_completed"] = max(int(doc.get("steps_completed") or 0), step_i)
            doc["updated_at"] = now
            doc["last_sample"] = {"step": step_i, "time_s": t_s,
                                  "values": len(rows), "errors": len(errs)}
            return self._flush() is not None
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.info("field history record failed: %s", exc)
            return False

    def finalize(self, *, steps_completed: Any = None, final_time_s: Any = None) -> Optional[Path]:
        """Stamp terminal metadata and flush; never raises."""
        if not self.enabled:
            return None
        try:
            if self._doc is None:
                return None
            doc = self._doc
            if steps_completed is not None:
                try:
                    doc["steps_completed"] = max(int(doc.get("steps_completed") or 0),
                                                 int(steps_completed))
                except (TypeError, ValueError):
                    pass
            ft = _finite(final_time_s)
            if ft is not None:
                doc["final_time_s"] = ft
            doc["finished_at"] = _now_iso()
            doc["updated_at"] = doc["finished_at"]
            return self._flush()
        except Exception as exc:  # noqa: BLE001
            logger.info("field history finalize failed: %s", exc)
            return None
