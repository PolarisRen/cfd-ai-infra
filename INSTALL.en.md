# Installing CFDAutoPipe

[English](INSTALL.en.md) | [简体中文](INSTALL.md)

Back to [README.en.md](README.en.md).

The installer is a thin convenience wrapper around a project-local Python virtual
environment (`.venv`) and `pip`. It runs offline verification at the end and
prints the next commands. It does not start any solver.

## Prerequisites

- **Python 3.10 or newer** on `PATH`. On Windows the installer prefers the
  Python launcher (`py -3`) and then `python`; on macOS/Linux it prefers
  `python3` and then `python`.
- **Network access to PyPI** (or a configured package mirror) for the first
  install, because dependencies are downloaded by `pip`.
- **ANSYS is optional and separate.** `-WithAnsys` / `--with-ansys` only
  installs Python client packages; it does not install ANSYS, configure a
  licence server or check out a licence. A real meshing/solving run needs a
  separately licensed local ANSYS installation and explicit user approval.
- **DSH is optional and not installed by this script.** The public repository
  only ships an optional host adapter under `integrations/`; it is not required
  to use CFDAutoPipe and these installers do not register or configure it.

## Windows: one-click install

Double-click **`install.cmd`** in the repository root, or run the following
from a terminal opened in the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

`install.cmd` is a small wrapper that calls `install.ps1` with the same
arguments. When it is launched by double-click (no arguments), it pauses at the
end so you can read the result.

Useful options (both `install.ps1` and, with `--` names, `install.sh`):

| Windows (`install.ps1`) | macOS/Linux (`install.sh`) | Effect |
|---|---|---|
| *(default)* | *(default)* | Core dependencies + recommended extras: `pip install -e ".[mcp,report,viz]"` |
| `-CoreOnly` | `--core-only` | Core dependencies only: `pip install -e .` |
| `-WithAnsys` | `--with-ansys` | Adds the `ansys,prime` extras (Fluent and prime-mesh Python APIs); requires a separately licensed local ANSYS installation |
| `-All` | `--all` | All extras: `ansys,prime,mechanical,mcp,report,viz` |
| `-DryRun` | `--dry-run` (or `-n`) | Print the commands that would run; create/modify nothing; exit 0 |
| `-NoUpgradePip` | `--no-upgrade-pip` | Skip `python -m pip install --upgrade pip` |

Modes are mutually exclusive where they overlap (`-CoreOnly` with `-WithAnsys`
or `-All`; `-WithAnsys` with `-All`). Examples:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CoreOnly
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -WithAnsys
```

## macOS and Linux

```bash
bash install.sh
```

Use `bash install.sh --dry-run`, `--core-only`, `--with-ansys`, `--all` or
`--no-upgrade-pip` for the other modes. `bash install.sh --help` prints the
option list. The script expects a UTF-8 locale and standard `bash` 3.2 or newer
(the default on macOS is sufficient).

## What the installer does

1. Checks that the repository root contains `pyproject.toml` and locates a
   Python 3.10+ interpreter (read-only probe).
2. Creates `.venv` in the repository root, unless a usable `.venv` already
   exists, in which case it is **reused**. An existing directory is never
   deleted or recreated: if it is broken or uses Python < 3.10 the installer
   stops with a readable error so you can rename/remove it yourself.
3. Upgrades `pip` inside `.venv` (skip with `-NoUpgradePip` /
   `--no-upgrade-pip`).
4. Installs this checkout in editable mode with the selected extras.
5. Runs `.venv\Scripts\python.exe -m cfdautopipe --version` (on macOS/Linux:
   `.venv/bin/python -m cfdautopipe --version`) and the offline knowledge
   library check `scripts/validate_problem_library.py --ci`.
6. Prints the version, validation result and next-step commands. A failure in
   any required step exits with a non-zero code and a readable message.

The default mode installs the core requirements (`PyYAML`, `numpy`, `nicegui`)
plus `mcp`, `report` and `viz`, so the CLI, local WebUI and MCP entry point are
usable immediately without any ANSYS package. No dependency is downloaded at
runtime beyond what `pip` installs during this command.

## Verify the installation

The installer already runs the first two checks below. You can rerun them, and
try the offline commands, at any time:

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe --version
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# Read-only / offline commands (no solver is started)
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml
.\.venv\Scripts\python.exe -m cfdautopipe --help
.\.venv\Scripts\python.exe -m webui.app            # local WebUI / workbench
# MCP server entry point installed by the mcp extra:
.\.venv\Scripts\cfdautopipe-mcp.exe
```

