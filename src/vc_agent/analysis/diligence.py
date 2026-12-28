"""Diligence pack: beliefs, evidence log, red flags, requests, questions and expert referrals."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ..core import repo
from .facts import LABELS, Facts, arithmetic_checks, show

AREAS = {
    "Team": ["founder"],
    "Market": ["market_size", "why_now"],
    "Product": ["product", "ip"],
    "Competition": ["competition"],
    "Customers": ["customers", "churn", "nrr", "top_customer_share"],
    "Financials": ["revenue", "arr", "growth", "gross_margin", "cac", "payback", "burn", "cash", "runway"],
    "Legal": ["regulatory"],
    "Deal": ["round_size", "valuation_pre", "stage"],
}
BELIEFS = [
    (
        "Customers keep paying and growth is real",
        "We are wrong if filed revenue is more than 5% below the deck, or yearly churn is above 20%",
        ["revenue", "churn"],
    ),
    (
        "Each customer makes money within a year",
        "We are wrong if payback with salaries included is over 18 months, or gross margin is under 50%",
        ["payback", "gross_margin"],
    ),
    (
        "The market has enough paying buyers",
        "We are wrong if a bottom-up count of buyers times price is under $500M a year",
        ["market_size"],
    ),
    (
        "The product stays hard to copy",
        "We are wrong if two customers say they would switch for a 20% lower price",
        ["ip", "product"],
    ),
    (
        "This team can build a large company",
        "We are wrong if reference calls raise the same concern twice",
        ["founder"],
    ),
]
SECTOR_RULES = {
    "fintech": (
        "RBI rules may require a licence or a regulated lending partner",
        "Confirm licence status with counsel and the partner bank",
    ),
    "health": (
        "Medical software may need CDSCO approval and clinical evidence",
        "Get a regulatory opinion before signing",
    ),
    "defence": (
        "Defence sales need licences, long trials and government budgets, and exports are restricted",
        "Confirm licences, order status and foreign-investment limits with counsel",
    ),
    "esports": (
        "Online gaming rules in India have changed and sponsorship income is uneven",
        "Get a legal view and signed sponsor contracts",
    ),
    "education": (
        "Government buyers pay slowly and schools buy once a year",
        "Check receivable days and renewal dates",
    ),
    "consumer": ("Seasonal sales and food safety rules can hurt margins", "Review monthly sales, returns and licences"),
    "gaming": ("Real-money gaming faces central and state legal limits", "Do not proceed without a legal opinion"),
    "deeptech": (
        "Safety certification and long hardware cycles can delay revenue",
        "Ask a technical expert to review certification plans",
    ),
    "commerce": ("Thin margins and credit to retailers can hide losses", "Review ageing of receivables by retailer"),
}


@dataclass(frozen=True)
class Flag:
    description: str
    severity: int
    likelihood: int
    mitigation: str
    deal_breaker: bool
    expert: str | None = None
    claim_id: int | None = None

    @property
    def rank(self) -> int:
        return self.severity * self.likelihood


def ensure_beliefs(con: sqlite3.Connection, company_id: int) -> None:
    """Propose five beliefs once. The investor can edit them."""
    if repo.one(con, "SELECT 1 FROM beliefs WHERE company_id = ?", (company_id,)):
        return
    with con:
        for statement, test, topics in BELIEFS:
            cur = con.execute(
                "INSERT INTO beliefs(company_id, statement, disproof_test) VALUES (?,?,?)",
                (company_id, statement, test),
            )
            con.executemany("INSERT INTO belief_topics VALUES (?,?)", [(cur.lastrowid, t) for t in topics])


def update_verdicts(con: sqlite3.Connection, f: Facts) -> list[sqlite3.Row]:
    """BROKEN if an outside source overturned the founder's figure, HOLDING if every linked fact is verified, else OPEN."""
    with con:
        for b in repo.rows(con, "SELECT * FROM beliefs WHERE company_id = ?", (f.company_id,)):
            topics = [
                r["topic"] for r in repo.rows(con, "SELECT topic FROM belief_topics WHERE belief_id = ?", (b["id"],))
            ]
            broken = any(c["topic"] in topics and _overturned(f, c) for c in conflicts(con, f.company_id))
            proven = bool(topics) and all(t in f.by and f.by[t]["status"] == "VERIFIED" for t in topics)
            verdict = "BROKEN" if broken else "HOLDING" if proven else "OPEN"
            con.execute("UPDATE beliefs SET verdict = ? WHERE id = ?", (verdict, b["id"]))
    return repo.rows(con, "SELECT * FROM beliefs WHERE company_id = ? ORDER BY id", (f.company_id,))


def conflicts(con: sqlite3.Connection, company_id: int) -> list[sqlite3.Row]:
    return repo.rows(con, "SELECT * FROM conflicts WHERE company_id = ? ORDER BY id", (company_id,))


