# Offline quickstart: install, plan, approve, estimate — then read the real Re = 100 results

[English](quickstart_offline_workflow.en.md) | [简体中文](quickstart_offline_workflow.md) · [All tutorials](README.md) · [README](../../README.en.md)

> **Scope.** Walk through the public CLI on a clean checkout: one-command install → read-only `detect` → `dry-run` → knowledge-library validation → per-run approval record → offline runtime estimate → offline batch planning → reading the real Re = 100 cylinder results and their limits.
>
> **No step in the walkthrough starts Fluent/ANSYS, checks out a licence, runs a solver or produces a validation-grade result.** The only commands that can start a solver are `run` and `batch-run --execute`; both are deliberately excluded (see the [boundary table](#10-boundary-summary)).

Commands were recorded on the public v1.3.0 checkout on Windows PowerShell; this v1.5.0 edition updates the version string shown below. Output snippets are abridged; IDs, timestamps and hashes change on every run. On macOS/Linux replace `.\.venv\Scripts\python.exe` with `.venv/bin/python` and use forward slashes in paths; installer commands for both platforms are given in step 1.

## 0. Before you start

- Python 3.10 or newer, and network access for `pip` during installation.
- A clone or extracted archive of this repository. Run every command from the repository root.
- ANSYS is **not** required for steps 1–7. If ANSYS is installed, `detect` only lists it; nothing is launched.
- Demo artifacts are written under `output/tutorial/`, which is ignored by git and safe to delete.
- Want to preview the installer first? Add `-DryRun` (Windows) or `--dry-run` (macOS/Linux); it prints the commands and changes nothing.

## 1. One-command install

Windows PowerShell (or double-click `install.cmd`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

macOS/Linux:

```bash
bash install.sh
```

The installer creates or reuses a project-local `.venv`, upgrades pip, installs CFDAutoPipe in editable mode with the recommended extras `mcp,report,viz`, then runs `cfdautopipe --version` and the offline knowledge-library check. Options: `-CoreOnly` (`-e .`), `-WithAnsys` (adds `ansys,prime` Python packages; a licensed local ANSYS installation is still required), `-All`, `-DryRun`, `-NoUpgradePip`; macOS/Linux equivalents are `--core-only`, `--with-ansys`, `--all`, `--dry-run`, `--no-upgrade-pip`. It does not start Fluent/ANSYS, configure licences, approve runs or install the optional host adapter. Prerequisites and troubleshooting: [INSTALL.en.md](../../INSTALL.en.md).

Expected ending:

```text
cfdautopipe 1.5.0
OK: 6 problem(s), 8 recipe(s), templates ok, ci=ok; verified problems=0, verified recipes=0
```

## 2. Read-only environment detection

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe detect
```

Expected when an ANSYS installation is present (paths abbreviated):

```text
Detected 1 ANSYS installation(s):

  version   : 2025R1  (source: ...)
  root      : <ANSYS installation root>
  workbench : <...>\runwb2.exe
  fluent    : <...>\fluent.exe
    [ok     ] Workbench: <...>\runwb2.exe
    [missing] Fluent GUI
```

- Exit code `0` means at least one installation was found. With none installed, the command prints `No ANSYS installation detected on this machine.` and returns exit code `3` (environment); the offline steps below still work.
- `detect` only probes installation roots and launcher files. `[ok]` / `[missing]` are launcher-file checks — not a licence check and not a solver test. No Fluent process is started.

## 3. Dry-run: validate a YAML and preview the plan

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe dry-run examples\pipe_flow.yaml
```

Expected (exit code `0`; log lines and the preflight block are abridged):

```text
dry-run for simulation 'pipe_flow_steady'
  ansys version : environment-determined ...
  ...
  fluid model   : pressure-based / k-omega-sst / steady
  max iterations: 500
  boundaries    : ['inlet', 'outlet', 'walls']
  results fields: ['velocity', 'pressure']

planned stages:
  1. detect ANSYS install
  2. open/create workbench project
  3. insert components (DesignModel/Geometry/Mesh/Fluent)
  4. configure fluent data model
  5. run workflow -> solve
  6. extract results + write report

preview of generated fluent journal:
    // CFDAutoPipe generated Fluent journal
    ...
    solve/iterate 500;
    ...
```

Expect warnings on a clean checkout, and read them:

- `examples/geometry/pipe.step` is missing. It is a user-supplied CAD file and is **not shipped**; the example only shows the configuration shape.
- Several declared fields do not affect the solver (reserved / reference-only), and the configured boundary-layer layers have no target y+ basis.
- The preflight summary reports `errors=0`; the command also logs a few deprecated/unknown keys for this example. They are ignored/informational here.

`dry-run` validates the YAML and prints the plan, planned stages and a journal preview. **No Fluent process is started, nothing is meshed or solved, and no output is written.** Because it is a planning front door, a missing input file is reported as a warning rather than blocking the preview. For a real run you must supply real geometry/mesh/case inputs and resolve every preflight error. The same example file is therefore **not run-ready as shipped**.

## 4. Validate the community problem/recipe library offline

```powershell
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
```

Expected (exit code `0`):

```text
OK: 6 problem(s), 8 recipe(s), templates ok, ci=ok; verified problems=0, verified recipes=0
```

`--ci` checks the problem/recipe JSON schemas, catalog/card consistency, review status and citation policy, templates, and public hygiene (local absolute paths, obvious credentials, large binaries/disallowed suffixes, local Markdown links). Card counts and statuses may change as the library grows — the command output is authoritative. `verified problems=0, verified recipes=0` means **no seed card claims verification**: they are draft, proposed or diagnostic-only community material, not validated answers. The validator never runs a solver and does not replace domain review. See the [problem library](../../knowledge/problems/README.md) and [recipe library](../../knowledge/recipes/README.md).

## 5. Write a per-run approval record (without running anything)

```powershell
New-Item -ItemType Directory -Force -Path output\tutorial | Out-Null
.\.venv\Scripts\python.exe -m cfdautopipe approve-run examples\pipe_flow.yaml --approved-by demo-user --approval-ref TUTORIAL-DEMO --out output\tutorial\approval.json
```

Use your own name instead of `demo-user`. Expected output (IDs, timestamps and hashes vary):

```text
=== CFDAutoPipe approve-run ===
approval_id : apr_...
approved_by : demo-user
approved_at : ...
source      : cli
yaml_sha256 : <64 hex characters>
config_sha256: <64 hex characters>
record_sha256: <64 hex characters>
file        : <repository>\output\tutorial\approval.json
file_sha256 : <64 hex characters>
no solver started; pass with: cfdautopipe run YAML --approval-file FILE
```

The JSON file (`schema_version: cfdautopipe.run_approval.v1`) binds the record to the YAML bytes, the normalized effective configuration (including CLI overrides), case name, output directory and budgets (`max_iterations`, stall and mesh-stage timeouts). Editing any bound value makes verification fail.

**What it is not:** an SSO login, a certificate or a cryptographic signature. `approved_by` is a caller-declared identity string, and the record does not create consent on its own. The command never starts a solver; the last line only shows how the record can later be passed to `run`.

## 6. Inspect the offline runtime estimate

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe estimate-runtime --yaml examples\pipe_flow.yaml --json
```

A clean checkout has no local run records under `data/`, so expect exit code `0` and a JSON result like this (abridged):

```json
{
  "query": {
    "scope": "run", "dimension": "3d", "time_model": "steady",
    "solver_model": "pressure-based", "turbulence_model": "k-omega-sst",
    "iterations": 500, "iterations_tolerance": 0.25
  },
  "min_samples": 3,
  "samples_total": 0,
  "samples_matched": 0,
  "estimate": null,
  "label": "uncalibrated_historical_analogue_only_not_an_eta_commitment",
  "calibrated": false,
  "is_eta_commitment": false,
  "ok": false,
  "status": "insufficient_data",
  "insufficient_reason": {
    "code": "no_timing_samples_found", "matched_samples": 0, "min_samples": 3
  }
}
```

This is the intended behaviour, not a failure. The estimator reads explicit timing fields only from real local run records and snapshots (default scan root `data/`; add `--root PATH` for your own records, `--min-samples N`, or `--include-diagnostic`). With too few matching samples it returns `insufficient_data` and **does not invent an ETA**. When it does return numbers, they are descriptive statistics (median, quartiles, range) labelled as uncalibrated historical analogues: not a schedule commitment, not a convergence prediction and not validation. It never starts a solver.

## 7. Plan a batch offline

Create a self-contained demo under `output/tutorial/batch/` and plan it with `batch-run`. The demo uses a tiny placeholder case file and a five-iteration YAML. **The placeholder is not a solvable Fluent case**; it exists only so the offline planner has a real file to hash and preflight. Run from the repository root in PowerShell (the closing `'@` must start a line):

```powershell
$demo = "output\tutorial\batch"
New-Item -ItemType Directory -Force -Path $demo | Out-Null
Set-Content -Path "$demo\placeholder.cas.h5" -Value "tutorial-placeholder-not-a-real-case" -Encoding ascii
@'
# Offline tutorial demo only. The placeholder .cas.h5 is NOT a real case.
name: tutorial_offline_demo
dimension: 2d
mesh_mode: manual
case_file: "./placeholder.cas.h5"
geometry:
  file: ""
  units: m
  reference_length: 1.0
boundary:
  boundaries:
    farfield:
      type: pressure-far-field
      mach: 0.1
    wall:
      type: wall
results:
  forces: [wall]
report:
  auto: false
  format: md
output_dir: "./runs/case_a"
solve:
  max_iterations: 5
'@ | Set-Content -Path "$demo\case.yaml" -Encoding ascii
@'
{
  "title": "tutorial offline batch example",
  "cases": [
    {"case_id": "case_a", "yaml": "case.yaml", "expected_outputs": ["CL", "CD"], "output_dir": "./runs/case_a"},
    {"case_id": "case_b", "yaml": "case.yaml", "expected_outputs": ["CL", "CD"], "output_dir": "./runs/case_b"}
  ]
}
'@ | Set-Content -Path "$demo\manifest.json" -Encoding ascii
.\.venv\Scripts\python.exe -m cfdautopipe batch-run "$demo\manifest.json" --out "$demo\batch.json" --json
```

Expected: exit code `0` and JSON on stdout beginning like this:

```json
{
  "ok": true,
  "executed": false,
  "solver_started": false,
  "report_generated": false,
  "status": "validated",
  "case_total": 2,
  "approval": {
    "required": true,
    "approved": false,
    "note": "plan/validate only; execution requires --execute plus explicit approval"
  },
  "validation": { "ok": true, "errors": [], "warnings": ["..."] }
}
```

It also writes `output/tutorial/batch/batch.json`: an immutable batch record (`kind: cfdautopipe.batch_record`) with per-case YAML/input SHA-256 hashes, `plan_sha256`, `record_sha256`, `approval.required: true` and `budget.max_concurrency: 1`. Two warnings are expected here: low Mach 0.1 with energy disabled, and `case_b`'s record-level `output_dir` overriding the YAML's directory. Planning creates **no** `batch.state.json`, **no** `runs/` folder and no solver output, and refuses to overwrite an existing record.

To plan real work, pass a study bundle (a directory with `plan.json` and case YAMLs, for example written by `cfdautopipe.study_plan.write_study_bundle`) or your own manifest that points at real YAML files and real mesh/case inputs. `--max-cases`, `--per-case-timeout-s` and `--max-total-wall-s` cap execution budgets. Execution (`--execute`) additionally requires explicit approval (`--approve --approved-by NAME`, optionally `--approval-ref REF`, or `--approval-file FILE` bound to `batch_id` / `record_sha256` / `plan_sha256`) and a licensed local ANSYS installation; it runs cases sequentially and re-verifies hashes before each case.

## 8. Read the real Re = 100 results — and their limits

The figures below and the animation at the top of the README come from an actual recorded 2D cylinder run; they are **not** output from the placeholder batch above. Source run label, SHA-256 values, statistics and caveats: [figure provenance and limits](../images/README.md).

![Animated tour of the real Re = 100 cylinder run: force history, primary two-cycle window, and a limits card](../images/cylinder_re100_evidence.gif)

**What was run.** Two-dimensional laminar flow past a circular cylinder at `Re = 100` (`D = 1 m`, `U = 1 m/s`, density `1 kg/m^3`, dynamic viscosity `0.01 Pa s`). One unstructured triangular mesh of about 125,356 elements with **no boundary-layer prism layers**, one time step (`dt = 0.05 s`, 20 inner iterations per step): a 600-step trial to `t = 30 s`, then a 1,200-step restart to `t = 90 s` (1,800 samples at `dt = 0.05 s`).

**Force history** ([full figure](../images/cylinder_re100_force_history.png)). Lift amplitude approaches a quasi-periodic plateau after about 55–60 s, while the 5 s mean drag is still drifting upward: 1.36046 in 55–60 s → 1.37069 in 85–90 s (+0.75%). The shaded primary window is 75.352–87.303 s. A visible plateau is an observation from this record, not proof of asymptotic saturation or iterative convergence.

**Primary two-cycle window** ([full figure](../images/cylinder_re100_primary_window.png)). The window contains 239 samples (75.40–87.30 s) covering two complete shedding cycles: mean `C_D = 1.36891` (pressure 1.01245, viscous 0.35646), mean `C_L = 0.00259`, lift RMS 0.23516, lift half peak-to-peak 0.33304, mean period 5.97527 s and `St = 0.16736`. RMS is not amplitude; a small non-zero finite-window mean lift does not mean the flow is steady. In the source sensitivity check, changing the window shifts mean drag and half peak-to-peak by less than 0.1%, while lift RMS is more window-sensitive.

**Why it is not validation-grade.** The residual history shows the continuity residual **never fell below the `1e-5` criterion** (range 7.1588e-4–9.9997e-4, final 7.8362e-4, about 78× the threshold). Velocity residuals sit near 1e-8, but they do not offset the non-converged continuity equation. The record is `converged = false`, state `not_converged`, quality status warning; mass-flow / mass-conservation checks were not run. Reaching `t = 90 s` means execution completed — not that iterations converged. With one mesh, one time step and no grid-, time-step- or domain-independence study, these values are preliminary and exploratory: **not experimental validation, not acceptance evidence and not a design input.** Raw solver files and exported CSV data are not redistributed.

![Inner-iteration residuals during the restarted segment, with the continuity residual above the 1e-5 criterion](../images/cylinder_re100_residual_history.png)

*Inner-iteration residuals (log scale) in the restarted segment 30.05–90.0 s. Continuity stays above the 1e-5 line; the final value is 7.8362e-4.*

## 9. Optional: public read-only workbench UI and Route-A plan

The repository also ships an optional host adapter, [`integrations/dsh/cfd-workbench-public/`](../../integrations/dsh/cfd-workbench-public/README.en.md): a read-only workbench UI (run progress, verification archive, knowledge/preflight, knowledge map, artifacts/environment) with hover/focus help, Alt lock (left or right), typeset formulas and a dark theme. It has no run, write, approve, cancel or delete controls and is a browser module for its host runtime — no build step. Its isolated headless-Edge QA captures 5 screenshots with 0 failures.

![Animated tour of the public read-only workbench UI: light theme formula help, then dark theme limitations help](../images/workbench_public_ui_qa.gif)

Both frames are clean screenshots from that QA run, showing **QA sample data — not solver results**. The separate local `webui/` app is a fuller workbench whose run controls can start CLI subprocesses and Fluent; it is not needed for this offline walkthrough.

Planning-only Route-A PyAnsys preview (no services, no licence checkout):

```powershell
.\.venv\Scripts\python.exe scripts\route_a_pyansys_poc.py --dry-run --pretty
```

Expected: JSON containing `"dry_run": true`, `"executable": false`, `"service_launched": false` and `"license_checked": false`. It never starts SpaceClaim, Discovery, Prime, Fluent or MPI.

## 10. Boundary summary

| Command | Starts Fluent/ANSYS? | What it writes | Notes |
|---|---|---|---|
| `install.ps1` / `install.sh` | No | `.venv/` and installed packages | pip install; optional extras only add Python packages |
| `detect` | No | probe result only | exit `3` when no installation is found |
| `dry-run YAML` | No | nothing | validation, preflight warnings, planned stages, journal preview |
| `validate_problem_library.py --ci` | No | nothing | schema, catalog, citation policy and public-hygiene checks |
| `approve-run YAML --approved-by NAME --out FILE` | No | approval JSON | integrity binding; not an SSO login, certificate or signature |
| `estimate-runtime --yaml YAML --json` | No | nothing | `insufficient_data` without enough real timing records |
| `batch-run MANIFEST --out batch.json` | No | immutable batch record JSON | plan/validate only by default |
| `batch-run ... --execute --approve --approved-by NAME` | Yes, after approval | batch state + run outputs | out of scope here; needs a licensed ANSYS installation |
| `run YAML --approve --approved-by NAME` | Yes, after approval | run outputs | out of scope here; needs a licensed ANSYS installation |

Only the last two rows can start a solver, and both are outside this walkthrough. Further reading: [figure provenance and limits](../images/README.md), [ARCHITECTURE.en.md](../../ARCHITECTURE.en.md), [CONTRIBUTING.en.md](../../CONTRIBUTING.en.md), [SECURITY.en.md](../../SECURITY.en.md).
