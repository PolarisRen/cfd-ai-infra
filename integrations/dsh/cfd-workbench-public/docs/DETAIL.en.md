# CFD Reproducible Verification Workbench — Implementation Notes

[English](DETAIL.en.md) | [简体中文](DETAIL.md)

This is a native React page inside the host window, not a standalone chat app and not an iframe. It obtains run progress, evidence, preflight, knowledge-map and artifact/environment information from the local JSON service. Display remains data read-only: it does not execute computations, write result files or start/stop solvers; the only write is the user's explicit confirmation of focus metrics, which atomically updates local `job_focus.json`. Actual running/solving is done by CFDAutoPipe MCP tools (execution interface) after the user approves a plan.

## Files and loading

- `client.js`: page module in single-file module-loader format; depends only on the React provided by the host, with no build step and no new runtime dependencies.
- `index.js`: host-side entry that attempts to start the local service `python -m cfdautopipe.workbench_api` when the plugin loads (read-only except the focus confirmation write), bound to `127.0.0.1:8765`; if the service is unavailable or exits, the UI shows an offline notice and a retry entry, without fabricating data.
- `locale/zh.json`, `locale/en.json`: panel title and description (`meta.detail` points to this file).
- `package.json`, `cordis.patch.yml`: host plugin manifest and insertion declaration.

## Interface surface (data read-only; only controlled write is focus confirmation)

The client uses only the following local GET endpoints and two controlled POSTs (read-only preflight and user-confirmed focus metrics):

- `GET /api/health` (host service health check), `GET /api/overview` (environment, knowledge-base count overview, storage)
- `GET /api/examples`, `GET /api/knowledge?limit=5&q=...`, `GET /api/knowledge/maps`, `GET /api/knowledge/maps/<id>`
- `GET /api/jobs?...`, `GET /api/jobs/<id>` (run progress and details)
- `GET /api/artifacts?limit=...` (whitelist artifact directory)
- `POST /api/preflight` (only JSON `{ "yaml_path": "..." }`; read-only configuration-structure check)
- `GET /api/job_focus/options` (read-only registered options and `max_metrics: 4`; no default preselection)
- `POST /api/job_focus` (only JSON `{ "job_id" | "study_id", "metrics": [...], "note"?: "..." }`): exactly one existing object, 1-4 unique registered ids, allowlisted fields only; rejects illegal/cross-site origins, atomically writes local `job_focus.json`, starts no computation and writes no other files; non-allowlisted paths such as `/api/job_focus/confirm` remain 404

The client contains no run, approve, cancel, retry, delete, arbitrary read/write or other write endpoints. The focus panel starts with nothing checked, disables confirmation until a selection exists, and POSTs only after an explicit click; failure or cancel keeps the placeholder and shows an error. The public-edition UI does not display specific historical projects or dedicated acceptance cards, nor request related compatibility endpoints; compatibility routes the backend may retain for other deployments are not part of the public UI call surface, and public deployments should expose the service with a minimal interface surface and the single local focus-confirmation write.

### Public frontend data whitelist (affects display only, does not change the backend)

- Knowledge maps: the index only accepts entries whose `id` matches `^public_[a-z0-9][a-z0-9_-]{0,63}$` and where `available !== false`; detail requests are issued only for whitelisted ids. When no public entries exist, an empty state is shown, and non-public maps are neither shown nor requested.
- Map text: after reading, read-only text sanitization replaces local absolute paths with `[hidden]`; `source_paths` keep only repository-relative paths starting with `knowledge/`, `examples/`, `cases/`, `templates/`, `webui/`, `scripts/`. Paths not on the list are not displayed and are not disguised as new paths.
- Overview and artifacts: the local data root, API root, environment installation root or raw list of knowledge topics returned by the API are not rendered; history-run summaries/record totals are not rendered. Artifact status maps only `done`/`failed`/`validated`/`invalid`; other statuses show a generic "recorded"; metrics show only `CL`/`CD`/`CM`/`iterations`/`units` and mesh node/face/element counts; absolute artifact paths show "local path hidden", and files show only the basename; unknown/acceptance-type metric fields are not displayed.
- Job details: `log_tail` raw logs, `technical_ops` operation details, `raw_message_sanitized` raw error excerpts and raw stage messages are not rendered; local absolute paths in free text such as title, objective, plan limitations, cleanup notes and report errors are hidden. When these blocks are missing, the existing empty-state/degradation logic applies.
- All of the above are frontend data read-only display rules; they write no files and modify no API data. The only user-initiated write is the separate focus-confirmation POST described above; public deployments should still serve only public data, and frontend rules cannot replace data isolation.

## Data honesty

- Status and result availability are separate: green is used only for strictly converged, warning-free results with complete evidence; unconverged, warned, diagnostic-only and rebuilt old jobs all carry explicit limitation notes.
- All charts plot only genuinely reported sample points; missing data/single point/not-reported shows an empty state or "not reported", with no interpolation, no substituting 0, and no fabricated heartbeats or ETA.
- The public edition does not display history-library summaries, record totals or raw log tails; job status and result availability rely only on job details, evidence and the artifact whitelist; no record marker is equivalent to a real solve succeeding or converging.
- The knowledge map is an offline snapshot; pending relations carry explicit markers and do not pose as verified conclusions or live state.

## Task-goal copy (AFTER-02)

- Display only: `scrubGoalTestTerms()` normalises internal test terms such as `smoke` and `smoke test` to friendly copy ("短跑检查 / engineering short-run check"); backend data and the raw `goal_summary` are not rewritten, and "Show original" expands the original text. English mode uses short-run check / engineering short-run check and keeps the non-validation-grade limits visible.

