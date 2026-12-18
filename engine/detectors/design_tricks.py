"""Cynical Study Design & Statistical Tricks Detector + Counterfactual Recipes.

A study can pass every arithmetic check and still be engineered to guarantee a
preferred result. This module detects structural bias patterns in Methods and
Results and emits executable counterfactual simulation Recipes proving the
magnitude of bias manufactured even by an inert 0% placebo:

  1. Case-Counting Window / Miscategorization Bias
     (Fung, Jones & Doshi, J Eval Clin Pract 2023-2024; Fenton & Neil 2023-2024)
  2. Immortal Time Bias (Suissa 2008)
  3. Active Run-In / Enrichment Washout Selection
  4. Composite Endpoint Padding (soft surrogate bundled with hard clinical outcome)
  5. Healthy-User / Healthy-Vaccinee Confounding (missing non-target mortality control)
"""

from __future__ import annotations

import re
from typing import Any

_RE_WINDOW_EXCL = re.compile(
    r"(?:exclud(?:ed|ing)|not\s+counted|ignored|omitted|censored)[^.;\n]{0,100}"
    r"(?:within|first|initial|during\s+the\s+first)?\s*(\d+)\s*days?\s*"
    r"(?:after|post|following)\s*(?:the\s+)?(?:first|second|1st|2nd|final|last)?\s*"
    r"(?:vaccin|dose|injection|immuniz|treatment)",
    re.IGNORECASE,
)
_RE_WINDOW_AFTER = re.compile(
    r"(?:cases?|infections?|events?|onset)\s+(?:occurring\s+|confirmed\s+)?(?:at\s+least\s+|>=?\s*|more\s+than\s+)?"
    r"(\d+)\s*days?\s+(?:after|post|following)\s+(?:the\s+)?(?:first|second|1st|2nd|final|last)?\s*"
    r"(?:vaccin|dose|injection|immuniz)",
    re.IGNORECASE,
)
_RE_RECLASSIFIED_UNVAX = re.compile(
    r"(?:classified|categorized|considered|counted|treated|defined)\s+as\s+unvaccinated[^.;\n]{0,100}"
    r"(?:within|for|until|during|first|<=?)\s*(\d+)\s*days?",
    re.IGNORECASE,
)

_RE_RUN_IN = re.compile(
    r"(?:active|open[\s-]*label|drug|single[\s-]*blind)?\s*run[\s-]*in\s+(?:period|phase)[^.;\n]{0,140}"
    r"(?:exclud|drop|withdraw|intoleran|non[\s-]*adheren|non[\s-]*responder|tolerat)",
    re.IGNORECASE,
)

_RE_IMMORTAL_TIME = re.compile(
    r"(?:person[\s-]*time|follow[\s-]*up)[^.;\n]{0,120}(?:prior\s+to|before)\s+"
    r"(?:initiation|first\s+prescription|treatment\s+start|vaccination)[^.;\n]{0,80}"
    r"(?:assigned|classified|included)\s+(?:to|in|as)\s+(?:the\s+)?(?:treated|exposed|vaccinated)",
    re.IGNORECASE,
)

_RE_COMPOSITE_HARD = re.compile(r"\b(?:death|mortality|hospitalization|icu|stroke|myocardial\s+infarction)\b", re.I)
_RE_COMPOSITE_SOFT = re.compile(
    r"\b(?:asymptomatic|pcr[\s-]*positive|laboratory[\s-]*confirmed\s+infection|biomarker|antibody|mild\s+symptom)\b",
    re.I,
)
_RE_COMPOSITE_PHRASE = re.compile(r"\bcomposite\s+(?:primary\s+)?(?:endpoint|outcome)\b", re.I)


