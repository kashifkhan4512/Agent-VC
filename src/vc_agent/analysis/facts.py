"""Shared view of what is known about a company, and arithmetic tests on the deck."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from ..core import repo

INR_PER_USD = 2400 * 10 / 260  # the rate implied by the fund's own press figures: Rs 2,400 crore = $260M

LABELS = {
    "run_rate": "Monthly revenue run-rate",
    "order_book": "Order book",
    "ebitda": "EBITDA",
    "ebitda_margin": "EBITDA margin",
    "net_profit": "Net profit",
    "stake": "Stake offered",
    "founder_stake": "Founders own",
    "repeat_rate": "Repeat orders",
    "reach": "Reach",
    "location": "Based in",
    "founded": "Founded",
    "business_model": "Business model",
    "go_to_market": "How they sell",
    "traction_note": "Traction",
    "risks": "Risks they name",
    "exit_note": "Exit routes",
    "revenue": "Revenue",
    "net_revenue": "Net revenue",
    "gmv": "GMV",
    "arr": "ARR",
    "mrr": "MRR",
    "bookings": "Bookings",
    "growth": "Revenue growth",
    "gross_margin": "Gross margin",
    "contribution_margin": "Contribution margin",
    "burn": "Monthly net burn",
    "cash": "Cash",
    "runway": "Runway",
    "headcount": "Headcount",
    "cac": "CAC",
    "payback": "CAC payback",
    "churn": "Annual churn",
    "nrr": "Net revenue retention",
    "customers": "Customers",
    "arpc": "Revenue per customer",
    "top_customer_share": "Largest customer share",
    "round_size": "Round size",
    "valuation_pre": "Pre-money valuation",
    "valuation_post": "Post-money valuation",
    "market_size": "Market size",
    "forecast_revenue": "Forecast revenue",
    "take_rate": "Take rate",
    "founder": "Founder",
    "one_liner": "What they do",
    "why_now": "Why now",
    "competition": "Competition",
    "product": "Product",
    "ip": "Intellectual property",
    "stage": "Stage",
    "sector": "Sector",
    "website": "Website",
    "problem": "Problem",
    "use_of_funds": "Use of funds",
    "regulatory": "Regulatory",
}


def fmt(value: float | None, unit: str | None) -> str:
    """Readable figure with its unit."""
    if value is None:
        return "UNKNOWN"
    if unit == "INR_CR":
        return f"INR {value * 100:,.1f} lakh" if abs(value) < 1 else f"INR {value:,.1f} crore"
    if unit == "USD_M":
        return f"${value / 1000:,.1f} billion" if value >= 1000 else f"${value:,.1f}M"
    return {
        "PCT": f"{value:,.1f}".removesuffix(".0") + "%",
        "MONTHS": f"{value:,.0f} months",
        "RATIO": f"{value:,.1f}x",
    }.get(unit or "", f"{value:,.0f}")


def usd_m(row: sqlite3.Row) -> float | None:
    """Money in USD million, whatever the deck used."""
    return {"USD_M": row["value"], "INR_CR": (row["value"] or 0) * 10 / INR_PER_USD}.get(row["unit"])


def crore(row: sqlite3.Row) -> float:
    return row["value"] if row["unit"] == "INR_CR" else (row["value"] or 0) * INR_PER_USD / 10


def show(row: sqlite3.Row) -> str:
    return fmt(row["value"], row["unit"]) if row["value"] is not None else row["statement"]


@dataclass
class Facts:
    """The claims relied on for one company, by topic."""

    con: sqlite3.Connection
    company_id: int

    def __post_init__(self) -> None:
        self.company = repo.company(self.con, self.company_id)
        self.all = repo.claims(self.con, self.company_id)
        self.by = repo.relied_claims(self.con, self.company_id)
        self.rejected = {c["id"] for c in self.all if c["topic"] in self.by} - {
            c["id"] for c in self.all if self._usable(c)
        }

    def _usable(self, claim: sqlite3.Row) -> bool:
        bad = repo.one(
            self.con,
            "SELECT 1 FROM conflicts WHERE (claim_a=? OR claim_b=?) AND relied_on<>?",
            (claim["id"], claim["id"], claim["id"]),
        )
        return bad is None

    def num(self, topic: str) -> float | None:
        row = self.by.get(topic)
        return row["value"] if row else None

    def cid(self, topic: str) -> int | None:
        row = self.by.get(topic)
        return row["id"] if row else None

    def text(self, topic: str) -> str:
        row = self.by.get(topic)
        return row["statement"] if row else ""

    def many(self, topic: str) -> list[sqlite3.Row]:
        return [c for c in self.all if c["topic"] == topic]

    def series(self, topic: str) -> dict[str, sqlite3.Row]:
        """Relied value per fiscal year, oldest first."""
        out = {
            c["period"]: c
            for c in self.all
            if c["topic"] == topic and self._usable(c) and (c["period"] or "").startswith("FY")
        }
        return dict(sorted(out.items()))

    def growth(self) -> tuple[float | None, list[int], str]:
        """Growth computed from two years of revenue when possible, else the founder's figure."""
        years = list(self.series("revenue").values())
        if len(years) >= 2 and years[-2]["value"] and years[-1]["unit"] == years[-2]["unit"]:
            pct = (years[-1]["value"] / years[-2]["value"] - 1) * 100
            return pct, [years[-2]["id"], years[-1]["id"]], "calculated"
        row = self.by.get("growth")
        return (row["value"], [row["id"]], "stated") if row else (None, [], "missing")


