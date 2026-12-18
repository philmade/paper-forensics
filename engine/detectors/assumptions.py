"""The Assumption Interrogation Layer (first-class forensic module).

Extracts and challenges load-bearing background premises that a paper's claims
rest on — including market-shaped "consensus" assumptions (e.g., claiming
"there is no effective therapy for the common cold" despite RCT evidence for
early sterile/hypertonic saline nasal irrigation), adjuvant/active controls
framed as inert placebo, surrogate endpoints framed as clinical prevention,
and causal verbs used in observational designs.
"""

from __future__ import annotations

import re
from typing import Any

# Structured knowledge base of known unexamined / market-blindspot consensus premises
# that papers frequently inherit without interrogation. Designed to grow over time
# as contributors store audited assumptions in data/audits.db.
CONSENSUS_ASSUMPTION_REGISTRY: tuple[dict[str, Any], ...] = (
    {
        "id": "common-cold-no-therapy",
        "category": "consensus-premise",
        "pattern": re.compile(
            r"\bno\s+(?:effective\s+|proven\s+|approved\s+)?(?:therapy|treatment|cure)"
            r"(?:\s+(?:or|and)\s+(?:effective\s+|proven\s+)?(?:therapy|treatment|cure))?"
            r"\s+(?:exists\s+)?for\s+(?:the\s+)?common\s+cold",
            re.IGNORECASE,
        ),
        "premise": "Assumes no effective therapy or intervention exists for the common cold.",
        "verdict": "contradicted",
        "market_blindspot": True,
        "evidence_summary": (
            "Randomized clinical trial data (ELVIS, Ramalingam et al., Scientific Reports 2019, "
            "DOI 10.1038/s41598-018-37703-3; ELVIS-Kids 2024) reports reduced illness duration "
            "(~1.9 days) and viral shedding with early hypertonic/sterile saline nasal irrigation. "
            "Because sterile saline is unpatentable and low-margin, commercial incentives do not "
            "amplify it, turning market silence into an unexamined consensus premise."
        ),
        "flag_kind": "assumption-contradicted",
    },
)

_RE_ADJUVANT_PLACEBO = re.compile(
    r"placebo\s+(?:control\s+)?(?:consisting\s+of|containing|with)\s+[^.]{0,100}"
    r"(?:adjuvant|aluminum|aluminium|lipid\s+vehicle|active\s+comparator)",
    re.IGNORECASE,
)
_RE_PLACEBO_CLAIM = re.compile(r"\bcompared\s+to\s+placebo\b|\bvs\.?\s+placebo\b", re.IGNORECASE)

_RE_SURROGATE_ENDPOINT = re.compile(
    r"primary\s+endpoint\s+was\s+[^.]{0,120}(?:antibody\s+titer|neutralizing\s+antibody|biomarker|surrogate)",
    re.IGNORECASE,
)
_RE_CLINICAL_PREVENTION_CLAIM = re.compile(
    r"\bprevents?\s+(?:severe\s+)?(?:respiratory\s+disease|disease|death|mortality|hospitalization|dementia)\b",
    re.IGNORECASE,
)

_RE_OBSERVATIONAL = re.compile(
    r"\b(?:retrospective|observational|cohort|case-control|electronic\s+health\s+record|no\s+randomization)\b",
    re.IGNORECASE,
)
_RE_CAUSAL_VERB = re.compile(
    r"\b(?:prevents|protects\s+against|reduces\s+risk\s+by\s+\d+%)\b",
    re.IGNORECASE,
)


