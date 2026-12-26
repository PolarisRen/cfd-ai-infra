# CFDAutoPipe Knowledge Base (Public Edition)

[English](README.en.md) | [简体中文](README.md)

This directory is the entry point of the public knowledge base: **problem library + recipe/solution library + cited public evidence**.

Current public seed: **8 problem cards, 10 recipe cards** (44 verified evidence IDs); the cited public evidence files are under `evidence/`. Card status is governed by each `catalog.yaml`, the validator output and the card contents: all problem cards are `draft`, recipe cards are `draft`/`proposed`/`diagnostic_only`, with **0 `reviewed` / 0 `verified`**. New cards cover a 2D NACA 0012 high-Re steady RANS benchmark/diagnostic workflow and 3D thin-span cylinder mesh quality / Poly-Hexcore watertight trials (internal mesh trials only, not validation-grade).

> The public repository includes only the evidence subset cited by the public seed cards; the full internal evidence library, PDFs/external full texts and unpublished material are not distributed in this repository.

## Where to start

| I want to... | Start with |
|---|---|
| See which physical problems and statuses exist | [problems/README.md](problems/README.md) (Chinese) |
| See which solution methods/recipes exist for a problem | [recipes/README.md](recipes/README.md) (Chinese) |
| Submit my first problem in 5 minutes, or add a new recipe to an existing problem | [docs/QUICKSTART_CONTRIBUTING.en.md](../docs/QUICKSTART_CONTRIBUTING.en.md) |
| Read the full rules, red lines, licences and DCO | [docs/CONTRIBUTING_GUIDE.en.md](../docs/CONTRIBUTING_GUIDE.en.md) |
| Acceptance criteria: 5% engineering feasibility vs. academic validation | [docs/ACCEPTANCE_CRITERIA.en.md](../docs/ACCEPTANCE_CRITERIA.en.md) |
| Review cards and decide whether a status can be upgraded | [REVIEW_CHECKLIST.en.md](REVIEW_CHECKLIST.en.md) |
| Check the citation policy | [CITATION_POLICY.en.md](CITATION_POLICY.en.md) |
| Look up cited public evidence | [evidence/](evidence/) |
| Local validation (offline, read-only) | `python scripts/validate_problem_library.py --ci`, `python tests/test_problem_library.py` |

## Directory structure

```text
knowledge/
  README.md / README.en.md  # this file (Chinese / English)
  CITATION_POLICY.md / CITATION_POLICY.en.md  # citation/evidence-grade rules
  REVIEW_CHECKLIST.md / REVIEW_CHECKLIST.en.md  # problem/recipe review checklist and status upgrade conditions
  evidence/                 # verified evidence subset cited by public seed cards
  problems/                 # problem library: README, catalog.yaml, cards/*.yaml, schema
  recipes/                  # recipe library: README, catalog.yaml, cards/*.yaml, schema
```

## Rules (shortest version)

- **Separate problems (what) from solutions (how)**: problem cards describe the physical problem and acceptance targets; recipe cards describe solution methods, evidence and limitations; one problem may have multiple recipes.
- **Status must be truthful**: `proposed → draft → reviewed → verified → deprecated`; never write `verified` without verification, and `reviewed`/`verified` require independent review and frozen evidence (see the review checklist).
- **Use only verified EV-IDs as evidence**: if there is no verified evidence, say so explicitly ("none"); do not fabricate citations/values.
- **Licences**: problem/recipe cards, documentation and report templates are **CC-BY-4.0**; code/scripts are **GPL-3.0-or-later**; third-party material must not be redistributed without authorization.
- **Do not upload**: classified/private/controlled material, unauthorized literature full texts/figures, personal sensitive information, secrets, or large binaries (CAD/mesh/PDF, etc.).