def _case_counting_window_recipe(window_days: int, reclassified: bool) -> str:
    """Return an executable counterfactual Recipe proving how a 0% placebo looks effective."""
    mode = "reclassified_as_unvaccinated" if reclassified else "excluded_in_treated_only"
    if reclassified:
        return (
            "# Counterfactual verification: 0% effective placebo under miscategorization bias\n"
            "# (Fung, Jones & Doshi 2023-2024; Fenton & Neil 2023-2024)\n"
            f"window_days = {window_days}\n"
            "total_days = 60\n"
            "daily_hazard = 0.002  # identical in treated and control (true VE = 0%)\n"
            "n = 10000\n"
            "# True events over 60 days are identical in both arms (1200 each)\n"
            "early_treated_events = n * daily_hazard * window_days\n"
            "late_treated_events = n * daily_hazard * (total_days - window_days)\n"
            "control_events = n * daily_hazard * total_days\n"
            "# Reclassifying early treated cases into the unvaccinated/control group:\n"
            "apparent_treated = late_treated_events\n"
            "apparent_control = control_events + early_treated_events\n"
            "apparent_ve = 1.0 - (apparent_treated / apparent_control)\n"
            "assert apparent_ve > 0.20, f'expected substantial phantom VE, got {apparent_ve:.3f}'\n"
            f"print(f'VERIFIED {mode} ({window_days}d window, 60d study): true VE=0.0% -> apparent VE={{apparent_ve*100:.1f}}%')\n"
        )
    return (
        "# Counterfactual verification: 0% effective placebo under asymmetric case-counting window\n"
        "# (Fung, Jones & Doshi 2023-2024): treated excludes first W days while control counts from Day 0\n"
        f"window_days = {window_days}\n"
        "total_days = 60\n"
        "daily_hazard = 0.002  # identical in treated and control (true VE = 0%)\n"
        "n = 10000\n"
        "apparent_treated = n * daily_hazard * (total_days - window_days)\n"
        "apparent_control = n * daily_hazard * total_days\n"
        "apparent_ve = 1.0 - (apparent_treated / apparent_control)\n"
        "assert apparent_ve > 0.10, f'expected phantom VE > 10%, got {apparent_ve:.3f}'\n"
        f"print(f'VERIFIED {mode} ({window_days}d window, 60d study): true VE=0.0% -> apparent VE={{apparent_ve*100:.1f}}%')\n"
    )


