"""Backend resolution, aliases and default-safety locks for the fake backend.

# layer: fake-integration

Run: python tests/test_fake_backend_resolution.py
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import isolated_env  # noqa: E402
from cfdautopipe import cli, solver_backend as SB, service  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from webui import runner as webui_runner  # noqa: E402


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_default_auto_never_resolves_to_fake():
    with isolated_env(tempfile.mkdtemp()):
        sel = SB.resolve_backend(None)
        assert sel.name == "auto" and sel.simulated is False, sel
        assert SB.resolve_backend("auto").simulated is False
        assert SB.is_fake_selected(None) is False


def test_cli_backend_mock_and_fake_are_explicit_aliases():
    with isolated_env(tempfile.mkdtemp()):
        assert SB.resolve_backend("mock").name == "fake"
        assert SB.resolve_backend("mock").simulated is True
        assert SB.resolve_backend("fake").simulated is True
        assert SB.resolve_backend("real").name == "pyfluent"
        parser = cli.build_parser()
        args = parser.parse_args(["run", "case.yaml", "--backend", "mock"])
        assert args.backend == "mock"
        args2 = parser.parse_args(["run", "case.yaml", "--backend", "fake"])
        assert args2.backend == "fake"


def test_environment_selection_and_priority():
    with isolated_env(tempfile.mkdtemp()):
        os.environ["CFDAUTOPIPE_SOLVER_BACKEND"] = "fake"
        sel = SB.resolve_backend(None)
        assert sel.name == "fake" and sel.simulated is True and sel.source == "env"
        # explicit CLI override wins over environment
        cli_real = SB.resolve_backend("pyfluent")
        assert cli_real.name == "pyfluent" and cli_real.simulated is False
        os.environ.pop("CFDAUTOPIPE_SOLVER_BACKEND", None)
        os.environ["CFDAUTOPIPE_DEV_FAKE"] = "1"
        dev = SB.resolve_backend(None)
        assert dev.name == "fake" and dev.simulated is True


def test_scenario_and_seed_env_are_read_deterministically():
    with isolated_env(tempfile.mkdtemp(),
                      CFDAUTOPIPE_SOLVER_BACKEND="fake",
                      CFDAUTOPIPE_FAKE_SCENARIO="steady_slow",
                      CFDAUTOPIPE_FAKE_SEED="123"):
        sel = SB.resolve_backend(None)
        assert sel.name == "fake" and sel.scenario == "steady_slow", sel
        from cfdautopipe.testing.fake_fluent import load_scenario

        sc = load_scenario(None)
        assert sc["scenario"] == "steady_slow"
        assert int(sc["seed"]) == 123
        # no environment contamination when a scenario name is explicit
        other = load_scenario("steady_converge", seed=7)
        assert other["scenario"] == "steady_converge" and int(other["seed"]) == 7


def test_unknown_backend_is_rejected_not_silently_auto():
    try:
        SB.resolve_backend("magic-solver")
    except ValueError as exc:
        assert "unknown solver backend" in str(exc)
    else:
        raise AssertionError("unknown backend must raise ValueError")


def test_mark_simulated_result_and_select_backend_from_cfg():
    with isolated_env(tempfile.mkdtemp()):
        cfg = SimulationConfig.from_dict({"name": "x", "output_dir": "out"})
        cfg._cfa_solver_backend = "fake"
        cfg._cfa_fake_scenario = "steady_diverge"
        sel = SB.select_backend(cfg, None)
        assert sel.name == "fake" and sel.simulated and sel.scenario == "steady_diverge"
        rep = SB.mark_simulated_result({"success": True, "message": "ok"},
                                       scenario="steady_diverge")
        assert rep["simulated"] is True and rep["backend"] == "fake"
        assert rep["status"] == "simulated"
        assert rep["provenance"]["backend"] == "fake"
        assert rep["provenance"]["simulated"] is True
        assert rep["provenance"]["scenario"] == "steady_diverge"
        assert SB.is_simulated_result(rep) is True
        assert SB.is_simulated_result({"success": True}) is False


def test_auto_without_ansys_returns_need_install_and_never_fake():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            from cfdautopipe.service import solve as S
            from _harness import base_config_dict

            cfg = SimulationConfig.from_dict(
                base_config_dict(td, name="default_safety"))
            with mock.patch.object(SB, "real_backend_available", return_value=False), \
                    mock.patch("cfdautopipe.envprobe.detect_latest", return_value=None):
                rep = service.execute(cfg, approval=_approval_for(cfg), backend="auto", auto_report=False)
        assert rep.get("success") is False, rep
        assert rep.get("status") == "need_install", rep
        assert not rep.get("simulated")


def test_webui_runner_passes_explicit_backend_argument():
    cmd = webui_runner.build_command("a b/case.yaml", auto_mesh=True, backend="mock")
    assert "--backend" in cmd and cmd[cmd.index("--backend") + 1] == "mock", cmd
    assert "a b/case.yaml" in cmd
    auto_cmd = webui_runner.build_command("x.yaml", auto_mesh=False, backend="auto")
    assert "--backend" not in auto_cmd, auto_cmd


def test_runner_does_not_import_ansys_during_fake_selection():
    # The fake backend module must be importable when ansys is blocked.
    for name in list(sys.modules):
        if name == "ansys" or name.startswith("ansys."):
            sys.modules.pop(name, None)
    with mock.patch.dict(sys.modules, {"ansys": None, "ansys.fluent": None}):
        with tempfile.TemporaryDirectory() as td:
            with isolated_env(td, CFDAUTOPIPE_SOLVER_BACKEND="fake"):
                sess = SB.launch_session(None, backend="fake")
                assert sess.simulated is True
                sess.exit()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend resolution tests passed ({len(fns)})")
