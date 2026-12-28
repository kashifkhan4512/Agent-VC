"""Reads and writes for companies, sources, claims, evidence, approvals and the audit log."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from typing import Any

INDEPENDENT_KINDS = {"registry", "web", "reference_call", "customer_call", "third_party_report"}
Row = sqlite3.Row
Con = sqlite3.Connection


class NotFoundError(LookupError):
    """The requested record does not exist."""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def rows(con: Con, sql: str, args: tuple = ()) -> list[Row]:
    return con.execute(sql, args).fetchall()


def one(con: Con, sql: str, args: tuple = ()) -> Row | None:
    return con.execute(sql, args).fetchone()


def insert(con: Con, table: str, values: dict[str, Any]) -> int:
    # Table and column names come from this module only, never from input.
    cols = ", ".join(values)
    marks = ", ".join("?" * len(values))
    cur = con.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))  # noqa: S608
    return int(cur.lastrowid or 0)


def audit(con: Con, actor: str, action: str, detail: str) -> None:
    """Record an event. Detail holds IDs and hashes, never deal text."""
    insert(con, "audit_log", {"actor": actor, "action": action, "detail": detail})


# Companies ---------------------------------------------------------------
def add_company(con: Con, brand_name: str, **fields: Any) -> int:
    return insert(con, "companies", {"brand_name": brand_name, **fields})


def company(con: Con, company_id: int) -> Row:
    row = one(con, "SELECT * FROM companies WHERE id = ?", (company_id,))
    if row is None:
        raise NotFoundError(f"company {company_id} not found")
    return row


def find_company(con: Con, name: str) -> Row:
    row = one(con, "SELECT * FROM companies WHERE lower(brand_name) = lower(?)", (name.strip(),))
    if row is None:
        raise NotFoundError(f"company '{name}' not found")
    return row


def update_company(con: Con, company_id: int, **fields: Any) -> None:
    allowed = {
        "brand_name",
        "starred",
        "archived",
        "legal_name",
        "website",
        "sector",
        "geography",
        "is_stealth",
        "stage",
    }
    if not set(fields) <= allowed:
        raise ValueError(f"cannot update {set(fields) - allowed}")
    sets = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"UPDATE companies SET {sets} WHERE id = ?", (*fields.values(), company_id))  # noqa: S608


# Sources, claims, evidence ----------------------------------------------
def add_source(
    con: Con,
    company_id: int | None,
    kind: str,
    title: str,
    locator: str,
    source_date: str | None = None,
    sha256: str | None = None,
) -> int:
    """Independence is decided by the kind of source, never by the caller or a model."""
    return insert(
        con,
        "sources",
        {
            "company_id": company_id,
            "kind": kind,
            "independent": int(kind in INDEPENDENT_KINDS),
            "title": title,
            "locator": locator,
            "source_date": source_date,
            "sha256": sha256,
        },
    )


def add_claim(
    con: Con,
    company_id: int | None,
    topic: str,
    statement: str,
    status: str,
    source_id: int | None = None,
    excerpt: str = "",
    location: str = "",
    **fields: Any,
) -> int:
    claim_id = insert(
        con, "claims", {"company_id": company_id, "topic": topic, "statement": statement, "status": status, **fields}
    )
    if source_id is not None:
        add_evidence(con, claim_id, source_id, "SUPPORTS", excerpt or statement, location)
    return claim_id


def add_evidence(con: Con, claim_id: int, source_id: int, relation: str, excerpt: str, location: str = "") -> int:
    return insert(
        con,
        "evidence",
        {"claim_id": claim_id, "source_id": source_id, "relation": relation, "excerpt": excerpt, "location": location},
    )


def verify_claim(con: Con, claim_id: int) -> None:
    """Promote to VERIFIED. The database refuses unless an independent source supports the claim."""
    con.execute("UPDATE claims SET status = 'VERIFIED' WHERE id = ?", (claim_id,))
    audit(con, "system", "claim_verified", str(claim_id))


def claims(con: Con, company_id: int, with_removed: bool = False) -> list[Row]:
    """Claims in use. A figure the investor marked as misread stays stored but is left out."""
    return rows(
        con,
        f"""
        SELECT c.*, s.title AS source_title, s.kind AS source_kind, s.source_date, s.independent, e.source_id,
               s.locator, e.location, e.excerpt
        FROM claims c
        LEFT JOIN evidence e ON e.id = (SELECT id FROM evidence WHERE claim_id = c.id AND relation = 'SUPPORTS'
             ORDER BY (SELECT independent FROM sources WHERE id = source_id) DESC, id LIMIT 1)
        LEFT JOIN sources s ON s.id = e.source_id
        WHERE c.company_id = ? {"" if with_removed else "AND c.id NOT IN (SELECT claim_id FROM claim_edits)"} ORDER BY c.id""",  # noqa: S608 - no outside text is placed in the query
        (company_id,),
    )


def _dated(period: str | None) -> str:
    return "" if period in {None, "not stated"} else str(period)


def relied_claims(con: Con, company_id: int) -> dict[str, Row]:
    """The one claim to use per topic: the conflict decision first, then VERIFIED, then the latest period."""
    rejected = {
        r["claim_a"] if r["relied_on"] == r["claim_b"] else r["claim_b"]
        for r in rows(con, "SELECT * FROM conflicts WHERE company_id = ?", (company_id,))
    }
    best: dict[str, Row] = {}
    for row in claims(con, company_id):
        if row["id"] in rejected or row["status"] == "UNKNOWN":
            continue
        old = best.get(row["topic"])
        # Forecasts run the other way: the nearest year is the useful one.
        if row["topic"] == "forecast_revenue" and old is not None and row["period"] != old["period"]:
            if (row["period"] or "") < (old["period"] or ""):
                best[row["topic"]] = row
            continue
        rank = (row["status"] == "VERIFIED", _dated(row["period"]))
        if old is None or rank > (old["status"] == "VERIFIED", _dated(old["period"])):
            best[row["topic"]] = row
    return best


# Approvals ---------------------------------------------------------------
def request_approval(con: Con, company_id: int, action: str, payload: str) -> int:
    old = one(
        con,
        "SELECT id FROM approvals WHERE company_id=? AND action=? AND payload=? AND status='PENDING'",
        (company_id, action, payload),
    )
    if old:
        return int(old["id"])
    return insert(con, "approvals", {"company_id": company_id, "action": action, "payload": payload})


def decide_approval(con: Con, approval_id: int, approve: bool, person: str) -> Row:
    if not person.strip():
        raise ValueError("an approval needs the name of the person deciding")
    cur = con.execute(
        "UPDATE approvals SET status=?, decided_by=?, decided_at=? WHERE id=? AND status='PENDING'",
        ("APPROVED" if approve else "REJECTED", person.strip(), now(), approval_id),
    )
    if cur.rowcount != 1:
        raise ValueError("this approval was already decided or does not exist")
    audit(con, person.strip(), "approved" if approve else "rejected", f"approval:{approval_id}")
    row = one(con, "SELECT * FROM approvals WHERE id = ?", (approval_id,))
    if row is None:
        raise NotFoundError("approval vanished")
    return row


def content_hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
