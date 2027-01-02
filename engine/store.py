"""Standalone persistent storage, schema validation, and subprocess Recipe verifier."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import jsonschema

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA_PATH = REPO_ROOT / "schema" / "audit-schema.json"
DEFAULT_DB_PATH = REPO_ROOT / "registry" / "audits.db"


def init_db(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS audits (
            audit_id TEXT PRIMARY KEY,
            target TEXT NOT NULL,
            title TEXT,
            outcome TEXT NOT NULL,
            model TEXT,
            summary TEXT NOT NULL,
            schema_valid INTEGER NOT NULL,
            recipes_verified INTEGER NOT NULL DEFAULT 0,
            recipes_total INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS flags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audit_id TEXT NOT NULL,
            target TEXT NOT NULL,
            kind TEXT NOT NULL,
            severity TEXT NOT NULL,
            integrity TEXT,
            impact TEXT,
            claim TEXT NOT NULL,
            source TEXT NOT NULL,
            recipe_verified INTEGER,
            detail_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS assumptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audit_id TEXT NOT NULL,
            target TEXT NOT NULL,
            category TEXT NOT NULL,
            premise TEXT NOT NULL,
            citation_status TEXT NOT NULL,
            verdict TEXT NOT NULL,
            load_bearing INTEGER NOT NULL,
            market_blindspot INTEGER NOT NULL DEFAULT 0,
            evidence_summary TEXT,
            source TEXT
        );
        CREATE TABLE IF NOT EXISTS investigations (
            investigation_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            thesis TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
        );
        CREATE TABLE IF NOT EXISTS leads_frontier (
            lead_id TEXT PRIMARY KEY,
            investigation_id TEXT NOT NULL,
            parent_target TEXT NOT NULL,
            target TEXT NOT NULL,
            lead_type TEXT NOT NULL,
            hypothesis TEXT NOT NULL,
            strength INTEGER NOT NULL DEFAULT 3,
            depth INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'open',
            resolution_summary TEXT,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS comparator_chains (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            investigation_id TEXT NOT NULL,
            target TEXT NOT NULL,
            product TEXT NOT NULL,
            comparator_name TEXT NOT NULL,
            comparator_type TEXT NOT NULL,
            follow_up_window TEXT,
            chain_status TEXT NOT NULL,
            upstream_target TEXT,
            source TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS coi_disclosures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            investigation_id TEXT NOT NULL,
            target TEXT NOT NULL,
            pmcid TEXT,
            seed_author TEXT,
            authors_json TEXT NOT NULL,
            pharma_companies_json TEXT NOT NULL,
            payment_types_json TEXT NOT NULL,
            coi_score INTEGER NOT NULL,
            declares_none INTEGER NOT NULL DEFAULT 0,
            verbatim_coi TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    conn.commit()
    return conn


def validate_audit(
    payload: dict[str, Any], schema_path: Path = DEFAULT_SCHEMA_PATH
) -> tuple[bool, list[str]]:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft7Validator(schema)
    errors = [
        f"{'.'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in validator.iter_errors(payload)
    ]
    return (len(errors) == 0, errors)


def verify_recipe(recipe_code: str, timeout_s: float = 10.0) -> tuple[bool, str]:
    if not recipe_code or not recipe_code.strip():
        return False, "empty recipe"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, encoding="utf-8") as tmp:
        tmp.write(recipe_code)
        tmp_path = Path(tmp.name)
    try:
        proc = subprocess.run(
            [sys.executable, str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr).strip()[:2000]
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout_s}s"
    finally:
        tmp_path.unlink(missing_ok=True)


def save_audit(
    payload: dict[str, Any],
    db_path: Path = DEFAULT_DB_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    run_recipes: bool = True,
) -> dict[str, Any]:
    schema_ok, schema_errors = validate_audit(payload, schema_path)
    created_at = float(payload.get("created_at") or time.time())
    audit_id = payload.get("id") or hashlib.sha256(
        f"{payload.get('target','')}:{json.dumps(payload, sort_keys=True)}".encode()
    ).hexdigest()[:16]

    recipes_total = 0
    recipes_verified = 0
    r_statuses: list[int | None] = []
    for fl in payload.get("flags", []):
        recipe = ((fl.get("detail") or {}).get("recomputed") or {}).get("recipe")
        if recipe:
            recipes_total += 1
            if run_recipes:
                ok, _ = verify_recipe(recipe)
                recipes_verified += int(ok)
                r_statuses.append(1 if ok else 0)
            else:
                r_statuses.append(None)
        else:
            r_statuses.append(None)

    conn = init_db(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO audits (
                audit_id, target, title, outcome, model, summary,
                schema_valid, recipes_verified, recipes_total, created_at, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                str(payload.get("target", "")),
                str(payload.get("title", "")),
                str(payload.get("outcome", "")),
                str(payload.get("model", "")),
                str(payload.get("summary", "")),
                1 if schema_ok else 0,
                recipes_verified,
                recipes_total,
                created_at,
                json.dumps(payload),
            ),
        )
        conn.execute("DELETE FROM flags WHERE audit_id = ?", (audit_id,))
        for fl, r_ok in zip(payload.get("flags", []), r_statuses):
            detail = fl.get("detail") or {}
            conn.execute(
                """
                INSERT INTO flags (
                    audit_id, target, kind, severity, integrity, impact,
                    claim, source, recipe_verified, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    str(payload.get("target", "")),
                    str(fl.get("kind", "")),
                    str(fl.get("severity", "")),
                    str(detail.get("integrity", "")),
                    str(detail.get("impact", "")),
                    str(fl.get("claim", "")),
                    str(fl.get("source", "")),
                    r_ok,
                    json.dumps(detail),
                ),
            )
        conn.execute("DELETE FROM assumptions WHERE audit_id = ?", (audit_id,))
        for asm in payload.get("assumptions", []):
            conn.execute(
                """
                INSERT INTO assumptions (
                    audit_id, target, category, premise, citation_status,
                    verdict, load_bearing, market_blindspot, evidence_summary, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    str(payload.get("target", "")),
                    str(asm.get("category", "")),
                    str(asm.get("premise", "")),
                    str(asm.get("citation_status", "")),
                    str(asm.get("verdict", "")),
                    1 if asm.get("load_bearing", True) else 0,
                    1 if asm.get("market_blindspot", False) else 0,
                    str(asm.get("evidence_summary", "")),
                    str(asm.get("source", "")),
                ),
            )
        conn.commit()
    finally:
        conn.close()

    return {
        "audit_id": audit_id,
        "schema_valid": schema_ok,
        "schema_errors": schema_errors,
        "recipes_verified": recipes_verified,
        "recipes_total": recipes_total,
    }
