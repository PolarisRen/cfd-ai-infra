# CFDAutoPipe

[English](README.md) | [简体中文](README.zh-CN.md)

**CFDAutoPipe is a deterministic local CFD workflow, evidence and verification platform: validation, planning, approvals, run records, structured results, report export, community problem/recipe libraries, and local WebUI/workbench entry points.**

CFDAutoPipe keeps the numerical workflow explicit: validate inputs, prepare a
reviewable plan, run heavy work only after the user explicitly approves it,
record what happened, and export traceable results. An external assistant can
coordinate the workflow through the MCP surface, while the core does not embed
an LLM or chat service.

## Project shape: what CFDAutoPipe is (and is not)

CFDAutoPipe is a **platform/toolkit with several entry points**, not a single
plugin for one host:

- **Python library** (`cfdautopipe/`): the deterministic core.
- **CLI** (`python -m cfdautopipe ...`): scripting, batch planning/execution,
  approvals, offline validation and reports.
- **MCP server** (`cfdautopipe-mcp`): the assistant-facing integration; read-only
  by default and heavy operations are gated.
- **Local WebUI/workbench** (`webui/`): human inspection and guarded local run
  control through the CLI subprocess; state comes from files/events/API.
- **Read-only workbench API/UI** (`cfdautopipe/workbench_api.py`; optional host
  adapter under `integrations/`): progress, evidence, knowledge and artifacts
  inspection without starting a solver.
- **Optional host adapters** (`integrations/...`): for example
  `integrations/dsh/cfd-workbench-public/` is a DSH-host UI adapter only. It is
  not the whole project and does not define the core architecture.

It is not a chatbot, not a single WebUI, and not a DSH-only plugin. The core
does not embed an LLM or chat service; external assistants use the MCP/CLI/API
surfaces.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the layer boundaries, dependency
direction, execution/approval/evidence chain and extension rules.

## What is included

- **Deterministic execution helpers** for configuration validation, planning,
  mesh/solver adapters, run snapshots, structured results and report export.
- **Safe batch planning/execution** (`cfdautopipe/batch_run.py`): immutable
  batch records with SHA-256 bindings for plans/YAML/meshes/inputs, explicit
  approval checks, strictly sequential execution, resumable state and budget
  limits. Planning/validation is offline; real execution needs explicit
  approval and a licensed solver.
- **Per-run consent records** (`cfdautopipe/run_approval.py`,
  `approve-run`): integrity-bound, caller-declared approval records tied to a
  specific YAML, effective config and budget. They are not an SSO login,
  certificate or cryptographic signature, and never replace user consent.
- **Offline runtime estimation** (`cfdautopipe/runtime_estimate.py`,
  `estimate-runtime`): descriptive timing statistics from real local run
  records, explicitly labelled uncalibrated historical analogues. It never
  launches a solver, fabricates an ETA or predicts convergence.
- **Route-A PyAnsys planning-only adapter** (`cfdautopipe/route_a_pyansys.py`,
  `scripts/route_a_pyansys_poc.py`): read-only backend probing and
  JSON-serialisable geometry/mesh plans marked `executable=False`; it never
  starts SpaceClaim/Discovery/Prime/Fluent/MPI or checks out a licence.
- **Read-only workbench API/UI** for inspecting runs and evidence, including
  the optional DSH workbench UI adapter under `integrations/dsh/cfd-workbench-public/`
  (hover help, formula explanations, run progress, knowledge/preflight and
  field-watch visualisation).
- **Offline engineering helpers**, including boundary-layer first-cell height
  estimation, capability discovery, workflow guidance and field-watch helpers.
- **MCP integration points** so an external assistant can call read-only tools
  by default and request explicit approval before heavy operations.
- **Community problem and recipe libraries** (`knowledge/problems/`,
  `knowledge/recipes/`) with JSON schemas, contribution templates, GitHub issue
  forms and an offline validator. Seed cards are drafts/proposals; read each
  card's status and notes. The example geometry STL binaries are not shipped;
  their procedural-generation problem and recipe cards are included.
- **Document normalization and templates** (`cfdautopipe/case_documents.py`,
  `templates/documents/`) for read-only classification, safe naming, metadata
  extraction and manifest validation. No Office/browser/solver is started.
