# STAR-CCM+ 2306 Adapter Baseline and Plan

**English** | [简体中文](STARCCM_2306_ADAPTER_PLAN.md)

> Status: P1 offline skeleton implemented (read-only detection, dry-run plan, deterministic fake backend); the offline part of P2 is also implemented (Java macro preview-only generator, offline output/log parser and contract tests). Real STAR-CCM+ 2306 execution, Java compilation/2306 API validation and real licence contracts remain unimplemented; no real STAR-CCM+ run or verification has been performed. The existing SUBOFF STAR-CCM+ recipe remains a `draft` method note without verified evidence.

## Baseline

- **Target solver baseline: Simcenter STAR-CCM+ 2306.**
- Environment probe on 2026-12-23 (Windows workstation): no `starccm+` executable on PATH, no common Siemens/CD-adapco installation directory found, and no STAR-CCM+/CD-adapco environment variable set. Four `.sim` files exist only as private project inputs and were not opened, converted, or run.
- Real STAR-CCM+ 2306 contract tests therefore require a separate licensed installation and explicit approval. Offline/mock development can proceed without it.

## Current repository status

- No STAR-CCM+ driver/backend in `cfdautopipe/`; the real solver path is Fluent/PyFluent, PyPrimeMesh and SpaceClaim.
- `.sim` files are currently read-only inventory inputs (`case_documents.py` marks automatic normalization as `pending_confirmation`); there is no binary parser or converter.
- `knowledge/recipes/cards/suboff-added-mass-3d-starccm-pmm.yaml` is a `draft` literature-method note; it is not an implemented or verified recipe.
- The `NGC13009` fake-backend branch (being reviewed/merged separately) provides a backend abstraction and mock solver scenarios that can host a STAR-CCM+ mock driver.

## Implemented P1 offline skeleton (2026-12-23)

- `cfdautopipe/starccm_adapter.py`: 2306 capability declaration (`capabilities()` / `STARCCM_2306_CAPABILITIES`, `adapter_stage=P1_offline_skeleton`, `real_execution=false`, `macro_generation=false`, `sim_file_parsing=false`).
- Read-only detection `detect_starccm()`: checks `STARCCM_HOME`, PATH and common Siemens/CD-adapco install roots, recognizes `starccm+` / `starccm+.bat` / `starccm+.exe`, and infers the version string (e.g. `2306`) from directory names and version sidecar files (`version.txt`, ...). Returns `not_installed` / `licence_unavailable` / `out_of_baseline` / `detected`. Detection does not launch the solver, run subprocesses or read licence files; output contains no install paths and no environment values (`key_reported=false`). `licence.status=configured_unverified` only means a licence environment variable is present, not that a licence is available; `real_execution_ready` is always `false` in P1.
- `build_dry_run_plan()`: lists inputs (case/mesh, optional YAML/geometry), a suggested Java macro output path with a comment-only preview (`generated=false`, not validated against the 2306 API), output directory, bounded budget (iterations/wall time/cores) and approval requirements; writes nothing and runs no solver.
- `FakeStarCCM2306Backend` / `run_starccm()`: deterministic fake backend with `steady_converge` (default) and `steady_diverge` scenarios; results carry `simulated=true`, `backend=fake`, `provenance.simulated=true`, `real_solver_invoked=false`, `solver_version=2306`. It is enabled only by an explicit backend argument (`fake`/`mock`/`starccm-fake`/`simulated`), `CFDAUTOPIPE_STARCCM_BACKEND=fake` or `CFDAUTOPIPE_STARCCM_FAKE=1`; `auto` never selects fake; missing install/licence or out-of-baseline versions return explicit non-simulated failure statuses; explicit `real` returns `real_backend_not_implemented` in P1. Generic Fluent fake/dev flags do not make STAR-CCM+ `auto` select fake.
- Read-only CLI: `python -m cfdautopipe starccm-probe [--json] [--mode all|detect|dry-run|fake] [--yaml case.yaml] [--output-dir DIR] [--max-iterations N] [--wall-time-s S] [--max-cores N]`; wrapper script `python scripts/starccm_probe.py ...` is equivalent. It only reports detect/dry-run/fake status; it does not start a solve or create the output directory.
- Offline tests: `tests/test_starccm_2306_adapter.py` (synthetic install directories, clean environment, no solver subprocess calls).
- Not yet done: MCP/API/public read-only UI exposure was not part of this change; `cfdautopipe/drivers/starccm.py`, real Java compilation/execution/log capture and `.sim` parsing are not implemented. The shared `solver_backend.py` (if merged later) is not wired into this module yet. The SUBOFF recipe stays `draft` with `validation_evidence: []`; no unverified evidence was added.

## P2 offline pieces implemented (2026-12-23, no STAR-CCM+ licence required)

