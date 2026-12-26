"""Tests for the CLI exit-code contract and the one-click demo.

Run: python tests/test_cli.py
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import config as app_config
from cfdautopipe import cli, demo


def test_exit_code_constants():
    assert cli.EXIT_OK == 0
    assert cli.EXIT_RUN == 1
    assert cli.EXIT_CONFIG == 2
    assert cli.EXIT_ENV == 3
    assert cli.EXIT_ERROR == 4
    assert cli.EXIT_INTERRUPT == 130


def test_classify_failure():
    assert cli._classify_failure({"message": "no ANSYS installation detected"}) \
        == cli.EXIT_ENV
    assert cli._classify_failure({"status": "need_license", "message": "x"}) \
        == cli.EXIT_ENV
    assert cli._classify_failure({"message": "mesh generation failed"}) \
        == cli.EXIT_RUN


def test_bad_config_exit_code():
    assert cli.main(["dry-run", "does_not_exist.yaml"]) == cli.EXIT_CONFIG


def test_dry_run_bundled_example():
    cfg = demo.example_config()
    assert cfg.is_file(), f"bundled example missing: {cfg}"
    assert cli.main(["dry-run", str(cfg)]) == cli.EXIT_OK


def test_demo_offline():
    """The offline demo writes artifacts only inside an isolated output dir."""
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "output" / "platform_naca"
        real_load_sim = app_config.load_sim

        def isolated_load_sim(path):
            cfg = real_load_sim(path)
            cfg.output_dir = str(out_dir)
            return cfg

        with mock.patch.object(app_config, "load_sim", side_effect=isolated_load_sim):
            rep = demo.run_demo(offline=True)
        assert rep["success"] and rep.get("offline")
        files = [Path(f).resolve() for f in rep["files"]]
        assert files and all(f.is_relative_to(out_dir.resolve()) for f in files), files
        snap = out_dir / "env_snapshot.json"
        assert snap.is_file()
        data = json.loads(snap.read_text(encoding="utf-8"))
        assert "python" in data and "packages" in data


def test_demo_missing_example():
    orig = demo.example_config
    try:
        demo.example_config = lambda: Path("no_such_example.yaml")
        rep = demo.run_demo(offline=True)
        assert rep["success"] is False
        assert "not found" in rep["message"]
    finally:
        demo.example_config = orig


def test_result_summary_keeps_the_numbers_the_webui_shows():
    from types import SimpleNamespace

    from cfdautopipe import cli

    cfg = SimpleNamespace(name="x", solve=SimpleNamespace(max_iterations=2000))
    rep = {"success": True, "message": "plan executed", "CL": -0.0011, "CD": 0.00057,
           "forces_complete": True, "converged": False, "iterations": 2,
           "files": ["a.vtp"]}
    out = cli.result_summary(rep, cfg)
    assert out["CL"] == -0.0011 and out["CD"] == 0.00057
    assert out["converged"] is False
    assert out["max_iterations"] == 2000
    assert out["iterations"] == 2
    rep["mesh_warnings"] = ["Volume search failed"]
    assert cli.result_summary(rep, cfg)["mesh_warnings"] == ["Volume search failed"]


if __name__ == "__main__":
    test_exit_code_constants()
    test_classify_failure()
    test_bad_config_exit_code()
    test_dry_run_bundled_example()
    test_demo_offline()
    test_demo_missing_example()
    print("all cli tests passed")
