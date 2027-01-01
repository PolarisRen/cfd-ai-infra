"""Offline tests for the STAR-CCM+ 2306 P1 adapter skeleton.

Run: python tests/test_starccm_2306_adapter.py

No STAR-CCM+ installation, licence server, Fluent, subprocess solver or real
mesh is used.  Every simulated result must stay explicitly marked simulated.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import cli
from cfdautopipe import starccm_adapter as SA


def _make_install(root: Path, version_text: str | None = "STAR-CCM+ 2306.0",
                  exe_name: str = "starccm+.bat") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / exe_name).write_text("stub executable; never run by tests\n", encoding="utf-8")
    if version_text is not None:
        (root / "version.txt").write_text(version_text + "\n", encoding="utf-8")
    return root


def _make_standard_install(root: Path, presentation_version: str = "2306",
                           *, include_bin: bool = True) -> Path:
    """Build the normal STAR-CCM+ layout: star/bin + star/lib/win64/... + RELEASE_NOTES."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "star").mkdir(exist_ok=True)
    (root / "star" / "RELEASE_NOTES").write_text(
        'release_number="18.04.008"\n'
        'release_date="Wed Jun 7 18:10:12 UTC 2023"\n'
        f'presentation_version="{presentation_version}"\n',
        encoding="utf-8",
    )
    if include_bin:
        bin_dir = root / "star" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / "starccm+.bat").write_text("stub wrapper; never run\n", encoding="utf-8")
        (bin_dir / "starccmw.bat").write_text("stub wrapper; never run\n", encoding="utf-8")
        # Unix launcher script is present on Windows installs too; it must not
        # win over the Windows batch wrapper.
        (bin_dir / "starccm+").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    lib_dir = (root / "star" / "lib" / "win64" / "clang11.1vc14.2-r8" / "lib")
    lib_dir.mkdir(parents=True, exist_ok=True)
    (lib_dir / "starccm+.exe").write_text("stub binary; never run\n", encoding="utf-8")
    return root


def _detect(root: Path | None = None, *, env: dict | None = None) -> dict:
    """Detect against a synthetic STARCCM_HOME with common dirs disabled."""
    env_map = dict(env or {})
    if root is not None:
        env_map["STARCCM_HOME"] = str(root)
    with mock.patch.object(SA, "_common_install_bases", return_value=[]):
        # no PATH -> no shutil.which lookup; no subprocess is ever involved
        env_map.setdefault("PATH", "")
        return SA.detect_starccm(env=env_map)


@contextlib.contextmanager
def _forbid_external_process():
    def boom(*args, **kwargs):
        raise AssertionError("no external process may be launched by the offline adapter")

    with mock.patch("subprocess.run", side_effect=boom), \
            mock.patch("subprocess.Popen", side_effect=boom), \
            mock.patch("subprocess.check_output", side_effect=boom), \
            mock.patch("os.system", side_effect=boom):
        yield


def test_capabilities_declare_2306_offline_skeleton():
    caps = SA.capabilities()
    assert caps["baseline_version"] == "2306"
    assert caps["supported_versions"] == ["2306"]
    assert caps["solver"] == "Simcenter STAR-CCM+"
    assert caps["adapter_stage"] == "P1_offline_skeleton"
    assert caps["real_execution"] is False
    assert caps["real_backend_implemented"] is False
    assert caps["detection"]["read_only"] is True
    assert caps["detection"]["executes_solver"] is False
    assert caps["detection"]["runs_subprocess"] is False
    assert caps["dry_run"]["supported"] is True
    assert caps["dry_run"]["executes_solver"] is False
    assert caps["dry_run"]["macro_generated"] is False
    assert caps["fake_backend"]["explicit_opt_in"] is True
    assert caps["fake_backend"]["auto_selectable"] is False
    assert caps["fake_backend"]["simulated"] is True
    assert caps["fake_backend"]["deterministic"] is True
    assert caps["fake_backend"]["executes_solver"] is False
    # Compare against the module constant; caller mutations must not leak.
    caps["baseline_version"] = "mutated"
    assert SA.STARCCM_2306_CAPABILITIES["baseline_version"] == "2306"
    assert SA.capabilities()["baseline_version"] == "2306"


