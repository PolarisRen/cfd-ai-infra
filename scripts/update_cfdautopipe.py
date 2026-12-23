#!/usr/bin/env python3
"""Safe, user-invoked updater for a CFDAutoPipe git clone.

The updater never pushes, never force-overwrites local changes and never
starts ANSYS/Fluent or touches CFD run data / reports.

Modes:
  --check             Read-only: compare the local version with the latest
                      published GitHub Release (falls back to git ls-remote
                      tags). Network failure is reported, never hidden.
  --apply             Update a clean git clone (fetch + fast-forward, or
                      optional tag checkout), reinstall into the existing
                      .venv, then run the CLI version check and the offline
                      knowledge-library validation.
  --apply --dry-run   Print the planned commands without changing anything.

Exit codes: 0 ok, 2 configuration error, 3 check/network error,
4 refused (not a git clone, dirty tree, diverged branch, missing venv),
5 update applied to git but reinstall/verification failed (rollback steps
are printed; nothing is reset automatically).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

DEFAULT_REPO = "PolarisRen/cfd-ai-infra"
DEFAULT_GITHUB_API = "https://api.github.com"
DEFAULT_EXTRAS: tuple[str, ...] = ("mcp", "report", "viz")
WITH_ANSYS_EXTRAS: tuple[str, ...] = ("ansys", "prime", "mcp", "report", "viz")
ALL_EXTRAS: tuple[str, ...] = (
    "ansys", "prime", "mechanical", "mcp", "report", "viz",
)
USER_AGENT = "cfdautopipe-updater"
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_NETWORK = 3
EXIT_REFUSED = 4
EXIT_APPLY_FAILED = 5


class UpdateError(Exception):
    """Base error for update operations."""


class ConfigError(UpdateError):
    """Invalid command-line option or inconsistent project metadata."""


class NetworkError(UpdateError):
    """The latest published version could not be determined."""


class ReleaseNotFound(UpdateError):
    """GitHub reports that the repository has no published Release."""


class RefusedError(UpdateError):
    """The update was refused before modifying anything."""


class NotGitRepository(RefusedError):
    """The installation is not a git clone (zip/copied install)."""


# ---------------------------------------------------------------------------
# Version handling
# ---------------------------------------------------------------------------

_SEMVER_RE = re.compile(
    r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: str = ""

    def __str__(self) -> str:
        text = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            text += "-" + ".".join(self.prerelease)
        if self.build:
            text += "+" + self.build
        return text


def parse_version(raw: str) -> Optional[Version]:
    """Parse a SemVer 2.0 string with an optional leading 'v'.

    Returns None for non-SemVer strings (for example a date tag).
    """
    if not isinstance(raw, str):
        return None
    match = _SEMVER_RE.match(raw.strip())
    if not match:
        return None
    major, minor, patch, pre, build = match.groups()
    prerelease = tuple(pre.split(".")) if pre else ()
    # SemVer 2.0: numeric prerelease identifiers must not have leading zeros.
    for part in prerelease:
        if part.isdigit() and len(part) > 1 and part.startswith("0"):
            return None
    return Version(int(major), int(minor), int(patch), prerelease, build or "")


def compare_versions(left: str | Version, right: str | Version) -> int:
    """Return -1, 0 or 1 following SemVer 2.0 precedence (build ignored)."""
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
            # Numeric identifiers have lower precedence than alphanumeric ones.
            return -1 if x_num else 1
        return -1 if x < y else 1
    if len(a.prerelease) == len(b.prerelease):
        return 0
    return -1 if len(a.prerelease) < len(b.prerelease) else 1


def is_newer_version(local: str, latest: str) -> Optional[bool]:
    """True if latest > local, False otherwise; None if either is not SemVer."""
    if parse_version(local) is None or parse_version(latest) is None:
        return None
    return compare_versions(latest, local) > 0


def pick_latest_semver_tag(tags: Sequence[str]) -> Optional[str]:
    """Pick the highest SemVer tag; returns the original tag string."""
    best_tag: Optional[str] = None
    best_version: Optional[Version] = None
    for tag in tags:
        version = parse_version(tag)
        if version is None:
            continue
        if best_version is None or compare_versions(version, best_version) > 0:
            best_tag, best_version = tag, version
    return best_tag


# ---------------------------------------------------------------------------
# Project metadata and filesystem helpers
# ---------------------------------------------------------------------------


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parent.parent


def _read_pyproject_data(root: Path) -> dict:
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        import tomllib  # Python 3.11+
    except ImportError:  # Python 3.10 fallback
        tomllib = None  # type: ignore[assignment]
    if tomllib is not None:
        try:
            with path.open("rb") as handle:
                return tomllib.load(handle)
        except Exception:
            return {}
    data: dict = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(
        r'(?ms)^\[project\][^\[]*?^version\s*=\s*["\']([^"\']+)["\']', text
    )
    if match:
        data["project"] = {"version": match.group(1)}
    extras: dict[str, list[str]] = {}
    section = re.search(r"(?ms)^\[project\.optional-dependencies\]\s*(.*?)(?=^\[|\Z)", text)
    if section:
        for item in re.finditer(r'(?m)^([A-Za-z0-9_-]+)\s*=\s*\[(.*?)\]', section.group(1), re.S):
            names = re.findall(r'["\']([^"\']+)["\']', item.group(2))
            extras[item.group(1)] = names
    if extras:
        data.setdefault("project", {})["optional-dependencies"] = extras
    return data


def read_package_version(root: Path) -> Optional[str]:
    path = root / "cfdautopipe" / "__init__.py"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"""^__version__\s*=\s*["']([^"']+)["']""", text, re.M)
    return match.group(1) if match else None


def read_project_version(root: Path) -> str:
    data = _read_pyproject_data(root)
    version = str(data.get("project", {}).get("version", "")).strip()
    if not version:
        version = (read_package_version(root) or "").strip()
    if not version:
        raise ConfigError(f"could not read the CFDAutoPipe version from {root}")
    return version


def version_consistency_warning(root: Path) -> Optional[str]:
    data = _read_pyproject_data(root)
    declared = str(data.get("project", {}).get("version", "")).strip()
    package = (read_package_version(root) or "").strip()
    if declared and package and declared != package:
        return (
            f"version mismatch in this checkout: pyproject.toml has {declared}, "
            f"cfdautopipe/__init__.py has {package}; using {declared}"
        )
    return None


def read_optional_dependency_names(root: Path) -> dict[str, list[str]]:
    """Map extra name -> required distribution names declared in pyproject."""
    data = _read_pyproject_data(root)
    extras = data.get("project", {}).get("optional-dependencies", {})
    mapping: dict[str, list[str]] = {}
    if not isinstance(extras, dict):
        return mapping
    for extra, requirements in extras.items():
        names: list[str] = []
        if isinstance(requirements, list):
            for req in requirements:
                if not isinstance(req, str):
                    continue
                match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", req)
                if match:
                    names.append(match.group(1))
        mapping[str(extra)] = names
    return mapping


def _spec_from_extras(extras: Sequence[str]) -> str:
    if not extras:
        return "."
    return ".[" + ",".join(extras) + "]"


def _extras_from_flags(core_only: bool, with_ansys: bool, all_extras: bool) -> Optional[tuple[str, ...]]:
    if core_only and (with_ansys or all_extras):
        raise ConfigError("--core-only cannot be combined with --with-ansys or --all")
    if with_ansys and all_extras:
        raise ConfigError("--with-ansys and --all are mutually exclusive")
    if core_only:
        return ()
    if with_ansys:
        return WITH_ANSYS_EXTRAS
    if all_extras:
        return ALL_EXTRAS
    return None


_DETECT_EXTRAS_CODE = (
    "import importlib.metadata as md, json, sys\n"
    "mapping = json.loads(sys.argv[1])\n"
    "try:\n"
    "    md.version('cfdautopipe')\n"
    "except md.PackageNotFoundError:\n"
    "    print('null')\n"
    "    raise SystemExit(0)\n"
    "out = {}\n"
    "for extra, names in mapping.items():\n"
    "    ok = True\n"
    "    for name in names:\n"
    "        try:\n"
    "            md.version(name)\n"
    "        except md.PackageNotFoundError:\n"
    "            ok = False\n"
    "            break\n"
    "    out[extra] = ok\n"
    "print(json.dumps(out))\n"
)


def detect_installed_extras(
    root: Path,
    venv_python: Path,
    run: Callable[..., "CommandResult"] = None,  # type: ignore[assignment]
) -> Optional[tuple[str, ...]]:
    """Best-effort detection of which extras are installed in the .venv.

    Returns a tuple of extra names (possibly empty for a core-only install),
    or None when detection is impossible. Read-only: does not import the
    project or start any solver.
    """
    runner = run or run_command
    mapping = read_optional_dependency_names(root)
    if not mapping:
        return None
    if not venv_python.is_file():
        return None
    result = runner(
        [str(venv_python), "-c", _DETECT_EXTRAS_CODE, json.dumps(mapping)],
        root,
        timeout=30.0,
        env=None,
    )
    if result.returncode != 0:
        return None
    try:
        payload = json.loads((result.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    if payload is None or not isinstance(payload, dict):
        return None
    return tuple(extra for extra in mapping if payload.get(extra) is True)


def detect_installed_version(
    root: Path,
    venv_python: Path,
    *,
    run: Optional[Callable[..., "CommandResult"]] = None,
) -> Optional[str]:
    """Return the cfdautopipe version installed in the existing .venv.

    Returns None when the version cannot be determined (for example a broken
    venv or a missing package). Read-only: reads package metadata only; it
    does not import the project, call pip or start a solver.
    """
    runner = run or run_command
    if not Path(venv_python).is_file():
        return None
    result = runner(
        [
            str(venv_python),
            "-c",
            "import importlib.metadata as md\nprint(md.version('cfdautopipe'))\n",
        ],
        root,
        timeout=30.0,
        env=None,
    )
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    return lines[-1] if lines else None


@dataclass(frozen=True)
class InstallSpec:
    spec: str
    extras: tuple[str, ...]
    label: str
    source: str  # "flag", "detected" or "default"


def resolve_install_spec(
    root: Path,
    venv_python: Optional[Path],
    *,
    core_only: bool = False,
    with_ansys: bool = False,
    all_extras: bool = False,
    run: Optional[Callable[..., "CommandResult"]] = None,
) -> InstallSpec:
    explicit = _extras_from_flags(core_only, with_ansys, all_extras)
    if explicit is not None:
        labels = {
            (): "core only (.)",
            WITH_ANSYS_EXTRAS: "core + recommended extras + ANSYS",
            ALL_EXTRAS: "all extras",
        }
        return InstallSpec(_spec_from_extras(explicit), explicit, labels.get(explicit, "explicit extras"), "flag")
    if venv_python is not None and Path(venv_python).is_file():
        detected = detect_installed_extras(root, Path(venv_python), run=run or run_command)
        if detected is not None:
            label = "detected installed extras: " + (",".join(detected) if detected else "core only")
            return InstallSpec(_spec_from_extras(detected), detected, label, "detected")
    return InstallSpec(
        _spec_from_extras(DEFAULT_EXTRAS),
        DEFAULT_EXTRAS,
        "default recommended extras (mcp,report,viz)",
        "default",
    )


def venv_python_path(root: Path) -> Path:
    if os.name == "nt":
        return root / ".venv" / "Scripts" / "python.exe"
    return root / ".venv" / "bin" / "python"


# ---------------------------------------------------------------------------
# Subprocess and redaction helpers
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
        return CommandResult(
            cmd,
            124,
            _decode(exc.stdout),
            f"command timed out after {timeout} seconds",
        )
    except OSError as exc:
        return CommandResult(cmd, 127, "", str(exc))


def _secret_values() -> list[str]:
    values = []
    for key in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(key, "")
        if value:
            values.append(value)
    return values


def sanitize_text(text: str) -> str:
    """Remove token values and URL credentials from user-visible text."""
    if not text:
        return ""
    cleaned = text
    for secret in _secret_values():
        if secret:
            cleaned = cleaned.replace(secret, "***")
    cleaned = re.sub(r"github_pat_[A-Za-z0-9_]+", "github_pat_***", cleaned)
    cleaned = re.sub(r"\bgh[pousr]_[A-Za-z0-9_]+", "gh*_***", cleaned)
    cleaned = re.sub(
        r"(Authorization:\s*(?:token|Bearer)\s+)\S+",
        r"\1***",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"(https?://)[^/\s:@]+:[^/\s@]+@", r"\1***@", cleaned)
    return cleaned


def display_remote(remote: str) -> str:
    return sanitize_text(remote)


def git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def git_run(
    root: Path,
    args: Sequence[str],
    *,
    run: Callable[..., CommandResult] = run_command,
    timeout: Optional[float] = None,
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


def _emit(message: str, stream=None) -> None:
    target = stream if stream is not None else sys.stdout
    print(message, file=target)


# ---------------------------------------------------------------------------
# Repository detection
# ---------------------------------------------------------------------------


def detect_github_repo(
    root: Path,
    remote: str = "origin",
    *,
    run: Callable[..., CommandResult] = run_command,
) -> Optional[str]:
    result = git_run(root, ["remote", "get-url", remote], run=run)
    if result.returncode != 0:
        return None
    url = result.stdout.strip()
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}"


def resolve_repo(
    root: Path,
    explicit: Optional[str],
    remote: str = "origin",
    *,
    run: Callable[..., CommandResult] = run_command,
) -> str:
    if explicit:
        repo = explicit.strip()
        if not REPO_RE.match(repo):
            raise ConfigError("--repo must look like owner/repository")
        return repo
    detected = detect_github_repo(root, remote, run=run)
    return detected or DEFAULT_REPO


def get_remote_url(
    root: Path,
    remote: str = "origin",
    *,
    run: Callable[..., CommandResult] = run_command,
) -> Optional[str]:
    result = git_run(root, ["remote", "get-url", remote], run=run)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


# ---------------------------------------------------------------------------
# Network lookup (read-only): GitHub Release, then git ls-remote tags
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LatestInfo:
    tag: str
    version: Optional[Version]
    source: str  # "github-release" or "git-ls-remote"
    url: Optional[str] = None
    published_at: Optional[str] = None


def fetch_github_release(
    repo: str,
    timeout: float,
    *,
    api_base: str = DEFAULT_GITHUB_API,
) -> LatestInfo:
    url = f"{api_base.rstrip('/')}/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ReleaseNotFound(
                f"no published GitHub Release found for {repo} (HTTP 404)"
            ) from None
        if exc.code in (403, 429):
            raise NetworkError(
                f"GitHub API refused the release lookup for {repo} "
                f"(HTTP {exc.code}; possible rate limit)"
            ) from None
        raise NetworkError(
            f"GitHub API returned HTTP {exc.code} for {repo}"
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise NetworkError(
            f"GitHub API request failed for {repo}: {sanitize_text(str(reason))}"
        ) from None
    try:
        payload = json.loads(body)
    except ValueError:
        raise NetworkError(f"GitHub API returned invalid JSON for {repo}") from None
    tag = str(payload.get("tag_name", "")).strip() if isinstance(payload, dict) else ""
    if not tag:
        raise NetworkError(f"GitHub API response for {repo} has no tag_name")
    if payload.get("draft") or payload.get("prerelease"):
        raise NetworkError(f"GitHub API returned an unpublished/prerelease release for {repo}")
    return LatestInfo(
        tag=tag,
        version=parse_version(tag),
        source="github-release",
        url=payload.get("html_url"),
        published_at=payload.get("published_at"),
    )


def fetch_latest_tag_ls_remote(
    remote_url: str,
    timeout: float,
    *,
    run: Callable[..., CommandResult] = run_command,
) -> LatestInfo:
    if not remote_url or remote_url.startswith("-"):
        raise NetworkError("no usable git remote URL for tag lookup")
    result = run(
        ["git", "ls-remote", "--tags", "--refs", remote_url],
        None,
        timeout=timeout,
        env=git_env(),
    )
    if result.returncode != 0:
        detail = sanitize_text((result.stderr or result.stdout or "").strip())
        raise NetworkError(f"git ls-remote failed: {detail or 'unknown error'}")
    tags: list[str] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("refs/tags/"):
            tags.append(parts[1][len("refs/tags/"):])
    # Match GitHub's "latest release" semantics: prerelease tags are ignored
    # unless the user selects one explicitly with --tag.
    stable_tags: list[str] = []
    for tag in tags:
        version = parse_version(tag)
        if version is not None and not version.prerelease:
            stable_tags.append(tag)
    best = pick_latest_semver_tag(stable_tags)
    if best is None:
        raise NetworkError(
            "remote has no stable SemVer tags (vX.Y.Z); prerelease tags are "
            "ignored unless selected explicitly"
        )
    return LatestInfo(
        tag=best,
        version=parse_version(best),
        source="git-ls-remote",
        url=None,
        published_at=None,
    )


def check_latest(
    repo: str,
    remote_url: Optional[str],
    timeout: float,
    *,
    release_fetcher: Callable[..., LatestInfo] = fetch_github_release,
    run: Callable[..., CommandResult] = run_command,
) -> LatestInfo:
    """Return the latest published release/tag or raise NetworkError.

    Tries the GitHub Releases API first, then falls back to
    ``git ls-remote --tags --refs`` (which can succeed when the REST API is
    blocked/rate limited). A failure never reports "up to date".
    """
    api_error: Optional[str] = None
    try:
        return release_fetcher(repo, timeout)
    except ReleaseNotFound as exc:
        api_error = str(exc)
    except NetworkError as exc:
        api_error = str(exc)
    except Exception as exc:  # defensive: never leak a token in error text
        api_error = f"GitHub Release lookup failed: {sanitize_text(str(exc))}"
    fallback_url = remote_url or f"https://github.com/{repo}.git"
    try:
        return fetch_latest_tag_ls_remote(fallback_url, timeout, run=run)
    except NetworkError as exc:
        raise NetworkError(
            f"could not determine the latest published version "
            f"(GitHub Release: {api_error}; tags: {sanitize_text(str(exc))})"
        ) from None


# ---------------------------------------------------------------------------
# Git worktree inspection
# ---------------------------------------------------------------------------


@dataclass
class WorktreeInfo:
    branch: Optional[str]
    head_sha: str
    status_lines: list[str]
    upstream: Optional[str]


def inspect_worktree(
    root: Path,
    *,
    run: Callable[..., CommandResult] = run_command,
) -> WorktreeInfo:
    inside = git_run(root, ["rev-parse", "--is-inside-work-tree"], run=run)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise NotGitRepository(
            "this installation is not a git clone, so it cannot be updated in place "
            "(zip/copied installs are never overwritten by this tool). Re-clone the "
            "repository and run install.cmd (Windows) or install.sh (Linux/macOS), "
            "or download a fresh release archive after backing up your data."
        )
    toplevel = git_run(root, ["rev-parse", "--show-toplevel"], run=run)
    if toplevel.returncode != 0:
        raise NotGitRepository("could not determine the git worktree root")
    if Path(toplevel.stdout.strip()).resolve() != root.resolve():
        raise RefusedError(
            "the updater script is not at the root of its git clone; "
            "run it from the repository checkout"
        )
    status = git_run(root, ["status", "--porcelain", "--untracked-files=normal"], run=run)
    if status.returncode != 0:
        raise RefusedError(f"git status failed: {sanitize_text(status.stderr.strip())}")
    status_lines = [line for line in status.stdout.splitlines() if line.strip()]
    head = git_run(root, ["rev-parse", "--verify", "HEAD"], run=run)
    head_sha = head.stdout.strip() if head.returncode == 0 else ""
    branch_res = git_run(root, ["symbolic-ref", "--quiet", "--short", "HEAD"], run=run)
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 and branch_res.stdout.strip() else None
    upstream_res = git_run(
        root,
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
        run=run,
    )
    upstream = upstream_res.stdout.strip() if upstream_res.returncode == 0 and upstream_res.stdout.strip() else None
    return WorktreeInfo(branch=branch, head_sha=head_sha, status_lines=status_lines, upstream=upstream)


def refuse_dirty(info: WorktreeInfo) -> None:
    if not info.head_sha:
        raise RefusedError(
            "this git repository has no commits yet; refusing to update it"
        )
    if info.status_lines:
        preview = "\n".join("  " + line for line in info.status_lines[:12])
        more = ""
        if len(info.status_lines) > 12:
            more = f"\n  ... and {len(info.status_lines) - 12} more"
        raise RefusedError(
            "the working tree has uncommitted or untracked changes; refusing to "
            "update (nothing was modified). Commit, stash, or move your local "
            "files first. Run 'git status' to inspect:\n" + preview + more
        )


# ---------------------------------------------------------------------------
# Check mode
# ---------------------------------------------------------------------------


def _project_root(args) -> Path:
    root = getattr(args, "root", None)
    if root:
        return Path(root).expanduser().resolve()
    return repo_root_from_script()


def check_update(
    root: Path,
    args,
    *,
    release_fetcher: Callable[..., LatestInfo] = fetch_github_release,
    run: Callable[..., CommandResult] = run_command,
    out=None,
    err=None,
) -> int:
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    try:
        timeout = float(getattr(args, "timeout", 20.0) or 20.0)
        if timeout <= 0:
            raise ConfigError("--timeout must be greater than zero")
        remote = str(getattr(args, "remote", "origin") or "origin")
        current = read_project_version(root)
        warning = version_consistency_warning(root)
        if warning:
            _emit(f"[warn] {warning}", err)
        explicit_repo = getattr(args, "repo", None)
        repo = resolve_repo(root, explicit_repo, remote, run=run)
        # An explicit --repo must drive both the API lookup and the ls-remote
        # fallback; only an auto-detected repo may reuse the git remote URL.
        remote_url = None if explicit_repo else get_remote_url(root, remote, run=run)
        latest = check_latest(
            repo, remote_url, timeout, release_fetcher=release_fetcher, run=run
        )
    except ConfigError as exc:
        _emit(f"[ERROR] {exc}", err)
        return EXIT_CONFIG
    except NetworkError as exc:
        local = ""
        try:
            local = read_project_version(root)
        except UpdateError:
            pass
        _emit(f"[ERROR] update check failed: {sanitize_text(str(exc))}", err)
        if local:
            _emit(
                f"Local version: {local} (no update was applied; the latest "
                "published version could not be verified)",
                err,
            )
        return EXIT_NETWORK
    except UpdateError as exc:
        _emit(f"[ERROR] {sanitize_text(str(exc))}", err)
        return EXIT_REFUSED

    _emit(f"Current version : {current}", out)
    source_label = "GitHub Release" if latest.source == "github-release" else "git ls-remote tags"
    _emit(f"Latest ({source_label}): {latest.tag}  [repo: {repo}]", out)
    if latest.url:
        _emit(f"Release URL     : {sanitize_text(str(latest.url))}", out)
    _emit(f"Checked at      : {_utc_now()}", out)
    newer = is_newer_version(current, latest.tag)
    if newer is None:
        _emit(
            f"Comparison      : cannot compare (local '{current}' or latest "
            f"'{latest.tag}' is not SemVer); inspect the release notes manually.",
            out,
        )
        _emit("No update was applied.", out)
        return EXIT_OK
    if newer:
        _emit(f"Update available: {current} -> {latest.tag}", out)
        _emit("No update was applied. Use --apply to update this git clone.", out)
    elif compare_versions(current, latest.tag) == 0:
        _emit(
            f"Up to date      : local {current} matches the latest published version {latest.tag}.",
            out,
        )
    else:
        _emit(
            f"Local ahead     : local {current} is newer than the latest published "
            f"version {latest.tag} (development checkout or unpublished changes?).",
            out,
        )
    return EXIT_OK


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Reinstall and verification
# ---------------------------------------------------------------------------


def reinstall_and_verify(
    root: Path,
    venv_python: Path,
    spec: str,
    expected_version: str,
    *,
    install_timeout: float = 1800.0,
    verify_timeout: float = 300.0,
    run: Callable[..., CommandResult] = run_command,
    out=None,
) -> str:
    """Reinstall editable into the existing .venv, then verify offline."""
    out = out if out is not None else sys.stdout

    def fail(message: str) -> None:
        raise UpdateError(message)

    py = str(venv_python)
    pip_argv = [py, "-m", "pip", "install", "-e", spec]
    _emit(f"[update] Reinstalling into existing .venv: {_format_cmd(pip_argv)}", out)
    result = run(pip_argv, root, timeout=install_timeout, env=None)
    if result.stdout.strip():
        _emit(sanitize_text(result.stdout.rstrip()), out)
    if result.returncode != 0:
        if result.stderr.strip():
            _emit(sanitize_text(result.stderr.rstrip()), out)
        fail(f"pip install -e {spec} failed (exit code {result.returncode})")

    version_argv = [py, "-m", "cfdautopipe", "--version"]
    _emit(f"[update] Checking CLI version: {_format_cmd(version_argv)}", out)
    result = run(version_argv, root, timeout=60.0, env=None)
    if result.returncode != 0:
        if result.stderr.strip():
            _emit(sanitize_text(result.stderr.rstrip()), out)
        fail(f"'cfdautopipe --version' failed (exit code {result.returncode})")
    version_text = (result.stdout or "").strip()
    _emit(f"[update] {version_text}", out)
    if expected_version and expected_version not in version_text:
        fail(
            f"installed CLI version does not report expected version "
            f"{expected_version}: {version_text!r}"
        )

    validator = root / "scripts" / "validate_problem_library.py"
    if not validator.is_file():
        fail("offline knowledge-library validator scripts/validate_problem_library.py is missing")
    validate_argv = [py, str(validator), "--ci"]
    _emit(f"[update] Running offline knowledge check: {_format_cmd(validate_argv)}", out)
    result = run(validate_argv, root, timeout=verify_timeout, env=None)
    if result.stdout.strip():
        _emit(sanitize_text(result.stdout.rstrip()), out)
    if result.returncode != 0:
        if result.stderr.strip():
            _emit(sanitize_text(result.stderr.rstrip()), out)
        fail(
            "offline knowledge-library validation failed "
            f"(exit code {result.returncode})"
        )
    return version_text


# ---------------------------------------------------------------------------
# Rollback guidance (printed only; never executed automatically)
# ---------------------------------------------------------------------------


def format_rollback_steps(
    root: Path,
    old_sha: str,
    old_branch: Optional[str],
    spec: str,
    venv_python: Path,
) -> str:
    root_text = str(root)
    py = str(venv_python)
    lines = [
        "Rollback steps (NOT run automatically; review before copy/pasting):",
        "  1. Your untracked data, projects, cases and existing reports were not",
        "     touched by this updater. Keep any new work you want to preserve.",
        "  2. Restore the previous code state:",
        f'     git -C "{root_text}" checkout --detach {old_sha}',
    ]
    if old_branch:
        lines.extend([
            f'     git -C "{root_text}" switch {old_branch}',
            f'     git -C "{root_text}" reset --keep {old_sha}',
            "     (reset --keep refuses to overwrite local modifications; do NOT use",
            "      git reset --hard unless you know exactly what it would discard.)",
        ])
    else:
        lines.append(
            "     (previous state was a detached HEAD; the checkout above restores it)"
        )
    quoted_py = f'"{py}"'
    lines.extend([
        "  3. Reinstall and verify the previous version:",
        f"     {quoted_py} -m pip install -e {json.dumps(spec)}",
        f"     {quoted_py} -m cfdautopipe --version",
        f'     {quoted_py} "{root_text}/scripts/validate_problem_library.py" --ci',
        "  4. Do not force-reset shared branches or delete user data to 'fix' an update.",
    ])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Apply mode
# ---------------------------------------------------------------------------


def _resolve_target_version(root: Path) -> str:
    return read_project_version(root)


def _print_reinstall_plan(
    root: Path,
    venv_python: Path,
    spec_info: InstallSpec,
    out,
) -> None:
    py = str(venv_python)
    _emit(f"[plan] extras: {spec_info.label} -> {spec_info.spec}", out)
    _emit(f'[plan] "{py}" -m pip install -e "{spec_info.spec}"', out)
    _emit(f'[plan] "{py}" -m cfdautopipe --version', out)
    _emit(
        f'[plan] "{py}" "{root / "scripts" / "validate_problem_library.py"}" --ci',
        out,
    )


def _dry_run_plan(
    root: Path,
    args,
    info: WorktreeInfo,
    *,
    spec_info: InstallSpec,
    venv_python: Path,
    remote: str,
    out,
) -> int:
    strategy = getattr(args, "strategy", "ff")
    explicit_tag = getattr(args, "tag", None)
    fetch_timeout = max(60.0, float(getattr(args, "timeout", 20.0) or 20.0) * 3.0)
    _emit("[DRY-RUN] No git refs, files, packages or user data will be modified.", out)
    _emit(
        f"[plan] {_format_cmd(['git', '-C', str(root), 'fetch', '--tags', '--prune', remote])}"
        f" (timeout {int(fetch_timeout)}s)",
        out,
    )
    if strategy == "ff":
        if info.branch is None:
            raise RefusedError(
                "HEAD is detached; fast-forward strategy needs a checked-out branch. "
                "Use --strategy tag (or --tag TAG --strategy tag) to check out a release tag."
            )
        if explicit_tag:
            _validate_tag(explicit_tag)
            _emit(
                f"[plan] git -C \"{root}\" merge --ff-only <resolved commit of tag {explicit_tag}> "
                f"(fast-forwards branch {info.branch})",
                out,
            )
        else:
            upstream = info.upstream
            if not upstream:
                raise RefusedError(
                    f"branch {info.branch} has no upstream; configure one with "
                    "'git branch --set-upstream-to=origin/main' or use --strategy tag."
                )
            target_sha = _rev_parse(root, upstream)
            if target_sha:
                _emit(
                    f"[plan] git -C \"{root}\" merge --ff-only <commit of {upstream}> "
                    f"(fast-forwards branch {info.branch} from {info.head_sha[:12]})",
                    out,
                )
                if target_sha == info.head_sha:
                    _emit(
                        "[plan] note: branch currently matches the local remote-tracking ref; "
                        "the fetch above may still bring new commits.",
                        out,
                    )
                else:
                    ancestor = _is_ancestor(root, info.head_sha, target_sha)
                    if ancestor is False:
                        behind = _is_ancestor(root, target_sha, info.head_sha)
                        if behind:
                            _emit(
                                "[plan] note: local branch is ahead of the local "
                                "remote-tracking ref; the fetch above may bring new "
                                "upstream commits.",
                                out,
                            )
                        else:
                            _emit(
                                "[warn] local branch and local remote-tracking ref are "
                                "diverged; a real apply would refuse (no reset will be "
                                "attempted).",
                                sys.stderr,
                            )
            else:
                _emit(
                    f"[plan] git -C \"{root}\" merge --ff-only {upstream} "
                    f"(fast-forwards branch {info.branch})",
                    out,
                )
    else:
        if explicit_tag:
            _validate_tag(explicit_tag)
            target_label = explicit_tag
        else:
            local_latest = pick_latest_semver_tag(_local_tags(root))
            target_label = (
                f"<latest published release tag; newest local tag: {local_latest}>"
                if local_latest
                else "<latest published release tag>"
            )
        _emit(
            f"[plan] git -C \"{root}\" checkout --detach <resolved commit of {target_label}> "
            "(detached HEAD; no branch is moved or reset)",
            out,
        )
    _print_reinstall_plan(root, venv_python, spec_info, out)
    _emit(
        "[DRY-RUN] Complete. The real apply resolves the target after fetching; "
        "nothing was changed.",
        out,
    )
    return EXIT_OK


def _validate_tag(tag: str) -> None:
    if not tag or not TAG_RE.match(tag):
        raise ConfigError(f"invalid tag name: {tag!r}")
    if parse_version(tag) is None:
        raise ConfigError(
            f"tag {tag!r} is not SemVer (expected vMAJOR.MINOR.PATCH[-prerelease])"
        )


def _rev_parse(root: Path, rev: str, run: Callable[..., CommandResult] = run_command) -> Optional[str]:
    result = git_run(root, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], run=run)
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _is_ancestor(
    root: Path, ancestor: str, descendant: str, run: Callable[..., CommandResult] = run_command
) -> Optional[bool]:
    result = git_run(root, ["merge-base", "--is-ancestor", ancestor, descendant], run=run)
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


def _local_tags(root: Path, run: Callable[..., CommandResult] = run_command) -> list[str]:
    result = git_run(root, ["tag", "--list"], run=run)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def apply_update(
    root: Path,
    args,
    *,
    run: Callable[..., CommandResult] = run_command,
    reinstall: Optional[Callable[..., str]] = None,
    latest_fn: Optional[Callable[..., LatestInfo]] = None,
    out=None,
    err=None,
) -> int:
    """Apply a safe update to ``root``.

    ``run``, ``reinstall`` and ``latest_fn`` are injection points for offline
    tests; production callers use the defaults.
    """
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    reinstall_fn = reinstall or reinstall_and_verify
    latest_check = latest_fn or check_latest

    strategy = getattr(args, "strategy", "ff")
    if strategy not in ("ff", "tag"):
        _emit(f"[ERROR] unknown strategy: {strategy}", err)
        return EXIT_CONFIG
    dry_run = bool(getattr(args, "dry_run", False))
    explicit_tag = getattr(args, "tag", None)
    if explicit_tag is not None:
        explicit_tag = str(explicit_tag).strip()
    remote = str(getattr(args, "remote", "origin") or "origin")
    if not remote or remote.startswith("-"):
        _emit(f"[ERROR] invalid git remote: {remote!r}", err)
        return EXIT_CONFIG
    try:
        timeout = float(getattr(args, "timeout", 20.0) or 20.0)
        if timeout <= 0:
            raise ConfigError("--timeout must be greater than zero")
        _extras_from_flags(
            bool(getattr(args, "core_only", False)),
            bool(getattr(args, "with_ansys", False)),
            bool(getattr(args, "all_extras", False)),
        )
        if explicit_tag is not None:
            _validate_tag(explicit_tag)
    except ConfigError as exc:
        _emit(f"[ERROR] {exc}", err)
        return EXIT_CONFIG

    try:
        # --- preflight (no modifications yet) ------------------------------
        info = inspect_worktree(root, run=run)
        refuse_dirty(info)
        venv_python = venv_python_path(root)
        venv_exists = venv_python.is_file()
        spec_info = resolve_install_spec(
            root,
            venv_python if venv_exists else None,
            core_only=bool(getattr(args, "core_only", False)),
            with_ansys=bool(getattr(args, "with_ansys", False)),
            all_extras=bool(getattr(args, "all_extras", False)),
            run=run,
        )
        if dry_run:
            return _dry_run_plan(
                root, args, info,
                spec_info=spec_info,
                venv_python=venv_python,
                remote=remote,
                out=out,
            )
        if not venv_exists:
            raise RefusedError(
                f"existing virtual environment Python not found at {venv_python}. "
                "Run install.cmd (Windows) or install.sh (Linux/macOS) first; "
                "this updater never creates or deletes .venv."
            )
        probe = run(
            [str(venv_python), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"],
            root,
            timeout=30.0,
            env=None,
        )
        if probe.returncode != 0:
            raise RefusedError(
                f"existing virtual environment at {venv_python} is not a usable Python 3.10+; "
                "nothing was changed."
            )

        current_version = _resolve_target_version(root)
        explicit_repo = getattr(args, "repo", None)
        repo = resolve_repo(root, explicit_repo, remote, run=run)

        def installed_version_matches(expected: str) -> bool:
            return detect_installed_version(root, venv_python, run=run) == expected

        # For tag strategy without an explicit tag, decide "newer?" BEFORE
        # fetching or checking out anything.
        target_tag: Optional[str] = explicit_tag
        latest: Optional[LatestInfo] = None
        if strategy == "tag" and not target_tag:
            remote_url = None if explicit_repo else get_remote_url(root, remote, run=run)
            latest = latest_check(repo, remote_url, timeout, run=run)
            if latest.version is None:
                raise ConfigError(
                    f"latest published tag {latest.tag!r} is not SemVer; cannot "
                    "auto-select it. Pass --tag explicitly if you trust it."
                )
            target_tag = latest.tag
            cmp_latest = compare_versions(current_version, latest.tag)
            if cmp_latest > 0:
                _emit(
                    f"Local version {current_version} is ahead of the latest "
                    f"published version {latest.tag}; no update applied.",
                    out,
                )
                return EXIT_OK
            if cmp_latest == 0:
                if installed_version_matches(current_version):
                    _emit(
                        f"Already up to date: local version {current_version} matches "
                        f"the latest published version {latest.tag}.",
                        out,
                    )
                    return EXIT_OK
                _emit(
                    f"[update] Code is already at version {current_version} (latest "
                    f"{latest.tag}), but the existing .venv does not report the expected "
                    "installed version; retrying reinstall and verification without "
                    "changing git.",
                    out,
                )
        if strategy == "ff" and info.branch is None:
            raise RefusedError(
                "HEAD is detached; fast-forward strategy needs a checked-out branch. "
                "Use --strategy tag to check out a release tag."
            )
        if strategy == "ff" and not explicit_tag and not info.upstream:
            raise RefusedError(
                f"branch {info.branch} has no upstream; configure one with "
                "'git branch --set-upstream-to=origin/main' or use --strategy tag."
            )

        # --- fetch (safe: updates remote-tracking refs/tags only) ----------
        fetch_timeout = max(60.0, timeout * 3.0)
        fetch_argv = ["git", "fetch", "--tags", "--prune", remote]
        _emit(f"[update] Fetching: {_format_cmd(fetch_argv)}", out)
        fetched = git_run(root, fetch_argv[1:], run=run, timeout=fetch_timeout)
        if fetched.returncode != 0:
            detail = sanitize_text((fetched.stderr or fetched.stdout or "").strip())
            _emit(
                f"[ERROR] git fetch failed (exit code {fetched.returncode}); HEAD was "
                f"not changed.\n{sanitize_text(detail)}",
                err,
            )
            return EXIT_NETWORK

        # --- resolve target and verify fast-forward safety ------------------
        old_sha = info.head_sha
        old_branch = info.branch
        target_sha = ""
        target_label = ""
        reinstall_only = False
        if strategy == "ff":
            if explicit_tag:
                target_ref = f"refs/tags/{explicit_tag}"
                target_label = f"tag {explicit_tag}"
            else:
                refreshed = inspect_worktree(root, run=run)
                refuse_dirty(refreshed)
                if refreshed.branch is None:
                    raise RefusedError("HEAD is detached; use --strategy tag.")
                upstream = refreshed.upstream
                if not upstream:
                    raise RefusedError("current branch has no upstream after fetch")
                target_ref = upstream
                target_label = upstream
            resolved = git_run(root, ["rev-parse", "--verify", "--quiet", f"{target_ref}^{{commit}}"], run=run)
            target_sha = resolved.stdout.strip() if resolved.returncode == 0 else ""
            if not target_sha:
                raise RefusedError(
                    f"target {target_label} was not found after git fetch; "
                    "HEAD was not changed. Check the tag/upstream and try again."
                )
            if old_sha == target_sha:
                expected_version = _resolve_target_version(root)
                if installed_version_matches(expected_version):
                    _emit(
                        f"Already up to date: branch {old_branch} is at {target_label} "
                        f"({old_sha[:12]}); nothing was changed and no reinstall was needed.",
                        out,
                    )
                    return EXIT_OK
                _emit(
                    f"[update] Code is already at {target_label} ({old_sha[:12]}), but the "
                    f"existing .venv does not report the expected installed version "
                    f"{expected_version}; retrying reinstall and verification without "
                    "changing git.",
                    out,
                )
                reinstall_only = True
            else:
                ahead = _is_ancestor(root, old_sha, target_sha, run=run)
                if ahead is None:
                    raise RefusedError("could not determine whether the update is a fast-forward")
                if not ahead:
                    behind = _is_ancestor(root, target_sha, old_sha, run=run)
                    if behind:
                        _emit(
                            f"Local branch {old_branch} is already ahead of {target_label}; "
                            "no update applied. Nothing was changed.",
                            out,
                        )
                        return EXIT_OK
                    raise RefusedError(
                        f"branch {old_branch} has diverged from {target_label}; refusing to "
                        "update without a fast-forward (no reset or force will be used). "
                        "Reconcile the branch manually (or use --strategy tag to check out "
                        "a release tag without moving the branch). HEAD was not changed."
                    )
                _check_clean_again(root, run)
                _emit(
                    f"[update] Fast-forwarding branch {old_branch} to {target_label} "
                    f"({old_sha[:12]} -> {target_sha[:12]})",
                    out,
                )
                moved = git_run(root, ["merge", "--ff-only", target_sha], run=run, timeout=120.0)
                if moved.returncode != 0:
                    detail = sanitize_text((moved.stderr or moved.stdout or "").strip())
                    _emit(
                        f"[ERROR] git merge --ff-only failed (exit code {moved.returncode}). "
                        "No rollback command was run automatically.\n"
                        f"{sanitize_text(detail)}\n"
                        + format_rollback_steps(root, old_sha, old_branch, spec_info.spec, venv_python),
                        err,
                    )
                    return EXIT_APPLY_FAILED
        else:
            assert target_tag is not None
            resolved = git_run(root, ["rev-parse", "--verify", "--quiet", f"refs/tags/{target_tag}^{{commit}}"], run=run)
            target_sha = resolved.stdout.strip() if resolved.returncode == 0 else ""
            target_label = f"tag {target_tag}"
            if not target_sha:
                raise RefusedError(
                    f"tag {target_tag} was not found after git fetch; HEAD was not changed."
                )
            target_version = parse_version(target_tag)
            if target_version is None:
                raise ConfigError(f"tag {target_tag!r} is not SemVer")
            if explicit_tag and compare_versions(target_version, current_version) < 0:
                _emit(
                    f"[warn] explicit --tag {target_tag} is older than the current "
                    f"version {current_version}; continuing because it was requested.",
                    err,
                )
            if old_sha == target_sha:
                expected_version = _resolve_target_version(root)
                if installed_version_matches(expected_version):
                    _emit(
                        f"Already at {target_label} ({target_sha[:12]}); nothing was "
                        "changed and no reinstall was needed.",
                        out,
                    )
                    return EXIT_OK
                _emit(
                    f"[update] Code is already at {target_label} ({target_sha[:12]}), but the "
                    f"existing .venv does not report the expected installed version "
                    f"{expected_version}; retrying reinstall and verification without "
                    "moving git.",
                    out,
                )
                reinstall_only = True
            else:
                _check_clean_again(root, run)
                _emit(
                    f"[update] Checking out {target_label} in detached HEAD "
                    f"({old_sha[:12]} -> {target_sha[:12]}); no branch is moved",
                    out,
                )
                moved = git_run(root, ["checkout", "--detach", target_sha], run=run, timeout=120.0)
                if moved.returncode != 0:
                    detail = sanitize_text((moved.stderr or moved.stdout or "").strip())
                    _emit(
                        f"[ERROR] git checkout --detach failed (exit code {moved.returncode}). "
                        "No rollback command was run automatically.\n"
                        f"{sanitize_text(detail)}\n"
                        + format_rollback_steps(root, old_sha, old_branch, spec_info.spec, venv_python),
                        err,
                    )
                    return EXIT_APPLY_FAILED

        new_sha = _rev_parse(root, "HEAD", run=run) or ""
        if new_sha != target_sha:
            _emit(
                f"[ERROR] updated HEAD {new_sha[:12]} does not match expected "
                f"{target_sha[:12]}. Rollback steps:\n"
                + format_rollback_steps(root, old_sha, old_branch, spec_info.spec, venv_python),
                err,
            )
            return EXIT_APPLY_FAILED

        # --- reinstall + verify --------------------------------------------
        _emit(f"[update] Extras mode: {spec_info.label} -> {spec_info.spec}", out)
        try:
            expected_version = _resolve_target_version(root)
            version_text = reinstall_fn(
                root,
                venv_python,
                spec_info.spec,
                expected_version,
                install_timeout=float(getattr(args, "install_timeout", 1800.0) or 1800.0),
                verify_timeout=float(getattr(args, "verify_timeout", 300.0) or 300.0),
                run=run,
                out=out,
            )
        except Exception as exc:  # includes UpdateError from verification
            message = sanitize_text(str(exc))
            _emit(
                f"[ERROR] update applied to git, but reinstall/verification failed: {message}",
                err,
            )
            _emit(format_rollback_steps(root, old_sha, old_branch, spec_info.spec, venv_python), err)
            return EXIT_APPLY_FAILED

        new_version = _resolve_target_version(root)
        if reinstall_only:
            _emit(
                f"[update] Reinstall and verification complete at {new_sha[:12]} "
                f"(version {new_version}, {version_text or 'verified'}).",
                out,
            )
        else:
            _emit(
                f"[update] Update complete: {old_sha[:12]} -> {new_sha[:12]}, "
                f"version {current_version} -> {new_version} ({version_text or 'verified'})",
                out,
            )
        if strategy == "tag" and not reinstall_only:
            _emit(
                "[update] HEAD is now detached at the release tag. Use "
                "--strategy tag again to move to a newer tag, or 'git switch <branch>' "
                "to return to a branch.",
                out,
            )
        _emit(
            "[update] No solver was started. Untracked user data, projects and "
            "existing reports were not modified by this updater.",
            out,
        )
        return EXIT_OK
    except ConfigError as exc:
        _emit(f"[ERROR] {exc}", err)
        return EXIT_CONFIG
    except NetworkError as exc:
        _emit(f"[ERROR] {sanitize_text(str(exc))}", err)
        return EXIT_NETWORK
    except RefusedError as exc:
        _emit(f"[ERROR] {sanitize_text(str(exc))}", err)
        return EXIT_REFUSED
    except UpdateError as exc:
        _emit(f"[ERROR] {sanitize_text(str(exc))}", err)
        return EXIT_APPLY_FAILED


def _check_clean_again(root: Path, run: Callable[..., CommandResult]) -> None:
    refreshed = inspect_worktree(root, run=run)
    refuse_dirty(refreshed)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="update_cfdautopipe.py",
        description=(
            "Check for or safely apply CFDAutoPipe updates from a git clone. "
            "Never pushes, never force-overwrites local changes, never starts Fluent."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="read-only check of the current version vs latest GitHub Release/tag (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="safely update a clean git clone, reinstall into .venv and verify",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="with --apply (or alone): print the planned update commands and change nothing",
    )
    parser.add_argument(
        "--strategy",
        choices=("ff", "tag"),
        default="ff",
        help="update strategy: ff = fast-forward current branch to upstream (default); "
        "tag = checkout latest release tag in detached HEAD",
    )
    parser.add_argument(
        "--tag",
        metavar="TAG",
        help="explicit SemVer tag target (with --strategy tag: checkout tag; "
        "with ff: fast-forward branch to that tag's commit)",
    )
    parser.add_argument("--core-only", action="store_true", help="reinstall core only: -e .")
    parser.add_argument(
        "--with-ansys",
        action="store_true",
        help="reinstall core + recommended extras + ANSYS extras (ansys,prime,mcp,report,viz)",
    )
    parser.add_argument(
        "--all",
        dest="all_extras",
        action="store_true",
        help="reinstall every extra (ansys,prime,mechanical,mcp,report,viz)",
    )
    parser.add_argument(
        "--repo",
        metavar="OWNER/REPO",
        help="GitHub repository used for release lookup (default: derived from origin, "
        f"else {DEFAULT_REPO})",
    )
    parser.add_argument("--remote", default="origin", help="git remote to fetch from (default: origin)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="network timeout in seconds for the release/tag lookup (default: 20)",
    )
    parser.add_argument(
        "--root",
        help="repository root to operate on (default: parent directory of scripts/)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.check and args.apply:
        parser.error("--check and --apply are mutually exclusive")
    if args.check and args.dry_run:
        parser.error("--dry-run plans --apply; use --check alone for a read-only check")
    if not args.check and not args.apply:
        if args.dry_run:
            args.apply = True
        else:
            args.check = True
            _emit("[info] No --check/--apply given; running --check (read-only).", sys.stdout)
    if args.tag is not None and args.apply and not args.dry_run:
        # Validate early so a bad tag never touches the network or git state.
        try:
            _validate_tag(str(args.tag).strip())
        except ConfigError as exc:
            _emit(f"[ERROR] {exc}", sys.stderr)
            return EXIT_CONFIG
    root = _project_root(args)
    if args.check:
        return check_update(root, args)
    return apply_update(root, args)


if __name__ == "__main__":
    raise SystemExit(main())
