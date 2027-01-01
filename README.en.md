# CFDAutoPipe

[English](README.en.md) | [简体中文](README.md)

**CFDAutoPipe is a deterministic local CFD evidence-recording and workflow platform (toolkit): a local execution, approval, evidence and read-only workbench layer for Fluent/STAR.** It keeps read-only analysis, dry-run planning, per-run consent, result readback, traceable reports and a read-only workbench in one deterministic core. External assistants (currently DSH) connect through MCP.

It **does not generate general-purpose cases, does not embed an LLM/AI model, and is not a solver replacement**; it is **not** a general multiphysics platform. It is for users who already have a local **Ansys Fluent** or **Siemens STAR-CCM+** installation and commercial licence. **There is currently no validation-grade result**; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).

## Who it is for / not for

| Suitable for | Not suitable for |
|---|---|
| Users who run a single Fluent or restricted STAR-CCM+ case and want configuration checks, approvals, readback, results and reports recorded | Replacing Fluent/STAR-CCM+ or running arbitrary geometry/mesh/physics fully automatically |
| Engineering/research users who need a read-only workbench, project status, research-asset index and local evidence chain | A general multiphysics platform (arbitrary multiphase, combustion, radiation, structures, electromagnetics, etc.) |
| Users without ANSYS who want to debug CLI/API/MCP, run offline tests or try the fake backend | Running real cases without a commercial solver licence |
| Researchers checking the published knowledge cards, field slices, reports and GCI tool limits | Validation-grade, statistically converged sign-off or formal three-grid GCI conclusions |

## Quick start in 5 minutes

### 1. Install (no solver is launched)

On Windows, from the repository root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

On macOS/Linux use `bash install.sh`; prerequisites, manual installation and troubleshooting are in [INSTALL.en.md](INSTALL.en.md) ([简体中文](INSTALL.md)). The installer only installs the Python package/dependencies and runs offline checks; it does not start Fluent/STAR, configure licences or approve runs.

### 2. Offline walkthrough (no ANSYS)