def test_version_inference_strings():
    assert SA._infer_version("Simcenter STAR-CCM+ 2306.0.0") == "2306"
    assert SA._infer_version("STAR-CCM+2306") == "2306"
    assert SA._infer_version("STAR-CCM+ 23.06.002") == "2306"
    assert SA._infer_version("STAR-CCM+2404") == "2404"
    assert SA._infer_version("STAR-CCM+ 2210.1") == "2210"
    assert SA._infer_version("STAR-CCM+") is None
    assert SA._infer_version("") is None
    assert SA._infer_version(None) is None


def test_detect_not_installed_clean_state():
    det = _detect(None, env={})
    assert det["status"] == "not_installed"
    assert det["installed"] is False
    assert det["version"] is None
    assert det["baseline_match"] is False
    assert det["executable"] == {"found": False, "name": None, "kind": None}
    assert det["candidate_count"] == 0
    assert det["licence"]["env_configured"] is False
    assert det["read_only"] is True
    assert det["solver_started"] is False
    assert det["real_execution_ready"] is False
    text = json.dumps(det, ensure_ascii=False)
    assert "root" not in det and "path" not in det
    assert "C:\\" not in text


def test_detect_synthetic_2306_requires_licence_then_detects(tmp_root: Path):
    root = _make_install(tmp_root / "STAR-CCM+2306")
    without_licence = _detect(root, env={})
    assert without_licence["status"] == "licence_unavailable"
    assert without_licence["installed"] is True
    assert without_licence["version"] == "2306"
    assert without_licence["baseline_match"] is True
    assert without_licence["source"] == "env"
    assert without_licence["executable"] == {
        "found": True, "name": "starccm+.bat", "kind": "batch_wrapper"}
    assert without_licence["licence"]["status"] == "not_configured"
    assert without_licence["licence"]["verified"] is False
    assert without_licence["real_execution_ready"] is False

    secret = "27000@licence.invalid;SECRET-KEY-DO-NOT-PRINT"
    with_licence = _detect(root, env={"CDLMD_LICENSE_FILE": secret})
    assert with_licence["status"] == "detected"
    assert with_licence["baseline_match"] is True
    assert with_licence["licence"] == {
        "status": "configured_unverified",
        "env_configured": True,
        "checked_by": "environment_presence_only",
        "verified": False,
        "solver_licence_checked_out": False,
        "key_reported": False,
    }
    assert with_licence["read_only"] is True
    assert with_licence["solver_started"] is False
    assert with_licence["real_execution_ready"] is False


def test_detect_never_leaks_path_or_licence_value(tmp_root: Path):
    root = _make_install(tmp_root / "STAR-CCM+2306")
    secret = "port@licence-host.example;TOP-SECRET-LICENCE-VALUE-42"
    det = _detect(root, env={
        "CDLMD_LICENSE_FILE": secret,
        "LM_LICENSE_FILE": "/private/path/to/licence.dat",
    })
    text = json.dumps(det, ensure_ascii=False)
    assert det["status"] == "detected"
    assert secret not in text
    assert "licence-host.example" not in text
    assert "TOP-SECRET" not in text
    assert "licence.dat" not in text
    assert str(root) not in text
    assert str(root.parent) not in text
    assert root.name not in text
    for forbidden_key in ("root", "install_dir", "executable_path", "path", "licence_key"):
        assert forbidden_key not in det