- **Offline tests and small examples** that do not require a running Fluent
  session.

## Status (2026-12-23)

The current worktree's offline regression suite passes **178/178** tests
(2026-12-23 08:43:21, 335.3 s). This public staging retains **151/151**
public-safe tests, including the isolated public UI tests with headless Edge
(42 checks, 0 failures). No real Fluent/Ansys solver is started by the tests
or by the planning/approval/runtime-estimate helpers. The latest public status
summary is [docs/状态更新_2026-12-22_收口.md](docs/状态更新_2026-12-22_收口.md).

## Important boundaries

- Real meshing or solving requires a local, licensed ANSYS installation and
  explicit user approval. This repository does not redistribute ANSYS software,
  licence files or commercial solver output.
- Offline estimates, adjacent CFD references and community cards are not
  experimental validation. Always read convergence, uncertainty and
  applicability notes in the results; unverified contributions must not be
  labelled `verified`.
- Do not upload restricted, private, personal or third-party copyrighted
  material to issues, pull requests or the repository. See
  [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).
- The project is under active development; interfaces may change before a
  versioned release.

## Example results (real runs; not validation-grade)

The figures below are original, unmodified copies (renamed only) of plots from
actual recorded runs; see [docs/images/README.md](docs/images/README.md) for
provenance, hashes, the residual-history figure and the offline sway
diagnostic. They illustrate the evidence retained by the workflow and are not
validation, grid-independence or acceptance evidence.

![Lift and drag coefficient histories for 2D laminar flow past a cylinder at Re = 100, with the primary two-cycle window shaded](docs/images/cylinder_re100_force_history.png)

*Lift and drag histories (0.05–90.0 s) from a single-mesh 2D cylinder run at
Re = 100. The shaded primary window is 75.352–87.303 s: lift approaches a
quasi-periodic plateau while the mean drag still drifts upward.*

![Enlarged lift and drag samples in the primary two-cycle window](docs/images/cylinder_re100_primary_window.png)

*Primary two-cycle window (239 samples): mean drag coefficient 1.36891, lift
RMS 0.23516 and lift half peak-to-peak amplitude 0.33304.*

The separate residual-history figure shows the continuity residual remaining
above the 1e-5 criterion (final 7.8362e-4; recorded `not_converged`) on a single
mesh without boundary-layer prism layers. The image index also documents an
offline sway diagnostic; it is post-processing only, not independent validation,
and its N channel remains unresolved.

## Requirements

- Python 3.10 or newer (Windows is the primary tested platform).
- Core dependencies: PyYAML, NumPy and NiceGUI (see `pyproject.toml`).
- Optional extras: `.[ansys]`, `.[prime]`, `.[mechanical]`, `.[mcp]`,
  `.[report]`, `.[viz]`. ANSYS packages require a separately licensed local
  installation and are not bundled here.
- Document metadata extraction can optionally use `python-docx`, `pypdf` or
  `PyPDF2` when already installed; the normalizer degrades gracefully when they
  are absent.
- Optional PyAnsys backend probing in `route_a_pyansys.py` inspects installed
  `ansys-geometry-core` / `ansys-meshing-prime` packages only when asked; they
  are not bundled and never required for offline tests.
- **Dependency version note (as of 2026-12-22):** PyFluent's latest release is
  `ansys-fluent-core` 0.45.1 (Python ≥3.12). This project pins 0.42.1, verified
  against Fluent 2025 R1; 0.43.1 is the highest release compatible with the
  current Python 3.11 environment. PyWorkbench (`ansys-workbench-core`) latest
  is 0.15.0 (Python ≥3.12) and is not a current runtime dependency. Upgrade
  only after a separate compatibility regression.
- The public UI plugin is a browser module for its host runtime; no build step
  or extra JavaScript package is required. Its isolated browser QA uses a local
  Node.js, Microsoft Edge and React runtime (not bundled in this source tree).

## Quick start

### One-command install (recommended)

Windows: double-click `install.cmd`, or run from PowerShell in the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

macOS/Linux:

```bash
bash install.sh
```

