# Contributing Guide: Problem Library and Solution/Recipe Library

[English](CONTRIBUTING_GUIDE.en.md) | [简体中文](贡献指南_问题与解法.md)

> For all CFD users, students, engineers and researchers willing to contribute. **You can submit without writing code**: just fill in an Issue form; maintainers will triage and help turn it into a card.
>
> **First time here?** Start with the [5-minute contribution walkthrough](QUICKSTART_CONTRIBUTING.en.md) (Issue form → template → validation → PR/DCO → review → credit, with filled-in examples); for pre-submission self-checks and item-by-item review criteria see the [knowledge-base review checklist](../knowledge/REVIEW_CHECKLIST.en.md).
>
> This guide is public collaboration documentation; it contains no private data, local paths or unpublished case information. The governing citation rules are [knowledge/CITATION_POLICY.en.md](../knowledge/CITATION_POLICY.en.md).

## 1. Distinguish four concepts first

| Layer | Location | Answers | Examples | Maintained by |
|---|---|---|---|---|
| Problem card | [knowledge/problems/](../knowledge/problems/README.md) (Chinese) | **What the physical problem is** (what): geometry/properties/boundaries, equations/dimensionless numbers, target quantities, acceptance criteria, known pitfalls | 2D cylinder Re=100; 3D finite wing Re=1000; 3D added mass PMM | Community contributions + domain review |
| Recipe/solution card | [knowledge/recipes/](../knowledge/recipes/README.md) (Chinese) | **How to solve it** (how): solver/model/mesh/numerical settings/post-processing/evidence/limitations | The same problem may have multiple recipes: Fluent, analytical, literature methods, other solvers | Community contributions + domain review |
| Literature evidence | [knowledge/evidence/](../knowledge/evidence/) | **Verified original sentences/values/locations** from external literature/benchmarks (EV-ID) | `QU-2013-007`, `PANDI-MITTAL-2023-005` | Knowledge-base maintainers; **this process does not change evidence content** |
| Local case | [cases/README.md](../cases/README.md) / `cases/catalog.yaml` | How far this repository/machine has actually got (draft/in progress/diagnostic only/accepted/external benchmark) | `cylinder2d_re100` (diagnostic_only) | Case maintainers; private projects and run artifacts are not publicly uploaded |

In one sentence: **a problem is not bound to one solution method; each recipe gives its own evidence and limitations; literature facts must trace back to EV-IDs; local case status does not automatically upgrade a problem/recipe to verified.**

## 2. Status enums and "no overstatement" rules

### 2.1 Problem card statuses (`knowledge/problems`)

| status | Fixed label | Meaning | Entry conditions |
|---|---|---|---|
| `proposed` | Proposed (lead/to be organized) | Idea/lead only | Public source / can be claimed for write-up |
| `draft` | Draft / pending review | Organized per template but not yet reviewed | Fields complete, citation/licence initial check passed |
| `reviewed` | Problem definition reviewed (does not mean a validated solution exists) | At least 1 non-author independent domain reviewer has reviewed the problem definition/scope/citations | `reviewed_by`, `reviewed_at` required (no self-review); **does not mean a validated solution exists** |
| `verified` | Verified (at least one linked recipe accepted) | Problem definition reviewed and at least one linked recipe is `verified` | Satisfies reviewed conditions + a `verified` recipe in `related_recipes` + two-person review completed |
| `deprecated` | Deprecated / merged | Superseded/merged/retracted; history retained | State the replacement id or reason |

### 2.2 Recipe card statuses (`knowledge/recipes`)

