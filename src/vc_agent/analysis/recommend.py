"""Turns evidence and returns into one of three words, a conviction level and conditions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from ..finance import deal_model
from ..finance import inputs as deal_inputs
from ..finance.deal_model import SCENARIOS, Inputs
from . import diligence
from .facts import INR_PER_USD, LABELS, Facts, show

KEY_FACTS = ("revenue", "customers", "churn", "gross_margin", "cac", "cash")


@dataclass
class Decision:
    word: str  # INVEST, INVEST WITH CONDITIONS, PASS, PRICE NEEDED or NOT ENOUGH FACTS
    conviction: str
    why: str
    conditions: list[str] = field(default_factory=list)
    moic: float = 0.0
    hurdle: float = 0.0
    verified: int = 0
    total: int = 0
    gaps: dict[str, str] = field(default_factory=dict)


def weighted_moic(xs: dict[str, Inputs]) -> tuple[float, float | None]:
    results = {s: deal_model.run(xs[s]) for s in SCENARIOS}
    return deal_model.weighted(results, {s: xs[s]["prob"] for s in SCENARIOS})


def decide(con: sqlite3.Connection, f: Facts, flags: list[diligence.Flag], excluded: bool) -> Decision:
    """The rule: exclusions and deal-breakers first, then the return hurdle, then what is still unproven."""
    rows = deal_inputs.load(con, f.company_id)
    xs = deal_inputs.scenarios(rows)
    moic, _ = weighted_moic(xs)
    hurdle = xs["base"]["hurdle"]
    known = [t for t in KEY_FACTS if t in f.by]
    ok = [t for t in known if f.by[t]["status"] == "VERIFIED"]
    share = len(ok) / len(KEY_FACTS)
    d = Decision(
        "",
        "HIGH" if share >= 0.8 else "MEDIUM" if share >= 0.4 else "LOW",
        "",
        [],
        moic,
        hurdle,
        len(ok),
        len(KEY_FACTS),
        deal_inputs.gaps(rows),
    )
    if excluded or any(x.deal_breaker for x in flags):
        d.word, d.why = "PASS", "A hard exclusion or deal-breaker applies, whatever the return."
        return d
    if d.gaps:
        names = " or ".join(LABELS[t].lower() for t in d.gaps)
        d.conditions = [f"Ask the founder for the {LABELS[t].lower()}, with a document that shows it." for t in d.gaps]
        if d.gaps == {"valuation_pre": "SOLVED"}:
            most = xs["base"]["pre_usd"]
            d.word, d.why = (
                "PRICE NEEDED",
                f"The deck gives no price. On our assumptions, the most we could pay is ₹{most * INR_PER_USD / 10:,.1f} crore"
                f" (${most:,.1f}M) before the new money.",
            )
        else:
            d.word, d.why = (
                "NOT ENOUGH FACTS",
                f"The deck does not give the {names}. The model uses examples instead, so its return is not a result.",
            )
        return d
    if moic < hurdle:
        d.word, d.why = "PASS", "The probability-weighted return is below our hurdle at this price."
        d.conditions = ["Reopen if the price falls, or if new evidence supports faster growth."]
        return d
    unproven = [t for t in KEY_FACTS if t not in ok]
    d.conditions = [
        f"An outside source confirms {LABELS[t].lower() if not LABELS[t].isupper() else LABELS[t]}"
        + (f" at or near {show(f.by[t])}." if t in f.by else ", which the deck does not give.")
        for t in unproven[:3]
    ]
    d.conditions += [x.mitigation for x in flags if x.rank >= 12 and "IP" not in x.mitigation][:1] + [
        "Signed IP assignment and a clean cap table."
    ]
    d.conditions = list(dict.fromkeys(d.conditions))
    if unproven or any(x.rank >= 15 for x in flags):
        d.word, d.why = (
            "INVEST WITH CONDITIONS",
            "The return clears our hurdle, but it rests on facts only the founder has given us.",
        )
    else:
        d.word, d.why, d.conditions = (
            "INVEST",
            "The return clears our hurdle and the key facts are independently confirmed.",
            d.conditions[-1:],
        )
    return d
