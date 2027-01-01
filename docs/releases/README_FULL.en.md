> **Archive note (2027-01-01):** this is the full v1.7.7 root README, including all version/hash/audit history and historical test records, moved to `docs/releases/` by the documentation-entry refactor. Facts and historical wording are unchanged; only relative links were corrected for the new location. Current entry: [root README](../../README.en.md), [current capabilities and limits](../current_capabilities_and_limits.md), and [status index](../status/README.md).
>
> **Historical-positioning note:** old slogans such as “evidence and verification platform” in the original are historical promotional wording and are superseded; the current positioning is “evidence-recording and workflow platform”. There is no validation-grade result yet; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).

# CFDAutoPipe

[English](../../README.en.md) | [简体中文](../../README.md)

**CFDAutoPipe is a deterministic local CFD workflow, evidence and verification platform: validation, planning, approvals, run records, structured results, report export, community problem/recipe libraries, and local WebUI/workbench entry points.**

CFDAutoPipe keeps the numerical workflow explicit: validate inputs, prepare a
reviewable plan, run heavy work only after the user explicitly approves it,
record what happened, and export traceable results. An external assistant can
coordinate the workflow through the MCP surface, while the core does not embed
an LLM or chat service.

## Demo in 30 seconds

![Animated tour of a real Re = 100 cylinder run: force history, primary two-cycle window, and its limits](../images/cylinder_re100_evidence.gif)

*Real recorded run (2D laminar cylinder at Re = 100, single mesh, single time step). The GIF only switches between two unmodified result figures and adds a limits card; it is not a new simulation. Provenance, hashes and full caveats: [docs/images/README.md](../images/README.md).*

The run completed to `t = 90 s`, but its continuity residual never fell below the `1e-5` criterion (final `7.8362e-4`; recorded state `not_converged`, quality status warning). It is **preliminary evidence, not validation-grade** — read the [force history](../images/cylinder_re100_force_history.png), [primary window](../images/cylinder_re100_primary_window.png) and [residual history](../images/cylinder_re100_residual_history.png) with that in mind. The two plots are the original figures from the recorded run; the limits card restates published caveats (one mesh, one time step, no grid-, time-step- or domain-independence study).

| In 30 seconds | Start here |
|---|---|
| **Install / quick start** | Windows: double-click `install.cmd`, or run `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`; macOS/Linux: `bash install.sh`. See [INSTALL.en.md](../../INSTALL.en.md) ([简体中文](../../INSTALL.md)). |
| **Try the offline workflow** | [Quickstart: offline workflow](../tutorials/quickstart_offline_workflow.en.md) ([简体中文](../tutorials/quickstart_offline_workflow.md)): install, `detect`, `dry-run`, knowledge-library validation, approval record, runtime estimate, offline batch planning and reading the Re = 100 results. Every command runs on a clean checkout and **never starts Fluent**. |
| **Check the evidence and limits** | [Figure provenance, statistics and SHA-256 values](../images/README.md) — including why this single-mesh run is not validation-grade. |
| **See the read-only UI** | [Public workbench UI animation](../images/workbench_public_ui_qa.gif) — hover help with typeset formulas, limitations and a dark theme (browser QA sample data, not solver results). See also the [tutorials index](../tutorials/README.md) and the [public UI README](../../integrations/dsh/cfd-workbench-public/README.en.md) for the independent Chinese/English switch and read-only display boundaries. |
| **Update or plan STAR-CCM+** | [Safe updating guide](../UPDATING.en.md) ([简体中文](../UPDATING.md)) and the [STAR-CCM+ 2306 offline adapter plan](../STARCCM_2306_ADAPTER_PLAN.en.md) ([简体中文](../STARCCM_2306_ADAPTER_PLAN.md)). |
| **Try the built-in STAR-CCM+ sphere case** | [Sphere config example](../../examples/starccm_sphere_3d.yaml) (`solver: starccm`, fixed 6,964-cell coarse mesh, engineering-path smoke only, not validation-grade; requires explicit user approval and a local licence). |
| **Read V&V methodology and read-only inspection** | [CFD V&V methodology references](../CFD_VV_METHODOLOGY.md) and the [read-only case inspection MVP](../只读案例信息读回_MVP.md) (Chinese). |
| **Read 2027-01-01 project and research status (not validation-grade)** | [Public project status](../project_status_20270101.md) (current v1.7.7; public `HEAD/main=02fab3c`; latest release tag `v1.7.6` annotated object `601cbdf` pointing to commit `b2418b1`; historical tags `v1.7.5` annotated object `8864500` pointing to commit `39eecc5`, `v1.7.4=4398591` and `v1.7.3=68ab52a`; 2027-01-01 18:39:30 public test record and 8/10/44 knowledge-base boundaries), [GCI method and current status](../gci_method_celik2008.md), [NACA 0012 R3 final status](../naca0012_r3_status.md), [2D VOF pilot status](../vof_pilot_status.md) and [STAR URANS pilot status](../star_urans_pilot_status.md) (Chinese). R3 did not establish a formal GCI; the 2027-01-01 VOF 500-step pilot fixed the top-backflow phase but CDx is still rising and the free surface passes the probe; STAR URANS at 40 s shows no periodic shedding but is still an asymmetric near-steady solution and not statistically stationary. v1.7.5 is a VOF terminal-field display patch (it adds no multiphase solve implementation or validation-grade claim); v1.7.6 adds a read-only research-asset catalog and report EV citations; v1.7.7 also enables verified-EV appendices for the earlier report path by default, without changing the validation boundary, and keeps public knowledge-base counts at 8/10/44; public v1.7.7 is verified with isolated/offline tests only, with no real-DSH re-verification claimed. |
| **v1.7.6–v1.7.7: research assets and evidence citations** | [Research assets and evidence citations](../research_assets_and_evidence_citations.md) (public-safe): read-only `GET /api/research` catalog and UI research/historical distinctions, verified-EV report citations with source-verified/hash-checked rules and explicit no-match behaviour (including the earlier report path in v1.7.7), single-source 110-module parity, and non-validation boundaries. |

