# Acceptance Criteria: Engineering Feasibility and Academic Validation

[English](ACCEPTANCE_CRITERIA.en.md) | [简体中文](验收标准_工程可行与学术验证.md)

> Applies to: case acceptance in CFDAutoPipe, the `acceptance` field of knowledge-base problem/recipe cards, and conclusion grading in reports.
> Purpose: separate "**engineering-feasible within 5%**" from "**academically validated**", so engineering screening is not misrepresented as a validation-grade conclusion.
> Companions: [knowledge-base review checklist](../knowledge/REVIEW_CHECKLIST.en.md), [citation policy](../knowledge/CITATION_POLICY.en.md), [contributing guide](CONTRIBUTING_GUIDE.en.md).

## 0. Two sets of criteria, not the same thing

| Criteria | Question answered | Allowed conclusions | Not allowed |
|---|---|---|---|
| **Engineering feasibility (screening)** | Is this model/case/approach worth continuing to use in engineering? | "Engineering-feasible", "meets the project screening threshold", "can serve as a candidate for the next design/test step" | "Validated", "academic-validation grade", "universally accurate", "error is guaranteed ≤5%" |
| **Academic validation (Verification & Validation)** | Have the numerical implementation and physical model been rigorously verified, and can the results be independently confirmed? | A "validation result" under a clear scope of applicability, mesh/time-step uncertainty, reference uncertainty and independent review | Claiming full validation from a single comparison, a single total integral quantity, or 5% alone |

**5% is the project's internal engineering-feasibility screening threshold; it is not a universal threshold for academic validation, nor a uniform tolerance for all physical quantities.**

## 1. Engineering Feasibility (E level)

### 1.1 Applicability

- Used for scheme screening, design iteration, and ranking candidates for experiments/high-fidelity computations;
- Usually applies to **pre-agreed total integral quantities** (e.g. total drag coefficient `CD`, total lift coefficient `CL`, period-averaged quantities);
- Does not automatically cover local flow fields, separation points, base-drag/friction-drag components, moments, unsteady spectra, etc.

### 1.2 Must be written down in advance

1. **Target quantity and definition**: which quantity, how it is normalized, and the temporal/spatial averaging window;
2. **Reference and operating conditions**: same geometry, same Mach/Re/angle of attack/boundaries/properties; source of the reference (experiment/benchmark/high-fidelity) and its uncertainty (if any);
3. **Error metrics**:
   - Default: **overall mean absolute percentage deviation (MAPD)** = `mean(|y_i - y_ref,i| / |y_ref,i|) × 100%` (when the reference value is non-zero);
   - Also report the pointwise maximum relative error/deviation and its distribution, so the average does not hide local exceedances;
   - If the reference itself has uncertainty, prefer reporting the relationship of "numerical error vs. reference uncertainty" rather than a single percentage;
4. **Thresholds (engineering-feasibility grading)**:
   - **Preferred target ≤5%**: may be judged directly as engineering-feasible (screening level);
   - **5%–7%: acceptable as "conditionally engineering-feasible"**: state the amount above 5%, probable causes and risks, and strengthen pointwise/component checks; must not be called "fully meeting 5%";
   - **>7%: fails the current engineering-feasibility screening**;
   - **Majority rule**: by default, a **majority of the defined operating points (>50%; pre-agreeing on ≥80% is recommended)** must meet the threshold above, with no systematic exceedance; the pointwise maximum deviation/exceedance location must also be reported, not only the average;
   - A specific problem may be stricter; engineering-feasibility thresholds cannot replace necessary gates such as convergence and mesh/time-step quality;
5. **Quality prerequisites**: iterative/statistical convergence, mesh/time-step quality checks, no unexplained warnings; unconverged/diagnostic-only solutions must not be called engineering-feasible (only `diagnostic_only`);
6. **Applicability boundary**: state the regime, geometry, model and items that cannot be extrapolated.

### 1.3 Allowed wording of conclusions

> Under [the pre-defined operating conditions/reference/metric], the overall MAPD of total `CD` is X%: if ≤5%, judge it **engineering-feasible (screening level)**; if 5%–7%, judge it **conditionally engineering-feasible (screening level)** and explain the exceedance/risks and pointwise/component checks; if >7%, judge it **fails the current engineering-feasibility screening**. If pointwise data exist for the problem, also report the fraction of operating points meeting the threshold (majority rule).

This conclusion does not mean academic validation has passed, nor does it guarantee that components/local flow fields/other operating conditions meet the same threshold.

### 1.4 M107 example (currently literature evidence only; not recomputed by this library)

