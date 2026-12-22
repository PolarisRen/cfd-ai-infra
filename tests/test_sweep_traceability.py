"""Sweep traceability: per-case output dir + batch ledger classification.

Pre-registered (>=5 states):
  1. multi-case -> each case gets its own <base>/<sanitized name>, no mixing;
  2. sanitize collision (aoa 6.0 vs aoa_6.0) -> ValueError BEFORE any dir is
     written (fail-visible, no silent de-dup);
  3-5. CSV rows: success / failure (stage code discernible) / partial failure
     (converged but contour_failures non-empty - the post-processing hand-off);
     contour_failures is a JSON string so commas never break the column;
  6. residual_source passes through per case.

Run: python tests/test_sweep_traceability.py
"""
import csv
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe.config import SimulationConfig               # noqa: E402
from cfdautopipe.service import artifacts as A                # noqa: E402
from cfdautopipe.service.artifacts import _assign_case_dir    # noqa: E402
from cfdautopipe.service.common import sanitize_case_name     # noqa: E402
from cfdautopipe.service.solve import save_case_summary       # noqa: E402


def _cfg(td):
    return SimulationConfig.from_dict({
        "name": "base", "output_dir": str(td),
        "fluid": {"temperature": 300.0}})


def test_1_multi_case_dirs_separate():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        cases = A.parameter_matrix(
            cfg, [{"path": "fluid.temperature", "values": [280.0, 300.0, 320.0]}])
        dirs = [c.output_dir for c in cases]
    assert len(set(dirs)) == 3, dirs
    assert all(d.startswith(str(Path(td))) for d in dirs)
    for c in cases:
        assert Path(c.output_dir).name == sanitize_case_name(c.name)


def test_2_sanitize_collision_raises_before_write():
    assert sanitize_case_name("c_aoa 6.0") == sanitize_case_name("c_aoa_6.0")
    with tempfile.TemporaryDirectory() as td:
        seen: set = set()
        c1 = SimulationConfig.from_dict({"name": "c_aoa 6.0", "output_dir": td})
        c2 = SimulationConfig.from_dict({"name": "c_aoa_6.0", "output_dir": td})
        _assign_case_dir(c1, td, seen)
        try:
            _assign_case_dir(c2, td, seen)
        except ValueError as exc:
            assert "collision" in str(exc)
        else:
            raise AssertionError("sanitized-collision case must raise")
        assert not any(Path(td).iterdir()), "must fail before writing a dir"


def _reports():
    return [
        {"name": "c1", "success": True, "message": "plan executed", "CL": 0.5,
         "CD": 0.01, "net_total": [1.0, 2.0, 3.0], "converged": True,
         "files": ["a"], "diverged": False, "timeout": False, "errored": False,
         "residual_source": "transcript", "contour_failures": []},
        {"name": "c2", "success": False, "message": "solve diverged: k",
         "diverged": True, "timeout": False, "errored": False,
         "residual_source": "transcript", "contour_failures": [],
         "converged": False, "files": []},
        {"name": "c3", "success": True, "message": "plan executed",
         "converged": True, "residual_source": "transcript",
         # a failure item WITH a comma -> JSON string must survive CSV quoting
         "contour_failures": ["pressure, wall: contour PNG not written or empty"],
         "files": []},
    ]


def _csv_rows():
    td = tempfile.mkdtemp()
    p = Path(td) / "s.csv"
    save_case_summary(_reports(), str(p))
    text = p.read_text(encoding="utf-8-sig")
    rows = list(csv.reader(text.splitlines()))
    return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]


def test_3_csv_success_row_and_order():
    h, rs = _csv_rows()
    assert h[:10] == ["case", "success", "message", "CL", "CD", "fx", "fy",
                      "fz", "converged", "files"]
    # contract change (batch-resume slice): resumed appended after config_warnings
    assert h[10:] == ["diverged", "timeout", "errored", "residual_source",
                      "contour_failures", "config_warnings", "resumed"]
    r1 = rs[0]
    assert r1["success"] == "True" and r1["errored"] == "False"
    assert r1["diverged"] == "False" and r1["contour_failures"] == "[]"


def test_4_csv_failure_row_stage_code():
    _h, rs = _csv_rows()
    r2 = rs[1]
    assert r2["diverged"] == "True" and "diverged" in r2["message"]


def test_5_csv_partial_failure_row_json():
    _h, rs = _csv_rows()
    r3 = rs[2]
    assert r3["converged"] == "True"
    cf = json.loads(r3["contour_failures"])
    assert cf and "contour PNG" in cf[0] and "," in cf[0]


def test_6_residual_source_passthrough():
    _h, rs = _csv_rows()
    assert all(r["residual_source"] == "transcript" for r in rs)


if __name__ == "__main__":
    test_1_multi_case_dirs_separate()
    test_2_sanitize_collision_raises_before_write()
    test_3_csv_success_row_and_order()
    test_4_csv_failure_row_stage_code()
    test_5_csv_partial_failure_row_json()
    test_6_residual_source_passthrough()
    print("all sweep-traceability tests passed")
