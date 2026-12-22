# Case Library

`cases/` holds a small, machine-readable index of CFD cases and the schema for
project metadata. It is not a place for large solver outputs or third-party
research material.

- `catalog.yaml` — case index (`cfdautopipe.cases.catalog.v1`).
- `schemas/catalog.schema.json`, `schemas/project.schema.json` and
  `schemas/document_manifest.schema.json` — field contracts.
- `templates/case_project/` — generic project template to copy into a local
  `projects/<id>/` directory (ignored by Git).
- `scripts/import_case.py` — local helper that copies user-supplied inputs into
  `projects/<id>/input/`, records sizes/SHA-256 hashes and updates the catalog.

## Status values

| Status | Meaning |
|---|---|
| `draft` | Inputs not complete or work not started. |
| `in_progress` | Inputs registered or work underway; not yet accepted. |
| `diagnostic_only` | Some results exist but acceptance criteria were not met; diagnostic use only. |
| `verified` | Reviewed against pre-declared acceptance criteria and evidence. |
| `reference` | External benchmark or literature case, not an acceptance result of this project. |

The public catalog contains two seed entries only: a diagnostic-only 2D
cylinder case and an in-progress SUBOFF-class added-mass problem definition.
They are summaries, not validated results; private inputs and solver outputs
are not included. Add your own cases with `scripts/import_case.py` or by
following `templates/case_project/README.md`. Do not add real customer data,
proprietary geometry, restricted reports or third-party files without a
compatible licence. Real meshing or solving always requires a separately
licensed ANSYS installation and explicit user approval.

## Validation

```powershell
.\.venv\Scripts\python.exe -m cfdautopipe.case_library validate
```
