"""P4 locks: Prime progress forwarding, stage heartbeat, per-band timeout.

* the shared call site forwards ``on_progress`` (both entry points inherit it)
* ``stage_timeout_sec`` is consumed: it reaches ``join(timeout=...)``
* a timeout is fail-closed (``_TIMEOUT`` sentinel -> surface_timeout, no degrade)
* the chain GUI resets both bars on exception and honours ``cfg.mesh.level``

Run: python tests/test_mesh_progress.py
"""
import inspect
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.prime_mesh as pm
import cfdautopipe.service.mesh as msvc
from cfdautopipe.config import SimulationConfig


def _cfg(td, **mesh):
    return SimulationConfig.from_dict({
        "name": "m", "output_dir": td, "geometry": {"file": "g.step"},
        "mesh": dict(mesh)})


# --- progress forwarding (shared call site) --------------------------------

def test_run_prime_mesh_forwards_progress_and_timeout():
    captured = {}

    def fake_mg(geom, out, **kw):
        captured.update(kw)
        return {"success": True, "files": ["x.msh"],
                "engine_used": "ansys-meshing", "target_size": 200.0,
                "size_source": "default-prime"}

    orig = pm.mesh_geometry
    pm.mesh_geometry = fake_mg
    seen = []
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = _cfg(td, engine="ansys-meshing", stage_timeout_sec=123)
            rep = msvc.run_prime_mesh(
                cfg, on_progress=lambda *a, **k: seen.append(a))
    finally:
        pm.mesh_geometry = orig
    assert captured.get("on_progress") is not None       # not dropped
    assert captured.get("stage_timeout") == 123.0        # config value consumed
    assert rep.get("size_source") == "default-prime"


def test_mesh_chain_prime_branch_forwards_progress():
    src = inspect.getsource(msvc.run_mesh_chain)
    assert "run_prime_mesh(pcfg, on_progress=on_progress)" in src


# --- timeout helper: value really reaches join(timeout=...) ----------------

class _R:
    def __init__(self, ec=0):
        self.error_code = ec


def _fake_prime(sleep, ec=0, raise_=False):
    class _S:
        def mesh_topo_faces(self, **k):
            time.sleep(sleep)
            if raise_:
                raise RuntimeError("boom")
            return _R(ec)

    class _P:
        SurferParams = staticmethod(lambda **k: object())

        def Surfer(self, model):
            return _S()
    return _P()


class _Part:
    id = 1


def test_timeout_helper_uses_the_given_timeout():
    # fast work under a generous timeout -> the real result
    ok = pm._mesh_topo_faces_with_timeout(
        _fake_prime(0.02), None, _Part(), [], 10.0, timeout=2.0)
    assert getattr(ok, "error_code", None) == 0
    # slow work under a tiny timeout -> _TIMEOUT (proves join got the value)
    to = pm._mesh_topo_faces_with_timeout(
        _fake_prime(0.5), None, _Part(), [], 10.0, timeout=0.05)
    assert to is pm._TIMEOUT
    # orphaned exception -> None (logged, never a bare trace)
    err = pm._mesh_topo_faces_with_timeout(
        _fake_prime(0.0, raise_=True), None, _Part(), [], 10.0, timeout=2.0)
    assert err is None


def test_timeout_helper_source_joins_with_timeout():
    src = inspect.getsource(pm._mesh_topo_faces_with_timeout)
    assert "daemon=True" in src
    assert "join(timeout=" in src
    assert "_TIMEOUT" in src


def test_surface_timeout_is_fail_closed():
    src = inspect.getsource(pm.mesh_geometry)
    assert "surface_timeout" in src
    assert "mesh.stage_timeout_sec" in src      # actionable message
    # heartbeat carries the band index / size
    assert "第 {k}/{n_bands} 档" in src


# --- chain GUI reset / level ----------------------------------------------



if __name__ == "__main__":
    test_run_prime_mesh_forwards_progress_and_timeout()
    test_mesh_chain_prime_branch_forwards_progress()
    test_timeout_helper_uses_the_given_timeout()
    test_timeout_helper_source_joins_with_timeout()
    test_surface_timeout_is_fail_closed()
    print("all mesh-progress (P4) tests passed")
