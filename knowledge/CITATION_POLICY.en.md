# Citation and Evidence Policy (CITATION_POLICY)

[English](CITATION_POLICY.en.md) | [简体中文](CITATION_POLICY.md)

> Applies to all analyses, reports, paper drafts, technical reports and Agent outputs of CFDAutoPipe.
> Principle: **evidence first, conclusions second; traceable and falsifiable; if you do not know, say you do not know.**

## 1. What must have evidence

The following must carry an evidence entry (EV-ID) or be explicitly marked as "internal computation/assumption/unverified":

- facts, values, formulas and model coefficients from literature/manuals/standards;
- why a particular model, boundary condition, mesh rule-of-thumb or validation criterion was chosen;
- comparison numbers against experiments/benchmarks (must also state the source, operating conditions and reference-quantity definitions).

Your own Fluent run results are **internal evidence**: they only prove "what this run returned" and cannot automatically count as external validation.

## 2. Evidence grades

| Grade | Definition | Can be used for |
|---|---|---|
| `external_primary` | Peer-reviewed original papers, public technical reports, standard texts, original experiments/data | Primary theoretical/methodological/benchmark basis |
| `vendor_primary` | Official software manuals/theory guides (valid only for describing the software's own behaviour, UI, implementation) | Tool behaviour and workflow basis; does not replace independent validation |
| `internal` | Records, code, run results, internal comparisons produced by this project | Reproduction notes, internal observations and engineering decisions; must be marked as not external validation |
| `secondary` | Reviews, textbooks, encyclopaedias, others' restatements | Discovery leads and background; key conclusions should be traced back to the original literature |
| `lead` | Only a title/record/search snippet seen; full text not read | Only "to be checked/lead"; prohibited as a basis for conclusions |

- **Confidence**: `high` = direct wording/table in the original with a clear scope; `medium` = single source or one step of reasonable inference (`support: inference`); `low` = abstract/indirect/unresolved conflict. Confidence evaluates "strength of support", not probability of truth.
- Vendor manuals are authoritative for their own software, but Ansys Verification Manual p.17 itself says its cases are relatively simple and **"not intended to provide a rigorous validation"** — this boundary must be preserved when citing it.

## 3. Writing and citation format

- Attach the evidence ID at the end of every sentence with an external number/mechanism; report templates may write
  `... [ARL-4929-002]`, and the reference list is generated from `knowledge/generated/references.bib`.
- Citations must preserve **scope of applicability and limitations** (equations/models, Ma/α, geometry, solver). It is not allowed to turn the CFD++ k-ε-R conclusion of ARL-TR-4929 into a validation result for Fluent/SA.
- Inferences must explicitly say "inferred" and state the premises; `support: inference` must not be quietly written as direct.
- If two sources conflict (e.g. the angle of attack in a template table disagrees with the input YAML), do not silently pick one: record the conflict in `topics/` or `leads.md`, state the rationale for the choice and the items to be confirmed.
- **Prohibited**: fabricating DOIs, page numbers, authors, years, quotations or data; listing unread literature as support; treating LLM recollection as a source; exaggerating "installation succeeded/no errors" into "validation passed".

## 4. Minimal section-writing workflow (for reports/papers)

1. Check `topics/<topic>.md` and `search` to obtain EV-IDs;
2. Write in three parts: "basis + my adoption/inference + applicability boundary";
3. In methods/results, separate "literature conclusions" from "results of this case";
4. Before comparing results with a benchmark, verify reference area/length, moment reference point, signs and coordinate system, and whether the operating conditions are comparable;
5. Before submitting, run `python -m cfdautopipe.kb validate` and manually spot-check each citation's text and location.

## 5. Archiving, correction and retraction

- Evidence entries are not silently overwritten: when correcting, keep the old record or increment the ID, and explain in `caveats`/`supersedes`.
- If a source is retracted or found erroneous → mark `deprecated`, exclude it from default search/automatic citation, and keep the audit trail.
- Third-party originals such as PDFs are stored under their own licences: restricted material does not go into the public repository; the archive list records path, SHA-256, acquisition date and licence.
- Internal records (e.g. failed meshing attempts) are kept as well: failed samples are also evidence and must not be deleted because they "look messy".
