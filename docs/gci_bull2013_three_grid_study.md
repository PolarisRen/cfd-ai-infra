# Bull 2013 2D backward-facing-step: three-grid GCI study (2026-12-27)

> Status: real Fluent three-grid study, **reported with a strict-convergence caveat; not validation-grade and not a passed GCI claim**.

## Summary

| Grid | 2D quad cells | Nodes | h = sqrt(mean cell area) | RL/h (tau_w negative-to-positive zero crossing) | 1600-step convergence |
|---|---:|---:|---:|---:|---|
| coarse | 9,571 | 9,822 | 0.102217 | 7.072702 | `converged=false`, residuals unmet, QoI unstable |
| medium (reused medium_r3) | 32,568 | 33,111 | 0.055412 | 6.298882 | `converged=false`, residuals unmet, QoI stable |
| fine | 56,978 | 57,709 | 0.041893 | 6.218504 | `converged=false`, residuals unmet, QoI stable |

- Refinement ratios: `r21 = h_medium/h_fine = 1.3227`, `r32 = h_coarse/h_medium = 1.8447`.
- Same geometry/BC/model setup (Fluent 2025 R1, 2D steady standard k-epsilon + standard wall functions, Re_h=132,000); coarse and fine were run serially with 2 processes, 1600 iterations each, bounded budgets; no licence failure, divergence, timeout or killed solver. The medium case is the frozen pre-existing 4-process medium_r3 run (not rerun); script/provenance differences are recorded in the internal study record.
- Terminal residuals: coarse continuity 0.10815; medium 5.466e-4; fine 5.9055e-4. **All three fail the original strict criteria** (continuity <=1e-4, other equations <=1e-6); `stop=max_iters`.
- Mass-flow relative imbalance: coarse 2.64e-6, fine 1.96e-7. Fine bottom-wall y+ is below 30 at 100% of nodes (median 27.0); coarse 28.9%, medium 39.5%; `step_face` is <30 at 100% coarse and fine. Standard wall-function applicability is a limitation.

## Celik 2008 three-grid GCI (`cfdautopipe/gci.py`)

- `h = [fine, medium, coarse]`, `phi = [6.218504, 6.298882, 7.072702]`; formal order 2 is supplied only for the Fs rule (observed pressure/momentum/k/epsilon schemes are nominally second-order).
- Observed order **p = 3.068493**; |p-2|/2 = 53.4% > 10% -> **Fs = 3.0** (explicit `fs=3.0` gives the same numbers).
- `e_a21 = 1.2926%`, `e_a32 = 12.285%`, Richardson extrapolations `phi_ext21 = phi_ext32 = 6.159350`, `e_ext21 = 0.960%`.
- **GCI_fine_21 = 0.0285375 (2.854% of fine RL/h)**; `GCI_medium_32 = 0.0664556` (6.646%).

## Interpretation (do not overclaim)

1. This is a real three-grid, real-solver discretisation-error post-processing estimate. It is **not validation-grade**.
2. All three grids have `converged=false`; the coarse QoI is unstable and the residuals are far from the recorded criteria; observed order p=3.07 exceeds nominal second order, so the grids cannot be claimed to be in the asymptotic range or to prove second-order accuracy.
3. GCI covers discretisation uncertainty only. It excludes turbulence-model error (standard k-epsilon), standard-wall-function applicability error below y+~30, inlet/outlet turbulence/back-pressure assumptions and experimental uncertainty. It must not be used for design sign-off or reported as a passed GCI.
4. A sign-off-grade study would require all three grids to satisfy strict convergence and stable QoIs, with wall-treatment checks and a full Celik 2008 report of inputs, Fs, extrapolation and all limitations.

## Reproducibility

The study used isolated project/job-store directories, `register_memory=False`, and did not modify live runs or the old medium_r3 result; the live file-set hash was unchanged and no Fluent process remained. The full evidence (scripts, meshes, logs, hashes, reports and dry-run self-test) is retained in the internal project archive and is not bundled with this public repository because it includes large local solver artefacts. The calculator itself is public in `cfdautopipe/gci.py` with tests in `tests/test_gci.py`.