def test_detect_executable_variants_and_out_of_baseline(tmp_root: Path):
    expected_kinds = {
        "starccm+": "launcher",
        "starccm+.bat": "batch_wrapper",
        "starccm+.exe": "windows_executable",
    }
    for exe_name, kind in expected_kinds.items():
        root = _make_install(tmp_root / f"STAR-CCM+2306-{exe_name}", exe_name=exe_name)
        det = _detect(root, env={"CDLMD_LICENSE_FILE": "configured"})
        assert det["status"] == "detected", (exe_name, det)
        assert det["executable"] == {"found": True, "name": exe_name, "kind": kind}

    root2404 = _make_install(tmp_root / "STAR-CCM+2404",
                             version_text="Simcenter STAR-CCM+ 2404.0")
    det2404 = _detect(root2404, env={"CDLMD_LICENSE_FILE": "configured"})
    assert det2404["status"] == "out_of_baseline"
    assert det2404["installed"] is True
    assert det2404["version"] == "2404"
    assert det2404["baseline_match"] is False
    assert det2404["real_execution_ready"] is False

    unknown = tmp_root / "starccm_custom"
    _make_install(unknown, version_text=None)
    det_unknown = _detect(unknown, env={})
    assert det_unknown["status"] == "out_of_baseline"
    assert det_unknown["version"] is None
    assert det_unknown["baseline_match"] is False


def test_detect_standard_install_layout_and_release_notes(tmp_root: Path):
    root = _make_standard_install(tmp_root / "STAR-CCM+18.04.008-R8")
    with _forbid_external_process():
        without_licence = _detect(root, env={})
        with_licence = _detect(root, env={"CDLMD_LICENSE_FILE": "configured"})
    for det in (without_licence, with_licence):
        assert det["installed"] is True
        assert det["version"] == "2306"
        assert det["version_known"] is True
        assert det["version_source"] == "release_notes"
        assert det["baseline_match"] is True
        assert det["source"] == "env"
        assert det["candidate_count"] == 1
        assert det["executable"] == {
            "found": True, "name": "starccm+.bat", "kind": "batch_wrapper"}
        assert det["read_only"] is True
        assert det["solver_started"] is False
        assert det["real_execution_ready"] is False
        text = json.dumps(det, ensure_ascii=False)
        assert str(root) not in text
        assert str(root.parent) not in text
        assert root.name not in text
        assert "executable_path" not in det
    assert without_licence["status"] == "licence_unavailable"
    assert with_licence["status"] == "detected"
    assert with_licence["licence"]["status"] == "configured_unverified"
    assert with_licence["licence"]["verified"] is False

    # The nested lib executable alone is also recognized.
    lib_only = tmp_root / "STAR-CCM+18.04.008-R8-libonly"
    _make_standard_install(lib_only, include_bin=False)
    det_lib = _detect(lib_only, env={"CDLMD_LICENSE_FILE": "configured"})
    assert det_lib["status"] == "detected"
    assert det_lib["version"] == "2306"
    assert det_lib["executable"] == {
        "found": True, "name": "starccm+.exe", "kind": "windows_executable"}

    # Another presentation version is reported as out of baseline rather than
    # being confused with the legacy 18.04 release number.
    other = tmp_root / "STAR-CCM+18.04.008-R8-other"
    _make_standard_install(other, presentation_version="2404")
    det_other = _detect(other, env={"CDLMD_LICENSE_FILE": "configured"})
    assert det_other["status"] == "out_of_baseline"
    assert det_other["version"] == "2404"
    assert det_other["version_source"] == "release_notes"
    assert det_other["baseline_match"] is False


