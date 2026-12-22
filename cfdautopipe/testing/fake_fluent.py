"""Deterministic fake Fluent session for development without ANSYS.

The fake session emulates the PyFluent surface consumed by ``tools.py``,
``service.solve``, ``webui.fluent_reflect`` and the meshing helpers. It does
not simulate physics: numbers come from deterministic scenario fixtures in
``cfdautopipe/testing/scenarios/*.json`` and every result must be marked
``simulated`` by the caller (see :mod:`cfdautopipe.solver_backend`).

Design constraints:
* No ``ansys.*`` import anywhere in this module.
* Scenario driven: residual curve, convergence, forces/moments/y+, timing,
  injected step errors, omitted zones, transient clock and restart behavior.
* Deterministic: seeded curves, no real clock used for values; optional
  ``timing.per_iteration_ms`` delays exist only to exercise cancellation.
"""
from __future__ import annotations

import binascii
import copy
import json
import logging
import math
import re
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cfdautopipe.solver_backend import (ENV_FAKE_SEED, scenario_from_env,
                                         seed_from_env)

logger = logging.getLogger("cfdautopipe.fake_fluent")

SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"
_UNSET = object()

DEFAULT_EQUATIONS = ("continuity", "x-velocity", "y-velocity", "z-velocity")

_DEFAULT_SCENARIO: Dict[str, Any] = {
    "scenario": "steady_converge",
    "seed": 42,
    "residual_curve": "monotonic_decay",
    "residuals": {
        "equations": list(DEFAULT_EQUATIONS),
        "start": 1.0,
        "end": 1e-5,
    },
    "convergence": {"converged": True, "marker": True,
                    "residual_target": 1e-4},
    "forces": {"CL": 0.352, "CD": 0.0412,
               "net_total": [0.0412, 0.352, 0.0]},
    "moments": {"net_total_moment": [0.0, 0.0, 0.0],
                "net_total_moment_coeff": [0.0, 0.0, 0.0]},
    "yplus": {"max": 35.2, "avg": 18.7},
    "transient": None,
    "timing": {"per_iteration_ms": 0},
    "events": [],
    "result_files": [],
}


# ---------------------------------------------------------------------------
# Scenario loading
# ---------------------------------------------------------------------------


def available_scenarios() -> List[str]:
    """Names of the JSON scenarios shipped with the fake backend."""
    try:
        return sorted(p.stem for p in SCENARIO_DIR.glob("*.json"))
    except OSError:
        return []


def _deep_merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for key, value in patch.items():
            out[key] = _deep_merge(base.get(key), value) if key in base else copy.deepcopy(value)
        return out
    return copy.deepcopy(patch)


