"""Nose-Following & Recursive Dependency-Chain Engine.

Papers do not live in isolation: a product's safety or efficacy claim often
rests on an upstream comparator product (e.g., Vaccine A tested against
Vaccine B as its control arm) or on load-bearing background citations.

This module:
  1. Classifies comparator arms (inert-saline-placebo vs adjuvant-vehicle-placebo
     vs active-vaccine-comparator vs uncontrolled).
  2. Extracts safety follow-up windows (solicited AEs, unsolicited AEs, SAEs).
  3. Emits structured recursive leads into `leads_frontier` and records edges in
     `comparator_chains` so an autonomous loop can trace safety/premise chains
     all the way to their terminal grounding (or lack thereof).
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Any

from engine.store import init_db

# Known active vaccine comparators (especially UK / EU / US routine schedules)
KNOWN_VACCINE_COMPARATORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Infanrix hexa", re.compile(r"\binfanrix[\s-]*hexa\b", re.IGNORECASE)),
    ("Infanrix-IPV+Hib", re.compile(r"\binfanrix[\s-]*ipv", re.IGNORECASE)),
    ("Pentacel", re.compile(r"\bpentacel\b", re.IGNORECASE)),
    ("Pediacel", re.compile(r"\bpediacel\b", re.IGNORECASE)),
    ("Hexyon / Hexacima", re.compile(r"\b(?:hexyon|hexacima|hexaxim)\b", re.IGNORECASE)),
    ("Prevenar 7 (PCV7)", re.compile(r"\b(?:prevenar\s*7|prevnar\s*7|7vPnC|PCV7|PCV-7|7-valent\s+pneumococcal)\b", re.IGNORECASE)),
    ("Prevenar 13 (PCV13)", re.compile(r"\b(?:prevenar\s*13|prevnar\s*13|13vPnC|PCV13|PCV-13|13-valent\s+pneumococcal)\b", re.IGNORECASE)),
    ("Synflorix (PCV10)", re.compile(r"\b(?:synflorix|PCV10|PHiD-CV)\b", re.IGNORECASE)),
    ("MenC conjugate (MnCC/Menjugate/NeisVac-C)", re.compile(r"\b(?:menjugate|neisvac-?c|meningitec|mncc|men[\s-]?c\s+conjugate)\b", re.IGNORECASE)),
    ("M-M-R II", re.compile(r"\bM-?M-?R\s*(?:II|2|VaxPro)\b", re.IGNORECASE)),
    ("Priorix", re.compile(r"\bpriorix\b", re.IGNORECASE)),
    ("Engerix-B / Recombivax HB", re.compile(r"\b(?:engerix-?b|recombivax)\b", re.IGNORECASE)),
    ("Havrix (HepA)", re.compile(r"\bhavrix\b", re.IGNORECASE)),
    ("Gardasil (4vHPV)", re.compile(r"\bgardasil\b(?!\s*9)", re.IGNORECASE)),
    ("Cervarix (2vHPV)", re.compile(r"\bcervarix\b", re.IGNORECASE)),
    ("Bexsero (4CMenB)", re.compile(r"\b(?:bexsero|4cmenb)\b", re.IGNORECASE)),
    ("Rotateq", re.compile(r"\brotateq\b", re.IGNORECASE)),
    ("Rotarix", re.compile(r"\brotarix\b", re.IGNORECASE)),
)

_GENERIC_ARM_LABELS = {
    "control", "comparator", "active comparator", "routine", "routine vaccines",
    "reference", "standard", "standard of care", "arm 1", "arm 2", "group 1", "group 2",
}


def _is_generic_label(name: str) -> bool:
    s = re.sub(r"\s+", " ", name.strip().lower())
    return (not s) or s.isdigit() or len(s) <= 2 or s in _GENERIC_ARM_LABELS

_RE_INERT_SALINE = re.compile(
    r"\b(?:0\.9%\s*(?:sodium\s+chloride|NaCl)|physiological\s+saline|isotonic\s+saline|"
    r"sterile\s+saline\s+placebo|saline\s+placebo|normal\s+saline\s+(?:control|placebo))\b",
    re.IGNORECASE,
)
_RE_ADJUVANT_VEHICLE = re.compile(
    r"\b(?:alumin(?:um|ium)\s+(?:hydroxide|phosphate|adjuvant|salts?)|adjuvant\s+(?:control|placebo)|"
    r"vehicle\s+(?:control|placebo)|buffer\s+placebo|diluent\s+placebo|excipient|lipid\s+vehicle|"
    r"formulation\s+without\s+(?:the\s+)?antigen|lyophilized\s+placebo)\b",
    re.IGNORECASE,
)
_RE_GENERIC_PLACEBO = re.compile(r"\bplacebo\b", re.IGNORECASE)

_RE_FOLLOWUP_DAYS = re.compile(
    r"(?:follow[\s-]*up|followed|monitored|recorded|collected|safety|adverse\s+events?|SAEs?)"
    r"[^.;\n]{0,80}?(\d+(?:\.\d+)?)\s*(days?|weeks?|months?|years?)",
    re.IGNORECASE,
)


def classify_comparator(
    product: str,
    arms: list[dict[str, Any]] | None = None,
    text: str = "",
) -> dict[str, Any]:
    """Classify the trial's control/comparator arm and identify upstream product dependencies.

    Subtracts concomitant/co-administered interventions that appear in BOTH the
    experimental and control arms so we isolate the true comparator product.
    """
    exp_interventions: set[str] = set()
    ctrl_interventions: list[str] = []
    arm_blobs: list[str] = []
    control_blobs: list[str] = []
    has_active_comparator_type = False

    for a in arms or []:
        label = str(a.get("label", ""))
        atype = str(a.get("type", "")).upper()
        desc = str(a.get("description", ""))
        iv_names = [str(x) for x in (a.get("interventionNames") or [])]
        blob = f"{label} ({atype}): {desc} | Interventions: {', '.join(iv_names)}".strip()
        arm_blobs.append(blob)
        if atype == "EXPERIMENTAL":
            for iv in iv_names:
                exp_interventions.add(iv.strip().lower())
        if atype == "ACTIVE_COMPARATOR":
            has_active_comparator_type = True
        if atype in {"ACTIVE_COMPARATOR", "PLACEBO_COMPARATOR", "NO_INTERVENTION", "SHAM_COMPARATOR"} or any(
            k in label.lower() for k in ("control", "comparator", "placebo", "reference")
        ):
            control_blobs.append(blob)
            for iv in iv_names:
                ctrl_interventions.append(iv.strip())

    # Interventions unique to the control arm(s) (not co-administered in the experimental arm)
    unique_ctrl_ivs = [
        re.sub(r"^(?:Biological|Drug|Other|Procedure):\s*", "", iv, flags=re.IGNORECASE).strip()
        for iv in ctrl_interventions
        if iv.strip().lower() not in exp_interventions
    ]
    # Deduplicate preserving order
    unique_ctrl_ivs = list(dict.fromkeys(iv for iv in unique_ctrl_ivs if iv))

    # Prioritize unique control interventions when matching known vaccines!
    primary_search = "\n".join(unique_ctrl_ivs) if unique_ctrl_ivs else (
        "\n".join(control_blobs) if control_blobs else f"{' '.join(arm_blobs)}\n{text}"
    )
    fallback_search = "\n".join(control_blobs) if control_blobs else text
    product_l = product.lower()

    # 1. Check for known active vaccine comparator (first in unique control interventions, then control blobs)
    found_vaccines: list[str] = []
    for space in (primary_search, fallback_search):
        for v_name, pat in KNOWN_VACCINE_COMPARATORS:
            if pat.search(space) and not pat.search(product_l):
                if v_name not in found_vaccines:
                    found_vaccines.append(v_name)
        if found_vaccines:
            break

    if found_vaccines:
        comp_name = found_vaccines[0]
        return {
            "comparator_type": "active-vaccine-comparator",
            "comparator_name": comp_name,
            "all_comparators": found_vaccines,
            "chain_status": "needs-upstream-trace",
            "rationale": (
                f"Control arm uses active vaccine comparator ({comp_name}) rather than an inert "
                f"saline placebo; safety conclusions for {product} depend on {comp_name}'s own "
                "upstream safety grounding."
            ),
        }

    # Check if structured CT.gov arm explicitly says ACTIVE_COMPARATOR
    if has_active_comparator_type:
        # Prefer unique control intervention name over opaque arm label like "4" or "Routine"
        usable_ivs = [iv for iv in unique_ctrl_ivs if not _is_generic_label(iv)]
        if usable_ivs:
            comp_label = usable_ivs[0][:80]
            return {
                "comparator_type": "active-vaccine-comparator",
                "comparator_name": comp_label,
                "all_comparators": usable_ivs,
                "chain_status": "needs-upstream-trace",
                "rationale": (
                    f"ClinicalTrials.gov declares ACTIVE_COMPARATOR with intervention '{comp_label}'; "
                    "safety relies on upstream safety evidence for that comparator."
                ),
            }
        return {
            "comparator_type": "active-vaccine-comparator",
            "comparator_name": "Routine co-administered vaccines (no inert placebo)",
            "all_comparators": [],
            "chain_status": "ungrounded-routine-co-admin",
            "rationale": (
                "Control arm consists only of routine co-administered childhood vaccines "
                "(no inert saline placebo arm)."
            ),
        }

    search_space = fallback_search or primary_search

    # 2. Check for explicit inert physiological saline placebo
    if _RE_INERT_SALINE.search(search_space) and not _RE_ADJUVANT_VEHICLE.search(search_space):
        return {
            "comparator_type": "inert-saline-placebo",
            "comparator_name": "Inert saline placebo (0.9% NaCl)",
            "all_comparators": ["Inert saline placebo"],
            "chain_status": "grounded-inert-placebo",
            "rationale": "Explicitly uses physiological/sterile saline placebo as comparator.",
        }

    # 3. Check for adjuvant/vehicle/excipient placebo
    m_adj = _RE_ADJUVANT_VEHICLE.search(search_space)
    if m_adj:
        return {
            "comparator_type": "adjuvant-vehicle-placebo",
            "comparator_name": m_adj.group(0).strip(),
            "all_comparators": [m_adj.group(0).strip()],
            "chain_status": "ungrounded-adjuvant-control",
            "rationale": (
                f"Control arm uses '{m_adj.group(0).strip()}' rather than inert saline; "
                "reactogenic vehicles/adjuvants can mask adverse-event differences."
            ),
        }

    # 4. Generic "placebo" without composition specified
    if _RE_GENERIC_PLACEBO.search(search_space):
        return {
            "comparator_type": "unspecified-placebo",
            "comparator_name": "Placebo (composition not specified in summary)",
            "all_comparators": ["Unspecified placebo"],
            "chain_status": "needs-composition-check",
            "rationale": (
                "Control is called 'placebo' without stating whether it is inert saline or "
                "contains adjuvant/stabilizer/excipient; requires SAP/protocol/EPAR composition check."
            ),
        }

    # 5. Uncontrolled / single-arm
    return {
        "comparator_type": "uncontrolled",
        "comparator_name": "None (single-arm / routine co-administration only)",
        "all_comparators": [],
        "chain_status": "ungrounded-uncontrolled",
        "rationale": "No inert placebo or standalone comparator arm identified.",
    }


_RE_DURATION = re.compile(r"\b(\d+(?:\.\d+)?)\s*(days?|weeks?|months?|years?)\b", re.IGNORECASE)


def _to_days(num: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith("week"):
        return num * 7.0
    if u.startswith("month"):
        return num * 30.4
    if u.startswith("year"):
        return num * 365.0
    return num


def extract_followup_windows(text: str, ae_timeframe: str = "") -> dict[str, Any]:
    """Extract split safety follow-up horizons: solicited AEs, unsolicited AEs, and SAEs."""
    combined = f"{ae_timeframe}\n{text}" if ae_timeframe else text
    solicited_days = 0.0
    unsolicited_days = 0.0
    sae_days = 0.0
    max_days = 0.0
    mentions: list[dict[str, Any]] = []

    for line in re.split(r"[\n.;]+", combined):
        line_s = line.strip()
        if not line_s:
            continue
        low = line_s.lower()
        is_safety = any(
            k in low
            for k in (
                "follow-up", "follow up", "followed", "monitored", "safety",
                "adverse", "sae", "solicited", "unsolicited", "reactogenicity", "timeframe",
            )
        )
        if not is_safety:
            continue
        for m in _RE_DURATION.finditer(line_s):
            days = _to_days(float(m.group(1)), m.group(2))
            if days <= 0 or days > 10000:  # filter age ranges / nonsense
                continue
            max_days = max(max_days, days)
            if "unsolicited" in low:
                unsolicited_days = max(unsolicited_days, days)
            elif "solicited" in low or "reactogenicity" in low or "diary" in low:
                solicited_days = max(solicited_days, days)
            if any(k in low for k in ("serious", "sae", "saes", "entire study", "death", "long-term")):
                sae_days = max(sae_days, days)
            mentions.append({"raw": m.group(0), "days": round(days, 1), "context": line_s[:120]})

    parts: list[str] = []
    if solicited_days > 0:
        parts.append(f"solicited={int(round(solicited_days))}d")
    if unsolicited_days > 0:
        parts.append(f"unsolicited={int(round(unsolicited_days))}d")
    if sae_days > 0:
        parts.append(f"SAE={int(round(sae_days))}d")

    effective_sae = sae_days or max_days
    if parts:
        summary = " | ".join(parts)
    elif max_days == 0:
        summary = "unspecified"
    elif max_days < 35:
        summary = f"very-short (max {int(max_days)}d)"
    elif max_days < 185:
        summary = f"short (max ~{int(max_days)}d)"
    else:
        summary = f"extended (max ~{int(max_days)}d)"

    return {
        "solicited_days": round(solicited_days, 1),
        "unsolicited_days": round(unsolicited_days, 1),
        "sae_days": round(sae_days, 1),
        "max_days": round(max_days, 1),
        "effective_sae_days": round(effective_sae, 1),
        "classification": summary,
        "mentions": mentions[:10],
    }


def detect_comparator_cycle(product: str, comparator_name: str, visited_products: set[str]) -> bool:
    """Return True if chasing `comparator_name` loops back into an already-audited product."""
    norm = comparator_name.split("(")[0].strip().lower()
    for vp in visited_products:
        vp_norm = vp.split("(")[0].strip().lower()
        if norm and vp_norm and (norm == vp_norm or norm in vp_norm or vp_norm in norm):
            return True
    return False


def analyze_nose_dependencies(
    *,
    target: str,
    product: str,
    arms: list[dict[str, Any]] | None = None,
    text: str = "",
    ae_timeframe: str = "",
    depth: int = 0,
) -> dict[str, Any]:
    """Produce comparator-chain record, Assumption Layer entries, flags, and next leads."""
    comp = classify_comparator(product, arms=arms, text=text)
    fu = extract_followup_windows(text, ae_timeframe=ae_timeframe)

    flags: list[dict[str, Any]] = []
    assumptions: list[dict[str, Any]] = []
    leads: list[dict[str, Any]] = []

    ctype = comp["comparator_type"]
    cname = comp["comparator_name"]

    if ctype == "active-vaccine-comparator":
        assumptions.append(
            {
                "category": "comparator-validity",
                "premise": (
                    f"Safety of {product} is benchmarked against active comparator {cname}, "
                    f"implicitly assuming {cname}'s own baseline safety is established against inert placebo."
                ),
                "citation_status": "implied",
                "verdict": "unverified",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": comp["rationale"],
                "source": f"{target} :: Comparator arm ({cname})",
            }
        )
        flags.append(
            {
                "kind": "assumption-unverified",
                "claim": (
                    f"{product} ({target}) uses active vaccine comparator '{cname}' rather than "
                    f"inert saline placebo; safety depends on upstream evidence for '{cname}'."
                ),
                "severity": "high",
                "source": f"{target} :: Comparator arm ({cname})",
                "detail": {"integrity": "moderate", "impact": "high"},
            }
        )
        if comp["chain_status"] == "needs-upstream-trace":
            leads.append(
                {
                    "target": f"COMPARATOR:{cname}",
                    "lead_type": "comparator_chain",
                    "description": f"Upstream pivotal safety trial for active comparator {cname}",
                    "why": (
                        f"{product} ({target}) used {cname} as its control arm; must verify whether "
                        f"{cname} itself was tested against an inert saline placebo with adequate follow-up."
                    ),
                    "strength": 5,
                    "depth": depth + 1,
                    "status": "open",
                }
            )
    elif ctype in {"adjuvant-vehicle-placebo", "unspecified-placebo", "uncontrolled"}:
        assumptions.append(
            {
                "category": "comparator-validity",
                "premise": f"Comparator arm ({cname}) is treated as an adequate safety baseline for {product}.",
                "citation_status": "implied",
                "verdict": "contested" if ctype == "unspecified-placebo" else "unverified",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": comp["rationale"],
                "source": f"{target} :: Comparator arm ({cname})",
            }
        )
        if ctype in {"adjuvant-vehicle-placebo", "uncontrolled"}:
            flags.append(
                {
                    "kind": "assumption-unverified",
                    "claim": f"{product} ({target}) lacks an inert saline placebo ({ctype}: {cname}).",
                    "severity": "high",
                    "source": f"{target} :: Comparator arm",
                    "detail": {"integrity": "moderate", "impact": "high"},
                }
            )
        else:
            leads.append(
                {
                    "target": f"PROTOCOL_COMPOSITION:{target}",
                    "lead_type": "protocol_composition",
                    "description": f"Verify exact placebo composition in SAP/EPAR for {product} ({target})",
                    "why": "Summary says 'placebo' without specifying inert saline vs excipient/adjuvant.",
                    "strength": 4,
                    "depth": depth + 1,
                    "status": "open",
                }
            )

    if fu["max_days"] > 0 and fu["max_days"] < 185:
        assumptions.append(
            {
                "category": "endpoint-surrogate",
                "premise": (
                    f"Safety follow-up window ({fu['classification']}) is sufficient to detect "
                    f"delayed or chronic adverse events for {product}."
                ),
                "citation_status": "implied",
                "verdict": "unverified",
                "load_bearing": True,
                "market_blindspot": False,
                "evidence_summary": (
                    f"Maximum extracted safety follow-up is {fu['max_days']} days "
                    f"({fu['classification']}); cannot rule out longer-latency events."
                ),
                "source": f"{target} :: Safety follow-up",
            }
        )

    return {
        "comparator": comp,
        "followup": fu,
        "assumptions": assumptions,
        "flags": flags,
        "leads": leads,
    }


class InvestigationGraph:
    """Persistent Nose-Following investigation state backed by SQLite."""

    def __init__(self, db_path: Path, investigation_id: str, title: str, thesis: str) -> None:
        self.db_path = db_path
        self.investigation_id = investigation_id
        conn = init_db(db_path)
        now = time.time()
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO investigations (investigation_id, title, thesis, created_at, updated_at, status)
                VALUES (?, ?, ?, ?, ?, 'active')
                """,
                (investigation_id, title, thesis, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def add_lead(
        self,
        parent_target: str,
        target: str,
        lead_type: str,
        hypothesis: str,
        strength: int = 3,
        depth: int = 1,
    ) -> str:
        lead_id = hashlib.sha256(
            f"{self.investigation_id}:{lead_type}:{target}".encode("utf-8")
        ).hexdigest()[:14]
        conn = init_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO leads_frontier (
                    lead_id, investigation_id, parent_target, target, lead_type,
                    hypothesis, strength, depth, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (
                    lead_id,
                    self.investigation_id,
                    parent_target,
                    target,
                    lead_type,
                    hypothesis,
                    strength,
                    depth,
                    time.time(),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return lead_id

    def next_open_lead(self, max_depth: int = 3) -> dict[str, Any] | None:
        conn = init_db(self.db_path)
        try:
            row = conn.execute(
                """
                SELECT lead_id, parent_target, target, lead_type, hypothesis, strength, depth
                FROM leads_frontier
                WHERE investigation_id = ? AND status = 'open' AND depth <= ?
                ORDER BY strength DESC, depth ASC, created_at ASC
                LIMIT 1
                """,
                (self.investigation_id, max_depth),
            ).fetchone()
            if not row:
                return None
            return {
                "lead_id": row[0],
                "parent_target": row[1],
                "target": row[2],
                "lead_type": row[3],
                "hypothesis": row[4],
                "strength": row[5],
                "depth": row[6],
            }
        finally:
            conn.close()

    def resolve_lead(self, lead_id: str, status: str, summary: str) -> None:
        conn = init_db(self.db_path)
        try:
            conn.execute(
                """
                UPDATE leads_frontier SET status = ?, resolution_summary = ?
                WHERE lead_id = ?
                """,
                (status, summary, lead_id),
            )
            conn.execute(
                "UPDATE investigations SET updated_at = ? WHERE investigation_id = ?",
                (time.time(), self.investigation_id),
            )
            conn.commit()
        finally:
            conn.close()

    def record_chain_edge(
        self,
        *,
        target: str,
        product: str,
        comparator_name: str,
        comparator_type: str,
        follow_up_window: str,
        chain_status: str,
        upstream_target: str | None,
        source: str,
    ) -> None:
        conn = init_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO comparator_chains (
                    investigation_id, target, product, comparator_name, comparator_type,
                    follow_up_window, chain_status, upstream_target, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.investigation_id,
                    target,
                    product,
                    comparator_name,
                    comparator_type,
                    follow_up_window,
                    chain_status,
                    upstream_target or "",
                    source,
                    time.time(),
                ),
            )
            conn.commit()
        finally:
            conn.close()
