"""Tests for the consolidated Markdown report (offline, no ANSYS).

Run: python tests/test_report.py
"""
import json
import os
import ast
import contextlib
import io
import subprocess
import sys
import tempfile
import textwrap
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import history, report
from cfdautopipe.config import SimulationConfig


def _make_run(td: str, name: str = "job") -> SimulationConfig:
    cfg = SimulationConfig.from_dict({
        "name": name, "output_dir": td,
        "geometry": {"file": "g.scdoc", "units": "mm"},
        "fluid": {"viscosity_model": "k-omega-sst", "time": "steady"},
    })
    (Path(td) / f"{name}_workflow.json").write_text(json.dumps({
        "config": {"fluid": {"viscosity_model": "k-omega-sst", "time": "steady"},
                   "solve": {"max_iterations": 100}}}), encoding="utf-8")
    (Path(td) / f"{name}_residuals.json").write_text(json.dumps({
        "continuity": [1.0, 0.5, 0.1, 0.01],
        "x-velocity": [0.9, 0.4, 0.08]}), encoding="utf-8")
    (Path(td) / f"{name}_forces.txt").write_text("CL: 0.31\nCD: 0.02\n",
                                                 encoding="utf-8")
    (Path(td) / f"{name}_forces.json").write_text(json.dumps({
        "net_pressure": [1.0, 2.0, 3.0], "net_viscous": [0.1, 0.2, 0.3],
        "net_total": [1.1, 2.2, 3.3], "CL": 0.42, "CD": 0.008}),
        encoding="utf-8")
    (Path(td) / f"{name}_xy_pressure.csv").write_text(
        "x,y,p\n0,0,1\n1,0,2\n", encoding="utf-8")
    return cfg


def test_build_report_sections():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td)
        os.environ["CFDAUTOPIPE_HISTORY"] = str(Path(td) / "h.jsonl")
        try:
            h = history.geometry_hash("g.scdoc", cfg.geometry.units)
            history.append_record({
                "hash": h, "kind": "mesh_chain", "engine_used": "fluent-meshing",
                "final_verdict": "accept",
                "recommendation": {"target_size": 20, "boundary_layers": 40},
                "rounds": [{"round": 1, "target_size": 20, "verdict": "accept",
                            "metrics": {"cells": 38850,
                                        "min_orthogonal_quality": 0.24}}]})
            md = report.build_report(cfg)
        finally:
            os.environ.pop("CFDAUTOPIPE_HISTORY", None)
        # cover page + metadata
        assert "# CFD 仿真报告" in md
        assert "| 报告版本 | v1 |" in md and "| 归档编号 |" in md
        assert "网格信息" in md and "38850" in md and "accept" in md
        assert "k-omega-sst" in md
        # convergence table: last value + threshold + status
        assert "continuity" in md and "1.000e-02" in md
        assert "收敛阈值" in md and "状态" in md
        assert "CL: 0.31" not in md
        assert "xy_pressure.csv" in md
        # 结果摘要: pure data assembly, engineering precision
        assert "本次仿真对 g.scdoc 进行" in md
        assert "**网格**：" in md and "**求解**：" in md
        assert "升力系数 CL = 0.4200" in md
        assert "阻力系数 CD = 0.0080" in md
        assert "升阻比 L/D = 52.50" in md
        # Net vectors live in 结果分析 (受力), not repeated in 结果摘要
        assert "Net 合力 = (" not in md
        # no judgement words
        for w in ("良好", "优秀", "建议", "推荐", "应该"):
            assert w not in md, w


def test_boundary_section():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({
            "name": "b", "output_dir": td,
            "boundary": {"boundaries": {
                "inlet": {"type": "velocity-inlet", "magnitude": 10},
                "outlet": {"type": "pressure-outlet", "gauge_pressure": 0}}}})
        md = report.build_report(cfg)
        assert "边界条件" in md
        assert "| inlet | velocity-inlet | 10 | m/s |" in md
        assert "| outlet | pressure-outlet | 0 | Pa |" in md


def test_write_report_file():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "rpt")
        p = Path(report.write_report(cfg))
        assert p.is_file() and p.name == "rpt_report.md"
        assert "CFDAutoPipe" in p.read_text(encoding="utf-8")


def test_report_without_artifacts():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "empty", "output_dir": td})
        md = report.build_report(cfg)
        # empty sections are omitted, not rendered as debug text
        for bad in ("（无", "来源：", "暂无", "无工作流"):
            assert bad not in md, bad
        assert "# CFD 仿真报告" in md and "求解设置" in md


def test_figures_and_docx_embed():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "fig")
        figs = report.build_figures(cfg)
        assert "pressure" in figs and "residuals" in figs
        for name in figs.values():
            assert (Path(td) / name).is_file()
        md = report.build_report(cfg)
        assert "![压力云图]" in md
        from docx import Document

        doc = Document(str(Path(report.write_report(cfg, fmt="docx"))))
        assert len(doc.inline_shapes) >= 1