| status | Fixed label | Meaning | Entry conditions / prohibitions |
|---|---|---|---|
| `proposed` | Proposed (idea/unverified) | Method idea/route only | Not implemented or not run; cannot be cited as a result |
| `draft` | Draft (method recorded, not accepted) | Method organized but not reproduced/accepted | May record literature method background; must not be `verified` |
| `diagnostic_only` | Diagnostic only (not accepted; not a validation conclusion) | Runs/data exist but not converged, not saturated or not passing preset acceptance | At least one non-`none` validation evidence entry; clear reason for non-acceptance |
| `reviewed` | Method reviewed (does not mean accepted) | At least 1 non-author independent domain reviewer has reviewed the method/settings wording | `reviewed_by/at` required (no self-review); still must not be called a validated result |
| `verified` | Accepted (with frozen evidence and review records) | Preset acceptance/tolerance passed, evidence frozen, two-person independent review completed | Non-empty `reviewed_by/at` + at least one qualified evidence item: `case_record` pointing to a `verified` case in `cases/catalog.yaml`, or `snapshot/result_json/report` pointing to genuinely existing files in repository-allowed public directories (`cases/`, `knowledge/`, `benchmarks/`, `docs/`); if acceptance not passed, must not write verified; for two-person review and recusal see [review checklist](../knowledge/REVIEW_CHECKLIST.en.md) |
| `deprecated` | Deprecated / superseded | Obsolete / superseded by a new recipe | Keep history and reason; no longer recommended |

> The validator rejects: `verified` without `reviewed_by/at` or without qualified evidence; a `case_record` pointing to a case that is only `diagnostic_only`/`in_progress`; `reviewed` without reviewer/date; a problem card `verified` without a `verified` linked recipe; catalog and card status/summary mismatch; dangling case/EV/recipe references. **Automated validation only performs programmatic consistency checks and is not domain review.**

### 2.3 Mapping to `cases/catalog.yaml`

| `cases` status | Problem/recipe statuses allowed | Notes |
|---|---|---|
| `draft` | Problem `proposed`/`draft`; recipe `proposed`/`draft` | Draft stage; must not be marked verified |
| `in_progress` | Problem usually `draft`; recipe `draft`/`proposed` | Intake/offline diagnostics do not count as acceptance |
| `diagnostic_only` | Recipe `diagnostic_only` (recommended) or `draft` | Diagnostic only; not a validation conclusion; cannot serve as qualified case evidence for a `verified` recipe |
| `verified` | Recipe may become `verified` after meeting its own acceptance + review; problem needs at least one verified recipe to become `verified` | No automatic upgrade |
| `reference` | External benchmarks can support problem citations/comparisons; a recipe must independently reproduce and pass acceptance to be `verified` | External reference is not a locally verified recipe |

For finer mapping see [knowledge/problems/README.md](../knowledge/problems/README.md) (Chinese) and [knowledge/recipes/README.md](../knowledge/recipes/README.md) (Chinese).

## 3. Submitting without writing code: the Issue form route

```text
① Choose an Issue form (Problem / Recipe / Benchmark / Bug / Feature)
        ↓
② Maintainers triage, deduplicate, label (needs-triage → needs-review / needs-evidence / accepted)
        ↓
③ Maintainers or contributors organize into a PR per template (Issue submitter retains credit; no YAML knowledge needed, maintainers transcribe)
        ↓
④ Automated validation: scripts/validate_problem_library.py --ci + tests/test_problem_library.py (offline, read-only)
        ↓
⑤ Domain volunteers review: physical definition/evidence/status/licence and boundaries (may request additions or downgrade status)
        ↓
⑥ Merge, synchronize catalog/card, apply labels, record credit / citation by contribution
```

1. Open the repository Issues page (currently known repository `https://github.com/PolarisRen/cfd-ai-infra`, subject to the official address after maintainer release/migration) → New issue → choose a form under [.github/ISSUE_TEMPLATE/](../.github/ISSUE_TEMPLATE/):
   - [Problem card](../.github/ISSUE_TEMPLATE/problem.yml): propose/refine a physical problem;
   - [Recipe card](../.github/ISSUE_TEMPLATE/recipe.yml): share a solution idea/setup/experience;
   - [Benchmark](../.github/ISSUE_TEMPLATE/benchmark.yml): recommend a public benchmark/reference data (citations/links only; no PDF/data uploads);
   - [Bug](../.github/ISSUE_TEMPLATE/bug.yml): issues in the problem library/templates/validator/documentation;
   - [Feature](../.github/ISSUE_TEMPLATE/feature.yml): workflow, schema or tooling improvements.
