# Document Upload Specification (Cases / Reports / Papers / Data / Figures)

[English](DOCUMENT_UPLOAD_SPEC.en.md) | [简体中文](文档上传规范.md)

> Licence: this document © 2026 PolarisRen, licensed under CC-BY-4.0; code/scripts are GPL-3.0-or-later.

> Applies to: users uploading their own case inputs, geometry/meshes, computation/analysis reports, papers or literature notes, reference specifications, data tables, charts to CFDAutoPipe.
> Tools: `cfdautopipe/case_documents.py`, `scripts/normalize_documents.py`; templates: `templates/documents/`; manifest schema: `cases/schemas/document_manifest.schema.json`.
> Boundary: this workflow only performs **read-only identification, coarse validation, safe naming, metadata extraction and manifest registration**; it does not modify/move/delete originals, does not open Word/Excel/browsers, does not execute macros/scripts/external links, does not start Fluent/Prime/StarCCM+ or any solver, and does not automatically mark material as "validated". The manifest is not a licence, copyright or virus-scan conclusion.

## 1. Conclusion first: what can and cannot be uploaded

### 1.1 Supported types and `kind`

| `kind` | Extensions (case-insensitive) | Coarse magic/structure check | Notes |
|---|---|---|---|
| `case` | `.cas` `.dat` `.cas.h5` `.dat.h5` | `.h5` family requires HDF5 signature; `.cas/.dat` get weak proprietary-format checks | Solver case/data; `.cas/.dat` have no public magic, so only extension + non-empty + file-header sanity are accepted, **content not verified** |
| `mesh` | `.msh` `.msh.h5` `.fmd` `.mesh` `.cgns` `.unv` | `.msh.h5` requires HDF5 signature; `.cgns` requires `CGNS` or HDF5 signature; the rest get weak checks | Proprietary contents of `.msh/.fmd/.mesh/.unv` are not parsed |
| `geometry` | `.step` `.stp` `.x_t` `.x_b` `.stl` `.iges` `.igs` `.brep` `.scdoc` `.scdocx` | STEP requires `ISO-10303-21` header; STL requires consistent binary size/count or ASCII `solid/facet/endsolid`; the rest get weak checks (`.scdocx` is only weakly accepted if it is a ZIP, not parsed) | CAD read-only identification; no CAD/mesh rebuild is started |
| `report` | `.md` `.txt` `.docx` `.doc` (default) | Text requires UTF-8/UTF-16; DOCX requires a valid OOXML ZIP structure without macros; DOC requires OLE header | `.pdf` may also be classified as `report` via filename/directory hints (see 1.2) |
| `paper` | `.pdf` (default) | Requires `%PDF-` header; pypdf/PyPDF2 may be used for read-only page-count/metadata extraction; encrypted or parse failure → `quarantined` | `.md/.txt/.docx/.doc` may also be classified as `paper` via path hints |
| `reference` | `.bib` (default); documents with reference/benchmark/standard hints | Text requires UTF-8/UTF-16 | Reference specifications, benchmark data notes, literature notes |
| `data` | `.csv` `.tsv` `.xlsx` `.xls` `.json` `.yaml` `.yml` | Text requires UTF-8/UTF-16; JSON/YAML get syntax validation; XLSX requires valid OOXML structure without macros; XLS requires OLE header | Numeric tables/configuration/post-processing data; CSV gets no column-semantics validation |
| `figure` | `.png` `.jpg` `.jpeg` `.gif` `.webp` `.bmp` `.tif` `.tiff` `.svg` | Bitmaps are checked against the corresponding file header; SVG requires XML root `<svg>` and rejects DOCTYPE/ENTITY, scripts, event handlers, `javascript:` or external resource references | Images are read-only: not rendered, external links not fetched |
| `other` | others | Not checked | Unsupported extensions become `unsupported` |

> MIME is mapped from extensions (not a content-sniffing conclusion); `magic` records the verification strength: `strict` (explicit header/structure), `structural` (OOXML/STL/STEP structure), `weak` (proprietary formats only checked for non-empty and obviously foreign file headers), `none` (not checked).

### 1.2 Classification rules for reports/papers/references

