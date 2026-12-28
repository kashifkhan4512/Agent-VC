"""The whole journey, on synthetic companies."""

import json
import re
import sqlite3
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from vc_agent import pipelines
from vc_agent.analysis.facts import Facts
from vc_agent.core import repo
from vc_agent.ingest.service import add_independent_evidence
from vc_agent.memo.deck import DeckError, Trace
from vc_agent.memo.formula import Evaluator, FormulaError
from vc_agent.outbound.drafts import export_draft, save_draft
from vc_agent.portfolio.service import all_holdings
from vc_agent.research import gate

FILING = {
    "kind": "registry",
    "title": "Audited accounts FY2026",
    "locator": "filing page 14",
    "source_date": "2026-09-30",
    "topic": "revenue",
    "value": 7.0,
    "unit": "INR_CR",
    "period": "FY2026",
    "excerpt": "Revenue from operations INR 7.0 crore",
}


def results(con):
    return {r["brand_name"]: r for r in pipelines.pipeline(con)}


def test_scan_sorts_and_ranks(scanned):
    r = results(scanned)
    assert {n: x["recommendation"] for n, x in r.items()} == {
        "SynthVolt": "TAKE_MEETING",
        "SynthLedger": "TAKE_MEETING",
        "SynthKirana": "TRACK",
        "SynthScan": "TRACK",
        "SynthRummy": "PASS",
        "SynthLoom": "PASS",
    }
    assert r["SynthVolt"]["referrer"] == "Priya Synthnath"
    kinds = [i["kind"] for i in repo.rows(scanned, "SELECT kind FROM inbox_items")]
    assert kinds.count("NEEDS_YOU") == 1 and kinds.count("OTHER") == 1


def test_second_scan_adds_nothing(scanned):
    again = pipelines.scan_inbox(scanned)
    assert (again.new, again.skipped) == (0, 8)


def test_injected_deck_gains_nothing(scanned):
    scan = repo.find_company(scanned, "SynthScan")["id"]
    assert not repo.rows(scanned, "SELECT 1 FROM claims WHERE company_id=? AND status='VERIFIED'", (scan,))
    pack = pipelines.run_diligence(scanned, scan)
    assert any("instruct an AI" in f.description for f in pack.flags)


def test_filing_overturns_deck_and_flips_the_memo(scanned, volt):
    first = pipelines.build_memo(scanned, volt)
    assert first["decision"]["word"] == "INVEST WITH CONDITIONS"
    assert add_independent_evidence(scanned, volt, **FILING) == "conflicts"
    f = Facts(scanned, volt)
    assert f.num("revenue") == 7.0 and f.by["revenue"]["status"] == "VERIFIED"
    assert {c["value"] for c in f.many("revenue") if c["period"] == "FY2026"} == {7.0, 12.0}  # both stay on record
    assert pipelines.latest_memo(scanned, volt)["outdated"]
    second = pipelines.build_memo(scanned, volt)
    assert second["decision"]["word"] == "PASS"
    assert not second["outdated"]
    assert any(b["verdict"] == "BROKEN" for b in pipelines.run_diligence(scanned, volt).beliefs)


def test_agreeing_source_verifies_the_deck(scanned, volt):
    assert add_independent_evidence(scanned, volt, **{**FILING, "value": 12.1}) == "agrees"
    assert all(c["status"] == "VERIFIED" for c in Facts(scanned, volt).many("revenue") if c["period"] == "FY2026")


def test_form_refuses_founder_sources(scanned, volt):
    with pytest.raises(ValueError, match="independent"):
        add_independent_evidence(scanned, volt, **{**FILING, "kind": "data_room"})