## Business-freshness ordering, help-drawer guard and near-zero normal label (v1.7.3)

- Default/`order=updated`: active/running statuses first by live `updated_at` descending; terminal jobs by real `finished_at` descending (fallback `updated_at` only when missing), with `started_at` as stable secondary and exact ties preserving input order. Backfill refreshing only `updated_at`/provenance never promotes old jobs; `workbench_api._job_order_key` and public `sortJobsForDisplay` share the rule. The dropdown reads "最近结束 / Recently finished" while its option value stays `updated`; API `started` ordering and filtering remain unchanged.
- Help drawer: `toggleHelpDrawer` unconditionally calls `setHelpRef({id:'about'})` when unlocked (no longer requiring an empty id); during the roughly 90 ms/first-frame opening transition, `helpDrawerOpeningRef` ignores `focusin`/`pointerover` so first-frame focus/pointer events cannot overwrite about. After the transition normal hover/focus updates entries; Alt locking, close/Escape and focus restoration remain.
- `fieldSlicePlaneLabel`: display text is `0` only when `Math.abs(position) < 1e-9` (unit kept, e.g. `法向 Z=0 m`); written/API values are untouched and genuine small coordinates such as `1e-4`/`1e-3` render normally.

## Hover help and formula rendering

- The page uses `ResizeObserver` to read the actual workbench container width (not just the browser window): at ≥1280px the help area sits on the right and can be collapsed; below 1280px it collapses into a top-bar "Help / ?" button that opens a fixed, scrollable help drawer with backdrop and Escape/close controls, so the main content is no longer squeezed. Below 1500px detail uses one column. When the drawer opens, initial focus is on the H2 with `id=cfdwb-help-title` (showing the "about" guide content), not the close button; the drawer uses `aria-labelledby=cfdwb-help-title`, Tab reaches the real close controls, and Escape closes it and restores focus to the trigger button. `pointerover`/`mouseover`/`focusin` trigger updates, preferring `[data-help]`, then inferring from element semantics and visible text, finally falling back to type/text/region descriptions.
- Pressing Alt (left or right) or AltGraph locks the current entry; releasing it, window blur or page hiding unlocks automatically; while locked, the help area can be scrolled and hovering other elements does not replace the content.
- Formulas are rendered as React nodes by a local lightweight LaTeX subset parser, without raw HTML; when parsing fails, the original text is shown with a note. The help area makes no network requests and uses no external resources.

## Live flow-field probes

- `results.watch` in transient YAML supports scalar point probes such as pressure, velocity components/velocity magnitude and vorticity; invalid configuration reports an error at load time.
- Real sampling is written to field history by the solving side and projected through job progress into `metrics.fields` on the detail page; the page draws multi-probe × multi-variable curves and latest values only from reported points, and shows the sampling failure count.
- Currently only scalar point probes exist; line probes and live animation are not implemented. Offline tests use injected interface shapes to verify page rendering and configuration validation; sampling in real solves still requires separately authorized verification.

## Default field slices and focus confirmation

- Default terminal velocity/pressure slices appear in a collapsed read-only section of the detail results card: 2D one full-domain XY plane, 3D three orthogonal mid-planes, each with velocity magnitude and pressure. Only real API PNG URLs matching `/api/jobs/<job_id>/field_slices/<file>.png` are loaded when available/ok/partial; `not_sampled`/`disabled`/`unavailable`, missing data and load failures show explicit reasons without placeholder images or fabricated fields. STAR-CCM+ and drivers without sampling report `not_sampled` / `unsupported_starccm_field_slices`.
- Focus metrics: unconfigured jobs show an explicit unconfirmed system-placeholder note rather than a project goal or user choice. The confirmation panel reads `/api/job_focus/options`, starts with no selection, requires the user to choose 1-4 metrics and click confirm, then sends `POST /api/job_focus`; success refreshes the job, while cancel/failure keeps the placeholder with an error. Accessibility includes keyboard focus, Escape close, native controls, `role=region`, `aria-live` and `role=alert`. The focus ledger is the only write and no computation, plan or other file is changed.

## Theme, language and layout

- Styles use only in-page semantic CSS variables with built-in light/dark sets; appearance preferences are stored only in browser `localStorage` and are not sent to the backend.
- Supports Chinese/English dictionaries and host language-change events; tabs and job details both provide keyboard operation and ARIA semantics; 390-wide narrow screens have no horizontal overflow. The focus confirmation panel is full width with no inner mini-scroll box, shows friendly option names/units/descriptions, and keeps a sticky action bar; initial selection is empty, at most 4 metrics are allowed, and cancel/Escape writes nothing. The newcomer overview collapses to a one-line summary and the start bar is compact; entering detail scrolls to top while returning restores list scroll; the top-bar refresh syncs global status, list and detail. STAR residuals `k`/`epsilon` render separately (`resK`/`resEpsilon`).
- The top bar provides an independent `中文 / English` switch (`aria-label` is "Language" / "界面语言" following the active language). Language resolution priority: URL `?lang=en`/`?lang=zh` > browser `localStorage` key `cfdwb.lang` > host locale > default; without a manual choice it subscribes to host locale changes and keeps following them. Clicking the switch recomputes all interface copy, hover help and formulas, statuses/empty states, labels, chart axes and the batch progress panel; only the normalised `zh`/`en` is persisted locally, and if the URL already carries an explicit `lang` parameter it is replaced in sync so reloads stay consistent. The preference is never sent to the backend and carries no task, path or internal data; the local language key is not written until the user switches manually.
