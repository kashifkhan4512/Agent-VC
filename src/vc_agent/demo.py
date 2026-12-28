"""Loads the synthetic demo: five portfolio companies and an inbox of sample emails.

Every company here is invented. Dates are set relative to today so the demo never looks out of date by accident.
"""

from __future__ import annotations

import gc
import shutil
import sqlite3
from datetime import date, timedelta

from .core import db, repo
from .core.config import ROOT, data_dir, demo_mode
from .ingest.parse import parse
from .portfolio.service import record_update

SAMPLES = ROOT / "samples"
# name, sector, one-liner, invested days ago, cost, ownership %, last post, fair value, basis, reserves
HOLDINGS = [
    (
        "SynthMandi",
        "commerce",
        "Wholesale ordering app for kirana stores and small retailers across India",
        900,
        2.5,
        14.0,
        60.0,
        8.4,
        "Last round, 7 months ago",
        3.0,
    ),
    (
        "SynthDrishti",
        "ai",
        "Quality inspection cameras for textile factories using machine learning",
        700,
        2.0,
        16.0,
        28.0,
        4.5,
        "Last round, 11 months ago",
        2.5,
    ),
    (
        "SynthPravah",
        "fintech",
        "Cash-flow lending tools for regional banks and lenders",
        1100,
        1.8,
        11.0,
        45.0,
        5.0,
        "Last round, 9 months ago",
        2.0,
    ),
    (
        "SynthAkash",
        "deeptech",
        "Drone mapping software for mines and quarries",
        520,
        2.2,
        18.0,
        14.0,
        2.5,
        "Cost, checked against milestones",
        2.2,
    ),
    (
        "SynthSwad",
        "consumer",
        "Regional snack brand sold through modern retail",
        1300,
        1.5,
        12.0,
        20.0,
        1.2,
        "Marked down after weak year",
        0.0,
    ),
]
# monthly (revenue, plan, burn, cash) in INR crore, oldest first; margin %, headcount; days since last update; extra line
UPDATES = {
    "SynthMandi": (
        [(3.1, 3.0, 0.55, 14.2), (3.4, 3.2, 0.5, 13.7), (3.8, 3.5, 0.5, 13.2), (4.2, 3.9, 0.45, 12.8)],
        24,
        86,
        12,
        "",
    ),
    "SynthDrishti": (
        [(0.62, 0.65, 0.6, 9.8), (0.66, 0.72, 0.62, 9.2), (0.70, 0.8, 0.64, 8.6), (0.71, 0.85, 0.66, 7.9)],
        68,
        41,
        9,
        "",
    ),
    "SynthPravah": (
        [(1.4, 1.5, 0.8, 7.4), (1.3, 1.7, 0.85, 6.5), (1.25, 1.8, 0.9, 5.6), (1.2, 1.9, 0.95, 4.6)],
        61,
        58,
        15,
        "Our CTO, R. Synth, has left the company this month.",
    ),
    "SynthAkash": ([(0.4, 0.4, 0.5, 11.0), (0.46, 0.45, 0.5, 10.5), (0.52, 0.5, 0.52, 10.0)], 72, 27, 74, ""),
    "SynthSwad": (
        [(1.1, 1.3, 0.35, 2.4), (1.0, 1.35, 0.33, 2.1), (0.98, 1.4, 0.3, 1.8), (0.95, 1.45, 0.3, 1.5)],
        31,
        64,
        20,
        "",
    ),
}


def month_end_before(day: date, back: int) -> date:
    for _ in range(back + 1):
        day = day.replace(day=1) - timedelta(days=1)
    return day


def reset() -> None:
    """Delete demo data and load it again. Refuses to run in live mode."""
    if not demo_mode():
        raise RuntimeError("reset is only available in demo mode")
    folder = data_dir()
    if (folder / "vc.db").exists():
        con = sqlite3.connect(folder / "vc.db", timeout=5)  # Windows cannot delete a file that a page still has open
        con.execute("PRAGMA foreign_keys = OFF")
        objects = con.execute(
            "SELECT type, name, sql LIKE 'CREATE VIRTUAL%' FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            " AND type IN ('trigger','view','table') ORDER BY type='table', type='view', 3 DESC, name DESC"
        ).fetchall()  # search tables go first and take their own helper tables with them
        for kind, name, _ in objects:
            con.execute(f'DROP {kind.upper()} IF EXISTS "{name}"')
        con.execute("PRAGMA user_version = 0")
        con.commit()
        con.close()
        gc.collect()
    for name in ("inbox", "imports", "out", "files", "drafts"):
        shutil.rmtree(folder / name, ignore_errors=True)
    con = db.connect()
    try:
        load(con)
    finally:
        con.close()


def load(con: sqlite3.Connection) -> None:
    today = date.today()
    inbox = data_dir() / "inbox"
    inbox.mkdir(exist_ok=True)
    for file in sorted((SAMPLES / "inbox").glob("*.eml")):
        shutil.copy(file, inbox / file.name)
    with con:
        for name, sector, line, days, cost, own, post, fair, basis, reserves in HOLDINGS:
            cid = repo.add_company(con, name, sector=sector, website=f"{name.lower()}.example", is_portfolio=1)
            src = repo.add_source(con, cid, "analyst", "Portfolio list (synthetic)", "demo", today.isoformat())
            repo.add_claim(con, cid, "one_liner", line, "FOUNDER_CLAIM", src)
            repo.insert(
                con,
                "holdings",
                {
                    "company_id": cid,
                    "invested_on": (today - timedelta(days=days)).isoformat(),
                    "cost_usd_m": cost,
                    "ownership_pct": own,
                    "last_post_usd_m": post,
                    "last_round": "Seed",
                    "last_round_date": (today - timedelta(days=min(days, 270))).isoformat(),
                    "fair_value_usd_m": fair,
                    "fair_value_basis": basis,
                    "reserves_usd_m": reserves,
                },
            )
            months, margin, people, since, extra = UPDATES[name]
            sent = today - timedelta(days=since)
            for i, (rev, plan, burn, cash) in enumerate(months):
                back = len(months) - 1 - i
                as_of, received = month_end_before(sent, back), sent - timedelta(days=30 * back)
                body = (
                    f"Monthly update from {name}\nRevenue INR {rev} crore\nPlan: revenue INR {plan} crore\nNet burn INR {burn} crore\n"
                    f"Cash balance INR {cash} crore\nGross margin {margin}%\nTeam size {people}\n"
                    + (extra if back == 0 else "")
                )
                doc = parse(f"{name}-update-{as_of:%Y-%m}.txt", body.encode())
                record_update(con, cid, doc, "demo", received.isoformat(), as_of.isoformat())


def load_ready(con: sqlite3.Connection) -> None:
    """Also scan the inbox and build the first memo, so every page has content."""
    from . import pipelines

    pipelines.scan_inbox(con)
    pipelines.build_memo(con, repo.find_company(con, "SynthVolt")["id"])
