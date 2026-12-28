"""Builds the model inputs for one company from its claims, plus labelled assumptions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from ..analysis.facts import INR_PER_USD, Facts, crore, show
from ..core import repo
from ..core.config import fact
from .deal_model import SCENARIOS, Inputs, run, weighted


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    unit: str
    section: str


SPECS = [
    Spec("cheque_usd", "Our cheque", "USD M", "Deal"),
    Spec("round_usd", "Round size", "USD M", "Deal"),
    Spec("pre_usd", "Pre-money valuation, incl. option pool", "USD M", "Deal"),
    Spec("seniority", "Preference order (1 = equal, 2 = later rounds first)", "code", "Deal"),
    Spec("prorata_a", "Take pro-rata in Series A (1 = yes, 0 = no)", "code", "Deal"),
    Spec("fx", "Exchange rate", "INR per USD", "Deal"),
    Spec("cust0", "Paying customers today", "count", "Growth"),
    Spec("new1", "New customers, year 1", "count", "Growth"),
    Spec("new_growth", "Growth in new customers, year 2", "%", "Growth"),
    Spec("growth_fade", "Share of that growth kept each year", "%", "Growth"),
    Spec("churn", "Customers lost each year", "%", "Growth"),
    Spec("arpc_lakh", "Revenue per customer, year 1", "INR lakh", "Growth"),
    Spec("arpc_growth", "Growth in revenue per customer", "%", "Growth"),
    Spec("gross_margin", "Gross margin", "%", "Costs"),
    Spec("cac_lakh", "Cost to win a customer", "INR lakh", "Costs"),
    Spec("opex0_cr", "Other operating costs, year 1", "INR crore", "Costs"),
    Spec("opex_growth", "Growth in other costs", "%", "Costs"),
    Spec("cash0_cr", "Cash before this round", "INR crore", "Costs"),
    *[
        Spec(f"{r}_{k}", f"Series {r}: {label}", unit, "Later rounds")
        for r in "ABC"
        for k, label, unit in (
            ("year", "year", "year"),
            ("raise", "amount raised", "USD M"),
            ("pre", "pre-money", "USD M"),
            ("pool", "option pool top-up", "%"),
        )
    ],
    Spec("exit_year", "Exit year", "year", "Exit"),
    Spec("exit_multiple", "Exit value / revenue", "x", "Exit"),
    Spec("exit_costs", "Exit costs", "%", "Exit"),
    Spec("exit_debt", "Net debt at exit", "USD M", "Exit"),
    Spec("prob", "Probability (the rest is a full loss)", "%", "Exit"),
    Spec("fund_usd", "Fund size", "USD M", "Fund"),
    Spec("fund_multiple", "Fund return test", "x", "Fund"),
    Spec("hurdle", "Required probability-weighted MOIC", "x", "Fund"),
]
KEYS = [s.key for s in SPECS]


EXAMPLE = "EXAMPLE, not from the deck: "
SOLVED = "WORKED OUT, not from the deck: "
GAP_KEYS = {"round_usd": "round_size", "pre_usd": "valuation_pre", "arpc_lakh": "revenue"}


def gaps(rows: dict[str, sqlite3.Row]) -> dict[str, str]:
    """Key facts the deck leaves out, and what stands in for each: EXAMPLE or SOLVED."""
    out = {}
    for key, topic in GAP_KEYS.items():
        source = rows[key]["source"] if key in rows else ""
        if source.startswith((EXAMPLE, SOLVED)):
            out[topic] = "SOLVED" if source.startswith(SOLVED) else "EXAMPLE"
    return out


def ensure_inputs(con: sqlite3.Connection, company_id: int, rebuild: bool = False) -> None:
    """Create inputs once. `rebuild` recreates those not confirmed by the investor, after new evidence."""
    if repo.one(con, "SELECT 1 FROM deal_inputs WHERE company_id = ?", (company_id,)) and not rebuild:
        return
    values = _build(Facts(con, company_id))
    with con:
        for key, (bear, base, bull, status, source) in values.items():
            con.execute(
                "INSERT INTO deal_inputs VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(company_id, key) DO UPDATE SET bear=excluded.bear,"
                " base=excluded.base, bull=excluded.bull, status=excluded.status, source=excluded.source, source_date=excluded.source_date"
                " WHERE deal_inputs.status <> 'CONFIRMED'",
                (company_id, key, bear, base, bull, status, source, date.today().isoformat()),
            )


def load(con: sqlite3.Connection, company_id: int) -> dict[str, sqlite3.Row]:
    return {r["key"]: r for r in repo.rows(con, "SELECT * FROM deal_inputs WHERE company_id = ?", (company_id,))}


def scenario(rows: dict[str, sqlite3.Row], name: str) -> Inputs:
    return {k: float(rows[k][name]) for k in KEYS}


def scenarios(rows: dict[str, sqlite3.Row]) -> dict[str, Inputs]:
    return {s: scenario(rows, s) for s in SCENARIOS}


def confirm(
    con: sqlite3.Connection, company_id: int, key: str, bear: float, base: float, bull: float, person: str
) -> None:
    """Replace one input with the investor's own values."""
    if key not in KEYS:
        raise ValueError("unknown input")
    limits = {
        "pre_usd": (0.01, 1e6),
        "round_usd": (0.01, 1e5),
        "cheque_usd": (0.01, 1e5),
        "fx": (1, 1e4),
        "exit_year": (1, 7),
        "seniority": (1, 2),
        "prorata_a": (0, 1),
        "churn": (0, 1),
        "gross_margin": (-1, 1),
        "A_year": (1, 7),
        "B_year": (1, 7),
        "C_year": (1, 7),
        "prob": (0, 1),
    }
    low, high = limits.get(key, (-1e6, 1e6))
    if not all(low <= v <= high for v in (bear, base, bull)):
        raise ValueError(f"values must be between {low:g} and {high:g}")
    if key == "prob" and bear + base + bull > 1:
        raise ValueError("probabilities cannot exceed 100% in total")
    with con:
        con.execute(
            "UPDATE deal_inputs SET bear=?, base=?, bull=?, status='CONFIRMED', source=?, source_date=? WHERE company_id=? AND key=?",
            (bear, base, bull, f"Set by {person}", date.today().isoformat(), company_id, key),
        )
        repo.audit(con, person, "input_confirmed", f"company:{company_id} key:{key}")