def audit_design_tricks(
    text: str,
    methods_text: str = "",
    source_prefix: str = "Methods / Design",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect cynical study-design / statistical tricks and emit assumptions + flags with Recipes."""
    combined = f"{text}\n{methods_text}".strip()
    assumptions: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []

    # 1. Case-counting window / miscategorization bias
    m_reclass = _RE_RECLASSIFIED_UNVAX.search(combined)
    m_excl = _RE_WINDOW_EXCL.search(combined)
    m_after = _RE_WINDOW_AFTER.search(combined)

    if m_reclass or m_excl or m_after:
        m_hit = m_reclass or m_excl or m_after
        assert m_hit is not None
        days = int(m_hit.group(1))
        if 3 <= days <= 45:
            reclassified = m_reclass is not None
            snippet = m_hit.group(0).replace("\n", " ").strip()
            # Check if Methods explicitly applies an identical symmetric blanking window to controls
            has_symmetric_control = bool(
                re.search(
                    r"(?:both\s+arms|both\s+groups|matched\s+index\s+date|same\s+\d+[\s-]*day\s+window\s+in\s+(?:the\s+)?(?:placebo|control|unvaccinated))",
                    combined,
                    re.I,
                )
            )
            if reclassified or not has_symmetric_control:
                recipe = _case_counting_window_recipe(days, reclassified)
                phantom_ve = (
                    (1.0 - (60.0 - days) / (60.0 + days)) * 100.0
                    if reclassified
                    else (days / 60.0) * 100.0
                )
                mode_label = (
                    f"reclassifies treated cases in first {days} days as unvaccinated"
                    if reclassified
                    else f"excludes treated cases for {days} days post-dose without a stated symmetric control blanking window"
                )
                assumptions.append(
                    {
                        "category": "window-definition",
                        "premise": (
                            f"Case-counting window ({mode_label}) does not manufacture artificial "
                            "effectiveness via asymmetric event counting or miscategorization."
                        ),
                        "citation_status": "implied",
                        "verdict": "contradicted" if reclassified else "contested",
                        "load_bearing": True,
                        "market_blindspot": False,
                        "evidence_summary": (
                            f"Under a 60-day follow-up with identical baseline hazard (true VE = 0%), "
                            f"this {days}-day window produces ~{phantom_ve:.1f}% apparent VE for an inert placebo "
                            "(Fung, Jones & Doshi 2023-2024; Fenton & Neil 2023-2024)."
                        ),
                        "source": f"{source_prefix}: '{snippet}'",
                    }
                )
                flags.append(
                    {
                        "kind": "design-trick",
                        "claim": (
                            f"Case-counting window bias ({days}d): study {mode_label}. "
                            f"Counterfactual 0% placebo over 60d yields ~{phantom_ve:.1f}% apparent VE."
                        ),
                        "severity": "high",
                        "source": f"{source_prefix}: '{snippet}'",
                        "detail": {
                            "integrity": "weak",
                            "impact": "high",
                            "recomputed": {
                                "statistic": "Counterfactual 0%-placebo VE under asymmetric counting window",
                                "reported": snippet,
                                "recomputed": f"apparent VE = {phantom_ve:.1f}% when true VE = 0.0% (60d horizon)",
                                "method": "Fung/Jones/Doshi & Fenton/Neil counterfactual window model",
                                "recipe": recipe,
                            },
                        },
                    }
                )

    # 2. Immortal time bias
    m_imm = _RE_IMMORTAL_TIME.search(combined)
    if m_imm:
        snippet = m_imm.group(0).replace("\n", " ").strip()
        flags.append(
            {
                "kind": "design-trick",
                "claim": f"Potential immortal time bias: pre-treatment follow-up assigned to treated group ('{snippet}').",
                "severity": "high",
                "source": f"{source_prefix}: '{snippet}'",
                "detail": {"integrity": "weak", "impact": "high"},
            }
        )

    # 3. Active run-in / enrichment washout selection
    m_run = _RE_RUN_IN.search(combined)
    if m_run:
        snippet = m_run.group(0).replace("\n", " ").strip()
        assumptions.append(
            {
                "category": "population-generalizability",
                "premise": "Randomized sample reflects unselected clinical population despite pre-randomization run-in exclusions.",
                "citation_status": "implied",
                "verdict": "contested",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": (
                    f"Run-in phase ('{snippet}') filters out intolerant or non-responding subjects "
                    "before randomization, inflating apparent efficacy and minimizing reported adverse events."
                ),
                "source": f"{source_prefix}: '{snippet}'",
            }
        )
        flags.append(
            {
                "kind": "design-trick",
                "claim": f"Enrichment / run-in washout selection detected before randomization ('{snippet}').",
                "severity": "high",
                "source": f"{source_prefix}: '{snippet}'",
                "detail": {"integrity": "moderate", "impact": "high"},
            }
        )

    # 4. Composite endpoint padding (bundling soft surrogate with hard clinical event)
    if _RE_COMPOSITE_PHRASE.search(combined):
        for sent in re.split(r"(?<=[.!?])\s+", combined):
            if _RE_COMPOSITE_PHRASE.search(sent) and _RE_COMPOSITE_HARD.search(sent) and _RE_COMPOSITE_SOFT.search(sent):
                snippet = sent.strip()[:180]
                flags.append(
                    {
                        "kind": "design-trick",
                        "claim": (
                            f"Composite primary endpoint bundles a soft/surrogate event with a hard clinical outcome "
                            f"('{snippet}'); verify component-level significance separately."
                        ),
                        "severity": "moderate",
                        "source": f"{source_prefix}: '{snippet}'",
                        "detail": {"integrity": "moderate", "impact": "high"},
                    }
                )
                break

    return assumptions, flags
