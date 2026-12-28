"""Keeps each slide's text and every figure on it, with the words that explain the figure."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import TypedDict

from .layout import PageLayout, Para, layout_of_text
from .market import _labels
from .parse import Document

NUMBER = re.compile(
    r"(?:(?:US)?\$|₹|(?<![A-Za-z])Rs\.?|INR|AED|USD)\s?\d[\d,.]*(?:\s?[-–]\s?\d[\d,.]*)?\s?(?:lakh crore|L Cr|lakhs?|crores?|cr|million|billion|mn|bn|[KLMB])?\+?(?:\s?bn)?(?!\w)(?:/\s?\w+)?"
    r"|(?<![A-Za-z\d.,])[~≈]?\d[\d,.]*(?:\s?[-–]\s?\d[\d,.]*)?\s?(?:%|x\b|(?:lakh|crore|cr|million|billion|mn|bn|months?|years?|yrs?|[KLMB])\b)\+?"
    r"|(?<![\d.,])\d{1,3}(?:,\d{2,3})+\+?|\d+\+",
    re.I,
)
ALONE = re.compile(
    r"\W*(?:up to|over|avg\.?)?\s*[~≈><+]?\s*[₹$]?\s?[A-Z$₹]{0,3}\s?\d[\d,.\s–-]*\s?(?:%|[A-Za-z]{0,8})[+*]?\W*", re.I
)
SKIP = re.compile(r"\+91|@|https?:|www\.|^\W*(?:19|20)\d\d\W*$|^\W*0?\d{1,2}\W*$")


class Figure(TypedDict):
    value: str
    label: str


def figures(page: PageLayout) -> list[Figure]:
    """A figure in its own box takes the nearest label; a figure inside a sentence keeps the sentence."""
    out: list[Figure] = []
    for p in page.paras:
        if not re.search(r"\d", p.text) or SKIP.search(p.text):
            continue
        if ALONE.fullmatch(p.text) and len(p.text) < 26:
            if re.match(r"[A-Za-z]{2}", p.text) and not NUMBER.match(p.text):
                continue  # "FC 26" is a name, not a figure
            label = " · ".join(dict.fromkeys(w.text for w in _labels(p, page)[:2]))[:160]
            if label or NUMBER.search(p.text):
                out.append({"value": p.text.strip(), "label": label})
            continue
        for line in _sentences(p):
            hits = [m[0].strip() for m in NUMBER.finditer(line)]
            if hits:
                out.append({"value": ", ".join(dict.fromkeys(hits))[:90], "label": line[:260]})
    seen: set[tuple[str, str]] = set()
    return [f for f in out if not ((k := (f["value"], f["label"])) in seen or seen.add(k))]


def _sentences(p: Para) -> list[str]:
    if len(p.text) <= 220:
        return [p.text]
    return [s.strip() for s in re.split(r"(?<=[.;!?])\s+(?=[A-Z₹$\d])", p.text) if s.strip()]


def chunks(page: PageLayout) -> list[Para]:
    """Blocks of a slide that belong together: a number with its label, a heading with its text, a card, a paragraph.

    Two pieces join when they share a column and nearly touch. A block stops at about 420 letters, so a result stays short.
    """
    out: list[Para] = []
    for p in sorted(page.paras, key=lambda p: (p.y0, p.x0)):
        if not re.search(r"[A-Za-z]{3}|\d", p.text):
            continue
        home = None
        for c in out:
            gap = p.y0 - c.y1
            shared = min(p.x1, c.x1) - max(p.x0, c.x0)
            aligned = abs(p.x0 - c.x0) < 0.012 or abs(p.cx - c.cx) < 0.02
            near = -0.004 < gap < max(0.013, 0.8 * min(p.size or p.h, c.size or c.h))
            small = shared > 0.5 * min(p.x1 - p.x0, c.x1 - c.x0)
            if near and aligned and small and len(c.text) + len(p.text) < 420:
                home = c
        if home is None:
            out.append(Para(p.text, p.x0, p.y0, p.x1, p.y1, list(p.lines), p.size))
            continue
        home.text = f"{home.text}\n{p.text}"
        home.x0, home.x1, home.y1 = min(home.x0, p.x0), max(home.x1, p.x1), max(home.y1, p.y1)
        home.size = p.size
    return out


def save(con: sqlite3.Connection, document_id: int, doc: Document) -> None:
    """Replace a document's slides and search chunks."""
    con.execute("DELETE FROM slides WHERE document_id=?", (document_id,))
    con.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
    company = con.execute("SELECT company_id FROM documents WHERE id=?", (document_id,)).fetchone()[0]
    for number, page in enumerate(doc.layouts or [layout_of_text(t) for t in doc.pages], 1):
        title = heading(page, number)
        con.execute(
            "INSERT INTO slides(document_id, page, title, body_json, figures_json, ratio) VALUES (?,?,?,'[]',?,?)",
            (document_id, number, title, json.dumps(figures(page)), float(page.ratio)),
        )
        if company is None:
            continue
        placed = bool(doc.layouts)
        con.executemany(
            "INSERT INTO chunks(document_id, company_id, page, title, body, x0, y0, x1, y1) VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (document_id, company, number, title, c.text)
                + (
                    tuple(float(v) for v in (c.x0, c.y0 / page.ratio, c.x1, c.y1 / page.ratio))
                    if placed
                    else (None,) * 4
                )
                for c in chunks(page)
            ],
        )


def heading(page: PageLayout, number: int) -> str:
    """The largest readable line near the top. Logos and slogans in tiny or broken type are passed over."""
    top = [p for p in page.paras if p.y0 < 0.32 * page.ratio and 4 <= len(p.text) <= 110 and _readable(p.text)]
    best = max(top, key=lambda p: p.size * min(len(p.text), 24), default=None)
    text = best.text if best else ""
    return (text.capitalize() if text.isupper() else text)[:110] or f"Slide {number}"


def _readable(text: str) -> bool:
    letters = sum(c.isascii() and c.isalpha() or c in " '’&-–—:,.?₹" for c in text)
    return (
        bool(re.search(r"[A-Za-z]{4}", text)) and not re.search(r"[\u2e80-\u9fff]", text) and letters >= 0.8 * len(text)
    )