def _build(f: Facts) -> dict[str, tuple[float, float, float, str, str]]:
    """Every input with its status and source. A missing round, price or revenue gets a labelled stand-in, so the
    model always exists, but `gaps` then stops the recommendation from treating its return as a result."""
    missing = [t for t in ("round_size", "valuation_pre", "revenue") if not (f.num(t) or 0) > 0]
    fx = INR_PER_USD
    out: dict[str, tuple[float, float, float, str, str]] = {}

    def usd(topic: str) -> float:
        row = f.by[topic]
        return row["value"] if row["unit"] == "USD_M" else row["value"] * 10 / fx

    def assume(key: str, bear: float, base: float, bull: float, why: str) -> None:
        out[key] = (bear, base, bull, "ASSUMPTION", why)

    def claimed(key: str, topic: str, bear: float, base: float, bull: float, note: str = "") -> None:
        row = f.by[topic]
        out[key] = (bear, base, bull, row["status"], f"Claim {row['id']}, {row['source_title']}, {show(row)}{note}")

    cheque = fact("mandate.initial_cheque_usd_m")
    size = usd("round_size") if "round_size" not in missing else float(cheque.value[0] if cheque.known else 2)
    pre = usd("valuation_pre") if "valuation_pre" not in missing else size * 4
    ours = min(cheque.value[1] if cheque.known else size, size)
    assume(
        "cheque_usd",
        ours,
        ours,
        ours,
        f"Largest first cheque that fits the round ({cheque.status}: {cheque.source or 'round size'})",
    )
    if "round_size" in missing:
        assume("round_usd", size, size, size, f"{EXAMPLE}our smallest usual first cheque")
    else:
        claimed("round_usd", "round_size", size, size, size)
    if "valuation_pre" in missing:
        assume("pre_usd", pre, pre, pre, f"{EXAMPLE}four times the round, so new investors would own 20%")
    else:
        claimed("pre_usd", "valuation_pre", pre, pre, pre)
    assume("seniority", 1, 1, 1, "Equal ranking assumed until the term sheet is seen")
    assume("prorata_a", 0, 0, 0, "No follow-on assumed, so the first cheque is judged alone")
    assume("fx", fx, fx, fx, "Rate implied by press figures: Rs 2,400 crore = $260M, 2026-12-17")

    known = f.num("customers") or 0
    customers, revenue = (known if known >= 10 else 100), _revenue(f)[0]
    growth = max(0.1, min((f.growth()[0] or 40) / 100, 1.5))
    price = revenue * 100 / customers
    if known >= 10:
        claimed("cust0", "customers", customers, customers, customers)
    else:  # a handful of large contracts, or no count at all: model revenue in 100 equal parts
        assume(
            "cust0", 100, 100, 100, "The deck gives no usable customer count. Revenue is modelled in 100 equal parts"
        )
    assume(
        "new1",
        customers * growth * 0.4,
        customers * growth * 0.8,
        customers * growth * 1.1,
        f"40%, 80% and 110% of last year's {growth:.0%} growth",
    )
    assume("new_growth", 0.15, 0.45, 0.70, "Judgement: early growth usually slows")
    assume("growth_fade", 0.7, 0.8, 0.85, "Judgement: growth fades each year")
    if "revenue" in missing:
        assume("arpc_lakh", price * 0.95, price, price * 1.05, EXAMPLE + _revenue(f)[1])
    else:
        claimed("arpc_lakh", "revenue", price * 0.95, price, price * 1.05, ", divided by customers")
    assume("arpc_growth", 0.03, 0.08, 0.12, "Judgement: price rises and upsell")
    if f.num("churn") is not None:
        c = f.num("churn") / 100  # type: ignore[operator]
        claimed("churn", "churn", min(c * 1.75, 0.9), c, c * 0.8, "; bear 1.75 times, bull 0.8 times")
    else:
        assume("churn", 0.35, 0.22, 0.15, "Not disclosed. Conservative range until cohorts are seen")
    if f.num("gross_margin") is not None:
        g = f.num("gross_margin") / 100  # type: ignore[operator]
        claimed("gross_margin", "gross_margin", g - 0.1, g, min(g + 0.04, 0.9), "; bear -10 points, bull +4 points")
    else:
        assume("gross_margin", 0.35, 0.45, 0.55, "Not disclosed. Placeholder range")
    if f.num("cac") is not None and f.by["cac"]["unit"] == "INR_CR":
        cac = (f.num("cac") or 0) * 100
        claimed("cac_lakh", "cac", cac * 1.5, cac * 1.15, cac, "; base adds 15% and bear 50% for hidden salary cost")
    else:
        cac = price * 0.9
        assume("cac_lakh", cac * 1.4, cac, cac * 0.8, "Not disclosed. 90% of yearly revenue per customer")
    margin = f.num("gross_margin") / 100 if f.num("gross_margin") is not None else 0.45  # type: ignore[operator]
    winning = customers * growth / (1 + growth) * cac / 100  # what last year's new customers cost to win
    profit, how, hiring = _profit(f, revenue)
    opex = max(0.5, revenue * margin - winning - profit)
    assume(
        "opex0_cr",
        opex * (hiring + 0.1),
        opex * hiring,
        opex * hiring,
        f"Gross profit less the cost of new customers less {how}, plus {hiring - 1:.0%} for hiring",
    )
    assume("opex_growth", 0.18, 0.25, 0.32, "Judgement: hiring follows revenue")
    if "cash" in f.by and f.by["cash"]["unit"] == "INR_CR":
        claimed("cash0_cr", "cash", *(f.num("cash") or 0,) * 3)
    else:
        assume("cash0_cr", 0, 0, 0, "Not disclosed. Zero is the cautious choice")

    _later_rounds(assume, pre + size)
    assume("exit_year", 5, 7, 7, "Judgement: weak companies are sold earlier")
    assume("exit_multiple", 1.5, 5, 8, "No sourced comparables yet. Replace once the Comparables tab is filled")
    assume("exit_costs", 0.03, 0.03, 0.03, "Judgement: advisers and legal")
    assume("exit_debt", 0, 0, 0, "No debt disclosed")
    assume("prob", 0.30, 0.22, 0.08, "Judgement: 40% chance of a full loss at this stage")
    fund, mult, hurdle = (
        fact("fund.size_usd_m"),
        fact("fund.fund_return_multiple_test"),
        fact("fund.return_hurdle_moic"),
    )
    out["fund_usd"] = (
        *(float(fund.value),) * 3,
        "PUBLIC" if fund.status == "PUBLIC" else "ASSUMPTION",
        fund.source or "config/fund.yaml",
    )
    assume("fund_multiple", *(float(mult.value or 1),) * 3, "Your brief: exit needed to return 1x the fund")
    assume("hurdle", *(float(hurdle.value or 3),) * 3, hurdle.source or "Not set. 3.0x used as a placeholder")
    if missing == ["valuation_pre"] and (price := highest_price(out)):
        # with the round and revenue known, the useful stand-in is the most we could pay
        assume("pre_usd", price, price, price, f"{SOLVED}the highest price that still meets our return hurdle")
        _later_rounds(assume, price + size)
    return out