> **Sharing the demo?** The figures and GIFs are CC-BY-4.0 (*CFDAutoPipe contributors, maintainer: PolarisRen*); keep the limits with them. The [promotion kit](../PROMOTION.en.md) ([简体中文](../PROMOTION.md)) has asset links, short/long post drafts and safe wording.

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
  inspection without starting a solver; the only controlled write is the user's
  explicit confirmation of focus metrics.
- **Optional host adapters** (`integrations/...`): for example
  `integrations/dsh/cfd-workbench-public/` is a DSH-host UI adapter only. It is
  not the whole project and does not define the core architecture.

It is not a chatbot, not a single WebUI, and not a DSH-only plugin. The core
does not embed an LLM or chat service; external assistants use the MCP/CLI/API
surfaces.

See [ARCHITECTURE.en.md](../../ARCHITECTURE.en.md) for the layer boundaries, dependency
direction, execution/approval/evidence chain and extension rules.

## What is included

- **Deterministic execution helpers** for configuration validation, planning,
  mesh/solver adapters, run snapshots, structured results and report export.
- **Calculation-settings presets** (`cfdautopipe/presets.py`, `presets/`,
  `examples/cylinder2d_re100_preset.yaml`): YAML-level `extends` resolves a
  recursive "base numerics -> scenario template -> case override" chain, with
  `null` deletion, strict field checks, per-leaf source tracking, deterministic
  resolved config/hash and `load_preset_sim`/`resolve_preset_file`/
  `write_resolved_config` helpers. Ships `common_numerics`,
  `incomp_laminar_transient` and `comp_rans_steady`.
- **Managed run lifecycle** (`cfdautopipe/run_lifecycle.py`): custom scripts and
  PyFluent runners can reuse the project run directory, `run.json`/result
  records, automatic registry entry, job-progress store (stages, heartbeat,
  residual/force samples and bounded log tail) and read-only workbench views;
  `wrap_runner` wraps existing runners and `run_approval` consent stays a
  caller responsibility before launch.
- **Transient iteration guard** (`cfdautopipe/transient_guard.py` and
  `tools.iterate`): a transient time advance must call
  `dual_time_iterate(N, n)` via `time_steps=N`; mistaking `iterate(n)` for
  physical time advancement fails in preflight with a clear error, while an
  explicit `intent="inner_only"` is audited with a warning. Steady calls keep
  `iterate(n)`. Provides clock readback/recording and guard snapshots.
- **Read-only case inspection** (`cfdautopipe/case_inspect.py`, CLI
  `inspect-case`): reads Fluent `.cas.h5/.msh.h5/.dat.h5`, STAR-CCM+ `.sim`,
  project run directories, STL/STEP/SpaceClaim `.scdocx` and Gmsh ASCII v2
  `.msh` into unified `cfdautopipe.case_inspection.v1` JSON (`null` plus reason
  in `missing_fields`), hashes before/after, and never saves, initializes or
  iterates. `--app` is an explicit opt-in for live read-only reopening; static
  mode needs no licence. See
  [docs/只读案例信息读回_MVP.md](../只读案例信息读回_MVP.md) (Chinese).
- **Offline mesh-size budgeting** (`cfdautopipe/mesh_budget.py`): order-of-magnitude
  cell/memory/runtime estimates from Reynolds/physical/geometry/ boundary-layer
  inputs, with assumptions, missing inputs and limits reported; never launches
  a mesher or solver.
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
- **Current knowledge seeds**: **8 problem cards / 10 recipe cards** (all
  `draft` / `proposed` / `diagnostic_only`; 0 `reviewed`, 0 `verified`) with
  **44 verified evidence IDs**. New cards cover a 2D NACA 0012 high-Re RANS
  benchmark and diagnostic workflow, plus 3D thin-span cylinder mesh quality
  and a Poly-Hexcore watertight workflow (internal mesh trials only, not
  validation-grade).
- **CFD analysis assistant Skill** ([integrations/cfd-skill/SKILL.md](../../integrations/cfd-skill/SKILL.md)):
  asks clarifying plain-language questions first, explains limits, requires the
  **user to choose the focus metrics** (the assistant must not select or write
  them without confirmation), requires explicit user confirmation before heavy
  work, and documents the STAR-CCM+ built-in sphere user entry and its limits.
- **Document normalization and templates** (`cfdautopipe/case_documents.py`,
  `templates/documents/`) for read-only classification, safe naming, metadata
  extraction and manifest validation. No Office/browser/solver is started.
- **Read-only batch progress** (`cfdautopipe/batch_progress.py`, `/api/batches`,
  MCP `get_batch_progress`): projects existing batch records/states without
  local paths, messages or approval identities; it never starts, resumes or
  approves a batch.
- **Safe updater** (`update.ps1` / `update.cmd` / `update.sh`,
  `scripts/update_cfdautopipe.py`): checks published versions and updates a
  clean clone only after explicit confirmation; see
  [docs/UPDATING.en.md](../UPDATING.en.md).
