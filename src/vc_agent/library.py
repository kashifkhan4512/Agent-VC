"""The deal library: one row per company with its key figures, and an Excel export."""

from __future__ import annotations

import io
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .analysis import factcheck
from .analysis.facts import LABELS, Check, Facts, arithmetic_checks, fmt, usd_m
from .core import repo
from .ingest.layout import page_image

COLUMNS = (
    "round_size",
    "valuation_pre",
    "revenue",
    "growth",
    "ebitda_margin",
    "forecast_revenue",
    "customers",
    "headcount",
    "market_size",
)
COMPARE = (
    "one_liner",
    "sector",
    "location",
    "founded",
    "stage",
    "round_size",
    "valuation_pre",
    "valuation_post",
    "stake",
    "revenue",
    "growth",
    "run_rate",
    "arr",
    "forecast_revenue",
    "gross_margin",
    "ebitda_margin",
    "ebitda",
    "burn",
    "runway",
    "order_book",
    "customers",
    "reach",
    "headcount",
    "market_size",
    "founder_stake",
)


@dataclass
class Deal:
    row: sqlite3.Row
    f: Facts
    screen: sqlite3.Row | None
    facts: factcheck.Summary
    document: sqlite3.Row | None
    memo: dict = field(default_factory=dict)
    warm: str = ""
    reasons: list[str] = field(default_factory=list)

    @property
    def id(self) -> int:
        return self.row["id"]

    def cell(self, topic: str) -> str:
        return money(self.f, topic)

    def number(self, topic: str) -> float:
        """For sorting: money in USD million, everything else as it is. Missing sorts last."""
        row = self.f.by.get(topic)
        if row is None or row["value"] is None:
            return -1e12
        return usd_m(row) if row["unit"] in {"USD_M", "INR_CR"} else row["value"]  # type: ignore[return-value]

    @property
    def alerts(self) -> int:
        return self.facts.off + self.facts.broken


def failed(f: Facts) -> list[Check]:
    return [c for c in arithmetic_checks(f) if not c.ok]


def money(f: Facts, topic: str) -> str:
    row = f.by.get(topic)
    return shown(row) if row is not None else ""


def shown(row: sqlite3.Row) -> str:
    """The figure in the short form people write on a deal list, in the deck's own currency."""
    if row["value"] is None:
        return row["statement"]
    note = row["statement"] or ""
    if note.startswith("AED "):  # show what the deck shows
        return note.split(",")[0]
    if note.startswith("range "):
        return note.removeprefix("range ").removesuffix(", middle used").replace("Crore", "Cr").replace("crore", "Cr")
    if row["unit"] == "INR_CR":  # the short form people write on a deal list
        v = row["value"]
        return f"₹{v * 100:,.4g} L" if abs(v) < 1 else f"₹{v:,.2f}".rstrip("0").rstrip(".") + " Cr"
    return fmt(row["value"], row["unit"])


def deals(con: sqlite3.Connection, archived: bool = False) -> list[Deal]:
    rows = repo.rows(
        con,
        "SELECT * FROM companies WHERE id NOT IN (SELECT company_id FROM holdings) AND archived=? AND id IN (SELECT company_id FROM screens)",
        (int(archived),),
    )
    order = {"TAKE_MEETING": 0, "TRACK": 1, "PASS": 2}
    out = [deal(con, r["id"]) for r in rows]
    return sorted(
        out,
        key=lambda d: (
            order.get(d.screen["recommendation"], 3) if d.screen else 3,
            -(d.screen["score_low"] + d.screen["score_high"]) if d.screen else 0,
        ),
    )


def deal(con: sqlite3.Connection, company_id: int) -> Deal:
    f = Facts(con, company_id)
    s = repo.one(con, "SELECT * FROM screens WHERE company_id=? ORDER BY id DESC LIMIT 1", (company_id,))
    doc = repo.one(
        con,
        "SELECT d.id, d.filename, json_array_length(d.pages_json) AS pages, s.retrieved_at FROM documents d JOIN sources s ON s.id=d.source_id "
        "WHERE d.company_id=? AND s.kind='deck' ORDER BY d.id DESC LIMIT 1",
        (company_id,),
    )
    memo = repo.one(con, "SELECT decision_json FROM memos WHERE company_id=? ORDER BY id DESC LIMIT 1", (company_id,))
    warm = repo.one(
        con, "SELECT referrer FROM inbox_items WHERE company_id=? AND referrer IS NOT NULL LIMIT 1", (company_id,)
    )
    return Deal(
        f.company,
        f,
        s,
        factcheck.summary(con, company_id, f),
        doc,
        json.loads(memo["decision_json"]) if memo else {},
        warm["referrer"] if warm else "",
        json.loads(s["reasons_json"]) if s else [],
    )


