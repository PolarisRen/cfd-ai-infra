# CFD Reproducible Verification Workbench

[English](README.en.md) | [简体中文](README.md)

From mesh to report, making every simulation reproducible, traceable and understandable. This directory is the public read-only workbench UI plugin: it shows run progress, the validation archive entry, knowledge and preflight, the knowledge map, artifacts and environment, and provides global hover help, Alt (left or right) locking, formula explanations and live flow-field probe charts. The page only reads evidence and results; it does not execute computations, start solvers or write files. Actual running or solving must be done through CFDAutoPipe MCP tools (execution interface) after the assistant proposes a plan and the user explicitly approves it.

## Directory and loading

- `client.js`: single-file browser module (React `createElement`, no JSX, no build step, no external links/iframes).
- `index.js`: host-side entry that starts the read-only local JSON service `python -m cfdautopipe.workbench_api` (default `127.0.0.1:8765`). It uses the Python environment under the repository-relative path by default; if the deployment environment differs, the host must provide a usable Python environment.
- `package.json` / `cordis.patch.yml`: host plugin manifest and insertion declaration.
- `locale/zh.json`, `locale/en.json`: host panel name and description; the page itself also supports Chinese/English switching.
- `docs/DETAIL.en.md`: implementation and data-boundary notes (Chinese original: `docs/DETAIL.md`).

Refresh the workbench page, reopen a new session or have the host reload the plugin for changes to take effect; no solver configuration needs to be modified, and the host process is not restarted automatically.

## Features

### Run progress
- Job list and details (`/api/jobs`, `/api/jobs/<id>`) show, read-only, status, stage, heartbeat, progress, metrics of interest, residual/force history, live flow-field probes and final availability.
- Only genuinely reported data points are shown: if not reported, display "not reported/waiting"; never interpolate, draw placeholder curves, or invent 0 or ETA.
- Green is reserved only for strictly converged results with no warnings and complete evidence; unconverged, warned, diagnostic-only and rebuilt old jobs keep honest notes and cannot be treated as quantitative conclusions or validation passed.

### Validation archive
- Keeps the "Validation archive" read-only tab and generic entry, explaining result availability, limitations and how to check evidence.
- This public edition does not show acceptance cards for specific historical projects or dedicated stages; a job's results, limitations and artifacts are governed by its detail page and artifact directory. Unconverged, warned or diagnostic-only results cannot serve as validation-passed conclusions or design basis.

### Knowledge and preflight
- Searches verified evidence (`/api/knowledge`), showing source grade, citations, location notes and caveats; unverified leads never mix into results.
- Read-only preflight for example and custom YAML (`POST /api/preflight`, submitting only the YAML path; checks configuration structure only, writes no files and starts no solver).

### Knowledge map
- Offline snapshots show nodes, relations, reading paths, timelines and lessons learned; unconfirmed relations are marked with dashed lines/amber and do not pose as verified conclusions or live state.
- The public edition only accepts public-whitelist snapshots whose id starts with `public_` in the `/api/knowledge/maps` index, and only issues detail reads for those ids; other maps are neither shown nor requested. When there are no public snapshots, an explicit empty state is shown, without erroring due to missing data.

### Artifacts and environment
- Read-only artifact directory (`/api/artifacts`) + local storage usage + ANSYS version overview + knowledge-base count overview; only public-whitelist fields are shown; no downloads or arbitrary file reads are provided.
- The public edition does not show history-library summaries/record totals, raw log tails, technical operation details or raw error excerpts; artifact status and metrics map only generic fields, and non-public judgement fields such as acceptance/disposition are not shown.

### Hover help, Alt (left or right) locking and formulas
- A fixed help panel on the right on desktop; on narrow screens it moves below the content and can be collapsed; triggered by mouse hover and keyboard focus.
- Hold Alt (left or right; labelled AltGr on some keyboards) to lock the current entry; while locked, the help area can be scrolled and formulas read; releasing Alt or window blur unlocks automatically. Only Alt (left or right)/AltGraph is intercepted, without affecting normal input.
- Contains 32 bilingual concept entries (including Reynolds number, drag/lift coefficient, residuals, convergence criteria, added mass, etc.); formulas are typeset by a local lightweight LaTeX subset renderer, with no external resources and no raw HTML injection; parse failures fall back to the original text with a note.

### Live flow-field probes (point probes only)
- YAML may declare transient probes of interest (`results.watch`); the detail page only plots probe samples actually reported in job progress (pressure, velocity components/velocity magnitude, vorticity scalar).
- With no configuration, no samples or only a single point, an honest empty state is shown and no placeholder curve is drawn; sampling failures only record the error count and are not filled with 0.
- Currently only scalar point probes are supported; line probes, slice/contour snapshots and live image export are not implemented. Sampling in real solves still requires separately authorized short transient case verification.

### Appearance and accessibility
- Auto/light/dark themes (stored locally in the browser, never sent to the backend) share one set of semantic colour tokens; supports Chinese/English, keyboard operation and a 390-wide mobile layout.
- The top bar provides an independent `中文 / English` switch, not bound to the host language: it prefers URL `?lang=en`/`?lang=zh`, then browser `localStorage` key `cfdwb.lang`, then the host locale; without a manual choice it follows host locale changes, and a manual choice persists across reloads. Switching covers dictionaries, help, formulas, statuses, empty states, labels, chart axes and the batch progress panel. The preference stores only `zh`/`en` and never writes task or internal path data.

## Read-only and security boundaries

- The client network surface consists of only one `fetch` helper and one read-only preflight `POST /api/preflight`; there are no run, write, approve, cancel or delete endpoints or buttons.
- The starter cards only write the opening sentence into a new session draft (using the host's optional workspace bridge); they never send automatically, submit or invoke computation.
- No external scripts/styles/images are loaded; injection points such as `innerHTML`/`eval`/`new Function` are not used.
- Presentation-side read-only redaction: local absolute paths (Windows/UNC/home directories/`file://`) in text are replaced with `[hidden]`; knowledge-map source paths keep only repository-relative text under `knowledge/`, `examples/`, `cases/`, `templates/`, `webui/`, `scripts/`; local data roots/API roots or environment installation paths are not shown. This processing only affects page display and does not rewrite the backend or raw data.
- This public-edition UI does not request or display any specific historical project or dedicated acceptance endpoint; if the backend retains compatibility routes, they are not part of the public client call surface. Public deployments should still serve only public data; if the frontend receives non-public data, the whitelist/hiding rules above prevent display, but they cannot replace deployment-side data isolation.

## Tests

Isolated headless Edge and Node static/semantic tests are in repository `tests/test_public_workbench_ui.py`; they only read files in this directory and do not access real solvers or external networks. Fixtures additionally verify that non-public records, local paths and non-`public_` maps never appear in rendered results.