def test_detect_standard_install_found_via_path_is_normalized(tmp_root: Path):
    root = _make_standard_install(tmp_root / "STAR-CCM+18.04.008-R8")
    bat = root / "star" / "bin" / "starccm+.bat"
    seen_calls = []

    def fake_which(name: str, path: str | None = None):
        seen_calls.append(name)
        return str(bat) if name in ("starccm+.bat", "starccm+") else None

    env = {"PATH": str(bat.parent), "CDLMD_LICENSE_FILE": "configured"}
    with _forbid_external_process():
        det = SA.detect_starccm(
            env=env, candidate_roots=[], which_func=fake_which)
    assert det["status"] == "detected"
    assert det["source"] == "path"
    assert det["version"] == "2306"
    assert det["version_source"] == "release_notes"
    assert det["executable"] == {
        "found": True, "name": "starccm+.bat", "kind": "batch_wrapper"}
    assert seen_calls  # PATH lookup itself is mocked; no process is started.
    assert str(root) not in json.dumps(det, ensure_ascii=False)


def test_detection_runs_no_subprocess_and_never_starts_solver(tmp_root: Path):
    root = _make_install(tmp_root / "STAR-CCM+2306")
    with _forbid_external_process():
        det = _detect(root, env={"CDLMD_LICENSE_FILE": "configured"})
    assert det["status"] == "detected"
    assert det["solver_started"] is False


def test_dry_run_plan_offline_no_writes(tmp_root: Path):
    out_dir = tmp_root / "plan_out"
    case_path = tmp_root / "demo.sim"
    cfg = {
        "name": "demo_case",
        "output_dir": str(out_dir),
        "case_file": str(case_path),
        "solve": {"max_iterations": 37},
    }
    plan = SA.build_dry_run_plan(
        cfg, wall_time_s=120, max_cores=2)
    assert plan["schema"] == "starccm.dry_run.v1"
    assert plan["status"] == "planned_dry_run"
    assert plan["solver_version"] == "2306"
    assert plan["executes_solver"] is False
    assert plan["writes_files"] is False
    assert plan["simulated"] is False
    case_inputs = [i for i in plan["inputs"] if i["role"] == "case_or_mesh"]
    assert len(case_inputs) == 1 and case_inputs[0]["path"] == str(case_path)
    assert case_inputs[0]["required"] is True
    assert plan["macro"]["suggested_path"].endswith(".java")
    assert plan["macro"]["generated"] is False
    assert plan["macro"]["executable"] is False
    assert plan["macro"]["api_calls_validated"] is False
    assert plan["macro"]["preview_lines"]
    assert all(line.startswith("//") for line in plan["macro"]["preview_lines"])
    assert plan["output"]["directory"] == str(out_dir)
    assert plan["output"]["results_json"].endswith("results.json")
    assert plan["budget"] == {
        "max_iterations": 37, "wall_time_s": 120.0, "max_cores": 2,
        "planning_only": True,
    }
    assert plan["approval"]["required"] is True
    assert plan["approval"]["explicit_user_approval"] is True
    assert plan["approval"]["contract_test_required"] is True
    assert not out_dir.exists()
    assert not Path(plan["macro"]["suggested_path"]).exists()

    # Object-style cfg is accepted as well; explicit overrides win.
    obj_cfg = SimpleNamespace(
        name="obj_case", output_dir=str(tmp_root / "obj_out"),
        case_file=None,
        solve=SimpleNamespace(max_iterations=50),
        geometry=SimpleNamespace(file=str(tmp_root / "geom.step")),
    )
    obj_plan = SA.build_dry_run_plan(obj_cfg, max_iterations=55,
                                     wall_time_s=60, max_cores=1)
    assert obj_plan["name"] == "obj_case"
    assert obj_plan["budget"]["max_iterations"] == 55
    assert obj_plan["budget"]["wall_time_s"] == 60.0
    assert obj_plan["budget"]["max_cores"] == 1
    assert {i["role"] for i in obj_plan["inputs"]} == {"case_or_mesh", "geometry"}
    with _forbid_external_process():
        SA.build_dry_run_plan(cfg)