def _overturned(f: Facts, conflict: sqlite3.Row) -> bool:
    chosen = next((c for c in f.all if c["id"] == conflict["relied_on"]), None)
    return bool(chosen and chosen["status"] == "VERIFIED")


def red_flags(con: sqlite3.Connection, f: Facts) -> list[Flag]:
    """Rule-based flags, most serious first."""
    out: list[Flag] = []
    by_id = {c["id"]: c for c in f.all}
    for c in conflicts(con, f.company_id):
        good = by_id[c["relied_on"]]
        bad = by_id[c["claim_a"] if c["relied_on"] == c["claim_b"] else c["claim_b"]]
        label = LABELS.get(c["topic"], c["topic"])
        if good["source_id"] == bad["source_id"]:
            when = "" if good["period"] == "not stated" else f" for {good['period']}"
            out.append(
                Flag(
                    f"The deck gives two figures for {label.lower()}{when}: {show(good)} on {good['location']} and {show(bad)} on {bad['location']}.",
                    3,
                    4,
                    "Ask which one is right, and which plan the price is based on.",
                    False,
                    None,
                    good["id"],
                )
            )
            continue
        out.append(
            Flag(
                f"{label} for {good['period']} differs: {show(bad)} in '{bad['source_title']}', {show(good)} in '{good['source_title']}'.",
                5 if good["status"] == "VERIFIED" else 3,
                5 if good["status"] == "VERIFIED" else 3,
                "Ask the founder to reconcile both figures in writing before any term sheet.",
                False,
                "ACCOUNTANT",
                good["id"],
            )
        )
    for check in arithmetic_checks(f):
        if not check.ok:
            out.append(
                Flag(
                    f"{check.problem}. {check.detail}",
                    4,
                    4,
                    "Get the working file behind the slide.",
                    False,
                    "ACCOUNTANT",
                    check.claim_ids[0] if check.claim_ids else None,
                )
            )
    history = list(f.series("revenue").values())
    for a, b in zip(history, history[1:], strict=False):
        if a["unit"] == b["unit"] and a["value"] and b["value"] < 0.95 * a["value"]:
            out.append(
                Flag(
                    f"Revenue fell {1 - b['value'] / a['value']:.0%} in {b['period']}.",
                    3,
                    3,
                    "Ask what happened, and why it will not happen again.",
                    False,
                    None,
                    b["id"],
                )
            )
    plan, orders = f.by.get("forecast_revenue"), f.by.get("order_book")
    if plan and orders and plan["unit"] == orders["unit"] and orders["value"] < 0.6 * plan["value"]:
        out.append(
            Flag(
                f"The order book ({show(orders)}) covers {orders['value'] / plan['value']:.0%} of the revenue planned for {plan['period']} ({show(plan)}).",
                4,
                3,
                "Ask for the dated pipeline behind the rest.",
                False,
                None,
                orders["id"],
            )
        )
    if history and plan and history[-1]["unit"] == plan["unit"] and plan["value"] > 2 * history[-1]["value"]:
        out.append(
            Flag(
                f"Revenue is planned to grow {plan['value'] / history[-1]['value']:.1f} times in one year.",
                3,
                3,
                "Rebuild the plan from signed orders and capacity.",
                False,
                None,
                plan["id"],
            )
        )
    share, runway, churn = f.num("top_customer_share"), f.num("runway"), f.num("churn")
    if share is not None and share >= 25:
        out.append(
            Flag(
                f"Largest customer is {share:.0f}% of revenue.",
                4,
                3,
                "Read the contract and speak to that customer.",
                False,
                None,
                f.cid("top_customer_share"),
            )
        )
    if runway is not None and runway < 9:
        out.append(
            Flag(
                f"Only {runway:.0f} months of runway, so the founder negotiates under pressure.",
                4,
                4,
                "Check the bank balance and any bridge terms.",
                False,
                "ACCOUNTANT",
                f.cid("runway"),
            )
        )
    if churn is None and f.num("nrr") is None:
        out.append(
            Flag("Retention is not disclosed.", 4, 3, "Request a customer list with start and end dates.", False)
        )
    elif churn is not None and churn > 25:
        out.append(
            Flag(f"Annual churn is {churn:.0f}%.", 4, 4, "Review churn reasons by cohort.", False, None, f.cid("churn"))
        )
    if f.by.get("revenue") is not None and f.by["revenue"]["status"] != "VERIFIED":
        out.append(
            Flag(
                "Revenue is supported only by the founder.",
                4,
                3,
                "Match filed accounts, GST returns and bank receipts.",
                False,
                "ACCOUNTANT",
                f.cid("revenue"),
            )
        )
    if len(f.many("founder")) == 1:
        out.append(
            Flag(
                "Single founder.",
                3,
                3,
                "Agree a hiring plan for the missing senior role.",
                False,
                None,
                f.cid("founder"),
            )
        )
    if rule := SECTOR_RULES.get(f.company["sector"] or ""):
        out.append(
            Flag(
                rule[0] + ".",
                5 if f.company["sector"] == "gaming" else 3,
                3,
                rule[1] + ".",
                f.company["sector"] == "gaming",
                "TECHNICAL" if f.company["sector"] == "deeptech" else "LAWYER",
            )
        )
    out.append(
        Flag(
            "IP assignment, cap table and related-party dealings have not been seen.",
            4,
            2,
            "Make signed IP assignment a condition of closing.",
            False,
            "LAWYER",
        )
    )
    if repo.one(
        con, "SELECT 1 FROM documents WHERE company_id=? AND warnings_json LIKE '%INJECTION%'", (f.company_id,)
    ):
        out.append(
            Flag(
                "The deck contains hidden text that tries to instruct an AI reader. It had no effect on the score.",
                4,
                3,
                "Ask the founder about it. It is a trust question.",
                False,
            )
        )
    return sorted(out, key=lambda x: -x.rank)


