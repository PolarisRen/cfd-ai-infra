# Knowledge-Base Review Checklist: Problem Cards / Recipe Cards

[English](REVIEW_CHECKLIST.en.md) | [简体中文](REVIEW_CHECKLIST.md)

> For: domain review volunteers, evidence/licence reviewers, repository maintainers, and contributors preparing a PR (self-check first).
> Companion reading: [5-minute contribution walkthrough](../docs/QUICKSTART_CONTRIBUTING.en.md), [contributing guide](../docs/CONTRIBUTING_GUIDE.en.md), [problem library](problems/README.md) (Chinese), [recipe library](recipes/README.md) (Chinese), [citation policy](CITATION_POLICY.en.md), [report language style guide](../docs/REPORT_STYLE_GUIDE.en.md) (Chinese: [报告语言规范](../docs/REPORT_STYLE_GUIDE.md)).
>
> **Boundary**: `scripts/validate_problem_library.py --ci` and `tests/test_problem_library.py` only perform offline programmatic consistency/public-hygiene checks (schema, status/date/evidence thresholds, catalog consistency, bidirectional links, broken links, local paths/obvious credentials/large binaries, etc.). **Automated passing is not domain review passing**; physical correctness, whether citations really support the statement, acceptance criteria and conflicts of interest must be checked by humans.
>
> **Current seed snapshot (2026-12-23)**: 6 problem cards, 8 recipe cards, 14 sources, 104 verified evidence entries (EV); all problem cards are `draft`, recipe cards are `draft` / `proposed` / `diagnostic_only`, **0 `reviewed`, 0 `verified`**. Counts and statuses are governed by the two `catalog.yaml` files, validator output and the actual cards; card contents may be corrected by content audits, and specific values are not hard-coded in this document.

## 0. Roles and bottom lines

| Role | Responsibilities | Must not do |
|---|---|---|
| Contributor (author) | Fill Issue/template, provide public summaries and real evidence, revise per feedback, declare licence and attribution wishes | Self-review, sign on behalf of a reviewer, write unaccepted work as `verified`, upload private/unauthorized material or large files |
| Triage maintainer | Triage/deduplicate, initial public-safety check, confirm labels, organize review, synchronize card and catalog, record credit, execute downgrade/retraction | Skip domain review to grant `reviewed`/`verified`; single-handedly replace two-person review |
| Domain reviewer | Check physical definition, regime, geometry/boundaries/properties/dimensionless numbers, target quantities and acceptance criteria, method/settings/limitations | Review a card they helped write; treat literature background or diagnostic trial runs as acceptance passing |
| Evidence/licence reviewer | Check entry by entry that an EV-ID exists and supports the card's statement, source/licence/privacy/large-file boundaries, whether frozen evidence is reviewable | Grant third-party authorization; replace checking the original text/licence with "the programmatic check passed" |

**Bottom lines**: no self-review; status can only be upgraded according to evidence; keep a lower status when evidence is insufficient; privacy/licence/safety take priority over publication.

## 1. Required checks for problem cards (Problem: what the physical problem is)

