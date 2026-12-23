# 5-Minute Contribution Walkthrough: Add a Physical Problem / Add a New Recipe to an Existing Problem

[English](QUICKSTART_CONTRIBUTING.en.md) | [简体中文](快速开始_贡献问题与配方.md)

> For first-time contributors: **you can contribute by filling in an Issue form even without knowing YAML/Git**; if you are familiar with Git, you can copy a template and open a PR directly.
> Companions: [contributing guide (full rules)](CONTRIBUTING_GUIDE.en.md), [knowledge-base review checklist](../knowledge/REVIEW_CHECKLIST.en.md), [problem library](../knowledge/problems/README.md) (Chinese), [recipe library](../knowledge/recipes/README.md) (Chinese).
>
> **One-sentence boundary**: submit only **public-safe text summaries** and content you own; do not paste private/controlled/unpublished data, local paths, secrets, personal sensitive information, unauthorized literature full texts/figures or large file attachments. Literature values cite only verified EV-IDs or are explicitly marked "unverified/to be confirmed". **Without passing the preset acceptance criteria, never write `verified`; authors cannot self-assess.**
>
> Current seed snapshot (2026-12-23): 6 problem cards, 8 recipe cards, 14 sources, 104 EV entries; all problems are `draft`, recipes are `draft`/`proposed`/`diagnostic_only`, 0 `reviewed`, 0 `verified` (counts/status are governed by the two `catalog.yaml` files and validator output).

## Route A: Add a physical problem (about 5 minutes; Issue form is shortest)

