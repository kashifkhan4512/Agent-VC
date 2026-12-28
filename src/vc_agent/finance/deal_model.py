"""Independent Python version of the Excel model. The two must agree before a deck is built."""

from __future__ import annotations

from dataclasses import dataclass, field

from .waterfall import Preferred, waterfall

YEARS = 7
SCENARIOS = ("bear", "base", "bull")
ROUNDS = ("A", "B", "C")
Inputs = dict[str, float]


@dataclass
class Result:
    """Outputs of one scenario. Money is USD million unless the name says otherwise."""

    revenue_cr: list[float] = field(default_factory=list)
    customers: list[float] = field(default_factory=list)
    cash_cr: list[float] = field(default_factory=list)
    entry_ownership: float = 0.0
    exit_ownership: float = 0.0
    exit_value: float = 0.0
    proceeds: float = 0.0
    invested: float = 0.0
    moic: float = 0.0
    irr: float | None = None
    outlays: list[float] = field(default_factory=list)
    flows: list[float] = field(default_factory=list)


def irr(flows: list[float]) -> float | None:
    """Annual IRR by bisection. None when nothing comes back."""
    if not any(f > 0 for f in flows) or not any(f < 0 for f in flows):
        return None

    def npv(rate: float) -> float:
        return sum(f / (1 + rate) ** t for t, f in enumerate(flows))

    low, high = -0.9999, 100.0
    for _ in range(300):
        mid = (low + high) / 2
        low, high = (mid, high) if npv(mid) > 0 else (low, mid)
    return (low + high) / 2


def revenue_build(x: Inputs) -> tuple[list[float], list[float], list[float]]:
    """Return customers at year end, revenue in INR crore, and new customers per year."""
    closing, growth, new = x["cust0"], x["new_growth"], x["new1"]
    price = x["arpc_lakh"]
    ends, revenue, added = [], [], []
    for year in range(1, YEARS + 1):
        if year > 1:
            new *= 1 + growth
            growth *= x["growth_fade"]
            price *= 1 + x["arpc_growth"]
        opening = closing
        closing = opening + new - opening * x["churn"]
        ends.append(closing)
        added.append(new)
        revenue.append((opening + closing) / 2 * price / 100)
    return ends, revenue, added


def run(x: Inputs, exit_value: float | None = None, extra_dilution: float = 0.0) -> Result:
    """Run one scenario. `exit_value` and `extra_dilution` support sensitivities."""
    out = Result()
    out.customers, out.revenue_cr, added = revenue_build(x)
    cash, opex = x["cash0_cr"] + x["round_usd"] * x["fx"] / 10, x["opex0_cr"]
    for i in range(YEARS):
        if i:
            opex *= 1 + x["opex_growth"]
        raised = sum(x[f"{r}_raise"] for r in ROUNDS if round(x[f"{r}_year"]) == i + 1) * x["fx"] / 10
        cash += out.revenue_cr[i] * x["gross_margin"] - added[i] * x["cac_lakh"] / 100 - opex + raised
        out.cash_cr.append(cash)

    post = x["pre_usd"] + x["round_usd"]
    owns = {"Seed": x["round_usd"] / post}
    out.entry_ownership = ours = x["cheque_usd"] / post
    ours_a, follow = 0.0, 0.0
    out.flows = [-x["cheque_usd"]] + [0.0] * YEARS
    for r in ROUNDS:
        raised = x[f"{r}_raise"]
        sold = raised / (x[f"{r}_pre"] + raised) if raised else 0.0
        if r == "A":
            follow = x["prorata_a"] * ours * x["A_raise"]
        keep = 1 - sold - x[f"{r}_pool"]
        owns = {k: v * keep for k, v in owns.items()} | {r: sold}
        ours, ours_a = ours * keep, ours_a * keep
        if r == "A" and x["A_raise"]:
            ours_a = sold * follow / x["A_raise"]
    owns = {k: v * (1 - extra_dilution) for k, v in owns.items()}
    out.exit_ownership = (ours + ours_a) * (1 - extra_dilution)

    year = round(x["exit_year"])
    if exit_value is None:
        exit_value = out.revenue_cr[year - 1] * 10 / x["fx"] * x["exit_multiple"]
    out.exit_value = exit_value
    equity = max(0.0, exit_value * (1 - x["exit_costs"]) - x["exit_debt"])
    invested = {"Seed": x["round_usd"], **{r: x[f"{r}_raise"] for r in ROUNDS}}
    classes = [Preferred(k, invested[k], owns[k], i) for i, k in enumerate(owns)]
    pay = waterfall(equity, classes, 1 - sum(owns.values()), stacked=round(x["seniority"]) == 2)
    out.proceeds = pay["Seed"] * x["cheque_usd"] / x["round_usd"]
    if x["A_raise"]:
        out.proceeds += pay["A"] * follow / x["A_raise"]
    out.flows[round(x["A_year"])] -= follow
    out.invested = x["cheque_usd"] + follow
    out.outlays = list(out.flows)
    out.flows[year] += out.proceeds
    out.moic = out.proceeds / out.invested
    out.irr = irr(out.flows)
    return out


def weighted(results: dict[str, Result], probs: dict[str, float]) -> tuple[float, float | None]:
    """Probability-weighted MOIC and the IRR of the weighted cash flows (never an average of IRRs).

    The remaining probability is a write-off: the cheque and the base-case follow-on are lost.
    """
    lost = 1 - sum(probs.values())
    if lost < -1e-9:
        raise ValueError("probabilities exceed 100%")
    base = results["base"]
    flows = [f * lost for f in base.outlays]
    for name, p in probs.items():
        flows = [a + p * b for a, b in zip(flows, results[name].flows, strict=True)]
    cost = sum(p * results[n].invested for n, p in probs.items()) + lost * base.invested
    back = sum(p * results[n].proceeds for n, p in probs.items())
    return back / cost, irr(flows)
