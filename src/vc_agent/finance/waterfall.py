"""Liquidation waterfall for 1x non-participating preferred shares."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Preferred:
    """One class. `rank` rises with later rounds, which are paid first under standard seniority."""

    name: str
    invested: float
    ownership: float
    rank: int

    @property
    def conversion_price(self) -> float:
        """Equity value per 100% ownership at which converting equals the preference."""
        return self.invested / self.ownership if self.ownership > 0 else 0.0


def conversion_point(cls: Preferred, classes: list[Preferred], common: float) -> float:
    """Exit equity above which this class converts, given that cheaper classes convert first."""
    price = cls.conversion_price
    unconverted = sum(c.invested for c in classes if c.conversion_price > price)
    sharing = common + sum(c.ownership for c in classes if c.conversion_price <= price)
    return unconverted + price * sharing


def waterfall(exit_equity: float, classes: list[Preferred], common: float, stacked: bool = False) -> dict[str, float]:
    """Split exit equity between preferred classes and common. Amounts always sum to the exit."""
    if exit_equity < 0 or common < 0:
        raise ValueError("exit equity and common ownership cannot be negative")
    total = common + sum(c.ownership for c in classes)
    if abs(total - 1) > 1e-6:
        raise ValueError(f"ownership must sum to 1, got {total:.6f}")
    held = [c for c in classes if exit_equity <= conversion_point(c, classes, common)]
    converted = [c for c in classes if c not in held]
    pay: dict[str, float] = {}
    left = exit_equity
    if stacked:
        for c in sorted(held, key=lambda c: -c.rank):
            pay[c.name] = min(left, c.invested)
            left -= pay[c.name]
    else:
        owed = sum(c.invested for c in held)
        share = min(1.0, exit_equity / owed) if owed else 0.0
        for c in held:
            pay[c.name] = c.invested * share
        left -= owed * share
    sharing = common + sum(c.ownership for c in converted)
    for c in converted:
        pay[c.name] = left * c.ownership / sharing
    pay["Common"] = left * common / sharing if sharing else 0.0
    return pay