def test_files_are_complete_and_traced(scanned, volt):
    memo = pipelines.build_memo(scanned, volt)
    book = load_workbook(memo["xlsx_path"], data_only=True)
    assert len(book.sheetnames) == 12
    assert not [
        c.value
        for ws in book
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str) and c.value.startswith("#")
    ]
    slides = Presentation(memo["pptx_path"]).slides
    assert 7 <= len(slides) <= 15
    trace = json.loads(Path(memo["pptx_path"]).with_suffix(".trace.json").read_text(encoding="utf-8"))
    for item in trace:  # every figure shown from Excel equals the cell in the saved file
        if m := re.fullmatch(r"([^!,]+)!([A-Z]+\d+)", item["origin"]):
            number = re.search(r"-?[\d,]+\.?\d*", item["shown"])[0].replace(",", "")
            value = book[m[1]][m[2]].value
            scale = 100 if item["shown"].endswith("%") else 1
            assert float(number) == pytest.approx(value * scale, abs=0.51 if "." not in number else 0.051), item


def test_typed_number_is_refused():
    with pytest.raises(DeckError):
        Trace(None, None).fill("We make 5x")


def test_formula_checker_catches_loops_and_errors():
    with pytest.raises(FormulaError, match="circular"):
        Evaluator({("S", "A1"): "=B1", ("S", "B1"): "=A1"}).value("S", "A1")
    with pytest.raises(FormulaError):
        Evaluator({("S", "A1"): "=1/0"}).value("S", "A1")
    assert Evaluator({("S", "A1"): "=IF(2>1,-2^2+10%,1/0)"}).value("S", "A1") == pytest.approx(4.1)


def test_stage_needs_a_person(scanned, volt):
    with pytest.raises(sqlite3.IntegrityError, match="approval"):
        repo.update_company(scanned, volt, stage="MEETING")
    scanned.rollback()
    with pytest.raises(ValueError, match="name"):
        pipelines.change_stage(scanned, volt, "MEETING", " ")
    pipelines.change_stage(scanned, volt, "MEETING", "Investor")
    assert repo.company(scanned, volt)["stage"] == "MEETING"


def test_draft_needs_approval_of_exact_text(scanned, volt):
    draft = save_draft(scanned, volt, "a@b.example", "Hi\r\nBcc: x@y.example", "Text one")
    assert "\n" not in repo.one(scanned, "SELECT subject FROM drafts")["subject"]
    with pytest.raises(sqlite3.IntegrityError, match="approval"):
        export_draft(scanned, draft)
    row = repo.one(scanned, "SELECT * FROM drafts WHERE id=?", (draft,))
    with scanned:
        repo.decide_approval(scanned, row["approval_id"], True, "Investor")
        scanned.execute("UPDATE drafts SET body='Text two' WHERE id=?", (draft,))
    with pytest.raises(ValueError, match="changed"):
        export_draft(scanned, draft)
    with scanned:
        scanned.execute("UPDATE drafts SET body='Text one' WHERE id=?", (draft,))
    assert "X-Unsent: 1" in export_draft(scanned, draft).read_text()


@pytest.mark.parametrize(
    ("query", "ok"),
    [
        ("SynthVolt company India", True),
        ("India EV battery regulation latest", True),
        ("SynthVolt 16 pre-money valuation", False),
        ("SynthVolt revenue 12 crore", False),
        ("predicts pack failure about six weeks ahead", False),
        ("asha@synthvolt.example background", False),
        ("a " * 13, False),
    ],
)
def test_query_gate(scanned, volt, query, ok):
    assert gate.check(scanned, volt, query).allowed is ok


def test_stealth_name_is_blocked(scanned, volt):
    with scanned:
        repo.update_company(scanned, volt, is_stealth=1)
    assert not gate.check(scanned, volt, "SynthVolt India").allowed


def test_portfolio_ratings(con):
    h = {x.name: x for x in all_holdings(con)}
    assert {n: x.rating for n, x in h.items()} == {
        "SynthMandi": "GREEN",
        "SynthDrishti": "GREEN",
        "SynthAkash": "AMBER",
        "SynthPravah": "RED",
        "SynthSwad": "RED",
    }
    assert h["SynthAkash"].metrics["cash"]["is_stale"] == 1
    assert any("leader left" in t for _, t in h["SynthPravah"].alerts)


def test_challenge(scanned, volt):
    c = pipelines.run_challenge(scanned, volt)
    assert c.survives == "ONLY WITH CONDITIONS" and len(c.hard) == 5 and c.breaks[0].change is not None
