"""Item1/Item3: deterministic summary warnings + usage recording.

Run: python tests/test_summary_warnings.py
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import memory, report
from cfdautopipe.config import SimulationConfig
from cfdautopipe.result_warnings import summary_warnings as neutral_warnings


def _cfg(td, **over):
    data = {"name": "c", "output_dir": td,
            "results": {"forces": ["wall"]},
            "solve": {"convergence": {"residuals": 1e-5}}}
    data.update(over)
    return SimulationConfig.from_dict(data)


def _residuals(td, series):
    Path(td, "c_residuals.json").write_text(json.dumps(series), encoding="utf-8")


def test_forces_empty_warns():
    with tempfile.TemporaryDirectory() as td:
        warns = report.summary_warnings(_cfg(td, results={"forces": []}))
    assert any("未配置受力面" in w for w in warns)


def test_residual_over_criterion_warns():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td)
        _residuals(td, {"continuity": [1.0, 9.9e-4]})
        warns = report.summary_warnings(cfg)
    assert any("未达判据" in w for w in warns)


def test_reference_empty_is_neutral_not_warning():
    with tempfile.TemporaryDirectory() as td:
        warns = report.summary_warnings(_cfg(td))     # reference defaults to {}
    assert any("参考值未设置" in w for w in warns)
    assert not any("量纲无效" in w for w in warns)


def test_reference_all_ones_warns():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, results={"forces": ["wall"],
                                "reference": {"velocity": 1, "density": 1,
                                              "area": 1, "length": 1}})
        warns = report.summary_warnings(cfg)
    # All-1.0 reference values are ambiguous, not automatically
    # dimensionally invalid (a 2D unit-span case can legitimately use them).
    assert any("需确认" in w and "暂定" in w for w in warns)
    assert not any("量纲无效" in w for w in warns)


def test_reference_all_ones_confirmed_or_with_basis_is_not_warned():
    for extra in ({"confirmed": True},
                  {"status": "user_confirmed"},
                  {"basis": "2D unit span: S_ref=D*1m, U=1 m/s, rho=1 kg/m3"},
                  {"note": "intentional unit-normalised reference values"}):
        with tempfile.TemporaryDirectory() as td:
            ref = {"velocity": 1, "density": 1, "area": 1, "length": 1}
            ref.update(extra)
            cfg = _cfg(td, results={"forces": ["wall"], "reference": ref})
            warns = report.summary_warnings(cfg)
        assert not any("参考值" in w for w in warns), (extra, warns)


def test_all_normal_has_no_warnings():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, results={"forces": ["wall"],
                                "reference": {"velocity": 10, "density": 1.2,
                                              "area": 1.0, "length": 0.1}})
        _residuals(td, {"continuity": [1.0, 1e-6]})
        assert report.summary_warnings(cfg) == []


def test_record_run_stores_warnings_and_usage():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, results={"forces": []})
        with mock.patch.object(memory, "DB_PATH", Path(td) / "db.json"):
            entry = memory.record_run(cfg, {"success": True, "message": "ok"},
                                      None,
                                      usage={"prompt": 10, "completion": 5})
            assert any("未配置受力面" in w for w in entry["summary_warnings"])
            assert entry["summary_usage"] == {"prompt": 10, "completion": 5}
            # no usage -> field absent (never 0)
            entry2 = memory.record_run(cfg, {"success": True, "message": "ok"})
            assert "summary_usage" not in entry2


def test_memory_keeps_solver_warnings_when_report_unavailable():
    """record_run reads the neutral collector, not the report renderer."""
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(td, results={
            "forces": ["wall"],
            "reference": {"velocity": 10, "density": 1.2,
                          "area": 1.0, "length": 0.1},
        })
        _residuals(td, {"continuity": [1.0, 1e-6]})
        result = {
            "success": True, "message": "solver message ok",
            "summary_warnings": ["precomputed solver warning"],
            "warnings": ["generic solver warning"],
            "mesh_warnings": ["mesh warning from solver"],
            "config_warnings": ["config warning from solver"],
            "contour_failures": ["contour export failed"],
            "residual_source": "",
            "forces_complete": False,
        }
        expected = neutral_warnings(cfg, result)
        for token in ("precomputed solver warning", "generic solver warning",
                      "mesh warning from solver", "config warning from solver",
                      "contour export failed", "残差来源为空",
                      "forces_complete=false"):
            assert any(token in w for w in expected), (token, expected)
        assert len(expected) == len(set(expected)), expected
        with mock.patch.object(memory, "DB_PATH", Path(td) / "db.json"), \
                mock.patch.dict(sys.modules, {
                    "cfdautopipe.report": None,
                    "cfdautopipe.report_hook": None,
                }):
            entry = memory.record_run(cfg, result, None)
        assert entry["summary_warnings"] == expected, entry["summary_warnings"]
        assert entry["success"] is True
        assert entry["message"] == "solver message ok"


if __name__ == "__main__":
    test_forces_empty_warns()
    test_residual_over_criterion_warns()
    test_reference_empty_is_neutral_not_warning()
    test_reference_all_ones_warns()
    test_all_normal_has_no_warnings()
    test_record_run_stores_warnings_and_usage()
    test_memory_keeps_solver_warnings_when_report_unavailable()
    print("all summary-warnings tests passed")
