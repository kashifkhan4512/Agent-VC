"""Slide layouts copied in shape, not in content, from real decks: boxes, tables, charts, ranges, pictures."""

import io
from datetime import date

import pytest

from vc_agent import demo, library
from vc_agent.analysis import factcheck
from vc_agent.analysis.facts import Facts, arithmetic_checks
from vc_agent.core import repo
from vc_agent.ingest import layout, service
from vc_agent.ingest.extract import period_of
from vc_agent.ingest.figures import axis_year, extract_figures, read_value
from vc_agent.ingest.layout import from_boxes
from vc_agent.ingest.market import extract_market_claims
from vc_agent.ingest.parse import parse
from vc_agent.ingest.story import company_name, extract_story

TODAY = date(2026, 12, 22)


def page(*items, ratio=0.56):
    """Each item is text, left, top, and optionally a height."""
    return from_boxes([(t, x, y, x + 0.007 * len(t), y + (h[0] if h else 0.014)) for t, x, y, *h in items], ratio)


def figures(*pages, name="Synth"):
    return {
        (f.topic, f.period): (round(f.value, 3), f.unit)
        for f in extract_figures(list(pages), name, TODAY)
        if "second" not in f.text
    }


def test_number_boxes_with_the_label_below():
    got = figures(
        page(
            ("Traction", 0.05, 0.05, 0.04),
            ("₹26 Cr", 0.05, 0.2, 0.024),
            ("FY25-26 Revenue", 0.05, 0.23),
            ("15–20%", 0.4, 0.2, 0.024),
            ("Current EBITDA Margin", 0.4, 0.23),
        )
    )
    assert got[("revenue", "FY2026")] == (26, "INR_CR")
    assert got[("ebitda_margin", "not stated")] == (17.5, "PCT")


def test_table_with_years_across():
    got = figures(
        page(
            ("Financials", 0.05, 0.04, 0.04),
            ("Metric", 0.05, 0.2),
            ("FY26 (Actual)", 0.3, 0.2),
            ("FY27E", 0.5, 0.2),
            ("FY28E", 0.7, 0.2),
            ("Revenue (₹ Cr)", 0.05, 0.24),
            ("26", 0.33, 0.24),
            ("35", 0.51, 0.24),
            ("65", 0.71, 0.24),
        )
    )
    assert got == {
        ("revenue", "FY2026"): (26, "INR_CR"),
        ("forecast_revenue", "FY2027"): (35, "INR_CR"),
        ("forecast_revenue", "FY2028"): (65, "INR_CR"),
    }


def test_bar_chart_in_dirhams():
    got = figures(
        page(
            ("What have we achieved", 0.3, 0.03, 0.03),
            ("REVENUE AED MN", 0.06, 0.1),
            ("3.08", 0.07, 0.24),
            ("5.1", 0.16, 0.2),
            ("7.6", 0.25, 0.14),
            ("2023", 0.07, 0.48),
            ("2024", 0.16, 0.48),
            ("2025", 0.25, 0.48),
        )
    )
    assert got[("revenue", "FY2025")] == (pytest.approx(7.6 / 3.6725, abs=1e-3), "USD_M")


def test_rivals_numbers_are_not_taken():
    got = figures(
        page(
            ("Comparable companies", 0.05, 0.04, 0.04),
            ("Company", 0.05, 0.2),
            ("Revenue", 0.4, 0.2),
            ("Valuation", 0.6, 0.2),
            ("Otherco", 0.05, 0.24),
            ("₹268 Cr", 0.4, 0.24),
            ("₹7,160 Cr", 0.6, 0.24),
            ("26.7x", 0.8, 0.24),
        )
    )
    assert got == {}


def test_two_forecasts_for_one_year_are_both_kept():
    def table(v):
        return page(
            ("Projections", 0.05, 0.04, 0.04),
            ("FY 26-27", 0.3, 0.2),
            ("FY 27-28", 0.5, 0.2),
            ("Revenue (₹ Cr)", 0.05, 0.24),
            ("11.8", 0.3, 0.24),
            (v, 0.5, 0.24),
        )

    found = [f.value for f in extract_figures([table("25.0"), table("17.7")], "Synth", TODAY) if f.period == "FY2028"]
    assert sorted(found) == [17.7, 25.0]


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("₹15–20 Crore", "money", (17.5, "INR_CR")),
        ("$65 B", "money", (65000, "USD_M")),
        ("₹35–50 L", "money", (0.425, "INR_CR")),
        ("Up to ~26%", "pct", (26, "PCT")),
        ("2K+", "count", (2000, "COUNT")),
        ("~24 Months", "months", (24, "MONTHS")),
    ],
)
def test_ways_of_writing_a_number(text, kind, value):
    assert read_value(text, kind)[:2] == value