2. Fill in either Chinese or English. **Not knowing YAML/Git is fine**: state as clearly as possible "problem/method/source/boundaries/desired status"; maintainers will organize it into a template card and keep your attribution (if you wish).
3. **Post only public-safe text summaries** in Issues: physical setup, dimensionless numbers, formulas/definitions, your own summary, DOI/arXiv/public links, verified EV-IDs. **Do not upload or paste private data, controlled material, unauthorized literature full texts/figures, local paths, secrets or large binaries** (GitHub Issue history is public and permanently searchable).
4. After triage, maintainers may: accept directly as `proposed/draft`; invite domain volunteers to review; or explain that it is not currently suitable for the public library (missing licence/evidence/too broad). Labels and response times are handled best-effort by maintainers according to availability (labels must be created by maintainers in the repository, see §8).
5. Want faster merge? If familiar with Git, open a PR per §4; otherwise you can still join technical discussion and review after maintainer transcription.

## 4. PR route (for those who know YAML/Git)

1. Fork/branch; one PR focuses on one problem or recipe; **do not overwrite others' recipes**: new methods for the same problem use a new id + bidirectional links in `related_recipes`/`problem_ids`.
2. Copy templates:
   - Problem: [templates/problem/problem.yaml](../templates/problem/problem.yaml) → `knowledge/problems/cards/<id>.yaml`; register matching fields in the `problems:` list of [knowledge/problems/catalog.yaml](../knowledge/problems/catalog.yaml) (id, title, status/label, type, domain, summary, file, relation lists, updated).
   - Recipe: [templates/recipe/recipe.yaml](../templates/recipe/recipe.yaml) → `knowledge/recipes/cards/<id>.yaml`; register matching fields in the `recipes:` list of [knowledge/recipes/catalog.yaml](../knowledge/recipes/catalog.yaml).
3. Field descriptions are in template comments, [problem.schema.json](../knowledge/problems/schema/problem.schema.json), [recipe.schema.json](../knowledge/recipes/schema/recipe.schema.json); key fields:
   - Problem card: physical regime, equations, dimensionless groups, geometry/boundaries/properties, target quantities (name + definition + unit), reference/acceptance, known pitfalls, evidence/case/recipe relations, authors/source/licence/review.
   - Recipe card: `problem_ids`, approach type, solver, method summary, mesh/geometry, model/turbulence, numerical settings, post-processing, `validation_evidence`, limitations/pitfalls, evidence/cases, authors/source/licence/review.
4. Cite only genuinely existing `related_evidence` EV-IDs (in `knowledge/evidence/*.yaml`), `related_cases` (in `cases/catalog.yaml`), `related_recipes` (in `knowledge/recipes/catalog.yaml`). Do not fabricate DOIs/page numbers/values; mark uncertain items "to be confirmed/unverified" and do not put them in `related_evidence`.
5. Local validation (offline, no solver/network needed):

   ```powershell
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py
   .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
   .\.venv\Scripts\python.exe tests\test_problem_library.py
   ```

   `--ci` additionally checks public files for local absolute paths, obvious credentials, large binaries/disallowed suffixes and local Markdown links; it does not replace domain review.
6. Fill in [.github/pull_request_template.md](../.github/pull_request_template.md); use `git commit -s` to add `Signed-off-by` (DCO, see §6); offline validation CI is enabled, see §7.
7. Maintainers/domain volunteers review against the [knowledge-base review checklist](../knowledge/REVIEW_CHECKLIST.en.md); **only when review passes and evidence meets the bar do maintainers change the status to `verified` (or authorize the author to change and re-verify)**. `reviewed` requires at least 1 non-author independent domain reviewer; `verified` requires 2 independent reviewers (domain + evidence/licence or second domain) and frozen evidence; authors/co-authors/direct collaborators must recuse themselves and cannot self-review or sign on behalf of others.

## 5. Public / non-public: content and data red lines

**Can be submitted (public-safe)**

- Your own problem descriptions, physical explanations, dimensionless parameters, equations/boundaries/acceptance-criteria summaries;
- Your own (public-safe) methods, mesh/time-step strategies, convergence/uncertainty experience and failure lessons;
- Verified EV-IDs; bibliographic records of public papers, DOI/URL/arXiv/publisher links and a small amount of necessary values (noting source/table number);
- Leads explicitly marked "unverified/to be checked" (put in text notes or the `reasoning` evidence type; do not pose as verified);
- Links and licence notes for public benchmarks/datasets (do not copy large excerpts/data).

