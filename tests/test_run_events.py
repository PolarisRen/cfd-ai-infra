"""P1-3: run_id + JSONL event stream (run_start / step / run_end) in the SAME
dir as the logfile; timeout attribution recorded.

Audit-only: batch resume keeps reading <case>.completed.json (single source).

Run: python tests/test_run_events.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig          # noqa: E402
from cfdautopipe import run_approval as RA                 # noqa: E402
from cfdautopipe.service.solve import execute            # noqa: E402
from cfdautopipe.service import common                   # noqa: E402
import cfdautopipe.mcp_server as m                       # noqa: E402


def _read(path):
    return [json.loads(ln) for ln in
            Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_1_execute_writes_events_same_dir_as_logfile(tmp_path):
    cfg = SimulationConfig.from_dict({
        "name": "ev", "output_dir": str(tmp_path),
        "case_file": "c.cas.h5", "boundary": {"boundaries": {}}})
    approval = RA.create_approval(cfg, approved_by="test", source="user_conversation")
    execute(cfg, approval=approval)
    evp = Path(common.run_events_path(tmp_path, "ev"))
    assert evp.exists()
    assert evp.parent == Path(tmp_path).resolve()        # same dir as <name>.log
    assert (tmp_path / "ev.log").exists()
    evs = _read(evp)
    kinds = [e["event"] for e in evs]
    assert "run_start" in kinds and "run_end" in kinds
    assert all(e.get("run_id") for e in evs)             # run_id on every line
    end = [e for e in evs if e["event"] == "run_end"][0]
    assert end["status"] == "bad_config"


def test_2_timeout_records_attribution(tmp_path):
    import time

    res = m._run_with_timeout(lambda: time.sleep(30), 1.0, "probe",
                              out_dir=str(tmp_path), name="t", run_id="r1")
    assert res["status"] == "timeout"
    to = [e for e in _read(common.run_events_path(tmp_path, "t"))
          if e["event"] == "timeout"][0]
    assert to["run_id"] == "r1" and to["tool"] == "probe"
    assert "timed out" in to["message"]


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        test_1_execute_writes_events_same_dir_as_logfile(Path(d))
    with tempfile.TemporaryDirectory() as d:
        test_2_timeout_records_attribution(Path(d))
    print("all run-events tests passed")
