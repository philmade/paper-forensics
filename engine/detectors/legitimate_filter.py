"""Legitimate-Explanation-First disclosure scanner.

Before escalating a PRNG / synthetic-data or granularity flag, explicitly
searches Methods, captions, and text for legitimate simulation disclosures
(simulated, synthetic, bootstrap, permutation, jitter, imputation, Monte Carlo,
null model, toy example). Matched flags are routed to `needs_review` instead of
emitting false-positive fraud/fabrication flags.
"""

from __future__ import annotations

import re
from typing import Any

DISCLOSURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("simulated", re.compile(r"\bsimulat(?:ed|ion|ing)\b", re.IGNORECASE)),
    ("synthetic", re.compile(r"\bsynthetic(?:ally)?\b", re.IGNORECASE)),
    ("bootstrap", re.compile(r"\bbootstrap(?:ped|ping)?\b", re.IGNORECASE)),
    ("permutation", re.compile(r"\bpermut(?:ed|ation|ations)\b", re.IGNORECASE)),
    ("jitter", re.compile(r"\bjitter(?:ed|ing)?\b", re.IGNORECASE)),
    ("imputation", re.compile(r"\bimput(?:ed|ation|ing)\b", re.IGNORECASE)),
    ("monte_carlo", re.compile(r"\bmonte\s+carlo\b", re.IGNORECASE)),
    ("null_model", re.compile(r"\bnull\s+(?:model|distribution)\b", re.IGNORECASE)),
    ("toy_example", re.compile(r"\btoy\s+example\b", re.IGNORECASE)),
)


def find_legitimate_disclosures(text: str) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for label, pat in DISCLOSURE_PATTERNS:
        m = pat.search(text)
        if m:
            start = max(0, m.start() - 40)
            end = min(len(text), m.end() + 60)
            hits.append(
                {
                    "keyword": label,
                    "snippet": text[start:end].replace("\n", " ").strip(),
                }
            )
    return hits


def apply_legitimate_filter(
    flags: list[dict[str, Any]],
    context_text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split candidate flags into (confirmed_flags, needs_review).

    Only routes synthetic-data flags when explicit simulation disclosures appear
    in the Methods/captions text.
    """
    disclosures = find_legitimate_disclosures(context_text)
    if not disclosures:
        return flags, []

    confirmed: list[dict[str, Any]] = []
    needs_review: list[dict[str, Any]] = []
    for fl in flags:
        if fl.get("kind") == "synthetic-data":
            needs_review.append(
                {
                    "reason": "PRNG match coincides with explicit simulation/synthetic disclosure in text/methods.",
                    "disclosures": disclosures,
                    "candidate_flag": fl,
                }
            )
        else:
            confirmed.append(fl)
    return confirmed, needs_review