**Prohibited**

- Controlled, sensitive, military/export-controlled, internal/private or unauthorized data, geometry, meshes, cases, reports, results, literature full texts/figures/large excerpts;
- Local paths/machine names/user names, internal institution names/project codes, API keys/tokens/passwords/private URLs, personal sensitive information (do not include emails/phone numbers unless necessary; Git commit emails are voluntarily published by contributors);
- Large binaries/attachments: PDF, Word/PPT/Excel, CAD (STEP/x_t, etc.), mesh/case/.sim/.cas/.h5, images/archives; this repository's public problem/recipe library accepts only UTF-8 text (`.yaml/.md/.json/.py`, etc.);
- Value tables moved from private cases/unpublished reports or treated as public benchmarks (confirm authorization and public-safety first);
- Any exaggerated wording such as "validated/experimentally validated/engineering-ready"; writing `verified` when not accepted.

If public data/code is needed: place it in an independent public data repository/DOI/code repository with a clear licence and link it in the card; do not stuff it directly into this library. For literature facts and numerical citation policy see [knowledge/CITATION_POLICY.en.md](../knowledge/CITATION_POLICY.en.md) and [knowledge/README.en.md](../knowledge/README.en.md); **this process does not modify existing verified content in `knowledge/evidence/`**.

## 6. Licence, DCO, attribution and citation

### Licence (settled)

- Community problem cards/recipe cards, documentation and report templates use **CC-BY-4.0**; code/scripts use **GPL-3.0-or-later**. Current seed/template cards use `license: CC-BY-4.0`, and the problem/recipe catalogs use `default_license: CC-BY-4.0`.
- If a card contains third-party content unsuitable for redistribution under CC-BY, keep `license: pending` and state the reason in `license_note`; third-party material is not automatically included and must not be relicensed without authority. `license: other` requires an explanation in `license_note`.
- Contributors retain copyright in their own original content and agree to publish the parts they own under the repository licences above; do not submit third-party content you have no right to license. Rights/licences of third-party literature evidence (`knowledge/evidence/`) remain unchanged and are not altered by this decision.

### DCO (Developer Certificate of Origin)

- Recommended for each commit: `git commit -s`, with `Signed-off-by: Your Name <you@example.com>` in the message; or put the same sign-off in the PR description for maintainers to tidy up. It means you have the right to submit the contribution under the repository licence and that the content is original/authorized.
- Issue transcription (for contributors unfamiliar with Git): maintainers record the contributor's name or handle in the commit/card `authors`/`source`; if the contributor wishes, maintainers may add `Contributed-by`/acknowledgement in the merge message. Whether DCO is mandatory is finally decided by maintainers (currently recommended in this guide).
- Contributors do not need to publish real emails/affiliations; card `authors` may use a name or GitHub handle. Git commit emails enter public history, so use an address you are willing to publish.

### Credit / Citation

- Card `authors` records actual contributors (name/GitHub handle; roles may be described in `source`/PR description); do not list people who have not agreed as authors; current seed cards have `authors: PolarisRen` (reviewers still to be confirmed).
- Recommended citation formats (to be completed once the official repository URL/DOI is settled):
  - Problem card: `Problem card <id> (CFDAutoPipe community problem library; contributors as listed in the card's authors; accessed <date>)`
  - Recipe card: `Recipe card <id> (CFDAutoPipe community recipe library; status: <status>; contributors as listed in the card's authors; accessed <date>)`
- Substantive contributions (new methods/analytical solutions, reproducible evidence, domain review, tools/validation) are recorded in PR descriptions, release notes, contributor lists or acknowledgements; academic authorship is judged by actual contribution, and **DCO/submitting an Issue does not equal academic authorship**.
- External literature retains original author attribution and EV-IDs; community cards are not peer-reviewed papers, and `verified` only means this library's agreed acceptance has passed, not external experimental/authoritative validation. Unverified recipes must not be described as "validated" in papers/reports.

