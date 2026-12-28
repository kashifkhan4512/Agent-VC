"""Quick answers to "what if", using the same model as the Excel file. Nothing here is saved."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .deal_model import SCENARIOS, Inputs, Result, run, weighted
from .inputs import _later_rounds, scenarios


@dataclass
class Outcome:
    moic: float
    irr: float | None
    loss: float
    ours: float  # share at entry
    exit_share: float
    by: dict[str, Result] = field(default_factory=dict)
    probs: dict[str, float] = field(default_factory=dict)


def today(rows: dict[str, sqlite3.Row]) -> dict[str, float]:
    """Where each slider starts: the values in the model."""
    b = {k: float(r["base"]) for k, r in rows.items()}
    to_cr = b["fx"] / 10
    return {
        "price": b["pre_usd"] * to_cr,
        "raise": b["round_usd"] * to_cr,
        "sales": b["cust0"] * b["arpc_lakh"] / 100,
        "speed": 100.0,
        "multiple": b["exit_multiple"],
        "loss": 100 * (1 - sum(float(rows["prob"][s]) for s in SCENARIOS)),
    }


LIMITS = {
    "price": (0.1, 1e5),
    "raise": (0.1, 1e5),
    "sales": (0.01, 1e5),
    "speed": (0.0, 500.0),
    "multiple": (0.1, 50.0),
    "loss": (0.0, 99.0),
}


def outcome(rows: dict[str, sqlite3.Row], **change: float) -> Outcome:
    """Run the three scenarios with some values changed. Prices are in INR crore, shares in percent."""
    start = today(rows)
    for key, value in change.items():
        low, high = LIMITS[key]
        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g}")
    xs: dict[str, Inputs] = scenarios(rows)
    fx = xs["base"]["fx"]
    if "price" in change or "raise" in change:
        pre, size = change.get("price", start["price"]) * 10 / fx, change.get("raise", start["raise"]) * 10 / fx
        cheque = xs["base"]["cheque_usd"]

        def put(key: str, bear: float, base: float, bull: float, _why: str) -> None:
            if rows[key]["status"] != "CONFIRMED":
                for s, v in zip(SCENARIOS, (bear, base, bull), strict=True):
                    xs[s][key] = v

        _later_rounds(put, pre + size)
        for x in xs.values():
            x["pre_usd"], x["round_usd"], x["cheque_usd"] = pre, size, min(cheque, size)
    if "sales" in change:
        for x in xs.values():
            x["arpc_lakh"] *= change["sales"] / start["sales"]
    if "speed" in change:
        for x in xs.values():
            x["new1"] *= change["speed"] / 100
    if "multiple" in change:
        for x in xs.values():
            x["exit_multiple"] *= change["multiple"] / start["multiple"]
    if "loss" in change:
        alive = sum(x["prob"] for x in xs.values())
        for x in xs.values():
            x["prob"] *= (1 - change["loss"] / 100) / alive
    results = {s: run(xs[s]) for s in SCENARIOS}
    probs = {s: xs[s]["prob"] for s in SCENARIOS}
    moic, irr = weighted(results, probs)
    return Outcome(
        moic,
        irr,
        1 - sum(probs.values()),
        results["base"].entry_ownership,
        results["base"].exit_ownership,
        results,
        probs,
    )


def price_curve(rows: dict[str, sqlite3.Row], points: int = 25) -> list[tuple[float, float]]:
    ask = today(rows)["price"]
    return [(p := ask * (0.25 + 1.75 * i / (points - 1)), outcome(rows, price=p).moic) for i in range(points)]


def price_for_hurdle(rows: dict[str, sqlite3.Row], hurdle: float) -> float | None:
    """The pre-money in INR crore at which the weighted return equals the hurdle."""
    low, high = 0.5, 2e4
    if outcome(rows, price=low).moic < hurdle or outcome(rows, price=high).moic > hurdle:
        return None
    for _ in range(50):
        mid = (low + high) / 2
        low, high = (mid, high) if outcome(rows, price=mid).moic > hurdle else (low, mid)
    return low


def grid(rows: dict[str, sqlite3.Row]) -> tuple[list[float], list[float], list[list[float]]]:
    """Weighted return for five prices and five exit multiples."""
    now = today(rows)
    prices, multiples = (
        [now["price"] * k for k in (0.5, 0.75, 1, 1.25, 1.5)],
        [now["multiple"] * k for k in (0.4, 0.7, 1, 1.4, 2)],
    )
    return prices, multiples, [[outcome(rows, price=p, multiple=m).moic for p in prices] for m in multiples]