def _profit(f: Facts, revenue: float) -> tuple[float, str, float]:
    """Yearly operating profit in INR crore, where it came from, and how much hiring to add on top of costs."""
    if f.num("ebitda_margin") is not None:
        return revenue * f.num("ebitda_margin") / 100, "the EBITDA margin in the deck", 1.1  # type: ignore[operator]
    if f.num("ebitda") is not None:
        return crore(f.by["ebitda"]), "the EBITDA in the deck", 1.1
    if f.num("burn") is not None and f.by["burn"]["unit"] in {"INR_CR", "USD_M"}:
        return -crore(f.by["burn"]) * 12, "the monthly burn in the deck", 1.3
    return -0.1 * revenue, "an assumed yearly loss of 10% of sales, because the deck gives no profit or burn", 1.1


def _revenue(f: Facts) -> tuple[float, str]:
    """Yearly revenue in INR crore, or a labelled stand-in taken from the nearest thing the deck does give."""
    if (f.num("revenue") or 0) > 0:
        return crore(f.by["revenue"]), ""
    if (f.num("run_rate") or 0) > 0:
        return crore(f.by["run_rate"]) * 12, "the monthly run-rate times 12"
    if (f.num("arr") or 0) > 0:
        return crore(f.by["arr"]), "the ARR in the deck"
    if (f.num("forecast_revenue") or 0) > 0:
        return crore(f.by["forecast_revenue"]), "the first year of the founder's plan, which has not happened yet"
    return 1.0, "INR 1 crore, a round number to show how the model works"


