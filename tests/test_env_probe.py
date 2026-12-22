"""Tests for the never-raise environment detection hardening (A2).

Run: python tests/test_env_probe.py
"""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import envprobe
from cfdautopipe.service import env as service_env


def test_version_dirs_survives_unreadable_root():
    with mock.patch("cfdautopipe.envprobe.os.path.isdir", return_value=True), \
         mock.patch("cfdautopipe.envprobe.os.listdir",
                    side_effect=PermissionError("denied")):
        assert envprobe._version_dirs("C:/locked") == []


def test_version_dirs_normal():
    with mock.patch("cfdautopipe.envprobe.os.path.isdir", return_value=True), \
         mock.patch("cfdautopipe.envprobe.os.listdir",
                    return_value=["v251", "v242", "readme.txt"]):
        dirs = envprobe._version_dirs("C:/ansys")
    assert [Path(d).name for d in dirs] == ["v251", "v242"]   # newest first


def _install(root, version, fluent=None):
    return envprobe.AnsysInstall(
        root=root, version=version, workbench_exe=None,
        fluent_gui_exe=fluent, fluent_launcher_exe=None, source="scan")


def test_detect_environment_skips_bad_install():
    good = _install("C:/good", "2025R1", fluent="C:/good/fluent.exe")
    bad = _install("C:/bad", "2024R2")

    def fake_kernel(root, _version):
        if root == "C:/bad":
            raise PermissionError("cannot read")
        return {"workbench": "C:/good/runwb2.exe"}

    with mock.patch("cfdautopipe.envprobe.detect_installs",
                    return_value=[good, bad]), \
         mock.patch.object(service_env, "_kernel_apps", side_effect=fake_kernel):
        recs = service_env.detect_environment()

    assert [r["root"] for r in recs] == ["C:/good"]
    assert recs[0]["workbench"] == "C:/good/runwb2.exe"
    assert recs[0]["version"] == "2025R1"


def test_detect_environment_never_raises_on_all_bad():
    bad = _install("C:/bad", "2024R2")
    with mock.patch("cfdautopipe.envprobe.detect_installs", return_value=[bad]), \
         mock.patch.object(service_env, "_kernel_apps",
                           side_effect=RuntimeError("boom")):
        assert service_env.detect_environment() == []


if __name__ == "__main__":
    test_version_dirs_survives_unreadable_root()
    test_version_dirs_normal()
    test_detect_environment_skips_bad_install()
    test_detect_environment_never_raises_on_all_bad()
    print("all env-probe tests passed")
