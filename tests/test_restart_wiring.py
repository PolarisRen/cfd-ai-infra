"""A5: solve.restart_file must be consumed (resume instead of restart).

Run: python tests/test_restart_wiring.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cfdautopipe.tools as tools
from cfdautopipe import planner, runpolicy
from cfdautopipe.config import SimulationConfig


class _File:
    def __init__(self):
        self.calls = []

    def read_data(self, arg):
        self.calls.append(arg)


class _Sess:
    def __init__(self):
        self.file = _File()
        self.tui = type("T", (), {"file": self.file})()


def test_read_data_tool_quotes_path():
    sess = _Sess()
    res = tools.read_data(sess, r"C:\out\case.dat.h5")
    assert res["ok"] is True, res
    assert sess.file.calls == [r'"C:\out\case.dat.h5"']


def test_default_plan_includes_read_data_after_case():
    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "c.dat.h5"
        data.write_text("x", encoding="utf-8")
        cfg = SimulationConfig.from_dict({
            "name": "r", "output_dir": td, "case_file": str(Path(td) / "c.cas.h5"),
            "solve": {"restart_file": str(data)}})
        names = [s["tool"] for s in planner.default_plan(cfg)]
        assert "read_data" in names, names
        assert names.index("read_case") < names.index("read_data")
        assert names.index("read_data") < names.index("iterate")
        step = next(s for s in planner.default_plan(cfg)
                    if s["tool"] == "read_data")
        assert step["args"]["path"] == str(data)


def test_runpolicy_restart_counts_as_data():
    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "c.dat.h5"
        data.write_text("x", encoding="utf-8")
        cfg = SimulationConfig.from_dict({
            "name": "r", "output_dir": td, "case_file": str(Path(td) / "c.cas.h5"),
            "solve": {"restart_file": str(data)}})
        assert runpolicy.case_has_data(cfg) is True
        assert runpolicy.should_initialize(cfg) is False


def test_load_sim_resolves_relative_restart_file_against_yaml_dir():
    """A resume YAML's relative solve.restart_file is resolved like case_file."""
    from cfdautopipe.config import load_sim

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "examples").mkdir()
        (root / "data").mkdir()
        data = root / "data" / "prior.dat.h5"
        data.write_text("x", encoding="utf-8")
        (root / "data" / "prior.cas.h5").write_text("x", encoding="utf-8")
        yml = root / "examples" / "resume.yaml"
        yml.write_text(
            "name: resume_probe\n"
            "case_file: ../data/prior.cas.h5\n"
            "output_dir: ../data/resume_out\n"
            "boundary:\n"
            "  use_case_bcs: true\n"
            "solve:\n"
            "  restart_file: ../data/prior.dat.h5\n"
            "  max_iterations: 5\n", encoding="utf-8")
        cfg = load_sim(yml)
        assert Path(cfg.solve.restart_file) == data.resolve(), cfg.solve.restart_file
        assert Path(cfg.case_file) == (root / "data" / "prior.cas.h5").resolve()
        assert Path(cfg.output_dir) == (root / "data" / "resume_out").resolve()


if __name__ == "__main__":
    test_read_data_tool_quotes_path()
    test_default_plan_includes_read_data_after_case()
    test_runpolicy_restart_counts_as_data()
    test_load_sim_resolves_relative_restart_file_against_yaml_dir()
    print("all restart-wiring tests passed")
