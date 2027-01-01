# Contributing

[English](CONTRIBUTING.en.md) | [简体中文](CONTRIBUTING.md)

Thank you for helping make the CFD problem library and solution library better! **You can contribute without writing code**: just fill in an Issue form and maintainers will help turn it into a card; contributors familiar with Git can copy a template and open a PR directly.

## Where you can contribute

CFDAutoPipe is a local CFD **evidence-recording and workflow platform** (a local execution, per-run approval, evidence and read-only workbench layer for Fluent/STAR), not a single-host plugin; it does not generate general-purpose cases, does not embed an LLM/AI model and is not a solver replacement. **There is currently no validation-grade result; 2D laminar cylinder Re=100 validation is the next mainline (unfinished; no pass is pre-written).** Contributors can choose the layer that suits them:

| Layer | Directory/entry | Typical contributions |
|---|---|---|
| Core library | `cfdautopipe/` | Validation, planning, solver adapters, evidence/approval, reports, document normalization |
| CLI / batch | `cfdautopipe/cli.py`, `batch_run.py`, `scripts/` | Command-line workflows, offline validation, safe batch execution |
| MCP | `cfdautopipe/mcp_server.py` | Read-only/gated tools, resources, prompts |
| Workbench | Current main workbench: `cfdautopipe/workbench_api.py` + `integrations/dsh/...` (including the public read-only UI adapter); `webui/` is the older NiceGUI prototype (`legacy`) | Read-only progress/results/knowledge/artifacts/Plan B research-asset views; the older prototype is backup/feature comparison only |
| Knowledge base | `knowledge/problems/`, `knowledge/recipes/`, `docs/` | Physics problems, solution methods/recipes, evidence reviews, documentation |
| Host adapters (optional) | `integrations/` | DSH and other workbench/UI integrations; not the project core, and contributors are not required to write plugins |

If you come from a Web, CFD, HPC or AI-assistant background, pick a layer from the table above; you do not need to learn DSH plugins first.

## Read these first

- [5-minute contribution walkthrough](docs/QUICKSTART_CONTRIBUTING.en.md) (first visit: Issue form → template → validation → PR/DCO → review → credit; includes filled-in examples)
- [Contributing guide: problems and recipes](docs/CONTRIBUTING_GUIDE.en.md) (workflow, content boundaries, licence/DCO, review criteria)
- [Knowledge-base review checklist](knowledge/REVIEW_CHECKLIST.en.md) (required checks for problem/recipe cards, status upgrade/downgrade conditions, who may review, two-person review, conflicts of interest, retraction)
- [Community problem library](knowledge/problems/README.md) (Chinese; what the problem is: `knowledge/problems/cards/*.yaml`)
- [Community recipe/solution library](knowledge/recipes/README.md) (Chinese; how to solve it: `knowledge/recipes/cards/*.yaml`, multiple recipes per problem are allowed)
- [Report language style guide](docs/REPORT_STYLE_GUIDE.en.md) (plain-language rules, status vocabulary and prohibited wording for reports, README files and UI text; [中文](docs/REPORT_STYLE_GUIDE.md))
- [External replication guide](docs/external_replication_guide.md) (reproducible offline flow, environment requirements, how to submit a reproduction; real solving needs a local commercial licence and approval, offline/fake runs do not) and the [reproduction report issue form](.github/ISSUE_TEMPLATE/reproduction_report.yml)

## Shortest path

```text
Issue form (problem/recipe/benchmark/bug/feature)
   → maintainer triage and labelling
   → PR or maintainer transcribes from the template (preserving contributor credit)
   → automated validation (offline scripts / CI)
   → domain volunteer review
   → merge, apply status label, record credit
```

1. **Submit an Issue**: on the repository Issues page (`https://github.com/PolarisRen/cfd-ai-infra/issues`), choose the matching form ([.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/)). Post only public-safe summaries, physical setup, target quantities/acceptance criteria, DOI/links and verified EV-IDs; **do not upload or paste private/controlled/unauthorized material, full-text literature/figures, local paths, secrets or large binaries**.
2. **Or open a PR directly**:
   - Copy [templates/problem/problem.yaml](templates/problem/problem.yaml) to `knowledge/problems/cards/<id>.yaml` and register it in [knowledge/problems/catalog.yaml](knowledge/problems/catalog.yaml) (fields must match the card);
   - Copy [templates/recipe/recipe.yaml](templates/recipe/recipe.yaml) to `knowledge/recipes/cards/<id>.yaml` and register it in [knowledge/recipes/catalog.yaml](knowledge/recipes/catalog.yaml);
   - Link problems and recipes in both directions (problem `related_recipes` ↔ recipe `problem_ids`); run locally before submitting:

     ```powershell
     .\.venv\Scripts\python.exe scripts\validate_problem_library.py --ci
     .\.venv\Scripts\python.exe tests\test_problem_library.py
     ```

   - Fill in the [PR template](.github/pull_request_template.md); for Git commits, `git commit -s` is recommended to add DCO `Signed-off-by` (see the contributing guide).
