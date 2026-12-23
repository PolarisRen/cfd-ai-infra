---
name: CFD mesh generation and quality checks
description: Clarify the fluid domain (external vs internal), curvature capture, boundary layers, local refinement and quality gates before meshing; for Re=100 cylinder flow, external aerodynamics, ducts and internal flows.
when: ["mesh", "meshing", "curvature capture", "boundary layer", "BL", "BOI", "PrimeMesh", "Fluent Meshing", "STAR-CCM+", "y+"]
---

# CFD Mesh Generation and Quality Checks

This is a method and checklist, not a promise that any geometry can be meshed automatically. Clarify the problem first; without a licence or a real run, do offline/parameter preparation only and never fabricate results.

## 0. Ask four things first

1. **Problem type**: external flow around a body, or internal/duct/cavity flow? A closed cylinder STL test piece is not an external-flow domain; an external cylinder domain is a large rectangular/C-shaped far field with a cylinder hole.
2. **Geometry and scale**: CAD units (m/mm), reference length D, U/Mach/Re, temperature/density/viscosity, target y+.
3. **Dimension and budget**: 2D or 3D; allowed cells/nodes/memory/time.
4. **Solver/format**: Fluent Meshing/PyPrimeMesh, STAR-CCM+ 2306, OpenFOAM, etc.

## 1. Fluid domain and boundaries

- External: upstream ~5–10D, downstream ~15–20D, lateral ~5–10D (check blockage and wake); wall/inlet/outlet/farfield as appropriate. For the existing Re=100 cylinder case, first read its D/domain/2D-3D setup.
- Internal/cavity: use the real fluid volume; no external far field.

## 2. Geometry and units

- Explicit units; assert bbox/volume after import, export and solver read-back (Prime defaults are often MM).
- Prefer STEP/SCDOCX B-rep over STL; check watertightness, winding/normals, free edges, thin faces and long triangles.
- Labels are not automatically solver face zones; create needed face zones explicitly and verify IDs/names. Never use body labels such as `poc_all_bodies` to create a FACE zone.

## 3. Surface mesh: curvature capture

- Circumference segments N ≈ πD / edge_length; target about 72–144 segments for a cylinder (2.5°–5° per segment).
  - D=0.1 m → edge ≈ 2.2–4.4 mm (12 mm is only ~26 segments, too coarse).
  - D=1 m → edge ≈ 22–44 mm.
- Use curvature/angle sizing (PrimeMesh `CurvatureSizingParams`, Fluent Meshing curvature, etc.), not one global size.
- Refine trailing edges/small fillets separately; avoid fan-shaped long triangles.

## 4. Boundary layers

- Choose target y+ from the turbulence model/problem; use `mesh_advisor` for first-layer estimates; do not invent speed of sound when temperature is missing.
- Typical 10–20 layers, growth 1.1–1.2; verify BL coverage, aspect ratio and skewness, not just layer count.
- For laminar Re=100 2D cylinder, check whether prism layers are actually needed; a thick BL can worsen aspect ratio.

## 5. Volume mesh and refinement

- Use BOI/soft sizing for wake, near-wall/end-cap/high-curvature regions; avoid relying only on global sizing.
- Do not make the global size larger than the thin direction (e.g. a 0.1 m thick domain with 0.2 m global size).
- Record parameters → cells/nodes → quality per trial; start small.

## 6. Quality gates

- Requested max skewness ≤0.85; red line >0.90 (or stricter).
- Requested min orthogonal quality ≥0.15; red line <0.10.
- No negative volumes/non-positive areas/invalid shapes.
- Units/bbox/volume match the input; zones/labels are independently identifiable; BL/y+ documented.
- Record all numbers; if not passed, do not call it a deliverable mesh.

## 7. Tools and repository entry points

- Start with `docs/网格专家规则.md` (Chinese), `cfdautopipe/mesh_advisor.py`, `mesh_expert.py`, `prime_mesh.py`, `route_a_pyansys.py`, and the BOI survey docs.
- PrimeMesh: `CurvatureSizingParams`, `ProximitySizingParams`, `PrismControl`, `BoiSizingParams`, `remesh_face_zonelets` (use the installed API version).
- Fluent Meshing: Watertight Geometry (clean CAD); Fault-tolerant is not wired in this repository yet.
- STAR-CCM+ 2306: only P1 detect/dry-run and P2 offline macro/parser exist; real 2306 execution is not implemented.
- Other tools: OpenFOAM `snappyHexMesh`, Gmsh, Pointwise/ICEM; do not assume they are integrated.

## 7.1 One generic skill plus case presets (never one skill per case)

- Keep this skill as the single meshing entry point; encode case differences as **presets/parameter templates**, not new skills.
- Presets: [NACA0012 external aerodynamics](presets/external_aero_naca0012.md), [conjugate heat transfer](presets/conjugate_heat_transfer.md).
- Add a new preset (domain/boundaries/curvature/BL/BOI/quality gates/reference values) before adding another skill.

## 8. Reporting and evidence

- Report the domain shape/dimensions/boundaries, geometry/units, curvature/segment sizes, BL/BOI parameters, cells/nodes, quality metrics, failed trials and what was not done.
- Never present a test piece (such as a closed-cylinder volume) as an external-flow result or a validation-grade result.
- Do not launch real Fluent/STAR-CCM+/MPI or large meshes without explicit approval; start read-only/offline/small-budget.