@dataclass(frozen=True)
class Check:
    """One arithmetic test: the deck's own numbers against each other."""

    name: str
    ok: bool
    detail: str
    claim_ids: tuple[int, ...]
    gap: float | None = None  # percent: the deck's figure against the calculated one

    @property
    def problem(self) -> str:
        """The test's name turned into what is wrong, for example "Stake offered does not match the round and price"."""
        if self.name.startswith("Revenue is not GMV"):
            return "Revenue may be gross sales under another name"
        return self.name.replace(" equals ", " does not equal ").replace(" matches ", " does not match ")


def arithmetic_checks(f: Facts) -> list[Check]:
    out: list[Check] = []

    def compare(name: str, stated: str, value: float | None, parts: tuple[str, ...], tol: float = 0.1) -> None:
        row = f.by.get(stated)
        if row is None or value is None:
            return
        off = abs(row["value"] - value) / max(abs(value), 1e-9)
        ids = tuple(i for i in (row["id"], *(f.cid(p) for p in parts)) if i)
        out.append(
            Check(
                name,
                off <= tol,
                f"Deck says {show(row)}. The other figures give {fmt(value, row['unit'])}.",
                ids,
                (row["value"] / value - 1) * 100 if value else None,
            )
        )

    n = f.num
    if n("mrr"):
        compare("ARR equals MRR x 12", "arr", n("mrr") * 12, ("mrr",))
    if n("valuation_pre") and n("round_size") and _unit(f, "valuation_pre") == _unit(f, "round_size"):
        compare(
            "Post-money equals pre-money plus round",
            "valuation_post",
            n("valuation_pre") + n("round_size"),
            ("valuation_pre", "round_size"),
            0.02,
        )
    if n("valuation_pre") and n("round_size") and _unit(f, "valuation_pre") == _unit(f, "round_size"):
        share = n("round_size") / (n("valuation_pre") + n("round_size")) * 100
        compare("Stake offered matches the round and price", "stake", share, ("valuation_pre", "round_size"), 0.15)
    if n("run_rate") and n("revenue") and _unit(f, "run_rate") == _unit(f, "revenue"):
        yearly = n("run_rate") * 12
        row = f.by["revenue"]
        out.append(
            Check(
                "Monthly run-rate matches yearly revenue",
                abs(yearly / row["value"] - 1) <= 0.35,
                f"Deck says {show(row)} for {row['period']}. The monthly run-rate times 12 gives {fmt(yearly, row['unit'])}.",
                (row["id"], f.by["run_rate"]["id"]),
                (row["value"] / yearly - 1) * 100,
            )
        )
    if n("cash") and n("burn") and _unit(f, "cash") == _unit(f, "burn"):
        compare("Runway equals cash divided by burn", "runway", n("cash") / n("burn"), ("cash", "burn"), 0.15)
    if n("customers") and n("arpc") and _unit(f, "arpc") == "INR_CR":
        base = "arr" if "arr" in f.by else "revenue"
        compare(
            f"{LABELS[base]} equals customers x revenue per customer",
            base,
            n("customers") * n("arpc"),
            ("customers", "arpc"),
            0.2,
        )
    calc, _, how = f.growth()
    stated = f.by.get("growth")
    years = [r for r in f.series("revenue").values() if stated and r["value"]]
    if stated and re.search(r"\bavg\b|average|cagr|last \d years", stated["excerpt"] or "", re.I) and len(years) >= 3:
        span = int(years[-1]["period"][2:6]) - int(years[0]["period"][2:6])
        mean = ((years[-1]["value"] / years[0]["value"]) ** (1 / span) - 1) * 100
        compare("Average growth matches the revenue shown", "growth", mean, ("revenue",), 0.2)
    elif how == "calculated":
        compare("Stated growth matches the revenue shown", "growth", calc, ("revenue",), 0.1)
    if n("gmv") and n("revenue") and n("revenue") > 0.5 * n("gmv"):
        out.append(
            Check(
                "Revenue is not GMV under another name",
                False,
                f"Revenue ({show(f.by['revenue'])}) is {n('revenue') / n('gmv'):.0%} of GMV. Check whether gross sales are reported as revenue.",
                tuple(i for i in (f.cid("revenue"), f.cid("gmv")) if i),
            )
        )
    if n("gmv") and n("take_rate") and "revenue" in f.by:
        compare(
            "Revenue equals GMV x take rate", "revenue", n("gmv") * n("take_rate") / 100, ("gmv", "take_rate"), 0.15
        )
    return out


def _unit(f: Facts, topic: str) -> str | None:
    return f.by[topic]["unit"] if topic in f.by else None