def test_indian_financial_years():
    assert period_of("FY 25-26 revenue") == period_of("FY26") == "FY2026"
    assert (
        axis_year("FY27E") == (2027, True, True)
        and axis_year("2025") == (2025, False, False)
        and axis_year("110") is None
    )


def test_company_name_comes_from_file_and_slide():
    cover = page(
        ("MAKE IN INDIA", 0.3, 0.05),
        ("SYNTHVOLT", 0.05, 0.2, 0.05),
        ("SYSTEMS", 0.05, 0.255, 0.03),
        ("Investment Opportunity 2026", 0.05, 0.02),
    )
    assert company_name("8ee6b391-SynthVolt_Pitch_.pdf", [cover]) == "Synthvolt Systems"
    league = page(("INDIAN", 0.08, 0.2, 0.05), ("GAMING", 0.08, 0.26, 0.05), ("LEAGUE", 0.08, 0.32, 0.05))
    assert company_name("IGL_Game_Development.pdf", [league]) == "Indian Gaming League"


def test_team_cards():
    team = page(
        ("The Team", 0.07, 0.04, 0.05),
        ("ASHA SYNTHRAO", 0.1, 0.3),
        ("Co-Founder & CEO", 0.1, 0.32),
        ("DEV SYNTHMENON", 0.5, 0.3),
        ("Co-Founder & CTO", 0.5, 0.32),
        ("RAVI SYNTH", 0.8, 0.3),
        ("Senior Advisor", 0.8, 0.32),
    )
    people = [f.text for f in extract_story([team], "Synth") if f.topic == "founder"]
    assert people == ["Asha Synthrao, Co-Founder & CEO", "Dev Synthmenon, Co-Founder & CTO"]


def test_market_claims_and_growth_arithmetic():
    slide = page(
        ("Market opportunity", 0.05, 0.04, 0.04),
        ("$1B (2025) → $4B (2030)", 0.5, 0.2, 0.02),
        ("India Drone Market, 10% CAGR (MarketsandMarkets)", 0.5, 0.225),
    )
    claims = extract_market_claims([slide])
    big = next(c for c in claims if c.value == 4000)
    assert (big.place, big.year, big.cagr_stated, big.cagr_implied) == ("India", 2030, 10, 32.0)


def picture_pdf(*lines):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1600, 900), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        draw.text((100, 100 + 120 * i), line, fill="black", font=ImageFont.load_default(56))
    out = io.BytesIO()
    image.save(out, "PDF")
    return out.getvalue()


@pytest.mark.skipif(not layout.ocr_ready(), reason="picture reader not installed")
def test_picture_slides_are_read():
    doc = parse("SynthScan.pdf", picture_pdf("SynthScan", "Revenue INR 12 crore in FY2026"))
    assert doc.layouts[0].ocr and any("OCR" in w for w in doc.warnings)
    assert figures(*doc.layouts)[("revenue", "FY2026")] == (12, "INR_CR")


def test_word_files():
    from docx import Document

    word = Document()
    word.add_heading("SynthVolt", 0)
    word.add_paragraph("Revenue was INR 12 crore in FY2026")
    table = word.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Gross margin", "71%"
    out = io.BytesIO()
    word.save(out)
    doc = parse("deck.docx", out.getvalue())
    assert "Revenue was INR 12 crore in FY2026" in doc.text and "Gross margin 71%" in doc.text


# Checking claims ---------------------------------------------------------------
def deck(con, *lines):
    r = service.ingest_file(con, "SynthDrone.txt", "\n".join(["SynthDrone", "Drones for farms", *lines]).encode())
    return r.company_id


def test_market_claim_gets_a_margin_of_error(con):
    cid = deck(con, "The India drone market was $1.41 billion in 2025")
    c = factcheck.check(con, cid)[0]
    assert c.verdict == "FAR_OFF" and c.gap == pytest.approx(116, abs=1) and len(c.sources) == 3
    assert all(s.url.startswith("https://") for s in c.sources)
    assert factcheck.summary(con, cid).off == 1


