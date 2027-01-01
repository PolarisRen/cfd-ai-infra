# 2D VOF rectangular-cylinder pilot status (2026-12-29)

> **Status: bounded mechanical and trend pilot only; not statistically converged and not validation-grade.** The pilot is **not integrated into the product**, and it does **not** support claims of time-averaged CD, CL_rms, Strouhal number or error below 7%. Raw solver outputs, real run identifiers and local data paths are not bundled with this public repository.

## 1. Case and numerical setup

- Geometry: 2D rectangular cylinder, width ratio `w/l = 3.0`, submergence `d/l = 4.5`, domain `70l x 25l`, undisturbed free surface at `y = 0.5 m`.
- Mesh: unstructured triangular pilot mesh with **67,158 triangles / 33,974 nodes**; this is not the finer reference mesh of the related paper.
- Solver: Ansys Fluent 2025 R1 with PyFluent 0.42.1, 2D double precision, VOF with SST k-omega and an open-channel setup, 2 processes.
- Time stepping: `dt = 0.001 s`. The canonical second-order transient setting was written and read back after setup, before saving the setup case and after initialization, and the saved setup/final case HDF5 flags confirmed bounded second-order time. This is a bounded second-order Fluent option, not a claim of equivalence to a paper's Crank-Nicolson implementation or of time-step independence.

## 2. Runs completed

- **`pilot_main_h` (3-step mechanical check):** `completed_steps`, `t = 0` to `0.003 s`, `dt = 0.001 s`, at most 20 inner iterations per step (actual 20/15/9), about 61 s wall time. It established that setup, time advance and force readback worked; it also exposed a stale/alias readback of `setup.general.solver.time`, addressed by the canonical setting above.
- **`pilot_long_001` (250-step bounded pilot):** **250/250 physical steps completed** (50 warmup + 200 production), `t = 0` to `0.250 s`, `dt = 0.001 s`, 2 processes. Wall time was 393.17 s including launch; the 35-minute budget was not triggered. Checkpoints at steps 50/100/150/200 and the final case/data were saved; every step recorded `ok=True`.
- Production steps 51-250 all had the tool's per-step inner-iteration `converged_flag=true` (3-7 inner iterations). Continuity residual at the last inner iteration averaged about 9.3e-4 (max 9.9978e-4, step 250 value 8.9435e-4). This is mechanical inner-iteration behaviour only, not statistical convergence.

## 3. Force results and known issues

- **CDx is still drifting.** Production-window mean (200 steps) was **2.1993 ± 0.0598** (range 2.1128-2.3108); the last 50 steps gave **2.1340 ± 0.0128**. The slope of the last 100 steps is negative while that of the last 50 steps is positive, so it has not settled to a constant. These are descriptive statistics of a 0.2 s window, not a converged time mean, and are not directly comparable as an error against a paper value.
- **First-step Fx pulse remains.** `warmup_1` had `Fx = 3519.27 N/m` (`CDx = 1126.17`, pressure-dominated), caused by the uniform initial `Ux = 0.25` patch being inconsistent with no-slip walls. Step 2 dropped to `Fx = 5.12 N/m` (`CDx = 1.64`) and step 3 to `1.16 N/m` (`CDx = 0.37`); `warmup_1/2` had `converged_flag=false`, and warmup 3 onward were `true`.
- **Vertical force is buoyancy-dominated.** The earlier `Fy` startup spike around 4197 N/m is gone: `warmup_1` was about 299.65 N/m and the production mean was 293.79 N/m, close to the fully submerged hydrostatic value 294.20 N/m. Raw `CDy` near 31.34 is a buoyancy-dominated raw ratio, not a dynamic lift coefficient; buoyancy was not subtracted.
- **Persistent reversed flow at the top pressure outlet (zone 9).** The transcript contains 1,120 `Reversed flow` warnings, all at the top pressure outlet, across **249/250 physical steps** (only the last sampled chunk had no warning); there were 2-20 warnings per step and up to 139 faces. The open-channel outlet (zone 6) had zero reversed-flow warnings. At setup the top `phase-1` backflow alpha setter returned `InactiveObjectError`, so the intended top phase boundary was **not** verified. Top mass and phase flow rates were not recorded, so the impact cannot be quantified. Turbulence-viscosity limiting warnings were zero in this run.
- Alpha probes remained stratified overall (air probes 0, water probes near 1), with a small local variation at the probe just below the free surface (minimum 0.9532, final 0.965987). This shows small interface motion, not a settled interface.

## 4. What cannot be claimed

- The physical time of 0.25 s is far shorter than the roughly 200-300 s statistical window of the related paper; this is a single mesh and a single time step. No grid, time-step or domain sensitivity, PSD or uncertainty analysis was done.
- Because of the unresolved top-outlet backflow, the remaining startup pulse and the drifting CDx, the run is **not statistically converged and not validation-grade**. Do not report a time-averaged CD, CL_rms, Strouhal number or an error below 7% from this pilot.
- The product does not yet support this VOF setup; the relevant journal backend remains fail-closed. The pilot required study-side setup/initialization helpers and does not change production code or an earlier reference simulation directory.

## 5. Ordinary run record

A real run record was registered for the 250-step pilot, separate from the solver archive. It is an **ordinary run record, not a verification archive entry**: terminal state `completed_with_warnings`, outcome `diagnostic_only` / `not_validated`, convergence not claimed, 250 iterations, three warnings (`PILOT_NOT_VALIDATED`, `TOP_OUTLET_BACKFLOW`, `WARMUP_FX_PULSE`). It appears as the first card in the run-progress list. It is marked as imported from isolated study evidence rather than launched through the live CFD driver. No user focus-metric ledger was written.

## 6. Suggested next steps (not done here)

1. Diagnose and fix the top pressure-outlet reversed flow (distance to the free surface, air-phase behavior, backflow phase/turbulence settings); add top and outlet mass/phase flow accounting.
2. Reduce the initial inconsistency with an inlet-velocity ramp or a more consistent pre-developed initial field, while keeping canonical second-order readback and fail-closed checks.
3. Only after those fixes, run a longer bounded pilot to examine statistical windows and tail trends; paper-scale durations, finer meshes and time-step sensitivity come later. Until then results remain trend-only and time-averaged CL_rms/St stay unset.
