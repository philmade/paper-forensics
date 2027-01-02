"""Directed Hunter #1: Structural Study-Design Tricks on NCBI PMC.

Works backwards from exact Methods signatures of legal, protocol-compliant bias:
  1A. Case-counting window / miscategorization bias (Fung, Jones & Doshi; Fenton & Neil)
  1B. Active run-in / enrichment washout selection before randomization
  1C. Composite primary endpoint padding (soft surrogate bundled with death/hospitalization)

Every hit runs `engine/detectors/design_tricks.py` + `coi_traversal.py` and verifies
any attached counterfactual 0%-placebo Recipe in a subprocess.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.detectors.coi_traversal import parse_coi_from_jats_root
from engine.detectors.design_tricks import audit_design_tricks
from engine.detectors.ingestion import UA
from engine.store import verify_recipe


def _http_get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _local(t: str) -> str:
    return t.split("}", 1)[-1] if "}" in t else t


def _txt(el: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def _run_pmc_directed_query(label: str, term: str, limit: int = 15) -> dict[str, Any]:
    es_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode(
        {"db": "pmc", "term": term, "retmax": limit, "retmode": "json", "sort": "relevance"}
    )
    es = json.loads(_http_get(es_url).decode("utf-8", errors="replace"))
    ids = es.get("esearchresult", {}).get("idlist", []) or []

    scanned = 0
    hits: list[dict[str, Any]] = []

    for pid in ids:
        pmcid = f"PMC{pid}"
        ef_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urllib.parse.urlencode(
            {"db": "pmc", "id": pid, "retmode": "xml"}
        )
        try:
            root = ET.fromstring(_http_get(ef_url).decode("utf-8", errors="replace"))
        except Exception:
            continue
        scanned += 1
        title = _txt(next((e for e in root.iter() if _local(e.tag) == "article-title"), None))
        journal = _txt(next((e for e in root.iter() if _local(e.tag) == "journal-title"), None))
        doi = ""
        for aid in root.iter():
            if _local(aid.tag) == "article-id" and aid.attrib.get("pub-id-type") == "doi":
                doi = _txt(aid)
                break

        coi = parse_coi_from_jats_root(pmcid, root)
        full_text = _txt(root)
        assumptions, flags = audit_design_tricks(
            full_text[:50000], coi.get("methods_text", ""), source_prefix=pmcid
        )
        if flags:
            verified = 0
            total = 0
            for f in flags:
                rec = ((f.get("detail") or {}).get("recomputed") or {}).get("recipe")
                if rec:
                    total += 1
                    ok, _ = verify_recipe(rec)
                    verified += int(ok)
            hits.append(
                {
                    "pmcid": pmcid,
                    "doi": doi,
                    "journal": journal,
                    "title": title[:125],
                    "coi_score": coi["coi_score"],
                    "pharma": coi["pharma_companies"][:6],
                    "recipes_verified": f"{verified}/{total}",
                    "flags": [
                        {"claim": f["claim"], "source": f["source"][:180]} for f in flags[:3]
                    ],
                }
            )
        time.sleep(0.35)

    return {
        "hunt": label,
        "papers_scanned": scanned,
        "papers_flagged": len(hits),
        "hits": hits,
    }


def main() -> None:
    t0 = time.perf_counter()
    hunts = [
        _run_pmc_directed_query(
            "1A_case_counting_window_miscategorization",
            '("classified as unvaccinated" OR "considered unvaccinated") AND ("14 days" OR "7 days") AND vaccine AND open access[filter]',
            limit=12,
        ),
        _run_pmc_directed_query(
            "1B_active_run_in_washout_selection",
            '"run-in period" AND (intolerant OR "non-adherent" OR "excluded before randomization") AND randomized AND (Pfizer OR Merck OR GSK OR AstraZeneca OR Novartis OR Eli Lilly OR Novo Nordisk) AND open access[filter]',
            limit=12,
        ),
        _run_pmc_directed_query(
            "1C_composite_endpoint_padding",
            '"composite primary endpoint" AND (asymptomatic OR biomarker) AND (death OR hospitalization) AND randomized AND open access[filter]',
            limit=10,
        ),
    ]
    out = {"elapsed_seconds": round(time.perf_counter() - t0, 2), "hunts": hunts}
    out_path = REPO_ROOT / "registry" / "hunt_design_tricks_results.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
