# Paper Forensics

Open, skill-based, PR-driven scientific paper auditing. Works with Antigravity, Gemini, Claude, local Ollama, or plain Python.

## Five focus areas
1. **Table parsing and exact recalculation** (JATS XML, PDFs, `.xlsx`/`.csv` Source Data, 2x2 ARR/RR/OR/NNT, CONSORT flow).
2. **Fabricated and duplicated data** (Blacklight PRNG fingerprinting, in-workbook copy-paste/shifted/affine clones).
3. **Incorrect statistics** (`statcheck` decision flips, CI log-symmetry, linear-scale OR traps, GRIM/GRIMMER, Carlisle-Stouffer, ClinicalTrials.gov AE denominator splits).
4. **Conflicts of interest and unexamined assumptions** (cross-paper COI omissions, symmetric COI, market-blindspot premises).
5. **Cynical study design and statistical tricks** (case-counting window / miscategorization bias with counterfactual 0%-placebo Recipes, immortal time bias, active-comparator safety laundering, run-in washout selection, composite endpoint padding).

## Quick start

```bash
uv run pytest -q
uv run scripts/verify_pr.py
```

## Contributing via Pull Request

- **Audit PR:** Add `audits/<doi-or-nct>/audit.json` (plus optional `recipes/*.py`) and run `uv run scripts/verify_pr.py`.
- **Detector / Trick PR:** Add a detector in `engine/detectors/` plus one positive and one clean negative control in `tests/`.
- CI validates every schema, executes every Recipe in a sandbox, enforces zero-intent factual reporting, and rebuilds `registry/audits.db` on merge.
