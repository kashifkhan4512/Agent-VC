"""Works out what each number on a slide means, using its position: boxes, tables, charts and sentences.

Every figure keeps the page and the exact words it came from. When a deck gives a figure twice, the clearest
statement is used and a different second value is kept, so the contradiction can be shown.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date

from .extract import AMOUNT, KEYWORDS, METRICS, PERIOD, Found, _pair, normalise, period_of
from .layout import PageLayout, Para

NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
CUR = r"₹|INR|Rs\.?|US\$|USD|\$|AED"
SUF = r"crores?|cr|lakhs?|lacs?|l|million|mn|m|mil|billion|bn|b|k|months?|years?|%|x"
VALUE = re.compile(
    rf"^(?:up\s?to\s*)?[~≈><\s]*(?P<cur>{CUR})?\s*[~≈]?(?P<num>{NUM})"
    rf"(?:\s*[–—-]\s*(?:{CUR})?\s*(?P<num2>{NUM}))?\s*(?P<suf>{SUF})?\s*\+?\*?$",
    re.I,
)
AXIS = re.compile(
    r"^(?:(?:FY\s?'?|CY\s?)?((?:20)?\d{2})(?:\s?[-–]\s?(\d{2}))?|(?:jan\s?[-–]\s?dec\s+)?(20\d{2}))\s*(E|P|F|A)?\s*(?:\(?(actual|est\.?|proj\.?)\)?)?$",
    re.I,
)
YEARS_AHEAD = re.compile(r"^year\s?(\d)$", re.I)
COMPARE = re.compile(r"compet|comparable|\bpeers?\b|landscape|benchmark|how we compare", re.I)
MARKET = re.compile(
    r"\btam\b|\bsam\b|addressable|market (?:size|depth|opportunity|value)|right market|why now|(?:esports|the) .*benchmarks",
    re.I,
)
ASK = re.compile(
    r"fund\s?rais|the ask\b|investment (?:ask|opportunity)|(?:proposed|current) round|we are raising", re.I
)
FUTURE = re.compile(r"project|forecast|outlook|vision|target|roadmap|plan\b", re.I)
HINT = re.compile(r"(?P<cur>₹|INR|AED|US\$|USD|\$)\s?(?P<suf>crores?|cr|lakhs?|million|mn|billion|bn|m|b)\b", re.I)
POINT = {"round_size", "valuation_pre", "valuation_post", "stake", "founder_stake", "runway", "customers", "headcount"}
RANGE = re.compile(
    rf"(?P<cur>(?:{CUR})\s?)?(?P<a>{NUM})\s?[–—-]\s?(?:{CUR})?\s?(?P<b>{NUM})(?=\s?(?:crores?|cr|lakhs?|million|mn|m|bn|b|%)(?![a-z]))",
    re.I,
)
BIG = {"revenue", "forecast_revenue"}
AED_PER_USD = 3.6725  # official peg since 1997


@dataclass(frozen=True)
class Candidate:
    found: Found
    score: float


def read_value(text: str, kind: str, hint: re.Match | None = None) -> tuple[float, str, str] | None:
    """One amount or range in a standard unit, plus how to describe it. The middle of a range is used."""
    m = VALUE.match(text.strip())
    if not m:
        return None
    cur, suf = m["cur"] or "", (m["suf"] or "").lower()
    if hint and kind == "money" and not suf:
        cur, suf = cur or hint["cur"], hint["suf"].lower()
    if kind == "months" and suf.startswith("year"):
        return None
    one = convert(m["num"], cur, suf, kind)
    if one is None or not m["num2"]:
        shown = f"AED {m['num']}M, converted at {AED_PER_USD}" if cur.upper() == "AED" and suf[:1] == "m" else ""
        return (*one, shown) if one else None
    two = convert(m["num2"], cur, suf, kind)
    if two is None or two[0] <= one[0]:
        return None
    return (one[0] + two[0]) / 2, one[1], f"range {text.strip()}, middle used"


def convert(num: str, cur: str, suf: str, kind: str) -> tuple[float, str] | None:
    """`normalise` plus the short forms found on slides: b for billion, l for lakh, mil, and dirhams."""
    suf = {"b": "bn", "l": "lakh", "mil": "mn"}.get(suf, suf)
    if cur.upper() == "AED" and kind == "money":
        got = normalise(num, "$", suf, kind)
        return (got[0] / AED_PER_USD, got[1]) if got else None
    return normalise(num, cur, suf, kind)


def actual_until(today: date) -> tuple[int, int]:
    """Last completed Indian financial year and last completed calendar year."""
    return today.year if today >= date(today.year, 4, 1) else today.year - 1, today.year - 1


def axis_year(text: str) -> tuple[int, bool, bool] | None:
    """(year, is a financial year, marked as an estimate). FY25-26 is the year that ends in 2026."""
    m = AXIS.match(re.sub(r"\s+", " ", text.strip()))
    if not m:
        return None
    fiscal = bool(re.match(r"\s*FY|.*\d\s?[-–]\s?\d{2}\b", text, re.I)) and not m[3]
    raw = m[2] or m[1] or m[3]
    if not fiscal and len(raw) == 2:
        return None
    year = int(raw) if len(raw) == 4 else 2000 + int(raw)
    if not 2010 <= year <= 2045:
        return None
    marked = (m[4] or "").upper() in {"E", "P", "F"} or bool(re.match(r"est|proj", m[5] or "", re.I))
    return year, fiscal, marked


def topics_in(text: str) -> list[tuple[str, str, int]]:
    """Metric words in a label, most specific first, without overlaps."""
    taken: list[tuple[int, int]] = []
    out = []
    for topic, kind, rx in KEYWORDS:
        for m in rx.finditer(text):
            if not any(a < m.end() and m.start() < b for a, b in taken):
                taken.append(m.span())
                out.append((topic, kind, m.start()))
    return sorted(out, key=lambda t: t[2])


# One page ---------------------------------------------------------------------
class Page:
    def __init__(
        self, layout: PageLayout, number: int, name: str, today: date, currency: re.Match | None = None
    ) -> None:
        self.currency = currency  # used when a chart does not say its own
        self.p, self.n, self.name, self.today = layout, number, name.lower(), today
        self.title = layout.title()
        self.heads = " · ".join([self.title, *(x.text for x in layout.paras if len(x.text) < 60 and x.text.isupper())])
        self.compare = bool(COMPARE.search(self.title))
        self.market = bool(MARKET.search(self.heads)) and not ASK.search(self.title)
        page_no = {str(number), f"{number:02d}"}  # a page number is not a figure
        self.values = [
            x
            for x in layout.paras
            if VALUE.match(x.text) and x.text.strip() not in page_no and not re.fullmatch(r"20\d\d", x.text.strip())
        ]
        self.words = [x for x in layout.paras if x not in self.values]
        self.out: list[Candidate] = []
        self.used: set[int] = set()

    def add(
        self, topic: str, value: float, unit: str, period: str, lines: list[str], score: float, note: str = ""
    ) -> None:
        if topic == "revenue" and period.startswith("FY"):
            fiscal, _ = actual_until(self.today)
            if int(period[2:6]) > fiscal:
                topic = "forecast_revenue"
        if self.market and topic not in {"market_size"}:
            return
        if topic in POINT:
            period = "not stated"
        excerpt = "\n".join(dict.fromkeys(x.strip() for x in lines if x.strip()))
        if self.p.ocr:
            score -= 0.2
        self.out.append(Candidate(Found(topic, value, unit, period, excerpt, self.n, note), score))

    def run(self) -> list[Candidate]:
        self.series()
        self.rows()
        self.boxes()
        self.sentences()
        self.the_ask()
        self.paired_margins()
        return self.out

    def paired_margins(self) -> None:
        """Margins printed as "(2.5%)" beside a profit amount. Brackets can mean a loss or be only a style, so the sign is
        taken from the amounts on the same chart: profit divided by sales must give the same percent."""
        if not re.search(r"\bebitd?a\b", self.heads, re.I):
            return
        years = [(x, y) for x in self.p.paras if (y := axis_year(x.text))]
        if len(years) < 2:
            return
        fiscal, calendar = actual_until(self.today)
        for p in self.p.paras:
            m = re.fullmatch(r"\((\d{1,2}(?:\.\d+)?)\s?%\)", p.text.strip())
            if not m:
                continue
            axis, (year, is_fiscal, marked) = min(years, key=lambda a: abs(a[0].cx - p.cx))
            if marked or year > (fiscal if is_fiscal else calendar):
                continue
            near = sorted((v for v in self.values if abs(v.cx - axis.cx) < 0.09 and v.cy < axis.cy), key=lambda v: v.cy)
            amounts = [(v, _plain(re.sub(r"[^\d.]", "", v.text) or "0")) for v in near if "%" not in v.text]
            for v, profit in amounts:
                sales = [s for s, n in amounts if s is not v and n and abs(profit / n * 100 - float(m[1])) < 0.15]
                got = read_value(v.text, "money", self.currency)
                if sales and got:
                    lines = [*p.lines, *v.lines, *sales[0].lines, *axis.lines]
                    self.add("ebitda_margin", float(m[1]), "PCT", f"FY{year}", lines, 2.5)
                    self.add("ebitda", got[0], got[1], f"FY{year}", lines, 2.5, got[2])
                    return

    # Tables and charts with years along one side
    def series(self) -> None:
        points = [(x, axis_year(x.text)) for x in self.p.paras]
        years = [(x, y) for x, y in points if y]
        plain = [(x, YEARS_AHEAD.match(x.text)) for x in self.p.paras]
        years += [(x, (int(m[1]), False, True)) for x, m in plain if m]
        for across in (True, False):
            groups = _lines(years, across)
            levels = sorted({g[0][0].cy for g in groups})
            for axis in groups:
                y = axis[0][0].cy
                above = max((q for q in levels if q < y - 0.01), default=0.0)
                below = min((q for q in levels if q > y + 0.01), default=9.0)
                self._axis(axis, across, above, below)

    def _axis(self, axis: list[tuple[Para, tuple[int, bool, bool]]], across: bool, above: float, below: float) -> None:
        if across:
            left, right = axis[0][0].cx, axis[-1][0].cx
            step = (right - left) / (len(axis) - 1)
            line = axis[0][0].cy
            table: dict[float, dict[int, Para]] = {}
            stacked: dict[int, list[Para]] = {}
            for v in self.values:
                near = min(range(len(axis)), key=lambda i: abs(axis[i][0].cx - v.cx))
                if abs(axis[near][0].cx - v.cx) > 0.4 * step or id(v) in self.used:
                    continue
                if line < v.cy < min(below, line + 0.25):
                    key = next((k for k in table if abs(k - v.cy) < 0.6 * v.h), v.cy)
                    table.setdefault(key, {})[near] = v
                elif max(above, line - 0.45) < v.cy < line:
                    stacked.setdefault(near, []).append(v)
            named = False
            for y, row in sorted(table.items()):
                label = [
                    w
                    for w in self.words
                    if abs(w.cy - y) < 0.8 * w.h + 0.004 and w.x1 < min(c.x0 for c in row.values())
                ]
                if label and len(row) >= 2:
                    named |= self._emit(axis, row, max(label, key=lambda w: w.x1), 3.0)
            sizes = sorted(
                {v.size for vs in stacked.values() for v in vs},
                key=lambda z: -max(v.cy for vs in stacked.values() for v in vs if v.size == z),
            )
            for z in sizes:  # bar labels share one size; big headline numbers above the chart do not belong to it
                same = {i: [v for v in vs if 0.8 * z <= v.size <= 1.25 * z] for i, vs in stacked.items()}
                same = {i: vs for i, vs in same.items() if vs}
                if len(same) >= max(2, len(axis) - 1):
                    stacked = same
                    break
            if not named and len(stacked) >= max(2, len(axis) - 1):
                top = min(v.y0 for vs in stacked.values() for v in vs)
                heads = [
                    w
                    for w in self.words
                    if w.cy < line
                    and w.y0 < top + 0.12
                    and w.x1 > left - step
                    and w.x0 < right + step
                    and len(w.text) < 70
                ]
                bars = {i: max(vs, key=lambda v: _plain(v.text)) for i, vs in stacked.items()}
                parts: dict[int, tuple[Para, dict[int, Para]]] = {}
                for i, bar in bars.items():  # two charts can share one row of years, each under its own heading
                    head = self._heading(heads, bar.cx, top)
                    if head:
                        parts.setdefault(id(head), (head, {}))[1][i] = bar
                for head, own in parts.values():
                    self._emit(axis, own, head, 2.5)
        else:
            row = {}
            for i, (label, _) in enumerate(axis):
                options = [
                    v for v in self.values if abs(v.cy - label.cy) < 0.7 * label.h and 0 < v.x0 - label.x1 < 0.45
                ]
                blocked = [w for w in self.words if abs(w.cy - label.cy) < 0.6 * label.h and w.x0 > label.x1]
                if options and id(options[0]) not in self.used:
                    best = min(options, key=lambda v: v.x0)
                    if not any(w.x0 < best.x0 for w in blocked):
                        row[i] = best
            if len(row) >= 3:
                top = axis[0][0].y0
                heads = [
                    w for w in self.words if 0 < top - w.y0 < 0.12 and w.x0 < axis[0][0].x1 + 0.3 and len(w.text) < 70
                ]
                head = self._heading(heads, axis[0][0].x0, top)
                if head:
                    self._emit(axis, row, head, 2.5)

    def _heading(self, heads: list[Para], x: float, top: float) -> Para | None:
        def fits(w: Para) -> bool:
            if AMOUNT.search(re.sub(r"20\d\d", "", w.text)):
                return False  # "EBITDA: 1 Cr" is a note on the chart, not its heading
            return bool(topics_in(w.text) or re.search(r"growth|performance|sales|trajectory", w.text, re.I))

        good = [w for w in heads if fits(w)] or ([w for w in self.words if w.y0 < 0.12 and fits(w)])
        return min(good, key=lambda w: 0.6 * max(w.x0 - x, x - w.x1, 0) + abs(top - w.y1), default=None)

    def _emit(self, axis: list, row: dict[int, Para], label: Para, score: float) -> bool:
        found = [t for t in topics_in(label.text) if t[0] not in {"round_size", "valuation_pre", "valuation_post"}]
        topic, kind = (found[0][0], found[0][1]) if found else ("", "")
        if (not found and re.search(r"growth|performance|sales|trajectory", label.text, re.I)) or topic in {
            "growth",
            "bookings",
        }:
            topic, kind = "revenue", "money"  # "Growth momentum" over bars in rupees is revenue by year
        if topic == "forecast_revenue":
            topic = "revenue"
        if not topic:
            return False
        hint = HINT.search(label.text) or HINT.search(self.heads) or self.currency
        ahead = bool(FUTURE.search(label.text) or FUTURE.search(self.title))
        fiscal_end, calendar_end = actual_until(self.today)
        hit = False
        for i, cell in row.items():
            year, fiscal, marked = axis[i][1]
            got = read_value(cell.text, kind, hint)
            if got is None:
                continue
            known = year <= (fiscal_end if fiscal else calendar_end) and not marked
            name = "forecast_revenue" if topic == "revenue" and not known else topic
            if not known and topic != "revenue":
                continue  # forecasts of margins are not facts about today
            self.used.add(id(cell))
            self.add(
                name,
                got[0],
                got[1],
                f"FY{year}" if year > 9 else f"Year {year}",
                [label.text, axis[i][0].text, cell.text],
                score - 0.3 * ahead * known,
                got[2],
            )
            hit = True
        return hit

    def _ours(self, text: str) -> bool:
        return bool(self.name) and self.name in text.lower()

    # Tables with a company per row or per column: keep only this company's own line
    def rows(self) -> None:
        for v in self.values:
            row = [w for w in self.words if abs(w.cy - v.cy) < 0.7 * max(w.h, v.h) and w.x1 < v.x0]
            peers = [o for o in self.values if abs(o.cy - v.cy) < 0.5 * v.h]
            if row and len(peers) >= 3:
                self.used.add(id(v))

    # A big number with its label above, below or to the left
    def boxes(self) -> None:
        if self.compare:
            return
        for v in self.values:
            if id(v) in self.used:
                continue
            best = self._label(v)
            if best is None:
                continue
            label, distance = best
            if re.search(r"trajectory|trend|target", label.text, re.I):
                continue
            if re.search(r"\byear\s?\d", label.text, re.I):
                continue  # plans by "year 1, year 2" are read from the chart
            for topic, kind, _ in topics_in(label.text):
                got = read_value(v.text, kind)
                if got is None:
                    continue
                if topic == "growth" and re.search(r"cagr|market|industry|sector", label.text, re.I):
                    break
                self.used.add(id(v))
                self.add(
                    topic,
                    got[0],
                    got[1],
                    self._period(label),
                    [label.lines[0], *label.lines[1:], v.text],
                    3 - distance,
                    got[2],
                )
                break

    def _label(self, v: Para) -> tuple[Para, float] | None:
        options = []
        for w in self.words:
            overlap = min(v.x1, w.x1) - max(v.x0, w.x0)
            near = overlap > 0.3 * min(v.x1 - v.x0, w.x1 - w.x0) or abs(v.x0 - w.x0) < 0.012
            gap = w.y0 - v.y1 if w.cy > v.cy else v.y0 - w.y1
            if near and -0.4 * v.h < gap < 1.6 * v.h + 0.01:
                options.append((max(gap, 0) + (0.004 if w.cy < v.cy else 0), w))
            elif abs(w.cy - v.cy) < 0.5 * v.h and 0 < v.x0 - w.x1 < 0.5:
                between = [
                    x for x in self.p.paras if x is not v and abs(x.cy - v.cy) < 0.5 * v.h and w.x1 < x.x0 < v.x0
                ]
                if not between:
                    options.append((0.006 + 0.02 * (v.x0 - w.x1), w))
        options.sort(key=lambda o: o[0])
        for gap, w in options[:2]:  # the closest text, or the next one when the closest is a footnote
            if topics_in(w.text) and len(w.text) < 90:
                return w, min(gap * 20, 0.9)
        return None

    def _period(self, label: Para) -> str:
        return period_of(label.text) or "not stated"

    # Ordinary sentences and one-line statements
    def sentences(self) -> None:
        for para in self.words:
            if len(para.text) > 700:
                continue
            for topic, value, unit, where in _pair(para.text, para.text):
                if (
                    topic == "market_size"
                    and not self.compare
                    and not re.search(r"outlook|cagr", para.text[: where + 60], re.I)
                ):
                    self.add(topic, value, unit, "not stated", _around(para, where), 2.2 - 0.02 * self.n)
            for part in re.split(r"(?<=[a-z0-9%)])[.;]\s+(?=[A-Z])|\s[·•|]\s", para.text):
                own = not self.compare or self._ours(part)
                if re.search(r"\b(robu|competition such|listed peer|acquired|allocat|budget)\b", part, re.I):
                    continue
                for topic, value, unit, where in _pair(clean := RANGE.sub(_middle, part), clean):
                    if not own and topic != "valuation_pre":
                        continue
                    near = part[max(0, where - 30) : where + 50]
                    if topic in {"growth", "market_size"} and re.search(r"cagr", near, re.I) and unit == "PCT":
                        continue
                    if topic == "round_size" and re.search(r"total raise|raised|ever raise|previous", near, re.I):
                        continue
                    if topic in {"valuation_pre"} and value <= 0:
                        continue
                    if topic == "market_size" or (topic == "ebitda_margin" and FUTURE.search(para.text)):
                        continue
                    lines = _around(para, para.text.find(part) + where)
                    period = period_of(part[where:]) or period_of(part) or "not stated"
                    if topic in BIG and FUTURE.search(near):
                        topic = "forecast_revenue"
                    self.add(topic, value, unit, period, lines, 2.0 if len(part) < 90 else 1.4)

    # "AED 2.5 Mn" in a circle on the fundraising slide has no label of its own
    def the_ask(self) -> None:
        if not ASK.search(self.title) or any(c.found.topic == "round_size" for c in self.out):
            return
        money = []
        lone = {x.text.strip().upper(): x for x in self.p.paras if re.fullmatch(CUR, x.text.strip(), re.I)}
        for v in [*self.values, *self.words]:
            text, lines = v.text, [v.text]
            if v in self.words:
                m = re.match(rf"^\s*({CUR}\s?(?:{NUM})\s?(?:{SUF})?)\b", text, re.I)
                if not m or v.size < 0.8 * max(p.size for p in self.p.paras):
                    continue
                text = m[1]
            for sign, cell in lone.items():
                if cell is not v and abs(cell.cx - v.cx) < 0.05 and 0 < v.y0 - cell.y0 < 0.08:
                    text, lines = f"{sign} {v.text}", [cell.text, v.text]
            got = read_value(text, "money")
            if got:
                money.append((v.size, got, lines))
        if money:
            size, got, lines = max(money, key=lambda x: x[0])
            self.add("round_size", got[0], got[1], "not stated", lines, 2.2, got[2])


def _middle(m: re.Match) -> str:
    low, high = (float(m[k].replace(",", "")) for k in "ab")
    return f"{m['cur'] or ''}{(low + high) / 2:g}" if high > low else m[0]


def _plain(text: str) -> float:
    m = VALUE.match(text)
    return float(m["num"].replace(",", "")) if m else 0.0


def _around(para: Para, start: int) -> list[str]:
    """The printed lines that hold the words from `start` on, so the quote can be found on the page."""
    at, keep = 0, []
    for line in para.lines:
        if at + len(line) >= start and at <= start + 60:
            keep.append(line)
        at += len(line) + 1
    return keep[:3] or para.lines[:3]


def _lines(items: list, across: bool) -> list[list]:
    """Group year labels that sit in one row, or one column, at even steps."""
    out = []
    left = sorted(items, key=lambda i: i[0].cx if across else i[0].cy)
    while left:
        seed = left[0][0]
        line = [i for i in left if (abs(i[0].cy - seed.cy) < 0.5 * seed.h if across else abs(i[0].x0 - seed.x0) < 0.02)]
        left = [i for i in left if i not in line]
        while len(line) >= 2:  # split two charts that share a row
            years = [i[1][0] for i in line]
            cut = next((k for k in range(1, len(line)) if years[k] <= years[k - 1]), len(line))
            if cut >= 3 or (across and cut == len(line)):
                out.append(line[:cut])
            line = line[cut:]
    return [g for g in out if len(g) >= 2 and (len(g) >= 3 or across)]


# The whole deck ---------------------------------------------------------------
def extract_figures(layouts: list[PageLayout], name: str, today: date | None = None) -> list[Found]:
    """Best value per figure and period first, then any different value found on another page."""
    today = today or date.today()
    every: list[Candidate] = []
    hints = [
        m
        for p in layouts
        for x in p.paras
        for m in HINT.finditer(x.text)
        if not re.search(r"\d\s*$", x.text[: m.start()])
    ]
    common = Counter(m[0].upper() for m in hints).most_common(1)
    currency = next((m for m in hints if common and m[0].upper() == common[0][0]), None)
    for number, layout in enumerate(layouts, 1):
        every += Page(layout, number, name, today, currency).run()
    groups: dict[tuple[str, str], list[Candidate]] = {}
    for c in every:
        groups.setdefault((c.found.topic, c.found.period), []).append(c)
    out: list[Found] = []
    for (topic, period), items in groups.items():
        dated = any(t == topic and p != "not stated" for t, p in groups)
        if period == "not stated" and dated and topic in {"revenue", "forecast_revenue"}:
            continue
        repeats = Counter((round(c.found.value or 0, 2), c.found.unit) for c in items)
        items.sort(key=lambda c: -(c.score + 0.5 * (repeats[(round(c.found.value or 0, 2), c.found.unit)] - 1)))
        best = items[0].found
        out.append(best)
        if topic in {"market_size", "growth", "customers", "headcount"}:
            continue
        for c in items[1:]:
            f = c.found
            differs = f.unit == best.unit and abs((f.value or 0) - (best.value or 0)) > 0.05 * max(
                abs(best.value or 0), 1e-9
            )
            if differs and f.page != best.page and c.score >= 1.9:
                out.append(replace(f, text=f.text or "second value in the same deck"))
                break
    return [f for f in out if _sane(f)]


def _sane(f: Found) -> bool:
    v = f.value or 0
    limits = {
        "gross_margin": (-100, 100),
        "ebitda_margin": (-500, 100),
        "stake": (0.1, 75),
        "headcount": (2, 200000),
        "runway": (1, 120),
        "payback": (0.1, 120),
        "churn": (0, 100),
        "growth": (-100, 5000),
        "take_rate": (0, 60),
    }
    low, high = limits.get(f.topic, (1e-6, 1e9))
    return low <= v <= high


__all__ = ["METRICS", "AMOUNT", "PERIOD", "Candidate", "extract_figures", "read_value"]