def test_deck_naming_a_source_that_says_otherwise(con):
    cid = deck(con, "AI in education is growing globally at ~42% CAGR (Grand View Research).")
    c = factcheck.check(con, cid)[0]
    assert c.verdict == "FAR_OFF" and "that source says 25.9%" in c.notes[0]


def test_added_source_and_bad_input(con):
    cid = deck(con, "The global synth spoon market is $900 million in 2025")
    c = factcheck.check(con, cid)[0]
    assert c.verdict == "UNCHECKED"
    with pytest.raises(ValueError, match="web address"):
        factcheck.add_benchmark(con, c.claim["id"], 1000, "USD_M", 2025, "Lab", "ftp://x", "", "Me")
    with pytest.raises(ValueError, match="same kind"):
        factcheck.add_benchmark(con, c.claim["id"], 10, "CAGR", 2025, "Lab", "https://x.example", "", "Me")
    factcheck.add_benchmark(con, c.claim["id"], 1000, "USD_M", 2025, "Lab", "https://x.example/a", "", "Me")
    assert factcheck.check(con, cid)[0].gap == pytest.approx(-10)


def test_research_question_hides_the_company(con):
    cid = deck(con, "SynthDrone expects the global synth spoon market to reach $900 million in 2030")
    asked = factcheck.question(factcheck.check(con, cid)[0].claim, "SynthDrone")
    assert "SynthDrone" not in asked and "900" not in asked and "spoon market" in asked


def test_every_shipped_source_has_a_link_and_one_value():
    _, sets = factcheck._shipped()
    for s in sets:
        for f in s["figures"]:
            assert f["url"].startswith("https://") and sum(u in f for u in ("usd_m", "inr_cr", "count", "cagr")) == 1


def test_stake_and_run_rate_are_tested(con):
    cid = deck(
        con,
        "Raising INR 20 crore at INR 80 crore pre-money valuation",
        "Investor stake 35%",
        "Revenue INR 26 crore in FY2026",
        "Monthly run-rate INR 0.5 crore",
    )
    failed = {c.name for c in arithmetic_checks(Facts(con, cid)) if not c.ok}
    assert failed == {"Stake offered matches the round and price", "Monthly run-rate matches yearly revenue"}


def test_correcting_a_misread_figure(con):
    cid = deck(con, "Revenue INR 26 crore in FY2026")
    old = Facts(con, cid).by["revenue"]
    service.correct_claim(con, old["id"], 2.6, "Investor")
    assert Facts(con, cid).num("revenue") == 2.6
    assert len(repo.claims(con, cid, with_removed=True)) == len(repo.claims(con, cid)) + 1


def test_reading_again_keeps_the_history(con):
    r = service.ingest_file(con, "SynthLoom.pptx", (demo.SAMPLES / "decks" / "SynthLoom.pptx").read_bytes())
    before = len(repo.claims(con, r.company_id))
    assert service.read_again(con, r.company_id) == before == len(repo.claims(con, r.company_id))


def test_library_and_excel_export(scanned):
    from openpyxl import load_workbook

    found = library.deals(scanned)
    assert len(found) == 6 and found[0].cell("round_size")
    book = load_workbook(io.BytesIO(library.export(scanned)))
    assert book.sheetnames == ["Deals", "Every fact"] and book["Deals"].max_row == 7 and book["Every fact"].max_row > 60


def test_lakh_crore_box_beside_its_label():
    slide = page(
        ("Defence market", 0.05, 0.04, 0.04),
        ("₹7.85L Cr", 0.05, 0.2, 0.024),
        ("Highest-ever defence budget (FY27)", 0.05, 0.23),
    )
    assert [(c.value, c.unit, c.year) for c in extract_market_claims([slide])] == [(785000, "INR_CR", 2027)]


def test_team_line_under_the_title_is_not_a_person():
    team = page(
        ("The Team", 0.07, 0.03, 0.05),
        ("Founders from top institutions", 0.07, 0.09),
        ("ASHA SYNTHRAO", 0.3, 0.3, 0.018),
        ("Co-Founder & CEO", 0.3, 0.33, 0.013),
    )
    assert [f.text for f in extract_story([team], "Synth") if f.topic == "founder"] == [
        "Asha Synthrao, Co-Founder & CEO"
    ]
