"""Builds the 12-tab Excel model with live formulas, then proves it against the Python model."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import xlsxwriter

from ..analysis.facts import LABELS, Facts
from ..finance import deal_model
from ..finance import inputs as deal_inputs
from ..finance.deal_model import ROUNDS, SCENARIOS, YEARS
from .formula import Evaluator, FormulaError, col_name

TABS = [
    "Summary",
    "Assumptions",
    "Historicals",
    "Revenue Build",
    "P&L and Cash",
    "Unit Economics",
    "Cap Table",
    "Comparables",
    "Returns",
    "Sensitivities",
    "Sources",
    "Checks",
]
COLS = dict(zip(SCENARIOS, "CDE", strict=True))
YEAR_COLS = [col_name(3 + i) for i in range(YEARS)]
CLASSES = ("Seed", *ROUNDS)
F = {
    "%": "0.0%",
    "x": '0.0"x"',
    "USD M": "#,##0.0",
    "INR crore": "#,##0.0",
    "INR lakh": "#,##0.0",
    "count": "#,##0",
    "year": "0",
    "code": "0",
    "INR per USD": "0.0",
}
EXIT_STEPS, DILUTION_STEPS = (0.25, 0.5, 1.0, 1.5, 2.0), (0.0, 0.05, 0.10, 0.15, 0.20)
PRICE_STEPS, GROWTH_STEPS, MULTIPLE_STEPS = (
    (0.7, 0.85, 1.0, 1.15, 1.3),
    (-0.2, -0.1, 0.0, 0.1, 0.2),
    (0.6, 0.8, 1.0, 1.2, 1.4),
)


@dataclass
class Book:
    """Cells in memory: values, number formats and roles, before anything is written."""

    cells: dict[tuple[str, str], Any] = field(default_factory=dict)
    style: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    at: dict[str, str] = field(default_factory=dict)  # named outputs -> Tab!Cell

    def put(self, tab: str, cell: str, value: Any, fmt: str = "", role: str = "") -> str:
        self.cells[(tab, cell)] = value
        is_formula = isinstance(value, str) and value.startswith("=")
        self.style[(tab, cell)] = (
            fmt,
            role or ("calc" if is_formula else "text" if isinstance(value, str) else "input"),
        )
        return ref(tab, cell)

    def title(self, tab: str, text: str, note: str) -> None:
        self.put(tab, "A1", text, role="title")
        self.put(tab, "A2", note, role="note")

    def row(self, tab: str, r: int, values: list[Any], role: str = "head", start: int = 1) -> None:
        for i, v in enumerate(values):
            if v is not None:
                self.put(tab, f"{col_name(start + i)}{r}", v, role=role)


def ref(tab: str, cell: str) -> str:
    name = f"'{tab}'" if not tab.isalnum() else tab
    letters = cell.rstrip("0123456789")
    return f"{name}!${letters}${cell[len(letters) :]}"


@dataclass
class Model:
    """A finished workbook: file, evaluated cells and named outputs."""

    path: Path
    book: Book
    values: Evaluator
    checks: list[tuple[str, bool]]

    def get(self, name: str) -> Any:
        tab, cell = self.book.at[name].split("!")
        return self.values.value(tab, cell)

    @property
    def ok(self) -> bool:
        return all(ok for _, ok in self.checks)


def build(con: sqlite3.Connection, company_id: int, path: Path) -> Model:
    """Write the workbook. Raises if any formula fails or disagrees with the Python model."""
    f = Facts(con, company_id)
    deal_inputs.ensure_inputs(con, company_id)
    rows = deal_inputs.load(con, company_id)
    b = Book()
    cell = _assumptions(b, rows)
    _historicals(b, f)
    revenue = _revenue(b, cell)
    _pnl(b, cell, revenue)
    _unit(b, cell)
    caps = _cap_table(b, cell)
    _comparables(b)
    _returns(b, cell, revenue, caps)
    _sensitivities(b, cell, caps)
    _sources(b, f)
    _checks(b)
    _summary(b, f, cell, [LABELS[t].lower() for t in deal_inputs.gaps(rows)])
    values = Evaluator(b.cells)
    checks = _prove(b, values, rows)
    model = Model(path, b, values, checks)
    failed = [n for n, ok in checks if not ok]
    if failed:
        raise FormulaError("model checks failed: " + "; ".join(failed[:4]))
    _write(b, values, path)
    return model


# Tabs --------------------------------------------------------------------
def _assumptions(b: Book, rows: dict[str, sqlite3.Row]):  # noqa: ANN202
    t = "Assumptions"
    b.title(
        t,
        "Assumptions",
        "Blue cells are inputs. Change C4 to switch the live scenario. Every input shows its status and source.",
    )
    b.put(t, "A4", "Live scenario: 1 bear, 2 base, 3 bull", role="bold")
    b.at["selector"] = f"{t}!C4"
    b.put(t, "C4", 2, "0", "input")
    b.row(t, 6, ["Input", "Unit", "Bear", "Base", "Bull", "Live", "Status", "Source", "Date"])
    where: dict[str, int] = {}
    r, section = 7, ""
    for s in deal_inputs.SPECS:
        if s.section != section:
            section = s.section
            b.put(t, f"A{r}", section, role="section")
            r += 1
        where[s.key] = r
        row, fmt = rows[s.key], F[s.unit]
        b.put(t, f"A{r}", s.label)
        b.put(t, f"B{r}", s.unit)
        for name, c in COLS.items():
            b.put(t, f"{c}{r}", float(row[name]), fmt, "input")
        b.put(t, f"F{r}", f"=CHOOSE($C$4,C{r},D{r},E{r})", fmt)
        b.put(t, f"G{r}", row["status"].replace("_", " "), role="status")
        b.put(t, f"H{r}", row["source"], role="source")
        b.put(t, f"I{r}", row["source_date"], role="source")
        r += 1
    b.at["inputs_end"] = f"{t}!A{r - 1}"

    def cell(key: str, scenario: str = "live") -> str:
        return ref(t, f"{COLS.get(scenario, 'F')}{where[key]}")

    return cell


def _historicals(b: Book, f: Facts) -> None:
    t = "Historicals"
    b.title(
        t,
        "Historicals",
        "Every reported figure, including those we do not rely on. INR crore unless the unit says otherwise.",
    )
    b.row(t, 4, ["Figure", "Period", "Value", "Unit", "Status", "Relied on", "Claim", "Source"])
    r, relied = (
        5,
        {row["id"] for row in f.by.values()} | {c["id"] for t_ in ("revenue",) for c in f.series(t_).values()},
    )
    for c in f.all:
        if c["value"] is None:
            continue
        b.put(t, f"A{r}", LABELS.get(c["topic"], c["topic"]))
        b.put(t, f"B{r}", c["period"])
        b.put(t, f"C{r}", float(c["value"]), "#,##0.00", "input")
        b.put(t, f"D{r}", c["unit"].replace("_", " "))
        b.put(t, f"E{r}", c["status"].replace("_", " "), role="status")
        b.put(t, f"F{r}", "Yes" if c["id"] in relied else "No")
        b.put(t, f"G{r}", c["id"], "0", "calc")
        b.put(t, f"H{r}", f"{c['source_title']}, {c['location'] or ''}", role="source")
        b.at[f"claim_{c['id']}"] = f"{t}!C{r}"
        r += 1


def _revenue(b: Book, cell) -> dict[str, dict[str, int]]:  # noqa: ANN001
    t = "Revenue Build"
    b.title(
        t,
        "Revenue build",
        "Customers x revenue per customer. All three scenarios run at once; the live block follows the selector.",
    )
    where: dict[str, dict[str, int]] = {}
    for n, s in enumerate(SCENARIOS):
        top = 4 + n * 10
        b.row(t, top, [f"{s.capitalize()} case", "Unit", *[f"Year {i + 1}" for i in range(YEARS)]])
        names = [
            "Opening customers",
            "Growth in new customers",
            "New customers",
            "Lost customers",
            "Closing customers",
            "Revenue per customer",
            "Revenue",
        ]
        units = ["count", "%", "count", "count", "count", "INR lakh", "INR crore"]
        o, g, new, lost, close, price, rev = (top + 1 + i for i in range(7))
        where[s] = {"new": new, "close": close, "rev": rev}
        for i, (name, unit) in enumerate(zip(names, units, strict=True)):
            b.put(t, f"A{top + 1 + i}", name)
            b.put(t, f"B{top + 1 + i}", unit)
        for i, c in enumerate(YEAR_COLS):
            p = YEAR_COLS[i - 1]
            b.put(t, f"{c}{o}", f"={cell('cust0', s)}" if i == 0 else f"={p}{close}", F["count"])
            growth = "=0" if i == 0 else f"={cell('new_growth', s)}" if i == 1 else f"={p}{g}*{cell('growth_fade', s)}"
            b.put(t, f"{c}{g}", growth, F["%"])
            b.put(t, f"{c}{new}", f"={cell('new1', s)}" if i == 0 else f"={p}{new}*(1+{c}{g})", F["count"])
            b.put(t, f"{c}{lost}", f"={c}{o}*{cell('churn', s)}", F["count"])
            b.put(t, f"{c}{close}", f"={c}{o}+{c}{new}-{c}{lost}", F["count"])
            b.put(
                t,
                f"{c}{price}",
                f"={cell('arpc_lakh', s)}" if i == 0 else f"={p}{price}*(1+{cell('arpc_growth', s)})",
                F["INR lakh"],
            )
            b.put(t, f"{c}{rev}", f"=({c}{o}+{c}{close})/2*{c}{price}/100", F["INR crore"])
    b.row(t, 34, ["Live case", "Unit", *[f"Year {i + 1}" for i in range(YEARS)]])
    where["live"] = {"new": 35, "close": 36, "rev": 37}
    for key, name, unit in (
        ("new", "New customers", "count"),
        ("close", "Closing customers", "count"),
        ("rev", "Revenue", "INR crore"),
    ):
        r = where["live"][key]
        b.put(t, f"A{r}", name)
        b.put(t, f"B{r}", unit)
        for i, c in enumerate(YEAR_COLS):
            b.put(
                t,
                f"{c}{r}",
                f"=CHOOSE({ref('Assumptions', 'C4')}," + ",".join(f"{c}{where[s][key]}" for s in SCENARIOS) + ")",
                F[unit],
            )
            b.at[f"live_{key}_{i + 1}"] = f"{t}!{c}{r}"
    for s in SCENARIOS:
        for i, c in enumerate(YEAR_COLS):
            b.at[f"rev_{s}_{i + 1}"] = f"{t}!{c}{where[s]['rev']}"
    return where


def _pnl(b: Book, cell, where: dict) -> None:  # noqa: ANN001
    t, rb = "P&L and Cash", where["live"]
    b.title(
        t,
        "P&L and cash, live scenario",
        "INR crore. Yearly for 7 years. Tax, interest and working capital are not modelled yet.",
    )
    b.row(t, 4, ["INR crore", "", *[f"Year {i + 1}" for i in range(YEARS)]])
    names = [
        "Revenue",
        "Cost of delivery",
        "Gross profit",
        "Cost to win customers",
        "Other operating costs",
        "EBITDA",
        "Money raised",
        "Opening cash",
        "Closing cash",
    ]
    for i, name in enumerate(names):
        b.put(t, f"A{5 + i}", name, role="bold" if name in {"Gross profit", "EBITDA", "Closing cash"} else "")
    for i, c in enumerate(YEAR_COLS):
        p = YEAR_COLS[i - 1]
        raised = "+".join(f"IF({cell(f'{r}_year')}={i + 1},{cell(f'{r}_raise')},0)" for r in ROUNDS)
        opening = f"={cell('cash0_cr')}" if i == 0 else f"={p}13"
        lines = [
            f"='Revenue Build'!{c}{rb['rev']}",
            f"=-{c}5*(1-{cell('gross_margin')})",
            f"={c}5+{c}6",
            f"=-'Revenue Build'!{c}{rb['new']}*{cell('cac_lakh')}/100",
            f"=-{cell('opex0_cr')}" if i == 0 else f"={p}9*(1+{cell('opex_growth')})",
            f"={c}7+{c}8+{c}9",
            f"=({raised}{'+' + cell('round_usd') if i == 0 else ''})*{cell('fx')}/10",
            opening,
            f"={c}12+{c}10+{c}11",
        ]
        for j, formula in enumerate(lines):
            b.put(t, f"{c}{5 + j}", formula, "#,##0.0;[Red](#,##0.0)")
        b.at[f"cash_{i + 1}"], b.at[f"ebitda_{i + 1}"] = f"{t}!{c}13", f"{t}!{c}10"
    b.put(t, "A15", "Lowest cash in the period", role="bold")
    b.put(t, "C15", "=MIN(C13:I13)", "#,##0.0;[Red](#,##0.0)")
    b.at["min_cash"] = f"{t}!C15"
    b.put(t, "A16", "A negative figure means the plan needs more money than the rounds assumed.", role="note")


def _unit(b: Book, cell) -> None:  # noqa: ANN001
    t = "Unit Economics"
    b.title(t, "Unit economics", "Per customer, year 1 prices.")
    b.row(t, 4, ["Measure", "Unit", "Bear", "Base", "Bull", "Live"])
    lines = [
        ("Revenue per customer per year", "INR lakh", lambda s, c: f"={cell('arpc_lakh', s)}"),
        ("Gross profit per customer per year", "INR lakh", lambda s, c: f"={c}5*{cell('gross_margin', s)}"),
        ("Cost to win a customer", "INR lakh", lambda s, c: f"={cell('cac_lakh', s)}"),
        ("Payback", "months", lambda s, c: f"=IF({c}6>0,{c}7/{c}6*12,0)"),
        ("Lifetime gross profit", "INR lakh", lambda s, c: f"=IF({cell('churn', s)}>0,{c}6/{cell('churn', s)},0)"),
        ("Lifetime gross profit / cost to win", "x", lambda s, c: f"=IF({c}7>0,{c}9/{c}7,0)"),
    ]
    for i, (name, unit, make) in enumerate(lines):
        r = 5 + i
        b.put(t, f"A{r}", name)
        b.put(t, f"B{r}", unit)
        for s, c in (*COLS.items(), ("live", "F")):
            b.put(t, f"{c}{r}", make(s, c), F.get(unit, "0.0"))
            b.at[f"unit_{['arpc', 'gp', 'cac', 'payback', 'ltv', 'ratio'][i]}_{s}"] = f"{t}!{c}{r}"


def _cap_table(b: Book, cell) -> dict[str, dict[str, str]]:  # noqa: ANN001
    t = "Cap Table"
    b.title(t, "Cap table", "Fully diluted ownership after each round. A round with zero raised does not happen.")
    names = [
        "Founders, staff and earlier holders",
        "Option pool top-ups",
        "This round: us",
        "This round: others",
        "Series A: us (pro-rata)",
        "Series A: others",
        "Series B",
        "Series C",
        "Total",
        "Our total",
    ]
    out: dict[str, dict[str, str]] = {}
    for n, s in enumerate(SCENARIOS):
        top = 4 + n * 15
        b.row(t, top, [f"{s.capitalize()} case", "", "This round", "Series A", "Series B", "Series C"])
        b.put(t, f"A{top + 1}", "Share sold in the round")
        b.put(t, f"A{top + 2}", "Option pool top-up")
        first = top + 3
        for i, name in enumerate(names):
            b.put(t, f"A{first + i}", name, role="bold" if i >= 8 else "")
        post = f"({cell('pre_usd', s)}+{cell('round_usd', s)})"
        b.put(t, f"C{top + 1}", f"={cell('round_usd', s)}/{post}", F["%"])
        b.put(t, f"C{top + 2}", 0, F["%"], "calc")
        ours = f"{cell('cheque_usd', s)}/{post}"
        start = [f"=1-C{top + 1}", "=0", f"={ours}", f"=C{top + 1}-C{first + 2}", "=0", "=0", "=0", "=0"]
        for i, formula in enumerate(start):
            b.put(t, f"C{first + i}", formula, F["%"])
        for r, c, p in zip(ROUNDS, "DEF", "CDE", strict=True):
            raised, pre = cell(f"{r}_raise", s), cell(f"{r}_pre", s)
            b.put(t, f"{c}{top + 1}", f"=IF({raised}>0,{raised}/({pre}+{raised}),0)", F["%"])
            b.put(t, f"{c}{top + 2}", f"={cell(f'{r}_pool', s)}", F["%"])
            keep = f"(1-{c}{top + 1}-{c}{top + 2})"
            for i in range(8):
                add = {1: f"+{c}{top + 2}"}.get(i, "")
                if r == "A" and i == 4:
                    add = f"+{c}{top + 1}*{cell('prorata_a', s)}*{p}{first + 2}"
                if r == "A" and i == 5:
                    add = f"+{c}{top + 1}*(1-{cell('prorata_a', s)}*{p}{first + 2})"
                if (r, i) in {("B", 6), ("C", 7)}:
                    add = f"+{c}{top + 1}"
                b.put(t, f"{c}{first + i}", f"={p}{first + i}*{keep}{add}", F["%"])
        for c in "CDEF":
            b.put(t, f"{c}{first + 8}", f"=SUM({c}{first}:{c}{first + 7})", F["%"])
            b.put(t, f"{c}{first + 9}", f"={c}{first + 2}+{c}{first + 4}", F["%"])
        q = lambda c, i, first=first: ref(t, f"{c}{first + i}")  # noqa: E731
        out[s] = {
            "entry": q("C", 9),
            "exit": q("F", 9),
            "Seed": f"({q('F', 2)}+{q('F', 3)})",
            "A": f"({q('F', 4)}+{q('F', 5)})",
            "B": q("F", 6),
            "C": q("F", 7),
            "entry_class": ref(t, f"C{top + 1}"),
            "total": q("F", 8),
        }
        b.at[f"entry_own_{s}"], b.at[f"exit_own_{s}"] = f"{t}!C{first + 9}", f"{t}!F{first + 9}"
        for i, c in enumerate("CDEF"):
            b.at[f"cap_total_{s}_{i}"] = f"{t}!{c}{first + 8}"
            b.at[f"own_{s}_{i}"] = f"{t}!{c}{first + 9}"
    return out


def _comparables(b: Book) -> None:
    t = "Comparables"
    b.title(
        t,
        "Comparables",
        "Not found. No comparable is shown because none has a checked source. Add rows only with a source and date.",
    )
    b.row(t, 4, ["Company", "Date", "EV, USD M", "Revenue, USD M", "EV / revenue", "Stage", "Source", "FX date"])
    for r in range(5, 13):
        b.put(t, f"E{r}", f'=IF(D{r}>0,C{r}/D{r},"")', F["x"])
    for i, line in enumerate(
        [
            "How to fill this in at no cost:",
            "1. Listed peers: annual reports and exchange filings.",
            "2. Indian private deals: MCA filings, share price multiplied by shares, then divide by filed revenue.",
            "3. Acquisitions: announcements by listed buyers.",
            "Then replace 'Exit value / revenue' on the Assumptions tab.",
        ]
    ):
        b.put(t, f"A{15 + i}", line, role="bold" if i == 0 else "")


def _waterfall(b: Book, t: str, c: str, top: int, equity: str, seniority: str) -> int:
    """Write the waterfall in column c. Rows top..top+3 hold ownership and top+4..top+7 preferences. Returns the first payout row."""
    own, pref, price, point, conv = (top + 4 * i for i in range(5))
    r = lambda start: f"{c}{start}:{c}{start + 3}"  # noqa: E731
    common, held, share, pay = conv + 4, conv + 5, conv + 6, conv + 7
    b.put(t, f"{c}{common}", f"=1-SUM({r(own)})", F["%"])
    for i in range(4):
        b.put(t, f"{c}{price + i}", f"=IF({c}{own + i}>0,{c}{pref + i}/{c}{own + i},0)", F["USD M"])
    for i in range(4):
        p = f"{c}{price + i}"
        b.put(
            t,
            f"{c}{point + i}",
            f"=SUMPRODUCT(({r(price)}>{p})*{r(pref)})+{p}*({c}{common}+SUMPRODUCT(({r(price)}<={p})*{r(own)}))",
            F["USD M"],
        )
        b.put(t, f"{c}{conv + i}", f"=IF({equity}>{c}{point + i},1,0)", "0")
    b.put(t, f"{c}{held}", f"=SUMPRODUCT((1-{r(conv)})*{r(pref)})", F["USD M"])
    b.put(t, f"{c}{share}", f"=MAX(0,{equity}-{c}{held})/({c}{common}+SUMPRODUCT({r(conv)}*{r(own)}))", F["USD M"])
    for i in range(4):
        senior = f"SUMPRODUCT((1-{c}{conv + i + 1}:{c}{conv + 3})*{c}{pref + i + 1}:{c}{pref + 3})" if i < 3 else "0"
        equal = f"{c}{pref + i}*IF({c}{held}>0,MIN(1,{equity}/{c}{held}),0)"
        stacked = f"MAX(0,MIN({c}{pref + i},{equity}-{senior}))"
        b.put(
            t,
            f"{c}{pay + i}",
            f"=IF({c}{conv + i}=1,{c}{share}*{c}{own + i},IF({seniority}=1,{equal},{stacked}))",
            "#,##0.00",
        )
    b.put(t, f"{c}{pay + 4}", f"={c}{share}*{c}{common}", "#,##0.00")
    return pay


def _returns(b: Book, cell, where: dict, caps: dict) -> None:  # noqa: ANN001
    t = "Returns"
    b.title(
        t,
        "Returns",
        "USD M. All scenarios run at once. Preferred shares take the better of their money back or converting.",
    )
    b.row(t, 4, ["Measure", "Unit", "Bear", "Base", "Bull", "Live", "Weighted"])
    labels = {5: "Exit year", 6: "Revenue in exit year, INR crore", 7: "Exit value", 8: "Equity after costs and debt"}
    groups = [
        ("Ownership at exit", 9),
        ("Money-back claim", 13),
        ("Conversion price", 17),
        ("Converts above exit equity of", 21),
        ("Converts (1 = yes)", 25),
    ]
    for title, start in groups:
        for i, k in enumerate(CLASSES):
            labels[start + i] = f"{title}: {'this round' if k == 'Seed' else 'Series ' + k}"
    labels |= {
        29: "Ownership at exit: common and pool",
        30: "Money-back claims not converted",
        31: "Value per 100% ownership after claims",
    }
    labels |= {32 + i: f"Paid to {'this round' if k == 'Seed' else 'Series ' + k}" for i, k in enumerate(CLASSES)} | {
        36: "Paid to common and pool"
    }
    labels |= {
        38: "Our follow-on cheque",
        39: "Our total invested",
        40: "Our proceeds",
        41: "MOIC",
        42: "IRR",
        44: "Probability",
    }
    labels |= {46 + y: f"Cash flow, year {y}" for y in range(YEARS + 1)} | {
        55: "Exit value needed to return the fund",
        56: "Share of the fund returned",
    }
    for r, text in labels.items():
        b.put(t, f"A{r}", text, role="bold" if r in {7, 40, 41, 42, 55} else "")
    for s, c in COLS.items():
        rev = where[s]["rev"]
        b.put(t, f"{c}5", f"={cell('exit_year', s)}", "0")
        b.put(t, f"{c}6", f"=INDEX('Revenue Build'!C{rev}:I{rev},{c}5)", F["INR crore"])
        b.put(t, f"{c}7", f"={c}6*10/{cell('fx', s)}*{cell('exit_multiple', s)}", F["USD M"])
        b.put(t, f"{c}8", f"=MAX(0,{c}7*(1-{cell('exit_costs', s)})-{cell('exit_debt', s)})", F["USD M"])
        for i, k in enumerate(CLASSES):
            b.put(t, f"{c}{9 + i}", f"={caps[s][k]}", F["%"])
            b.put(t, f"{c}{13 + i}", f"={cell('round_usd' if k == 'Seed' else f'{k}_raise', s)}", F["USD M"])
        _waterfall(b, t, c, 9, f"{c}$8", cell("seniority", s))
        b.put(t, f"{c}38", f"={cell('prorata_a', s)}*{caps[s]['entry']}*{cell('A_raise', s)}", "#,##0.00")
        b.put(t, f"{c}39", f"={cell('cheque_usd', s)}+{c}38", "#,##0.00")
        b.put(
            t,
            f"{c}40",
            f"={c}32*{cell('cheque_usd', s)}/{cell('round_usd', s)}+IF({c}14>0,{c}33*{c}38/{c}14,0)",
            "#,##0.00",
        )
        b.put(t, f"{c}41", f"={c}40/{c}39", F["x"])
        b.put(t, f"{c}42", f"=IFERROR(IRR({c}46:{c}53),-1)", F["%"])
        b.put(t, f"{c}44", f"={cell('prob', s)}", F["%"])
        for y in range(YEARS + 1):
            cheque = f"-{cell('cheque_usd', s)}" if y == 0 else "0"
            b.put(
                t,
                f"{c}{46 + y}",
                f"={cheque}-IF({cell('A_year', s)}={y},{c}38,0)+IF({c}5={y},{c}40,0)",
                "#,##0.00;[Red](#,##0.00)",
            )
        b.put(
            t,
            f"{c}55",
            f"={cell('fund_multiple', s)}*{cell('fund_usd', s)}/{caps[s]['exit']}/(1-{cell('exit_costs', s)})",
            "#,##0",
        )
        b.put(t, f"{c}56", f"={c}40/{cell('fund_usd', s)}", F["%"])
        for key, r in (
            ("exit_value", 7),
            ("exit_rev", 6),
            ("proceeds", 40),
            ("invested", 39),
            ("moic", 41),
            ("irr", 42),
            ("prob", 44),
            ("fund_exit", 55),
            ("exit_year", 5),
            ("fund_share", 56),
        ):
            b.at[f"{key}_{s}"] = f"{t}!{c}{r}"
        b.at[f"paid_{s}"], b.at[f"equity_{s}"] = f"{t}!{c}36", f"{t}!{c}8"
    for r in (*range(5, 9), 38, 39, 40, 41, 42, 55, 56):
        b.put(t, f"F{r}", f"=CHOOSE({ref('Assumptions', 'C4')},C{r},D{r},E{r})", b.style[(t, f"C{r}")][0])
    for key, r in (("exit_value", 7), ("proceeds", 40), ("moic", 41), ("irr", 42), ("fund_exit", 55)):
        b.at[f"{key}_live"] = f"{t}!F{r}"
    b.put(t, "G44", "=1-SUM(C44:E44)", F["%"])
    b.put(t, "H44", "chance of a full loss", role="note")
    b.at["prob_loss"] = f"{t}!G44"
    for y in range(YEARS + 1):
        lost = f"IF({y}=0,-{cell('cheque_usd', 'base')},0)-IF({cell('A_year', 'base')}={y},D38,0)"
        b.put(t, f"G{46 + y}", f"=C{46 + y}*C44+D{46 + y}*D44+E{46 + y}*E44+G44*({lost})", "#,##0.00;[Red](#,##0.00)")
    b.put(t, "G39", "=SUMPRODUCT(C39:E39,C44:E44)+G44*D39", "#,##0.00")
    b.put(t, "G40", "=SUMPRODUCT(C40:E40,C44:E44)", "#,##0.00")
    b.put(t, "G41", "=G40/G39", F["x"])
    b.put(t, "G42", "=IFERROR(IRR(G46:G53),-1)", F["%"])
    b.at |= {"moic_w": f"{t}!G41", "irr_w": f"{t}!G42", "proceeds_w": f"{t}!G40"}
    b.put(
        t, "A58", "Weighted IRR uses the weighted cash flows. Averaging the scenario IRRs would be wrong.", role="note"
    )


def _sensitivities(b: Book, cell, caps: dict) -> None:  # noqa: ANN001
    t = "Sensitivities"
    b.title(
        t,
        "Sensitivities: MOIC for the live scenario",
        "Every cell runs the full waterfall in the workings below. Blue steps can be changed.",
    )
    pick = lambda key: f"CHOOSE({ref('Assumptions', 'C4')}," + ",".join(caps[s][key] for s in SCENARIOS) + ")"  # noqa: E731
    work = 34
    b.put(t, f"A{work - 1}", "Workings: one column per case", role="section")
    own = work + 3
    names = {work: "Exit value", work + 1: "Equity after costs and debt", work + 2: "Pre-money of this round"}
    for start, title in (
        (own, "Ownership"),
        (own + 4, "Money-back claim"),
        (own + 8, "Conversion price"),
        (own + 12, "Converts above"),
        (own + 16, "Converts"),
        (own + 23, "Paid"),
    ):
        names |= {
            start + i: f"{title}: {'this round' if k == 'Seed' else 'Series ' + k}" for i, k in enumerate(CLASSES)
        }
    names |= {
        own + 20: "Common and pool",
        own + 21: "Claims not converted",
        own + 22: "Value per 100%",
        own + 27: "Paid to common",
        own + 28: "Our follow-on",
        own + 29: "MOIC",
    }
    for r, text in names.items():
        b.put(t, f"A{r}", text)
    grow_top = own + 32
    b.put(t, f"A{grow_top - 1}", "Workings: exit-year revenue for each growth step", role="section")

    def case(col: int, exit_value: str, pre: str, dilution: str) -> str:
        c = col_name(col)
        b.put(t, f"{c}{work}", f"={exit_value}", F["USD M"])
        b.put(t, f"{c}{work + 1}", f"=MAX(0,{c}{work}*(1-{cell('exit_costs')})-{cell('exit_debt')})", F["USD M"])
        b.put(t, f"{c}{work + 2}", f"={pre}", F["USD M"])
        post = f"({c}{work + 2}+{cell('round_usd')})"
        b.put(
            t, f"{c}{own}", f"={cell('round_usd')}/{post}*{pick('Seed')}/{pick('entry_class')}*(1-{dilution})", F["%"]
        )
        for i, k in enumerate(ROUNDS, 1):
            b.put(t, f"{c}{own + i}", f"={pick(k)}*(1-{dilution})", F["%"])
        for i, k in enumerate(CLASSES):
            b.put(t, f"{c}{own + 4 + i}", f"={cell('round_usd' if k == 'Seed' else f'{k}_raise')}", F["USD M"])
        pay = _waterfall(b, t, c, own, f"{c}${work + 1}", cell("seniority"))
        b.put(t, f"{c}{own + 28}", f"={cell('prorata_a')}*{cell('cheque_usd')}/{post}*{cell('A_raise')}", "#,##0.00")
        b.put(
            t,
            f"{c}{own + 29}",
            f"=({c}{pay}*{cell('cheque_usd')}/{cell('round_usd')}+IF({c}{own + 5}>0,{c}{pay + 1}*{c}{own + 28}/{c}{own + 5},0))"
            f"/({cell('cheque_usd')}+{c}{own + 28})",
            F["x"],
        )
        return f"{c}{own + 29}"

    for i, _step in enumerate(GROWTH_STEPS):
        c = col_name(3 + i)
        b.put(t, f"{c}{grow_top}", f"={cell('new_growth')}+{'CDEFG'[i]}25", F["%"])
        base = grow_top + 1
        b.put(t, f"{c}{base}", f"={cell('cust0')}", F["count"])
        for y in range(1, YEARS + 1):
            new, close, rev = base + y * 3 - 2, base + y * 3 - 1, base + y * 3
            opening = f"{c}{base}" if y == 1 else f"{c}{close - 3}"
            b.put(
                t,
                f"{c}{new}",
                f"={cell('new1')}" if y == 1 else f"={c}{new - 3}*(1+{c}{grow_top}*{cell('growth_fade')}^{y - 2})",
                F["count"],
            )
            b.put(t, f"{c}{close}", f"={opening}*(1-{cell('churn')})+{c}{new}", F["count"])
            b.put(
                t,
                f"{c}{rev}",
                f"=({opening}+{c}{close})/2*{cell('arpc_lakh')}*(1+{cell('arpc_growth')})^{y - 1}/100",
                F["INR crore"],
            )
            if i == 0:
                b.put(t, f"A{new}", f"Year {y}: new customers")
                b.put(t, f"A{close}", f"Year {y}: closing customers")
                b.put(t, f"A{rev}", f"Year {y}: revenue, INR crore")
        if i == 0:
            b.put(t, f"A{grow_top}", "Growth in new customers, year 2")
            b.put(t, f"A{base}", "Customers today")
        picks = ",".join(f"{c}{base + y * 3}" for y in range(1, YEARS + 1))
        b.put(t, f"{c}{base + YEARS * 3 + 1}", f"=CHOOSE({cell('exit_year')},{picks})", F["INR crore"])
    exit_rev_row = grow_top + 2 + YEARS * 3
    b.put(t, f"A{exit_rev_row}", "Revenue in the exit year")

    live_exit, col = ref("Returns", "F7"), 3
    grids = [
        (
            "exit_dilution",
            5,
            "Exit value (down) and extra dilution (across)",
            EXIT_STEPS,
            DILUTION_STEPS,
            '0%" of case"',
            "0%",
        ),
        (
            "exit_price",
            14,
            "Exit value (down) and entry pre-money (across)",
            EXIT_STEPS,
            PRICE_STEPS,
            '0%" of case"',
            '0%" of ask"',
        ),
        (
            "multiple_growth",
            23,
            "Exit multiple (down) and growth in new customers (across)",
            MULTIPLE_STEPS,
            GROWTH_STEPS,
            '0%" of case"',
            "+0%;-0%;0%",
        ),
    ]
    for name, top, text, downs, acrosses, down_fmt, across_fmt in grids:
        b.put(t, f"A{top}", text, role="section")
        if name == "multiple_growth":
            top += 1
        head = top + 1
        for j, a in enumerate(acrosses):
            b.put(t, f"{'CDEFG'[j]}{head}", a, across_fmt, "input")
        for i, d in enumerate(downs):
            r = head + 1 + i
            b.put(t, f"B{r}", d, down_fmt, "input")
            for j in range(5):
                c = "CDEFG"[j]
                if name == "multiple_growth":
                    source = f"{c}{exit_rev_row}*10/{cell('fx')}*{cell('exit_multiple')}*$B{r}"
                    target = case(col, source, cell("pre_usd"), "0")
                else:
                    pre, dilution = (
                        (cell("pre_usd"), f"{c}{head}")
                        if name == "exit_dilution"
                        else (f"{cell('pre_usd')}*{c}{head}", "0")
                    )
                    target = case(col, f"{live_exit}*$B{r}", pre, dilution)
                b.put(t, f"{c}{r}", f"={target}", F["x"])
                b.at[f"{name}_{i}_{j}"] = f"{t}!{c}{r}"
                col += 1


def _sources(b: Book, f: Facts) -> None:
    t = "Sources"
    b.title(t, "Sources", "Every claim used by the model and the deck.")
    b.row(t, 4, ["Claim", "Topic", "Statement", "Status", "Source", "Where", "Source date", "Independent"])
    for r, c in enumerate(f.all, 5):
        b.put(t, f"A{r}", c["id"], "0", "calc")
        for col, v in zip(
            "BCDEFGH",
            (
                LABELS.get(c["topic"], c["topic"]),
                c["statement"],
                c["status"].replace("_", " "),
                c["source_title"] or "",
                c["location"] or "",
                c["source_date"] or "not stated",
                "Yes" if c["independent"] else "No",
            ),
            strict=True,
        ):
            b.put(t, f"{col}{r}", v, role="status" if col == "D" else "source")


def _checks(b: Book) -> None:
    t = "Checks"
    b.title(t, "Checks", "All must be TRUE before a deck is built.")
    b.row(t, 4, ["Check", "", "Result"])
    lines: list[tuple[str, str]] = []
    at = lambda n: ref(*b.at[n].split("!"))  # noqa: E731
    for s in SCENARIOS:
        lines.append(
            (
                f"{s.capitalize()}: ownership adds to 100% after every round",
                "=AND(" + ",".join(f"ABS({at(f'cap_total_{s}_{i}')}-1)<0.000001" for i in range(4)) + ")",
            )
        )
        c = COLS[s]
        lines.append(
            (f"{s.capitalize()}: payouts add to exit equity", f"=ABS(SUM(Returns!{c}32:{c}36)-Returns!{c}8)<0.0001")
        )
    lines += [
        ("Probabilities are between 0% and 100%", f"=AND({at('prob_loss')}>=-0.000001,{at('prob_loss')}<=1)"),
        (
            "Closing cash equals opening cash plus movements",
            "=ABS('P&L and Cash'!I13-'P&L and Cash'!C12-SUM('P&L and Cash'!C10:I11))<0.0001",
        ),
        (
            "Sensitivity at the live case equals Returns (dilution grid)",
            f"=ABS({at('exit_dilution_2_0')}-{at('moic_live')})<0.000001",
        ),
        (
            "Sensitivity at the live case equals Returns (price grid)",
            f"=ABS({at('exit_price_2_2')}-{at('moic_live')})<0.000001",
        ),
        (
            "Sensitivity at the live case equals Returns (growth grid)",
            f"=ABS({at('multiple_growth_2_2')}-{at('moic_live')})<0.000001",
        ),
        ("No input is without a source", f"=COUNTBLANK(Assumptions!H8:H{b.at['inputs_end'].split('A')[-1]})<=7"),
        ("Scenario selector is 1, 2 or 3", "=AND(Assumptions!C4>=1,Assumptions!C4<=3)"),
    ]
    for i, (name, formula) in enumerate(lines):
        b.put(t, f"A{5 + i}", name)
        b.put(t, f"C{5 + i}", formula, role="check")
    end = 4 + len(lines)
    b.put(t, f"A{end + 2}", "ALL CHECKS PASS", role="bold")
    b.at["master"] = b.put(t, f"C{end + 2}", f"=AND(C5:C{end})", role="check").replace("$", "")


def _summary(b: Book, f: Facts, cell, missing: list[str]) -> None:  # noqa: ANN001
    t = "Summary"
    b.title(
        t,
        f"{f.company['brand_name']}: investment model",
        f"Prepared {date.today().isoformat()}. Operating figures in INR crore, deal figures in USD M. Exchange rate on Assumptions.",
    )
    at = lambda n: ref(*b.at[n].split("!"))  # noqa: E731
    if missing:
        b.put(
            t,
            "A3",
            "Read this first: the deck does not give the "
            + " or ".join(missing)
            + ". Stand-ins are marked on Assumptions.",
            role="bold",
        )
    b.row(t, 4, ["Deal", "", "Value"])
    for r, (name, src, fmt) in enumerate(
        [
            ("Our cheque, USD M", cell("cheque_usd"), F["USD M"]),
            ("Pre-money, USD M", cell("pre_usd"), F["USD M"]),
            ("Ownership at entry", at("entry_own_base"), F["%"]),
            ("Ownership at exit, base", at("exit_own_base"), F["%"]),
        ],
        5,
    ):
        b.put(t, f"A{r}", name)
        b.put(t, f"C{r}", f"={src}", fmt)
    b.row(t, 10, ["Returns", "", "Bear", "Base", "Bull", "Live", "Weighted"])
    for r, (name, key, fmt) in enumerate(
        [
            ("Exit value, USD M", "exit_value", "#,##0"),
            ("Our proceeds, USD M", "proceeds", F["USD M"]),
            ("MOIC", "moic", F["x"]),
            ("IRR", "irr", F["%"]),
        ],
        11,
    ):
        b.put(t, f"A{r}", name, role="bold" if key == "moic" else "")
        for s, c in (*COLS.items(), ("live", "F")):
            b.put(t, f"{c}{r}", f"={at(f'{key}_{s}')}", fmt)
        if f"{key}_w" in b.at:
            b.put(t, f"G{r}", f"={at(f'{key}_w')}", fmt)
    b.put(t, "A15", "Probability")
    for s, c in COLS.items():
        b.put(t, f"{c}15", f"={at(f'prob_{s}')}", F["%"])
    b.put(t, "A17", "Required weighted MOIC")
    b.put(t, "C17", f"={cell('hurdle')}", F["x"])
    b.put(t, "A18", "Passes the hurdle")
    b.put(t, "C18", '=IF(G13>=C17,"Yes","No")', role="calc")
    b.put(t, "A19", "Exit value needed to return the fund, base, USD M")
    b.put(t, "C19", f"={at('fund_exit_base')}", "#,##0")
    b.put(t, "A20", "Model checks")
    b.put(t, "C20", f'=IF({at("master")},"All pass","FAILED")', role="calc")
    b.put(t, "A21", "Pre-money / last reported yearly revenue")
    b.put(
        t,
        "C21",
        f"={cell('pre_usd')}*{cell('fx')}/10/({cell('cust0')}*{ref('Assumptions', 'D' + cell('arpc_lakh').split('$')[-1])}/100)",
        F["x"],
    )
    b.at["entry_multiple"] = f"{t}!C21"
    b.at |= {
        "hurdle": f"{t}!C17",
        "cheque": f"{t}!C5",
        "pre": f"{t}!C6",
        "entry_own": f"{t}!C7",
        "exit_own": f"{t}!C8",
        "fund_exit": f"{t}!C19",
    }


# Proof and output ---------------------------------------------------------
def _prove(b: Book, live: Evaluator, rows: dict[str, sqlite3.Row]) -> list[tuple[str, bool]]:
    """Compare Excel formulas with the separate Python model, for each position of the scenario switch."""
    xs = deal_inputs.scenarios(rows)
    results = {s: deal_model.run(xs[s]) for s in SCENARIOS}
    probs = {s: xs[s]["prob"] for s in SCENARIOS}
    moic_w, irr_w = deal_model.weighted(results, probs)
    out: list[tuple[str, bool]] = []

    def same(name: str, a: float, c: float | None) -> None:
        c = -1.0 if c is None else c
        out.append((name, abs(a - c) <= 1e-6 * max(1.0, abs(c))))

    for n, s in enumerate(SCENARIOS, 1):
        ev = live if n == 2 else Evaluator({**b.cells, ("Assumptions", "C4"): n})
        for key in b.cells:  # evaluate everything, so no error can hide
            ev.value(*key)
        get = lambda name, ev=ev: ev.value(*b.at[name].split("!"))  # noqa: E731
        r, x = results[s], xs[s]
        for y in range(YEARS):
            same(f"{s} revenue year {y + 1}", get(f"live_rev_{y + 1}"), r.revenue_cr[y])
            same(f"{s} cash year {y + 1}", get(f"cash_{y + 1}"), r.cash_cr[y])
        for key, v in (("exit_value", r.exit_value), ("proceeds", r.proceeds), ("moic", r.moic), ("irr", r.irr)):
            same(f"{s} {key}", get(f"{key}_live"), v)
        same(f"{s} entry ownership", get(f"entry_own_{s}"), r.entry_ownership)
        same(f"{s} exit ownership", get(f"exit_own_{s}"), r.exit_ownership)
        for i in range(5):
            for j in range(5):
                same(
                    f"{s} grid 1 {i},{j}",
                    get(f"exit_dilution_{i}_{j}"),
                    deal_model.run(x, r.exit_value * EXIT_STEPS[i], DILUTION_STEPS[j]).moic,
                )
                same(
                    f"{s} grid 2 {i},{j}",
                    get(f"exit_price_{i}_{j}"),
                    deal_model.run(x | {"pre_usd": x["pre_usd"] * PRICE_STEPS[j]}, r.exit_value * EXIT_STEPS[i]).moic,
                )
                changed = x | {
                    "new_growth": x["new_growth"] + GROWTH_STEPS[j],
                    "exit_multiple": x["exit_multiple"] * MULTIPLE_STEPS[i],
                }
                same(f"{s} grid 3 {i},{j}", get(f"multiple_growth_{i}_{j}"), deal_model.run(changed).moic)
        out.append((f"{s} master check", get("master") is True))
    get = lambda name: live.value(*b.at[name].split("!"))  # noqa: E731
    same("weighted MOIC", get("moic_w"), moic_w)
    same("weighted IRR", get("irr_w"), irr_w)
    return out


def _write(b: Book, values: Evaluator, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with xlsxwriter.Workbook(str(path)) as wb:
        base = {"font_name": "Calibri", "font_size": 11}
        roles = {
            "title": {"bold": True, "font_size": 16},
            "note": {"italic": True, "font_color": "#5B6275"},
            "bold": {"bold": True},
            "head": {"bold": True, "bg_color": "#1240E0", "font_color": "#FFFFFF"},
            "section": {"bold": True, "font_color": "#1240E0"},
            "input": {"font_color": "#0000FF"},
            "calc": {"font_color": "#000000"},
            "source": {"font_color": "#5B6275", "font_size": 10},
            "status": {"font_size": 10},
            "check": {"bold": True},
            "text": {},
        }
        cache: dict[tuple[str, str], Any] = {}
        sheets = {t: wb.add_worksheet(t) for t in TABS}
        for (t, cell), raw in b.cells.items():
            fmt, role = b.style[(t, cell)]
            if (fmt, role) not in cache:
                cache[(fmt, role)] = wb.add_format(base | roles[role] | ({"num_format": fmt} if fmt else {}))
            style = cache[(fmt, role)]
            if isinstance(raw, str) and raw.startswith("="):
                sheets[t].write_formula(cell, raw, style, values.value(t, cell))
            elif isinstance(raw, str):
                sheets[t].write_string(cell, raw, style)
            else:
                sheets[t].write_number(cell, raw, style)
        widths = {
            "Assumptions": [50, 12, 11, 11, 11, 11, 16, 78, 12],
            "Sources": [8, 24, 70, 16, 32, 14, 14, 12],
            "Historicals": [30, 12, 12, 10, 16, 10, 8, 50],
            "Checks": [62, 3, 12],
            "Comparables": [30, 12, 12, 14, 12, 12, 40, 12],
            "Returns": [48, 9, 12, 12, 12, 12, 12, 22],
            "Sensitivities": [46, 14],
        }
        bad = wb.add_format({"bg_color": "#FFD6D6"})
        for t, ws in sheets.items():
            for i, w in enumerate(widths.get(t, [44, 11] + [12] * 8)):
                ws.set_column(i, i, w)
            ws.hide_gridlines(2)
            ws.freeze_panes(6 if t == "Assumptions" else 4, 1)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
        sheets["Assumptions"].data_validation("C4", {"validate": "list", "source": [1, 2, 3]})
        sheets["Checks"].conditional_format(
            "C5:C40", {"type": "cell", "criteria": "==", "value": "FALSE", "format": bad}
        )
        for rng in ("C7:G11", "C16:G20", "C26:G30"):
            sheets["Sensitivities"].conditional_format(
                rng,
                {
                    "type": "3_color_scale",
                    "min_color": "#F7C4C0",
                    "mid_color": "#FFFFFF",
                    "max_color": "#BBD0FF",
                    "mid_type": "num",
                    "mid_value": 3,
                },
            )
        chart = wb.add_chart({"type": "column"})
        for s, c in COLS.items():
            chart.add_series(
                {
                    "name": s.capitalize(),
                    "categories": "=Summary!$A$13",
                    "values": f"=Summary!${c}$13",
                    "data_labels": {"value": True},
                }
            )
        chart.set_title({"name": "MOIC by scenario"})
        chart.set_size({"width": 520, "height": 280})
        sheets["Summary"].insert_chart("A24", chart)
