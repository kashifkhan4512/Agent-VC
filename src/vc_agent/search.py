"""One search over every deck, fact, figure and note. Results carry the exact place, so a click lands on it.

Runs on SQLite's full-text index. Everyday words are widened with investor words, small typing mistakes are corrected
from the words that really occur, and "revenue over 10 crore" becomes a filter across all deals.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from html import escape, unescape

from rapidfuzz import fuzz, process

from . import library
from .analysis.facts import INR_PER_USD, LABELS, Facts, usd_m
from .core import repo

SAME = [
    ("revenue", "sales", "turnover", "income"),
    ("profit", "ebitda", "margin", "earnings"),
    ("price", "valuation", "pre-money"),
    ("raise", "raising", "round", "funding", "ask", "investment"),
    ("customer", "client", "buyer", "user"),
    ("competitor", "competition", "rival", "peer"),
    ("founder", "team", "leadership", "ceo", "cto", "coo"),
    ("market", "tam", "opportunity", "industry"),
    ("growth", "cagr", "yoy"),
    ("order", "orders", "contract", "pipeline"),
    ("patent", "ip", "intellectual property", "trademark"),
    ("certification", "certified", "approval", "licence", "license", "iso"),
    ("exit", "ipo", "acquisition"),
    ("burn", "runway", "cash"),
    ("retention", "churn", "repeat"),
    ("award", "recognition", "winner"),
    ("export", "exports", "international", "global"),
    ("drone", "uav", "uas", "unmanned"),
    ("school", "education", "teacher", "student"),
]
QUESTION = set(
    "a an the is are was were do does did of in on at to for from by with and or what which who whom whose how when where why show me find list all any "
    "deck decks slide slides company companies deal deals startup startups about tell have has that this their they it its there can i we you please".split()
)
TOPIC_WORDS = {
    "revenue": r"revenue|sales|turnover",
    "valuation_pre": r"valuation|pre-?money|price|priced|valued",
    "round_size": r"rais(?:e|ing)|round|ask(?:ing)?|funding",
    "ebitda_margin": r"ebitda margin|margins?|profitab\w+|profit",
    "growth": r"growth|growing|cagr",
    "gross_margin": r"gross margin",
    "order_book": r"order book|orders",
    "runway": r"runway",
    "headcount": r"headcount|employees|people|team size",
    "customers": r"customers|clients",
    "market_size": r"market size|tam",
    "founded": r"founded",
}
MORE, LESS = (
    r"over|above|more than|greater than|at least|>=?|exceed(?:s|ing)?|beyond",
    r"under|below|less than|at most|<=?|up to|within|smaller than",
)
RULE = re.compile(
    rf"(?P<op>{MORE}|{LESS})\s*(?P<cur>₹|rs\.?|inr|\$|usd|aed)?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|percent|crores?|cr|lakhs?|l|million|mn|m|billion|bn|b|x|months?)?(?!\w)",
    re.I,
)


@dataclass
class Hit:
    kind: str  # slide, fact, note
    company_id: int
    company: str
    title: str
    html: str  # escaped text with <mark>
    link: str
    page: int | None = None
    document_id: int | None = None
    chunk_id: int | None = None
    box: tuple[float, float, float, float] | None = None
    score: float = 0.0


@dataclass
class Row:
    company_id: int
    company: str
    shown: str
    number: float
    page: int | None
    claim_id: int


@dataclass
class Found:
    query: str
    used: str = ""  # the spelling we searched for, when it was corrected
    hits: list[Hit] = field(default_factory=list)
    companies: list[sqlite3.Row] = field(default_factory=list)
    table: list[Row] = field(default_factory=list)  # one topic across all deals
    topic: str = ""
    rule: str = ""
    unknown: list[str] = field(default_factory=list)  # deals whose deck does not give the figure
    more: int = 0

    @property
    def groups(self) -> list[tuple[str, int, list[Hit]]]:
        out: dict[int, tuple[str, int, list[Hit]]] = {}
        for h in self.hits:
            out.setdefault(h.company_id, (h.company, h.company_id, []))[2].append(h)
        return list(out.values())


def run(con: sqlite3.Connection, query: str, company_id: int | None = None, limit: int = 60) -> Found:
    """Search. With `company_id`, only that deal."""
    q = " ".join(query.split())[:200]
    out = Found(q)
    if not q:
        return out
    if company_id is None:
        out.companies = _companies(con, q)
        _across(con, out)
    words = _words(q)
    if not words:
        return out
    fixed = _spelling(con, words)
    if fixed != words:
        out.used = " ".join(fixed)
    hits = _slides(con, fixed, company_id, limit + 1)
    hits += _facts(con, fixed, company_id) + _notes(con, fixed, company_id)
    if out.rule:  # "revenue over 10 crore": show places only from the deals that pass
        passing = {r.company_id for r in out.table}
        hits = [h for h in hits if h.company_id in passing]
    hits.sort(key=lambda h: -h.score)
    out.more = max(0, len(hits) - limit)
    out.hits = hits[:limit]
    return out


def suggest(con: sqlite3.Connection, query: str, company_id: int | None = None) -> list[dict]:
    """A short live list while typing."""
    f = run(con, query, company_id, 7)
    out = [
        {
            "kind": "Deal",
            "title": c["brand_name"],
            "html": escape((c["sector"] or "").capitalize()),
            "link": f"/company/{c['id']}/overview",
        }
        for c in f.companies[:3]
    ]
    if f.table:
        best = ", ".join(f"{r.company} {r.shown}" for r in f.table[:3])
        out.append({"kind": "Across deals", "title": f"{LABELS[f.topic]}{f.rule}", "html": escape(best), "link": ""})
    return out + [
        {
            "kind": {"slide": f"Slide {h.page}", "fact": "Fact", "note": "Note"}[h.kind],
            "title": h.company,
            "html": h.html,
            "link": h.link,
        }
        for h in f.hits
    ]


# Words -----------------------------------------------------------------------------
def _words(q: str) -> list[str]:
    q = RULE.sub(" ", q)
    found = re.findall(r'"[^"]+"|[\w₹$%.&+-]+', q.lower())
    out = [w.strip(".-+&") for w in found]
    return [w for w in out if w and (w.startswith('"') or (w not in QUESTION and len(w) > 1))][:10]


def _spelling(con: sqlite3.Connection, words: list[str]) -> list[str]:
    """Replace a word that occurs nowhere by the closest one that does."""
    out, vocabulary = [], None
    for w in words:
        plain = re.fullmatch(r"[a-z]{4,}", w)
        if (
            not plain
            or _wide(w)
            or repo.one(con, "SELECT 1 FROM chunk_index WHERE chunk_index MATCH ? LIMIT 1", (f'"{w}"*',))
        ):
            out.append(w)
            continue
        if vocabulary is None:
            text = " ".join(r["body"] for r in repo.rows(con, "SELECT body FROM chunks"))
            vocabulary = list({x for x in re.findall(r"[a-z]{4,}", text.lower())} | {x for g in SAME for x in g})
        near = process.extractOne(w, vocabulary, scorer=fuzz.ratio, score_cutoff=78)
        out.append(near[0] if near else w)
    return out


def _wide(word: str) -> list[str]:
    stem = word[:-1] if word.endswith("s") and len(word) > 4 else word
    return [x for g in SAME if word in g or stem in g for x in g if x != word]


def _match(words: list[str], every: bool) -> str:
    """An FTS5 query. Each word may be met by itself, its beginning, or a word that means the same."""
    parts = []
    for w in words:
        w = w.strip('"').replace('"', " ")
        options = [f'"{w}"' + ("*" if len(w) > 2 else "")] + ([f'"{x}"' for x in _wide(w)])
        parts.append("(" + " OR ".join(options) + ")")
    return (" AND " if every else " OR ").join(parts)


def mark(text: str, words: list[str], size: int = 240) -> str:
    """Escaped text around the first match, with every match in <mark>."""
    forms = {w.strip('"') for w in words} | {x for w in words for x in _wide(w)}
    stems = sorted(
        {re.escape(f[:-1] if len(f) > 5 and f[-1] in "sey" else f) for f in forms if f}, key=len, reverse=True
    )
    rx = re.compile(rf"(?<!\w)(?:{'|'.join(stems)})\w*", re.I) if stems else None
    flat = " ".join(text.split())
    first = rx.search(flat) if rx else None
    start = max(0, (first.start() if first else 0) - size // 3)
    if start:
        start = flat.find(" ", start) + 1
    piece = flat[start : start + size]
    if start + size < len(flat):
        piece = piece.rsplit(" ", 1)[0] + "..."
    safe, at = "", 0
    for m in rx.finditer(piece) if rx else []:
        safe += escape(piece[at : m.start()]) + f"<mark>{escape(m[0])}</mark>"
        at = m.end()
    return ("..." if start else "") + safe + escape(piece[at:])


def plain(marked: str) -> str:
    return unescape(re.sub(r"</?mark>", "", marked))


# Places ------------------------------------------------------------------------------
def _slides(con: sqlite3.Connection, words: list[str], company_id: int | None, limit: int) -> list[Hit]:
    sql = (
        "SELECT c.*, b.brand_name, bm25(chunk_index, 0.6, 1.0) AS rank FROM chunk_index JOIN chunks c ON c.id = chunk_index.rowid "
        "JOIN companies b ON b.id = c.company_id WHERE chunk_index MATCH ? AND (c.company_id = ? OR (? = 0 AND b.archived = 0)) "
        "ORDER BY rank LIMIT ?"
    )
    rows: list[sqlite3.Row] = []
    for every in (True, False):
        args = (_match(words, every), company_id or 0, company_id or 0, limit)
        rows = repo.rows(con, sql, args)
        if rows or len(words) == 1:
            break
    out = []
    for r in rows:
        exact = sum(w.strip('"') in r["body"].lower() for w in words)
        figure = 0.6 if re.search(r"\d", r["body"]) else 0
        box = (r["x0"], r["y0"], r["x1"], r["y1"]) if r["x0"] is not None else None
        out.append(
            Hit(
                "slide",
                r["company_id"],
                r["brand_name"],
                r["title"],
                mark(r["body"], words),
                f"/company/{r['company_id']}/slides?hit={r['id']}#s{r['document_id']}-{r['page']}",
                r["page"],
                r["document_id"],
                r["id"],
                box,
                -r["rank"] + 1.5 * exact + figure,
            )
        )
    return out


def _facts(con: sqlite3.Connection, words: list[str], company_id: int | None) -> list[Hit]:
    """Facts whose name or text holds every word."""
    out = []
    ids = [company_id] if company_id else [r["id"] for r in repo.rows(con, "SELECT id FROM companies WHERE archived=0")]
    for cid in ids:
        f = None
        for r in repo.claims(con, cid):
            text = f"{LABELS.get(r['topic'], r['topic'])} {r['statement'] if r['value'] is None else ''} {r['period'] or ''}".lower()
            if all(any(x in text for x in (w.strip('"'), *_wide(w))) for w in words):
                f = f or Facts(con, cid)
                if (
                    r["value"] is not None
                    and r["id"] != (f.cid(r["topic"]) or 0)
                    and r["topic"] not in {"revenue", "forecast_revenue"}
                ):
                    continue
                when = f", {r['period']}" if (r["period"] or "not stated") != "not stated" else ""
                body = library.shown(r) if r["value"] is not None else mark(r["statement"], words, 180)
                out.append(
                    Hit(
                        "fact",
                        cid,
                        f.company["brand_name"],
                        LABELS.get(r["topic"], r["topic"]) + when,
                        escape(body) if r["value"] is not None else body,
                        f"/company/{cid}/evidence#c{r['id']}",
                        score=9 if r["value"] is not None else 5,
                    )
                )
    return out


def _notes(con: sqlite3.Connection, words: list[str], company_id: int | None) -> list[Hit]:
    rows = repo.rows(con, "SELECT n.*, c.brand_name FROM notes n JOIN companies c ON c.id=n.company_id")
    return [
        Hit(
            "note",
            r["company_id"],
            r["brand_name"],
            f"Note by {r['person']}",
            mark(r["body"], words),
            f"/company/{r['company_id']}/overview#decide",
            score=6,
        )
        for r in rows
        if (company_id is None or r["company_id"] == company_id)
        and all(w.strip('"') in r["body"].lower() for w in words)
    ]


def _companies(con: sqlite3.Connection, q: str) -> list[sqlite3.Row]:
    low = q.lower()
    rows = repo.rows(con, "SELECT * FROM companies ORDER BY starred DESC, brand_name")
    hits = [
        r
        for r in rows
        if low in r["brand_name"].lower() or r["brand_name"].lower() in low or low == (r["sector"] or "").lower()
    ]
    return hits or [r for r in rows if len(low) > 3 and fuzz.partial_ratio(low, r["brand_name"].lower()) > 86][:3]


def _across(con: sqlite3.Connection, out: Found) -> None:
    """One figure for every deal, filtered when the query sets a limit."""
    low = out.query.lower()
    rule = RULE.search(low)
    asked = [t for t, rx in TOPIC_WORDS.items() if re.search(rf"(?<!\w)(?:{rx})(?!\w)", low)]
    if "gross_margin" in asked:
        asked = ["gross_margin"]
    if not asked or (
        not rule and not re.search(r"which|who|compare|all|list|every|highest|lowest|most|least|biggest|smallest", low)
    ):
        return
    topic = asked[0]
    limit = _limit(rule, topic) if rule else None
    above = bool(rule and re.fullmatch(MORE, rule["op"], re.I))
    rows = []
    for c in repo.rows(
        con, "SELECT id FROM companies WHERE archived=0 AND id NOT IN (SELECT company_id FROM holdings)"
    ):
        f = Facts(con, c["id"])
        r = f.by.get(topic)
        if r is None or r["value"] is None:
            out.unknown.append(f.company["brand_name"])
            continue
        money = r["unit"] in {"USD_M", "INR_CR"}
        number = float(usd_m(r) or 0) if money else float(r["value"])
        if limit is not None and (number < limit if above else number > limit):
            continue
        m = re.fullmatch(r"page (\d+)", r["location"] or "")
        rows.append(Row(c["id"], f.company["brand_name"], library.shown(r), number, int(m[1]) if m else None, r["id"]))
    rows.sort(
        key=lambda r: r.number,
        reverse=not re.search(r"lowest|least|smallest|cheapest", low) and not (rule and not above),
    )
    out.table, out.topic = rows, topic
    out.rule = f" {rule[0].strip()}" if rule else ""


def _limit(m: re.Match, topic: str) -> float | None:
    """The number in the query, in the unit used for comparing: USD million for money."""
    n, unit, cur = float(m["num"].replace(",", "")), (m["unit"] or "").lower(), (m["cur"] or "").lower()
    if topic not in {"revenue", "valuation_pre", "round_size", "order_book", "market_size"}:
        return n
    if unit.startswith("cr"):
        return n * 10 / INR_PER_USD
    if unit.startswith("l"):
        return n / 10 / INR_PER_USD
    size = {"b": 1000.0, "m": 1.0}.get(unit[:1])
    if size:
        return n * size / (3.6725 if cur == "aed" else 1)
    return n if cur in {"$", "usd"} else n * 10 / INR_PER_USD  # a bare number in India means crore


# Finding a fact's place on its slide ---------------------------------------------------
def places(con: sqlite3.Connection, company_id: int) -> dict[tuple[int, int], list[sqlite3.Row]]:
    out: dict[tuple[int, int], list[sqlite3.Row]] = {}
    for r in repo.rows(con, "SELECT * FROM chunks WHERE company_id=? AND x0 IS NOT NULL", (company_id,)):
        out.setdefault((r["document_id"], r["page"]), []).append(r)
    return out


def spot(blocks: list[sqlite3.Row], excerpt: str) -> str:
    """The box around the words a fact came from, as "x0,y0,x1,y1", or an empty string."""
    lines = [" ".join(x.split()).lower() for x in (excerpt or "").splitlines() if x.strip()]
    hits = [b for b in blocks if any(ln in " ".join(b["body"].split()).lower() for ln in lines)]
    if not hits:
        return ""
    first = next((b for b in hits if lines[0] in " ".join(b["body"].split()).lower()), hits[0])
    near = [b for b in hits if abs(b["y0"] - first["y0"]) < 0.3 and abs(b["x0"] - first["x0"]) < 0.4]
    box = (
        min(b["x0"] for b in near),
        min(b["y0"] for b in near),
        max(b["x1"] for b in near),
        max(b["y1"] for b in near),
    )
    return ",".join(f"{v:.4f}" for v in box)