def test_fake_backend_requires_explicit_opt_in_and_auto_never_fake():
    empty = {}
    assert SA.resolve_starccm_backend(None, env=empty).name == "auto"
    assert SA.resolve_starccm_backend(None, env=empty).simulated is False
    assert SA.resolve_starccm_backend("auto", env=empty).name == "auto"
    assert SA.resolve_starccm_backend("auto", env=empty).simulated is False
    # Generic Fluent/dev flags must not make STAR-CCM+ auto select fake.
    generic = {
        "CFDAUTOPIPE_SOLVER_BACKEND": "fake",
        "CFDAUTOPIPE_DEV_FAKE": "1",
    }
    generic_sel = SA.resolve_starccm_backend(None, env=generic)
    assert generic_sel.name == "auto" and generic_sel.simulated is False

    for alias in ("fake", "mock", "starccm-fake", "simulated"):
        sel = SA.resolve_starccm_backend(alias, env=empty)
        assert sel.name == "fake" and sel.simulated is True
        assert sel.source == "cli"
        assert sel.scenario == "steady_converge"

    env_sel = SA.resolve_starccm_backend(None, env={
        "CFDAUTOPIPE_STARCCM_BACKEND": "fake",
        "CFDAUTOPIPE_STARCCM_FAKE_SCENARIO": "steady_diverge",
    })
    assert env_sel.name == "fake" and env_sel.simulated is True
    assert env_sel.source == "env" and env_sel.scenario == "steady_diverge"

    dev_flag = SA.resolve_starccm_backend("auto", env={"CFDAUTOPIPE_STARCCM_FAKE": "1"})
    assert dev_flag.name == "fake" and dev_flag.simulated is True

    for bad in ("magic-solver", "pyfluent"):
        try:
            SA.resolve_starccm_backend(bad, env=empty)
        except ValueError as exc:
            assert "unknown STAR-CCM+ backend" in str(exc)
        else:
            raise AssertionError("unknown backend must raise ValueError")
    try:
        SA.resolve_starccm_backend(None, env={"CFDAUTOPIPE_STARCCM_BACKEND": "magic"})
    except ValueError:
        pass
    else:
        raise AssertionError("unknown env backend must raise ValueError")

    def _detect_not_installed(**kwargs):
        return {"status": "not_installed"}

    def _detect_licence(**kwargs):
        return {"status": "licence_unavailable"}

    def _detect_2306(**kwargs):
        return {"status": "detected"}

    sel = SA.select_starccm_backend("auto", env=empty, detect_fn=_detect_not_installed)
    assert sel.name == "not_installed" and sel.simulated is False
    sel = SA.select_starccm_backend("auto", env=empty, detect_fn=_detect_licence)
    assert sel.name == "licence_unavailable" and sel.simulated is False
    sel = SA.select_starccm_backend("auto", env=empty, detect_fn=_detect_2306)
    assert sel.name == "real" and sel.simulated is False
    assert sel.detection_status == "detected"

    def _must_not_detect(**kwargs):
        raise AssertionError("explicit fake selection must not trigger detection")

    explicit = SA.select_starccm_backend("fake", env=empty, detect_fn=_must_not_detect)
    assert explicit.name == "fake" and explicit.simulated is True


