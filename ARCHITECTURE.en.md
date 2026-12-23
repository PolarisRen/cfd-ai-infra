# CFDAutoPipe Architecture Overview

[English](ARCHITECTURE.en.md) | [简体中文](ARCHITECTURE.md)

> In one sentence: **CFDAutoPipe is a deterministic local CFD workflow, evidence and verification platform.**
> It is not a chat plugin, not a single WebUI, and not a DSH-only plugin.

This document explains the responsibility of each layer, the dependency direction and the extension boundaries, so contributors and users can decide "where a piece of code belongs and which path the entry point should take".

## 1. System context

```text
                          ┌─────────────────────────────────────────┐
                          │       User / external AI assistant      │
                          └───────┬───────────┬───────────┬─────────┘
                                  │           │           │
                    ┌─────────────▼──┐  ┌─────▼──────┐  ┌─▼──────────────┐
                    │ CLI / Python   │  │ MCP server │  │ Local WebUI    │
                    │ API            │  │            │  │ / optional host│
                    └─────────────┬──┘  └─────┬──────┘  └─┬──────────────┘
                                  │           │           │
                    ┌─────────────▼───────────▼───────────▼─────────────┐
                    │ Entry layer (thin): argument parsing / read-only  │
                    │ display / pre-call gate                           │
                    └────────────────────────┬──────────────────────────┘
                                             │ only through the unified front door
                    ┌────────────────────────▼──────────────────────────┐
                    │ Contract & planning: config validation, physics   │
                    │ rules, preflight, study/batch plans               │
                    └────────────────────────┬──────────────────────────┘
                                             │ explicit user approval + budget
                    ┌────────────────────────▼──────────────────────────┐
                    │ Managed execution: solver/mesh adapters, process  │
                    │ guard, timeout/cleanup                            │
                    └────────────────────────┬──────────────────────────┘
                                             │ atomic writes, keep failures
                    ┌────────────────────────▼──────────────────────────┐
                    │ Evidence & results: run snapshots, progress       │
                    │ events, force/residual/field probes, results      │
                    └────────────────────────┬──────────────────────────┘
                                             │ read-only
                    ┌────────────────────────▼──────────────────────────┐
                    │ Reporting & knowledge: Markdown/DOCX reports,     │
                    │ knowledge evidence, problems/recipes              │
                    └───────────────────────────────────────────────────┘
```

## 2. Design principles

1. **Deterministic core, thin interfaces**: CLI, MCP, WebUI and host adapters only handle input/display/invocation; they do not duplicate business rules.
2. **Explicit contracts**: configuration first passes `load_and_validate`, then preflight; unknown/unsupported items fail closed.
3. **Heavy computation requires approval**: real meshing/solving requires explicit user approval, a budget and a timeout; read-only/planning paths do not start a solver.
4. **Evidence first**: runs leave input hashes, configuration, progress, raw results and limitations; if something cannot be computed, fail explicitly instead of faking success.
5. **Replaceable interfaces**: DSH/other hosts are optional `integrations/` adapters and are not core dependencies.
6. **Knowledge is data, not executable code**: problem/recipe cards enter through schemas and validators, and their status must be truthful.

## 3. Layers and modules

