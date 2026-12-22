"""Env/engineering gate: a configured model/property that did NOT take effect
must be visible ("configured but not applied, nobody knows").

Absence二分法:
  skip   (no mapping)         -> ok + warning (run continues, with the available
                                 mapping list); NOT an error;
  fail   (apply error / read-back mismatch) -> error (fail-closed);
  absent (not configured)     -> no warning (reverse pin).

Run: python tests/test_config_warnings.py
"""
import csv
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import tools                        # noqa: E402
from cfdautopipe.config import SimulationConfig      # noqa: E402
from cfdautopipe.service.solve import (_apply_energy,  # noqa: E402
                                       _collect_config_warnings,
                                       save_case_summary)


class _SolverStub:
    def __init__(self, readback):
        self.type = None
        self._rb = readback

    def get_state(self):
        return {"type": self._rb}


def _sess_solver(readback):
    return type("S", (), {"setup": type("P", (), {"general": type(
        "G", (), {"solver": _SolverStub(readback)})()})()})()


# --- skip类: no mapping -> ok + warning (run continues) --------------------

def test_skip_viscous_no_mapping_is_warning_not_error():
    r = tools.set_viscous_model(object(), "not-a-real-model")
    assert r["ok"] is True, r
    w = r["data"]["warnings"][0]
    assert "无映射" in w and "支持" in w


def test_skip_solver_type_no_mapping_is_warning():
    r = tools.set_solver_type(object(), "not-a-real-solver")
    assert r["ok"] is True, r
    assert "无映射" in r["data"]["warnings"][0]


# --- fail类: read-back mismatch -> error (fail-closed) ---------------------

def test_fail_solver_readback_mismatch():
    r = tools.set_solver_type(_sess_solver("WRONG"), "pressure-based")
    assert r["ok"] is False and "read-back" in r["error"], r


def test_verified_set_variants():
    ok, got, err = tools.verified_set(
        lambda: None, lambda: "v", "v", "x")
    assert ok is True and got == "v"
    ok, _g, err = tools.verified_set(
        lambda: (_ for _ in ()).throw(RuntimeError("boom")), None, "v", "x")
    assert ok is False and "apply failed" in err
    ok, _g, err = tools.verified_set(
        lambda: None, lambda: "diff", "v", "x")
    assert ok is False and "mismatch" in err
    ok, got, err = tools.verified_set(
        lambda: None, lambda: (_ for _ in ()).throw(RuntimeError("n/a")),
        "v", "x")
    assert ok is True and got is None          # unreadable -> no verdict


# --- absent: not configured -> no warning ---------------------------------

def test_absent_energy_no_warning():
    cfg = SimulationConfig.from_dict({"name": "x", "fluid": {"energy": False}})
    assert _apply_energy(object(), cfg) == []


# --- handoff: config_warnings -> report + batch CSV -----------------------

def test_collect_config_warnings():
    res = [{"data": {"warnings": ["w1"]}}, {"data": {}}, {"data": None}]
    assert _collect_config_warnings(res) == ["w1"]


def test_batch_csv_carries_config_warnings_tail():
    rep = {"name": "c1", "success": True, "message": "plan executed",
           "config_warnings": ["湍流模型 'x' 无映射，支持：['k-epsilon']"]}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.csv"
        save_case_summary([rep], str(p))
        rows = list(csv.reader(p.read_text(encoding="utf-8-sig").splitlines()))
    h = rows[0]
    # batch-resume slice appended "resumed" after config_warnings (contract change)
    assert "config_warnings" in h and h[-1] == "resumed"
    row = dict(zip(h, rows[1]))
    cw = json.loads(row["config_warnings"])
    assert cw and "无映射" in cw[0]
    assert row["success"] == "True"     # run continued (skip, not fail)


if __name__ == "__main__":
    test_skip_viscous_no_mapping_is_warning_not_error()
    test_skip_solver_type_no_mapping_is_warning()
    test_fail_solver_readback_mismatch()
    test_verified_set_variants()
    test_absent_energy_no_warning()
    test_collect_config_warnings()
    test_batch_csv_carries_config_warnings_tail()
    print("all config-warning tests passed")