def test_figures_degrade_without_matplotlib():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "nofig")
        orig = report._setup_matplotlib
        report._setup_matplotlib = lambda: None
        try:
            assert report.build_figures(cfg) == {}
            assert "![" not in report.build_report(cfg)
        finally:
            report._setup_matplotlib = orig


def test_write_report_docx():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "wdoc")
        p = Path(report.write_report(cfg, fmt="docx"))
        assert p.is_file() and p.suffix == ".docx"
        from docx import Document

        doc = Document(str(p))
        texts = [para.text for para in doc.paragraphs]
        assert any("CFDAutoPipe" in t for t in texts)
        assert doc.tables, "docx report should contain at least one table"
        # format inferred from the extension
        p2 = Path(report.write_report(cfg, path=str(Path(td) / "x.docx")))
        assert p2.suffix == ".docx" and p2.is_file()


def test_auto_report_and_archive():
    from cfdautopipe.report_hook import attach_optional_report

    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "auto")
        assert cfg.report.auto is True and cfg.report.format == "docx"
        result = {"success": True, "files": []}
        rep = attach_optional_report(cfg, result)
        assert rep is result
        info = rep["auto_report"]
        assert info["requested"] is True and info["ok"] is True and info["error"] == ""
        assert any(str(f).endswith("_report.docx") for f in info["files"])
        assert rep["files"] == info["files"]
        assert (Path(td) / "auto_report.docx").is_file()
        # a re-run archives the previous report (no silent overwrite)
        rep2 = attach_optional_report(cfg, {"success": True, "files": []})
        assert rep2["auto_report"]["requested"] is True and rep2["auto_report"]["ok"] is True
        assert list(Path(td).glob("auto_report_*.docx"))


def test_auto_report_disabled():
    from cfdautopipe.report_hook import attach_optional_report

    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "noauto")
        cfg.report.auto = False
        result = {"success": True, "files": ["keep.txt"]}
        rep = attach_optional_report(cfg, result)
        assert rep is result
        info = rep["auto_report"]
        assert info == {"requested": False, "ok": None, "files": [], "error": ""}, info
        assert rep["files"] == ["keep.txt"]
        assert not (Path(td) / "noauto_report.docx").exists()


def test_attach_optional_report_explicit_overrides_and_partial_failure():
    from cfdautopipe.report_hook import attach_optional_report

    # Explicit True overrides cfg.report.auto=False and writes the requested format.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "forced")
        cfg.report.auto = False
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["existing.txt"]}
        rep = attach_optional_report(cfg, result, auto_report=True)
        info = rep["auto_report"]
        assert rep is result and rep["success"] is True
        assert info["requested"] is True and info["ok"] is True, info
        assert len(info["files"]) == 1 and info["files"][0].endswith("forced_report.md")
        assert Path(info["files"][0]).is_file()
        assert rep["files"] == ["existing.txt", info["files"][0]]

    # Explicit False overrides cfg.report.auto=True and does not write anything.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "skip")
        cfg.report.auto = True
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["keep.txt"]}
        rep = attach_optional_report(cfg, result, auto_report=False)
        assert rep["auto_report"] == {
            "requested": False, "ok": None, "files": [], "error": ""}
        assert rep["files"] == ["keep.txt"]
        assert not (Path(td) / "skip_report.md").exists()

    # Failure: ok=false + error, solve success unchanged.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "broken")
        cfg.report.auto = True
        cfg.report.format = "md"
        result = {"success": True, "message": "ok", "files": ["existing.txt"]}
        with mock.patch.object(report, "write_report",
                               side_effect=RuntimeError("render boom")):
            rep = attach_optional_report(cfg, result)
        info = rep["auto_report"]
        assert rep["success"] is True and info["requested"] is True
        assert info["ok"] is False and info["files"] == []
        assert "RuntimeError: render boom" in info["error"]
        assert rep["files"] == ["existing.txt"]
        assert not (Path(td) / "broken_report.md").exists()

    # Partial failure in format "both": generated md is kept/reported, docx fails.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "partial")
        cfg.report.auto = True
        cfg.report.format = "both"
        md_path = Path(td) / "partial_report.md"
        result = {"success": True, "message": "ok", "files": ["existing.txt"]}

        def flaky_write(cfg, fmt=None, **kwargs):
            if fmt == "md":
                md_path.write_text("# partial\n", encoding="utf-8")
                return str(md_path)
            raise RuntimeError("docx render failed")

        with mock.patch.object(report, "write_report", side_effect=flaky_write):
            rep = attach_optional_report(cfg, result)
        info = rep["auto_report"]
        assert rep["success"] is True and info["requested"] is True
        assert info["ok"] is False and info["files"] == [str(md_path)]
        assert "docx render failed" in info["error"]
        assert rep["files"] == ["existing.txt", str(md_path)]
        assert md_path.is_file() and not (Path(td) / "partial_report.docx").exists()


