"""Exported mailboxes: splitting, sorting, choosing, and hostile or broken input."""

import io
import re
import time
import zipfile
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from vc_agent import demo, pipelines
from vc_agent.core import config, repo
from vc_agent.ingest import mailbox
from vc_agent.ingest.parse import ParseError
from vc_agent.web.app import app

SAMPLE = demo.SAMPLES / "sample-mailbox.mbox"
STAMP = b"From 18@xxx Mon Dec 14 05:30:00 +0000 2026\n"


@pytest.fixture
def web():
    demo.reset()
    with TestClient(app) as c:
        yield c
    config.set_mode(live=False)


def mail(subject="Hello", body="Hi", key=None, **attach):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = "a@b.example", subject, "Mon, 14 Dec 2026 05:30:00 +0000"
    if key:
        m["Message-ID"] = key
    m.set_content(body)
    for name, data in attach.items():
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name.replace("_", "."))
    return bytes(m)


def stage(*files, con=None):
    return mailbox.stage([(n, io.BytesIO(d)) for n, d in files], set(), [])


def zipped(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name.replace("__", "/").replace("_", "."), data)
    return out.getvalue()


def test_sample_is_split_and_sorted(con):
    s = stage(("box.mbox", SAMPLE.read_bytes()))
    groups = {x.subject: x.group for x in s.items}
    assert len(s.items) == 8
    assert sum(g == "deal" for g in groups.values()) == 3
    assert groups["Invoice for December"] == groups["Your ticket and boarding pass"] == "maybe"
    assert groups["Dinner on Sunday?"] == groups["Re: Pitch deck from SynthTutor"] == "other"


def test_body_line_starting_with_from_does_not_split_an_email(con):
    s = stage(("box.mbox", SAMPLE.read_bytes()))
    item = next(x for x in s.items if x.subject.startswith("SynthFarmer"))
    text = mailbox.read(s.token, item)
    assert b"\nFrom the farm," in text and b">From" not in text


def test_windows_line_endings_and_byte_order_mark(con):
    s = stage(("box.mbox", b"\xef\xbb\xbf" + SAMPLE.read_bytes().replace(b"\n", b"\r\n")))
    assert len(s.items) == 8 and len(s.group("deal")) == 3


def test_zip_and_labels_repeating_an_email(con):
    box = SAMPLE.read_bytes()
    s = stage(("takeout.zip", zipped(Takeout__Mail__Deals_mbox=box, Takeout__Mail__Inbox_mbox=box, readme_html=b"x")))
    assert len(s.items) == 8


def test_forwarded_as_attachment_bundle_is_opened(con):
    outer = EmailMessage()
    outer["Subject"], outer["From"], outer["Date"] = "Fwd: 2", "me@b.example", "Mon, 14 Dec 2026 05:30:00 +0000"
    outer.set_content("")
    from email import message_from_bytes, policy

    for n in (1, 2):
        outer.add_attachment(message_from_bytes(mail(f"Pitch {n}", key=f"<{n}@x>"), policy=policy.default))
    assert {x.subject for x in stage(("fwd.eml", bytes(outer))).items} == {"Pitch 1", "Pitch 2"}


def test_import_reads_only_the_picks_and_deletes_the_rest(con):
    with SAMPLE.open("rb") as f:
        s = pipelines.stage_mail(con, [("box.mbox", f)])
    result = pipelines.import_mail(con, s.token, {i for i, _ in s.group("deal")})
    assert {x["name"] for x in result["outcomes"]} == {"SynthFarmer", "SynthTutor", None}
    assert result["left"] == 5
    assert [p.name for p in mailbox.folder(s.token).iterdir()] == ["result.json"]
    assert repo.one(con, "SELECT count(*) AS n FROM inbox_items")["n"] == 3
    with SAMPLE.open("rb") as f:  # the same mailbox again: nothing is read twice
        assert len(pipelines.stage_mail(con, [("box.mbox", f)]).group("done")) == 3
    before = pipelines.scan_inbox(con)
    assert before.new == 8 and before.skipped == 3


def test_one_broken_email_does_not_stop_the_others(con):
    good = mail("Pitch deck", "Acme\nRevenue INR 3 crore in FY2026", "<g@x>", deck_pdf=b"%PDF-1.4 broken")
    box = STAMP + good + b"\n" + STAMP + SAMPLE.read_bytes().split(b"\n", 1)[1]
    s = pipelines.stage_mail(con, [("b.mbox", io.BytesIO(box))])
    out = pipelines.import_mail(con, s.token, set(range(len(s.items))))["outcomes"]
    kinds = [x["kind"] for x in out]
    assert len(out) == 9 and "FAILED" in kinds and "SynthFarmer" in {x["name"] for x in out}


@pytest.mark.parametrize(
    ("name", "data", "said"),
    [
        ("a.mbox", b"just some text", "not a real mailbox"),
        ("a.zip", b"PK broken", "damaged"),
        ("a.zip", zipped(photo_jpg=b"x"), "no email in it"),
        ("a.mbox", b"", "No emails"),
    ],
)
def test_wrong_files_are_explained_and_leave_nothing_behind(con, name, data, said):
    with pytest.raises(ParseError, match=said):
        stage((name, data))
    assert not list(mailbox._root().iterdir())