- **STAR-CCM+ 2306 adapter and built-in sphere entry**: the offline adapter
  (`cfdautopipe/starccm_adapter.py`, `starccm_macro.py`, `starccm_output.py`,
  `starccm-probe`) provides read-only detection, dry-run plans and an explicit
  fake backend; P2 offline pieces add a Java-macro preview-only generator and an
  offline log parser. The new **built-in external-sphere user entry**
  (`cfdautopipe/starccm_sphere.py`, `examples/starccm_sphere_3d.yaml`,
  `cfdautopipe/starccm_assets/`, `solver: starccm`) provides a fixed
  1.5 x 0.8 x 0.8 m duct minus an r = 0.1 m sphere, 3D steady SST k-omega,
  6,964-cell coarse-mesh workflow: before approval it returns
  `approval_required` plus plan/preflight and starts nothing; after explicit
  user approval it records the run via `run_lifecycle`, streams live progress
  and reads back `.sim` reports plus residual/force history. It is a fixed
  template **engineering-path smoke/experience, not validation-grade CFD**, and
  does not support arbitrary geometry/SUBOFF/PMM. See
  [docs/STARCCM_2306_ADAPTER_PLAN.en.md](../STARCCM_2306_ADAPTER_PLAN.en.md).
  Using a real STAR-CCM+ installation additionally requires a local install
  with `CFDAUTOPIPE_STARCCM_HOME` (or `STARCCM_HOME`) and the licence
  environment configured; no machine-specific path is baked into this
  repository.
- **Optional saturation statistics in reports** (`cfdautopipe/report_saturation.py`):
  transcribes existing transient saturation statistics/evidence into reports,
  leaves missing values as `NOT_RUN`, and does not recompute statistics or
  certify validation.
- **Mesh-generation skill** ([skills/mesh_generation/SKILL.en.md](../../skills/mesh_generation/SKILL.en.md), [简体中文](../../skills/mesh_generation/SKILL.md)): external/internal fluid-domain choice, curvature capture, boundary layers, BOI and quality gates; pairs with the mesh-expert rules and `mesh_advisor`/`prime_mesh`.
- **Offline tests and small examples** that do not require a running Fluent
  session.
- **Mandatory per-run approval (v1.7.0)**: real runs through CLI `run`/`demo`,
  the service layer, MCP `run_case`, batch execution and WebUI fail closed
  without a valid per-run approval (`approve=True` + `approved_by`, or an
  `approval_file` bound to the YAML/effective config/budget); they return
  `approval_required` / `approval_rejected` / `approval_record_failed` and
  start no solver, write no run log/result and register no run. WebUI shows a
  confirmation dialog with the case/solver/budget summary and creates the
  approval file only after the user confirms. `dry-run` / read-only planning
  and the offline demo need no approval; the STAR-CCM+ entry keeps its own
  plan/preflight-first gate.
- **Default terminal velocity/pressure field slices (v1.7.0)**:
  `cfdautopipe/field_slices.py` and `results.field_slices` are enabled by
  default (`enabled: false` opts out). A 2D case samples one full XY plane; a
  3D case samples three orthogonal mid-domain planes, exporting real terminal
  `velocity-magnitude` and `pressure` PNG/JSON artifacts into the run summary,
  progress projection and read-only `/api/jobs/<id>`. Missing data is reported
  honestly as `unavailable`/`partial` with reasons, never as a fabricated PNG
  or field. Older runs/paths without sampling report `not_sampled`; STAR-CCM+ runs can be exported/backfilled read-only at run end (v1.7.2+; generic/auto hook), while disabled/readback/failed cases report explicit `not_sampled`/`unavailable` reasons; a run with no terminal record is not shown as a placeholder image (v1.7.4 help copy).
  See [FieldSlices doc](../默认场切片_FieldSlices.md) (Chinese).
- **User-confirmed focus metrics (v1.7.0)**: 22 registered metrics (including
  `lift_to_drag`, `reattachment_length_ratio`, `max_mach`, `shock_position_xc`);
  unconfigured jobs are labelled "system placeholder metrics (not confirmed by
  user)". The panel loads `GET /api/job_focus/options`, starts with nothing
  selected, and only on explicit confirmation sends `POST /api/job_focus`
  (1-4 unique ids) to atomically update local `job_focus.json`. That endpoint
  is the sole controlled write: loopback only, strict JSON field allowlist,
  allowed-origin and CSRF checks; no run/write/other POST endpoints are exposed.
- **STAR-CCM+ generic driver phase 1 (v1.7.0)**:
  `cfdautopipe/starccm_generic.py` plus config-driven
  `StarCCMGenericMacro.java` / `StarCCMGenericReadbackMacro.java` cover a
  restricted configured subset of geometry/boundaries/mesh/physics (sphere and
  self-built thin cylinder examples), reusing approval, lifecycle and readback
  checks. `examples/starccm_generic_sphere.yaml` and
  `examples/starccm_generic_cylinder.yaml` support offline `dry-run` / `plan`.
  This is engineering-path smoke only (not converged, not validation-grade);
  real runs still need local STAR-CCM+ 2306, a licence environment and user
  approval. The previous `starccm_sphere` route is unchanged. See
  [STAR-CCM+ generic driver doc](../STARCCM_Generic_Driver.md) (Chinese).
- **Public read-only workbench UI refresh**: plain-language onboarding per
  read-only tab with collapsible technical FAQ, Fluent / STAR-CCM+ filter
  tabs, three-part job titles (physical problem-project-specific), STAR-CCM+
  residual-key monitors, default page size 50, default field-slice panel and
  focus-metric confirmation UI. The page is read-only except the confirmed
  focus write and contains no internal ARL pages/data.
