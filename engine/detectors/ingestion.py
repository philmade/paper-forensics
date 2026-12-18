"""Structured Source Data ingestion, PDF metadata forensics, and live API lookups.

Supports:
  - Loading .xlsx / .csv / .tsv Source Data files into numeric columns + SQLite tables
  - Extracting PDF metadata (author, creator, producer, creation/mod dates) for
    ghostwriting/provenance auditing
  - Fetching live metadata/status from Crossref (retractions/errata), ClinicalTrials.gov v2,
    OpenAlex, and PubPeer
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import openpyxl
from pypdf import PdfReader

UA = "PaperForensics/2.0 (https://gather.is; mailto:phil@thedigger.co)"


def load_source_data_file(path: Path) -> dict[str, list[float]]:
    """Extract numeric columns (len >= 6) from an .xlsx, .csv, or .tsv Source Data file."""
    suffix = path.suffix.lower()
    columns: dict[str, list[float]] = {}

    if suffix in {".csv", ".tsv"}:
        delim = "\t" if suffix == ".tsv" else ","
        with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
            reader = csv.reader(fh, delimiter=delim)
            rows = list(reader)
        _extract_numeric_columns(path.stem, rows, columns)
    elif suffix in {".xlsx", ".xlsm"}:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                _extract_numeric_columns(f"{path.stem}:{sheet_name}", rows, columns)
        finally:
            wb.close()
    return columns


def _extract_numeric_columns(
    prefix: str, rows: list[list[Any]], out: dict[str, list[float]]
) -> None:
    if len(rows) < 2:
        return
    max_cols = max(len(r) for r in rows[:50])
    header = rows[0]
    for ci in range(max_cols):
        col_name = str(header[ci]).strip() if ci < len(header) and header[ci] is not None else f"col_{ci}"
        vals: list[float] = []
        for r in rows[1:]:
            if ci >= len(r) or r[ci] is None:
                continue
            raw = str(r[ci]).strip().replace(",", "")
            if not raw:
                continue
            try:
                vals.append(float(raw))
            except ValueError:
                continue
        if len(vals) >= 6:
            out[f"{prefix}::{col_name}"] = vals


def ingest_source_data_to_sqlite(path: Path, db_path: Path) -> dict[str, int]:
    """Load all numeric Source Data columns into a queryable SQLite table."""
    cols = load_source_data_file(path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS source_data_values (
                series_name TEXT NOT NULL,
                row_idx INTEGER NOT NULL,
                value REAL NOT NULL
            )
            """
        )
        for name, vals in cols.items():
            conn.execute("DELETE FROM source_data_values WHERE series_name = ?", (name,))
            conn.executemany(
                "INSERT INTO source_data_values (series_name, row_idx, value) VALUES (?, ?, ?)",
                [(name, i, v) for i, v in enumerate(vals)],
            )
        conn.commit()
    finally:
        conn.close()
    return {k: len(v) for k, v in cols.items()}


def extract_pdf_metadata(path: Path) -> dict[str, Any]:
    """Extract provenance metadata from a PDF (author, creator, producer, dates)."""
    reader = PdfReader(str(path))
    meta = reader.metadata or {}
    return {
        "file": path.name,
        "pages": len(reader.pages),
        "author": str(meta.get("/Author", "") or ""),
        "creator": str(meta.get("/Creator", "") or ""),
        "producer": str(meta.get("/Producer", "") or ""),
        "title": str(meta.get("/Title", "") or ""),
        "creation_date": str(meta.get("/CreationDate", "") or ""),
        "mod_date": str(meta.get("/ModDate", "") or ""),
    }


