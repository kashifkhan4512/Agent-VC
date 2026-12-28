import re

import pytest
from fastapi.testclient import TestClient

from vc_agent import demo
from vc_agent.ingest.parse import ParseError  # noqa: F401
from vc_agent.web.app import app


@pytest.fixture
def web():
    demo.reset()
    with TestClient(app) as c:
        yield c


TABS = ("overview", "memo", "model", "factcheck", "diligence", "slides", "evidence", "screen", "challenge", "ask")


def ids(web):
    return {name: int(i) for i, name in re.findall(r'/company/(\d+)/overview"><b>(\w+)</b>', web.get("/").text)}


def test_whole_story_in_the_browser(web):
    assert "8 emails are waiting" in web.get("/").text
    assert "6 companies screened" in web.post("/scan").text
    volt = ids(web)["SynthVolt"]
    for tab in TABS:
        assert web.get(f"/company/{volt}/{tab}").status_code == 200, tab
    page = web.post("/command", data={"text": "Build memo SynthVolt"}).text
    assert "Invest with conditions" in page and "checks passed" in page
    filing = {
        "kind": "registry",
        "topic": "revenue",
        "value": "7",
        "unit": "INR_CR",
        "period": "FY2026",
        "source_date": "2026-09-30",
        "title": "Audited accounts",
        "locator": "p14",
        "excerpt": "Revenue INR 7 crore",
    }
    assert "Sources disagree" in web.post(f"/company/{volt}/evidence", data=filing).text
    assert "New facts changed the answer" in web.get(f"/company/{volt}/overview").text  # rebuilt without being asked
    page = web.get(f"/company/{volt}/memo").text
    assert "How the answer moved" in page and "<b>Pass</b>" in page
    memo = re.search(r"/memo/(\d+)/slides", page)[1]
    assert web.get(f"/memo/{memo}/slides").text.count('class="slide') >= 7
    for i in range(12):
        assert web.get(f"/memo/{memo}/sheet/{i}").status_code == 200
    assert web.get(f"/memo/{memo}/file/xlsx").content[:2] == b"PK"


def test_every_company_and_holding_page_opens(web):
    web.post("/scan")
    for cid in range(1, 12):
        for tab in TABS:
            assert web.get(f"/company/{cid}/{tab}").status_code == 200, (cid, tab)
        web.post(f"/company/{cid}/memo")  # may be refused for missing facts, but must never crash
    for cid in range(1, 6):
        assert web.get(f"/portfolio/{cid}").status_code == 200
    for path in ("/inbox", "/portfolio", "/approvals", "/settings"):
        assert web.get(path).status_code == 200
    assert web.get("/company/999/screen").status_code == 404
    assert web.get("/portfolio/9").status_code == 404


def test_draft_flow(web):
    web.post("/scan")
    loom = ids(web)["SynthLoom"]
    page = web.post(
        f"/company/{loom}/draft",
        data={"recipient": "tara@synthloom.example", "subject": "Our decision", "body": "Thank you."},
    ).text
    assert "Approve this text" in page
    did = re.search(r"/draft/(\d+)/approve", page)[1]
    assert "Approved" in web.post(f"/draft/{did}/approve", data={"person": "Investor"}).text
    assert "Thank you." in web.get(f"/draft/{did}/file").text
    assert "Not done" in web.post(f"/draft/{did}/approve", data={"person": "Investor"}).text


def test_untrusted_text_is_escaped(web):
    deck = b"<script>alert(1)</script>\nA <img src=x onerror=alert(1)> company\nRevenue INR 3 crore in FY2026"
    page = web.post("/upload", files={"file": ("x.txt", deck)}).text
    assert "<script>alert" not in page and "<img src=x" not in page and "&lt;script&gt;" in page


def test_bad_uploads_are_explained(web):
    assert "is not supported" in web.post("/upload", files={"file": ("x.exe", b"MZ")}).text
    assert "does not match" in web.post("/upload", files={"file": ("x.pdf", b"nope")}).text


def test_other_sites_and_hosts_are_refused(web):
    assert web.post("/scan", headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/scan", headers={"origin": "http://127.0.0.1:9999"}).status_code == 403
    assert web.get("/", headers={"host": "evil.example"}).status_code == 403
    assert "default-src 'none'" in web.get("/").headers["content-security-policy"]


def test_private_search_is_blocked(web):
    web.post("/scan")
    volt = ids(web)["SynthVolt"]
    assert "Blocked" in web.post(f"/company/{volt}/query", data={"q": "SynthVolt revenue 12 crore"}).text
    r = web.get(f"/company/{volt}/open-search", params={"q": "SynthVolt revenue 12 crore"}, follow_redirects=False)
    assert r.headers["location"].startswith("/company/")


def test_library_pages(web):
    web.post("/scan")
    found = ids(web)
    volt, kirana = found["SynthVolt"], found["SynthKirana"]
    assert "SynthKirana" in web.get(f"/compare?c={volt}&c={kirana}").text
    assert web.get("/export.xlsx").content[:2] == b"PK"
    assert "Note saved" in web.post(f"/company/{volt}/note", data={"body": "<b>Call Asha</b>", "person": "Me"}).text
    assert "<b>Call Asha" not in web.get(f"/company/{volt}/overview").text
    assert "favourites" in web.post(f"/company/{volt}/star").text
    assert "archive" in web.post(f"/company/{volt}/archive").text and "SynthVolt" not in ids(web)
    assert "back in your list" in web.post(f"/company/{volt}/archive").text and "SynthVolt" in ids(web)


def test_slide_pictures(web):
    web.post("/scan")
    page = web.get(f"/company/{ids(web)['SynthScan']}/overview").text
    url = re.search(r"/doc/\d+/page/1\.jpg", page)[0]
    assert web.get(url).content[:2] == b"\xff\xd8"
    assert web.get(url.replace("/1.jpg", "/99.jpg")).status_code == 404


def test_fact_check_form_and_fixing_a_fact(web):
    web.post("/scan")
    volt = ids(web)["SynthVolt"]
    page = web.get(f"/company/{volt}/factcheck").text
    claim = re.search(r'name="claim" value="(\d+)"', page)[1]
    form = {
        "claim": claim,
        "value": "3000",
        "unit": "USD_M",
        "publisher": "Lab",
        "url": "https://lab.example/x",
        "person": "Me",
        "year": "",
    }
    assert "compared again" in web.post(f"/company/{volt}/factcheck", data=form).text
    assert "Not saved" in web.post(f"/company/{volt}/factcheck", data=form | {"url": "javascript:alert(1)"}).text
    assert "Not saved" in web.post(f"/company/{ids(web)['SynthLoom']}/factcheck", data=form).text
    fact = re.search(rf"/company/{volt}/fact/(\d+)", web.get(f"/company/{volt}/evidence").text)[1]
    assert "worked out again" in web.post(f"/company/{volt}/fact/{fact}", data={"person": "Me"}).text


def test_figure_told_by_the_founder_stays_a_claim(web):
    web.post("/scan")
    loom = ids(web)["SynthLoom"]
    form = {
        "kind": "founder_call",
        "topic": "valuation_pre",
        "value": "9",
        "unit": "USD_M",
        "source_date": "2026-12-01",
        "excerpt": "Nine million pre",
    }
    assert "founder claim" in web.post(f"/company/{loom}/evidence", data=form).text
