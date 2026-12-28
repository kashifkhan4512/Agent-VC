"""Decides what the memo says about this company, and in what order.

There is no fixed set of slides. Each section looks at the evidence and either writes its own headline from the figures or
stays out. A deck with no team slide gets no team slide; a deck that contradicts itself gets a slide about that.
A private model, if one is connected, may then reword the headlines and takeaways. It may not add a number.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from pptx.enum.chart import XL_CHART_TYPE

from .. import library, report
from ..analysis import challenge, diligence, factcheck, metrics
from ..analysis.facts import LABELS, Facts
from ..analysis.recommend import Decision
from ..finance import inputs as deal_inputs
from ..finance import whatif
from ..finance.deal_model import SCENARIOS
from ..ingest.story import shorten
from .deck import BLUE, DIM, WHITE, Deck, DeckError, Trace
from .workbook import Model

ASK_FOR = {
    "founder_stake": "the cap table",
    "revenue": "past sales",
    "round_size": "the round size",
    "valuation_pre": "the price",
}


def an(number: str) -> str:
    """ "a 40%" but "an 8%"."""
    return ("an " if number.startswith(("8", "11%", "18%")) else "a ") + number


COUNT = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]


@dataclass
class Section:
    key: str
    headline: str
    takeaway: str
    origin: str
    draw: Callable[[], None]


Writer = Callable[[str, list[dict[str, str]]], dict[str, dict[str, str]]]


class Story:
    def __init__(
        self, con: sqlite3.Connection, company_id: int, model: Model, decision: Decision, folder: Path
    ) -> None:
        self.con, self.cid, self.model, self.x, self.folder = con, company_id, model, decision, folder
        self.f = Facts(con, company_id)
        self.deal = library.deal(con, company_id)
        self.name = self.f.company["brand_name"]
        self.t = Trace(model, self.f)
        self.d = Deck(self.t)
        self.flags = diligence.red_flags(con, self.f)
        self.case = challenge.run(con, company_id)
        self.rows = deal_inputs.load(con, company_id)
        self.checks = [c for c in factcheck.check(con, company_id) if c.verdict != "UNCHECKED"]
        self.example = "EXAMPLE" in decision.gaps.values()
        self.price = whatif.today(self.rows)["price"]
        self.limit = whatif.price_for_hurdle(self.rows, decision.hurdle)
        self._n = 0

    # Small helpers ------------------------------------------------------------------
    def say(self, text: str, origin: str) -> str:
        """Text with its source, ready for a slide."""
        self._n += 1
        return self.t.free(f"s{self._n}", text, origin)

    def fact(self, topic: str) -> str:
        """Where a fact came from, for the notes."""
        return f"claim {self.f.cid(topic)}" if topic in self.f.by else "deal file"

    def page(self, topic: str) -> int | None:
        row = self.f.by.get(topic)
        m = re.fullmatch(r"page (\d+)", (row["location"] or "") if row else "")
        return int(m[1]) if m else None

    def their_slide(self, page: int | None, x: float, y: float, w: float, tall: float) -> bool:
        """The founder's own slide beside our reading of it."""
        doc = self.deal.document
        if not page or not doc:
            return False
        path = library.slide(self.con, doc["id"], page, 1400, self.folder)
        if path is None:
            return False
        self.d.picture(
            x, y, w, path, f"/doc/{doc['id']}/page/{page}.jpg?w=1400", self.say(f"Their slide {page}", "the deck"), tall
        )
        return True

    def quote(self, topic: str, room: int) -> str:
        return self.say(shorten(" ".join(self.f.text(topic).split()), room), self.fact(topic))

    # Sections ------------------------------------------------------------------------
    def verdict(self) -> Section:
        x, name = self.x, self.name
        if self.example:
            gone = report.join([LABELS[t].lower() for t in x.gaps])
            head = f"{name}: no verdict yet, because the {gone} {'is' if len(x.gaps) == 1 else 'are'} missing"
            foot = "Go back to the founder for the missing figures. The rest of this memo is what the deck does show."
        elif x.gaps:
            head = f"{name} gives no price. We could pay up to {report.money(self.price)}"
            foot = f"Ask for the price. Above {report.money(self.price)} the return falls under our {x.hurdle:g}x bar."
        elif x.word == "PASS" and x.moic < x.hurdle:
            head = (
                f"{name}: {self.deal.cell('valuation_pre')} is too high. We make {x.moic:.1f}x and need {x.hurdle:g}x"
            )
            foot = (
                f"It works at {report.money(self.limit)} or less, which is {1 - self.limit / self.price:.0%} below their price."
                if self.limit
                else "No price makes this work on our assumptions."
            )
        elif x.word == "PASS":
            head, foot = f"{name} is outside what the fund can do", x.why
        else:
            proof = (
                "and the key facts are confirmed"
                if x.word == "INVEST"
                else "but nobody outside has confirmed the facts"
            )
            head = f"{name} can return {x.moic:.1f}x at {self.deal.cell('valuation_pre')}, {proof}"
            foot = f"Go to the next step, on {len(x.conditions)} conditions." if x.conditions else "Go ahead."

        def draw() -> None:
            d = self.d
            d.box(0.6, 1.6, 4.4, 4.25, BLUE)
            d.text(0.9, 1.8, 3.8, 0.4, "Recommendation", 14, WHITE)
            d.text(0.9, 2.15, 3.8, 1.2, x.word.capitalize(), 30, WHITE, True)
            d.text(0.9, 3.5, 3.8, 1.3, self.say(x.why, "recommendation rule on the Excel inputs"), 15, WHITE)
            d.text(
                0.9,
                5.1,
                3.8,
                0.6,
                self.say(f"Prepared {date.today():%d %B %Y}. The decision is yours.", "date prepared"),
                13,
                WHITE,
            )
            stats: list[tuple[str, str]] = []
            for topic, label in (
                ("round_size", "They are raising"),
                ("valuation_pre", "Price before the money"),
                ("revenue", "Sales"),
            ):
                if self.deal.cell(topic):
                    when = self.f.by[topic]["period"]
                    stats.append(
                        (
                            self.say(self.deal.cell(topic), self.fact(topic)),
                            label + (f", {{{{period:{self.f.cid(topic)}}}}}" if when != "not stated" else ""),
                        )
                    )
            if not self.example:
                stats += [
                    ("{{cell:moic_w|x}}", "Return, weighted by chance"),
                    ("{{cell:entry_own|pct}}", "Our share for {{cell:cheque|usd}}"),
                ]
                if self.limit and not x.gaps:
                    stats.append(
                        (
                            self.say(report.money(self.limit), "price that meets the hurdle, from the Excel inputs"),
                            "Highest price that works",
                        )
                    )
            pictured = self.their_slide(1, 9.35, 1.6, 3.35, 2.2)
            if self.example:
                gone = [t for t in metrics.table(self.f, self.deal.cell) if not t.value]
                d.text(5.4, 1.6, 3.7, 0.35, "Not in the deck", 14, BLUE, True)
                d.text(
                    5.4,
                    1.95,
                    3.7,
                    3.9,
                    [self.say(t.name, "missing from the deck") for t in gone[:9]],
                    15,
                    bullets=True,
                    gap=5,
                )
                shown = report.highlights(self.con, self.cid, 3)
                if shown:
                    d.text(9.35, 4.2, 3.35, 0.35, "It does show", 14, BLUE, True)
                    d.text(
                        9.35,
                        4.55,
                        3.35,
                        1.4,
                        [self.say(shorten(f"{g.value} {g.label}", 40), f"slide {g.page}") for g in shown],
                        15,
                        bullets=True,
                        gap=5,
                    )
                return
            for i, (value, label) in enumerate(stats[:6]):
                d.stat(
                    5.4 + (i % 2) * 2.0 * (1 if pictured else 1.8),
                    1.6 + (i // 2) * 1.45,
                    3.4 if not pictured else 1.95,
                    value,
                    label,
                )

        return Section("verdict", head, foot, "recommendation rule on the Excel inputs", draw)

    def business(self) -> Section | None:
        f = self.f
        parts = [
            (t, n)
            for t, n in (
                ("problem", "The problem"),
                ("product", "What they sell"),
                ("business_model", "How they earn"),
                ("traction_note", "So far"),
            )
            if f.text(t)
        ]
        if not f.text("one_liner") and not parts:
            return None
        where = {k: v for k in ("location", "founded") if (v := f.text(k))}
        facts = [
            f"based in {where['location']}" if "location" in where else "",
            f"started in {where['founded']}" if "founded" in where else "",
        ]
        about = " and ".join(x for x in facts if x)
        foot = (
            f"{self.name} is {about}."
            if about
            else (
                "The deck explains the business in its own words only."
                if parts
                else "The deck says little about the product."
            )
        )

        def draw() -> None:
            shown = parts[:3]
            room = {1: 520, 2: 300, 3: 190}.get(len(shown), 190)
            step = 4.3 / max(1, len(shown))
            for i, (topic, label) in enumerate(shown):
                self.d.text(0.6, 1.55 + i * step, 6.4, 0.35, label, 14, BLUE, True)
                self.d.text(0.6, 1.88 + i * step, 6.4, step - 0.4, self.quote(topic, room), 16)
            if not shown:
                self.d.text(0.6, 1.7, 6.4, 3, self.quote("one_liner", 420), 20)
            self.their_slide(self.page("product") or self.page("one_liner"), 7.5, 1.6, 5.2, 4.0)

        head = shorten(" ".join(f.text("one_liner").split()), 112) or f"What {self.name} does"
        return Section("business", head, foot, self.fact("one_liner"), draw)

    def team(self) -> Section | None:
        people = self.f.many("founder")
        if not people:
            return None
        names = [p["statement"].split(",")[0].split(":")[0] for p in people]
        n = len(people)
        head = (
            f"{names[0]} runs it alone" if n == 1 else f"{COUNT[min(n, 10)]} people lead it: {report.join(names[:4])}"
        )
        foot = "No reference has been called yet. Speak to people the founders did not suggest."

        def draw() -> None:
            page = re.fullmatch(r"page (\d+)", people[0]["location"] or "")
            brief = sum(len(p["statement"]) for p in people) < 260  # little text: let their slide speak
            at = 5.3 if brief else 7.7
            pictured = self.their_slide(int(page[1]) if page else None, at, 1.6, 12.7 - at, 4.0)
            wide, shown = at - 1.0 if pictured else 12.1, people[:5]
            room = int((760 if pictured else 1500) / len(shown))
            self.d.text(
                0.6,
                1.6,
                wide,
                4.3,
                [self.say(shorten(p["statement"], room), f"claim {p['id']}") for p in shown],
                16,
                gap=12,
            )

        return Section("team", shorten(head, 118), foot, "claims " + ", ".join(str(p["id"]) for p in people), draw)

    def sales(self) -> Section | None:
        f = self.f
        past = f.series("revenue")
        plan = {
            r["period"]: r
            for r in reversed(f.many("forecast_revenue"))
            if (r["period"] or "").startswith("FY") and (not past or r["period"] > max(past))
        }
        rows = [*past.items(), *sorted(plan.items())]
        rows = [r for r in rows if r[1]["unit"] == rows[0][1]["unit"]]
        if not rows:
            return None
        growth, _, how = f.growth()
        first, last = rows[0], rows[-1]
        if past and plan:
            now = list(past.items())[-1]
            times = last[1]["value"] / now[1]["value"] if now[1]["value"] else 0
            head = f"Sales were {library.shown(now[1])} in {now[0]}. The plan is {library.shown(last[1])} by {last[0]}, {times:.1f} times more"
        elif len(past) > 1:
            head = f"Sales went from {library.shown(first[1])} in {first[0]} to {library.shown(last[1])} in {last[0]}"
        elif past:
            head = f"Sales were {library.shown(first[1])} in {first[0]}, with no other year to compare"
        else:
            head = f"No past sales, only a plan: {library.shown(last[1])} by {last[0]}"
        if growth is not None and past:
            foot = f"Sales {'grew' if growth >= 0 else 'fell'} {abs(growth):.0f}% in the last year ({how})."
            fell = [
                p
                for (a, b), p in zip(
                    zip(list(past.values()), list(past.values())[1:], strict=False), list(past)[1:], strict=False
                )
                if b["value"] < 0.95 * a["value"]
            ]
            if fell:
                foot += f" They fell in {report.join(fell)}. Ask why."
        else:
            foot = (
                "Ask for three years of filed accounts. A plan is not a record."
                if not past or len(past) < 2
                else "Check against filed accounts."
            )

        def draw() -> None:
            unit = "INR crore" if rows[0][1]["unit"] == "INR_CR" else "USD million"
            if len(rows) > 1:
                self.d.text(0.6, 1.5, 7, 0.35, f"Sales, {unit}. Years marked plan have not happened", 14, BLUE, True)
                self.d.chart(
                    XL_CHART_TYPE.COLUMN_CLUSTERED,
                    0.6,
                    1.85,
                    7.0,
                    4.05,
                    [self.t.fill(self.say(p + ("" if p in past else " plan"), "axis")) for p, _ in rows],
                    [("Sales", [r["value"] for _, r in rows])],
                    "0.0",
                    "claims " + ", ".join(str(r["id"]) for _, r in rows),
                )
                self.their_slide(self.page("revenue") or self.page("forecast_revenue"), 8.1, 1.6, 4.6, 3.6)
            else:
                self.d.stat(0.6, 1.8, 5, self.say(library.shown(rows[0][1]), f"claim {rows[0][1]['id']}"), "Sales")
                self.their_slide(self.page("revenue") or self.page("forecast_revenue"), 6.0, 1.6, 6.6, 4.2)

        return Section("sales", head, foot, "claims " + ", ".join(str(r["id"]) for _, r in rows), draw)

    def progress(self) -> Section | None:
        """What the deck does show, when it gives no sales."""
        found = report.highlights(self.con, self.cid, 8)
        if "revenue" in self.f.by or len(found) < 2:
            return None
        head = f"No sales are given, but the deck shows progress: {found[0].value} {found[0].label.lower()}"
        foot = "These count activity, not money. Ask which of these customers pay."

        def draw() -> None:
            self.their_slide(found[0].page, 7.4, 1.6, 5.3, 4.0)
            for i, g in enumerate(found[:6]):
                origin = f"slide {g.page}"
                self.d.stat(
                    0.6 + (i % 2) * 3.3,
                    1.7 + (i // 2) * 1.4,
                    3.1,
                    self.say(g.value, origin),
                    self.say(shorten(g.label, 46), origin),
                )

        return Section("progress", shorten(head, 118), foot, f"slide {found[0].page}", draw)

    def figures(self) -> Section | None:
        table = metrics.table(self.f, self.deal.cell)
        skip = {
            "round_size",
            "valuation_pre",
            "revenue",
            "forecast_revenue",
            "founded",
            "market_size",
            "valuation_post",
        }
        have = [m for m in table if m.value and m.topic not in skip]
        gone = [m for m in table if not m.value]
        if len(have) < 2:
            return None
        lead = next(
            (
                m
                for t in ("ebitda_margin", "gross_margin", "order_book", "multiple", "growth")
                for m in have
                if m.topic == t
            ),
            have[0],
        )
        head = (
            f"{lead.name}: {lead.value}. {len(gone)} of the usual figures are not in the deck"
            if gone
            else f"{lead.name}: {lead.value}, and no usual figure is missing"
        )
        foot = (
            f"Ask first for {report.join([ASK_FOR.get(m.topic) or (m.name.lower() if not m.name.isupper() else m.name) for m in gone[:3]])}."
            if gone
            else "Now check each one against documents."
        )

        def draw() -> None:
            rows = [["Figure", "Value", "What it means", "Source"]]
            for m in have[:7]:
                origin = self.fact(m.topic) if m.page else "worked out from claims"
                rows.append(
                    [
                        self.say(m.name, origin),
                        self.say(m.value, origin),
                        self.say(m.plain, "glossary"),
                        self.say(m.page.replace("page", "Slide") if m.page else shorten(m.how, 34), origin),
                    ]
                )
            self.d.table(0.6, 1.6, 12.1, [2.9, 1.5, 4.4, 2.7], rows, 14, min(0.48, 4.3 / len(rows)))

        return Section("figures", head, foot, "claims and ratios", draw)

    def market(self) -> Section | None:
        if not self.checks:
            return None
        bad = [c for c in self.checks if c.verdict in {"FAR_OFF", "DIFFERS"}]
        worst = self.checks[0]
        n = len(self.checks)
        if bad:
            unit = worst.claim["unit"]
            head = f"{worst.sources[0].subject}: the deck says {factcheck.plain(worst.claim['value'], unit)}, sources say {factcheck.plain(worst.middle or 0, unit)}"
            foot = f"{len(bad)} of {n} market claims we checked {'is' if len(bad) == 1 else 'are'} far from outside sources. Ask how they were counted."
        else:
            head = (
                f"The {n} market claims we checked hold up against outside sources"
                if n > 1
                else "The market claim we checked holds up against an outside source"
            )
            foot = "The market size holds up. That does not show how much of it this company can win."

        def draw() -> None:
            rows = [["Claim", "Deck says", "Sources say", "Gap", "Sources"]]
            for c in self.checks[:6]:
                unit, who = c.claim["unit"], ", ".join(dict.fromkeys(b.publisher for b in c.sources))
                origin = f"slide {c.claim['page']} against {who}"
                low, high = factcheck.plain(c.low or 0, unit), factcheck.plain(c.high or 0, unit)
                cells = (
                    c.sources[0].subject,
                    factcheck.plain(c.claim["value"], unit),
                    low if low == high else f"{low} to {high}",
                    "0%" if abs(c.gap or 0) < 0.5 else f"{c.gap:+.0f}%",
                    shorten(who, 60),
                )
                rows.append([self.say(v, origin) for v in cells])
            self.d.table(0.6, 1.6, 12.1, [3.2, 1.9, 2.7, 0.9, 3.4], rows, 14, 0.58)
            if n <= 2:
                self.their_slide(self.checks[0].claim["page"], 0.6, 1.6 + 0.58 * len(rows) + 0.45, 6.0, 2.4)

        return Section("market", shorten(head, 125), foot, "fact check", draw)

    def contradictions(self) -> Section | None:
        failed = library.failed(self.f)
        by_id = {c["id"]: c for c in self.f.all}
        twice = [
            (by_id[c["claim_a"]], by_id[c["claim_b"]])
            for c in diligence.conflicts(self.con, self.cid)
            if c["claim_a"] in by_id and c["claim_b"] in by_id
        ]
        n = len(failed) + len(twice)
        if not n:
            return None
        head = (
            f"The figures do not agree with each other in {COUNT[min(n, 10)].lower()} {'place' if n == 1 else 'places'}"
        )
        foot = "Ask for the working file behind each slide before trusting either number."

        def draw() -> None:
            rows = [["What does not agree", "What we found", "Gap"]]
            for c in failed[:4]:
                rows.append(
                    [
                        self.say(c.problem, "arithmetic test"),
                        self.say(c.detail, "claims " + ", ".join(map(str, c.claim_ids))),
                        self.say(f"{c.gap:+.0f}%" if c.gap is not None else "n/a", "arithmetic test"),
                    ]
                )
            for a, b in twice[: 6 - len(rows)]:
                place = [
                    f"{library.shown(r)} ({r['location'].replace('page', 'slide') if r['source_kind'] == 'deck' else r['source_title']})"
                    for r in (a, b)
                ]
                gap = f"{(a['value'] / b['value'] - 1) * 100:+.0f}%" if a["value"] and b["value"] else "n/a"
                rows.append(
                    [
                        self.say(f"{LABELS.get(a['topic'], a['topic'])}, two values", "conflict"),
                        self.say(" and ".join(place), f"claims {a['id']}, {b['id']}"),
                        self.say(gap, "conflict"),
                    ]
                )
            self.d.table(0.6, 1.6, 12.1, [4.0, 6.6, 1.2], rows, 15, 0.72)

        return Section("contradictions", head, foot, "arithmetic tests and conflicts", draw)

    def competition(self) -> Section | None:
        if not self.f.text("competition"):
            return None

        def draw() -> None:
            pictured = self.their_slide(self.page("competition"), 6.9, 1.6, 5.8, 4.1)
            self.d.text(
                0.6, 1.6, 5.9 if pictured else 12.1, 4.2, self.quote("competition", 430 if pictured else 700), 17
            )

        return Section(
            "competition",
            f"Who else does this, as {self.name} sees it",
            "We have not checked a single win or loss. Ask customers what else they looked at.",
            self.fact("competition"),
            draw,
        )

    def outlook(self) -> Section | None:
        if self.example:
            return None
        plan = [(i, v) for i, v in enumerate(report.plan(self.f)) if v]
        base = [self.model.get(f"rev_base_{y}") for y in range(1, 8)]
        if plan:
            i, v = plan[-1]
            head = f"In year {i + 1} the founder plans {report.money(v)}. Our base case has {report.money(base[i])}"
            foot = (
                f"The plan is {v / base[i]:.1f} times our base case. We value the company on ours."
                if v > 1.05 * base[i]
                else "The plan is no higher than our base case."
            )
        else:
            head = f"Our base case takes sales to {report.money(base[-1])} in seven years"
            foot = "There is no usable founder plan to compare it with."

        def draw() -> None:
            self.d.text(0.6, 1.5, 8, 0.35, "Sales in three stories, INR crore", 14, BLUE, True)
            self.d.chart(
                XL_CHART_TYPE.LINE,
                0.6,
                1.85,
                7.8,
                4.1,
                [f"Year {i}" for i in range(1, 8)],
                [(s.capitalize(), [self.model.get(f"rev_{s}_{i}") for i in range(1, 8)]) for s in SCENARIOS],
                "#,##0",
                "Revenue Build tab",
            )
            self.d.stat(9.0, 1.7, 3.7, "{{cell:rev_base_1|cr}}", "Our base case, first year")
            self.d.stat(9.0, 3.1, 3.7, "{{cell:rev_base_7|cr}}", "Our base case, last year")
            self.d.stat(9.0, 4.5, 3.7, "{{cell:min_cash|cr}}", "Lowest cash on the way, base case")

        return Section("outlook", head, foot, "Revenue Build tab and claims", draw)

    def pricing(self) -> Section | None:
        if self.example:
            return None
        x, now, best = self.x, report.money(self.price), self.limit
        if x.gaps:
            head = f"{now} is the most we could pay and still make {x.hurdle:g}x"
        elif best and best > self.price:
            head = f"At {now} we make {x.moic:.1f}x. The deal stops working above {report.money(best)}"
        elif best:
            head = f"At {now} we make {x.moic:.1f}x. It needs to fall to {report.money(best)}"
        else:
            head = f"No price brings the return to {x.hurdle:g}x"
        room = (best / self.price - 1) if best and not x.gaps else None
        foot = (
            f"There is {room:.0%} of room before the price is too high."
            if room and room > 0
            else f"They would have to accept {-room:.0%} less."
            if room
            else "Ask for the price, then compare it with this chart."
        )

        def draw() -> None:
            steps = [self.price * k for k in (0.5, 0.75, 1, 1.25, 1.5)]
            origin = "same model as the Excel file, later rounds priced from the entry price"
            self.d.text(0.6, 1.5, 7, 0.35, "Return at different prices, times our money", 14, BLUE, True)
            self.d.chart(
                XL_CHART_TYPE.COLUMN_CLUSTERED,
                0.6,
                1.85,
                7.4,
                4.05,
                [self.t.fill(self.say(report.money(p), origin)) for p in steps],
                [("Return", [whatif.outcome(self.rows, price=p).moic for p in steps])],
                '0.0"x"',
                origin,
            )
            if "revenue" not in x.gaps:
                self.d.stat(8.6, 1.7, 4.1, "{{cell:entry_multiple|x}}", "Price divided by yearly sales")
            self.d.stat(8.6, 3.1, 4.1, "{{cell:pre|usd}}", "The same price in dollars")
            self.d.text(
                8.6,
                4.5,
                4.1,
                1.3,
                "No similar company has been checked yet. The Comparables tab lists free ways to find some.",
                14,
                DIM,
            )

        return Section("pricing", head, foot, "same model as the Excel file", draw)

    def returns(self) -> Section:
        m = self.model.get
        if self.example:
            head = "Example only: how the return will be worked out once the gaps are filled"
            foot = "Do not read these numbers as a result."
        else:
            head = f"The average hides a wide spread: {m('moic_bear'):.1f}x, {m('moic_base'):.1f}x or {m('moic_bull'):.1f}x, and a {m('prob_loss'):.0%} chance of nothing"
            share = (
                m("prob_bull")
                * m("proceeds_bull")
                / max(1e-9, sum(m(f"prob_{s}") * m(f"proceeds_{s}") for s in SCENARIOS))
            )
            foot = f"{share:.0%} of the value comes from the best case, which has {an(f'{m("prob_bull"):.0%}')} chance."

        def draw() -> None:
            d = self.d
            d.text(0.6, 1.5, 5.5, 0.35, "Times our money", 14, BLUE, True)
            d.chart(
                XL_CHART_TYPE.COLUMN_CLUSTERED,
                0.6,
                1.85,
                5.2,
                4.05,
                ["Badly", "As planned", "Very well", "Average"],
                [("MOIC", [m(f"moic_{s}") for s in SCENARIOS] + [m("moic_w")])],
                '0.0"x"',
                "Returns!C41:E41, G41",
            )
            rows = [["", "Badly", "As planned", "Very well"]]
            for label, key, fm in (
                ("Chance", "prob", "pct"),
                ("Company sells for", "exit_value", "usd0"),
                ("We get back", "proceeds", "usd"),
                ("Times our money", "moic", "x"),
                ("Return per year", "irr", "pct"),
            ):
                rows.append([label] + [f"{{{{cell:{key}_{s}|{fm}}}}}" for s in SCENARIOS])
            d.table(6.3, 1.6, 6.4, [1.9, 1.3, 1.4, 1.4], rows, 15, 0.5)
            d.text(
                6.3,
                4.85,
                6.4,
                1.1,
                [
                    "Average return per year: {{cell:irr_w|pct}}.",
                    "To return the whole fund once, it must sell for {{cell:fund_exit|usd0}}.",
                ],
                15,
                bullets=True,
            )

        return Section("returns", head, foot, "Returns tab", draw)

    def must_be_true(self) -> Section | None:
        if self.x.gaps:
            return None  # a price set exactly at our bar breaks with any change, so the table would say nothing
        m, rows = self.model.get, self.rows
        year = round(float(rows["exit_year"]["base"]))
        now, then = whatif.today(rows)["sales"], m(f"rev_base_{year}")
        levers = [b for b in self.case.breaks if b.name != "Entry pre-money"]  # the price has its own slide
        breaks = [b for b in levers if b.change is not None]
        head = f"We must believe sales can go from {report.money(now)} to {report.money(then)} in {year} years"
        near = breaks[0] if breaks else None
        foot = (
            f"The weakest point is {near.name[0].lower()}{near.name[1:]}: {abs(near.change or 0):.0%} {'lower' if (near.change or 0) < 0 else 'higher'} changes the answer."
            if near
            else "No single change alters the answer."
        )

        def draw() -> None:
            table = [["If this changes", "By this much", "Then"]]
            for b in levers[:5]:
                table.append(
                    [
                        b.name,
                        self.say(
                            f"{b.change:+.0%}" if b.change is not None else "any amount",
                            "break-point analysis on the Excel inputs",
                        ),
                        self.say(b.text, "break-point analysis on the Excel inputs"),
                    ]
                )
            self.d.table(0.6, 1.6, 12.1, [3.2, 1.6, 6.6], table, 15, 0.6)
            sold = float(rows["exit_multiple"]["base"])
            self.d.text(
                0.6,
                5.35,
                12.1,
                0.6,
                self.say(
                    f"We also assume a buyer pays {sold:g} times yearly sales. No similar sale has been checked yet.",
                    "Assumptions tab",
                ),
                15,
                DIM,
            )

        return Section("must_be_true", head, foot, "Excel inputs", draw)

    def risks(self) -> Section:
        top, words = self.flags[0], {5: "Very high", 4: "High", 3: "Medium", 2: "Low", 1: "Very low"}
        serious = sum(x.rank >= 12 for x in self.flags)
        first = top.description.split(". ")[0].rstrip(".")
        head = (
            f"Biggest worry: {first[0].lower() + first[1:] if not first[:2].isupper() else first}"
            if len(first) < 95
            else f"{serious} risks are serious enough to stop the deal"
        )
        foot = (
            f"{serious} of {len(self.flags)} risks are serious. Settle those before spending on lawyers."
            if serious
            else "No risk is serious on its own yet."
        )

        def draw() -> None:
            rows = [["Risk", "Harm", "Chance", "What to do"]]
            for x in self.flags[:6]:
                origin = f"claim {x.claim_id}" if x.claim_id else "rule-based review"
                rows.append(
                    [
                        self.say(shorten(x.description, 150), origin),
                        words[x.severity],
                        words[x.likelihood],
                        self.say(x.mitigation, "risk rule"),
                    ]
                )
            self.d.table(0.6, 1.6, 12.1, [5.8, 1.1, 1.1, 4.1], rows, 13, 4.3 / max(7, len(rows)))

        return Section("risks", head, foot, "risk register", draw)

    def questions(self) -> Section:
        asks = diligence.founder_questions(self.f, self.flags)[:6]
        docs = [r for r in diligence.data_room_requests(self.f) if r[2] == "Now"][:6]
        head = (
            f"{COUNT[min(len(asks), 10)]} questions for the founder, and {len(docs)} documents that would settle them"
        )
        if self.x.gaps:
            asks = [*self.x.conditions, *asks][:7]
            names = [ASK_FOR.get(t, LABELS[t].lower()) for t in self.x.gaps]
            head = f"Next step: go back to the founder for {report.join(names)}"

        def draw() -> None:
            self.d.text(0.6, 1.5, 6.4, 0.35, "Ask", 14, BLUE, True)
            self.d.text(
                0.6,
                1.85,
                6.4,
                4.1,
                [self.say(shorten(q, 170), "risk register and missing facts") for q in asks],
                15,
                bullets=True,
                gap=9,
            )
            self.d.text(7.5, 1.5, 5.2, 0.35, "Request", 14, BLUE, True)
            self.d.text(
                7.5, 1.85, 5.2, 4.1, [self.say(a, "data-room list") for a, _, _ in docs], 15, bullets=True, gap=9
            )

        return Section(
            "questions",
            head,
            "Filed accounts and bank statements come first. They prove or break everything else.",
            "risk register and data-room list",
            draw,
        )

    def decision(self) -> Section | None:
        x = self.x
        if x.gaps:
            return None  # the questions slide is the next step
        if x.word == "PASS":
            head = "Next step: say no kindly and quickly, and say what would change our mind"
        else:
            head = f"Next step: invest up to ${self.model.get('cheque'):.1f}M" + (
                ", if these are met first" if x.conditions else ""
            )
        near = next((b for b in self.case.breaks if b.change is not None), None)
        foot = (
            f"{near.name}: {near.text[0].lower()}{near.text[1:]}"
            if near
            else "No single change we tested alters the answer."
        )

        def draw() -> None:
            self.d.text(
                0.6,
                1.7,
                12.1,
                4.1,
                [self.say(c, "claims and risk register") for c in x.conditions] or ["No conditions."],
                20,
                bullets=True,
                gap=14,
            )

        return Section("decision", head, foot, "recommendation rule on the Excel inputs", draw)

    def sections(self) -> list[Section]:
        order = (
            self.verdict, self.business, self.team, self.sales, self.progress, self.figures, self.market, self.contradictions, self.competition,
            self.outlook, self.pricing, self.returns, self.must_be_true, self.risks, self.questions, self.decision,
        )  # fmt: skip
        return [s for make in order if (s := make())]


def build(
    con: sqlite3.Connection,
    company_id: int,
    model: Model,
    decision: Decision,
    path: Path,
    folder: Path,
    writer: Writer | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Write the memo and its trace. Returns the trace and the sections used."""
    if not model.ok:
        raise DeckError("the Excel model has failing checks")
    story = Story(con, company_id, model, decision, folder)
    parts = story.sections()
    if writer:
        better = writer(story.name, [{"key": s.key, "headline": s.headline, "takeaway": s.takeaway} for s in parts])
        for s in parts:
            s.headline = better.get(s.key, {}).get("headline") or s.headline
            s.takeaway = better.get(s.key, {}).get("takeaway") or s.takeaway
    for s in parts:
        story.d.slide(story.say(s.headline, s.origin))
        s.draw()
        story.d.takeaway(story.say(s.takeaway, s.origin))
    story.d._finish()
    path.parent.mkdir(parents=True, exist_ok=True)
    story.d.p.save(str(path))
    path.with_suffix(".slides.json").write_text(json.dumps(story.d.web, ensure_ascii=False), encoding="utf-8")
    path.with_suffix(".trace.json").write_text(
        json.dumps(story.t.items, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    return story.t.items, [s.key for s in parts]
