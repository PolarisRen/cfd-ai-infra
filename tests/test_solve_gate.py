"""Review slice 1: fail-closed gates (P0-1/P0-2/P0-3).

Locks:
  1. a failed EARLY step (plan breaks before iterate) -> run_fluent_plan returns
     success=False, NO post-processing/report;
  2. illegal config -> execute returns status="bad_config" (cli maps to exit 2);
  3. unverified backend -> the batch completion marker is NOT written.

Run: python tests/test_solve_gate.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.service.solve as S              # noqa: E402
import cfdautopipe.tools as T                       # noqa: E402
import cfdautopipe.cli as cli                       # noqa: E402
from cfdautopipe import run_approval as RA          # noqa: E402
from cfdautopipe.config import SimulationConfig     # noqa: E402


class _Tr:
    def register_callback(self, cb):
        return 1

    def start(self):
        pass

    def stop(self):
        pass

    def unregister_callback(self, cb):
        pass


class _Sess:
    def __init__(self):
        self.transcript = _Tr()

    def exit(self):
        pass


def test_1_early_step_failure_no_report():
    import cfdautopipe.procguard as pg

    orig = (S.launch_fluent, T.apply_plan, S._write_residual_meta, pg.GUARD.close)
    S.launch_fluent = lambda *a, **k: _Sess()
    T.apply_plan = lambda sess, plan, **k: [
        {"step": {"tool": "set_boundary"}, "ok": False, "error": "boom"}]
    S._write_residual_meta = lambda *a, **k: None
    pg.GUARD.close = lambda *a, **k: None
    try:
        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({
                "name": "t", "output_dir": td, "geometry": {"file": "x"}})
            rep = S.run_fluent_plan(cfg, approval=RA.create_approval(
                cfg, approved_by="test", source="user_conversation"))
    finally:
        (S.launch_fluent, T.apply_plan, S._write_residual_meta, pg.GUARD.close) = orig
    assert rep["success"] is False, rep
    assert "step failed" in rep["message"], rep
    assert "CL" not in rep and "forces_complete" not in rep


def test_2_illegal_config_bad_config():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "t", "output_dir": td, "geometry": {"file": "x"},
            "boundary": {"boundaries": {"in1": {"type": "velocity-inlet"}}}})
        rep = S.execute(cfg, approval=RA.create_approval(
            cfg, approved_by="test", source="user_conversation"))
        # inlet without magnitude -> validation error
    assert rep["success"] is False and rep.get("status") == "bad_config", rep
    assert cli._classify_failure(rep) == cli.EXIT_CONFIG


def test_3_unverified_no_completion_marker():
    orig = S.execute
    S.execute = lambda case, **k: {"name": case.name, "success": False,
                                   "message": "[unverified] journal ...",
                                   "files": []}
    try:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "c1"
            d.mkdir(parents=True, exist_ok=True)
            case = SimulationConfig.from_dict({"name": "c1",
                                               "output_dir": str(d)})
            S.run_case_series([case])
            marker = S.completion_marker_path(case).is_file()
    finally:
        S.execute = orig
    assert marker is False


if __name__ == "__main__":
    test_1_early_step_failure_no_report()
    test_2_illegal_config_bad_config()
    test_3_unverified_no_completion_marker()
    print("all solve-gate tests passed")