def load_scenario(name: Optional[str] = None, *, seed: Optional[int] = None,
                  overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Load one deterministic scenario definition (default: steady_converge).

    ``name`` may be a scenario name or a path to a JSON file. Missing names
    raise :class:`ValueError` instead of silently falling back, so a typo in
    ``CFDAUTOPIPE_FAKE_SCENARIO`` is visible.
    """
    raw_name = str(name or scenario_from_env() or "steady_converge").strip()
    candidate = Path(raw_name)
    if not candidate.is_file():
        if not raw_name.lower().endswith(".json"):
            candidate = SCENARIO_DIR / f"{raw_name}.json"
        else:
            candidate = SCENARIO_DIR / raw_name
    if not candidate.is_file():
        raise ValueError(
            f"unknown fake scenario {raw_name!r}; available: "
            f"{', '.join(available_scenarios()) or '<none>'}")
    try:
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read fake scenario {candidate}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f"fake scenario {candidate} must contain a JSON object")
    merged = _deep_merge(_DEFAULT_SCENARIO, loaded)
    if seed is not None:
        merged["seed"] = int(seed)
    else:
        env_seed = seed_from_env()
        if env_seed is not None:
            merged["seed"] = int(env_seed)
    if overrides:
        merged = _deep_merge(merged, dict(overrides))
    merged.setdefault("scenario", candidate.stem)
    return merged


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------


def _vec3(value: Any, default: Sequence[float] = (0.0, 0.0, 0.0)) -> List[float]:
    try:
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return [float(value[0]), float(value[1]), float(value[2])]
    except (TypeError, ValueError):
        pass
    return [float(default[0]), float(default[1]), float(default[2])]


def _jsonable(value: Any) -> Any:
    if callable(value):
        return None
    if isinstance(value, _FlexNode):
        return value.get_state()
    if isinstance(value, Mapping):
        out = {}
        for key, item in value.items():
            converted = _jsonable(item)
            if converted is not None or item is None:
                out[str(key)] = converted
        return out
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _write_placeholder(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _data_sibling(path: Path) -> Path:
    name = path.name
    if ".cas" in name:
        return path.with_name(name.replace(".cas", ".dat", 1))
    return path.with_suffix(".dat")


def _make_png_bytes(width: int = 32, height: int = 32) -> bytes:
    """Create a small valid PNG (>1 KiB) using only the standard library."""
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF))

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)
        for x in range(width):
            raw_rows.extend(((x * 7 + y * 3) % 256, (x * 5) % 256, (y * 11) % 256))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # tEXt padding keeps the file comfortably over tools.PNG_MIN_BYTES (1024).
    comment = b"Comment\x00" + b"CFDAutoPipe simulated placeholder " + b"x" * 1200
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"tEXt", comment)
            + chunk(b"IDAT", zlib.compress(bytes(raw_rows), 9))
            + chunk(b"IEND", b""))


# ---------------------------------------------------------------------------
# Dynamic PyFluent-like settings tree
# ---------------------------------------------------------------------------


class _FlexNode:
    """Small dynamic attribute tree emulating PyFluent settings nodes.

    Explicit nodes are populated by the session builder so ``hasattr`` checks
    in ``tools.apply_pyfluent_api`` still reject unknown paths. Boundary zone
    nodes opt into ``auto_create`` because their nested tree varies by version.
    """

    def __init__(self, *, value: Any = _UNSET, children: Optional[Dict[str, Any]] = None,
                 allowed: Optional[Iterable[Any]] = None,
                 call_returns: Any = _UNSET, auto_create: bool = False,
                 index_limit: Optional[int] = None,
                 child_factory: Any = None,
                 guard: Any = None,
                 step_guards: Optional[Dict[str, str]] = None) -> None:
        object.__setattr__(self, "_scalar", value)
        object.__setattr__(self, "_attrs", {})
        object.__setattr__(self, "_children", {})
        object.__setattr__(self, "_allowed", list(allowed) if allowed is not None else None)
        object.__setattr__(self, "_call_returns", call_returns)
        object.__setattr__(self, "_auto_create", bool(auto_create))
        object.__setattr__(self, "_index_limit", index_limit)
        object.__setattr__(self, "_child_factory", child_factory)
        object.__setattr__(self, "_guard", guard)
        object.__setattr__(self, "_step_guards", dict(step_guards or {}))
        for key, child in (children or {}).items():
            self._children[key] = child

    def _check_guard(self, name: Optional[str] = None) -> None:
        if name is not None:
            step = object.__getattribute__(self, "_step_guards").get(str(name))
            if step:
                guard = object.__getattribute__(self, "_guard")
                if callable(guard):
                    guard(step)
        guard = object.__getattribute__(self, "_guard")
        if callable(guard):
            guard(None)

    # -- construction ---------------------------------------------------------
    def add_child(self, name: str, **kwargs: Any) -> "_FlexNode":
        child = _FlexNode(**kwargs) if not isinstance(kwargs.get("node"), _FlexNode) else kwargs["node"]
        self._children[name] = child
        return child

    def attach(self, name: str, value: Any) -> None:
        """Attach a Python callable/method or scalar attribute."""
        self._attrs[name] = value

    def set_child(self, name: str, child: "_FlexNode") -> "_FlexNode":
        self._children[name] = child
        return child

    # -- attribute protocol ---------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        self._check_guard(name)
        attrs = object.__getattribute__(self, "_attrs")
        if name in attrs:
            return attrs[name]
        children = object.__getattribute__(self, "_children")
        if name in children:
            return children[name]
        if name == "allowed_values":
            allowed = object.__getattribute__(self, "_allowed")
            if allowed is not None:
                return lambda: list(allowed)
            raise AttributeError(name)
        if name == "default_value":
            return lambda: self.get_state()
        if name in ("get_active_child_names", "child_names"):
            child_names = [k for k in children
                           if not str(k).startswith("_") and k not in _SKIP_CHILDREN]
            if child_names:
                return lambda: list(child_names)
            raise AttributeError(name)
        if object.__getattribute__(self, "_auto_create"):
            factory = object.__getattribute__(self, "_child_factory")
            child = factory(name) if callable(factory) else _FlexNode(auto_create=True)
            if child is None:
                child = _FlexNode(auto_create=True)
            children[name] = child
            return child
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        self._check_guard(name)
        children = object.__getattribute__(self, "_children")
        if name in children and not isinstance(value, _FlexNode):
            child = children[name]
            if isinstance(child, _FlexNode):
                if child._children:
                    # assigning a scalar to a container is unusual; store as attr
                    child._attrs[name] = value
                else:
                    object.__setattr__(child, "_scalar", value)
                    child._attrs.clear()
            else:
                children[name] = value
            return
        object.__getattribute__(self, "_attrs")[name] = value

    def __getitem__(self, key: Any) -> Any:
        self._check_guard()
        if isinstance(key, int) or (isinstance(key, str) and key.lstrip("-").isdigit()):
            index = int(key)
            limit = object.__getattribute__(self, "_index_limit")
            if limit is not None and (index < 0 or index >= int(limit)):
                raise IndexError(index)
            key = str(index)
        children = object.__getattribute__(self, "_children")
        if str(key) in children:
            return children[str(key)]
        if object.__getattribute__(self, "_auto_create"):
            child = _FlexNode(value=0.0, auto_create=True)
            children[str(key)] = child
            return child
        raise KeyError(key)

    def keys(self) -> List[str]:
        return list(object.__getattribute__(self, "_children").keys())

    def __iter__(self):
        return iter(self.keys())

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._check_guard()
        returns = object.__getattribute__(self, "_call_returns")
        if returns is not _UNSET:
            if callable(returns):
                return returns(*args, **kwargs)
            if isinstance(returns, (list, tuple, set)):
                return list(returns)
            return returns
        return list(object.__getattribute__(self, "_children").keys())

    def get_state(self) -> Any:
        children = object.__getattribute__(self, "_children")
        attrs = object.__getattribute__(self, "_attrs")
        scalar = object.__getattribute__(self, "_scalar")
        if "value" in attrs:
            return _jsonable(attrs["value"])
        if children:
            out: Dict[str, Any] = {}
            for key, child in children.items():
                if str(key).startswith("_"):
                    continue
                if isinstance(child, _FlexNode):
                    out[key] = child.get_state()
                elif not callable(child):
                    out[key] = _jsonable(child)
            for key, value in attrs.items():
                if key.startswith("_") or callable(value):
                    continue
                out[key] = _jsonable(value)
            return out
        if scalar is not _UNSET:
            return _jsonable(scalar)
        filtered = {k: _jsonable(v) for k, v in attrs.items()
                    if not str(k).startswith("_") and not callable(v)}
        if filtered:
            if set(filtered) <= {"option", "value"}:
                return filtered.get("value")
            return filtered
        if attrs.get("value") is not None:
            return _jsonable(attrs.get("value"))
        return None

    def set_scalar(self, value: Any) -> None:
        object.__setattr__(self, "_scalar", value)


_SKIP_CHILDREN = {"get_state", "set_state", "child_names", "get_active_child_names",
                  "allowed_values", "default_value", "find_object", "flproxy"}


class _BoundaryZoneNode(_FlexNode):
    """Boundary-condition zone tree with the nested paths used by boundary.py."""

    def __init__(self, name: str, family: str, dimension: int = 3,
                 guard: Any = None) -> None:
        super().__init__(auto_create=True, guard=guard)
        self._name = name
        self._family = family
        self._dimension = 2 if str(dimension).strip().lower().startswith("2") else 3
        momentum = _FlexNode(auto_create=True, child_factory=self._momentum_child)
        momentum.attach("gauge_pressure", _FlexNode(value=0.0))
        momentum.attach("mach_number", _FlexNode(value=0.0))
        momentum.attach("velocity_magnitude", _FlexNode(value=0.0))
        momentum.attach("initial_gauge_pressure", _FlexNode(value=0.0))
        momentum.attach("velocity_specification_method",
                        "Magnitude, Normal to Boundary")
        momentum.attach("prevent_reverse_flow", False)
        momentum.attach("flow_direction", _FlexNode(
            auto_create=True, index_limit=self._dimension,
            child_factory=self._direction_child))
        self._children["momentum"] = momentum
        turbulence = _FlexNode(auto_create=True)
        turbulence.attach("turbulent_intensity", 0.05)
        turbulence.attach("turbulent_viscosity_ratio", 10.0)
        turbulence.attach("backflow_turbulent_intensity", 0.05)
        turbulence.attach("backflow_turbulent_viscosity_ratio", 10.0)
        self._children["turbulence"] = turbulence
        thermal = _FlexNode(auto_create=True)
        thermal.attach("temperature", _FlexNode(value=300.0))
        thermal.attach("heat_flux", _FlexNode(value=0.0))
        thermal.attach("backflow_total_temperature", _FlexNode(value=300.0))
        self._children["thermal"] = thermal
        self._attrs["name"] = name
        self._attrs["type"] = family

    def _momentum_child(self, name: str) -> _FlexNode:
        if name == "flow_direction":
            return _FlexNode(auto_create=True, index_limit=self._dimension,
                             child_factory=self._direction_child)
        return _FlexNode(value=0.0, auto_create=True)

    def _direction_child(self, name: str) -> _FlexNode:
        return _FlexNode(value=1.0 if name in ("0", "x") else 0.0)


class _BoundaryConditionsNode(_FlexNode):
    """Boundary-condition root exposing families and ``set_zone_type``."""

    def __init__(self, dimension: int = 3, session: Any = None) -> None:
        super().__init__(guard=(session._maybe_raise if session is not None else None))
        self._dimension = 2 if str(dimension).strip().lower().startswith("2") else 3
        self._session = session
        self._family_nodes: Dict[str, _FlexNode] = {}
        self.attach("child_names", [])
        self.attach("set_zone_type", self.set_zone_type)

    def family(self, family: str) -> _FlexNode:
        if family not in self._family_nodes:
            node = _FlexNode()
            self._family_nodes[family] = node
            self._children[family] = node
            self.attach("child_names", list(self._family_nodes.keys()))
        return self._family_nodes[family]

    def add_zone(self, zone: str, family: str) -> _BoundaryZoneNode:
        guard = None
        if self._session is not None:
            guard = lambda *_a: self._session._maybe_raise("set_boundary")  # noqa: E731
        node = _BoundaryZoneNode(zone, family, self._dimension, guard=guard)
        self.family(family).set_child(zone, node)
        return node

    def set_zone_type(self, zone_list: Optional[Sequence[str]] = None,
                      new_type: Any = None, **kwargs: Any) -> None:
        if self._session is not None:
            self._session._maybe_raise("set_boundary")
        want = str(new_type or "").replace("_", "-").strip().lower()
        family = _FAMILY_BY_TYPE.get(want)
        if family is None:
            # map Fluent family spelling back to config spelling
            family = str(new_type or "wall").replace("-", "_").strip().lower()
        for zone in list(zone_list or []):
            name = str(zone)
            existing = None
            for fam, node in self._family_nodes.items():
                if name in node._children:
                    existing = (fam, node._children.pop(name))
                    break
            if existing is None:
                guard = None
                if self._session is not None:
                    guard = lambda *_a: self._session._maybe_raise("set_boundary")  # noqa: E731
                existing = (family, _BoundaryZoneNode(name, family, self._dimension,
                                                      guard=guard))
            existing[1]._attrs["type"] = family
            self.family(family).set_child(name, existing[1])
        self.attach("child_names", list(self._family_nodes.keys()))


_FAMILY_BY_TYPE = {
    "wall": "wall",
    "velocity-inlet": "velocity_inlet",
    "pressure-inlet": "pressure_inlet",
    "pressure-outlet": "pressure_outlet",
    "pressure-far-field": "pressure_far_field",
    "pressure-farfield": "pressure_far_field",
    "symmetry": "symmetry",
    "mass-flow-inlet": "mass_flow_inlet",
    "interior": "interior",
}


# ---------------------------------------------------------------------------
# Transcript
# ---------------------------------------------------------------------------


class FakeTranscript:
    """In-process transcript callbacks; mirrors PyFluent's async surface."""

    def __init__(self, session: "FakeFluentSession") -> None:
        self._session = session
        self._callbacks: Dict[int, Any] = {}
        self._next = 1
        self._started = False
        self._lock = threading.Lock()
        self.lines: List[str] = []

    def register_callback(self, cb: Any) -> int:
        with self._lock:
            token = self._next
            self._next += 1
            self._callbacks[token] = cb
            return token

    def start(self) -> None:
        self._started = True

    def stop(self) -> None:
        self._started = False

    def unregister_callback(self, cb: Any) -> None:
        with self._lock:
            self._callbacks.pop(cb, None)

    def emit(self, message: Any) -> None:
        text = str(message)
        self.lines.append(text)
        try:
            logger.info("%s", text)
        except Exception:  # noqa: BLE001
            pass
        if not self._started:
            return
        with self._lock:
            callbacks = list(self._callbacks.values())
        for cb in callbacks:
            try:
                cb(text)
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# TUI / scheme / results objects
# ---------------------------------------------------------------------------


class _TuiFile:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def read_case(self, path: Any, *args: Any, **kwargs: Any) -> None:
        self._s._read_case(path)

    def read_data(self, path: Any, *args: Any, **kwargs: Any) -> None:
        self._s._read_data(path)

    def write_case_data(self, path: Any, *args: Any, **kwargs: Any) -> None:
        self._s._write_case_data(path)


class _TuiSolveInitialize:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def hyb_initialization(self, *args: Any, **kwargs: Any) -> None:
        self._s._maybe_raise("initialize")
        self._s._initialized = True
        self._s._record("initialize", "hybrid")

    def initialize_flow(self, *args: Any, **kwargs: Any) -> None:
        self._s._maybe_raise("initialize")
        self._s._initialized = True
        self._s._record("initialize", "standard")


class _TuiSolve:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session
        self.initialize = _TuiSolveInitialize(session)

    def iterate(self, n: int, *args: Any, **kwargs: Any) -> None:
        self._s._iterate(int(n), time_steps=None)

    def dual_time_iterate(self, time_steps: int, n: int, *args: Any, **kwargs: Any) -> None:
        self._s._iterate(int(n), time_steps=int(time_steps))


class _TuiMesh:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def check(self, *args: Any, **kwargs: Any) -> None:
        self._s._mesh_check()

    def size_info(self, *args: Any, **kwargs: Any) -> None:
        self._s._mesh_check()

    def check_verbosity(self, *args: Any, **kwargs: Any) -> None:
        self._s._record("mesh.check_verbosity", args)

    def quality(self, *args: Any, **kwargs: Any) -> None:
        metrics = self._s._mesher_fixture().get("quality_metrics") or {}
        self._s.transcript.emit(
            f"Minimum orthogonal quality = {float(metrics.get('min_orthogonal_quality', 0.42)):.6g}")
        self._s.transcript.emit(
            f"Maximum skewness = {float(metrics.get('max_skewness', 0.38)):.6g}")

    def scale(self, *args: Any, **kwargs: Any) -> None:
        self._s._maybe_raise("mesh.scale")
        self._s._record("mesh.scale", args)
        self._s._scaled = True


class _TuiSurface:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def plane_point_n_normal(self, name: Any, point: Any, normal: Any) -> None:
        self._s._maybe_raise("surface.plane")
        self._s._surfaces[str(name)] = {"point": point, "normal": normal}
        self._s._record("surface.plane", (name, point, normal))


class _Tui:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session
        self.file = _TuiFile(session)
        self.solve = _TuiSolve(session)
        self.mesh = _TuiMesh(session)
        self.surface = _TuiSurface(session)

    def execute(self, command: Any, *args: Any, **kwargs: Any) -> None:
        self._s.execute_tui(str(command))


class _Scheme:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session
        self._vars: Dict[str, str] = {}

    def eval(self, expression: Any) -> Any:
        self._s._maybe_raise("scheme.eval")
        text = str(expression)
        match = re.search(r"rpsetvar\s+\(quote\s+([^)]+)\)\s+([^\s)]+)", text, re.I)
        if match:
            register = match.group(1).strip()
            value = match.group(2).strip().strip('"')
            self._vars[register] = value
            return ""
        match = re.search(r"rpgetvar\s+\(quote\s+([^)]+)\)", text, re.I)
        if match:
            return self._vars.get(match.group(1).strip(), "")
        if text.strip() == "(+ 1 2)":
            return 3
        return ""


class _ContourObject:
    def __init__(self, name: str) -> None:
        self.name = name
        self.field = ""
        self.surfaces_list: List[str] = []
        self.filled = True

    def display(self) -> None:
        return None


class _ContourFactory:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session
        self._objects: Dict[str, _ContourObject] = {}

    def create(self, name: Any) -> _ContourObject:
        obj = self._objects.setdefault(str(name), _ContourObject(str(name)))
        return obj

    def delete(self, name: Any) -> None:
        self._objects.pop(str(name), None)


class _Picture:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def save_picture(self, file_name: Any = "", **kwargs: Any) -> None:
        self._s._maybe_raise("contour.save")
        path = Path(str(file_name or kwargs.get("filename") or ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_make_png_bytes())
        self._s._record("contour.save", str(path))


class _Graphics:
    def __init__(self, session: "FakeFluentSession") -> None:
        self.contour = _ContourFactory(session)
        self.picture = _Picture(session)


class _SurfaceIntegrals:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session

    def get_area_weighted_avg(self, surface_names: Optional[Sequence[str]] = None,
                              report_of: str = "y-plus", **kwargs: Any) -> Dict[str, Any]:
        self._s._maybe_raise("report_yplus")
        names = [str(n) for n in (surface_names or [])]
        yp = self._s.scenario.get("yplus") or {}
        avg = float(yp.get("avg", 0.0) or 0.0)
        out: Dict[str, Any] = {name: avg for name in names}
        if names:
            out["Net"] = avg
        return out


class _Report:
    def __init__(self, session: "FakeFluentSession") -> None:
        self._s = session
        self.surface_integrals = _SurfaceIntegrals(session)

    def get_forces(self, **kwargs: Any) -> Dict[str, Any]:
        return self._s._get_forces(**kwargs)


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class FakeFluentSession:
    """PyFluent-compatible fake session driven by one scenario."""

    simulated = True
    fake_backend = True

    def __init__(self, cfg: Any = None, scenario: Optional[Mapping[str, Any]] = None,
                 *, scenario_name: Optional[str] = None,
                 dimension: Optional[Any] = None, mode: str = "solver",
                 ui_mode: str = "no_gui", processor_count: Any = None,
                 **kwargs: Any) -> None:
        self.cfg = cfg
        self.scenario = copy.deepcopy(dict(scenario or load_scenario(scenario_name)))
        self.scenario_name = str(self.scenario.get("scenario") or scenario_name
                                 or "steady_converge")
        self.seed = int(self.scenario.get("seed", 42) or 0)
        self.mode = str(mode or "solver")
        self.ui_mode = str(ui_mode or "no_gui")
        self.dimension = self._resolve_dimension(cfg, dimension)
        self.processor_count = processor_count
        self._closed = threading.Event()
        self._lock = threading.RLock()
        self._iter_done = 0
        self._time_step = 0
        transient_init = self.scenario.get("transient") or {}
        self._flow_time = float(transient_init.get("start_time_s", 0.0) or 0.0)
        self._transient_dt = 0.0
        self._case_loaded = False
        self._data_loaded = False
        self._initialized = False
        self._scaled = False
        self._read_case_path = ""
        self._read_data_path = ""
        self._records: List[Tuple[str, Any]] = []
        self._surfaces: Dict[str, Any] = {}
        self._tui_commands: List[str] = []
        self._residuals_meta = self._build_residual_layout()
        self.transcript = FakeTranscript(self)
        self.settings = self._build_settings()
        self.setup = self.settings._children["setup"]
        self.scheme = _Scheme(self)
        self.tui = _Tui(self)
        # expose scenario state useful to downstream assertions
        self.fake_scenario_name = self.scenario_name
        self.simulated = True

    @staticmethod
    def _resolve_dimension(cfg: Any, dimension: Any) -> int:
        raw = dimension
        if raw is None and cfg is not None:
            raw = getattr(cfg, "dimension", None)
        text = str(raw or "3").strip().lower()
        return 2 if text.startswith("2") else 3

    def _record(self, name: str, payload: Any = None) -> None:
        self._records.append((name, payload))

    # -- scenario helpers -----------------------------------------------------
    def _maybe_raise(self, step: str) -> None:
        for event in self.scenario.get("events") or []:
            if not isinstance(event, Mapping):
                continue
            kind = str(event.get("type") or "").lower()
            target = str(event.get("step") or "").lower()
            if kind in ("step_error", "error") and target == step.lower():
                raise RuntimeError(str(event.get("message") or f"injected fake error at {step}"))

    def _mesher_fixture(self) -> Dict[str, Any]:
        return dict(self.scenario.get("mesher") or {})

    def _zones_spec(self) -> List[Tuple[str, str]]:
        """Ordered ``(zone_name, family)`` derived from config + scenario."""
        zones: List[Tuple[str, str]] = []
        seen: Dict[str, str] = {}
        boundaries = {}
        if self.cfg is not None:
            try:
                boundaries = dict(getattr(getattr(self.cfg, "boundary", None),
                                          "boundaries", None) or {})
            except Exception:  # noqa: BLE001
                boundaries = {}
        omit_names = {str(z) for z in (self.scenario.get("omit_zones") or [])}
        names = list(boundaries.keys())
        if self.scenario.get("omit_first_configured") and names:
            omit_names.add(str(names[0]))

        def _add(name: str, family: str) -> None:
            if name in seen:
                return
            seen[name] = family
            zones.append((name, family))

        for name, spec in boundaries.items():
            if str(name) in omit_names:
                continue
            btype = str((spec or {}).get("type") if isinstance(spec, Mapping) else "")
            family = _FAMILY_BY_TYPE.get(
                btype.replace("_", "-").strip().lower(), "wall")
            _add(str(name), family)
        if self.cfg is not None:
            try:
                for z in list(getattr(getattr(self.cfg, "results", None), "forces", None) or []):
                    if str(z) not in omit_names:
                        _add(str(z), "wall")
            except Exception:  # noqa: BLE001
                pass
        scenario_zones = self.scenario.get("zones")
        if isinstance(scenario_zones, Mapping):
            for family, items in scenario_zones.items():
                fam = _FAMILY_BY_TYPE.get(str(family).replace("_", "-").lower(),
                                          str(family))
                for item in (items or []):
                    if str(item) not in omit_names:
                        _add(str(item), fam)
        if not zones:
            mesher_zones = self._mesher_fixture().get("face_zones")
            if isinstance(mesher_zones, (list, tuple)) and mesher_zones:
                for item in mesher_zones:
                    name = str(item)
                    low = name.lower()
                    if "inlet" in low:
                        family = "velocity_inlet"
                    elif "outlet" in low:
                        family = "pressure_outlet"
                    elif "far" in low:
                        family = "pressure_far_field"
                    elif "sym" in low:
                        family = "symmetry"
                    else:
                        family = "wall"
                    _add(name, family)
        if not zones:
            for name, family in (("wall", "wall"), ("inlet", "velocity_inlet"),
                                 ("outlet", "pressure_outlet"),
                                 ("farfield", "pressure_far_field")):
                _add(name, family)
        return zones

    def _bounds(self) -> Dict[str, List[float]]:
        fixture = self._mesher_fixture().get("bbox")
        if isinstance(fixture, Mapping):
            return {axis: [float(v[0]), float(v[1])]
                    for axis, v in fixture.items()
                    if isinstance(v, (list, tuple)) and len(v) >= 2}
        return {"x": [-0.5, 1.5], "y": [-0.5, 0.5], "z": [0.0, 0.1]}

    def _build_residual_layout(self) -> Dict[str, Any]:
        res = dict(self.scenario.get("residuals") or {})
        equations = [str(e) for e in (res.get("equations") or DEFAULT_EQUATIONS)]
        if self.cfg is not None and getattr(getattr(self.cfg, "fluid", None), "energy", False):
            if "energy" not in equations:
                equations.append("energy")
        return {
            "equations": equations,
            "start": float(res.get("start", 1.0) or 1.0),
            "end": float(res.get("end", 1e-5)),
        }

    # -- settings tree --------------------------------------------------------
    def _build_settings(self) -> _FlexNode:
        root = _FlexNode()
        setup = root.add_child("setup")
        general = setup.add_child("general")
        solver = general.add_child(
            "solver", guard=self._maybe_raise,
            step_guards={"type": "set_solver_type", "time": "set_solver_time"})
        solver.attach("type", "pressure-based")
        solver.attach("time", "steady")
        solver.attach("precision", "double")
        solver.attach("dimension", self.dimension)
        operating = general.add_child(
            "operating_conditions",
            guard=lambda *_: self._maybe_raise("set_operating_conditions"))
        operating.attach("operating_pressure", 101325.0)
        gravity = operating.add_child("gravity")
        gravity.attach("enable", False)
        for axis, default in (("x", 0.0), ("y", -9.81), ("z", 0.0)):
            gravity.attach(axis, default)

        models = setup.add_child("models")
        energy = models.add_child("energy",
                                  guard=lambda *_: self._maybe_raise("set_energy"))
        energy.set_child("enabled", _FlexNode(value=False))
        viscous = models.add_child("viscous")
        viscous.set_child("model", _FlexNode(
            value="laminar",
            allowed=["inviscid", "laminar", "k-omega", "k-omega-sst",
                     "k-epsilon", "spalart-allmaras"]))
        radiation = models.add_child("radiation")
        radiation.set_child("model", _FlexNode(value="none",
                                               allowed=["none", "s2s", "p1", "do"]))
        multiphase = models.add_child("multiphase")
        multiphase.set_child("model", _FlexNode(value="none",
                                                allowed=["none", "vof", "mixture", "eulerian"]))
        # fallback used by tools.set_viscous_model when execute_tui fails
        fallback_viscous = setup.add_child("viscous_model")
        fallback_viscous.set_child("viscosity_model", _FlexNode(value="laminar"))

        materials = setup.add_child("materials")
        fluid = materials.add_child(
            "fluid",
            guard=lambda *_: self._maybe_raise("set_material"))
        material_names = ["air"]
        fluid._call_returns = lambda: list(material_names)
        air = fluid.add_child("air")
        for prop, default in (("density", 1.225), ("viscosity", 1.789e-5),
                              ("thermal_conductivity", 0.0242),
                              ("specific_heat", 1006.43)):
            prop_node = air.add_child(prop)
            prop_node.attach("option", "constant" if prop != "density" else "ideal-gas")
            prop_node.attach("value", float(default))

        bc = _BoundaryConditionsNode(self.dimension, self)
        for name, family in self._zones_spec():
            bc.add_zone(name, family)
        setup.set_child("boundary_conditions", bc)

        ref_values = setup.add_child("reference_values")
        ref = {}
        if self.cfg is not None:
            try:
                ref = dict(getattr(getattr(self.cfg, "results", None), "reference", None) or {})
            except Exception:  # noqa: BLE001
                ref = {}
        for key, default in (("area", 1.0), ("length", 1.0), ("velocity", 0.0),
                             ("density", 1.225)):
            ref_node = ref_values.add_child(key)
            ref_node.attach("value", float(ref.get(key, default) or default))

        # ----- settings.file -------------------------------------------------
        file_node = root.add_child("file")
        file_node.attach("read_mesh", self._read_mesh)
        auto_save = file_node.add_child(
            "auto_save", guard=lambda *_: self._maybe_raise("set_autosave"))
        auto_save.attach("root_name", "")
        auto_save.attach("data_frequency", 0)
        export_node = file_node.add_child(
            "export", guard=lambda *_: self._maybe_raise("export_plane_pressure"))
        export_node.attach("ascii", self._export_ascii)

        # ----- settings.solution --------------------------------------------
        solution = root.add_child("solution")
        methods = solution.add_child("methods")
        pvc = methods.add_child(
            "p_v_coupling", guard=lambda *_: self._maybe_raise("set_pv_coupling"))
        pvc.attach("flow_scheme", "SIMPLE")
        run_calc = solution.add_child("run_calculation")
        transient_init = self.scenario.get("transient") or {}
        tc = run_calc.add_child(
            "transient_controls",
            guard=lambda *_: self._maybe_raise("set_transient_controls"))
        tc.attach("time_step_size", float(transient_init.get("time_step_s", 0.0) or 0.0))
        tc.attach("number_of_time_steps", 0)
        tc.attach("total_time", 0.0)
        tc.attach("max_iter_per_time_step",
                  int(transient_init.get("inner_iterations", 20) or 20))
        monitor = solution.add_child(
            "monitor", guard=lambda *_: self._maybe_raise("set_monitors"))
        residual = monitor.add_child("residual")
        equations = residual.add_child("equations")
        eq_names = list(self._residuals_meta["equations"])
        equations._call_returns = lambda: list(eq_names)
        for eq_name in eq_names:
            eq_node = equations.add_child(eq_name)
            eq_node.attach("check_convergence", False)
            eq_node.attach("absolute_criteria", 1e-3)
        report_plots = monitor.add_child("report_plots")
        report_plots.attach("create", self._create_report_plot)
        report_defs = solution.add_child("report_definitions")
        categories = {"forces": ["cl-monitor", "cd-monitor"], "surface": []}
        report_defs._call_returns = lambda: list(categories.keys())
        for cat, members in categories.items():
            cat_node = report_defs.add_child(cat)
            cat_node._call_returns = list(members)
            for member in members:
                cat_node.add_child(member, call_returns=[])

        # ----- settings.results ---------------------------------------------
        results = root.add_child("results")
        report = results.add_child("report")
        report.attach("get_forces", self._get_forces)
        report.set_child("surface_integrals", _FlexNode())
        report.surface_integrals.attach("get_area_weighted_avg",
                                        _SurfaceIntegrals(self).get_area_weighted_avg)
        graphics = results.add_child("graphics")
        graphics.set_child("contour", _ContourFactoryNode(self))
        graphics.set_child("picture", _PictureNode(self))
        return root

    def _create_report_plot(self, name: Any = "", **kwargs: Any) -> _FlexNode:
        self._maybe_raise("monitor.report_plots")
        node = _FlexNode()
        node.attach("report_definition", str(name))
        return node

    # -- settings.file / mesh / tui methods ----------------------------------
    def _read_mesh(self, file_name: Any = "", **kwargs: Any) -> None:
        self._maybe_raise("read_case")
        path = Path(str(file_name))
        if not path.is_file() and not self.scenario.get("allow_missing_files"):
            raise FileNotFoundError(f"mesh file not found: {path}")
        self._case_loaded = True
        self._read_case_path = str(path)
        self._record("read_mesh", str(path))

    def _export_ascii(self, file_name: Any = "", **kwargs: Any) -> None:
        self._maybe_raise("export_plane_pressure")
        path = Path(str(file_name))
        path.parent.mkdir(parents=True, exist_ok=True)
        surfaces = kwargs.get("surface_name_list") or []
        path.write_text(
            "x,y,z,pressure\n0,0,0,101325\n0.5,0,0,101320\n1,0,0,101310\n",
            encoding="utf-8")
        self._record("export_ascii", {"file": str(path), "surfaces": list(surfaces)})

    def _mesh_check(self) -> None:
        self._maybe_raise("mesh.check")
        bbox = self._bounds()
        self.transcript.emit("Domain extents:")
        for axis in ("x", "y", "z"):
            lo, hi = bbox.get(axis, [0.0, 1.0])
            self.transcript.emit(
                f"  {axis}-coordinate: min (m) = {lo:.6e}, max (m) = {hi:.6e}")
        metrics = self._mesher_fixture().get("quality_metrics") or {}
        if metrics:
            self.transcript.emit(
                f"Minimum orthogonal quality = {float(metrics.get('min_orthogonal_quality', 0.42)):.6g}")
            self.transcript.emit(
                f"Maximum skewness = {float(metrics.get('max_skewness', 0.38)):.6g}")

    def _read_case(self, path: Any) -> None:
        self._maybe_raise("read_case")
        raw = str(path).strip().strip('"')
        path_obj = Path(raw)
        if not path_obj.is_file() and not self.scenario.get("allow_missing_files"):
            raise FileNotFoundError(f"case file not found: {raw}")
        self._case_loaded = True
        self._read_case_path = raw
        self._record("read_case", raw)

    def _read_data(self, path: Any) -> None:
        self._maybe_raise("read_data")
        raw = str(path).strip().strip('"')
        path_obj = Path(raw)
        if not path_obj.is_file() and not self.scenario.get("allow_missing_files"):
            raise FileNotFoundError(f"data file not found: {raw}")
        self._data_loaded = True
        self._read_data_path = raw
        restart = self.scenario.get("restart") or {}
        if isinstance(restart, Mapping):
            if restart.get("start_time_s") is not None:
                self._flow_time = float(restart["start_time_s"])
            if restart.get("start_step_index") is not None:
                self._time_step = int(restart["start_step_index"])
            start_flow = restart.get("start_flow_time_s")
            if start_flow is not None:
                self._flow_time = float(start_flow)
        self._record("read_data", raw)

    def _write_case_data(self, path: Any) -> None:
        self._maybe_raise("write_case")
        raw = str(path).strip().strip('"')
        case_path = Path(raw)
        dat_path = _data_sibling(case_path)
        header = f"CFDAutoPipe simulated placeholder\nscenario={self.scenario_name}\n"
        _write_placeholder(case_path, header + f"kind=case path={case_path.name}\n")
        if dat_path != case_path:
            _write_placeholder(dat_path, header + f"kind=data path={dat_path.name}\n")
        self._record("write_case", str(case_path))
        for extra in self.scenario.get("result_files") or []:
            # Placeholder result files land next to the written case.
            extra_path = case_path.parent / str(extra)
            if extra_path.resolve() != case_path.resolve() and extra_path.resolve() != dat_path.resolve():
                _write_placeholder(extra_path, header + f"kind=fixture path={extra_path.name}\n")

    # -- iteration ------------------------------------------------------------
    def _curve_value(self, eq_index: int, i: int, n: int,
                     start: float, end: float, curve: str) -> float:
        n = max(1, int(n))
        frac = i / float(n)
        if curve == "diverge":
            # geometric growth from start to end across n rows
            if start > 0 and end > start:
                ratio = (end / start) ** (1.0 / n)
                base = start * (ratio ** i)
            else:
                base = start * (2.0 ** i)
        elif curve == "plateau":
            base = end + (start - end) * math.exp(-4.0 * frac)
        else:
            if start > 0 and end > 0:
                base = start * ((end / start) ** frac)
            else:
                base = start + (end - start) * frac
        # deterministic per-equation scale from seed (kept away from last row jitter)
        scale = 1.0 + 0.05 * math.sin((self.seed + eq_index * 7) * 0.7)
        if eq_index == 0:
            scale = 1.0
        value = max(0.0, base * scale)
        return float(f"{value:.6e}") if math.isfinite(value) else 1.0e30

    def _emit_table(self, rows: List[List[float]], base_iter: int = 1) -> None:
        equations = list(self._residuals_meta["equations"])
        self.transcript.emit("iter  " + "  ".join(equations))
        divergence_events = [
            ev for ev in (self.scenario.get("events") or [])
            if isinstance(ev, Mapping) and str(ev.get("type") or "").lower() == "divergence"
        ]
        fractions = []
        for ev in divergence_events:
            try:
                fractions.append((float(ev.get("at_iteration_fraction", 1.0)),
                                  str(ev.get("message") or "divergence detected")))
            except (TypeError, ValueError):
                continue
        for idx, values in enumerate(rows):
            if self._closed.is_set():
                return
            self.transcript.emit(
                f"{base_iter + idx:5d}  " + "  ".join(f"{v:.6e}" for v in values))
            if rows:
                current_fraction = (idx + 1) / float(len(rows))
                for threshold, message in fractions:
                    if current_fraction + 1e-12 >= threshold:
                        self.transcript.emit(message)
                        fractions = [(t, m) for (t, m) in fractions if t > threshold]

    def _sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        deadline = time.monotonic() + float(seconds)
        while not self._closed.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.02, remaining))

    def _iterate(self, n: int, *, time_steps: Optional[int] = None) -> None:
        self._maybe_raise("iterate")
        n = max(0, int(n))
        timing = self.scenario.get("timing") or {}
        first_delay = float(timing.get("first_message_delay_s", 0) or 0)
        if first_delay > 0:
            self._sleep(first_delay)
        if self._closed.is_set():
            return
        per_iter = float(timing.get("per_iteration_ms", 0) or 0) / 1000.0
        curve = str(self.scenario.get("residual_curve") or "monotonic_decay").lower()
        equations = list(self._residuals_meta["equations"])
        start = float(self._residuals_meta["start"])
        end = float(self._residuals_meta["end"])
        convergence = self.scenario.get("convergence") or {}
        emit_marker = bool(convergence.get("marker", convergence.get("converged", False)))

        if time_steps is None:
            if n <= 0:
                return
            rows: List[List[float]] = []
            for i in range(1, n + 1):
                rows.append([self._curve_value(eq_i, i, n, start, end, curve)
                             for eq_i in range(len(equations))])
            base = self._iter_done + 1
            # emit row-by-row so pollers/streams observe live progress
            self.transcript.emit("iter  " + "  ".join(equations))
            divergence_events = [
                ev for ev in (self.scenario.get("events") or [])
                if isinstance(ev, Mapping) and str(ev.get("type") or "").lower() == "divergence"
            ]
            fractions = []
            for ev in divergence_events:
                try:
                    fractions.append((float(ev.get("at_iteration_fraction", 1.0)),
                                      str(ev.get("message") or "divergence detected")))
                except (TypeError, ValueError):
                    continue
            for idx, values in enumerate(rows):
                if self._closed.is_set():
                    return
                if per_iter > 0 and idx > 0:
                    self._sleep(per_iter)
                if self._closed.is_set():
                    return
                self.transcript.emit(
                    f"{base + idx:5d}  " + "  ".join(f"{v:.6e}" for v in values))
                if self._closed.is_set():
                    return
                frac = (idx + 1) / float(len(rows))
                remaining = []
                for threshold, message in fractions:
                    if frac + 1e-12 >= threshold:
                        self.transcript.emit(message)
                    else:
                        remaining.append((threshold, message))
                fractions = remaining
            self._iter_done += n
            if emit_marker and not self._closed.is_set():
                self.transcript.emit("solution is converged")
            self._record("iterate", n)
            return

        steps = max(1, int(time_steps))
        transient = self.scenario.get("transient") or {}
        applied_dt = 0.0
        try:
            applied_dt = float(
                self.settings.solution.run_calculation.transient_controls.time_step_size)
        except Exception:  # noqa: BLE001
            applied_dt = 0.0
        if applied_dt > 0:
            self._transient_dt = applied_dt
        elif self._transient_dt <= 0:
            self._transient_dt = float(
                (transient.get("time_step_s", 0.0) if transient else 0.0) or 0.0)
        if self._transient_dt <= 0:
            self._transient_dt = 1.0
        inner = max(1, n)
        for _ in range(steps):
            if self._closed.is_set():
                return
            self._time_step += 1
            self._flow_time += self._transient_dt
            self.transcript.emit(
                f"Flow time = {self._flow_time:.6g}s, time step = {self._time_step}")
            rows: List[List[float]] = []
            for i in range(1, inner + 1):
                rows.append([self._curve_value(eq_i, i, inner, start, end, curve)
                             for eq_i in range(len(equations))])
            self.transcript.emit("iter  " + "  ".join(equations))
            for idx, values in enumerate(rows):
                if self._closed.is_set():
                    return
                if per_iter > 0 and idx > 0:
                    self._sleep(per_iter)
                if self._closed.is_set():
                    return
                self.transcript.emit(
                    f"{idx + 1:5d}  " + "  ".join(f"{v:.6e}" for v in values))
            self._record("dual_time_iterate", {"time_steps": 1, "inner": inner})

    # -- results --------------------------------------------------------------
    def _get_forces(self, **kwargs: Any) -> Dict[str, Any]:
        self._maybe_raise("report_forces")
        option = str(kwargs.get("option") or "forces").lower()
        zones = [str(z) for z in (kwargs.get("wall_zones") or [])]
        if not zones:
            # use all live wall zones as fallback
            bc = self.setup.boundary_conditions
            wall = bc._family_nodes.get("wall")
            zones = list(wall._children.keys()) if wall is not None else []
        if option.startswith("moment"):
            moments = self.scenario.get("moments") or {}
            net_m = _vec3(moments.get("net_total_moment"))
            net_c = _vec3(moments.get("net_total_moment_coeff"))
            if not zones:
                return {}
            share = 1.0 / len(zones)
            out: Dict[str, Any] = {}
            for zone in zones:
                out[zone] = {
                    "total-moment": [v * share for v in net_m],
                    "total-moment-coeff": [v * share for v in net_c],
                }
            return out
        forces = self.scenario.get("forces") or {}
        net_total = _vec3(forces.get("net_total"))
        net_p = forces.get("net_pressure")
        net_v = forces.get("net_viscous")
        if net_p is None or net_v is None:
            net_p = [0.7 * v for v in net_total]
            net_v = [v - p for v, p in zip(net_total, net_p)]
        net_p = _vec3(net_p)
        net_v = _vec3(net_v)
        if not zones:
            return {}
        share = 1.0 / len(zones)
        out = {}
        for zone in zones:
            p = [v * share for v in net_p]
            v = [x * share for x in net_v]
            t = [a + b for a, b in zip(p, v)]
            out[zone] = {"pressure-force": p, "viscous-force": v,
                         "total-force": t}
        return out

    # -- generic TUI ----------------------------------------------------------
    def execute_tui(self, command: Any) -> Any:
        text = str(command)
        self._maybe_raise("execute_tui")
        self._maybe_raise("set_viscous_model")
        self._maybe_raise("tui")
        if "/define/models/viscous/" in text.lower():
            self._maybe_raise("set_viscous_model")
        self._tui_commands.append(text)
        self._record("execute_tui", text)
        match = re.search(r"/define/models/viscous/([^?\s]+)\?", text, re.I)
        if match:
            try:
                self.setup.models.viscous.model = match.group(1)
            except Exception:  # noqa: BLE001
                pass
        return None

    def _run_custom_tui(self, commands: Sequence[str]) -> None:
        for command in commands:
            for event in self.scenario.get("events") or []:
                if not isinstance(event, Mapping):
                    continue
                if str(event.get("type") or "").lower() != "step_error":
                    continue
                step = str(event.get("step") or "").lower()
                if step in ("custom_tui", "tui") and str(event.get("command") or command) in str(command):
                    raise RuntimeError(str(event.get("message") or "injected custom_tui error"))
            self._tui_commands.append(str(command))

    # -- lifecycle ------------------------------------------------------------
    def exit(self) -> None:
        self._closed.set()
        self._record("exit", None)

    close = exit

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def __enter__(self) -> "FakeFluentSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.exit()