| Layer | Main locations | Responsibilities | Must not do |
|---|---|---|---|
| Entry layer | `cfdautopipe/cli.py`, `mcp_server.py`, `webui/`, `integrations/` | Argument parsing, display, read-only/gated tools, pre-call gate | Assemble solve workflows itself, bypass validation, or fake approval |
| Contracts & planning | `config.py`, `validation.py`, `physics_rules.py`, `preflight.py`, `planner.py`, `study_plan.py`, `mesh_advisor.py`, `route_a_*`, `geometry_semantics.py` | Turn intent into reviewable studies/plans | Start heavy solving; guess defaults for uncertain fields |
| Managed execution | `service/execute.py`, `service/solve.py`, `batch_run.py`, `run_approval.py`, `drivers/`, `prime_mesh.py`, `fluent_mesh.py`, `procguard.py`, `runtime_lock.py` | Call PyFluent/Prime, etc. within approval/budget; isolate failures and clean up | Be bypassed by WebUI/adapters; silently retry or overwrite old evidence |
| Evidence & results | `run_snapshot.py`, `job_progress.py`, `run_progress.py`, `results.py`, `results_json.py`, `field_watch.py`, `history.py`, `runtime_estimate.py` | Run snapshots, events/progress, structured results, field probes, history statistics | Fabricate ETA, field values or convergence conclusions |
| Reporting & knowledge | `report*.py`, `kb.py`, `knowledge_service.py`, `problem_library.py`, `case_documents.py`, `case_library.py`, `knowledge/`, `templates/` | Traceable reports (Markdown/DOCX, Chinese/English), evidence/problem/recipe/document normalization | Knowledge cards do not execute; never write verified without verification; do not fabricate citations |

## 4. Entry boundaries

### 4.1 Python API

- Package: `cfdautopipe/`
- Typical front door: `cfdautopipe.config.load_and_validate` → `cfdautopipe.preflight.run_ready` → `cfdautopipe.service.execute`.
- Core modules do not depend on DSH, Node, React or any particular LLM.

### 4.2 CLI

- Entry point: `cfdautopipe = cfdautopipe.cli:main` (`pyproject.toml`).
- Typical commands: `detect`, `dry-run`, `run`, `approve-run`, `estimate-runtime`, `batch-run`, `report-export`.
- Read-only/offline by default; real runs require explicit arguments/approval and local licensing.

### 4.3 MCP server

- Entry point: `cfdautopipe-mcp = cfdautopipe.mcp_server:main`.
- Read-only/planning tools by default; heavy-compute tools are gated by `CFDAUTOPIPE_MCP_DISABLE_HEAVY` and per-call approval arguments.
- Contains no LLM service; it only exposes tools/resources/prompts to external assistants.

### 4.4 WebUI / workbench

- `webui/`: local NiceGUI workbench prototype; can view projects/artifacts, edit/validate YAML, and execute through a CLI subprocess under explicit actions (with process-termination/save guards).
- `cfdautopipe/workbench_api.py` + `integrations/dsh/cfd-workbench-public/`: read-only dashboard/host UI adapter for viewing progress, evidence, knowledge and artifacts.
- **The WebUI/adapter holds no independent business state**: state comes from files, events, the API or the canonical front door.

### 4.5 Host adapters

- Location: `integrations/`.
- Currently public: `integrations/dsh/cfd-workbench-public/` (DSH host UI adapter), which only calls read-only APIs/public interfaces.
- It is not the project core and not the only entry point for contributions; core installation, CLI, MCP and the local WebUI do not depend on it.

## 5. Key execution chain (safety and reproducibility)

```text
Intent / YAML / configuration
  → load_and_validate (the single canonical normalization entry)
  → preflight.run_ready / physics rules / capability checks
  → planning (planner / study_plan / batch record)
  → approval records (run_approval / batch approval; real heavy computation requires explicit user consent)
  → service.execute (budget, timeout, process guard, runtime lock)
  → run directory (never overwrite old evidence; input/config hashes)
  → job_progress / run_progress / results_json / field_history
  → reports (Markdown/DOCX, zh/en)
  → read-only display / knowledge citations
```

**Failure semantics**: non-convergence, missing artifacts, timeouts, environment/licence errors, cancellation and approval mismatches all keep an explicit state; "the workflow finished" must not be written as "validation passed".

## 6. Dependency direction and hard constraints

1. `cfdautopipe/` (core) must not require optional Ansys/MCP/report packages at module import time; heavy dependencies are imported lazily via extras.
2. `webui/` and `integrations/` must not bypass `load_and_validate`/`service.execute` to call a solver directly.
3. `knowledge/` and `templates/` are data/documentation; they are validated by `scripts/validate_problem_library.py` and carry no executable business logic.
4. Real heavy computation must go through approval/budget/process guard; read-only entry points must not trigger a solve.
5. Run artifacts only append new directories/new records; resuming must verify input/plan/config hashes.
6. Text files use LF (`.gitattributes`), keeping byte-exact tests consistent on Windows/Linux.

