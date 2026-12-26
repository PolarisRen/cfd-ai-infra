"""账3: bad_config is the ONLY pre-run, no-report exit (fail-closed).

Field assertions x3 + "no report produced" - the accounting hook that keeps a
future pre-run early-return from silently becoming a second no-report exit.

Also locks 账1/账2 for ensure_run_logfile: refcounted close, stderr fallback.

Run: python tests/test_bad_config_exit.py
"""
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig               # noqa: E402
from cfdautopipe import run_approval as RA                     # noqa: E402
from cfdautopipe.service.solve import execute                # noqa: E402
from cfdautopipe.service import common                       # noqa: E402


def test_1_bad_config_three_fields_and_no_report(tmp_path):
    cfg = SimulationConfig.from_dict({
        "name": "bad", "output_dir": str(tmp_path),
        "case_file": "c.cas.h5", "boundary": {"boundaries": {}}})
    approval = RA.create_approval(cfg, approved_by="test", source="user_conversation")
    res = execute(cfg, approval=approval)
    assert res["success"] is False            # field 1
    assert res["status"] == "bad_config"      # field 2
    assert res["files"] == []                 # field 3
    assert not list(Path(tmp_path).glob("*.md")), "pre-run exit wrote a report"


def test_2_handler_refcounted_close(tmp_path):
    p1 = common.ensure_run_logfile(tmp_path, "r")
    p2 = common.ensure_run_logfile(tmp_path, "r")
    assert p1 == p2
    assert common._RUN_LOG_REFS[str(Path(p1).resolve())] == 2
    common.close_run_logfile(p1)              # first holder: still attached
    assert str(Path(p1).resolve()) in common._RUN_LOG_HANDLERS
    common.close_run_logfile(p2)              # last holder: released
    assert str(Path(p1).resolve()) not in common._RUN_LOG_HANDLERS


def test_3_attach_failure_falls_back_to_stderr(tmp_path):
    # force FileHandler construction to fail -> failure state + stderr fallback
    orig = logging.FileHandler
    logging.FileHandler = lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        out = common.ensure_run_logfile(tmp_path, "noattach")
        assert out is None
        assert common._RUN_LOG_ATTACH_FAILED, "failed state not recorded"
        assert any(isinstance(h, logging.StreamHandler)
                   and not hasattr(h, "baseFilename")
                   for h in root.handlers), "no stderr fallback"
    finally:
        logging.FileHandler = orig
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
        common._RUN_LOG_ATTACH_FAILED.clear()


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        test_1_bad_config_three_fields_and_no_report(Path(d))
        test_2_handler_refcounted_close(Path(d))
        test_3_attach_failure_falls_back_to_stderr(Path(d))
    print("all bad-config/account tests passed")