def test_service_solve_core_never_imports_report_layers():
    """Static + fresh-subprocess proof: solve core needs no report/report_hook."""
    solve_path = Path(__file__).resolve().parent.parent / "cfdautopipe" / "service" / "solve.py"
    tree = ast.parse(solve_path.read_text(encoding="utf-8"))
    forbidden = ("cfdautopipe.report", "cfdautopipe.report_hook")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name in forbidden for a in node.names), node.lineno
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert mod not in forbidden, (mod, node.lineno)
            assert not any(a.name in ("report", "report_hook") for a in node.names), node.lineno

    script = textwrap.dedent("""
        import sys, tempfile
        from pathlib import Path
        from unittest import mock
        from cfdautopipe.service import solve
        from cfdautopipe.config import SimulationConfig

        assert "cfdautopipe.report" not in sys.modules
        assert "cfdautopipe.report_hook" not in sys.modules
        # Make both optional layers unimportable; the solver core must not touch them.
        sys.modules["cfdautopipe.report"] = None
        sys.modules["cfdautopipe.report_hook"] = None

        class _Lock:
            def __enter__(self):
                return {"label": "test", "pid": 1}
            def __exit__(self, *exc):
                return False

        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({
                "name": "corejob", "output_dir": td,
                "geometry": {"file": "g.step"},
                "report": {"auto": True, "format": "md"},
            })
            with mock.patch.object(solve, "_execute_impl",
                                   lambda *a, **k: {"success": True, "message": "ok",
                                                    "name": "corejob", "files": []}), \\
                    mock.patch("cfdautopipe.runtime_lock.acquire", lambda label: _Lock()):
                from cfdautopipe import run_approval as _ra
                _rec = _ra.create_approval(cfg, approved_by="test", source="cli")
                res = solve.execute(cfg, auto_report=True, approval=_rec)
            assert res["success"] is True and res["files"] == [], res
            assert "auto_report" not in res and "summary_warnings" in res, res
            names = [p.name for p in Path(td).iterdir()]
            assert not any("report" in n.lower() for n in names), names
        assert sys.modules.get("cfdautopipe.report") is None
        assert sys.modules.get("cfdautopipe.report_hook") is None
        print("decoupled-ok")
    """)
    proc = subprocess.run([sys.executable, "-c", script],
                          cwd=str(Path(__file__).resolve().parent.parent),
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and "decoupled-ok" in proc.stdout, (proc.stdout, proc.stderr)


def test_service_finalize_attaches_solver_warnings_without_report():
    from cfdautopipe.service import solve as solve_mod

    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "core")
        cfg._mesh_warnings = ["mesh warning M"]
        cfg._skipped_boundaries = ["outlet"]
        result = {"success": True, "message": "ok", "files": [],
                  "mesh_warnings": ["existing M"]}
        with mock.patch.dict(sys.modules, {"cfdautopipe.report": None,
                                           "cfdautopipe.report_hook": None}):
            out = solve_mod._finalize_result(cfg, result)
        assert out is result and out["success"] is True
        assert "mesh warning M" in out["mesh_warnings"]
        assert "existing M" in out["mesh_warnings"]
        assert any("outlet" in w for w in out["mesh_warnings"])
        assert any("mesh warning M" in w for w in out["summary_warnings"])
        assert any("参考值未设置" in w for w in out["summary_warnings"])


def _fake_service_execute(cfg, **kwargs):
    return {"success": True, "message": "ok", "name": cfg.name, "files": []}


