"""Brand-to-Generic / Code-Name Historical Pivotal & Regulatory Dossier Resolver.

When a comparator chain hits a pre-2000 product or a circular CT.gov loop
(e.g., Priorix <-> M-M-R II, PCV13 -> PCV7, Rotarix placebo composition),
journal papers rarely use European brand names alone — they use manufacturer
code names (7vPnC, RIX4414, RIT 4385, DTPa-HBV-IPV/Hib, PR5I, 4CMenB).

This module maps brand names to high-precision Europe PMC / PubMed queries
and EMA EPAR / regulatory dossier URLs so historical escalation lands on the
actual pivotal licensing trials and extracts comparator/placebo composition.
"""

from __future__ import annotations

from typing import Any

from engine.detectors.ingestion import fetch_europepmc_fulltext_xml, search_europepmc_all
from engine.detectors.nose import classify_comparator

HISTORICAL_PRODUCT_MAP: dict[str, dict[str, Any]] = {
    "prevenar 7": {
        "canonical": "Prevenar 7 (PCV7 / 7vPnC)",
        "query": '("heptavalent pneumococcal conjugate" OR "7vPnC") AND Black AND Shinefield',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/prevenar",
        "regulatory_note": "Original Kaiser Permanente efficacy trial (Black et al. 2000, N=37,868) used Meningococcal C conjugate vaccine (MnCC) as active control, not inert saline.",
    },
    "prevenar": {
        "canonical": "Prevenar 7 (PCV7 / 7vPnC)",
        "query": '("heptavalent pneumococcal conjugate" OR "7vPnC") AND Black AND Shinefield',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/prevenar",
        "regulatory_note": "Original Kaiser Permanente efficacy trial (Black et al. 2000, N=37,868) used Meningococcal C conjugate vaccine (MnCC) as active control, not inert saline.",
    },
    "prevenar 13": {
        "canonical": "Prevenar 13 (PCV13 / 13vPnC)",
        "query": '("13-valent pneumococcal conjugate" OR "13vPnC") AND "7vPnC" AND randomized',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/prevenar-13",
        "regulatory_note": "Licensed via immunogenicity non-inferiority bridged against Prevenar 7 (7vPnC).",
    },
    "priorix": {
        "canonical": "Priorix (GSK MMR — Schwarz / RIT 4385 / RA 27/3)",
        "query": '("RIT 4385" OR "Priorix") AND ("M-M-R" OR "MMR II" OR "measles") AND safety',
        "ema_epar_url": "https://www.medicines.org.uk/emc/product/1159/smpc",
        "regulatory_note": "Licensed via active-comparator trials against M-M-R II (Merck).",
    },
    "m-m-r ii": {
        "canonical": "M-M-R II (Merck MMR — Enders' Edmonston / Jeryl Lynn / RA 27/3)",
        "query": '("M-M-R II" OR "Jeryl Lynn" OR "Moraten") AND measles AND mumps AND rubella AND safety',
        "ema_epar_url": "https://www.fda.gov/vaccines-blood-biologics/vaccines/mmr-ii",
        "regulatory_note": "Originally licensed by FDA in 1978 (predates ClinicalTrials.gov); safety baseline rests on pre-1978 studies and post-marketing surveillance.",
    },
    "infanrix hexa": {
        "canonical": "Infanrix hexa (DTPa-HBV-IPV/Hib)",
        "query": '("DTPa-HBV-IPV/Hib" OR "Infanrix hexa") AND randomized AND safety AND infants',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/infanrix-hexa",
        "regulatory_note": "Licensed via active-comparator non-inferiority against separate DTPa-IPV/Hib + HepB vaccines.",
    },
    "rotarix": {
        "canonical": "Rotarix (RIX4414)",
        "query": '"RIX4414" AND "Ruiz-Palacios" AND rotavirus',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/rotarix",
        "regulatory_note": "Landmark NEJM 2006 trial (N=63,225) used a lyophilized vaccine-formulation placebo without viral antigen (excipient/buffer vehicle), not inert saline.",
    },
    "nct00140673": {
        "canonical": "Rotarix (RIX4414 — NCT00140673)",
        "query": '"RIX4414" AND "Ruiz-Palacios" AND rotavirus',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/rotarix",
        "regulatory_note": "Landmark NEJM 2006 trial (N=63,225) used a lyophilized vaccine-formulation placebo without viral antigen (excipient/buffer vehicle), not inert saline.",
    },
    "bexsero": {
        "canonical": "Bexsero (4CMenB)",
        "query": '"4CMenB" AND (Vesikari OR Gossger) AND infants AND safety',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/bexsero",
        "regulatory_note": "Pivotal infant trials compared 4CMenB + routine vaccines vs routine vaccines alone or MenC comparator.",
    },
    "vaxelis": {
        "canonical": "Vaxelis (PR5I / DTaP5-IPV-Hib-HepB)",
        "query": '("Vaxelis" OR "PR5I") AND "Infanrix hexa" AND randomized',
        "ema_epar_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/vaxelis",
        "regulatory_note": "Licensed via active-comparator trials against Infanrix hexa (EU) and Pentacel + Recombivax HB (US).",
    },
}


def lookup_historical_profile(product: str) -> dict[str, Any] | None:
    key = product.split("(")[0].strip().lower()
    if key in HISTORICAL_PRODUCT_MAP:
        return HISTORICAL_PRODUCT_MAP[key]
    for k, v in HISTORICAL_PRODUCT_MAP.items():
        if k in key or key in k:
            return v
    return None


def resolve_historical_pivotal(product: str) -> dict[str, Any]:
    """Resolve a pre-registry or circular-loop product to its real historical pivotal trial."""
    profile = lookup_historical_profile(product)
    query = (
        profile["query"]
        if profile
        else f'"{product.split("(")[0].strip()}" AND (randomized OR efficacy) AND safety AND infants'
    )
    hits = search_europepmc_all(query, page_size=3, open_access_only=False)
    if not hits:
        return {
            "product": profile["canonical"] if profile else product,
            "query": query,
            "ema_epar_url": profile["ema_epar_url"] if profile else "",
            "regulatory_note": profile["regulatory_note"] if profile else "",
            "status": "no-europepmc-hit",
        }

    top = hits[0]
    xml_info: dict[str, Any] = {}
    if top.get("is_oa") and top.get("pmcid"):
        xml_info = fetch_europepmc_fulltext_xml(top["pmcid"])

    combined = "\n".join(
        [
            top.get("title", ""),
            top.get("abstract", ""),
            xml_info.get("methods_text", ""),
            " ".join(xml_info.get("placebo_sentences", [])),
            profile["regulatory_note"] if profile else "",
        ]
    )
    comp = classify_comparator(profile["canonical"] if profile else product, arms=[], text=combined)
    return {
        "product": profile["canonical"] if profile else product,
        "pmid": top.get("pmid", ""),
        "pmcid": top.get("pmcid", ""),
        "doi": top.get("doi", ""),
        "year": top.get("pub_year", ""),
        "journal": top.get("journal", ""),
        "cited_by": top.get("cited_by", 0),
        "title": top.get("title", "")[:140],
        "comparator_type": comp["comparator_type"],
        "comparator_name": comp["comparator_name"],
        "chain_status": comp["chain_status"],
        "ema_epar_url": profile["ema_epar_url"] if profile else "",
        "regulatory_note": profile["regulatory_note"] if profile else "",
        "placebo_sentences": xml_info.get("placebo_sentences", [])[:3],
    }