- `cfdautopipe/starccm_macro.py`: builds a STAR-CCM+ 2306 Java macro **preview skeleton** (`build_macro_preview` / `preview_starccm_macro` / `generate_java_macro`) from a `load_sim` / `validate_config`-validated YAML/config and an optional P1 dry-run plan. Stage placeholders cover case/geometry import, boundaries, material, reference values, solver controls, monitors and output, with explicit `UNCONFIRMED_API_*` markers and API notes. It is pure string work: no disk writes, Java or solver calls. Strings are escaped for Java literals; invalid names/types/reference values/plan overrides fail closed. `execute()` deliberately throws `UnsupportedOperationException`, so this is **not a directly runnable real macro**; API calls still need recording/verification in the licensed 2306 environment.
- `cfdautopipe/starccm_output.py`: standard-library-only offline log parser (`parse_starccm_output` / `StarCCMOutputParser`). Parses version (2306 baseline), residual tables, monitors, total force/moment, drag/lift coefficients, convergence/non-convergence, timeout and licence/fatal errors; default regexes can be overridden with `patterns`. Empty input returns `status=empty`; unknown non-empty text returns an `empty/unknown_format` state (`strict=True` raises `UnknownStarCCMFormatError`); bad numbers, wrong residual column counts and conflicting units raise `StarCCMParseError`. It does not invent values, convert units, parse `.sim` or start a solver.
- `tests/test_starccm_p2_offline.py`: offline contract tests cover parameter validation/escaping/injection rejection/no real external calls, parser success/empty/unknown/bad data/unit conflicts/diagnostics/custom formats, `auto` never selecting fake, P1 detection/dry-run compatibility, and the recipe staying `draft`.
- Still unimplemented/blocked: `cfdautopipe/drivers/starccm.py`, real 2306 Java compilation and API contracts, real licence checks/launch/process cleanup, real stdout capture, evidence hashes, run records/approval/report/UI wiring. These require a licensed installation and explicit approval. The preview generator and parser are not real execution or validation evidence.

## Planned work

### P1 — Offline adapter skeleton (no STAR-CCM+ licence required)

1. [Core done] Add a `starccm` backend/driver contract and capability declaration (version baseline 2306); wiring into the shared `solver_backend.py` is left for the merge.
2. [Done] Implement read-only detection: `STARCCM_HOME` / known install locations / `starccm+` executable / version string; report `not_installed` or `licence_unavailable` explicitly without printing licence keys.
3. [Done] Add a dry-run plan for STAR-CCM+ 2306: inputs, suggested Java macro output (preview only), output directory, budget, approval requirement.
4. [Done] Add a deterministic fake STAR-CCM+ 2306 backend for development/tests. It must be explicitly opt-in; `auto` must never select it; all results must carry simulated provenance.
5. [Partial] CLI/script, offline tests and bilingual docs are done; MCP/API and public read-only UI status exposure are not wired yet.
6. [Done] Keep `.sim` files as read-only inventory; do not parse or redistribute proprietary binary files.

### P2 — Minimal real solver adapter (requires licensed STAR-CCM+ 2306)

1. [Not implemented; needs real environment] Implement `cfdautopipe/drivers/starccm.py` using a local 2306 installation and Java macro/headless batch invocation.
2. [Offline preview only] `cfdautopipe/starccm_macro.py` generates a minimal Java macro skeleton from a validated YAML/plan; real API mapping and 2306 compile/run still require a licensed environment.
3. [Offline parser only] `cfdautopipe/starccm_output.py` parses residuals, monitors, total force/moment, drag/lift coefficients and diagnostics from caller-supplied text; real stdout capture, result writing, snapshots and evidence hashes remain unimplemented.
4. [Not implemented] Integrate approval records, run records, timeout/process cleanup, reports and MCP/CLI/WebUI status.
5. Start with a **small steady external-flow case**; do not start with SUBOFF PMM/overset.

### P3 — SUBOFF PMM / overset (later)

- Prescribed PMM motion, overset/trimmed mesh, time-step/statistics windows, added-mass extraction.
- Requires a real 2306 case, reference frame/centre/units/sign convention confirmation, and domain review.
- Do not upgrade the knowledge card to `reviewed`/`verified` without independent evidence and frozen reproducible results.

## Contract and safety requirements

- `auto` never resolves to fake/mock; fake selection must be explicit (`CFDAUTOPIPE_SOLVER_BACKEND=fake` or a development flag).
- Simulated runs must be marked simulated in results, snapshots, reports and UI; never present them as real solver results.
- No licence keys, credentials, private absolute paths or proprietary `.sim` binaries in the public repository.
- Real solver contract tests are separate from normal offline CI and require a licensed machine/runner and explicit approval.
- Keep the baseline version 2306 explicit; record any other version as out-of-baseline and require separate verification.

## Verification checklist

- Offline: fake-backend tests, backend-resolution tests, dry-run/CLI/MCP/API tests, report/UI simulated-provenance checks. Adapter/CLI/fake and P2 offline macro/parser tests are currently covered; MCP/API/UI simulated-provenance display checks remain to be added once those surfaces expose the adapter.
- Real 2306 (when available): detect/version, launch/cleanup, minimal steady case, residual/monitor/force extraction, results/evidence/report, failure/timeout behaviour.
- Knowledge: only cite verified evidence; keep draft/proposed status until independent review.
