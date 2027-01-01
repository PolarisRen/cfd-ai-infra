# STAR-CCM+ 2306 sphere URANS-SST pilot status (2027-01-01)

> **Status: isolated research prototype; not a product feature, not statistically stationary, not validation-grade and not sign-off-grade.** It uses a single coarse mesh and a single time step. Raw solver files, real run identifiers and local data paths are not bundled with this public repository.

## 1. Setup

- Solver: STAR-CCM+ 2306 (18.04.008-R8), headless, one process.
- Case: 3D sphere, coarse 0.08 m base mesh with **4,824 cells** and four prism layers; diameter `D = 0.2 m`, free-stream speed `U = 0.5 m/s`, `Re_D = 6383.28`.
- Physics: constant-density gas, SST Menter k-omega with an all-y+ wall treatment, segregated flow; boundary conditions and reference quantities inherited from the earlier steady coarse case.
- Time: implicit unsteady, **second-order time**, `dt = 0.02 s` (`dt*U/D = 0.05`), 20 inner iterations per step. The earlier 12 s pilot (600 steps) was continued by reopening its saved unsteady `.sim` read-only and running **1,400 additional steps**, reaching **2,000 steps / 40.0 s** (`100 D/U`). The continuation used three segments and a fresh STAR server per segment.
- Cost: STAR wall time for the 40 s continuation task (including probe and readback) was **1,448.1 s (24.1 min)**, within its 45-minute budget; no OOM or timeout occurred.
- Residuals and readback: **2,000/2,000 steps** met the per-step inner residual target (last-step max residual **1.407e-10**; full-run max 3.986e-6 at step 1); the new-server readback passed **35/35** checks.

## 2. Force coefficients

| Window | CD (mean ± std) | CL (mean ± std) | Cz (mean ± std) |
|---|---:|---:|---:|
| Initial steady | 0.587953 | −0.198890 | −0.197598 |
| 12 s (step 600) | 0.5879583 | −0.1997489 | −0.1967214 |
| 40 s (step 2000) | 0.5879596 | −0.1998626 | −0.1966068 |
| All 0-40 s (2,000 steps) | 0.587958426 ± 1.53e-6 | −0.199728566 ± 2.15e-4 | −0.196742458 ± 2.18e-4 |
| Last 2 s (100 steps) | 0.587959573 ± 1.06e-9 | −0.199862411 ± 9.8e-8 | −0.196606993 ± 9.9e-8 |

- Lateral force vector magnitude `|Clat|` went from **0.2803605** initially to **0.2803557** at 40 s; its direction angle changed from **−135.187°** to **−135.470°**. The lateral force remains far from zero: this is still a symmetry-broken, approximately steady asymmetric branch, not a symmetric wake.
- **No periodic shedding or limit cycle was observed.** Along the 0-40 s history, 4 s block-mean differences of CL halve roughly every 4 s. In the 20-40 s window, the detrended FFT shows a decaying low-frequency continuum rather than a narrow periodic peak, the ACF has no positive recurrence peak, and each variable crosses its detrended mean only once.
- **Still not statistically stationary.** The 20-40 s 2 s block means retain a very small systematic drift (linear R² about 0.83-0.85; relative change over 20 s about 3.85e-7 for CD, −1.01e-4 for CL and +1.03e-4 for Cz). The tail is better described as a quasi-steady exponential relaxation toward a nearby asymmetric fixed point. It is not a signed-off time average or validation-grade result.

## 3. Limits and interpretation

- One coarse mesh and one time step (`dt = 0.02 s`); no grid-independence or time-step study, no measured y+ for this run, and no perturbed-initial-field or symmetric-initial-field sensitivity. Forcing/FFT/ACF checks are diagnostic only; no Strouhal number is reported.
- The earlier 12 s solution is itself still slowly drifting; the restart keeps the same model, mesh and discretisation, but different solver processes can introduce small numerical-path differences (boundary duplicate rows matched).
- Extending the same setup further (for example to 60-80 s) has low value because it would repeat the same relaxation tail; it is not recommended as the next step. To test whether the asymmetric state is a true fixed point or whether the wake instability is suppressed by numerical dissipation, the useful next steps are a perturbed/symmetric initial field, a halved time step (`dt = 0.01 s`) or a medium mesh.
- The pilot is a diagnostic isolated study, not integrated into the product. STAR-CCM+ 3D steady terminal field slices and the single-phase scope are unchanged; STAR 2D, transient URANS and multiphase VOF are not product features. It does not constitute validation-grade, grid-independent, statistically converged or engineering sign-off evidence.