def audit_assumptions(
    text: str,
    methods_text: str = "",
    source_prefix: str = "Main text / Methods",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run deterministic Assumption Layer interrogation.

    Returns (assumptions_records, flags) ready to attach to the audit payload.
    """
    combined = f"{text}\n{methods_text}".strip()
    assumptions: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []

    # 1. Known unexamined consensus / market-blindspot premises
    for entry in CONSENSUS_ASSUMPTION_REGISTRY:
        m = entry["pattern"].search(combined)
        if m:
            snippet = combined[max(0, m.start() - 30) : min(len(combined), m.end() + 50)].strip()
            assumptions.append(
                {
                    "category": entry["category"],
                    "premise": entry["premise"],
                    "citation_status": "asserted-uncited",
                    "verdict": entry["verdict"],
                    "load_bearing": True,
                    "market_blindspot": bool(entry["market_blindspot"]),
                    "evidence_summary": entry["evidence_summary"],
                    "source": f"{source_prefix}: '{snippet}'",
                }
            )
            flags.append(
                {
                    "kind": entry["flag_kind"],
                    "claim": (
                        f"Load-bearing consensus premise '{m.group(0)}' is contradicted by "
                        f"primary RCT evidence (market-blindspot intervention omitted)."
                    ),
                    "severity": "moderate",
                    "source": f"{source_prefix}: '{snippet}'",
                    "detail": {
                        "integrity": "moderate",
                        "impact": "moderate",
                    },
                }
            )

    # 2. Comparator validity: active/adjuvant control framed as inert placebo
    m_adj = _RE_ADJUVANT_PLACEBO.search(combined)
    if m_adj and _RE_PLACEBO_CLAIM.search(text):
        snippet = m_adj.group(0).strip()
        assumptions.append(
            {
                "category": "comparator-validity",
                "premise": "Assumes comparator arm acts as an inert physiological placebo.",
                "citation_status": "implied",
                "verdict": "contradicted",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": (
                    f"Methods discloses non-inert comparator ('{snippet}') while abstract/results "
                    "frames safety/efficacy against 'placebo'. Reactogenic adjuvants or vehicles "
                    "can mask true adverse-event rates compared to inert saline."
                ),
                "source": f"{source_prefix}: '{snippet}'",
            }
        )
        flags.append(
            {
                "kind": "assumption-unverified",
                "claim": (
                    f"Comparator framed as 'placebo' is actually non-inert ('{snippet}'), "
                    "undermining baseline safety comparison assumptions."
                ),
                "severity": "high",
                "source": f"{source_prefix}: '{snippet}'",
                "detail": {
                    "integrity": "weak",
                    "impact": "high",
                },
            }
        )

    # 3. Surrogate endpoint framed as hard clinical disease prevention
    m_sur = _RE_SURROGATE_ENDPOINT.search(combined)
    m_clin = _RE_CLINICAL_PREVENTION_CLAIM.search(text)
    if m_sur and m_clin:
        assumptions.append(
            {
                "category": "endpoint-surrogate",
                "premise": (
                    f"Assumes surrogate marker ('{m_sur.group(0)}') validates clinical claim "
                    f"('{m_clin.group(0)}')."
                ),
                "citation_status": "implied",
                "verdict": "unverified",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": (
                    "Primary endpoint is an immunogenicity/surrogate marker rather than a powered "
                    "hard clinical endpoint. Surrogate elevation does not establish clinical "
                    "disease prevention without validated clinical-endpoint trial evidence."
                ),
                "source": f"{source_prefix}: '{m_sur.group(0)}' vs '{m_clin.group(0)}'",
            }
        )
        flags.append(
            {
                "kind": "assumption-unverified",
                "claim": (
                    f"Clinical prevention claim ('{m_clin.group(0)}') rests on a surrogate primary "
                    f"endpoint ('{m_sur.group(0)}')."
                ),
                "severity": "high",
                "source": f"{source_prefix}: '{m_sur.group(0)}'",
                "detail": {
                    "integrity": "moderate",
                    "impact": "high",
                },
            }
        )

    # 4. Observational design using causal prevention verbs
    m_obs = _RE_OBSERVATIONAL.search(combined)
    m_caus = _RE_CAUSAL_VERB.search(text)
    if m_obs and m_caus and "randomized" not in combined.lower():
        assumptions.append(
            {
                "category": "causal-design",
                "premise": (
                    f"Assumes observational association supports causal claim ('{m_caus.group(0)}') "
                    "without randomization or unmeasured-confounder control."
                ),
                "citation_status": "implied",
                "verdict": "unverified",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": (
                    f"Design is observational ('{m_obs.group(0)}'), which is vulnerable to "
                    "healthy-user bias and residual confounding; causal verbs outrun the design ceiling."
                ),
                "source": f"{source_prefix}: '{m_caus.group(0)}'",
            }
        )
        flags.append(
            {
                "kind": "overstatement",
                "claim": (
                    f"Observational design ('{m_obs.group(0)}') makes causal claim "
                    f"('{m_caus.group(0)}') without randomization."
                ),
                "severity": "high",
                "source": f"{source_prefix}: '{m_caus.group(0)}'",
                "detail": {
                    "integrity": "moderate",
                    "impact": "high",
                },
            }
        )

    return assumptions, flags