## 7. Automated validation and GitHub Actions

- **Currently executable offline** (no network/solver/Fluent needed; does not write business data):
  - `scripts/validate_problem_library.py [--ci] [--json]`: validates problem/recipe catalogs and card schema/status/references/bidirectional links, templates, and with `--ci` public hygiene (local absolute paths, credential patterns, large binaries/suffixes, local Markdown links). Implementation in [cfdautopipe/problem_library.py](../cfdautopipe/problem_library.py).
  - `tests/test_problem_library.py`: offline unit tests covering seeds/templates/schema/status consistency, no verified without validation, reference existence, private-path/credential scanning, etc. (temporary directories; does not pollute the real library).
- **GitHub Actions enabled (offline validation)**: [.github/workflows/validate-problem-library.yml](../.github/workflows/validate-problem-library.yml) runs `validate_problem_library.py --ci --json` and `tests/test_problem_library.py` on PRs and pushes to `main`; it installs only hash-locked PyYAML, not heavy project dependencies, and does not start Fluent/solvers. The maintainer process for upgrading action SHAs/dependency locks, runner policy confirmation and permission notes are in [.github/workflows/README.md](../.github/workflows/README.md). Real run results must be confirmed on the GitHub Actions page after push.
- Schema JSON files: [problem.schema.json](../knowledge/problems/schema/problem.schema.json), [recipe.schema.json](../knowledge/recipes/schema/recipe.schema.json); catalog schemas are in the same directories. If `jsonschema` is installed, Draft 2020-12 validation can additionally be used; the offline CLI itself depends on no third-party online service.

## 8. Review checklist (maintainers/domain volunteers)

> Item-by-item criteria, status upgrade/downgrade conditions, review record template, who may review/recusal/two-person review/retraction rules are governed by the [knowledge-base review checklist](../knowledge/REVIEW_CHECKLIST.en.md); below is the shortest checklist.

- [ ] Is the problem/recipe **public-safe**: no private/controlled/unauthorized material, no local paths/credentials/large binaries, no personal sensitive information.
- [ ] Does it duplicate existing problems/recipes? Can it be merged, or linked as a new recipe to the same problem?
- [ ] Problem card essentials: physical definition and regime, geometry/boundaries/properties/dimensionless numbers, target-quantity definitions and statistical conventions, acceptance criteria and reference, known pitfalls/scope, reproducibility information.
- [ ] Recipe card essentials: solver/version and implementation status, method/model, numerical settings and post-processing, validation evidence, truthful status, limitations/known pitfalls, reproduction steps or gaps.
- [ ] Do literature values/facts come only from verified EV-IDs, or are they explicitly marked "unverified leads"? Any fake DOI/fake citation/secondary quotation treated as primary evidence? Is the card's wording within the EV's `claim`/`scope`?
- [ ] Is the recipe status **truthful**: idea only `proposed`; not reproduced/accepted `draft`; run but not converged/saturated `diagnostic_only`; `reviewed` only means method reviewed; never `verified` without passing acceptance.
- [ ] If claiming `verified`: are `reviewed_by/at` genuine? Is there qualified evidence (`verified` case_record or genuinely frozen files in allowed public repository directories)? Are acceptance criteria/tolerances/statistical windows/mesh/time step/uncertainty clearly stated?
- [ ] Who is reviewing / is there two-person review: `reviewed` at least 1 non-author independent domain reviewer; `verified` at least 2 independent reviewers (domain + evidence/licence or second domain). Authors, co-authors and direct collaborators must not self-review/sign on behalf of others; conflicts of interest must be recused or disclosed and offset by another independent reviewer.
- [ ] Is the relation to `cases/` correct (no diagnostic_only described as validation success; reference not treated as a locally validated result)?
- [ ] Are licence/source/authors/attribution clear, without infringing third-party rights; is the content card `CC-BY-4.0` (or containing third-party content with `pending` explained in `license_note`)?
- [ ] Catalog and card fields agree, problem/recipe links are bidirectional, EV/case/recipe references exist; `validate_problem_library.py --ci` and `tests/test_problem_library.py` pass.
- [ ] Contributor credit/DCO (if required) recorded; PR description complete.
- [ ] Downgrade/retraction: authors may request retraction/downgrade; when false citations, overstatement, licence/privacy problems or invalid acceptance are found, maintainers may immediately downgrade or mark `deprecated` and state the reason in `status_reason` (without publishing sensitive details), synchronizing card and catalog.

