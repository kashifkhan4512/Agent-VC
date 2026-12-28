"""Finds typed facts in page text with rules. Each fact keeps the exact line and page it came from.

This is the default reader: it runs on any laptop and gives the same answer every time. A local model
can add facts the rules miss (see llm/gateway.py), under the same excerpt check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LAKH_PER_CRORE = 100.0
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"


@dataclass(frozen=True)
class Found:
    """One extracted value, already normalised to INR_CR, USD_M, PCT, COUNT, MONTHS or RATIO."""

    topic: str
    value: float | None
    unit: str | None
    period: str
    excerpt: str
    page: int
    text: str = ""


# topic, kind, pattern. More specific patterns come first because each keyword is used once.
METRICS: list[tuple[str, str, str]] = [
    (
        "forecast_revenue",
        "money",
        r"(?:projected|forecast|target|planned)\s+(?:net\s+)?revenue|revenue\s+(?:forecast|projection|target|scales)",
    ),
    ("run_rate", "money", r"(?:current\s+)?monthly\s+(?:revenue|run[- ]?rate)|revenue\s+run[- ]?rate"),
    ("order_book", "money", r"order\s?book"),
    ("ebitda_margin", "pct", r"ebitda\s+margin"),
    ("ebitda", "money", r"\bebitda\b"),
    ("net_profit", "money", r"\bpat\b|net\s+profit|profit\s+after\s+tax"),
    (
        "stake",
        "pct",
        r"(?:investor|equity)\s+stake|stake\s+(?:offered|on offer)|equity\s+(?:offered|dilution)|\bdilution\b",
    ),
    (
        "founder_stake",
        "pct",
        r"founding\s+team\s+equity|founders?'?\s+(?:equity|shareholding|stake)|held\s+by\s+founders",
    ),
    ("repeat_rate", "pct", r"repeat\s+(?:orders?|customers?|purchase|rate)"),
    ("nrr", "pct", r"net\s+(?:revenue|dollar)\s+retention|\bnrr\b"),
    ("net_revenue", "money", r"net\s+revenue"),
    ("valuation_pre", "money", r"pre[- ]?money(?:\s+valuation)?"),
    ("valuation_post", "money", r"post[- ]?money(?:\s+valuation)?"),
    ("growth", "pct", r"(?:revenue\s+)?growth(?:\s+rate)?|year[- ]on[- ]year|\byoy\b"),
    ("gross_margin", "pct", r"gross\s+margin"),
    ("contribution_margin", "pct", r"contribution\s+margin"),
    ("top_customer_share", "pct", r"(?:largest|top|biggest)\s+customer|customer\s+concentration"),
    ("take_rate", "pct", r"take\s+rate"),
    ("churn", "pct", r"(?:annual\s+|logo\s+|customer\s+)?churn"),
    ("payback", "months", r"(?:cac\s+)?payback(?:\s+period)?"),
    ("runway", "months", r"runway"),
    ("cac", "money", r"\bcac\b|customer\s+acquisition\s+cost"),
    ("arpc", "money", r"\bacv\b|\barpu\b|revenue\s+per\s+customer|average\s+contract\s+value"),
    ("burn", "money", r"(?:net\s+|monthly\s+)*burn(?:\s+rate)?"),
    ("cash", "money", r"cash(?:\s+(?:balance|in\s+bank|position|at\s+bank))?"),
    ("gmv", "money", r"\bgmv\b|gross\s+merchandise\s+value"),
    ("bookings", "money", r"bookings|contracted\s+value"),
    ("arr", "money", r"\barr\b|annual(?:ised|ized)?\s+recurring\s+revenue"),
    ("mrr", "money", r"\bmrr\b|monthly\s+recurring\s+revenue"),
    ("round_size", "money", r"\braising\b|\braise\b|round\s+size|seeking|amount\s+raised|(?:year-1|the|our)\s+ask\b"),
    ("market_size", "money", r"\btam\b|market\s+size|addressable\s+market|total\s+market|market\s+value"),
    ("revenue", "money", r"\brevenues?\b|\bturnover\b|\bnet\s+sales\b|\bannual\s+sales\b"),
    ("customers", "count", r"(?:paying\s+|active\s+|enterprise\s+)*(?:customers|clients)\b"),
    (
        "reach",
        "count",
        r"(?:schools|teachers|students|users|farmers|merchants|doctors|patients|stores|downloads)\s*(?:reached|onboarded|served|live)",
    ),
    ("headcount", "count", r"headcount|team\s+(?:size|members)|employees|full[- ]time\s+staff"),
]
# Only these take the year printed elsewhere on the slide. Cash, valuation and similar are point-in-time figures.
YEARLY = {
    "revenue",
    "net_revenue",
    "gmv",
    "bookings",
    "growth",
    "gross_margin",
    "contribution_margin",
    "take_rate",
    "churn",
    "nrr",
    "ebitda",
    "ebitda_margin",
    "net_profit",
}
KEYWORDS = [(t, k, re.compile(p, re.I)) for t, k, p in METRICS]
AMOUNT = re.compile(
    r"(?P<cur>₹|\bINR|\bRs\.?|US\$|\bUSD|\$|\bAED)?\s*(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?P<suf>crores?\b|cr\b|lakhs?\b|lacs?\b|million\b|mn\b|m\b|billion\b|bn\b|b\b|k\b|months?\b|%|x\b)?",
    re.I,
)
PERIOD = re.compile(
    rf"\bFY\s?'?(\d{{4}}|\d{{2}})(?:\s?[-–]\s?(\d{{2}}))?(?=\b|E\b|P\b)|\b({MONTHS})[a-z]*\.?\s+(\d{{4}})\b|\bQ([1-4])\s*(?:FY)?\s*(\d{{4}})\b",
    re.I,
)


def normalise(num: str, cur: str | None, suffix: str | None, kind: str) -> tuple[float, str] | None:
    """Convert to a standard unit, or None if this amount cannot be of that kind."""
    value, suf, cur = float(num.replace(",", "")), (suffix or "").lower().rstrip("."), (cur or "").upper()
    if kind == "pct":
        return (value, "PCT") if suf == "%" else None
    if kind == "months":
        return (value, "MONTHS") if suf.startswith("month") else None
    if kind == "count":
        if cur or suf in {"%", "x"} or suf.startswith("month"):
            return None
        return value * {"k": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6}.get(suf, 1), "COUNT"
    if suf in {"%", "x"} or suf.startswith("month") or (not cur and not suf):
        return None
    if cur == "AED":  # pegged to the dollar at 3.6725 since 1997
        got = normalise(num, "$", suffix, kind)
        return (got[0] / 3.6725, got[1]) if got else None
    suf = "bn" if suf == "b" else suf
    indian = suf.startswith(("cr", "lakh", "lac"))
    if cur in {"$", "US$", "USD"} and not indian:
        scale = {"k": 1e-3, "m": 1, "mn": 1, "million": 1, "bn": 1e3, "billion": 1e3, "": 1e-6}
        return (value * scale[suf], "USD_M") if suf in scale else None
    if cur in {"$", "US$", "USD"}:
        return None  # "$5 crore" is ambiguous, so it is left for a person
    rupees = {"k": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9, "": 1.0}
    if suf.startswith("cr"):
        return value, "INR_CR"
    if suf.startswith(("lakh", "lac")):
        return value / LAKH_PER_CRORE, "INR_CR"
    return (value * rupees[suf] / 1e7, "INR_CR") if cur and suf in rupees else None


def period_of(text: str) -> str | None:
    m = PERIOD.search(text)
    if not m:
        return None
    if m[1]:  # FY25-26 is the year that ends in March 2026
        return f"FY20{m[2]}" if m[2] else f"FY{m[1] if len(m[1]) == 4 else '20' + m[1]}"
    if m[3]:
        return f"{m[4]}-{MONTHS.split('|').index(m[3].lower()[:3]) + 1:02d}"
    return f"{m[6]}Q{m[5]}"


def extract_metrics(pages: list[str]) -> list[Found]:
    """Pair each metric word with the closest amount of the right kind on its line or the next line."""
    found: list[Found] = []
    for number, page in enumerate(pages, 1):
        lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
        periods = {period_of(ln) for ln in lines} - {None}
        page_period = periods.pop() if len(periods) == 1 else None
        used_lines: set[int] = set()
        for i, line in enumerate(lines):
            if len(line) > 600:
                line = line[:600]
            hits = _pair(line, line)
            excerpt = line
            if (
                not hits
                and i + 1 < len(lines)
                and i + 1 not in used_lines
                and len(line) < 60
                and not re.search(r"\d", line)
            ):
                following = lines[i + 1]
                if not any(rx.search(following) for _, _, rx in KEYWORDS) and AMOUNT.match(following):
                    hits, excerpt = _pair(line, following), f"{line}\n{following}"
                    used_lines.add(i + 1)
            for topic, value, unit, where in hits:
                near = period_of(excerpt[where:]) or period_of(excerpt)
                found.append(
                    Found(
                        topic,
                        value,
                        unit,
                        near or (page_period if topic in YEARLY else None) or "not stated",
                        excerpt,
                        number,
                    )
                )
                found += _earlier_period(topic, unit, excerpt, where, number)
    return _dedupe(found)


PRIOR = re.compile(r"(?:up from|compared (?:to|with)|versus|vs\.?|from)\s+", re.I)


def _earlier_period(topic: str, unit: str, line: str, start: int, page: int) -> list[Found]:
    """Read the comparison figure in 'INR 12 crore in FY2026, up from INR 5 crore in FY2025'."""
    kind = next(k for t, k, _ in KEYWORDS if t == topic)
    for m in PRIOR.finditer(line, start):
        amount = AMOUNT.match(line, m.end())
        value = normalise(amount["num"], amount["cur"], amount["suf"], kind) if amount else None
        period = period_of(line[amount.end() : amount.end() + 25]) if amount else None
        if value and period and value[1] == unit:
            return [Found(topic, value[0], unit, period, line, page)]
    return []


def _pair(key_line: str, value_line: str) -> list[tuple[str, float, str, int]]:
    taken: list[tuple[int, int]] = []
    keys: list[tuple[int, int, str, str]] = []
    for topic, kind, rx in KEYWORDS:
        for m in rx.finditer(key_line):
            if not any(a < m.end() and m.start() < b for a, b in taken):
                taken.append(m.span())
                keys.append((m.start(), m.end(), topic, kind))
    same = key_line == value_line
    dates = [m.span() for m in PERIOD.finditer(value_line)]
    amounts = [m for m in AMOUNT.finditer(value_line) if not any(a <= m.start("num") < b for a, b in dates)]
    out, used = [], set()
    for start, end, topic, kind in sorted(keys):
        options = []
        for j, m in enumerate(amounts):
            value = normalise(m["num"], m["cur"], m["suf"], kind)
            if value is None or j in used:
                continue
            after = m.start("num") >= end or not same
            gap = (m.start("num") - end) if after and same else (start - m.end())
            if not same:
                gap = m.start()
            if gap > 70:
                continue
            between = value_line[end : m.start("num")] if after and same else ""
            other_key = same and after and any(end <= k[0] < m.start("num") and k[3] == kind for k in keys)
            if other_key or re.search(r"[.;]\s", between):
                continue
            # "$16M pre-money, $20M post-money": an amount across a comma belongs to the next phrase.
            options.append((gap + (0 if after else 12) + (20 if "," in between else 0), j, value))
        if options:
            _, j, (value, unit) = min(options)
            used.add(j)
            out.append((topic, value, unit, start))
    return out


def _dedupe(items: list[Found]) -> list[Found]:
    seen: dict[tuple, Found] = {}
    for f in items:
        seen.setdefault((f.topic, f.period, round(f.value or 0, 6), f.unit), f)
    return list(seen.values())


# Text facts --------------------------------------------------------------
STAGE = re.compile(r"\b(pre[- ]?seed|seed|series\s+[a-d])\b", re.I)
WEBSITE = re.compile(
    r"\b(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:in|com|ai|io|co|example|tech|app|health|finance))\b",
    re.I,
)
SECTORS = {
    "fintech": r"fintech|lending|\bnbfc\b|payments?\b|\bcredit\b|insur(?:ance|tech)|wealth|ledger",
    "defence": r"defen[cs]e|\bdrones?\b|missile|\buavs?\b|aerospace|armed forces|military",
    "deeptech": r"deep ?tech|battery|semiconductor|robot|\bspace\b|materials|\bev\b|electric vehicle",
    "education": r"edtech|teachers?|classrooms?|students?|\bschools?\b|curriculum",
    "health": r"health|medical|diagnos|clinic|radiolog|patient",
    "commerce": r"kirana|b2b commerce|marketplace|wholesale|retailers?",
    "esports": r"e-?sports|gamers?\b|gaming",
    "gaming": r"real[- ]money|fantasy sport|betting|rummy|poker",
    "consumer": r"\bd2c\b|consumer brand|apparel|skincare|snack|fashion|beauty|\bcakes?\b|dessert|gifting|bakery|restaurant",
    "climate": r"solar|renewable|carbon|climate|energy storage|recycl",
    "agri": r"farm(?:er|ing)|agri|soil|crop",
    "ai": r"artificial intelligence|\bai\b|machine learning|\bllm\b",
}
SECTIONS = {
    "problem": r"^(the )?problem",
    "why_now": r"^why now",
    "competition": r"^compet",
    "product": r"^(product|solution|what we do)",
    "ip": r"^(ip|patent|intellectual)",
    "use_of_funds": r"^use of funds",
    "regulatory": r"^(regulat|licen[cs])",
}


def extract_text_facts(pages: list[str]) -> list[Found]:
    """Company description, stage, sector, website, founders and named sections."""
    out: list[Found] = []
    full = "\n".join(pages)
    first = [ln.strip() for ln in pages[0].splitlines() if ln.strip()] if pages else []
    if len(first) > 1:
        out.append(Found("one_liner", None, None, "not stated", first[1][:300], 1, first[1][:300]))
    for number, page in enumerate(pages, 1):
        lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
        if not lines:
            continue
        if re.match(r"^(the )?(team|founders?)\b", lines[0], re.I):
            for ln in lines[1:7]:
                if re.search(r"[,:|-]", ln) and len(ln) > 15:
                    out.append(Found("founder", None, None, "not stated", ln, number, ln))
        for topic, rx in SECTIONS.items():
            if re.match(rx, lines[0], re.I) and len(lines) > 1:
                body = " ".join(lines[1:4])[:400]
                out.append(Found(topic, None, None, "not stated", "\n".join(lines[1:4]), number, body))
        if re.search(r"rais(e|ing)|round|the ask", page, re.I) and not any(f.topic == "stage" for f in out):
            m = STAGE.search(page)
            if m:
                line = next(ln for ln in lines if m[0] in ln)
                out.append(Found("stage", None, None, "not stated", line, number, re.sub(r"[- ]+", "_", m[1].lower())))
    if m := WEBSITE.search(full):
        page_no = next(i for i, p in enumerate(pages, 1) if m[0] in p)
        out.append(Found("website", None, None, "not stated", m[0], page_no, m[1].lower()))
    scores = {s: len(re.findall(rx, full, re.I)) for s, rx in SECTORS.items()}
    sector = max(scores, key=lambda s: scores[s])
    if scores[sector]:
        m = re.search(SECTORS[sector], full, re.I)
        line = next(ln for p in pages for ln in p.splitlines() if m and m[0] in ln)
        page_no = next(i for i, p in enumerate(pages, 1) if line in p)
        out.append(Found("sector", None, None, "not stated", line.strip(), page_no, sector))
    return out


def excerpt_is_real(f: Found, pages: list[str]) -> bool:
    """True only if the quoted text is on the stated page and contains the number."""
    if not 1 <= f.page <= len(pages):
        return False
    squash = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731
    page = squash(pages[f.page - 1])
    # A label and its number can sit in different boxes, so each printed line is looked up on its own.
    return squash(f.excerpt) in page or all(squash(ln) in page for ln in f.excerpt.splitlines() if ln.strip())