## 7. Knowledge base and community extensions

- Evidence: `knowledge/evidence/` (verified EV only, strict citations).
- Problems: `knowledge/problems/` (what: physical definition, geometry/boundaries/properties, target quantities, reference/acceptance, pitfalls).
- Recipes: `knowledge/recipes/` (how: solver/method/settings/evidence/limitations; one problem may have multiple recipes).
- Status: `proposed → draft → reviewed → verified → deprecated`; **verified requires reviewed_by/at + frozen evidence/case** and cannot be self-assessed.
- Contribution entry: GitHub Issue form → maintainer triage → PR/transcription → offline validation → domain review → merge/credit.
- Content licence: problem/recipe cards, documentation and report templates are **CC-BY-4.0**; code/scripts are **GPL-3.0-or-later**.

## 8. Known boundaries (as of 2026-12-23)

- The PyGeometry/PyPrimeMesh automatic domain-creation/meshing adapter is only a **planning-only** skeleton; real geometry/mesh/Fluent readback has not been executed and requires user approval.
- Live flow-field probes, batch execution and per-call approval/runtime estimation have completed offline/mock verification; real multi-case Fluent runs have not been executed.
- `approved_by` is a caller declaration, not SSO/certificate/cryptographic signing; currently it is not a hard gate of "absolutely impossible to run without approval".
- The core still keeps a few historical compatibility constants/messages; public UI, README and knowledge base have been cleaned up, and the redaction scan is not a blocker.
- Online API/Qwen4 switching, aerodynamic optimizers/DOE, independent review of NWPU templates, etc. remain future work.

## 9. Where to put new code

| What you are adding | Where it goes |
|---|---|
| New configuration fields/validation/physics rules | `cfdautopipe/config.py` / `validation.py` / `physics_rules.py` + tests |
| New solver/mesh adapter | `cfdautopipe/drivers/` or a standalone module, wired through `service.execute` |
| New CLI command | `cfdautopipe/cli.py`, reusing the existing front door |
| New MCP tool | `cfdautopipe/mcp_server.py`, read-only/gated by default, and update tool-contract tests |
| New WebUI view | `webui/` or public UI assets; must not hold business state |
| Host integration | `integrations/<host>/`; optional dependency, does not affect the core |
| New physics problem/recipe | `knowledge/problems/` / `knowledge/recipes/` + templates + validation |
| Documentation/report templates | `docs/` / `templates/` (CC-BY-4.0) |

## 10. Related documents

- [README.en.md](README.en.md) / [README.md](README.md)
- [CONTRIBUTING.md](CONTRIBUTING.md) (Chinese) / [CONTRIBUTING.en.md](CONTRIBUTING.en.md) (English)
- [docs/贡献指南_问题与解法.md](docs/贡献指南_问题与解法.md) (Chinese) / [docs/CONTRIBUTING_GUIDE.en.md](docs/CONTRIBUTING_GUIDE.en.md) (English)
- [docs/文档上传规范.md](docs/文档上传规范.md) (Chinese) / [docs/DOCUMENT_UPLOAD_SPEC.en.md](docs/DOCUMENT_UPLOAD_SPEC.en.md) (English)
- [docs/UPDATING.md](docs/UPDATING.md) (Chinese) / [docs/UPDATING.en.md](docs/UPDATING.en.md) (English)
- [docs/STARCCM_2306_ADAPTER_PLAN.en.md](docs/STARCCM_2306_ADAPTER_PLAN.en.md) (English) / [docs/STARCCM_2306_ADAPTER_PLAN.md](docs/STARCCM_2306_ADAPTER_PLAN.md) (Chinese)