def save_flags(con: sqlite3.Connection, company_id: int, flags: list[Flag]) -> None:
    with con:
        con.execute("DELETE FROM red_flags WHERE company_id = ?", (company_id,))
        con.executemany(
            "INSERT INTO red_flags(company_id,claim_id,description,severity,likelihood,mitigation,deal_breaker,needs_expert)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [
                (
                    company_id,
                    x.claim_id,
                    x.description,
                    x.severity,
                    x.likelihood,
                    x.mitigation,
                    int(x.deal_breaker),
                    x.expert,
                )
                for x in flags
            ],
        )


def data_room_requests(f: Facts) -> list[tuple[str, str, str]]:
    """What to request, why, and how urgent."""
    want = [
        ("Audited accounts and MCA filings for 3 years", "revenue", "Verify revenue and losses"),
        ("GST returns and bank statements for 18 months", "revenue", "Match money received to revenue"),
        ("Monthly revenue by customer since launch", "churn", "Calculate retention and concentration ourselves"),
        ("CAC working by channel, with salaries", "payback", "Check payback"),
        ("Top 10 customer contracts", "top_customer_share", "Renewal dates and exit clauses"),
        ("Cap table with ESOP, SAFEs and convertible notes", "valuation_pre", "Model true ownership"),
        ("IP assignment from founders, staff and contractors", "ip", "The company must own its product"),
        ("Litigation, tax notices and related-party list", "regulatory", "Hidden liabilities"),
    ]
    return [
        (item, why, "Later" if (f.by.get(t) is not None and f.by[t]["status"] == "VERIFIED") else "Now")
        for item, t, why in want
    ]


def founder_questions(f: Facts, flags: list[Flag]) -> list[str]:
    out = [
        f"{x.description} What explains this?"
        for x in flags
        if x.rank >= 12 and "not disclosed" not in x.description and "supported only" not in x.description
    ][:3]
    if f.by.get("revenue") is None:
        out.append("What was revenue in each of the last three years?")
    elif f.by["revenue"]["status"] != "VERIFIED":
        out.append("Can you share filed accounts, GST returns and bank receipts that show the revenue?")
    for topic, q in (
        ("churn", "Which customers left in the last 12 months, and why?"),
        ("competition", "Which deal did you lose most recently, and to whom?"),
        ("payback", "How do you calculate CAC, and does it include salaries?"),
        ("market_size", "How many companies could sign this year at today's price?"),
        ("why_now", "What changed that makes this possible now and not three years ago?"),
    ):
        if topic not in f.by:
            out.insert(min(3, len(out)), q)
        else:
            out.append(q)
    return list(dict.fromkeys(out))[:8]


CALL_GUIDE = {
    "Customer": [
        "What did you use before, and what made you switch?",
        "Who uses it, how often, and what happens if it stops working?",
        "What do you pay, and at what price would you leave?",
        "What nearly stopped you from buying?",
        "Will you renew? What would change that?",
    ],
    "Founder reference": [
        "How do you know them, and for how long?",
        "Tell me about a time they were wrong. What did they do?",
        "Who should their next hire be, to cover what they lack?",
        "Would you work for them or invest your own money?",
    ],
}


def coverage(f: Facts) -> list[tuple[str, int, int, int]]:
    """Per area: facts verified, claimed only, and missing."""
    out = []
    for area, topics in AREAS.items():
        have = [f.by[t] for t in topics if t in f.by]
        ok = sum(r["status"] == "VERIFIED" for r in have)
        out.append((area, ok, len(have) - ok, len(topics) - len(have)))
    return out