macOS/Linux equivalents use `.venv/bin/python` and `.venv/bin/cfdautopipe-mcp`.

Optional offline test run:

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
```

## Troubleshooting

### PowerShell says running scripts is disabled (ExecutionPolicy)

Run the installer in a single process with the bypass policy, as shown above:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

`install.cmd` already passes `-ExecutionPolicy Bypass`. If Windows marked a
downloaded copy as blocked, run `Unblock-File .\install.ps1` first. If you want
a persistent user-level setting, `Set-ExecutionPolicy -Scope CurrentUser
RemoteSigned` is an option, but it changes your local policy and is not required
by these scripts.

### Python is missing, too old, or not detected

```powershell
py -0p              # list installed Python launchers (Windows)
py -3 --version
python --version
```

Install Python 3.10 or newer from <https://www.python.org/downloads/> (tick
"Add python.exe to PATH") or from the Microsoft Store, then open a new terminal
and re-run. If `.venv` was created earlier with an old Python, the installer
will not overwrite it: rename or remove `.venv` manually and re-run.

### Network or package mirror problems

`pip` downloads packages from PyPI by default. Configure a mirror or proxy
through the standard environment variables before running the installer, for
example:

```powershell
$env:PIP_INDEX_URL = "https://pypi.org/simple"   # or your trusted mirror URL
$env:HTTPS_PROXY = "http://proxy.example:8080"   # only if your network needs it
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

Likewise `PIP_TRUSTED_HOST` / `HTTP_PROXY` are honoured by `pip`. On an offline
machine the installer cannot fetch missing packages; reuse a pre-populated
environment or an internal mirror. Use `-NoUpgradePip` if only the optional pip
upgrade is failing. Do not put credentials in repository files.

### `-WithAnsys` / `--with-ansys` or `-All` fails, or ANSYS features do not work

These modes install Python client packages only. They do not install ANSYS,
configure `ANSYSLMD_LICENSE_FILE` (or any other licence setting), or check out
a licence; those are local, separately licensed steps. The project pins
`ansys-fluent-core==0.42.1`, `ansys-meshing-prime==0.10.4` and (with `-All`)
`ansys-mechanical-core==0.12.12`; check Python compatibility and network access
if resolution fails. If the ANSYS extras cannot be installed, use the default
mode or `-CoreOnly`; all offline features still work without them.

### What works without ANSYS?

Without any ANSYS package you can still use the CLI, offline YAML validation
and `dry-run` planning, approval-record creation, offline runtime estimates from
existing run records, the community problem/recipe library and its validator,
the read-only local workbench/WebUI, offline boundary-layer first-cell height
estimation, report export (`report` extra), visualisation (`viz` extra), the
MCP server (`mcp` extra) and the offline tests. Real meshing or solving is the
part that requires a licensed ANSYS installation, and it still requires explicit
user approval inside CFDAutoPipe.

### DSH

DSH is one optional host for the read-only workbench adapter under
`integrations/dsh/`. These installers do not install, register or configure DSH
or its plugins. The core library, CLI, WebUI and MCP server work independently
of DSH.

## Security boundaries

- The installer only creates/uses a project-local `.venv` (or reuses an existing
  one), upgrades `pip` inside it and installs the local project plus selected
  PyPI dependencies. It does not modify the system Python or global `PATH`.
- It does **not** start Fluent, ANSYS, Prime, Mechanical, MPI or any solver; it
  does not create approvals or run records and does not write user run data.
- It does **not** carry, ask for, or configure licence files, API keys,
  tokens or credentials. Never commit real keys or licence material.
- Network access is only what `pip` performs for package download/resolution
  (and only when you run the installer without `-DryRun`).
- `-DryRun` prints the planned commands and exits without changing files or the
  environment. It only performs read-only Python discovery.

See [SECURITY.en.md](SECURITY.en.md) for how to report security issues.
