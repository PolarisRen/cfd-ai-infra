# Updating CFDAutoPipe

[English](UPDATING.en.md) | [简体中文](UPDATING.md)

This page explains how users check for and apply updates, how to roll back, what
happens when the network is unavailable, and how maintainers publish a release.
It is an **on-demand updater**, not a background auto-updater: nothing is
downloaded or installed in the background, and no wrapper applies an update
without an explicit confirmation or `-Apply` / `--apply`.

Related docs: [INSTALL.en.md](../INSTALL.en.md) (English) and
[INSTALL.md](../INSTALL.md) (Chinese) cover first-time installation.

## Quick start for users

The update entry points live at the repository root:

| Platform | Double-click / interactive default | Explicit options |
|---|---|---|
| Windows | `update.cmd` or `.\update.ps1` | `.\update.ps1 -Check`, `-Apply`, `-DryRun`, `-CoreOnly`, `-WithAnsys`, `-All` |
| Linux / macOS | `bash update.sh` | `--check`, `--apply`, `--dry-run`, `--core-only`, `--with-ansys`, `--all` |

`update.cmd` is a thin wrapper around `update.ps1`, which calls
`scripts/update_cfdautopipe.py`. The updater only needs a standard-library
Python 3.10+ interpreter; it reuses the existing project `.venv` for the
reinstall and verification steps.

Typical commands:

```powershell
# Windows: check only (read-only, no install)
.\update.ps1 -Check

# Windows: see exactly what an update would do (read-only, no fetch)
.\update.ps1 -DryRun

# Windows: apply without a prompt (explicit consent)
.\update.ps1 -Apply

# Windows: keep the current extras, or choose a mode explicitly
.\update.ps1 -Apply -WithAnsys
.\update.ps1 -Apply -CoreOnly
```

```bash
# Linux / macOS (works even if the executable bit was lost on copy)
bash update.sh --check
bash update.sh --dry-run
bash update.sh --apply
bash update.sh --apply --with-ansys
```

What the default (no options) does:

1. Runs a read-only check against the latest published GitHub Release/tag.
2. If an update is available and input is interactive, asks
   `Apply update now? [y/N]`; only `y`/`yes` applies it.
3. If input is not interactive, prints a hint to re-run with `-Apply` /
   `--apply` and exits without changing anything.

Mode flags (`-CoreOnly` / `--core-only`, `-WithAnsys` / `--with-ansys`,
`-All` / `--all`) select which optional dependency extras are reinstalled.
They are mutually exclusive (except that `-CoreOnly` also rejects the other
two).

## Checking for updates: `--check`

`update.ps1 -Check` (or `python scripts/update_cfdautopipe.py --check`) prints
the local version, the latest published version and where it came from:

* First it asks the GitHub Releases API for the latest published (non-draft,
  non-prerelease) Release of the repository.
* If that is unavailable (for example no Release yet, rate limit, or API
  blocked), it falls back to `git ls-remote --tags --refs` and picks the
  highest stable SemVer tag. Prerelease tags are ignored by automatic
  checks; if no stable tag exists, the check fails with exit code `3`.
* The repository is derived from the `origin` remote URL (or `--remote`), or
  taken from `--repo OWNER/REPO` (use this for forks or mirrors). An explicit
  `--repo` applies to both the API lookup and the tag fallback.

The check is read-only: it does not fetch, checkout, install or modify
anything, and it does not apply an update. If neither the API nor tag lookup
succeeds, the command prints an explicit error and exits with code `3`. It
never reports "up to date" when the latest version could not be verified.
If your local version is newer than the latest published tag (a development
checkout), it says so instead of suggesting a downgrade.

Optional environment variables `GITHUB_TOKEN` or `GH_TOKEN` can raise GitHub
API rate limits. Tokens are sent only in the HTTPS request header and are
redacted from any error output; they are never printed, including by the
wrappers.

## Applying an update: `--apply`

`update.ps1 -Apply` or `update.sh --apply` (equivalently
`python scripts/update_cfdautopipe.py --apply`) performs these steps:

1. **Preflight, no changes yet**
   * The checkout must be a git clone, and the updater script must be at its
     root. A zip or copied installation is detected and refused (see below).
   * The worktree must be clean, including untracked files
     (`git status --porcelain`). If anything is modified or untracked, the
     update is refused with a list of the paths; commit, stash or move those
     files first. Local changes are never overwritten.
   * An existing `.venv` with Python 3.10+ must be present. The updater never
     creates, replaces or deletes `.venv`.
   * Dependency extras are chosen now: explicit flags win; otherwise the
     updater reads `.venv` metadata to keep the currently installed extras
     (core-only stays core-only); if that cannot be determined it falls back
     to the recommended default `.[mcp,report,viz]`.
