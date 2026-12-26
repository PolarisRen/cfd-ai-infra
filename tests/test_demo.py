"""Tests for the one-click demo.

The offline path is exercised here; the real (ANSYS) path is verified without
launching Fluent by monkeypatching ``service.execute``, plus an opt-in slow test
(``CFDAUTOPIPE_SLOW=1``) that really runs it.

Run: python tests/test_demo.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import config as app_config
from cfdautopipe import demo, service


def _isolated_demo():
    """Temporary output dir for the bundled demo; never touch repo output/."""
    td = tempfile.TemporaryDirectory()
    out_dir = Path(td.name) / "output" / "platform_naca"
    real_load_sim = app_config.load_sim

    def isolated_load_sim(path):
        cfg = real_load_sim(path)
        cfg.output_dir = str(out_dir)
        return cfg

    return td, out_dir, mock.patch.object(
        app_config, "load_sim", side_effect=isolated_load_sim)


def test_demo_offline_generates_artifacts():
    td, out_dir, load_patch = _isolated_demo()
    with td, load_patch:
        rep = demo.run_demo(offline=True)
        assert rep["success"] and rep["offline"]
        files = [Path(f).resolve() for f in rep["files"]]
        assert files and all(f.is_relative_to(out_dir.resolve()) for f in files), files
        names = [f.name for f in files]
        assert "env_snapshot.json" in names
        assert any(n.endswith(".jou") for n in names)
        assert (out_dir / "env_snapshot.json").is_file()


def test_demo_online_calls_execute():
    """The non-offline path must invoke the full pipeline (service.execute)."""
    calls = {}
    orig = service.execute

    def fake_execute(cfg, **kwargs):
        calls["cfg"] = cfg
        calls["kwargs"] = kwargs
        return {"success": True, "message": "fake solve", "files": ["out.dat"]}

    service.execute = fake_execute
    td, out_dir, load_patch = _isolated_demo()
    try:
        with td, load_patch:
            rep = demo.run_demo(offline=False, approve=True, approved_by="test")
    finally:
        service.execute = orig
    assert calls, "demo 未调用 service.execute（非离线路径没有真跑）"
    assert rep["success"] and rep["message"] == "fake solve"
    # offline artifacts are merged in front of the solve outputs
    assert rep["files"][-1] == "out.dat"
    assert any(str(f).endswith(".jou") for f in rep["files"])
    assert all(Path(f).resolve().is_relative_to(out_dir.resolve())
               for f in rep["files"] if str(f) != "out.dat")


def test_demo_iterations_override():
    seen = {}
    orig = service.execute

    def fake_execute(cfg, **kwargs):
        seen["iters"] = cfg.solve.max_iterations
        return {"success": True, "message": "", "files": []}

    service.execute = fake_execute
    td, _out_dir, load_patch = _isolated_demo()
    try:
        with td, load_patch:
            demo.run_demo(offline=False, iterations=7,
                          approve=True, approved_by="test")
    finally:
        service.execute = orig
    assert seen["iters"] == 7


def test_demo_real_slow():
    """Really run the bundled case; opt-in via CFDAUTOPIPE_SLOW=1."""
    if os.environ.get("CFDAUTOPIPE_SLOW") != "1":
        print("slow demo test skipped (set CFDAUTOPIPE_SLOW=1 to run)")
        return
    t0 = time.time()
    td, _out_dir, load_patch = _isolated_demo()
    with td, load_patch:
        rep = demo.run_demo(offline=False, iterations=10,
                            approve=True, approved_by="test")
    dt = time.time() - t0
    print(f"real demo: success={rep.get('success')} in {dt:.0f}s")
    assert rep.get("success"), rep.get("message")


if __name__ == "__main__":
    test_demo_offline_generates_artifacts()
    test_demo_online_calls_execute()
    test_demo_iterations_override()
    test_demo_real_slow()
    print("all demo tests passed")
