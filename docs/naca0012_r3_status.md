# NACA 0012 R3 final status (2026-12-29)

> **Status: final record of an internal R3 study; public-safe summary.** Medium and fine met the strict convergence criteria; **coarse never met them**. R3 therefore did **not** establish a formal three-grid GCI and is **not grid-independent, not sign-off-grade and not validation-grade**. The internal study archive (meshes, solver logs, full reports and hashes) is not bundled with this repository.

## 1. Final result

- `formal_three_grid_gci_established = false`
- `signoff_grade_grid_independence = false`
- `asymptotic_range_plausible = false`
- `experimental_or_validation_level = false`

The convergence criterion, the data selection and the bounded budgets were not changed, and coarse-grid attempts were stopped after the last controlled strategy instead of being retried without limit.

| Level | Cells | h = sqrt(A/N) (m) | Final iterations / stop | Strict | CL | CD | L/D |
|---|---:|---:|---|---:|---:|---:|---:|
| coarse | 33,932 | 4.80987063 | 11,500 / `max_iters` | **false** | 1.068598169 | 0.012747350 | 83.829042 |
| medium | 57,382 | 3.69871002 | 6,925 / auto-stop | **true** | 1.076962720 | 0.012673603 | 84.976841 |
| fine | 101,502 | 2.78099895 | 9,450 / auto-stop | **true** | 1.076965415 | 0.012712103 | 84.719688 |

- The three grids were newly built for R3 with the same domain and topology; only the airfoil edge size differed. The far field kept 120 edges per side so node coordinates and total area matched across grids. Refinement ratios: `r21 = 1.329993`, `r32 = 1.300418`.
- **Medium** was run from scratch on 2026-12-27 with conservative under-relaxation (pressure 0.2, momentum 0.4, temperature 0.5, k 0.5, omega 0.5, density 0.8), 4 processes, and met the strict criteria.
- **Fine** was rerun from scratch on 2026-12-29 on the same R3 fine grid with the same conservative under-relaxation and 4 processes; it auto-stopped at 9,450 of 10,000 steps. Continuity window max was 1.5979e-6, k 8.006e-7, omega 8.5872e-8; CL/CD ranges were 9.7405e-5 / 3.8228e-6, all within criteria. An earlier interrupted 2,700-step fine run was retained unchanged.
- **Coarse** was tried with SIMPLE at pressure 0.2 (10,000 steps; continuity window max 6.9218e-5), with stronger damping at pressure 0.15 (1,925 additional actual steps; window max 6.9247e-5), with a short SIMPLEC trial stopped on 2026-12-27 (evidence retained only), and finally with a **Coupled steady + pseudo-time global-time-step (scale factor 0.1)** continuation from the existing R3 coarse baseline. A one-step probe first confirmed the readbacks; the bounded run then added 1,500 steps, for **11,500 cumulative steps**, stopped on `max_iters`, and remained **`strict=false`**: continuity window max **7.5602e-5 > 1e-5** (about 1.3e-5 to 7.7e-5), k window max 1.0581e-7, omega 9.0737e-8. CL/CD ranges were 6.042e-8 / 1.129e-8 (forces already very steady), final CL 1.068598168758 and CD 0.012747350395. The residual criterion was not met; coarse attempts were stopped after this Coupled run.

## 2. Why no formal GCI and no sign-off

1. All three grids meeting the original strict criterion is a prerequisite. Coarse is `strict=false`, so the prerequisite is not met.
2. Even taking the diagnostic tool output only (`Fs = 3`, no formal order supplied):
   - **CL**: coarse 1.068598169 < medium 1.076962720 < fine 1.076965415. The medium-minus-fine difference is only about 2.695e-6, while coarse-minus-medium is about 8.365e-3. The diagnostic `p_obs = 30.60829` and `GCI_fine ≈ 1.216e-07%` come from a coarse-grid outlier and medium/fine near-coincidence. They are **not an asymptotic result and not sign-off-grade**.
   - **CD**: coarse 0.012747350 > fine 0.012712103 > medium 0.012673603 is **non-monotonic**. `gci_three_grid` raises `ValueError: oscillatory grid convergence (eps32/eps21 < 0)` for CD, so no positive p or GCI is reported.
   - **L/D** is not computable because CD oscillates (values are about 83.829 / 84.977 / 84.720).
3. Every numeric field in the diagnostic `gci_result.json` / `SUMMARY.json` is marked diagnostic only. It must not be cited as a formal GCI, grid independence, a strict three-grid discretisation-error estimate or a sign-off basis.
4. **The earlier R2 statement remains accurate, but R3 was not successful.** NACA 0012 2D SST at alpha = 10 degrees, second round (R2, 2026-12-27) remains the "first three-grid discretisation-error estimate meeting the strict convergence criterion (CL/CD)": all three R2 grids were strict, but the observed CD order was 15.14 and the coarse-grid outlier makes GCI_fine artificially small. R2 was already non-asymptotic and was not sign-off-grade or validation-grade. R3 used a separately built R3 grid family and did not reproduce R2; its coarse grid never met the strict criterion, so **R3 did not establish a formal GCI**.

## 3. Integrity and scope

- All new R3 runs, meshes and scripts stayed inside the isolated R3 study. Read-only integrity checks of the existing live run set before and after the second day showed the same file count, total bytes and aggregate SHA-256, with no added, removed or changed files. Earlier R1/R2 runs, the earlier interrupted fine run and existing live results were not modified.
- The study covers this one NACA 0012 case at one angle of attack, turbulence model and discretisation setup. It does not separate modelling error, wall-treatment assumptions or experimental uncertainty, and it does not support a validation-grade or design sign-off claim.
- For the Celik et al. (2008) method and its scope, see [GCI method and current status](gci_method_celik2008.md) (Chinese). The offline calculator is `cfdautopipe/gci.py` with `tests/test_gci.py`.
