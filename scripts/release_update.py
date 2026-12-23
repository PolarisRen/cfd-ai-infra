#!/usr/bin/env python3
"""Maintainer release helper: annotated tag + GitHub Release via gh CLI.

This tool is intentionally conservative:
  * It never bumps the version, never commits/pushes, never force-pushes a tag
    or a branch, and never overwrites a tag that points somewhere else.
  * It requires a clean git worktree on the release branch, the local package
    version to match --tag, a clean fast-check run, and the local HEAD tree to
    match the remote branch tree (read through the GitHub API).
  * It is dry-run by default. Pass --apply explicitly to create/update the
    annotated tag and the GitHub Release.
  * GitHub operations go through ``gh api`` (HTTPS REST), so it can work when
    git HTTPS push/fetch is blocked but the GitHub API is reachable.
  * Tokens are never printed; gh reads its own credentials.

Usage:
  python scripts/release_update.py --tag v1.5.0 --notes-file RELEASE_NOTES.md
  python scripts/release_update.py --tag v1.5.0 --notes-file RELEASE_NOTES.md --apply

Exit codes: 0 ok, 2 configuration/prerequisite error, 3 validation/fast-check
failure, 4 GitHub API or release-apply failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

DEFAULT_REPO = "PolarisRen/cfd-ai-infra"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$")
_SEMVER_RE = re.compile(
    r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?$"
)
_GH_NOT_FOUND_RE = re.compile(r"(HTTP\s+404|Not Found|HTTP\s+422)", re.IGNORECASE)


class ReleaseError(Exception):
    def __init__(self, message: str, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


class ConfigError(ReleaseError):
    def __init__(self, message: str):
        super().__init__(message, 2)


class ValidationError(ReleaseError):
    def __init__(self, message: str):
        super().__init__(message, 3)


class ApiError(ReleaseError):
    def __init__(self, message: str):
        super().__init__(message, 4)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str


def _decode(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_command(
    argv: Sequence[str],
    cwd: Optional[Path] = None,
    *,
    timeout: Optional[float] = None,
    input_text: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> CommandResult:
    cmd = [str(part) for part in argv]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=dict(env) if env is not None else None,
        )
        return CommandResult(cmd, proc.returncode, proc.stdout or "", proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        return CommandResult(cmd, 124, _decode(exc.stdout), f"command timed out after {timeout} seconds")
    except OSError as exc:
        return CommandResult(cmd, 127, "", str(exc))


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def sanitize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(key, "")
        if value:
            cleaned = cleaned.replace(value, "***")
    cleaned = re.sub(r"github_pat_[A-Za-z0-9_]+", "github_pat_***", cleaned)
    cleaned = re.sub(r"\bgh[pousr]_[A-Za-z0-9_]+", "gh*_***", cleaned)
    cleaned = re.sub(r"(Authorization:\s*(?:token|Bearer)\s+)\S+", r"\1***", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(https?://)[^/\s:@]+:[^/\s@]+@", r"\1***@", cleaned)
    return cleaned


def _emit(message: str, stream=None) -> None:
    print(message, file=stream if stream is not None else sys.stdout)


def git_run(
    root: Path,
    args: Sequence[str],
    *,
    run: Callable[..., CommandResult] = run_command,
    timeout: Optional[float] = 30.0,
) -> CommandResult:
    return run(["git", *args], root, timeout=timeout, env=git_env())


def _format_cmd(argv: Sequence[str]) -> str:
    parts = []
    for part in argv:
        text = str(part)
        if any(ch.isspace() for ch in text) or '"' in text:
            parts.append('"' + text.replace('"', '\\"') + '"')
        else:
            parts.append(text)
    return sanitize_text(" ".join(parts))


# ---------------------------------------------------------------------------
# Version and tag helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()


def parse_version(raw: str) -> Optional[Version]:
    if not isinstance(raw, str):
        return None
    match = _SEMVER_RE.match(raw.strip())
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    prerelease = tuple(pre.split(".")) if pre else ()
    for part in prerelease:
        if part.isdigit() and len(part) > 1 and part.startswith("0"):
            return None
    return Version(int(major), int(minor), int(patch), prerelease)


def compare_versions(left: str | Version, right: str | Version) -> int:
    a = left if isinstance(left, Version) else parse_version(str(left))
    b = right if isinstance(right, Version) else parse_version(str(right))
    if a is None or b is None:
        raise ValueError(f"not a SemVer version: {left!r} vs {right!r}")
    for x, y in zip((a.major, a.minor, a.patch), (b.major, b.minor, b.patch)):
        if x != y:
            return -1 if x < y else 1
    if not a.prerelease and not b.prerelease:
        return 0
    if not a.prerelease:
        return 1
    if not b.prerelease:
        return -1
    for x, y in zip(a.prerelease, b.prerelease):
        if x == y:
            continue
        x_num, y_num = x.isdigit(), y.isdigit()
        if x_num and y_num:
            return -1 if int(x) < int(y) else 1
        if x_num != y_num:
            return -1 if x_num else 1
        return -1 if x < y else 1
    if len(a.prerelease) == len(b.prerelease):
        return 0
    return -1 if len(a.prerelease) < len(b.prerelease) else 1


def validate_release_tag(tag: str) -> Version:
    """Require a v-prefixed SemVer tag; return its parsed version."""
    if not tag or not TAG_RE.match(tag):
        raise ConfigError(
            f"invalid --tag {tag!r}: expected vMAJOR.MINOR.PATCH with an optional "
            "-prerelease suffix (for example v1.5.0 or v1.5.0-rc.1)"
        )
    version = parse_version(tag)
    if version is None:
        raise ConfigError(f"invalid --tag {tag!r}: not valid SemVer")
    return version


def read_project_versions(root: Path) -> tuple[str, str]:
    """Return (pyproject version, cfdautopipe.__version__)."""
    pyproject = root / "pyproject.toml"
    init = root / "cfdautopipe" / "__init__.py"
    declared = ""
    if pyproject.is_file():
        try:
            import tomllib  # Python 3.11+

            with pyproject.open("rb") as handle:
                declared = str(tomllib.load(handle).get("project", {}).get("version", "")).strip()
        except ImportError:
            text = pyproject.read_text(encoding="utf-8", errors="replace")
            match = re.search(
                r'(?ms)^\[project\][^\[]*?^version\s*=\s*["\']([^"\']+)["\']', text
            )
            declared = match.group(1) if match else ""
        except Exception:
            declared = ""
    package = ""
    if init.is_file():
        text = init.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"""^__version__\s*=\s*["']([^"']+)["']""", text, re.M)
        package = match.group(1) if match else ""
    if not declared or not package:
        raise ConfigError(
            "could not read both pyproject.toml [project].version and "
            "cfdautopipe/__init__.py __version__; is --repo-root a CFDAutoPipe checkout?"
        )
    return declared, package


def check_versions_for_tag(root: Path, tag: str) -> tuple[str, Version, bool]:
    """Return (package_version, tag_version, is_prerelease) or raise."""
    declared, package = read_project_versions(root)
    if declared != package:
        raise ValidationError(
            f"version mismatch inside the checkout: pyproject.toml has {declared}, "
            f"cfdautopipe/__init__.py has {package}. Align them manually; this tool "
            "never bumps versions."
        )
    tag_version = validate_release_tag(tag)
    if compare_versions(tag, package) != 0:
        raise ValidationError(
            f"tag {tag} does not match the package version {package}. Bump "
            "pyproject.toml and cfdautopipe/__init__.py manually, commit and push "
            "main first; this tool never bumps versions."
        )
    return package, tag_version, bool(tag_version.prerelease)


# ---------------------------------------------------------------------------
# Git / repository checks
# ---------------------------------------------------------------------------


def parse_github_repo(url: str) -> Optional[str]:
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url.strip())
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}"


def detect_repo(
    root: Path,
    remote: str = "origin",
    *,
    run: Callable[..., CommandResult] = run_command,
) -> Optional[str]:
    result = git_run(root, ["remote", "get-url", remote], run=run)
    if result.returncode != 0:
        return None
    return parse_github_repo(result.stdout.strip())


def git_config_value(
    root: Path,
    key: str,
    *,
    run: Callable[..., CommandResult] = run_command,
) -> Optional[str]:
    result = git_run(root, ["config", "--get", key], run=run)
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


@dataclass
class WorktreeState:
    branch: Optional[str]
    head_sha: str
    tree_sha: str
    status_lines: list[str]


def inspect_worktree(
    root: Path,
    *,
    run: Callable[..., CommandResult] = run_command,
) -> WorktreeState:
    inside = git_run(root, ["rev-parse", "--is-inside-work-tree"], run=run)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise ConfigError(f"{root} is not a git checkout")
    top = git_run(root, ["rev-parse", "--show-toplevel"], run=run)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root.resolve():
        raise ConfigError(f"--repo-root must be the root of the git checkout: {root}")
    status = git_run(root, ["status", "--porcelain", "--untracked-files=normal"], run=run)
    if status.returncode != 0:
        raise ConfigError(f"git status failed: {sanitize_text(status.stderr.strip())}")
    lines = [line for line in status.stdout.splitlines() if line.strip()]
    head = git_run(root, ["rev-parse", "--verify", "HEAD"], run=run)
    if head.returncode != 0 or not head.stdout.strip():
        raise ValidationError("the git repository has no HEAD commit")
    tree = git_run(root, ["rev-parse", "HEAD^{tree}"], run=run)
    if tree.returncode != 0 or not tree.stdout.strip():
        raise ValidationError("could not resolve HEAD^{tree}")
    branch_res = git_run(root, ["symbolic-ref", "--quiet", "--short", "HEAD"], run=run)
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 and branch_res.stdout.strip() else None
    return WorktreeState(branch=branch, head_sha=head.stdout.strip(), tree_sha=tree.stdout.strip(), status_lines=lines)


def require_clean_on_branch(state: WorktreeState, branch: str) -> None:
    if state.status_lines:
        preview = "\n".join("  " + line for line in state.status_lines[:12])
        raise ValidationError(
            "the working tree is not clean; commit or stash everything (including "
            "untracked files) before releasing:\n" + preview
        )
    if state.branch != branch:
        raise ValidationError(
            f"HEAD is not on branch '{branch}' (found "
            f"{state.branch or 'detached HEAD'}). Check out '{branch}' and sync it "
            "with the remote before releasing."
        )


# ---------------------------------------------------------------------------
# Offline fast checks
# ---------------------------------------------------------------------------


def run_fast_checks(
    root: Path,
    python: str,
    *,
    run: Callable[..., CommandResult] = run_command,
    out=None,
    timeout: float = 180.0,
) -> list[str]:
    out = out if out is not None else sys.stdout
    completed: list[str] = []
    compile_targets = [
        rel
        for rel in (
            "scripts/update_cfdautopipe.py",
            "scripts/release_update.py",
            "scripts/validate_problem_library.py",
            "tests/test_update_mechanism.py",
        )
        if (root / rel).is_file()
    ]
    checks: list[tuple[str, list[str]]] = []
    if compile_targets:
        checks.append(
            (
                "py_compile " + ", ".join(compile_targets),
                [python, "-m", "py_compile", *[str(root / rel) for rel in compile_targets]],
            )
        )
    test_file = root / "tests" / "test_update_mechanism.py"
    if test_file.is_file():
        checks.append(("offline update tests", [python, str(test_file)]))
    validator = root / "scripts" / "validate_problem_library.py"
    if validator.is_file():
        checks.append(("offline knowledge-library validation", [python, str(validator), "--ci"]))
    if not checks:
        raise ValidationError("no fast checks are available in this checkout")

    for label, argv in checks:
        _emit(f"[check] running: {label}", out)
        result = run(argv, root, timeout=timeout, env=None)
        if result.returncode != 0:
            output = sanitize_text(((result.stdout or "") + "\n" + (result.stderr or "")).strip())
            if len(output) > 4000:
                output = output[-4000:]
            raise ValidationError(
                f"fast check failed: {label} (exit code {result.returncode})\n{output}"
            )
        _emit(f"[check] PASS: {label}", out)
        completed.append(label)
    return completed


# ---------------------------------------------------------------------------
# GitHub API through gh CLI
# ---------------------------------------------------------------------------


def _gh_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("GH_PROMPT_DISABLED", "1")
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def gh_api(
    repo: str,
    gh_exe: str,
    method: str,
    endpoint: str,
    payload: Optional[dict] = None,
    *,
    allow_not_found: bool = False,
    timeout: float = 60.0,
    run: Callable[..., CommandResult] = run_command,
) -> Optional[dict]:
    """Call ``gh api`` for repos/<repo>/<endpoint>. Never logs credentials."""
    argv = [gh_exe, "api", "--method", method.upper(), f"repos/{repo}/{endpoint}"]
    input_text = None
    if payload is not None:
        argv += ["--input", "-"]
        input_text = json.dumps(payload, ensure_ascii=False)
    result = run(argv, None, timeout=timeout, input_text=input_text, env=_gh_env())
    if result.returncode != 0:
        detail = sanitize_text(((result.stderr or "") + "\n" + (result.stdout or "")).strip())
        if allow_not_found and _GH_NOT_FOUND_RE.search(detail):
            return None
        if len(detail) > 1500:
            detail = detail[-1500:]
        raise ApiError(f"gh api {method.upper()} {endpoint} failed: {detail or 'unknown error'}")
    text = (result.stdout or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        raise ApiError(f"gh api {method.upper()} {endpoint} returned non-JSON output") from None
    return data


def _single_ref(payload, ref: str) -> Optional[dict]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("ref") == ref:
                return item
        return payload[0] if len(payload) == 1 and isinstance(payload[0], dict) else None
    if isinstance(payload, dict):
        return payload
    return None


def inspect_remote_branch(
    repo: str,
    gh_exe: str,
    branch: str,
    *,
    run: Callable[..., CommandResult] = run_command,
    timeout: float = 60.0,
) -> tuple[str, str]:
    ref_payload = gh_api(
        repo, gh_exe, "GET", f"git/ref/heads/{branch}", run=run, timeout=timeout
    )
    ref_obj = _single_ref(ref_payload, f"refs/heads/{branch}")
    if not ref_obj:
        raise ApiError(f"remote branch '{branch}' was not found in {repo}")
    sha = str(ref_obj.get("object", {}).get("sha", "")).strip()
    if not sha:
        raise ApiError(f"remote branch '{branch}' has no commit SHA in the API response")
    commit = gh_api(repo, gh_exe, "GET", f"git/commits/{sha}", run=run, timeout=timeout)
    tree = ""
    if isinstance(commit, dict):
        tree = str(commit.get("tree", {}).get("sha", "")).strip()
    if not tree:
        raise ApiError(f"could not read the tree SHA of remote commit {sha}")
    return sha, tree


def inspect_existing_tag(
    repo: str,
    gh_exe: str,
    tag: str,
    target_sha: str,
    *,
    run: Callable[..., CommandResult] = run_command,
    timeout: float = 60.0,
) -> Optional[str]:
    """Return the existing annotated tag object SHA, or None if absent.

    Refuses to reuse/move a lightweight tag or an annotated tag that points to
    a different commit.
    """
    existing = gh_api(
        repo, gh_exe, "GET", f"git/ref/tags/{tag}",
        allow_not_found=True, run=run, timeout=timeout,
    )
    if existing is None:
        return None
    ref_obj = _single_ref(existing, f"refs/tags/{tag}")
    if not ref_obj:
        return None
    obj = ref_obj.get("object", {}) if isinstance(ref_obj, dict) else {}
    obj_type = obj.get("type")
    obj_sha = str(obj.get("sha", "")).strip()
    if obj_type == "tag":
        tag_obj = gh_api(repo, gh_exe, "GET", f"git/tags/{obj_sha}", run=run, timeout=timeout)
        target = tag_obj.get("object", {}) if isinstance(tag_obj, dict) else {}
        if target.get("type") != "commit" or str(target.get("sha", "")).strip() != target_sha:
            raise ValidationError(
                f"tag {tag} already exists as an annotated tag pointing to "
                f"{target.get('sha', '?')} ({target.get('type', '?')}), not to remote "
                f"{target_sha}. Tags are never force-moved; choose a new version tag."
            )
        return obj_sha
    if obj_type == "commit":
        raise ValidationError(
            f"tag {tag} already exists as a lightweight tag at commit {obj_sha}. "
            "This tool creates annotated tags and never force-updates existing refs. "
            "Delete/replace it manually only if you are certain, or choose a new tag."
        )
    raise ValidationError(f"tag {tag} exists with unsupported object type {obj_type!r}")


def build_release_payload(
    tag: str,
    title: str,
    notes: str,
    target_sha: Optional[str],
    is_prerelease: bool,
    *,
    for_update: bool,
) -> dict:
    payload: dict = {
        "tag_name": tag,
        "name": title,
        "body": notes,
        "draft": False,
        "prerelease": is_prerelease,
        "make_latest": "false" if is_prerelease else "true",
    }
    if not for_update and target_sha:
        payload["target_commitish"] = target_sha
    return payload


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _script_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _read_notes(path: Path) -> str:
    if not path.is_file():
        raise ConfigError(f"--notes-file was not found: {path}")
    try:
        notes = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"--notes-file is not valid UTF-8: {path}") from None
    if not notes.strip():
        raise ConfigError(f"--notes-file is empty: {path}")
    return notes


def run_release(
    args,
    *,
    run: Callable[..., CommandResult] = run_command,
    out=None,
    err=None,
) -> int:
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    apply = bool(getattr(args, "apply", False))
    explicit_dry_run = bool(getattr(args, "dry_run", False))
    if apply and explicit_dry_run:
        raise ConfigError("--apply and --dry-run cannot be combined")
    dry_run = not apply

    root = Path(getattr(args, "repo_root", None) or _script_root()).expanduser().resolve()
    notes_path = Path(getattr(args, "notes_file", "")).expanduser()
    if not notes_path.is_absolute():
        notes_path = (Path.cwd() / notes_path).resolve()
    notes = _read_notes(notes_path)

    branch = str(getattr(args, "branch", "main") or "main")
    remote = str(getattr(args, "remote", "origin") or "origin")
    timeout = float(getattr(args, "timeout", 60.0) or 60.0)
    if timeout <= 0:
        raise ConfigError("--timeout must be greater than zero")

    _declared, package = read_project_versions(root)
    tag = (getattr(args, "tag", None) or f"v{package}").strip()
    package_version, tag_version, is_prerelease = check_versions_for_tag(root, tag)
    title = (getattr(args, "title", None) or f"CFDAutoPipe {tag}").strip()
    if not title:
        raise ConfigError("--title must not be empty")

    state = inspect_worktree(root, run=run)
    require_clean_on_branch(state, branch)

    repo = getattr(args, "repo", None) or detect_repo(root, remote, run=run)
    if not repo:
        raise ConfigError(
            f"could not derive a GitHub owner/repo from git remote '{remote}'; pass --repo OWNER/REPO"
        )
    if not REPO_RE.match(repo):
        raise ConfigError("--repo must look like owner/repository")

    gh_exe = getattr(args, "gh", None) or shutil.which("gh") or shutil.which("gh.exe")
    if not gh_exe:
        raise ConfigError(
            "GitHub CLI 'gh' was not found on PATH. Install it from "
            "https://cli.github.com/ and run 'gh auth login', or pass --gh PATH."
        )
    python_exe = str(getattr(args, "python", None) or sys.executable)

    _emit(f"[release] Repository root : {root}", out)
    _emit(f"[release] GitHub repo     : {repo} (remote '{remote}')", out)
    _emit(f"[release] Tag             : {tag} (package version {package_version})", out)
    _emit(f"[release] Branch          : {branch}", out)
    _emit(f"[release] Notes           : {notes_path} ({len(notes.encode('utf-8'))} bytes, UTF-8)", out)
    _emit(f"[release] Mode            : {'APPLY' if apply else 'DRY-RUN (default; pass --apply to change anything)'}", out)

    # 1) Offline fast checks (no network, no solver).
    run_fast_checks(root, python_exe, run=run, out=out)

    # 2) Worktree vs remote main tree, read-only through gh api.
    remote_sha, remote_tree = inspect_remote_branch(
        repo, gh_exe, branch, run=run, timeout=timeout
    )
    _emit(f"[release] Local  HEAD tree: {state.head_sha} -> {state.tree_sha}", out)
    _emit(f"[release] Remote {branch} tree: {remote_sha} -> {remote_tree}", out)
    if remote_tree != state.tree_sha:
        raise ValidationError(
            f"local HEAD tree {state.tree_sha} does not match remote {branch} tree "
            f"{remote_tree} (remote commit {remote_sha}). Commit and push your changes "
            "to the release branch first; this tool never pushes or forces."
        )
    if state.head_sha != remote_sha:
        _emit(
            f"[release] note: local HEAD {state.head_sha} differs from remote {branch} "
            f"{remote_sha}, but the trees match; the tag will target remote {remote_sha}.",
            out,
        )
    else:
        _emit(f"[release] Trees match; local HEAD equals remote {branch}.", out)

    # 3) Existing tag / release state (read-only).
    existing_tag_sha = inspect_existing_tag(
        repo, gh_exe, tag, remote_sha, run=run, timeout=timeout
    )
    existing_release = gh_api(
        repo, gh_exe, "GET", f"releases/tags/{tag}",
        allow_not_found=True, run=run, timeout=timeout,
    )
    if existing_release is not None and not isinstance(existing_release, dict):
        existing_release = None
    release_id = existing_release.get("id") if existing_release else None
    if existing_release and release_id is None:
        raise ApiError(f"existing release for tag {tag} has no id in the API response")

    planned: list[str] = []
    if existing_tag_sha:
        planned.append(f"reuse existing annotated tag {tag} ({existing_tag_sha}) -> commit {remote_sha}")
    else:
        planned.append(
            f"POST git/tags: create annotated tag {tag} -> commit {remote_sha}, then "
            f"POST git/refs refs/tags/{tag}"
        )
    if existing_release:
        planned.append(
            f"PATCH releases/{release_id}: update title/notes for {tag} "
            f"(prerelease={is_prerelease})"
        )
    else:
        planned.append(
            f"POST releases: create GitHub Release {tag!r} at {remote_sha} "
            f"(prerelease={is_prerelease})"
        )
    for index, line in enumerate(planned, 1):
        _emit(f"[release] plan {index}: {line}", out)

    if dry_run:
        _emit(
            "[DRY-RUN] No tag or GitHub Release was created or updated. "
            "Re-run with --apply to execute this plan.",
            out,
        )
        return 0

    # 4) Apply: annotated tag first (so the Release creation cannot create a
    #    lightweight tag on its own), then the Release.
    if existing_tag_sha:
        _emit(f"[release] Reusing existing annotated tag {tag} ({existing_tag_sha})", out)
        tag_sha = existing_tag_sha
    else:
        tagger_name = getattr(args, "tagger_name", None) or git_config_value(root, "user.name", run=run)
        tagger_email = getattr(args, "tagger_email", None) or git_config_value(root, "user.email", run=run)
        if not tagger_name or not tagger_email:
            raise ConfigError(
                "git user.name and user.email are required to create an annotated tag; "
                "configure them locally or pass --tagger-name/--tagger-email."
            )
        tagger_date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tag_payload = {
            "tag": tag,
            "message": title,
            "object": remote_sha,
            "type": "commit",
            "tagger": {"name": tagger_name, "email": tagger_email, "date": tagger_date},
        }
        _emit(f"[release] POST git/tags (annotated tag {tag} -> {remote_sha})", out)
        tag_obj = gh_api(repo, gh_exe, "POST", "git/tags", tag_payload, run=run, timeout=timeout)
        tag_sha = str(tag_obj.get("sha", "")).strip() if isinstance(tag_obj, dict) else ""
        if not tag_sha:
            raise ApiError("git/tags response did not include a tag object SHA")
        _emit(f"[release] POST git/refs (refs/tags/{tag} -> {tag_sha})", out)
        try:
            gh_api(
                repo, gh_exe, "POST", "git/refs",
                {"ref": f"refs/tags/{tag}", "sha": tag_sha},
                run=run, timeout=timeout,
            )
        except ApiError:
            raise
        _emit(f"[release] Created annotated tag {tag} ({tag_sha})", out)

    if existing_release is not None:
        release_payload = build_release_payload(
            tag, title, notes, remote_sha, is_prerelease, for_update=True
        )
        _emit(f"[release] PATCH releases/{release_id} (update GitHub Release {tag})", out)
        release_result = gh_api(
            repo, gh_exe, "PATCH", f"releases/{release_id}", release_payload,
            run=run, timeout=timeout,
        )
        verb = "Updated"
    else:
        release_payload = build_release_payload(
            tag, title, notes, remote_sha, is_prerelease, for_update=False
        )
        _emit(f"[release] POST releases (create GitHub Release {tag})", out)
        release_result = gh_api(
            repo, gh_exe, "POST", "releases", release_payload, run=run, timeout=timeout
        )
        verb = "Created"
    html_url = release_result.get("html_url", "") if isinstance(release_result, dict) else ""
    _emit(f"[release] {verb} GitHub Release {tag}: {sanitize_text(str(html_url))}", out)
    _emit(f"[release] Done. Annotated tag {tag} -> commit {remote_sha}; no branch was pushed.", out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="release_update.py",
        description=(
            "Create/update an annotated SemVer tag and GitHub Release for a clean, "
            "already-pushed CFDAutoPipe main tree. Dry-run by default; never bumps "
            "versions, never pushes commits, never force-moves tags."
        ),
    )
    parser.add_argument(
        "--tag",
        metavar="TAG",
        help="v-prefixed SemVer tag (default: v<package version>); must match pyproject/__init__ version",
    )
    parser.add_argument("--notes-file", required=True, metavar="FILE", help="UTF-8 release notes (Markdown)")
    parser.add_argument("--title", help="GitHub Release title (default: 'CFDAutoPipe <tag>')")
    parser.add_argument("--repo", metavar="OWNER/REPO", help="GitHub repository (default: derived from git remote)")
    parser.add_argument("--remote", default="origin", help="git remote used only to derive the GitHub repository")
    parser.add_argument("--branch", default="main", help="release branch that must match the local tree (default: main)")
    parser.add_argument("--repo-root", help="repository checkout to release (default: parent of scripts/)")
    parser.add_argument("--gh", help="path to the GitHub CLI executable (default: gh on PATH)")
    parser.add_argument("--python", help="Python interpreter for fast checks (default: current interpreter)")
    parser.add_argument("--tagger-name", help="annotated tagger name (default: git config user.name)")
    parser.add_argument("--tagger-email", help="annotated tagger email (default: git config user.email)")
    parser.add_argument("--timeout", type=float, default=60.0, help="GitHub API timeout in seconds (default: 60)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="explicitly request the default read-only mode (checks + plan only)",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="actually create/update the annotated tag and GitHub Release",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run cannot be combined")
    try:
        return run_release(args)
    except ReleaseError as exc:
        _emit(f"[ERROR] {sanitize_text(str(exc))}", sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        _emit("[ERROR] interrupted", sys.stderr)
        return 130
    except Exception as exc:  # sanitized: never dump potentially sensitive detail
        _emit(f"[ERROR] unexpected release failure: {sanitize_text(str(exc))}", sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