- Full-range mean absolute percentage deviations of four combinations in Ferfouri et al. (2025) against the zero-angle-of-attack drag of McCoy (1998) experiments: O-grid + Realizable k-ε **1.68%**, C-grid + SST k-ω **3.54%**, C-grid + Realizable k-ε **4.34%**, O-grid + SST k-ω **5.54%**.
- Under this project's engineering-feasibility screening criteria of "total drag MAPD ≤5% preferred, 5%–7% conditionally acceptable": all four are within ≤7%; the first three are ≤5%, and **O-grid + SST k-ω at 5.54% falls in the 5%–7% conditionally engineering-feasible band** (it cannot be written as ≤5%, nor as validation passed).
- The original paper reports only the full-range MAPD and does not give pointwise errors for the 13 Mach points in the verified EV; applying the "majority of operating points meet the threshold" rule requires first obtaining pointwise data, and the average alone cannot substitute for it.
- These are values reported by the paper's authors, not results recomputed by this library; the original has no formal GCI/observed order, and base drag can differ by 14%–26% between models (about 60% in transonic conditions). Therefore the M107 card remains `draft` and cannot be marked `verified` on this basis.

## 2. Academic Verification & Validation (A level)

### 2.1 Verification (numerical verification)

- Code verification: unit or analytical checks of discretization schemes/boundaries/units/reference quantities;
- Solution verification: grid independence (at least three grids/systematic GCI or equivalent uncertainty assessment), time-step/iterative convergence, sufficiently long statistical windows;
- Report observed order, extrapolated values, GCI/uncertainty, iterative/sampling convergence and anomalies (oscillations, near-zero quantities, unsteady wakes, etc.);
- "The paper did not do GCI" or "y+<0.5" must not be taken as verification passed.

### 2.2 Validation (confirmation)

- Compare with an **independent reference** (experiment/authoritative benchmark/high-fidelity result); the reference's operating conditions, geometry, boundaries and uncertainty must match;
- Report errors commensurate with the problem's objectives — pointwise/component/spectral/flow-field, etc. — rather than only a single total integral quantity;
- If the reference itself carries uncertainty or models disagree, provide an uncertainty budget and scope of applicability;
- Conclusions cover only the verified regime/geometry/model; do not extrapolate to unverified rotation, 3D, dynamic derivatives or Magnus, etc.

### 2.3 Review and knowledge-base status

- Requires **independent domain review by a non-author**; `verified` requires two independent reviewers + frozen evidence/case + reproducible records;
- A problem/recipe card with `reviewed` only means the problem definition/method has been reviewed; it does not mean a validation result exists;
- `verified` must meet the evidence thresholds in `knowledge/REVIEW_CHECKLIST.md`; authors cannot self-assess;
- Thresholds for academic validation are defined in advance for each specific problem; **the 5%–7% engineering-screening band cannot be used directly as an academic-validation conclusion**.

## 3. Recommended form for the problem card `acceptance` field

`acceptance` is a free-text field; the template below is recommended (do not omit the criteria):

```yaml
acceptance: >-
  [Engineering-feasibility screening, not academic validation]
  Target quantity: CD (total drag coefficient, normalized by the original freestream dynamic pressure and reference area);
  Reference: McCoy (1998) zero-angle-of-attack drag experiments; conditions: M107, Mach 0.5–3.0 (13 points), zero angle of attack / zero spin;
  Metric: overall mean absolute percentage deviation (MAPD; formula in docs/ACCEPTANCE_CRITERIA.en.md);
  Threshold: ≤5% (project-internal engineering-feasibility screening threshold); also report pointwise maximum deviation and base-drag/friction components;
  Quality prerequisites: iterative/statistical convergence, acceptable mesh/time-step uncertainty;
  Current results: four literature combinations 1.68%/3.54%/4.34%/5.54%; the first three pass, 5.54% does not; not recomputed by this library, remains draft;
  Limitations: no formal GCI in the original; base-drag difference between models 14%–26% (about 60% transonic); not applicable to 3D rotation/Magnus.
```

## 4. Red lines

- "Within 5%" must not replace mesh/time-step/statistical convergence checks;
- Deviations reported by authors in the literature must not be treated as our own acceptance results;
- Differences between models (e.g. base-drag differences between turbulence models) must not be written as errors relative to experiments;
- Engineering-feasibility screening must not be written as "academic-validation grade/validation passed/universal threshold";
- 2D axisymmetric zero-angle-of-attack results must not be extrapolated to 3D spinning projectiles, Magnus or dynamic coefficients.