- **v1.7.1 workbench narrow-container and interaction fixes**: the public UI follows the actual container width (`ResizeObserver`), not only the browser window: below 1280px the right help rail collapses into a top-bar "Help / ?" drawer (fixed, scrollable, with backdrop, Escape/close, keeping Tab and left/right Alt locking); below 1500px detail uses one column, fixing charts squeezed to roughly 91px in a non-maximized real host. The focus panel is full width with no inner mini-scroll box, friendly names/units/descriptions instead of raw metric ids, and a sticky confirmation bar; nothing is preselected, at most four metrics are allowed, and cancel/Escape writes nothing. The newcomer overview is a collapsed one-line summary and the start bar is compact so existing Bull/RAE cards are visible on the first screen; entering detail scrolls to top and returning restores list scroll. Top-bar "Refresh everything" syncs global status, job list and current detail; `order=updated` breaks same-second ties by `finished_at` descending; Chinese goals are preferred with "Show original"; empty/error states use friendly copy without internal codes; STAR-CCM+ residuals `k` and `epsilon` have separate curves/legends and are no longer merged into `other`.
- **v1.7.1 old-job field-slice backfill and post-terminal projection**: the read-only module `cfdautopipe/field_slices_backfill.py` (`source=final_export_backfill`, `source_stage=final_result`, `realtime=false`, `live_step=false`) derives default 2D `xy_plane` PNG/bounded JSON/audit manifest only from final exported CSVs of already-finished runs, then atomically appends one `field_slices` progress event; it starts no solver, leaves old results/CSVs/event bytes untouched and never touches the focus ledger. `job_progress.project_job_detail` lets a post-`job_finished` slice event update only the latest metric without changing terminal `status/outcome/finished_at`; the API exposes only allowlisted relative names/hashes/counts/derivation, never absolute paths or full grids. PNGs carry `[final export backfill]`, and colorbar right padding is fixed so scientific-notation labels are not clipped. Restart a long-running API process once to load the new projection logic. See the [FieldSlices doc](../默认场切片_FieldSlices.md) (Chinese).
- **v1.7.1 focus-metric definitions and literature wording**: new public-safe [docs/focus_metrics_definitions.md](../focus_metrics_definitions.md) documents `reattachment_length_ratio` (RL/h), `lift_to_drag` (L/D), `max_mach`, `shock_position_xc` plus common residual/force-coefficient definitions, formulas, units, sources and limits, mirrored in `note_zh`/`note_en` in `cfdautopipe/job_focus.py`. RL/h distinguishes this implementation's tau_w shear zero crossing from Bull (2013) DOI 10.25560/11050 §4.6.2.1's 0.01h velocity zero crossing; Celik et al. (2008)'s 2.2% is only that paper's 2D backward-facing-step example, explicitly excluding modelling error and not a universal threshold; Spalart & Allmaras (1994)'s RAE2822 Case 6/10 discussion is model/steady-state context only. The RAE2822 reference Cp is third-party redistributed wind-tunnel data, not first-hand experiment by this repository; this adds no validation-level conclusions, knowledge-base evidence or raw PDF/data files.
- **v1.7.2 STAR-CCM+ terminal real field slices and automatic export**: new `cfdautopipe/starccm_field_slices.py`, read-only macro `starccm_assets/field_slices/macros/StarCCMFieldSlicesMacro.java` and `tests/test_starccm_field_slices.py` (10 tests) re-open an existing solved `.sim` read-only, create planes with `PartManager.createPlaneSection()` and export real `Velocity Magnitude`/`Pressure` via `XyzInternalTable`, then reuse the `field_slices` renderer to write PNG/bounded JSON and atomically append a `field_slices` event (`source=starccm_final_export_backfill`, `source_stage=final_result`, `driver=starccm`, `realtime=false`, `live_step=false`). No solve, no `saveState`, no modification of `.sim`/old results; timeout/missing manifest/source change/unsafe paths fail closed. `starccm_generic.py` and `starccm_sphere.py` call `auto_backfill_after_run` after `run.succeed()` (uses `results.field_slices`, disabled by `enabled:false` or `CFDAUTOPIPE_STARCCM_AUTO_FIELD_SLICES=0`; failure only appends an `unavailable` marker + `STARCCM_FIELD_SLICES_AUTO_FAILED` warning and never changes run success; readback-only exports nothing). Old runs can use `python -m cfdautopipe.starccm_field_slices backfill`. The public repository ships no real `.sim`/CSV/PNG/run IDs or local STAR install path; real export/auto hook still requires a local STAR-CCM+ 2306 and licence, and is only an engineering smoke terminal field overview, not convergence or validation-grade evidence. See [FieldSlices doc](../默认场切片_FieldSlices.md) §5.4 (Chinese).
- **v1.7.2 old-Fluent slice backfill lineage**: optional `run_artifacts` in `field_slices_backfill.py` records read-only lineage for old Fluent runs (including NACA 0012-style configs): relative names/roles/bytes/SHA-256 and `used_for_derivation=false` for case/data/result/run-summary artifacts; values come only from final exported CSVs, case/data are never parsed, and old runs are untouched. API output is allowlisted by `job_progress._clean_slice_provenance` (relative names/hashes/bytes only, never absolute paths or full grids; covered by `test_field_slices_backfill.py` with synthetic files).
- **Offline GCI calculator and literature scope (2026-12-27)**: new `cfdautopipe/gci.py` plus synthetic `tests/test_gci.py` (5 tests) implement Celik et al. (2008), DOI 10.1115/1.2960953: representative cell/face-based spacing, three-grid apparent order with fixed-point iteration, Richardson extrapolation, GCI and safety-factor rules; zero changes, oscillatory/non-asymptotic and invalid inputs fail loudly; output explicitly excludes modelling/experimental uncertainty. Public-safe notes: [GCI method and current status](../gci_method_celik2008.md) (Chinese). A **Bull 2013 2D BFS three-grid study** was added (9,571/32,568/56,978 quads; RL/h=7.0727/6.2989/6.2185; p=3.0685, Fs=3, GCI_fine≈2.854%; **all three grids `converged=false`, coarse QoI unstable, observed order far from nominal second order, so not validation-grade / not a passed GCI**): [Bull three-grid GCI study](../gci_bull2013_three_grid_study.md) (Chinese). The paper's 2.2% is only its 2D backward-facing-step example, excludes modelling error and is not a universal threshold. No knowledge-base evidence or validation claim is added.
- **v1.7.2 mandatory approval on low-level solver primitives**: direct calls to `service/solve.py` `run_fluent_plan` and `run_fluent_real` now require a valid `approval` record or `approval_file` bound to the current config; missing/forged/out-of-scope/replayed approvals return structured `approval_required`/`approval_rejected` with zero side effects before creating output directories, launching a solver, writing progress or snapshots. `service.execute` mints a single-call internal token inside its runtime lock and revokes it immediately after; the public fake-backend path is preserved and MCP/CLI gates are unchanged. Covered by updated public tests including `test_run_approval.py` (12 tests), `test_a3_step_stream.py`, `test_solve_gate.py`, `test_run_snapshot.py`, `test_residual_source.py`, `test_transient_driver.py`, `test_viscous_wiring.py`, `test_field_slices.py`, `test_field_watch_live.py` and `test_generic_run_progress.py`.
- **v1.7.2 AFTER-02 copy and help-drawer accessibility**: the public UI normalises internal test terms `smoke`/`smoke test` in goals/summaries to "短跑检查 / short-run check" while keeping the original visible via "Show original" (never hiding/overwriting the raw field); opening the narrow help drawer focuses the help title `H2` / "about" guide content instead of the close button, links the drawer via `aria-labelledby`, allows Tab to the real close/back button, and Escape closes/restores focus to the "Help / ?" button. Full-width focus panel/friendly option metadata/sticky actions and drawer/detail/refresh behaviour are covered by `tests/test_ui_feedback.py` (4 tests; the v1.7.3 scenario grows to 27 headless-Edge checks).
- **v1.7.3 business-freshness ordering (V172-01)**: default/`order=updated` job ordering now puts **active/running (`pending_approval`/`queued`/`running`) first by `updated_at` descending**; terminal `completed`/`completed_with_warnings`/`failed`/`cancelled` jobs sort **primarily by real `finished_at` descending**, falling back to `updated_at` only when `finished_at` is missing, with `started_at` as a stable secondary key and exact ties preserving input order. A backfill that only refreshes `updated_at`/provenance can no longer promote old jobs to the top; `workbench_api._job_order_key` and public `client.js` `sortJobsForDisplay` implement the same rule; the sort dropdown reads "最近结束" / "Recently finished" while the option value stays `updated` for URL/old-state compatibility.
- **v1.7.3 help-drawer about guard (V172-02)**: opening the narrow help drawer now unconditionally calls `setHelpRef({id:'about'})` in `toggleHelpDrawer`, independent of any `helpRef` left by prior hover/focus. During the roughly 90 ms/first-frame opening transition, `focusin`/`pointerover` events from that same transition are ignored so the title is not overwritten by a real control (such as the close button); after the transition normal hover/focus switches to concrete entries again. Alt locking and close/Escape focus restoration are preserved. `tests/test_ui_feedback.py` grows to 27 headless-Edge checks (prior hover elsewhere then open still shows about; transition events do not overwrite; later hover works; Tab/focus restore).
- **v1.7.3 STAR near-zero plane label (V172-03)**: public `fieldSlicePlaneLabel` renders a plane position with `abs(position) < 1e-9` as `0` while keeping the unit (`法向 Z=0 m`), avoiding STAR floating-point normal-coordinate noise such as `e-17`/`-0.0000`; genuine small coordinates such as `0.0001`/`0.001`, raw API data and full grids are unchanged. Node assertions in `test_ui_feedback.py` cover zero/near-zero/small coordinates, and `test_field_focus_ui.py` adds a synthetic near-zero plane rendering assertion.