def test_cli_run_no_report_and_default_report_outer_behavior():
    from cfdautopipe import cli

    parser = cli.build_parser()
    parsed_default = parser.parse_args(["run", "fake.yaml"])
    parsed_skip = parser.parse_args(["run", "--no-report", "fake.yaml"])
    assert parsed_default.no_report is False and parsed_skip.no_report is True

    # --no-report: cfg.report.auto may be True but no report is written.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "cli")
        cfg.report.auto = True
        cfg.report.format = "md"
        args = SimpleNamespace(yaml="fake.yaml", backend="auto",
                               auto_mesh=False, no_report=True,
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", side_effect=_fake_service_execute), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_OK, stderr.getvalue()
        assert not list(Path(td).glob("cli_report.*"))
        summary = json.loads((Path(td) / "cli.result.json").read_text(encoding="utf-8"))
        assert summary["success"] is True
        assert summary["auto_report"] == {
            "requested": False, "ok": None, "files": [], "error": ""}
        assert "report  :" not in stdout.getvalue()

    # Default (no flag): cfg.report.auto=True triggers the outer hook, summary carries it.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "cli")
        cfg.report.auto = True
        cfg.report.format = "md"
        args = SimpleNamespace(yaml="fake.yaml", backend="auto",
                               auto_mesh=False, no_report=False,
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", side_effect=_fake_service_execute), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_OK, stderr.getvalue()
        report_path = Path(td) / "cli_report.md"
        assert report_path.is_file()
        summary = json.loads((Path(td) / "cli.result.json").read_text(encoding="utf-8"))
        info = summary["auto_report"]
        assert info["requested"] is True and info["ok"] is True
        assert info["files"] == [str(report_path)]
        assert "files" in summary and str(report_path) in summary["files"]
        assert "report  :" in stdout.getvalue()


def test_cli_auto_report_failure_is_nonfatal_but_explicit_report_fails():
    from cfdautopipe import cli

    # Automatic optional report failure: rc 0, explicit stderr, result unchanged.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "cli")
        cfg.report.auto = True
        cfg.report.format = "md"
        args = SimpleNamespace(yaml="fake.yaml", backend="auto",
                               auto_mesh=False, no_report=False,
                               approve=True, approved_by="test",
                               approval_ref=None, approval_file=None)
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch("cfdautopipe.service.execute", side_effect=_fake_service_execute), \
                mock.patch.object(report, "write_report",
                                  side_effect=RuntimeError("render boom")), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cli.cmd_run(args)
        assert rc == cli.EXIT_OK, (rc, stderr.getvalue())
        assert "report failed (non-fatal)" in stderr.getvalue()
        assert "render boom" in stderr.getvalue()
        summary = json.loads((Path(td) / "cli.result.json").read_text(encoding="utf-8"))
        assert summary["success"] is True
        info = summary["auto_report"]
        assert info["requested"] is True and info["ok"] is False
        assert "RuntimeError: render boom" in info["error"]
        assert not (Path(td) / "cli_report.md").exists()

    # Explicit report command failure: rc 1 (EXIT_RUN) and clear stderr.
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "cli")
        args = SimpleNamespace(yaml="fake.yaml", out="", format="md")
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "load_sim", return_value=cfg), \
                mock.patch.object(report, "write_report",
                                  side_effect=RuntimeError("explicit boom")), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cli.cmd_report(args)
        assert rc == cli.EXIT_RUN == 1, rc
        assert "report failed: explicit boom" in stderr.getvalue()


def test_report_run_status():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "st", "output_dir": td})
        md = report.build_report(cfg, status="failed", message="mesh failed")
        assert "运行状态：失败" in md and "mesh failed" in md
        assert "运行状态：成功" in report.build_report(cfg, status="success")


def test_report_no_timestamp():
    with tempfile.TemporaryDirectory() as td:
        cfg = _make_run(td, "det")
        a = report.build_report(cfg, no_timestamp=True)
        b = report.build_report(cfg, no_timestamp=True)
        assert a == b, "no_timestamp 报告应当确定可复现"
        assert "生成时间" not in a
        assert "生成时间" in report.build_report(cfg)


def test_report_partial_and_corrupt():
    """Only workflow.json + a corrupt residuals file must still render."""
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "p", "output_dir": td})
        (Path(td) / "p_workflow.json").write_text(json.dumps({
            "config": {"fluid": {"time": "steady"}}}), encoding="utf-8")
        (Path(td) / "p_residuals.json").write_text("{not json", encoding="utf-8")
        md = report.build_report(cfg)
        assert "steady" in md
        # corrupt/absent data -> sections omitted, no debug text
        assert "（无" not in md and "来源：" not in md


def test_report_long_residuals_truncated():
    with tempfile.TemporaryDirectory() as td:
        cfg = SimulationConfig.from_dict({"name": "long", "output_dir": td})
        (Path(td) / "long_residuals.json").write_text(json.dumps({
            "continuity": [1.0 / (i + 1) for i in range(5000)]}),
            encoding="utf-8")
        md = report.build_report(cfg)
        assert "continuity" in md
        assert "2.000e-04" in md  # last value (1/5000), not the whole series
        assert len(md) < 20000, "残差历史不应撑爆报告"


if __name__ == "__main__":
    test_build_report_sections()
    test_boundary_section()
    test_write_report_file()
    test_report_without_artifacts()
    test_write_report_docx()
    test_figures_and_docx_embed()
    test_figures_degrade_without_matplotlib()
    test_auto_report_and_archive()
    test_auto_report_disabled()
    test_report_run_status()
    test_report_no_timestamp()
    test_report_partial_and_corrupt()
    test_report_long_residuals_truncated()
    print("all report tests passed")
