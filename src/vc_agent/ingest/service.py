"""Stores a parsed document as sources and claims, and reconciles it with what is already known."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from ..core import repo
from ..core.config import data_dir
from ..llm import gateway
from . import extract, slides
from .figures import extract_figures
from .layout import Progress, layout_of_text
from .market import extract_market_claims
from .parse import Document, ParseError, parse
from .story import company_name, extract_story

TOLERANCE = 0.05  # relative difference below which two figures are treated as the same
PRIORITY = {
    "registry": 6,
    "third_party_report": 5,
    "customer_call": 4,
    "reference_call": 4,
    "web": 3,
    "data_room": 2,
    "founder_update": 1,
    "founder_call": 1,
    "founder_email": 1,
    "deck": 0,
    "analyst": 0,
}
WHY = {
    6: "a filed record outranks founder material",
    5: "an independent report outranks founder material",
    4: "a direct call outranks founder material",
    3: "an independent page outranks founder material",
    2: "a data-room file outranks a deck",
    1: "the more recent founder statement is used",
    0: "the later document is used",
}


@dataclass
class IngestResult:
    company_id: int
    name: str
    created: bool
    claim_count: int
    warnings: list[str] = field(default_factory=list)
    already_seen: bool = False


def ingest_file(
    con: sqlite3.Connection,
    filename: str,
    data: bytes,
    company_id: int | None = None,
    kind: str = "deck",
    source_date: str | None = None,
    progress: Progress | None = None,
) -> IngestResult:
    """Parse a file and store its claims in one transaction."""
    doc = parse(filename, data, progress)
    with con:
        return ingest_document(con, doc, data, company_id, kind, source_date)


def ingest_document(
    con: sqlite3.Connection, doc: Document, data: bytes, company_id: int | None, kind: str, source_date: str | None
) -> IngestResult:
    seen = repo.one(con, "SELECT company_id FROM documents WHERE sha256 = ?", (doc.sha256,))
    if seen and seen["company_id"]:
        row = repo.company(con, seen["company_id"])
        return IngestResult(row["id"], row["brand_name"], False, 0, ["This exact file was already processed."], True)
    if not any(p.strip() for p in doc.pages):
        raise ParseError("The document has no readable text.")
    name = _name(doc)
    if doc.layouts and company_id is not None:
        name = repo.company(con, company_id)["brand_name"]
    texts = extract_story(doc.layouts, name) if doc.layouts else extract.extract_text_facts(doc.pages)
    created, warnings = False, list(doc.warnings)
    if company_id is None:
        company_id, created, note = _match_company(con, name, texts)
        warnings += note
    source = repo.add_source(con, company_id, kind, doc.filename, _store(doc, data), source_date, doc.sha256)
    con.execute(
        "INSERT INTO documents(source_id, company_id, filename, sha256, pages_json, warnings_json) VALUES (?,?,?,?,?,?)",
        (source, company_id, doc.filename, doc.sha256, json.dumps(doc.pages), json.dumps(warnings)),
    )
    row = repo.one(con, "SELECT id FROM documents WHERE sha256=?", (doc.sha256,))
    slides.save(con, row["id"] if row else 0, doc)
    figures = extract_figures(doc.layouts, name.split()[0]) if doc.layouts else extract.extract_metrics(doc.pages)
    if doc.layouts and not any(f.topic == "market_size" for f in figures):
        figures += _market_size(doc)
    _store_market(con, company_id, source, doc, name)
    try:
        known = {f.topic for f in figures}
        figures += [f for f in gateway.extract(doc.pages) if f.topic not in known]
    except gateway.ModelUnavailableError as exc:
        warnings.append(f"The local model was not used: {exc}. The built-in reader was used instead.")
    count = store_facts(con, company_id, source, texts + figures, doc.pages)
    repo.audit(con, "system", "ingested", f"company:{company_id} source:{source} claims:{count}")
    return IngestResult(company_id, repo.company(con, company_id)["brand_name"], created, count, warnings)


def _market_size(doc: Document) -> list[extract.Found]:
    """The first total-market figure among the claims about the outside world, if the slide had no plain label."""
    for c in extract_market_claims(doc.layouts):
        if c.unit in {"USD_M", "INR_CR"} and re.search(r"market|\btam\b", c.subject, re.I):
            return [extract.Found("market_size", c.value, c.unit, "not stated", c.excerpt, c.page, c.shown)]
    return []


def _store_market(con: sqlite3.Connection, company_id: int, source_id: int, doc: Document, name: str) -> None:
    layouts = doc.layouts or [layout_of_text(p) for p in doc.pages]
    for c in extract_market_claims(layouts):
        repo.insert(con, "market_claims", {"company_id": company_id, "source_id": source_id, **asdict(c)})


def read_again(con: sqlite3.Connection, company_id: int, progress: Progress | None = None) -> int:
    """Run the current reader over the stored decks. Earlier readings are kept but no longer used."""
    count = 0
    for d in repo.rows(
        con,
        "SELECT d.*, s.locator, s.id AS sid FROM documents d JOIN sources s ON s.id=d.source_id WHERE d.company_id=? AND s.kind='deck'",
        (company_id,),
    ):
        path = Path(d["locator"])
        if not path.exists():
            continue
        doc = parse(d["filename"], path.read_bytes(), progress)
        name = repo.company(con, company_id)["brand_name"]
        with con:
            for c in repo.claims(con, company_id):
                if c["source_id"] == d["sid"] and c["status"] != "VERIFIED":
                    repo.insert(con, "claim_edits", {"claim_id": c["id"], "person": "system", "reason": "read again"})
            con.execute("DELETE FROM conflicts WHERE company_id=? AND reason LIKE 'the same deck%'", (company_id,))
            con.execute(
                "UPDATE market_claims SET hidden=1 WHERE source_id=? AND id IN (SELECT market_claim_id FROM benchmarks)",
                (d["sid"],),
            )
            con.execute(
                "DELETE FROM market_claims WHERE source_id=? AND id NOT IN (SELECT market_claim_id FROM benchmarks WHERE market_claim_id IS NOT NULL)",
                (d["sid"],),
            )
            story = extract_story(doc.layouts, name) if doc.layouts else extract.extract_text_facts(doc.pages)
            figures = (
                extract_figures(doc.layouts, name.split()[0]) if doc.layouts else extract.extract_metrics(doc.pages)
            )
            con.execute(
                "UPDATE documents SET pages_json=?, warnings_json=? WHERE id=?",
                (json.dumps(doc.pages), json.dumps(doc.warnings), d["id"]),
            )
            slides.save(con, d["id"], doc)
            if doc.layouts and not any(f.topic == "market_size" for f in figures):
                figures += _market_size(doc)
            count += store_facts(con, company_id, d["sid"], story + figures, doc.pages)
            _store_market(con, company_id, d["sid"], doc, name)
            sector = next((f.text for f in story if f.topic == "sector"), None)
            if sector:
                repo.update_company(con, company_id, sector=sector)
            repo.audit(con, "system", "read_again", f"company:{company_id} claims:{count}")
    return count


def correct_claim(con: sqlite3.Connection, claim_id: int, value: float | None, person: str) -> None:
    """Take a misread figure out of use, and optionally replace it with what the page really says."""
    old = repo.one(con, "SELECT * FROM claims WHERE id=?", (claim_id,))
    if old is None:
        raise repo.NotFoundError("that fact does not exist")
    if not person.strip():
        raise ValueError("enter your name")
    source = repo.one(
        con, "SELECT * FROM evidence WHERE claim_id=? AND relation='SUPPORTS' ORDER BY id LIMIT 1", (claim_id,)
    )
    with con:
        repo.insert(
            con,
            "claim_edits",
            {
                "claim_id": claim_id,
                "person": person.strip()[:60],
                "reason": "corrected" if value is not None else "misread",
            },
        )
        con.execute("DELETE FROM conflicts WHERE claim_a=? OR claim_b=?", (claim_id, claim_id))
        if value is not None and old["value"] is not None and source:
            repo.add_claim(
                con,
                old["company_id"],
                old["topic"],
                f"Corrected by {person.strip()[:60]}",
                "FOUNDER_CLAIM",
                source["source_id"],
                source["excerpt"],
                source["location"] or "",
                metric=old["metric"],
                value=value,
                unit=old["unit"],
                period=old["period"],
            )
        repo.audit(con, person.strip()[:60], "claim_corrected", f"claim:{claim_id}")


def store_facts(
    con: sqlite3.Connection, company_id: int, source_id: int, facts: list[extract.Found], pages: list[str]
) -> int:
    """Save facts as FOUNDER_CLAIM. A fact whose excerpt is not in the source is dropped and logged."""
    count, known = 0, {name for _, name in _metric_names()}
    for f in facts:
        if not extract.excerpt_is_real(f, pages):
            repo.audit(con, "system", "fact_dropped", f"source:{source_id} topic:{f.topic} reason:excerpt_not_found")
            continue
        fields = (
            {}
            if f.value is None
            else {
                "metric": f.topic if f.topic in known else "other",
                "value": f.value,
                "unit": f.unit,
                "period": f.period,
            }
        )
        claim = repo.add_claim(
            con,
            company_id,
            f.topic,
            f.text or f.excerpt.replace("\n", " "),
            "FOUNDER_CLAIM",
            source_id,
            f.excerpt,
            f"page {f.page}",
            **fields,
        )
        if f.value is not None:
            reconcile(con, company_id, claim)
        count += 1
    return count


def _metric_names() -> list[tuple[int, str]]:
    names = (
        "gmv bookings revenue net_revenue arr mrr gross_margin contribution_margin burn cash headcount cac ltv "
        "churn nrr valuation_pre valuation_post round_size market_size"
    ).split()
    return list(enumerate(names))


def reconcile(con: sqlite3.Connection, company_id: int, claim_id: int) -> str:
    """Compare a new figure with earlier ones for the same topic, unit and period.

    Returns 'agrees', 'conflicts' or 'new'. Agreement with an independent source verifies the older claim.
    """
    items = {c["id"]: c for c in repo.claims(con, company_id)}
    new, outcome = items[claim_id], "new"
    for old in items.values():
        same = all(old[k] == new[k] for k in ("topic", "unit", "period"))
        if old["id"] == claim_id or old["value"] is None or not same or old["source_title"] is None:
            continue
        source = repo.one(con, "SELECT source_id FROM evidence WHERE claim_id = ? LIMIT 1", (claim_id,))
        same_deck = source is not None and old["source_id"] == source["source_id"]
        gap = abs(old["value"] - new["value"]) / max(abs(old["value"]), abs(new["value"]), 1e-9)
        if gap <= TOLERANCE:
            outcome = "agrees" if outcome == "new" else outcome
            if new["independent"] and old["status"] != "VERIFIED" and source:
                repo.add_evidence(
                    con, old["id"], source["source_id"], "SUPPORTS", new["excerpt"], new["location"] or ""
                )
                repo.verify_claim(con, old["id"])
            continue
        outcome = "conflicts"
        a, b = PRIORITY[old["source_kind"]], PRIORITY[new["source_kind"]]
        chosen = old if a > b or same_deck else new
        con.execute(
            "INSERT OR IGNORE INTO conflicts(company_id, topic, claim_a, claim_b, relied_on, reason) VALUES (?,?,?,?,?,?)",
            (
                company_id,
                new["topic"],
                old["id"],
                claim_id,
                chosen["id"],
                "the same deck gives both, and this one is clearer" if same_deck else WHY[max(a, b)],
            ),
        )
        if source and not same_deck:
            repo.add_evidence(con, old["id"], source["source_id"], "CONTRADICTS", new["excerpt"], new["location"] or "")
    return outcome


def add_founder_figure(
    con: sqlite3.Connection,
    company_id: int,
    kind: str,
    topic: str,
    value: float,
    unit: str,
    period: str,
    note: str,
    day: str,
) -> str:
    """A figure the founder told you in a call or email. It stays a founder claim."""
    if kind not in {"founder_call", "founder_email"}:
        raise ValueError("choose how the founder told you")
    if topic not in {t for t, _, _ in extract.METRICS} or not note.strip():
        raise ValueError("choose a figure and write what the founder said")
    known = {n for _, n in _metric_names()}
    with con:
        source = repo.add_source(con, company_id, kind, "Told by the founder", kind.replace("_", " "), day)
        claim = repo.add_claim(
            con,
            company_id,
            topic,
            note,
            "FOUNDER_CLAIM",
            source,
            note,
            day,
            metric=topic if topic in known else "other",
            value=value,
            unit=unit,
            period=period,
        )
        return reconcile(con, company_id, claim)


def add_independent_evidence(
    con: sqlite3.Connection,
    company_id: int,
    *,
    kind: str,
    title: str,
    locator: str,
    source_date: str,
    topic: str,
    value: float,
    unit: str,
    period: str,
    excerpt: str,
) -> str:
    """Record a figure you checked yourself, such as a filing. Promotion is still decided by the database."""
    if kind not in repo.INDEPENDENT_KINDS:
        raise ValueError("this form is only for independent sources")
    if not all(s.strip() for s in (title, locator, source_date, excerpt)):
        raise ValueError("title, location, date and exact quote are all required")
    if topic not in {t for t, _, _ in extract.METRICS}:
        raise ValueError(f"unknown figure '{topic}'")
    known = {n for _, n in _metric_names()}
    with con:
        source = repo.add_source(con, company_id, kind, title, locator, source_date)
        claim = repo.add_claim(
            con,
            company_id,
            topic,
            excerpt,
            "FOUNDER_CLAIM",
            source,
            excerpt,
            locator,
            metric=topic if topic in known else "other",
            value=value,
            unit=unit,
            period=period,
        )
        repo.verify_claim(con, claim)
        return reconcile(con, company_id, claim)


def _store(doc: Document, data: bytes) -> str:
    folder = data_dir() / "files"
    folder.mkdir(exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "_", doc.filename)[-80:]
    path = folder / f"{doc.sha256[:12]}_{safe}"
    path.write_bytes(data)
    return str(path)


def _name(doc: Document) -> str:
    if doc.layouts:
        return company_name(doc.filename, doc.layouts)
    for line in doc.pages[0].splitlines():
        clean = re.sub(r"\s+(pitch deck|investor deck|deck|presentation).*$", "", line.strip(), flags=re.I)
        if 1 < len(clean) <= 60:
            return clean
    return re.sub(r"\.\w+$", "", doc.filename)[:60]


def _match_company(con: sqlite3.Connection, name: str, texts: list[extract.Found]) -> tuple[int, bool, list[str]]:
    """Website first, then exact name. A similar name is only reported, never merged."""
    pick = {f.topic: f.text for f in texts}
    site = pick.get("website")
    row = repo.one(con, "SELECT * FROM companies WHERE lower(website) = ?", (site,)) if site else None
    row = row or repo.one(
        con, "SELECT * FROM companies WHERE lower(brand_name) = lower(?) OR lower(legal_name) = lower(?)", (name, name)
    )
    if row:
        return row["id"], False, []
    notes = [
        f"Possible duplicate of {c['brand_name']}. Nothing was merged; please check."
        for c in repo.rows(con, "SELECT brand_name FROM companies")
        if fuzz.WRatio(name.lower(), c["brand_name"].lower()) >= 90
    ]
    return repo.add_company(con, name, website=site, sector=pick.get("sector")), True, notes
