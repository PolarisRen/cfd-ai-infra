# -*- coding: utf-8 -*-
"""Offline tests for the safe CFDAutoPipe update and release helpers.

No real network access, no real pip install/upgrade, no solver/Fluent, no
writes outside temporary directories. Temp git clones/remotes are local bare
repositories; GitHub API calls in release tests are fully mocked.

Run: python tests/test_update_mechanism.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


UPD = _load_module("update_cfdautopipe_under_test", "scripts/update_cfdautopipe.py")
REL = _load_module("release_update_under_test", "scripts/release_update.py")

PYPROJECT_TEMPLATE = """[project]
name = "cfdautopipe"
version = "{version}"

[project.optional-dependencies]
mcp = ["mcp==2.2.0"]
report = ["python-docx==1.2.0", "matplotlib>=3.7"]
viz = ["pyvista>=0.44"]
"""

VALIDATOR_STUB = 'print("OK: stub offline knowledge validation")\n'


# ---------------------------------------------------------------------------
# Local-only git and project fixture helpers
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=30,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr}{proc.stdout}"
        )
    return proc


def configure_git_identity(path: Path) -> None:
    git(path, "config", "user.name", "CFDAutoPipe Test")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")


def init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    result = git(path, "init", "-q", "-b", "main", check=False)
    if result.returncode != 0:
        git(path, "init", "-q")
        git(path, "symbolic-ref", "HEAD", "refs/heads/main")
    configure_git_identity(path)


def write_project_files(
    root: Path,
    version: str = "1.3.0",
    *,
    release_script: bool = False,
) -> None:
    _write(root / ".gitignore", ".venv/\n__pycache__/\n*.pyc\n")
    _write(root / "pyproject.toml", PYPROJECT_TEMPLATE.format(version=version))
    _write(root / "cfdautopipe" / "__init__.py", f"__version__ = '{version}'\n")
    _write(root / "README.md", "# Test fixture\n")
    _write(
        root / "scripts" / "update_cfdautopipe.py",
        (ROOT / "scripts" / "update_cfdautopipe.py").read_text(encoding="utf-8"),
    )
    _write(root / "scripts" / "validate_problem_library.py", VALIDATOR_STUB)
    if release_script:
        _write(
            root / "scripts" / "release_update.py",
            (ROOT / "scripts" / "release_update.py").read_text(encoding="utf-8"),
        )


def make_fixture_repo(
    root: Path,
    version: str = "1.3.0",
    *,
    release_script: bool = False,
) -> Path:
    init_git_repo(root)
    write_project_files(root, version, release_script=release_script)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", f"fixture {version}")
    return root


def clone_pair(tmp: Path, *, release_script: bool = False):
    seed = make_fixture_repo(tmp / "seed", "1.3.0", release_script=release_script)
    origin = tmp / "origin.git"
    git(tmp, "clone", "-q", "--bare", str(seed), str(origin))
    clone = tmp / "clone"
    git(tmp, "clone", "-q", str(origin), str(clone))
    configure_git_identity(clone)
    publisher = tmp / "publisher"
    git(tmp, "clone", "-q", str(origin), str(publisher))
    configure_git_identity(publisher)
    return seed, origin, clone, publisher


def publish_version(publisher: Path, version: str, tag: str | None = None) -> str:
    _write(publisher / "pyproject.toml", PYPROJECT_TEMPLATE.format(version=version))
    _write(publisher / "cfdautopipe" / "__init__.py", f"__version__ = '{version}'\n")
    git(publisher, "add", "-A")
    git(publisher, "commit", "-q", "-m", f"release {version}")
    git(publisher, "push", "-q", "origin", "main")
    sha = git(publisher, "rev-parse", "HEAD").stdout.strip()
    if tag:
        git(publisher, "tag", "-a", tag, "-m", f"test tag {tag}")
        git(publisher, "push", "-q", "origin", f"refs/tags/{tag}")
    return sha


def head_sha(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def add_dummy_venv_python(repo: Path) -> Path:
    venv_py = UPD.venv_python_path(repo)
    venv_py.parent.mkdir(parents=True, exist_ok=True)
    venv_py.write_text("", encoding="ascii")
    return venv_py


def make_apply_runner(venv_paths, installed_versions=None):
    known = {str(Path(p).resolve()) for p in venv_paths}
    versions = {
        str(Path(p).resolve()): version
        for p, version in (installed_versions or {}).items()
    }

    def runner(argv, cwd=None, *, timeout=None, input_text=None, env=None):
        cmd = [str(part) for part in argv]
        resolved_exe = str(Path(cmd[0]).resolve()) if cmd else ""
        if cmd and resolved_exe in known:
            if len(cmd) >= 2 and cmd[1] == "-c":
                code = cmd[2] if len(cmd) > 2 else ""
                if "version_info" in code:
                    return UPD.CommandResult(cmd, 0, "", "")
                if "importlib.metadata" in code:
                    if "json.loads" in code:
                        mapping = json.loads(cmd[3])
                        return UPD.CommandResult(cmd, 0, json.dumps({k: True for k in mapping}), "")
                    installed = versions.get(resolved_exe)
                    if installed is None:
                        return UPD.CommandResult(cmd, 1, "", "cfdautopipe not installed")
                    return UPD.CommandResult(cmd, 0, installed + "\n", "")
            return UPD.CommandResult(cmd, 1, "", "unexpected venv command in test")
        return UPD.run_command(
            cmd, cwd, timeout=timeout, input_text=input_text, env=env
        )

    return runner


def make_apply_args(**overrides):
    values = dict(
        dry_run=False,
        strategy="ff",
        tag=None,
        repo="example/cfd-ai-infra",
        remote="origin",
        timeout=5.0,
        core_only=False,
        with_ansys=False,
        all_extras=False,
        install_timeout=10.0,
        verify_timeout=10.0,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def forbidden_latest(*args, **kwargs):
    raise AssertionError("latest lookup must not be called in this test")


def fake_reinstall(record, *, fail=False):
    def _reinstall(
        root, venv_python, spec, expected_version, *,
        install_timeout=0.0, verify_timeout=0.0, run=None, out=None,
    ):
        record.append(
            {
                "root": Path(root),
                "venv_python": Path(venv_python),
                "spec": spec,
                "expected_version": expected_version,
                "install_timeout": install_timeout,
                "verify_timeout": verify_timeout,
            }
        )
        if fail:
            raise UPD.UpdateError("simulated pip failure")
        return f"cfdautopipe {expected_version}"

    return _reinstall


def run_update_cli(script: Path, cwd: Path, *args: str):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=40,
    )


# ---------------------------------------------------------------------------
# Unit tests: versions, extras, reporting, redaction
# ---------------------------------------------------------------------------


class VersionTests(unittest.TestCase):
    def test_semver_parse_and_compare(self):
        self.assertIsNone(UPD.parse_version("latest"))
        self.assertIsNone(UPD.parse_version("v1.3"))
        self.assertEqual(str(UPD.parse_version("v1.3.0")), "1.3.0")
        self.assertEqual(UPD.parse_version("v1.3.0"), UPD.parse_version("1.3.0"))
        self.assertEqual(UPD.parse_version("v1.4.0-rc.1+build.5").build, "build.5")

        ordered = [
            "1.4.0-alpha",
            "1.4.0-alpha.1",
            "1.4.0-alpha.beta",
            "1.4.0-beta",
            "1.4.0-beta.2",
            "1.4.0-beta.11",
            "1.4.0-rc.1",
            "1.4.0",
        ]
        for left, right in zip(ordered, ordered[1:]):
            self.assertEqual(UPD.compare_versions(left, right), -1, f"{left} < {right}")
            self.assertEqual(UPD.compare_versions(right, left), 1, f"{right} > {left}")
        self.assertEqual(UPD.compare_versions("v1.3.0", "1.3.0+build.9"), 0)
        self.assertEqual(UPD.compare_versions("1.10.0", "1.9.9"), 1)
        self.assertEqual(UPD.compare_versions("v2.0.0", "v1.99.99"), 1)
        self.assertEqual(UPD.compare_versions("1.3.0-rc.10", "1.3.0-rc.2"), 1)
        with self.assertRaises(ValueError):
            UPD.compare_versions("1.3.0", "nightly")

        self.assertTrue(UPD.is_newer_version("1.3.0", "v1.4.0"))
        self.assertFalse(UPD.is_newer_version("1.4.0", "v1.4.0-rc.1"))
        self.assertFalse(UPD.is_newer_version("1.4.0", "v1.4.0"))
        self.assertIsNone(UPD.is_newer_version("1.3.0", "nightly"))
        self.assertEqual(
            UPD.pick_latest_semver_tag(["v1.3.0", "nightly", "v1.10.0", "v1.4.0-rc.1"]),
            "v1.10.0",
        )
        self.assertIsNone(UPD.pick_latest_semver_tag(["nightly", "latest"]))


class MetadataAndSpecTests(unittest.TestCase):
    def test_version_reading_and_mismatch_warning(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.3.0")
            self.assertEqual(UPD.read_project_version(root), "1.3.0")
            self.assertIsNone(UPD.version_consistency_warning(root))
            _write(root / "cfdautopipe" / "__init__.py", "__version__ = '1.3.1'\n")
            warning = UPD.version_consistency_warning(root)
            self.assertIsNotNone(warning)
            self.assertIn("1.3.0", warning)
            self.assertIn("1.3.1", warning)
            self.assertEqual(UPD.read_project_version(root), "1.3.0")

    def test_install_spec_flags_default_and_detection(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.3.0")
            self.assertEqual(
                UPD.resolve_install_spec(root, None).spec, ".[mcp,report,viz]"
            )
            self.assertEqual(
                UPD.resolve_install_spec(root, None, core_only=True).spec, "."
            )
            self.assertEqual(
                UPD.resolve_install_spec(root, None, with_ansys=True).spec,
                ".[ansys,prime,mcp,report,viz]",
            )
            self.assertEqual(
                UPD.resolve_install_spec(root, None, all_extras=True).spec,
                ".[ansys,prime,mechanical,mcp,report,viz]",
            )
            with self.assertRaises(UPD.ConfigError):
                UPD.resolve_install_spec(root, None, core_only=True, with_ansys=True)
            with self.assertRaises(UPD.ConfigError):
                UPD.resolve_install_spec(root, None, with_ansys=True, all_extras=True)

            venv_py = add_dummy_venv_python(root)
            mapping = UPD.read_optional_dependency_names(root)
            self.assertEqual(set(mapping), {"mcp", "report", "viz"})

            def fake_run(argv, cwd=None, **kwargs):
                return UPD.CommandResult(
                    [str(a) for a in argv],
                    0,
                    json.dumps({"mcp": True, "report": False, "viz": True}),
                    "",
                )

            detected = UPD.detect_installed_extras(root, venv_py, run=fake_run)
            self.assertEqual(detected, ("mcp", "viz"))
            spec = UPD.resolve_install_spec(root, venv_py, run=fake_run)
            self.assertEqual(spec.spec, ".[mcp,viz]")
            self.assertEqual(spec.source, "detected")

    def test_sanitize_redacts_tokens_and_url_credentials(self):
        with mock.patch.dict(
            os.environ,
            {"GITHUB_TOKEN": "ghp_secretA123", "GH_TOKEN": "ghp_secretB456"},
            clear=False,
        ):
            raw = (
                "Authorization: Bearer ghp_secretA123 "
                "https://user:ghp_secretA123@github.com/x/y "
                "other=ghp_secretB456 raw=ghp_anytoken"
            )
            for text in (UPD.sanitize_text(raw), REL.sanitize_text(raw)):
                self.assertNotIn("ghp_secretA123", text)
                self.assertNotIn("ghp_secretB456", text)
                self.assertNotIn("ghp_anytoken", text)
                self.assertIn("***", text)


class CheckModeTests(unittest.TestCase):
    def _info(self, tag: str):
        return UPD.LatestInfo(
            tag=tag,
            version=UPD.parse_version(tag),
            source="github-release",
            url="https://github.com/example/cfd-ai-infra/releases/tag/" + tag,
        )

    def test_check_reports_update_up_to_date_ahead_and_non_semver(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.3.0")
            args = SimpleNamespace(timeout=2.0, remote="origin", repo="example/cfd-ai-infra")

            out, err = io.StringIO(), io.StringIO()
            code = UPD.check_update(
                root, args, release_fetcher=lambda repo, timeout: self._info("v1.4.0"),
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK)
            self.assertIn("Update available: 1.3.0 -> v1.4.0", out.getvalue())
            self.assertIn("No update was applied", out.getvalue())

            for tag, needle in (
                ("v1.3.0", "Up to date"),
                ("v1.2.0", "Local ahead"),
                ("nightly", "cannot compare"),
            ):
                out, err = io.StringIO(), io.StringIO()
                code = UPD.check_update(
                    root, args, release_fetcher=lambda repo, timeout, tag=tag: self._info(tag),
                    out=out, err=err,
                )
                self.assertEqual(code, UPD.EXIT_OK, tag)
                self.assertIn(needle, out.getvalue(), tag)

    def test_check_network_failure_is_explicit_and_never_claims_latest(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.3.0")
            args = SimpleNamespace(timeout=0.01, remote="origin", repo="example/cfd-ai-infra")

            def no_network(argv, cwd=None, **kwargs):
                return UPD.CommandResult([str(a) for a in argv], 1, "", "offline: simulated")

            out, err = io.StringIO(), io.StringIO()
            code = UPD.check_update(
                root, args,
                release_fetcher=lambda repo, timeout: (_ for _ in ()).throw(
                    UPD.NetworkError("simulated timeout")
                ),
                run=no_network, out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_NETWORK)
            self.assertIn("update check failed", err.getvalue())
            self.assertIn("could not be verified", err.getvalue())
            self.assertNotIn("Up to date", out.getvalue())
            self.assertNotIn("Up to date", err.getvalue())

    def test_latest_falls_back_to_ls_remote_tags(self):
        def fake_run(argv, cwd=None, **kwargs):
            return UPD.CommandResult(
                [str(a) for a in argv],
                0,
                "1111111111111111111111111111111111111111\trefs/tags/v1.2.0\n"
                "2222222222222222222222222222222222222222\trefs/tags/nightly\n"
                "3333333333333333333333333333333333333333\trefs/tags/v1.5.0\n"
                "4444444444444444444444444444444444444444\trefs/tags/v1.6.0-rc.1\n",
                "",
            )

        info = UPD.check_latest(
            "example/repo",
            "https://github.com/example/repo.git",
            1.0,
            release_fetcher=lambda repo, timeout: (_ for _ in ()).throw(
                UPD.NetworkError("api blocked")
            ),
            run=fake_run,
        )
        self.assertEqual(info.tag, "v1.5.0")
        self.assertEqual(info.source, "git-ls-remote")

    def test_fallback_ignores_prerelease_only_tags(self):
        def fake_run(argv, cwd=None, **kwargs):
            return UPD.CommandResult(
                [str(a) for a in argv],
                0,
                "1111111111111111111111111111111111111111\trefs/tags/v1.5.0-rc.1\n"
                "2222222222222222222222222222222222222222\trefs/tags/v1.6.0-beta.2\n",
                "",
            )

        with self.assertRaises(UPD.NetworkError) as ctx:
            UPD.check_latest(
                "example/repo",
                "https://github.com/example/repo.git",
                1.0,
                release_fetcher=lambda repo, timeout: (_ for _ in ()).throw(
                    UPD.ReleaseNotFound("no published Release")
                ),
                run=fake_run,
            )
        self.assertIn("no stable SemVer tags", str(ctx.exception))

    def test_explicit_repo_drives_ls_remote_fallback_not_origin_url(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.4.0")
            calls = []

            def fake_run(argv, cwd=None, **kwargs):
                cmd = [str(a) for a in argv]
                calls.append(cmd)
                if "get-url" in cmd:
                    return UPD.CommandResult(
                        cmd, 0, "https://github.com/example/origin.git\n", ""
                    )
                if "ls-remote" in cmd:
                    if cmd[-1] == "https://github.com/example/fork.git":
                        return UPD.CommandResult(
                            cmd, 0, "1111111111111111111111111111111111111111\trefs/tags/v1.4.0\n", ""
                        )
                    return UPD.CommandResult(
                        cmd, 0, "2222222222222222222222222222222222222222\trefs/tags/v9.9.9\n", ""
                    )
                return UPD.CommandResult(cmd, 1, "", "unexpected git call")

            args = SimpleNamespace(timeout=2.0, remote="origin", repo="example/fork")
            out, err = io.StringIO(), io.StringIO()
            code = UPD.check_update(
                root,
                args,
                release_fetcher=lambda repo, timeout: (_ for _ in ()).throw(
                    UPD.NetworkError("api blocked")
                ),
                run=fake_run,
                out=out,
                err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            text = out.getvalue()
            self.assertIn("Latest (git ls-remote tags): v1.4.0", text)
            self.assertIn("[repo: example/fork]", text)
            self.assertNotIn("v9.9.9", text)
            ls_calls = [cmd for cmd in calls if "ls-remote" in cmd]
            self.assertEqual(len(ls_calls), 1)
            self.assertEqual(ls_calls[0][-1], "https://github.com/example/fork.git")
            self.assertFalse([cmd for cmd in calls if "get-url" in cmd])

    def test_explicit_repo_fallback_fails_for_unknown_repo(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            write_project_files(root, "1.4.0")

            def fake_run(argv, cwd=None, **kwargs):
                cmd = [str(a) for a in argv]
                if "ls-remote" in cmd and cmd[-1] == "https://github.com/example/missing.git":
                    return UPD.CommandResult(
                        cmd, 128, "", "fatal: repository not found\n"
                    )
                if "ls-remote" in cmd:
                    return UPD.CommandResult(
                        cmd, 0, "2222222222222222222222222222222222222222\trefs/tags/v9.9.9\n", ""
                    )
                return UPD.CommandResult(cmd, 1, "", "unexpected git call")

            args = SimpleNamespace(timeout=2.0, remote="origin", repo="example/missing")
            out, err = io.StringIO(), io.StringIO()
            code = UPD.check_update(
                root,
                args,
                release_fetcher=lambda repo, timeout: (_ for _ in ()).throw(
                    UPD.ReleaseNotFound("no published Release")
                ),
                run=fake_run,
                out=out,
                err=err,
            )
            self.assertEqual(code, UPD.EXIT_NETWORK, out.getvalue() + err.getvalue())
            self.assertIn("could not determine the latest published version", err.getvalue())
            self.assertNotIn("v9.9.9", out.getvalue() + err.getvalue())


# ---------------------------------------------------------------------------
# CLI behavior on real local-only temp git repositories
# ---------------------------------------------------------------------------


class UpdateCliTests(unittest.TestCase):
    def test_dirty_tree_refused_before_fetch_or_change(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, _ = clone_pair(tmp_path)
            # One tracked modification and one untracked user data file.
            (clone / "README.md").write_text("local edit\n", encoding="utf-8")
            (clone / "user_notes.txt").write_text("keep me\n", encoding="utf-8")
            before_head = head_sha(clone)
            before_tracking = git(clone, "rev-parse", "refs/remotes/origin/main").stdout.strip()
            proc = run_update_cli(
                clone / "scripts" / "update_cfdautopipe.py", clone,
                "--apply", "--repo", "example/cfd-ai-infra", "--timeout", "1",
            )
            self.assertEqual(proc.returncode, UPD.EXIT_REFUSED, proc.stdout + proc.stderr)
            combined = proc.stdout + proc.stderr
            self.assertIn("uncommitted or untracked changes", combined)
            self.assertIn("refusing to update", combined)
            self.assertEqual(head_sha(clone), before_head)
            self.assertEqual(
                git(clone, "rev-parse", "refs/remotes/origin/main").stdout.strip(),
                before_tracking,
            )
            self.assertEqual((clone / "README.md").read_text(encoding="utf-8"), "local edit\n")
            self.assertEqual((clone / "user_notes.txt").read_text(encoding="utf-8"), "keep me\n")

    def test_non_git_install_prints_reclone_and_install_guidance(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "zip-install"
            write_project_files(root, "1.3.0")
            before = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
            proc = run_update_cli(
                root / "scripts" / "update_cfdautopipe.py", root,
                "--apply", "--repo", "example/cfd-ai-infra", "--timeout", "1",
            )
            self.assertEqual(proc.returncode, UPD.EXIT_REFUSED, proc.stdout + proc.stderr)
            combined = proc.stdout + proc.stderr
            self.assertIn("not a git clone", combined)
            self.assertIn("install.cmd", combined)
            self.assertIn("install.sh", combined)
            self.assertIn("Re-clone", combined)
            after = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
            self.assertEqual(before, after)
            self.assertFalse((root / ".git").exists())

    def test_cli_dry_run_plans_and_changes_nothing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, publisher = clone_pair(tmp_path)
            publish_version(publisher, "1.4.0")
            before_head = head_sha(clone)
            before_tags = git(clone, "tag", "--list").stdout
            before_status = git(clone, "status", "--porcelain").stdout
            proc = run_update_cli(
                clone / "scripts" / "update_cfdautopipe.py", clone,
                "--apply", "--dry-run", "--repo", "example/cfd-ai-infra",
            )
            self.assertEqual(proc.returncode, UPD.EXIT_OK, proc.stdout + proc.stderr)
            out = proc.stdout
            self.assertIn("[DRY-RUN]", out)
            self.assertIn("fetch --tags --prune origin", out)
            self.assertIn("merge --ff-only", out)
            self.assertIn("pip install -e", out)
            self.assertIn(".[mcp,report,viz]", out)
            self.assertIn("validate_problem_library.py", out)
            self.assertIn("nothing was changed", out)
            self.assertEqual(head_sha(clone), before_head)
            self.assertEqual(git(clone, "tag", "--list").stdout, before_tags)
            self.assertEqual(git(clone, "status", "--porcelain").stdout, before_status)
            # No fetch was performed by dry-run, so the local remote-tracking ref stayed stale.
            self.assertEqual(
                git(clone, "rev-parse", "refs/remotes/origin/main").stdout.strip(), before_head
            )

            tag_proc = run_update_cli(
                clone / "scripts" / "update_cfdautopipe.py", clone,
                "--apply", "--dry-run", "--strategy", "tag", "--tag", "v9.9.9",
                "--repo", "example/cfd-ai-infra",
            )
            self.assertEqual(tag_proc.returncode, UPD.EXIT_OK, tag_proc.stdout + tag_proc.stderr)
            self.assertIn("checkout --detach", tag_proc.stdout)
            self.assertIn("v9.9.9", tag_proc.stdout)
            self.assertEqual(head_sha(clone), before_head)
            self.assertEqual(git(clone, "tag", "--list").stdout, before_tags)


# ---------------------------------------------------------------------------
# In-process apply tests (real local git; reinstall is injected, never real pip)
# ---------------------------------------------------------------------------


class ApplyFlowTests(unittest.TestCase):
    def test_fast_forward_apply_success_and_rollback_on_failure(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone_ok, publisher = clone_pair(tmp_path)
            clone_fail = tmp_path / "clone_fail"
            git(tmp_path, "clone", "-q", str(origin), str(clone_fail))
            configure_git_identity(clone_fail)
            new_sha = publish_version(publisher, "1.4.0")

            venv_ok = add_dummy_venv_python(clone_ok)
            venv_fail = add_dummy_venv_python(clone_fail)
            runner = make_apply_runner([venv_ok, venv_fail])

            old_ok_sha = head_sha(clone_ok)
            calls_ok = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone_ok, make_apply_args(), run=runner,
                reinstall=fake_reinstall(calls_ok), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(head_sha(clone_ok), new_sha)
            self.assertEqual(UPD.read_project_version(clone_ok), "1.4.0")
            self.assertEqual(len(calls_ok), 1)
            self.assertEqual(calls_ok[0]["root"], clone_ok.resolve())
            self.assertEqual(calls_ok[0]["venv_python"], venv_ok.resolve())
            self.assertEqual(calls_ok[0]["spec"], ".[mcp,report,viz]")
            self.assertEqual(calls_ok[0]["expected_version"], "1.4.0")
            self.assertIn("Update complete", out.getvalue())
            self.assertIn("version 1.3.0 -> 1.4.0", out.getvalue())
            self.assertIn("No solver was started", out.getvalue())

            old_fail_sha = head_sha(clone_fail)
            calls_fail = []
            fail_out, fail_err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone_fail, make_apply_args(), run=runner,
                reinstall=fake_reinstall(calls_fail, fail=True),
                latest_fn=forbidden_latest, out=fail_out, err=fail_err,
            )
            self.assertEqual(code, UPD.EXIT_APPLY_FAILED, fail_out.getvalue() + fail_err.getvalue())
            self.assertEqual(len(calls_fail), 1)
            # The tool does not auto-reset: git moved to the new commit, and manual
            # rollback steps referencing the old commit are printed instead.
            self.assertEqual(head_sha(clone_fail), new_sha)
            self.assertNotEqual(head_sha(clone_fail), old_fail_sha)
            err_text = fail_err.getvalue()
            self.assertIn("simulated pip failure", err_text)
            self.assertIn("Rollback steps (NOT run automatically", err_text)
            self.assertIn(old_fail_sha, err_text)
            self.assertIn("checkout --detach " + old_fail_sha, err_text)
            self.assertIn("reset --keep " + old_fail_sha, err_text)
            self.assertIn("pip install -e", err_text)
            self.assertIn("validate_problem_library.py", err_text)
            # The old commit is still available for manual rollback.
            git(clone_fail, "cat-file", "-e", old_fail_sha + "^{commit}")

    def test_tag_strategy_detaches_without_moving_branch(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, publisher = clone_pair(tmp_path)
            clone_auto = tmp_path / "clone_auto"
            git(tmp_path, "clone", "-q", str(origin), str(clone_auto))
            configure_git_identity(clone_auto)
            new_sha = publish_version(publisher, "1.4.0", tag="v1.4.0")
            old_sha = head_sha(clone)
            venv_py = add_dummy_venv_python(clone)
            runner = make_apply_runner([venv_py])
            calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(strategy="tag", tag="v1.4.0"), run=runner,
                reinstall=fake_reinstall(calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(head_sha(clone), new_sha)
            self.assertNotEqual(git(clone, "symbolic-ref", "-q", "HEAD", check=False).returncode, 0)
            self.assertEqual(git(clone, "rev-parse", "refs/heads/main").stdout.strip(), old_sha)
            self.assertEqual(len(calls), 1)
            self.assertIn("detached", out.getvalue())

            # Auto-selected latest release tag calls the injected latest_fn.
            auto_venv = add_dummy_venv_python(clone_auto)
            auto_runner = make_apply_runner([auto_venv])
            latest_calls = []

            def fake_latest(repo, remote_url, timeout, run=None):
                latest_calls.append((repo, remote_url, timeout))
                return UPD.LatestInfo(
                    tag="v1.4.0", version=UPD.parse_version("v1.4.0"),
                    source="github-release",
                )

            auto_calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone_auto, make_apply_args(strategy="tag"), run=auto_runner,
                reinstall=fake_reinstall(auto_calls), latest_fn=fake_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(head_sha(clone_auto), new_sha)
            self.assertEqual(len(latest_calls), 1)
            self.assertEqual(len(auto_calls), 1)

    def test_diverged_branch_refused_without_reset(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, publisher = clone_pair(tmp_path)
            # Local commit on main that is not on origin.
            (clone / "README.md").write_text("local unpushed commit\n", encoding="utf-8")
            git(clone, "add", "-A")
            git(clone, "commit", "-q", "-m", "local work")
            local_sha = head_sha(clone)
            publish_version(publisher, "1.4.0")
            venv_py = add_dummy_venv_python(clone)
            runner = make_apply_runner([venv_py])
            calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(), run=runner,
                reinstall=fake_reinstall(calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_REFUSED, out.getvalue() + err.getvalue())
            self.assertIn("diverged", err.getvalue())
            self.assertEqual(head_sha(clone), local_sha)
            self.assertEqual(calls, [])

    def test_already_latest_noop_requires_matching_installed_version(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, publisher = clone_pair(tmp_path)
            new_sha = publish_version(publisher, "1.4.0", tag="v1.4.0")
            git(clone, "fetch", "-q", "origin")
            git(clone, "merge", "-q", "--ff-only", "origin/main")
            self.assertEqual(head_sha(clone), new_sha)
            venv_py = add_dummy_venv_python(clone)
            runner = make_apply_runner([venv_py], {venv_py: "1.4.0"})

            ff_calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(), run=runner,
                reinstall=fake_reinstall(ff_calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(ff_calls, [])
            self.assertIn("Already up to date: branch main is at origin/main", out.getvalue())
            self.assertIn("no reinstall was needed", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)

            tag_calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(strategy="tag", tag="v1.4.0"), run=runner,
                reinstall=fake_reinstall(tag_calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(tag_calls, [])
            self.assertIn("Already at tag v1.4.0", out.getvalue())
            self.assertIn("no reinstall was needed", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)

            auto_calls = []
            latest_calls = []

            def fake_latest(repo, remote_url, timeout, run=None):
                latest_calls.append((repo, remote_url, timeout))
                return UPD.LatestInfo(
                    tag="v1.4.0", version=UPD.parse_version("v1.4.0"),
                    source="github-release",
                )

            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(strategy="tag"), run=runner,
                reinstall=fake_reinstall(auto_calls), latest_fn=fake_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(auto_calls, [])
            self.assertEqual(len(latest_calls), 1)
            self.assertIsNone(latest_calls[0][1])
            self.assertIn("Already up to date: local version 1.4.0 matches", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)

    def test_retry_reinstall_when_git_at_target_but_venv_version_stale(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            _, origin, clone, publisher = clone_pair(tmp_path)
            new_sha = publish_version(publisher, "1.4.0", tag="v1.4.0")
            git(clone, "fetch", "-q", "origin")
            git(clone, "merge", "-q", "--ff-only", "origin/main")
            self.assertEqual(head_sha(clone), new_sha)
            venv_py = add_dummy_venv_python(clone)

            # Missing package metadata is treated as an incomplete install and retried.
            missing_runner = make_apply_runner([venv_py], {})
            ff_calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(), run=missing_runner,
                reinstall=fake_reinstall(ff_calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(len(ff_calls), 1)
            self.assertEqual(ff_calls[0]["expected_version"], "1.4.0")
            self.assertIn("retrying reinstall and verification without changing git", out.getvalue())
            self.assertIn("Reinstall and verification complete", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)

            # A stale installed version is also retried for explicit and auto tag strategies.
            stale_runner = make_apply_runner([venv_py], {venv_py: "1.3.0"})
            tag_calls = []
            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(strategy="tag", tag="v1.4.0"), run=stale_runner,
                reinstall=fake_reinstall(tag_calls), latest_fn=forbidden_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(len(tag_calls), 1)
            self.assertEqual(tag_calls[0]["expected_version"], "1.4.0")
            self.assertIn("retrying reinstall and verification without moving git", out.getvalue())
            self.assertIn("Reinstall and verification complete", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)

            auto_calls = []
            latest_calls = []

            def fake_latest(repo, remote_url, timeout, run=None):
                latest_calls.append((repo, remote_url, timeout))
                return UPD.LatestInfo(
                    tag="v1.4.0", version=UPD.parse_version("v1.4.0"),
                    source="github-release",
                )

            out, err = io.StringIO(), io.StringIO()
            code = UPD.apply_update(
                clone, make_apply_args(strategy="tag"), run=stale_runner,
                reinstall=fake_reinstall(auto_calls), latest_fn=fake_latest,
                out=out, err=err,
            )
            self.assertEqual(code, UPD.EXIT_OK, out.getvalue() + err.getvalue())
            self.assertEqual(len(auto_calls), 1)
            self.assertEqual(len(latest_calls), 1)
            self.assertIn("Code is already at version 1.4.0", out.getvalue())
            self.assertIn("Reinstall and verification complete", out.getvalue())
            self.assertEqual(head_sha(clone), new_sha)


# ---------------------------------------------------------------------------
# Release tool tests (gh api fully mocked; local git only)
# ---------------------------------------------------------------------------


class _GhNotFound(Exception):
    pass


class FakeGh:
    """Fake gh executable: answers API reads/writes from in-memory state."""

    def __init__(self, repo_dir: Path, tag: str, *, remote_tree: str | None = None):
        self.repo_dir = repo_dir
        self.tag = tag
        self.remote_tree = remote_tree
        self.calls: list[tuple[str, str, dict | None]] = []
        self.tag_ref: dict | None = None
        self.tag_obj_payload: dict | None = None
        self.release: dict | None = None

    def _head_and_tree(self) -> tuple[str, str]:
        head = git(self.repo_dir, "rev-parse", "HEAD").stdout.strip()
        tree = git(self.repo_dir, "rev-parse", "HEAD^{tree}").stdout.strip()
        return head, tree

    def __call__(self, argv, cwd=None, *, timeout=None, input_text=None, env=None):
        cmd = [str(part) for part in argv]
        if cmd and cmd[1:2] == ["api"]:
            try:
                return self._gh(cmd, input_text)
            except _GhNotFound:
                return REL.CommandResult(cmd, 1, "", "gh: Not Found (HTTP 404)")
        return REL.run_command(
            cmd, cwd, timeout=timeout, input_text=input_text, env=env
        )

    def _result(self, cmd, payload) -> REL.CommandResult:
        return REL.CommandResult(cmd, 0, json.dumps(payload), "")

    def _gh(self, cmd, input_text) -> REL.CommandResult:
        method = cmd[cmd.index("--method") + 1]
        endpoint = next(part for part in cmd if part.startswith("repos/"))
        endpoint = endpoint.split("/", 3)[3]
        payload = json.loads(input_text) if input_text else None
        self.calls.append((method, endpoint, payload))
        head, tree = self._head_and_tree()
        if method == "GET" and endpoint == "git/ref/heads/main":
            return self._result(cmd, {"ref": "refs/heads/main", "object": {"sha": head, "type": "commit"}})
        if method == "GET" and endpoint.startswith("git/commits/"):
            return self._result(cmd, {"sha": head, "tree": {"sha": self.remote_tree or tree}})
        if method == "GET" and endpoint == f"git/ref/tags/{self.tag}":
            if self.tag_ref is None:
                raise _GhNotFound()
            return self._result(cmd, self.tag_ref)
        if method == "GET" and endpoint.startswith("git/tags/"):
            return self._result(cmd, {"object": {"sha": head, "type": "commit"}})
        if method == "GET" and endpoint == f"releases/tags/{self.tag}":
            if self.release is None:
                raise _GhNotFound()
            return self._result(cmd, self.release)
        if method == "POST" and endpoint == "git/tags":
            self.tag_obj_payload = payload
            return self._result(cmd, {"sha": "tag-object-sha-123"})
        if method == "POST" and endpoint == "git/refs":
            assert payload is not None
            self.tag_ref = {
                "ref": payload["ref"],
                "object": {"type": "tag", "sha": payload["sha"]},
            }
            return self._result(cmd, self.tag_ref)
        if method == "POST" and endpoint == "releases":
            self.release = {
                "id": 42,
                "html_url": "https://github.com/example/cfd-ai-infra/releases/tag/" + self.tag,
                "body": payload["body"],
                "name": payload["name"],
            }
            return self._result(cmd, self.release)
        if method == "PATCH" and endpoint == "releases/42":
            assert self.release is not None and payload is not None
            self.release.update({"body": payload["body"], "name": payload["name"]})
            return self._result(cmd, self.release)
        raise AssertionError(f"unexpected fake gh call: {method} {endpoint}")


class ReleaseToolTests(unittest.TestCase):
    def _setup_release_fixture(self, tmp: Path):
        repo = tmp / "release-repo"
        make_fixture_repo(repo, "1.4.0", release_script=True)
        git(repo, "remote", "add", "origin", "https://github.com/example/cfd-ai-infra.git")
        notes = tmp / "RELEASE_NOTES.md"
        notes.write_text("# CFDAutoPipe v1.4.0\n\n- fake notes for offline test\n", encoding="utf-8")
        return repo, notes

    def _parse(self, repo: Path, notes: Path, *extra: str):
        return REL.build_parser().parse_args(
            [
                "--tag", "v1.4.0",
                "--notes-file", str(notes),
                "--repo-root", str(repo),
                "--repo", "example/cfd-ai-infra",
                "--gh", str(repo / "fake-gh"),
                "--python", sys.executable,
                *extra,
            ]
        )

    def test_version_and_tag_validation_never_bumps(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            repo, notes = self._setup_release_fixture(tmp_path)
            version, parsed, prerelease = REL.check_versions_for_tag(repo, "v1.4.0")
            self.assertEqual(version, "1.4.0")
            self.assertEqual((parsed.major, parsed.minor, parsed.patch), (1, 4, 0))
            self.assertFalse(prerelease)
            with self.assertRaises(REL.ValidationError):
                REL.check_versions_for_tag(repo, "v1.5.0")
            with self.assertRaises(REL.ConfigError):
                REL.check_versions_for_tag(repo, "1.4.0")
            with self.assertRaises(REL.ConfigError):
                REL.validate_release_tag("v1.4")
            # Version mismatch fails before any gh/network call; versions stay unchanged.
            before = (repo / "pyproject.toml").read_text(encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = REL.main(
                    [
                        "--tag", "v9.9.9", "--notes-file", str(notes),
                        "--repo-root", str(repo), "--repo", "example/cfd-ai-infra",
                    ]
                )
            self.assertEqual(code, 3)
            self.assertIn("does not match the package version", err.getvalue())
            self.assertEqual((repo / "pyproject.toml").read_text(encoding="utf-8"), before)
            self.assertEqual(git(repo, "tag", "--list").stdout, "")

    def test_release_dry_run_is_read_only_then_apply_creates_tag_and_release(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            repo, notes = self._setup_release_fixture(tmp_path)
            head = head_sha(repo)
            fake = FakeGh(repo, "v1.4.0")

            args = self._parse(repo, notes)
            out, err = io.StringIO(), io.StringIO()
            code = REL.run_release(args, run=fake, out=out, err=err)
            self.assertEqual(code, 0, out.getvalue() + err.getvalue())
            self.assertIn("DRY-RUN", out.getvalue())
            self.assertIn("No tag or GitHub Release was created or updated", out.getvalue())
            self.assertTrue(fake.calls)
            self.assertTrue(all(method == "GET" for method, _, _ in fake.calls), fake.calls)
            self.assertIsNone(fake.tag_ref)
            self.assertIsNone(fake.release)
            self.assertEqual(git(repo, "tag", "--list").stdout, "")

            args_apply = self._parse(repo, notes, "--apply")
            out, err = io.StringIO(), io.StringIO()
            code = REL.run_release(args_apply, run=fake, out=out, err=err)
            self.assertEqual(code, 0, out.getvalue() + err.getvalue())
            self.assertIn("Created annotated tag v1.4.0", out.getvalue())
            self.assertIn("Created GitHub Release v1.4.0", out.getvalue())
            self.assertIn("https://github.com/example/cfd-ai-infra/releases/tag/v1.4.0", out.getvalue())
            self.assertIsNotNone(fake.tag_obj_payload)
            self.assertEqual(fake.tag_obj_payload["tag"], "v1.4.0")
            self.assertEqual(fake.tag_obj_payload["object"], head)
            self.assertEqual(fake.tag_obj_payload["type"], "commit")
            self.assertEqual(fake.tag_obj_payload["tagger"]["name"], "CFDAutoPipe Test")
            self.assertEqual(fake.tag_ref["ref"], "refs/tags/v1.4.0")
            self.assertEqual(fake.tag_ref["object"]["sha"], "tag-object-sha-123")
            self.assertIsNotNone(fake.release)
            self.assertIn("fake notes for offline test", fake.release["body"])
            methods = [(m, e) for m, e, _ in fake.calls]
            self.assertIn(("POST", "git/tags"), methods)
            self.assertIn(("POST", "git/refs"), methods)
            self.assertIn(("POST", "releases"), methods)
            # The tool never creates commits, bumps versions or pushes branches.
            self.assertEqual(head_sha(repo), head)
            self.assertEqual(UPD.read_project_version(repo), "1.4.0")

    def test_release_refuses_dirty_tree_and_remote_tree_mismatch(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            repo, notes = self._setup_release_fixture(tmp_path)

            untracked = repo / "scratch_local.txt"
            untracked.write_text("not committed\n", encoding="utf-8")
            fake = FakeGh(repo, "v1.4.0")
            args = self._parse(repo, notes)
            with self.assertRaises(REL.ValidationError) as ctx:
                REL.run_release(args, run=fake, out=io.StringIO(), err=io.StringIO())
            self.assertIn("not clean", str(ctx.exception))
            self.assertEqual(fake.calls, [])
            untracked.unlink()

            fake_remote = FakeGh(repo, "v1.4.0", remote_tree="f" * 40)
            with self.assertRaises(REL.ValidationError) as ctx:
                REL.run_release(args, run=fake_remote, out=io.StringIO(), err=io.StringIO())
            self.assertIn("does not match remote main tree", str(ctx.exception))
            self.assertTrue(all(method == "GET" for method, _, _ in fake_remote.calls))
            self.assertIsNone(fake_remote.tag_ref)
            self.assertIsNone(fake_remote.release)


if __name__ == "__main__":
    unittest.main(verbosity=2)
