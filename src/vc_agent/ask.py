"""Answers a typed question about one deal from what is already stored. No model is used, so it cannot invent.

It looks in four places: the facts, the figures worked out from them, the model's results, and the words on every slide.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

from . import library, pipelines, report
from .analysis import diligence, factcheck, metrics
from .analysis.facts import LABELS
from .core import repo

WORDS: dict[str, str] = {
    "revenue": r"revenue|sales\b|turnover|top ?line|income|earn(?:s|ed|ing)?\b",
    "growth": r"grow(?:th|ing|n)?\b|yoy|year on year|faster",
    "forecast_revenue": r"forecast|project(?:ion|ed)|plan(?:s|ned)?\b|future|next year|target",
    "round_size": r"rais(?:e|ing)|round\b|how much money|asking|\bask\b|funding|invest(?:ment)? size",
    "valuation_pre": r"valuation|price\b|pre-?money|worth|expensive|cheap|valued",
    "valuation_post": r"post-?money",
    "stake": r"stake|equity|dilut|share of the company|own(?:ership)?\b",
    "founder_stake": r"cap ?table|founders? own|promoter",
    "gross_margin": r"gross|margins?\b",
    "ebitda_margin": r"ebitda|operating profit|margins?\b|profitab|profit\b",
    "ebitda": r"ebitda|profit\b|profits\b",
    "net_profit": r"net profit|\bpat\b|loss(?:es)?\b|profit\b",
    "burn": r"burn|spend(?:ing)?\b|losing",
    "cash": r"\bcash\b|bank balance",
    "runway": r"runway|how long|months of cash|run out",
    "customers": r"customers?|clients?|buyers?|users?\b",
    "churn": r"churn|retention|leave|left|retain|repeat",
    "nrr": r"\bnrr\b|net revenue retention|retention",
    "repeat_rate": r"repeat|retention",
    "top_customer_share": r"concentration|largest customer|biggest customer|top customer|depend",
    "cac": r"\bcac\b|acquisition cost|cost to win|unit economics",
    "payback": r"payback|unit economics",
    "order_book": r"orders?\b|order ?book|pipeline|backlog|contracts?",
    "run_rate": r"run-?rate|monthly|\bmrr\b|per month",
    "arr": r"\barr\b|recurring",
    "market_size": r"market|\btam\b|\bsam\b|industry size|opportunity",
    "headcount": r"employees|head ?count|team size|people work|staff",
    "founder": r"founders?|team|who (?:runs|started|is behind|are)|ceo|management|people|background",
    "one_liner": r"what (?:do|does) (?:they|it|the company|this company)|what (?:is|are) (?:this|they|it|the company)\b|about the company|describe|summary|explain",
    "product": r"products?|technology|platform|solution|sell\b|offer",
    "problem": r"problem|pain|need\b|why does",
    "business_model": r"business model|make money|monetis|monetiz|revenue model|pricing|charge",
    "go_to_market": r"go.to.market|\bgtm\b|how (?:do|will) they sell|sales strategy|distribution|channel",
    "competition": r"compet|rivals?|moat|different|alternative|peers?",
    "why_now": r"why now|timing",
    "use_of_funds": r"use of funds|spend the money|use the money|money for|deploy|utili",
    "traction_note": r"traction|progress|achieved|so far",
    "risks": r"risks?|wrong|danger|worry|concern|red flags?",
    "exit_note": r"exit|\bipo\b|acquir|get (?:my|our) money (?:back|out)",
    "location": r"where|based|located|city|office",
    "founded": r"when (?:was|did)|founded|started|how old|since",
    "ip": r"\bip\b|patents?|intellectual|trademark",
    "regulatory": r"regulat|licen[cs]e|legal|compliance|certif|approval",
    "stage": r"\bstage\b|seed|series",
    "reach": r"reach|followers|downloads|visitors",
}
RETURNS = r"return|moic|\birr\b|multiple|how much (?:can|could|will|would) (?:i|we) (?:make|get|earn)|upside|money back|good investment|worth it|should (?:i|we) invest|invest\?"
ASK_WHAT = r"what should (?:i|we) ask|questions?|ask the founder|next steps?|diligence|data ?room|documents?"
TRUST = r"trust|true\b|real\b|verif|fact.?check|honest|lying|correct|accurate|wrong|inflated|margin of error|believe"
SCORE = r"score|rating|verdict|recommend|opinion|good deal|decision"
ALSO = {
    "pricing": ["price", "month", "subscription", "freemium"],
    "price": ["month", "subscription"],
    "clients": ["customers", "customer"],
    "customers": ["clients", "orders"],
    "investors": ["funding", "bootstrapped", "raised"],
    "awards": ["award", "recognition", "winner"],
    "certified": ["certification", "certifications", "iso"],
    "exports": ["export"],
    "partners": ["partner", "partnership"],
}
STOP = set(
    "a an and are as at be by can could did do does for from give has have how i in is it its me much many my of on or our show tell that the their them they this to us "
    "was we what when where which who why will with would you your about there any please company deck business say says make makes use uses get gets total number numbers trust work works".split()
)


@dataclass
class Item:
    title: str
    text: str
    page: int | None = None
    kind: str = "fact"  # fact, worked, model, slide, missing
    status: str = ""
    link: str = ""


@dataclass
class Answer:
    question: str
    items: list[Item] = field(default_factory=list)
    slides: list[Item] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return any(i.kind != "missing" for i in self.items) or bool(self.slides)


def suggestions(f) -> list[str]:  # noqa: ANN001
    out = [
        "What do they do?",
        "How much are they raising?",
        "Can I trust the numbers?",
        "How much could we make?",
        "What are the risks?",
        "Who are the founders?",
    ]
    if f.text("competition"):
        out.append("Who are the competitors?")
    return [*out, "What should I ask the founder?"]


def answer(con: sqlite3.Connection, company_id: int, question: str) -> Answer:
    q = " ".join(question.split())[:200]
    low = q.lower()
    out = Answer(q)
    d = library.deal(con, company_id)
    f, home = d.f, f"/company/{company_id}"
    hits = [t for t, rx in WORDS.items() if re.search(rf"(?<!\w)(?:{rx})", low)]
    if re.search(r"post-?money", low):
        hits = [t for t in hits if t != "valuation_pre"]
    if "ebitda_margin" in hits and "gross_margin" in hits and "gross" in low:
        hits.remove("ebitda_margin")
    table = metrics.table(f, d.cell)
    memo = pipelines.latest_memo(con, company_id)
    if re.search(SCORE, low) or re.search(RETURNS, low):
        _returns(out, memo, home, bool(re.search(RETURNS, low)))
        if re.search(SCORE, low):
            _first_look(out, d, home)
    if re.search(TRUST, low):
        _trust(out, con, company_id, d, home)
    if "risks" in hits:
        flags = diligence.red_flags(con, f)[:5]
        out.items += [
            Item("Risk", x.description + " What to do: " + x.mitigation, kind="worked", link=f"{home}/diligence")
            for x in flags
        ]
    if re.search(ASK_WHAT, low):
        asks = diligence.founder_questions(f, diligence.red_flags(con, f))
        out.items += [Item(f"Question {i}", x, kind="worked", link=f"{home}/diligence") for i, x in enumerate(asks, 1)]
    for topic in hits:
        rows = (
            f.many(topic)
            if topic in {"founder", "revenue", "forecast_revenue"}
            else [f.by[topic]]
            if topic in f.by
            else []
        )
        for r in rows:
            when = f", {r['period']}" if (r["period"] or "not stated") != "not stated" else ""
            text = d.cell(topic) if topic in f.by and r["id"] == f.by[topic]["id"] else library.shown(r)
            out.items.append(Item(LABELS.get(topic, topic) + when, text, _page(r["location"]), "fact", r["status"]))
        for m in table:
            if m.topic == topic and m.how:
                out.items.append(Item(m.name, m.value, None, "worked", m.status, ""))
                out.items[-1].text += f" ({m.how})"
            elif m.topic == topic and not m.value:
                out.items.append(Item(m.name, f"The deck does not give this. Ask: {m.ask}", kind="missing"))
    if "valuation_pre" in hits and memo:
        best, gaps = memo["decision"].get("price_for_hurdle"), memo["decision"].get("gaps", {})
        if best and "EXAMPLE" not in gaps.values():
            text = f"{report.money(best)}, on our assumptions"
            out.items.append(Item("Highest price that still meets our bar", text, kind="model", link=f"{home}/model"))
    extra = {
        "multiple": "valuation_pre",
        "sold": "stake",
        "per_customer": "customers",
        "cover": "order_book",
        "plan": "forecast_revenue",
        "cagr": "growth",
        "per_head": "headcount",
        "gross_profit": "gross_margin",
        "raise_ratio": "round_size",
    }
    out.items += [
        Item(m.name, f"{m.value} ({m.how})", None, "worked", m.status) for m in table if extra.get(m.topic) in hits
    ]
    out.slides = _slides(con, company_id, low, hits)
    seen: set[tuple[str, str]] = set()
    out.items = [i for i in out.items if not ((k := (i.title, i.text)) in seen or seen.add(k))][:16]
    return out


def _page(location: str | None) -> int | None:
    m = re.fullmatch(r"page (\d+)", location or "")
    return int(m[1]) if m else None


def _returns(out: Answer, memo: dict | None, home: str, money: bool) -> None:
    if not memo:
        return
    x = memo["decision"]
    out.items.append(Item("Recommendation", f"{x['word'].capitalize()}. {x['why']}", kind="model", link=f"{home}/memo"))
    if not money:
        return
    if "EXAMPLE" in x.get("gaps", {}).values():
        out.items.append(
            Item(
                "Return",
                "It cannot be worked out yet, because key facts are missing from the deck.",
                kind="missing",
                link=f"{home}/model",
            )
        )
        return
    out.items += [
        Item(
            "Return, weighted by chance",
            f"{x['moic_w']:.1f} times the money. Our bar is {x['hurdle']:.1f} times.",
            kind="model",
            link=f"{home}/model",
        ),
        Item(
            "If it goes badly, as planned, or very well",
            f"{x['moic_bear']:.1f}, {x['moic_base']:.1f} or {x['moic_bull']:.1f} times the money.",
            kind="model",
            link=f"{home}/model",
        ),
        Item(
            "Chance of losing everything",
            f"{x['prob_loss']:.0%}, which is our assumption.",
            kind="model",
            link=f"{home}/model",
        ),
    ]


def _first_look(out: Answer, d: library.Deal, home: str) -> None:
    if d.screen:
        out.items.append(
            Item(
                "Our first look",
                f"Score {d.screen['score_low']:.1f} to {d.screen['score_high']:.1f} out of 5. "
                + " ".join(d.reasons[:2]),
                kind="model",
                link=f"{home}/screen",
            )
        )


def _trust(out: Answer, con: sqlite3.Connection, company_id: int, d: library.Deal, home: str) -> None:
    s = d.facts
    out.items.append(
        Item(
            "Fact check",
            f"{s.off} market claims differ from outside sources, {s.checked - s.off} agree or come close, and {s.open} have no source yet. {s.broken} tests of the deck against its own numbers fail.",
            kind="worked",
            link=f"{home}/factcheck",
        )
    )
    for c in factcheck.check(con, company_id):
        if c.verdict in {"FAR_OFF", "DIFFERS"}:
            out.items.append(
                Item(
                    "Differs from sources",
                    f"The deck says {factcheck.plain(c.claim['value'], c.claim['unit'])}, which is {c.gap:+.0f}% against sources. {c.claim['subject'][:120]}",
                    c.claim["page"],
                    "worked",
                    link=f"{home}/factcheck",
                )
            )
    out.items += [
        Item("Does not add up", f"{x.name}. {x.detail}", kind="worked", link=f"{home}/factcheck")
        for x in library.failed(d.f)
    ]


def _slides(con: sqlite3.Connection, company_id: int, low: str, hits: list[str]) -> list[Item]:
    """Lines and figures on the slides that share the question's words. Rare words count more."""
    words = {w for w in re.findall(r"[a-z0-9%.]{2,}", low) if w not in STOP}
    more = {x for w in words for x in ALSO.get(w, [])} - words
    stems = {(w[:-1] if len(w) > 4 and w.endswith("s") else w): 1.0 for w in words} | {w: 0.8 for w in more}
    lines: list[tuple[int, str, str]] = []
    words_on = report.slide_words(con, company_id)
    for s in repo.rows(
        con,
        "SELECT s.* FROM slides s JOIN documents d ON d.id=s.document_id WHERE d.company_id=? ORDER BY s.page",
        (company_id,),
    ):
        body = [t for t in words_on.get((s["document_id"], s["page"]), []) if len(t) > 11]
        boxed = [
            f"{x['value']}: {x['label']}"
            for x in json.loads(s["figures_json"])
            if ", " not in x["value"] and x["value"] not in x["label"]
        ]
        lines += [(s["page"], s["title"], t) for t in body + boxed if _readable(t)]
    if not stems or not lines:
        return []

    def has(word: str, text: str) -> bool:
        return re.search(rf"(?<![a-z0-9]){re.escape(word)}", text) is not None

    weight = {w: k / (1 + sum(has(w, f"{t} {x}".lower()) for _, t, x in lines)) ** 0.5 for w, k in stems.items()}
    scored = []
    for page, title, line in lines:
        inside = [w for w in stems if has(w, line.lower())]
        if not inside:
            continue
        heading = sum(weight[w] for w in stems if has(w, title.lower()))
        figure = 0.15 * max(weight.values()) if re.search(r"\d", line) else 0
        scored.append((2 * sum(weight[w] for w in inside) + heading + figure, page, title, line))
    scored.sort(key=lambda z: -z[0])
    if scored and hits:  # the facts already answer it, so only strong matches are worth showing
        scored = [z for z in scored if z[0] >= 0.45 * scored[0][0]]
    return [Item(title or f"Slide {page}", line[:420], page, "slide") for _, page, title, line in scored[:6]]


def _readable(text: str) -> bool:
    """Skips lines that OCR turned into noise."""
    return sum(c.isascii() for c in text) > 0.8 * len(text)