def similar(con: sqlite3.Connection, company_id: int) -> list[Deal]:
    """Other deals in the same sector."""
    rows = repo.rows(
        con,
        "SELECT b.id FROM companies a JOIN companies b ON b.sector = a.sector AND b.id <> a.id "
        "WHERE a.id=? AND b.archived=0 AND b.id IN (SELECT company_id FROM screens) ORDER BY b.id DESC LIMIT 4",
        (company_id,),
    )
    return [deal(con, r["id"]) for r in rows]


def slide(con: sqlite3.Connection, document_id: int, page: int, width: int, folder: Path) -> Path | None:
    """A picture of one slide, or None when the file is not a PDF."""
    d = repo.one(
        con, "SELECT d.*, s.locator FROM documents d JOIN sources s ON s.id=d.source_id WHERE d.id=?", (document_id,)
    )
    if d is None or not d["filename"].lower().endswith(".pdf") or not Path(d["locator"]).exists():
        return None
    if not 1 <= page <= len(json.loads(d["pages_json"])):
        return None
    return page_image(Path(d["locator"]), page, width, folder / "slides" / f"{d['sha256'][:16]}-{page}-{width}.jpg")


def export(con: sqlite3.Connection) -> bytes:
    """Every deal on one sheet and every fact on another, each with its page and exact words."""
    import xlsxwriter

    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    head = book.add_format(
        {"bold": True, "bg_color": "#1240E0", "font_color": "white", "text_wrap": True, "valign": "top"}
    )
    wrap = book.add_format({"text_wrap": True, "valign": "top"})
    all_deals = deals(con)
    sheet = book.add_worksheet("Deals")
    titles = [
        "Company",
        "Recommendation",
        "Score low",
        "Score high",
        "Stage",
        *[LABELS[t] for t in COMPARE],
        "Claims far from sources",
        "Deck disagrees with itself",
        "Main reason",
    ]
    for c, t in enumerate(titles):
        sheet.write(0, c, t, head)
    for r, d in enumerate(all_deals, 1):
        s = d.screen
        values = [
            d.row["brand_name"],
            s["recommendation"].replace("_", " ").capitalize() if s else "",
            s["score_low"] if s else "",
            s["score_high"] if s else "",
            d.row["stage"].capitalize(),
            *[d.cell(t) for t in COMPARE],
            d.facts.off,
            d.facts.broken,
            d.reasons[0] if d.reasons else "",
        ]
        for c, v in enumerate(values):
            sheet.write(r, c, v, wrap)
    sheet.freeze_panes(1, 1)
    sheet.set_column(0, 0, 26)
    sheet.set_column(1, len(titles), 17)
    sheet.set_column(5, 5, 50)
    sheet.set_column(len(titles) - 1, len(titles) - 1, 60)
    if all_deals:
        sheet.autofilter(0, 0, len(all_deals), len(titles) - 1)
    facts = book.add_worksheet("Every fact")
    for c, t in enumerate(["Company", "Fact", "Value", "Period", "Status", "Source", "Page", "Exact words"]):
        facts.write(0, c, t, head)
    r = 1
    for d in all_deals:
        for x in d.f.all:
            shown = fmt(x["value"], x["unit"]) if x["value"] is not None else x["statement"]
            for c, v in enumerate(
                [
                    d.row["brand_name"],
                    LABELS.get(x["topic"], x["topic"]),
                    shown,
                    x["period"] or "",
                    x["status"],
                    x["source_title"],
                    x["location"],
                    x["excerpt"],
                ]
            ):
                facts.write(r, c, v or "", wrap)
            r += 1
    facts.freeze_panes(1, 0)
    for c, w in enumerate((24, 24, 40, 12, 16, 28, 10, 70)):
        facts.set_column(c, c, w)
    book.close()
    return buffer.getvalue()
