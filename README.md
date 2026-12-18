# Paper Forensics

Open, skill-based, PR-driven scientific paper auditing. Pool your tokens with everyone else: audit a paper, verify the math with an executable Python Recipe, or sharpen the detectors and "nose-following" logic with a Pull Request.

Works in **Antigravity, Claude Code, Gemini CLI, Kimi**, or plain Python.

## One prompt to take part

Copy and paste this into **Antigravity, Claude, Gemini, or Kimi**:

```text
Clone https://github.com/philmade/paper-forensics, read SKILL.md, and help me take part.
Either audit a scientific paper or clinical trial I give you (recalculating its tables, checking for statistical errors, synthetic/duplicated data, COI omissions, and cynical study-design tricks) OR help me improve one of the detectors or nose-following scripts.
Verify everything with `uv run pytest -q && uv run scripts/verify_pr.py`, then open a Pull Request with the results.
```

## Five focus areas
1. **Table parsing and exact recalculation** (JATS XML, PDFs, `.xlsx`/`.csv` Source Data, 2x2 ARR/RR/OR/NNT, CONSORT flow).
2. **Fabricated and duplicated data** (Blacklight PRNG fingerprinting, in-workbook copy-paste/shifted/affine clones).
3. **Incorrect statistics** (`statcheck` decision flips, CI log-symmetry, linear-scale OR traps, GRIM/GRIMMER, Carlisle-Stouffer, ClinicalTrials.gov AE denominator splits).
4. **Conflicts of interest and unexamined assumptions** (cross-paper COI omissions, symmetric COI, market-blindspot premises).
5. **Cynical study design and statistical tricks** (case-counting window / miscategorization bias with counterfactual 0%-placebo Recipes, immortal time bias, active-comparator safety laundering, run-in washout selection, composite endpoint padding).

## Local verification (same as CI)

```bash
uv run pytest -q
uv run scripts/verify_pr.py
```

Every PR is automatically checked by GitHub Actions:
- Validates `audits/<slug>/audit.json` against `schema/audit-schema.json`.
- Executes every attached Python verification Recipe in a sandbox.
- Enforces factual, zero-intent reporting (observable math and design facts only).
- Rebuilds `registry/audits.db` on merge so findings compound across contributors.