- Defaults: `.pdf` → `paper`; `.md/.txt/.docx/.doc` → `report`; `.bib` → `reference`.
- For document-type extensions (`.pdf/.docx/.doc/.md/.txt`), hint words are first looked for in the **filename**, then in the **parent directory name**:
  - `paper`: `paper/article/manuscript/preprint/thesis/dissertation/论文/文献/学位论文/期刊`
  - `report`: `report/rpt/summary/memo/报告/汇报/周报/月报/计算书/总结`
  - `reference`: `reference/ref/benchmark/standard/spec/参考/基准/标准/规范`
- Classification is only a navigation hint, not content truth; it can be overridden via `kind_overrides` (API). Metadata field specifications for reports, papers and reference documents are in section 4.

### 1.3 Explicitly unsupported / pending confirmation (`unsupported`)

| Category | Examples | Reason code | Handling |
|---|---|---|---|
| Executables/scripts | `.exe .dll .bat .cmd .ps1 .sh .py .js .vbs .msi .lnk .jar`, etc. | `executable_or_script_extension` | Content not read; not copied |
| Macro-enabled Office | `.docm .xlsm .pptm .xlam .xltm .dotm .potm .ppsm` | `macro_enabled_office_file` | Not copied; files renamed to disguise as `.docx/.xlsx` that contain `vbaProject.bin` are marked `quarantined` by the magic check |
| Archives/images | `.zip .rar .7z .tar .gz .iso .img .cab`, etc. | `archive_not_unpacked` | Not unpacked automatically; extract and upload the specific files (`.docx/.xlsx` are special ZIP containers handled separately) |
| Temp/lock/system files | `~$*.docx`, `~WRL*.tmp`, `*.asv`, `.DS_Store`, `Thumbs.db` | `office_temp_or_system_file` | Not valid content; not normalized |
| Keys/credentials | `.pem .key .p12 .pfx .jks .kdbx .gpg`, `.env`, `id_rsa`, etc. | `secret_or_key_file` | Upload prohibited; content not read |
| Pending confirmation | `.sim` (STAR-CCM+) | `pending_confirmation` | **Not automatically normalized for now**; format parsing, licence, size and local-retention policy must be confirmed first (see section 7) |
| Unknown/no extension | Unlisted extensions | `unsupported_extension` | Not copied; the whitelist may be extended after review |

> Every file (including `unsupported/quarantined`) records `bytes` and `sha256` in the manifest (computed in a streaming, read-only way). `unsupported` gets no magic/metadata; `quarantined` means the extension is whitelisted but failed safety/size/parse checks and is not copied to `normalized/files/`.

## 2. Upload directory, naming and manifest

### 2.1 Recommended layout (originals left untouched)

```text
projects/<id>/                  # local project directory; already ignored by .gitignore, not committed to Git
  input/                        # user's original inputs (may be copied/registered by scripts/import_case.py; original filenames kept)
  work/                         # drafts/notes
  normalized/                   # output of this normalization (derived copies; do not replace input/ originals)
    manifest.json               # manifest: classification, canonical name, bytes/SHA-256, magic, status, reason, metadata
    files/
      case/<canonical_name>
      mesh/<canonical_name>
      geometry/<canonical_name>
      report/<canonical_name>
      paper/<canonical_name>
      reference/<canonical_name>
      data/<canonical_name>
      figure/<canonical_name>
```

