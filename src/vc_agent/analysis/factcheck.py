"""Compares what a deck says about the outside world with public sources, and with its own arithmetic.

Nothing here goes online. Sources come from config/benchmarks.yaml, the investor, or the research agent in
Claude Code, which only ever sees the public questions printed by `vc facts todo`.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from statistics import median
from typing import Any
from urllib.parse import urlparse

import yaml

from ..core import repo
from ..core.config import CONFIG_DIR
from .facts import INR_PER_USD, Facts, arithmetic_checks

CLOSE, FAR = 15.0, 50.0  # percent
VERDICTS = {
    "IN_LINE": "In line with sources",
    "CLOSE": "Close to sources",
    "DIFFERS": "Differs from sources",
    "FAR_OFF": "Far from sources",
    "UNCHECKED": "No source yet",
}


@dataclass(frozen=True)
class Benchmark:
    subject: str
    place: str
    year: int | None
    value: float
    unit: str
    publisher: str
    url: str
    note: str
    checked_on: str
    added_by: str


@dataclass
class Checked:
    claim: sqlite3.Row
    sources: list[Benchmark]
    verdict: str
    low: float | None = None
    high: float | None = None
    middle: float | None = None
    gap: float | None = None  # percent, deck against the middle of the sources
    notes: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _shipped() -> tuple[str, list[dict[str, Any]]]:
    raw = yaml.safe_load((CONFIG_DIR / "benchmarks.yaml").read_text(encoding="utf-8"))
    return raw["checked_on"], raw["sets"]


def check(con: sqlite3.Connection, company_id: int) -> list[Checked]:
    """Every market claim of a company, worst first."""
    rows = repo.rows(
        con, "SELECT * FROM market_claims WHERE company_id=? AND hidden=0 ORDER BY page, id", (company_id,)
    )
    added = repo.rows(con, "SELECT * FROM benchmarks")
    out = [_judge(r, _sources(r, added)) for r in rows]
    order = {"FAR_OFF": 0, "DIFFERS": 1, "CLOSE": 2, "IN_LINE": 3, "UNCHECKED": 4}
    return sorted(out, key=lambda c: (order[c.verdict], -abs(c.gap or 0), c.claim["page"]))


def _sources(claim: sqlite3.Row, added: list[sqlite3.Row]) -> list[Benchmark]:
    text = f"{claim['subject']} {claim['excerpt']}".lower()
    found: list[Benchmark] = []
    checked_on, sets = _shipped()
    for s in sets:
        if not _fits(text, s["must"], s.get("must_not") or [], s["place"], claim):
            continue
        low, high = s.get("range") or (0, float("inf"))
        if not low <= claim["value"] <= high:
            continue
        for f in s["figures"]:
            unit = next(u for u in ("usd_m", "inr_cr", "count", "cagr") if u in f)
            b = Benchmark(
                s["subject"],
                s["place"],
                f.get("year"),
                float(f[unit]),
                unit.upper(),
                f["publisher"],
                f["url"],
                f.get("note", ""),
                checked_on,
                "Shipped with the app",
            )
            if _comparable(claim, b):
                found.append(b)
    for r in added:
        must = [x for x in r["must"].split(";") if x]
        direct = r["market_claim_id"] == claim["id"]
        if direct or (must and _fits(text, must, [x for x in r["must_not"].split(";") if x], r["place"], claim)):
            b = Benchmark(
                *(
                    r[k]
                    for k in (
                        "subject",
                        "place",
                        "year",
                        "value",
                        "unit",
                        "publisher",
                        "url",
                        "note",
                        "checked_on",
                        "added_by",
                    )
                )
            )
            if direct or _comparable(claim, b):
                found.append(b)
    return found


def _fits(text: str, must: list[str], must_not: list[str], place: str, claim: sqlite3.Row) -> bool:
    return (
        (claim["place"] or place) == place
        and all(re.search(rf"\b(?:{m})", text, re.I) for m in must)
        and not any(re.search(rf"\b(?:{m})", text, re.I) for m in must_not)
    )


def _comparable(claim: sqlite3.Row, b: Benchmark) -> bool:
    money = {"USD_M", "INR_CR"}
    if claim["unit"] != b.unit and not {claim["unit"], b.unit} <= money:
        return False
    if b.unit == "COUNT" and not 0.2 <= claim["value"] / b.value <= 5:
        return False  # a different thing is being counted
    if b.unit == "CAGR" or b.year is None or claim["year"] is None:
        return b.unit == "CAGR" or claim["year"] is not None or b.year is None or b.year <= date.today().year
    return abs(claim["year"] - b.year) <= 1


def _in_unit(b: Benchmark, unit: str) -> float:
    if b.unit == unit or unit in {"COUNT", "CAGR"}:
        return b.value
    return b.value * INR_PER_USD / 10 if unit == "INR_CR" else b.value * 10 / INR_PER_USD


def _judge(claim: sqlite3.Row, sources: list[Benchmark]) -> Checked:
    notes = []
    if claim["cagr_implied"] is not None and abs(claim["cagr_implied"] - claim["cagr_stated"]) > 1.5:
        notes.append(
            f"The deck's own start and end values give {claim['cagr_implied']:.1f}% a year, not {claim['cagr_stated']:g}%."
        )
    if not sources:
        return Checked(claim, [], "UNCHECKED", notes=notes)
    values = [_in_unit(b, claim["unit"]) for b in sources]
    low, high, middle, value = min(values), max(values), median(values), claim["value"]
    named = [b for b in sources if _cited(claim["excerpt"], b.publisher)]
    if named:
        theirs = [_in_unit(b, claim["unit"]) for b in named]
        nearest = min(theirs, key=lambda v: abs(v - value))
        off = (value / nearest - 1) * 100
        middle = nearest
        if abs(off) > CLOSE:
            notes.append(
                f"The deck names {named[0].publisher} as its source, but that source says {_plain(nearest, claim['unit'])}."
            )
        else:
            notes.append(f"Matches the source the deck names, {named[0].publisher}.")
            others = [v for v in values if abs(v / nearest - 1) > 0.25]
            if others:
                notes.append(f"Other firms differ: {', '.join(_plain(v, claim['unit']) for v in sorted(others))}.")
    years = {b.year for b in sources if b.year}
    if claim["year"] and years and claim["year"] not in years:
        notes.append(
            f"The sources are for {', '.join(map(str, sorted(years)))}; the deck's figure is for {claim['year']}."
        )
    gap = (value / middle - 1) * 100 if middle else None
    edge = 0.0 if low <= value <= high else min(abs(value / low - 1), abs(value / high - 1)) * 100
    if named and notes and "but that source" in " ".join(notes):
        edge = abs(gap or 0)
    verdict = "IN_LINE" if edge <= 3 else "CLOSE" if edge <= CLOSE else "DIFFERS" if edge <= FAR else "FAR_OFF"
    if not edge and not named and abs(gap or 0) > CLOSE:
        notes.append("The figure is inside the range of the sources, though not near the middle of it.")
    if high > 2 * low and not named:
        notes.append(
            f"The sources disagree widely, from {_plain(low, claim['unit'])} to {_plain(high, claim['unit'])}."
        )
    return Checked(claim, sources, verdict, low, high, middle, gap, notes)


def _cited(text: str, publisher: str) -> bool:
    name = re.sub(r"\s*\(.*", "", publisher).lower().replace(" ", "")
    return name in re.sub(r"\s+", "", text.lower())


def _plain(value: float, unit: str) -> str:
    if unit == "CAGR":
        return f"{value:g}% a year"
    if unit == "USD_M":
        return f"${value / 1000:,.2f} billion" if value >= 1000 else f"${value:,.0f} million"
    if unit == "INR_CR":
        return f"INR {value / 1e5:,.2f} lakh crore" if value >= 1e5 else f"INR {value:,.0f} crore"
    return (
        f"{value / 1e7:,.2f} crore" if value >= 1e7 else f"{value / 1e5:,.2f} lakh" if value >= 1e5 else f"{value:,.0f}"
    )


plain = _plain


@dataclass(frozen=True)
class Summary:
    checked: int
    off: int  # differs or far off
    open: int
    broken: int  # the deck disagrees with itself


def summary(con: sqlite3.Connection, company_id: int, f: Facts | None = None) -> Summary:
    rows = check(con, company_id)
    own = [c for c in arithmetic_checks(f or Facts(con, company_id)) if not c.ok]
    twice = repo.one(
        con, "SELECT count(*) AS n FROM conflicts WHERE company_id=? AND reason LIKE 'the same deck%'", (company_id,)
    )
    return Summary(
        sum(c.verdict != "UNCHECKED" for c in rows),
        sum(c.verdict in {"DIFFERS", "FAR_OFF"} for c in rows),
        sum(c.verdict == "UNCHECKED" for c in rows),
        len(own) + (1 if twice and twice["n"] else 0),
    )


def question(claim: sqlite3.Row, company: str = "") -> str:
    """The claim as a public research question. It never holds the company's name or its own figures."""
    text = re.sub(r"[$₹]\S*|\bUS\$?\S*|\d[\d.,]*\s?(?:B|Bn|Mn|Cr|L)\b\S*|[→·+~≈]", " ", claim["subject"])
    for word in company.split():
        text = re.sub(rf"\b{re.escape(word)}\S*", " ", text, flags=re.I) if len(word) > 2 else text
    text = " ".join(re.sub(r"\([^)]*\)|\bT?AM\b|TOTAL ADDRESSABLE MARKET", " ", text).split())[:110]
    kind = (
        "yearly growth rate"
        if claim["unit"] == "CAGR"
        else "number"
        if claim["unit"] == "COUNT"
        else "market size or amount"
    )
    return f"{claim['place'] or 'Worldwide'} {claim['year'] or ''}: {kind} for '{text}'".replace("  ", " ")


