# CFDAutoPipe

[English](README.md) | [简体中文](README.zh-CN.md)

**A deterministic local CFD workflow toolkit: validation, planning, run records, structured results, report export, document normalization, community problem/recipe libraries and a read-only workbench.**

CFDAutoPipe keeps the numerical workflow explicit: validate inputs, prepare a
reviewable plan, run heavy work only after the user explicitly approves it,
record what happened, and export traceable results. An external assistant can
coordinate the workflow through the MCP surface, while the core does not embed
an LLM or chat service.

## What is included

- **Deterministic execution helpers** for configuration validation, planning,
  mesh/solver adapters, run snapshots, structured results and report export.
- **Read-only workbench API/UI** for inspecting runs and evidence, including the
  public workbench UI plugin under `integrations/dsh/cfd-workbench-public/`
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

## Requirements

- Python 3.10 or newer (Windows is the primary tested platform).
- Core dependencies: PyYAML, NumPy and NiceGUI (see `pyproject.toml`).
- Optional extras: `.[ansys]`, `.[prime]`, `.[mechanical]`, `.[mcp]`,
  `.[report]`, `.[viz]`, `.[dev]` (pytest/ruff only; no ANSYS packages). ANSYS
  packages require a separately licensed local installation and are not
  bundled here.
- Document metadata extraction can optionally use `python-docx`, `pypdf` or
  `PyPDF2` when already installed; the normalizer degrades gracefully when they
  are absent.
- The public UI plugin is a browser module for its host runtime; no build step
  or extra JavaScript package is required. Its isolated browser QA uses a local
  Node.js, Microsoft Edge and React runtime (not bundled in this source tree).
- **Dependency version note (as of 2026-12-22):** PyFluent's latest release is
  `ansys-fluent-core` 0.45.1, which requires Python ≥3.12. This project pins
  0.42.1, verified against Fluent 2025 R1; 0.43.1 is the highest release
  compatible with the current Python 3.11 environment. PyWorkbench
  (`ansys-workbench-core`) latest is 0.15.0 (Python ≥3.12) and is not a current
  runtime dependency. Upgrade only after a separate compatibility regression.

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .

# Read-only environment detection and dry-run plan
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml

# Validate the community problem/recipe library offline
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci

# Optional: run a case only after reviewing the plan and giving explicit approval
.\.venv\Scripts\python.exe -m cfdautopipe run examples/pipe_flow.yaml
```

The MCP server entry point is `cfdautopipe-mcp` (install the `mcp` extra first).
`examples/pipe_flow.yaml` expects a user-supplied CAD file; see the comments in
the example and the configuration reference in the package.

### Development without ANSYS (explicit fake backend)

For bug fixes, UI/CLI/MCP debugging and CI on machines without ANSYS, install
core + dev extras only (`pip install -e ".[dev]"`) and explicitly select the
deterministic fake backend:

```powershell
python -m cfdautopipe run case.yaml --backend mock   # or --backend fake
$env:CFDAUTOPIPE_SOLVER_BACKEND = "fake"              # also for WebUI/MCP subprocesses
python scripts/dev_env.py --print                     # isolated .tmp/ dev paths
python scripts/dev_env.py --webui                     # workbench with fake backend
python scripts/dev_env.py --run-yaml case.yaml --auto-mesh
python -u scripts/run_all_tests.py --jobs 4           # unit + fake-integration layers
```

`auto` never resolves to fake; without ANSYS it still returns `need_install`.
Simulated runs are marked `simulated` / `backend=fake` in snapshots, results,
reports, run history, workbench and job-progress records, and use isolated
`.tmp/` data paths by default. The fake backend verifies orchestration and
data contracts only, not numerical accuracy. See
[docs/开发环境_无ANSYS.md](docs/开发环境_无ANSYS.md) for the full guide, scenario
matrix, real-Fluent release smoke checklist and CI layers.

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
| `.github/` | Issue/PR templates and a draft (not active) validation workflow |

## Development checks

```powershell
.\.venv\Scripts\python.exe -u scripts\run_all_tests.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

The offline test runner executes the bundled `tests/test_*.py` scripts in
parallel and writes a machine-readable record under `output/` (ignored by Git).
Tests declare `# layer: unit|fake-integration|real-solver`; the default run
executes `unit + fake-integration`, and scripts may exit with code 77 to record
an explicit skip (missing optional dependency or real solver package). Some
tests are opt-in slow tests or need optional packages/local solver fixtures;
they skip when those prerequisites are absent. No test in this repository starts
a solver without an explicit opt-in. See
[docs/开发环境_无ANSYS.md](docs/开发环境_无ANSYS.md) for fake-backend development
and real-solver contract checks.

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