The installer creates a project-local `.venv` (or reuses an existing valid one),
upgrades pip, installs CFDAutoPipe in editable mode with the recommended extras
`mcp,report,viz` by default, then runs `cfdautopipe --version` and the offline
knowledge-library check. Options: `-CoreOnly` (core only: `-e .`), `-WithAnsys`
(adds the `ansys,prime` extras; requires a separately licensed local ANSYS
installation), `-All` (all extras, including `mechanical`), `-DryRun` (print
commands only), `-NoUpgradePip`. On macOS/Linux use `--core-only`,
`--with-ansys`, `--all`, `--dry-run`, `--no-upgrade-pip`. The installer does not
start Fluent/ANSYS, configure licences, approve runs or install the optional DSH
host adapter. See [INSTALL.md](INSTALL.md) ([简体中文](INSTALL.zh-CN.md)) for
prerequisites and troubleshooting.

### Manual install (alternative)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

### Use it

```powershell
# Read-only environment detection and dry-run plan
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml

# Validate the community problem/recipe library offline
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# Create a per-run approval record and inspect an offline runtime estimate
.\.venv\Scripts\python.exe -m cfdautopipe approve-run case.yaml --approved-by NAME --out approval.json
.\.venv\Scripts\python.exe -m cfdautopipe estimate-runtime --yaml case.yaml --json

# Plan a batch offline (execution requires explicit approval and a real solver)
.\.venv\Scripts\python.exe -m cfdautopipe batch-run STUDY_BUNDLE --out batch.json

# Print a route-A PyAnsys dry-run plan (no service, no licence checkout)
.\.venv\Scripts\python.exe scripts\route_a_pyansys_poc.py --dry-run --pretty

# Optional: run a case only after reviewing the plan and giving explicit approval
.\.venv\Scripts\python.exe -m cfdautopipe run examples/pipe_flow.yaml
```

The MCP server entry point is `cfdautopipe-mcp` (install the `mcp` extra first).
`examples/pipe_flow.yaml` expects a user-supplied CAD file; see the comments in
the example and the configuration reference in the package.

## Repository layout

| Path | Purpose |
|---|---|
| `cfdautopipe/` | Core library, adapters, validation, snapshots, reporting, document helpers and MCP surface |
| `webui/` | Read-only workbench UI and API |
| `integrations/dsh/cfd-workbench-public/` | Public read-only workbench UI plugin variant |
| `examples/` | Small example configurations (example STL geometry binaries are not shipped) |
| `cases/`, `templates/` | Generic case index/schema and project, problem, recipe and document templates |
| `knowledge/problems/`, `knowledge/recipes/` | Community problem and recipe cards with schemas and catalogs |
| `docs/` | Public technical references and contribution/upload guides |
| `tests/` | Offline unit and integration tests (local solver fixtures are not shipped) |
| `scripts/` | Curated utility and offline validation scripts |
| `.github/` | Issue/PR templates and the active offline validation workflow |

## Development checks

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

The offline test runner executes the bundled `tests/test_*.py` scripts and
writes a machine-readable record under `output/` (ignored by Git). Some tests
are opt-in slow tests or need optional packages/local solver fixtures; they
skip when those prerequisites are absent. No test in this repository starts a
solver without an explicit opt-in.

## Security

Do not commit real API keys, tokens, cookies, private keys, personal absolute
paths, hostnames or private run logs. Report vulnerabilities privately as
described in [SECURITY.md](SECURITY.md).

## Licence

Copyright (C) 2026 PolarisRen.

**Code and scripts** are free software: you can redistribute them and/or modify
them under the terms of the **GNU General Public License as published by the
Free Software Foundation, either version 3 of the License, or (at your option)
any later version** (SPDX: `GPL-3.0-or-later`). They are distributed WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full licence text.

**Community problem/recipe cards, documentation and report/paper templates**
are licensed under the **Creative Commons Attribution 4.0 International
License** (SPDX: `CC-BY-4.0`), unless a file or card states otherwise for
third-party material. Attribution: *CFDAutoPipe contributors (maintainer:
PolarisRen)*. See [CONTENT_LICENSE.md](CONTENT_LICENSE.md). Code and content
licences are separate. Third-party literature evidence retains its original
rights; third-party dependencies remain under their own licences (see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). ANSYS, Fluent and related
names are trademarks of Ansys, Inc. or its subsidiaries; this project is not
affiliated with or endorsed by Ansys.
