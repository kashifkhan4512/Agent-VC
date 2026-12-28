"""Finds statements about the outside world in a deck: market sizes, growth rates and public counts.

These can be checked against public sources, unlike the company's own figures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .figures import ASK, COMPARE, CUR, NUM, RANGE, VALUE, _middle, convert
from .layout import PageLayout, Para

AMOUNT = re.compile(
    rf"(?<![A-Za-z0-9.])(?P<cur>{CUR})?\s?(?P<num>{NUM})\s?(?P<suf>lakh\s+cr(?:ore)?s?|l\s+cr|crores?|cr|lakhs?|l|million|mn|m|billion|bn|b)\b\+?",
    re.I,
)
CAGR = re.compile(r"[~≈]?\s?(\d{1,3}(?:\.\d+)?)\s?%\+?\s*CAGR|CAGR\D{0,12}(\d{1,3}(?:\.\d+)?)\s?%", re.I)
YEAR = re.compile(r"\b(?:FY\s?'?(\d{2})(?:\s?[-–]\s?(\d{2}))?|(20[1-4]\d)(?:\s?[-–]\s?(\d{2})\b)?)\b", re.I)
NOUN = re.compile(
    r"students?|teachers?|schools?|gamers?|viewers?|players?|farmers?|households?|users|people|population|patients?|vehicles|smes?|msmes?|"
    r"tourists|visitors|millionaires|companies|stores|retailers|athletes|audience",
    re.I,
)
WORLD = re.compile(
    r"market|\btam\b|\bsam\b|industry|sector|budget|exports?|spend|cagr|population|enrolled|registered|gamers|viewers|audience|worldwide|global",
    re.I,
)
OWN = re.compile(
    r"\brevenue|valuation|market cap|listed|raise|ask\b|ebitda|order book|run-?rate|our bottom-up|obtainable|\bsom\b|\bsam\b|serviceable|"
    r"prize|per team|followers|viewership|views\b|viewers by|estimate:|talent pool",
    re.I,
)
NOISE = re.compile(
    rf"(?:global|india|worldwide|tam|sam|som|[~≈]?\s?[\d.]+\s?%\*?\+?(?:\s?cagr\*?)?|[~≈]?(?:{CUR})?\s?(?:{NUM})\s?\w{{0,3}}[*+]?|\W*)",
    re.I,
)
PLACE = [
    ("India", r"\bindia(?:n|'s|’s)?\b"),
    ("UAE", r"\buae\b|dubai|emirates"),
    ("Global", r"global(?:ly)?|world(?:wide)?|on earth"),
]


@dataclass(frozen=True)
class MarketClaim:
    subject: str
    place: str
    value: float
    unit: str  # USD_M, INR_CR, COUNT or CAGR
    year: int | None
    excerpt: str
    page: int
    shown: str
    cagr_stated: float | None = None
    cagr_implied: float | None = None


def extract_market_claims(layouts: list[PageLayout]) -> list[MarketClaim]:
    out: list[MarketClaim] = []
    for number, page in enumerate(layouts, 1):
        title = page.title()
        if ASK.search(title) or (COMPARE.search(title) and not re.search(r"market", title, re.I)):
            continue
        for para in page.paras:
            out += _from(para, page, title, number)
    seen: dict[tuple, MarketClaim] = {}
    for c in out:
        seen.setdefault((c.unit, round(c.value, 3), c.place, c.year), c)
    return list(seen.values())[:40]


def _from(para: Para, page: PageLayout, title: str, number: int) -> list[MarketClaim]:
    if len(para.text) > 420:
        return []
    alone = bool(VALUE.match(para.text)) or bool(
        re.fullmatch(rf"[~≈]?\s?(?:{CUR})?\s?(?:{NUM})\s?\w{{0,3}}\s?\w{{0,2}}[*+]?", para.text)
    )
    around = (
        _labels(para, page) if alone else [p for p in _labels(para, page) if len(p.text) < 90 and p.cy > para.cy][:1]
    )
    context = " · ".join([para.text, *(p.text for p in around)])
    pieces = [t for p in ([] if alone else [para]) + around for t in re.split(r"\s·\s", p.text)]
    pieces = [t for t in pieces if not NOISE.fullmatch(t.strip())] or ([] if CAGR.search(para.text) else [title])
    subject = re.sub(r"\s+", " ", " · ".join(dict.fromkeys(pieces)))[:220]
    if (
        not subject
        or OWN.search(context)
        or (not WORLD.search(context) and not NOUN.search(context) and not WORLD.search(title))
    ):
        return []
    column = [
        w
        for w in page.paras
        if NOISE.fullmatch(w.text.strip()) and abs(w.x0 - para.x0) < 0.03 and 0 < para.cy - w.cy < 0.09
    ]
    column.sort(key=lambda w: para.cy - w.cy)
    place = next((n for w in column for n, rx in PLACE if re.search(rx, w.text, re.I)), None)
    place = place or next(
        (n for n, rx in PLACE if re.search(rx, " ".join(p.text for p in around[:2]) if alone else para.text, re.I)),
        None,
    )
    place = place or next((n for n, rx in PLACE if re.search(rx, f"{context} {title}", re.I)), "")
    lines = [*para.lines[:4], *(ln for p in around for ln in p.lines[:3])]
    text = RANGE.sub(_middle, para.text)
    found = []
    for m in AMOUNT.finditer(text):
        got = _size(m, context)
        if got is None:
            continue
        year = (
            _year(text[m.end() : m.end() + 14])
            or _year(text[max(0, m.start() - 16) : m.start()])
            or _year(context)
            or _year(title)
        )
        found.append(MarketClaim(subject, place, got[0], got[1], year, "\n".join(lines), number, m[0].strip()))
    for m in CAGR.finditer(text):
        found.append(
            MarketClaim(
                subject, place, float(m[1] or m[2]), "CAGR", _year(context), "\n".join(lines), number, m[0].strip()
            )
        )
    # "$7.46B (2025) to $11.35B (2032), 6.2% CAGR" can be checked against itself
    money = [c for c in found if c.unit in {"USD_M", "INR_CR"}]
    rate = CAGR.search(context)
    if (
        rate
        and len(money) == 2
        and money[0].unit == money[1].unit
        and money[0].year
        and (money[1].year or 0) > money[0].year
    ):
        implied = ((money[1].value / money[0].value) ** (1 / (money[1].year - money[0].year)) - 1) * 100
        found[found.index(money[1])] = replace(
            money[1], cagr_stated=float(rate[1] or rate[2]), cagr_implied=round(implied, 1)
        )
    return found


def _size(m: re.Match, context: str) -> tuple[float, str] | None:
    cur, suf = m["cur"] or "", re.sub(r"\s+", " ", m["suf"].lower())
    number = float(m["num"].replace(",", ""))
    if cur:
        if suf in {"l cr"} or suf.startswith("lakh cr"):
            return number * 1e5, "INR_CR"
        got = convert(m["num"], cur, suf, "money")
        if got is None or got[0] < (20 if got[1] == "USD_M" else 500):
            return None
        return got
    if not NOUN.search(context):
        return None
    scale = 1e7 if suf.startswith("cr") else 1e5 if suf.startswith("l") else 1e9 if suf[0] == "b" else 1e6
    return (number * scale, "COUNT") if number * scale >= 1e5 else None


def _year(text: str) -> int | None:
    m = YEAR.search(text)
    if not m:
        return None
    return (2000 + int(m[4]) if m[4] else int(m[3])) if m[3] else 2000 + int(m[2] or m[1])


def _labels(v: Para, page: PageLayout) -> list[Para]:
    """Words next to a number: under it, over it, to its right, and the heading of its row."""
    near, row = [], []
    for w in page.paras:
        if w is v or VALUE.match(w.text) or not re.search(r"[A-Za-z]{2}", w.text):
            continue
        overlap = min(v.x1, w.x1) - max(v.x0, w.x0)
        gap = w.y0 - v.y1 if w.cy > v.cy else v.y0 - w.y1
        if (overlap > 0 or abs(v.x0 - w.x0) < 0.015) and -0.5 * v.h < gap < 3.2 * v.h + 0.02:
            near.append((max(gap, 0), w))
        elif NOISE.fullmatch(w.text.strip()):
            continue
        elif abs(w.cy - v.cy) < (0.06 if CAGR.search(v.text) else 0.045) and (
            0 < v.x0 - w.x1 < 0.22 or 0 < w.x0 - v.x1 < 0.12
        ):
            row.append((abs(v.x0 - w.x1) if w.x1 < v.x0 else 1 + w.x0 - v.x1, w))  # the row's heading is on the left
    near.sort(key=lambda x: x[0])
    row.sort(key=lambda x: x[0])
    return [w for _, w in near[:3]] + [w for d, w in row[:3] if len(w.text) < 160 and (d < 1 or row[0][0] >= 1)]
