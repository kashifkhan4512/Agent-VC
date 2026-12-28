"""Argues against the deal. It works from the evidence and the model, and does not read the recommendation."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from ..finance import inputs as deal_inputs
from ..finance.deal_model import SCENARIOS, Inputs
from . import diligence
from .facts import LABELS, Facts, show
from .recommend import weighted_moic


@dataclass(frozen=True)
class BreakPoint:
    name: str
    change: float | None  # fraction, e.g. -0.18. None means no change within range moves the answer
    text: str


@dataclass
class Challenge:
    bear: list[str]
    bull: list[str]
    breaks: list[BreakPoint]
    premortem: list[tuple[str, str]]
    hard: list[tuple[str, str]]
    unproven: list[str]
    survives: str
    analogue: str = "Not found. No failed comparable with a checked source has been added yet."
    moic: float = 0.0
    hurdle: float = 0.0
    notes: list[str] = field(default_factory=list)


def _scaled(xs: dict[str, Inputs], keys: tuple[str, ...], k: float) -> dict[str, Inputs]:
    return {s: {**x, **{key: x[key] * k for key in keys}} for s, x in xs.items()}


LEVERS: list[tuple[str, Callable[[dict[str, Inputs], float], dict[str, Inputs]]]] = [
    ("Exit multiple", lambda xs, k: _scaled(xs, ("exit_multiple",), k)),
    ("New customers won each year", lambda xs, k: _scaled(xs, ("new1",), k)),
    ("Revenue per customer", lambda xs, k: _scaled(xs, ("arpc_lakh",), k)),
    ("Entry pre-money", lambda xs, k: _scaled(xs, ("pre_usd",), k)),
    (
        "Chance of the bull case",
        lambda xs, k: {s: {**x, "prob": x["prob"] * (k if s == "bull" else 1)} for s, x in xs.items()},
    ),
]


def break_points(xs: dict[str, Inputs], hurdle: float) -> list[BreakPoint]:
    """Smallest single change that moves the weighted MOIC across the hurdle, nearest first."""
    now = weighted_moic(xs)[0]
    out: list[BreakPoint] = []
    for name, move in LEVERS:

        def gap(k: float, move: Callable = move) -> float:
            return weighted_moic(move(xs, k))[0] - hurdle

        top = (
            1 / xs["bull"]["prob"] * (1 - xs["bear"]["prob"] - xs["base"]["prob"]) if name.startswith("Chance") else 5.0
        )
        grid = [0.01 + (top - 0.01) * i / 160 for i in range(161)]
        near = min((k for k in _crossings(gap, grid)), key=lambda k: abs(k - 1), default=None)
        verb = "falls below" if now >= hurdle else "reaches"
        if near is None:
            out.append(
                BreakPoint(
                    name, None, f"No change in this alone {('breaks' if now >= hurdle else 'rescues')} the return."
                )
            )
        else:
            pct = near - 1
            out.append(
                BreakPoint(
                    name,
                    pct,
                    f"The return {verb} the {hurdle:.1f}x hurdle if this is {abs(pct):.0%} {'lower' if pct < 0 else 'higher'}.",
                )
            )
    return sorted(out, key=lambda b: abs(b.change) if b.change is not None else 99)


def _crossings(gap: Callable[[float], float], grid: list[float]) -> list[float]:
    values = [gap(k) for k in grid]
    found = []
    for a, b, x, y in zip(grid, grid[1:], values, values[1:], strict=False):
        if x * y <= 0:
            for _ in range(40):
                mid = (a + b) / 2
                if gap(mid) * x > 0:
                    a = mid
                else:
                    b = mid
            found.append((a + b) / 2)
    return found


def run(con: sqlite3.Connection, company_id: int) -> Challenge:
    f = Facts(con, company_id)
    deal_inputs.ensure_inputs(con, company_id)
    xs = deal_inputs.scenarios(deal_inputs.load(con, company_id))
    flags = diligence.red_flags(con, f)
    moic, hurdle = weighted_moic(xs)[0], xs["base"]["hurdle"]
    breaks = break_points(xs, hurdle)
    unproven = [
        f"{LABELS[t]}: {show(r)} (claim {r['id']})"
        for t, r in f.by.items()
        if r["value"] is not None and r["status"] == "FOUNDER_CLAIM"
    ]
    bear = [x.description for x in flags[:4]]
    growth, _, how = f.growth()
    bull = []
    if growth is not None:
        bull.append(f"Revenue grew {growth:.0f}% in the last year ({how}).")
    for t in ("nrr", "gross_margin", "payback", "ip"):
        if t in f.by:
            bull.append(f"{LABELS[t]}: {show(f.by[t])}.".replace("..", "."))
    if f.text("why_now"):
        bull.append(f"Why now: {f.text('why_now')}")
    nearest = next((b for b in breaks if b.change is not None), None)
    top = flags[0]
    stories = [
        (
            "Growth was not real",
            "New customers were pilots that did not renew. Watch: renewals as a share of customers due, every month.",
        ),
        (
            "The next round did not come",
            "Burn ran ahead of proof. Watch: months of cash, with a decision at nine months.",
        ),
        (
            "A larger company gave it away",
            "An incumbent bundled the feature for free. Watch: win rate against named competitors.",
        ),
    ]
    hard = [
        (f"What if this is the whole story: {top.description}", top.mitigation),
        ("Which single number would change your mind?", f"{nearest.name}. {nearest.text}" if nearest else "OPEN"),
        ("What have you verified yourself, not read in the deck?", _verified(f)),
        ("Can this return the fund?", "See the Returns tab: exit value needed to return the fund."),
        ("Why has nobody else funded this at this price?", "OPEN. Ask the founder who has declined and why."),
    ]
    if deal_inputs.gaps(deal_inputs.load(con, company_id)):
        survives = "CANNOT SAY YET"
    elif moic < hurdle:
        survives = "NO"
    elif unproven or any(x.rank >= 15 for x in flags):
        survives = "ONLY WITH CONDITIONS"
    else:
        survives = "YES"
    return Challenge(bear, bull[:4], breaks, stories, hard, unproven, survives, moic=moic, hurdle=hurdle)


def _verified(f: Facts) -> str:
    good = [LABELS[t].lower() for t, r in f.by.items() if r["status"] == "VERIFIED"]
    return (
        f"Verified: {', '.join(good)}. Everything else is the founder's word."
        if good
        else "OPEN. Nothing is independently verified yet."
    )


__all__ = ["SCENARIOS", "Challenge", "break_points", "run"]
