"""The numbers an investor asks for, each in plain words, with how it was worked out and where it came from.

A figure the deck does not give is listed as missing, with the question that would get it. Nothing is estimated here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .facts import INR_PER_USD, LABELS, Facts, crore, usd_m


@dataclass(frozen=True)
class Metric:
    group: str
    topic: str
    name: str
    plain: str  # what it means, for someone new to this
    value: str = ""
    how: str = ""  # empty when the deck states it
    page: str = ""
    status: str = ""
    ask: str = ""
    note: str = ""


# group, topic, short meaning, question when it is missing
STATED = [
    (
        "The deal",
        "round_size",
        "The money they want from investors now.",
        "How much are you raising, and who has committed?",
    ),
    (
        "The deal",
        "valuation_pre",
        "What they say the company is worth before the new money.",
        "What price are you asking for, before the new money?",
    ),
    ("The deal", "valuation_post", "The price before the money, plus the money.", ""),
    ("The deal", "stake", "The share of the company new investors would get.", ""),
    ("The deal", "founder_stake", "How much the founders still own.", "Please share the full cap table."),
    ("Sales", "revenue", "Money earned from customers in a year.", "What was revenue in each of the last three years?"),
    ("Sales", "growth", "How much sales rose in the last year.", "What was revenue in each of the last three years?"),
    ("Sales", "run_rate", "Sales in a recent month.", ""),
    ("Sales", "arr", "Yearly value of repeating contracts.", ""),
    (
        "Sales",
        "forecast_revenue",
        "What the founders plan to earn. It has not happened yet.",
        "Please share your three-year plan with its assumptions.",
    ),
    ("Sales", "order_book", "Work already ordered but not yet delivered.", ""),
    ("Customers", "customers", "How many customers pay.", "How many customers paid you in the last 12 months?"),
    ("Customers", "reach", "People or places reached. They may not pay.", ""),
    (
        "Customers",
        "churn",
        "Customers lost in a year. Lower is better.",
        "Which customers left in the last 12 months, and why?",
    ),
    ("Customers", "nrr", "What last year's customers spend this year. Over 100% is good.", ""),
    ("Customers", "repeat_rate", "Customers who buy again.", ""),
    (
        "Customers",
        "top_customer_share",
        "Sales from the biggest customer. A high share is risky.",
        "How much of revenue comes from your largest customer?",
    ),
    (
        "Profit",
        "gross_margin",
        "What is left from each sale after making the product.",
        "What is your gross margin, and what is counted in it?",
    ),
    ("Profit", "ebitda_margin", "Operating profit as a share of sales.", "What was operating profit last year?"),
    ("Profit", "ebitda", "Operating profit before interest, tax and wear and tear.", ""),
    ("Profit", "net_profit", "Profit after every cost.", ""),
    ("Profit", "cac", "Cost to win one new customer.", "What does it cost to win a customer, with salaries included?"),
    ("Profit", "payback", "Months until a customer has paid back that cost.", ""),
    ("Cash", "cash", "Money in the bank.", "How much cash is in the bank today?"),
    ("Cash", "burn", "Cash lost each month.", "How much cash do you use each month?"),
    ("Cash", "runway", "Months until the cash runs out.", "How many months of cash do you have today?"),
    ("Company", "headcount", "People who work there.", "How many people work full time?"),
    ("Company", "founded", "The year it started.", ""),
    ("Company", "market_size", "The deck's claim about total spending in its market.", ""),
]


def table(f: Facts, shown) -> list[Metric]:  # noqa: ANN001
    """Stated figures first, then ratios worked out from them. `shown` formats a topic the way the deck wrote it."""
    out: list[Metric] = []
    for group, topic, plain, ask in STATED:
        row = f.by.get(topic)
        if row is None and not ask:
            continue
        if row is None and topic == "growth" and (calc := _growth(f)):
            out.append(calc)
            continue
        period = row["period"] if row and row["period"] not in {None, "not stated"} else ""
        out.append(
            Metric(
                group,
                topic,
                LABELS[topic] + (f", {period}" if period else ""),
                plain,
                shown(topic) if row else "",
                "",
                (row["location"] or "") if row else "",
                row["status"] if row else "UNKNOWN",
                "" if row else ask,
            )
        )
    return out + _worked_out(f)


def _growth(f: Facts) -> Metric | None:
    value, _, how = f.growth()
    if value is None or how != "calculated":
        return None
    years = list(f.series("revenue"))[-2:]
    return Metric(
        "Sales",
        "growth",
        "Revenue growth",
        STATED[6][2],
        f"{value:,.0f}%",
        f"{years[1]} revenue against {years[0]}",
        "",
        "ESTIMATE",
    )


def _worked_out(f: Facts) -> list[Metric]:
    out: list[Metric] = []
    n = f.num

    def add(
        topic: str, name: str, plain: str, value: str, how: str, note: str = "", group: str = "Worked out by us"
    ) -> None:
        out.append(Metric(group, topic, name, plain, value, how, "", "ESTIMATE", "", note))

    pre = usd_m(f.by["valuation_pre"]) if n("valuation_pre") else None
    size = usd_m(f.by["round_size"]) if n("round_size") else None
    sales = crore(f.by["revenue"]) if n("revenue") else None
    sales_usd = sales * 10 / INR_PER_USD if sales else None
    if pre and sales_usd:
        add(
            "multiple",
            "Price against sales",
            "How many years of today's sales the price equals.",
            f"{pre / sales_usd:,.1f}x",
            "pre-money divided by yearly revenue",
            "Compare with similar companies before you judge it.",
        )
    if pre and size:
        add(
            "sold",
            "Share sold in this round",
            "What all new investors together would own.",
            f"{size / (pre + size):.0%}",
            "round divided by pre-money plus round",
        )
    if size and sales_usd:
        add(
            "raise_ratio",
            "Raise against sales",
            "How large the round is next to one year of sales.",
            f"{size / sales_usd:,.1f}x",
            "round divided by yearly revenue",
        )
    if sales and n("headcount"):
        add(
            "per_head",
            "Sales per person",
            "How much each employee brings in.",
            f"₹{sales * 100 / n('headcount'):,.1f} L",
            "yearly revenue divided by headcount",
        )
    if sales and n("customers"):
        add(
            "per_customer",
            "Sales per customer",
            "The average customer's yearly spend.",
            f"₹{sales * 100 / n('customers'):,.2f} L",
            "yearly revenue divided by customers",
        )
    if sales and n("ebitda_margin") is not None and "ebitda" not in f.by:
        add(
            "ebitda",
            "Operating profit",
            "Sales times the EBITDA margin.",
            f"₹{sales * n('ebitda_margin') / 100:,.1f} Cr",
            "yearly revenue times EBITDA margin",
        )
    if n("order_book") and sales:
        add(
            "cover",
            "Orders against sales",
            "How much of a year's sales is already ordered.",
            f"{crore(f.by['order_book']) / sales:.0%}",
            "order book divided by yearly revenue",
        )
    years = [(p, r) for p, r in f.series("revenue").items() if r["value"]]
    if len(years) >= 3 and years[0][1]["unit"] == years[-1][1]["unit"]:
        span = int(years[-1][0][2:6]) - int(years[0][0][2:6])
        rate = (years[-1][1]["value"] / years[0][1]["value"]) ** (1 / span) - 1
        add(
            "cagr",
            f"Average yearly growth, {years[0][0]} to {years[-1][0]}",
            "Smooths out good and bad years.",
            f"{rate:.0%}",
            "compound growth between the first and last year",
        )
    plan = {
        r["period"]: r
        for r in reversed(f.many("forecast_revenue"))
        if (r["period"] or "").startswith("FY") and r["value"]
    }
    if plan and sales:
        last = max(plan)
        add(
            "plan",
            f"Planned growth to {last}",
            "How many times larger the founders say sales will be.",
            f"{crore(plan[last]) / sales:,.1f}x",
            f"planned {last} revenue divided by revenue today",
        )
    if n("cash") and n("burn") and "runway" not in f.by:
        add(
            "runway",
            "Runway",
            "Months until the cash runs out.",
            f"{n('cash') / n('burn'):,.0f} months",
            "cash divided by monthly burn",
        )
    if n("gross_margin") is not None and sales:
        add(
            "gross_profit",
            "Gross profit",
            "Left after making the product, before salaries and rent.",
            f"₹{sales * n('gross_margin') / 100:,.1f} Cr",
            "yearly revenue times gross margin",
        )
    return out