- **v1.7.4 P0 fail-closed physics validation**: `_iter_fluid` in `cfdautopipe/validation.py` now emits ERROR `fluid.radiation` for `fluid.radiation=True` or `fluid.radiation_model != none`, ERROR `fluid.multiphase` for a multiphase value other than `none`/empty, and ERROR `fluid.acoustics_fwh` for `fluid.acoustics_fwh=True`. Data-driven enum warnings and the existing `radiation_none` notice are retained; VOF/Eulerian, radiation and FWH are not implemented in the Fluent execution chain, so validation no longer treats them as harmless notes and unsupported physics cannot pass validation or run silently.
- **v1.7.4 previous STAR sphere template preflight fail-closed**: `starccm_sphere.preflight` now rejects `fluid.multiphase != none`, `fluid.gravity_enabled=True`, `fluid.radiation=True` or `radiation_model != none`, and `fluid.acoustics_fwh=True` after the energy check (Chinese error text; the template is fixed single-phase steady SST). On preflight failure `run_case` returns `preflight_failed` with `heavy_started=false`, registers no run and starts no solver. The public tree keeps `_KNOWN_INSTALLS=()` and the offline fake launcher/licence test adaptation; no private install path is included.
- **v1.7.4 STAR field-slice help copy**: public `client.js` updates `fieldSlicesNotSampled`/`fieldSlicesStarNotWired` and the STAR field-slice help body (Chinese/English), removing the old "STAR 尚未接入/not wired yet" wording. Copy now says older runs need an explicit backfill and new runs export read-only at run end (not live during solve), with no placeholder image when no record exists; logic is unchanged in this copy update.
- **v1.7.4 docs/release-governance record**: new public-safe [public project status](../project_status_20270101.md) linked from README records the v1.7.4 release state, the historical release tag `v1.7.3=68ab52a`, baseline `main=a44ba88`, evidence/product-scope boundaries, the public test timing and 8/10/44 knowledge-base counts; it contains no private paths, real run IDs, internal knowledge-base counts or validation-grade claims. `tests/test_validation_rewrite.py` (9 checks) and `tests/test_starccm_user_path.py` (10 checks) add fail-closed regressions for unimplemented physics; public client passes `node --check`.