| # | Required check | Passing criteria / common reasons for return |
|---|---|---|
| P1 | **Physical definition and regime** | `summary`/`regime` clearly state geometric dimensions, steady/unsteady, laminar/turbulent, compressible/incompressible, Re/Ma ranges, etc.; state which cases do **not** belong to this problem. Writing only "flow around a cylinder" without a regime, or getting applicability conditions wrong, is returned. |
| P2 | **Geometry, boundary conditions and properties** | Key scales/coordinate system/dimensionless geometry, inflow/outflow/wall/symmetry/farfield boundaries, fluid properties (density, viscosity, equation of state, etc.) are verifiable; write "to be confirmed" when unknown and do not invent values. Missing boundary types or conflating side boundaries/wind-tunnel conditions are returned. |
| P3 | **Governing equations and dimensionless numbers** | `governing_equations` and `nondimensional_groups` are clearly defined (characteristic length, reference velocity, normalization); definitions of dimensionless numbers (e.g. Re/Ma) agree with the card/references. |
| P4 | **Target quantities and statistical conventions** | `target_quantities` has at least one item; each has `name`, strict `definition`, unit/dimensionless note; distinguish time average, rms, peak amplitude, peak-to-peak, statistical window and extraction method. Treating rms as amplitude or omitting statistical conventions is returned. |
| P5 | **Acceptance criteria and reference boundaries** | `acceptance` states reference, tolerance/acceptance conditions and limitations; follow the [acceptance criteria](../docs/ACCEPTANCE_CRITERIA.en.md) to separate **engineering feasibility (≤5% screening, not validation grade)** from **academic validation**; literature scatter/secondary quotation must not be written as automatic thresholds or experimental error bars; "to be confirmed" is allowed, but unverified values must not be written as definite values. |
| P6 | **Citation and EV authenticity** | Every EV-ID in `related_evidence` must genuinely exist in `knowledge/evidence/` and its `claim`/`scope` must support the corresponding statement in the card; inference/estimation is explicitly marked as inference; do not fabricate DOIs, page numbers or table values, and do not put `leads.md`, secondary quotations or unverified leads into `related_evidence`. |
| P7 | **Status and wording not overstated** | `draft` must not be written as reviewed; `reviewed` only means the problem definition has been reviewed, not that a validated solution exists; `verified` requires at least one linked recipe to be `verified` and two-person review completed. `status_reason` agrees with `status`. |
| P8 | **Licence, authors, privacy and large files** | `authors` are genuine contributors (who agreed to attribution); `source` is a public source or own description; default content `CC-BY-4.0`, code/scripts `GPL-3.0-or-later`; third-party content unsuitable for CC-BY requires `license: pending` explained in `license_note`, and must not be relicensed without authority. No private/controlled/unpublished data, local paths, secrets, personal sensitive information or large binaries (PDF/CAD/mesh/case/images/archives, etc.); references keep only short summaries/links/EV-IDs. |
| P9 | **Reproducibility information** | Provide public information needed for review/reproduction, or state the gaps in the card: domain size and boundary types, mesh/time-step approach, initial/statistical windows, target-quantity extraction method, location of related public recipes or `related_cases` (if any); private assets are not deposited, but should be noted as "not public/to be confirmed". |
| P10 | **Relation completeness** | `related_cases` only lists ids present in `cases/catalog.yaml` and their status semantics are not exaggerated; `related_recipes` and recipe `problem_ids` are bidirectionally consistent; `related_evidence` exists and is traceable; catalog and card fields agree (id, title, status, problem_type, domain, summary, relation lists, updated). |

> Problem-card review also asks: **"Does this card hard-wire one particular solution method into the problem itself?"** Problem cards describe only what; different solvers/analytical/literature methods belong in their own linked recipe cards.

## 2. Required checks for recipe cards (Recipe: how to solve it)