class _ContourFactoryNode(_FlexNode):
    def __init__(self, session: "FakeFluentSession") -> None:
        super().__init__()
        factory = _ContourFactory(session)
        self._factory = factory
        self.attach("create", factory.create)
        self.attach("delete", factory.delete)


class _PictureNode(_FlexNode):
    def __init__(self, session: "FakeFluentSession") -> None:
        super().__init__()
        picture = _Picture(session)
        self.attach("save_picture", picture.save_picture)


def launch_fake_session(cfg: Any = None, *, scenario: Optional[str] = None,
                        seed: Optional[int] = None,
                        overrides: Optional[Mapping[str, Any]] = None,
                        **kwargs: Any) -> FakeFluentSession:
    """Create one deterministic fake session for ``cfg``."""
    name = scenario
    if name is None and cfg is not None:
        name = getattr(cfg, "_cfa_fake_scenario", None) or None
    if name is None:
        name = scenario_from_env()
    loaded = load_scenario(name, seed=seed, overrides=overrides)
    return FakeFluentSession(
        cfg, loaded, scenario_name=str(loaded.get("scenario") or name),
        dimension=kwargs.get("dimension"), mode=kwargs.get("mode", "solver"),
        ui_mode=kwargs.get("ui_mode", "no_gui"),
        processor_count=kwargs.get("processor_count"))