def test_fake_backend_result_is_deterministic_and_marked_simulated():
    cfg = {"name": "demo", "solve": {"max_iterations": 40}}
    first = SA.FakeStarCCM2306Backend().solve(cfg)
    second = SA.FakeStarCCM2306Backend(seed=None).solve(cfg)
    assert first == second
    assert first["schema"] == "starccm.fake_result.v1"
    assert first["solver"] == "starccm"
    assert first["solver_version"] == "2306"
    assert first["backend"] == "fake"
    assert first["simulated"] is True
    assert first["status"] == "simulated"
    assert first["success"] is True
    assert first["verified"] is False
    assert first["executes_solver"] is False
    assert first["real_solver_invoked"] is False
    assert first["fabricated_for_testing"] is True
    assert 0 < first["iterations_done"] <= 40
    assert first["provenance"]["simulated"] is True
    assert first["provenance"]["backend"] == "fake"
    assert first["provenance"]["solver_version"] == "2306"
    assert first["provenance"]["real_solver_invoked"] is False
    assert SA.is_simulated_result(first) is True
    assert SA.is_simulated_result({"success": True}) is False
    assert SA.is_simulated_result({"provenance": {"simulated": True}}) is True

    failed = SA.FakeStarCCM2306Backend(scenario="steady_diverge").solve(cfg)
    assert failed["status"] == "simulated_failed"
    assert failed["success"] is False and failed["converged"] is False
    assert failed["CL"] is None and failed["CD"] is None
    assert failed["simulated"] is True
    assert failed["provenance"]["simulated"] is True
    assert failed == SA.FakeStarCCM2306Backend(scenario="steady_diverge").solve(cfg)
    try:
        SA.FakeStarCCM2306Backend(scenario="not-a-scenario")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown fake scenario must raise ValueError")

    marked = SA.mark_simulated_result({"success": True, "message": "test"})
    assert marked["simulated"] is True and marked["backend"] == "fake"
    assert marked["status"] == "simulated"
    assert marked["provenance"]["simulated"] is True
    assert SA.mark_simulated_result("not-a-dict") == "not-a-dict"

    # If the separately reviewed shared solver_backend module is merged, its
    # generic simulated-result predicate must recognize this provenance shape.
    try:
        from cfdautopipe import solver_backend as shared
    except Exception:  # noqa: BLE001 - module may not be merged yet
        shared = None
    if shared is not None and hasattr(shared, "is_simulated_result"):
        assert shared.is_simulated_result(first) is True


def test_run_starccm_auto_and_explicit_paths_never_launch_solver():
    cfg = {"name": "x", "solve": {"max_iterations": 20}}
    with _forbid_external_process():
        fake_res = SA.run_starccm(cfg, backend="fake", env={})
        assert fake_res["simulated"] is True
        assert fake_res["backend"] == "fake"
        assert fake_res["provenance"]["simulated"] is True
        assert SA.is_simulated_result(fake_res) is True

        no_install = SA.run_starccm(
            cfg, backend="auto", env={},
            detect_fn=lambda **kwargs: {"status": "not_installed"})
        assert no_install["success"] is False
        assert no_install["status"] == "not_installed"
        assert no_install["simulated"] is False
        assert no_install["real_solver_invoked"] is False
        assert not SA.is_simulated_result(no_install)

        no_licence = SA.run_starccm(
            cfg, backend="auto", env={},
            detect_fn=lambda **kwargs: {"status": "licence_unavailable"})
        assert no_licence["success"] is False
        assert no_licence["status"] == "licence_unavailable"
        assert no_licence["simulated"] is False
        assert no_licence["real_solver_invoked"] is False

        pending_real = SA.run_starccm(
            cfg, backend="auto", env={},
            detect_fn=lambda **kwargs: {"status": "detected"})
        assert pending_real["success"] is False
        assert pending_real["status"] == "real_backend_not_implemented"
        assert pending_real["simulated"] is False
        assert pending_real["backend"] == "starccm"
        assert pending_real["real_solver_invoked"] is False
        assert pending_real["executes_solver"] is False
        assert not SA.is_simulated_result(pending_real)


