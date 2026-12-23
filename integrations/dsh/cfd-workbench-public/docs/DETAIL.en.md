# CFD Reproducible Verification Workbench — Implementation Notes

[English](DETAIL.en.md) | [简体中文](DETAIL.md)

This is a native read-only React page inside the host window, not a standalone chat app and not an iframe. It obtains run progress, evidence, preflight, knowledge-map and artifact/environment information from the read-only local JSON service, always read-only: it does not execute computations, write files, or start/stop solvers. Actual running/solving is done by CFDAutoPipe MCP tools (execution interface) after the user approves a plan.

## Files and loading

- `client.js`: page module in single-file module-loader format; depends only on the React provided by the host, with no build step and no new runtime dependencies.
- `index.js`: host-side entry that attempts to start the read-only local service `python -m cfdautopipe.workbench_api` when the plugin loads, bound to `127.0.0.1:8765`; if the service is unavailable or exits, the UI shows an offline notice and a retry entry, without fabricating data.
- `locale/zh.json`, `locale/en.json`: panel title and description (`meta.detail` points to this file).
- `package.json`, `cordis.patch.yml`: host plugin manifest and insertion declaration.

## Interface surface (read-only)

The client uses only the following local GET endpoints and one read-only preflight POST:

- `GET /api/health` (host service health check), `GET /api/overview` (environment, knowledge-base count overview, storage)
- `GET /api/examples`, `GET /api/knowledge?limit=5&q=...`, `GET /api/knowledge/maps`, `GET /api/knowledge/maps/<id>`
- `GET /api/jobs?...`, `GET /api/jobs/<id>` (run progress and details)
- `GET /api/artifacts?limit=...` (whitelist artifact directory)
- `POST /api/preflight` (only JSON `{ "yaml_path": "..." }`; read-only configuration-structure check)

The client contains no run, write, approve, cancel, retry, delete or arbitrary file-read endpoints. The public-edition UI does not display specific historical projects or dedicated acceptance cards, nor request related compatibility endpoints; compatibility routes the backend may retain for other deployments are not part of the public UI call surface, and public deployments should expose the read-only service with a minimal interface surface.

### Public frontend data whitelist (affects display only, does not change the backend)

- Knowledge maps: the index only accepts entries whose `id` matches `^public_[a-z0-9][a-z0-9_-]{0,63}$` and where `available !== false`; detail requests are issued only for whitelisted ids. When no public entries exist, an empty state is shown, and non-public maps are neither shown nor requested.
- Map text: after reading, read-only text sanitization replaces local absolute paths with `[hidden]`; `source_paths` keep only repository-relative paths starting with `knowledge/`, `examples/`, `cases/`, `templates/`, `webui/`, `scripts/`. Paths not on the list are not displayed and are not disguised as new paths.
- Overview and artifacts: the local data root, API root, environment installation root or raw list of knowledge topics returned by the API are not rendered; history-run summaries/record totals are not rendered. Artifact status maps only `done`/`failed`/`validated`/`invalid`; other statuses show a generic "recorded"; metrics show only `CL`/`CD`/`CM`/`iterations`/`units` and mesh node/face/element counts; absolute artifact paths show "local path hidden", and files show only the basename; unknown/acceptance-type metric fields are not displayed.
- Job details: `log_tail` raw logs, `technical_ops` operation details, `raw_message_sanitized` raw error excerpts and raw stage messages are not rendered; local absolute paths in free text such as title, objective, plan limitations, cleanup notes and report errors are hidden. When these blocks are missing, the existing empty-state/degradation logic applies.
- All of the above are frontend read-only display rules; they write no files and modify no API data; public deployments should still serve only public data, and frontend rules cannot replace data isolation.

## Data honesty

- Status and result availability are separate: green is used only for strictly converged, warning-free results with complete evidence; unconverged, warned, diagnostic-only and rebuilt old jobs all carry explicit limitation notes.
- All charts plot only genuinely reported sample points; missing data/single point/not-reported shows an empty state or "not reported", with no interpolation, no substituting 0, and no fabricated heartbeats or ETA.
- The public edition does not display history-library summaries, record totals or raw log tails; job status and result availability rely only on job details, evidence and the artifact whitelist; no record marker is equivalent to a real solve succeeding or converging.
- The knowledge map is an offline snapshot; pending relations carry explicit markers and do not pose as verified conclusions or live state.

## Hover help and formula rendering

- The help area sits on the right on desktop and moves below the content on narrow screens where it can be collapsed; `pointerover`/`mouseover`/`focusin` trigger updates, preferring the entry specified by `[data-help]`, then inferring from element semantics and visible text, and finally falling back to type/text/region descriptions.
- Pressing Alt (left or right) or AltGraph locks the current entry; releasing it, window blur or page hiding unlocks automatically; while locked, the help area can be scrolled and hovering other elements does not replace the content.
- Formulas are rendered as React nodes by a local lightweight LaTeX subset parser, without raw HTML; when parsing fails, the original text is shown with a note. The help area makes no network requests and uses no external resources.

## Live flow-field probes

- `results.watch` in transient YAML supports scalar point probes such as pressure, velocity components/velocity magnitude and vorticity; invalid configuration reports an error at load time.
- Real sampling is written to field history by the solving side and projected through job progress into `metrics.fields` on the detail page; the page draws multi-probe × multi-variable curves and latest values only from reported points, and shows the sampling failure count.
- Currently only scalar point probes exist; line probes, slice/contour snapshots and live image export are not implemented. Offline tests use injected interface shapes to verify page rendering and configuration validation; sampling in real solves still requires separately authorized verification.

## Theme, language and layout

- Styles use only in-page semantic CSS variables with built-in light/dark sets; appearance preferences are stored only in browser `localStorage` and are not sent to the backend.
- Supports Chinese/English dictionaries and host language-change events; tabs and job details both provide keyboard operation and ARIA semantics; 390-wide narrow screens have no horizontal overflow.
- The top bar provides an independent `中文 / English` switch (`aria-label` is "Language" / "界面语言" following the active language). Language resolution priority: URL `?lang=en`/`?lang=zh` > browser `localStorage` key `cfdwb.lang` > host locale > default; without a manual choice it subscribes to host locale changes and keeps following them. Clicking the switch recomputes all interface copy, hover help and formulas, statuses/empty states, labels, chart axes and the batch progress panel; only the normalised `zh`/`en` is persisted locally, and if the URL already carries an explicit `lang` parameter it is replaced in sync so reloads stay consistent. The preference is never sent to the backend and carries no task, path or internal data; the local language key is not written until the user switches manually.
