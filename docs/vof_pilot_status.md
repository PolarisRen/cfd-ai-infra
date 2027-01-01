# 2D VOF rectangular-cylinder pilot status (updated 2027-01-01)

> **Status: bounded mechanical and trend pilots only; not statistically converged and not validation-grade.** The pilots are **not integrated into the product** and do **not** support claims of time-averaged CD, CL_rms, Strouhal number or error below 7%. Raw solver outputs, real run identifiers and local data paths are not bundled with this public repository.

The 2027-01-01 500-step pilot fixed the top-backflow phase setting and removed the first-step thousand-level Fx pulse with a 50-step cosine inlet ramp. CDx nevertheless keeps rising, the free-surface probe above the initial surface becomes water, and turbulent-viscosity limiter warnings remain; it is still a trend pilot.

## 1. Case and numerical setup

- Geometry: 2D rectangular cylinder, width ratio `w/l = 3.0`, submergence `d/l = 4.5`, domain `70l x 25l`, undisturbed free surface at `y = 0.5 m`.
- Mesh: unstructured triangular pilot mesh with **67,158 triangles / 33,974 nodes**; this is not the finer reference mesh of the related paper.
- Solver: Ansys Fluent 2025 R1 with PyFluent 0.42.1, 2D double precision, VOF with SST k-omega and an open-channel setup, 2 processes.
- Time step: `dt = 0.001 s`. The canonical second-order transient setting was written and read back after setup, before saving the setup case and after initialization; saved setup/final case HDF5 flags confirmed bounded second-order time. This is a bounded second-order Fluent option, not a claim of equivalence to a paper's Crank-Nicolson implementation or of time-step independence.

## 2. Runs completed

- **`pilot_main_h` (2026-12-29, 3-step mechanical check):** `completed_steps`, `t = 0` to `0.003 s`, `dt = 0.001 s`, at most 20 inner iterations per step (actual 20/15/9), about 61 s wall time. It established that setup, time advance and force readback worked.
- **`pilot_long_001` (2026-12-29, 250-step baseline):** 250/250 physical steps (50 warmup + 200 production), `t = 0` to `0.250 s`, `dt = 0.001 s`, 2 processes, 393.17 s wall time. Production-window mean CDx was 2.1993 ± 0.0598 and the last 50 steps gave 2.1340 ± 0.0128. The first-step Fx pulse remained (`warmup_1` Fx = 3519.27 N/m), and the top pressure outlet had persistent reversed-flow warnings (1,120 warnings across 249/250 steps). This run is retained as the earlier baseline.
- **`pilot_long_002` (2027-01-01, 500-step bounded pilot):** **500/500 physical steps completed** (50 warmup, which also form a 50-step cosine inlet ramp, + 450 production), `t = 0` to `0.500 s`, `dt = 0.001 s`, 2 processes. Wall time was **840.89 s** including launch; the 50-minute budget was not triggered; checkpoints every 50 steps and the final case/data were saved; no failed step.
- **Top-backflow phase fix (verified):** the active VOF backflow phase in this build is **`phase-2` (water)**, not `phase-1`. The top pressure outlet was set to `Backflow Volume Fraction` with the backflow volume fraction explicitly `0` and read back; the added `top_air` probe had water alpha **0 for all 501 samples**. Top-outlet (zone 9) reversed-flow warnings fell from 1,120 warnings across 249/250 steps to **50 warnings during initial startup only**, with **zero in production** and the last 100 steps. The open-channel outlet (zone 6) still had **629 transient warnings** during startup/early production (to about step 300), zero in the last 100 steps.
- **Turbulent-viscosity limiter warnings:** **1,715 warnings across 499/500 steps** in this run (the previous run had zero). This is a remaining risk for turbulence and force credibility even though production steps carry the per-step `converged_flag=true`.
- **50-step cosine inlet ramp:** initial probes had zero velocity; inlet velocity followed a cosine ramp from 0 to 0.25 m/s over 50 steps and read back within 1e-12 for all 50 steps. The first-step thousand-level Fx pulse is gone: `warmup_1` had **Fx = −6.255 N/m, CDx = −2.0016, Fy = 265.70 N/m**. However, the ramp creates a broad startup hump: **warmup_26 peak Fx = 35.72 N/m (CDx = 11.43)**, **warmup_25 peak Fy = 480.73 N/m**; `warmup_1` still had `converged_flag=false`. This hump is a startup transient, not a physical result.