| # | Required check | Passing criteria / common reasons for return |
|---|---|---|
| R1 | **Solver / method / implementation status** | `solver` agrees with `approach_type`: solver name and version (or "analytical/literature method/post-processing"), whether implemented in this library, whether it only summarizes an external method; an idea only is `proposed`, and not having run must not imply results exist. |
| R2 | **Method and model** | `method_summary`/`model_and_turbulence`/`mesh_and_geometry` clearly state governing equations/models, turbulence/transition/wall treatment, compressibility, mesh/geometry handling and domain requirements; post only your own summary or public links, not private settings or unauthorized original text. |
| R3 | **Numerical settings and post-processing** | `numerical_settings` clearly states time step, inner iterations, discretization schemes, solver/convergence gating, budget (or explicitly "not run/to be confirmed"); `postprocessing` clearly states target-quantity extraction, statistical window, fitting/FFT/averaging method and uncertainty; unverified values must not be called "recommended values/thresholds". |
| R4 | **Validity of validation evidence** | Each `validation_evidence` entry `kind/ref/note` is genuine: `case_record` points to a case existing in `cases/catalog.yaml` (and states that case's actual status); `literature_evidence` points to a real EV-ID; `snapshot`/`result_json`/`report` point to genuinely existing, frozen files in repository-allowed public directories; `reasoning` is only reasoning and cannot alone support acceptance. Private run directories, ignored paths, local paths or fabricated evidence are prohibited. |
| R5 | **Status and acceptance not overstated** | `proposed` = idea only; `draft` = method recorded but not reproduced/accepted; `diagnostic_only` = run but not converged/not cycle-saturated/not passing preset acceptance (at least one non-`none` evidence and a clear reason); `reviewed` = method/settings reviewed (not acceptance); `verified` = preset acceptance/tolerance passed, evidence frozen, review completed. **Must not write `verified` when not satisfied**; literature methods/diagnostic trial runs must not pose as acceptance. |
| R6 | **Limitations and known pitfalls** | `limitations`/`known_pitfalls` state scope, inapplicable scenarios, mesh/domain/time-step/budget limits, sign or monitor conventions, failed attempts; reasons for diagnostic/non-convergence must not be omitted. |
| R7 | **Reproduction steps/gaps** | Give key settings, statistical windows, post-processing steps and public inputs/configs/commands/links needed for reproduction (if not public, state the gap); cite only public evidence in the repository or external public links, and do not put private case artifacts into the card. |
| R8 | **Licence, authors, privacy and large files** | Same as P8; recipe cards default to `CC-BY-4.0`, code/scripts `GPL-3.0-or-later`; third-party material must not be relicensed without authority; no private data, local paths, secrets, personal sensitive information or large binaries. |
| R9 | **Relations and "no overwriting"** | `problem_ids` has at least one id and the corresponding problem card is registered in the catalog and its `related_recipes` lists this recipe in reverse; new methods for the same problem use a **new id** and explain differences/comparison with existing recipes, without overwriting others' recipes; `related_evidence`/`related_cases` genuinely exist; catalog agrees with the card. |

## 3. Status upgrade / downgrade conditions and maintainer actions

> Status enums match the validator: problem cards `proposed → draft → reviewed → verified → deprecated`; recipe cards `proposed → draft → reviewed → verified → deprecated`, plus the diagnostic branch `diagnostic_only` (run but not accepted). Any upgrade must synchronize card and `catalog.yaml` (status, `status_label`, summary, relations, `updated`) and run offline validation.

### 3.1 Problem cards

| Transition | Upgrade conditions (machine-checkable + human confirmation) | Maintainer actions |
|---|---|---|
| New/lead → `proposed` | All schema-required fields present (write "to be confirmed" when unknown); `related_evidence` may contain only real EV-IDs; sources are public-safe | Triage, deduplicate, label `problem`/`needs-triage`; may stay as an Issue summary first; do not fabricate content when fields are incomplete |
| `proposed` → `draft` | P1–P10 required checks completed with currently known information; citation/licence/public-safety initial check passes; catalog agrees with card | Confirm fields are complete, update `status`/`status_reason`/`updated` and synchronize catalog; add `needs-review` (once labels exist) or note pending review |
| `draft` → `reviewed` | At least **1 non-author independent domain reviewer** confirms P1–P10 (especially problem definition, acceptance criteria, real and correctly used EV citations); `reviewed_by` non-empty and `reviewed_at` is a real review date `YYYY-MM-DD`; **does not mean a validated solution exists** | Verify reviewer independence/no conflict of interest and the date; synchronize card and catalog to `reviewed` and the corresponding `status_label`; record the review conclusion in the PR/Issue |
| `reviewed` → `verified` | `reviewed` conditions already met; at least **1 recipe in `related_recipes` has status `verified`**; problem card completes **two-person review** (at least 2 independent reviewers: original reviewer + recipe acceptance reviewer/second domain; if only 1 before, an additional signature is required; listed in `reviewed_by`, `reviewed_at` updated to the last signature date); must not auto-upgrade because of a `verified` case or author self-assessment | Verify at least one linked recipe is indeed `verified`, bidirectional links agree, EV and acceptance criteria are correct; synchronize card and catalog to `verified` and `status_label`; state the scope "at least one recipe is accepted" |
| Any → `deprecated` | Superseded/merged into a new problem, author retraction, or definition/citation/licence/privacy problem found; `status_reason` states the reason and replacement id (if any) | Synchronize card and catalog to `deprecated` and the corresponding `status_label`; keep id and history; notify contributors; for urgent privacy/security issues first restrict or remove sensitive content, then record without leaking details |
| `reviewed`/`verified` → `draft`/`deprecated` (downgrade) | False citations, overstatement, invalid acceptance, non-reproducibility, licence/privacy problems found, or author requests retraction | **Maintainers may downgrade/deprecate directly with a stated reason, without author consent**; must not silently retain `reviewed`/`verified`; synchronize card/catalog and related recipe status notes |

### 3.2 Recipe cards

| Transition | Upgrade conditions (machine-checkable + human confirmation) | Maintainer actions |
|---|---|---|
| New/lead → `proposed` | Schema-required fields complete; `problem_ids` has at least one registered, bidirectionally linked problem; describes only method ideas/routes, no result claims | Triage/deduplicate; label `recipe`/`needs-triage`; may stay as an Issue first, preserving attribution when a maintainer transcribes it |
| `proposed` → `draft` | R1–R9 clearly written with currently known information (solver/method/settings/post-processing/limitations/reproduction gaps; write "not run/to be confirmed" where not run); evidence/licence/public-safety initial check passes; catalog agrees with card | Update `status`/`status_reason`/`updated` and synchronize catalog; enter the pending-review queue |
| `draft` → `diagnostic_only` | Actually run/data exists, but not converged, not cycle-saturated, not passing preset acceptance, or evidence insufficient for acceptance; `validation_evidence` has at least one real non-`none` entry (e.g. `case_record` pointing to `diagnostic_only`/`in_progress`, a public report, or reasoning); `status_reason` clearly states the reason for non-acceptance | Verify evidence entries genuinely exist and the corresponding case status is not exaggerated; change to `diagnostic_only` and synchronize catalog; state clearly in the card "cannot be used as a validation conclusion" |
| `proposed`/`draft`/`diagnostic_only` → `reviewed` | At least 1 non-author independent domain reviewer has reviewed the method/model/settings/post-processing wording; `reviewed_by` non-empty and `reviewed_at` is a real date; if previously `diagnostic_only`, `status_reason` keeps the non-acceptance note; **reviewed does not equal results validated** | Verify independence/no conflict of interest, update card and catalog to `reviewed` and `status_label`, record the review conclusion |
| `reviewed` → `verified` | Must satisfy all: ① `reviewed_by` non-empty, `reviewed_at` valid, and **two-person independent review** completed (at least 2 non-authors: at least 1 domain reviewer + 1 evidence/licence reviewer or second domain; listed in `reviewed_by`, with roles/dates/corresponding commit recorded in the PR); ② preset `acceptance`/tolerances passed, with statistical windows, mesh/time step and uncertainty clearly stated; ③ **frozen evidence**: `case_record` points to a `verified` case in `cases/catalog.yaml`, **or** `snapshot`/`result_json`/`report` points to genuinely existing, frozen files in repository-allowed public directories (`cases/`, `knowledge/`, `benchmarks/`, `docs/`) (recording commit/hash/freeze date); ④ `literature_evidence`/`reasoning` cannot alone serve as qualified acceptance evidence; ⑤ bidirectional link with the problem is valid | Check item by item the review records, evidence and frozen files (spot-check hashes if needed), and whether two-person independence is satisfied; synchronize card and catalog to `verified` and `status_label`; update `status_reason` and `updated`; record credit. If any item fails: keep `reviewed`/`diagnostic_only`/`draft` and do not grant `verified` |
| Any → `deprecated` | Superseded by a new recipe, method obsolete/unsafe, author retraction, or evidence/licence/privacy problems found; `status_reason` states the reason and replacement id | Synchronize card and catalog to `deprecated` and `status_label`; keep history and reason, stop recommending; notify contributors |
| `verified`/`reviewed` → `diagnostic_only`/`draft`/`deprecated` (downgrade) | Non-convergence/statistical errors, false or non-reproducible evidence, invalid acceptance conditions, licence/privacy problems found, or author requests retraction | Maintainers immediately downgrade/deprecate and update `status_reason` and catalog; must not continue citing as `verified`; record notification and follow-up re-verification requirements |

> Hard thresholds enforced by machine validation (consistent with `cfdautopipe/problem_library.py`): `reviewed`/`verified` require non-empty `reviewed_by` and `reviewed_at`; `diagnostic_only` requires at least one non-`none` `validation_evidence`; `verified` also requires qualified evidence (the `case_record` of a `verified` case, or genuinely existing frozen files in allowed public directories); a `verified` problem card requires at least one linked `verified` recipe. **Machines cannot judge whether a reviewer is independent or whether evidence really supports the conclusion; that part is enforced by humans according to the rules below.**

## 4. Who may review / two-person review / conflicts of interest / retraction

### 4.1 Who may review
- **Domain reviewers**: volunteers/practitioners in relevant fields confirmed by maintainers (external flow, hydrodynamics, turbulence, meshing, numerical methods, etc.), able to independently check physical definitions, boundaries/dimensionless numbers, literature evidence and method settings; at least 1 independent domain reviewer is required to move a card from `draft` to `reviewed`.
- **Evidence/licence reviewers**: able to check EV-IDs against the original text/scope entry by entry, sources and licences, privacy/large-file boundaries; may be a maintainer with relevant ability or a second-domain reviewer.
- **Maintainers**: responsible for process, labels, catalog synchronization, validation, credit recording and executing downgrade/retraction; maintainer status cannot replace domain review or two-person review.
- Contributors may recommend reviewers, but maintainers must confirm their independence and absence of conflicts of interest; first-time review volunteers should have their background confirmed by maintainers.

### 4.2 Conflicts of interest and recusal (who cannot review)
- **Authors, co-authors, direct collaborators in the same project/team, supervisors/students, those with employment/funding/commercial interests or family/friendship ties** must not sign as independent reviewers for that card or PR; they may comment, but must not count toward the independent review in `reviewed_by`.
- Participants should proactively declare conflicts of interest; if unavoidable, disclose them in the PR/review record and have maintainers appoint another conflict-free reviewer to make up the number. Review signatures with concealed conflicts are invalid.

### 4.3 Two-person review
- `reviewed`: at least **1** non-author independent domain reviewer signs + `reviewed_at`.
- `verified`: at least **2** independent reviewers (domain reviewer + evidence/licence reviewer, or domain + second domain), **all non-authors/co-authors/direct collaborators**, and the same person cannot hold both roles; both handles go into `reviewed_by`, the PR/review record states each role, date and corresponding commit, and `reviewed_at` takes the last signature date.
- With only 1 reviewer, author self-review, or no qualified frozen evidence: keep at most `reviewed`/`diagnostic_only`/`draft`, and **never mark `verified`**. If maintainers/domain volunteers lack time, prefer keeping a lower status over signing on someone's behalf.

### 4.4 Retraction, downgrade and objections
- **Author-initiated retraction**: may request retraction/downgrade at any time via Issue/PR or by contacting maintainers; maintainers stop merging, change an already-stored card to `deprecated` (with reason) or downgrade it to `draft`/`diagnostic_only`, keeping history records and credit.
- **Third-party objections**: may raise specific issues with maintainers (which EV/value/acceptance criterion is wrong); do not paste sensitive/private material in public Issues; for privacy or security matters, first contact maintainers through the private channel in the repository's public maintainer information; if no private channel is configured, state only "need to contact maintainers" without disclosing details.
- **Maintainer-initiated downgrade**: when false/erroneous citations, overstatement, non-reproducibility, licence/privacy problems or invalid acceptance are found, maintainers may immediately downgrade `verified`/`reviewed` to `draft`/`diagnostic_only`/`deprecated` and synchronize the catalog; record the reason in `status_reason`/PR without leaking sensitive details; if necessary, first restrict or remove sensitive content, then add the record.
- **Traceability**: downgrade/deprecation does not delete existing ids, history or `status_reason`; when conditions are met again, re-upgrade through the normal review process, not by merely editing the status field.

## 5. Review record template (copy into PR / Issue comments)

```text
Card id / corresponding commit:
Reviewer (GitHub handle or name) / role: domain reviewer / evidence & licence reviewer / maintainer
Review date (YYYY-MM-DD):
Conflict-of-interest statement: I am not an author, co-author or direct collaborator on the same project; no undisclosed conflicts of interest.
Check result: pass / changes needed / returned
- Problem card P1–P10 or recipe card R1–R9: item-by-item conclusions (list the EV-IDs, case ids, frozen files/hashes checked)
- Recommended status (not an automatic upgrade):
- verified two-person review second reviewer (if applicable) / role / date:
- Items still required and re-verification conditions:
```

## 6. Pre-submission self-check commands (offline, read-only)

```powershell
.\.venv\Scripts\python.exe scripts\validate_problem_library.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
.\.venv\Scripts\python.exe tests\test_problem_library.py
```

- When touching `cases/catalog.yaml` or the case index, also run `.\.venv\Scripts\python.exe tests\test_case_library.py`.
- Passing the commands above only means programmatic validation and public hygiene pass; **domain review, independence, checking original citations and two-person review are still performed manually according to this checklist**.
- Public files accept UTF-8 text only; `--ci` checks private paths, obvious credentials, large binaries/disallowed suffixes and local Markdown links. GitHub Actions offline validation is enabled (PR/push main, see [.github/workflows/README.md](../.github/workflows/README.md)); actual runs must be confirmed on the Actions page after push, and CI does not replace human review.
