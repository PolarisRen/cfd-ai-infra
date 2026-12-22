"""C11: batch summary CSV must carry numeric results (CL/CD/net force).

Run: python tests/test_batch_summary.py
"""
import csv
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.service.solve import save_case_summary


def test_summary_numeric_columns():
    reports = [{"name": "a", "success": True, "message": "ok",
                "CL": 0.42, "CD": 0.013, "net_total": [1.0, 2.0, 3.0],
                "converged": True, "files": ["x"]}]
    with tempfile.TemporaryDirectory() as td:
        p = save_case_summary(reports, str(Path(td) / "s.csv"))
        with open(p, encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    assert rows[0][:9] == ["case", "success", "message", "CL", "CD",
                           "fx", "fy", "fz", "converged"]
    assert rows[1][0] == "a" and rows[1][3] == "0.42"
    assert rows[1][5:8] == ["1.0", "2.0", "3.0"]
    assert rows[1][8] == "True"


def test_summary_handles_missing_numerics():
    reports = [{"name": "b", "success": False, "message": "boom", "files": []}]
    with tempfile.TemporaryDirectory() as td:
        p = save_case_summary(reports, str(Path(td) / "s.csv"))
        with open(p, encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    assert rows[1][0] == "b" and rows[1][3] == ""  # blank CL, no crash


if __name__ == "__main__":
    test_summary_numeric_columns()
    test_summary_handles_missing_numerics()
    print("all batch-summary tests passed")
