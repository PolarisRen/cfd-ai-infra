"""_apply_viscous wiring (correctness fix).

The fallback real path (run_fluent_real) must apply the configured viscous/
turbulence model - the plan path does (tools.set_viscous_model); silently
keeping the case's original model would be a wrong-physics run with no error.

Run: python tests/test_viscous_wiring.py
"""
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.service.solve as S
import cfdautopipe.tools as tools
from cfdautopipe.config import SimulationConfig


def _cfg(out, model="k-epsilon-standard"):
    return SimulationConfig.from_dict({
        "name": "v", "output_dir": str(out),
        "case_file": str(Path(out) / "c.cas.h5"),
        "fluid": {"viscosity_model": model, "time": "steady"},
        "solve": {"max_iterations": 5}})


class _TuiSess:
    """Explicit fake: execute_tui records; settings API is the fallback."""

    def __init__(self, fail_tui=False):
        self.calls = []
        self._fail = fail_tui
        self.setup = types.SimpleNamespace(
            viscous_model=types.SimpleNamespace(viscosity_model=None))

    def execute_tui(self, cmd):
        if self._fail:
            raise RuntimeError("tui unavailable")
        self.calls.append(cmd)


def test_apply_viscous_uses_tui():
    sess = _TuiSess()
    S._apply_viscous(sess, _cfg(Path(tempfile.mkdtemp())))
    assert sess.calls and "viscous" in sess.calls[0], sess.calls


def test_apply_viscous_falls_back_to_settings():
    sess = _TuiSess(fail_tui=True)
    S._apply_viscous(sess, _cfg(Path(tempfile.mkdtemp())))
    assert sess.setup.viscous_model.viscosity_model == "k-epsilon-standard"


def test_fallback_real_path_applies_viscous():
    patches = []

    def patch(obj, name, val):
        patches.append((obj, name, getattr(obj, name)))
        setattr(obj, name, val)

    recorded = []

    class _Sess:
        def __init__(self):
            self.tui = types.SimpleNamespace(
                file=types.SimpleNamespace(
                    read_case=lambda *a, **k: None,
                    write_case_data=lambda *a, **k: None),
                surface=types.SimpleNamespace())

        def exit(self):
            pass

    import cfdautopipe.procguard as procguard
    from cfdautopipe import procguard as _pg  # noqa: F401

    with tempfile.TemporaryDirectory() as td:
        Path(td, "c.cas.h5").write_text("x", encoding="utf-8")
        cfg = _cfg(Path(td))
        patch(S, "launch_fluent", lambda *a, **k: _Sess())
        # contract change (env/engineering slice): the four appliers now RETURN
        # a config_warnings list (and fail-closed on hard error) - the fallback
        # path must stay driveable with a minimal stub.
        patch(S, "_apply_viscous",
              lambda sess, cfg: (recorded.append(cfg.fluid.viscosity_model),
                                 [])[1])
        patch(S, "_apply_material", lambda sess, cfg: [])
        patch(S, "_apply_solver_type", lambda sess, cfg: [])
        patch(S, "_apply_energy", lambda sess, cfg: [])
        patch(tools, "_capture_iterate",
              lambda sess, n, **k: {"residuals": {}, "source": "",
                                    "converged": None, "timeout": False,
                                    "diverged": False})
        patch(S, "_extract_forces", lambda sess, cfg: {})
        patch(S, "_write_residual_meta", lambda *a, **k: None)
        patch(procguard.GUARD, "close", lambda *a, **k: None)
        from cfdautopipe import run_approval as RA

        approval = RA.create_approval(
            cfg, approved_by="unit-test", source="user_conversation")
        try:
            rep = S.run_fluent_real(cfg, approval=approval)
        finally:
            for obj, name, val in reversed(patches):
                setattr(obj, name, val)

    assert rep.get("success") is True, rep
    assert recorded == ["k-epsilon-standard"], recorded


if __name__ == "__main__":
    test_apply_viscous_uses_tui()
    test_apply_viscous_falls_back_to_settings()
    test_fallback_real_path_applies_viscous()
    print("all viscous-wiring tests passed")