```powershell
# Read-only detection, dry-run plan and knowledge-library validation
.\.venv\Scripts\python.exe -m cfdautopipe detect
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples/pipe_flow.yaml
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

`examples/pipe_flow.yaml` expects a user-supplied CAD file; see the [offline quickstart](docs/tutorials/quickstart_offline_workflow.en.md) ([简体中文](docs/tutorials/quickstart_offline_workflow.md)).

### 3. Current main workbench and the older prototype (try the older prototype without ANSYS)

The current main workbench is the **DSH read-only workbench** (host plus the public read-only UI adapter `integrations/dsh/cfd-workbench-public/`): five tabs with the Plan B research/validation asset card, current KB vs historical-map distinction, the separate historical ANSR section and a read-only artifact index. It never starts or controls a solver and is read-only apart from the user-confirmed focus-metrics action.

`webui/` is the **older NiceGUI workbench prototype (`legacy`; retained for backup/feature comparison, not the current main workbench)**. Without ANSYS it can be tried with the fake backend:

```powershell
.\.venv\Scripts\python.exe scripts\dev_env.py --webui
```

This starts the older prototype with the fake backend; open the address printed by the command. Its historical editing/CLI-subprocess execution capabilities remain under the original code and limits; do not treat it as the current DSH read-only workbench safety boundary. The fake backend verifies orchestration and data contracts only, not numerical accuracy. See [development without ANSYS](docs/开发环境_无ANSYS.md) and the [public workbench UI README](integrations/dsh/cfd-workbench-public/README.en.md).

### 4. Real solving

Real meshing/solving requires a locally licensed commercial solver and explicit per-run user approval bound to that YAML/effective config/output directory/budget (`approve-run` plus `run --approval-file`, or an equivalent explicit approval). This page does not provide a one-line real-solver command; read [INSTALL.en.md](INSTALL.en.md), the example YAML comments and the relevant driver documentation first.

## Core capabilities

- **Deterministic validation and planning**: configuration/physics-rule checks, dry-run, runtime estimation, offline batch planning and read-only case inspection; explicit capability/limit queries are available offline (MCP: 15 tools and 4 read-only guide resources).
- **Per-run approval**: CLI, service, MCP, batch and WebUI real runs require an approval record and fail closed when it is missing, tampered with, expired or mismatched. Approval is caller-declared consent, not authentication.
- **Fluent / restricted STAR-CCM+ execution**: single-case, single-phase paths are the core; supported and unsupported items for Fluent and the STAR-CCM+ 2306 restricted subset are explicit, and unsupported items are rejected rather than run silently.
- **Readback, results and reports**: run snapshots, structured results, read-only case inspection; reports export as Markdown / DOCX with a source-evidence (EV) appendix.
- **Verified-EV report citations**: `cfdautopipe/report_evidence.py` reads only the knowledge base; both source and item must be `verified`, and file hashes/missing files fail closed. No match is stated explicitly, never fabricated, and no absolute paths are emitted. Since v1.7.7 both the new report path and the earlier `cfdautopipe.report` path include the appendix by default; disable with `--no-evidence` or `include_evidence=False`. EV is source evidence and never changes the verdict or upgrades validation grade.
- **Terminal field slices**: Fluent 2D (one XY plane) / 3D (three orthogonal mid-planes) are on by default; STAR-CCM+ 3D steady exports three orthogonal mid-planes read-only after `run.succeed()`. All are terminal/backfill exports, not live during solving; 2D STAR is offline-parameter-tested only, and missing/not-sampled states are explicit with no placeholder image.
- **Read-only workbench and Plan B**: the current main workbench is the DSH read-only workbench with five tabs (run progress, validation archive, knowledge/preflight, knowledge map, artifacts/environment); `GET /api/research` serves a read-only research-asset catalog with only `not_validated` / `diagnostic_only` / `not_signoff_gci` grades (never `validation_passed`). Research cards, the separate historical ANSR section, current KB vs historical map and the read-only artifact index are described in [Research assets and evidence citations](docs/research_assets_and_evidence_citations.md); `webui/` is the older NiceGUI prototype (`legacy`).
- **Knowledge, reports and utilities**: the public knowledge base has **8 problem cards / 10 recipe cards / 44 verified evidence items** (0 reviewed/0 verified); the GCI offline tool computes discretisation error only and is not a validation/sign-off tool; presets, run lifecycle, read-only inspection, batch planning, document templates and read-only demos are included.

## Trust boundary and validation status (current v1.7.7)

- **Current version: v1.7.7.** Public release/test/version records are in the [2027-01-01 project status](docs/project_status_20270101.md) and [release index](docs/releases/README.md). Full historical versions, hashes, audit notes and old test records are preserved in the archived full README under `docs/releases/`.
- **Positioning and next mainline**: it does not generate general-purpose cases, does not embed an LLM/AI model, and is not a solver replacement; it is a local execution, approval, evidence and read-only workbench layer for Fluent/STAR, with external assistants connected through MCP. **There is currently no validation-grade result; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).**
- **No validation-grade case and no formal/signed-off GCI are claimed.** The three-grid Bull study did not strictly converge on all three grids and is only a caveated post-processing estimate; NACA 0012 R3 did not produce a formal GCI (R2 was strictly converged but non-asymptotic); 2.2% is only the 2D backward-facing-step example in Celik et al., not a universal threshold.
- **VOF and STAR URANS are isolated research prototypes, not product features.** VOF pilot top-backflow/startup-pulse issues improved, but CDx is still rising and the free surface passes the probe; it is not statistically converged. STAR URANS at 40 s has no periodic shedding but remains an asymmetric near-steady solution and is not statistically stationary. Fluent multiphase/VOF compute is still rejected by validation; STAR 2D/transient/multiphase are not product features.
- **Commercial solver dependency**: real Fluent/STAR-CCM+ runs require a local commercial licence; this repository ships no solver, licence or real commercial case output. The fake backend and offline tests verify orchestration/data contracts, not physical accuracy.
- **Offline tests vs real solver**: the public v1.7.7 local record is **188 collected / 187 passed / 1 explicit skip / 0 failed / 0 timed out, 86.6 s** (2027-01-01 18:39:30; `test_real_solver_contract.py` did not select the real-solver layer). Public proof is isolated/offline only; no real-solver or real-DSH re-verification is claimed, and tests/planning never launch a solver automatically.
- **Public knowledge base remains 8/10/44**; the internal historical knowledge map v0.1.3 (14 sources/104 EV/6 questions/8 recipes) is an old snapshot, not regenerated and not a current count.
- A complete boundary list and a three-minute orientation are in [Current capabilities and limits](docs/current_capabilities_and_limits.md) (Chinese page with English summary).

## Demo in 30 seconds

![Animated real Re=100 cylinder run record (not validation-grade)](docs/images/cylinder_re100_evidence.gif)

*A real recorded example: single-mesh 2D laminar cylinder at Re=100; the run is `not_converged` and is only preliminary/engineering evidence, not validation-grade. Provenance and hashes: [image index](docs/images/README.md).*

![Public read-only workbench UI animation (QA sample data, not solver results)](docs/images/workbench_public_ui_qa.gif)

*Public read-only workbench QA sample (not solver results): hover help, formula typesetting and dark theme; the five tabs are run progress, validation archive, knowledge/preflight, knowledge map, and artifacts/environment. Image provenance and test boundaries: [image index](docs/images/README.md).*

## Documentation map

| What you need | Start here |
|---|---|
| What can/cannot be done today | [Current capabilities and limits](docs/current_capabilities_and_limits.md); [status index](docs/status/README.md) |
| Current version, release and full history | [2027-01-01 project status](docs/project_status_20270101.md); [release index](docs/releases/README.md); [full historical README (Chinese)](docs/releases/README_FULL_v1.7.7.md) / [English](docs/releases/README_FULL.en.md) |
| Plan B, research assets and report EV | [Research assets and evidence citations](docs/research_assets_and_evidence_citations.md) |
| Field slices, STAR driver and readback | [Default field slices](docs/默认场切片_FieldSlices.md) (Chinese); [STAR-CCM+ generic driver](docs/STARCCM_Generic_Driver.md) (Chinese); [read-only case inspection](docs/只读案例信息读回_MVP.md) (Chinese) |
| GCI and individual research lines | [GCI method and current status](docs/gci_method_celik2008.md); [Bull three-grid](docs/gci_bull2013_three_grid_study.md); [NACA 0012 R3](docs/naca0012_r3_status.md); [VOF pilot](docs/vof_pilot_status.md); [STAR URANS pilot](docs/star_urans_pilot_status.md) |
| Install, offline workflow and STAR planning | [INSTALL.en.md](INSTALL.en.md); [offline quickstart](docs/tutorials/quickstart_offline_workflow.en.md); [STAR-CCM+ 2306 adapter plan](docs/STARCCM_2306_ADAPTER_PLAN.en.md) |
| External replication and positioning | [External replication guide](docs/external_replication_guide.md); [reproduction report issue form](.github/ISSUE_TEMPLATE/reproduction_report.yml); [differentiation vs vendor MCP and academic tools](docs/differentiation_vs_vendor_mcp.md) |
| Contributing, updating and security | [contributing guide](docs/CONTRIBUTING_GUIDE.en.md); [safe updating](docs/UPDATING.en.md); [security policy](SECURITY.en.md); [V&V methodology notes](docs/CFD_VV_METHODOLOGY.md) |

> The complete old README (all version numbers, hashes, audit history, old test records and research conclusions) is preserved in [docs/releases/README_FULL_v1.7.7.md](docs/releases/README_FULL_v1.7.7.md) and [docs/releases/README_FULL.en.md](docs/releases/README_FULL.en.md), with only relative links corrected. Historical records remain as written; current status is defined by this page, the capability page and the latest status index.

## Licence, citation and contributing

- **Code and scripts**: GPL-3.0-or-later (see [LICENSE](LICENSE)); **community cards, documentation and report/paper templates**: CC-BY-4.0 unless otherwise stated (attribution: *CFDAutoPipe contributors, maintainer PolarisRen*), see [CONTENT_LICENSE.en.md](CONTENT_LICENSE.en.md).
- Citation metadata: [CITATION.cff](CITATION.cff); third-party notices: [THIRD_PARTY_NOTICES.en.md](THIRD_PARTY_NOTICES.en.md).
- Contributions of problems/recipes, documentation and bug reports are welcome. Read [CONTRIBUTING.en.md](CONTRIBUTING.en.md) first, do not upload restricted/private/personal material to issues or PRs, and report vulnerabilities privately as described in [SECURITY.en.md](SECURITY.en.md).