- Originals (`input/` or the user-supplied source directory) are **read-only**: not renamed, moved, overwritten, or re-timestamped; normalization only writes `normalized/` copies and `manifest.json`.
- `accepted` files are written to `files/<kind>/<canonical_name>`; `quarantined/unsupported` files get `normalized_path` = `null` and are not copied.
- `canonical_name` is globally unique within one batch (case-insensitive); duplicates are suffixed in order with `__2`, `__3`, … (multi-suffix extensions preserved, e.g. `case.cas.h5` → `case__2.cas.h5`).
- The output directory must not reside inside the source directory; a non-empty output directory is refused by default (explicit `--force`/`force=True` required; if it already contains this tool's `manifest.json`, `files/` is rebuilt).
- Symbolic links are not followed (recorded in `skipped`); paths excluded by `exclude` are also recorded in `skipped` and not counted in `summary.total`.

### 2.2 Safe canonical-name rules (`canonical_name`)

1. Apply Unicode NFKC, lowercase ASCII (Unicode letters such as Chinese are preserved), and lowercase the extension.
2. Take only the last path segment: any `/`, `\`, drive letter or `..` path segment never enters the canonical name; path traversal is blocked.
3. Illegal characters, control characters and whitespace are replaced with `_`; consecutive `.` are collapsed to a single `.`; leading/trailing `._-` are stripped; an empty name falls back to `file`.
4. Windows reserved device names (`con/prn/aux/nul/com1..9/lpt1..9`) are prefixed with `_`.
5. Stem at most 80 characters, full name at most 180 UTF-8 bytes; overlong names are safely truncated (duplicates then append `__N`).
6. Known multi-suffix extensions `.cas.h5/.dat.h5/.msh.h5` are preserved; other unknown extensions are treated as the last segment.

Examples: `..\..\My Report(最终版).PDF` → `my_report_最终版.pdf`; `A..B.Cas.H5` → `a.b.cas.h5`.

### 2.3 `manifest.json` fields (schema: `cases/schemas/document_manifest.schema.json`)

| Field | Meaning |
|---|---|
| `schema` | Fixed `cfdautopipe.case_documents.manifest.v1` |
| `generated_at` | UTC ISO-8601 generation time |
| `source` | `{name, type}`; records only the source directory/file name and `file/directory`, never a local absolute path |
| `policy` | `{max_bytes, follow_symlinks, extract_metadata}` |
| `dry_run` / `written` | Whether dry-run / whether written (a written manifest has `false/true`) |
| `summary` | `total, accepted, quarantined, unsupported, skipped, total_bytes, accepted_bytes` |
| `files[]` | One entry per file; fields below |
| `skipped[]` | `{source_rel, reason_code, reason}` (symlinks, exclude, non-regular files) |

Each `files[]` entry:

- `source_rel`: POSIX path relative to the source root (for read-only location; not a local absolute path).
- `kind`: `case/mesh/geometry/report/paper/reference/data/figure/other`.
- `canonical_name`: safe canonical filename; `normalized_path`: `files/<kind>/<canonical_name>` when `accepted`, otherwise `null`.
- `bytes` / `sha256`: byte count and SHA-256 obtained by actually reading the original.
- `mime`: MIME mapped from the extension; `magic`: `{checked, ok, strength, matched, note}`.
- `status`: `accepted` (passed checks and will be copied), `quarantined` (whitelisted extension but blocked by safety/size/parse checks; not copied), `unsupported` (type not supported; not copied).
- `reason_code` / `reason`: stable reason code and readable description. Common reason codes: `accepted, magic_mismatch, unsupported_extension, pending_confirmation, executable_or_script_extension, macro_enabled_office_file, archive_not_unpacked, office_temp_or_system_file, secret_or_key_file, empty_file, too_large, unsafe_path, text_not_utf8, json_invalid, yaml_invalid, archive_structure_invalid, xml_doctype_not_allowed, svg_xml_invalid, svg_active_content, stl_structure_invalid, step_structure_invalid, pdf_encrypted, pdf_unreadable, docx_unreadable, xlsx_unreadable`.
- `metadata`: see section 3; when no extractor is available, `{available: false, reason: "not_applicable"}` etc.

## 3. Metadata extraction (read-only, optional dependencies)

| Type | Extractor | Fields | When dependency missing/failing |
|---|---|---|---|
| `.docx` | `python-docx` (optional) | `title` (core title; falls back to Title/Heading 1 paragraph when missing), `author` (author or last_modified_by), `authors`, `date/created/modified`, `subject`, `keywords`, `category`, `comments`, `revision`, `external_links` (count only, never accessed) | Not installed → `available:false, reason:"python_docx_not_installed"`, file still `accepted` by structure; parse error → `quarantined` (`docx_unreadable`) |
| `.pdf` | `pypdf`, else `PyPDF2` (optional) | `title`, `author`, `authors`, `date/created/modified`, `subject`, `keywords`, `creator`, `producer`, `pages`, `raw` (raw metadata dict) | Neither installed → `available:false, reason:"pypdf_or_PyPDF2_not_installed"`, file still `accepted` by `%PDF-` header; encrypted → `quarantined` (`pdf_encrypted`); parse error → `quarantined` (`pdf_unreadable`) |
| `.md` | Built-in read-only parser | `title` (YAML front matter `title` first, otherwise first H1; fenced code skipped), `h1`, `author(s)`, `date`, `word_count`, `char_count`, `has_front_matter` | Non-UTF-8/UTF-16 text → `quarantined` (`text_not_utf8`) |
| `.txt` | Built-in read-only parser | `title` (first non-empty line, truncated to 200 characters), `word_count`, `char_count` | Same as above |
| `.xlsx` | Built-in read-only ZIP/XML parser | `title`, `author`, `created/modified`, `sheets`, `external_links` (from `docProps/core.xml`; `available:false` if no core properties) | Invalid structure/macro/DTD → `quarantined` |
| `.doc` / `.xls` | No parsing of legacy OLE body | `available:false, reason:"legacy_doc_metadata_not_extracted"` / `legacy_xls_metadata_not_extracted` | Only coarse OLE magic check |

Notes:

- `word_count` definition: after removing front matter and fenced code, each CJK character counts as 1 and each Latin/digit word (`[A-Za-z0-9]+`, allowing internal `'’-`) counts as 1; `char_count` is the number of non-whitespace body characters. This is not a strict publication word count.
- Word/Excel applications are not opened; no rendering, OCR, PDF body extraction or execution of any macro/script/external link; external-link relationships in OOXML are only counted, never accessed. All `.xml/.rels` parts inside OOXML containers (8 MiB per part limit) are scanned for `DOCTYPE/ENTITY`; any declaration causes parsing to be refused (entity-injection defence).
- PDF metadata dates are normalized from `D:YYYYMMDD...` to ISO strings (raw value kept on failure).
- When optional dependencies are not installed, **no forced parsing** occurs; `metadata.reason` explicitly states unavailability; re-running after installing `pypdf`/`python-docx` fills them in.

## 4. Document metadata and content specification (reports / papers / case cards)

Templates are in `templates/documents/`: `metadata.template.yaml`, `case_card.template.yaml`, `report.template.md`, `paper.template.md`. Copy them into your own document directory and fill them in; do not edit the templates directly; do not commit real private content to the public repository.

### 4.1 Common document header (applies to reports/papers/references)

| Field | Requirements |
|---|---|
| `schema` / `doc_type` | `cfdautopipe.document.metadata.v1`; `report / paper / reference / case_card` |
| `title` | Required; the topic should be clear at a glance; avoid uninformative titles like "final final version" |
| `authors` / `affiliations` | Author names and affiliations; contributors/corresponding authors may be noted; anonymous contributions may say "anonymous contributor"; do not fabricate |
| `abstract` | Purpose, method, main results (with qualifiers/evidence grade), conclusions; do not write unverified work as validated |
| `keywords` | 3–8 search terms; avoid keyword stuffing |
| `version` / `date` | Version (drafts use `0.1`/`-draft`) and real date `YYYY-MM-DD`; do not fabricate or overwrite old versions |
| `license` | Licence/redistribution restrictions; if unclear write `待确认` ("to be confirmed"); do not label CC-BY/MIT on your own authority |
| `citation` / `doi` | Suggested citation format and a checked DOI; leave empty if unconfirmed; fabrication prohibited |
| `related_cases` / `related_evidence` | Linked local case ids / verified EV-IDs; do not write unverified leads as evidence |
| `attachments` | Attachment list (paths relative to the project directory, `kind`, description); `bytes/sha256` follow `manifest.json` |
| `figures` / `tables` | Numbering, captions, data/condition sources, generation method, licence; unauthorized third-party figures/tables must not be uploaded |

### 4.2 Type-specific fields for the three document types

| Document | Key required items | Rules |
|---|---|---|
| **Case card** `case_card.template.yaml` | `id,title,status,category,tags,authors/source/license,summary,physics,geometry,mesh,goal,intake,inputs,validation,limitations` | Align with `projects/<id>/project.yaml` fields; status still follows `cases/README.md` conventions (upload ≠ acceptance); `inputs` reference `manifest.json`; keep `validation.expected/tolerance` as `null` until confirmed; real runs require explicit user approval beforehand |
| **Report** `report.template.md` | Title/authors/affiliations/abstract/keywords/version/date/licence/citation + background and objectives, operating conditions, method/numerical settings, results and evidence boundaries, limitations, reproduction info/attachments, conclusions, references | Every figure/table has a number/source/licence; keep caveats such as `converged=false`, non-convergence/insufficient window/mesh warnings; successful report generation is not acceptance; does not replace platform-frozen reports |
| **Paper/literature notes** `paper.template.md` | Title/authors/affiliations/journal or conference/year/DOI/licence/citation + research question, method, main results (citing table/figure/page), limitations, reproduction info, relation to local cases | Upload only manuscripts/metadata/short excerpts/own redrawn figures that you have the right to redistribute; **do not submit unauthorized journal/conference/thesis PDF full texts, large figures or supplementary material**; cite the original location and verification status of numerical results |

### 4.3 Figure, table and attachment rules

- Number figures/tables uniformly (Figure 1/Table 1…); captions state content, operating conditions, units and source; third-party figures/tables must have licence checked; if unauthorized, give only citation information without uploading files.
- Attachments correspond to `manifest.json`; do not write local absolute paths in documents — use project/workspace-relative POSIX paths.
- Large binaries (meshes, CAD, raw data) stay only locally in `projects/`/`data/`, never committed to Git; default per-file limit **100 MiB** (`DEFAULT_MAX_BYTES = 104857600`, adjustable via `--max-bytes` or API `max_bytes`); over-limit files are marked `quarantined` (`too_large`) and not copied.
- Documents/papers must not embed macros, scripts or external tracking resources; SVG must not contain `<script>`, event handlers, `javascript:` or external `href`/`url(...)`.

## 5. Upload prohibitions and compliance reminders

- **Classified/internal/unredacted**: state secrets, trade secrets, internal unauthorized material, personal privacy/unredacted experimental data must never be uploaded to shared or public environments.
- **Copyright**: unauthorized journal/conference/thesis PDF full texts, publisher-typeset figures/tables, supplementary material or commercial software help documentation must not be submitted to the public repository; the public repository accepts only templates, own written content and lawful citations (short quotations with source/page noted).
- **Keys/credentials**: `.env`, `.pem`, `.key`, `.p12`, `.pfx`, `.kdbx`, private keys, API keys, passwords, tokens, etc. are prohibited (the tool marks them `unsupported` directly by extension/filename without reading content; but do not rely on tool interception).
- **Large binaries/generated artifacts**: do not force-add run artifacts under `data/runs/`, caches, virtual environments or large files like `.cas/.dat/.msh` to Git; `projects/` is already ignored by `.gitignore`, so keep them locally and register hashes only.
- **Truthfulness and status**: do not fabricate authors, dates, DOIs, licences, citations, expected values, tolerances or validation conclusions; unaccepted work may only be written as `draft/in_progress/diagnostic_only`; `verified` requires preset acceptance and frozen evidence; unclear sources/licences are written "to be confirmed".
- Do not submit executables, scripts, macro-enabled Office files or unknown archives; `.sim` is not supported for now (see section 7).

## 6. Commands and validation

```powershell
# 0) Read-only preview (dry-run by default; writes no files)
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized

# 1) Write normalized copies and manifest.json (originals untouched; output dir must not exist/be empty, or add --force)
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized --write

# 2) JSON manifest (script integration/CI)
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized --write --json

# 3) Validate manifest (structure, status/paths, sha256 format, summary counts, duplicates/traversal)
.\.venv\Scripts\python.exe -m cfdautopipe.case_documents validate projects\my_case\normalized\manifest.json

# 4) Existing import entry can attach normalization (still dry-run by default; real import writes projects\<id>\normalized\)
.\.venv\Scripts\python.exe scripts\import_case.py <UPLOAD_DIR> --case-id my_case --normalize-documents --dry-run
.\.venv\Scripts\python.exe scripts\import_case.py <UPLOAD_DIR> --case-id my_case --normalize-documents

# Optional: adjust the per-file size limit (bytes)
.\.venv\Scripts\python.exe scripts\normalize_documents.py <UPLOAD_DIR> --out projects\my_case\normalized --write --max-bytes 209715200
```

- Scripts/modules default to `dry_run=True`; only explicit `--write` (or API `dry_run=False`) writes to `normalized/`; no mode modifies originals or starts a solver.
- `--json` outputs the complete manifest (same structure as the written `manifest.json`, plus `manifest_path`/`output_dir`). The human-readable summary lists per file `status/kind/canonical_name/bytes/sha256/reason` and available metadata.
- Exit codes: `0` success (including some files `quarantined/unsupported`, which are recorded individually); `2` source missing/argument or output-directory conflict/IO failure/manifest validation failure.
- `--write` and `--dry-run` cannot be used together; symlinks are not followed by default; `--force` only rebuilds `files/` when `manifest.json` already exists and never deletes the source directory.
- Existing `import_case.py --normalize-documents` writes the normalization manifest for this import source (excluding template `input/README.md` in in-place registration) to `projects/<id>/normalized/` and returns it in the `normalization` field of the import result JSON; it does not affect `input/` originals, `project.yaml`'s `input_files` or the status in `cases/catalog.yaml` (still `draft` by default; no automatic solve/upgrade).

## 7. Known limitations and pending confirmation

1. **PDF parsing dependency**: `pypdf` (or the legacy name `PyPDF2`) is optional; without it, PDFs are still accepted by `%PDF-` header, but `metadata.available=false`, `reason="pypdf_or_PyPDF2_not_installed"`, and page count/metadata is not extracted, with no forced parsing. Encrypted PDFs go directly to `quarantined` (`pdf_encrypted`), without decryption.
2. **DOCX metadata dependency**: `python-docx` is optional; without it, DOCX is still accepted by OOXML structure, but metadata is unavailable. `.doc/.xls` only get coarse OLE magic checks; body/metadata are not extracted.
3. **Weak magic for proprietary formats**: `.cas/.dat/.msh/.fmd/.mesh/.unv/.x_t/.x_b/.scdoc/.scdocx/.iges/.igs/.brep` have no publicly reliable magic; the tool only checks non-empty, extension and obviously foreign headers (executables/ZIP/PDF/images, etc.), and **cannot prove the content is valid or readable by a solver**, nor does it convert formats or rebuild meshes. `.scdocx` is only weakly accepted if it is a ZIP container, without parsing its interior.
4. **`.sim` currently unsupported**: STAR-CCM+ `.sim` is currently marked `unsupported` (`pending_confirmation`); whether upload is allowed, whether parsing/conversion is required, and licence/size policy are pending confirmation. `.sim` originals may stay read-only in other subdirectories of `projects/<id>/` and be registered via `intake.inventory` (existing project practice); do not move/commit them.
5. **Other pending items**: whether to include `.pptx`, `.obj/.vtk/.vtu`, a read-only quarantine flow for `.docm`; whether to allow a larger default limit (currently 100 MiB); whether `pypdf`/`python-docx` should be promoted to formal optional dependency groups (`pyproject.toml` currently includes `python-docx` in the `report` extra, PDF dependencies are not declared); whether document template fields need further merging with the Word report templates/problem cards under `docs/模板/`.
6. **Not a security scanner**: no antivirus, sandboxing, OCR, malicious-content detection or copyright judgement; `accepted` only means type/coarse magic/size/naming checks passed, not trustworthiness, legality, redistributability or validation success. All manual uploads must still comply with the contributing guide and licence review.

## 8. Related files

- [cfdautopipe/case_documents.py](../cfdautopipe/case_documents.py) (implementation)
- [scripts/normalize_documents.py](../scripts/normalize_documents.py) (CLI)
- [cases/schemas/document_manifest.schema.json](../cases/schemas/document_manifest.schema.json) (manifest JSON Schema)
- [templates/documents/README.md](../templates/documents/README.md) (template index; Chinese)
- [templates/case_project/README.md](../templates/case_project/README.md) (project import templates; Chinese)
- [knowledge/problems/README.md](../knowledge/problems/README.md) (community problem library; Chinese; not rewritten by this tool)
