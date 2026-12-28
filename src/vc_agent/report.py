"""Puts one deal's analysis into plain sentences and chart-ready numbers for the report pages."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass

from . import library
from .analysis.facts import LABELS, Facts
from .core import repo
from .finance import inputs as deal_inputs
from .finance.deal_model import SCENARIOS

STORY = {"bear": "It goes badly", "base": "As planned", "bull": "Very well"}
ANSWER = {
    "INVEST": ("Looks good", "good"),
    "INVEST WITH CONDITIONS": ("Promising, but check it first", "care"),
    "PASS": ("Not at this price", "stop"),
    "PRICE NEEDED": ("Ask for the price", "care"),
    "NOT ENOUGH FACTS": ("Too early to say", "care"),
}


@dataclass
class Highlight:
    value: str
    label: str
    page: int


def money(crore: float) -> str:
    """Rupees the way people say them."""
    if abs(crore) >= 1000:
        return f"₹{crore:,.0f} Cr"
    if abs(crore) >= 1:
        return f"₹{crore:,.1f}".removesuffix(".0") + " Cr"
    return f"₹{crore * 100:,.0f} L"


def headline(decision: dict) -> tuple[str, str]:
    """The answer in everyday words, and its colour."""
    if decision["word"] == "PASS" and "exclusion" in decision["why"]:
        return "Not for us", "stop"
    return ANSWER.get(decision["word"], (decision["word"].capitalize(), "care"))


def in_plain_words(d: library.Deal, decision: dict, most: float | None) -> list[str]:
    """Four short sentences: what they want, how they do, whether the deck holds up, what we could earn."""
    f, name, out = d.f, d.row["brand_name"], []
    want, price = d.cell("round_size"), d.cell("valuation_pre")
    if want and price:
        out.append(f"{name} wants {want}. It says the company is worth {price} before that money goes in.")
    elif want:
        out.append(f"{name} wants {want}, but the deck does not say at what price.")
    else:
        out.append(f"The deck does not say how much money {name} wants" + ("." if price else " or at what price."))
    if d.cell("revenue"):
        row, (growth, _, _) = f.by["revenue"], f.growth()
        when = f" in {row['period']}" if row["period"] != "not stated" else ""
        rose = f", {abs(growth):.0f}% {'more' if growth >= 0 else 'less'} than before" if growth is not None else ""
        out.append(
            f"It reports sales of {d.cell('revenue')}{when}{rose}. Nobody outside has confirmed this yet."
            if row["status"] != "VERIFIED"
            else f"It had sales of {d.cell('revenue')}{when}{rose}, confirmed by an outside source."
        )
    else:
        out.append("The deck gives no past sales.")
    s = d.facts
    if s.off or s.broken:
        parts = (
            [f"{s.off} market {'claim is' if s.off == 1 else 'claims are'} far from outside sources"] if s.off else []
        ) + (
            [
                f"{s.broken} of its own numbers do not add up"
                if s.broken > 1
                else "one of its own numbers does not add up"
            ]
            if s.broken
            else []
        )
        out.append((" and ".join(parts)).capitalize() + ".")
    elif s.checked:
        out.append(
            "The one market claim we could check is close to outside sources."
            if s.checked == 1
            else f"The {s.checked} market claims we could check are close to outside sources."
        )
    gaps = decision.get("gaps", {})
    if "EXAMPLE" in gaps.values():
        out.append(
            f"We cannot work out a return until the founder gives the {join([LABELS[t].lower() for t in gaps])}."
        )
    elif gaps:
        out.append(f"On our assumptions, the most we could pay is {money(most or 0)} before the new money.")
    else:
        out.append(
            f"On our assumptions, ₹1 put in comes back as ₹{decision['moic_w']:.1f} on average. We need at least ₹{decision['hurdle']:.0f}."
        )
    return out


def join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def highlights(con: sqlite3.Connection, company_id: int, most: int = 8) -> list[Highlight]:
    """Short figures from the slides about progress, for decks that give little else."""
    out: list[Highlight] = []
    words = slide_words(con, company_id)
    for s in repo.rows(
        con,
        "SELECT s.* FROM slides s JOIN documents d ON d.id=s.document_id WHERE d.company_id=? ORDER BY s.page",
        (company_id,),
    ):
        text = s["title"] + " " + " ".join(words.get((s["document_id"], s["page"]), [])[:3])
        if not re.search(
            r"traction|achiev|milestone|growth vision|so far|progress|key numbers|at a glance", text, re.I
        ):
            continue
        for x in json.loads(s["figures_json"]):
            label = x["label"].split(" · ")[0]
            if len(x["value"]) <= 14 and 3 < len(label) < 60 and label != x["value"] and "Year" not in label:
                out.append(Highlight(x["value"], label.capitalize() if label.isupper() else label, s["page"]))
    return out[:most]


def slide_words(con: sqlite3.Connection, company_id: int) -> dict[tuple[int, int], list[str]]:
    out: dict[tuple[int, int], list[str]] = {}
    for r in repo.rows(con, "SELECT document_id, page, body FROM chunks WHERE company_id=? ORDER BY id", (company_id,)):
        out.setdefault((r["document_id"], r["page"]), []).append(r["body"])
    return out


def slides(con: sqlite3.Connection, company_id: int) -> list[dict]:
    """Every slide with its text and figures, in order."""
    words = slide_words(con, company_id)
    return [
        {
            "doc": r["document_id"],
            "pdf": r["filename"].lower().endswith(".pdf"),
            "file": r["filename"],
            "page": r["page"],
            "title": r["title"],
            "body": words.get((r["document_id"], r["page"]), []),
            "ratio": r["ratio"],
            "figures": json.loads(r["figures_json"]),
        }
        for r in repo.rows(
            con,
            "SELECT s.*, d.filename FROM slides s JOIN documents d ON d.id=s.document_id WHERE d.company_id=? ORDER BY s.document_id, s.page",
            (company_id,),
        )
    ]


def plan(f: Facts) -> list[float | None]:
    """The founder's plan in INR crore for model years 1 to 7, lined up after the last year of sales."""
    from .analysis.facts import crore

    rows = {
        r["period"]: crore(r)
        for r in reversed(f.many("forecast_revenue"))
        if re.fullmatch(r"FY\d{4}", r["period"] or "") and r["value"]
    }
    past = [p for p in f.series("revenue")]
    if not rows:
        return []
    first = int(max(past)[2:]) + 1 if past else int(min(rows)[2:])
    return [rows.get(f"FY{first + i}") for i in range(7)]


def missing_facts(rows: dict[str, sqlite3.Row]) -> list[dict]:
    """The blanks an investor can fill in, with the stand-in used until then."""
    b = {k: float(r["base"]) for k, r in rows.items()}
    values = {
        "round_size": b["round_usd"] * b["fx"] / 10,
        "valuation_pre": b["pre_usd"] * b["fx"] / 10,
        "revenue": b["cust0"] * b["arpc_lakh"] / 100,
    }
    key = {t: k for k, t in deal_inputs.GAP_KEYS.items()}
    return [
        {
            "topic": t,
            "label": LABELS[t],
            "used": money(values[t]),
            "why": re.sub(r"^[A-Z ]+, not from the deck: ", "", rows[key[t]]["source"]),
            "solved": kind == "SOLVED",
        }
        for t, kind in deal_inputs.gaps(rows).items()
    ]


__all__ = [
    "SCENARIOS",
    "STORY",
    "Highlight",
    "headline",
    "highlights",
    "in_plain_words",
    "missing_facts",
    "money",
    "plan",
    "slides",
]
