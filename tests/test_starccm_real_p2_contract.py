"""Offline contract tests for the minimal real STAR-CCM+ 2306 headless driver.

Run directly (pytest is not required):

    python tests/test_starccm_real_p2_contract.py

No STAR-CCM+ installation, licence server, real solver process or real .sim is
used here.  The approved-path tests replace only the internal process launch
with an in-process fake that writes synthetic logs and a synthetic artifact.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import starccm_adapter as SA
from cfdautopipe import starccm_real_driver as RD


@contextlib.contextmanager
def _forbid_external_process():
    def boom(*args, **kwargs):
        raise AssertionError("no external process may be launched here")

    with mock.patch("subprocess.run", side_effect=boom), \
            mock.patch("subprocess.Popen", side_effect=boom), \
            mock.patch("subprocess.check_output", side_effect=boom), \
            mock.patch("os.system", side_effect=boom):
        yield


def _make_install(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "star" / "bin").mkdir(parents=True, exist_ok=True)
    (root / "star" / "RELEASE_NOTES").write_text(
        'release_number="18.04.008"\n'
        'release_date="Wed Jun 7 18:10:12 UTC 2023"\n'
        'presentation_version="2306"\n',
        encoding="utf-8",
    )
    (root / "star" / "bin" / "starccm+.bat").write_text(
        "synthetic stub; never executed in offline tests\n", encoding="utf-8")
    return root


def _env(root: Path) -> dict[str, str]:
    return {
        "STARCCM_HOME": str(root),
        "CDLMD_LICENSE_FILE": "dummy-licence-value-must-not-leak",
        "PATH": "",
    }


@contextlib.contextmanager
def _isolated_install():
    with mock.patch.object(SA, "_common_install_bases", return_value=[]):
        yield


def _patched_detection_env(root: Path) -> dict[str, str]:
    return _env(root)


def test_capabilities_declare_minimal_explicit_contract_only():
    caps = RD.real_p2_contract_capabilities()
    assert caps["schema"] == "starccm.real_p2_contract.capabilities.v1"
    assert caps["baseline_version"] == "2306"
    assert caps["stage"] == "P2_minimal_headless_contract_only"
    assert caps["scope"] == RD.CONTRACT_SCOPE
    assert caps["explicit_approval_required"] is True
    assert caps["auto_selectable"] is False
    assert caps["default_behavior_changed"] is False
    assert caps["read_only_preflight"] is True
    assert caps["real_process_invoked_only_when_approved"] is True
    assert caps["geometry_import"] is False
    assert caps["meshing"] is False
    assert caps["physics_configuration"] is False
    assert caps["solver_run"] is False
    assert caps["results_extraction"] is False
    assert caps["sim_file_parsing"] is False
    assert caps["writes_minimal_sim"] is True
    assert caps["redacts_local_paths_in_result"] is True
    # Defensive: mutating one returned mapping must not affect a new call.
    caps["solver_run"] = True
    assert RD.real_p2_contract_capabilities()["solver_run"] is False


def test_preflight_is_read_only_and_does_not_leak_paths_or_licence_values():
    with tempfile.TemporaryDirectory() as td:
        root = _make_install(Path(td) / "synthetic_starccm_2306")
        env = _patched_detection_env(root)
        with _isolated_install(), _forbid_external_process():
            ready = RD.preflight_real_p2_contract(env=env)
            not_ready = RD.preflight_real_p2_contract(env={"PATH": ""})
        assert ready["schema"] == "starccm.real_p2_contract.plan.v1"
        assert ready["status"] == "ready_for_explicit_approval"
        assert ready["ready_for_explicit_approval"] is True
        assert ready["executes_solver"] is False
        assert ready["spawns_process"] is False
        assert ready["writes_files"] is False
        assert ready["approval"]["required"] is True
        assert ready["detection"]["status"] == "detected"
        assert ready["detection"]["version"] == "2306"
        text = json.dumps(ready, ensure_ascii=False)
        assert str(root) not in text
        assert "C:\\" not in text
        assert env["CDLMD_LICENSE_FILE"] not in text
        assert not_ready["status"] == "not_ready"
        assert not_ready["ready_for_explicit_approval"] is False
        assert not_ready["detection"]["status"] == "not_installed"


def test_unapproved_or_missing_ref_writes_nothing_and_never_spawns():
    with tempfile.TemporaryDirectory() as td:
        root = _make_install(Path(td) / "synthetic_starccm_2306")
        out_dir = Path(td) / "must_not_be_created"
        env = _patched_detection_env(root)
        with _isolated_install(), _forbid_external_process():
            results = [
                RD.run_minimal_headless_contract(out_dir, env=env),
                RD.run_minimal_headless_contract(
                    out_dir, approve=False, approval_ref="ok", env=env),
                RD.run_minimal_headless_contract(
                    out_dir, approve=1, approval_ref="ok", env=env),
                RD.run_minimal_headless_contract(
                    out_dir, approve=True, approval_ref="", env=env),
                RD.run_minimal_headless_contract(
                    out_dir, approve=True, approval_ref="   ", env=env),
            ]
        for result in results:
            assert result["status"] == "approval_required"
            assert result["schema"] == "starccm.real_p2_contract.v1"
            assert result["success"] is False
            assert result["verified_minimal_contract"] is False
            assert result["full_p2_implemented"] is False
            assert result["approved"] is False
            assert result["writes_files"] is False
            assert result["process_invoked"] is False
            assert result["real_starccm_process_invoked"] is False
            assert result["solver_run"] is False
            assert result["executes_solver"] is False
        assert not out_dir.exists()


def test_approved_preflight_failure_and_invalid_timeout_write_nothing():
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "must_not_be_created"
        with _forbid_external_process():
            failed = RD.run_minimal_headless_contract(
                out_dir,
                approve=True,
                approval_ref="test-approval",
                env={"PATH": ""},
                detect_fn=lambda **kwargs: {"status": "not_installed"},
            )
            try:
                RD.run_minimal_headless_contract(
                    out_dir, approve=True, approval_ref="test",
                    timeout_s=0, env={"PATH": ""})
            except ValueError:
                pass
            else:
                raise AssertionError("timeout_s=0 must raise ValueError")
            try:
                RD.run_minimal_headless_contract(
                    out_dir, approve=True, approval_ref="test",
                    timeout_s=601, env={"PATH": ""})
            except ValueError:
                pass
            else:
                raise AssertionError("timeout_s>600 must raise ValueError")
        assert failed["status"] == "preflight_not_installed"
        assert failed["success"] is False
        assert failed["approved"] is True
        assert failed["writes_files"] is False
        assert failed["process_invoked"] is False
        assert failed["solver_run"] is False
        assert not out_dir.exists()


def test_minimal_macro_template_is_verified_shape_and_path_free():
    java = RD.MINIMAL_CONTRACT_MACRO_JAVA
    assert "public class P2MinimalContractMacro extends StarMacro" in java
    assert RD.MACRO_CLASS == "P2MinimalContractMacro"
    assert RD.MACRO_FILENAME == "P2MinimalContractMacro.java"
    for token in (
        "import star.base.neo.ClientVersion;",
        "import star.common.Simulation;",
        "import star.common.StarMacro;",
        "import star.coremodule.ApplicationManager;",
        "import star.coremodule.SimulationApplication;",
        "import star.coremodule.SimulationProcessObject;",
        "ClientVersion.getVersion()",
        "ClientVersion.getInstalledProductVersionPlatform()",
        "getActiveSimulation()",
        "ApplicationManager.getSingleton()",
        "createRoot()",
        "spo.getSimulation()",
        "sim.getStarVersion()",
        "sim.getRegionManager().getRegions().size()",
        "sim.saveState(savePath)",
        'new File("minimal_contract_2306.sim")',
        "refusing_to_overwrite_existing_sim",
    ):
        assert token in java, token
    assert not re.search(r"(?i)\b[a-z]:\\", java)
    assert "CDLMD_LICENSE_FILE" not in java
    assert "STARCCM_HOME" not in java
    assert "G:\\" not in java
    assert ".sim" in java
    assert RD.SIM_FILENAME == "minimal_contract_2306.sim"
    assert RD.STDOUT_FILENAME == "contract_stdout.bin"
    assert RD.STDERR_FILENAME == "contract_stderr.bin"
    assert RD.RESULT_FILENAME == "contract_result.json"


def _install_fake_launcher_and_call(
    root: Path, out_dir: Path, fake_launch, **kwargs
):
    env = _patched_detection_env(root)
    with _isolated_install(), \
            mock.patch.object(RD, "_launch_batch", side_effect=fake_launch):
        return RD.run_minimal_headless_contract(
            out_dir, approve=True, approval_ref="unit-test-approval",
            env=env, **kwargs)


def test_approved_flow_contract_ok_redacts_paths_and_never_overwrites():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        root = _make_install(base / "synthetic_starccm_2306")
        out_dir = base / "fresh_private_contract_output"
        calls = []

        def fake_launch(launcher, macro_path, cwd, stdout_path, stderr_path,
                        timeout_s, env_map):
            calls.append({
                "launcher": launcher, "macro": macro_path, "cwd": cwd,
                "timeout_s": timeout_s, "env_map": env_map,
            })
            assert launcher.name.lower() == "starccm+.bat"
            assert macro_path.read_bytes() == RD.MINIMAL_CONTRACT_MACRO_JAVA.encode("utf-8")
            assert cwd == out_dir
            assert timeout_s == 150.0
            assert not (cwd / RD.SIM_FILENAME).exists()
            sim_path = cwd / RD.SIM_FILENAME
            sim_bytes = b"synthetic minimal sim artifact for offline test only\n"
            sim_path.write_bytes(sim_bytes)
            stdout_text = "\n".join([
                "Simcenter STAR-CCM+ 2306 Build 18.04.008 (win64/clang11.1vc14.2-r8)",
                "Checking license file: C:\\private\\license.dat",
                "1 copy of ccmpsuite checked out from C:\\private\\license.dat",
                "CFDAUTOPIPE_P2_BEGIN",
                "CFDAUTOPIPE_P2_CLIENT_VERSION=18.04.008",
                "CFDAUTOPIPE_P2_PRODUCT=Simcenter STAR-CCM+ 2306 Build 18.04.008 (win64/clang11.1vc14.2-r8 Double Precision)",
                "CFDAUTOPIPE_P2_SIM_SOURCE=active_simulation",
                "CFDAUTOPIPE_P2_SIM_PRESENT=true",
                "CFDAUTOPIPE_P2_SIM_NAME=Star 1",
                "CFDAUTOPIPE_P2_SIM_STAR_VERSION={'Sequence': 26, 'BuildArch': 'win64', "
                "'BuildEnv': 'clang11.1vc14.2-r8', 'ReleaseNumber': '18.04.008', "
                "'ReleaseDate': 'Wed Jun 7 18:10:12 UTC 2023', 'PresentationVersion': '2306'}",
                "CFDAUTOPIPE_P2_SIM_REGIONS=0",
                "CFDAUTOPIPE_P2_UNITS_MANAGER_PRESENT=true",
                f"CFDAUTOPIPE_P2_SAVE_TARGET={cwd / RD.SIM_FILENAME}",
                "CFDAUTOPIPE_P2_SAVE_RETURNED=true",
                "CFDAUTOPIPE_P2_SAVE_EXISTS=true",
                "CFDAUTOPIPE_P2_SAVE_BYTES=57",
                "CFDAUTOPIPE_P2_DONE",
                "",
            ])
            stdout_path.write_bytes(stdout_text.encode("gbk"))
            stderr_path.write_bytes(b"")
            return {
                "exit_code": 0, "timed_out": False, "elapsed_s": 1.25,
                "job_assigned": True, "job_info_set": True, "platform": "windows",
            }

        result = _install_fake_launcher_and_call(root, out_dir, fake_launch)
        assert len(calls) == 1
        assert result["schema"] == "starccm.real_p2_contract.v1"
        assert result["status"] == "contract_ok"
        assert result["success"] is True
        assert result["verified_minimal_contract"] is True
        assert result["full_p2_implemented"] is False
        assert result["simulated"] is False
        assert result["approved"] is True
        assert result["executes_solver"] is False
        assert result["writes_files"] is True
        assert result["process_invoked"] is True
        assert result["real_starccm_process_invoked"] is True
        assert result["solver_run"] is False
        assert result["meshing_run"] is False
        assert result["failure_reason"] is None
        assert result["version"]["client_version"] == "18.04.008"
        assert result["version"]["presentation_version"] == "2306"
        assert result["version"]["release_number"] == "18.04.008"
        assert result["version"]["baseline_match"] is True
        assert result["licence"]["checkout_observed"] is True
        assert result["licence"]["feature"] == "ccmpsuite"
        assert result["licence"]["key_reported"] is False
        assert result["licence"]["path_reported"] is False
        assert result["simulation"]["source"] == "active_simulation"
        assert result["simulation"]["present"] is True
        assert result["simulation"]["name"] == "Star 1"
        assert result["simulation"]["regions"] == 0
        assert result["simulation"]["units_manager_present"] is True
        assert result["simulation"]["save_returned"] is True
        assert result["simulation"]["save_exists_marker"] is True
        assert result["process"]["exit_code"] == 0
        assert result["process"]["timed_out"] is False
        assert result["process"]["job_assigned"] is True
        assert result["process"]["platform"] == "windows"
        sim_bytes = b"synthetic minimal sim artifact for offline test only\n"
        assert result["outputs"]["macro_file"] == RD.MACRO_FILENAME
        assert result["outputs"]["macro_bytes"] == len(RD.MINIMAL_CONTRACT_MACRO_JAVA.encode("utf-8"))
        assert result["outputs"]["macro_sha256"] == hashlib.sha256(
            RD.MINIMAL_CONTRACT_MACRO_JAVA.encode("utf-8")).hexdigest()
        assert result["outputs"]["sim_file"] == RD.SIM_FILENAME
        assert result["outputs"]["sim_bytes"] == len(sim_bytes)
        assert result["outputs"]["sim_sha256"] == hashlib.sha256(sim_bytes).hexdigest()
        assert result["outputs"]["stdout_log"] == RD.STDOUT_FILENAME
        assert result["outputs"]["stderr_log"] == RD.STDERR_FILENAME
        assert result["outputs"]["result_json"] == RD.RESULT_FILENAME
        assert "SAVE_TARGET" not in result["marker_keys_observed"]
        result_json = (out_dir / RD.RESULT_FILENAME).read_text(encoding="utf-8")
        assert json.loads(result_json) == result
        serialized = json.dumps(result, ensure_ascii=False) + result_json
        assert str(base) not in serialized
        assert str(out_dir) not in serialized
        assert "C:\\private" not in serialized
        assert "C:\\" not in serialized
        assert "dummy-licence-value-must-not-leak" not in serialized
        # Raw private logs are local artifacts and may contain paths; they exist.
        assert (out_dir / RD.STDOUT_FILENAME).is_file()
        assert (out_dir / RD.STDERR_FILENAME).is_file()
        assert (out_dir / RD.MACRO_FILENAME).read_bytes() == RD.MINIMAL_CONTRACT_MACRO_JAVA.encode("utf-8")
        assert (out_dir / RD.SIM_FILENAME).read_bytes() == sim_bytes

        # Calling again on the same output directory must refuse and not rerun.
        with _isolated_install(), \
                mock.patch.object(RD, "_launch_batch", side_effect=fake_launch):
            again = RD.run_minimal_headless_contract(
                out_dir, approve=True, approval_ref="unit-test-approval",
                env=_patched_detection_env(root))
        assert len(calls) == 1
        assert again["status"] == "output_dir_exists"
        assert again["success"] is False
        assert again["process_invoked"] is False
        assert again["writes_files"] is False
        assert (out_dir / RD.SIM_FILENAME).read_bytes() == sim_bytes


def test_approved_flow_timeout_and_failure_are_sanitized():
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        root = _make_install(base / "synthetic_starccm_2306")

        def fake_timeout(launcher, macro_path, cwd, stdout_path, stderr_path,
                         timeout_s, env_map):
            stdout_text = "\n".join([
                "1 copy of ccmpsuite checked out from C:\\private\\license.dat",
                "CFDAUTOPIPE_P2_BEGIN",
                "CFDAUTOPIPE_P2_CLIENT_VERSION=18.04.008",
                "",
            ])
            stdout_path.write_bytes(stdout_text.encode("gbk"))
            stderr_path.write_bytes(b"")
            return {
                "exit_code": -1, "timed_out": True, "elapsed_s": 150.0,
                "job_assigned": True, "job_info_set": True, "platform": "windows",
            }

        out_timeout = base / "out_timeout"
        timeout_result = _install_fake_launcher_and_call(
            root, out_timeout, fake_timeout, timeout_s=150.0)
        assert timeout_result["status"] == "timeout"
        assert timeout_result["success"] is False
        assert timeout_result["verified_minimal_contract"] is False
        assert timeout_result["failure_reason"] == "timeout"
        assert timeout_result["process"]["timed_out"] is True
        assert timeout_result["process_invoked"] is True
        assert timeout_result["writes_files"] is True
        assert timeout_result["solver_run"] is False
        assert timeout_result["outputs"]["sim_file"] is None
        serialized = json.dumps(timeout_result)
        assert "C:\\private" not in serialized
        assert str(base) not in serialized
        assert (out_timeout / RD.RESULT_FILENAME).is_file()

        def fake_failure(launcher, macro_path, cwd, stdout_path, stderr_path,
                         timeout_s, env_map):
            stdout_text = "\n".join([
                "1 copy of ccmpsuite checked out from C:\\private\\license.dat",
                "CFDAUTOPIPE_P2_BEGIN",
                "CFDAUTOPIPE_P2_ERROR=java.lang.IllegalStateException: bad path C:\\private\\secret",
                "java.lang.IllegalStateException: bad path C:\\private\\secret",
                "\tat P2MinimalContractMacro.execute(P2MinimalContractMacro.java:99)",
                "",
            ])
            stdout_path.write_bytes(stdout_text.encode("gbk"))
            stderr_path.write_bytes(b"")
            return {
                "exit_code": 1, "timed_out": False, "elapsed_s": 2.0,
                "job_assigned": True, "job_info_set": True, "platform": "windows",
            }

        out_fail = base / "out_fail"
        failed_result = _install_fake_launcher_and_call(
            root, out_fail, fake_failure)
        assert failed_result["status"] == "failed"
        assert failed_result["success"] is False
        assert failed_result["failure_reason"] == "exit_code_nonzero"
        assert failed_result["process"]["exit_code"] == 1
        assert failed_result["error_categories"]["macro_error_marker"] == 1
        assert failed_result["error_categories"]["java_exception_lines"] >= 1
        assert failed_result["error_categories"]["stack_trace_lines"] >= 1
        failure_json = json.dumps(failed_result)
        assert "C:\\private" not in failure_json
        assert str(base) not in failure_json
        assert "bad path" not in failure_json
        assert (out_fail / RD.RESULT_FILENAME).is_file()


def test_existing_adapter_defaults_remain_offline_and_not_implemented():
    with _forbid_external_process():
        pending = SA.run_starccm(
            {"name": "demo"}, backend="auto", env={},
            detect_fn=lambda **kwargs: {"status": "detected"})
    assert pending["status"] == "real_backend_not_implemented"
    assert pending["real_solver_invoked"] is False
    assert pending["simulated"] is False
    assert SA.capabilities()["real_execution"] is False


if __name__ == "__main__":
    passed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            passed += 1
            print(f"PASS {name}")
    print(f"all {passed} starccm real P2 contract tests passed")
