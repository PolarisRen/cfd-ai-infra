"""S3: convergence reconciliation (M1) + history failure classification (M3).

Pre-registered judgments:
  M1 both directions -> conflict (transcript marker vs residual arithmetic);
     agree -> no conflict; on conflict the conservative side (not converged) is
     reported and the marker's claim is kept (no silent correction).
  M3 the history entry carries diverged/timeout/errored (S1's codes become
     queryable in the ledger, not only in the free-text message).
  Known-answer replay: S1's errored report -> history errored=True.

Run: python tests/test_convergence_reconcile.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import memory          # noqa: E402
from cfdautopipe import report as R     # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _cfg(td, thr=1e-3):
    return SimulationConfig.from_dict({
        "name": "t", "output_dir": str(td),
        "solve": {"convergence": {"residuals": thr}},
    })


def _artifacts(td, marker, last):
    td = Path(td)
    td.mkdir(parents=True, exist_ok=True)
    (td / "t_residuals.meta.json").write_text(
        json.dumps({"converged": marker}), encoding="utf-8")
    (td / "t_residuals.json").write_text(
        json.dumps({"continuity": [1.0, last]}), encoding="utf-8")


# --- M1: both directions report a conflict --------------------------------

def test_m1_marker_true_arith_false():
    with tempfile.TemporaryDirectory() as td:
        _artifacts(td, True, 1e-1)      # marker converged, residual > thr
        rec = R._convergence_reconciliation(_cfg(td))
        assert rec["conflict"] is True, rec
        assert rec["converged"] is False          # conservative side
        assert rec["marker"] is True              # marker kept as evidence
        assert any("矛盾" in w for w in R.summary_warnings(_cfg(td)))


def test_m1_marker_false_arith_true():
    with tempfile.TemporaryDirectory() as td:
        _artifacts(td, False, 1e-5)     # marker NOT converged, residual <= thr
        rec = R._convergence_reconciliation(_cfg(td))
        assert rec["conflict"] is True, rec
        assert rec["converged"] is False


def test_m1_agree_no_conflict():
    with tempfile.TemporaryDirectory() as td:
        _artifacts(td, True, 1e-5)
        rec = R._convergence_reconciliation(_cfg(td))
        assert rec["conflict"] is False, rec
        assert rec["converged"] is True


def test_m1_threshold_single_source():
    """The reconciliation must use cfg.solve.convergence.residuals (one source)."""
    with tempfile.TemporaryDirectory() as td:
        _artifacts(td, False, 5e-4)
        cfg_loose = _cfg(td, thr=1e-3)   # 5e-4 <= 1e-3 -> arithmetic True
        cfg_tight = _cfg(td, thr=1e-4)   # 5e-4 >  1e-4 -> arithmetic False
        assert R._convergence_reconciliation(cfg_loose)["arithmetic"] is True
        assert R._convergence_reconciliation(cfg_tight)["arithmetic"] is False


# --- M3: history carries the failure classification -----------------------

def test_m3_history_carries_codes():
    with tempfile.TemporaryDirectory() as td:
        old = memory.DB_PATH
        memory.DB_PATH = Path(td) / "db.json"
        try:
            with tempfile.TemporaryDirectory() as od:
                entry = memory.record_run(_cfg(od), {
                    "success": False, "message": "solve iterate_error: x",
                    "errored": True, "diverged": False, "timeout": False})
        finally:
            memory.DB_PATH = old
    assert entry["errored"] is True
    assert entry["diverged"] is False and entry["timeout"] is False


def test_known_answer_s1_errored_replay():
    """S1 real fact: errored -> history classifies solve_iterate_error."""
    with tempfile.TemporaryDirectory() as td:
        old = memory.DB_PATH
        memory.DB_PATH = Path(td) / "db.json"
        try:
            with tempfile.TemporaryDirectory() as od:
                entry = memory.record_run(_cfg(od), {
                    "success": False,
                    "message": "solve iterate_error: An error or interrupt ...",
                    "errored": True, "diverged": False, "timeout": False})
        finally:
            memory.DB_PATH = old
    assert entry["errored"] is True
    assert "iterate_error" in entry["message"]


if __name__ == "__main__":
    test_m1_marker_true_arith_false()
    test_m1_marker_false_arith_true()
    test_m1_agree_no_conflict()
    test_m1_threshold_single_source()
    test_m3_history_carries_codes()
    test_known_answer_s1_errored_replay()
    print("all convergence-reconcile tests passed")