def highest_price(values: dict[str, tuple[float, float, float, str, str]]) -> float | None:
    """The pre-money, in USD million, at which the weighted return equals the hurdle. None if no price does."""
    xs = {s: {k: float(values[k][i]) for k in values} for i, s in enumerate(SCENARIOS)}
    hurdle = xs["base"]["hurdle"]

    def value(pre: float) -> float:
        trial = {s: dict(x) for s, x in xs.items()}

        def put(key: str, bear: float, base: float, bull: float, _why: str) -> None:
            for s, v in zip(SCENARIOS, (bear, base, bull), strict=True):
                trial[s][key] = v

        put("pre_usd", pre, pre, pre, "")
        _later_rounds(put, pre + xs["base"]["round_usd"])
        return weighted({s: run(trial[s]) for s in SCENARIOS}, {s: trial[s]["prob"] for s in SCENARIOS})[0] - hurdle

    low, high = 0.05, 2000.0
    if value(low) < 0 or value(high) > 0:
        return None
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if value(mid) > 0 else (low, mid)
    return low


def _later_rounds(assume, post: float) -> None:  # noqa: ANN001
    a_pre = (post * 1.1, post * 2.2, post * 3.5)
    b_pre = (0.0, a_pre[1] * 1.2 * 1.9, a_pre[2] * 1.2 * 2.6)
    c_pre = (0.0, 0.0, b_pre[2] * 1.18 * 2.2)
    why = "Judgement: later round priced from the previous one"
    for r, year, pres, share, pool in (
        ("A", 2, a_pre, 0.2, 0.03),
        ("B", 4, b_pre, 0.18, 0.03),
        ("C", 5, c_pre, 0.12, 0.02),
    ):
        assume(f"{r}_year", year, year, year, "Judgement: 18 to 24 months between rounds")
        assume(f"{r}_raise", *(p * share for p in pres), why + ". Zero means the round does not happen")
        assume(f"{r}_pre", *pres, why)
        assume(f"{r}_pool", *(pool if p else 0.0 for p in pres), "Judgement: usual top-up")
