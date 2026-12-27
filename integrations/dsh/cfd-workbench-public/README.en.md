# CFD Reproducible Verification Workbench

[English](README.en.md) | [简体中文](README.md)

From mesh to report, making every simulation reproducible, traceable and understandable. This directory is the public edition data workbench UI plugin: it shows run progress, the validation archive entry, knowledge and preflight, the knowledge map, artifacts and environment, and provides global hover help, Alt (left or right) locking, formula explanations, live flow-field probe charts and default velocity/pressure field slices. The page does not execute computations, start solvers or write result files; its only write is when you personally tick metrics in the unconfirmed focus area and click confirm, atomically updating the local focus ledger (`job_focus.json`, without starting a computation or changing the plan). Actual running or solving must be done through CFDAutoPipe MCP tools (execution interface) after the assistant proposes a plan and the user explicitly approves it.

## Directory and loading

- `client.js`: single-file browser module (React `createElement`, no JSX, no build step, no external links/iframes).
- `index.js`: host-side entry that starts the local JSON service `python -m cfdautopipe.workbench_api` (default `127.0.0.1:8765`; read-only apart from the confirmed focus write). It uses the Python environment under the repository-relative path by default; if the deployment environment differs, the host must provide a usable Python environment.
- `package.json` / `cordis.patch.yml`: host plugin manifest and insertion declaration.
- `locale/zh.json`, `locale/en.json`: host panel name and description; the page itself also supports Chinese/English switching.
- `docs/DETAIL.en.md`: implementation and data-boundary notes (Chinese original: `docs/DETAIL.md`).

Refresh the workbench page, reopen a new session or have the host reload the plugin for changes to take effect; no solver configuration needs to be modified, and the host process is not restarted automatically.

## Features

### Run progress
- Job list and details (`/api/jobs`, `/api/jobs/<id>`) show, read-only, status, stage, heartbeat, progress, focus metrics, residual/force history, live flow-field probes, default velocity/pressure field slices and final availability.
- Default page size is 50; layout follows the real workbench container width (`ResizeObserver`): <1500px switches detail to one column, and <1280px collapses the right help rail into a top-bar "Help / ?" drawer button so a non-maximized real host no longer squeezes charts. Entering a detail scrolls to top; returning to the task list restores its scroll position. Top-bar "Refresh everything" refreshes global status, the job list and the current detail.
- Default job ordering (`order=updated`; the sort dropdown reads "Recently finished"): active/running statuses (`pending_approval`/`queued`/`running`) come first by `updated_at` descending; terminal `completed`/`completed_with_warnings`/`failed`/`cancelled` jobs sort primarily by real `finished_at` descending, fall back to `updated_at` only when it is missing, use `started_at` as a stable secondary key, and preserve input order on exact ties. A backfill that only refreshes `updated_at` cannot promote old jobs; option values remain `updated`/`started`/`status` for compatibility. Chinese goals are preferred with a "Show original" disclosure; empty/error states use friendly copy without exposing internal codes.
- STAR-CCM+ residual keys `k` and `epsilon` have separate curves/legends (never merged into `other`) with new bilingual labels and styles.
- Only genuinely reported data points are shown: if not reported, display "not reported/waiting"; never interpolate, draw placeholder curves, or invent 0 or ETA.
- Green is reserved only for strictly converged results with no warnings and complete evidence; unconverged, warned, diagnostic-only and rebuilt old jobs keep honest notes and cannot be treated as quantitative conclusions or validation passed.

### Compact first screen (v1.7.1)
- The newcomer overview is collapsed into a single summary row by default and the start/guide bar is compact, so existing Bull/RAE task cards are visible on the first screen; technical details and limits remain expandable.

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
- A fixed/sticky help panel on the right for container widths ≥1280px. Below 1280px the rail collapses into a top-bar "Help / ?" button that opens a scrollable drawer with backdrop and Escape/close controls instead of squeezing the main content. Opening the drawer resets to the "about" guide even if earlier hover/focus left a non-empty `helpRef`, moves initial keyboard focus to the help title (`H2` / "about" guide content), not the close button; the panel is linked with `aria-labelledby`, Tab reaches the real close/back controls, and Escape closes it and restores focus to the "Help / ?" button. For roughly 90 ms/first frame of the opening transition, `focusin`/`pointerover` from that transition are ignored; later hover/focus switches to concrete entries normally. Hover and keyboard focus trigger help; Tab switching and Alt (left or right) locking remain.
- Hold Alt (left or right; labelled AltGr on some keyboards) to lock the current entry; while locked, the help area can be scrolled and formulas read; releasing Alt or window blur unlocks automatically. Only Alt (left or right)/AltGraph is intercepted, without affecting normal input.
- Contains 34 bilingual concept entries (including Reynolds number, drag/lift coefficient, residuals, convergence criteria, added mass, default field slices, etc.); formulas are typeset by a local lightweight LaTeX subset renderer, with no external resources and no raw HTML injection; parse failures fall back to the original text with a note.

### Live flow-field probes (point probes only)
- YAML may declare transient probes of interest (`results.watch`); the detail page only plots probe samples actually reported in job progress (pressure, velocity components/velocity magnitude, vorticity scalar).
- With no configuration, no samples or only a single point, an honest empty state is shown and no placeholder curve is drawn; sampling failures only record the error count and are not filled with 0.
- Currently only scalar point probes are supported; line probes and live frame-by-frame animation are not implemented. Default terminal field slices are described in the next section. Sampling in real solves still requires separately authorized short transient case verification.