- **v1.7.5 VOF water-volume-fraction variable support**: `WATCH_VARIABLES` in `cfdautopipe/field_watch.py` now includes `water-volume-fraction` (`unit=""`, `kind="direct"`, Fluent field `["phase-2-vof"]`), and `WATCH_VARIABLE_ALIASES` maps `vof`, `water-vof`, `phase-2-vof`, `volume-fraction-water` and `water-volume-fraction` to it. Both field-slice config normalization and field-watch probes accept these aliases. It is for read-only terminal export/backfill of isolated VOF research runs, **not added to the default single-phase slice variables**, and does not mean the product solver implements multiphase/VOF; public `validation.py` still rejects multiphase compute configurations.
- **v1.7.5 2D default field-slice interior-surface matching fix**: `cfdautopipe/field_slices.py` now matches a 2D default interior surface with `"interior" in name` (case-insensitive, still excluding the generated-surface prefix) instead of `startswith("interior")`, so Fluent 2D/VOF names such as `default_interior-*` (for example `default_interior-9` in non-public verification) are recognized; other sampling, binning, unit and default-variable logic is unchanged.
- **v1.7.5 VOF terminal-field-image verification and public boundary**: in non-public workbench real-machine verification (records/images are not distributed in this repository), two existing isolated VOF research jobs were read-only terminal-exported and the workbench could show real water-phase fraction α (`water-volume-fraction`, dimensionless), velocity-magnitude and pressure PNGs. Other old jobs can still use explicit backfill; jobs without a record, failed exports or unsampled jobs remain `not_sampled`/explicitly unavailable with no placeholder image. Public clients/tests use only synthetic VOF variable and surface-name fixtures; no real VOF scans, trajectories, images, run IDs, old cases or private counts are included, and the public proof is the public full suite measured below.
- **v1.7.5 tests**: `tests/test_field_slices.py` adds `test_vof_water_volume_fraction_variable_aliases` (covers `normalize_slice_config`, `normalize_watch_config` and `WATCH_VARIABLES` field `phase-2-vof`), 16 tests pass; `tests/test_field_watch_live.py` passes 10 tests. Public knowledge base remains **8 problem cards / 10 recipe cards / 44 evidence IDs**.

- **v1.7.6 Plan B: read-only research asset catalog**: `GET /api/research` is read-only (no compute/write, no recursive directory scanning, no path query parameter). The internal built-in catalog covers Bull/RAE/NACA/STAR/VOF/URANS and only uses `not_validated`, `diagnostic_only` and `not_signoff_gci`; `validation_passed` does not exist. An internal overlay not shipped in this repository can add real VOF job IDs and relative report assets; it is never shipped publicly. The public built-in catalog contains only public-safe summaries. The UI adds a "Research/validation assets" card at the top of the validation archive (non-green grades, limitations, field-slice coverage, local job links when available, report index), keeps earlier ANSR A below as "Historical validation archive", distinguishes current KB counts from the historical v0.1.3 map snapshot (14 sources/104 EV/6 questions/8 recipes, not regenerated), and adds a read-only research asset index to the artifacts/environment page. Five tabs, first screen, help and focus metrics remain; the public client is synchronized. See [Research assets and evidence citations](../research_assets_and_evidence_citations.md); public `tests/test_research_catalog.py` has 5 tests and the public headless-Edge workbench UI scenario passes 82 checks.
- **v1.7.6 report EV citations (enabled by default)**: `cfdautopipe/report_evidence.py` reads only the catalog and verified evidence YAML; both source and item must be `verified`, source-file hashes/missing files fail closed, and draft/unregistered items are excluded. Conservative deterministic rules (GCI→Celik, wall/RL→Bull, VOF→Zhong, V&V→Celik scope, etc.) emit at most 10 citations by default (cap 12, at most 4 per source), ordered deterministically. Outputs are EV ID, citation_short, year, DOI, locator, quote (≤600 chars), caveats, topics and support, with no absolute paths. No match is stated explicitly, never fabricated. Integrated into ReportContext, Markdown, DOCX, report_service and CLI `report-export` (default on; `--no-evidence` disables, `--kb-dir` injects a read-only KB directory); the public default without an internal catalog returns unavailable/no_match. EV is source evidence and **never changes the report verdict or upgrades validation grade**; at v1.7.6 the earlier `cfdautopipe.report` was unchanged (v1.7.7 extends the same verified-EV appendix to that path by default). At v1.7.6 `tests/test_report_evidence.py` had 5 tests (v1.7.7 has 7); its report-related record was 86 pass + 4 skip public / 91 pass internal.
- **v1.7.6 single-source parity**: internal source baseline commit `b69d2ed`; current `cfdautopipe/**/*.py` is **110/110 byte-identical** across public/internal. The 4 public-only fake/testing modules and 10 scenarios were copied into the internal tree; of 184 shared tests, 173 are byte-identical and 11 retain intentional public-redaction/internal-real-data differences. v1.7.6 is released: tag `v1.7.6` is annotated object `601cbdf` pointing to commit `b2418b1`; current public `HEAD/main=02fab3c` (three docs-only commits after the tag); v1.7.7 is the current version (the release commit is recorded by its tag; no non-existent hash is written). Public knowledge base remains **8 problem cards / 10 recipe cards / 44 evidence IDs**; research boundaries are unchanged; public v1.7.7 is verified with isolated/offline tests only, with no real-DSH re-verification claimed.

- **v1.7.7 verified-EV appendices for the earlier report path (default on)**: the earlier `cfdautopipe.report` and `python -m cfdautopipe report` now append a verified-EV citation appendix to Markdown/DOCX reports by default (`build_report`/`build_docx`/`write_report` add keyword arguments `include_evidence=True, kb_dir=None`; the earlier CLI `report` adds `--no-evidence` and `--kb-dir`). This reuses `cfdautopipe/report_evidence.py` with source/item double `verified`, source-file hash/missing fail-closed, conservative deterministic concept rules, explicit no_match/unavailable, and no fabricated citations. EV is source evidence and never changes the report verdict/outcome or upgrades validation grade. The older `report_hook` automatic path calls `write_report`, so it also gets the appendix by default. Public and internal `cfdautopipe/**/*.py` remain **110/110 byte-identical**. Public `tests/test_report_evidence.py` now has **7 tests** (earlier-path MD/DOCX/CLI, verified-only, redaction and no-match; 5 at v1.7.6).
- **v1.7.7 baseline and current record**: v1.7.7 does not change the `/api/research` catalog, VOF terminal-field images, research/validation asset card or the older ANSR separation code; public v1.7.7 was not re-verified in a real DSH session, and the public evidence is isolated/offline tests only. Current public offline record: **188 collected / 187 passed / 1 explicit skip (real-solver layer not selected) / 0 failed / 0 timed out / 86.6 s** (2027-01-01 18:39:30, `output/test_run.json`). Public knowledge base remains **8 problem cards / 10 recipe cards / 44 evidence IDs**; no validation-grade or signed-off GCI claim is made.