## 9. Items still needing maintainer/community decisions

1. **Attribution and maintainers**: seed card `authors` are marked `PolarisRen`; division of labour among reviewers and domain review volunteers (external flow/hydrodynamics/turbulence/meshing, etc.), review response/escalation rules and `reviewed_by` confirmation.
2. **Official GitHub organization/repository URL**: currently known repository `https://github.com/PolarisRen/cfd-ai-infra`; Issue templates' `config.yml` `contact_links` already point to that repository home page and Issues page; after official release/migration, Issue links in the documentation and repository URL/DOI in citation formats must be updated accordingly.
3. **Licence exceptions**: whether third-party material cards unsuitable for CC-BY are accepted and how to keep `pending` and explain; separate licensing scheme for public data/code repositories (third-party figures/data are never included by default).
4. **Labels and templates**: labels used by Issue forms such as `problem`/`recipe`/`benchmark`/`bug`/`feature`, `needs-triage`, `needs-evidence`, `needs-review`, `accepted`, `credit` must be created in the repository; whether blank issues are allowed (current draft `blank_issues_enabled: false`).
5. **CI/compliance**: offline validation CI is enabled (`ubuntu-latest` + commit-SHA-pinned actions + PyYAML hash lock, see [.github/workflows/README.md](../.github/workflows/README.md)); organization/repository Actions policies and hosted runner availability still need maintainer confirmation after push; whether DCO is mandatory (recommended) and whether a CLA is required (not prioritized) remain to be decided; whether to add external tools for secret scanning (currently only the offline pattern scan).
6. **Seed card follow-ups**: reviewers and public source/acceptance confirmation for the four seed problems; public data/source authorization and whether to continue B-xxx 3D capability for the added-mass problem; whether finite-wing/cylinder benchmarks and simple test geometries get new public recipes/runnable implementations and validation evidence.
7. **Public data/code hosting**: if public data/meshes should accompany cards in future, which independent data repository/DOI and licence to use; this repository still accepts only text cards and public evidence links.

## 10. FAQ

**Q: I do not know YAML/Git; can I just submit an Issue?** Yes. Choose the matching form and write the summary/source/boundaries clearly; after triage, maintainers transcribe it per the template and preserve your credit (state how you want to be attributed in the Issue).

**Q: My case is not validated/not converged; can I submit it?** Yes, but it can only truthfully be marked `proposed`/`draft`/`diagnostic_only`, with failure/non-convergence experience and limitations clearly stated; it cannot be written as `verified`. Failure/diagnostic experience is itself valuable.

**Q: Can I upload paper PDFs, manual screenshots, tables or mesh files?** No (unauthorized full texts/figures + large-binary red lines). Write only your own summary + DOI/public links/EV-IDs; put public data in an independent licensed data repository and link it.

**Q: What if the same problem has multiple solvers?** Write the problem card once; create a recipe card with a distinct id for each method, link them bidirectionally via `related_recipes`/`problem_ids`, and record evidence and limitations for each.

**Q: How does a card go from `draft` to `verified`?** You cannot just change the status: first settle the acceptance criteria/tolerance and reference, then independent reviewers confirm qualified evidence (`verified` case or public frozen snapshot/result/report), complete two-person independent review, fill in `reviewed_by/at` and run validation; authors cannot self-review, and if conditions are not met keep `diagnostic_only`/`draft`/`reviewed`. See the [review checklist](../knowledge/REVIEW_CHECKLIST.en.md) for item-by-item conditions.

**Q: How should literature values be cited?** Use only verified EV-IDs from `knowledge/evidence/`; mark leads not in the library "unverified/to be checked"; do not fabricate DOI/page numbers/table values; do not treat `draft`/`diagnostic_only` recipes as peer-reviewed conclusions.
