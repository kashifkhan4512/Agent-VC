"""Query gate. A web search is only offered when it contains nothing private.

The app itself makes no web requests. It proposes public searches, and the investor opens them.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from ..core import repo

MAX_WORDS = 12
DEAL_TERMS = re.compile(
    r"\b(term sheet|valuation|pre-money|round size|raising|data room|due diligence|confidential|nda)\b", re.I
)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str


def check(con: sqlite3.Connection, company_id: int, query: str) -> Verdict:
    """Check and log one query."""
    verdict = evaluate(con, company_id, query)
    with con:
        con.execute(
            "INSERT INTO outbound_queries(company_id, query, decision, reason) VALUES (?,?,?,?)",
            (company_id, query[:300], "ALLOWED" if verdict.allowed else "BLOCKED", verdict.reason),
        )
    return verdict


def evaluate(con: sqlite3.Connection, company_id: int, query: str) -> Verdict:
    """Check one query without logging it."""
    words = query.split()
    if not words or len(words) > MAX_WORDS:
        return Verdict(False, f"Use 1 to {MAX_WORDS} words.")
    company = repo.company(con, company_id)
    if company["is_stealth"] and company["brand_name"].lower() in query.lower():
        return Verdict(False, "This company is in stealth, so its name cannot be searched.")
    if re.search(r"[\w.+-]+@[\w-]+\.\w+|\b\d{10}\b", query):
        return Verdict(False, "Contains an email address or phone number.")
    if DEAL_TERMS.search(query):
        return Verdict(False, "Mentions deal terms.")
    numbers = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", query) if n.strip(",.")}
    private = {
        round(c["value"], 4) for c in repo.claims(con, company_id) if c["value"] is not None and not c["independent"]
    }
    if numbers & private:
        return Verdict(False, "Contains a figure from the company's private documents.")
    squash = " ".join(re.findall(r"\w+", query.lower())).split()
    for d in repo.rows(con, "SELECT pages_json FROM documents WHERE company_id = ?", (company_id,)):
        text = " ".join(re.findall(r"\w+", d["pages_json"].lower()))
        if any(" ".join(squash[i : i + 5]) in text for i in range(len(squash) - 4)):
            return Verdict(False, "Repeats five words in a row from a private document.")
    return Verdict(True, "No private data found.")


SUGGESTIONS = {
    "fintech": ["RBI digital lending rules latest", "India SME lending market report"],
    "deeptech": ["India EV battery regulation latest", "India battery analytics companies"],
    "health": ["CDSCO medical software approval rules", "India diagnostics market report"],
    "commerce": ["India kirana B2B commerce companies", "B2B commerce startup shutdown India"],
    "consumer": ["India D2C brands market report", "India D2C startup shutdowns"],
    "ai": ["India enterprise AI software companies", "enterprise AI adoption survey India"],
    "gaming": ["India online gaming law latest"],
}


def suggestions(company: sqlite3.Row) -> list[str]:
    """Public searches worth running for this company."""
    own = (
        []
        if company["is_stealth"]
        else [f"{company['brand_name']} company India", f"{company['brand_name']} reviews complaints"]
    )
    return own + SUGGESTIONS.get(company["sector"] or "", [])