def _run_cli(argv: list[str], env: dict | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env or {}, clear=True), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_cli_starccm_probe_json_and_text():
    with mock.patch.object(SA, "_common_install_bases", return_value=[]):
        rc, out, err = _run_cli(["starccm-probe", "--json", "--mode", "all"])
        assert rc == 0 and err == "", (rc, err)
        payload = json.loads(out)
        assert payload["schema"] == "starccm.probe.v1"
        assert payload["baseline_version"] == "2306"
        assert payload["read_only"] is True and payload["executes_solver"] is False
        assert payload["detect"]["status"] == "not_installed"
        assert payload["dry_run"]["status"] == "planned_dry_run"
        assert payload["dry_run"]["executes_solver"] is False
        assert payload["fake"]["simulated"] is True
        assert payload["fake"]["auto_selectable"] is False
        assert payload["fake"]["explicit_opt_in_required"] is True
        assert payload["fake"]["executes_solver"] is False

        rc, out, err = _run_cli(["starccm-probe", "--json", "--mode", "detect"])
        assert rc == 0 and err == ""
        det = json.loads(out)
        assert det["status"] == "not_installed"

        rc, out, err = _run_cli(["starccm-probe", "--json", "--mode", "fake"])
        assert rc == 0 and err == ""
        fake = json.loads(out)
        assert fake["simulated"] is True and fake["auto_selectable"] is False

        rc, out, err = _run_cli(["starccm-probe"])
        assert rc == 0 and err == ""
        assert "STAR-CCM+ 2306 probe" in out
        assert "not_installed" in out
        assert "auto_selectable   : False" in out
        assert "planned_dry_run" in out


def test_cli_starccm_probe_dry_run_yaml(tmp_root: Path):
    out_dir = tmp_root / "cli_plan_out"
    example = ROOT / "examples" / "pipe_flow.yaml"
    rc, out, err = _run_cli([
        "starccm-probe", "--json", "--mode", "dry-run",
        "--yaml", str(example), "--output-dir", str(out_dir),
        "--max-iterations", "21", "--wall-time-s", "90", "--max-cores", "3",
    ])
    assert rc == 0 and err == "", (rc, err)
    plan = json.loads(out)
    assert plan["status"] == "planned_dry_run"
    assert plan["name"] == "pipe_flow_steady"
    assert plan["budget"] == {
        "max_iterations": 21, "wall_time_s": 90.0, "max_cores": 3,
        "planning_only": True,
    }
    assert plan["output"]["directory"] == str(out_dir)
    assert plan["macro"]["suggested_path"].startswith(str(out_dir))
    assert plan["executes_solver"] is False
    assert not out_dir.exists()

    rc, out, err = _run_cli([
        "starccm-probe", "--yaml", str(tmp_root / "missing.yaml"), "--json"])
    assert rc == cli.EXIT_CONFIG
    assert "config error" in err


def test_script_wrapper_reports_fake_status_only():
    script = ROOT / "scripts" / "starccm_probe.py"
    assert script.is_file()
    proc = subprocess.run(
        [sys.executable, str(script), "--json", "--mode", "fake"],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["backend"] == "fake" and data["simulated"] is True
    assert data["auto_selectable"] is False and data["executes_solver"] is False


def test_recipe_stays_draft_and_docs_describe_offline_skeleton():
    recipe = (ROOT / "knowledge" / "recipes" / "cards"
              / "suboff-added-mass-3d-starccm-pmm.yaml").read_text(encoding="utf-8")
    assert re.search(r"^status: draft\s*$", recipe, re.M)
    assert "validation_evidence: []" in recipe
    for doc_name in ("STARCCM_2306_ADAPTER_PLAN.md",
                     "STARCCM_2306_ADAPTER_PLAN.en.md",
                     "STARCCM_2306_ADAPTER_PLAN.zh-CN.md"):
        doc_path = ROOT / "docs" / doc_name
        if not doc_path.is_file():
            continue
        text = doc_path.read_text(encoding="utf-8")
        assert "starccm-probe" in text
        assert "2306" in text
        assert "P1" in text


if __name__ == "__main__":
    # Allow simple `python tests/test_starccm_2306_adapter.py` execution.
    import inspect
    passed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            params = inspect.signature(fn).parameters
            if params:
                with tempfile.TemporaryDirectory() as td:
                    fn(Path(td))
            else:
                fn()
            passed += 1
            print(f"PASS {name}")
    print(f"all {passed} starccm 2306 adapter tests passed")