## Status (2027-01-01)

The public **v1.7.7** record is
**188 collected, 187 passed, 1 explicit skip (`test_real_solver_contract.py`,
real-solver layer not selected), 0 failed, 0 timed out**
(2027-01-01 18:39:30, 86.6 s; recorded in `output/test_run.json`, ignored by
Git). This version expands `tests/test_report_evidence.py` to **7 tests**
(earlier-path MD/DOCX/CLI, verified-only, redaction and no-match; 5 at v1.7.6);
`tests/test_research_catalog.py` remains at 5 tests; the public read-only
workbench UI isolated headless-Edge scenario passes **82 checks, 0 failures**.
The v1.7.6 record (188 collected / 187 passed / 1 skip / 82.4 s) and v1.7.5
record (186 collected / 185 passed / 1 skip / 100.1 s; 75 checks) remain
historical. Public v1.7.7 was verified with isolated/offline tests only; no
real-DSH re-verification is claimed. Without the browser runtime or optional
dependencies the affected browser/optional tests are explicitly skipped while
static and Node-semantics tests still run. No real Fluent/Ansys/STAR solver is
started by the tests or by planning/approval/runtime-estimate helpers;
STAR-CCM+ generic/entry/field-slice tests use temporary placeholder
launcher/licence environments, fake sessions, fake readback and fake export,
and never start a real solver.

- **Research records (2026-12-29 / 2027-01-01, not product features and not validation-grade)**:
  See [public project status](../project_status_20270101.md) for the public baseline/test timing and boundaries (current v1.7.7; public `HEAD/main=02fab3c`; latest release tag `v1.7.6` annotated object `601cbdf` pointing to commit `b2418b1`; historical tags `v1.7.5` annotated object `8864500` pointing to commit `39eecc5`, `v1.7.4=4398591` and `v1.7.3=68ab52a`; 2027-01-01 18:39:30 public record: 188 collected / 187 passed / 1 explicit skip / 86.6 s; public knowledge base remains 8 problem cards / 10 recipe cards / 44 verified evidence IDs; no internal knowledge-base count or private content is included; public v1.7.7 was verified with isolated/offline tests only and no real-DSH re-verification is claimed; see [Research assets and evidence citations](../research_assets_and_evidence_citations.md) for the public-safe Plan B and report EV description). NACA 0012 R3 (medium/fine strict; coarse never strict, 11,500 cumulative steps,
  continuity window max 7.56e-5 > 1e-5; **no formal three-grid GCI, no sign-off,
  non-asymptotic**; R2 remains accurate but R3 was not successful). 2D VOF
  rectangular-cylinder pilot: `pilot_long_001` (250 steps / 0.25 s) is the earlier
  baseline; the **2027-01-01 `pilot_long_002` (500 steps / 0.5 s)** fixed the top
  backflow phase (active `phase-2`/water set to `Backflow Volume Fraction` alpha=0,
  read back; top zone 9 only 50 startup warnings, none in production) and a 50-step
  cosine ramp removed the warmup_1 thousand-level Fx pulse (Fx=−6.255 N/m), but a
  ramp hump (warmup_26 Fx 35.72 N/m, warmup_25 Fy 480.73 N/m), outlet-6 startup
  backflow and 1,715 turbulent-limiter warnings remain; production CDx 4.0698±0.6364,
  last 50 steps 5.1540±0.1003 still rising, `fs_above` alpha→0.99821 (free surface
  passes y=0.505), **not statistically converged, not validation-grade**, no
  time-averaged CD/CL_rms/St or error-below-7% claim; both VOF pilots are ordinary
  run records, not verification archive entries. STAR URANS at 40 s (continued from
  12 s to 2,000 steps / 40 s, dt=0.02 s, coarse 4,824 cells, 2,000/2,000 steps
  residual ≤1e-5, readback 35/35) shows no periodic shedding/limit cycle, remains a
  non-zero-lateral-force asymmetric near-steady solution with very small systematic
  drift, is **not statistically stationary, not validation-grade, not sign-off-grade**,
  single mesh/single dt, and is not a product feature. See
  [GCI method and current status](../gci_method_celik2008.md),
  [NACA 0012 R3 final status](../naca0012_r3_status.md),
  [2D VOF pilot status](../vof_pilot_status.md) and
  [STAR URANS pilot status](../star_urans_pilot_status.md) (Chinese).
  Public version is **v1.7.7** (verified-EV appendices for the earlier report path, default on); public test numbers are above and public knowledge-base counts remain 8/10/44 (unchanged); v1.7.5 remains the VOF terminal-field display patch, v1.7.6 is the research-asset/report-EV and 110/110 single-source release, and v1.7.7 does not change research/validation boundaries.

See [docs/CFD_VV_METHODOLOGY.md](../CFD_VV_METHODOLOGY.md) for public V&V
methodology reading notes (DOIs/links only, no PDF originals, not a claim that
CFDAutoPipe itself is validated), [docs/UPDATING.en.md](../UPDATING.en.md) for
the safe update flow and the
[STAR-CCM+ 2306 offline plan](../STARCCM_2306_ADAPTER_PLAN.en.md) for adapter
scope.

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
  [CONTRIBUTING.en.md](../../CONTRIBUTING.en.md) and [SECURITY.en.md](../../SECURITY.en.md).
