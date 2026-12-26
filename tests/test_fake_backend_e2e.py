"""End-to-end fake backend flows: CLI, WebUI subprocess, reports, run view.

# layer: fake-integration

Run: python tests/test_fake_backend_e2e.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import base_config_dict, isolated_env, write_case  # noqa: E402
from cfdautopipe import solver_backend as SB  # noqa: E402
from cfdautopipe.report import build_report  # noqa: E402
from cfdautopipe.report_service import export_report_files  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
from webui import projects as webui_projects  # noqa: E402
from webui import run_view  # noqa: E402
from webui import runner as webui_runner  # noqa: E402


def _yaml_for(td):
    data = base_config_dict(td, name="cli_fake")
    data["report"] = {"auto": True, "format": "md", "language": "zh"}
    path = Path(td) / "case.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")
    return path


def _env_for(td, **extra):
    env = dict(os.environ)
    env.update({
        "PYTHONPATH": str(ROOT),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "CFDAUTOPIPE_DATA_ROOT": str(Path(td) / "dev-data"),
        "CFDAUTOPIPE_JOB_STORE_DIR": str(Path(td) / "dev-job-store"),
        "CFDAUTOPIPE_MEMORY_DB": str(Path(td) / "dev-memory" / "results_db.json"),
        "CFDAPIPE_FLUENT_LOCK": str(Path(td) / "fluent.lock"),
        "CFDAUTOPIPE_FAKE_SCENARIO": "steady_converge",
    })
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _wait_run(handle, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = handle.refresh()
        if st != webui_runner.RUNNING:
            return st
        time.sleep(0.05)
    raise AssertionError(f"run did not finish in {timeout}s; status={handle.status}")


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_cli_run_mock_generates_simulated_artifacts_and_report():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="steady_converge"):
            yaml_path = _yaml_for(td)
            proc = subprocess.run(
                [sys.executable, "-m", "cfdautopipe.cli", "run", str(yaml_path),
                 "--backend", "mock", "--approve", "--approved-by", "test"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
                env=_env_for(td))
        assert proc.returncode == 0, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
        assert "simulated: true" in proc.stdout and "模拟运行" in proc.stdout, proc.stdout[-1200:]
        out = Path(td) / "out"
        result = json.loads((out / "cli_fake.result.json").read_text(encoding="utf-8"))
        assert result["success"] is True and result["simulated"] is True, result
        assert result["backend"] == "fake" and result["scenario"] == "steady_converge"
        snaps = sorted(out.glob("cli_fake*result_snapshot*.json"))
        assert snaps, list(out.iterdir())
        snap = json.loads(snaps[-1].read_text(encoding="utf-8"))
        assert snap["simulated"] is True and snap["provenance"]["backend"] == "fake"
        reports = list(out.glob("cli_fake*report*.md"))
        assert reports, list(out.iterdir())
        report_text = reports[-1].read_text(encoding="utf-8")
        assert "模拟运行（非真实求解）" in report_text, report_text[:500]
        assert not (Path(td) / "dev-memory" / "results_db.json").read_text(
            encoding="utf-8").count('"simulated": true') == 0


def test_cli_report_export_marks_simulated_snapshot_and_manifest():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td):
            yaml_path = _yaml_for(td)
            proc = subprocess.run(
                [sys.executable, "-m", "cfdautopipe.cli", "run", str(yaml_path),
                 "--backend", "fake", "--no-report", "--approve", "--approved-by", "test"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
                env=_env_for(td))
            assert proc.returncode == 0, proc.stderr[-1000:]
            snap = sorted((Path(td) / "out").glob("*result_snapshot*.json"))[-1]
            report_path = Path(td) / "export" / "report.md"
            manifest_path = Path(td) / "export" / "report.manifest.json"
            exp = subprocess.run(
                [sys.executable, "-m", "cfdautopipe.cli", "report-export",
                 str(snap), "--out", str(report_path),
                 "--manifest", str(manifest_path), "--json"],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
                env=_env_for(td))
        assert exp.returncode == 0, (exp.stdout, exp.stderr)
        summary = json.loads(exp.stdout)
        assert summary["ok"] is True and summary["context_status"] == "WARN", summary
        text = report_path.read_text(encoding="utf-8")
        assert "模拟运行（非真实求解）" in text, text[:500]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["simulated"] is True
        assert manifest["simulated_cases"][0]["case_id"] == "cli_fake"
        assert manifest["status"] == "completed_with_warnings"


def test_webui_runner_success_and_summary_mark_simulated():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="steady_converge"):
            proj = webui_projects.create_project("fake_proj", td)
            run_dir = webui_projects.new_run_dir(proj)
            data = base_config_dict(td, name="cli_fake")
            data["output_dir"] = str(run_dir)
            data["report"] = {"auto": False}
            yaml_path = Path(td) / "runner_case.yaml"
            yaml_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")
            events = run_dir / "cli_fake.events.jsonl"
            handle = webui_runner.start_yaml_run(
                yaml_path, run_dir=run_dir, out_dir=run_dir,
                events_path=events, cwd=ROOT, auto_mesh=False, backend="mock",
                approve=True, approved_by="test")
            status = _wait_run(handle)
            events_seen = handle.take_events()
            lines = list(handle.lines)
        assert status == webui_runner.DONE, (status, handle.exit_code, lines[-10:])
        assert handle.exit_code == 0
        assert any(e.get("event") == "run_start" for e in events_seen), events_seen
        assert any(e.get("event") == "step" and e.get("tool") == "iterate"
                   for e in events_seen), events_seen
        record = webui_projects.read_run_json(run_dir)
        assert record["status"] == webui_runner.DONE
        result = json.loads((run_dir / "cli_fake.result.json").read_text(encoding="utf-8"))
        assert result["simulated"] is True
        summary = run_view.summarize_run(run_dir, project_path=proj)
        assert summary["simulated"] is True, summary


def test_webui_runner_cancel_long_fake_scenario():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="cancelled"):
            proj = webui_projects.create_project("cancel_proj", td)
            run_dir = webui_projects.new_run_dir(proj)
            data = base_config_dict(td, name="cancel_fake")
            data["output_dir"] = str(run_dir)
            data["solve"]["max_iterations"] = 60
            data["report"]["auto"] = False
            yaml_path = Path(td) / "cancel.yaml"
            yaml_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")
            events = run_dir / "cancel_fake.events.jsonl"
            handle = webui_runner.start_yaml_run(
                yaml_path, run_dir=run_dir, out_dir=run_dir,
                events_path=events, cwd=ROOT, auto_mesh=False, backend="fake",
                approve=True, approved_by="test")
            deadline = time.time() + 15
            started = time.time()
            while time.time() < deadline:
                handle.take_events()
                if any(n == "read_case" for n in handle.step_names()):
                    time.sleep(0.4)  # let the fake enter its long iterate step
                    break
                if handle.refresh() != webui_runner.RUNNING:
                    break
                if time.time() - started > 1.5 and handle.refresh() == webui_runner.RUNNING:
                    break
                time.sleep(0.1)
            action = handle.stop(grace=2.0)
        assert handle.status == webui_runner.CANCELLED, (handle.status, action, list(handle.lines)[-5:])
        assert handle.proc.poll() is not None
        assert webui_projects.read_run_json(run_dir)["status"] == webui_runner.CANCELLED
        assert not (run_dir / "cancel_fake.completed.json").exists()


def test_legacy_report_and_report_context_mark_simulated():
    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_FAKE_SCENARIO="steady_converge"):
            from _harness import base_config_dict
            from cfdautopipe import service

            cfg = SimulationConfig.from_dict(base_config_dict(td, name="rpt"))
            rep = service.execute(cfg, approval=_approval_for(cfg), backend="fake", auto_report=False)
            assert rep["success"] is True
            md_zh = build_report(cfg, lang="zh")
            md_en = build_report(cfg, lang="en")
            assert "模拟运行（非真实求解）" in md_zh
            assert "SIMULATED RUN" in md_en
            out_md = Path(td) / "ctx.md"
            summary = export_report_files(
                [rep["snapshot_path"]], output=str(out_md),
                manifest=str(Path(td) / "ctx.manifest.json"))
            assert summary["ok"] is True
            assert "模拟运行（非真实求解）" in out_md.read_text(encoding="utf-8")
            manifest = json.loads((Path(td) / "ctx.manifest.json").read_text(encoding="utf-8"))
            assert manifest["simulated"] is True


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend e2e tests passed ({len(fns)})")
