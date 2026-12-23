"""Solver backend selection: real PyFluent vs explicit development fake.

This module is the single place that decides which solver backend a run uses.
Production defaults stay unchanged: ``auto`` resolves to the real PyFluent
path and never silently selects the fake backend. The fake backend is only
reachable through an explicit CLI ``--backend fake|mock``, the environment
variable ``CFDAUTOPIPE_SOLVER_BACKEND=fake``, or the development flag
``CFDAUTOPIPE_DEV_FAKE=1``.

Importing this module never imports ``ansys.*``. The real backend imports
PyFluent lazily inside :func:`launch_real_session`, so a machine without
ANSYS can import and exercise the fake backend, reporting, snapshots and the
rest of the offline test baseline.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping, Optional

#: canonical backend names accepted by the public API.
SOLVER_BACKENDS = ("auto", "pyfluent", "journal", "fake")

#: CLI/UI aliases -> canonical backend name.
_BACKEND_ALIASES = {
    "auto": "auto",
    "pyfluent": "pyfluent",
    "real": "pyfluent",
    "journal": "journal",
    "fake": "fake",
    "mock": "fake",
    "test": "fake",
}

ENV_SOLVER_BACKEND = "CFDAUTOPIPE_SOLVER_BACKEND"
ENV_DEV_FAKE = "CFDAUTOPIPE_DEV_FAKE"
ENV_FAKE_SCENARIO = "CFDAUTOPIPE_FAKE_SCENARIO"
ENV_FAKE_SEED = "CFDAUTOPIPE_FAKE_SEED"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


class SolverUnavailable(RuntimeError):
    """The selected real solver backend cannot be imported/started."""


@dataclass(frozen=True)
class BackendSelection:
    """Result of resolving a backend request.

    ``name`` is the canonical resolved backend. ``requested`` keeps the raw
    request (CLI argument or env value) for diagnostics/provenance, and
    ``source`` names where the decision came from (``cli``/``env``/``default``).
    """

    name: str
    requested: str = "auto"
    source: str = "default"
    simulated: bool = False
    scenario: Optional[str] = None


def normalize_backend_name(value: Any) -> str:
    """Return the canonical backend name or raise :class:`ValueError`."""
    raw = str(value or "auto").strip().lower()
    canonical = _BACKEND_ALIASES.get(raw)
    if canonical is None:
        raise ValueError(
            f"unknown solver backend {value!r}; expected one of "
            f"{', '.join(SOLVER_BACKENDS)} (aliases: mock, real)")
    return canonical


def scenario_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    """Scenario name selected for the fake backend (default steady_converge)."""
    source = os.environ if env is None else env
    raw = str(source.get(ENV_FAKE_SCENARIO) or "").strip()
    return raw or "steady_converge"


def seed_from_env(env: Optional[Mapping[str, str]] = None) -> Optional[int]:
    source = os.environ if env is None else env
    raw = str(source.get(ENV_FAKE_SEED) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def resolve_backend(backend: Any = None, *,
                    env: Optional[Mapping[str, str]] = None) -> BackendSelection:
    """Resolve CLI argument + environment to one concrete backend.

    Priority: explicit non-auto argument > ``CFDAUTOPIPE_SOLVER_BACKEND`` >
    ``CFDAUTOPIPE_DEV_FAKE=1`` > ``auto``. ``auto`` never resolves to fake.
    """
    source_env = os.environ if env is None else env
    requested = str(backend if backend is not None else "").strip().lower()
    explicit = requested not in ("", "auto")
    if explicit:
        canonical = normalize_backend_name(requested)
        return BackendSelection(
            name=canonical, requested=requested, source="cli",
            simulated=canonical == "fake",
            scenario=(scenario_from_env(source_env) if canonical == "fake" else None))

    env_raw = str(source_env.get(ENV_SOLVER_BACKEND) or "").strip()
    if env_raw and env_raw.lower() != "auto":
        canonical = normalize_backend_name(env_raw)
        return BackendSelection(
            name=canonical, requested=env_raw, source="env",
            simulated=canonical == "fake",
            scenario=(scenario_from_env(source_env) if canonical == "fake" else None))

    dev_fake = str(source_env.get(ENV_DEV_FAKE) or "").strip().lower()
    if dev_fake in _TRUTHY:
        return BackendSelection(
            name="fake", requested=dev_fake, source="env",
            simulated=True, scenario=scenario_from_env(source_env))

    return BackendSelection(name="auto", requested="auto", source="default",
                            simulated=False, scenario=None)


def select_backend(cfg: Any = None, backend: Any = None, *,
                   env: Optional[Mapping[str, str]] = None) -> BackendSelection:
    """Resolve a backend for a config + optional per-call override.

    ``cfg`` may carry the already-resolved backend set by ``service.execute``
    (so downstream stages such as meshing follow the same decision).
    """
    effective = backend
    if effective is None and cfg is not None:
        attr = getattr(cfg, "_cfa_solver_backend", None)
        if attr not in (None, "", "auto"):
            effective = attr
    selection = resolve_backend(effective, env=env)
    if cfg is not None:
        scenario_attr = getattr(cfg, "_cfa_fake_scenario", None)
        if selection.simulated and scenario_attr and selection.scenario == scenario_from_env(env):
            selection = BackendSelection(
                name=selection.name, requested=selection.requested,
                source=selection.source, simulated=True,
                scenario=str(scenario_attr))
    return selection


def is_fake_selected(cfg: Any = None, backend: Any = None) -> bool:
    """True only when the explicit fake backend is selected."""
    return select_backend(cfg, backend).simulated


def _original_compat_launcher() -> Any:
    from cfdautopipe import pyfluent_compat

    return getattr(pyfluent_compat, "_ORIGINAL_LAUNCH_FLUENT",
                   pyfluent_compat.launch_fluent)


def real_backend_available(launch_fn: Any = None) -> bool:
    """Whether the real solver branch can run.

    An injected ``launch_fn`` (tests/development monkeypatching) counts as
    available so offline unit tests can exercise the real orchestration path
    without importing ``ansys``. Production uses the real compat wrapper and
    therefore requires ``ansys-fluent-core`` to be importable.
    """
    try:
        from cfdautopipe import pyfluent_compat

        if (launch_fn is not None
                and launch_fn is not _original_compat_launcher()):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        import ansys.fluent.core  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def launch_real_session(launch_fn: Any = None, **kwargs: Any) -> Any:
    """Launch a real Fluent session through ``pyfluent_compat.launch_fluent``.

    ``ansys.fluent.core`` is imported lazily. When tests inject a replacement
    ``launch_fn`` and ANSYS is not installed, the injected callable is still
    invoked (with ``None`` as the module argument) so existing monkeypatch
    based tests keep working without the commercial package.
    """
    from cfdautopipe import pyfluent_compat

    fn = launch_fn if launch_fn is not None else pyfluent_compat.launch_fluent
    try:
        import ansys.fluent.core as fl
    except Exception as exc:  # noqa: BLE001
        if fn is _original_compat_launcher():
            raise SolverUnavailable(
                f"ansys-fluent-core is not available: {exc}") from exc
        fl = None
    return fn(fl, **kwargs)


def launch_session(cfg: Any = None, *, backend: Any = None,
                   launch_fn: Any = None, **kwargs: Any) -> Any:
    """Launch a solver session through the selected backend.

    Fake requests are routed to :mod:`cfdautopipe.testing.fake_fluent`; the
    real path calls :func:`launch_real_session` (preserving all existing
    ``pyfluent_compat`` shims and test monkeypatch points).
    """
    selection = select_backend(cfg, backend)
    if selection.simulated:
        from cfdautopipe.testing.fake_fluent import launch_fake_session

        return launch_fake_session(cfg, scenario=selection.scenario, **kwargs)
    return launch_real_session(launch_fn=launch_fn, **kwargs)


def simulated_provenance(scenario: Optional[str] = None) -> dict:
    """Canonical provenance block for a simulated run."""
    block = {"backend": "fake", "simulated": True}
    if scenario:
        block["scenario"] = str(scenario)
    return block


def mark_simulated_result(result: Any, *, scenario: Optional[str] = None,
                          success_status: bool = True) -> Any:
    """Attach the simulated provenance fields to a solver result dict."""
    if not isinstance(result, dict):
        return result
    result["simulated"] = True
    result["backend"] = "fake"
    if scenario:
        result["scenario"] = str(scenario)
        result.setdefault("fake_scenario", str(scenario))
    previous = result.get("provenance")
    block = dict(previous) if isinstance(previous, dict) else {}
    block.update(simulated_provenance(scenario))
    result["provenance"] = block
    if success_status and result.get("success") and not result.get("status"):
        result["status"] = "simulated"
    return result


def is_simulated_result(result: Any) -> bool:
    """True when a result/snapshot mapping carries the simulated marker."""
    if not isinstance(result, Mapping):
        return False
    if result.get("simulated") is True:
        return True
    prov = result.get("provenance")
    if isinstance(prov, Mapping) and prov.get("simulated") is True:
        return True
    return False