3. **State the status truthfully**: definitions of `proposed` / `draft` / `diagnostic_only` / `reviewed` / `verified` / `deprecated` are in the two READMEs and the [review checklist](knowledge/REVIEW_CHECKLIST.en.md). **Unverified contributions must not be marked `verified`**; if you only ran something but it did not converge or did not pass acceptance, it can only be `diagnostic_only` or `draft`; `reviewed` requires independent review by a non-author, and `verified` requires two-person review and frozen evidence; authors cannot self-assess.
4. **Review and merge**: maintainers check whether the content is public-safe, whether citations/evidence are real, whether the status is overstated, and whether links to `cases/` and EV-IDs are consistent; domain volunteers verify the technical content and conflicts of interest against the [review checklist](knowledge/REVIEW_CHECKLIST.en.md). Authors may request retraction/downgrade; maintainers may downgrade or mark `deprecated` according to the rules. After merge, credit/attribution is recorded according to the contribution.

## External reproduction and reports

- Follow the [external replication guide](docs/external_replication_guide.md) for the offline/fake flow (no licence needed), or reproduce with a real solver when a local commercial licence and per-run approval are available; submit a public-safe reproducible summary through the [reproduction report issue form](.github/ISSUE_TEMPLATE/reproduction_report.yml).
- **A reproduction report is not self-certification**: it does not change `verified` status and cannot claim validation-grade, formal/signed-off GCI, convergence/grid independence, "independently validated" or "AI-validated". External independent reproduction has not yet been performed; real solving needs a licensed Fluent/STAR-CCM+ local installation and approval, while offline/fake tests verify orchestration/data contracts only.

## Content boundaries (must read)

- **Allowed**: your own problem descriptions/summaries, physical models and dimensionless parameters, your own (public-safe) mesh/method steps, DOI/arXiv/publisher/institution public links, verified EV-IDs from `knowledge/evidence/`, and a small amount of necessary values and caveats from public benchmarks.
- **Not allowed**: controlled/sensitive/private/unpublished data, unauthorized third-party PDF full texts/figures/large excerpts, personal sensitive information, API keys/passwords/private addresses, large binaries (CAD/mesh/case/PDF/images/archives), treating unverified leads as verified, or moving private projects or run artifacts into the public repository.
- If public data/code is needed, place it in a licensed, independent public data repository/DOI and link it from the problem/recipe card; data and code licences are declared separately and do not automatically inherit the documentation licence.

## Licence, DCO and credit

- **Licence (settled)**: community problem cards/recipe cards, documentation and report templates use **CC-BY-4.0**; code/scripts use **GPL-3.0-or-later**. Current seed/template cards are `license: CC-BY-4.0`. If a card contains third-party content that cannot be redistributed under CC-BY, keep `license: pending` and explain in `license_note`; do not license third-party material on their behalf.
- **Contributors retain copyright in their own original content**, and agree to publish the parts they own under the repository licences above; third-party material must not be brought in unless the licence is compatible and it is noted in the card (by default, uploading full texts/figures is prohibited).
- **DCO**: for each commit, `git commit -s` with `Signed-off-by: Your Name <you@example.com>` is recommended (or put the same sign-off in the PR description for maintainers to tidy up); it certifies that you have the right to submit the content. For contributions transcribed from Issues, maintainers record the source and attribution in the commit/card.
- **Credit / Citation**: `authors` lists contributor names or GitHub handles (no need to publish email/affiliation); citation format is in the two READMEs. Contributions to substantive methods, reproducible evidence or important review are recorded in the author list/acknowledgements/release notes; whether this constitutes academic authorship is judged by actual contribution, and DCO does not equal academic authorship.
- Citation policy follows [knowledge/CITATION_POLICY.en.md](knowledge/CITATION_POLICY.en.md): external facts use only verified EV-IDs or are explicitly marked "unverified"; never fabricate DOIs/page numbers/values.

## Items needing maintainer/community decisions

- Confirmation of the maintainer and domain-review volunteer list/qualifications, seed-card attribution (currently `authors: PolarisRen`) and reviewer confirmation (`reviewed_by` is still empty);
- URL synchronization after official GitHub repository publication/migration (currently known as `https://github.com/PolarisRen/cfd-ai-infra`; the Issue forms' `config.yml` `contact_links` point to that repository home page and Issues), label creation and `config.yml` re-check;
- Whether DCO is mandatory (currently recommended in this repository), whether independent reproduction is required for `verified`; offline validation CI is enabled (fixed action commit SHA and PyYAML hash lock, see [.github/workflows/README.md](.github/workflows/README.md)); organization/repository Actions policies and runner availability still need confirmation after push;
- The intake and review process for external independent reproduction, and whether/how it affects cards or project statements, still needs definition; **no external independent reproduction has yet been performed, and it must not be self-labelled "validated"**;
- Separate licensing scheme for future public data repositories/third-party material (if a card unsuitable for CC-BY appears, keep `pending` and explain).

For detailed explanations, template fields, status mapping and review checklist, see [docs/CONTRIBUTING_GUIDE.en.md](docs/CONTRIBUTING_GUIDE.en.md).