2. **Fetch**
   * Runs `git fetch --tags --prune <remote>` (default remote `origin`).
     Fetching only updates remote-tracking refs and tags, not your working
     tree. The fetch timeout is at least 60 seconds.
3. **Move the code safely**
   * Default strategy (`--strategy ff`): fast-forward the current branch to
     its configured upstream (for example `origin/main`) with
     `git merge --ff-only <target>`. A diverged branch is refused; a branch
     that is already ahead is reported and left alone. A detached HEAD cannot
     use `ff`; use `tag` instead.
   * Tag strategy (`--strategy tag`, optionally `--tag vX.Y.Z`): check out the
     latest published release tag (or the explicit tag) as a detached HEAD
     with `git checkout --detach <target>`. No local branch is moved. With an
     explicit `--tag`, choosing an older version is allowed with a warning
     because you asked for that exact pin.
   * There is no `reset --hard`, no force checkout and no force push. If the
     target cannot be resolved or is not a fast-forward, the command stops
     and HEAD stays where it was.
4. **Reinstall into the existing `.venv`**
   * Runs `<.venv python> -m pip install -e "<spec>"` with the selected extras
     spec (`.`, `.[mcp,report,viz]`, `.[ansys,prime,mcp,report,viz]`, or
     `.[ansys,prime,mechanical,mcp,report,viz]`).
   * `-CoreOnly` / `--core-only` selects `.`; `-WithAnsys` / `--with-ansys`
     selects the recommended extras plus `ansys,prime`; `-All` / `--all`
     selects every extra in `pyproject.toml`.
   * With `-WithAnsys` / `-All`, remember that ANSYS packages are Python
     clients only: a separately licensed local ANSYS installation is still
     required, and the updater never starts Fluent or any solver.
5. **Verify**
   * Runs `<.venv python> -m cfdautopipe --version` and checks that the
     output contains the version expected from the updated checkout.
   * Runs the offline knowledge-library check
     `<.venv python> scripts/validate_problem_library.py --ci`.
   * Only if both succeed does the command report completion.

