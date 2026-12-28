"""Portfolio updates, ratings, alerts and follow-on view."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date

from ..core import repo
from ..core.config import scoring
from ..ingest import extract
from ..ingest.parse import Document

KEY = ("revenue", "cash", "burn", "gross_margin", "headcount")
PLAN = {"revenue": 1, "burn": -1}  # +1: higher than plan is good


@dataclass
class Holding:
    company_id: int
    name: str
    sector: str
    rating: str = "GREEN"
    alerts: list[tuple[str, str]] = field(default_factory=list)
    metrics: dict[str, sqlite3.Row] = field(default_factory=dict)
    history: dict[str, list[sqlite3.Row]] = field(default_factory=dict)
    runway: float | None = None
    plan_gap: float | None = None
    last_update: str | None = None
    days_since: int | None = None
    row: sqlite3.Row | None = None
    moic: float = 0.0
    advice: str = ""
    board_questions: list[str] = field(default_factory=list)


def record_update(
    con: sqlite3.Connection, company_id: int, doc: Document, locator: str, received: str, as_of: str
) -> int:
    """Store the figures in one founder update. `as_of` is the end of the month they describe."""
    source = repo.add_source(con, company_id, "founder_update", doc.filename, locator, received, doc.sha256)
    count = 0
    for f in extract.extract_metrics(doc.pages):
        if f.value is None or not extract.excerpt_is_real(f, doc.pages):
            continue
        name = f"plan_{f.topic}" if "plan" in f.excerpt.lower() and f.topic in PLAN else f.topic
        if repo.one(
            con,
            "SELECT 1 FROM portfolio_metrics WHERE company_id=? AND metric=? AND as_of=?",
            (company_id, name, as_of),
        ):
            continue
        repo.insert(
            con,
            "portfolio_metrics",
            {
                "company_id": company_id,
                "metric": name,
                "value": f.value,
                "unit": f.unit,
                "as_of": as_of,
                "source_id": source,
            },
        )
        count += 1
    repo.insert(
        con,
        "portfolio_events",
        {
            "company_id": company_id,
            "kind": "UPDATE_RECEIVED",
            "detail": doc.filename,
            "on_date": received,
            "source_id": source,
        },
    )
    if any(w in doc.text.lower() for w in ("has left", "is leaving", "has resigned", "stepped down")):
        line = next(
            ln
            for ln in doc.text.splitlines()
            if any(w in ln.lower() for w in ("has left", "is leaving", "has resigned", "stepped down"))
        )
        repo.insert(
            con,
            "portfolio_events",
            {
                "company_id": company_id,
                "kind": "LEADER_LEFT",
                "detail": line.strip()[:300],
                "on_date": received,
                "source_id": source,
            },
        )
    return count


def holding(con: sqlite3.Connection, company_id: int, today: date | None = None) -> Holding:
    """Current view of one holding. Old figures are kept but marked, and never count as current."""
    today, cfg = today or date.today(), scoring()
    c = repo.company(con, company_id)
    h = Holding(company_id, c["brand_name"], c["sector"] or "")
    h.row = repo.one(con, "SELECT * FROM holdings WHERE company_id = ?", (company_id,))
    if h.row is None:
        raise repo.NotFoundError(f"{h.name} is not a portfolio company")
    h.moic = h.row["fair_value_usd_m"] / h.row["cost_usd_m"]
    h.metrics = {
        r["metric"]: r for r in repo.rows(con, "SELECT * FROM v_latest_metrics WHERE company_id = ?", (company_id,))
    }
    for r in repo.rows(con, "SELECT * FROM portfolio_metrics WHERE company_id = ? ORDER BY as_of", (company_id,)):
        h.history.setdefault(r["metric"], []).append(r)
    last = repo.one(
        con,
        "SELECT max(on_date) AS d FROM portfolio_events WHERE company_id=? AND kind='UPDATE_RECEIVED'",
        (company_id,),
    )
    h.last_update = last["d"] if last else None
    h.days_since = (today - date.fromisoformat(h.last_update)).days if h.last_update else None
    _rate(con, h, cfg["alerts"], cfg["staleness_days"])
    _advise(h)
    return h


def _rate(con: sqlite3.Connection, h: Holding, limits: dict, stale_after: int) -> None:
    red, amber = "RED", "AMBER"
    burns = [r["value"] for r in h.history.get("burn", [])][-3:]
    cash = h.metrics.get("cash")
    if cash and burns:
        average = sum(burns) / len(burns)
        h.runway = cash["value"] / average if average > 0 else None
        if h.runway is not None and h.runway < limits["runway_months_min"]:
            h.alerts.append((red, f"Runway {h.runway:.1f} months, below {limits['runway_months_min']}"))
    actual, plan = h.history.get("revenue", []), {r["as_of"]: r["value"] for r in h.history.get("plan_revenue", [])}
    gaps = [(r["value"] / plan[r["as_of"]] - 1) * 100 for r in actual if plan.get(r["as_of"])]
    if gaps:
        h.plan_gap = gaps[-1]
        if gaps[-1] < -limits["plan_miss_pct"]:
            twice = len(gaps) > 1 and gaps[-2] < -limits["plan_miss_pct"]
            h.alerts.append(
                (
                    red if twice else amber,
                    f"Revenue {abs(gaps[-1]):.0f}% below plan" + (" for a second month" if twice else ""),
                )
            )
    if h.days_since is None:
        h.alerts.append((amber, "No update has ever been received"))
    elif h.days_since - 30 >= limits["update_late_days"]:  # updates are monthly, so due 30 days after the last
        h.alerts.append((amber, f"Update {h.days_since - 30} days late"))
    for e in repo.rows(
        con,
        "SELECT * FROM portfolio_events WHERE company_id=? AND kind='LEADER_LEFT' AND on_date >= date('now','-120 day')",
        (h.company_id,),
    ):
        h.alerts.append((red, f"Key leader left: {e['detail']}"))
    missing = [m for m in KEY if m not in h.metrics]
    old = [m for m in KEY if m in h.metrics and h.metrics[m]["age_days"] > stale_after]
    if missing:
        h.alerts.append((amber, f"Never reported: {', '.join(missing).replace('_', ' ')}"))
    if old:
        h.alerts.append((amber, f"Out of date: {', '.join(old).replace('_', ' ')}"))
    levels = {level for level, _ in h.alerts}
    h.rating = red if red in levels else amber if levels else "GREEN"


def _advise(h: Holding) -> None:
    revenue = h.history.get("revenue", [])
    growth = (
        (revenue[-1]["value"] / revenue[0]["value"] - 1) * 100 if len(revenue) > 2 and revenue[0]["value"] else None
    )
    if h.rating == "GREEN" and growth is not None and growth > 20:
        h.advice = "CONSIDER FOLLOW-ON. Test the return on the new money alone before using reserves."
    elif h.rating == "RED":
        h.advice = "HOLD RESERVES. Agree a cash plan with the founder before any new money."
    else:
        h.advice = "NO NEW MONEY YET. Get current figures first."
    asks = {
        "Runway": "What is the plan if the next round takes 6 months longer?",
        "Revenue": "Which part of the plan was wrong: volume, price or timing?",
        "Key leader": "Who covers this role now, and by when will it be filled?",
        "Update": "What is stopping monthly reporting?",
        "Out of date": "Can we have this month's cash and revenue before the meeting?",
        "Never": "Can you add the missing figures to the monthly update?",
    }
    h.board_questions = [q for k, q in asks.items() if any(a.startswith(k) for _, a in h.alerts)]
    h.board_questions += [
        "What did you learn from customers this month that changed your mind?",
        "Which decision do you need from the board today?",
    ]


def all_holdings(con: sqlite3.Connection) -> list[Holding]:
    order = {"RED": 0, "AMBER": 1, "GREEN": 2}
    items = [holding(con, r["company_id"]) for r in repo.rows(con, "SELECT company_id FROM holdings")]
    return sorted(items, key=lambda h: (order[h.rating], h.name))
