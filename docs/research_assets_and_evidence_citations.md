# Research assets and evidence citations (v1.7.6, public-safe)

> **Scope and honesty.** This page documents the public-safe behavior of the v1.7.6 additions: the read-only research-asset catalog ("Plan B") and verified-evidence citations in reports. The public v1.7.6 working tree is pending maintainer review/commit; the v1.7.6 tag has not been created. Public `HEAD/main` is `39eecc5`, tag `v1.7.5` is annotated tag object `8864500` pointing to commit `39eecc5`. Public knowledge-base counts remain **8 problem cards / 10 recipe cards / 44 verified evidence IDs**. Nothing here is a validation-grade claim or a claim that GitHub Actions has run these tests.

## 1. Read-only research-asset catalog (Plan B)

### API and data boundary

- `GET /api/research` returns a read-only catalog of research/validation assets. It does not start compute, write files, recursively scan directories or accept a filesystem-path query parameter.
- The only allowed grade values are `not_validated`, `diagnostic_only` and `not_signoff_gci`. **There is no `validation_passed` grade**; the API and normalization code reject or fail closed on such labels rather than presenting them as validation success.
- The internal built-in catalog covers Bull, RAE, NACA, STAR-CCM+ and the isolated VOF/URANS research lines. Its study summaries are public-safe and study-level.
- An optional internal overlay (not shipped in this repository) adds local VOF job identifiers and relative report/asset links. **That overlay and those real run identifiers are never shipped in the public repository.** The public built-in catalog contains only public-safe summaries; the public default has no internal job links or local asset paths.
- Job links and report/asset entries are descriptive only. A link/entry is available only when its indexed local path exists; missing files are shown as unavailable/missing, never fabricated or silently replaced. The API does not provide report download/open operations or return absolute paths.
- The catalog is a descriptive index, not a new evidence source and not a verification archive. Entries keep their non-validation grades and limitations.

### Workbench UI

- The **Validation archive** page has a "Research/validation assets" card at the top, with non-green grade labels (not validated / diagnostic only / GCI not signed off), explicit limitations, field-slice coverage, job links when available locally and a report/asset index.
- Earlier **ANSR A** entries remain below under **"Historical validation archive"**; their original non-strict-convergence/caveat wording is preserved. They are not merged into the research-asset card as validation successes.
- The **Knowledge & preflight** / **Knowledge map** pages distinguish **current KB counts** (from current knowledge-base validation) from the **historical map snapshot v0.1.3** (data cutoff 2026-12-23 14:28; 40 nodes/63 edges; 14 sources/104 EV/6 problem cards/8 recipe cards). The old map is **not regenerated** and is not an authoritative current count.
- The **Artifacts & environment** page includes a read-only research-asset index. Its empty state on a clean public checkout is expected, not a missing-data failure.
- The five top-level tabs, first-screen content, help/guide behavior and the user-confirmed focus-metrics area are unchanged. Both the internal UI and the public UI variant are synchronized for these copy/UI additions; the public UI remains read-only except for the already-controlled user-confirmed focus metrics path.
- UI tests: `tests/test_research_catalog.py` has 5 public tests; a further 2 internal-only tests exercise the internal overlay/real job links. Public workbench UI passes **82 checks** in its isolated headless-Edge scenario; the internal UI v2 scenario passes **59 checks**.

## 2. Report EV citations

### Eligibility and safety rules