def test_zip_paths_are_ignored_and_size_is_capped(con, monkeypatch):
    s = stage(("a.zip", zipped(**{"..__..__evil_mbox": SAMPLE.read_bytes()})))
    assert {p.name for p in mailbox.folder(s.token).iterdir()} == {"00000.mbox", "index.json"}
    monkeypatch.setattr(mailbox, "MAX_UNPACKED", 1000)
    with pytest.raises(ParseError, match="disk space"):
        stage(("a.zip", zipped(big_mbox=b"0" * 5_000_000)))


@pytest.mark.parametrize("token", ["../../etc", "x", "A" * 16, "..\\..\\secret0000"])
def test_import_token_cannot_reach_other_folders(token):
    with pytest.raises(ParseError):
        mailbox.folder(token)


def test_browser_flow(web):
    assert "Drop your files here" in web.get("/add").text
    page = web.post("/add", files=[("files", ("takeout.zip", zipped(Mail__Deals_mbox=SAMPLE.read_bytes())))])
    assert "3 emails look like deals" in page.text
    token = re.search(r"/add/([0-9a-f]{16})", page.text)[1]
    picks = re.findall(r'value="(\d+)" checked', page.text)
    assert "Tick at least one" in web.post(f"/add/{token}").text
    done = web.post(f"/add/{token}", data={"pick": picks}).text
    assert "2 companies added" in done and "SynthFarmer" in done and "These need you" in done
    assert web.get(f"/add/{token}").status_code == 400
    assert web.get("/add/zzz").status_code == 400


def finished(web, page):
    """Wait for a background reading job and return its state."""
    url = re.search(r'data-url="([^"]+)"', page)[1]
    for _ in range(300):
        state = web.get(url).json()
        if state["finished"]:
            return state
        time.sleep(0.2)
    raise AssertionError("the job did not finish")


def test_cancel_deletes_the_mailbox(web):
    token = re.search(r"/add/([0-9a-f]{16})", web.post("/add/sample").text)[1]
    assert "deleted from this app" in web.post(f"/add/{token}/cancel").text
    assert not mailbox.folder(token).exists()


def test_decks_use_the_same_door_and_bad_files_are_explained(web):
    deck = (demo.SAMPLES / "decks" / "SynthVolt.pptx").read_bytes()
    page = finished(
        web, web.post("/add", files=[("files", ("SynthVolt.pptx", deck)), ("files", ("x.exe", b"MZ"))]).text
    )
    assert page["items"][0]["company"] == "SynthVolt" and page["items"][0]["state"] == "done"
    assert page["items"][1]["state"] == "failed" and "is not supported" in page["items"][1]["text"]
    assert "not a real mailbox" in web.post("/add", files=[("files", ("x.mbox", b"hi"))]).text


def test_email_text_is_escaped_on_the_choosing_page(web):
    box = STAMP + mail("<img src=x onerror=alert(1)> deck", key="<x@x>") + b"\n"
    page = web.post("/add", files=[("files", ("b.mbox", box))]).text
    assert "<img src=x" not in page and "&lt;img" in page


def test_help_pages_and_rename(web):
    assert "Google Takeout" in web.get("/help/gmail").text and "MOIC" in web.get("/help").text
    web.post("/scan")
    cid = re.search(r'/company/(\d+)/overview"><b>SynthVolt', web.get("/").text)[1]
    assert "already called" in web.post(f"/company/{cid}/rename", data={"name": "synthkirana"}).text
    assert "<h1>Volt One</h1>" in web.post(f"/company/{cid}/rename", data={"name": " Volt  One "}).text


def test_own_workspace_is_separate_from_the_demo(web, tmp_path, monkeypatch):
    monkeypatch.delenv("VC_DATA_DIR")
    monkeypatch.setattr(config, "ROOT", tmp_path / "project")
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path / "home")
    (tmp_path / "project").mkdir()
    (tmp_path / "home").mkdir()
    page = web.post("/workspace", data={"mode": "live"}).text
    assert "Your workspace." in page and "Add my decks" in page and "Synth" not in page
    assert "only available in demo" in web.post("/reset").text
    s = web.post("/add", files=[("files", ("b.mbox", SAMPLE.read_bytes()))]).text
    token = re.search(r"/add/([0-9a-f]{16})", s)[1]
    done = web.post(f"/add/{token}", data={"pick": re.findall(r'value="(\d+)" checked', s)}).text
    cid = re.search(r'/company/(\d+)/overview"><b>SynthFarmer', done)[1]
    for tab in ("overview", "memo", "model", "factcheck", "diligence", "slides", "evidence", "screen", "challenge"):
        assert web.get(f"/company/{cid}/{tab}").status_code == 200, tab
    assert web.post(f"/company/{cid}/memo").status_code == 200
    for path in ("/", "/portfolio", "/approvals", "/settings", "/inbox"):
        assert web.get(path).status_code == 200, path
    rules = {"person": "Investor", "target": "15", "hurdle": "4", "exclusions": "gambling, soil testing"}
    assert "scored again" in web.post("/settings/rules", data=rules).text
    assert config.fact("fund.return_hurdle_moic").value == 4
    assert "Hard exclusion" in web.get(f"/company/{cid}/screen").text
    assert "Not saved" in web.post("/settings/rules", data=rules | {"hurdle": "0"}).text
    assert "SynthFarmer" not in web.post("/workspace", data={"mode": "demo"}).text
    assert config.fact("fund.return_hurdle_moic").value == 3
    assert "sample rules" in web.post("/settings/rules", data=rules).text
    assert "SynthFarmer" in web.post("/workspace", data={"mode": "live"}).text