- The project is under active development; interfaces may change before a
  versioned release.

## Example results (real runs; not validation-grade)

The figures below are original, unmodified copies (renamed only) of plots from
actual recorded runs; see [docs/images/README.md](../images/README.md) for
provenance, hashes, the residual-history figure and the offline sway
diagnostic. They illustrate the evidence retained by the workflow and are not
validation, grid-independence or acceptance evidence.

![Lift and drag coefficient histories for 2D laminar flow past a cylinder at Re = 100, with the primary two-cycle window shaded](../images/cylinder_re100_force_history.png)

*Lift and drag histories (0.05–90.0 s) from a single-mesh 2D cylinder run at
Re = 100. The shaded primary window is 75.352–87.303 s: lift approaches a
quasi-periodic plateau while the mean drag still drifts upward.*

![Enlarged lift and drag samples in the primary two-cycle window](../images/cylinder_re100_primary_window.png)

*Primary two-cycle window (239 samples): mean drag coefficient 1.36891, lift
RMS 0.23516 and lift half peak-to-peak amplitude 0.33304.*

The separate residual-history figure shows the continuity residual remaining
above the 1e-5 criterion (final 7.8362e-4; recorded `not_converged`) on a single
mesh without boundary-layer prism layers. The image index also documents an
offline sway diagnostic; it is post-processing only, not independent validation,
and its N channel remains unresolved.

## Interface: public read-only workbench (QA sample data)

These screenshots come from the isolated headless-Edge browser QA of the public workbench UI (`integrations/dsh/cfd-workbench-public/`). All job, batch, mesh, numeric and progress values shown are **QA fixture sample data, not solver results**; the UI is read-only apart from the single user-confirmed focus-metric write, never starts or controls a solver, supports zh/en switching and explains formulas and limits in hover help. Provenance, dimensions and SHA-256 values: [docs/images/README.md](../images/README.md).

![Public read-only workbench UI animation: hover-help formulas and dark theme (QA sample data)](../images/workbench_public_ui_qa.gif)

*Public workbench UI animation: hover help, formula typesetting and dark theme (QA sample data, not solver results).*

![Public read-only workbench run-progress overview with five read-only tabs and hover help](../images/public_workbench_overview.png)

*Run-progress overview (QA sample): five read-only tabs, read-only status notes and the hover-help panel.*

![CD/CL formula typography and result-panel help in the public read-only workbench](../images/public_workbench_help.png)

*Result detail and hover formula help (QA sample, not solver results).*

![Read-only batch progress and help panel at 390 px mobile width](../images/public_workbench_batch_progress.png)

*Read-only batch progress and help panel at 390 px mobile width (QA sample).*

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
host adapter. See [INSTALL.en.md](../../INSTALL.en.md) ([简体中文](../../INSTALL.md)) for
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
[docs/开发环境_无ANSYS.md](../开发环境_无ANSYS.md) for the full guide, scenario
matrix, real-Fluent release smoke checklist and CI layers.

## Repository layout

| Path | Purpose |
|---|---|
| `cfdautopipe/` | Core library, adapters, validation, snapshots, reporting, document helpers and MCP surface |
| `presets/` | Reusable calculation-settings presets (`common_numerics` / `incomp_laminar_transient` / `comp_rans_steady`) |
| `cfdautopipe/starccm_assets/` | Small STL and fixed Java macros required by the built-in STAR-CCM+ sphere template |
| `webui/` | Read-only workbench UI and API |
| `integrations/dsh/cfd-workbench-public/` | Public read-only workbench UI plugin variant |
| `integrations/cfd-skill/` | CFD analysis assistant Skill (user-selected focus metrics, explicit confirmation before heavy work) |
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

The offline test runner executes the bundled `tests/test_*.py` scripts in
parallel and writes a machine-readable record under `output/` (ignored by Git).
Tests declare `# layer: unit|fake-integration|real-solver`; the default run
executes `unit + fake-integration`, and scripts may exit with code 77 to record
an explicit skip (missing optional dependency or real solver package). Some
tests are opt-in slow tests or need optional packages/local solver fixtures;
they skip when those prerequisites are absent. No test in this repository starts
a solver without an explicit opt-in. See
[docs/开发环境_无ANSYS.md](../开发环境_无ANSYS.md) for fake-backend development
and real-solver contract checks.

## Security

Do not commit real API keys, tokens, cookies, private keys, personal absolute
paths, hostnames or private run logs. Report vulnerabilities privately as
described in [SECURITY.en.md](../../SECURITY.en.md).

## Licence

Copyright (C) 2026 PolarisRen.

**Code and scripts** are free software: you can redistribute them and/or modify
them under the terms of the **GNU General Public License as published by the
Free Software Foundation, either version 3 of the License, or (at your option)
any later version** (SPDX: `GPL-3.0-or-later`). They are distributed WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See [LICENSE](../../LICENSE) for the full licence text.

**Community problem/recipe cards, documentation and report/paper templates**
are licensed under the **Creative Commons Attribution 4.0 International
License** (SPDX: `CC-BY-4.0`), unless a file or card states otherwise for
third-party material. Attribution: *CFDAutoPipe contributors (maintainer:
PolarisRen)*. See [CONTENT_LICENSE.en.md](../../CONTENT_LICENSE.en.md). Code and content
licences are separate. Third-party literature evidence retains its original
rights; third-party dependencies remain under their own licences (see
[THIRD_PARTY_NOTICES.en.md](../../THIRD_PARTY_NOTICES.en.md)). ANSYS, Fluent and related
names are trademarks of Ansys, Inc. or its subsidiaries; this project is not
affiliated with or endorsed by Ansys.