def add_benchmark(
    con: sqlite3.Connection,
    claim_id: int,
    value: float,
    unit: str,
    year: int | None,
    publisher: str,
    url: str,
    note: str,
    person: str,
) -> None:
    """Attach a public source to one claim."""
    claim = repo.one(con, "SELECT * FROM market_claims WHERE id=?", (claim_id,))
    if claim is None:
        raise repo.NotFoundError("that claim does not exist")
    if urlparse(url).scheme not in {"http", "https"} or not urlparse(url).netloc:
        raise ValueError("give the full web address of the source")
    if value <= 0 or not publisher.strip() or not person.strip():
        raise ValueError("a value, the publisher and your name are needed")
    if unit not in {"USD_M", "INR_CR", "COUNT", "CAGR"}:
        raise ValueError("unknown unit")
    if {unit, claim["unit"]} - {"USD_M", "INR_CR"} and unit != claim["unit"]:
        raise ValueError("the source must use the same kind of figure as the claim")
    with con:
        repo.insert(
            con,
            "benchmarks",
            {
                "market_claim_id": claim_id,
                "subject": claim["subject"][:120],
                "place": claim["place"] or "Global",
                "year": year,
                "value": value,
                "unit": unit,
                "publisher": publisher.strip()[:80],
                "url": url.strip(),
                "note": note.strip()[:300],
                "checked_on": date.today().isoformat(),
                "added_by": person.strip()[:60],
            },
        )
        repo.audit(con, person.strip()[:60], "benchmark_added", f"market_claim:{claim_id}")