### Task goals and "Show original" (AFTER-02)
- Internal test terms `smoke`/`smoke test` in goals/summaries are normalised only for display to friendly copy such as "短跑检查 / engineering short-run check"; the raw text is not overwritten and remains available through "Show original". Friendly copy never presents an engineering short-run check as a validation-grade result.

### Default velocity/pressure field slices
- A collapsed-by-default read-only field-slice section in the detail page's results/monitoring card: the summary states the number of planes and variables; 2D shows one full-domain XY plane, 3D shows three orthogonal X/Y/Z mid-planes, each with velocity magnitude and pressure; images are only real terminal PNGs returned by the local API.
- Plane labels show a normal position with absolute value below `1e-9` as `0` while keeping the unit, avoiding STAR-CCM+ floating-point noise; genuine small coordinates such as `0.0001`/`0.001` and API data are unchanged.
- Images load only when backend `field_slices.available` is true, the plane status is ok/partial, the variable is available and `png.url` passes the `/api/jobs/<job_id>/field_slices/<file>.png` controlled-path check. `not_sampled/disabled/unavailable`, missing data or load failures show an explicit reason; no placeholder image is shown, arbitrary file paths are never assembled and external URLs or `innerHTML` are not used. STAR-CCM+ and other drivers without slice sampling explicitly say it is not connected.

### Focus metric confirmation (the only write)
- When no focus metrics are configured, cards and details explicitly say "system placeholder metrics (not confirmed by user)", not a project goal or user choice. Clicking "Choose focus metrics" opens a full-width panel; choose 1-4 metrics from `GET /api/job_focus/options` without any default preselection. Options show friendly names, units and descriptions rather than raw metric ids; the panel has no inner mini-scroll box and keeps a sticky confirmation bar. An optional note may be entered; `POST /api/job_focus` with `{job_id, metrics, note?}` is sent only when clicking "Confirm focus metrics".
- On success it shows "Focus metrics saved; refreshing the current job" and refreshes to the confirmed order or an honest missing reason. Cancel, Escape, option-load failure or POST failure write nothing and keep the placeholder with an error; no fake success. The panel supports keyboard focus, native checkbox/textarea/button and `role=region`/`aria-live`/`role=alert`.
- `GET /api/job_focus/options` is read-only over the registry (including `reattachment_length_ratio` (RL/h), `lift_to_drag` (L/D), `max_mach`, `shock_position_xc`, `continuity`, `CD`, `CL` and others); `POST /api/job_focus` is accepted only on `127.0.0.1`, with `application/json`, exactly one existing `job_id|study_id`, 1-4 unique registered ids (no unknown fields, overlong notes or invalid JSON), and atomically updates the existing local `job_focus.json`. Cross-origin browser requests or disallowed `Origin` values (including `null`) are refused; all other POSTs (run, approval, cancel, other writes, `/api/job_focus/confirm`, etc.) remain 404.

### Appearance and accessibility
- Auto/light/dark themes (stored locally in the browser, never sent to the backend) share one set of semantic colour tokens; supports Chinese/English, keyboard operation and a 390-wide mobile layout.
- The top bar provides an independent `中文 / English` switch, not bound to the host language: it prefers URL `?lang=en`/`?lang=zh`, then browser `localStorage` key `cfdwb.lang`, then the host locale; without a manual choice it follows host locale changes, and a manual choice persists across reloads. Switching covers dictionaries, help, formulas, statuses, empty states, labels, chart axes and the batch progress panel. The preference stores only `zh`/`en` and never writes task or internal path data.

## Data read-only and security boundaries

- The client network surface consists of only one `fetch` helper, one shared POST helper and two controlled calls: read-only preflight `POST /api/preflight` and the user-confirmed `POST /api/job_focus`; there are no run, approve, cancel, delete, arbitrary read/write or other write endpoints or buttons. Apart from the local focus ledger this page writes no files.
- `/api/health` and `/api/overview` no longer claim to be completely read-only: they return `read_only:false`, `read_only_except:["job_focus"]`, `write_scope:["job_focus"]`, `write_endpoints:["POST /api/job_focus"]`, `compute_enabled:false`.
- The starter cards only write the opening sentence into a new session draft (using the host's optional workspace bridge); they never send automatically, submit or invoke computation.
- No external scripts/styles/images are loaded; injection points such as `innerHTML`/`eval`/`new Function` are not used.
- Presentation-side read-only redaction: local absolute paths (Windows/UNC/home directories/`file://`) in text are replaced with `[hidden]`; knowledge-map source paths keep only repository-relative text under `knowledge/`, `examples/`, `cases/`, `templates/`, `webui/`, `scripts/`; local data roots/API roots or environment installation paths are not shown. This processing only affects page display and does not rewrite the backend or raw data.
- This public-edition UI does not request or display any specific historical project or dedicated acceptance endpoint; if the backend retains compatibility routes, they are not part of the public client call surface. Public deployments should still serve only public data; if the frontend receives non-public data, the whitelist/hiding rules above prevent display, but they cannot replace deployment-side data isolation.

## Tests

Isolated headless Edge and Node static/semantic tests are in repository `tests/test_public_workbench_ui.py`; they only read files in this directory and do not access real solvers or external networks. Fixtures additionally verify that non-public records, local paths and non-`public_` maps never appear in rendered results.