| Time | What you do | Output/destination |
|---|---|---|
| 0:00–1:00 | Open the repository Issues page (currently known repository `https://github.com/PolarisRen/cfd-ai-infra/issues`, subject to the maintainer's official release/migration) → New issue → choose the **Problem card / 问题卡** form ([.github/ISSUE_TEMPLATE/problem.yml](../.github/ISSUE_TEMPLATE/problem.yml)). First search whether the same problem already exists | Issue enters `problem` + `needs-triage` |
| 1:00–3:00 | Write a public-safe summary according to "Which fields to fill" below; not knowing YAML is fine | Maintainers will help turn it into a card |
| 3:00–4:00 | Maintainers triage/deduplicate/label, or you/maintainers copy [templates/problem/problem.yaml](../templates/problem/problem.yaml) to `knowledge/problems/cards/<id>.yaml` and register the same `id`, title, status, summary, relations and `updated` in [knowledge/problems/catalog.yaml](../knowledge/problems/catalog.yaml) | Card + catalog consistent; bidirectionally linked with existing recipes |
| 4:00–4:45 | If you open a PR directly: run validation locally, fill in the [PR template](../.github/pull_request_template.md), `git commit -s` to add DCO `Signed-off-by` (maintainer transcription preserves your credit) | Offline validation passes |
| 4:45–5:00 | Domain volunteers review against the [review checklist](../knowledge/REVIEW_CHECKLIST.en.md); after passing, maintainers synchronize status and record credit | Initially usually stays at `draft`/`proposed`; `reviewed` requires real independent review; `verified` additionally requires at least one `verified` recipe |

### Which fields to fill (Issue form → card fields)

| Issue field | Card field | What to state clearly |
|---|---|---|
| Problem title | `title` | One-sentence physical problem (with key qualifiers such as regime/Re) |
| Problem type | `problem_type` | `benchmark` / `application` / `method` / `open_question` |
| Physical problem, regime and governing equations | `summary`, `regime`, `governing_equations`, `nondimensional_groups`, `domain` | Geometry/dimensions, steady/unsteady, laminar/turbulent, compressible/incompressible, Re/Ma range, equations/models, dimensionless definitions |
| Geometry, boundary conditions, fluid properties and dimensionless numbers | `geometry`, `boundary_conditions`, `fluid_properties`, `nondimensional_groups` | Key scales, inflow/outflow/wall/symmetry/farfield, density/viscosity/equation of state; write "to be confirmed" if unknown |
| Target quantities: names, definitions, units and statistical conventions | `target_quantities` | For each quantity: `name`, strict `definition`, `unit` (`null` if dimensionless), time-average/rms/amplitude/statistical window; **rms is not amplitude** |
| Acceptance criteria and reference sources | `acceptance`, `source`, `related_evidence` (or "Reference sources/links" in the Issue) | What the reference is (verified EV-ID/public DOI link or "to be confirmed"), tolerance/acceptance conditions, whether the literature range is only a comparison rather than an automatic threshold |
| Known pitfalls and boundaries | `known_pitfalls` | Classic misuse/failure points; if none, write "none yet/to be confirmed" |
| Information needed for reproduction/review (optional) | Supplementary notes in `acceptance`/`source`/`known_pitfalls` | Domain size, boundary types, mesh/time step, initial/statistical windows, existing `related_cases` or public reproduction links; for private assets write "not public" |
| Reference sources/links | `source`, `related_evidence` | Only public links or genuinely existing EV-IDs; if unsure mark "unverified/to be checked"; **do not fabricate DOIs/page numbers/values** |
| Desired initial status | `status` + `status_reason` | Usually `proposed` or `draft`; do not self-enter `reviewed`/`verified` |
| Attribution/credit | `authors` | Name or GitHub handle; anonymous contributions may be transcribed by maintainers |

### Local validation, PR and DCO

```powershell
.\.venv\Scripts\python.exe scripts\validate_problem_library.py
.\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
.\.venv\Scripts\python.exe tests\test_problem_library.py
```

- `--ci` additionally performs public-hygiene checks: local paths, obvious credentials, large binaries/disallowed suffixes, local Markdown links. It **does not replace domain review**.
- Submission: one PR focuses on one problem (or one recipe); tick items in the [PR template](../.github/pull_request_template.md); `git commit -s` is recommended (DCO `Signed-off-by: Your Name <you@example.com>`). If you are not familiar with Git, maintainers can transcribe the Issue, keeping your attribution in `authors` (if you wish).
- Review: domain reviewers check item by item against the [review checklist](../knowledge/REVIEW_CHECKLIST.en.md); **`reviewed` requires at least 1 independent domain reviewer who is not an author**; `verified` additionally requires at least one linked recipe to be `verified` and the problem card to complete two-person review.
- Credit: substantive contributions are recorded in the card `authors`, PR/merge notes or release acknowledgements; DCO only certifies the right to submit and is not academic authorship.

## Route B: Add a new solution/recipe to an existing problem (shortest path)

One problem may have multiple recipes (Fluent, analytical, literature methods, other solvers/post-processing). **Do not overwrite someone else's recipe**: create a new recipe id and append it to the original problem card's `related_recipes`.

1. **First look at existing problems and recipes**: find the `problem_id` in the [problem library](../knowledge/problems/README.md) (Chinese) (e.g. `cylinder-re100-2d`) and check whether its `related_recipes` already has the same method, to avoid duplication.
2. **Submit a Recipe Issue form** ([.github/ISSUE_TEMPLATE/recipe.yml](../.github/ISSUE_TEMPLATE/recipe.yml)): state the linked problem id, approach type, solver/version, method and model, key numerical settings, post-processing, current validation status and evidence, desired status, limitations/failure lessons, reproduction steps. Write only a public-safe summary.
3. **Create the card + synchronize four places** (PR or maintainer transcription):
   - Copy [templates/recipe/recipe.yaml](../templates/recipe/recipe.yaml) to `knowledge/recipes/cards/<new-id>.yaml` and fill in `problem_ids: [existing-problem-id]`;
   - Register the recipe in [knowledge/recipes/catalog.yaml](../knowledge/recipes/catalog.yaml) (id, title, status, `problem_ids`, approach type, solver, summary, evidence/case links, `file`, `updated`);
   - Append `<new-id>` to the existing problem card's `related_recipes`;
   - Synchronize that problem's `related_recipes` and `updated` in [knowledge/problems/catalog.yaml](../knowledge/problems/catalog.yaml) (catalog and card fields must agree).
4. **State status truthfully**: idea only → `proposed`; method written up but not reproduced/accepted → `draft`; run but not converged/not cycle-saturated/not passing preset acceptance → `diagnostic_only` (at least one non-`none` evidence entry and a clear reason for non-acceptance); `reviewed` requires real independent domain review; `verified` requires `reviewed_by`/`reviewed_at` + qualified frozen evidence (the `case_record` of a `verified` case, or genuinely existing frozen files under `cases/`, `knowledge/`, `benchmarks/`, `docs/`) + two-person review.
5. **Validate and open a PR**: run the three commands above → describe differences/comparison with existing recipes in the PR template → DCO → review → credit. If you only edit the wording of an existing recipe, do not change its id/evidence; any substantive new method is always a new recipe.

## Filled-in template examples (fictional demonstrations, not in the library, not `verified`)

> The following are **fictional examples** that only demonstrate how to fill fields; they do not correspond to any real literature, data, case or validated result. When actually submitting, replace them with your public content or "to be confirmed". The numbers/references in the examples are intentionally left unfilled so they are not mistaken for verified evidence.

### Example A: problem card `example-lid-driven-cavity-2d` (`draft`)

```yaml
schema: cfdautopipe.community.problem.v1
id: example-lid-driven-cavity-2d
title: "Example (fictional): time-averaged velocity profile of 2D lid-driven cavity flow at Re=100"
status: draft
status_reason: "Example placeholder: problem description drafted, awaiting domain maintainer review; not linked to any validated recipe."
problem_type: benchmark
domain: [fluid_mechanics, internal_flow]
summary: "Example of a 2D incompressible laminar lid-driven cavity benchmark at Re=100, demonstrating field usage only."
regime: "2D, incompressible, laminar, steady (or time-averaged statistics when comparing); Re = rho*U_lid*L/mu = 100; example to be confirmed."
governing_equations: "2D incompressible Navier–Stokes equations + continuity equation; the example has no turbulence model."
nondimensional_groups:
  - "Re = rho*U_lid*L/mu (L is the cavity side length)"
geometry: "Square cavity of side L; coordinate system and lid direction to be confirmed in this example."
boundary_conditions: "Lid tangential velocity U_lid; no-slip on the other three walls; example, exact definition to be confirmed."
fluid_properties: "Incompressible Newtonian fluid, constant rho and mu chosen so that Re=100; example to be confirmed."
target_quantities:
  - name: u_midline
    definition: "Dimensionless profile u/U_lid of time-averaged horizontal velocity on the vertical centreline of the cavity (statistical/solution conventions to be confirmed)"
    unit: null
    note: "Example placeholder: mesh, time step and statistical window must be specified in the recipe and acceptance criteria."
acceptance: "To be confirmed: this example provides no reference values, tolerances or acceptance thresholds; requires verified EV-IDs or a public benchmark, then review confirmation."
known_pitfalls:
  - "Example placeholder: do not treat literature curves or schematic figures as automatic acceptance thresholds."
related_evidence: []
related_cases: []
related_recipes: []
authors: ["@your-handle"]
source: "Fictional example demonstrating template fields only; does not correspond to any real literature, case or data."
license: CC-BY-4.0
license_note: "Example card content defaults to CC-BY-4.0; code/scripts GPL-3.0-or-later; contains no restricted third-party material."
reviewed_by: []
reviewed_at: null
created: '2026-12-23'
updated: '2026-12-23'
tags: [example, cavity, lid-driven]
```

### Example B: new recipe for the same problem, `example-lid-driven-cavity-2d-demo-method` (`draft`, not reproduced)

```yaml
schema: cfdautopipe.community.recipe.v1
id: example-lid-driven-cavity-2d-demo-method
title: "Example (fictional): literature method summary for lid-driven cavity flow at Re=100 (not reproduced)"
status: draft
status_reason: "Demonstrates recipe fields only; the example is not implemented, not run and not accepted, and does not correspond to a real method or result."
problem_ids: [example-lid-driven-cavity-2d]
approach_type: literature_method
solver: "Example placeholder: external literature method summary (not an implementation in this library; no real source)"
summary: "Fictional example: demonstrates how to add a new recipe card for an existing problem; no validation conclusions."
method_summary: "Field demonstration only: state the method/equations/discretization idea, whether implemented in this library, and differences from existing recipes; this example has no real method."
mesh_and_geometry: "Example to be confirmed: mesh type/size, domain dimensions, mesh-independence plan; do not paste private files or local paths."
model_and_turbulence: "Example: 2D incompressible laminar flow (no turbulence model); exact model to be confirmed."
numerical_settings: "Example to be confirmed: time step/inner iterations/discretization schemes/convergence gating/budget; do not write unverified recommended values."
postprocessing: "Example to be confirmed: target-quantity extraction, statistical window/fitting, mesh/time-step sensitivity and uncertainty."
validation_evidence: []
limitations:
  - "Fictional example, not implemented, not run, not reproduced, not accepted; must not be used as a validation conclusion or automatic threshold."
known_pitfalls:
  - "Treating draft or literature background as a verified result."
  - "Treating example placeholder content as real literature or values."
related_evidence: []
related_cases: []
authors: ["@your-handle"]
source: "Fictional example demonstrating template fields only; no real provenance."
license: CC-BY-4.0
license_note: "Example card content defaults to CC-BY-4.0; code/scripts GPL-3.0-or-later; contains no restricted third-party material."
reviewed_by: []
reviewed_at: null
created: '2026-12-23'
updated: '2026-12-23'
tags: [example, recipe, cavity]
```

> Both examples avoid real values/citations and have status `draft`; **do not** copy them into the library as real cards. When actually submitting: use a meaningful slug for `id` (lowercase letters/digits/hyphens), link genuinely existing EV-IDs/cases/recipes, and fill in status and `status_reason` truthfully.