def _http_get_json(url: str, timeout: float = 15.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_crossref_status(doi: str) -> dict[str, Any]:
    """Check Crossref for retractions, errata, expressions of concern, and funding."""
    clean = doi.strip().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
    url = f"https://api.crossref.org/works/{urllib.parse.quote(clean, safe='')}"
    try:
        data = _http_get_json(url).get("message", {})
        updates = data.get("update-to", []) or []
        relations = data.get("relation", {}) or {}
        return {
            "doi": clean,
            "title": (data.get("title") or [""])[0],
            "container": (data.get("container-title") or [""])[0],
            "is_retracted_or_updated": bool(updates or "is-retracted-by" in relations),
            "updates": updates,
            "relations": relations,
            "funder": data.get("funder", []),
            "license": data.get("license", []),
        }
    except Exception as exc:
        return {"doi": clean, "error": str(exc)}


def fetch_clinicaltrials_v2(nct_id: str) -> dict[str, Any]:
    """Fetch ClinicalTrials.gov API v2 record (protocol, arms, safety timeframes, results, refs)."""
    nct = nct_id.strip().upper()
    url = f"https://clinicaltrials.gov/api/v2/studies/{urllib.parse.quote(nct)}"
    try:
        data = _http_get_json(url)
        ps = data.get("protocolSection", {})
        rs = data.get("resultsSection", {})
        arms = ps.get("armsInterventionsModule", {}).get("armGroups", []) or []
        interventions = ps.get("armsInterventionsModule", {}).get("interventions", []) or []
        prim_outcomes = ps.get("outcomesModule", {}).get("primaryOutcomes", []) or []
        sec_outcomes = ps.get("outcomesModule", {}).get("secondaryOutcomes", []) or []
        refs = ps.get("referencesModule", {}).get("references", []) or []
        desc = ps.get("descriptionModule", {}) or {}
        sponsor = ps.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name", "")
        enrollment = ps.get("designModule", {}).get("enrollmentInfo", {}) or {}

        # Build a rich text blob for deterministic comparator + follow-up window extraction
        text_parts = [
            ps.get("identificationModule", {}).get("briefTitle", ""),
            ps.get("identificationModule", {}).get("officialTitle", ""),
            desc.get("briefSummary", ""),
            desc.get("detailedDescription", ""),
        ]
        for a in arms:
            text_parts.append(f"Arm {a.get('label','')} ({a.get('type','')}): {a.get('description','')}")
        for iv in interventions:
            text_parts.append(f"Intervention {iv.get('name','')} ({iv.get('type','')}): {iv.get('description','')}")
        for oc in prim_outcomes + sec_outcomes:
            text_parts.append(
                f"Outcome {oc.get('measure','')} [TimeFrame: {oc.get('timeFrame','')}]: {oc.get('description','')}"
            )

        return {
            "nct": nct,
            "title": ps.get("identificationModule", {}).get("officialTitle", "")
            or ps.get("identificationModule", {}).get("briefTitle", ""),
            "sponsor": sponsor,
            "status": ps.get("statusModule", {}).get("overallStatus", ""),
            "enrollment": enrollment,
            "design": ps.get("designModule", {}),
            "arms": arms,
            "interventions": interventions,
            "primary_outcomes": prim_outcomes,
            "secondary_outcomes": sec_outcomes,
            "references": refs,
            "has_results": bool(rs),
            "participant_flow": rs.get("participantFlowModule", {}),
            "adverse_events_module": rs.get("adverseEventsModule", {}),
            "adverse_events_present": bool(rs.get("adverseEventsModule")),
            "consort_arms": extract_ctgov_consort_arms(rs.get("participantFlowModule", {})),
            "sae_summary": extract_ctgov_sae_summary(rs.get("adverseEventsModule", {})),
            "full_text_blob": "\n".join(p for p in text_parts if p),
        }
    except Exception as exc:
        return {"nct": nct, "error": str(exc)}


def extract_ctgov_consort_arms(flow_module: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract per-arm CONSORT flow counts (enrolled, completed, not_completed) from CT.gov v2."""
    if not flow_module:
        return []
    groups = {g.get("id", ""): g.get("title", g.get("id", "")) for g in (flow_module.get("groups") or [])}
    periods = flow_module.get("periods") or []
    if not periods:
        return []
    p0 = periods[0]
    started: dict[str, int] = {}
    completed: dict[str, int] = {}
    not_completed: dict[str, int] = {}
    for ms in p0.get("milestones") or []:
        title = (ms.get("type") or ms.get("title") or "").upper()
        for ach in ms.get("achievements") or []:
            gid = ach.get("groupId", "")
            try:
                val = int(ach.get("numSubjects", 0))
            except (TypeError, ValueError):
                continue
            if "STARTED" in title:
                started[gid] = val
            elif "NOT COMPLETED" in title or "NOT_COMPLETED" in title:
                not_completed[gid] = val
            elif "COMPLETED" in title:
                completed[gid] = val

    # Sum dropWithdraws per group if available
    withdraw_sum: dict[str, int] = {}
    for dw in p0.get("dropWithdraws") or []:
        for r in dw.get("reasons") or []:
            gid = r.get("groupId", "")
            try:
                withdraw_sum[gid] = withdraw_sum.get(gid, 0) + int(r.get("numSubjects", 0))
            except (TypeError, ValueError):
                continue

    arms_out: list[dict[str, Any]] = []
    for gid, gtitle in groups.items():
        if gid not in started or gid not in completed:
            continue
        lost = withdraw_sum.get(gid, not_completed.get(gid, 0))
        arms_out.append(
            {
                "arm": gtitle,
                "enrolled": started[gid],
                "excluded": 0,
                "lost": lost,
                "analyzed": completed[gid],
            }
        )
    return arms_out


def extract_ctgov_sae_summary(ae_module: dict[str, Any]) -> dict[str, Any]:
    """Extract per-arm SAE counts, death counts, and AE collection timeframe from CT.gov v2."""
    if not ae_module:
        return {}
    event_groups = ae_module.get("eventGroups") or []
    arms: list[dict[str, Any]] = []
    for eg in event_groups:
        arms.append(
            {
                "arm": eg.get("title", eg.get("id", "")),
                "serious_affected": eg.get("seriousNumAffected"),
                "serious_at_risk": eg.get("seriousNumAtRisk"),
                "other_affected": eg.get("otherNumAffected"),
                "other_at_risk": eg.get("otherNumAtRisk"),
                "deaths_affected": eg.get("deathsNumAffected"),
            }
        )
    return {
        "timeframe": ae_module.get("timeFrame", ""),
        "description": ae_module.get("description", "")[:400],
        "arms": arms,
    }


def fetch_europepmc_fulltext_xml(pmcid: str) -> dict[str, Any]:
    """Fetch and parse open-access JATS XML from Europe PMC into sections and text."""
    clean = pmcid.strip().upper()
    if not clean.startswith("PMC"):
        clean = "PMC" + clean
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{urllib.parse.quote(clean)}/fullTextXML"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/xml"})
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            raw_xml = resp.read().decode("utf-8", errors="replace")
        root = ET.fromstring(raw_xml)

        def _text_of(elem: ET.Element | None) -> str:
            if elem is None:
                return ""
            return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()

        methods_parts: list[str] = []
        results_parts: list[str] = []
        placebo_sentences: list[str] = []

        for sec in root.iter("sec"):
            title = _text_of(sec.find("title")).lower()
            body = _text_of(sec)
            if any(k in title for k in ("method", "study design", "vaccine", "intervention", "procedure")):
                methods_parts.append(body)
            elif any(k in title for k in ("result", "safety", "adverse", "efficacy")):
                results_parts.append(body)

        full_text = _text_of(root)
        for sent in re.split(r"(?<=[.!?])\s+", full_text):
            if re.search(r"\b(?:placebo|saline|adjuvant|excipient|comparator|lyophilized|buffer|vehicle)\b", sent, re.I):
                if len(sent) <= 450:
                    placebo_sentences.append(sent)
            if len(placebo_sentences) >= 12:
                break

        return {
            "pmcid": clean,
            "methods_text": "\n".join(methods_parts)[:12000],
            "results_text": "\n".join(results_parts)[:12000],
            "placebo_sentences": placebo_sentences,
            "char_length": len(full_text),
        }
    except Exception as exc:
        return {"pmcid": clean, "error": str(exc)}


def search_europepmc_all(query: str, page_size: int = 5, open_access_only: bool = False) -> list[dict[str, Any]]:
    """Search Europe PMC (fast lite index; full text fetched separately via JATS XML)."""
    q = query if ("OPEN_ACCESS" in query or not open_access_only) else f"({query}) AND OPEN_ACCESS:y"
    params = urllib.parse.urlencode(
        {"query": q, "format": "json", "pageSize": page_size, "resultType": "lite"}
    )
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{params}"
    for _attempt in range(2):
        try:
            data = _http_get_json(url, timeout=45.0)
            results = data.get("resultList", {}).get("result", []) or []
            return [
                {
                    "pmid": r.get("pmid", ""),
                    "pmcid": r.get("pmcid", ""),
                    "doi": r.get("doi", ""),
                    "title": r.get("title", ""),
                    "journal": r.get("journalTitle", ""),
                    "pub_year": r.get("pubYear", ""),
                    "cited_by": r.get("citedByCount", 0),
                    "is_oa": r.get("isOpenAccess", "N") == "Y",
                    "abstract": r.get("abstractText", ""),
                }
                for r in results
            ]
        except Exception:
            continue
    return []


def search_clinicaltrials_v2(query: str, page_size: int = 5) -> list[dict[str, Any]]:
    """Search ClinicalTrials.gov v2 for pivotal Phase 3 trials matching a product/comparator."""
    params = urllib.parse.urlencode(
        {
            "query.intr": query,
            "filter.overallStatus": "COMPLETED",
            "pageSize": page_size,
        }
    )
    url = f"https://clinicaltrials.gov/api/v2/studies?{params}"
    try:
        data = _http_get_json(url)
        out: list[dict[str, Any]] = []
        for s in data.get("studies", []) or []:
            ps = s.get("protocolSection", {})
            ident = ps.get("identificationModule", {})
            design = ps.get("designModule", {})
            out.append(
                {
                    "nct": ident.get("nctId", ""),
                    "title": ident.get("briefTitle", ""),
                    "phases": design.get("phases", []),
                    "enrollment": design.get("enrollmentInfo", {}).get("count", 0),
                    "arms": ps.get("armsInterventionsModule", {}).get("armGroups", []),
                }
            )
        return out
    except Exception:
        return []


def search_europepmc(query: str, page_size: int = 5) -> list[dict[str, Any]]:
    """Search Europe PMC for open-access papers matching a query (returns DOI, PMCID, PMID, title)."""
    params = urllib.parse.urlencode(
        {
            "query": f"({query}) AND OPEN_ACCESS:y",
            "format": "json",
            "pageSize": page_size,
            "resultType": "core",
        }
    )
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{params}"
    try:
        data = _http_get_json(url)
        results = data.get("resultList", {}).get("result", []) or []
        return [
            {
                "pmid": r.get("pmid", ""),
                "pmcid": r.get("pmcid", ""),
                "doi": r.get("doi", ""),
                "title": r.get("title", ""),
                "journal": r.get("journalTitle", ""),
                "pub_year": r.get("pubYear", ""),
                "abstract": r.get("abstractText", ""),
            }
            for r in results
        ]
    except Exception:
        return []


def fetch_openalex_work(doi: str) -> dict[str, Any]:
    """Fetch OpenAlex work metadata (OA links, cited_by_count, is_retracted, preprints)."""
    clean = doi.strip().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
    url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(clean, safe='/')}"
    try:
        w = _http_get_json(url)
        return {
            "doi": clean,
            "openalex_id": w.get("id", ""),
            "is_retracted": bool(w.get("is_retracted", False)),
            "cited_by_count": w.get("cited_by_count", 0),
            "open_access": w.get("open_access", {}),
            "primary_location": w.get("primary_location", {}),
            "locations_count": len(w.get("locations", []) or []),
        }
    except Exception as exc:
        return {"doi": clean, "error": str(exc)}
