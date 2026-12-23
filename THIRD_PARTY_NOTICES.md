# Third-Party Notices

[English](THIRD_PARTY_NOTICES.md) | [简体中文](THIRD_PARTY_NOTICES.zh-CN.md)

CFDAutoPipe code and scripts are licensed under **GPL-3.0-or-later**;
community problem/recipe cards, documentation and report/paper templates are
licensed under **CC-BY-4.0** (see `LICENSE` and `CONTENT_LICENSE.md`). The
dependencies below are separate works under their own licences and are not
bundled in this source tree; they are installed by the user or by a package
manager.

This notice is a practical summary, not legal advice. Always check the licence
and copyright files shipped with the exact version you install, especially
when redistributing binary wheels or bundled assets.

## Direct dependencies (from `pyproject.toml`)

| Component | Requirement | Typical licence / notes |
|---|---|---|
| PyYAML | `==6.0.3` | MIT |
| NumPy | `>=2.0,<3` | BSD-3-Clause |
| NiceGUI | `>=3.18,<4` | MIT |
| h5py (extra: `ansys`) | `>=3.10` | BSD-3-Clause |
| protobuf (extra: `ansys`) | `>=5.29,<7` | BSD-3-Clause |
| ansys-fluent-core (extra: `ansys`) | `==0.42.1` | Optional; requires a separately licensed ANSYS installation. Check its package metadata and the Ansys terms that apply to your installation. |
| ansys-meshing-prime (extra: `prime`) | `==0.10.4` | Optional; package metadata lists an MIT classifier, but use of the meshing kernel still requires a valid Ansys installation/licence. |
| ansys-mechanical-core (extra: `mechanical`) | `==0.12.12` | Optional; check package metadata and the Ansys licence/EULA that applies to your installation. |
| mcp (extra: `mcp`) | `==2.2.0` | MIT |
| python-docx (extra: `report`) | `==1.2.0` | MIT |
| matplotlib (extra: `report`) | `>=3.7` | Matplotlib's own PSF-style licence; wheels may bundle fonts/components under OFL-1.1, Apache-2.0, MIT and other licences (see the licence files in the installed wheel). |
| pyvista (extra: `viz`) | `>=0.44` | MIT |
| setuptools (build backend) | `>=68` | MIT |

## Optional runtime helpers and QA-only components

- `python-docx` (MIT), `pypdf` or `PyPDF2` (BSD-style) may be used, only when
  already installed, for read-only document metadata extraction in
  `cfdautopipe/case_documents.py`. Missing packages produce an explicit
  "unavailable" metadata result; normalization does not install packages.
- `jsonschema` (MIT) is optional for schema cross-checks in offline tests; the
  validator and tests skip those optional checks when it is absent.
- No `pydpf` / PyDPF package is declared in `pyproject.toml`, pinned in
  `requirements-lock.txt`, or imported by the current source tree.
- The public workbench UI plugin (`integrations/dsh/cfd-workbench-public/`)
  uses the host-provided React runtime and has no bundled JS dependencies.
  Isolated QA can use local Node.js and Microsoft Edge (not bundled here);
  local React production files used only for that QA are not included in this
  source export. React is MIT-licensed; Node.js and Microsoft Edge are
  governed by their own licences.

The list above was cross-checked against the project metadata and the packages
installed in the development environment where available. Metadata fields vary
between releases; use a tool such as `pip-licenses` or the installed
`.dist-info` licence files for a release-specific inventory.

## Licence compatibility notes

- The permissive licences listed above (MIT, BSD-3-Clause, Apache-2.0 and
  PSF-style terms) are generally regarded as compatible with GPLv3 for the
  usual combined-work/distribution scenarios. This is a general observation,
  not a legal opinion or a guarantee for every bundled binary.
- Optional ANSYS packages, the ANSYS Fluent/Prime/Mechanical software itself,
  its licence files and generated solver outputs are **not** covered by this
  project's GPLv3 licence. Users must obtain their own licensed installation
  and comply with Ansys's terms. Do not redistribute ANSYS software, licence
  files or restricted solver output with this project.
- If you distribute an installed environment or binary wheel rather than source
  code, include the third-party licence texts and notices required by those
  components. GPLv3 also requires you to provide the corresponding source for
  the GPL-covered work and to preserve applicable notices.
- Community problem/recipe cards, documentation and templates are CC-BY-4.0;
  third-party literature evidence in `knowledge/evidence/` retains its own
  rights and is not relicensed. Give appropriate attribution when reusing
  CC-BY-4.0 content.
- This staging contains no third-party PDFs, copied research snapshots,
  third-party thesis templates, example geometry STL binaries or
  ANSYS-generated case outputs. Add them only after confirming a compatible
  licence and required attribution.
