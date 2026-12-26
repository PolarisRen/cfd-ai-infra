"""Review slice 2: projection completeness + P0-3 hole + config_warnings wiring.

  * facet-with-a-case is NOT exempt from validation (real hole fix);
  * unverified/skip paths surface via config_warnings (residual1 + refinement);
  * run logfile is created (P0-5 日志可达).

Round-trip projection lock lives in test_config_roundtrip.py.

Run: python tests/test_slice2.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cfdautopipe.service.solve as S              # noqa: E402
import cfdautopipe.tools as T                       # noqa: E402
from cfdautopipe import run_approval as RA          # noqa: E402
from cfdautopipe.config import SimulationConfig     # noqa: E402


def test_hole_facet_with_case_still_validates():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        Path(td, "p.stl").write_text("solid\n", encoding="utf-8")
        Path(td, "c.cas.h5").write_text("x", encoding="utf-8")
        cfg = SimulationConfig.from_dict({
            "name": "t", "output_dir": td,
            "geometry": {"file": str(Path(td) / "p.stl")},
            "case_file": str(Path(td) / "c.cas.h5"),
            "boundary": {"boundaries": {"b": {"type": "velocity-inlet"}}}})
        rep = S.execute(cfg, approval=RA.create_approval(
            cfg, approved_by="test", source="user_conversation"))
        # invalid inlet -> validation, not facet route
    assert rep.get("status") == "bad_config", rep


def test_refinement_warning():
    cfg = SimulationConfig.from_dict({"name": "t",
                                      "mesh": {"refinement": {"box": 1}}})
    assert any("mesh.refinement" in w for w in S._config_static_warnings(cfg))
    assert S._config_static_warnings(
        SimulationConfig.from_dict({"name": "t"})) == []


def test_solver_time_failure_warns_not_silent():
    orig = T.set_solver_time
    T.set_solver_time = lambda s, t: {"ok": False, "error": "no"}
    try:
        cfg = SimulationConfig.from_dict({"name": "t",
                                          "fluid": {"time": "steady"}})
        ws = S._apply_solver_time(object(), cfg)
    finally:
        T.set_solver_time = orig
    assert ws and "求解时间模型未生效" in ws[0], ws


def test_run_logfile_reachable():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        cfg = SimulationConfig.from_dict({
            "name": "lg", "output_dir": td, "geometry": {"file": ""},
            "boundary": {"boundaries": {"in1": {"type": "velocity-inlet"}}}})
        rep = S.execute(cfg, approval=RA.create_approval(
            cfg, approved_by="test", source="user_conversation"))
        # bad_config, but logfile created first
        exists = (Path(td) / "lg.log").is_file()
    assert rep.get("status") == "bad_config", rep
    assert exists, "run logfile must be created (日志可达)"


if __name__ == "__main__":
    test_hole_facet_with_case_still_validates()
    test_refinement_warning()
    test_solver_time_failure_warns_not_silent()
    test_run_logfile_reachable()
    print("all slice2 tests passed")
