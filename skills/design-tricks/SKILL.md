---
name: design-tricks
description: Detect cynical study-design and statistical tricks engineered to manufacture a preferred outcome even when the paper follows its own stated protocol.
---

# Cynical study design and statistical tricks

A study can have zero arithmetic typos and still be engineered to guarantee one conclusion. Always interrogate these eight patterns in Methods and Protocols:

1. **Case-counting window / miscategorization bias** *(Fung, Jones & Doshi 2023-2024; Fenton & Neil 2023-2024)* — Check whether post-intervention cases in the first 7, 14, or 21 days are excluded in the treated arm (or reclassified as unvaccinated) while controls are counted from Day 0. Run the counterfactual 0%-placebo Recipe in `engine/detectors/design_tricks.py`.
2. **Immortal time bias** *(Suissa 2008)* — Check whether pre-treatment person-time is assigned to the treated cohort.
3. **Active-comparator / adjuvant-placebo safety laundering** — Check whether the "placebo" is actually another licensed vaccine or an aluminum/lipid adjuvant; chase the comparator chain upstream via `engine/detectors/nose.py`.
4. **Enrichment / run-in washout selection** — Check whether subjects were exposed to the drug *before* randomization and intolerant/non-responding patients were dropped before Day 0.
5. **Composite endpoint padding** — Check whether frequent soft surrogates (asymptomatic positivity, lab scores) are bundled with rare hard outcomes (death, hospitalization) and verify component-level p-values.
6. **Healthy-user / healthy-vaccinee confounding** — In observational cohorts claiming mortality benefit, demand negative-control outcomes (non-target or accidental mortality).
7. **Safety-window truncation & non-serious AE omission** — Check whether solicited/unsolicited AEs stop at 4-28 days or whether a "Safety Study" omits non-serious AEs entirely.
8. **Relative-risk spin & unadjusted subgroup fishing** — Always compute ARR and NNT from raw 2x2 counts alongside any headline RRR.

## Contributing a new trick via PR

Add a detector + counterfactual Recipe in `engine/detectors/design_tricks.py`, plus **one positive fixture and one clean negative control** in `benchmarks/corpus.py`. Run `uv run scripts/verify_pr.py` before opening your PR.