- `cfdautopipe/report_evidence.py` is a read-only deterministic module. It reads the knowledge catalog and `knowledge/evidence/*.yaml` directly, not cached exports or arbitrary paths.
- A citation is eligible only when **both the source and the evidence item are `verified`**. Draft, proposed, unregistered or otherwise unverified entries are excluded. `verified` here means knowledge-base citation/source review, not validation of any local CFD case.
- When the catalog declares a source-file SHA-256, the actual file must match it. If the source file is missing or the hash does not match, that source is skipped fail-closed with a path-free warning; it is not partially emitted.
- Matching uses a small, explicit, conservative set of concepts and source/topic weights (not free-text lexical coincidence, and never the report's local result numbers). Examples:
  - GCI topics → Celik et al. (2008) entries;
  - wall-treatment / reattachment-length topics → Bull (2013) entries;
  - VOF topics → Zhong et al. (2019) entries;
  - general V&V-method topics → Celik et al. (2008) within its stated scope.
- Ordering is deterministic. Default output is at most **10** citations, hard cap **12**, and at most **4** citations from any single source.
- Emitted fields are a strict public allow-list: EV ID, `citation_short`, year, DOI (when present), locator, a quote of at most 600 characters, caveats, topics and support. Absolute paths, local snapshot paths, run paths and arbitrary locator keys are not emitted.
- When nothing matches, the report states explicitly that no verified knowledge-base evidence matched and does **not** fabricate a citation. Unavailable or invalid knowledge-base data is reported as `unavailable` (with a path-free reason) rather than raising a fabricated match.
- In the public default distribution without an internal catalog, report evidence returns `unavailable`/`no_match` and does not require or include internal cards.

### Report integration

- The assembled block is carried by `ReportContext` and integrated into Markdown and DOCX report export and `report_service`.
- CLI `report-export` enables evidence citations by default. `--no-evidence` disables them; `--kb-dir` injects a read-only knowledge-base directory (useful for offline/testing).
- The earlier `cfdautopipe.report` path is unchanged.
- **EV citations are source evidence only.** They do not change a report's verdict, outcome or validation grade, and they must not be used to turn an exploratory/diagnostic case into validation-grade.
- Tests: public `tests/test_report_evidence.py` has 5 tests; the internal counterpart has 6 tests. Public report-related tests record **86 pass + 4 skip**; internal report tests record **91 pass**.

## 3. Single-source parity

- Internal source baseline commit: `b69d2ed` (v1.7.5 baseline). Current `cfdautopipe/**/*.py` is **110/110 files byte-identical** across public and internal trees.
- The 4 public-only fake/testing modules (`solver_backend.py`, `testing/__init__.py`, `testing/fake_fluent.py`, `testing/fake_mesher.py`) and the 10 fake/backend scenarios were copied into the internal tree.
- Of the **184 shared test files, 173 are byte-identical**. The remaining **11** intentionally keep public-redaction versus internal-real-data differences (for example real-data readback, internal client/evidence assertions or public-only update behavior); they were not forced to be identical and should not be interpreted as accidental drift.
- The internal v1.7.5-stage single-source manifest (not shipped in this repository) records an earlier snapshot (108/108 modules and a 206/186 test surface at that time). The v1.7.6 close-out rechecked the current tree as 110/110 modules and 209/188 test files; that manifest is not a substitute for commit/tag or for the current test records.

## 4. Verification record and boundaries

- Public v1.7.6 working-tree offline record: **2027-01-01 17:45:00 — 188 collected, 187 passed, 1 explicit skip (`test_real_solver_contract.py`, real-solver layer not selected), 0 failed, 0 timed out, 82.4 s** (recorded in `output/test_run.json`, ignored by Git). Public headless-Edge workbench UI: **82 checks, 0 failures**.
- Public knowledge base remains **8 problem cards / 10 recipe cards / 44 verified evidence IDs**, with 0 reviewed and 0 verified cards. The public historical map snapshot v0.1.3 keeps 14 sources/104 EV/6 questions/8 recipes and is not regenerated.
- These are local offline/fake tests, not real-solver runs and not GitHub Actions execution. No workflow YAML changed and no commit/push is implied by this docs update.
- VOF and STAR URANS remain isolated research prototypes, not product features and not validation-grade; no validation-grade case and no signed-off/formal GCI are claimed. See [public project status](project_status_20270101.md) for the public baseline, historical tags and capability limits.
- No private filesystem paths, internal knowledge-base counts, real run identifiers or local research artifacts are included in this public document.