If a step after the git move fails (for example `pip install` fails because
PyPI is unreachable, or validation fails), the updater exits with code `5`,
leaves git at the new commit (it does **not** run a hidden destructive reset),
and prints copy-pasteable rollback steps with your actual previous commit,
branch and extras spec. See [Rollback](#rollback).

If you fix the cause and re-run `--apply` while the checkout is already at the
target commit, the updater checks the installed version in the existing
`.venv`: when it matches the checkout version, it reports that no reinstall is
needed; when it does not match (for example package metadata is missing after
a failed `pip install`), it retries the reinstall and verification without
moving git again.

### Dry run

`update.ps1 -DryRun` / `update.sh --dry-run` /
`python scripts/update_cfdautopipe.py --apply --dry-run` prints the planned
fetch, merge or detached checkout, reinstall and verification commands. It
changes nothing: no fetch, no new refs, no tag, no pip call and no `.venv`
creation. Because it does not fetch, a target tag or upstream commit is
resolved only during a real apply; the dry run states this explicitly.

## Non-git installations (zip / copied folder)

If CFDAutoPipe was installed from a zip archive, copied by hand, or otherwise
is not a git clone, `--apply` refuses to modify it in place and tells you to
re-clone and run `install.cmd` / `install.sh`, or download a fresh release
archive. This is deliberate: there is no git history to verify or roll back,
so silently overwriting files could destroy your edits and data.

Suggested manual path:

1. Back up your user data, project folders, custom configs and reports.
2. Clone the repository again (or download the new release archive to a new
   folder).
3. Run `install.cmd` on Windows or `install.sh` on Linux/macOS inside the new
   clone, or copy your backup into the new location.
4. Keep the old folder until you have verified the new installation.

## Rollback

Rollback is manual and explicit. When an update fails after git moved, the
updater prints steps containing the exact previous commit SHA, previous branch
(if any), extras spec and `.venv` Python path. The steps are never executed
automatically. A typical example is:

```text
Rollback steps (NOT run automatically; review before copy/pasting):
  1. Your untracked data, projects, cases and existing reports were not
     touched by this updater. Keep any new work you want to preserve.
  2. Restore the previous code state:
     git -C "<repo>" checkout --detach <OLD_SHA>
     git -C "<repo>" switch <BRANCH>
     git -C "<repo>" reset --keep <OLD_SHA>
     (reset --keep refuses to overwrite local modifications; do NOT use
      git reset --hard unless you know exactly what it would discard.)
  3. Reinstall and verify the previous version:
     "<venv-python>" -m pip install -e ".[mcp,report,viz]"
     "<venv-python>" -m cfdautopipe --version
     "<venv-python>" "<repo>/scripts/validate_problem_library.py" --ci
```

Notes:

* If the previous state was a detached HEAD (for example after an earlier
  `--strategy tag`), only the `checkout --detach <OLD_SHA>` part is needed.
* `git reset --keep` moves the branch pointer back only if it cannot overwrite
  local modifications. If it refuses, inspect `git status` and reconcile
  manually. Avoid `git reset --hard`; it can discard tracked local edits.
* If git never moved (refused because of a dirty tree, divergence, missing
  target, failed fetch, or missing `.venv`), there is nothing to roll back in
  git. Fix the cause and re-run.
* Rolling back code does not automatically downgrade installed Python
  packages: rerun the printed `pip install -e "<spec>"` for the previous
  commit so the environment matches the restored code.
* Existing reports and projects are user data; the updater does not delete or
  rewrite them during update or rollback. Back them up before major upgrades
  anyway.

## Offline use and network failures

* `--check` needs network access to the GitHub API or to `git ls-remote`.
  On DNS failure, timeout, proxy failure, rate limit or missing tags it prints
  an explicit error (exit code `3`) and says the latest version could not be
  verified. It never pretends the local install is up to date.
* `--apply` needs network access for `git fetch` and, unless packages are
  already satisfied or a local wheel cache is available, for `pip install`.
  A failed fetch leaves HEAD unchanged. A failed `pip install` after a
  successful git move produces the rollback steps described above.
* Use `--timeout SECONDS` (default 20 for release/tag lookup) to shorten or
  extend lookup timeouts. Proxy environment variables supported by Python and
  git (for example `HTTPS_PROXY`) are respected.
* `--dry-run` works fully offline: it does not fetch or call the API.
* `-CoreOnly` / `--core-only` is the smallest reinstall and the best fallback
  when optional extras cannot be downloaded. `-WithAnsys` / `-All` download
  larger dependency sets and need a compatible Python and PyPI access.

Exit codes from `scripts/update_cfdautopipe.py` (wrappers propagate them):

| Code | Meaning |
|---|---|
| `0` | Check completed, update completed, or nothing to do |
| `2` | Invalid option/configuration (for example conflicting mode flags) |
| `3` | Check/network failure (lookup failed or `git fetch` failed); nothing applied if check failed |
| `4` | Refused before moving HEAD (not a git clone, dirty tree, diverged branch, missing/broken `.venv`, missing target tag) |
| `5` | Git moved but reinstall or verification failed; manual rollback steps printed |

## Version policy and repository layout

* Releases use SemVer 2.0 in tags: `vMAJOR.MINOR.PATCH`, optionally with a
  prerelease suffix such as `v1.5.0-rc.1`. Tags are the source of truth for
  updates; GitHub Releases carry the notes.
* `MAJOR` is for breaking changes to public APIs, configuration formats or
  workflow contracts; `MINOR` adds compatible features; `PATCH` fixes defects
  and documentation without changing intended behaviour. Early in the
  project, small and frequent `MINOR`/`PATCH` releases are expected so that
  users can update quickly; each release should still be a coherent,
  documented checkpoint.
* Prerelease tags/releases are opt-in only: the updater's latest-release check
  ignores prereleases unless you pass an explicit `--tag`.
* `pyproject.toml` `[project].version` and `cfdautopipe/__init__.py`
  `__version__` must match; the release helper enforces both matching each
  other and matching the tag. It never bumps versions automatically.
* The updater reuses `.venv` and the repository's existing entry points; it
  does not change `pyproject.toml`, lock files, configs, knowledge data,
  cases, run snapshots, reports or `.venv` layout on its own. Normal `git`
  updates can of course change tracked repository files (code, docs, bundled
  knowledge/templates/examples), which is why a clean tree is required and
  why you should review release notes.

## Maintainer release flow

Prerequisites on the maintainer machine: git, Python 3.10+, GitHub CLI `gh`
authenticated for the target repository (`gh auth login` or an environment
token read by `gh`; the tool never prints tokens), a clean checkout, and
network access to `api.github.com` (or GitHub Enterprise via `gh` hosting
configuration). Git HTTPS push may be blocked; `gh api` is used for all tag
and Release writes.

1. **Bump versions manually** in both `pyproject.toml` and
   `cfdautopipe/__init__.py`, and add release notes as a UTF-8 Markdown file
   (for example in your scratch/release folder; it does not have to be
   committed inside the repository). Do not rely on the release tool to bump
   versions.
2. **Commit and push `main`** using your normal review flow, and confirm
   required CI (such as the offline problem-library workflow) is green.
   The release tool never commits, pushes, rewrites history or triggers CI.
3. **Dry-run the release** (read-only; default mode):

   ```powershell
   .\.venv\Scripts\python.exe scripts\release_update.py `
      --tag v1.5.0 --notes-file path\to\RELEASE_NOTES.md
   ```

   The release helper:
   * verifies the worktree is clean and on `main`;
   * verifies `pyproject.toml` and `cfdautopipe/__init__.py` versions match
     each other and the tag;
   * runs fast offline checks: `py_compile` of the update/release/validator
     scripts and tests that are present, the offline update tests
     (`tests/test_update_mechanism.py`), and
     `scripts/validate_problem_library.py --ci` when present;
   * reads remote `main` through `gh api` and requires the remote tree SHA to
     equal the local `HEAD^{tree}` SHA (if the local commit differs but its
     tree matches, it notes that the tag will target the remote `main`
     commit);
   * inspects existing tag and Release state and prints the exact plan.
4. **Apply** by adding `--apply`:

   ```powershell
   .\.venv\Scripts\python.exe scripts\release_update.py `
      --tag v1.5.0 --notes-file path\to\RELEASE_NOTES.md --apply
   ```

   * If no tag exists, it creates an annotated tag object via `POST git/tags`
     and the tag ref via `POST git/refs`.
   * If an annotated tag for the same tag name already points at the same
     remote `main` commit, it reuses it. If the existing tag is lightweight or
     points at a different commit, it refuses and changes nothing; tags are
     never force-moved. Choose a new version tag instead.
   * It creates a GitHub Release (`POST releases`) or updates the existing one
     for that tag (`PATCH releases/<id>`, for example to correct notes).
     Prerelease SemVer tags are published with GitHub's prerelease flag.
   * It prints the Release URL and confirms no branch was pushed.

Useful options: `--repo OWNER/REPO` (when `origin` is not the release repo),
`--branch main`, `--title "..."`, `--repo-root PATH`, `--gh PATH`,
`--dry-run` (explicit form of the default). `--tag` defaults to
`v<package version>`.

After publishing, verify the user side from a disposable clone:
`update.ps1 -Check` / `update.sh --check`, then `--dry-run`, then `--apply` in
the disposable clone. Release notes should state the minimum Python version,
any dependency/extra changes, configuration or data compatibility notes, and
manual migration/rollback instructions if applicable.

## Compatibility and backups

* Supported interpreter: Python 3.10 or newer; `.venv` must already exist for
  updates. The updater's own code uses only the Python standard library.
* Optional extras follow `pyproject.toml`: default recommended
  `mcp,report,viz`; ANSYS Python clients are optional (`ansys,prime`, and
  `mechanical` only with `--all`). Installing those extras does not install
  ANSYS, configure a licence or run a solver.
* Before updating across minor/major versions, back up user-created data:
  project folders, run outputs/snapshots, customized configs, knowledge
  contributions not committed to git, and reports you need to keep. The
  updater does not migrate or delete them, but it also does not back them up
  for you.
* If you modified tracked repository files intentionally, commit them to your
  own branch/fork or back them up as patches first; a dirty tree will block
  the update until you do.
* Data/config compatibility is documented per release in the release notes.
  When in doubt, update in a fresh clone or test the new tag in a copy before
  updating your working installation.

## What this does not do

* No background polling, scheduled auto-update or silent push of updates.
* No overwrite of dirty worktrees, non-git installs, branches with diverged
  history, or existing tags pointing elsewhere.
* No automatic destructive rollback, no `git reset --hard`, no force push.
* No automatic version bump, commit, push or CI trigger from the release tool.
* No download/launch of ANSYS Fluent or other solvers; no approval of runs.