## 3. Force results and remaining issues

- **Production CDx is still rising.** Over production steps 51-500 (450 steps), CDx mean was **4.0698 ± 0.6364** (range **3.2221-5.3232**). The five 100-step means were **3.2961, 3.6423, 4.1250, 4.6734 and 4.9888**; the last 50 steps gave **5.1540 ± 0.1003**, and step 500 (5.32317) was the production maximum. The last-100-step slope was +0.6598 per 100 steps and the last-50-step slope +0.6948 per 100 steps. These are descriptive statistics of a 0.5 s window, not a converged time mean.
- **Vertical force is buoyancy-dominated and above the fully submerged reference.** Production mean Fy was 336.25 N/m; the raw `CDy` mean was 35.8667 versus the normalized fully submerged hydrostatic reference 31.38128, about 14.3% higher. Raw CDy is not a dynamic lift coefficient; buoyancy was not subtracted, and CL_rms must not be reported from this pilot.
- **Free surface moved past the `y = 0.505 m` probe.** The water-phase fraction at `fs_above` (y = 0.505) rose from 0 to **0.99821** by step 500 (first above 0.01 at step 78, above 0.5 at step 151, above 0.9 at step 249, above 0.99 at step 399). `fs_below` stayed 1 and `top_air` stayed 0 throughout. The free surface is far from stationary.
- **Inner-iteration convergence is not statistical convergence.** Production steps 51-500 all reported `converged_flag=true` (2-3 inner iterations, mean 2.31); continuity residual at the last inner iteration averaged 3.4241e-5 (max 1.0835e-4, step 500 value 2.8138e-5), while velocity residuals plateaued around 1.3e-4 to 1.8e-4. Warmup 1 was `false`, warmup 2-50 were `true`.
- **The 2026-12-29 baseline numbers for reference:** `pilot_long_001` production CDx mean 2.1993 ± 0.0598, last 50 steps 2.1340 ± 0.0128; first-step Fx 3519.27 N/m; top zone 9 reversed flow 249/250 steps and 1,120 warnings; top `phase-1` backflow alpha setter inactive. Those issues were the starting point for the 2027-01-01 pilot.

## 4. What cannot be claimed

- The physical time of 0.5 s is still far shorter than the roughly 200-300 s statistical window of the related paper; this is a single mesh and a single time step. No grid, time-step or domain sensitivity, PSD or uncertainty analysis was done.
- Because CDx is still rising, the free surface crosses the upper probe, a ramp startup hump remains and limiter warnings persist, the run is **not statistically converged and not validation-grade**. Do not report a time-averaged CD, CL_rms, Strouhal number or an error below 7% from either pilot.
- The product does not yet support this VOF setup; the relevant journal backend remains fail-closed. The pilots required study-side setup/initialization helpers and do not change production code or an earlier reference simulation directory.

## 5. Ordinary run records

Two real run records were registered for the 250-step and 500-step pilots, separate from the solver archives. They are **ordinary run records, not verification archive entries**. The newer 500-step record has terminal state `completed_with_warnings`, outcome `diagnostic_only` / `not_validated`, convergence not claimed, 500 physical steps, and six warnings (`PILOT_NOT_VALIDATED`, `FREE_SURFACE_DRIFT`, `CDX_RISING_TREND`, `RAMP_STARTUP_HUMP`, `TURBULENCE_LIMIT`, `OUTLET_BACKFLOW_TRANSIENT`). It appears at the top of the run-progress list / API; the earlier 250-step ordinary record is still present. Both are marked as imported from isolated study evidence rather than launched through the live CFD driver. No user focus-metric ledger was written.

## 6. Suggested next steps (not done here)

1. Keep the verified top-backflow phase setting and add top/outlet mass and phase-flow accounting; audit the transient outlet-zone-6 backflow before longer statistical runs.
2. Address the turbulence-viscosity limiter warnings (mesh, near-wall treatment, turbulence settings) and the ramp-induced startup hump (ramp profile/initial-field consistency) without hiding or truncating the transient.
3. Only after those issues are understood, run a longer bounded pilot to examine statistical windows and tail trends. Paper-scale durations, finer meshes and time-step sensitivity come later. Until then results remain trend-only and time-averaged CL_rms/St stay unset.
