"""COI-Driven Paper & Pharma-Network Traversal Engine.

Extracts verbatim Competing Interests / Funding disclosures from Europe PMC
JATS full-text XML, classifies pharma companies and payment types (lecture/
speaker fees, personal fees, advisory boards, consultancy, grants, equity/
patents), detects cross-paper COI disclosure omissions, and generates
pharma-network traversal queries to audit peer papers published under similar
industry-payment patterns.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from engine.detectors.ingestion import UA
from engine.store import init_db

PHARMA_COMPANIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Pfizer", re.compile(r"\bpfizer\b", re.I)),
    ("Merck / MSD", re.compile(r"\b(?:merck|msd)\b", re.I)),
    ("GSK", re.compile(r"\b(?:gsk|glaxosmithkline)\b", re.I)),
    ("ViiV Healthcare", re.compile(r"\bviiv\b", re.I)),
    ("Gilead", re.compile(r"\bgilead\b", re.I)),
    ("Janssen / J&J", re.compile(r"\b(?:janssen|johnson\s*&\s*johnson)\b", re.I)),
    ("AstraZeneca", re.compile(r"\bastrazeneca\b", re.I)),
    ("Novartis", re.compile(r"\bnovartis\b", re.I)),
    ("Roche / Genentech", re.compile(r"\b(?:roche|genentech)\b", re.I)),
    ("Sanofi", re.compile(r"\bsanofi\b", re.I)),
    ("Moderna", re.compile(r"\bmoderna\b", re.I)),
    ("BioNTech", re.compile(r"\bbiontech\b", re.I)),
    ("AbbVie", re.compile(r"\babbvie\b", re.I)),
    ("Eli Lilly", re.compile(r"\beli\s+lilly\b|\blilly\b", re.I)),
    ("Bristol Myers Squibb", re.compile(r"\bbristol[\s-]+myers\b|\bbms\b", re.I)),
    ("Takeda", re.compile(r"\btakeda\b", re.I)),
    ("Bayer", re.compile(r"\bbayer\b", re.I)),
    ("Boehringer Ingelheim", re.compile(r"\bboehringer\b", re.I)),
    ("Novo Nordisk", re.compile(r"\bnovo\s+nordisk\b", re.I)),
    ("Amgen", re.compile(r"\bamgen\b", re.I)),
    ("Shionogi", re.compile(r"\bshionogi\b", re.I)),
    ("Ridgeback", re.compile(r"\bridgeback\b", re.I)),
    ("Tandem Nano", re.compile(r"\btandem\s+nano\b", re.I)),
    ("Mylan / Viatris", re.compile(r"\b(?:mylan|viatris)\b", re.I)),
    ("Teva", re.compile(r"\bteva\b", re.I)),
    ("Cipla", re.compile(r"\bcipla\b", re.I)),
    ("Hetero", re.compile(r"\bhetero\b", re.I)),
    ("Sandoz", re.compile(r"\bsandoz\b", re.I)),
)

PAYMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("lecture_speaker", re.compile(r"\b(?:lecture|speaker|speaking)\s*(?:fees?|honoraria|bureau)?\b|\bhonoraria\b", re.I)),
    ("personal_fees", re.compile(r"\bpersonal\s+fees?\b|\bremuneration\b", re.I)),
    ("advisory_board", re.compile(r"\badvisory\s+board\b|\bscientific\s+advisory\b", re.I)),
    ("consultancy", re.compile(r"\bconsultan(?:t|cy|cies|ting)\b|\bconsulting\s+fees?\b", re.I)),
    ("research_grant", re.compile(r"\b(?:research\s+)?grants?\b|\bresearch\s+funding\b|\bfunded\s+by\b", re.I)),
    ("equity_patents", re.compile(r"\b(?:stock|shares|equity|director|co-founder|founder|patent|patents|royalties|spin-out)\b", re.I)),
    ("travel_support", re.compile(r"\btravel\s+(?:grants?|support|expenses|sponsorship)\b", re.I)),
)

_RE_DECLARES_NONE = re.compile(
    r"\b(?:no\s+(?:competing|conflicts?\s+of|financial)\s+interests?|"
    r"declare\s+no\s+(?:competing|conflict)|nothing\s+to\s+disclose|"
    r"no\s+potential\s+conflicts?|"
    r"absence\s+of\s+any\s+commercial\s+or\s+financial\s+relationships)\b",
    re.I,
)


def parse_coi_from_jats_root(clean: str, root: ET.Element) -> dict[str, Any]:
    """Parse authors, COI/funding sections, pharma ties, and methods/results from a JATS XML root."""
    def _txt(elem: ET.Element | None) -> str:
        if elem is None:
            return ""
        return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()

    def _local(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    # Extract authors (namespace-safe)
    authors: list[str] = []
    for elem in root.iter():
        if _local(elem.tag) != "contrib":
            continue
        ctype = elem.attrib.get("contrib-type", "author")
        if ctype in ("editor", "reviewer"):
            continue
        sn = ""
        gn = ""
        for ch in elem.iter():
            lt = _local(ch.tag)
            if lt == "surname" and not sn:
                sn = _txt(ch)
            elif lt == "given-names" and not gn:
                gn = _txt(ch)
        if sn:
            authors.append(f"{gn} {sn}".strip())

    # Extract COI & Funding sections
    coi_blocks: list[str] = []
    methods_parts: list[str] = []
    results_parts: list[str] = []

    for tag in ("notes", "fn-group", "funding-group", "ack"):
        for el in root.iter(tag):
            t = _txt(el)
            if t and any(
                k in t.lower()
                for k in (
                    "conflict", "competing", "interest", "disclosure", "funding",
                    "grant", "fees", "consultan", "advisory", "lecture", "honoraria", "patent",
                )
            ):
                coi_blocks.append(t)

    for sec in root.iter("sec"):
        stitle = _txt(sec.find("title")).lower()
        body = _txt(sec)
        if any(k in stitle for k in ("competing", "conflict", "declaration", "disclosure", "interest", "funding")):
            coi_blocks.append(body)
        elif any(k in stitle for k in ("method", "design", "patient", "participant", "statistical")):
            methods_parts.append(body)
        elif any(k in stitle for k in ("result", "efficacy", "safety", "finding", "outcome")):
            results_parts.append(body)

    # Deduplicate COI blocks
    seen_coi: set[str] = set()
    uniq_coi: list[str] = []
    for b in coi_blocks:
        key = b[:160]
        if key not in seen_coi:
            seen_coi.add(key)
            uniq_coi.append(b)
    verbatim_coi = "\n".join(uniq_coi)[:6000]

    pharma_found = [name for name, pat in PHARMA_COMPANIES if pat.search(verbatim_coi)]
    payments_found = [ptype for ptype, pat in PAYMENT_PATTERNS if pat.search(verbatim_coi)]
    declares_none = bool(_RE_DECLARES_NONE.search(verbatim_coi)) and not pharma_found

    high_weight = {"lecture_speaker", "personal_fees", "advisory_board", "consultancy", "equity_patents"}
    coi_score = len(pharma_found) + sum(3 if p in high_weight else 1 for p in payments_found)

    body_elem = next((el for el in root.iter() if _local(el.tag) == "body"), None)
    body_text = _txt(body_elem)[:30000] if body_elem is not None else ""

    return {
        "pmcid": clean,
        "authors": authors[:40],
        "pharma_companies": pharma_found,
        "payment_types": payments_found,
        "coi_score": coi_score,
        "declares_none": declares_none,
        "verbatim_coi": verbatim_coi,
        "methods_text": "\n".join(methods_parts)[:14000],
        "results_text": ("\n".join(results_parts) or body_text)[:24000],
    }


def fetch_and_parse_coi_jats(pmcid: str) -> dict[str, Any]:
    """Fetch Europe PMC JATS XML and extract full text, authors, COI/funding sections, and pharma ties."""
    clean = pmcid.strip().upper()
    if not clean.startswith("PMC"):
        clean = "PMC" + clean
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{urllib.parse.quote(clean)}/fullTextXML"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/xml"})
        with urllib.request.urlopen(req, timeout=40.0) as resp:
            raw_xml = resp.read().decode("utf-8", errors="replace")
        root = ET.fromstring(raw_xml)
    except Exception as exc:
        return {"pmcid": clean, "error": str(exc)}
    return parse_coi_from_jats_root(clean, root)


def save_coi_disclosure(
    db_path: Path,
    *,
    investigation_id: str,
    target: str,
    pmcid: str,
    seed_author: str,
    coi_data: dict[str, Any],
) -> None:
    conn = init_db(db_path)
    try:
        conn.execute(
            """
            INSERT INTO coi_disclosures (
                investigation_id, target, pmcid, seed_author, authors_json,
                pharma_companies_json, payment_types_json, coi_score,
                declares_none, verbatim_coi, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                investigation_id,
                target,
                pmcid,
                seed_author,
                json.dumps(coi_data.get("authors", [])),
                json.dumps(coi_data.get("pharma_companies", [])),
                json.dumps(coi_data.get("payment_types", [])),
                int(coi_data.get("coi_score", 0)),
                1 if coi_data.get("declares_none") else 0,
                str(coi_data.get("verbatim_coi", ""))[:4000],
                time.time(),
            ),
        )
        conn.commit()
    finally:
        conn.close()
