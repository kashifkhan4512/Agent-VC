"""The report: always complete, never pretending to know what the deck does not say."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_real_layouts import TODAY, deck, page

from vc_agent import ask, library, pipelines, report
from vc_agent.analysis import diligence, metrics
from vc_agent.analysis.facts import Facts
from vc_agent.finance import inputs, whatif
from vc_agent.ingest import slides
from vc_agent.ingest.figures import extract_figures
from vc_agent.web.app import app

FULL = ("Raising INR 20 crore at INR 80 crore pre-money valuation", "Revenue INR 26 crore in FY2026")


@pytest.fixture
def web():
    from vc_agent import demo

    demo.reset()
    with TestClient(app) as client:
        yield client


def build(con, *lines):
    cid = deck(con, *lines)
    memo, _, problem = pipelines.ensure_memo(con, cid)
    assert memo and not problem
    return cid, memo["decision"]


# What the deck leaves out ---------------------------------------------------------
def test_empty_deck_still_gets_a_model_but_no_verdict(con):
    cid, x = build(con, "We are looking for partners")
    assert x["word"] == "NOT ENOUGH FACTS" and set(x["gaps"].values()) == {"EXAMPLE"} and len(x["gaps"]) == 3
    rows = inputs.load(con, cid)
    assert all(rows[k]["status"] == "ASSUMPTION" and "not from the deck" in rows[k]["source"] for k in inputs.GAP_KEYS)
    assert pipelines.run_challenge(con, cid).survives == "CANNOT SAY YET"
    assert "cannot work out a return" in " ".join(report.in_plain_words(library.deal(con, cid), x, None))


def test_missing_price_becomes_the_most_we_could_pay(con):
    cid, x = build(con, "Raising INR 20 crore", FULL[1])
    assert x["word"] == "PRICE NEEDED" and x["gaps"] == {"valuation_pre": "SOLVED"}
    assert x["moic_w"] == pytest.approx(x["hurdle"], rel=1e-3)
    assert (
        whatif.outcome(inputs.load(con, cid), price=whatif.today(inputs.load(con, cid))["price"] * 1.2).moic
        < x["hurdle"]
    )


def test_complete_deck_gets_a_verdict(con):
    _, x = build(con, *FULL)
    assert x["word"] in {"INVEST WITH CONDITIONS", "PASS"} and not x["gaps"]


def test_filling_the_blanks_changes_the_answer(web):
    words = b"SynthDrone\nDrones for farms\nRaising INR 20 crore\n"
    said = web.post("/upload", files={"file": ("SynthDrone.txt", words)})
    cid = int(re.search(r"/company/(\d+)/", str(said.url))[1])
    first = web.get(f"/company/{cid}/overview").text
    assert "missing from the deck" in first
    names = re.findall(r'<input name="(round_size|valuation_pre|revenue)"', first)
    assert "Not saved" in web.post(f"/company/{cid}/blanks", data={"person": "Me", names[0]: "0"}).text
    done = web.post(f"/company/{cid}/blanks", data={"person": "Me"} | dict.fromkeys(names, "20")).text
    assert "Saved as founder claims" in done and "missing from the deck" not in done


# The model -------------------------------------------------------------------------
def test_what_if_starts_where_the_memo_ends(con):
    cid, x = build(con, *FULL)
    rows = inputs.load(con, cid)
    now = whatif.today(rows)
    assert whatif.outcome(rows).moic == pytest.approx(x["moic_w"], rel=1e-6)
    assert whatif.outcome(rows, **now).moic == pytest.approx(x["moic_w"], rel=1e-6)
    assert whatif.outcome(rows, price=now["price"] / 2).moic > x["moic_w"] > whatif.outcome(rows, loss=80).moic
    assert whatif.outcome(rows, price=whatif.price_for_hurdle(rows, 3)).moic == pytest.approx(3, rel=1e-3)
    with pytest.raises(ValueError, match="between"):
        whatif.outcome(rows, loss=100)


def test_profit_in_the_model_starts_from_the_profit_in_the_deck(con):
    _, x = build(con, *FULL, "EBITDA margin 18% in FY2026")
    assert 0.08 < x["profit"][0] / x["revenue"]["base"][0] < 0.25


def test_unknown_profit_is_a_labelled_small_loss(con):
    cid, y = build(con, *FULL)
    assert "assumed" in inputs.load(con, cid)["opex0_cr"]["source"]
    assert y["profit"][0] < 0.05 * y["revenue"]["base"][0]


def test_memo_is_rebuilt_only_when_something_changed(con):
    cid, _ = build(con, *FULL)
    first, _, _ = pipelines.ensure_memo(con, cid)
    assert pipelines.ensure_memo(con, cid)[0]["id"] == first["id"]
    inputs.confirm(con, cid, "exit_multiple", 1, 2, 3, "Me")
    second, before, _ = pipelines.ensure_memo(con, cid)
    assert second["id"] > first["id"] and before["id"] == first["id"]
    assert second["decision"]["moic_w"] < first["decision"]["moic_w"]


def test_long_deck_text_is_cut_to_fit_the_memo(con):
    cid = deck(con, *FULL, "Problem", "Buyers wait for months and " * 60, "Product", "A drone that flies " * 60)
    memo, _, _ = pipelines.ensure_memo(con, cid)
    text = json.loads(Path(memo["pptx_path"]).with_suffix(".slides.json").read_text(encoding="utf-8"))[2]
    assert max(len(p) for p in re.findall(r"<p[^>]*>([^<]*)</p>", text)) <= 260


# Every figure ------------------------------------------------------------------------
def test_figures_keep_their_labels():
    got = slides.figures(
        page(
            ("Traction", 0.05, 0.04, 0.04),
            ("2K", 0.05, 0.2, 0.024),
            ("Schools reached", 0.05, 0.23),
            ("FC 26", 0.5, 0.2, 0.024),
            ("591 million gamers. 65% are under 35.", 0.05, 0.4),
            ("Call +91 9999999999", 0.05, 0.5),
        )
    )
    assert {"value": "2K", "label": "Schools reached · Traction"} in got or got[0]["label"].startswith(
        "Schools reached"
    )
    assert any(f["value"] == "591 million, 65%" for f in got)
    assert not any("FC" in f["value"] or "+91" in f["value"] for f in got)


def margin_chart(amount):
    return page(
        ("FINANCIAL PROJECTIONS", 0.24, 0.07, 0.03),
        ("NET SALES AED MN", 0.2, 0.16, 0.02),
        ("EBITA%", 0.5, 0.16, 0.02),
        ("7.6", 0.17, 0.39, 0.025),
        ("(2.5%)", 0.22, 0.42, 0.025),
        (amount, 0.22, 0.45, 0.025),
        ("13.98", 0.36, 0.32, 0.025),
        ("2025", 0.18, 0.5, 0.025),
        ("2026", 0.36, 0.5, 0.025),
    )


def test_bracketed_margin_is_positive_only_when_the_amounts_prove_it():
    def margin(amount):
        return [f.value for f in extract_figures([margin_chart(amount)], "Synth", TODAY) if f.topic == "ebitda_margin"]

    assert margin("0.19") == [2.5]
    assert margin("0.55") == []


def test_metrics_say_what_is_missing_and_how_ratios_are_made(con):
    cid = deck(con, *FULL)
    table = {m.topic: m for m in metrics.table(Facts(con, cid), library.deal(con, cid).cell)}
    assert table["multiple"].value == "3.1x" and "divided" in table["multiple"].how
    assert not table["churn"].value and table["churn"].ask


# Questions ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("How much are they raising?", "Round size"),
        ("what was their turnover", "Revenue"),
        ("is it expensive?", "Price against sales"),
        ("how much could we make", "Return, weighted by chance"),
        ("can I trust this", "Fact check"),
        ("what are the risks", "Risk"),
        ("what should I ask the founder?", "Question 1"),
    ],
)
def test_questions_in_everyday_words(con, question, title):
    cid, _ = build(con, *FULL)
    assert any(i.title.startswith(title) for i in ask.answer(con, cid, question).items)


def test_answers_never_invent(con):
    cid, _ = build(con, *FULL, "We won the Synth Spoon Award in 2024")
    a = ask.answer(con, cid, "How much is churn?")
    assert [i.kind for i in a.items] == ["missing"] and not a.found
    assert not ask.answer(con, cid, "zebra crossing").items
    assert "Spoon" in ask.answer(con, cid, "which award did they win").slides[0].text


def test_question_page_is_safe_and_complete(web):
    web.post("/scan")
    reply = web.get("/company/6/ask", params={"q": "<script>alert(1)</script> revenue", "part": 1}).text
    assert "<script>alert" not in reply and "&lt;script&gt;" in reply
    web.get("/company/6/model")
    assert web.get("/company/6/whatif?price=50").json()["moic"].endswith("x")
    assert web.get("/company/6/whatif?price=abc").status_code == 400


def test_questions_for_the_founder_are_not_silly(con):
    cid = deck(con, *FULL)
    f = Facts(con, cid)
    asked = diligence.founder_questions(f, diligence.red_flags(con, f))
    assert not any("supported only" in q or "not disclosed" in q for q in asked)


def test_a_file_that_is_not_a_deck_is_pointed_out(web):
    job = b"What you'll do\nWork with the sales team every day\nWhat we look for\nThree years of experience\n"
    said = web.post("/upload", files={"file": ("JD.txt", job)})
    assert "This may not be a pitch deck" in said.text
    real = web.post("/upload", files={"file": ("SynthDrone.txt", b"SynthDrone\nRaising INR 20 crore\n")})
    assert "This may not be a pitch deck" not in real.text
