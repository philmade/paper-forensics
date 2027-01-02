"""PR Verification CI Gate for Paper Forensics.

Checks every audit under `audits/*/audit.json`:
  1. Validates against `schema/audit-schema.json`.
  2. Executes every inline Recipe AND every `recipes/*.py` file in a subprocess.
  3. Enforces the Zero-Intent Linter (fails if claims allege fraud/misconduct/intent).
  4. Rebuilds `registry/audits.db` cleanly from all verified audits.

Exit code 0 = PR ready to merge. Non-zero = CI blocks merge with exact reasons.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.store import DEFAULT_DB_PATH, DEFAULT_SCHEMA_PATH, save_audit, validate_audit, verify_recipe

AUDITS_DIR = REPO_ROOT / "audits"

_RE_INTENT = re.compile(
    r"\b(?:fraud|fraudulent|deliberately\s+fabricated|intentionally\s+faked|scientific\s+misconduct)\b",
    re.IGNORECASE,
)


def main() -> int:
    audit_files = sorted(AUDITS_DIR.glob("*/audit.json"))
    failures: list[str] = []
    verified_audits = 0
    verified_recipes = 0

    if DEFAULT_DB_PATH.exists():
        DEFAULT_DB_PATH.unlink()

    for af in audit_files:
        slug = af.parent.name
        try:
            payload = json.loads(af.read_text(encoding="utf-8"))
        except Exception as exc:
            failures.append(f"{slug}: invalid JSON ({exc})")
            continue

        ok, errs = validate_audit(payload, DEFAULT_SCHEMA_PATH)
        if not ok:
            failures.append(f"{slug}: schema errors -> {errs}")
            continue

        # Zero-intent check across summary, flags[].claim, needs_review[].reason, and second_check[].result
        if _RE_INTENT.search(str(payload.get("summary", ""))):
            failures.append(f"{slug}: zero-intent violation in summary")
        for fl in payload.get("flags", []):
            if _RE_INTENT.search(str(fl.get("claim", ""))):
                failures.append(f"{slug}: zero-intent violation in claim: {fl.get('claim')}")
        for nr in payload.get("needs_review", []) or []:
            if isinstance(nr, dict) and _RE_INTENT.search(str(nr.get("reason", ""))):
                failures.append(f"{slug}: zero-intent violation in needs_review: {nr.get('reason')}")
        for sc in payload.get("second_check", []):
            if _RE_INTENT.search(sc["result"]):
                failures.append(f"{slug}: zero-intent violation in second_check: {sc['result']}")

        # Verify standalone recipe files under audits/<slug>/recipes/*.py
        for rf in sorted((af.parent / "recipes").glob("*.py")):
            r_ok, r_out = verify_recipe(rf.read_text(encoding="utf-8"))
            if not r_ok:
                failures.append(f"{slug}/{rf.name}: recipe failed -> {r_out}")
            else:
                verified_recipes += 1

        # Verify inline recipes and persist into registry/audits.db
        res = save_audit(payload, db_path=DEFAULT_DB_PATH, run_recipes=True)
        if res["recipes_verified"] != res["recipes_total"]:
            failures.append(
                f"{slug}: inline recipe verification failed "
                f"({res['recipes_verified']}/{res['recipes_total']})"
            )
        verified_recipes += res["recipes_verified"]
        verified_audits += 1

    print(
        f"PR Verification: {verified_audits} audit(s) checked, "
        f"{verified_recipes} recipe(s) executed & verified, {len(failures)} failure(s)."
    )
    if failures:
        for f in failures:
            print("  FAIL:", f)
        return 1

    # Rebuild human-readable public ledger at AUDITS.md
    lines = [
        "# Public Audit Ledger",
        "",
        "Every row below passed automated schema validation, zero-intent linting, and Python recipe verification.",
        "",
        "| Target | Outcome | Title | Summary | Audit |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for af in audit_files:
        slug = af.parent.name
        p = json.loads(af.read_text(encoding="utf-8"))
        title = str(p.get("title", "")).replace("|", "-")[:80]
        summary = str(p.get("summary", "")).replace("|", "-")[:140]
        lines.append(
            f"| `{p.get('target', slug)}` | **{p.get('outcome', '')}** | {title} | {summary}... | [audit.json](audits/{slug}/audit.json) |"
        )
    (REPO_ROOT / "AUDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
